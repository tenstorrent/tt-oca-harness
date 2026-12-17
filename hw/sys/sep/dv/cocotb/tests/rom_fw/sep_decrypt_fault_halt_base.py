# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared scenario for an AES or KDF fault during payload decryption.

The encrypted primary (``oca_encrypted_boot``) boots under the test ``CLASS_KEY``
(``sep_efuse_class_key.toml``). A subclass names one bench lever, a cocotb force with no
RTL change. It goes up on the clock that cold_scratch[1] shows INFO ``DECRYPTION_START``,
which ``plat_decrypt_payload()`` reports after it has read the class secret and before it
drives the AES or the KDF, so the manifest validation, its hashes and the ciphertext hash
all ran on healthy engines. It stays up to the verdict.

A fault in either engine is a device fault. The backup slot would be decrypted by the same
engines, so the ROM must halt on the first slot: ERROR ``SEP_MSG_CRYPTO_HW_FAULT``, INFO_EXT
the engine id, INFO_EXT the low 16 bits of the driver value, then ERROR
``ROM_ERR_CRYPTO_HW_FAULT_<engine>`` with a FAIL verdict in cold_scratch[0]. It must not
report ``DECRYPTION_FAILED`` or ``MANIFEST_LOAD_FAILED`` and must never read the backup slot.

After the verdict:

* the fuse shadow register's LOCKS[31:0] holds every secret read-lock bit. The preload has
  LOCKS=0 and the ROM sets none of them before [S25], so the halt set them;
* every byte of SEP SRAM, where the ROM staged the manifest and the payload, took a zero
  write on the PR-SRAM request port after ERROR ``SEP_MSG_CRYPTO_HW_FAULT``, and no write
  in that window was non-zero.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge
from cocotb.utils import get_sim_time
from env import sep_manifest_mutate as mm
from env.sep_efuse_image import LC_TEST_DEV
from env.sep_esrc_noise import esrc_noise_task
from env.sep_fabric_tap import SepFabricTap
from env.sep_rom_console import log_scratch_cold, rom_console_task
from env.sep_verdict import decode_verdict
from rom_fw.sep_fuse_lock_base import ALL_LOCK_BITS, FUSE_SECRET_READ_LOCK_MASK
from rom_fw.sep_mldsa87_boot_base import c_value, msg, status_word
from rom_fw.sep_rom_sram_iccm_clear_test import SRAM_BYTES, missing_runs, zero_bytes
from sep_base_test import sep_base_test
from sep_reg_meta import sym

_SEP_ROOT = Path(__file__).resolve().parents[4]
_FW_DIR = _SEP_ROOT / "bootrom" / "prod" / "build"
_IMAGE = _FW_DIR / "oca_encrypted_boot.bin"
_EFUSE_PRELOAD = (
    Path(__file__).resolve().parents[3]
    / "tb"
    / "efuse_preloads"
    / "efuse_configurations"
    / "sep_efuse_class_key.toml"
)
_ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")
# efuse_shadow_probe_o puts OTP word i at bits 32*i.
_LOCKS_WORD = sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_REG_OFFSET") // 4

_DECRYPTION_START = status_word("INFO", msg("DECRYPTION_START"))
_HW_FAULT = status_word("ERROR", msg("CRYPTO_HW_FAULT"))
_RING_INVALID = status_word("ERROR", msg("STATUS_REPORTING_INVALID"))
_FORBIDDEN_STATUS = (
    status_word("WARN", msg("DECRYPTION_FAILED")),
    status_word("ERROR", msg("MANIFEST_LOAD_FAILED")),
)
# Must NOT appear: the fault was taken as a refused slot, the backup was read, or the boot
# went on.
_FORBIDDEN_MARKERS = (
    "MANIFEST_ERR=",
    "MANIFEST_BACKUP",
    f"MANIFEST_SRC=0x{mm.BACKUP_MANIFEST_OFFSET:08x}",
    "DECRYPT_OK",
    "PAYLOAD_OK",
    "BL1_JUMP=",
)

# One slot, halted in its decryption; the budget covers the boot to the payload stage and
# the clear of SEP SRAM.
_MAX_RUN_CYCLES = 20_000_000
_PROGRESS_EVERY = 500_000
_QUIESCE_CYCLES = 20_000


