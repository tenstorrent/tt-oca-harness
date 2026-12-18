# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Inbound decode of the M-mode / Xvisor regions and the PLIC, CLINT and BEU units.

Spec sources: memmap.adoc Address Space Organization and Memory Map, smc_base_config.rdl
REGION_SIZE (read-only, 16 MiB), doc/integrator smu-smc.adoc Address Map and Aperture,
cpu.adoc Debug (system bus access).

The remap regions and the cluster units lie above the fixed 16 MiB local window, so the inbound
ports answer DECERR there, and a write to `REGION_SIZE` changes neither the register nor the
decode. The units themselves are reached from inside the cluster, through the Debug Module's
system bus access.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from ._one_shot import _OneShot
from .smc_addr_map import (
    _REPO,
    GLOBAL_BASE_RESET,
    LOCAL_BASE_RESET,
    REGION_SIZE_RESET,
    generated_decoded_extent,
    generated_window,
    reg_field_encode,
    reg_reset_word,
    smc_addr,
    smc_indexed_addr,
)
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_dm_sba_utils import OPEN_WAITS, SBBUSY_BOUND, SmcDmSba
from .smc_output_fabric_vip_utils import (
    _FILTER_CTRL_H,
    INBOUND0_END,
    INBOUND0_FILTER_CONFIG,
    INBOUND0_START,
    PASS_ALL_CONFIG,
    jtag_axi_read,
    jtag_axi_write,
)

_BEU_H = _REPO / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "bus_error_unit.h"
_CLINT_H = _REPO / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "clint.h"

AXI_RESP_OKAY = 0
AXI_RESP_DECERR = 3
WRITE_PATTERN = 0xA5A55A5A
SCRATCH_PATTERN = 0x5A5A_C3C3
FUSE_WAIT_BOUND_SMC_CYCLES = 200_000
AXI_TIMEOUT_NS = 50_000
_RESP_NAMES = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}

REGION_SIZE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_REGION_SIZE_BASE_ADDR")
REGION_SIZE_32M = 0x0200_0000
REGION_SIZE_256M = 0x1000_0000
LOCAL_BASE = LOCAL_BASE_RESET
GLOBAL_BASE = GLOBAL_BASE_RESET
MMODE_FIRST = 0x0100_0000
MMODE_LAST = 0x017F_FFF8
XVISOR_FIRST = 0x0180_0000
XVISOR_LAST = 0x01FF_FFF8
REMAP_OFFSETS = (MMODE_FIRST, MMODE_LAST, XVISOR_FIRST, XVISOR_LAST)
SCRATCH_COLD_0 = smc_indexed_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR", 0)

PLIC_PRIORITY_0 = smc_indexed_addr("SMC_TOP_SMC_CLUSTER_PLIC_PRIORITY_BASE_ADDR", 0)
PLIC_PRIORITY_1 = smc_indexed_addr("SMC_TOP_SMC_CLUSTER_PLIC_PRIORITY_BASE_ADDR", 1)
PLIC_LAST_RW = smc_addr("SMC_TOP_SMC_CLUSTER_PLIC_CORE3_SEIP_THRESHOLD_BASE_ADDR")
CLINT_MSIP_0 = smc_indexed_addr("SMC_TOP_SMC_CLUSTER_CLINT_MSIP_BASE_ADDR", 0)
CLINT_MTIME = smc_addr("SMC_TOP_SMC_CLUSTER_CLINT_MTIME_BASE_ADDR")
MSIP_RESET = reg_reset_word(_CLINT_H, "CLINT", "MSIP")
ENABLE_RESET = reg_reset_word(_BEU_H, "BUS_ERROR_UNIT", "ENABLE")
BEU_LOCAL_ENABLE_FLIP = reg_field_encode(_BEU_H, "BUS_ERROR_UNIT", "LOCAL_ENABLE", icache_tlbus=1)
PLIC_PRIORITY_FLIP = 0x5
PLIC_THRESHOLD_FLIP = 0x3
# System bus accesses of the cluster-side step: six write/read-back rows of six accesses, six
# on MSIP[0], one MTIME read, four ENABLE reads and six observe-only past-extent reads.
SBA_ACCESSES = 6 * 6 + 6 + 1 + 4 + 6
BEU_ENABLE = tuple(smc_addr(f"SMC_TOP_SMC_CLUSTER_CORE{c}_BEU_ENABLE_BASE_ADDR") for c in range(4))
BEU_CAUSE = tuple(smc_addr(f"SMC_TOP_SMC_CLUSTER_CORE{c}_BEU_CAUSE_BASE_ADDR") for c in range(4))
BEU_LOCAL_ENABLE = tuple(
    smc_addr(f"SMC_TOP_SMC_CLUSTER_CORE{c}_BEU_LOCAL_ENABLE_BASE_ADDR") for c in range(4)
)

