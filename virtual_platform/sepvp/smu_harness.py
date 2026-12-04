# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

"""SmuVpHarness — run the production SEP and SMC Boot ROMs together on smu-vp.

The SMC runs from its boot ROM alone (``none`` as its ELF); the SEP runs the SEP Boot ROM
ELF. Per run the harness makes ``<paths.LOGS_DIR>/<name>/`` and writes two overlays there:

* ``sep.ini`` ``@include``s the model's PROD or TEST_DEV SEP configuration, staged into the
  run directory with its includes, and restates every path it carries as absolute;
* ``smc.ini`` ``@include``s the model's ``smc_smu_vp.ini`` and names the SMC ROM image, the
  boot image staged in SMC SRAM, and the test knobs.

smu-vp changes to the SEP overlay's directory, so the run directory is its working directory.
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import pexpect

from sepvp import paths
from sepvp.config import FUSE_PRELOAD_KEY, SMC_SRAM_SIZE_BYTES
from sepvp.harness import Harness, HarnessError
from sepvp.inifile import Override, render_overlay, stage_base_config
from sepvp.sepvp_harness import _Tee

LIFECYCLES = ("prod", "test_dev")
SMC_BASE_INI = "smc_smu_vp.ini"


@dataclass
class SmuBootConfig:
    """One SMU boot scenario.

    ``boot_image`` is staged in SMC SRAM at ``boot_image_offset``; ``manifest_offset`` is the
    manifest's offset in SMC SRAM, which ``dut.cluster.inject_manifest_offset`` publishes in
    place of an OCCP host (None for a boot that does not come from SMC SRAM).
    """

    name: str
    sep_rom_elf: Path
    smc_rom: Path
    lifecycle: str = "prod"
    boot_image: Optional[Path] = None
    boot_image_offset: int = 0x10000
    manifest_offset: Optional[int] = 0x11000
    spi_preload: Optional[Path] = None
    straps: Optional[int] = None
    bl1_status_names: Optional[Path] = None
    smc_knobs: List[Override] = field(default_factory=list)
    sep_knobs: List[Override] = field(default_factory=list)
    sim_time_ms: int = 300
    boot_timeout: float = 120.0

    def __post_init__(self):
        if self.lifecycle not in LIFECYCLES:
            raise ValueError(f"lifecycle must be one of {LIFECYCLES}, not {self.lifecycle!r}")


class SmuVpHarness(Harness):
    """Launch one :class:`SmuBootConfig` on smu-vp."""

    def __init__(
        self,
        config: SmuBootConfig,
        *,
        run_root: Path | None = None,
        smu_vp_bin: Path | None = None,
        stream: bool = False,
    ):
        super().__init__(config)
        self.smu_vp_bin = Path(smu_vp_bin) if smu_vp_bin else paths.smu_vp_bin()
        self.run_root = Path(run_root) if run_root else paths.LOGS_DIR
        self.run_dir = self.run_root / config.name
        self.stream = stream
        self.log_path = self.run_dir / "smu-vp.log"
        self.sep_overlay_path = self.run_dir / "sep.ini"
        self.smc_overlay_path = self.run_dir / "smc.ini"
        self._log_file = None

    # -- overlays -------------------------------------------------------------
    def _sep_overrides(self) -> List[Override]:
        cfg = self.config
        preload = paths.SMU_CONFIG_DIR / f"sep_efuse_{cfg.lifecycle}.preload"
        overrides: List[Override] = [
            ("string", "och_sep_ss1.configFile", str(paths.VEERISS_CONFIG.resolve())),
            ("string", FUSE_PRELOAD_KEY, str(preload.resolve())),
            ("string", "och_sep_ss1.otbn.algorithm_type", "rsa_3072"),
            ("string", "och_sep_ss1.traceFile", "/dev/null"),
        ]
        if cfg.spi_preload:
            overrides.append(
                ("string", "och_sep_ss1.spiPreload", str(Path(cfg.spi_preload).resolve()))
            )
        if cfg.bl1_status_names:
            overrides.append(
                (
                    "string",
                    "och_sep_ss1.scratch_cold.sep_status.bl1_names",
                    str(Path(cfg.bl1_status_names).resolve()),
                )
            )
        return [*overrides, *cfg.sep_knobs]

    def _smc_overrides(self) -> List[Override]:
        cfg = self.config
        overrides: List[Override] = [
            ("string", "dut.bootrom.init_file", str(Path(cfg.smc_rom).resolve())),
        ]
        if cfg.boot_image:
            overrides += [
                ("string", "dut.scratchpad_ram.init_file", str(Path(cfg.boot_image).resolve())),
                ("uint", "dut.scratchpad_ram.init_offset", cfg.boot_image_offset),
            ]
        if cfg.manifest_offset is not None:
            overrides.append(("uint", "dut.cluster.inject_manifest_offset", cfg.manifest_offset))
        if cfg.straps is not None:
            overrides.append(("uint", "dut.captured_straps", cfg.straps))
        return [*overrides, *cfg.smc_knobs]

    def prepare_run_dir(self):
        cfg = self.config
        if cfg.boot_image:
            size = Path(cfg.boot_image).stat().st_size
            if cfg.boot_image_offset + size > SMC_SRAM_SIZE_BYTES:
                raise HarnessError(
                    f"boot image ({size} bytes) at offset 0x{cfg.boot_image_offset:x} runs past "
                    "the SMC SRAM"
                )
        if self.run_dir.exists():
            shutil.rmtree(self.run_dir)
        self.run_dir.mkdir(parents=True)
        sep_base = stage_base_config(
            paths.SMU_CONFIG_DIR / f"sep_smu_{cfg.lifecycle}_config.ini", self.run_dir
        )
        smc_base = stage_base_config(paths.SMU_CONFIG_DIR / SMC_BASE_INI, self.run_dir)
        self.sep_overlay_path.write_text(render_overlay(sep_base, self._sep_overrides()))
        self.smc_overlay_path.write_text(render_overlay(smc_base, self._smc_overrides()))

    def argv(self) -> List[str]:
        return [
            self.smc_overlay_path.name,
            "none",
            self.sep_overlay_path.name,
            str(Path(self.config.sep_rom_elf).resolve()),
            str(self.config.sim_time_ms),
        ]

    # -- launch ---------------------------------------------------------------
    def _check_inputs(self):
        if not self.smu_vp_bin.is_file():
            raise HarnessError(
                f"smu-vp binary not found: {self.smu_vp_bin} (build it with `make smu-vp`)"
            )
        for label, path in (
            ("SEP ROM ELF", self.config.sep_rom_elf),
            ("SMC ROM image", self.config.smc_rom),
            ("boot image", self.config.boot_image),
        ):
            if path is not None and not Path(path).is_file():
                raise HarnessError(f"{label} not found: {path}")

    def spawn(self):
        self._check_inputs()
        self.prepare_run_dir()
        self._log_file = open(self.log_path, "w")
        self.child = pexpect.spawn(
            str(self.smu_vp_bin),
            self.argv(),
            cwd=str(self.run_dir),
            env=paths.vp_env(),
            encoding="utf-8",
            codec_errors="replace",
            timeout=self.config.boot_timeout,
            dimensions=(200, 400),
        )
        self.child.logfile_read = _Tee(self._log_file, sys.stdout if self.stream else None)
        return self

    def _close_log(self):
        if self._log_file is not None:
            try:
                self._log_file.flush()
                self._log_file.close()
            finally:
                self._log_file = None
