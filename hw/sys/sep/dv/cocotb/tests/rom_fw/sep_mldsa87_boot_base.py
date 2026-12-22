# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared scenario for the SPI boots of OCA-PQC manifests verified on Adams Bridge.

The default image is ``oca_mldsa87_boot.bin``: both slots carry an OCA-PQC manifest
whose ``secure_boot_control`` enforces the PQC class only (0x05) and whose ML-DSA-87
key is anchored on ROM PQC slot 8. A member can boot ``oca_hybrid_boot.bin`` instead,
which also enforces RSA-3072 (0x07) under ROM classical slot 0. LC=PROD keeps secure
boot in force. Each member mutates
the image, names the console markers, their counts and the status words it expects,
and states how many ML-DSA commands the accelerator must decode before the backup
slot is tried and in all.

Besides the console and the ``cold_scratch[1]`` status sequence, the run samples two
bench probes every clock: ``abr_mldsa_cmd_count_o``, the ML-DSA commands Adams
Bridge decoded, and bit 0 of ``abr_zeroize_ready_probe_o``, its zeroize request.
Ring-invalid writes to ``cold_scratch[1]`` (``SEP_MSG_STATUS_REPORTING_INVALID``; the
environment leaves ``num_entries`` at 0, so one follows every status) are filtered
out before the sequence is checked.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge
from env import sep_manifest_mutate as mm
from env import sep_oca_console as oc
from env.sep_efuse_image import SBOOT_DIS_MASK
from env.sep_esrc_noise import esrc_noise_task
from env.sep_rom_console import log_scratch_cold, rom_console_task
from env.sep_verdict import decode_verdict
from sep_base_test import sep_base_test
from sep_reg_meta import sym

_SEP_ROOT = Path(__file__).resolve().parents[4]
_FW_DIR = _SEP_ROOT / "bootrom" / "prod" / "build"
_INCLUDE = _SEP_ROOT / "bootrom" / "prod" / "include"
_STATUS_VALUES_H = _INCLUDE / "status_values.h"
_ERRORS_H = _INCLUDE / "errors.h"
_ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")

MLDSA87_IMAGE = _FW_DIR / "oca_mldsa87_boot.bin"
# Both classes enforced: RSA-3072 on ROM classical slot 0 and ML-DSA-87 on ROM PQC slot 8.
HYBRID_IMAGE = _FW_DIR / "oca_hybrid_boot.bin"
# As HYBRID_IMAGE, with both slots' ML-DSA-87 half signed by a key no anchor names.
HYBRID_PQC_UNTRUSTED_IMAGE = _FW_DIR / "oca_hybrid_pqc_untrusted_boot.bin"
EFUSE_PROD = (
    Path(__file__).resolve().parents[3]
    / "tb"
    / "efuse_preloads"
    / "efuse_configurations"
    / "sep_efuse_lc_prod.toml"
)

_LC_PROD = 0x1
# SEP_STATUS_ID is 1 for BL0.
_STATUS_ID = 0x01


def status_word(type_name: str, value: int) -> int:
    """The cold_scratch[1] word for status ``STATUS_TYPE_<type_name>`` carrying ``value``."""
    kind = mm._c_define(_ERRORS_H, f"STATUS_TYPE_{type_name}")
    return (kind << 24) | (_STATUS_ID << 16) | (value & 0xFFFF)


def msg(name: str) -> int:
    """``SEP_MSG_<name>`` from status_values.h."""
    return mm._c_define(_STATUS_VALUES_H, f"SEP_MSG_{name}")


def warn_for(result_name: str) -> int:
    """The WARN word status_for_result() reports for a refused slot."""
    return status_word("WARN", mm.rom_status_for_result(mm.boot_err(result_name)))


def c_value(header: str, name: str) -> int:
    """An enumerator or a ``#define`` with an integer value in a ROM header, by name."""
    text = (_INCLUDE / header).read_text()
    m = re.search(
        rf"^\s*(?:#define\s+{name}\s+|{name}\s*=\s*)\(?\s*(-?(?:0[xX][0-9a-fA-F]+|\d+))u?\s*\)?",
        text,
        re.M,
    )
    assert m is not None, f"{header} does not define {name}"
    return int(m.group(1), 0)


