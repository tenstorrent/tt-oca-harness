# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SECURE_TM clears at cold reset and samples the strap only at its sampling events.

Contract (``hw/sys/sep/doc/test_mode.adoc``, Entry and Exit;
``hw/sys/sep/doc/security_disable.adoc``, Reset Persistence;
``hw/sys/sep/doc/port_table.adoc``, ``secure_tm_req_i`` and ``secure_tm_o``):

* ``SECURE_TM`` clears when cold reset asserts.
* The strap ``secure_tm_req_i`` (bench pin ``test_en_strap_i``) is sampled at
  each fuse-sense completion and, with ``SEC_DIS`` asserted, once early after
  the cold-reset release. No other event samples it, and the sampled value is
  held until the next sampling event.

Legs, in this order: A (cold clear), B (the non-sampling events,
``dbg_rstb_i`` on VCS only, with ``secure_tm_o`` = 1 and the strap driven to 0
before the first event, so a resample at an event reads 0), C (a strap change 1 to 0 and 0 to 1 after a capture), D0
(early-capture control, no match), E (late ``SEC_DIS``: the token arrives after
sensing with no later cold reset), D (early capture with the match present,
strap 1, then strap 0), the later-sense wait (after the leg-D hold, the match still
present and the strap at 1: no fuse sense completes and ``secure_tm_o`` keeps its
value) and F (a token that does not match clears the match, a cold boot samples
strap 1, and a new match then arrives with ``secure_tm_o`` at 1 and the strap at
0). The ``SEC_DIS`` token is presented over the JTAG
AXI-Lite port ``j_axi`` with the token whose digest ``tb_top`` binds, with the
strap at 0: the ``TEST_EN`` strap drives ``secure_tm_req_i``
(``test_mode.adoc``, Entry and Exit) and test enable freezes the retained digest
latches (``token_processing.adoc``, Token Matching Mechanism), so a go with the
strap at 1 need not form a match. The strap rises after the match. A match
survives ``rst_ni`` (``security_disable.adoc``, Reset Persistence), so the
cold resets of leg D boot with the match present and no fuse sense runs.

``secure_tm_o``, ``sep_fuse_sense_done_o``, ``rst_ni`` and the strap are sampled
on every ``clk_i`` rising edge for the whole leaf.

Checkers:
  CHK-STM-CAPTURE  in leg D with the match present and the strap at 1,
                   ``secure_tm_o`` reads 1 within the sense time of the release
                   (the bench drives ``rst_ni`` as the wrapper cold reset), with
                   ``sep_fuse_sense_done_o`` low at that sample, and keeps 1 after
                   the strap flips to 0. CHK-STM-CAPTURE-EDGE grades the capture
                   edge itself.
                   Control: in leg D0 (no match) ``secure_tm_o`` reads 0 at the same
                   cycle and follows the strap only at sense completion.
  CHK-STM-CAPTURE-EDGE in the same boot ``secure_tm_o`` first reads 1 at the sample
                   after the second rising ``clk_i`` edge after the ``rst_ni`` release
                   (``hw/sys/sep/doc/test_mode.adoc:28``: the strap is sampled on the
                   second rising clock edge after wrapper cold-reset release).
  CHK-STM-RETAIN   in legs B, C and D ``secure_tm_o`` keeps its value on every
                   sample through every event and after every strap change. In
                   leg B the strap reads 0 and ``secure_tm_o`` holds 1 through
                   every event that runs, so a resample at an event changes it.
                   In the leg-D strap-0 boot ``secure_tm_o`` reads 0 on every
                   sample from the release to the strap flip (the clear and the
                   capture of strap 0 both give 0). In legs C and D the
                   recorded strap reads the flipped value on every sample of
                   the hold window.
                   Control: leg A shows ``secure_tm_o`` = 1. The leg-B
                   ``wdt_rst_ni`` pulse reads ``sep_cpu_reset_n_o`` low, the
                   override pulse reads ``dbg_sep_reset_n_o`` low and, on the
                   full-CPU build, the ``dbg_rstb_i`` pulse reads
                   ``mpc_run_sync_probe_o`` low inside the pulse window, so
                   each graded event reaches the DUT (``CTRL-STM-B-REACH``, also
                   for the ``sw_reset_n`` fall and rise of ``ip_rst_n[3]``). In
                   both leg-D
                   boots ``lcc_security_disable_probe_o`` reads 1 on every
                   sample from the release to the end of the hold, so the
                   match is shown present (a lost match runs a sense that
                   ends past the leg-D windows, which the sense-done level
                   alone does not show; ``CTRL-STM-D-MATCH``).
  CHK-STM-SENSE-CAPTURE
                   at the cold boots of leg A and leg D0 (no match, strap 1),
                   ``secure_tm_o`` reads 0 on every sample from the release to
                   the sample before the ``sep_fuse_sense_done_o`` rise, reads
                   the strap value sampled at the rise no later than
                   ``_STM_BOUND`` samples after it, and keeps that value on
                   every sample up to the next ``rst_ni`` fall, the next
                   sampling event (``test_mode.adoc:29-30``: fuse-sense
                   completion samples the strap, no other event of these
                   windows does; ``:26`` the cold-reset clear). The strap is
                   ``secure_tm_req_i`` (``test_mode.adoc:16-17``,
                   ``port_table.adoc:123``), driven by the bench pin
                   ``test_en_strap_i`` (``tb_top.sv``, ``.secure_tm_req_i (test_en_strap_i)``). The text gives no
                   capture edge, so the edge is not graded. The strap at the
                   rise must read 1, so the captured value differs from the
                   cleared value; the line prints the strap, the expected
                   value and the sample counts.
                   Control: at the strap-0 cold boots of legs C0 and E,
                   ``secure_tm_o`` reads 0 on every sample from the rise to
                   ``_STM_BOUND`` samples after it, so the captured value
                   follows the strap and is not a constant 1.
  CHK-STM-CLEAR    with ``rst_ni`` low and the strap at 1, ``secure_tm_o`` reads 0
                   on every ``clk_i`` edge from the first edge with ``rst_ni`` low
                   to the release. Control: it reads 1 before the reset.
  CHK-STM-LATE     in leg E, with no match at the boot, the ``SEC_DIS`` token
                   matches with the strap at 0, then the strap rises to 1 and
                   ``secure_tm_o`` stays 0 on every sample of the hold
                   (``test_mode.adoc``: asserting ``SEC_DIS`` later does not
                   itself sample the strap). The recorded strap reads 1 on every
                   sample of the hold. Control: leg D shows the early capture to 1.
                   Leg F grades the match instant (``held=1``): after a cold boot
                   with strap 1 and no match, ``secure_tm_o`` reads 1 and the strap
                   goes to 0. The ``SEC_DIS`` token then matches, and
                   ``secure_tm_o`` reads 1 on every sample from before the token
                   write to the end of the hold, with the strap at 0 on each. A
                   DUT that samples the strap at the match reads 0. Controls
                   (``CTRL-STM-F-TOKEN``): a wrong token first drops the match of
                   leg D, and ``security_disable`` goes from 0 to 1 inside the
                   graded samples.
  CHK-STM-SECDIS-FEAT
                   in leg D with the match present and ``secure_tm_o`` = 1,
                   ``FEAT_CTRL`` (``lcc_feat_ctrl_probe_o``) reads all ones on
                   every sample from the capture to the end of the hold
                   (``hw/sys/sep/doc/lifecycle_controller.adoc``, Overrides and
                   Final Gates: SEC_DIS forces all ones and ``SECURE_TM`` is not
                   a term; ``hw/sys/sep/doc/security_disable.adoc``). Control:
                   in leg D0 (no match, strap 1) the probe reads the PROD
                   profile word of the staged disable vectors, which is not all
                   ones.

  CHK-STM-LATER-SENSE
                   after the leg-D strap-0 hold, with the match present and the
                   strap at 1, the leaf waits ``_LATER_SENSE_MULT`` x ``T_sense``
                   more clocks with no further stimulus, and
                   ``sep_fuse_sense_done_o`` reads 0 on every sample of the wait
                   (``security_disable.adoc:51-55``: while a SEC_DIS match holds,
                   fuse sensing does not complete).
                   Control: ``lcc_security_disable_probe_o`` reads 1 on every
                   sample of the whole wait, so the match holds sensing off
                   (``CTRL-STM-LATER-SENSE``); a lost match fails the leaf.
  CHK-STM-LATER-HOLD
                   over the same wait, with the strap at 1 on every sample,
                   ``secure_tm_o`` reads the strap value of the strap-0 boot's
                   early capture (0) on every sample; X fails. The strap is
                   sampled only at the early capture and at a fuse-sense
                   completion rise, and otherwise the value is retained
                   (``test_mode.adoc:27-30``); CHK-STM-LATER-SENSE shows no
                   completion in the wait. A DUT that samples the strap in the
                   wait reads 1 and fails.

