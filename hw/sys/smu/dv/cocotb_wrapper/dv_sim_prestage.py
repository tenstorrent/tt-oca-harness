# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMU pre-sim hook: stage the time-0 images of every cocotb leaf.

``tools/dv/run_dv.py`` calls :func:`stage` in the leaf's sim directory before the
simulator starts. It writes the SEP boot ROM init file that ``tb/tb_wrapper_top.sv``
names, from the image ``+sep_boot_rom_image`` selects in the test's testlist args
(see :func:`_stage_sep_boot_rom`), and ``smc_rom_init.hex``, the init file it names
for the SMC's ROM, from the image ``+smc_rom_image`` selects (see
``hw/sys/smc/dv/cocotb/smc_rom_init.py``).
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
from pathlib import Path

_SEP_HOOK = Path(__file__).resolve().parents[3] / "sep" / "dv" / "cocotb" / "dv_sim_prestage.py"
_SMC_ROM_INIT = Path(__file__).resolve().parents[3] / "smc" / "dv" / "cocotb" / "smc_rom_init.py"


def _load_sep_hook():
    # Both hooks are named dv_sim_prestage, so the SEP one loads under its own name.
    spec = importlib.util.spec_from_file_location("sep_dv_sim_prestage", _SEP_HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rom_init():
    spec = importlib.util.spec_from_file_location("_smu_prestage_rom_init", _SMC_ROM_INIT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_sep = _load_sep_hook()

SEP_BOOT_ROM_INIT_FILE = _sep.BOOT_ROM_INIT_FILE
SEP_BOOT_ROM_RECORD_FILE = _sep.BOOT_ROM_RECORD_FILE
SEP_BOOT_ROM_SELECTOR = _sep.BOOT_ROM_SELECTOR


def _stage_sep_boot_rom(item: str, cwd, sim_args) -> None:
    """Write the SEP boot ROM image the leaf selects as the ROM's init file in ``cwd``.

    The staged file holds one word per line for every ROM word. A leaf that selects
    no image gets zero data words with valid parity. A selector with no value, or one that names no file,
    raises. Both outputs are removed first, so a failed stage leaves no init file
    and the bench ends the run at time 0. The record file names the source and the
    sha256 of the source and of the staged file.
    """
    cwd = Path(cwd)
    dst = cwd / SEP_BOOT_ROM_INIT_FILE
    record = cwd / SEP_BOOT_ROM_RECORD_FILE
    dst.unlink(missing_ok=True)
    record.unlink(missing_ok=True)
    rom = _sep._load_env_module("sep_rom_image", "sep_rom_image.py")
    width = rom.ROM_WORD_BITS
    args = sim_args or []
    if any(a == SEP_BOOT_ROM_SELECTOR or a.startswith(SEP_BOOT_ROM_SELECTOR + "=") for a in args):
        src = _sep._boot_rom_source(args, cwd)
        data = src.read_bytes()
        words = _sep.readmemh_words(
            data.decode("ascii"), rom.ROM_WORDS, width, rom.ROM_ZERO_WORD
        )
        source = f"source={src} source_sha256={hashlib.sha256(data).hexdigest()}"
    else:
        words = [rom.ROM_ZERO_WORD] * rom.ROM_WORDS
        source = "source=none source_sha256=none"
    tmp = cwd / f".{SEP_BOOT_ROM_INIT_FILE}.tmp.{os.getpid()}"
    tmp.write_text("".join(f"{w:0{width // 4}x}\n" for w in words), encoding="ascii")
    os.replace(tmp, dst)
    line = (
        f"item={item} {source} staged={dst.name} "
        f"staged_sha256={hashlib.sha256(dst.read_bytes()).hexdigest()} words={len(words)}"
    )
    record.write_text(line + "\n", encoding="ascii")
    print(f"[dv_sim_prestage] SEP-BOOT-ROM-IMAGE {line}", flush=True)


def _stage_smc_rom(item: str, cwd, sim_args, root) -> None:
    """Write the SMC ROM init file and its record into ``cwd``."""
    rom = _rom_init()
    for line in rom.stage(item, cwd, sim_args, root, rom.SMU_INSTANCES):
        print(f"[dv_sim_prestage] ROM-IMAGE {line}", flush=True)


def stage(item: str, seed: int, cwd, *, sim_args=None, root=None) -> None:
    """Write the time-0 images of the leaf into ``cwd``."""
    _stage_sep_boot_rom(item, cwd, sim_args)
    _stage_smc_rom(item, cwd, sim_args, root)
