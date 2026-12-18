# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smu_xbar_self_route_smc_test. No Force.

``hw/sys/smu/doc/index.adoc`` ("AXI Crossbar", the routing table by initiator
and decoded aperture) answers an ``smc_out`` request that matches the SMC
aperture with DECERR. ``hw/sys/smc/doc/fabric.adoc`` ("SMC input fabric")
sends an SMC-internal initiator's address inside the SMC window, at either the
local or the global base and REGION_SIZE long, to the local fabric rebased
onto LOCAL_BASE, so a request for the global window reaches the same register
as one for the local window and never leaves on ``smc_out``. The SMC output
remaps translate a request after that decision (``hw/sys/smu/doc/index.adoc``,
"AXI Crossbar"; ``hw/sys/smc/doc/fabric.adoc``, "SMC Output Remapping"): an
M-mode or Xvisor remap region whose offset lies in the SMC aperture gives the
request an address in the SMC aperture, it leaves on ``smc_out`` when the
outbound filter passes it, and the crossbar answers it with DECERR. The SMC
master the bench drives without firmware is the JTAG2AXI bridge.

With the outbound filter passing everything and GLOBAL_BASE and REGION_SIZE at
their reset values, a JTAG2AXI read at GLOBAL_BASE plus the VERSION_LO offset
answers SUCCESS with the VERSION_LO reset value, a write there answers SUCCESS,
and the crossbar's ``smc_out`` port (``smc_smn_out_*_count_o``) and the
``smc_in``, ``sep_in`` and ``ext_out`` taps do not move: a request issued into
the SMC window does not reach the crossbar's ``smc_out`` self-route cell.

With M-mode output remap region 0 valid at offset GLOBAL_BASE, a JTAG2AXI write
and read at the M-mode window base plus the VERSION_LO offset are remapped to
the same global-window address: each crosses the crossbar's ``smc_out`` port
once, the bridge's port into the SMC returns DECERR for both (the port's BRESP
and RRESP pins; the access status alone does not tell DECERR from SLVERR), and
the ``smc_in``, ``sep_in`` and ``ext_out`` taps, with the AWVALID cycle count
of ``smu_axi_out``, do not move. With the region
cleared, a write and read at the same window address answer SUCCESS, return the
written word and each cross ``smc_out`` and ``smu_axi_out`` once, so the DECERR
belongs to the remapped address and not to the window.

The other controls in the same run: the VERSION_LO read at the local alias
answers SUCCESS with its reset value before and after, and a write and read
outside both apertures leave on ``smu_axi_out`` with SUCCESS and return the
written word, so the outbound path is open, the ``smc_out`` taps count it, and
the global-window access stayed local by decode.

Not observed: the address of the request at the crossbar's ``smc_out`` port
(the bench has no address tap there); the remapped address is established by
the region 0 offset read back, the DECERR code and the idle ``ext_out`` taps.
The Xvisor remap takes the same path and is not driven.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import (
    _REPO_ROOT,
    SMC_CHIP_CONFIG_VERSION_LO,
    SMC_CHIP_CONFIG_VERSION_LO_RESET,
    c_header_u32,
    smc_addr,
    smc_indexed_addr,
)
from seq_lib.smu_boundary_regs import smc_base_config_u32
from seq_lib.smu_filter_helpers import (
    SMC_APERTURE_GLOBAL_BASE_REG,
    SMC_APERTURE_LOCAL_BASE,
    SMC_APERTURE_REGION_SIZE_REG,
    program_outbound0_pass_all,
)
from seq_lib.smu_jtag_helpers import (
    DTP_DEFAULT_IDCODE,
    J2A_STATUS_DECERR,
    J2A_STATUS_SUCCESS,
    SMC_DBG_AXSIZE_4B,
    axi64_pack32,
    axi64_unpack32,
    jtag2axi_single_read,
    jtag2axi_single_write,
    make_smu_jtag_tap,
    require_jtag_tdo_resolved,
    sample_smc_dbg_responses,
    smc_dbg_response,
)

