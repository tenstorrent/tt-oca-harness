# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every PeakRDL register block's AXI-Lite front end, pipelined and skewed.

Each SMC register block is fronted by the same generated AXI-Lite interface. It
keeps up to two transactions in flight, alternates reads and writes, captures AW
and W in separate registers, and holds a response until BREADY or RREADY. Serial
traffic never reaches these three parts of that interface:

* **Several requests outstanding at once.** The in-flight counter increments on
  an accept and decrements on an acknowledge, and serial traffic never has a
  request waiting as the previous one's response goes out. Each block here takes
  an outstanding group of interleaved reads and writes. At SEP_IN at least two
  reads and two writes of the group have to be accepted before the first
  response of their direction. The accept and the acknowledge inside the block
  are not observed.
* **Write data ahead of its address.** `AxiTimingProfile` with `aw_delay` set
  presents W before AW at SEP_IN; `cpu_ctrl` and `zeroer_ctrl` also take the
  opposite skew, AW ahead of W. Every demux in front of a block routes W only
  after it has forwarded that write's AW, so no block registers W alone, and on
  `cpu_ctrl` and `zeroer_ctrl` AW and W arrive together under either skew.
* **A read arriving on a held write.** The front end dispatches a waiting read
  ahead of a waiting write when the last access was a write, so a read that
  reaches the block in the cycle it registers AW and W holds that write for one
  cycle. If the next write's AW is already behind it, AWREADY is seen low. Each
  block takes a pair of writes and a read with the read's arrival swept over
  twelve offsets, and a single write and a read over the same offsets, which
  lines a read accept up with a write's acknowledge. The hold never lasts a
  second cycle, so the next AW has to arrive within one cycle of the previous
  W; behind two or more demux stages, and behind the one-write, one-read
  converter in front of `cpu_ctrl` and `zeroer_ctrl`, it arrives later.
* **Mixed groups against a held response.** Eight writes and a read against a
  held BREADY, and eight reads and a write against a held RREADY, have the
  opposite access issued together with the held group. At SEP_IN a response of
  the held direction has to be seen waiting on the low ready. The opposite
  access has to be answered; whether that comes before the held direction is
  released is not graded, since AXI does not order the two.
* **A response held against a low ready.** `b_ready_delay` and `r_ready_delay`
  hold BREADY and RREADY low on SEP_IN, but the interconnect in front of each
  block buffers responses and keeps the block's own ready high until that
  buffer is full. So each block takes sixteen writes and then sixteen reads
  outstanding against a hold of 128 clocks from the start of the group. At SEP_IN
  a response has to be seen waiting on the low ready, with at least three
  requests of its direction, its own included, accepted before the first
  response is taken. Behind `smc_misc_wrap` and behind the
  straps window the path buffers more than that and the block's ready is never
  seen to drop; those blocks still take the traffic and are still held to the
  same checks, but that row is not claimed for them.

Each block has a **probe register** and, where it has a second register that
allows it, a **partner**: read-write fields, driven only in the bits the tables
name, or read-only fields, which a write does not reach. The bits are chosen so
that a driven value starts no operation and raises no interrupt while the block
is idle. The comments at the tables give the reason for each choice, and where it
depends on an enable, a status bit, a FIFO level or an interrupt flag, the leg
reads that first and fails if the block is not in that state. Three choices do
more than store a value:

* a write of `TIMER_PRESET_HI` commits the preset. A stopped primary timer uses
  the preset only when it is started, so `STATUS.RUNNING` and `STATUS.MODE` must
  read 0 first; the restore commits the held value again;
* a non-zero `DLL` or `DLM` enables the UART's transmitter and receiver. Nothing
  is written to send. While `UART_EN` is 0 and no software LSIO selection is on
  the pad, the receive input reads high, the idle level;
* `I2C_CTRL.SMBUS_EN` unmasks the SMBus alert input and
  `I2C_CONTROLLER_MODE_EN` selects the direction of the alert and suspend pads.
  While `I2C_EN` is 0 the block has no pads and the alert input reads high,
  which is deasserted.

Before it issues anything the sequence also checks the generated contract: no
field of a probe or partner may have a read action or a modified-write action,
and no driven field may be write-only. That is all the check sees. A field whose
write triggers logic (`swmod` in the RDL) looks like any read-write field there,
so for those the choice rests on the RDL text; `TIMER_PRESET_HI` is the only
driven one.

Every write of a group to a register with free bits carries a value the register
does not hold, and the two registers take their values from disjoint sets: the
number of ones a value has in the free bits is odd for one register and even for
the other. The values spread over all free bits, so a free bit that is stuck
makes a readback differ from the value written. `GUARD-CPUIF-BITS-TOGGLED` holds the
stimulus to that: by the end of its legs a register must have read each of its free
bits as 0 and as 1. The writes of a group share one AXI ID, so AXI orders them. The
values do not tell every pair of free bits apart: in a wide register a few pairs carry
equal values in every write, so two such bits exchanged are not told. The claim for each
block is the one a pipelined, skewed, backpressured manager is owed:

* **a lost write.** After every group both registers must read the last value
  written to each. That value differs from the one before it and from the one
  held before the group, so losing the last write to a register, or all of
  them, fails. A write lost under a later write to the same register is not
  told. The single write sweep, the skewed writes and the two-write sweep have
  one write per register, so none can hide there, except in the two-write sweep
  on `output_remap`, which writes its only register twice.
* **two swapped reads.** A read issued with no write outstanding must return the
  value its register holds. A read that overlaps writes may return the old value
  or any value written to its register in that group, since AXI does not order
  the two, and nothing else. The reads of the two registers of a pair therefore
  fail when they are answered in each other's place.
* **no register moves on its own.** Both registers are restored at the end and
  read back.

