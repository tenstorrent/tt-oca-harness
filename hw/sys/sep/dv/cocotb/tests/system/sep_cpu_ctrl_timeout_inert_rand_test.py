# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The SEP_CPU_CTRL timeout registers hold a written 1, and a real stall raises nothing.

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense``.

Contract (``hw/sys/sep/regs/gen/adoc/blocks/sep_cpu_ctrl.adoc``,
``TIMEOUT_INTERRUPT``, ``TIMEOUT_ENABLE``, ``TIMEOUT_COUNT_*``;
``hw/sys/sep/doc/fabric.adoc``, System Interface initiator, Fabric Topology;
``hw/sys/sep/doc/cpu.adoc``, Dual Scratch Register Banks;
``hw/sys/sep/regs/gen/adoc/blocks/sep_scratch.adoc``, ``SCRATCH``;
``hw/ip/axi_lite_mailbox_unit/regs/gen/adoc/axil_mailbox.adoc``, ``WIRQT``;
``hw/sys/sep/doc/entropy_pool.adoc``, "Access Policy";
``vendor/lowRISC/opentitan/overlay/regs/secure_dma/regs/gen/adoc/secure_dma.adoc``,
``STATUS``): the timeout block is reserved and not implemented.
``TIMEOUT_INTERRUPT`` (R, reset 0) reads 0. ``TIMEOUT_ENABLE`` and each
``TIMEOUT_COUNT_*`` register have one RW bit 0 (reset 0) that holds a written
1. A stall of a block path beyond its armed count sets no ``TIMEOUT_INTERRUPT``
bit, raises no PIC source and aborts no access. The stall legs do not access
``TIMEOUT_CLEAR`` and ``TIMEOUT_MODE``; the register-interface legs below
store to them.

Stall legs, in the drawn block order:

* system input (``SCRATCH[0]`` of the cold bank) and inbound mailbox
  (``WIRQT`` of the inbound port of mailbox 0): the SMN master (``m_axi``)
  holds RREADY, then BREADY, low;
* outbound mailbox (``WIRQT`` of the outbound port of mailbox 0) and the
  entropy pool ``STATUS`` (64-bit read; a write answers SLVERR): the CPU-LSU
  master (``s_axi``) holds RREADY, then BREADY, low;
* outbound filter (an SMU window word), alias remap (a remapped page) and DMA
  (a one-word copy from the SMU window word): the error inject
  ``smn_outbound_resp_hold_i`` of the outbound responder
  (``tb/sep_outbound_mbx.sv``) holds the response; the request reaches
  ``smn_outbound_axi_req_o`` (tap ``PR-OUT``).

During each hold the master that does not hold reads ``TIMEOUT_INTERRUPT``
back to back (the SMN master through an inbound filter entry). The spec does
not state that a read completes while the other response is held, so a hold in
which no read completes prints ``INFO-TO-INERT ... status=not_sampled``. Each
read that completes in the hold is a sample: it must answer OKAY with
``TIMEOUT_INTERRUPT`` 0, and any other response fails CHK-TO-INERT. The vector
(``sep_internal_interrupts_probe_o``) is sampled on every clock of the hold,
with at least one sample per held clock. On each sample and after release the
sources with a stated idle level equal the baseline, and the watchdog alert, KM
mailbox, entropy source and entropy pool pointer fault sources (13, 15, 16, 39)
equal their value read before the stall. The entropy pool low and fill stall
sources (37, 38) move on their own while the EDN fills the pool
(``hw/sys/sep/doc/entropy_pool.adoc``, lines 25-28); their values before,
during and after each stall print on ``INFO-TO-VEC-SELF`` and are not graded.
The same watch samples ``timeout_interrupt_probe_o``, the read source of
``TIMEOUT_INTERRUPT`` (the field has no storage), and every sample must be 0.

Register direction leg, after the stall legs (``sep_cpu_ctrl.rdl``
``TIMEOUT_INTERRUPT`` sw=r, ``TIMEOUT_COUNT`` and ``TIMEOUT_ENABLE`` sw=rw,
``TIMEOUT_CLEAR`` and ``TIMEOUT_MODE`` sw=w; ``doc/trm/src/register-field-access.adoc``,
base access tokens): the CPU-LSU master makes 64-bit accesses. It writes 1 to
``TIMEOUT_INTERRUPT`` and reads it (reads 0). For each of ``TIMEOUT_COUNT_DMA``,
``TIMEOUT_COUNT_SYS_IN`` and ``TIMEOUT_ENABLE``: write 0, read (0), write 1, read
(1), so each sw=rw register gets two writes and two reads and ends armed. It
writes 1 to ``TIMEOUT_CLEAR`` and ``TIMEOUT_MODE`` and reads each. Each read of
an sw=r or sw=rw register answers OKAY. Each write to an sw=rw or sw=w register
answers OKAY: the field access states that software can write the field, the
access is the stated 64-bit access width, and ``doc/trm/src/memory_map.adoc``,
Decode Response Codes, makes SLVERR a refusal of the access. The response of the
write to ``TIMEOUT_INTERRUPT`` prints in ``INFO-TO-INT-WR``, and the response and
data of the sw=w register reads in ``INFO-TO-WO-RD``. ``CTRL-TO-INT-WR`` requires
that write's response to be other than DECERR: the same table makes DECERR mean
that no component owns the address, so the write did not reach ``sep_cpu_ctrl``.

Register-interface legs, after the stall legs (``doc/trm/src/memory_map.adoc``,
"Responses Inside a Window": a block decodes whole words as wide as its widest
register access; ``hw/sys/sep/doc/fabric.adoc``, Interconnect: write strobes
remain available on AXI4-Lite and become TL-UL byte masks):

* masked lanes (CPU-LSU master): two 4-byte stores to bits 63:32 of each
  writable ``sep_cpu_ctrl`` register whose fields sit in bits 31:0. The unstrobed
  low word carries the complement of the value read before, then all ones, and
  the register is read after each store. Both stores address the same 64-bit
  word as the register. AXI byte strobes and the RDL field access state that
  neither changes a field, and each answers OKAY. ``KM_WIPE_CTRL`` holds a 1
  across its stores. The sw=w registers (``TIMEOUT_CLEAR``, ``TIMEOUT_MODE`` and
  the two bus-error clears) read 0, so only their store responses are graded;
  their read responses print in ``INFO-LANE-WO``.
* held responses (SMN master, through three more inbound filter entries): four
  writes, then four reads, to ``SEP_SW_DEBUG``, ``SEP_NMI_VEC``,
  ``EXT_TRNG_SRC_SEL`` and ``SMU_REGION_SIZE``, and to four warm-bank
  ``SCRATCH`` registers, are outstanding together while BREADY, then RREADY,
  is held low. The four values of a block differ pairwise within the register
  fields. Each access completes OKAY after the release, each read returns the
  value its write stored, and each register reads its value from before the leg after a restore write.
* clear pairs (SMN master, through two more inbound filter entries): a CPU-LSU
  read of an unmapped Secure DMA register offset answers SLVERR and latches
  ``DMA_BUS_ERR_STATUS.reg_path_err`` (it reads 0 before). Then two single-beat
  4-byte writes with every field bit 1, AXI IDs 0 and 1, are issued back to
  back to each singlepulse clear register
  (``TIMEOUT_CLEAR``, ``DMA_BUS_ERR_CLEAR``, ``PERIPH_BUS_ERR_CLEAR``). Each
  answers OKAY, and ``DMA_BUS_ERR_STATUS`` then reads 0. The clock of each AW
  handshake and ``PERIPH_BUS_ERR_STATUS`` print in ``INFO-CLEAR-PAIR``.
* reference counter carry (SMN master through one more inbound filter entry for
  the load, CPU-LSU master for the reads): ``REFERENCE_COUNTER`` loaded just
  below 2^48 with one 64-bit write, then polled until it reads at or above the
  load (``doc/programmer/src/sep-smc-common.adoc``, Reference Counter), counts
  across bit 48.
* slot pipes (SMN master, through two more inbound filter entries that admit the
  remap page and the filter pages; ``hw/sys/sep/doc/fabric.adoc``, System
  Interface initiator; AXI4 channel independence): for each of the 96 slots
  (16 alias remap, 16 AP and 16 STEE output remap, 32 outbound and 16 inbound
  filter entries), one 64-bit register of the slot is read (V0), then written
  with P and read back. P differs from V0 in a field that does nothing in the slot's state (the alias region start or
  the output remap offset with the region valid bit clear, the filter start
  address with the entry disabled); P is V0 on a slot that is live. On inbound
  filter entries 14 and 15 the CPU-LSU master then reads bits 31:0 of the
  register and writes them back, and the SMN master reads P
  (``INFO-SLOT-PROT``). With BREADY held low, eight 4-byte filler writes to
  the warm-bank ``SCRATCH`` registers (each writes the value read before) and a
  write of P to the slot register leave the master, then a read of the slot
  register completes while no B has been taken. On every slot but the inbound
  filter entries, whose outer demux passes one write at a time, two writes of
  P are issued back to back with a read of the register 0 to 5 clocks after
  the first, once for each offset. Every write answers OKAY and every read
  answers OKAY with P, a single value whatever the order, because every write
  in these steps stores P. Then V0 is written and read back.

Randomization (``SepSeededRng`` from the run seed): the order of the nine
arming writes, the order of the stalled blocks, and the order of the six read
offsets of each slot (each attempt prints its offset in ``INFO-SLOT-AWHELD``).
The hold length, the addresses and the write data are fixed.

