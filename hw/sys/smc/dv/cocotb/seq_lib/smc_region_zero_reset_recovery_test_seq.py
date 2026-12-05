# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Read-only REGION_SIZE under a write of 0 and of every power of two, and cold-reset recovery.

Spec sources: fabric.adoc Local and Remote Resource Access, Fabric Topology, Outbound Traffic
Flow; smc-programming.adoc Address Map; smc_base_config.rdl GLOBAL_BASE, REGION_SIZE
(read-only at 16 MiB: a write is accepted and ignored);
memmap.adoc (an inbound access at or above BASE + REGION_SIZE answers DECERR);
memory_map.adoc SMC Component Address Map (unit apertures).
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge
from cocotb.utils import get_sim_time
from env.smc_reset_item import SmcResetItem, SmcResetOp
from env.smc_sys_axi_agent import SmcSysAxiGroupItem, SmcSysAxiItem, SmcSysAxiOp

from ._one_shot import _OneShot
from .smc_addr_map import generated_window, smc_addr, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_output_fabric_vip_utils import (
    INBOUND0_END,
    INBOUND0_FILTER_CONFIG,
    INBOUND0_START,
    OUTPUT_FABRIC_ADDR,
    PASS_ALL_CONFIG,
    output_responder_counts,
)
from .smc_rdl_regmap import rdl_contract
from .smc_reset_seq_base import SmcResetSeqBase

_WORD = 8
RESP_OKAY = 0
RESP_DECERR = 3
PASS_ALL_END = 0x00FF_FFFF_FFFF_FFFF
_SCRATCH_OFFSET = 0x2800

_GLOBAL_BASE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_GLOBAL_BASE_BASE_ADDR")
_LOCAL_BASE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_LOCAL_BASE_BASE_ADDR")
_REGION_SIZE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_REGION_SIZE_BASE_ADDR")
_SCRATCH_SYM = "SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR"
_RESET = {
    name: rdl_contract(f"smc_base_config/{name}").reset_word
    for name in ("GLOBAL_BASE", "LOCAL_BASE", "REGION_SIZE")
}
_FILTER_RESET = {
    reg: rdl_contract(f"smc_inbound_filter_ctrl_wrap/filter_ctrl/{reg}").reset_word
    for reg in ("START_ADDR", "END_ADDR", "FILTER_CONFIG")
}
_SCRATCH_RESET = rdl_contract("smc_misc_wrap/scratch_cold/SCRATCH[0]").reset_word

# Test-chosen values: the reprogrammed GLOBAL_BASE and the size written next to it.
_GLOBAL_BASE_PROGRAMMED = 0x8000_0000
_REGION_SIZE_WRITTEN = 0x0200_0000

# TB ceilings in clk_smc_i / clk_ref_i edges, not latency claims. Expiry fails with the last state.
HS_POLL_CYCLES = 200
HOLD_POLL_CYCLES = 400
QUIET_WINDOW_CYCLES = 64
COLD_ASSERT_BOUND_REF = 400
COLD_RELEASE_BOUND_REF = 2000
FUSE_CLEAR_BOUND_REF = 2000
FUSE_SENSE_BOUND = 200_000
AXI_TIMEOUT_NS = 50_000

_OUTSTANDING_READS = 8
_OUTSTANDING_WRITES = 4

# Sequential SEP_IN accesses the stimulus issues (outstanding groups excluded): 56 in the
# write-of-0 and reset legs, 91 in the size walk (32 writes, 32 readbacks, 11 reads between
# the writes, 12 beyond, 4 below).
MIN_SEP_IN_ACCESSES = 147

_STEPS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7")
_TERMS = (
    "SETUP",
    "ZERO_WRITE_IGNORED",
    "ZERO_JTAG_LOCAL",
    "RESET_INBOUND",
    "RESET_OUTBOUND",
    "RESET_RESTORES",
    "SIZE_WALK",
)
_CHECKERS = (
    ("CHK-REGION-ZERO-WRITE-IGNORED", "S2"),
    ("CHK-REGION-ZERO-JTAG-LOCAL", "S3"),
    ("CHK-RESET-MID-INBOUND", "S4"),
    ("CHK-RESET-MID-OUTBOUND", "S5"),
    ("CHK-RESET-RESTORES-WINDOW", "S6"),
    ("CHK-REGION-SIZE-WALK-IGNORED", "S7"),
    ("CHK-REGION-SIZE-WALK-BEYOND", "S7"),
    ("CHK-REGION-SIZE-WALK-BELOW", "S7"),
)

# The size walk writes REGION_SIZE = 1 << k for every k.
_K_VALUES = tuple(range(32))
# Sizes that would put the external block outside the aperture, and sizes that would put the
# PLIC inside it: the unit is read right after those writes.
_WALK_BELOW_K = tuple(range(17, 23))
_WALK_BEYOND_K = tuple(range(27, 32))

