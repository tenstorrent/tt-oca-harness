# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The route demux sends the SMC aperture that the SMC supplies to the SMC port, first and unfiltered.

Contract (``hw/sys/sep/doc/fabric.adoc``, "Fabric Topology", output fabric, and
"Transaction Routing"; ``hw/sys/sep/doc/port_table.adoc``):

* The route demux matches the aperture on ``smc_global_base_addr_i`` /
  ``smc_region_size_i`` first in its order and sends that traffic to
  ``sep_ext_to_smc_axi_req_o`` without the outbound filter.
* Only the supplied aperture goes to the SMC port. The static SMC row of the
  memory map (``0x4000_0000`` to ``0x7FFF_FFFF``) names the SMC address space and
  does not select the port.
* A request to the SMC waits until ``SMC_FUSE_SENSE_STATUS.smc_fuse_sense_done``
  reads 1 (``sep_cpu_ctrl.adoc``).
* A request that no enabled outbound entry admits is answered DECERR
  (``hw/ip/axi_filter/doc/index.adoc``, "Blocked Transactions").
* The SMC path keeps the initiator's AxPROT and source ID
  (``sep-outbound-attributes-table``, SMC aperture row).

The seed draws configuration A (base ``0x4000_0000``) or configuration B (base
``0x9000_0000``, inside the reset SMU window), both with size ``0x0100_0000``.
The leaf drives the aperture through the BH-SMC hook before reset release, and
the checks below run on that configuration.

The aperture-change leg changes the aperture after reset. The SMU datasheet allows an
aperture change once outstanding transactions have completed, but the SMU
address map programs apertures before any cross-subsystem traffic, and no
document states which transaction sees the new decode. With no LSU access in
flight, the leaf drives the other configuration on the BH-SMC hook and reads
one word inside the new aperture only and one word inside the old aperture
only. CTRL-SMC-APERTURE-CHANGE: the DUT aperture inputs hold the new base and
size on every clock of both reads. INFO-SMC-APERTURE-CHANGE logs, per word, the
response, the read data and the PR-SMC and PR-OUT AR counts; it grades
nothing.

Checks:

* CHK-SMC-ROUTE (configuration A): the edge words reach PR-SMC (one AW and one AR
  each) and never PR-OUT, the SMC responder returns the written marker, the
  accesses still pass with every outbound entry disabled, and an SMU-window read
  then answers DECERR with PR-OUT silent. Control: the SMU-window read with the
  pair enabled answers OKAY on PR-OUT and not on PR-SMC.
* CHK-SMC-STATIC-ROW (configuration A): the word one above the aperture top lies
  outside the SMC aperture, outside the SMU window, below ``0x1_0000_0000`` and
  outside the AP and STEE regions, so the route demux returns it to the
  peripheral crossbar, which answers DECERR at or above ``0x4000_0000``
  (``hw/sys/sep/doc/fabric.adoc``, output fabric). The leg runs while the
  enabled outbound pair admits the word, so a route to the SMN shows a PR-OUT
  handshake. Read and write answer DECERR with no PR-SMC and no PR-OUT
  handshake. Control: the aperture words drive PR-SMC and the SMU-window control
  read drives PR-OUT in the same leaf.
* CHK-SMC-FIRST-MATCH (configuration B): the aperture words inside the SMU window
  reach PR-SMC and not PR-OUT; the SMU-window word outside the aperture reaches
  PR-OUT and not PR-SMC.
* CHK-SMC-ATTR (both configurations): the AW and AR beat of each aperture word
  on PR-SMC carries the AxPROT and the whole AxUSER (all 12 bits) the LSU
  issued: the SMC path keeps the initiator's source ID and the specification
  names no AxUSER bit that the path changes. X or Z fails. Control: the issued
  values change between accesses, so each direction carries both AxPROT[1]
  values and two distinct non-zero AxUSER[3:0] values, with AxUSER[11:4]
  drawn non-zero; a path that forces any constant AxPROT[1] or AxUSER fails
  one beat.

Responder replies, after the aperture checks (``tb/sep_smc_route_mem.sv``
response pins, a seeded stream of their own): LSU writes to one aperture word
answer SLVERR, DECERR and OKAY from the responder in turn, and LSU reads
DECERR, SLVERR and OKAY, each with a seeded response user or its complement.

* CHK-SMC-RESP-CODE: each such access answers the initiator with the code the
  responder gave (AMBA IHI 0022 A3.4.4: SLVERR is the slave's error returned to
  the originating master, DECERR the no-slave error; SEP data interfaces are
  AXI4, doc/starting/src/guidelines.adoc:24, and no SEP document changes either
  code on the SMC path). CTRL-SMC-RESP-REACH: each access shows one PR-SMC
  address beat. INFO-SMC-RESP-USER logs the BUSER or RUSER the initiator sees
  against the responder's: no document states the response user of the SMC
  path.

The queue leg runs after the responder replies, at the configuration base. The
responder takes one write and one read at a time (``tb/sep_smc_route_mem.sv``),
so eight 8-byte writes issued back to back, then eight reads of the same words,
wait in front of it. Each access carries its own AxID, a DV stimulus choice that
opens more accesses than the CPU LSU does. A seeded stream of its own draws the
words, the data (a different value per word, in both halves), the AxID of each
access and the order of the reads.

* CHK-SMC-QUEUE-ID: each access gets one response with its AxID at the LSU port
  (IHI 0022, transaction identifiers).
* CHK-SMC-QUEUE-RESP: that response carries the code the responder gave the access
  (IHI 0022 A3.4.4), and every access completes within the AXI timeout. The writes
  get OKAY, SLVERR and DECERR in turn over their issue order, from a drawn first
  code, so an exchange of the responses of two writes fails unless they were issued
  three or six places apart, where both have the same code. The reads get OKAY;
  CHK-SMC-QUEUE-DATA shows an exchange of two reads.
* CHK-SMC-QUEUE-PORT: each access takes one PR-SMC address beat with its address,
  AxLEN 0 and AxSIZE 3, no PR-OUT beat, and no other beat appears. A write beat
  carries the issued data on all lanes; W data follow the AW order (IHI 0022,
  write data ordering). The eight AxIDs stay different at the port, because an
  interconnect only appends bits to the AxID of an initiator (IHI 0022,
  interconnect use of transaction identifiers); the ID layout is not graded.
* CHK-SMC-QUEUE-DATA: each read returns the data written to its word.
* CTRL-SMC-QUEUE-REACH: on AW, W and AR the port shows VALID without READY, and
  at least two beats that had time to cross an idle path wait there at once.

``+sep_neg_smc_queue=<id|resp|swap|port|data|reach>`` is the negative control: it
changes the stimulus of this leg, never an expected value, and the named check
must fail. ``swap`` exchanges the AxIDs of the first two writes, which looks like
an exchange of their responses, and CHK-SMC-QUEUE-RESP must fail.