The shapes are measured at SEP_IN, so a group that reached the port serially,
unskewed or against a high ready fails. Blocks that cannot take the whole claim:

* `uart_log_engine_ctrl` has one register with one field, `UART_EN`, and setting
  it enables the UART and gives it its pads. Its writes carry back the value the
  register holds and its reads all return that value, so neither a lost write
  nor two swapped reads is told.
* `output_remap` has one register per table entry, so a lost write is told and
  two swapped reads are not.
* `chip_config` and `straps` have only read-only registers, so there is no write
  to lose. Their writes carry the complement of the held value, which a
  read-only register ignores (`memmap.adoc`, Generated Register Blocks;
  `straps.rdl`, `sw = r`). Swapped reads are told on `chip_config`, whose two
  version words differ, and not on `straps`, whose two words both read 0 here.
* `ndm_reset` pairs its read-only cluster count with the bits of
  `NDMRESET_PROCESS` at and above that count, which are "stored and are not
  driven" (`ndm_reset.rdl`).

Three blocks need their own handling, and the card records each:

* `straps` sits in the mandatory region of the adopter external window, so it is
  reached by address.
* `uart_16550_dl` shares its address window with the main UART registers and
  is only decoded while `LCR.DLAB` is set, so its leg sets DLAB, probes `DLL`
  and `DLM`, and restores `LCR`.
* `uart_16550_main_wo` has no read side of its own -- reads at its addresses
  are the main block's `RBR` and `IIR` -- so it takes writes only, of `FCR = 0`,
  which at reset changes nothing, so a lost write is not told;
  `IIR.FIFOS_ENABLED` is read afterwards to show the FIFOs were never turned on.
  Its read-side accept rows are not reachable from this port and are not claimed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiGroupItem, SmcSysAxiItem, SmcSysAxiOp
from ocah_axi_vip import AxiTimingProfile

from .smc_addr_map import smc_addr
from .smc_axi_port_response_recorder import SmcRawRStallWatch
from .smc_cpuif_handshake_instances_test_seq import Ev, SepInMonitor, _deposit, _mask
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_log_engine_utils import (
    DLL_OFFSET,
    DLM_OFFSET,
    FCR_OFFSET,
    IIR_FIFOS_ENABLED,
    LCR_DLAB,
    uart_base,
    uart_reg,
)
from .smc_rdl_regmap import rdl_contract

# The probe of each block, a read-write or a read-only register. `_probe_reg` holds
# the access of its fields against the generated contract.
_PROBES: tuple[tuple[str, str], ...] = (
    ("chip_config", "smc_misc_wrap/chip_config/VERSION_LO"),
    ("ndm_reset", "smc_misc_wrap/ndm_reset/NDMRESET_CLUSTER_COUNT"),
    ("scratch", "smc_misc_wrap/scratch_cold/SCRATCH[0]"),
    ("gpio_intf", "gpio_intf_wrap/gpio_intf/ACCESS_FILTER"),
    ("avsbus_controller", "smc_avsbus_controller/AVS_CFG_0"),
    ("i2c", "smc_i2c_wrap/i2c/HOST_FIFO_CONFIG"),
    ("i2c_ctrl", "smc_i2c_wrap/i2c_ctrl_regs/I2C_CTRL[0]"),
    ("uart_log_engine_ctrl", "smc_uart_wrap/uart_log_engine_wrap/uart_log_engine_ctrl/CTRL"),
    ("uart_16550_main", "smc_uart_wrap/uart_log_engine_wrap/uart/SCR"),
    ("log_engine", "smc_uart_wrap/uart_log_engine_wrap/log_engine/LOG_REGION_SIZE"),
    ("telemetry_receiver", "smc_telemetry_receiver_wrap/telemetry_receiver/INTR_ENABLE"),
    ("system_timer_octs", "smc_system_timer_octs/TIMER_PRESET_LO"),
    ("dfx_ctrl_status", "dfx_ctrl/DEBUG_BUS_MUX"),
    ("smc_base_config", "smc_base_config/HANG_DET_SYS_AXI_TIMEOUT_THRESHOLD"),
    ("alias_remap", "smc_alias_remap_wrap/alias_remap/REGION/region_start"),
    ("output_remap", "smc_mmode_remap_wrap/output_remap/REGION/region_attrs"),
    ("filter_ctrl", "smc_outbound_filter_ctrl_wrap/filter_ctrl/START_ADDR"),
    ("zeroer_ctrl", "zeroer_ctrl/DEST_ADDR"),
    ("cpu_ctrl", "smc_cpu_ctrl/SCRATCH[15]"),
    ("reset_unit", "smc_reset_unit/ISOLATE_REQ_FLR_COUNTER_VALUE"),
    ("efuse_interface_ctrl", "smc_efuse_wrap/efuse_interface_ctrl/EFUSE_READ_REQ_TIMEOUT"),
)

