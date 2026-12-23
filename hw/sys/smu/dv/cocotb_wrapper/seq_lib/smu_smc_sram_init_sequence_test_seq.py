# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC scratchpad zero-fill: its completion pin, the core hold and the first ROM read.

Spec: hw/sys/smc/doc/cpu.adoc Reset and Boot; hw/sys/smu/doc/port_table.adoc
smc_init_mem_done_o and smc_disable_sram_auto_init_i rows; hw/sys/smu/boot/doc/index.adoc
SMU-BOOT-HW-030 (unless SRAM auto-initialization is disabled, the SMC cores stay in reset until
the scratchpad zero-fill completes).

The fill depth comes from hw/sys/smc/doc/cpu.adoc: each of the 32 scratchpad banks holds 4096
64-bit entries and has one memory port, so a whole fill writes each bank at least 4096 times.
smc_scratch_bank_write_min_o is the write count of the least-written bank. The bench does not
check that the writes of a bank go to different entries.

One sampler reads smc_init_mem_done_o, smc_scratch_write_count_dv_o (clocks in which any bank is
written), smc_scratch_bank_write_min_o and smc_rom_read_count_o on
every clk_smu_i edge from before the shared bring-up, together with smc_int_rst_core_n_o, the
per-hart reset of each Rocket tile (int_rst_core_n, hw/sys/smc/doc/clk_rst.adoc). On a
four-state simulator those pins are X until the first reset release, so edges before the first
resolvable sample carry no record; an X after that is a failure. The only stimulus is a second
cold reset on rst_cold_ni. The done level during that reset is logged and not compared.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge

SAMPLER_BOUND = 1_200_000
DONE_BOUND = 400_000
POST_RISE_CYCLES = 64
RESET_HOLD_REF_EDGES = 600
# hw/sys/smc/doc/cpu.adoc: "Each bank holds 4096 entries (32 KiB)".
BANK_ENTRIES = 4096
ALL_HARTS = 0xF
SITE_NAMES = (
    "S1_sampler",
    "S2_done_rise_boot1",
    "S3_first_rom_read",
    "S4_done_rise_boot2",
    "S4_core_release_boot2",
    "S4_post_rise_boot2",
)


def _rd(sig, name: str) -> int:
    val = sig.value
    if not val.is_resolvable:
        raise AssertionError(f"X/Z sample on {name}: {val}")
    return int(val)


def _resolvable(*sigs) -> bool:
    return all(sig.value.is_resolvable for sig in sigs)


class smu_smc_sram_init_sampler:
    """Per-clk_smu_i record of the done pin, the core resets and the bench counters.

    The counters are the zero-fill writes, the writes of the least-written bank and the ROM reads.
    """

    def __init__(self) -> None:
        dut = cocotb.top
        self.dut = dut
        self.stop = False
        self.edges = 0
        self.done = 0
        self.writes = 0
        self.writes_prev = 0
        self.bank_min = 0
        self.rom = 0
        self.rises: list[int] = []
        self.writes_at_rise: list[int] = []
        self.writes_after: dict[int, int] = {}
        self.rom_at_rise: list[int] = []
        self.first_rom: tuple[int, int] | None = None
        self.core = 0
        # The next three are per boot, keyed by the done rises seen so far (0 = first boot).
        # Edges where done is low and a core reset is released (SMU-BOOT-HW-030 violations).
        self.core_free_before_done: dict[int, list[tuple[int, int, int]]] = {}
        # Edges where done is low and the zero-fill write count rises: all of them, and those with
        # every core reset asserted.
        self.sweep_edges: dict[int, int] = {}
        self.sweep_edges_held: dict[int, int] = {}
        # Each edge where the core resets leave 0: (edge, done, write count, hart mask, write count
        # of the least-written bank).
        self.core_releases: list[tuple[int, int, int, int, int]] = []
        self.expired = 0
        self.task = None

    def arm(self) -> None:
        self.task = cocotb.start_soon(self._run())

    async def _run(self) -> None:
        dut = self.dut
        prev = None
        for k in range(SAMPLER_BOUND):
            await RisingEdge(dut.clk_smu_i)
            if prev is None and not _resolvable(
                dut.smc_init_mem_done_o,
                dut.smc_scratch_write_count_dv_o,
                dut.smc_scratch_bank_write_min_o,
                dut.smc_rom_read_count_o,
                dut.smc_int_rst_core_n_o,
            ):
                self.edges = k + 1
                continue
            self.done = _rd(dut.smc_init_mem_done_o, "smc_init_mem_done_o")
            self.writes = _rd(dut.smc_scratch_write_count_dv_o, "smc_scratch_write_count_dv_o")
            self.bank_min = _rd(dut.smc_scratch_bank_write_min_o, "smc_scratch_bank_write_min_o")
            self.rom = _rd(dut.smc_rom_read_count_o, "smc_rom_read_count_o")
            prev_core = self.core if prev is not None else 0
            prev_writes = self.writes_prev if prev is not None else self.writes
            self.core = _rd(dut.smc_int_rst_core_n_o, "smc_int_rst_core_n_o")
            self.writes_prev = self.writes
            self.edges = k + 1
            boot = len(self.rises)
            if self.done == 0 and self.core != 0:
                self.core_free_before_done.setdefault(boot, []).append((k, self.core, self.writes))
            if self.done == 0 and self.writes > prev_writes:
                self.sweep_edges[boot] = self.sweep_edges.get(boot, 0) + 1
                held = self.sweep_edges_held.get(boot, 0)
                self.sweep_edges_held[boot] = held + int(self.core == 0)
            if prev == 0 and self.done == 1:
                self.rises.append(k)
                self.writes_at_rise.append(self.writes)
                self.rom_at_rise.append(self.rom)
            if prev_core == 0 and self.core != 0:
                self.core_releases.append((k, self.done, self.writes, self.core, self.bank_min))
            for idx, rise in enumerate(self.rises):
                if k == rise + POST_RISE_CYCLES:
                    self.writes_after[idx] = self.writes
            if self.first_rom is None and self.rom:
                self.first_rom = (k, self.rom)
            prev = self.done
            if self.stop:
                return
        self.expired = 1
        raise AssertionError(f"TIMEOUT S1_sampler: still running after {SAMPLER_BOUND} clk_smu")


