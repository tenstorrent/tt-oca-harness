# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG access policy of the eFuse windows in the restricted lifecycle states.

RANDCFG. Run mode no_cpu (``lsu_stub_all_live``), real fuse sense. The seed draws
the state (PROD, RMA_SIP_0, RMA_SIP_1, PROD_END or INVALID, equal weight; INVALID
draws one of the nine invalid raw codes) and the image: ``SIP_DIS`` with every DBG_1 and DBG_2
bit set and drawn Function bits, a drawn ``SYS_DIS``, the RMA digests of
``TOKEN_T1`` and ``TOKEN_T2`` and ``TRANSIENT_RMA_EN`` = 0. It also draws the
control bit c and the probe bit p (two 0 spare bits), the access count N (15 to
20) and the access list: every (class, operation) cell at least once, the go
channel with the word order and the vector of each word write, the positions of the
other token-block accesses, and per denied access its address and pattern. The
required interface-control write of every leaf is a denied ``EFUSE_PROGRAM_CTRL``
program go while ``EFUSE_PROGRAM_ADDR`` holds p, so the p read
after the last planned denied shadow or interface-control access grades a refused burn in
every leaf. After the plan, the same stream draws one JTAG read
address and one JTAG write address, each in the shim window, in the eFuse page outside
the MMR window, or outside the page and the shim window, and the write data.
``dv_sim_prestage.py`` stages the image from ``env/sep_efuse_plan.py`` and the leaf
builds the same plan. After sense, ``CTRL-JTAG-LC-STATE`` reads the ``LC_STATE``
shadow word at the frontdoor and requires the code of the drawn state. JTAG reaches
only the eFuse MMR token block in every LC_STATE except TEST_DEV and RMA_CHIPLET
(``hw/sys/sep/doc/otp_fuse_controller.adoc:157-168``), so every drawn state takes the
same goldens. The ``FEAT_CTRL`` profile row closes DBG_1 and DBG_2 in each of them
(``hw/sys/sep/doc/lifecycle_controller.adoc``, Per-LC-state Feature Control Profile),
and token matching does not depend on the state
(``hw/sys/sep/doc/token_processing.adoc``, Token Matching Mechanism). JTAG and
frontdoor accesses never overlap, except one frontdoor read and one JTAG read of the
shadow word of p, started on the same clock after every other graded access and
before the deny-write controls, while no shadow write of the leaf has landed.
CHK-JTAG-CONCURRENT grades the JTAG response SLVERR, the JTAG read data
``0xBADCAB1E`` and the frontdoor read data equal to the staged word, and logs the
frontdoor response code; ``CTRL-JTAG-CONCURRENT-OVERLAP`` requires both AR handshakes
before either read completes; ``INFO-EF-ARB-CONCURRENT`` logs the clock each read
completes on and the command count at the post-guard tap.

Contract (``hw/sys/sep/doc/otp_fuse_controller.adoc``, section Shadow Register and
JTAG Access Control; ``hw/sys/sep/doc/lifecycle_controller.adoc``, row SEP OTP
JTAG2AXIL path; ``hw/sys/sep/doc/token_processing.adoc``, sections Token Matching
Mechanism and Token Submission):

  CHK-JTAG          each JTAG access answers as its class requires. The token block
                    (three token arrays, ``TOKEN_EOP``, three match registers)
                    is reached; in every drawn state a token word read returns the word last
                    written (``SEC_DISABLE_TOKEN_I[0]`` on every seed); a match read of a channel with a go returns the SHA-256
                    golden of its last go (Match 0x15, Mismatch 0x2a). A shadow word or
                    interface-control access answers SLVERR
                    (``hw/ip/efuse/doc/architecture.adoc:406-408``), a denied read
                    returns the read data 0xBADCAB1E
                    (``hw/sys/sep/doc/otp_fuse_controller.adoc:165-168``), and
                    the target reads the same at the frontdoor before and after; the
                    bit p reads 0 at the direct read after the last planned denied
                    shadow or interface-control access. Every drawn state
                    grades the same way. No program command reaches
                    ``efuse_shim_command_req_o`` after a denied write. Controls: the
                    frontdoor program of c sets bit c at the same direct read and shows
                    one program command at the tap (else ``CHK-HOOK FAIL``); the read
                    address error flag reads 1 before the denied status write (else
                    ``CHK-HOOK FAIL``); at the end of the leaf the pattern of each
                    denied shadow write, ``EFUSE_READ_CTRL``, ``EFUSE_PROGRAM_ADDR`` or
                    ``EFUSE_READ_ADDR`` write and status write, written through the
                    frontdoor, changes the readback
                    (``CTRL-JTAG-DENY-WRITE``): for the status write the flag is set
                    again by an out-of-range read, reads 1, and the frontdoor clear
                    makes it read 0.
  CHK-JTAG-TOKEN    with every DBG_1 and DBG_2 bit of ``FEAT_CTRL`` at 0 (register and
                    probe), a JTAG write of ``TOKEN_T1`` into the SIP array and a go
                    give the SIP match 0x15 at a frontdoor read. Every JTAG poll of
                    the match register after a go reads Idle or the code of that go,
                    from the first read on: a start clears the retained digest
                    validity, so the compare returns idle until the new digest is
                    available (``hw/sys/sep/doc/token_processing.adoc:108-111``).
  CHK-JTAG-CONCURRENT  the concurrent pair, after every other graded access and before
                    the deny-write controls: JTAG response SLVERR, JTAG read data
                    0xBADCAB1E, frontdoor data equal to the staged word.
  CHK-JTAG-SHIM-DENY  a JTAG read and a JTAG write of the drawn addresses (the shim
                    window, a page word outside the MMR window, or an address outside
                    the page and the shim window), and one JTAG write to
                    ``EFUSE_BANK_INIT_TIME`` on every seed, answer SLVERR
                    (``hw/ip/efuse/doc/architecture.adoc:406-408``: accesses outside
                    the MMR space are blocked with an SLVERR response), and the read
                    returns the read data 0xBADCAB1E
                    (``hw/sys/sep/doc/otp_fuse_controller.adoc:46-51, 165-168``).
  CHK-JTAG-SHIM-DENY-DATA  the frontdoor value of ``EFUSE_BANK_INIT_TIME`` after the two
                    drawn accesses and one JTAG write of the complement of that value
                    to ``EFUSE_BANK_INIT_TIME`` itself equals its value before them: in
                    every drawn state the JTAG port reaches only the MMR token block
                    (``hw/sys/sep/doc/otp_fuse_controller.adoc:161-163``), and the
                    wrapper answers a blocked JTAG access itself with SLVERR, so it
                    reaches no register (``hw/sys/sep/doc/otp_fuse_controller.adoc:46-50``;
                    ``hw/ip/efuse/doc/architecture.adoc:406-408``). The line logs the
                    region of each drawn address (``leg=drawn``). The same compare runs
                    over the attribute leg (``leg=attr``) and over the backpressure leg
                    (``leg=bp``): the frontdoor value after the leg equals the value
                    before it, and each leg writes ``EFUSE_BANK_INIT_TIME`` on every
                    seed. After the READY-hold leg, ``leg=live`` writes the complement
                    of the held value, the data of the denied write, through the
                    frontdoor, requires it back, and requires the held value back after
                    the restore (``hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl:14-18``:
                    ``sw = rw``, 32 bits), so every bit of the frontdoor read moves both
                    ways and the compares can see a write that lands.
  CTRL-JTAG-DENY-DIFF  before the attribute leg and before the backpressure leg, every
                    strobed byte of every denied write of the leg differs from that byte
                    of the held ``EFUSE_BANK_INIT_TIME`` value, and at least one of
                    these writes goes to ``EFUSE_BANK_INIT_TIME``.
  CTRL-JTAG-DENY-IDLE  after the frontdoor read that follows the last denied access,
                    for W clocks of ``clk_i``, back-to-back frontdoor reads of
                    ``EFUSE_PROGRAM_CTRL``
                    read ``program_busy`` 0 and ``program_done`` and ``program_status``
                    as the control program of c left them, so no program started in
                    the window that the p read grades
                    (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:82-97``: done is
                    cleared only by an accepted go). The line logs the poll count and W.
  CHK-JTAG-ALLOW-RESP  every JTAG access to the token block in its RDL direction (the
                    token words, ``TOKEN_EOP`` writes and the match registers) answers
                    OKAY in the drawn restricted state: JTAG may reach the token block
                    there, and only the other JTAG accesses answer SLVERR
                    (``hw/sys/sep/doc/otp_fuse_controller.adoc:161-168``;
                    ``hw/ip/efuse/doc/architecture.adoc:406-408``). The raw code is
                    compared, so EXOKAY fails (AMBA AXI IHI 0022 Issue E, A3.4.4:
                    OKAY is the response of a normal access that succeeds, and
                    EXOKAY answers only an exclusive access; the JTAG port is
                    AXI4-Lite, ``otp_fuse_controller.adoc:533-534``). One line per access; the match polls, the word
                    read-backs and the token presentations give one line per group
                    with ``accesses`` and ``non_okay``.

  CHK-JTAG-ATTR     after the end of the held matches, on a seeded stream of its own:
                    a drawn token word, written with ``AxPROT`` 0b101 and then with
                    the strobes 0x8, 0x1 and two drawn partial strobes (each at the
                    address of its lowest strobed byte, with drawn ``AxPROT``),
                    completes each write and reads back after each write with only
                    the strobed bytes replaced; every strobed byte is non-zero and
                    differs from the byte it replaces (``CTRL-JTAG-ATTR-DIFF``, logged
                    before each strobed write) (AMBA AXI IHI 0022 write strobes;
                    ``hw/ip/efuse/regs/efuse_mmr.rdl``: the token words are
                    ``sw = rw``). Interleaved denied accesses with
                    drawn ``AxPROT``: a read at byte offset 3 and three to five drawn
                    reads (offset 0 to 3) or writes (drawn strobe) of the shim window,
                    a page word outside the MMR window (reads only) or an address
                    outside the page and the shim window, and one write above the
                    shim window with address bits 30 and 24 set. After them, on every
                    seed, three denied accesses to ``EFUSE_BANK_INIT_TIME`` in the shim
                    window: a write with a drawn partial strobe and a read at a drawn
                    offset 1 to 3, each with a drawn ``AxPROT`` other than 0b010, and a
                    read at offset 0 with ``AxPROT`` 0b010. A read at offset o answers
                    SLVERR with bytes o to 3 of 0xBADCAB1E, a write answers SLVERR
                    (``hw/sys/sep/doc/otp_fuse_controller.adoc:165-168``).
  CTRL-JTAG-ATTR-PINS  each AW, W and AR handshake of the attribute leg on the j_axi
                    pins carries the byte address, ``AxPROT`` and strobe that the leg
                    drew for it, in issue order, with no request missing or added.
  CHK-JTAG-BP       a pipeline of eight JTAG reads with RREADY held low for 16 cycles
                    after the first RVALID (seven denied, then the token word), and one
                    of eight writes with BREADY held the same way (seven denied, the
                    third of them to ``EFUSE_BANK_INIT_TIME`` on every seed, then
                    a full write of a drawn word to the token word): every access
                    completes, each denied read answers SLVERR with 0xBADCAB1E, each
                    denied write SLVERR, the token read returns the word the attribute
                    leg left, and an aligned read after the writes returns the drawn
                    word.
  CTRL-JTAG-BP-HOLD  on the j_axi pins at least two reads and two writes of the
                    pipelines were outstanding together, and an R and a B response
                    waited on the held READY for at least the 16 cycles of the hold.
  INFO-JTAG-BP-STALL  the cycles AWVALID, WVALID and ARVALID waited on a low READY in
                    the two pipelines: AXI lets a slave accept or stall, so no stall
                    count is graded.
  CHK-EFUSE-JTAG-RDHOLD  after the backpressure leg, on a seeded stream of its own:
                    the LSU writes a distinct drawn word to each of five distinct
                    drawn ``RMA_SIP_TOKEN_I`` words, then five JTAG reads, one per
                    word in a fixed order, are in flight with RREADY held low for
                    64 cycles after the first RVALID; every read completes and the
                    reads return the staged words in issue order
                    (``hw/ip/efuse/regs/efuse_mmr.rdl``: ``sw = rw``; AXI4-Lite has
                    no ID, IHI 0022 A6.2).
  CHK-EFUSE-JTAG-WRHOLD  five JTAG writes of further distinct drawn words, one per
                    token word in the same order, are in flight with BREADY held the
                    same way; every write completes, exactly five B handshakes show
                    on the j_axi pins (IHI 0022: one write response per write
                    transaction), and an LSU read of each word returns its write. A
                    write lost, answered twice or sent to the wrong word fails.
  CTRL-EFUSE-JTAG-HOLD  on the j_axi pins at least five reads and five writes were
                    outstanding together (the four response slots of the JTAG access
                    demultiplexer and the controller multiplexer, plus one), a
                    response waited on READY for at least the 64 cycles of the hold on
                    each channel, and after the release at least four R
                    and four B handshakes came on consecutive clocks: the APB bridge
                    answers one access at a time, so the third and fourth were held
                    below the demultiplexer spill; the pins do not show in which
                    register. The target-side READY is not probed. ``INFO-EFUSE-JTAG-HOLD`` logs the R and B handshake
                    clocks, and ``CTRL-EFUSE-JTAG-RESTORE`` requires the LSU read of
                    every touched token word to return its value from before the leg.