Checkers:
  CHK-ARMED       the six counts not written by the open tests read 0x1.
  CHK-STALL-REAL  the stalled access gets no response during the hold and one
                  after release (one line per block and direction).
  CHK-TO-INERT    TIMEOUT_INTERRUPT 0x0 in every in-hold sample, on every
                  clock of the hold (tap) and after release, the vector on
                  every clock of the hold and after release equal to the
                  baseline on the sources with a stated idle level and to the
                  read before the stall on sources 13, 15, 16 and 39, and the
                  stated response of the stalled access. Sources 37 and 38
                  print on INFO-TO-VEC-SELF.
  CHK-TO-INT-RO   after a 64-bit write of 1, a 64-bit read of TIMEOUT_INTERRUPT
                  answers OKAY with the field 0.
  CHK-TO-REG-DIR  each sw=rw timeout register reads (OKAY) 0 after a 64-bit
                  write of 0 and 1 after a 64-bit write of 1.
  CHK-TO-REG-WR   each 64-bit write of the register direction leg to an sw=rw
                  or sw=w timeout register answers OKAY.
  CHK-CPU-CTRL-MASKED-LANE  each masked-lane store answers OKAY, and bits
                  31:0 of each register with readable fields read after each
                  store as before the stores.
  CHK-CSR-HELD    each held write and read answers OKAY after the release and
                  each read returns the written value, and each register reads
                  its value from before the leg after the restore write.
  CHK-CLEAR-PAIR  DMA_BUS_ERR_STATUS reads 0, the unmapped DMA read answers
                  SLVERR and latches reg_path_err alone, each write of a clear pair answers OKAY,
                  and DMA_BUS_ERR_STATUS reads 0 after the pairs. The pair is
                  graded on its combined effect: one lost write of a pair is
                  not seen.
  CHK-REFCNT-CARRY  a read after the load reaches the load, and a later read
                  is at or above 2^48 and within 2^20 of the load.
  CHK-SLOT-PIPE-EXT  every slot-pipe write and read answers OKAY, each slot
                  register reads P after P is written, every later read before
                  the restore returns P, the register reads V0 after the
                  restore, and the CPU-LSU read of inbound filter entries 14
                  and 15 returns bits 31:0 of P.
  CTRL-ARMED       reset reads and the three registers the open tests write.
  CTRL-VEC-LIVE    a mailbox push raises vector bit 0 and its release drops it.
  CTRL-LANE-FILL   each masked-lane store left the master as one W beat,
                   WSTRB 0xF0, with bits 31:0 equal to that store's fill.
  CTRL-CSR-HELD    four AW, four W and four AR handshakes on the SMN master
                   within 32 clocks while the response channel was held, with
                   no B or R taken. This is a stimulus requirement; no spec
                   states the depth.
  CTRL-SLOT-FILL   nine AW, nine W and one AR handshake on the SMN master
                   with no B taken while BREADY was held, for each slot. The
                   read response is collected after the release: the slot
                   register block answers in request order, so its R follows
                   the held B. This is a stimulus requirement.

Negative controls (off by default, never in a testlist):
``+sep_neg_to_int_ro=addr`` aims the TIMEOUT_INTERRUPT read at
TIMEOUT_COUNT_DMA, which holds 1, so CHK-TO-INT-RO fails;
``+sep_neg_to_reg_dir=skip0`` omits the writes of 0, so each sw=rw register
still reads 1 and CHK-TO-REG-DIR fails;
``+sep_neg_to_reg_wr=past`` aims the TIMEOUT_MODE write at the first byte past
the last ``sep_cpu_ctrl`` register, which answers SLVERR (``doc/trm/src/memory_map.adoc``,
"Responses Inside a Window"), so CHK-TO-REG-WR fails.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import (
    ClockCycles,
    NextTimeStep,
    ReadOnly,
    RisingEdge,
    SimTimeoutError,
    with_timeout,
)
from env.sep_axi_agent import SepAxiOp
from env.sep_axi_chan_mon import SepAxiChanMon, SepAxiReadyHold
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_field_compare import field_compare
from env.sep_filter_model import FilterEntry
from env.sep_mbox_golden import IRQ_WTIRQ
from env.sep_pic_map import VEC_GRADED, VEC_IDLE_MASK, VEC_SELF_MOVING, idle_unstated_line
from env.sep_seeded_rng import SepSeededRng
from env.sep_w_lane_fill import SepWLaneFill
from sep_base_test import sep_base_test
from sep_reg_meta import (
    INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0,
    SEP_CPU_CTRL,
    SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0,
    RegBlock,
    sym,
)
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_dma_ops import _D, ST_BUSY, ST_DONE, ST_ERROR, SepDmaOps
from seq_lib.sep_fabric_csr_bank_seq import (
    ALIAS_ATTRS,
    ALIAS_BASE,
    ALIAS_END,
    ALIAS_REGIONS,
    ALIAS_START,
    ALIAS_STRIDE,
    AP_BASE,
    F_ENTRY_ENABLED,
    FILTER_CONFIG,
    FILTER_START_ADDR,
    FILTER_STRIDE,
    INFILT_BASE,
    INFILT_ENTRIES,
    OUTFILT_BASE,
    OUTFILT_ENTRIES,
    OUTFILT_STRIDE,
    REMAP_ATTRS,
    REMAP_OFFSET_MASK,
    REMAP_REGIONS,
    REMAP_STRIDE,
    STEE_BASE,
)
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank
from seq_lib.sep_irq_aggregator_seq import dma_reg_unmapped_addr
from seq_lib.sep_mailbox_iface_seq import SepMbox
from seq_lib.sep_mbox_port_ops import REG_OFFSETS, port_base

TEST = "sep_cpu_ctrl_timeout_inert_rand_test"
RESP_OKAY, RESP_SLVERR, RESP_DECERR = 0, 2, 3
RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}

COUNTS_NEW = (
    "TIMEOUT_COUNT_MAILBOX_INBOUND",
    "TIMEOUT_COUNT_MAILBOX_OUTBOUND",
    "TIMEOUT_COUNT_ENTROPY_WRITE",
    "TIMEOUT_COUNT_ENTROPY_READ",
    "TIMEOUT_COUNT_FILTER_OUT",
    "TIMEOUT_COUNT_ALIAS_REMAP",
)
ARM_OPEN = ("TIMEOUT_ENABLE", "TIMEOUT_COUNT_DMA", "TIMEOUT_COUNT_SYS_IN")
ARM_REGS = COUNTS_NEW + ARM_OPEN
TO_INT = SEP_CPU_CTRL.addr("TIMEOUT_INTERRUPT")
TO_INT_FIELD = SEP_CPU_CTRL.field_mask("TIMEOUT_INTERRUPT", "reserved")
ARM_FIELD = {r: SEP_CPU_CTRL.field_mask(r, "reserved") for r in ARM_REGS}

_SCR = RegBlock("SEP_SCRATCH_WRAP_SCRATCH_COLD")
SCRATCH0 = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_BASE_ADDR")
SCRATCH_FIELD = _SCR.field_mask("SCRATCH_0_", "data") & 0xFFFF_FFFF
POOL_STATUS = sym("ENTROPY_POOL_STATUS_REG_ADDR")
_POOL = RegBlock("SEP_ENTROPY_POOL")
POOL_LEVEL_MASK = _POOL.field_mask("STATUS", "fifo_level")
POOL_LEVEL_LSB = _POOL.field_lsb("STATUS", "fifo_level")

SMU_BASE = SEP_CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR")
SMU_WORD = SMU_BASE + 0x0002_0000  # outbound filter leg and DMA source
ALIAS_SRC_PAGE = SMU_BASE + 0x0004_0000  # alias region (one page)
ALIAS_OFFSET = 1 << 32
ALIAS_ACCESS = ALIAS_SRC_PAGE + 0x100
ALIAS_TARGET = ALIAS_ACCESS + ALIAS_OFFSET
ALIAS_REGION = 0
OUT_PAIR_SMU = (4, 5)
OUT_PAIR_ALIAS = (6, 7)
_AM = SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0
ALIAS_OFFSET_FIELD = _AM.field_mask("REGION_REGION_ATTRS", "offset")
ALIAS_VALID_FIELD = _AM.field_mask("REGION_REGION_ATTRS", "valid")
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
DMA_DST = SRAM_BASE + 0x0003_0000
ASID_RESET = _D.reset32("ADDR_SPACE_ID")
IN_ENTRY = {
    "mbox0": 0,
    "scratch": 1,
    "to_int": 2,
    "held_cpu": 3,
    "held_warm": 4,
    "to_clear": 5,
    "bus_err": 6,
    "held_smu": 7,
    "refcnt": 8,
    "slot_remap": 9,
    "slot_filter": 10,
}

# Writable sep_cpu_ctrl registers whose fields all sit in bits 31:0. A 4-byte
# store to bits 63:32 strobes none of their field bytes.
LANE_REGS = (
    "CLOCK_GATE_CTRL",
    "PKA_CTRL",
    "TIMEOUT_COUNT_DMA",
    "TIMEOUT_COUNT_SYS_IN",
    "TIMEOUT_COUNT_MAILBOX_INBOUND",
    "TIMEOUT_COUNT_MAILBOX_OUTBOUND",
    "TIMEOUT_COUNT_ENTROPY_WRITE",
    "TIMEOUT_COUNT_ENTROPY_READ",
    "TIMEOUT_COUNT_FILTER_OUT",
    "TIMEOUT_COUNT_ALIAS_REMAP",
    "TIMEOUT_ENABLE",
    "TIMEOUT_CLEAR",
    "TIMEOUT_MODE",
    "SMU_REGION_SIZE",
    "SEP_SW_DEBUG",
    "SEP_NMI_VEC",
    "SEP_NMI_VEC_LOCK",
    "EXT_TRNG_SRC_SEL",
    "EXT_TRNG_SRC_SEL_LOCK",
    "KM_WIPE_CTRL",
    "DMA_BUS_ERR_CLEAR",
    "PERIPH_BUS_ERR_CLEAR",
)
# Registers whose fields are all sw=w and read 0 (sep_cpu_ctrl.rdl).
LANE_WRITE_ONLY = ("TIMEOUT_CLEAR", "TIMEOUT_MODE", "DMA_BUS_ERR_CLEAR", "PERIPH_BUS_ERR_CLEAR")
HI32_WSTRB = 0xF0
LANE_FILL = 0xFFFF_FFFF
HELD_IDS = (0, 1, 2, 3)
HELD_CPU = ("SEP_SW_DEBUG", "SEP_NMI_VEC", "EXT_TRNG_SRC_SEL", "SMU_REGION_SIZE")
_WARM = RegBlock("SEP_SCRATCH_WRAP_SCRATCH_WARM")
HELD_WARM = tuple(f"SCRATCH_{i}_" for i in range(len(HELD_IDS)))
HELD_SETTLE = 32
# The four values of a block differ pairwise once masked to the register fields.
HELD_PATTERN = tuple(((i + 1) * 0x1357_9BDF) & 0xFFFF_FFFF for i in range(len(HELD_IDS)))
REFCNT = SEP_CPU_CTRL.addr("REFERENCE_COUNTER")
REFCNT_CARRY = 1 << 48
REFCNT_LOAD = REFCNT_CARRY - 0x100
REFCNT_SLACK = 1 << 20
REFCNT_POLLS = 4096
REFCNT_TEAR_TRIES = 8
EV_TIMEOUT_NS = 10_000
# singlepulse clear registers.
PULSE_REGS = ("TIMEOUT_CLEAR", "DMA_BUS_ERR_CLEAR", "PERIPH_BUS_ERR_CLEAR")
PULSE_IDS = (0, 1)
DMA_ERR_STATUS = SEP_CPU_CTRL.addr("DMA_BUS_ERR_STATUS")
DMA_REG_PATH = SEP_CPU_CTRL.field_mask("DMA_BUS_ERR_STATUS", "reg_path_err")
# Remap and filter slots: one 64-bit register per slot, the register that holds
# the slot's live state, that state's mask, and the field the leg writes P into.
_REMAP_VALID = RegBlock("SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0_").field_mask(
    "REGION_REGION_ATTRS", "valid"
)
_FILTER_START = INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.mask("START_ADDR")
SLOT_BANKS = (
    # kind, count, base, stride, register, state register, state mask, P field
    (
        "alias",
        ALIAS_REGIONS,
        ALIAS_BASE,
        ALIAS_STRIDE,
        ALIAS_START,
        ALIAS_ATTRS,
        _AM.field_mask("REGION_REGION_ATTRS", "valid"),
        _AM.field_mask("REGION_REGION_START", "start_addr"),
    ),
    (
        "ap",
        REMAP_REGIONS,
        AP_BASE,
        REMAP_STRIDE,
        REMAP_ATTRS,
        REMAP_ATTRS,
        _REMAP_VALID,
        REMAP_OFFSET_MASK,
    ),
    (
        "stee",
        REMAP_REGIONS,
        STEE_BASE,
        REMAP_STRIDE,
        REMAP_ATTRS,
        REMAP_ATTRS,
        _REMAP_VALID,
        REMAP_OFFSET_MASK,
    ),
    (
        "outfilt",
        OUTFILT_ENTRIES,
        OUTFILT_BASE,
        OUTFILT_STRIDE,
        FILTER_START_ADDR,
        FILTER_CONFIG,
        F_ENTRY_ENABLED,
        _FILTER_START,
    ),
    (
        "infilt",
        INFILT_ENTRIES,
        INFILT_BASE,
        FILTER_STRIDE,
        FILTER_START_ADDR,
        FILTER_CONFIG,
        F_ENTRY_ENABLED,
        _FILTER_START,
    ),
)
SLOT_REMAP_SPAN = (ALIAS_BASE, STEE_BASE + REMAP_REGIONS * REMAP_STRIDE - 1)
SLOT_FILTER_SPAN = (OUTFILT_BASE, INFILT_BASE + INFILT_ENTRIES * FILTER_STRIDE - 1)
SLOT_PROT_SLOTS = (14, 15)  # inbound filter slots that get a CPU-LSU access first
# The B return path from the system CSR to the SMN master holds 8 responses, so
# eight filler writes with BREADY held leave the next write's B in the slot.
SLOT_FILL = 8
SLOT_AR_OFFSETS = 6
SLOT_PATTERN = 0x9E37_79B9_7F4A_7C15

