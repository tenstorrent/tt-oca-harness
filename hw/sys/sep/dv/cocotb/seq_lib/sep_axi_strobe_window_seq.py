# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Narrow-write byte masking, and logged OTBN memory-window readback.

**Narrow writes.** A write whose ``AxSIZE`` is smaller than the bus beat
asserts only some byte lanes. The addressed bytes must take the new value and
every other byte of the word must be bit-identical to what was there before.
A shadow copy of the word is kept in Python and compared after each write, so
a conversion stage that widens the strobe, drops it, or writes the whole beat
fails here rather than looking like a normal write. The AW handshake of each
narrow write on the ``s_axi`` port must carry the issued address and
``AxSIZE``, and its W handshake WSTRB on the addressed byte lanes only
(CTRL-STROBE-AW), so the compare grades a write of the drawn size.

**Memory windows.** The OTBN DMEM and IMEM windows sit behind an SRAM-style
adapter. In the no_cpu run OTBN stays in its post-reset internal wipe, where
the OTBN register text states that a read returns 0 and a write is ignored.
Each window write and readback is logged (``observe_window``), not graded,
under the OTBN wipe-state memory access exception
(docs/test_contracts/smoke_uvm.adoc).

Narrow-write targets are the scratch banks (safe to scribble, not restored).
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import RESP_CODE
from env.sep_seeded_rng import SepSeededRng
from sep_reg_meta import sym

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_addr_handshake, take_handshake
from seq_lib.sep_otbn_mem_smoke_seq import (
    OTBN_ADDR_STATUS,
    OTBN_STATUS_BUSY_SEC_WIPE_INT,
    OTBN_STATUS_MASK,
)

RESP_OKAY = RESP_CODE["OKAY"]

# AxSIZE encodings: 0 = 1 byte, 1 = 2 bytes, 2 = 4 bytes.
SIZE_BYTES = {0: 1, 1: 2, 2: 4}
# Bytes in one s_axi data beat.
BEAT_BYTES = 8

# Scratch words are plain RW storage in the SEP local map. Not restored:
# nothing downstream reads them back.
SCRATCH_COLD_0 = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_0__REG_ADDR")
SCRATCH_WARM_0 = sym("SEP_SCRATCH_WRAP_SCRATCH_WARM_SCRATCH_0__REG_ADDR")

# Memory-mapped windows: apertures behind an SRAM-style adapter rather than a
# register adapter.
# The KMAC STATE window is gated by the engine's own configuration and refuses
# a bare CSR-path write, so a probe there tests KMAC bring-up rather than the
# read mask; it is not a target here.
WINDOWS: tuple[tuple[str, int], ...] = (
    ("otbn_dmem", sym("OTBN_DMEM_MEM_BASE_ADDR")),
    ("otbn_imem", sym("OTBN_IMEM_MEM_BASE_ADDR")),
)


@dataclass(frozen=True)
class NarrowWrite:
    """One narrow write: byte offset within the word, and the AxSIZE."""

    addr: int  # word-aligned base
    byte_off: int  # 0..3, which byte lane the write targets
    size: int  # AxSIZE encoding
    value: int  # value to write, already narrowed
    prime: int  # word value staged before the write


@dataclass(frozen=True)
class WindowProbe:
    name: str
    addr: int
    value: int


