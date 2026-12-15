# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC pre-sim hook: stage the CPU ROM init files of every cocotb leaf.

``tools/dv/run_dv.py`` calls :func:`stage` in the leaf's sim directory before the
simulator starts. It writes ``smc_rom_init.hex`` (single-target and dual ``u_dut``) and
``smc_bfm_rom_init.hex`` (dual ``u_bfm``), the init files ``tb/tb_top.sv`` names, from
the images ``+smc_rom_image`` and ``+smc_bfm_rom_image`` select; see ``smc_rom_init.py``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path


def _rom_init():
    path = Path(__file__).resolve().with_name("smc_rom_init.py")
    spec = importlib.util.spec_from_file_location("_smc_prestage_rom_init", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stage(item: str, seed: int, cwd, *, sim_args=None, root=None) -> None:
    """Write both SMC ROM init files and their record into ``cwd``."""
    rom = _rom_init()
    for line in rom.stage(item, cwd, sim_args, root, rom.SMC_INSTANCES):
        print(f"[dv_sim_prestage] ROM-IMAGE {line}", flush=True)
