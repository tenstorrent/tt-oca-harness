# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Outbound route of the SMU aperture and the AP and STEE regions, with attributes.

RANDCFG. Real PROD fuse sense of a pinned image (PROD, SEC_DIS 0, fixed
``SIP_DIS`` and ``SYS_DIS`` whose DBG_1 bit 0 is clear), so the inbound filter
is active, then one DEMOTE_1 write for the no-bypass leg. The seed draws the AP
region ``i``, the STEE region ``j``, their offsets (bits 54:19, not the region
identity), the AxPROT values, the direction order, the offset of the
``>= 4 GiB`` alias (bits 54:32) and two LSU AxUSER values (12 bits, ``[11:4]``
non-zero, ``[3:0]`` distinct and neither 0 nor SEP's ID 0xF), which the LSU
alternates. Offset bit 55 is fixed: 1 for AP, 0 for STEE; a second pass of
each class flips it in the same region. Alias region 0 maps one SMU page to
the same page with address bit 55 set, then to a page at or above 4 GiB with
bit 55 clear. A third STEE pass clears the region valid bit. The SMU aperture
holds its reset pair (``0x8000_0000``, size ``0x4000_0000``) until the last
two legs. They move the pair, first to ``0x4100_0000``, size ``0x0100_0000``
(clear of the bench SMC aperture), then over AP region 0, and restore the
reset pair after each. The seed also draws a word inside the moved window and
the AP region 0 offset (bits 54:19, bit 55 set).

Contract (``hw/sys/sep/doc/fabric.adoc``, "Fabric Topology", "Transaction
Routing" and its ``sep-outbound-attributes-table``, "Filtering and Protection";
``hw/sys/sep/doc/assets/sep-output-fabric.svg``;
``hw/ip/output_remap/regs/gen/adoc/output_remap.adoc``;
``hw/ip/axi_alias_remap/regs/gen/adoc/alias_remap.adoc``; ``hw/ip/axi_filter/doc/index.adoc``,
"Match, Then Permit", "Blocked Transactions"; ``hw/sys/smc/doc/assets/smc-traffic-filters.svg``):

* the SMU aperture, an address at or above 4 GiB and the AP and STEE regions
  leave on ``smn_outbound_axi_req_o`` through the outbound filter; a local
  scratch or system-CSR request does not;
* the AP and STEE remaps rewrite the address to ``{O[55:19], a[18:0]}`` and set
  the source ID to OTHERS (AxUSER zero, every bit); a STEE region with its valid
  bit clear passes the address unchanged (``output_remap.adoc``, ``valid``) and
  still leaves through the STEE remapper with OTHERS; the SMU path sets SEP's
  ID, 0xF (``doc/integrator/src/smu-composition.adoc``, SEP row), in AxUSER[3:0];
* AxPROT[1] (NS) leaves as 1 on the AP path and as the inverse of bit 55 of the
  outgoing address on the SMU and STEE paths; AxPROT bits 0 and 2 and address
  bit 55 pass unchanged;
* the outbound filter checks the address after remapping, matches ``src_id``
  against AxUSER[3:0] and has no bypass;
* the SMU aperture follows ``SMU_GLOBAL_BASE_ADDR`` and ``SMU_REGION_SIZE``,
  and the route demux takes the first match in the order SMC, SMU, AP and
  STEE, so an SMU window over an AP region sends the AP word out untranslated
  with SEP's ID; an address that no path matches at or above ``0x4000_0000``
  answers DECERR;
* the AP and STEE windows start at their base words, ``0x1100_0000`` and
  ``0x1180_0000`` (``hw/sys/sep/regs/sep.rdl``, ``ap_region`` and
  ``stee_region``); the word ``0x1200_0000`` past the STEE window is in the
  Reserved range, which no unit claims, so it answers DECERR with read data
  ``0xBADCAB1E`` (``hw/sys/sep/regs/include/sep_memory_map.rdl``,
  ``ocah_gap_resp``; ``doc/trm/src/memory_map.adoc``, Decode Response Codes)
  and never leaves on the outbound port.

Verdict anchor: the LSU response. An admitted request reaches the always-ready
outbound responder (``tb/sep_outbound_mbx.sv``), which answers OKAY; the
outbound filter answers DECERR to a refused request. Every outbound entry comes
as a pair over one range (``allow_ns`` 0 and 1, read and write allowed,
``src_id`` 0), so either AxPROT[1] matches one entry of the pair. PR-OUT
(observation tap) records what leaves the port.

Checkers:
  CHK-OUT-ROUTE     SMU read and write, AP and STEE write: OKAY with the pair
                    over the class enabled, DECERR with it disabled; AP and
                    STEE DECERR with a pair over the untranslated word only.
                    No PR-OUT capture for the disabled SMU pair.
  CHK-OUT-USER      AP and STEE requests with AxUSER[3:0] ``u`` skip entry 0
                    (``src_id`` ``u``, permissions clear) and entry 1
                    (``src_id`` 0) admits them; control: entry 0 with
                    ``src_id`` 0 refuses them.
  CHK-OUT-NOBYPASS  with the inbound filter bypassed after DEMOTE_1, the SMU
                    read answers DECERR with its pair disabled and OKAY with it
                    enabled.
  CHK-OUT-NOEXTRA   no PR-OUT capture for LSU reads of the cold scratch word
                    and SEP_SW_DEBUG behind a pair that covers them; control:
                    an SMU read captures.
  CHK-OUT-LOCAL-DATA each of those local reads answers OKAY and returns the
                    seeded value staged in the register field.
  CHK-OUT-CAPTURE   each PR-OUT capture carries the predicted address, the
                    issued AxPROT with bit 1 replaced by the NS of its path,
                    the issued W data and strobe, and AxUSER 0 (all 12 bits,
                    OTHERS) on the AP and STEE paths. On the SMU path (aperture and >= 4 GiB)
                    AxUSER[3:0] is not OTHERS (0) and is the same on every
                    capture of the leaf, over two distinct issued values: SEP's
                    ID replaces the initiator's. X or Z on any captured field,
                    W user included, fails (VCS). The captures of the two
                    moved-SMU legs take the same compare, logged under
                    CHK-OUT-SMU-MOVED and CHK-OUT-SMU-FIRST. The predicted
                    address of an AP or STEE capture replaces the address with
                    the programmed region offset (``fabric.adoc:189-190``): the
                    offset bits above the 512 KiB region granule and the
                    issued address below it
                    (``hw/ip/output_remap/regs/output_remap.rdl:22-25``). An AP
                    pass with offset 0 predicts ``{0, a[18:0]}``. At the end of
                    the run the AW and AR beats that PR-OUT recorded from its
                    start, less those of the two logged legs (INFO-OUT-LOWADDR,
                    INFO-SMU-MOVED) and of the responder-reply leg (counted
                    there by CTRL-OUT-RESP-REACH), equal the admitted requests,
                    so a PR-OUT beat outside every graded access fails.
  CHK-OUT-SRC-ID    AxUSER[3:0] of every SMU-path capture equals SEP's ID,
                    0xF, and AxUSER[11:4] is 0 (reserved, "the harness drives
                    them as 0", ``smu-composition.adoc:237-238``, under the
                    table that gives 0xF), while the LSU issues non-zero
                    AxUSER[11:4]; the line gives the values seen and the beat
                    count. The issued AxUSER of the grade is the value
                    sampled on ``s_axi`` (CTRL-OUT-ISSUED-USER). The W user
                    of SMU-path writes is logged as INFO-OUT-WUSER: no contract
                    gives WUSER a meaning (``smu-composition.adoc``, USER
                    signals).
  CHK-OUT-HIBIT     each path has passing captures in both directions at
                    issued AxPROT[1] 0 and 1 for each address bit 55 value:
                    AP with bit 55 set and clear (NS 1 for both), the SMU
                    aperture with bit 55 clear (NS 1), >= 4 GiB and STEE with
                    bit 55 clear (NS 1) and set (NS 0), and the STEE region
                    with its valid bit clear at the pass-through address (bit
                    55 clear, NS 1).
  CHK-OUT-SMU-MOVED with the SMU pair moved, LSU reads and writes of its first,
                    last and a drawn word answer OKAY and each leaves once on
                    PR-OUT at the issued address with SEP's ID and NS 1; the
                    reset base answers DECERR with no PR-OUT capture while an
                    enabled outbound pair covers it. With the reset pair
                    restored, the moved first and last words answer DECERR
                    with no PR-OUT capture while an enabled pair covers them.
                    Each such address is at or above 0x4000_0000 and outside
                    every window, so it returns to the peripheral crossbar,
                    which answers DECERR (fabric.adoc:150-152, :192-193).
  CHK-OUT-SMU-FIRST with the SMU window over AP region 0 (valid, offset not
                    the identity), LSU reads and writes of an AP region 0 word
                    leave once on PR-OUT untranslated, with SEP's ID and NS 1.
                    Positive control: with the reset SMU pair restored, the
                    same accesses leave translated with AxUSER 0 (OTHERS).
  CHK-OUT-EDGE-BASE with AP region 0 and STEE region 0 valid at the drawn AP
                    and STEE offsets ``O``, LSU reads and
                    writes of the base words ``0x1100_0000`` and
                    ``0x1180_0000`` (word offset 0) answer OKAY and each
                    leaves once on PR-OUT at ``{O[55:19], 0}`` with the
                    CHK-OUT-CAPTURE attribute compare (OTHERS, the path NS).
  CHK-OUT-GAP-DECERR an LSU read and write of ``0x1200_0000`` answer DECERR,
                    the read returns ``0xBADCAB1E`` on both words (the
                    memory-map response from ``env/sep_decode_resp.py``), and PR-OUT
                    takes no beat, while enabled pairs cover the AP and STEE
                    region 0 base translations and the untranslated word.
  CHK-OUT-SMU-CSR   ``SMU_GLOBAL_BASE_ADDR.addr`` and ``SMU_REGION_SIZE.size``
                    (sw=rw, ``sep_cpu_ctrl.rdl``) read back all ones, then all
                    zeros, on their field bits, with no PR-OUT beat; the reset
                    pair is restored afterwards.
  CHK-OUT-RDATA     with the outbound responder returning ``{~a, a}`` on every
                    R beat (``a`` the low 32 bits of the 8-byte-aligned beat
                    address; the responder contract, ``tb/sep_outbound_mbx.sv``,
                    ``rd_addr_data_i``), two 8-byte LSU reads of the SMU window
                    behind the enabled SMU pair answer OKAY, leave once on
                    PR-OUT (CHK-OUT-CAPTURE) and return that value on all 64
                    bits: the outbound path carries R data unchanged (AMBA
                    IHI 0022, read data channel). The two
                    words are drawn on their own seeded stream, the second
                    with address bits 16, 19, 21 and 23 cleared that the first
                    sets. The reads carry the attributes of a VeeR EL2 load
                    that is not a side-effect access: AxSIZE 3 at an 8-byte
                    aligned address, AxCACHE ``0b1111``, AxPROT ``0b001``,
                    SEP's source ID, AxREGION address bits 31:28, AxQOS 0,
                    AxLOCK 0.
  CHK-OUT-GAP-ALIAS with alias region 0 over the page ``0x11FF_F000`` and
                    offset ``0x1000``, an LSU read and write of
                    ``0x11FF_F000`` each leave the alias remap once at
                    ``0x1200_0000`` (PR-ALIAS output,
                    ``alias_remap.rdl`` REGION_ATTRS.offset), answer the DECERR of its Reserved memory-map row, the
                    read returns ``0xBADCAB1E`` on both words, and PR-OUT
                    takes no beat. Live control in the same leg:
                    with the offset that remaps the page onto ``0x1180_0000``,
                    the same accesses answer OKAY and leave once on PR-OUT at
                    the STEE region 0 translation.

Responder replies (``tb/sep_outbound_mbx.sv`` response pins, a seeded stream of
their own): with the SMU pair enabled, LSU writes to an SMU word answer SLVERR,
DECERR and OKAY from the responder in turn, and LSU reads DECERR, SLVERR and
OKAY, each with a seeded response user and its complement and seeded read data.

  CHK-OUT-RESP-CODE every such access answers the initiator with the code the
                    responder gave (AMBA IHI 0022 A3.4.4: SLVERR is the
                    slave's error returned to the originating master, DECERR
                    the no-slave error; SEP data interfaces are AXI4,
                    doc/starting/src/guidelines.adoc:24, and no SEP document
                    changes either code on the outbound path). CTRL-OUT-RESP-REACH: each access leaves on
                    PR-OUT once.
  CHK-OUT-RESP-DATA each OKAY read returns the responder's read data.
  INFO-OUT-RESP-USER the BUSER or RUSER the initiator sees against the one the
                    responder gave: no document states the response user of
                    the outbound path.

Logged, not graded: after CHK-OUT-SMU-MOVED a second moved pair, drawn on its
own seeded stream, has a size that is not a power of two or a power-of-two size
with a base that is not size-aligned. The RDL gives the two registers no
description and no legal-value rule. CTRL-SMU-MOVED: both registers read back
the drawn pair (RDL field compare). INFO-SMU-MOVED: the response and the PR-OUT
captures of an LSU read of the first and the last word of that window.

CTRL-OUT-ISSUED-USER: every LSU access of the graded legs and of the
responder-reply leg carries the drawn AxADDR, AxPROT and AxUSER, and on a write
the ``lsu_attrs`` WUSER, at its ``s_axi`` handshake; CHK-OUT-CAPTURE,
CHK-OUT-SRC-ID, CHK-OUT-USER and INFO-OUT-WUSER read those sampled values.

Every access that a graded window covers is first issued and graded with the
window closed; the window then covers one more identical access, graded again.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import expected_unbacked
from env.sep_fabric_common import (
    FILTER_ADDR_MASK,
    OUTBOUND_MBX_MAGIC,
    RESP_DECERR,
    RESP_OKAY,
    RESP_SLVERR,
    SEP_SOURCE_ID,
    SRC_ID_MASK,
    SepSrcIdGrade,
    draw_src_users,
    granule8,
    lsu_attrs,
    outbound_ns,
    outbound_user,
    resp_user,
    user_text,
)
from env.sep_fabric_common import resp_name as _rname
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_open_value_leg_pass,
)
from env.sep_field_compare import field_compare
from env.sep_filter_model import FilterEntry
from env.sep_lcc_golden import LC_PROD, LCC_FEAT_CTRL, lc_state_name
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import (
    SEP_CPU_CTRL,
    SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0,
    SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0,
    RegBlock,
    sym,
)
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, take_handshake
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_fabric_csr_bank_seq import (
    ALIAS_ATTRS,
    ALIAS_BASE,
    ALIAS_END,
    ALIAS_START,
    AP_BASE,
    REMAP_ATTRS,
    REMAP_STRIDE,
    STEE_BASE,
)
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank
from seq_lib.sep_lcc_inbound_filter_gating_seq import SepLccDemoteSeq
from seq_lib.sep_outbound_remap_seq import (
    AP_REGION_BASE,
    IDX_START,
    N_REGIONS,
    STEE_REGION_BASE,
)

