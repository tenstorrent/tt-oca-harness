# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A KM DRBG sampler read times out after CFG.TIMEOUT cycles; a warm reset cancels a pending read.

no_cpu / +skip_fuse_sense / +esrc_noise_force /
+km_rom_hex=km_rom_drbg_sampler.parhex. Directed: the image carries one
CFG.TIMEOUT value. Not ``rom_main``: only code on the KM CPU reads the sampler.

Contract. ``hw/ip/key_manager/doc/architecture.adoc`` (DRBG sampler, Errors and
reset) and ``km_drbg_sampler.rdl``: the counter loads ``CFG.TIMEOUT - 1`` and an
active ``DATA`` read times out after exactly ``CFG.TIMEOUT`` active cycles;
``ST_REQUEST`` asserts TREADY; a timeout completes the read with SLVERR and zero
data, sets the sticky ``STATUS.TIMEOUT_ERR``, increments ``COUNT_BAD`` and pulses
the KMCSR DRBG error source (``IRQ_STATUS.DRBG_ERR``); ``TIMEOUT = 0`` disables
the timeout. A warm or cold KM reset restores configuration defaults, counters,
error bits and request control. ``reset_controller.adoc`` (Resetting the Key
Manager) makes the sequenced KM reset the KM warm reset, and ``km_csr.rdl``
keeps ``BOOT_STATUS.COLD_BOOT_DONE`` across it.

The entropy chain stays at its reset (CSRNG and EDN disabled) until the control
leg, so no beat reaches the KM before then. The host watches the sampler's
TREADY on ``km_entropy_tready_o`` and the image's KM SRAM dump. Each TREADY
checker also fails on any X/Z TREADY, X/Z TVALID while TREADY is not low, or
X/Z KM warm reset (``km_cond_rst_probe_o`` bit 0, sampled by the same monitor)
in its own window, since an unknown read as 0 is the passing value.

  CHK-SMP-TIMEOUT        the timed-out read: TREADY high for exactly
                         TIMEOUT_CYCLES with no handshake; DATA read 0; the
                         load set AXI_SLVERR and DRBG_ERR; STATUS has
                         TIMEOUT_ERR=1, STREAM_ERR=0, COUNT_BAD=1, COUNT_GOOD=0.
  CHK-SMP-NO-TIMEOUT     with CFG = 0 the read holds TREADY with no handshake
                         for the full CFG.TIMEOUT span (2^16 cycles) plus four
                         reset timeout budgets and does not complete, so a
                         counter that loads 0 - 1 and wraps fails.
  CHK-SMP-WARM-CANCEL    the sequenced KM reset drops TREADY while the read is
                         pending, and TREADY stays low while the reset is held.
  CHK-SMP-WARM-RESET     after the reset the image runs its warm path
                         (COLD_BOOT_DONE=1), and CFG, STATUS and the DRBG
                         IRQ_STATUS bit read their RDL resets, although the
                         image left CFG=0 and TIMEOUT_ERR, COUNT_BAD and
                         DRBG_ERR set.
  CHK-SMP-CONTROL        control: the same TIMEOUT_CYCLES budget with a beat
                         waiting (DRBG_READY=1) completes OKAY in one handshake
                         and less than the budget; DATA equals the word on the
                         KM AXI-Stream; no error bit sets; COUNT_GOOD=1.
  CHK-SMP-DONE-RESET     a sequenced KM reset whose first cycle is the
                         cycle a warm-path DATA read completes (ST_RESPOND):
                         TREADY stays low while the reset is held; after the
                         release the next DATA read takes one handshake in
                         less than TIMEOUT_CYCLES and returns the word of that
                         handshake; STATUS has COUNT_GOOD=1 and no error bit;
                         the DRBG and AXI error IRQ bits read 0.
  CHK-ALERTS-ZERO        after the done-reset leg, CSRNG and EDN ERR_CODE and
                         RECOV_ALERT_STS read zero, so the control beats came
                         from a chain with no error.

Done-reset leg, after the control leg, with the chain live. The KM spins after
the control leg, so the leg first parks it. Each KM release
runs the warm path, whose only DATA read finds a beat waiting and completes
one cycle after its handshake. The host measures the clocks from a release
to that completion and from a SW_RESET_N park write to the KM warm reset
(``km_cond_rst_probe_o`` bit 0, sampled with TREADY), then parks the KM that
many clocks after the next release, so the reset's first cycle is the
completion cycle. It corrects the delay by the measured error and retries, at
most ``_AIM_ATTEMPTS`` aimed releases.
``architecture.adoc`` (Errors and reset): a warm KM reset restores counters,
error bits, valid flags and request control, and the response slot has no
reset value, so the next read must take a fresh word.
  CTRL-SMP-DONE-RESET-AIM  an aimed release whose warm-reset first cycle is the
                           cycle after the last TREADY cycle of a one-handshake
                           read run; a miss after every attempt is
                           CTRL-MISSING.
