# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The AXI Extension port serves its window for the LSU and the System Interface; the eFuse shim window stays off it.

Contract (``hw/sys/sep/doc/fabric.adoc``, "Top Level AXI4" and "Fabric
Topology", local fabric; ``hw/sys/sep/doc/memory_map.adoc``, "External Window
Reference Model" and the SEP External row of the address map;
``doc/trm/src/memory_map.adoc``, "Decode Response Codes";
``hw/sys/sep/doc/port_table.adoc``):

* The extension port serves ``0x2000_0000`` to ``0x3FFF_FFFF`` except the first
  ``EFUSE_SHIM_SIZE`` bytes (default ``0x4``), for the LSU and for the System
  Interface (SI). The shim window goes to the eFuse controller, not to the port.
* The SI may issue bursts.
* The SEP External row answers "Adopter-defined": the adopter's implementation
  answers. A request that leaves on the port gets the response code and read
  data that the port returns, beat for beat. The bench responder
  (``+sep_ext_port_responder``) answers each access with a seeded reply, OKAY,
  SLVERR or DECERR, with seeded read data. Only the response-code leg draws
  DECERR. A DECERR at the initiator with no PR-EXT capture is a response that
  the fabric makes.
* A burst that the inbound filter refuses answers DECERR and never reaches the
  local crossbar (``hw/ip/axi_filter/doc/index.adoc``, "Blocked Transactions").

Checks:

* CHK-EXT-REPLY: the initiator receives the seeded port reply. For each LSU and
  SI single beat, the response code is the seeded code and the read data is
  the seeded word on the issued byte lanes. For the admitted SI bursts, the B
  code is the seeded code, and each of the eight R beats carries its seeded
  RRESP and RDATA. A fabric that forwards the request and answers with a
  response of its own fails.
* CTRL-EXT-RSP-DRIVE (bench control): each port reply beat carries the code and
  word the leaf set on the responder. The bench drives that net, so the DUT
  cannot fail it; it runs before CHK-EXT-REPLY. Each single beat and each
  admitted burst logs one ``CTRL-EXT-RSP-DRIVE seen`` line with the code set
  and the code seen (and, for reads, the word set and the word seen).
* CHK-EXT-REACH: each SI single beat shows one PR-XEXT handshake with the issued
  address.
* CHK-EXT-PORT: each LSU and SI single beat leaves on PR-EXT once, with the
  issued address, AxSIZE, AxLEN 0, strobe and write data, and the port returns
  exactly one known reply beat (PR-EXT B or R) before the initiator's
  response. A fabric that drops the request, forwards it twice or answers
  before the port fails.
* CHK-EXT-SHIM: the first and last byte of the shim window give no PR-EXT
  capture for either initiator and direction, and each SI request shows exactly
  one PR-XEXT handshake at the issued address, so it passed the inbound filter
  and reached the window decode. Control: the first word above the shim gives a
  capture in the same leaf. The shim responses are logged only.
* CHK-EXT-SHIM-BYTE: after fuse sense, the LSU and then the SI write one byte
  to a seeded lane of the shim word, each between two LSU word reads of that
  word. The read after equals the read before with only that lane replaced by
  the written byte, and no access of the leg leaves on PR-EXT
  (``hw/sys/sep/doc/memory_map.adoc:164-169``: the shim window is forwarded
  unchanged to the SHIM). The written byte always differs from the byte it
  replaces, so the change is the positive probe. The two lanes differ, so the
  word after both legs is not the SHIM reset value. The response codes are
  logged only (``INFO-EXT-SHIM-BYTE-RESP``).
* CHK-EXT-SHIM-BURST: an SI INCR read burst and then an SI INCR write burst,
  AxSIZE 3 and seeded AxLEN 1 to 3, at the shim window base through the
  ``allow_burst`` entry (``doc/integrator/src/smu-sep.adoc:243-245``: SEP
  routes a burst on its first address, so its later beats go to the SHIM).
  Each burst shows one PR-XEXT handshake at the issued address (it passed the
  filter into the local crossbar) and no PR-EXT request or reply beat. The
  read returns AxLEN + 1 R beats, and the low word of beat 0 equals the shim
  word of the last LSU read. Beat 0 of the write carries the SHIM reset value
  (RDL ``EFUSE_BANK_INIT_TIME.init_time`` reset) in its low word and a drawn
  word in its high word (byte lanes 7:4, offset 4, which
  ``hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl`` leaves unmapped: one
  32-bit register at 0x0), WSTRB 0xFF. The later beats carry the inverse of
  both words with WSTRB 0xF0 (the SMN-inbound WSTRB hook of
  ``docs/SEP_TB_ARCH.adoc``), so their low word updates no register (AMBA AXI
  IHI 0022 A3.4.3, write strobes), whatever register a later beat reaches
  (``hw/sys/sep/doc/memory_map.adoc:100-103``). The LSU read before the write
  does not return the reset value. The LSU read after it returns the reset
  value, so beat 0 reached the register on its low lanes only. The W
  handshakes carry WSTRB 0xFF on beat 0 and 0xF0 on the later beats.
  The response codes and the later read beats are logged only
  (``INFO-EXT-SHIM-BURST-RESP``): the later beats go to the SHIM, and
  ``doc/integrator/src/smu-sep.adoc:243-246`` states their codes (SLVERR for an
  address that owns no SHIM register, no alias onto a live register) as a
  requirement on the adopter's SHIM, which is not OCAH RTL.
* CHK-EXT-SHIM-TERM: SI INCR bursts of AxSIZE 3 at the shim window base, a read
  and a write at a seeded AxLEN 4 to 254 and at AxLEN 255, terminate. Each
  burst shows one PR-XEXT handshake at the issued address and no PR-EXT
  request or reply beat (``hw/sys/sep/doc/memory_map.adoc:99-103``: the burst
  routes on its first address; ``:164-169``: the shim window is forwarded to
  the eFuse wrapper, not out the port). A read returns AxLEN + 1 R beats with
  RLAST on the last beat only, and a write returns exactly one B
  (``hw/sys/sep/doc/fabric.adoc:20-22``: an AXI4 fabric whose
  ``axi_to_axi_lite`` bridge splits a burst into single transactions; AMBA
  AXI IHI 0022 A3.4.1 and its write response channel: a read burst is
  AxLEN + 1 transfers with RLAST on the last, and a write burst gets one
  write response), each
  within ``SHIM_TERM_BOUND_NS``. A settle window after the response counts
  late extra beats. The response codes are logged only
  (``INFO-EXT-SHIM-TERM-RESP``): ``doc/integrator/src/smu-sep.adoc:234-237``
  states the codes of the later beats (SLVERR for an address that owns no SHIM
  register, no alias onto a live register) as a requirement on the adopter's
  SHIM, which is not OCAH RTL. No SEP text states the code of one 64-bit beat
  whose two 32-bit halves answer differently. The read data is not graded.
* CTRL-EXT-SHIM-TERM-ISSUE (key step): the ``m_axi`` port shows exactly one AR
  or AW handshake per burst with the shim base, the issued AxLEN and AxSIZE 3,
  and a write shows AxLEN + 1 W beats with WLAST on the last only, so the leaf
  issued one long burst and not several short ones.
* CHK-EXT-BURST: an SI INCR write burst (AxLEN 3) and read burst (AxLEN 7)
  through an entry with ``allow_burst`` 1 reach PR-XEXT and PR-EXT with the
  issued AxLEN, AxSIZE and write beats, and the port returns one B, or eight R
  beats with RLAST on the eighth, before the initiator response. With the entry disabled each burst answers DECERR on
  every beat with PR-XEXT and PR-EXT silent: the fabric DECERR, which the port
  did not give.
* CHK-EXT-RESP-CODE: the fabric passes every AXI response code from the port
  to the initiator unchanged (AMBA AXI IHI 0022, response signaling; the SEP
  External row is adopter-defined, and no SEP document remaps the code on this
  path). For each initiator (LSU, SI) and direction, three single beats carry
  OKAY, SLVERR and DECERR, in seeded order. Each beat passes CHK-EXT-PORT (one
  PR-EXT request and one port reply beat before the initiator response) and,
  for the SI, CHK-EXT-REACH. The initiator's BRESP or RRESP equals the drawn
  code, and an OKAY read returns the drawn port word on the issued byte lanes.
* CHK-EXT-PORT-ATTR: each LSU beat of the response-code leg leaves on PR-EXT
  with the AxPROT (0b001) and AxUSER (SEP's source ID, 0xF) the LSU issued
  (``hw/sys/sep/doc/cpu.adoc:83-84``, ``hw/sys/sep/doc/fabric.adoc:349-353``).
* CHK-EXT-PORT-STALL: twenty SI single-beat writes, two, four, six and eight on
  IDs 0 to 3, issued at once, with BREADY held at the SI master, then twenty such
  reads with RREADY held, each at its own word of the window above the shim. Every
  response arrives within the bound with the drawn port code; at the SI pins each
  ID gets as many B (R with RLAST) handshakes as it issued requests, so a
  response on the wrong ID changes a count; and
  every read returns the drawn port word (AMBA AXI IHI 0022, transaction ID
  and response signaling). PR-EXT shows one request at each issued address,
  twenty W beats for the writes and twenty port replies. Control
  (CTRL-EXT-PORT-STALL): the crossbar's ``sep_external`` target port
  (``xbar_sepext_*``) shows at least one cycle with AWVALID high and AWREADY
  low and one with WVALID high and WREADY low in the write half, and one with
  ARVALID high and ARREADY low in the read half, so the extension port cut was
  full. The cycles
  the crossbar held the port's B or R beat are logged only
  (``INFO-EXT-PORT-RESP-STALL``).
* CHK-EXT-LSU-QUEUE: an SI INCR read burst of 64 beats with RREADY held at the
  SI master, fifteen SI single reads on IDs 0 to 3 in round-robin order behind
  it, then four LSU
  reads on IDs 0 to 3, each at its own word of the window above the shim. After
  the release every read answers OKAY within the bound; each single and LSU
  read returns the drawn port word on its byte lanes and burst beat k the drawn
  word k mod 8; PR-EXT shows one AR at each issued address with its AxLEN.
  Control (CTRL-EXT-LSU-QUEUE): before the release the crossbar's SI input
  took every SI request or held AR READY low, the ``sep_external`` target port
  held an AR, and the crossbar's LSU port (``pr_lsu_xbar_*``) read AR READY 1
  before the LSU reads and 0 at the end of a 400-clock window after them, with
  no LSU read on PR-EXT and none complete at that point. The clocks to the drop
  and the low clocks are logged only (``INFO-EXT-LSU-QUEUE``).

Order: the leaf runs every leg twice with the same draws. Pass 1 runs with
the FCOV window closed, and every check grades it. Pass 2 runs the same legs
inside the owner window and is graded again. So each owned bin samples only
after the same leg already passed its checks in this run.

Run mode: no_cpu, ``lsu_stub_all_live``, real PROD fuse sense (the inbound filter
is active), ``+sep_ext_port_responder``. RAND-REP: the seed draws the middle
word, the AxSIZE of each single beat, the write data, the burst page offsets
and the port replies. For each initiator and direction the three single beats
carry OKAY, SLVERR and one seeded code, in seeded order, so each seed gives
both codes in both directions. The burst B code and the code and word of each
burst R beat are seeded. The seed also draws the lane and the byte change of
each shim byte write and the AxLEN of each shim burst, and then the AxLEN of
the seeded read and write termination bursts. A salted stream of its own
draws the high word of the shim write beats. The AxLEN 255 bursts run on
every seed. The initiators, directions, address classes and both shim legs
are fixed loops.

Port-stall leg: it runs once, after the response-code leg, through inbound
entry 0, on a salted stream of its own that draws the twenty word addresses, the
write data, the port code (OKAY or SLVERR) and the port word of each half.

LSU-queue leg: it runs once, after the port-stall leg, through inbound entry 0,
on a salted stream of its own that draws the burst base (512-byte aligned), the
single-read and LSU word addresses, the 4-byte lane of each LSU read and the
eight port words. The port code is OKAY.

Response-code leg: it runs once, after pass 2, with the owner window closed,
through inbound entry 0 enabled again, and disabled after the leg, also on a
failure. A second salted stream draws the order of the three codes, and the
address, AxSIZE, write data and read word of each beat. Its LSU beats carry the attributes the VeeR LSU drives: AxPROT 0b001,
SEP's source ID in AxUSER, AxREGION ``addr[31:28]``, AxQOS 0, AxLOCK 0, and
AxCACHE 0, or 0xF for AxSIZE 3, and a write carries SEP's source ID in WUSER.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import (
    ClockCycles,
    FallingEdge,
    ReadOnly,
    RisingEdge,
    SimTimeoutError,
    with_timeout,
)
from env.sep_axi_agent import SepAxiOp
from env.sep_fabric_common import (
    RESP_DECERR,
    RESP_NAME,
    RESP_OKAY,
    RESP_SLVERR,
    SEP_SOURCE_ID,
    lsu_attrs,
    lsu_kw,
)
from env.sep_fabric_tap import start_taps, stop_taps
from env.sep_fcov_gate import close_graded_window, fcov_present, open_graded_window
from env.sep_filter_model import FilterEntry
from env.sep_lcc_golden import LC_PROD, LCC_FEAT_CTRL, feat_ctrl_expected
from env.sep_ready_watch import SepReadyWatch, sample_level
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import AxiTimingProfile
from sep_base_test import sep_base_test
from sep_reg_meta import sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_resp_handshake, take_handshake
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank

