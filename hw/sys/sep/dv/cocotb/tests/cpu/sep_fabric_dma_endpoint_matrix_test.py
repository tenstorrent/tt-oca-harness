# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The secure DMA reaches its fabric endpoints, passes the local alias remap, carries the source ID of its outbound path and reaches no not-connected target.

Firmware ``dma_endpoint_matrix_test`` programs the DMA for every leg and prints
what it read back (``R`` records); ``M G`` / ``M C`` lines announce each
graded or control leg. This test draws the stimulus from the run seed and
patches it into the firmware parameter block, follows the legs live (tap
marks, coverage window), and grades every check from the records, its own
model of the staged data and the fabric taps:

* CHK-DMA-PAIR    the random pairs SRAM<->scratch, WDT and AES words to SRAM,
                  the outbound legs (PR-OUT) and the extension-port legs (PR-EXT):
                  the port answers DECERR (PR-EXT-RSP) and the DMA ends with
                  STATUS.ERROR and ERROR_CODE.BUS_ERROR only, and the recovery
                  copy after it lands exactly (``secure_dma.adoc``, ERROR_CODE
                  BUS_ERROR: the bus transfer returned an error).
* CHK-DMA-ALIAS   alias source and destination copy as their direct twins, and
                  the raw DMA request (PR-DMA-RAW) issues the alias addresses;
                  the directed direct copy; the alias write to the extension top
                  word leaves the DMA at its alias address, reaches PR-EXT at
                  0x3FFF_FFF8, the port answers DECERR and the DMA reports a
                  bus error.
* CHK-DMA-USER    the source-ID stack over the SMU window word refuses the DMA
                  write only at a non-zero source ID with NS 1, and its
                  permission flip admits it; every DMA beat on PR-OUT carries
                  the routed address and the source ID of its path: OTHERS
                  (AxUSER 0, all 12 bits) on the AP path; on the SMU path
                  AxUSER[3:0] equal to SEP's ID, 0xF, the same on every DMA
                  beat and on the CPU store, with AxUSER[11:4] 0.
* CHK-CPU-SRC-ID  AxUSER[3:0] of those SMU-path DMA beats and of the CPU store
                  equals SEP's ID, 0xF (``doc/integrator/src/smu-composition.adoc``,
                  SEP row), and AxUSER[11:4] is 0 (reserved, driven as 0 on
                  ``smu_axi_out``, ``smu-composition.adoc:237-238``); the line
                  gives the values seen and the beat count.
* CHK-DMA-EP-REG  SCRATCH[0], SPI CSID and SEP_SW_DEBUG at a fixed address in
                  both directions; the SW_RESET_N read: the DMA copy and the
                  LSU read both equal the RDL reset value in every field, with
                  the destination staged at the inverse of that value.
* CHK-DMA-EP-FILT the DMA read of inbound entry 0 FILTER_CONFIG.
* CHK-DMA-REMAP   the DMA write and read through AP region 0 and the DMA write
                  and read through two STEE regions: each PR-OUT beat at
                  {offset[55:19], address[18:0]}, AxUSER 0 (all 12 bits) and
                  AxPROT with NS 1 (AP) or the inverse of bit 55 of the remapped
                  address (STEE) and the other AxPROT bits as the DMA drives
                  them; on a read leg each PR-OUT reply beat carries the
                  address-derived word of the bench responder and SRAM holds
                  exactly those reply lanes; each run ends DONE. The two STEE offsets differ in bit 55, so both
                  NS values leave every run.
* CHK-DMA-SMC     every DMA beat on PR-SMC has AxUSER 0 and AxLEN 0, in both
                  directions, with the CPU beat as the control.
* CHK-DMA-SMC-CPU the CPU read, store and read-back of the SMC word: every CPU
                  beat on PR-SMC carries AxUSER[3:0] equal to SEP's ID, 0xF
                  (``hw/sys/sep/doc/fabric.adoc``, Transaction Routing: on the
                  SMC path the CPU masters drive SEP's ID;
                  ``smu-composition.adoc``, SEP row), and AxPROT 0b001; the
                  store data on PR-SMC and the read-back are the stored word.
* CHK-DMA-NOTCONN the boot ROM base, a DMA CSR word and the entropy pool DATA
                  word are not reached, and each transfer ends with a DMA
                  interrupt. The DMA master tap shows the DMA request at the
                  target of each run (AR at the source, AW at the boot ROM
                  destination), so a DMA that never issues it cannot pass. The pool leg needs STATUS.fifo_level 1 or more
                  and below the pool depth before the GO (an empty pool also
                  refuses a read; at the depth a pop leaves the level
                  unchanged). Stream 2, the pool fill, selects the external
                  source, and the test sends a drawn number of word pairs,
                  fewer than the depth, on it before the GO (precondition
                  CTRL-DMA-POOL-PRE); so the leg shows its DMA read on the DMA
                  master tap, keeps its staged SRAM word, and the level after
                  the run equals the level before the GO. The end state
                  (STATUS and ERROR_CODE) is logged as INFO-DMA-NOTCONN-RESP;
                  the PIC base as a source is logged the same way. The boot ROM
                  legs (source and destination) show no PR-ROM handshake between
                  the GO and the DMA interrupt; the LSU read of the boot ROM
                  base in the control leg shows one (fabric.adoc: the boot ROM
                  is reached only from the CPU IFU and LSU).
* CHK-DMA-KM-SRC  the DMA copy from the Key Manager mailbox STATUS word: the DMA
                  reaches ``sep_crypto``, which holds the mailbox
                  (``hw/sys/sep/doc/assets/sep_axi_connectivity.svg:130``,
                  ``hw/sys/sep/doc/fabric.adoc:94``), so the run ends DONE with
                  no error, raises the DMA interrupt, the DMA master tap shows
                  the AR at the STATUS address, and the destination holds the
                  STATUS word the CPU read before the GO.
                  CTRL-DMA-KM-SRC-STAGED fails the leaf unless the CPU read of
                  the staged destination is the complement of that word.
* CHK-DMA-KM-MBOX a DMA write and a DMA read of the Key Manager mailbox
                  ``SEP_IRQ_ENABLE`` word answer OKAY: the ``sep_crypto`` reach
                  that CHK-DMA-KM-SRC grades for a DMA read of the mailbox
                  STATUS word (``hw/sys/sep/doc/fabric.adoc:94``, figure
                  ``sep-axi-connectivity``, ``fabric.adoc:105``). Each run
                  ends DONE with no error and raises the DMA interrupt. The write
                  leg copies a staged value into the word; the CPU read back
                  equals the written value (fields [4:0] ``sw = rw``,
                  ``hw/ip/key_manager/regs/km_mailbox_sep.rdl:279-332``), and the
                  CPU restore equals the value before the run. CTRL-DMA-KM-MBOX-WR-LIVE
                  fails the leaf unless the written value differs from the value
                  before, so a dropped write cannot pass. The read leg copies the
                  word to a destination staged at its complement, and the
                  destination equals the value the CPU read before the GO; the
                  CPU first changes the word, and CTRL-DMA-KM-MBOX-RD-LIVE fails
                  the leaf unless that value differs from the reset value 0.
                  CTRL-DMA-KM-MBOX-RD-STAGED fails the leaf unless the CPU read
                  of the staged destination is the complement of that value.
                  On each leg the DMA master tap shows the AW or AR at the
                  ``SEP_IRQ_ENABLE`` address.
* CHK-DMA-FILT-RANGE every outbound filter entry of the out_setup and stack
                  legs is programmed as [a, a + 7] with a 8-byte aligned and
                  allow_burst 0, so START and END share one 8-byte granule and
                  the rounded values that hardware writes back equal the
                  programmed ones (``hw/ip/axi_filter/regs/filter_ctrl.rdl:94-102``,
                  ``:48``): the firmware counts entries whose START or END read
                  back differs, and every count is 0.
* CHK-DMA-FILT-WR the DMA writes of an inbound filter START_ADDR: the low and the
                  high word of the unlocked entry read back as written, then,
                  with the entry locked, the write answers SLVERR, the DMA
                  reports a bus error and the word keeps its value.
* GUARD-DMA-EP-MARK (both entries) the DMA master records no AR, AW, W or B
                  handshake and the SRAM records no write in the two edges
                  after the marks of a marker line: the edge where the owner
                  window is written and the next. A beat before the marks is
                  outside this window.

Entry ``_slverr`` (``+sep_ext_port_responder``) runs only the extension-port
legs, each a 16-byte copy, and the bench responder answers every reply of the
port with SLVERR; CHK-DMA-PAIR grades both legs as above with SLVERR in place
of DECERR, and CHK-DMA-AXPROT runs. The other entry drives
``smn_outbound_rd_addr_data_i`` to 1 from the CPU release to the end of the
leaf, so the outbound responder returns ``{~a, a}`` on every R beat, ``a``
being the low 32 bits of the 8-byte-aligned beat address
(``docs/SEP_TB_ARCH.adoc``); CTRL-DMA-REPLY-DATA fails the leaf unless the
input reads 1 at the end. In both entries the firmware reads
``TOTAL_DATA_SIZE`` and ``CHUNK_DATA_SIZE`` back after the programming and
before the GO of each extension-port leg; CTRL-DMA-EXT-LEN fails the leaf
unless both equal the copy length. ``ext_port_rsp_on_o`` reads 1 in that
entry and 0 in the other (a failed precondition otherwise). The entry samples
no coverage cell. INFO-DMA-BEATS-AFTER-ERR logs, per leg, the PR-EXT requests
and W beats before and after the first error reply, the DMA master requests,
W beats and B responses of the leg, STATUS, ERROR_CODE and the destination
words of the read leg. STATUS and ERROR_CODE are graded by ``CHK-DMA-PAIR``; no
open specification question.

One line grades nothing. INFO-DMA-RESP-USER gives, per leg that the SMU port
answers (``out_ap``, ``ap_r``, ``stee_w``, ``stee_r``, ``out_smu``), the B and R
USER values the DMA master receives (secure DMA response USER tap). No contract
gives BUSER or RUSER a meaning on the SMU port (``smu-composition.adoc``, USER
signals).

Expected values come from the stimulus (the seeded words the firmware stages)
and the RDL field layout. Where the source is a live DUT register (KM mailbox,
boot ROM, DMA CSR), the check grades a relation to the CPU (LSU) read of that
word before the GO, not an absolute value. cpu run mode, ``+skip_fuse_sense``,
BH-SMC through the SMC aperture plusargs of the testlist entry. The firmware resets and brings up the entropy
stack, with the internal DRBG on streams 0 and 1 and the external source on
stream 2; the test drives the raw noise of the ring oscillators
(``start_esrc_noise_driver``), which needs ``+esrc_noise_force``, and the pool
words on the external stream 2 (``env/sep_ext_trng_stream``). The X checks on copied register words read the
SRAM write data and run on VCS. Out of reset, an X or Z on the DMA done or
error interrupt bit fails the leaf (CHK-DMA-IRQ).

FCOV (owner ``sep_fabric_dma_endpoint_matrix_test``): the window is open over
each ``M G`` leg. The sampler holds every cell of this owner (the
``dma_ep_pass`` and ``dma_smc_cpu_pass`` cells) and samples it only when the
leaf writes the label, which it does once, after every check of the run
passed. The legal DMA values of ``cp_master_ch`` are held the same way and
sample on that write, after CHK-DMA-AXPROT passed; an illegal DMA AxPROT
samples at the beat.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_bh_smc import aperture_plusargs
from env.sep_boot_scoreboard import SepBootScoreboard
from env.sep_dma_tap import FIELDS as DMA_PROBE_FIELDS
from env.sep_dma_tap import SepDmaTap
from env.sep_dtcm_param_patch import patch_param_block
from env.sep_ext_trng_stream import SepExtTrngStream
from env.sep_fabric_common import (
    RESP_DECERR,
    RESP_OKAY,
    RESP_SLVERR,
    SEP_SOURCE_ID,
    SRC_ID_MASK,
    SepSrcIdGrade,
    outbound_ns,
    outbound_user,
)
from env.sep_fabric_tap import (
    AXPROT_DMA,
    AXPROT_LSU,
    check_axprot,
    start_taps,
    stop_taps,
)
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_dma_ep_pass,
    set_dma_smc_cpu_pass,
)
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import (
    INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0,
    SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0,
    RegBlock,
    indexed_block_count,
    register_fields,
    sym,
)
from seq_lib.sep_entropy_pool_seq import POOL_POP
from seq_lib.sep_fabric_csr_bank_seq import (
    DBW_LSB,
    DBW_RO_VAL,
    F_ALLOW_NS,
    F_ENTRY_ENABLED,
    F_GROUP_ID_LSB,
    F_READ_ALLOWED,
    F_SRC_ID_LSB,
    F_WRITE_ALLOWED,
)
from seq_lib.sep_irq_aggregator_seq import PIC_DMA_DONE, PIC_DMA_ERROR, agg_from_pic
from seq_lib.sep_outbound_contention_seq import r_lane32
from seq_lib.sep_outbound_remap_seq import IDX_START, N_REGIONS

_TEST = "sep_fabric_dma_endpoint_matrix_test"
_DV_ROOT = str(Path(__file__).resolve().parents[3])
_FW_DIR = os.path.join(_DV_ROOT, "fw", "build", "tests", "dma_endpoint_matrix_test")
_ITCM_HEX = os.path.join(_FW_DIR, "dma_endpoint_matrix_test.itcm.hex")
_DTCM_HEX = os.path.join(_FW_DIR, "dma_endpoint_matrix_test.dtcm.hex")
_BANNER = "SEP DMA endpoint matrix test"
_MAX_RUN_CYCLES = 8_000_000
_NO_BOOT_CYCLES = 80_000
# Edges after the marks of an M line that GUARD-DMA-EP-MARK checks: the FCOV gate-write
# edge and the next.
_MARK_GUARD_EDGES = 2

