# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

from pathlib import Path

import pytest
from sepvp import paths
from sepvp.harness import HarnessError
from sepvp.smu_harness import SmuBootConfig, SmuVpHarness

pytestmark = pytest.mark.hostonly

needs_model_configs = pytest.mark.skipif(
    not (paths.SMU_CONFIG_DIR / "sep_smu_prod_config.ini").is_file(),
    reason="the model submodule has no PROD SMU configuration",
)


def _config(tmp_path: Path, **kw) -> SmuBootConfig:
    sep_elf = tmp_path / "boot_rom.elf"
    smc_rom = tmp_path / "smc_rom.bin"
    image = tmp_path / "image.bin"
    for f in (sep_elf, smc_rom, image):
        f.write_bytes(b"\0" * 64)
    defaults = dict(name="case", sep_rom_elf=sep_elf, smc_rom=smc_rom, boot_image=image)
    defaults.update(kw)
    return SmuBootConfig(**defaults)


def _staged(tmp_path, **kw):
    harness = SmuVpHarness(_config(tmp_path, **kw), run_root=tmp_path / "runs")
    harness.prepare_run_dir()
    return harness


@needs_model_configs
def test_prod_run_stages_the_prod_configuration(tmp_path):
    h = _staged(tmp_path)
    sep = h.sep_overlay_path.read_text()
    assert "@include sep_smu_prod_config.ini" in sep
    assert (h.run_dir / "sep_smu_config.ini").is_file()
    assert (h.run_dir / "efuse_vp.ini").is_file()
    preload = (paths.SMU_CONFIG_DIR / "sep_efuse_prod.preload").resolve()
    assert f"och_sep_ss1.sep_efuse.fuse_preload_file : {preload}" in sep
    assert f"och_sep_ss1.configFile : {paths.VEERISS_CONFIG.resolve()}" in sep


@needs_model_configs
def test_test_dev_run_stages_the_test_dev_configuration(tmp_path):
    sep = _staged(tmp_path, lifecycle="test_dev").sep_overlay_path.read_text()
    assert "@include sep_smu_test_dev_config.ini" in sep
    assert "sep_efuse_test_dev.preload" in sep


def test_unknown_lifecycle_is_refused(tmp_path):
    with pytest.raises(ValueError, match="lifecycle"):
        _config(tmp_path, lifecycle="rma")


@needs_model_configs
def test_smc_overlay_stages_the_rom_image_and_manifest(tmp_path):
    h = _staged(tmp_path)
    smc = h.smc_overlay_path.read_text()
    assert "@include smc_smu_vp.ini" in smc
    assert f"dut.bootrom.init_file : {(tmp_path / 'smc_rom.bin').resolve()}" in smc
    assert f"dut.scratchpad_ram.init_file : {(tmp_path / 'image.bin').resolve()}" in smc
    assert "dut.scratchpad_ram.init_offset : 65536" in smc
    assert "dut.cluster.inject_manifest_offset : 69632" in smc
    assert "captured_straps" not in smc


@needs_model_configs
def test_spi_boot_has_no_sram_image_or_manifest(tmp_path):
    flash = tmp_path / "flash.hex"
    flash.write_text("@0\n00\n")
    h = _staged(tmp_path, boot_image=None, manifest_offset=None, spi_preload=flash, straps=1 << 25)
    smc = h.smc_overlay_path.read_text()
    assert "scratchpad_ram" not in smc and "inject_manifest_offset" not in smc
    assert f"dut.captured_straps : {1 << 25}" in smc
    assert f"och_sep_ss1.spiPreload : {flash.resolve()}" in h.sep_overlay_path.read_text()


@needs_model_configs
def test_knobs_and_status_names_reach_their_overlays(tmp_path):
    names = tmp_path / "sep_bl1_status.h"
    names.write_text("#define SEP_BL1_STARTED 0x0100\n")
    h = _staged(
        tmp_path,
        bl1_status_names=names,
        smc_knobs=[("bool", "dut.cluster.drop_park_request", True)],
        sep_knobs=[("string", "och_sep_ss1.test.warm_reset_on_status", "0x2:0x10B")],
    )
    assert "dut.cluster.drop_park_request : true" in h.smc_overlay_path.read_text()
    sep = h.sep_overlay_path.read_text()
    assert "och_sep_ss1.test.warm_reset_on_status : 0x2:0x10B" in sep
    assert f"och_sep_ss1.scratch_cold.sep_status.bl1_names : {names.resolve()}" in sep


@needs_model_configs
def test_argv_runs_the_sep_rom_with_no_smc_elf(tmp_path):
    h = _staged(tmp_path, sim_time_ms=123)
    assert h.argv() == [
        h.smc_overlay_path.name,
        "none",
        h.sep_overlay_path.name,
        str((tmp_path / "boot_rom.elf").resolve()),
        "123",
    ]


@needs_model_configs
def test_boot_image_past_the_sram_is_refused(tmp_path):
    big = tmp_path / "big.bin"
    big.write_bytes(b"\0" * 0x100000)
    with pytest.raises(HarnessError, match="SMC SRAM"):
        _staged(tmp_path, boot_image=big)


def test_missing_smu_vp_is_reported(tmp_path):
    h = SmuVpHarness(
        _config(tmp_path), run_root=tmp_path / "runs", smu_vp_bin=tmp_path / "no-smu-vp"
    )
    with pytest.raises(HarnessError, match="smu-vp binary not found"):
        h.spawn()