TEST = "sep_fabric_extension_port_window_test"

AXI_BURST_INCR = 1

EXT_BASE = sym("SEP_EXTERNAL_REG_MAP_BASE_ADDR")
EXT_END = EXT_BASE + sym("SEP_EXTERNAL_REG_MAP_SIZE") - 1
EFUSE_SHIM_SIZE = sym("SEP_EXTERNAL_EFUSE_SHIM_CTRL_REG_MAP_SIZE")
SHIM_LAST = EXT_BASE + EFUSE_SHIM_SIZE - 1
FIRST_ABOVE_SHIM = EXT_BASE + EFUSE_SHIM_SIZE
LAST_WORD = EXT_END + 1 - 8
MID_LO, MID_HI = EXT_BASE + 8, EXT_END - 8
# Reset bytes of the shim register (EFUSE_BANK_INIT_TIME): byte 0 and byte 3.
_SHIM_RESET = sym("EFUSE_SHIM_CTRL_EFUSE_BANK_INIT_TIME_REG_DEFAULT")
SHIM_RESET_BYTE = {EXT_BASE: _SHIM_RESET & 0xFF, SHIM_LAST: (_SHIM_RESET >> 24) & 0xFF}
# One write beat of a shim burst: the SHIM reset value in the low word.
SHIM_RESET_BEAT = _SHIM_RESET & 0xFFFF_FFFF
# The high word of the shim write beats comes from a salted stream of its own, so the
# draws of _draw keep their values.
SHIM_HI_SALT = 0x5348_4C4E
WORD32 = 0xFFFF_FFFF
BURST_PAGE = EXT_BASE + 0x1000
PAGE = 0x1000
# SI requests are non-secure data accesses; the entry takes allow_ns = AxPROT[1].
SI_PROT = 0b010
# The VeeR LSU drives AxPROT 0b001 on every access (LSU row of the AxPROT table in
# hw/sys/sep/doc/cpu.adoc, anchor sep-cpu-axprot-table).
LSU_PROT = 0b001
BUS_BYTES = 8
WORD_MASK = (1 << 64) - 1
# The codes that the main legs draw for the bench responder.
PORT_CODES = (RESP_OKAY, RESP_SLVERR)
# Largest AxLEN of an INCR burst (AMBA AXI IHI 0022 A3.4.1). With AxSIZE 3 the
# burst spans 2 KiB from the shim base, inside one 4 KiB page.
SHIM_TERM_MAX_LEN = 255
# Bound of one termination burst: 512 AXI4-Lite beats behind the downsizer,
# under the 50 us VIP bound so the leaf names the check that failed.
SHIM_TERM_BOUND_NS = 30_000
# Clocks after a termination burst in which a late extra B or R beat is counted.
SHIM_TERM_SETTLE_CYCLES = 32
# WSTRB of the later beats of the shim write burst: byte lanes 7:4 only, so the
# low word of those beats updates no register (AMBA AXI IHI 0022 A3.4.3).
SHIM_LATER_STRB = 0xF0
# Clocks that the later-beat strobe drive waits for the last W handshake.
SHIM_STRB_BOUND_CYCLES = 2000
# The response-code leg: every code on B and R, drawn on a salted stream of its own.
RESP_LEG_CODES = (RESP_OKAY, RESP_SLVERR, RESP_DECERR)
RESP_LEG_SALT = 0x4558_5243
# The port-stall leg: SI requests on STALL_IDS IDs, more than the inbound ID
# remapper keeps in flight (four IDs of four transactions), B or R held at the
# SI master, so the extension port cut fills (sep.sv u_sep_external_cut). Each
# ID carries a different number of requests, so a response on the wrong ID
# changes the per-ID response count.
STALL_ID_COUNTS = (2, 4, 6, 8)
STALL_IDS = len(STALL_ID_COUNTS)
STALL_N = sum(STALL_ID_COUNTS)
STALL_HOLD = 64
STALL_SALT = 0x5354_4C4C
# Bound of one port-stall access, in clocks on top of the held responses.
STALL_BOUND_CYCLES = 2000
# The LSU-queue leg: an SI INCR read burst of QUEUE_BURST_LEN + 1 beats on ID 0
# with RREADY held at the SI master keeps the bench responder busy, and SI
# single reads, QUEUE_SI_COUNTS on IDs 0 to 3 in round-robin order, queue
# behind it in the crossbar. The crossbar's SI demultiplexer takes no AR while
# any ID has four in flight (MaxMstTrans), so the order sets how many singles
# pass it. Then QUEUE_LSU_N LSU reads on IDs 0 to 3 queue at the crossbar's
# LSU port, held QUEUE_HOLD clocks before the release.
QUEUE_BURST_LEN = 63
QUEUE_BURST_BYTES = (QUEUE_BURST_LEN + 1) * BUS_BYTES
QUEUE_SI_COUNTS = (3, 4, 4, 4)
QUEUE_SI_N = 1 + sum(QUEUE_SI_COUNTS)
QUEUE_LSU_N = 4
QUEUE_SALT = 0x4C53_5551
QUEUE_HOLD = 400
# Bound of each wait of the LSU-queue leg, in clocks.
QUEUE_BOUND_CYCLES = 8000

# Pinned PROD image: DBG_1 bit 0 clear in both disable vectors, SEC_DIS 0.
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0E
_SYS_DIS = 0x00FF_00FF_00FF_00FE
_MAX_SENSE_CYCLES = 20_000


class _Csr(SepAxiRegDriver):
    _DRIVER_TAG = "EXTWIN"


async def _watch_si_issue(op: SepAxiOp, rec: dict) -> None:
    """Record the SI request handshakes of ``op`` at the ``m_axi`` port until cancelled.

    ``rec["ax"]`` takes (addr, len, size) per AR or AW handshake, and for a
    write ``rec["w_last"]`` takes WLAST per W handshake.
    """
    top = cocotb.top
    ch = "aw" if op is SepAxiOp.WRITE else "ar"
    sig = {n: getattr(top, f"m_axi_{ch}{n}") for n in ("valid", "ready", "addr", "len", "size")}
    while True:
        await RisingEdge(top.clk_i)
        await ReadOnly()
        if sig["valid"].value == 1 and sig["ready"].value == 1:
            rec["ax"].append(tuple(int(sig[n].value) for n in ("addr", "len", "size")))
        if op is SepAxiOp.WRITE and top.m_axi_wvalid.value == 1 and top.m_axi_wready.value == 1:
            rec["w_last"].append(int(top.m_axi_wlast.value))


async def _drive_later_strb(strb: int, seen: list[int]) -> None:
    """Drive ``m_axi_wstrb`` to ``strb`` on every W beat after the first of the next burst.

    The drive starts at each falling edge of ``clk_i`` with WVALID high, after the
    VIP drive on the rising edge, and holds until the W handshake (SEP_TB_ARCH,
    SMN-inbound WSTRB). ``seen`` takes the WSTRB of each W handshake. The drive
    ends at the WLAST handshake or after SHIM_STRB_BOUND_CYCLES clocks.
    """
    top = cocotb.top
    for _ in range(SHIM_STRB_BOUND_CYCLES):
        await FallingEdge(top.clk_i)
        if top.m_axi_wvalid.value != 1:
            continue
        if seen:
            top.m_axi_wstrb.value = strb
        await ReadOnly()
        if top.m_axi_wready.value == 1:
            seen.append(int(top.m_axi_wstrb.value))
            if top.m_axi_wlast.value == 1:
                return


class _SepExtStall:
    """Cycles with VALID high and READY low on each channel of the local crossbar's
    ``sep_external`` target port (``xbar_sepext_*``), until stopped.

    A cycle on which a valid or ready resolves to X or Z counts in ``unknown``.
    """

    _CH = ("aw", "w", "ar", "r", "b")

    def __init__(self) -> None:
        top = cocotb.top
        self._s = {
            ch: (getattr(top, f"xbar_sepext_{ch}valid_o"), getattr(top, f"xbar_sepext_{ch}ready_o"))
            for ch in self._CH
        }
        self.stall = dict.fromkeys(self._CH, 0)
        self.unknown = 0
        self._task = cocotb.start_soon(self._run())

    async def _run(self) -> None:
        clk = cocotb.top.clk_i
        while True:
            await RisingEdge(clk)
            await ReadOnly()
            for ch, (v, r) in self._s.items():
                if not (v.value.is_resolvable and r.value.is_resolvable):
                    self.unknown += 1
                elif int(v.value) == 1 and int(r.value) == 0:
                    self.stall[ch] += 1

    def stop(self) -> None:
        self._task.cancel()


def _rr_ids(counts: tuple[int, ...]) -> list[int]:
    """AxID of each request, ``counts[k]`` on ID k: round robin over the IDs with requests left."""
    left = list(counts)
    ids = []
    while len(ids) < sum(counts):
        for k in range(len(counts)):
            if left[k]:
                ids.append(k)
                left[k] -= 1
    return ids


class _SepSiResp:
    """ID and response code of every SI B handshake, or R handshake with RLAST, on
    the ``m_axi_*`` port, until stopped. A handshake whose ID or code resolves to X
    or Z counts in ``unknown``.
    """

    def __init__(self, ch: str) -> None:
        top = cocotb.top
        self._v = getattr(top, f"m_axi_{ch}valid")
        self._r = getattr(top, f"m_axi_{ch}ready")
        self._id = getattr(top, f"m_axi_{ch}id")
        self._resp = getattr(top, f"m_axi_{ch}resp")
        self._last = top.m_axi_rlast if ch == "r" else None
        self.beats: list[tuple[int, int]] = []
        self.unknown = 0
        self._task = cocotb.start_soon(self._run())

    async def _run(self) -> None:
        clk = cocotb.top.clk_i
        while True:
            await RisingEdge(clk)
            await ReadOnly()
            if self._v.value != 1 or self._r.value != 1:
                continue
            if self._last is not None and self._last.value != 1:
                continue
            if not (self._id.value.is_resolvable and self._resp.value.is_resolvable):
                self.unknown += 1
                continue
            self.beats.append((int(self._id.value), int(self._resp.value)))

    def stop(self) -> None:
        self._task.cancel()


def _lsu_shape(addr: int, size: int, write: bool = False) -> dict:
    """AxPROT and AxUSER of a VeeR LSU access at ``addr`` (AxPROT from ``hw/sys/sep/doc/cpu.adoc``,
    cited at ``LSU_PROT``); the other attributes come from ``lsu_attrs``.
    """
    return {"prot": LSU_PROT, "user": SEP_SOURCE_ID, "attrs": lsu_attrs(addr, size, write=write)}


def _hexo(v: int | None) -> str:
    return "None" if v is None else f"0x{v:x}"


def _strb(addr: int, size: int) -> int:
    n = 1 << size
    return ((1 << n) - 1) << (addr % BUS_BYTES)


def _lane_data(addr: int, size: int, data: int) -> int:
    """The issued write data placed on its byte lanes of the 64-bit bus."""
    return (data & ((1 << (8 << size)) - 1)) << (8 * (addr % BUS_BYTES))


def _lane_word(addr: int, size: int, word: int) -> int:
    """The bytes of a 64-bit read beat that a read of ``size`` at ``addr`` returns."""
    return (word >> (8 * (addr % BUS_BYTES))) & ((1 << (8 << size)) - 1)


