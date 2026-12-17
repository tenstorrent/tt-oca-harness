# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""L2-frontend accesses from SYS_IN, SEP_IN and JTAG_IN across a drained software uncore reset.

Spec sources: cpu.adoc (AXI isolation, Drain Handshake, Timeout Recovery), fabric.adoc (the
CPU control registers are a local-crossbar target of their own), cpu_ctrl.adoc (RESET_CTRL,
RESET_TIMEOUT, SCRATCH), clk_rst.adoc, and the AXI rules transcribed in the ocah_axi_sva
header (a master in reset drives VALID low).

With RESET_TIMEOUT at its reset value (drain mode, timer disabled) and no L2-frontend
traffic outstanding, a SEP_IN RESET_CTRL write clears uncore_reset_n and reset_applied has
to set; the reset agent then samples the primary, cold and watchdog resets released on every
clk_ref_i edge of a window of the hold. While reset_applied is set, scratchpad and boot-ROM
requests presented on the ports get no response for a counted window and complete after the
release: cpu.adoc, Drain Handshake, "The isolation holds such a request until the boundary
reconnects".

Each of the five episodes leaves one manager with no request at the L2 frontend. The same
section limits what a held request blocks to "that manager's own later accesses, including
the RESET_CTRL write that releases the reset", so the manager with no held request reads
RESET_TIMEOUT inside the window and writes the RESET_CTRL release, and both have to complete
while the other managers' requests are held. Episodes A, B and C hold reads and episodes D
and E hold writes; SEP_IN, SYS_IN and JTAG_IN each take the free role. A CPU-control read
SEP_IN issues while it holds a request of its own is an observation: the section says the
held request can block it, not that it does.

Every graded request is checked from a passive per-port handshake sampler. Two cluster-side
levels cpu.adoc, CPU AXI Isolation, states are graded on the tb_top taps: the L2 frontend
block's AWVALID, WVALID and ARVALID toward the cluster read 0 on every edge with reset_applied
set, and the cluster's own VALIDs at both blocks read 0 from the second consecutive sample
with ``tb_cpu_uncore_reset_n`` low until it reads high. The first needs AWVALID and ARVALID
sampled high at the fabric side of the block (``tb_cpu_front_valid``) in the same window; the
second prints how many of those VALIDs were high at the first low sample, and with the reset
applied after the drain that count can be 0, in which case the compare shows only that no
VALID rises under the reset. The values no document states (the
edge an inbound port gives READY to a blocked request, which the fabric in front of the L2
frontend block can give on its own, the release timing and completion bound of a blocked
request, whether scratchpad contents survive a software uncore reset, the R and B VALIDs the
MMIO block drives into the cluster, and whether a manager's own held request stalls its
CPU-control accesses) are OBS lines, each printed inside its ``CHK-OBS-*`` line where the
contract names one and on its own ``EVIDENCE:`` line, never compared.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import ClockCycles, First, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.smc_reset_item import SmcResetItem
from smc_rom_init import DUT_INIT_FILE, staged_words

from ._one_shot import _OneShot
from .smc_addr_map import (
    LOCAL_BASE_RESET,
    SPM_MEMORY_BASE,
    cpu_ctrl_u32,
    smc_addr,
    smc_indexed_addr,
)
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_output_fabric_vip_utils import (
    INBOUND0_END,
    INBOUND0_FILTER_CONFIG,
    INBOUND0_START,
    PASS_ALL_CONFIG,
)
from .smc_reset_seq_base import SmcResetSeqBase

OKAY, EXOKAY, SLVERR, DECERR = 0, 1, 2, 3
_RESP = {OKAY: "OKAY", EXOKAY: "EXOKAY", SLVERR: "SLVERR", DECERR: "DECERR", None: "X"}

PORTS = ("SYS_IN", "SEP_IN", "JTAG_IN")
PREFIX = {"SEP_IN": "s_axi", "SYS_IN": "sys_axi", "JTAG_IN": "jtag_axi"}
AGENT = {"SEP_IN": "sep_in_axi_agent", "SYS_IN": "sys_in_axi_agent", "JTAG_IN": "jtag_axi_agent"}
# Data-path ID per port; JTAG_IN carries a 2-bit ID, SEP_IN and SYS_IN 6 bits. SEP_IN uses
# two more IDs so its CPU-control accesses never share an ID with a blocked request; SYS_IN and
# JTAG_IN reach the CPU-control registers only while they hold no request, on their data ID.
DATA_ID = {"SEP_IN": 0x15, "SYS_IN": 0x2A, "JTAG_IN": 0x2}
SEP_CTRL_ID = 0x16
SEP_RESET_ID = 0x17

LOCAL_BASE_REG = smc_addr("SMC_TOP_SMC_BASE_CONFIG_LOCAL_BASE_BASE_ADDR")
RESET_CTRL = smc_addr("SMC_TOP_SMC_CPU_CTRL_RESET_CTRL_BASE_ADDR")
RESET_TIMEOUT = smc_addr("SMC_TOP_SMC_CPU_CTRL_RESET_TIMEOUT_BASE_ADDR")
SCRATCH0 = smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_SCRATCH_BASE_ADDR", 0)
ROM_BASE = smc_addr("SMC_TOP_SPM_ROM_MEMORY_BASE_ADDR")

UNCORE_N = cpu_ctrl_u32("CPU_CTRL__RESET_CTRL__UNCORE_RESET_N_N0_SCAN_bm")
CORE_LEVEL_N = sum(
    cpu_ctrl_u32(f"CPU_CTRL__RESET_CTRL__CORE{i}_RESET_N_N0_SCAN_bm") for i in range(4)
)
APPLIED = cpu_ctrl_u32("CPU_CTRL__RESET_TIMEOUT__RESET_APPLIED_bm")
TIMED_OUT = cpu_ctrl_u32("CPU_CTRL__RESET_TIMEOUT__RESET_TIMEOUT_bm")
SCRATCH_DATA = cpu_ctrl_u32("CPU_CTRL__SCRATCH__DATA_bm")
# cpu_ctrl.adoc RESET_TIMEOUT: every field resets to 0 (drain mode, timer disabled).
RESET_TIMEOUT_RESET = 0

BEAT = 8
W_ADDR = tuple(SPM_MEMORY_BASE + 0x2_8000 + BEAT * i for i in range(4))
W_REF = (0x5EED_0000_A11C_0000, 0x5EED_0001_A11C_0001, 0x5EED_0002_A11C_0002, 0x5EED_0003_A11C_0003)
# Episodes D and E write W1', W2', W3' at W1..W3 from SYS_IN, SEP_IN and JTAG_IN.
W_PRIME = {
    "SYS_IN": (W_ADDR[1], 0xC0DE_0001_B10C_0001),
    "SEP_IN": (W_ADDR[2], 0xC0DE_0002_B10C_0002),
    "JTAG_IN": (W_ADDR[3], 0xC0DE_0003_B10C_0003),
}
ROM_A = ROM_BASE + 0x100
ROM_B = ROM_BASE + 0x140
FRESH_BEATS = 8
FRESH_ADDR = {p: SPM_MEMORY_BASE + 0x3_0000 + 0x1000 * i for i, p in enumerate(PORTS)}
SCRATCH_RUNNING = {
    "SYS_IN": 0x0000_0000_5C2A_0001,
    "SEP_IN": 0x0000_0000_5C15_0002,
    "JTAG_IN": 0x0000_0000_5C02_0003,
}
SCRATCH_HELD = {
    "SYS_IN": 0x0000_0000_4E2A_0011,
    "SEP_IN": 0x0000_0000_4E15_0012,
    "JTAG_IN": 0x0000_0000_4E02_0013,
}

FUSE_WAIT_BOUND_SMC_CYCLES = 200_000
BOOT_BOUND = 200_000
ACCESS_BOUND = 20_000
POLL_BOUND = 64
WINDOW_N = 2048
CTRL_ISSUE_EDGE = 512
CTRL_WINDOW = 1024
RELEASE_BOUND = 400_000
# clk_ref_i samples of the reset tree taken in each hold.
HOLD_RESET_SAMPLES = 32

