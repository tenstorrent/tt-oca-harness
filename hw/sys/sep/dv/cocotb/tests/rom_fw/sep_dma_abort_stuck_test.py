# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A DMA abort that never drains must halt the ROM, not fail the slot.

When a staging transfer neither finishes nor errors, the ROM writes ``CONTROL.ABORT``.
The secure DMA clears ``STATUS.BUSY`` on the abort at once, but sets ``STATUS.ABORTED``
only when every host request it had granted has been answered. Until then a granted
write can still land, so the ROM must not move on to the next slot or reuse the staging
memory: a late beat could overwrite bytes staged after it.

``dma_host_rsp_stall_i`` withholds the DMA's host responses and leaves its requests
granted. It is raised at ``MANIFEST_PRIMARY`` and held for the rest of the run. The boot
takes the SMC-SRAM manifest path, whose first DMA transfer is the manifest read through
``dma_transfer()``. That transfer stalls, the ROM's bounded poll times out
(``DMA_TIMEOUT_STS=``) and the ROM aborts it, and the abort never drains: BUSY falls and
ABORTED stays clear. The SPI path stages through the drain in ``sep_ot_spi.c``, whose
segment and retry budgets put its abort beyond a practical simulation.

The ROM must report ERROR ``SEP_MSG_DMA_ERROR`` and an INFO_EXT word carrying the DMA
status, and halt on ``ROM_ERR_DMA_ABORT_STUCK`` with a cold_scratch[0] FAIL verdict. It must
not report the slot as failed. Ring-invalid status words
(``SEP_MSG_STATUS_REPORTING_INVALID``; the environment leaves ``num_entries`` at 0) are
filtered out before the sequence is checked.
"""

from __future__ import annotations

import re
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import RisingEdge
from env.sep_efuse_image import LC_TEST_DEV, SepEfuseImage
from env.sep_rom_console import log_scratch_cold, rom_console_task
from env.sep_verdict import decode_verdict
from sep_base_test import sep_base_test
from sep_reg_meta import sym

_ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")

_SMC_PATH_MARKER = "WAIT_SMC_MANIFEST"
_ARM_MARKER = "MANIFEST_PRIMARY"
_TIMEOUT_MARKER = "DMA_TIMEOUT_STS="
# Must NOT appear: the stall was reported as a failed slot, or the boot went on.
_FORBIDDEN_MARKERS = (
    "MANIFEST_ERR=",
    "MANIFEST_ALL_FAILED",
    "MANIFEST_BOOT_FAIL=",
    "MANIFEST_OK",
    "BL1_JUMP=",
)

# dma_status_probe_o bits: STATUS.BUSY and STATUS.ABORTED.
_DMA_BUSY = 1 << 0
_DMA_ABORTED = 1 << 2

# SEP_STATUS_ID is 1 for BL0.
_STATUS_DMA_ERROR = 0x0F01_009D  # ERROR + SEP_MSG_DMA_ERROR
_INFO_EXT_TYPE = 0x8101_0000  # INFO_EXT; the low half carries the DMA status
# ERROR + ROM_ERR_DMA_ABORT_STUCK, read from errors.h, where it is an enumerator.
_STATUS_TERMINAL = 0x0F01_0000 | int(
    re.search(
        r"ROM_ERR_DMA_ABORT_STUCK = (0x[0-9A-Fa-f]+)u",
        (Path(__file__).resolve().parents[4] / "bootrom/prod/include/errors.h").read_text(),
    ).group(1),
    16,
)
_STATUS_RING_INVALID = 0x0F01_0079  # ERROR + SEP_MSG_STATUS_REPORTING_INVALID

# The manifest peek's poll budget is close to DMA_POLLS_SETUP reads, plus the abort
# wait; generous against both and the boot up to [S23].
_MAX_RUN_CYCLES = 20_000_000
_PROGRESS_EVERY = 500_000
_QUIESCE_CYCLES = 20_000


@pyuvm.test()
class sep_dma_abort_stuck_test(sep_base_test):
    """DMA responses withheld during primary staging: the undrained abort halts the ROM."""

    build_env = False

    async def run_scenario(self) -> None:
        dut = cocotb.top
        efuse_img = SepEfuseImage()
        efuse_img.set_lc_state(LC_TEST_DEV)
        self.write_efuse_image(efuse_img)

        console: list[str] = []
        cocotb.start_soon(rom_console_task(self.logger, sink=console))

        status_seq: list[int] = []
        last_status = None
        armed_at = None
        busy_seen = False
        busy_fell = False
        aborted_seen = False
        fw_done = False
        fw_pass = 0
        retired = 0
        last_log = 0
        post_status_moved = False
        post_console: list[str] = []
        try:
            await self.bring_up_cpu_boot(_ROM_BASE >> 1, run_pulse_cycles=40)
            for cycle in range(_MAX_RUN_CYCLES):
                await RisingEdge(dut.clk_i)
                if armed_at is None and any(_ARM_MARKER in line for line in console):
                    dut.dma_host_rsp_stall_i.value = 1
                    armed_at = cycle
                    self.logger.info("DMA host responses withheld from cycle %d", cycle)
                if armed_at is not None:
                    dma = self.rd(dut.dma_status_probe_o)
                    busy_fell |= busy_seen and not dma & _DMA_BUSY
                    busy_seen |= bool(dma & _DMA_BUSY)
                    aborted_seen |= bool(dma & _DMA_ABORTED)
                probe = self.rd(dut.scratch_cold_probe_o)
                status = (probe >> 32) & 0xFFFF_FFFF
                if status != last_status:
                    last_status = status
                    status_seq.append(status)
                if self.rd(dut.cpu_trace_valid_o):
                    retired += 1
                verdict = decode_verdict(probe)
                if verdict is not None:
                    fw_done = True
                    fw_pass = verdict[1]
                    self.logger.info(
                        "ROM signalled completion at cycle %d, pass=%d", cycle, fw_pass
                    )
                    break
                if cycle - last_log >= _PROGRESS_EVERY:
                    last_log = cycle
                    self.logger.info(
                        "dma abort stuck poll cyc=%d status=0x%08x retired=%d lines=%d "
                        "armed=%s busy_seen=%s busy_fell=%s",
                        cycle,
                        status,
                        retired,
                        len(console),
                        armed_at is not None,
                        busy_seen,
                        busy_fell,
                    )

            if fw_done:
                console_len_at_done = len(console)
                for _ in range(_QUIESCE_CYCLES):
                    await RisingEdge(dut.clk_i)
                    probe = self.rd(dut.scratch_cold_probe_o)
                    if ((probe >> 32) & 0xFFFF_FFFF) != last_status:
                        post_status_moved = True
                        break
                post_console = console[console_len_at_done:]
        finally:
            log_scratch_cold(self.logger)

        status_seq = [v for v in status_seq if v != _STATUS_RING_INVALID]
        status_hex = [hex(v) for v in status_seq]
        self.logger.info("cold_scratch[1] sequence: %s", status_hex)
        self.logger.info("ROM console: %s", console)

        assert retired, "core retired no instructions; the ROM never ran"
        assert any(_SMC_PATH_MARKER in line for line in console), (
            f"ROM never printed {_SMC_PATH_MARKER}: it did not take the SMC-SRAM manifest "
            f"path, whose DMA read this scenario stalls. Console: {console}"
        )

        # CHK-DMA-STUCK-STIMULUS: the stall went up before primary staging, a transfer
        # started under it, and its abort cleared BUSY without ever draining.
        assert armed_at is not None, (
            f"ROM never printed {_ARM_MARKER}, so the stall was never raised. Console: {console}"
        )
        assert busy_seen, "the secure DMA never went busy after the stall, so no transfer stalled"
        assert any(_TIMEOUT_MARKER in line for line in console), (
            f"ROM never printed {_TIMEOUT_MARKER}: the stalled transfer did not time out, "
            f"so the abort path was not reached. Console: {console}"
        )
        assert busy_fell, (
            "STATUS.BUSY never fell after the stall: the ROM did not abort the stalled transfer"
        )
        assert not aborted_seen, (
            "STATUS.ABORTED rose after the stall, so the abort drained and the stuck state "
            "under test never existed"
        )
        self.logger.info(
            "CHK-DMA-STUCK-STIMULUS PASS: responses withheld at cycle %d; BUSY rose and fell, "
            "ABORTED never set",
            armed_at,
        )

        # CHK-DMA-STUCK-HALT: DMA error, its status, then the fatal code, and no activity.
        assert fw_done, (
            f"ROM never signalled completion within {_MAX_RUN_CYCLES} cycles; "
            f"cold_scratch[1] observed {status_hex}"
        )
        assert not fw_pass, "ROM signalled PASS with the DMA abort undrained"
        tail = status_seq[-3:]
        assert (
            len(tail) == 3
            and tail[0] == _STATUS_DMA_ERROR
            and tail[1] & 0xFFFF_0000 == _INFO_EXT_TYPE
            and not tail[1] & _DMA_ABORTED
            and tail[2] == _STATUS_TERMINAL
        ), (
            f"cold_scratch[1] did not end in ERROR DMA_ERROR (0x{_STATUS_DMA_ERROR:08x}), "
            f"INFO_EXT DMA status with ABORTED clear, and ROM_ERR_DMA_ABORT_STUCK "
            f"(0x{_STATUS_TERMINAL:08x}); observed {status_hex}"
        )
        assert not post_status_moved, (
            "cold_scratch[1] moved on after the terminal verdict, so the ROM did not halt"
        )
        assert not post_console, f"ROM kept printing after the verdict: {post_console}"
        self.logger.info(
            "CHK-DMA-STUCK-HALT PASS: %s, quiet for %d cycles",
            [hex(v) for v in tail],
            _QUIESCE_CYCLES,
        )

        # CHK-DMA-STUCK-NO-SLOT-FAIL: the stall was not reported as a failed slot.
        for marker in _FORBIDDEN_MARKERS:
            assert not any(marker in line for line in console), (
                f"ROM printed {marker} with the DMA abort undrained. Console: {console}"
            )
        self.logger.info(
            "CHK-DMA-STUCK-NO-SLOT-FAIL PASS: none of %s", ", ".join(_FORBIDDEN_MARKERS)
        )
