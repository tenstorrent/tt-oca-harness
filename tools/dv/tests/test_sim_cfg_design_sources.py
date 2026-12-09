# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Design sources a DV sim_cfg lists by hand.

A DV build takes the design's RTL from the Bender targets it selects. A `sources` entry
from a design tree (`rtl/`, `regs/gen/`, `vendor/<org>/<repo>/upstream/`) compiles beside
that manifest: a file the manifest also names is declared twice, which VCS rejects, and a
file it lacks compiles on one bench but not in the subsystem's other filelists. The bench
lists such a file only when it instantiates or imports it itself, and BENCH_DESIGN_SOURCES
records why.

Run from the repository root:

    python3 -m unittest discover tools/dv/tests
"""

import re
import subprocess
import tomllib
import unittest
from collections.abc import Iterator
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
UPSTREAM = re.compile(r"^vendor/[^/]+/[^/]+/upstream/")
DESIGN_TREE = re.compile(r"(^|/)(rtl|regs/gen)/|^vendor/[^/]+/[^/]+/upstream/")

CROSS_TRIGGER_PORT_ADDRMAP = (
    "hw/ip/cross_trigger/cross_trigger_port/regs/gen/sv/cross_trigger_port_addrmap_pkg.sv"
)

GPIO_SHIM_SIM_CFG = "hw/ip/gpio/dv/gpio_shim_sim_cfg.toml"
GPIO_SHIM_NEED = (
    "gpio_shim_tb_unit instantiates gpio_shim as the DUT. No Bender target gives the shim "
    "and its closure without the smc target: the shim is in the SMC and SMU wrapper group, "
    "and gpio_pkg and prim_latch_n are in subsystem groups. The bench lists the closure in "
    "compile order."
)
GPIO_SHIM_SOURCES = (
    "hw/ip/gpio/rtl/gpio_pkg.sv",
    "hw/ip/gpio/rtl/gpio_shim_pkg.sv",
    "hw/ip/gpio/regs/gen/sv/gpio_ctrl_reg_pkg.sv",
    "hw/ip/gpio/regs/gen/sv/gpio_wrap_addrmap_pkg.sv",
    "hw/common/ocah_prim_generic/rtl/prim_latch_n.sv",
    "hw/common/ocah_prim/rtl/prim_axi_lite_err_slv.sv",
    "hw/ip/gpio/regs/gen/sv/gpio_ctrl_reg.sv",
    "hw/ip/gpio/rtl/gpio_shim.sv",
)

# (sim_cfg, source) -> what in the bench needs the file outside the Bender graph.
BENCH_DESIGN_SOURCES = {
    **{(GPIO_SHIM_SIM_CFG, source): GPIO_SHIM_NEED for source in GPIO_SHIM_SOURCES},
    (
        "hw/sys/sep/dv/sep_sim_cfg.toml",
        "hw/sys/smc/regs/gen/sv/smc_addrmap_pkg.sv",
    ): "tb_top sizes its SMC window checker from the SMC address map, and the SEP "
    "graph selects no smc target.",
    (
        "hw/sys/sep/dv/sep_sim_cfg.toml",
        "hw/ip/jtag/jtag_ptap/rtl/jtag_ic_reset_reg.sv",
    ): "tb_top instantiates the IC_RESET TDR; the TAP that holds it is outside the SEP DUT.",
    (
        "hw/sys/dtp/dv/dtp_sim_cfg.toml",
        CROSS_TRIGGER_PORT_ADDRMAP,
    ): "dtp_types reads the cross-trigger port CSR offsets; the Bender DUT layer carries "
    "only the register block.",
    (
        "hw/sys/smu/dv/smu_sim_cfg.toml",
        CROSS_TRIGGER_PORT_ADDRMAP,
    ): "The embedded DTP environment's dtp_types reads the cross-trigger port CSR offsets.",
}


def sim_cfgs() -> list[str]:
    """The repository's own DV run configurations, relative to the repository root."""
    try:
        listed = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "ls-files", "*_sim_cfg.toml"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise unittest.SkipTest(f"git ls-files unavailable: {exc}") from exc
    return [rel for rel in listed if not UPSTREAM.match(rel)]


def source_entries(node: object) -> Iterator[str]:
    """Every string in a `sources` list anywhere in a parsed configuration."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "sources" and isinstance(value, list):
                yield from (entry for entry in value if isinstance(entry, str))
            else:
                yield from source_entries(value)
    elif isinstance(node, list):
        for item in node:
            yield from source_entries(item)


def design_sources() -> set[tuple[str, str]]:
    found = set()
    for rel in sim_cfgs():
        config = tomllib.loads((REPO_ROOT / rel).read_text(encoding="utf-8"))
        found |= {(rel, entry) for entry in source_entries(config) if DESIGN_TREE.search(entry)}
    return found


class DesignSources(unittest.TestCase):
    def test_every_design_source_names_the_bench_need(self):
        unlisted = sorted(design_sources() - BENCH_DESIGN_SOURCES.keys())
        if unlisted:
            self.fail(
                "Take these from the owning Bender.yml, or add each to BENCH_DESIGN_SOURCES "
                "with what in the bench needs it:\n"
                + "\n".join(f"  {cfg}: {entry}" for cfg, entry in unlisted)
            )

    def test_every_listed_source_is_still_in_its_sim_cfg(self):
        stale = sorted(BENCH_DESIGN_SOURCES.keys() - design_sources())
        if stale:
            self.fail(
                "Remove from BENCH_DESIGN_SOURCES:\n"
                + "\n".join(f"  {cfg}: {entry}" for cfg, entry in stale)
            )

    def test_the_pattern_matches_design_trees_only(self):
        for path in (
            "hw/ip/uart/rtl/uart.sv",
            "hw/sys/smc/regs/gen/sv/smc_addrmap_pkg.sv",
            "vendor/lowRISC/opentitan/upstream/hw/ip/prim/rtl/prim_cdc_rand_delay.sv",
            "vendor/pulp-platform/axi/upstream/src/axi_cut.sv",
        ):
            self.assertTrue(DESIGN_TREE.search(path), path)
        for path in (
            "hw/sys/smc/dv/tb/smc_reset_sva.sv",
            "hw/common/dv/vip/ocah_axi_vip/interface/ocah_axi_if.sv",
            "hw/sys/sep/dv/shims/analog/entropy_ring_oscillator.sv",
            "vendor/lowRISC/opentitan/overlay/prim_shim.sv",
        ):
            self.assertIsNone(DESIGN_TREE.search(path), path)


if __name__ == "__main__":
    unittest.main()
