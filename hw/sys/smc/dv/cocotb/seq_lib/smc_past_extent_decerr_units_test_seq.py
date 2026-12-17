# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Past-extent and last-aperture-word response of the DECERR write units over SEP_IN.

Spec sources: smc.rdl ocah_past_extent_resp placements, memmap.adoc Address Space Organization.

The units are the four cluster watchdogs: each shares its 4 KiB page with its siblings, so the
word past its registers has no owner inside its 1 KiB window and the generated map states DECERR
with 0xBADCAB1E for it. A register block that owns its whole page answers SLVERR past its
registers, and the mailbox fills its aperture; those units are pinned below as outside this leaf
and are probed by smc_past_extent_slverr_units_test and smc_reg_island_boundary_sweep_test.

The watchdog is unlocked through KEY before the two writes of each unit. wdt.rdl: "Each effective
write to a register other than KEY locks the watchdog, and changes no field if it was already
locked", and KEY "returns 1 if key has been written to it and it is unlocked, 0 otherwise". A
locked watchdog would keep CMP whether or not a write reached it, so the unchanged CMP is graded
with the unit unlocked, and KEY must still read 1 after each refused write: a write that reached
any register but KEY would have locked the unit. The sequence then writes CMP its own value, which
must lock the unit again (KEY reads 0), the control that the KEY compare can tell a landed write.
"""

from __future__ import annotations

import cocotb
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import (
    LOCAL_BASE_RESET,
    _component_row,
    generated_decoded_extent,
    generated_past_extent_resp,
    generated_window,
    smc_addr,
)
from .smc_csr_seq_utils import SmcCsrSeq

AXI_RESP_DECERR = 3
WRITE_PATTERN = 0xA5A55A5A
FUSE_WAIT_BOUND_SMC_CYCLES = 200_000
AXI_TIMEOUT_NS = 50_000
_RESP_NAMES = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}

WDT_CORES = (0, 1, 2, 3)
WDT_UNITS = tuple(f"smc_cluster_wdt_wrap.core{n}_wdt" for n in WDT_CORES)
WDT_CMP = tuple(
    smc_addr(f"SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE{n}_WDT_CMP_BASE_ADDR") for n in WDT_CORES
)
WDT_KEY = tuple(
    smc_addr(f"SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE{n}_WDT_KEY_BASE_ADDR") for n in WDT_CORES
)
# wdt.rdl, KEY: the magic key that unlocks the watchdog, and the two values KEY reads.
WDT_KEY_MAGIC = 0x51F15E
WDT_KEY_UNLOCKED = 1
WDT_KEY_LOCKED = 0
# Accesses per unit: CMP before, KEY write and read, four per probed address (read, write,
# KEY, CMP), then the CMP write, KEY read and CMP read of the relock.
ACCESSES_PER_UNIT = 14
for _unit in WDT_UNITS:
    assert generated_past_extent_resp(_unit) == ("DECERR", "DECERR"), (
        f"{_unit}: the generated map states {generated_past_extent_resp(_unit)} past its extent"
    )

# Units whose words past the registers answer from the owning block, not from a decoder.
SLVERR_PAGE_OWNERS = ("dma_ctrl", "zeroer_ctrl", "dfx_ctrl", "smc_cpu_ctrl")
for _unit in SLVERR_PAGE_OWNERS:
    assert generated_past_extent_resp(_unit) == ("SLVERR", "SLVERR"), (
        f"{_unit}: the generated map states {generated_past_extent_resp(_unit)} past its extent"
    )
assert _component_row("smc_mailbox")["past_response"] is None, (
    "the mailbox row states a past-extent response"
)
_MBOX_FIRST, _MBOX_LAST = generated_window("smc_mailbox")
assert _MBOX_FIRST + generated_decoded_extent("smc_mailbox") == _MBOX_LAST + 1, (
    "the mailbox decoded extent stops short of its aperture"
)

_STEPS = ("S1", "S2")
_CHECKERS = ("CHK-PAST-EXTENT-WDT",)


class smc_past_extent_decerr_units_test_seq(SmcCsrSeq):
    """Probe the past-extent and last-word addresses of each DECERR unit on SEP_IN."""

    def __init__(self, name: str = "smc_past_extent_decerr_units_test_seq") -> None:
        super().__init__(name)
        self._stamps: list[tuple[str, int]] = []
        self._chk_marks: list[tuple[str, int]] = []
        self.fuse_state = "not waited"

    def _mark_step(self, step_id: str) -> None:
        self._stamps.append((step_id, int(get_sim_time("ps"))))

    def _log_chk(self, chk_id: str, text: str) -> None:
        cocotb.log.info("%s: %s", chk_id, text)
        self._chk_marks.append((chk_id, int(get_sim_time("ps"))))

    async def _read_past(self, label: str, addr: int, want: int) -> int:
        item = SmcSysAxiItem(f"rd_{label}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = 4
        item.allow_error = True
        item.expect_error = True
        item.expected_resp = AXI_RESP_DECERR
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code == AXI_RESP_DECERR, (
            f"{label} @ 0x{addr:08x}: rresp {item.resp_code}, want DECERR (rdata 0x{item.rdata:x})"
        )
        got = item.rdata & 0xFFFF_FFFF
        assert got == want, f"{label} @ 0x{addr:08x}: rdata 0x{got:08x}, want 0x{want:08x}"
        return got

    async def _write_past(self, label: str, addr: int) -> int:
        item = SmcSysAxiItem(f"wr_{label}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = 4
        item.wdata = WRITE_PATTERN
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None, f"{label} @ 0x{addr:08x}: no bresp recorded"
        return item.resp_code

    async def _probe_unit(
        self, unit: str, tag: str, live: list[tuple[str, int]], key: int
    ) -> tuple[str, list[str]]:
        """Probe the past-extent and last-aperture words of ``unit``.

        Every access is registered as an expected DECERR address first. ``live`` is
        the (label, address) list of registers read before and after each write, and
        ``key`` the address of the unit's KEY register: the unit is unlocked before the
        writes, so a write that landed in a live register would change it.
        """
        first, last = generated_window(unit)
        window_first = LOCAL_BASE_RESET + first
        window_last = LOCAL_BASE_RESET + last
        extent = generated_decoded_extent(unit)
        assert extent % 4 == 0, f"{unit}: decoded extent 0x{extent:x} not on a 4-byte boundary"
        rresp_name, bresp_name = generated_past_extent_resp(unit)
        assert rresp_name == "DECERR", f"{unit}: RDL past-extent rresp {rresp_name}"
        past_rdata = _component_row(unit)["past_response"]["rdata"]
        past = window_first + extent
        top = window_last & ~0x3
        assert window_first < past < top, f"{unit}: past 0x{past:x} top 0x{top:x} not ordered"
        self.env.axi_monitor.expected_decerr_addrs.update((past, top))
        before = {}
        for lbl, addr in live:
            before[lbl] = await self.csr_read(f"{tag}_{lbl}_PRE", addr)
        # Document-stated (wdt.rdl, KEY): the magic key unlocks the unit and KEY reads 1.
        await self.csr_write(f"{tag}_KEY_UNLOCK", key, WDT_KEY_MAGIC)
        await self.csr_read(f"{tag}_KEY_UNLOCKED", key, expected=WDT_KEY_UNLOCKED)
        bresps = []
        for where, addr in (("PAST", past), ("TOP", top)):
            rdata = await self._read_past(f"{tag}_{where}", addr, past_rdata)
            bresp = await self._write_past(f"{tag}_{where}", addr)
            # Document-stated (wdt.rdl): an effective write to a register other than KEY
            # locks the unit, so KEY still at 1 says the write reached none of them.
            locked = (await self.csr_read(f"{tag}_KEY_POST_{where}", key)) & 0xFFFF_FFFF
            assert locked == WDT_KEY_UNLOCKED, (
                f"{unit}: KEY reads 0x{locked:x} after the write to 0x{addr:08x}, was "
                f"0x{WDT_KEY_UNLOCKED:x}; wdt.rdl states that only an effective write to "
                f"another register of the unit locks it"
            )
            for lbl, laddr in live:
                after = await self.csr_read(f"{tag}_{lbl}_POST_{where}", laddr)
                assert after == before[lbl], (
                    f"{unit} {lbl}: 0x{after:x} after write to 0x{addr:08x}, was 0x{before[lbl]:x}"
                )
            declared = 3 if bresp_name == "DECERR" else 2
            assert bresp == declared, (
                f"{unit} {where} @ 0x{addr:08x}: bresp {_RESP_NAMES.get(bresp, bresp)}, "
                f"declared {bresp_name}"
            )
            bresps.append(
                f"{where}@0x{addr:08x} rresp=DECERR rdata=0x{rdata:08X} "
                f"bresp={_RESP_NAMES.get(bresp, bresp)}(declared {bresp_name}, "
                f"match={int(bresp == declared)})"
            )
        # Control of the KEY compare, and the state the leaf leaves: one effective write
        # (each live register its own value) must lock the unit again.
        for lbl, laddr in live:
            await self.csr_write(f"{tag}_{lbl}_RELOCK", laddr, before[lbl])
            relocked = (await self.csr_read(f"{tag}_KEY_RELOCKED", key)) & 0xFFFF_FFFF
            assert relocked == WDT_KEY_LOCKED, (
                f"{unit}: KEY reads 0x{relocked:x} after a write of {lbl}; wdt.rdl states "
                f"that an effective write to a register other than KEY locks the unit"
            )
            await self.csr_read(f"{tag}_{lbl}_END", laddr, expected=before[lbl])
        lives = ",".join(f"{lbl}=0x{before[lbl]:X}" for lbl, _ in live)
        head = (
            f"{unit} aperture 0x{window_first:08X}..0x{window_last:08X} extent 0x{extent:X} "
            f"first-past 0x{past:08X} last-word 0x{top:08X}; unlocked through KEY, live "
            f"{lives} unchanged and KEY still 0x{WDT_KEY_UNLOCKED:X} after each write, KEY "
            f"0x{WDT_KEY_LOCKED:X} after the closing write of the live register"
        )
        return head, bresps

    async def body(self) -> None:
        await self.wait_fuse_sense_done(FUSE_WAIT_BOUND_SMC_CYCLES)
        dut = cocotb.top
        states = []
        for name in ("tb_fuse_sense_done", "tb_fuse_reset_n", "tb_rst_warm_smc_clk_n"):
            sig = getattr(dut, name)
            assert sig.value.is_resolvable, f"{name} is X/Z after the wait"
            states.append(f"{name}={int(sig.value)}")
        self.fuse_state = ",".join(states)
        self._mark_step("S1")

        lines = []
        for core, unit, cmp_addr, key_addr in zip(WDT_CORES, WDT_UNITS, WDT_CMP, WDT_KEY):
            head, resps = await self._probe_unit(unit, f"WDT{core}", [("CMP", cmp_addr)], key_addr)
            lines.append(f"{head}; {'; '.join(resps)}")
        self._mark_step("S2")
        self._log_chk("CHK-PAST-EXTENT-WDT", " || ".join(lines))

    def log_timeout_paths(self) -> None:
        cocotb.log.info(
            "CHK-TIMEOUT-PATHS: wait_fuse_sense_done sub-waits tb_fuse_sense_done, "
            "tb_fuse_reset_n, tb_rst_warm_smc_clk_n each bounded %d clk_smc_i rises, last "
            "observed %s; %d AXI accesses each bounded by the driver timeout %d ns "
            "(allow_timeout False), all answered; no other wait",
            FUSE_WAIT_BOUND_SMC_CYCLES,
            self.fuse_state,
            self.accesses,
            AXI_TIMEOUT_NS,
        )

    def nonvac_fence(self, floor: int) -> None:
        ids = tuple(s for s, _ in self._stamps)
        assert ids == _STEPS, f"step ids {ids}, want {_STEPS}"
        times = [t for _, t in self._stamps]
        assert all(b > a for a, b in zip(times, times[1:])), f"step stamps not increasing: {times}"
        chk_ids = tuple(c for c, _ in self._chk_marks)
        assert chk_ids == _CHECKERS, f"checker lines {chk_ids}, want {_CHECKERS}"
        stamp_of = dict(self._stamps)
        for (chk_id, when), step in zip(self._chk_marks, _STEPS[1:]):
            assert when >= stamp_of[step], f"{chk_id} printed before its step {step} stamp"
        assert self.accesses >= floor, f"{self.accesses} accesses, floor {floor}"
        cocotb.log.info(
            "CHK-NONVAC: ordered fence SETUP<WDT; "
            "checker lines %s; accesses %d >= floor %d; stamps %s",
            ",".join(chk_ids),
            self.accesses,
            floor,
            ",".join(f"{s}={t}" for s, t in self._stamps),
        )
