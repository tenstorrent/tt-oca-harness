# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The scratch SRAM SECDED corrects a stored single-bit error and refuses a double-bit one.

Each SRAM word is stored as 64 data bits and 8 Hsiao check bits; a read corrects a
single-bit error and writes the corrected word back, a double-bit error answers
SLVERR, a write with a partial strobe is a read-modify-write that leaves a
double-bit-error word unchanged and answers SLVERR, and each error pulses
``sram_ecc_ce`` or ``sram_ecc_ue`` of ``sep_ras_o`` (``doc/integrator/src/smu-sep.adoc``,
lines 101-106; ``hw/ip/memory_interface/README.adoc``, ECC; ``hw/sys/sep/rtl/sep_pkg.sv``,
``sep_ras_t`` field comments).

Run mode: no_cpu with +skip_fuse_sense. Every access is a single-beat CPU-LSU access
(``SepAxiAccessSeq``). Each leg works on its own drawn word: an 8-byte write of a drawn
value, then a backdoor error in the 72-bit macro array word (``sep_mem_backdoor``), then
the access the leg grades. ``sep_ras_probe_o`` is watched from the first write of the
leg to ``SETTLE_CLOCKS`` after its last access, so a pulse of a clean access counts
against the leg.

Checks (each logs a PASS or FAIL line; the leaf fails once after the last leg):
  CHK-SRAM-ECC-CE-DATA  one data bit flipped: an 8-byte read answers OKAY with the
                        written value, ``sram_ecc_ce`` rises once for one clock and
                        ``sram_ecc_ue`` stays 0, and afterwards the macro word is
                        ``sram_ecc_word(value)`` (corrected and written back).
  CHK-SRAM-ECC-CE-CHECK the same with one check bit (bits 71:64) flipped.
  CHK-SRAM-ECC-UE-READ  two bits flipped: the read answers SLVERR, ``sram_ecc_ue``
                        rises once for one clock, ``sram_ecc_ce`` stays 0, and the
                        macro word still holds the two flipped bits.
  CHK-SRAM-ECC-UE-RMW   two bits flipped, then a write with a partial strobe: the write
                        answers SLVERR, ``sram_ecc_ue`` rises once, ``sram_ecc_ce`` stays
                        0, and the macro word is unchanged.
  CHK-SRAM-ECC-RMW      a write with a partial strobe over a clean word answers OKAY,
                        raises neither field, stores the merged value with its check
                        bits, and an 8-byte read returns the merged value with OKAY.
  CHK-SRAM-ECC-RMW-CE   one data bit flipped in a byte the strobe does not select, then
                        a write with a partial strobe: OKAY, ``sram_ecc_ce`` rises once,
                        and the macro word is ``sram_ecc_word`` of the written value
                        merged with the new bytes, so the flipped bit is corrected.
Control: CTRL-SRAM-ECC-INJECT, per leg: the macro word holds ``sram_ecc_word(value)``
after the 8-byte write and that word with the drawn bits flipped after the backdoor
write. A missing control fails the leaf at once.

The graded window (owner code of this test) is open around the legs, so
``sep_ras_cg`` samples the rises of ``sram_ecc_ce`` and ``sram_ecc_ue``.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import SepBitWatch
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_mem_backdoor import SRAM_BASE, SRAM_WORD_BYTES, SRAM_WORDS, sram_array, sram_ecc_word
from env.sep_ras_map import check_tap_width, ras_bit
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq

TEST = "sep_sram_ecc_test"

OKAY, SLVERR = 0, 2
RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
WORD_BITS = 72
DATA_BITS = 64
RAS_FIELDS = ("sram_ecc_ce", "sram_ecc_ue")
# Environment choice: clocks after the last access of a leg before the macro word and
# the RAS record are read; the write-back and the pulse follow the read data within
# three clocks.
SETTLE_CLOCKS = 8

LEGS = ("CE-DATA", "CE-CHECK", "UE-READ", "UE-RMW", "RMW", "RMW-CE")


def merge(old: int, new: int, offset: int, length: int) -> int:
    """``old`` with bytes ``offset`` to ``offset + length - 1`` taken from ``new``."""
    lanes = ((1 << (8 * length)) - 1) << (8 * offset)
    return (old & ~lanes) | ((new << (8 * offset)) & lanes)