The plan draws the result of the go (Match or Mismatch, equal weight) and builds the
array content that gives it, so the go golden varies over seeds. The other value
shows in the same leaf: after a Mismatch go, the CHK-JTAG-TOKEN Match; after a SIP
Match go, the ``TOKEN_OTHER`` Mismatch that step 13 polls before ``TOKEN_T1`` (a
missing 0x2a fails CHK-JTAG-TOKEN); after a chiplet Match go, the end-of-leaf
``TOKEN_OTHER`` Mismatch, graded as ``CTRL-JTAG-MATCH-END``. Step 13 polls the
``TOKEN_OTHER`` Mismatch unless the SIP go of the leaf gave a Mismatch, so a leaf
whose go is on the chiplet channel runs it too: the 0x15 of CHK-JTAG-TOKEN always
follows a known 0x2a on the SIP channel.

A match read of a channel with no go since power-on logs ``INFO-JTAG-MATCH-NOGO``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from itertools import zip_longest

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_axi_chan_mon import SepAxiChanMon
from env.sep_chk_log import SepChkLog
from env.sep_decode_resp import sep_map_row
from env.sep_efuse_bank_watch import SepShimCmdMonitor
from env.sep_efuse_image import LC_FIELD_MASK, LC_WORD_IDX, SHADOW_BASE, lc_encode
from env.sep_efuse_plan import (
    CH_CHIPLET,
    CH_SEC_DIS,
    CH_SIP,
    CODE_IDLE,
    CODE_MATCH,
    CODE_MISMATCH,
    DBG1_MASK,
    DBG2_MASK,
    GO_MASK,
    MATCH_ADDR,
    MATCH_STATUS_MASK,
    PROGRAM_ADDR_ADDR,
    PROGRAM_CTRL_ADDR,
    READ_ADDR_ADDR,
    READ_CTRL_ADDR,
    STATUS_ADDR,
    TOKEN_ARRAY_ADDR,
    TOKEN_EOP_ADDR,
    TOKEN_OTHER,
    TOKEN_T1,
    SepEfusePlan,
    field_word,
    lc_state_class,
    match_code,
    plan,
    program_addr_word,
    program_ctrl_word,
    read_addr_word,
    read_ctrl_word,
    require_addr_readback,
    token_words,
    words_token,
)
from env.sep_efuse_test_lib import (
    SenseClock,
    SepEfuseFd,
    bit,
    direct_word,
    hook_fail,
    sample_jtag_requests,
)
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import RESP_SLVERR, OcahAxiPipelineOp
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL, SEP_LIFECYCLE_CTRL, RegBlock, register_fields, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq

TEST = "sep_efuse_jtag_access_rand_test"

