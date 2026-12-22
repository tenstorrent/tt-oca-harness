# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Self-tests of the fatal-outcome and DEMOTE grading in sep_rom_fatal_code_base, and of the
signature leaf's refusal grading, on synthetic records.

Each defect case expects one check to fail, and fails itself when that check's line is gone.

Run from the repository root:
    python3 -m unittest hw/sys/sep/dv/cocotb/tests/rom_fw/test_sep_rom_fatal_code_base.py
"""

from __future__ import annotations

import dataclasses
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SEP_DV = _HERE.parents[3]
_REPO = _HERE.parents[7]
for _p in (
    _SEP_DV / "cocotb",
    _SEP_DV / "cocotb" / "env",
    _SEP_DV / "cocotb" / "tests",
    _REPO / "hw" / "common" / "dv" / "vip",
    _REPO / "hw" / "ip" / "entropy_source" / "dv" / "cocotb",
):
    sys.path.insert(0, str(_p))

from env import sep_manifest_mutate as mm  # noqa: E402
from env import sep_rv32_asm as asm  # noqa: E402
from env.sep_rom_observer import Retire  # noqa: E402
from env.sep_rv32_trace_decode import CSR_PMPCFG0, INSN_MRET  # noqa: E402
from rom_fw import sep_rom_demotion_unvalidated_signature_test as sig  # noqa: E402
from rom_fw import sep_rom_fatal_code_base as fb  # noqa: E402
from sep_base_test import sep_base_test  # noqa: E402

CODE = 0xB001
FAULT_T = 1_000_000
CLK_PS = 1250
PARK = 0x1004_04F4
INSN_SW = asm.sw(asm.A5, asm.A4, 0)
INSN_J_BACK = asm.jal(asm.ZERO, -4)
INSN_NOP = asm.addi(asm.ZERO, asm.ZERO, 0)


def retire(cycle: int, pc: int, insn: int, **kw) -> Retire:
    return Retire(cycle, cycle * CLK_PS, pc, insn, False, 0, False, None, **kw)


def park(start: int, wfi: int = fb.INSN_WFI) -> list[Retire]:
    """The verdict store, then the wfi; j loop every 100 cycles through the window and past it."""
    tail = [retire(start, PARK - 4, INSN_SW, mem_addr=fb.SCRATCH_VERDICT, mem_data=fb.VERDICT_FAIL)]
    for k, c in enumerate(range(start + 1, start + fb.HALT_WINDOW + 200, 50)):
        tail.append(retire(c, PARK + 4 * (k % 2), wfi if k % 2 == 0 else INSN_J_BACK))
    return tail


class Chk:
    """Records each check's verdict by name, and each OBS line's fields by name."""

    def __init__(self) -> None:
        self.results: dict[str, bool] = {}
        self.observed: dict[str, dict] = {}

    def ok(self, name: str, cond, **_fields) -> None:
        self.results[name] = bool(cond)

    ctrl = ok

    def obs(self, name: str, **fields) -> None:
        self.observed[name] = fields

    def info(self, name: str, **_fields) -> None:
        pass


def healthy() -> tuple[fb.FatalRecord, fb.Item4Record]:
    start = FAULT_T // CLK_PS + 2000
    tail = park(start)
    t_store = tail[0].t_ps
    statuses = (
        (100, fb.status_word(fb.DEBUG, "BL0_STATE_INIT")),
        (200, fb.status_word(fb.DEBUG, "RUNTIME_INIT_OK")),
        (300, fb.status_word(fb.ERROR, fb.SRI)),
        (t_store - 5000, fb.fatal_word(CODE)),
    )
    rec = fb.FatalRecord(
        fault_t=FAULT_T,
        statuses=statuses,
        verdicts=((0, 0), (t_store + 2 * CLK_PS, fb.VERDICT_FAIL)),
        console=((50, "BOOT"),),
        tail=tuple(tail),
        clk_ps=CLK_PS,
        last_cycle=start + fb.HALT_WINDOW + 200,
        error_code=CODE,
    )
    item4 = fb.Item4Record(
        outside=(),
        system=(retire(10, fb.ROM_BASE + 0x100, asm.csrw(CSR_PMPCFG0, asm.T0)),),
        resets=(retire(1, fb.RESET_ENTRY, INSN_NOP),),
        park=tuple(tail),
    )
    return rec, item4


def grade(rec, item4, *, allowed=(fb.SRI,), item5=fb.ITEM5_ALWAYS, window=None) -> Chk:
    chk = Chk()
    fb.grade_fatal(
        chk,
        rec,
        code=CODE,
        allowed=allowed,
        item5=item5,
        window=fb.window_of(rec) if window is None else window,
        item4=item4,
    )
    return chk


def after(rec: fb.FatalRecord, cycles: int) -> int:
    return rec.tail[0].cycle + cycles


class HealthyRecordTest(unittest.TestCase):
    def test_every_check_passes(self) -> None:
        rec, item4 = healthy()
        chk = grade(rec, item4)
        self.assertTrue(chk.results, "no check ran")
        self.assertEqual([n for n, ok in chk.results.items() if not ok], [])
        self.assertIn("FATAL-ERROR-CODE", chk.results)

    def test_lagged_fatal_word_and_line_before_verdict_change(self) -> None:
        rec, item4 = healthy()
        t_store = rec.tail[0].t_ps
        statuses = rec.statuses[:-1] + ((t_store + 8 * CLK_PS, fb.fatal_word(CODE)),)
        verdicts = ((0, 0), (t_store + 30 * CLK_PS, fb.VERDICT_FAIL))
        console = rec.console + ((t_store + 20 * CLK_PS, "ROM_ERR"),)
        lagged = dataclasses.replace(rec, statuses=statuses, verdicts=verdicts, console=console)
        self.assertTrue(grade(lagged, item4).results["FATAL-HALT"])

    def test_window_ends_after_halt_window_cycles(self) -> None:
        rec, _ = healthy()
        window = fb.window_of(rec)
        self.assertTrue(window)
        self.assertTrue(all(r.cycle - rec.tail[0].cycle <= fb.HALT_WINDOW for r in window))
        self.assertLess(len(window), len(rec.tail) - 1)


class ObserverTest(unittest.TestCase):
    def test_base_observer_arguments_build_the_observer(self) -> None:
        kwargs = fb.sep_rom_fatal_code_base.observer_kwargs
        obs = fb.FatalObserver(None, set(), sample={}, **kwargs)
        self.assertEqual(obs.watched, {fb.STALL_PORT: []})


class HmacWaitTest(unittest.TestCase):
    def test_idle_read_ends_the_wait(self) -> None:
        reads = [(100, 0, fb.HMAC_DONE), (110, fb.HMAC_IDLE, fb.HMAC_IDLE)]
        self.assertEqual(fb.wait_ends(reads, 50, None), [110])

    def test_done_read_ends_the_wait(self) -> None:
        reads = [(100, fb.HMAC_DONE, fb.HMAC_DONE), (110, 0, fb.HMAC_IDLE)]
        self.assertEqual(fb.wait_ends(reads, 50, None), [100])

    def test_each_read_is_judged_by_its_own_bit(self) -> None:
        reads = [(100, 0x1, 0x2), (110, 0x2, 0x2)]
        self.assertEqual(fb.wait_ends(reads, 50, None), [110])

    def test_wait_reads_take_both_registers(self) -> None:
        wait = fb.HmacWait(0, 0x10, 13, 0x20, 14, 0, 0, 15, 0)
        samples = [
            (retire(10, 0x10, INSN_NOP), {13: 0}),
            (retire(11, 0x20, INSN_NOP), {14: fb.HMAC_IDLE}),
            (retire(12, 0x30, INSN_NOP), {13: 1}),
        ]
        reads = fb.sep_rom_fatal_code_base.wait_reads(
            types.SimpleNamespace(wait=wait), types.SimpleNamespace(samples=samples), 0
        )
        self.assertEqual(
            reads,
            [(10 * CLK_PS, 0, fb.HMAC_DONE), (11 * CLK_PS, fb.HMAC_IDLE, fb.HMAC_IDLE)],
        )

    def test_busy_or_unread_or_outside_reads_do_not(self) -> None:
        reads = [
            (40, fb.HMAC_DONE, fb.HMAC_DONE),
            (100, 0, fb.HMAC_DONE),
            (110, 0, fb.HMAC_IDLE),
            (120, None, fb.HMAC_IDLE),
            (200, fb.HMAC_IDLE, fb.HMAC_IDLE),
        ]
        self.assertEqual(fb.wait_ends(reads, 50, 200), [])

    def test_fifo_timeout_words_after_the_bound_are_counted(self) -> None:
        chk = Chk()
        word = fb.status_word(fb.WARN, "HMAC_FIFO_TIMEOUT")
        statuses = ((40, word), (100, word), (120, fb.status_word(fb.DEBUG, "RUNTIME_INIT_OK")))
        fb.log_fifo_timeout(chk, statuses, 50)
        self.assertEqual(chk.observed["HMAC-FIFO-TIMEOUT"]["count"], 1)

    def test_no_fifo_timeout_word_after_the_bound_counts_zero(self) -> None:
        chk = Chk()
        statuses = (
            (40, fb.status_word(fb.WARN, "HMAC_FIFO_TIMEOUT")),
            (100, fb.status_word(fb.DEBUG, "RUNTIME_INIT_OK")),
        )
        fb.log_fifo_timeout(chk, statuses, 50)
        self.assertEqual(chk.observed["HMAC-FIFO-TIMEOUT"]["count"], 0)


OPEN = (0b10, 0, 0b10, 0)
CLOSED = (0b10, 1, 0b10, 0)
UNKNOWN = ("1x", 0, 0b10, 0)
PROBES = (
    "lcc_demote_state_1_probe_o",
    "lcc_demote_lock_1_probe_o",
    "lcc_demote_state_2_probe_o",
    "lcc_demote_lock_2_probe_o",
)


class DemoteMonitorTest(unittest.TestCase):
    """DEMOTE probe values read through the bench's rd; an "x" bit makes that read raise."""

    def grade(self, samples) -> Chk:
        top = types.SimpleNamespace(**{n: types.SimpleNamespace(value=0) for n in PROBES})
        mon = fb.DemoteMonitor(sep_base_test)
        with mock.patch.object(fb.cocotb, "top", top, create=True):
            for k, sample in enumerate(samples):
                for name, value in zip(PROBES, sample):
                    getattr(top, name).value = value
                mon.record(100 * (k + 1))
        chk = Chk()
        fb.grade_demote(chk, mon)
        return chk

    def test_known_samples_pass(self) -> None:
        chk = self.grade([OPEN, OPEN, CLOSED])
        self.assertEqual([n for n, ok in chk.results.items() if not ok], [])
        self.assertIn("NO-DEMOTION", chk.results)

    def test_unknown_sample_after_start_fails_no_demotion(self) -> None:
        self.assertFalse(self.grade([OPEN, UNKNOWN, CLOSED]).results["NO-DEMOTION"])