def abr_fault_sequence(raw: int) -> list[int]:
    """The status words of an Adams Bridge fault halt reporting the driver value ``raw``."""
    return [
        status_word("ERROR", msg("CRYPTO_HW_FAULT")),
        status_word("INFO_EXT", c_value("errors.h", "ROM_ENGINE_ABR")),
        status_word("INFO_EXT", raw),
        status_word("ERROR", c_value("errors.h", "ROM_ERR_CRYPTO_HW_FAULT_ABR")),
    ]


_RING_INVALID = status_word("ERROR", msg("STATUS_REPORTING_INVALID"))
# An accepted PQC-only boot: the slot validates, its payload verifies, and the
# measurement reports the verified class set (sig_classes 0x02).
PQC_ACCEPTED = [
    status_word("INFO", msg("CHECK_MANIFEST_HASH")),
    status_word("INFO", msg("MANIFEST_VALIDATED")),
    status_word("INFO", msg("PAYLOAD_VALIDATED")),
    status_word("INFO", msg("SIGNATURE_VALIDATED")),
    status_word("INFO_EXT", 0x0002),
]

# An accepted hybrid boot: as PQC_ACCEPTED, with sig_classes 0x03.
HYBRID_ACCEPTED = [*PQC_ACCEPTED[:-1], status_word("INFO_EXT", 0x0003)]

BACKUP_SRC = f"MANIFEST_SRC=0x{mm.BACKUP_MANIFEST_OFFSET:08x}"
SUCCESS_MARKERS = ("PUBK_AUTHORIZED", "MLDSA_VERIFY_OK", "MANIFEST_OK", "PAYLOAD_OK", "BL1_JUMP=")
# A PQC-only manifest must never drive OTBN, and must never boot unverified.
NEVER = ("RSA_EXEC", "RSA_VERIFY_OK", "SBOOT_OFF", "MANIFEST_ALL_FAILED", "MANIFEST_BOOT_FAIL=")

_HANDOFF = "BL1_JUMP="
# mcycle cycles one abr_mldsa87_verify() call may take: the 1_323_854 cycles measured on
# sep_mldsa87_boot_test with the ocah-container toolchain, plus 25%. The debug ROM prints
# each call's count as MLDSA_CYCLES=.
MLDSA_VERIFY_CYCLE_BUDGET = 1_654_818
_MLDSA_CYCLES = re.compile(r"MLDSA_CYCLES=0x([0-9a-fA-F]{8})")
_MAX_RUN_CYCLES = 60_000_000
_PROGRESS_EVERY = 500_000


def _is_subsequence(want: list[int], seq: list[int]) -> bool:
    it = iter(seq)
    return all(any(w == s for s in it) for w in want)


