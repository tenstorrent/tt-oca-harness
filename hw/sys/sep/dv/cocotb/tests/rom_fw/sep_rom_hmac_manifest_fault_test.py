# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An HMAC fault while hashing the primary manifest must halt, not try the backup slot.

A stalled, rejecting or timed-out HMAC core is a device fault. The backup manifest is
hashed by the same engine, so falling over to it cannot recover the boot, and a fault
that clears in between would let the fault rather than the image choose the slot.

``hmac_fifo_drain_stall_i`` holds the HMAC message FIFO's read side idle. It is raised
at ``>>C9a_SRAM_CLR``, printed once [S17] has verified and enrolled the ROM self-hash,
so the self-hash and its measurement run on a healthy engine. Nothing between there and
manifest validation uses the engine. The validator checks the manifest hash before
anything else that hashes, and the signed region is far longer than the 32-entry FIFO,
so the feed times out inside the ``sha256`` platform callback.

The ROM must report WARN ``SEP_MSG_HMAC_FIFO_TIMEOUT``, then ERROR
``SEP_MSG_CRYPTO_HW_FAULT``, INFO_EXT engine 3 (HMAC) and INFO_EXT ``HMAC_ERR_FIFO_TIMEOUT``,
and halt on ``ROM_ERR_CRYPTO_HW_FAULT_HMAC`` with a cold_scratch[0] FAIL verdict. It must
not report the primary slot as failed, and must never read the backup slot. Ring-invalid
writes to cold_scratch[1] (``SEP_MSG_STATUS_REPORTING_INVALID``; the environment leaves
``num_entries`` at 0, so one follows every status) are filtered out before the sequence
is checked.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import RisingEdge
from env import sep_manifest_mutate as mm
from env.sep_efuse_image import LC_TEST_DEV, SepEfuseImage
from env.sep_rom_console import log_scratch_cold, rom_console_task
from env.sep_verdict import decode_verdict
from sep_base_test import sep_base_test
from sep_reg_meta import sym

_SEP_ROOT = str(Path(__file__).resolve().parents[4])
_FW_DIR = os.path.join(_SEP_ROOT, "bootrom", "prod", "build")
_SECURE_FLASH_IMAGE = os.path.join(_FW_DIR, "oca_secure_boot.bin")
_ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")

# Printed at [S15], after [S17] has hashed the ROM and extended the measurement.
_ARM_MARKER = ">>C9a_SRAM_CLR"
_PRIMARY = "MANIFEST_PRIMARY"
_FIFO_TIMEOUT = "SHA_FIFO_TIMEOUT"
# Must NOT appear: the fault surfaced as a slot failure, the backup slot was read,
# the key digest was the hash that faulted, or the boot went on.
_FORBIDDEN_MARKERS = (
    "MANIFEST_ERR=",
    "MANIFEST_BACKUP",
    f"MANIFEST_SRC=0x{mm.BACKUP_MANIFEST_OFFSET:08x}",
    "PUBK_HASH_TIMEOUT",
    "MANIFEST_OK",
    "BL1_JUMP=",
)

# SEP_STATUS_ID is 1 for BL0.
_STATUS_FIFO_TIMEOUT = 0x0801_022A  # WARN + SEP_MSG_HMAC_FIFO_TIMEOUT
_STATUS_HW_FAULT = 0x0F01_009F  # ERROR + SEP_MSG_CRYPTO_HW_FAULT
_STATUS_ENGINE_HMAC = 0x8101_0003  # INFO_EXT + ROM_ENGINE_HMAC
_STATUS_RAW_FIFO_TIMEOUT = 0x8101_FFFD  # INFO_EXT + (uint16_t)HMAC_ERR_FIFO_TIMEOUT
# ERROR + ROM_ERR_CRYPTO_HW_FAULT_HMAC, read from errors.h, where it is an enumerator.
_STATUS_TERMINAL = 0x0F01_0000 | int(
    re.search(
        r"ROM_ERR_CRYPTO_HW_FAULT_HMAC = (0x[0-9A-Fa-f]+)u",
        (Path(_SEP_ROOT) / "bootrom" / "prod" / "include" / "errors.h").read_text(),
    ).group(1),
    16,
)
_STATUS_RING_INVALID = 0x0F01_0079  # ERROR + SEP_MSG_STATUS_REPORTING_INVALID
_FAULT_SEQUENCE = [
    _STATUS_FIFO_TIMEOUT,
    _STATUS_HW_FAULT,
    _STATUS_ENGINE_HMAC,
    _STATUS_RAW_FIFO_TIMEOUT,
    _STATUS_TERMINAL,
]

# One slot, halted in its first hash; the budget covers the boot to [S23] and the
# HMAC_FIFO_POLL_MAX wait.
_MAX_RUN_CYCLES = 20_000_000
_PROGRESS_EVERY = 500_000
_QUIESCE_CYCLES = 20_000