# Units read after the size walk: (name, smc_top instance, register at the first offset).
# _UNITS adds each unit's first and last offset from the generated map.
_PROBE_UNITS = (
    ("DFX", "dfx_ctrl", "dfx_ctrl/STATUS_SMU"),
    ("BASE_CONFIG", "smc_base_config", "smc_base_config/GLOBAL_BASE"),
    (
        "INBOUND_FILTER",
        "smc_inbound_filter_ctrl_wrap",
        "smc_inbound_filter_ctrl_wrap/filter_ctrl/FILTER_CONFIG",
    ),
    ("EXTERNAL", "smc_external", "smc_external/mandatory/efuse_shim_ctrl/EFUSE_BANK_INIT_TIME"),
    ("PLIC", "smc_cluster_plic", "smc_cluster_plic/PRIORITY[0]"),
    ("CLINT", "smc_cluster_clint", "smc_cluster_clint/MSIP[0]"),
    ("BEU0", "smc_cluster_core0_beu", "smc_cluster_core0_beu/CAUSE"),
    ("BEU1", "smc_cluster_core1_beu", "smc_cluster_core1_beu/CAUSE"),
    ("BEU2", "smc_cluster_core2_beu", "smc_cluster_core2_beu/CAUSE"),
    ("BEU3", "smc_cluster_core3_beu", "smc_cluster_core3_beu/CAUSE"),
)
_UNITS = tuple(
    (name, *generated_window(instance), register) for name, instance, register in _PROBE_UNITS
)
_UNIT_BY_NAME = {u[0]: u for u in _UNITS}
# Units whose apertures start at or above BASE + 16 MiB.
_BEYOND_UNITS = ("PLIC", "CLINT", "BEU0", "BEU1", "BEU2", "BEU3")
# Units below BASE + 16 MiB read after the size walk, and those among them whose first
# register has its non-volatile fields compared with the reset value.
_BELOW_UNITS = ("BASE_CONFIG", "INBOUND_FILTER", "DFX", "EXTERNAL")
_PINNED_UNITS = frozenset({"BASE_CONFIG", "INBOUND_FILTER"})


def _scratch(n: int) -> int:
    return smc_indexed_addr(_SCRATCH_SYM, n)


class _OutputWatch:
    """Records the SYS_OUT address handshakes on every clk_smc_i edge."""

    def __init__(self) -> None:
        self.stop = False
        self.error: str | None = None
        self.samples = 0
        self.aw_hs: list[int] = []
        self.ar_hs: list[int] = []

    def _bit(self, name: str) -> int:
        value = getattr(cocotb.top, name).value
        if not value.is_resolvable:
            self.error = f"{name} is X/Z ({value}) at sample {self.samples}"
            return 0
        return int(value)

    async def run(self) -> None:
        top = cocotb.top
        while not self.stop:
            await RisingEdge(top.clk_smc_i)
            self.samples += 1
            if self._bit("tb_output_axi_awvalid") and self._bit("tb_output_axi_awready"):
                self.aw_hs.append(int(top.tb_output_axi_awaddr.value))
            if self._bit("tb_output_axi_arvalid") and self._bit("tb_output_axi_arready"):
                self.ar_hs.append(int(top.tb_output_axi_araddr.value))