The base-draw leg runs last, in both configurations. ``GLOBAL_BASE`` is a 56-bit
field that must be aligned to the fixed 16 MiB ``REGION_SIZE``
(``hw/sys/smc/regs/blocks/smc_base_config/smc_base_config.rdl``), and firmware
programs it before any cross-subsystem traffic
(``doc/integrator/src/smu-address-map.adoc``, "Programming order and
constraints"). So each base is driven while ``rst_ni`` is low and takes effect
from the reset release. A seeded stream of its own draws base bits 55:24 with
bits 55:32 neither all 0 nor all 1; the second base complements bits 55:24 of
the first, and the third is the configuration base again. Both drawn bases sit
at or above 4 GiB, clear of every local address. Three local-master alias
regions (``hw/ip/axi_alias_remap/regs/alias_remap.rdl``, REGION_ATTRS.offset:
the offset is added to address bits 55:12) map three pages of the SMU window
onto the first aperture page, the last aperture page and the page just above
the aperture. The aperture accesses carry the attributes of an LSU side-effect
access: AxPROT ``0b001`` (``hw/sys/sep/doc/cpu.adoc``, ``sep-cpu-axprot-table``),
AxCACHE 0 and AxREGION address bits 31:28 (``cpu.adoc``, memory attributes),
SEP's source ID, AxQOS 0 and AxLOCK 0.

* CHK-SMC-BASE: per base, a word write then read at a drawn offset of the first
  page and at the last word of the aperture each take one PR-SMC beat at the
  alias-remapped address (the SMC aperture goes to the SMC unchanged,
  ``fabric.adoc``, output fabric), with AxLEN 0, the issued AxSIZE and no PR-OUT
  beat, answer OKAY and read back the written word. A read and a write of the
  word just above the aperture take no PR-SMC beat and no PR-OUT beat and answer
  DECERR: at or above 4 GiB or inside the SMU window (configuration B) that
  address goes to the outbound filter, which has no enabled entry after the
  reset (``fabric.adoc``, output fabric); in configuration A it returns to the
  peripheral crossbar, as in CHK-SMC-STATIC-ROW. CTRL-SMC-BASE-INPUTS: the DUT
  aperture inputs hold the base and the 16 MiB size on every clock of the
  accesses of that base. CTRL-SMC-BASE-ALIAS: each of the three alias regions
  reads back the START, END and ATTRS it was written, so the page above the
  aperture is mapped when its DECERR is graded.
* CHK-SMC-SUBWORD: per base, a byte write and read at word offset 1 or 3 (drawn),
  then a halfword write and read at word offset 2, in the same aperture word,
  each take one PR-SMC beat at the alias-remapped byte address, with the issued
  AxSIZE, and the write beat carries the byte lanes of a narrow transfer at that
  address (IHI 0022, "Narrow transfers") with the written data on them. Each read
  returns the written byte or halfword.

The field leg runs after the attribute checks, at the configuration base. Its
accesses carry the attributes of an LSU access that is not a side-effect access:
AxSIZE 3, AxPROT ``0b001`` (``hw/sys/sep/doc/cpu.adoc``, ``sep-cpu-axprot-table``),
AxCACHE ``0b1111`` and AxREGION address bits 31:28 (``cpu.adoc``, memory
attributes), AxQOS 0, AxLOCK 0, and an AxID below 4 (a DV stimulus choice; the
ID check grades the echo, not the range). A seeded stream of its own draws the
first AxID (1 or 2), an AxUSER with bits 8:7 set (the second access complements bits 11:4
and the AxID bits 1:0), a ``cacheable`` value from 1 to 14 and the words. One
8-byte word inside the aperture is written and read directly; one alias region
(``alias_remap.rdl``, REGION_ATTRS) maps an SMU-window page at AxREGION ``0xB``
onto an aperture page with the drawn ``cacheable``, and one word of it is written
and read through the alias.

* CHK-SMC-FIELDS: each access takes one PR-SMC address beat at the predicted
  address and no PR-OUT beat and answers OKAY, the read returns the written
  word, the AxPROT and the whole AxUSER are the issued values (CHK-SMC-ATTR), and
  AxCACHE is the issued ``0b1111`` on the direct word and the region's
  ``cacheable`` on the alias word: SEP forwards AxCACHE unchanged, and an alias
  hit replaces it with ``REGION_ATTRS.cacheable`` (``cpu.adoc``, memory
  attributes). AxREGION at the SMC port is logged, not graded: no tap records
  it.
* CHK-SMC-ID: the B or R response of each access carries the issued AxID (AMBA
  IHI 0022, transaction identifiers: a response carries the ID of its request).
  ``+sep_neg_smc_id`` (scratch runs only) issues each access with bits 0 and 1 of
  its AxID exchanged, and this check must fail on every seed.

Read data with an X or Z bit fails the read in the AXI master (VCS; Verilator is
2-state).

Run mode: no_cpu, ``lsu_stub_all_live``, ``+skip_fuse_sense``. RANDCFG: the
configuration, the issued AxPROT bits 0 and 2 and the issued AxUSER values are
drawn; the base-draw leg draws the base bits, the word offset, the byte offset
and the data; the field leg draws its AxID, AxUSER, ``cacheable`` and words; the queue leg
draws its words, data, AxIDs, issue orders and first write code. One run covers the checks of its
configuration only. Both configurations are covered by seed draws over merged regressions; no
testlist entry forces a configuration.
"""

from __future__ import annotations

from types import SimpleNamespace

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_bh_smc import drive_bh_smc
from env.sep_fabric_common import (
    RESP_DECERR,
    RESP_NAME,
    RESP_OKAY,
    RESP_SLVERR,
    SEP_SOURCE_ID,
    SRC_ID_MASK,
    lsu_attrs,
    resp_user,
    user_text,
)
from env.sep_fabric_tap import start_taps, stop_taps
from env.sep_fcov_gate import (
    close_graded_window,
    fcov_present,
    open_graded_window,
    set_open_value_leg_pass,
)
from env.sep_filter_model import FilterEntry
from env.sep_lcc_golden import LCC_FEAT_CTRL
from env.sep_rebase_model import XBAR_LIMIT
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL, SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, take_handshake
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_fabric_csr_bank_seq import (
    ALIAS_ATTRS,
    ALIAS_BASE,
    ALIAS_END,
    ALIAS_START,
    ALIAS_STRIDE,
)
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank
from seq_lib.sep_fabric_local_alias_seq import (
    ADDEND_MASK,
    END_MASK,
    IDX_START,
    N_REGIONS,
    OFFSET_MASK,
    PAGE,
    START_MASK,
    VALID_HI,
    SepLocalAlias,
    remapped_addr,
)
from seq_lib.sep_outbound_contention_seq import PinWatch, run_all

TEST = "sep_fabric_smc_route_test"


SMC_SIZE = 0x0100_0000
CFG = {"A": 0x4000_0000, "B": 0x9000_0000}
# The SMU window at its RDL reset aperture, and an SMU-window word outside both
# SMC apertures.
SMU_BASE = SEP_CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR")
SMU_SIZE = SEP_CPU_CTRL.reset("SMU_REGION_SIZE")
SMU_LAST = SMU_BASE + SMU_SIZE - 1
SMU_PROBE = SMU_BASE + 0x100
# Fixed, pairwise different markers: [first word, last word] per leg.
MARK_ROUTE = (0x5A3C_0001, 0xA5C3_0002)
MARK_UNFILT = (0x3C5A_0003, 0xC3A5_0004)
MARK_FIRST = (0x6B2D_0005, 0xB6D2_0006)
MARK_ABOVE = 0x1E1E_0007

SMC_FUSE_STATUS = SEP_CPU_CTRL.addr("SMC_FUSE_SENSE_STATUS")
SMC_FUSE_DONE = SEP_CPU_CTRL.field_mask("SMC_FUSE_SENSE_STATUS", "smc_fuse_sense_done")
_FUSE_POLL_MAX = 400
# The responder-reply leg draws on its own seeded stream, so the other draws
# keep their values. Its word is inside the aperture, clear of the edge words.
_RESP_SALT = 0x534D_4352
RESP_OFFSET = 0x8000
# Responder codes in turn, per direction; each code bit goes 0 -> 1 -> 0.
# EXOKAY is not legal: no SEP master issues an exclusive access.
RESP_WR_CODES = (RESP_SLVERR, RESP_DECERR, RESP_OKAY)
RESP_RD_CODES = (RESP_DECERR, RESP_SLVERR, RESP_OKAY)
USER12_MASK = 0xFFF
_FUSE_POLL_GAP = 50


# Base-draw leg. GLOBAL_BASE is aligned to the 16 MiB REGION_SIZE, so the drawn
# field is bits 55:24 (smc_base_config.rdl, GLOBAL_BASE and REGION_SIZE).
_BASE_SALT = 0x534D_4342
_BASE_FIELD = ((1 << 56) - 1) & ~(SMC_SIZE - 1)
_HI_BITS = 24  # base bits 55:32
# Three SMU-window pages that the alias regions map onto the aperture.
_SRC_PAGE = SMU_BASE + 0x0040_0000
_ALIAS_REGIONS = (N_REGIONS - 3, N_REGIONS - 2, N_REGIONS - 1)
# LSU side-effect access: AxPROT 0b001 (hw/sys/sep/doc/cpu.adoc,
# sep-cpu-axprot-table), AxCACHE 0 and AxREGION addr[31:28] (cpu.adoc, memory
# attributes).
_LSU_PROT = 0b001
_BEYOND_MARK = 0x2D4B_0008

# Field leg: an 8-byte aperture word reached directly, then one reached through
# an alias region whose source page has AxREGION 0xB (an SMU-window page, clear
# of the base-draw pages and of both configuration apertures).
_FIELD_SALT = 0x534D_4346
_FIELD_DIRECT = 0xC000
_FIELD_TARGET = 0xD000
_FIELD_SRC = SMU_BASE + 0x3040_0000
_FIELD_REGION = N_REGIONS - 4
_CACHEABLE_MASK = SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0.field_mask(
    "REGION_REGION_ATTRS", "cacheable"
)
_CACHEABLE_LSB = SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0.field_lsb(
    "REGION_REGION_ATTRS", "cacheable"
)
# LSU AxID values below 4: a DV stimulus choice. The ID check grades the echo of
# the issued AxID (AMBA IHI 0022, transaction identifiers), not a value range.
_LSU_ID_MASK = 0b11

# Queue leg: one access per LSU AxID (3 bits) on an aperture page clear of the
# other legs.
_QUEUE_SALT = 0x534D_4351
_QUEUE_PAGE = 0xE000
_QUEUE_N = 8
NEG_QUEUE = "sep_neg_smc_queue"
# Mode -> the line that must fail.
NEG_QUEUE_MODES = {
    "id": "CHK-SMC-QUEUE-ID",
    "resp": "CHK-SMC-QUEUE-RESP",
    "swap": "CHK-SMC-QUEUE-RESP",
    "port": "CHK-SMC-QUEUE-PORT",
    "data": "CHK-SMC-QUEUE-DATA",
    "reach": "CTRL-SMC-QUEUE-REACH",
}
NEG_ID = "sep_neg_smc_id"


class _Csr(SepAxiRegDriver):
    _DRIVER_TAG = "SMCROUTE"


class _QueueWatch:
    """Clocks of the AW, W and AR beats at the LSU port and at the SMC port."""

    def __init__(self) -> None:
        self.accepted: dict[str, list[int]] = {ch: [] for ch in ("aw", "w", "ar")}
        self.offered: dict[str, list[int]] = {ch: [] for ch in self.accepted}
        self.taken: dict[str, list[int]] = {ch: [] for ch in self.accepted}

    async def run(self) -> None:
        top = cocotb.top
        sigs = {
            ch: [
                getattr(top, n)
                for n in (
                    f"s_axi_{ch}valid",
                    f"s_axi_{ch}ready",
                    f"pr_smc_{ch}valid_o",
                    f"pr_smc_{ch}ready_o",
                )
            ]
            for ch in self.accepted
        }
        clk = 0
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            clk += 1
            for ch, sig in sigs.items():
                s_valid, s_ready, p_valid, p_ready = (int(x.value) for x in sig)
                if s_valid and s_ready:
                    self.accepted[ch].append(clk)
                if p_valid:
                    self.offered[ch].append(clk)
                    if p_ready:
                        self.taken[ch].append(clk)

    def stall_clocks(self, ch: str) -> int:
        """Clocks of VALID without READY at the SMC port."""
        return len(self.offered[ch]) - len(self.taken[ch])

    def waiting(self, ch: str) -> int:
        """Most beats held at the SMC port at once.

        A beat counts from the clock it reaches the port over an idle path, the
        latency of the first beat, to the clock the port takes it.
        """
        if not self.accepted[ch] or not self.offered[ch]:
            return 0
        latency = self.offered[ch][0] - self.accepted[ch][0]
        spans = [(a + latency, t) for a, t in zip(self.accepted[ch], self.taken[ch])]
        return max((sum(a <= clk <= t for a, t in spans) for clk, _ in spans), default=0)


async def _drive_queue_codes(codes: dict[int, int]) -> None:
    """Give the responder the code of the write whose AW is at the SMC port.

    The responder samples the code on the edge that takes the AW, and the AW is
    stable from the edge before it, so the falling edge between them is in time.
    """
    top = cocotb.top
    while True:
        await FallingEdge(top.clk_i)
        if int(top.pr_smc_awvalid_o.value):
            top.bh_smc_bresp_i.value = codes.get(int(top.pr_smc_awaddr_o.value), RESP_OKAY)


@pyuvm.test()
class sep_fabric_smc_route_test(sep_base_test):
    """The supplied SMC aperture goes to the SMC port, first and unfiltered."""

    async def _lsu(
        self,
        op: SepAxiOp,
        addr: int,
        *,
        data: int = 0,
        expect_error: bool = False,
        ungraded: bool = False,
        prot: int | None = None,
        user: int = 0,
        size: int = 2,
        attrs: dict[str, int] | None = None,
        axi_id: int = 0,
    ) -> SepAxiAccessSeq:
        """One single-beat LSU access of ``1 << size`` bytes. ``ungraded`` lets the
        caller log a response that the specification does not state; a missing
        response still fails."""
        kw = {}
        if prot is not None:
            kw["prot"] = prot
        if attrs:
            kw["attrs"] = attrs
        if op is SepAxiOp.READ:
            kw["allow_ungraded_read_resp"] = ungraded
        else:
            kw["allow_unverified_write_resp"] = ungraded or expect_error
        seq = SepAxiAccessSeq(
            f"smc_route_{op.value}",
            op=op,
            addr=addr,
            wdata=data,
            length=1 << size,
            size=size,
            expect_error=expect_error,
            user=user,
            axi_id=axi_id,
            **kw,
        )
        # The s_axi monitor fails an unannounced DECERR beat; a refused or
        # ungraded probe announces one and returns the credit it did not use.
        armed = expect_error or ungraded
        if armed:
            self.env.axi_monitor.arm_expected_decerr(1)
        await self.start_seq(seq)
        if armed and seq.resp_code != RESP_DECERR:
            self.env.axi_monitor.release_expected_decerr(1)
        return seq

    def _counts(self, mark: dict[str, int]) -> dict[str, int]:
        smc, out = self.taps["PR-SMC"], self.taps["PR-OUT"]
        return {
            "smc_aw": smc.count(mark["PR-SMC"], "aw"),
            "smc_ar": smc.count(mark["PR-SMC"], "ar"),
            "out_aw": out.count(mark["PR-OUT"], "aw"),
            "out_ar": out.count(mark["PR-OUT"], "ar"),
        }

    def _mark(self) -> dict[str, int]:
        return {n: t.mark() for n, t in self.taps.items()}

    def _next_attr(self) -> tuple[int, int]:
        """AxPROT and AxUSER of the next aperture access.

        Over each four accesses (write, read, write, read) the writes carry
        AxPROT[1] 0 then 1, the reads 1 then 0, and both directions carry the
        two drawn source IDs, so a path that forces a constant shows on a beat.
        """
        k = self.n_attr
        self.n_attr += 1
        prot = (self.rng.getrandbits(3) & 0b101) | ((((k // 2) + k) % 2) << 1)
        user = (self.rng.randrange(1, 256) << 4) | self.src_ids[(k // 2) % 2]
        return prot, user

    def _chk_attr(self, addr: int, smc_beats: list, issued: dict) -> None:
        """CHK-SMC-ATTR: each PR-SMC beat keeps the issued AxPROT and the whole AxUSER."""
        for ch, (prot, user) in issued.items():
            beats = [b for b in smc_beats if b.ch == ch]
            assert len(beats) == 1, (
                f"CHK-SMC-ATTR FAIL: addr=0x{addr:08x} ch={ch} beats={[b.fmt() for b in beats]}"
            )
            b = beats[0]
            line = (
                f"addr=0x{addr:08x} ch={ch} prot_issued=0b{prot:03b} "
                f"prot_seen={_bits3(b.prot)} user_issued=0x{user:03x} user_seen={_hx(b.user)}"
            )
            ok = b.prot is not None and b.user is not None and b.prot == prot and b.user == user
            assert ok, (
                f"CHK-SMC-ATTR FAIL: {line}; expected the issued AxPROT and AxUSER (all 12 bits)"
            )
            self.logger.info("CHK-SMC-ATTR PASS: %s", line)
            self.attr_seen.setdefault(ch, set()).add(((prot >> 1) & 1, user & SRC_ID_MASK))

    async def _edge_word(self, chk: str, addr: int, marker: int) -> dict:
        """Write then read one aperture word; return the counts and the readback."""
        m = self._mark()
        wprot, wuser = self._next_attr()
        rprot, ruser = self._next_attr()
        wr = await self._lsu(SepAxiOp.WRITE, addr, data=marker, prot=wprot, user=wuser)
        rd = await self._lsu(SepAxiOp.READ, addr, prot=rprot, user=ruser)
        c = self._counts(m)
        smc_beats = self.taps["PR-SMC"].since(m["PR-SMC"])
        unknown = [b.fmt() for b in smc_beats if b.has_unknown()]
        assert wr.resp_code == RESP_OKAY and rd.resp_code == RESP_OKAY, (
            f"{chk} FAIL: addr=0x{addr:08x} wr_resp={RESP_NAME[wr.resp_code]} "
            f"rd_resp={RESP_NAME[rd.resp_code]}, expected OKAY from the SMC responder"
        )
        rdata = rd.rdata & 0xFFFF_FFFF
        assert rdata == marker, (
            f"{chk} FAIL: addr=0x{addr:08x} rdata=0x{rdata:08x} wr=0x{marker:08x}: "
            "the read did not return the written value"
        )
        assert not unknown, f"{chk} FAIL: addr=0x{addr:08x} X/Z on PR-SMC: {unknown}"
        self._chk_attr(addr, smc_beats, {"aw": (wprot, wuser), "ar": (rprot, ruser)})
        self.logger.info(
            "%s LOG: addr=0x%08x smc_aw=%d smc_ar=%d out_aw=%d out_ar=%d rdata=0x%08x wr=0x%08x "
            "smc_addrs=%s",
            chk,
            addr,
            c["smc_aw"],
            c["smc_ar"],
            c["out_aw"],
            c["out_ar"],
            rdata,
            marker,
            [hex(a) for a in self.taps["PR-SMC"].addrs(m["PR-SMC"]) if a is not None],
        )
        return {"addr": addr, "rdata": rdata, "wr": marker, **c}

    async def _smu_read(self, *, expect_error: bool) -> dict:
        m = self._mark()
        rd = await self._lsu(SepAxiOp.READ, SMU_PROBE, expect_error=expect_error)
        c = self._counts(m)
        return {"resp": rd.resp_code, **c}

    async def _wait_smc_fuse_done(self) -> int:
        """Bounded poll of SMC_FUSE_SENSE_STATUS; returns the number of reads."""
        for n in range(1, _FUSE_POLL_MAX + 1):
            v = await self.csr._rd(SMC_FUSE_STATUS)
            if v & SMC_FUSE_DONE:
                self.logger.info("INFO-SMC-FUSE-DONE LOG: status=0x%08x reads=%d", v, n)
                self.fuse_done = int(bool(v & SMC_FUSE_DONE))
                return n
            await ClockCycles(cocotb.top.clk_i, _FUSE_POLL_GAP)
        raise AssertionError(
            f"SMC-FUSE-DONE FAIL: smc_fuse_sense_done still 0 after {_FUSE_POLL_MAX} reads"
        )

    async def _program_pair(self, start: int, end: int) -> None:
        for idx, ns in ((0, False), (1, True)):
            await self.outf.program(
                idx,
                FilterEntry(
                    start=start,
                    end=end,
                    enabled=True,
                    read_allowed=True,
                    write_allowed=True,
                    allow_ns=ns,
                    src_id=0,
                ),
            )

    async def _config_a(self, base: int) -> None:
        last = base + SMC_SIZE - 4
        above = base + SMC_SIZE
        await self._program_pair(CFG["A"], SMU_LAST)

        open_graded_window(TEST, self.logger)
        route = [
            await self._edge_word("CHK-SMC-ROUTE", base, MARK_ROUTE[0]),
            await self._edge_word("CHK-SMC-ROUTE", last, MARK_ROUTE[1]),
        ]
        ctl = await self._smu_read(expect_error=False)

        # Static-row leg: one word above the aperture top, outside the SMU
        # window, returns to the peripheral crossbar. The enabled outbound pair
        # admits it, so a route that sends it to the SMN shows a PR-OUT handshake.
        assert not (SMU_BASE <= above <= SMU_LAST) and XBAR_LIMIT <= above < 1 << 32
        assert CFG["A"] <= above <= SMU_LAST
        m = self._mark()
        try:
            rd = await self._lsu(SepAxiOp.READ, above, ungraded=True)
            wr_m = self._mark()
            wr = await self._lsu(SepAxiOp.WRITE, above, data=MARK_ABOVE, ungraded=True)
        except Exception as exc:
            raise AssertionError(
                f"CHK-SMC-STATIC-ROW FAIL: above=0x{above:08x}: no response within the bound ({exc})"
            ) from exc
        # Counted before the unfiltered leg, so its accesses cannot add to them.
        above_rd = {
            "smc": self.taps["PR-SMC"].count(m["PR-SMC"], "ar"),
            "out": self.taps["PR-OUT"].count(m["PR-OUT"], "ar"),
            "resp": rd.resp_code,
        }
        above_wr = {
            "smc": self.taps["PR-SMC"].count(wr_m["PR-SMC"], "aw"),
            "out": self.taps["PR-OUT"].count(wr_m["PR-OUT"], "aw"),
            "resp": wr.resp_code,
        }
        close_graded_window(self.logger)
        assert ctl["resp"] == RESP_OKAY, (
            f"CHK-SMC-ROUTE FAIL: control read 0x{SMU_PROBE:08x} resp={RESP_NAME[ctl['resp']]}, "
            "expected OKAY through the enabled outbound pair"
        )
        control_out = ctl["out_ar"]
        control_smc = ctl["smc_ar"] + ctl["smc_aw"]

        await self.outf.disable_all()

        open_graded_window(TEST, self.logger)
        unfilt = [
            await self._edge_word("CHK-SMC-ROUTE", base, MARK_UNFILT[0]),
            await self._edge_word("CHK-SMC-ROUTE", last, MARK_UNFILT[1]),
        ]
        deny = await self._smu_read(expect_error=True)
        close_graded_window(self.logger)

        # CHK-SMC-ROUTE grading.
        assert control_out >= 1 and control_smc == 0, (
            f"CHK-SMC-ROUTE FAIL: control 0x{SMU_PROBE:08x} out_ar={control_out} "
            f"smc={control_smc}; the control must reach PR-OUT and not PR-SMC"
        )
        for leg, cells in (("filtered", route), ("unfiltered", unfilt)):
            for c in cells:
                ok = c["smc_aw"] == 1 and c["smc_ar"] == 1 and c["out_aw"] == 0 and c["out_ar"] == 0
                assert ok, (
                    f"CHK-SMC-ROUTE FAIL: leg={leg} addr=0x{c['addr']:08x} smc_aw={c['smc_aw']} "
                    f"smc_ar={c['smc_ar']} out_aw={c['out_aw']} out_ar={c['out_ar']}; expected one "
                    "AW and one AR on PR-SMC and none on PR-OUT"
                )
        assert deny["resp"] == RESP_DECERR and deny["out_ar"] == 0, (
            f"CHK-SMC-ROUTE FAIL: SMU-window read 0x{SMU_PROBE:08x} with every outbound entry "
            f"disabled resp={RESP_NAME[deny['resp']]} out_ar={deny['out_ar']}; expected DECERR "
            "with PR-OUT silent"
        )
        for c, u in zip(route, unfilt):
            self.logger.info(
                "CHK-SMC-ROUTE PASS: addr=0x%08X smc_aw=%d smc_ar=%d out_seen=%d control_out=%d "
                "control_smc=%d rdata=0x%08X wr=0x%08X unfilt_smc=%d unfilt_rdata=0x%08X "
                "deny_resp=%s deny_out=%d fuse_done=%d",
                c["addr"],
                c["smc_aw"],
                c["smc_ar"],
                c["out_aw"] + c["out_ar"],
                control_out,
                control_smc,
                c["rdata"],
                c["wr"],
                u["smc_aw"] + u["smc_ar"],
                u["rdata"],
                RESP_NAME[deny["resp"]],
                deny["out_ar"],
                self.fuse_done,
            )

        control_smc_seen = sum(c["smc_aw"] + c["smc_ar"] for c in route + unfilt)
        for d, cell in (("R", above_rd), ("W", above_wr)):
            assert cell["smc"] == 0, (
                f"CHK-SMC-STATIC-ROW FAIL: above=0x{above:08x} dir={d} smc_seen={cell['smc']}; "
                "only the supplied aperture may reach the SMC port"
            )
            assert cell["resp"] == RESP_DECERR and cell["out"] == 0, (
                f"CHK-SMC-STATIC-ROW FAIL: above=0x{above:08x} dir={d} "
                f"resp={RESP_NAME.get(cell['resp'], cell['resp'])} out_seen={cell['out']}; "
                "expected DECERR from the peripheral crossbar with PR-OUT silent"
            )
            assert control_smc_seen > 0 and control_out >= 1, (
                f"CHK-SMC-STATIC-ROW FAIL: controls smc={control_smc_seen} out={control_out}; "
                "the aperture words must drive PR-SMC and the control read PR-OUT"
            )
            self.logger.info(
                "CHK-SMC-STATIC-ROW PASS: above=0x%08X dir=%s smc_seen=%d out_seen=%d resp=%s "
                "control_smc=%d control_out=%d",
                above,
                d,
                cell["smc"],
                cell["out"],
                RESP_NAME.get(cell["resp"], cell["resp"]),
                control_smc_seen,
                control_out,
            )

    async def _config_b(self, base: int) -> None:
        last = base + SMC_SIZE - 4
        await self._program_pair(SMU_BASE, SMU_LAST)

        open_graded_window(TEST, self.logger)
        # The control read comes first, so PR-OUT is shown alive before the
        # aperture words that must leave it silent.
        ctl = await self._smu_read(expect_error=False)
        cells = [
            await self._edge_word("CHK-SMC-FIRST-MATCH", base, MARK_FIRST[0]),
            await self._edge_word("CHK-SMC-FIRST-MATCH", last, MARK_FIRST[1]),
        ]
        close_graded_window(self.logger)

        for c in cells:
            ok = c["smc_aw"] == 1 and c["smc_ar"] == 1 and c["out_aw"] == 0 and c["out_ar"] == 0
            assert ok, (
                f"CHK-SMC-FIRST-MATCH FAIL: addr=0x{c['addr']:08x} smc_aw={c['smc_aw']} "
                f"smc_ar={c['smc_ar']} out_aw={c['out_aw']} out_ar={c['out_ar']}; the SMC "
                "aperture inside the SMU window must take the SMC port"
            )
        control_smc = ctl["smc_ar"] + ctl["smc_aw"]
        assert ctl["resp"] == RESP_OKAY and ctl["out_ar"] >= 1 and control_smc == 0, (
            f"CHK-SMC-FIRST-MATCH FAIL: control 0x{SMU_PROBE:08x} resp={RESP_NAME[ctl['resp']]} "
            f"out_ar={ctl['out_ar']} smc={control_smc}; expected OKAY on PR-OUT only"
        )
        self.logger.info(
            "CHK-SMC-FIRST-MATCH PASS: smc_base=0x%08X smu_base=0x%08X smc_seen=%d out_seen=%d "
            "control_out=%d control_smc=%d rdata=%s fuse_done=%d",
            base,
            self.smu_base,
            sum(c["smc_aw"] + c["smc_ar"] for c in cells),
            sum(c["out_aw"] + c["out_ar"] for c in cells),
            ctl["out_ar"],
            control_smc,
            ",".join(f"0x{c['rdata']:08X}" for c in cells),
            self.fuse_done,
        )
        for idx in (0, 1):
            await self.outf.set_enabled(idx, False)

    async def _aperture_inputs(self, seen: set) -> None:
        """Add the DUT SMC aperture inputs of every clock to ``seen`` until cancelled."""
        top = cocotb.top
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            b, z = top.smc_base_probe_o.value, top.smc_size_probe_o.value
            seen.add((int(b) if b.is_resolvable else None, int(z) if z.is_resolvable else None))

    async def _aperture_change(self, cfg: str) -> None:
        """Change the SMC aperture after reset with no traffic in flight; log the decode."""
        old = CFG[cfg]
        new = CFG["B" if cfg == "A" else "A"]
        # The hook stays enabled; its inputs reach the DUT combinationally.
        cocotb.top.bh_smc_base_i.value = new
        await ClockCycles(cocotb.top.clk_i, 2)
        seen: set = set()
        sampler = cocotb.start_soon(self._aperture_inputs(seen))
        probes = []
        for role, addr in (("new_only", new), ("old_only", old)):
            m = self._mark()
            rd = await self._lsu(SepAxiOp.READ, addr, ungraded=True)
            probes.append((role, addr, rd.resp_code, rd.rdata & 0xFFFF_FFFF, self._counts(m)))
        await RisingEdge(cocotb.top.clk_i)
        sampler.cancel()
        line = (
            f"old_base=0x{old:08x} new_base=0x{new:08x} size=0x{SMC_SIZE:08x} "
            f"inputs_seen={sorted((_hx(b), _hx(z)) for b, z in seen)}"
        )
        assert seen == {(new, SMC_SIZE)}, (
            f"CTRL-SMC-APERTURE-CHANGE FAIL: {line}; expected only the new base and size "
            "on every clock of the probe reads"
        )
        self.logger.info("CTRL-SMC-APERTURE-CHANGE LOG: %s", line)
        set_open_value_leg_pass("smc_aperture_change_quiet", self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_open_value_leg_pass(None, self.logger)
        for role, addr, resp, rdata, c in probes:
            self.logger.info(
                "INFO-SMC-APERTURE-CHANGE word=%s addr=0x%08x resp=%s rdata=0x%08x "
                "smc_ar=%d out_ar=%d",
                role,
                addr,
                RESP_NAME.get(resp, resp),
                rdata,
                c["smc_ar"],
                c["out_ar"],
            )

    def _draw_bases(self, cfg: str) -> tuple[int, int, int]:
        """Two 16 MiB-aligned bases at or above 4 GiB, then the configuration base.

        The second base complements bits 55:24 of the first, so each bit of the
        field is 1 under exactly one of them and 0 under the configuration base.
        """
        rng = self.base_rng
        while True:
            hi = rng.getrandbits(_HI_BITS)
            if hi not in (0, (1 << _HI_BITS) - 1):
                break
        first = (hi << 32) | (rng.getrandbits(8) << 24)
        return first, first ^ _BASE_FIELD, CFG[cfg]

    async def _reset_with_base(self, base: int) -> None:
        """Pulse ``rst_ni``; drive ``base`` and the 16 MiB size while it is low."""
        driven: list[int] = []

        async def _drive() -> None:
            await FallingEdge(cocotb.top.rst_ni)
            drive_bh_smc(base, SMC_SIZE)
            driven.append(base)

        task = cocotb.start_soon(_drive())
        await self.pulse_rst_ni()
        if not task.done():
            task.cancel()
        assert driven == [base], (
            f"CTRL-SMC-BASE-INPUTS FAIL: base=0x{base:014x} was not driven inside the rst_ni hold"
        )
        await self._wait_smc_fuse_done()

    async def _map_pages(self, base: int) -> dict[str, tuple[int, int]]:
        """Alias regions from three SMU-window pages to the first aperture page,
        the last aperture page and the page just above the aperture."""
        targets = {"first": base, "last": base + SMC_SIZE - PAGE, "beyond": base + SMC_SIZE}
        alias = SepLocalAlias(self)
        pages = {}
        for i, (name, tgt) in enumerate(targets.items()):
            src = _SRC_PAGE + i * PAGE
            off = (((tgt >> IDX_START) - (src >> IDX_START)) & ADDEND_MASK) << IDX_START
            if remapped_addr(off, src) != tgt:
                raise RuntimeError(f"alias offset 0x{off:x} does not map 0x{src:x} to 0x{tgt:x}")
            await alias.program(SimpleNamespace(region=_ALIAS_REGIONS[i], src_page=src, offset=off))
            pages[name] = (src, off)
        return pages

    async def _chk_alias_regions(self, pages: dict[str, tuple[int, int]]) -> None:
        """CTRL-SMC-BASE-ALIAS: each mapping region reads back its START, END and
        ATTRS (offset and valid), all three RW fields (alias_remap.rdl)."""
        for i, (name, (src, off)) in enumerate(pages.items()):
            region = _ALIAS_REGIONS[i]
            base = ALIAS_BASE + region * ALIAS_STRIDE
            want = {
                "start": src & START_MASK,
                "end": (src + PAGE) & END_MASK,
                "attrs": (off & OFFSET_MASK) | (VALID_HI << 32),
            }
            got = {}
            for reg, roff in (("start", ALIAS_START), ("end", ALIAS_END), ("attrs", ALIAS_ATTRS)):
                lo = await self.csr._rd(base + roff)
                hi = await self.csr._rd(base + roff + 4)
                got[reg] = (hi << 32) | lo
            line = f"page={name} region={region} " + " ".join(
                f"{r}=0x{got[r]:016x}/0x{want[r]:016x}" for r in want
            )
            assert got == want, f"CTRL-SMC-BASE-ALIAS FAIL: {line} (read/expect)"
            self.logger.info("CTRL-SMC-BASE-ALIAS LOG: %s (read/expect)", line)

    async def _smc_beat(
        self, chk: str, write: bool, local: int, pred: int, size: int, data: int = 0
    ) -> int:
        """One side-effect LSU access that must take one PR-SMC beat at ``pred``.

        Returns the ``1 << size`` read bytes of a read, 0 for a write.
        """
        op = SepAxiOp.WRITE if write else SepAxiOp.READ
        m = self._mark()
        seq = await self._lsu(
            op,
            local,
            data=data,
            prot=_LSU_PROT,
            user=SEP_SOURCE_ID,
            size=size,
            attrs=lsu_attrs(local, size, write=write),
        )
        c = self._counts(m)
        beats = self.taps["PR-SMC"].since(m["PR-SMC"])
        addr_beats = [b for b in beats if b.ch == ("aw" if write else "ar")]
        w_beats = [b for b in beats if b.ch == "w"]
        b = addr_beats[0] if len(addr_beats) == 1 else None
        nbytes = 1 << size
        lane = pred & 7
        mask = (1 << (8 * nbytes)) - 1
        out_seen = c["out_aw"] + c["out_ar"]
        line = (
            f"dir={'W' if write else 'R'} local=0x{local:08x} pred=0x{pred:014x} "
            f"seen={_hx(b.addr if b else None)} size={size} "
            f"size_seen={_hx(b.size if b else None)} len_seen={_hx(b.len if b else None)} "
            f"smc_beats={len(addr_beats)} out_seen={out_seen} "
            f"resp={RESP_NAME.get(seq.resp_code, seq.resp_code)}"
        )
        ok = (
            seq.resp_code == RESP_OKAY
            and b is not None
            and not b.has_unknown()
            and (b.addr, b.size, b.len) == (pred, size, 0)
            and out_seen == 0
        )
        if write:
            want_strb = ((1 << nbytes) - 1) << lane
            w = w_beats[0] if len(w_beats) == 1 else None
            got = None if w is None or w.data is None else (w.data >> (8 * lane)) & mask
            line += (
                f" strb_seen={_hx(w.strb if w else None)} strb_expect=0x{want_strb:02x} "
                f"wdata_seen={_hx(got)} wdata=0x{data:x}"
            )
            ok = ok and w is not None and not w.has_unknown()
            ok = ok and (w.strb, got) == (want_strb, data)
        else:
            ok = ok and not w_beats
        assert ok, f"{chk} FAIL: {line}"
        self.logger.info("%s PASS: %s", chk, line)
        return 0 if write else seq.rdata & mask

    async def _beyond(self, write: bool, local: int, pred: int) -> None:
        """CHK-SMC-BASE: the word just above the aperture never reaches PR-SMC."""
        op = SepAxiOp.WRITE if write else SepAxiOp.READ
        m = self._mark()
        seq = await self._lsu(
            op,
            local,
            data=_BEYOND_MARK,
            expect_error=True,
            prot=_LSU_PROT,
            user=SEP_SOURCE_ID,
            attrs=lsu_attrs(local, write=write),
        )
        c = self._counts(m)
        smc, out = c["smc_aw"] + c["smc_ar"], c["out_aw"] + c["out_ar"]
        line = (
            f"beyond dir={'W' if write else 'R'} local=0x{local:08x} addr=0x{pred:014x} "
            f"smc_seen={smc} out_seen={out} resp={RESP_NAME.get(seq.resp_code, seq.resp_code)}"
        )
        assert seq.resp_code == RESP_DECERR and smc == 0 and out == 0, (
            f"CHK-SMC-BASE FAIL: {line}; expected DECERR with PR-SMC and PR-OUT silent"
        )
        self.logger.info("CHK-SMC-BASE PASS: %s", line)

    async def _base_leg(self, base: int) -> None:
        """CHK-SMC-BASE and CHK-SMC-SUBWORD at one base set during reset."""
        rng = self.base_rng
        await self._reset_with_base(base)
        seen: set = set()
        sampler = cocotb.start_soon(self._aperture_inputs(seen))
        pages = await self._map_pages(base)
        await self._chk_alias_regions(pages)

        src, off = pages["first"]
        local = src + 4 * rng.randrange(PAGE // 4)
        pred = remapped_addr(off, local)
        words = [(local, pred)]
        src, off = pages["last"]
        words.append((src + PAGE - 4, remapped_addr(off, src + PAGE - 4)))
        assert words[-1][1] == base + SMC_SIZE - 4
        for w_local, w_pred in words:
            marker = rng.getrandbits(32)
            await self._smc_beat("CHK-SMC-BASE", True, w_local, w_pred, 2, marker)
            rd = await self._smc_beat("CHK-SMC-BASE", False, w_local, w_pred, 2)
            assert rd == marker, (
                f"CHK-SMC-BASE FAIL: addr=0x{w_pred:014x} rdata=0x{rd:08x} wr=0x{marker:08x}: "
                "the read did not return the written word"
            )
            self.logger.info(
                "CHK-SMC-BASE PASS: addr=0x%014x rdata=0x%08x wr=0x%08x", w_pred, rd, marker
            )
            if w_pred == pred:
                # Byte then halfword in the same aperture word.
                for size, offset in ((0, rng.choice((1, 3))), (1, 2)):
                    data = rng.getrandbits(8 << size)
                    a, p = local + offset, pred + offset
                    await self._smc_beat("CHK-SMC-SUBWORD", True, a, p, size, data)
                    got = await self._smc_beat("CHK-SMC-SUBWORD", False, a, p, size)
                    assert got == data, (
                        f"CHK-SMC-SUBWORD FAIL: addr=0x{p:014x} size={size} "
                        f"rdata=0x{got:x} wr=0x{data:x}: the read did not return the written data"
                    )
                    self.logger.info(
                        "CHK-SMC-SUBWORD PASS: addr=0x%014x size=%d rdata=0x%x wr=0x%x",
                        p,
                        size,
                        got,
                        data,
                    )
        src, off = pages["beyond"]
        beyond = remapped_addr(off, src)
        assert beyond == base + SMC_SIZE
        for write in (False, True):
            await self._beyond(write, src, beyond)
        await RisingEdge(cocotb.top.clk_i)
        sampler.cancel()
        line = (
            f"base=0x{base:014x} size=0x{SMC_SIZE:08x} "
            f"inputs_seen={sorted((_hx(b), _hx(z)) for b, z in seen)}"
        )
        assert seen == {(base, SMC_SIZE)}, f"CTRL-SMC-BASE-INPUTS FAIL: {line}"
        self.logger.info("CTRL-SMC-BASE-INPUTS LOG: %s", line)
        self.logger.info(
            "CHK-SMC-BASE PASS: base=0x%014x first=0x%014x last=0x%014x beyond=0x%014x",
            base,
            pred,
            base + SMC_SIZE - 4,
            beyond,
        )

    async def _alias_cacheable(self, src: int, tgt: int, cacheable: int, valid: bool) -> None:
        """Alias region ``_FIELD_REGION`` from ``src`` onto ``tgt`` with REGION_ATTRS.cacheable."""
        off = (((tgt >> IDX_START) - (src >> IDX_START)) & ADDEND_MASK) << IDX_START
        if remapped_addr(off, src) != tgt:
            raise RuntimeError(f"alias offset 0x{off:x} does not map 0x{src:x} to 0x{tgt:x}")
        cfg = SimpleNamespace(region=_FIELD_REGION, src_page=src, offset=off)
        await SepLocalAlias(self).program(cfg, valid=valid)
        attrs = ALIAS_BASE + _FIELD_REGION * ALIAS_STRIDE + ALIAS_ATTRS
        cache_hi = ((cacheable << _CACHEABLE_LSB) & _CACHEABLE_MASK) >> 32
        hi = (off >> 32) | (VALID_HI if valid else 0) | cache_hi
        await self.csr._wr(attrs + 4, hi)
        got = await self.csr._rd(attrs + 4)
        line = f"region={_FIELD_REGION} attrs_hi=0x{got:08x} expect=0x{hi:08x}"
        assert got == hi, f"CTRL-SMC-ALIAS-ATTRS FAIL: {line}"
        self.logger.info("CTRL-SMC-ALIAS-ATTRS LOG: %s", line)

    async def _field_access(
        self, write: bool, local: int, pred: int, axi_id: int, user: int, cache: int, data: int
    ) -> int:
        """One 8-byte aperture access with the LSU attributes of a cacheable access.

        CHK-SMC-FIELDS: one PR-SMC address beat at ``pred`` with AxCACHE ``cache``
        and the issued AxPROT and AxUSER (CHK-SMC-ATTR). CHK-SMC-ID: the response
        carries the issued AxID. Returns the read data of a read.
        """
        op = SepAxiOp.WRITE if write else SepAxiOp.READ
        bus_id = axi_id
        if NEG_ID in cocotb.plusargs:
            bus_id = (axi_id & ~0b11) | ((axi_id & 1) << 1) | ((axi_id >> 1) & 1)
        m = self._mark()
        seq = await self._lsu(
            op,
            local,
            data=data,
            prot=_LSU_PROT,
            user=user,
            size=3,
            attrs=lsu_attrs(local, 3, write=write),
            axi_id=bus_id,
        )
        ch = "aw" if write else "ar"
        beats = self.taps["PR-SMC"].since(m["PR-SMC"])
        addr_beats = [b for b in beats if b.ch == ch]
        b = addr_beats[0] if len(addr_beats) == 1 else None
        c = self._counts(m)
        out_seen = c["out_aw"] + c["out_ar"]
        line = (
            f"dir={'W' if write else 'R'} local=0x{local:08x} pred=0x{pred:014x} "
            f"seen={_hx(b.addr if b else None)} cache_issued=0x{lsu_attrs(local, 3)['cache']:x} "
            f"cache_expect=0x{cache:x} cache_seen={_hx(b.cache if b else None)} "
            f"region_issued=0x{local >> 28:x} smc_beats={len(addr_beats)} out_seen={out_seen} "
            f"resp={RESP_NAME.get(seq.resp_code, seq.resp_code)}"
        )
        ok = (
            seq.resp_code == RESP_OKAY
            and b is not None
            and (b.addr, b.cache) == (pred, cache)
            and out_seen == 0
        )
        assert ok, f"CHK-SMC-FIELDS FAIL: {line}"
        self._chk_attr(local, beats, {ch: (_LSU_PROT, user)})
        self.logger.info("CHK-SMC-FIELDS PASS: %s", line)
        id_line = (
            f"dir={'W' if write else 'R'} local=0x{local:08x} id_issued={axi_id} "
            f"id_resp={_hx(seq.resp_id)} smc_id_seen={_hx(b.id)}"
        )
        assert seq.resp_id == axi_id, f"CHK-SMC-ID FAIL: {id_line}"
        self.logger.info("CHK-SMC-ID PASS: %s", id_line)
        return 0 if write else seq.rdata

    async def _field_leg(self, base: int) -> None:
        """AxCACHE, AxUSER and AxID of 8-byte aperture accesses, direct and through an alias."""
        if NEG_ID in cocotb.plusargs:
            self.logger.info(
                "INFO-NEG-CONTROL: +%s exchanges AxID bits 0 and 1 on the bus; CHK-SMC-ID must fail",
                NEG_ID,
            )
        rng = SepSeededRng(self.random_seed() ^ _FIELD_SALT)
        # 1 or 2: with 0 or 3 an exchange of AxID bits 0 and 1 changes neither ID.
        k = rng.randrange(1, _LSU_ID_MASK)
        x = rng.getrandbits(8) | 0x18
        users = ((x << 4) | SEP_SOURCE_ID, ((x ^ 0xFF) << 4) | SEP_SOURCE_ID)
        cacheable = rng.randrange(1, 0xF)
        direct = base + _FIELD_DIRECT + 8 * rng.randrange(PAGE // 8)
        tgt_page = base + _FIELD_TARGET
        word = 8 * rng.randrange(PAGE // 8)
        self.logger.info(
            "INFO-SMC-FIELDS-RAND: id=%d/%d user=0x%03x/0x%03x cacheable=0x%x direct=0x%08x "
            "alias_src=0x%08x alias_tgt=0x%08x",
            k,
            k ^ _LSU_ID_MASK,
            users[0],
            users[1],
            cacheable,
            direct,
            _FIELD_SRC + word,
            tgt_page + word,
        )
        await self._alias_cacheable(_FIELD_SRC, tgt_page, cacheable, valid=True)
        cells = (
            (direct, direct, 0xF),
            (_FIELD_SRC + word, tgt_page + word, cacheable),
        )
        for r, (local, pred, cache) in enumerate(cells):
            axi_id = k ^ (_LSU_ID_MASK * r)
            marker = rng.getrandbits(64)
            await self._field_access(True, local, pred, axi_id, users[r], cache, marker)
            got = await self._field_access(False, local, pred, axi_id, users[r], cache, 0)
            assert got == marker, (
                f"CHK-SMC-FIELDS FAIL: local=0x{local:08x} rdata=0x{got:016x} "
                f"wr=0x{marker:016x}: the read did not return the written word"
            )
            self.logger.info(
                "CHK-SMC-FIELDS PASS: local=0x%08x rdata=0x%016x wr=0x%016x", local, got, marker
            )
        await self._alias_cacheable(_FIELD_SRC, tgt_page, 0, valid=False)
        self.logger.info(
            "CHK-SMC-FIELDS PASS: direct AxCACHE 0xF kept, alias AxCACHE 0x%x from "
            "REGION_ATTRS.cacheable, AxUSER bits 11:4 both ways, AxID %d and %d echoed",
            cacheable,
            k,
            k ^ _LSU_ID_MASK,
        )

    def _ctl_attr(self) -> None:
        """Control of CHK-SMC-ATTR: both AxPROT[1] values and two source IDs per direction."""
        parts = []
        for ch in ("aw", "ar"):
            seen = self.attr_seen.get(ch, set())
            ns = {n for n, _ in seen}
            ids = {i for _, i in seen}
            parts.append(f"{ch}: prot1={sorted(ns)} src_ids={sorted(ids)}")
            assert ns == {0, 1} and len(ids) >= 2, (
                f"CTRL-SMC-ATTR FAIL: {'; '.join(parts)}; each direction needs both AxPROT[1] "
                "values and two source IDs"
            )
        self.logger.info("CTRL-SMC-ATTR LOG: %s", "; ".join(parts))

    async def _resp_leg(self, base: int) -> None:
        """Responder codes and response user at one aperture word."""
        rng = SepSeededRng(self.random_seed() ^ _RESP_SALT)
        user = rng.getrandbits(12)
        addr = base + RESP_OFFSET + (rng.getrandbits(12) & 0xFFC)
        self.logger.info(
            "INFO-SMC-RESP-RAND: addr=0x%08x user=0x%03x/0x%03x",
            addr,
            user,
            user ^ USER12_MASK,
        )
        top = cocotb.top
        cells = [(SepAxiOp.WRITE, c) for c in RESP_WR_CODES]
        cells += [(SepAxiOp.READ, c) for c in RESP_RD_CODES]
        for i, (op, code) in enumerate(cells):
            u = user ^ (USER12_MASK * (i & 1))
            top.bh_smc_bresp_i.value = code
            top.bh_smc_rresp_i.value = code
            top.bh_smc_rsp_user_i.value = u
            write = op is SepAxiOp.WRITE
            m = self._mark()
            cap = cocotb.start_soon(resp_user("b" if write else "r"))
            seq = await self._lsu(
                op, addr, data=rng.getrandbits(32), expect_error=code != RESP_OKAY
            )
            seen = take_handshake(cap)
            c = self._counts(m)
            beats = c["smc_aw"] if write else c["smc_ar"]
            d = "W" if write else "R"
            tag = f"dir={d} addr=0x{addr:08x} responder_code={RESP_NAME[code]}"
            assert beats == 1, (
                f"CTRL-SMC-RESP-REACH FAIL: {tag}: {beats} PR-SMC address beats, expected 1"
            )
            self.logger.info("CTRL-SMC-RESP-REACH OK: %s reached PR-SMC once", tag)
            exp = code
            assert seq.resp_code == exp, (
                f"CHK-SMC-RESP-CODE FAIL: {tag} initiator_resp="
                f"{RESP_NAME.get(seq.resp_code, seq.resp_code)}, expected {RESP_NAME[exp]}: "
                "the responder's code reaches the initiator"
            )
            self.logger.info(
                "CHK-SMC-RESP-CODE OK: %s initiator_resp=%s", tag, RESP_NAME[seq.resp_code]
            )
            self.logger.info(
                "INFO-SMC-RESP-USER: %s responder_user=0x%03x initiator_%suser=%s",
                tag,
                u,
                "b" if write else "r",
                user_text(seen),
            )
        for pin in ("bh_smc_bresp_i", "bh_smc_rresp_i", "bh_smc_rsp_user_i"):
            getattr(top, pin).value = 0
        self.logger.info(
            "CHK-SMC-RESP-CODE PASS: %d aperture accesses answered the responder's code "
            "(writes SLVERR, DECERR, OKAY; reads DECERR, SLVERR, OKAY)",
            len(cells),
        )

    async def _queue_issue(self, write: bool, cells: list, neg: str | None) -> None:
        """Issue one 8-byte access per ``(addr, data, axi_id)`` cell, all at once."""
        master = self.env.axi_agent.driver.axi

        async def _one(addr: int, data: int, axi_id: int) -> None:
            kw = {
                "size": 3,
                "id": axi_id,
                "prot": _LSU_PROT,
                "user": SEP_SOURCE_ID,
                "attrs": lsu_attrs(addr, 3, write=write),
                "check_response": False,
                "timeout_ns": int(self.cfg.axi_timeout_ns),
            }
            try:
                if write:
                    await master.write_bytes_result(addr, data.to_bytes(8, "little"), **kw)
                else:
                    await master.read_bytes_result(addr, 8, **kw)
            except AssertionError as exc:
                raise AssertionError(
                    f"CHK-SMC-QUEUE-RESP FAIL: dir={'W' if write else 'R'} addr=0x{addr:08x} "
                    f"id={axi_id}: no response within {kw['timeout_ns']} ns ({exc})"
                ) from exc

        issued = list(cells)
        if write and neg == "id":
            issued[0] = (*issued[0][:2], issued[1][2])
        if write and neg == "swap":
            issued[:2] = [(*issued[0][:2], issued[1][2]), (*issued[1][:2], issued[0][2])]
        if write and neg == "port":
            addr, data, axi_id = issued[0]
            issued[0] = (addr, data ^ 1, axi_id)
        accesses = [_one(*c) for c in issued]
        if neg == "reach":
            for access in accesses:
                await access
        else:
            await run_all(accesses)

    def _chk_queue(
        self, write: bool, cells: list, codes: dict[int, int], pins: PinWatch, mark: dict
    ) -> None:
        """The CHK-SMC-QUEUE checks of eight writes or eight reads.

        ``codes`` holds the responder's code of each write by address; a read gets OKAY.
        """
        d, ch = ("W", "aw") if write else ("R", "ar")
        assert not pins.xz, f"CHK-SMC-QUEUE-ID FAIL: dir={d} X/Z at the LSU port: {pins.xz}"
        responses = pins.b if write else pins.r
        beats = self.taps["PR-SMC"].since(mark["PR-SMC"])
        addr_beats = [b for b in beats if b.ch == ch]
        w_beats = [b for b in beats if b.ch == "w"]
        c = self._counts(mark)
        n_w = len(cells) if write else 0
        n_other = len(beats) - len(addr_beats) - len(w_beats)
        port_ids = {b.id for b in addr_beats}
        total = (
            f"dir={d} accesses={len(cells)} responses={len(responses)} "
            f"port_{ch}={len(addr_beats)} port_w={len(w_beats)} port_other={n_other} "
            f"port_ids={sorted(_hx(i) for i in port_ids)} out_seen={c['out_aw'] + c['out_ar']}"
        )
        for addr, data, axi_id in cells:
            tag = f"dir={d} addr=0x{addr:08x} id={axi_id}"
            # PinWatch rows: (cycle, id, resp) for B, (cycle, id, resp, data, last) for R.
            got = [r for r in responses if r[1] == axi_id]
            line = f"{tag} responses_with_id={len(got)}"
            assert len(got) == 1, f"CHK-SMC-QUEUE-ID FAIL: {line}, expected 1; {total}"
            self.logger.info("CHK-SMC-QUEUE-ID PASS: %s", line)

            resp = got[0][2]
            exp = codes[addr] if write else RESP_OKAY
            line = f"{tag} resp={RESP_NAME[resp]} exp={RESP_NAME[exp]}"
            assert resp == exp, f"CHK-SMC-QUEUE-RESP FAIL: {line}"
            self.logger.info("CHK-SMC-QUEUE-RESP PASS: %s", line)

            at = [i for i, b in enumerate(addr_beats) if b.addr == addr]
            b = addr_beats[at[0]] if len(at) == 1 else None
            line = (
                f"{tag} smc_beats={len(at)} len_seen={_hx(b.len if b else None)} "
                f"size_seen={_hx(b.size if b else None)} port_id={_hx(b.id if b else None)}"
            )
            ok = b is not None and not b.has_unknown() and (b.len, b.size) == (0, 3)
            if write:
                w = w_beats[at[0]] if b is not None and at[0] < len(w_beats) else None
                line += (
                    f" wdata_seen={_hx(w.data if w else None)} wdata=0x{data:016x} "
                    f"strb_seen={_hx(w.strb if w else None)}"
                )
                ok = ok and w is not None and (w.data, w.strb, w.last) == (data, 0xFF, 1)
            assert ok, f"CHK-SMC-QUEUE-PORT FAIL: {line}; {total}"
            self.logger.info("CHK-SMC-QUEUE-PORT PASS: %s", line)

            if not write:
                line = f"{tag} rdata={_hx(got[0][3])} wr=0x{data:016x}"
                assert got[0][3] == data, f"CHK-SMC-QUEUE-DATA FAIL: {line}"
                self.logger.info("CHK-SMC-QUEUE-DATA PASS: %s", line)

        assert len(responses) == len(cells), f"CHK-SMC-QUEUE-ID FAIL: extra responses; {total}"
        exact = (len(addr_beats), len(w_beats), n_other) == (len(cells), n_w, 0)
        assert exact and len(port_ids) == len(cells) and c["out_aw"] + c["out_ar"] == 0, (
            f"CHK-SMC-QUEUE-PORT FAIL: {total}; expected one beat per access, one port ID per "
            "AxID and PR-OUT silent"
        )
        self.logger.info("CHK-SMC-QUEUE-PORT PASS: %s", total)

    async def _queue_leg(self, base: int) -> None:
        """Eight writes, then eight reads, open at once in front of the SMC responder."""
        neg = cocotb.plusargs.get(NEG_QUEUE)
        if neg is not None:
            assert neg in NEG_QUEUE_MODES, (
                f"+{NEG_QUEUE}={neg}: expected one of {tuple(NEG_QUEUE_MODES)}"
            )
            self.logger.info(
                "INFO-NEG-CONTROL: +%s=%s; %s must fail", NEG_QUEUE, neg, NEG_QUEUE_MODES[neg]
            )
        rng = SepSeededRng(self.random_seed() ^ _QUEUE_SALT)
        offsets = rng.sample(range(0, PAGE, 8), _QUEUE_N)
        # The XOR term differs in every nibble between two words, so all data differ.
        seed_word = rng.getrandbits(64)
        words = [
            (base + _QUEUE_PAGE + off, seed_word ^ (k * 0x1111_1111_1111_1111))
            for k, off in enumerate(offsets)
        ]
        batches = []
        for write in (True, False):
            rng.shuffle(words)
            ids = rng.sample(range(_QUEUE_N), _QUEUE_N)
            batches.append(
                (write, [(addr, data, axi_id) for (addr, data), axi_id in zip(words, ids)])
            )
        start = rng.randrange(len(RESP_WR_CODES))
        codes = {
            addr: RESP_WR_CODES[(k + start) % len(RESP_WR_CODES)]
            for k, (addr, _, _) in enumerate(batches[0][1])
        }
        n_decerr = sum(c == RESP_DECERR for c in codes.values())
        for write, cells in batches:
            self.logger.info(
                "INFO-SMC-QUEUE-RAND: dir=%s issue=%s",
                "W" if write else "R",
                " ".join(
                    f"0x{a:08x}/id{i}/{RESP_NAME[codes[a] if write else RESP_OKAY]}"
                    for a, _, i in cells
                ),
            )
            coder = None
            if write:
                # The s_axi monitor fails an unannounced DECERR beat.
                self.env.axi_monitor.arm_expected_decerr(n_decerr)
                if neg == "resp":
                    cocotb.top.bh_smc_bresp_i.value = RESP_SLVERR
                else:
                    coder = cocotb.start_soon(_drive_queue_codes(codes))
            if not write and neg == "data":
                addr, data, _ = cells[0]
                await self._lsu(SepAxiOp.WRITE, addr, data=data ^ 1, size=3)
            mark = self._mark()
            pins = PinWatch("s_axi").start()
            watch = _QueueWatch()
            sampler = cocotb.start_soon(watch.run())
            await self._queue_issue(write, cells, neg)
            await RisingEdge(cocotb.top.clk_i)
            sampler.cancel()
            pins.stop()
            if coder is not None:
                coder.cancel()
            if write:
                cocotb.top.bh_smc_bresp_i.value = RESP_OKAY
                seen = sum(r[2] == RESP_DECERR for r in pins.b)
                self.env.axi_monitor.release_expected_decerr(max(0, n_decerr - seen))
            self._chk_queue(write, cells, codes, pins, mark)
            for ch in ("aw", "w") if write else ("ar",):
                stall, waiting = watch.stall_clocks(ch), watch.waiting(ch)
                line = f"ch={ch} stall_clocks={stall} waiting_max={waiting}"
                assert stall > 0 and waiting >= 2, (
                    f"CTRL-SMC-QUEUE-REACH FAIL: {line}; expected READY low under VALID and two "
                    "beats waiting at the SMC port"
                )
                self.logger.info("CTRL-SMC-QUEUE-REACH LOG: %s", line)

    async def run_scenario(self) -> None:
        rng = SepSeededRng(self.random_seed())
        cfg = rng.choice(("A", "B"))
        base = CFG[cfg]
        self.rng = rng
        a = rng.randrange(1, 16)
        self.src_ids = (a, rng.choice([v for v in range(1, 16) if v != a]))
        self.n_attr = 0
        self.attr_seen: dict[str, set] = {}
        self.required_evidence = (
            ("CHK-SMC-ROUTE", "CHK-SMC-STATIC-ROW") if cfg == "A" else ("CHK-SMC-FIRST-MATCH",)
        ) + (
            "CHK-SMC-ATTR",
            "CHK-SMC-BASE",
            "CHK-SMC-SUBWORD",
            "CHK-SMC-FIELDS",
            "CHK-SMC-ID",
            "CHK-SMC-RESP-CODE",
            "CHK-SMC-QUEUE-ID",
            "CHK-SMC-QUEUE-RESP",
            "CHK-SMC-QUEUE-PORT",
            "CHK-SMC-QUEUE-DATA",
        )
        self.base_rng = SepSeededRng(self.random_seed() ^ _BASE_SALT)
        bases = self._draw_bases(cfg)
        self.logger.info(
            "INFO-CFG-SMC cfg=%s base=0x%08X size=0x%08X drawn_bases=%s",
            cfg,
            base,
            SMC_SIZE,
            ",".join(f"0x{b:014x}" for b in bases),
        )
        drive_bh_smc(base, SMC_SIZE)
        close_graded_window()

        await self.bring_up_no_cpu()
        self.csr = _Csr(self)
        self.outf = SepFilterBank(self, "out")
        self.taps = start_taps("PR-SMC", "PR-OUT")

        feat = await self.csr._rd(LCC_FEAT_CTRL) | (await self.csr._rd(LCC_FEAT_CTRL + 4) << 32)
        self.smu_base = await self.csr._rd(SEP_CPU_CTRL.addr("SMU_GLOBAL_BASE_ADDR"))
        smu_size = await self.csr._rd(SEP_CPU_CTRL.addr("SMU_REGION_SIZE"))
        self.logger.info(
            "BRINGUP LOG: feat_ctrl=0x%016x smu_base=0x%08x smu_size=0x%08x fcov=%d",
            feat,
            self.smu_base,
            smu_size,
            int(fcov_present()),
        )
        # Configuration B places the SMC aperture inside the SMU window, so the
        # window must sit at its RDL reset aperture.
        lo32 = 0xFFFF_FFFF
        smu_ok = (self.smu_base & lo32) == (SMU_BASE & lo32) and (smu_size & lo32) == (
            SMU_SIZE & lo32
        )
        inside = SMU_BASE <= CFG["B"] and CFG["B"] + SMC_SIZE - 1 <= SMU_LAST
        line = (
            f"smu_base=0x{self.smu_base:08x} smu_size=0x{smu_size:08x} "
            f"rdl_base=0x{SMU_BASE:08x} rdl_size=0x{SMU_SIZE:08x} cfg_b_inside={int(inside)}"
        )
        assert smu_ok and inside, f"CTRL-SMC-SMU-RESET FAIL: {line}"
        self.logger.info("CTRL-SMC-SMU-RESET LOG: %s", line)
        await self._wait_smc_fuse_done()

        if cfg == "A":
            await self._config_a(base)
        else:
            await self._config_b(base)
        self._ctl_attr()
        close_graded_window(self.logger)
        await self._field_leg(base)
        await self._resp_leg(base)
        await self._queue_leg(base)
        await self._aperture_change(cfg)
        for b in bases:
            await self._base_leg(b)
        await stop_taps(self.taps)


def _hx(v) -> str:
    return "X" if v is None else f"0x{v:x}"


def _bits3(v) -> str:
    return "X" if v is None else f"0b{v:03b}"
