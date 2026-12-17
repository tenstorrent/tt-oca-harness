# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Whole-map response expectation for sep_axi_map_refuse_test.

Every probe address is classified by ``env/sep_axi_decode_map.py``. A
reserved address must not answer OKAY. This walk grades refusal only: any
refusal is accepted and the code is logged. The code ``sep.rdl`` states for a
reserved span (``ocah_resp``) is graded by ``sep_unmapped_access_policy_test``
at the points that test probes.
``sep_fabric_deadspace_decode_test`` owns the dead tail inside a window.
This sequence owns the gaps between windows, and the space past the register
extent of the units whose rows ``env/sep_axi_decode_map.py`` takes from the
generated export. In the EDN and CSRNG pages the first words past the extent
answer from the unit and latch its ``PERIPH_BUS_ERR_STATUS`` bit (a Past
Extent note of the memory map); the run grades no status bit or interrupt, so
the latch changes no verdict here.

Addresses that would disturb the run are excluded by name with a reason, the
way the register sweep does it. A silent skip is a bug.
"""

from __future__ import annotations

from dataclasses import dataclass

from env.sep_axi_agent import SepAxiOp
from env.sep_axi_decode_map import (
    _LOGICAL,
    _SYS_ROWS,
    _aperture,
    _block_span,
    _gen_span,
    _map_label_span,
    may_complete,
    region_of,
    spec_regions,
)
from env.sep_decode_resp import sep_map_row
from env.sep_seeded_rng import SepSeededRng
from sep_reg_meta import SEP_CPU_CTRL, SEP_RESET_CTRL, sym

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq

RESP_OKAY = 0
RESP_SLVERR = 2
RESP_DECERR = 3

# Live-bus control. sep_cpu_ctrl SEP_NMI_VEC is a known-good decode target with a
# non-zero generated reset and no read side effects, so a refusal elsewhere in the
# run is a decode result and not a dead bus. A register whose reset is 0 would be a
# zero-vs-zero compare and would also pass against a tied-off decode. Address and
# expected value come from the generated SystemRDL export.
MAPPED_CSR_ADDR = SEP_CPU_CTRL.addr("SEP_NMI_VEC")
MAPPED_CSR_EXP = SEP_CPU_CTRL.reset32("SEP_NMI_VEC")
ROM_ONE_PAST = sym("SEP_BOOT_ROM_MEM_BASE_ADDR") + sym("SEP_BOOT_ROM_MEM_SIZE")
# First byte past the eFuse token register block (EFUSE_MMR) in the generated
# export. No RDL block owns the span from here to the eFuse shadow map.
OTP_ONE_PAST = sym("SEP_EFUSE_WRAP_EFUSE_MMR_REG_MAP_BASE_ADDR") + sym(
    "SEP_EFUSE_WRAP_EFUSE_MMR_REG_MAP_SIZE"
)

# Live words a refused read must not return. A refusal is the decoder's DECERR
# or the past-extent SLVERR of the unit (doc/trm/src/memory_map.adoc:82-91,
# hw/sys/sep/doc/memory_map.adoc:81-83), never a live word of another register,
# so a refused read that hands back one of these values has aliased onto it.
# The set is the live-bus control plus the first word of the two blocks that
# directed read anchors sit directly above: the reset controller (anchor
# 0x1080_3008) and the boot ROM (ROM_ONE_PAST).
# Each is sampled at run time over the ordinary path; a zero word is dropped,
# because it cannot tell a refusal that returns zero from an aliased zero.
LIVE_DATA_ADDRS: tuple[tuple[int, str], ...] = (
    (MAPPED_CSR_ADDR, "SEP_CPU_CTRL.SEP_NMI_VEC"),
    (SEP_RESET_CTRL.addr("SW_RESET_N"), "SEP_RESET_CTRL.SW_RESET_N"),
    (sym("SEP_BOOT_ROM_MEM_BASE_ADDR"), "boot ROM word 0"),
)

# Reserved spans that must not be probed, each with the reason. These are
# excluded from stimulus, not from the contract: the map still says reserved.
_PROBE_EXCLUDE: dict[tuple[int, int], str] = {
    # Reading the CPU TCM aperture with the core held off drives the LSU stub
    # rather than the fabric, so the response says nothing about decode.
    _gen_span("logical:sep_cpu_resources", _LOGICAL): "CPU TCM aperture, not fabric-decoded here",
    # The external chiplet, SMC and SMU apertures leave SEP entirely; the
    # responder is the testbench, so a refusal there is a TB property.
    _gen_span("logical:external_region", _LOGICAL): "external chiplet aperture, TB-terminated",
    (
        _gen_span("logical:smc", _LOGICAL)[0],
        _gen_span("logical:smu", _LOGICAL)[1],
    ): "external SMC and SMU apertures, TB-terminated",
    # The system-bus reserved span is graded for refusal and for its sep.rdl
    # code by sep_unmapped_access_policy_test.
    (0x10A4_0000, 0x10A5_FFFF): "reserved SYS gap, graded by sep_unmapped_access_policy_test",
    # SEP External: memory_map.adoc gives an adopter-defined response.
    _gen_span("logical:sep_external", _LOGICAL): "SEP External window, adopter-defined",
}


def _excluded(addr: int) -> str | None:
    for (lo, hi), why in _PROBE_EXCLUDE.items():
        if lo <= addr <= hi:
            return why
    return None


@dataclass(frozen=True)
class MapProbe:
    addr: int
    op: str  # "r" | "w"
    unit: str  # spec Unit column, for the failure message
    anchor: bool  # True = walked every seed


# The walk must stay at least this wide. Below it, a reserved row has stopped
# yielding addresses and the run is proving less than it reports.
PROBE_FLOOR = 18

# Reserved rows that cannot fill their probe quota. They are counted, and a
# new one has to be understood rather than absorbed.
SHORT_ROW_LIMIT = 5

# Anchors that survive the exclude list. A drop here does not move
# short_regions, so the count is held on its own.
ANCHOR_KEPT = 11

# Reserved gaps walked on every seed: one address just past the end of a live
# block, from the generated register and memory-map exports. All eleven lie
# outside the probe exclude list.
_RESET_CTRL_PAST = _block_span("SEP_RESET_CTRL")[1] + 1
# The EDN row's Past Extent note gives a span the EDN answers itself; the first
# address past it is the refused one.
_EDN_PAST = sep_map_row(_block_span("EDN")[0]).past_from
# Bench picks inside the span that no detailed SEP-local row describes; the map
# gives that span no symbol.
_SEP_LOCAL_HOLE_RD = 0x10FF_0000
_SEP_LOCAL_HOLE_WR = 0x10FF_1000
_ANCHORS: tuple[tuple[int, str], ...] = (
    (ROM_ONE_PAST, "r"),
    (_RESET_CTRL_PAST, "r"),  # first byte above the reset controller
    (_RESET_CTRL_PAST, "w"),
    (_EDN_PAST, "r"),  # past the span the EDN answers itself (no latch)
    (_aperture("KM_MAILBOX_SEP_REG_MAP_BASE_ADDR")[1] + 1, "r"),  # above the Key Manager window
    (OTP_ONE_PAST, "r"),  # past the eFuse token register block
    (_aperture("ENTROPY_POOL_REG_MAP_BASE_ADDR")[1] + 1, "r"),  # above the entropy pool
    (_SYS_ROWS[-1][1] + 1, "r"),  # above the system-bus window
    (_map_label_span("stee_region")[1] + 1, "r"),  # above the STEE remap region
    (_SEP_LOCAL_HOLE_RD, "r"),
    (_SEP_LOCAL_HOLE_WR, "w"),
)


class SepAxiMapRefuseCfg:
    """Anchors every seed, plus seed-selected addresses from reserved rows."""

    def __init__(self, seed: int, *, per_region: int = 2) -> None:
        self.seed = seed
        regions = spec_regions()
        rng = SepSeededRng(seed)

        probes: list[MapProbe] = []
        self.skipped: dict[str, int] = {}
        seen: set[tuple[int, str]] = set()

        for addr, op in _ANCHORS:
            why = _excluded(addr)
            if why is not None:
                self.skipped[why] = self.skipped.get(why, 0) + 1
                continue
            if not may_complete(addr, regions):
                reg = region_of(addr, regions)
                probes.append(MapProbe(addr, op, reg.unit if reg else "?", True))
                seen.add((addr, op))

        # Reserved rows, coarse ones last so the fine gaps are probed first.
        reserved = [r for r in regions if r.reserved]
        self.short_regions: dict[str, tuple[int, int]] = {}
        for reg in reserved:
            why = _excluded(reg.base)
            if why is not None:
                self.skipped[why] = self.skipped.get(why, 0) + 1
                continue
            added, spins = 0, 0
            while added < per_region and spins < 16:
                spins += 1
                addr = rng.randrange(reg.base, reg.end_addr + 1) & ~0x3
                if addr < reg.base:
                    continue
                op = "r" if rng.getrandbits(1) else "w"
                if (addr, op) in seen:
                    continue
                why = _excluded(addr)
                if why is not None:
                    self.skipped[why] = self.skipped.get(why, 0) + 1
                    continue
                seen.add((addr, op))
                probes.append(MapProbe(addr, op, reg.unit, False))
                added += 1
            if added < per_region:
                # Probe count is the coverage claim; record the shortfall.
                key = f"0x{reg.base:08x}"
                self.short_regions[key] = (added, per_region)

        if not probes:
            raise RuntimeError(
                "no reserved probe survived the exclusions; the refuse test "
                "would pass without asking the DUT anything"
            )
        self.probes = tuple(probes)

    def summary(self) -> str:
        n_anchor = sum(1 for p in self.probes if p.anchor)
        skips = " ".join(f"{k}={v}" for k, v in sorted(self.skipped.items()))
        short = " ".join(f"{k}={g}/{w}" for k, (g, w) in sorted(self.short_regions.items()))
        return (
            f"seed={self.seed} probes={len(self.probes)} anchors={n_anchor} "
            f"random={len(self.probes) - n_anchor} "
            f"skip=[{skips}] short=[{short}]"
        )


class SepAxiMapRefuse:
    """Drives one map probe and reports whether the fabric refused it."""

    def __init__(self, test) -> None:
        self.test = test
        self.refused = 0
        self.decerr = 0
        self.slverr = 0
        # addr -> (value, label) of the live words sampled by sample_live().
        self.live: dict[int, tuple[int, str]] = {}
        self.reads_compared = 0

    async def _access(self, op: SepAxiOp, addr: int, *, wdata: int = 0):
        seq = SepAxiAccessSeq(
            f"maprefuse_{op.value}_0x{addr:08x}",
            op=op,
            addr=addr,
            wdata=wdata,
            length=4,
            size=2,
            expect_error=True,
        )
        await self.test.start_seq(seq)
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF, seq.timed_out

    async def mapped_csr(self) -> str | None:
        """None when the mapped control read OKAY with its reset value.

        Read through the ordinary path, with no DECERR credit armed: this
        address must complete, so an error response here is a failure rather
        than an expected refusal.
        """
        seq = SepAxiAccessSeq(
            f"maprefuse_ctrl_0x{MAPPED_CSR_ADDR:08x}",
            op=SepAxiOp.READ,
            addr=MAPPED_CSR_ADDR,
            length=4,
            size=2,
        )
        await self.test.start_seq(seq)
        if seq.timed_out:
            return f"mapped CSR 0x{MAPPED_CSR_ADDR:08x} timed out"
        if seq.resp_code != RESP_OKAY:
            return f"mapped CSR 0x{MAPPED_CSR_ADDR:08x} resp={seq.resp_code}, expected OKAY"
        got = seq.rdata & 0xFFFF_FFFF
        if got != MAPPED_CSR_EXP:
            return (
                f"mapped CSR 0x{MAPPED_CSR_ADDR:08x} read 0x{got:08x}, "
                f"expected the generated reset 0x{MAPPED_CSR_EXP:08x}"
            )
        return None

    async def sample_live(self) -> str | None:
        """Read LIVE_DATA_ADDRS over the ordinary path. None when all read OKAY."""
        for addr, label in LIVE_DATA_ADDRS:
            seq = SepAxiAccessSeq(
                f"maprefuse_live_0x{addr:08x}", op=SepAxiOp.READ, addr=addr, length=4, size=2
            )
            await self.test.start_seq(seq)
            if seq.timed_out or seq.resp_code != RESP_OKAY:
                return (
                    f"live word {label} 0x{addr:08x} resp={seq.resp_code} timed_out={seq.timed_out}"
                )
            val = seq.rdata & 0xFFFF_FFFF
            if val:
                self.live[addr] = (val, label)
        return None

    async def probe(self, item: MapProbe) -> str | None:
        """None when the fabric refused. A string names the failure."""
        # One DECERR credit, the way the deadspace probe does it: the monitor
        # treats an unexpected DECERR as a protocol error otherwise.
        self.test.env.axi_monitor.arm_expected_decerr(1)
        data_fail: str | None = None
        if item.op == "w":
            resp, _rd, timed_out = await self._access(SepAxiOp.WRITE, item.addr, wdata=0xFFFF_FFFF)
        else:
            resp, rd, timed_out = await self._access(SepAxiOp.READ, item.addr)
            # The data of a refused read is compared whatever its flavour: a
            # refusal that returns a live word has aliased onto that register.
            if not timed_out and resp != RESP_OKAY:
                self.reads_compared += 1
                for live_addr, (val, label) in self.live.items():
                    if rd == val:
                        data_fail = (
                            f"r 0x{item.addr:08x} ({item.unit}) refused with resp={resp} "
                            f"but returned 0x{rd:08x}, the live value of {label} "
                            f"0x{live_addr:08x}"
                        )
                        break

        # A standing credit absorbs the next unexpected DECERR anywhere on this
        # bus, so a probe that saw no DECERR beat hands it back. Keyed off the
        # response rather than the monitor tally: the monitor counts on its own
        # clock edge, which may not have run when start_seq returns.
        if timed_out or resp != RESP_DECERR:
            self.test.env.axi_monitor.release_expected_decerr(1)

        if timed_out:
            return (
                f"{item.op} 0x{item.addr:08x} ({item.unit}) timed out; a "
                "reserved address must be refused, not left hanging"
            )
        if resp == RESP_OKAY:
            return (
                f"{item.op} 0x{item.addr:08x} resp=OKAY, expected refuse -- "
                f"memory_map.adoc lists this address as reserved ({item.unit})"
            )
        # A refusal is an AXI error response. EXOKAY is a success code, so it
        # fails here like OKAY does.
        if resp not in (RESP_SLVERR, RESP_DECERR):
            return (
                f"{item.op} 0x{item.addr:08x} resp={resp}, expected a refusal "
                f"(SLVERR={RESP_SLVERR} or DECERR={RESP_DECERR}) -- memory_map.adoc "
                f"lists this address as reserved ({item.unit})"
            )
        self.refused += 1
        if resp == RESP_DECERR:
            self.decerr += 1
        else:
            self.slverr += 1
        return data_fail


def _selftest() -> None:
    cfg = SepAxiMapRefuseCfg(1)
    # Both channels on every seed. The write anchor is what guarantees it, so a
    # map change that routes that address must fail here rather than quietly
    # reducing the walk to reads.
    for seed in (1, 2, 3):
        c = SepAxiMapRefuseCfg(seed)
        ops = {p.op for p in c.probes}
        assert ops == {"r", "w"}, f"seed {seed} covers only {ops}"
        # A floor on the walk. Rows the crossbar routes yield nothing, which is
        # correct, but the shortfall is otherwise only logged -- so a map or
        # crossbar change that routed more rows could shrink the walk toward
        # the anchors while the run still reported a clean pass.
        assert len(c.probes) >= PROBE_FLOOR, (
            f"seed {seed} built {len(c.probes)} probes, below the floor of "
            f"{PROBE_FLOOR}; a reserved row stopped yielding addresses"
        )
        assert len(c.short_regions) <= SHORT_ROW_LIMIT, (
            f"seed {seed} left {len(c.short_regions)} reserved row(s) short of "
            f"their quota, above the limit of {SHORT_ROW_LIMIT}"
        )
        n_anchor = sum(1 for p in c.probes if p.anchor)
        assert n_anchor == ANCHOR_KEPT, (
            f"seed {seed} kept {n_anchor} anchors, expected {ANCHOR_KEPT}"
        )
    assert len(cfg.probes) >= 10, f"only {len(cfg.probes)} probes"
    # Every probe must be reserved per the spec, or the test is asking the DUT
    # to refuse something it is supposed to answer.
    regions = spec_regions()
    for p in cfg.probes:
        assert not may_complete(p.addr, regions), (
            f"probe 0x{p.addr:08x} is allocated ({p.unit}); refusing it would "
            "be a false expectation"
        )
        assert _excluded(p.addr) is None, f"probe 0x{p.addr:08x} is excluded"
    # Seed-stable membership: the anchor set does not move.
    a1 = {(p.addr, p.op) for p in SepAxiMapRefuseCfg(1).probes if p.anchor}
    a2 = {(p.addr, p.op) for p in SepAxiMapRefuseCfg(2).probes if p.anchor}
    assert a1 == a2, "anchor set moved with the seed"


_selftest()
