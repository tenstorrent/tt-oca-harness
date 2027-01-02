# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The scratch SRAM SECDED corrects a stored single-bit error and refuses a double-bit one.

Each SRAM word is stored as 64 data bits and 8 Hsiao check bits; a read corrects a
single-bit error and writes the corrected word back, a double-bit error answers
SLVERR, a write with a partial strobe is a read-modify-write that leaves a
double-bit-error word unchanged and answers SLVERR, and each error pulses
``sram_ecc_ce`` or ``sram_ecc_ue`` of ``sep_ras_o`` (``doc/integrator/src/smu-sep.adoc``,
lines 111-116; ``hw/ip/memory_interface/README.adoc``, ECC; ``hw/sys/sep/rtl/sep_pkg.sv``,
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
                        bits, and an 8-byte read after that returns the merged value
                        with OKAY and raises neither field.
  CHK-SRAM-ECC-RMW-CE   one data bit flipped in a byte the strobe does not select, then
                        a write with a partial strobe: OKAY, ``sram_ecc_ce`` rises once,
                        and the macro word is ``sram_ecc_word`` of the written value
                        merged with the new bytes, so the flipped bit is corrected.
                        The word and both fields are sampled before the 8-byte read,
                        which returns the merged value with OKAY and raises neither
                        field, so a read that corrects the word does not pass for the
                        write.
  CHK-SRAM-ECC-RACE     one data bit flipped, then an 8-byte read and an 8-byte write of a
                        new value to the word started on the CPU-LSU master together,
                        the write offset from the read by each of ``RACE_OFFSETS``
                        clocks: both answer OKAY, the read returns the corrected stored
                        value if the macro read comes before the macro write and the new
                        value otherwise, ``sram_ecc_ce`` rises once in the first case and not
                        in the second, and the macro word ends as ``sram_ecc_word(new)``,
                        so a write-back of the corrected old word never undoes the
                        write (``hw/ip/memory_interface/README.adoc``, ECC: the
                        write-back is skipped when a write to the same word was issued
                        after the read).
  CHK-SRAM-ECC-LATE     after the last race attempt, the macro word of each uncorrectable leg
                        still holds its word with the two flipped bits, and the rises
                        of each RAS field from the first leg to then equal the sum the
                        legs and race attempts expect, so a write-back or a pulse that
                        comes after a leg's ``SETTLE_CLOCKS`` window fails
                        (``hw/ip/memory_interface/README.adoc``, ECC, does not bound
                        the read-path write-back).
Controls: CTRL-SRAM-ECC-INJECT, per leg and race attempt: the macro word holds
``sram_ecc_word(value)`` after the 8-byte write and that word with the drawn bits
flipped after the backdoor write. CTRL-SRAM-ECC-RACE-WINDOW: at least one race attempt
has its macro write request (PR-SRAM-MACRO) one clock after the macro read request of
the word, the clock on which that read returns, so the skip is exercised. A missing
control fails the leaf.

Reset zeroing (``hw/ip/memory_interface/README.adoc``, Reset initialization;
``hw/sys/sep/doc/reset_controller.adoc``, ``sep_reset_no`` and ``sep_cpu_reset_no``): after
each SEP reset the SRAM interface writes the zero codeword (72'h0) to every word, one per
clock, and grants no request meanwhile, so an access waits until it is done; the CPU reset
is ``sep_reset_n`` ANDed with ``wdt_rst_ni``, and a CPU-only reset keeps the SRAM. The legs
run around the ECC legs: the zeroing of the power-on reset, the narrow write, the ECC legs,
a ``wdt_rst_ni`` pulse, an ``rst_ni`` cold reset, a cold reset on each RAS pulse, and a
cold reset inside a zeroing pass.
  CHK-SRAM-INIT-TIME    for the power-on reset, the cold reset and the reset on each RAS
                        pulse: ``pr_sram_init_done_o`` rises SRAM_WORDS ``clk_i`` edges
                        after ``dbg_sep_reset_n_o`` rises, and ``sep_cpu_reset_n_o`` reads
                        1 on every edge from that release to the edge init done rises.
  CHK-SRAM-INIT-ZERO    before the power-on reset and the cold reset release, every SRAM
                        macro word holds a seeded nonzero codeword; after it, on the
                        falling edge after init done, every word reads 72'h0.
  CHK-SRAM-INIT-STALL   an 8-byte inbound (``m_axi``) write and an 8-byte CPU-LSU write to
                        another word, both issued while ``pr_sram_init_done_o`` reads 0,
                        complete OKAY after it rises, and an inbound read and a CPU-LSU
                        read return the written values with OKAY.
  CHK-SRAM-INIT-NARROW  after the power-on zeroing, a 4-byte CPU-LSU write to a word no
                        access wrote answers OKAY, an 8-byte read returns the written
                        bytes with the other four bytes 0, the macro word is
                        ``sram_ecc_word`` of that value, and neither RAS field rises.
  CHK-SRAM-INIT-CLEAR   a word planted by backdoor with a double-bit error before the
                        cold reset reads 72'h0 after it, and a 4-byte write to it then
                        answers OKAY and reads back as for CHK-SRAM-INIT-NARROW.
  CHK-SRAM-INIT-KEEP    a word written before a ``wdt_rst_ni`` pulse holds its stored word
                        and reads back with OKAY after it; ``pr_sram_init_done_o`` and
                        ``pr_sram_memif_rst_n_o`` read 1 on every clock from the fall to
                        KEEP_WATCH clocks after the release. Control: ``sep_cpu_reset_n_o``
                        reads 0 in the pulse and 1 again after it.
  CHK-SRAM-INIT-RESTART ``rst_ni`` falls a drawn number of clocks after a release, with init
                        done still 0, and every macro word gets a seeded nonzero codeword
                        while it is low: after the next release ``pr_sram_init_done_o``
                        rises SRAM_WORDS ``clk_i`` edges after ``dbg_sep_reset_n_o``,
                        the macro request at the release edge is a write of word 0, and
                        every word reads 72'h0, so the pass starts again at word 0.
RAS outputs and reset (``doc/integrator/src/smu-sep.adoc``, lines 111-116: each error pulses
its field; ``hw/ip/memory_interface/README.adoc``, Reset initialization):
  CHK-RAS-QUIET-RST     from the clock after the first ``clk_i`` edge with ``rst_ni`` low to
                        the first ECC leg no word holds an error, and neither RAS field is
                        high on any clock.
                        Control in the same check: the CE-DATA leg reads ``sram_ecc_ce`` high
                        and the UE-READ leg reads ``sram_ecc_ue`` high.
  CHK-RAS-PULSE-RST     once per field: ``rst_ni`` falls half a clock after the edge that
                        samples the field high, and the field is high on one clock in total
                        up to the end of the hold. A leg that does not sample the field high
                        before ``rst_ni`` falls fails.
Controls: CTRL-SRAM-INIT-FILL: every word reads its nonzero fill back, and the reset it
precedes has not released yet. CTRL-SRAM-INIT-PLANT: the planted word reads back before
the cold reset.

The graded window (owner code of this test) is open around the legs, so
``sep_ras_cg`` samples the rises of ``sram_ecc_ce`` and ``sram_ecc_ue``.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.handle import Immediate
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, Timer, with_timeout
from cocotb.utils import get_sim_time
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import BitMark, SepBitWatch
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_mem_backdoor import (
    SRAM_BASE,
    SRAM_WORD_BYTES,
    SRAM_WORDS,
    sram_array,
    sram_ecc_word,
    wait_sram_init_done,
)
from env.sep_ras_map import check_tap_width, ras_bit
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter, SepInboundFilterCfg

TEST = "sep_sram_ecc_test"

OKAY, SLVERR = 0, 2
RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
WORD_BITS = 72
DATA_BITS = 64
RAS_FIELDS = ("sram_ecc_ce", "sram_ecc_ue")
# Clocks after the last access of a leg before the macro word and the RAS record are
# read. A read-modify-write takes READ_FLOP_STAGES + 2 clocks and the corrected-word
# write-back follows the read data (hw/ip/memory_interface/README.adoc, ECC). The SEP
# SRAM read flop stage count CFG.SEP_SRAM_READ_FLOP_STAGES is 0 by default
# (doc/integrator/src/smu-composition.adoc). The margin is an environment choice that
# also covers the RAS pulse to sep_ras_probe_o.
SRAM_READ_FLOP_STAGES = 0
SETTLE_MARGIN_CLOCKS = 6
SETTLE_CLOCKS = SRAM_READ_FLOP_STAGES + 2 + SETTLE_MARGIN_CLOCKS

LEGS = ("CE-DATA", "CE-CHECK", "UE-READ", "UE-RMW", "RMW", "RMW-CE")
INIT_CHECKS = ("TIME", "ZERO", "STALL", "NARROW", "CLEAR", "KEEP", "RESTART")
# SEP reset releases in run order. INIT_EPOCHS are filled before the release and swept
# after the pass; every epoch of TIMED_EPOCHS runs a whole pass.
INIT_EPOCHS = ("power_on", "cold_reset")
TIMED_EPOCHS = (*INIT_EPOCHS, "ras_pulse_ce", "ras_pulse_ue")
EPOCHS = (*TIMED_EPOCHS, "restart_cut", "restart")
NARROW_BYTES = 4
# AxPROT of the inbound accesses: non-secure, which the filter entry allows (allow_ns).
PROT_INBOUND = 0b010
INBOUND_AXI_ID = 1
FILTER_ENTRY = 0
# Environment choices (logged): clocks of the wdt_rst_ni pulse, clocks after its release
# that init done and the SRAM interface reset are watched, and the CPU reset rise bound.
WDT_HOLD = 20
KEEP_WATCH = 64
CPU_RISE_BOUND = 64
# Environment choices: rst_ni hold of the RAS pulse and restart resets, the bound from a
# read start to its RAS pulse, the bound from clock start to an edge with rst_ni low, and
# the range of the clock of the zeroing pass at which the restart reset falls. The range
# starts after the settle clocks of ``resense`` and ends before the pass does.
RST_HOLD = 20
RAS_PULSE_BOUND = 256
RST_LOW_BOUND = 1_000
CUT_RANGE = (1_000, SRAM_WORDS - 1_000)

# Environment choice: start of the race write minus start of the race read, in clocks.
# The span covers the read and write paths of the CPU-LSU master to the macro.
RACE_OFFSETS = tuple(range(-4, 5))
RACE_NS = 50_000  # completion bound of one race access


def merge(old: int, new: int, offset: int, length: int) -> int:
    """``old`` with bytes ``offset`` to ``offset + length - 1`` taken from ``new``."""
    lanes = ((1 << (8 * length)) - 1) << (8 * offset)
    return (old & ~lanes) | ((new << (8 * offset)) & lanes)


class _Plan:
    """Seeded draws of every leg: word, value, flipped bits and partial write."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        words = rng.sample(range(SRAM_WORDS), len(LEGS) + len(RACE_OFFSETS))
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
            stored = (value >> (8 * offset)) & ((1 << (8 * length)) - 1)
            data = stored
            while data == stored:
                data = rng.getrandbits(8 * length)
            self.legs[leg] = {
                "addr": SRAM_BASE + w * SRAM_WORD_BYTES,
                "value": value,
                "bits": sorted(bits),
                "offset": offset,
                "length": length,
                "data": data,
            }
        self.race: list[dict] = []
        for d, w in zip(RACE_OFFSETS, words[len(LEGS) :]):
            value = new = 0
            while value == 0:
                value = rng.getrandbits(DATA_BITS)
            while new in (0, value):
                new = rng.getrandbits(DATA_BITS)
            self.race.append(
                {
                    "addr": SRAM_BASE + w * SRAM_WORD_BYTES,
                    "value": value,
                    "new": new,
                    "bits": [rng.randrange(DATA_BITS)],
                    "offset": d,
                }
            )

        free = [w for w in range(SRAM_WORDS) if w not in set(words)]
        stall_w, stall_lsu_w, narrow_w, clear_w, keep_w = rng.sample(free, 5)
        self.stall = {
            "addr": self._addr(stall_w),
            "value": self._nonzero64(rng),
            "lsu_addr": self._addr(stall_lsu_w),
            "lsu_value": self._nonzero64(rng),
        }
        self.narrow = {
            "addr": self._addr(narrow_w),
            "offset": NARROW_BYTES * rng.randrange(2),
            "data": rng.getrandbits(8 * NARROW_BYTES),
        }
        self.clear = {
            "addr": self._addr(clear_w),
            "value": self._nonzero64(rng),
            "bits": sorted(rng.sample(range(WORD_BITS), 2)),
            "offset": NARROW_BYTES * rng.randrange(2),
            "data": rng.getrandbits(8 * NARROW_BYTES),
        }
        self.keep = {"addr": self._addr(keep_w), "value": self._nonzero64(rng)}
        self.fill = {
            epoch: [sram_ecc_word(self._nonzero64(rng)) for _ in range(SRAM_WORDS)]
            for epoch in INIT_EPOCHS
        }
        self.pulse: dict[str, dict] = {}
        for field, n_bits in zip(RAS_FIELDS, (1, 2)):
            self.pulse[field] = {
                "addr": self._addr(rng.randrange(SRAM_WORDS)),
                "value": self._nonzero64(rng),
                "bits": sorted(rng.sample(range(DATA_BITS), n_bits)),
            }
        self.cut = rng.randrange(*CUT_RANGE)
        self.fill["restart"] = [sram_ecc_word(self._nonzero64(rng)) for _ in range(SRAM_WORDS)]

    @staticmethod
    def _addr(w: int) -> int:
        return SRAM_BASE + w * SRAM_WORD_BYTES

    @staticmethod
    def _nonzero64(rng: SepSeededRng) -> int:
        value = 0
        while value == 0:
            value = rng.getrandbits(DATA_BITS)
        return value

    def lines(self) -> list[str]:
        return (
            [
                f"{leg} @0x{p['addr']:08x} value=0x{p['value']:016x} bits={p['bits']} "
                f"partial=off{p['offset']}/len{p['length']}/0x{p['data']:0{2 * p['length']}x}"
                for leg, p in self.legs.items()
            ]
            + [
                f"INIT-STALL @0x{self.stall['addr']:08x} value=0x{self.stall['value']:016x} "
                f"lsu@0x{self.stall['lsu_addr']:08x} lsu_value=0x{self.stall['lsu_value']:016x}",
                f"INIT-NARROW @0x{self.narrow['addr']:08x} partial=off{self.narrow['offset']}"
                f"/len{NARROW_BYTES}/0x{self.narrow['data']:08x}",
                f"INIT-CLEAR @0x{self.clear['addr']:08x} value=0x{self.clear['value']:016x} "
                f"bits={self.clear['bits']} partial=off{self.clear['offset']}/len{NARROW_BYTES}"
                f"/0x{self.clear['data']:08x}",
                f"INIT-KEEP @0x{self.keep['addr']:08x} value=0x{self.keep['value']:016x}",
            ]
            + [
                f"RACE @0x{p['addr']:08x} value=0x{p['value']:016x} new=0x{p['new']:016x} "
                f"bits={p['bits']} offset={p['offset']}"
                for p in self.race
            ]
            + [
                f"RAS-PULSE {field} @0x{p['addr']:08x} value=0x{p['value']:016x} bits={p['bits']}"
                for field, p in self.pulse.items()
            ]
            + [f"INIT-RESTART cut={self.cut}"]
        )


class _InitWatch:
    """Each rise of ``dbg_sep_reset_n_o``: the ``clk_i`` edges to the rise of
    ``pr_sram_init_done_o`` and the ``sep_cpu_reset_n_o`` level from the rise to it.

    Edge n is the n-th rising ``clk_i`` edge after ``start``, sampled in the read-only phase.
    """

    def __init__(self) -> None:
        self.epochs: list[dict] = []
        self.edge = 0
        self._stop = False

    def start(self) -> "_InitWatch":
        self._task = cocotb.start_soon(self._run())
        return self

    async def stop(self) -> None:
        self._stop = True
        await self._task

    async def _run(self) -> None:
        dut = cocotb.top
        rd = sep_base_test.rd
        prev_sep = None
        epoch = None
        while not self._stop:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            self.edge += 1
            edge = self.edge
            sep = rd(dut.dbg_sep_reset_n_o, allow_unknown=True)
            done = rd(dut.pr_sram_init_done_o, allow_unknown=True)
            cpu = rd(dut.sep_cpu_reset_n_o, allow_unknown=True)
            if prev_sep == 0 and sep == 1:
                epoch = {
                    "release": edge,
                    "memif_rst_n": rd(dut.pr_sram_memif_rst_n_o, allow_unknown=True),
                    # init_done_o is ~init_active_q, which the memif reset sets
                    # (hw/ip/memory_interface/rtl/memory_interface.sv), so it is
                    # known at the release edge and an X here fails.
                    "done_at_release": rd(dut.pr_sram_init_done_o),
                    "first_req": rd(dut.pr_sram_macro_req_o, allow_unknown=True),
                    "first_we": rd(dut.pr_sram_macro_we_o, allow_unknown=True),
                    "first_word": rd(dut.pr_sram_macro_addr_o),
                    "done": None,
                    "cpu_low_clocks": 0,
                    "t_done_ps": None,
                    "closed": None,
                }
                self.epochs.append(epoch)
            elif epoch is not None and sep == 0:
                epoch["closed"] = edge
                epoch = None
            if epoch is not None and epoch["done"] is None:
                epoch["cpu_low_clocks"] += cpu != 1
                if done == 1 and edge != epoch["release"]:
                    epoch["done"] = edge
                    epoch["t_done_ps"] = get_sim_time("ps")
            prev_sep = sep


@pyuvm.test()
class sep_sram_ecc_test(sep_base_test):
    """Stored SRAM errors: correction with write-back, SLVERR refusal and RAS pulses."""

    required_evidence = tuple(f"CHK-SRAM-ECC-{leg}" for leg in (*LEGS, "RACE", "LATE")) + tuple(
        f"CHK-SRAM-INIT-{chk}" for chk in INIT_CHECKS
    )
    required_evidence += ("CHK-RAS-QUIET-RST", "CHK-RAS-PULSE-RST")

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
        await ClockCycles(cocotb.top.clk_i, SETTLE_CLOCKS)
        final = await self._stored(widx)
        rises = {f: self.ras.rises_since(mark, f) for f in RAS_FIELDS}
        highs = {f: self.ras.high_clocks_since(mark, f) for f in RAS_FIELDS}
        read_rises = None
        if leg in ("RMW", "RMW-CE"):
            read_mark = self.ras.mark()
            rcode, rdata = await self._read(addr, expect_err=False)
            code = max(code, rcode)
            await ClockCycles(cocotb.top.clk_i, SETTLE_CLOCKS)
            read_rises = {f: self.ras.rises_since(read_mark, f) for f in RAS_FIELDS}
        self.leg_highs[leg] = highs

        want_ce = int(leg.startswith("CE-") or leg == "RMW-CE")
        want_ue = int(leg.startswith("UE-"))
        if leg.startswith("UE-"):
            want_word, want_rdata = stored, None
        elif leg.startswith("CE-"):
            want_word, want_rdata = sram_ecc_word(value), value
        else:
            want_word, want_rdata = sram_ecc_word(merged), merged
        self.want_rises["sram_ecc_ce"] += want_ce
        self.want_rises["sram_ecc_ue"] += want_ue
        if leg.startswith("UE-"):
            self.ue_words[leg] = (widx, stored)
        ok = (
            code == want_resp
            and (want_rdata is None or rdata == want_rdata)
            and rises == {"sram_ecc_ce": want_ce, "sram_ecc_ue": want_ue}
            and highs == rises
            and final == want_word
            and (read_rises is None or not any(read_rises.values()))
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
            + (
                ""
                if read_rises is None
                else f" read_ce_rises={read_rises['sram_ecc_ce']} "
                f"read_ue_rises={read_rises['sram_ecc_ue']} want_read_rises=0"
            )
        )
        if ok:
            self.logger.info("CHK-SRAM-ECC-%s PASS: %s", leg, line)
            self.n_checks += 1
        else:
            msg = f"CHK-SRAM-ECC-{leg} FAIL: {line}"
            self.logger.error(msg)
            self.fails.append(msg)

    def _grade(self, chk: str, ok: bool, line: str) -> None:
        if ok:
            self.logger.info("%s PASS: seed=%d %s", chk, self.seed, line)
            self.n_checks += 1
        else:
            msg = f"{chk} FAIL: seed={self.seed} {line}"
            self.logger.error(msg)
            self.fails.append(msg)

    async def _fill(self, plan: _Plan, epoch: str) -> None:
        """CTRL-SRAM-INIT-FILL: write a nonzero codeword to every macro word before the
        ``dbg_sep_reset_n_o`` rise that starts the zeroing of ``epoch``. The power-on fill
        runs before bring-up starts ``clk_i``, after the testbench's time-0 macro fill."""
        if epoch == "power_on":
            await Timer(1, "ns")
        else:
            await FallingEdge(cocotb.top.clk_i)
        words = plan.fill[epoch]
        for w, word in enumerate(words):
            self.mem[w].value = Immediate(word)
        mismatch = sum(int(self.mem[w].value) != word for w, word in enumerate(words))
        released = len(self.init.epochs) - EPOCHS.index(epoch)
        fields = (
            f"seed={self.seed} epoch={epoch} words={len(words)} mismatch={mismatch} "
            f"releases_since_epoch_start={released} w0=0x{words[0]:018x}"
        )
        if mismatch or released:
            msg = f"CTRL-MISSING SRAM-INIT-FILL: {fields}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-SRAM-INIT-FILL seen: %s", fields)

    def _zero_sweep(self, epoch: str) -> None:
        """Every macro word, read on the falling edge after init done; graded at the end."""
        nonzero = []
        for w in range(SRAM_WORDS):
            word = int(self.mem[w].value)
            if word != 0:
                nonzero.append((w, word))
        self.sweeps[epoch] = nonzero

    async def _inbound(
        self, op: str, addr: int, value: int = 0, *, lsu: bool = False
    ) -> tuple[int, int, int]:
        """One 8-byte single-beat inbound access, or with ``lsu`` a CPU-LSU one; returns
        (response, read data, end time ps)."""
        port = "CPU-LSU" if lsu else "inbound"
        if lsu:
            axi, kw = self.env.axi_agent.driver.axi, {}
        else:
            axi = self.env.ext_axi_agent.driver.axi
            kw = {"burst": 1, "size": 3, "prot": PROT_INBOUND}
        if op == "W":
            ev = axi.init_write(
                address=addr, data=value.to_bytes(8, "little"), awid=INBOUND_AXI_ID, **kw
            )
        else:
            ev = axi.init_read(address=addr, length=8, arid=INBOUND_AXI_ID, **kw)
        try:
            await with_timeout(ev.wait(), self.stall_bound_ns, "ns")
        except Exception as exc:
            raise AssertionError(
                f"{port} {op} @0x{addr:08x}: no completion within {self.stall_bound_ns} ns"
            ) from exc
        if ev.data is None:
            raise AssertionError(f"{port} {op} @0x{addr:08x}: the master dropped the access")
        code = worst_resp(getattr(ev.data, "resp", None))
        rdata = int.from_bytes(bytes(ev.data.data), "little") if op == "R" else 0
        return code, rdata, get_sim_time("ps")

    async def _init_stall(self, plan: _Plan) -> None:
        """CHK-SRAM-INIT-STALL; starts the power-on CHK-SRAM-INIT-ZERO sweep."""
        p = plan.stall
        dut = cocotb.top
        filt = SepInboundFilter(self)
        await filt.program_rule(
            SepInboundFilterCfg(entry=FILTER_ENTRY, allow_addr=p["addr"]),
            read_allowed=True,
            write_allowed=True,
        )

        async def _sweep() -> None:
            await wait_sram_init_done()
            self._zero_sweep("power_on")

        sweep = cocotb.start_soon(_sweep())
        await FallingEdge(dut.clk_i)
        done_at_issue = self.rd_known(dut.pr_sram_init_done_o)
        lsu_write = cocotb.start_soon(self._inbound("W", p["lsu_addr"], p["lsu_value"], lsu=True))
        wcode, _, t_wresp = await self._inbound("W", p["addr"], p["value"])
        lsu_wcode, _, t_lsu_wresp = await lsu_write
        await sweep
        rcode, rdata, _ = await self._inbound("R", p["addr"])
        lsu_rcode, lsu_rdata = await self._read(p["lsu_addr"], expect_err=False)
        t_done = self.init.epochs[0]["t_done_ps"] if self.init.epochs else None
        ok = (
            done_at_issue == 0
            and t_done is not None
            and t_wresp > t_done
            and t_lsu_wresp > t_done
            and wcode == OKAY
            and lsu_wcode == OKAY
            and rcode == OKAY
            and lsu_rcode == OKAY
            and rdata == p["value"]
            and lsu_rdata == p["lsu_value"]
        )
        self._grade(
            "CHK-SRAM-INIT-STALL",
            ok,
            f"@0x{p['addr']:08x} value=0x{p['value']:016x} lsu@0x{p['lsu_addr']:08x} "
            f"lsu_value=0x{p['lsu_value']:016x} init_done_at_issue={done_at_issue} "
            f"init_done_t_ps={t_done} wresp_t_ps={t_wresp} lsu_wresp_t_ps={t_lsu_wresp} "
            f"wresp={RESP_NAME.get(wcode, wcode)} lsu_wresp={RESP_NAME.get(lsu_wcode, lsu_wcode)} "
            f"rresp={RESP_NAME.get(rcode, rcode)} rdata=0x{rdata:016x} "
            f"lsu_rresp={RESP_NAME.get(lsu_rcode, lsu_rcode)} lsu_rdata=0x{lsu_rdata:016x}",
        )

    async def _narrow(self, chk: str, addr: int, offset: int, data: int, extra: str) -> None:
        """A 4-byte CPU-LSU write over a zeroed word, then an 8-byte read; no RAS rise."""
        widx = (addr - SRAM_BASE) // SRAM_WORD_BYTES
        want = merge(0, data, offset, NARROW_BYTES)
        mark = self.ras.mark()
        wcode = await self._write(addr + offset, data, NARROW_BYTES, expect_err=False)
        rcode, rdata = await self._read(addr, expect_err=False)
        await ClockCycles(cocotb.top.clk_i, SETTLE_CLOCKS)
        final = await self._stored(widx)
        rises = {f: self.ras.rises_since(mark, f) for f in RAS_FIELDS}
        ok = (
            wcode == OKAY
            and rcode == OKAY
            and rdata == want
            and final == sram_ecc_word(want)
            and rises == {"sram_ecc_ce": 0, "sram_ecc_ue": 0}
        )
        self._grade(
            chk,
            ok,
            f"{extra}@0x{addr:08x} partial=off{offset}/len{NARROW_BYTES}/0x{data:08x} "
            f"wresp={RESP_NAME.get(wcode, wcode)} rresp={RESP_NAME.get(rcode, rcode)} "
            f"rdata=0x{rdata:016x} want_rdata=0x{want:016x} final=0x{final:018x} "
            f"want_final=0x{sram_ecc_word(want):018x} ce_rises={rises['sram_ecc_ce']} "
            f"ue_rises={rises['sram_ecc_ue']}",
        )

    async def _keep(self, plan: _Plan) -> None:
        """CHK-SRAM-INIT-KEEP: a wdt_rst_ni pulse does not zero the SRAM."""
        p = plan.keep
        dut = cocotb.top
        widx = (p["addr"] - SRAM_BASE) // SRAM_WORD_BYTES
        wcode = await self._write(p["addr"], p["value"], SRAM_WORD_BYTES, expect_err=False)
        before = await self._stored(widx)
        cpu_low = 0
        not_kept = []
        dut.wdt_rst_ni_i.value = 0
        for clk in range(WDT_HOLD + KEEP_WATCH):
            if clk == WDT_HOLD:
                dut.wdt_rst_ni_i.value = 1
            await RisingEdge(dut.clk_i)
            await FallingEdge(dut.clk_i)
            cpu_low += self.rd_known(dut.sep_cpu_reset_n_o) == 0
            done = self.rd(dut.pr_sram_init_done_o, allow_unknown=True)
            memif = self.rd(dut.pr_sram_memif_rst_n_o, allow_unknown=True)
            if done != 1 or memif != 1:
                not_kept.append((clk, done, memif))
        cpu_rise = None
        for clk in range(CPU_RISE_BOUND):
            if self.rd(dut.sep_cpu_reset_n_o, allow_unknown=True) == 1:
                cpu_rise = clk
                break
            await RisingEdge(dut.clk_i)
            await ReadOnly()
        await RisingEdge(dut.clk_i)
        fields = f"cpu_reset_low_clocks={cpu_low} cpu_reset_rise_after_watch={cpu_rise}"
        if cpu_low == 0 or cpu_rise is None:
            msg = f"CTRL-MISSING SRAM-INIT-KEEP: seed={self.seed} {fields}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-SRAM-INIT-KEEP seen: seed=%d %s", self.seed, fields)
        after = await self._stored(widx)
        rcode, rdata = await self._read(p["addr"], expect_err=False)
        ok = (
            wcode == OKAY
            and before == sram_ecc_word(p["value"])
            and not not_kept
            and after == before
            and rcode == OKAY
            and rdata == p["value"]
        )
        self._grade(
            "CHK-SRAM-INIT-KEEP",
            ok,
            f"@0x{p['addr']:08x} value=0x{p['value']:016x} wresp={RESP_NAME.get(wcode, wcode)} "
            f"wdt_hold={WDT_HOLD} watch={KEEP_WATCH} cpu_reset_low_clocks={cpu_low} "
            f"init_done_or_memif_rst_low(clk,done,memif)={not_kept[:4]} "
            f"before=0x{before:018x} after=0x{after:018x} rresp={RESP_NAME.get(rcode, rcode)} "
            f"rdata=0x{rdata:016x}",
        )

    async def _cold_reset(self, plan: _Plan) -> None:
        """Plant a double-bit-error word, cold reset, sweep; CHK-SRAM-INIT-CLEAR."""
        p = plan.clear
        widx = (p["addr"] - SRAM_BASE) // SRAM_WORD_BYTES
        planted = sram_ecc_word(p["value"]) ^ sum(1 << b for b in p["bits"])
        await self._fill(plan, "cold_reset")
        self.mem[widx].value = Immediate(planted)
        got = int(self.mem[widx].value)
        fields = f"@0x{p['addr']:08x} bits={p['bits']} planted=0x{got:018x} want=0x{planted:018x}"
        if got != planted:
            msg = f"CTRL-MISSING SRAM-INIT-PLANT: seed={self.seed} {fields}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-SRAM-INIT-PLANT seen: seed=%d %s", self.seed, fields)
        await self.pulse_rst_ni()
        cleared = int(self.mem[widx].value)
        self._zero_sweep("cold_reset")
        if cleared != 0:
            self._grade(
                "CHK-SRAM-INIT-CLEAR", False, f"@0x{p['addr']:08x} after_reset=0x{cleared:018x}"
            )
            return
        await self._narrow(
            "CHK-SRAM-INIT-CLEAR",
            p["addr"],
            p["offset"],
            p["data"],
            f"planted=0x{planted:018x} after_reset=0x{cleared:018x} ",
        )

    async def _ras_from_reset(self) -> int:
        """Start the RAS watch after the first ``clk_i`` edge with ``rst_ni`` low.

        Sets ``quiet_mark`` there and returns the clocks watched with ``rst_ni`` still low.
        """
        dut = cocotb.top
        for _ in range(RST_LOW_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if str(dut.rst_ni.value) == "0":
                break
        else:
            raise AssertionError(
                f"CHK-RAS-QUIET-RST FAIL: seed={self.seed} rst_ni did not read 0 within "
                f"{RST_LOW_BOUND} clocks of the clock start"
            )
        self.ras.start()
        self.quiet_mark = self.ras.mark()
        low = 0
        for _ in range(RST_LOW_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if str(dut.rst_ni.value) != "0":
                break
            low += 1
        return low

    def _ras_quiet(self, rst_low_clks: int, legs_mark: BitMark) -> None:
        """CHK-RAS-QUIET-RST: no RAS clock from reset to the first leg; both fields work."""
        clks = legs_mark.clk - self.quiet_mark.clk
        quiet = {f: legs_mark.high[f] - self.quiet_mark.high[f] for f in RAS_FIELDS}
        live = [self.leg_highs[leg][f] for leg, f in zip(("CE-DATA", "UE-READ"), RAS_FIELDS)]
        self._grade(
            "CHK-RAS-QUIET-RST",
            rst_low_clks > 0 and clks > rst_low_clks and not any(quiet.values()) and all(live),
            f"clocks={clks} rst_low_clocks={rst_low_clks} "
            + " ".join(f"{f}_high={n}" for f, n in quiet.items())
            + f" want=0 control_ce_leg_{RAS_FIELDS[0]}_high={live[0]} "
            f"control_ue_leg_{RAS_FIELDS[1]}_high={live[1]}",
        )

    async def _ras_pulse_reset(self, field: str, p: dict) -> None:
        """CHK-RAS-PULSE-RST: ``rst_ni`` falls in the clock ``field`` is high."""
        dut = cocotb.top
        await self._inject(f"PULSE-{field}", p)
        mark = self.ras.mark()
        self.env.axi_agent.driver.axi.init_read(address=p["addr"], length=SRAM_WORD_BYTES, arid=1)
        before = None
        for clk in range(1, RAS_PULSE_BOUND + 1):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if str(dut.sep_ras_probe_o.value)[-1 - ras_bit(field)] == "1":
                before = clk
                break
        await FallingEdge(dut.clk_i)
        dut.rst_ni.value = 0
        await ClockCycles(dut.clk_i, RST_HOLD)
        await FallingEdge(dut.clk_i)
        sep_low = self.rd_known(dut.dbg_sep_reset_n_o) == 0
        highs = {f: self.ras.high_clocks_since(mark, f) for f in RAS_FIELDS}
        self._grade(
            "CHK-RAS-PULSE-RST",
            before is not None and sep_low and highs[field] == 1,
            f"field={field} @0x{p['addr']:08x} bits={p['bits']} high_before_rst_fall="
            f"{int(before is not None)} read_to_pulse_clocks={before} "
            f"(bound {RAS_PULSE_BOUND}) sep_reset_low_in_hold={int(sep_low)} "
            f"high_clocks={highs[field]} want=1 hold={RST_HOLD}",
        )
        await self.resense(hold_cycles=1)
        self.env.axi_monitor.forget_pending_reads(1)

    async def _init_restart(self, plan: _Plan) -> None:
        """CHK-SRAM-INIT-RESTART: ``rst_ni`` falls inside a zeroing pass."""
        dut = cocotb.top
        n_cut = EPOCHS.index("restart_cut")
        await FallingEdge(dut.clk_i)
        dut.rst_ni.value = 0
        await self.resense(hold_cycles=RST_HOLD, sram_init=False)
        for _ in range(SRAM_WORDS):
            await FallingEdge(dut.clk_i)
            ep = self.init.epochs[n_cut] if len(self.init.epochs) > n_cut else None
            if ep is not None and self.init.edge - ep["release"] >= plan.cut:
                break
        else:
            raise AssertionError(
                f"CHK-SRAM-INIT-RESTART FAIL: seed={self.seed} sep_reset_n was not released for "
                f"{plan.cut} clocks within {SRAM_WORDS} clocks (releases={len(self.init.epochs)})"
            )
        dut.rst_ni.value = 0
        await self._fill(plan, "restart")
        await self.resense(hold_cycles=RST_HOLD)
        self._zero_sweep("restart")

    def _grade_restart(self, plan: _Plan) -> None:
        cut, again = (dict(zip(EPOCHS, self.init.epochs)).get(e) for e in EPOCHS[-2:])
        if cut is None or again is None:
            self._grade(
                "CHK-SRAM-INIT-RESTART", False, f"releases={len(self.init.epochs)}/{len(EPOCHS)}"
            )
            return
        cut_clks = None if cut["closed"] is None else cut["closed"] - cut["release"]
        clocks = None if again["done"] is None else again["done"] - again["release"]
        nonzero = self.sweeps["restart"]
        ok = (
            cut["done_at_release"] == 0
            and cut["done"] is None
            and cut_clks is not None
            and 0 < cut_clks < SRAM_WORDS
            and again["memif_rst_n"] == 1
            and again["done_at_release"] == 0
            and (again["first_req"], again["first_we"], again["first_word"]) == (1, 1, 0)
            and clocks == SRAM_WORDS
            and not nonzero
        )
        self._grade(
            "CHK-SRAM-INIT-RESTART",
            ok,
            f"cut_draw={plan.cut} cut_clocks={cut_clks} "
            f"init_done_before_cut={int(cut['done'] is not None or cut['done_at_release'] != 0)} "
            f"restart_clocks={clocks} want={SRAM_WORDS} "
            f"done_at_release={again['done_at_release']} "
            f"memif_rst_n_at_release={again['memif_rst_n']} "
            f"first_write_req={again['first_req']} first_write_we={again['first_we']} "
            f"first_write_word={again['first_word']} words={SRAM_WORDS} "
            f"nonzero={len(nonzero)}" + "".join(f"/w{w}=0x{v:018x}" for w, v in nonzero[:4]),
        )

    def _grade_epochs(self) -> None:
        epochs = self.init.epochs
        parts, ok = [], len(epochs) == len(EPOCHS)
        for name, ep in zip(TIMED_EPOCHS, epochs):
            clocks = None if ep["done"] is None else ep["done"] - ep["release"]
            ok = ok and (
                clocks == SRAM_WORDS
                and ep["memif_rst_n"] == 1
                and ep["done_at_release"] == 0
                and ep["cpu_low_clocks"] == 0
            )
            parts.append(
                f"{name}:clocks={clocks}/memif_rst_n_at_release={ep['memif_rst_n']}"
                f"/done_at_release={ep['done_at_release']}"
                f"/cpu_reset_low_clocks={ep['cpu_low_clocks']}"
            )
        self._grade(
            "CHK-SRAM-INIT-TIME",
            ok,
            f"epochs={len(epochs)} want={len(EPOCHS)} want_clocks={SRAM_WORDS} " + " ".join(parts),
        )
        sweep_ok = all(self.sweeps.get(e) == [] for e in INIT_EPOCHS)
        self._grade(
            "CHK-SRAM-INIT-ZERO",
            sweep_ok,
            f"words={SRAM_WORDS} "
            + " ".join(
                f"{e}:nonzero={len(self.sweeps[e])}"
                + "".join(f"/w{w}=0x{v:018x}" for w, v in self.sweeps[e][:4])
                if e in self.sweeps
                else f"{e}:not_swept"
                for e in INIT_EPOCHS
            ),
        )

    async def _race(self, p: dict) -> bool:
        """One race attempt; returns whether the macro write hit the read-return clock."""
        addr, value, new, d = p["addr"], p["value"], p["new"], p["offset"]
        widx = (addr - SRAM_BASE) // SRAM_WORD_BYTES
        mark = self.ras.mark()
        await self._inject("RACE", p)
        tmark = self.macro_tap.mark()
        axi = self.env.axi_agent.driver.axi
        clk = cocotb.top.clk_i

        def start_read():
            return axi.init_read(address=addr, length=SRAM_WORD_BYTES, arid=1)

        def start_write():
            return axi.init_write(
                address=addr, data=new.to_bytes(SRAM_WORD_BYTES, "little"), awid=2
            )

        if d >= 0:
            ev_r = start_read()
            if d:
                await ClockCycles(clk, d)
            ev_w = start_write()
        else:
            ev_w = start_write()
            await ClockCycles(clk, -d)
            ev_r = start_read()
        raw = {}
        for what, ev in (("read", ev_r), ("write", ev_w)):
            try:
                await with_timeout(ev.wait(), RACE_NS, "ns")
            except Exception as exc:
                raise AssertionError(f"race {what} @0x{addr:08x}: no completion") from exc
            if ev.data is None:
                raise AssertionError(f"race {what} @0x{addr:08x}: the master dropped it")
            raw[what] = ev.data
        rresp = worst_resp(getattr(raw["read"], "resp", None))
        wresp = worst_resp(getattr(raw["write"], "resp", None))
        rdata = int.from_bytes(bytes(getattr(raw["read"], "data", b"") or b""), "little")
        await ClockCycles(clk, SETTLE_CLOCKS)
        final = await self._stored(widx)
        reqs = [(b.t_ps, b.we) for b in self.macro_tap.since(tmark, "req") if b.addr == widx]
        reads = [t for t, we in reqs if not we]
        writes = [t for t, we in reqs if we]
        read_first = bool(reads and writes and reads[0] < writes[0])
        in_window = read_first and writes[0] - reads[0] == self.clk_ps
        rises = {f: self.ras.rises_since(mark, f) for f in RAS_FIELDS}
        highs = {f: self.ras.high_clocks_since(mark, f) for f in RAS_FIELDS}
        want_rdata = value if read_first else new
        want_word = sram_ecc_word(new)
        self.want_rises["sram_ecc_ce"] += int(read_first)
        ok = (
            rresp == OKAY
            and wresp == OKAY
            and rdata == want_rdata
            and rises == {"sram_ecc_ce": int(read_first), "sram_ecc_ue": 0}
            and highs == rises
            and final == want_word
        )
        order = " ".join(
            f"{'W' if we else 'R'}@{(t - reqs[0][0]) // self.clk_ps}" for t, we in reqs
        )
        line = (
            f"seed={self.seed} @0x{addr:08x} offset={d} value=0x{value:016x} "
            f"new=0x{new:016x} bits={p['bits']} macro=[{order}] in_window={int(in_window)} "
            f"rresp={RESP_NAME.get(rresp, rresp)} wresp={RESP_NAME.get(wresp, wresp)} "
            f"rdata=0x{rdata:016x} want_rdata=0x{want_rdata:016x} "
            f"ce_rises={rises['sram_ecc_ce']} ue_rises={rises['sram_ecc_ue']} "
            f"ce_high={highs['sram_ecc_ce']} want_ce={int(read_first)} "
            f"final=0x{final:018x} want_final=0x{want_word:018x}"
        )
        if ok:
            self.logger.info("CHK-SRAM-ECC-RACE PASS: %s", line)
            self.n_checks += 1
        else:
            msg = f"CHK-SRAM-ECC-RACE FAIL: {line}"
            self.logger.error(msg)
            self.fails.append(msg)
        return in_window

    async def _late(self, mark: BitMark) -> None:
        """CHK-SRAM-ECC-LATE: no write-back or RAS pulse arrives after a leg's window."""
        words = {leg: (await self._stored(w), stored) for leg, (w, stored) in self.ue_words.items()}
        rises = {f: self.ras.rises_since(mark, f) for f in RAS_FIELDS}
        self._grade(
            "CHK-SRAM-ECC-LATE",
            all(now == stored for now, stored in words.values()) and rises == self.want_rises,
            " ".join(
                f"{leg}_final=0x{now:018x} {leg}_stored=0x{stored:018x}"
                for leg, (now, stored) in words.items()
            )
            + f" ce_rises={rises['sram_ecc_ce']} ue_rises={rises['sram_ecc_ue']}"
            f" want_ce={self.want_rises['sram_ecc_ce']} want_ue={self.want_rises['sram_ecc_ue']}",
        )

    async def run_scenario(self) -> None:
        self.seed = self.random_seed()
        plan = _Plan(self.seed)
        self.logger.info("SEED seed=%d", self.seed)
        for line in plan.lines():
            self.logger.info("DRAW %s", line)
        self.stall_bound_ns = round((SRAM_WORDS + 4096) * self.cfg.sys_clk_period_ns)
        self.logger.info(
            "ENV settle=%d clk stall_bound=%d ns wdt_hold=%d clk keep_watch=%d clk "
            "cpu_rise_bound=%d clk",
            SETTLE_CLOCKS,
            self.stall_bound_ns,
            WDT_HOLD,
            KEEP_WATCH,
            CPU_RISE_BOUND,
        )
        self.n_checks = 0
        self.fails: list[str] = []
        self.sweeps: dict[str, list] = {}
        self.init = _InitWatch().start()
        self.mem = sram_array()
        await self._fill(plan, "power_on")
        check_tap_width(cocotb.top.sep_ras_probe_o)
        self.ras = SepBitWatch(
            cocotb.top.sep_ras_probe_o,
            {f: ras_bit(f) for f in RAS_FIELDS},
            name="sep_ras_probe_o",
        )
        ras_start = cocotb.start_soon(self._ras_from_reset())
        await self.bring_up_no_cpu(sram_init=False)
        rst_low_clks = await ras_start
        await self._init_stall(plan)
        n = plan.narrow
        await self._narrow("CHK-SRAM-INIT-NARROW", n["addr"], n["offset"], n["data"], "")
        self.macro_tap = SepFabricTap("PR-SRAM-MACRO").start()
        self.clk_ps = int(round(self.cfg.sys_clk_period_ns * 1000))
        await RisingEdge(cocotb.top.clk_i)
        open_graded_window(TEST, self.logger)
        self.leg_highs: dict[str, dict[str, int]] = {}
        self.want_rises = {f: 0 for f in RAS_FIELDS}
        self.ue_words: dict[str, tuple[int, int]] = {}
        legs_mark = self.ras.mark()
        try:
            for leg, p in plan.legs.items():
                await self._leg(leg, p)
            hits = [p["offset"] for p in plan.race if await self._race(p)]
            await self._late(legs_mark)
        finally:
            close_graded_window(self.logger)
        self._ras_quiet(rst_low_clks, legs_mark)
        await self.macro_tap.stop()
        await self._keep(plan)
        await self._cold_reset(plan)
        for field, p in plan.pulse.items():
            await self._ras_pulse_reset(field, p)
        await self._init_restart(plan)
        await self.init.stop()
        self._grade_epochs()
        self._grade_restart(plan)
        await self.ras.stop()
        window = f"seed={self.seed} attempts={len(plan.race)} in_window_offsets={hits}"
        if not hits:
            msg = f"CTRL-MISSING SRAM-ECC-RACE-WINDOW: {window}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-SRAM-ECC-RACE-WINDOW seen: %s", window)
        if self.fails:
            raise AssertionError("; ".join(self.fails))
        self.result_pass(TEST, self.seed, self.n_checks)