``INFO-STM-CLEAR-NOCLK`` logs ``secure_tm_o`` after leg A when ``rst_ni`` falls with
``clk_i`` stopped (strap 1): the specification does not state whether the clear takes
effect with the clock stopped. A reset release and a sense with the strap at 1
follow before leg B. The leg-E token match is a control (``CTRL-STM-E-TOKEN``, code and
``security_disable``). The leg-A and leg-D0 sense captures are also the controls
of CHK-STM-CLEAR, CHK-STM-RETAIN and CHK-STM-CAPTURE (``CTRL-STM-LEGA``,
``CTRL-STM-D0``).

Environment choices (not from the specification): the hold H, the reset width,
the event pulse widths and the wait bounds below. The image is a PROD image
with the disable vectors of the real-sense eFuse tests; in PROD the JTAG port
reaches the token block.

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense,
``+sep_edn_jtag_reset_waive`` for the ``sep_reset_n`` override pulse of leg B.
Verilator and VCS; the ``dbg_rstb_i`` event of leg B runs on VCS only. On the
CPU stub build no approved probe shows its reach, so it runs ungraded
(``INFO-STM-DBG-REACH``). The full-CPU entry (``--target default``,
``+sep_require_full_cpu``) grades it: with ``mpc_reset_run_req`` at 1 the
``mpc_run_sync_probe_o`` tap reads 0 inside the pulse. RAND-REP:
the seed draws ``c`` (8 to 200) and the order of the leg B events.
"""

from __future__ import annotations

from typing import Any

import cocotb
import pyuvm
from cocotb.triggers import ReadOnly, RisingEdge, Timer
from env.sep_efuse_plan import feat_ctrl_profile
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_lcc_golden import LC_PROD
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_MMR, sym
from seq_lib.sep_efuse_rma_token_seq import TOKEN_ERROR, TOKEN_MATCH, TOKEN_MISMATCH
from seq_lib.sep_sw_reset_seq import SW_RESET_N_RESET_DEFAULT, SepSwReset

TEST = "sep_secure_tm_strap_sampling_test"

_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0F
_SYS_DIS = 0x00FF_00FF_00FF_00FF
# The token whose SHA-256 digest tb_top binds as SEP_SEC_DISABLE_TOKEN (32 zero bytes).
_SEC_DIS_TOKEN = 0
_WRONG_TOKEN = 1
_SEC_DIS_TOKEN_I = tuple(
    sym(f"SEP_EFUSE_WRAP_EFUSE_MMR_SEC_DISABLE_TOKEN_I_{i}__REG_ADDR") for i in range(8)
)
_TOKEN_EOP = sym("SEP_EFUSE_WRAP_EFUSE_MMR_TOKEN_EOP_REG_ADDR")
_EOP_SEC_DIS = EFUSE_MMR.field_mask("TOKEN_EOP", "secure_disable_token_go")
_SEC_DIS_MATCH = sym("SEP_EFUSE_WRAP_EFUSE_MMR_SEC_DISABLE_TOKEN_MATCH_REG_ADDR")
_MATCH_MASK = EFUSE_MMR.field_mask("TOKEN_MATCH", "token_match_status")
_MATCH_LSB = EFUSE_MMR.field_lsb("TOKEN_MATCH", "token_match_status")

_HOLD = 256
_RST_LOW = 20
# The rising clk_i edge after the cold-reset release on which the early capture samples
# the strap (hw/sys/sep/doc/test_mode.adoc:28).
_CAPTURE_EDGE = 2
# clk_i periods the clock stays stopped around the rst_ni fall of the no-clock clear.
_NOCLK_PERIODS = 8
_PULSE = 16
_OVRD_CYCLES = 32
_SENSE_BOUND = 20_000
_STM_BOUND = 16
_TAP_BOUND = 256
_SYNC_BOUND = 16
_HMAC_BOUND = 4_096
_TOKEN_POLLS = 200
# Clocks of the later-sense watch of leg D, as a multiple of T_sense.
_LATER_SENSE_MULT = 4

_EVENTS = ("wdt_rst_ni", "dbg_rstb_i", "sw_reset_n", "sep_reset_n_ovrd")
_FEAT_MASK = (1 << 64) - 1
# Strap sampled at the fuse-sense completion rise and retained until the next sampling
# event; the capture edge is not stated, so the capture is graded within _STM_BOUND.
_SENSE_CAPTURE_CONTRACT = (
    "test_mode.adoc:16-17,26,29-30(Entry_and_Exit) port_table.adoc:123(secure_tm_req_i)"
)


def _bit(sig) -> int | None:
    v = sig.value
    if not v.is_resolvable:
        return None
    return int(v) & 1


def _word(sig) -> int | None:
    v = sig.value
    if not v.is_resolvable:
        return None
    return int(v)


@pyuvm.test()
class sep_secure_tm_strap_sampling_test(sep_base_test):
    """secure_tm_o clears at cold reset and samples the strap only at a sampling event."""

    required_evidence = (
        "CHK-STM-CAPTURE",
        "CHK-STM-CAPTURE-EDGE",
        "CHK-STM-RETAIN",
        "CHK-STM-CLEAR",
        "CHK-STM-LATE",
        "CHK-STM-SECDIS-FEAT",
        "CHK-STM-SENSE-CAPTURE",
        "CHK-STM-LATER-SENSE",
        "CHK-STM-LATER-HOLD",
    )

    # -- sampler -------------------------------------------------------------

    async def _sampler(self) -> None:
        dut: Any = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            self.rec.append(
                {
                    "rst": _bit(dut.rst_ni),
                    "strap": _bit(dut.test_en_strap_i),
                    "stm": _bit(dut.secure_tm_o),
                    "done": _bit(dut.sep_fuse_sense_done_o),
                    "sep": _bit(dut.dbg_sep_reset_n_o),
                    "cpu": _bit(dut.sep_cpu_reset_n_o),
                    "mpc": _bit(dut.mpc_run_sync_probe_o),
                    "secdis": _bit(dut.lcc_security_disable_probe_o),
                    "feat": _word(dut.lcc_feat_ctrl_probe_o),
                }
            )

    def _now(self) -> int:
        """Sample index of the current clk_i edge (call right after a RisingEdge)."""
        return len(self.rec)

    async def _edge(self) -> int:
        await RisingEdge(cocotb.top.clk_i)
        return self._now()

    async def _until(self, idx: int) -> None:
        while self._now() < idx:
            await RisingEdge(cocotb.top.clk_i)

    async def _wait_sample(self, key: str, want: int, bound: int, label: str) -> int:
        """Wait until a sample shows ``key`` == ``want``; return its index."""
        start = self._now()
        while True:
            await RisingEdge(cocotb.top.clk_i)
            last = len(self.rec) - 1
            if last >= start and self.rec[last][key] == want:
                return last
            if self._now() - start > bound:
                raise AssertionError(f"{label}: {key} did not read {want} within {bound} cycles")

    def _window(self, a: int, b: int, key: str = "stm") -> list:
        return [self.rec[i][key] for i in range(a, b + 1)]

    def _strap_flipped(self, f0: int, f1: int, want: int, leg: str) -> int:
        """Every strap sample from the flip ``f0`` to ``f1`` - 1 reads ``want``; their count."""
        straps = self._window(f0, f1 - 1, "strap")
        assert all(v == want for v in straps), (
            f"CHK-STM-RETAIN FAIL: leg={leg}: test_en_strap_i did not read {want} at samples "
            f"{[f0 + i for i, v in enumerate(straps) if v != want][:8]}"
        )
        return len(straps)

    # -- stimulus --------------------------------------------------------------

    async def _cold_reset(self, strap: int | None = None) -> tuple[int, int]:
        """Pulse rst_ni for _RST_LOW cycles. Returns (assert index, release index)."""
        dut = cocotb.top
        await self._edge()
        if strap is not None:
            dut.test_en_strap_i.value = strap
            await self._edge()
        dut.rst_ni.value = 0
        a = self._now()
        await self._until(a + _RST_LOW)
        dut.rst_ni.value = 1
        return a, self._now()

    async def _cold_boot(self, strap: int, label: str) -> tuple[int, int]:
        """Cold boot with a real sense. Returns (release index, sense index)."""
        _a, rel = await self._cold_reset(strap)
        sense = await self._wait_sample("done", 1, _SENSE_BOUND, f"{label} sense")
        await self._wait_sample("sep", 1, _TAP_BOUND, f"{label} sep_reset_n")
        await self._edge()
        self._check_efuse_shadow_after_sense()
        self.logger.info(
            "INFO-BOOT %s strap=%d release=%d sense_done=%d (T=%d)",
            label,
            strap,
            rel,
            sense,
            sense - rel,
        )
        return rel, sense

    def _sense_capture(self, leg: str, rel: int, sense: int, seen: int) -> str:
        """CHK-STM-SENSE-CAPTURE on one boot; returns the PASS line text.

        ``rel`` is the release sample, ``sense`` the sense-done rise sample and ``seen``
        the sample at which the leg saw ``secure_tm_o`` at the strap value. The
        capture is the first sample from the sense rise with ``secure_tm_o`` at the
        strap value. The next sampling event is the
        next ``rst_ni`` fall, which must be in the record.
        """
        strap = self.rec[sense]["strap"]
        cap = next((i for i in range(sense, len(self.rec)) if self.rec[i]["stm"] == strap), seen)
        nxt = next((i for i in range(cap, len(self.rec)) if self.rec[i]["rst"] == 0), None)
        pre = self._window(rel, sense - 1)
        held = self._window(cap, nxt - 1) if nxt is not None else []
        line = (
            f"leg={leg} strap_at_rise={strap} exp_secure_tm_o={strap} release={rel} "
            f"sense_rise={sense} capture=sense+{cap - sense} seen=sense+{seen - sense} "
            f"bound={_STM_BOUND} "
            f"zero_before_rise={sum(1 for v in pre if v == 0)}/{len(pre)} "
            f"held={sum(1 for v in held if v == strap)}/{len(held)} next_rst_fall={nxt} "
            f"strap_pin=secure_tm_req_i(tb_top.sv .secure_tm_req_i(test_en_strap_i)) {_SENSE_CAPTURE_CONTRACT}"
        )
        assert (
            strap == 1
            and cap - sense <= _STM_BOUND
            and nxt is not None
            and pre
            and all(v == 0 for v in pre)
            and held
            and all(v == strap for v in held)
        ), f"CHK-STM-SENSE-CAPTURE FAIL: {line}"
        return line

    def _sense_zero(self, leg: str, sense: int) -> str:
        """CHK-STM-SENSE-CAPTURE at a strap-0 sense: ``secure_tm_o`` reads 0 from the rise
        to ``_STM_BOUND`` samples after it."""
        strap = self.rec[sense]["strap"]
        vals = self._window(sense, sense + _STM_BOUND)
        line = (
            f"leg={leg} strap_at_rise={strap} exp_secure_tm_o=0 sense_rise={sense} "
            f"zero_after_rise={sum(1 for v in vals if v == 0)}/{len(vals)}"
        )
        assert strap == 0 and vals and all(v == 0 for v in vals), (
            f"CHK-STM-SENSE-CAPTURE FAIL: {line}"
        )
        return line

    async def _stm_after_sense(self, sense: int, want: int, label: str) -> int:
        idx = await self._wait_sample("stm", want, _STM_BOUND, f"{label} secure_tm_o")
        assert idx >= sense, f"{label}: secure_tm_o={want} before the sense rise"
        return idx

    async def _clear_no_clock(self) -> None:
        """``rst_ni`` falls while ``clk_i`` is stopped, strap 1; logged only.

        ``INFO-STM-CLEAR-NOCLK``: ``secure_tm_o`` before the fall and while ``rst_ni``
        is low with no ``clk_i`` edge. The specification does not state the clear
        timing with the clock stopped. The clock then restarts, the reset is released
        with the strap at 1, and the sense brings ``secure_tm_o`` back to 1.
        """
        dut = cocotb.top
        close_graded_window(self.logger)
        period_ns = self.cfg.sys_clk_period_ns
        gap_ps = _NOCLK_PERIODS * self._whole_ps(period_ns, "clk_i period")
        await self._edge()
        before = _bit(dut.secure_tm_o)
        self.restart_clock("clk_i", period_ns, phase_ps=gap_ps)
        await Timer(gap_ps // 4, units="ps")
        n0 = len(self.rec)
        dut.rst_ni.value = 0
        await Timer(gap_ps // 4, units="ps")
        await ReadOnly()
        stm = _bit(dut.secure_tm_o)
        strap = _bit(dut.test_en_strap_i)
        edges = len(self.rec) - n0
        assert edges == 0, (
            f"no-clock clear: {edges} clk_i edges between the rst_ni fall and the read"
        )
        self.logger.info(
            "INFO-STM-CLEAR-NOCLK secure_tm_o=%s strap=%s before=%s rst_ni=%s clk_i_edges=%d "
            "clk_stopped_ps=%d",
            stm,
            strap,
            before,
            _bit(dut.rst_ni),
            edges,
            gap_ps,
        )
        a = await self._edge()
        await self._until(a + _RST_LOW)
        dut.rst_ni.value = 1
        sense = await self._wait_sample("done", 1, _SENSE_BOUND, "no-clock clear resense")
        await self._stm_after_sense(sense, 1, "no-clock clear resense")
        await self._wait_sample("sep", 1, _TAP_BOUND, "no-clock clear sep_reset_n")
        self._check_efuse_shadow_after_sense()
        open_graded_window(TEST, self.logger)

    async def _hold(self, cycles: int = _HOLD) -> int:
        await self._until(self._now() + cycles)
        return self._now()

    async def _ev_wdt(self) -> None:
        dut = cocotb.top
        await self._edge()
        dut.wdt_rst_ni_i.value = 0
        w0 = self._now()
        await self._until(w0 + _PULSE)
        dut.wdt_rst_ni_i.value = 1
        w1 = self._now()
        await self._wait_sample("cpu", 1, _TAP_BOUND, "sep_cpu_reset_n after the wdt pulse")
        # The event is a CPU reset only if the pulse reached sep_cpu_reset_n.
        low = sum(1 for i in range(w0, w1) if self.rec[i]["cpu"] == 0)
        assert low > 0, (
            f"CHK-STM-RETAIN FAIL: leg=B event=wdt_rst_ni: sep_cpu_reset_n_o never read 0 "
            f"in the pulse window (samples {w0}..{w1 - 1}), so the event did not happen"
        )
        self.logger.info(
            "CTRL-STM-B-REACH seen: event=wdt_rst_ni net=sep_cpu_reset_n low=%d samples=%d..%d",
            low,
            w0,
            w1 - 1,
        )

    async def _ev_dbg(self) -> None:
        dut = cocotb.top
        if not self.full_cpu:
            await self._edge()
            dut.dbg_rstb_i.value = 0
            await self._until(self._now() + _PULSE)
            dut.dbg_rstb_i.value = 1
            self.logger.info(
                "INFO-STM-DBG-REACH: dbg_rstb_i low for %d cycles; reach not shown (the CPU "
                "stub build has no debug module or run-request synchronizer for a probe to read)",
                _PULSE,
            )
            return
        # Full-CPU build: dbg_rstb_i resets the run-request synchronizer. With
        # mpc_reset_run_req at 1 its output reads 1, so a 0 inside the pulse
        # shows that the pulse reached the debug reset domain. The core samples
        # mpc_reset_run_req only right after its own reset, which this event
        # does not assert; the request returns to 0 before the next event.
        await self._edge()
        dut.mpc_reset_run_req.value = 1
        r0 = await self._wait_sample("mpc", 1, _SYNC_BOUND, "control: mpc_run_sync rise")
        await self._edge()
        dut.dbg_rstb_i.value = 0
        d0 = self._now()
        await self._until(d0 + _PULSE)
        dut.dbg_rstb_i.value = 1
        d1 = self._now()
        f1 = await self._wait_sample(
            "mpc", 1, _SYNC_BOUND, "mpc_run_sync after the dbg_rstb_i pulse"
        )
        dut.mpc_reset_run_req.value = 0
        await self._wait_sample("mpc", 0, _SYNC_BOUND, "mpc_run_sync after the request drop")
        low = sum(1 for i in range(d0, d1) if self.rec[i]["mpc"] == 0)
        assert low > 0, (
            f"CHK-STM-RETAIN FAIL: leg=B event=dbg_rstb_i: mpc_run_sync_probe_o never read 0 "
            f"in the pulse window (samples {d0}..{d1 - 1}), so the event did not happen"
        )
        self.logger.info(
            "CTRL-STM-B-REACH seen: event=dbg_rstb_i net=mpc_run_sync low=%d samples=%d..%d "
            "control_high_at=%d high_again_at=%d",
            low,
            d0,
            d1 - 1,
            r0,
            f1,
        )

    async def _ev_swrst(self) -> None:
        dut = cocotb.top
        self.swrst.value = SW_RESET_N_RESET_DEFAULT
        await self.swrst.park("hmac")
        for _ in range(_HMAC_BOUND):
            await RisingEdge(dut.clk_i)
            if self.rd(dut.hmac_gated_rst_n_probe_o) == 0:
                break
        else:
            raise AssertionError(f"ip_rst_n[3] did not fall within {_HMAC_BOUND} cycles")
        s0 = self._now()
        await self.swrst.release("hmac")
        for _ in range(_HMAC_BOUND):
            await RisingEdge(dut.clk_i)
            if self.rd(dut.hmac_gated_rst_n_probe_o) == 1:
                break
        else:
            raise AssertionError(f"ip_rst_n[3] did not rise within {_HMAC_BOUND} cycles")
        self.logger.info(
            "CTRL-STM-B-REACH seen: event=sw_reset_n net=ip_rst_n[3] fell_at=%d rose_at=%d",
            s0,
            self._now(),
        )

    async def _ev_ovrd(self) -> None:
        dut = cocotb.top
        await self._edge()
        dut.jtag_sep_reset_n_val_i.value = 0
        dut.jtag_sep_reset_n_ovrd_i.value = 1
        o0 = self._now()
        await self._until(o0 + _OVRD_CYCLES)
        dut.jtag_sep_reset_n_ovrd_i.value = 0
        o1 = self._now()
        await self._wait_sample("sep", 1, _TAP_BOUND, "sep_reset_n after the override")
        # The event is a sep_reset_n pulse only if the override reached it.
        low = sum(1 for i in range(o0, o1) if self.rec[i]["sep"] == 0)
        assert low > 0, (
            f"CHK-STM-RETAIN FAIL: leg=B event=sep_reset_n_ovrd: dbg_sep_reset_n_o never read 0 "
            f"in the override window (samples {o0}..{o1 - 1}), so the event did not happen"
        )
        self.logger.info(
            "CTRL-STM-B-REACH seen: event=sep_reset_n_ovrd net=sep_reset_n low=%d samples=%d..%d",
            low,
            o0,
            o1 - 1,
        )

    def _require_match(self, a: int, b: int, chk: str, label: str) -> None:
        """The SEC_DIS match is present on every sample a..b of a leg-D boot.

        ``lcc_security_disable_probe_o`` is the security-disable state the
        life-cycle controller receives. A boot whose match was lost runs a
        fuse sense that ends after ``T_sense``, past the leg-D windows, so the
        sense-done level alone cannot show the match; this read does.
        """
        vals = self._window(a, b, "secdis")
        assert all(v == 1 for v in vals), (
            f"{chk} FAIL: {label}: security_disable read 0 at samples "
            f"{[a + i for i, v in enumerate(vals) if v != 1][:8]} (match_present=0 at this boot)"
        )
        self.logger.info("CTRL-STM-D-MATCH seen: %s match_present=1 samples=%d..%d", label, a, b)

    async def _present_sec_dis(self, token: int = _SEC_DIS_TOKEN) -> int:
        """Present the SEC_DIS token over j_axi; return the settled match code."""
        for i, addr in enumerate(_SEC_DIS_TOKEN_I):
            resp, _ = await self.jtag_axil_op(
                write=True, addr=addr, wdata=(token >> (32 * i)) & 0xFFFF_FFFF
            )
            assert resp == 0, f"SEC_DIS token word {i} write over j_axi resp={resp}"
        resp, _ = await self.jtag_axil_op(write=True, addr=_TOKEN_EOP, wdata=_EOP_SEC_DIS)
        assert resp == 0, f"TOKEN_EOP write over j_axi resp={resp}"
        code = None
        for _ in range(_TOKEN_POLLS):
            resp, raw = await self.jtag_axil_op(write=False, addr=_SEC_DIS_MATCH)
            assert resp == 0, f"SEC_DISABLE_TOKEN_MATCH read over j_axi resp={resp}"
            code = (raw & _MATCH_MASK) >> _MATCH_LSB
            if code in (TOKEN_MATCH, TOKEN_MISMATCH, TOKEN_ERROR):
                return code
        raise AssertionError(f"SEC_DIS match status did not settle (last code={code})")

    async def _later_sense(self, t_sense: int, held: int) -> None:
        """CHK-STM-LATER-SENSE and CHK-STM-LATER-HOLD after the leg-D hold.

        With the match present, ``sep_fuse_sense_done_o`` reads 0 on every sample of
        ``_LATER_SENSE_MULT`` x ``T_sense`` clocks (``security_disable.adoc:51-55``).
        The control is that ``security_disable`` reads 1 on every sample of the
        whole bound; otherwise no sense is held off and the check is vacuous.
        With no sampling event in the wait, ``secure_tm_o`` reads ``held``, the
        strap value at the early capture, on every sample while the strap reads 1
        (``test_mode.adoc:27-30``).
        """
        h0 = self._now()
        bound = _LATER_SENSE_MULT * t_sense
        await self._until(h0 + bound)
        end = len(self.rec) - 1
        secdis = self._window(h0, end, "secdis")
        done = self._window(h0, end, "done")
        ones = sum(1 for v in secdis if v == 1)
        rise = next((h0 + i for i, v in enumerate(done) if v != 0), None)
        line = (
            f"leg=D strap={self.rec[end]['strap']} "
            f"sense_rise={'none' if rise is None else f'start+{rise - h0}'} "
            f"samples={len(done)} bound={bound} T_sense={t_sense} secdis_ones={ones}/{len(secdis)}"
        )
        assert len(secdis) >= bound and ones == len(secdis), (
            f"CTRL-STM-LATER-SENSE FAIL: {line}: the match is not present on every sample "
            "of the bound, so no fuse sense is held off"
        )
        self.logger.info("CTRL-STM-LATER-SENSE seen: match_present=1 %s", line)
        assert rise is None, (
            f"CHK-STM-LATER-SENSE FAIL: {line}: sep_fuse_sense_done_o read "
            f"{self.rec[rise]['done']} with the SEC_DIS match present"
        )
        self.logger.info(
            "CHK-STM-LATER-SENSE PASS: %s sense_done=0 on every sample "
            "security_disable.adoc:51-55(Fuse_Sensing_and_the_Shadow_Map)",
            line,
        )
        straps = self._window(h0, end, "strap")
        stms = self._window(h0, end)
        hold = f"leg=D strap=1 exp_secure_tm_o={held} samples={len(stms)} bound={bound}"
        assert held in (0, 1) and all(v == 1 for v in straps), (
            f"CHK-STM-LATER-HOLD FAIL: {hold}: test_en_strap_i did not read 1 at samples "
            f"{[h0 + i for i, v in enumerate(straps) if v != 1][:8]}"
        )
        assert all(v == held for v in stms), (
            f"CHK-STM-LATER-HOLD FAIL: {hold}: secure_tm_o left {held} at samples "
            f"{[(h0 + i, 'X' if v is None else v) for i, v in enumerate(stms) if v != held][:8]}"
        )
        self.logger.info(
            "CHK-STM-LATER-HOLD PASS: %s secure_tm_o=%s on every sample "
            "test_mode.adoc:27-30(Entry_and_Exit) security_disable.adoc:51-55",
            hold,
            held,
        )

    async def _late_match_held_one(self) -> str:
        """Leg F: a SEC_DIS match with ``secure_tm_o`` at 1 and the strap at 0.

        Returns the CHK-STM-LATE PASS text. ``test_mode.adoc:33-34``: asserting
        ``SEC_DIS`` later does not itself sample the strap, so the value sampled at
        sense completion stays (``:29-30``).
        """
        dut = cocotb.top
        code = await self._present_sec_dis(_WRONG_TOKEN)
        dropped = self.rd(dut.lcc_security_disable_probe_o)
        assert code == TOKEN_MISMATCH and dropped == 0, (
            f"CTRL-STM-F-TOKEN FAIL: wrong token code=0x{code:02x} security_disable={dropped}, "
            f"want MISMATCH 0x{TOKEN_MISMATCH:02x} and 0"
        )
        _rel, sense = await self._cold_boot(1, "leg F")
        await self._stm_after_sense(sense, 1, "CTRL-STM-F-TOKEN FAIL: leg F")
        await self._until(sense + _STM_BOUND)
        dut.test_en_strap_i.value = 0
        await self._edge()
        t0 = self._now()
        code = await self._present_sec_dis()
        await self._hold()
        end = len(self.rec) - 1
        secdis = self._window(t0, end, "secdis")
        match = next((t0 + i for i, v in enumerate(secdis) if v == 1), None)
        assert (
            code == TOKEN_MATCH
            and secdis[0] == 0
            and match is not None
            and end - match >= _HOLD
            and all(v == 1 for v in secdis[match - t0 :])
        ), (
            f"CTRL-STM-F-TOKEN FAIL: right token code=0x{code:02x} want 0x{TOKEN_MATCH:02x}, "
            f"security_disable first={secdis[0]} rise={match} last={secdis[-1]} end={end}"
        )
        self.logger.info(
            "CTRL-STM-F-TOKEN seen: wrong_code=0x%02x code=0x%02x go_start=%d secdis_rise=%d "
            "hold_end=%d",
            TOKEN_MISMATCH,
            code,
            t0,
            match,
            end,
        )
        straps = self._window(t0, end, "strap")
        stms = self._window(t0, end)
        line = (
            f"leg=F held=1 strap_at_match={self.rec[match]['strap']} "
            f"secure_tm_o_ones={sum(1 for v in stms if v == 1)}/{len(stms)} "
            f"strap_zeros={sum(1 for v in straps if v == 0)}/{len(straps)} "
            f"after_match={end - match} test_mode.adoc:33-34(Entry_and_Exit)"
        )
        assert all(v == 0 for v in straps), (
            f"CHK-STM-LATE FAIL: {line}: test_en_strap_i did not read 0 at samples "
            f"{[t0 + i for i, v in enumerate(straps) if v != 0][:8]}"
        )
        assert all(v == 1 for v in stms), (
            f"CHK-STM-LATE FAIL: {line}: secure_tm_o left 1 at samples "
            f"{[(t0 + i, 'X' if v is None else v) for i, v in enumerate(stms) if v != 1][:8]} "
            f"(match at {match})"
        )
        return line

    # -- scenario --------------------------------------------------------------

    async def run_scenario(self) -> None:
        dut = cocotb.top
        seed = self.random_seed()
        self.logger.info("INFO-SEED seed=%d", seed)
        rng = SepSeededRng(seed)
        c = rng.randrange(8, 201)
        self.logger.info("INFO-DRAW c=%d", c)
        order = list(_EVENTS)
        rng.shuffle(order)
        self.logger.info("INFO-DRAW event_order=%s", ",".join(order))
        vcs = "vcs" in str(getattr(cocotb, "SIM_NAME", "") or "").lower()
        self.full_cpu = self.full_cpu_build()
        # The full-CPU testlist entry passes +sep_require_full_cpu: there the
        # dbg_rstb_i event is graded, so a stub build fails the leaf.
        if "sep_require_full_cpu" in cocotb.plusargs and not self.full_cpu:
            raise AssertionError(
                "CTRL-FULL-CPU FAIL: +sep_require_full_cpu and the build has the CPU stub"
            )
        events = [e for e in order if vcs or e != "dbg_rstb_i"]
        graded = [e for e in events if self.full_cpu or e != "dbg_rstb_i"]
        if "sep_require_full_cpu" in cocotb.plusargs and "dbg_rstb_i" not in graded:
            raise AssertionError(
                "CTRL-FULL-CPU FAIL: +sep_require_full_cpu and dbg_rstb_i is not graded "
                f"(sim={getattr(cocotb, 'SIM_NAME', '')})"
            )
        ungraded = "" if graded == events else " ungraded=dbg_rstb_i(stub: no load)"
        self.logger.info(
            "INFO-CFG H=%d rst_low=%d pulse=%d ovrd=%d full_cpu=%d events_run=%s%s%s",
            _HOLD,
            _RST_LOW,
            _PULSE,
            _OVRD_CYCLES,
            int(self.full_cpu),
            ",".join(events),
            "" if vcs else " (dbg_rstb_i runs on VCS only)",
            ungraded,
        )
        close_graded_window()
        image = self.select_efuse_image(
            lc_raw=LC_PROD, fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS}
        )
        self.write_efuse_image(image)
        feat_d0 = feat_ctrl_profile(LC_PROD, _SIP_DIS, _SYS_DIS)
        feat_sd = feat_ctrl_profile(LC_PROD, _SIP_DIS, _SYS_DIS, sec_dis=1)
        assert feat_sd.value == _FEAT_MASK and feat_d0.value != _FEAT_MASK, (
            f"test bug: SEC_DIS word 0x{feat_sd.value:016x} control word 0x{feat_d0.value:016x}"
        )
        self.logger.info(
            "INFO-GOLDEN feat no_match %s value=0x%016x; sec_dis %s value=0x%016x",
            feat_d0.log(),
            feat_d0.value,
            feat_sd.log(),
            feat_sd.value,
        )
        self.swrst = SepSwReset(self)
        self.rec: list[dict] = []
        retain: list[str] = []

        # Bring-up with the strap at 1: the first cold boot of leg A.
        self.drive_idle_defaults(dut, cpu_run=False)
        dut.test_en_strap_i.value = 1
        await self.assert_cold_reset(dut)
        self.start_clocks(dut)
        cocotb.start_soon(self._sampler())
        await self._until(_RST_LOW)
        dut.rst_ni.value = 1
        a_rel = self._now()
        self.cfg.reset_done.set()
        sense = await self._wait_sample("done", 1, _SENSE_BOUND, "leg A sense")
        a_sense = sense
        await self._wait_sample("sep", 1, _TAP_BOUND, "leg A sep_reset_n")
        await self._edge()
        self._check_efuse_shadow_after_sense()

        # Leg A: control of CHK-STM-CLEAR and CHK-STM-RETAIN.
        try:
            a_one = await self._stm_after_sense(sense, 1, "leg A")
        except AssertionError as exc:
            raise AssertionError(
                f"CHK-STM-SENSE-CAPTURE FAIL: leg=A (also the CHK-STM-CLEAR control): {exc}"
            ) from None
        self.logger.info(
            "CTRL-STM-LEGA seen: strap=1 secure_tm_o=1 at sample %d (sense %d)", a_one, sense
        )

        open_graded_window(TEST, self.logger)
        a, rel = await self._cold_reset()
        await self._edge()
        low = self._window(a, rel - 1)
        strap_low = self._window(a, rel - 1, "strap")
        assert strap_low and all(s == 1 for s in strap_low), (
            f"CHK-STM-CLEAR FAIL: test_en_strap_i not 1 during the reset at samples "
            f"{[a + i for i, v in enumerate(strap_low) if v != 1][:8]}"
        )
        # Sample a is the edge on which rst_ni falls: no clk_i edge has seen it low yet.
        late = [a + 1 + i for i, v in enumerate(low[1:]) if v != 0]
        assert len(low) >= 2 and not late, (
            f"CHK-STM-CLEAR FAIL: strap=1 rst_ni low, secure_tm_o not 0 at samples {late[:4]} "
            f"(first clk_i edge with rst_ni low: {a + 1}, release: {rel})"
        )
        self.logger.info(
            "CHK-STM-CLEAR PASS: rst_ni low -> secure_tm_o=0 from the first clk_i edge with "
            "rst_ni low to the release, strap_high_samples=%d/%d edges_low=%d "
            "ones_while_low=%d control_legA=1",
            sum(1 for v in strap_low if v == 1),
            len(strap_low),
            len(low) - 1,
            sum(1 for v in low if v == 1),
        )
        sense = await self._wait_sample("done", 1, _SENSE_BOUND, "leg A resense")
        await self._stm_after_sense(sense, 1, "leg A resense")
        await self._wait_sample("sep", 1, _TAP_BOUND, "leg A sep_reset_n")
        self._check_efuse_shadow_after_sense()
        await self._clear_no_clock()

        # Leg B: non-sampling events with secure_tm_o = 1 and the strap at 0, so a
        # resample of the strap at any event reads 0.
        fl = await self._edge()
        dut.test_en_strap_i.value = 0
        await self._edge()
        b0 = await self._edge()
        run = {
            "wdt_rst_ni": self._ev_wdt,
            "dbg_rstb_i": self._ev_dbg,
            "sw_reset_n": self._ev_swrst,
            "sep_reset_n_ovrd": self._ev_ovrd,
        }
        for ev in events:
            if ev not in graded:
                # Stub build: dbg_rstb_i has no load, so the event is run with
                # the graded window closed and logged only.
                close_graded_window(self.logger)
                e0 = await self._edge()
                await run[ev]()
                e1 = await self._hold()
                vals = self._window(e0, e1 - 1)
                self.logger.info(
                    "INFO-STM-UNGRADED: event=%s samples=%d..%d secure_tm_o_ones=%d/%d",
                    ev,
                    e0,
                    e1 - 1,
                    sum(1 for v in vals if v == 1),
                    len(vals),
                )
                open_graded_window(TEST, self.logger)
                continue
            e0 = await self._edge()
            await run[ev]()
            e1 = await self._hold()
            vals = self._window(e0, e1 - 1)
            assert all(v == 1 for v in vals), (
                f"CHK-STM-RETAIN FAIL: leg=B event={ev} strap=0 secure_tm_o left 1 at samples "
                f"{[e0 + i for i, v in enumerate(vals) if v != 1][:8]}"
            )
            self.logger.info(
                "INFO-LEG-B event=%s strap=0 samples=%d..%d secure_tm_o=1", ev, e0, e1 - 1
            )
        b1 = self._now() - 1
        n_strap = self._strap_flipped(b0, b1 + 1, 0, "B")
        whole = self._window(fl, b1)
        assert all(v == 1 for v in whole), (
            f"CHK-STM-RETAIN FAIL: leg=B strap=0 secure_tm_o left 1 at samples "
            f"{[fl + i for i, v in enumerate(whole) if v != 1][:8]}"
        )
        retain.append(
            f"leg=B events={','.join(graded)}{ungraded} value=1 cycles={b1 - fl + 1} "
            f"strap_samples={n_strap}"
        )
        close_graded_window(self.logger)

        # Leg C, strap 1 -> 0.
        _rel, sense = await self._cold_boot(1, "leg C1")
        await self._stm_after_sense(sense, 1, "leg C1")
        open_graded_window(TEST, self.logger)
        await self._until(sense + c)
        dut.test_en_strap_i.value = 0
        f0 = self._now()
        off = f0 - sense
        f1 = await self._hold()
        n_strap = self._strap_flipped(f0, f1, 0, "C strap 1->0")
        vals = self._window(f0, f1 - 1)
        assert all(v == 1 for v in vals), (
            f"CHK-STM-RETAIN FAIL: leg=C strap 1->0 at sample {f0} (sense+{off}): secure_tm_o "
            f"left 1 at samples {[f0 + i for i, v in enumerate(vals) if v != 1][:8]}"
        )
        retain.append(
            f"leg=C events=strap_1to0@sense+{off} value=1 cycles={f1 - f0} strap_samples={n_strap}"
        )
        close_graded_window(self.logger)

        # Leg C, strap 0 -> 1.
        _rel, sense = await self._cold_boot(0, "leg C0")
        c0_sense = sense
        await self._until(sense + _STM_BOUND)
        open_graded_window(TEST, self.logger)
        await self._until(sense + c)
        dut.test_en_strap_i.value = 1
        f0 = self._now()
        off = f0 - sense
        f1 = await self._hold()
        n_strap = self._strap_flipped(f0, f1, 1, "C strap 0->1")
        vals = self._window(f0, f1 - 1)
        assert all(v == 0 for v in vals), (
            f"CHK-STM-RETAIN FAIL: leg=C strap 0->1 at sample {f0} (sense+{off}): secure_tm_o "
            f"left 0 at samples {[f0 + i for i, v in enumerate(vals) if v != 0][:8]}"
        )
        retain.append(
            f"leg=C events=strap_0to1@sense+{off} value=0 cycles={f1 - f0} strap_samples={n_strap}"
        )
        close_graded_window(self.logger)

        # Leg D0: early-capture control, no match, strap 1.
        d0_rel, d0_sense = await self._cold_boot(1, "leg D0")
        try:
            d0_one = await self._stm_after_sense(d0_sense, 1, "leg D0")
        except AssertionError as exc:
            raise AssertionError(f"CHK-STM-SENSE-CAPTURE FAIL: leg=D0: {exc}") from None
        t_sense = d0_sense - d0_rel
        pre = self._window(d0_rel, d0_sense - 1)
        assert all(v == 0 for v in pre), (
            f"leg D0 control FAIL: secure_tm_o=1 before sense completion without a match at "
            f"samples {[d0_rel + i for i, v in enumerate(pre) if v != 0][:8]}"
        )
        self.logger.info(
            "CTRL-STM-D0: match_present=0 strap=1 secure_tm_o=0 from release %d to sense %d, 1 at "
            "%d; T_sense=%d",
            d0_rel,
            d0_sense,
            d0_one,
            t_sense,
        )
        try:
            d0_feat_at = await self._wait_sample("feat", feat_d0.value, _STM_BOUND, "leg D0")
        except AssertionError:
            last = self.rec[-1]["feat"]
            raise AssertionError(
                f"CHK-STM-SECDIS-FEAT FAIL: control: leg D0 FEAT_CTRL did not read the profile "
                f"word 0x{feat_d0.value:016x} within {_STM_BOUND} cycles of the read of "
                f"secure_tm_o=1 "
                f"(last {'X' if last is None else f'0x{last:016x}'})"
            ) from None
        self.logger.info(
            "CTRL-STM-D0-FEAT: match_present=0 strap=1 FEAT_CTRL=0x%016x at sample %d",
            feat_d0.value,
            d0_feat_at,
        )

        # Leg E: late SEC_DIS.
        _rel, sense = await self._cold_boot(0, "leg E")
        e_sense = sense
        await self._until(sense + _STM_BOUND)
        self.logger.info("INFO-LEG-E match_present=0 (sense completed at sample %d)", sense)
        open_graded_window(TEST, self.logger)
        await self._edge()
        t0 = self._now()
        code = await self._present_sec_dis()
        sec_dis = self.rd(dut.lcc_security_disable_probe_o)
        assert code == TOKEN_MATCH and sec_dis == 1, (
            f"leg E precondition FAIL: SEC_DIS token code=0x{code:02x} security_disable={sec_dis}, "
            f"want MATCH 0x{TOKEN_MATCH:02x} and 1"
        )
        await self._edge()
        tok = self._now()
        tok_straps = self._window(t0, tok - 1, "strap")
        assert all(v == 0 for v in tok_straps), (
            "leg E precondition FAIL: test_en_strap_i did not read 0 during the SEC_DIS token go"
        )
        dut.test_en_strap_i.value = 1
        e0 = self._now()
        e1 = await self._hold()
        late = self._window(e0, e1 - 1)
        late_straps = self._window(e0, e1 - 1, "strap")
        assert all(v == 1 for v in late_straps), (
            f"CHK-STM-LATE FAIL: leg=E: test_en_strap_i did not read 1 at samples "
            f"{[e0 + i for i, v in enumerate(late_straps) if v != 1][:8]}"
        )
        assert all(v == 0 for v in late), (
            f"CHK-STM-LATE FAIL: match_present=0 strap=1 SEC_DIS late: secure_tm_o left 0 at "
            f"samples {[e0 + i for i, v in enumerate(late) if v != 0][:8]}"
        )
        self.logger.info(
            "CTRL-STM-E-TOKEN seen: code=0x%02x secdis=%d strap_at_go=0 go_start=%d "
            "matched_by=%d strap_rise=%d hold_end=%d",
            code,
            sec_dis,
            t0,
            tok,
            e0,
            e1,
        )

        # Leg D, strap 1: early capture with the match present.
        _a, rel = await self._cold_reset()
        await self._until(rel + _CAPTURE_EDGE)
        self._require_match(rel, rel, "CHK-STM-CAPTURE", "strap=1 release")
        cap = None
        while self._now() <= rel + t_sense:
            await RisingEdge(dut.clk_i)
            last = len(self.rec) - 1
            if last >= rel and self.rec[last]["stm"] == 1:
                cap = next(i for i in range(rel, last + 1) if self.rec[i]["stm"] == 1)
                break
        assert cap is not None, (
            f"CHK-STM-CAPTURE FAIL: match_present=1 strap=1: secure_tm_o did not read 1 within "
            f"T_sense={t_sense} cycles of the release"
        )
        assert self.rec[cap]["done"] == 0, (
            f"CHK-STM-CAPTURE FAIL: secure_tm_o=1 at sample {cap} with sense_done=1; "
            "match_present=0 at this boot"
        )
        # Sample rel holds the release; sample rel + k is read after the k-th rising edge
        # after it.
        assert cap - rel == _CAPTURE_EDGE, (
            f"CHK-STM-CAPTURE-EDGE FAIL: match_present=1 strap=1: secure_tm_o first read 1 "
            f"at release+{cap - rel}, expected release+{_CAPTURE_EDGE}"
        )
        self.logger.info(
            "CHK-STM-CAPTURE-EDGE PASS: match_present=1 strap=1 secure_tm_o=1 first at "
            "release+%d (expected release+%d)",
            cap - rel,
            _CAPTURE_EDGE,
        )
        await self._until(cap + c)
        dut.test_en_strap_i.value = 0
        f0 = self._now()
        f1 = await self._hold()
        n_strap = self._strap_flipped(f0, f1, 0, "D strap 1->0")
        after = self._window(cap, f1 - 1)
        self._require_match(rel, f1 - 1, "CHK-STM-CAPTURE", "strap=1 window")
        done_d = self._window(rel, f1 - 1, "done")
        assert all(v == 0 for v in done_d), (
            "leg D precondition FAIL: sep_fuse_sense_done_o rose, so the token did not match "
            "(match_present=0 at this boot)"
        )
        assert all(v == 1 for v in after), (
            f"CHK-STM-CAPTURE FAIL: secure_tm_o left 1 after the capture at samples "
            f"{[cap + i for i, v in enumerate(after) if v != 1][:8]} (strap flip at {f0})"
        )
        d0_same = self.rec[d0_rel + (cap - rel)]["stm"]
        assert d0_same == 0, (
            f"CHK-STM-CAPTURE FAIL: control leg D0 read {d0_same} at the same cycle"
        )
        self.logger.info(
            "CHK-STM-CAPTURE PASS: leg=D match_present=1 strap=1 secure_tm_o=1 at release+%d "
            "sense_done=0 after_flip=1 control_D0=%d T_sense=%d flip=release+%d",
            cap - rel,
            d0_same,
            t_sense,
            f0 - rel,
        )
        retain.append(
            f"leg=D events=strap_1to0@capture+{c} value=1 cycles={f1 - f0} strap_samples={n_strap}"
        )
        feats = self._window(cap, f1 - 1, "feat")
        bad_feat = [
            (cap + i, "X" if v is None else f"0x{v:016x}")
            for i, v in enumerate(feats)
            if v != feat_sd.value
        ]
        assert not bad_feat, (
            f"CHK-STM-SECDIS-FEAT FAIL: leg=D match_present=1 secure_tm_o=1: FEAT_CTRL is not "
            f"0x{feat_sd.value:016x} at {bad_feat[:8]}"
        )
        self.logger.info(
            "CHK-STM-SECDIS-FEAT PASS: leg=D match_present=1 secure_tm_o=1 FEAT_CTRL=0x%016x "
            "on %d samples from release+%d control_D0=0x%016x",
            feat_sd.value,
            len(feats),
            cap - rel,
            feat_d0.value,
        )

        # Leg D, strap 0 (retention leg).
        _a, rel = await self._cold_reset()
        await self._until(rel + c)
        dut.test_en_strap_i.value = 1
        f0 = self._now()
        # Strap 0 at the early capture: the cold-reset clear and the capture both give 0
        # (test_mode.adoc, Entry and Exit), so every sample from the release to the flip is 0.
        pre_flip = self._window(rel, f0 - 1)
        assert all(v == 0 for v in pre_flip), (
            f"CHK-STM-RETAIN FAIL: leg=D strap=0 before the flip: secure_tm_o left 0 at samples "
            f"{[rel + i for i, v in enumerate(pre_flip) if v != 0][:8]}"
        )
        f1 = await self._hold()
        n_strap = self._strap_flipped(f0, f1, 1, "D strap 0->1")
        vals = self._window(f0, f1 - 1)
        self._require_match(rel, f1 - 1, "CHK-STM-RETAIN", "strap=0 window")
        done_d = self._window(rel, f1 - 1, "done")
        assert all(v == 0 for v in done_d), (
            "leg D strap 0 precondition FAIL: sep_fuse_sense_done_o rose (match_present=0)"
        )
        assert all(v == 0 for v in vals), (
            f"CHK-STM-RETAIN FAIL: leg=D strap 0->1 at release+{c}: secure_tm_o left 0 at samples "
            f"{[f0 + i for i, v in enumerate(vals) if v != 0][:8]}"
        )
        retain.append(
            f"leg=D events=strap_0to1@release+{c} value=0 cycles={f1 - f0} "
            f"pre_flip_samples={len(pre_flip)} strap_samples={n_strap}"
        )
        close_graded_window(self.logger)
        await self._later_sense(t_sense, self.rec[rel + _CAPTURE_EDGE]["strap"])
        late_held_one = await self._late_match_held_one()

        # Evaluate the controls read at the end of the leaf.
        captures = [
            self._sense_capture("A", a_rel, a_sense, a_one),
            self._sense_capture("D0", d0_rel, d0_sense, d0_one),
            self._sense_zero("C0", c0_sense),
            self._sense_zero("E", e_sense),
        ]
        ones = sum(1 for r in self.rec if r["stm"] == 1)
        assert ones > 0, "CHK-STM-RETAIN FAIL: secure_tm_o never read 1 in the leaf"
        for line in retain:
            self.logger.info("CHK-STM-RETAIN PASS: %s control_legA=1", line)
        for line in captures:
            self.logger.info("CHK-STM-SENSE-CAPTURE PASS: %s", line)
        self.logger.info(
            "CHK-STM-LATE PASS: match_present=0 strap_at_go=0 strap=1 SEC_DIS late "
            "secure_tm_o=0 cycles=%d strap_samples=%d control_legD=1",
            len(late),
            len(late_straps),
        )
        self.logger.info("CHK-STM-LATE PASS: %s", late_held_one)
        self.result_pass(TEST, seed, len(self.required_evidence))
