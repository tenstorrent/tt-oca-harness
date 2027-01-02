# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Base for direct-AXI register drivers on the SEP CPU-LSU bus.

The OpenTitan crypto run-control drivers (AES/HMAC/KMAC/OTBN) and the CSRNG/EDN
interrupt driver all issue the same single-beat 32-bit register read/write through
the SEP AXI agent and fail on a non-OKAY response. This mixin holds that one
``_wr`` / ``_rd`` pair so the response handling lives in one place.

A subclass sets ``_DRIVER_TAG`` (used in the assert message and the
``SepAxiAccessSeq`` name) and inherits ``__init__`` / ``_wr`` / ``_rd``. The test
owns one instance: ``self.aes = SepAes(self)``. All accesses are 32-bit beats
(``size=2``) via the wrapper's 64->32 dw-converter; a subclass that needs the
full bus width can override ``_AXI_SIZE``.

``SepAxiDriver(uvm_driver)`` in ``env.sep_axi_agent`` is the cocotb AXI driver
component, a different class from this mixin.
"""

from __future__ import annotations

import cocotb
from env.sep_axi_agent import SepAxiOp
from ocah_axi_vip import RESP_OKAY

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_addr_handshake, take_handshake


class SepAxiRegDriver:
    """Shared direct-AXI register access for SEP run-control drivers."""

    # Subclasses override this; it labels the access in error messages and the
    # sequence name (e.g. "AES" -> seq names "aes_wr"/"aes_rd").
    _DRIVER_TAG = "AXI"
    # AXI AxSIZE encoding (2 => 4-byte beat). None => the agent's bus width.
    _AXI_SIZE: int | None = 2

    def __init__(self, test, *, logger=None) -> None:
        self.test = test
        self.log = logger if logger is not None else test.logger

    def _resp_text(self, access: str, addr: int, seq: SepAxiAccessSeq, data: int) -> str:
        """Failure text of an access whose response is not OKAY."""
        return (
            f"FAIL-REG-RESP {self._DRIVER_TAG} {access} @0x{addr:08x} "
            f"resp={seq.resp_code}, expected OKAY (0), data=0x{data:x}"
        )

    async def _write_access(self, addr: int, data: int, *, size: int | None, length: int) -> None:
        seq = SepAxiAccessSeq(
            f"{self._DRIVER_TAG.lower()}_wr",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=data,
            length=length,
            size=size,
        )
        await self.test.start_seq(seq)
        if seq.resp_code != RESP_OKAY:
            raise AssertionError(self._resp_text("write", addr, seq, data))

    async def _read_access(self, addr: int, *, size: int | None, length: int) -> int:
        seq = SepAxiAccessSeq(
            f"{self._DRIVER_TAG.lower()}_rd",
            op=SepAxiOp.READ,
            addr=addr,
            length=length,
            size=size,
        )
        await self.test.start_seq(seq)
        if seq.resp_code != RESP_OKAY:
            raise AssertionError(self._resp_text("read", addr, seq, seq.rdata))
        return seq.rdata

    async def _wr(self, addr: int, data: int) -> None:
        await self._write_access(addr, data, size=self._AXI_SIZE, length=4)

    async def _rd(self, addr: int) -> int:
        return await self._read_access(addr, size=self._AXI_SIZE, length=4)

    async def read_byte(self, addr: int) -> int:
        """One 1-byte CPU-LSU read (AxSIZE 0) at ``addr``; returns the addressed byte.

        CTRL-READ-BYTE-AR: the ``s_axi`` AR handshake of the read carries ``addr``,
        AxLEN 0 and AxSIZE 0. The byte value alone does not show the width, because a
        wider read returns the same byte. No other ``s_axi`` read may be in flight.
        """
        from env.sep_fabric_common import lsu_attrs
        from env.sep_fabric_tap import AXPROT_LSU

        seq = SepAxiAccessSeq(
            f"{self._DRIVER_TAG.lower()}_rd8",
            op=SepAxiOp.READ,
            addr=addr,
            length=1,
            size=0,
            prot=AXPROT_LSU,
            attrs=lsu_attrs(addr, size=0),
        )
        task = cocotb.start_soon(capture_addr_handshake("ar"))
        await self.test.start_seq(seq)
        ar = take_handshake(task)
        line = f"{self._DRIVER_TAG} want addr=0x{addr:08x} len=0 size=0, presented " + (
            "none" if ar is None else f"addr=0x{ar['addr']:08x} len={ar['len']} size={ar['size']}"
        )
        if ar is None or (ar["addr"], ar["len"], ar["size"]) != (addr, 0, 0):
            raise AssertionError(f"CTRL-MISSING READ-BYTE-AR: {line}")
        self.log.info("CTRL-READ-BYTE-AR seen: %s", line)
        if seq.resp_code != RESP_OKAY:
            raise AssertionError(self._resp_text("1-byte read", addr, seq, seq.rdata))
        return seq.rdata & 0xFF