UNITS = (
    ("PLIC", "smc_cluster_plic"),
    ("CLINT", "smc_cluster_clint"),
    *((f"BEU{c}", f"smc_cluster_core{c}_beu") for c in range(4)),
)
UNIT_BASES = (
    ("PLIC", PLIC_PRIORITY_0),
    ("CLINT", CLINT_MSIP_0),
    *((f"BEU{c}", BEU_CAUSE[c]) for c in range(4)),
)

FILTER_START_RESET = reg_reset_word(_FILTER_CTRL_H, "FILTER_CTRL", "START_ADDR")
FILTER_END_RESET = reg_reset_word(_FILTER_CTRL_H, "FILTER_CTRL", "END_ADDR")
FILTER_CONFIG_RESET = reg_reset_word(_FILTER_CTRL_H, "FILTER_CTRL", "FILTER_CONFIG")
FILTER_PASS_END = 0x00FF_FFFF_FFFF_FFFF

PORTS = ("SEP", "SYS")
_STEPS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "RESTORED")
_CHECKERS = (
    "CHK-CLUSTER-UNITS-RESET-DECERR",
    "CHK-REMAP-REGION-DECERR",
    "CHK-REMAP-REGION-JTAG-OBSERVE",
    "CHK-CLUSTER-UNITS-DECERR-AFTER-WRITE",
    "CHK-CLUSTER-UNITS-CLUSTER-SIDE",
    "CHK-CLUSTER-UNITS-PAST-EXTENT",
)
_FENCE = (
    "SETUP<RESET_SIZE_DECERR<REMAP_REGIONS<JTAG_OBSERVE<DECERR_AFTER_WRITE"
    "<CLUSTER_SIDE<PAST_EXTENT<RESTORED"
)


class _OutputWatch:
    """Samples the SYS_OUT request probes at every clk_smc_i edge until stopped."""

    def __init__(self, dut) -> None:
        self.dut = dut
        self.stop = False
        self.aw_addrs: list[int] = []
        self.ar_addrs: list[int] = []
        self.samples = 0

    def _sample(self, name: str) -> int:
        value = getattr(self.dut, name).value
        assert value.is_resolvable, f"{name} is X/Z"
        return int(value)

    async def run(self) -> None:
        while not self.stop:
            await RisingEdge(self.dut.clk_smc_i)
            await ReadOnly()
            self.samples += 1
            if self._sample("tb_output_axi_awvalid"):
                self.aw_addrs.append(self._sample("tb_output_axi_awaddr"))
            if self._sample("tb_output_axi_arvalid"):
                self.ar_addrs.append(self._sample("tb_output_axi_araddr"))

    def mark(self) -> tuple[int, int]:
        return len(self.aw_addrs), len(self.ar_addrs)

    def since(self, mark: tuple[int, int]) -> tuple[list[int], list[int]]:
        return self.aw_addrs[mark[0] :], self.ar_addrs[mark[1] :]


