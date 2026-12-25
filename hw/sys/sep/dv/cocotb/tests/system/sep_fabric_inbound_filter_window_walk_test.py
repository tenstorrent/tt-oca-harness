# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every inbound-filter entry with full-width 56-bit windows, on live traffic.

RANDCFG. With the inbound filter active (real PROD fuse sense, sep_debug=0),
the CPU-LSU master stages a value in a pure-RW CSR (SEP_SW_DEBUG, address X)
and programs one inbound entry at a time; the external SMN master, the only
path through the inbound filter, then reads X. Only the entry under test is
enabled, and the filter blocks by default, so the response shows whether X is
inside the programmed 56-bit window:
  * inside  -> OKAY and the staged value (the read reached the CSR);
  * outside -> DECERR and not the staged value.

Value plan per entry: START takes S_B then ~S_B (both above X), END takes E
then ~E (both at or above X), and both return to reset at the end. So every
START_ADDR and END_ADDR bit of every entry takes a 0->1 and a 1->0 step, and
the upper bits [55:32] decide the response of a read whose own upper bits are
zero.

CTRL-FILTER-ACTIVE (bench precondition at bring-up): the FEAT_CTRL readback
equals ``feat_ctrl_expected`` for the PROD image, with SEC_DIS from
``lcc_security_disable_probe_o``, and SEP_DBG reads 0, so the inbound filter
is active. A mismatch fails the leaf before any check runs.

Checkers:
  CHK-WALK-READBACK  every START/END (56 bits) and FILTER_CONFIG write to the
                     entry under test, bit-leg windows included, reads back
                     as the readback model says. The setup disable of every
                     entry before the walk is not graded.
  CHK-WALK-ALLOW     windows [S, E] and [S, ~E] with S <= X <= E, ~E answer
                     OKAY with the staged value.
  CHK-WALK-EXACT     the one granule that holds X answers OKAY with the
                     staged value; the next granule (X+8, SEP_NMI_VEC, staged
                     with its own value) answers DECERR without it. Control:
                     the one granule that holds X+8 answers OKAY with the X+8
                     value on the same entry.
  CHK-WALK-ABOVE     windows starting at S_B and ~S_B, both above X, answer
                     DECERR without the staged value.
  CHK-WALK-BELOW     a window ending below X answers DECERR without the
                     staged value.
  CHK-WALK-BIT       for every address bit k above the granule and for each
                     bound, a window where that bound's bit k alone decides
                     the response for one staged probe word (X or one of the
                     cold scratch words, chosen per bit): a compare that
                     ignores bit k of either bound flips the answer. For
                     k >= 32 the deciding bound is the one-hot 1<<k. Every
                     such window is read back (CHK-WALK-READBACK). Control:
                     on the same entry, each probe word that a deny leg uses
                     answers OKAY with its staged value through the one
                     granule that holds it, so the external master reaches
                     every probe word through the filter.
  CHK-WALK-WRITEBACK one drawn entry, two range writes from the reset bounds
                     (hw/ip/axi_filter/doc/index.adoc:124-129): START and END
                     in one 8-byte granule, neither on its granule edge, read
                     back as the widened values (START rounded down, END
                     rounded up); START and END in two adjacent granules,
                     neither on its granule edge, read back as written. Each
                     write is graded first with the coverage window closed,
                     with a read of X through the enabled entry (OKAY with the
                     staged value: matching widens the range in both cases);
                     the same write from the same reset bounds is then graded
                     again inside the coverage window. cp_writeback samples
                     only on the pass label writeback_pass, which the leaf
                     raises after the graded check passed over all four halves.
  CHK-WALK-HIGH      one drawn entry opens the window from X's granule to the
                     top of the 56-bit range. For every address bit k in
                     [32, 55], an external read and an external write of
                     (1 << k) | X answer an error response (not OKAY), and the
                     read does not return the staged value. The inbound port
                     forwards only addresses below 0x4000_0000; addresses above
                     it receive error responses
                     (hw/sys/sep/doc/memory_map.adoc:114-117). The text says
                     "error responses" without a code, so the leaf grades
                     "not OKAY" and logs the codes (INFO-WALK-HIGH-RESP).
                     GUARD-WALK-HIGH-REMAP: every probe address lies outside
                     the inbound remap window [SEP_GLOBAL_BASE_ADDR,
                     SEP_GLOBAL_BASE_ADDR + SEP_REGION_SIZE), read from the
                     CSRs, so the probes reach the crossbar unchanged.
                     Controls: through the same entry an external read of X
                     answers OKAY with the staged value before the probes
                     (CTRL-WALK-HIGH-REACH), every probe's AR and AW handshake
                     on m_axi carries the probe address (CTRL-WALK-HIGH-ISSUE),
                     each probe leaves the inbound filter as one AR and one AW
                     at the probe address on PR-INFLT, so the error comes from
                     the port limit past the filter (CTRL-WALK-HIGH-INFLT),
                     and an external write of X answers OKAY and the CPU-LSU
                     reads the written value (CTRL-WALK-HIGH-WRITE).
  CHK-WALK-HIGH-NOALIAS
                     after the high-address writes, whose low 32 bits are X,
                     an external read of X through the same entry answers OKAY
                     with the staged value: no high-address write reached X
                     (memory_map.adoc:114-117). CTRL-WALK-HIGH-WRITE shows that
                     a write which does reach X changes it.
  CHK-WALK-PROT      every entry's FILTER_CONFIG is written and read from the
                     CPU-LSU with AxPROT 0b001, then with AxPROT 0b010 and a
                     pattern that differs from the first in the RW fields
                     (the value before each write is read and logged): each
                     write answers OKAY and each read answers OKAY with the RW
                     fields written (filter_ctrl.rdl FILTER_CONFIG, sw = rw;
                     the entry stays disabled and unlocked). AxPROT is not a
                     decode input of the register bank, so the value must not
                     depend on it. CTRL-WALK-PROT-ISSUE: the s_axi AW and AR
                     handshakes carry the AxPROT of the pass.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_axi_agent import SepAxiOp
