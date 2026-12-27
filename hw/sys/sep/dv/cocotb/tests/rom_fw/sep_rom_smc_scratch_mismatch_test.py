# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A scratch[7] read-back that differs from the pattern written halts the ROM with 0xA001.

rom.adoc, SMC Access Sanity Check: "Before any protocol decision depends on the SMC, the ROM
proves the outbound path works: four patterns (`0xA5A55A5A`, `0x12345678`, `0x00000000`,
`0xFFFFFFFF`) are written to scratch[7] and read back. [SEP-ROM-SMC-020] A read-back mismatch
is fatal (`ROM_ERR_SMC_SANITY_FAILED`, `0xA001`); the register shall be restored to zero on
success."

scratch[7] is at SMC window offset `0x39080 + 8·7` (tbl:smc_scratch), seen from the SEP at
`SEP_SMC_GLOBAL_BASE` `0x40000000` plus that offset (tbl:smc_window). The leaf takes that
address from the SystemRDL: `SMC_CPU_CTRL_SCRATCH_7` placed in the SMC window of the SEP memory
map. The boot takes the SMC-SRAM manifest path. The leaf watches the SEP to SMC AXI interface.
The seed chooses the second, third or fourth scratch[7] write in time; once the SMC agent's
memory holds that write's data, the leaf writes the data with bit 0 inverted into scratch[7]
through the agent's backdoor, before the agent returns the read-back.

* CTRL-SMC-RECORD-LIVE: the interface record holds the chosen write and a read of scratch[7]
  after it, and every read of scratch[7] is answered.
* CTRL-EARLIER-READBACKS: each scratch[7] read before the chosen write's read-back returns, with
  an OKAY response, the data of the scratch[7] write before it, and there is one such read per
  earlier write.
* CHK-SCRATCH7-FLIP-TOOK-EFFECT: the backdoor write lands after the chosen write and before the
  R beat of its read-back, which returns the backdoor data instead of the written pattern.
* OBS-LATER-SCRATCH7: scratch[7] accesses after that read-back, since whether the ROM stops at
  the first mismatch is not stated.
* The fatal outcome of sep_rom_fatal_code_base with code 0xA001, measured from the backdoor
  write; bl0_state.error_code is logged as OBS, since [S10] follows [S04].

Not graded: the order of the patterns and whether the ROM stops at the first mismatch, which
the SMC Access Sanity Check does not state; the restore to zero, a success-path clause; and a
mismatch on the first write and, per run, on the writes the seed does not choose, which the
run does not flip.
"""

from __future__ import annotations

import importlib.util
from collections import defaultdict
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from rom_fw.sep_rom_fatal_code_base import ITEM5_OBS, hx, ps, sep_rom_fatal_code_base

_SMC_REG_PY = Path(__file__).resolve().parents[5] / "smc" / "regs" / "gen" / "py" / "smc_reg.py"


def smc_window_addr(name: str) -> int:
    """SEP address of the SMC register ``name``: its SMC address within the SEP's SMC window."""
    # On sys.path once sep_reg_meta has added the generated register directory.
    import sep_memory_map

    spec = importlib.util.spec_from_file_location("smc_reg", _SMC_REG_PY)
    smc_reg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smc_reg)
    (win,) = [
        row
        for view in sep_memory_map.VIEWS.values()
        for row in view["rows"]
        if row["key"] == "logical:smc"
    ]
    return win["base"] + getattr(smc_reg, name) % win["aperture_size"]


SCRATCH7 = smc_window_addr("SMC_CPU_CTRL_SCRATCH_7__REG_ADDR")
CORRUPT = 0x1
WORD = 0xFFFF_FFFF
AXI_OKAY = 0
CHOICES = (2, 3, 4)


def _val(sig) -> int | None:
    v = sig.value
    return int(v) if v.is_resolvable else None


def _hs(bus, ch: str) -> bool:
    return _val(getattr(bus, f"{ch}valid")) == 1 and _val(getattr(bus, f"{ch}ready")) == 1