# Bits a leg may drive in the probe where not every read-write bit is free. An
# empty tuple drives none; an int keeps only the bits it covers.
#
# * avsbus_controller: `MAX_RETRIES` counts retries of a command that failed, and
#   the leg issues none. `RESYNC_INTERVAL` keeps its value: one "at or below the
#   cycles counted since the previous resync requests a resync at once"
#   (`avsbus_controller.rdl`).
# * gpio_intf: the two protection levels are not used while both filter enables
#   are 0.
# * i2c: only the RX threshold; its interrupt stays off for an empty FIFO, and a
#   non-zero FMT threshold would raise its own (`i2c.rdl`).
# * i2c_ctrl: `I2C_EN` stays 0, so the block takes no pads and its SMBus alert input
#   reads high, deasserted, whether `SMBUS_EN` unmasks it or not (I2C `index.adoc`,
#   `smc-programming.adoc`).
# * dfx_ctrl_status: `Muxselseg4` to `Muxselseg7` have "No effect in the SMC".
# * alias and filter registers move in whole 4 KiB pages, with the entry disabled.
# * output_remap: `offset` in steps of the 1 MiB region size, with `valid` at 0.
# * efuse_interface_ctrl: the cycle count, with the timeout enable at 0.
#
# All read-write bits are driven in the others:
#
# * scratch, cpu_ctrl, uart_16550_main: storage for software (`scratch.rdl`,
#   `cpu_ctrl.rdl`, `uart_16550_main.rdl`).
# * log_engine: the size of the log region, with the engine's `EN` at 0.
# * telemetry_receiver: both interrupt enables, with both interrupts clear.
# * system_timer_octs: the low preset half, committed only by a write of the high one.
# * smc_base_config: the threshold of a hang detector that is off.
# * zeroer_ctrl: taken when a write of `CTRL_STATUS` starts a clear. `DEST_ADDR` bits 63
#   to 56 keep their value: "Program them as zero" (`zeroer_ctrl.rdl`).
# * reset_unit: the timeout of an isolation sequence, and none has been triggered.
_PAGES = ~0xFFF
# An odd factor for the write values. No six neighbouring bits of it repeat, which keeps
# all but a few pairs of driven bits from carrying equal values in every write.
_SPREAD = 0x0218_A392_CD3D_5DBF
_PROBE_FREE: dict[str, tuple[str, ...] | int] = {
    "gpio_intf": ("arprot_requirement", "awprot_requirement"),
    "avsbus_controller": ("MAX_RETRIES",),
    "i2c": ("RX_THRESH",),
    "i2c_ctrl": ("I2C_CONTROLLER_MODE_EN", "SMBUS_EN"),
    "uart_log_engine_ctrl": (),
    "dfx_ctrl_status": ("Muxselseg4", "Muxselseg5", "Muxselseg6", "Muxselseg7"),
    "alias_remap": ("start_addr",),
    "output_remap": 0x00FF_FFFF_FFF0_0000,
    "filter_ctrl": _PAGES,
    "zeroer_ctrl": (1 << 56) - 1,
    "efuse_interface_ctrl": ("read_req_timeout_cycles",),
}

# The second register of a block and the bits a leg drives in it. The other
# read-write fields are written with the value they hold, the rest with 0.
#
# * scratch, cpu_ctrl: storage for software, as the probe.
# * gpio_intf: the kind of event an interrupt is raised on, with the interrupt
#   enable at 0.
# * avsbus_controller: a 0 lets a flag of `AVS_INTERRUPT` raise the interrupt, and
#   every flag is clear.
# * i2c: the ACQ threshold; its interrupt stays off for an empty FIFO.
# * i2c_ctrl: the other instance, as the probe.
# * log_engine: the address log data is written to, with `EN` at 0.
# * telemetry_receiver: the threshold interrupt needs more messages than the
#   threshold. The threshold resets to 0, so a clear interrupt is an empty buffer.
# * uart_16550_main: the line format of a UART that has nothing to send and, with
#   `UART_EN` at 0 and no software LSIO selection on the pad, an idle receive
#   input; `SET_BREAK` and `DLAB` stay 0.
# * system_timer_octs: the write commits the preset, which a stopped primary timer
#   loads when it is started.
# * dfx_ctrl_status: `debug_marker` "has no effect in the SMC".
# * smc_base_config, alias_remap, filter_ctrl, zeroer_ctrl, efuse_interface_ctrl:
#   the other half of the pair, under the same enable as the probe.
# * reset_unit: the hold time of the same isolation sequence.
# * ndm_reset: bits at and above the cluster count, which the leg reads first.
# * chip_config: read-only, so no bit is driven.
_PARTNERS: dict[str, tuple[str, tuple[str, ...] | int]] = {
    "chip_config": ("smc_misc_wrap/chip_config/VERSION_HI", ()),
    "ndm_reset": ("smc_misc_wrap/ndm_reset/NDMRESET_PROCESS", 0xFFFF_0000),
    "scratch": ("smc_misc_wrap/scratch_cold/SCRATCH[1]", ("data",)),
    "gpio_intf": ("gpio_intf_wrap/gpio_intf/DATA_CTRL", ("interrupt_type",)),
    "avsbus_controller": ("smc_avsbus_controller/AVS_INTERRUPT_MASK", 0x1FF),
    "i2c": ("smc_i2c_wrap/i2c/TARGET_FIFO_CONFIG", ("ACQ_THRESH",)),
    "i2c_ctrl": (
        "smc_i2c_wrap/i2c_ctrl_regs/I2C_CTRL[1]",
        ("I2C_CONTROLLER_MODE_EN", "SMBUS_EN"),
    ),
    "uart_16550_main": (
        "smc_uart_wrap/uart_log_engine_wrap/uart/LCR",
        ("WLS", "STB", "PEN", "EPS", "STICK_PARITY"),
    ),
    "log_engine": (
        "smc_uart_wrap/uart_log_engine_wrap/log_engine/LOG_WRITE_ADDR",
        ("LOG_WRITE_ADDR",),
    ),
    "telemetry_receiver": (
        "smc_telemetry_receiver_wrap/telemetry_receiver/CTRL",
        ("BUFFER_THRESHOLD",),
    ),
    "system_timer_octs": ("smc_system_timer_octs/TIMER_PRESET_HI", ("PRESET_HI",)),
    "dfx_ctrl_status": ("dfx_ctrl/DEBUG_CTRL", ("debug_marker",)),
    "smc_base_config": ("smc_base_config/HANG_DET_SEP_AXI_TIMEOUT_THRESHOLD", ("value",)),
    "alias_remap": ("smc_alias_remap_wrap/alias_remap/REGION/region_end", ("end_addr",)),
    "filter_ctrl": ("smc_outbound_filter_ctrl_wrap/filter_ctrl/END_ADDR", _PAGES),
    "zeroer_ctrl": ("zeroer_ctrl/SIZE", ("SIZE",)),
    "cpu_ctrl": ("smc_cpu_ctrl/SCRATCH[14]", ("data",)),
    "reset_unit": (
        "smc_reset_unit/ISOLATE_REQ_FLR_RESET_COUNTER_VALUE",
        ("isolate_req_flr_reset_counter_value",),
    ),
    "efuse_interface_ctrl": (
        "smc_efuse_wrap/efuse_interface_ctrl/EFUSE_PROGRAM_REQ_TIMEOUT",
        ("program_req_timeout_cycles",),
    ),
}

