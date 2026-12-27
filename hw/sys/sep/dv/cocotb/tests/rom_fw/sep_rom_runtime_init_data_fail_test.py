# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A `.data` image whose `g_data_init` word is wrong halts the ROM with 0xB001.

rom.adoc SEP-ROM-CPU-060: "`rom_main()` shall begin by verifying the C runtime initialization
actually occurred — a known non-zero pattern in `.data` (`g_data_init == 0x12345678`) and a
zeroed `.bss` word (`g_bss_zero == 0`) — and shall treat any mismatch as a fatal error
(`ROM_ERR_RUNTIME_INIT_FAILED`, `0xB001`)."

The boot takes the SMC-SRAM manifest path. Once the reset entry retires, a parity-valid ROM
flip changes bit 0 of the word the reset stub copies into `g_data_init`, before the stub's
`.data` copy loop reads it. `.bss` is left alone, so the `.data` word is the only defect.

* CHK-DATA-FLIP-TOOK-EFFECT: the ROM word reads 0x12345678 before the flip and another value
  after it, the flip lands before the first `.data` copy store retires, and at the stub's
  RUNTIME_INIT_OK store, after the copy and before rom_main's load of `g_data_init`, the DCCM
  word holds the flipped value.
* CTRL-OTHER-SENTINEL: at the same point `g_bss_zero` reads 0.
* The fatal outcome of sep_rom_fatal_code_base with code 0xB001, measured from the first
  `.data` copy store; bl0_state.error_code is logged as OBS, since [S10] follows [S04].

Not graded: CPU-060's "begin by" order.
"""

from __future__ import annotations

import pyuvm
from cocotb.utils import get_sim_time
from rom_fw.sep_rom_fatal_code_base import (
    ITEM5_OBS,
    RESET_ENTRY,
    hx,
    ps,
    sep_rom_fatal_code_base,
)
from rom_fw.sep_rom_gate_ledger_base import dccm_word

DATA_INIT = 0x1234_5678
FLIP = 0x1


@pyuvm.test()
class sep_rom_runtime_init_data_fail_test(sep_rom_fatal_code_base):
    code = 0xB001
    item5 = ITEM5_OBS
    max_run_cycles = 1_200_000

    def load_addr(self) -> int:
        syms = self.img.syms
        return syms["__data_load_start"] + syms["g_data_init"] - syms["__data_start"]

    def extra_watch(self) -> set[int]:
        s = self.sites
        return {s.copy_store, s.init_ok, s.data_load, s.bss_load}

    async def inject(self, obs) -> None:
        await self.wait_hit(obs, RESET_ENTRY)
        self.flip = await self.patch_word(self.load_addr(), FLIP)
        await self.wait_hit(obs, self.sites.init_ok)
        syms = self.img.syms
        self.sentinels = (
            int(get_sim_time("ps")),
            dccm_word(syms["g_data_init"]),
            dccm_word(syms["g_bss_zero"]),
        )

    def grade(self, obs, chk) -> None:
        s = self.sites
        before, after, flip_t = getattr(self, "flip", (None, None, None))
        read_t, data, bss = getattr(self, "sentinels", (None, None, None))
        copy = obs.at(s.copy_store)
        load = obs.at(s.data_load)
        fault_t = copy[0].t_ps if copy else None
        chk.ok(
            "DATA-FLIP-TOOK-EFFECT",
            before == DATA_INIT
            and after == DATA_INIT ^ FLIP
            and flip_t is not None
            and fault_t is not None
            and flip_t < fault_t
            and read_t is not None
            and bool(load)
            and read_t < load[0].t_ps
            and data == after,
            load_word=hx(self.load_addr()),
            rom_before=hx(before),
            rom_after=hx(after),
            flip_ps=ps(flip_t),
            first_copy_ps=ps(fault_t),
            read_ps=ps(read_t),
            data_load_ps=ps(load[0].t_ps if load else None),
            g_data_init=hx(data),
        )
        chk.ctrl("OTHER-SENTINEL", bss == 0, g_bss_zero=hx(bss), read_ps=ps(read_t))
        self.grade_fatal(obs, chk, fault_t)