from env.sep_fabric_tap import AXPROT_LSU, SepFabricTap
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_writeback_pass
from env.sep_lcc_golden import LC_PROD, feat_ctrl_expected, lc_state_name
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, take_handshake
from seq_lib.sep_fabric_csr_bank_seq import (
    DBW_LSB,
    DBW_MASK,
    DBW_RO_VAL,
    F_ENTRY_ENABLED,
    F_READ_ALLOWED,
    FILTER_CFG_LO_FIELDS,
    FILTER_CONFIG,
    FILTER_RW_MASK,
    FILTER_STRIDE,
    INFILT_BASE,
)
from seq_lib.sep_fabric_entry_walk_seq import (
    ADDR_MASK,
    END_RESET,
    GRAN_MASK,
    GRANULE_BYTES,
    START_RESET,
    SepFilterEntryWalker,
    bit_legs,
    exact_window,
    granule,
)
from seq_lib.sep_inbound_filter_rule_seq import (
    INFILT_N_ENTRIES,
    RESP_DECERR,
    RESP_OKAY,
    TARGET_ADDR,
    SepInboundFilter,
    ext_read_seq,
    ext_write_seq,
)
from seq_lib.sep_lcc_inbound_filter_gating_seq import SepLccFeatCtrlCheckSeq
from seq_lib.sep_scratch_reset_seq import SCRATCH_COLD_0, SCRATCH_N, SCRATCH_STRIDE
from seq_lib.sep_sram_inbound_burst_seq import capture_ax

