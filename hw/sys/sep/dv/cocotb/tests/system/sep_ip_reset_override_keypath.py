# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Key-path legs of ``sep_ip_reset_override_matrix_test`` (shards 2 and 3).

Shard 2 and shard 3 run the ``km_rom_iso`` KM ROM (``tests/km_fw/km_rom_iso.S``)
as an access server on the Key Manager key bus and reset one end of a key path
through its per-IP JTAG override while a key-bus access to that destination is
open.

Specification (graded):

* ``hw/sys/sep/doc/clk_rst.adoc`` (Reset Architecture) and
  ``hw/sys/sep/doc/reset_controller.adoc`` (output list of
  ``sep_crypto_gated_rst_no``, and Isolation and Reset Sequencing, last
  paragraph): the per-IP JTAG overrides, the Key Manager one included, drive the
  domain reset without the software-request isolation sequence.
* ``hw/sys/sep/doc/reset_controller.adoc`` (Resetting the Key Manager): the Key
  Manager reset drives its warm reset, which restarts its CPU.

Not stated by any specification, so logged as INFO only: the response an access
receives when the Key Manager side of its key path is reset while the access is
open, whether a later access may receive it, and whether the KM CPU may wait
forever. ``key_manager/doc/architecture.adoc`` (Reset) gives the warm reset no
completion or cancellation guarantee for an accelerator transaction, and
``clk_rst.adoc`` keeps the JTAG override paths separate from software recovery.

Aim. Every timed reset edge is placed from the KM-KEYREG tap (the CPU-interface
handshakes, request buffers, dispatch and response terms of the five key CSR
blocks) and the measured latency from the start of the IC_RESET scan, or of the
TRST pulse, to the reset edge. A first attempt measures the latency; a miss
corrects it. An aim at an open read or write (both shards) also reads from the
tap record the loop phase at which the KM warm reset really fell, removes the
error between that phase and the placed one, and aims at the next phase of the
loop period not yet observed, so the attempts cover every phase of the period
(at most period + 2 attempts) whatever the simulator-dependent skew of the loop.
The aim at an AW with no W and the engine override aim (shard 2) step the edge
by one clock after a miss, at most four attempts. Each condition row logs
``CTRL-KOV-<row>-<DEST>`` with the clock it was seen on, or
``CTRL-MISSING KOV-<row>-<DEST>``.