# The 56-bit filter address field (START_ADDR / END_ADDR).
ADDR_MASK: int = FILTER_ADDR_MASK
TEST = "sep_fabric_outbound_route_attr_test"

_MAX_SENSE_CYCLES = 20_000
# Pinned image: DBG_1 bit 0 (SEP_DBG) is clear in both, so PROD keeps the
# inbound filter active and DEMOTE_1 opens it.
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0C
_SYS_DIS = 0x00FF_00FF_00FF_00FC

SMU_BASE = SEP_CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR")
SMU_SIZE = SEP_CPU_CTRL.reset("SMU_REGION_SIZE")
SMU_LAST = SMU_BASE + SMU_SIZE - 1
SMU_MID = SMU_BASE + SMU_SIZE // 2
SMU_WORDS = (("first", SMU_BASE), ("middle", SMU_MID), ("last", SMU_LAST - 7))
LOCAL_LO = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_BASE_ADDR")
# The pair covers cold scratch up to the last byte of the SEP_CPU_CTRL pages.
_CPU_CTRL_END = sym("SEP_CPU_CTRL_REG_MAP_BASE_ADDR") + sym("SEP_CPU_CTRL_REG_MAP_SIZE")
LOCAL_HI = ((_CPU_CTRL_END + 0xFFF) & ~0xFFF) - 1
IN_REGION = 0x100  # word address a inside a remap region (below 0x8_0000)
COLD_SCRATCH = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_BASE_ADDR")
SW_DEBUG = SEP_CPU_CTRL.addr("SEP_SW_DEBUG")
SW_DEBUG_FIELD = SEP_CPU_CTRL.field_mask("SEP_SW_DEBUG", "sep_sw_debug")
SCRATCH_FIELD = (
    RegBlock("SEP_SCRATCH_WRAP_SCRATCH_COLD").field_mask("SCRATCH_0_", "data") & 0xFFFF_FFFF
)
SMU_BASE_REG = SEP_CPU_CTRL.addr("SMU_GLOBAL_BASE_ADDR")
SMU_SIZE_REG = SEP_CPU_CTRL.addr("SMU_REGION_SIZE")
REMAP_OFFSET_FIELD = SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0.field_mask(
    "REGION_REGION_ATTRS", "offset"
)
REMAP_VALID_FIELD = SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0.field_mask(
    "REGION_REGION_ATTRS", "valid"
)
REGION_MASK = (1 << IDX_START) - 1
# sep_outbound_mbx latches its completion state on these 32-bit write words.
_MBX_MAGIC = OUTBOUND_MBX_MAGIC
BIT55 = 1 << 55
# Alias region 0 maps this SMU page, clear of the three SMU_WORDS, onto the
# same page with address bit 55 set.
_ALIAS = SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0
ALIAS_PAGE = SMU_MID + 0x1000
ALIAS_VALID_FIELD = _ALIAS.field_mask("REGION_REGION_ATTRS", "valid")
ALIAS_OFFSET_FIELD = _ALIAS.field_mask("REGION_REGION_ATTRS", "offset")
ALIAS_GRANULE = 1 << _ALIAS.field_lsb("REGION_REGION_START", "start_addr")
ALIAS_FIELDS = {
    ALIAS_START: _ALIAS.field_mask("REGION_REGION_START", "start_addr"),
    ALIAS_END: _ALIAS.field_mask("REGION_REGION_END", "end_addr"),
    ALIAS_ATTRS: _ALIAS.field_mask("REGION_REGION_ATTRS", "offset") | ALIAS_VALID_FIELD,
}
SMU_HI_LOCAL = ALIAS_PAGE + IN_REGION

# Outbound entry pairs: entries 0 and 1 are the source-ID stack.
PAIR_SMU = (2, 3)
PAIR_AP = (4, 5)
PAIR_STEE = (6, 7)
PAIR_LOCAL = (8, 9)
PAIR_UNTRANSLATED = (10, 11)
PAIR_SMU_HI = (12, 13)
PAIR_STEE_HI = (14, 15)
PAIR_GE4G_LO = (16, 17)
PAIR_AP_LO = (18, 19)
PAIR_STEE_INV = (20, 21)
PAIR_SMU_MOVED = (22, 23)
PAIR_OVL_LOCAL = (24, 25)
PAIR_OVL_TRANSLATED = (26, 27)
PAIR_LOWADDR = (28, 29)
PAIR_AP_ZERO = (30, 31)
# CHK-OUT-RDATA: its own seeded stream, and the read-data bits the second word
# clears. The reads are VeeR EL2 loads that are not side-effect accesses: AxSIZE 3
# at an 8-byte-aligned address, AxCACHE 0b1111, AxPROT 0b001, AxREGION addr[31:28],
# AxQOS 0, AxLOCK 0. AxPROT: hw/sys/sep/doc/cpu.adoc, sep-cpu-axprot-table, LSU
# row; AxCACHE and AxREGION: the LSU paragraph of hw/sys/sep/doc/cpu.adoc below
# the processor feature table.
_RDATA_SALT = 0x5244_4154
RDATA_FLIP = (1 << 16) | (1 << 19) | (1 << 21) | (1 << 23)
_LSU_PROT = 0b001
# The first word of the Reserved range past the STEE window, claimed by no unit.
GAP_WORD = 0x1200_0000
# The external row below the local units (memory_map.adoc, "SEP External").
LOWADDR_HI = 0x0FFF_FFFF
SMU_BASE_FIELD = SEP_CPU_CTRL.field_mask("SMU_GLOBAL_BASE_ADDR", "addr")
SMU_SIZE_FIELD = SEP_CPU_CTRL.field_mask("SMU_REGION_SIZE", "size")
# Base of the SMU window while its size holds all ones: the window then spans
# 0x1_0000_0000 to 0x1_FFFF_FFFE, clear of every SEP register below 4 GiB.
SMU_WALK_PARK = 1 << 32
# The moved SMU pair: base and size are software fields (sw = rw,
# hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:223-239). The window
# sits above the SMC aperture of the SMC memory-model bench, 0x4000_0000 +
# 16 MiB (hw/sys/sep/dv/tb/tb_top.sv:732-733), and below the reset SMU pair.
SMU_MOVED_BASE = 0x4100_0000
SMU_MOVED_SIZE = 0x0100_0000
# A second moved pair, drawn on its own seeded stream so the other draws keep
# their values: a size that is not a power of two, or a power-of-two size with
# a base that is not size-aligned. Both sit in 4 KiB pages above the moved
# window of CHK-OUT-SMU-MOVED and far below the reset SMU pair.
_IRREGULAR_SALT = 0x534D_5549
# The responder-reply leg draws on its own seeded stream, so the other draws
# keep their values. Its words sit in the SMU pair, clear of ALIAS_PAGE.
_RESP_SALT = 0x5253_5031
RESP_PAGE = SMU_MID + 0x2000
# Responder codes in turn, per direction; each code bit goes 0 -> 1 -> 0.
# EXOKAY is not legal: no SEP master issues an exclusive access.
RESP_WR_CODES = (RESP_SLVERR, RESP_DECERR, RESP_OKAY)
RESP_RD_CODES = (RESP_DECERR, RESP_SLVERR, RESP_OKAY)
USER12_MASK = 0xFFF
IRREGULAR_LO = SMU_MOVED_BASE + SMU_MOVED_SIZE
IRREGULAR_PAGES = 0x1000
BENCH_SMC_BASE = 0x4000_0000
BENCH_SMC_SIZE = 0x0100_0000
# The SMU window over AP region 0: exactly that region.
SMU_OVL_BASE = AP_REGION_BASE
SMU_OVL_SIZE = 1 << IDX_START
# Route class of a capture -> the outbound path whose rule it follows.
PATH = {
    "smu": "smu",
    "ge4g": "smu",
    "ap": "ap",
    "stee": "stee",
    "stee_inv": "stee",
    "smu_moved": "smu",
    "smu_over_ap": "smu",
    "ap_region0": "ap",
}
# CHK-OUT-HIBIT: the output address bit 55 values each route class reaches.
# The SMU aperture sits below 4 GiB at reset, so bit 55 set is the >= 4 GiB
# class; the STEE pass-through address is a local address (bit 55 clear).
HIBIT_CELLS = (
    ("ap", (0, 1)),
    ("smu", (0,)),
    ("ge4g", (0, 1)),
    ("stee", (0, 1)),
    ("stee_inv", (0,)),
)