TEST = "sep_fabric_inbound_filter_window_walk_test"
_MAX_SENSE_CYCLES = 20_000
# A pass label is held this many clk_i edges so the sampler sees it.
_LABEL_CLOCKS = 2
# Distinct non-zero disable vectors so the decoded FEAT_CTRL is non-vacuous.
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0F
_SYS_DIS = 0x00FF_00FF_00FF_00FF
X = TARGET_ADDR
# Bit-leg probes: X and the cold scratch words, which the external master reaches
# through the inbound filter and which differ from X and each other in bits [5:3].
PROBE_ADDRS = [X] + [SCRATCH_COLD_0 + j * SCRATCH_STRIDE for j in range(SCRATCH_N)]
BIT_LEGS = list(bit_legs(PROBE_ADDRS))
# Probe words with a deny bit leg; each gets an allow control on every entry.
DENY_PROBES = sorted({i for _k, _f, _w, allow, i in BIT_LEGS if not allow})
# The granule after X (SEP_NMI_VEC, a pure-RW field nmi_vec[31:1]) is the
# EXACT deny probe; it is staged so that its allow control returns a known value.
X_NEXT = X + GRANULE_BYTES
X_NEXT_FIELD = SEP_CPU_CTRL.field_mask("SEP_NMI_VEC", "nmi_vec")
if granule(X) == 0 or X > (ADDR_MASK >> 1):
    raise RuntimeError(f"target 0x{X:x} leaves no room below or above it")
# The inbound port forwards addresses below this bound only
# (hw/sys/sep/doc/memory_map.adoc:114-117).
INBOUND_LIMIT = 0x4000_0000
HIGH_BITS = range(32, ADDR_MASK.bit_length())
HIGH_PROBES = [(1 << k) | X for k in HIGH_BITS]


def _hexes(addrs: list[int | None]) -> list[str]:
    return ["X" if a is None else hex(a) for a in addrs]


if X >= INBOUND_LIMIT or min(HIGH_PROBES) < INBOUND_LIMIT:
    raise RuntimeError("the high-address probes must sit above 0x4000_0000 and X below it")
GLOBAL_BASE = SEP_CPU_CTRL.addr("SEP_GLOBAL_BASE_ADDR")
REGION_SIZE = SEP_CPU_CTRL.addr("SEP_REGION_SIZE")
# FILTER_CONFIG RW fields the AxPROT leg writes; entry_enabled stays 0, so the
# leg grants nothing.
PROT_CFG_MASK = FILTER_RW_MASK & ~F_ENTRY_ENABLED
# AxPROT of the two passes: AxPROT[0] 1 (the LSU value), then 0.
PROT_PASSES = (AXPROT_LSU, 0b010)


class _EntryPlan:
    """Seed-derived windows for one entry (single source of truth)."""

    def __init__(self, rng: SepSeededRng, entry: int) -> None:
        self.entry = entry
        g = GRANULE_BYTES
        self.allow_start = rng.randrange(0, X + 1)
        # E and ~E must both hold X: E in [X, ADDR_MASK - X].
        self.allow_end = rng.randrange(X, ADDR_MASK - X + 1)
        # S_B and ~S_B must both sit above X's granule.
        lo = (granule(X) + 1) * g
        self.above_start = rng.randrange(lo, ADDR_MASK - lo + 1)
        self.below_end = rng.randrange(0, granule(X) * g)
        self.below_start = rng.randrange(0, self.below_end + 1)
        self.rng = rng