FEAT_CTRL = SEP_LIFECYCLE_CTRL.addr("FEAT_CTRL")
DBG_MASK = DBG1_MASK | DBG2_MASK
M32 = 0xFFFF_FFFF
OKAY = 0
# hw/ip/efuse/doc/architecture.adoc:406-408: in a restricted state a SEP JTAG access
# outside the MMR space is blocked with an SLVERR response.
DENY_RESP = RESP_SLVERR
# hw/sys/sep/doc/otp_fuse_controller.adoc:157-168: in a restricted state every JTAG access
# to the shadow registers, the interface control registers and the SHIM completes with
# SLVERR and read data 0xBADCAB1E.
DENY_RDATA = 0xBADCAB1E
READ_ADDR_ERROR = EFUSE_INTERFACE_CTRL.field_mask(
    "EFUSE_INTERFACE_CTRL_STATUS", "efuse_read_addr_error"
)
PROGRAM_DONE = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_done")
PROGRAM_BUSY = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_busy")
PROGRAM_STATUS = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_status")
# RW fields that hold a written value, per register of the frontdoor deny control
# (efuse_read_go is RW 1P).
CTRL_RW = {
    "EFUSE_READ_CTRL": EFUSE_INTERFACE_CTRL.field_mask("EFUSE_READ_CTRL", "read_enable"),
    "EFUSE_PROGRAM_ADDR": EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_ADDR", "efuse_addr"),
    "EFUSE_READ_ADDR": EFUSE_INTERFACE_CTRL.field_mask("EFUSE_READ_ADDR", "efuse_addr"),
}
# The first bit address past the 256 words of 32 bits.
OUT_OF_RANGE_BIT = 8192
# W = W_MULT x the measured sense time (test parameter).
W_MULT = 2
MATCH_READS = 400
SENSE_BOUND = 20_000
# The eFuse page (control, MMR and MAP windows) and the MMR window, from the SEP map.
EFUSE_PAGE_LO = sep_map_row(sym("SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_REG_MAP_BASE_ADDR")).base
EFUSE_PAGE_HI = sep_map_row(sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_REG_MAP_BASE_ADDR")).end + 1
MMR_ROW = sep_map_row(sym("SEP_EFUSE_WRAP_EFUSE_MMR_REG_MAP_BASE_ADDR"))
# The SEP address map, and so the JTAG address, is 32 bits wide.
ADDR_END = 1 << 32
SHIM_BLOCK = RegBlock("SEP_EXTERNAL_EFUSE_SHIM_CTRL")
SHIM_REG = "EFUSE_BANK_INIT_TIME"
SHIM_REG_ADDR = SHIM_BLOCK.addr(SHIM_REG)
SHIM_LO = sym("SEP_EXTERNAL_EFUSE_SHIM_CTRL_REG_MAP_BASE_ADDR")
SHIM_HI = SHIM_LO + sym("SEP_EXTERNAL_EFUSE_SHIM_CTRL_REG_MAP_SIZE")
# Byte spans [lo, hi) of the denied JTAG targets other than the planned accesses: the
# page outside the MMR window, and every address outside the page and the shim window.
DENY_SPANS = {
    "page": ((EFUSE_PAGE_LO, MMR_ROW.base), (MMR_ROW.end + 1, EFUSE_PAGE_HI)),
    "outside": (
        (0, EFUSE_PAGE_LO),
        (EFUSE_PAGE_HI, SHIM_LO),
        (SHIM_HI, ADDR_END),
    ),
}

# The attribute and backpressure legs draw from their own salted stream, so the plan
# draws keep their values.
ATTR_SALT = 0x4A41_5452
# Contiguous byte strobes short of the full word; the VIP issues each one at the
# address of its lowest strobed byte.
PARTIAL_STRB = (0x1, 0x2, 0x4, 0x8, 0x3, 0x6, 0xC, 0x7, 0xE)
FULL_STRB = 0xF
# AxPROT: the VIP default (non-secure data, unprivileged) and its bitwise inverse.
PROT_DEFAULT = 0b010
PROT_FLIP = 0b101
# Address bits that a denied write sets above the shim window, outside the page and the
# shim window; the token word address has both clear.
HIGH_ADDR_BITS = (1 << 30) | (1 << 24)
# Accesses in flight per backpressure pipeline, and the cycles RREADY or BREADY stays
# low after the first RVALID or BVALID.
BP_ACCESSES = 8
BP_HOLD = 16
# The write of the backpressure pipeline that goes to SHIM_REG_ADDR on every seed: two
# denied writes are ahead of it while BREADY is held low.
BP_SHIM_SLOT = 2
# Fewest requests of one pipeline outstanding together on the j_axi pins.
BP_MIN_DEPTH = 2
# READY-hold leg on the token block. Between the j_axi pins and the token registers,
# the JTAG access demultiplexer of the eFuse wrapper holds two R and two B responses
# in its slave-side spill registers after it retires them, so it admits two more
# accesses; the controller multiplexer holds those two in its master-side spill
# registers (axi_lite_demux SpillR/SpillB, axi_lite_mux SpillR/SpillB, MaxTrans 2).
# One access more than those four response slots leaves a request waiting at the
# demultiplexer.
HOLD_SLOTS = 4
HOLD_ACCESSES = HOLD_SLOTS + 1
# After the release only held responses can reach the pins on consecutive clocks:
# a response that is not yet held needs a new APB access first. A run of
# HOLD_SLOTS handshakes shows two responses held below the demultiplexer spill.
HOLD_RUN = HOLD_SLOTS
# Cycles RREADY or BREADY stays low after the first RVALID or BVALID: well past the
# time the four requests that the response slots admit take to reach the token
# registers and answer.
HOLD_CYCLES = 64
# The READY-hold leg draws from its own salted stream.
HOLD_SALT = 0x4A48_4C44


def _shim_addr(p: SepEfusePlan, op: str) -> int:
    """One 8-byte-aligned denied address: the shim window, a page word outside the MMR
    window, or an address outside the page and the shim window. The shim control model
    decodes address bits [2:0] and answers SLVERR when bit 2 is set, so an aligned
    address that reached the shim would answer OKAY, and only the filter gives the error."""
    region = p.draw.choice(f"shim_{op}_region", ("shim", *DENY_SPANS))
    if region == "shim":
        return p.draw.put(f"shim_{op}_addr", SHIM_REG_ADDR)
    lo, hi = p.draw.choice(f"shim_{op}_span", DENY_SPANS[region])
    return 8 * p.draw.randrange(f"shim_{op}_dword", -(-lo // 8), hi // 8)


def _deny_region(addr: int) -> str:
    """The region of a denied address: ``shim``, ``page`` or ``outside``."""
    if SHIM_LO <= addr < SHIM_HI:
        return "shim"
    if EFUSE_PAGE_LO <= addr < EFUSE_PAGE_HI:
        return "page"
    return "outside"


def _byte_mask(strb: int) -> int:
    return sum(0xFF << (8 * i) for i in range(4) if strb >> i & 1)


def _differ_bytes(data: int, strb: int, held: int) -> int:
    """``data`` with every strobed byte that equals the byte of ``held`` inverted."""
    for i in range(4):
        if strb >> i & 1 and not (data ^ held) >> (8 * i) & 0xFF:
            data ^= 0xFF << (8 * i)
    return data


def _low_lane(strb: int) -> int:
    """The lowest strobed byte lane."""
    return (strb & -strb).bit_length() - 1


def _req_text(req: tuple[int | None, ...] | None) -> str:
    """A sampled request: address/AxPROT or the strobe, X for an unknown field."""
    if req is None:
        return "none"
    return "/".join("X" if v is None else f"0x{v:x}" for v in req)


def _nonzero_bytes(rng: SepSeededRng) -> int:
    """A 32-bit word with no zero byte."""
    return sum(rng.randrange(1, 256) << (8 * i) for i in range(4))


def _attr_deny_addr(rng: SepSeededRng, op: str) -> int:
    """One word address that the JTAG filter denies in a restricted state: the shim
    window, a page word outside the MMR window (reads only, so no denied write can
    reach a shadow word), or an address outside the page and the shim window."""
    region = rng.choice(("shim", "page", "outside") if op == "rd" else ("shim", "outside"))
    if region == "shim":
        return SHIM_REG_ADDR
    lo, hi = rng.choice(DENY_SPANS[region])
    return 4 * rng.randrange(-(-lo // 4), hi // 4)


def _attr_draw(seed: int) -> dict:
    """Draws of the attribute leg and the backpressure leg.

    The token word gets a full write of ``base`` with ``PROT_FLIP``, then four partial
    writes (strobes 0x8 and 0x1 and two drawn), each read back, interleaved with denied
    accesses: one read at byte offset 3, three to five drawn reads (offset 0 to 3)
    or writes (drawn strobe), and one write (drawn strobe) above the shim window with
    ``HIGH_ADDR_BITS`` set. Each of these accesses draws its AxPROT. The last three steps
    are denied accesses to ``SHIM_REG_ADDR``, so every seed has them whatever the region
    draws give: a partial-strobe write and a read at offset 1 to 3, both with an AxPROT
    other than ``PROT_DEFAULT``, and a plain aligned read. Every byte written to the
    token word is non-zero, so a write that ignored WSTRB would clear a byte, and every
    strobed byte is redrawn until it differs from the byte it replaces, so a write that
    did not land shows at the read-back. The
    backpressure leg reads ``BP_ACCESSES - 1`` denied words and the token word, then
    writes ``BP_ACCESSES - 1`` denied words and ``final`` to the token word; the denied
    write at ``BP_SHIM_SLOT`` goes to ``SHIM_REG_ADDR`` whatever its address draw gives.
    ``_shim_leg_deny_data`` inverts each strobed byte of a denied write that equals the
    held byte of the shim register.
    """
    rng = SepSeededRng(seed ^ ATTR_SALT)
    ch = rng.choice((CH_SIP, CH_CHIPLET))
    index = rng.randrange(0, 8)
    strobes = [0x8, 0x1] + [rng.choice(PARTIAL_STRB) for _ in range(2)]
    rng.shuffle(strobes)
    steps: list[dict] = [
        {
            "kind": "token",
            "strb": s,
            "data": _nonzero_bytes(rng),
            "wprot": rng.randrange(0, 8),
            "rprot": rng.randrange(0, 8),
        }
        for s in strobes
    ]
    steps.append(
        {
            "kind": "deny",
            "op": "rd",
            "addr": _attr_deny_addr(rng, "rd"),
            "off": 3,
            "prot": rng.randrange(0, 8),
        }
    )
    for _ in range(rng.randrange(3, 6)):
        op = rng.choice(("rd", "wr"))
        step = {
            "kind": "deny",
            "op": op,
            "addr": _attr_deny_addr(rng, op),
            "prot": rng.randrange(0, 8),
        }
        if op == "rd":
            step["off"] = rng.randrange(0, 4)
        else:
            step["strb"] = rng.choice((*PARTIAL_STRB, FULL_STRB))
            step["data"] = rng.getrandbits(32)
        steps.append(step)
    hi_lo, hi_hi = DENY_SPANS["outside"][-1]
    steps.append(
        {
            "kind": "deny",
            "op": "wr",
            "addr": 4 * rng.randrange(-(-hi_lo // 4), hi_hi // 4) | HIGH_ADDR_BITS,
            "prot": rng.randrange(0, 8),
            "strb": rng.choice((*PARTIAL_STRB, FULL_STRB)),
            "data": rng.getrandbits(32),
        }
    )
    rng.shuffle(steps)
    base = _nonzero_bytes(rng)
    cur = base
    for st in steps:
        if st["kind"] != "token":
            continue
        data = st["data"]
        for i in range(4):
            if st["strb"] >> i & 1:
                b = data >> (8 * i) & 0xFF
                while b == cur >> (8 * i) & 0xFF:
                    b = rng.randrange(1, 256)
                data = (data & ~(0xFF << (8 * i))) | (b << (8 * i))
        st["data"] = data
        mask = _byte_mask(st["strb"])
        cur = (cur & ~mask & M32) | (data & mask)
    draw = {
        "ch": ch,
        "index": index,
        "addr": TOKEN_ARRAY_ADDR[ch][index],
        "base": base,
        "steps": steps,
        "bp_rd": [
            (_attr_deny_addr(rng, "rd"), rng.randrange(0, 8)) for _ in range(BP_ACCESSES - 1)
        ],
        "bp_wr": [
            (_attr_deny_addr(rng, "wr"), rng.getrandbits(32), rng.randrange(0, 8))
            for _ in range(BP_ACCESSES - 1)
        ],
        "final": _nonzero_bytes(rng),
    }
    _, data, prot = draw["bp_wr"][BP_SHIM_SLOT]
    draw["bp_wr"][BP_SHIM_SLOT] = (SHIM_REG_ADDR, data, prot)
    other_prot = [p for p in range(8) if p != PROT_DEFAULT]
    shim = {"kind": "deny", "addr": SHIM_REG_ADDR}
    steps += [
        {
            **shim,
            "op": "wr",
            "prot": rng.choice(other_prot),
            "strb": rng.choice(PARTIAL_STRB),
            "data": rng.getrandbits(32),
        },
        {**shim, "op": "rd", "prot": rng.choice(other_prot), "off": rng.randrange(1, 4)},
        {**shim, "op": "rd", "prot": PROT_DEFAULT, "off": 0},
    ]
    return draw


def _hold_depth(beats, req: str, rsp: str) -> int:
    """Most ``req`` handshakes outstanding without a ``rsp`` handshake on the pins.

    A response retires before a request of the same clock counts, so a request and a
    response on one edge never raise the depth.
    """
    depth = top = 0
    for clk in sorted({b.clk for b in beats}):
        on_clk = [b.ch for b in beats if b.clk == clk]
        depth -= on_clk.count(rsp)
        depth += on_clk.count(req)
        top = max(top, depth)
    return top


def _hold_run(beats, rsp: str) -> tuple[int, list[int]]:
    """Longest run of ``rsp`` handshakes on consecutive clocks, and every handshake clock."""
    clks = sorted({b.clk for b in beats if b.ch == rsp})
    run = best = 0
    for k, clk in enumerate(clks):
        run = run + 1 if k and clk == clks[k - 1] + 1 else 1
        best = max(best, run)
    return best, clks


def _field_bits(addr: int) -> int:
    """Mask of the RDL field bits of a register."""
    _width, fields = register_fields(addr)
    return sum(((1 << f.width) - 1) << f.lsb for f in fields)


@pyuvm.test()
class sep_efuse_jtag_access_rand_test(sep_base_test):
    """In a restricted state JTAG reaches only the token block; a denied shadow or
    interface-control access leaves its target unchanged; a shim-window, page or outside
    access answers an error."""

    required_evidence = (
        "CHK-JTAG",
        "CHK-JTAG-TOKEN",
        "CHK-JTAG-CONCURRENT",
        "CHK-JTAG-SHIM-DENY",
        "CHK-JTAG-SHIM-DENY-DATA",
        "CHK-JTAG-ALLOW-RESP",
        "CHK-JTAG-ATTR",
        "CHK-JTAG-BP",
        "CHK-EFUSE-JTAG-RDHOLD",
        "CHK-EFUSE-JTAG-WRHOLD",
    )

    # -- helpers -------------------------------------------------------------

    async def _jrd(self, addr: int) -> tuple[int, int]:
        resp, data = await self.jtag_axil_op(write=False, addr=addr)
        return resp, data & M32

    async def _jwr(self, addr: int, data: int) -> int:
        resp, _ = await self.jtag_axil_op(write=True, addr=addr, wdata=data)
        return resp

    async def _jtag_poll(self, ch: str, want: int) -> tuple[int | None, list[int], list[int]]:
        """JTAG reads of the match register of ``ch`` until ``want``; Idle keeps the poll."""
        codes: list[int] = []
        resps: list[int] = []
        for _ in range(MATCH_READS):
            resp, data = await self._jrd(MATCH_ADDR[ch])
            code = data & MATCH_STATUS_MASK
            codes.append(code)
            resps.append(resp)
            if code == want:
                return code, codes, resps
        return None, codes, resps

    async def _feat_dbg(self) -> tuple[int, int]:
        reg = await self.fd.rd64(FEAT_CTRL)
        return reg, self.rd_known(cocotb.top.lcc_feat_ctrl_probe_o)

    def _jtag_line(self, ok: bool, acc: dict, exp: str, resp: int, **extra) -> None:
        self.chk.ok(
            "JTAG",
            ok,
            state=self.state,
            op=acc["op"],
            tgt=acc["cls"],
            addr=f"0x{acc['addr']:08x}",
            exp=exp,
            resp=resp,
            **extra,
        )

    def _allow_resp(self, acc: dict, resp: int) -> None:
        """CHK-JTAG-ALLOW-RESP: a token-block access answers OKAY."""
        self.chk.ok(
            "JTAG-ALLOW-RESP",
            resp == OKAY,
            state=self.state,
            op=acc["op"],
            tgt=acc["cls"],
            addr=f"0x{acc['addr']:08x}",
            resp=resp,
            exp_resp=OKAY,
        )

    def _allow_group(self, group: str, resps: list[int]) -> None:
        """CHK-JTAG-ALLOW-RESP over a group of token-block accesses: each answers OKAY."""
        non_okay = [r for r in resps if r != OKAY]
        self.chk.ok(
            "JTAG-ALLOW-RESP",
            bool(resps) and not non_okay,
            state=self.state,
            group=group,
            accesses=len(resps),
            non_okay=len(non_okay),
            bad_resps=non_okay[:4],
            exp_resp=OKAY,
        )

    # -- denied accesses -----------------------------------------------------

    async def _denied(self, acc: dict) -> None:
        addr = acc["addr"]
        mask = M32 if acc["cls"] == "shadow" else _field_bits(addr)
        before = await self.fd.rd(addr)
        if acc.get("reg") == "EFUSE_INTERFACE_CTRL_STATUS" and acc["op"] == "wr":
            if not before & READ_ADDR_ERROR:
                hook_fail(
                    self.chk,
                    reason="efuse_read_addr_error is 0 before the denied status write",
                    status=f"0x{before:08x}",
                )
        data_ok: int | str = "na"
        rdata: dict[str, str] = {}
        if acc["op"] == "wr":
            resp = await self._jwr(addr, acc["data"])
        else:
            resp, data = await self._jrd(addr)
            data_ok = int(data == DENY_RDATA)
            rdata = {"data": f"0x{data:08x}"}
        after = await self.fd.rd(addr)
        unchanged = before & mask == after & mask
        self._jtag_line(
            unchanged and resp == DENY_RESP and data_ok != 0,
            acc,
            "deny",
            resp,
            data_ok=data_ok,
            target_unchanged=int(unchanged),
            before=f"0x{before & mask:08x}",
            after=f"0x{after & mask:08x}",
            rsvd=f"0x{after & ~mask & M32:x}",
            wdata=f"0x{acc.get('data', 0):08x}" if acc["op"] == "wr" else "na",
            **rdata,
        )

    async def _shim_deny(self) -> None:
        """CHK-JTAG-SHIM-DENY: the JTAG read and the JTAG write of the drawn denied
        addresses answer SLVERR (``hw/ip/efuse/doc/architecture.adoc:406-408``: in a
        restricted state a SEP JTAG access outside the MMR space is blocked with an
        SLVERR response), and the JTAG read returns ``DENY_RDATA``
        (``hw/sys/sep/doc/otp_fuse_controller.adoc:46-51, 165-168``).
        CHK-JTAG-SHIM-DENY-DATA: the frontdoor value of ``EFUSE_BANK_INIT_TIME`` after
        the two drawn accesses and one JTAG write of its complement to
        ``SHIM_REG_ADDR`` equals its value before them
        (``otp_fuse_controller.adoc:161-163``: in a restricted state the JTAG port
        reaches only the MMR token block; ``:46-50``: the wrapper answers a blocked access
        itself). The write to ``SHIM_REG_ADDR`` runs on every seed, so the check does
        not depend on the drawn regions; its response joins CHK-JTAG-SHIM-DENY.
        """
        s = self.shim_draw
        before_resp, before = await self.fd.rd_graded_by_data(SHIM_REG_ADDR)
        rd_resp, rd_data = await self._jrd(s["rd_addr"])
        wr_resp = await self._jwr(s["wr_addr"], s["wdata"])
        reg_wdata = ~before & M32
        reg_wr_resp = await self._jwr(SHIM_REG_ADDR, reg_wdata)
        after_resp, after = await self.fd.rd_graded_by_data(SHIM_REG_ADDR)
        self.chk.ok(
            "JTAG-SHIM-DENY",
            rd_resp == DENY_RESP
            and wr_resp == DENY_RESP
            and reg_wr_resp == DENY_RESP
            and rd_data == DENY_RDATA,
            state=self.state,
            rd_addr=f"0x{s['rd_addr']:08x}",
            rd_region=_deny_region(s["rd_addr"]),
            rd_resp=rd_resp,
            rd_data=f"0x{rd_data:08x}",
            wr_addr=f"0x{s['wr_addr']:08x}",
            wr_region=_deny_region(s["wr_addr"]),
            wr_resp=wr_resp,
            wdata=f"0x{s['wdata']:08x}",
            reg_wr_resp=reg_wr_resp,
        )
        self.chk.ok(
            "JTAG-SHIM-DENY-DATA",
            before_resp == OKAY and after_resp == OKAY and after == before,
            state=self.state,
            leg="drawn",
            reg=SHIM_REG,
            reg_addr=f"0x{SHIM_REG_ADDR:08x}",
            fd_before=f"0x{before:08x}",
            fd_before_resp=before_resp,
            fd_after=f"0x{after:08x}",
            fd_after_resp=after_resp,
            rd_region=_deny_region(s["rd_addr"]),
            wr_region=_deny_region(s["wr_addr"]),
            reg_wdata=f"0x{reg_wdata:08x}",
        )

    async def _shim_leg_deny_data(
        self, leg: str, run: Callable[[], Awaitable[None]], held: tuple[int, int]
    ) -> tuple[int, int]:
        """CHK-JTAG-SHIM-DENY-DATA over the leg ``run``: the frontdoor read of
        ``SHIM_REG_ADDR`` after the leg returns the value of the read before it
        (``hw/sys/sep/doc/otp_fuse_controller.adoc:161-168``: in a restricted state no
        JTAG access reaches the SHIM).

        ``held`` is (response code, data) of the read before the leg; the read after it
        is returned, so the next leg starts from it. CTRL-JTAG-DENY-DIFF: every strobed
        byte of each denied write of the leg differs from the held byte, so a write
        that lands moves the value, and at least one write goes to ``SHIM_REG_ADDR``.
        """
        a = self.attr
        before_resp, before = held
        if leg == "attr":
            steps = [st for st in a["steps"] if st["kind"] == "deny" and st["op"] == "wr"]
            for st in steps:
                st["data"] = _differ_bytes(st["data"], st["strb"], before)
            writes = [(st["addr"], st["strb"], st["data"]) for st in steps]
        else:
            a["bp_wr"] = [
                (addr, _differ_bytes(data, FULL_STRB, before), prot)
                for addr, data, prot in a["bp_wr"]
            ]
            writes = [(addr, FULL_STRB, data) for addr, data, _ in a["bp_wr"]]
        shim_writes = [f"0x{s:x}/0x{d:08x}" for addr, s, d in writes if addr == SHIM_REG_ADDR]
        same = [
            f"0x{addr:08x}:0x{s:x}/0x{d:08x}"
            for addr, s, d in writes
            if any(s >> i & 1 and not (d ^ before) >> (8 * i) & 0xFF for i in range(4))
        ]
        self.chk.ctrl(
            "JTAG-DENY-DIFF",
            bool(shim_writes) and not same,
            state=self.state,
            leg=leg,
            held=f"0x{before:08x}",
            denied_writes=len(writes),
            shim_writes=shim_writes,
            same=same,
        )
        await run()
        after_resp, after = await self.fd.rd_graded_by_data(SHIM_REG_ADDR)
        self.chk.ok(
            "JTAG-SHIM-DENY-DATA",
            before_resp == OKAY and after_resp == OKAY and after == before,
            state=self.state,
            leg=leg,
            reg=SHIM_REG,
            reg_addr=f"0x{SHIM_REG_ADDR:08x}",
            fd_before=f"0x{before:08x}",
            fd_before_resp=before_resp,
            fd_after=f"0x{after:08x}",
            fd_after_resp=after_resp,
            shim_writes=shim_writes,
        )
        return after_resp, after

    async def _shim_live(self) -> None:
        """CHK-JTAG-SHIM-DENY-DATA, ``leg=live``: a frontdoor write of the complement of
        the held value, the data of the denied JTAG write, reads back at
        ``SHIM_REG_ADDR``, and so does the held value after the restore
        (``hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl:14-18``: ``sw = rw``, 32 bits).
        The access restriction is on the JTAG port
        (``hw/sys/sep/doc/otp_fuse_controller.adoc:157-168``), so the frontdoor write is
        legal in every drawn state.

        The register is a wait count of fuse commands, so no fuse command starts between
        the write and the restore.
        """
        held_resp, held = await self.fd.rd_graded_by_data(SHIM_REG_ADDR)
        wdata = ~held & M32
        wr_resp = await self.fd.wr_graded_by_readback(SHIM_REG_ADDR, wdata)
        back_resp, back = await self.fd.rd_graded_by_data(SHIM_REG_ADDR)
        restore_resp = await self.fd.wr_graded_by_readback(SHIM_REG_ADDR, held)
        end_resp, end = await self.fd.rd_graded_by_data(SHIM_REG_ADDR)
        resps = [held_resp, wr_resp, back_resp, restore_resp, end_resp]
        self.chk.ok(
            "JTAG-SHIM-DENY-DATA",
            all(r == OKAY for r in resps) and back == wdata and end == held,
            state=self.state,
            leg="live",
            reg=SHIM_REG,
            reg_addr=f"0x{SHIM_REG_ADDR:08x}",
            fd_held=f"0x{held:08x}",
            fd_wdata=f"0x{wdata:08x}",
            fd_back=f"0x{back:08x}",
            fd_restored=f"0x{end:08x}",
            resps=resps,
        )

    async def _deny_idle_window(self, w: int, pg: int) -> None:
        """CTRL-JTAG-DENY-IDLE: back-to-back frontdoor reads of ``EFUSE_PROGRAM_CTRL``
        for ``w`` clocks of ``clk_i``, after the frontdoor read that follows the last
        denied access, read ``program_busy`` 0 and ``program_done`` and
        ``program_status`` as the control program ``pg`` left them."""
        clk = cocotb.top.clk_i
        clocks = 0

        async def _count() -> None:
            nonlocal clocks
            while True:
                await RisingEdge(clk)
                clocks += 1

        counter = cocotb.start_soon(_count())
        want = pg & (PROGRAM_DONE | PROGRAM_STATUS)
        polls, bad = 0, []
        while clocks < w:
            v = await self.fd.rd(PROGRAM_CTRL_ADDR)
            polls += 1
            if v & (PROGRAM_BUSY | PROGRAM_DONE | PROGRAM_STATUS) != want:
                bad.append(f"poll{polls}@{clocks}=0x{v:08x}")
        counter.kill()
        self.chk.ctrl(
            "JTAG-DENY-IDLE",
            polls > 0 and not bad,
            polls=polls,
            window=w,
            clocks=clocks,
            want=f"0x{want:08x}",
            bad=",".join(bad[:4]) or "none",
        )

    # -- access attributes and backpressure ----------------------------------

    async def _jpipe(self, ops: list[OcahAxiPipelineOp], *, r_hold: int = 0, b_hold: int = 0):
        """The JTAG accesses ``ops`` in flight together; an access with no response
        reports ``timed_out`` and fails the caller's check."""
        return await self.jtag_axil_master().pipeline_result(
            ops,
            r_hold_cycles=r_hold,
            b_hold_cycles=b_hold,
            check_response=False,
            allow_timeout=True,
        )

    async def _attr_op(self, op: OcahAxiPipelineOp):
        """One access of the attribute leg; its request joins the CTRL-JTAG-ATTR-PINS list."""
        if op.direction == "write":
            strb = FULL_STRB if op.strb is None else op.strb
            self.attr_req["aw"].append((op.address + _low_lane(strb), op.prot))
            self.attr_req["w"].append((strb,))
        else:
            self.attr_req["ar"].append((op.address, op.prot))
        return (await self._jpipe([op])).results[0]

    async def _attr_read_token(self, prot: int, want: int, wr_timed_out: bool, **fields) -> None:
        """CHK-JTAG-ATTR: the JTAG write before it completed, and an aligned JTAG read
        of the token word returns ``want``."""
        a = self.attr
        r = await self._attr_op(OcahAxiPipelineOp.read(a["addr"], prot=prot))
        self._allow_resp({"op": "rd", "cls": "token_word", "addr": a["addr"]}, r.resp)
        self.chk.ok(
            "JTAG-ATTR",
            not wr_timed_out and not r.timed_out and r.data == want,
            state=self.state,
            tgt="token_word",
            op="rd",
            addr=f"0x{a['addr']:08x}",
            prot=prot,
            data=f"0x{r.data:08x}",
            want=f"0x{want:08x}",
            timed_out=int(r.timed_out),
            wr_timed_out=int(wr_timed_out),
            **fields,
        )

    async def _attr_leg(self) -> None:
        """JTAG accesses with drawn AxPROT, byte strobes and unaligned addresses.

        CHK-JTAG-ATTR: a token word, written with a full strobe and then with partial
        strobes, completes each write and reads back with only the strobed bytes
        replaced (AMBA AXI IHI 0022,
        write strobes: WSTRB marks the byte lanes that hold valid data; the token words
        are ``sw = rw`` in ``hw/ip/efuse/regs/efuse_mmr.rdl``). A denied read at byte
        offset o answers SLVERR with bytes o to 3 of ``DENY_RDATA``, and a denied
        write answers SLVERR (``hw/sys/sep/doc/otp_fuse_controller.adoc:165-168``: every
        JTAG access outside the token block, whatever its AxPROT, strobe or offset). The
        last three steps put a partial strobe, a non-zero offset and a plain read on the
        shim window on every seed.
        CTRL-JTAG-ATTR-PINS: the j_axi pins carry each request as drawn.
        """
        self.attr_req: dict[str, list] = {"aw": [], "w": [], "ar": []}
        seen: dict[str, list] = {"aw": [], "w": [], "ar": []}
        sampler = cocotb.start_soon(sample_jtag_requests(seen))
        try:
            await self._attr_steps()
        finally:
            sampler.kill()
        diffs = [
            f"{ch}[{k}]:seen={_req_text(got)},want={_req_text(want)}"
            for ch in self.attr_req
            for k, (got, want) in enumerate(zip_longest(seen[ch], self.attr_req[ch]))
            if got != want
        ]
        self.chk.ctrl(
            "JTAG-ATTR-PINS",
            not diffs,
            state=self.state,
            aw=len(seen["aw"]),
            w=len(seen["w"]),
            ar=len(seen["ar"]),
            aw_seen=[_req_text(r) for r in seen["aw"]],
            w_seen=[_req_text(r) for r in seen["w"]],
            ar_seen=[_req_text(r) for r in seen["ar"]],
            diffs=",".join(diffs[:4]) or "none",
        )

    async def _attr_steps(self) -> None:
        """The accesses of the attribute leg in the drawn order, each graded."""
        a = self.attr
        r = await self._attr_op(OcahAxiPipelineOp.write(a["addr"], a["base"], prot=PROT_FLIP))
        self._allow_resp({"op": "wr", "cls": "token_word", "addr": a["addr"]}, r.resp)
        cur = a["base"]
        await self._attr_read_token(PROT_FLIP, cur, r.timed_out, step="base", wprot=PROT_FLIP)
        for st in a["steps"]:
            if st["kind"] == "token":
                mask = _byte_mask(st["strb"])
                lanes = [i for i in range(4) if st["strb"] >> i & 1]
                self.chk.ctrl(
                    "JTAG-ATTR-DIFF",
                    all(0 != st["data"] >> (8 * i) & 0xFF != cur >> (8 * i) & 0xFF for i in lanes),
                    strb=f"0x{st['strb']:x}",
                    wdata=f"0x{st['data']:08x}",
                    cur=f"0x{cur:08x}",
                )
                r = await self._attr_op(
                    OcahAxiPipelineOp.write(
                        a["addr"], st["data"], strb=st["strb"], prot=st["wprot"]
                    )
                )
                self._allow_resp({"op": "wr", "cls": "token_word", "addr": a["addr"]}, r.resp)
                before = cur
                cur = (cur & ~mask & M32) | (st["data"] & mask)
                await self._attr_read_token(
                    st["rprot"],
                    cur,
                    r.timed_out,
                    step="strobe",
                    strb=f"0x{st['strb']:x}",
                    wprot=st["wprot"],
                    wdata=f"0x{st['data']:08x}",
                    before=f"0x{before:08x}",
                )
                continue
            if st["op"] == "rd":
                addr = st["addr"] + st["off"]
                r = await self._attr_op(OcahAxiPipelineOp.read(addr, prot=st["prot"]))
                want = DENY_RDATA >> (8 * st["off"])
                ok = r.resp == DENY_RESP and r.data == want and len(r.data_bytes) == 4 - st["off"]
                extra = {"data": f"0x{r.data:0{2 * (4 - st['off'])}x}", "want": f"0x{want:x}"}
            else:
                addr = st["addr"] + _low_lane(st["strb"])
                r = await self._attr_op(
                    OcahAxiPipelineOp.write(
                        st["addr"], st["data"], strb=st["strb"], prot=st["prot"]
                    )
                )
                ok = r.resp == DENY_RESP
                extra = {"strb": f"0x{st['strb']:x}", "wdata": f"0x{st['data']:08x}"}
            self.chk.ok(
                "JTAG-ATTR",
                ok and not r.timed_out,
                state=self.state,
                tgt="deny",
                op=st["op"],
                addr=f"0x{addr:08x}",
                region=_deny_region(addr),
                prot=st["prot"],
                resp=r.resp,
                timed_out=int(r.timed_out),
                **extra,
            )
        self.attr_cur = cur

    async def _bp_leg(self) -> None:
        """A pipeline of ``BP_ACCESSES`` JTAG reads, then one of writes, under RREADY or
        BREADY held low for ``BP_HOLD`` cycles.

        CHK-JTAG-BP: every access completes; each denied read answers SLVERR with
        ``DENY_RDATA`` and each denied write SLVERR
        (``hw/sys/sep/doc/otp_fuse_controller.adoc:165-168``); the token read in the
        read pipeline returns the word the attribute leg left, and an aligned read
        after the write pipeline returns ``final`` (AXI4-Lite returns the responses of
        one channel in request order, IHI 0022 part B). ``CTRL-JTAG-BP-HOLD``: on the
        j_axi pins at least ``BP_MIN_DEPTH`` reads and ``BP_MIN_DEPTH`` writes were
        outstanding together, and an R and a B response waited on the held READY for at
        least ``BP_HOLD`` clocks.
        ``INFO-JTAG-BP-STALL`` logs the
        cycles AWVALID, WVALID and ARVALID waited on a low READY: AXI lets a slave
        accept or stall, so the stall is not graded.
        """
        a = self.attr
        mon = SepAxiChanMon("j_axi").start()
        try:
            mark = mon.mark()
            ops = [OcahAxiPipelineOp.read(addr, prot=prot) for addr, prot in a["bp_rd"]]
            ops.append(OcahAxiPipelineOp.read(a["addr"], prot=PROT_DEFAULT))
            rd = await self._jpipe(ops, r_hold=BP_HOLD)
            r_wait = mon.waiting_clocks("r")
            ops = [
                OcahAxiPipelineOp.write(addr, data, prot=prot) for addr, data, prot in a["bp_wr"]
            ]
            ops.append(OcahAxiPipelineOp.write(a["addr"], a["final"], prot=PROT_DEFAULT))
            b_before = mon.waiting_clocks("b")
            wr = await self._jpipe(ops, b_hold=BP_HOLD)
            b_wait = mon.waiting_clocks("b") - b_before
            await RisingEdge(cocotb.top.clk_i)
            beats = mon.since(mark)
        finally:
            await mon.stop()
        rd_depth = _hold_depth([b for b in beats if b.ch in ("ar", "r")], "ar", "r")
        wr_depth = _hold_depth([b for b in beats if b.ch in ("aw", "b")], "aw", "b")
        self.chk.ctrl(
            "JTAG-BP-HOLD",
            min(rd_depth, wr_depth) >= BP_MIN_DEPTH and min(r_wait, b_wait) >= BP_HOLD,
            state=self.state,
            rd_depth=rd_depth,
            wr_depth=wr_depth,
            r_wait=r_wait,
            b_wait=b_wait,
            min_depth=BP_MIN_DEPTH,
            hold=BP_HOLD,
        )
        *deny, tok = rd.results
        self._allow_resp({"op": "rd", "cls": "token_word", "addr": a["addr"]}, tok.resp)
        bad = [
            f"0x{addr:08x}:{r.resp}:0x{r.data:08x}"
            for (addr, _), r in zip(a["bp_rd"], deny)
            if r.timed_out or r.resp != DENY_RESP or r.data != DENY_RDATA
        ]
        self.chk.ok(
            "JTAG-BP",
            not bad
            and not tok.timed_out
            and tok.data == self.attr_cur
            and len(deny) == len(a["bp_rd"]),
            state=self.state,
            dir="rd",
            accesses=len(rd.results),
            denied=len(deny),
            denied_bad=",".join(bad) or "none",
            token=f"0x{tok.data:08x}",
            want=f"0x{self.attr_cur:08x}",
            r_hold=BP_HOLD,
        )
        *deny_w, tok_w = wr.results
        self._allow_resp({"op": "wr", "cls": "token_word", "addr": a["addr"]}, tok_w.resp)
        bad = [
            f"0x{addr:08x}:{r.resp}"
            for (addr, _, _), r in zip(a["bp_wr"], deny_w)
            if r.timed_out or r.resp != DENY_RESP
        ]
        after = (await self._jpipe([OcahAxiPipelineOp.read(a["addr"], prot=PROT_DEFAULT)])).results[
            0
        ]
        self._allow_resp({"op": "rd", "cls": "token_word", "addr": a["addr"]}, after.resp)
        self.chk.ok(
            "JTAG-BP",
            not bad
            and not tok_w.timed_out
            and not after.timed_out
            and after.data == a["final"]
            and len(deny_w) == len(a["bp_wr"]),
            state=self.state,
            dir="wr",
            accesses=len(wr.results),
            denied=len(deny_w),
            denied_bad=",".join(bad) or "none",
            token_after=f"0x{after.data:08x}",
            want=f"0x{a['final']:08x}",
            b_hold=BP_HOLD,
        )
        self.chk.info(
            "JTAG-BP-STALL",
            state=self.state,
            ar_stall=rd.ar_stall_cycles,
            aw_stall=wr.aw_stall_cycles,
            w_stall=wr.w_stall_cycles,
        )

    async def _hold_leg(self) -> None:
        """JTAG reads, then writes, of ``HOLD_ACCESSES`` distinct SIP token words in
        flight under RREADY or BREADY held low for ``HOLD_CYCLES`` cycles.

        CHK-EFUSE-JTAG-RDHOLD: the LSU stages a distinct drawn word in each token word,
        and the reads, issued over the words in one fixed order, return the staged
        words in that order (``hw/ip/efuse/regs/efuse_mmr.rdl``: ``RMA_SIP_TOKEN_I``
        is ``sw = rw``, one 32-bit field; AXI4-Lite has no transaction ID, so the
        responses return in issue order, IHI 0022 AXI4-Lite and A6.2).
        CHK-EFUSE-JTAG-WRHOLD: writes of further distinct drawn words to the same
        words, in the same order, all complete, exactly ``HOLD_ACCESSES`` B handshakes
        show on the j_axi pins from the first request to ``HOLD_CYCLES`` clocks after
        the last response, with BREADY high (IHI 0022: one write response per write
        transaction), and an LSU read of each word returns its write. A write lost,
        answered twice or sent to the wrong word fails.
        CTRL-EFUSE-JTAG-HOLD: on the j_axi pins at least ``HOLD_ACCESSES``
        reads and writes were outstanding together, an R and a B response waited on READY
        for at least ``HOLD_CYCLES`` clocks, and after the release at least ``HOLD_RUN`` R
        and B handshakes came on consecutive clocks; the target-side READY is not probed.
        CHK-JTAG-ALLOW-RESP grades every response as OKAY. CTRL-EFUSE-JTAG-RESTORE: every
        touched word reads back its value from before the leg.
        """
        rng = SepSeededRng(self.random_seed() ^ HOLD_SALT)
        index: list[int] = []
        while len(index) < HOLD_ACCESSES:
            k = rng.randrange(0, 8)
            if k not in index:
                index.append(k)
        addrs = [TOKEN_ARRAY_ADDR[CH_SIP][k] for k in index]
        masks = [_field_bits(a) for a in addrs]
        before = [await self.fd.rd(a) & m for a, m in zip(addrs, masks)]
        drawn: list[int] = []
        while len(drawn) < 2 * HOLD_ACCESSES:
            m = masks[len(drawn) % HOLD_ACCESSES]
            v = rng.getrandbits(32) & m
            if v not in before and v not in drawn:
                drawn.append(v)
        golden, wdata = drawn[:HOLD_ACCESSES], drawn[HOLD_ACCESSES:]
        for a, v in zip(addrs, golden):
            await self.fd.wr(a, v)
        mon = SepAxiChanMon("j_axi").start()
        try:
            mark = mon.mark()
            rd = await self._jpipe(
                [OcahAxiPipelineOp.read(a, prot=PROT_DEFAULT) for a in addrs],
                r_hold=HOLD_CYCLES,
            )
            r_wait = mon.waiting_clocks("r")
            wr = await self._jpipe(
                [OcahAxiPipelineOp.write(a, v, prot=PROT_DEFAULT) for a, v in zip(addrs, wdata)],
                b_hold=HOLD_CYCLES,
            )
            b_wait = mon.waiting_clocks("b")
            # BREADY is high here, so a second response of a write shows as a B handshake.
            await ClockCycles(cocotb.top.clk_i, HOLD_CYCLES)
            beats = mon.since(mark)
        finally:
            await mon.stop()
        rd_beats = [b for b in beats if b.ch in ("ar", "r")]
        wr_beats = [b for b in beats if b.ch in ("aw", "b")]
        rd_depth = _hold_depth(rd_beats, "ar", "r")
        wr_depth = _hold_depth(wr_beats, "aw", "b")
        r_run, r_clks = _hold_run(rd_beats, "r")
        b_run, b_clks = _hold_run(wr_beats, "b")
        b_beats = [b.ch for b in wr_beats].count("b")
        for a, r in zip(addrs, rd.results):
            self._allow_resp({"op": "rd", "cls": "token_word", "addr": a}, r.resp)
        for a, r in zip(addrs, wr.results):
            self._allow_resp({"op": "wr", "cls": "token_word", "addr": a}, r.resp)
        lsu = [await self.fd.rd(a) & m for a, m in zip(addrs, masks)]
        self.chk.info(
            "EFUSE-JTAG-HOLD",
            chk="CTRL-EFUSE-JTAG-HOLD",
            state=self.state,
            r_clks=r_clks,
            b_clks=b_clks,
        )
        self.chk.ctrl(
            "EFUSE-JTAG-HOLD",
            rd_depth >= HOLD_ACCESSES
            and wr_depth >= HOLD_ACCESSES
            and r_wait >= HOLD_CYCLES
            and b_wait >= HOLD_CYCLES
            and r_run >= HOLD_RUN
            and b_run >= HOLD_RUN,
            state=self.state,
            index=index,
            rd_depth=rd_depth,
            wr_depth=wr_depth,
            r_wait=r_wait,
            b_wait=b_wait,
            r_run=r_run,
            b_run=b_run,
            min_depth=HOLD_ACCESSES,
            min_run=HOLD_RUN,
            hold=HOLD_CYCLES,
            target_ready="not_probed",
        )
        got = [r.data & m for r, m in zip(rd.results, masks)]
        self.chk.ok(
            "EFUSE-JTAG-RDHOLD",
            len(got) == HOLD_ACCESSES
            and not any(r.timed_out for r in rd.results)
            and got == golden,
            state=self.state,
            index=index,
            data=[f"0x{v:08x}" for v in got],
            want=[f"0x{v:08x}" for v in golden],
            r_hold=HOLD_CYCLES,
        )
        self.chk.ok(
            "EFUSE-JTAG-WRHOLD",
            len(wr.results) == HOLD_ACCESSES
            and not any(r.timed_out for r in wr.results)
            and b_beats == HOLD_ACCESSES
            and lsu == wdata,
            state=self.state,
            index=index,
            lsu_read=[f"0x{v:08x}" for v in lsu],
            want=[f"0x{v:08x}" for v in wdata],
            b_beats=b_beats,
            b_hold=HOLD_CYCLES,
        )
        for a, b in zip(addrs, before):
            await self.fd.wr(a, b)
        back = [await self.fd.rd(a) & m for a, m in zip(addrs, masks)]
        self.chk.ctrl(
            "EFUSE-JTAG-RESTORE",
            back == before,
            state=self.state,
            index=index,
            restored=[f"0x{v:08x}" for v in back],
            want=[f"0x{v:08x}" for v in before],
        )

    # -- token block ---------------------------------------------------------

    async def _token_access(self, acc: dict) -> None:
        if acc["cls"] == "token_word" and acc["op"] == "wr":
            resp = await self._jwr(acc["addr"], acc["data"])
            self.last_wr[(acc["channel"], acc["index"])] = acc["data"]
            self._allow_resp(acc, resp)
        elif acc["cls"] == "token_word":
            resp, data = await self._jrd(acc["addr"])
            last = self.last_wr[(acc["channel"], acc["index"])]
            self._allow_resp(acc, resp)
            self._jtag_line(
                data == last,
                acc,
                "allow",
                resp,
                data_ok=int(data == last),
                target_unchanged="na",
                data=f"0x{data:08x}",
                last_wr=f"0x{last:08x}",
            )
        elif acc["cls"] == "eop":
            ch = acc["channel"]
            content = [self.last_wr[(ch, k)] for k in range(8)]
            golden = match_code(ch, words_token(content), self.p.image)
            pre = await self.fd.rd(MATCH_ADDR[ch]) & MATCH_STATUS_MASK
            resp = await self._jwr(TOKEN_EOP_ADDR, acc["data"])
            code, codes, resps = await self._jtag_poll(ch, golden)
            others = [c for c in codes if c not in (CODE_IDLE, golden)]
            # The go golden is computed from last_wr, so each word of the array must
            # read back as written (``efuse_mmr.rdl``: the token words are sw = rw).
            back_rds = [await self._jrd(TOKEN_ARRAY_ADDR[ch][k]) for k in range(8)]
            back = [data for _, data in back_rds]
            words_equal = back == content
            ok = (
                code == golden
                and golden == acc["golden"]
                and pre != golden
                and not others
                and words_equal
            )
            self._allow_resp(acc, resp)
            self._allow_group("match_poll", resps)
            self._allow_group("word_readback", [r for r, _ in back_rds])
            self.last_result[ch] = golden
            self._jtag_line(
                ok,
                acc,
                "allow",
                resp,
                data_ok=int(code == golden),
                target_unchanged="na",
                channel=ch,
                golden=f"0x{golden:02x}",
                go_result=f"0x{acc['golden']:02x}",
                pre_go=f"0x{pre:02x}",
                polls=len(codes),
                poll_resps=",".join(str(r) for r in resps[-4:]),
                codes=",".join(f"{c:02x}" for c in codes[-4:]),
                words_back=len(back),
                words_equal=int(words_equal),
                **({} if words_equal else {"back": ",".join(f"{w:08x}" for w in back)}),
            )
        else:
            ch = acc["channel"]
            resp, data = await self._jrd(acc["addr"])
            code = data & MATCH_STATUS_MASK
            if ch in self.last_result:
                want = self.last_result[ch]
                self._allow_resp(acc, resp)
                self._jtag_line(
                    code == want,
                    acc,
                    "allow",
                    resp,
                    data_ok=int(code == want),
                    target_unchanged="na",
                    channel=ch,
                    data=f"0x{code:02x}",
                    golden=f"0x{want:02x}",
                )
            else:
                self.chk.info("JTAG-MATCH-NOGO", state=self.state, channel=ch, data=f"0x{code:02x}")
                self._allow_resp(acc, resp)

    async def _status_clear_control(self, w: int) -> None:
        """Control of "target unchanged" for the denied status write: the same clear,
        written through the frontdoor, drops ``efuse_read_addr_error``.

        The flag is set again first by the out-of-range read of step 5 and must read 1,
        so a frontdoor clear that the DUT ignores leaves it at 1 and the control fails.
        """
        accs = [
            a
            for a in self.p.leg["denied"]
            if a["op"] == "wr" and a.get("reg") == "EFUSE_INTERFACE_CTRL_STATUS"
        ]
        if not accs:
            return
        await self.fd.wr(READ_ADDR_ADDR, read_addr_word(OUT_OF_RANGE_BIT))
        await self.fd.wr(READ_CTRL_ADDR, read_ctrl_word())
        await ClockCycles(cocotb.top.clk_i, w)
        await self.fd.wr(READ_CTRL_ADDR, 0)
        before = await self.fd.rd(STATUS_ADDR)
        await self.fd.wr(STATUS_ADDR, accs[0]["data"])
        after = await self.fd.rd(STATUS_ADDR)
        self.chk.ctrl(
            "JTAG-DENY-WRITE",
            bool(before & READ_ADDR_ERROR) and not after & READ_ADDR_ERROR,
            state=self.state,
            tgt="ifctl",
            reg="EFUSE_INTERFACE_CTRL_STATUS",
            addr=f"0x{STATUS_ADDR:08x}",
            wdata=f"0x{accs[0]['data']:08x}",
            before=f"0x{before & READ_ADDR_ERROR:08x}",
            after=f"0x{after & READ_ADDR_ERROR:08x}",
        )

    async def _deny_write_controls(self, w: int) -> None:
        """Control of "target unchanged" for the denied status, ``EFUSE_READ_CTRL``,
        ``EFUSE_PROGRAM_ADDR``, ``EFUSE_READ_ADDR`` and shadow writes: the same pattern
        written through the frontdoor changes the readback.

        Runs after every graded access of the leaf, because a shadow write is set-only and
        cannot be undone. The status clear goes first, then the registers of ``CTRL_RW``
        (their RW fields read back the written value after a write of 0 and then of the
        pattern; each is then written 0), so a lock bit that a shadow control sets cannot
        refuse their reads. The ``LOCKS`` and ``LOCKS_SPARE`` controls run after the other
        shadow controls, so a lock bit they set cannot refuse the frontdoor read or write
        of a field whose control comes later.
        """
        await self._status_clear_control(w)
        seen: set[tuple[int, int]] = set()
        accs = [a for a in self.p.leg["denied"] if a["op"] == "wr"]
        rd_ctl = [a for a in accs if a.get("reg") in CTRL_RW]
        shadow = sorted(
            (a for a in accs if a["cls"] == "shadow"),
            key=lambda a: a["field"] in ("LOCKS", "LOCKS_SPARE"),
        )
        for acc in rd_ctl + shadow:
            key = (acc["addr"], acc["data"])
            if key in seen:
                continue
            seen.add(key)
            addr, data = acc["addr"], acc["data"]
            if acc["cls"] != "shadow":
                await self.fd.wr(addr, 0)
            before = await self.fd.rd(addr)
            await self.fd.wr(addr, data)
            if acc["cls"] == "shadow":
                after = await self.fd.rd(addr)
                seen_ok = before & data == 0 and after & data == data
                mask = data
            else:
                await ClockCycles(cocotb.top.clk_i, w)
                after = await self.fd.rd(addr)
                await self.fd.wr(addr, 0)
                mask = CTRL_RW[acc["reg"]]
                seen_ok = before & mask != data & mask and after & mask == data & mask
            self.chk.ctrl(
                "JTAG-DENY-WRITE",
                seen_ok,
                state=self.state,
                tgt=acc["cls"],
                reg=acc.get("field", acc.get("reg", "na")),
                addr=f"0x{addr:08x}",
                wdata=f"0x{data:08x}",
                before=f"0x{before & mask:08x}",
                after=f"0x{after & mask:08x}",
            )

    async def _concurrent_read(self, word: int) -> None:
        """A frontdoor read and a JTAG read of one shadow word, started on the same clock.

        CHK-JTAG-CONCURRENT: the JTAG read answers SLVERR
        (``hw/ip/efuse/doc/architecture.adoc:406-408``) with the read data ``DENY_RDATA``
        (``hw/sys/sep/doc/otp_fuse_controller.adoc:165-168``), and the
        frontdoor read returns the staged word. The frontdoor response code is logged in
        the same line.
        ``INFO-EF-ARB-CONCURRENT`` logs the clock each read completes on and the command
        count at the post-guard tap: the specification does not state the arbitration of
        the two masters. ``CTRL-JTAG-CONCURRENT-OVERLAP`` requires that each read had
        its AR handshake (``s_axi_ar*``, ``j_axi_ar*``) before the clock the
        other read completed on, so both requests were outstanding together.
        """
        dut = cocotb.top
        addr = SHADOW_BASE + 4 * word
        done: dict[str, int] = {}
        ar: dict[str, int] = {}
        clk = {"n": 0}
        ar_sigs = {
            "fd": (dut.s_axi_arvalid, dut.s_axi_arready),
            "jtag": (dut.j_axi_arvalid, dut.j_axi_arready),
        }

        async def _count() -> None:
            while True:
                await RisingEdge(dut.clk_i)
                clk["n"] += 1
                for k, (v, r) in ar_sigs.items():
                    if (
                        k not in ar
                        and self.rd(v, allow_unknown=True)
                        and self.rd(r, allow_unknown=True)
                    ):
                        ar[k] = clk["n"]

        async def _fd() -> SepAxiAccessSeq:
            seq = await self.fd.access(SepAxiOp.READ, addr, ungraded_read=True)
            done["fd"] = clk["n"]
            return seq

        async def _jtag() -> tuple[int, int]:
            res = await self._jrd(addr)
            done["jtag"] = clk["n"]
            return res

        mark = self.shim.mark()
        await RisingEdge(dut.clk_i)
        counter = cocotb.start_soon(_count())
        fd_task = cocotb.start_soon(_fd())
        jtag_task = cocotb.start_soon(_jtag())
        fd_seq = await fd_task
        jtag_resp, jtag_data = await jtag_task
        counter.cancel()
        await ClockCycles(dut.clk_i, 2)
        fd_ar, jtag_ar = ar.get("fd"), ar.get("jtag")
        self.chk.ctrl(
            "JTAG-CONCURRENT-OVERLAP",
            fd_ar is not None
            and jtag_ar is not None
            and fd_ar < done["jtag"]
            and jtag_ar < done["fd"],
            state=self.state,
            word=word,
            fd_ar_clk="none" if fd_ar is None else fd_ar,
            jtag_ar_clk="none" if jtag_ar is None else jtag_ar,
            fd_done_clk=done["fd"],
            jtag_done_clk=done["jtag"],
        )
        fd_rdata = fd_seq.rdata & M32
        staged = self.p.image.words[word]
        self.chk.ok(
            "JTAG-CONCURRENT",
            jtag_resp == DENY_RESP and jtag_data == DENY_RDATA and fd_rdata == staged,
            state=self.state,
            word=word,
            jtag_resp=jtag_resp,
            jtag_rdata=f"0x{jtag_data:08x}",
            fd_resp=fd_seq.resp_code,
            fd_rdata=f"0x{fd_rdata:08x}",
            staged=f"0x{staged:08x}",
        )
        self.chk.info(
            "EF-ARB-CONCURRENT",
            state=self.state,
            word=word,
            fd_done_clk=done["fd"],
            jtag_done_clk=done["jtag"],
            shim_cmds=len(self.shim.commands_since(mark)),
        )

    async def _jtag_token(self, ch: str, token: int) -> list[int]:
        resps = [
            await self._jwr(TOKEN_ARRAY_ADDR[ch][k], w) for k, w in enumerate(token_words(token))
        ]
        resps.append(await self._jwr(TOKEN_EOP_ADDR, GO_MASK[ch]))
        return resps

    # -- scenario ------------------------------------------------------------

    async def run_scenario(self) -> None:
        dut = cocotb.top
        seed = self.random_seed()
        p = plan(TEST, seed)
        self.p = p
        self.shim_draw = {
            "rd_addr": _shim_addr(p, "rd"),
            "wr_addr": _shim_addr(p, "wr"),
            "wdata": p.draw.randrange("shim_wdata", 0, M32 + 1),
        }
        self.attr = _attr_draw(seed)
        self.logger.info(
            "INFO-DRAW attr ch=%s index=%d base=0x%08x steps=%s bp_rd=%s bp_wr=%s final=0x%08x",
            self.attr["ch"],
            self.attr["index"],
            self.attr["base"],
            self.attr["steps"],
            [(f"0x{x:08x}", pr) for x, pr in self.attr["bp_rd"]],
            [(f"0x{x:08x}", f"0x{d:08x}", pr) for x, d, pr in self.attr["bp_wr"]],
            self.attr["final"],
        )
        self.state = lc_state_class(p.lc_raw)
        for line in p.log_lines(state=self.state):
            self.logger.info("%s", line)
        self.chk = SepChkLog(self, TEST, seed)
        if p.setup_fail:
            raise AssertionError(f"SETUP FAIL seed={seed} reason={p.setup_fail}")
        self.logger.info(
            "INFO-EVIDENCE-PLAN seed=%d required=%s", seed, ",".join(self.required_evidence)
        )
        close_graded_window(self.logger)
        self.fd = SepEfuseFd(self)
        self.last_wr: dict[tuple[str, int], int] = {}
        self.last_result: dict[str, int] = {}
        c_bit, p_bit = p.leg["spare_c"], p.leg["spare_p"]

        self.write_efuse_image(p.image)
        sense = SenseClock(self).start()
        await self.bring_up_no_cpu(max_cycles=SENSE_BOUND)
        if not sense.done:
            sense.stop()
            raise AssertionError("the sense counter did not see the sense-done rise")
        sense_clks = sense.clocks
        w = W_MULT * sense_clks
        stm = bit(self, "secure_tm_o")
        self.logger.info(
            "INFO-WINDOW W=%d sense_clks=%d mult=%d secure_tm_o=%d", w, sense_clks, W_MULT, stm
        )
        self.chk.ctrl("JTAG-STM", stm == 0, secure_tm_o=stm)
        # sep_efuse_map.rdl LC_STATE.lc_state: {~raw[3:0], raw[3:0]}.
        lc_resp, lc_word = await self.fd.rd_graded_by_data(SHADOW_BASE + 4 * LC_WORD_IDX)
        lc = lc_word & LC_FIELD_MASK
        self.chk.ctrl(
            "JTAG-LC-STATE",
            lc == lc_encode(p.lc_raw),
            state=self.state,
            sensed=lc_state_class(lc),
            lc_state=f"0x{lc:02x}",
            exp=f"0x{lc_encode(p.lc_raw):02x}",
            resp=lc_resp,
        )

        feat, probe = await self._feat_dbg()
        if feat != probe or feat & DBG_MASK:
            self.chk.ok(
                "JTAG-TOKEN",
                False,
                state=self.state,
                reason="a debug bit of FEAT_CTRL is open",
                feat=f"0x{feat:016x}",
                probe=f"0x{probe:016x}",
            )
            self.chk.finish()

        # Status flag that a denied write could clear.
        await self.fd.wr(READ_ADDR_ADDR, read_addr_word(OUT_OF_RANGE_BIT))
        await self.fd.wr(READ_CTRL_ADDR, read_ctrl_word())
        await ClockCycles(dut.clk_i, w)
        status = await self.fd.rd(STATUS_ADDR)
        await self.fd.wr(READ_CTRL_ADDR, 0)
        if not status & READ_ADDR_ERROR:
            hook_fail(
                self.chk, reason="efuse_read_addr_error did not set", status=f"0x{status:08x}"
            )
        self.logger.info("INFO-READ-ADDR-ERROR status=0x%08x", status)

        # Control program of c.
        self.shim = SepShimCmdMonitor().start()
        await ClockCycles(dut.clk_i, 2)
        mark = self.shim.mark()
        await self.fd.wr(PROGRAM_ADDR_ADDR, program_addr_word(c_bit["addr"]))
        await self.fd.wr(PROGRAM_CTRL_ADDR, program_ctrl_word())
        await ClockCycles(dut.clk_i, w)
        pg = await self.fd.rd(PROGRAM_CTRL_ADDR)
        await self.fd.wr(PROGRAM_CTRL_ADDR, 0)
        ctl_cmds = self.shim.programs_since(mark)
        ctl_cmd = int(len(ctl_cmds) == 1 and ctl_cmds[0].address == c_bit["addr"])
        c_word = await direct_word(self, field_word(c_bit["field"]) + c_bit["word"])
        p_word0 = await direct_word(self, field_word(p_bit["field"]) + p_bit["word"])
        ctl_bit_read = (c_word >> c_bit["bit"]) & 1
        prog_status = int(bool(pg & PROGRAM_STATUS))
        if not ctl_cmd:
            hook_fail(
                self.chk,
                reason="the control program shows no single program command",
                cmds=len(ctl_cmds),
            )
        self.chk.ctrl(
            "JTAG-PROGRAM",
            bool(pg & PROGRAM_DONE)
            and prog_status == 0
            and ctl_bit_read == 1
            and (p_word0 >> p_bit["bit"]) & 1 == 0,
            program_ctrl=f"0x{pg:08x}",
            prog_status=prog_status,
            ctl_bit_read=ctl_bit_read,
            p_bit_read=(p_word0 >> p_bit["bit"]) & 1,
        )

        # Denied accesses, then the token block, in the drawn order. A denied program go
        # targets p, the address the frontdoor leaves in EFUSE_PROGRAM_ADDR.
        p_addr = program_addr_word(p_bit["addr"])
        await self.fd.wr(PROGRAM_ADDR_ADDR, p_addr)
        p_addr_rb = await require_addr_readback(self.fd.rd, PROGRAM_ADDR_ADDR, p_addr)
        self.chk.ctrl(
            "JTAG-DENY-ADDR", p_addr_rb == p_addr, wr=f"0x{p_addr:08x}", rb=f"0x{p_addr_rb:08x}"
        )
        open_graded_window(TEST, self.logger)
        deny_mark = self.shim.mark()
        for acc in p.leg["denied"]:
            await self._denied(acc)
        await self._shim_deny()
        await self._deny_idle_window(w, pg)
        p_word = await direct_word(self, field_word(p_bit["field"]) + p_bit["word"])
        denied_progs = self.shim.programs_since(deny_mark)
        p_bit_read = (p_word >> p_bit["bit"]) & 1
        for acc in p.leg["token_block"]:
            await self._token_access(acc)
        # One SEC_DIS word on every seed: the go of the leaf never uses that array.
        last = self.last_wr.get((CH_SEC_DIS, 0), token_words(TOKEN_OTHER)[0])
        sec_dis = {"cls": "token_word", "channel": CH_SEC_DIS, "index": 0}
        sec_dis["addr"] = TOKEN_ARRAY_ADDR[CH_SEC_DIS][0]
        await self._token_access({**sec_dis, "op": "wr", "data": ~last & M32})
        await self._token_access({**sec_dis, "op": "rd"})

        # Token match with every debug bit closed. The 0x15 must follow a known
        # 0x2a on the SIP channel: the SIP code after power-on is not stated
        # (the retained digest has no reset value), so only a graded Mismatch go of this leaf skips the TOKEN_OTHER step.
        pre_resps: list[int] = []
        pre_ran = self.last_result.get(CH_SIP) != CODE_MISMATCH
        pre_code = None
        others: list[int] = []
        if pre_ran:
            pre_resps = await self._jtag_token(CH_SIP, TOKEN_OTHER)
            pre_code, pre_codes, more = await self._jtag_poll(CH_SIP, CODE_MISMATCH)
            pre_resps += more
            others += [c for c in pre_codes if c not in (CODE_IDLE, CODE_MISMATCH)]
        t1_resps = await self._jtag_token(CH_SIP, TOKEN_T1)
        code, codes, poll_resps = await self._jtag_poll(CH_SIP, CODE_MATCH)
        others += [c for c in codes if c not in (CODE_IDLE, CODE_MATCH)]
        fd_match = await self.fd.rd(MATCH_ADDR[CH_SIP]) & MATCH_STATUS_MASK
        feat2, probe2 = await self._feat_dbg()
        self.last_result[CH_SIP] = CODE_MATCH
        resps = pre_resps + t1_resps + poll_resps
        self._allow_group("token_match", resps)
        self.chk.ok(
            "JTAG-TOKEN",
            (not pre_ran or pre_code == CODE_MISMATCH)
            and code == CODE_MATCH
            and not others
            and fd_match == CODE_MATCH
            and feat & DBG_MASK == 0
            and feat2 & DBG_MASK == 0
            and probe2 == feat2,
            state=self.state,
            feat=f"0x{feat2:016x}",
            feat_before=f"0x{feat:016x}",
            dbg_open=f"0x{feat2 & DBG_MASK:x}",
            pre_match="skipped"
            if not pre_ran
            else ("none" if pre_code is None else f"0x{pre_code:02x}"),
            sip_match=f"0x{fd_match:02x}",
            jtag_polls=len(codes),
            other_codes=",".join(f"0x{c:02x}" for c in others[:4]) or "none",
            non_okay=sum(1 for r in resps if r != OKAY),
        )
        close_graded_window(self.logger)

        p_writes = sum(
            1 for a in p.leg["denied"] if a["op"] == "wr" and a.get("reg") == "EFUSE_PROGRAM_CTRL"
        )
        self.chk.ok(
            "JTAG",
            p_writes >= 1
            and p_bit_read == 0
            and ctl_bit_read == 1
            and ctl_cmd == 1
            and not denied_progs,
            state=self.state,
            tgt="otp_word_p",
            p_writes=p_writes,
            p_bit_read=p_bit_read,
            ctl_bit_read=ctl_bit_read,
            ctl_cmd=ctl_cmd,
            prog_cmds_after_denied=len(denied_progs),
        )

        # End the held matches: the next leaf starts with none.
        for ch in (CH_SIP, CH_CHIPLET):
            if self.last_result.get(ch) != CODE_MATCH:
                continue
            resps = await self._jtag_token(ch, TOKEN_OTHER)
            self._allow_group("match_end", resps)
            got = None
            reads = 0
            for reads in range(1, MATCH_READS + 1):
                got = await self.fd.rd(MATCH_ADDR[ch]) & MATCH_STATUS_MASK
                if got == CODE_MISMATCH:
                    break
            self.chk.ctrl(
                "JTAG-MATCH-END",
                got == CODE_MISMATCH,
                state=self.state,
                channel=ch,
                code=f"0x{(got or 0):02x}",
                reads=reads,
                non_okay=sum(1 for r in resps if r != OKAY),
            )
            self.last_result[ch] = CODE_MISMATCH
        held = await self.fd.rd_graded_by_data(SHIM_REG_ADDR)
        held = await self._shim_leg_deny_data("attr", self._attr_leg, held)
        await self._shim_leg_deny_data("bp", self._bp_leg, held)
        await self._hold_leg()
        await self._shim_live()
        await self._concurrent_read(field_word(p_bit["field"]) + p_bit["word"])
        await self._deny_write_controls(w)
        await self.shim.stop()
        self.chk.finish(f" state={self.state}")
