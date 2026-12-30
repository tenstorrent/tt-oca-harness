# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A debugger ndmreset with a CPU access in flight: halt first, then reset; or reset after the wait.

``hw/sys/sep/doc/cpu.adoc`` (Debug): a write of ``dmcontrol.ndmreset`` = 1 first
halts the core, and the core reset asserts when the core is halted, which occurs
only after the LSU and the IFU have no AXI access in progress; a core that does
not halt within 65536 clocks of the last halt request is reset anyway. A CPU
reset in the wait makes the debug module request the halt again. A write of
``dmactive`` = 0 or a ``dbg_rstb_i`` pulse clears a pending request without a
core reset, and the core then halts and stays halted. The core reset resets the
LSU and IFU AXI masters, while the SEP fabric behind them keeps its state.

The bench stages a boot ROM stub that jumps to a routine in the SEP SRAM
(``env/sep_rv32_asm``, written by backdoor). The routine sets ``mrac`` to the
SEP firmware start-up value with the outbound mailbox region neither cacheable
nor side-effect, so the core posts several 4-byte writes to the mailbox without
waiting for their responses. It opens the outbound filter window, stores marker
``BOOT`` to the mailbox and then, in a loop, stores an incrementing count to a
mailbox word, loads the ``BOOT`` word and stores the count to a second word.
Every run of the routine after a core reset stores ``BOOT`` again.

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
the outbound responder (``smn_outbound_resp_hold_i``) until a store and a load
are in flight at the core, and releases the hold before the bounded wait ends.

Leg E (early clear). As leg Q, but the bench writes ``dmcontrol`` =
``dmactive`` right after the ``ndmreset`` write, reads ``dmstatus`` and then
releases the stall, so the stores that the core had in flight complete after
the debugger has released the reset.

Leg T (bounded wait). The bench holds the B and R responses of the outbound
responder until a count store is in flight at the core, so the core cannot
halt, and writes ``dmcontrol`` = ``dmactive`` | ``ndmreset``. It releases the
hold once the core reset has asserted, so the held responses reach the core
while it is in reset, then writes ``dmcontrol`` = ``dmactive`` and waits for the
restart.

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

Leg WL (long CPU reset). As leg W, but the bench holds ``wdt_rst_ni`` = 0
until the core reset releases ``WL_LEFT`` clocks before ``NDMRESET_HALT_CYCLES``
clocks from the ``ndmreset`` write strobe, fewer clocks than the core took in
leg W from the release to the halt. The release time uses the latency from
``wdt_rst_ni`` = 1 to ``core_rst_l`` = 1 measured in leg W.

Leg H (haltreq with ndmreset). As leg Q, but one ``dmcontrol`` write sets
``dmactive`` | ``haltreq`` | ``ndmreset``; the bench releases the stall
``W_WAIT`` clocks after the write and waits for the core reset. It then writes
``dmcontrol`` = ``dmactive`` | ``haltreq``, which clears ``ndmreset`` and keeps the
halt request, waits for the core reset release and the halt, and reads
``dmstatus``. It writes ``dmactive`` | ``ndmreset`` to reset the halted core,
writes ``dmcontrol`` = ``dmactive`` and waits for the restart.

Legs DA and DR (request cleared by a debug-module reset). As leg Q up to the
``ndmreset`` write; then the bench writes ``dmcontrol`` = 0 (leg DA) or drives
``dbg_rstb_i`` = 0 for ``DBG_PULSE`` clocks (leg DR), releases the stall,
watches the core for ``Q_HOLD`` clocks, writes ``dmcontrol`` = ``dmactive`` and
reads ``dmstatus``. It then writes ``dmactive`` | ``ndmreset`` to reset the
halted core, writes ``dmcontrol`` = ``dmactive`` and waits for the restart.

After each restart the debug-module system bus writes one word to the mailbox.

