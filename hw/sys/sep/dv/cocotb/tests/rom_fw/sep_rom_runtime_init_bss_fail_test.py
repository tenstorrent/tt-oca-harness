# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A non-zero `g_bss_zero` after the `.bss` clear halts the ROM with 0xB001.

rom.adoc SEP-ROM-CPU-060: "`rom_main()` shall begin by verifying the C runtime initialization
actually occurred — a known non-zero pattern in `.data` (`g_data_init == 0x12345678`) and a
zeroed `.bss` word (`g_bss_zero == 0`) — and shall treat any mismatch as a fatal error
(`ROM_ERR_RUNTIME_INIT_FAILED`, `0xB001`)."

The boot takes the SMC-SRAM manifest path. When the reset stub's `.bss` clear loop has
retired its fifth store, so the store that cleared `g_bss_zero` has landed, an ECC-consistent
TCM flip sets bit 0 of `g_bss_zero` in the DCCM. `.data` is left alone, so the `.bss` word is
the only defect.

* CHK-BSS-FLIP-TOOK-EFFECT: the clear loop's store to `g_bss_zero` retires before the flip;
  the word reads 0 before the flip and another value after it; the flip lands before
  rom_main's load of `g_bss_zero` retires; and at the stub's RUNTIME_INIT_OK store, before
  that load, the DCCM word is still non-zero. No clear-loop store to it with a resolved
  address retires after the flip, a term that supplements that DCCM read.
* CTRL-OTHER-SENTINEL: at the same point `g_data_init` reads 0x12345678.
* The fatal outcome of sep_rom_fatal_code_base with code 0xB001, measured from the flip;
  bl0_state.error_code is logged as OBS, since [S10] follows [S04].

Not graded: CPU-060's "begin by" order.
"""

from __future__ import annotations

import pyuvm
from cocotb.utils import get_sim_time
from rom_fw.sep_rom_fatal_code_base import ITEM5_OBS, hx, ps, sep_rom_fatal_code_base
from rom_fw.sep_rom_gate_ledger_base import dccm_word

DATA_INIT = 0x1234_5678
FLIP = 0x1
WORD = 0xFFFF_FFFF
# The clear loop's first store is g_bss_zero's; four more retire before the flip.
CLEARS_BEFORE_FLIP = 5


@pyuvm.test()
class sep_rom_runtime_init_bss_fail_test(sep_rom_fatal_code_base):
    code = 0xB001
    item5 = ITEM5_OBS
    max_run_cycles = 1_200_000

    def extra_watch(self) -> set[int]:
        s = self.sites
        return {s.clear_store, s.init_ok, s.data_load, s.bss_load}

    async def inject(self, obs) -> None:
        bss = self.img.syms["g_bss_zero"]
        await self.wait_hit(obs, self.sites.clear_store, CLEARS_BEFORE_FLIP)
        before, after = await self.dccm_flip(bss, FLIP)
        self.flip = (before & WORD, after & WORD, int(get_sim_time("ps")))
        await self.wait_hit(obs, self.sites.init_ok)
        syms = self.img.syms
        self.sentinels = (
            int(get_sim_time("ps")),
            dccm_word(syms["g_data_init"]),
            dccm_word(bss),
        )

    def grade(self, obs, chk) -> None:
        s = self.sites
        bss_addr = self.img.syms["g_bss_zero"]
        before, after, flip_t = getattr(self, "flip", (None, None, None))
        read_t, data, bss = getattr(self, "sentinels", (None, None, None))
        cleared = [r for r in obs.at(s.clear_store) if r.mem_addr == bss_addr]
        late = [r for r in cleared if flip_t is None or r.t_ps > flip_t]
        load = obs.at(s.bss_load)
        chk.ok(
            "BSS-FLIP-TOOK-EFFECT",
            flip_t is not None
            and bool(cleared)
            and cleared[0].t_ps < flip_t
            and not late
            and before == 0
            and after not in (None, 0)
            and bool(load)
            and flip_t < load[0].t_ps
            and read_t is not None
            and read_t < load[0].t_ps
            and bss not in (None, 0),
            clear_store_ps=ps(cleared[0].t_ps if cleared else None),
            clear_stores_after_flip=len(late),
            flip_ps=ps(flip_t),
            dccm_before=hx(before),
            dccm_after=hx(after),
            bss_load_ps=ps(load[0].t_ps if load else None),
            read_ps=ps(read_t),
            g_bss_zero=hx(bss),
        )
        chk.ctrl("OTHER-SENTINEL", data == DATA_INIT, g_data_init=hx(data), read_ps=ps(read_t))
        self.grade_fatal(obs, chk, flip_t)
