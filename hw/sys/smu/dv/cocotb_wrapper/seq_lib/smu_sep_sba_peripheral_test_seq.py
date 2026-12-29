# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP peripherals whose outputs cross the SMU, driven from the SEP debug system bus.

S0..S3 are ``smu_dtp_sep_dm_dmi_test``. Every later access is a system-bus access
(RISC-V Debug Specification 0.13).

S4: the SEP-to-SMC mailboxes. Each outbound mailbox raises its interrupt to the
    SMC while its write FIFO holds more words than WIRQT with the write-threshold
    interrupt enabled (``axil_mailbox`` register description). For every mailbox,
    with WIRQT 0 and IRQEN.wtirq set and the FIFO empty the SEP mailbox
    interrupt vector is 0, and a word written then raises the mailbox's lane
    of it alone; flushing the FIFO, acknowledging IRQS and clearing IRQEN
    drops it.
S5: the SEP SPI host (``spi_host.hjson``, ``hw/sys/sep/doc/spi.adoc``). With
    the host enabled and its output driven, the data lanes are sampled before
    any command; a quad-speed transmit of four bytes then drives every data
    lane high and moves every lane off that idle level, and raises every
    output enable, and a quad-speed
    receive of four bytes, which completes with the host idle, leaves the
    enables low and takes STATUS.RXQD from 0 to one word. With
    EVENT_ENABLE.IDLE set, INTR_STATE.SPI_EVENT follows the idle event and
    the interrupt line is high while INTR_ENABLE.SPI_EVENT is set. Just before
    a write to INTR_STATE.SPI_EVENT, which the RDL makes read-only, the same
    system-bus path sets and then clears INTR_ENABLE.ERROR, which the RDL makes
    read-write, and each value reads back; the read-only write leaves both high,
    and clearing EVENT_ENABLE.IDLE drops both (``spi.adoc``: SPI_EVENT
    "follows the level of the events selected by EVENT_ENABLE").
    The LSIO trigger level with the TX FIFO empty, and the values GPIO pads
    0..3 return on the SPI receive lanes, are recorded: no specification
    states when the trigger rises or assigns the SEP SPI a pad.
S6: the security-disable token (``hw/sys/sep/doc/security_disable.adoc``).
    The bench binds the SHA-256 of the all-zero token as the SEP's expected
    digest (``tb_wrapper_top.sv``), so writing that token and its GO strobe
    reports the match code in SEC_DISABLE_TOKEN_MATCH and raises the SEP
    security-disable output; a token one bit off then reports the mismatch
    code (``efuse_mmr.rdl``: "Match = 6'b010101, Mismatch = 6'b101010"). The
    one security-disable net is read at the SEP eFuse controller that drives
    it, the SMU wire and the SMC input before the token, where all three are 0, and after
    the match, where all three are 1, so the net is shown to carry both values
    from the SEP into the SMC. The security-disable level after the mismatch
    is recorded: no specification states whether a mismatch withdraws an
    earlier match.
