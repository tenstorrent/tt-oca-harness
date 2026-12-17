# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""PERIPH-EXT: the SMC adopter external window, over J2A.

``hw/sys/smc/doc/memmap.adoc`` ("AXI-Lite External Window") places the window
at SMC BASE + 0x040_0000, splits it into a mandatory region at the window base
and a supplementary region at +0x4000, and passes whatever no block claims
through to the adopter external port. The register map generated from
``smc.rdl`` (``hw/sys/smc/regs/gen/c/smc_addr.h``) places EFUSE_SHIM_CTRL at
the mandatory-region base, the straps pair in the mandatory region, and
records how far the allocated blocks reach.

S1: EFUSE_SHIM_CTRL.EFUSE_BANK_INIT_TIME reads its RDL reset value, takes a
    new value, and takes the reset value back -- the shim port carries both a
    request and a response.
S2: the straps pair answers, and the first word past it, which no block claims,
    returns DECERR, compared as the bridge status and as the RRESP the bridge's
    port into the SMC receives. The pair is what separates "the window is
    decoded" from "nothing is behind it": a default slave returning zeros
    would answer the straps read too.
S3: the SMC aperture keeps the window local. BASE_CONFIG.REGION_SIZE is
    read-only and fixed at 16 MiB (smc_base_config.rdl), so a write of the
    size that would end the aperture at the window is ignored: REGION_SIZE
    and smc_region_size_o keep the reset value, and the shim read after the
    write is still answered on-chiplet with nothing leaving through the
    output fabric. The outbound path is opened first, and a JTAG2AXI write
    and read at 0x0200_0000, outside both the SEP and the SMC aperture, leave
    on smu_axi_out (one outbound write, one outbound read, the written word
    returned by the bench responder): that is the positive control for the
    outbound read count the S3 checks require to stay still.

