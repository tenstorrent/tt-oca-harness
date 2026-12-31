# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A debugger ndmreset waits until the core is halted, for as long as a CPU access is in flight.

``hw/sys/sep/doc/cpu.adoc`` (Debug): a write of ``dmcontrol.ndmreset`` = 1 first
halts the core, and the core reset asserts when the core is halted, which occurs
only after the LSU and the IFU have no AXI access in progress. An abstract memory
command on the system bus also holds the core reset. The wait has no limit. A CPU
reset in the wait makes the debug module request the halt again. A write of
``dmactive`` = 0 or a ``dbg_rstb_i`` pulse clears a pending request without a core
reset, and the core then halts and stays halted. The core reset resets the LSU and
IFU AXI masters, while the SEP fabric behind them keeps its state.

The bench stages a boot ROM stub that jumps to a routine in the SEP SRAM
(``env/sep_rv32_asm``, written by backdoor). The routine sets ``mrac`` to the
SEP firmware start-up value with the outbound mailbox region neither cacheable
nor side-effect, so the core posts several 4-byte writes to the mailbox without
waiting for their responses. It opens the outbound filter window, stores marker
``BOOT`` to the mailbox and then, in a loop, stores an incrementing count to a
mailbox word, loads the ``BOOT`` word and stores the count to a second word.
Every run of the routine after a core reset stores ``BOOT`` again. The routine
also enables the machine software interrupt and PIC source ``EXT_SRC``. The
software interrupt handler stores ``BOOT`` to a third word and writes ``mcpc``
(PAUSE) with its largest count. The PIC handler stores the count to a fourth
word and returns, so a level on the source makes the core take it again and
again.

The leaf reads the core side of the reset on ``cpu_ndmreset_probe_o`` on every
``clk_i`` rising edge: ``core_rst_l``, ``dec_tlu_dbg_halted``, the debug-module
halt request to the core, the AW, W and B handshakes and the AR and R
handshakes of the LSU master, the AR and R handshakes of the IFU master, and
the IDs of each request and response. A write is in flight at the core from its
AW handshake to its B handshake, a read from its AR handshake to its last R
beat. It drives the core TAP through ``env/sep_jtag_dmi`` with
``dmi_core_enable_i`` = 1.

Leg Q (quiesce). The bench holds W READY of the outbound responder low
(``smn_outbound_ready_stall_i`` bit 1) until a count store is in flight at the
core, then writes ``dmcontrol`` = ``dmactive`` | ``ndmreset``. It keeps the
stall for ``Q_HOLD`` clocks after the DTM write strobe, reads ``dmstatus``,
releases the stall, waits for the core reset, writes ``dmcontrol`` =
``dmactive`` and waits for the restart.

Leg R (read quiesce). As leg Q, but the bench holds the B and R responses of
the outbound responder (``smn_outbound_resp_hold_i``) in place of W READY, until
a store and a load are in flight at the core.

Leg E (early clear). As leg Q, but the bench writes ``dmcontrol`` =
``dmactive`` right after the ``ndmreset`` write, reads ``dmstatus`` and then
releases the stall, so the stores that the core had in flight complete after
the debugger has released the reset.

Leg T (long wait). As leg E, but the bench holds the B and R responses of the
outbound responder, and releases them ``T_HOLD`` clocks after the ``ndmreset``
write strobe. ``ndmreset`` is 0 again before the long hold, so the leg grades the
pending request that the debug module keeps.

Leg W (CPU reset during the wait). As leg Q up to the ``ndmreset`` write; ``W_WAIT``
clocks after the strobe the bench asserts the CPU reset (``wdt_rst_ni`` = 0).
Once the core reset has asserted it releases the stall, waits until the
stores in flight have taken their B responses, releases ``wdt_rst_ni`` and
waits for the ``ndmreset`` core reset, then writes ``dmcontrol`` =
``dmactive`` and waits for the restart.

Leg W2 (request starts in reset). As leg W, but the bench times the
``wdt_rst_ni`` assertion so that the core reset asserts on the clock after the
DTM write strobe, the clock on which the debug module takes ``ndmreset`` = 1.
The debug module reads the core reset through a two-flop synchroniser, so the
request starts while the core is in reset. The timing uses the strobe latency
of the ``ndmreset`` write and the latency from ``wdt_rst_ni`` to
``core_rst_l`` measured in leg W, both counted from the same clock edge.

Leg H (haltreq with ndmreset). As leg Q, but one ``dmcontrol`` write sets
``dmactive`` | ``haltreq`` | ``ndmreset``; the bench releases the stall
``W_WAIT`` clocks after the write and waits for the core reset. It then writes
``dmcontrol`` = ``dmactive`` | ``haltreq``, which clears ``ndmreset`` and keeps the
halt request, waits for the core reset release and the halt, and reads
``dmstatus``. It writes ``dmactive`` | ``ndmreset`` to reset the halted core,
writes ``dmcontrol`` = ``dmactive`` and waits for the restart.

Legs MW and MR (abstract memory command). The debugger halts the core with
``haltreq``. The bench holds the B and R responses of the outbound responder, and
the debugger starts a 32-bit abstract memory write (MW) or read (MR) of the
mailbox. When its request is accepted on the debug-module system-bus port
(``pr_dbg_sb_*``), the debugger writes ``dmcontrol`` = ``dmactive`` |
``ndmreset``. The bench releases the responses after ``Q_HOLD`` clocks and waits
for the core reset.

Legs DA and DR (request cleared by a debug-module reset). As leg Q up to the
``ndmreset`` write; then the bench writes ``dmcontrol`` = 0 (leg DA) or drives
``dbg_rstb_i`` = 0 for ``DBG_PULSE`` clocks (leg DR), releases the stall,
watches the core for ``Q_HOLD`` clocks, writes ``dmcontrol`` = ``dmactive`` and
reads ``dmstatus``. It then writes ``dmactive`` | ``ndmreset`` to reset the
halted core, writes ``dmcontrol`` = 0 (leg DA) or ``dmactive`` (leg DR) and waits
for the restart. Leg DA writes ``dmactive`` after the reset release.

Legs SP, SM, SZ and SI (core state). The bench holds no response. It brings the
core into a state and then writes ``dmcontrol`` = ``dmactive`` | ``ndmreset``:
halted by the PMU halt request (SP), halted by the MPC halt request (SM), in
PAUSE (SZ), or in a run of fast interrupts (SI). Once the core reset has
asserted it drops the pin, writes ``dmcontrol`` = ``dmactive`` and waits for the
restart. These legs are guards: they also pass on a debug module that limits the
wait.

With ``+sep_ndm_forced_halt`` (testlist entry
``sep_cpu_ndmreset_quiesce_test_forced_halt_limit``) the test runs leg F only. It
pins a documented limit, not a wanted behaviour: the routine enables the forced
halt (``mfdht``) with a timeout of ``FORCED_CLKS`` clocks, the bench holds the B
and R responses and writes ``ndmreset``, and the core reset cuts the accesses.
The bench clears ``ndmreset``, pulses ``rst_ni`` with the accesses still open and
boots the core again. The leg needs its own run, because the routine enables the
forced halt at each boot and the cut accesses stay open until the SEP reset.

After each restart the debug-module system bus writes one word to the mailbox.

