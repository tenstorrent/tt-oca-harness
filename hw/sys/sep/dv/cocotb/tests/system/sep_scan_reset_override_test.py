# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Scan reset replaces the SEP reset nets only while test_en_i is high.

RAND-REP, no_cpu on ``lsu_stub_all_live`` with real fuse sense, VCS only (the
release phase is sub-cycle and the nets can hold X). The seed draws the low
width ``w`` of ``scan_rst_ni`` (4 to 64 ``clk_i`` cycles; the floor is an
environment choice) and its release ``phase`` (10 to 90 percent of the
``clk_i`` period after a ``clk_i`` rising edge). The cells, their order and the
strap values are the same on every seed.

Contract (``hw/sys/sep/doc/port_table.adoc``, ``test_en_i``, ``scan_rst_ni``,
``secure_tm_req_i``; ``hw/sys/sep/doc/reset_controller.adoc``, SEP Reset
Controller; ``hw/sys/sep/doc/clk_rst.adoc``, Reset Architecture;
``hw/sys/sep/doc/test_mode.adoc``, Entry and Exit):

* While ``test_en_i`` is high, ``scan_rst_ni`` replaces the 17 nets
  ``sep_reset_n``, ``sep_cpu_reset_n``, ``ip_rst_n[6:0]`` (each scan bypass
  mux), ``aon_rst_n``, ``km_cond_rst[1:0]``, ``refcnt_rst[1:0]``,
  ``refcnt_settle_rst``, ``sep_wdt_reset_n`` and ``efuse_rst_sync``. The reset
  controller section (``reset_controller.adoc:86``) lists all of them except
  ``refcnt_rst[1:0]``, ``refcnt_settle_rst`` and ``efuse_rst_sync``;
  ``sep_wdt_reset_n`` is the output of the scan bypass
  ``u_sep_wdt_rst_scan_bypass``, and with ``test_en_i`` low it is the 2-flop
  capture of ``wdt_rst_ni``, which ``rst_ni`` resets. ``refcnt_rst[1:0]`` are the
  ``clk_i`` and ``clk_ref_i`` reset synchronizer outputs of the reference
  counter; the ``scan_rst_ni`` port row ("Bypasses reset synchronizers during
  DFT") covers them. Their input reset is ``sep_reset_n``, which the scan
  reset also replaces, so they go low with or without the bypass; without it
  they rise only after their 16-flop synchronizer, which the check after the
  release catches. ``refcnt_settle_rst`` is the ``clk_i`` synchronizer output that
  resets the load-settled pulse of the reference counter; the same port row covers
  it. ``efuse_rst_sync`` is the output of the eFuse interface
  reset synchronizer; the same port row covers it, and
  ``hw/ip/efuse/doc/architecture.adoc:19-21`` states that while ``test_en_i``
  is high ``scan_rst_ni`` replaces that reset and its synchronizer flops. With
  ``test_en_i`` low it is high once fuse sense is done, ``ext_boot_seq_done_i``
  is high and ``rst_ni`` is high. ``sep_reset_n`` and ``aon_rst_n`` rise before the next
  edge of their own clock after the ``scan_rst_ni`` rise (the synchronizer is
  not in the path). With ``test_en_i`` low, ``scan_rst_ni`` has no effect.
* "Replaces" and "selects" (``reset_controller.adoc:85-87``,
  ``clk_rst.adoc:91-92``) make each net equal ``scan_rst_ni`` whatever its
  functional reset is, so with ``scan_rst_ni`` = 1 and ``test_en_i`` = 1 the 17
  nets stay high while ``rst_ni``, which is in the functional cone of every one
  of them, is low.
* ``test_en_i`` and ``secure_tm_req_i`` are separate ports: ``secure_tm_o``
  does not follow ``test_en_i``.
* The entropy-source rings stay off while ``test_en_i`` is high
  (``doc/integrator/src/smu-sep.adoc:173``;
  ``hw/ip/entropy_source/doc/architecture.adoc:73``; ``port_table.adoc:44``). With
  it low they follow ``RING_OSC_ENABLE``, whose RDL reset enables every ring.
* While ``test_en_i`` is high, ``scan_rst_ni`` also resets the two flops of the
  eFuse interface reset synchronizer, and ``test_en_i`` changes only while
  ``scan_rst_ni`` is low and the functional resets are stable
  (``hw/ip/efuse/doc/architecture.adoc:18-22``). So after ``test_en_i`` falls the
  reset stays low until the second ``clk_i`` edge.

``clk_wdt_i`` runs at 8 ``clk_i`` periods with a fixed phase of 5 percent of a
``clk_i`` period after a ``clk_i`` rising edge, so a ``clk_wdt_i`` edge never
falls on a ``clk_i`` edge or on the drawn release point. The hold interval H
(32 ``clk_i`` cycles, at least two ``clk_wdt_i`` periods) is a test parameter.

Checkers:
  CHK-SCAN-IDLE     test_en_i=0: the 17 nets stay high on every clk_i edge from
                    the scan_rst_ni fall to the end of the hold after its rise.
  CHK-SCAN-REPLACE  test_en_i=1: the 17 nets are low on every clk_i edge
                    while scan_rst_ni is low and high with scan_rst_ni=1;
                    sep_reset_n and aon_rst_n rise before the next clk_i and
                    clk_wdt_i edge. Other rise offsets: INFO-SCAN-OFFSET.
  CHK-STRAP-INDEP   secure_tm_o does not move across the test_en_i toggles, at
                    strap 1 and at strap 0.
  CHK-SCAN-OVERRIDE test_en_i=1 and scan_rst_ni=1: the 17 nets are high on every
                    clk_i edge from the rst_ni fall to the end of the hold
                    after its rise. Its control CTRL-SCAN-OVERRIDE-LIVE runs
                    first: with test_en_i=0 the same rst_ni pulse takes each of
                    the 17 nets low on at least one edge, so a net that rst_ni
                    does not move fails the leaf before the check.
  CHK-RING-TEST-OFF the shared sample-clock enable and the 12 noise-ring enables at
                    the ring array inputs (esrc_ring_ctrl_probe_o) read their RDL
                    reset value, all 1, with test_en_i=0 before leg B and after the
                    last cold reset, and all 0 on every clk_i edge of the hold with
                    test_en_i=1 and scan_rst_ni=1. One line per point. The detunes at
                    test_en_i=1 are logged only (INFO-RING-DETUNE).
  CHK-SCAN-EXIT     test_en_i falls on a clk_i falling edge with scan_rst_ni=0 and
                    the functional reset inputs high: efuse_rst_sync is 0 in that
                    time step and after the first clk_i rising edge, and 1 after the
                    second. Control CTRL-SCAN-EXIT: before the fall, test_en_i is 1,
                    scan_rst_ni is 0, rst_ni, fuse sense done and
                    ext_boot_seq_done_i are 1 and the net is 0.
CHK-SCAN-REPLACE, CHK-RING-TEST-OFF and CHK-SCAN-EXIT log each FAIL line and the leaf
fails after the last step.

Each stimulus has a CTRL line read at the ``u_dut`` input ports: CTRL-STRAP-INDEP
(the ``test_en_i`` values seen across each toggle sequence), CTRL-SCAN-IDLE and
CTRL-SCAN-REPLACE (the ``scan_rst_ni`` low edges, ``test_en_i`` and ``rst_ni``
on every sample of the pulse), CTRL-SCAN-OVERRIDE (the ``rst_ni`` low edges,
``test_en_i`` and ``scan_rst_ni`` on every sample of the pulse) and
CTRL-SCAN-OVERRIDE-LIVE (the same fields with ``test_en_i`` = 0, and the count of
nets low on an edge with ``rst_ni`` low).

``sep_test_en_pin_reach_test`` grades the clock-gater test inputs that
``test_en_i`` reaches. This leaf runs the same read-only walk
(``env/sep_test_en_walk.py``, root ``u_dut``) and grades no pin. It records
``INFO-TEST-EN-PINS`` (the walk totals, the count of pins that follow
``test_en_i`` and the path of every pin that does not) and ``INFO-STRAP-PINS``
(the walked pins that move across the strap toggles).

The graded window (owner code of this test) is open from the first test_en_i
toggle to the end of leg B, and closed for the rst_ni pulse of the strap-0 boot,
for the Key Manager release and the live rst_ni control, and for the scan exit leg and
leg C. After leg C the leaf lowers test_en_i with scan_rst_ni low and takes a cold reset, so
it ends in functional mode. The test_en_i toggles of CHK-STRAP-INDEP and the rise before
leg B keep scan_rst_ni high.
"""

from __future__ import annotations

from typing import Any

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time
from env.sep_edge_timer import SepEdgeTimer, SepPinEdgeCounter
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_seeded_rng import SepSeededRng
from env.sep_test_en_walk import CLASS_NAMES, PIN_BOUND, pin_value, walk_test_en_pins
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock
from seq_lib.sep_sw_reset_seq import SepSwReset

TEST = "sep_scan_reset_override_test"

# The 17 replaced nets and their tb_top taps (bit 0 of km_cond_rst_probe_o is
# rst_warm_sync_n, bit 1 rst_cold_aasd_n; bit 0 of refcnt_rst_n_probe_o is the
# clk_i side of the reference counter, bit 1 the clk_ref_i side).
NETS: tuple[tuple[str, str, int | None], ...] = (
    ("sep_reset_n", "dbg_sep_reset_n_o", None),
    ("sep_cpu_reset_n", "sep_cpu_reset_n_o", None),
    ("ip_rst_n[0]", "km_gated_rst_n_probe_o", None),
    ("ip_rst_n[1]", "otbn_gated_rst_n_probe_o", None),
    ("ip_rst_n[2]", "aes_gated_rst_n_probe_o", None),
    ("ip_rst_n[3]", "hmac_gated_rst_n_probe_o", None),
    ("ip_rst_n[4]", "kmac_gated_rst_n_probe_o", None),
    ("ip_rst_n[5]", "trng_gated_rst_n_probe_o", None),
    ("ip_rst_n[6]", "abr_gated_rst_n_probe_o", None),
    ("aon_rst_n", "aon_rst_n_probe_o", None),
    ("km_cond_rst[0]", "km_cond_rst_probe_o", 0),
    ("km_cond_rst[1]", "km_cond_rst_probe_o", 1),
    ("refcnt_rst[0]", "refcnt_rst_n_probe_o", 0),
    ("refcnt_rst[1]", "refcnt_rst_n_probe_o", 1),
    ("refcnt_settle_rst", "refcnt_settle_rst_n_probe_o", None),
    ("sep_wdt_reset_n", "sep_wdt_reset_n_probe_o", None),
    ("efuse_rst_sync", "efuse_rst_sync_probe_o", None),
)
N_NETS = len(NETS)

# Enables at the ring array inputs, one character per bit: the shared sample-clock
# enable, then noise enables 11 to 0. With test_en_i = 0 they carry the RDL reset of
# RING_OSC_ENABLE, which this leaf never writes; the shared ring is on when any
# SAMPLE_CLK_ENABLE bit is set (entropy_source.rdl:563-571).
_ESRC = RegBlock("ENTROPY_SOURCE")
N_RINGS = _ESRC.field_width("RING_OSC_ENABLE", "ENABLE")
RING_ON = (
    f"{int(_ESRC.field_reset('RING_OSC_ENABLE', 'SAMPLE_CLK_ENABLE') != 0)}"
    f"{_ESRC.field_reset('RING_OSC_ENABLE', 'ENABLE'):0{N_RINGS}b}"
)
RING_OFF = "0" * (1 + N_RINGS)

# clk_i rising edges from the test_en_i fall to the efuse_rst_sync release
# (hw/ip/efuse/doc/architecture.adoc:18-22).
EXIT_CLKS = 2

H = 32  # hold interval in clk_i cycles (at least two clk_wdt_i periods)
TEST_EN_SEQ = (0, 1, 0)  # test_en_i values of each toggle sequence
# The tb_top drive of each pulsed reset input.
DRIVE_PORT = {"scan_rst_ni": "scan_rst_ni_i", "rst_ni": "rst_ni"}
P_W = 8  # clk_wdt_i period in clk_i periods
WDT_PHASE_PCT = 5  # clk_wdt_i rising edge, percent of a clk_i period after clk_i
TAP_BOUND = 2_000  # clk_i cycles for a reset tap to read 1
SENSE_BOUND = 40_000  # clk_i cycles for real fuse sense
RST_PULSE = 20  # clk_i cycles of the rst_ni pulse of the strap-0 boot


class _Cfg:
    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.w = rng.randrange(4, 65)
        self.phase = rng.randrange(10, 91)


@pyuvm.test()
class sep_scan_reset_override_test(sep_base_test):
    """scan_rst_ni replaces the SEP reset nets only while test_en_i is high."""

    required_evidence = (
        "CHK-SCAN-IDLE",
        "CHK-SCAN-REPLACE",
        "CHK-STRAP-INDEP",
        "CHK-SCAN-OVERRIDE",
        "CHK-RING-TEST-OFF",
        "CHK-SCAN-EXIT",
    )

    def _fail(self, chk: str, text: str) -> None:
        """Log a FAIL line; the leaf fails with every such line after the last step."""
        msg = f"{chk} FAIL{text}"
        self.logger.error(msg)
        self.fails.append(msg)

    # -- taps -------------------------------------------------------------------

    def _net(self, i: int) -> int:
        _name, port, bit = NETS[i]
        sig = getattr(cocotb.top, port)
        if bit is None:
            return self.rd(sig)
        return (self.rd(sig, 1 << bit) >> bit) & 1

    def _nets(self) -> list[int]:
        return [self._net(i) for i in range(N_NETS)]

    @staticmethod
    def _net_names(rows: list[tuple[int, list[str]]]) -> str:
        """``net=`` field of a FAIL line: every net named in ``rows``."""
        return "net=" + ",".join(sorted({n for _t, names in rows for n in names}))

    def _ring_sample(self) -> tuple[int, str]:
        """``u_dut.test_en_i`` and the ring enables (``RING_ON`` form, X and Z kept)."""
        dut = cocotb.top
        bits = str(dut.esrc_ring_ctrl_probe_o.value)
        shared = len(bits) - 1 - 2 * N_RINGS
        return self.rd(dut.u_dut.test_en_i), bits[shared] + bits[len(bits) - N_RINGS :]

    def _grade_ring(self, point: str, test_en: int, samples: list[tuple[int, str]]) -> None:
        """CHK-RING-TEST-OFF at one point; ``samples`` are ``_ring_sample`` values."""
        want = (test_en, RING_OFF if test_en else RING_ON)
        bad = [x for x in samples if x != want]
        te, got = bad[0] if bad else want
        line = (
            f": point={point} u_dut.test_en_i={te} shared_enable={got[0]} "
            f"noise_enable=0b{got[1:]} expected test_en_i={test_en} shared_enable={want[1][0]} "
            f"noise_enable=0b{want[1][1:]} samples={len(samples)} bad={len(bad)}"
        )
        if samples and not bad:
            self.logger.info("CHK-RING-TEST-OFF PASS%s", line)
        else:
            self._fail("CHK-RING-TEST-OFF", line)

    async def _wait_tap(self, port: str, bound: int) -> int:
        sig = getattr(cocotb.top, port)
        for n in range(1, bound + 1):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            if self.rd(sig, allow_unknown=True):
                await RisingEdge(cocotb.top.clk_i)
                return n
        raise AssertionError(f"{port} did not read 1 within {bound} clk_i cycles")

    # -- hierarchy walk -----------------------------------------------------------

    def _walk(self) -> dict[str, list[tuple[str, object]]]:
        """Read-only walk of the DUT for the test pins of each class (logged only)."""
        top: Any = cocotb.top
        walk = walk_test_en_pins(top.u_dut, "u_dut")
        found: dict[str, list[tuple[str, object]]] = {c: [] for c in CLASS_NAMES}
        for p in walk.pins:
            found[p.cls].append((f"{p.path} ({p.cell})", p))
        self.logger.info(
            "INFO-TEST-EN-WALK LOG: scopes=%d %s unwalkable=%d",
            walk.scopes,
            " ".join(f"{c}={len(v)}" for c, v in found.items()),
            len(walk.unwalkable),
        )
        for u in walk.unwalkable:
            self.logger.info("INFO-TEST-EN-UNWALKABLE: %s", u.label())
        for cls, pins in found.items():
            for path, _pin in pins:
                self.logger.info("INFO-TEST-EN-PIN LOG: class=%s pin=%s", cls, path)
        return found

    def _pins(self) -> list[tuple[str, int | None]]:
        return [(p, pin_value(pin)) for pins in self.walk.values() for p, pin in pins]

    async def _set_test_en(self, v: int) -> int:
        """Drive test_en_i, wait up to PIN_BOUND cycles for every walked pin to
        equal it, and record the pins that do not (INFO-TEST-EN-PINS). Returns
        ``u_dut.test_en_i`` on the first edge after the drive."""
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        dut.test_en_i.value = v
        port = None
        for _ in range(PIN_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if port is None:
                port = self.rd(dut.u_dut.test_en_i)
            bad = [p for p, x in self._pins() if x != v]
            if not bad:
                break
        self.pin_stuck.update(bad)
        await RisingEdge(dut.clk_i)
        return port

    async def _toggle_test_en(self, strap: int) -> None:
        """test_en_i 0, 1, 0, each held H cycles; secure_tm_o and u_dut.test_en_i
        sampled every edge."""
        dut = cocotb.top
        tm0 = self.tm_expect
        moved = []
        seen = {"n": 0, "last": 0}
        runs: list[int] = []  # u_dut.test_en_i, one entry per run of equal samples

        async def _watch(stop: dict) -> None:
            while not stop["v"]:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                tm = self.rd(dut.secure_tm_o)
                te = self.rd(dut.u_dut.test_en_i)
                if not runs or runs[-1] != te:
                    runs.append(te)
                seen["n"] += 1
                seen["last"] = int(get_sim_time("ps"))
                if tm != tm0:
                    moved.append((seen["last"], tm))

        stop = {"v": False}
        task = cocotb.start_soon(_watch(stop))
        toggles = 0
        for v in TEST_EN_SEQ:
            port = await self._set_test_en(v)
            toggles += port == v
            await ClockCycles(dut.clk_i, H)
        t_end = int(get_sim_time("ps"))
        stop["v"] = True
        await task
        # The watcher ends in ReadOnly; leave it before the caller drives or samples.
        await RisingEdge(dut.clk_i)
        observed = ",".join(map(str, runs))
        assert toggles == len(TEST_EN_SEQ) and runs == list(TEST_EN_SEQ), (
            f"CTRL-STRAP-INDEP FAIL: strap={strap} u_dut.test_en_i observed={observed} "
            f"toggles={toggles} expected={','.join(map(str, TEST_EN_SEQ))}"
        )
        self.logger.info(
            "CTRL-STRAP-INDEP: strap=%d u_dut.test_en_i observed=%s toggles=%d",
            strap,
            observed,
            toggles,
        )
        self.test_en_toggles[strap] = toggles
        assert seen["n"] and seen["last"] >= t_end, (
            f"CHK-STRAP-INDEP FAIL: secure_tm_o watcher did not sample through the toggles "
            f"(samples={seen['n']} last={seen['last']} ps end={t_end} ps)"
        )
        assert not moved, (
            f"CHK-STRAP-INDEP FAIL: secure_tm_o moved from {tm0} across the test_en_i toggles "
            f"(strap={strap}): {moved[:4]}"
        )
        self.logger.info(
            "INFO-STRAP-INDEP LOG: strap=%d secure_tm_o=%d unchanged across test_en_i 0,1,0",
            strap,
            tm0,
        )

    # -- reset pulse ------------------------------------------------------------------

    async def _reset_pulse(self, pin: str, test_en: int, chk: str, live: bool = False) -> dict:
        """``pin`` (scan_rst_ni or rst_ni) low for w cycles, released at the drawn
        phase; nets and the u_dut reset and test_en_i inputs sampled on every
        clk_i rising edge to the end of the hold after the rise.

        The CTRL line of ``chk`` requires ``u_dut.<pin>`` low on exactly w of
        the edges after the fall, ``u_dut.test_en_i`` equal to ``test_en`` and
        the other reset input high on every one of them. With ``live`` the line
        is the ``-LIVE`` control and also requires every net low on at least
        one edge with ``u_dut.<pin>`` low.
        """
        dut = cocotb.top
        u = dut.u_dut
        cfg = self.tcfg
        period_ps = self.sys_ps
        drive = getattr(dut, DRIVE_PORT[pin])
        other = next(p for p in DRIVE_PORT if p != pin)
        samples: list[tuple[int, list[int]]] = []
        ports: list[tuple[int, dict[str, int]]] = []
        stop = {"v": False}

        async def _sample() -> None:
            while not stop["v"]:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                t = int(get_sim_time("ps"))
                samples.append((t, self._nets()))
                ports.append(
                    (
                        t,
                        {p: self.rd(getattr(u, p)) for p in (*DRIVE_PORT, "test_en_i")},
                    )
                )

        timers = [SepEdgeTimer(getattr(dut, port), name=name).start() for name, port, _b in NETS]
        task = cocotb.start_soon(_sample())
        await RisingEdge(dut.clk_i)
        await Timer(cfg.phase * period_ps // 100, units="ps")
        drive.value = 0
        t_fall = int(get_sim_time("ps"))
        for _ in range(cfg.w):
            await RisingEdge(dut.clk_i)
        await ReadOnly()
        last_edge = int(get_sim_time("ps"))
        before_release = self._nets()
        await Timer(cfg.phase * period_ps // 100, units="ps")
        drive.value = 1
        t_rise = int(get_sim_time("ps"))
        await ClockCycles(dut.clk_i, H)
        await ReadOnly()
        t_end = int(get_sim_time("ps"))
        stop["v"] = True
        await task
        assert samples and samples[-1][0] >= t_end, (
            f"{chk} FAIL: net sampler did not sample through the hold (end={t_end} ps)"
        )
        for t in timers:
            await t.stop()
        await RisingEdge(dut.clk_i)
        graded = [p for t, p in ports if t > t_fall]
        low_edges = sum(p[pin] == 0 for p in graded)
        te_bad = sum(p["test_en_i"] != test_en for p in graded)
        other_low = sum(p[other] != 1 for p in graded)
        ctrl = chk.replace("CHK-", "CTRL-") + ("-LIVE" if live else "")
        line = (
            f"u_dut.{pin} low_edges={low_edges}/{cfg.w} u_dut.test_en_i={test_en} "
            f"u_dut.{other}=1 samples={len(graded)}"
        )
        assert graded and low_edges == cfg.w and not te_bad and not other_low, (
            f"{ctrl} FAIL: {line} test_en_i_mismatch={te_bad} {other}_low={other_low}"
        )
        fell = []
        if live:
            held = [v for (t, v), (_t, p) in zip(samples, ports) if t > t_fall and p[pin] == 0]
            fell = [n[0] for i, n in enumerate(NETS) if any(v[i] == 0 for v in held)]
            line += f" nets_fell={len(fell)}/{N_NETS}"
            stayed = [n[0] for n in NETS if n[0] not in fell]
            assert not stayed, (
                f"{ctrl} FAIL net={','.join(stayed)}: net(s) not low on any clk_i edge with "
                f"u_dut.{pin}=0 u_dut.test_en_i={test_en}: {line}"
            )
        self.logger.info("%s: %s", ctrl, line)
        rises = {}
        for (name, _p, bit), t in zip(NETS, timers):
            r = t.rises(t_rise, until_ps=t_end, bit=bit or 0)
            rises[name] = r[0] if r else None
        return {
            "samples": [s for s in samples if s[0] >= t_fall],
            "t_fall": t_fall,
            "t_rise": t_rise,
            "last_edge": last_edge,
            "before_release": before_release,
            "rises": rises,
            "test_en": test_en,
            "low_edges": low_edges,
            "fell": fell,
        }

    def _exit_sample(self) -> dict[str, str]:
        """The scan exit controls and the efuse_rst_sync tap, X and Z kept."""
        dut = cocotb.top
        sigs = {
            "test_en_i": dut.u_dut.test_en_i,
            "scan_rst_ni": dut.u_dut.scan_rst_ni,
            "rst_ni": dut.u_dut.rst_ni,
            "sense_done": dut.sep_fuse_sense_done_o,
            "ext_boot_seq_done_i": dut.ext_boot_seq_done_i,
            "efuse_rst_sync": dut.efuse_rst_sync_probe_o,
        }
        return {name: str(sig.value) for name, sig in sigs.items()}

    async def _scan_exit(self) -> None:
        """CHK-SCAN-EXIT: lower test_en_i with scan_rst_ni low, then enter test mode again.

        Entered and left with ``test_en_i`` = 1 and ``scan_rst_ni`` = 1. Every pin moves on a
        ``clk_i`` falling edge, and the functional reset inputs stay high.
        """
        dut = cocotb.top
        await FallingEdge(dut.clk_i)
        dut.scan_rst_ni_i.value = 0
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        before = self._exit_sample()
        held = {"scan_rst_ni": "0", "rst_ni": "1", "sense_done": "1", "ext_boot_seq_done_i": "1"}
        ctrl = " ".join(f"{k}={v}" for k, v in before.items())
        ctrl_ok = before == {"test_en_i": "1", **held, "efuse_rst_sync": "0"}
        if ctrl_ok:
            self.logger.info("CTRL-SCAN-EXIT: before the test_en_i fall %s", ctrl)
        else:
            self._fail("CTRL-SCAN-EXIT", f": before the test_en_i fall {ctrl}")
        await FallingEdge(dut.clk_i)
        dut.test_en_i.value = 0
        await ReadOnly()
        got = [self._exit_sample()]
        for _ in range(EXIT_CLKS):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            got.append(self._exit_sample())
        await FallingEdge(dut.clk_i)
        dut.test_en_i.value = 1
        await FallingEdge(dut.clk_i)
        dut.scan_rst_ni_i.value = 1
        await RisingEdge(dut.clk_i)
        want = ["0"] * EXIT_CLKS + ["1"]
        net = [x["efuse_rst_sync"] for x in got]
        moved = [
            f"edge{n}:{k}={x[k]}"
            for n, x in enumerate(got)
            for k, v in {"test_en_i": "0", **held}.items()
            if x[k] != v
        ]
        line = (
            f": test_en_i fell with scan_rst_ni=0; efuse_rst_sync at the fall and after clk_i "
            f"edges 1 to {EXIT_CLKS}={','.join(net)} expected={','.join(want)} "
            f"inputs_moved=[{' '.join(moved)}]"
        )
        if ctrl_ok and net == want and not moved:
            self.logger.info("CHK-SCAN-EXIT PASS%s", line)
        else:
            self._fail("CHK-SCAN-EXIT", line)

    # -- leaf -----------------------------------------------------------------------

    async def _release_baseline(self) -> None:
        """Release the Key Manager, wait for the km_cond_rst, refcnt_rst,
        refcnt_settle_rst and efuse_rst_sync taps, and require all 17 nets high
        (INFO-SCAN-BASELINE)."""
        dut = cocotb.top
        swrst = SepSwReset(self)
        swrst.value = await swrst.read_back()
        await swrst.release("km")
        for _ in range(TAP_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.km_cond_rst_probe_o) == 0x3:
                break
        assert self.rd(dut.km_cond_rst_probe_o) == 0x3, (
            "km_cond_rst taps did not both read 1 after the Key Manager release"
        )
        # The clk_ref_i side of the reference counter releases 16 clk_ref_i
        # cycles after sep_reset_n.
        for _ in range(TAP_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.refcnt_rst_n_probe_o, allow_unknown=True) == 0x3:
                break
        # refcnt_settle_rst follows the clk_ref_i side through its clk_i synchronizer.
        await self._wait_tap("refcnt_settle_rst_n_probe_o", TAP_BOUND)
        # efuse_rst_sync needs fuse sense done, ext_boot_seq_done_i and rst_ni.
        await self._wait_tap("efuse_rst_sync_probe_o", TAP_BOUND)
        await ReadOnly()
        base = self._nets()
        assert all(base), (
            f"precondition FAIL: nets before the scan pulses {dict(zip([n[0] for n in NETS], base))}"
        )
        await RisingEdge(dut.clk_i)
        self.logger.info("INFO-SCAN-BASELINE LOG: nets_high=%d/%d", sum(base), N_NETS)

    async def _boot(self) -> None:
        """Bring-up with the strap at 1 stable from before the rst_ni release."""
        dut = cocotb.top
        self.drive_idle_defaults(dut, cpu_run=False)
        dut.test_en_i.value = 0
        dut.scan_rst_ni_i.value = 1
        dut.test_en_strap_i.value = 1
        await self.assert_cold_reset(dut)
        self.start_clocks(dut)
        await ClockCycles(dut.clk_i, 20)
        dut.rst_ni.value = 1
        await ClockCycles(dut.clk_i, 2)
        self.cfg.reset_done.set()

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        self.tcfg = cfg = _Cfg(seed)
        self.logger.info("DRAW w=%d phase=%d", cfg.w, cfg.phase)
        self.sys_ps = int(round(self.cfg.sys_clk_period_ns * 1000))
        self.logger.info(
            "SCAN env: H=%d P_w=%d wdt_phase_pct=%d pin_bound=%d tap_bound=%d sense_bound=%d",
            H,
            P_W,
            WDT_PHASE_PCT,
            PIN_BOUND,
            TAP_BOUND,
            SENSE_BOUND,
        )
        dut = cocotb.top
        self.cfg.wdt_clk_period_ns = P_W * self.cfg.sys_clk_period_ns
        self.clock_phases_ps = {"clk_wdt_i": WDT_PHASE_PCT * self.sys_ps // 100}
        self.pins_clk = SepPinEdgeCounter(("clk_i", "clk_wdt_i"), keep=1 << 14).start()
        self.test_en_toggles: dict[int, int] = {}
        self.strap_toggles = 0
        self.pin_stuck: set[str] = set()
        self.fails: list[str] = []

        # Step 2: boot with real fuse sense and the strap at 1.
        self.write_efuse_image(self.select_efuse_image())
        await self._boot()
        await self.wait_fuse_sense(max_cycles=SENSE_BOUND)
        for port in ("dbg_sep_reset_n_o", "sep_cpu_reset_n_o"):
            await self._wait_tap(port, TAP_BOUND)
        await self._wait_tap("secure_tm_o", TAP_BOUND)
        self.tm_expect = 1
        self.logger.info("CTRL-STRAP-INDEP: strap=1 secure_tm_o=1 after sensing")

        # Step 3: hierarchy walk.
        self.walk = self._walk()
        for cls, pins in self.walk.items():
            self.logger.info("INFO-TEST-EN-WALK: class=%s pins=%d", cls, len(pins))

        # Step 4: test_en_i toggles with the strap at 1.
        open_graded_window(TEST, self.logger)
        await self._toggle_test_en(strap=1)

        # Step 5: strap toggles with test_en_i = 0. Every walked pin is compared with
        # its own value before the toggles (INFO-STRAP-PINS).
        following = [p for p, _x in self._pins() if p not in self.pin_stuck]
        await ReadOnly()
        before = dict(self._pins())
        await RisingEdge(dut.clk_i)
        moved = []
        for v in (0, 1):
            await RisingEdge(dut.clk_i)
            dut.test_en_strap_i.value = v
            self.strap_toggles += 1
            for _ in range(H):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                moved += [(p, x) for p, x in self._pins() if x != before[p]]
        await RisingEdge(dut.clk_i)
        for p in sorted({p for p, _x in moved}):
            self.logger.info("INFO-STRAP-PINS: moved=%s", p)
        self.logger.info(
            "INFO-STRAP-PINS: strap toggles 1,0,1 with test_en_i=0: pins=%d follow_test_en_i=%d "
            "moved=%d",
            len(before),
            len(following),
            len({p for p, _x in moved}),
        )

        # Step 6: strap at 0, rst_ni pulse (not graded), toggles again.
        close_graded_window(self.logger)
        dut.test_en_strap_i.value = 0
        await self.pulse_rst_ni(
            hold_cycles=RST_PULSE, release_bound=TAP_BOUND, max_sense_cycles=SENSE_BOUND
        )
        for port in ("dbg_sep_reset_n_o", "sep_cpu_reset_n_o"):
            await self._wait_tap(port, TAP_BOUND)
        await ReadOnly()
        tm = self.rd(dut.secure_tm_o)
        assert tm == 0, f"CHK-STRAP-INDEP FAIL: secure_tm_o={tm} after sensing with the strap at 0"
        await RisingEdge(dut.clk_i)
        self.tm_expect = 0
        self.logger.info("CTRL-STRAP-INDEP: strap=0 secure_tm_o=0 after sensing")
        open_graded_window(TEST, self.logger)
        await self._toggle_test_en(strap=0)
        npins = len(self._pins())
        for path in sorted(self.pin_stuck):
            self.logger.info("INFO-TEST-EN-PINS: not_following=%s", path)
        self.logger.info(
            "INFO-TEST-EN-PINS: pins=%d %s follow_test_en_i=%d "
            "not_following=%d (test_en_i toggled at strap 1 and 0; graded by "
            "sep_test_en_pin_reach_test)",
            npins,
            " ".join(f"{c}={len(v)}" for c, v in self.walk.items()),
            npins - len(self.pin_stuck),
            len(self.pin_stuck),
        )
        self.logger.info(
            "CHK-STRAP-INDEP PASS: secure_tm_o=1 unchanged across %d test_en_i toggles at strap=1 "
            "and secure_tm_o=0 unchanged across %d at strap=0",
            self.test_en_toggles[1],
            self.test_en_toggles[0],
        )

        # Step 7: release the Key Manager (set-up, window closed), then the live
        # control: rst_ni low with test_en_i = 0 takes each of the 17 nets low, so
        # CHK-SCAN-OVERRIDE grades nets that rst_ni moves. Then the release again.
        close_graded_window(self.logger)
        await self._release_baseline()
        live = await self._reset_pulse("rst_ni", 0, "CHK-SCAN-OVERRIDE", live=True)
        await self.wait_fuse_sense(max_cycles=SENSE_BOUND)
        for port in ("dbg_sep_reset_n_o", "sep_cpu_reset_n_o"):
            await self._wait_tap(port, TAP_BOUND)
        await self._release_baseline()
        await ReadOnly()
        self._grade_ring("before_leg_b", 0, [self._ring_sample()])
        await RisingEdge(dut.clk_i)

        # Step 8: control A, test_en_i = 0.
        open_graded_window(TEST, self.logger)
        a = await self._reset_pulse("scan_rst_ni", 0, "CHK-SCAN-IDLE")
        low = [(t, [NETS[i][0] for i, v in enumerate(vals) if v != 1]) for t, vals in a["samples"]]
        low = [x for x in low if x[1]]
        assert not low and a["samples"], (
            f"CHK-SCAN-IDLE FAIL {self._net_names(low)}: net(s) low with test_en_i=0 "
            f"(samples={len(a['samples'])}): {low[:4]}"
        )
        self.logger.info(
            "CHK-SCAN-IDLE PASS: scan_rst_ni low %d cycles test_en_i=0 nets_high=%d/%d samples=%d",
            a["low_edges"],
            N_NETS,
            N_NETS,
            len(a["samples"]),
        )

        # Step 9: leg B, test_en_i = 1.
        await RisingEdge(dut.clk_i)
        dut.test_en_i.value = 1
        names = [n[0] for n in NETS]
        n_fails = len(self.fails)
        hold = []
        ring = []
        for _ in range(H):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            hold.append((int(get_sim_time("ps")), self._nets()))
            ring.append(self._ring_sample())
        low = [(t, [names[i] for i, v in enumerate(vals) if v != 1]) for t, vals in hold]
        low = [x for x in low if x[1]]
        if low:
            self._fail(
                "CHK-SCAN-REPLACE",
                f" {self._net_names(low)}: net(s) low with scan_rst_ni=1 test_en_i=1 before "
                f"the scan_rst_ni pulse: {low[:4]}",
            )
        self._grade_ring("hold_before_scan_rst_ni_pulse", 1, ring)
        self.logger.info(
            "INFO-RING-DETUNE: test_en_i=1 esrc_ring_ctrl_probe_o=0b%s",
            str(dut.esrc_ring_ctrl_probe_o.value),
        )
        await RisingEdge(dut.clk_i)
        b = await self._reset_pulse("scan_rst_ni", 1, "CHK-SCAN-REPLACE")
        close_graded_window(self.logger)
        # Every clk_i edge from the scan_rst_ni fall to the last edge before the release.
        during = [(t, vals) for t, vals in b["samples"] if b["t_fall"] < t <= b["last_edge"]]
        high = [(t, [names[i] for i, v in enumerate(vals) if v != 0]) for t, vals in during]
        high = [x for x in high if x[1]]
        if len(during) != cfg.w or high:
            self._fail(
                "CHK-SCAN-REPLACE",
                f" {self._net_names(high)}: net(s) not low with scan_rst_ni=0 test_en_i=1 "
                f"(edges={len(during)} expected={cfg.w}): {high[:4]}",
            )
        not_low = [names[i] for i, v in enumerate(b["before_release"]) if v != 0]
        if not_low:
            self._fail(
                "CHK-SCAN-REPLACE",
                f" net={','.join(not_low)}: net(s) not low on the last clk_i edge before the "
                f"release (t={b['last_edge']} ps): {not_low}",
            )
        after = [(t, vals) for t, vals in b["samples"] if t > b["t_rise"]]
        bad = [(t, [names[i] for i, v in enumerate(vals) if v != 1]) for t, vals in after]
        bad = [x for x in bad if x[1]]
        if bad or not after:
            self._fail(
                "CHK-SCAN-REPLACE",
                f" {self._net_names(bad)}: net(s) not high with scan_rst_ni=1 test_en_i=1 after "
                f"the release (samples={len(after)}): {bad[:4]}",
            )
        t_rise = b["t_rise"]
        clk_e = [t for t in self.pins_clk.edge_times("clk_i") if t > t_rise]
        wdt_e = [t for t in self.pins_clk.edge_times("clk_wdt_i") if t > t_rise]
        # With no recorded edge the bound is None and the compare below fails.
        nclk, nwdt = (e[0] if e else None for e in (clk_e, wdt_e))
        r_sep, r_aon = b["rises"]["sep_reset_n"], b["rises"]["aon_rst_n"]
        line = (
            f"nets_low={N_NETS - len(not_low)}/{N_NETS} low_edges={len(during)}; scan_rst_ni rose t={t_rise} "
            f"sep_reset_n rose t={r_sep} next_clk_i_edge t={nclk} aon_rst_n rose t={r_aon} "
            f"next_clk_wdt_i_edge t={nwdt}"
        )
        if None in (r_sep, nclk, r_aon, nwdt) or r_sep >= nclk or r_aon >= nwdt:
            self._fail("CHK-SCAN-REPLACE", f": {line}")
        for name in names:
            if name in ("sep_reset_n", "aon_rst_n"):
                continue
            r = b["rises"][name]
            self.logger.info(
                "INFO-SCAN-OFFSET: net=%s rise_t=%s offset_ps=%s",
                name,
                r,
                None if r is None else r - t_rise,
            )
        if not any(f.startswith("CHK-SCAN-REPLACE") for f in self.fails[n_fails:]):
            self.logger.info("CHK-SCAN-REPLACE PASS: %s", line)

        # Step 10: scan exit. No functional reset input has moved since step 7.
        await self._scan_exit()

        # Step 11: leg C, rst_ni low with test_en_i = 1 and scan_rst_ni = 1 (window
        # closed). Every net stays high on every edge.
        c = await self._reset_pulse("rst_ni", 1, "CHK-SCAN-OVERRIDE")
        low = [(t, [names[i] for i, v in enumerate(vals) if v != 1]) for t, vals in c["samples"]]
        low = [x for x in low if x[1]]
        assert c["samples"] and not low, (
            f"CHK-SCAN-OVERRIDE FAIL {self._net_names(low)}: net(s) not high with rst_ni low "
            f"test_en_i=1 scan_rst_ni=1 (samples={len(c['samples'])}): {low[:4]}"
        )
        nets_high = sum(all(vals[i] for _t, vals in c["samples"]) for i in range(N_NETS))
        self.logger.info(
            "CHK-SCAN-OVERRIDE PASS: rst_ni low %d cycles test_en_i=1 scan_rst_ni=1 "
            "nets_high=%d/%d nets_fell_live=%d/%d samples=%d",
            c["low_edges"],
            nets_high,
            N_NETS,
            len(live["fell"]),
            N_NETS,
            len(c["samples"]),
        )

        # Step 12: back to functional mode: test_en_i low while scan_rst_ni is low, then a
        # cold reset.
        await FallingEdge(dut.clk_i)
        dut.scan_rst_ni_i.value = 0
        await FallingEdge(dut.clk_i)
        dut.test_en_i.value = 0
        await ReadOnly()
        self.logger.info(
            "INFO-TEST-EN-EXIT: u_dut.test_en_i=%s with u_dut.scan_rst_ni=%s",
            dut.u_dut.test_en_i.value,
            dut.u_dut.scan_rst_ni.value,
        )
        await FallingEdge(dut.clk_i)
        dut.scan_rst_ni_i.value = 1
        await self.pulse_rst_ni(
            hold_cycles=RST_PULSE, release_bound=TAP_BOUND, max_sense_cycles=SENSE_BOUND
        )
        for port in ("dbg_sep_reset_n_o", "sep_cpu_reset_n_o"):
            await self._wait_tap(port, TAP_BOUND)
        await self._wait_tap("trng_gated_rst_n_probe_o", TAP_BOUND)
        await ReadOnly()
        self._grade_ring("after_cold_reset", 0, [self._ring_sample()])
        if self.fails:
            raise AssertionError("; ".join(self.fails))
        self.result_pass(TEST, seed, len(self.required_evidence))