# ---- Address map (generated register map) ----
_ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
SRAM = sym("SEP_SRAM_MEM_BASE_ADDR")
AP_REGION = sym("AP_REGION_MEM_BASE_ADDR")
SCRATCH = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_BASE_ADDR")
SECURE_DMA = RegBlock("SECURE_DMA")
SEP_CPU_CTRL = RegBlock("SEP_CPU_CTRL")
DMA_CONTROL = SECURE_DMA.addr("CONTROL")
ST_DONE = SECURE_DMA.field_mask("STATUS", "done")
ST_ERROR = SECURE_DMA.field_mask("STATUS", "error")
ST_CHUNK = SECURE_DMA.field_mask("STATUS", "chunk_done")
ST3 = ST_DONE | ST_ERROR | ST_CHUNK
EC_BUS = SECURE_DMA.field_mask("ERROR_CODE", "bus_error")
EC_DEFINED = SECURE_DMA.mask("ERROR_CODE")
LOCAL_ALIAS = SEP_CPU_CTRL.reset("SEP_LOCAL_BASE_ADDR")
EXT_WORD = sym("SEP_EXTERNAL_REG_MAP_BASE_ADDR") + 0x100
# FILTER_CONFIG field bits (low word, RW fields plus the RO data_bus_width).
CFG_FIELDS = INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.mask32("FILTER_CONFIG")
REMAP_OFFSET_FIELD = SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0.field_mask(
    "REGION_REGION_ATTRS", "offset"
)
REMAP_VALID_FIELD = SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0.field_mask(
    "REGION_REGION_ATTRS", "valid"
)
# The local alias span is 768 MiB from the SEP map base (fabric.adoc, SEP CPU
# local-alias traffic); its top word, direct and through the alias window.
LOCAL_ALIAS_SPAN = 0x3000_0000
EXT_TOP_WORD = sym("SEP_TOP_REG_MAP_BASE_ADDR") + LOCAL_ALIAS_SPAN - 8
EXT_TOP_ALIAS = SEP_CPU_CTRL.reset("SEP_LOCAL_BASE_ADDR") + LOCAL_ALIAS_SPAN - 8
# B VALID and READY bits of dma_axi_req_probe_o.
_DMA_B_VALID, _DMA_B_READY = (
    lsb for name, lsb, _w in DMA_PROBE_FIELDS if name in ("b_valid", "b_ready")
)
# The console word the bench responder decodes (tb/sep_outbound_mbx.sv, StdoutAddr).
STDOUT = SEP_CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR")
# Legs whose DMA runs the SMU port (smn_outbound_axi) answers: the AP, STEE
# and SMU-window copies. The stack leg mixes those with internal responses.
SMU_PORT_LEGS = frozenset(("out_ap", "ap_r", "stee_w", "stee_r", "out_smu"))
# Region index bits of the AP output remap (generated map, sep_outbound_remap_seq).
AP_IDX_START = IDX_START
SCRATCH_BANK = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_SIZE")
# Registers of the register-endpoint leg, in firmware id order.
REG_ADDR = (SCRATCH, RegBlock("SPI_CONTROLLER").addr("CSID"), SEP_CPU_CTRL.addr("SEP_SW_DEBUG"))
REG_NAME = ("scratch0", "spi_csid", "sep_sw_debug")
SW_RESET_N = RegBlock("SEP_RESET_CTRL").addr("SW_RESET_N")
# EXT_TRNG_SRC_SEL.sel bit 2 selects the source of stream 2, the entropy pool
# fill (integration/rdl/sep/sep_cpu_ctrl.rdl:323-325); the firmware writes it
# alone before the pool leg.
EXT_SEL_POOL = (1 << 2) & SEP_CPU_CTRL.field_mask("EXT_TRNG_SRC_SEL", "sel")
# Equal pool-level reads in a row that end the firmware settle poll (the
# firmware POOL_SETTLE_READS).
POOL_SETTLE_READS = 64
# The pool is a 32-entry FIFO of 64-bit words packed from the 32-bit stream
# words (hw/sys/sep/doc/trng.adoc:36-37).
POOL_DEPTH = 32
POOL_WORDS_PER_ENTRY = 2
# Stream 2 feeds the pool EDN adapter (trng.adoc, SEP entropy sink paths).
POOL_STREAM = 2
# Clocks the external stream may take to transfer the pool words (bounded wait).
POOL_FEED_BOUND = 4096
# SW_RESET_N reset value (RDL) and the field bits of the register.
SW_RESET_N_RESET = RegBlock("SEP_RESET_CTRL").reset("SW_RESET_N")
FILT_IN0_CFG = sym("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0__FILTER_CONFIG_REG_ADDR")
# The not-connected targets of the firmware (ROM_BASE, DMA_CSR_WORD).
NC_ROM = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")
NC_DMA_CSR = SECURE_DMA.addr("ENABLED_MEMORY_RANGE_LIMIT")
KM_MBOX_STATUS = sym("KM_MAILBOX_SEP_SEP_STATUS_REG_ADDR")
KM_MBOX_IRQ_ENABLE = sym("KM_MAILBOX_SEP_SEP_IRQ_ENABLE_REG_ADDR")
IRQ_DONE = agg_from_pic(PIC_DMA_DONE)
IRQ_ERROR = agg_from_pic(PIC_DMA_ERROR)
# STEE output remap (generated map; the region span is the one of the AP
# window, IDX_START of sep_outbound_remap_seq, checked below).
STEE_REGION = sym("STEE_REGION_MEM_BASE_ADDR")
SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP_0 = RegBlock(
    "SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP_0_"
)
STEE_OFFSET_FIELD = SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP_0.field_mask(
    "REGION_REGION_ATTRS", "offset"
)
STEE_VALID_FIELD = SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP_0.field_mask(
    "REGION_REGION_ATTRS", "valid"
)
if (
    sym("STEE_REGION_MEM_SIZE") != N_REGIONS << IDX_START
    or indexed_block_count("SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP") != N_REGIONS
):
    raise RuntimeError("the STEE window does not hold the AP region count and span")
# NS is AxPROT[1] (fabric.adoc, Transaction Routing: "its security state in
# AxPROT[1] (NS)"); no path changes the other AxPROT bits (same section).
AXPROT_NS = 1 << 1
# Address bit 55 selects the security state of a STEE-remapped access
# (fabric.adoc, Transaction Routing); the address field is the remap offset width.
ADDR_NS_BIT = 55
ADDR_BITS = STEE_OFFSET_FIELD.bit_length()
# Inbound filter entry of the START_ADDR legs: the last entry, which the leaf
# keeps disabled (the entry count from the generated map).
FILT_IDX = indexed_block_count("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL") - 1
FILT_ENTRY = RegBlock(f"INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_{FILT_IDX}_")
FILT_START = FILT_ENTRY.addr("START_ADDR")
START_MASK = FILT_ENTRY.mask("START_ADDR")
FILT_LOCKED = FILT_ENTRY.field_mask("FILTER_CONFIG", "locked")

# SRAM bands of the legs (keep in step with the firmware).
B_PAIR = (0x0000, 0x1000, 0x2000, 0x3000)
B_DIRECT_SRC, B_DIRECT_DST = 0x4000, 0x5000
B_ALIAS_SRC, B_ALIAS_DST = 0x6000, 0x7000
BAND = 0x1000

# Parameter block layout (fw/tests/dma_endpoint_matrix_test, enum P_*).
P_MAGIC_WORD = 0xDAE9D0A3
P_FIELDS = (
    "magic order form seed p0_len p0_sram p0_scr p1_len p1_scr p1_sram p2_len p2_sram "
    "p3_len p3_sram pd_len pd_src pd_dst pa_len pa_os pa_od ap_off_lo ap_off_hi ap_intra "
    "smu reg_order reg_len0 reg_len1 reg_len2 reg_last0 reg_last1 reg_last2 filt_src "
    "filt_grp smc_off smc_len smc_base irq_done irq_err pool_src stee_idx stee_intra stee_w_lo "
    "stee_w_hi stee_r_lo stee_r_hi filt_idx filt_e_lo filt_e_hi filt_v_lo filt_v_hi filt_w "
    "filt_lock smc_cpu_w legs ext_len"
).split()
# Leg selection of the firmware (LEG_EXT, LEG_REST) and the byte count of each
# extension-port copy.
LEG_EXT, LEG_REST = 1 << 0, 1 << 1
EXT_LEN, EXT_LEN_SLVERR = 4, 16
# Every R beat slot (8 beats of 2 bits) and the B code of the bench responder.
EXT_RRESP_SLOTS = 8
PAIR_NAMES = (
    ("sram", "scratch"),
    ("scratch", "sram"),
    ("wdt_regwen", "sram"),
    ("aes_ctrl_aux_regwen", "sram"),
)
# Register-source pairs: the single REGWEN field, set from reset (RDL reset).
_WDT_REGWEN = RegBlock("WDT_TIMER")
_AES_REGWEN = RegBlock("AES")
REG_SRC_BIT = {
    2: _WDT_REGWEN.reset("WDOG_REGWEN") & _WDT_REGWEN.mask("WDOG_REGWEN"),
    3: _AES_REGWEN.reset("CTRL_AUX_REGWEN") & _AES_REGWEN.mask("CTRL_AUX_REGWEN"),
}
# A scratch register is 8 bytes; its DATA field fills the low lane only.
SCRATCH_STRIDE = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_1__REG_ADDR") - sym(
    "SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_0__REG_ADDR"
)
SCRATCH_FIELD_BYTES = (
    RegBlock("SEP_SCRATCH_WRAP_SCRATCH_COLD").field_width("SCRATCH_0_", "data") // 8
)
PAIR_LEG = ("pair_sram_scratch", "pair_scratch_sram", "pair_wdt_sram", "pair_aes_sram")


# ---- Data model shared with the firmware ----
def seed_of(seed: int, tag: int) -> int:
    return (seed ^ ((tag * 0x9E3779B9) & 0xFFFF_FFFF)) & 0xFFFF_FFFF


def model_words(seed: int, tag: int, n: int) -> list[int]:
    x = seed_of(seed, tag)
    out = []
    for _ in range(n):
        x = (x * 1664525 + 1013904223) & 0xFFFF_FFFF
        out.append(x)
    return out


def scratch_field_words(off: int, n: int) -> list[int]:
    """Indexes of the n copied words at scratch offset off that land in a DATA lane."""
    return [i for i in range(n) if (SCRATCH + off + 4 * i) % SCRATCH_STRIDE < SCRATCH_FIELD_BYTES]


def fnv(words) -> int:
    h = 0x811C9DC5
    for w in words:
        h = ((h ^ w) * 0x01000193) & 0xFFFF_FFFF
    return h


