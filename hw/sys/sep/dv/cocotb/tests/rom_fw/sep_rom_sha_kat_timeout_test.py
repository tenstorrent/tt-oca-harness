# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An SHA-256 engine that never completes the known-answer hash halts the ROM with 0xF002.

rom.adoc SEP-ROM-CPU-090: "The ROM shall self-test the SHA-256 engine against a known-answer
vector (FIPS 180-4 `"abc"` digest) before any security decision consumes a hash result. A
mismatch or engine timeout is fatal (`ROM_ERR_CRYPTO_SELFTEST_FAILED`, `0xF002`)."
rom.adoc, bounded waits: "The remaining waits are bounded too and fail through their callers'
error paths: [...] the HMAC completion wait".

The boot takes the SMC-SRAM manifest path. At the reset stub's RUNTIME_INIT_OK store, before
[S14], the leaf raises `hmac_fifo_drain_stall_i`, so the engine takes no message word, and
through the ROM bit-flip hook sets the poll bound that the HMAC completion wait loads to
STALL_BOUND (DV shortcut, see the Known Limitations of SEP_ROM_VPLAN.adoc). The self-test hash
is the first hash of the boot, so it is the only wait that runs under that bound. The stall is
held through the halt window. Afterwards the debug module's system-bus master reads
INTR_STATE, the leaf drops the stall, and reads INTR_STATE again.

* CHK-STALL-HELD: the stall rises before CRYPTO_INIT_CHECK, the self-test's first write to the
  message FIFO retires after CRYPTO_INIT_CHECK with the stall at 1, and the stall does not drop
  before the end of the halt window.
* CHK-NO-COMPLETION: every INTR_STATE read of the completion wait after CRYPTO_INIT_CHECK has
  hmac_done clear and every STATUS read has hmac_idle clear, either of which would end the
  wait, and the system-bus read of INTR_STATE after the halt window, with no bus error, has
  hmac_done clear. hmac_done is sticky until software writes 1 to it, which the ROM does only
  after a wait has read it set, so no completion happened in that span.
* CTRL-COMPLETION-TAP-LIVE: after the stall drops, the system-bus read of INTR_STATE, with no
  bus error, has hmac_done set, so the tap sees the engine complete the held hash.
* OBS-WAIT-BOUND: the bound the loaded image and the hook leave in effect.
* OBS-HMAC-FIFO-TIMEOUT: the HMAC_FIFO_TIMEOUT words after CRYPTO_INIT_CHECK. tbl:stage_trace
  lists the word for any stalled hash, while the bounded-wait table gives it for the
  message-FIFO room wait only.
* The fatal outcome of sep_rom_fatal_code_base with code 0xF002, measured from
  CRYPTO_INIT_CHECK; bl0_state.error_code is graded when a BL0_STATE_INIT word precedes that
  point, and logged as OBS otherwise.

Not graded: the KAT input and its order, whether the stall reports HMAC_FIFO_TIMEOUT, and the
value of the HMAC completion bound, which no ROM document gives.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_jtag_dmi import (
    DM_DMCONTROL,
    DMCONTROL_DMACTIVE,
    IR_DMI,
    IR_WIDTH,
    PIN_MAP,
    SepJtagDmi,
)
from ocah_jtag_vip import OcahJtagMasterDriver
from rom_fw.sep_rom_fatal_code_base import (
    HALT_WINDOW,
    HMAC_DONE,
    HMAC_INTR_STATE,
    ITEM5_AFTER_S10,
    first_msg_t,
    hx,
    log_fifo_timeout,
    ps,
    rom_read32,
    sep_rom_fatal_code_base,
    wait_bound,
)

STALL_BOUND = 0x400
# Cycles from the stall release to the second system-bus read; one SHA-256 block takes far less.
RELEASE_CYCLES = 2_000
_TCK_CLKS = 4
_TRST_TCK = 4
_SB_BUSY_READS = 1024