class smu_smc_sram_init_sequence_test_seq:
    """smc_init_mem_done_o across two cold boots with the automatic initialization enabled."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.sb = test.env.scoreboard
        self.sampler = test.sampler
        self.sites = {
            name: {"bound": 0, "count": 0, "last": "none", "expired": 0} for name in SITE_NAMES
        }

    def _log(self, msg: str) -> None:
        cocotb.log.info(msg)

    def _mark(self, step: str, text: str) -> None:
        self._log(f"STEP {step}: {text}")

    def _state(self) -> str:
        s = self.sampler
        return f"done={s.done} writes={s.writes} rom={s.rom} rises={len(s.rises)}"

    async def _wait(self, site: str, cond) -> int:
        """clk_smu_i edges until cond() holds, under DONE_BOUND, recording the last state."""
        rec = self.sites[site]
        rec["bound"] = DONE_BOUND
        rec["last"] = self._state()
        for n in range(DONE_BOUND):
            if cond():
                rec["count"] = n
                rec["last"] = self._state()
                return n
            await RisingEdge(self.dut.clk_smu_i)
        rec["count"] = DONE_BOUND
        rec["last"] = self._state()
        rec["expired"] = 1
        raise AssertionError(f"TIMEOUT {site}: bound {DONE_BOUND} clk_smu, last {rec['last']}")

    def _core_hold(self, boot: str, idx: int, start: int, base: int) -> None:
        """SMU-BOOT-HW-030: core resets held over the whole zero-fill of boot idx, released after.

        start is the edge the boot begins at, so a release ahead of the done rise is compared and
        not waited past. base is the least-written bank's count before the fill. The depth compare
        does not use the done pin, so a fill that reports completion early fails it.
        """
        s = self.sampler
        rise = s.rises[idx]
        first = next((r for r in s.core_releases if r[0] >= start), None)
        free = s.core_free_before_done.get(idx, [])
        sweep = s.sweep_edges.get(idx, 0)
        held = s.sweep_edges_held.get(idx, 0)
        depth = first[4] - base if first is not None else None
        harts = first[3] if first is not None else 0
        self._log(
            f"CHK-BOOT-INIT-CORE-HOLD {boot}: done rise cycle={rise} "
            f"first core release cycle={first[0] if first else None} hart mask=0x{harts:x} "
            f"least-written bank at release={depth} minimum={BANK_ENTRIES} "
            f"write count {POST_RISE_CYCLES} clk_smu after the rise={s.writes_after[idx]} "
            f"write edges with done low={sweep} held={held} "
            f"core free with done low={free[:4]}"
        )
        sb = self.sb
        sb.expect_eq(
            f"{boot}: no edge with smc_init_mem_done_o low and a core reset released, every "
            "zero-fill write edge with the pin low has all four core resets asserted, the first "
            "core release is at or after the done rise with done high and no write between the "
            f"two, it releases all four harts, every bank has taken at least {BANK_ENTRIES} "
            f"writes by then, and the write count is unchanged {POST_RISE_CYCLES} clk_smu after "
            "the rise",
            (
                len(free),
                sweep > 0,
                held == sweep,
                first is not None and first[0] >= rise,
                first is not None and first[1] == 1,
                first is not None and first[2] == s.writes_at_rise[idx],
                harts,
                depth is not None and depth >= BANK_ENTRIES,
                s.writes_after[idx] == s.writes_at_rise[idx],
            ),
            (0, True, True, True, True, True, ALL_HARTS, True, True),
            evidence="BOOT_INIT_CORE_HOLD",
        )

    async def run(self) -> None:
        dut = self.dut
        sb = self.sb
        s = self.sampler

        # S1: sampler armed before the bring-up; automatic initialization enabled.
        await self.test.cfg.reset_done.wait()
        self._mark("S1", "sampler armed before the bring-up, no scratch RAM preload")
        sb.expect_true(
            "no +smc_scratch_ram_hex image, so the wrapper leaves smc_disable_sram_auto_init_i low",
            cocotb.plusargs.get("smc_scratch_ram_hex") is None,
        )

        # S2: one done rise per cold boot, after the last zero-fill write.
        self._mark("S2", "first done rise and the write count 64 clk_smu later")
        await self._wait("S2_done_rise_boot1", lambda: bool(s.rises) and 0 in s.writes_after)
        rise1 = s.rises[0]
        at_rise = s.writes_at_rise[0]
        after = s.writes_after[0]
        self._log(
            f"CELL done_single_rise smc_init_mem_done_o={s.done} rises={len(s.rises)} cycle={rise1}"
        )
        self._log(f"CELL done_after_last_write smc_scratch_write_count_dv_o={at_rise}/{after}")
        sb.expect_eq(
            "one done rise, writes above 0 at the rise and unchanged 64 cycles later, done high",
            (len(s.rises), at_rise > 0, after == at_rise, s.done),
            (1, True, True, 1),
            evidence="BOOT_INIT_DONE_ONCE",
        )

        # S3: no ROM read before the rise, the first one after it.
        self._mark("S3", "ROM read counter zero until the done rise, first read after it")
        await self._wait("S3_first_rom_read", lambda: s.first_rom is not None)
        first_cycle, first_val = s.first_rom
        self._log(
            f"CELL no_rom_read_before_init_done smc_rom_read_count_o={s.rom_at_rise[0]} "
            f"at the rise cycle={rise1}"
        )
        self._log(
            f"CELL first_rom_read_after_init_done smc_rom_read_count_o={first_val} "
            f"cycle={first_cycle}"
        )
        sb.expect_eq(
            "ROM read counter is 0 at the rise and its first increment is later than the rise",
            (s.rom_at_rise[0], first_cycle > rise1),
            (0, True),
            evidence="BOOT_INIT_BEFORE_FETCH",
        )
        self._core_hold("boot 1", 0, 0, 0)

        # S4: second cold boot re-arms the indication.
        self._mark("S4", "second cold reset, hold, release, second done rise")
        dut.rst_cold_ni.value = 0
        for _ in range(RESET_HOLD_REF_EDGES):
            await RisingEdge(dut.clk_ref_i)
        done_in_reset = _rd(dut.smc_init_mem_done_o, "smc_init_mem_done_o")
        primary = _rd(dut.rst_primary_smc_clk_n_o, "rst_primary_smc_clk_n_o")
        writes_in_reset = _rd(dut.smc_scratch_write_count_dv_o, "smc_scratch_write_count_dv_o")
        bank_min_in_reset = _rd(dut.smc_scratch_bank_write_min_o, "smc_scratch_bank_write_min_o")
        self._log(
            f"CHK-BOOT-INIT-REARM: done_during_reset={done_in_reset} primary_smc={primary} "
            f"write_count={writes_in_reset}"
        )
        start2 = s.edges
        dut.rst_cold_ni.value = 1
        await self._wait("S4_done_rise_boot2", lambda: len(s.rises) >= 2)
        rise2 = s.rises[1]
        writes2 = s.writes_at_rise[1]
        self._log(
            f"CELL second_cold_boot_rearm smc_init_mem_done_o={s.done} rises={len(s.rises)} "
            f"cycle={rise2} writes={writes_in_reset}->{writes2}"
        )
        sb.expect_eq(
            "second done rise after the writes restarted, done high",
            (len(s.rises), writes2 > writes_in_reset, s.done),
            (2, True, 1),
            evidence="BOOT_INIT_REARM",
        )
        await self._wait("S4_core_release_boot2", lambda: s.core_releases[-1][0] >= start2)
        await self._wait("S4_post_rise_boot2", lambda: 1 in s.writes_after)
        self._core_hold("boot 2", 1, start2, bank_min_in_reset)
        s.stop = True
        await s.task
        rec = self.sites["S1_sampler"]
        rec.update(
            bound=SAMPLER_BOUND,
            count=s.edges,
            last=self._state(),
            expired=s.expired,
        )

        # S5: timeout records.
        self._mark("S5", "TIMEOUT: bounded waits and last state")
        for site, r in self.sites.items():
            state = "EXPIRED" if r["expired"] else "ok"
            self._log(
                f"TIMEOUT-PATH {site}: bound={r['bound']} {state} "
                f"count={r['count']} last={r['last']}"
            )
        expired = sum(r["expired"] for r in self.sites.values())
        self._log(f"CHK-TIMEOUT-PATHS: sites={len(self.sites)} expired={expired}")
        sb.expect_eq("expired TIMEOUT-PATH records", expired, 0, evidence="CHK_TIMEOUT_PATHS")
        sb.expect_eq(
            "bounded wait sites named by the test steps",
            sorted(self.sites),
            [
                "S1_sampler",
                "S2_done_rise_boot1",
                "S3_first_rom_read",
                "S4_core_release_boot2",
                "S4_done_rise_boot2",
                "S4_post_rise_boot2",
            ],
        )
        dut.rst_cold_ni.value = 1