def _program(op: SepAxiOp, codes: tuple[int, ...], words: tuple[int, ...] = ()) -> None:
    """Set the reply of the bench responder for the next access of ``op``.

    A write takes ``codes[0]`` as its B code. R beat k of a read takes
    ``codes[k]`` and ``words[k]``.
    """
    top = cocotb.top
    if op is SepAxiOp.WRITE:
        top.ext_port_rsp_bresp_i.value = codes[0]
        return
    top.ext_port_rsp_rresp_i.value = sum(c << (2 * k) for k, c in enumerate(codes))
    top.ext_port_rsp_rdata_i.value = sum(w << (64 * k) for k, w in enumerate(words))


@pyuvm.test()
class sep_fabric_extension_port_window_test(sep_base_test):
    """LSU and SI reach the extension window; the shim window stays off the port."""

    required_evidence = (
        "CHK-EXT-REPLY",
        "CHK-EXT-REACH",
        "CHK-EXT-PORT",
        "CHK-EXT-PORT-ATTR",
        "CHK-EXT-SHIM",
        "CHK-EXT-BURST",
        "CHK-EXT-SHIM-BYTE",
        "CHK-EXT-SHIM-BURST",
        "CHK-EXT-SHIM-TERM",
        "CHK-EXT-RESP-CODE",
        "CHK-EXT-PORT-STALL",
        "CHK-EXT-LSU-QUEUE",
    )

    async def _access(
        self,
        init: str,
        op: SepAxiOp,
        addr: int,
        size: int,
        *,
        data: int = 0,
        nbeats: int = 1,
        lsu_shape: bool = False,
    ) -> SepAxiAccessSeq:
        # The caller grades the response code of every access.
        kw: dict = {"prot": SI_PROT if init == "SI" else None}
        if lsu_shape and init == "LSU":
            kw.update(_lsu_shape(addr, size, op is SepAxiOp.WRITE))
        if op is SepAxiOp.READ:
            kw["allow_ungraded_read_resp"] = True
        else:
            kw["allow_unverified_write_resp"] = True
        if nbeats > 1:
            kw["burst"] = AXI_BURST_INCR
        seq = SepAxiAccessSeq(
            f"extwin_{init.lower()}_{op.value}",
            op=op,
            addr=addr,
            wdata=data,
            length=(1 << size) * nbeats,
            size=size,
            **kw,
        )
        if init == "SI":
            await self.start_ext_seq(seq)
            return seq
        # The s_axi monitor fails an unannounced DECERR beat. Each probe
        # announces one and returns the credit when its beat carries another
        # code, so the caller's check reports a wrong code.
        self.env.axi_monitor.arm_expected_decerr(1)
        await self.start_seq(seq)
        if seq.resp_code != RESP_DECERR:
            self.env.axi_monitor.release_expected_decerr(1)
        return seq

    async def _timed(self, init: str, op: SepAxiOp, *args, **kw) -> tuple[SepAxiAccessSeq, int]:
        """One access and the time its initiator port accepted the B or the last R beat."""
        ch = "b" if op is SepAxiOp.WRITE else "r"
        prefix = "m_axi" if init == "SI" else "s_axi"
        hs = cocotb.start_soon(capture_resp_handshake(ch, prefix=prefix))
        seq = await self._access(init, op, *args, **kw)
        t = take_handshake(hs)
        assert t is not None, (
            f"CHK-EXT-PORT FAIL: init={init} dir={ch}: no response handshake seen on {prefix}"
        )
        return seq, t

    def _mark(self) -> dict[str, int]:
        return {n: t.mark() for n, t in self.taps.items()}

    def _since(self, m: dict[str, int], tap: str, ch: str | None = None):
        return self.taps[tap].since(m[tap], ch)

    async def _single(
        self,
        init: str,
        op: SepAxiOp,
        cls: str,
        addr: int,
        size: int,
        data: int,
        code: int,
        word: int,
        lsu_shape: bool = False,
    ) -> dict:
        _program(op, (code,), (word,))
        m = self._mark()
        seq, t_init = await self._timed(init, op, addr, size, data=data, lsu_shape=lsu_shape)
        ch = "aw" if op is SepAxiOp.WRITE else "ar"
        return {
            "init": init,
            "op": op,
            "cls": cls,
            "addr": addr,
            "size": size,
            "data": data,
            "code": code,
            "word": word,
            "resp": seq.resp_code,
            "rdata": seq.rdata,
            "resp_list": seq.resp_list,
            "xext": [b.addr for b in self._since(m, "PR-XEXT", ch)],
            "ext": self._since(m, "PR-EXT", ch),
            "ext_w": self._since(m, "PR-EXT", "w"),
            "ext_all": self._since(m, "PR-EXT"),
            "reply": self._since(m, "PR-EXT-RSP", "b" if op is SepAxiOp.WRITE else "r"),
            "t_init": t_init,
        }

    def _check_reply(self, c: dict) -> None:
        d = "W" if c["op"] is SepAxiOp.WRITE else "R"
        tag = f"init={c['init']} dir={d} class={c['cls']} issued=0x{c['addr']:08x}"
        assert c["resp"] == c["code"], (
            f"CHK-EXT-REPLY FAIL: {tag} init_resp={RESP_NAME.get(c['resp'], c['resp'])}, "
            f"expected {RESP_NAME[c['code']]}, the seeded port reply"
        )
        want = "na"
        got = "na"
        if c["op"] is SepAxiOp.READ:
            exp = _lane_word(c["addr"], c["size"], c["word"])
            assert c["rdata"] == exp, (
                f"CHK-EXT-REPLY FAIL: {tag} size={c['size']} init_rdata=0x{c['rdata']:x}, "
                f"expected 0x{exp:x}, the seeded port word 0x{c['word']:016x} on the issued lanes"
            )
            want, got = f"0x{exp:x}", f"0x{c['rdata']:x}"
        self.logger.info(
            "CHK-EXT-REPLY PASS: init=%s dir=%s class=%s issued=0x%08X size=%d port_reply=%s "
            "init_resp=%s want_rdata=%s init_rdata=%s",
            c["init"],
            d,
            c["cls"],
            c["addr"],
            c["size"],
            RESP_NAME[c["code"]],
            RESP_NAME.get(c["resp"], c["resp"]),
            want,
            got,
        )

    def _check_lsu_attr(self, c: dict) -> None:
        """CHK-EXT-PORT-ATTR: an LSU request leaves on PR-EXT with the AxPROT and AxUSER it
        carried, LSU_PROT and SEP_SOURCE_ID (``hw/sys/sep/doc/cpu.adoc:83-84``,
        ``hw/sys/sep/doc/fabric.adoc:349-353``)."""
        d = "W" if c["op"] is SepAxiOp.WRITE else "R"
        b = c["ext"][0]
        prot, user = b.fields.get("prot"), b.fields.get("user")
        line = (
            f"init=LSU dir={d} issued=0x{c['addr']:08x} issued_prot=0x{LSU_PROT:x} "
            f"port_prot={_hexo(prot)} issued_user=0x{SEP_SOURCE_ID:x} port_user={_hexo(user)}"
        )
        assert prot == LSU_PROT and user == SEP_SOURCE_ID, f"CHK-EXT-PORT-ATTR FAIL: {line}"
        self.logger.info("CHK-EXT-PORT-ATTR PASS: %s", line)

    def _check_port(self, c: dict) -> None:
        d = "W" if c["op"] is SepAxiOp.WRITE else "R"
        tag = f"init={c['init']} dir={d} class={c['cls']} issued=0x{c['addr']:08x}"
        assert len(c["ext"]) == 1, (
            f"CHK-EXT-PORT FAIL: {tag} PR-EXT {d} captures={len(c['ext'])}, expected 1: "
            + "; ".join(b.fmt() for b in c["ext_all"])
        )
        b = c["ext"][0]
        assert not b.has_unknown(), f"CHK-EXT-PORT FAIL: {tag} X/Z on PR-EXT: {b.fmt()}"
        assert b.addr == c["addr"] and b.size == c["size"] and b.len == 0, (
            f"CHK-EXT-PORT FAIL: {tag} PR-EXT {b.fmt()}; expected addr=0x{c['addr']:x} "
            f"size={c['size']} len=0"
        )
        # Exactly one reply beat on the port, before the initiator's response.
        # The beat's code and word are the bench responder's own output, so
        # that comparison is a bench control (CTRL-EXT-RSP-DRIVE), not a DUT check.
        rep = c["reply"]
        assert len(rep) == 1, (
            f"CHK-EXT-PORT FAIL: {tag} PR-EXT reply beats={len(rep)}, expected 1: "
            + "; ".join(r.fmt() for r in rep)
        )
        r = rep[0]
        want_word = c["word"] if c["op"] is SepAxiOp.READ else None
        assert not r.has_unknown() and r.t_ps < c["t_init"], (
            f"CHK-EXT-PORT FAIL: {tag} port reply {r.fmt()} t_port={r.t_ps}ps "
            f"t_init={c['t_init']}ps; expected one known reply beat before the initiator response"
        )
        assert r.resp == c["code"] and (want_word is None or r.data == want_word), (
            f"CTRL-EXT-RSP-DRIVE FAIL: {tag} port reply {r.fmt()}; the responder was set to "
            f"resp={RESP_NAME[c['code']]}" + ("" if want_word is None else f" data=0x{want_word:x}")
        )
        self.logger.info(
            "CTRL-EXT-RSP-DRIVE seen: %s code_set=%s code_seen=%s data_set=%s data_seen=%s",
            tag,
            RESP_NAME[c["code"]],
            RESP_NAME.get(r.resp, r.resp),
            "na" if want_word is None else f"0x{want_word:016x}",
            "na" if want_word is None else f"0x{r.data:016x}",
        )
        strb = _strb(c["addr"], c["size"])
        data_ok = "na"
        seen_strb = "na"
        if c["op"] is SepAxiOp.WRITE:
            assert len(c["ext_w"]) == 1, (
                f"CHK-EXT-PORT FAIL: {tag} PR-EXT W beats={len(c['ext_w'])}, expected 1"
            )
            w = c["ext_w"][0]
            assert not w.has_unknown(), f"CHK-EXT-PORT FAIL: {tag} X/Z on PR-EXT W: {w.fmt()}"
            lanes = 0
            for i in range(BUS_BYTES):
                if (strb >> i) & 1:
                    lanes |= 0xFF << (8 * i)
            want = _lane_data(c["addr"], c["size"], c["data"])
            ok = w.strb == strb and (w.data & lanes) == want and w.last == 1
            assert ok, (
                f"CHK-EXT-PORT FAIL: {tag} PR-EXT W strb=0x{w.strb:02x} data=0x{w.data:016x} "
                f"last={w.last}; expected strb=0x{strb:02x} data_on_lanes=0x{want:016x} last=1"
            )
            data_ok = str(int(ok))
            seen_strb = f"0x{w.strb:02x}"
        self.logger.info(
            "CHK-EXT-PORT PASS: init=%s dir=%s issued=0x%08X seen=0x%08X size=%d len=0 strb=%s "
            "data_ok=%s port_resp=%s port_rdata=%s t_port=%dps t_init=%dps",
            c["init"],
            d,
            c["addr"],
            b.addr,
            b.size,
            seen_strb,
            data_ok,
            RESP_NAME.get(r.resp, r.resp),
            "na" if want_word is None else f"0x{r.data:016x}",
            r.t_ps,
            c["t_init"],
        )

    def _check_reach(self, c: dict) -> None:
        d = "W" if c["op"] is SepAxiOp.WRITE else "R"
        tag = f"dir={d} class={c['cls']} issued=0x{c['addr']:08x}"
        assert c["xext"] == [c["addr"]], (
            f"CHK-EXT-REACH FAIL: {tag} PR-XEXT {d} handshakes "
            f"{[('X' if a is None else hex(a)) for a in c['xext']]}, expected exactly [0x{c['addr']:x}]"
        )
        self.logger.info(
            "CHK-EXT-REACH PASS: dir=%s class=%s issued=0x%08X xbar_seen=0x%08X",
            d,
            c["cls"],
            c["addr"],
            c["xext"][0],
        )

    async def _bring_up(self) -> None:
        image = self.select_efuse_image(
            lc_raw=LC_PROD, fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS}
        )
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        golden = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, sec_dis=0)
        feat = await self.csr._rd(LCC_FEAT_CTRL) | (await self.csr._rd(LCC_FEAT_CTRL + 4) << 32)
        self.logger.info(
            "CTRL-EXT-FILTER-ACTIVE LOG: feat_ctrl=0x%016x golden=0x%016x sep_dbg=%d fcov=%d",
            feat,
            golden,
            feat & 1,
            int(fcov_present()),
        )
        assert feat == golden and (golden & 1) == 0, (
            f"CTRL-EXT-FILTER-ACTIVE FAIL: feat_ctrl=0x{feat:016x} golden=0x{golden:016x}; "
            "the bring-up does not leave the inbound filter active"
        )

    def _check_responder(self) -> None:
        on = self.rd_known(cocotb.top.ext_port_rsp_on_o)
        self.logger.info("CTRL-EXT-RESPONDER LOG: on=%d", on)
        assert on == 1, (
            "CTRL-EXT-RESPONDER FAIL: the bench responder of the extension port is off; the "
            "leaf runs with +sep_ext_port_responder"
        )

    async def _bounded(self, chk: str, what: str, coro):
        """Await one access of a shim leg; a missing response is a FAIL of ``chk``."""
        try:
            return await coro
        except AssertionError:
            raise
        except Exception as exc:
            raise AssertionError(
                f"{chk} FAIL: {what}: no response within the bound ({exc})"
            ) from exc

    def _ext_silent_since(self, m: dict[str, int]) -> tuple[list, list]:
        return self._since(m, "PR-EXT"), self._since(m, "PR-EXT-RSP")

    async def _shim_byte_leg(self, init: str, lane: int, delta: int) -> dict:
        """LSU word read, one-byte write by ``init`` at ``lane``, LSU word read."""
        tag = f"init={init} lane={lane}"
        m = self._mark()
        pre = await self._bounded(
            "CHK-EXT-SHIM-BYTE",
            f"{tag} read before",
            self._access("LSU", SepAxiOp.READ, EXT_BASE, 2),
        )
        pre_word = pre.rdata & WORD32
        byte = ((pre_word >> (8 * lane)) & 0xFF) ^ delta
        wr = await self._bounded(
            "CHK-EXT-SHIM-BYTE",
            f"{tag} byte write",
            self._access(init, SepAxiOp.WRITE, EXT_BASE + lane, 0, data=byte),
        )
        post = await self._bounded(
            "CHK-EXT-SHIM-BYTE",
            f"{tag} read after",
            self._access("LSU", SepAxiOp.READ, EXT_BASE, 2),
        )
        ext, ext_rsp = self._ext_silent_since(m)
        c = {
            "init": init,
            "lane": lane,
            "byte": byte,
            "pre": pre_word,
            "post": post.rdata & WORD32,
            "ext": ext,
            "ext_rsp": ext_rsp,
        }
        # No spec states the SHIM response code of an owned register.
        self.logger.info(
            "INFO-EXT-SHIM-BYTE-RESP: init=%s lane=%d pre_resp=%s wr_resp=%s post_resp=%s",
            init,
            lane,
            RESP_NAME.get(pre.resp_code, pre.resp_code),
            RESP_NAME.get(wr.resp_code, wr.resp_code),
            RESP_NAME.get(post.resp_code, post.resp_code),
        )
        return c

    def _check_shim_byte(self, c: dict) -> None:
        lane = c["lane"]
        tag = f"init={c['init']} lane={lane}"
        old_byte = (c["pre"] >> (8 * lane)) & 0xFF
        assert not c["ext"] and not c["ext_rsp"], (
            f"CHK-EXT-SHIM-BYTE FAIL: {tag} shim leg left on PR-EXT: "
            + "; ".join(b.fmt() for b in c["ext"] + c["ext_rsp"])
        )
        # memory_map.adoc:164-169: the shim window is forwarded unchanged, so
        # only the written lane changes and it takes the written byte.
        want = (c["pre"] & ~(0xFF << (8 * lane)) & WORD32) | (c["byte"] << (8 * lane))
        assert c["byte"] != old_byte and c["post"] == want, (
            f"CHK-EXT-SHIM-BYTE FAIL: {tag} before=0x{c['pre']:08x} wrote=0x{c['byte']:02x} "
            f"after=0x{c['post']:08x}, expected 0x{want:08x} (only lane {lane} changed)"
        )
        self.logger.info(
            "CHK-EXT-SHIM-BYTE PASS: init=%s lane=%d before=0x%08x old_byte=0x%02x "
            "wrote=0x%02x want=0x%08x after=0x%08x ext_seen=%d",
            c["init"],
            lane,
            c["pre"],
            old_byte,
            c["byte"],
            want,
            c["post"],
            len(c["ext"]) + len(c["ext_rsp"]),
        )

    async def _shim_burst(
        self,
        op: SepAxiOp,
        addr: int,
        axlen: int,
        data: int = 0,
        later_strb: int | None = None,
    ) -> dict:
        """One SI INCR burst of AxSIZE 3 at ``addr``; the write adds the LSU read after.

        With ``later_strb``, every W beat after the first carries that WSTRB.
        """
        d = "W" if op is SepAxiOp.WRITE else "R"
        m = self._mark()
        if op is SepAxiOp.READ:
            self.env.ext_axi_monitor.start_beat_capture()
        strbs: list[int] = []
        drive = None
        if later_strb is not None:
            drive = cocotb.start_soon(_drive_later_strb(later_strb, strbs))
        seq = await self._bounded(
            "CHK-EXT-SHIM-BURST",
            f"dir={d} len={axlen}",
            self._access("SI", op, addr, 3, data=data, nbeats=axlen + 1),
        )
        if drive is not None:
            await drive
        beats = self.env.ext_axi_monitor.take_beat_capture() if op is SepAxiOp.READ else []
        ext, ext_rsp = self._ext_silent_since(m)
        c = {
            "op": op,
            "addr": addr,
            "len": axlen,
            "resp": seq.resp_code,
            "rdata": seq.rdata,
            "beats": beats,
            "data": data,
            "xext": [b.addr for b in self._since(m, "PR-XEXT", "aw" if d == "W" else "ar")],
            "xext_all": self._since(m, "PR-XEXT"),
            "ext": ext,
            "ext_rsp": ext_rsp,
            "strbs": strbs,
        }
        if op is SepAxiOp.WRITE:
            after = await self._bounded(
                "CHK-EXT-SHIM-BURST",
                "dir=W read after",
                self._access("LSU", SepAxiOp.READ, EXT_BASE, 2),
            )
            c["after"] = after.rdata & WORD32
        # The later beats go to the SHIM; smu-sep.adoc:243-246 states their
        # codes as a requirement on the adopter's SHIM, so they are logged.
        later = []
        if op is SepAxiOp.READ:
            later = [(seq.rdata >> (64 * k)) & WORD_MASK for k in range(1, axlen + 1)]
        self.logger.info(
            "INFO-EXT-SHIM-BURST-RESP: dir=%s len=%d init_resp=%s beats=%s later_words=%s",
            d,
            axlen,
            RESP_NAME.get(seq.resp_code, seq.resp_code),
            ",".join(RESP_NAME.get(r, str(r)) for r in beats) if beats else "na",
            ",".join(f"0x{w:016x}" for w in later) if later else "na",
        )
        return c

    def _check_shim_burst_common(self, c: dict, chk: str = "CHK-EXT-SHIM-BURST") -> str:
        d = "W" if c["op"] is SepAxiOp.WRITE else "R"
        tag = f"dir={d} len={c['len']} issued=0x{c['addr']:08x}"
        assert not c["ext"] and not c["ext_rsp"], (
            f"{chk} FAIL: {tag} burst left on PR-EXT: "
            + "; ".join(b.fmt() for b in c["ext"] + c["ext_rsp"])
        )
        assert c["xext"] == [c["addr"]] and len(c["xext_all"]) == 1, (
            f"{chk} FAIL: {tag} PR-XEXT "
            f"{[('X' if a is None else hex(a)) for a in c['xext']]} "
            f"(all channels {len(c['xext_all'])}), expected exactly [0x{c['addr']:x}]"
        )
        return tag

    def _check_shim_burst_rd(self, c: dict, word: int) -> None:
        tag = self._check_shim_burst_common(c)
        # An AXI4 read burst returns AxLEN + 1 R beats (hw/sys/sep/doc/fabric.adoc:20,
        # AXI4 fabric). Beat 0 is the first address, the shim register itself.
        got = c["rdata"] & WORD32
        assert len(c["beats"]) == c["len"] + 1 and got == word, (
            f"CHK-EXT-SHIM-BURST FAIL: {tag} R beats={len(c['beats'])} beat0_lo=0x{got:08x}; "
            f"expected {c['len'] + 1} beats and beat0_lo=0x{word:08x}, the shim word of the "
            "last LSU read"
        )
        self.logger.info(
            "CHK-EXT-SHIM-BURST PASS: dir=R len=%d xbar_seen=0x%08X ext_seen=0 beats=%d "
            "want_beat0_lo=0x%08x beat0_lo=0x%08x",
            c["len"],
            c["xext"][0],
            len(c["beats"]),
            word,
            got,
        )

    def _check_shim_burst_wr(self, c: dict, before: int) -> None:
        tag = self._check_shim_burst_common(c)
        # Beat 0 writes the RDL reset of init_time on its low lanes; its high word
        # (offset 4) is unmapped. The later beats carry WSTRB 0xF0, so their low
        # word, the inverse of the reset value, updates no register (IHI 0022
        # A3.4.3). The word after is the reset value only when beat 0 landed,
        # whatever register a later beat reaches.
        hi0 = (c["data"] >> 32) & WORD32
        hi_later = (c["data"] >> 96) & WORD32
        want_strbs = [0xFF] + [SHIM_LATER_STRB] * c["len"]
        assert c["strbs"] == want_strbs, (
            f"CHK-EXT-SHIM-BURST FAIL: {tag} W strobes "
            f"{[f'0x{s:02x}' for s in c['strbs']]}; expected "
            f"{[f'0x{s:02x}' for s in want_strbs]}"
        )
        assert before != SHIM_RESET_BEAT and c["after"] == SHIM_RESET_BEAT, (
            f"CHK-EXT-SHIM-BURST FAIL: {tag} shim word before=0x{before:08x} "
            f"after=0x{c['after']:08x} beat0_hi=0x{hi0:08x} later_hi=0x{hi_later:08x}; "
            f"expected before != 0x{SHIM_RESET_BEAT:08x} (the SHIM reset value) and "
            "after = it"
        )
        self.logger.info(
            "CHK-EXT-SHIM-BURST PASS: dir=W len=%d xbar_seen=0x%08X ext_seen=0 "
            "before=0x%08x want_after=0x%08x after=0x%08x beat0_hi=0x%08x wstrb=%s",
            c["len"],
            c["xext"][0],
            before,
            SHIM_RESET_BEAT,
            c["after"],
            hi0,
            ",".join(f"0x{s:02x}" for s in c["strbs"]),
        )

    async def _shim_term_burst(self, op: SepAxiOp, axlen: int) -> dict:
        """One SI INCR burst of AxSIZE 3 and ``axlen`` at the shim base, with its settle window."""
        d = "W" if op is SepAxiOp.WRITE else "R"
        mon = self.env.ext_axi_monitor
        issue: dict = {"ax": [], "w_last": []}
        watch = cocotb.start_soon(_watch_si_issue(op, issue))
        b_before = mon.b_resps
        m = self._mark()
        mon.start_beat_capture()
        data = 0
        if op is SepAxiOp.WRITE:
            # Every beat carries the SHIM reset value in its low word. The shim word
            # after the burst is not graded: a later beat may reach another register.
            data = sum(SHIM_RESET_BEAT << (64 * k) for k in range(axlen + 1))
        bound = SHIM_TERM_BOUND_NS
        try:
            seq = await with_timeout(
                self._access("SI", op, EXT_BASE, 3, data=data, nbeats=axlen + 1), bound, "ns"
            )
        except SimTimeoutError as exc:
            take_handshake(watch)
            raise AssertionError(
                f"CHK-EXT-SHIM-TERM FAIL: dir={d} len={axlen}: no response within {bound} ns"
            ) from exc
        except Exception as exc:
            take_handshake(watch)
            raise AssertionError(
                f"CHK-EXT-SHIM-TERM FAIL: dir={d} len={axlen}: the access raised "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        await ClockCycles(cocotb.top.clk_i, SHIM_TERM_SETTLE_CYCLES)
        beats = mon.take_beat_capture()
        lasts = [last for _code, _rid, last in mon.last_beat_detail]
        take_handshake(watch)
        ext, ext_rsp = self._ext_silent_since(m)
        c = {
            "op": op,
            "addr": EXT_BASE,
            "len": axlen,
            "bound": bound,
            "ax": issue["ax"],
            "w_last": issue["w_last"],
            "beats": beats,
            "lasts": lasts,
            "b_seen": mon.b_resps - b_before,
            "xext": [b.addr for b in self._since(m, "PR-XEXT", "aw" if d == "W" else "ar")],
            "xext_all": self._since(m, "PR-XEXT"),
            "ext": ext,
            "ext_rsp": ext_rsp,
        }
        # smu-sep.adoc:243-246 states the codes of the later beats as a
        # requirement on the adopter's SHIM, so they are logged.
        tally = {}
        for code in beats:
            name = RESP_NAME.get(code, str(code))
            tally[name] = tally.get(name, 0) + 1
        self.logger.info(
            "INFO-EXT-SHIM-TERM-RESP: dir=%s len=%d init_resp=%s r_beat_codes=%s",
            d,
            axlen,
            RESP_NAME.get(seq.resp_code, seq.resp_code),
            ",".join(f"{k}:{v}" for k, v in sorted(tally.items())) if tally else "na",
        )
        return c

    def _check_shim_term(self, c: dict) -> None:
        d = "W" if c["op"] is SepAxiOp.WRITE else "R"
        n = c["len"]
        # Key step: one burst of the issued shape left the bench master.
        want_len = n
        want_ax = [(EXT_BASE, want_len, 3)]
        n_w = n
        want_w = [0] * n_w + [1] if d == "W" else []
        assert c["ax"] == want_ax and c["w_last"] == want_w, (
            f"CTRL-EXT-SHIM-TERM-ISSUE FAIL: dir={d} len={n} m_axi handshakes "
            f"{[(hex(a), ln, sz) for a, ln, sz in c['ax']]} w_beats={len(c['w_last'])} "
            f"wlast_at={[i + 1 for i, v in enumerate(c['w_last']) if v]}; expected "
            f"[(0x{EXT_BASE:x}, {want_len}, 3)]"
            + (f" and {n_w + 1} W beats, WLAST on the last" if want_w else "")
        )
        self.logger.info(
            "CTRL-EXT-SHIM-TERM-ISSUE PASS: dir=%s addr=0x%08x issued_len=%d size=3 w_beats=%s",
            d,
            c["ax"][0][0],
            c["ax"][0][1],
            len(c["w_last"]) if d == "W" else "na",
        )
        # memory_map.adoc:97-101 and :164-169: the burst routes on its first
        # address to the eFuse wrapper and never leaves on the extension port.
        want_ext = 0
        seen_ext = len(c["ext"]) + len(c["ext_rsp"])
        assert seen_ext == want_ext, (
            f"CHK-EXT-SHIM-TERM FAIL: dir={d} len={n} PR-EXT captures={seen_ext}, expected "
            f"{want_ext}: " + "; ".join(b.fmt() for b in c["ext"] + c["ext_rsp"])
        )
        tag = self._check_shim_burst_common(c, "CHK-EXT-SHIM-TERM")
        # fabric.adoc:20-22 (AXI4 fabric, the bridge splits a burst into single
        # transactions) and AMBA AXI IHI 0022 (A3.4.1; one write response per
        # burst): a read ends with AxLEN + 1 R beats, RLAST on the last only; a
        # write ends with one B.
        if d == "R":
            want_beats = n + 1
            last_at = want_beats
            want_lasts = [int(i + 1 == last_at) for i in range(want_beats)]
            want_rb = 0
            assert (
                len(c["beats"]) == want_beats
                and c["lasts"] == want_lasts
                and c["b_seen"] == want_rb
            ), (
                f"CHK-EXT-SHIM-TERM FAIL: {tag} R beats={len(c['beats'])} "
                f"rlast_at={[i + 1 for i, v in enumerate(c['lasts']) if v]} b_seen={c['b_seen']}; "
                f"expected {want_beats} R beats with RLAST on beat {last_at} only and "
                f"{want_rb} B"
            )
            got = f"r_beats={len(c['beats'])} rlast_at={want_beats}"
        else:
            want_b = 1
            assert c["b_seen"] == want_b and not c["beats"], (
                f"CHK-EXT-SHIM-TERM FAIL: {tag} B seen={c['b_seen']} R beats={len(c['beats'])}; "
                f"expected exactly {want_b} B and no R beat"
            )
            got = f"b_seen={c['b_seen']}"
        self.logger.info(
            "CHK-EXT-SHIM-TERM PASS: dir=%s len=%d xbar_seen=0x%08X ext_seen=0 %s bound_ns=%d "
            "settle_cycles=%d",
            d,
            n,
            c["xext"][0],
            got,
            c["bound"],
            SHIM_TERM_SETTLE_CYCLES,
        )

    def _draw(self, rng: SepSeededRng) -> dict:
        """Every draw of the leaf, in a fixed order; later draws are appended."""
        mid_raw = rng.randrange(MID_LO, MID_HI + 1)
        probes: list[tuple[str, SepAxiOp, int, int, int]] = []
        for cls in ("first", "mid", "last"):
            for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                if cls == "first":
                    size = rng.randrange(0, 3)
                    addr = FIRST_ABOVE_SHIM
                elif cls == "mid":
                    size = rng.randrange(0, 4)
                    addr = mid_raw & ~((1 << size) - 1)
                else:
                    size = rng.randrange(0, 4)
                    addr = LAST_WORD
                data = rng.getrandbits(8 << size) if op is SepAxiOp.WRITE else 0
                probes.append((cls, op, addr, size, data))
        wr_off = rng.randrange(0, (PAGE - 4 * BUS_BYTES) // BUS_BYTES + 1) * BUS_BYTES
        rd_off = rng.randrange(0, (PAGE - 8 * BUS_BYTES) // BUS_BYTES + 1) * BUS_BYTES
        wr_burst_addr, rd_burst_addr = BURST_PAGE + wr_off, BURST_PAGE + rd_off
        wr_burst_data = rng.getrandbits(4 * 64)
        # Port replies: for each initiator and direction, the three single
        # beats carry OKAY, SLVERR and one seeded code, in seeded order.
        replies: dict[tuple[str, SepAxiOp, str], tuple[int, int]] = {}
        for init in ("SI", "LSU"):
            for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                codes = [RESP_OKAY, RESP_SLVERR, rng.choice(PORT_CODES)]
                rng.shuffle(codes)
                for cls, code in zip(("first", "mid", "last"), codes):
                    word = rng.getrandbits(64) if op is SepAxiOp.READ else 0
                    replies[(init, op, cls)] = (code, word)
        wb_code = rng.choice(PORT_CODES)
        rb_codes = tuple(rng.choice(PORT_CODES) for _ in range(8))
        rb_words = tuple(rng.getrandbits(64) for _ in range(8))
        # Shim legs: the SI lane differs from the LSU lane, and each byte
        # change is non-zero, so the word after both legs is not the reset.
        lane_lsu = rng.randrange(0, 4)
        lane_si = (lane_lsu + 1 + rng.randrange(0, 3)) % 4
        delta_lsu = rng.randrange(1, 256)
        delta_si = rng.randrange(1, 256)
        shim_rd_len = rng.randrange(1, 4)
        shim_wr_len = rng.randrange(1, 4)
        # Termination bursts: AxLEN 4 to 254; AxLEN 255 runs on every seed.
        term_rd_len = rng.randrange(4, SHIM_TERM_MAX_LEN)
        term_wr_len = rng.randrange(4, SHIM_TERM_MAX_LEN)
        # A high word equal to the SHIM reset value, or to its inverse (the later
        # beats), could not tell a beat that reached the register from no write.
        hi_rng = SepSeededRng(self.random_seed() ^ SHIM_HI_SALT)
        shim_hi = hi_rng.getrandbits(32)
        while shim_hi in (SHIM_RESET_BEAT, ~SHIM_RESET_BEAT & WORD32):
            shim_hi = hi_rng.getrandbits(32)
        self.logger.info(
            "DRAW LOG: mid_raw=0x%08x probes=%s wr_burst=0x%08x rd_burst=0x%08x",
            mid_raw,
            [f"{c}/{o.value}/0x{a:08x}/size{s}" for c, o, a, s, _ in probes],
            wr_burst_addr,
            rd_burst_addr,
        )
        self.logger.info(
            "DRAW LOG: port_replies=%s wr_burst_b=%s rd_burst_r=%s",
            [
                f"{i}/{o.value}/{c}/{RESP_NAME[r]}/0x{w:016x}"
                for (i, o, c), (r, w) in replies.items()
            ],
            RESP_NAME[wb_code],
            [f"{RESP_NAME[r]}/0x{w:016x}" for r, w in zip(rb_codes, rb_words)],
        )
        self.logger.info(
            "DRAW LOG: shim lane_lsu=%d delta_lsu=0x%02x lane_si=%d delta_si=0x%02x "
            "rd_len=%d wr_len=%d wr_hi=0x%08x",
            lane_lsu,
            delta_lsu,
            lane_si,
            delta_si,
            shim_rd_len,
            shim_wr_len,
            shim_hi,
        )
        self.logger.info(
            "DRAW LOG: shim_term rd_len=%d wr_len=%d max_len=%d",
            term_rd_len,
            term_wr_len,
            SHIM_TERM_MAX_LEN,
        )
        return {
            "probes": probes,
            "wr_burst_addr": wr_burst_addr,
            "rd_burst_addr": rd_burst_addr,
            "wr_burst_data": wr_burst_data,
            "replies": replies,
            "wb_code": wb_code,
            "rb_codes": rb_codes,
            "rb_words": rb_words,
            "shim_byte": (("LSU", lane_lsu, delta_lsu), ("SI", lane_si, delta_si)),
            "shim_rd_len": shim_rd_len,
            "shim_wr_len": shim_wr_len,
            "shim_term": (
                (SepAxiOp.READ, term_rd_len),
                (SepAxiOp.READ, SHIM_TERM_MAX_LEN),
                (SepAxiOp.WRITE, term_wr_len),
                (SepAxiOp.WRITE, SHIM_TERM_MAX_LEN),
            ),
            "shim_wr_hi": shim_hi,
        }

    def _open(self, graded: bool) -> None:
        if graded:
            open_graded_window(TEST, self.logger)

    async def _legs(self, p: dict, graded: bool) -> dict:
        """Steps 2 to 11 of one pass; ``graded`` opens the owner window."""
        r: dict = {}
        # Step 2: inbound entry 0 over the whole window, bursts allowed.
        await self.inf.program(
            0,
            FilterEntry(
                start=EXT_BASE,
                end=EXT_END,
                enabled=True,
                read_allowed=True,
                write_allowed=True,
                allow_ns=bool((SI_PROT >> 1) & 1),
                allow_burst=True,
                src_id=0,
            ),
        )
        probes, replies = p["probes"], p["replies"]
        wr_burst_addr, rd_burst_addr = p["wr_burst_addr"], p["rd_burst_addr"]

        self._open(graded)
        # Step 4: SI single beats.
        r["si_cells"] = [
            await self._single("SI", op, cls, a, s, d, *replies[("SI", op, cls)])
            for cls, op, a, s, d in probes
        ]
        # Step 5: LSU single beats to the same classes.
        r["lsu_cells"] = [
            await self._single("LSU", op, cls, a, s, d, *replies[("LSU", op, cls)])
            for cls, op, a, s, d in probes
        ]

        # Step 6: shim window, both initiators and directions. Responses logged.
        shim = []
        for init in ("LSU", "SI"):
            for addr in (EXT_BASE, SHIM_LAST):
                for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                    m = self._mark()
                    seq = await self._bounded(
                        "CHK-EXT-SHIM",
                        f"init={init} addr=0x{addr:08x} op={op.value}",
                        self._access(init, op, addr, 0, data=SHIM_RESET_BYTE[addr]),
                    )
                    ext = self._since(m, "PR-EXT")
                    ch = "aw" if op is SepAxiOp.WRITE else "ar"
                    xext = [b.addr for b in self._since(m, "PR-XEXT", ch)]
                    self.logger.info(
                        "SHIM LOG: init=%s dir=%s addr=0x%08x resp=%s rdata=0x%x ext_seen=%d",
                        init,
                        "W" if op is SepAxiOp.WRITE else "R",
                        addr,
                        RESP_NAME.get(seq.resp_code, seq.resp_code),
                        seq.rdata if op is SepAxiOp.READ else 0,
                        len(ext),
                    )
                    shim.append((init, op, addr, len(ext), xext))
        r["shim"] = shim

        # Step 6a: one-byte shim writes, LSU then SI.
        r["shim_byte"] = [await self._shim_byte_leg(*leg) for leg in p["shim_byte"]]
        # Step 6b: SI read burst, then SI write burst, at the shim window base.
        # Beat 0 carries the SHIM reset value in its low word and the drawn word in
        # its high word, WSTRB 0xFF. The later beats carry the inverse of both,
        # WSTRB 0xF0.
        r["shim_rd"] = await self._shim_burst(SepAxiOp.READ, EXT_BASE, p["shim_rd_len"])
        lo, hi = SHIM_RESET_BEAT, p["shim_wr_hi"]
        r["shim_wr"] = await self._shim_burst(
            SepAxiOp.WRITE,
            EXT_BASE,
            p["shim_wr_len"],
            data=sum(
                ((lo | hi << 32) ^ (WORD_MASK if k else 0)) << (64 * k)
                for k in range(p["shim_wr_len"] + 1)
            ),
            later_strb=SHIM_LATER_STRB,
        )
        # Step 6c: SI termination bursts at the shim window base.
        r["shim_term"] = [await self._shim_term_burst(op, n) for op, n in p["shim_term"]]

        # Steps 7 and 8: admitted SI bursts.
        _program(SepAxiOp.WRITE, (p["wb_code"],))
        m = self._mark()
        r["wb"], r["wb_t"] = await self._timed(
            "SI", SepAxiOp.WRITE, wr_burst_addr, 3, data=p["wr_burst_data"], nbeats=4
        )
        r["wb_rep"] = self._since(m, "PR-EXT-RSP", "b")
        r["wb_x"] = [b.addr for b in self._since(m, "PR-XEXT", "aw")]
        r["wb_aw"] = self._since(m, "PR-EXT", "aw")
        r["wb_w"] = self._since(m, "PR-EXT", "w")
        _program(SepAxiOp.READ, p["rb_codes"], p["rb_words"])
        m = self._mark()
        self.env.ext_axi_monitor.start_beat_capture()
        r["rb"], r["rb_t"] = await self._timed("SI", SepAxiOp.READ, rd_burst_addr, 3, nbeats=8)
        r["rb_beats"] = self.env.ext_axi_monitor.take_beat_capture()
        r["rb_rep"] = self._since(m, "PR-EXT-RSP", "r")
        r["rb_x"] = [b.addr for b in self._since(m, "PR-XEXT", "ar")]
        r["rb_ar"] = self._since(m, "PR-EXT", "ar")
        close_graded_window(self.logger)

        # Step 9: disable the covering entry.
        await self.inf.set_enabled(0, False)

        # Steps 10 and 11: the same bursts, refused by the filter.
        self._open(graded)
        m = self._mark()
        r["wd"] = await self._access(
            "SI", SepAxiOp.WRITE, wr_burst_addr, 3, data=p["wr_burst_data"], nbeats=4
        )
        r["wd_x"] = self._since(m, "PR-XEXT")
        r["wd_ext"] = self._since(m, "PR-EXT")
        m = self._mark()
        # The AXI master collapses a burst to one response; the ordered RRESP
        # of every beat comes from the m_axi bus monitor.
        self.env.ext_axi_monitor.start_beat_capture()
        await self._access("SI", SepAxiOp.READ, rd_burst_addr, 3, nbeats=8)
        r["rd_beats"] = self.env.ext_axi_monitor.take_beat_capture()
        r["rd_x"] = self._since(m, "PR-XEXT")
        r["rd_ext"] = self._since(m, "PR-EXT")
        close_graded_window(self.logger)
        return r

    def _grade(self, p: dict, r: dict) -> None:
        """Every check of one pass. The owner window is closed when it runs."""
        si_cells, lsu_cells = r["si_cells"], r["lsu_cells"]
        wr_burst_addr, rd_burst_addr = p["wr_burst_addr"], p["rd_burst_addr"]
        wr_burst_data, wb_code = p["wr_burst_data"], p["wb_code"]
        rb_codes, rb_words = p["rb_codes"], p["rb_words"]
        wb, wb_t, wb_rep, wb_x, wb_aw, wb_w = (
            r["wb"],
            r["wb_t"],
            r["wb_rep"],
            r["wb_x"],
            r["wb_aw"],
            r["wb_w"],
        )
        rb, rb_t, rb_beats, rb_rep, rb_x, rb_ar = (
            r["rb"],
            r["rb_t"],
            r["rb_beats"],
            r["rb_rep"],
            r["rb_x"],
            r["rb_ar"],
        )
        wd, wd_x, wd_ext = r["wd"], r["wd_x"], r["wd_ext"]
        rd_beats, rd_x, rd_ext = r["rd_beats"], r["rd_x"], r["rd_ext"]

        # CHK-EXT-REACH and CHK-EXT-PORT.
        for c in si_cells:
            self._check_reach(c)
        for c in si_cells + lsu_cells:
            self._check_port(c)

        # CHK-EXT-SHIM.
        shim = r["shim"]
        next_word_seen = sum(len(c["ext"]) for c in si_cells + lsu_cells if c["cls"] == "first")
        leaks = [(i, o.value, hex(a), n) for i, o, a, n, _x in shim if n != 0]
        assert not leaks, f"CHK-EXT-SHIM FAIL: shim window requests left on PR-EXT: {leaks}"
        assert next_word_seen > 0, (
            "CHK-EXT-SHIM FAIL: the first word above the shim gave no PR-EXT capture; the "
            "control is dead"
        )
        for init, op, addr, _n, xext in shim:
            if init != "SI":
                continue
            d = "W" if op is SepAxiOp.WRITE else "R"
            seen = [("X" if a is None else hex(a)) for a in xext]
            assert xext == [addr], (
                f"CHK-EXT-SHIM FAIL: init=SI dir={d} issued=0x{addr:08x} PR-XEXT {d} "
                f"handshakes {seen}, expected exactly [0x{addr:x}]; the request did not reach "
                "the window decode"
            )
            self.logger.info(
                "CHK-EXT-SHIM PASS: init=SI dir=%s issued=0x%08X xext=0x%08X ext_seen=0",
                d,
                addr,
                xext[0],
            )
        self.logger.info(
            "CHK-EXT-SHIM PASS: first=0x%08X last=0x%08X seen=%d next_word_seen=%d requests=%d",
            EXT_BASE,
            SHIM_LAST,
            sum(n for _i, _o, _a, n, _x in shim),
            next_word_seen,
            len(shim),
        )

        # CHK-EXT-SHIM-BYTE, then CHK-EXT-SHIM-BURST on the word the SI leg left.
        for c in r["shim_byte"]:
            self._check_shim_byte(c)
        last_word = r["shim_byte"][-1]["post"]
        self._check_shim_burst_rd(r["shim_rd"], last_word)
        self._check_shim_burst_wr(r["shim_wr"], last_word)
        # CHK-EXT-SHIM-TERM, with its key-step control.
        for c in r["shim_term"]:
            self._check_shim_term(c)

        # CHK-EXT-BURST, write.
        want_beats = [(wr_burst_data >> (64 * i)) & WORD_MASK for i in range(4)]
        w_ok = (
            len(wb_w) == 4
            and all(not b.has_unknown() for b in wb_w)
            and [b.data for b in wb_w] == want_beats
            and all(b.strb == 0xFF for b in wb_w)
            and [b.last for b in wb_w] == [0, 0, 0, 1]
        )
        assert wb_x == [wr_burst_addr], (
            f"CHK-EXT-BURST FAIL: dir=W admitted xbar={[hex(a) for a in wb_x if a is not None]}, "
            f"expected one PR-XEXT AW at 0x{wr_burst_addr:08x}"
        )
        assert (
            len(wb_aw) == 1
            and wb_aw[0].addr == wr_burst_addr
            and wb_aw[0].len == 3
            and wb_aw[0].size == 3
            and w_ok
        ), (
            "CHK-EXT-BURST FAIL: dir=W PR-EXT "
            + "; ".join(b.fmt() for b in wb_aw + wb_w)
            + f"; expected AW addr=0x{wr_burst_addr:x} len=3 size=3 and beats "
            + ",".join(f"0x{v:016x}" for v in want_beats)
        )
        # One B on the port before the initiator's response. Its code is the
        # responder's own output (bench control CTRL-EXT-RSP-DRIVE).
        assert len(wb_rep) == 1 and wb_rep[0].t_ps < wb_t, (
            "CHK-EXT-BURST FAIL: dir=W admitted port reply "
            + "; ".join(r.fmt() for r in wb_rep)
            + f" t_init={wb_t}ps; expected one B on PR-EXT before the initiator response"
        )
        assert wb_rep[0].resp == wb_code, (
            f"CTRL-EXT-RSP-DRIVE FAIL: dir=W burst port reply {wb_rep[0].fmt()}; the responder "
            f"was set to {RESP_NAME[wb_code]}"
        )
        self.logger.info(
            "CTRL-EXT-RSP-DRIVE seen: dir=W burst issued=0x%08x code_set=%s code_seen=%s",
            wr_burst_addr,
            RESP_NAME[wb_code],
            RESP_NAME.get(wb_rep[0].resp, wb_rep[0].resp),
        )
        assert wd.resp_code == RESP_DECERR and not wd_x, (
            f"CHK-EXT-BURST FAIL: dir=W denied resp={RESP_NAME.get(wd.resp_code)} "
            f"xbar_seen={len(wd_x)}; expected DECERR with PR-XEXT silent"
        )
        assert not wd_ext, (
            f"CHK-EXT-BURST FAIL: dir=W denied burst left {len(wd_ext)} PR-EXT capture(s); "
            "a refused burst never reaches the port"
        )
        self.logger.info(
            "CHK-EXT-BURST PASS: dir=W len=3 xbar_seen=%d init_resp=%s denied_resp=%s "
            "denied_xbar_seen=%d beats_seen=%d data_ok=%d denied_ext_seen=%d port_reply=%s "
            "port_reply_beats=%d",
            len(wb_x),
            RESP_NAME.get(wb.resp_code, wb.resp_code),
            RESP_NAME.get(wd.resp_code, wd.resp_code),
            len(wd_x),
            len(wb_w),
            int(w_ok),
            len(wd_ext),
            ",".join(RESP_NAME.get(r.resp, str(r.resp)) for r in wb_rep),
            len(wb_rep),
        )

        # CHK-EXT-BURST, read. Eight R beats on the port, RLAST on the eighth
        # only, before the initiator's response. The codes and words are the
        # responder's own output (bench control CTRL-EXT-RSP-DRIVE).
        assert (
            len(rb_rep) == 8
            and all(not r.has_unknown() for r in rb_rep)
            and [r.last for r in rb_rep] == [0] * 7 + [1]
            and all(r.t_ps < rb_t for r in rb_rep)
        ), (
            "CHK-EXT-BURST FAIL: dir=R admitted port reply "
            + "; ".join(r.fmt() for r in rb_rep)
            + f" t_init={rb_t}ps; expected 8 R beats on PR-EXT, RLAST on beat 8, before the "
            "initiator response"
        )
        assert [r.resp for r in rb_rep] == list(rb_codes) and [r.data for r in rb_rep] == list(
            rb_words
        ), (
            "CTRL-EXT-RSP-DRIVE FAIL: dir=R burst port reply "
            + "; ".join(r.fmt() for r in rb_rep)
            + "; the responder was set to the seeded codes and words"
        )
        self.logger.info(
            "CTRL-EXT-RSP-DRIVE seen: dir=R burst issued=0x%08x code_set=%s code_seen=%s "
            "data_set=%s data_seen=%s",
            rd_burst_addr,
            ",".join(RESP_NAME[x] for x in rb_codes),
            ",".join(RESP_NAME.get(r.resp, str(r.resp)) for r in rb_rep),
            ",".join(f"0x{w:016x}" for w in rb_words),
            ",".join(f"0x{r.data:016x}" for r in rb_rep),
        )
        assert rb_x == [rd_burst_addr], (
            f"CHK-EXT-BURST FAIL: dir=R admitted xbar={[hex(a) for a in rb_x if a is not None]}, "
            f"expected one PR-XEXT AR at 0x{rd_burst_addr:08x}"
        )
        assert (
            len(rb_ar) == 1
            and rb_ar[0].addr == rd_burst_addr
            and rb_ar[0].len == 7
            and rb_ar[0].size == 3
        ), (
            "CHK-EXT-BURST FAIL: dir=R PR-EXT "
            + "; ".join(b.fmt() for b in rb_ar)
            + f"; expected AR addr=0x{rd_burst_addr:x} len=7 size=3"
        )
        denied_r = rd_beats
        assert len(denied_r) == 8 and all(r == RESP_DECERR for r in denied_r) and not rd_x, (
            f"CHK-EXT-BURST FAIL: dir=R denied R beats={denied_r} xbar_seen={len(rd_x)}; "
            "expected 8 R beats, DECERR on every beat, with PR-XEXT silent"
        )
        assert not rd_ext, (
            f"CHK-EXT-BURST FAIL: dir=R denied burst left {len(rd_ext)} PR-EXT capture(s); "
            "a refused burst never reaches the port"
        )
        self.logger.info(
            "CHK-EXT-BURST PASS: dir=R len=7 xbar_seen=%d init_beats=%s denied_resp=%s "
            "denied_xbar_seen=%d admitted_beats=%d denied_beats=%d denied_ext_seen=%d "
            "port_reply=%s port_reply_beats=%d",
            len(rb_x),
            ",".join(RESP_NAME.get(r, str(r)) for r in rb_beats),
            ",".join(sorted({RESP_NAME.get(r, str(r)) for r in denied_r})),
            len(rd_x),
            len(rb_beats),
            len(denied_r),
            len(rd_ext),
            ",".join(RESP_NAME.get(r.resp, str(r.resp)) for r in rb_rep),
            len(rb_rep),
        )

        # CHK-EXT-REPLY runs last, after CTRL-EXT-RSP-DRIVE (in CHK-EXT-PORT and
        # CHK-EXT-BURST) has shown that the port gave the seeded reply, so a
        # responder fault reports as the control and not as a DUT failure.
        # CHK-EXT-REPLY, single beats.
        for c in si_cells + lsu_cells:
            self._check_reply(c)

        # CHK-EXT-REPLY, admitted bursts.
        assert wb.resp_code == wb_code, (
            f"CHK-EXT-REPLY FAIL: dir=W admitted burst init_resp="
            f"{RESP_NAME.get(wb.resp_code, wb.resp_code)}, expected {RESP_NAME[wb_code]}, the "
            "seeded port reply"
        )
        rb_got = [(rb.rdata >> (64 * k)) & WORD_MASK for k in range(8)]
        assert list(rb_beats) == list(rb_codes) and rb_got == list(rb_words), (
            "CHK-EXT-REPLY FAIL: dir=R admitted burst init beats "
            + ",".join(
                f"{RESP_NAME.get(r, r)}/0x{w:016x}"
                for r, w in zip(list(rb_beats) + [None] * (8 - len(rb_beats)), rb_got)
            )
            + "; expected the seeded port reply "
            + ",".join(f"{RESP_NAME[r]}/0x{w:016x}" for r, w in zip(rb_codes, rb_words))
        )
        self.logger.info(
            "CHK-EXT-REPLY PASS: init=SI dir=W burst len=3 port_reply=%s init_resp=%s",
            RESP_NAME[wb_code],
            RESP_NAME.get(wb.resp_code, wb.resp_code),
        )
        self.logger.info(
            "CHK-EXT-REPLY PASS: init=SI dir=R burst len=7 beats=%d port_reply=%s init_beats=%s "
            "data_ok=1",
            len(rb_beats),
            ",".join(RESP_NAME[r] for r in rb_codes),
            ",".join(RESP_NAME.get(r, str(r)) for r in rb_beats),
        )

    async def _resp_code_leg(self) -> None:
        """Step 12: OKAY, SLVERR and DECERR from the port on B and R, for the LSU and the SI."""
        rng = SepSeededRng(self.random_seed() ^ RESP_LEG_SALT)
        await self.inf.set_enabled(0, True)
        cells = []
        for init in ("SI", "LSU"):
            for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                codes = list(RESP_LEG_CODES)
                rng.shuffle(codes)
                for code in codes:
                    size = rng.randrange(0, 4)
                    addr = rng.randrange(MID_LO, EXT_END + 1) & ~((1 << size) - 1)
                    data = rng.getrandbits(8 << size) if op is SepAxiOp.WRITE else 0
                    word = rng.getrandbits(64) if op is SepAxiOp.READ else 0
                    c = await self._single(
                        init, op, "resp", addr, size, data, code, word, lsu_shape=True
                    )
                    c["want"], c["want_word"] = code, word
                    cells.append(c)
        for c in cells:
            if c["init"] == "SI":
                self._check_reach(c)
            self._check_port(c)
            if c["init"] == "LSU":
                self._check_lsu_attr(c)
        for c in cells:
            d = "W" if c["op"] is SepAxiOp.WRITE else "R"
            tag = f"init={c['init']} dir={d} issued=0x{c['addr']:08x} size={c['size']}"
            assert c["resp"] == c["want"], (
                f"CHK-EXT-RESP-CODE FAIL: {tag} init_resp={RESP_NAME.get(c['resp'], c['resp'])}, "
                f"expected {RESP_NAME[c['want']]}, the drawn port code"
            )
            want = got = "na"
            if c["op"] is SepAxiOp.READ and c["want"] == RESP_OKAY:
                exp = _lane_word(c["addr"], c["size"], c["want_word"])
                assert c["rdata"] == exp, (
                    f"CHK-EXT-RESP-CODE FAIL: {tag} init_rdata=0x{c['rdata']:x}, expected "
                    f"0x{exp:x}, the drawn port word 0x{c['want_word']:016x} on the issued lanes"
                )
                want, got = f"0x{exp:x}", f"0x{c['rdata']:x}"
            self.logger.info(
                "CHK-EXT-RESP-CODE PASS: %s port_code=%s init_resp=%s want_rdata=%s init_rdata=%s",
                tag,
                RESP_NAME[c["want"]],
                RESP_NAME.get(c["resp"], c["resp"]),
                want,
                got,
            )
        self.logger.info(
            "CHK-EXT-RESP-CODE PASS: beats=%d codes_per_init_dir=%s",
            len(cells),
            ",".join(RESP_NAME[x] for x in RESP_LEG_CODES),
        )

    async def _stall_issue(self, op: SepAxiOp, addrs: list[int], data: list[int]) -> list:
        """Issue one SI single beat per address at once, on the IDs of ``_rr_ids``,
        with B or R held."""
        seq = self.env.ext_axi_agent.driver.axi
        held = "b_ready_delay" if op is SepAxiOp.WRITE else "r_ready_delay"
        timeout_ns = int((STALL_BOUND_CYCLES + STALL_N * STALL_HOLD) * self.cfg.sys_clk_period_ns)
        kw = dict(
            size=3, prot=SI_PROT, check_response=False, timeout_ns=timeout_ns, allow_timeout=True
        )
        seq.driver.set_timing(AxiTimingProfile(**{held: STALL_HOLD}))
        try:
            if op is SepAxiOp.WRITE:
                calls = [
                    seq.write_bytes_result(a, d.to_bytes(BUS_BYTES, "little"), id=k, **kw)
                    for k, a, d in zip(_rr_ids(STALL_ID_COUNTS), addrs, data)
                ]
            else:
                calls = [
                    seq.read_bytes_result(a, BUS_BYTES, id=k, **kw)
                    for k, a in zip(_rr_ids(STALL_ID_COUNTS), addrs)
                ]
            tasks = [cocotb.start_soon(c) for c in calls]
            return [await t for t in tasks]
        finally:
            seq.driver.set_timing(AxiTimingProfile())

    async def _port_stall_leg(self) -> None:
        """Step 13: SI writes, then reads, in flight at once to the port with B or R held."""
        rng = SepSeededRng(self.random_seed() ^ STALL_SALT)
        words = list(range(MID_LO // BUS_BYTES, LAST_WORD // BUS_BYTES + 1))
        for op in (SepAxiOp.WRITE, SepAxiOp.READ):
            d = "W" if op is SepAxiOp.WRITE else "R"
            addrs = []
            while len(addrs) < STALL_N:
                a = rng.choice(words) * BUS_BYTES
                if a not in addrs:
                    addrs.append(a)
            data = [rng.getrandbits(64) for _ in addrs] if op is SepAxiOp.WRITE else [0] * STALL_N
            code = rng.choice(PORT_CODES)
            word = rng.getrandbits(64)
            _program(op, (code,), (word,))
            m = self._mark()
            watch = _SepExtStall()
            si = _SepSiResp("b" if op is SepAxiOp.WRITE else "r")
            try:
                res = await self._stall_issue(op, addrs, data)
                await ClockCycles(cocotb.top.clk_i, SHIM_TERM_SETTLE_CYCLES)
            finally:
                watch.stop()
                si.stop()
            ch = "aw" if op is SepAxiOp.WRITE else "ar"
            ext = self._since(m, "PR-EXT", ch)
            ext_w = self._since(m, "PR-EXT", "w")
            reply = self._since(m, "PR-EXT-RSP", "b" if op is SepAxiOp.WRITE else "r")
            stalled = ("aw", "w") if op is SepAxiOp.WRITE else ("ar",)
            rsp_ch = "b" if op is SepAxiOp.WRITE else "r"
            line = (
                f"dir={d} n={STALL_N} hold={STALL_HOLD} "
                + " ".join(f"{c}_stall={watch.stall[c]}" for c in stalled)
                + f" unknown={watch.unknown}"
            )
            assert watch.unknown == 0, (
                f"CHK-EXT-PORT-STALL FAIL: {line}; X or Z on the sep_external port valids or readies"
            )
            if any(watch.stall[c] == 0 for c in stalled):
                msg = (
                    f"CTRL-MISSING EXT-PORT-STALL: {line}; the sep_external port never held a "
                    "request, so the leg proves nothing about a full cut"
                )
                self.logger.error("%s", msg)
                raise AssertionError(msg)
            self.logger.info("CTRL-EXT-PORT-STALL PASS: %s", line)
            self.logger.info(
                "INFO-EXT-PORT-RESP-STALL LOG: dir=%s %s_stall=%d (cycles the crossbar held the "
                "port's %s beat)",
                d,
                rsp_ch,
                watch.stall[rsp_ch],
                rsp_ch.upper(),
            )
            tag = f"dir={d} code={RESP_NAME[code]}"
            stuck = [f"0x{a:08x}" for a, r in zip(addrs, res) if r.timed_out]
            assert not stuck, (
                f"CHK-EXT-PORT-STALL FAIL: {tag}: no response within the bound for {stuck}"
            )
            bad = []
            for k, a, r in zip(_rr_ids(STALL_ID_COUNTS), addrs, res):
                got_d = r.data if op is SepAxiOp.READ else word
                if r.resp != code or got_d != word:
                    bad.append(
                        f"id{k}@0x{a:08x}:resp={RESP_NAME.get(r.resp, r.resp)}"
                        + (f" data=0x{r.data:016x}" if op is SepAxiOp.READ else "")
                    )
            per_id = [sum(1 for b_id, _ in si.beats if b_id == k) for k in range(STALL_IDS)]
            codes = sorted({c for _, c in si.beats})
            assert not bad, (
                f"CHK-EXT-PORT-STALL FAIL: {tag} word=0x{word:016x}: {bad}; each response must "
                "carry the port code and, for a read, the port word"
            )
            assert (
                si.unknown == 0
                and len(si.beats) == STALL_N
                and per_id == list(STALL_ID_COUNTS)
                and codes == [code]
            ), (
                f"CHK-EXT-PORT-STALL FAIL: {tag}: SI {rsp_ch.upper()} handshakes "
                f"{len(si.beats)} per-ID {per_id} codes {codes} unknown={si.unknown}, expected "
                f"{STALL_N} handshakes, per-ID {list(STALL_ID_COUNTS)} (one per request on its "
                f"own ID) and code {code}"
            )
            port = sorted(b.addr for b in ext)
            nrep = len(reply)
            nw = len(ext_w) if op is SepAxiOp.WRITE else STALL_N
            assert port == sorted(addrs) and nrep == STALL_N and nw == STALL_N, (
                f"CHK-EXT-PORT-STALL FAIL: {tag}: PR-EXT {ch} addresses "
                f"{[hex(x) for x in port]} W beats {nw} replies {nrep}, expected each of "
                f"{sorted(hex(x) for x in addrs)} once, {STALL_N} W beats and {STALL_N} replies"
            )
            self.logger.info(
                "CHK-EXT-PORT-STALL PASS: %s word=0x%016x SI %s per-ID=%s expect=%s each "
                "response on its own ID with the port reply; PR-EXT %s=%d replies=%d",
                tag,
                word,
                rsp_ch.upper(),
                per_id,
                list(STALL_ID_COUNTS),
                ch,
                len(port),
                nrep,
            )

    def _queue_fail(self, name: str, msg: str) -> None:
        self.logger.error("%s: %s", name, msg)
        raise AssertionError(f"{name}: {msg}")

    async def _queue_wait(
        self, name: str, what: str, done, m: dict | None = None, taps: tuple[str, ...] = ()
    ) -> int:
        """Clocks until ``done()`` holds; fails ``name`` after QUEUE_BOUND_CYCLES.

        ``done()`` is read only once every tap in ``taps`` has sampled past its
        mark in ``m``. At the bound, a tap that never sampled raises
        ``TapIdleError``.
        """

        def sampled() -> bool:
            return all(self.taps[t].clk > m[t].clk for t in taps)

        for n in range(QUEUE_BOUND_CYCLES):
            if sampled() and done():
                return n
            await RisingEdge(cocotb.top.clk_i)
        for t in taps:
            self._since(m, t)
        if done():
            return QUEUE_BOUND_CYCLES
        self._queue_fail(name, f"{what} not seen within {QUEUE_BOUND_CYCLES} clocks")
        return QUEUE_BOUND_CYCLES

    def _queue_draw(self) -> dict:
        """Burst base, single and LSU word addresses and the port words of the LSU-queue leg."""
        rng = SepSeededRng(self.random_seed() ^ QUEUE_SALT)
        lo = (MID_LO + QUEUE_BURST_BYTES - 1) // QUEUE_BURST_BYTES
        hi = (LAST_WORD + BUS_BYTES - QUEUE_BURST_BYTES) // QUEUE_BURST_BYTES
        burst = rng.randrange(lo, hi + 1) * QUEUE_BURST_BYTES
        words = range(MID_LO // BUS_BYTES, LAST_WORD // BUS_BYTES + 1)
        used = {burst // BUS_BYTES + k for k in range(QUEUE_BURST_LEN + 1)}
        picks: list[int] = []
        while len(picks) < QUEUE_SI_N - 1 + QUEUE_LSU_N:
            w = rng.choice(words)
            if w not in used:
                used.add(w)
                picks.append(w)
        si_ids = _rr_ids(QUEUE_SI_COUNTS)
        singles = [w * BUS_BYTES for w in picks[: QUEUE_SI_N - 1]]
        lsu = [w * BUS_BYTES + 4 * rng.randrange(0, 2) for w in picks[QUEUE_SI_N - 1 :]]
        return {
            "burst": burst,
            "si": list(zip(si_ids, singles)),
            "lsu": lsu,
            "words": [rng.getrandbits(64) for _ in range(8)],
        }

    async def _lsu_queue_leg(self) -> None:
        """Contract 2.52, steps 1 to 4: LSU reads queued behind a full ``sep_external`` path.

        The bench responder holds one read burst at a time (``ar_ready`` is low
        while it drives R). An SI INCR burst read with RREADY held at the SI
        master keeps it busy; SI single reads, in round-robin ID order, fill
        the crossbar path to the ``sep_external`` target behind it, then four
        LSU-shaped reads on IDs 0 to 3 to the window queue at the LSU port.
        The SI R hold stays on for QUEUE_HOLD clocks after the LSU reads.

        CTRL-EXT-LSU-QUEUE (key step): before the release, the crossbar's SI
        input (``xbar_ext_in_*``) took every SI request or held AR READY low,
        the ``sep_external`` target port held a request (``xbar_sepext_*``),
        the LSU port (``pr_lsu_xbar_*``) read AR READY 1 before the LSU reads,
        took one to four of them and reads AR READY 0 at the end of the
        QUEUE_HOLD window, when no LSU read has reached PR-EXT and none has
        completed.
        CHK-EXT-LSU-QUEUE: after the release every read completes within the
        bound with OKAY, the drawn port code; each LSU and SI single read
        returns the drawn port word 0 on its byte lanes, and burst beat k
        returns word k mod 8. The SEP External row answers ADOPTER
        (``hw/sys/sep/regs/include/sep_memory_map.rdl``, ``sep_external``), so
        the reply of the port reaches the initiator beat for beat; the bench
        responder gives that reply (``docs/SEP_TB_ARCH.adoc``, "AXI Extension
        port responder"). PR-EXT shows one AR at each issued address, the
        burst with AxLEN QUEUE_BURST_LEN and every single with AxLEN 0.
        """
        top = cocotb.top
        p = self._queue_draw()
        words = p["words"]
        _program(SepAxiOp.READ, (RESP_OKAY,) * 8, tuple(words))
        seq = self.env.ext_axi_agent.driver.axi
        rch = seq.driver.channels["r_ready_delay"]
        lsu_drv = self.env.axi_agent.driver.axi.driver
        timeout_ns = int(3 * QUEUE_BOUND_CYCLES * self.cfg.sys_clk_period_ns)
        kw = dict(
            size=3, prot=SI_PROT, check_response=False, timeout_ns=timeout_ns, allow_timeout=True
        )
        self.logger.info(
            "QUEUE config: burst=0x%08x len=%d si=%s lsu=%s",
            p["burst"],
            QUEUE_BURST_LEN,
            [(k, hex(a)) for k, a in p["si"]],
            [hex(a) for a in p["lsu"]],
        )
        m = self._mark()
        sepext = _SepExtStall()
        ext_in = SepReadyWatch(top.xbar_ext_in_arvalid_o, top.xbar_ext_in_arready_o).start()
        lsu_w = SepReadyWatch(top.pr_lsu_xbar_arvalid_o, top.pr_lsu_xbar_arready_o)
        try:
            rch.clear_pause_generator()
            rch.pause = True
            try:
                t_burst = cocotb.start_soon(
                    seq.read_bytes_result(
                        p["burst"], QUEUE_BURST_BYTES, burst=AXI_BURST_INCR, id=0, **kw
                    )
                )
                await self._queue_wait(
                    "CTRL-MISSING EXT-LSU-QUEUE",
                    "the burst AR on PR-EXT",
                    lambda: p["burst"] in [b.addr for b in self._since(m, "PR-EXT", "ar")],
                    m,
                    ("PR-EXT",),
                )
                t_si = [
                    cocotb.start_soon(seq.read_bytes_result(a, BUS_BYTES, id=k, **kw))
                    for k, a in p["si"]
                ]
                await self._queue_wait(
                    "CTRL-MISSING EXT-LSU-QUEUE",
                    "every SI AR in the crossbar or AR READY low at its SI input",
                    lambda: ext_in.handshakes >= QUEUE_SI_N or ext_in.first_low is not None,
                )
                await self._queue_wait(
                    "CTRL-MISSING EXT-LSU-QUEUE",
                    "a held AR at the sep_external target port",
                    lambda: sepext.stall["ar"] > 0,
                )
                pre = await sample_level(top.pr_lsu_xbar_arready_o)
                lsu_w.start()
                evs = [
                    lsu_drv.init_read(a, 4, arid=k, **lsu_kw(a, LSU_PROT))
                    for k, a in enumerate(p["lsu"])
                ]
                await ClockCycles(top.clk_i, QUEUE_HOLD)
                end = await sample_level(top.pr_lsu_xbar_arready_o)
                hs, low = lsu_w.handshakes, lsu_w.low
                leaked = [b.addr for b in self._since(m, "PR-EXT", "ar") if b.addr in p["lsu"]]
                early = sum(ev.is_set() for ev in evs)
                ext_hs, ext_low = ext_in.handshakes, ext_in.first_low
                stall_ar, unknown = sepext.stall["ar"], sepext.unknown + ext_in.unknown
            finally:
                rch.pause = False
                seq.driver.set_timing(AxiTimingProfile())
            si_res = [await t for t in [t_burst, *t_si]]
            await self._queue_wait(
                "CHK-EXT-LSU-QUEUE FAIL",
                "a response to every LSU read",
                lambda: all(ev.is_set() for ev in evs),
            )
            await ClockCycles(top.clk_i, SHIM_TERM_SETTLE_CYCLES)
        finally:
            sepext.stop()
            ext_in.stop()
            lsu_w.stop()
        line = (
            f"si_issued={QUEUE_SI_N} xbar_ext_in_ar_handshakes={ext_hs} "
            f"xbar_ext_in_arready_low={ext_low is not None} sepext_ar_stall={stall_ar} "
            f"lsu_arready_before={pre} lsu_ar_handshakes={hs} lsu_arready_low_clocks={low} "
            f"lsu_arready_at_window_end={end} window={QUEUE_HOLD} "
            f"lsu_ar_on_pr_ext={len(leaked)} lsu_done_before_release={early} "
            f"unknown={unknown + lsu_w.unknown}"
        )
        if (
            pre != "1"
            or end != "0"
            or not 0 < hs <= QUEUE_LSU_N
            or low == 0
            or leaked
            or early
            or stall_ar == 0
            or unknown
            or lsu_w.unknown
        ):
            self._queue_fail("CTRL-MISSING EXT-LSU-QUEUE", line)
        self.logger.info("CTRL-EXT-LSU-QUEUE PASS: %s", line)
        self.logger.info(
            "INFO-EXT-LSU-QUEUE: clocks from the first LSU read to AR READY low=%d "
            "low clocks in the window=%d",
            lsu_w.first_low,
            low,
        )

        bad = []
        res_b, res_s = si_res[0], si_res[1:]
        got = [
            int.from_bytes(res_b.data_bytes[BUS_BYTES * k : BUS_BYTES * (k + 1)], "little")
            for k in range(QUEUE_BURST_LEN + 1)
        ]
        want = [words[k % 8] for k in range(QUEUE_BURST_LEN + 1)]
        if res_b.timed_out or res_b.resp != RESP_OKAY or got != want:
            bad.append(
                f"burst 0x{p['burst']:08x}: timed_out={res_b.timed_out} "
                f"resp={RESP_NAME.get(res_b.resp, res_b.resp)} data_ok={got == want}"
            )
        for (k, a), r in zip(p["si"], res_s):
            if r.timed_out or r.resp != RESP_OKAY or r.data != words[0]:
                bad.append(
                    f"si id{k}@0x{a:08x}: timed_out={r.timed_out} "
                    f"resp={RESP_NAME.get(r.resp, r.resp)} data=0x{r.data:016x}"
                )
        for k, (a, ev) in enumerate(zip(p["lsu"], evs)):
            resp = int(ev.data.resp)
            data = int.from_bytes(bytes(ev.data.data), "little") & 0xFFFF_FFFF
            exp = _lane_word(a, 2, words[0])
            if resp != RESP_OKAY or data != exp:
                bad.append(
                    f"lsu id{k}@0x{a:08x}: resp={RESP_NAME.get(resp, resp)} "
                    f"data=0x{data:08x} want 0x{exp:08x}"
                )
        port = sorted((b.addr, b.len) for b in self._since(m, "PR-EXT", "ar"))
        exp_port = sorted(
            [(p["burst"], QUEUE_BURST_LEN)]
            + [(a, 0) for _, a in p["si"]]
            + [(a, 0) for a in p["lsu"]]
        )
        if port != exp_port:
            bad.append(
                f"PR-EXT ar {[(hex(a), n) for a, n in port]}, expected "
                f"{[(hex(a), n) for a, n in exp_port]}"
            )
        if bad:
            self._queue_fail("CHK-EXT-LSU-QUEUE FAIL", "; ".join(bad[:8]))
        self.logger.info(
            "CHK-EXT-LSU-QUEUE PASS: burst len=%d beats=%d OKAY with words k mod 8; %d SI singles "
            "and %d LSU reads OKAY with port word 0x%016x on their lanes; PR-EXT ar=%d, one per "
            "issued address",
            QUEUE_BURST_LEN,
            len(got),
            len(res_s),
            len(evs),
            words[0],
            len(port),
        )

    async def run_scenario(self) -> None:
        rng = SepSeededRng(self.random_seed())
        close_graded_window()
        self.csr = _Csr(self)
        _program(SepAxiOp.WRITE, (RESP_OKAY,))
        _program(SepAxiOp.READ, (RESP_OKAY,), (0,))
        await self._bring_up()
        self._check_responder()
        self.inf = SepFilterBank(self, "in")
        self.taps = start_taps("PR-EXT", "PR-EXT-RSP", "PR-XEXT")

        # Step 3: draws. Every single-beat address is aligned to its AxSIZE.
        plan = self._draw(rng)

        # Pass 1 with the window closed, graded; pass 2 repeats the same legs
        # inside the owner window and is graded again. A FAIL anywhere closes
        # the window before it propagates.
        for graded in (False, True):
            self.logger.info("INFO-EXT-PASS: pass=%d window=%s", 1 + graded, graded)
            try:
                res = await self._legs(plan, graded)
                self._grade(plan, res)
            except BaseException:
                close_graded_window(self.logger)
                raise
        try:
            await self._resp_code_leg()
            await self._port_stall_leg()
            await self._lsu_queue_leg()
        finally:
            await self.inf.set_enabled(0, False)
        await stop_taps(self.taps)
