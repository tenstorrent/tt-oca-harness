# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Cycle-by-cycle watch of FEAT_CTRL.sep_debug, placed against the ROM console.

``feat_ctrl.sep_debug`` bypasses the SEP inbound filter (``sep.sv`` drives
``inbound_filter_skip_i`` from it). On a PROD part it must read 0 from reset until the
ROM has verified the manifest; the ROM may raise it only through its own [S25] DEMOTE_1
write, which ``rom_main.c`` issues after ``MANIFEST_OK`` and the fuse-secret lock and
announces with ``DEMOTE_LOCKED``.

The mixin samples ``lcc_feat_ctrl_probe_o`` bit 0 on every clock and records each change
with the number of console lines decoded so far. It keeps its own console copy, decoded
from the same register as the base test's, so the order of a change and a marker is known
to the line. Samples before reset reads known are skipped.
"""

from __future__ import annotations

import logging

import cocotb
from cocotb.triggers import RisingEdge
from env.sep_rom_console import rom_console_task

_SEP_DEBUG_BIT = 0x1
_MANIFEST_OK = "MANIFEST_OK"
_DEMOTE_LOCKED = "DEMOTE_LOCKED"


class _sep_debug_watch_mixin:
    """Require sep_debug=0 through manifest verification; optionally allow the [S25] rise."""

    # True when the verified manifest asks for a BL1 demotion, which raises sep_debug at
    # the [S25] DEMOTE_1 write.
    sep_debug_rises = False

    async def run_scenario(self) -> None:
        dut = cocotb.top
        self._sd_console: list[str] = []
        self._sd_changes: list[tuple[int, int]] = []
        quiet = logging.getLogger("sep_debug_watch.console")
        quiet.setLevel(logging.WARNING)
        cocotb.start_soon(rom_console_task(quiet, sink=self._sd_console))
        cocotb.start_soon(self._sep_debug_monitor(dut))
        await super().run_scenario()
        self._check_sep_debug()

    async def _sep_debug_monitor(self, dut) -> None:
        prev = None
        try:
            while True:
                await RisingEdge(dut.clk_i)
                try:
                    cur = self.rd(dut.lcc_feat_ctrl_probe_o) & _SEP_DEBUG_BIT
                except Exception:  # noqa: BLE001 - X before reset is not a sample
                    continue
                if cur != prev:
                    self._sd_changes.append((len(self._sd_console), cur))
                    prev = cur
        except Exception:  # noqa: BLE001 - end of sim tears down the clock
            return

    def _check_sep_debug(self) -> None:
        console = self._sd_console
        changes = self._sd_changes

        def index_of(marker: str) -> int:
            return next((i for i, line in enumerate(console) if marker in line), -1)

        assert changes, "FEAT_CTRL.sep_debug was never sampled with a known value"
        assert changes[0][1] == 0, (
            f"FEAT_CTRL.sep_debug read 1 from its first known sample, before the ROM "
            f"printed anything: the inbound filter is bypassed out of reset. "
            f"Changes (console lines decoded, value): {changes}"
        )
        i_ok = index_of(_MANIFEST_OK)
        assert i_ok >= 0, f"ROM never printed {_MANIFEST_OK}. Console: {console}"

        # A change recorded with n lines decoded happened after line n-1 and before
        # line n, so "after MANIFEST_OK" is n > i_ok.
        early = [(n, v) for n, v in changes[1:] if n <= i_ok]
        assert not early, (
            f"FEAT_CTRL.sep_debug changed before {_MANIFEST_OK} (console line {i_ok}): "
            f"{early}. The inbound filter was bypassed while the ROM staged or verified "
            f"the manifest"
        )
        self.logger.info(
            "CHK-SEP-DEBUG-VERIFY PASS: sep_debug=0 from its first sample through %s "
            "(console line %d)",
            _MANIFEST_OK,
            i_ok,
        )

        rises = [n for n, v in changes[1:] if v == 1]
        if not self.sep_debug_rises:
            assert not rises, (
                f"FEAT_CTRL.sep_debug rose with no demotion requested, after console "
                f"lines {rises}. Changes: {changes}"
            )
            self.logger.info("CHK-SEP-DEBUG-NEVER PASS: sep_debug=0 for the whole run")
            return

        i_lock = index_of(_DEMOTE_LOCKED)
        assert i_lock > i_ok, (
            f"ROM did not print {_DEMOTE_LOCKED} after {_MANIFEST_OK}. Console: {console}"
        )
        assert len(rises) == 1 and changes[-1][1] == 1, (
            f"expected exactly one rise of sep_debug, held to the end, for the requested "
            f"BL1 demotion; changes: {changes}"
        )
        assert i_ok < rises[0] <= i_lock, (
            f"sep_debug rose after console line {rises[0]}, outside the [S25] DEMOTE_1 "
            f"write between {_MANIFEST_OK} (line {i_ok}) and {_DEMOTE_LOCKED} (line "
            f"{i_lock}). Console: {console}"
        )
        self.logger.info(
            "CHK-SEP-DEBUG-DEMOTE PASS: sep_debug rose once, between %s (line %d) and %s "
            "(line %d), and held",
            _MANIFEST_OK,
            i_ok,
            _DEMOTE_LOCKED,
            i_lock,
        )