S7: the SEP watchdog (OpenTitan ``aon_timer``). WDOG_BARK_THOLD and
    WDOG_BITE_THOLD, which reset to 0 and are software read-write
    (``aon_timer.rdl``), are written with 0x20 and must read back 0x20 before
    WDOG_CTRL.enable is set; the watchdog then bites and requests a reset ("A
    bite triggers a reset", ``aon_timer.hjson``). "A bite from the SMC or SEP
    watchdog asserts the shared watchdog reset (`rst_wdt_n` at the SMU level)"
    and "Resetting the watchdog clears its bite" (``doc/trm/src/reset.adoc:44-46``);
    the SEP ``wdt_timer_rst_req_o`` "Holds until `wdt_rst_ni` resets the
    watchdog" (``hw/sys/sep/doc/port_table.adoc:25-26``). Sampled at the SMU on
    every clk_smu_i rising edge, ``sep_wdt_timer_rst_req`` reads 0 and
    ``rst_wdt_n`` 1 before the enable, the request reads 1 at some edge, one
    edge shows the request 1 and ``rst_wdt_n`` 0 in the same sample, the first
    edge with ``rst_wdt_n`` 0 is no earlier than the first with the request 1,
    the SMC watchdog second timeout, which is also its reset request
    (``smc_pkg.sv``), reads 0 on every edge, and the request then reads 0. The SMC reset unit extends the watchdog reset by 32
    reference clock cycles (``doc/trm/src/reset.adoc:46-48``), so ``rst_wdt_n``
    stays low for more than one clk_smu_i period.
S8: the bench drives GPIO pads 4..7, 10 and 54 high while the chip runs, in
    cold reset and after it, and records what SPI receive lanes 4..7, DQS and
    the rebar loopback read. The GPIO pin table assigns those pads to the SMC
    SPI (``doc/integrator/meta/ocah_gpio_table.adoc``), no specification
    states what the SEP lanes read from them, and a GPIO pad's receiver is
    enabled while cold reset is asserted (``hw/ip/gpio/doc/memmap.adoc``).

S9 to S12 run between S5 and S6, before the watchdog resets the SEP.

S9: register-bridge faults. "A partial write: a byte strobe that misses a byte
    the register owns" is refused, "the faulting access also received SLVERR
    synchronously", and the bit of the block latches until its clear bit is
    written (``sep_cpu_ctrl.rdl``, ``PERIPH_BUS_ERR_STATUS`` and
    ``DMA_BUS_ERR_STATUS``). ``sep_ras_o`` carries the same sticky faults,
    ``periph_bus_err`` indexed by ``periph_bus_err_e``
    (``hw/sys/smu/doc/port_table.adoc``). For AES, HMAC, KMAC, OTBN, CSRNG, EDN,
    the watchdog, the SPI host and the secure DMA in turn, a write of the whole
    word with its RDL reset value is accepted and latches nothing; a refused
    write returns a non-zero ``sberror`` and sets that block's status bit and RAS
    bit alone; the write of its clear bit returns both to 0. The refused write is
    a one-byte write of byte 1 of the same register, which owns byte 0. CSRNG and
    EDN sit behind the DRBG lane adapter, which answers such a write with SLVERR
    "and sends no downstream request" (``hw/ip/drbg/doc/architecture.adoc``), so
    there it returns a non-zero ``sberror`` and latches nothing, and the fault is
    a word write to the first word past the registers, which "also latches
    PERIPH_BUS_ERR_STATUS.csrng" and ``.edn`` (``sep_memory_map.rdl``).
S10: alert indications. A write of 1 to a fatal field of ``ALERT_TEST`` triggers
    "one alert event of this kind" (``csrng.adoc``, ``edn.adoc``,
    ``secure_dma.adoc``). ``csrng_fatal`` and ``edn_fatal`` are one-cycle pulses,
    one per event, and each alert handshake gives a one-cycle pulse on
    ``dma_alert`` and ``crypto_alert`` (``hw/sys/smu/doc/port_table.adoc``); the
    CSRNG and EDN alerts are ORed into the crypto alert
    (``hw/sys/sep/doc/crypto.adoc``). Counted on every clk_smu_i edge, the write
    to each block gives one high cycle on its own indications and none on the
    others.
S11: the secure DMA to the external aperture. The local crossbar sends every
    address of the external window above the eFuse SHIM "out of SEP on the AXI
    extension port" (``hw/sys/sep/doc/fabric.adoc``), so each access to
    0x2000_1000 below gives one address handshake with that address on
    ``sep_external_req_o``, AR for a read and AW for a write, and the copy inside
    SRAM gives none. No adopter peripheral is attached to the port, whose
    response is DECERR then (``hw/sys/smu/doc/port_table.adoc``,
    ``sep_external_resp_i``). After a
    refused system-bus read and write there, a one-word DMA copy from SEP SRAM
    to SEP SRAM completes and moves the word, a copy from the external aperture
    and a copy to it each end with STATUS.error and ERROR_CODE.bus_error alone
    ("The bus transfer returned an error"), and latch
    ``DMA_BUS_ERR_STATUS.host_path_err`` alone ("the fabric returned a non-OKAY
    AXI response to a DMA transfer", ``sep_cpu_ctrl.rdl``) with
    ``dma_host_intg_err`` of ``sep_ras_o`` high until the clear.
S12: the SEP OTP bridge at the eFuse SHIM. EFUSE_BANK_INIT_TIME is software
    read-write (``efuse_shim_ctrl.rdl``). The word 0xA5A55A5A the system bus
    writes reads back over the JTAG SEP OTP bridge, and its complement and then
    the word itself written through the bridge read back through it; the bridge
    then writes the RDL reset value back. TRST returns the 3DCR select to its
    reset value, which takes the SEP STAP off the scan path for the bridge
    accesses, and the STAP is selected again afterwards.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import c_header_u32
from seq_lib.smu_compose_helpers import hier, sample
from seq_lib.smu_dtp_sep_dm_dmi_test_seq import (
    DMCONTROL_ADDR,
    DMCONTROL_DMACTIVE,
    DMI_OP_WRITE,
    SEP_TAP_IR_DMI,
    network_ir_scan,
    smu_dtp_sep_dm_dmi_test_seq,
)
from seq_lib.smu_dtp_sep_dm_sba_test_seq import (
    _REPO_ROOT,
    _SEP_ADDR_H,
    _SEP_CPU_CTRL_H,
    _indexed_addr,
)
from seq_lib.smu_jtag_helpers import (
    DTP_IR_TAP_3DCR,
    J2A_STATUS_SUCCESS,
    require_jtag_tdo_resolved,
    sep_otp_jtag2axi_single_read,
    sep_otp_jtag2axi_single_write,
)
from seq_lib.smu_sep_sba_fabric_sweep_test_seq import (
    EFUSE_SHIM_BASE,
    SB_NO_ERROR,
    SEP_EXTERNAL_BASE,
    smu_sep_sba_fabric_sweep_test_seq,
)
from seq_lib.smu_tb_pins import smu_scope

_MBOX_C = _REPO_ROOT / "hw" / "ip" / "axi_lite_mailbox_unit" / "regs" / "gen" / "c"
_MBOX_ADDR_H = _MBOX_C / "axil_mailbox_addr.h"
_MBOX_H = _MBOX_C / "axil_mailbox.h"
_MMR_H = _REPO_ROOT / "hw" / "ip" / "efuse" / "regs" / "gen" / "c" / "efuse_mmr.h"
_OT_REGS = _REPO_ROOT / "vendor" / "lowRISC" / "opentitan" / "overlay" / "regs"
_SPI_H = _OT_REGS / "spi_controller" / "regs" / "gen" / "c" / "spi_controller.h"
_AON_H = _OT_REGS / "aon_timer" / "regs" / "gen" / "c" / "aon_timer.h"
_AES_H = _OT_REGS / "aes" / "regs" / "gen" / "c" / "aes.h"
_CSRNG_H = _OT_REGS / "csrng" / "regs" / "gen" / "c" / "csrng.h"
_EDN_H = _OT_REGS / "edn" / "regs" / "gen" / "c" / "edn.h"
_DMA_H = _OT_REGS / "secure_dma" / "regs" / "gen" / "c" / "secure_dma.h"
_SHIM_H = _REPO_ROOT / "hw/ip/efuse/dv/models/regs/gen/c/efuse_shim_ctrl.h"


def _sep(symbol: str) -> int:
    return c_header_u32(_SEP_ADDR_H, f"SEP_TOP_{symbol}")


def _spi(symbol: str) -> int:
    return c_header_u32(_SPI_H, f"SPI_CONTROLLER__{symbol}")


def _dma(symbol: str) -> int:
    return c_header_u32(_DMA_H, f"SECURE_DMA__{symbol}")


def _cpu_ctrl(symbol: str) -> int:
    return c_header_u32(_SEP_CPU_CTRL_H, f"SEP_CPU_CTRL__{symbol}")


def _mbox_off(name: str) -> int:
    return c_header_u32(_MBOX_ADDR_H, f"AXIL_MAILBOX_{name}_BASE_ADDR")


NUM_MAILBOXES = 8
MBOX_WRITE_DATA = _mbox_off("WRITE_DATA")
MBOX_WIRQT = _mbox_off("WIRQT")
MBOX_IRQS = _mbox_off("IRQS")
MBOX_IRQEN = _mbox_off("IRQEN")
MBOX_CTRL = _mbox_off("CTRL")
MBOX_WTIRQ = c_header_u32(_MBOX_H, "AXIL_MAILBOX__IRQEN__WTIRQ_bm")
MBOX_ALL_IRQS = (
    c_header_u32(_MBOX_H, "AXIL_MAILBOX__IRQS__WTIRQ_bm")
    | c_header_u32(_MBOX_H, "AXIL_MAILBOX__IRQS__RTIRQ_bm")
    | c_header_u32(_MBOX_H, "AXIL_MAILBOX__IRQS__EIRQ_bm")
)
MBOX_FLUSH = c_header_u32(_MBOX_H, "AXIL_MAILBOX__CTRL__WFLUSH_bm") | c_header_u32(
    _MBOX_H, "AXIL_MAILBOX__CTRL__RFLUSH_bm"
)
MBOX_IRQ_PATH = "sep_mailbox_interrupts"

SPI_INTR_STATE = _sep("SPI_CONTROLLER_INTR_STATE_BASE_ADDR")
SPI_INTR_ENABLE = _sep("SPI_CONTROLLER_INTR_ENABLE_BASE_ADDR")
SPI_CONTROL = _sep("SPI_CONTROLLER_CONTROL_BASE_ADDR")
SPI_STATUS = _sep("SPI_CONTROLLER_STATUS_BASE_ADDR")
SPI_CONFIGOPTS = _sep("SPI_CONTROLLER_CONFIGOPTS_BASE_ADDR")
SPI_CSID = _sep("SPI_CONTROLLER_CSID_BASE_ADDR")
SPI_COMMAND = _sep("SPI_CONTROLLER_COMMAND_BASE_ADDR")
SPI_EVENT_ENABLE = _sep("SPI_CONTROLLER_EVENT_ENABLE_BASE_ADDR")
SPI_TXDATA = _indexed_addr("SEP_TOP_SPI_CONTROLLER_TXDATA_BASE_ADDR", 0)
SPI_SPIEN = _spi("CONTROL__SPIEN_bm")
SPI_OUTPUT_EN = _spi("CONTROL__OUTPUT_EN_bm")
SPI_TX_WATERMARK = 4 << _spi("CONTROL__TX_WATERMARK_bp")
SPI_ACTIVE = _spi("STATUS__ACTIVE_bm")
SPI_RXQD = _spi("STATUS__RXQD_bm")
SPI_RXQD_SHIFT = _spi("STATUS__RXQD_bp")
SPI_EVENT_IDLE = _spi("EVENT_ENABLE__IDLE_bm")
SPI_INTR_EVENT = _spi("INTR_STATE__SPI_EVENT_bm")
SPI_ENABLE_ERROR = _spi("INTR_ENABLE__ERROR_bm")
SPI_ENABLE_MASK = SPI_ENABLE_ERROR | _spi("INTR_ENABLE__SPI_EVENT_bm")
SPI_LEN_SHIFT = _spi("COMMAND__LEN_bp")
SPI_DIRECTION_SHIFT = _spi("COMMAND__DIRECTION_bp")
SPI_SPEED_SHIFT = _spi("COMMAND__SPEED_bp")
# spi_host.hjson COMMAND encodings.
SPI_SPEED_QUAD = 2
SPI_DIR_RX = 1
SPI_DIR_TX = 2
# COMMAND.LEN 3 is a four-byte segment, one 32-bit word of the RX FIFO
# (spi_host.hjson COMMAND.LEN, STATUS.RXQD).
SPI_RX_WORDS = 1
SPI_REQ_PATH = "u_sep_dtp_wrap.sep_io_spi_req"
RX_PATH = "sep_spi_rxd"
RX_PAD_MASK = 0xF
RX_PAD_PATTERNS = [0xF, 0x0, 0x5, 0xA, 0x0]
RX_PAD_HOLD_CYCLES = 256
# GPIO pads 4..7, 10 and 54, the SMC SPI DATA[7:4], DQS and DQS loopback rows of
# the GPIO pin table.
UNUSED_PAD_MASK = (0xF << 4) | (1 << 10) | (1 << 54)
COLD_RESET_HOLD_REF_CYCLES = 64
COLD_RELEASE_POLLS = 2000
SPI_POLLS = 64

TOKEN_WORDS = [
    _indexed_addr("SEP_TOP_SEP_EFUSE_WRAP_EFUSE_MMR_SEC_DISABLE_TOKEN_I_BASE_ADDR", i)
    for i in range(8)
]
TOKEN_EOP = _sep("SEP_EFUSE_WRAP_EFUSE_MMR_TOKEN_EOP_BASE_ADDR")
TOKEN_MATCH = _sep("SEP_EFUSE_WRAP_EFUSE_MMR_SEC_DISABLE_TOKEN_MATCH_BASE_ADDR")
TOKEN_GO = c_header_u32(_MMR_H, "EFUSE_MMR__TOKEN_EOP__SECURE_DISABLE_TOKEN_GO_bm")
TOKEN_STATUS_MASK = c_header_u32(_MMR_H, "EFUSE_MMR__TOKEN_MATCH__TOKEN_MATCH_STATUS_bm")
# efuse_mmr.rdl SEC_DISABLE_TOKEN_MATCH: "Match = 6'b010101, Mismatch = 6'b101010".
TOKEN_MATCH_CODE = 0b010101
TOKEN_MISMATCH_CODE = 0b101010
SECURITY_DISABLE_PATH = "sep_security_disable"
SECURITY_DISABLE_SMC_PATH = "u_smc.sep_security_disable_i"
SECURITY_DISABLE_SEP_PATH = "u_sep_dtp_wrap.gen_sep.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.security_disable_o"

WDOG_CTRL = _sep("WDT_TIMER_WDOG_CTRL_BASE_ADDR")
WDOG_BARK = _sep("WDT_TIMER_WDOG_BARK_THOLD_BASE_ADDR")
WDOG_BITE = _sep("WDT_TIMER_WDOG_BITE_THOLD_BASE_ADDR")
WDOG_COUNT = _sep("WDT_TIMER_WDOG_COUNT_BASE_ADDR")
WDOG_ENABLE = c_header_u32(_AON_H, "AON_TIMER__WDOG_CTRL__ENABLE_bm")
WDOG_BARK_MASK = c_header_u32(_AON_H, "AON_TIMER__WDOG_BARK_THOLD__THRESHOLD_bm")
WDOG_BITE_MASK = c_header_u32(_AON_H, "AON_TIMER__WDOG_BITE_THOLD__THRESHOLD_bm")
WDOG_THOLD = 0x20
WDT_REQ_PATH = "u_sep_dtp_wrap.sep_wdt_timer_rst_req"
WDT_RESET_PATH = "rst_wdt_n"
# The SMC watchdog second timeout, which is also the SMC watchdog reset request.
SMC_WDT_BITE = "tb_smc_wdt_second_timeout"
WDT_BOUND = 200000
POLL_CYCLES = 200


# Blocks of PERIPH_BUS_ERR_STATUS in ``periph_bus_err_e`` order: the register whose byte 0 the
# block owns, and its RDL reset value, which the whole-word control write keeps.
BRIDGE_BLOCKS = (
    (
        "aes",
        _sep("AES_CTRL_AUX_REGWEN_BASE_ADDR"),
        c_header_u32(_AES_H, "AES__CTRL_AUX_REGWEN__CTRL_AUX_REGWEN_reset"),
    ),
    ("hmac", _sep("HMAC_INTR_ENABLE_BASE_ADDR"), 0),
    ("kmac", _sep("KMAC_INTR_ENABLE_BASE_ADDR"), 0),
    ("otbn", _sep("OTBN_INTR_ENABLE_BASE_ADDR"), 0),
    ("csrng", _sep("CSRNG_INTR_ENABLE_BASE_ADDR"), 0),
    ("edn", _sep("EDN_INTR_ENABLE_BASE_ADDR"), 0),
    ("wdt", WDOG_BARK, 0),
    ("spi", SPI_INTR_ENABLE, 0),
)
# First word past the registers of the blocks behind the DRBG lane adapter.
PAST_EXTENT = {
    "csrng": _sep("CSRNG_BASE_ADDR") + _sep("CSRNG_SIZE"),
    "edn": _sep("EDN_BASE_ADDR") + _sep("EDN_SIZE"),
}
PERIPH_ERR_STATUS = _sep("SEP_CPU_CTRL_PERIPH_BUS_ERR_STATUS_BASE_ADDR")
PERIPH_ERR_CLEAR = _sep("SEP_CPU_CTRL_PERIPH_BUS_ERR_CLEAR_BASE_ADDR")
DMA_ERR_STATUS = _sep("SEP_CPU_CTRL_DMA_BUS_ERR_STATUS_BASE_ADDR")
DMA_ERR_CLEAR = _sep("SEP_CPU_CTRL_DMA_BUS_ERR_CLEAR_BASE_ADDR")
DMA_ERR_CLR = _cpu_ctrl("DMA_BUS_ERR_CLEAR__CLR_bm")
DMA_ERR_REG_PATH = _cpu_ctrl("DMA_BUS_ERR_STATUS__REG_PATH_ERR_bm")
DMA_ERR_HOST_PATH = _cpu_ctrl("DMA_BUS_ERR_STATUS__HOST_PATH_ERR_bm")

# Fatal ALERT_TEST field of each block and the RAS indications one alert event of it drives.
ALERT_TESTS = (
    (
        "csrng",
        _sep("CSRNG_ALERT_TEST_BASE_ADDR"),
        c_header_u32(_CSRNG_H, "CSRNG__ALERT_TEST__FATAL_ALERT_bm"),
        ("csrng_fatal", "crypto_alert"),
    ),
    (
        "edn",
        _sep("EDN_ALERT_TEST_BASE_ADDR"),
        c_header_u32(_EDN_H, "EDN__ALERT_TEST__FATAL_ALERT_bm"),
        ("edn_fatal", "crypto_alert"),
    ),
    (
        "dma",
        _sep("SECURE_DMA_ALERT_TEST_BASE_ADDR"),
        _dma("ALERT_TEST__FATAL_FAULT_bm"),
        ("dma_alert",),
    ),
)
ALERT_FIELDS = ("csrng_fatal", "edn_fatal", "crypto_alert", "dma_alert")
# clk_smu_i cycles after an ALERT_TEST write or a clear write before the indications are read.
# A bench bound: no document gives the latency of the alert handshake.
RAS_SETTLE_CYCLES = 256

# The secure DMA: address space 0x7 is the SEP-internal port (hw/sys/sep/doc/dma.adoc), which is
# the reset value of both fields. CONTROL.OPCODE 0 is a copy and TRANSFER_WIDTH 2 is 4 bytes, the
# RDL reset values of both fields.
DMA_ASID = c_header_u32(_DMA_H, "SECURE_DMA__ADDR_SPACE_ID__SRC_ASID_reset") << _dma(
    "ADDR_SPACE_ID__SRC_ASID_bp"
) | c_header_u32(_DMA_H, "SECURE_DMA__ADDR_SPACE_ID__DST_ASID_reset") << _dma(
    "ADDR_SPACE_ID__DST_ASID_bp"
)
DMA_WIDTH = _dma("TRANSFER_WIDTH__TRANSACTION_WIDTH_reset")
DMA_START = _dma("CONTROL__GO_bm") | _dma("CONTROL__INITIAL_TRANSFER_bm")
DMA_DONE = _dma("STATUS__DONE_bm")
DMA_ERROR = _dma("STATUS__ERROR_bm")
DMA_W1C = DMA_DONE | DMA_ERROR | _dma("STATUS__CHUNK_DONE_bm")
DMA_BUS_ERROR = _dma("ERROR_CODE__BUS_ERROR_bm")
DMA_ERROR_FIELDS = (
    _dma("ERROR_CODE__SRC_ADDR_ERROR_bm")
    | _dma("ERROR_CODE__DST_ADDR_ERROR_bm")
    | _dma("ERROR_CODE__OPCODE_ERROR_bm")
    | _dma("ERROR_CODE__SIZE_ERROR_bm")
    | DMA_BUS_ERROR
    | _dma("ERROR_CODE__BASE_LIMIT_ERROR_bm")
    | _dma("ERROR_CODE__RANGE_VALID_ERROR_bm")
    | _dma("ERROR_CODE__ASID_ERROR_bm")
)
DMA_SRAM_SRC = _sep("SEP_SRAM_BASE_ADDR") + 0x1000
DMA_SRAM_DST = DMA_SRAM_SRC + 0x100
DMA_WORD = 0x5AC3_3CA5
# Past the eFuse SHIM word at the window base, so the request leaves on the extension port.
DMA_EXTERNAL = SEP_EXTERNAL_BASE + 0x1000

SHIM_RESET = c_header_u32(_SHIM_H, "EFUSE_SHIM_CTRL__EFUSE_BANK_INIT_TIME__INIT_TIME_reset")
SHIM_PATTERN = 0xA5A5_5A5A
SHIM_COMPLEMENT = SHIM_PATTERN ^ 0xFFFF_FFFF
TRST_TCKS = 4
IDLE_TCKS = 8

# Packed fields of ``sep_ras_o``, LSB first: (field, width). The names, and that ``periph_bus_err``
# is indexed by ``periph_bus_err_e``, are documented (``hw/sys/smu/doc/port_table.adoc``); no
# document fixes the packing order, so the order is the bench's decode of the port, an observation
# point and not an expected value.
_RAS_FIELDS = (
    ("token_match_fault", 1),
    ("entropy_pool_err", 1),
    ("entropy_fill_stall", 1),
    ("crypto_alert", 1),
    ("edn_fatal", 1),
    ("csrng_fatal", 1),
    ("periph_bus_err", len(BRIDGE_BLOCKS)),
    ("dma_host_intg_err", 1),
    ("dma_reg_bus_err", 1),
    ("dma_alert", 1),
    ("km_correctable", 1),
    ("km_uncorrectable", 1),
    ("boot_rom_parity_err", 1),
    ("sram_ecc_ue", 1),
    ("sram_ecc_ce", 1),
    ("dccm_ecc_ue", 1),
    ("dccm_ecc_ce", 1),
    ("iccm_ecc_ue", 1),
    ("iccm_ecc_ce", 1),
    ("wdt_bite", 1),
    ("wdt_bark", 1),
    ("lockstep_err", 1),
    ("lc_sigint_err", 1),
)
RAS_PATH = "sep_ras_o"


# Packed fields of the SEP extension port, LSB first: (field, width), for its 32-bit address, 64-bit
# data, 6-bit ID and 12-bit user AXI4. The order is the bench's decode of the port, an observation
# point; a value of another width fails the leaf. ``*_attr`` is AxLEN to AxREGION.
_EXT_REQ_FIELDS = (
    ("r_ready", 1),
    ("ar_valid", 1),
    ("ar_user", 12),
    ("ar_attr", 29),
    ("ar_addr", 32),
    ("ar_id", 6),
    ("b_ready", 1),
    ("w_valid", 1),
    ("w", 85),
    ("aw_valid", 1),
    ("aw_user", 12),
    ("aw_atop", 6),
    ("aw_attr", 29),
    ("aw_addr", 32),
    ("aw_id", 6),
)
_EXT_RESP_FIELDS = (
    ("r", 85),
    ("r_valid", 1),
    ("b", 20),
    ("b_valid", 1),
    ("w_ready", 1),
    ("ar_ready", 1),
    ("aw_ready", 1),
)


def _packed_field(fields: tuple[tuple[str, int], ...], bits: str, name: str) -> int:
    """Return one field of a packed value, given MSB first, whose fields are listed LSB first.

    An X or Z in the field raises; one in any other field does not.
    """
    total = sum(width for _, width in fields)
    if len(bits) != total:
        raise AssertionError(f"packed value is {len(bits)} bits wide, not {total}")
    lsb = 0
    for field, width in fields:
        if field == name:
            text = bits[total - lsb - width : total - lsb]
            if set(text) - {"0", "1"}:
                raise AssertionError(f"X/Z in {name}: {text}")
            return int(text, 2)
        lsb += width
    raise KeyError(name)


def _ras_field(value: str, name: str) -> int:
    """Return one field of a ``sep_ras_o`` value."""
    return _packed_field(_RAS_FIELDS, value, name)


class _ExternalPortTap:
    """AxADDR of every address handshake on the SEP extension port."""

    def __init__(self, dut) -> None:
        self._clk = dut.clk_smu_i
        self._req = hier(smu_scope(dut), "sep_external_req_o")
        self._resp = hier(smu_scope(dut), "sep_external_resp_i")
        self._seen: dict[str, list[int]] = {"aw": [], "ar": []}
        self._task = cocotb.start_soon(self._watch())

    async def _watch(self) -> None:
        while True:
            await RisingEdge(self._clk)
            req, resp = str(self._req.value), str(self._resp.value)
            for ch, addrs in self._seen.items():
                valid = _packed_field(_EXT_REQ_FIELDS, req, f"{ch}_valid")
                ready = _packed_field(_EXT_RESP_FIELDS, resp, f"{ch}_ready")
                if valid and ready:
                    addrs.append(_packed_field(_EXT_REQ_FIELDS, req, f"{ch}_addr"))

    def take(self) -> tuple[list[int], list[int]]:
        """(AWADDR, ARADDR) of the handshakes since the last call."""
        aw, ar = self._seen["aw"][:], self._seen["ar"][:]
        self._seen["aw"].clear()
        self._seen["ar"].clear()
        return aw, ar

    def stop(self) -> None:
        self._task.cancel()


# Packed fields of the SEP ``sep_io_spi_req_o`` port, LSB first: (field, width).
# The field names are the documented ones (``hw/sys/sep/doc/spi.adoc:71`` irq,
# ``:96`` lsio_trigger; ``doc/integrator/src/smu-sep.adoc:271-283`` sd, sd_oe,
# cs_n, cs_oe, sck, sck_oe). No document fixes their packing order, and the bench
# taps the port as one vector, so this order is the bench's own decode of the
# DUT port: an observation point, not an expected value. CHK-SEP-SPI-QUAD reads
# sd, sd_oe and irq through it and holds only while this order is right;
# lsio_trigger is recorded only.
_SPI_REQ_FIELDS = (
    ("lsio_trigger", 1),
    ("irq", 1),
    ("sd_oe", 4),
    ("sd", 4),
    ("cs_oe", 1),
    ("cs_n", 1),
    ("sck_oe", 1),
    ("sck", 1),
)


def _spi_field(handle, name: str) -> int:
    """Return one field of the packed SPI request struct."""
    value = int(handle.value)
    lsb = 0
    for field, width in _SPI_REQ_FIELDS:
        if field == name:
            return (value >> lsb) & ((1 << width) - 1)
        lsb += width
    raise KeyError(name)


class smu_sep_sba_peripheral_test_seq(smu_sep_sba_fabric_sweep_test_seq):
    """SEP mailbox, SPI host, security-disable token and watchdog from the debug bus."""

    def __init__(self, test) -> None:
        super().__init__(test)
        self.steps = {f"s{n}": False for n in range(4, 13)}

    def _smu(self, path: str) -> int:
        return sample(hier(smu_scope(self.dut), path), path)

    async def _settle(self, path: str, want: int, bound: int = POLL_CYCLES) -> int:
        value = self._smu(path)
        for _ in range(bound):
            if value == want:
                break
            await ClockCycles(self.dut.clk_smu_i, 1)
            value = self._smu(path)
        return value

    async def _mailboxes(self, jtag, sb) -> None:
        observed, want = {}, {}
        for mbox in range(NUM_MAILBOXES):
            base = _sep(f"AXIL_MAILBOX_OUTBOUND_MAILBOX_{mbox}_BASE_ADDR")
            await self._sb_ok(jtag, base + MBOX_WIRQT, 2, 0)
            await self._sb_ok(jtag, base + MBOX_IRQEN, 2, MBOX_WTIRQ)
            before = self._smu(MBOX_IRQ_PATH)
            await self._sb_ok(jtag, base + MBOX_WRITE_DATA, 3, 0x0B0B_0000 | mbox)
            raised = await self._settle(MBOX_IRQ_PATH, 1 << mbox)
            await self._sb_ok(jtag, base + MBOX_CTRL, 2, MBOX_FLUSH)
            await self._sb_ok(jtag, base + MBOX_IRQS, 2, MBOX_ALL_IRQS)
            await self._sb_ok(jtag, base + MBOX_IRQEN, 2, 0)
            dropped = await self._settle(MBOX_IRQ_PATH, 0)
            observed[mbox] = (before, raised, dropped)
            want[mbox] = (0, 1 << mbox, 0)
        self._log(f"CHK-SEP-MBOX-IRQ {observed}")
        sb.expect_eq("CHK-SEP-MBOX-IRQ", observed, want, evidence="CHK-SEP-MBOX-IRQ")
        self.steps["s4"] = True

    async def _read_ok(self, jtag, addr: int) -> int:
        err, value = await self._sb(jtag, addr, 2)
        if err:
            raise AssertionError(f"system-bus read 0x{addr:08x}: sberror={err}")
        return value

    async def _spi_wait_idle(self, jtag) -> bool:
        for _ in range(SPI_POLLS):
            if not await self._read_ok(jtag, SPI_STATUS) & SPI_ACTIVE:
                return True
        return False

    @staticmethod
    def _command(direction: int) -> int:
        return (
            (3 << SPI_LEN_SHIFT)
            | (direction << SPI_DIRECTION_SHIFT)
            | (SPI_SPEED_QUAD << SPI_SPEED_SHIFT)
        )

    async def _spi_host(self, jtag, sb) -> None:
        await self._sb_ok(jtag, SPI_CONTROL, 2, SPI_SPIEN | SPI_OUTPUT_EN | SPI_TX_WATERMARK)
        await self._sb_ok(jtag, SPI_CONFIGOPTS, 2, 1)
        await self._sb_ok(jtag, SPI_CSID, 2, 0)
        await self._sb_ok(jtag, SPI_EVENT_ENABLE, 2, SPI_EVENT_IDLE)
        await self._sb_ok(jtag, SPI_INTR_ENABLE, 2, SPI_INTR_EVENT)
        req = hier(smu_scope(self.dut), SPI_REQ_PATH)
        trigger_empty = _spi_field(req, "lsio_trigger")
        # The data lanes' level with the host enabled and no command issued; a
        # lane is credited as driven only where a transmit moves it off this.
        idle_sd = _spi_field(req, "sd")
        lanes = {"tx_sd": 0, "tx_moved": 0, "tx_oe": 0, "rx_oe": 0}
        phase = ["tx"]
        stop = [False]

        async def watch() -> None:
            while not stop[0]:
                await ClockCycles(self.dut.clk_smu_i, 1)
                oe = _spi_field(req, "sd_oe")
                if phase[0] == "tx":
                    sd = _spi_field(req, "sd")
                    lanes["tx_sd"] |= sd
                    lanes["tx_moved"] |= sd ^ idle_sd
                    lanes["tx_oe"] |= oe
                else:
                    lanes["rx_oe"] |= oe

        watcher = cocotb.start_soon(watch())
        idle = []
        for word in (0xA5A5_5A5A, 0x0F0F_F0F0):
            await self._sb_ok(jtag, SPI_TXDATA, 2, word)
            await self._sb_ok(jtag, SPI_COMMAND, 2, self._command(SPI_DIR_TX))
            idle.append(await self._spi_wait_idle(jtag))
        phase[0] = "rx"
        rx_depth = [(await self._read_ok(jtag, SPI_STATUS) & SPI_RXQD) >> SPI_RXQD_SHIFT]
        await self._sb_ok(jtag, SPI_COMMAND, 2, self._command(SPI_DIR_RX))
        idle.append(await self._spi_wait_idle(jtag))
        rx_depth.append((await self._read_ok(jtag, SPI_STATUS) & SPI_RXQD) >> SPI_RXQD_SHIFT)
        stop[0] = True
        await watcher
        seen_sd, seen_oe, oe_in_rx = lanes["tx_sd"], lanes["tx_oe"], lanes["rx_oe"]
        moved_sd = lanes["tx_moved"]
        intr = []
        intr.append((await self._read_ok(jtag, SPI_INTR_STATE), _spi_field(req, "irq")))
        # INTR_ENABLE.ERROR is software read-write and INTR_STATE.SPI_EVENT does not
        # depend on it (spi_controller.rdl), so a write that changes it and reads
        # back shows a write on this path reaches the SPI host's registers.
        control = [await self._read_ok(jtag, SPI_INTR_ENABLE) & SPI_ENABLE_MASK]
        for enable in (SPI_INTR_EVENT | SPI_ENABLE_ERROR, SPI_INTR_EVENT):
            await self._sb_ok(jtag, SPI_INTR_ENABLE, 2, enable)
            control.append(await self._read_ok(jtag, SPI_INTR_ENABLE) & SPI_ENABLE_MASK)
        await self._sb_ok(jtag, SPI_INTR_STATE, 2, SPI_INTR_EVENT)
        await ClockCycles(self.dut.clk_smu_i, 16)
        intr.append((await self._read_ok(jtag, SPI_INTR_STATE), _spi_field(req, "irq")))
        await self._sb_ok(jtag, SPI_EVENT_ENABLE, 2, 0)
        await ClockCycles(self.dut.clk_smu_i, 16)
        intr.append((await self._read_ok(jtag, SPI_INTR_STATE), _spi_field(req, "irq")))
        await self._sb_ok(jtag, SPI_INTR_ENABLE, 2, 0)
        intr = [(state & SPI_INTR_EVENT, irq) for state, irq in intr]
        rx_lanes = await self._drive_rx_pads()
        await self._sb_ok(jtag, SPI_CONTROL, 2, 0)
        self._log(
            f"CHK-SEP-SPI-QUAD idle_sd=0x{idle_sd:x} sd=0x{seen_sd:x} "
            f"moved_off_idle=0x{moved_sd:x} oe=0x{seen_oe:x} rx_oe=0x{oe_in_rx:x} "
            f"rxqd={rx_depth} idle={idle} intr_state_irq={intr} "
            f"intr_enable_control={[hex(v) for v in control]} "
            f"intr_state_after_ro_write={intr[1]} before={intr[0]}"
        )
        self._log(f"OBSERVATION SEP SPI trigger_empty={trigger_empty} rx_lanes={rx_lanes}")
        sb.expect_eq(
            "CHK-SEP-SPI-QUAD",
            (seen_sd, moved_sd, seen_oe, oe_in_rx, rx_depth, idle, control, intr),
            (
                0xF,
                0xF,
                0xF,
                0,
                [0, SPI_RX_WORDS],
                [True, True, True],
                [SPI_INTR_EVENT, SPI_INTR_EVENT | SPI_ENABLE_ERROR, SPI_INTR_EVENT],
                [(SPI_INTR_EVENT, 1), (SPI_INTR_EVENT, 1), (0, 0)],
            ),
            evidence="CHK-SEP-SPI-QUAD",
        )
        self.steps["s5"] = True

    async def _drive_rx_pads(self) -> list[int]:
        """Drive the four SPI data pads from the bench and read each value back."""
        dut = self.dut
        en_before = int(dut.tb_gpio_drive_en.value)
        val_before = int(dut.tb_gpio_drive_val.value)
        seen = []
        try:
            dut.tb_gpio_drive_en.value = en_before | RX_PAD_MASK
            for pattern in RX_PAD_PATTERNS:
                dut.tb_gpio_drive_val.value = (val_before & ~RX_PAD_MASK) | pattern
                await ClockCycles(dut.clk_smu_i, RX_PAD_HOLD_CYCLES)
                seen.append(self._smu(RX_PATH) & RX_PAD_MASK)
        finally:
            dut.tb_gpio_drive_en.value = en_before
            dut.tb_gpio_drive_val.value = val_before
        return seen

    async def _unused_lanes_in_cold_reset(self, sb) -> None:
        """S8: record what SPI lanes 4..7, DQS and the rebar loopback read across cold reset."""
        dut = self.dut
        en_before = int(dut.tb_gpio_drive_en.value)
        val_before = int(dut.tb_gpio_drive_val.value)
        dut.tb_gpio_drive_en.value = en_before | UNUSED_PAD_MASK
        dut.tb_gpio_drive_val.value = val_before | UNUSED_PAD_MASK
        await ClockCycles(dut.clk_smu_i, RX_PAD_HOLD_CYCLES)
        running = self._unused_lanes()
        dut.rst_cold_ni.value = 0
        await ClockCycles(dut.clk_ref_i, COLD_RESET_HOLD_REF_CYCLES)
        in_reset = self._unused_lanes()
        dut.rst_cold_ni.value = 1
        released = self._unused_lanes()
        for _ in range(COLD_RELEASE_POLLS):
            if released == running:
                break
            await ClockCycles(dut.clk_ref_i, COLD_RESET_HOLD_REF_CYCLES)
            released = self._unused_lanes()
        dut.tb_gpio_drive_en.value = en_before
        dut.tb_gpio_drive_val.value = val_before
        self._log(
            f"OBSERVATION SEP SPI unused lanes running={running} "
            f"in_cold_reset={in_reset} released={released}"
        )
        self.steps["s8"] = True

    def _unused_lanes(self) -> tuple[int, int, int]:
        return (
            (self._smu(RX_PATH) >> 4) & 0xF,
            self._smu("sep_spi_rxds"),
            self._smu("sep_spi_mem_rebar_ipad"),
        )

    def _ras(self) -> str:
        """The bits of ``sep_ras_o``, MSB first; ``_ras_field`` resolves the graded fields."""
        return str(hier(smu_scope(self.dut), RAS_PATH).value)

    async def _err_state(self, jtag) -> tuple[int, int, int, int, int]:
        """(PERIPH status, DMA status, RAS periph_bus_err, dma_reg_bus_err, dma_host_intg_err)."""
        status = (
            await self._read_ok(jtag, PERIPH_ERR_STATUS),
            await self._read_ok(jtag, DMA_ERR_STATUS),
        )
        ras = self._ras()
        return (
            *status,
            _ras_field(ras, "periph_bus_err"),
            _ras_field(ras, "dma_reg_bus_err"),
            _ras_field(ras, "dma_host_intg_err"),
        )

    async def _bridge_faults(self, jtag, sb) -> None:
        cases = [
            (name, addr, reset, PERIPH_ERR_CLEAR, 1 << i, (1 << i, 0, 1 << i, 0, 0))
            for i, (name, addr, reset) in enumerate(BRIDGE_BLOCKS)
        ]
        cases.append(
            (
                "dma",
                _sep("SECURE_DMA_INTR_ENABLE_BASE_ADDR"),
                0,
                DMA_ERR_CLEAR,
                DMA_ERR_CLR,
                (0, DMA_ERR_REG_PATH, 0, 1, 0),
            )
        )
        clean = (0, 0, 0, 0, 0)
        observed, verdict, want = {}, {}, {}
        for name, addr, reset, clear, clear_bit, latched in cases:
            whole_err, _ = await self._sb(jtag, addr, 2, reset)
            before = await self._err_state(jtag)
            fault_err, _ = await self._sb(jtag, addr + 1, 0, 0)
            if name in PAST_EXTENT:
                lane = (fault_err, await self._err_state(jtag))
                observed[f"{name} lane adapter"] = lane
                verdict[f"{name} lane adapter"] = (lane[0] != SB_NO_ERROR, lane[1])
                want[f"{name} lane adapter"] = (True, clean)
                fault_err, _ = await self._sb(jtag, PAST_EXTENT[name], 2, 0)
            after = await self._err_state(jtag)
            await self._sb_ok(jtag, clear, 2, clear_bit)
            await ClockCycles(self.dut.clk_smu_i, RAS_SETTLE_CYCLES)
            cleared = await self._err_state(jtag)
            observed[name] = (whole_err, before, fault_err, after, cleared)
            verdict[name] = (whole_err, before, fault_err != SB_NO_ERROR, after, cleared)
            want[name] = (SB_NO_ERROR, clean, True, latched, clean)
        self._log(f"CHK-SEP-BUS-ERR-RAILS {observed}")
        self._log(
            "OBSERVATION sberror code of the refused writes "
            f"{ {name: row[0 if len(row) == 2 else 2] for name, row in observed.items()} }"
        )
        sb.expect_eq("CHK-SEP-BUS-ERR-RAILS", verdict, want, evidence="CHK-SEP-BUS-ERR-RAILS")
        self.steps["s9"] = True

    async def _alert_tests(self, jtag, sb) -> None:
        high = dict.fromkeys(ALERT_FIELDS, 0)

        async def watch() -> None:
            while True:
                await RisingEdge(self.dut.clk_smu_i)
                ras = self._ras()
                for field in ALERT_FIELDS:
                    high[field] += _ras_field(ras, field)

        observed, want = {}, {}
        watcher = cocotb.start_soon(watch())
        try:
            for name, addr, fatal, fields in ALERT_TESTS:
                start = dict(high)
                await self._sb_ok(jtag, addr, 2, fatal)
                await ClockCycles(self.dut.clk_smu_i, RAS_SETTLE_CYCLES)
                observed[name] = {field: high[field] - start[field] for field in ALERT_FIELDS}
                want[name] = {field: int(field in fields) for field in ALERT_FIELDS}
        finally:
            watcher.cancel()
        self._log(f"CHK-SEP-ALERT-RAILS clk_smu_i cycles high {observed}")
        sb.expect_eq("CHK-SEP-ALERT-RAILS", observed, want, evidence="CHK-SEP-ALERT-RAILS")
        self.steps["s10"] = True

    async def _dma_word_copy(self, jtag, src: int, dst: int) -> tuple[int, int]:
        """One 4-byte secure DMA copy; returns STATUS done and error, and the ERROR_CODE fields."""
        for name, value in (
            ("SRC_ADDR_LO", src),
            ("SRC_ADDR_HI", 0),
            ("DST_ADDR_LO", dst),
            ("DST_ADDR_HI", 0),
            ("ADDR_SPACE_ID", DMA_ASID),
            ("TRANSFER_WIDTH", DMA_WIDTH),
            ("CHUNK_DATA_SIZE", 4),
            ("TOTAL_DATA_SIZE", 4),
            ("CONTROL", DMA_START),
        ):
            await self._sb_ok(jtag, _sep(f"SECURE_DMA_{name}_BASE_ADDR"), 2, value)
        status_reg = _sep("SECURE_DMA_STATUS_BASE_ADDR")
        for _ in range(SPI_POLLS):
            status = await self._read_ok(jtag, status_reg) & (DMA_DONE | DMA_ERROR)
            if status:
                break
        else:
            raise AssertionError(f"secure DMA copy 0x{src:08x} to 0x{dst:08x} never ended")
        code = await self._read_ok(jtag, _sep("SECURE_DMA_ERROR_CODE_BASE_ADDR"))
        await self._sb_ok(jtag, status_reg, 2, DMA_W1C)
        return status, code & DMA_ERROR_FIELDS

    async def _dma_external(self, jtag, sb) -> None:
        tap = _ExternalPortTap(self.dut)
        try:
            await self._dma_external_copies(jtag, sb, tap)
        finally:
            tap.stop()
        self.steps["s11"] = True

    async def _dma_external_copies(self, jtag, sb, tap: _ExternalPortTap) -> None:
        for name, value in (
            ("ENABLED_MEMORY_RANGE_BASE", DMA_SRAM_SRC),
            ("ENABLED_MEMORY_RANGE_LIMIT", DMA_SRAM_SRC + 0xFFF),
            ("RANGE_VALID", 1),
        ):
            await self._sb_ok(jtag, _sep(f"SECURE_DMA_{name}_BASE_ADDR"), 2, value)
        await self._sb_ok(jtag, DMA_SRAM_SRC, 3, DMA_WORD)
        await self._sb_ok(jtag, DMA_SRAM_DST, 3, 0)
        tap.take()
        wrote = (await self._sb(jtag, DMA_EXTERNAL, 2, DMA_WORD))[0] != SB_NO_ERROR
        reached = {"system bus write": tap.take()}
        read = (await self._sb(jtag, DMA_EXTERNAL, 2))[0] != SB_NO_ERROR
        reached["system bus read"] = tap.take()
        want_reached = {
            "system bus write": ([DMA_EXTERNAL], []),
            "system bus read": ([], [DMA_EXTERNAL]),
        }
        sba = (wrote, read)
        observed, want = {"system bus refused": sba}, {"system bus refused": (True, True)}
        clean = (0, 0, 0, 0, 0)
        for name, src, dst, end, latched in (
            ("sram to sram", DMA_SRAM_SRC, DMA_SRAM_DST, (DMA_DONE, 0), clean),
            (
                "external to sram",
                DMA_EXTERNAL,
                DMA_SRAM_DST + 0x40,
                (DMA_ERROR, DMA_BUS_ERROR),
                (0, DMA_ERR_HOST_PATH, 0, 0, 1),
            ),
            (
                "sram to external",
                DMA_SRAM_SRC,
                DMA_EXTERNAL,
                (DMA_ERROR, DMA_BUS_ERROR),
                (0, DMA_ERR_HOST_PATH, 0, 0, 1),
            ),
        ):
            tap.take()
            ended = await self._dma_word_copy(jtag, src, dst)
            reached[name] = tap.take()
            want_reached[name] = (
                [DMA_EXTERNAL] if dst == DMA_EXTERNAL else [],
                [DMA_EXTERNAL] if src == DMA_EXTERNAL else [],
            )
            after = await self._err_state(jtag)
            await self._sb_ok(jtag, DMA_ERR_CLEAR, 2, DMA_ERR_CLR)
            await ClockCycles(self.dut.clk_smu_i, RAS_SETTLE_CYCLES)
            observed[name] = (ended, after, await self._err_state(jtag))
            want[name] = (end, latched, clean)
        observed["copied word"] = await self._read_ok(jtag, DMA_SRAM_DST)
        want["copied word"] = DMA_WORD
        self._log(f"CHK-SEP-EXTERNAL-REACH (AWADDR, ARADDR) {reached}")
        self._log(f"CHK-SEP-DMA-EXTERNAL {observed}")
        sb.expect_eq(
            "CHK-SEP-EXTERNAL-REACH", reached, want_reached, evidence="CHK-SEP-EXTERNAL-REACH"
        )
        sb.expect_eq("CHK-SEP-DMA-EXTERNAL", observed, want, evidence="CHK-SEP-DMA-EXTERNAL")

    async def _otp_bridge_patterns(self, jtag, sb) -> None:
        await self._sb_ok(jtag, EFUSE_SHIM_BASE, 2, SHIM_PATTERN)
        await jtag.assert_trst(tck_cycles=TRST_TCKS)
        await jtag.release_trst()
        await jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(IDLE_TCKS):
            await jtag.step_tms(0)

        async def read(label: str) -> tuple[int, int]:
            status, data = await sep_otp_jtag2axi_single_read(jtag.tap, EFUSE_SHIM_BASE)
            require_jtag_tdo_resolved(f"SEP OTP bridge read {label}")
            return status, data & 0xFFFF_FFFF

        observed = {"system-bus word": await read("system-bus word")}
        want = {"system-bus word": (J2A_STATUS_SUCCESS, SHIM_PATTERN)}
        for word in (SHIM_COMPLEMENT, SHIM_PATTERN, SHIM_RESET):
            status, _ = await sep_otp_jtag2axi_single_write(jtag.tap, EFUSE_SHIM_BASE, word)
            key = f"0x{word:08x}"
            observed[key] = (status, *await read(key))
            want[key] = (J2A_STATUS_SUCCESS, J2A_STATUS_SUCCESS, word)
        self._log(f"CHK-SEP-OTP-SHIM-PATTERN {observed}")
        sb.expect_eq(
            "CHK-SEP-OTP-SHIM-PATTERN", observed, want, evidence="CHK-SEP-OTP-SHIM-PATTERN"
        )

        # Back to the SEP debug module, with its dmi register selected and dmactive held at 1.
        await self._select_sep_stap(jtag)
        ir_value, ir_width = network_ir_scan(DTP_IR_TAP_3DCR, SEP_TAP_IR_DMI)
        await jtag.shift_ir(ir_value, width=ir_width, back_to_rti=True)
        await self._dmi(jtag, DMCONTROL_ADDR, DMCONTROL_DMACTIVE, DMI_OP_WRITE)
        self._sbcs = None
        self.steps["s12"] = True

    def _security_disable_net(self) -> tuple[int, int, int]:
        """(SMU wire, SMC input, SEP eFuse controller output) of the security-disable net."""
        return (
            self._smu(SECURITY_DISABLE_PATH),
            self._smu(SECURITY_DISABLE_SMC_PATH),
            self._smu(SECURITY_DISABLE_SEP_PATH),
        )

    async def _security_disable(self, jtag, sb) -> None:
        observed, levels = [], []
        net = [self._security_disable_net()]
        for token in ([0] * 8, [1] + [0] * 7):
            for addr, word in zip(TOKEN_WORDS, token):
                await self._sb_ok(jtag, addr, 2, word)
            await self._sb_ok(jtag, TOKEN_EOP, 2, TOKEN_GO)
            status = 0
            for _ in range(SPI_POLLS):
                status = await self._read_ok(jtag, TOKEN_MATCH) & TOKEN_STATUS_MASK
                if status:
                    break
            levels.append(await self._settle(SECURITY_DISABLE_PATH, int(token == [0] * 8)))
            observed.append(status)
            if len(net) == 1:
                net.append(self._security_disable_net())
        self._log(
            f"security disable status={observed} level_after_match={levels[0]} "
            f"net (wire, smc, sep) before/after the match={net}"
        )
        self._log(f"OBSERVATION security disable level after the mismatch={levels[1]}")
        sb.expect_eq(
            "CHK-SEP-SECURITY-DISABLE",
            (observed, levels[0], net),
            ([TOKEN_MATCH_CODE, TOKEN_MISMATCH_CODE], 1, [(0, 0, 0), (1, 1, 1)]),
            evidence="CHK-SEP-SECURITY-DISABLE",
        )
        self.steps["s6"] = True

    async def _watchdog_bite(self, jtag, sb) -> None:
        idle = self._smu(WDT_REQ_PATH)
        reset_before = self._smu(WDT_RESET_PATH)
        await self._sb_ok(jtag, WDOG_BARK, 2, WDOG_THOLD)
        await self._sb_ok(jtag, WDOG_BITE, 2, WDOG_THOLD)
        await self._sb_ok(jtag, WDOG_COUNT, 2, 0)
        thresholds = (
            await self._read_ok(jtag, WDOG_BARK) & WDOG_BARK_MASK,
            await self._read_ok(jtag, WDOG_BITE) & WDOG_BITE_MASK,
        )
        if thresholds != (WDOG_THOLD, WDOG_THOLD):
            raise AssertionError(
                f"watchdog thresholds read back (bark, bite)=({thresholds[0]:#x}, "
                f"{thresholds[1]:#x}), want ({WDOG_THOLD:#x}, {WDOG_THOLD:#x})"
            )
        # The bite clears itself a few clk_i after the reset asserts, including
        # while the enable write is still on the debug bus. Cycles count
        # clk_smu_i edges from the monitor's start. rst_wdt_n going low before the
        # request rises, or the SMC watchdog bite rising, is another reset source.
        seen = {"cycle": 0, "high": None, "reset": None, "low": None, "smc_bite": 0}

        async def watch() -> None:
            while True:
                req = self._smu(WDT_REQ_PATH)
                low = self._smu(WDT_RESET_PATH) == 0
                seen["smc_bite"] |= sample(getattr(self.dut, SMC_WDT_BITE), SMC_WDT_BITE)
                if req == 1 and seen["high"] is None:
                    seen["high"] = seen["cycle"]
                if low and seen["low"] is None:
                    seen["low"] = seen["cycle"]
                if req == 1 and seen["reset"] is None and low:
                    seen["reset"] = seen["cycle"]
                await ClockCycles(self.dut.clk_smu_i, 1)
                seen["cycle"] += 1

        monitor = cocotb.start_soon(watch())
        await self._sb_ok(jtag, WDOG_CTRL, 2, WDOG_ENABLE)
        for _ in range(WDT_BOUND):
            if seen["high"] is not None:
                break
            await ClockCycles(self.dut.clk_smu_i, 1)
        bitten = int(seen["high"] is not None)
        released = await self._settle(WDT_REQ_PATH, 0, WDT_BOUND)
        monitor.cancel()
        wdt_reset = int(seen["reset"] is not None)
        low_not_before_req = int(
            seen["low"] is not None and seen["high"] is not None and seen["low"] >= seen["high"]
        )
        self._log(
            f"CHK-SEP-WDT-BITE idle={idle} rst_wdt_n_before={reset_before} "
            f"thold_bark={thresholds[0]:#x} thold_bite={thresholds[1]:#x} "
            f"bitten={bitten} req_high_cycle={seen['high']} "
            f"rst_wdt_n_low_while_req_high={wdt_reset} at_cycle={seen['reset']} "
            f"rst_wdt_n_first_low_cycle={seen['low']} "
            f"low_not_before_req={low_not_before_req} "
            f"{SMC_WDT_BITE}_seen={seen['smc_bite']} released={released}"
        )
        sb.expect_eq(
            "CHK-SEP-WDT-BITE",
            (idle, reset_before, bitten, wdt_reset, low_not_before_req, seen["smc_bite"], released),
            (0, 1, 1, 1, 1, 0, 0),
            evidence="CHK-SEP-WDT-BITE",
        )
        self.steps["s7"] = True

    async def run(self) -> None:
        await smu_dtp_sep_dm_dmi_test_seq.run(self)
        sb = self.test.env.scoreboard
        jtag = self.jtag
        await self._mailboxes(jtag, sb)
        await self._spi_host(jtag, sb)
        await self._bridge_faults(jtag, sb)
        await self._alert_tests(jtag, sb)
        await self._dma_external(jtag, sb)
        await self._otp_bridge_patterns(jtag, sb)
        await self._security_disable(jtag, sb)
        await self._watchdog_bite(jtag, sb)
        await self._unused_lanes_in_cold_reset(sb)