Checks:
  CHK-NDM-HOLD     : legs Q and R, ``core_rst_l`` stays 1 from the ``ndmreset``
                     write strobe to the release, while the access is in flight
                     at the core; ``dmstatus`` read in that window shows
                     ``allunavail`` and ``anyunavail`` 1.
  CHK-NDM-QUIESCE  : legs Q and R, after the release the core reset asserts
                     within ``FALL_BOUND`` clocks; at the clock it asserts no
                     write, LSU read or IFU read is in flight at the core,
                     ``dec_tlu_dbg_halted`` read 1 on an earlier clock after
                     the release, and no AW, W or AR VALID at the core fell
                     without its handshake in the leg.
  CHK-NDM-TIMEOUT  : leg T, the core reset asserts ``NDMRESET_HALT_CYCLES`` to
                     ``NDMRESET_HALT_CYCLES`` + ``T_SLACK`` clocks after the
                     ``ndmreset`` write strobe and after the last halt request,
                     and ``dec_tlu_dbg_halted`` reads 0 on every clock of that
                     wait. The accesses in flight at the reset are logged
                     (INFO-NDM-TIMEOUT-INFLIGHT): the forced reset cuts them.
  CHK-NDM-EARLY-CLEAR: leg E, ``dmstatus`` read after the ``ndmreset`` clear
                     shows ``allunavail`` and ``anyunavail`` 1; the core reset
                     does not fall before the stall release, and falls after
                     the core halted, with nothing in flight at the core and
                     no VALID dropped.
  CHK-NDM-CPU-RESET: legs W, W2 and WL, after the CPU reset releases the core
                     halts, and the ``ndmreset`` core reset asserts after the
                     halt, within ``FALL_BOUND`` clocks of the release. From
                     the release to the halt no instruction retires (CPU trace
                     port); from the release to the ``ndmreset`` core reset the
                     core issues no AW and drops no VALID, and at that reset
                     nothing is in flight at the core
                     (``hw/sys/sep/doc/cpu.adoc:367-382``: the debug module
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
  CHK-NDM-HALT-PULSE: legs Q, R, E, T, DA and DR, one halt request (rising
                     edge of the debug-module halt request) from the
                     ``ndmreset`` write strobe to the core reset (to the end
                     of the watch in legs DA and DR); legs W and WL, one from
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
                     releases and the routine stores ``BOOT`` and a count.
  CHK-NDM-HAVERESET: in each leg, ``dmstatus.allhavereset`` and
                     ``anyhavereset`` read 1 after the restart and 0 after a
                     ``dmcontrol`` write with ``ackhavereset`` = 1, and
                     ``allrunning`` reads 1 after the restart (RISC-V External
                     Debug Support 0.13.2, ``dmstatus``, ``dmcontrol``).
  CHK-NDM-SBA      : in each leg, after the restart a debug-module system-bus
                     write of a drawn word to the mailbox returns ``sberror``
                     0, and the mailbox records that word at its offset.
  CHK-NDM-NO-STALE : in each leg, from the core reset release to the end of
                     the leg, every B response, LSU R response and IFU R
                     response at the core answers a request of the same ID
                     that the core issued after the release and that has no
                     response yet.
  CHK-NDM-BALANCE  : after leg T, within ``DRAIN_BOUND`` clocks, the outbound
                     port shows as many W beats and B responses as AW
                     handshakes, and as many last R beats as AR handshakes, on
                     one clock, so no cut access is left open.
Control: CTRL-NDM-INFLIGHT (in each leg a store, and in leg R also a load, is
in flight at the core when ``ndmreset`` is written, and in leg Q its W is not
accepted by the outbound responder); CTRL-NDM-TRACE-LIVE (in each leg the CPU
trace port shows at least one retirement between the last core reset release and
the ``ndmreset`` write, so a zero retire count comes from a live port);
CTRL-NDM-DRAINED (before each leg sets
its stall or hold, the core has no write in flight within ``INFLIGHT_BOUND``
clocks); CTRL-NDM-HAVERESET-ACK (``allhavereset``
reads 0 after the acknowledge before leg Q); CTRL-NDM-CPU-RESET-WAIT (legs W
and WL: the CPU reset asserts the core reset after the ``ndmreset`` strobe, with
no core reset and no halt between them); CTRL-NDM-WINDOW (leg W2: the core
reset asserts on the clock after the strobe); CTRL-NDM-LONG-CPU-RESET (leg WL:
at the core reset release, fewer clocks are left until ``NDMRESET_HALT_CYCLES``
clocks from the strobe than the core took to halt after the release in leg W);
CTRL-NDM-DM-CLEAR-RESET (legs H, DA and DR: an ``ndmreset`` of the halted core
resets it within ``FALL_BOUND`` clocks).

cpu run mode (real core), real fuse sense of the +sep_efuse_preload image, which
must permit SEP core debug: otherwise the core debug TAP stays in reset and the
DTM cannot reach the debug module. Verilator and VCS.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_fabric_tap import SepFabricTap
from env.sep_jtag_dmi import (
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
from env.sep_rv32_asm import FENCE, GP, S0, T0, T1, T2, ZERO, Asm, addi, csrw, jalr, li, lw, sw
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
BOOT = 0xB007_4D4B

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

# hw/sys/sep/doc/cpu.adoc:379-382: the debug module resets the core anyway if it does
# not halt within 65536 clock cycles of the last halt request.
NDMRESET_HALT_CYCLES = 65536

# Environment choices (logged).
BOOT_BOUND = 200_000  # clk_i cycles from a reset release to the BOOT record
CNT_BOUND = 20_000  # clk_i cycles for the next count record
INFLIGHT_BOUND = 20_000  # clk_i cycles for a store to be in flight at the core
INFLIGHT_SETTLE = 64  # clk_i cycles of the stall before ndmreset is written
Q_HOLD = 4_000  # clk_i cycles of the stall after the ndmreset write strobe
FALL_BOUND = 4_000  # clk_i cycles from the stall release to the core reset
T_SLACK = 4  # clk_i cycles of the strobe-to-reset path beyond the wait
RISE_BOUND = 20_000  # clk_i cycles from the ndmreset clear strobe to the reset release
DRAIN_BOUND = 4_000  # clk_i cycles for the held B responses to reach the core
W_WAIT = 256  # clk_i cycles from the ndmreset write strobe to the CPU reset (leg W)
CPU_FALL_BOUND = 64  # clk_i cycles from wdt_rst_ni = 0 to the core reset
WDT_HOLD = 20  # clk_i cycles of wdt_rst_ni = 0 after the stores in flight drain
WL_LEFT = 4  # clk_i cycles left of NDMRESET_HALT_CYCLES from the strobe at the release (leg WL)
DBG_PULSE = 8  # clk_i cycles of dbg_rstb_i = 0 (leg DR)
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
    """ndmreset with a CPU access in flight: halt, then reset; forced reset after the wait."""

    build_env = False
    required_evidence = (
        "CHK-NDM-HOLD",
        "CHK-NDM-QUIESCE",
        "CHK-NDM-TIMEOUT",
        "CHK-NDM-EARLY-CLEAR",
        "CHK-NDM-CPU-RESET",
        "CHK-NDM-HALTREQ",
        "CHK-NDM-HALT-PULSE",
        "CHK-NDM-DM-CLEAR",
        "CHK-NDM-RESTART",
        "CHK-NDM-HAVERESET",
        "CHK-NDM-SBA",
        "CHK-NDM-NO-STALE",
        "CHK-NDM-BALANCE",
    )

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
    def _code() -> Asm:
        a = Asm(FW_BASE)
        a.li(T0, MRAC).op(csrw(CSR_MRAC, T0))
        a.li(GP, MBX)
        for reg, val in (
            ("START_ADDR", MBX),
            ("END_ADDR", MBX + 0xFF),
            ("FILTER_CONFIG", FILTER_CFG_OPEN),
        ):
            a.li(T1, _OUTF.addr(reg)).li(T2, val & 0xFFFF_FFFF).op(sw(T2, T1, 0))
            a.li(T2, val >> 32).op(sw(T2, T1, 4))
        a.op(FENCE).li(T2, BOOT).op(sw(T2, GP, OFF_BOOT), FENCE, addi(S0, ZERO, 0))
        a.label("loop").op(addi(S0, S0, 1), sw(S0, GP, OFF_CNT), lw(T1, GP, OFF_BOOT))
        a.op(sw(S0, GP, OFF_CNT2)).j("loop")
        return a

    def _stage_rom(self) -> None:
        stub = li(T0, FW_BASE) + [jalr(ZERO, T0, 0)]
        rom = cocotb.top.u_dut.u_sep_ip_integration.u_sep_boot_rom.mem
        words = stub + [addi(ZERO, ZERO, 0)] * (len(stub) % 2)
        for i in range(0, len(words), 2):
            rom[(i * 4) // 8].value = rom_word_with_parity(words[i] | (words[i + 1] << 32))

    async def _stage_sram(self) -> None:
        await wait_sram_init_done()
        image = self._code().to_bytes()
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
        retired = len([t for t in c.retired if t >= c.rises[-1]])
        self._ctrl(
            "CTRL-NDM-TRACE-LIVE",
            retired > 0,
            f"leg={self.leg} retired_since_release={retired}",
        )
        await RisingEdge(cocotb.top.clk_i)
        return snap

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
        both = DMSTATUS_ALLHAVERESET | DMSTATUS_ANYHAVERESET
        self._grade(
            "CHK-NDM-HAVERESET",
            st & both == both and st & DMSTATUS_ALLRUNNING and not ack & both,
            f"leg={label} dmstatus_after_restart=0x{st:08x} after_ack=0x{ack:08x} "
            "expect havereset=1/1 allrunning=1 then havereset=0/0",
        )

    async def _restart_and_sba(self, label: str, mark: int, after_clear=None) -> None:
        """Clear ndmreset; grade the restart, havereset, the system-bus write and stale responses."""
        c = self.core
        n_rise = len(c.rises)
        clr = await self._dmcontrol(DMCONTROL_DMACTIVE)
        if after_clear:
            await after_clear()
        rose = await self._clocks_until(lambda: len(c.rises) > n_rise, RISE_BOUND)
        booted = rose and await self._boot(mark, f"leg {label} restart")
        self._grade(
            "CHK-NDM-RESTART",
            booted,
            f"leg={label} clear_strobe_clk={clr} reset_release_clk="
            f"{c.rises[-1] if rose else 'none'} boot_and_count={int(booted)}",
        )
        await self._havereset(label)
        val = self.rng.randrange(1 << 32)
        smark = self.mbx.mark()
        try:
            err = await self.dmi.sba_write(MBX + OFF_SBA, val, size=4)
        except DmiError as exc:
            err = f"dmi_error({exc})"
        got = await self._clocks_until(
            lambda: self.mbx.find(OFF_SBA, after=smark, val=val) is not None, SBA_BOUND
        )
        self._grade(
            "CHK-NDM-SBA",
            err == 0 and got,
            f"leg={label} addr=0x{MBX + OFF_SBA:08x} data=0x{val:08x} sberror={err} "
            f"mailbox_record={int(got)}",
        )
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
        """Leg Q holds W READY, leg R holds the B and R responses; release before the bound."""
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
        self._grade(
            "CHK-NDM-HOLD",
            set_clk > 0 and not held_falls and st & UNAVAIL == UNAVAIL,
            f"leg={label} set_strobe_clk={set_clk} release_clk={release_clk} hold_clk="
            f"{release_clk - set_clk} core_rst_falls_in_hold={held_falls[:4]} "
            f"in_flight_at_release={c.snap()} dmstatus=0x{st:08x} expect falls=[] unavail=1/1",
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
        self._halt_pulses(label, [("request", set_clk, fall or self.clk, ONE)])
        await self._restart_and_sba(label, mark)

    async def _leg_early_clear(self) -> None:
        dut = cocotb.top
        c = self.core
        self.leg = "E"
        leg_clk = self.clk
        await self._drained()
        dut.smn_outbound_ready_stall_i.value = 0b010
        await self._in_flight()
        mark = self.mbx.mark()
        n_fall = len(c.falls)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        seen: dict[str, int] = {}

        async def release() -> None:
            seen["dmstatus"] = await self.dmi.dmi_read(DM_DMSTATUS)
            await RisingEdge(dut.clk_i)
            seen["release_clk"] = self.clk
            dut.smn_outbound_ready_stall_i.value = 0

        await self._restart_and_sba("E", mark, after_clear=release)
        fall = c.falls[n_fall] if len(c.falls) > n_fall else None
        inflight = c.inflight_at_fall[n_fall] if fall is not None else None
        rel = seen["release_clk"]
        halted_before = fall is not None and any(rel <= t < fall for t in c.halted)
        early = [t for t in c.falls[n_fall:] if t < rel]
        drops = self._drops(leg_clk, fall or self.clk)
        st = seen["dmstatus"]
        self._grade(
            "CHK-NDM-EARLY-CLEAR",
            inflight == NOTHING_IN_FLIGHT
            and halted_before
            and not early
            and not drops
            and st & UNAVAIL == UNAVAIL,
            f"set_strobe_clk={set_clk} release_clk={rel} dmstatus_after_clear=0x{st:08x} "
            f"core_rst_falls_before_release={early[:4]} core_rst_fall_clk={fall} in_flight_at_fall("
            f"aw_no_w,w_no_b,writes,lsu_reads,ifu_reads)={inflight} halted_before_fall="
            f"{int(bool(halted_before))} valid_drops={drops[:4]} expect unavail=1/1 falls=[] "
            f"in_flight={NOTHING_IN_FLIGHT} halted=1 drops=[]",
        )
        self._halt_pulses("E", [("request", set_clk, fall or self.clk, ONE)])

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
        if label == "WL":
            target = set_clk + NDMRESET_HALT_CYCLES - WL_LEFT - self.cpu_rel_lat
            while self.clk < target:
                await RisingEdge(dut.clk_i)
        else:
            await ClockCycles(dut.clk_i, WDT_HOLD)
        dut.wdt_rst_ni_i.value = 1
        rel_clk = self.clk
        rose = await self._clocks_until(lambda: len(c.rises) > n_rise, RISE_BOUND)
        rise = c.rises[n_rise] if rose else None
        if label == "WL":
            left = set_clk + NDMRESET_HALT_CYCLES - rise if rose else None
            self._ctrl(
                "CTRL-NDM-LONG-CPU-RESET",
                rose and 0 < left < self.halt_lat,
                f"set_strobe_clk={set_clk} cpu_rst_release_clk={rise} clk_left={left} "
                f"leg_W_release_to_halt={self.halt_lat} expect 0 < clk_left < leg_W_release_to_halt",
            )
        fell = rose and await self._clocks_until(
            lambda: len(c.falls) > n_fall + 1, NDMRESET_HALT_CYCLES + 4 * Q_HOLD
        )
        fall = c.falls[n_fall + 1] if fell else None
        inflight = c.inflight_at_fall[n_fall + 1] if fell else None
        aw_since = c.aw_since
        halt = next((t for t in c.halted if rise <= t < fall), None) if fell else None
        retired = [t for t in c.retired if rise <= t < (halt or fall or self.clk)] if rose else []
        drops = self._drops(rise, fall or self.clk) if rose else []
        if label == "W":
            self.cpu_rel_lat = rise - rel_clk if rose else 0
            self.halt_lat = halt - rise if halt is not None else 0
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
        await self._restart_and_sba(label, mark)

    async def _leg_timeout(self) -> None:
        dut = cocotb.top
        c = self.core
        self.leg = "T"
        await self._drained()
        dut.smn_outbound_resp_hold_i.value = 1
        await self._in_flight()
        mark = self.mbx.mark()
        n_fall = len(c.falls)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        fell = await self._clocks_until(
            lambda: len(c.falls) > n_fall, NDMRESET_HALT_CYCLES + 4 * Q_HOLD
        )
        fall = c.falls[n_fall] if fell else None
        wait = None if fall is None or set_clk < 0 else fall - set_clk
        reqs = [t for t in c.hr_rises if set_clk <= t < (fall or self.clk)]
        from_req = fall - reqs[-1] if fell and reqs else None
        halted = [t for t in c.halted if set_clk <= t < (fall or self.clk)]
        self._grade(
            "CHK-NDM-TIMEOUT",
            wait is not None
            and NDMRESET_HALT_CYCLES <= wait <= NDMRESET_HALT_CYCLES + T_SLACK
            and from_req is not None
            and NDMRESET_HALT_CYCLES <= from_req <= NDMRESET_HALT_CYCLES + T_SLACK
            and not halted,
            f"set_strobe_clk={set_clk} last_halt_request_clk={reqs[-1] if reqs else None} "
            f"core_rst_fall_clk={fall} wait={wait} from_last_request={from_req} expect both "
            f"{NDMRESET_HALT_CYCLES}..{NDMRESET_HALT_CYCLES + T_SLACK} halted_clk={halted[:4]}",
        )
        self._halt_pulses("T", [("request", set_clk, fall or self.clk, ONE)])
        self.logger.info(
            "INFO-NDM-TIMEOUT-INFLIGHT in_flight_at_fall(aw_no_w,w_no_b,writes,lsu_reads,"
            "ifu_reads)=%s (logged)",
            c.inflight_at_fall[n_fall] if fell else None,
        )
        dut.smn_outbound_resp_hold_i.value = 0
        drained = await self._clocks_until(lambda: c.inflight() == 0 and c.lar == c.lr, DRAIN_BOUND)
        self.logger.info(
            "INFO-NDM-TIMEOUT-DRAIN held responses taken in reset=%d in_flight=%s",
            int(drained),
            c.snap(),
        )
        await RisingEdge(dut.clk_i)
        await self._restart_and_sba("T", mark)

    # ---------------------------------------------------------------- scenario
    async def run_scenario(self) -> None:
        self.seed = self.random_seed()
        self.rng = SepSeededRng(self.seed)
        self.failures: list[str] = []
        self.n_checks = 0
        self.clk = 0
        self._stop = False
        self.strobes: list[int] = []
        self.core = _Core()
        self.leg = "-"
        self.logger.info(
            "ENV boot_bound=%d inflight_settle=%d q_hold=%d fall_bound=%d t_slack=%d "
            "w_wait=%d wdt_hold=%d wl_left=%d dbg_pulse=%d ndmreset_halt_cycles=%d tck_ns=%d",
            BOOT_BOUND,
            INFLIGHT_SETTLE,
            Q_HOLD,
            FALL_BOUND,
            T_SLACK,
            W_WAIT,
            WDT_HOLD,
            WL_LEFT,
            DBG_PULSE,
            NDMRESET_HALT_CYCLES,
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
                not st & (DMSTATUS_ALLHAVERESET | DMSTATUS_ANYHAVERESET),
                f"dmstatus=0x{st:08x}",
            )
            await self._leg_quiesce("Q")
            await self._leg_quiesce("R")
            await self._leg_early_clear()
            await self._leg_cpu_reset("W")
            await self._leg_cpu_reset("W2")
            await self._leg_cpu_reset("WL")
            await self._leg_haltreq()
            await self._leg_dm_clear("DA")
            await self._leg_dm_clear("DR")
            await self._leg_timeout()
            r_last = lambda: sum(1 for b in self.rsp.since(0, "r") if b.fields.get("last"))  # noqa: E731
            counts = lambda: (  # noqa: E731
                self.out.count(0, "aw"),
                self.out.count(0, "w"),
                self.rsp.count(0, "b"),
                self.out.count(0, "ar"),
                r_last(),
            )
            balanced = await self._clocks_until(
                lambda: len(set(counts()[:3])) == 1 and counts()[3] == counts()[4], DRAIN_BOUND
            )
            n_aw, n_w, n_b, n_ar, n_r = counts()
            self._grade(
                "CHK-NDM-BALANCE",
                balanced and n_ar > 0,
                f"outbound aw={n_aw} w={n_w} b={n_b} ar={n_ar} r_last={n_r} expect aw=w=b and "
                f"ar=r_last>0 on one clock within {DRAIN_BOUND} clk_i cycles",
            )
        finally:
            self._stop = True
            await RisingEdge(dut.clk_i)
            dut.dmi_core_enable_i.value = 0
            await self.out.stop()
            await self.rsp.stop()
        if self.failures:
            raise AssertionError("; ".join(self.failures))
        self.result_pass(TEST, self.seed, self.n_checks)