class smc_region_gated_units_decode_test_seq(SmcCsrSeq):
    """Inbound DECERR at the PLIC, CLINT, BEU and remap regions above the fixed 16 MiB window,
    and the units reached through the Debug Module system bus."""

    def __init__(self, name: str = "smc_region_gated_units_decode_test_seq") -> None:
        super().__init__(name)
        self._stamps: list[tuple[str, int]] = []
        self._chk_marks: list[tuple[str, int]] = []
        self.fuse_state = "unsampled"
        self.watch: _OutputWatch | None = None
        self.region_size_saved: int | None = None
        self.past_text = ""
        self.restore_text = ""
        self.sba_accesses = 0

    def _mark_step(self, step_id: str) -> None:
        self._stamps.append((step_id, int(get_sim_time("ps"))))

    def _log_chk(self, chk_id: str, text: str) -> None:
        cocotb.log.info("%s: %s", chk_id, text)
        self._chk_marks.append((chk_id, int(get_sim_time("ps"))))

    async def _xfer(
        self,
        port: str,
        label: str,
        op: SmcSysAxiOp,
        addr: int,
        *,
        length: int = 4,
        wdata: int = 0,
        expected: int | None = None,
        expect_resp: int | None = None,
    ) -> SmcSysAxiItem:
        """One access on ``port`` (SEP or SYS).

        ``expect_resp`` makes the scoreboard enforce that exact error code; otherwise the
        access must be OKAY.
        """
        kind = "rd" if op == SmcSysAxiOp.READ else "wr"
        item = SmcSysAxiItem(f"{kind}_{port}_{label}")
        item.op = op
        item.addr = addr
        item.length = length
        item.wdata = wdata
        item.expected = expected
        if expect_resp is not None:
            item.allow_error = True
            item.expect_error = True
            item.expected_resp = expect_resp
        if port == "SEP":
            await self.start_item(item)
            await self.finish_item(item)
        else:
            await _OneShot(item, f"{kind}_{port}_{label}_os").start(
                self.env.sys_in_axi_agent.sequencer
            )
        self.accesses += 1
        assert item.resp_code is not None, f"{port} {label} @ 0x{addr:08x}: no response recorded"
        if expect_resp is not None:
            assert item.resp_code == expect_resp, (
                f"{port} {label} @ 0x{addr:08x}: resp "
                f"{_RESP_NAMES.get(item.resp_code, item.resp_code)}, want "
                f"{_RESP_NAMES.get(expect_resp)} (rdata 0x{item.rdata:x})"
            )
        else:
            assert item.resp_code == AXI_RESP_OKAY, (
                f"{port} {label} @ 0x{addr:08x}: resp "
                f"{_RESP_NAMES.get(item.resp_code, item.resp_code)}, want OKAY"
            )
        return item

    def _expect_decerr(self, *addrs: int) -> None:
        self.env.axi_monitor.expected_decerr_addrs.update(addrs)

    async def _write_region_size_ignored(self, label: str, value: int) -> None:
        """Write ``value`` to the read-only REGION_SIZE; it has to keep its reset value."""
        await self.csr_write(f"REGION_SIZE_{label}", REGION_SIZE, value)
        got = await self.csr_read(f"REGION_SIZE_{label}_RB", REGION_SIZE)
        assert got == REGION_SIZE_RESET, (
            f"REGION_SIZE reads 0x{got:x} after a write of 0x{value:x}; it is read-only and has "
            f"to stay at 0x{REGION_SIZE_RESET:x}"
        )

    async def _step_setup(self) -> None:
        await self.wait_fuse_sense_done(FUSE_WAIT_BOUND_SMC_CYCLES)
        states = []
        for name in ("tb_fuse_sense_done", "tb_fuse_reset_n", "tb_rst_warm_smc_clk_n"):
            sig = getattr(cocotb.top, name)
            assert sig.value.is_resolvable, f"{name} is X/Z after the wait"
            states.append(f"{name}={int(sig.value)}")
        self.fuse_state = ",".join(states)
        self.watch = _OutputWatch(cocotb.top)
        cocotb.start_soon(self.watch.run())
        await self.csr_write("INBOUND0_START_PASS_ALL", INBOUND0_START, 0x0, length=8)
        await self.csr_write("INBOUND0_END_PASS_ALL", INBOUND0_END, FILTER_PASS_END, length=8)
        await self.csr_write(
            "INBOUND0_CONFIG_PASS_ALL", INBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG, length=8
        )
        await self.csr_read("INBOUND0_START_RB", INBOUND0_START, expected=0x0, length=8)
        await self.csr_read("INBOUND0_END_RB", INBOUND0_END, expected=FILTER_PASS_END, length=8)
        await self.csr_read(
            "INBOUND0_CONFIG_RB", INBOUND0_FILTER_CONFIG, expected=PASS_ALL_CONFIG, length=8
        )
        self.region_size_saved = await self.csr_read(
            "REGION_SIZE_SAVE", REGION_SIZE, expected=REGION_SIZE_RESET
        )
        for _label, unit in UNITS:
            first, _last = generated_window(unit)
            self._expect_decerr(LOCAL_BASE + first)
        self._mark_step("S1")

    async def _step_reset_decerr(self) -> str:
        rows = []
        for port in PORTS:
            for label, addr in UNIT_BASES:
                rd = await self._xfer(
                    port, f"{label}_BASE_RESET", SmcSysAxiOp.READ, addr, expect_resp=AXI_RESP_DECERR
                )
                wr = await self._xfer(
                    port,
                    f"{label}_BASE_RESET",
                    SmcSysAxiOp.WRITE,
                    addr,
                    wdata=WRITE_PATTERN,
                    expect_resp=AXI_RESP_DECERR,
                )
                rows.append(
                    f"{port}:{label}@0x{addr:08X} rresp={_RESP_NAMES[rd.resp_code]} "
                    f"rdata=0x{rd.rdata & 0xFFFF_FFFF:08X} bresp={_RESP_NAMES[wr.resp_code]}"
                )
        self._mark_step("S2")
        return (
            f"at REGION_SIZE 0x{REGION_SIZE_RESET:X} the base of the PLIC, CLINT and four BEU "
            f"units answered DECERR on read and write over sep_axi_in and sys_axi_in; "
            f"rdata (not specified, measured): "
            f"{'; '.join(rows)}"
        )

    async def _step_remap_regions(self) -> str:
        await self._write_region_size_ignored("32M", REGION_SIZE_32M)
        counts_before = self._output_counts()
        mark = self.watch.mark()
        samples_at_mark = self.watch.samples
        self._expect_decerr(
            *(base + off for base in (LOCAL_BASE, GLOBAL_BASE) for off in REMAP_OFFSETS)
        )
        rows = []
        for port in PORTS:
            for base_name, base in (("LOCAL", LOCAL_BASE), ("GLOBAL", GLOBAL_BASE)):
                for off in REMAP_OFFSETS:
                    addr = base + off
                    tag = f"{base_name}_{off:08X}"
                    rd = await self._xfer(
                        port, tag, SmcSysAxiOp.READ, addr, length=8, expect_resp=AXI_RESP_DECERR
                    )
                    wr = await self._xfer(
                        port,
                        tag,
                        SmcSysAxiOp.WRITE,
                        addr,
                        length=8,
                        wdata=WRITE_PATTERN,
                        expect_resp=AXI_RESP_DECERR,
                    )
                    rows.append(f"{port}:0x{addr:08X} r={rd.resp_code} w={wr.resp_code}")
        controls = []
        for port in PORTS:
            await self._xfer(
                port,
                "SCRATCH_COLD0_PATTERN",
                SmcSysAxiOp.WRITE,
                SCRATCH_COLD_0,
                wdata=SCRATCH_PATTERN,
            )
            got = await self._xfer(
                port,
                "SCRATCH_COLD0_RB",
                SmcSysAxiOp.READ,
                SCRATCH_COLD_0,
                expected=SCRATCH_PATTERN,
            )
            await self._xfer(
                port, "SCRATCH_COLD0_CLEAR", SmcSysAxiOp.WRITE, SCRATCH_COLD_0, wdata=0
            )
            controls.append(f"{port}=0x{got.rdata & 0xFFFF_FFFF:08X}")
        aw_seen, ar_seen = self.watch.since(mark)
        counts_after = self._output_counts()
        assert not aw_seen and not ar_seen, (
            f"output_axi request during the remap-region DECERR legs: "
            f"aw {[hex(a) for a in aw_seen]} ar {[hex(a) for a in ar_seen]}"
        )
        assert counts_after == counts_before, (
            f"SYS_OUT counters moved {counts_before} -> {counts_after} during the remap-region legs"
        )
        self._mark_step("S3")
        return (
            f"REGION_SIZE stayed 0x{REGION_SIZE_RESET:X} after a write of 0x{REGION_SIZE_32M:X}: "
            f"first and last word of the M-mode "
            f"(0x{MMODE_FIRST:X}, 0x{MMODE_LAST:X}) and Xvisor (0x{XVISOR_FIRST:X}, "
            f"0x{XVISOR_LAST:X}) regions at LOCAL_BASE 0x{LOCAL_BASE:X} and GLOBAL_BASE "
            f"0x{GLOBAL_BASE:X} answered DECERR on read and write on both ports "
            f"({len(rows)} pairs, all resp=3); output_axi awvalid/arvalid idle over "
            f"{self.watch.samples - samples_at_mark} samples, SYS_OUT write/read counts {counts_after} unchanged; "
            f"in-window SCRATCH_COLD[0] positive control OKAY read-back {', '.join(controls)}"
        )

    def _output_counts(self) -> tuple[int, int]:
        counts = []
        for name in ("tb_output_axi_write_count", "tb_output_axi_read_count"):
            value = getattr(cocotb.top, name).value
            assert value.is_resolvable, f"{name} is X/Z"
            counts.append(int(value))
        return counts[0], counts[1]

    async def _step_jtag_observe(self) -> str:
        rows = []
        for region, off in (("MMODE", MMODE_FIRST), ("XVISOR", XVISOR_FIRST)):
            addr = LOCAL_BASE + off
            for kind in ("READ", "WRITE"):
                mark = self.watch.mark()
                counts_before = self._output_counts()
                if kind == "READ":
                    item = await jtag_axi_read(self, addr, allow_error=True)
                else:
                    item = await jtag_axi_write(self, addr, WRITE_PATTERN, allow_error=True)
                self.accesses += 1
                assert item.resp_code is not None, f"JTAG {kind} {region} @ 0x{addr:08x}: no resp"
                aw_seen, ar_seen = self.watch.since(mark)
                counts_after = self._output_counts()
                rows.append(
                    f"jtag {kind.lower()} {region}@0x{addr:08X} resp={_RESP_NAMES[item.resp_code]} "
                    f"output_aw={[hex(a) for a in aw_seen]} output_ar={[hex(a) for a in ar_seen]} "
                    f"sys_out_counts {counts_before}->{counts_after}"
                )
        self._mark_step("S4")
        return "; ".join(rows) + " (observe-only, not specified, measured)"

    async def _step_decerr_after_write(self) -> str:
        await self._write_region_size_ignored("256M", REGION_SIZE_256M)
        rows = []
        for port in PORTS:
            for label, addr in UNIT_BASES:
                rd = await self._xfer(
                    port,
                    f"{label}_BASE_AFTER_WRITE",
                    SmcSysAxiOp.READ,
                    addr,
                    expect_resp=AXI_RESP_DECERR,
                )
                rows.append(f"{port}:{label}={_RESP_NAMES[rd.resp_code]}")
        self._mark_step("S5")
        return (
            f"REGION_SIZE stayed 0x{REGION_SIZE_RESET:X} after a write of 0x{REGION_SIZE_256M:X} "
            f"and the base of the PLIC, CLINT and four BEU units still answered DECERR on both "
            f"ports: {', '.join(rows)}"
        )

    async def _sba_write_readback(self, sba: SmcDmSba, label: str, addr: int, flip: int) -> str:
        """Write the saved word with ``flip`` bits inverted through the system bus, require it
        to read back and restore the word.

        A read of BEU 0 `ENABLE`, whose reset value differs from every written word, sits
        between each write and its read-back, so `sbdata0` no longer holds the written word
        when the read-back runs.
        """
        saved = await sba.read(f"{label}_SAVE", addr)
        value = saved ^ flip
        await sba.write(f"{label}_SET", addr, value)
        between = await sba.read(f"{label}_BEU0_ENABLE_BETWEEN", BEU_ENABLE[0])
        assert between == ENABLE_RESET and between != value, (
            f"BEU0 ENABLE read 0x{between:x} between the write and the read-back of {label}, "
            f"reset 0x{ENABLE_RESET:x}"
        )
        got = await sba.read(f"{label}_RB", addr)
        assert got == value, (
            f"{label} @ 0x{addr:08x} read 0x{got:x} through the Debug Module after a write of "
            f"0x{value:x}"
        )
        await sba.write(f"{label}_RESTORE", addr, saved)
        back = await sba.read(f"{label}_RESTORE_RB", addr)
        assert back == saved, f"{label} @ 0x{addr:08x} read 0x{back:x} after restoring 0x{saved:x}"
        return f"{label} 0x{saved:X}->0x{got:X}->0x{back:X}"

    async def _step_cluster_side(self) -> str:
        sba = SmcDmSba(self, "smc_region_gated_units_sba")
        await sba.open()
        rows = [
            await self._sba_write_readback(
                sba, "PLIC_PRIORITY1", PLIC_PRIORITY_1, PLIC_PRIORITY_FLIP
            ),
            await self._sba_write_readback(
                sba, "PLIC_CORE3_SEIP_THRESHOLD", PLIC_LAST_RW, PLIC_THRESHOLD_FLIP
            ),
        ]
        saved_msip = await sba.read("CLINT_MSIP0_SAVE", CLINT_MSIP_0)
        assert saved_msip == MSIP_RESET, f"CLINT MSIP[0] read 0x{saved_msip:x}, reset {MSIP_RESET}"
        await sba.write("CLINT_MSIP0_SET", CLINT_MSIP_0, 1)
        # A read of another register in between, so the read-back below cannot be the written
        # word left in sbdata0.
        between = await sba.read("CLINT_MSIP0_BETWEEN", BEU_ENABLE[0])
        assert between == ENABLE_RESET, (
            f"BEU0 ENABLE read 0x{between:x} between the MSIP[0] write and its read-back, reset "
            f"0x{ENABLE_RESET:x}"
        )
        msip = await sba.read("CLINT_MSIP0_RB", CLINT_MSIP_0)
        probe = cocotb.top.tb_clint_msip.value
        assert probe.is_resolvable, f"tb_clint_msip is X/Z: {probe}"
        assert msip == 1 and int(probe) & 1, (
            f"CLINT MSIP[0] read 0x{msip:x} and tb_clint_msip=0x{int(probe):x} after a system bus "
            f"write of 1"
        )
        await sba.write("CLINT_MSIP0_CLEAR", CLINT_MSIP_0, MSIP_RESET)
        cleared = await sba.read("CLINT_MSIP0_CLEAR_RB", CLINT_MSIP_0)
        assert cleared == MSIP_RESET, f"CLINT MSIP[0] read 0x{cleared:x} after the clear"
        rows.append(
            f"CLINT_MSIP0 0x{saved_msip:X}->0x{msip:X}(tb_clint_msip=0x{int(probe):X})->0x0"
        )
        mtime = await sba.read("CLINT_MTIME", CLINT_MTIME, 8)
        assert mtime > 0, "CLINT MTIME read 0 through the Debug Module after the bring-up"
        rows.append(f"CLINT_MTIME=0x{mtime:X}")
        for core in range(4):
            enable = await sba.read(f"BEU{core}_ENABLE", BEU_ENABLE[core])
            assert enable == ENABLE_RESET, (
                f"BEU{core} ENABLE read 0x{enable:x} through the Debug Module, reset "
                f"0x{ENABLE_RESET:x}"
            )
            rows.append(f"BEU{core}_ENABLE=0x{enable:X}")
            rows.append(
                await self._sba_write_readback(
                    sba, f"BEU{core}_LOCAL_ENABLE", BEU_LOCAL_ENABLE[core], BEU_LOCAL_ENABLE_FLIP
                )
            )
        past = []
        for label, unit in UNITS:
            first, _last = generated_window(unit)
            addr = LOCAL_BASE + first + generated_decoded_extent(unit)
            value, error = await sba.try_read(f"{label}_PAST_OBS", addr)
            past.append(f"{label}@0x{addr:08X}=0x{value:X}/sberror={error}")
        assert sba.accesses == SBA_ACCESSES, (
            f"{sba.accesses} system bus accesses issued, {SBA_ACCESSES} planned"
        )
        self.sba_accesses = sba.accesses
        cocotb.log.info(
            "OBS-CLUSTER-UNITS-PAST-EXTENT-SBA: system bus read of the first address past each "
            "unit's decoded extent, value and sberror not specified, measured: %s",
            "; ".join(past),
        )
        self._mark_step("S6")
        return (
            f"through the Debug Module system bus ({sba.accesses} accesses, at most "
            f"{sba.max_polls} sbcs reads each): PLIC PRIORITY[1], PLIC CORE3_SEIP_THRESHOLD and "
            f"each BEU LOCAL_ENABLE read back a written word, with a read of another register "
            f"between the write and the read-back, and were restored; CLINT MSIP[0] read back 1 "
            f"with tb_clint_msip bit 0 set; CLINT MTIME read non-zero; each BEU ENABLE read its "
            f"reset 0x{ENABLE_RESET:X}: {', '.join(rows)}"
        )

    async def _step_past_extent(self) -> None:
        rows = []
        targets = []
        for label, unit in UNITS:
            first, last = generated_window(unit)
            past = LOCAL_BASE + first + generated_decoded_extent(unit)
            top = (LOCAL_BASE + last) & ~0x3
            assert LOCAL_BASE + first < past < top, f"{unit}: past 0x{past:x} top 0x{top:x}"
            assert first >= REGION_SIZE_RESET, f"{unit}: first 0x{first:x} inside the window"
            targets.append((label, past, top))
        self._expect_decerr(*(a for _l, past, top in targets for a in (past, top)))
        for port in PORTS:
            for label, past, top in targets:
                for where, addr in (("PAST", past), ("TOP", top)):
                    rd = await self._xfer(
                        port,
                        f"{label}_{where}",
                        SmcSysAxiOp.READ,
                        addr,
                        expect_resp=AXI_RESP_DECERR,
                    )
                    wr = await self._xfer(
                        port,
                        f"{label}_{where}",
                        SmcSysAxiOp.WRITE,
                        addr,
                        wdata=WRITE_PATTERN,
                        expect_resp=AXI_RESP_DECERR,
                    )
                    rows.append(
                        f"{port}:{label}.{where}@0x{addr:08X} rresp=DECERR "
                        f"rdata=0x{rd.rdata & 0xFFFF_FFFF:08X} bresp={_RESP_NAMES[wr.resp_code]}"
                    )
        self._mark_step("S7")
        self.past_text = "; ".join(rows)

    async def _step_restore(self) -> None:
        await self.csr_read("REGION_SIZE_END", REGION_SIZE, expected=REGION_SIZE_RESET)
        await self.csr_write(
            "INBOUND0_CONFIG_RESTORE", INBOUND0_FILTER_CONFIG, FILTER_CONFIG_RESET, length=8
        )
        await self.csr_write("INBOUND0_START_RESTORE", INBOUND0_START, FILTER_START_RESET, length=8)
        await self.csr_write("INBOUND0_END_RESTORE", INBOUND0_END, FILTER_END_RESET, length=8)
        await self.csr_read(
            "INBOUND0_START_RESTORE_RB", INBOUND0_START, expected=FILTER_START_RESET, length=8
        )
        await self.csr_read(
            "INBOUND0_END_RESTORE_RB", INBOUND0_END, expected=FILTER_END_RESET, length=8
        )
        await self.csr_read(
            "INBOUND0_CONFIG_RESTORE_RB",
            INBOUND0_FILTER_CONFIG,
            expected=FILTER_CONFIG_RESET,
            length=8,
        )
        self.watch.stop = True
        self._mark_step("RESTORED")

    async def body(self) -> None:
        await self._step_setup()
        text = await self._step_reset_decerr()
        self._log_chk("CHK-CLUSTER-UNITS-RESET-DECERR", text)
        text = await self._step_remap_regions()
        self._log_chk("CHK-REMAP-REGION-DECERR", text)
        text = await self._step_jtag_observe()
        self._log_chk("CHK-REMAP-REGION-JTAG-OBSERVE", text)
        text = await self._step_decerr_after_write()
        self._log_chk("CHK-CLUSTER-UNITS-DECERR-AFTER-WRITE", text)
        text = await self._step_cluster_side()
        self._log_chk("CHK-CLUSTER-UNITS-CLUSTER-SIDE", text)
        await self._step_past_extent()
        await self._step_restore()
        self._log_chk(
            "CHK-CLUSTER-UNITS-PAST-EXTENT",
            f"read and write DECERR at the first address past each unit's decoded extent and at "
            f"the last word of its aperture, read data printed (not specified, measured): "
            f"{self.past_text}; REGION_SIZE read 0x{REGION_SIZE_RESET:X} at the end (0x"
            f"{self.region_size_saved:X} at the start), inbound filter entry 0 restored to its "
            f"reset words",
        )

    def log_timeout_paths(self) -> None:
        cocotb.log.info(
            "CHK-TIMEOUT-PATHS: wait_fuse_sense_done sub-waits tb_fuse_sense_done, "
            "tb_fuse_reset_n, tb_rst_warm_smc_clk_n each bounded %d clk_smc_i rises, last "
            "observed %s; %d AXI accesses on sep_axi_in, sys_axi_in and jtag_axi_in each bounded "
            "by the driver timeout %d ns (allow_timeout False), all answered; %d system bus "
            "accesses each bounded by %d sbcs reads; Debug Module bring-up %s; output_axi probe "
            "sampler is a free-running task with no wait on a proof path, %d samples, stopped "
            "after the restore",
            FUSE_WAIT_BOUND_SMC_CYCLES,
            self.fuse_state,
            self.accesses,
            AXI_TIMEOUT_NS,
            self.sba_accesses,
            SBBUSY_BOUND,
            OPEN_WAITS,
            self.watch.samples,
        )

    def nonvac_fence(self, floor: int) -> None:
        ids = tuple(s for s, _ in self._stamps)
        assert ids == _STEPS, f"step ids {ids}, want {_STEPS}"
        times = [t for _, t in self._stamps]
        assert all(b > a for a, b in zip(times, times[1:])), f"step stamps not increasing: {times}"
        chk_ids = tuple(c for c, _ in self._chk_marks)
        assert chk_ids == _CHECKERS, f"checker lines {chk_ids}, want {_CHECKERS}"
        stamp_of = dict(self._stamps)
        chk_steps = ("S2", "S3", "S4", "S5", "S6", "RESTORED")
        for (chk_id, when), step in zip(self._chk_marks, chk_steps):
            assert when >= stamp_of[step], f"{chk_id} printed before its step {step} stamp"
        assert self.accesses >= floor, f"{self.accesses} accesses, floor {floor}"
        cocotb.log.info(
            "CHK-NONVAC: ordered fence %s; checker lines %s; accesses %d >= floor %d; stamps %s",
            _FENCE,
            ",".join(chk_ids),
            self.accesses,
            floor,
            ",".join(f"{s}={t}" for s, t in self._stamps),
        )