Checks:
  CHK-NDM-HOLD     : legs Q and R, ``core_rst_l`` stays 1 from the ``ndmreset``
                     write strobe to the release, while the access is in flight
                     at the core; ``dmstatus`` read in that window shows
                     ``allunavail`` and ``anyunavail`` 1;
                     ``dec_tlu_dbg_halted`` reads 0 on every clock of it.
  CHK-NDM-QUIESCE  : legs Q and R, after the release the core reset asserts
                     within ``FALL_BOUND`` clocks; at the clock it asserts no
                     write, LSU read or IFU read is in flight at the core,
                     ``dec_tlu_dbg_halted`` read 1 on an earlier clock after
                     the release, and no AW, W or AR VALID at the core fell
                     without its handshake in the leg.
  CHK-NDM-EARLY-CLEAR (leg E) and CHK-NDM-LONG-WAIT (leg T): ``dmstatus`` read
                     after the ``ndmreset`` clear shows ``allunavail`` and
                     ``anyunavail`` 1; the core reset does not fall before the
                     release of the stall or hold, ``dec_tlu_dbg_halted`` reads
                     0 on every clock from the strobe to the release, and the
                     core reset falls after the core halted, within
                     ``FALL_BOUND`` clocks of the release, with nothing in
                     flight at the core and no VALID dropped.
  CHK-NDM-CPU-RESET: legs W and W2, after the CPU reset releases the core
                     halts, and the ``ndmreset`` core reset asserts after the
                     halt, within ``FALL_BOUND`` clocks of the release. From
                     the release to the halt no instruction retires (CPU trace
                     port); from the release to the ``ndmreset`` core reset the
                     core issues no AW and drops no VALID, and at that reset
                     nothing is in flight at the core
                     (``hw/sys/sep/doc/cpu.adoc:367-383``: the debug module
                     requests the halt again when the core leaves the CPU
                     reset; RISC-V External Debug Support 0.13.2, section
                     4.5: a hart whose halt signal is asserted when it comes
                     out of reset enters Debug Mode before executing any
                     instructions, so it retires none and issues no store).
                     Control: CTRL-NDM-TRACE-LIVE.
  CHK-NDM-HALTREQ  : leg H, ``core_rst_l`` stays 1 from the write strobe to the
                     stall release, then falls within ``FALL_BOUND`` clocks,
                     after ``dec_tlu_dbg_halted`` read 1, with nothing in
                     flight at the core and no VALID dropped. After the write
                     of ``dmactive`` | ``haltreq`` the core reset releases
                     within ``RISE_BOUND`` clocks, ``dec_tlu_dbg_halted``
                     reads 1 within ``FALL_BOUND`` clocks of the release, no
                     instruction retires from the release to the halt (CPU
                     trace port), the core makes no AW handshake after the
                     release, and ``dmstatus`` then reads ``allhalted`` and ``anyhalted`` 1
                     and ``allunavail`` and ``anyunavail`` 0
                     (``hw/sys/sep/doc/cpu.adoc:363-365``; RISC-V External
                     Debug Support 0.13.2, section 3.2: a hart that comes out
                     of reset with ``haltreq`` set immediately enters Debug
                     Mode). Control: CTRL-NDM-TRACE-LIVE.
  CHK-NDM-ABMEM    : legs MW and MR, the core reset does not fall before the
                     release and falls within ``FALL_BOUND`` clocks of it, with
                     nothing in flight at the debug-module system-bus port or
                     at the core; the core reads halted on every clock from the
                     strobe to the reset, no VALID of that port or of the core
                     fell without its handshake, and ``dmstatus`` read in the
                     wait shows ``allunavail`` and ``anyunavail`` 1. After the
                     reset ``abstractcs`` reads ``busy`` 0 and ``cmderr`` 0,
                     and the mailbox has the written word (MW) or ``data0`` has
                     the read data (MR).
  CHK-NDM-STATE    : legs SP, SM, SZ and SI, the core reset asserts within
                     ``FALL_BOUND`` clocks of the ``ndmreset`` write strobe,
                     after ``dec_tlu_dbg_halted`` read 1, with nothing in
                     flight at the core and no VALID dropped.
  CHK-NDM-HALT-PULSE: legs Q, R, E, T, MW, MR, DA, DR, SP, SM, SZ and SI, one halt
                     request (rising edge of the debug-module halt request)
                     from the ``ndmreset`` write strobe to the core reset (to
                     the end of the watch in legs DA and DR); leg W, one from
                     the strobe to the CPU reset, none while the CPU reset
                     holds the core and one from the CPU reset release to the
                     ``ndmreset`` core reset; leg W2, at most
                     one before and one after the CPU reset release. The
                     width of each request and the requests of leg H are
                     logged (INFO-NDM-HALT-PULSE).
  CHK-NDM-DM-CLEAR : legs DA and DR, the core reset does not fall from the
                     ``ndmreset`` write to the end of the watch; the core does
                     not halt before the stall release, halts after it with
                     nothing in flight, stays halted with no instruction
                     retired and no VALID dropped, and ``dmstatus`` reads
                     ``allhalted`` and ``anyhalted`` 1 and ``allunavail`` and
                     ``anyunavail`` 0. Control: CTRL-NDM-TRACE-LIVE.
  CHK-NDM-RESTART  : in each leg, after the ``ndmreset`` clear the core reset
                     releases and the routine stores ``BOOT`` and a count. In
                     leg DA, where ``dmactive`` = 0 is the clear, the release
                     comes as many clocks after the write strobe as in leg Q,
                     so the core reset ends on a clock and not at once.
  CHK-NDM-HAVERESET: in each leg, ``dmstatus.allhavereset`` and
                     ``anyhavereset`` read 1 after the restart and 0 after a
                     ``dmcontrol`` write with ``ackhavereset`` = 1, and
                     ``allrunning`` reads 1 after the restart (RISC-V External
                     Debug Support 0.13.2, ``dmstatus``, ``dmcontrol``). In
                     legs Q and R both bits read 0 in the ``dmstatus`` read of
                     CHK-NDM-HOLD, and 1 with ``allunavail`` and ``anyunavail``
                     1 while the ``ndmreset`` core reset is asserted.
  CHK-NDM-SBA      : in each leg, after the restart a debug-module system-bus
                     write of a drawn word to the mailbox returns ``sberror``
                     0, and the mailbox records that word at its offset.
  CHK-NDM-NO-STALE : in each leg, from the core reset release to the end of
                     the leg, every B response, LSU R response and IFU R
                     response at the core answers a request of the same ID
                     that the core issued after the release and that has no
                     response yet.
  CHK-NDM-BALANCE  : after the last leg, within ``DRAIN_BOUND`` clocks, the
                     outbound port shows as many W beats and B responses as AW
                     handshakes, and as many last R beats as AR handshakes, on
                     one clock, so no access is left open.
  CHK-NDM-FORCED-HALT-LIMIT: leg F, with the responses held the core reads
                     halted and its reset asserts, from ``FORCED_CLKS`` to
                     ``FORCED_CLKS`` + ``FALL_BOUND`` clocks after the
                     ``ndmreset`` strobe, with a store and a load in flight at
                     the core.
  CHK-NDM-SEP-RESET: leg F, after the ``rst_ni`` pulse the routine boots, a
                     debug-module system-bus write reaches the mailbox with
                     ``sberror`` 0, the core takes no response of a request it
                     did not issue, and the outbound counts since the pulse
                     balance as in CHK-NDM-BALANCE.
Control: CTRL-NDM-INFLIGHT (in each leg except the core state legs a store, and
in legs R, T and F also a load, is in flight at the core when ``ndmreset`` is
written, and in leg Q its W is not accepted by the outbound responder; in legs MW
and MR only the access of the command is in flight);
CTRL-NDM-TRACE-LIVE (in each leg the CPU trace port shows at least one retirement
between the last core reset release and the ``ndmreset`` write, so a zero retire
count comes from a live port);
CTRL-NDM-DRAINED (before each leg sets its stall or hold, the core has no write
in flight within ``INFLIGHT_BOUND`` clocks); CTRL-NDM-HAVERESET-ACK
(``allhavereset`` reads 0 after the acknowledge before leg Q);
CTRL-NDM-CPU-RESET-WAIT (leg W: the CPU reset asserts the core reset after the
``ndmreset`` strobe, with no core reset and no halt between them);
CTRL-NDM-WINDOW (leg W2: the core reset asserts on the clock after the strobe);
CTRL-NDM-STATE (legs SP, SM and SZ: the core retires no instruction and has
nothing in flight for ``QUIET`` clocks and up to the strobe, with
``dec_tlu_dbg_halted`` 1 only in leg SM, and in leg SZ the PAUSE handler ran;
leg SI: the PIC handler ran again and again up to the strobe);
CTRL-NDM-DM-CLEAR-RESET (legs H, DA and DR: an ``ndmreset`` of the halted core
resets it within ``FALL_BOUND`` clocks); CTRL-NDM-FORCED-OPEN (leg F: the outbound
port has more AW than B handshakes and more AR than last R beats at the ``rst_ni``
pulse).

cpu run mode (real core), real fuse sense of the +sep_efuse_preload image, which
must permit SEP core debug: otherwise the core debug TAP stays in reset and the
DTM cannot reach the debug module. Verilator and VCS.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_fabric_tap import SepFabricTap
from env.sep_jtag_dmi import (
    ABSTRACTCS_BUSY,
    ABSTRACTCS_CMDERR_MASK,
    COMMAND_ACCESS_MEMORY_32,
    COMMAND_WRITE,
    DM_ABSTRACTCS,
    DM_COMMAND,
    DM_DATA0,
    DM_DATA1,
    DM_DMCONTROL,
    DM_DMSTATUS,
    DMCONTROL_DMACTIVE,
    DMCONTROL_HALTREQ,
    DMCONTROL_NDMRESET,
    DmiError,
    SepJtagDmi,
)
from env.sep_mbx_words import SepMbxWords
from env.sep_mem_backdoor import sram_array, sram_ecc_word, wait_sram_init_done
from env.sep_rom_image import rom_word_with_parity
from env.sep_rv32_asm import (
    CSR_MTVEC,
    FENCE,
    GP,
    MRET,
    S0,
    T0,
    T1,
    T2,
    ZERO,
    Asm,
    addi,
    csrw,
    jalr,
    li,
    lw,
    sw,
)
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock, sym

TEST = "sep_cpu_ndmreset_quiesce_test"

ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
FW_BASE = SRAM_BASE + 0x400

_CPU_CTRL = RegBlock("SEP_CPU_CTRL")
_OUTF = RegBlock("OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_")
MBX = _CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR") & _CPU_CTRL.mask("SMU_GLOBAL_BASE_ADDR")
FILTER_CFG_OPEN = (
    _OUTF.field_mask("FILTER_CONFIG", "read_allowed")
    | _OUTF.field_mask("FILTER_CONFIG", "write_allowed")
    | _OUTF.field_mask("FILTER_CONFIG", "entry_enabled")
    | _OUTF.field_mask("FILTER_CONFIG", "allow_ns")
    | _OUTF.field_mask("FILTER_CONFIG", "allow_burst")
    | (_OUTF.reset("FILTER_CONFIG") & _OUTF.field_mask("FILTER_CONFIG", "data_bus_width"))
)
# VeeR EL2 mrac as hw/sys/sep/dv/fw/startup/crt0.s writes it (every region side-effect
# except region 12: ICCM, DCCM, PIC), with region 8, the outbound mailbox, neither
# cacheable nor side-effect, so the core posts mailbox stores.
CSR_MRAC = 0x7C0
MRAC = 0xA8AA_AAAA & ~(0b11 << (2 * (MBX >> 28)))