BLOCKS = (
    "sys_in",
    "mailbox_inbound",
    "mailbox_outbound",
    "entropy_read",
    "entropy_write",
    "filter_out",
    "alias_remap",
    "dma",
)
HOLD = 400  # clocks a response is held
VALID_BOUND = 2_000  # clocks to wait for the held response VALID
REQ_BOUND = 2_000  # clocks to wait for the request at the outbound port
RELEASE_BOUND = 2_000  # clocks to wait for the response after release
QUIET = 64
DONE_POLL = 400
# Register direction leg (sep_cpu_ctrl.rdl field access).
DIR_RW = ("TIMEOUT_COUNT_DMA", "TIMEOUT_COUNT_SYS_IN", "TIMEOUT_ENABLE")
DIR_WO = ("TIMEOUT_CLEAR", "TIMEOUT_MODE")
NEG_INT_RO = "sep_neg_to_int_ro"
NEG_REG_DIR = "sep_neg_to_reg_dir"
NEG_REG_WR = "sep_neg_to_reg_wr"
# Vector bits a stall window grades. VEC_GRADED: equal to the run baseline.
# VEC_HELD: the other sources with no stated idle level (13, 15, 16, 39): equal
# to the value read before the window. VEC_SELF: the entropy pool low and fill
# stall sources, which move on their own while the EDN fills the pool; logged
# per window on INFO-TO-VEC-SELF.
VEC_SELF = VEC_SELF_MOVING
VEC_HELD = VEC_IDLE_MASK & ~VEC_SELF
VEC_KNOWN = VEC_GRADED | VEC_HELD
# The first byte past the last sep_cpu_ctrl register (SEP_VERSION_ID, 64 bits).
CC_PAST_END = SEP_CPU_CTRL.addr("SEP_VERSION_ID") + 8


def _neg_plusarg(name: str, allowed: tuple[str, ...]) -> str | None:
    """Value of negative-control plusarg ``name``; a value outside ``allowed`` is an error."""
    v = cocotb.plusargs.get(name)
    if v is not None and v not in allowed:
        raise ValueError(f"+{name}={v} is not one of {','.join(allowed)}")
    return v


class _Cfg:
    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.arm_order = list(ARM_REGS)
        rng.shuffle(self.arm_order)
        self.block_order = list(BLOCKS)
        rng.shuffle(self.block_order)
        self.slot_k: dict[tuple[str, int], list[int]] = {}
        for kind, n, *_ in SLOT_BANKS:
            if kind == "infilt":
                continue
            for i in range(n):
                ks = list(range(SLOT_AR_OFFSETS))
                rng.shuffle(ks)
                self.slot_k[(kind, i)] = ks

    def draw_lines(self) -> list[str]:
        return [
            "arm_order=" + ",".join(self.arm_order),
            "block_order=" + ",".join(self.block_order),
        ]


class _AliasReg(SepAxiRegDriver):
    _DRIVER_TAG = "ALIASREG"

    async def program(self) -> None:
        base = ALIAS_BASE + ALIAS_REGION * (
            sym("SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_1__REG_MAP_BASE_ADDR")
            - sym("SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0__REG_MAP_BASE_ADDR")
        )
        attrs = (ALIAS_OFFSET & ALIAS_OFFSET_FIELD) | ALIAS_VALID_FIELD
        for off, v in (
            (ALIAS_START, ALIAS_SRC_PAGE),
            (ALIAS_END, ALIAS_SRC_PAGE + 0x1000),
            (ALIAS_ATTRS, attrs),
        ):
            await self._wr(base + off, v & 0xFFFF_FFFF)
            await self._wr(base + off + 4, v >> 32)
        got = await self._rd(base + ALIAS_ATTRS) | (await self._rd(base + ALIAS_ATTRS + 4) << 32)
        fc = field_compare(got, attrs, ALIAS_OFFSET_FIELD | ALIAS_VALID_FIELD)
        if not fc.ok:
            raise AssertionError(f"CTRL-ALIAS-READBACK FAIL: region={ALIAS_REGION} {fc.fields()}")
        self.log.info("CTRL-ALIAS-READBACK LOG: region=%d %s", ALIAS_REGION, fc.fields())


class _VecWatch:
    """Samples the vector and the TIMEOUT_INTERRUPT tap on every clock of a hold.

    Each sample is taken in the ReadOnly phase of a ``clk_i`` rising edge.
    ``stop`` takes one last sample at the next rising edge, with the hold still
    in place, and returns after that time step, so the caller can drive the
    release. It returns the sample count, the first vector sample whose
    ``VEC_GRADED`` bits differ from the baseline or whose ``VEC_HELD`` bits
    differ from ``before`` (the read before the window), or that reads X/Z on
    either, and the first sample of ``timeout_interrupt_probe_o`` (the read
    source of ``TIMEOUT_INTERRUPT``) that is not 0, so a one-clock pulse between
    end-point snapshots or between two bus reads fails. ``self_first_change``
    records the first sample whose ``VEC_SELF`` bits differ from
    ``before_self``, for the log.
    """

    def __init__(self, base: int, before: int, before_self: int) -> None:
        self.base = base
        self.held = before & VEC_HELD
        self.before_self = before_self
        self.self_first_change: tuple[int, int] | None = None
        self.samples = 0
        self.first_bad: tuple[int, str] | None = None
        self.to_first_bad: tuple[int, str] | None = None
        self._on = True
        self._task = cocotb.start_soon(self._loop())

    async def _loop(self) -> None:
        sig = cocotb.top.sep_internal_interrupts_probe_o
        to_tap = cocotb.top.timeout_interrupt_probe_o
        while True:
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            self.samples += 1
            try:
                t = sep_base_test.rd_known(to_tap, 1) & 1
            except Exception as exc:  # noqa: BLE001 - an X/Z sample is a deviation
                t = None
                if self.to_first_bad is None:
                    self.to_first_bad = (self.samples, f"unknown:{exc}")
            if t and self.to_first_bad is None:
                self.to_first_bad = (self.samples, f"0x{t:x}")
            try:
                v = sep_base_test.rd_known(sig, VEC_KNOWN)
            except Exception as exc:  # noqa: BLE001 - an X/Z sample is a deviation
                if self.first_bad is None:
                    self.first_bad = (self.samples, f"unknown:{exc}")
                v = self.base | self.held
            ok = (v & VEC_GRADED) == self.base and (v & VEC_HELD) == self.held
            if not ok and self.first_bad is None:
                self.first_bad = (self.samples, f"0x{v:011x}")
            sv = sep_base_test.rd(sig, VEC_SELF, allow_unknown=True)
            if sv != self.before_self and self.self_first_change is None:
                self.self_first_change = (self.samples, sv)
            if not self._on:
                return

    async def stop(self) -> "_VecWatch":
        self._on = False
        await self._task
        # The last sample leaves this coroutine in ReadOnly; a write is legal
        # again from the next time step.
        await NextTimeStep()
        return self