FENCE = (
    "ADMIT",
    "RUNNING_CTRL",
    "HOLD",
    "HELD_CTRL",
    "BLOCKED_A",
    "RELEASE_A",
    "EPISODE_B",
    "EPISODE_C",
    "EPISODE_D",
    "EPISODE_E",
    "FRESH",
    "VALIDS",
)
FENCE_STEP = {term: f"S{i}" for i, term in enumerate(FENCE, 1)}
PLANNED = {
    "ADMIT": 1,
    "RUNNING_CTRL": 9,
    "HOLD": 1,
    "HELD_CTRL": 9,
    "BLOCKED_A": 2,
    "RELEASE_A": 2,
    "EPISODE_B": 2,
    "EPISODE_C": 2,
    "EPISODE_D": 2,
    "EPISODE_E": 1,
    "FRESH": 6,
    "VALIDS": 1,
}
HOLDS = 5
#: (episode, manager with no held request, (port, address) of each held read).
READ_EPISODES = (
    ("A", "SEP_IN", (("SYS_IN", W_ADDR[0]), ("JTAG_IN", W_ADDR[0]))),
    ("B", "SYS_IN", (("SEP_IN", ROM_A), ("JTAG_IN", ROM_B))),
    ("C", "JTAG_IN", (("SEP_IN", W_ADDR[0]), ("SYS_IN", ROM_B))),
)
#: (episode, manager with no held request, ports of the held writes).
WRITE_EPISODES = (
    ("D", "SEP_IN", ("SYS_IN", "JTAG_IN")),
    ("E", "SYS_IN", ("SEP_IN",)),
)


# Cluster side of the two isolation blocks: tb_top taps, each bit order [4:0] =
# {r, ar, b, w, aw}, the L2 frontend isolate's master port and the MMIO isolate's slave port.
TAPS = {
    "l2_req": "tb_cpu_l2_iso_valid",
    "l2_resp": "tb_cpu_l2_iso_valid",
    "mmio_req": "tb_cpu_mmio_cpu_valid",
    "mmio_resp": "tb_cpu_mmio_cpu_valid",
}
TAP_BIT = {"r_valid": 4, "ar_valid": 3, "b_valid": 2, "w_valid": 1, "aw_valid": 0}
CLUSTER_DRIVEN = (
    ("mmio_req", "aw_valid"),
    ("mmio_req", "w_valid"),
    ("mmio_req", "ar_valid"),
    ("l2_resp", "r_valid"),
    ("l2_resp", "b_valid"),
)
ISOLATION_DRIVEN = (
    ("l2_req", "aw_valid"),
    ("l2_req", "w_valid"),
    ("l2_req", "ar_valid"),
    ("mmio_resp", "r_valid"),
    ("mmio_resp", "b_valid"),
)
PROBES = (
    "tb_cpu_isolate_req",
    "tb_cpu_drained",
    "tb_cpu_reset_applied",
    "tb_cpu_reset_timeout",
    "tb_cpu_uncore_reset_n",
    "tb_cpu_l2_isolated",
    "tb_cpu_mmio_isolated",
    "tb_cpu_l2_pending_ar",
    "tb_cpu_l2_pending_aw",
)


def _rname(code: int | None) -> str:
    return _RESP.get(code, str(code))