@pyuvm.test()
class sep_fabric_inbound_filter_window_walk_test(sep_base_test):
    """All inbound entries, START/END at full width, graded by external reads."""

    async def _bring_up_prod_filter_active(self) -> None:
        """Real-sense a PROD image -> sep_debug=0 (inbound filter active)."""
        image = self.select_efuse_image(
            lc_raw=LC_PROD, fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS}
        )
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        sec_dis = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        feat = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, sec_dis=sec_dis)
        ctl = SepLccFeatCtrlCheckSeq(feat)
        await self.start_seq(ctl)
        state = lc_state_name(image.lc_raw())
        if ctl.feat_ctrl != feat or ctl.sep_debug != 0:
            msg = (
                f"CTRL-FILTER-ACTIVE FAIL: feat_ctrl=0x{ctl.feat_ctrl:016x} golden=0x{feat:016x} "
                f"sep_debug={ctl.sep_debug} sec_dis={sec_dis} lc={state}"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-FILTER-ACTIVE PASS: feat_ctrl=0x%016x golden=0x%016x sep_debug=0 sec_dis=%d lc=%s",
            ctl.feat_ctrl,
            feat,
            sec_dis,
            state,
        )

    async def _ext_read(self, addr: int) -> tuple[int, int]:
        seq = ext_read_seq(addr)
        await self.start_ext_seq(seq)
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF

    async def _expect_allow(self, chk: str, e: int, addr: int, win, staged: int) -> None:
        resp, data = await self._ext_read(addr)
        assert resp == RESP_OKAY and data == staged, (
            f"{chk} FAIL: entry {e} ext read 0x{addr:08x} with window "
            f"0x{win[0]:014x}..0x{win[1]:014x} resp={resp} data=0x{data:08x}, "
            f"want OKAY and 0x{staged:08x}"
        )

    async def _expect_deny(self, chk: str, e: int, addr: int, win, staged: int) -> None:
        resp, data = await self._ext_read(addr)
        assert resp == RESP_DECERR, (
            f"{chk} FAIL: entry {e} ext read 0x{addr:08x} with window "
            f"0x{win[0]:014x}..0x{win[1]:014x} resp={resp}, want DECERR"
        )
        assert data != staged, (
            f"{chk} FAIL: entry {e} denied read 0x{addr:08x} returned the staged "
            f"value 0x{data:08x}; the blocked access reached the CSR"
        )

    def _grade(self, chk: str, ok: bool, values: str) -> None:
        """Log one PASS line; on a FAIL close the coverage window first, then raise."""
        if ok:
            self.logger.info("%s PASS %s", chk, values)
            return
        close_graded_window(self.logger)
        line = f"{chk} FAIL {values}"
        self.logger.error(line)
        raise AssertionError(line)

    async def _writeback_leg(
        self, filt, e: int, leg: str, start: int, end: int, staged: int, *, graded: bool
    ) -> None:
        """CHK-WALK-WRITEBACK: one range write from the reset bounds, read back."""
        if filt.models[e].start != START_RESET or filt.models[e].end != END_RESET:
            raise RuntimeError(f"entry {e} is not at the reset bounds before the {leg} leg")
        widened = (start & ~GRAN_MASK & ADDR_MASK, end | GRAN_MASK)
        if widened == (start, end):
            raise RuntimeError(f"{leg} leg 0x{start:x}..0x{end:x} sits on its granule edges")
        same = granule(start) == granule(end)
        want = widened if same else (start, end)
        if graded:
            open_graded_window(TEST, self.logger)
        try:
            await filt.program_window(e, start, end)
            got = await filt.read_window(e)
            self._grade(
                "CHK-WALK-WRITEBACK",
                got == want,
                f"leg={leg} entry={e} pass={'graded' if graded else 'first'} granules="
                f"{'one' if same else 'two'} written=0x{start:014x}/0x{end:014x} "
                f"read=0x{got[0]:014x}/0x{got[1]:014x} want=0x{want[0]:014x}/0x{want[1]:014x} "
                f"widened=0x{widened[0]:014x}/0x{widened[1]:014x}",
            )
            if graded:
                # The cp_writeback codes of the four read-backs sample only on
                # this release, inside the window, after the check passed.
                set_writeback_pass(True, self.logger)
                await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)
                set_writeback_pass(False)
                await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)
        finally:
            if graded:
                close_graded_window(self.logger)
        if not graded:
            # Matching widens the range in both cases, so X is admitted.
            await filt.set_enabled(e, True)
            resp, data = await self._ext_read(X)
            self._grade(
                "CHK-WALK-WRITEBACK",
                resp == RESP_OKAY and data == staged,
                f"leg={leg} entry={e} ext read 0x{X:08x} resp={resp} data=0x{data:08x} "
                f"want OKAY and 0x{staged:08x}",
            )
        await filt.restore(e)

    async def _read64(self, drv, addr: int) -> int:
        return (await drv.read_cpu(addr + 4)) << 32 | await drv.read_cpu(addr)

    async def _high_addr_leg(self, drv, filt, e: int, staged: int) -> None:
        """CHK-WALK-HIGH and CHK-WALK-HIGH-NOALIAS through one entry."""
        base = await self._read64(drv, GLOBAL_BASE) & ADDR_MASK
        size = await self._read64(drv, REGION_SIZE) & ADDR_MASK
        inside = [hex(a) for a in HIGH_PROBES if base <= a < base + size]
        self._grade(
            "GUARD-WALK-HIGH-REMAP",
            not inside,
            f"window=0x{base:014x}+0x{size:x} probes={len(HIGH_PROBES)} inside={inside}",
        )
        await filt.program_window(e, granule(X) * GRANULE_BYTES, ADDR_MASK)
        win = await filt.check_window(e, "high")
        await filt.set_enabled(e, True)
        resp, data = await self._ext_read(X)
        self._grade(
            "CTRL-WALK-HIGH-REACH",
            resp == RESP_OKAY and data == staged,
            f"entry={e} window=0x{win[0]:014x}..0x{win[1]:014x} read 0x{X:08x} "
            f"resp={resp} data=0x{data:08x} want OKAY and 0x{staged:08x}",
        )
        wval = (staged ^ 0xFFFF_FFFF) | 0x2
        rd_codes: set[int] = set()
        wr_codes: set[int] = set()
        inflt = SepFabricTap("PR-INFLT").start()
        for k, addr in zip(HIGH_BITS, HIGH_PROBES):
            mark = inflt.mark()
            ar_task = cocotb.start_soon(capture_ax("ar", "m_axi"))
            resp, data = await self._ext_read(addr)
            ar = take_handshake(ar_task)
            wr = ext_write_seq(addr, wval)
            aw_task = cocotb.start_soon(capture_ax("aw", "m_axi"))
            await self.start_ext_seq(wr)
            aw = take_handshake(aw_task)
            await ClockCycles(cocotb.top.clk_i, 1)
            f_ar = inflt.addrs(mark, "ar")
            f_aw = inflt.addrs(mark, "aw")
            line = (
                f"k={k} addr=0x{addr:014x} rd resp={resp} data=0x{data:08x} "
                f"wr resp={wr.resp_code} timed_out={wr.timed_out}"
            )
            if ar is None or aw is None or ar["addr"] != addr or aw["addr"] != addr:
                self._grade("CTRL-WALK-HIGH-ISSUE", False, f"{line} ar={ar} aw={aw}")
            if f_ar != [addr] or f_aw != [addr]:
                close_graded_window(self.logger)
                miss = (
                    f"CTRL-MISSING WALK-HIGH-INFLT: {line} pr_inflt_ar={_hexes(f_ar)} "
                    f"pr_inflt_aw={_hexes(f_aw)}; want one AR and one AW at the probe "
                    "address out of the inbound filter"
                )
                self.logger.error(miss)
                raise AssertionError(miss)
            if resp == RESP_OKAY or data == staged or wr.timed_out or wr.resp_code == RESP_OKAY:
                self._grade("CHK-WALK-HIGH", False, f"{line}; want an error response")
            rd_codes.add(resp)
            wr_codes.add(wr.resp_code)
        await inflt.stop()
        n = len(HIGH_PROBES)
        self.logger.info(
            "CTRL-WALK-HIGH-INFLT PASS: %d AR and %d AW handshakes out of the inbound filter "
            "(PR-INFLT) carried (1 << k) | 0x%08x, k=%d..%d: the filter admitted each probe",
            n,
            n,
            X,
            HIGH_BITS[0],
            HIGH_BITS[-1],
        )
        self.logger.info(
            "CTRL-WALK-HIGH-ISSUE PASS: %d AR and %d AW handshakes on m_axi carried "
            "(1 << k) | 0x%08x, k=%d..%d",
            n,
            n,
            X,
            HIGH_BITS[0],
            HIGH_BITS[-1],
        )
        self.logger.info(
            "CHK-WALK-HIGH PASS: %d reads and %d writes at (1 << k) | 0x%08x, k=%d..%d, "
            "answered an error response; no read returned 0x%08x",
            n,
            n,
            X,
            HIGH_BITS[0],
            HIGH_BITS[-1],
            staged,
        )
        self.logger.info(
            "INFO-WALK-HIGH-RESP: read codes=%s write codes=%s chk=CHK-WALK-HIGH "
            "(memory_map.adoc states error responses, no code)",
            sorted(rd_codes),
            sorted(wr_codes),
        )
        resp, data = await self._ext_read(X)
        self._grade(
            "CHK-WALK-HIGH-NOALIAS",
            resp == RESP_OKAY and data == staged,
            f"read 0x{X:08x} after {n} high writes of 0x{wval:08x}: resp={resp} "
            f"data=0x{data:08x} want OKAY and 0x{staged:08x}",
        )
        wr = ext_write_seq(X, wval)
        await self.start_ext_seq(wr)
        got = await drv.read_cpu(X)
        self._grade(
            "CTRL-WALK-HIGH-WRITE",
            not wr.timed_out and wr.resp_code == RESP_OKAY and got == wval,
            f"ext write 0x{X:08x}=0x{wval:08x} resp={wr.resp_code} cpu read=0x{got:08x}",
        )
        await drv.stage_target(X, staged)
        await filt.restore(e)

    async def _cfg_access(self, op: SepAxiOp, addr: int, prot: int, wdata: int = 0):
        """One 32-bit CPU-LSU access with ``prot``; returns the sequence and the handshake."""
        ch = "aw" if op is SepAxiOp.WRITE else "ar"
        task = cocotb.start_soon(capture_ax(ch, "s_axi"))
        seq = SepAxiAccessSeq(
            f"walk_prot_{op.value}", op=op, addr=addr, wdata=wdata, length=4, size=2, prot=prot
        )
        await self.start_seq(seq)
        return seq, take_handshake(task)

    async def _prot_leg(self, rng: SepSeededRng) -> None:
        """CHK-WALK-PROT: every entry's FILTER_CONFIG under AxPROT 0b001, then 0b010."""
        for e in range(INFILT_N_ENTRIES):
            cfg = INFILT_BASE + e * FILTER_STRIDE + FILTER_CONFIG
            prev = None
            for prot in PROT_PASSES:
                # The second pass writes a pattern that differs from the first
                # in the RW fields, so a dropped write reads back changed bits.
                val = (rng.getrandbits(32) & PROT_CFG_MASK) | F_READ_ALLOWED
                while prev is not None and not (val ^ prev) & FILTER_CFG_LO_FIELDS:
                    val = (rng.getrandbits(32) & PROT_CFG_MASK) | F_READ_ALLOWED
                pre, _ = await self._cfg_access(SepAxiOp.READ, cfg, prot)
                wr, aw = await self._cfg_access(SepAxiOp.WRITE, cfg, prot, val)
                rd, ar = await self._cfg_access(SepAxiOp.READ, cfg, prot)
                got = rd.rdata & 0xFFFF_FFFF
                line = (
                    f"entry={e} prot=0b{prot:03b} pre=0x{pre.rdata & 0xFFFF_FFFF:08x} "
                    f"prev={'none' if prev is None else f'0x{prev:08x}'} "
                    f"wrote=0x{val:08x} wr_ok={wr.resp_ok} "
                    f"rd_ok={rd.resp_ok} read=0x{got:08x} rw_mask=0x{FILTER_CFG_LO_FIELDS:08x} "
                    f"dbw={(got >> DBW_LSB) & DBW_MASK} dbw_exp={DBW_RO_VAL}"
                )
                if aw is None or ar is None or aw["prot"] != prot or ar["prot"] != prot:
                    self._grade("CTRL-WALK-PROT-ISSUE", False, f"{line} aw={aw} ar={ar}")
                ok = wr.resp_ok and rd.resp_ok
                self._grade(
                    "CHK-WALK-PROT",
                    ok
                    and (got & FILTER_CFG_LO_FIELDS) == (val & FILTER_CFG_LO_FIELDS)
                    and (got >> DBW_LSB) & DBW_MASK == DBW_RO_VAL,
                    line,
                )
                prev = val
        self.logger.info(
            "CTRL-WALK-PROT-ISSUE PASS: %d s_axi AW and AR handshake pairs carried the "
            "AxPROT of their pass",
            INFILT_N_ENTRIES * len(PROT_PASSES),
        )

    async def run_scenario(self) -> None:
        rng = SepSeededRng(self.random_seed())
        staged = rng.getrandbits(32) | 0x1  # non-zero, so a zero read cannot match
        plans = [_EntryPlan(rng, e) for e in range(INFILT_N_ENTRIES)]
        self.logger.info("inbound walk: %d entries, X=0x%08x staged=0x%08x", len(plans), X, staged)
        await self._bring_up_prod_filter_active()
        drv = SepInboundFilter(self)
        await drv.disable_all()
        probe_vals = [staged] + [rng.getrandbits(32) | 0x1 for _ in PROBE_ADDRS[1:]]
        next_val = (rng.getrandbits(32) | 0x2) & X_NEXT_FIELD
        for addr, val in [*zip(PROBE_ADDRS, probe_vals), (X_NEXT, next_val)]:
            await drv.stage_target(addr, val)
            got = await drv.read_cpu(addr)
            assert got == val, f"staged probe 0x{addr:08x}=0x{got:08x} != 0x{val:08x}"
        filt = SepFilterEntryWalker(
            self, bank_base=INFILT_BASE, bank="INFILT", n_entries=INFILT_N_ENTRIES
        )
        counts = dict.fromkeys(("ALLOW", "EXACT", "ABOVE", "BELOW", "BIT", "BIT_CTL"), 0)

        for p in plans:
            e = p.entry
            await filt.program_window(e, p.allow_start, p.allow_end)
            win = await filt.check_window(e, "allow")
            await filt.set_enabled(e, True)
            await self._expect_allow("CHK-WALK-ALLOW", e, X, win, staged)

            await filt.program_window(e, p.allow_start, ~p.allow_end & ADDR_MASK)
            win = await filt.check_window(e, "allow-inv-end")
            await self._expect_allow("CHK-WALK-ALLOW", e, X, win, staged)

            for tag, s in (("above", p.above_start), ("above-inv", ~p.above_start & ADDR_MASK)):
                assert granule(s) > granule(X)
                await filt.program_window(e, s, p.rng.randrange(s, ADDR_MASK + 1))
                win = await filt.check_window(e, tag)
                await self._expect_deny("CHK-WALK-ABOVE", e, X, win, staged)
                counts["ABOVE"] += 1

            await filt.program_window(e, p.below_start, p.below_end)
            win = await filt.check_window(e, "below")
            await self._expect_deny("CHK-WALK-BELOW", e, X, win, staged)

            await filt.program_window(e, *exact_window(X))
            win = await filt.check_window(e, "exact")
            await self._expect_allow("CHK-WALK-EXACT", e, X, win, staged)
            await self._expect_deny("CHK-WALK-EXACT", e, X_NEXT, win, next_val)
            # Control: the granule that holds X+8 admits it on the same entry.
            await filt.program_window(e, *exact_window(X_NEXT))
            win = await filt.check_window(e, "exact-next")
            await self._expect_allow("CHK-WALK-EXACT", e, X_NEXT, win, next_val)

            for k, field, bwin, bit_allow, i in BIT_LEGS:
                await filt.program_window(e, *bwin)
                bwin = await filt.check_window(e, f"bit{k}-{field}")
                chk = f"CHK-WALK-BIT k={k} {field}"
                if bit_allow:
                    await self._expect_allow(chk, e, PROBE_ADDRS[i], bwin, probe_vals[i])
                else:
                    await self._expect_deny(chk, e, PROBE_ADDRS[i], bwin, probe_vals[i])
                counts["BIT"] += 1
            # Control: each deny-leg probe word is reachable through this entry.
            for i in DENY_PROBES:
                await filt.program_window(e, *exact_window(PROBE_ADDRS[i]))
                cwin = await filt.check_window(e, f"probe{i}-exact")
                await self._expect_allow(
                    "CHK-WALK-BIT control", e, PROBE_ADDRS[i], cwin, probe_vals[i]
                )
                counts["BIT_CTL"] += 1

            await filt.restore(e)
            counts["ALLOW"] += 2
            counts["EXACT"] += 3
            counts["BELOW"] += 1
            self.logger.info(
                "entry %d: allow=0x%014x..0x%014x/~end above=0x%014x/~ below=..0x%014x",
                e,
                p.allow_start,
                p.allow_end,
                p.above_start,
                p.below_end,
            )

        # Write-back legs: drawn after every draw of the walk above.
        wb_entry = rng.randrange(INFILT_N_ENTRIES)
        xg = granule(X) * GRANULE_BYTES
        xng = granule(X_NEXT) * GRANULE_BYTES
        one_lo = rng.randrange(1, GRAN_MASK)
        one = (xg | one_lo, xg | rng.randrange(one_lo, GRAN_MASK))
        two = (xg | rng.randrange(1, GRANULE_BYTES), xng | rng.randrange(0, GRAN_MASK))
        legs = (("one-granule", *one), ("two-granule", *two))
        for leg, s, e_ in legs:
            await self._writeback_leg(filt, wb_entry, leg, s, e_, staged, graded=False)
        for leg, s, e_ in legs:
            await self._writeback_leg(filt, wb_entry, leg, s, e_, staged, graded=True)

        # START above END: START at the granule after X, END at the end of X's granule.
        await filt.program_window(wb_entry, xng, xg | GRAN_MASK)
        inv = await filt.read_window(wb_entry)
        await filt.set_enabled(wb_entry, True)
        resp, data = await self._ext_read(X)
        self.logger.info(
            "INFO-FILTER-INVERTED entry=%d start=0x%014x end=0x%014x addr=0x%08x resp=%d "
            "rdata=0x%08x",
            wb_entry,
            inv[0],
            inv[1],
            X,
            resp,
            data,
        )
        await filt.restore(wb_entry)

        # High-address and AxPROT legs: drawn after every draw above.
        await self._high_addr_leg(drv, filt, rng.randrange(INFILT_N_ENTRIES), staged)
        await self._prot_leg(rng)

        n = len(plans)
        self.logger.info(
            "CHK-WALK-READBACK PASS: %d filter readbacks over %d entries match the 56-bit model",
            filt.readbacks,
            n,
        )
        self.logger.info(
            "CHK-WALK-ALLOW PASS: %d windows holding X answered OKAY with 0x%08x",
            counts["ALLOW"],
            staged,
        )
        self.logger.info(
            "CHK-WALK-EXACT PASS: %d exact-granule reads (OKAY at X, DECERR at the next "
            "granule 0x%08x, OKAY with 0x%08x through its own granule)",
            counts["EXACT"],
            X_NEXT,
            next_val,
        )
        self.logger.info(
            "CHK-WALK-ABOVE PASS: %d windows starting above X answered DECERR", counts["ABOVE"]
        )
        self.logger.info(
            "CHK-WALK-BELOW PASS: %d windows ending below X answered DECERR", counts["BELOW"]
        )
        self.logger.info(
            "CHK-WALK-BIT PASS: %d single-bit windows (every bit above the granule, START "
            "and END, on every entry) decided the response; control: %d exact-granule reads "
            "of the deny-leg probes %s answered OKAY with their staged values",
            counts["BIT"],
            counts["BIT_CTL"],
            ",".join(f"0x{PROBE_ADDRS[i]:08x}" for i in DENY_PROBES),
        )