@pyuvm.test()
class sep_rom_sha_kat_timeout_test(sep_rom_fatal_code_base):
    code = 0xF002
    item5 = ITEM5_AFTER_S10
    max_run_cycles = 1_400_000

    def extra_watch(self) -> set[int]:
        return {self.sites.init_ok}

    def done(self, obs) -> bool:
        return obs.window_done() and hasattr(self, "released")

    async def inject(self, obs) -> None:
        await self.wait_hit(obs, self.sites.init_ok)
        await self.set_stall(1)
        await self.patch(self.bound_edits(STALL_BOUND))
        w = self.wait
        self.bound = wait_bound(rom_read32(w.bound_lui), rom_read32(w.bound_addi))
        while not obs.window_done():
            await RisingEdge(cocotb.top.clk_i)
        self.held = await self.read_intr_state()
        await self.set_stall(0)
        await ClockCycles(cocotb.top.clk_i, RELEASE_CYCLES)
        self.released = await self.read_intr_state()

    async def read_intr_state(self) -> tuple[int, int | None, int | None, str]:
        """(time, INTR_STATE, sberr, error) read by the debug module's system-bus master."""
        dut = cocotb.top
        tap = OcahJtagMasterDriver(
            dut,
            name="sep_core_tap",
            tck_period_ns=int(round(_TCK_CLKS * self.cfg.sys_clk_period_ns * 1000)),
            ir_width=IR_WIDTH,
            tap_type="dtm",
            signal_map=dict(PIN_MAP),
            time_unit="ps",
        )
        dmi = SepJtagDmi(tap, dut=dut, log=self.logger, busy_bound=_SB_BUSY_READS)
        value = sberr = None
        error = "none"
        dut.dmi_core_enable_i.value = 1
        dmi.take_pins()
        try:
            await dmi.trst_pulse(tck_cycles=_TRST_TCK)
            await tap.goto_state("RUN_TEST_IDLE")
            await tap.shift_ir(IR_DMI, IR_WIDTH, back_to_rti=True)
            await dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
            value, sberr = await dmi.sba_read(HMAC_INTR_STATE, size=4)
        # A failed debug path fails the check that reads it instead of skipping the grade.
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            dmi.release_pins()
            dut.dmi_core_enable_i.value = 0
        return int(get_sim_time("ps")), value, sberr, error

    def grade(self, obs, chk) -> None:
        start_t = first_msg_t(obs.status, "CRYPTO_INIT_CHECK")
        store = obs.tail[0] if obs.tail else None
        end_t = store.t_ps + HALT_WINDOW * obs.clk_ps if store else None
        rises = [t for t, v in self.stall_log if v == 1]
        writes = self.fifo_writes(obs, start_t) if start_t is not None else []
        first = writes[0].t_ps if writes else None
        drops = self.stall_drops(rises[0], end_t) if rises and end_t is not None else []
        chk.ok(
            "STALL-HELD",
            bool(rises)
            and start_t is not None
            and rises[0] < start_t
            and first is not None
            and self.stall_level_at(first) == 1
            and end_t is not None
            and not drops,
            raised_ps=ps(rises[0] if rises else None),
            crypto_init_check_ps=ps(start_t),
            first_fifo_write_ps=ps(first),
            window_end_ps=ps(end_t),
            drops_in_span=[ps(t) for t in drops],
        )

        reads = self.wait_reads(obs, start_t) if start_t is not None else []
        held_t, held, held_err, held_exc = getattr(self, "held", (None, None, None, "not run"))
        chk.ok(
            "NO-COMPLETION",
            bool(reads)
            and all(v is not None and not v & bit for _, v, bit in reads)
            and held_t is not None
            and end_t is not None
            and held_t >= end_t
            and held_err == 0
            and held is not None
            and not held & HMAC_DONE,
            rom_wait_reads=len(reads),
            rom_ending_reads=sum(1 for _, v, bit in reads if v is None or v & bit),
            sba_ps=ps(held_t),
            sba_intr_state=hx(held),
            sba_sberr=held_err,
            sba_error=held_exc,
        )
        rel_t, rel, rel_err, rel_exc = getattr(self, "released", (None, None, None, "not run"))
        chk.ctrl(
            "COMPLETION-TAP-LIVE",
            rel_err == 0 and rel is not None and bool(rel & HMAC_DONE),
            release_ps=ps(next(iter(self.stall_drops(rises[0])), None) if rises else None),
            sba_ps=ps(rel_t),
            sba_intr_state=hx(rel),
            sba_sberr=rel_err,
            sba_error=rel_exc,
        )
        chk.obs(
            "WAIT-BOUND",
            image=hx(self.wait.bound),
            in_effect=hx(getattr(self, "bound", None)),
        )
        log_fifo_timeout(chk, obs.status, start_t)
        self.grade_fatal(obs, chk, start_t)