OFF_BOOT = 0x10
OFF_CNT = 0x18
OFF_CNT2 = 0x28
OFF_SBA = 0x20
OFF_PAUSE = 0x30
OFF_EXT = 0x38
BOOT = 0xB007_4D4B

CSR_MSTATUS, CSR_MIE, CSR_MCPC, CSR_MFDHT, CSR_MEIVT = 0x300, 0x304, 0x7C2, 0x7CE, 0xBC8
MSTATUS_MIE = 1 << 3
MIE_MSIE_MEIE = (1 << 3) | (1 << 11)
EXT_SRC = 44  # PIC source of sep_ext_interrupts_i bit 0
VECTORS = sym("SEP_DCCM_MEM_BASE_ADDR")  # meivt table

# Core state legs: the pin that brings the core into the state, dec_tlu_dbg_halted in it.
STATES = {
    "SP": ("tb_cpu_halt_req", 0),
    "SM": ("tb_mpc_debug_halt_req", 1),
    "SZ": ("soft_int_i", 0),
    "SI": ("sep_ext_interrupts_i", 0),
}

# dmi_req_probe_o: bit 8 dmi_en, bit 7 dmi_wr_en, bits 6:0 dmi_addr; the DTM write
# strobe to dmcontrol (DMI 0x10).
DTM_DMCONTROL_WR = (1 << 8) | (1 << 7) | 0x10
DMCONTROL_ACKHAVERESET = 1 << 28
DMSTATUS_ALLHAVERESET = 1 << 19
DMSTATUS_ANYHAVERESET = 1 << 18
DMSTATUS_ALLUNAVAIL = 1 << 13
DMSTATUS_ANYUNAVAIL = 1 << 12
DMSTATUS_ALLRUNNING = 1 << 11
DMSTATUS_ALLHALTED = 1 << 9
DMSTATUS_ANYHALTED = 1 << 8
UNAVAIL = DMSTATUS_ALLUNAVAIL | DMSTATUS_ANYUNAVAIL
HAVERESET = DMSTATUS_ALLHAVERESET | DMSTATUS_ANYHAVERESET
HALTED = DMSTATUS_ALLHALTED | DMSTATUS_ANYHALTED

# cpu_ndmreset_probe_o bits.
P_CORE_RST_L, P_HALTED, P_AWV, P_AWR, P_WV, P_WR, P_BV = 6, 5, 4, 3, 2, 1, 0
P_HALTREQ = 7
P_LARV, P_LARR, P_LRV, P_LRL = 8, 9, 10, 11
P_IARV, P_IARR, P_IRV, P_IRL = 12, 13, 14, 15
P_AWID, P_BID, P_LARID, P_LRID, P_IARID, P_IRID = 16, 19, 22, 25, 28, 31
N_IDS = 8
# VALID / READY bit pairs whose VALID must not fall before its handshake.
VALID_READY = {
    "aw": (P_AWV, P_AWR),
    "w": (P_WV, P_WR),
    "ar": (P_LARV, P_LARR),
    "ifu_ar": (P_IARV, P_IARR),
}
NOTHING_IN_FLIGHT = (0, 0, 0, 0, 0)

# Legs MW and MR: the abstract memory command, and the accesses (writes, reads) that it
# opens on the debug-module system-bus port (tap PR-DBG-SB).
ABMEM = {
    "MW": (COMMAND_ACCESS_MEMORY_32 | COMMAND_WRITE, (1, 0)),
    "MR": (COMMAND_ACCESS_MEMORY_32, (0, 1)),
}

# Leg F: mfdht = enable (bit 0) and the exponent of the timeout in clocks (bits 5:1).
FORCED_EXP = 8
FORCED_CLKS = 1 << FORCED_EXP
MFDHT = 1 | (FORCED_EXP << 1)

# Environment choices (logged).
BOOT_BOUND = 200_000  # clk_i cycles from a reset release to the BOOT record
CNT_BOUND = 20_000  # clk_i cycles for the next count record
INFLIGHT_BOUND = 20_000  # clk_i cycles for a store to be in flight at the core
INFLIGHT_SETTLE = 64  # clk_i cycles of the stall before ndmreset is written
Q_HOLD = 4_000  # clk_i cycles of the stall after the ndmreset write strobe
FALL_BOUND = 256  # clk_i cycles from the stall release to the core reset or the halt
T_HOLD = 70_000  # clk_i cycles of the hold after the ndmreset write strobe (leg T)
RISE_BOUND = 20_000  # clk_i cycles from the ndmreset clear strobe to the reset release
DRAIN_BOUND = 4_000  # clk_i cycles for the held B responses to reach the core
W_WAIT = 256  # clk_i cycles from the ndmreset write strobe to the CPU reset (leg W)
CPU_FALL_BOUND = 64  # clk_i cycles from wdt_rst_ni = 0 to the core reset
WDT_HOLD = 20  # clk_i cycles of wdt_rst_ni = 0 after the stores in flight drain
DBG_PULSE = 8  # clk_i cycles of dbg_rstb_i = 0 (leg DR)
QUIET = 512  # clk_i cycles without a retired instruction (legs SP, SM and SZ)
SBA_BOUND = 20_000  # clk_i cycles for the system-bus word to reach the mailbox
TCK_NS = 40
# Allowed numbers of halt requests in one window of CHK-NDM-HALT-PULSE.
NONE, ONE, AT_MOST_ONE = range(1), range(1, 2), range(2)


@dataclass
class _Core:
    """Core-side counts of the LSU and IFU channels, the reset, the halt and the halt request."""

    aw: int = 0
    w: int = 0
    b: int = 0
    lar: int = 0
    lr: int = 0
    iar: int = 0
    ir: int = 0
    prev: dict[int, int] = field(default_factory=dict)
    prev_rst: int = 0
    prev_halted: int = 0
    prev_hr: int = 0
    drops: list[tuple[int, str]] = field(default_factory=list)
    falls: list[int] = field(default_factory=list)
    rises: list[int] = field(default_factory=list)
    halted: list[int] = field(default_factory=list)
    halt_rises: list[int] = field(default_factory=list)
    retired: list[int] = field(default_factory=list)
    inflight_at_fall: list[tuple[int, ...]] = field(default_factory=list)
    inflight_at_halt: list[tuple[int, ...]] = field(default_factory=list)
    # Handshakes and last VALID and READY of the debug-module system-bus port, legs MW and MR.
    dbg: Counter = field(default_factory=Counter)
    dbg_prev: dict[str, tuple[int, int]] = field(default_factory=dict)
    dbg_open_at_fall: list[tuple[int, int]] = field(default_factory=list)
    # Rising edges of the debug-module halt request and the clocks each stayed high.
    hr_rises: list[int] = field(default_factory=list)
    hr_widths: list[int] = field(default_factory=list)
    # From the last reset release: AW handshakes, and per ID the writes, LSU reads and
    # IFU reads issued and not yet answered. A response with no such request of its ID
    # is stale: (clk, channel, id).
    aw_since: int = 0
    open_ids: dict[str, list[int]] = field(default_factory=dict)
    stale: list[tuple[int, str, int]] = field(default_factory=list)

    def inflight(self) -> int:
        return self.aw - self.b

    def snap(self) -> tuple[int, ...]:
        """(AW without W, W without B, writes, LSU reads, IFU reads) in flight."""
        return (
            self.aw - self.w,
            self.w - self.b,
            self.aw - self.b,
            self.lar - self.lr,
            self.iar - self.ir,
        )

    def dbg_open(self) -> tuple[int, int]:
        """(writes, reads) in flight at the debug-module system-bus port."""
        return max(self.dbg["aw"], self.dbg["w"]) - self.dbg["b"], self.dbg["ar"] - self.dbg["r"]

    def release(self) -> None:
        self.aw_since = 0
        self.open_ids = {ch: [0] * N_IDS for ch in ("b", "r", "ifu_r")}

    def request(self, ch: str, ident: int) -> None:
        if self.open_ids:
            self.open_ids[ch][ident] += 1

    def response(self, clk: int, ch: str, ident: int) -> None:
        if self.open_ids[ch][ident]:
            self.open_ids[ch][ident] -= 1
        else:
            self.stale.append((clk, ch, ident))