A missing required row fails the leaf (``docs/SEP_VPLAN.adoc``, "A missing
control fails the leaf"). In shard 2 the required rows are ``STRAND-R`` and
``STRAND-B`` of each destination: a Key Manager override reset the KM with a
read, and with a write, of that key CSR open. The rows of the access after a
stranded state, ``AW-WAIT`` and ``W-ALONE`` are logged as stimulus reach. In
shard 3 every row is required: every destination and order runs a sequence of
three graded Key Manager overrides, and no stranded access after the attempts, a
step with an unplanned outcome, or no wait on the fourth access fails the leaf.
After a leg that leaves a key path with a stranded request or response, an
``rst_ni`` pulse returns every block on the path to reset (the isolate stages
run on ``rst_ni``).
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_ic_reset_tdr import tdr_word
from env.sep_reset_taps import ISO_BENCH, SepResetTaps
from env.sep_seeded_rng import SepSeededRng
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_crypto_reset_iso_seq import RST_KM, SW_RESET_N
from seq_lib.sep_km_iso_rom import (
    BOOT_MARK,
    DESTS,
    KM_MAP,
    LOOP_MARK,
    LOOP_SEL,
    SINGLE_LOAD,
    SINGLE_STORE,
    STORE_LOOP_MARK,
    STORE_LOOP_SEL,
    KmDest,
    await_iso_word,
    post_iso_word,
)
from seq_lib.sep_km_mem_smoke_seq import sep_km_release_seq

# KM-KEYREG tap bits, one ``km_keyreg_<name>_o[4:0]`` vector each (index = KmDest.tap).
KEYREG = (
    "arvalid",
    "arready",
    "awvalid",
    "awready",
    "wvalid",
    "wready",
    "rvalid",
    "rready",
    "bvalid",
    "bready",
    "arbuf",
    "awbuf",
    "wbuf",
    "prev_rd",
    "ar_accept",
    "aw_accept",
    "resp_acked",
)
_K = {n: i for i, n in enumerate(KEYREG)}
KM_PORT = "km_jtag_rst_n"
KM_DOMAIN = tuple(
    ISO_BENCH.index(p) for p in ("km_otbn", "km_aes", "km_hmac", "km_kmac", "km_abr", "km_efuse")
)
KM_MASK = sum(1 << s for s in KM_DOMAIN)
KM_SRAM_BASE = KM_MAP["KEY_MANAGER_SRAM_BASE_ADDR"]
BOOT_WORD = (0xB1 << 24) | BOOT_MARK

# Environment choices (clk_i cycles unless named otherwise).
SETTLE = 4  # after a reset edge, before a window closes
KM_HOLD = 16  # override held after the KM warm reset falls
ENG_HOLD = 8  # override held after an engine reset falls (calibration pulse)
EDGE_BOUND = 2_000  # a reset edge after its scan or TRST
BOOT_BOUND = 20_000  # the ROM restart after a release
HANG_BOUND = 3_000  # a single ROM leg that does not publish in this time is hung
MEASURE_BOUND = 2_000  # loop iterations measured before an aim
MEASURE_EVENTS = 6
ATTEMPTS = 4
STEP = (0, 1, -1, 2)  # edge step per attempt once the latency is exact
KOV_SALT = 0x4B4F_5650

NEG_NOISO = "sep_neg_kov_noiso"
NEG_ENG_NOISO = "sep_neg_kov_eng_noiso"
NEG_RESTART = "sep_neg_kov_restart"

SPEC_SILENT = (
    "no specification states it (key_manager/doc/architecture.adoc Reset: no completion "
    "or cancellation guarantee for an accelerator transaction; sep/doc/clk_rst.adoc: JTAG "
    "overrides skip isolation and are separate from software recovery)"
)


@dataclass
class Sample:
    cycle: int
    wrst: int  # KM rst_warm_sync_n
    kmg: int  # KM gated reset (sep_reset_ctrl output)
    req: int  # isolate request vector
    iso: int  # isolate-complete vector
    ip: int  # ip_rst_n[6:0]
    kmw: int  # KM data store to KM SRAM word0 on this clock
    kr: tuple[int, ...]  # KM-KEYREG vectors in KEYREG order
    nif: int  # km_keyreg_inflight_o (2 bits per destination)

    def b(self, name: str, i: int) -> int:
        return (self.kr[_K[name]] >> i) & 1 if self.kr else 0

    def inflight(self, i: int) -> int:
        return (self.nif >> (2 * i)) & 3


class KeyTap:
    """Per-clock read of the KM-KEYREG, reset, isolate and KM-FETCH taps (read only).

    A sample is taken in the read-only phase after each rising edge, so it holds
    the values the flops take at the next edge. An unknown value records None.
    """

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cycle = 0
        self.s: list[Sample | None] = []
        self.taps = SepResetTaps(self.dut)
        self._task = None

    def start(self) -> "KeyTap":
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self) -> None:
        if self._task is not None:
            self._task.kill()
            self._task = None

    def _read(self) -> Sample:
        dut, rd = self.dut, self.test.rd
        cond = rd(dut.km_cond_rst_probe_o)
        kr = tuple(rd(getattr(dut, f"km_keyreg_{n}_o")) for n in KEYREG)
        kmw = int(
            rd(dut.km_mem_valid_o) == 1
            and rd(dut.km_mem_instr_o) == 0
            and rd(dut.km_mem_wstrb_o) != 0
            and rd(dut.km_mem_addr_o) == KM_SRAM_BASE
        )
        ip = self.taps.ip_rst_n_now()
        if ip is None:
            raise AssertionError("ip_rst_n unknown")
        return Sample(
            cycle=self.cycle,
            wrst=cond & 1,
            kmg=rd(dut.km_gated_rst_n_probe_o),
            req=rd(dut.crypto_isolate_req_probe_o),
            iso=rd(dut.crypto_isolated_probe_o),
            ip=ip,
            kmw=kmw,
            kr=kr,
            nif=rd(dut.km_keyreg_inflight_o),
        )

    async def _run(self) -> None:
        clk = self.dut.clk_i
        while True:
            await RisingEdge(clk)
            await ReadOnly()
            self.cycle += 1
            try:
                self.s.append(self._read())
            except AssertionError:
                self.s.append(None)


@dataclass
class Pulse:
    start: int
    fall: int
    release: int
    rise: int


