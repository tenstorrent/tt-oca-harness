# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Component address-map region decode over the SEP_IN AXI port.

Every region the generated SMC map declares is read at a register on its
base side and at the last register of its extent, and the value is compared
against the generated reset (``hw/sys/smc/regs/gen/py/smc_reg.py``) or, for
zero-reset blocks, proven by a co-resident write/readback pattern. Three
addresses that no block declares and that the local crossbar leaves without a
rule are read and must be answered DECERR by the fabric error slave
(``fabric.adoc``, Traffic Subordinates). The DMA and zeroer control blocks each
own a 4 KiB page, so the first word past the registers of either is answered
SLVERR by the block's own page (generated memory map, ``past_response``). The
adopter external window is
proven at its consumer: ``tb_axil_external_active`` must pulse while the
access is in flight.

Regions the SEP_IN port cannot reach in this bench are named in the log and
left open, not claimed: the PLIC and CLINT/BEU windows lie outside the local and
global apertures at the fixed 16 MiB ``REGION_SIZE`` and answer DECERR (see
``smc_cluster_beu_test`` and ``smc_region_size_plic_clint_beu_decode_test``), the
Debug Module hart interface is reached by the CPU cluster's harts only (an
inbound read of its first word must answer DECERR with the read data the
generated memory map gives for it), and the remap
regions are outbound-path apertures with no inbound decode pinned by the
specification.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from smc_rom_init import staged_words

from .smc_addr_map import (
    _REPO,
    DFX_STATUS_IDLE,
    LOCAL_BASE_RESET,
    SPM_MEMORY_BASE,
    SPM_MEMORY_SIZE,
    _component_row,
    generated_aperture_at,
    generated_decoded_extent,
    generated_past_extent_resp,
    generated_unit_at,
    generated_window,
    smc_addr,
    smc_indexed_addr,
)
from .smc_decode_probe_utils import AXI_RESP_SLVERR, SmcDecodeProbeSeq
from .smc_efuse_vip_utils import EFUSE_BANK_INIT_TIME_RESET, EFUSE_SHIM_CTRL_WINDOW
from .smc_i3c_to_fabric_test_seq import HCI_VERSION_OFFSET, I3C_HCI_VERSION_RESET

_SMC_REG_PY = Path(__file__).resolve().parents[3] / "regs" / "gen" / "py"
if str(_SMC_REG_PY) not in sys.path:
    sys.path.insert(0, str(_SMC_REG_PY))

from smc_reg import (  # noqa: E402
    AVSBUS_CONTROLLER_AVS_CFG_0_REG_DEFAULT,
    CHIP_CONFIG_VERSION_LO_REG_DEFAULT,
    DFX_CTRL_STATUS_DEBUG_BUS_MUX_REG_DEFAULT,
    EFUSE_INTERFACE_CTRL_EFUSE_READ_REQ_TIMEOUT_REG_DEFAULT,
    FILTER_CTRL_END_ADDR_REG_DEFAULT,
    GPIO_INTF_ACCESS_FILTER_REG_DEFAULT,
    I2C_STATUS_REG_DEFAULT,
    PWM_CTRL_CTRL_REG_DEFAULT,
    PWM_DUTY_CYCLE_REG_DEFAULT,
    RESET_UNIT_ISOLATE_REQ_FLR_RESET_COUNTER_VALUE_REG_DEFAULT,
    RESET_UNIT_ISOLATE_REQ_VIS_REG_DEFAULT,
    RESET_UNIT_SS_WARM_RESET_N_REG_DEFAULT,
    SMC_BASE_CONFIG_GLOBAL_BASE_REG_DEFAULT,
    SYSTEM_TIMER_OCTS_CTRL_REG_DEFAULT,
    TELEMETRY_RECEIVER_STATUS_REG_DEFAULT,
    UART_16550_MAIN_LSR_REG_DEFAULT,
    WDT_CMP_REG_DEFAULT,
)

# --- WDT region: four 1 KiB instances, CMP is the last register of each ---------
WDT0_CMP = smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_CMP_BASE_ADDR")
WDT3_CMP = smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE3_WDT_CMP_BASE_ADDR")
_WDT_STRIDE = smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE1_WDT_BASE_ADDR") - smc_addr(
    "SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_BASE_ADDR"
)
# The page after the watchdog instances is the Debug Module hart interface. The
# generated memory map (`regs/gen/adoc/memory_map.adoc`) says "Only the harts of
# the CPU cluster reach this region; SMC bus initiators outside the cluster do
# not", and gives the response and the read data such an access gets at every
# address of the aperture.
DEBUG_MODULE_BASE = smc_addr("SMC_TOP_DEBUG_MODULE_BASE_ADDR")
assert DEBUG_MODULE_BASE == (
    smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE3_WDT_BASE_ADDR") + _WDT_STRIDE
), "the Debug Module hart interface no longer starts where the watchdog instances end"
((_, _DEBUG_MODULE_HOLE),) = _component_row("debug_module")["hole_responses"]
assert _DEBUG_MODULE_HOLE["rresp"] == "DECERR", _DEBUG_MODULE_HOLE
DEBUG_MODULE_RDATA = _DEBUG_MODULE_HOLE["rdata"]

# --- system control: reset unit + misc wrap ----------------------------------------
RESET_UNIT_SS_WARM = smc_addr("SMC_TOP_SMC_RESET_UNIT_SS_WARM_RESET_N_BASE_ADDR")
RESET_UNIT_VIS = smc_addr("SMC_TOP_SMC_RESET_UNIT_ISOLATE_REQ_VIS_BASE_ADDR")
RESET_UNIT_LAST = smc_addr("SMC_TOP_SMC_RESET_UNIT_ISOLATE_REQ_FLR_RESET_COUNTER_VALUE_BASE_ADDR")
MISC_VERSION_LO = smc_addr("SMC_TOP_SMC_MISC_WRAP_CHIP_CONFIG_VERSION_LO_BASE_ADDR")
MISC_LAST = smc_addr("SMC_TOP_SMC_MISC_WRAP_NDM_RESET_NDMRESET_CLUSTER_COUNT_BASE_ADDR")
MISC_WRAP_BASE = smc_addr("SMC_TOP_SMC_MISC_WRAP_BASE_ADDR")
MISC_WRAP_SIZE = smc_addr("SMC_TOP_SMC_MISC_WRAP_SIZE")