# What must read 0 before a leg drives anything: enables, activity bits, FIFO levels
# and interrupt flags that would let a driven value act.
_UART_OFF = ("smc_uart_wrap/uart_log_engine_wrap/uart_log_engine_ctrl/CTRL", ("UART_EN",))
_MUST_BE_CLEAR: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {
    "gpio_intf": (
        ("gpio_intf_wrap/gpio_intf/ACCESS_FILTER", ("write_filter_enable", "read_filter_enable")),
        ("gpio_intf_wrap/gpio_intf/DATA_CTRL", ("interrupt_enable",)),
    ),
    "avsbus_controller": (
        (
            "smc_avsbus_controller/AVS_INTERRUPT",
            (
                "READBACK_OVERFLOW_INT",
                "READBACK_UNDERFLOW_INT",
                "CMD_FIFO_OVERFLOW_INT",
                "MAX_RETRIES_ATTEMPTED_INT",
                "SLAVE_UNRESPONSIVE_INT",
                "READBACK_HAS_DATA_INT",
                "READBACK_FIFO_FULL_INT",
                "CMD_FIFO_FULL_INT",
                "AVS_SLAVE_ISSUED_INTERRUPT",
            ),
        ),
    ),
    "i2c": (
        ("smc_i2c_wrap/i2c/HOST_FIFO_STATUS", ("RXLVL",)),
        ("smc_i2c_wrap/i2c/TARGET_FIFO_STATUS", ("ACQLVL",)),
    ),
    "i2c_ctrl": (
        ("smc_i2c_wrap/i2c_ctrl_regs/I2C_CTRL[0]", ("I2C_EN",)),
        ("smc_i2c_wrap/i2c_ctrl_regs/I2C_CTRL[1]", ("I2C_EN",)),
    ),
    "uart_16550_main": (_UART_OFF,),
    "uart_16550_dl": (_UART_OFF,),
    "log_engine": (("smc_uart_wrap/uart_log_engine_wrap/log_engine/CTRL", ("EN",)),),
    "telemetry_receiver": (
        (
            "smc_telemetry_receiver_wrap/telemetry_receiver/INTR_STATUS",
            ("MISSING_LAST", "BUFFER_THRESHOLD"),
        ),
    ),
    # MODE = 0 is PRIMARY.
    "system_timer_octs": (("smc_system_timer_octs/STATUS", ("RUNNING", "MODE")),),
    "smc_base_config": (
        ("smc_base_config/HANG_DET_SYS_AXI_CTRL", ("enable",)),
        ("smc_base_config/HANG_DET_SEP_AXI_CTRL", ("enable",)),
    ),
    "alias_remap": (("smc_alias_remap_wrap/alias_remap/REGION/region_attrs", ("valid",)),),
    "output_remap": (("smc_mmode_remap_wrap/output_remap/REGION/region_attrs", ("valid",)),),
    "filter_ctrl": (
        ("smc_outbound_filter_ctrl_wrap/filter_ctrl/FILTER_CONFIG", ("entry_enabled", "locked")),
    ),
    "efuse_interface_ctrl": (
        (
            "smc_efuse_wrap/efuse_interface_ctrl/EFUSE_READ_REQ_TIMEOUT",
            ("read_req_timout_enable",),
        ),
        (
            "smc_efuse_wrap/efuse_interface_ctrl/EFUSE_PROGRAM_REQ_TIMEOUT",
            ("program_req_timeout_enable",),
        ),
    ),
    # Set by the trigger of an isolation sequence.
    "reset_unit": (("smc_reset_unit/ISOLATE_REQ_SMC_REG", ("isolate_req_smc_reg",)),),
}

# The two blocks behind the AXI-to-AXI-Lite converter, which also take AW ahead of W.
_AW_FIRST_BLOCKS = frozenset({"cpu_ctrl", "zeroer_ctrl"})

# Cycles each profiled channel is held back. Enough for the front end to
# register the leading channel before the trailing one arrives, and for the
# response to sit on a low ready for several cycles. The ready hold runs from the
# start of the group, not from each response, so it has to outlast the path to the
# slowest block: a single access to the UART takes up to about 70 clocks.
_SKEW = 4
_READY_HOLD = 128
# Responses queued behind a held ready. The block keeps two in flight and the
# interconnect in front of it buffers more, so a shallow group is absorbed
# before the block's own ready ever drops; this is deep enough to fill both.
_BP_DEPTH = 16

# Read-arrival offsets swept against a pair of writes (and a single write). The
# block holds a write it has registered for one cycle when a read reaches it at
# the same time and the last access was a write; the next write's AW then finds
# AWREADY low. Which offset lines the read up with that cycle depends on the
# path in front of each block, so every block takes the whole range.
_INTERLEAVE_OFFSETS = range(12)
# Mixed groups against a held response: the opposite access is issued together
# with the held group.
_MIXED_DEPTH = 8

# Reads and writes in the outstanding group. Interleaved and more than two
# deep, so the front end has one waiting on each side as it acknowledges.
_GROUP_PAIRS = 4
# AWID of every write: AXI keeps the writes of one ID in order, so the last one
# issued to a register is the one it must hold.
_WRITE_ID = 1

