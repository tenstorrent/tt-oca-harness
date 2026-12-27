# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Host side of the ``km_rom_iso`` KM ROM (``tests/km_fw/km_rom_iso.S``).

The ROM is an access server on the Key Manager key bus. Per inbound mailbox
word it issues one access to a destination key aperture, or enters a loop on
that address, and publishes a result word to KM SRAM word0
(``km_sram_word0_o``). This module holds the word encoding, the result layout,
the five key destinations, the eFuse load path, and the two host steps every
user needs: post one mailbox word and wait for the ROM to publish a leg.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_reset_taps import ISO_BENCH
from sep_reg_meta import CHeaderRegBlock, ip_c_header

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_crypto_reset_iso_seq import RST_ABR, RST_AES, RST_HMAC, RST_KMAC, RST_OTBN
from seq_lib.sep_km_mailbox_seq import (
    KM_MBOX_BASE,
    KM_MBOX_WRITE_DATA,
    KM_MBOX_WRITE_SEPARATOR,
)

# Result word layout (km_rom_iso.S).
RESULT_MAGIC = 0xB1
PARK_MARK = 0xFF
PARK_WORD = 0
LOOP_MARK = 0xAA
STORE_LOOP_MARK = 0xAC
BOOT_MARK = 0xBB
# Mailbox word bits [1:0]: 0 one store of 0, 1 one load, 2 the load loop, 3 the
# store loop (a store of 0 to the address forever).
SINGLE_STORE = 0x0
SINGLE_LOAD = 0x1
LOOP_SEL = 0x2
STORE_LOOP_SEL = 0x3
# KM SRAM word1 after a store leg.
STORE_MARK = 0x5A5A_A5A5

# Clocks the host waits for the ROM to publish a leg.
MAX_KM_CYCLES = 60_000


def _km_addr_map() -> dict[str, int]:
    out: dict[str, int] = {}
    text = ip_c_header("key_manager").with_name("key_manager_addr.h").read_text(encoding="utf-8")
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "#define" and parts[1].startswith("KEY_MANAGER_"):
            out[parts[1]] = int(parts[2], 0)
    return out


KM_MAP = _km_addr_map()


@dataclass(frozen=True)
class KmLoadPath:
    """One Key Manager path the ROM loads from: ``load_addr`` is a KM bus address
    whose access crosses bench isolate stage ``stage``."""

    name: str
    load_addr: int
    stage: int


@dataclass(frozen=True)
class KmDest(KmLoadPath):
    """One Key Manager key destination: its key aperture, reset bit and taps.

    ``tap`` is the index of the destination in the KM-BUS key-path vectors
    (0 OTBN, 1 AES, 2 HMAC, 3 KMAC, 4 ABR), bench isolate stage ``8 + tap``.
    ``load_reset`` is the RDL reset of the register at ``load_addr``.
    """

    rst_bit: int
    key_addr: int
    load_reset: int
    gated_rst_port: str
    km_iso_port: str

    @property
    def tap(self) -> int:
        return self.stage - ISO_BENCH.index("km_otbn")

    @property
    def jtag_port(self) -> str:
        return f"{self.name}_jtag_rst_n"


def _dest(name: str, rst_bit: int, ctrl: str = "", ctrl_reg: str = "KEY_CTRL_REG") -> KmDest:
    block = f"{name.upper()}_WRAPPER_KEY"
    header = ip_c_header("key_manager").with_name(f"{name}_wrapper_key.h")
    return KmDest(
        name=name,
        rst_bit=rst_bit,
        key_addr=KM_MAP[f"KEY_MANAGER_{block}_BASE_ADDR"],
        load_addr=KM_MAP[f"KEY_MANAGER_{block}_{ctrl}KEY_CTRL_BASE_ADDR"],
        load_reset=CHeaderRegBlock(block, header).reset(ctrl_reg),
        stage=ISO_BENCH.index(f"km_{name}"),
        gated_rst_port=f"{name}_gated_rst_n_probe_o",
        km_iso_port=f"{name}_km_isolated_probe_o",
    )


# Every store goes to KEY_SHARE0 word 0 (``key_addr``) and every load to
# KEY_CTRL (``load_addr``), which is sw = rw (``<dest>_wrapper_key.rdl``).
DESTS = (
    _dest("aes", RST_AES),
    _dest("kmac", RST_KMAC),
    _dest("otbn", RST_OTBN),
    _dest("hmac", RST_HMAC),
    _dest("abr", RST_ABR, "MLDSA_SEED_", "SEED_CTRL_REG"),
)

# EFUSE_READ_ADDR is sw = rw and a load of it starts no fuse read
# (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl``).
EFUSE_PATH = KmLoadPath(
    name="efuse",
    load_addr=KM_MAP["KEY_MANAGER_OTP_EFUSE_CTRL_EFUSE_READ_ADDR_BASE_ADDR"],
    stage=ISO_BENCH.index("km_efuse"),
)


async def post_iso_word(test, tag: str, word: int) -> None:
    """One inbound mailbox word: separator then data, as the KM images expect."""
    for name, offset, data in (
        ("sep", KM_MBOX_WRITE_SEPARATOR, 1),
        ("data", KM_MBOX_WRITE_DATA, word),
    ):
        seq = SepAxiAccessSeq(
            f"km_iso_{tag}_{name}",
            op=SepAxiOp.WRITE,
            addr=KM_MBOX_BASE + offset,
            wdata=data,
            size=2,
        )
        await test.start_seq(seq)
        assert seq.resp_ok, f"KM mailbox {name} write not OKAY for leg {tag}"


async def await_iso_word(
    test, seq_no: int, what: str, bound: int = MAX_KM_CYCLES, *, must: bool = True
) -> int | None:
    """Poll KM SRAM word0 until the ROM publishes leg ``seq_no``.

    Returns the word. When the bound expires it raises with ``must``, and
    returns None otherwise (the caller grades a leg that does not complete).
    """
    dut = cocotb.top
    word = 0
    for _ in range(bound):
        await RisingEdge(dut.clk_i)
        # The word can be unknown before the ROM's first store; the poll
        # tolerates that, and the returned word is re-read as fully known.
        word = test.rd(dut.km_sram_word0_o, allow_unknown=True)
        if (word >> 24) == RESULT_MAGIC and ((word >> 16) & 0xFF) == seq_no:
            return test.rd(dut.km_sram_word0_o)
    if must:
        raise AssertionError(
            f"KM image liveness FAIL: KM SRAM word0=0x{word:08x} after {bound} cycles "
            f"(leg {seq_no} [{what}] never published; the KM image did not reach that leg)"
        )
    return None