class SignatureRefusalTest(unittest.TestCase):
    """The signature leaf's refusal grading on a refused primary and a booting backup."""

    def grade(self, backup: tuple[str, ...]) -> Chk:
        leaf = sig.sep_rom_demotion_unvalidated_signature_test
        code = sig.VALIDATION_VERDICT | mm.oca_result(leaf.refusal_result)
        attempts = [
            [
                (100, fb.status_word(fb.DEBUG, n))
                for n in ("MANIFEST_LOAD_START", "CHECK_MANIFEST_HASH")
            ],
            [
                (200 + k, fb.status_word(fb.DEBUG, n))
                for k, n in enumerate(("MANIFEST_LOAD_START", *backup))
            ],
        ]
        obs = types.SimpleNamespace(console=[(150, f"MANIFEST_ERR=0x{code:08x}")])
        chk = Chk()
        leaf.grade_refusal(
            types.SimpleNamespace(refusal_result=leaf.refusal_result), obs, chk, attempts
        )
        return chk

    def test_backup_lock_word_passes(self) -> None:
        chk = self.grade(("MANIFEST_VALIDATED", "FUSE_SECRETS_LOCK"))
        self.assertEqual([n for n, ok in chk.results.items() if not ok], [])
        self.assertIn("LOCK-TAP-LIVE", chk.results)

    def test_backup_without_lock_word_fails_the_tap_control(self) -> None:
        chk = self.grade(("MANIFEST_VALIDATED",))
        self.assertTrue(chk.results["REFUSED-BEFORE-LOCK"])
        self.assertFalse(chk.results["LOCK-TAP-LIVE"])