# Requests of one direction that must be accepted at SEP_IN before that
# direction's first response: two in the pipelined group, and in the ready-hold
# groups three, one more than the two transactions a block keeps in flight. The
# count includes the request whose response is waiting.
_MIN_PIPELINED = 2
_MIN_ACCEPTED_IN_HOLD = 3


@dataclass
class ProbeReg:
    """One register the legs of a block drive, and what it may read."""

    name: str
    addr: int
    width: int
    # Bits a leg drives, bits a read is compared on, and whether a value has an odd or
    # an even number of ones in the driven bits: a pair takes one of each, so its values
    # never meet.
    free: int
    cmp: int
    odd: bool = True
    # A read-only register takes the complement of its value: nothing may land.
    read_only: bool = False
    held: int = 0
    last: int = 0
    allowed: set[int] = field(default_factory=set)
    count: int = 0
    # Driven bits that a settled read returned as 1 and as 0.
    seen_one: int = 0
    seen_zero: int = 0

    def start(self, held: int) -> None:
        self.held = self.last = held & self.cmp
        self.allowed = {self.last}
        self.count = 0
        self.seen_one = self.seen_zero = 0

    def _value(self, count: int) -> int:
        """The free-bit value of `count`: distinct for 2**(free bits - 1) counts in a row.

        The bits above the lowest take half the count times an odd factor, with the top bit
        0, inverted for an odd count, so each of them is 0 and 1 in the first two values.
        The lowest bit sets the parity.
        """
        ones = (1 << (self.free.bit_count() - 1)) - 1
        upper = (count >> 1) * _SPREAD & ones >> 1
        if count & 1:
            upper ^= ones
        return upper << 1 | ((upper.bit_count() & 1) ^ self.odd)

    def next_write(self) -> int:
        """The next write word; a register with free bits gets a value it does not hold."""
        if not self.free:
            word = (1 << (self.width * 8)) - 1
            return ~self.held & word if self.read_only else self.held
        before = self.last
        while self.last == before:
            self.last = (self.held & ~self.free) | _deposit(self._value(self.count), self.free)
            self.count += 1
        self.allowed.add(self.last)
        return self.last

    def settle(self) -> None:
        """Every write is answered and read back: only the last value is left."""
        self.allowed = {self.last}

    def note(self, got: int) -> None:
        """Record a settled read."""
        self.seen_one |= got & self.free
        self.seen_zero |= ~got & self.free

    def not_toggled(self) -> int:
        """The free bits that no settled reads returned as both 0 and 1."""
        return self.free & ~(self.seen_one & self.seen_zero)