class SepAxiStrobeWindowCfg:
    """Seeded narrow writes on scratch, plus one window probe per aperture."""

    def __init__(self, seed: int) -> None:
        self.seed = seed
        rng = SepSeededRng(seed)

        writes: list[NarrowWrite] = []
        for base in (SCRATCH_COLD_0, SCRATCH_WARM_0):
            # Every AxSIZE at every legal lane offset, every seed: the size and
            # alignment axes are small enough to walk exhaustively, so every
            # size and lane runs on every seed. The seed varies the data, not
            # whether a case is covered.
            slots = [
                (size, off) for size in sorted(SIZE_BYTES) for off in range(0, 4, SIZE_BYTES[size])
            ]
            for size, byte_off in slots:
                nbytes = SIZE_BYTES[size]
                prime = rng.getrandbits(32)
                val = rng.getrandbits(8 * nbytes)
                # Force a difference so the write is observable: a value equal
                # to what is already there proves nothing about the strobe.
                cur = (prime >> (8 * byte_off)) & ((1 << (8 * nbytes)) - 1)
                if val == cur:
                    val ^= 1
                writes.append(NarrowWrite(base, byte_off, size, val, prime))
        self.writes = tuple(writes)

        self.windows = tuple(
            WindowProbe(name, base, rng.getrandbits(32) or 0xA5A5_5A5A) for name, base in WINDOWS
        )

    def summary(self) -> str:
        by_size: dict[int, int] = {}
        for w in self.writes:
            by_size[SIZE_BYTES[w.size]] = by_size.get(SIZE_BYTES[w.size], 0) + 1
        sizes = " ".join(f"{k}B={v}" for k, v in sorted(by_size.items()))
        return (
            f"seed={self.seed} narrow_writes={len(self.writes)} [{sizes}] "
            f"windows={len(self.windows)}"
        )


async def capture_wstrb() -> int:
    """WSTRB of the next W handshake on s_axi, sampled at the TB master port."""
    dut = cocotb.top
    while True:
        await RisingEdge(dut.clk_i)
        if dut.s_axi_wvalid.value == 1 and dut.s_axi_wready.value == 1:
            return int(dut.s_axi_wstrb.value)


def expected_after_narrow(prime: int, w: NarrowWrite) -> int:
    """Word value a correct narrow write leaves behind.

    Derived from the AXI rule that only the addressed byte lanes are written,
    not from anything the DUT reported.
    """
    nbytes = SIZE_BYTES[w.size]
    lane_mask = ((1 << (8 * nbytes)) - 1) << (8 * w.byte_off)
    return ((prime & ~lane_mask) | ((w.value << (8 * w.byte_off)) & lane_mask)) & 0xFFFF_FFFF