class _Plan:
    """Seeded draws of every leg: word, value, flipped bits and partial write."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        words = rng.sample(range(SRAM_WORDS), len(LEGS))
        self.legs: dict[str, dict] = {}
        for leg, w in zip(LEGS, words):
            value = 0
            while value == 0:
                value = rng.getrandbits(DATA_BITS)
            offset = rng.randrange(SRAM_WORD_BYTES)
            length = rng.randrange(1, min(SRAM_WORD_BYTES - offset, SRAM_WORD_BYTES - 1) + 1)
            if leg == "CE-DATA":
                bits = [rng.randrange(DATA_BITS)]
            elif leg == "CE-CHECK":
                bits = [rng.randrange(DATA_BITS, WORD_BITS)]
            elif leg in ("UE-READ", "UE-RMW"):
                bits = rng.sample(range(WORD_BITS), 2)
            elif leg == "RMW-CE":
                kept = [b for b in range(DATA_BITS) if not offset <= b // 8 < offset + length]
                bits = [rng.choice(kept)]
            else:
                bits = []
            self.legs[leg] = {
                "addr": SRAM_BASE + w * SRAM_WORD_BYTES,
                "value": value,
                "bits": sorted(bits),
                "offset": offset,
                "length": length,
                "data": rng.getrandbits(8 * length),
            }

    def lines(self) -> list[str]:
        return [
            f"{leg} @0x{p['addr']:08x} value=0x{p['value']:016x} bits={p['bits']} "
            f"partial=off{p['offset']}/len{p['length']}/0x{p['data']:0{2 * p['length']}x}"
            for leg, p in self.legs.items()
        ]


@pyuvm.test()
class sep_sram_ecc_test(sep_base_test):
    """Stored SRAM errors: correction with write-back, SLVERR refusal and RAS pulses."""

    required_evidence = tuple(f"CHK-SRAM-ECC-{leg}" for leg in LEGS)

    async def _write(self, addr: int, data: int, length: int, *, expect_err: bool) -> int:
        seq = SepAxiAccessSeq(
            f"ecc_wr_0x{addr:08x}_l{length}",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=data,
            length=length,
            expect_error=expect_err,
        )
        await self.start_seq(seq)
        if seq.timed_out:
            raise AssertionError(f"SRAM write @0x{addr:08x} len{length} timed out")
        return seq.resp_code

    async def _read(self, addr: int, *, expect_err: bool) -> tuple[int, int]:
        seq = SepAxiAccessSeq(
            f"ecc_rd_0x{addr:08x}",
            op=SepAxiOp.READ,
            addr=addr,
            length=SRAM_WORD_BYTES,
            expect_error=expect_err,
        )
        await self.start_seq(seq)
        if seq.timed_out:
            raise AssertionError(f"SRAM read @0x{addr:08x} timed out")
        return seq.resp_code, seq.rdata

    async def _stored(self, widx: int) -> int:
        await ReadOnly()
        word = int(self.mem[widx].value)
        await RisingEdge(cocotb.top.clk_i)
        return word

    async def _inject(self, leg: str, p: dict) -> int:
        """Write the leg value, flip its bits by backdoor; return the stored word."""
        widx = (p["addr"] - SRAM_BASE) // SRAM_WORD_BYTES
        clean = sram_ecc_word(p["value"])
        code = await self._write(p["addr"], p["value"], SRAM_WORD_BYTES, expect_err=False)
        before = await self._stored(widx)
        flip = sum(1 << b for b in p["bits"])
        await FallingEdge(cocotb.top.clk_i)
        self.mem[widx].value = before ^ flip
        await RisingEdge(cocotb.top.clk_i)
        after = await self._stored(widx)
        fields = (
            f"seed={self.seed} leg={leg} @0x{p['addr']:08x} bits={p['bits']} "
            f"wresp={RESP_NAME.get(code, code)} before=0x{before:018x} want=0x{clean:018x} "
            f"after=0x{after:018x} want=0x{clean ^ flip:018x}"
        )
        if code != OKAY or before != clean or after != clean ^ flip:
            msg = f"CTRL-MISSING SRAM-ECC-INJECT: {fields}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-SRAM-ECC-INJECT seen: %s", fields)
        return after

    async def _leg(self, leg: str, p: dict) -> None:
        addr, value = p["addr"], p["value"]
        widx = (addr - SRAM_BASE) // SRAM_WORD_BYTES
        merged = merge(value, p["data"], p["offset"], p["length"])
        mark = self.ras.mark()
        stored = await self._inject(leg, p)
        rdata = None
        if leg.startswith("CE-") or leg == "UE-READ":
            want_resp = SLVERR if leg == "UE-READ" else OKAY
            code, rdata = await self._read(addr, expect_err=want_resp != OKAY)
        else:
            want_resp = SLVERR if leg == "UE-RMW" else OKAY
            code = await self._write(
                addr + p["offset"], p["data"], p["length"], expect_err=want_resp != OKAY
            )
            if want_resp == OKAY:
                rcode, rdata = await self._read(addr, expect_err=False)
                code = max(code, rcode)
        await ClockCycles(cocotb.top.clk_i, SETTLE_CLOCKS)
        final = await self._stored(widx)
        rises = {f: self.ras.rises_since(mark, f) for f in RAS_FIELDS}
        highs = {f: self.ras.high_clocks_since(mark, f) for f in RAS_FIELDS}

        want_ce = int(leg.startswith("CE-") or leg == "RMW-CE")
        want_ue = int(leg.startswith("UE-"))
        if leg.startswith("UE-"):
            want_word, want_rdata = stored, None
        elif leg.startswith("CE-"):
            want_word, want_rdata = sram_ecc_word(value), value
        else:
            want_word, want_rdata = sram_ecc_word(merged), merged
        ok = (
            code == want_resp
            and (want_rdata is None or rdata == want_rdata)
            and rises == {"sram_ecc_ce": want_ce, "sram_ecc_ue": want_ue}
            and highs == rises
            and final == want_word
        )
        line = (
            f"seed={self.seed} @0x{addr:08x} value=0x{value:016x} bits={p['bits']} "
            + (
                f"partial=off{p['offset']}/len{p['length']}/0x{p['data']:0{2 * p['length']}x} "
                if "RMW" in leg
                else ""
            )
            + f"resp={RESP_NAME.get(code, code)} want={RESP_NAME[want_resp]} "
            + ("" if rdata is None else f"rdata=0x{rdata:016x} ")
            + ("" if want_rdata is None else f"want_rdata=0x{want_rdata:016x} ")
            + f"ce_rises={rises['sram_ecc_ce']} ue_rises={rises['sram_ecc_ue']} "
            f"ce_high={highs['sram_ecc_ce']} ue_high={highs['sram_ecc_ue']} "
            f"want_ce={want_ce} want_ue={want_ue} "
            f"stored=0x{stored:018x} final=0x{final:018x} want_final=0x{want_word:018x}"
        )
        if ok:
            self.logger.info("CHK-SRAM-ECC-%s PASS: %s", leg, line)
            self.n_checks += 1
        else:
            msg = f"CHK-SRAM-ECC-{leg} FAIL: {line}"
            self.logger.error(msg)
            self.fails.append(msg)

    async def run_scenario(self) -> None:
        self.seed = self.random_seed()
        plan = _Plan(self.seed)
        self.logger.info("SEED seed=%d", self.seed)
        for line in plan.lines():
            self.logger.info("DRAW %s", line)
        self.logger.info("ENV settle=%d clk", SETTLE_CLOCKS)
        self.n_checks = 0
        self.fails: list[str] = []
        await self.bring_up_no_cpu()
        self.mem = sram_array()
        check_tap_width(cocotb.top.sep_ras_probe_o)
        self.ras = SepBitWatch(
            cocotb.top.sep_ras_probe_o,
            {f: ras_bit(f) for f in RAS_FIELDS},
            name="sep_ras_probe_o",
        ).start()
        await RisingEdge(cocotb.top.clk_i)
        open_graded_window(TEST, self.logger)
        try:
            for leg, p in plan.legs.items():
                await self._leg(leg, p)
        finally:
            close_graded_window(self.logger)
        await self.ras.stop()
        if self.fails:
            raise AssertionError("; ".join(self.fails))
        self.result_pass(TEST, self.seed, self.n_checks)