class sep_decrypt_fault_halt_base(sep_base_test):
    build_env = False

    # --- subclass contract -------------------------------------------------
    # The tb_top input the lever drives high.
    lever: str = ""
    # ROM_ENGINE_<engine> and ROM_ERR_CRYPTO_HW_FAULT_<engine> in errors.h.
    engine: str = ""
    # (header, enumerator) of the driver value the halt reports.
    raw: tuple[str, str] = ("", "")
    # A console line that shows the lever, not some other failure, stopped the engine.
    lever_marker: str = ""

    def fault_sequence(self) -> list[int]:
        return [
            _HW_FAULT,
            status_word("INFO_EXT", c_value("errors.h", f"ROM_ENGINE_{self.engine}")),
            status_word("INFO_EXT", c_value(*self.raw) & 0xFFFF),
            status_word("ERROR", c_value("errors.h", f"ROM_ERR_CRYPTO_HW_FAULT_{self.engine}")),
        ]

    async def run_scenario(self) -> None:
        dut = cocotb.top
        from ocah_spi_vip import OcahSpiFlash

        assert self.lever and self.engine and all(self.raw) and self.lever_marker, (
            f"{type(self).__name__} does not name its lever, engine, raw value and marker"
        )
        want = self.fault_sequence()
        cocotb.start_soon(esrc_noise_task(dut, logger=self.logger))

        image = self.select_efuse_image(default_preload=str(_EFUSE_PRELOAD))
        assert image.lc_raw() == LC_TEST_DEV, (
            f"LC_STATE raw is 0x{image.lc_raw():x}: the testlist must pass "
            f"+sep_efuse_preload={_EFUSE_PRELOAD}"
        )
        for field in ("LOCKS", "LOCKS_SPARE"):
            got = image.field_int(field)
            assert got == 0, (
                f"{field} is 0x{got:x} in the staged image; the post-halt lock check "
                f"would pass on a preload that arrived locked"
            )
        self.write_efuse_image(image)

        console: list[str] = []
        cocotb.start_soon(rom_console_task(self.logger, sink=console))

        for src, dst in (
            (_FW_DIR / "boot_rom.itcm.hex", "sep_itcm.hex"),
            (_FW_DIR / "boot_rom.dtcm.hex", "sep_dtcm.hex"),
        ):
            if not src.is_file():
                raise FileNotFoundError(f"ROM image not found: {src}")
            shutil.copyfile(src, os.path.join(os.getcwd(), dst))

        async def _load_tcm() -> None:
            dut.tcm_load_i.value = 1
            await RisingEdge(dut.clk_i)
            await RisingEdge(dut.clk_i)
            dut.tcm_load_i.value = 0

        if not _IMAGE.is_file():
            raise FileNotFoundError(f"{_IMAGE} not found; run `make oca-images`")
        flash = OcahSpiFlash(
            dut.spi_cs_n_o,
            dut.spi_sck_o,
            mosi=dut.spi_mosi_o,
            miso=dut.spi_miso_i,
            name="sep_decrypt_fault_flash",
        )
        flash.preload(_IMAGE.read_bytes())
        await flash.start()
        sram = SepFabricTap("PR-SRAM").start()

        lever = getattr(dut, self.lever)
        status_seq: list[int] = []
        last_status = None
        armed_at = None
        armed_lines = 0
        halt_ps = None
        fw_done = False
        fw_pass = 0
        retired = 0
        last_log = 0
        post_status_moved = False
        post_console: list[str] = []
        try:
            await self.bring_up_cpu_boot(
                _ROM_BASE >> 1, pre_reset_hook=_load_tcm, run_pulse_cycles=40
            )
            for cycle in range(_MAX_RUN_CYCLES):
                await RisingEdge(dut.clk_i)
                probe = self.rd(dut.scratch_cold_probe_o)
                status = (probe >> 32) & 0xFFFF_FFFF
                if status != last_status:
                    last_status = status
                    status_seq.append(status)
                    if armed_at is None and status == _DECRYPTION_START:
                        lever.value = 1
                        armed_at = cycle
                        armed_lines = len(console)
                        self.logger.info("%s raised at cycle %d", self.lever, cycle)
                    if halt_ps is None and status == _HW_FAULT:
                        halt_ps = int(get_sim_time("ps"))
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
                        "decrypt fault poll cyc=%d status=0x%08x retired=%d lines=%d armed=%s",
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
            lever.value = 0
            await sram.stop()
            await flash.stop()
            log_scratch_cold(self.logger)

        status_seq = [v for v in status_seq if v != _RING_INVALID]
        status_hex = [hex(v) for v in status_seq]
        self.logger.info("cold_scratch[1] sequence: %s", status_hex)
        self.logger.info("ROM console: %s", console)

        assert retired, "core retired no instructions; the ROM never ran"

        # CHK-DECRYPT-FAULT-STIMULUS: the lever went up at the decryption stage and the
        # engine it drives reported it.
        assert armed_at is not None, (
            f"cold_scratch[1] never showed DECRYPTION_START, so {self.lever} was never "
            f"raised; observed {status_hex}"
        )
        after_arm = console[armed_lines:]
        assert any(self.lever_marker in line for line in after_arm), (
            f"ROM never printed {self.lever_marker} after {self.lever} rose. Console: {after_arm}"
        )
        self.logger.info(
            "CHK-DECRYPT-FAULT-STIMULUS PASS: %s raised at cycle %d, %s printed",
            self.lever,
            armed_at,
            self.lever_marker,
        )

        # CHK-DECRYPT-FAULT-HALT: the fault halted the ROM with the engine and the driver
        # value, in order, and nothing moved afterwards.
        assert fw_done, (
            f"ROM never signalled completion within {_MAX_RUN_CYCLES} cycles; "
            f"cold_scratch[1] observed {status_hex}"
        )
        assert not fw_pass, f"ROM signalled PASS with {self.lever} raised"
        assert status_seq[-len(want) :] == want, (
            f"cold_scratch[1] did not end in {[hex(v) for v in want]}; observed {status_hex}"
        )
        assert not post_status_moved, (
            "cold_scratch[1] moved on after the terminal verdict, so the ROM did not halt"
        )
        assert not post_console, f"ROM kept printing after the verdict: {post_console}"
        self.logger.info(
            "CHK-DECRYPT-FAULT-HALT PASS: %s, quiet for %d cycles",
            [hex(v) for v in want],
            _QUIESCE_CYCLES,
        )

        # CHK-DECRYPT-FAULT-NO-FALLOVER: the fault was not treated as a bad slot.
        for word in _FORBIDDEN_STATUS:
            assert word not in status_seq, f"cold_scratch[1] carried {hex(word)}: {status_hex}"
        for marker in _FORBIDDEN_MARKERS:
            assert not any(marker in line for line in console), (
                f"ROM printed {marker} with {self.lever} raised. Console: {console}"
            )
        self.logger.info(
            "CHK-DECRYPT-FAULT-NO-FALLOVER PASS: none of %s", ", ".join(_FORBIDDEN_MARKERS)
        )

        # CHK-DECRYPT-FAULT-LOCKS: the halt read-locked every fuse secret.
        locks = (self.rd(dut.efuse_shadow_probe_o) >> (32 * _LOCKS_WORD)) & 0xFFFF_FFFF
        missing = sorted(n for n, bit in ALL_LOCK_BITS.items() if not (locks >> bit) & 1)
        assert not missing, (
            f"LOCKS[31:0] read back 0x{locks:08x} after the halt; the read locks for "
            f"{', '.join(missing)} are clear"
        )
        self.logger.info(
            "CHK-DECRYPT-FAULT-LOCKS PASS: LOCKS[31:0]=0x%08x covers 0x%08x",
            locks,
            FUSE_SECRET_READ_LOCK_MASK,
        )

        # CHK-DECRYPT-FAULT-SRAM-CLEAR: after the halt began, every SRAM byte took a zero
        # write and nothing non-zero was written.
        assert halt_ps is not None, "the halt never reported ERROR SEP_MSG_CRYPTO_HW_FAULT"
        writes = [b for b in sram.since(0, "req") if b.we and b.t_ps >= halt_ps]
        dirty = [
            b
            for b in writes
            if b.wdata is not None
            and b.strb is not None
            and any(b.strb >> i & 1 and (b.wdata >> 8 * i) & 0xFF for i in range(8))
        ]
        assert not dirty, (
            f"{len(dirty)} non-zero SRAM writes after the halt began, first {dirty[0].fmt()}"
        )
        holes = missing_runs(zero_bytes(writes, 1 << 62))
        assert not holes, f"SRAM byte runs with no zero write after the halt began: {holes}"
        self.logger.info(
            "CHK-DECRYPT-FAULT-SRAM-CLEAR PASS: %d zero write beats cover all %d bytes",
            len(writes),
            SRAM_BYTES,
        )
