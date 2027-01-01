# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared TRNG reset, pool scrub, and ordered recovery.

The test fills the fabric entropy pool from the internal ESRC->CSRNG->EDN path,
holds every entropy consumer before resetting TRNG, proves the pool is empty
and its stale data cannot be read, fully reinitializes the entropy complex while
consumers remain held, and restores consumers only after fresh pool progress.
Before the reset it writes a non-reset source-select value; while the domain is
isolated, a read of each of the three internal CSR ports returns SLVERR and the
source-select register still holds that value. The external TRNG passthrough
window is an adopter aperture; intra-window decode is not graded here. The JTAG
reset pair holds and releases the same coordinated reset.

When software clears SW_RESET_N.trng_sw_rst_n, the coordinator isolates the
three converted AXI-Lite paths, drains the accepted reads, and asserts the shared
reset only after every path reports isolated. The DRBG endpoint queues reset with
the domain and the pool is cleared with it. While held, a new CSR read receives
SLVERR. Setting trng_sw_rst_n releases the internal blocks and their isolation;
firmware must reconfigure ESRC, CSRNG, and EDN before using entropy.

CHK-TRNG-NO-EARLY-SEED: after the release ESRC gives no seed up to the generator
enable, and the Key Manager, crypto and pool streams carry no word up to 512
clocks after the fresh seed, with EDN still disabled. Controls: a seed is pending
at the reset (CTRL-TRNG-SEED-PENDING), a word is queued for the Key Manager and
for the crypto engines at the reset (CTRL-TRNG-ENDPOINT-QUEUED), and each stream
carries a word within 512 clocks of the EDN enable (CTRL-TRNG-STREAM-HOLD).

The ESRC and EDN drain reads go out before the reset write on every seed; the seed
draws the issue slot of the CSRNG read. CHK-TRNG-DRAIN: a drain read is drained when
its isolate stage accepted it before the stage isolate request rose and answered it
after that rise. The ESRC read is drained, each drained read completes OKAY, and its
stage reports isolated only after the answer. CTRL-TRNG-DRAIN-OPEN: the EDN read is
drained and its answer completes 2 or more clocks after the request, so a stage that
does not wait for its open read reports isolated too early or cuts the answer. A
read the stage accepted strictly after its isolate request rose completes SLVERR
with data 0x1501A7ED; a read accepted in the cycle the request rises is logged as
INFO-TRNG-DRAIN-SAME-CYCLE only.

Pool-clear leg, after CHK-TRNG-RECOVERY: with the consumers held again and the
pool at level 24 or more, the external SMN-inbound master issues 64-bit DATA
reads with RREADY held, one read per AXI ID in rotation over four IDs, until a
pool DATA read waits at the pool AR port (ARVALID 1, ARREADY 0) for 16 clocks. The
host then writes SW_RESET_N.trng to 0, so the clear starts with words queued
and a DATA read presented. CTRL-TRNG-POOL-CLEAR-STIM: the wait seen, the clear
seen within the bound, ARVALID 1 and ARREADY 0 at the pool AR port in the first
clock of the clear, and more words queued before the reads than pool AR
handshakes before the clear. CHK-TRNG-POOL-CLEAR-AR: each read accepted before
the reset write answers OKAY, except the last one, which the clear can meet and
which answers OKAY or SLVERR; each read accepted at or after the clear, at least
one, answers SLVERR (trng.adoc:182-185, entropy_pool.adoc:31-33).
INFO-TRNG-POOL-CLEAR-AR-DATA logs the read data of each SLVERR; no text states it.
CHK-TRNG-POOL-CLEAR: inside the reset STATUS is OKAY with level 0 and DATA returns
SLVERR, and after the release (EDN at its reset, so no refill) the same. The consumers stay held and
the TRNG is not reconfigured after the leg. CHK-TRNG-POOL-CLEAR and
CHK-TRNG-POOL-CLEAR-AR each log their PASS or FAIL line, in that order, before
the leaf raises on a FAIL or on a missing stimulus. Negative control
``+sep_neg_trng_pool_clear``: the SW_RESET_N write leaves the TRNG bit set, so
no clear comes and the waiting reads take queued words: CTRL-MISSING
TRNG-POOL-CLEAR-STIM, then CHK-TRNG-POOL-CLEAR FAIL and CHK-TRNG-POOL-CLEAR-AR
FAIL, both printed.

Reset-wait leg, last: for ESRC, CSRNG and EDN in turn, one read makes that path
report isolated 2 or more clocks after the other two (CTRL-TRNG-RST-WAIT), and the
TRNG reset falls only with all three isolated (CHK-TRNG-RST-WAIT). The read must get
an answer, which shows that the ESRC and CSRNG stages wait for an open read: a stage
that ignores the read and reports isolated with the other two cuts the answer, so the
check or the control fails. CHK-TRNG-DRAIN owns this for the EDN stage.

FCOV: the graded window of this leaf opens right before the drain reads and
closes after CHK-TRNG-FRESH; a FAIL closes it first. The cp_trng_drain answers
sample only on the rise of the pass label that CHK-TRNG-DRAIN writes after it
passes.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import (
    ClockCycles,
    FallingEdge,
    NextTimeStep,
    ReadOnly,
    RisingEdge,
    SimTimeoutError,
    Timer,
    with_timeout,
)
from env.sep_axi_agent import SepAxiOp
from env.sep_cdc_mode import cdc_extra_cycles
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_trng_drain_pass
from env.sep_reg_meta import CSRNG, EDN, ENTROPY_SOURCE, SEP_CPU_CTRL, sym
from env.sep_reset_taps import ISO_BENCH
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_entropy_pool_held_read_seq import SepPoolHeldReads
from seq_lib.sep_entropy_pool_seq import (
    EDN_CTRL_DISABLE,
    POOL_POP,
    POOL_STATUS,
    RESP_OKAY,
    RESP_SLVERR,
    pool_level,
)
from seq_lib.sep_esrc_bringup_seq import (
    EDN_CTRL,
    EDN_CTRL_AUTO,
    GENERATORS_OFF,
    SepEsrcConfigSeq,
    SepEsrcEnableEdnSeq,
    SepEsrcEnableGeneratorsSeq,
)
from seq_lib.sep_sw_reset_seq import SW_RESET_N_BIT, SepSwReset

# RDL-described addresses come from the generated SEP map. EXT_TRNG_SRC_SEL
# is a SEP CPU-ctrl register outside the coordinated TRNG reset. The
# 0x1091_7000 passthrough window is an adopter aperture and is not read here.
ESRC_COMPONENT_ID = sym("ENTROPY_SOURCE_COMPONENT_ID_REG_ADDR")
ESRC_CTRL = sym("ENTROPY_SOURCE_CTRL_REG_ADDR")
ESRC_FIPS_LOCK = sym("ENTROPY_SOURCE_FIPS_LOCK_REG_ADDR")
CSRNG_INTR_STATE = sym("CSRNG_INTR_STATE_REG_ADDR")
CSRNG_INTR_ENABLE = sym("CSRNG_INTR_ENABLE_REG_ADDR")
EDN_INTR_STATE = sym("EDN_INTR_STATE_REG_ADDR")
EDN_INTR_ENABLE = sym("EDN_INTR_ENABLE_REG_ADDR")
EXT_TRNG_SRC_SEL = SEP_CPU_CTRL.addr("EXT_TRNG_SRC_SEL")
# Park uses the RDL reset to freeze the packer; the domain-membership
# check then writes a non-reset value.
_SRC_SEL_MASK = SEP_CPU_CTRL.field_mask("EXT_TRNG_SRC_SEL", "sel")
_SRC_SEL_RESET = SEP_CPU_CTRL.reset("EXT_TRNG_SRC_SEL")
# sel is one bit per stream, not an encoding: bit0 Key Manager, bit1 crypto
# blocks, bit2 entropy pool, with 0 = internal DRBG and 1 = external TRNG
# (sep_cpu_ctrl.rdl EXT_TRNG_SRC_SEL). Only bit2 feeds the pool packer, so the
# fill and the park differ in that bit alone.
_POOL_STREAM_BIT = 1 << 2
# Every stream on the internal DRBG: this is what actually advances the pool
# packer. Clearing bit2 alone does not -- the pool leg only fills while the
# internal DRBG is being driven for the other streams as well.
_SRC_SEL_FILL = 0x0
# Pool back on the idle external source so the half-word freezes, with the Key
# Manager stream left internal so the value is NOT the RDL reset. Both are
# required at once: a frozen packer, and a sel a post-reset read can tell apart
# from the reset value.
_SRC_SEL_PARKED = (_SRC_SEL_RESET | _POOL_STREAM_BIT) & ~0x1
_FIPS_LOCK_BIT = ENTROPY_SOURCE.fields("FIPS_LOCK")["LOCK"]["bm"]
_ESRC_CTRL_RSVD0 = ENTROPY_SOURCE.fields("CTRL")["RSVD0"]["bm"]
# Writable neighbour carried in the same CTRL write as RSVD0, so the write is
# shown to land. DOWNSAMPLE_RATE acts only while BIW extraction is bypassed
# (entropy_source.rdl CTRL).
_ESRC_CTRL_DS_LSB = 1 << ENTROPY_SOURCE.fields("CTRL")["DOWNSAMPLE_RATE"]["bp"]
# Read data of a new transaction on an isolated path: SLVERR with 0x1501A7ED in
# each 32-bit word (hw/sys/sep/doc/reset_controller.adoc:142-144). No generated
# constant holds it.
ISO_DATA = 0x1501_A7ED