class SepAxiStrobeWindow:
    """Drives the narrow writes and window probes, reporting failures."""

    def __init__(self, test) -> None:
        self.test = test
        self.narrow_ok = 0
        self.aw_seen = 0
        self.otbn_status = 0

    # The readback masks to 32 bits, which covers every field of the addressed
    # register. No addressed register has a 4-byte-adjacent neighbour, so each
    # addressed register owns its 64-bit beat; its field is bits [31:0] (SCRATCH
    # is a 64-bit register, sep_scratch.rdl:10-20) and bytes 4-7 hold no field.
    # A strobe widened past the addressed lanes has no second register to
    # corrupt, and the addressed-word compare below is the whole contract.
    async def _rd(self, addr: int, *, size: int = 2, ungraded: bool = False) -> tuple[int, int]:
        seq = SepAxiAccessSeq(
            f"sw_rd_0x{addr:08x}",
            op=SepAxiOp.READ,
            addr=addr,
            length=SIZE_BYTES[size],
            size=size,
            allow_ungraded_read_resp=ungraded,
        )
        await self.test.start_seq(seq)
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF

    async def _wr(self, addr: int, data: int, *, size: int = 2, tolerate: bool = False) -> int:
        # tolerate maps to allow_unverified_write_resp: the sequence grades the
        # write by readback, and a refused window write is a skip, not a failure.
        seq = SepAxiAccessSeq(
            f"sw_wr_0x{addr:08x}",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=data,
            length=SIZE_BYTES[size],
            size=size,
            allow_unverified_write_resp=tolerate,
        )
        await self.test.start_seq(seq)
        return seq.resp_code

    async def stage(self, w: NarrowWrite) -> str | None:
        """Write the prime word and read it back. None when the word holds it.

        The read-back is the old word of the narrow write that follows: the
        FCOV merge sampler takes the last read of the word as that old value.
        """
        resp = await self._wr(w.addr, w.prime)
        if resp != RESP_OKAY:
            return f"prime write 0x{w.addr:08x} resp={resp}"
        resp, staged = await self._rd(w.addr)
        if resp != RESP_OKAY:
            return f"prime read 0x{w.addr:08x} resp={resp}"
        if staged != w.prime:
            # Not a strobe failure: the word did not hold the prime at all.
            return (
                f"0x{w.addr:08x} prime 0x{w.prime:08x} read back 0x{staged:08x};"
                " the narrow-write compare needs a known starting word"
            )
        return None

    async def narrow(self, w: NarrowWrite) -> str | None:
        """None when the narrow write touched only its own byte lanes.

        Runs after ``stage`` returned None for the same ``w``. CTRL-STROBE-AW:
        ``aw_seen`` counts the writes that s_axi presented at the drawn address
        and AxSIZE with WSTRB on the addressed byte lanes only; a write that did
        not logs ``CTRL-MISSING STROBE-AW`` and fails the leaf.
        """
        nbytes = SIZE_BYTES[w.size]
        addr = w.addr + w.byte_off
        aw_task = cocotb.start_soon(capture_addr_handshake("aw"))
        w_task = cocotb.start_soon(capture_wstrb())
        resp = await self._wr(addr, w.value, size=w.size)
        aw = take_handshake(aw_task)
        strb = take_handshake(w_task)
        want_strb = ((1 << nbytes) - 1) << (addr % BEAT_BYTES)
        if aw is None or aw["addr"] != addr or aw["size"] != w.size or strb != want_strb:
            msg = (
                f"CTRL-MISSING STROBE-AW: drawn addr=0x{addr:08x} size={w.size} ({nbytes}B) "
                f"wstrb=0x{want_strb:02x}, presented aw={aw} wstrb={strb}"
            )
            self.test.logger.error(msg)
            raise AssertionError(msg)
        self.aw_seen += 1
        self.test.logger.info(
            "CTRL-STROBE-AW seen: addr=0x%08x size=%d (%dB) at the s_axi AW handshake",
            aw["addr"],
            aw["size"],
            nbytes,
        )
        if resp != RESP_OKAY:
            return f"narrow write 0x{w.addr + w.byte_off:08x} size={nbytes}B resp={resp}"
        resp, after = await self._rd(w.addr)
        if resp != RESP_OKAY:
            return f"post-write read 0x{w.addr:08x} resp={resp}"

        want = expected_after_narrow(w.prime, w)
        if after != want:
            lane_mask = ((1 << (8 * nbytes)) - 1) << (8 * w.byte_off)
            spilled = (after ^ want) & ~lane_mask & 0xFFFF_FFFF
            detail = (
                f"bytes outside the addressed lane(s) changed by 0x{spilled:08x}"
                if spilled
                else "addressed lane did not take the value"
            )
            return (
                f"0x{w.addr:08x} {nbytes}B write of 0x{w.value:x} at byte "
                f"{w.byte_off}: prime 0x{w.prime:08x} -> 0x{after:08x}, "
                f"expected 0x{want:08x} ({detail})"
            )
        self.narrow_ok += 1
        return None

    async def check_otbn_busy(self) -> None:
        """Require OTBN STATUS to read BUSY_SEC_WIPE_INT before the window probes.

        CTRL-OTBN-MEM-PRECOND: any other status field logs CTRL-MISSING and
        fails the leaf. The scoreboard grades the STATUS read response OKAY.
        """
        _, raw = await self._rd(OTBN_ADDR_STATUS)
        self.otbn_status = raw
        st = raw & OTBN_STATUS_MASK
        fields = (
            f"status=0x{raw:08x} status_code=0x{st:02x} "
            f"expect=0x{OTBN_STATUS_BUSY_SEC_WIPE_INT:02x}"
        )
        if st != OTBN_STATUS_BUSY_SEC_WIPE_INT:
            self.test.logger.error("CTRL-MISSING OTBN-MEM-PRECOND: %s", fields)
            raise AssertionError(f"CTRL-MISSING OTBN-MEM-PRECOND: {fields}")
        self.test.logger.info("CTRL-OTBN-MEM-PRECOND seen: %s", fields)

    async def observe_window(self, p: WindowProbe) -> None:
        """Write and read back a window and log the result without grading it.

        Runs after ``check_otbn_busy``. While OTBN is busy, the OTBN register
        text states that a memory read returns 0 and a write is ignored; during
        the post-reset internal wipe the result is accepted as logged only (OTBN
        wipe-state memory access exception, docs/test_contracts/smoke_uvm.adoc).
        The responses and the readback are logged on INFO-OTBN-MEM-BUSY-ACCESS.
        """
        wr_resp = await self._wr(p.addr, p.value, tolerate=True)
        rd_resp, got = await self._rd(p.addr, ungraded=True)
        self.test.logger.info(
            "INFO-OTBN-MEM-BUSY-ACCESS status=0x%08x window=%s addr=0x%08x wr_resp=%d "
            "rd_resp=%d written=0x%08x readback=0x%08x",
            self.otbn_status,
            p.name,
            p.addr,
            wr_resp,
            rd_resp,
            p.value,
            got,
        )


