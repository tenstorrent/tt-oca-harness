# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
# DV-TESTCASE-CONTRACT: SMC_COV_R4_003 ANCHOR: smc_past_extent_slverr_units_test
# DV-TESTCASE-CONTRACT-REVISION: 2 RECORD-SHA256: 6be46fedcec884c50cdbb8daa6cb4ee084f440621197d483c8c35006e003758b
# DV-TESTCASE-CONTRACT-SOURCE: hw/sys/smc/dv/ai/dv_vplan_gen/SMC_COV_R4_VPLAN_DETAIL.md @ artifact_revision 3 ENV: cocotb
"""Past-extent, last-aperture-word and unimplemented-offset responses of SMC unit windows.

Every access goes over SEP_IN. Spec sources: smc.rdl ocah_past_extent_resp placements,
misc_wrap.rdl ocah_gap_resp, memmap.adoc Address Space Organization and AXI-Lite External
Window, memory_map.adoc component rows, uart_log_engine_wrap.adoc, uart_16550_main.adoc,
log_engine.adoc, smc_cla.adoc, zeroer_ctrl.adoc, efuse_interface_ctrl.adoc and
telemetry_receiver.adoc.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import with_timeout
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import (
    _REPO,
    AVS_CG_EN,
    CLOCK_GATE_CONTROL,
    I3C_CG_EN,
    LOCAL_BASE_RESET,
    TELEMETRY_CG_EN,
    UART_CG_EN,
    ZEROER_CTRL_DEST_ADDR,
    ZEROER_CTRL_STATUS,
    _component_row,
    _field_mask,
    generated_aperture_at,
    generated_decoded_extent,
    generated_hole_rresp,
    generated_window,
    reg_reset_word,
    smc_addr,
    smc_indexed_addr,
)
from .smc_csr_seq_utils import SmcCsrSeq

AXI_RESP_OKAY = 0
AXI_RESP_SLVERR = 2
AXI_RESP_DECERR = 3
PAST_EXTENT_RDATA = 0xBADCAB1E
WRITE_PATTERN = 0xA5A55A5A
FUSE_WAIT_BOUND_SMC_CYCLES = 200_000
AXI_TIMEOUT_NS = 50_000
_RESP_NAMES = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
_RESP_CODES = {name: code for code, name in _RESP_NAMES.items()}

_STEPS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9")
_TERMS = (
    "SETUP",
    "EXISTING",
    "CLA",
    "DMA-ZEROER",
    "UART-LOGENG",
    "EFUSE",
    "I3C",
    "TELEMETRY-AVS",
    "EXTERNAL",
)
# The past-extent legs inside S2, each stamped as E.<leg>; the last one closes S2.
_EXISTING_LEGS = (
    "RESET_UNIT",
    "EFUSE",
    "TIMER",
    "BASE_CONFIG",
    "FABRIC_CTRL",
    "SPARE",
    "PERIPH",
    "CLA",
    "UARTWRAP",
)
# (checker, stamp after which it prints)
_CHECKERS = (
    ("CHK-PAST-EXTENT-RESET-UNIT", "E.RESET_UNIT"),
    ("CHK-PAST-EXTENT-EFUSE", "E.EFUSE"),
    ("CHK-PAST-EXTENT-TIMER", "E.TIMER"),
    ("CHK-PAST-EXTENT-BASE-CONFIG", "E.BASE_CONFIG"),
    ("CHK-PAST-EXTENT-FABRIC-CTRL", "E.FABRIC_CTRL"),
    ("CHK-PAST-EXTENT-SPARE", "E.SPARE"),
    ("CHK-PAST-EXTENT-PERIPH", "E.PERIPH"),
    ("CHK-PAST-EXTENT-CLA", "E.CLA"),
    ("CHK-PAST-EXTENT-UARTWRAP", "E.UARTWRAP"),
    ("CHK-PAST-EXTENT-UARTWRAP-LIVE", "E.UARTWRAP"),
    ("CHK-ERR-CLA", "S3"),
    ("CHK-ERR-DMA", "S4"),
    ("CHK-ERR-ZEROER", "S4"),
    ("CHK-ERR-UART", "S5"),
    ("CHK-ERR-LOGENG", "S5"),
    ("CHK-ERR-EFUSE", "S6"),
    ("CHK-ERR-I3C", "S7"),
    ("CHK-ERR-TELEMETRY", "S8"),
    ("CHK-ERR-AVS", "S8"),
    ("CHK-ERR-EXTERNAL", "S9"),
)
FUSE_WAITS = 3

# (unit, tag, live register read before and after each write)
_RESET_UNIT = ("smc_reset_unit", "RST", smc_addr("SMC_TOP_SMC_RESET_UNIT_SS_CONFIG_BASE_ADDR"))
_EFUSE_UNITS = (
    (
        "smc_efuse_wrap.smc_efuse_map",
        "EFMAP",
        smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SMC_CONFIG_BASE_ADDR"),
    ),
    (
        "smc_efuse_wrap.efuse_interface_ctrl",
        "EFCTL",
        smc_addr("SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_READ_CTRL_BASE_ADDR"),
    ),
)
_TIMER_UNIT = (
    "smc_system_timer_octs",
    "OCTS",
    smc_addr("SMC_TOP_SMC_SYSTEM_TIMER_OCTS_CTRL_BASE_ADDR"),
)
_BASE_CONFIG_UNIT = ("smc_base_config", "BCFG", CLOCK_GATE_CONTROL)
_FABRIC_UNITS = (
    (
        "smc_alias_remap_wrap",
        "ALIAS",
        smc_indexed_addr(
            "SMC_TOP_SMC_ALIAS_REMAP_WRAP_ALIAS_REMAP_REGION_REGION_START_BASE_ADDR", 0
        ),
    ),
    (
        "smc_mmode_remap_wrap",
        "MMODE",
        smc_indexed_addr("SMC_TOP_SMC_MMODE_REMAP_WRAP_OUTPUT_REMAP_REGION_BASE_ADDR", 0),
    ),
    (
        "smc_xvisor_remap_wrap",
        "XVISOR",
        smc_indexed_addr("SMC_TOP_SMC_XVISOR_REMAP_WRAP_OUTPUT_REMAP_REGION_BASE_ADDR", 0),
    ),
    (
        "smc_inbound_filter_ctrl_wrap",
        "INFILT",
        smc_indexed_addr("SMC_TOP_SMC_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_BASE_ADDR", 0),
    ),
    (
        "smc_outbound_filter_ctrl_wrap",
        "OUTFILT",
        smc_indexed_addr("SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_BASE_ADDR", 0),
    ),
)
_SPARE_LIVE = smc_indexed_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR", 0)
# misc_wrap.rdl gives each sub-block a window (ocah_aperture_size) that starts at its base;
# the words of a window past the sub-block's registers answer the wrapper row's
# "past sub-block registers" response. (sub-block, window size)
_MISC = "SMC_TOP_SMC_MISC_WRAP"
_MISC_SUB_BLOCKS = (
    ("SCRATCH_COLD", 0x80),
    ("SCRATCH_COLD_WARM", 0x80),
    ("CHIP_CONFIG", 0x100),
    ("NDM_RESET", 0x10),
)


def _misc_sub_block_points() -> tuple[tuple[str, int], ...]:
    """(where, address) of the first and the last word past each misc sub-block's registers."""
    points = []
    for sub, window in _MISC_SUB_BLOCKS:
        base = smc_addr(f"{_MISC}_{sub}_BASE_ADDR")
        size = smc_addr(f"{_MISC}_{sub}_SIZE")
        assert size % 4 == 0 and size < window, f"{sub}: 0x{size:x} registers fill the window"
        points.append((f"{sub}_PAST_FIRST", base + size))
        if window - size > 4:
            points.append((f"{sub}_PAST_LAST", base + window - 4))
    return tuple(points)