class sep_mldsa87_boot_base(sep_base_test):
    build_env = False
    rom_build_dir = str(_FW_DIR)
    flash_image: Path = MLDSA87_IMAGE
    efuse_preload: Path = EFUSE_PROD

    # --- subclass contract -------------------------------------------------
    required_markers: tuple[str, ...] = ()
    forbidden_markers: tuple[str, ...] = ()
    # Exact console occurrence counts.
    marker_counts: dict[str, int] = {}
    # In order, after ring-invalid words are dropped; other words may come between.
    expected_status: list[int] = []
    forbidden_status: tuple[int, ...] = ()
    # ML-DSA commands decoded when MANIFEST_BACKUP printed (None: no failover), and in all.
    abr_cmds_before_backup: int | None = None
    abr_cmds_total: int = 1
    # True for a member whose boot must end in a ROM halt with a FAIL verdict
    # instead of a BL1 handoff; check_halt() then replaces check_boot().
    halts: bool = False
    # SBOOT_DIS.disable_secure_boot the preload must carry.
    expected_sboot_dis: int = 0
    # Fuse fields the preload must carry, by register name: a value, or None for any
    # non-zero value. The fields a member's outcome depends on, so a preload that
    # did not stage them fails here rather than passing for another reason.
    expected_fuses: dict[str, int | None] = {}

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        return buf

    def on_status(self, status: int) -> None:
        """Hook called on every new cold_scratch[1] word, at the clock it appears."""

    def check_boot(self, console: list[str]) -> None:
        """Hook for checks on a completed boot. Default is a no-op."""

    def check_halt(self, console: list[str]) -> None:
        """Hook for checks after a ROM halt. Default is a no-op."""

    @staticmethod
    def _check_contract(obj) -> None:
        oc.assert_known(
            obj.required_markers + obj.forbidden_markers + tuple(obj.marker_counts),
            getattr(obj, "__name__", type(obj).__name__),
        )

    @classmethod
    def check_contract(cls) -> None:
        cls._check_contract(cls)

    # --- scenario ------------------------------------------------------------
    async def run_scenario(self) -> None:
        dut = cocotb.top
        from ocah_spi_vip import OcahSpiFlash

        self._check_contract(self)
        assert self.required_markers and self.expected_status, (
            f"{type(self).__name__} declares no required markers or status words"
        )
        cocotb.start_soon(esrc_noise_task(dut, logger=self.logger))

        assert os.path.isfile(self.efuse_preload), f"eFuse preload missing: {self.efuse_preload}"
        image = self.select_efuse_image(default_preload=str(self.efuse_preload))
        lc = image.lc_raw()
        assert lc == _LC_PROD, f"LC_STATE raw is 0x{lc:x}; PROD keeps secure boot in force"
        sboot_dis = image.field_int("SBOOT_DIS") & SBOOT_DIS_MASK
        assert sboot_dis == self.expected_sboot_dis, (
            f"SBOOT_DIS is {sboot_dis}, expected {self.expected_sboot_dis}"
        )
        for field, want in self.expected_fuses.items():
            got = image.field_int(field)
            ok = got != 0 if want is None else got == want
            assert ok, (
                f"{field} is 0x{got:x} in the staged preload, expected "
                f"{'non-zero' if want is None else hex(want)}"
            )
        self._lc_state = lc
        self._sboot_dis = sboot_dis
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

        if not Path(self.flash_image).is_file():
            raise FileNotFoundError(f"{self.flash_image} not found; run `make oca-images`")
        buf = bytearray(Path(self.flash_image).read_bytes())
        loaded = bytes(self.mutate_flash_image(buf))
        flash = OcahSpiFlash(
            dut.spi_cs_n_o,
            dut.spi_sck_o,
            mosi=dut.spi_mosi_o,
            miso=dut.spi_miso_i,
            name="sep_mldsa87_flash",
        )
        flash.preload(loaded)
        await flash.start()

        status_seq: list[int] = []
        last_status = None
        cmds = 0
        cmd_cycles: list[int] = []
        zeroize_cycles: list[int] = []
        zeroize_q = 0
        cmds_at_backup = None
        handoff_cycle = None
        seen_lines = 0
        fw_done = False
        fw_pass = 0
        retired = 0
        last_log = 0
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
                    self.on_status(status)
                count = self.rd(dut.abr_mldsa_cmd_count_o)
                if count != cmds:
                    cmds = count
                    cmd_cycles.append(cycle)
                zeroize = self.rd(dut.abr_zeroize_ready_probe_o) & 1
                if zeroize and not zeroize_q:
                    zeroize_cycles.append(cycle)
                zeroize_q = zeroize
                if len(console) != seen_lines:
                    for line in console[seen_lines:]:
                        if cmds_at_backup is None and "MANIFEST_BACKUP" in line:
                            cmds_at_backup = cmds
                        if handoff_cycle is None and _HANDOFF in line:
                            handoff_cycle = cycle
                    seen_lines = len(console)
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
                        "mldsa87 poll cyc=%d status=0x%08x cmds=%d retired=%d lines=%d",
                        cycle,
                        status,
                        cmds,
                        retired,
                        len(console),
                    )
        finally:
            await flash.stop()
            log_scratch_cold(self.logger)

        status_seq = [v for v in status_seq if v != _RING_INVALID]
        status_hex = [hex(v) for v in status_seq]
        self.logger.info("cold_scratch[1] sequence: %s", status_hex)
        self.logger.info("ROM console: %s", console)
        self.logger.info("ML-DSA commands at cycles %s, zeroize at %s", cmd_cycles, zeroize_cycles)

        assert retired, "core retired no instructions; the ROM never ran"
        assert fw_done, f"no verdict within {_MAX_RUN_CYCLES} cycles; status {status_hex}"
        if self.halts:
            assert not fw_pass, f"the ROM reported PASS; it must halt. Console: {console}"
        else:
            assert fw_pass, f"ROM or BL1 reported FAIL. Console: {console}"

        # CHK-MLDSA-CONSOLE: the slots took the intended paths.
        for marker in self.required_markers:
            assert any(marker in line for line in console), (
                f"ROM never printed {marker}. Console: {console}"
            )
        for marker in self.forbidden_markers:
            assert not any(marker in line for line in console), (
                f"ROM printed {marker}. Console: {console}"
            )
        for marker, want in self.marker_counts.items():
            got = oc.count(console, marker)
            assert got == want, f"{marker} printed {got} times, expected {want}. Console: {console}"
        self.logger.info("CHK-MLDSA-CONSOLE PASS: %s", ", ".join(self.required_markers))

        # CHK-MLDSA-STATUS: the status words, in order.
        assert _is_subsequence(self.expected_status, status_seq), (
            f"cold_scratch[1] does not contain {[hex(v) for v in self.expected_status]} "
            f"in order; observed {status_hex}"
        )
        for word in self.forbidden_status:
            assert word not in status_seq, (
                f"cold_scratch[1] carried {hex(word)}; observed {status_hex}"
            )
        self.logger.info("CHK-MLDSA-STATUS PASS: %s", [hex(v) for v in self.expected_status])

        # CHK-MLDSA-CYCLES: every ML-DSA-87 verify finished within the budget, and an
        # accepted signature reported its count.
        cycles = [int(m.group(1), 16) for line in console for m in _MLDSA_CYCLES.finditer(line)]
        if any("MLDSA_VERIFY_OK" in line for line in console):
            assert cycles, f"no MLDSA_CYCLES= for an accepted ML-DSA verify. Console: {console}"
        over = [c for c in cycles if c > MLDSA_VERIFY_CYCLE_BUDGET]
        assert not over, (
            f"ML-DSA-87 verify took {over} cycles, over the {MLDSA_VERIFY_CYCLE_BUDGET} budget"
        )
        self.logger.info(
            "CHK-MLDSA-CYCLES PASS: %s within %d", cycles or "none", MLDSA_VERIFY_CYCLE_BUDGET
        )

        # CHK-MLDSA-ABR-CMD: the accelerator ran exactly the verifies the slots called for.
        if self.abr_cmds_before_backup is not None:
            assert cmds_at_backup == self.abr_cmds_before_backup, (
                f"{cmds_at_backup} ML-DSA commands before MANIFEST_BACKUP, "
                f"expected {self.abr_cmds_before_backup}"
            )
        assert cmds == self.abr_cmds_total, (
            f"{cmds} ML-DSA commands in all, expected {self.abr_cmds_total}"
        )
        self.logger.info(
            "CHK-MLDSA-ABR-CMD PASS: %d before the backup, %d in all", cmds_at_backup or 0, cmds
        )

        if self.halts:
            assert handoff_cycle is None, f"the ROM printed {_HANDOFF}. Console: {console}"
            self.check_halt(console)
            return

        # CHK-MLDSA-ZEROIZE: the engine was zeroized after its last command and before
        # BL1 took over, so no key, signature or message state outlives the ROM. A boot
        # that issued no command leaves the engine nothing to clear.
        assert handoff_cycle is not None, f"ROM never printed {_HANDOFF}. Console: {console}"
        if cmd_cycles:
            last_cmd = cmd_cycles[-1]
            assert any(last_cmd < z <= handoff_cycle for z in zeroize_cycles), (
                f"no Adams Bridge zeroize between the last ML-DSA command (cycle {last_cmd}) "
                f"and {_HANDOFF} (cycle {handoff_cycle}); zeroize at {zeroize_cycles}"
            )
            self.logger.info("CHK-MLDSA-ZEROIZE PASS: zeroize before %s", _HANDOFF)

        self.check_boot(console)