Negative controls of CHK-SMP-DONE-RESET. All skip the aim. For ``reset`` and
``held`` the host parks and releases the KM, waits for the warm-path read run
to close, and parks the KM again, so the leg reaches the CHK on every run.
  ``+sep_neg_smp_done_reset`` (or ``=reset``) leaves the KM in reset; the
  bounded wait for the next read runs, the read never starts, and the CHK fails
  on the next-read part.
  ``+sep_neg_smp_done_reset=held`` releases the KM as soon as the reset
  asserts and waits for the warm-path read run to close before the held-window
  sample, so the CHK fails on the TREADY-low-while-held part.
  ``=data``, ``=status`` and ``=irq`` need
  ``+km_rom_hex=km_rom_drbg_sampler_neg.parhex``. The host posts the image's
  mode word to the inbound mailbox, parks the KM, and grades the warm boot
  after the release. That boot adds one firmware action to its DATA read:
  ``data`` sets CFG.PREFETCH, so one more beat goes to the prefetch slot and
  the stored DATA is not the last stream word; ``status`` reads DATA a second
  time, so COUNT_GOOD=2; ``irq`` writes IRQ_SET.DRBG_ERR_SET. Each fails only
  its own part. An image that did not store the mode word, a missing action
  beat, or a failure of another part ends in CTRL-MISSING SMP-DONE-RESET-NEG.

The control leg makes the timeout leg discriminating: same image, same budget,
same DATA load, differing only in whether the chain delivers. Expected values
come from the RDL resets in the generated headers and from the AXI-Stream word
the DUT handed the KM.

FCOV owner window (``env/sep_fcov_gate.py``): open from the KM release of the
timeout leg to CHK-SMP-WARM-RESET, so ``cp_df_exact_budget`` samples the
timed-out read and ``cp_df_warm_cancel`` the reset release of the pending read.
A FAIL closes it; the control leg runs with it closed.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_fcov_gate import close_graded_window, open_graded_window
from sep_base_test import sep_base_test
from seq_lib.sep_km_drbg_sampler_seq import (
    CFG_RESET,
    COLD_BOOT_DONE,
    DUMP_WORDS,
    IRQ_AXI_DECERR,
    IRQ_AXI_SLVERR,
    IRQ_DRBG_ERR,
    IRQ_WATCHED,
    MK_BLOCK,
    MK_DONE,
    MK_WARM,
    NEG_MODE_WORDS,
    STATUS_RESET,
    TIMEOUT_CYCLES,
    W_N_MODE,
    W_P_CFG,
    W_P_CLEAN,
    W_P_DATA,
    W_P_IRQ,
    W_P_STATUS,
    W_P_STATUS_PRE,
    W_R_CFG,
    W_R_STATUS,
    W_T_BOOT,
    W_T_CFG,
    W_T_CLEAN,
    W_T_DATA,
    W_T_IRQ,
    W_T_STATUS,
    W_T_STATUS_PRE,
    W_W_BOOT,
    W_W_CFG,
    W_W_IRQ,
    W_W_STATUS,
    WORD_BITS,
    WORD_MASK,
    SepKmTreadyMonitor,
    cfg_value,
    field,
    irq_names,
    status_str,
)
from seq_lib.sep_km_mailbox_seq import SepKmMailbox
from seq_lib.sep_sw_reset_seq import SepSwReset

# CFG.TIMEOUT = 0 disables the timeout. A counter that loads 0 - 1 instead
# wraps to the field maximum and ends the read after the full span of the field
# (2^16 cycles), so the hold covers that span plus four reset timeout budgets.
_TIMEOUT_SPAN = field("CFG_REG", "TIMEOUT", 0xFFFF_FFFF) + 1
_HOLD_CYCLES = _TIMEOUT_SPAN + 4 * field("CFG_REG", "TIMEOUT", CFG_RESET)
_RESET_DROP_CYCLES = 500
_RESET_HOLD_CYCLES = 50
_MARKER_CYCLES = 40_000
# Aimed KM releases of the done-reset leg after the measuring release.
_AIM_ATTEMPTS = 4
# Clocks from the measured read completion to the measuring park write.
_MEASURE_TAIL = 64
_NEG_DONE = "sep_neg_smp_done_reset"

TEST = "sep_km_drbg_sampler_timeout_reset_test"