class smc_region_zero_reset_recovery_test_seq(SmcResetSeqBase, SmcCsrSeq):
    """Writes REGION_SIZE over SEP_IN, requires it unchanged, and resets with traffic open."""

    ASSERT_BOUND_REF_CYCLES = COLD_ASSERT_BOUND_REF
    RELEASE_BOUND_REF_CYCLES = COLD_RELEASE_BOUND_REF

    def __init__(self, name: str = "smc_region_zero_reset_recovery_test_seq") -> None:
        super().__init__(name)
        self.dispatch_reset = None
        self.finished = False
        self.port_accesses = {"sys": 0, "jtag": 0}
        self._stamps: list[tuple[str, int]] = []
        self._chk_marks: list[tuple[str, int]] = []
        self._waits: list[str] = []
        self._watch = _OutputWatch()
        self._walk_stamps: list[tuple[int, int]] = []

    async def _dispatch_reset_item(self, item: SmcResetItem) -> None:
        await self.dispatch_reset(item)

    def _mark_step(self, step_id: str) -> None:
        self._stamps.append((step_id, int(get_sim_time("ps"))))

    def _log_chk(self, chk_id: str, text: str) -> None:
        cocotb.log.info("%s: %s", chk_id, text)
        self._chk_marks.append((chk_id, int(get_sim_time("ps"))))

    @staticmethod
    def _sig(name: str) -> int:
        value = getattr(cocotb.top, name).value
        assert value.is_resolvable, f"{name} is X/Z ({value})"
        return int(value)

    # -- accesses -----------------------------------------------------------

    def _item(self, op, addr, data=None, *, resp=RESP_OKAY, expected=None, length=_WORD):
        item = SmcSysAxiItem(f"zero_{op.value}_0x{addr:x}")
        item.op = op
        item.addr = addr
        item.length = length
        if data is not None:
            item.wdata = data
        item.expected = expected
        if resp != RESP_OKAY:
            item.allow_error = True
            item.expect_error = True
            item.expected_resp = resp
        return item

    async def _axi(self, port, op, addr, data=None, **kw) -> SmcSysAxiItem:
        """One access on `port` (sep, sys or jtag); the response code is asserted."""
        want = kw.get("resp", RESP_OKAY)
        item = self._item(op, addr, data, **kw)
        if port == "sep":
            await self.start_item(item)
            await self.finish_item(item)
            self.accesses += 1
        else:
            agent = self.env.sys_in_axi_agent if port == "sys" else self.env.jtag_axi_agent
            await _OneShot(item, f"{item.get_name()}_os").start(agent.sequencer)
            self.port_accesses[port] += 1
        assert item.resp_code == want, (
            f"{port} {op.value} at 0x{addr:x} answered resp {item.resp_code}, want {want}"
        )
        return item

    async def _rd(self, port, label, addr, expected=None, **kw) -> int:
        item = await self._axi(port, SmcSysAxiOp.READ, addr, expected=expected, **kw)
        if expected is not None:
            assert item.rdata == expected, (
                f"{label} read 0x{item.rdata:x}, want 0x{expected:x} (resp {item.resp_code})"
            )
        return item.rdata

    async def _wr(self, port, addr, data, **kw) -> None:
        await self._axi(port, SmcSysAxiOp.WRITE, addr, data, **kw)

    async def _program(self, label: str, addr: int, value: int) -> None:
        await self._wr("sep", addr, value)
        await self._rd("sep", f"{label}_RB", addr, expected=value)

    async def _inbound_pass_all(self) -> None:
        await self._program("INBOUND0_START", INBOUND0_START, 0)
        await self._program("INBOUND0_END", INBOUND0_END, PASS_ALL_END)
        await self._program("INBOUND0_CONFIG", INBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG)

    # -- bounded waits ------------------------------------------------------

    async def _poll(self, label: str, bound: int, probe) -> None:
        """Wait for `probe()` to return (True, state); expiry fails with the last state."""
        state = "never sampled"
        for _ in range(bound):
            done, state = probe()
            assert self._watch.error is None, self._watch.error
            if done:
                self._waits.append(f"{label} bound={bound} clk_smc_i last {state}")
                return
            await RisingEdge(cocotb.top.clk_smc_i)
        raise AssertionError(f"{label}: not reached within {bound} clk_smc_i edges, last {state}")

    async def _await_hs(self, label: str, hs: list[int], base: int, addr: int) -> None:
        def probe():
            seen = hs[base:]
            return addr in seen, f"handshakes {[hex(a) for a in seen]}"

        await self._poll(f"{label} want 0x{addr:x}", HS_POLL_CYCLES, probe)

    async def _await_low(self, name: str, bound: int, label: str) -> None:
        sig = getattr(cocotb.top, name)
        last = None
        for _ in range(bound):
            last = self._sig(name)
            if last == 0:
                self._waits.append(f"{label} bound={bound} clk_ref_i last {name}={last}")
                return
            await RisingEdge(cocotb.top.clk_ref_i)
        raise AssertionError(f"{label}: {sig._name} stayed {last} for {bound} clk_ref_i edges")

    async def _quiet(self, label: str, names: tuple[str, ...]) -> None:
        for _ in range(QUIET_WINDOW_CYCLES):
            await RisingEdge(cocotb.top.clk_smc_i)
            levels = {n: self._sig(n) for n in names}
            assert not any(levels.values()), f"{label}: {levels} inside the quiet window"
        self._waits.append(
            f"{label} bound={QUIET_WINDOW_CYCLES} clk_smc_i window last "
            + ",".join(f"{n}=0" for n in names)
        )

    async def _no_unowned_response(self, label: str, ar_base: int, aw_base: int) -> None:
        """B and R handshake counters stay within the requests issued since the bases."""
        for _ in range(QUIET_WINDOW_CYCLES):
            await RisingEdge(cocotb.top.clk_smc_i)
            writes, reads = output_responder_counts()
            aw, ar = len(self._watch.aw_hs) - aw_base, len(self._watch.ar_hs) - ar_base
            assert writes <= aw and reads <= ar, (
                f"{label}: write_count {writes} for {aw} AW and read_count {reads} for {ar} AR "
                f"handshakes since the reset: a response without a request"
            )
        self._waits.append(
            f"{label} bound={QUIET_WINDOW_CYCLES} clk_smc_i window last write_count={writes} "
            f"read_count={reads} aw={aw} ar={ar}"
        )

    async def _fuse_sense(self, label: str) -> None:
        await self.wait_fuse_sense_done(FUSE_SENSE_BOUND)
        state = ",".join(
            f"{n}={self._sig(n)}"
            for n in ("tb_fuse_sense_done", "tb_fuse_reset_n", "tb_rst_warm_smc_clk_n")
        )
        self._waits.append(
            f"wait_fuse_sense_done[{label}] 3 sub-waits bound={FUSE_SENSE_BOUND} {state}"
        )

    async def _cold_reset(self, tag: str) -> None:
        await self._send(SmcResetOp.COLD_RST_LO)
        await self._wait_state(
            f"COLD_ASSERT_{tag}",
            expect_powergood_stable=1,
            expect_rst_cold_stable_ref_clk_n=0,
            expect_rst_primary_ref_clk_n=0,
            expect_rst_primary_smc_clk_n=0,
            expect_left_stable=True,
        )
        await self._await_low("tb_fuse_sense_done", FUSE_CLEAR_BOUND_REF, f"FUSE_CLEARED_{tag}")
        await self._send(SmcResetOp.COLD_RST_HI)
        await self._wait_released(f"COLD_RELEASE_{tag}")

    async def _recover(self, tag: str) -> None:
        await self._cold_reset(tag)
        await self._fuse_sense(f"after_reset_{tag}")

    # -- outstanding groups -------------------------------------------------

    def _group(self, port: str, members: list[SmcSysAxiItem]) -> tuple[object, list]:
        for item in members:
            item.allow_reset_abort = True
            item.allow_error = True
        group = SmcSysAxiGroupItem(f"zero_{port}_group", members)
        agent = {
            "sep": self.env.sys_axi_agent,
            "sys": self.env.sys_in_axi_agent,
            "jtag": self.env.jtag_axi_agent,
        }[port]
        task = cocotb.start_soon(_OneShot(group, f"zero_{port}_group_os").start(agent.sequencer))
        return task, members

    @staticmethod
    def _fates(members: list[SmcSysAxiItem]) -> str:
        """Each member's fate; a member neither answered nor abandoned by the reset fails."""
        for m in members:
            assert not m.timed_out, f"{m.get_name()} timed out"
            assert m.resp_code is not None or m.reset_aborted, (
                f"{m.get_name()} ended with no response outside the reset"
            )
        return ",".join(
            f"{'W' if m.op is SmcSysAxiOp.WRITE else 'R'}:"
            f"{'reset_aborted' if m.resp_code is None else f'resp{m.resp_code}'}"
            for m in members
        )

    def _inbound_members(self, tag: int) -> list[SmcSysAxiItem]:
        members = [
            self._item(SmcSysAxiOp.READ, _scratch(n), length=4) for n in range(_OUTSTANDING_READS)
        ]
        members += [
            self._item(SmcSysAxiOp.WRITE, _scratch(n), (tag << 24) | n, length=4)
            for n in range(_OUTSTANDING_WRITES)
        ]
        return members

    # -- body ---------------------------------------------------------------

    async def body(self) -> None:
        top = cocotb.top
        responder = self.cfg.sys_out_mem
        assert responder is not None, "SYS_OUT responder not bound"
        for knob in (
            "tb_sep_axi_r_hold",
            "tb_sep_axi_b_hold",
            "tb_sys_axi_r_hold",
            "tb_output_axi_resp_hold",
        ):
            assert self._sig(knob) == 0, f"{knob} not idle"
        watcher = cocotb.start_soon(self._watch.run())
        try:
            await self._scenario(responder)
        finally:
            for knob in (
                "tb_sep_axi_r_hold",
                "tb_sep_axi_b_hold",
                "tb_sys_axi_r_hold",
                "tb_output_axi_resp_hold",
            ):
                getattr(top, knob).value = 0
            self._watch.stop = True
            await watcher

    async def _scenario(self, responder) -> None:
        top = cocotb.top
        await self._fuse_sense("initial")

        # S1: pass-all inbound entry 0 and the window registers at their reset words.
        await self._rd("sep", "GLOBAL_BASE_RESET", _GLOBAL_BASE, _RESET["GLOBAL_BASE"])
        local_base = await self._rd("sep", "LOCAL_BASE_RESET", _LOCAL_BASE, _RESET["LOCAL_BASE"])
        global_base = _RESET["GLOBAL_BASE"]
        await self._rd("sep", "REGION_SIZE_RESET", _REGION_SIZE, _RESET["REGION_SIZE"])
        await self._inbound_pass_all()
        self._mark_step("S1")

        # S2: a write of 0 leaves REGION_SIZE at its reset; both inbound ports still reach a
        # local register through the local and the global aperture.
        await self._wr("sep", _REGION_SIZE, 0)
        size = await self._rd("sep", "REGION_SIZE_AFTER_0", _REGION_SIZE, _RESET["REGION_SIZE"])
        reached = []
        word = 0x5A00_0000
        for port in ("sep", "sys"):
            for base in (local_base, global_base):
                word += 1
                addr = base + (_scratch(1) - local_base)
                await self._wr(port, addr, word, length=4)
                await self._rd(port, f"{port}_RB_0x{addr:x}", addr, expected=word, length=4)
                reached.append(f"{port}@0x{addr:x}:W0,R0=0x{word:x}")
        self._mark_step("S2")
        self._log_chk(
            "CHK-REGION-ZERO-WRITE-IGNORED",
            f"a write of 0 to REGION_SIZE answered OKAY and the register read 0x{size:08x}; "
            f"SCRATCH_COLD[1] written and read back OKAY through LOCAL_BASE 0x{local_base:x} and "
            f"GLOBAL_BASE 0x{global_base:x} on sep_axi_in and sys_axi_in ({len(reached)} cases: "
            f"{' '.join(reached)}); inbound entry 0 pass-all as read back in S1, hit probes "
            f"read_hit0={self._sig_bit('tb_inb_read_hit', 0)} "
            f"write_hit0={self._sig_bit('tb_inb_write_hit', 0)} (observed)",
        )

        # S3: jtag at LOCAL_BASE+0x2800 reaches the SMC register; nothing leaves on output_axi.
        addr = _scratch(0)
        assert addr == local_base + _SCRATCH_OFFSET
        seed, word = 0x3A3A_0000_0000_0001, 0x3B3B_0001
        responder.write_int(addr, seed, _WORD)
        w0, r0 = output_responder_counts()
        ar_base, aw_base = len(self._watch.ar_hs), len(self._watch.aw_hs)
        got = await self._rd("jtag", "JTAG_RD_LOCAL", addr, expected=_SCRATCH_RESET, length=4)
        await self._wr("jtag", addr, word, length=4)
        seen = await self._rd("sep", "SCRATCH_COLD0_AFTER_JTAG", addr, expected=word, length=4)
        for _ in range(QUIET_WINDOW_CYCLES):
            await RisingEdge(top.clk_smc_i)
        assert self._watch.error is None, self._watch.error
        left = [hex(a) for a in self._watch.ar_hs[ar_base:] + self._watch.aw_hs[aw_base:]]
        assert not left, f"output_axi address handshakes during the local jtag accesses: {left}"
        counts = output_responder_counts()
        assert counts == (w0, r0), (
            f"SYS_OUT responder counts moved from {(w0, r0)} to {counts} during the local jtag "
            f"accesses"
        )
        held = responder.read_int(addr, _WORD)
        assert held == seed, f"SYS_OUT 0x{addr:x} holds 0x{held:016x}, want the seed 0x{seed:016x}"
        self._waits.append(
            f"jtag_local_quiet bound={QUIET_WINDOW_CYCLES} clk_smc_i window last "
            f"write_count={counts[0]} read_count={counts[1]}"
        )
        self._mark_step("S3")
        self._log_chk(
            "CHK-REGION-ZERO-JTAG-LOCAL",
            f"after the write of 0 to REGION_SIZE a jtag_axi_in read at 0x{addr:x} returned "
            f"SCRATCH_COLD[0] 0x{got:x} (reset word) and a jtag write of 0x{word:x} read back "
            f"0x{seen:x} through sep_axi_in; no AR or AW handshake on output_axi and no SYS_OUT "
            f"responder access in the accesses and {QUIET_WINDOW_CYCLES} cycles after, the "
            f"responder word at that address kept its seed 0x{seed:x}",
        )

        # S4: reset with 12 inbound accesses outstanding on each inbound port.
        await self._inbound_pass_all()
        for knob in ("tb_sep_axi_r_hold", "tb_sep_axi_b_hold", "tb_sys_axi_r_hold"):
            getattr(top, knob).value = 1
        sep_task, sep_members = self._group("sep", self._inbound_members(0x5C))
        sys_task, sys_members = self._group("sys", self._inbound_members(0x5D))

        def r_pending():
            raw = {n: self._sig(n) for n in ("tb_sep_axi_r_raw_valid", "tb_sys_axi_r_raw_valid")}
            return all(raw.values()), f"{raw}"

        await self._poll("R_held_at_inbound_ports", HOLD_POLL_CYCLES, r_pending)
        assert not sep_task.done() and not sys_task.done(), "outstanding group ended before reset"
        await self._recover("INBOUND")
        stale = {n: self._sig(n) for n in ("tb_sep_axi_r_raw_valid", "tb_sys_axi_r_raw_valid")}
        assert not any(stale.values()), f"stale R response presented after the reset: {stale}"
        for knob in ("tb_sep_axi_r_hold", "tb_sep_axi_b_hold", "tb_sys_axi_r_hold"):
            getattr(top, knob).value = 0
        await self._quiet(
            "inbound_stale_window", ("tb_sep_axi_r_raw_valid", "tb_sys_axi_r_raw_valid")
        )
        await sep_task
        await sys_task
        self._waits.append(
            f"outstanding_groups bound={AXI_TIMEOUT_NS} ns per member allow_timeout=False allow_reset_abort=True "
            f"(interrupted by the reset, not specified, measured) sep[{self._fates(sep_members)}] "
            f"sys[{self._fates(sys_members)}]"
        )
        first = await self._rd(
            "sep", "REGION_SIZE_POST_INBOUND", _REGION_SIZE, _RESET["REGION_SIZE"]
        )
        landed = [
            await self._rd("sep", f"SCRATCH_COLD{n}", _scratch(n), length=4) for n in range(4)
        ]
        self._mark_step("S4")
        self._log_chk(
            "CHK-RESET-MID-INBOUND",
            f"after a cold reset with {_OUTSTANDING_READS} reads and {_OUTSTANDING_WRITES} writes "
            f"outstanding on each of sep_axi_in and sys_axi_in the first read of REGION_SIZE "
            f"answered OKAY with 0x{first:08x}; r_raw_valid read 0 on both ports at the release "
            f"and for {QUIET_WINDOW_CYCLES} cycles after the holds cleared; pre-reset accesses "
            f"(observe-only, not specified, measured) sep[{self._fates(sep_members)}] "
            f"sys[{self._fates(sys_members)}]; "
            f"SCRATCH_COLD[0..3] read {[hex(v) for v in landed]} (observed)",
        )

        # S5: reset with a jtag read and write pending at output_axi.
        top.tb_output_axi_resp_hold.value = 1
        ar_base, aw_base = len(self._watch.ar_hs), len(self._watch.aw_hs)
        jtag_members = [
            self._item(SmcSysAxiOp.READ, OUTPUT_FABRIC_ADDR),
            self._item(SmcSysAxiOp.WRITE, OUTPUT_FABRIC_ADDR, 0x6A6A_0000_0000_0001),
        ]
        jtag_task, _ = self._group("jtag", jtag_members)
        await self._await_hs("AR_pending", self._watch.ar_hs, ar_base, OUTPUT_FABRIC_ADDR)
        await self._await_hs("AW_pending", self._watch.aw_hs, aw_base, OUTPUT_FABRIC_ADDR)
        assert not jtag_task.done(), "the pending jtag group ended before the reset"
        ar_reset, aw_reset = len(self._watch.ar_hs), len(self._watch.aw_hs)
        await self._cold_reset("OUTBOUND")
        top.tb_output_axi_resp_hold.value = 0
        await self._fuse_sense("after_reset_OUTBOUND")
        await self._no_unowned_response("output_stale_window", ar_reset, aw_reset)
        replayed = OUTPUT_FABRIC_ADDR in (
            self._watch.ar_hs[ar_reset:] + self._watch.aw_hs[aw_reset:]
        )
        await jtag_task
        self._waits.append(
            f"pending_jtag_group bound={AXI_TIMEOUT_NS} ns per member allow_timeout=False allow_reset_abort=True "
            f"(interrupted by the reset, not specified, measured) [{self._fates(jtag_members)}]"
        )
        post_word = 0x6B6B_0000_0000_0001
        await self._wr("jtag", OUTPUT_FABRIC_ADDR, post_word)
        got = await self._rd("jtag", "JTAG_POST_RESET", OUTPUT_FABRIC_ADDR, expected=post_word)
        size = await self._rd(
            "sep", "REGION_SIZE_POST_OUTBOUND", _REGION_SIZE, _RESET["REGION_SIZE"]
        )
        self._mark_step("S5")
        self._log_chk(
            "CHK-RESET-MID-OUTBOUND",
            f"after a cold reset with the output_axi response held, the jtag write and read at "
            f"0x{OUTPUT_FABRIC_ADDR:x} answered OKAY and read back 0x{got:x}, REGION_SIZE read "
            f"0x{size:08x} from sep_axi_in; the B and R handshake counters never "
            f"exceeded the AW/AR handshakes issued since the reset over {QUIET_WINDOW_CYCLES} "
            f"cycles after the hold cleared (pre-reset address re-issued at output_axi: "
            f"{replayed}, observed); pre-reset accesses "
            f"(observe-only, not specified, measured) [{self._fates(jtag_members)}]",
        )

        # S6: a reprogrammed GLOBAL_BASE, inbound entry 0 and SCRATCH_COLD words do not survive
        # the reset; REGION_SIZE never moved.
        await self._inbound_pass_all()
        for n in range(4):
            word = 0x6C00_0000 | n
            await self._wr("sep", _scratch(n), word, length=4)
            await self._rd("sep", f"SCRATCH_COLD{n}_PROG", _scratch(n), expected=word, length=4)
        await self._program("GLOBAL_BASE_PROG", _GLOBAL_BASE, _GLOBAL_BASE_PROGRAMMED)
        await self._wr("sep", _REGION_SIZE, _REGION_SIZE_WRITTEN)
        kept = await self._rd("sep", "REGION_SIZE_KEPT", _REGION_SIZE, _RESET["REGION_SIZE"])
        await self._recover("RESTORES")
        base = await self._rd("sep", "GLOBAL_BASE_FINAL", _GLOBAL_BASE, _RESET["GLOBAL_BASE"])
        size = await self._rd("sep", "REGION_SIZE_FINAL", _REGION_SIZE, _RESET["REGION_SIZE"])
        await self._rd("sep", "LOCAL_BASE_FINAL", _LOCAL_BASE, _RESET["LOCAL_BASE"])
        for label, addr, reg in (
            ("INBOUND0_START", INBOUND0_START, "START_ADDR"),
            ("INBOUND0_END", INBOUND0_END, "END_ADDR"),
            ("INBOUND0_CONFIG", INBOUND0_FILTER_CONFIG, "FILTER_CONFIG"),
        ):
            await self._rd("sep", f"{label}_FINAL", addr, _FILTER_RESET[reg])
        for n in range(4):
            await self._rd("sep", f"SCRATCH_COLD{n}_FINAL", _scratch(n), _SCRATCH_RESET, length=4)
        self._mark_step("S6")
        self._log_chk(
            "CHK-RESET-RESTORES-WINDOW",
            f"after inbound entry 0 pass-all, SCRATCH_COLD[0..3] and "
            f"GLOBAL_BASE=0x{_GLOBAL_BASE_PROGRAMMED:x} (each read back), a write of "
            f"0x{_REGION_SIZE_WRITTEN:x} to REGION_SIZE (read 0x{kept:08x}) and a cold reset, "
            f"GLOBAL_BASE read 0x{base:08x} and REGION_SIZE 0x{size:08x}; LOCAL_BASE, inbound "
            f"entry 0 and SCRATCH_COLD[0..3] read their reset words",
        )
        await self._size_walk(local_base)
        self.finished = True
        self._nonvac_fence()

    # -- REGION_SIZE walk ---------------------------------------------------

    @staticmethod
    def _first_word(local_base: int, name: str) -> tuple[int, int, int, int]:
        """(address, reset word, static-field mask, length) of the unit's first word.

        The static mask covers the fields whose reset value holds until software writes them;
        volatile fields are driven by hardware and have no readback expectation.
        """
        _, offset, _, reg = _UNIT_BY_NAME[name]
        addr = local_base + offset
        assert reg is not None, f"{name} has no register at its first word"
        contract = rdl_contract(reg)
        assert contract.addr == addr, (
            f"{name}: register {reg} at 0x{contract.addr:x}, memory map first word 0x{addr:x}"
        )
        return addr, contract.reset_word, contract.static_mask, contract.width_bytes

    async def _size_walk(self, local_base: int) -> None:
        reset_size = _RESET["REGION_SIZE"]
        for name in _BEYOND_UNITS:
            assert _UNIT_BY_NAME[name][1] >= reset_size, f"{name} starts below 0x{reset_size:x}"
        for name in _BELOW_UNITS:
            assert _UNIT_BY_NAME[name][2] < reset_size, f"{name} ends at or above 0x{reset_size:x}"

        # Every power of two is written; each readback is the generated reset. The external
        # block still answers OKAY after a size that would exclude it, and the PLIC still
        # answers DECERR after a size that would include it.
        ext_addr, _, _, ext_len = self._first_word(local_base, "EXTERNAL")
        plic_addr, _, _, plic_len = self._first_word(local_base, "PLIC")
        assert ext_addr - local_base >= 1 << _WALK_BELOW_K[-1], "EXTERNAL inside the walk sizes"
        assert plic_addr - local_base < 1 << _WALK_BEYOND_K[0], "PLIC outside the walk sizes"
        excused: set[int] = set()
        decerr = self.env.axi_monitor.expected_decerr_addrs
        if plic_addr not in decerr:
            excused.add(plic_addr)
            decerr.add(plic_addr)
        kept = []
        inside = []
        outside = []
        for k in _K_VALUES:
            await self._wr("sep", _REGION_SIZE, 1 << k)
            got = await self._rd("sep", f"REGION_SIZE_K{k}", _REGION_SIZE, expected=reset_size)
            kept.append(f"k={k}:0x{got:x}")
            self._walk_stamps.append((k, int(get_sim_time("ps"))))
            if k in _WALK_BELOW_K:
                await self._rd("sep", f"WALK_EXTERNAL_K{k}", ext_addr, length=ext_len)
                inside.append(k)
            if k in _WALK_BEYOND_K:
                await self._rd(
                    "sep", f"WALK_PLIC_K{k}", plic_addr, resp=RESP_DECERR, length=plic_len
                )
                outside.append(k)
        assert tuple(inside) == _WALK_BELOW_K and tuple(outside) == _WALK_BEYOND_K

        # The aperture after the walk is the reset aperture: the units above 16 MiB answer
        # DECERR to a read and a write, the units below it answer OKAY.
        beyond = []
        for name in _BEYOND_UNITS:
            addr, reset, _, length = self._first_word(local_base, name)
            if addr not in decerr:
                excused.add(addr)
                decerr.add(addr)
            rdata = await self._rd("sep", f"BEYOND_{name}", addr, resp=RESP_DECERR, length=length)
            await self._wr("sep", addr, reset, resp=RESP_DECERR, length=length)
            beyond.append(f"{name}@0x{addr:x} rresp=DECERR bresp=DECERR (rdata 0x{rdata:x})")
        below = []
        for name in _BELOW_UNITS:
            addr, reset, static, length = self._first_word(local_base, name)
            rdata = await self._rd("sep", f"BELOW_{name}", addr, length=length)
            if name in _PINNED_UNITS:
                assert static, f"{name}: no non-volatile field in its first register"
                assert rdata & static == reset & static, (
                    f"BELOW_{name}: static fields 0x{rdata & static:x} under mask "
                    f"0x{static:x}, want reset 0x{reset & static:x}"
                )
                note = f"static fields == reset 0x{reset & static:x} under mask 0x{static:x}"
            else:
                note = "logged"
            below.append(f"{name}@0x{addr:x} rresp=OKAY rdata=0x{rdata:x} ({note})")
        decerr.difference_update(excused)
        self._mark_step("S7")
        self._log_chk(
            "CHK-REGION-SIZE-WALK-IGNORED",
            f"{len(kept)} writes of 1<<k, k=0..{_K_VALUES[-1]}, answered OKAY and REGION_SIZE "
            f"read 0x{reset_size:08x} after each ({len(kept)} exact compares: {' '.join(kept)}); "
            f"EXTERNAL@0x{ext_addr:x} read OKAY after k={inside[0]}..{inside[-1]} and "
            f"PLIC@0x{plic_addr:x} read DECERR after k={outside[0]}..{outside[-1]}",
        )
        self._log_chk(
            "CHK-REGION-SIZE-WALK-BEYOND",
            f"after the walk {len(beyond)} units at or above BASE + 0x{reset_size:x} answered "
            f"DECERR to a read and a write (exact; rdata logged): {'; '.join(beyond)}",
        )
        self._log_chk(
            "CHK-REGION-SIZE-WALK-BELOW",
            f"after the walk {len(below)} units below BASE + 0x{reset_size:x} answered OKAY: "
            f"{'; '.join(below)}",
        )

    def _sig_bit(self, name: str, bit: int) -> int:
        return (self._sig(name) >> bit) & 1

    def _nonvac_fence(self) -> None:
        ids = tuple(s for s, _ in self._stamps)
        assert ids == _STEPS, f"step ids {ids}, want {_STEPS}"
        times = [t for _, t in self._stamps]
        assert all(b > a for a, b in zip(times, times[1:])), f"step stamps not increasing: {times}"
        stamp_of = dict(self._stamps)
        chk_ids = tuple(c for c, _ in self._chk_marks)
        assert chk_ids == tuple(c for c, _ in _CHECKERS), f"checker lines {chk_ids}"
        for (chk_id, when), (_, step) in zip(self._chk_marks, _CHECKERS):
            assert when >= stamp_of[step], f"{chk_id} printed before its step {step} stamp"
        ks = tuple(k for k, _ in self._walk_stamps)
        assert ks == _K_VALUES, f"size walk wrote k={ks}, want {_K_VALUES}"
        walk_times = [ps for _, ps in self._walk_stamps]
        assert all(b > a for a, b in zip(walk_times, walk_times[1:])), (
            f"size walk stamps not increasing: {walk_times}"
        )
        assert stamp_of["S6"] < walk_times[0] and walk_times[-1] < stamp_of["S7"], (
            "the size walk is not between the S6 and S7 stamps"
        )
        assert self._watch.error is None, self._watch.error
        self._waits.append(
            f"axi_access bound={AXI_TIMEOUT_NS} ns allow_timeout=False (outstanding groups: allow_reset_abort=True) "
            f"SEP_IN accesses {self.accesses}, SYS_IN {self.port_accesses['sys']}, "
            f"JTAG {self.port_accesses['jtag']}"
        )
        self._waits.extend(self._timeout_paths)
        cocotb.log.info(
            "CHK-TIMEOUT-PATHS: %d bounded waits, bound/last-state per wait, 0 expired (an "
            "expiry raises AssertionError and fails the testcase): %s",
            len(self._waits),
            " | ".join(self._waits),
        )
        cocotb.log.info(
            "CHK-NONVAC: ordered fence %s; size walk k=%d..%d, %d writes and readbacks; "
            "checker lines %s; stamps %s; SEP_IN accesses %d "
            "(floor %d), SYS_IN accesses %d, JTAG accesses %d, output_axi samples %d",
            "<".join(f"{t}@{s}" for t, s in zip(_TERMS, _STEPS)),
            _K_VALUES[0],
            _K_VALUES[-1],
            len(self._walk_stamps),
            ",".join(chk_ids),
            ",".join(f"{s}={t}" for s, t in self._stamps),
            self.accesses,
            MIN_SEP_IN_ACCESSES,
            self.port_accesses["sys"],
            self.port_accesses["jtag"],
            self._watch.samples,
        )