@pyuvm.test()
class sep_rom_hmac_manifest_fault_test(sep_base_test):
    """HMAC FIFO drain stalled after [S17]: the manifest hash halts the ROM."""

    build_env = False
    rom_build_dir = _FW_DIR
    flash_image = _SECURE_FLASH_IMAGE

    async def run_scenario(self) -> None:
        dut = cocotb.top
        from ocah_spi_vip import OcahSpiFlash

        efuse_img = SepEfuseImage()
        efuse_img.set_lc_state(LC_TEST_DEV)
        self.write_efuse_image(efuse_img)

        console: list[str] = []
        cocotb.start_soon(rom_console_task(self.logger, sink=console))

        for src, dst in (
            (os.path.join(self.rom_build_dir, "boot_rom.itcm.hex"), "sep_itcm.hex"),
            (os.path.join(self.rom_build_dir, "boot_rom.dtcm.hex"), "sep_dtcm.hex"),
        ):
            if not os.path.isfile(src):
                raise FileNotFoundError(f"ROM image not found: {src}")
            shutil.copyfile(src, os.path.join(os.getcwd(), dst))

        async def _load_tcm() -> None:
            dut.tcm_load_i.value = 1
            await RisingEdge(dut.clk_i)
            await RisingEdge(dut.clk_i)
            dut.tcm_load_i.value = 0

        with open(self.flash_image, "rb") as fh:
            img = fh.read()
        flash = OcahSpiFlash(
            dut.spi_cs_n_o,
            dut.spi_sck_o,
            mosi=dut.spi_mosi_o,
            miso=dut.spi_miso_i,
            name="sep_hmac_manifest_fault_flash",
        )
        flash.preload(img)
        await flash.start()

        status_seq: list[int] = []
        last_status = None
        armed_at = None
        armed_lines = 0
        fw_done = False
        fw_pass = 0
        retired = 0
        last_log = 0
        post_status_moved = False
        post_console: list[str] = []
        try:
            await self.bring_up_cpu_boot(
                _ROM_BASE >> 1,
                pre_reset_hook=_load_tcm,
                run_pulse_cycles=40,
            )
            for cycle in range(_MAX_RUN_CYCLES):
                await RisingEdge(dut.clk_i)
                if armed_at is None and any(_ARM_MARKER in line for line in console):
                    dut.hmac_fifo_drain_stall_i.value = 1
                    armed_at = cycle
                    armed_lines = len(console)
                    self.logger.info("HMAC FIFO drain stalled at cycle %d", cycle)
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
                        "hmac manifest fault poll cyc=%d status=0x%08x retired=%d lines=%d "
                        "armed=%s",
                        cycle,
                        status,
                        retired,
                        len(console),
                        armed_at is not None,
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
            await flash.stop()
            log_scratch_cold(self.logger)

        status_seq = [v for v in status_seq if v != _STATUS_RING_INVALID]
        status_hex = [hex(v) for v in status_seq]
        self.logger.info("cold_scratch[1] sequence: %s", status_hex)
        self.logger.info("ROM console: %s", console)

        assert retired, "core retired no instructions; the ROM never ran"

        # CHK-HMAC-MANIFEST-STIMULUS: the stall went up after the self-hash and
        # before the primary manifest was validated.
        assert armed_at is not None, (
            f"ROM never printed {_ARM_MARKER}, so the stall was never raised. Console: {console}"
        )
        after_arm = console[armed_lines:]
        assert any(_PRIMARY in line for line in after_arm), (
            f"ROM never reached the primary manifest after the stall. Console: {after_arm}"
        )
        self.logger.info(
            "CHK-HMAC-MANIFEST-STIMULUS PASS: drain stalled at cycle %d, before %s",
            armed_at,
            _PRIMARY,
        )

        # CHK-HMAC-MANIFEST-TIMEOUT: the manifest hash timed out in the FIFO wait.
        assert any(_FIFO_TIMEOUT in line for line in after_arm), (
            f"ROM never printed {_FIFO_TIMEOUT} after the stall. Console: {after_arm}"
        )
        self.logger.info("CHK-HMAC-MANIFEST-TIMEOUT PASS: %s", _FIFO_TIMEOUT)

        # CHK-HMAC-MANIFEST-HALT: the fault halted the ROM with the HMAC engine and
        # the driver's error, in order, and nothing moved afterwards.
        assert fw_done, (
            f"ROM never signalled completion within {_MAX_RUN_CYCLES} cycles; "
            f"cold_scratch[1] observed {status_hex}"
        )
        assert not fw_pass, "ROM signalled PASS with the HMAC FIFO stalled"
        assert status_seq[-len(_FAULT_SEQUENCE) :] == _FAULT_SEQUENCE, (
            f"cold_scratch[1] did not end in "
            f"{[hex(v) for v in _FAULT_SEQUENCE]}; observed {status_hex}"
        )
        assert not post_status_moved, (
            "cold_scratch[1] moved on after the terminal verdict, so the ROM did not halt"
        )
        assert not post_console, f"ROM kept printing after the verdict: {post_console}"
        self.logger.info(
            "CHK-HMAC-MANIFEST-HALT PASS: %s, quiet for %d cycles",
            [hex(v) for v in _FAULT_SEQUENCE],
            _QUIESCE_CYCLES,
        )

        # CHK-HMAC-MANIFEST-NO-FALLOVER: the fault was not treated as a bad slot.
        for marker in _FORBIDDEN_MARKERS:
            assert not any(marker in line for line in console), (
                f"ROM printed {marker} with the HMAC FIFO stalled. Console: {console}"
            )
        self.logger.info(
            "CHK-HMAC-MANIFEST-NO-FALLOVER PASS: none of %s", ", ".join(_FORBIDDEN_MARKERS)
        )