@pyuvm.test()
class sep_km_drbg_sampler_timeout_reset_test(sep_base_test):
    """Sampler timeout, warm reset of a pending read, and a live control read."""

    required_evidence = (
        "CHK-SMP-TIMEOUT",
        "CHK-SMP-NO-TIMEOUT",
        "CHK-SMP-WARM-CANCEL",
        "CHK-SMP-WARM-RESET",
        "CHK-SMP-CONTROL",
        "CHK-SMP-DONE-RESET",
        "CHK-ALERTS-ZERO",
    )

    def _gate(self, on: bool) -> None:
        if on:
            open_graded_window(TEST, self.logger)
        else:
            close_graded_window(self.logger)

    async def _await_marker(self, marker: int, what: str) -> None:
        dut = cocotb.top
        word = 0
        for _ in range(_MARKER_CYCLES):
            await RisingEdge(dut.clk_i)
            word = self.rd(dut.km_sram_word0_o, allow_unknown=True)
            if word == marker:
                return
        raise AssertionError(
            f"KM image liveness FAIL: KM SRAM word0=0x{word:08x} after {_MARKER_CYCLES} "
            f"cycles, expected 0x{marker:08x} ({what}); KM ROM fetches="
            f"{self.rd(dut.km_rom_req_count_o)}"
        )

    def _dump(self, first: int, last: int) -> dict[int, int]:
        """KM SRAM words ``first..last``, each required fully known."""
        assert last < DUMP_WORDS
        mask = ((1 << (WORD_BITS * (last + 1 - first))) - 1) << (WORD_BITS * first)
        value = self.rd_known(cocotb.top.km_sram_probe_o, mask)
        return {i: (value >> (WORD_BITS * i)) & WORD_MASK for i in range(first, last + 1)}

    async def run_scenario(self) -> None:
        mode = cocotb.plusargs.get(_NEG_DONE)
        if mode is not None and mode is not True and mode not in ("reset", "held", *NEG_MODE_WORDS):
            raise ValueError(
                f"+{_NEG_DONE}={mode}: expected no value, reset, held, data, status or irq"
            )
        await self.bring_up_no_cpu()
        if getattr(self, "swrst", None) is None:
            self.swrst = SepSwReset(self)
        mon = SepKmTreadyMonitor(self, warm=True)
        mon.start()
        self._gate(True)
        try:
            w = await self._graded_legs(mon)
        finally:
            self._gate(False)

        # --- control leg: the chain delivers -------------------------------
        await self.bring_up_entropy(strict=True, score_km=True)
        self.start_fifo_drain()
        assert await self.wait_genbits(), "CSRNG CTR_DRBG never produced genbits"
        await self._await_marker(MK_DONE, "control-leg dump")
        w.update(self._dump(W_P_CFG, W_P_STATUS))
        self._check_control(w, mon)
        await self._done_reset_leg(mon)
        mon.stop()

        await self.stop_fifo_drain()
        await self.check_entropy_alerts_zero()
        assert self.drbg_sb.report()

    async def _graded_legs(self, mon: SepKmTreadyMonitor) -> dict[int, int]:
        """Timeout leg, disabled-timeout hold, KM reset of the pending read, warm path.

        Returns the KM SRAM words dumped so far.
        """
        dut = cocotb.top
        await self.swrst.release("km")

        # --- timeout leg + the pending read --------------------------------
        await self._await_marker(MK_BLOCK, "timeout leg dumped, reset-leg read issued")
        w = self._dump(W_T_BOOT, W_R_STATUS)
        self._check_timeout(w, mon)

        # The read stays pending: wait for the TREADY run of the reset-leg read
        # to start, then hold for the window.
        for _ in range(_MARKER_CYCLES):
            if len(mon.runs) >= 2 and mon.high:
                break
            await RisingEdge(dut.clk_i)
        await ClockCycles(dut.clk_i, _HOLD_CYCLES)
        self._check_no_timeout(w, mon)

        # --- sequenced KM reset while the read is pending ------------------
        park_cycle = mon.cycle
        await self.swrst.park("km")
        for _ in range(_RESET_DROP_CYCLES):
            await RisingEdge(dut.clk_i)
            if not mon.high:
                break
        drop_cycle = mon.cycle
        runs_at_drop = len(mon.runs)
        await ClockCycles(dut.clk_i, _RESET_HOLD_CYCLES)
        xz = mon.take_xz()
        faults = []
        if xz:
            faults.append(f"{xz} cycle(s) with TREADY, TVALID or the KM warm reset X/Z")
        if mon.high or drop_cycle - park_cycle >= _RESET_DROP_CYCLES:
            faults.append(
                f"TREADY still high {drop_cycle - park_cycle} cycles after the KM reset write"
            )
        if len(mon.runs) != runs_at_drop or mon.high:
            faults.append("TREADY rose again while the KM reset was held")
        if mon.runs[1][2]:
            faults.append(f"the pending read took {mon.runs[1][2]} handshake(s)")
        assert not faults, "CHK-SMP-WARM-CANCEL FAIL: " + "; ".join(faults)
        self.logger.info(
            "CHK-SMP-WARM-CANCEL PASS: pending read held TREADY %d cycles; TREADY fell "
            "%d cycles after the SW_RESET_N KM park write and stayed low for %d held cycles; "
            "X/Z cycles=%d",
            mon.runs[1][1],
            drop_cycle - park_cycle,
            _RESET_HOLD_CYCLES,
            xz,
        )
        await self.swrst.release("km")

        # --- warm path -----------------------------------------------------
        await self._await_marker(MK_WARM, "warm-path dump")
        w.update(self._dump(W_W_BOOT, W_W_IRQ))
        self._check_warm_reset(w)
        return w

    async def _closed_run(self, mon: SepKmTreadyMonitor, idx: int) -> list[int] | None:
        """Wait, bounded, for TREADY run ``idx`` to end; return it, or None."""
        for _ in range(_MARKER_CYCLES):
            if len(mon.runs) > idx + 1 or (len(mon.runs) == idx + 1 and not mon.high):
                return mon.runs[idx]
            await RisingEdge(cocotb.top.clk_i)
        return None

    async def _park_fall(self, mon: SepKmTreadyMonitor, ctrl: str = "AIM") -> tuple[int, int]:
        """Park the KM; return (write call cycle, first cycle of the KM warm reset).

        ``ctrl`` names the CTRL-MISSING SMP-DONE-RESET-<ctrl> line of a missing reset.
        """
        call = mon.cycle
        await self.swrst.park("km")
        for _ in range(_RESET_DROP_CYCLES):
            falls = [f for f in mon.warm_falls if f > call]
            if falls:
                return call, falls[0]
            await RisingEdge(cocotb.top.clk_i)
        raise AssertionError(
            f"CTRL-MISSING SMP-DONE-RESET-{ctrl}: the KM warm reset did not assert within "
            f"{_RESET_DROP_CYCLES} cycles of the SW_RESET_N park write"
        )

    async def _done_reset_leg(self, mon: SepKmTreadyMonitor) -> None:
        """Aim a sequenced KM reset at the completion cycle of a DATA read, then grade
        the next read."""
        dut = cocotb.top
        mode = cocotb.plusargs.get(_NEG_DONE)
        neg = mode is not None
        held = mode == "held"
        if mode in NEG_MODE_WORDS:
            await self._done_reset_stim(mon, mode)
            return
        if neg:
            assert mode is True or mode in ("reset", "held"), (
                f"+{_NEG_DONE}={mode}: expected no value, reset, held, data, status or irq"
            )
            self.logger.info(
                "INFO-NEG-CONTROL: +%s=%s %s; CHK-SMP-DONE-RESET must fail",
                _NEG_DONE,
                "held" if held else "reset",
                "releases the KM inside the held window"
                if held
                else "leaves the KM in reset after the second park",
            )
            await self._done_reset_neg(mon, held)
            return
        # The KM runs from the control leg and spins after MK_DONE: park it, so the
        # measuring release starts a warm boot.
        await self._park_fall(mon)
        await ClockCycles(dut.clk_i, _RESET_HOLD_CYCLES)
        # Measuring release: the clocks from the release to the read completion,
        # and from a park write to the warm reset.
        idx = len(mon.runs)
        await self.swrst.release("km")
        rel = mon.cycle
        run = await self._closed_run(mon, idx)
        if run is None or run[2] != 1:
            raise AssertionError(
                f"CTRL-MISSING SMP-DONE-RESET-AIM: the measuring warm-path read run={run}, "
                "expected one closed TREADY run with one handshake"
            )
        to_done = run[0] + run[1] - rel
        await ClockCycles(dut.clk_i, _MEASURE_TAIL)
        call, fall = await self._park_fall(mon)
        delay = to_done - (fall - call)
        await ClockCycles(dut.clk_i, _RESET_HOLD_CYCLES)

        tries = []
        hit = None
        for attempt in range(_AIM_ATTEMPTS):
            if delay < 0:
                break
            idx = len(mon.runs)
            await self.swrst.release("km")
            rel = mon.cycle
            await ClockCycles(dut.clk_i, delay)
            call, fall = await self._park_fall(mon)
            await ClockCycles(dut.clk_i, _RESET_HOLD_CYCLES)
            run = mon.runs[idx] if len(mon.runs) > idx else None
            done = run[0] + run[1] if run is not None and run[2] == 1 else rel + to_done
            tries.append(f"{attempt}:delay={delay},done={done},fall={fall},run={run}")
            if run is not None and run[2] == 1 and fall == done:
                hit = (attempt, run, fall, idx)
                break
            delay -= fall - done
        if hit is None:
            raise AssertionError(
                "CTRL-MISSING SMP-DONE-RESET-AIM: no aimed KM reset started in the completion "
                f"cycle of a one-handshake DATA read; to_done={to_done} tries={tries}"
            )
        attempt, run, fall, idx = hit
        self.logger.info(
            "CTRL-SMP-DONE-RESET-AIM PASS: attempt %d: read run start=%d length=%d "
            "handshakes=%d; KM warm reset first cycle=%d == completion cycle; tries=%s",
            attempt,
            run[0],
            run[1],
            run[2],
            fall,
            tries,
        )

        await self._grade_done_reset(mon, idx, release=True, after="of the release")

    async def _done_reset_stim(self, mon: SepKmTreadyMonitor, mode: str) -> None:
        """Negative controls of the DATA, STATUS and IRQ parts of CHK-SMP-DONE-RESET.

        The host posts the mode word of ``km_rom_drbg_sampler_neg.S`` to the
        inbound mailbox while the KM spins after the control leg, parks the KM
        and grades the warm boot that follows the release. That boot reads the
        word and adds the mode action to its DATA read.
        """
        self.logger.info(
            "INFO-NEG-CONTROL: +%s=%s posts mode word 0x%08x for km_rom_drbg_sampler_neg; "
            "CHK-SMP-DONE-RESET must fail on its %s part only",
            _NEG_DONE,
            mode,
            NEG_MODE_WORDS[mode],
            "STATUS" if mode == "status" else mode.upper(),
        )
        await SepKmMailbox(self).post_raw_words([NEG_MODE_WORDS[mode]])
        await self._park_fall(mon, "NEG")
        await ClockCycles(cocotb.top.clk_i, _RESET_HOLD_CYCLES)
        await self._grade_done_reset(
            mon, len(mon.runs) - 1, release=True, after="of the release", stim=mode
        )

    def _check_stim(self, mode: str, mon: SepKmTreadyMonitor, first: int) -> None:
        """Raise CTRL-MISSING SMP-DONE-RESET-NEG unless the image ran ``mode``.

        ``first`` is the index of the TREADY run of the graded DATA read.
        """
        mask = WORD_MASK << (WORD_BITS * W_N_MODE)
        took = self.rd(cocotb.top.km_sram_probe_o, mask, allow_unknown=True) >> (
            WORD_BITS * W_N_MODE
        )
        miss = []
        if took != NEG_MODE_WORDS[mode]:
            miss.append(
                f"the image stored mode word 0x{took:08x}, expected "
                f"0x{NEG_MODE_WORDS[mode]:08x} (is +km_rom_hex km_rom_drbg_sampler_neg.parhex?)"
            )
        runs = mon.runs[first + 1 :]
        if mode in ("data", "status"):
            if len(runs) != 1 or mon.high or runs[0][2] != 1:
                miss.append(
                    f"TREADY runs after the graded read={runs} (still high={mon.high}), "
                    f"expected one closed run with one handshake ({mode} action)"
                )
            words = self.drbg_sb.km_words()
            if mode == "data" and (len(words) < 2 or words[-1] == words[-2]):
                miss.append(
                    f"last two KM AXI-Stream words {[hex(x) for x in words[-2:]]} not distinct"
                )
        elif runs:
            miss.append(f"TREADY runs after the graded read={runs}, expected none")
        if miss:
            raise AssertionError(
                f"CTRL-MISSING SMP-DONE-RESET-NEG: +{_NEG_DONE}={mode}: " + "; ".join(miss)
            )
        self.logger.info(
            "CTRL-SMP-DONE-RESET-NEG PASS: +%s=%s: image took mode word 0x%08x; "
            "TREADY runs after the graded read=%s",
            _NEG_DONE,
            mode,
            took,
            runs,
        )

    async def _done_reset_neg(self, mon: SepKmTreadyMonitor, held: bool) -> None:
        """Negative controls of CHK-SMP-DONE-RESET: park, release, close one read, park."""
        await self._park_fall(mon, "NEG")
        await ClockCycles(cocotb.top.clk_i, _RESET_HOLD_CYCLES)
        idx = len(mon.runs)
        await self.swrst.release("km")
        run = await self._closed_run(mon, idx)
        if run is None or run[2] != 1:
            close_graded_window(self.logger)
            raise AssertionError(
                f"CTRL-MISSING SMP-DONE-RESET-NEG: the warm-path read run={run}, expected "
                "one closed TREADY run with one handshake before the park"
            )
        call, fall = await self._park_fall(mon, "NEG")
        early = None
        if held:
            await self.swrst.release("km")
            early = await self._closed_run(mon, idx + 1)
            if early is None:
                close_graded_window(self.logger)
                raise AssertionError(
                    "CTRL-MISSING SMP-DONE-RESET-NEG: no warm-path read run within "
                    f"{_MARKER_CYCLES} cycles of the early release"
                )
        else:
            await ClockCycles(cocotb.top.clk_i, _RESET_HOLD_CYCLES)
        self.logger.info(
            "INFO-NEG-CONTROL: read run=%s; park write at cycle %d, KM warm reset at cycle %d; "
            "read run inside the held window=%s",
            run,
            call,
            fall,
            early,
        )
        await self._grade_done_reset(
            mon,
            idx,
            release=False,
            after="after the read in the held window" if held else "with the KM left in reset",
        )

    async def _grade_done_reset(
        self,
        mon: SepKmTreadyMonitor,
        idx: int,
        *,
        release: bool,
        after: str,
        stim: str | None = None,
    ) -> None:
        """CHK-SMP-DONE-RESET on the reset that follows TREADY run ``idx``.

        ``release`` releases the KM after the held-window sample; ``after`` names
        the start of the bounded wait for the next read in the failure text.
        ``stim`` names the mode action of a negative control (``data``,
        ``status`` or ``irq``): the image must have run it, and only the CHK
        part of that name may fail; otherwise the leg ends in CTRL-MISSING.
        """
        held_runs = len(mon.runs)
        faults: list[tuple[str, str]] = []
        xz = mon.take_xz()
        if xz:
            faults.append(("xz", f"{xz} cycle(s) with TREADY, TVALID or the KM warm reset X/Z"))
        if held_runs != idx + 1 or mon.high:
            faults.append(("held", f"{held_runs - idx - 1} TREADY run(s) while the reset was held"))
        if release:
            await self.swrst.release("km")
        post = await self._closed_run(mon, held_runs)
        if post is None:
            faults.append(("next", f"no DATA read ran within {_MARKER_CYCLES} cycles {after}"))
        else:
            await self._await_marker(MK_DONE, "done-reset leg dump")
            w = self._dump(W_P_CFG, W_P_STATUS)
            if stim is not None:
                self._check_stim(stim, mon, held_runs)
            delivered = self.drbg_sb.km_words()
            st = w[W_P_STATUS]
            if post[2] != 1 or post[1] >= TIMEOUT_CYCLES:
                faults.append(
                    ("next", f"next read TREADY high {post[1]} cycles, {post[2]} handshake(s)")
                )
            if not delivered or w[W_P_DATA] != delivered[-1]:
                faults.append(
                    (
                        "data",
                        f"DATA=0x{w[W_P_DATA]:08x}, last KM AXI-Stream word "
                        f"{hex(delivered[-1]) if delivered else '-'}",
                    )
                )
            got = {
                n: field("STATUS_REG", n, st)
                for n in ("TIMEOUT_ERR", "STREAM_ERR", "COUNT_BAD", "COUNT_GOOD")
            }
            if got != {"TIMEOUT_ERR": 0, "STREAM_ERR": 0, "COUNT_BAD": 0, "COUNT_GOOD": 1}:
                faults.append(("status", f"STATUS=0x{st:08x} ({status_str(st)})"))
            if w[W_P_IRQ] & IRQ_WATCHED:
                faults.append(("irq", f"IRQ_STATUS=0x{w[W_P_IRQ]:08x} ({irq_names(w[W_P_IRQ])})"))
        if stim is not None:
            if post is None:
                raise AssertionError(
                    f"CTRL-MISSING SMP-DONE-RESET-NEG: +{_NEG_DONE}={stim}: no DATA read ran "
                    f"within {_MARKER_CYCLES} cycles of the release"
                )
            other = [text for part, text in faults if part != stim]
            if other:
                raise AssertionError(
                    f"CTRL-MISSING SMP-DONE-RESET-NEG: +{_NEG_DONE}={stim}: parts other than "
                    f"{stim} failed: " + "; ".join(other)
                )
        assert not faults, (
            "CHK-SMP-DONE-RESET FAIL: a warm KM reset restores counters, error bits, valid "
            "flags and request control (architecture.adoc, Errors and reset): "
            + "; ".join(text for _, text in faults)
        )
        self.logger.info(
            "CHK-SMP-DONE-RESET PASS: TREADY low while the reset was held; next read TREADY "
            "high %d cycle(s), 1 handshake; DATA=0x%08x == last KM AXI-Stream word; "
            "IRQ_STATUS=0x%08x; STATUS=0x%08x (%s)",
            post[1],
            w[W_P_DATA],
            w[W_P_IRQ],
            st,
            status_str(st),
        )

    def _check_timeout(self, w: dict[int, int], mon: SepKmTreadyMonitor) -> None:
        want_cfg = cfg_value(TIMEOUT=TIMEOUT_CYCLES, PREFETCH=0)
        pre = []
        if w[W_T_BOOT] & COLD_BOOT_DONE:
            pre.append(f"BOOT_STATUS=0x{w[W_T_BOOT]:08x} on the first boot")
        if w[W_T_STATUS_PRE] != STATUS_RESET:
            pre.append(
                f"STATUS=0x{w[W_T_STATUS_PRE]:08x} ({status_str(w[W_T_STATUS_PRE])}) before "
                f"the read, expected the RDL reset 0x{STATUS_RESET:08x}"
            )
        if w[W_T_CFG] != want_cfg:
            pre.append(f"CFG read 0x{w[W_T_CFG]:08x} after the image wrote 0x{want_cfg:08x}")
        if w[W_T_CLEAN] & IRQ_WATCHED:
            pre.append(f"IRQ_STATUS=0x{w[W_T_CLEAN]:08x} after the clear")
        assert not pre, "CHK-SMP-TIMEOUT FAIL (precondition): " + "; ".join(pre)

        st = w[W_T_STATUS]
        irq = w[W_T_IRQ]
        xz = mon.take_xz()
        faults = []
        if xz:
            faults.append(f"{xz} cycle(s) with TREADY, TVALID or the KM warm reset X/Z")
        if not mon.runs:
            faults.append("TREADY never rose for the DATA read")
        else:
            start, length, hs = mon.runs[0]
            if length != TIMEOUT_CYCLES:
                faults.append(f"TREADY high {length} cycles, expected CFG.TIMEOUT={TIMEOUT_CYCLES}")
            if hs:
                faults.append(f"{hs} handshake(s) while the chain was disabled")
        if w[W_T_DATA] != 0:
            faults.append(f"DATA read 0x{w[W_T_DATA]:08x}, expected 0")
        if irq & (IRQ_AXI_SLVERR | IRQ_DRBG_ERR) != IRQ_AXI_SLVERR | IRQ_DRBG_ERR or (
            irq & IRQ_AXI_DECERR
        ):
            faults.append(
                f"IRQ_STATUS=0x{irq:08x} ({irq_names(irq)}), expected AXI_SLVERR|DRBG_ERR"
            )
        got = {
            n: field("STATUS_REG", n, st)
            for n in ("TIMEOUT_ERR", "STREAM_ERR", "COUNT_BAD", "COUNT_GOOD")
        }
        if got != {"TIMEOUT_ERR": 1, "STREAM_ERR": 0, "COUNT_BAD": 1, "COUNT_GOOD": 0}:
            faults.append(f"STATUS=0x{st:08x} ({status_str(st)})")
        assert not faults, (
            "CHK-SMP-TIMEOUT FAIL: architecture.adoc times an active read out after exactly "
            "CFG.TIMEOUT cycles with SLVERR, zero data, TIMEOUT_ERR, COUNT_BAD+1 and the "
            "DRBG error pulse: " + "; ".join(faults)
        )
        self.logger.info(
            "CHK-SMP-TIMEOUT PASS: before the read BOOT_STATUS=0x%08x (first boot), "
            "STATUS=0x%08x == RDL reset 0x%08x, IRQ_STATUS=0x%08x after the clear; "
            "CFG=0x%08x; TREADY high %d cycles (TIMEOUT=%d) from "
            "cycle %d, 0 handshakes, X/Z cycles=%d; DATA=0x%08x; IRQ_STATUS=0x%08x (%s); "
            "STATUS=0x%08x (%s)",
            w[W_T_BOOT],
            w[W_T_STATUS_PRE],
            STATUS_RESET,
            w[W_T_CLEAN],
            w[W_T_CFG],
            mon.runs[0][1],
            TIMEOUT_CYCLES,
            mon.runs[0][0],
            xz,
            w[W_T_DATA],
            irq,
            irq_names(irq),
            st,
            status_str(st),
        )

    def _check_no_timeout(self, w: dict[int, int], mon: SepKmTreadyMonitor) -> None:
        marker = self.rd(cocotb.top.km_sram_word0_o)
        xz = mon.take_xz()
        faults = []
        if xz:
            faults.append(f"{xz} cycle(s) with TREADY, TVALID or the KM warm reset X/Z")
        if w[W_R_CFG] != 0:
            faults.append(f"CFG read 0x{w[W_R_CFG]:08x} after the image wrote 0")
        if len(mon.runs) < 2 or not mon.high or mon.runs[1][1] < _HOLD_CYCLES:
            held = mon.runs[1][1] if len(mon.runs) >= 2 else 0
            faults.append(
                f"TREADY held {held} cycles (still high={mon.high}), expected >= {_HOLD_CYCLES}"
            )
        elif mon.runs[1][2]:
            faults.append(f"{mon.runs[1][2]} handshake(s) while the chain was disabled")
        if marker != MK_BLOCK:
            faults.append(f"KM SRAM word0=0x{marker:08x}: the read completed")
        assert not faults, (
            "CHK-SMP-NO-TIMEOUT FAIL: CFG.TIMEOUT=0 disables the timeout, so the read "
            "must stay in ST_REQUEST: " + "; ".join(faults)
        )
        self.logger.info(
            "CHK-SMP-NO-TIMEOUT PASS: CFG=0x%08x; TREADY held %d cycles (>= %d, the "
            "CFG.TIMEOUT span %d plus four reset budgets) with 0 handshakes, X/Z cycles=%d; "
            "KM SRAM word0=0x%08x (read pending)",
            w[W_R_CFG],
            mon.runs[1][1],
            _HOLD_CYCLES,
            _TIMEOUT_SPAN,
            xz,
            marker,
        )

    def _check_warm_reset(self, w: dict[int, int]) -> None:
        before = w[W_R_STATUS]
        pre = []
        if (
            field("STATUS_REG", "TIMEOUT_ERR", before) != 1
            or field("STATUS_REG", "COUNT_BAD", before) != 1
        ):
            pre.append(f"STATUS=0x{before:08x} ({status_str(before)}) before the reset")
        assert not pre, (
            "CHK-SMP-WARM-RESET FAIL (precondition): the error state the reset must "
            "clear was not set: " + "; ".join(pre)
        )
        faults = []
        if not w[W_W_BOOT] & COLD_BOOT_DONE:
            faults.append(f"BOOT_STATUS=0x{w[W_W_BOOT]:08x}: not the warm path")
        if w[W_W_CFG] != CFG_RESET:
            faults.append(f"CFG=0x{w[W_W_CFG]:08x}, expected the RDL reset 0x{CFG_RESET:08x}")
        if w[W_W_STATUS] != STATUS_RESET:
            faults.append(
                f"STATUS=0x{w[W_W_STATUS]:08x} ({status_str(w[W_W_STATUS])}), expected the "
                f"RDL reset 0x{STATUS_RESET:08x}"
            )
        if w[W_W_IRQ] & IRQ_WATCHED:
            faults.append(f"IRQ_STATUS=0x{w[W_W_IRQ]:08x} ({irq_names(w[W_W_IRQ])})")
        assert not faults, (
            "CHK-SMP-WARM-RESET FAIL: a warm KM reset restores sampler configuration, "
            "counters and error bits: " + "; ".join(faults)
        )
        self.logger.info(
            "CHK-SMP-WARM-RESET PASS: BOOT_STATUS=0x%08x; CFG 0x%08x -> 0x%08x; "
            "STATUS 0x%08x (%s) -> 0x%08x; IRQ_STATUS=0x%08x",
            w[W_W_BOOT],
            w[W_R_CFG],
            w[W_W_CFG],
            before,
            status_str(before),
            w[W_W_STATUS],
            w[W_W_IRQ],
        )

    def _check_control(self, w: dict[int, int], mon: SepKmTreadyMonitor) -> None:
        want_cfg = cfg_value(TIMEOUT=TIMEOUT_CYCLES, PREFETCH=0)
        delivered = self.drbg_sb.km_words()
        pre = []
        if w[W_P_CFG] != want_cfg:
            pre.append(f"CFG read 0x{w[W_P_CFG]:08x} after the image wrote 0x{want_cfg:08x}")
        if not field("STATUS_REG", "DRBG_READY", w[W_P_STATUS_PRE]):
            pre.append(f"STATUS=0x{w[W_P_STATUS_PRE]:08x} before the read")
        if w[W_P_CLEAN] & IRQ_WATCHED:
            pre.append(f"IRQ_STATUS=0x{w[W_P_CLEAN]:08x} after the clear")
        assert not pre, "CHK-SMP-CONTROL FAIL (precondition): " + "; ".join(pre)

        st = w[W_P_STATUS]
        xz = mon.take_xz()
        faults = []
        if xz:
            faults.append(f"{xz} cycle(s) with TREADY, TVALID or the KM warm reset X/Z")
        if len(mon.runs) != 3:
            faults.append(f"{len(mon.runs)} TREADY runs, expected 3 (timeout, pending, control)")
        else:
            _, length, hs = mon.runs[2]
            if hs != 1 or length >= TIMEOUT_CYCLES:
                faults.append(f"TREADY high {length} cycles with {hs} handshake(s)")
        if not delivered or w[W_P_DATA] != delivered[0]:
            faults.append(
                f"DATA=0x{w[W_P_DATA]:08x}, KM AXI-Stream words {[hex(x) for x in delivered[:2]]}"
            )
        if w[W_P_IRQ] & IRQ_WATCHED:
            faults.append(f"IRQ_STATUS=0x{w[W_P_IRQ]:08x} ({irq_names(w[W_P_IRQ])})")
        got = {
            n: field("STATUS_REG", n, st)
            for n in ("TIMEOUT_ERR", "STREAM_ERR", "COUNT_BAD", "COUNT_GOOD")
        }
        if got != {"TIMEOUT_ERR": 0, "STREAM_ERR": 0, "COUNT_BAD": 0, "COUNT_GOOD": 1}:
            faults.append(f"STATUS=0x{st:08x} ({status_str(st)})")
        assert not faults, (
            "CHK-SMP-CONTROL FAIL: with a beat waiting the same budget must complete "
            "the read through ST_RESPOND: " + "; ".join(faults)
        )
        self.logger.info(
            "CHK-SMP-CONTROL PASS: CFG=0x%08x, DRBG_READY=1; TREADY high %d cycle(s), "
            "1 handshake, X/Z cycles=%d; DATA=0x%08x == KM AXI-Stream word; "
            "IRQ_STATUS=0x%08x; STATUS=0x%08x (%s)",
            w[W_P_CFG],
            mon.runs[2][1],
            xz,
            w[W_P_DATA],
            w[W_P_IRQ],
            st,
            status_str(st),
        )