class _Cls:
    """One remapped class (AP or STEE)."""

    def __init__(
        self,
        name: str,
        region_base: int,
        csr_base: int,
        region: int,
        offset: int,
        word: int = IN_REGION,
    ):
        self.name = name
        self.csr_base = csr_base
        self.region = region
        self.offset = offset
        self.local = region_base + (region << IDX_START) + word
        self.translated = ((offset >> IDX_START) << IDX_START) | (self.local & REGION_MASK)


class _Cfg:
    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        # The LSU alternates two AxUSER values: with two distinct issued
        # AxUSER[3:0], a constant SMU-path output is a visible replacement
        # (SepSrcIdGrade).
        self.users = draw_src_users(rng)
        self.ap = self._draw_class(rng, "ap", AP_REGION_BASE, AP_BASE, bit55=1)
        self.stee = self._draw_class(rng, "stee", STEE_REGION_BASE, STEE_BASE, bit55=0)
        self.stee_hi = _Cls(
            "stee", STEE_REGION_BASE, STEE_BASE, self.stee.region, self.stee.offset | BIT55
        )
        self.ap_lo = _Cls("ap", AP_REGION_BASE, AP_BASE, self.ap.region, self.ap.offset & ~BIT55)
        self.dir_first_write = bool(rng.getrandbits(1))
        # Alias offset to a page at or above 4 GiB with address bit 55 clear.
        self.ge4g_off = rng.randrange(1, 1 << 23) << 32
        self.rng = rng

    @staticmethod
    def _bad_target(t: int) -> bool:
        return (SMU_BASE <= t <= SMU_LAST) or (LOCAL_LO <= t <= LOCAL_HI)

    def _draw_class(
        self, rng: SepSeededRng, name: str, region_base: int, csr_base: int, *, bit55: int
    ) -> _Cls:
        region = rng.randrange(N_REGIONS)
        identity = (region_base + (region << IDX_START)) >> IDX_START
        while True:
            # Offset bit 55 is fixed per class; bits 54:19 are drawn.
            hi = rng.getrandbits(55 - IDX_START) | (bit55 << (55 - IDX_START))
            if hi == identity:
                continue
            c = _Cls(name, region_base, csr_base, region, hi << IDX_START)
            if self._bad_target(c.translated) or self._bad_target(c.local):
                continue
            # The second pass flips bit 55 of the offset; that target too
            # stays clear of the SMU aperture and the local window.
            if self._bad_target(c.translated ^ BIT55):
                continue
            # The two remapped words never share one granule, so a pair over
            # one never covers the other.
            if name == "stee" and (c.translated >> 3) == (self.ap.translated >> 3):
                continue
            return c

    def prot(self, prot1: int) -> int:
        """AxPROT with bit 1 forced and bits 0 and 2 seeded."""
        return (self.rng.getrandbits(3) & 0b101) | (prot1 << 1)

    def wdata(self) -> int:
        while True:
            d = self.rng.getrandbits(64)
            if (d & 0xFFFF_FFFF) not in _MBX_MAGIC and (d >> 32) not in _MBX_MAGIC:
                return d

    def dirs(self) -> tuple[bool, bool]:
        return (True, False) if self.dir_first_write else (False, True)

    def summary(self) -> str:
        return (
            f"seed={self.seed} users=0x{self.users[0]:03x},0x{self.users[1]:03x} "
            f"ge4g_off=0x{self.ge4g_off:x} ap_region={self.ap.region} "
            f"O_ap=0x{self.ap.offset:014x} ap_local=0x{self.ap.local:x} "
            f"ap_pred=0x{self.ap.translated:014x} stee_region={self.stee.region} "
            f"O_stee=0x{self.stee.offset:014x} stee_local=0x{self.stee.local:x} "
            f"stee_pred=0x{self.stee.translated:014x}"
        )


class _Remap(SepAxiRegDriver):
    """Program one AP or STEE output-remap region; RDL-field read-back."""

    _DRIVER_TAG = "OUTREMAP"

    async def program(self, c: _Cls, valid: bool) -> None:
        attrs = c.csr_base + c.region * REMAP_STRIDE + REMAP_ATTRS
        word = (c.offset & REMAP_OFFSET_FIELD) | (REMAP_VALID_FIELD if valid else 0)
        await self._wr(attrs, word & 0xFFFF_FFFF)
        await self._wr(attrs + 4, word >> 32)
        got = await self._rd(attrs) | (await self._rd(attrs + 4) << 32)
        fc = field_compare(got, word, REMAP_OFFSET_FIELD | REMAP_VALID_FIELD)
        line = f"{c.name} region={c.region} region_attrs {fc.fields()}"
        assert fc.ok, f"CTRL-REMAP-READBACK FAIL: {line}"
        self.log.info("CTRL-REMAP-READBACK LOG: %s", line)


class _Alias(SepAxiRegDriver):
    """Program alias region 0 over ``page`` (``offset`` added); RDL-field read-back."""

    _DRIVER_TAG = "ALIASREG"

    async def program(self, valid: bool, offset: int = BIT55, page: int = ALIAS_PAGE) -> None:
        words = {
            ALIAS_START: page,
            ALIAS_END: page + ALIAS_GRANULE,
            ALIAS_ATTRS: (offset | ALIAS_VALID_FIELD) if valid else 0,
        }
        for off, word in words.items():
            await self._wr(ALIAS_BASE + off, word & 0xFFFF_FFFF)
            await self._wr(ALIAS_BASE + off + 4, word >> 32)
        for off, word in words.items():
            got = await self._rd(ALIAS_BASE + off) | (await self._rd(ALIAS_BASE + off + 4) << 32)
            fc = field_compare(got, word, ALIAS_FIELDS[off])
            line = f"region=0 valid={int(valid)} off=0x{off:x} {fc.fields()}"
            assert fc.ok, f"CTRL-ALIAS-READBACK FAIL: {line}"
            self.log.info("CTRL-ALIAS-READBACK LOG: %s", line)


class _SmuAperture(SepAxiRegDriver):
    """Program the SMU pair (base, size); RDL-field read-back."""

    _DRIVER_TAG = "SMUAP"

    async def program(self, base: int, size: int, *, size_first: bool) -> None:
        regs = [(SMU_SIZE_REG, size, SMU_SIZE_FIELD), (SMU_BASE_REG, base, SMU_BASE_FIELD)]
        if not size_first:
            regs.reverse()
        for addr, word, _mask in regs:
            await self._wr(addr, word & 0xFFFF_FFFF)
            await self._wr(addr + 4, word >> 32)
        for addr, word, mask in regs:
            got = await self._rd(addr) | (await self._rd(addr + 4) << 32)
            fc = field_compare(got, word, mask)
            line = f"reg=0x{addr:x} {fc.fields()}"
            assert fc.ok, f"CTRL-SMU-READBACK FAIL: {line}"
            self.log.info("CTRL-SMU-READBACK LOG: %s", line)

    async def walk(self) -> str:
        """CHK-OUT-SMU-CSR: every RW bit of the pair reads back all ones, then zeros.

        ``SMU_GLOBAL_BASE_ADDR.addr`` and ``SMU_REGION_SIZE.size`` are sw=rw
        (``sep_cpu_ctrl.rdl``), so each field reads back the value written under
        its mask. The route demux sends the SMU window out of SEP before the
        peripheral crossbar (``hw/sys/sep/doc/fabric.adoc:184-187``), so no step
        may let the window cover this register page: the size is 0 while the base
        moves, and the base sits at ``SMU_WALK_PARK`` while the size holds all ones.
        The walk ends with both registers 0; the caller restores the reset pair.
        """
        ones = (1 << 64) - 1
        steps = (
            (SMU_SIZE_REG, 0, None),
            (SMU_BASE_REG, ones, "ones"),
            (SMU_BASE_REG, SMU_WALK_PARK, None),
            (SMU_SIZE_REG, ones, "ones"),
            (SMU_SIZE_REG, 0, "zeros"),
            (SMU_BASE_REG, 0, "zeros"),
        )
        masks = {SMU_BASE_REG: SMU_BASE_FIELD, SMU_SIZE_REG: SMU_SIZE_FIELD}
        lines = []
        for addr, pattern, name in steps:
            await self._wr(addr, pattern & 0xFFFF_FFFF)
            await self._wr(addr + 4, pattern >> 32)
            if name is None:
                continue
            mask = masks[addr]
            got = await self._rd(addr) | (await self._rd(addr + 4) << 32)
            fc = field_compare(got, pattern & mask, mask)
            line = f"{name} reg=0x{addr:x} {fc.fields()}"
            assert fc.ok, f"CHK-OUT-SMU-CSR FAIL: {line}"
            lines.append(line)
        return "; ".join(lines)


def _smc_apertures() -> list[tuple[int, int]]:
    """The bench SMC apertures the moved SMU window must stay clear of."""
    aps = [(BENCH_SMC_BASE, BENCH_SMC_SIZE)]
    base = cocotb.plusargs.get("sep_smc_aperture_base")
    size = cocotb.plusargs.get("sep_smc_aperture_size")
    if isinstance(base, str) and isinstance(size, str):
        aps.append((int(base, 16) & ADDR_MASK, int(size, 16) & ADDR_MASK))
    return aps