TEST = "sep_trng_reset_recovery_test"

# Pool-clear leg: pool level needed before the held reads, and the bound, in
# clk_i, from the SW_RESET_N write to the clear (isolation, the gated reset and
# the 2-flop synchronizer) and of each later wait.
_CLEAR_LEVEL = 24
_CLEAR_CYCLES = 2_000
_NEG_POOL_CLEAR = "sep_neg_trng_pool_clear"
# entropy_pool_axi_hs_o bits of the pool AR channel.
_POOL_AR_VALID = 1 << 6
_POOL_AR_READY = 1 << 7
# Held reads: AXI IDs in the rotation, the per-ID read count that stops a
# fabric demux, the read cap, clocks watched after each read, and the run of
# clocks with ARVALID 1 and ARREADY 0 that counts as a waiting read. The reads
# rotate over the IDs one at a time. The inbound path keeps at most four
# distinct read IDs in flight, and the demux stops every read once one ID has
# four reads below it whose responses have not passed back up through it. One
# read per ID per turn keeps each ID under that count while the responses fill
# the path, so the pool AR port is the first to stall. The first four
# responses pass back up above the demux, so read 17 is the last read the
# demux can pass; the cap stops there. DV-owned sizing from RTL parameters,
# not a graded value. RREADY is held long enough to cover every read and the
# clear.
_HOLD_IDS = 4
_HOLD_DEMUX_MAX = 4
_HOLD_READS = _HOLD_IDS * _HOLD_DEMUX_MAX + 1
_HOLD_SETTLE = 48
_HOLD_WAIT = 16
_HOLD_CLKS = _HOLD_READS * _HOLD_SETTLE + 400

# Issue slot of a drain read: slot 0 issues it before the SW_RESET_N write, as the
# ESRC and EDN reads always are; slot k > 0 issues it k - 1 clk_i edges after the
# reset write starts. The seed draws the slot of the CSRNG read from 1 to
# _DRAIN_LATE_SLOTS. A late slot puts the read near the isolation request, so the
# isolate either accepts and drains it (OKAY) or refuses it (SLVERR); CHK-TRNG-DRAIN
# grades whichever answer it gets. DV-owned range: no text fixes the latency from the
# write to the isolation request.
_DRAIN_LATE_SLOTS = 16
# Clocks from the isolate request to the answer of the EDN drain read that
# CTRL-TRNG-DRAIN-OPEN needs. An answer one clock after the request completes before a
# stage that ignores its open read can report isolated. Stimulus size, not a golden.
_DRAIN_OPEN_CLKS = 2
# Bench isolate stages of the ESRC, CSRNG and EDN host paths, in drain read
# order: bit x of crypto_isolate_req_probe_o and of the iso_slv_* probes.
_TRNG_STAGES = tuple(
    ISO_BENCH.index(path) for path in ("trng_entropy_source", "trng_csrng", "trng_edn")
)

# clk_i edges from an input change to the output of a 2-flop synchronizer.
_SYNC_EDGES = 2

# Clocks the stream watch runs on after the fresh seed, with EDN still disabled. Longer
# than a chain with a seed ready needs to deliver a word, which CTRL-TRNG-STREAM-HOLD
# checks after the EDN enable. Stimulus size, not a golden.
_STREAM_HOLD = 512

# Reset-wait leg. _WAIT_SLOTS: clk_i edges after the start of the SW_RESET_N write at
# which the one read goes out, tried in order. _WAIT_LEAD: clocks by which the path of the
# read must report isolated after the other two; a reset that ignores one path falls one
# clock after the other two report, so a lead of 1 does not show it. _WAIT_CYCLES: bound of
# each wait. Stimulus sizes, not goldens.
_WAIT_SLOTS = range(8)
_WAIT_LEAD = 2
_WAIT_CYCLES = 1_000