@pyuvm.test()
class sep_cpu_ndmreset_quiesce_test(sep_base_test):
    """ndmreset with a CPU access in flight: halt, then reset, with no limit on the wait."""

    build_env = False
    required_evidence = (
        "CHK-NDM-HOLD",
        "CHK-NDM-QUIESCE",
        "CHK-NDM-EARLY-CLEAR",
        "CHK-NDM-LONG-WAIT",
        "CHK-NDM-CPU-RESET",
        "CHK-NDM-HALTREQ",
        "CHK-NDM-ABMEM",
        "CHK-NDM-STATE",
        "CHK-NDM-HALT-PULSE",
        "CHK-NDM-DM-CLEAR",
        "CHK-NDM-RESTART",
        "CHK-NDM-HAVERESET",
        "CHK-NDM-SBA",
        "CHK-NDM-NO-STALE",
        "CHK-NDM-BALANCE",
    )
    forced_halt_evidence = ("CHK-NDM-FORCED-HALT-LIMIT", "CHK-NDM-SEP-RESET")

    def _grade(self, chk: str, ok: bool, text: str) -> None:
        if ok:
            self.logger.info("%s PASS: seed=%d %s", chk, self.seed, text)
            self.n_checks += 1
        else:
            self.logger.error("%s FAIL: seed=%d %s", chk, self.seed, text)
            self.failures.append(f"{chk}: {text}")

    def _ctrl(self, name: str, ok: bool, text: str) -> None:
        if not ok:
            msg = f"CTRL-MISSING {name}: seed={self.seed} {text}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("%s seen: seed=%d %s", name, self.seed, text)

    # ---------------------------------------------------------------- images
    @staticmethod
    def _code(forced_halt: bool) -> Asm:
        a = Asm(FW_BASE)
        a.li(T0, MRAC).op(csrw(CSR_MRAC, T0))
        if forced_halt:
            a.li(T0, MFDHT).op(csrw(CSR_MFDHT, T0))
        a.li(GP, MBX)
        for reg, val in (
            ("START_ADDR", MBX),
            ("END_ADDR", MBX + 0xFF),
            ("FILTER_CONFIG", FILTER_CFG_OPEN),
        ):
            a.li(T1, _OUTF.addr(reg)).li(T2, val & 0xFFFF_FFFF).op(sw(T2, T1, 0))
            a.li(T2, val >> 32).op(sw(T2, T1, 4))
        a.li(T1, VECTORS).op(csrw(CSR_MEIVT, T1)).la(T2, "ext").op(sw(T2, T1, 4 * EXT_SRC))
        for reg in ("MEIPL", "MEIE"):
            a.li(T1, sym(f"PIC_{reg}_{EXT_SRC}__REG_ADDR")).li(T2, 1).op(sw(T2, T1, 0))
        a.la(T1, "pause").op(csrw(CSR_MTVEC, T1))
        a.li(T1, MIE_MSIE_MEIE).op(csrw(CSR_MIE, T1))
        a.op(FENCE).li(T2, BOOT).op(sw(T2, GP, OFF_BOOT), FENCE, addi(S0, ZERO, 0))
        a.li(T1, MSTATUS_MIE).op(csrw(CSR_MSTATUS, T1))
        a.label("loop").op(addi(S0, S0, 1), sw(S0, GP, OFF_CNT), lw(T1, GP, OFF_BOOT))
        a.op(sw(S0, GP, OFF_CNT2)).j("loop")
        a.label("pause").op(sw(T2, GP, OFF_PAUSE), FENCE).li(T2, 0xFFFF_FFFF)
        a.op(csrw(CSR_MCPC, T2)).label("spin").j("spin")
        a.label("ext").op(sw(S0, GP, OFF_EXT), MRET)
        return a

    def _stage_rom(self) -> None:
        stub = li(T0, FW_BASE) + [jalr(ZERO, T0, 0)]
        rom = cocotb.top.u_dut.u_sep_ip_integration.u_sep_boot_rom.mem
        words = stub + [addi(ZERO, ZERO, 0)] * (len(stub) % 2)
        for i in range(0, len(words), 2):
            rom[(i * 4) // 8].value = rom_word_with_parity(words[i] | (words[i + 1] << 32))

    async def _stage_sram(self) -> None:
        await wait_sram_init_done()
        image = self._code(self.forced_halt).to_bytes()
        image += bytes(-len(image) % 8)
        sram = sram_array()
        for i in range(0, len(image), 8):
            sram[(FW_BASE - SRAM_BASE + i) // 8].value = sram_ecc_word(
                int.from_bytes(image[i : i + 8], "little")
            )

    # ---------------------------------------------------------------- sampler
    async def _sampler(self) -> None:
        dut = cocotb.top
        while not self._stop:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            self.clk += 1
            if self.rd(dut.rst_ni, allow_unknown=True) == 0:
                continue
            p = self.rd(dut.cpu_ndmreset_probe_o)
            self._sample(p, self.rd(dut.cpu_trace_valid_o), self.rd(dut.dmi_req_probe_o))
            if self.leg in ABMEM:
                self._sample_dbg_port()

    def _sample_dbg_port(self) -> None:
        c = self.core
        for ch in ("aw", "w", "ar", "b", "r"):
            valid, ready = (
                self.rd(getattr(cocotb.top, f"pr_dbg_sb_{ch}{sig}_o")) for sig in ("valid", "ready")
            )
            if c.dbg_prev.get(ch) == (1, 0) and not valid:
                c.drops.append((self.clk, f"dbg_{ch}"))
            c.dbg_prev[ch] = (valid, ready)
            c.dbg[ch] += valid & ready

    def _sample(self, p: int, retired: int, dmi_req: int) -> None:
        c = self.core
        clk = self.clk

        def bit(n: int) -> int:
            return (p >> n) & 1

        def ident(n: int) -> int:
            return (p >> n) & (N_IDS - 1)

        rst, halted, hr = bit(P_CORE_RST_L), bit(P_HALTED), bit(P_HALTREQ)
        for name, (vb, rb) in VALID_READY.items():
            if c.prev.get(vb) and not c.prev.get(rb) and not bit(vb):
                c.drops.append((clk, name))
            c.prev[vb], c.prev[rb] = bit(vb), bit(rb)
        if hr and not c.prev_hr:
            c.hr_rises.append(clk)
            c.hr_widths.append(0)
        if hr:
            c.hr_widths[-1] += 1
        if c.prev_rst and not rst:
            c.falls.append(clk)
            c.inflight_at_fall.append(c.snap())
            c.dbg_open_at_fall.append(c.dbg_open())
        if not c.prev_rst and rst:
            c.rises.append(clk)
            c.release()
        if halted:
            c.halted.append(clk)
            if not c.prev_halted:
                c.halt_rises.append(clk)
                c.inflight_at_halt.append(c.snap())
        if retired:
            c.retired.append(clk)
        if bit(P_AWV) and bit(P_AWR):
            c.aw += 1
            if rst:
                c.aw_since += 1
                c.request("b", ident(P_AWID))
        if bit(P_WV) and bit(P_WR):
            c.w += 1
        if bit(P_BV):
            c.b += 1
            if rst and c.open_ids:
                c.response(clk, "b", ident(P_BID))
        if bit(P_LARV) and bit(P_LARR):
            c.lar += 1
            if rst:
                c.request("r", ident(P_LARID))
        if bit(P_LRV) and bit(P_LRL):
            c.lr += 1
            if rst and c.open_ids:
                c.response(clk, "r", ident(P_LRID))
        if bit(P_IARV) and bit(P_IARR):
            c.iar += 1
            if rst:
                c.request("ifu_r", ident(P_IARID))
        if bit(P_IRV) and bit(P_IRL):
            c.ir += 1
            if rst and c.open_ids:
                c.response(clk, "ifu_r", ident(P_IRID))
        c.prev_rst, c.prev_halted, c.prev_hr = rst, halted, hr
        if dmi_req == DTM_DMCONTROL_WR:
            self.strobes.append(clk)

    async def _clocks_until(self, cond, bound: int) -> bool:
        """Sample ``cond`` after each ``clk_i`` edge; return on the next edge, so a write lands there."""
        ok = cond()
        for _ in range(bound):
            if ok:
                break
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            ok = cond()
        await RisingEdge(cocotb.top.clk_i)
        return ok

    # ---------------------------------------------------------------- steps
    async def _dmcontrol(self, value: int) -> int:
        """Write ``dmcontrol``; return the clock of its DTM write strobe (or -1)."""
        n = len(self.strobes)
        await self.dmi.dmi_write(DM_DMCONTROL, value)
        await RisingEdge(cocotb.top.clk_i)
        return self.strobes[n] if len(self.strobes) > n else -1

    async def _boot(self, mark: int, what: str) -> bool:
        """BOOT and then a count record after ``mark``."""
        ok = await self._clocks_until(
            lambda: self.mbx.find(OFF_BOOT, after=mark, val=BOOT) is not None, BOOT_BOUND
        )
        if not ok:
            self.logger.error("%s: no BOOT record within %d clk_i cycles", what, BOOT_BOUND)
            return False
        boot = self.mbx.find(OFF_BOOT, after=mark, val=BOOT)
        return await self._clocks_until(
            lambda: self.mbx.find(OFF_CNT, after=boot.seq + 1) is not None, CNT_BOUND
        )

    async def _drained(self) -> None:
        """Fail the leaf unless the core drains its writes within the bound."""
        ok = await self._clocks_until(lambda: self.core.inflight() == 0, INFLIGHT_BOUND)
        self._ctrl(
            "CTRL-NDM-DRAINED",
            ok,
            f"leg={self.leg} inflight={self.core.inflight()} bound={INFLIGHT_BOUND}",
        )

    async def _in_flight(self, reads: bool = False) -> tuple[int, ...]:
        """Wait until a store (and with ``reads`` an LSU load) is in flight at the core."""
        c = self.core
        if reads:
            ok = await self._clocks_until(lambda: c.inflight() > 0 and c.lar > c.lr, INFLIGHT_BOUND)
        else:
            ok = await self._clocks_until(lambda: c.inflight() > 0, INFLIGHT_BOUND)
        await ClockCycles(cocotb.top.clk_i, INFLIGHT_SETTLE)
        await ReadOnly()
        snap = c.snap()
        self._ctrl(
            "CTRL-NDM-INFLIGHT",
            ok and snap[2] > 0 and (snap[3] > 0 or not reads),
            f"leg={self.leg} core aw_no_w={snap[0]} w_no_b={snap[1]} writes={snap[2]} "
            f"lsu_reads={snap[3]} ifu_reads={snap[4]}",
        )
        self._trace_live()
        await RisingEdge(cocotb.top.clk_i)
        return snap

    def _trace_live(self) -> None:
        """Fail the leaf unless an instruction retired since the last core reset release."""
        c = self.core
        retired = len([t for t in c.retired if t >= c.rises[-1]])
        self._ctrl(
            "CTRL-NDM-TRACE-LIVE",
            retired > 0,
            f"leg={self.leg} retired_since_release={retired}",
        )

    async def _reset_halted(self, label: str) -> None:
        """Write ``ndmreset`` with the core halted; fail the leaf unless the core reset falls."""
        c = self.core
        n_fall = len(c.falls)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        fell = await self._clocks_until(lambda: len(c.falls) > n_fall, FALL_BOUND)
        self._ctrl(
            "CTRL-NDM-DM-CLEAR-RESET",
            fell,
            f"leg={label} ndmreset of the halted core: set_strobe_clk={set_clk} "
            f"core_rst_fall_clk={c.falls[n_fall] if fell else None}",
        )

    def _drops(self, lo: int, hi: int) -> list[tuple[int, str]]:
        return [d for d in self.core.drops if lo <= d[0] <= hi]

    def _halt_pulses(self, label: str, windows: list[tuple[str, int, int, range]]) -> None:
        """Grade the number of halt requests in each window against its allowed counts."""
        c = self.core
        ok, parts = True, []
        for name, lo, hi, allowed in windows:
            got = [t for t in c.hr_rises if lo <= t < hi]
            ok = ok and len(got) in allowed
            rel = "==" if len(allowed) == 1 else "<="
            parts.append(f"{name}[{lo},{hi})={got[:4]}{rel}{allowed[-1]}")
        self._grade("CHK-NDM-HALT-PULSE", ok, f"leg={label} halt_requests " + " ".join(parts))
        self._log_pulse_width(label, windows[0][1], windows[-1][2])

    def _log_pulse_width(self, label: str, lo: int, hi: int) -> None:
        c = self.core
        pulses = [(t, w) for t, w in zip(c.hr_rises, c.hr_widths) if lo <= t < hi]
        self.logger.info(
            "INFO-NDM-HALT-PULSE leg=%s halt_request(rise_clk, high_clocks)=%s (logged; no spec "
            "states the width of the halt request or how a haltreq written with ndmreset "
            "combines with it)",
            label,
            pulses[:6],
        )

    async def _havereset(self, label: str) -> None:
        st = await self.dmi.dmi_read(DM_DMSTATUS)
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE | DMCONTROL_ACKHAVERESET)
        ack = await self.dmi.dmi_read(DM_DMSTATUS)
        self._grade(
            "CHK-NDM-HAVERESET",
            st & HAVERESET == HAVERESET and st & DMSTATUS_ALLRUNNING and not ack & HAVERESET,
            f"leg={label} dmstatus_after_restart=0x{st:08x} after_ack=0x{ack:08x} "
            "expect havereset=1/1 allrunning=1 then havereset=0/0",
        )

    async def _sba_word(self) -> tuple[bool, str]:
        """Write a drawn word to the mailbox with the debug-module system bus."""
        val = self.rng.randrange(1 << 32)
        mark = self.mbx.mark()
        try:
            err = await self.dmi.sba_write(MBX + OFF_SBA, val, size=4)
        except DmiError as exc:
            err = f"dmi_error({exc})"
        got = await self._clocks_until(
            lambda: self.mbx.find(OFF_SBA, after=mark, val=val) is not None, SBA_BOUND
        )
        return err == 0 and got, (
            f"addr=0x{MBX + OFF_SBA:08x} data=0x{val:08x} sberror={err} mailbox_record={int(got)}"
        )

    def _outbound(self, out: int = 0, rsp: int = 0) -> tuple[int, ...]:
        """(AW, W, B, AR, last R) handshakes of the outbound port since the marks."""
        return (
            self.out.count(out, "aw"),
            self.out.count(out, "w"),
            self.rsp.count(rsp, "b"),
            self.out.count(out, "ar"),
            sum(1 for b in self.rsp.since(rsp, "r") if b.fields.get("last")),
        )

    async def _balance(self, out: int = 0, rsp: int = 0) -> tuple[bool, str]:
        """Wait for a clock with no access open on the outbound port."""

        def balanced() -> bool:
            n = self._outbound(out, rsp)
            return n[0] == n[1] == n[2] and n[3] == n[4]

        ok = await self._clocks_until(balanced, DRAIN_BOUND)
        n = self._outbound(out, rsp)
        return ok and n[3] > 0, (
            f"outbound aw={n[0]} w={n[1]} b={n[2]} ar={n[3]} r_last={n[4]} expect aw=w=b and "
            f"ar=r_last>0 on one clock within {DRAIN_BOUND} clk_i cycles"
        )

    async def _restart_and_sba(
        self, label: str, mark: int, after_clear=None, clear: int = DMCONTROL_DMACTIVE
    ) -> None:
        """Clear ndmreset; grade the restart, havereset, the system-bus write and stale responses."""
        c = self.core
        n_rise = len(c.rises)
        clr = await self._dmcontrol(clear)
        if after_clear:
            await after_clear()
        rose = await self._clocks_until(lambda: len(c.rises) > n_rise, RISE_BOUND)
        self.release_clks[label] = c.rises[-1] - clr if rose else None
        on_clock = label != "DA" or self.release_clks["DA"] == self.release_clks["Q"]
        if clear != DMCONTROL_DMACTIVE:
            await self._dmcontrol(DMCONTROL_DMACTIVE)
        booted = rose and await self._boot(mark, f"leg {label} restart")
        self._grade(
            "CHK-NDM-RESTART",
            booted and on_clock,
            f"leg={label} clear=0x{clear:x} clear_strobe_clk={clr} reset_release_clk="
            f"{c.rises[-1] if rose else 'none'} boot_and_count={int(booted)} "
            f"release_clks={self.release_clks[label]} leg_q_release_clks={self.release_clks['Q']}",
        )
        await self._havereset(label)
        ok, text = await self._sba_word()
        self._grade("CHK-NDM-SBA", ok, f"leg={label} {text}")
        await ReadOnly()
        stale = [s for s in c.stale if rose and s[0] >= c.rises[-1]]
        self._grade(
            "CHK-NDM-NO-STALE",
            rose and not stale,
            f"leg={label} since_release aw={c.aw_since} open(b,r,ifu_r)="
            f"{[sum(v) for v in c.open_ids.values()]} stale(clk,ch,id)={stale[:4]}",
        )
        await RisingEdge(cocotb.top.clk_i)

    async def _leg_quiesce(self, label: str) -> None:
        """Leg Q holds W READY, leg R the B and R responses; ndmreset stays 1."""
        dut = cocotb.top
        c = self.core
        self.leg = label
        reads = label == "R"
        leg_clk = self.clk
        await self._drained()
        out_mark = self.out.mark()
        if reads:
            dut.smn_outbound_resp_hold_i.value = 1
        else:
            dut.smn_outbound_ready_stall_i.value = 0b010
        await self._in_flight(reads=reads)
        if not reads:
            n_aw, n_w = self.out.count(0, "aw"), self.out.count(0, "w")
            self._ctrl(
                "CTRL-NDM-INFLIGHT",
                n_aw > n_w,
                f"leg=Q outbound aw={n_aw} w={n_w} since_stall aw={self.out.count(out_mark, 'aw')} "
                "(W READY held)",
            )
        mark = self.mbx.mark()
        n_fall = len(c.falls)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        await self._clocks_until(lambda: self.clk >= set_clk + Q_HOLD, Q_HOLD + 1)
        st = await self.dmi.dmi_read(DM_DMSTATUS)
        await RisingEdge(dut.clk_i)
        release_clk = self.clk
        held_falls = c.falls[n_fall:]
        held_halts = [t for t in c.halted if set_clk <= t < release_clk]
        self._grade(
            "CHK-NDM-HOLD",
            set_clk > 0 and not held_falls and not held_halts and st & UNAVAIL == UNAVAIL,
            f"leg={label} set_strobe_clk={set_clk} release_clk={release_clk} hold_clk="
            f"{release_clk - set_clk} core_rst_falls_in_hold={held_falls[:4]} "
            f"halted_clks_in_hold={len(held_halts)} in_flight_at_release={c.snap()} "
            f"dmstatus=0x{st:08x} expect falls=[] halted=0 unavail=1/1",
        )
        dut.smn_outbound_ready_stall_i.value = 0
        dut.smn_outbound_resp_hold_i.value = 0
        fell = await self._clocks_until(lambda: len(c.falls) > n_fall, FALL_BOUND)
        fall = c.falls[n_fall] if fell else None
        inflight = c.inflight_at_fall[n_fall] if fell else None
        halted_before = fell and any(release_clk <= t < fall for t in c.halted)
        drops = self._drops(leg_clk, fall or self.clk)
        self._grade(
            "CHK-NDM-QUIESCE",
            fell
            and inflight == NOTHING_IN_FLIGHT
            and halted_before
            and not drops
            and not held_falls,
            f"leg={label} release_clk={release_clk} core_rst_fall_clk={fall} in_flight_at_fall("
            f"aw_no_w,w_no_b,writes,lsu_reads,ifu_reads)={inflight} halted_before_fall="
            f"{int(bool(halted_before))} valid_drops={drops[:4]} expect in_flight="
            f"{NOTHING_IN_FLIGHT} halted=1 drops=[]",
        )
        in_rst = await self.dmi.dmi_read(DM_DMSTATUS)
        self._grade(
            "CHK-NDM-HAVERESET",
            not st & HAVERESET and in_rst & (UNAVAIL | HAVERESET) == UNAVAIL | HAVERESET,
            f"leg={label} dmstatus_in_wait=0x{st:08x} in_core_reset=0x{in_rst:08x} expect "
            "havereset=0/0 then havereset=1/1 unavail=1/1",
        )
        self._halt_pulses(label, [("request", set_clk, fall or self.clk, ONE)])
        await self._restart_and_sba(label, mark)

    async def _leg_early_clear(self, label: str) -> None:
        """Leg E holds W READY for one dmstatus read, leg T the B and R responses for ``T_HOLD``."""
        dut = cocotb.top
        c = self.core
        self.leg = label
        long_wait = label == "T"
        leg_clk = self.clk
        await self._drained()
        if long_wait:
            dut.smn_outbound_resp_hold_i.value = 1
        else:
            dut.smn_outbound_ready_stall_i.value = 0b010
        await self._in_flight(reads=long_wait)
        mark = self.mbx.mark()
        n_fall = len(c.falls)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        seen: dict[str, int] = {}

        async def release() -> None:
            seen["dmstatus"] = await self.dmi.dmi_read(DM_DMSTATUS)
            await RisingEdge(dut.clk_i)
            if long_wait:
                await self._clocks_until(lambda: self.clk >= set_clk + T_HOLD, T_HOLD)
            seen["release_clk"] = self.clk
            dut.smn_outbound_ready_stall_i.value = 0
            dut.smn_outbound_resp_hold_i.value = 0

        await self._restart_and_sba(label, mark, after_clear=release)
        fall = c.falls[n_fall] if len(c.falls) > n_fall else None
        inflight = c.inflight_at_fall[n_fall] if fall is not None else None
        rel = seen["release_clk"]
        halted_before = fall is not None and any(rel <= t < fall for t in c.halted)
        early = [t for t in c.falls[n_fall:] if t < rel]
        held_halts = [t for t in c.halted if set_clk <= t < rel]
        drops = self._drops(leg_clk, fall or self.clk)
        st = seen["dmstatus"]
        self._grade(
            "CHK-NDM-LONG-WAIT" if long_wait else "CHK-NDM-EARLY-CLEAR",
            set_clk > 0
            and inflight == NOTHING_IN_FLIGHT
            and halted_before
            and not early
            and not held_halts
            and fall - rel <= FALL_BOUND
            and not drops
            and st & UNAVAIL == UNAVAIL,
            f"leg={label} set_strobe_clk={set_clk} release_clk={rel} hold_clk={rel - set_clk} "
            f"dmstatus_after_clear=0x{st:08x} "
            f"core_rst_falls_before_release={early[:4]} halted_clks_in_hold={len(held_halts)} "
            f"core_rst_fall_clk={fall} in_flight_at_fall(aw_no_w,w_no_b,writes,lsu_reads,ifu_reads)="
            f"{inflight} halted_before_fall={int(bool(halted_before))} valid_drops={drops[:4]} expect "
            f"unavail=1/1 falls=[] halted_clks_in_hold=0 fall within {FALL_BOUND} clk of the release "
            f"in_flight={NOTHING_IN_FLIGHT} halted=1 drops=[]",
        )
        self._halt_pulses(label, [("request", set_clk, fall or self.clk, ONE)])

    async def _leg_cpu_reset(self, label: str) -> None:
        dut = cocotb.top
        c = self.core
        self.leg = label
        window = label == "W2"
        await self._drained()
        dut.smn_outbound_ready_stall_i.value = 0b010
        await self._in_flight()
        mark = self.mbx.mark()
        n_fall, n_rise = len(c.falls), len(c.rises)
        await RisingEdge(dut.clk_i)
        start = self.clk
        write = cocotb.start_soon(self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET))
        if window:
            target = start + self.strobe_lat + 1 - self.cpu_rst_lat
            while self.clk < target:
                await RisingEdge(dut.clk_i)
        else:
            self.strobe_lat = await write - start
            await ClockCycles(dut.clk_i, W_WAIT)
        dut.wdt_rst_ni_i.value = 0
        wdt_clk = self.clk
        set_clk = await write if window else start + self.strobe_lat
        fell = await self._clocks_until(lambda: len(c.falls) > n_fall, CPU_FALL_BOUND)
        cpu_fall = c.falls[n_fall] if fell else None
        if window:
            self._ctrl(
                "CTRL-NDM-WINDOW",
                fell and cpu_fall == set_clk + 1,
                f"set_strobe_clk={set_clk} core_rst_fall_clk={cpu_fall} strobe_lat="
                f"{set_clk - start} leg_W_strobe_lat={self.strobe_lat} expect set_strobe_clk + 1",
            )
        else:
            self.cpu_rst_lat = cpu_fall - wdt_clk if fell else 0
            self._ctrl(
                "CTRL-NDM-CPU-RESET-WAIT",
                fell
                and set_clk < cpu_fall
                and c.falls[n_fall:] == [cpu_fall]
                and not [t for t in c.halted if set_clk <= t < cpu_fall],
                f"set_strobe_clk={set_clk} wdt_clk={wdt_clk} core_rst_fall_clk={cpu_fall} "
                f"strobe_lat={self.strobe_lat} cpu_rst_lat={self.cpu_rst_lat}",
            )
        dut.smn_outbound_ready_stall_i.value = 0
        drained = await self._clocks_until(lambda: c.inflight() == 0, DRAIN_BOUND)
        self.logger.info(
            "INFO-NDM-CPU-RESET-DRAIN leg=%s B responses taken in reset=%d in_flight=%d",
            label,
            int(drained),
            c.inflight(),
        )
        await ClockCycles(dut.clk_i, WDT_HOLD)
        dut.wdt_rst_ni_i.value = 1
        rose = await self._clocks_until(lambda: len(c.rises) > n_rise, RISE_BOUND)
        rise = c.rises[n_rise] if rose else None
        fell = rose and await self._clocks_until(lambda: len(c.falls) > n_fall + 1, FALL_BOUND)
        fall = c.falls[n_fall + 1] if fell else None
        inflight = c.inflight_at_fall[n_fall + 1] if fell else None
        aw_since = c.aw_since
        halt = next((t for t in c.halted if rise <= t < fall), None) if fell else None
        retired = [t for t in c.retired if rise <= t < (halt or fall or self.clk)] if rose else []
        drops = self._drops(rise, fall or self.clk) if rose else []
        self._grade(
            "CHK-NDM-CPU-RESET",
            halt is not None
            and fall - rise <= FALL_BOUND
            and not retired
            and aw_since == 0
            and not drops
            and inflight == NOTHING_IN_FLIGHT,
            f"leg={label} set_strobe_clk={set_clk} cpu_rst_fall_clk={cpu_fall} "
            f"cpu_rst_release_clk={rise} halt_clk={halt} core_rst_fall_clk={fall} "
            f"retired_before_halt={len(retired)} aw_before_fall={aw_since} valid_drops={drops[:4]} "
            f"in_flight_at_fall={inflight} expect halt, fall within {FALL_BOUND} clk of the "
            f"release, retired=0 aw=0 drops=[] in_flight={NOTHING_IN_FLIGHT}",
        )
        if rose:
            if window:
                before = [("request", set_clk, rise, AT_MOST_ONE)]
            else:
                held = cpu_fall or rise
                before = [("request", set_clk, held, ONE), ("in_cpu_reset", held, rise, NONE)]
            self._halt_pulses(label, [*before, ("after_cpu_reset", rise, fall or self.clk, ONE)])
        else:
            self._grade("CHK-NDM-HALT-PULSE", False, f"leg={label} no CPU reset release")
        await self._restart_and_sba(label, mark)

    async def _leg_haltreq(self) -> None:
        dut = cocotb.top
        c = self.core
        self.leg = "H"
        leg_clk = self.clk
        await self._drained()
        dut.smn_outbound_ready_stall_i.value = 0b010
        await self._in_flight()
        n_fall = len(c.falls)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_HALTREQ | DMCONTROL_NDMRESET)
        await ClockCycles(dut.clk_i, W_WAIT)
        release_clk = self.clk
        held_falls = c.falls[n_fall:]
        dut.smn_outbound_ready_stall_i.value = 0
        fell = await self._clocks_until(lambda: len(c.falls) > n_fall, FALL_BOUND)
        fall = c.falls[n_fall] if fell else None
        inflight = c.inflight_at_fall[n_fall] if fell else None
        halted_before = fell and any(set_clk <= t < fall for t in c.halted)
        drops = self._drops(leg_clk, fall or self.clk)
        self._grade(
            "CHK-NDM-HALTREQ",
            set_clk > 0
            and not held_falls
            and inflight == NOTHING_IN_FLIGHT
            and halted_before
            and not drops,
            f"set_strobe_clk={set_clk} release_clk={release_clk} core_rst_falls_in_hold="
            f"{held_falls[:4]} core_rst_fall_clk={fall} in_flight_at_fall(aw_no_w,w_no_b,writes,"
            f"lsu_reads,ifu_reads)={inflight} halted_before_fall={int(bool(halted_before))} "
            f"valid_drops={drops[:4]} expect falls=[] in_flight={NOTHING_IN_FLIGHT} halted=1 "
            "drops=[]",
        )
        self._log_pulse_width("H", set_clk, fall or self.clk)
        await self._halt_after_reset()
        await self._reset_halted("H")
        # Only a BOOT record of the restart counts, not one from the haltreq release.
        mark = self.mbx.mark()
        await self._restart_and_sba("H", mark)

    async def _halt_after_reset(self) -> None:
        """Clear ``ndmreset`` with ``haltreq`` set; the core leaves its reset into debug halt."""
        c = self.core
        n_rise = len(c.rises)
        clr_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_HALTREQ)
        rose = await self._clocks_until(lambda: len(c.rises) > n_rise, RISE_BOUND)
        rise = c.rises[n_rise] if rose else None
        text = f"haltreq_after_reset clear_strobe_clk={clr_clk} core_rst_release_clk={rise}"
        if not rose:
            text += f" expect a release within {RISE_BOUND} clk of the clear"
            self._grade("CHK-NDM-HALTREQ", False, text)
            return
        halted = await self._clocks_until(
            lambda: bool(c.halted) and c.halted[-1] >= rise, FALL_BOUND
        )
        halt = next((t for t in c.halted if t >= rise), None)
        text += f" halt_clk={halt}"
        if not halted:
            text += f" expect a halt within {FALL_BOUND} clk of the release"
            self._grade("CHK-NDM-HALTREQ", False, text)
            return
        st = await self.dmi.dmi_read(DM_DMSTATUS)
        retired = [t for t in c.retired if rise <= t < halt]
        aw_since = c.aw_since
        self._grade(
            "CHK-NDM-HALTREQ",
            st & HALTED == HALTED and not st & UNAVAIL and not retired and aw_since == 0,
            f"{text} retired_before_halt={len(retired)} aw_since_release={aw_since} "
            f"dmstatus=0x{st:08x} expect retired=0 aw=0 halted=1/1 unavail=0/0",
        )

    async def _leg_abstract_memory(self, label: str) -> None:
        """Write ndmreset while an abstract memory command waits for its response."""
        dut = cocotb.top
        c = self.core
        self.leg = label
        command, opened = ABMEM[label]
        await self._drained()
        await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_HALTREQ)
        halted = await self._clocks_until(lambda: c.prev_halted, FALL_BOUND)
        c.dbg.clear()
        leg_clk = self.clk
        mark, rsp_mark = self.mbx.mark(), self.rsp.mark()
        dut.smn_outbound_resp_hold_i.value = 1
        val = self.rng.randrange(1, 1 << 32)
        await self.dmi.dmi_write(DM_DATA0, val)
        await self.dmi.dmi_write(DM_DATA1, MBX + OFF_SBA)
        await self.dmi.dmi_write(DM_COMMAND, command)
        await ClockCycles(dut.clk_i, INFLIGHT_SETTLE)
        self._ctrl(
            "CTRL-NDM-INFLIGHT",
            halted and c.dbg_open() == opened and c.snap() == NOTHING_IN_FLIGHT,
            f"leg={label} core halted={int(halted)} in_flight={c.snap()} debug_port(writes,reads)="
            f"{c.dbg_open()} expect {opened}",
        )
        self._trace_live()
        n_fall = len(c.falls)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        await self._clocks_until(lambda: self.clk >= set_clk + Q_HOLD, Q_HOLD + 1)
        st = await self.dmi.dmi_read(DM_DMSTATUS)
        await RisingEdge(dut.clk_i)
        release_clk = self.clk
        held_falls = c.falls[n_fall:]
        dut.smn_outbound_resp_hold_i.value = 0
        fell = await self._clocks_until(lambda: len(c.falls) > n_fall, FALL_BOUND)
        fall = c.falls[n_fall] if fell else self.clk
        dbg_open = c.dbg_open_at_fall[n_fall] if fell else None
        inflight = c.inflight_at_fall[n_fall] if fell else None
        stayed = len([t for t in c.halted if set_clk <= t < fall]) == fall - set_clk
        drops = self._drops(leg_clk, fall)
        cs = await self.dmi.dmi_read(DM_ABSTRACTCS)
        data0 = await self.dmi.dmi_read(DM_DATA0)
        if label == "MW":
            done = self.mbx.find(OFF_SBA, after=mark, val=val) is not None
        else:
            done = data0 in [b.fields["data"] & 0xFFFF_FFFF for b in self.rsp.since(rsp_mark, "r")]
        self._grade(
            "CHK-NDM-ABMEM",
            set_clk > 0
            and fell
            and not held_falls
            and dbg_open == (0, 0)
            and inflight == NOTHING_IN_FLIGHT
            and stayed
            and not drops
            and st & UNAVAIL == UNAVAIL
            and not cs & (ABSTRACTCS_BUSY | ABSTRACTCS_CMDERR_MASK)
            and done,
            f"leg={label} set_strobe_clk={set_clk} release_clk={release_clk} "
            f"core_rst_falls_in_hold={held_falls[:4]} core_rst_fall_clk={fall if fell else None} "
            f"debug_port_in_flight_at_fall(writes,reads)={dbg_open} in_flight_at_fall={inflight} "
            f"halted_to_fall={int(stayed)} valid_drops={drops[:4]} dmstatus=0x{st:08x} "
            f"abstractcs=0x{cs:08x} data0=0x{data0:08x} access_done={int(done)} expect falls=[] "
            f"in_flight=(0, 0) and {NOTHING_IN_FLIGHT} halted=1 drops=[] unavail=1/1 busy=0 "
            "cmderr=0 access_done=1",
        )
        self._halt_pulses(label, [("request", set_clk, fall, ONE)])
        await self._restart_and_sba(label, mark)

    async def _leg_dm_clear(self, label: str) -> None:
        """Leg DA clears a pending request with dmactive = 0, leg DR with a dbg_rstb_i pulse."""
        dut = cocotb.top
        c = self.core
        self.leg = label
        leg_clk = self.clk
        await self._drained()
        dut.smn_outbound_ready_stall_i.value = 0b010
        await self._in_flight()
        mark = self.mbx.mark()
        n_fall, n_halt = len(c.falls), len(c.halt_rises)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        if label == "DA":
            clr_clk = await self._dmcontrol(0)
        else:
            clr_clk = self.clk
            dut.dbg_rstb_i.value = 0
            await ClockCycles(dut.clk_i, DBG_PULSE)
            dut.dbg_rstb_i.value = 1
            await RisingEdge(dut.clk_i)
        held_halts = c.halt_rises[n_halt:]
        release_clk = self.clk
        dut.smn_outbound_ready_stall_i.value = 0
        halt_ok = await self._clocks_until(lambda: len(c.halt_rises) > n_halt, FALL_BOUND)
        halt = c.halt_rises[n_halt] if halt_ok else None
        await ClockCycles(dut.clk_i, Q_HOLD)
        await ReadOnly()
        end_clk = self.clk
        falls = c.falls[n_fall:]
        inflight = c.inflight_at_halt[n_halt] if halt_ok else None
        retired = [t for t in c.retired if halt is not None and t > halt]
        halted_clks = len([t for t in c.halted if halt is not None and halt <= t <= end_clk])
        stayed = halt is not None and halted_clks == end_clk - halt + 1
        drops = self._drops(leg_clk, end_clk)
        await RisingEdge(dut.clk_i)
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        st = await self.dmi.dmi_read(DM_DMSTATUS)
        self._grade(
            "CHK-NDM-DM-CLEAR",
            set_clk > 0
            and not falls
            and not held_halts
            and inflight == NOTHING_IN_FLIGHT
            and stayed
            and not retired
            and not drops
            and st & HALTED == HALTED
            and not st & UNAVAIL,
            f"leg={label} set_strobe_clk={set_clk} clear_clk={clr_clk} release_clk={release_clk} "
            f"halt_clk={halt} end_clk={end_clk} core_rst_falls={falls[:4]} halts_before_release="
            f"{held_halts[:4]} in_flight_at_halt(aw_no_w,w_no_b,writes,lsu_reads,ifu_reads)="
            f"{inflight} halted_to_end={int(stayed)} retired_after_halt={len(retired)} "
            f"valid_drops={drops[:4]} dmstatus=0x{st:08x} expect falls=[] in_flight="
            f"{NOTHING_IN_FLIGHT} halted_to_end=1 retired=0 drops=[] halted=1/1 unavail=0/0",
        )
        self._halt_pulses(label, [("request", set_clk, end_clk + 1, ONE)])
        await self._reset_halted(label)
        clear = 0 if label == "DA" else DMCONTROL_DMACTIVE
        await self._restart_and_sba(label, mark, clear=clear)

    async def _leg_state(self, label: str) -> None:
        """Write ndmreset with the core in the state that the pin of ``STATES[label]`` causes."""
        dut = cocotb.top
        c = self.core
        self.leg = label
        name, halted = STATES[label]
        pin = getattr(dut, name)
        leg_clk = self.clk
        await self._drained()
        mark = self.mbx.mark()
        pin.value = 1
        await RisingEdge(dut.clk_i)

        def quiet() -> bool:
            last = max(c.retired[-1:], default=0)
            return self.clk - max(last, leg_clk) >= QUIET and c.snap() == NOTHING_IN_FLIGHT

        def in_state() -> bool:
            if label == "SI":
                return len(self.mbx.since(mark, OFF_EXT)) > 2
            paused = label != "SZ" or self.mbx.find(OFF_PAUSE, after=mark) is not None
            return quiet() and paused and c.prev_halted == halted

        seen = await self._clocks_until(in_state, CNT_BOUND)
        await ClockCycles(dut.clk_i, self.rng.randrange(1, 64))
        self._trace_live()
        smark = self.mbx.mark()
        n_fall = len(c.falls)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        last = max([t for t in c.retired if t < set_clk], default=0)
        ran = self.mbx.find(OFF_EXT, after=smark) is not None
        self._ctrl(
            "CTRL-NDM-STATE",
            seen and (ran if label == "SI" else set_clk - last >= QUIET),
            f"leg={label} pin={name} set_strobe_clk={set_clk} last_retired_clk={last} "
            f"pic_handler_ran={int(ran)}",
        )
        fell = await self._clocks_until(lambda: len(c.falls) > n_fall, FALL_BOUND)
        fall = c.falls[n_fall] if fell else None
        inflight = c.inflight_at_fall[n_fall] if fell else None
        halted_before = fell and any(set_clk <= t < fall for t in c.halted)
        drops = self._drops(leg_clk, fall or self.clk)
        self._grade(
            "CHK-NDM-STATE",
            halted_before
            and fall - set_clk <= FALL_BOUND
            and inflight == NOTHING_IN_FLIGHT
            and not drops,
            f"leg={label} set_strobe_clk={set_clk} core_rst_fall_clk={fall} in_flight_at_fall("
            f"aw_no_w,w_no_b,writes,lsu_reads,ifu_reads)={inflight} halted_before_fall="
            f"{int(bool(halted_before))} valid_drops={drops[:4]} expect a fall within {FALL_BOUND} "
            f"clk of the strobe in_flight={NOTHING_IN_FLIGHT} halted=1 drops=[]",
        )
        self._halt_pulses(label, [("request", set_clk, fall or self.clk, ONE)])
        pin.value = 0
        await self._restart_and_sba(label, mark)

    async def _leg_forced_halt(self) -> None:
        """Pin the documented limit of the forced halt, and its recovery by a SEP reset."""
        dut = cocotb.top
        c = self.core
        self.leg = "F"
        await self._drained()
        dut.smn_outbound_resp_hold_i.value = 1
        await self._in_flight(reads=True)
        n_fall, n_rise = len(c.falls), len(c.rises)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        fell = await self._clocks_until(lambda: len(c.falls) > n_fall, FORCED_CLKS + FALL_BOUND)
        fall = c.falls[n_fall] if fell else None
        inflight = c.inflight_at_fall[n_fall] if fell else None
        halted_before = fell and any(set_clk <= t < fall for t in c.halted)
        self._grade(
            "CHK-NDM-FORCED-HALT-LIMIT",
            set_clk > 0
            and halted_before
            and FORCED_CLKS <= fall - set_clk <= FORCED_CLKS + FALL_BOUND
            and inflight[2] > 0
            and inflight[3] > 0,
            f"leg=F mfdht=0x{MFDHT:x} set_strobe_clk={set_clk} core_rst_fall_clk={fall} "
            f"in_flight_at_fall(aw_no_w,w_no_b,writes,lsu_reads,ifu_reads)={inflight} "
            f"halted_before_fall={int(bool(halted_before))} expect the documented limit: a fall "
            f"{FORCED_CLKS} to {FORCED_CLKS + FALL_BOUND} clk after the strobe with writes>0 "
            "lsu_reads>0 halted=1",
        )
        await self._dmcontrol(DMCONTROL_DMACTIVE)
        await self._clocks_until(lambda: len(c.rises) > n_rise, RISE_BOUND)
        n = self._outbound()
        self._ctrl(
            "CTRL-NDM-FORCED-OPEN",
            n[0] > n[2] and n[3] > n[4],
            f"outbound aw={n[0]} b={n[2]} ar={n[3]} r_last={n[4]} at the rst_ni pulse",
        )
        pulse = cocotb.start_soon(self.pulse_rst_ni(sram_init=False))
        await ClockCycles(dut.clk_i, WDT_HOLD // 2)
        self.core = _Core()
        dut.smn_outbound_resp_hold_i.value = 0
        mark, out_mark, rsp_mark = self.mbx.mark(), self.out.mark(), self.rsp.mark()
        await pulse
        await self._stage_sram()
        booted = await self._boot(mark, "leg F SEP reset")
        await self.dmi.tlr()
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        sba_ok, sba = await self._sba_word()
        balanced, counts = await self._balance(out_mark, rsp_mark)
        stale = self.core.stale
        self._grade(
            "CHK-NDM-SEP-RESET",
            booted and sba_ok and balanced and not stale,
            f"leg=F boot_and_count={int(booted)} {sba} stale(clk,ch,id)={stale[:4]} {counts}",
        )

    async def _legs(self) -> None:
        await self._leg_quiesce("Q")
        await self._leg_quiesce("R")
        await self._leg_early_clear("E")
        await self._leg_cpu_reset("W")
        await self._leg_cpu_reset("W2")
        await self._leg_haltreq()
        for label in ABMEM:
            await self._leg_abstract_memory(label)
        await self._leg_dm_clear("DA")
        await self._leg_dm_clear("DR")
        for label in STATES:
            await self._leg_state(label)
        # Leg T stays last: CHK-NDM-BALANCE then also covers the accesses of the long hold.
        await self._leg_early_clear("T")
        self._grade("CHK-NDM-BALANCE", *await self._balance())

    # ---------------------------------------------------------------- scenario
    async def run_scenario(self) -> None:
        self.seed = self.random_seed()
        self.rng = SepSeededRng(self.seed)
        self.failures: list[str] = []
        self.n_checks = 0
        self.clk = 0
        self._stop = False
        self.strobes: list[int] = []
        # Clocks from the strobe of the clearing write to the core reset release, for each leg.
        self.release_clks: dict[str, int | None] = {}
        self.core = _Core()
        self.leg = "-"
        self.forced_halt = "sep_ndm_forced_halt" in cocotb.plusargs
        if self.forced_halt:
            self.required_evidence = self.forced_halt_evidence
        self.logger.info(
            "ENV boot_bound=%d inflight_settle=%d q_hold=%d fall_bound=%d t_hold=%d "
            "w_wait=%d wdt_hold=%d dbg_pulse=%d quiet=%d tck_ns=%d",
            BOOT_BOUND,
            INFLIGHT_SETTLE,
            Q_HOLD,
            FALL_BOUND,
            T_HOLD,
            W_WAIT,
            WDT_HOLD,
            DBG_PULSE,
            QUIET,
            TCK_NS,
        )
        if "skip_fuse_sense" in cocotb.plusargs or "sep_efuse_preload" not in cocotb.plusargs:
            raise AssertionError(
                "this leaf needs real fuse sense of a +sep_efuse_preload image that permits "
                "SEP core debug: otherwise the core debug TAP stays in reset"
            )
        self.write_efuse_image(self.select_efuse_image())
        dut = cocotb.top
        self.out = SepFabricTap("PR-OUT")
        self.rsp = SepFabricTap("PR-OUT-RSP")
        self.mbx = SepMbxWords(self.out, MBX)
        self.dmi = SepJtagDmi.from_dut(dut, tck_period_ns=TCK_NS, log=self.logger)

        async def _pre_reset() -> None:
            self.dmi.take_pins()
            await self.dmi.trst_pulse(tck_cycles=2)
            self._stage_rom()
            self.out.start()
            self.rsp.start()
            cocotb.start_soon(self._sampler())

        await self.bring_up_cpu_boot(0, pre_reset_hook=_pre_reset)
        await self._stage_sram()
        try:
            if not await self._boot(0, "first boot"):
                raise AssertionError("the routine did not boot")
            dut.dmi_core_enable_i.value = 1
            await self.dmi.tlr()
            await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
            await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE | DMCONTROL_ACKHAVERESET)
            st = await self.dmi.dmi_read(DM_DMSTATUS)
            self._ctrl(
                "CTRL-NDM-HAVERESET-ACK",
                not st & HAVERESET,
                f"dmstatus=0x{st:08x}",
            )
            if self.forced_halt:
                await self._leg_forced_halt()
            else:
                await self._legs()
        finally:
            self._stop = True
            await RisingEdge(dut.clk_i)
            dut.dmi_core_enable_i.value = 0
            await self.out.stop()
            await self.rsp.stop()
        if self.failures:
            raise AssertionError("; ".join(self.failures))
        self.result_pass(TEST, self.seed, self.n_checks)