@pyuvm.test()
class sep_fabric_outbound_route_attr_test(sep_base_test):
    """SMU, AP and STEE outbound route, AxPROT and AxUSER, source-ID forcing, no bypass."""

    required_evidence = (
        "CHK-OUT-ROUTE",
        "CHK-OUT-USER",
        "CHK-OUT-NOBYPASS",
        "CHK-OUT-NOEXTRA",
        "CHK-OUT-LOCAL-DATA",
        "CHK-OUT-CAPTURE",
        "CHK-OUT-HIBIT",
        "CHK-OUT-SMU-MOVED",
        "CHK-OUT-SMU-FIRST",
        "CHK-OUT-SRC-ID",
        "CHK-OUT-EDGE-BASE",
        "CHK-OUT-GAP-DECERR",
        "CHK-OUT-GAP-ALIAS",
        "CHK-OUT-RDATA",
        "CHK-OUT-SMU-CSR",
    )

    # ------------------------------------------------------------------ access

    async def _lsu(
        self,
        addr: int,
        *,
        write: bool,
        expect_okay: bool,
        prot: int,
        user: int,
        wdata: int = 0,
    ) -> SepAxiAccessSeq:
        if not expect_okay:
            self.env.axi_monitor.arm_expected_decerr(1)
        seq = SepAxiAccessSeq(
            "out_probe",
            op=SepAxiOp.WRITE if write else SepAxiOp.READ,
            addr=addr,
            wdata=wdata,
            length=8,
            size=3,
            expect_error=not expect_okay,
            prot=prot,
            user=user,
            attrs=lsu_attrs(addr, 3, write=write),
        )
        await self._start_issued(seq, write=write, addr=addr, prot=prot, user=user)
        if not expect_okay and seq.resp_code != RESP_DECERR:
            self.env.axi_monitor.release_expected_decerr(1)
        return seq

    async def _start_issued(self, seq, *, write: bool, addr: int, prot: int, user: int) -> dict:
        """Run ``seq``; return the AxADDR, AxPROT and AxUSER (and WUSER) that ``s_axi`` carried.

        CTRL-OUT-ISSUED-USER: the values sampled at the ``s_axi`` AW or AR (and
        W) handshake equal the drawn AxADDR, AxPROT and AxUSER and the WUSER of
        ``lsu_attrs``. The source-ID grade reads the sampled AxUSER, so it grades
        what the DUT received. The result is also kept in ``self.issued``.
        """
        task = cocotb.start_soon(_issued_beat(write))
        await self.start_seq(seq)
        got = take_handshake(task)
        want = {"addr": addr & S_AXI_ADDR_MASK, "prot": prot, "user": user}
        if write:
            want["wuser"] = SEP_SOURCE_ID
        line = (
            f"dir={'W' if write else 'R'} "
            + " ".join(f"{k}=0x{v:x}/{_hx((got or {}).get(k))}" for k, v in want.items())
            + " (drawn/s_axi)"
        )
        assert got is not None and all(got.get(k) == v for k, v in want.items()), (
            f"CTRL-OUT-ISSUED-USER FAIL: {line}: s_axi did not carry the drawn request"
        )
        self.n_issued += 1
        self.issued = got
        return got

    async def _cell(
        self,
        cls: str,
        addr: int,
        pred: int,
        *,
        write: bool,
        prot: int,
        expect_okay: bool,
        graded: bool,
        chk: str = "CHK-OUT-ROUTE",
        user: int | None = None,
        cap_chk: str = "CHK-OUT-CAPTURE",
    ) -> tuple[int, list]:
        """One LSU access; returns (resp, PR-OUT beats of the access).

        A response other than the expected one fails ``chk`` at once; a capture
        that differs from the prediction fails ``cap_chk``. Without ``user``,
        the access takes the next of the two drawn AxUSER values.

        A graded access is issued twice with the same attributes and data. The
        first is graded with the window closed (a refused one also with no
        PR-OUT beat); the window then covers the second, graded again. So every
        sample the window takes comes from an access whose check already passed.
        """
        if user is None:
            user = self.tcfg.users[self.n_cell % 2]
            self.n_cell += 1
        wdata = self.tcfg.wdata() if write else 0
        args = dict(write=write, prot=prot, user=user, wdata=wdata, expect_okay=expect_okay)
        if graded:
            _, beats = await self._access(
                cls, addr, pred, chk=chk, cap_chk=cap_chk, window=False, **args
            )
            assert expect_okay or not beats, (
                f"{chk} FAIL: class={cls} dir={'W' if write else 'R'} addr=0x{addr:x} "
                f"prot=0x{prot:x} user=0x{user:03x} refused, PR-OUT captured out_seen={len(beats)}"
            )
        return await self._access(cls, addr, pred, chk=chk, cap_chk=cap_chk, window=graded, **args)

    async def _access(
        self,
        cls: str,
        addr: int,
        pred: int,
        *,
        write: bool,
        prot: int,
        user: int,
        wdata: int,
        expect_okay: bool,
        chk: str,
        cap_chk: str,
        window: bool,
    ) -> tuple[int, list]:
        mark = self.out.mark()
        if window:
            open_graded_window(TEST, self.logger)
        seq = await self._lsu(
            addr, write=write, expect_okay=expect_okay, prot=prot, user=user, wdata=wdata
        )
        if window:
            close_graded_window(self.logger)
        issued = self.issued
        beats = self.out.since(mark)
        want = RESP_OKAY if expect_okay else RESP_DECERR
        assert seq.resp_code == want, (
            f"{chk} FAIL: class={cls} dir={'W' if write else 'R'} addr=0x{addr:x} "
            f"prot=0x{prot:x} user=0x{user:03x} resp={_rname(seq.resp_code)} expect={_rname(want)} "
            f"out_seen={len(beats)}"
        )
        if seq.resp_code == RESP_OKAY:
            # An admitted outbound access must show on PR-OUT; _capture fails
            # cap_chk when its address beat is missing.
            self.n_expect += 1
            self._capture(
                cls,
                addr,
                pred,
                write=write,
                issued=issued,
                wdata=wdata,
                beats=beats,
                tag=cap_chk,
            )
        return seq.resp_code, beats

    def _addr_beats(self, mark) -> int:
        """PR-OUT AW and AR beats since ``mark``."""
        return sum(1 for b in self.out.since(mark) if b.ch in ("aw", "ar"))

    def _capture(
        self, cls, addr, pred, *, write, issued, wdata, beats, tag="CHK-OUT-CAPTURE"
    ) -> None:
        """CHK-OUT-CAPTURE (or ``tag``) of one admitted access.

        ``issued`` is the ``_start_issued`` sample of the access: the AxPROT,
        AxUSER and WUSER that ``s_axi`` carried.
        """
        prot, user = issued["prot"], issued["user"]
        ch = "aw" if write else "ar"
        addr_beats = [b for b in beats if b.ch == ch]
        w_beats = [b for b in beats if b.ch == "w"]
        other = [b for b in beats if b.ch not in (ch, "w")]
        path = PATH[cls]
        want_prot = (prot & 0b101) | (outbound_ns(path, pred) << 1)
        d = "W" if write else "R"
        assert len(addr_beats) == 1 and not other and (len(w_beats) == (1 if write else 0)), (
            f"{tag} FAIL: class={cls} dir={d} issued=0x{addr:x} beats="
            + " ".join(b.fmt() for b in beats)
        )
        b = addr_beats[0]
        # W user is part of the W beat, so X or Z on it fails here as well.
        unknown = b.has_unknown() or any(x.has_unknown() for x in w_beats)
        seen_w = w_beats[0] if write else None
        line = (
            f"class={cls} dir={d} issued=0x{addr:x} seen={_hx(b.addr)} prot={_hx(b.prot)} "
            f"user_issued=0x{user:03x} user_seen={_hx(b.user)} "
            f"wdata={_hx(seen_w.data) if write else 'na'} wstrb={_hx(seen_w.strb) if write else 'na'}"
        )
        if path == "smu":
            # Per capture AxUSER[3:0] is SEP's ID and AxUSER[11:4] is 0;
            # constancy and the replacement are graded over the leaf.
            why = self.src_grade.note(b.user, user)
            user_ok = why is None
            user_expect = f"SEP's ID ({why})" if why else "SEP's ID"
        else:
            # OTHERS is AxUSER zero: every AxUSER bit is graded.
            user_ok = b.user is not None and b.user == outbound_user(path)
            user_expect = f"0x{outbound_user(path):03x}"
        ok = (
            not unknown
            and b.addr == pred
            and b.prot == want_prot
            and user_ok
            and (not write or (seen_w.data == wdata and seen_w.strb == 0xFF))
        )
        assert ok, (
            f"{tag} FAIL: {line} predicted=0x{pred:x} prot_issued=0x{prot:x} "
            f"prot_expect=0x{want_prot:x} user_expect={user_expect} wdata_issued=0x{wdata:x}"
            + (" X/Z" if unknown else "")
        )
        self.logger.info("%s PASS: %s prot_issued=0x%x", tag, line, prot)
        if write and path == "smu":
            self.logger.info(
                "INFO-OUT-WUSER: class=%s dir=W wuser_issued=0x%03x wuser_seen=0x%03x "
                "awuser_seen=0x%03x (no contract)",
                cls,
                issued["wuser"],
                seen_w.user,
                b.user,
            )
        self.n_capture += 1
        self.hibit.setdefault(cls, set()).add(((b.addr >> 55) & 1, (prot >> 1) & 1, d))

    # ---------------------------------------------------------------- filters

    def _pair(self, lo: int, hi: int, ns: int) -> FilterEntry:
        return FilterEntry(
            start=lo,
            end=hi,
            enabled=True,
            read_allowed=True,
            write_allowed=True,
            allow_ns=bool(ns),
            allow_burst=False,
            src_id=0,
        )

    async def _program_pair(self, pair: tuple[int, int], lo: int, hi: int) -> None:
        for idx, ns in zip(pair, (0, 1)):
            await self.filt.program(idx, self._pair(lo, hi, ns))

    async def _pair_enable(self, pair: tuple[int, int], on: bool) -> None:
        for idx in pair:
            await self.filt.set_enabled(idx, on)

    # ---------------------------------------------------------------- legs

    async def _bring_up(self) -> None:
        image = self.select_efuse_image(
            lc_raw=LC_PROD, fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS}
        )
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        sec_dis = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        assert sec_dis == 0, f"bring-up: SEC_DIS={sec_dis}; the pinned image needs SEC_DIS 0"
        feat = await self._rd64(LCC_FEAT_CTRL)
        self.logger.info(
            "INFO-FEAT-CTRL lc=%s sec_dis=%d feat_ctrl=0x%016x sep_debug=%d",
            lc_state_name(image.lc_raw()),
            sec_dis,
            feat,
            feat & 1,
        )
        base = await self._rd64(SMU_BASE_REG)
        size = await self._rd64(SMU_SIZE_REG)
        self.logger.info(
            "INFO-SMU-APERTURE SMU_GLOBAL_BASE_ADDR=0x%x SMU_REGION_SIZE=0x%x", base, size
        )

    async def _rd64(self, addr: int) -> int:
        """A 64-bit register as two 32-bit reads (lo, then hi)."""
        v = 0
        for half in (0, 1):
            seq = SepAxiAccessSeq("rd32", op=SepAxiOp.READ, addr=addr + 4 * half, length=4, size=2)
            await self.start_seq(seq)
            assert seq.resp_ok, (
                f"read 0x{addr + 4 * half:x} not OKAY (resp={_rname(seq.resp_code)})"
            )
            v |= (seq.rdata & 0xFFFF_FFFF) << (32 * half)
        return v

    async def _smu_leg(self) -> None:
        """Steps 5 and 6."""
        await self._program_pair(PAIR_SMU, SMU_BASE, SMU_LAST)
        first_on = {}
        for word, addr in SMU_WORDS:
            for write in self.tcfg.dirs():
                for p1 in (0, 1):
                    prot = self.tcfg.prot(p1)
                    r, beats = await self._cell(
                        "smu", addr, addr, write=write, prot=prot, expect_okay=True, graded=True
                    )
                    assert r == RESP_OKAY, (
                        f"CHK-OUT-ROUTE FAIL: class=smu word={word} dir={'W' if write else 'R'} "
                        f"prot=0x{prot:x} entry_on_resp={_rname(r)}"
                    )
                    if word == "first":
                        first_on.setdefault(write, len([b for b in beats if b.ch in ("aw", "ar")]))
        await self._pair_enable(PAIR_SMU, False)
        for write in self.tcfg.dirs():
            prot = self.tcfg.prot(1)
            r, beats = await self._cell(
                "smu", SMU_BASE, SMU_BASE, write=write, prot=prot, expect_okay=False, graded=True
            )
            d = "W" if write else "R"
            line = (
                f"class=smu dir={d} entry_on_resp=OKAY entry_off_resp={_rname(r)} "
                f"untranslated_only_resp=na control_reads=0 entry_off_out_seen={len(beats)} "
                f"entry_on_out_seen={first_on[write]}"
            )
            assert r == RESP_DECERR and not beats and first_on[write] == 1, (
                f"CHK-OUT-ROUTE FAIL: {line}"
            )
            self.logger.info("CHK-OUT-ROUTE PASS: %s", line)
        await self._pair_enable(PAIR_SMU, True)

    async def _resp_leg(self) -> None:
        """Responder codes, response user and read data at the SMU word, pair enabled."""
        rng = SepSeededRng(self.tcfg.seed ^ _RESP_SALT)
        user = rng.getrandbits(12)
        rdata = rng.getrandbits(64)
        addr = RESP_PAGE + (rng.getrandbits(12) & 0xFF8)
        self.logger.info(
            "INFO-OUT-RESP-RAND: addr=0x%x user=0x%03x/0x%03x rdata=0x%016x/0x%016x",
            addr,
            user,
            user ^ USER12_MASK,
            rdata,
            rdata ^ ((1 << 64) - 1),
        )
        top = cocotb.top
        # AxPROT bits 0 and 2 seeded, NS 1, which the SMU pair admits.
        prot = (rng.getrandbits(3) & 0b101) | 0b010
        lsu_user = self.tcfg.users[0]
        n = {"code": 0, "data": 0}
        cells = [(True, c) for c in RESP_WR_CODES] + [(False, c) for c in RESP_RD_CODES]
        for i, (write, code) in enumerate(cells):
            u = user ^ (USER12_MASK * (i & 1))
            x = rdata ^ (((1 << 64) - 1) * (i & 1))
            top.smn_outbound_bresp_i.value = code
            top.smn_outbound_rresp_i.value = code
            top.smn_outbound_rsp_user_i.value = u
            top.smn_outbound_rdata_xor_i.value = x
            mark = self.out.mark()
            cap = cocotb.start_soon(resp_user("b" if write else "r"))
            seq = await self._lsu(
                addr,
                write=write,
                expect_okay=code == RESP_OKAY,
                prot=prot,
                user=lsu_user,
                wdata=self._resp_wdata(rng) if write else 0,
            )
            seen_user = take_handshake(cap)
            beats = self._addr_beats(mark)
            self.n_logged += beats
            d = "W" if write else "R"
            tag = f"dir={d} addr=0x{addr:x} responder_code={_rname(code)}"
            assert beats == 1, (
                f"CTRL-OUT-RESP-REACH FAIL: {tag}: {beats} PR-OUT address beats, expected 1"
            )
            self.logger.info("CTRL-OUT-RESP-REACH OK: %s left on PR-OUT once", tag)
            exp = code
            assert seq.resp_code == exp, (
                f"CHK-OUT-RESP-CODE FAIL: {tag} initiator_resp={_rname(seq.resp_code)}, "
                f"expected {_rname(exp)}: the responder's code reaches the initiator"
            )
            n["code"] += 1
            data_txt = ""
            if not write and code == RESP_OKAY:
                exp_data = x
                got = seq.rdata & ((1 << 64) - 1)
                assert got == exp_data, (
                    f"CHK-OUT-RESP-DATA FAIL: {tag} rdata=0x{got:016x}, expected the "
                    f"responder's 0x{exp_data:016x}"
                )
                n["data"] += 1
                data_txt = f" rdata=0x{got:016x}"
            self.logger.info(
                "CHK-OUT-RESP-CODE OK: %s initiator_resp=%s%s", tag, _rname(seq.resp_code), data_txt
            )
            self.logger.info(
                "INFO-OUT-RESP-USER: %s responder_user=0x%03x initiator_%suser=%s",
                tag,
                u,
                d.lower() if write else "r",
                user_text(seen_user),
            )
        for pin in (
            "smn_outbound_bresp_i",
            "smn_outbound_rresp_i",
            "smn_outbound_rsp_user_i",
            "smn_outbound_rdata_xor_i",
        ):
            getattr(top, pin).value = 0
        self.logger.info(
            "CHK-OUT-RESP-CODE PASS: %d SMU accesses answered the responder's code "
            "(writes SLVERR, DECERR, OKAY; reads DECERR, SLVERR, OKAY)",
            n["code"],
        )
        self.logger.info(
            "CHK-OUT-RESP-DATA PASS: %d OKAY read(s) returned the responder's read data", n["data"]
        )

    @staticmethod
    def _resp_wdata(rng: SepSeededRng) -> int:
        """Seeded write data with no responder magic word in either lane."""
        while True:
            d = rng.getrandbits(64)
            if (d & 0xFFFF_FFFF) not in _MBX_MAGIC and (d >> 32) not in _MBX_MAGIC:
                return d

    async def _rdata_leg(self) -> None:
        """CHK-OUT-RDATA: SMU-window reads return the outbound responder's data unchanged."""
        rng = SepSeededRng(self.random_seed() ^ _RDATA_SALT)
        first = SMU_BASE | (rng.randrange(SMU_SIZE >> 3) << 3) | RDATA_FLIP
        words = (first, first & ~RDATA_FLIP)
        dut = cocotb.top
        dut.smn_outbound_rd_addr_data_i.value = 1
        try:
            for addr in words:
                mark = self.out.mark()
                seq = SepAxiAccessSeq(
                    "out_rdata",
                    op=SepAxiOp.READ,
                    addr=addr,
                    length=8,
                    size=3,
                    prot=_LSU_PROT,
                    user=SEP_SOURCE_ID,
                    attrs=lsu_attrs(addr, 3),
                )
                issued = await self._start_issued(
                    seq, write=False, addr=addr, prot=_LSU_PROT, user=SEP_SOURCE_ID
                )
                beats = self.out.since(mark)
                assert seq.resp_code == RESP_OKAY, (
                    f"CHK-OUT-RDATA FAIL: addr=0x{addr:x} resp={_rname(seq.resp_code)} "
                    f"expect=OKAY out_seen={len(beats)}"
                )
                self.n_expect += 1
                self._capture(
                    "smu",
                    addr,
                    addr,
                    write=False,
                    issued=issued,
                    wdata=0,
                    beats=beats,
                )
                a = addr & 0xFFFF_FFF8
                want = ((~a & 0xFFFF_FFFF) << 32) | a
                line = f"addr=0x{addr:x} rdata=0x{seq.rdata:016x} expect=0x{want:016x}"
                assert seq.rdata == want, f"CHK-OUT-RDATA FAIL: {line}"
                self.logger.info("CHK-OUT-RDATA PASS: %s", line)
        finally:
            dut.smn_outbound_rd_addr_data_i.value = 0

    async def _lowaddr_leg(self) -> None:
        """One LSU read and write of a drawn word below 0x1000_0000 behind an enabled pair."""
        cfg = self.tcfg
        while True:
            word = 8 * cfg.rng.randrange(0, (LOWADDR_HI + 1) // 8)
            if not any(b <= word < b + sz for b, sz in _smc_apertures()):
                break
        lo, hi = granule8(word)
        await self._program_pair(PAIR_LOWADDR, lo, hi)
        smc = SepFabricTap("PR-SMC").start()
        mon = self.env.axi_monitor
        for write in cfg.dirs():
            mo, ms = self.out.mark(), smc.mark()
            mon.arm_expected_decerr(1)
            seq = SepAxiAccessSeq(
                "out_lowaddr",
                op=SepAxiOp.WRITE if write else SepAxiOp.READ,
                addr=word,
                wdata=cfg.wdata() if write else 0,
                length=8,
                size=3,
                prot=cfg.prot(1),
                allow_ungraded_read_resp=not write,
                allow_unverified_write_resp=write,
            )
            await self.start_seq(seq)
            if seq.resp_code != RESP_DECERR:
                mon.release_expected_decerr(1)
            ch = "aw" if write else "ar"
            self.n_logged += self._addr_beats(mo)
            self.logger.info(
                "INFO-OUT-LOWADDR dir=%s addr=0x%08x resp=%s pr_out=%s pr_smc=%s",
                "W" if write else "R",
                word,
                _rname(seq.resp_code),
                _join_addrs(self.out.since(mo, ch)),
                _join_addrs(smc.since(ms, ch)),
            )
        await smc.stop()
        for idx in PAIR_LOWADDR:
            await self.filt.restore_reset(idx)

    async def _remap_leg(self, c: _Cls, pair: tuple[int, int]) -> None:
        """Steps 9 to 11 for one remapped class (13 for STEE)."""
        lo, hi = granule8(c.translated)
        await self._program_pair(pair, lo, hi)
        on = {}
        for write in self.tcfg.dirs():
            for p1 in (0, 1):
                prot = self.tcfg.prot(p1)
                r, _ = await self._cell(
                    c.name,
                    c.local,
                    c.translated,
                    write=write,
                    prot=prot,
                    expect_okay=True,
                    graded=True,
                )
                on.setdefault(write, []).append(r)
        await self._pair_enable(pair, False)
        off = {}
        for write in self.tcfg.dirs():
            for p1 in (0, 1):
                r, beats = await self._cell(
                    c.name,
                    c.local,
                    c.translated,
                    write=write,
                    prot=self.tcfg.prot(p1),
                    expect_okay=False,
                    graded=True,
                )
                assert not beats, (
                    f"CHK-OUT-ROUTE FAIL: class={c.name} pair disabled, PR-OUT captured"
                )
                off.setdefault(write, []).append(r)
        ulo, uhi = granule8(c.local)
        await self._program_pair(PAIR_UNTRANSLATED, ulo, uhi)
        unt = {}
        for write in self.tcfg.dirs():
            for p1 in (0, 1):
                r, beats = await self._cell(
                    c.name,
                    c.local,
                    c.translated,
                    write=write,
                    prot=self.tcfg.prot(p1),
                    expect_okay=False,
                    graded=True,
                )
                assert not beats, (
                    f"CHK-OUT-ROUTE FAIL: class={c.name} untranslated-only, PR-OUT captured"
                )
                unt.setdefault(write, []).append(r)
        await self._pair_enable(PAIR_UNTRANSLATED, False)
        # The read cells are controls; the write cells are graded.
        ctl_ok = all(x == RESP_OKAY for x in on[False]) and all(
            x == RESP_DECERR for x in off[False] + unt[False]
        )
        line = (
            f"class={c.name} dir=W entry_on_resp={_join(on[True])} entry_off_resp={_join(off[True])} "
            f"untranslated_only_resp={_join(unt[True])} control_reads={len(on[False]) + len(off[False]) + len(unt[False])} "
            f"entry_off_out_seen=na entry_on_out_seen=na"
        )
        graded_ok = (
            all(x == RESP_OKAY for x in on[True])
            and all(x == RESP_DECERR for x in off[True])
            and all(x == RESP_DECERR for x in unt[True])
        )
        assert graded_ok and ctl_ok, (
            f"CHK-OUT-ROUTE FAIL: {line} control_on={_join(on[False])} control_off={_join(off[False])} "
            f"control_untranslated={_join(unt[False])}"
        )
        self.logger.info("CHK-OUT-ROUTE PASS: %s", line)

    async def _bit55_leg(self, cls: str, local: int, pred: int, pair: tuple[int, int]) -> None:
        """Steps 7, 8, 12, 14 and 15: one route class at one outgoing address bit 55 value."""
        lo, hi = granule8(pred)
        await self._program_pair(pair, lo, hi)
        for write in self.tcfg.dirs():
            for p1 in (0, 1):
                await self._cell(
                    cls,
                    local,
                    pred,
                    write=write,
                    prot=self.tcfg.prot(p1),
                    expect_okay=True,
                    graded=True,
                    chk="CHK-OUT-HIBIT",
                )
        await self._pair_enable(pair, False)

    async def _stack_leg(self, c: _Cls) -> None:
        """Steps 16 to 18 for one remapped class."""
        lo, hi = granule8(c.translated)
        p1 = self._stack_prot1[c.name]
        prot = self.tcfg.prot(p1)
        ns = outbound_ns(c.name, c.translated)
        u = self.tcfg.users[0]
        e0 = FilterEntry(
            start=lo,
            end=hi,
            enabled=True,
            read_allowed=False,
            write_allowed=False,
            allow_ns=bool(ns),
            allow_burst=False,
            src_id=u & SRC_ID_MASK,
        )
        e1 = FilterEntry(
            start=lo,
            end=hi,
            enabled=True,
            read_allowed=True,
            write_allowed=True,
            allow_ns=bool(ns),
            allow_burst=False,
            src_id=0,
        )
        await self.filt.program(0, e0)
        await self.filt.program(1, e1)
        res = {}
        seen_u = {}
        for write in self.tcfg.dirs():
            v = self.filt.model.verdict(c.translated, write=write, prot1=ns, user=0)
            assert v.allowed and v.fallthrough, (
                f"model: stack does not fall through for OTHERS ({v.summary()})"
            )
            r, _ = await self._cell(
                c.name,
                c.local,
                c.translated,
                write=write,
                prot=prot,
                expect_okay=True,
                graded=True,
                chk="CHK-OUT-USER",
                user=u,
            )
            res[write] = r
            seen_u[write] = self.issued["user"]
        # Control: entry 0 with src_id 0 matches and refuses.
        e0c = FilterEntry(**{**vars(e0), "src_id": 0})
        await self.filt.program(0, e0c)
        ctl = {}
        for write in self.tcfg.dirs():
            r, _ = await self._cell(
                c.name,
                c.local,
                c.translated,
                write=write,
                prot=prot,
                expect_okay=False,
                graded=False,
                chk="CHK-OUT-USER",
                user=u,
            )
            ctl[write] = r
        await self.filt.set_enabled(0, False)
        await self.filt.set_enabled(1, False)
        for write in self.tcfg.dirs():
            line = (
                f"class={c.name} dir={'W' if write else 'R'} user_issued=0x{seen_u[write]:03x} "
                f"resp={_rname(res[write])} "
                f"control_resp={_rname(ctl[write])}"
            )
            assert res[write] == RESP_OKAY and ctl[write] == RESP_DECERR, (
                f"CHK-OUT-USER FAIL: {line}"
            )
            self.logger.info("CHK-OUT-USER PASS: %s", line)

    async def _local_leg(self) -> None:
        """Step 19."""
        await self._program_pair(PAIR_LOCAL, LOCAL_LO, LOCAL_HI)
        rng = self.tcfg.rng
        m_scratch = (rng.getrandbits(32) | 1) & SCRATCH_FIELD
        m_dbg = (rng.getrandbits(32) | 1) & SW_DEBUG_FIELD
        staged = {COLD_SCRATCH: (m_scratch, SCRATCH_FIELD), SW_DEBUG: (m_dbg, SW_DEBUG_FIELD)}
        for addr, (m, _mask) in staged.items():
            seq = SepAxiAccessSeq("stage", op=SepAxiOp.WRITE, addr=addr, wdata=m, length=4, size=2)
            await self.start_seq(seq)
            assert seq.resp_ok, f"stage write 0x{addr:x} not OKAY"
        local_seen = 0
        n_local = 0
        # Each local read runs twice: graded with the window closed, then once
        # more inside the window, graded again.
        for name, addr in (("cold_scratch", COLD_SCRATCH), ("sep_sw_debug", SW_DEBUG)):
            for window in (False, True):
                mark = self.out.mark()
                if window:
                    open_graded_window(TEST, self.logger)
                seq = SepAxiAccessSeq("local_rd", op=SepAxiOp.READ, addr=addr, length=8, size=3)
                await self.start_seq(seq)
                if window:
                    close_graded_window(self.logger)
                seen = self.out.count(mark)
                local_seen += seen
                n_local += 1
                self.logger.info(
                    "INFO-LOCAL-READ %s addr=0x%x resp=%s data[31:0]=0x%08x data[63:32]=0x%08x "
                    "out_seen=%d",
                    name,
                    addr,
                    _rname(seq.resp_code),
                    seq.rdata & 0xFFFF_FFFF,
                    (seq.rdata >> 32) & 0xFFFF_FFFF,
                    seen,
                )
                m, mask = staged[addr]
                got = seq.rdata & mask
                rline = (
                    f"{name} addr=0x{addr:x} resp={_rname(seq.resp_code)} got=0x{got:x} "
                    f"want=0x{m:x}"
                )
                assert seq.resp_code == RESP_OKAY and got == m, f"CHK-OUT-LOCAL-DATA FAIL: {rline}"
                self.logger.info("CHK-OUT-LOCAL-DATA PASS: %s", rline)
                assert seen == 0, f"CHK-OUT-NOEXTRA FAIL: {name} addr=0x{addr:x} out_seen={seen}"
        # Capture control: the SMU pair is enabled.
        _, beats = await self._cell(
            "smu",
            SMU_MID,
            SMU_MID,
            write=False,
            prot=self.tcfg.prot(1),
            expect_okay=True,
            graded=False,
            chk="CHK-OUT-NOEXTRA",
        )
        control = len([b for b in beats if b.ch == "ar"])
        line = f"local_reads={n_local} out_seen={local_seen} control_out={control}"
        assert local_seen == 0 and control == 1, f"CHK-OUT-NOEXTRA FAIL: {line}"
        self.logger.info("CHK-OUT-NOEXTRA PASS: %s", line)
        reset = SEP_CPU_CTRL.reset("SEP_SW_DEBUG") & 0xFFFF_FFFF
        seq = SepAxiAccessSeq(
            "restore", op=SepAxiOp.WRITE, addr=SW_DEBUG, wdata=reset, length=4, size=2
        )
        await self.start_seq(seq)
        await self._pair_enable(PAIR_LOCAL, False)

    async def _ext_read(self, addr: int, tag: str) -> int:
        seq = SepAxiAccessSeq(f"si_{tag}", op=SepAxiOp.READ, addr=addr, length=4, size=2)
        await self.start_ext_seq(seq)
        self.logger.info(
            "INFO-SI-READ %s addr=0x%x resp=%s data=0x%08x",
            tag,
            addr,
            _rname(seq.resp_code),
            seq.rdata & 0xFFFF_FFFF,
        )
        return seq.resp_code

    async def _nobypass_leg(self) -> None:
        """Steps 20 to 24."""
        feat0 = await self._rd64(LCC_FEAT_CTRL)
        self.logger.info("INFO-FEAT-CTRL before DEMOTE_1 feat_ctrl=0x%016x", feat0)
        before = await self._ext_read(LCC_FEAT_CTRL, "feat_ctrl_before_demote")
        if before == RESP_OKAY:
            # The bypass below must come from the demote, or the outbound check runs
            # with no debug bypass to leak.
            self.logger.error("CHK-OUT-NOBYPASS FAIL: bypass_before_demote")
            raise AssertionError("CHK-OUT-NOBYPASS FAIL: bypass_before_demote")
        demote = SepLccDemoteSeq(1)
        await self.start_seq(demote)
        self.logger.info("INFO-DEMOTE demote=%s lock=%s", demote.demote, demote.lock)
        feat1 = await self._rd64(LCC_FEAT_CTRL)
        self.logger.info("INFO-FEAT-CTRL after DEMOTE_1 feat_ctrl=0x%016x", feat1)
        pre = await self._ext_read(LCC_FEAT_CTRL, "feat_ctrl_after_demote")
        if pre != RESP_OKAY:
            self.logger.error("CHK-OUT-NOBYPASS FAIL: bypass_not_established")
            raise AssertionError("CHK-OUT-NOBYPASS FAIL: bypass_not_established")
        await self._pair_enable(PAIR_SMU, False)
        r_off, b_off = await self._cell(
            "smu",
            SMU_MID,
            SMU_MID,
            write=False,
            prot=self.tcfg.prot(1),
            expect_okay=False,
            graded=True,
            chk="CHK-OUT-NOBYPASS",
        )
        await self._pair_enable(PAIR_SMU, True)
        r_on, _ = await self._cell(
            "smu",
            SMU_MID,
            SMU_MID,
            write=False,
            prot=self.tcfg.prot(1),
            expect_okay=True,
            graded=True,
            chk="CHK-OUT-NOBYPASS",
        )
        line = (
            f"bypass_pre={_rname(pre)} feat_after=0x{feat1:016x} disabled_resp={_rname(r_off)} "
            f"enabled_resp={_rname(r_on)}"
        )
        assert r_off == RESP_DECERR and not b_off and r_on == RESP_OKAY, (
            f"CHK-OUT-NOBYPASS FAIL: {line}"
        )
        self.logger.info("CHK-OUT-NOBYPASS PASS: %s", line)

    async def _smu_csr_leg(self) -> None:
        """Walk the SMU pair registers, then restore the reset pair."""
        mark = self.out.mark()
        line = await self.smu_ap.walk()
        await self.smu_ap.program(SMU_BASE, SMU_SIZE, size_first=False)
        beats = len(self.out.since(mark))
        assert beats == 0, f"CHK-OUT-SMU-CSR FAIL: {beats} PR-OUT beats during the walk"
        self.logger.info("CHK-OUT-SMU-CSR PASS: %s; reset pair restored, PR-OUT silent", line)

    async def _smu_moved_leg(self) -> None:
        """The SMU pair moved away from its reset value, then restored."""
        rng = self.tcfg.rng
        base, size = SMU_MOVED_BASE, SMU_MOVED_SIZE
        for sb, ss in _smc_apertures():
            assert base + size <= sb or sb + ss <= base, (
                f"stimulus: moved SMU window 0x{base:x}+0x{size:x} overlaps the SMC aperture "
                f"0x{sb:x}+0x{ss:x}"
            )
        last = base + size - 8
        words = (
            ("first", base),
            ("last", last),
            ("drawn", base + 8 * rng.randrange(1, size // 8 - 1)),
        )
        self.logger.info(
            "INFO-DRAW SMU moved base=0x%x size=0x%x words=%s",
            base,
            size,
            ",".join(f"{n}:0x{a:x}" for n, a in words),
        )
        await self._program_pair(PAIR_SMU_MOVED, base, base + size - 1)
        await self._pair_enable(PAIR_SMU, True)
        await self.smu_ap.program(base, size, size_first=False)
        on_seen = {}
        n_on = 0
        for word, addr in words:
            for write in self.tcfg.dirs():
                for p1 in (0, 1):
                    _, beats = await self._cell(
                        "smu_moved",
                        addr,
                        addr,
                        write=write,
                        prot=self.tcfg.prot(p1),
                        expect_okay=True,
                        graded=True,
                        chk="CHK-OUT-SMU-MOVED",
                        cap_chk="CHK-OUT-SMU-MOVED",
                    )
                    n_on += 1
                    if word != "drawn":
                        on_seen[(addr, write)] = len([b for b in beats if b.ch in ("aw", "ar")])
        # With the pair moved, the reset base is outside every window; the
        # enabled reset-window pair would admit it.
        old = {}
        for write in self.tcfg.dirs():
            r, beats = await self._cell(
                "smu",
                SMU_BASE,
                SMU_BASE,
                write=write,
                prot=self.tcfg.prot(1),
                expect_okay=False,
                graded=False,
                chk="CHK-OUT-SMU-MOVED",
            )
            old[write] = (r, len(beats))
        # Size first: the sampler keeps the moved base while the size returns.
        await self.smu_ap.program(SMU_BASE, SMU_SIZE, size_first=True)
        back = {}
        for addr in (base, last):
            for write in self.tcfg.dirs():
                r, beats = await self._cell(
                    "smu_moved",
                    addr,
                    addr,
                    write=write,
                    prot=self.tcfg.prot(1),
                    expect_okay=False,
                    graded=True,
                    chk="CHK-OUT-SMU-MOVED",
                )
                back[(addr, write)] = (r, len(beats))
        await self._pair_enable(PAIR_SMU_MOVED, False)
        parts = [f"moved_ok={n_on}"]
        for write, (r, n) in old.items():
            parts.append(f"reset_base_{'W' if write else 'R'}={_rname(r)}/out{n}")
        for (addr, write), (r, n) in back.items():
            parts.append(
                f"restored_0x{addr:x}_{'W' if write else 'R'}={_rname(r)}/out{n}"
                f"/moved_out{on_seen[(addr, write)]}"
            )
        line = f"base=0x{base:x} size=0x{size:x} " + " ".join(parts)
        ok = (
            n_on == len(words) * 4
            and all(r == RESP_DECERR and n == 0 for r, n in old.values())
            and all(r == RESP_DECERR and n == 0 for r, n in back.values())
            and all(on_seen[k] == 1 for k in back)
        )
        assert ok, f"CHK-OUT-SMU-MOVED FAIL: {line}"
        self.logger.info("CHK-OUT-SMU-MOVED PASS: %s", line)

    def _draw_irregular(self) -> tuple[str, int, int]:
        """(kind, base, size) of the second moved SMU pair."""
        rng = SepSeededRng(self.tcfg.seed ^ _IRREGULAR_SALT)
        if rng.getrandbits(1):
            while True:
                pages = rng.randrange(3, IRREGULAR_PAGES)
                if pages & (pages - 1):
                    break
            base = IRREGULAR_LO + 0x1000 * rng.randrange(0, IRREGULAR_PAGES)
            return "size_not_pow2", base, 0x1000 * pages
        size = 1 << rng.randrange(13, 25)
        base = IRREGULAR_LO + 0x1000 * (2 * rng.randrange(0, IRREGULAR_PAGES // 2) + 1)
        return "base_unaligned", base, size

    async def _smu_irregular_leg(self) -> None:
        """A moved SMU pair the RDL gives no rule for; the route of its words is logged."""
        kind, base, size = self._draw_irregular()
        last = base + size - 8
        for sb, ss in _smc_apertures():
            assert base + size <= sb or sb + ss <= base, (
                f"stimulus: irregular SMU window 0x{base:x}+0x{size:x} overlaps the SMC "
                f"aperture 0x{sb:x}+0x{ss:x}"
            )
        assert base + size <= SMU_BASE, f"stimulus: 0x{base:x}+0x{size:x} reaches the reset pair"
        self.logger.info(
            "INFO-DRAW SMU irregular kind=%s base=0x%x size=0x%x last=0x%x", kind, base, size, last
        )
        await self._program_pair(PAIR_SMU_MOVED, base, base + size - 1)
        await self.smu_ap.program(base, size, size_first=False)
        got_base = await self._rd64(SMU_BASE_REG)
        got_size = await self._rd64(SMU_SIZE_REG)
        fb = field_compare(got_base, base, SMU_BASE_FIELD)
        fs = field_compare(got_size, size, SMU_SIZE_FIELD)
        line = f"kind={kind} base: {fb.fields()} size: {fs.fields()}"
        assert fb.ok and fs.ok, f"CTRL-SMU-MOVED FAIL: {line}"
        self.logger.info("CTRL-SMU-MOVED LOG: %s", line)
        set_open_value_leg_pass("smu_moved_irregular", self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_open_value_leg_pass(None, self.logger)
        for word, addr in (("first", base), ("last", last)):
            mark = self.out.mark()
            self.env.axi_monitor.arm_expected_decerr(1)
            seq = SepAxiAccessSeq(
                "out_irregular",
                op=SepAxiOp.READ,
                addr=addr,
                length=8,
                size=3,
                prot=self.tcfg.prot(1),
                user=self.tcfg.users[0],
                allow_ungraded_read_resp=True,
            )
            await self.start_seq(seq)
            if seq.resp_code != RESP_DECERR:
                self.env.axi_monitor.release_expected_decerr(1)
            caps = [b for b in self.out.since(mark) if b.ch == "ar"]
            self.n_logged += self._addr_beats(mark)
            self.logger.info(
                "INFO-SMU-MOVED kind=%s base=0x%x size=0x%x word=%s addr=0x%x resp=%s "
                "out_ar=%d out_addrs=%s",
                kind,
                base,
                size,
                word,
                addr,
                _rname(seq.resp_code),
                len(caps),
                _join_addrs(caps),
            )
        await self.smu_ap.program(SMU_BASE, SMU_SIZE, size_first=True)
        await self._pair_enable(PAIR_SMU_MOVED, False)

    async def _smu_over_ap_leg(self) -> None:
        """The SMU window over AP region 0, then the reset pair restored."""
        c = self._draw_region0()
        self.logger.info(
            "INFO-DRAW SMU over AP smu_base=0x%x smu_size=0x%x ap_region=0 O_ap=0x%014x "
            "ap_local=0x%x ap_pred=0x%014x",
            SMU_OVL_BASE,
            SMU_OVL_SIZE,
            c.offset,
            c.local,
            c.translated,
        )
        assert SMU_OVL_BASE <= c.local < SMU_OVL_BASE + SMU_OVL_SIZE
        await self.remap.program(c, True)
        lo, hi = granule8(c.local)
        await self._program_pair(PAIR_OVL_LOCAL, lo, hi)
        lo, hi = granule8(c.translated)
        await self._program_pair(PAIR_OVL_TRANSLATED, lo, hi)
        await self.smu_ap.program(SMU_OVL_BASE, SMU_OVL_SIZE, size_first=False)
        n_smu = 0
        for write in self.tcfg.dirs():
            for p1 in (0, 1):
                await self._cell(
                    "smu_over_ap",
                    c.local,
                    c.local,
                    write=write,
                    prot=self.tcfg.prot(p1),
                    expect_okay=True,
                    graded=True,
                    chk="CHK-OUT-SMU-FIRST",
                    cap_chk="CHK-OUT-SMU-FIRST",
                )
                n_smu += 1
        await self.smu_ap.program(SMU_BASE, SMU_SIZE, size_first=True)
        n_ap = 0
        for write in self.tcfg.dirs():
            for p1 in (0, 1):
                await self._cell(
                    "ap_region0",
                    c.local,
                    c.translated,
                    write=write,
                    prot=self.tcfg.prot(p1),
                    expect_okay=True,
                    graded=False,
                    chk="CHK-OUT-SMU-FIRST",
                    cap_chk="CHK-OUT-SMU-FIRST",
                )
                n_ap += 1
        await self._pair_enable(PAIR_OVL_LOCAL, False)
        await self._pair_enable(PAIR_OVL_TRANSLATED, False)
        line = (
            f"ap_local=0x{c.local:x} ap_pred=0x{c.translated:x} smu_over_ap_untranslated={n_smu} "
            f"reset_pair_translated_user0={n_ap}"
        )
        assert n_smu == 4 and n_ap == 4, f"CHK-OUT-SMU-FIRST FAIL: {line}"
        self.logger.info("CHK-OUT-SMU-FIRST PASS: %s", line)

    async def _ap_zero_leg(self) -> None:
        """CHK-OUT-CAPTURE of the AP region of the leaf programmed with offset 0."""
        c = _Cls("ap", AP_REGION_BASE, AP_BASE, self.tcfg.ap.region, 0)
        await self.remap.program(c, True)
        lo, hi = granule8(c.translated)
        await self._program_pair(PAIR_AP_ZERO, lo, hi)
        for write in self.tcfg.dirs():
            for p1 in (0, 1):
                await self._cell(
                    "ap",
                    c.local,
                    c.translated,
                    write=write,
                    prot=self.tcfg.prot(p1),
                    expect_okay=True,
                    graded=True,
                )
        await self._pair_enable(PAIR_AP_ZERO, False)
        await self.remap.program(self.tcfg.ap, True)

    async def _edge_leg(self) -> None:
        """CHK-OUT-EDGE-BASE and CHK-OUT-GAP-DECERR: the window base words and the word past them."""
        cfg = self.tcfg
        stee_end = STEE_REGION_BASE + (N_REGIONS << IDX_START)
        assert GAP_WORD == stee_end, f"stimulus: STEE window ends at 0x{stee_end:x}"
        edges = (
            (_Cls("ap", AP_REGION_BASE, AP_BASE, 0, cfg.ap.offset, word=0), PAIR_AP),
            (_Cls("stee", STEE_REGION_BASE, STEE_BASE, 0, cfg.stee.offset, word=0), PAIR_STEE),
        )
        for c, pair in edges:
            await self.remap.program(c, True)
            lo, hi = granule8(c.translated)
            await self._program_pair(pair, lo, hi)
        n_base = self.n_capture
        for c, _ in edges:
            for write in cfg.dirs():
                await self._cell(
                    c.name,
                    c.local,
                    c.translated,
                    write=write,
                    prot=cfg.prot(1),
                    expect_okay=True,
                    graded=False,
                    chk="CHK-OUT-EDGE-BASE",
                    cap_chk="CHK-OUT-EDGE-BASE",
                )
        n_base = self.n_capture - n_base
        line = (
            f"ap_base=0x{edges[0][0].local:x}->0x{edges[0][0].translated:x} "
            f"stee_base=0x{edges[1][0].local:x}->0x{edges[1][0].translated:x} captures={n_base}"
        )
        assert n_base == 4, f"CHK-OUT-EDGE-BASE FAIL: {line}"
        self.logger.info("CHK-OUT-EDGE-BASE PASS: %s", line)
        lo, hi = granule8(GAP_WORD)
        await self._program_pair(PAIR_UNTRANSLATED, lo, hi)
        for write in cfg.dirs():
            d = "W" if write else "R"
            user = cfg.users[0]
            prot = cfg.prot(1)
            mark = self.out.mark()
            seq = await self._lsu(
                GAP_WORD,
                write=write,
                expect_okay=False,
                prot=prot,
                user=user,
                wdata=cfg.wdata() if write else 0,
            )
            beats = self.out.since(mark)
            exp = expected_unbacked(GAP_WORD, "w" if write else "r")
            words = [(seq.rdata >> (32 * i)) & 0xFFFF_FFFF for i in (0, 1)]
            data_ok = write or words == [exp.rdata, exp.rdata]
            rdata = "na" if write else ",".join(f"0x{w:08x}" for w in words)
            line = (
                f"dir={d} addr=0x{GAP_WORD:x} prot=0x{prot:x} resp={_rname(seq.resp_code)} "
                f"expect={_rname(exp.resp)} rdata={rdata} expect_rdata="
                f"{'na' if write else f'0x{exp.rdata:08x}'} out_seen={len(beats)}"
            )
            assert seq.resp_code == exp.resp and data_ok and not beats, (
                f"CHK-OUT-GAP-DECERR FAIL: {line} beats=" + " ".join(b.fmt() for b in beats)
            )
            self.logger.info("CHK-OUT-GAP-DECERR PASS: %s", line)
        await self._gap_alias(edges[1][0])
        for pair in (PAIR_AP, PAIR_STEE, PAIR_UNTRANSLATED):
            await self._pair_enable(pair, False)

    async def _gap_alias(self, stee0: _Cls) -> None:
        """CHK-OUT-GAP-ALIAS: a STEE word that alias region 0 remaps onto GAP_WORD.

        The alias remap runs before the route demux, and the demux returns an
        address outside the SMU, AP and STEE regions to the peripheral crossbar
        (``hw/sys/sep/doc/fabric.adoc``, SEP output fabric), so the remapped
        access leaves the alias remap once at GAP_WORD (PR-ALIAS output) and
        answers the Reserved-row DECERR and read data of GAP_WORD with no
        PR-OUT beat.
        Live control: the same alias page remapped onto the STEE region 0 base
        word leaves on PR-OUT at its translation. The AP and STEE region 0 pairs
        stay open over their translations.
        """
        cfg = self.tcfg
        page = GAP_WORD - ALIAS_GRANULE
        alias = _Alias(self)
        # The offset is added modulo 2^44 to address bits [55:12] (alias_remap.rdl,
        # REGION_ATTRS.offset), so a lower target takes the two's complement.
        await alias.program(True, (stee0.local - page) & ALIAS_OFFSET_FIELD, page=page)
        for write in cfg.dirs():
            await self._cell(
                "stee",
                page,
                stee0.translated,
                write=write,
                prot=cfg.prot(1),
                expect_okay=True,
                graded=False,
                chk="CHK-OUT-GAP-ALIAS",
                cap_chk="CHK-OUT-GAP-ALIAS",
            )
        await alias.program(True, GAP_WORD - page, page=page)
        alias_tap = SepFabricTap("PR-ALIAS-OUT").start()
        for write in cfg.dirs():
            d = "W" if write else "R"
            prot = cfg.prot(1)
            mark = self.out.mark()
            amark = alias_tap.mark()
            seq = await self._lsu(
                page,
                write=write,
                expect_okay=False,
                prot=prot,
                user=cfg.users[0],
                wdata=cfg.wdata() if write else 0,
            )
            beats = self.out.since(mark)
            alias_out = alias_tap.since(amark, "aw" if write else "ar")
            exp = expected_unbacked(GAP_WORD, "w" if write else "r")
            words = [(seq.rdata >> (32 * i)) & 0xFFFF_FFFF for i in (0, 1)]
            data_ok = write or words == [exp.rdata, exp.rdata]
            rdata = "na" if write else ",".join(f"0x{w:08x}" for w in words)
            line = (
                f"dir={d} addr=0x{page:x} alias=0x{page:x}->0x{GAP_WORD:x} prot=0x{prot:x} "
                f"alias_out={_join_addrs(alias_out)} "
                f"resp={_rname(seq.resp_code)} expect={_rname(exp.resp)} rdata={rdata} "
                f"expect_rdata={'na' if write else f'0x{exp.rdata:08x}'} out_seen={len(beats)}"
            )
            assert (
                [b.addr for b in alias_out] == [GAP_WORD]
                and seq.resp_code == exp.resp
                and data_ok
                and not beats
            ), f"CHK-OUT-GAP-ALIAS FAIL: {line} beats=" + " ".join(b.fmt() for b in beats)
            self.logger.info("CHK-OUT-GAP-ALIAS PASS: %s", line)
        await alias_tap.stop()
        await alias.program(False)

    def _draw_region0(self) -> _Cls:
        """AP region 0 with a drawn offset: bit 55 set, bits 54:19 drawn."""
        rng = self.tcfg.rng
        identity = AP_REGION_BASE >> IDX_START
        while True:
            hi = rng.getrandbits(55 - IDX_START) | (1 << (55 - IDX_START))
            if hi == identity:
                continue
            c = _Cls("ap", AP_REGION_BASE, AP_BASE, 0, hi << IDX_START)
            if _Cfg._bad_target(c.translated):
                continue
            return c

    # ---------------------------------------------------------------- scenario

    async def run_scenario(self) -> None:
        self.tcfg = cfg = _Cfg(self.random_seed())
        self.logger.info("INFO-CFG outbound route attr: %s", cfg.summary())
        self.n_capture = 0
        self.n_expect = 0
        self.n_logged = 0
        self.n_cell = 0
        self.n_issued = 0
        self.issued: dict = {}
        self.hibit: dict[str, set] = {}
        self.src_grade = SepSrcIdGrade("OUT")
        self._stack_prot1 = {"ap": cfg.rng.getrandbits(1), "stee": cfg.rng.getrandbits(1)}

        await self._bring_up()
        self.out = SepFabricTap("PR-OUT").start()
        self.filt = SepFilterBank(self, "out")
        self.remap = remap = _Remap(self)
        self.smu_ap = _SmuAperture(self)
        await remap.program(cfg.ap, True)
        await remap.program(cfg.stee, True)

        await self._smu_leg()
        await self._resp_leg()
        await self._rdata_leg()
        alias = _Alias(self)
        await alias.program(True)
        await self._bit55_leg("ge4g", SMU_HI_LOCAL, SMU_HI_LOCAL | BIT55, PAIR_SMU_HI)
        await alias.program(True, cfg.ge4g_off)
        await self._bit55_leg("ge4g", SMU_HI_LOCAL, SMU_HI_LOCAL + cfg.ge4g_off, PAIR_GE4G_LO)
        await alias.program(False)
        await self._remap_leg(cfg.ap, PAIR_AP)
        await remap.program(cfg.ap_lo, True)
        await self._bit55_leg("ap", cfg.ap_lo.local, cfg.ap_lo.translated, PAIR_AP_LO)
        await remap.program(cfg.ap, True)
        await self._remap_leg(cfg.stee, PAIR_STEE)
        await remap.program(cfg.stee_hi, True)
        await self._bit55_leg("stee", cfg.stee_hi.local, cfg.stee_hi.translated, PAIR_STEE_HI)
        # A STEE region with its valid bit clear passes the address unchanged.
        await remap.program(cfg.stee, False)
        await self._bit55_leg("stee_inv", cfg.stee.local, cfg.stee.local, PAIR_STEE_INV)
        await remap.program(cfg.stee, True)
        await self._stack_leg(cfg.ap)
        await self._stack_leg(cfg.stee)
        await self._local_leg()
        await self._nobypass_leg()
        await self._smu_moved_leg()
        await self._smu_irregular_leg()
        await self._smu_over_ap_leg()
        await self._ap_zero_leg()
        close_graded_window(self.logger)
        await self._lowaddr_leg()
        await self._edge_leg()
        await self._smu_csr_leg()
        await self.out.stop()
        out_aw, out_ar = self.out.count(0, "aw"), self.out.count(0, "ar")
        graded_beats = out_aw + out_ar - self.n_logged
        line = (
            f"pr_out_aw={out_aw} pr_out_ar={out_ar} logged_leg_beats={self.n_logged} "
            f"graded_beats={graded_beats} admitted={self.n_expect} captures={self.n_capture}"
        )
        assert (
            self.n_expect > 0 and self.n_capture == self.n_expect and graded_beats == self.n_expect
        ), f"CHK-OUT-CAPTURE FAIL: {line}"
        self.logger.info("CHK-OUT-CAPTURE PASS: %s", line)
        why = self.src_grade.finish(min_nonzero_issued=2)
        self.logger.info("%s", self.src_grade.chk_line(min_nonzero_issued=2))
        assert why is None, f"CHK-OUT-CAPTURE FAIL: path=smu src_id {why}"
        self.logger.info("CHK-OUT-CAPTURE PASS: path=smu src_id %s", self.src_grade.summary())
        self.logger.info(
            "CTRL-OUT-ISSUED-USER OK: %d accesses carried the drawn AxADDR, AxPROT and AxUSER "
            "(WUSER 0x%x on writes) at the s_axi handshake",
            self.n_issued,
            SEP_SOURCE_ID,
        )
        self._chk_hibit()

    def _chk_hibit(self) -> None:
        """CHK-OUT-HIBIT over the captures that CHK-OUT-CAPTURE passed."""
        ok = True
        parts = []
        for cls, bits in HIBIT_CELLS:
            seen = self.hibit.get(cls, set())
            want = {(b, p1, d) for b in bits for p1 in (0, 1) for d in ("R", "W")}
            for b in bits:
                cells = ",".join(f"p{p}{d}" for bb, p, d in sorted(seen) if bb == b)
                ns = outbound_ns(PATH[cls], b << 55)
                parts.append(f"{cls}: bit55={b} ns={ns} cells={cells}")
            ok = ok and seen == want
        line = "; ".join(parts)
        assert ok, (
            f"CHK-OUT-HIBIT FAIL: {line} -- each route class needs R and W at issued AxPROT[1] "
            "0 and 1 for each bit-55 value"
        )
        self.logger.info("CHK-OUT-HIBIT PASS: %s", line)


S_AXI_ADDR_MASK = 0xFFFF_FFFF  # s_axi_awaddr / s_axi_araddr are 32 bits (tb/sep_tb_signal_list.svh)


def _pin(sig) -> int | None:
    v = sig.value
    return int(v) if v.is_resolvable else None


async def _issued_beat(write: bool) -> dict[str, int | None]:
    """AxADDR, AxPROT and AxUSER at the next ``s_axi`` AW or AR handshake, and on
    a write the WUSER at the next W handshake; an X or Z field reads None.

    Sampled in ReadOnly after each clock edge from the ``sep_uvm_top`` input
    ports, so the values are the ones the DUT takes at the handshake.
    """
    top = cocotb.top
    ch = "aw" if write else "ar"
    ax = {f: getattr(top, f"s_axi_{ch}{f}") for f in ("valid", "ready", "addr", "prot", "user")}
    got: dict[str, int | None] = {}
    while "user" not in got or (write and "wuser" not in got):
        await RisingEdge(top.clk_i)
        await ReadOnly()
        if "user" not in got and _pin(ax["valid"]) == 1 and _pin(ax["ready"]) == 1:
            got.update({f: _pin(ax[f]) for f in ("addr", "prot", "user")})
        if (
            write
            and "wuser" not in got
            and _pin(top.s_axi_wvalid) == 1
            and _pin(top.s_axi_wready) == 1
        ):
            got["wuser"] = _pin(top.s_axi_wuser)
    return got


def _join_addrs(beats: list) -> str:
    return ",".join(_hx(b.addr) for b in beats) or "none"


def _hx(v) -> str:
    return "X" if v is None else f"0x{v:x}"


def _join(rs: list[int]) -> str:
    return ",".join(_rname(r) for r in rs)