EVIDENCE = "CHK-XBAR-SELF-SMC-LOCAL"
EVIDENCE_REMAP = "CHK-XBAR-SELF-SMC-REMAP-DECERR"
AXI_RESP_DECERR = 3
GLOBAL_BASE_RESET = smc_base_config_u32("SMC_BASE_CONFIG__GLOBAL_BASE__BASE_reset")
REGION_SIZE_RESET = smc_base_config_u32("SMC_BASE_CONFIG__REGION_SIZE__SIZE_reset")
VERSION_LO_OFFSET = SMC_CHIP_CONFIG_VERSION_LO - SMC_APERTURE_LOCAL_BASE
SELF_ADDR = GLOBAL_BASE_RESET + VERSION_LO_OFFSET
# A word outside both apertures at their reset values (SEP: 0 to 16 MiB, SMC:
# GLOBAL_BASE to GLOBAL_BASE + 16 MiB), answered by the bench responder.
EGRESS_ADDR = 0x0200_0000
EGRESS_WORD = 0x5E1F_0C1D
SELF_WORD = 0xDEC0_DE5E
# M-mode output remap region 0 (1 MiB regions): the first megabyte of the
# M-mode window, sent to the first megabyte of the SMC aperture, so the window
# word at the VERSION_LO offset is remapped to SELF_ADDR.
MMODE_REMAP_0 = smc_indexed_addr("SMC_TOP_SMC_MMODE_REMAP_WRAP_OUTPUT_REMAP_REGION_BASE_ADDR", 0)
OUTPUT_REMAP_VALID = c_header_u32(
    _REPO_ROOT / "hw/ip/output_remap/regs/gen/c/output_remap.h",
    "OUTPUT_REMAP__OUTPUT_REMAP_REGION__REGION_ATTRS__VALID_bm",
)
REMAP_SELF = OUTPUT_REMAP_VALID | GLOBAL_BASE_RESET
REMAP_ADDR = smc_addr("SMC_TOP_MMODE_REGION_BASE_ADDR") + VERSION_LO_OFFSET
REMAP_WORD = 0x0DEC_E226
WINDOW_WORD = 0x51D0_C0DE
# smc_in, sep_in and ext_out taps that a global-window access must not move.
SUBORDINATE_TAPS = (
    "smc_xbar_in_aw_count_o",
    "smc_xbar_in_ar_count_o",
    "sep_xbar_in_aw_count_o",
    "sep_xbar_in_ar_count_o",
    "smu_axi_out_write_count_o",
    "smu_axi_out_read_count_o",
)
SMC_OUT_TAPS = ("smc_smn_out_aw_count_o", "smc_smn_out_ar_count_o")
EGRESS_TAPS = ("smu_axi_out_write_count_o", "smu_axi_out_read_count_o")
# Cycles with AWVALID on smu_axi_out: a write request forwarded to ext_out moves
# it before any response completes.
EXT_OUT_AW_TAP = ("smu_axi_out_aw_valid_cycles_o",)
TAP_SETTLE_CYCLES = 64
EGRESS_POLL_CYCLES = 4000