class DefectRecordTest(unittest.TestCase):
    def assertFails(self, chk: Chk, name: str) -> None:
        self.assertIn(name, chk.results, f"{name} was not graded")
        self.assertFalse(chk.results[name], f"{name} passed a record with its defect")

    def test_wrong_code(self) -> None:
        rec, item4 = healthy()
        statuses = rec.statuses[:-1] + ((rec.statuses[-1][0], fb.fatal_word(CODE ^ 0x2)),)
        self.assertFails(grade(dataclasses.replace(rec, statuses=statuses), item4), "FATAL-STATUS")

    def test_status_reporting_invalid_not_allowed(self) -> None:
        rec, item4 = healthy()
        self.assertFails(grade(rec, item4, allowed=()), "FATAL-ERROR-WORDS")

    def test_unlisted_error_word(self) -> None:
        rec, item4 = healthy()
        statuses = ((400, 0x0F01_0123),) + rec.statuses
        self.assertFails(
            grade(dataclasses.replace(rec, statuses=statuses), item4), "FATAL-ERROR-WORDS"
        )

    def test_wrong_verdict(self) -> None:
        rec, item4 = healthy()
        verdicts = ((0, 0), (rec.verdicts[-1][0], fb.VERDICT_FAIL ^ 1))
        self.assertFails(grade(dataclasses.replace(rec, verdicts=verdicts), item4), "FATAL-VERDICT")

    def test_fall_through(self) -> None:
        rec, item4 = healthy()
        c = after(rec, 400)
        tail = list(rec.tail[:3]) + [
            retire(c, 0x1004_0700, INSN_SW, mem_addr=fb.SCRATCH_STATUS, mem_data=0x0101_0043),
            retire(c + 1, 0x1004_0800, INSN_NOP),
        ]
        statuses = rec.statuses + ((c * CLK_PS + 3 * CLK_PS, 0x0101_0043),)
        console = rec.console + ((c * CLK_PS + 9 * CLK_PS, "NEXT_STAGE"),)
        broken = dataclasses.replace(rec, tail=tuple(tail), statuses=statuses, console=console)
        self.assertFails(grade(broken, item4), "FATAL-HALT")

    def test_silent_reset(self) -> None:
        rec, item4 = healthy()
        again = retire(after(rec, 300), fb.RESET_ENTRY, INSN_NOP)
        self.assertFails(
            grade(rec, dataclasses.replace(item4, resets=item4.resets + (again,))), "NO-RESET"
        )

    def test_pmp_write_after_fault(self) -> None:
        rec, item4 = healthy()
        write = retire(after(rec, 310), fb.ROM_BASE + 0x100, asm.csrw(CSR_PMPCFG0, asm.T0))
        self.assertFails(
            grade(rec, dataclasses.replace(item4, system=item4.system + (write,))), "NO-PMP-WRITE"
        )

    def test_park_without_wfi(self) -> None:
        rec, item4 = healthy()
        tail = tuple(park(rec.tail[0].cycle, wfi=INSN_NOP))
        broken = dataclasses.replace(rec, tail=tail)
        self.assertFails(grade(broken, dataclasses.replace(item4, park=tail)), "FATAL-WFI")

    def test_handoff_after_fault(self) -> None:
        rec, item4 = healthy()
        c = after(rec, 500)
        broken = dataclasses.replace(
            item4,
            outside=(retire(c + 1, 0xC000_0000, INSN_NOP),),
            system=item4.system + (retire(c, fb.ROM_BASE + 0x40, INSN_MRET),),
        )
        self.assertFails(grade(rec, broken), "NO-HANDOFF")

    def test_handoff_after_a_full_outside_record(self) -> None:
        rec, item4 = healthy()
        obs = fb.FatalObserver(None, set(), **fb.sep_rom_fatal_code_base.observer_kwargs)
        for k in range(fb.OUTSIDE_CAP):
            obs.record(100 + k, 0xC000_0000 + 4 * k, INSN_NOP, False, 0, False)
        obs.record(after(rec, 500) * CLK_PS, 0xC000_0100, INSN_NOP, False, 0, False)
        broken = dataclasses.replace(item4, outside=tuple(obs.outside))
        self.assertFails(grade(rec, broken), "NO-HANDOFF")

    def test_status_change_after_verdict_change(self) -> None:
        rec, item4 = healthy()
        t_verdict = rec.verdicts[-1][0]
        statuses = rec.statuses + ((t_verdict + 100 * CLK_PS, 0x0101_0043),)
        broken = dataclasses.replace(rec, statuses=statuses)
        self.assertFails(grade(broken, item4), "FATAL-HALT")

    def test_missing_error_code(self) -> None:
        rec, item4 = healthy()
        self.assertFails(grade(dataclasses.replace(rec, error_code=0), item4), "FATAL-ERROR-CODE")

    def test_empty_window(self) -> None:
        rec, item4 = healthy()
        self.assertFails(grade(rec, item4, window=[]), "HALT-WINDOW-LIVE")

    def test_empty_item4_record(self) -> None:
        rec, _ = healthy()
        self.assertFails(grade(rec, fb.EMPTY_ITEM4), "ITEM4-RECORD-LIVE")

    def test_cpu090_gate_opens_after_s10(self) -> None:
        rec, item4 = healthy()
        chk = grade(dataclasses.replace(rec, error_code=0), item4, item5=fb.ITEM5_AFTER_S10)
        self.assertFails(chk, "FATAL-ERROR-CODE")
        self.assertNotIn("FATAL-ERROR-CODE", chk.observed)

    def test_cpu090_without_s10_logs_obs(self) -> None:
        rec, item4 = healthy()
        statuses = tuple((t, w) for t, w in rec.statuses if not fb.is_msg(w, "BL0_STATE_INIT")) + (
            (FAULT_T + 10, fb.status_word(fb.DEBUG, "BL0_STATE_INIT")),
        )
        statuses = tuple(sorted(statuses))
        chk = grade(
            dataclasses.replace(rec, statuses=statuses, error_code=0),
            item4,
            item5=fb.ITEM5_AFTER_S10,
        )
        self.assertIn("FATAL-ERROR-CODE", chk.observed)
        self.assertNotIn("FATAL-ERROR-CODE", chk.results)


if __name__ == "__main__":
    unittest.main()