32-bit CSRs at addr[2]=1 use the upper 64b J2A lane (wstrb=0xF0), matching
``wdt_unlock``.
"""

from __future__ import annotations

from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles
from ocah_axi_vip import RESP_DECERR, resp_name
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import (
    c_header_u32,
    smc_addr,
)
from seq_lib.smu_boundary_regs import smc_base_config_u32
from seq_lib.smu_filter_helpers import program_outbound0_pass_all
from seq_lib.smu_jtag_helpers import (
    DTP_DEFAULT_IDCODE,
    J2A_STATUS_DECERR,
    J2A_STATUS_SUCCESS,
    SMC_DBG_AXSIZE_4B,
    jtag2axi_single_read,
    jtag2axi_single_write,
    make_smu_jtag_tap,
    require_jtag_tdo_resolved,
    smc_dbg_probe,
)

_REPO_ROOT = Path(__file__).resolve().parents[6]
_EFUSE_SHIM_CTRL_C = _REPO_ROOT / "hw" / "ip" / "efuse" / "dv" / "models" / "regs" / "gen" / "c"

# hw/sys/smc/doc/memmap.adoc, "AXI-Lite External Window": the window, its
# mandatory region at the base and its supplementary region above it.
EXTERNAL_BASE = smc_addr("SMC_TOP_SMC_EXTERNAL_BASE_ADDR")
EXT_MANDATORY_BASE = smc_addr("SMC_TOP_SMC_EXTERNAL_MANDATORY_BASE_ADDR")
EXT_SUPPLEMENTARY_BASE = smc_addr("SMC_TOP_SMC_EXTERNAL_SUPPLEMENTARY_BASE_ADDR")

EFUSE_SHIM_BASE = smc_addr("SMC_TOP_SMC_EXTERNAL_MANDATORY_EFUSE_SHIM_CTRL_BASE_ADDR")
# The shim behind the eFuse bank-control port follows efuse_shim_ctrl.rdl; the
# SMC map fixes only where the block sits.
EFUSE_BANK_INIT_TIME = EFUSE_SHIM_BASE + c_header_u32(
    _EFUSE_SHIM_CTRL_C / "efuse_shim_ctrl_addr.h",
    "EFUSE_SHIM_CTRL_EFUSE_BANK_INIT_TIME_BASE_ADDR",
)
EFUSE_BANK_INIT_TIME_RESET = c_header_u32(
    _EFUSE_SHIM_CTRL_C / "efuse_shim_ctrl.h",
    "EFUSE_SHIM_CTRL__EFUSE_BANK_INIT_TIME__INIT_TIME_reset",
)
# A value the reset cannot be mistaken for, inside the 32-bit field.
EFUSE_BANK_INIT_TIME_PROBE = 0x0000_0155

# The boot ROM reads the strap registers the SMC map places in the
# mandatory region.
EXT_STRAPS_LO = smc_addr("SMC_TOP_SMC_EXTERNAL_MANDATORY_STRAPS_STRAPS_LO_BASE_ADDR")
EXT_STRAPS_HI = smc_addr("SMC_TOP_SMC_EXTERNAL_MANDATORY_STRAPS_STRAPS_HI_BASE_ADDR")
# The first word past the straps pair: inside the mandatory region, below the
# supplementary region, and claimed by no block. memmap.adoc passes what no block
# claims through to the adopter external port, and hw/sys/smu/doc/port_table.adoc ties that port's
# response to DECERR when nothing is attached. On this bench the reference integration answers
# it: memmap.adoc ("AXI-Lite External Window"), "The reference integration
# (`hw/top/smc_ip_integration.sv`) terminates unclaimed accesses in the window with a DECERR
# response via the `prim_axi_lite_err_slv` helper; this is one integration choice, not a
# requirement."
EXT_UNMAPPED = EXT_STRAPS_HI + 4

REGION_SIZE_ADDR = smc_addr("SMC_TOP_SMC_BASE_CONFIG_REGION_SIZE_BASE_ADDR")
REGION_SIZE_RESET = smc_base_config_u32("SMC_BASE_CONFIG__REGION_SIZE__SIZE_reset")
LOCAL_BASE_RESET = smc_base_config_u32("SMC_BASE_CONFIG__LOCAL_BASE__BASE_reset")
# smc_base_config.rdl: REGION_SIZE is read-only, 16 MiB, fixed. This size would
# end the local aperture exactly at the window; the write of it must be ignored.
REGION_SIZE_SHRUNK = EXTERNAL_BASE - LOCAL_BASE_RESET
# clk_smu_i cycles over which smc_region_size_o and the outbound read counter
# are sampled after the ignored write and after the shim read.
HOLD_CYCLES = 64
GLOBAL_BASE_RESET = smc_base_config_u32("SMC_BASE_CONFIG__GLOBAL_BASE__BASE_reset")
SEP_GLOBAL_BASE_RESET = c_header_u32(
    _REPO_ROOT / "hw" / "sys" / "sep" / "regs" / "gen" / "c" / "blocks" / "sep_cpu_ctrl.h",
    "SEP_CPU_CTRL__SEP_GLOBAL_BASE_ADDR__ADDR_reset",
)
SEP_REGION_SIZE_RESET = c_header_u32(
    _REPO_ROOT / "hw" / "sys" / "sep" / "regs" / "gen" / "c" / "blocks" / "sep_cpu_ctrl.h",
    "SEP_CPU_CTRL__SEP_REGION_SIZE__SIZE_reset",
)
# hw/sys/smu/doc/index.adoc ("AXI Crossbar"): ext_out has no address rule and takes
# every smc_out request the SEP and SMC aperture rules do not claim. This word lies
# outside the SEP aperture [SEP_GLOBAL_BASE_ADDR, + SEP_REGION_SIZE) and outside the
# SMC global [GLOBAL_BASE, + REGION_SIZE) and local alias windows at their resets.
# No SMC document states how the JTAG2AXI bridge decodes it (fabric.adoc gives the
# bridge only "Alias remap, filtering, destination"); that it leaves on smu_axi_out
# is shown in the run by the outbound counts of the egress control, as in
# smu_xbar_self_route_smc_test.
EGRESS_ADDR = 0x0200_0000
EGRESS_WORD = 0x5E1F_0C1D


def _require_window_map() -> None:
    """Refuse to run if the sources above disagree about the window."""
    facts = (
        (EXT_MANDATORY_BASE == EXTERNAL_BASE, "mandatory region is not at the window base"),
        (
            EXT_SUPPLEMENTARY_BASE == EXTERNAL_BASE + 0x4000,
            "supplementary region is not at +0x4000",
        ),
        (
            EXT_MANDATORY_BASE <= EFUSE_SHIM_BASE < EXT_SUPPLEMENTARY_BASE,
            "eFuse shim is outside the mandatory region",
        ),
        (
            EXT_MANDATORY_BASE <= EXT_STRAPS_LO and EXT_STRAPS_HI + 4 <= EXT_SUPPLEMENTARY_BASE,
            "straps pair is outside the mandatory region",
        ),
        (
            EXT_UNMAPPED < EXT_SUPPLEMENTARY_BASE,
            "unallocated probe is outside the mandatory region",
        ),
        (
            (REGION_SIZE_SHRUNK & (REGION_SIZE_SHRUNK - 1)) == 0
            and LOCAL_BASE_RESET % REGION_SIZE_SHRUNK == 0,
            "shrunk REGION_SIZE is not a power of two LOCAL_BASE is aligned to",
        ),
        (
            0 < REGION_SIZE_SHRUNK < REGION_SIZE_RESET,
            "shrunk REGION_SIZE does not shrink the reset",
        ),
        (
            not SEP_GLOBAL_BASE_RESET <= EGRESS_ADDR < SEP_GLOBAL_BASE_RESET + SEP_REGION_SIZE_RESET
            and not GLOBAL_BASE_RESET <= EGRESS_ADDR < GLOBAL_BASE_RESET + REGION_SIZE_RESET
            and not LOCAL_BASE_RESET <= EGRESS_ADDR < LOCAL_BASE_RESET + REGION_SIZE_RESET,
            "egress control address lies inside an aperture",
        ),
    )
    bad = [msg for ok, msg in facts if not ok]
    if bad:
        raise RuntimeError("adopter external window map: " + "; ".join(bad))


_require_window_map()


class smu_periph_ext_window_test_seq:
    """eFuse bank-control shim CSR and the adopter external window."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.s1_ok = False
        self.s2_ok = False
        self.s3_ok = False

    def _log(self, msg: str) -> None:
        cocotb.log.info(msg)

    def _sample_int(self, name: str) -> int:
        pin = getattr(self.dut, name, None)
        if pin is None:
            raise AssertionError(f"{name} unobservable on this tb_top")
        val = pin.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on {name}: {val}")
        return int(val)

    @staticmethod
    def _lane(addr: int, data: int = 0) -> tuple[int, int]:
        """Map a 32b CSR onto the 64b J2A data/wstrb lane (see wdt_unlock)."""
        word = int(data) & 0xFFFF_FFFF
        if addr & 0x4:
            return word << 32, 0xF0
        return word, 0x0F

    async def _j2a_rd32(self, jtag, addr: int, label: str) -> tuple[int, int]:
        st, rdata = await jtag2axi_single_read(
            jtag, addr, size=SMC_DBG_AXSIZE_4B, require_complete=True
        )
        require_jtag_tdo_resolved(f"J2A RD {label}")
        raw = int(rdata)
        word = (raw >> 32) & 0xFFFF_FFFF if addr & 0x4 else raw & 0xFFFF_FFFF
        return st, word

    async def _j2a_wr32(self, jtag, addr: int, data: int, label: str) -> int:
        packed, wstrb = self._lane(addr, data)
        st, _ = await jtag2axi_single_write(
            jtag,
            addr,
            packed,
            wstrb=wstrb,
            size=SMC_DBG_AXSIZE_4B,
            require_complete=True,
        )
        require_jtag_tdo_resolved(f"J2A WR {label}")
        return st

    async def _bring_up_tap(self):
        dut = self.dut
        jtag = make_smu_jtag_tap(dut, self.cfg.jtag_period_ns)
        await jtag.reset_tap()
        await jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await jtag.step_tms(0)
        idcode = await jtag.read_idcode()
        if idcode != DTP_DEFAULT_IDCODE:
            raise AssertionError(f"IDCODE want 0x{DTP_DEFAULT_IDCODE:x} got 0x{idcode:08x}")
        gate = self._sample_int("tb_smc_jtag2axi_security_disable") & 1
        if gate != 0:
            raise AssertionError(f"SMC J2A still gated after TCK sync: security_disable={gate}")
        return jtag

    async def _step_efuse_shim(self, jtag, sb) -> None:
        """S1: the eFuse bank-control shim CSR reads, writes and restores."""
        st_rst, at_reset = await self._j2a_rd32(jtag, EFUSE_BANK_INIT_TIME, "INIT_TIME reset")
        sb.expect_eq("CHK-PERIPH-EXT-SHIM-RD status", st_rst, J2A_STATUS_SUCCESS)
        sb.expect_eq(
            "CHK-PERIPH-EXT-SHIM-RESET INIT_TIME at reset",
            at_reset,
            EFUSE_BANK_INIT_TIME_RESET,
            evidence="CHK-PERIPH-EXT-SHIM",
        )

        st_wr = await self._j2a_wr32(
            jtag, EFUSE_BANK_INIT_TIME, EFUSE_BANK_INIT_TIME_PROBE, "INIT_TIME probe"
        )
        sb.expect_eq("CHK-PERIPH-EXT-SHIM-WR status", st_wr, J2A_STATUS_SUCCESS)
        st_rb, readback = await self._j2a_rd32(jtag, EFUSE_BANK_INIT_TIME, "INIT_TIME readback")
        sb.expect_eq("CHK-PERIPH-EXT-SHIM-RB status", st_rb, J2A_STATUS_SUCCESS)
        sb.expect_eq(
            "CHK-PERIPH-EXT-SHIM-RW INIT_TIME takes the written value",
            readback,
            EFUSE_BANK_INIT_TIME_PROBE,
        )

        st_res = await self._j2a_wr32(
            jtag, EFUSE_BANK_INIT_TIME, EFUSE_BANK_INIT_TIME_RESET, "INIT_TIME restore"
        )
        sb.expect_eq("CHK-PERIPH-EXT-SHIM-RESTORE status", st_res, J2A_STATUS_SUCCESS)
        _, restored = await self._j2a_rd32(jtag, EFUSE_BANK_INIT_TIME, "INIT_TIME restored")
        sb.expect_eq(
            "CHK-PERIPH-EXT-SHIM-RESTORE INIT_TIME back to reset",
            restored,
            EFUSE_BANK_INIT_TIME_RESET,
        )
        self._log(
            f"CHK-PERIPH-EXT-SHIM: INIT_TIME reset=0x{at_reset:08x} "
            f"probe=0x{readback:08x} restored=0x{restored:08x}"
        )
        self.s1_ok = True

    async def _step_macro_window(self, jtag, sb) -> None:
        """S2: the window answers on the straps pair and DECERRs above every allocation."""
        st_lo, data_lo = await self._j2a_rd32(jtag, EXT_STRAPS_LO, "STRAPS_LO")
        st_hi, data_hi = await self._j2a_rd32(jtag, EXT_STRAPS_HI, "STRAPS_HI")
        sb.expect_eq("CHK-PERIPH-EXT-STRAPS-LO decoded", st_lo, J2A_STATUS_SUCCESS)
        sb.expect_eq(
            "CHK-PERIPH-EXT-STRAPS-HI decoded",
            st_hi,
            J2A_STATUS_SUCCESS,
            evidence="CHK-PERIPH-EXT-STRAPS",
        )

        # The bridge status reduces SLVERR and DECERR to one value, so the RRESP the bridge's
        # SMC port received for the read is compared with DECERR as well.
        (st_un, data_un), rresp_un = await smc_dbg_probe(
            self.dut, self._j2a_rd32(jtag, EXT_UNMAPPED, "unmapped macro offset"), read=True
        )
        sb.expect_eq(
            "CHK-PERIPH-EXT-UNMAPPED decode-errors: (bridge status, RRESP at the bridge port)",
            (st_un, rresp_un),
            (J2A_STATUS_DECERR, RESP_DECERR),
            evidence="CHK-PERIPH-EXT-UNMAPPED",
        )
        rresp_text = "none" if rresp_un is None else resp_name(rresp_un)
        self._log(
            f"CHK-PERIPH-EXT-WINDOW: straps_lo=0x{data_lo:08x} straps_hi=0x{data_hi:08x} "
            f"unmapped_status={st_un} unmapped_rresp={rresp_text} unmapped_data=0x{data_un:08x}"
        )
        self.s2_ok = True

    def _egress_reads(self) -> int:
        return self._sample_int("smu_axi_out_read_count_o")

    def _egress_writes(self) -> int:
        return self._sample_int("smu_axi_out_write_count_o")

    async def _egress_control(self, jtag, sb) -> None:
        """A write and read outside both apertures leave on smu_axi_out, one each."""
        await program_outbound0_pass_all(jtag, scoreboard=sb)
        reads_before = self._egress_reads()
        writes_before = self._egress_writes()
        st_wr = await self._j2a_wr32(jtag, EGRESS_ADDR, EGRESS_WORD, "egress control")
        st_rd, word = await self._j2a_rd32(jtag, EGRESS_ADDR, "egress control")
        await ClockCycles(self.dut.clk_smu_i, HOLD_CYCLES)
        deltas = (self._egress_writes() - writes_before, self._egress_reads() - reads_before)
        backdoor = self.cfg.axi_out_mem.read32(EGRESS_ADDR)
        self._log(
            f"CHK-PERIPH-EXT-EGRESS-CONTROL: addr=0x{EGRESS_ADDR:08x} wr_status={st_wr} "
            f"rd_status={st_rd} word=0x{word:08x} out_writes,reads={deltas} "
            f"responder=0x{backdoor:08x}"
        )
        sb.expect_eq(
            f"CHK-PERIPH-EXT-EGRESS-CONTROL a JTAG2AXI write and read at 0x{EGRESS_ADDR:08x}, "
            "outside both apertures, answer SUCCESS, return the written word, land it in the "
            "bench responder and move the outbound write and read counts by exactly one each",
            (st_wr, st_rd, word, backdoor, deltas),
            (J2A_STATUS_SUCCESS, J2A_STATUS_SUCCESS, EGRESS_WORD, EGRESS_WORD, (1, 1)),
        )

    async def _region_size_off_samples(self, want: int) -> int:
        """Sample smc_region_size_o on HOLD_CYCLES clk_smu_i edges; count samples off ``want``."""
        off = 0
        for _ in range(HOLD_CYCLES):
            await ClockCycles(self.dut.clk_smu_i, 1)
            if self._sample_int("smc_region_size_o") != want:
                off += 1
        return off

    async def _step_aperture(self, jtag, sb) -> None:
        """S3: the fixed REGION_SIZE keeps the window inside the chiplet."""
        st_sz, size_at_reset = await self._j2a_rd32(jtag, REGION_SIZE_ADDR, "REGION_SIZE reset")
        sb.expect_eq("CHK-PERIPH-EXT-APERTURE-RD status", st_sz, J2A_STATUS_SUCCESS)
        sb.expect_eq(
            "CHK-PERIPH-EXT-APERTURE REGION_SIZE at reset",
            size_at_reset,
            REGION_SIZE_RESET,
        )
        sb.expect_eq(
            "CHK-PERIPH-EXT-APERTURE REGION_SIZE broadcast matches the CSR",
            self._sample_int("smc_region_size_o"),
            REGION_SIZE_RESET,
        )

        # The outbound path is open and counts (positive control), so a shim
        # read that left the chiplet would move the outbound read count.
        await self._egress_control(jtag, sb)

        # Inside the aperture the shim read is answered on-chiplet, so the
        # outbound boundary sees nothing. The same read is repeated after the
        # ignored REGION_SIZE write below and must behave the same way. The
        # outbound read count is the primary discriminator; in addition, an
        # egressed read would return the responder's unwritten memory, which
        # reads zero (the responder is a cocotbext SparseMemory sized in
        # smu_env_cfg.py, and unwritten bytes read back as zero), not the
        # shim's reset value.
        inside_base = self._egress_reads()
        _, inside_word = await self._j2a_rd32(jtag, EFUSE_BANK_INIT_TIME, "INIT_TIME inside")
        await ClockCycles(self.dut.clk_smu_i, 64)
        sb.expect_eq(
            "CHK-PERIPH-EXT-APERTURE-INSIDE nothing left the chiplet",
            self._egress_reads(),
            inside_base,
        )
        sb.expect_eq(
            "CHK-PERIPH-EXT-APERTURE-INSIDE shim answered",
            inside_word,
            EFUSE_BANK_INIT_TIME_RESET,
        )

        # LOCAL_BASE + REGION_SIZE_SHRUNK would end at the window. REGION_SIZE
        # is read-only, so the write is ignored and the shim stays local.
        st_wr = await self._j2a_wr32(
            jtag, REGION_SIZE_ADDR, REGION_SIZE_SHRUNK, "REGION_SIZE shrink"
        )
        sb.expect_eq("CHK-PERIPH-EXT-APERTURE-FIXED write status", st_wr, J2A_STATUS_SUCCESS)
        st_rb, size_after = await self._j2a_rd32(jtag, REGION_SIZE_ADDR, "REGION_SIZE after write")
        sb.expect_eq("CHK-PERIPH-EXT-APERTURE-FIXED read status", st_rb, J2A_STATUS_SUCCESS)
        pin_off = await self._region_size_off_samples(REGION_SIZE_RESET)

        after_base = self._egress_reads()
        st_sh, after_word = await self._j2a_rd32(jtag, EFUSE_BANK_INIT_TIME, "INIT_TIME after")
        await ClockCycles(self.dut.clk_smu_i, HOLD_CYCLES)
        after_egress = self._egress_reads() - after_base
        sb.expect_eq(
            f"CHK-PERIPH-EXT-APERTURE-FIXED a REGION_SIZE write of 0x{REGION_SIZE_SHRUNK:08x} is "
            f"ignored: the CSR and smc_region_size_o stay 0x{REGION_SIZE_RESET:08x}, and the "
            "shim read after it is answered on-chiplet with no outbound read",
            (size_after, pin_off, st_sh, after_word, after_egress),
            (REGION_SIZE_RESET, 0, J2A_STATUS_SUCCESS, EFUSE_BANK_INIT_TIME_RESET, 0),
            evidence="CHK-PERIPH-EXT-APERTURE",
        )

        self._log(
            f"CHK-PERIPH-EXT-APERTURE: reset=0x{size_at_reset:08x} inside=0x{inside_word:08x} "
            f"wrote=0x{REGION_SIZE_SHRUNK:08x} after=0x{size_after:08x} "
            f"pin_off_samples={pin_off} after_word=0x{after_word:08x} egress={after_egress}"
        )
        self.s3_ok = True

    async def run(self) -> None:
        sb = self.test.env.scoreboard
        await self.cfg.reset_done.wait()
        await ClockCycles(self.dut.clk_smu_i, 16)

        jtag = await self._bring_up_tap()
        await self._step_efuse_shim(jtag, sb)
        await self._step_macro_window(jtag, sb)
        await self._step_aperture(jtag, sb)