class smu_xbar_self_route_smc_test_seq:
    """A global-window access stays local; an M-mode remap into the aperture gets DECERR."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.log = test.logger
        self.sb = test.env.scoreboard
        self.done = False

    def _tap(self, name: str) -> int:
        pin = getattr(self.dut, name, None)
        if pin is None:
            raise AssertionError(f"{name} unobservable on this TB top")
        val = pin.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on {name}: {val}")
        return int(val)

    def _taps(self, names: tuple[str, ...]) -> dict[str, int]:
        return {name: self._tap(name) for name in names}

    def _deltas(self, names: tuple[str, ...], before: dict[str, int]) -> dict[str, int]:
        return {name: self._tap(name) - before[name] for name in names}

    async def _rd32(self, addr: int, what: str) -> tuple[int, int]:
        status, rdata = await jtag2axi_single_read(
            self.jtag, addr, size=SMC_DBG_AXSIZE_4B, require_complete=True
        )
        require_jtag_tdo_resolved(f"{what} RD @0x{addr:08x}")
        return status, axi64_unpack32(addr, rdata)

    async def _wr32(self, addr: int, data: int, what: str) -> int:
        wstrb, beat = axi64_pack32(addr, data)
        status, _ = await jtag2axi_single_write(
            self.jtag, addr, beat, wstrb=wstrb, size=SMC_DBG_AXSIZE_4B, require_complete=True
        )
        require_jtag_tdo_resolved(f"{what} WR @0x{addr:08x}")
        return status

    async def _remap0(self, value: int, what: str) -> tuple[int, int, int]:
        """Write M-mode remap region 0 and read it back: (write status, read status, value)."""
        st_wr, _ = await jtag2axi_single_write(
            self.jtag, MMODE_REMAP_0, value, require_complete=True
        )
        require_jtag_tdo_resolved(f"{what} WR @0x{MMODE_REMAP_0:08x}")
        st_rd, rdata = await jtag2axi_single_read(self.jtag, MMODE_REMAP_0, require_complete=True)
        require_jtag_tdo_resolved(f"{what} RD @0x{MMODE_REMAP_0:08x}")
        return st_wr, st_rd, int(rdata)

    async def _remap_decerr(self) -> None:
        """An M-mode remap into the SMC aperture reaches the crossbar's smc_out DECERR cell."""
        dut = self.dut
        sb = self.sb
        programmed = await self._remap0(REMAP_SELF, "MMODE_REMAP_0")
        before_sub = self._taps(SUBORDINATE_TAPS + EXT_OUT_AW_TAP)
        before_out = self._taps(SMC_OUT_TAPS)
        port = sample_smc_dbg_responses(dut)
        st_wr = await self._wr32(REMAP_ADDR, REMAP_WORD, "remapped window")
        bresp = smc_dbg_response(port, sample_smc_dbg_responses(dut), read=False)
        port = sample_smc_dbg_responses(dut)
        st_rd, _ = await self._rd32(REMAP_ADDR, "remapped window")
        rresp = smc_dbg_response(port, sample_smc_dbg_responses(dut), read=True)
        await ClockCycles(dut.clk_smu_i, TAP_SETTLE_CYCLES)
        subordinate = self._deltas(SUBORDINATE_TAPS + EXT_OUT_AW_TAP, before_sub)
        smc_out = self._deltas(SMC_OUT_TAPS, before_out)
        cleared = await self._remap0(0, "MMODE_REMAP_0 clear")
        self.log.info(
            "CHK-XBAR-SELF-SMC-REMAP-DECERR: M-mode remap region 0 = 0x%016x (wr/rd status "
            "%d/%d); write/read at 0x%08x, which that offset maps to 0x%08x (address not "
            "observed), status=%d/%d bridge port BRESP=%s RRESP=%s; crossbar smc_out port %s; "
            "smc_in, sep_in and ext_out taps %s; "
            "region 0 cleared to 0x%016x (wr/rd status %d/%d)",
            programmed[2],
            programmed[0],
            programmed[1],
            REMAP_ADDR,
            SELF_ADDR,
            st_wr,
            st_rd,
            bresp,
            rresp,
            smc_out,
            subordinate,
            cleared[2],
            cleared[0],
            cleared[1],
        )
        sb.expect_eq(
            "CHK-XBAR-SELF-SMC-REMAP-DECERR with M-mode output remap region 0 valid at offset "
            f"GLOBAL_BASE, the JTAG2AXI write and read at 0x{REMAP_ADDR:08x} each cross the "
            "crossbar's smc_out port once and return DECERR at the bridge port, the smc_in, "
            "sep_in and ext_out taps do not move, and region 0 reads back as written and as "
            "cleared",
            (programmed, st_wr, bresp, st_rd, rresp, smc_out, subordinate, cleared),
            (
                (J2A_STATUS_SUCCESS, J2A_STATUS_SUCCESS, REMAP_SELF),
                J2A_STATUS_DECERR,
                AXI_RESP_DECERR,
                J2A_STATUS_DECERR,
                AXI_RESP_DECERR,
                dict.fromkeys(SMC_OUT_TAPS, 1),
                dict.fromkeys(SUBORDINATE_TAPS + EXT_OUT_AW_TAP, 0),
                (J2A_STATUS_SUCCESS, J2A_STATUS_SUCCESS, 0),
            ),
            evidence=EVIDENCE_REMAP,
        )

        # The same window word with region 0 cleared leaves by the default path.
        before = self._taps(EGRESS_TAPS)
        before_out = self._taps(SMC_OUT_TAPS)
        st_wr = await self._wr32(REMAP_ADDR, WINDOW_WORD, "window, region cleared")
        st_rd, word = await self._rd32(REMAP_ADDR, "window, region cleared")
        for _ in range(EGRESS_POLL_CYCLES // TAP_SETTLE_CYCLES):
            if all(delta >= 1 for delta in self._deltas(EGRESS_TAPS, before).values()):
                break
            await ClockCycles(dut.clk_smu_i, TAP_SETTLE_CYCLES)
        egress = self._deltas(EGRESS_TAPS, before)
        smc_out = self._deltas(SMC_OUT_TAPS, before_out)
        self.log.info(
            "control: region 0 cleared, JTAG2AXI write/read at 0x%08x status=%d/%d data=0x%08x "
            "smc_out %s smu_axi_out %s",
            REMAP_ADDR,
            st_wr,
            st_rd,
            word,
            smc_out,
            egress,
        )
        sb.expect_eq(
            f"with region 0 cleared, a JTAG2AXI write and read at 0x{REMAP_ADDR:08x} answer "
            "SUCCESS, return the written word, and each cross the crossbar's smc_out port and "
            "smu_axi_out once",
            (st_wr, st_rd, word, smc_out, egress),
            (
                J2A_STATUS_SUCCESS,
                J2A_STATUS_SUCCESS,
                WINDOW_WORD,
                dict.fromkeys(SMC_OUT_TAPS, 1),
                dict.fromkeys(EGRESS_TAPS, 1),
            ),
            evidence=EVIDENCE_REMAP,
        )

    async def _version_lo(self, when: str) -> None:
        status, data = await self._rd32(SMC_CHIP_CONFIG_VERSION_LO, f"VERSION_LO {when}")
        self.sb.expect_eq(
            f"the local alias read of VERSION_LO answers SUCCESS with its reset value {when}",
            (status, data),
            (J2A_STATUS_SUCCESS, SMC_CHIP_CONFIG_VERSION_LO_RESET),
            evidence=EVIDENCE,
        )

    async def run(self) -> None:
        dut = self.dut
        sb = self.sb
        await self.cfg.reset_done.wait()
        self.jtag = make_smu_jtag_tap(dut, self.cfg.jtag_period_ns)
        await self.jtag.reset_tap()
        await self.jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await self.jtag.step_tms(0)
        idcode = await self.jtag.read_idcode()
        if idcode != DTP_DEFAULT_IDCODE:
            raise AssertionError(f"IDCODE want 0x{DTP_DEFAULT_IDCODE:x} got 0x{idcode:08x}")
        if self._tap("tb_smc_jtag2axi_security_disable") & 1:
            raise AssertionError("SMC JTAG2AXI gated; no access can run")

        # S1: the SMC aperture at its reset values, the outbound path open.
        st_base, base = await self._rd32(SMC_APERTURE_GLOBAL_BASE_REG, "GLOBAL_BASE")
        st_size, size = await self._rd32(SMC_APERTURE_REGION_SIZE_REG, "REGION_SIZE")
        sb.expect_eq(
            "GLOBAL_BASE and REGION_SIZE read their reset values, the SMC aperture under test",
            (st_base, base, st_size, size),
            (J2A_STATUS_SUCCESS, GLOBAL_BASE_RESET, J2A_STATUS_SUCCESS, REGION_SIZE_RESET),
        )
        await program_outbound0_pass_all(self.jtag, scoreboard=sb)
        await self._version_lo("before the global-window accesses")

        # S2: control, a word outside both apertures crosses smc_out and leaves on
        # smu_axi_out.
        before = self._taps(EGRESS_TAPS)
        before_out = self._taps(SMC_OUT_TAPS)
        st_wr = await self._wr32(EGRESS_ADDR, EGRESS_WORD, "egress")
        st_rd, word = await self._rd32(EGRESS_ADDR, "egress")
        for _ in range(EGRESS_POLL_CYCLES // TAP_SETTLE_CYCLES):
            if all(delta >= 1 for delta in self._deltas(EGRESS_TAPS, before).values()):
                break
            await ClockCycles(dut.clk_smu_i, TAP_SETTLE_CYCLES)
        egress = self._deltas(EGRESS_TAPS, before)
        smc_out = self._deltas(SMC_OUT_TAPS, before_out)
        self.log.info(
            "control: JTAG2AXI write/read at 0x%08x status=%d/%d data=0x%08x smc_out %s "
            "smu_axi_out %s",
            EGRESS_ADDR,
            st_wr,
            st_rd,
            word,
            smc_out,
            egress,
        )
        sb.expect_eq(
            f"a JTAG2AXI write and read at 0x{EGRESS_ADDR:08x}, outside both apertures, answer "
            "SUCCESS, return the written word, and each cross the crossbar's smc_out port and "
            "smu_axi_out once",
            (st_wr, st_rd, word, smc_out, egress),
            (
                J2A_STATUS_SUCCESS,
                J2A_STATUS_SUCCESS,
                EGRESS_WORD,
                dict.fromkeys(SMC_OUT_TAPS, 1),
                dict.fromkeys(EGRESS_TAPS, 1),
            ),
            evidence=EVIDENCE,
        )

        # S3: the SMC's own global window, GLOBAL_BASE plus the VERSION_LO offset.
        before_sub = self._taps(SUBORDINATE_TAPS)
        before_out = self._taps(SMC_OUT_TAPS)
        st_wr = await self._wr32(SELF_ADDR, SELF_WORD, "global window")
        st_rd, data = await self._rd32(SELF_ADDR, "global window")
        await ClockCycles(dut.clk_smu_i, TAP_SETTLE_CYCLES)
        subordinate = self._deltas(SUBORDINATE_TAPS, before_sub)
        smc_out = self._deltas(SMC_OUT_TAPS, before_out)
        self.log.info(
            "CHK-XBAR-SELF-SMC-LOCAL: write/read at 0x%08x (GLOBAL_BASE 0x%08x + VERSION_LO "
            "offset 0x%08x) status=%d/%d rdata=0x%08x; crossbar smc_out port %s; smc_in, sep_in "
            "and ext_out taps %s",
            SELF_ADDR,
            GLOBAL_BASE_RESET,
            VERSION_LO_OFFSET,
            st_wr,
            st_rd,
            data,
            smc_out,
            subordinate,
        )
        sb.expect_eq(
            f"CHK-XBAR-SELF-SMC-LOCAL the JTAG2AXI write and read at 0x{SELF_ADDR:08x} in the "
            "SMC's own global window answer SUCCESS, the read returns the VERSION_LO reset value, "
            "and neither reaches the crossbar's smc_out port nor the smc_in, sep_in and ext_out "
            "taps",
            (st_wr, st_rd, data, smc_out, subordinate),
            (
                J2A_STATUS_SUCCESS,
                J2A_STATUS_SUCCESS,
                SMC_CHIP_CONFIG_VERSION_LO_RESET,
                dict.fromkeys(SMC_OUT_TAPS, 0),
                dict.fromkeys(SUBORDINATE_TAPS, 0),
            ),
            evidence=EVIDENCE,
        )

        # S4: an M-mode output remap into the SMC aperture reaches the crossbar.
        await self._remap_decerr()

        # S5: the bridge and the local alias recover.
        await self._version_lo("after the global-window and remapped accesses")
        self.done = True