def write_targets(regs: list[ProbeReg], count: int) -> list[ProbeReg]:
    """The register each of `count` writes goes to.

    The writes alternate. Each register gets an odd number of them, so even a
    register with two values ends the group on another value than it began.
    """
    if len(regs) == 1:
        return regs * count
    order = [regs[index % 2] for index in range(count)]
    if count > 2 and (count // 2) % 2 == 0:
        order[1] = regs[0]
    return order


def told_apart(a: ProbeReg, b: ProbeReg) -> bool:
    """No pair of values the two registers may read passes with the reads swapped."""
    return not any(
        (y & a.cmp) in a.allowed and (x & b.cmp) in b.allowed for x in a.allowed for y in b.allowed
    )


def accepted_before_response(evs: list[Ev], req: str, rsps: tuple[str, ...]) -> int:
    """How many `req` handshakes land before the first handshake of any of `rsps`."""
    answers = [e.cycle for e in evs if e.kind in rsps]
    assert answers, f"no {'/'.join(rsps)} handshake on SEP_IN in the group"
    return sum(1 for e in evs if e.kind == req and e.cycle < min(answers))


def _item(
    label: str,
    op: SmcSysAxiOp,
    addr: int,
    width: int,
    *,
    wdata: int = 0,
) -> SmcSysAxiItem:
    item = SmcSysAxiItem(f"{op.value}_{label}")
    item.op = op
    item.addr = addr
    item.length = width
    item.wdata = wdata
    return item


class smc_cpuif_handshake_test_seq(SmcCsrSeq):
    """Pipeline, skew and backpressure every register block's front end."""

    def __init__(self, name: str = "smc_cpuif_handshake_test_seq") -> None:
        super().__init__(name)
        self.blocks = 0
        self.groups = 0
        # Blocks with two registers whose reads are told apart, and blocks with a
        # register that takes new values.
        self.pairs = 0
        self.driven_blocks = 0
        self.mon: SepInMonitor | None = None
        self.r_watch: SmcRawRStallWatch | None = None
        # The smallest value any block measured, per shape.
        self.least: dict[str, int] = {}

    # -- primitives ------------------------------------------------------

    @staticmethod
    def _probe_reg(
        block: str, path: str, free: tuple[str, ...] | int | None, *, odd: bool = True
    ) -> ProbeReg:
        # Instance 0 of every block. Several blocks are instantiated more than
        # once and have no unindexed address symbol, so the contract and the
        # instance-0 address both come from the declaration path; the sweeps that
        # drive these blocks already hold that instance against the indexed map.
        reg = rdl_contract(path)
        writable = 0
        unstable = 0
        for f in reg.fields:
            assert not f.read_action, (
                f"{block}: the probe {path} has field {f.name} with read action "
                f"{f.read_action}, so reading it changes state"
            )
            assert not f.modified_write, (
                f"{block}: the probe {path} has field {f.name} with modified-write "
                f"{f.modified_write}, so a write of it does not store the value written"
            )
            if f.access == "read-write":
                writable |= f.mask
        if free is None:
            driven = writable
        elif isinstance(free, int):
            driven = writable & free
        else:
            driven = _mask(reg, *free)
        assert driven & ~writable == 0, (
            f"{block}: {path} is driven on 0x{driven:x}, of which 0x{driven & ~writable:x} is "
            f"not read-write"
        )
        if writable:
            for f in reg.fields:
                if f.access == "write-only" or (f.volatile and not f.mask & driven):
                    unstable |= f.mask
        word = (1 << (reg.width_bytes * 8)) - 1
        return ProbeReg(
            path,
            reg.addr,
            reg.width_bytes,
            driven,
            word & ~unstable,
            odd=odd,
            read_only=not writable,
        )

    def _pair(self, block: str, path: str) -> list[ProbeReg]:
        regs = [self._probe_reg(block, path, _PROBE_FREE.get(block))]
        if block in _PARTNERS:
            other, free = _PARTNERS[block]
            regs.append(self._probe_reg(block, other, free, odd=False))
        return regs

    async def _precondition(self, block: str) -> None:
        """Everything that would let a driven value act reads 0."""
        for path, names in _MUST_BE_CLEAR.get(block, ()):
            reg = rdl_contract(path)
            got = await self.csr_read(f"{block}_PRE", reg.addr, length=reg.width_bytes)
            watched = _mask(reg, *names)
            assert got & watched == 0, (
                f"{block}: {path} reads 0x{got:x} with 0x{got & watched:x} of {names} set, so "
                f"the values this leg writes could act"
            )
        if block == "ndm_reset":
            free = _PARTNERS[block][1]
            assert isinstance(free, int)
            lowest = (free & -free).bit_length() - 1
            path = dict(_PROBES)[block]
            clusters = await self.csr_read("NDM_CLUSTERS", rdl_contract(path).addr)
            assert clusters <= lowest, (
                f"NDMRESET_CLUSTER_COUNT reads {clusters}: NDMRESET_PROCESS bits from {lowest} "
                f"up are not all above it, so a write would drive the process output"
            )

    async def _group(self, name: str, items: list[SmcSysAxiItem], timing=None) -> list[Ev]:
        """Drive `items` outstanding together; return the SEP_IN records of the group."""
        assert self.mon is not None
        mark = self.mon.mark()
        group = SmcSysAxiGroupItem(name, items, timing=timing)
        await self.start_item(group)
        await self.finish_item(group)
        self.accesses += len(items)
        self.groups += 1
        return self.mon.since(mark)

    def _floor(self, name: str, shape: str, value: int, floor: int, what: str) -> None:
        assert value >= floor, f"{name}: {value} {what} at SEP_IN, at least {floor} required"
        self.least[shape] = min(value, self.least.get(shape, value))

    def _check_skew(self, name: str, evs: list[Ev], lead: str, trail: str) -> None:
        """`lead` VALID rose at least _SKEW clocks ahead of `trail` VALID."""
        first = {k: [e.cycle for e in evs if e.kind == f"{k}start"] for k in (lead, trail)}
        assert all(len(v) == 1 for v in first.values()), (
            f"{name}: SEP_IN VALID rises {first}, one of each expected"
        )
        self._floor(
            name,
            f"{lead}_first",
            first[trail][0] - first[lead][0],
            _SKEW,
            f"clocks from {lead.upper()}VALID to {trail.upper()}VALID",
        )

    @staticmethod
    def _check_reads(name: str, items: list[tuple[SmcSysAxiItem, ProbeReg]]) -> None:
        """Each read returned a value its own register may hold at that point."""
        for item, reg in items:
            if item.op is not SmcSysAxiOp.READ:
                continue
            got = item.rdata & reg.cmp
            assert got in reg.allowed, (
                f"{name}: {item.get_name()} of {reg.name} returned 0x{got:x} (compared under "
                f"0x{reg.cmp:x}); the register may hold "
                f"{sorted(hex(v) for v in reg.allowed)} in this group"
            )

    async def _settled(self, name: str, regs: list[ProbeReg]) -> None:
        """Both registers, read outstanding together, hold the last value written to each."""
        for reg in regs:
            reg.settle()
        reads = [
            (_item(f"{name}_rb{index}", SmcSysAxiOp.READ, reg.addr, reg.width), reg)
            for index, reg in enumerate(regs)
        ]
        await self._group(f"{name}_rb", [item for item, _reg in reads])
        for item, reg in reads:
            got = item.rdata & reg.cmp
            assert got == reg.last, (
                f"{name}: {reg.name} reads 0x{got:x} after the group, the last value written "
                f"to it is 0x{reg.last:x}"
            )
            reg.note(got)

    async def _legs(self, block: str, regs: list[ProbeReg], *, reads: bool = True) -> None:
        """The shapes on one block's probe, and on its partner where it has one."""
        for index, reg in enumerate(regs):
            held = (
                await self.csr_read(f"{block}_HELD{index}", reg.addr, length=reg.width)
                if reads
                else 0
            )
            reg.start(held)
        originals = [reg.held for reg in regs]
        driven = [reg for reg in regs if reg.free]
        for reg in driven:
            await self.csr_write(f"{block}_ARM", reg.addr, reg.next_write(), length=reg.width)
        if reads:
            await self._settled(f"{block}_arm", regs)
        if len(regs) == 2:
            assert told_apart(*regs), (
                f"{block}: {regs[0].name}=0x{regs[0].last:x} and {regs[1].name}="
                f"0x{regs[1].last:x} do not tell two swapped reads apart"
            )
            self.pairs += 1
        self.driven_blocks += bool(driven)

        def rd(tag: str, index: int = 0) -> tuple[SmcSysAxiItem, ProbeReg]:
            reg = regs[index % len(regs)]
            return _item(f"{block}_{tag}", SmcSysAxiOp.READ, reg.addr, reg.width), reg

        def wr(tag: str, reg: ProbeReg) -> tuple[SmcSysAxiItem, ProbeReg]:
            word = reg.next_write()
            item = _item(f"{block}_{tag}", SmcSysAxiOp.WRITE, reg.addr, reg.width, wdata=word)
            item.axi_id = _WRITE_ID
            return item, reg

        def wrs(tag: str, count: int) -> list[tuple[SmcSysAxiItem, ProbeReg]]:
            return [wr(f"{tag}{k}", reg) for k, reg in enumerate(write_targets(regs, count))]

        async def run(name: str, items, timing=None) -> list[Ev]:
            evs = await self._group(name, [item for item, _reg in items], timing)
            self._check_reads(name, items)
            if reads:
                if len(regs) == 2:
                    assert told_apart(*regs), f"{name}: the values do not tell swapped reads apart"
                if any(item.op is SmcSysAxiOp.WRITE for item, _reg in items):
                    await self._settled(name, regs)
            return evs

        pipelined = []
        for index, write in enumerate(wrs("pipe_wr", _GROUP_PAIRS)):
            if reads:
                pipelined.append(rd(f"pipe_rd{index}", index))
            pipelined.append(write)
        evs = await run(f"{block}_pipelined", pipelined)
        for req, rsp in (("aw", "b"),) + ((("ar", "r"),) if reads else ()):
            self._floor(
                f"{block}_pipelined",
                f"pipe_{req}",
                accepted_before_response(evs, req, (rsp,)),
                _MIN_PIPELINED,
                f"{req.upper()} accepted before the first {rsp.upper()}",
            )

        name = f"{block}_w_first"
        single = driven[0] if driven else regs[0]
        evs = await run(name, [wr("w_first", single)], AxiTimingProfile(aw_delay=_SKEW))
        self._check_skew(name, evs, "w", "aw")
        if block in _AW_FIRST_BLOCKS:
            name = f"{block}_aw_first"
            evs = await run(name, [wr("aw_first", regs[-1])], AxiTimingProfile(w_delay=_SKEW))
            self._check_skew(name, evs, "aw", "w")

        name = f"{block}_bready_hold"
        evs = await run(name, wrs("bp_wr", _BP_DEPTH), AxiTimingProfile(b_ready_delay=_READY_HOLD))
        held_b = sum(1 for e in evs if e.kind == "bheld")
        self._floor(name, "b_held", held_b, 1, "clocks with BVALID high and BREADY low")
        self._floor(
            name,
            "b_accepted",
            accepted_before_response(evs, "aw", ("b",)),
            _MIN_ACCEPTED_IN_HOLD,
            "AW accepted before the first B",
        )
        if reads:
            assert self.r_watch is not None
            name = f"{block}_rready_hold"
            before = self.r_watch.stalls["r"]
            evs = await run(
                name,
                [rd(f"bp_rd{index}", index) for index in range(_BP_DEPTH)],
                AxiTimingProfile(r_ready_delay=_READY_HOLD),
            )
            self._floor(
                name,
                "r_held",
                self.r_watch.stalls["r"] - before,
                1,
                "clocks with an R beat waiting on RREADY",
            )
            self._floor(
                name,
                "r_accepted",
                accepted_before_response(evs, "ar", ("r",)),
                _MIN_ACCEPTED_IN_HOLD,
                "AR accepted before the first R",
            )

        if reads:
            for offset in _INTERLEAVE_OFFSETS:
                await run(
                    f"{block}_wwr{offset}",
                    [*wrs(f"il_wr{offset}_", 2), rd(f"il_rd{offset}", offset)],
                    AxiTimingProfile(ar_delay=offset),
                )
                await run(
                    f"{block}_wr{offset}",
                    [
                        wr(f"ack_wr{offset}", regs[offset % len(regs)]),
                        rd(f"ack_rd{offset}", offset),
                    ],
                    AxiTimingProfile(ar_delay=offset),
                )
            name = f"{block}_mixed_bready_hold"
            evs = await run(
                name,
                [*wrs("mx_wr", _MIXED_DEPTH), rd("mx_rd")],
                AxiTimingProfile(b_ready_delay=_READY_HOLD),
            )
            held_b = sum(1 for e in evs if e.kind == "bheld")
            self._floor(name, "mix_b_held", held_b, 1, "clocks with BVALID high and BREADY low")
            name = f"{block}_mixed_rready_hold"
            before = self.r_watch.stalls["r"]
            await run(
                name,
                [
                    *(rd(f"mx_rd{index}", index) for index in range(_MIXED_DEPTH)),
                    wr("mx_wr", single),
                ],
                AxiTimingProfile(r_ready_delay=_READY_HOLD),
            )
            self._floor(
                name,
                "mix_r_held",
                self.r_watch.stalls["r"] - before,
                1,
                "clocks with an R beat waiting on RREADY",
            )

        if reads:
            for reg in driven:
                assert not reg.not_toggled(), (
                    f"GUARD-CPUIF-BITS-TOGGLED: {block}: {reg.name} was not read back as both 0 "
                    f"and 1 on driven bits 0x{reg.not_toggled():x}"
                )
        for reg, original in zip(regs, originals):
            if reg.free:
                await self.csr_write(f"{block}_RESTORE", reg.addr, original, length=reg.width)
                reg.last = original
        if reads:
            await self._settled(f"{block}_restore", regs)
        self.blocks += 1

    # -- the special blocks ----------------------------------------------

    async def _straps_legs(self) -> None:
        addr = smc_addr("SMC_TOP_SMC_EXTERNAL_MANDATORY_STRAPS_STRAPS_LO_BASE_ADDR")
        # Whole word compared, nothing driven: straps.rdl makes both words `sw = r`.
        await self._legs("straps", [ProbeReg("STRAPS_LO", addr, 4, 0, 0xFFFF_FFFF, read_only=True)])

    async def _uart_dl_legs(self) -> None:
        await self._precondition("uart_16550_dl")
        lcr = uart_reg(0, "LCR")
        saved = await self.csr_read("UART_LCR_SAVED", lcr)
        await self.csr_write("UART_LCR_DLAB", lcr, saved | LCR_DLAB)
        # LCR.DLAB is sw=rw (uart_16550_main.rdl) and uart_16550_dl.rdl holds "the
        # registers accessible only when `LCR.DLAB = 1`": without the bit the legs
        # below run on RBR/THR and IER at the same offsets.
        await self.csr_read("UART_LCR_DLAB_RB", lcr, expected=saved | LCR_DLAB)
        await self._legs(
            "uart_16550_dl",
            [
                ProbeReg("DLL", uart_base(0) + DLL_OFFSET, 4, 0xFF, 0xFFFF_FFFF),
                ProbeReg("DLM", uart_base(0) + DLM_OFFSET, 4, 0xFF, 0xFFFF_FFFF, odd=False),
            ],
        )
        await self.csr_write("UART_LCR_RESTORE", lcr, saved)
        await self.csr_read("UART_LCR_RESTORE_RB", lcr, expected=saved)

    async def _uart_main_wo_legs(self) -> None:
        # FCR = 0 is the reset of every FCR field, so each write changes nothing.
        fcr = ProbeReg("FCR", uart_base(0) + FCR_OFFSET, 4, 0, 0)
        await self._legs("uart_16550_main_wo", [fcr], reads=False)
        iir = await self.csr_read("UART_IIR_AFTER_WO", uart_reg(0, "IIR"))
        assert iir & IIR_FIFOS_ENABLED == 0, (
            f"IIR reads 0x{iir:x} with FIFOS_ENABLED set after writes of FCR = 0; every "
            f"one of them carried the reset value, so the FIFOs may not have turned on"
        )

    # -- body ------------------------------------------------------------

    async def body(self) -> None:
        await self.wait_fuse_sense_done()

        probes = [(block, self._pair(block, path)) for block, path in _PROBES]
        addrs = [reg.addr for _block, regs in probes for reg in regs]
        assert len(set(addrs)) == len(addrs), "two probes resolve to the same address"

        self.mon = SepInMonitor(cocotb.top)
        self.r_watch = SmcRawRStallWatch(cocotb.top, "s_axi", "tb_sep_axi_r_raw_valid")
        watchers = [cocotb.start_soon(w.run()) for w in (self.mon, self.r_watch)]
        try:
            for block, regs in probes:
                await self._precondition(block)
                await self._legs(block, regs)
            await self._straps_legs()
            await self._uart_dl_legs()
            await self._uart_main_wo_legs()
        finally:
            for task in watchers:
                task.cancel()

        expected_blocks = len(_PROBES) + 3
        assert self.blocks == expected_blocks, f"{self.blocks} of {expected_blocks} blocks driven"
        assert self.pairs == len(_PARTNERS) + 1, (
            f"{self.pairs} blocks ran on two registers, {len(_PARTNERS) + 1} expected"
        )
        # Every block but the read-only ones, the single-field UART enable and the
        # write-only FIFO control.
        assert self.driven_blocks == expected_blocks - 4, (
            f"{self.driven_blocks} blocks took new values, {expected_blocks - 4} expected"
        )
        sb = getattr(getattr(self, "env", None), "scoreboard", None)
        assert sb is not None, "no scoreboard on this sequence's env"
        assert sb.sys_axi_checks_seen >= self.accesses, (
            f"the scoreboard checked only {sb.sys_axi_checks_seen} SEP_IN AXI item(s) but "
            f"this sequence issued {self.accesses}, so the traffic never reached it"
        )

        cocotb.log.info(
            "CHK-CPUIF-PIPELINED: %d register blocks each took an outstanding group on one or "
            "two registers, of interleaved reads and writes on every block with a "
            "read side and of writes on uart_16550_main_wo; at SEP_IN at least %d AR were "
            "accepted before the first R of every group with reads and at least %d AW before "
            "the first B of every group; every read returned a value its own register held in "
            "that group, with reads of two registers told apart on %d blocks, and after every "
            "group each register read the last value written to it, a new one on %d blocks",
            self.blocks,
            self.least["pipe_ar"],
            self.least["pipe_aw"],
            self.pairs,
            self.driven_blocks,
        )
        cocotb.log.info(
            "GUARD-CPUIF-BITS-TOGGLED: on the %d blocks that take new values every driven bit "
            "was read as 0 and as 1",
            self.driven_blocks,
        )
        cocotb.log.info(
            "CHK-CPUIF-WRITE-SKEW: every block took a write with WVALID at SEP_IN at least "
            "%d clocks ahead of AWVALID, and cpu_ctrl and zeroer_ctrl also one with AWVALID "
            "at least %d clocks ahead of WVALID; each was answered, and the register read the "
            "value written on every block that takes new values",
            self.least["w_first"],
            self.least["aw_first"],
        )
        cocotb.log.info(
            "CHK-CPUIF-READY-BACKPRESSURE: every block answered %d outstanding writes "
            "with BREADY held low and, where it has a read side, %d outstanding reads with "
            "RREADY held low, %d clocks from the start of the group; on every block a B "
            "waited at least %d clocks with at least %d AW accepted before the first B was "
            "taken, and on every block with a read side an R at least %d clocks with at least "
            "%d AR before the first R; in the mixed groups of those blocks a B waited "
            "at least %d clocks and an R at least %d; every read returned a value its own "
            "register held in that group, each register read the last value written to it after "
            "the group, and every register was restored",
            _BP_DEPTH,
            _BP_DEPTH,
            _READY_HOLD,
            self.least["b_held"],
            self.least["b_accepted"],
            self.least["r_held"],
            self.least["r_accepted"],
            self.least["mix_b_held"],
            self.least["mix_r_held"],
        )