@pyuvm.test()
class sep_trng_reset_recovery_test(sep_base_test):
    """Prove pool scrub and ordered TRNG recovery."""

    def _grade(self, name: str, ok: bool, detail: str) -> None:
        """Log one PASS or FAIL line; a FAIL closes the graded window, then raises."""
        self._grade_all([(name, ok, detail)])

    def _grade_all(self, verdicts: list[tuple[str, bool, str]]) -> None:
        """Log a PASS or FAIL line for every verdict, in order; if any failed, close
        the graded window and raise."""
        for name, ok, detail in verdicts:
            if ok:
                self.logger.info("%s PASS: %s", name, detail)
            else:
                self.logger.error("%s FAIL: %s", name, detail)
        failed = [(name, detail) for name, ok, detail in verdicts if not ok]
        if failed:
            close_graded_window(self.logger)
            raise AssertionError("; ".join(f"{name} FAIL: {detail}" for name, detail in failed))

    async def _first_edge_at(self, signal, level: int, last: int) -> int:
        """First ``clk_i`` rising edge from now, 1 to ``last``, after which ``signal``
        reads ``level``; 0 when it does not by edge ``last``."""
        for edge in range(1, last + 1):
            await RisingEdge(cocotb.top.clk_i)
            await Timer(1, units="ps")
            if int(signal.value) == level:
                return edge
        return 0

    async def _watch_seed(self) -> None:
        """Count clk_i edges, and the edges with drbg_seed_valid_o and with the valid of
        each entropy stream (Key Manager, crypto, pool) not 0 (X counts as set)."""
        top = cocotb.top
        streams = (top.km_entropy_tvalid_o, top.axis1_tvalid_o, top.axis2_tvalid_o)
        while True:
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            self._seed_clocks += 1
            val = top.drbg_seed_valid_o.value
            if not val.is_resolvable or int(val) != 0:
                self._seed_high += 1
            for i, sig in enumerate(streams):
                val = sig.value
                if not val.is_resolvable or int(val) != 0:
                    self._stream_high[i] += 1

    async def _seed_at_reset_fall(self) -> tuple[int | None, ...]:
        """``drbg_seed_valid_o``, ``km_entropy_tvalid_o`` and ``drbg_int_tvalid_o`` (endpoint
        valids before the source mux: bit 0 Key Manager, 1 crypto, 2 pool) on the last clk_i
        edge before the TRNG gated reset falls; None unresolvable (X counts as not pending)."""
        top = cocotb.top
        last: tuple[int | None, ...] = (None, None, None)
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if int(top.trng_gated_rst_n_probe_o.value) == 0:
                return last
            vals = (
                top.drbg_seed_valid_o.value,
                top.km_entropy_tvalid_o.value,
                top.drbg_int_tvalid_o.value,
            )
            last = tuple(int(val) if val.is_resolvable else None for val in vals)

    async def _watch_drain_stages(self) -> None:
        """Record per TRNG host isolate stage the clk_i cycles of its request, its isolate
        complete, and its AR and R handshakes.

        Sampled one picosecond after each rising edge, so cycle c holds the values
        between edge c and edge c + 1, and a handshake seen at cycle c completes on
        edge c + 1. ``req`` and ``iso`` are the first cycles the isolate request and the
        isolate complete of the stage are high.
        """
        top = cocotb.top
        mask = sum(1 << bit for bit in _TRNG_STAGES)
        cycle = 0
        while self._stage_watch_on:
            await RisingEdge(top.clk_i)
            await Timer(1, units="ps")
            cycle += 1
            req = self.rd_known(top.crypto_isolate_req_probe_o, mask)
            iso = self.rd_known(top.crypto_isolated_probe_o, mask)
            ar = self.rd_known(top.iso_slv_ar_hs_probe_o, mask)
            r = self.rd_known(top.iso_slv_r_hs_probe_o, mask)
            for log, bit in zip(self._stage_log, _TRNG_STAGES, strict=True):
                if req >> bit & 1 and log["req"] is None:
                    log["req"] = cycle
                if iso >> bit & 1 and log["iso"] is None:
                    log["iso"] = cycle
                if ar >> bit & 1:
                    log["ar"].append(cycle)
                if r >> bit & 1:
                    log["r"].append(cycle)

    async def _read(
        self, addr: int, *, length: int = 4, expect_error: bool = False
    ) -> SepAxiAccessSeq:
        seq = SepAxiAccessSeq(
            f"trng_rd_{addr:08x}",
            op=SepAxiOp.READ,
            addr=addr,
            length=length,
            expect_error=expect_error,
        )
        await self.start_seq(seq)
        return seq

    async def _write(self, addr: int, data: int) -> None:
        seq = SepAxiAccessSeq(
            f"trng_wr_{addr:08x}",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=data,
        )
        await self.start_seq(seq)
        assert seq.resp_ok, f"AXI write failed @0x{addr:08x}"

    async def _wait_pool_level(self, *, nonzero: bool, chk: str, timeout: int = 80_000) -> int:
        for _ in range(timeout // 20):
            seq = await self._read(POOL_STATUS)
            assert seq.resp_ok, "entropy-pool status read failed"
            level = pool_level(seq.rdata)
            if bool(level) == nonzero:
                return level
            await ClockCycles(cocotb.top.clk_i, 20)
        raise AssertionError(
            f"{chk} FAIL: entropy pool did not become {'nonempty' if nonzero else 'empty'}"
        )

    def _packer_depth(self) -> int:
        val = cocotb.top.entropy_pool_packer_depth_o.value
        assert val.is_resolvable, "entropy_pool_packer_depth_o is unresolvable"
        return int(val)

    async def _wait_packer_depth(self, expected: int, timeout: int = 80_000) -> None:
        for _ in range(timeout):
            if self._packer_depth() == expected:
                return
            await ClockCycles(cocotb.top.clk_i, 1)
        raise AssertionError(
            f"entropy pool packer did not reach depth {expected} (observed {self._packer_depth()})"
        )

    async def _unstick_packer(self) -> None:
        """A full packed word with a full pool never returns to depth 1."""
        if self._packer_depth() != 2:
            return
        await ClockCycles(cocotb.top.clk_i, 8)
        if self._packer_depth() != 2:
            return
        pop = await self._read(POOL_POP, length=8)
        assert pop.resp_ok, "pool pop to unstick packer depth 2 failed"

    async def _commit_parked_sel(self) -> int | None:
        await self._write(EXT_TRNG_SRC_SEL, _SRC_SEL_PARKED)
        await ClockCycles(cocotb.top.clk_i, 2)
        parked_sel = (await self._read(EXT_TRNG_SRC_SEL)).rdata & _SRC_SEL_MASK
        if parked_sel == _SRC_SEL_PARKED and self._packer_depth() == 1:
            return parked_sel
        return None

    async def _park_half_packed_word(self) -> int:
        """Leave the 32->64 packer holding one word, with a non-reset sel.

        An AXI source-select write is not a freeze: EDN can deliver the pairing
        word while that write is in flight. ``EDN_ENABLE=False`` stops further
        acks; the mux write then only programs the post-reset sel baseline.
        One arm freezes from depth 1 (no extra ack in the disable window). The
        other freezes from depth 0 (one extra ack in that window). Either EDN
        rate lands on depth 1.
        """
        await self._write(EXT_TRNG_SRC_SEL, _SRC_SEL_FILL)
        for phase in range(32):
            await self._write(EDN_CTRL, EDN_CTRL_AUTO)
            await self._unstick_packer()
            await self._wait_packer_depth(1)
            await ClockCycles(cocotb.top.clk_i, phase)
            if self._packer_depth() == 1:
                await self._write(EDN_CTRL, EDN_CTRL_DISABLE)
                await ClockCycles(cocotb.top.clk_i, 4)
                if self._packer_depth() == 1:
                    parked = await self._commit_parked_sel()
                    if parked is not None:
                        return parked
            await self._write(EDN_CTRL, EDN_CTRL_AUTO)
            await ClockCycles(cocotb.top.clk_i, 4 + phase)
            if self._packer_depth() == 0:
                await self._write(EDN_CTRL, EDN_CTRL_DISABLE)
                await ClockCycles(cocotb.top.clk_i, 4)
                if self._packer_depth() == 1:
                    parked = await self._commit_parked_sel()
                    if parked is not None:
                        return parked
        raise AssertionError("could not park one half-packed entropy word")

    async def run_scenario(self) -> None:
        await self.bring_up_no_cpu()
        await self.bring_up_entropy(strict=False, score_km=False)
        assert await self.wait_genbits(), "CHK-TRNG-FILL FAIL: initial DRBG did not produce genbits"
        assert (await self._read(ESRC_FIPS_LOCK)).rdata & _FIPS_LOCK_BIT, (
            "CHK-TRNG-FILL FAIL: initial entropy bring-up did not lock the certified ESRC "
            "configuration"
        )

        initial_level = await self._wait_pool_level(nonzero=True, chk="CHK-TRNG-FILL")
        self.logger.info(
            "CHK-TRNG-FILL PASS: genbits produced, ESRC FIPS_LOCK set, pool level=%d",
            initial_level,
        )

        # A read that equals the reset value before and after the reset proves
        # nothing. Drive both INTR_ENABLEs to their full implemented masks first,
        # so the post-reset read is a real return to the RDL reset value.
        csrng_ie = CSRNG.mask("INTR_ENABLE")
        edn_ie = EDN.mask("INTR_ENABLE")
        assert csrng_ie != CSRNG.reset("INTR_ENABLE") & csrng_ie, (
            "test bug: the CSRNG INTR_ENABLE mask equals its reset value"
        )
        assert edn_ie != EDN.reset("INTR_ENABLE") & edn_ie, (
            "test bug: the EDN INTR_ENABLE mask equals its reset value"
        )
        await self._write(CSRNG_INTR_ENABLE, csrng_ie)
        await self._write(EDN_INTR_ENABLE, edn_ie)
        csrng_ie_set = (await self._read(CSRNG_INTR_ENABLE)).rdata & csrng_ie
        edn_ie_set = (await self._read(EDN_INTR_ENABLE)).rdata & edn_ie
        assert csrng_ie_set == csrng_ie, (
            f"CSRNG INTR_ENABLE did not take 0x{csrng_ie:x} before the reset: 0x{csrng_ie_set:x}"
        )
        assert edn_ie_set == edn_ie, (
            f"EDN INTR_ENABLE did not take 0x{edn_ie:x} before the reset: 0x{edn_ie_set:x}"
        )

        seed = self.random_seed()
        rng = SepSeededRng(seed)
        self._drain_slots = (
            0,
            rng.randrange(1, _DRAIN_LATE_SLOTS + 1),
            0,
        )
        self.logger.info(
            "PLAN %s seed=%d drain_slots esrc=%d csrng=%d edn=%d "
            "(0 = before the reset write, k = k-1 clk_i edges after it starts)",
            TEST,
            seed,
            *self._drain_slots,
        )

        resets = SepSwReset(self)
        saved = await resets.read_back()
        resets.value = saved
        await resets.park("aes", "kmac", "otbn", "km")
        await self._consumers_held(resets, "before the TRNG reset")

        # Hold both at the reset: the 32->64 packer parked half full, and a sel
        # a post-reset read can distinguish from the RDL reset. EDN_ENABLE=False
        # stops further acks so the half-word cannot complete during the
        # source-select write; that write only sets the non-reset sel.
        parked_sel = await self._park_half_packed_word()
        assert parked_sel != _SRC_SEL_RESET, (
            "test bug: parked source-select equals the RDL reset, so a "
            "post-reset match cannot prove the CSR is outside the domain"
        )
        edn_ctrl = (await self._read(EDN_CTRL)).rdata & EDN.mask("CTRL")
        line = f"EDN CTRL=0x{edn_ctrl:04x} after the park, expected 0x{EDN_CTRL_DISABLE:04x}"
        if edn_ctrl != EDN_CTRL_DISABLE:
            msg = f"CTRL-MISSING TRNG-EDN-DISABLED: {line}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-TRNG-EDN-DISABLED seen: %s", line)
        # The park can pop the pool to free the packer, so read the level the
        # reset must scrub here, with EDN disabled and nothing left to pop.
        pre_reset_status = await self._read(POOL_STATUS)
        assert pre_reset_status.resp_ok, "entropy-pool status read before the reset failed"
        pre_reset_level = pool_level(pre_reset_status.rdata)
        assert pre_reset_level > 0, (
            "pool level is 0 just before the TRNG reset, so the reset has no queued "
            "word to scrub and CHK-TRNG-STALE cannot prove a scrub"
        )
        # DATA is the last entropy-pool read before the reset, and the pool keeps
        # at least one queued word: the reset then clears a non-empty pool while
        # the aperture still decodes the DATA offset. EDN is disabled and the
        # packer holds one 32-bit word, so nothing refills the pool. A DATA read
        # of a non-empty pool pops one word with OKAY
        # (hw/sys/sep/doc/entropy_pool.adoc:31-33).
        last_pop = SepAxiAccessSeq(
            "trng_pool_last_pop",
            op=SepAxiOp.READ,
            addr=POOL_POP,
            length=8,
            allow_ungraded_read_resp=True,
        )
        await self.start_seq(last_pop)
        queued_level = pre_reset_level - 1
        self._grade(
            "CHK-TRNG-POOL-LIVE",
            pre_reset_level >= 2 and last_pop.resp_code == RESP_OKAY,
            f"pool level {pre_reset_level} before the last DATA pop, pop resp="
            f"{last_pop.resp_code} expected={RESP_OKAY} (OKAY), so {queued_level} "
            "queued word(s) remain for the TRNG reset to scrub; expected level >= 2",
        )

        # CHK-TRNG-NO-EARLY-SEED covers a seed queue that keeps its seed through
        # the reset, so a seed is pending toward CSRNG when the reset asserts.
        # EDN is disabled, so no reseed command consumes it.
        if not await self.wait_seed_ready():
            msg = (
                "CTRL-MISSING TRNG-SEED-PENDING: drbg_seed_valid_o did not rise before "
                "the TRNG reset"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        # The wait returns in ReadOnly, where no value can be written.
        await NextTimeStep()
        set_trng_drain_pass(False, self.logger)
        open_graded_window(TEST, self.logger)
        try:
            fresh_level = await self._graded_reset_recovery(
                resets, csrng_ie, edn_ie, csrng_ie_set, edn_ie_set, queued_level
            )
        except BaseException:
            # A failure may resume from ReadOnly, where no value can be written.
            await NextTimeStep()
            close_graded_window(self.logger)
            set_trng_drain_pass(False, self.logger)
            raise
        close_graded_window(self.logger)
        set_trng_drain_pass(False, self.logger)
        await self.check_entropy_alerts_zero()

        await resets.restore_after_trng_reinit(saved)
        assert await resets.read_back() == saved, (
            "CHK-TRNG-RECOVERY FAIL: consumer resets were not restored"
        )
        self.logger.info(
            "CHK-TRNG-RECOVERY PASS: pool level %d at fill, %d just before the reset, "
            "0 after it, %d after recovery; stale read rejected, fresh data delivered "
            "before consumers restored",
            initial_level,
            queued_level,
            fresh_level,
        )
        await self._pool_clear_leg(resets)
        await self._reset_wait_leg(resets)

    async def _graded_reset_recovery(
        self,
        resets: SepSwReset,
        csrng_ie: int,
        edn_ie: int,
        csrng_ie_set: int,
        edn_ie_set: int,
        pre_reset_level: int,
    ) -> int:
        """TRNG reset, drain, isolation, JTAG hold and reinit; returns the fresh pool level."""
        # Queue one access to each internal CSR aperture: ESRC and EDN before the SW
        # reset write, CSRNG at the seed-drawn slot after it starts (_DRAIN_LATE_SLOTS).
        # The AXI master can have these reads outstanding together while the
        # coordinator drains all three isolates. Accepted reads complete; any
        # not yet accepted are terminated with SLVERR, and none may hang.
        axi_driver = self.env.axi_agent.driver
        drain_addrs = (ESRC_COMPONENT_ID, CSRNG_INTR_STATE, EDN_INTR_STATE)
        slots = self._drain_slots
        self._stage_log = [{"req": None, "iso": None, "ar": [], "r": []} for _ in _TRNG_STAGES]
        self._stage_watch_on = True
        stage_watch = cocotb.start_soon(self._watch_drain_stages())
        drain_reads = [
            axi_driver.axi.init_read(address=addr, length=4, size=2)
            for addr, slot in zip(drain_addrs, slots, strict=True)
            if slot == 0
        ]
        late = sorted(
            (slot, addr) for addr, slot in zip(drain_addrs, slots, strict=True) if slot != 0
        )
        depth_before = self._packer_depth()
        assert depth_before == 1, (
            f"packer depth was {depth_before}, not 1, immediately before the TRNG reset; "
            "CHK-TRNG-PACKER requires a parked half-packed word"
        )
        seed_at_fall = cocotb.start_soon(self._seed_at_reset_fall())
        reset_task = cocotb.start_soon(resets.park("trng"))

        async def _issue_late() -> None:
            edge = 1
            for slot, addr in late:
                if slot > edge:
                    await ClockCycles(cocotb.top.clk_i, slot - edge)
                    edge = slot
                drain_reads.append(axi_driver.axi.init_read(address=addr, length=4, size=2))

        late_task = cocotb.start_soon(_issue_late())

        isolate_seen = False
        outstanding_at_isolate = 0
        for _ in range(1_000):
            isolated = int(cocotb.top.trng_axi_isolated_probe_o.value)
            # Sample when ALL three paths are isolated, which is the moment the
            # record below names. Sampling on the first bit would let the drain
            # finish before 0x7 and still report a read as outstanding.
            if isolated == 0x7 and not isolate_seen:
                isolate_seen = True
                outstanding_at_isolate = sum(1 for event in drain_reads if not event.is_set())
            if int(cocotb.top.trng_gated_rst_n_probe_o.value) == 0:
                assert isolated == 0x7, (
                    "CHK-TRNG-ISOLATE-ALL FAIL: shared TRNG reset asserted before all three "
                    "AXI-Lite paths isolated"
                )
                assert int(cocotb.top.trng_reset_active_probe_o.value) == 0, (
                    "CHK-TRNG-CLEAR-SYNC FAIL: TRNG clear followed the asynchronous reset "
                    "without synchronization"
                )
                assert isolate_seen and outstanding_at_isolate > 0, (
                    "no pre-reset CSR read was still outstanding at the cycle all "
                    "three paths reported isolated"
                )
                self.logger.info(
                    "CHK-TRNG-ISOLATE-ALL PASS: all three AXI-Lite paths reported "
                    "isolated before the shared TRNG reset asserted "
                    "(%d read(s) with no response yet at the AXI master)",
                    outstanding_at_isolate,
                )
                break
            # Sample one picosecond after each rising edge, so a value read here
            # is the value that edge produced.
            await RisingEdge(cocotb.top.clk_i)
            await Timer(1, units="ps")
        else:
            raise AssertionError("CHK-TRNG-ISOLATE-ALL FAIL: coordinated TRNG reset did not assert")
        # A 2-flop synchronizer samples the inverted TRNG reset and drives
        # trng_reset_active (hw/sys/sep/doc/crypto.adoc:112-113). Edge 0 is the
        # rising clk_i edge after which the gated reset first reads low; the
        # first flop takes the asserted reset on edge 1 and the second flop on
        # edge 2, so the clear asserts after edge 2 and not on another edge.
        # An armed synchronizer delay allows one more edge.
        # The release side below counts from the release edge the same way.
        cdc_extra = cdc_extra_cycles()
        sync_last = _SYNC_EDGES + cdc_extra
        sync_text = (
            f"expected edge {_SYNC_EDGES} to {sync_last} "
            f"(2-flop synchronizer, cdc_extra={cdc_extra})"
        )
        clear_edge = await self._first_edge_at(
            cocotb.top.trng_reset_active_probe_o, 1, sync_last + 1
        )
        self._grade(
            "CHK-TRNG-CLEAR-SYNC",
            _SYNC_EDGES <= clear_edge <= sync_last,
            f"clear low on the clk_i edge the gated reset fell, then asserted on edge "
            f"{clear_edge or 'none'} after it (none = still low after edge {sync_last + 1}), "
            f"{sync_text}",
        )

        # The watcher returns on the edge the gated reset first reads low, so it is
        # done here and the await does not resume this coroutine in ReadOnly.
        assert seed_at_fall.done(), "the reset-fall watcher did not see the TRNG reset fall"
        pending, km_valid, endpoints = await seed_at_fall
        if pending != 1:
            msg = (
                f"CTRL-MISSING TRNG-SEED-PENDING: seed_valid={pending} on the last clk_i edge "
                "before the TRNG reset fall, expected 1"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-TRNG-SEED-PENDING seen: seed_valid=1 at the TRNG reset fall")
        # The consumers are held and EDN is disabled, so the Key Manager and crypto endpoint
        # queues meet the reset with words that CHK-TRNG-NO-EARLY-SEED must not see again.
        # The pool takes its words, so its endpoint valid is logged only.
        crypto_valid, pool_valid = (
            (None, None) if endpoints is None else (endpoints >> 1 & 1, endpoints >> 2 & 1)
        )
        line = (
            f"km stream valid={km_valid} crypto endpoint valid={crypto_valid} on the last clk_i "
            f"edge before the reset, expected 1 and 1 (pool endpoint valid={pool_valid}, logged "
            "only)"
        )
        if km_valid != 1 or crypto_valid != 1:
            msg = f"CTRL-MISSING TRNG-ENDPOINT-QUEUED: {line}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-TRNG-ENDPOINT-QUEUED seen: %s", line)

        await reset_task
        await late_task
        # Grade in address order: ESRC, CSRNG, EDN.
        issue_order = [addr for addr, slot in zip(drain_addrs, slots, strict=True) if slot == 0]
        issue_order += [addr for _, addr in late]
        drain_reads = [drain_reads[issue_order.index(addr)] for addr in drain_addrs]
        drain_responses = []
        for name, event in zip(("esrc", "csrng", "edn"), drain_reads, strict=True):
            try:
                await with_timeout(event.wait(), 10_000, "ns")
            except SimTimeoutError:
                self._grade(
                    "CHK-TRNG-DRAIN",
                    False,
                    f"slots={list(slots)} {name} read got no response in 10000 ns; stages=["
                    + ", ".join(
                        f"{stage}:req@{log['req']} ar@{log['ar']} r@{log['r']} iso@{log['iso']}"
                        for stage, log in zip(
                            ("esrc", "csrng", "edn"), self._stage_log, strict=True
                        )
                    )
                    + "]",
                )
            drain_responses.append(event.data)
        self._stage_watch_on = False
        await stage_watch
        # Only the drain reads target the three stages in this window, so the one
        # AR and one R handshake of each stage belong to its drain read. A read
        # the stage accepted before its isolate request rose, and whose answer
        # completes after that rise, is accepted traffic the isolate must drain
        # (reset_controller.adoc:145).
        stage_states = []
        stage_text = []
        stage_ar_req = []
        iso_early = []
        for name, log in zip(("esrc", "csrng", "edn"), self._stage_log, strict=True):
            assert log["req"] is not None and len(log["ar"]) == 1 and len(log["r"]) == 1, (
                f"{name} isolate stage: request cycle {log['req']}, AR handshakes {log['ar']}, "
                f"R handshakes {log['r']}; expected one request and one read"
            )
            req, (ar,), (r,) = log["req"], log["ar"], log["r"]
            if r <= req:
                state = "answered"
            elif ar < req:
                state = "drained"
            else:
                state = "new"
            stage_states.append(state)
            stage_ar_req.append((ar, req))
            iso = log["iso"]
            stage_text.append(f"{name}:req@{req} ar@{ar} r@{r} iso@{iso} {state}")
            # "Each isolate unit drains its accepted transactions, then reports isolated"
            # (reset_controller.adoc:145).
            if state == "drained" and (iso is None or iso <= r):
                iso_early.append(name)
        # The loop ends on the EDN stage.
        line = f"edn req@{req} ar@{ar} r@{r} {state}"
        open_missing = ""
        if state == "drained" and r >= req + _DRAIN_OPEN_CLKS:
            self.logger.info(
                "CTRL-TRNG-DRAIN-OPEN seen: %s, answer open %d or more clocks after the request",
                line,
                _DRAIN_OPEN_CLKS,
            )
        else:
            open_missing = (
                f"CTRL-MISSING TRNG-DRAIN-OPEN: {line}, expected drained with the answer "
                f"{_DRAIN_OPEN_CLKS} or more clocks after the request"
            )
            self.logger.error(open_missing)
        drain_codes = [worst_resp(getattr(response, "resp", None)) for response in drain_responses]
        drained_codes = [
            code
            for state, code in zip(stage_states, drain_codes, strict=True)
            if state == "drained"
        ]
        drain_data = [
            int.from_bytes(bytes(response.data), "little") for response in drain_responses
        ]
        # An accepted read drains OKAY; a read the isolate did not accept gets
        # the isolated answer (reset_controller.adoc:142-144, :158).
        refused_data = [
            data for code, data in zip(drain_codes, drain_data, strict=True) if code == RESP_SLVERR
        ]
        # An OKAY drain read of ESRC COMPONENT_ID was forwarded to ESRC, so it
        # returns the RDL reset of that read-only register (entropy_source.rdl
        # COMPONENT_ID). The INTR_STATE reads return live interrupt state that
        # no text fixes at this point, so their OKAY data is logged only.
        # A read the stage accepted strictly after its isolate request rose is a
        # new transaction: SLVERR with the isolated read data
        # (reset_controller.adoc:142-144). An AR in the cycle the request rises
        # is logged only: no text states which side of the request it falls on.
        new_bad = []
        for name, state, (ar, req), code, data in zip(
            ("esrc", "csrng", "edn"),
            stage_states,
            stage_ar_req,
            drain_codes,
            drain_data,
            strict=True,
        ):
            if state != "new":
                continue
            if ar == req:
                self.logger.info(
                    "INFO-TRNG-DRAIN-SAME-CYCLE: %s ar@%d req@%d resp=%d data=0x%08x; no text "
                    "states whether an AR accepted in the cycle the isolate request rises "
                    "is a new transaction (reset_controller.adoc:142-145)",
                    name,
                    ar,
                    req,
                    code,
                    data,
                )
            elif code != RESP_SLVERR or data != ISO_DATA:
                new_bad.append(f"{name}:resp={code} data=0x{data:08x}")
        cid_golden = ENTROPY_SOURCE.reset("COMPONENT_ID")
        # The forwarding term rests on the ESRC COMPONENT_ID read, so the ESRC
        # stage must be the drained one; a run where it answered before its
        # isolate request rose grades no forwarded read.
        esrc_drained = stage_states[0] == "drained"
        cid_bad = [
            data
            for addr, code, data in zip(drain_addrs, drain_codes, drain_data, strict=True)
            if addr == ESRC_COMPONENT_ID and code == RESP_OKAY and data != cid_golden
        ]
        self._grade(
            "CHK-TRNG-DRAIN",
            len(drain_codes) == 3
            and all(code in (RESP_OKAY, RESP_SLVERR) for code in drain_codes)
            and len(drained_codes) > 0
            and esrc_drained
            and all(code == RESP_OKAY for code in drained_codes)
            and not iso_early
            and all(data == ISO_DATA for data in refused_data)
            and not new_bad
            and not cid_bad,
            f"slots={list(slots)} reads={len(drain_codes)} codes={drain_codes} "
            f"data=[{','.join(f'0x{data:08x}' for data in drain_data)}] "
            f"okay={drain_codes.count(RESP_OKAY)} slverr={len(refused_data)} "
            f"stages=[{', '.join(stage_text)}] "
            f"drained={len(drained_codes)} esrc_drained={int(esrc_drained)}/1 "
            f"iso_early=[{', '.join(iso_early)}] new_bad=[{', '.join(new_bad)}] "
            f"expected: 3 reads, each OKAY or SLVERR, at least one read drained "
            f"(stage AR before its isolate request rose, R after it), the ESRC read drained, "
            f"each drained read OKAY and answered before its stage reports isolated, "
            f"each new read (stage AR after its isolate request rose) SLVERR with data "
            f"0x{ISO_DATA:08x}, "
            f"each SLVERR with data 0x{ISO_DATA:08x}, "
            f"an OKAY ESRC COMPONENT_ID read with data 0x{cid_golden:08x}",
        )
        if open_missing:
            raise AssertionError(open_missing)
        set_trng_drain_pass(True, self.logger)

        await ClockCycles(cocotb.top.clk_i, 20)
        depth_after = self._packer_depth()
        assert depth_after == 0, (
            "CHK-TRNG-PACKER FAIL: TRNG reset did not scrub the half-packed entropy word: "
            f"packer depth {depth_before} before the reset, {depth_after} after; expected 1 "
            "before, 0 after"
        )
        self.logger.info(
            "CHK-TRNG-PACKER PASS: the parked half-packed entropy word was scrubbed "
            "by the coordinated reset: packer depth %d before the reset, %d after; "
            "expected 1 before, 0 after",
            depth_before,
            depth_after,
        )

        # Once the coordinated reset is active, each internal CSR isolate must
        # reject new traffic with the isolated answer, without forwarding it
        # into the reset domain.
        iso_golden = ISO_DATA
        iso_answers: list[tuple[str, int, int]] = []
        for name, addr in (
            ("esrc", ESRC_COMPONENT_ID),
            ("csrng", CSRNG_INTR_ENABLE),
            ("edn", EDN_INTR_ENABLE),
        ):
            isolated_csr = await self._read(addr, expect_error=True)
            iso_answers.append((name, isolated_csr.resp_code, isolated_csr.rdata))
        self._grade(
            "CHK-TRNG-SLVERR",
            all(code == RESP_SLVERR and data == iso_golden for _, code, data in iso_answers),
            " ".join(f"{name}=resp{code}/0x{data:08x}" for name, code, data in iso_answers)
            + f" expected: resp{RESP_SLVERR}/0x{iso_golden:08x} on each of esrc, csrng, edn",
        )

        sel_after = (await self._read(EXT_TRNG_SRC_SEL)).rdata & _SRC_SEL_MASK
        assert sel_after == _SRC_SEL_PARKED, (
            f"CHK-TRNG-EXTERNAL FAIL: internal TRNG reset changed EXT_TRNG_SRC_SEL from "
            f"{_SRC_SEL_PARKED:#x} to {sel_after:#x}"
        )
        self.logger.info(
            "CHK-TRNG-EXTERNAL PASS: EXT_TRNG_SRC_SEL still reads the non-reset "
            "value 0x%x after the internal reset, so the source-select CSR is "
            "outside the TRNG reset domain",
            sel_after,
        )

        # JTAG overrides the final reset after the isolation sequence.
        # Release software reset underneath it and prove isolation clears while
        # the final reset remains asserted.
        jtag_reset = cocotb.top.jtag_trng_rst_hold_i
        jtag_reset.value = 1
        await resets.release("trng")
        for _ in range(1_000):
            assert int(cocotb.top.trng_gated_rst_n_probe_o.value) == 0, (
                "CHK-TRNG-JTAG FAIL: software release bypassed the final JTAG TRNG reset override"
            )
            if int(cocotb.top.trng_axi_isolated_probe_o.value) == 0:
                break
            await ClockCycles(cocotb.top.clk_i, 1)
        else:
            raise AssertionError(
                "CHK-TRNG-JTAG FAIL: TRNG isolation did not clear during JTAG reset"
            )

        # No old seed and no old stream word may appear after the release: ESRC, CSRNG,
        # EDN and the endpoint queues are one reset domain (hw/sys/sep/doc/trng.adoc:172-173),
        # and a new seed needs a whole startup window first
        # (hw/ip/entropy_source/doc/architecture.adoc:125, :227-228). The seed count is
        # taken at the generator enable, the stream counts _STREAM_HOLD clocks after the
        # seed, with EDN still disabled: the chain gives no data until EDN is
        # reinitialized too (trng.adoc:198-199).
        self._seed_clocks = 0
        self._seed_high = 0
        self._stream_high = [0, 0, 0]
        seed_watch = cocotb.start_soon(self._watch_seed())
        # The override bit reaches the mux through a 2-flop synchronizer
        # (hw/sys/sep/doc/reset_controller.adoc:62-66), clocked by clk_i, the clock
        # the Reset Controller releases its resets on (:45-48). The clear lands between
        # two rising edges, so the first flop takes it on the first edge after the
        # clear, the second flop on the second edge, and the gated reset releases
        # on that second edge and not on another. An armed synchronizer delay allows
        # one more edge here, and one more in the clear release that follows.
        await FallingEdge(cocotb.top.clk_i)
        jtag_reset.value = 0
        await Timer(1, units="ps")
        assert int(cocotb.top.trng_gated_rst_n_probe_o.value) == 0, (
            "CHK-TRNG-JTAG FAIL: TRNG gated reset released before clk_i sampled the cleared "
            "JTAG override"
        )
        release_edge = await self._first_edge_at(
            cocotb.top.trng_gated_rst_n_probe_o, 1, sync_last + 1
        )
        assert _SYNC_EDGES <= release_edge <= sync_last, (
            f"CHK-TRNG-JTAG FAIL: TRNG gated reset released on clk_i edge {release_edge or 'none'} "
            f"after the JTAG override cleared (none = still held after edge {sync_last + 1}), "
            f"{sync_text}"
        )
        assert int(cocotb.top.trng_reset_active_probe_o.value) == 1, (
            "CHK-TRNG-JTAG FAIL: TRNG clear released in the same cycle the gated reset released"
        )
        clear_release_edge = await self._first_edge_at(
            cocotb.top.trng_reset_active_probe_o, 0, sync_last + 1
        )
        assert _SYNC_EDGES <= clear_release_edge <= sync_last, (
            f"CHK-TRNG-JTAG FAIL: TRNG clear released on clk_i edge {clear_release_edge or 'none'} "
            f"after the gated reset released (none = still set after edge {sync_last + 1}), "
            f"{sync_text}"
        )
        self.logger.info(
            "CHK-TRNG-JTAG PASS: the JTAG override held the coordinated reset through a "
            "software release, isolation cleared under it, the gated reset released "
            "on clk_i edge %d after the override cleared, and clear released on edge %d "
            "after that; each %s",
            release_edge,
            clear_release_edge,
            sync_text,
        )

        held = await resets.read_back()
        for consumer in ("km", "otbn", "aes", "kmac"):
            assert not (held & (1 << SW_RESET_N_BIT[consumer])), (
                f"CHK-TRNG-CONSUMERS-HELD FAIL: {consumer} was released before fresh entropy "
                "recovery"
            )
        assert held & (1 << SW_RESET_N_BIT["trng"]), (
            "CHK-TRNG-CONSUMERS-HELD FAIL: TRNG was not released for ordered reinitialization"
        )
        self.logger.info(
            "CHK-TRNG-CONSUMERS-HELD PASS: km/otbn/aes/kmac stayed held while TRNG was "
            "released for reinitialization (SW_RESET_N=0x%08x)",
            held,
        )
        assert not ((await self._read(ESRC_FIPS_LOCK)).rdata & _FIPS_LOCK_BIT), (
            "CHK-TRNG-CSR-RESET FAIL: shared TRNG reset did not clear ESRC FIPS_LOCK"
        )
        csrng_ie_after = (await self._read(CSRNG_INTR_ENABLE)).rdata & csrng_ie
        edn_ie_after = (await self._read(EDN_INTR_ENABLE)).rdata & edn_ie
        csrng_ie_reset = CSRNG.reset("INTR_ENABLE") & csrng_ie
        edn_ie_reset = EDN.reset("INTR_ENABLE") & edn_ie
        assert csrng_ie_after == csrng_ie_reset, (
            "CHK-TRNG-CSR-RESET FAIL: CSRNG INTR_ENABLE did not return to its reset "
            f"0x{csrng_ie_reset:x}: 0x{csrng_ie_set:x} -> 0x{csrng_ie_after:x}"
        )
        assert edn_ie_after == edn_ie_reset, (
            "CHK-TRNG-CSR-RESET FAIL: EDN INTR_ENABLE did not return to its reset "
            f"0x{edn_ie_reset:x}: 0x{edn_ie_set:x} -> 0x{edn_ie_after:x}"
        )

        # CTRL[0] is reserved RAZ/WI: it reads 0, a write of 1 is ignored,
        # and the other fields take only what the same write carries. The write
        # also flips DOWNSAMPLE_RATE bit 0 (FIPS_LOCK is clear here), so the
        # read-back shows that this write landed (CTRL-TRNG-RSVD0-LANDED).
        esrc_ctrl = (await self._read(ESRC_CTRL)).rdata & 0xFFFF_FFFF
        assert (esrc_ctrl & _ESRC_CTRL_RSVD0) == 0, (
            "CHK-TRNG-CSR-RESET FAIL: reserved ESRC CTRL[0] is not RAZ before the write: "
            f"0x{esrc_ctrl:x}"
        )
        esrc_ctrl_want = esrc_ctrl ^ _ESRC_CTRL_DS_LSB
        await self._write(ESRC_CTRL, esrc_ctrl_want | _ESRC_CTRL_RSVD0)
        esrc_ctrl_after = (await self._read(ESRC_CTRL)).rdata & 0xFFFF_FFFF
        landed = (esrc_ctrl_after & _ESRC_CTRL_DS_LSB) == (esrc_ctrl_want & _ESRC_CTRL_DS_LSB)
        if not landed:
            msg = (
                f"CTRL-MISSING TRNG-RSVD0-LANDED: CTRL 0x{esrc_ctrl:x}, wrote "
                f"0x{esrc_ctrl_want | _ESRC_CTRL_RSVD0:x}, read 0x{esrc_ctrl_after:x}: the "
                "DOWNSAMPLE_RATE bit 0 carried in the RSVD0 write did not land"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-TRNG-RSVD0-LANDED seen: CTRL 0x%x -> wrote 0x%x -> read 0x%x "
            "(DOWNSAMPLE_RATE bit 0 landed)",
            esrc_ctrl,
            esrc_ctrl_want | _ESRC_CTRL_RSVD0,
            esrc_ctrl_after,
        )
        assert (esrc_ctrl_after & _ESRC_CTRL_RSVD0) == 0, (
            "CHK-TRNG-CSR-RESET FAIL: reserved ESRC CTRL[0] took a write of 1: "
            f"0x{esrc_ctrl_after:x}"
        )
        assert esrc_ctrl_after == esrc_ctrl_want, (
            f"CHK-TRNG-CSR-RESET FAIL: writing reserved ESRC CTRL[0] changed other fields: wrote "
            f"0x{esrc_ctrl_want | _ESRC_CTRL_RSVD0:x} over 0x{esrc_ctrl:x}, read "
            f"0x{esrc_ctrl_after:x}, expected 0x{esrc_ctrl_want:x}"
        )
        await self._write(ESRC_CTRL, esrc_ctrl)
        esrc_ctrl_restored = (await self._read(ESRC_CTRL)).rdata & 0xFFFF_FFFF
        assert esrc_ctrl_restored == esrc_ctrl, (
            f"ESRC CTRL did not restore to 0x{esrc_ctrl:x}: read 0x{esrc_ctrl_restored:x}"
        )
        self.logger.info(
            "CHK-TRNG-CSR-RESET PASS: ESRC FIPS_LOCK cleared, CSRNG INTR_ENABLE "
            "0x%x->0x%x and EDN 0x%x->0x%x returned to reset, CTRL[0] RAZ then WI on a "
            "landed write",
            csrng_ie_set,
            csrng_ie_after,
            edn_ie_set,
            edn_ie_after,
        )

        # TRNG is released for reinitialization, but EDN is reset/disabled and
        # consumers remain held. The synchronous clear must have removed every
        # cached word and any half-packed input. Reconfiguration below switches
        # all three source legs back to the internal DRBG.
        await self._wait_pool_level(nonzero=False, chk="CHK-TRNG-STALE")
        empty_pop = await self._read(POOL_POP, length=8, expect_error=True)
        # A live empty pool refuses the pop with SLVERR (doc/entropy_pool.adoc:31-33).
        # DECERR would mean the aperture decoded as unused or reset-isolated,
        # which is the opposite of recovery. No text states the read data of the
        # refused pop, so the data is logged only.
        self.logger.info(
            "INFO-TRNG-STALE-RDATA rdata=0x%016x resp=%d chk=CHK-TRNG-STALE",
            empty_pop.rdata,
            empty_pop.resp_code,
        )
        self._grade(
            "CHK-TRNG-STALE",
            empty_pop.resp_code == RESP_SLVERR,
            f"pool level {pre_reset_level} before the reset, 0 after it, empty pop "
            f"resp={empty_pop.resp_code} expected={RESP_SLVERR} (SLVERR), so the pool "
            "holds no pre-reset word",
        )

        cfg = self.entropy_cfg
        await self.start_seq(SepEsrcConfigSeq("esrc_reconfig", cfg=cfg, reset_trng=False))
        # RING_OSC_ENABLE resets to generators on, so the enable below starts them
        # only when the generators-off write of this sequence landed.
        await self.drbg_sb.grade_ro_enable(self, GENERATORS_OFF)
        # The check returns in ReadOnly; a FAIL below writes the FCOV gate.
        await NextTimeStep()
        early_high, early_clocks = self._seed_high, self._seed_clocks
        early_streams = list(self._stream_high)
        if early_high or any(early_streams):
            self._grade(
                "CHK-TRNG-NO-EARLY-SEED",
                False,
                f"seed_valid_high_clocks={early_high} stream_valid_high_clocks={early_streams} "
                f"[km,crypto,pool] of watched_clocks={early_clocks} before the generator "
                "enable, expected 0 and 0 on each stream",
            )
        await self.start_seq(SepEsrcEnableGeneratorsSeq("esrc_restart_gens"))
        fresh_seed = await self.wait_seed_ready()
        # The wait returns in ReadOnly; a FAIL below writes the FCOV gate.
        await NextTimeStep()
        assert fresh_seed, "CHK-TRNG-FRESH FAIL: ESRC did not produce a fresh seed after reset"
        at_seed = self._seed_clocks
        await ClockCycles(cocotb.top.clk_i, _STREAM_HOLD)
        # The watcher counts an edge in its ReadOnly phase.
        await ReadOnly()
        await NextTimeStep()
        seed_watch.kill()
        stream_clocks, stream_high = self._seed_clocks, list(self._stream_high)
        hold_clocks = stream_clocks - at_seed
        self._grade(
            "CHK-TRNG-NO-EARLY-SEED",
            early_high == 0
            and early_clocks > 0
            and not any(stream_high)
            and hold_clocks >= _STREAM_HOLD,
            f"seed_valid_high_clocks={early_high} of watched_clocks={early_clocks} from the "
            f"JTAG override clear to the generator enable, seed_after_enable={int(fresh_seed)}, "
            f"stream_valid_high_clocks={stream_high} [km,crypto,pool] of "
            f"stream_clocks={stream_clocks} from the JTAG override clear to the end of the "
            f"hold, with EDN still disabled, {hold_clocks} of them after the seed (want >= "
            f"{_STREAM_HOLD}); expected 0 seed clocks, then a seed, and 0 on each stream",
        )
        await self.start_seq(SepEsrcEnableEdnSeq("edn_restart"))
        streams = {
            "km": cocotb.top.km_entropy_tvalid_o,
            "crypto": cocotb.top.axis1_tvalid_o,
            "pool": cocotb.top.axis2_tvalid_o,
        }
        first = dict.fromkeys(streams, 0)
        for edge in range(1, _STREAM_HOLD + 1):
            await RisingEdge(cocotb.top.clk_i)
            await Timer(1, units="ps")
            for name, sig in streams.items():
                if not first[name] and sig.value.is_resolvable and int(sig.value) == 1:
                    first[name] = edge
            if all(first.values()):
                break
        line = (
            f"stream valid on clk_i edge km={first['km']} crypto={first['crypto']} "
            f"pool={first['pool']} after the EDN enable (0 = none), expected 1 to "
            f"{_STREAM_HOLD} on each"
        )
        if not all(first.values()):
            msg = f"CTRL-MISSING TRNG-STREAM-HOLD: {line}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-TRNG-STREAM-HOLD seen: %s", line)
        assert (await self._read(ESRC_FIPS_LOCK)).rdata & _FIPS_LOCK_BIT, (
            "CHK-TRNG-FRESH FAIL: recovery did not restore ESRC FIPS_LOCK"
        )

        fresh_level = await self._wait_pool_level(nonzero=True, chk="CHK-TRNG-FRESH")
        fresh_pop = await self._read(POOL_POP, length=8)
        assert fresh_pop.resp_ok, (
            "CHK-TRNG-FRESH FAIL: fresh entropy-pool read failed after recovery"
        )
        self.logger.info(
            "CHK-TRNG-FRESH PASS: ESRC produced a fresh seed, FIPS_LOCK was restored, "
            "and the pool refilled to %d and served an OKAY pop",
            fresh_level,
        )
        return fresh_level

    async def _watch_pool_ar(self, rec: dict) -> None:
        """Per clk_i rising edge, count pool AR handshakes and the current run of
        ARVALID 1 with ARREADY 0. Once ``rec['armed']`` is set, stop at the first
        edge the TRNG clear reads 1 and record the AR state of that edge."""
        top = cocotb.top
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            hs = self.rd_known(top.entropy_pool_axi_hs_o, _POOL_AR_VALID | _POOL_AR_READY)
            valid, ready = bool(hs & _POOL_AR_VALID), bool(hs & _POOL_AR_READY)
            if rec["armed"] and self.rd_known(top.trng_reset_active_probe_o):
                rec["clear"] = rec["edges"]
                rec["clear_ar"] = (int(valid), int(ready))
                return
            rec["edges"] += 1
            rec["ar_hs"] += int(valid and ready)
            rec["wait_run"] = rec["wait_run"] + 1 if valid and not ready else 0
            rec["wait_max"] = max(rec["wait_max"], rec["wait_run"])

    async def _pool_data(self, name: str) -> SepAxiAccessSeq:
        """One 64-bit DATA read whose response the caller grades."""
        seq = SepAxiAccessSeq(
            name, op=SepAxiOp.READ, addr=POOL_POP, length=8, allow_ungraded_read_resp=True
        )
        await self.start_seq(seq)
        return seq

    async def _consumers_held(self, resets: SepSwReset, where: str) -> int:
        """CTRL-TRNG-CONSUMERS-HOLD: SW_RESET_N reads the four consumer bits 0 and the
        TRNG bit 1. A later TRNG write carries the consumer bits again, so a hold write
        that is lost shows only in a read before it."""
        value = await resets.read_back()
        consumers = sum(1 << SW_RESET_N_BIT[c] for c in ("km", "otbn", "aes", "kmac"))
        trng = 1 << SW_RESET_N_BIT["trng"]
        line = f"{where} SW_RESET_N=0x{value:08x}"
        if value & (consumers | trng) != trng:
            msg = (
                f"CTRL-MISSING TRNG-CONSUMERS-HOLD: {line}, expected bits 0x{consumers:x} = 0 "
                f"and bit 0x{trng:x} = 1"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-TRNG-CONSUMERS-HOLD seen: %s", line)
        return value

    async def _pool_status(self) -> tuple[int, int]:
        seq = await self._read(POOL_STATUS)
        return seq.resp_code, pool_level(seq.rdata)

    async def _pool_clear_leg(self, resets: SepSwReset) -> None:
        """CHK-TRNG-POOL-CLEAR-AR and CHK-TRNG-POOL-CLEAR: the TRNG reset clears
        the queued pool words while a DATA read waits at the pool AR port.

        With the consumers held and the pool at level 24 or more, m_axi issues
        DATA reads with RREADY held, one read per AXI ID in turn, until one
        waits at the pool AR port; then the host writes SW_RESET_N.trng to 0.
        """
        neg = _NEG_POOL_CLEAR in cocotb.plusargs
        if neg:
            self.logger.info(
                "INFO-NEG-CONTROL: +%s writes SW_RESET_N without the TRNG bit cleared; "
                "CHK-TRNG-POOL-CLEAR-AR and CHK-TRNG-POOL-CLEAR must fail",
                _NEG_POOL_CLEAR,
            )
        await resets.park("aes", "kmac", "otbn", "km")
        await self._consumers_held(resets, "before the held pool reads")
        level = 0
        for _ in range(_CLEAR_CYCLES // 20):
            _, level = await self._pool_status()
            if level >= _CLEAR_LEVEL:
                break
            await ClockCycles(cocotb.top.clk_i, 20)
        hr = SepPoolHeldReads(self, hold=_HOLD_CLKS, timeout_cycles=2 * _HOLD_CLKS)
        rec = {
            "armed": False,
            "edges": 0,
            "ar_hs": 0,
            "wait_run": 0,
            "wait_max": 0,
            "clear": None,
            "clear_ar": None,
        }
        async with hr.window():
            watch = cocotb.start_soon(self._watch_pool_ar(rec))
            hr.hold_on()
            for k in range(_HOLD_READS):
                if rec["wait_run"] >= _HOLD_WAIT:
                    break
                hr.issue(k % _HOLD_IDS, 1)
                for _ in range(_HOLD_SETTLE):
                    if rec["wait_run"] >= _HOLD_WAIT:
                        break
                    await RisingEdge(cocotb.top.clk_i)
            waited = rec["wait_run"] >= _HOLD_WAIT
            before = rec["ar_hs"]
            write_edge = rec["edges"]
            rec["armed"] = True
            if neg:
                await resets.park()
            else:
                await resets.park("trng")
            for _ in range(_CLEAR_CYCLES):
                if watch.done():
                    break
                await RisingEdge(cocotb.top.clk_i)
            watch.kill()
            reads = await hr.results()
        await NextTimeStep()
        n = len(reads)
        clear = None if rec["clear"] is None else rec["clear"] - write_edge
        stim = (
            f"pool level {level} before the held reads (want >= {_CLEAR_LEVEL}), {n} DATA "
            f"reads on {len(set(hr.ids))} AXI IDs, pool AR wait {rec['wait_max']} clocks (want >= "
            f"{_HOLD_WAIT}), clear {clear} clk_i edges after the start of the SW_RESET_N "
            f"write (bound {_CLEAR_CYCLES} after its response), pool ARVALID,ARREADY at the "
            f"clear {rec['clear_ar']} (want (1, 0)), pool AR handshakes {before} "
            f"before the SW_RESET_N write (want < "
            f"{level}) and {rec['ar_hs'] - before} from the write to the clear (want 0)"
        )
        stim_ok = (
            level >= _CLEAR_LEVEL
            and waited
            and rec["clear"] is not None
            and rec["clear_ar"] == (1, 0)
            and before < level
            and rec["ar_hs"] == before
        )
        if stim_ok:
            self.logger.info("CTRL-TRNG-POOL-CLEAR-STIM: %s", stim)
        else:
            self.logger.error("CTRL-MISSING TRNG-POOL-CLEAR-STIM: %s", stim)
        # trng.adoc:182-185: the pool clears its queued entropy while its AXI
        # responder stays accessible; entropy_pool.adoc:31-33: a DATA read of an
        # empty pool returns SLVERR. Graded inside the reset, then after the release
        # with EDN at its reset (disabled), so nothing refills the pool.
        held_code, held_level = await self._pool_status()
        held_pop = await self._pool_data("trng_pool_clear_held")
        held = self.rd_known(cocotb.top.trng_gated_rst_n_probe_o) == 0
        if not neg:
            await resets.release("trng")
        released = False
        for _ in range(_CLEAR_CYCLES):
            if (
                self.rd_known(cocotb.top.trng_gated_rst_n_probe_o) == 1
                and self.rd_known(cocotb.top.trng_reset_active_probe_o) == 0
            ):
                released = True
                break
            await RisingEdge(cocotb.top.clk_i)
        rel_code, rel_level = await self._pool_status()
        rel_pop = await self._pool_data("trng_pool_clear_released")
        self.logger.info(
            "INFO-TRNG-POOL-CLEAR-RDATA held=0x%016x released=0x%016x chk=CHK-TRNG-POOL-CLEAR",
            held_pop.rdata,
            rel_pop.rdata,
        )
        okay = [d for r, d, t in reads if not t and r == RESP_OKAY]
        slverr = [d for r, d, t in reads if not t and r == RESP_SLVERR]
        timed_out = sum(t for _r, _d, t in reads)
        codes = [("timeout" if t else r) for r, _d, t in reads]
        # The pool answers one read at a time, so the clear can meet only the last
        # read it accepted before the reset write.
        queued, after = codes[: max(0, before - 1)], codes[before:]
        self.logger.info(
            "INFO-TRNG-POOL-CLEAR-AR-RESP ids=%s resp=%s chk=CHK-TRNG-POOL-CLEAR-AR",
            hr.ids,
            codes,
        )
        self.logger.info(
            "INFO-TRNG-POOL-CLEAR-AR-DATA slverr_rdata=%s",
            [f"0x{d:016x}" for d in slverr],
        )
        ar_verdict = (
            "CHK-TRNG-POOL-CLEAR-AR",
            timed_out == 0
            and len(okay) + len(slverr) == n
            and len(queued) >= 1
            and all(r == RESP_OKAY for r in queued)
            and len(after) >= 1
            and all(r == RESP_SLVERR for r in after),
            f"{n} held DATA reads: {len(okay)} OKAY, {len(slverr)} SLVERR, {timed_out} "
            f"timed out; {before} accepted before the SW_RESET_N write, all but the last with "
            f"responses {queued}, {len(after)} after it with responses {after}; expected every "
            f"read answered, OKAY ({RESP_OKAY}) on each read before the last one accepted before "
            f"the write, at least one, and SLVERR ({RESP_SLVERR}) on each read after the write, "
            f"at least one",
        )
        self._grade_all(
            [
                (
                    "CHK-TRNG-POOL-CLEAR",
                    held
                    and held_code == RESP_OKAY
                    and held_level == 0
                    and held_pop.resp_code == RESP_SLVERR
                    and released
                    and rel_code == RESP_OKAY
                    and rel_level == 0
                    and rel_pop.resp_code == RESP_SLVERR,
                    f"inside the TRNG reset (gated reset low after the reads={int(held)}): STATUS "
                    f"resp={held_code} level={held_level}, DATA resp={held_pop.resp_code}; after "
                    f"the release (released={int(released)}): STATUS resp={rel_code} "
                    f"level={rel_level}, DATA resp={rel_pop.resp_code}; expected STATUS "
                    f"{RESP_OKAY} with level 0 and DATA {RESP_SLVERR} (SLVERR) both times",
                ),
                ar_verdict,
            ]
        )
        if not stim_ok:
            raise AssertionError(f"CTRL-MISSING TRNG-POOL-CLEAR-STIM: {stim}")
        end = await self._consumers_held(resets, "at the end of the pool-clear leg")
        self.logger.info(
            "INFO-TRNG-POOL-CLEAR-END: consumers stay held; TRNG released, not reconfigured "
            "(SW_RESET_N=0x%08x)",
            end,
        )

    async def _reset_wait_leg(self, resets: SepSwReset) -> None:
        """The TRNG reset waits for each of its three paths: one read makes one path
        report isolated last, for ESRC, CSRNG and EDN in turn."""
        top = cocotb.top
        mask = sum(1 << bit for bit in _TRNG_STAGES)
        names = ("esrc", "csrng", "edn")
        for path, addr in enumerate((ESRC_COMPONENT_ID, CSRNG_INTR_STATE, EDN_INTR_STATE)):
            text = ""
            for slot in _WAIT_SLOTS:
                self._stage_log = [
                    {"req": None, "iso": None, "ar": [], "r": []} for _ in _TRNG_STAGES
                ]
                self._stage_watch_on = True
                stage_watch = cocotb.start_soon(self._watch_drain_stages())
                reset_task = cocotb.start_soon(resets.park("trng"))
                if slot:
                    await ClockCycles(top.clk_i, slot)
                read = self.env.axi_agent.driver.axi.init_read(address=addr, length=4, size=2)
                where = f"path={names[path]} slot={slot}"

                for _ in range(_WAIT_CYCLES):
                    await RisingEdge(top.clk_i)
                    await Timer(1, units="ps")
                    if self.rd_known(top.trng_gated_rst_n_probe_o) == 0:
                        break
                else:
                    self._grade(
                        "CHK-TRNG-RST-WAIT",
                        False,
                        f"{where}: the TRNG reset did not fall in {_WAIT_CYCLES} clocks",
                    )
                isolated = self.rd_known(top.crypto_isolated_probe_o, mask)
                at_fall = [isolated >> bit & 1 for bit in _TRNG_STAGES]
                if at_fall != [1, 1, 1]:
                    self._grade(
                        "CHK-TRNG-RST-WAIT",
                        False,
                        f"{where}: TRNG reset fell with esrc,csrng,edn isolated={at_fall}, "
                        "expected [1, 1, 1]",
                    )

                await reset_task
                try:
                    await with_timeout(read.wait(), 10_000, "ns")
                except SimTimeoutError:
                    self._grade(
                        "CHK-TRNG-RST-WAIT", False, f"{where}: the read got no answer in 10000 ns"
                    )
                self._stage_watch_on = False
                await stage_watch
                await resets.release("trng")
                for _ in range(_WAIT_CYCLES):
                    await RisingEdge(top.clk_i)
                    await Timer(1, units="ps")
                    if (
                        self.rd_known(top.trng_gated_rst_n_probe_o) == 1
                        and self.rd_known(top.trng_reset_active_probe_o) == 0
                        and self.rd_known(top.crypto_isolated_probe_o, mask) == 0
                    ):
                        break
                else:
                    self._grade(
                        "CHK-TRNG-RST-WAIT",
                        False,
                        f"{where}: the TRNG domain did not release in {_WAIT_CYCLES} clocks",
                    )

                iso = [log["iso"] for log in self._stage_log]
                lead = iso[path] - max(iso[:path] + iso[path + 1 :])
                text = (
                    f"{where} isolated at esrc={iso[0]} csrng={iso[1]} edn={iso[2]}, "
                    f"{names[path]} after the other two by {lead} clock(s) "
                    f"(want >= {_WAIT_LEAD})"
                )
                if lead >= _WAIT_LEAD:
                    break
            else:
                msg = f"CTRL-MISSING TRNG-RST-WAIT-{names[path].upper()}: last try {text}"
                self.logger.error(msg)
                raise AssertionError(msg)
            self.logger.info("CTRL-TRNG-RST-WAIT seen: %s", text)
            self._grade(
                "CHK-TRNG-RST-WAIT",
                True,
                f"{where}: TRNG reset fell with esrc,csrng,edn isolated={at_fall}, "
                "expected [1, 1, 1]",
            )