def _rom_image_word(addr: int) -> int:
    """The 64-bit word the staged CPU ROM init file gives ROM address ``addr``."""
    return staged_words()[(addr - ROM_BASE) // BEAT]


def _hx(value: int | None) -> str:
    return "X" if value is None else f"0x{value:016x}"


@dataclass
class _Hs:
    chan: str
    ident: int | None
    addr: int | None
    length: int | None
    resp: int | None
    data: int | None
    last: int | None
    time_ps: int


class SmcPortHandshakeSampler:
    """Record every AR, AW, W, R and B handshake of the three inbound ports per clk_smc_i edge."""

    _CHANS = ("ar", "aw", "w", "r", "b")

    def __init__(self, dut) -> None:
        self.dut = dut
        self.stop = False
        self.events: dict[str, list[_Hs]] = {p: [] for p in PORTS}
        self.last: dict[str, dict[str, _Hs | None]] = {
            p: {c: None for c in self._CHANS} for p in PORTS
        }
        self.unresolved: list[str] = []
        self.handles = {
            p: {
                name: getattr(dut, f"{PREFIX[p]}_{name}")
                for name in (
                    "arvalid",
                    "arready",
                    "araddr",
                    "arid",
                    "arlen",
                    "awvalid",
                    "awready",
                    "awaddr",
                    "awid",
                    "awlen",
                    "wvalid",
                    "wready",
                    "wlast",
                    "rvalid",
                    "rready",
                    "rid",
                    "rresp",
                    "rdata",
                    "rlast",
                    "bvalid",
                    "bready",
                    "bid",
                    "bresp",
                )
            }
            for p in PORTS
        }

    @staticmethod
    def _int(sig) -> int | None:
        value = sig.value
        return int(value) if value.is_resolvable else None

    def _fire(self, port: str, h: dict, chan: str) -> bool:
        valid = self._int(h[f"{chan}valid"])
        ready = self._int(h[f"{chan}ready"]) if valid else 0
        if valid is None or ready is None:
            if len(self.unresolved) < 8:
                self.unresolved.append(f"{port} {chan} X at {get_sim_time('ps')} ps")
            return False
        return bool(valid and ready)

    async def run(self) -> None:
        clk = self.dut.clk_smc_i
        while not self.stop:
            await RisingEdge(clk)
            await ReadOnly()
            now = int(get_sim_time("ps"))
            for port in PORTS:
                h = self.handles[port]
                for chan in self._CHANS:
                    if not self._fire(port, h, chan):
                        continue
                    if chan in ("ar", "aw"):
                        hs = _Hs(
                            chan,
                            self._int(h[f"{chan}id"]),
                            self._int(h[f"{chan}addr"]),
                            self._int(h[f"{chan}len"]),
                            None,
                            None,
                            None,
                            now,
                        )
                    elif chan == "w":
                        hs = _Hs("w", None, None, None, None, None, self._int(h["wlast"]), now)
                    elif chan == "r":
                        hs = _Hs(
                            "r",
                            self._int(h["rid"]),
                            None,
                            None,
                            self._int(h["rresp"]),
                            self._int(h["rdata"]),
                            self._int(h["rlast"]),
                            now,
                        )
                    else:
                        hs = _Hs(
                            "b",
                            self._int(h["bid"]),
                            None,
                            None,
                            self._int(h["bresp"]),
                            None,
                            1,
                            now,
                        )
                    self.events[port].append(hs)
                    self.last[port][chan] = hs

    def since(self, port: str, t0: int, chan: str, ident: int | None = None) -> list[_Hs]:
        return [
            e
            for e in self.events[port]
            if e.time_ps >= t0 and e.chan == chan and (ident is None or e.ident == ident)
        ]

    def describe(self, port: str) -> str:
        parts = []
        for chan in self._CHANS:
            hs = self.last[port][chan]
            if hs is None:
                parts.append(f"{chan}=none")
            elif chan in ("ar", "aw"):
                addr = "X" if hs.addr is None else f"0x{hs.addr:x}"
                parts.append(f"{chan}=addr {addr} id {hs.ident} len {hs.length} t {hs.time_ps}ps")
            elif chan == "w":
                parts.append(f"w=last {hs.last} t {hs.time_ps}ps")
            elif chan == "r":
                parts.append(
                    f"r=id {hs.ident} resp {_rname(hs.resp)} last {hs.last} t {hs.time_ps}ps"
                )
            else:
                parts.append(f"b=id {hs.ident} resp {_rname(hs.resp)} t {hs.time_ps}ps")
        return "; ".join(parts)


class ClusterValidSampler:
    """Passive per-edge sampler of the cluster-side VALIDs: every edge with reset_applied 1,
    and every edge after the sampler starts against the cluster uncore reset."""

    def __init__(self, dut) -> None:
        self.dut = dut
        self.stop = False
        self.handles = {key: getattr(dut, name) for key, name in TAPS.items()}
        self.armed = False
        self.edges = 0
        self.hold_edges: list[int] = []
        self.cluster_high: list[str] = []
        self.cluster_xz: list[str] = []
        self.cluster_high_n = 0
        self.cluster_xz_n = 0
        self.isolate_high: dict[str, list[int]] = {f"{k}.{f}": [] for k, f in ISOLATION_DRIVEN}
        self.isolate_xz = 0
        self.uncore = dut.tb_cpu_uncore_reset_n
        self.uncore_low_run = 0
        self.uncore_low_edges = 0
        self.cluster_late: list[str] = []
        self.cluster_late_n = 0
        self.cluster_high_at_reset = 0
        self.front = dut.tb_cpu_front_valid
        self.front_presented = {"aw_valid": 0, "w_valid": 0, "ar_valid": 0}
        self.running_seen: dict[str, int] = {"l2_req.ar_valid": 0, "l2_resp.r_valid": 0}

    def _bit(self, key: str, field: str) -> str:
        return str(self.handles[key].value)[4 - TAP_BIT[field]].lower()

    async def run(self) -> None:
        clk = self.dut.clk_smc_i
        applied = self.dut.tb_cpu_reset_applied
        hold = 0
        while True:
            await RisingEdge(clk)
            if self.stop:
                break
            await ReadOnly()
            for name in self.running_seen:
                key, field = name.split(".")
                if self._bit(key, field) == "1":
                    self.running_seen[name] += 1
            self._sample_uncore_low()
            level = applied.value
            if not level.is_resolvable or int(level) != 1:
                if hold:
                    self.hold_edges.append(hold)
                    hold = 0
                continue
            if not self.armed:
                continue
            hold += 1
            self.edges += 1
            front = str(self.front.value)
            for field in self.front_presented:
                if front[4 - TAP_BIT[field]] == "1":
                    self.front_presented[field] += 1
            now = int(get_sim_time("ps"))
            for key, field in CLUSTER_DRIVEN:
                bit = self._bit(key, field)
                if bit == "1":
                    self.cluster_high_n += 1
                    if len(self.cluster_high) < 16:
                        self.cluster_high.append(f"{key}.{field}@{now}ps")
                elif bit != "0":
                    self.cluster_xz_n += 1
                    if len(self.cluster_xz) < 16:
                        self.cluster_xz.append(f"{key}.{field}={bit}@{now}ps")
            for key, field in ISOLATION_DRIVEN:
                bit = self._bit(key, field)
                if bit == "1":
                    self.isolate_high[f"{key}.{field}"].append(now)
                elif bit != "0":
                    self.isolate_xz += 1
        if hold:
            self.hold_edges.append(hold)

    def _sample_uncore_low(self) -> None:
        """Cluster-driven VALIDs against the cluster uncore reset, on every sampled edge.

        The first sample that reads the reset low precedes the first clock edge the cluster
        sees it low, and a VALID may still be high there; from the second consecutive low
        sample until the reset reads high, a high or unresolved VALID is recorded."""
        level = self.uncore.value
        if not level.is_resolvable or int(level) != 0:
            self.uncore_low_run = 0
            return
        self.uncore_low_run += 1
        if self.uncore_low_run < 2:
            self.cluster_high_at_reset += sum(
                1 for key, field in CLUSTER_DRIVEN if self._bit(key, field) == "1"
            )
            return
        self.uncore_low_edges += 1
        for key, field in CLUSTER_DRIVEN:
            bit = self._bit(key, field)
            if bit != "0":
                self.cluster_late_n += 1
                if len(self.cluster_late) < 16:
                    self.cluster_late.append(
                        f"{key}.{field}={bit}@low_sample{self.uncore_low_run}"
                        f"@{int(get_sim_time('ps'))}ps"
                    )


class _Unanswered(Exception):
    """A bounded wait expired; the request is unanswered-transaction evidence."""


@dataclass
class _Req:
    port: str
    label: str
    addr: int
    write: bool
    ident: int
    beats: int
    data: int
    event: object
    t0: int
    done_ps: int | None = None


class smc_l2_frontend_access_uncore_held_test_seq(SmcResetSeqBase, SmcCsrSeq):
    """Drive the drained uncore reset, the blocked requests, the release and the fresh accesses."""

    def __init__(self, name: str = "smc_l2_frontend_access_uncore_held_test_seq") -> None:
        super().__init__(name)
        self.sampler: SmcPortHandshakeSampler | None = None
        self.valids: ClusterValidSampler | None = None
        self.valids_task = None

        self.fence: list[tuple[str, int, int, int]] = []
        self.findings: dict[str, list[str]] = {
            k: [] for k in ("DRAIN", "BLOCK", "RECONNECT", "VALIDS", "CTRL", "FREE", "OTHER")
        }
        self.min_release_latency = 1 << 30
        self.counts = {
            "drain": 0,
            "cleared": 0,
            "blocked": 0,
            "blocked_rd": 0,
            "blocked_wr": 0,
            "reconnect": 0,
            "fresh": 0,
            "ctrl": 0,
            "free_rd": 0,
            "free_release": 0,
            "hold_samples": 0,
        }
        self.waits = 0
        self.expired = 0
        self.wait_log: list[str] = []
        self.evidence: list[str] = []
        self.chk_obs: dict[str, list[str]] = {
            "CHK-OBS-ISO-RECONNECT": [],
            "CHK-OBS-FRONTPORT-WHILE-BLOCKED": [],
            "CHK-OBS-ISO-VALIDS-ISOLATE": [],
            "CHK-OBS-ISO-VALIDS-CLUSTER": [],
        }
        self.max_wait = {"access": 0, "release": 0, "poll": 0}
        self.ctrl_word: int | None = None
        self.idle_ctrl: int | None = None
        self.rom_ref: dict[str, int | None] = {}
        self.fuse_state = "not waited"
        self.aborted: str | None = None
        self.period_ps = 1

    # ------------------------------------------------------------------ helpers

    async def _dispatch_reset_item(self, item: SmcResetItem) -> None:
        await _OneShot(item, "reset_os").start(self.env.reset_agent.sequencer)

    def _obs(self, text: str, chk: str | None = None) -> None:
        """Log an OBS line now and keep it for its EVIDENCE line and its CHK-OBS line."""
        cocotb.log.info("%s", text)
        self.evidence.append(text)
        if chk is not None:
            self.chk_obs[chk].append(text)

    def _vip(self, port: str):
        axi = getattr(self.env, AGENT[port]).driver.axi
        assert axi is not None, f"{port}: the AXI VIP is not attached after bring-up"
        return axi

    def _mark(self, term: str, count: int) -> None:
        now = int(get_sim_time("ps"))
        self.fence.append((term, now, count, PLANNED[term]))
        cocotb.log.info(
            "INFO-STEP %s %s done at %d ps: %d against %d planned",
            FENCE_STEP[term],
            term,
            now,
            count,
            PLANNED[term],
        )

    def _probe_state(self) -> str:
        dut = cocotb.top
        parts = []
        for name in (*PROBES, "rst_primary_smc_clk_no"):
            value = getattr(dut, name).value
            parts.append(f"{name}={int(value) if value.is_resolvable else 'X'}")
        return " ".join(parts)

    def _classify(self, kind: str, req: _Req | None, port: str, bound: int, what: str) -> str:
        assert self.sampler is not None
        line = (
            f"INFO-CLASSIFY: {kind} port={port} {what} bound={bound} clk_smc_i edges; "
            f"last {self.sampler.describe(port)}; {self._probe_state()}"
        )
        if req is not None:
            line += f"; request {req.label} 0x{req.addr:x} id={req.ident} beats={req.beats}"
        cocotb.log.info("%s", line)
        return line

    def _start(
        self,
        port: str,
        label: str,
        addr: int,
        *,
        write: bool,
        ident: int,
        data: int = 0,
        beats: int = 1,
    ) -> _Req:
        vip = self._vip(port)
        t0 = int(get_sim_time("ps"))
        if write:
            event = vip.init_write(
                address=addr,
                data=data.to_bytes(BEAT * beats, "little"),
                id=ident,
                size=3,
                burst=1,
                prot=0,
            )
        else:
            event = vip.init_read(
                address=addr, length=BEAT * beats, id=ident, size=3, burst=1, prot=0
            )
        return _Req(port, label, addr, write, ident, beats, data, event, t0)

    async def _wait(self, req: _Req, bound: int, kind: str = "access") -> None:
        self.waits += 1
        start = int(get_sim_time("ps"))
        if not req.event.is_set():
            await First(req.event.wait(), ClockCycles(cocotb.top.clk_smc_i, bound))
        if not req.event.is_set():
            self.expired += 1
            line = self._classify(
                "unanswered-transaction",
                req,
                req.port,
                bound,
                f"{req.label} {'write' if req.write else 'read'} expired",
            )
            self.wait_log.append(f"{req.label}: expired after {bound} edges")
            raise _Unanswered(line)
        await ReadOnly()
        await RisingEdge(cocotb.top.clk_smc_i)
        req.done_ps = int(get_sim_time("ps"))
        period_ps = self.period_ps
        self.max_wait[kind] = max(self.max_wait[kind], (req.done_ps - start) // period_ps)

    def _grade(self, req: _Req, bucket: str) -> list[_Hs]:
        """One AR/AW with the issued ID, the issued beats, one B, RLAST on the last beat, OKAY."""
        assert self.sampler is not None
        ctx = f"{req.port} {req.label} 0x{req.addr:x}"
        out = self.findings[bucket]
        if req.write:
            aw = self.sampler.since(req.port, req.t0, "aw", req.ident)
            if len(aw) != 1 or aw[0].addr != req.addr or aw[0].length != req.beats - 1:
                out.append(f"{ctx}: AW handshakes {[(a.addr, a.length) for a in aw]}")
            b = self.sampler.since(req.port, req.t0, "b", req.ident)
            if len(b) != 1 or b[0].resp != OKAY:
                out.append(f"{ctx}: B {[_rname(x.resp) for x in b]}, want one OKAY")
            return b
        ar = self.sampler.since(req.port, req.t0, "ar", req.ident)
        if len(ar) != 1 or ar[0].addr != req.addr or ar[0].length != req.beats - 1:
            out.append(f"{ctx}: AR handshakes {[(a.addr, a.length) for a in ar]}")
        r = self.sampler.since(req.port, req.t0, "r", req.ident)
        if len(r) != req.beats:
            out.append(f"{ctx}: {len(r)} R beats, want {req.beats}")
        for i, beat in enumerate(r):
            if beat.resp != OKAY:
                out.append(f"{ctx}: beat {i} RRESP {_rname(beat.resp)}")
            if beat.last != (1 if i == len(r) - 1 else 0):
                out.append(f"{ctx}: beat {i} RLAST {beat.last}")
            if beat.data is None:
                out.append(f"{ctx}: beat {i} RDATA X")
        return r

    async def _do(
        self,
        port: str,
        label: str,
        addr: int,
        *,
        write: bool = False,
        data: int = 0,
        ident: int | None = None,
        beats: int = 1,
        bucket: str = "OTHER",
    ) -> int | None:
        req = self._start(
            port,
            label,
            addr,
            write=write,
            data=data,
            beats=beats,
            ident=DATA_ID[port] if ident is None else ident,
        )
        await self._wait(req, ACCESS_BOUND)
        hs = self._grade(req, bucket)
        if write or not hs or hs[0].data is None:
            return None
        return hs[0].data

    async def _sep_csr(
        self, label: str, addr: int, *, write: bool = False, data: int = 0, bucket: str = "OTHER"
    ) -> int | None:
        return await self._do(
            "SEP_IN", label, addr, write=write, data=data, ident=SEP_RESET_ID, bucket=bucket
        )

    async def _poll_applied(self, tag: str, want: int) -> int | None:
        word = None
        for i in range(POLL_BOUND):
            word = await self._sep_csr(f"{tag}_POLL{i}", RESET_TIMEOUT, bucket="DRAIN")
            if word is not None and bool(word & APPLIED) == bool(want):
                self.max_wait["poll"] = max(self.max_wait["poll"], i + 1)
                return word
        self.expired += 1
        self.wait_log.append(f"{tag}: reset_applied not {want} after {POLL_BOUND} reads")
        line = self._classify(
            "unanswered-transaction",
            None,
            "SEP_IN",
            POLL_BOUND,
            f"{tag} RESET_TIMEOUT 0x{word or 0:x} reset_applied never {want}",
        )
        raise _Unanswered(line)

    # ------------------------------------------------------------- the steps

    async def _ctrl_round(self, values: dict[str, int], tag: str) -> int:
        n = 0
        for port in PORTS:
            ident = SEP_RESET_ID if port == "SEP_IN" else DATA_ID[port]
            await self._do(
                port,
                f"{tag}_SCRATCH0_WR",
                SCRATCH0,
                write=True,
                data=values[port],
                ident=ident,
                bucket="CTRL",
            )
            got = await self._do(port, f"{tag}_SCRATCH0_RD", SCRATCH0, ident=ident, bucket="CTRL")
            want = values[port] & SCRATCH_DATA
            if got != want:
                self.findings["CTRL"].append(
                    f"{port} {tag} SCRATCH[0] read {_hx(got)}, want {_hx(want)} (bits 63:32 zero)"
                )
            timeout = await self._do(
                port, f"{tag}_RESET_TIMEOUT_RD", RESET_TIMEOUT, ident=ident, bucket="CTRL"
            )
            cocotb.log.info(
                "INFO-CTRL: %s %s SCRATCH[0] wrote %s read %s; RESET_TIMEOUT %s",
                tag,
                port,
                _hx(values[port]),
                _hx(got),
                _hx(timeout),
            )
            n += 3
        self.counts["ctrl"] += n
        self.ctrl_word = values[PORTS[-1]] & SCRATCH_DATA
        return n

    async def _hold(self, tag: str) -> None:
        assert self.idle_ctrl is not None
        held = self.idle_ctrl & ~UNCORE_N
        await self._sep_csr(
            f"{tag}_RESET_CTRL_HOLD", RESET_CTRL, write=True, data=held, bucket="DRAIN"
        )
        word = await self._poll_applied(f"{tag}_APPLIED", 1)
        if word is None or word & TIMED_OUT:
            self.findings["DRAIN"].append(f"{tag}: RESET_TIMEOUT {_hx(word)} reset_timeout set")
        rb = await self._sep_csr(f"{tag}_RESET_CTRL_RB", RESET_CTRL, bucket="DRAIN")
        if rb != held or (rb is not None and rb & UNCORE_N):
            self.findings["DRAIN"].append(f"{tag}: RESET_CTRL read {_hx(rb)}, want {_hx(held)}")
        cocotb.log.info(
            "INFO-HOLD: %s RESET_CTRL wrote %s read %s; RESET_TIMEOUT %s after the drain",
            tag,
            _hx(held),
            _hx(rb),
            _hx(word),
        )
        # clk_rst.adoc: the RESET_CTRL uncore bit asserts cluster_uncore_reset_n only.
        last = await self._hold_raw(
            f"{tag} software uncore hold",
            hold=HOLD_RESET_SAMPLES,
            expect_powergood_stable=1,
            expect_rst_cold_stable_ref_clk_n=1,
            expect_rst_primary_ref_clk_n=1,
            expect_rst_primary_smc_clk_n=1,
            expect_rst_wdt_smc_clk_n=1,
        )
        self.counts["hold_samples"] += last.hold_samples
        self.counts["drain"] += 1
        if self.valids is not None:
            self.valids.armed = True

    @staticmethod
    def _ctrl_id(port: str) -> int:
        """The ID a manager with no held request uses for its CPU-control accesses."""
        return SEP_RESET_ID if port == "SEP_IN" else DATA_ID[port]

    async def _release(self, tag: str, free: str, held: int) -> int:
        """The manager with no held request writes the release; it has to complete with every
        held request still unanswered (cpu.adoc, Drain Handshake: a held request can block
        only its own manager's later accesses)."""
        assert self.idle_ctrl is not None
        req = self._start(
            free,
            f"{tag}_RESET_CTRL_RELEASE",
            RESET_CTRL,
            write=True,
            data=self.idle_ctrl,
            ident=self._ctrl_id(free),
        )
        await self._wait(req, ACCESS_BOUND)
        b = self._grade(req, "FREE")
        release_ps = b[0].time_ps if b else int(get_sim_time("ps"))
        cocotb.log.info(
            "CTRL-FREE-MANAGER-RELEASE: episode=%s port=%s RESET_CTRL write %s answered %s "
            "%d clk_smc_i edges after it was issued, with %d requests held at the L2 frontend",
            tag,
            free,
            _hx(self.idle_ctrl),
            _rname(b[0].resp) if b else "none",
            (release_ps - req.t0) // self.period_ps,
            held,
        )
        self.counts["free_release"] += 1
        return release_ps

    async def _released(self, tag: str) -> None:
        word = await self._poll_applied(f"{tag}_CLEARED", 0)
        if word is None or word & TIMED_OUT:
            self.findings["DRAIN"].append(f"{tag}: RESET_TIMEOUT {_hx(word)} after the release")
        self.counts["cleared"] += 1
        if self.valids is not None:
            self.valids.armed = False

    async def _window(self, reqs: list[_Req], tag: str, free: str, own: str | None) -> _Req | None:
        """Count N edges with every request outstanding; R or B for a blocked ID is a finding.

        At CTRL_ISSUE_EDGE the manager with no held request reads RESET_TIMEOUT, which has to
        complete inside CTRL_WINDOW edges, and `own`, a manager that holds a request, reads
        SCRATCH[0]; that read is returned and its completion edge recorded, not compared."""
        assert self.sampler is not None
        dut = cocotb.top
        status = None
        ctrl = None
        applied_low = 0
        presented: dict[int, dict[str, int]] = {id(req): {} for req in reqs}
        t_start = int(get_sim_time("ps"))
        for edge in range(1, WINDOW_N + 1):
            await RisingEdge(dut.clk_smc_i)
            level = dut.tb_cpu_reset_applied.value
            if not level.is_resolvable or int(level) != 1:
                applied_low += 1
            else:
                for req in reqs:
                    self._sample_presented(req, presented[id(req)], edge)
            if edge == CTRL_ISSUE_EDGE:
                status = self._start(
                    free,
                    f"{tag}_RESET_TIMEOUT_IN_WINDOW",
                    RESET_TIMEOUT,
                    write=False,
                    ident=self._ctrl_id(free),
                )
                if own is not None:
                    ctrl = self._start(
                        own, f"{tag}_SCRATCH0_IN_WINDOW", SCRATCH0, write=False, ident=SEP_CTRL_ID
                    )
            for req, what in ((status, "status read of the free manager"), (ctrl, "own read")):
                if req is not None and req.done_ps is None and req.event.is_set():
                    req.done_ps = int(get_sim_time("ps"))
                    cocotb.log.info(
                        "INFO-WINDOW: %s CPU-control %s completed at window edge %d",
                        tag,
                        what,
                        edge,
                    )
        if applied_low:
            self.findings["BLOCK"].append(f"{tag}: reset_applied low on {applied_low} window edges")
        for req in reqs:
            chan = "b" if req.write else "r"
            early = self.sampler.since(req.port, req.t0, chan, req.ident)
            if early or req.event.is_set():
                self.findings["BLOCK"].append(
                    f"{tag} {req.port} {req.label}: {len(early)} {chan.upper()} inside the "
                    f"{WINDOW_N}-edge window ({[_rname(e.resp) for e in early]})"
                )
            addr_chan = "aw" if req.write else "ar"
            seen = presented[id(req)]
            want = (addr_chan, "w") if req.write else (addr_chan,)
            missing = [c for c in want if c not in seen]
            if missing:
                self.findings["BLOCK"].append(
                    f"{tag} {req.port} {req.label}: {'/'.join(c.upper() for c in missing)}VALID "
                    f"never sampled high for 0x{req.addr:x} id {req.ident} with reset_applied 1"
                )
            cocotb.log.info(
                "CTRL-ISO-BLOCK-PRESENTED: episode=%s port=%s kind=%s addr=0x%x id=%d %s "
                "(window edge with reset_applied 1)",
                tag,
                req.port,
                "wr" if req.write else "rd",
                req.addr,
                req.ident,
                " ".join(f"{c}valid_edge={seen.get(c, 'none')}" for c in want),
            )
            acc = self.sampler.since(req.port, req.t0, addr_chan, req.ident)
            w = self.sampler.since(req.port, req.t0, "w") if req.write else []
            period_ps = self.period_ps

            def edge_of(hs: list[_Hs]) -> str:
                return "none" if not hs else str((hs[0].time_ps - t_start) // period_ps)

            self._obs(
                f"OBS-ISO-BLOCK-READY: port={req.port} kind={'wr' if req.write else 'rd'} "
                f"episode={tag} {addr_chan}ready={edge_of(acc)}"
                f"{f' wready={edge_of(w)}' if req.write else ''}"
            )
            self.counts["blocked"] += 1
        assert status is not None
        self._grade_free_status(status, tag, len(reqs))
        if ctrl is not None:
            done = (
                ctrl.done_ps is not None and ctrl.done_ps - ctrl.t0 <= CTRL_WINDOW * self.period_ps
            )
            edge = (
                "none" if ctrl.done_ps is None else str((ctrl.done_ps - t_start) // self.period_ps)
            )
            self._obs(
                f"OBS-FRONTPORT-WHILE-BLOCKED: episode={tag} port={own} completed="
                f"{'y' if done else 'n'} edge={edge} issued_edge={CTRL_ISSUE_EDGE} "
                f"window={CTRL_WINDOW}",
                "CHK-OBS-FRONTPORT-WHILE-BLOCKED",
            )
        return ctrl

    def _grade_free_status(self, status: _Req, tag: str, held: int) -> None:
        """The RESET_TIMEOUT read of the manager with no held request: one OKAY beat inside
        CTRL_WINDOW edges, reset_applied 1 (cpu_ctrl.adoc: high while a requested software
        uncore reset is applied) and reset_timeout 0 (the timer is disabled)."""
        out = self.findings["FREE"]
        ctx = f"{tag} {status.port} RESET_TIMEOUT read with {held} requests held"
        took = None if status.done_ps is None else (status.done_ps - status.t0) // self.period_ps
        if took is None or took > CTRL_WINDOW:
            out.append(
                f"{ctx}: not answered within {CTRL_WINDOW} clk_smc_i edges "
                f"({'unanswered at the window end' if took is None else f'{took} edges'}); "
                f"last {self.sampler.describe(status.port) if self.sampler else ''}"
            )
            return
        hs = self._grade(status, "FREE")
        word = hs[0].data if hs else None
        if word is None or not word & APPLIED or word & TIMED_OUT:
            out.append(f"{ctx}: read {_hx(word)}, want reset_applied 1 and reset_timeout 0")
        cocotb.log.info(
            "CTRL-FREE-MANAGER-STATUS: episode=%s port=%s RESET_TIMEOUT read %s after %d "
            "clk_smc_i edges with %d requests held at the L2 frontend",
            tag,
            status.port,
            _hx(word),
            took,
            held,
        )
        self.counts["free_rd"] += 1

    def _sample_presented(self, req: _Req, seen: dict[str, int], edge: int) -> None:
        """Record the first edge the bench drives the request's AW/AR (address and ID) and W."""
        assert self.sampler is not None
        h = self.sampler.handles[req.port]
        chan = "aw" if req.write else "ar"
        if chan not in seen:
            valid = self.sampler._int(h[f"{chan}valid"])
            if (
                valid == 1
                and self.sampler._int(h[f"{chan}addr"]) == req.addr
                and self.sampler._int(h[f"{chan}id"]) == req.ident
            ):
                seen[chan] = edge
        if req.write and "w" not in seen and self.sampler._int(h["wvalid"]) == 1:
            seen["w"] = edge

    async def _complete_blocked(self, reqs: list[_Req], tag: str, release_ps: int) -> None:
        """Episodes A, B and C: each blocked read completes with one R beat, OKAY, after the
        release B; a boot-ROM read returns the word the S1 read of the same address returned. The
        scratchpad word W0 a blocked read returns is recorded only; whether scratchpad contents
        survive a software uncore reset is open."""
        period_ps = self.period_ps
        for req in reqs:
            await self._wait(req, RELEASE_BOUND, "release")
            hs = self._grade(req, "RECONNECT")
            latency = "none" if not hs else str((hs[0].time_ps - release_ps) // period_ps)
            if hs and hs[0].time_ps <= release_ps:
                self.findings["BLOCK"].append(
                    f"{tag} {req.port} {req.label}: R at {hs[0].time_ps} ps, not after the "
                    f"release B at {release_ps} ps"
                )
            elif hs:
                self.min_release_latency = min(self.min_release_latency, int(latency))
            data = None if not hs else hs[0].data
            if req.addr != W_ADDR[0]:
                want = self.rom_ref.get(f"{req.port}@{req.addr:x}")
                if data is None or data != want:
                    self.findings["RECONNECT"].append(
                        f"{tag} {req.port} {req.label} 0x{req.addr:x}: read {_hx(data)}, "
                        f"the S1 read of the same boot-ROM word returned {_hx(want)}"
                    )
            self._obs(
                f"OBS-ISO-RECONNECT: port={req.port} latency={latency} rdata={_hx(data)} "
                f"request={req.label}",
                "CHK-OBS-ISO-RECONNECT",
            )
            self.counts["reconnect"] += 1
            self.counts["blocked_rd"] += 1

    async def _complete_blocked_writes(self, reqs: list[_Req], tag: str, release_ps: int) -> None:
        """Episodes D and E: each blocked write completes with one B, OKAY, after the release B,
        and a read of the same address from the same port returns the data it carried."""
        assert self.sampler is not None
        for req in reqs:
            await self._wait(req, RELEASE_BOUND, "release")
            b = self._grade(req, "RECONNECT")
            latency = "none" if not b else str((b[0].time_ps - release_ps) // self.period_ps)
            if b and b[0].time_ps <= release_ps:
                self.findings["BLOCK"].append(
                    f"{tag} {req.port} {req.label}: B at {b[0].time_ps} ps, not after the "
                    f"release B at {release_ps} ps"
                )
            elif b:
                self.min_release_latency = min(self.min_release_latency, int(latency))
            self._obs(
                f"OBS-ISO-RECONNECT: port={req.port} latency={latency} rdata=n/a "
                f"bresp={'none' if not b else _rname(b[0].resp)} request={req.label}",
                "CHK-OBS-ISO-RECONNECT",
            )
            self.counts["reconnect"] += 1
            self.counts["blocked_wr"] += 1
        for req in reqs:
            got = await self._do(req.port, f"{tag}_W_READBACK", req.addr, bucket="RECONNECT")
            if got != req.data:
                self.findings["RECONNECT"].append(
                    f"{tag} {req.port} 0x{req.addr:x}: read {_hx(got)} after the blocked write "
                    f"completed, the write carried {_hx(req.data)}"
                )
            cocotb.log.info(
                "CTRL-ISO-WRITE-READBACK: episode=%s port=%s addr=0x%x read %s, the blocked "
                "write carried %s",
                tag,
                req.port,
                req.addr,
                _hx(got),
                _hx(req.data),
            )

    async def _own_read_done(self, ctrl: _Req | None, tag: str) -> None:
        """The CPU-control read a manager issued under its own held request is answered OKAY
        once the boundary has reconnected."""
        if ctrl is None:
            return
        await self._wait(ctrl, RELEASE_BOUND, "release")
        hs = self._grade(ctrl, "RECONNECT")
        cocotb.log.info(
            "INFO-WINDOW: %s %s CPU-control read answered %s %s (last SCRATCH[0] write %s)",
            tag,
            ctrl.port,
            _rname(hs[0].resp) if hs else "none",
            _hx(hs[0].data) if hs else "X",
            _hx(self.ctrl_word),
        )

    async def _admit(self) -> None:
        dut = cocotb.top
        await self._boot_wait()
        await RisingEdge(dut.clk_smc_i)
        t1 = int(get_sim_time("ps"))
        await RisingEdge(dut.clk_smc_i)
        self.period_ps = max(1, int(get_sim_time("ps")) - t1)

        self.sampler = SmcPortHandshakeSampler(dut)
        cocotb.start_soon(self.sampler.run())
        self.valids = ClusterValidSampler(dut)
        self.valids_task = cocotb.start_soon(self.valids.run())
        await self._setup("S1")
        self._mark("ADMIT", 1)

    async def _boot_wait(self) -> None:
        """Fuse sense done and the cluster boundary de-isolated, each bounded."""
        dut = cocotb.top
        await self.wait_fuse_sense_done(FUSE_WAIT_BOUND_SMC_CYCLES)
        states = []
        for name in ("tb_fuse_sense_done", "tb_fuse_reset_n", "tb_rst_warm_smc_clk_n"):
            sig = getattr(dut, name)
            assert sig.value.is_resolvable, f"{name} is X/Z after the wait"
            states.append(f"{name}={int(sig.value)}")
        self.fuse_state = ",".join(states)
        self.waits += 3
        for cycle in range(BOOT_BOUND + 1):
            value = dut.tb_cpu_cluster_isolate.value
            if value.is_resolvable and int(value) == 0:
                break
            await RisingEdge(dut.clk_smc_i)
        else:
            self.expired += 1
            raise _Unanswered(f"tb_cpu_cluster_isolate still not 0 after {BOOT_BOUND} edges")
        self.waits += 1
        self.wait_log.append(f"cluster boundary de-isolated after {cycle} edges")

    async def _setup(self, tag: str) -> None:
        """S1 setup: pass-all inbound entry 0, the admit control, the idle CPU-control words,
        the scratchpad reference words W0..W3 and the boot-ROM reference words."""
        assert self.valids is not None
        for name, addr, value in (
            ("CONFIG", INBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG),
            ("START", INBOUND0_START, 0),
            ("END", INBOUND0_END, 0x00FF_FFFF_FFFF_FFFF),
        ):
            await self._sep_csr(f"INBOUND0_{name}", addr, write=True, data=value)
            rb = await self._sep_csr(f"INBOUND0_{name}_RB", addr)
            if rb != value:
                self.findings["OTHER"].append(f"inbound entry 0 {name} read {_hx(rb)}")
        got = await self._do("SYS_IN", "ADMIT_LOCAL_BASE", LOCAL_BASE_REG)
        assert got == LOCAL_BASE_RESET and not self.findings["OTHER"], (
            f"SYS_IN LOCAL_BASE through pass-all entry 0 read {_hx(got)}: {self.findings['OTHER']}"
        )
        cocotb.log.info(
            "CTRL-M1-ADMIT: %s SYS_IN 64-bit read of LOCAL_BASE @ 0x%x through pass-all inbound "
            "entry 0 answered OKAY %s",
            tag,
            LOCAL_BASE_REG,
            _hx(got),
        )
        timeout = await self._sep_csr("RESET_TIMEOUT_IDLE", RESET_TIMEOUT, bucket="DRAIN")
        if timeout != RESET_TIMEOUT_RESET:
            self.findings["DRAIN"].append(f"RESET_TIMEOUT idle {_hx(timeout)}, want reset value 0")
        ctrl = await self._sep_csr("RESET_CTRL_IDLE", RESET_CTRL, bucket="DRAIN")
        if ctrl is None or not ctrl & UNCORE_N or ctrl & CORE_LEVEL_N != CORE_LEVEL_N:
            raise _Unanswered(f"RESET_CTRL idle {_hx(ctrl)}: uncore and cores not all released")
        self.idle_ctrl = ctrl
        for i, (addr, value) in enumerate(zip(W_ADDR, W_REF)):
            await self._do("SEP_IN", f"W{i}_SEED", addr, write=True, data=value)
            rb = await self._do("SEP_IN", f"W{i}_SEED_RB", addr)
            if rb != value:
                self.findings["OTHER"].append(f"W{i} seed read back {_hx(rb)}, want {_hx(value)}")
        for port, addr in (("SEP_IN", ROM_A), ("SYS_IN", ROM_B), ("JTAG_IN", ROM_B)):
            got = await self._do(port, "ROM_REF", addr)
            self.rom_ref[f"{port}@{addr:x}"] = got
            image = _rom_image_word(addr)
            if not image or got != image:
                self.findings["RECONNECT"].append(
                    f"{tag} {port} boot-ROM reference 0x{addr:x} read {_hx(got)}, the "
                    f"{DUT_INIT_FILE} image word is {_hx(image)} (must be non-zero)"
                )
        seen = dict(self.valids.running_seen)
        cocotb.log.info(
            "CTRL-M1-VALID-MAP: %s running uncore, decoded L2 ar_valid high on %d edges and "
            "r_valid high on %d edges of the scratchpad and ROM traffic so far; RESET_CTRL %s "
            "RESET_TIMEOUT %s; ROM %s (image words 0x%x=%s 0x%x=%s)",
            tag,
            seen["l2_req.ar_valid"],
            seen["l2_resp.r_valid"],
            _hx(ctrl),
            _hx(timeout),
            {p: _hx(v) for p, v in self.rom_ref.items()},
            ROM_A,
            _hx(_rom_image_word(ROM_A)),
            ROM_B,
            _hx(_rom_image_word(ROM_B)),
        )
        if not (seen["l2_req.ar_valid"] and seen["l2_resp.r_valid"]):
            self.findings["VALIDS"].append(
                f"decoded L2 VALID bits never rose under running traffic: {seen}"
            )

    @staticmethod
    def _own(free: str) -> str | None:
        """SEP_IN reads SCRATCH[0] under its own held request; it has the spare ID for it."""
        return None if free == "SEP_IN" else "SEP_IN"

    async def _episode_reads(self, tag: str, free: str, plan: tuple[tuple[str, int], ...]) -> int:
        """Held reads from two managers; the third reads the status and writes the release."""
        reqs = [
            self._start(
                port,
                f"{tag}_{'ROM' if addr != W_ADDR[0] else 'W0'}_BLOCKED",
                addr,
                write=False,
                ident=DATA_ID[port],
            )
            for port, addr in plan
        ]
        ctrl = await self._window(reqs, tag, free, self._own(free))
        if tag == "A":
            self._mark("BLOCKED_A", len(reqs))
        release = await self._release(tag, free, len(reqs))
        await self._complete_blocked(reqs, tag, release)
        await self._own_read_done(ctrl, tag)
        await self._released(tag)
        return len(reqs)

    async def _episode_writes(self, tag: str, free: str, ports: tuple[str, ...]) -> int:
        """Held writes; the manager with no held request reads the status and writes the
        release, which has to complete under them."""
        await self._hold(tag)
        reqs = [
            self._start(
                port,
                f"{tag}_W_BLOCKED",
                W_PRIME[port][0],
                write=True,
                data=W_PRIME[port][1],
                ident=DATA_ID[port],
            )
            for port in ports
        ]
        ctrl = await self._window(reqs, tag, free, self._own(free))
        release = await self._release(tag, free, len(reqs))
        await self._complete_blocked_writes(reqs, tag, release)
        await self._own_read_done(ctrl, tag)
        await self._released(tag)
        return len(reqs)

    async def body(self) -> None:
        try:
            await self._admit()
            self._mark("RUNNING_CTRL", await self._ctrl_round(SCRATCH_RUNNING, "RUNNING"))
            await self._hold("A")
            self._mark("HOLD", 1)
            self._mark("HELD_CTRL", await self._ctrl_round(SCRATCH_HELD, "HELD"))

            for tag, free, plan in READ_EPISODES:
                if tag != "A":
                    await self._hold(tag)
                n = await self._episode_reads(tag, free, plan)
                if tag == "C":
                    await self._read_w("after_sw_uncore_reset")
                self._mark("RELEASE_A" if tag == "A" else f"EPISODE_{tag}", n)
            for tag, free, ports in WRITE_EPISODES:
                self._mark(f"EPISODE_{tag}", await self._episode_writes(tag, free, ports))
            await self._fresh()

            assert self.valids is not None and self.valids_task is not None
            self.valids.stop = True
            await self.valids_task
            self._report_valids()
            self._mark("VALIDS", self.valids.edges)
        except _Unanswered as exc:
            self.aborted = str(exc)
        finally:
            if self.sampler is not None:
                self.sampler.stop = True
            if self.valids is not None:
                self.valids.stop = True
        for port in PORTS:
            assert self.sampler is not None
            cocotb.log.info(
                "INFO-CLASSIFY: port=%s unanswered=%d; checker fires are simulator records in "
                "this log; last %s; %s",
                port,
                1 if self.aborted else 0,
                self.sampler.describe(port),
                self._probe_state(),
            )
        self._report()

    async def _read_w(self, when: str) -> None:
        """OBS-ISO-RECONNECT: W0..W3 as SEP_IN reads them now (whether scratchpad contents
        survive a software uncore reset, never compared)."""
        words = [await self._do("SEP_IN", f"W{i}_{when}", a) for i, a in enumerate(W_ADDR)]
        self._obs(
            f"OBS-ISO-RECONNECT: port=SEP_IN latency=n/a rdata=n/a when={when} "
            f"w0..w3={','.join(_hx(w) for w in words)} seeded={','.join(_hx(w) for w in W_REF)}",
            "CHK-OBS-ISO-RECONNECT",
        )

    async def _fresh(self) -> None:
        n = 0
        for i, port in enumerate(PORTS):
            payload = 0
            for beat in range(FRESH_BEATS):
                payload |= (0xF2E5_0000_0000_0000 | (i << 16) | beat) << (64 * beat)
            addr = FRESH_ADDR[port]
            wreq = self._start(
                port,
                "FRESH_WR",
                addr,
                write=True,
                data=payload,
                beats=FRESH_BEATS,
                ident=DATA_ID[port],
            )
            await self._wait(wreq, ACCESS_BOUND)
            self._grade(wreq, "RECONNECT")
            w = self.sampler.since(port, wreq.t0, "w") if self.sampler else []
            if len(w) != FRESH_BEATS or [x.last for x in w] != [0] * (FRESH_BEATS - 1) + [1]:
                self.findings["RECONNECT"].append(
                    f"{port} fresh write: W beats {len(w)} WLAST {[x.last for x in w]}"
                )
            rreq = self._start(
                port, "FRESH_RD", addr, write=False, beats=FRESH_BEATS, ident=DATA_ID[port]
            )
            await self._wait(rreq, ACCESS_BOUND)
            r = self._grade(rreq, "RECONNECT")
            got = 0
            for beat, hs in enumerate(r):
                got |= (hs.data or 0) << (64 * beat)
            if got != payload or any(hs.data is None for hs in r):
                self.findings["RECONNECT"].append(f"{port} fresh burst read data differs")
            n += 2
            self.counts["fresh"] += 2
        await self._read_w("after_fresh_bursts")
        self._mark("FRESH", n)

    def _report_valids(self) -> None:
        """S9: the L2 frontend request VALIDs and the cluster VALIDs under the cluster uncore
        reset graded, the MMIO R and B VALIDs recorded."""
        v = self.valids
        assert v is not None
        if v.edges == 0:
            self.findings["VALIDS"].append("no edge sampled with reset_applied=1")
        if v.isolate_xz:
            self.findings["VALIDS"].append(
                f"isolation-driven VALID X/Z on {v.isolate_xz} samples (OBS-ISO-VALIDS-ISOLATE)"
            )
        # The L2 frontend block holds AWVALID, WVALID and ARVALID toward the cluster low
        # while it is isolated (cpu.adoc, CPU AXI Isolation).
        l2_high = {k: len(t) for k, t in v.isolate_high.items() if k.startswith("l2_req.") and t}
        if l2_high:
            self.findings["VALIDS"].append(
                f"L2 frontend isolate drove a request VALID toward the cluster high with "
                f"reset_applied 1: samples per VALID {l2_high}, first at "
                f"{ {k: v.isolate_high[k][0] for k in l2_high} } ps"
            )
        # A request VALID the block holds low counts only when the fabric presents that
        # request to the block in the same window.
        absent = [k for k in ("aw_valid", "ar_valid") if not v.front_presented[k]]
        if absent:
            self.findings["VALIDS"].append(
                f"the fabric never presented {absent} at the L2 frontend block with "
                f"reset_applied 1: {v.front_presented}"
            )
        # The cluster's VALIDs at both blocks are low from the second edge of the cluster
        # uncore reset until it releases (cpu.adoc, CPU AXI Isolation).
        if v.uncore_low_edges == 0:
            self.findings["VALIDS"].append("no edge sampled with the cluster uncore reset low")
        if v.cluster_late_n:
            self.findings["VALIDS"].append(
                f"cluster-driven VALID not low on {v.cluster_late_n} samples after the first "
                f"sample of the cluster uncore reset low: {v.cluster_late}"
            )
        high = f"{v.cluster_high_n}:{v.cluster_high}" if v.cluster_high_n else "none"
        self._obs(
            f"OBS-ISO-VALIDS-CLUSTER: edges={v.edges} holds={len(v.hold_edges)} high={high} "
            f"xz={v.cluster_xz_n}{f':{v.cluster_xz}' if v.cluster_xz else ''} "
            f"hold_edges={v.hold_edges} uncore_low_edges_graded={v.uncore_low_edges} "
            f"not_low={v.cluster_late_n} high_at_first_low_sample={v.cluster_high_at_reset}",
            "CHK-OBS-ISO-VALIDS-CLUSTER",
        )
        highs = {k: (f"{len(t)}@{t[0]}ps" if t else "none") for k, t in v.isolate_high.items()}
        self._obs(
            f"OBS-ISO-VALIDS-ISOLATE: edges={v.edges} holds={v.hold_edges} high_edges={highs} "
            f"xz={v.isolate_xz} l2_request_valid_high={sum(l2_high.values())} "
            f"front_port_valid_edges={v.front_presented}",
            "CHK-OBS-ISO-VALIDS-ISOLATE",
        )

    # ---------------------------------------------------------------- report

    def _report(self) -> None:
        f = self.findings
        if self.sampler is not None and self.sampler.unresolved:
            f["OTHER"].append(f"X on inbound handshake lines: {self.sampler.unresolved}")
        if not self.aborted:
            if self.counts["drain"] != HOLDS or self.counts["cleared"] != HOLDS:
                f["DRAIN"].append(
                    f"{self.counts['drain']} holds applied and {self.counts['cleared']} releases "
                    f"cleared, want {HOLDS} of each"
                )
            if self.counts["free_rd"] != HOLDS or self.counts["free_release"] != HOLDS:
                f["FREE"].append(
                    f"{self.counts['free_rd']} status reads and {self.counts['free_release']} "
                    f"release writes of a manager with no held request, want {HOLDS} of each"
                )
            for chk, lines in self.chk_obs.items():
                if not lines:
                    f["OTHER"].append(f"{chk}: no OBS line")
                elif any("=X" in line for line in lines):
                    f["OTHER"].append(f"{chk}: X sample in {[x for x in lines if '=X' in x]}")
        for key, items in f.items():
            for item in items:
                cocotb.log.info("INFO-FINDING: %s %s", key, item)
        for text in self.evidence:
            cocotb.log.info("EVIDENCE: %s", text)
        if self.aborted:
            return
        if not f["DRAIN"]:
            cocotb.log.info(
                "CHK-ISO-DRAIN-APPLIED: %d episodes, set after drain, timeout 0, readback bit8=0, "
                "cleared after release (RESET_CTRL OKAY, reset_applied 1 within %d reads, "
                "reset_timeout 0 in every episode; the primary, cold and watchdog resets sampled "
                "released on %d clk_ref_i edges of the holds; reset_applied 0 after each of the "
                "%d releases)",
                self.counts["drain"],
                POLL_BOUND,
                self.counts["hold_samples"],
                self.counts["cleared"],
            )
        if not f["BLOCK"] and not f["RECONNECT"]:
            cocotb.log.info(
                "CHK-ISO-BLOCK-NO-RESPONSE: %d requests presented while reset_applied is 1 "
                "(AR/AW VALID with the request's address and ID, and W VALID for writes, sampled "
                "high in the window; CTRL-ISO-BLOCK-PRESENTED), 0 responses during %d-edge "
                "windows; the %d blocked reads of episodes A, B and C and the %d blocked writes "
                "of episodes D and E answered after the release B (latency > 0, shortest %d "
                "clk_smc_i edges)",
                self.counts["blocked"],
                WINDOW_N,
                self.counts["blocked_rd"],
                self.counts["blocked_wr"],
                self.min_release_latency,
            )
        if not f["RECONNECT"]:
            cocotb.log.info(
                "CHK-ISO-RECONNECT: %d blocked reads completed OKAY (episodes A, B, C; one R beat "
                "each, RLAST, boot-ROM words equal to their S1 reads and to the non-zero "
                "staged ROM image words), %d blocked writes completed with one OKAY B and read "
                "back the data they carried (episodes D, E), fresh bursts OKAY with "
                "data (%d AxLEN=%d accesses, every W beat accepted, one B, "
                "AxLEN+1 R beats, RLAST last only), reset_applied 0 after each release",
                self.counts["blocked_rd"],
                self.counts["blocked_wr"],
                self.counts["fresh"],
                FRESH_BEATS - 1,
            )
        if not f["FREE"]:
            cocotb.log.info(
                "CHK-CPU-CTRL-FREE-MANAGER: in each of %d episodes the manager with no request "
                "at the L2 frontend (SEP_IN, SYS_IN and JTAG_IN in turn) read RESET_TIMEOUT OKAY "
                "with reset_applied 1 and reset_timeout 0 inside %d clk_smc_i edges, and its "
                "RESET_CTRL release write answered OKAY inside %d edges, with the other "
                "managers' requests held (CTRL-FREE-MANAGER-STATUS, CTRL-FREE-MANAGER-RELEASE)",
                self.counts["free_release"],
                CTRL_WINDOW,
                ACCESS_BOUND,
            )
        if not f["CTRL"]:
            cocotb.log.info(
                "CHK-FRONTPORT-CTRL: running and held, %d CPU-control accesses OKAY, SCRATCH "
                "readback exact",
                self.counts["ctrl"],
            )
        if not f["OTHER"] and not f["VALIDS"]:
            graded = {
                "CHK-OBS-ISO-VALIDS-CLUSTER": "cluster VALIDs low from the second sample of "
                "the cluster uncore reset low, the counts of the samples with reset_applied 1 printed",
                "CHK-OBS-ISO-VALIDS-ISOLATE": "L2 frontend request VALIDs toward the cluster "
                "low on every edge with reset_applied 1, the MMIO R and B VALIDs recorded",
            }
            for chk, lines in self.chk_obs.items():
                cocotb.log.info(
                    "%s: %d OBS line(s), %s, no X sample; %s",
                    chk,
                    len(lines),
                    graded.get(chk, "recorded never compared"),
                    lines[-1],
                )

    def log_timeout_paths(self) -> None:
        text = (
            f"{self.waits} bounded waits, bound and last state per wait, {self.expired} expired: "
            f"fuse sense sub-waits bounded {FUSE_WAIT_BOUND_SMC_CYCLES} clk_smc_i rises, last "
            f"{self.fuse_state}; cluster de-isolate bounded {BOOT_BOUND} edges; every access "
            f"bounded {ACCESS_BOUND} clk_smc_i edges by First(event, ClockCycles), longest "
            f"{self.max_wait['access']}; RESET_TIMEOUT polls bounded {POLL_BOUND} reads, longest "
            f"{self.max_wait['poll']}; blocked-read completion after a graded release bounded "
            f"{RELEASE_BOUND} edges, longest {self.max_wait['release']}; counted windows "
            f"{WINDOW_N} edges (silence is the stated behaviour); in-window CPU-control read "
            f"window {CTRL_WINDOW} edges; reset-tree samples of the holds "
            f"{'; '.join(self._timeout_paths) or 'none'}; expiry prints INFO-CLASSIFY "
            f"(last AR/AW/W/R/B, rst_primary_smc_clk_no, isolate and drain probes) and fails "
            f"the leaf; {'; '.join(self.wait_log) or 'no expiry'}"
        )
        if self.expired:
            cocotb.log.info("INFO-TIMEOUT-PATHS: %s", text)
        else:
            cocotb.log.info("CHK-TIMEOUT-PATHS: %s", text)

    def nonvac_fence(self) -> None:
        terms = tuple(t for t, _time, _n, _p in self.fence)
        times = [time for _t, time, _n, _p in self.fence]
        problems = []
        if terms != FENCE:
            problems.append(f"terms {terms}, want {FENCE}")
        if not all(b > a for a, b in zip(times, times[1:])):
            problems.append(f"times not increasing {times}")
        problems += [f"{t}: {n} against {p}" for t, _x, n, p in self.fence if n <= 0 or n < p]
        detail = ", ".join(f"{t}@{time}ps={n}/{p}" for t, time, n, p in self.fence)
        if problems:
            cocotb.log.info("INFO-NONVAC-BROKEN: %s (%s)", "; ".join(problems), detail)
            return
        cocotb.log.info(
            "CHK-NONVAC: %s (counts and times per term: %s)",
            " < ".join(FENCE),
            detail,
        )

    def raise_findings(self) -> None:
        failed = [f"{k}: {v[0]} (+{len(v) - 1})" for k, v in self.findings.items() if v]
        if self.aborted:
            failed.insert(0, f"aborted: {self.aborted}")
        terms = tuple(t for t, _time, _n, _p in self.fence)
        if terms != FENCE:
            failed.append(f"fence {terms}")
        if self.expired:
            failed.append(f"{self.expired} bounded waits expired")
        assert not failed, "uncore-held L2-frontend findings: " + " | ".join(failed)