# --- GPIO: 67 interface instances ----------------------------------------------------
GPIO_NUM = smc_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_NUM")
GPIO0_ACCESS_FILTER = smc_indexed_addr(
    "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_ACCESS_FILTER_BASE_ADDR", 0
)
GPIO_LAST_ACCESS_FILTER = smc_indexed_addr(
    "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_ACCESS_FILTER_BASE_ADDR", GPIO_NUM - 1
)

# --- Words past a generated block's extent -------------------------------------------------
# Past the GPIO_INTF instances (TOTAL_SIZE) and past misc_wrap (SIZE) the
# wrapper's page refuses the access. The DMA and zeroer control blocks each own
# a 4 KiB page: the first word past the registers of either lies inside that
# page and is answered by the block's own page, not by the fabric.
GPIO_PAST_LAST = smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_BASE_ADDR", 0) + smc_addr(
    "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_TOTAL_SIZE"
)
MISC_PAST_LAST = MISC_WRAP_BASE + MISC_WRAP_SIZE + 4
DMA_DESC_FIRST = smc_addr("SMC_TOP_DMA_CTRL_DST_ADDRESS_LO_BASE_ADDR")
DMA_PAST_LAST = smc_addr("SMC_TOP_DMA_CTRL_BASE_ADDR") + smc_addr("SMC_TOP_DMA_CTRL_SIZE")
# Every 32-bit register from DST_ADDRESS_LO up to the end of the decoded extent, so the
# count follows the generated map: the last one is SCALE_STRIDE_HI, the register next to
# the past-registers word.
DMA_DESC_WORDS = (DMA_PAST_LAST - DMA_DESC_FIRST) // 4
assert DMA_DESC_FIRST + 4 * (DMA_DESC_WORDS - 1) == smc_addr(
    "SMC_TOP_DMA_CTRL_SCALE_STRIDE_HI_BASE_ADDR"
), "the DMA descriptor registers do not end at SCALE_STRIDE_HI"
ZEROER_BASE = smc_addr("SMC_TOP_ZEROER_CTRL_BASE_ADDR")
ZEROER_PAST_LAST = ZEROER_BASE + smc_addr("SMC_TOP_ZEROER_CTRL_SIZE")
# The three 64-bit zeroer registers, which fill the block's decoded extent.
ZEROER_REGS = tuple(
    (name, smc_addr(f"SMC_TOP_ZEROER_CTRL_{name}_BASE_ADDR"))
    for name in ("DEST_ADDR", "SIZE", "CTRL_STATUS")
)
assert [addr for _, addr in ZEROER_REGS] == list(range(ZEROER_BASE, ZEROER_PAST_LAST, 8)), (
    "DEST_ADDR, SIZE and CTRL_STATUS do not fill the zeroer decoded extent"
)
assert generated_decoded_extent("dma_ctrl") == smc_addr("SMC_TOP_DMA_CTRL_SIZE")
assert generated_decoded_extent("zeroer_ctrl") == smc_addr("SMC_TOP_ZEROER_CTRL_SIZE")
assert generated_unit_at(DMA_PAST_LAST - LOCAL_BASE_RESET) is None
assert generated_unit_at(ZEROER_PAST_LAST - LOCAL_BASE_RESET) is None
# Each past-registers word is still inside its own block's page.
assert generated_window("dma_ctrl")[0] < DMA_PAST_LAST - LOCAL_BASE_RESET
assert DMA_PAST_LAST - LOCAL_BASE_RESET <= generated_window("dma_ctrl")[1]
assert generated_window("zeroer_ctrl")[0] < ZEROER_PAST_LAST - LOCAL_BASE_RESET
assert ZEROER_PAST_LAST - LOCAL_BASE_RESET <= generated_window("zeroer_ctrl")[1]
# memory_map.adoc, Decode Response Codes: a block alone in its 4 KiB page
# answers SLVERR past its last register, to a read and to a write. The
# generated map states the same response and the read data that comes with it.
assert generated_past_extent_resp("dma_ctrl") == ("SLVERR", "SLVERR")
assert generated_past_extent_resp("zeroer_ctrl") == ("SLVERR", "SLVERR")
DMA_PAST_RDATA = _component_row("dma_ctrl")["past_response"]["rdata"]
ZEROER_PAST_RDATA = _component_row("zeroer_ctrl")["past_response"]["rdata"]

# --- I3C: six CSR windows -----------------------------------------------------------------
I3C_NUM = smc_addr("SMC_TOP_OCA_I3C_WRAP_I3C_CSR_NUM")
I3C0_HCI_VERSION = (
    smc_indexed_addr("SMC_TOP_OCA_I3C_WRAP_I3C_CSR_BASE_ADDR", 0) + HCI_VERSION_OFFSET
)
I3C_LAST_HCI_VERSION = (
    smc_indexed_addr("SMC_TOP_OCA_I3C_WRAP_I3C_CSR_BASE_ADDR", I3C_NUM - 1) + HCI_VERSION_OFFSET
)

# --- peripheral controllers: AVSBus, I2C, UART ------------------------------------------
AVS_CFG_0 = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_CFG_0_BASE_ADDR")
I2C0_STATUS = smc_indexed_addr("SMC_TOP_SMC_I2C_WRAP_I2C_STATUS_BASE_ADDR", 0)
UART_NUM = smc_addr("SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_NUM")
UART0_LSR = smc_indexed_addr("SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_LSR_BASE_ADDR", 0)
UART_LAST_LSR = smc_indexed_addr(
    "SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_LSR_BASE_ADDR", UART_NUM - 1
)