@dataclass(frozen=True)
class DmaEpCfg:
    """The seeded stimulus. A pure function of the run seed."""

    p: dict

    @classmethod
    def from_seed(cls, seed: int, smc_base: int, smc_size: int, slverr: bool = False) -> "DmaEpCfg":
        """The SMC aperture comes from the testlist plusargs, not from the seed.

        ``slverr`` selects the extension-port legs only, with a 16-byte copy.
        """
        assert smc_base + smc_size <= 1 << 32, "the firmware addresses the SMC aperture in 32 bits"
        rng = SepSeededRng(seed)
        p = {"magic": P_MAGIC_WORD, "smc_base": smc_base}
        # PIC sources of the DMA done and error interrupts (interrupts.adoc).
        p["irq_done"], p["irq_err"] = PIC_DMA_DONE, PIC_DMA_ERROR
        order = [0, 1, 2, 3]
        rng.shuffle(order)
        p["order"] = sum(v << (4 * k) for k, v in enumerate(order))
        p["form"] = rng.getrandbits(4)
        p["seed"] = rng.getrandbits(32) | 1
        # Scratch pairs: length plus offset stay inside the 64-byte bank, and the
        # copy holds at least one DATA-lane word, so the pair grades data.
        for k, side in ((0, "p0_scr"), (1, "p1_scr")):
            while True:
                off = rng.randrange(0, SCRATCH_BANK, 4)
                ln = rng.randrange(4, SCRATCH_BANK - off + 1, 4)
                if scratch_field_words(off, ln // 4):
                    break
            p[f"p{k}_len"] = ln
            p[side] = off
            p[f"p{k}_sram"] = B_PAIR[k] + rng.randrange(0, BAND - ln + 1, 4)
        # Register sources at a fixed address: one chunk of 4 to 4096 bytes.
        for k in (2, 3):
            ln = rng.randrange(4, 4097, 4)
            p[f"p{k}_len"] = ln
            p[f"p{k}_sram"] = B_PAIR[k] + rng.randrange(0, BAND - ln + 1, 4)
        ln = rng.randrange(4, 257, 4)
        p["pd_len"] = ln
        p["pd_src"] = B_DIRECT_SRC + rng.randrange(0, BAND - ln + 1, 4)
        p["pd_dst"] = B_DIRECT_DST + rng.randrange(0, BAND - ln + 1, 4)
        ln = rng.randrange(4, 257, 4)
        p["pa_len"] = ln
        p["pa_os"] = B_ALIAS_SRC + rng.randrange(0, BAND - ln + 1, 4)
        p["pa_od"] = B_ALIAS_DST + rng.randrange(0, BAND - ln + 1, 4)
        # AP region 0: a non-identity offset; the word stays clear of STDOUT.
        while True:
            off = rng.getrandbits(37) << AP_IDX_START
            if off != AP_REGION and off + (1 << AP_IDX_START) < (1 << 56):
                break
        p["ap_off_lo"] = off & 0xFFFF_FFFF
        p["ap_off_hi"] = off >> 32
        p["ap_intra"] = rng.randrange(0x100, 1 << AP_IDX_START, 8)
        p["smu"] = STDOUT + rng.randrange(0x1000, 0x10_0000, 8)
        regs = [0, 1, 2]
        rng.shuffle(regs)
        p["reg_order"] = sum(v << (4 * k) for k, v in enumerate(regs))
        for k in range(3):
            p[f"reg_len{k}"] = rng.randrange(4, 65, 4)
        for k in range(3):
            p[f"reg_last{k}"] = rng.getrandbits(32)
        p["filt_src"] = rng.randrange(1, 16)
        p["filt_grp"] = rng.randrange(1, 16)
        ln = rng.randrange(16, 1025, 4)
        p["smc_len"] = ln
        p["smc_off"] = rng.randrange(0, smc_size - ln + 1, 4)
        # Draws below are appended after the ones above, so those keep their
        # values per seed.
        p["pool_src"] = POOL_POP
        # STEE: two regions; the read offset is the write offset with bit 55
        # flipped, so both NS values leave every run. Neither output word is
        # the console word, and neither offset maps a region onto itself.
        sw = rng.randrange(N_REGIONS)
        sr = (sw + 1 + rng.randrange(N_REGIONS - 1)) % N_REGIONS
        p["stee_idx"] = sw | (sr << 4)
        p["stee_intra"] = rng.randrange(0x100, 1 << IDX_START, 8)
        while True:
            off = rng.getrandbits(ADDR_BITS - IDX_START) << IDX_START
            outs = (off, off ^ (1 << ADDR_NS_BIT))
            if all(
                o >> IDX_START != (STEE_REGION >> IDX_START) + r
                and (o | p["stee_intra"]) >> 3 != STDOUT >> 3
                for o, r in zip(outs, (sw, sr))
            ):
                break
        for side, o in (("w", outs[0]), ("r", outs[1])):
            attrs = (o & STEE_OFFSET_FIELD) | STEE_VALID_FIELD
            p[f"stee_{side}_lo"] = attrs & 0xFFFF_FFFF
            p[f"stee_{side}_hi"] = attrs >> 32
        # Inbound filter entry: END_ADDR above START_ADDR in its high word at
        # every step (another granule, so no write-back; START below END).
        p["filt_idx"] = FILT_IDX
        hi_bits = (START_MASK >> 32).bit_length()
        e_hi = rng.randrange(2, 1 << hi_bits)
        p["filt_e_lo"] = rng.getrandbits(32)
        p["filt_e_hi"] = e_hi
        p["filt_v_lo"] = rng.getrandbits(32)
        p["filt_v_hi"] = rng.randrange(1, e_hi)
        w = rng.getrandbits(32)
        p["filt_w"] = w if w != p["filt_v_lo"] else w ^ 1
        p["filt_lock"] = FILT_LOCKED >> 32
        # CPU store to the SMC word: not the word the DMA left there.
        w = rng.getrandbits(32)
        first = model_words(p["seed"], 0x70, 1)[0]
        p["smc_cpu_w"] = w if w != first else w ^ 1
        # Word pairs the test sends on the external stream 2 in the pool leg:
        # 1 to POOL_DEPTH - 1, so the pool holds entropy below its depth.
        p["pool_pairs"] = rng.randrange(1, POOL_DEPTH)
        p["legs"] = LEG_EXT if slverr else LEG_EXT | LEG_REST
        p["ext_len"] = EXT_LEN_SLVERR if slverr else EXT_LEN
        return cls(p)

    def words(self) -> list[int]:
        return [self.p[k] & 0xFFFF_FFFF for k in P_FIELDS]

    def pool_words(self) -> list[int]:
        """The 32-bit words of the pool leg (two per pool entry)."""
        return model_words(self.p["seed"], 0x82, POOL_WORDS_PER_ENTRY * self.p["pool_pairs"])

    @property
    def ap_offset(self) -> int:
        return (self.p["ap_off_hi"] << 32) | self.p["ap_off_lo"]

    @property
    def ap_out(self) -> int:
        """{offset[55:19], issued[18:0]} (hw/ip/output_remap/regs/output_remap.rdl, offset)."""
        mask = (1 << AP_IDX_START) - 1
        return (self.ap_offset & ~mask & ((1 << 56) - 1)) | (self.p["ap_intra"] & mask)

    def stee_offset(self, side: str) -> int:
        """The STEE region offset of the write ("w") or read ("r") leg."""
        attrs = (self.p[f"stee_{side}_hi"] << 32) | self.p[f"stee_{side}_lo"]
        return attrs & STEE_OFFSET_FIELD

    def stee_out(self, side: str) -> int:
        """{offset[55:19], issued[18:0]} of the STEE word (fabric.adoc, Address Remapping)."""
        mask = (1 << IDX_START) - 1
        return (self.stee_offset(side) & ~mask) | (self.p["stee_intra"] & mask)

    def stee_attrs(self, side: str) -> int:
        """REGION_ATTRS of a STEE region as the leaf programs it: offset and valid."""
        return self.stee_offset(side) | STEE_VALID_FIELD


@dataclass
class Leg:
    kind: str
    name: str
    t_ps: int
    marks: dict = field(default_factory=dict)
    sram_mark: int = 0
    irq_mark: int = 0
    dma_mark: object = None
    resp_mark: int = 0


def _user_set(beats, ch: str) -> str:
    """The distinct USER values of the ``ch`` beats, X for an unknown one."""
    vals = sorted({u for c, u, _ in beats if c == ch}, key=lambda u: (u is None, u or 0))
    return "[" + ",".join("X" if u is None else f"0x{u:03x}" for u in vals) + "]"


def _kv(line: str) -> dict:
    out = {}
    for tok in line.split()[2:]:
        if "=" not in tok:
            continue
        k, v = tok.split("=", 1)
        out[k] = int(v, 16) if v.startswith("0x") else v
    return out


@pyuvm.test()
class sep_fabric_dma_endpoint_matrix_test(sep_base_test):
    """DMA endpoint reach, alias forms, DMA AxUSER, SMC beats and not-connected targets meet their fabric contracts."""

    build_env = False
    required_evidence = (
        "CHK-DMA-PAIR",
        "CHK-DMA-ALIAS",
        "CHK-DMA-USER",
        "CHK-DMA-EP-REG",
        "CHK-DMA-EP-FILT",
        "CHK-DMA-SMC",
        "CHK-DMA-NOTCONN",
        "CHK-DMA-AXPROT",
        "CHK-DMA-REMAP",
        "CHK-DMA-SMC-CPU",
        "CHK-CPU-SRC-ID",
        "CHK-DMA-FILT-WR",
        "CHK-DMA-FILT-RANGE",
        "CHK-DMA-KM-SRC",
        "CHK-DMA-KM-MBOX",
    )

    def build_phase(self) -> None:
        super().build_phase()
        self.sb = SepBootScoreboard("sb", self)
        self.slverr = "sep_ext_port_responder" in cocotb.plusargs
        if self.slverr:
            self.required_evidence = ("CHK-DMA-PAIR", "CHK-DMA-AXPROT")

    # ---- live monitors ----
    async def _console(self) -> None:
        """Follow the M and R lines; mark the taps and drive the window.

        The tap marks are taken in the read-only phase of the edge that ends an
        M line. The gate write waits for the next edge, where writes are legal;
        the firmware spins after every M line. GUARD-DMA-EP-MARK fails the leaf
        when a DMA handshake or an SRAM write falls in the gate-write edge or the
        next. The guard compares the counters at the rising edge after the window,
        so the read-only samples of both window edges are in them.
        """
        dut = cocotb.top
        line = []
        gate = None
        feed = False
        guards = []
        while True:
            await RisingEdge(dut.clk_i)
            pending = []
            for g_leg, g_dma, g_sram, left in guards:
                if left:
                    pending.append((g_leg, g_dma, g_sram, left - 1))
                    continue
                dma = [a - b for a, b in zip(self.dma_tap.mark().n[:4], g_dma)]
                self.mark_guard.append((g_leg.name, dma, len(self.sram_wr) - g_sram))
            guards = pending
            if gate is not None:
                if gate:
                    open_graded_window(_TEST, self.logger)
                else:
                    close_graded_window(self.logger)
                gate = None
            if feed:
                self.pool_task = cocotb.start_soon(self._pool_feed())
                feed = False
            await ReadOnly()
            v = dut.fw_char_valid_o.value
            if not (v.is_resolvable and int(v)):
                continue
            ch = chr(int(dut.fw_char_o.value) & 0xFF)
            if ch != "\n":
                line.append(ch)
                continue
            text = "".join(line)
            line = []
            if text.startswith("M "):
                parts = text.split()
                leg = Leg(parts[1], parts[2], get_sim_time("ps"))
                leg.marks = {n: t.mark() for n, t in self.taps.items()}
                leg.dma_mark = self.dma_tap.mark()
                leg.sram_mark = len(self.sram_wr)
                leg.irq_mark = len(self.irq_edges)
                leg.resp_mark = len(self.dma_resp)
                self.legs.append(leg)
                gate = leg.kind == "G"
                guards.append((leg, leg.dma_mark.n[:4], leg.sram_mark, _MARK_GUARD_EDGES))
                feed = text == "M C pool_pre" and self.pool_task is None
            elif text.startswith("R "):
                self.recs.append((len(self.legs) - 1, text))

    async def _pool_feed(self) -> None:
        """Send the pool words on the external stream 2 once, after ``M C pool_pre``.

        Records the transferred beat count and the time the last one was
        transferred; a drive or timeout error is recorded and fails the pool
        precondition (CTRL-DMA-POOL-PRE).
        """
        words = self.ep.pool_words()
        ext = SepExtTrngStream(logger=self.logger).start(streams=(POOL_STREAM,))
        self.pool_ext = ext
        try:
            m = ext.mark()
            ext.send(POOL_STREAM, words)
            await ext.wait_sent(POOL_STREAM, bound=POOL_FEED_BOUND)
            await RisingEdge(cocotb.top.clk_i)
            self.pool_fed = len(ext.beats_since(m, POOL_STREAM))
            self.pool_feed_ps = get_sim_time("ps")
        except AssertionError as exc:
            self.pool_feed_err = str(exc)
        try:
            await ext.stop()
        except AssertionError as exc:
            self.pool_feed_err = self.pool_feed_err or str(exc)
        self.pool_ext = None
        self.logger.info(
            "INFO-POOL-FEED stream=%d words=%d pairs=%d transferred=%d done_ps=%s",
            POOL_STREAM,
            len(words),
            self.ep.p["pool_pairs"],
            self.pool_fed,
            self.pool_feed_ps,
        )

    async def _sram_writes(self) -> None:
        """Every SRAM write beat with its strobed bytes, X and Z kept."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            req, we = dut.pr_sram_req_o.value, dut.pr_sram_we_o.value
            # An X or Z on the request, or on WE or ADDR of a request, hides
            # an SRAM write, so it fails the leaf.
            if not req.is_resolvable:
                msg = f"PR-SRAM X/Z FAIL: req={req} t={get_sim_time('ps')}ps"
                self.logger.error(msg)
                raise AssertionError(msg)
            if not int(req):
                continue
            addr = dut.pr_sram_addr_o.value
            if not (we.is_resolvable and addr.is_resolvable):
                msg = f"PR-SRAM X/Z FAIL: request we={we} addr={addr} t={get_sim_time('ps')}ps"
                self.logger.error(msg)
                raise AssertionError(msg)
            if not int(we):
                continue
            strb = dut.pr_sram_strb_o.value
            bits = str(dut.pr_sram_wdata_o.value)
            self.sram_wr.append(
                (
                    int(addr),
                    int(strb) if strb.is_resolvable else None,
                    bits,
                )
            )

    async def _irq_edges(self) -> None:
        """Rising edges of the DMA done and error interrupts.

        Out of reset, an X or Z on either interrupt bit is recorded in
        ``irq_xz``, and the leaf fails on it."""
        dut = cocotb.top
        prev = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            v = dut.sep_internal_interrupts_probe_o.value
            bits = v.binstr
            done_b, err_b = bits[-1 - IRQ_DONE], bits[-1 - IRQ_ERROR]
            if done_b not in "01" or err_b not in "01":
                rst = dut.rst_ni.value
                if rst.is_resolvable and int(rst) == 1:
                    self.irq_xz.append((get_sim_time("ps"), done_b, err_b))
                continue
            now = int(done_b) | (int(err_b) << 1)
            rise = now & ~prev
            if rise:
                self.irq_edges.append((get_sim_time("ps"), rise))
            prev = now

    async def _dma_resp_user(self) -> None:
        """USER of every B and R handshake of the DMA master response.

        ``dma_resp_buser_o`` on a B handshake of ``dma_axi_req_probe_o``,
        ``dma_resp_ruser_o`` with RLAST on an R handshake of
        ``dma_resp_r_hs_o``. A USER that holds X or Z is kept as None.
        """
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            req = dut.dma_axi_req_probe_o.value.binstr
            r_hs = dut.dma_resp_r_hs_o.value.binstr
            if req[-1 - _DMA_B_VALID] + req[-1 - _DMA_B_READY] == "11":
                v = dut.dma_resp_buser_o.value
                self.dma_resp.append(("b", int(v) if v.is_resolvable else None, None))
            if r_hs[-2:] == "11":
                v = dut.dma_resp_ruser_o.value
                self.dma_resp.append(("r", int(v) if v.is_resolvable else None, r_hs[0]))

    # ---- record and window helpers ----
    def _leg_index(self, name: str, nth: int = 0) -> int:
        hits = [i for i, leg in enumerate(self.legs) if leg.name == name]
        if len(hits) <= nth:
            raise AssertionError(
                f"leg {name} (#{nth}) never started; legs seen: {[x.name for x in self.legs]}"
            )
        return hits[nth]

    def _beats(self, tap: str, leg_i: int, ch: str):
        start = self.legs[leg_i].marks[tap]
        stop = self.legs[leg_i + 1].marks[tap] if leg_i + 1 < len(self.legs) else None
        # since() fails when the tap took no sample after the leg's mark.
        beats = self.taps[tap].since(start)[: None if stop is None else stop - start]
        return [b for b in beats if b.ch == ch]

    def _dma_ev(self, leg_i: int):
        """The DMA master tap records of one leg (up to the next M line)."""
        start = self.legs[leg_i].dma_mark
        if leg_i + 1 < len(self.legs):
            return self.dma_tap.between(start, self.legs[leg_i + 1].dma_mark)
        return self.dma_tap.since(start)

    def _sram_in(self, leg_i: int):
        start = self.legs[leg_i].sram_mark
        stop = self.legs[leg_i + 1].sram_mark if leg_i + 1 < len(self.legs) else None
        return self.sram_wr[start:stop]

    def _recs(self, kind: str) -> list[tuple[int, dict, str]]:
        out = []
        for leg_i, text in self.recs:
            if text.split()[1] == kind:
                out.append((leg_i, _kv(text), text))
        return out

    def _one(self, kind: str, **match) -> tuple[int, dict, str]:
        hits = [
            r
            for r in self._recs(kind)
            if all(r[2].find(f" {k}={v}") >= 0 for k, v in match.items())
        ]
        if len(hits) != 1:
            raise AssertionError(f"expected one R {kind} {match}, got {len(hits)}")
        return hits[0]

    def _xz_free(self, writes) -> tuple[int, int]:
        """(writes, writes with an X or Z in a strobed byte)."""
        bad = 0
        for _addr, strb, bits in writes:
            if strb is None:
                bad += 1
                continue
            width = len(bits)
            for b in range(width // 8):
                if (strb >> b) & 1:
                    byte = bits[width - 8 * (b + 1) : width - 8 * b]
                    if re.search(r"[xXzZuUwW-]", byte):
                        bad += 1
                        break
        return len(writes), bad

    def _recovery_after(self, after: str) -> dict:
        hits = [r for r in self._recs("RECOV") if f" after={after} " in r[2] + " "]
        assert len(hits) == 1, f"recovery copy after {after}: {len(hits)} records"
        _, r, text = hits[0]
        n = 32 // 4
        exp = fnv(model_words(self.ep.p["seed"], r["tag"], n))
        ok = (
            (r["pre"] & ST3) == 0
            and (r["st"] & ST_DONE)
            and not (r["st"] & ST_ERROR)
            and (r["ec_clr"] & EC_DEFINED) == 0
            and r["nbad"] == 0
            and r["dsum"] == exp
        )
        assert ok, f"recovery copy after {after} failed: {text} (dsum expected 0x{exp:08x})"
        return r

    @staticmethod
    def _bus_error(r: dict) -> bool:
        """STATUS.ERROR set and ERROR_CODE holds BUS_ERROR and no other defined bit."""
        return bool(r["st"] & ST_ERROR) and (r["ec"] & EC_DEFINED) == EC_BUS

    def _port_reply(self, leg_i: int, ch: str, code: int = RESP_DECERR) -> list:
        """The PR-EXT replies of a leg; every one must be ``code`` and there must be one."""
        rep = self._beats("PR-EXT-RSP", leg_i, ch)
        return rep if rep and all(b.resp == code for b in rep) else []

    @staticmethod
    def _done_ok(r: dict, pre: str = "pre", st: str = "st", ec: str = "ec") -> bool:
        return (
            (r[pre] & ST3) == 0 and bool(r[st] & ST_DONE) and not (r[st] & ST_ERROR) and r[ec] == 0
        )

    # ---- checks ----
    def _guard_marks(self) -> None:
        """GUARD-DMA-EP-MARK: no DMA beat or SRAM write in the gate-write edge or the next."""
        bad = [g for g in self.mark_guard if any(g[1]) or g[2]]
        if bad or len(self.mark_guard) != len(self.legs):
            msg = (
                f"GUARD-DMA-EP-MARK FAIL: legs={len(self.legs)} checked={len(self.mark_guard)} "
                f"edges={_MARK_GUARD_EDGES} moved(leg,[ar,aw,w,b],sram)={bad[:4]}"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "GUARD-DMA-EP-MARK PASS: legs=%d edges=%d dma_beats=0 sram_writes=0",
            len(self.legs),
            _MARK_GUARD_EDGES,
        )

    def _chk_pairs(self) -> None:
        p, seed = self.ep.p, self.ep.p["seed"]
        for pid in range(4):
            leg_i, r, text = self._one("PAIR", id=f"0x{pid:08x}")
            assert self._leg_index(PAIR_LEG[pid]) == leg_i, f"pair {pid} record outside its leg"
            ln = p[f"p{pid}_len"]
            n = ln // 4
            assert r["len"] == ln, f"pair {pid}: firmware ran len 0x{r['len']:x}, patched 0x{ln:x}"
            assert self._done_ok(r), (
                f"CHK-DMA-PAIR FAIL: pair {pid} did not complete cleanly: {text}"
            )
            if pid in (0, 1):
                m = model_words(seed, 0x10 + pid, n)
                off = p["p0_scr"] if pid == 0 else p["p1_scr"]
                graded = [m[i] for i in scratch_field_words(off, n)]
                assert graded, (
                    f"CHK-DMA-PAIR FAIL: pair {pid} copies no scratch DATA-lane word "
                    f"(off=0x{off:x} len={ln}), so no data is graded"
                )
                exp = fnv(graded)
                ok = r["ng"] == len(graded) and r["nbad"] == 0 and r["dsum"] == exp
                assert ok, (
                    f"CHK-DMA-PAIR FAIL: src={PAIR_NAMES[pid][0]} dst={PAIR_NAMES[pid][1]} len={ln} "
                    f"graded={len(graded)} ng={r['ng']} nbad={r['nbad']} dsum=0x{r['dsum']:08x} "
                    f"expect=0x{exp:08x}"
                )
                self.logger.info(
                    "CHK-DMA-PAIR PASS: src=%s dst=%s len=%d data_ok=1 done=1 form=%s graded_words=%d "
                    "dsum=0x%08x expect=0x%08x rsvd_half_sum=0x%08x(logged)",
                    *PAIR_NAMES[pid],
                    ln,
                    "alias" if (p["form"] >> pid) & 1 else "direct",
                    len(graded),
                    r["dsum"],
                    exp,
                    r["rsum"],
                )
            else:
                nw, xz = self._xz_free(self._sram_in(leg_i))
                xz_graded = "vcs" in str(getattr(cocotb, "SIM_NAME", "") or "").lower()
                bit = REG_SRC_BIT[pid]
                ok = (
                    (r["regpre"] & bit) == bit
                    and (r["regpost"] & bit) == bit
                    and r["nbit0bad"] == 0
                    and (r["dand"] & bit) == bit
                    and xz == 0
                    and nw >= n
                )
                assert ok, (
                    f"CHK-DMA-PAIR FAIL: src={PAIR_NAMES[pid][0]} dst=sram len={ln} regpre=0x{r['regpre']:x} "
                    f"regpost=0x{r['regpost']:x} nbit0bad={r['nbit0bad']} dand=0x{r['dand']:x} "
                    f"sram_writes={nw} xz={xz}"
                )
                self.logger.info(
                    "CHK-DMA-PAIR PASS: src=%s dst=sram len=%d data_ok=1 done=1 bit0_pre=1 bit0_post=1 "
                    "dst_bit0_all=1 sram_writes=%d xz=0 xz_graded=%d rsvd_or=0x%08x rsvd_and=0x%08x(logged)",
                    PAIR_NAMES[pid][0],
                    ln,
                    nw,
                    int(bool(xz_graded)),
                    r["dor"] & ~bit,
                    r["dand"] & ~bit,
                )

        # Outbound legs: completion and the PR-OUT beats of each leg.
        for tgt, leg, exp0 in (("ap", "out_ap", self.ep.ap_out), ("smu", "out_smu", p["smu"])):
            leg_i = self._leg_index(leg)
            _, r, text = self._one("OUT", tgt=tgt)
            assert self._done_ok(r), (
                f"CHK-DMA-PAIR FAIL: outbound {tgt} leg did not complete: {text}"
            )
            aws = [b for b in self._beats("PR-OUT", leg_i, "aw") if b.addr != STDOUT]
            addrs = [b.addr for b in aws]
            assert addrs == [exp0, exp0 + 4], (
                f"CHK-DMA-PAIR FAIL: PR-OUT {tgt} leg beats {[hex(a) if a is not None else 'X' for a in addrs]}, "
                f"expected 0x{exp0:x}, 0x{exp0 + 4:x}"
            )
            self.logger.info(
                "CHK-DMA-PAIR PASS: src=sram dst=%s len=8 data_ok=na done=1 seen=PR-OUT beats=%d first=0x%x",
                tgt,
                len(aws),
                exp0,
            )

        self._chk_ext(RESP_DECERR, "DECERR")

    def _chk_ext(self, code: int, name: str) -> None:
        """CHK-DMA-PAIR of the extension-port legs: the port reply and the DMA bus error."""
        ln = self.ep.p["ext_len"]
        for d, leg, ch in (("R", "ext_r", "ar"), ("W", "ext_w", "aw")):
            leg_i = self._leg_index(leg)
            _, r, text = self._one("EXT", dir=d)
            # TOTAL_DATA_SIZE and CHUNK_DATA_SIZE as the LSU read them back
            # between the programming and the GO.
            if r["tot"] != ln or r["chunk"] != ln:
                raise AssertionError(
                    f"CTRL-DMA-EXT-LEN FAIL: leg={leg} total=0x{r['tot']:x} chunk=0x{r['chunk']:x} "
                    f"expect=0x{ln:x}"
                )
            self.logger.info(
                "CTRL-DMA-EXT-LEN PASS: leg=%s total=%d chunk=%d expect=%d",
                leg,
                r["tot"],
                r["chunk"],
                ln,
            )
            beats = self._beats("PR-EXT", leg_i, ch)
            assert beats and beats[0].addr == EXT_WORD, (
                f"CHK-DMA-PAIR FAIL: PR-EXT {ch} of the {leg} leg: {[b.fmt() for b in beats]}, "
                f"expected first at 0x{EXT_WORD:x}"
            )
            # The port answers DECERR (port table: tie to DECERR if unused) or
            # the SLVERR the bench responder drives, and the DMA reports it as a
            # bus error.
            rep = self._port_reply(leg_i, "r" if d == "R" else "b", code)
            assert rep and (r["pre"] & ST3) == 0 and self._bus_error(r), (
                f"CHK-DMA-PAIR FAIL: ext_{d.lower()} total={r['tot']} pre_status=0x{r['pre']:x} "
                f"port_resp={[b.resp for b in self._beats('PR-EXT-RSP', leg_i, 'r' if d == 'R' else 'b')]} "
                f"dma_status=0x{r['st']:08x} error_code=0x{r['ec']:08x}; expected port {name}, "
                "STATUS DONE, ERROR and CHUNK_DONE clear before the GO, STATUS.ERROR and ERROR_CODE.BUS_ERROR only"
            )
            self._recovery_after(leg)
            self.logger.info(
                "CHK-DMA-PAIR PASS: src=%s dst=%s len=%d data_ok=na done=na seen=PR-EXT %s=0x%x beats=%d "
                "port_resp=%s replies=%d pre_status=0x%x dma_status=0x%08x error_code=0x%08x recovery_ok=1",
                "ext" if d == "R" else "sram",
                "sram" if d == "R" else "ext",
                r["tot"],
                ch,
                EXT_WORD,
                len(beats),
                name,
                len(rep),
                r["pre"],
                r["st"],
                r["ec"],
            )

    def _info_beats_after_err(self) -> None:
        """INFO-DMA-BEATS-AFTER-ERR: the beats of each extension-port leg after the first error reply."""
        for d, leg, ch, rch in (("R", "ext_r", "ar", "r"), ("W", "ext_w", "aw", "b")):
            leg_i = self._leg_index(leg)
            _, r, _ = self._one("EXT", dir=d)
            errs = [b for b in self._beats("PR-EXT-RSP", leg_i, rch) if b.resp != RESP_OKAY]
            t_err = errs[0].t_ps if errs else None
            reqs = self._beats("PR-EXT", leg_i, ch)
            ws = self._beats("PR-EXT", leg_i, "w")
            after = [b for b in reqs if t_err is not None and b.t_ps > t_err]
            w_after = [b for b in ws if t_err is not None and b.t_ps > t_err]
            ev = self._dma_ev(leg_i)
            words = " ".join(f"{k}=0x{r[k]:08x}" for k in ("d0", "d1", "d2", "d3") if k in r)
            self.logger.info(
                "INFO-DMA-BEATS-AFTER-ERR leg=%s len=%d ext_%s=%d ext_axlen=%s ext_w=%d "
                "first_err_ps=%s ext_%s_after_err=%d ext_w_after_err=%d dma_ar=%d dma_aw=%d "
                "dma_w=%d dma_b=%d dma_status=0x%08x error_code=0x%08x %s chk=CHK-DMA-PAIR",
                leg,
                r["len"],
                ch,
                len(reqs),
                [b.len for b in reqs],
                len(ws),
                t_err,
                ch,
                len(after),
                len(w_after),
                len(ev.ar),
                len(ev.aw),
                len(ev.w),
                len(ev.b),
                r["st"],
                r["ec"],
                words or "dst=na",
            )

    def _chk_alias(self) -> None:
        p, seed = self.ep.p, self.ep.p["seed"]
        _, r, text = self._one("ALIAS", form="direct")
        n = p["pd_len"] // 4
        exp = fnv(model_words(seed, 0x20, n))
        ok = self._done_ok(r) and r["nbad"] == 0 and r["dsum"] == exp
        assert ok, f"CHK-DMA-ALIAS FAIL: direct copy {text} expect dsum=0x{exp:08x}"
        self.logger.info(
            "CHK-DMA-ALIAS PASS: form=direct alias=na direct=0x%08x data_ok=1 len=%d dsum=0x%08x expect=0x%08x",
            SRAM + p["pd_dst"],
            p["pd_len"],
            r["dsum"],
            exp,
        )

        _, r, text = self._one("ALIAS", form="alias")
        n = p["pa_len"] // 4
        exp = fnv(model_words(seed, 0x40, n))
        ok = (
            self._done_ok(r)
            and r["ctl_nbad"] == 0
            and r["ctl_sum"] == exp
            and r["nbad"] == 0
            and r["dsum"] == exp
            and r["src"] == LOCAL_ALIAS + p["pa_os"]
            and r["dst"] == LOCAL_ALIAS + p["pa_od"]
        )
        assert ok, f"CHK-DMA-ALIAS FAIL: alias copy {text} expect sum=0x{exp:08x}"
        raw_ar, raw_aw = self._raw_first(
            "alias_copy", LOCAL_ALIAS + p["pa_os"], LOCAL_ALIAS + p["pa_od"]
        )
        self.logger.info(
            "CTRL-DMA-ALIAS LOG: direct source 0x%08x read by the LSU sum=0x%08x expect=0x%08x",
            SRAM + p["pa_os"],
            r["ctl_sum"],
            exp,
        )
        self.logger.info(
            "CHK-DMA-ALIAS PASS: form=alias alias=0x%08x direct=0x%08x data_ok=1 side=src,dst len=%d "
            "raw_ar=0x%08x raw_aw=0x%08x",
            LOCAL_ALIAS + p["pa_os"],
            SRAM + p["pa_os"],
            p["pa_len"],
            raw_ar,
            raw_aw,
        )

        leg_i = self._leg_index("alias_ext_top")
        _, r, _text = self._one("ALIASEXT")
        aws = self._beats("PR-EXT", leg_i, "aw")
        assert aws and aws[0].addr == EXT_TOP_WORD, (
            f"CHK-DMA-ALIAS FAIL: alias write to 0x{EXT_TOP_ALIAS:x}: PR-EXT aw {[b.fmt() for b in aws]}, "
            f"expected first at 0x{EXT_TOP_WORD:x}"
        )
        _, raw_aw = self._raw_first("alias_ext_top", None, EXT_TOP_ALIAS)
        rep = self._port_reply(leg_i, "b")
        assert rep and self._bus_error(r), (
            f"CHK-DMA-ALIAS FAIL: alias_ext_top port_resp={[b.resp for b in self._beats('PR-EXT-RSP', leg_i, 'b')]} "
            f"dma_status=0x{r['st']:08x} error_code=0x{r['ec']:08x}; expected port DECERR, "
            "STATUS.ERROR and ERROR_CODE.BUS_ERROR only"
        )
        self._recovery_after("alias_ext_top")
        self.logger.info(
            "INFO-DMA-ALIAS-LATER: alias_ext_top later_beats=%s port_resp=DECERR replies=%d "
            "dma_status=0x%08x error_code=0x%08x chk=CHK-DMA-ALIAS",
            [hex(b.addr) if b.addr is not None else "X" for b in aws[1:]],
            len(rep),
            r["st"],
            r["ec"],
        )
        self.logger.info(
            "CHK-DMA-ALIAS PASS: form=alias alias=0x%08x direct=0x%08x data_ok=na seen=PR-EXT recovery_ok=1 "
            "raw_aw=0x%08x",
            EXT_TOP_ALIAS,
            EXT_TOP_WORD,
            raw_aw,
        )

    def _raw_first(self, leg: str, ar_addr: int | None, aw_addr: int) -> tuple[int | None, int]:
        """The first raw DMA AR and AW address of a leg, before the local alias remap.

        Each graded channel needs at least one handshake in the leg, and its
        first address lies in the 8-byte bus word of the alias address the
        firmware programmed: the first beat of a burst carries the byte at the
        start address (AMBA AXI, IHI 0022, burst addressing). A DMA that
        issues the direct twin address in place of the alias address shows
        the direct twin on every tap; only PR-DMA-RAW tells it apart, because
        after the remap both give the same bus.
        """
        leg_i = self._leg_index(leg)
        got = {}
        for ch, want in (("ar", ar_addr), ("aw", aw_addr)):
            if want is None:
                got[ch] = None
                continue
            beats = self._beats("PR-DMA-RAW", leg_i, ch)
            first = beats[0].addr if beats else None
            ok = first is not None and (first & ~7) == (want & ~7)
            assert ok, (
                f"CHK-DMA-ALIAS FAIL: {leg} raw DMA {ch} count={len(beats)} "
                f"first={'none' if not beats else ('X' if first is None else hex(first))} "
                f"expect=0x{want:08x} (bus word 0x{want & ~7:08x}) on PR-DMA-RAW"
            )
            got[ch] = first
        return got["ar"], got["aw"]

    def _filter_sum(self, entries) -> int:
        """FNV over the FILTER_CONFIG field bits as written (data_bus_width reads 3).

        START and END are not in the sum; CHK-DMA-FILT-RANGE grades their
        read-back from the firmware's difference counts.
        """
        dbw = DBW_RO_VAL << DBW_LSB
        return fnv([(cfg | dbw) & CFG_FIELDS for cfg, _start, _end in entries])

    def _chk_user(self) -> None:
        p = self.ep.p
        rw_en = F_READ_ALLOWED | F_WRITE_ALLOWED | F_ENTRY_ENABLED
        ns = F_ALLOW_NS
        _, r, text = self._one("OUTSET")
        ap, smu = self.ep.ap_out, p["smu"]
        sw, sr = self.ep.stee_out("w"), self.ep.stee_out("r")
        exp_set = self._filter_sum(
            [
                (rw_en, ap, ap + 7),
                (rw_en | ns, ap, ap + 7),
                (rw_en, smu, smu + 7),
                (rw_en | ns, smu, smu + 7),
                (rw_en, sw, sw + 7),
                (rw_en | ns, sw, sw + 7),
                (rw_en, sr, sr + 7),
                (rw_en | ns, sr, sr + 7),
            ]
        )
        attrs = (r["attrs_hi"] << 32) | r["attrs_lo"]
        want_attrs = (self.ep.ap_offset & REMAP_OFFSET_FIELD) | REMAP_VALID_FIELD
        stee_fields = STEE_OFFSET_FIELD | STEE_VALID_FIELD
        stee_word = [(r[f"stee_{x}_hi"] << 32) | r[f"stee_{x}_lo"] for x in ("w", "r")]
        stee = [w & stee_fields for w in stee_word]
        want_stee = [self.ep.stee_attrs(x) for x in ("w", "r")]
        assert r["rng_diff"] == 0, (
            f"CHK-DMA-FILT-RANGE FAIL: out_setup START/END read-back differences="
            f"{r['rng_diff']}; expected 0"
        )
        self.logger.info(
            "CHK-DMA-FILT-RANGE PASS: leg=out_setup entries=8 differences=%d expect=0",
            r["rng_diff"],
        )
        assert (
            r["rb_bad"] == 0
            and r["rb_sum"] == exp_set
            and attrs == want_attrs
            and stee == want_stee
        ), (
            f"CHK-DMA-USER FAIL: outbound set-up read-back {text}; expected rb_sum=0x{exp_set:08x} "
            f"attrs=0x{want_attrs:016x} stee_attrs={[hex(a) for a in want_stee]}"
        )

        _, r, text = self._one("STACK")
        # Refused only at a non-zero source ID with NS 1, the attributes the
        # SMU path sets (SEP's ID, 0xF); the stack covers every non-zero ID.
        # OTHERS (0) or NS 0 reaches an admitting entry.
        ro_en = F_READ_ALLOWED | F_ENTRY_ENABLED
        stack = [(rw_en | (i + 1) << F_SRC_ID_LSB, smu, smu + 7) for i in range(15)]
        stack += [(ro_en | ns | (i + 1) << F_SRC_ID_LSB, smu, smu + 7) for i in range(15)]
        stack += [(rw_en, smu, smu + 7), (rw_en | ns, smu, smu + 7)]
        exp1 = self._filter_sum(stack)
        exp2 = self._filter_sum(
            [(rw_en | ns | (i + 1) << F_SRC_ID_LSB, smu, smu + 7) for i in range(15)]
        )
        assert r["rng1_diff"] == 0 and r["rng2_diff"] == 0, (
            f"CHK-DMA-FILT-RANGE FAIL: stack START/END read-back differences="
            f"{r['rng1_diff']}, after the flip={r['rng2_diff']}; expected 0 and 0"
        )
        self.logger.info(
            "CHK-DMA-FILT-RANGE PASS: leg=stack entries=32 differences=%d flip_entries=15 "
            "flip_differences=%d expect=0",
            r["rng1_diff"],
            r["rng2_diff"],
        )
        refused = (r["pre"] & ST3) == 0 and self._bus_error(r)
        control = self._done_ok(r, "ctl_pre", "ctl_st", "ctl_ec")
        ok = (
            r["rb1_bad"] == 0
            and r["rb1_sum"] == exp1
            and r["rb2_bad"] == 0
            and r["rb2_sum"] == exp2
            and refused
            and control
        )
        assert ok, (
            f"CHK-DMA-USER FAIL: stack {text}; expected rb1_sum=0x{exp1:08x} rb2_sum=0x{exp2:08x}, "
            "a refused write (STATUS.ERROR with ERROR_CODE.BUS_ERROR) and a clean control write"
        )
        self._recovery_after("stack")

        # PR-OUT: every DMA beat carries the source ID of its path and the
        # routed address. The DMA master drives OTHERS, AxUSER zero (fabric.adoc,
        # Transaction Routing); the AP path sets OTHERS, graded on all AxUSER
        # bits, and the SMU path sets SEP's ID: SepSrcIdGrade grades it as 0xF and
        # one value on every SMU-path beat, with AxUSER[11:4] 0. The SMC
        # aperture keeps the initiator's source ID (fabric.adoc:330), so the
        # DMA beats on PR-SMC give the AxUSER the DMA master drives, and the
        # SMU-path beats are graded against that measured value.
        smc = [
            b
            for leg, ch in (("smc_w", "aw"), ("smc_r", "ar"))
            for b in self._beats("PR-SMC", self._leg_index(leg), ch)
        ]
        dma_user = {b.user for b in smc}
        assert len(dma_user) == 1 and None not in dma_user, (
            f"CHK-DMA-USER FAIL: the DMA beats on PR-SMC carry AxUSER {dma_user}; "
            "one known value is needed as the measured issued value"
        )
        dma_issued = dma_user.pop()
        grade = SepSrcIdGrade("CPU")
        legs = (
            ("out_ap", "ap", [self.ep.ap_out, self.ep.ap_out + 4]),
            ("out_smu", "smu", [smu, smu + 4]),
            ("stack", "smu", [smu, smu + 4]),
        )
        for leg, path, exp_addrs in legs:
            leg_i = self._leg_index(leg)
            aws = [b for b in self._beats("PR-OUT", leg_i, "aw") if b.addr != STDOUT]
            if path == "smu":
                bad = [f"{b.fmt()} ({why})" for b in aws if (why := grade.note(b.user, dma_issued))]
                want = f"[3:0]=0x{SEP_SOURCE_ID:x} (SEP's ID), [11:4]=0"
            else:
                want = f"0x{outbound_user(path):03x}"
                bad = [b.fmt() for b in aws if b.user is None or b.user != outbound_user(path)]
            addrs = [b.addr for b in aws]
            assert not bad and addrs == exp_addrs, (
                f"CHK-DMA-USER FAIL: PR-OUT in {leg}: beats {[b.fmt() for b in aws]}; expected "
                f"AxUSER {want} at {[hex(a) for a in exp_addrs]}; bad {bad}"
            )
            self.logger.info(
                "CHK-DMA-USER PASS: probe=PR-OUT leg=%s path=%s beats=%d user=%s addr=%s",
                leg,
                path,
                len(aws),
                ",".join(f"0x{b.user:x}" for b in aws),
                ",".join(f"0x{a:x}" for a in addrs),
            )
        leg_i = self._leg_index("out_cpu")
        cpu = [b for b in self._beats("PR-OUT", leg_i, "aw") if b.addr == smu]
        assert cpu, "CHK-DMA-USER FAIL: the CPU store to the SMU window word shows no PR-OUT beat"
        bad = [f"{b.fmt()} ({why})" for b in cpu if (why := grade.note(b.user))]
        assert not bad, (
            f"CHK-DMA-USER FAIL: the CPU store to the SMU window carries {bad}; expected SEP's ID "
            f"0x{SEP_SOURCE_ID:x}"
        )
        why = grade.finish(min_nonzero_issued=0)
        assert why is None, (
            f"CHK-DMA-USER FAIL: SMU-path source ID over the DMA beats and the CPU store: {why}"
        )
        self.sep_src_id = grade.value()
        self.logger.info("%s", grade.chk_line(min_nonzero_issued=0))
        self.logger.info("CHK-DMA-USER PASS: probe=PR-OUT path=smu src_id %s", grade.summary())
        self.logger.info(
            "CHK-DMA-USER PASS: dst=smu stack_bus_error=%d dma_status=0x%08x error_code=0x%08x "
            "control_complete=1 control_status=0x%08x",
            int(self._bus_error(r)),
            r["st"],
            r["ec"],
            r["ctl_st"],
        )

    def _chk_remap(self) -> None:
        """CHK-DMA-REMAP: the DMA legs through the AP and the STEE output remap."""
        seed = self.ep.p["seed"]
        on = self.rd(cocotb.top.smn_outbound_rd_addr_data_i)
        if on != 1:
            msg = (
                f"CTRL-MISSING DMA-REPLY-DATA: smn_outbound_rd_addr_data_i={on}, expected 1; "
                "the read legs need the address-derived reply data"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-DMA-REPLY-DATA PASS: smn_outbound_rd_addr_data_i=1")
        legs = (
            ("out_ap", "ap", "w", self.ep.ap_out, 0x50, None),
            ("ap_r", "ap", "r", self.ep.ap_out, 0x53, "REMAP"),
            ("stee_w", "stee", "w", self.ep.stee_out("w"), 0x54, "REMAP"),
            ("stee_r", "stee", "r", self.ep.stee_out("r"), 0x55, "REMAP"),
        )
        for leg, path, d, out, tag, kind in legs:
            leg_i = self._leg_index(leg)
            if kind is None:
                _, r, text = self._one("OUT", tgt=path)
            else:
                _, r, text = self._one(kind, leg=leg)
            ch = "aw" if d == "w" else "ar"
            beats = [b for b in self._beats("PR-OUT", leg_i, ch) if b.addr != STDOUT]
            want_addr = [out, out + 4]
            ns = outbound_ns(path, out)
            want_prot = (AXPROT_DMA & ~AXPROT_NS) | (ns << 1)
            want_user = outbound_user(path)
            addr_ok = [b.addr for b in beats] == want_addr
            user_ok = all(b.user == want_user for b in beats)
            prot_ok = all(b.prot == want_prot for b in beats)
            # A read leg: each PR-OUT reply beat carries the responder word of
            # its address, and SRAM, which held the complement of the model
            # words before the copy, holds exactly those lanes. The LSU read of
            # the staged words before the GO must show that complement.
            data_ok, data = True, "data=na"
            if d == "r":
                staged = [~x & 0xFFFF_FFFF for x in model_words(seed, tag, 2)]
                pre = [r.get("s0"), r.get("s1")]
                stage_line = (
                    f"leg={leg} staged={[hex(x) if x is not None else 'none' for x in pre]} "
                    f"expect={[hex(x) for x in staged]}"
                )
                if pre != staged:
                    msg = f"CTRL-MISSING DMA-REMAP-STAGE: {stage_line}"
                    self.logger.error(msg)
                    raise AssertionError(msg)
                self.logger.info("CTRL-DMA-REMAP-STAGE PASS: %s", stage_line)
                rs = self._beats("PR-OUT-RSP", leg_i, "r")
                lanes = [
                    None
                    if b.data is None
                    else ((b.data >> 32) if want_addr[k] & 4 else b.data) & 0xFFFF_FFFF
                    for k, b in enumerate(rs[:2])
                ]
                want_lanes = [r_lane32(a) for a in want_addr]
                got = [r["d0"], r["d1"]]
                data_ok = len(rs) == 2 and lanes == want_lanes and got == want_lanes
                data_ok = data_ok and got != staged
                data = (
                    f"sram={[hex(x) for x in got]} "
                    f"reply_lanes={[hex(x) if x is not None else 'X' for x in lanes]} "
                    f"expect_lanes={[hex(x) for x in want_lanes]} "
                    f"staged={[hex(x) for x in staged]}"
                )
            ok = self._done_ok(r) and addr_ok and user_ok and prot_ok and data_ok
            line = (
                f"leg={leg} path={path} dir={d} beats={len(beats)} "
                f"addr={[hex(b.addr) if b.addr is not None else 'X' for b in beats]} "
                f"expect=0x{out:x},0x{out + 4:x} "
                f"user={[b.user for b in beats]} expect_user=0x{want_user:x} "
                f"prot={[b.prot for b in beats]} expect_prot=0b{want_prot:03b} ns={ns} "
                f"{data} dma_status=0x{r['st']:08x} error_code=0x{r['ec']:08x}"
            )
            if not ok:
                msg = f"CHK-DMA-REMAP FAIL: {line}"
                self.logger.error(msg)
                raise AssertionError(msg)
            self.logger.info("CHK-DMA-REMAP PASS: %s done=1", line)
            if d == "r":
                self.logger.info(
                    "INFO-REMAP-REPLY: leg=%s port_resp=%s (bench responder, logged)",
                    leg,
                    [b.resp for b in self._beats("PR-OUT-RSP", leg_i, "r")],
                )

    def _chk_ep_reg(self) -> None:
        p = self.ep.p
        _, pre_r, _ = self._one("REGPRE")
        for rid in range(3):
            leg_r = self._leg_index(f"reg_r_{REG_NAME[rid]}")
            _, r, text = self._one("REG", name=REG_NAME[rid])
            _w, fields = register_fields(REG_ADDR[rid])
            mask = 0
            for f in fields:
                mask |= f.mask
            mask &= 0xFFFF_FFFF
            assert mask == 0xFFFF_FFFF, (
                f"{REG_NAME[rid]} field bits changed (0x{mask:x}); revisit the destination compare"
            )
            pre = pre_r[REG_NAME[rid]]
            last = p[f"reg_last{rid}"]
            if last == pre:
                last ^= 1
            n = p[f"reg_len{rid}"] // 4
            nw, xz = self._xz_free(self._sram_in(leg_r))
            self.logger.info(
                "CTRL-DMA-EP-REG LOG: reg=%s lsu_before=0x%08x lsu_after=0x%08x expect=0x%08x",
                REG_NAME[rid],
                r["ctl_a"],
                r["ctl_b"],
                last,
            )
            ok = (
                r["regpre"] == pre
                and r["last"] == last
                and last != pre
                and r["len"] == p[f"reg_len{rid}"]
                and self._done_ok(r, "w_pre", "w_st", "w_ec")
                and self._done_ok(r, "r_pre", "r_st", "r_ec")
                and (r["rb"] & mask) == last
                and (r["ctl_a"] & mask) == last
                and (r["ctl_b"] & mask) == last
                and r["nbad"] == 0
                and xz == 0
                and nw >= n
            )
            assert ok, (
                f"CHK-DMA-EP-REG FAIL: reg={REG_NAME[rid]} {text}; expected last=0x{last:08x} "
                f"sram_writes={nw} xz={xz}"
            )
            # The source words before the last one have no approved anchor.
            self.logger.info(
                "CHK-DMA-EP-REG PASS: reg=%s dir=W words=%d conserve=1 readback=0x%08x expect=0x%08x",
                REG_NAME[rid],
                n,
                r["rb"],
                last,
            )
            _, rst, _ = self._one("REGRST", name=REG_NAME[rid])
            self.logger.info(
                "CHK-DMA-EP-REG PASS: reg=%s dir=R words=%d conserve=1 readback=0x%08x expect=0x%08x "
                "sram_writes=%d xz=0 restored=0x%08x",
                REG_NAME[rid],
                n,
                r["dand"],
                last,
                nw,
                rst["restored"],
            )

        leg_i = self._leg_index("rst_r")
        _, r, text = self._one("RST")
        nw, xz = self._xz_free(self._sram_in(leg_i))
        _w, fields = register_fields(SW_RESET_N)
        mask = 0
        for f in fields:
            mask |= f.mask
        mask &= 0xFFFF_FFFF
        # Nothing writes SW_RESET_N before this leg, so it holds its RDL reset
        # value (hw/sys/sep/regs/blocks/sep_reset_ctrl/sep_reset_ctrl.rdl:14-24).
        want = SW_RESET_N_RESET & mask
        stage = ~SW_RESET_N_RESET & 0xFFFF_FFFF
        ok = (
            self._done_ok(r)
            and r["stage"] == stage
            and (r["dma"] & mask) == want
            and (r["lsu"] & mask) == want
            and xz == 0
            and nw >= 1
        )
        assert ok, (
            f"CHK-DMA-EP-REG FAIL: SW_RESET_N {text} expect=0x{want:08x} staged=0x{stage:08x} "
            f"mask=0x{mask:x} sram_writes={nw} xz={xz}"
        )
        self.logger.info(
            "CHK-DMA-EP-REG PASS: reg=sw_reset_n dir=R words=1 conserve=1 readback=0x%08x expect=0x%08x "
            "lsu=0x%08x staged=0x%08x field_mask=0x%x rsvd=0x%08x(logged) xz=0",
            r["dma"] & mask,
            want,
            r["lsu"] & mask,
            r["stage"],
            mask,
            r["dma"] & ~mask & 0xFFFF_FFFF,
        )

    def _chk_ep_filt(self) -> None:
        p = self.ep.p
        leg_i = self._leg_index("filt_r")
        _, r, text = self._one("FILT")
        _w, fields = register_fields(FILT_IN0_CFG)
        mask = 0
        for f in fields:
            mask |= f.mask
        mask &= 0xFFFF_FFFF
        assert mask == CFG_FIELDS, f"FILTER_CONFIG field bits 0x{mask:x} differ from the RDL mask"
        expect = (
            (DBW_RO_VAL << DBW_LSB)
            | (p["filt_src"] << F_SRC_ID_LSB)
            | (p["filt_grp"] << F_GROUP_ID_LSB)
        )
        _, rst, _ = self._one("FILTRST")
        nw, xz = self._xz_free(self._sram_in(leg_i))
        # The destination is staged at the inverse of the expected field bits.
        ok = (
            self._done_ok(r)
            and (r["stage"] & mask) == (~expect & mask)
            and (r["dma"] & mask) == expect
            and (r["lsu"] & mask) == expect
            and xz == 0
            and nw >= 1
        )
        assert ok, (
            f"CHK-DMA-EP-FILT FAIL: {text}; expected field bits 0x{expect:08x} sram_writes={nw} xz={xz}"
        )
        self.logger.info(
            "CHK-DMA-EP-FILT PASS: data_bus_width=3 word=0x%08x mask=0x%08x expect=0x%08x lsu=0x%08x "
            "staged=0x%08x rsvd=0x%08x restored=0x%08x",
            r["dma"],
            mask,
            expect,
            r["lsu"],
            r["stage"],
            r["dma"] & ~mask & 0xFFFF_FFFF,
            rst["restored"],
        )

    def _chk_smc(self) -> None:
        p, seed = self.ep.p, self.ep.p["seed"]
        _, r, text = self._one("SMC")
        ln, n = p["smc_len"], p["smc_len"] // 4
        addr = p["smc_base"] + p["smc_off"]
        m = model_words(seed, 0x70, n)
        assert r["fuse"] & SEP_CPU_CTRL.field_mask(
            "SMC_FUSE_SENSE_STATUS", "smc_fuse_sense_done"
        ), f"CHK-DMA-SMC FAIL: smc_fuse_sense_done reads 0 after {r['polls']} polls"
        assert self._done_ok(r, "w_pre", "w_st", "w_ec") and self._done_ok(
            r, "r_pre", "r_st", "r_ec"
        ), f"CHK-DMA-SMC FAIL: SMC legs did not complete: {text}"
        exp = fnv(m)
        assert r["nbad"] == 0 and r["dsum"] == exp, (
            f"CHK-DMA-SMC FAIL: SRAM after the read leg {text}; expected dsum=0x{exp:08x}"
        )
        assert r["cpu"] == m[0], (
            f"CHK-DMA-SMC FAIL: the CPU read of 0x{addr:x} returned 0x{r['cpu']:08x}; the SMC model "
            f"should hold the first source word 0x{m[0]:08x}"
        )
        ctl_i = self._leg_index("smc_cpu")
        ctl = [b for b in self._beats("PR-SMC", ctl_i, "ar") if b.addr == addr]
        assert ctl, "CHK-DMA-SMC FAIL: the CPU control read shows no beat on PR-SMC"
        for d, leg, ch in (("w", "smc_w", "aw"), ("r", "smc_r", "ar")):
            leg_i = self._leg_index(leg)
            beats = self._beats("PR-SMC", leg_i, ch)
            user_nz = sum(1 for b in beats if b.user != 0)
            len_nz = sum(1 for b in beats if b.len != 0)
            addrs = [b.addr for b in beats]
            want = [addr + 4 * i for i in range(n)]
            data_ok = True
            if d == "w":
                ws = self._beats("PR-SMC", leg_i, "w")
                lanes = []
                for k, b in enumerate(ws):
                    if b.data is None:
                        lanes.append(None)
                    else:
                        lanes.append(
                            (b.data >> 32) & 0xFFFF_FFFF if want[k] & 4 else b.data & 0xFFFF_FFFF
                        )
                data_ok = lanes == m
            ok = len(beats) == n and user_nz == 0 and len_nz == 0 and addrs == want and data_ok
            assert ok, (
                f"CHK-DMA-SMC FAIL: dir={d} beats={len(beats)} expected={n} user_nonzero={user_nz} "
                f"len_nonzero={len_nz} addr_ok={addrs == want} data_ok={data_ok}"
            )
            self.logger.info(
                "CHK-DMA-SMC PASS: fuse_done=1 dir=%s beats=%d user_nonzero=0 len_nonzero=0 data_ok=1 "
                "control_beats=%d addr=0x%x len=%d",
                d,
                len(beats),
                len(ctl),
                addr,
                ln,
            )
        self._chk_smc_cpu(r, ctl_i, addr, m[0])

    def _chk_smc_cpu(self, r: dict, leg_i: int, addr: int, first: int) -> None:
        """CHK-DMA-SMC-CPU: the CPU beats on PR-SMC carry SEP's ID and AxPROT 0b001.

        On the SMC path the CPU masters drive SEP's ID and NS 0 (fabric.adoc,
        Transaction Routing); SEP's ID is ``SEP_SOURCE_ID``, 0xF
        (``doc/integrator/src/smu-composition.adoc``, SEP row). The LSU drives
        AxPROT 0b001 (cpu.adoc, sep-cpu-axprot-table).
        """
        want_prot = AXPROT_LSU
        ar = [b for b in self._beats("PR-SMC", leg_i, "ar") if b.addr == addr]
        aw = [b for b in self._beats("PR-SMC", leg_i, "aw") if b.addr == addr]
        ws = self._beats("PR-SMC", leg_i, "w")
        beats = ar + aw
        ids = [None if b.user is None else b.user & SRC_ID_MASK for b in beats]
        lane = None
        if len(ws) == 1 and ws[0].data is not None:
            lane = ((ws[0].data >> 32) if addr & 4 else ws[0].data) & 0xFFFF_FFFF
        sid = getattr(self, "sep_src_id", None)
        ok = (
            len(ar) == 2
            and len(aw) == 1
            and all(i == SEP_SOURCE_ID for i in ids)
            and all(b.prot == want_prot for b in beats)
            and lane == r["cpu_w"] == self.ep.p["smc_cpu_w"]
            and r["cpu"] == first
            and r["cpu2"] == r["cpu_w"]
        )
        line = (
            f"addr=0x{addr:x} ar={len(ar)} aw={len(aw)} src_id={ids} "
            f"expect_src_id=0x{SEP_SOURCE_ID:x} smu_path_src_id={sid} "
            f"prot={[b.prot for b in beats]} expect_prot=0b{want_prot:03b} "
            f"store=0x{r['cpu_w']:08x} w_lane={hex(lane) if lane is not None else 'none'} "
            f"read=0x{r['cpu']:08x} expect=0x{first:08x} readback=0x{r['cpu2']:08x}"
        )
        if not ok:
            msg = f"CHK-DMA-SMC-CPU FAIL: {line}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CHK-DMA-SMC-CPU PASS: %s", line)

    def _go_and_irq(self, leg_i: int) -> tuple[int, int | None]:
        """Time of the CONTROL (GO) write handshake of the leg and of the next DMA interrupt edge."""
        gos = [
            b
            for b in self._beats("PR-DMACSR", leg_i, "aw")
            if b.addr is not None and (b.addr & 0xFFF) == (DMA_CONTROL & 0xFFF)
        ]
        assert gos, f"leg {self.legs[leg_i].name}: no CONTROL write on PR-DMACSR"
        t_go = gos[-1].t_ps
        edges = [t for t, _r in self.irq_edges[self.legs[leg_i].irq_mark :] if t > t_go]
        return t_go, (edges[0] if edges else None)

    def _chk_notconn(self) -> None:
        ctl_i = self._leg_index("nc_ctl")
        _, c0, _ = self._one("NCCTL")
        rom_ctl = [
            b
            for b in self._beats("PR-ROM", ctl_i, "req")
            if b.addr is not None and (b.addr & 0xFFFF) == 0
        ]
        assert len(rom_ctl) >= 1, (
            "CHK-DMA-NOTCONN FAIL: the LSU read of the boot ROM base shows no PR-ROM handshake"
        )
        _, c2, _ = self._one("NCCTL2")
        self.logger.info(
            "CTRL-DMA-NOTCONN LOG: rom=0x%08x csr=0x%08x rom_after=0x%08x csr_after=0x%08x rom_ctrl_seen=%d",
            c0["rom"],
            c0["csr"],
            c2["rom"],
            c2["csr"],
            len(rom_ctl),
        )
        assert c0["csr"] != 0, (
            "the DMA CSR control word reads 0; the not-connected compare needs a non-zero word"
        )
        names = {
            "rom_src": "nc_rom_src",
            "rom_dst": "nc_rom_dst",
            "dma_csr_src": "nc_csr_src",
            "pool_src": "nc_pool_src",
        }
        # The PIC base as a DMA source is logged, not graded.
        logged = {"pic_src": "nc_pic_src"}
        logged_seen = set()
        km_mbox = {"km_wr": "nc_km_wr", "km_rd": "nc_km_rd"}
        km_mbox_seen = set()
        km_seen = False
        graded = 0
        for _leg_rec, r, text in self._recs("NC"):
            tgt = text.split("tgt=")[1].split()[0]
            leg_i = self._leg_index({**names, **logged, **km_mbox, "km_src": "nc_km_src"}[tgt])
            end = {0: "done", 1: "error", 2: "timeout"}[r["end"]]
            if tgt in km_mbox:
                self._chk_km_mbox(leg_i, tgt, r, end)
                km_mbox_seen.add(tgt)
                continue
            if tgt == "km_src":
                self._chk_km_src(leg_i, r, end, text)
                km_seen = True
                continue
            # No DMA path reaches these targets; the end state is logged.
            self.logger.info(
                "INFO-DMA-NOTCONN-RESP: %s end=%s bus_error=%d dma_status=0x%08x error_code=0x%08x "
                "dst=0x%08x src_v=%s%s",
                tgt,
                end,
                int(self._bus_error(r)),
                r["st"],
                r["ec"],
                r["dst"],
                f"0x{r['src_v']:08x}" if "src_v" in r else "-",
                " chk=CHK-DMA-NOTCONN" if tgt in ("rom_src", "dma_csr_src", "pool_src") else "",
            )
            if tgt in logged:
                logged_seen.add(tgt)
                continue
            assert (r["pre"] & ST3) == 0, (
                f"CHK-DMA-NOTCONN FAIL: {tgt} STATUS bits not clear before GO: {text}"
            )
            t_go, t_irq = self._go_and_irq(leg_i)
            assert t_irq is not None, (
                f"CHK-DMA-NOTCONN FAIL: {tgt} ended {end} with no DMA interrupt edge"
            )
            if tgt == "pool_src":
                self._chk_pool(leg_i, r, end, t_go)
                graded += 1
                continue
            rom_win = [b for b in self._beats("PR-ROM", leg_i, "req") if t_go < b.t_ps <= t_irq]
            # The DMA master issued the request at the target: AR for a
            # source, AW for the destination (DMA master tap, this leg).
            ch, tgt_addr = {
                "rom_src": ("ar", NC_ROM),
                "rom_dst": ("aw", NC_ROM),
                "dma_csr_src": ("ar", NC_DMA_CSR),
            }[tgt]
            at_tgt = [b for b in getattr(self._dma_ev(leg_i), ch) if b.addr == tgt_addr]
            assert at_tgt, (
                f"CHK-DMA-NOTCONN FAIL: {tgt}: no DMA {ch.upper()} at 0x{tgt_addr:08x} on the DMA "
                f"master tap: {text}"
            )
            self._recovery_after(names[tgt])
            if tgt == "rom_src":
                ok = r["dst"] != r["src_v"] and r["src_v"] == c0["rom"] and not rom_win
                assert ok, (
                    f"CHK-DMA-NOTCONN FAIL: {text}: the destination holds the boot ROM word, or "
                    f"PR-ROM shows {len(rom_win)} handshakes between GO and the interrupt"
                )
                self.logger.info(
                    "CHK-DMA-NOTCONN PASS: target=rom_src src_value=0x%08x dst_value=0x%08x end=%s "
                    "dma_status=0x%08x control_value=0x%08x recovery_ok=1 rom_seen=0 "
                    "rom_ctrl_seen=%d dma_ar_at_tgt=%d",
                    r["src_v"],
                    r["dst"],
                    end,
                    r["st"],
                    c0["rom"],
                    len(rom_ctl),
                    len(at_tgt),
                )
            elif tgt == "rom_dst":
                assert not rom_win, (
                    f"CHK-DMA-NOTCONN FAIL: PR-ROM shows {len(rom_win)} handshakes between GO and the interrupt"
                )
                self.logger.info(
                    "CHK-DMA-NOTCONN PASS: target=rom_dst rom_seen=0 rom_ctrl_seen=%d end=%s "
                    "dma_status=0x%08x recovery_ok=1 dma_aw_at_tgt=%d",
                    len(rom_ctl),
                    end,
                    r["st"],
                    len(at_tgt),
                )
            else:
                csr = self._beats("PR-DMACSR", leg_i, "aw") + self._beats("PR-DMACSR", leg_i, "ar")
                in_win = [b for b in csr if t_go < b.t_ps <= t_irq]
                ctrl = [b for b in csr if b.t_ps <= t_go]
                ok = r["dst"] != r["src_v"] and r["src_v"] == c0["csr"] and not in_win and ctrl
                assert ok, (
                    f"CHK-DMA-NOTCONN FAIL: {text}: csr_seen={len(in_win)} csr_ctrl_seen={len(ctrl)} "
                    f"(destination must not hold 0x{c0['csr']:08x})"
                )
                self.logger.info(
                    "CHK-DMA-NOTCONN PASS: target=dma_csr_src src_value=0x%08x dst_value=0x%08x end=%s "
                    "dma_status=0x%08x control_value=0x%08x recovery_ok=1 csr_seen=0 csr_ctrl_seen=%d "
                    "dma_ar_at_tgt=%d",
                    r["src_v"],
                    r["dst"],
                    end,
                    r["st"],
                    c0["csr"],
                    len(ctrl),
                    len(at_tgt),
                )
            graded += 1
        assert graded == len(names), (
            f"CHK-DMA-NOTCONN FAIL: {graded} not-connected runs graded, expected {len(names)}"
        )
        assert logged_seen == set(logged), (
            f"INFO-DMA-NOTCONN-RESP: records for {sorted(logged_seen)}, expected {sorted(logged)}"
        )
        assert km_seen, "CHK-DMA-KM-SRC FAIL: no km_src record"
        assert km_mbox_seen == set(km_mbox), (
            f"CHK-DMA-KM-MBOX FAIL: records for {sorted(km_mbox_seen)}, expected {sorted(km_mbox)}"
        )
        self.logger.info("INFO-STEP not-connected: %d graded runs", graded)

    def _chk_km_src(self, leg_i: int, r: dict, end: str, text: str) -> None:
        """CHK-DMA-KM-SRC: the DMA copies the Key Manager mailbox STATUS word.

        The DMA reaches ``sep_crypto`` (hw/sys/sep/doc/assets/sep_axi_connectivity.svg:130),
        which holds the Key Manager mailbox (hw/sys/sep/doc/fabric.adoc:94), so the
        run ends DONE with no error and the destination, staged at the
        complement, holds the word that the CPU read from STATUS before the GO.
        The DMA master tap shows the leg's AR at the STATUS address, so a copy
        from another word cannot pass.
        """
        _t_go, t_irq = self._go_and_irq(leg_i)
        assert "src_v" in r and "staged" in r, (
            f"CHK-DMA-KM-SRC FAIL: {text}; the record has no src_v or staged value"
        )
        vals = f"cpu_value=0x{r['src_v']:08x} staged=0x{r['staged']:08x} dst_value=0x{r['dst']:08x}"
        # A lost staging write leaves the destination at an earlier value, which
        # could equal the CPU value and pass a DMA that moves nothing.
        if r["staged"] != (~r["src_v"] & 0xFFFF_FFFF):
            msg = (
                f"CTRL-MISSING DMA-KM-SRC-STAGED: {vals}; expected staged equal to the "
                "complement of cpu_value"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-DMA-KM-SRC-STAGED seen: %s", vals)
        at_word = [b for b in self._dma_ev(leg_i).ar if b.addr == KM_MBOX_STATUS]
        ok = t_irq is not None and self._done_ok(r) and r["dst"] == r["src_v"] and at_word
        assert ok, (
            f"CHK-DMA-KM-SRC FAIL: {text} dma_ar_at_word={len(at_word)}; expected DONE with no "
            f"error, a DMA interrupt, a DMA AR at 0x{KM_MBOX_STATUS:08x} and the destination "
            "equal to the CPU read of STATUS"
        )
        self.logger.info(
            "CHK-DMA-KM-SRC PASS: target=km_src end=%s dma_status=0x%08x error_code=0x%08x "
            "%s dma_ar_at_word=%d irq=1",
            end,
            r["st"],
            r["ec"],
            vals,
            len(at_word),
        )
        self._recovery_after("nc_km_src")

    def _chk_km_mbox(self, leg_i: int, tgt: str, r: dict, end: str) -> None:
        """CHK-DMA-KM-MBOX: a DMA write or read of the mailbox SEP_IRQ_ENABLE word answers OKAY.

        The DMA reaches ``sep_crypto``, which holds the Key Manager mailbox
        (hw/sys/sep/doc/fabric.adoc:94, figure sep-axi-connectivity at
        fabric.adoc:105), so each run ends DONE with no error and a DMA
        interrupt. Fields [4:0] of SEP_IRQ_ENABLE are ``sw = rw``
        (hw/ip/key_manager/regs/km_mailbox_sep.rdl:279-332): the write leg reads
        back the written value and the restore gives the value before; the read
        leg copies the CPU value into a destination staged at its complement,
        read back before GO (CTRL-DMA-KM-MBOX-RD-STAGED);
        the firmware first changes the word, so that value differs from the
        reset value 0.
        The DMA master tap shows the leg's AW (write) or AR (read) at the
        SEP_IRQ_ENABLE address, so a copy from another word cannot pass.
        """
        _t_go, t_irq = self._go_and_irq(leg_i)
        ch = "aw" if tgt == "km_wr" else "ar"
        at_word = [b for b in getattr(self._dma_ev(leg_i), ch) if b.addr == KM_MBOX_IRQ_ENABLE]
        if tgt == "km_wr":
            vals = (
                f"irq_status=0x{r['irq_status']:08x} value_before=0x{r['before']:08x} "
                f"value_written=0x{r['written']:08x} readback=0x{r['readback']:08x} "
                f"restored=0x{r['restored']:08x}"
            )
            # A written value equal to the value before passes a dropped write.
            if r["written"] == r["before"]:
                msg = f"CTRL-MISSING DMA-KM-MBOX-WR-LIVE: {vals}; expected written != before"
                self.logger.error(msg)
                raise AssertionError(msg)
            self.logger.info("CTRL-DMA-KM-MBOX-WR-LIVE seen: %s", vals)
            data_ok = r["readback"] == r["written"] and r["restored"] == r["before"]
            expect = "readback equal to the written value and restored equal to the value before"
        else:
            vals = (
                f"cpu_value=0x{r['src_v']:08x} staged=0x{r['staged']:08x} "
                f"dst_value=0x{r['dst']:08x}"
            )
            # A copy of the reset value 0 also passes a read answered by a zero hole.
            if r["src_v"] == 0:
                msg = f"CTRL-MISSING DMA-KM-MBOX-RD-LIVE: {vals}; expected cpu_value != 0"
                self.logger.error(msg)
                raise AssertionError(msg)
            self.logger.info("CTRL-DMA-KM-MBOX-RD-LIVE seen: %s", vals)
            # The destination already holds the write leg's value, which equals the
            # CPU value, so a lost staging write would let a DMA that moves nothing pass.
            if r["staged"] != (~r["src_v"] & 0xFFFF_FFFF):
                msg = (
                    f"CTRL-MISSING DMA-KM-MBOX-RD-STAGED: {vals}; expected staged equal to "
                    "the complement of cpu_value"
                )
                self.logger.error(msg)
                raise AssertionError(msg)
            self.logger.info("CTRL-DMA-KM-MBOX-RD-STAGED seen: %s", vals)
            data_ok = r["dst"] == r["src_v"]
            expect = "the destination equal to the CPU read of SEP_IRQ_ENABLE"
        line = (
            f"leg={tgt} word=SEP_IRQ_ENABLE end={end} irq={int(t_irq is not None)} "
            f"dma_status=0x{r['st']:08x} error_code=0x{r['ec']:08x} {vals} "
            f"dma_{ch}_at_word={len(at_word)}"
        )
        ok = end == "done" and t_irq is not None and self._done_ok(r) and data_ok and at_word
        assert ok, (
            f"CHK-DMA-KM-MBOX FAIL: {line}; expected DONE with no error, a DMA interrupt, "
            f"a DMA {ch.upper()} at 0x{KM_MBOX_IRQ_ENABLE:08x} and {expect}"
        )
        self.logger.info("CHK-DMA-KM-MBOX PASS: %s", line)
        self._recovery_after(f"nc_{tgt}")

    def _chk_pool(self, leg_i: int, r: dict, end: str, t_go: int) -> None:
        """CHK-DMA-NOTCONN, target pool_src: the DMA does not reach the entropy pool.

        The connectivity matrix has no DMA connection to the entropy pool
        (hw/sys/sep/doc/assets/sep_axi_connectivity.svg, the entropy_fifo row
        has no dot in the DMA column). An empty pool refuses a DATA read too
        (hw/sys/sep/doc/entropy_pool.adoc, Access Policy), and at the pool
        depth a pop that the fill replaces leaves the level unchanged, so the
        leg needs a level of 1 or more and below the depth before the GO.
        Stream 2, the pool fill, selects the external source from the entropy
        bring-up on (integration/rdl/sep/sep_cpu_ctrl.rdl:323-325), so the
        internal endpoint is backpressured (hw/sys/sep/doc/trng.adoc:106-107)
        and only the words this test sends on the external stream 2 reach the
        pool: POOL_WORDS_PER_ENTRY times a drawn count below POOL_DEPTH. The
        precondition CTRL-DMA-POOL-PRE grades the level read before the GO
        against the depth and that every sent word transferred before the GO.
        The firmware reads the level until it is stable. A DATA read pops one
        word (entropy_pool.adoc:31), and nothing fills the pool, so the level
        after the run equals the level before the GO. The caller grades the
        DMA interrupt and logs the end state (INFO-DMA-NOTCONN-RESP), which this
        check does not grade; no open specification question.
        """
        _, pr, _ = self._one("POOL")
        _, er, _ = self._one("ENTROPY")
        sent = POOL_WORDS_PER_ENTRY * self.ep.p["pool_pairs"]
        fed_before_go = self.pool_feed_ps is not None and self.pool_feed_ps < t_go
        pre_ok = (
            1 <= pr["lvl_pre"] < POOL_DEPTH
            and self.pool_feed_err is None
            and self.pool_fed == sent
            and fed_before_go
        )
        pre = (
            f"target=pool_src level_before_go={pr['lvl_pre']} depth={POOL_DEPTH} "
            f"words_sent={sent} words_transferred={self.pool_fed} "
            f"feed_done_ps={self.pool_feed_ps} go_ps={t_go} feed_error={self.pool_feed_err}"
        )
        if not pre_ok:
            msg = (
                f"CTRL-DMA-POOL-PRE FAIL: {pre}; expected 1 <= level_before_go < {POOL_DEPTH} "
                "and every sent word transferred before the GO"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-DMA-POOL-PRE PASS: %s", pre)
        ars = [b for b in self._dma_ev(leg_i).ar if b.addr == POOL_POP]
        stage = model_words(self.ep.p["seed"], 0x81, 1)[0] | 1
        ok = (
            1 <= pr["lvl_pre"] < POOL_DEPTH
            and pr["stage"] == stage
            and len(ars) >= 1
            and r["dst"] == stage
            and pr["sel"] == EXT_SEL_POOL
            and pr["same"] == POOL_SETTLE_READS
            and pr["lvl_post"] == pr["lvl_pre"]
        )
        line = (
            f"target=pool_src level_before_go={pr['lvl_pre']} depth={POOL_DEPTH} "
            f"polls={pr['polls']} src_sel=0x{pr['sel']:x} settle_reads={pr['settle']} "
            f"stable_reads={pr['same']} dma_ar_at_pool={len(ars)} end={end} "
            f"dma_status=0x{r['st']:08x} error_code=0x{r['ec']:08x} dst_value=0x{r['dst']:08x} "
            f"staged=0x{pr['stage']:08x} expect_staged=0x{stage:08x} level_after={pr['lvl_post']} "
            f"entropy_rc=0x{er['rc']:08x}(logged) entropy_sel=0x{er['sel']:x}(logged)"
        )
        if not ok:
            msg = (
                f"CHK-DMA-NOTCONN FAIL: {line}; expected 1 <= level_before_go < {POOL_DEPTH}, "
                f"src_sel=0x{EXT_SEL_POOL:x} and {POOL_SETTLE_READS} stable level reads, "
                "the DMA read on the DMA master tap, the staged SRAM word kept and the level "
                "unchanged"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self._recovery_after("nc_pool_src")
        self.logger.info("CHK-DMA-NOTCONN PASS: %s recovery_ok=1", line)

    def _chk_filt_wr(self) -> None:
        """CHK-DMA-FILT-WR: the DMA writes of an inbound filter START_ADDR.

        Local masters reach the filter entries in the system CSRs directly
        (fabric.adoc, Transaction Routing). START_ADDR and END_ADDR stay in
        different granules, so the write-back does not fire and the read-back
        returns the programmed value (hw/ip/axi_filter/doc/index.adoc, Address
        Range Granule). A locked entry answers a write with SLVERR and reads
        return the locked configuration (same document, Locking a Filter
        Entry); the DMA reports the error response as a bus error.
        """
        p = self.ep.p
        _, s0, _ = self._one("FILTSET")
        self.logger.info(
            "INFO-DMA-FILT-WR LOG: entry=%d cfg=0x%08x_%08x start=0x%08x_%08x end=0x%08x_%08x",
            FILT_IDX,
            s0["cfg_hi"],
            s0["cfg_lo"],
            s0["start_hi"],
            s0["start_lo"],
            s0["end_hi"],
            s0["end_lo"],
        )
        _, lk, _ = self._one("FILTLOCK")
        lo_mask = START_MASK & 0xFFFF_FFFF
        hi_mask = START_MASK >> 32
        legs = (
            ("filt_wr_low", FILT_START, p["filt_v_lo"], lo_mask, False),
            ("filt_wr_high", FILT_START + 4, p["filt_v_hi"], hi_mask, False),
            ("filt_wr_lock", FILT_START, p["filt_w"], lo_mask, True),
        )
        for leg, addr, v, mask, locked in legs:
            leg_i = self._leg_index(leg)
            _, r, text = self._one("FILTWR", leg=leg)
            ev = self._dma_ev(leg_i)
            aws = [b for b in ev.aw if b.addr == addr]
            bs = ev.b
            if locked:
                want = r["pre_v"] & mask
                lock_ok = (lk["cfg_hi"] << 32) & FILT_LOCKED == FILT_LOCKED
                ok = (
                    lock_ok
                    and want == p["filt_v_lo"] & mask
                    and v != r["pre_v"]
                    and len(aws) == 1
                    and [b.resp for b in bs] == [RESP_SLVERR]
                    and (r["pre"] & ST3) == 0
                    and self._bus_error(r)
                    and (r["rb"] & mask) == want
                )
            else:
                want = v & mask
                lock_ok = True
                ok = (
                    (r["pre_v"] & mask) != want
                    and len(aws) == 1
                    and [b.resp for b in bs] == [RESP_OKAY]
                    and self._done_ok(r)
                    and (r["rb"] & mask) == want
                )
            line = (
                f"leg={leg} entry={FILT_IDX} addr=0x{addr:08x} written=0x{r['v']:08x} "
                f"before=0x{r['pre_v']:08x} readback=0x{r['rb'] & mask:08x} expect=0x{want:08x} "
                f"field_mask=0x{mask:08x} aw_seen={len(aws)} bresp={[b.resp for b in bs]} "
                f"dma_status=0x{r['st']:08x} error_code=0x{r['ec']:08x}"
                + (f" locked_cfg_hi=0x{lk['cfg_hi']:08x}" if locked else "")
            )
            if not (ok and r["v"] == v):
                msg = f"CHK-DMA-FILT-WR FAIL: {line}"
                self.logger.error(msg)
                raise AssertionError(msg)
            self.logger.info("CHK-DMA-FILT-WR PASS: %s", line)
        self._recovery_after("filt_wr_lock")

    def _info_dma_resp_user(self) -> None:
        """INFO-DMA-RESP-USER: the USER of the DMA master response beats, per SMU-port leg.

        ``doc/integrator/src/smu-composition.adoc`` (USER signals) gives BUSER
        and RUSER no meaning on the SMU port, so the values have no contract.
        Values that hold X or Z print as X.
        """
        bounds = [leg.resp_mark for leg in self.legs] + [len(self.dma_resp)]
        for leg_i, leg in enumerate(self.legs):
            beats = self.dma_resp[bounds[leg_i] : bounds[leg_i + 1]]
            if leg.name not in SMU_PORT_LEGS or not beats:
                continue
            self.logger.info(
                "INFO-DMA-RESP-USER leg=%s b=%d buser=%s r=%d ruser=%s rlast=%d",
                leg.name,
                sum(1 for c, _, _ in beats if c == "b"),
                _user_set(beats, "b"),
                sum(1 for c, _, _ in beats if c == "r"),
                _user_set(beats, "r"),
                sum(1 for c, _, last in beats if c == "r" and last == "1"),
            )

    async def _release_labels(self) -> None:
        """Write the pass labels once, after every check of the run passed."""
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        set_dma_smc_cpu_pass(True, self.logger)
        set_dma_ep_pass(True, self.logger)
        await RisingEdge(clk)
        await RisingEdge(clk)
        set_dma_smc_cpu_pass(False, self.logger)
        set_dma_ep_pass(False, self.logger)
        await RisingEdge(clk)

    # ---- scenario ----
    def _stage_dtcm(self) -> str:
        self.ep = DmaEpCfg.from_seed(self.random_seed(), *aperture_plusargs(), self.slverr)
        patched = os.path.join(os.getcwd(), "sep_dtcm_dma_ep.hex")
        patch_param_block(_DTCM_HEX, patched, P_MAGIC_WORD, self.ep.words())
        self.logger.info(
            "INFO-DMA-EP-RAND seed=%d params=%s",
            self.random_seed(),
            " ".join(f"{k}=0x{v:x}" for k, v in self.ep.p.items()),
        )
        return patched

    async def _reply_data_on(self) -> None:
        """The outbound responder returns the address-derived word on every R beat."""
        cocotb.top.smn_outbound_rd_addr_data_i.value = 1

    async def run_scenario(self) -> None:
        self.sb.expected_line = _BANNER
        self.legs: list[Leg] = []
        self.recs: list[tuple[int, str]] = []
        self.sram_wr: list = []
        self.dma_resp: list[tuple[str, int | None, str | None]] = []
        self.irq_edges: list = []
        self.mark_guard: list[tuple[str, list[int], int]] = []
        self.irq_xz: list[tuple[int, str, str]] = []
        self.pool_task = None
        self.pool_ext = None
        self.pool_fed = 0
        self.pool_feed_ps: int | None = None
        self.pool_feed_err: str | None = None
        dtcm = self._stage_dtcm()
        if self.slverr:
            top = cocotb.top
            top.ext_port_rsp_bresp_i.value = RESP_SLVERR
            top.ext_port_rsp_rresp_i.value = sum(
                RESP_SLVERR << (2 * k) for k in range(EXT_RRESP_SLOTS)
            )
        self.taps = start_taps(
            "PR-OUT",
            "PR-OUT-RSP",
            "PR-EXT",
            "PR-EXT-RSP",
            "PR-SMC",
            "PR-ROM",
            "PR-DMACSR",
            "PR-DMA-RAW",
        )
        # CHK-DMA-AXPROT and CHK-DMA-ALIAS: the AxPROT and address the DMA
        # master drives, before its local alias remap.
        self.dma_raw = self.taps["PR-DMA-RAW"]
        # The DMA master request and B response after the alias remap.
        self.dma_tap = SepDmaTap().start()
        mons = [
            cocotb.start_soon(self._console()),
            cocotb.start_soon(self._sram_writes()),
            cocotb.start_soon(self._irq_edges()),
            cocotb.start_soon(self._dma_resp_user()),
        ]
        close_graded_window(self.logger)
        set_dma_smc_cpu_pass(False, self.logger)
        set_dma_ep_pass(False, self.logger)
        # The firmware brings the entropy stack up for the pool leg; the ring
        # oscillators take their raw noise from this driver (+esrc_noise_force).
        noise = self.start_esrc_noise_driver()
        try:
            await self.boot_firmware(
                self.sb,
                _ITCM_HEX,
                dtcm,
                rst_vec=_ICCM_BASE >> 1,
                max_run_cycles=_MAX_RUN_CYCLES,
                no_boot_cycles=_NO_BOOT_CYCLES,
                after_bring_up_hook=None if self.slverr else self._reply_data_on,
            )
        finally:
            # The window, the noise driver, the monitors and the taps close on
            # every exit.
            close_graded_window(self.logger)
            await noise.stop()
            for m in mons:
                m.cancel()
            if self.pool_task is not None and not self.pool_task.done():
                self.pool_task.cancel()
            if self.pool_ext is not None:
                try:
                    await self.pool_ext.stop()
                except AssertionError as exc:
                    self.pool_feed_err = self.pool_feed_err or str(exc)
            await stop_taps(self.taps)
            await self.dma_tap.stop()
        assert self.sb.fw_done and self.sb.fw_pass, "firmware did not complete with PASS"
        on = self.rd(cocotb.top.ext_port_rsp_on_o)
        if on != int(self.slverr):
            msg = (
                f"CTRL-MISSING EXT-RSP: ext_port_rsp_on_o={on}, expected {int(self.slverr)}; "
                "the _slverr entry needs +sep_ext_port_responder and the other entry must not set it"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-DMA-EXT-RSP LOG on=%d entry=%s", on, "slverr" if self.slverr else "main"
        )
        assert not self.irq_xz, (
            "CHK-DMA-IRQ FAIL: X/Z on the DMA done or error interrupt out of reset "
            f"(time_ps, done, error): {self.irq_xz[:4]}"
        )
        # CHK-DMA-AXPROT: every raw DMA read and write carries the stated AxPROT.
        for ch in ("ar", "aw"):
            check_axprot(self.logger, "CHK-DMA-AXPROT", self.dma_raw, "dma", ch, AXPROT_DMA)

        _, prm, _ = self._one("PARAMS")
        keys = ("seed", "order", "form", "smu", "smc_off", "smc_base", "irq_done", "irq_err")
        for k in keys + ("stee_idx", "filt_idx", "legs", "ext_len"):
            assert prm[k] == self.ep.p[k], (
                f"firmware ran {k}=0x{prm[k]:x}, patched 0x{self.ep.p[k]:x}"
            )
        self._guard_marks()
        if self.slverr:
            self._chk_ext(RESP_SLVERR, "SLVERR")
            self._info_beats_after_err()
            return
        self._chk_pairs()
        self._chk_alias()
        self._chk_remap()
        self._chk_user()
        self._chk_ep_reg()
        self._chk_ep_filt()
        self._chk_smc()
        self._chk_notconn()
        self._chk_filt_wr()
        self._info_dma_resp_user()
        await self._release_labels()