class SepKeyPathLegs:
    """The shard 2 and 3 legs. ``test`` is the running leaf; it grades through ``_chk``."""

    def __init__(self, test, tdr) -> None:
        self.t = test
        self.tdr = tdr
        self.dut = cocotb.top
        self.log = test.logger
        self.rng = SepSeededRng(test.random_seed() ^ KOV_SALT)
        self.leg = 0
        self.l_km: int | None = None  # scan start -> KM warm reset fall
        self.l_ea: int | None = None  # scan start -> engine reset fall
        self.d_scan: int | None = None  # scan start -> scan end
        self.l_er: int | None = None  # TRST start -> engine reset rise
        self.aim_tries = 0  # attempts of the last aimed_strand
        self.staged: str | None = None  # port whose value 0 is loaded with its enable idle
        self.neg = {n: n in cocotb.plusargs for n in (NEG_NOISO, NEG_ENG_NOISO, NEG_RESTART)}
        for n, on in self.neg.items():
            if on:
                self.log.info(
                    "INFO-NEG-CONTROL: +%s is set; the first matching pulse is the control", n
                )
        self.trst_ps = int(round(2 * test.cfg.sys_clk_period_ns * 1000))

    # ---- clocks -------------------------------------------------------------
    async def at(self, cycle: int) -> None:
        """Return at the falling edge after sample ``cycle`` (now if already later)."""
        clk = self.dut.clk_i
        await FallingEdge(clk)
        while self.tap.cycle < cycle:
            await FallingEdge(clk)

    async def cycles(self, n: int) -> None:
        await self.at(self.tap.cycle + n)

    async def wait_until(self, pred, what: str, bound: int = EDGE_BOUND) -> int:
        start = self.tap.cycle
        while True:
            for x in self.tap.s[start:]:
                if x is not None and pred(x):
                    return x.cycle
            if self.tap.cycle - start > bound:
                raise AssertionError(f"{what}: not seen within {bound} clocks")
            await FallingEdge(self.dut.clk_i)

    # ---- KM ROM -------------------------------------------------------------
    async def post(self, tag: str, word: int) -> None:
        await post_iso_word(self.t, tag, word)
        self.leg = (self.leg + 1) & 0xFF

    async def leg_done(self, what: str, bound: int, must: bool = True) -> int | None:
        return await await_iso_word(self.t, self.leg, what, bound, must=must)

    async def start_loop(self, d: KmDest, store: bool) -> None:
        word = (d.key_addr | STORE_LOOP_SEL) if store else (d.load_addr | LOOP_SEL)
        await self.post(f"{d.name}_{'store' if store else 'load'}_loop", word)
        got = await self.leg_done(f"{d.name} loop", BOOT_BOUND)
        mark = STORE_LOOP_MARK if store else LOOP_MARK
        if got & 0xFF != mark:
            raise AssertionError(
                f"KM image loop marker: word0=0x{got:08x}, want low byte 0x{mark:02x}"
            )

    async def cold_restart(self, why: str) -> None:
        """rst_ni pulse, then KM release and ROM boot. Not graded; returns every block to reset."""
        self.log.info("INFO-KOV-CLEANUP: rst_ni pulse (%s)", why)
        await self.t.pulse_rst_ni(hold_cycles=16, sram_init=False)
        await self.t.start_seq(sep_km_release_seq("kov_km_release"))
        start = self.tap.cycle
        await self.wait_until(
            lambda x: x.cycle > start and x.kmw, "ROM boot store after rst_ni", BOOT_BOUND
        )
        await self.cycles(2)
        word = self.t.rd(self.dut.km_sram_word0_o)
        if word != BOOT_WORD:
            raise AssertionError(
                f"KM ROM boot after rst_ni: word0=0x{word:08x}, want 0x{BOOT_WORD:08x}"
            )
        self.leg = 0

    # ---- SW_RESET_N (negative controls only) --------------------------------
    async def _sw_bit(self, bit: int, value: int) -> None:
        rd = SepAxiAccessSeq("kov_swrst_rd", op=SepAxiOp.READ, addr=SW_RESET_N, size=2)
        await self.t.start_seq(rd)
        cur = int(rd.rdata) & 0xFFFF_FFFF
        want = (cur | (1 << bit)) if value else (cur & ~(1 << bit))
        wr = SepAxiAccessSeq("kov_swrst_wr", op=SepAxiOp.WRITE, addr=SW_RESET_N, wdata=want, size=2)
        await self.t.start_seq(wr)
        assert wr.resp_ok, "SW_RESET_N write not OKAY"

    # ---- pulses -------------------------------------------------------------
    async def stage(self, port: str) -> None:
        """Load value 0 of ``port`` with its enable idle, so the aimed scan moves the enable alone."""
        await self.tdr.capture_shift_update(tdr_word(hold=(port,)))
        self.staged = port

    async def _override(self, port: str, start: int | None) -> int:
        """Apply value 0 on ``port`` with a scan at clock ``start`` (now if None); returns its start."""
        if self.staged != port:
            await self.stage(port)
        await self.at(self.tap.cycle + 1 if start is None else start)
        s0 = self.tap.cycle
        captured = await self.tdr.capture_shift_update(tdr_word(apply=(port,), hold=(port,)))
        stage = tdr_word(hold=(port,))
        line = f"port={port} captured=0x{captured:05x} stage=0x{stage:05x}"
        if captured != stage:
            raise AssertionError(f"CTRL-MISSING KOV-STAGED: {line}")
        self.log.info("CTRL-KOV-STAGED: %s", line)
        return s0

    async def _trst(self) -> None:
        """Release every override with a TRST pulse, which also clears a staged value."""
        await self.tdr.trst_pulse(self.trst_ps)
        self.staged = None

    async def km_pulse(self, start: int | None, tag: str) -> Pulse:
        """KM override pulse: scan at ``start``, hold, TRST release; grades NOISO and RESTART."""
        neg_iso = self.neg.pop(NEG_NOISO, False)
        neg_rst = self.neg.pop(NEG_RESTART, False)
        if neg_iso:
            s0 = self.tap.cycle
            await self._sw_bit(RST_KM, 0)
        else:
            s0 = await self._override(KM_PORT, start)
        fall = await self.wait_until(
            lambda x: x.cycle > s0 and x.wrst == 0, f"KM warm reset fall ({tag})"
        )
        await self.at(fall + KM_HOLD)
        rel = self.tap.cycle
        if neg_iso:
            await self._sw_bit(RST_KM, 1)
        elif not neg_rst:
            await self._trst()
        else:
            self.log.info("INFO-NEG-CONTROL: +%s holds the KM override (%s)", NEG_RESTART, tag)
        try:
            rise = await self.wait_until(
                lambda x: x.cycle > rel and x.kmg == 1, f"KM gated reset release ({tag})"
            )
        except AssertionError:
            rise = -1
        await self.cycles(SETTLE)
        win = self.tap.s[s0 : self.tap.cycle]
        xz = sum(1 for x in win if x is None)
        req = iso = 0
        low = 0
        for x in win:
            if x is not None:
                req |= x.req & KM_MASK
                iso |= x.iso & KM_MASK
                low += 1 - x.kmg
        self.t._chk(
            "CHK-KOV-NOISO",
            xz == 0 and req == 0 and iso == 0 and low > 0,
            f"{tag}: KM override from clock {s0}, KM warm reset fell at {fall}, released at "
            f"{rise}; KM-domain isolate request OR=0x{req:04x} isolated OR=0x{iso:04x} "
            f"(want 0, 0) over {len(win)} clocks, km_gated_rst_n low clocks={low} (want >0), "
            f"unknown clocks={xz}",
        )
        boot = None
        if rise >= 0:
            try:
                boot = await self.wait_until(
                    lambda x: x.cycle > rise and x.kmw, f"ROM boot store ({tag})", BOOT_BOUND
                )
            except AssertionError:
                boot = None
        word = None
        if boot is not None:
            await self.cycles(2)
            word = self.t.rd(self.dut.km_sram_word0_o)
        self.t._chk(
            "CHK-KOV-RESTART",
            boot is not None and word == BOOT_WORD,
            f"{tag}: after the KM override release at clock {rise} the KM ROM stored KM SRAM "
            f"word0 at clock {boot} (bound {BOOT_BOUND}) and it reads "
            f"{'none' if word is None else f'0x{word:08x}'} (want the boot word "
            f"0x{BOOT_WORD:08x})",
        )
        self.leg = 0
        if self.l_km is None:
            self.l_km = fall - s0
        return Pulse(s0, fall, rel, rise)

    async def eng_pulse(self, d: KmDest, start: int, release: int | None, tag: str) -> Pulse:
        """Engine override: scan at ``start``, TRST at ``release`` or after ENG_HOLD."""
        bit = d.rst_bit
        neg = self.neg.pop(NEG_ENG_NOISO, False)
        if neg:
            s0 = self.tap.cycle
            await self._sw_bit(bit, 0)
        else:
            s0 = await self._override(d.jtag_port, start)
        e = self.tap.cycle
        if release is None:
            fall = await self.wait_until(
                lambda x: x.cycle > s0 and not (x.ip >> bit) & 1, f"{d.name} reset fall ({tag})"
            )
            release = fall + ENG_HOLD
        await self.at(release)
        r0 = self.tap.cycle
        if neg:
            await self._sw_bit(bit, 1)
        else:
            await self._trst()
        rise = await self.wait_until(
            lambda x: x.cycle > r0 and (x.ip >> bit) & 1, f"{d.name} reset release ({tag})"
        )
        await self.cycles(SETTLE)
        win = self.tap.s[s0 : self.tap.cycle]
        lows = [x.cycle for x in win if x is not None and not (x.ip >> bit) & 1]
        mask = (1 << d.stage) | (1 << ISO_BENCH.index(f"host_{d.name}"))
        req = iso = 0
        for x in win:
            if x is not None:
                req |= x.req & mask
                iso |= x.iso & mask
        xz = sum(1 for x in win if x is None)
        self.t._chk(
            "CHK-KOV-ENG-NOISO",
            xz == 0 and req == 0 and iso == 0 and bool(lows),
            f"{tag}: {d.name} override from clock {s0}, reset low clocks {lows[:1]}..{lows[-1:]} "
            f"({len(lows)} clocks, want >0), released at {rise}; host and KM path isolate "
            f"request OR=0x{req:04x} isolated OR=0x{iso:04x} (want 0, 0), unknown clocks={xz}",
        )
        if self.l_ea is None and lows:
            self.l_ea, self.d_scan, self.l_er = lows[0] - s0, e - s0, rise - r0
            self.log.info(
                "ENV-KOV engine override latencies: scan start->reset fall=%d scan=%d "
                "TRST start->release=%d clocks",
                self.l_ea,
                self.d_scan,
                self.l_er,
            )
        return Pulse(s0, lows[0] if lows else -1, r0, rise)

    # ---- loop measurement -----------------------------------------------------
    def _events(self, d: KmDest, start: int) -> dict[str, list[int]]:
        i = d.tap
        ev: dict[str, list[int]] = {k: [] for k in ("ar", "r", "aw", "w", "awacc", "b")}
        for x in self.tap.s[start:]:
            if x is None:
                continue
            if x.b("arvalid", i) and x.b("arready", i):
                ev["ar"].append(x.cycle)
            if x.b("rvalid", i) and x.b("rready", i):
                ev["r"].append(x.cycle)
            if x.b("awvalid", i) and x.b("awready", i):
                ev["aw"].append(x.cycle)
            if x.b("wvalid", i) and x.b("wready", i):
                ev["w"].append(x.cycle)
            if x.b("aw_accept", i):
                ev["awacc"].append(x.cycle)
            if x.b("bvalid", i) and x.b("bready", i):
                ev["b"].append(x.cycle)
        return ev

    async def measure(self, d: KmDest, key: str) -> tuple[dict[str, list[int]], int]:
        start = self.tap.cycle
        while len(self._events(d, start)[key]) < MEASURE_EVENTS:
            if self.tap.cycle - start > MEASURE_BOUND:
                raise AssertionError(
                    f"{d.name}: fewer than {MEASURE_EVENTS} {key} handshakes at the key CSR "
                    f"block within {MEASURE_BOUND} clocks; the ROM loop is not running"
                )
            await FallingEdge(self.dut.clk_i)
        ev = self._events(d, start)
        diffs = [b - a for a, b in zip(ev[key], ev[key][1:])]
        period = max(set(diffs), key=diffs.count)
        if len(set(diffs)) != 1:
            self.log.info("INFO-KOV-PERIOD %s %s diffs=%s; using %d", d.name, key, diffs, period)
        return ev, period

    # ---- key-reg state ------------------------------------------------------
    def state(self, d: KmDest) -> str:
        x = next((y for y in reversed(self.tap.s) if y is not None and y.kr is not None), None)
        if x is None:
            return "unknown"
        i = d.tap
        return (
            f"arbuf={x.b('arbuf', i)} awbuf={x.b('awbuf', i)} wbuf={x.b('wbuf', i)} "
            f"rvalid={x.b('rvalid', i)} bvalid={x.b('bvalid', i)} in_flight={x.inflight(i)}"
        )

    def now(self, d: KmDest) -> Sample:
        return next(y for y in reversed(self.tap.s) if y is not None and y.kr is not None)

    def hits(self, d: KmDest, start: int, row: str) -> list[int]:
        """Clocks from ``start`` on which the condition row of ``d``'s key CSR block holds.

        A row inside the block's ``always_ff`` else branch also needs its reset high.
        """
        i, bit = d.tap, d.rst_bit
        out = []
        for x in self.tap.s[start:]:
            if x is None or not (x.ip >> bit) & 1:
                continue
            ok = {
                "AW-WAIT": x.b("awvalid", i) and not x.b("awready", i),
                "AR-WAIT": x.b("arvalid", i) and not x.b("arready", i),
                "W-WAIT": x.b("wvalid", i) and not x.b("wready", i),
                "ACC-ACK-R": x.b("ar_accept", i)
                and not x.b("aw_accept", i)
                and x.b("resp_acked", i),
                "ACC-ACK-W": x.b("aw_accept", i)
                and not x.b("ar_accept", i)
                and x.b("resp_acked", i),
                "W-ALONE": (
                    not x.b("awbuf", i)
                    and x.b("wbuf", i)
                    and x.inflight(i) < 2
                    and not (x.b("arbuf", i) and not x.b("prev_rd", i))
                ),
            }[row]
            if ok:
                out.append(x.cycle)
        return out

    def ctrl(
        self, row: str, d: KmDest, cyc: list[int], detail: str, *, required: bool = False
    ) -> bool:
        """Log one condition row. A ``required`` row that was not seen fails the leaf."""
        tag = f"KOV-{row}-{d.name.upper()}"
        if cyc:
            self.log.info("CTRL-%s: row seen on clocks %s; %s", tag, cyc[:4], detail)
            return True
        line = f"CTRL-MISSING {tag}: row not seen; {detail}"
        if required:
            self.log.error(line)
            raise AssertionError(line)
        self.log.info(line)
        return False

    # ---- aimed KM pulse -----------------------------------------------------
    def _classify(self, d: KmDest) -> str:
        x = self.now(d)
        i = d.tap
        if x.b("awbuf", i) and not x.b("wbuf", i):
            return "aw_alone"
        if x.b("rvalid", i) and x.inflight(i) == 1 and not x.b("rready", i):
            return "strand_r"
        if x.b("bvalid", i) and x.inflight(i) == 1 and not x.b("bready", i):
            return "strand_b"
        if x.inflight(i) or x.b("arbuf", i) or x.b("awbuf", i) or x.b("wbuf", i):
            return "dirty"
        return "clean"

    def _phase(self, d: KmDest, key: str, since: int, at: int) -> int | None:
        """Clocks from the last ``key`` event of ``d`` at or before clock ``at`` to ``at``."""
        prev = [c for c in self._events(d, since)[key] if c <= at]
        return at - prev[-1] if prev else None

    async def aimed_strand(
        self, d: KmDest, want: str, accept: tuple[str, ...], *, sweep: bool = False
    ) -> str | None:
        """KM override pulses aimed at an open access of the ROM loop; returns the state reached.

        ``want`` picks the window: ``strand_r`` from a load's AR handshake to its R
        handshake, ``strand_b`` from a store's dispatch to its B handshake,
        ``aw_alone`` from a store's AW handshake to its W handshake. Any state in
        ``accept`` ends the attempts.

        Every attempt reads, from the tap record, the phase at which the KM warm
        reset really fell: the clocks from the last window-opening handshake at
        or before the fall. Without ``sweep`` the attempts step the edge by
        ``STEP`` (at most ``ATTEMPTS``). With ``sweep`` the next attempt subtracts
        the observed phase error (the skew between the placed and the observed
        phase, whatever its cause) and aims at each phase of the loop period not
        yet observed, starting at the window middle; at most period + 2
        attempts.
        """
        store = want != "strand_r"
        lo_key, hi_key = {
            "strand_r": ("ar", "r"),
            "strand_b": ("awacc", "b"),
            "aw_alone": ("aw", "w"),
        }[want]
        tried: set[int] = set()
        skew = 0
        n = 0
        limit = ATTEMPTS
        self.aim_tries = 0
        while n < limit:
            n += 1
            self.aim_tries = n
            await self.start_loop(d, store)
            await self.stage(KM_PORT)
            ev, period = await self.measure(d, "aw" if store else "ar")
            lo = ev[lo_key][-2]
            hi = next((c for c in ev[hi_key] if c >= lo), lo)
            base = max(1, (hi - lo + 1) // 2)
            if sweep:
                limit = period + 2
                order = [base] + [base + s * k for k in range(1, period) for s in (1, -1)]
                aim = next((q % period for q in order if q % period not in tried), base)
                off = aim - skew
            else:
                aim = base + STEP[n - 1]
                off = aim
            target = lo + off
            lat = self.l_km
            while target - lat <= self.tap.cycle + 4:
                target += period
            p = await self.km_pulse(target - lat, f"{d.name} {want} attempt {n}")
            err = p.fall - target
            self.l_km = lat + err
            got = self._classify(d)
            phase = self._phase(d, lo_key, lo, p.fall)
            self.log.info(
                "INFO-KOV-AIM %s %s attempt=%d window=[%d,%d] period=%d target_fall=%d fall=%d "
                "latency_err=%d aim_phase=%d fall_phase=%s state=%s (%s)",
                d.name,
                want,
                n,
                lo,
                hi,
                period,
                target,
                p.fall,
                err,
                aim % period,
                phase,
                got,
                self.state(d),
            )
            if got in accept:
                return got
            if got != "clean":
                await self.cold_restart(f"{d.name} {want} miss left {got}")
            if sweep and phase is not None:
                tried.add(phase % period)
                skew = (phase - off - err + period // 2) % period - period // 2
        return None

    # ---- shard 2 ------------------------------------------------------------
    async def _follow(self, d: KmDest, got: str) -> None:
        """One single access after a stranded state; logs the CTRL rows and the INFO line."""
        mark = self.tap.cycle
        if got == "strand_r":
            await self.post(f"{d.name}_load_after_strand", d.load_addr | SINGLE_LOAD)
            rows = ("ACC-ACK-R",)
        else:
            await self.post(f"{d.name}_store_after_{got}", d.key_addr | SINGLE_STORE)
            rows = ("ACC-ACK-W",) if got == "strand_b" else ("AW-WAIT",)
        word = await self.leg_done(f"{d.name} access after {got}", HANG_BOUND, must=False)
        for row in rows:
            self.ctrl(row, d, self.hits(d, mark, row), f"after {got}; key CSR {self.state(d)}")
        data = self.t.rd(self.dut.km_sram_probe_o, 0xFFFF_FFFF << 32, allow_unknown=True) >> 32
        self.log.info(
            "INFO-KOV-%s-%s: the access the ROM issued after the KM override %s; word0=%s "
            "word1=0x%08x key CSR after it: %s; %s",
            {"strand_r": "STALE-R", "strand_b": "STALE-B", "aw_alone": "AW-PAIR"}[got],
            d.name.upper(),
            "completed" if word is not None else f"did not complete within {HANG_BOUND} clocks",
            "none" if word is None else f"0x{word:08x}",
            data,
            self.state(d),
            SPEC_SILENT,
        )
        await self.cold_restart(f"{d.name} after {got}")

    async def _required_strand(self, d: KmDest, want: str, accept: tuple[str, ...]) -> str:
        """Reset the KM with a ``want`` access of ``d`` open, then run the access after it.

        No state of ``accept`` over every loop phase fails the leaf. Returns the state reached.
        """
        row = {"strand_r": "STRAND-R", "strand_b": "STRAND-B"}[want]
        got = await self.aimed_strand(d, want, accept, sweep=True)
        if got in (want, None):
            self.ctrl(
                row,
                d,
                [self.now(d).cycle] if got else [],
                f"{'open access kept' if got else f'no {want} state'} after {self.aim_tries} "
                f"attempts over the loop phases; key CSR {self.state(d)}",
                required=True,
            )
        await self._follow(d, got)
        return got

    async def _w_alone(self, d: KmDest) -> None:
        """Engine override release aimed between a store's AW and W handshakes."""
        bias = 0
        for n in range(1, ATTEMPTS + 1):
            await self.start_loop(d, True)
            await self.stage(d.jtag_port)
            ev, period = await self.measure(d, "aw")
            a = ev["aw"][-2]
            prev_b = max((c for c in ev["b"] if c < a), default=a - period)
            gap = max(0, a - prev_b - 1)
            f_r = a + 1 + bias
            f_a = f_r - 1 - min(2, gap)
            while f_a - self.l_ea <= self.tap.cycle + 4:
                f_a += period
                f_r += period
            s_a = f_a - self.l_ea
            s_r = max(f_r - self.l_er, s_a + self.d_scan + 1)
            mark = self.tap.cycle
            p = await self.eng_pulse(d, s_a, s_r, f"{d.name} AW-to-W release attempt {n}")
            hit = self.hits(d, mark, "W-ALONE")
            err = p.rise - f_r
            self.log.info(
                "INFO-KOV-AIM %s w_alone attempt=%d aw=%d prev_b=%d target_fall=%d fall=%d "
                "target_rise=%d rise=%d err=%d hit=%s (%s)",
                d.name,
                n,
                a,
                prev_b,
                f_a,
                p.fall,
                f_r,
                p.rise,
                err,
                hit[:2],
                self.state(d),
            )
            if hit:
                self.ctrl("W-ALONE", d, hit, f"engine reset released at {p.rise}; {self.state(d)}")
                await self.cycles(HANG_BOUND // 4)
                ev = self._events(d, p.rise)
                self.log.info(
                    "INFO-KOV-W-ALONE-HANG-%s: in the %d clocks after the engine reset released, "
                    "the store whose AW the reset dropped: %s; new AW handshakes=%d; "
                    "key CSR %s; %s",
                    d.name.upper(),
                    self.tap.cycle - p.rise,
                    f"B at clock {ev['b'][0]}" if ev["b"] else "no B",
                    len(ev["aw"]),
                    self.state(d),
                    SPEC_SILENT,
                )
                await self.cold_restart(f"{d.name} after W-ALONE")
                return
            self.l_er += err if err else 0
            bias += STEP[n % len(STEP)] if not err else 0
            await self.cold_restart(f"{d.name} W-ALONE miss")
        self.ctrl("W-ALONE", d, [], f"{ATTEMPTS} attempts; {self.state(d)}")

    async def shard_keypath(self, dests: list[KmDest]) -> None:
        """Shard 2: the STRAND-R, STRAND-B, AW-WAIT and W-ALONE rows of each key CSR block."""
        first = dests[0]
        self.log.info(
            "INFO-KOV calibration: KM override and %s override with the ROM idle", first.name
        )
        await self.km_pulse(None, "calibration")
        self.log.info(
            "ENV-KOV KM override latency: scan start->KM warm reset fall=%d clocks", self.l_km
        )
        await self.eng_pulse(first, self.tap.cycle + 1, None, f"{first.name} calibration")
        for d in dests:
            await self._required_strand(d, "strand_r", ("strand_r",))
            got = await self._required_strand(d, "strand_b", ("strand_b", "aw_alone"))
            if got == "aw_alone":
                await self._required_strand(d, "strand_b", ("strand_b",))
            else:
                got = await self.aimed_strand(d, "aw_alone", ("aw_alone",))
                if got:
                    await self._follow(d, got)
                else:
                    self.ctrl("AW-WAIT", d, [], f"no aw_alone state after {ATTEMPTS} attempts")
            await self._w_alone(d)

    # ---- shard 3 ------------------------------------------------------------
    async def _step(self, d: KmDest, op: int, tag: str, hang: bool) -> bool:
        """Post one single access; return True when the ROM leg completed."""
        addr = d.load_addr if op == SINGLE_LOAD else d.key_addr
        await self.post(f"{d.name}_{tag}", addr | op)
        word = await self.leg_done(f"{d.name} {tag}", HANG_BOUND, must=False)
        done = word is not None
        self.log.info(
            "INFO-KOV-SEQ-%s %s: ROM leg %s (%s); key CSR %s; %s",
            d.name.upper(),
            tag,
            "completed" if done else f"hung for {HANG_BOUND} clocks",
            "expected" if done != hang else "not the planned outcome",
            self.state(d),
            SPEC_SILENT,
        )
        return done

    async def _three_reset(self, d: KmDest, read_first: bool) -> None:
        """AR-WAIT (read_first) or W-WAIT: three KM warm resets, each while a key access waits."""
        a, b = (SINGLE_LOAD, SINGLE_STORE) if read_first else (SINGLE_STORE, SINGLE_LOAD)
        row = "AR-WAIT" if read_first else "W-WAIT"
        want = "strand_r" if read_first else "strand_b"
        got = await self.aimed_strand(d, want, (want,), sweep=True)
        if not got:
            self.ctrl(
                row,
                d,
                [],
                f"no {want} state after {self.aim_tries} attempts over every loop phase",
                required=True,
            )
        mark = self.tap.cycle
        plan = (
            (b, "x1", True),
            ("km", "km1", False),
            (a, "x2", False),
            (a, "x3", True),
            ("km", "km2", False),
        )
        for op, tag, hang in plan:
            if op == "km":
                await self.km_pulse(None, f"{d.name} {row} {tag}")
                continue
            done = await self._step(d, op, tag, hang)
            if done == hang:
                self.ctrl(
                    row,
                    d,
                    [],
                    f"step {tag} {'completed' if done else 'hung'}; stopped",
                    required=True,
                )
        m4 = self.tap.cycle
        await self._step(d, a, "x4", True)
        self.ctrl(
            row,
            d,
            self.hits(d, m4, row),
            f"fourth access; key CSR {self.state(d)}",
            required=True,
        )
        if not read_first:
            self.ctrl(
                "AW-WAIT",
                d,
                self.hits(d, mark, "AW-WAIT"),
                "in the three-reset sequence",
                required=True,
            )
        await self.cold_restart(f"{d.name} after {row}")

    async def shard_three_reset(self, dests: list[KmDest]) -> None:
        """Shard 3: the AR-WAIT and W-WAIT rows of each key CSR block."""
        await self.km_pulse(None, "calibration")
        self.log.info(
            "ENV-KOV KM override latency: scan start->KM warm reset fall=%d clocks", self.l_km
        )
        for d in dests:
            await self._three_reset(d, True)
            await self._three_reset(d, False)

    # ---- entry ----------------------------------------------------------------
    def order(self) -> list[KmDest]:
        order = list(DESTS)
        self.rng.shuffle(order)
        live = self.t.rd(self.dut.km_keyreg_live_o)
        out = [d for d in order if (live >> d.tap) & 1]
        skipped = [d.name for d in order if not (live >> d.tap) & 1]
        self.log.info(
            "DRAW kov_dest_order=%s skipped_no_key_csr=%s", [d.name for d in out], skipped
        )
        return out

    async def run(self, shard: int) -> None:
        self.tap = KeyTap(self.t).start()
        try:
            await self.t.start_seq(sep_km_release_seq("kov_km_release"))
            await self.wait_until(
                lambda x: x.kmw, "ROM boot store after the KM release", BOOT_BOUND
            )
            await self.cycles(2)
            word = self.t.rd(self.dut.km_sram_word0_o)
            if word != BOOT_WORD:
                raise AssertionError(
                    f"KM ROM boot: word0=0x{word:08x}, want 0x{BOOT_WORD:08x} "
                    "(+km_rom_hex=km_rom_iso.parhex missing?)"
                )
            dests = self.order()
            if shard == 2:
                await self.shard_keypath(dests)
            else:
                await self.shard_three_reset(dests)
        finally:
            self.tap.stop()