# --- security / timing / DFT ------------------------------------------------------------------
EFUSE_READ_REQ_TIMEOUT = smc_addr(
    "SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_READ_REQ_TIMEOUT_BASE_ADDR"
)
TELEMETRY0_STATUS = smc_indexed_addr(
    "SMC_TOP_SMC_TELEMETRY_RECEIVER_WRAP_TELEMETRY_RECEIVER_STATUS_BASE_ADDR", 0
)
OCTS_CTRL = smc_addr("SMC_TOP_SMC_SYSTEM_TIMER_OCTS_CTRL_BASE_ADDR")
DFX_STATUS_SMU = smc_addr("SMC_TOP_DFX_CTRL_STATUS_SMU_BASE_ADDR")
DFX_DEBUG_BUS_MUX = smc_addr("SMC_TOP_DFX_CTRL_DEBUG_BUS_MUX_BASE_ADDR")
PWM_NUM = smc_addr("SMC_TOP_SMC_PWM_PWM_BLINK_PARAM_NUM")
PWM_DUTY_CYCLE_0 = smc_indexed_addr("SMC_TOP_SMC_PWM_PWM_DUTY_CYCLE_BASE_ADDR", 0)
PWM_BLINK_PARAM_0 = smc_indexed_addr("SMC_TOP_SMC_PWM_PWM_BLINK_PARAM_BASE_ADDR", 0)
# BLINK_PARAM is the last array in the PWM block and resets to 0.
PWM_BLINK_PARAM_LAST = smc_indexed_addr("SMC_TOP_SMC_PWM_PWM_BLINK_PARAM_BASE_ADDR", PWM_NUM - 1)
# CTRL.PAD_EN has one bit per channel; every other CTRL bit reads 0.
PWM_CTRL = smc_addr("SMC_TOP_SMC_PWM_PWM_CTRL_CTRL_BASE_ADDR")
PWM_PAD_EN_ALL = (1 << PWM_NUM) - 1
# The 4 KiB page after the eFuse wrapper's, below the telemetry receivers. The
# generated map reserves it for no unit, so no crossbar rule reaches it.
SECDFT_REGION_BEYOND = LOCAL_BASE_RESET + generated_window("smc_efuse_wrap")[1] + 1
assert generated_aperture_at(SECDFT_REGION_BEYOND - LOCAL_BASE_RESET) is None
assert SECDFT_REGION_BEYOND < smc_indexed_addr(
    "SMC_TOP_SMC_TELEMETRY_RECEIVER_WRAP_TELEMETRY_RECEIVER_STATUS_BASE_ADDR", 0
)

# --- fabric control ----------------------------------------------------------------------------
GLOBAL_BASE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_GLOBAL_BASE_BASE_ADDR")
OUTBOUND_NUM = smc_addr("SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_NUM")
OUTBOUND_LAST_END = smc_indexed_addr(
    "SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_END_ADDR_BASE_ADDR", OUTBOUND_NUM - 1
)
# The 4 KiB page below the fabric control registers. The generated map reserves
# it for no unit (the last block below it is the miscellaneous wrapper), so no
# crossbar rule reaches it.
FABRIC_CTRL_BEYOND = smc_addr("SMC_TOP_SMC_BASE_CONFIG_BASE_ADDR") - 0x1000
assert generated_aperture_at(FABRIC_CTRL_BEYOND - LOCAL_BASE_RESET) is None
assert FABRIC_CTRL_BEYOND > LOCAL_BASE_RESET + generated_window("smc_misc_wrap")[1]

# --- mailbox: 32 outbound + 32 inbound -------------------------------------------------------
MBX_OUT0_IRQEN = smc_addr("SMC_TOP_SMC_MAILBOX_OUTBOUND_MAILBOX_0_IRQEN_BASE_ADDR")
MBX_IN31_IRQEN = smc_addr("SMC_TOP_SMC_MAILBOX_INBOUND_MAILBOX_31_IRQEN_BASE_ADDR")
# IRQEN is 3 bits of real storage (wtirq, rtirq, eirq); the values below are the
# two distinct non-zero patterns that fit and differ from the reset 0.
_MBX_PATTERNS = (0x5, 0x3)

# --- data processing: DMA + zeroer ---------------------------------------------------------------
DMA_DST_ADDRESS_LO = smc_addr("SMC_TOP_DMA_CTRL_DST_ADDRESS_LO_BASE_ADDR")
ZEROER_DEST_ADDR = smc_addr("SMC_TOP_ZEROER_CTRL_DEST_ADDR_BASE_ADDR")

# --- memory: ROM + scratchpad --------------------------------------------------------------------
SPM_ROM_BASE = smc_addr("SMC_TOP_SPM_ROM_MEMORY_BASE_ADDR")
SPM_LAST_WORD = SPM_MEMORY_BASE + SPM_MEMORY_SIZE - 8

# --- CLA: trace sink + funnel scratch words -------------------------------------------------------
CLA_DST_SINK_SCRATCHLO = smc_addr("SMC_TOP_SMC_CLA_DST_SINK_SCRATCHLO_BASE_ADDR")
CLA_FUNNEL_SCRATCHLO = smc_addr("SMC_TOP_SMC_CLA_FUNNEL_SCRATCHLO_BASE_ADDR")

# --- adopter external window ------------------------------------------------------------------------
EXTERNAL_MANDATORY_BASE = smc_addr("SMC_TOP_SMC_EXTERNAL_MANDATORY_BASE_ADDR")
EXTERNAL_SUPPLEMENTARY_BASE = smc_addr("SMC_TOP_SMC_EXTERNAL_SUPPLEMENTARY_BASE_ADDR")
assert EXTERNAL_MANDATORY_BASE == smc_addr("SMC_TOP_SMC_EXTERNAL_BASE_ADDR")
assert EFUSE_SHIM_CTRL_WINDOW == EXTERNAL_MANDATORY_BASE
_STRAPS_H = _REPO / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "straps.h"