_MISC_SUB_BLOCK_POINTS = _misc_sub_block_points()
# The windows are contiguous from the wrapper base, so the wrapper's decoded extent ends where
# the last window does and the generated map gives everything above it to the wrapper's own
# past-extent response.
assert smc_addr(f"{_MISC}_NDM_RESET_BASE_ADDR") + _MISC_SUB_BLOCKS[-1][1] == smc_addr(
    f"{_MISC}_BASE_ADDR"
) + generated_decoded_extent("smc_misc_wrap"), (
    "the NDM-reset window does not end at the misc wrapper's decoded extent"
)
_PERIPH_UNITS = (
    (
        "gpio_intf_wrap",
        "GPIO",
        smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_DATA_CTRL_ENABLE_BASE_ADDR", 0),
    ),
    ("smc_avsbus_controller", "AVS", smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_CFG_0_BASE_ADDR")),
    (
        "smc_i2c_wrap",
        "I2C",
        smc_indexed_addr("SMC_TOP_SMC_I2C_WRAP_I2C_INTR_ENABLE_BASE_ADDR", 0),
    ),
    (
        "smc_telemetry_receiver_wrap",
        "TELEM",
        smc_indexed_addr(
            "SMC_TOP_SMC_TELEMETRY_RECEIVER_WRAP_TELEMETRY_RECEIVER_INTR_ENABLE_BASE_ADDR", 0
        ),
    ),
)
# (unit, tag, declared (rresp, bresp) of the aperture-end word, or None). None derives the UART
# pair, read data included, from the generated extents of the wrapper the word falls in
# (uart_wrap.rdl and uart_log_engine_wrap.rdl, ocah_gap_resp). The I3C word is the last word of
# DCT entry 15 of I3C_CSR[5]: its read answers the OKAY the I3C row of memory_map.adoc gives the
# whole window, and note [3] of that row drops DCT writes without naming a response code, so the
# write response is logged, not compared.
_APERTURE_ONLY_UNITS = (
    ("smc_uart_wrap", "UART", None),
    ("oca_i3c_wrap", "I3C", (AXI_RESP_OKAY, None)),
)
_CLA_UNIT = "smc_cla"

# UART/log-engine wrappers: uart_log_engine_wrap.adoc places the UART at wrapper +0x100 and
# instance N at N * 0x400; the UART 16550 decodes 64 bytes; LOG_REGION_SIZE is log-engine bank
# offset 0x04 with the bank at +0x200; LOG_CTRL[15] at bank +0x7C is the last log-engine register.
_UARTWRAP = "SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP"
UARTWRAP_COUNT = 4
UARTWRAP_STRIDE = 0x400
UARTWRAP_LOG_REGION_SIZE_OFF = 0x204
UARTWRAP_PAST_UART_OFF = 0x140
UARTWRAP_PAST_LOG_ENGINE_OFF = 0x280
UARTWRAP_LIVE_BASE = 0x0000_1000
UARTWRAP_HOLE_PAIR = (AXI_RESP_OKAY, 0x0000_0000)
UARTWRAP_GAP_PAIR = (AXI_RESP_SLVERR, 0x0000_0000)
# memory_map.adoc UART window row: a hole answers OKAY, a word past a sub-block's registers
# SLVERR with read data 0.
UARTWRAP_PAIR_BRESP = {UARTWRAP_HOLE_PAIR: AXI_RESP_OKAY, UARTWRAP_GAP_PAIR: AXI_RESP_SLVERR}
# The generated wrapper sub-blocks whose extents separate a hole from a word past a sub-block's
# registers; the sub-block windows fill each wrapper's stride.
_UARTWRAP_SUBBLOCKS = ("UART_LOG_ENGINE_CTRL", "UART", "LOG_ENGINE")
UARTWRAP_GAP = "past sub-block registers"
UARTWRAP_WRAPPER_GAP = "past sub-block registers, past the wrapper extent"

# Unimplemented-offset probes. Offsets are from LOCAL_BASE unless named as window or bank
# offsets. memmap.adoc: the UART, I3C, AVSBus and telemetry windows answer SLVERR with
# 0xBADCAB1E while their CLOCK_GATE_CONTROL enable is set.
GATED_PAIR = (AXI_RESP_SLVERR, 0xBADCAB1E)
_GATE_BITS = (
    ("UART", UART_CG_EN),
    ("I3C", I3C_CG_EN),
    ("TELEMETRY", TELEMETRY_CG_EN),
    ("AVS", AVS_CG_EN),
)
# smc_cla.adoc: dst_sink gap 0x44-0xFF4, funnel gap 0x100C-0x1FF4, dst gap 0x31A4-0x3FF4.
CLA_GAP_OFFSETS = (0x0800, 0x1800, 0x3800)
_DFD_GEN_C = _REPO / "hw" / "ip" / "dfd" / "regs" / "gen" / "c"
CLA_TRDSTRAMIMPL_OFF = _field_mask(
    _DFD_GEN_C / "smc_cla_addr.h", "SMC_CLA_DST_SINK_TRDSTRAMIMPL_BASE_ADDR"
)
CLA_TRDSTRAMIMPL_RESET = reg_reset_word(_DFD_GEN_C / "smc_cla.h", "DFD_DST_SINK", "TRDSTRAMIMPL")
DMA_CTRL0_OFF = generated_window("dma_ctrl")[0]
DMA_PAST_OFF = DMA_CTRL0_OFF + 0x180
ZEROER_FIRST_OFF = generated_window("zeroer_ctrl")[0]
ZEROER_PAST_OFF = ZEROER_FIRST_OFF + 0x80
ZEROER_DEST_ADDR_OFF = ZEROER_FIRST_OFF
ZEROER_CTRL_STATUS_OFF = ZEROER_FIRST_OFF + 0x10
ZEROER_STATUS_BIT = _field_mask(
    _REPO / "hw" / "ip" / "zeroer" / "regs" / "gen" / "c" / "zeroer_ctrl.h",
    "ZEROER_CTRL__CTRL_STATUS__STATUS_bp",
)
# Wrapper 0: UART window offsets, then (log-engine bank offset, wrapper offset).
UART_PROBE_OFFSETS = (0x1C0, 0x3F0)
UART_SCR_OFF = 0x11C
UART_SCR_VALUE = 0x5A
LOGENG_PROBE_OFFSETS = ((0x20, 0x220), (0xC0, 0x2C0))
LOG_WRITE_ADDR_OFF = 0x210
LOG_WRITE_ADDR_VALUE = 0x1357_9BDF
# memory_map.adoc, eFuse page: the control registers own the first 1 KiB of the page, the
# controller answers the second 1 KiB itself, and the shadow map owns the upper 2 KiB.
EFUSE_CTRL_FIRST_OFF = generated_window("smc_efuse_wrap.efuse_interface_ctrl")[0]
EFUSE_CTRL_WINDOW = 0x400
EFUSE_CTRL_PAST_OFF = EFUSE_CTRL_FIRST_OFF + 0x100
EFUSE_CTRL_STATUS_OFF = EFUSE_CTRL_FIRST_OFF
EFUSE_BETWEEN_OFFSETS = (EFUSE_CTRL_FIRST_OFF + EFUSE_CTRL_WINDOW, EFUSE_CTRL_FIRST_OFF + 0x7FC)
EFUSE_SHADOW_FIRST_OFF = generated_window("smc_efuse_wrap.smc_efuse_map")[0]
EFUSE_SHADOW_PAST_OFF = EFUSE_SHADOW_FIRST_OFF + 0x400
assert EFUSE_SHADOW_FIRST_OFF == EFUSE_CTRL_FIRST_OFF + 0x800, "eFuse shadow map not at +2 KiB"
# I3C window offset and the unimplemented offset inside it.
I3C_WINDOW_OFF = 0x3_A000
I3C_HOLE_OFF = 0x3F0
TELEMETRY_HOLE_OFF = 0x9040
TELEMETRY_PAST_OFF = 0x9800
TELEMETRY_CTRL_OFF = 0x9000
AVS_PAST_OFF = 0x4800
AVS_FIRST_OFF = generated_window("smc_avsbus_controller")[0]
# memory_map.adoc: a generated register block alone in its page answers SLVERR with read data 0
# past its last register; the DMA control page answers SLVERR with the error word.
for _unit in (
    "smc_reset_unit",
    "smc_system_timer_octs",
    "smc_base_config",
    "zeroer_ctrl",
    "smc_avsbus_controller",
):
    _past = _component_row(_unit)["past_response"]
    assert (_past["rresp"], _past["rdata"], _past["bresp"]) == ("SLVERR", 0, "SLVERR"), (
        f"{_unit} declares {_past['text']} past its registers"
    )
_past = _component_row("dma_ctrl")["past_response"]
assert (_past["rresp"], _past["rdata"], _past["bresp"]) == ("SLVERR", 0xBADC_AB1E, "SLVERR"), (
    f"dma_ctrl declares {_past['text']} past its registers"
)
# An unimplemented offset inside the external window, and the first word past the window the
# generated map allocates (the mandatory and supplementary blocks of smc_external.rdl).
EXTERNAL_UNCLAIMED_OFF = 0x40_6000
EXTERNAL_PAST_OFF = generated_window("smc_external")[1] + 1
assert LOCAL_BASE_RESET + EXTERNAL_PAST_OFF == smc_addr(
    "SMC_TOP_SMC_EXTERNAL_BASE_ADDR"
) + smc_addr("SMC_TOP_SMC_EXTERNAL_SIZE"), "external window end differs from the generated header"
assert EXTERNAL_PAST_OFF % 0x1000 == 0, "external window does not end on a 4 KiB page"
# Probes whose documented answer is DECERR, or adopter-defined.
_ERROR_PROBE_OFFSETS = (
    TELEMETRY_PAST_OFF,
    EXTERNAL_UNCLAIMED_OFF,
    EXTERNAL_PAST_OFF,
)


class smc_past_extent_slverr_units_test_seq(SmcCsrSeq):
    """Probe the past-extent and last-word addresses of each unit whose past-extent response the
    RDL declares, on SEP_IN."""

    def __init__(self, name: str = "smc_past_extent_slverr_units_test_seq") -> None:
        super().__init__(name)
        self._stamps: list[tuple[str, int, int]] = []
        self._leg_stamps: list[tuple[str, int, int]] = []
        self.gated: dict[str, bool] = {}
        self.clock_gate_control: int | None = None
        self._chk_marks: list[tuple[str, int]] = []
        self.fuse_state = "not waited"
        self.unconverted_reads = 0

    @property
    def total_accesses(self) -> int:
        return self.accesses + self.unconverted_reads

    def _mark_step(self, step_id: str) -> None:
        self._stamps.append((step_id, int(get_sim_time("ps")), self.total_accesses))

    def _mark_leg(self, leg: str) -> None:
        self._leg_stamps.append((f"E.{leg}", int(get_sim_time("ps")), self.total_accesses))

    def _log_chk(self, chk_id: str, text: str) -> None:
        cocotb.log.info("%s: %s", chk_id, text)
        self._chk_marks.append((chk_id, int(get_sim_time("ps"))))

    async def _read_past(
        self,
        label: str,
        addr: int,
        rresp: int = AXI_RESP_DECERR,
        rdata: int = PAST_EXTENT_RDATA,
    ) -> int:
        """Read a refused word: the response code and the read data are compared exactly."""
        item = SmcSysAxiItem(f"rd_{label}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = 4
        item.allow_error = True
        item.expect_error = True
        item.expected_resp = rresp
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code == rresp, (
            f"{label} @ 0x{addr:08x}: rresp {_RESP_NAMES.get(item.resp_code, item.resp_code)}, "
            f"want {_RESP_NAMES[rresp]} (rdata 0x{item.rdata:x})"
        )
        got = item.rdata & 0xFFFF_FFFF
        assert got == rdata, f"{label} @ 0x{addr:08x}: rdata 0x{got:08x}, want 0x{rdata:08x}"
        return got

    async def _observe_read(self, label: str, addr: int, length: int = 4) -> tuple[int, int]:
        item = SmcSysAxiItem(f"rd_{label}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = length
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None, f"{label} @ 0x{addr:08x}: no rresp recorded"
        return item.resp_code, item.rdata & ((1 << (8 * length)) - 1)

    async def _read_unconverted(self, label: str, addr: int) -> tuple[int, bool, str]:
        """One 4-byte read on SEP_IN whose R beat is taken before any data conversion.

        The AR beat goes out on the SEP_IN manager's own AR channel under a fresh ARID, and
        the R beat is taken from that ID's response context before the manager processes
        it, so RDATA stays a logic vector. Returns (RRESP, RDATA resolvable, RDATA bits).
        """
        rif = self.env.sys_axi_agent.driver._vip.backend.read_if
        timeout_ns = self.env.cfg.axi_timeout_ns
        assert timeout_ns == AXI_TIMEOUT_NS, f"driver timeout {timeout_ns} ns"
        defaults = SmcSysAxiItem(f"rd_{label}")
        arid = rif.cur_id
        rif.cur_id = (rif.cur_id + 1) % rif.id_count
        ar = rif.ar_channel._transaction_obj()
        ar.arid = arid
        ar.araddr = addr
        ar.arlen = 0
        ar.arsize = 2
        ar.arburst = defaults.burst
        ar.arlock = defaults.axi_lock
        ar.arcache = defaults.axi_cache
        ar.arprot = defaults.prot
        ar.arqos = defaults.axi_qos
        ar.arregion = defaults.axi_region
        ar.aruser = defaults.axi_user
        manager = rif.tag_context_manager
        context = manager._get_context(arid)
        rif.in_flight_operations += 1
        rif._idle.clear()
        rif.active_id[arid] += 1
        await rif.ar_channel.send(ar)
        r = await with_timeout(context.get_resp(), timeout_ns, "ns")
        rif.active_id[arid] -= 1
        manager._set_idle(context)
        rif.in_flight_operations -= 1
        if rif.in_flight_operations == 0:
            rif._idle.set()
        self.unconverted_reads += 1
        assert r.rid.is_resolvable and int(r.rid) == arid, (
            f"{label} @ 0x{addr:08x}: rid {r.rid}, want 0x{arid:x}"
        )
        assert r.rlast.is_resolvable and int(r.rlast) == 1, (
            f"{label} @ 0x{addr:08x}: rlast {r.rlast}"
        )
        assert r.rresp.is_resolvable, f"{label} @ 0x{addr:08x}: rresp {r.rresp} is X/Z"
        rresp = int(r.rresp)
        bits = str(r.rdata)
        cocotb.log.info(
            "unconverted read %s @ 0x%08x arid=0x%x rresp=%s rdata_resolvable=%s rdata_bits=%s",
            label,
            addr,
            arid,
            _RESP_NAMES.get(rresp, rresp),
            r.rdata.is_resolvable,
            bits,
        )
        return rresp, r.rdata.is_resolvable, bits

    async def _write_past(self, label: str, addr: int, data: int = WRITE_PATTERN) -> int:
        item = SmcSysAxiItem(f"wr_{label}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = 4
        item.wdata = data
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None, f"{label} @ 0x{addr:08x}: no bresp recorded"
        return item.resp_code

    @staticmethod
    def _triple(resp: dict | None, what: str) -> tuple[int, int, int]:
        """(rresp, rdata, bresp) of one response the generated map declares."""
        assert resp is not None, f"{what}: the generated map declares no response"
        return _RESP_CODES[resp["rresp"]], resp["rdata"], _RESP_CODES[resp["bresp"]]

    def _declared(self, unit: str) -> tuple[int, int, int]:
        """(rresp, rdata, bresp) the generated map declares past ``unit``'s decoded extent."""
        return self._triple(_component_row(unit)["past_response"], f"{unit} past extent")

    def _declared_hole(self, unit: str, hole: str) -> tuple[int, int, int]:
        """(rresp, rdata, bresp) of the ``hole`` response of the wrapper row ``unit``."""
        holes = dict(_component_row(unit)["hole_responses"])
        return self._triple(holes.get(hole), f"{unit} {hole!r}")

    def _past_addr(self, unit: str) -> int:
        first, _ = generated_window(unit)
        extent = generated_decoded_extent(unit)
        assert extent % 4 == 0, f"{unit}: decoded extent 0x{extent:x} not on a 4-byte boundary"
        return LOCAL_BASE_RESET + first + extent

    def _top_addr(self, unit: str) -> int:
        _, last = generated_window(unit)
        return (LOCAL_BASE_RESET + last) & ~0x7

    async def _probe_addrs(
        self,
        unit: str,
        tag: str,
        live_addr: int | None,
        points: list[tuple[str, int]],
        hole: str | None = None,
    ) -> tuple[str, list[str]]:
        """Read and write each (where, address) point of ``unit``.

        The read must answer the response code and the read data, and the write the bresp,
        that the generated map declares past the unit's decoded extent, or for the wrapper
        row's ``hole`` response when one is named. ``live_addr`` is read before the points
        and after each write.
        """
        want_rresp, want_rdata, want_bresp = (
            self._declared(unit) if hole is None else self._declared_hole(unit, hole)
        )
        declared = _RESP_NAMES[want_bresp]
        rname = _RESP_NAMES[want_rresp]
        if want_rresp == AXI_RESP_DECERR:
            self.env.axi_monitor.expected_decerr_addrs.update(addr for _, addr in points)
        before = None
        if live_addr is not None:
            before = await self.csr_read(f"{tag}_LIVE_PRE", live_addr)
        parts = []
        for where, addr in points:
            rdata = await self._read_past(f"{tag}_{where}", addr, want_rresp, want_rdata)
            bresp = await self._write_past(f"{tag}_{where}", addr)
            if live_addr is not None:
                after = await self.csr_read(f"{tag}_LIVE_POST_{where}", live_addr)
                assert after == before, (
                    f"{unit} live 0x{live_addr:08x}: 0x{after:x} after write to "
                    f"0x{addr:08x}, was 0x{before:x}"
                )
            observed = _RESP_NAMES.get(bresp, bresp)
            cocotb.log.info(
                "island=%s addr=0x%08x bresp_declared=%s bresp_observed=%s",
                unit,
                addr,
                declared,
                observed,
            )
            assert observed == declared, (
                f"{unit} {where} @ 0x{addr:08x}: bresp {observed}, the generated map declares "
                f"{declared}"
            )
            parts.append(
                f"{where}@0x{addr:08x} rresp={rname} rdata=0x{rdata:08X} "
                f"bresp={observed} (declared {rname}, 0x{want_rdata:08X} / {declared})"
            )
        first, last = generated_window(unit)
        live_txt = f"; live 0x{live_addr:08X}=0x{before:X} unchanged" if live_addr else ""
        head = (
            f"{unit} aperture 0x{LOCAL_BASE_RESET + first:08X}..0x{LOCAL_BASE_RESET + last:08X} "
            f"extent 0x{generated_decoded_extent(unit):X}{live_txt}; rresp, rdata and bresp "
            f"compared with the generated declaration" + ("" if hole is None else f" ({hole})")
        )
        return head, parts

    async def _probe_unit(self, unit: str, tag: str, live_addr: int) -> str:
        points = [("PAST", self._past_addr(unit)), ("TOP", self._top_addr(unit))]
        head, parts = await self._probe_addrs(unit, tag, live_addr, points)
        return f"{head}; {'; '.join(parts)}"

    async def body(self) -> None:
        await self.wait_fuse_sense_done(FUSE_WAIT_BOUND_SMC_CYCLES)
        dut = cocotb.top
        states = []
        for name in ("tb_fuse_sense_done", "tb_fuse_reset_n", "tb_rst_warm_smc_clk_n"):
            sig = getattr(dut, name)
            assert sig.value.is_resolvable, f"{name} is X/Z after the wait"
            states.append(f"{name}={int(sig.value)}")
        self.fuse_state = ",".join(states)
        cgc = await self.csr_read("CLOCK_GATE_CONTROL_SETUP", CLOCK_GATE_CONTROL)
        self.clock_gate_control = cgc & 0xFFFF_FFFF
        self.gated = {win: bool(cgc & bit) for win, bit in _GATE_BITS}
        self.env.axi_monitor.expected_decerr_addrs.update(
            LOCAL_BASE_RESET + off for off in _ERROR_PROBE_OFFSETS
        )
        cocotb.log.info(
            "SETUP: CLOCK_GATE_CONTROL=0x%08x gated=%s; %d error probes registered",
            self.clock_gate_control,
            self.gated,
            len(_ERROR_PROBE_OFFSETS),
        )
        self._mark_step("S1")

        await self._existing_legs()
        self._mark_step("S2")

        self._log_chk("CHK-ERR-CLA", await self._err_cla())
        self._mark_step("S3")
        dma, zeroer = await self._err_dma_zeroer()
        self._mark_step("S4")
        self._log_chk("CHK-ERR-DMA", dma)
        self._log_chk("CHK-ERR-ZEROER", zeroer)
        uart, logeng = await self._err_uart_logeng()
        self._mark_step("S5")
        self._log_chk("CHK-ERR-UART", uart)
        self._log_chk("CHK-ERR-LOGENG", logeng)
        efuse = await self._err_efuse()
        self._mark_step("S6")
        self._log_chk("CHK-ERR-EFUSE", efuse)
        i3c = await self._err_i3c()
        self._mark_step("S7")
        self._log_chk("CHK-ERR-I3C", i3c)
        telemetry, avs = await self._err_telemetry_avs()
        self._mark_step("S8")
        self._log_chk("CHK-ERR-TELEMETRY", telemetry)
        self._log_chk("CHK-ERR-AVS", avs)
        external = await self._err_external()
        self._mark_step("S9")
        self._log_chk("CHK-ERR-EXTERNAL", external)

    async def _existing_legs(self) -> None:
        text = await self._probe_unit(*_RESET_UNIT)
        self._mark_leg("RESET_UNIT")
        self._log_chk("CHK-PAST-EXTENT-RESET-UNIT", text)

        texts = []
        for unit, tag, live in _EFUSE_UNITS:
            first, last = generated_window(unit)
            points = [("PAST", self._past_addr(unit))]
            if unit.endswith("efuse_interface_ctrl"):
                points.append(("WINDOW_TOP", LOCAL_BASE_RESET + first + EFUSE_CTRL_WINDOW - 4))
            else:
                points.append(("TOP", (LOCAL_BASE_RESET + last) & ~0x3))
            head, parts = await self._probe_addrs(unit, tag, live, points)
            texts.append(f"{head}; {'; '.join(parts)}")
        points = [
            (f"BETWEEN_{i}", LOCAL_BASE_RESET + off) for i, off in enumerate(EFUSE_BETWEEN_OFFSETS)
        ]
        head, parts = await self._probe_addrs(
            "smc_efuse_wrap", "EFBTW", _EFUSE_UNITS[1][2], points, hole="between sub-blocks"
        )
        texts.append(f"{head}; {'; '.join(parts)}")
        text = " || ".join(texts)
        self._mark_leg("EFUSE")
        self._log_chk("CHK-PAST-EXTENT-EFUSE", text)

        text = await self._probe_unit(*_TIMER_UNIT)
        self._mark_leg("TIMER")
        self._log_chk("CHK-PAST-EXTENT-TIMER", text)

        unit, tag, live = _BASE_CONFIG_UNIT
        past = self._past_addr(unit)
        points = [
            ("PAST", past),
            ("NEXT8", (past + 7) & ~0x7),
            ("TOP", self._top_addr(unit)),
        ]
        head, parts = await self._probe_addrs(unit, tag, live, points)
        self._mark_leg("BASE_CONFIG")
        self._log_chk("CHK-PAST-EXTENT-BASE-CONFIG", f"{head}; {'; '.join(parts)}")

        text = " || ".join([await self._probe_unit(*u) for u in _FABRIC_UNITS])
        self._mark_leg("FABRIC_CTRL")
        self._log_chk("CHK-PAST-EXTENT-FABRIC-CTRL", text)

        head, parts = await self._probe_addrs(
            "smc_misc_wrap",
            "SPARE",
            _SPARE_LIVE,
            list(_MISC_SUB_BLOCK_POINTS),
            hole="past sub-block registers",
        )
        text = f"{head}; {'; '.join(parts)}"
        points = [
            ("PAST", self._past_addr("smc_misc_wrap")),
            ("TOP", self._top_addr("smc_misc_wrap")),
        ]
        head, parts = await self._probe_addrs("smc_misc_wrap", "SPARE", _SPARE_LIVE, points)
        self._mark_leg("SPARE")
        self._log_chk("CHK-PAST-EXTENT-SPARE", f"{text} || {head}; {'; '.join(parts)}")

        texts = [await self._probe_unit(*u) for u in _PERIPH_UNITS]
        texts.extend([await self._observe_aperture_end(*u) for u in _APERTURE_ONLY_UNITS])
        self._mark_leg("PERIPH")
        self._log_chk("CHK-PAST-EXTENT-PERIPH", " || ".join(texts))

        await self._probe_cla()
        self._mark_leg("CLA")

        hole_gap, live = await self._probe_uart_wrappers()
        self._mark_leg("UARTWRAP")
        self._log_chk("CHK-PAST-EXTENT-UARTWRAP", hole_gap)
        self._log_chk("CHK-PAST-EXTENT-UARTWRAP-LIVE", live)

    async def _observe_aperture_end(
        self, unit: str, tag: str, declared: tuple[int, int | None] | None
    ) -> str:
        """Read and write the aperture-end word of a unit that declares no past-extent response.

        ``None`` derives the read pair and the write code of the UART word from the generated
        extents of the wrapper it falls in, and the read goes through the driver with the
        pair and the write code compared exactly. Otherwise ``declared`` names the read code
        the component map gives the whole I3C window and the write code, ``None`` when the
        map gives none and the write response is logged; that read is never converted and
        is declared to the monitor as observed-only, so its beat is exempt from the X rules,
        and the monitor's exempt tallies corroborate that the declaration covered exactly
        that one AR and one beat. The monitor's R-beat count corroborates that each read
        answered exactly once.
        """
        first, last = generated_window(unit)
        top = self._top_addr(unit)
        monitor = self.env.axi_monitor
        beats_before = monitor.r_beats
        if declared is None:
            n = (top - smc_indexed_addr(f"{_UARTWRAP}_BASE_ADDR", 0)) // UARTWRAP_STRIDE
            region, want_pair, bresp_declared = self._uartwrap_declared(
                n, top - smc_indexed_addr(f"{_UARTWRAP}_BASE_ADDR", n)
            )
            source = f"wrapper {n} {region}"
            rresp_declared = want_pair[0]
            rresp, rdata = await self._observe_read(f"{tag}_TOP", top)
            assert (rresp, rdata) == want_pair, (
                f"{tag}_TOP @ 0x{top:08x}: rresp {_RESP_NAMES.get(rresp, rresp)} rdata "
                f"0x{rdata:08x}, the generated wrapper extents place the word in a {region}, "
                f"which answers ({_RESP_NAMES[want_pair[0]]}, 0x{want_pair[1]:08x})"
            )
            read_txt = f"rdata=0x{rdata:08X} (declared for the {source}, exact compare)"
        else:
            rresp_declared, bresp_declared = declared
            source = "window"
            monitor.expected_decerr_addrs.add(top)
            exempt_before = (monitor.ar_exempt, monitor.r_beats_exempt)
            with monitor.declared_unknown_rdata():
                rresp, resolvable, bits = await self._read_unconverted(f"{tag}_TOP", top)
            exempt = (
                monitor.ar_exempt - exempt_before[0],
                monitor.r_beats_exempt - exempt_before[1],
            )
            assert exempt == (1, 1), (
                f"{tag}_TOP @ 0x{top:08x}: the declaration exempted {exempt[0]} ARs and "
                f"{exempt[1]} R beats, want exactly the one read"
            )
            read_txt = (
                f"(data not converted, read declared observed-only to the monitor; "
                f"rdata_resolvable={resolvable} rdata_bits={bits}; "
                f"exempt ARs/beats={exempt[0]}/{exempt[1]}; read data LINKED-ISSUE: the read "
                f"data of an aperture-end word with no reset value and the response code of a "
                f"dropped DCT write)"
            )
        bresp = await self._write_past(f"{tag}_TOP", top)
        beats = monitor.r_beats - beats_before
        assert beats == 1, f"{tag}_TOP @ 0x{top:08x}: monitor saw {beats} R beats, want 1"
        rname = _RESP_NAMES.get(rresp, rresp)
        bname = _RESP_NAMES.get(bresp, bresp)
        cocotb.log.info(
            "island=%s addr=0x%08x bresp_declared=%s bresp_observed=%s",
            unit,
            top,
            "undeclared" if bresp_declared is None else _RESP_NAMES[bresp_declared],
            bname,
        )
        assert rresp == rresp_declared, (
            f"{tag}_TOP @ 0x{top:08x}: rresp {rname}, the component map declares "
            f"{_RESP_NAMES[rresp_declared]} for the {source}"
        )
        if bresp_declared is None:
            bresp_txt = (
                f"bresp={bname} (logged: the component map drops DCT writes without naming "
                f"a response code, LINKED-ISSUE: the response code of a dropped DCT write)"
            )
        else:
            assert bresp == bresp_declared, (
                f"{tag}_TOP @ 0x{top:08x}: bresp {bname}, the component map declares "
                f"{_RESP_NAMES[bresp_declared]} for the {source}"
            )
            bresp_txt = f"bresp={bname} (declared for the {source})"
        return (
            f"{tag}_TOP {unit} aperture 0x{LOCAL_BASE_RESET + first:08X}.."
            f"0x{LOCAL_BASE_RESET + last:08X} @0x{top:08x} rresp={rname} (declared for the "
            f"{source}) {read_txt} {bresp_txt}; monitor R beats={beats}"
        )

    def _uart_wrapper_points(self, n: int) -> tuple[int, int, list[tuple[str, int, int]]]:
        """(wrapper base, LOG_REGION_SIZE address, [(where, offset, address)]) of wrapper ``n``."""
        base = smc_indexed_addr(f"{_UARTWRAP}_BASE_ADDR", n)
        assert base == LOCAL_BASE_RESET + 0x6000 + n * UARTWRAP_STRIDE, (
            f"wrapper {n}: generated base 0x{base:08x}"
        )
        lrs = smc_indexed_addr(f"{_UARTWRAP}_LOG_ENGINE_LOG_REGION_SIZE_BASE_ADDR", n)
        assert lrs == base + UARTWRAP_LOG_REGION_SIZE_OFF, (
            f"wrapper {n}: generated LOG_REGION_SIZE 0x{lrs:08x}"
        )
        ctrl = smc_indexed_addr(f"{_UARTWRAP}_UART_LOG_ENGINE_CTRL_BASE_ADDR", n)
        gap = ctrl + smc_addr(f"{_UARTWRAP}_UART_LOG_ENGINE_CTRL_SIZE") - base
        assert gap % 4 == 0 and gap < smc_indexed_addr(f"{_UARTWRAP}_UART_BASE_ADDR", n) - base, (
            f"wrapper {n}: generated map leaves no gap before the UART (first free +0x{gap:x})"
        )
        offsets = (
            ("PAST_UART", UARTWRAP_PAST_UART_OFF),
            ("PAST_LOG_ENGINE", UARTWRAP_PAST_LOG_ENGINE_OFF),
            ("GAP", gap),
        )
        return base, lrs, [(where, off, base + off) for where, off in offsets]

    def _uartwrap_declared(self, n: int, off: int) -> tuple[str, tuple[int, int], int]:
        """(region, (rresp, rdata), bresp) declared for the word at wrapper ``n`` + ``off``.

        An offset inside one of the wrapper's generated sub-block extents is a hole of that
        sub-block; an offset inside the wrapper's extent but outside every sub-block lies
        between sub-blocks and an offset past the wrapper's extent, within its stride, both
        lie in a sub-block window past that sub-block's registers. The UART window row of
        memory_map.adoc gives the hole pair and the past-sub-block-registers pair.
        """
        count = smc_addr(f"{_UARTWRAP}_NUM")
        stride = smc_addr(f"{_UARTWRAP}_STRIDE")
        extent = smc_addr(f"{_UARTWRAP}_SIZE")
        assert 0 <= n < count, f"wrapper {n}: the generated map has {count} wrappers"
        assert 0 <= off < stride, f"wrapper {n} +0x{off:x}: outside its 0x{stride:x} stride"
        base = smc_indexed_addr(f"{_UARTWRAP}_BASE_ADDR", n)
        for sub in _UARTWRAP_SUBBLOCKS:
            first = smc_indexed_addr(f"{_UARTWRAP}_{sub}_BASE_ADDR", n) - base
            if first <= off < first + smc_addr(f"{_UARTWRAP}_{sub}_SIZE"):
                return "hole", UARTWRAP_HOLE_PAIR, UARTWRAP_PAIR_BRESP[UARTWRAP_HOLE_PAIR]
        region = UARTWRAP_GAP if off < extent else UARTWRAP_WRAPPER_GAP
        return region, UARTWRAP_GAP_PAIR, UARTWRAP_PAIR_BRESP[UARTWRAP_GAP_PAIR]

    async def _probe_uart_wrappers(self) -> tuple[str, str]:
        count = smc_addr(f"{_UARTWRAP}_NUM")
        assert count == UARTWRAP_COUNT, f"generated map has {count} UART wrappers, want 4"
        wrappers = [self._uart_wrapper_points(n) for n in range(UARTWRAP_COUNT)]

        written = []
        live_codes = []
        for n, (_, lrs, _) in enumerate(wrappers):
            value = UARTWRAP_LIVE_BASE + n
            bresp = await self._wr_exact(None, f"UARTWRAP{n}_LRS", lrs, AXI_RESP_OKAY, value)
            got = await self._rd_exact(None, f"UARTWRAP{n}_LRS_RB", lrs, (AXI_RESP_OKAY, value))
            written.append(got)
            live_codes.append(f"{_RESP_NAMES[bresp]}/{_RESP_NAMES[AXI_RESP_OKAY]}")

        parts = []
        regions: list[str] = []
        for n, (_, _, points) in enumerate(wrappers):
            for where, off, addr in points:
                region, want_pair, want_bresp = self._uartwrap_declared(n, off)
                regions.append(region)
                rresp, rdata = await self._observe_read(f"UARTWRAP{n}_{where}", addr)
                assert (rresp, rdata) == want_pair, (
                    f"wrapper {n} +0x{off:x} @ 0x{addr:08x}: rresp "
                    f"{_RESP_NAMES.get(rresp, rresp)} rdata 0x{rdata:08x}, the generated "
                    f"wrapper extents place the word in a {region}, which answers "
                    f"({_RESP_NAMES[want_pair[0]]}, 0x{want_pair[1]:08x})"
                )
                bresp = await self._write_past(f"UARTWRAP{n}_{where}", addr)
                assert bresp == want_bresp, (
                    f"wrapper {n} +0x{off:x} @ 0x{addr:08x}: bresp "
                    f"{_RESP_NAMES.get(bresp, bresp)}, a {region} answers "
                    f"{_RESP_NAMES[want_bresp]}"
                )
                parts.append(
                    f"wrapper {n} offset 0x{off:03X} {where}@0x{addr:08x} "
                    f"rresp={_RESP_NAMES[rresp]} rdata=0x{rdata:08X} "
                    f"bresp={_RESP_NAMES[bresp]} (declared {region})"
                )

        after = []
        for n, (_, lrs, _) in enumerate(wrappers):
            got = await self._rd_exact(
                None, f"UARTWRAP{n}_LRS_POST", lrs, (AXI_RESP_OKAY, written[n])
            )
            after.append(got)

        hole_gap = (
            f"{len(parts)} reads each answering the pair the generated wrapper extents declare "
            f"for its offset, hole=(OKAY, 0x00000000), past a sub-block's registers="
            f"(SLVERR, 0x00000000), and {len(parts)} writes each answering the "
            f"documented bresp of that pair, hole=OKAY past=SLVERR, exact compares; "
            f"regions: hole={regions.count('hole')} {UARTWRAP_GAP}={regions.count(UARTWRAP_GAP)} "
            f"{UARTWRAP_WRAPPER_GAP}={regions.count(UARTWRAP_WRAPPER_GAP)}; " + "; ".join(parts)
        )
        live = (
            "wrapper0..3 LOG_REGION_SIZE written="
            + ",".join(f"0x{v:X}" for v in written)
            + " readback="
            + ",".join(f"0x{v:X}" for v in written)
            + " after="
            + ",".join(f"0x{v:X}" for v in after)
            + " write/readback codes per wrapper="
            + ",".join(live_codes)
            + " (each compared with OKAY, the post re-read too)"
        )
        return hole_gap, live

    async def _probe_cla(self) -> None:
        first, last = generated_window(_CLA_UNIT)
        top = self._top_addr(_CLA_UNIT)
        past = LOCAL_BASE_RESET + last + 1
        self.env.axi_monitor.expected_decerr_addrs.add(past)
        rresp_top, rdata_top = await self._observe_read("CLA_TOP", top)
        assert rresp_top == AXI_RESP_OKAY, (
            f"CLA_TOP @ 0x{top:08x}: rresp {_RESP_NAMES.get(rresp_top, rresp_top)}, the last "
            f"word of the window answers OKAY"
        )
        rdata_past = await self._read_past("CLA_PAST", past)
        # The word past the window is a gap of the SMC map, so its write answers DECERR like
        # its read (smc.rdl, ocah_gap_resp).
        bresp = await self._write_past("CLA_PAST", past)
        bname = _RESP_NAMES.get(bresp, bresp)
        assert bresp == AXI_RESP_DECERR, (
            f"CLA_PAST @ 0x{past:08x}: bresp {bname}, the gap past the window answers DECERR"
        )
        self._log_chk(
            "CHK-PAST-EXTENT-CLA",
            f"{_CLA_UNIT} window 0x{LOCAL_BASE_RESET + first:08X}.."
            f"0x{LOCAL_BASE_RESET + last:08X}; "
            f"last word @0x{top:08x} rresp={_RESP_NAMES[rresp_top]} "
            f"rdata=0x{rdata_top & 0xFFFFFFFF:08X}; "
            f"past @0x{past:08x} rresp=DECERR rdata=0x{rdata_past:08X} bresp={bname} "
            f"(declared DECERR)",
        )

    @staticmethod
    def _pair(pair: tuple[int, int]) -> str:
        return f"({_RESP_NAMES.get(pair[0], pair[0])},0x{pair[1]:08X})"

    def _in_window(self, unit: str, off: int) -> int:
        """LOCAL_BASE + ``off``, which must lie inside ``unit``'s generated aperture."""
        first, last = generated_window(unit)
        assert first <= off <= last, (
            f"{unit}: offset 0x{off:x} outside its aperture 0x{first:x}..0x{last:x}"
        )
        return LOCAL_BASE_RESET + off

    def _past_extent(self, unit: str, off: int) -> int:
        """LOCAL_BASE + ``off``, which must lie in ``unit``'s aperture past its decoded extent."""
        addr = self._in_window(unit, off)
        first, _ = generated_window(unit)
        extent = generated_decoded_extent(unit)
        assert off >= first + extent, f"{unit}: offset 0x{off:x} inside the 0x{extent:x} extent"
        return addr

    async def _past_probe(self, win: str | None, unit: str, label: str, off: int) -> str:
        """Read and write the word at LOCAL_BASE + ``off`` past ``unit``'s decoded extent.

        The read pair and the bresp are the ones the generated map declares past the unit's
        extent, compared exactly; a gated window answers the gated pair instead.
        """
        addr = self._past_extent(unit, off)
        rresp, rdata, bresp = self._declared(unit)
        if rresp == AXI_RESP_DECERR:
            self.env.axi_monitor.expected_decerr_addrs.add(addr)
        got = await self._rd_exact(win, label, addr, (rresp, rdata))
        await self._wr_exact(win, label, addr, bresp)
        return f"past rd {_RESP_NAMES[rresp]} 0x{got:08X} wr {_RESP_NAMES[bresp]}"

    def _want(self, win: str | None, pair: tuple[int, int]) -> tuple[int, int]:
        return GATED_PAIR if win is not None and self.gated[win] else pair

    async def _rd_exact(
        self, win: str | None, label: str, addr: int, want: tuple[int, int], length: int = 4
    ) -> int:
        got = await self._observe_read(label, addr, length)
        want = self._want(win, want)
        assert got == want, (
            f"{label} @ 0x{addr:08x}: read {self._pair(got)}, want {self._pair(want)}"
        )
        return got[1]

    async def _rd_code(self, win: str | None, label: str, addr: int, length: int = 4) -> int:
        """Read whose response code is OKAY (gate clear) and whose data is only recorded."""
        got = await self._observe_read(label, addr, length)
        if win is not None and self.gated[win]:
            assert got == GATED_PAIR, f"{label} @ 0x{addr:08x}: read {self._pair(got)} while gated"
        else:
            assert got[0] == AXI_RESP_OKAY, f"{label} @ 0x{addr:08x}: read {self._pair(got)}"
        return got[1]

    async def _wr_exact(
        self, win: str | None, label: str, addr: int, want: int, data: int = WRITE_PATTERN
    ) -> int:
        got = await self._write_past(label, addr, data)
        if win is not None and self.gated[win]:
            want = AXI_RESP_SLVERR
        assert got == want, (
            f"{label} @ 0x{addr:08x}: bresp {_RESP_NAMES.get(got, got)}, "
            f"want {_RESP_NAMES.get(want, want)}"
        )
        return got

    async def _err_cla(self) -> str:
        first, _ = generated_window(_CLA_UNIT)
        rd = wr = rerd = 0
        for off in CLA_GAP_OFFSETS:
            addr = self._in_window(_CLA_UNIT, first + off)
            await self._rd_exact(None, f"CLA_GAP_{off:X}", addr, (AXI_RESP_OKAY, 0))
            rd += 1
            await self._wr_exact(None, f"CLA_GAP_{off:X}", addr, AXI_RESP_OKAY)
            wr += 1
            await self._rd_exact(None, f"CLA_GAP_{off:X}_RERD", addr, (AXI_RESP_OKAY, 0))
            rerd += 1
        impl = await self._rd_exact(
            None,
            "CLA_TRDSTRAMIMPL",
            self._in_window(_CLA_UNIT, first + CLA_TRDSTRAMIMPL_OFF),
            (AXI_RESP_OKAY, CLA_TRDSTRAMIMPL_RESET),
        )
        n = len(CLA_GAP_OFFSETS)
        return (
            f"gaps 0x800/0x1800/0x3800 rd OKAY 0x0 {rd}/{n}, wr OKAY {wr}/{n}, "
            f"re-rd 0x0 {rerd}/{n}; Trdstramimpl=0x{impl:08X} OKAY"
        )

    async def _err_dma_zeroer(self) -> tuple[str, str]:
        past = await self._past_probe(None, "dma_ctrl", "DMA_PAST", DMA_PAST_OFF)
        ctrl0 = await self._rd_code(None, "DMA_CTRL0", self._in_window("dma_ctrl", DMA_CTRL0_OFF))
        dma = f"{past}; +0x0 rd OKAY data=0x{ctrl0:08X}"

        status_addr = self._in_window("zeroer_ctrl", ZEROER_CTRL_STATUS_OFF)
        dest_addr = self._in_window("zeroer_ctrl", ZEROER_DEST_ADDR_OFF)
        assert status_addr == ZEROER_CTRL_STATUS, f"CTRL_STATUS 0x{ZEROER_CTRL_STATUS:x}"
        assert dest_addr == ZEROER_CTRL_DEST_ADDR, f"DEST_ADDR 0x{ZEROER_CTRL_DEST_ADDR:x}"
        pre = await self._rd_code(None, "ZEROER_CTRL_STATUS_PRE", status_addr, length=8)
        status_pre = (pre >> ZEROER_STATUS_BIT) & 1
        assert status_pre == 0, f"zeroer STATUS={status_pre} before the probe (0x{pre:016x})"
        past = await self._past_probe(None, "zeroer_ctrl", "ZEROER_PAST", ZEROER_PAST_OFF)
        post = await self._rd_code(None, "ZEROER_CTRL_STATUS_POST", status_addr, length=8)
        status_post = (post >> ZEROER_STATUS_BIT) & 1
        assert status_post == 0, f"zeroer STATUS={status_post} after the probe (0x{post:016x})"
        dest = await self._rd_exact(
            None, "ZEROER_DEST_ADDR", dest_addr, (AXI_RESP_OKAY, 0), length=8
        )
        zeroer = f"{past}; STATUS {status_pre}->{status_post}; DEST_ADDR=0x{dest:X} OKAY"
        return dma, zeroer

    async def _pair_probe(self, win: str, label: str, addr: int) -> tuple[str, str]:
        """Read and write one UART-window offset; returns (read pair, write code)."""
        got = await self._observe_read(label, addr)
        if self.gated[win]:
            allowed_rd = {GATED_PAIR: "gated"}
            allowed_wr = {AXI_RESP_SLVERR}
        else:
            region, want_pair, want_bresp = self._uartwrap_declared(
                0, addr - smc_indexed_addr(f"{_UARTWRAP}_BASE_ADDR", 0)
            )
            allowed_rd = {want_pair: region}
            allowed_wr = {want_bresp}
        assert got in allowed_rd, (
            f"{label} @ 0x{addr:08x}: read {self._pair(got)} is none of "
            f"{', '.join(self._pair(p) for p in allowed_rd)}"
        )
        bresp = await self._write_past(label, addr)
        assert bresp in allowed_wr, (
            f"{label} @ 0x{addr:08x}: bresp {_RESP_NAMES.get(bresp, bresp)}, want one of "
            f"{', '.join(_RESP_NAMES[c] for c in sorted(allowed_wr))}"
        )
        return self._pair(got), _RESP_NAMES.get(bresp, str(bresp))

    async def _err_uart_logeng(self) -> tuple[str, str]:
        base = smc_indexed_addr(f"{_UARTWRAP}_BASE_ADDR", 0)
        assert base == self._in_window("smc_uart_wrap", 0x6000), f"wrapper 0 at 0x{base:08x}"
        parts = []
        for off in UART_PROBE_OFFSETS:
            pair, code = await self._pair_probe("UART", f"UART_{off:X}", base + off)
            parts.append(f"+0x{off:X} rd {pair} wr {code}")
        scr = smc_indexed_addr(f"{_UARTWRAP}_UART_SCR_BASE_ADDR", 0)
        assert scr == base + UART_SCR_OFF, f"SCR at 0x{scr:08x}"
        await self._wr_exact("UART", "UART_SCR", scr, AXI_RESP_OKAY, UART_SCR_VALUE)
        got = await self._rd_exact("UART", "UART_SCR_RB", scr, (AXI_RESP_OKAY, UART_SCR_VALUE))
        uart = (
            f"{', '.join(parts)} (each pair and write code compared with the one the "
            f"generated wrapper extents declare); SCR=0x{got:X} OKAY"
        )

        parts = []
        for bank_off, off in LOGENG_PROBE_OFFSETS:
            pair, code = await self._pair_probe("UART", f"LOGENG_{bank_off:X}", base + off)
            parts.append(f"0x{bank_off:X} rd {pair} wr {code}")
        lwa = smc_indexed_addr(f"{_UARTWRAP}_LOG_ENGINE_LOG_WRITE_ADDR_BASE_ADDR", 0)
        assert lwa == base + LOG_WRITE_ADDR_OFF, f"LOG_WRITE_ADDR at 0x{lwa:08x}"
        await self._wr_exact("UART", "LOG_WRITE_ADDR", lwa, AXI_RESP_OKAY, LOG_WRITE_ADDR_VALUE)
        got = await self._rd_exact(
            "UART", "LOG_WRITE_ADDR_RB", lwa, (AXI_RESP_OKAY, LOG_WRITE_ADDR_VALUE)
        )
        await self._wr_exact("UART", "LOG_WRITE_ADDR_RESTORE", lwa, AXI_RESP_OKAY, 0)
        restored = await self._rd_exact(
            "UART", "LOG_WRITE_ADDR_RESTORE_RB", lwa, (AXI_RESP_OKAY, 0)
        )
        logeng = (
            f"bank {', '.join(parts)} (each pair and write code compared with the one the "
            f"generated wrapper extents declare); LOG_WRITE_ADDR=0x{got:08X} OKAY "
            f"(restored 0x{restored:X})"
        )
        return uart, logeng

    async def _err_efuse(self) -> str:
        ctrl = await self._past_probe(
            None, "smc_efuse_wrap.efuse_interface_ctrl", "EFUSE_CTRL_PAST", EFUSE_CTRL_PAST_OFF
        )
        status_addr = self._in_window("smc_efuse_wrap.efuse_interface_ctrl", EFUSE_CTRL_STATUS_OFF)
        assert status_addr == smc_addr(
            "SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_INTERFACE_CTRL_STATUS_BASE_ADDR"
        ), f"EFUSE_INTERFACE_CTRL_STATUS at 0x{status_addr:08x}"
        status = await self._rd_code(None, "EFUSE_INTERFACE_CTRL_STATUS", status_addr)
        shadow = await self._past_probe(
            None, "smc_efuse_wrap.smc_efuse_map", "EFUSE_SHADOW_PAST", EFUSE_SHADOW_PAST_OFF
        )
        first = await self._rd_code(
            None,
            "EFUSE_SHADOW_FIRST",
            self._in_window("smc_efuse_wrap.smc_efuse_map", EFUSE_SHADOW_FIRST_OFF),
        )
        cocotb.log.info(
            "EFUSE: EFUSE_INTERFACE_CTRL_STATUS=0x%08x shadow +0x0=0x%08x (data recorded; "
            "open: which DMA, AVSBus and eFuse-shadow offsets are registers or holes)",
            status,
            first,
        )
        return f"ctrl {ctrl}, STATUS OKAY; shadow {shadow}, +0x0 OKAY"

    async def _err_i3c(self) -> str:
        first, _ = generated_window("oca_i3c_wrap")
        assert first == I3C_WINDOW_OFF, f"I3C window at +0x{first:x}"
        hole = self._in_window("oca_i3c_wrap", first + I3C_HOLE_OFF)
        rd = await self._rd_exact("I3C", "I3C_HOLE", hole, (AXI_RESP_OKAY, 0))
        await self._wr_exact("I3C", "I3C_HOLE", hole, AXI_RESP_OKAY)
        rerd = await self._rd_exact("I3C", "I3C_HOLE_RERD", hole, (AXI_RESP_OKAY, 0))
        if self.gated["I3C"]:
            return (
                f"gated: +0x3F0 rd/wr/re-rd SLVERR 0x{rd:08X}/0x{rerd:08X} "
                "(open: whether the peripheral clock-gate enables are clear after reset)"
            )
        return (
            f"+0x3F0 rd OKAY 0x{rd:X}, wr OKAY, re-rd OKAY 0x{rerd:X} "
            "(DAT/DCT not accessed; open: whether I3C DAT and DCT entries have a reset value)"
        )

    async def _err_telemetry_avs(self) -> tuple[str, str]:
        unit = "smc_telemetry_receiver_wrap"
        hole = self._in_window(unit, TELEMETRY_HOLE_OFF)
        assert generated_window(unit)[0] == TELEMETRY_CTRL_OFF, "receiver 0 not at window base"
        assert generated_hole_rresp(unit) == {"SLVERR"}, (
            f"{unit}: generated hole response {generated_hole_rresp(unit)}"
        )
        await self._rd_exact("TELEMETRY", "TELEM_HOLE", hole, (AXI_RESP_SLVERR, 0))
        await self._wr_exact("TELEMETRY", "TELEM_HOLE", hole, AXI_RESP_SLVERR)
        past = self._past_extent(unit, TELEMETRY_PAST_OFF)
        await self._rd_exact("TELEMETRY", "TELEM_PAST", past, (AXI_RESP_DECERR, PAST_EXTENT_RDATA))
        await self._wr_exact("TELEMETRY", "TELEM_PAST", past, AXI_RESP_DECERR)
        ctrl = self._in_window(unit, TELEMETRY_CTRL_OFF)
        assert ctrl == smc_indexed_addr(
            "SMC_TOP_SMC_TELEMETRY_RECEIVER_WRAP_TELEMETRY_RECEIVER_CTRL_BASE_ADDR", 0
        ), f"telemetry CTRL at 0x{ctrl:08x}"
        ctrl_val = await self._rd_code("TELEMETRY", "TELEM_CTRL", ctrl)
        telemetry = "hole rd SLVERR 0x0 wr SLVERR; past rd DECERR 0xBADCAB1E wr DECERR; CTRL OKAY"
        if self.gated["TELEMETRY"]:
            telemetry = (
                "gated: every access SLVERR 0xBADCAB1E "
                "(open: whether the peripheral clock-gate enables are clear after reset)"
            )

        unit = "smc_avsbus_controller"
        past_txt = await self._past_probe("AVS", unit, "AVS_PAST", AVS_PAST_OFF)
        first = await self._rd_code("AVS", "AVS_FIRST", self._in_window(unit, AVS_FIRST_OFF))
        avs = f"{past_txt}; +0x0 rd OKAY data=0x{first:08X}"
        if self.gated["AVS"]:
            avs = (
                "gated: every access SLVERR 0xBADCAB1E "
                "(open: whether the peripheral clock-gate enables are clear after reset); "
                f"+0x0 data=0x{first:08X}"
            )
        cocotb.log.info("TELEMETRY: CTRL=0x%08x (data recorded)", ctrl_val)
        return telemetry, avs

    async def _err_external(self) -> str:
        unit = "smc_external"
        past = LOCAL_BASE_RESET + EXTERNAL_PAST_OFF
        assert generated_aperture_at(EXTERNAL_PAST_OFF) is None, (
            f"bench-side: the generated memory map gives 0x{past:08x} to "
            f"{generated_aperture_at(EXTERNAL_PAST_OFF)}"
        )
        rd = await self._read_past("EXTERNAL_PAST", past)
        await self._wr_exact(None, "EXTERNAL_PAST", past, AXI_RESP_DECERR)
        addr = self._in_window(unit, EXTERNAL_UNCLAIMED_OFF)
        rresp, rdata = await self._observe_read("EXTERNAL_UNCLAIMED", addr)
        bresp = await self._write_past("EXTERNAL_UNCLAIMED", addr)
        return (
            f"past-window +0x{EXTERNAL_PAST_OFF:x} rd DECERR 0x{rd:08X} wr DECERR; +0x6000 rd "
            f"{_RESP_NAMES.get(rresp, rresp)} 0x{rdata:08X} wr {_RESP_NAMES.get(bresp, bresp)} "
            f"(LINKED-ISSUE: the reference integration's answer to an unclaimed external offset)"
        )

    def log_timeout_paths(self) -> None:
        mon = self.env.axi_monitor
        r_codes = ",".join(
            f"{_RESP_NAMES.get(code, 'X')}={n}" for code, n in mon.resp_tally.items() if n
        )
        cocotb.log.info(
            "CHK-TIMEOUT-PATHS: %d bounded waits, bound/last-state per wait, 0 expired; "
            "wait_fuse_sense_done sub-waits tb_fuse_sense_done, tb_fuse_reset_n, "
            "tb_rst_warm_smc_clk_n bound %d clk_smc_i rises each, last state %s; %d driver "
            "AXI accesses bound %d ns each by the driver timeout (allow_timeout False, expiry "
            "raises in the driver), %d unconverted reads bound %d ns each by with_timeout "
            "(expiry raises), last state every access answered: monitor R beats %d (%s), "
            "B responses %d; no other wait",
            FUSE_WAITS + self.total_accesses,
            FUSE_WAIT_BOUND_SMC_CYCLES,
            self.fuse_state,
            self.accesses,
            AXI_TIMEOUT_NS,
            self.unconverted_reads,
            AXI_TIMEOUT_NS,
            mon.r_beats,
            r_codes,
            mon.b_resps,
        )

    def nonvac_fence(self, floor: int) -> None:
        ids = tuple(s for s, _, _ in self._stamps)
        assert ids == _STEPS, f"step ids {ids}, want {_STEPS}"
        times = [t for _, t, _ in self._stamps]
        assert all(b > a for a, b in zip(times, times[1:])), f"step stamps not increasing: {times}"
        leg_ids = tuple(s for s, _, _ in self._leg_stamps)
        want_legs = tuple(f"E.{leg}" for leg in _EXISTING_LEGS)
        assert leg_ids == want_legs, f"existing leg stamps {leg_ids}, want {want_legs}"
        legs = [self._stamps[0], *self._leg_stamps]
        leg_times = [t for _, t, _ in legs]
        assert all(b > a for a, b in zip(leg_times, leg_times[1:])), (
            f"existing leg stamps not increasing after S1: {leg_times}"
        )
        assert self._leg_stamps[-1][1:] == self._stamps[1][1:], "S2 does not close the legs"
        leg_counts = [b - a for (_, _, a), (_, _, b) in zip(legs, legs[1:])]
        assert all(c > 0 for c in leg_counts), (
            f"zero-count existing leg: {dict(zip(_EXISTING_LEGS, leg_counts))}"
        )
        chk_ids = tuple(c for c, _ in self._chk_marks)
        want = tuple(c for c, _ in _CHECKERS)
        assert chk_ids == want, f"checker lines {chk_ids}, want {want}"
        stamp_of = {s: t for s, t, _ in [*self._stamps, *self._leg_stamps]}
        for (chk_id, when), (_, step) in zip(self._chk_marks, _CHECKERS):
            assert when >= stamp_of[step], f"{chk_id} printed before its stamp {step}"
        counts = [FUSE_WAITS + self._stamps[0][2]]
        counts.extend(b - a for (_, _, a), (_, _, b) in zip(self._stamps, self._stamps[1:]))
        assert all(c > 0 for c in counts), f"zero-count fence term: {dict(zip(_TERMS, counts))}"
        assert self.total_accesses >= floor, f"{self.total_accesses} accesses, floor {floor}"
        terms = ",".join(
            f"{term}[{step} t={t}ps n={c}]"
            for term, (step, t, _), c in zip(_TERMS, self._stamps, counts)
        )
        leg_terms = ",".join(
            f"{leg}[t={t}ps n={c}]"
            for leg, (_, t, _), c in zip(_EXISTING_LEGS, self._leg_stamps, leg_counts)
        )
        cocotb.log.info(
            "CHK-NONVAC: %s; terms %s; EXISTING legs %s; accesses %d >= %d (%d driver + %d "
            "unconverted); checker lines %s",
            " < ".join(_TERMS),
            terms,
            leg_terms,
            self.total_accesses,
            floor,
            self.accesses,
            self.unconverted_reads,
            ",".join(chk_ids),
        )
