# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Self-tests for the credit rule of the passive watcher in smc_probe_liveness.py.

The watcher is driven by hand over a synthetic trace: no simulator runs. Each
step is one ``clk_smc_i`` rising edge on which the watcher samples the trace.
"""

from __future__ import annotations

import logging
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from env import smc_probe_liveness as liv  # noqa: E402

PROBE = "sync_irq"


class _Value:
    """A sampled level: 0, 1 or ``None`` for X."""

    def __init__(self, level: int | None) -> None:
        self.level = level

    @property
    def is_resolvable(self) -> bool:
        return self.level is not None

    def __int__(self) -> int:
        if self.level is None:
            raise ValueError("unresolvable")
        return self.level


class _Signal:
    def __init__(self, level: int | None = 0) -> None:
        self.value = _Value(level)

    def set(self, level: int | None) -> None:
        self.value = _Value(level)


class _Edge:
    """Stand-in for ``RisingEdge``: yields once, so one ``send`` is one edge."""

    def __init__(self, _clk) -> None:
        pass

    def __await__(self):
        yield


class WatcherCreditTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = (liv.RisingEdge, liv.get_sim_time, liv.cocotb)
        liv.RisingEdge = _Edge
        liv.get_sim_time = lambda unit="ns": 0
        liv.cocotb = SimpleNamespace(log=logging.getLogger("test_smc_probe_liveness"), top=None)
        liv.reset_probe_ledger()
        self.dut = SimpleNamespace(
            clk_smc_i=_Signal(), powergood_i=_Signal(0), rst_cold_ni=_Signal(0)
        )
        for probe in liv.WATCHED_PROBES:
            setattr(self.dut, liv.PROBE_SIGNALS[probe], _Signal(0))
        self.probe = getattr(self.dut, liv.PROBE_SIGNALS[PROBE])
        self.watcher = liv.watch_probe_liveness(self.dut)
        self.watcher.send(None)  # run to the first edge

    def tearDown(self) -> None:
        self.watcher.close()
        liv.RisingEdge, liv.get_sim_time, liv.cocotb = self._saved
        liv.reset_probe_ledger()

    def _edge(self, level: int | None, released: bool) -> None:
        """Present one sample to the watcher."""
        self.dut.powergood_i.set(1 if released else 0)
        self.dut.rst_cold_ni.set(1 if released else 0)
        self.probe.set(level)
        self.watcher.send(None)

    def test_one_seen_only_during_cold_reset_is_not_credited(self) -> None:
        for _ in range(4):
            self._edge(1, released=False)
        for _ in range(4):
            self._edge(0, released=True)
        self.assertFalse(liv.probe_alive(PROBE))

    def test_level_held_from_reset_through_release_is_not_credited(self) -> None:
        for _ in range(3):
            self._edge(1, released=False)
        for _ in range(5):
            self._edge(1, released=True)
        self.assertFalse(liv.probe_alive(PROBE))

    def test_unknown_then_one_after_release_is_not_credited(self) -> None:
        self._edge(None, released=True)
        self._edge(1, released=True)
        self.assertFalse(liv.probe_alive(PROBE))

    def test_zero_then_one_after_release_is_credited(self) -> None:
        self._edge(0, released=False)
        self._edge(0, released=True)
        self.assertFalse(liv.probe_alive(PROBE))
        self._edge(1, released=True)
        self.assertTrue(liv.probe_alive(PROBE))
        self.assertIn("after a 0 with the cold reset released", liv.probe_evidence(PROBE))

    def test_one_with_powergood_low_is_not_credited(self) -> None:
        self._edge(0, released=True)
        self.dut.powergood_i.set(0)
        self.probe.set(1)
        self.watcher.send(None)
        self.assertFalse(liv.probe_alive(PROBE))

    def test_a_later_cold_reset_asks_for_a_new_zero(self) -> None:
        self._edge(0, released=True)
        self._edge(1, released=False)
        self._edge(1, released=True)
        self.assertFalse(liv.probe_alive(PROBE))
        self._edge(0, released=True)
        self._edge(1, released=True)
        self.assertTrue(liv.probe_alive(PROBE))

    def test_other_probes_are_not_credited_by_this_one(self) -> None:
        self._edge(0, released=True)
        self._edge(1, released=True)
        self.assertEqual(sorted(liv.alive_probes()), [PROBE])


if __name__ == "__main__":
    unittest.main()