def _straps_block_size() -> int:
    for line in _STRAPS_H.read_text(encoding="utf-8").splitlines():
        if "static_assert(sizeof(straps_t)" in line:
            return int(line.split("==")[1].split(",")[0].strip(), 0)
    raise AssertionError(f"{_STRAPS_H} declares no straps_t size")


STRAPS_LO = smc_addr("SMC_TOP_SMC_EXTERNAL_MANDATORY_STRAPS_STRAPS_LO_BASE_ADDR")
STRAPS_HI = STRAPS_LO + 4
STRAPS_BEYOND = STRAPS_LO + _straps_block_size()

_PATTERN_A = 0xA5A5_5A5A
_PATTERN_B = 0x5A5A_A5A5
_PATTERN_C = 0x3C3C_C3C3
_PATTERN_D = 0xC3C3_3C3C
_SPM_PATTERN_LO = 0xA5A5_5A5A_0000_0001
_SPM_PATTERN_HI = 0x5A5A_A5A5_FFFF_FFF8

# Exact-value compares this body issues (reads carrying ``expected=``). A
# literal, so a table edit that silently dropped an expectation fails here
# rather than shrinking the floor with it. The body issues exactly this many:
# 24 generated-reset reads, 22 co-resident readbacks (11 entries, the pattern
# and the restored value of each), 1 all-ones PWM readback, 2 neighbour reads
# after the past-extent probes, 3 zeroer reads before and 3 after the write past
# the zeroer registers, 18 DMA reads after the write past the DMA registers and
# 2 reads after the external-window accesses.
EXPECTED_VALUE_CHECKS = 75
EXPECTED_DECERR_CHECKS = 4
# The first word past the DMA registers and past the zeroer registers, each
# read and written.
EXPECTED_SLVERR_CHECKS = 4


def _rom_word0() -> int:
    """First 64-bit word of the ROM image staged as the CPU ROM's init file."""
    return staged_words()[0]


