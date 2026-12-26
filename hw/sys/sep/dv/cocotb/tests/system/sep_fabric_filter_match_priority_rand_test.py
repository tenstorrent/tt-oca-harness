# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Filter match, priority, source ID, default deny and granule on both SEP filters.

The inbound filter (System Interface master on ``m_axi``) and the outbound
filter (CPU-LSU master on ``s_axi``, through the route demux) decide every
probe of this leaf. The expected verdict of each probe comes from the filter
reference model ``env.sep_filter_model``, written from
``hw/ip/axi_filter/doc/index.adoc`` ("Instances", "Match, Then Permit",
"Address Range Granule", "Blocked Transactions"),
``hw/ip/axi_filter/regs/gen/adoc/filter_ctrl.adoc`` and
``hw/sys/smc/doc/assets/smc-traffic-filters.svg`` (``src_id`` against
AxUSER[3:0]). No TRM sentence names the source-ID carrier; that figure is the
approved source for it (approved exception "Source ID carrier", recorded
with its scope, approved-against revisions and review trigger as the stand-in
entry ``sep-standin-src-id-carrier`` of ``hw/sys/sep/dv/docs/SEP_TB_ARCH.adoc``;
see also the specification-question row "Source ID carrier of an inbound
request" of ``hw/sys/sep/dv/docs/SEP_VPLAN.adoc``). The model reads only the programmed
entry fields and the probe attributes.

Address sources:

* the outbound route: ``hw/sys/sep/doc/fabric.adoc`` ("Fabric Topology"). The
  SMU aperture passes to the outbound filter with the source ID set to SEP. The AP
  and STEE output remaps replace the address with ``offset[55:19]`` joined
  with the region address bits [18:0]
  (``hw/ip/output_remap/regs/gen/adoc/output_remap.adoc``, ``region_attrs``)
  and set the source ID to OTHERS (0);
* the units: ``hw/sys/sep/regs/sep.rdl:54-129``.

Legs:

* leg 3, default deny: the reset state, all 48 entries armed but disabled,
  the wide-range control and the enabled control entry per instance;
* leg 1, match and priority: (entry state, attribute) cells on a seeded entry
  stack, and the corner cells fall-through (a), permission block (b), burst
  fall-through (c, inbound), disabled lowest entry (d), read and write that
  choose different entries (e, inbound; an outbound path sets NS from the
  address) and no match (g);
* leg 2, source ID: exact, mismatch, wildcard, fall-through and upper AxUSER
  bits inbound; OTHERS against the AP and STEE remaps; on the SMU aperture
  outbound, two wildcard probes with distinct LSU AxUSER values, each graded
  equal to the drawn value at its s_axi handshake, read SEP's source ID off
  PR-OUT (graded as one value for both and equal to SEP's ID,
  0xF, ``doc/integrator/src/smu-composition.adoc`` SEP row, with the reserved
  AxUSER[11:4] 0, ``smu-composition.adoc:237-238``: CHK-FILT-SRC-ID),
  and the exact and
  mismatch cells then take that ID as stimulus, so they grade that the
  outbound filter matches ``src_id`` against the replaced AxUSER[3:0];
* leg 4, granule: seven (granule, shape, instance) cells probed at the widened
  edges;
* leg 5, one-page burst windows: every entry of both banks holds an enabled
  ``allow_burst`` 1 window whose START_ADDR and END_ADDR lie inside one 4 KiB
  page and miss its base and top, each entry on its own page of a run of
  contiguous pages, with ``src_id`` nonzero and equal to the probe source ID
  (a drawn value inbound, SEP's ID outbound). Two probes per entry at the page
  base and top admit only through the 4 KiB widening, and a read and a write
  on the page below and the page above every window match no entry and
  reach no PR-XEXT, PR-CSR or PR-OUT tap (CHK-FILT-PAGE). Each entry reads back the page base and top
  (CHK-FILT-PAGE-RB, ``filter_ctrl.rdl:94-102``). Outbound probes carry the
  VeeR LSU attributes. The leg runs with the FCOV graded window closed and
  draws from its own salted stream of the run seed.

Checkers: CHK-FILTER-CELL, CHK-FILTER-SRC, CHK-FILT-SRC-ID, CTRL-FILTER-RAND (stimulus
completeness, no DUT claim), CHK-RESET-DENY, CHK-RESET-DENY-IN,
CHK-RESET-DENY-ARMED, CHK-RESET-DENY-CONTROL, CHK-RESET-DENY-SI, CHK-GRANULE,
CHK-FILT-GROUP, CHK-FILT-PAGE, CHK-FILT-PAGE-RB. CHK-RESET-DENY-IN: in the reset state, every inbound probe of
the fixed reset-round list answers DECERR, no probe reaches a target, and the
staged words keep their staged value, because every ``entry_enabled`` resets
to 0 (``hw/ip/axi_filter/regs/filter_ctrl.rdl:31-35``), a disabled entry never
matches (``hw/ip/axi_filter/doc/index.adoc:54``), unmatched SEP inbound traffic
is blocked (``index.adoc:31``, ``:67-69``) and a blocked transaction ends in
DECERR (``index.adoc:149-153``). It rests on CTRL-FILTER-ACTIVE, because the
SEP inbound filter is bypassed while SEP-scope debug is open.
CHK-RESET-DENY-SI: in the reset and the armed state, the System Interface
reads of the extension window and of ``0x4000_0100`` answer DECERR with no AR
on PR-INFLT, because no enabled entry matches and a blocked transaction ends in
DECERR (``hw/ip/axi_filter/doc/index.adoc``, Blocked Transactions). CHK-GRANULE
also grades the START_ADDR / END_ADDR read-back after the entry write: the
rounded values when both ends land in one granule, otherwise the programmed
values (``filter_ctrl.rdl``, ``START_ADDR``). CHK-FILT-GROUP: one
inbound entry that covers a staged SRAM word with a drawn non-zero
``src_id``, read with AxUSER[3:0] = ``src_id`` and AxUSER[11:4] equal to and
different from the entry ``group_id``, admits both reads (OKAY, a target
handshake and the staged data): group ID matching is disabled on every
filter instance, so ``group_id`` has no effect
(``hw/ip/axi_filter/doc/index.adoc``, Instances). Each nibble of the
``differ`` AxUSER[11:4] is non-zero (0 matches any ``group_id``) and differs
from ``group_id``, and the PASS line logs both nibbles. CTRL-FILT-USER shows the issued
AxUSER, bits 11:4 included, on PR-INFLT at the filter output for the
``equal``, ``differ`` and ``upper_bits`` probes. CTRL-FILTER-ACTIVE is the bring-up
precondition. The inbound cells that open tests grade run as controls and log
CTRL-FILTER-CELL lines. Every admitted outbound probe must
show PR-OUT handshakes only at its predicted outbound address
(CTRL-PR-OUT-ADDR).

Not graded here: the ``locked`` bit, the
filter register storage, the SEP debug bypass, and the response of the
extension-window read that the wide control entry admits, which the bench
responder on ``axi_extension_axi`` gives (INFO-WIDE-CTRL).

Run mode: no_cpu, real PROD fuse sense with SEC_DIS 0 and fixed SIP_DIS and
SYS_DIS whose DBG_1 bit 0 is clear, so the inbound filter is active.
RANDCFG (legs 1, 2, 4, 5) and RAND-REP (leg 3); every draw comes from
``SepSeededRng`` and the run seed.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import cocotb
import pyuvm
from cocotb.triggers import ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_axi_chan_mon import SepAxUserMon
from env.sep_fabric_common import (
    RESP_DECERR,
    RESP_OKAY,
    SEP_SOURCE_ID,
    SepSrcIdGrade,
    draw_src_users,
    lsu_attrs,
    outbound_ns,
)
from env.sep_fabric_common import RESP_NAME as _RESP
from env.sep_fabric_tap import AXPROT_LSU, start_taps, stop_taps
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_filter_model import TERM_SRC, FilterEntry, FilterModel, FilterVerdict
from env.sep_lcc_golden import LC_PROD, LCC_FEAT_CTRL, feat_ctrl_expected
from env.sep_rebase_model import XBAR_LIMIT
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL, RegBlock, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_fabric_csr_bank_seq import AP_BASE, DBW_RO_VAL, INFILT_BASE, STEE_BASE
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank
from seq_lib.sep_outbound_remap_seq import (
    AP_REGION_BASE,
    IDX_START,
    REMAP_ATTRS,
    REMAP_OFFSET_MASK,
    REMAP_VALID,
    STEE_REGION_BASE,
)

TEST = "sep_fabric_filter_match_priority_rand_test"

AXI_BURST_INCR = 1
M32 = 0xFFFF_FFFF
M64 = (1 << 64) - 1
# ext_debug_bus_o[191:160]: outbound filter hit lane [191:176] and inbound
# filter hit lane [175:160] (hw/sys/sep/rtl/sep.sv, debug bus assembly).
DBG_FILTER_LSB = 160

# Pinned image: PROD, SEC_DIS 0, DBG_1 bit 0 clear in both disable vectors.
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0E
_SYS_DIS = 0x00FF_00FF_00FF_00FE
_MAX_SENSE_CYCLES = 20_000

# Units (hw/sys/sep/regs/sep.rdl:54-129).
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
SCRATCH_BASE = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_BASE_ADDR")
SCRATCH_BYTES = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_SIZE")
# Register stride of the scratch bank and the byte width of its data field.
SCRATCH_STRIDE = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_1__REG_ADDR") - sym(
    "SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_0__REG_ADDR"
)
SCRATCH_DATA_BYTES = (
    RegBlock("SEP_SCRATCH_WRAP_SCRATCH_COLD").field_width("SCRATCH_0_", "data") // 8
)
if (SCRATCH_STRIDE, SCRATCH_DATA_BYTES) != (8, 4):
    raise RuntimeError(
        f"scratch stride {SCRATCH_STRIDE} and data width {SCRATCH_DATA_BYTES} bytes; the "
        "scratch probes assume 8 and 4"
    )
# Entry ranges of a scratch cell are placed from the scratch-cold base to the
# end of the scratch-warm block: the filter compares addresses only, and the
# block above holds the ranges that do not cover the probe. No probe targets
# scratch-warm.
SCRATCH_PLACE_LO = SCRATCH_BASE
SCRATCH_PLACE_HI = (
    sym("SEP_SCRATCH_WRAP_SCRATCH_WARM_REG_MAP_BASE_ADDR")
    + sym("SEP_SCRATCH_WRAP_SCRATCH_WARM_REG_MAP_SIZE")
    - 1
)
MBOX_WORD = sym("AXIL_MAILBOX_OUTBOUND_MAILBOX_0_REG_MAP_BASE_ADDR")
CRYPTO_WORD = sym("AES_REG_MAP_BASE_ADDR")
CPU_CTRL_WORD = SEP_CPU_CTRL.addr("SEP_GLOBAL_BASE_ADDR")
FILTER_PAGE_WORD = INFILT_BASE
# Inbound register classes of the deny probes; their unit sits behind no
# PR-XEXT or PR-CSR tap, so their allow control reads PR-INFLT.
REG_CLASSES = ("mbox", "crypto", "fpage", "cpuctrl")
EXT_BASE = sym("SEP_EXTERNAL_REG_MAP_BASE_ADDR")
EXT_END = EXT_BASE + sym("SEP_EXTERNAL_REG_MAP_SIZE") - 1
SHIM_BASE = sym("SEP_EXTERNAL_EFUSE_SHIM_CTRL_REG_MAP_BASE_ADDR")
SHIM_SIZE = sym("SEP_EXTERNAL_EFUSE_SHIM_CTRL_REG_MAP_SIZE")
# A word above the peripheral crossbar limit (input fabric).
XBAR_LIMIT_WORD = XBAR_LIMIT + 0x100
SMU_BASE = SEP_CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR")
SMU_END = SMU_BASE + SEP_CPU_CTRL.reset("SMU_REGION_SIZE") - 1
# Stores below this stay clear of the console word the bench responder decodes
# at the SMU base (tb/sep_outbound_mbx.sv, StdoutAddr).
SMU_SAFE_LO = SMU_BASE + 0x2000

# Output remap region 0 (hw/ip/output_remap/regs/gen/adoc/output_remap.adoc).
REGION_BITS = 19
# Test-chosen non-identity remap offsets (any offset with bits 55:19 set).
AP_OFFSET = 0x20_0000_0000
STEE_OFFSET = 0x28_0000_0000
if IDX_START != REGION_BITS:
    raise RuntimeError(f"output remap region span is 2^{IDX_START}; the contract states 2^19")
REMAP_FIELDS = REMAP_OFFSET_MASK | REMAP_VALID

ARMED_END = (1 << 48) - 1
G4K = 0x1000
# allow_burst 0 granule: 2^data_bus_width bytes (filter_ctrl.rdl FILTER_CONFIG).
G8 = 1 << DBW_RO_VAL

# Leg 5 draws from its own stream, so the draws of the other legs do not
# depend on it.
PAGE_SALT = 0x9A6E_F11D
# AxPROT[1] of an LSU access, the only master the s_axi path stands in for
# (hw/sys/sep/doc/cpu.adoc, sep-cpu-axprot-table).
LSU_PROT1 = (AXPROT_LSU >> 1) & 1


def remap_target(offset: int, local: int, region_base: int) -> int:
    """Outbound address of an AP or STEE region-0 access (output_remap.adoc)."""
    intra = (local - region_base) & ((1 << REGION_BITS) - 1)
    return ((offset >> REGION_BITS) << REGION_BITS) | intra


@dataclass
class Probe:
    """One transaction of the leaf: master, target class, attributes."""

    inst: str  # "in" (SI, inbound filter) or "out" (LSU, outbound filter)
    cls: str  # sram, scratch, mbox, crypto, fpage, cpuctrl, smu, ap, stee
    addr: int  # master address
    faddr: int  # address at the filter
    write: bool
    prot1: int = 0
    user: int = 0  # master AxUSER
    fuser: int = 0  # AxUSER[3:0] at the filter
    axlen: int = 0
    nbytes: int = 8
    lsu: bool = False  # outbound: drive the VeeR LSU AxPROT/AxCACHE/AxREGION/AxID

    @property
    def fns(self) -> int:
        """AxPROT[1] at the filter: as issued inbound, as the path sets it outbound."""
        return self.prot1 if self.inst == "in" else outbound_ns(self.cls, self.faddr)

    @property
    def dir(self) -> str:
        return "W" if self.write else "R"


@dataclass
class Result:
    resp: int
    data: int | None
    target_seen: int
    out_seen: int
    readback: int | None
    verdict: FilterVerdict
    perm: int
    inflt_user: tuple = ()  # AxUSER of each PR-INFLT beat of an inbound probe


@pyuvm.test()
class sep_fabric_filter_match_priority_rand_test(sep_base_test):
    """Both filters: lowest match wins, failed terms fall through, unmatched traffic is refused."""

    required_evidence = (
        "CHK-FILTER-CELL",
        "CHK-FILTER-SRC",
        "CHK-RESET-DENY",
        "CHK-RESET-DENY-IN",
        "CHK-RESET-DENY-ARMED",
        "CHK-RESET-DENY-CONTROL",
        "CHK-GRANULE",
        "CHK-FILT-GROUP",
        "CHK-RESET-DENY-SI",
        "CHK-FILT-SRC-ID",
        "CHK-FILT-PAGE",
        "CHK-FILT-PAGE-RB",
    )

    # ------------------------------------------------------------------
    # Graded window
    # ------------------------------------------------------------------
    def _gate(self, graded: bool) -> None:
        if graded:
            open_graded_window(TEST, self.logger)
        else:
            close_graded_window(self.logger)

    # ------------------------------------------------------------------
    # Bus access
    # ------------------------------------------------------------------
    async def _lsu(
        self,
        op,
        addr,
        *,
        wdata=0,
        length=4,
        size=2,
        prot=None,
        user=0,
        expect_error=False,
        axi_id=0,
        attrs=None,
    ):
        seq = SepAxiAccessSeq(
            "fmp_lsu",
            op=op,
            addr=addr,
            wdata=wdata,
            length=length,
            size=size,
            prot=prot,
            user=user,
            axi_id=axi_id,
            attrs=attrs,
            expect_error=expect_error,
            allow_unverified_write_resp=(op is SepAxiOp.WRITE and expect_error),
        )
        await self.start_seq(seq)
        return seq

    async def _lrd(self, addr: int, length: int = 4) -> int:
        seq = await self._lsu(SepAxiOp.READ, addr, length=length, size=2 if length == 4 else 3)
        assert seq.resp_ok, f"LSU read 0x{addr:08x} resp={_RESP.get(seq.resp_code)}"
        return seq.rdata

    async def _lwr(self, addr: int, data: int, length: int = 4) -> None:
        seq = await self._lsu(
            SepAxiOp.WRITE, addr, wdata=data, length=length, size=2 if length == 4 else 3
        )
        assert seq.resp_ok, f"LSU write 0x{addr:08x} resp={_RESP.get(seq.resp_code)}"

    async def _si(self, p: Probe, wdata: int = 0, *, allow_timeout: bool = False):
        size = 2 if p.nbytes == 4 else 3
        length = p.nbytes * (p.axlen + 1)
        seq = SepAxiAccessSeq(
            "fmp_si",
            op=SepAxiOp.WRITE if p.write else SepAxiOp.READ,
            addr=p.addr,
            wdata=wdata,
            length=length,
            size=size,
            burst=AXI_BURST_INCR if p.axlen else None,
            prot=p.prot1 << 1,
            user=p.user,
            allow_unverified_write_resp=p.write,
            allow_timeout=allow_timeout and not p.write,
        )
        await self.start_ext_seq(seq)
        assert not seq.timed_out or allow_timeout, f"SI {p.dir} 0x{p.addr:08x} timed out"
        return seq

    # ------------------------------------------------------------------
    # Memory model of the staged words (4-byte granularity)
    # ------------------------------------------------------------------
    def _mget(self, addr: int, nbytes: int) -> int:
        if nbytes == 4:
            return self.mem[addr]
        v = 0
        for i in range(nbytes // 4):
            v |= self.mem[addr + 4 * i] << (32 * i)
        return v

    def _mset(self, addr: int, nbytes: int, value: int) -> None:
        for i in range(nbytes // 4):
            self.mem[addr + 4 * i] = (value >> (32 * i)) & M32

    def _fresh(self, nbytes: int, avoid: int) -> int:
        """A seeded value that differs, in every 32-bit lane, from ``avoid`` and the markers."""
        while True:
            v = self.rng.getrandbits(8 * nbytes)
            lanes = [(v >> (32 * i)) & M32 for i in range(nbytes // 4)]
            old = [(avoid >> (32 * i)) & M32 for i in range(nbytes // 4)]
            if all(a != b and a not in self.markers and a != 0 for a, b in zip(lanes, old)):
                return v

    async def _stage(self, addr: int, nbytes: int) -> None:
        """Stage a non-zero marker at ``addr`` and read it back."""
        while True:
            v = self.rng.getrandbits(8 * nbytes)
            lanes = [(v >> (32 * i)) & M32 for i in range(nbytes // 4)]
            if all(x != 0 and x not in self.markers for x in lanes):
                break
        for i, lane in enumerate(lanes):
            await self._lwr(addr + 4 * i, lane)
            self.markers.add(lane)
        for i, lane in enumerate(lanes):
            got = await self._lrd(addr + 4 * i)
            assert got == lane, f"staged 0x{addr + 4 * i:08x} read 0x{got:08x} != 0x{lane:08x}"
            self.mem[addr + 4 * i] = lane

    # ------------------------------------------------------------------
    # Probe execution
    # ------------------------------------------------------------------
    def _bank(self, inst: str) -> SepFilterBank:
        return self.inb if inst == "in" else self.outb

    def _verdict(self, p: Probe) -> FilterVerdict:
        return self._bank(p.inst).model.verdict(
            p.faddr, write=p.write, prot1=p.fns, user=p.fuser, axlen=p.axlen
        )

    def _target_mark(self) -> tuple[int, int, int]:
        return (self.taps["PR-XEXT"].mark(), self.taps["PR-CSR"].mark(), self.taps["PR-OUT"].mark())

    def _seen(self, mark, p: Probe) -> tuple[int, int]:
        ch = "aw" if p.write else "ar"
        xe = self.taps["PR-XEXT"].count(mark[0], ch)
        cs = self.taps["PR-CSR"].count(mark[1], ch)
        out = self.taps["PR-OUT"].count(mark[2], ch)
        return xe + cs, out

    async def _dbg_sampler(self) -> None:
        """Record each change of ext_debug_bus_o[191:160]; None when X or Z."""
        sig = cocotb.top.ext_debug_bus_o
        last: int | None = -1
        while self._dbg_on:
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            try:
                v: int | None = (int(sig.value) >> DBG_FILTER_LSB) & M32
            except ValueError:
                v = None
            if v != last:
                self._dbg_hist.append(v)
                last = v

    def _dbg_mark(self) -> int:
        return len(self._dbg_hist)

    def _dbg_since(self, m: int) -> str:
        """The lane value at mark ``m`` and every change after it."""
        vals = self._dbg_hist[max(0, m - 1) :]
        return ",".join("X" if x is None else f"0x{x:08x}" for x in vals) or "none"

    def _info_dbg(self, p: Probe, m: int, resp: int | None) -> None:
        self.logger.info(
            "INFO-DBG-FILTER-HIT inst=%s cls=%s dir=%s addr=0x%08x resp=%s lane_191_160=%s",
            p.inst,
            p.cls,
            p.dir,
            p.addr,
            _RESP.get(resp),
            self._dbg_since(m),
        )

    async def _run(self, p: Probe) -> Result:
        """Run one probe and grade it against the model. Returns the evidence."""
        dm = self._dbg_mark()
        r = await self._run_graded(p)
        self._info_dbg(p, dm, r.resp)
        return r

    async def _run_graded(self, p: Probe) -> Result:
        v = self._verdict(p)
        perm = int(
            v.winner is not None and self._bank(p.inst).model.entries[v.winner].permits(p.write)
        )
        mark = self._target_mark()
        data = None
        readback = None
        inflt_user: tuple = ()
        if p.inst == "in":
            nb = p.nbytes * (p.axlen + 1)
            mem_ok = p.cls in ("sram", "scratch")
            old = self._mget(p.addr, nb) if mem_ok else 0
            wdata = self._fresh(nb, old) if p.write else 0
            mf = self.taps["PR-INFLT"].mark()
            seq = await self._si(p, wdata)
            resp = seq.resp_code
            target_seen, out_seen = self._seen(mark, p)
            inflt_beats = self.taps["PR-INFLT"].since(mf, "aw" if p.write else "ar")
            inflt = len(inflt_beats)
            inflt_user = tuple(b.user for b in inflt_beats)
            if not p.write:
                data = seq.rdata
            if mem_ok:
                if p.write and v.allowed:
                    self._mset(p.addr, nb, wdata)
                    data = wdata
                if p.write:
                    readback = 0
                    for i in range(nb // 4):
                        readback |= (await self._lrd(p.addr + 4 * i)) << (32 * i)
            tag = f"inst=in cls={p.cls} dir={p.dir} addr=0x{p.addr:08x} prot1={p.prot1} user=0x{p.user:x} len={p.axlen}"
            assert resp == (RESP_OKAY if v.allowed else RESP_DECERR), (
                f"{self._chk} FAIL: probe {tag}: resp={_RESP.get(resp)} model={v.summary()}"
            )
            if v.allowed:
                assert target_seen >= 1, (
                    f"{self._chk} FAIL: probe {tag}: admitted but no PR-XEXT/PR-CSR handshake"
                )
                if mem_ok and not p.write:
                    want = self._mget(p.addr, nb)
                    mask = M32 if p.cls == "scratch" else (1 << (8 * nb)) - 1
                    assert (data & mask) == (want & mask), (
                        f"{self._chk} FAIL: probe {tag}: rdata 0x{data:x} != staged 0x{want:x} (mask 0x{mask:x})"
                    )
            else:
                assert target_seen == 0, (
                    f"{self._chk} FAIL: probe {tag}: refused but {target_seen} PR-XEXT/PR-CSR handshake(s)"
                )
                # The refusal comes from the filter: nothing leaves it.
                assert inflt == 0, (
                    f"{self._chk} FAIL: probe {tag}: refused but {inflt} PR-INFLT request(s) left "
                    "the inbound filter"
                )
            if readback is not None:
                want = self._mget(p.addr, nb)
                assert readback == want, (
                    f"{self._chk} FAIL: probe {tag}: LSU read-back 0x{readback:x} != model 0x{want:x} "
                    f"(allowed={v.allowed})"
                )
        else:
            deny = not v.allowed
            mon = self.env.axi_monitor
            if deny:
                mon.arm_expected_decerr(1)
            wdata = self.rng.getrandbits(32) if p.write else 0
            prot, axi_id, attrs = p.prot1 << 1, 0, None
            if p.lsu:
                prot, axi_id = AXPROT_LSU, self.rng.randrange(4)
                attrs = lsu_attrs(p.addr, write=p.write)
            seq = await self._lsu(
                SepAxiOp.WRITE if p.write else SepAxiOp.READ,
                p.addr,
                wdata=wdata,
                prot=prot,
                user=p.user,
                expect_error=deny,
                axi_id=axi_id,
                attrs=attrs,
            )
            resp = seq.resp_code
            if deny and resp != RESP_DECERR:
                mon.release_expected_decerr(1)
            target_seen, out_seen = self._seen(mark, p)
            data = None if p.write else seq.rdata
            tag = f"inst=out cls={p.cls} dir={p.dir} addr=0x{p.addr:08x} faddr=0x{p.faddr:x} prot1={p.prot1} ns={p.fns} user=0x{p.user:x}"
            if p.lsu:
                tag += f" axprot={prot} id={axi_id} attrs={attrs}"
            assert resp == (RESP_OKAY if v.allowed else RESP_DECERR), (
                f"{self._chk} FAIL: probe {tag}: resp={_RESP.get(resp)} model={v.summary()}"
            )
            if v.allowed:
                assert out_seen >= 1, (
                    f"{self._chk} FAIL: probe {tag}: admitted but no PR-OUT handshake"
                )
                addrs = self.taps["PR-OUT"].addrs(mark[2], "aw" if p.write else "ar")
                shown = [hex(a) if a is not None else "X" for a in addrs]
                # The outbound filter checks the remapped address, and PR-OUT
                # carries it (fabric.adoc, Address Remapping).
                assert addrs and all(a == p.faddr for a in addrs), (
                    f"{self._chk} FAIL: probe {tag}: PR-OUT addr={shown}, expected the remap "
                    f"target 0x{p.faddr:x}"
                )
                self.logger.info(
                    "CTRL-PR-OUT-ADDR: probe %s PR-OUT addr=%s target=0x%x", tag, shown, p.faddr
                )
            else:
                assert out_seen == 0, (
                    f"{self._chk} FAIL: probe {tag}: refused but {out_seen} PR-OUT handshake(s)"
                )
        return Result(resp, data, target_seen, out_seen, readback, v, perm, inflt_user)

    # ------------------------------------------------------------------
    # Entry programming
    # ------------------------------------------------------------------
    async def _load(self, inst: str, entries: dict[int, FilterEntry]) -> None:
        """Program the entries of one cell; every other entry used earlier goes to reset."""
        bank = self._bank(inst)
        used = self.used[inst]
        for idx in sorted(used - set(entries)):
            await bank.restore_reset(idx)
        for idx, e in sorted(entries.items()):
            await bank.program(idx, e)
        self.used[inst] = set(entries)

    async def _clear(self, inst: str) -> None:
        await self._load(inst, {})

    # ------------------------------------------------------------------
    # Bring-up
    # ------------------------------------------------------------------
    async def _bring_up(self) -> None:
        image = self.select_efuse_image(
            lc_raw=LC_PROD, fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS}
        )
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        golden = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, sec_dis=0)
        lo = await self._lrd(LCC_FEAT_CTRL)
        hi = await self._lrd(LCC_FEAT_CTRL + 4)
        feat = lo | (hi << 32)
        sep_dbg = feat & 1
        if feat != golden or sep_dbg != 0:
            self.logger.error(
                "CTRL-FILTER-ACTIVE FAIL: feat_ctrl=0x%016x golden=0x%016x", feat, golden
            )
            raise AssertionError(
                f"CTRL-FILTER-ACTIVE FAIL: feat_ctrl=0x{feat:016x} golden=0x{golden:016x}"
            )
        self.logger.info(
            "CTRL-FILTER-ACTIVE LOG: feat_ctrl=0x%016x golden=0x%016x sep_dbg=%d",
            feat,
            golden,
            sep_dbg,
        )

    async def _remap(self, csr_base: int, offset: int, valid: bool) -> None:
        attrs = csr_base + REMAP_ATTRS
        word = (offset & REMAP_OFFSET_MASK) | (REMAP_VALID if valid else 0)
        await self._lwr(attrs, word & M32)
        await self._lwr(attrs + 4, word >> 32)
        got = await self._lrd(attrs) | (await self._lrd(attrs + 4) << 32)
        rsvd = got & ~REMAP_FIELDS & M64
        line = (
            f"remap 0x{csr_base:08x} region 0 attrs=0x{got & REMAP_FIELDS:016x} "
            f"want=0x{word:016x} field_mask=0x{REMAP_FIELDS:016x} rsvd=0x{rsvd:x}"
        )
        assert (got & REMAP_FIELDS) == word, f"CTRL-REMAP-READBACK FAIL: {line}"
        self.logger.info("CTRL-REMAP-READBACK LOG: %s", line)

    # ------------------------------------------------------------------
    # Probe builders
    # ------------------------------------------------------------------
    def _p_in(
        self,
        cls: str,
        write: bool,
        prot1: int,
        *,
        user: int = 0,
        axlen: int = 0,
        addr: int | None = None,
    ) -> Probe:
        a = (
            addr
            if addr is not None
            else {
                "sram": self.s0,
                "scratch": self.c0,
                "mbox": MBOX_WORD,
                "crypto": CRYPTO_WORD,
                "fpage": FILTER_PAGE_WORD,
                "cpuctrl": CPU_CTRL_WORD,
                "ext": self.ext_word,
                "xlim": XBAR_LIMIT_WORD,
            }[cls]
        )
        if cls == "scratch":
            nbytes = SCRATCH_DATA_BYTES
        else:
            nbytes = 4 if cls in REG_CLASSES else 8
        return Probe("in", cls, a, a, write, prot1, user, user & 0xF, axlen, nbytes)

    def _p_out(
        self, cls: str, write: bool, prot1: int, *, user: int = 0, addr: int | None = None
    ) -> Probe:
        if cls == "smu":
            # AxUSER[3:0] at the filter is SEP's ID, read off PR-OUT in leg 2;
            # None before that, when every outbound entry has src_id 0 and the
            # model does not read it.
            a = addr if addr is not None else self.smu_word
            return Probe("out", cls, a, a, write, prot1, user, self.sep_id, 0, 4)
        base, off = (AP_REGION_BASE, AP_OFFSET) if cls == "ap" else (STEE_REGION_BASE, STEE_OFFSET)
        a = addr if addr is not None else base + self.ap_intra
        return Probe("out", cls, a, remap_target(off, a, base), write, prot1, user, 0, 0, 4)

    # ------------------------------------------------------------------
    # Windows for the entry stacks
    # ------------------------------------------------------------------
    def _region(self, p: Probe) -> tuple[int, int]:
        """The address span a cell may place entries in (filter-side addresses)."""
        if p.cls == "sram":
            return SRAM_BASE, SRAM_BASE + SRAM_SIZE - 1
        if p.cls == "scratch":
            return SCRATCH_PLACE_LO, SCRATCH_PLACE_HI
        if p.cls == "smu":
            return SMU_SAFE_LO, SMU_END
        base = p.faddr & ~((1 << REGION_BITS) - 1)
        return base, base + (1 << REGION_BITS) - 1

    def _cover(self, p: Probe, burst: bool) -> tuple[int, int]:
        """A seeded range whose widened span holds every byte of the probe."""
        lo_r, hi_r = self._region(p)
        g = G4K if burst else G8
        first = p.faddr & ~(g - 1)
        last = (p.faddr + p.nbytes * (p.axlen + 1) - 1) | (g - 1)
        lo = max(lo_r, first - g * self.rng.randrange(0, 4))
        hi = min(hi_r, last + g * self.rng.randrange(0, 4))
        return lo + self.rng.randrange(0, g), hi - self.rng.randrange(0, g)

    def _apart(self, p: Probe) -> tuple[int, int]:
        """A seeded 8-byte-granule range near the probe that does not hold it."""
        lo_r, hi_r = self._region(p)
        first = p.faddr & ~7
        last = (p.faddr + p.nbytes * (p.axlen + 1) - 1) | 7
        span = 8 * self.rng.randrange(1, 32)
        gap = 8 * self.rng.randrange(0, 8)
        below = (max(lo_r, first - gap - span), first - gap - 1)
        above = (last + 1 + gap, min(hi_r, last + gap + span))
        sides = [r for r in (below, above) if r[0] <= r[1] and r[0] >= lo_r and r[1] <= hi_r]
        assert sides, f"no room for an apart range around 0x{p.faddr:x}"
        return self.rng.choice(sides)

    def _entry(
        self, p: Probe, rng_span, *, enabled=True, rd=True, wr=True, ns=None, burst=False, src=0
    ) -> FilterEntry:
        return FilterEntry(
            start=rng_span[0],
            end=rng_span[1],
            enabled=enabled,
            read_allowed=rd,
            write_allowed=wr,
            allow_ns=bool(p.fns if ns is None else ns),
            allow_burst=burst,
            src_id=src,
            group_id=self.rng.randrange(16),
        )

    def _noise(self, p: Probe, idxs: list[int], below_ok: bool) -> dict[int, FilterEntry]:
        """Entries that never match the probe: apart ranges, or a covering range
        with a failing term (``below_ok`` allows covering noise)."""
        out = {}
        for i in idxs:
            kind = self.rng.randrange(3) if below_ok else 0
            if kind == 0:
                out[i] = self._entry(
                    p,
                    self._apart(p),
                    ns=self.rng.getrandbits(1),
                    rd=bool(self.rng.getrandbits(1)),
                    wr=bool(self.rng.getrandbits(1)),
                )
            elif kind == 1:
                out[i] = self._entry(p, self._cover(p, False), enabled=False)
            else:
                out[i] = self._entry(p, self._cover(p, False), ns=1 - p.fns)
        return out

    def _verdict_of(self, inst: str, entries: dict[int, FilterEntry], p: Probe) -> FilterVerdict:
        m = FilterModel(len(self._bank(inst).model.entries), inst)
        for i, e in entries.items():
            m.set(i, e)
        return m.verdict(p.faddr, write=p.write, prot1=p.fns, user=p.fuser, axlen=p.axlen)

    # ------------------------------------------------------------------
    # Logging helpers
    # ------------------------------------------------------------------
    def _cell_line(self, p: Probe, r: Result, control_seen: int) -> str:
        v = r.verdict
        winner = "none" if v.winner is None else str(v.winner)
        perm = r.perm
        data = r.data if r.data is not None else 0
        return (
            f"inst={p.inst} dir={p.dir} prot1={p.prot1} ns={p.fns} len={p.axlen} winner={winner} perm={perm} "
            f"expect={v.resp} got={_RESP.get(r.resp)} data=0x{data:x} "
            f"target_seen={r.target_seen if p.inst == 'in' else r.out_seen} control_seen={control_seen}"
        )

    def _count(self, inst: str, v: FilterVerdict) -> None:
        s = self.stats[inst]
        s["cells"] += 1
        if v.allowed:
            s["allow"] += 1
        else:
            s["block"] += 1
        if v.allowed and v.fallthrough:
            s["fallthrough"] += 1
        if v.reason == "perm_block":
            s["perm_block"] += 1
        if v.reason == "no_match":
            s["no_match"] += 1

    # ------------------------------------------------------------------
    # Leg 3: default deny
    # ------------------------------------------------------------------
    def _deny_probes_in(self) -> list[Probe]:
        ps = []
        for prot1 in (0, 1):
            for cls in ("sram", "scratch", "mbox", "crypto"):
                for w in (False, True):
                    ps.append(self._p_in(cls, w, prot1))
            ps.append(self._p_in("fpage", False, prot1))
            ps.append(self._p_in("cpuctrl", False, prot1))
        return ps

    def _deny_probes_out(self) -> list[Probe]:
        return [self._p_out(c, False, prot1) for prot1 in (0, 1) for c in ("smu", "ap")]

    async def _deny_round(self, label: str, graded_in: bool) -> dict:
        """Steps 4 to 7: every probe answers DECERR and reaches no target."""
        st = {
            "in_probes": 0,
            "in_p0": 0,
            "in_p1": 0,
            "in_decerr": 0,
            "in_seen": 0,
            "out_probes": 0,
            "out_p0": 0,
            "out_p1": 0,
            "out_decerr": 0,
            "out_seen": 0,
            "rb_same": 0,
            "ext_seen": 0,
        }
        self._gate(graded_in)
        self._chk = "CHK-RESET-DENY-ARMED" if graded_in else "CHK-RESET-DENY-IN"
        for p in self._deny_probes_in():
            r = await self._run(p)
            assert not r.verdict.allowed, f"{label}: model admits {p}"
            st["in_probes"] += 1
            st["in_p0" if p.prot1 == 0 else "in_p1"] += 1
            st["in_decerr"] += int(r.resp == RESP_DECERR)
            st["in_seen"] += r.target_seen
            if r.readback is not None:
                st["rb_same"] += 1
        # Step 5: the staged words keep their staged value.
        for a, nb in ((self.s0, 8), (self.s0 + 8, 8), (self.c0, 4)):
            for i in range(nb // 4):
                got = await self._lrd(a + 4 * i)
                assert got == self.mem[a + 4 * i] == self.staged[a + 4 * i], (
                    f"{self._chk} FAIL: {label}: staged word 0x{a + 4 * i:08x} read 0x{got:08x}, staged "
                    f"0x{self.staged[a + 4 * i]:08x}"
                )
                st["rb_same"] += 1
        # Step 6: outbound, graded.
        self._gate(True)
        self._chk = "CHK-RESET-DENY-ARMED" if graded_in else "CHK-RESET-DENY"
        for p in self._deny_probes_out():
            r = await self._run(p)
            assert not r.verdict.allowed, f"{label}: model admits {p}"
            st["out_probes"] += 1
            st["out_p0" if p.prot1 == 0 else "out_p1"] += 1
            st["out_decerr"] += int(r.resp == RESP_DECERR)
            st["out_seen"] += r.out_seen
        # Step 7: responses logged; PR-EXT silence of the extension-window read graded.
        self._gate(False)
        for prot1 in (0, 1):
            for cls in ("ext", "xlim"):
                p = self._p_in(cls, False, prot1)
                m = self.taps["PR-EXT"].mark()
                mf = self.taps["PR-INFLT"].mark()
                seq = await self._si(p, allow_timeout=True)
                ext = self.taps["PR-EXT"].count(m, "ar")
                inflt = self.taps["PR-INFLT"].count(mf, "ar")
                # No entry is enabled, so the inbound filter blocks the read: DECERR
                # (hw/ip/axi_filter/doc/index.adoc, Blocked Transactions), and no AR
                # leaves the filter on PR-INFLT. The crossbar limit answers DECERR to an
                # admitted read of the xlim word too, so the response alone does not
                # show the block.
                line = (
                    f"round={label} si_read cls={cls} addr=0x{p.addr:08x} prot1={prot1} "
                    f"resp={_RESP.get(seq.resp_code)} timed_out={seq.timed_out} pr_ext={ext} "
                    f"pr_inflt={inflt} expect=DECERR/pr_inflt=0"
                )
                assert not seq.timed_out and seq.resp_code == RESP_DECERR and inflt == 0, (
                    f"CHK-RESET-DENY-SI FAIL: {line}"
                )
                self.logger.info("CHK-RESET-DENY-SI PASS: %s", line)
                if cls == "ext":
                    st["ext_seen"] += ext
        return st

    async def _leg3(self) -> None:
        # Steps 4 to 7, reset state.
        # CHK-RESET-DENY-IN: every entry_enabled resets to 0 (filter_ctrl.rdl:31-35),
        # a disabled entry never matches (axi_filter/doc/index.adoc:54), unmatched
        # SEP inbound traffic is blocked (:31, :67-69) and a blocked transaction
        # answers DECERR (:149-153).
        st0 = await self._deny_round("RESET", graded_in=False)
        if not (st0["in_seen"] == 0 and st0["in_decerr"] == st0["in_probes"]):
            msg = f"CHK-RESET-DENY-IN FAIL: inst=in {st0}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CHK-RESET-DENY-IN PASS: inst=in probes=%d prot1_0=%d prot1_1=%d decerr=%d target_seen=%d "
            "readback_same=%d",
            st0["in_probes"],
            st0["in_p0"],
            st0["in_p1"],
            st0["in_decerr"],
            st0["in_seen"],
            st0["rb_same"],
        )
        # Step 8: arm all 48 entries.
        self._gate(False)
        armed_ns = {"in": [0, 0], "out": [0, 0]}
        for inst in ("in", "out"):
            bank = self._bank(inst)
            ns_set = set(self.rng.sample(list(range(bank.n)), bank.n // 2))
            for i in range(bank.n):
                ns = 1 if i in ns_set else 0
                await bank.program(
                    i,
                    FilterEntry(
                        start=0,
                        end=ARMED_END,
                        enabled=False,
                        read_allowed=True,
                        write_allowed=True,
                        allow_ns=bool(ns),
                        allow_burst=True,
                        src_id=0,
                        group_id=self.rng.randrange(16),
                    ),
                )
                armed_ns[inst][ns] += 1
            self.used[inst] = set(range(bank.n))
        # Step 9: repeat steps 4 to 7 with the armed entries.
        st1 = await self._deny_round("ARMED", graded_in=True)
        # Step 10: wide-range control.
        self._chk = "CHK-RESET-DENY-ARMED"
        self._gate(False)
        wide_seen = 0
        wide_ok = 0
        ext_ctrl_seen = 0
        for prot1 in (0, 1):
            for inst in ("in", "out"):
                bank = self._bank(inst)
                if inst == "in":
                    ns = prot1
                else:
                    (ns,) = {self._p_out(c, False, prot1).fns for c in ("smu", "ap")}
                k = self.rng.choice(
                    [i for i in range(bank.n) if int(bank.model.entries[i].allow_ns) == ns]
                )
                await bank.set_enabled(k, True)
                if inst == "in":
                    for cls in ("sram", "scratch"):
                        r = await self._run(self._p_in(cls, False, prot1))
                        assert r.resp == RESP_OKAY and r.target_seen >= 1, (
                            f"CTRL-RESET-DENY-ARMED FAIL: wide control in {cls} p{prot1}"
                        )
                        wide_ok += 1
                        wide_seen += r.target_seen
                    # The register classes that the armed run also counts: each
                    # read passes the filter (PR-INFLT) and its unit answers OKAY,
                    # so their armed DECERR does not come from decode.
                    for cls in REG_CLASSES:
                        p = self._p_in(cls, False, prot1)
                        m = self.taps["PR-INFLT"].mark()
                        seq = await self._si(p)
                        inflt = self.taps["PR-INFLT"].count(m, "ar")
                        assert seq.resp_code == RESP_OKAY and inflt >= 1, (
                            f"CTRL-RESET-DENY-ARMED FAIL: wide control in {cls} p{prot1} "
                            f"addr=0x{p.addr:08x} resp={_RESP.get(seq.resp_code)} pr_inflt_ar={inflt}; "
                            "expected OKAY after the filter admits the read"
                        )
                        wide_ok += 1
                        wide_seen += inflt
                    # The write classes of the armed run: each write passes the
                    # filter and its unit answers OKAY.
                    for cls in ("mbox", "crypto"):
                        p = self._p_in(cls, True, prot1)
                        m = self.taps["PR-INFLT"].mark()
                        seq = await self._si(p, self.rng.getrandbits(32))
                        inflt = self.taps["PR-INFLT"].count(m, "aw")
                        assert seq.resp_code == RESP_OKAY and inflt >= 1, (
                            f"CTRL-RESET-DENY-ARMED FAIL: wide control in {cls} write p{prot1} "
                            f"addr=0x{p.addr:08x} resp={_RESP.get(seq.resp_code)} pr_inflt_aw={inflt}; "
                            "expected OKAY after the filter admits the write"
                        )
                        wide_ok += 1
                        wide_seen += inflt
                    p = self._p_in("ext", False, prot1)
                    m = self.taps["PR-EXT"].mark()
                    seq = await self._si(p, allow_timeout=True)
                    addrs = self.taps["PR-EXT"].addrs(m, "ar")
                    self.logger.info(
                        "INFO-WIDE-CTRL: ext read addr=0x%08x prot1=%d resp=%s pr_ext=%s",
                        p.addr,
                        prot1,
                        _RESP.get(seq.resp_code),
                        [hex(a) for a in addrs if a is not None],
                    )
                    hits = sum(1 for a in addrs if a == (p.addr & M32))
                    assert hits == 1, (
                        f"CTRL-RESET-DENY FAIL: PR-EXT control shows {hits} request(s) at 0x{p.addr:08x}"
                    )
                    ext_ctrl_seen += hits
                else:
                    for cls in ("smu", "ap"):
                        r = await self._run(self._p_out(cls, False, prot1))
                        assert r.resp == RESP_OKAY and r.out_seen >= 1, (
                            f"CTRL-RESET-DENY-ARMED FAIL: wide control out {cls} p{prot1}"
                        )
                        wide_ok += 1
                await bank.set_enabled(k, False)
        # CHK-RESET-DENY (outbound reset state, PR-EXT silence).
        assert st0["out_decerr"] == st0["out_probes"] and st0["out_seen"] == 0, (
            f"CHK-RESET-DENY FAIL: {st0}"
        )
        assert st0["ext_seen"] == 0 and ext_ctrl_seen >= 1, (
            f"CHK-RESET-DENY FAIL: ext_seen={st0['ext_seen']} ext_ctrl_seen={ext_ctrl_seen}"
        )
        self.logger.info(
            "CHK-RESET-DENY PASS: inst=out probes=%d prot1_0=%d prot1_1=%d decerr=%d target_seen=%d "
            "readback_same=%d ext_seen=%d ext_ctrl_seen=%d",
            st0["out_probes"],
            st0["out_p0"],
            st0["out_p1"],
            st0["out_decerr"],
            st0["out_seen"],
            st0["rb_same"],
            st0["ext_seen"],
            ext_ctrl_seen,
        )
        # CHK-RESET-DENY-ARMED.
        probes = st1["in_probes"] + st1["out_probes"]
        decerr = st1["in_decerr"] + st1["out_decerr"]
        assert decerr == probes and st1["in_seen"] == 0 and st1["out_seen"] == 0, (
            f"CHK-RESET-DENY-ARMED FAIL: {st1}"
        )
        assert st1["ext_seen"] == 0, f"CHK-RESET-DENY-ARMED FAIL: PR-EXT saw {st1['ext_seen']}"
        assert min(armed_ns["in"] + armed_ns["out"]) > 0
        self.logger.info(
            "CHK-RESET-DENY-ARMED PASS: entries=%d enabled=%d range_end=0x%x armed_ns0=%d armed_ns1=%d "
            "probes=%d prot1_0=%d prot1_1=%d decerr=%d target_seen=%d wide_ctrl_okay=%d "
            "wide_ctrl_seen=%d wide_ctrl_in=sram,scratch,mbox,crypto,fpage,cpuctrl",
            sum(self._bank(i).n for i in ("in", "out")),
            sum(
                int(e.enabled)
                for i in ("in", "out")
                for e in self._bank(i).model.entries[: self._bank(i).n]
            ),
            ARMED_END,
            armed_ns["in"][0] + armed_ns["out"][0],
            armed_ns["in"][1] + armed_ns["out"][1],
            probes,
            st1["in_p0"] + st1["out_p0"],
            st1["in_p1"] + st1["out_p1"],
            decerr,
            st1["in_seen"] + st1["out_seen"],
            wide_ok,
            wide_seen,
        )
        # Steps 11 and 12: the seeded control entry per instance.
        self._chk = "CHK-RESET-DENY-CONTROL"
        for inst in ("in", "out"):
            bank = self._bank(inst)
            prot1 = self.rng.getrandbits(1)
            if inst == "in":
                cls = self.rng.choice(["sram", "scratch"])
                p = self._p_in(cls, False, prot1)
            else:
                cls = self.rng.choice(["smu", "ap"])
                p = self._p_out(cls, False, prot1)
            k = self.rng.randrange(bank.n)
            await bank.program(k, self._entry(p, self._cover(p, False)))
            r = await self._run(p)
            seen = r.target_seen if inst == "in" else r.out_seen
            assert r.resp == RESP_OKAY and seen >= 1, (
                f"CHK-RESET-DENY-CONTROL FAIL: entry {k} {inst} {cls} resp={_RESP.get(r.resp)} seen={seen}"
            )
            self.logger.info(
                "CHK-RESET-DENY-CONTROL PASS: enabled_entry=%d inst=%s probe=%s prot1=%d resp=OKAY seen=%d",
                k,
                inst,
                cls,
                prot1,
                seen,
            )
            await bank.set_enabled(k, False)
        # Step 13: every entry back to reset.
        for inst in ("in", "out"):
            self.used[inst] = set(range(self._bank(inst).n))
            await self._clear(inst)

    # ------------------------------------------------------------------
    # Leg 1: match and priority
    # ------------------------------------------------------------------
    def _class_draw(self, n: int, classes: list[str]) -> list[str]:
        out = list(classes) + [self.rng.choice(classes) for _ in range(n - len(classes))]
        self.rng.shuffle(out)
        return out

    def _attr_cell(self, inst: str, state: str, attr: str, cls: str, write: bool):
        """Entries of the allow and deny configurations of one (state, attribute) sub-cell."""
        n_entries = self._bank(inst).n
        for _ in range(200):
            prot1 = self.rng.getrandbits(1)
            axlen = 1 if attr == "burst" else 0
            p = (
                self._p_in(cls, write, prot1, axlen=axlen)
                if inst == "in"
                else self._p_out(cls, write, prot1)
            )
            n = self.rng.randrange(3, 7)
            idxs = self.rng.sample(list(range(n_entries)), n)
            c = self.rng.choice(idxs)
            noise = self._noise(p, [i for i in idxs if i != c], below_ok=True)
            burst = attr == "burst"
            # An 8-byte cover holds the probe at either granule, so the burst
            # cell differs from its allow cell in allow_burst only.
            ce = self._entry(p, self._cover(p, False), burst=burst)
            allow = {**noise, c: ce}
            if state == "dis":
                deny_c = replace(ce, enabled=False)
            elif attr == "range":
                deny_c = replace(ce, **dict(zip(("start", "end"), self._apart(p))))
            elif attr == "prot1":
                deny_c = replace(ce, allow_ns=not ce.allow_ns)
            elif attr == "burst":
                deny_c = replace(ce, allow_burst=False)
            elif attr == "rd":
                deny_c = replace(ce, read_allowed=False)
            else:
                deny_c = replace(ce, write_allowed=False)
            deny = {**noise, c: deny_c}
            if (
                any(
                    e.covers(FILTER_PAGE_WORD) or e.covers(CPU_CTRL_WORD)
                    for e in list(allow.values()) + [deny_c]
                )
                and inst == "in"
            ):
                continue
            va = self._verdict_of(inst, allow, p)
            vd = self._verdict_of(inst, deny, p)
            if not (va.allowed and va.winner == c):
                continue
            if vd.winner not in (None, c):
                continue
            perm_attr = (attr == "rd" and not write) or (attr == "wr" and write)
            if (attr in ("rd", "wr") and state == "en") and not perm_attr:
                if not vd.allowed:
                    continue
            elif vd.allowed:
                continue
            return p, allow, deny, c
        raise AssertionError(f"no stack draw for {inst} {state} {attr} {cls}")

    async def _leg1(self) -> None:
        attrs = {
            "in": ["range", "prot1", "burst", "rd", "wr"],
            "out": ["range", "prot1", "rd", "wr"],
        }
        classes = {"in": ["sram", "scratch"], "out": ["smu", "ap"]}
        for inst in ("in", "out"):
            cells = [(s, a) for a in attrs[inst] for s in ("en", "dis")]
            plain = [c for c in cells if c[1] != "burst"]
            cls_of = dict(zip(plain, self._class_draw(len(plain), classes[inst])))
            for c in cells:
                if c[1] == "burst":
                    cls_of[c] = "sram"
            for state, attr in cells:
                cls = cls_of[(state, attr)]
                graded = inst == "out" or (state == "en" and attr == "prot1")
                self._chk = "CHK-FILTER-CELL" if graded else "CTRL-FILTER-CELL"
                for write in (False, True):
                    p, allow, deny, c = self._attr_cell(inst, state, attr, cls, write)
                    self._gate(graded)
                    await self._load(inst, deny)
                    rd = await self._run(p)
                    await self._load(inst, allow)
                    ra = await self._run(p)
                    self._gate(False)
                    self._count(inst, rd.verdict)
                    self._count(inst, ra.verdict)
                    ctl = ra.target_seen if inst == "in" else ra.out_seen
                    for r in (rd, ra):
                        line = f"cell={state}/{attr} cls={cls} " + self._cell_line(p, r, ctl)
                        if graded:
                            self.logger.info("CHK-FILTER-CELL PASS: %s", line)
                        else:
                            self.logger.info("CTRL-FILTER-CELL LOG: %s", line)
            await self._corners(inst)

    async def _pair(self, inst: str, p: Probe, first: dict, second: dict, label: str) -> None:
        """Run the probe under two entry sets (cell, then its paired control) and log both."""
        self._gate(True)
        await self._load(inst, first)
        r1 = await self._run(p)
        await self._load(inst, second)
        r2 = await self._run(p)
        self._gate(False)
        assert r1.verdict.allowed != r2.verdict.allowed, f"{label}: pair does not differ in verdict"
        self._count(inst, r1.verdict)
        self._count(inst, r2.verdict)
        ctl = r2.target_seen if inst == "in" else r2.out_seen
        self.logger.info("CHK-FILTER-CELL PASS: corner=%s %s", label, self._cell_line(p, r1, ctl))
        ctl = r1.target_seen if inst == "in" else r1.out_seen
        self.logger.info(
            "CHK-FILTER-CELL PASS: corner=%s/pair %s", label, self._cell_line(p, r2, ctl)
        )

    def _lh(self, inst: str, n_noise: int) -> tuple[int, int, list[int]]:
        n = self._bank(inst).n
        idxs = self.rng.sample(list(range(n)), 2 + n_noise)
        lo, hi = sorted(idxs[:2])
        return lo, hi, idxs[2:]

    async def _corners(self, inst: str) -> None:
        self._chk = "CHK-FILTER-CELL"
        cls = "sram" if inst == "in" else self.rng.choice(["smu", "ap"])
        for write in (False, True):
            mk = (
                (lambda w, pr, axlen=0: self._p_in(cls, w, pr, axlen=axlen))
                if inst == "in"
                else (lambda w, pr, axlen=0: self._p_out(cls, w, pr))
            )
            # a: the lowest entry fails on prot[1], a higher entry admits.
            p = mk(write, self.rng.getrandbits(1))
            lo, hi, nz = self._lh(inst, self.rng.randrange(1, 5))
            noise = self._noise(p, nz, below_ok=False)
            low = self._entry(p, self._cover(p, False), ns=1 - p.fns)
            high = self._entry(p, self._cover(p, False))
            await self._pair(
                inst,
                p,
                {**noise, lo: low, hi: high},
                {**noise, lo: low, hi: replace(high, enabled=False)},
                "a_fallthrough_ns",
            )
            # b: the lowest match has the permission bit clear; the higher entry never counts.
            p = mk(write, self.rng.getrandbits(1))
            lo, hi, nz = self._lh(inst, self.rng.randrange(1, 5))
            noise = self._noise(p, nz, below_ok=False)
            low = self._entry(p, self._cover(p, False), rd=write, wr=not write)
            high = self._entry(p, self._cover(p, False))
            await self._pair(
                inst,
                p,
                {**noise, lo: low, hi: high},
                {**noise, lo: replace(low, read_allowed=True, write_allowed=True), hi: high},
                "b_perm_block",
            )
            # c: the lowest entry refuses a burst, a higher entry with allow_burst 1 admits it.
            # The lowest entry blocks the probe direction, so the burst answers OKAY only
            # through the higher entry and the single-beat pair answers DECERR only
            # through the lowest one.
            if inst == "in":
                p = mk(write, self.rng.getrandbits(1), axlen=1)
                lo, hi, nz = self._lh(inst, self.rng.randrange(1, 5))
                noise = self._noise(p, nz, below_ok=False)
                low = self._entry(p, (p.faddr, p.faddr + 15), burst=False, rd=write, wr=not write)
                high = self._entry(p, self._cover(p, True), burst=True)
                self._gate(True)
                await self._load(inst, {**noise, lo: low, hi: high})
                r1 = await self._run(p)
                p1 = replace(p, axlen=0)
                r2 = await self._run(p1)
                self._gate(False)
                assert r1.verdict.allowed and r1.verdict.winner == hi and r1.verdict.fallthrough
                assert not r2.verdict.allowed and r2.verdict.winner == lo
                self._count(inst, r1.verdict)
                self._count(inst, r2.verdict)
                self.logger.info(
                    "CHK-FILTER-CELL PASS: corner=c_fallthrough_burst %s",
                    self._cell_line(p, r1, r2.target_seen),
                )
                self.logger.info(
                    "CHK-FILTER-CELL PASS: corner=c_fallthrough_burst/pair %s",
                    self._cell_line(p1, r2, r1.target_seen),
                )
            # d: the lowest covering entry is disabled, a higher entry admits.
            p = mk(write, self.rng.getrandbits(1))
            lo, hi, nz = self._lh(inst, self.rng.randrange(1, 5))
            noise = self._noise(p, nz, below_ok=False)
            low = self._entry(p, self._cover(p, False), enabled=False)
            high = self._entry(p, self._cover(p, False))
            await self._pair(
                inst,
                p,
                {**noise, lo: low, hi: high},
                {**noise, lo: low, hi: replace(high, enabled=False)},
                "d_disabled_lowest",
            )
            # g: no enabled entry covers the probe.
            p = mk(write, self.rng.getrandbits(1))
            lo, hi, nz = self._lh(inst, self.rng.randrange(1, 5))
            noise = self._noise(p, [lo, hi] + nz, below_ok=False)
            await self._pair(
                inst, p, noise, {**noise, hi: self._entry(p, self._cover(p, False))}, "g_no_match"
            )
        # e: one address, the read and the write carry different prot[1] and pick different entries.
        # Inbound only: an outbound path sets NS from the address, so a read and a write
        # of one address reach the outbound filter with the same NS.
        if inst == "out":
            return
        pr = self.rng.getrandbits(1)
        pw = 1 - pr
        rd_p = self._p_in(cls, False, pr) if inst == "in" else self._p_out(cls, False, pr)
        wr_p = replace(rd_p, write=True, prot1=pw)
        lo, hi, nz = self._lh(inst, self.rng.randrange(1, 5))
        noise = self._noise(rd_p, nz, below_ok=False)
        # The entry that refuses its probe blocks both directions, so a read and a
        # write that select the same entry cannot both answer as expected.
        read_wins = bool(self.rng.getrandbits(1))
        low = self._entry(rd_p, self._cover(rd_p, False), ns=pr, rd=read_wins, wr=read_wins)
        high = self._entry(
            rd_p, self._cover(rd_p, False), ns=pw, rd=not read_wins, wr=not read_wins
        )
        self._gate(True)
        await self._load(inst, {**noise, lo: low, hi: high})
        r1 = await self._run(rd_p)
        r2 = await self._run(wr_p)
        self._gate(False)
        assert r1.verdict.winner == lo and r2.verdict.winner == hi
        assert r1.verdict.allowed != r2.verdict.allowed
        self._count(inst, r1.verdict)
        self._count(inst, r2.verdict)
        self.stats[inst]["ar_aw_diverge"] += 1
        seen = [r.target_seen if inst == "in" else r.out_seen for r in (r1, r2)]
        self.logger.info(
            "CHK-FILTER-CELL PASS: corner=e_ar_aw_diverge %s", self._cell_line(rd_p, r1, seen[1])
        )
        self.logger.info(
            "CHK-FILTER-CELL PASS: corner=e_ar_aw_diverge %s", self._cell_line(wr_p, r2, seen[0])
        )

    # ------------------------------------------------------------------
    # Leg 2: source ID
    # ------------------------------------------------------------------
    def _ctrl_user(self, p: Probe, r: Result, kind: str) -> None:
        """CTRL-FILT-USER: the issued AxUSER, upper bits included, reaches the inbound filter.

        The filter passes an admitted request unchanged, so AxUSER on PR-INFLT is
        the AxUSER the filter decoded.
        """
        line = (
            f"kind={kind} dir={p.dir} issued=0x{p.user:03x} "
            f"pr_inflt_user={['X' if u is None else hex(u) for u in r.inflt_user]}"
        )
        if not r.inflt_user or any(u != p.user for u in r.inflt_user):
            self.logger.error("CTRL-MISSING FILT-USER: %s", line)
            raise AssertionError(f"CTRL-MISSING FILT-USER: {line}")
        self.logger.info("CTRL-FILT-USER: %s", line)

    async def _src_pair(self, inst, p_cell, p_ctl, entries, ctl_entries, cls_name, src_cfg) -> None:
        self._gate(True)
        await self._load(inst, entries)
        r1 = await self._run(p_cell)
        if cls_name == "upper_bits":
            self._ctrl_user(p_cell, r1, cls_name)
        if ctl_entries is not entries:
            await self._load(inst, ctl_entries)
        r2 = await self._run(p_ctl)
        self._gate(False)
        assert r1.verdict.allowed != r2.verdict.allowed or cls_name in (
            "wildcard",
            "fallthrough",
            "upper_bits",
        )
        self._count(inst, r1.verdict)
        self._count(inst, r2.verdict)
        key = {"exact": "src_exact", "mismatch": "src_mismatch", "wildcard": "src_wildcard"}.get(
            cls_name
        )
        if key:
            self.stats[inst][key] += 1
        self.logger.info(
            "CHK-FILTER-SRC PASS: inst=%s dir=%s class=%s src_cfg=%d user=0x%x expect=%s got=%s control_resp=%s",
            inst,
            p_cell.dir,
            cls_name,
            src_cfg,
            p_cell.user,
            r1.verdict.resp,
            _RESP.get(r1.resp),
            _RESP.get(r2.resp),
        )

    async def _leg2(self) -> None:
        self._chk = "CHK-FILTER-SRC"
        n_in = self.inb.n
        values = [1, 2, 4, 8, 15]
        values.append(self.rng.choice([v for v in range(1, 16) if v not in values]))
        self.rng.shuffle(values)
        first_mismatch_zero = True
        for s in values:
            for write in (False, True):
                prot1 = self.rng.getrandbits(1)
                idx = self.rng.randrange(n_in)
                p_ok = self._p_in("sram", write, prot1, user=s)
                ent = {idx: self._entry(p_ok, self._cover(p_ok, False), src=s)}
                if first_mismatch_zero:
                    mu = 0
                    first_mismatch_zero = False
                else:
                    mu = self.rng.choice([u for u in range(16) if u != s])
                p_bad = replace(p_ok, user=mu, fuser=mu)
                await self._src_pair("in", p_ok, p_bad, ent, ent, "exact", s)
                await self._src_pair("in", p_bad, p_ok, ent, ent, "mismatch", s)
                # Upper AxUSER bit set, AxUSER[3:0] = s: the probe matches.
                up = (1 << self.rng.randrange(4, 12)) | s
                p_up = replace(p_ok, user=up, fuser=up & 0xF)
                await self._src_pair("in", p_up, p_bad, ent, ent, "upper_bits", s)
        # Wildcard: src_id 0 against AxUSER[3:0] 0, 15 and two drawn values.
        users = [0, 15] + self.rng.sample(list(range(1, 15)), 2)
        self.rng.shuffle(users)
        for u in users:
            for write in (False, True):
                p = self._p_in("sram", write, self.rng.getrandbits(1), user=u)
                ent = {self.rng.randrange(n_in): self._entry(p, self._cover(p, False), src=0)}
                await self._src_pair("in", p, p, ent, ent, "wildcard", 0)
        # Fall-through on a source-ID mismatch: the lowest entry mismatches, a higher admits.
        for write in (False, True):
            u = self.rng.randrange(16)
            p = self._p_in("sram", write, self.rng.getrandbits(1), user=u)
            lo, hi, _ = self._lh("in", 0)
            x = self.rng.choice([v for v in range(1, 16) if v != u])
            hsrc = self.rng.choice([0, u]) if u else 0
            low = self._entry(p, self._cover(p, False), src=x)
            high = self._entry(p, self._cover(p, False), src=hsrc)
            ent = {lo: low, hi: high}
            ctl = {lo: low, hi: replace(high, enabled=False)}
            v = self._verdict_of("in", ent, p)
            assert v.allowed and v.fallthrough and v.lowest_cover_fails == [TERM_SRC]
            await self._src_pair("in", p, p, ent, ctl, "fallthrough", x)
            self.stats["in"]["src_mismatch"] += 1
        # Outbound: OTHERS against the AP and STEE remaps.
        n_out = self.outb.n
        for cls in ("ap", "stee"):
            for write in (False, True):
                prot1 = self.rng.getrandbits(1)
                s = self.rng.randrange(1, 16)
                p = self._p_out(cls, write, prot1, user=s)
                idx = self.rng.randrange(n_out)
                bad = {idx: self._entry(p, self._cover(p, False), src=s)}
                idx2 = self.rng.randrange(n_out)
                good = {idx2: self._entry(p, self._cover(p, False), src=0)}
                await self._src_pair("out", p, p, bad, good, "mismatch", s)
                await self._src_pair("out", p, p, good, bad, "wildcard", 0)
        # Outbound exact and mismatch on the SMU aperture: the SMU path replaces the LSU
        # AxUSER with SEP's source ID. Wildcard probes with two distinct LSU
        # AxUSER values, each sampled at its s_axi handshake, read it off PR-OUT;
        # the grade is 0xF and one value for both, with AxUSER[11:4] 0
        # (SepSrcIdGrade). The exact and mismatch
        # cells take the read ID as stimulus and an issued AxUSER whose [3:0]
        # differs from it, so a filter that matches the issued AxUSER fails them.
        users = draw_src_users(self.rng)
        grade = SepSrcIdGrade("FILT")
        for write in (False, True):
            for u in users:
                p = self._p_out("smu", write, self.rng.getrandbits(1), user=u)
                await self._load(
                    "out", {self.rng.randrange(n_out): self._entry(p, self._cover(p, False), src=0)}
                )
                ch = "aw" if write else "ar"
                mark = self.taps["PR-OUT"].mark()
                umon = SepAxUserMon().start()
                r = await self._run(p)
                umon.stop()
                beats = self.taps["PR-OUT"].since(mark, ch)
                assert r.resp == RESP_OKAY and len(beats) == 1, (
                    f"CHK-FILTER-SRC FAIL: smu wildcard probe dir={p.dir} user=0x{u:03x} "
                    f"resp={_RESP.get(r.resp)} beats={[b.fmt() for b in beats]}"
                )
                issued = umon.seen.get(p.addr, [])
                assert issued == [u], (
                    f"CHK-FILTER-SRC FAIL: smu dir={p.dir} addr=0x{p.addr:08x} "
                    f"user_drawn=0x{u:03x} s_axi_user_seen={issued}: the probe did not "
                    "issue the drawn AxUSER once on s_axi"
                )
                why = grade.note(beats[0].user, umon.first(p.addr))
                assert why is None, (
                    f"CHK-FILTER-SRC FAIL: smu dir={p.dir} user_issued=0x{u:03x} "
                    f"user_seen={beats[0].fmt()}: {why}"
                )
        why = grade.finish(min_nonzero_issued=2)
        assert why is None, f"CHK-FILTER-SRC FAIL: smu src_id {why}"
        self.logger.info("%s", grade.chk_line(min_nonzero_issued=2))
        self.logger.info("CHK-FILTER-SRC PASS: inst=out class=smu_src_id %s", grade.summary())
        sep = grade.value()
        self.sep_id = sep
        for write in (False, True):
            u = self.rng.choice([x for x in users if x & 0xF != sep])
            v = self.rng.choice([x for x in range(1, 16) if x != sep])
            p = self._p_out("smu", write, self.rng.getrandbits(1), user=u)
            idx = self.rng.randrange(n_out)
            ok = {idx: self._entry(p, self._cover(p, False), src=sep)}
            bad = {idx: replace(ok[idx], src_id=v)}
            await self._src_pair("out", p, p, ok, bad, "exact", sep)
            await self._src_pair("out", p, p, bad, ok, "mismatch", v)
        await self._clear("in")
        await self._clear("out")

    # ------------------------------------------------------------------
    # Leg 4: granule
    # ------------------------------------------------------------------
    async def _granule_cell(self, inst: str, gran: int, shape: str) -> None:
        self._chk = "CHK-GRANULE"
        burst = gran == G4K
        if inst == "in":
            n_g = SRAM_SIZE // gran
            g = self.rng.randrange(1, n_g - 3)
            base = SRAM_BASE + g * gran
        else:
            lo_g = (SMU_SAFE_LO // gran) + 1
            hi_g = (SMU_END // gran) - 3
            g = self.rng.randrange(lo_g, hi_g)
            base = g * gran
        if shape == "one":
            a = self.rng.randrange(1, gran // 4 - 1) * 4
            b = self.rng.randrange(a // 4 + 1, gran // 4) * 4
            start, end = base + a, base + b
        elif shape == "equal":
            a = self.rng.randrange(1, gran // 4) * 4
            start = end = base + a
        else:
            start = base + self.rng.randrange(0, gran // 4) * 4
            end = base + gran + self.rng.randrange(0, gran // 4) * 4
        prot1 = self.rng.getrandbits(1)
        mk = (
            (lambda a, w: self._p_in("sram", w, prot1, addr=a))
            if inst == "in"
            else (lambda a, w: self._p_out("smu", w, prot1, addr=a))
        )
        e = FilterEntry(
            start=start,
            end=end,
            enabled=True,
            read_allowed=True,
            write_allowed=True,
            allow_ns=bool(mk(start, False).fns),
            allow_burst=burst,
            src_id=0,
            group_id=self.rng.randrange(16),
        )
        wb, wt = e.widened
        points = [wb - 4, wb, wb + 4, wt - 3, wt + 1]
        self._gate(False)
        if inst == "in":
            for a in points:
                await self._stage(a, 4)
        await self._load(inst, {self.rng.randrange(self._bank(inst).n): e})
        idx = next(iter(self.used[inst]))
        _cfg, rb_s, rb_e = await self._bank(inst).read_entry(idx)
        allow = block = ctl = 0
        self._gate(True)
        for a in points:
            for w in (False, True):
                p = replace(mk(a, w), nbytes=4)
                r = await self._run(p)
                if r.verdict.allowed:
                    allow += 1
                    ctl += r.target_seen if inst == "in" else r.out_seen
                else:
                    block += 1
                self._count(inst, r.verdict)
        self._gate(False)
        if inst == "in":
            for a in points:
                got = await self._lrd(a)
                assert got == self.mem[a], (
                    f"CHK-GRANULE FAIL: word 0x{a:08x} read 0x{got:08x} != 0x{self.mem[a]:08x}"
                )
        assert allow == 6 and block == 4, f"CHK-GRANULE FAIL: allow={allow} block={block}"
        # filter_ctrl.rdl, START_ADDR: the rounded values are written back only when
        # START and END land in one granule; otherwise the programmed values read back.
        exp_s, exp_e = (wb, wt) if start // gran == end // gran else (start, end)
        assert (rb_s, rb_e) == (exp_s, exp_e), (
            f"CHK-GRANULE FAIL: inst={inst} gran={gran} shape={shape} rb_start=0x{rb_s:x} "
            f"rb_end=0x{rb_e:x} expect=0x{exp_s:x},0x{exp_e:x}"
        )
        self.logger.info(
            "CHK-GRANULE PASS: inst=%s gran=%d shape=%s start=0x%x end=0x%x rb_start=0x%x rb_end=0x%x "
            "expect_rb=0x%x,0x%x admitted=[0x%x,0x%x] probes=%d allow=%d block=%d refused_seen=0 "
            "control_seen=%d",
            inst,
            gran,
            shape,
            start,
            end,
            rb_s,
            rb_e,
            exp_s,
            exp_e,
            wb,
            wt,
            allow + block,
            allow,
            block,
            ctl,
        )

    async def _leg4(self) -> None:
        cells = [
            ("out", G4K, "one"),
            ("out", G4K, "equal"),
            ("out", G4K, "straddle"),
            ("in", G4K, "equal"),
            ("in", G4K, "straddle"),
            ("in", G8, "straddle"),
            ("out", G8, "straddle"),
        ]
        for inst, gran, shape in cells:
            await self._granule_cell(inst, gran, shape)
        await self._clear("in")
        await self._clear("out")

    # ------------------------------------------------------------------
    # Leg 5: one-page burst windows on every entry
    # ------------------------------------------------------------------
    async def _page_legs(self) -> None:
        """Leg 5 on both banks. It runs after the graded window closes, so the
        FCOV sampler takes no sample from it.

        Every draw of the leg, the staging and probe draws included, comes from
        a salted stream of the run seed; ``self.rng`` is back in place after it.
        """
        main_rng, self.rng = self.rng, SepSeededRng(self.random_seed() ^ PAGE_SALT)
        try:
            await self._page_leg("in")
            await self._page_leg("out")
        finally:
            self.rng = main_rng

    async def _page_leg(self, inst: str) -> None:
        """Every entry holds an ``allow_burst`` window inside its own 4 KiB page.

        The pages are a run of ``n + 2`` contiguous pages; the first and the last
        hold no window. START_ADDR sits at least 8 bytes above the page base and
        END_ADDR at least 16 bytes below the page top, so a probe at the base or
        the top is admitted only by the 4 KiB widening (``filter_ctrl.rdl:94-102``,
        ``hw/ip/axi_filter/doc/index.adoc`` "Address Range Granule"), and a probe
        on the first or the last page matches no entry.
        """
        bank = self._bank(inst)
        n = bank.n
        if inst == "in":
            lo_r, hi_r, step = SRAM_BASE, SRAM_BASE + SRAM_SIZE - 1, 8
            src = self.rng.randrange(1, 16)
        else:
            lo_r, hi_r, step = SMU_SAFE_LO, SMU_END, 4
            assert self.sep_id, "leg 5 runs after leg 2 reads SEP's source ID"
            src = self.sep_id
        first = -(-lo_r // G4K)
        last = (hi_r + 1) // G4K - (n + 2)
        assert first <= last, f"{inst}: no run of {n + 2} pages in [0x{lo_r:x},0x{hi_r:x}]"
        p0 = G4K * self.rng.randrange(first, min(last, first + 0x1000) + 1)
        order = list(range(n))
        self.rng.shuffle(order)
        page = {k: p0 + G4K * (1 + j) for j, k in enumerate(order)}
        outside = (("below", p0), ("above", p0 + G4K * (n + 1)))
        if inst == "in":
            ns_set = set(self.rng.sample(list(range(n)), n // 2))
            ns_of = {k: int(k in ns_set) for k in range(n)}
        else:
            ns_of = {k: outbound_ns("smu", page[k]) for k in range(n)}
        entries: dict[int, FilterEntry] = {}
        for k in range(n):
            s_off = 4 * self.rng.randrange(2, 0x200)
            e_off = 4 * self.rng.randrange(s_off // 4, (G4K - 16) // 4 + 1)
            entries[k] = FilterEntry(
                start=page[k] + s_off,
                end=page[k] + e_off,
                enabled=True,
                read_allowed=True,
                write_allowed=True,
                allow_ns=bool(ns_of[k]),
                allow_burst=True,
                src_id=src,
                group_id=self.rng.randrange(16),
            )

        # Probes: the page base and top of every entry, then a read and a write on
        # the page below and the page above every window.
        probes: list[tuple[str, int | None, Probe]] = []
        for k in range(n):
            for edge in ("base", "top"):
                w = bool(self.rng.getrandbits(1))
                if inst == "in":
                    axlen = self.rng.randrange(2) if edge == "base" else 0
                    a = page[k] if edge == "base" else page[k] + G4K - 8
                    p = self._p_in("sram", w, ns_of[k], user=src, axlen=axlen, addr=a)
                else:
                    a = page[k] if edge == "base" else page[k] + G4K - 4
                    p = self._p_out("smu", w, LSU_PROT1, user=SEP_SOURCE_ID, addr=a)
                    p = replace(p, lsu=True)
                probes.append((edge, k, p))
        for edge, pg in outside:
            for w in (False, True):
                a = pg + step * self.rng.randrange(G4K // step)
                p = (
                    self._p_in("sram", w, self.rng.getrandbits(1), user=src, addr=a)
                    if inst == "in"
                    else replace(
                        self._p_out("smu", w, LSU_PROT1, user=SEP_SOURCE_ID, addr=a), lsu=True
                    )
                )
                probes.append((edge, None, p))
        # Stimulus self-check on the programmed entries, not on the bank model:
        # an edge probe is admitted by its own entry and lies outside the 8-byte
        # granule range, an outside probe is covered by no entry.
        for edge, k, p in probes:
            v = self._verdict_of(inst, entries, p)
            if k is None:
                ok = v.reason == "no_match" and v.lowest_cover is None
            else:
                ok = (
                    v.allowed
                    and v.winner == k
                    and not replace(entries[k], allow_burst=False).covers(p.faddr)
                )
            assert ok, f"CTRL-FILT-PAGE FAIL: {inst} {edge} entry={k} 0x{p.faddr:x} {v.summary()}"

        if inst == "in":
            for _edge, _k, p in probes:
                await self._stage(p.addr, p.nbytes * (p.axlen + 1))
        for k, e in entries.items():
            await bank.program(k, e, check=False)
            _cfg, rb_s, rb_e = await bank.check_entry(k, "page")
            bank.model.set(k, replace(e))
            # filter_ctrl.rdl:94-102: allow_burst 1 selects the 4 KiB granule, and
            # with START_ADDR and END_ADDR in one granule the hardware writes the
            # rounded values back: the page base and the page top.
            want_s, want_e = e.widened
            line = (
                f"inst={inst} entry={k} start=0x{e.start:x} end=0x{e.end:x} "
                f"rb_start=0x{rb_s:x} rb_end=0x{rb_e:x} expect=0x{want_s:x},0x{want_e:x} "
                f"src_id={e.src_id} allow_ns={int(e.allow_ns)}"
            )
            assert (rb_s, rb_e) == (want_s, want_e), f"CHK-FILT-PAGE-RB FAIL: {line}"
            self.logger.info("CHK-FILT-PAGE-RB PASS: %s", line)
        self.used[inst] = set(range(n))

        self._chk = "CHK-FILT-PAGE"
        okay = decerr = 0
        for edge, k, p in probes:
            r = await self._run(p)
            self._count(inst, r.verdict)
            if k is None:
                assert r.target_seen == 0 and r.out_seen == 0, (
                    f"CHK-FILT-PAGE FAIL: inst={inst} edge={edge} dir={p.dir} addr=0x{p.faddr:x} "
                    f"outside probe reached PR-XEXT/PR-CSR={r.target_seen} PR-OUT={r.out_seen}"
                )
                decerr += int(r.resp == RESP_DECERR)
                win = "none"
            else:
                okay += int(r.resp == RESP_OKAY)
                win = f"0x{entries[k].start:x}-0x{entries[k].end:x}"
            seen = r.target_seen if inst == "in" else r.out_seen
            self.logger.info(
                "CHK-FILT-PAGE PASS: inst=%s edge=%s entry=%s window=%s dir=%s addr=0x%x len=%d "
                "src_cfg=%d fuser=%d expect=%s got=%s seen=%d target_seen=%d out_seen=%d",
                inst,
                edge,
                "none" if k is None else k,
                win,
                p.dir,
                p.faddr,
                p.axlen,
                src,
                p.fuser,
                r.verdict.resp,
                _RESP.get(r.resp),
                seen,
                r.target_seen,
                r.out_seen,
            )
        assert okay == 2 * n and decerr == 2 * len(outside), (
            f"CHK-FILT-PAGE FAIL: inst={inst} edge_okay={okay}/{2 * n} "
            f"outside_decerr={decerr}/{2 * len(outside)}"
        )
        self.logger.info(
            "CHK-FILT-PAGE PASS: inst=%s entries=%d edge_okay=%d outside_decerr=%d src_cfg=%d "
            "pages=0x%x-0x%x",
            inst,
            n,
            okay,
            decerr,
            src,
            p0,
            p0 + G4K * (n + 2) - 1,
        )
        await self._clear(inst)

    # ------------------------------------------------------------------
    # Legs after the graded window: group_id against AxUSER[11:4], first probe
    # after the entry write
    # ------------------------------------------------------------------
    async def _info_si_read(self, p: Probe) -> tuple[int, int, int]:
        """One SI read of ``p``: (resp, PR-INFLT AR count, PR-XEXT/PR-CSR AR count)."""
        mark = self._target_mark()
        mf = self.taps["PR-INFLT"].mark()
        dm = self._dbg_mark()
        seq = await self._si(p)
        self._info_dbg(p, dm, seq.resp_code)
        return seq.resp_code, self.taps["PR-INFLT"].count(mf, "ar"), self._seen(mark, p)[0]

    async def _group_leg(self) -> None:
        """CHK-FILT-GROUP: the transaction group bits never change the verdict."""
        idx = self.rng.randrange(self.inb.n)
        s = self.rng.randrange(1, 16)
        p = self._p_in("sram", False, self.rng.getrandbits(1), user=s)
        e = self._entry(p, self._cover(p, False), src=s)
        await self._load("in", {idx: e})
        # group_id is 4 bits (hw/ip/axi_filter/regs/filter_ctrl.rdl:63-65) and a
        # transaction group of 0 matches any group_id, so each nibble of the
        # "differ" AxUSER[11:4] is non-zero and differs from group_id: either
        # 4-bit placement of the compared group then differs.
        nib = [g for g in range(1, 16) if g != e.group_id]
        other = (self.rng.choice(nib) << 4) | self.rng.choice(nib)
        self._chk = "CHK-FILT-GROUP"
        for kind, g in (("equal", e.group_id), ("differ", other)):
            q = replace(p, user=(g << 4) | s, fuser=s)
            nibs = ((q.user >> 4) & 0xF, (q.user >> 8) & 0xF)
            if kind == "differ" and any(x in (0, e.group_id) for x in nibs):
                raise AssertionError(
                    f"CHK-FILT-GROUP FAIL: differ axuser=0x{q.user:03x} has a nibble equal "
                    f"to 0 or to group_id={e.group_id}: no differing group is issued"
                )
            r = await self._run(q)
            self._ctrl_user(q, r, kind)
            self.logger.info(
                "CHK-FILT-GROUP PASS: entry=%d group_id=%d src_id=%d axuser=0x%03x "
                "axuser_7_4=%d axuser_11_8=%d kind=%s expect=OKAY got=%s target_ar=%d",
                idx,
                e.group_id,
                s,
                q.user,
                (q.user >> 4) & 0xF,
                (q.user >> 8) & 0xF,
                kind,
                _RESP.get(r.resp),
                r.target_seen,
            )
        await self._clear("in")

    async def _info_write_to_use(self) -> None:
        """Program one entry without the read-back and probe right after its last B."""
        await self._clear("in")
        idx = self.rng.randrange(self.inb.n)
        p = self._p_in("sram", False, self.rng.getrandbits(1))
        await self.inb.program(idx, self._entry(p, self._cover(p, False)), check=False)
        self.used["in"] = {idx}
        resp, inflt, seen = await self._info_si_read(p)
        self.logger.info(
            "INFO-FILT-WRITE-TO-USE inst=in entry=%d addr=0x%08x resp=%s pr_inflt_ar=%d target_ar=%d",
            idx,
            p.addr,
            _RESP.get(resp),
            inflt,
            seen,
        )
        await self.inb.check_entry(idx, "write_to_use")
        await self._clear("in")

        await self._clear("out")
        idx = self.rng.randrange(self.outb.n)
        p = self._p_out("smu", False, self.rng.getrandbits(1))
        await self.outb.program(idx, self._entry(p, self._cover(p, False)), check=False)
        self.used["out"] = {idx}
        mark = self.taps["PR-OUT"].mark()
        dm = self._dbg_mark()
        mon = self.env.axi_monitor
        mon.arm_expected_decerr(1)
        seq = SepAxiAccessSeq(
            "fmp_lsu_w2u",
            op=SepAxiOp.READ,
            addr=p.addr,
            length=4,
            size=2,
            prot=p.prot1 << 1,
            allow_ungraded_read_resp=True,
        )
        await self.start_seq(seq)
        if seq.resp_code != RESP_DECERR:
            mon.release_expected_decerr(1)
        self._info_dbg(p, dm, seq.resp_code)
        self.logger.info(
            "INFO-FILT-WRITE-TO-USE inst=out entry=%d addr=0x%08x resp=%s pr_out_ar=%d",
            idx,
            p.addr,
            _RESP.get(seq.resp_code),
            self.taps["PR-OUT"].count(mark, "ar"),
        )
        await self.outb.check_entry(idx, "write_to_use")
        await self._clear("out")

    # ------------------------------------------------------------------
    async def run_scenario(self) -> None:
        self.rng = SepSeededRng(self.random_seed())
        self.mem: dict[int, int] = {}
        self.markers: set[int] = set()
        self.used = {"in": set(), "out": set()}
        keys = (
            "cells",
            "allow",
            "block",
            "fallthrough",
            "perm_block",
            "no_match",
            "ar_aw_diverge",
            "src_exact",
            "src_mismatch",
            "src_wildcard",
        )
        self.stats = {i: {k: 0 for k in keys} for i in ("in", "out")}
        self._chk = "CTRL-FILTER-ACTIVE"
        self.sep_id: int | None = None
        close_graded_window(self.logger)

        await self._bring_up()
        self.inb = SepFilterBank(self, "in")
        self.outb = SepFilterBank(self, "out")
        self.taps = start_taps("PR-XEXT", "PR-CSR", "PR-OUT", "PR-EXT", "PR-SRAM", "PR-INFLT")
        self._dbg_hist: list[int | None] = []
        self._dbg_on = True
        cocotb.start_soon(self._dbg_sampler())

        # Step 2: stage the SRAM pair and the cold scratch word.
        self.s0 = SRAM_BASE + 0x1000 + 16 * self.rng.randrange(0, (SRAM_SIZE - 0x2000) // 16)
        self.c0 = SCRATCH_BASE + SCRATCH_STRIDE * self.rng.randrange(
            0, SCRATCH_BYTES // SCRATCH_STRIDE
        )
        shim_end = SHIM_BASE + SHIM_SIZE - 1
        self.ext_word = 8 * self.rng.randrange((shim_end + 0x1000) // 8, (EXT_END - 7) // 8)
        assert EXT_BASE <= self.ext_word <= EXT_END - 7
        self.smu_word = 4 * self.rng.randrange(SMU_SAFE_LO // 4 + 0x400, (SMU_END - 0x1000) // 4)
        self.ap_intra = 8 * self.rng.randrange(0, (1 << REGION_BITS) // 8)
        await self._stage(self.s0, 16)
        await self._stage(self.c0, 4)
        self.staged = dict(self.mem)
        self.logger.info(
            "INFO-FMP-CFG LOG: seed=%d s0=0x%08x c0=0x%08x ext=0x%08x smu=0x%08x ap_intra=0x%x",
            self.random_seed(),
            self.s0,
            self.c0,
            self.ext_word,
            self.smu_word,
            self.ap_intra,
        )

        # Step 3: AP and STEE output remap region 0.
        await self._remap(AP_BASE, AP_OFFSET, True)
        await self._remap(STEE_BASE, STEE_OFFSET, True)

        await self._leg3()
        await self._leg1()
        await self._leg2()
        await self._leg4()
        close_graded_window(self.logger)
        await self._page_legs()
        await self._group_leg()
        await self._info_write_to_use()

        for inst in ("in", "out"):
            s = self.stats[inst]
            line = " ".join(f"{k}={v}" for k, v in s.items())
            # Corner cell e runs inbound only.
            zero = [k for k in s if s[k] == 0 and (inst, k) != ("out", "ar_aw_diverge")]
            assert not zero, (
                f"CTRL-FILTER-RAND FAIL: seed={self.random_seed()} inst={inst} zero={zero} {line}"
            )
            self.logger.info(
                "CTRL-FILTER-RAND LOG: seed=%d inst=%s %s", self.random_seed(), inst, line
            )

        close_graded_window(self.logger)
        await self._remap(AP_BASE, 0, False)
        await self._remap(STEE_BASE, 0, False)
        self._dbg_on = False
        await stop_taps(self.taps)