@pyuvm.test()
class sep_cpu_ctrl_timeout_inert_rand_test(sep_base_test):
    """Timeout registers hold a written 1; real stalls of every block path raise nothing."""

    required_evidence = (
        "CHK-ARMED",
        "CHK-STALL-REAL",
        "CHK-TO-INERT",
        "CHK-TO-INT-RO",
        "CHK-TO-REG-DIR",
        "CHK-TO-REG-WR",
        "CHK-CPU-CTRL-MASKED-LANE",
        "CHK-CSR-HELD",
        "CHK-REFCNT-CARRY",
        "CHK-CLEAR-PAIR",
        "CHK-SLOT-PIPE-EXT",
    )

    # ---- log helpers -----------------------------------------------------------
    def _pass(self, chk: str, line: str) -> None:
        self.logger.info("%s PASS seed=%d %s", chk, self.c.seed, line)
        self.n_checks += 1
        self.counts[chk] = self.counts.get(chk, 0) + 1

    def _fail(self, chk: str, line: str) -> None:
        msg = f"{chk} FAIL seed={self.c.seed} {line}"
        self.logger.error(msg)
        raise AssertionError(msg)

    def _ctl_fail(self, name: str, line: str) -> None:
        msg = f"{name} FAIL seed={self.c.seed} {line}"
        self.logger.error(msg)
        raise AssertionError(msg)

    # ---- accesses ----------------------------------------------------------------
    def _seq(self, op: SepAxiOp, addr: int, data: int = 0, *, size: int = 2, ext: bool = False):
        nbytes = 1 << size
        kw = {"op": op, "addr": addr, "length": nbytes, "size": size}
        if op is SepAxiOp.READ:
            kw["allow_ungraded_read_resp"] = True
        else:
            kw["wdata"] = data & ((1 << (8 * nbytes)) - 1)
            kw["allow_unverified_write_resp"] = True
        if ext:
            kw["prot"] = 0
            kw["user"] = 0
        return SepAxiAccessSeq("to_acc", **kw)

    async def _run(self, seq, ext: bool):
        if ext:
            await self.start_ext_seq(seq)
        else:
            await self.start_seq(seq)
        return seq

    async def _lsu_rd(self, addr: int) -> int:
        s = await self._run(self._seq(SepAxiOp.READ, addr), False)
        if s.resp_code != RESP_OKAY:
            raise AssertionError(f"CPU-LSU read 0x{addr:08x} answered {s.resp_code}")
        return s.rdata & 0xFFFF_FFFF

    async def _lsu_wr(self, addr: int, v: int) -> None:
        s = await self._run(self._seq(SepAxiOp.WRITE, addr, v), False)
        if s.resp_code != RESP_OKAY:
            raise AssertionError(f"CPU-LSU write 0x{addr:08x} answered {s.resp_code}")

    async def _ext_acc(self, op: SepAxiOp, addr: int, v: int = 0) -> tuple[int, int]:
        s = await self._run(self._seq(op, addr, v, ext=True), True)
        return s.resp_code, s.rdata & 0xFFFF_FFFF

    async def _vec(self) -> int:
        """The ``VEC_KNOWN`` bits of the vector; an X/Z on one of them raises."""
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        v = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, VEC_KNOWN)
        await NextTimeStep()
        return v

    async def _vec_self(self) -> int:
        """The ``VEC_SELF`` bits of the vector, X/Z read as 0 (log only)."""
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        v = self.rd(cocotb.top.sep_internal_interrupts_probe_o, VEC_SELF, allow_unknown=True)
        await NextTimeStep()
        return v

    async def _vec_before(self) -> tuple[int, int]:
        """The ``VEC_KNOWN`` and ``VEC_SELF`` bits read before a stall starts."""
        return await self._vec(), await self._vec_self()

    # ---- set-up --------------------------------------------------------------------
    async def _program_inbound(self) -> None:
        mb = port_base(0, "in")
        for key, lo, hi in (
            ("mbox0", mb, mb + 0x7FF),
            ("scratch", SCRATCH0, SCRATCH0 + 7),
            ("to_int", TO_INT, TO_INT + 7),
            (
                "held_cpu",
                SEP_CPU_CTRL.addr("SEP_SW_DEBUG"),
                SEP_CPU_CTRL.addr("EXT_TRNG_SRC_SEL") + 7,
            ),
            (
                "held_smu",
                SEP_CPU_CTRL.addr("SMU_REGION_SIZE"),
                SEP_CPU_CTRL.addr("SMU_REGION_SIZE") + 7,
            ),
            ("held_warm", _WARM.addr(HELD_WARM[0]), _WARM.addr(HELD_WARM[-1]) + 7),
            ("refcnt", REFCNT, REFCNT + 7),
            ("slot_remap", *SLOT_REMAP_SPAN),
            ("slot_filter", *SLOT_FILTER_SPAN),
            (
                "to_clear",
                SEP_CPU_CTRL.addr("TIMEOUT_CLEAR"),
                SEP_CPU_CTRL.addr("TIMEOUT_CLEAR") + 7,
            ),
            (
                "bus_err",
                SEP_CPU_CTRL.addr("DMA_BUS_ERR_STATUS"),
                SEP_CPU_CTRL.addr("PERIPH_BUS_ERR_CLEAR") + 7,
            ),
        ):
            await self.ibank.program(
                IN_ENTRY[key],
                FilterEntry(
                    start=lo,
                    end=hi,
                    enabled=True,
                    read_allowed=True,
                    write_allowed=True,
                    allow_ns=False,
                    src_id=0,
                ),
            )

    async def _program_outbound(self) -> None:
        for pair, word in ((OUT_PAIR_SMU, SMU_WORD), (OUT_PAIR_ALIAS, ALIAS_TARGET)):
            for idx, ns in zip(pair, (False, True)):
                await self.obank.program(
                    idx,
                    FilterEntry(
                        start=word,
                        end=word + 7,
                        enabled=True,
                        read_allowed=True,
                        write_allowed=True,
                        allow_ns=ns,
                        src_id=0,
                    ),
                )
        await _AliasReg(self).program()
        await self.dma.program_range(0x0, 0xFFFF_FFFF, valid=True)
        await self.dma.wr(_D.addr("ADDR_SPACE_ID"), ASID_RESET)

    async def _reset_reads(self) -> None:
        vals = {}
        for r in ("TIMEOUT_INTERRUPT",) + ARM_REGS:
            vals[r] = await self._lsu_rd(SEP_CPU_CTRL.addr(r))
        scr = await self._lsu_rd(SCRATCH0)
        bad = [r for r, v in vals.items() if v & SEP_CPU_CTRL.field_mask(r, "reserved")]
        if scr & SCRATCH_FIELD:
            bad.append("SCRATCH0")
        line = f"reset_regs={len(vals)} base=0x0 scratch0=0x{scr:x} " + " ".join(
            f"{r}=0x{v:x}" for r, v in vals.items()
        )
        if bad:
            self._ctl_fail("CTRL-ARMED", line + f" bad={','.join(bad)}")
        self.logger.info("CTRL-ARMED LOG seed=%d %s", self.c.seed, line)
        self.reset_vals = vals

    async def _arm(self) -> None:
        for r in self.c.arm_order:
            await self._lsu_wr(SEP_CPU_CTRL.addr(r), 0x1)
        got = {}
        for r in self.c.arm_order:
            got[r] = await self._lsu_rd(SEP_CPU_CTRL.addr(r))
        fcs = {r: field_compare(got[r], 1, ARM_FIELD[r]) for r in ARM_REGS}
        new_ok = all(fcs[r].ok for r in COUNTS_NEW)
        base_ok = all(not self.reset_vals[r] & ARM_FIELD[r] for r in COUNTS_NEW)
        line = f"regs={len(COUNTS_NEW)} base=0x0 read=0x1 " + " ".join(
            f"{r}[{fcs[r].fields()}]" for r in COUNTS_NEW
        )
        if not new_ok or not base_ok:
            self._fail("CHK-ARMED", line)
        self._pass("CHK-ARMED", line)
        ctl = f"reset_regs=10 base=0x0 armed_regs={len(ARM_OPEN)} armed=0x1 " + " ".join(
            f"{r}=0x{got[r] & ARM_FIELD[r]:x}" for r in ARM_OPEN
        )
        if not all(fcs[r].ok for r in ARM_OPEN):
            self._ctl_fail("CTRL-ARMED", ctl)
        self.logger.info("CTRL-ARMED LOG seed=%d %s", self.c.seed, ctl)

    # ---- one stall ----------------------------------------------------------------------
    def _target(self, block: str) -> tuple[int, bool, int, int]:
        """(address, held on the SMN master, AxSIZE, expected write response)."""
        if block == "sys_in":
            return SCRATCH0, True, 2, RESP_OKAY
        if block == "mailbox_inbound":
            return port_base(0, "in") + self.wirqt_off, True, 2, RESP_OKAY
        if block == "mailbox_outbound":
            return port_base(0, "out") + self.wirqt_off, False, 2, RESP_OKAY
        if block in ("entropy_read", "entropy_write"):
            return POOL_STATUS, False, 3, RESP_SLVERR
        if block == "filter_out":
            return SMU_WORD, False, 2, RESP_OKAY
        if block == "alias_remap":
            return ALIAS_ACCESS, False, 2, RESP_OKAY
        raise KeyError(block)

    async def _during_read(self, ext: bool):
        """Back-to-back TIMEOUT_INTERRUPT reads from the master that does not hold.

        Returns (task, poll). ``poll["reads"]`` holds one
        ``(completed_in_hold, resp, value)`` per read; the loop stops issuing once
        ``poll["released"]`` is set, and the read in flight then completes late.
        """
        poll: dict = {"released": False, "reads": []}

        async def _loop() -> None:
            while not poll["released"]:
                seq = self._seq(SepAxiOp.READ, TO_INT, ext=ext)
                await self._run(seq, ext)
                poll["reads"].append((not poll["released"], seq.resp_code, seq.rdata & 0xFFFF_FFFF))

        return cocotb.start_soon(_loop()), poll

    def _hold_samples(self, block: str, d: str, poll: dict) -> list:
        """The reads that completed in the hold; logs OBS lines for the rest."""
        in_hold = [r for r in poll["reads"] if r[0]]
        if not in_hold:
            self.logger.info(
                "INFO-TO-INERT LOG seed=%d block=%s dir=%s sample=during_hold status=not_sampled",
                self.c.seed,
                block,
                d,
            )
        for _, resp, v in (r for r in poll["reads"] if not r[0]):
            self.logger.info(
                "INFO-TO-INERT LOG seed=%d block=%s dir=%s sample=after_release_late value=0x%x "
                "resp=%s",
                self.c.seed,
                block,
                d,
                v,
                RESP_NAME.get(resp, resp),
            )
        return in_hold

    async def _wait_task(self, task, bound: int) -> bool:
        for _ in range(bound):
            if task.done():
                return True
            await RisingEdge(cocotb.top.clk_i)
        return task.done()

    async def _after_release(
        self,
        block: str,
        d: str,
        in_hold: list,
        watch: _VecWatch,
        held: int,
        vec_hold: int,
        resp_txt: str,
        resp_ok: bool,
    ) -> None:
        """Grade CHK-TO-INERT.

        Every read that completed in the hold is a sample: it must answer OKAY
        with ``TIMEOUT_INTERRUPT`` 0, so an aborted (non-OKAY) read fails. The
        vector watch must hold one sample per held clock, each with the
        ``VEC_GRADED`` bits equal to the baseline and the ``VEC_HELD`` bits equal
        to the read before the window, so a source that pulses between
        snapshots fails; the read in the hold and the read after release must
        match the same way. The same watch samples the read source of
        ``TIMEOUT_INTERRUPT`` on every clock, and any sample other than 0 fails.
        The ``VEC_SELF`` bits before the window, at its first change in the
        hold and after release print on ``INFO-TO-VEC-SELF`` and are not graded.
        """
        await ClockCycles(cocotb.top.clk_i, QUIET)
        to_after = await self._lsu_rd(TO_INT)
        vec_after = await self._vec()
        self_after = await self._vec_self()
        to_ok = field_compare(to_after, 0, TO_INT_FIELD).ok
        bad_reads = [(resp, v) for _, resp, v in in_hold if resp != RESP_OKAY or v & TO_INT_FIELD]
        during_txt = (
            f"samples={len(in_hold)} bad={len(bad_reads)}"
            + (
                f" first_bad=0x{bad_reads[0][1]:x}/{RESP_NAME.get(bad_reads[0][0])}"
                if bad_reads
                else ""
            )
            if in_hold
            else "not_sampled"
        )
        w_samples, w_bad, to_bad = watch.samples, watch.first_bad, watch.to_first_bad
        vec_ok = (
            all(
                (v & VEC_GRADED) == self.base and (v & VEC_HELD) == watch.held
                for v in (vec_hold, vec_after)
            )
            and w_bad is None
        )
        chg = watch.self_first_change
        self.logger.info(
            "INFO-TO-VEC-SELF LOG seed=%d block=%s dir=%s mask=0x%011x before=0x%011x "
            "first_change_in_hold=%s after=0x%011x",
            self.c.seed,
            block,
            d,
            VEC_SELF,
            watch.before_self,
            "none" if chg is None else f"0x{chg[1]:011x}@{chg[0]}",
            self_after,
        )
        line = (
            f"block={block} dir={d} timeout_int=0x{to_after & TO_INT_FIELD:x} "
            f"during_hold={during_txt} "
            f"vec={'baseline' if vec_ok else 'changed'} "
            f"vec_samples={w_samples} held_clocks={held} "
            f"vec_first_bad={'none' if w_bad is None else f'{w_bad[1]}@{w_bad[0]}'} "
            f"to_tap_samples={w_samples} "
            f"to_tap_first_bad={'none' if to_bad is None else f'{to_bad[1]}@{to_bad[0]}'} "
            f"vec_hold=0x{vec_hold:011x} vec_after=0x{vec_after:011x} "
            f"vec_base=0x{self.base:011x} vec_held_before=0x{watch.held:011x} "
            f"held_mask=0x{VEC_HELD:011x} resp={resp_txt}"
        )
        if (
            not to_ok
            or bad_reads
            or not vec_ok
            or to_bad is not None
            or w_samples < held
            or not resp_ok
        ):
            self._fail("CHK-TO-INERT", line)
        self._pass("CHK-TO-INERT", line)

    async def _stall_master(self, block: str, write: bool) -> None:
        """A stall held by the master READY (system input, mailboxes, entropy pool)."""
        addr, ext, size, wresp = self._target(block)
        d = "write" if write else "read"
        ch = "b" if write else "r"
        before = await self._vec_before()
        mon = self.mon_m if ext else self.mon_s
        hold = self.hold_m if ext else self.hold_s
        port = "xm" if ext else "lsu"
        seq = self._seq(SepAxiOp.WRITE if write else SepAxiOp.READ, addr, 0, size=size, ext=ext)
        hold.hold(ch)
        await RisingEdge(cocotb.top.clk_i)
        mark = mon.mark()
        w0 = mon.waiting_clocks(ch)
        task = cocotb.start_soon(self._run(seq, ext))
        try:
            await mon.wait_valid_waiting(ch, VALID_BOUND)
        except AssertionError as exc:
            hold.release_all()
            self._fail("CHK-STALL-REAL", f"block={block} dir={d} port={port} no held VALID: {exc}")
        vw = _VecWatch(self.base, *before)
        dtask, poll = await self._during_read(not ext)
        await ClockCycles(cocotb.top.clk_i, HOLD)
        valid_end = int(mon.valid_waiting(ch))
        vec_hold = await self._vec()
        held_clocks = mon.waiting_clocks(ch) - w0
        during_hold = mon.count(mark, ch)
        poll["released"] = True
        watch = await vw.stop()
        hold.release(ch)
        if not await self._wait_task(task, RELEASE_BOUND):
            self._fail("CHK-STALL-REAL", f"block={block} dir={d} no response after release")
        if not await self._wait_task(dtask, RELEASE_BOUND):
            self._fail("CHK-TO-INERT", f"block={block} dir={d} TIMEOUT_INTERRUPT read hung")
        in_hold = self._hold_samples(block, d, poll)
        after = mon.count(mark, ch)
        xz = len(mon.xz_beats(mark, ch))
        line = (
            f"block={block} dir={d} port={port} valid_during_hold={valid_end} "
            f"responses_during_hold={during_hold} responses_after_release={after} "
            f"held_clocks={held_clocks} hold={HOLD} xz_beats={xz}"
        )
        if not valid_end or during_hold != 0 or after != 1 or held_clocks < HOLD or xz:
            self._fail("CHK-STALL-REAL", line)
        self._pass("CHK-STALL-REAL", line)
        if block == "entropy_read":
            self.logger.info(
                "INFO-ENTROPY-STATUS LOG seed=%d fifo_level=%d status=0x%x",
                self.c.seed,
                (seq.rdata & POOL_LEVEL_MASK) >> POOL_LEVEL_LSB,
                seq.rdata,
            )
        if write:
            want = wresp
            resp_ok = seq.resp_code == want
            resp_txt = RESP_NAME.get(seq.resp_code, str(seq.resp_code))
        elif block == "entropy_read":
            resp_ok = seq.resp_code == RESP_OKAY
            resp_txt = RESP_NAME.get(seq.resp_code, str(seq.resp_code))
        else:
            resp_ok = seq.resp_code == RESP_OKAY and (seq.rdata & 0xFFFF_FFFF) == 0
            resp_txt = f"{RESP_NAME.get(seq.resp_code, seq.resp_code)}/data=0x{seq.rdata:x}"
        await self._after_release(block, d, in_hold, watch, HOLD, vec_hold, resp_txt, resp_ok)

    async def _stall_responder(self, block: str, write: bool) -> None:
        """A stall held by the outbound responder (outbound filter, alias remap)."""
        dut = cocotb.top
        addr, _, size, _ = self._target(block)
        d = "write" if write else "read"
        ch = "b" if write else "r"
        before = await self._vec_before()
        seq = self._seq(SepAxiOp.WRITE if write else SepAxiOp.READ, addr, 0, size=size)
        m_req = self.out.mark()
        mark = self.mon_s.mark()
        dut.smn_outbound_resp_hold_i.value = 1
        task = cocotb.start_soon(self._run(seq, False))
        req = 0
        for _ in range(REQ_BOUND):
            await RisingEdge(dut.clk_i)
            # The tap samples on the same edge; query once it has sampled past the mark.
            # A tap that stopped sampling fails here, not on the request bound.
            self.out.check_life(m_req)
            if self.out.clk <= m_req.clk:
                continue
            req = self.out.count(m_req, "aw" if write else "ar")
            if req:
                break
        if not req:
            dut.smn_outbound_resp_hold_i.value = 0
            self._fail("CHK-STALL-REAL", f"block={block} dir={d} req_at_port=0")
        vw = _VecWatch(self.base, *before)
        dtask, poll = await self._during_read(True)
        await ClockCycles(dut.clk_i, HOLD)
        vec_hold = await self._vec()
        during_hold = self.mon_s.count(mark, ch)
        req = self.out.count(m_req, "aw" if write else "ar")
        poll["released"] = True
        watch = await vw.stop()
        dut.smn_outbound_resp_hold_i.value = 0
        if not await self._wait_task(task, RELEASE_BOUND):
            self._fail("CHK-STALL-REAL", f"block={block} dir={d} no response after release")
        if not await self._wait_task(dtask, RELEASE_BOUND):
            self._fail("CHK-TO-INERT", f"block={block} dir={d} TIMEOUT_INTERRUPT read hung")
        in_hold = self._hold_samples(block, d, poll)
        after = self.mon_s.count(mark, ch)
        xz = len(self.mon_s.xz_beats(mark, ch))
        line = (
            f"block={block} dir={d} port=lsu req_at_port={req} responses_during_hold={during_hold} "
            f"responses_after_release={after} hold={HOLD} xz_beats={xz}"
        )
        if req != 1 or during_hold != 0 or after != 1 or xz:
            self._fail("CHK-STALL-REAL", line)
        self._pass("CHK-STALL-REAL", line)
        if write:
            resp_ok = seq.resp_code == RESP_OKAY
            resp_txt = RESP_NAME.get(seq.resp_code, str(seq.resp_code))
        else:
            resp_ok = seq.resp_code == RESP_OKAY and (seq.rdata & 0xFFFF_FFFF) == 0
            resp_txt = f"{RESP_NAME.get(seq.resp_code, seq.resp_code)}/data=0x{seq.rdata:x}"
        await self._after_release(block, d, in_hold, watch, HOLD, vec_hold, resp_txt, resp_ok)

    async def _stall_dma(self) -> None:
        dut = cocotb.top
        before = await self._vec_before()
        await self.dma.wr(_D.addr("STATUS"), ST_DONE | ST_ERROR)
        await self.dma.program_transfer(src=SMU_WORD, dst=DMA_DST, total=4, chunk=4)
        m_req = self.out.mark()
        dut.smn_outbound_resp_hold_i.value = 1
        await self.dma.go()
        req = 0
        for _ in range(REQ_BOUND):
            await RisingEdge(dut.clk_i)
            # The tap samples on the same edge; query once it has sampled past the mark.
            # A tap that stopped sampling fails here, not on the request bound.
            self.out.check_life(m_req)
            if self.out.clk <= m_req.clk:
                continue
            req = self.out.count(m_req, "ar")
            if req:
                break
        if not req:
            dut.smn_outbound_resp_hold_i.value = 0
            self._fail("CHK-STALL-REAL", "block=dma dir=read req_at_port=0")
        vw = _VecWatch(self.base, *before)
        dtask, poll = await self._during_read(True)
        st_hold = await self.dma.read_status()
        await ClockCycles(dut.clk_i, HOLD)
        st_hold2 = await self.dma.read_status()
        vec_hold = await self._vec()
        req = self.out.count(m_req, "ar")
        poll["released"] = True
        watch = await vw.stop()
        dut.smn_outbound_resp_hold_i.value = 0
        st = None
        for _ in range(DONE_POLL):
            st = await self.dma.read_status()
            if st.done or st.error:
                break
        if not await self._wait_task(dtask, RELEASE_BOUND):
            self._fail("CHK-TO-INERT", "block=dma dir=read TIMEOUT_INTERRUPT read hung")
        in_hold = self._hold_samples("dma", "read", poll)
        busy = int(bool(st_hold.raw & ST_BUSY) and bool(st_hold2.raw & ST_BUSY))
        line = (
            f"block=dma dir=read req_at_port={req} busy_during_hold={busy} "
            f"done_after_release={st.done} status_hold=0x{st_hold.raw:x}/0x{st_hold2.raw:x} "
            f"hold={HOLD}"
        )
        if req != 1 or not busy or not st.done:
            self._fail("CHK-STALL-REAL", line)
        self._pass("CHK-STALL-REAL", line)
        resp_ok = bool(st.done) and not st.error
        await self._after_release(
            "dma",
            "read",
            in_hold,
            watch,
            HOLD,
            vec_hold,
            f"done/done={st.done}/error={st.error}",
            resp_ok,
        )
        await self.dma.wr(_D.addr("STATUS"), ST_DONE)

    async def _vec_live(self) -> None:
        b = 0
        base0 = (self.base >> b) & 1
        for reg, v in (("IRQEN", IRQ_WTIRQ),):
            resp, _ = await self._ext_acc(SepAxiOp.WRITE, port_base(0, "in") + self.reg_off[reg], v)
            if resp != RESP_OKAY:
                self._ctl_fail("CTRL-VEC-LIVE", f"IRQEN write answered {RESP_NAME.get(resp)}")
        s = self._seq(
            SepAxiOp.WRITE,
            port_base(0, "in") + self.reg_off["WRITE_DATA"],
            0x1234_5678_9ABC_DEF1,
            size=3,
            ext=True,
        )
        await self._run(s, True)
        rise = 0
        for _ in range(400):
            if (await self._vec()) & 1:
                rise = 1
                break
        s = self._seq(SepAxiOp.READ, port_base(0, "out") + self.reg_off["READ_DATA"], size=3)
        await self._run(s, False)
        await self._ext_acc(SepAxiOp.WRITE, port_base(0, "in") + self.reg_off["IRQS"], IRQ_WTIRQ)
        await self._ext_acc(SepAxiOp.WRITE, port_base(0, "in") + self.reg_off["IRQEN"], 0)
        fall = 0
        for _ in range(400):
            if not (await self._vec()) & 1:
                fall = 1
                break
        line = f"bit0_base={base0} bit0_after_push={rise} bit0_after_release={0 if fall else 1}"
        if base0 != 0 or not rise or not fall:
            self._ctl_fail("CTRL-VEC-LIVE", line)
        self.logger.info("CTRL-VEC-LIVE PASS seed=%d %s", self.c.seed, line)

    # ---- register-interface legs ------------------------------------------------------
    async def _watch_w(self, beats: list) -> None:
        top = cocotb.top
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if self.rd(top.s_axi_wvalid) and self.rd(top.s_axi_wready):
                beats.append((self.rd(top.s_axi_wstrb), self.rd(top.s_axi_wdata, 0xFFFF_FFFF)))

    async def _hi_store(self, fill: SepWLaneFill, addr: int, lanes: int) -> tuple:
        """A 4-byte store to bits 63:32 at ``addr`` with ``lanes`` on bits 31:0."""
        beats: list = []
        watch = cocotb.start_soon(self._watch_w(beats))
        fill.arm(lanes)
        try:
            wr = await self._run(self._seq(SepAxiOp.WRITE, addr + 4, 0), False)
        finally:
            fill.disarm()
            watch.kill()
        return wr.resp_code, beats

    async def _lane_fill_leg(self) -> None:
        """Stores to bits 63:32 leave the low-word fields (CHK-CPU-CTRL-MASKED-LANE)."""
        rows, wo_rows, beat_rows = [], [], []
        fill = SepWLaneFill(self.env.axi_agent)
        wipe = SEP_CPU_CTRL.addr("KM_WIPE_CTRL")
        try:
            await self._lsu_wr(wipe, SEP_CPU_CTRL.mask32_all("KM_WIPE_CTRL"))
            for name in LANE_REGS:
                addr = SEP_CPU_CTRL.addr(name)
                stor = SEP_CPU_CTRL.mask_all(name)
                assert addr % 8 == 0 and stor >> 32 == 0, (
                    f"test bug: {name} at 0x{addr:08x} storage 0x{stor:x} is not a 64-bit "
                    "register with its fields in bits 31:0"
                )
                wo = name in LANE_WRITE_ONLY
                before = 0 if wo else await self._lsu_rd(addr) & stor
                codes, afters = [], []
                for lanes in (~before & 0xFFFF_FFFF, LANE_FILL):
                    code, beats = await self._hi_store(fill, addr, lanes)
                    codes.append(code)
                    beat_rows.append((name, lanes, beats))
                    if wo:
                        rd = await self._run(self._seq(SepAxiOp.READ, addr), False)
                        afters.append(rd.resp_code)
                    else:
                        afters.append(await self._lsu_rd(addr) & stor)
                (wo_rows if wo else rows).append((name, before, afters, codes))
        finally:
            fill.restore()
            await self._lsu_wr(wipe, 0)
        beat_log = " ".join(
            f"{n}/0x{f:08x}:[{','.join(f'(0x{s:02x},0x{d:08x})' for s, d in b)}]"
            for n, f, b in beat_rows
        )
        if any(b != [(HI32_WSTRB, f)] for _n, f, b in beat_rows):
            self._ctl_fail("CTRL-LANE-FILL", beat_log)
        self.logger.info(
            "CTRL-LANE-FILL PASS seed=%d stores=%d expected one W beat WSTRB=0x%02x with "
            "bits 31:0 = the store's fill: %s",
            self.c.seed,
            len(beat_rows),
            HI32_WSTRB,
            beat_log,
        )

        def resps(cs: list) -> str:
            return "/".join(RESP_NAME.get(c, str(c)) for c in cs)

        def fmt(rs: list) -> str:
            return " ".join(
                f"{n}:before=0x{x:x},after={'/'.join(f'0x{a:x}' for a in ys)},resp={resps(cs)}"
                for n, x, ys, cs in rs
            )

        self.logger.info(
            "INFO-LANE-WO LOG seed=%d %s",
            self.c.seed,
            " ".join(f"{n}:resp={resps(cs)},rd_resp={resps(ys)}" for n, _x, ys, cs in wo_rows),
        )
        line = f"regs={len(rows)} " + fmt(rows)
        wo_line = " ".join(f"{n}:resp={resps(cs)}" for n, _x, _y, cs in wo_rows)
        if any(a != x for _n, x, ys, _c in rows for a in ys) or any(
            c != RESP_OKAY for _n, _x, _y, cs in rows + wo_rows for c in cs
        ):
            self._fail("CHK-CPU-CTRL-MASKED-LANE", line + " wo: " + wo_line)
        self._pass("CHK-CPU-CTRL-MASKED-LANE", line + " wo: " + wo_line)

    async def _acc64(self, op: SepAxiOp, addr: int, v: int = 0) -> tuple[int, int]:
        s = await self._run(self._seq(op, addr, v, size=3), False)
        return s.resp_code, s.rdata

    async def _reg_dir_leg(self) -> None:
        """64-bit writes and reads of each timeout register (CHK-TO-INT-RO, -REG-DIR, -REG-WR)."""
        seed = self.c.seed
        wr, rd = SepAxiOp.WRITE, SepAxiOp.READ
        wresp, _ = await self._acc64(wr, TO_INT, TO_INT_FIELD)
        self.logger.info(
            "INFO-TO-INT-WR LOG seed=%d reg=TIMEOUT_INTERRUPT value=0x%x resp=%s",
            seed,
            TO_INT_FIELD,
            RESP_NAME.get(wresp, str(wresp)),
        )
        # doc/trm/src/memory_map.adoc:69-93 (Decode Response Codes): DECERR means no
        # component owns the address, so the write did not reach the register.
        reach = f"reg=TIMEOUT_INTERRUPT addr=0x{TO_INT:08x} resp={RESP_NAME.get(wresp, wresp)}"
        if wresp == RESP_DECERR:
            self._ctl_fail("CTRL-TO-INT-WR", reach + " expect=not DECERR")
        self.logger.info("CTRL-TO-INT-WR PASS seed=%d %s expect=not DECERR", seed, reach)
        neg = _neg_plusarg(NEG_INT_RO, ("addr",)) == "addr"
        rd_addr = SEP_CPU_CTRL.addr("TIMEOUT_COUNT_DMA") if neg else TO_INT
        rresp, rdata = await self._acc64(rd, rd_addr)
        fc = field_compare(rdata, 0, TO_INT_FIELD)
        line = (
            f"reg=TIMEOUT_INTERRUPT wrote=0x{TO_INT_FIELD:x} rd_addr=0x{rd_addr:08x} "
            f"rd_resp={RESP_NAME.get(rresp, rresp)} exp=OKAY read[{fc.fields()}]"
        )
        if rresp != RESP_OKAY or not fc.ok:
            self._fail("CHK-TO-INT-RO", line)
        self._pass("CHK-TO-INT-RO", line)

        skip0 = _neg_plusarg(NEG_REG_DIR, ("skip0",)) == "skip0"
        past = _neg_plusarg(NEG_REG_WR, ("past",)) == "past"
        rows, wobs, bad, wbad = [], [], False, False
        for name in DIR_RW:
            addr = SEP_CPU_CTRL.addr(name)
            mask = SEP_CPU_CTRL.field_mask(name, "reserved")
            for v in (0, 1):
                if skip0 and v == 0:
                    wobs.append(f"{name}:wrote={v},wr_resp=skipped")
                else:
                    w = await self._acc64(wr, addr, v)
                    wbad = wbad or w[0] != RESP_OKAY
                    wobs.append(f"{name}:wrote={v},wr_resp={RESP_NAME.get(w[0], w[0])}")
                r = await self._acc64(rd, addr)
                fc = field_compare(r[1], v, mask)
                bad = bad or r[0] != RESP_OKAY or not fc.ok
                rows.append(
                    f"{name}:wrote={v},rd_resp={RESP_NAME.get(r[0], r[0])},read[{fc.fields()}]"
                )
        obs = []
        for name in DIR_WO:
            addr = SEP_CPU_CTRL.addr(name)
            mask = SEP_CPU_CTRL.field_mask(name, "reserved")
            waddr = CC_PAST_END if past and name == "TIMEOUT_MODE" else addr
            w = await self._acc64(wr, waddr, mask)
            wbad = wbad or w[0] != RESP_OKAY
            r = await self._acc64(rd, addr)
            wobs.append(
                f"{name}:wrote=0x{mask:x},wr_addr=0x{waddr:08x},wr_resp={RESP_NAME.get(w[0], w[0])}"
            )
            obs.append(f"{name}:rd_resp={RESP_NAME.get(r[0], r[0])},rd_data=0x{r[1]:x}")
        self.logger.info("INFO-TO-WO-RD LOG seed=%d %s", seed, " ".join(obs))
        wline = f"exp=OKAY {' '.join(wobs)}"
        if wbad:
            self._fail("CHK-TO-REG-WR", wline)
        self._pass("CHK-TO-REG-WR", wline)
        line = f"regs={len(DIR_RW)} " + " ".join(rows)
        if bad:
            self._fail("CHK-TO-REG-DIR", line)
        self._pass("CHK-TO-REG-DIR", line)

    async def _ev_resp(self, ev, chk: str, what: str) -> int:
        try:
            await with_timeout(ev.wait(), EV_TIMEOUT_NS, "ns")
        except SimTimeoutError:
            self._fail(chk, f"{what} did not retire in {EV_TIMEOUT_NS} ns")
        r = ev.data.resp
        return int(max(r)) if isinstance(r, (list, tuple)) else int(r)

    async def _held_block(self, addrs: list[int], vals: list[int]) -> tuple:
        """Four writes with BREADY held, then four reads with RREADY held, on the SMN master."""
        axi = self.env.ext_axi_agent.driver.axi
        seen: dict = {}
        evs: dict = {}
        codes: list = []
        try:
            for ch, req in (("b", ("aw", "w")), ("r", ("ar",))):
                self.hold_m.hold(ch)
                m = self.mon_m.mark()
                if ch == "b":
                    evs[ch] = [
                        axi.init_write(
                            address=a, data=v.to_bytes(4, "little"), size=2, awid=i, prot=0
                        )
                        for i, a, v in zip(HELD_IDS, addrs, vals)
                    ]
                else:
                    evs[ch] = [
                        axi.init_read(address=a, length=4, size=2, arid=i, prot=0)
                        for i, a in zip(HELD_IDS, addrs)
                    ]
                await ClockCycles(cocotb.top.clk_i, HELD_SETTLE)
                await ReadOnly()
                seen[ch] = {c: self.mon_m.count(m, c) for c in (*req, ch)}
                seen[ch]["waiting"] = int(self.mon_m.valid_waiting(ch))
                await RisingEdge(cocotb.top.clk_i)
                self.hold_m.release(ch)
                for i, ev in zip(HELD_IDS, evs[ch]):
                    codes.append(await self._ev_resp(ev, "CHK-CSR-HELD", f"{ch} id={i}"))
        finally:
            self.hold_m.release_all()
        rdata = [int.from_bytes(bytes(e.data.data), "little") & 0xFFFF_FFFF for e in evs["r"]]
        return seen, codes, rdata

    async def _held_leg(self) -> None:
        """Writes and reads outstanding with the response channel held (CHK-CSR-HELD)."""
        rows = []
        n = len(HELD_IDS)
        for label, blk, names in (("cpu_ctrl", SEP_CPU_CTRL, HELD_CPU), ("warm", _WARM, HELD_WARM)):
            addrs = [blk.addr(r) for r in names]
            masks = [blk.mask32_all(r) for r in names]
            restore = [await self._lsu_rd(a) for a in addrs]
            vals = [p & m for p, m in zip(HELD_PATTERN, masks)]
            if len(set(vals)) < n or any(v == r & m for v, r, m in zip(vals, restore, masks)):
                raise AssertionError(f"test bug: {label} held values do not differ")
            seen, codes, rdata = await self._held_block(addrs, vals)
            ctl = f"block={label} held_b={seen['b']} held_r={seen['r']}"
            want_b = {"aw": n, "w": n, "b": 0, "waiting": 1}
            want_r = {"ar": n, "r": 0, "waiting": 1}
            if seen["b"] != want_b or seen["r"] != want_r:
                self._ctl_fail("CTRL-CSR-HELD", ctl)
            self.logger.info(
                "CTRL-CSR-HELD PASS seed=%d %s expected aw=w=ar=%d, the response presented "
                "and none taken while held",
                self.c.seed,
                ctl,
                n,
            )
            back = []
            for a, v, m in zip(addrs, restore, masks):
                await self._lsu_wr(a, v)
                back.append((await self._lsu_rd(a) & m) == (v & m))
            rows.append((label, names, vals, [d & m for d, m in zip(rdata, masks)], codes, back))
        line = "; ".join(
            f"{lb} resp={','.join(RESP_NAME.get(c, str(c)) for c in cs)} "
            + " ".join(
                f"{r}:wr=0x{v:x},rd=0x{g:x},restored={int(b)}" for r, v, g, b in zip(ns, vs, gs, bk)
            )
            for lb, ns, vs, gs, cs, bk in rows
        )
        if any(
            vs != gs or not all(bk) or any(c != RESP_OKAY for c in cs)
            for _l, _n, vs, gs, cs, bk in rows
        ):
            self._fail("CHK-CSR-HELD", line)
        self._pass("CHK-CSR-HELD", line)

    async def _dma_status(self) -> int:
        return await self._lsu_rd(DMA_ERR_STATUS) & SEP_CPU_CTRL.mask32_all("DMA_BUS_ERR_STATUS")

    async def _clear_pair_leg(self) -> None:
        """Two concurrent SMN writes of 1 to each clear register (CHK-CLEAR-PAIR)."""
        axi = self.env.ext_axi_agent.driver.axi
        # sep_cpu_ctrl.rdl DMA_BUS_ERR_STATUS.reg_path_err: a CPU access to an
        # unmapped Secure DMA register offset answers SLVERR and latches the bit
        # until DMA_BUS_ERR_CLEAR.
        idle = await self._dma_status()
        fault = await self._run(self._seq(SepAxiOp.READ, dma_reg_unmapped_addr()), False)
        latched = await self._dma_status()
        rows = []
        for name in PULSE_REGS:
            addr = SEP_CPU_CTRL.addr(name)
            ones = SEP_CPU_CTRL.mask32_all(name)
            m = self.mon_m.mark()
            evs = [
                axi.init_write(
                    address=addr, data=ones.to_bytes(4, "little"), size=2, awid=i, prot=0
                )
                for i in PULSE_IDS
            ]
            codes = [
                await self._ev_resp(ev, "CHK-CLEAR-PAIR", f"{name} b id={i}")
                for i, ev in zip(PULSE_IDS, evs)
            ]
            rows.append((name, codes, [b.clk for b in self.mon_m.since(m, "aw")]))
        cleared = await self._dma_status()
        periph = await self._lsu_rd(SEP_CPU_CTRL.addr("PERIPH_BUS_ERR_STATUS"))
        self.logger.info(
            "INFO-CLEAR-PAIR LOG seed=%d aw_clocks %s PERIPH_BUS_ERR_STATUS=0x%x",
            self.c.seed,
            " ".join(f"{r}:{a}" for r, _c, a in rows),
            periph & SEP_CPU_CTRL.mask32_all("PERIPH_BUS_ERR_STATUS"),
        )
        line = (
            f"fault_resp={RESP_NAME.get(fault.resp_code, fault.resp_code)} "
            f"dma_status before=0x{idle:x} latched=0x{latched:x} cleared=0x{cleared:x} "
            f"expected 0x0, 0x{DMA_REG_PATH:x}, 0x0 "
            + " ".join(
                f"{r}:resp={','.join(RESP_NAME.get(c, str(c)) for c in cs)}" for r, cs, _a in rows
            )
        )
        if (
            idle
            or fault.resp_code != RESP_SLVERR
            or latched != DMA_REG_PATH
            or cleared
            or any(c != RESP_OKAY for _r, cs, _a in rows for c in cs)
        ):
            self._fail("CHK-CLEAR-PAIR", line)
        self._pass("CHK-CLEAR-PAIR", line)

    async def _refcnt_read(self) -> int:
        """REFERENCE_COUNTER from two 4-byte reads, the high word read on both sides."""
        for _ in range(REFCNT_TEAR_TRIES):
            hi = await self._lsu_rd(REFCNT + 4)
            lo = await self._lsu_rd(REFCNT)
            if await self._lsu_rd(REFCNT + 4) == hi:
                return hi << 32 | lo
        self._fail("CHK-REFCNT-CARRY", f"high word moved on {REFCNT_TEAR_TRIES} reads in a row")

    async def _refcnt_carry_leg(self) -> None:
        """The counter loaded below 2^48 counts across bit 48 (CHK-REFCNT-CARRY)."""
        # sep_cpu_ctrl.rdl REFERENCE_COUNTER and doc/programmer/src/sep-smc-common.adoc,
        # Reference Counter: one 64-bit write, then poll until the readback is at or
        # just above the written value. The 64-bit load goes through the SMN master.
        wr = await self._run(self._seq(SepAxiOp.WRITE, REFCNT, REFCNT_LOAD, size=3, ext=True), True)
        if wr.resp_code != RESP_OKAY:
            self._fail("CHK-REFCNT-CARRY", f"64-bit load answered {wr.resp_code}")
        for _ in range(REFCNT_POLLS):
            first = await self._refcnt_read()
            if first >= REFCNT_LOAD:
                break
        else:
            self._fail("CHK-REFCNT-CARRY", f"never read at or above 0x{REFCNT_LOAD:x}")
        last = first
        for _ in range(REFCNT_POLLS):
            if last >= REFCNT_CARRY:
                break
            last = await self._refcnt_read()
        line = (
            f"load=0x{REFCNT_LOAD:016x} first=0x{first:016x} last=0x{last:016x} "
            f"expected load<=first<=last, 0x{REFCNT_CARRY:016x}<=last<load+0x{REFCNT_SLACK:x}"
        )
        if not (REFCNT_LOAD <= first <= last and REFCNT_CARRY <= last < REFCNT_LOAD + REFCNT_SLACK):
            self._fail("CHK-REFCNT-CARRY", line)
        self._pass("CHK-REFCNT-CARRY", line)

    # ---- scenario ------------------------------------------------------------------------
    # ---- slot pipe leg -------------------------------------------------------------
    def _ext_wr(self, addr: int, v: int, i: int, size: int = 3):
        nb = 1 << size
        return self.env.ext_axi_agent.driver.axi.init_write(
            address=addr,
            data=(v & ((1 << (8 * nb)) - 1)).to_bytes(nb, "little"),
            size=size,
            awid=i,
            prot=0,
        )

    def _ext_rd(self, addr: int, i: int):
        return self.env.ext_axi_agent.driver.axi.init_read(
            address=addr, length=8, size=3, arid=i, prot=0
        )

    async def _ext_rd64(self, addr: int, what: str) -> tuple[int, int]:
        ev = self._ext_rd(addr, 0)
        code = await self._ev_resp(ev, "CHK-SLOT-PIPE-EXT", what)
        return code, int.from_bytes(bytes(ev.data.data), "little")

    async def _ext_wr64(self, addr: int, v: int, what: str) -> int:
        return await self._ev_resp(self._ext_wr(addr, v, 0), "CHK-SLOT-PIPE-EXT", what)

    async def _slot_fill(self, x: int, val: int, fill: list, tag: str) -> tuple:
        """Fillers with BREADY held, then a write of val to slot x and a read of x.

        The read is issued and its AR taken with BREADY held; its response is
        collected after the release.
        """
        mark = self.mon_m.mark()
        evs = []
        try:
            self.hold_m.hold("b")
            for n in range(SLOT_FILL):
                a, v = fill[n % len(fill)]
                evs.append(self._ext_wr(a, v, n % len(HELD_IDS), size=2))
            evs.append(self._ext_wr(x, val, 0))
            for _ in range(REQ_BOUND):
                await RisingEdge(cocotb.top.clk_i)
                if self.mon_m.count(mark, "w") == SLOT_FILL + 1:
                    break
            await ClockCycles(cocotb.top.clk_i, HELD_SETTLE)
            rd = self._ext_rd(x, 1)
            for _ in range(REQ_BOUND):
                await RisingEdge(cocotb.top.clk_i)
                if self.mon_m.count(mark, "ar") == 1:
                    break
            await ClockCycles(cocotb.top.clk_i, HELD_SETTLE)
            await ReadOnly()
            held = {c: self.mon_m.count(mark, c) for c in ("aw", "w", "ar", "b")}
            held["waiting"] = int(self.mon_m.valid_waiting("b"))
            await RisingEdge(cocotb.top.clk_i)
        finally:
            self.hold_m.release_all()
        codes = [await self._ev_resp(ev, "CHK-SLOT-PIPE-EXT", f"{tag} fill b") for ev in evs]
        codes.append(await self._ev_resp(rd, "CHK-SLOT-PIPE-EXT", f"{tag} fill read"))
        return held, codes, int.from_bytes(bytes(rd.data.data), "little")

    async def _slot_awheld(self, x: int, val: int, k: int, tag: str) -> tuple:
        """Two writes of val back to back, and a read of x issued k clocks after the first."""
        w = [self._ext_wr(x, val, 0), self._ext_wr(x, val, 1)]
        if k:
            await ClockCycles(cocotb.top.clk_i, k)
        rd = self._ext_rd(x, 2)
        codes = [await self._ev_resp(ev, "CHK-SLOT-PIPE-EXT", f"{tag} k={k} b") for ev in w]
        codes.append(await self._ev_resp(rd, "CHK-SLOT-PIPE-EXT", f"{tag} k={k} r"))
        return codes, int.from_bytes(bytes(rd.data.data), "little")

    async def _slot_pipe_leg(self) -> None:
        """Pipelined SMN-master accesses to every remap and filter slot (CHK-SLOT-PIPE-EXT)."""
        warm = [_WARM.addr(r) for r in HELD_WARM]
        fill = [(a, await self._lsu_rd(a)) for a in warm]
        want = {"aw": SLOT_FILL + 1, "w": SLOT_FILL + 1, "ar": 1, "b": 0, "waiting": 1}
        bad: list[str] = []
        n_slots = n_live = 0
        for kind, n, base, stride, reg, state, live_mask, pmask in SLOT_BANKS:
            for i in range(n):
                tag = f"{kind}[{i}]"
                slot = base + i * stride
                x = slot + reg
                code, v0 = await self._ext_rd64(x, f"{tag} read")
                scode, st = await self._ext_rd64(slot + state, f"{tag} state read")
                if code != RESP_OKAY or scode != RESP_OKAY:
                    bad.append(f"{tag} pre-read resp={code},{scode}")
                    continue
                live = bool(st & live_mask)
                val = v0 if live else v0 ^ ((SLOT_PATTERN * (n_slots + 1)) & pmask)
                if not live and val == v0:
                    raise AssertionError(f"test bug: {tag} pattern does not change the field")
                wc = await self._ext_wr64(x, val, f"{tag} write P")
                rc, got = await self._ext_rd64(x, f"{tag} read P")
                if (wc, rc) != (RESP_OKAY, RESP_OKAY) or got != val:
                    bad.append(f"{tag} P=0x{val:x} resp={wc},{rc} got=0x{got:x}")
                if kind == "infilt" and i in SLOT_PROT_SLOTS:
                    lo = await self._lsu_rd(x)
                    await self._lsu_wr(x, lo)
                    rc, got = await self._ext_rd64(x, f"{tag} read after LSU")
                    self.logger.info(
                        "INFO-SLOT-PROT LOG seed=%d %s lsu_rd=0x%08x", self.c.seed, tag, lo
                    )
                    if lo != val & 0xFFFF_FFFF or rc != RESP_OKAY or got != val:
                        bad.append(f"{tag} lsu_rd=0x{lo:08x} after=0x{got:x} P=0x{val:x}")
                held, codes, rdata = await self._slot_fill(x, val, fill, tag)
                if held != want:
                    self._ctl_fail("CTRL-SLOT-FILL", f"{tag} held={held} want={want}")
                if any(c != RESP_OKAY for c in codes) or rdata != val:
                    bad.append(f"{tag} fill resp={codes} rd=0x{rdata:x} P=0x{val:x}")
                for k in self.c.slot_k.get((kind, i), []):
                    cs, rd = await self._slot_awheld(x, val, k, tag)
                    self.logger.info(
                        "INFO-SLOT-AWHELD LOG seed=%d %s k=%d resp=%s",
                        self.c.seed,
                        tag,
                        k,
                        ",".join(RESP_NAME.get(c, str(c)) for c in cs),
                    )
                    if any(c != RESP_OKAY for c in cs) or rd != val:
                        bad.append(f"{tag} k={k} resp={cs} rd=0x{rd:x} P=0x{val:x}")
                wc = await self._ext_wr64(x, v0, f"{tag} restore")
                rc, got = await self._ext_rd64(x, f"{tag} read restore")
                if (wc, rc) != (RESP_OKAY, RESP_OKAY) or got != v0:
                    bad.append(f"{tag} restore V0=0x{v0:x} resp={wc},{rc} got=0x{got:x}")
                n_slots += 1
                n_live += int(live)
        line = (
            f"slots={n_slots} live={n_live} fill={SLOT_FILL} ar_offsets={SLOT_AR_OFFSETS} "
            f"fails={len(bad)}"
        )
        if bad:
            self._fail("CHK-SLOT-PIPE-EXT", line + " " + "; ".join(bad[:8]))
        self.logger.info(
            "CTRL-SLOT-FILL PASS seed=%d slots=%d each fill: %d AW, %d W and one AR "
            "taken with no B while BREADY was held",
            self.c.seed,
            n_slots,
            SLOT_FILL + 1,
            SLOT_FILL + 1,
        )
        self._pass("CHK-SLOT-PIPE-EXT", line)

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.c = c = _Cfg(seed)
        self.n_checks = 0
        self.counts: dict[str, int] = {}
        self.reg_off = REG_OFFSETS
        self.wirqt_off = REG_OFFSETS["WIRQT"]
        self.logger.info("SEED seed=%d", seed)
        for d in c.draw_lines():
            self.logger.info("DRAW %s", d)
        await self.bring_up_no_cpu()
        self.suppress_host_axi_transaction_info()
        await self.stop_fifo_drain()
        await SepMbox(self).ungate_clock()
        self.ibank = SepFilterBank(self, "in")
        self.obank = SepFilterBank(self, "out")
        self.dma = SepDmaOps(self)
        self.mon_s = SepAxiChanMon("s_axi").start()
        self.mon_m = SepAxiChanMon("m_axi").start()
        self.hold_s = SepAxiReadyHold(self, "s_axi")
        self.hold_m = SepAxiReadyHold(self, "m_axi")
        self.out = SepFabricTap("PR-OUT").start()
        await self._program_inbound()
        await self._program_outbound()
        await self._reset_reads()
        await ClockCycles(cocotb.top.clk_i, QUIET)
        raw = await self._vec()
        self.base = raw & VEC_GRADED
        self.logger.info("%s seed=%d baseline", idle_unstated_line(vec=raw), seed)
        self.logger.info(
            "INFO-VEC-BASELINE LOG seed=%d vec=0x%011x masked=0x%011x", seed, raw, self.base
        )

        open_graded_window(TEST, self.logger)
        await self._arm()
        for blk in c.block_order:
            if blk in ("sys_in", "mailbox_inbound", "mailbox_outbound"):
                await self._stall_master(blk, False)
                await self._stall_master(blk, True)
            elif blk == "entropy_read":
                await self._stall_master(blk, False)
            elif blk == "entropy_write":
                await self._stall_master(blk, True)
            elif blk in ("filter_out", "alias_remap"):
                await self._stall_responder(blk, False)
                await self._stall_responder(blk, True)
            else:
                await self._stall_dma()
        await self._reg_dir_leg()
        close_graded_window(self.logger)
        await self._vec_live()
        await self._lane_fill_leg()
        await self._held_leg()
        await self._clear_pair_leg()
        await self._refcnt_carry_leg()
        await self._slot_pipe_leg()
        await self.mon_s.stop()
        await self.mon_m.stop()
        await self.out.stop()
        expect = {
            "CHK-ARMED": 1,
            "CHK-STALL-REAL": 13,
            "CHK-TO-INERT": 13,
            "CHK-TO-INT-RO": 1,
            "CHK-TO-REG-DIR": 1,
            "CHK-TO-REG-WR": 1,
            "CHK-CPU-CTRL-MASKED-LANE": 1,
            "CHK-CSR-HELD": 1,
            "CHK-REFCNT-CARRY": 1,
            "CHK-CLEAR-PAIR": 1,
            "CHK-SLOT-PIPE-EXT": 1,
        }
        if self.counts != expect:
            raise AssertionError(f"CHK-COUNT FAIL seed={seed} counts={self.counts} expect={expect}")
        self.result_pass(TEST, seed, self.n_checks, f" counts={self.counts}")