class smc_address_map_region_decode_test_seq(SmcDecodeProbeSeq):
    """Base / top / beyond decode of every generated-map region reachable over SEP_IN."""

    def __init__(self, name: str = "smc_address_map_region_decode_test_seq") -> None:
        super().__init__(name)
        self.value_checks_measured = 0
        self.external_hits: dict[str, int] = {}
        self.misc_last_word: int | None = None

    async def _region_wdt(self) -> None:
        await self.read_reset("WDT_REGION_BASE_CORE0_CMP", WDT0_CMP, WDT_CMP_REG_DEFAULT)
        await self.read_reset("WDT_REGION_TOP_CORE3_CMP", WDT3_CMP, WDT_CMP_REG_DEFAULT)
        got = await self.read_decerr("DEBUG_MODULE_BASE", DEBUG_MODULE_BASE) & 0xFFFF_FFFF
        assert got == DEBUG_MODULE_RDATA, (
            f"DEBUG_MODULE_BASE @ 0x{DEBUG_MODULE_BASE:08x}: DECERR with read data 0x{got:x}, "
            f"the generated memory map gives 0x{DEBUG_MODULE_RDATA:x}"
        )
        self.close_cell(
            "wdt-region",
            f"CORE0 CMP @0x{WDT0_CMP:08x} and CORE3 CMP @0x{WDT3_CMP:08x} both read the "
            f"generated reset 0x{WDT_CMP_REG_DEFAULT:x}; the first word past them, "
            f"0x{DEBUG_MODULE_BASE:08x}, answered DECERR with read data 0x{got:08x}",
        )

    async def _region_system_control(self) -> None:
        await self.read_reset(
            "SYSCTRL_RESET_UNIT_SS_WARM", RESET_UNIT_SS_WARM, RESET_UNIT_SS_WARM_RESET_N_REG_DEFAULT
        )
        await self.read_reset(
            "SYSCTRL_RESET_UNIT_VIS", RESET_UNIT_VIS, RESET_UNIT_ISOLATE_REQ_VIS_REG_DEFAULT
        )
        await self.read_reset(
            "SYSCTRL_RESET_UNIT_LAST",
            RESET_UNIT_LAST,
            RESET_UNIT_ISOLATE_REQ_FLR_RESET_COUNTER_VALUE_REG_DEFAULT,
        )
        await self.read_reset(
            "SYSCTRL_MISC_VERSION_LO", MISC_VERSION_LO, CHIP_CONFIG_VERSION_LO_REG_DEFAULT
        )
        # NDMRESET_CLUSTER_COUNT is `sw = r; hw = w` (ndm_reset.rdl): the value
        # is driven by the integration, not a reset the map pins, so the last
        # misc-wrap word is a decode-only read (OKAY enforced by the scoreboard)
        # and its value is reported.
        self.misc_last_word = await self.csr_read("SYSCTRL_MISC_LAST", MISC_LAST)
        assert MISC_LAST + 4 == MISC_WRAP_BASE + MISC_WRAP_SIZE, (
            "NDMRESET_CLUSTER_COUNT is no longer the last misc_wrap register; re-pick the top probe"
        )
        self.close_cell(
            "system-control-region",
            f"reset unit SS_WARM_RESET_N=0x{RESET_UNIT_SS_WARM_RESET_N_REG_DEFAULT:x}, "
            f"ISOLATE_REQ_VIS=0x{RESET_UNIT_ISOLATE_REQ_VIS_REG_DEFAULT:x} and misc wrap "
            f"VERSION_LO=0x{CHIP_CONFIG_VERSION_LO_REG_DEFAULT:x} read their generated resets; "
            f"last registers of both blocks (0x{RESET_UNIT_LAST:08x}, 0x{MISC_LAST:08x}) decode",
        )
        self.close_cell(
            "misc-wrap-base-decodes",
            f"CHIP_CONFIG VERSION_LO @0x{MISC_VERSION_LO:08x} == 0x{CHIP_CONFIG_VERSION_LO_REG_DEFAULT:x}",
        )
        self.close_cell(
            "misc-wrap-top-decodes",
            f"NDMRESET_CLUSTER_COUNT @0x{MISC_LAST:08x} (last word of the 0x{MISC_WRAP_SIZE:x}-byte "
            f"misc wrap) answered OKAY with the hardware-driven value 0x{self.misc_last_word:x}",
        )

    async def _region_gpio(self) -> None:
        await self.read_reset(
            "GPIO_REGION_BASE_INTF0_FILTER",
            GPIO0_ACCESS_FILTER,
            GPIO_INTF_ACCESS_FILTER_REG_DEFAULT,
        )
        await self.read_reset(
            "GPIO_REGION_TOP_INTF64_FILTER",
            GPIO_LAST_ACCESS_FILTER,
            GPIO_INTF_ACCESS_FILTER_REG_DEFAULT,
        )
        self.close_cell(
            "gpio-region",
            f"GPIO_INTF[0] and GPIO_INTF[{GPIO_NUM - 1}] ACCESS_FILTER both read "
            f"0x{GPIO_INTF_ACCESS_FILTER_REG_DEFAULT:x} (bits above 16 set: a 32-bit data path)",
        )

    async def _region_i3c(self) -> None:
        await self.read_reset(
            "I3C_REGION_BASE_I3C0_HCI_VERSION", I3C0_HCI_VERSION, I3C_HCI_VERSION_RESET
        )
        await self.read_reset(
            f"I3C_REGION_TOP_I3C{I3C_NUM - 1}_HCI_VERSION",
            I3C_LAST_HCI_VERSION,
            I3C_HCI_VERSION_RESET,
        )
        self.close_cell(
            "i3c-region",
            f"I3C CSR windows 0 and {I3C_NUM - 1} read HCI_VERSION 0x{I3C_HCI_VERSION_RESET:x} "
            f"(vendor RDL reset)",
        )

    async def _region_peripheral(self) -> None:
        await self.read_reset(
            "PERIPH_REGION_AVS_CFG_0", AVS_CFG_0, AVSBUS_CONTROLLER_AVS_CFG_0_REG_DEFAULT
        )
        await self.read_reset("PERIPH_REGION_I2C0_STATUS", I2C0_STATUS, I2C_STATUS_REG_DEFAULT)
        await self.read_reset("PERIPH_REGION_UART0_LSR", UART0_LSR, UART_16550_MAIN_LSR_REG_DEFAULT)
        await self.read_reset(
            f"PERIPH_REGION_TOP_UART{UART_NUM - 1}_LSR",
            UART_LAST_LSR,
            UART_16550_MAIN_LSR_REG_DEFAULT,
        )
        self.close_cell(
            "peripheral-region",
            f"AVS_CFG_0=0x{AVSBUS_CONTROLLER_AVS_CFG_0_REG_DEFAULT:x}, I2C0 STATUS=0x{I2C_STATUS_REG_DEFAULT:x}, "
            f"UART0 and UART{UART_NUM - 1} LSR=0x{UART_16550_MAIN_LSR_REG_DEFAULT:x}",
        )

    async def _region_security_timing_dft(self) -> None:
        await self.read_reset(
            "SECDFT_EFUSE_READ_REQ_TIMEOUT",
            EFUSE_READ_REQ_TIMEOUT,
            EFUSE_INTERFACE_CTRL_EFUSE_READ_REQ_TIMEOUT_REG_DEFAULT,
        )
        await self.read_reset(
            "SECDFT_TELEMETRY0_STATUS", TELEMETRY0_STATUS, TELEMETRY_RECEIVER_STATUS_REG_DEFAULT
        )
        await self.read_reset("SECDFT_OCTS_CTRL", OCTS_CTRL, SYSTEM_TIMER_OCTS_CTRL_REG_DEFAULT)
        # STATUS_SMU carries the four DFT-done inputs this bench ties high
        # (smc_addr_map.DFX_STATUS_IDLE documents the tie-off); the compare is
        # on the register capturing them, not on a bus default.
        await self.read_reset("SECDFT_DFX_STATUS_SMU", DFX_STATUS_SMU, DFX_STATUS_IDLE)
        await self.read_reset(
            "SECDFT_DFX_LAST_DEBUG_BUS_MUX",
            DFX_DEBUG_BUS_MUX,
            DFX_CTRL_STATUS_DEBUG_BUS_MUX_REG_DEFAULT,
            length=8,
        )
        await self.read_reset(
            "SECDFT_PWM_DUTY_CYCLE_0", PWM_DUTY_CYCLE_0, PWM_DUTY_CYCLE_REG_DEFAULT
        )
        await self.rw_coresident(
            [
                ("SECDFT_PWM_BLINK_PARAM_0", PWM_BLINK_PARAM_0, _PATTERN_A, 0),
                (f"SECDFT_PWM_BLINK_PARAM_{PWM_NUM - 1}", PWM_BLINK_PARAM_LAST, _PATTERN_B, 0),
                ("SECDFT_PWM_CTRL", PWM_CTRL, PWM_PAD_EN_ALL, PWM_CTRL_CTRL_REG_DEFAULT),
            ]
        )
        await self.csr_write("SECDFT_PWM_CTRL_ONES", PWM_CTRL, 0xFFFF_FFFF)
        await self.csr_read("SECDFT_PWM_CTRL_ONES_RB", PWM_CTRL, expected=PWM_PAD_EN_ALL)
        await self.csr_write("SECDFT_PWM_CTRL_CLEAR", PWM_CTRL, PWM_CTRL_CTRL_REG_DEFAULT)
        await self.read_decerr("SECDFT_REGION_BEYOND", SECDFT_REGION_BEYOND)
        self.close_cell(
            "security-timing-dft-region",
            f"eFuse READ_REQ_TIMEOUT=0x{EFUSE_INTERFACE_CTRL_EFUSE_READ_REQ_TIMEOUT_REG_DEFAULT:x}, "
            f"telemetry STATUS=0x{TELEMETRY_RECEIVER_STATUS_REG_DEFAULT:x}, OCTS "
            f"CTRL=0x{SYSTEM_TIMER_OCTS_CTRL_REG_DEFAULT:x}, DFX STATUS_SMU=0x{DFX_STATUS_IDLE:x}, "
            f"PWM DUTY_CYCLE_0=0x{PWM_DUTY_CYCLE_REG_DEFAULT:x}, PWM BLINK_PARAM_0, "
            f"BLINK_PARAM_{PWM_NUM - 1} and CTRL held distinct co-resident patterns; "
            f"CTRL read 0x{PWM_PAD_EN_ALL:x} after an all-ones write; "
            f"0x{SECDFT_REGION_BEYOND:08x} answered DECERR",
        )

    async def _region_fabric_control(self) -> None:
        await self.read_reset(
            "FABCTRL_GLOBAL_BASE", GLOBAL_BASE, SMC_BASE_CONFIG_GLOBAL_BASE_REG_DEFAULT, length=8
        )
        await self.read_reset(
            f"FABCTRL_TOP_OUTBOUND{OUTBOUND_NUM - 1}_END",
            OUTBOUND_LAST_END,
            FILTER_CTRL_END_ADDR_REG_DEFAULT,
            length=8,
        )
        await self.read_decerr("FABCTRL_REGION_BEYOND", FABRIC_CTRL_BEYOND)
        self.close_cell(
            "fabric-control-region",
            f"GLOBAL_BASE=0x{SMC_BASE_CONFIG_GLOBAL_BASE_REG_DEFAULT:x} and OUTBOUND_FILTER_CTRL"
            f"[{OUTBOUND_NUM - 1}].END_ADDR=0x{FILTER_CTRL_END_ADDR_REG_DEFAULT:x}; "
            f"0x{FABRIC_CTRL_BEYOND:08x} answered DECERR",
        )

    async def _region_mailbox(self) -> None:
        await self.rw_coresident(
            [
                ("MAILBOX_REGION_BASE_OUT0_IRQEN", MBX_OUT0_IRQEN, _MBX_PATTERNS[0], 0),
                ("MAILBOX_REGION_TOP_IN31_IRQEN", MBX_IN31_IRQEN, _MBX_PATTERNS[1], 0),
            ]
        )
        self.close_cell(
            "mailbox-region",
            f"OUTBOUND_MAILBOX_0.IRQEN @0x{MBX_OUT0_IRQEN:08x} and INBOUND_MAILBOX_31.IRQEN "
            f"@0x{MBX_IN31_IRQEN:08x} held distinct co-resident patterns {_MBX_PATTERNS}",
        )

    async def _region_data_processing(self) -> None:
        await self.rw_coresident(
            [
                ("DATAPROC_DMA_DST_ADDRESS_LO", DMA_DST_ADDRESS_LO, _PATTERN_A, 0),
                ("DATAPROC_ZEROER_DEST_ADDR", ZEROER_DEST_ADDR, _PATTERN_B, 0),
            ]
        )
        self.close_cell(
            "data-processing-region",
            f"DMA DST_ADDRESS_LO @0x{DMA_DST_ADDRESS_LO:08x} and ZEROER DEST_ADDR "
            f"@0x{ZEROER_DEST_ADDR:08x} held distinct co-resident patterns",
        )

    async def _region_memory(self) -> None:
        rom0 = _rom_word0()
        await self.read_reset("MEMORY_REGION_ROM_WORD0", SPM_ROM_BASE, rom0, length=8)
        await self.rw_coresident(
            [
                ("MEMORY_REGION_SPM_FIRST", SPM_MEMORY_BASE, _SPM_PATTERN_LO, 0),
                ("MEMORY_REGION_SPM_LAST", SPM_LAST_WORD, _SPM_PATTERN_HI, 0),
            ],
            length=8,
        )
        self.close_cell(
            "memory-region",
            f"ROM word 0 @0x{SPM_ROM_BASE:08x} == image word 0x{rom0:016x}; scratchpad first "
            f"(0x{SPM_MEMORY_BASE:08x}) and last (0x{SPM_LAST_WORD:08x}) words held distinct "
            f"co-resident patterns",
        )

    async def _region_cla(self) -> None:
        await self.rw_coresident(
            [
                ("CLA_REGION_DST_SINK_SCRATCHLO", CLA_DST_SINK_SCRATCHLO, _PATTERN_C, 0),
                ("CLA_REGION_FUNNEL_SCRATCHLO", CLA_FUNNEL_SCRATCHLO, _PATTERN_D, 0),
            ]
        )
        self.close_cell(
            "cla-region",
            f"trace sink SCRATCHLO @0x{CLA_DST_SINK_SCRATCHLO:08x} and funnel SCRATCHLO "
            f"@0x{CLA_FUNNEL_SCRATCHLO:08x} held distinct co-resident patterns",
        )

    async def _past_last_block(self) -> None:
        """Words past a block's generated extent are refused, with no side effect."""
        corners = (
            ("GPIO_PAST_LAST", GPIO_PAST_LAST, GPIO_LAST_ACCESS_FILTER, True),
            ("MISC_PAST_LAST", MISC_PAST_LAST, MISC_LAST, False),
        )
        for label, addr, neighbour, read_too in corners:
            before = await self.csr_read(f"{label}_NEIGHBOUR_BEFORE", neighbour)
            if read_too:
                await self.csr_read_expect_error(f"{label}_RD", addr)
            await self.csr_write_expect_error(f"{label}_WR", addr, 0xFFFF_FFFF)
            await self.csr_read(f"{label}_NEIGHBOUR_AFTER", neighbour, expected=before)
        # Both data-accelerator probes take an all-ones write: every DMA
        # descriptor register and every zeroer register hold 0, so a write that
        # reached one of them shows in the readback. The zeroer registers are
        # 64 bits wide and are read whole.
        snapshot = [
            await self.csr_read(f"DMA_DESC_BEFORE_{i}", DMA_DESC_FIRST + 4 * i)
            for i in range(DMA_DESC_WORDS)
        ]
        assert not any(snapshot), f"DMA descriptor registers not idle: {snapshot}"
        for name, addr in ZEROER_REGS:
            await self.csr_read(f"ZEROER_{name}_BEFORE", addr, expected=0, length=8)
        slverr_checks = 0
        for label, addr, past_rdata in (
            ("DMA_PAST_LAST", DMA_PAST_LAST, DMA_PAST_RDATA),
            ("ZEROER_PAST_LAST", ZEROER_PAST_LAST, ZEROER_PAST_RDATA),
        ):
            rdata = await self.read_slverr(f"{label}_RD", addr) & 0xFFFF_FFFF
            assert rdata == past_rdata, (
                f"{label} @ 0x{addr:08x}: the refused read returned 0x{rdata:08x}, the generated "
                f"memory map states 0x{past_rdata:08x}"
            )
            resp = await self.csr_write_expect_error(f"{label}_WR", addr, 0xFFFF_FFFF)
            assert resp == AXI_RESP_SLVERR, (
                f"{label} @ 0x{addr:08x}: write answered resp={resp}, expected SLVERR from the "
                f"block's own page"
            )
            slverr_checks += 2
        assert slverr_checks == EXPECTED_SLVERR_CHECKS
        for i in range(DMA_DESC_WORDS):
            await self.csr_read(f"DMA_DESC_AFTER_{i}", DMA_DESC_FIRST + 4 * i, expected=0)
        for name, addr in ZEROER_REGS:
            await self.csr_read(f"ZEROER_{name}_AFTER", addr, expected=0, length=8)
        self.close_cell(
            "past-last-block-refused",
            f"0x{GPIO_PAST_LAST:08x} (past GPIO_INTF[{GPIO_NUM - 1}], read and write) and "
            f"0x{MISC_PAST_LAST:08x} (past misc_wrap) were refused with an error response, "
            f"the last register before each unchanged; 0x{DMA_PAST_LAST:08x} (past dma_ctrl) and "
            f"0x{ZEROER_PAST_LAST:08x} (past zeroer_ctrl) answered SLVERR to a read (data "
            f"0x{DMA_PAST_RDATA:08x} and 0x{ZEROER_PAST_RDATA:08x}) and to an all-ones write, "
            f"the {DMA_DESC_WORDS} DMA descriptor registers (DST_ADDRESS_LO to "
            f"SCALE_STRIDE_HI) and the zeroer DEST_ADDR, SIZE and CTRL_STATUS, read at 64 "
            f"bits, still 0",
        )

    async def _region_external(self) -> None:
        # Mandatory region base: the eFuse SHIM CSR at window offset 0, which
        # the peripheral crossbar hands to the eFuse controller before the
        # external port. Its reset is the shim RDL's EFUSE_BANK_INIT_TIME.
        got = await self.read_reset(
            "EXTWIN_MANDATORY_BASE_EFUSE_SHIM", EXTERNAL_MANDATORY_BASE, EFUSE_BANK_INIT_TIME_RESET
        )
        self.close_cell(
            "mandatory-region-base-decodes",
            f"0x{EXTERNAL_MANDATORY_BASE:08x} read the eFuse SHIM EFUSE_BANK_INIT_TIME reset 0x{got:x}",
        )
        # Supplementary region base: this bench attaches no supplementary
        # device, so the external-window terminator answers DECERR; the decode
        # is proven at the port by the activity probe.
        _rdata, hits = await self.read_external_routed(
            "EXTWIN_SUPPLEMENTARY_BASE", EXTERNAL_SUPPLEMENTARY_BASE, decerr=True
        )
        self.external_hits["supplementary_base"] = hits
        self.close_cell(
            "supplementary-region-base-decodes",
            f"0x{EXTERNAL_SUPPLEMENTARY_BASE:08x} drove smc_external_req_o for {hits} clk_smc_i "
            f"cycle(s) and was answered DECERR by the adopter window terminator (no supplementary "
            f"device attached in this bench)",
        )
        # The first word past the straps block: routed to the external port and
        # answered DECERR there, with both straps words unchanged across it.
        straps_before = [
            (await self.read_external_routed(f"EXTWIN_{name}_BEFORE", addr))[0]
            for name, addr in (("STRAPS_LO", STRAPS_LO), ("STRAPS_HI", STRAPS_HI))
        ]
        _rdata, straps_hits = await self.read_external_routed(
            "EXTWIN_STRAPS_BEYOND", STRAPS_BEYOND, decerr=True
        )
        self.external_hits["straps_beyond"] = straps_hits
        for (name, addr), before in zip(
            (("STRAPS_LO", STRAPS_LO), ("STRAPS_HI", STRAPS_HI)), straps_before
        ):
            await self.read_external_routed(f"EXTWIN_{name}_AFTER", addr, expected=before)
        self.close_cell(
            "straps-window-beyond",
            f"0x{STRAPS_BEYOND:08x}, the first word past the straps block, drove "
            f"smc_external_req_o for {straps_hits} clk_smc_i cycle(s) and was answered DECERR "
            f"by the window terminator; STRAPS_LO/HI read 0x{straps_before[0]:08x}/"
            f"0x{straps_before[1]:08x} on both sides of it",
        )
        self.close_cell(
            "axil-external-region",
            f"mandatory base 0x{EXTERNAL_MANDATORY_BASE:08x} (eFuse SHIM reset) and supplementary "
            f"base 0x{EXTERNAL_SUPPLEMENTARY_BASE:08x} (external port active {hits} cycle(s))",
        )

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        sb = self.env.scoreboard
        value_checks_before = sb.sys_axi_value_checks_seen
        # The SEP_IN monitor flags any DECERR it was not told to expect; these
        # seven are the intended error-slave probes: the Debug Module hart
        # interface, which only the harts reach; two in pages no block owns
        # (after the eFuse wrapper's page and below the fabric control
        # registers); two in the adopter window,
        # answered by its terminator (the supplementary base, since this bench
        # attaches no supplementary device, and the first word past the straps
        # block); and two past the generated extents of the GPIO and misc-wrap
        # blocks.
        self.env.axi_monitor.expected_decerr_addrs.update(
            {
                DEBUG_MODULE_BASE,
                SECDFT_REGION_BEYOND,
                FABRIC_CTRL_BEYOND,
                EXTERNAL_SUPPLEMENTARY_BASE,
                STRAPS_BEYOND,
                GPIO_PAST_LAST,
                MISC_PAST_LAST,
            }
        )

        await self._region_wdt()
        await self._region_system_control()
        await self._region_gpio()
        await self._region_i3c()
        await self._region_peripheral()
        await self._region_security_timing_dft()
        await self._region_fabric_control()
        await self._region_mailbox()
        await self._region_data_processing()
        await self._region_memory()
        await self._region_cla()
        await self._region_external()
        await self._past_last_block()

        self.close_cell(
            "region-base-decodes",
            "every region above was read at a base-side register with an exact generated-map "
            "expectation or a co-resident pattern",
        )
        self.close_cell(
            "region-top-decodes",
            f"last registers read exactly: CORE3 CMP, reset unit 0x{RESET_UNIT_LAST:08x}, misc "
            f"0x{MISC_LAST:08x}, GPIO_INTF[{GPIO_NUM - 1}], I3C[{I3C_NUM - 1}], UART{UART_NUM - 1}, "
            f"DFX 0x{DFX_DEBUG_BUS_MUX:08x}, OUTBOUND[{OUTBOUND_NUM - 1}], INBOUND_MAILBOX_31, "
            f"SPM 0x{SPM_LAST_WORD:08x}",
        )
        self.close_cell(
            "beyond-region-does-not",
            f"0x{DEBUG_MODULE_BASE:08x} (a region only the harts reach), "
            f"0x{SECDFT_REGION_BEYOND:08x} and 0x{FABRIC_CTRL_BEYOND:08x} (no unit in the "
            f"generated map) each answered DECERR",
        )
        self.close_cell(
            "periph-32bit-address",
            "32-bit peripheral CSR blocks behind the AXI-Lite peripheral crossbar (GPIO, AVSBus, "
            "OCTS, telemetry, eFuse interface) decoded at their generated-map addresses",
        )
        self.close_cell(
            "periph-32bit-data",
            f"32-bit reads returned values with bits above 16 set "
            f"(GPIO ACCESS_FILTER 0x{GPIO_INTF_ACCESS_FILTER_REG_DEFAULT:x}, AVS_CFG_0 "
            f"0x{AVSBUS_CONTROLLER_AVS_CFG_0_REG_DEFAULT:x}, eFuse READ_REQ_TIMEOUT "
            f"0x{EFUSE_INTERFACE_CTRL_EFUSE_READ_REQ_TIMEOUT_REG_DEFAULT:x})",
        )
        self.leave_open(
            "plic-region",
            "PLIC window 0xC400_0000 lies outside the local and global apertures at the fixed "
            "16 MiB REGION_SIZE and answers DECERR (smc_region_size_plic_clint_beu_decode_test)",
        )
        self.leave_open(
            "timer-buserror-region",
            "CLINT/BEU window 0xC800_0000 lies outside the local and global apertures at the "
            "fixed 16 MiB REGION_SIZE and answers DECERR (smc_cluster_beu_test, "
            "smc_region_size_plic_clint_beu_decode_test)",
        )
        self.leave_open(
            "debug-region",
            "only the harts of the CPU cluster reach the Debug Module hart interface at "
            f"0x{DEBUG_MODULE_BASE:08x} (generated memory map); the inbound read of its first "
            "word answered DECERR, so its registers cannot be read from SEP_IN",
        )
        self.leave_open(
            "remap-region",
            "M-mode/Xvisor regions are outbound remap apertures; the specification pins no "
            "inbound (SEP_IN) decode for them",
        )

        self.value_checks_measured = sb.sys_axi_value_checks_seen - value_checks_before
        assert self.value_checks_measured >= EXPECTED_VALUE_CHECKS, (
            f"scoreboard booked {self.value_checks_measured} exact-value compares, expected at "
            f"least {EXPECTED_VALUE_CHECKS}"
        )
        self.report_cells("CHK-ADDRESS-MAP-REGION")
        cocotb.log.info(
            "CHK-ADDRESS-MAP-REGION-DECODE: %d regions probed at base and top with %d "
            "scoreboard exact-value compares (floor %d), %d beyond-region DECERR probes, "
            "%d past-registers SLVERR probes, external port active %d cycle(s) on the supplementary base and %d past the "
            "straps block; %d cells left open "
            "as unreachable from SEP_IN",
            len(self.cells),
            self.value_checks_measured,
            EXPECTED_VALUE_CHECKS,
            EXPECTED_DECERR_CHECKS,
            EXPECTED_SLVERR_CHECKS,
            self.external_hits.get("supplementary_base", 0),
            self.external_hits.get("straps_beyond", 0),
            len(self.unreachable),
        )