@pyuvm.test()
class sep_rom_smc_scratch_mismatch_test(sep_rom_fatal_code_base):
    code = 0xA001
    item5 = ITEM5_OBS
    max_run_cycles = 1_200_000

    async def inject(self, obs) -> None:
        self.k = self.rng.choice(CHOICES)
        self.chk.info("SCRATCH7-WRITE-CHOSEN", write=self.k)
        self.aw: list[tuple[int, int | None]] = []
        self.w: list[tuple[int, int | None, int | None]] = []
        self.ar: list[tuple[int, int | None, int | None]] = []
        self.r: list[tuple[int, int | None, int | None, int | None, int | None]] = []
        self.backdoor = None
        bus = cocotb.top.u_smc_axi_if
        mem = self.cfg.smc_mem
        target = None
        while True:
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            t = int(get_sim_time("ps"))
            if _hs(bus, "aw"):
                self.aw.append((t, _val(bus.awaddr)))
            if _hs(bus, "w"):
                self.w.append((t, _val(bus.wdata), _val(bus.wlast)))
            if _hs(bus, "ar"):
                self.ar.append((t, _val(bus.araddr), _val(bus.arid)))
            if _hs(bus, "r"):
                self.r.append((t, _val(bus.rdata), _val(bus.rid), _val(bus.rresp), _val(bus.rlast)))
            if self.backdoor is not None:
                continue
            if target is None:
                writes = self.scratch7_writes()
                if len(writes) >= self.k:
                    target = writes[self.k - 1][1]
            if target is not None and mem.read32(SCRATCH7) == target:
                mem.write32(SCRATCH7, target ^ CORRUPT)
                self.backdoor = (t, target, target ^ CORRUPT)
                self.chk.info(
                    "SCRATCH7-BACKDOOR", at_ps=t, was=hx(target), now=hx(target ^ CORRUPT)
                )

    def scratch7_writes(self) -> list[tuple[int, int | None]]:
        """(time, lane data) of each scratch[7] write; W bursts pair with AWs in order."""
        bursts, cur = [], []
        for beat in self.w:
            cur.append(beat)
            if beat[2] == 1:
                bursts.append(cur)
                cur = []
        out = []
        for (t_aw, addr), burst in zip(self.aw, bursts, strict=False):
            if addr is not None and addr & ~7 == SCRATCH7:
                _, data, _ = burst[0]
                out.append((max(t_aw, burst[-1][0]), None if data is None else data & WORD))
        return out

    def scratch7_reads(self) -> list[tuple[int, tuple | None]]:
        """(AR time, first R beat) of each scratch[7] read; same-ID reads return in AR order."""
        queues: dict[int | None, list] = defaultdict(list)
        for beat in self.r:
            queues[beat[2]].append(beat)
        out = []
        for t, addr, rid in self.ar:
            beat = queues[rid].pop(0) if queues[rid] else None
            if addr is not None and addr & ~7 == SCRATCH7:
                out.append((t, beat))
        return out

    def grade(self, obs, chk) -> None:
        k = getattr(self, "k", None)
        writes = self.scratch7_writes() if k else []
        reads = self.scratch7_reads() if k else []
        chosen_w = writes[k - 1] if k and len(writes) >= k else None
        after = [(t, b) for t, b in reads if chosen_w is not None and t > chosen_w[0]]
        chosen_r = after[0] if after else None
        chk.ctrl(
            "SMC-RECORD-LIVE",
            chosen_w is not None and chosen_r is not None and all(b for _, b in reads),
            scratch7_writes=len(writes),
            scratch7_reads=len(reads),
            unanswered=sum(1 for _, b in reads if b is None),
        )

        def last_write(t: int) -> int | None:
            prior = [d for tw, d in writes if tw < t]
            return prior[-1] if prior else None

        earlier = [(t, b) for t, b in reads if chosen_r is not None and t < chosen_r[0]]
        bad = [
            (t, b)
            for t, b in earlier
            if b is None or b[3] != AXI_OKAY or b[1] is None or b[1] & WORD != last_write(t)
        ]
        chk.ctrl(
            "EARLIER-READBACKS",
            k is not None and len(earlier) == k - 1 and not bad,
            pairs=[
                f"{hx(last_write(t))}->{hx(None if b is None or b[1] is None else b[1] & WORD)}"
                for t, b in earlier
            ],
        )

        back_t, target, corrupt = self.backdoor if getattr(self, "backdoor", None) else (None,) * 3
        beat = chosen_r[1] if chosen_r else None
        data = None if beat is None or beat[1] is None else beat[1] & WORD
        chk.ok(
            "SCRATCH7-FLIP-TOOK-EFFECT",
            back_t is not None
            and chosen_w is not None
            and back_t >= chosen_w[0]
            and beat is not None
            and back_t < beat[0]
            and target == chosen_w[1]
            and data == corrupt,
            chosen_write=k,
            written=hx(chosen_w[1] if chosen_w else None),
            write_ps=ps(chosen_w[0] if chosen_w else None),
            backdoor_ps=ps(back_t),
            backdoor_data=hx(corrupt),
            readback_ar_ps=ps(chosen_r[0] if chosen_r else None),
            readback_r_ps=ps(beat[0] if beat else None),
            readback_data=hx(data),
        )
        late_t = beat[0] if beat else None
        chk.obs(
            "LATER-SCRATCH7",
            writes=[hx(d) for t, d in writes if late_t is not None and t > late_t],
            reads=[
                hx(None if b is None or b[1] is None else b[1] & WORD)
                for t, b in reads
                if late_t is not None and t > late_t
            ],
        )
        self.grade_fatal(obs, chk, back_t)