def _selftest() -> None:
    # The expectation model is pure arithmetic; pin it against hand values.
    w = NarrowWrite(0x1000, byte_off=1, size=0, value=0xAB, prime=0x1122_3344)
    assert expected_after_narrow(0x1122_3344, w) == 0x1122_AB44, (
        f"{expected_after_narrow(0x1122_3344, w):08x}"
    )
    w2 = NarrowWrite(0x1000, byte_off=2, size=1, value=0xBEEF, prime=0x1122_3344)
    assert expected_after_narrow(0x1122_3344, w2) == 0xBEEF_3344, (
        f"{expected_after_narrow(0x1122_3344, w2):08x}"
    )
    w4 = NarrowWrite(0x1000, byte_off=0, size=2, value=0xDEADBEEF, prime=0)
    assert expected_after_narrow(0, w4) == 0xDEAD_BEEF

    cfg = SepAxiStrobeWindowCfg(1)
    # 4x1B + 2x2B + 1x4B per target, two targets.
    assert len(cfg.writes) == 14, f"{len(cfg.writes)} narrow writes"
    assert len(cfg.windows) == len(WINDOWS), f"{len(cfg.windows)} windows"
    for w in cfg.writes:
        nb = SIZE_BYTES[w.size]
        assert w.byte_off % nb == 0, f"unaligned narrow beat: {w}"
        assert w.byte_off + nb <= 4, f"narrow beat runs past the word: {w}"
        assert w.value < (1 << (8 * nb)), f"value wider than the beat: {w}"
        # The write must be observable, or the compare proves nothing.
        assert expected_after_narrow(w.prime, w) != w.prime, (
            f"narrow write leaves the word unchanged: {w}"
        )

    # The size and lane axes are exhaustive on every seed; only data varies.
    def shape(c):
        return sorted((w.addr, w.byte_off, w.size) for w in c.writes)

    c1, c2 = SepAxiStrobeWindowCfg(1), SepAxiStrobeWindowCfg(2)
    assert shape(c1) == shape(c2), "size/lane coverage moved with the seed"
    assert {SIZE_BYTES[w.size] for w in c2.writes} == {1, 2, 4}, (
        "a seed produced no 1-byte write; the strobe axis must not be seeded"
    )
    assert [w.prime for w in c1.writes] != [w.prime for w in c2.writes], (
        "seed did not vary the data"
    )


_selftest()
