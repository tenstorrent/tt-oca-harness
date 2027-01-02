# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP_CPU_CTRL read-only, locked and inert registers, and the scratch bank write shapes.

RAND-REP, no_cpu on ``lsu_stub_all_live`` with ``+skip_fuse_sense``. Every
access goes through the CPU-LSU master on ``s_axi`` with full strobes on the
64-bit lane or on one 32-bit half. The seed draws the values, the lanes, the
write order, the scratch event sequence, the index permutations and the write
shapes. The event kinds and both shapes of each bank run in every leaf.

Contract (``hw/sys/sep/regs/gen/adoc/blocks/sep_cpu_ctrl.adoc``,
``hw/sys/sep/regs/gen/adoc/blocks/sep_scratch.adoc``,
``hw/sys/sep/doc/cpu.adoc`` Dual Scratch Register Banks):

* ``SEP_VERSION_ID.version_id`` (R) reads its reset value 0xDEADBEEF after
  every write.
* After ``SEP_NMI_VEC_LOCK.lock`` (RW1S) is 1, a ``SEP_NMI_VEC`` write does not
  change ``nmi_vec`` (bits 31:1), bit 0 (``rsvd``, "always 0") reads 0, and a
  write of 0 or all-ones to the lock leaves it at 1 and answers OKAY: ``lock``
  is ``sw=rw`` with ``woset``
  (``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:307-319``), so the
  lock does not refuse the write (AMBA IHI 0022 Issue E, A3.4.4), and an error
  code is a refusal of the access (``doc/trm/src/memory_map.adoc:82-93``).
* ``SEP_FUSE_SENSE_STATUS`` and ``SMC_FUSE_SENSE_STATUS`` (R) ignore a write
  of the complement of bit 0. Every access gets a response. No TT text states
  the response code of these writes, so the code is logged and not graded.
* Each ``TIMEOUT_CLEAR`` and ``TIMEOUT_MODE`` write answers OKAY: software can
  write the field (``sw=w``,
  ``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:100-123``), and an
  error code is a refusal of the access
  (``doc/trm/src/memory_map.adoc:82-93``).
* Each scratch register stores the low word of every write, for every write
  order and shape. Bits 63:32 have no field.
* Each ``sw=rw`` field of ``PKA_CTRL``, ``TIMEOUT_ENABLE`` and the eight
  ``TIMEOUT_COUNT_*`` registers stores a written 1 and a written 0, and a
  high-half write (no strobe on the field byte) leaves it at its value. A write
  of 0 to ``SEP_NMI_VEC_LOCK.lock`` or ``EXT_TRNG_SRC_SEL_LOCK.lock`` (RW1S)
  while it is 0 leaves it 0. A high-half write to ``KM_WIPE_CTRL`` leaves
  ``wipe_state`` 0, so no rising edge reaches the wipe. ``DMA_BUS_ERR_CLEAR``
  and ``PERIPH_BUS_ERR_CLEAR`` (W, singlepulse) always read 0, after a write of
  all ones and after a high-half write. A write of all ones to the ``sw=r``
  registers ``TIMEOUT_INTERRUPT``, ``DMA_BUS_ERR_STATUS`` and
  ``PERIPH_BUS_ERR_STATUS`` leaves them at their RDL reset 0; no access of
  this leaf raises a bus fault. A read of each ``sw=w`` register
  ``TIMEOUT_CLEAR`` and ``TIMEOUT_MODE`` must get a response. Its data is not
  graded; the ``s_axi`` scoreboard requires OKAY.
* ``REFERENCE_COUNTER.rc`` (RW, 63:0): after a write, polling reads it back at
  or just above the written value ("Write once, then poll this register until
  the readback reflects the written value"). Two writes run: one with bits 63:32
  all ones, and one with bit 55 and bits 63:56 zero.
* A 1-byte read of a warm scratch register at byte offset 1 or 3 returns that
  byte of the stored word.

Expected values come from the register description (the generated register
metadata) and from a write model. Three compares are relations to an earlier
read: the sense status bits are unchanged from their baseline read, the scratch
neighbours start from a snapshot read, and a ``REFERENCE_COUNTER`` read before
the load crosses follows the count read before the write.

Checkers:
  CHK-CC-RO       ``SEP_VERSION_ID[31:0]`` after each of the 8 writes. Control
                  CTRL-CC-RO-FIRST: the read before the first write shows the
                  reset value, else CTRL-MISSING.
  CHK-NMI-DEFAULT ``SEP_NMI_VEC[31:0]`` on the first read after reset, before
                  any write, equals the RDL reset (``nmi_vec[31:1] =
                  0x6000_0080``, vector 0xC000_0100, and ``rsvd`` 0;
                  ``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:298``,
                  ``hw/sys/sep/regs/gen/adoc/blocks/sep_cpu_ctrl.adoc:364-369``).
  CHK-NMI-LOCK    ``SEP_NMI_VEC[31:0]`` after each of the 8 locked writes
                  (bits 31:1 the vector before the write, bit 0 zero), and
                  ``lock`` and the OKAY response after each of the 4 lock
                  writes. At least 4 of the locked writes drive the low half
                  and at least 4 drive non-zero bits 63:32.
  CHK-CC-INERT    bit 0 of both sense status registers after the complement
                  write; every write response arrives, each of the 16 timeout
                  writes answers OKAY, and the read of ``TIMEOUT_CLEAR`` and
                  of ``TIMEOUT_MODE`` gets a response.
  CHK-CC-TIMEOUT-INTR ``TIMEOUT_INTERRUPT[0]`` after each of the 16 timeout
                  writes equals its RDL reset 0 (``R``, "timeout interrupt
                  status not yet implemented";
                  ``hw/sys/sep/regs/gen/adoc/blocks/sep_cpu_ctrl.adoc:116``).
                  At least one write to each register carries a 1 to bit 0
                  (CTRL-MISSING CC-TIMEOUT-ONE otherwise).
  CHK-CC-FIELDS   the field bits of each register above after each graded
                  write of the field-vector leg, against the write model: first
                  the written register, then the other registers of the leg, so a
                  write that also lands in one of them fails. The ``sw=rw``
                  registers hold 1 during one write of 0 to each of them
                  (``write0_bg1``) and during the two lock writes of 0, so a
                  landing of that 0 in one of them fails. A landing of a 0 in
                  the locks, ``KM_WIPE_CTRL``, the clear or the status registers
                  changes no field; the write of 1 on the same lane shows that
                  decode for the ``sw=rw`` registers. Each line logs the response of
                  its write (``resp=``), so an inert write is shown to have
                  arrived.
  Each graded readback and response prints its own ``CHK-<name> PASS`` line.
  CHK-SCR-SHAPE   the low word of each written scratch register (64-bit
                  readback, and ``scratch_cold_probe_o`` for the cold bank);
                  in the high-half-first order also after the high-half
                  write, against the value before it. Every write answers
                  OKAY; the line gives each code as ``resp_<lane>=``.
  CHK-CSR-CONC-RW ``SEP_SW_DEBUG`` and ``TIMEOUT_COUNT_DMA`` (different 8-byte
                  words) after a write to the first and a read of the second
                  issued together, after a lone write (pair a) and after a
                  lone read (pair b), with AR held 0, 1, 2 and 3 cycles after
                  AW and W, then two writes issued back to back: every
                  response OKAY, the concurrent read returns the last write of
                  ``TIMEOUT_COUNT_DMA``, and each register reads back its last
                  write under its RDL R/W mask. Both read their RDL reset
                  after a restore write that changes them.
                  CTRL-CSR-CONC-OVERLAP proves at the master port
                  that each pair was outstanding together and that AR rose
                  at its offset.
  CHK-SCR-RESET   both banks after each reset event, against the write model:
                  a ``wdt_rst_ni`` pulse clears the warm bank and the cold
                  bank retains its data; a cold reset clears both
                  (``cpu.adoc``, Dual Scratch Register Banks). Both banks hold
                  non-reset words before each event.
  CHK-REFCNT-HIGH each ``REFERENCE_COUNTER`` write, S and E the ``clk_ref_i``
                  edges from the write response to the start and to the
                  completion of a read: a poll read returns the loaded
                  count, in [W + max(0, S - 5), W + E + 2]. Up to S = 5 a
                  read may return the previous count instead: not below the
                  read before it, and at most the ``clk_ref_i`` edges since
                  the read before the write plus 2 above that read. Any
                  other value fails at that read. 5 is 4 edges, the most in
                  the stated crossing time of three reference-clock periods
                  plus three CPU-clock periods, plus 1 for the readback.
  CHK-SCR-BYTE    each 1-byte read of a warm scratch register at offsets 1
                  and 3 against that byte of the written word, and the
                  64-bit readback after them against the written word.
                  CTRL-READ-BYTE-AR shows each read at the master port with
                  AxSIZE 0.
Controls (not counted): CTRL-NMI-STORE (the vector stores each write before the
lock; at least 4 of these writes drive bit 0 to 1 and at least 4 drive non-zero
bits 63:32), CTRL-SCR-NEIGHBOUR, CTRL-CC-FIELDS-BASE (the status registers read
their RDL reset before the field-vector leg writes them).

The graded window (owner code of this test) is open around the graded
writes and their readbacks only. The first reads, the writes before the lock,
the neighbour reads and the reset events run with the window closed.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_edge_timer import SepPinEdgeCounter
from env.sep_fabric_common import RESP_OKAY
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_field_compare import FieldCompare, field_compare
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL, RegBlock
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_csr_conc_rw_seq import SepCsrConcRw, cpu_ctrl_block
from seq_lib.sep_scratch_reset_seq import SCRATCH_COLD_ADDRS, SCRATCH_N, SCRATCH_WARM_ADDRS

TEST = "sep_cpu_ctrl_reg_shape_test"
M64 = 0xFFFF_FFFF_FFFF_FFFF
M32 = 0xFFFF_FFFF

VERSION_ID = SEP_CPU_CTRL.addr("SEP_VERSION_ID")
VERSION_FIELD = SEP_CPU_CTRL.field_mask("SEP_VERSION_ID", "version_id")
VERSION_RESET = SEP_CPU_CTRL.reset("SEP_VERSION_ID") & VERSION_FIELD
NMI_VEC = SEP_CPU_CTRL.addr("SEP_NMI_VEC")
NMI_FIELD = SEP_CPU_CTRL.field_mask("SEP_NMI_VEC", "nmi_vec")
NMI_RSVD0 = SEP_CPU_CTRL.field_mask("SEP_NMI_VEC", "rsvd")
NMI_RESET = SEP_CPU_CTRL.reset("SEP_NMI_VEC")
NMI_LOCK = SEP_CPU_CTRL.addr("SEP_NMI_VEC_LOCK")
LOCK_FIELD = SEP_CPU_CTRL.field_mask("SEP_NMI_VEC_LOCK", "lock")
TIMEOUT_INTERRUPT = SEP_CPU_CTRL.addr("TIMEOUT_INTERRUPT")
TI_FIELD = SEP_CPU_CTRL.field_mask("TIMEOUT_INTERRUPT", "reserved")
TI_RESET = SEP_CPU_CTRL.reset("TIMEOUT_INTERRUPT") & TI_FIELD
REFCNT = SEP_CPU_CTRL.addr("REFERENCE_COUNTER")
REFCNT_FIELD = SEP_CPU_CTRL.field_mask("REFERENCE_COUNTER", "rc")
SENSE_REGS = {
    "SEP_FUSE_SENSE_STATUS": (
        SEP_CPU_CTRL.addr("SEP_FUSE_SENSE_STATUS"),
        SEP_CPU_CTRL.field_mask("SEP_FUSE_SENSE_STATUS", "sep_fuse_sense_done"),
    ),
    "SMC_FUSE_SENSE_STATUS": (
        SEP_CPU_CTRL.addr("SMC_FUSE_SENSE_STATUS"),
        SEP_CPU_CTRL.field_mask("SMC_FUSE_SENSE_STATUS", "smc_fuse_sense_done"),
    ),
}
# Field-vector leg. RW_FIELD_REGS hold sw=rw storage; mask_all() keeps the fields the RDL
# names `reserved`, which mask() drops.
RW_FIELD_REGS = (
    "PKA_CTRL",
    *(
        f"TIMEOUT_COUNT_{b}"
        for b in (
            "DMA",
            "SYS_IN",
            "MAILBOX_INBOUND",
            "MAILBOX_OUTBOUND",
            "ENTROPY_WRITE",
            "ENTROPY_READ",
            "FILTER_OUT",
            "ALIAS_REMAP",
        )
    ),
    "TIMEOUT_ENABLE",
)
LOCK_REGS = ("SEP_NMI_VEC_LOCK", "EXT_TRNG_SRC_SEL_LOCK")
W1P_REGS = ("DMA_BUS_ERR_CLEAR", "PERIPH_BUS_ERR_CLEAR")
RO_STATUS_REGS = ("TIMEOUT_INTERRUPT", "DMA_BUS_ERR_STATUS", "PERIPH_BUS_ERR_STATUS")
WO_REGS = ("TIMEOUT_CLEAR", "TIMEOUT_MODE")
KM_WIPE = "KM_WIPE_CTRL"
# The registers of the field-vector leg's write model.
CC_REGS = (*RW_FIELD_REGS, *LOCK_REGS, KM_WIPE, *W1P_REGS, *RO_STATUS_REGS)
SCR_META = RegBlock("SEP_SCRATCH_WRAP_SCRATCH_COLD")
SCR_FIELD = SCR_META.field_mask("SCRATCH_0_", "data")
SCR_RESET = SCR_META.reset("SCRATCH_0_") & SCR_FIELD
BANKS = {"cold": SCRATCH_COLD_ADDRS, "warm": SCRATCH_WARM_ADDRS}
# CHK-SCR-RESET golden per reset event (hw/sys/sep/doc/cpu.adoc, Dual Scratch Register
# Banks): sep_cpu_reset_n clears the warm bank and the cold bank retains its data;
# sep_reset_n clears both.
SCR_RESET_EXPECT = {
    "WDT_PULSE": {"warm": "cleared", "cold": "retained"},
    "COLD": {"warm": "cleared", "cold": "cleared"},
}

N_WRITES = 8  # writes per register class (fixed by the entry)
LANES = ("64", "lo", "hi")
# The lanes that reach bit 0 of a register (a high-half write carries no field bit).
LOW_LANES = ("64", "lo")
# The lanes that carry bits 63:32.
HIGH_LANES = ("64", "hi")
MIN_CLASS_WRITES = 4  # SEP_NMI_VEC writes that carry each drawn class of data bits
# Bounded waits (environment choices, logged).
RESET_BOUND = 2_000  # clk_i cycles for a reset tap to read 1 after a pulse
PULSE_CYCLES = 16  # low width of a wdt_rst_ni or rst_ni pulse
STATUS_GAP = 64  # idle gap between the two baseline status reads
REFCNT_ALLOW = 2  # clk_ref_i edges a read may differ from the edge count
# A reload crosses in at most three reference-clock periods plus three CPU-clock periods
# (doc/programmer/src/sep-smc-common.adoc:526-527).
REFCNT_CROSS_REF = 3
REFCNT_CROSS_CPU = 3
# clk_ref_i edges for the way back: the count is synchronized into the CPU clock domain for
# reads (doc/trm/src/clock_domains.adoc:105-106), with no stated latency (environment choice).
REFCNT_READBACK = 1
REFCNT_POLL = 400  # bound on the poll reads of one REFERENCE_COUNTER write
BYTE_OFFSETS = (1, 3)  # byte offsets of the scratch byte reads


class _Cfg:
    """Seed-drawn configuration of the leaf (single source of truth)."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed

        def rand64() -> int:
            return rng.getrandbits(64)

        # SEP_VERSION_ID: 8 values, one of them all-ones, at a drawn position. At
        # least 4 writes, the all-ones write among them, use a lane that reaches the
        # version_id field (64-bit lane or low half).
        vals = [rand64() for _ in range(N_WRITES)]
        ones = rng.randrange(N_WRITES)
        vals[ones] = M64
        others = [i for i in range(N_WRITES) if i != ones]
        rng.shuffle(others)
        low = {ones, *others[:3]}
        self.ver = [
            (v, rng.choice(LOW_LANES) if i in low else rng.choice(LANES))
            for i, v in enumerate(vals)
        ]

        # SEP_NMI_VEC before the lock: bit 0 set in at least 4 writes and bits
        # 63:32 non-zero in at least 4, each on a lane that carries those bits.
        idx = list(range(N_WRITES))
        rng.shuffle(idx)
        bit0 = set(idx[:4])
        rng.shuffle(idx)
        upper = set(idx[:4])
        pre = []
        for i in range(N_WRITES):
            v = rng.getrandbits(32) & ~1
            if i in bit0:
                v |= 1
            hi = rng.randrange(1, 1 << 32) if i in upper else 0
            lanes = [
                x
                for x in LANES
                if (x in LOW_LANES or i not in bit0) and (x in HIGH_LANES or i not in upper)
            ]
            pre.append(((hi << 32) | v, rng.choice(lanes)))
        self.nmi_pre = pre

        # SEP_NMI_VEC after the lock: at least 4 writes on the 64-bit lane or the
        # low half; bits 63:32 non-zero in at least 4 on a lane that carries
        # them. The low word is drawn against the stored vector when the leaf
        # runs, so it always differs in bits 31:1.
        rng.shuffle(idx)
        low_lane = set(idx[:4])
        rng.shuffle(idx)
        upper = set(idx[:4])
        self.nmi_post = []
        for i in range(N_WRITES):
            lanes = LOW_LANES if i in low_lane else LANES
            lane = rng.choice([x for x in lanes if x in HIGH_LANES or i not in upper])
            hi = rng.randrange(1, 1 << 32) if i in upper else rng.getrandbits(32)
            self.nmi_post.append((hi, rng.getrandbits(32), lane))

        # Lock writes: 0 three times and all-ones once, in a drawn order. A lane
        # that reaches bit 0 is drawn, so every lock write reaches the field.
        kinds = [0, 0, 0, M64]
        rng.shuffle(kinds)
        self.lock_writes = [(k, rng.choice(LOW_LANES)) for k in kinds]

        # Field-vector leg: register order and the lane of each low write.
        self.rw_order = list(RW_FIELD_REGS)
        rng.shuffle(self.rw_order)
        self.rw_lane = {n: (rng.choice(LOW_LANES), rng.choice(LOW_LANES)) for n in RW_FIELD_REGS}
        self.lock0_lane = {n: rng.choice(LOW_LANES) for n in LOCK_REGS}

        # TIMEOUT_CLEAR / TIMEOUT_MODE: 8 values each, one all-ones on a lane that
        # reaches bit 0.
        self.timeout = {}
        for name in WO_REGS:
            vals = [rand64() for _ in range(N_WRITES)]
            ones = rng.randrange(N_WRITES)
            vals[ones] = M64
            lanes = [rng.choice(LANES) for _ in vals]
            if lanes[ones] not in LOW_LANES:
                lanes[ones] = "lo"
            self.timeout[name] = list(zip(vals, lanes))

        # Status registers: random upper bits of the complement write and a
        # lane that reaches bit 0.
        self.sense_upper = {n: rng.getrandbits(63) << 1 for n in SENSE_REGS}
        self.sense_lane = {n: rng.choice(LOW_LANES) for n in SENSE_REGS}

        # Scratch event sequence.
        self.events = self._draw_events(rng)
        self.perm: list[list[int]] = []
        self.shape: list[str] = []
        self.half_order: list[str] = []
        used: set[int] = set()
        self.values: list[list[tuple[int, int]]] = []
        shapes_seen = {"cold": set(), "warm": set()}
        bank_events = [e for e in self.events if e != "WDT_PULSE" and e != "COLD"]
        # Both shapes for each bank: the first two writes of a bank take the
        # two shapes in a drawn order; later writes draw a shape.
        first_two: dict[str, list[str]] = {}
        for b in ("cold", "warm"):
            pair = ["64", "2x32"]
            rng.shuffle(pair)
            first_two[b] = pair
        n_by_bank = {"cold": 0, "warm": 0}
        for ev in self.events:
            if ev in ("WDT_PULSE", "COLD"):
                self.perm.append([])
                self.shape.append("")
                self.half_order.append("")
                self.values.append([])
                continue
            b = ev.split(":")[1]
            k = n_by_bank[b]
            n_by_bank[b] += 1
            shape = first_two[b][k] if k < 2 else rng.choice(("64", "2x32"))
            shapes_seen[b].add(shape)
            perm = list(range(SCRATCH_N))
            rng.shuffle(perm)
            vals = []
            for _ in range(SCRATCH_N):
                while True:
                    lo = rng.randrange(1, 1 << 32)
                    if lo not in used:
                        used.add(lo)
                        break
                vals.append((lo, rng.randrange(1, 1 << 32)))
            self.perm.append(perm)
            self.shape.append(shape)
            self.half_order.append(rng.choice(("lo_first", "hi_first")))
            self.values.append(vals)
        assert all(s == {"64", "2x32"} for s in shapes_seen.values()), shapes_seen
        assert len(bank_events) >= 4

        # REFERENCE_COUNTER: bits 63:32 all ones, bits 31:0 below 2^31 so the
        # count does not carry out of bit 63 during the poll; then bits 63:55
        # zero and bits 47:32 not all ones.
        self.refcnt = [(M32 << 32) | rng.getrandbits(31)]
        w = rng.getrandbits(55)
        if (w >> 32) & 0xFFFF == 0xFFFF:
            w ^= 1 << 32
        self.refcnt.append(w)
        # Scratch byte reads: a warm register and a data word whose four bytes
        # differ pairwise, so a byte from the wrong offset never matches.
        self.byte_reg = rng.randrange(SCRATCH_N)
        while True:
            lo = rng.getrandbits(32)
            if len({(lo >> (8 * k)) & 0xFF for k in range(4)}) == 4:
                break
        self.byte_word = (rng.getrandbits(32) << 32) | lo

    @staticmethod
    def _draw_events(rng: SepSeededRng) -> list[str]:
        """4 to 10 events: at least one WDT_PULSE and one COLD, each after a
        write to both banks since the previous reset event, and at least two
        WRITE_BANK events for each bank."""
        while True:
            n = rng.randrange(4, 11)
            seq: list[str] = []
            for _ in range(n):
                seq.append(rng.choice(("WRITE_BANK:cold", "WRITE_BANK:warm", "WDT_PULSE", "COLD")))
            if "WDT_PULSE" not in seq or "COLD" not in seq:
                continue
            if sum(e == "WRITE_BANK:cold" for e in seq) < 2:
                continue
            if sum(e == "WRITE_BANK:warm" for e in seq) < 2:
                continue
            ok = True
            since: set[str] = set()
            for e in seq:
                if e.startswith("WRITE_BANK"):
                    since.add(e)
                elif since != {"WRITE_BANK:cold", "WRITE_BANK:warm"}:
                    ok = False
                    break
                else:
                    since = set()
            if ok:
                return seq


@pyuvm.test()
class sep_cpu_ctrl_reg_shape_test(sep_base_test):
    """SEP_CPU_CTRL read-only, locked and inert registers; scratch write shapes."""

    required_evidence = (
        "CHK-CC-RO",
        "CHK-NMI-DEFAULT",
        "CHK-NMI-LOCK",
        "CHK-CC-INERT",
        "CHK-CC-TIMEOUT-INTR",
        "CHK-SCR-SHAPE",
        "CHK-SCR-RESET",
        "CHK-CC-FIELDS",
        "CHK-REFCNT-HIGH",
        "CHK-SCR-BYTE",
        "CHK-CSR-CONC-RW",
    )

    # -- access primitives --------------------------------------------------

    async def _write(
        self, addr: int, value: int, lane: str, *, tolerant: bool, check: str = ""
    ) -> int:
        """One full-strobe write on ``lane``. Returns the response code.

        ``tolerant`` accepts any response code: the scoreboard and this method
        score only its arrival, and the caller grades the code, or logs it when
        no TT text states it. A missing response fails at the AXI response timeout
        of the agent. ``check`` names the check that owns the response.
        """
        if lane == "64":
            a, data, n, size = addr, value & M64, 8, 3
        elif lane == "lo":
            a, data, n, size = addr, value & M32, 4, 2
        else:
            a, data, n, size = addr + 4, (value >> 32) & M32, 4, 2
        seq = SepAxiAccessSeq(
            "ccshape_wr",
            op=SepAxiOp.WRITE,
            addr=a,
            wdata=data,
            length=n,
            size=size,
            allow_unverified_write_resp=tolerant,
        )
        await self.start_seq(seq)
        if not tolerant and not seq.resp_ok:
            owner = f"{check} FAIL: " if check else ""
            raise AssertionError(
                f"{owner}write @0x{a:08x} lane={lane} resp={seq.resp_code} expect=0"
            )
        self.responses += 1
        return seq.resp_code

    async def _read64(self, addr: int) -> int:
        seq = SepAxiAccessSeq("ccshape_rd", op=SepAxiOp.READ, addr=addr, length=8, size=3)
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"64-bit read @0x{addr:08x} resp={seq.resp_code}")
        return seq.rdata & M64

    # -- CPU control leg ----------------------------------------------------

    async def _version_id(self) -> None:
        cfg = self.tcfg
        first = await self._read64(VERSION_ID)
        fc = field_compare(first, VERSION_RESET, VERSION_FIELD)
        assert fc.ok, f"CTRL-MISSING CC-RO-FIRST: SEP_VERSION_ID before any write {fc.fields()}"
        self.logger.info("CTRL-CC-RO-FIRST seen: SEP_VERSION_ID before any write %s", fc.fields())
        open_graded_window(TEST, self.logger)
        for i, (v, lane) in enumerate(cfg.ver):
            resp = await self._write(VERSION_ID, v, lane, tolerant=True)
            got = await self._read64(VERSION_ID)
            fc = field_compare(got, VERSION_RESET, VERSION_FIELD)
            line = f"write={i} lane={lane} wdata=0x{v:016x} resp={resp} {fc.fields()}"
            assert fc.ok, f"CHK-CC-RO FAIL: {line}"
            self.logger.info("CHK-CC-RO PASS: %s", line)
        close_graded_window(self.logger)
        n_low = sum(1 for _v, lane in cfg.ver if lane in LOW_LANES)
        ones_low = any(v == M64 and lane in LOW_LANES for v, lane in cfg.ver)
        assert n_low >= 4 and ones_low, (
            f"CHK-CC-RO FAIL: {n_low} writes reach the field (all-ones on a field lane: "
            f"{ones_low}); at least 4 and the all-ones write are needed"
        )
        self.logger.info(
            "CHK-CC-RO PASS: SEP_VERSION_ID[31:0]=0x%08x after %d writes field_lane_writes=%d",
            VERSION_RESET,
            len(cfg.ver),
            n_low,
        )

    async def _nmi(self) -> None:
        cfg = self.tcfg
        # Step 3: first read, before any write: the RDL reset value.
        first = await self._read64(NMI_VEC)
        fc = field_compare(first, NMI_RESET, NMI_FIELD | NMI_RSVD0)
        assert fc.ok, f"CHK-NMI-DEFAULT FAIL: first_read=0x{first:016x} {fc.fields()}"
        self.logger.info("CHK-NMI-DEFAULT PASS: first_read=0x%016x %s", first, fc.fields())
        model = NMI_RESET & NMI_FIELD

        # Step 4: writes before the lock (control CTRL-NMI-STORE).
        for i, (v, lane) in enumerate(cfg.nmi_pre):
            await self._write(NMI_VEC, v, lane, tolerant=False)
            if lane != "hi":
                model = v & NMI_FIELD
            got = await self._read64(NMI_VEC)
            fc = field_compare(got, model, NMI_FIELD | NMI_RSVD0)
            line = f"write={i} lane={lane} wdata=0x{v:016x} {fc.fields()}"
            assert fc.ok, f"CTRL-NMI-STORE FAIL: {line}"
            self.logger.info("CTRL-NMI-STORE LOG: %s", line)
        n_bit0 = sum(1 for v, lane in cfg.nmi_pre if v & NMI_RSVD0 and lane in LOW_LANES)
        n_upper = sum(1 for v, lane in cfg.nmi_pre if v >> 32 and lane in HIGH_LANES)
        counts = f"bit0_lane_writes={n_bit0} upper_lane_writes={n_upper}"
        assert min(n_bit0, n_upper) >= MIN_CLASS_WRITES, (
            f"CTRL-NMI-STORE FAIL: {counts}, at least {MIN_CLASS_WRITES} of each are needed"
        )
        self.logger.info(
            "CTRL-NMI-STORE: writes=%d bit0=0 bits31:1_exact model=0x%08x %s",
            len(cfg.nmi_pre),
            model,
            counts,
        )

        # Step 5: lock (control: the readback shows both values).
        lk0 = await self._read64(NMI_LOCK)
        fc0 = field_compare(lk0, SEP_CPU_CTRL.reset("SEP_NMI_VEC_LOCK") & LOCK_FIELD, LOCK_FIELD)
        assert fc0.ok, f"CHK-NMI-LOCK FAIL: lock before the set {fc0.fields()}"
        await self._write(NMI_LOCK, 1, "64", tolerant=False)
        lk1 = await self._read64(NMI_LOCK)
        fc1 = field_compare(lk1, LOCK_FIELD, LOCK_FIELD)
        assert fc1.ok, f"CHK-NMI-LOCK FAIL: lock after the write of 1 {fc1.fields()}"
        self.logger.info("CTRL-NMI-LOCK-SET: before=%d after=%d", lk0 & 1, lk1 & 1)

        # Step 6: writes after the lock.
        open_graded_window(TEST, self.logger)
        vec = model
        for i, (hi, lo_raw, lane) in enumerate(cfg.nmi_post):
            # Low word differs from the stored vector in bits 31:1.
            lo = lo_raw & M32
            if (lo & NMI_FIELD) == vec:
                lo ^= 0x2
            v = (hi << 32) | lo
            assert lane == "hi" or (v & NMI_FIELD) != vec
            resp = await self._write(NMI_VEC, v, lane, tolerant=True)
            got = await self._read64(NMI_VEC)
            fc = field_compare(got, vec, NMI_FIELD | NMI_RSVD0)
            line = f"write={i} lane={lane} wdata=0x{v:016x} resp={resp} {fc.fields()}"
            assert fc.ok, f"CHK-NMI-LOCK FAIL: locked vector write changed bits 31:0: {line}"
            self.logger.info("CHK-NMI-LOCK PASS: %s", line)
        n_low = sum(1 for _hi, _lo, lane in cfg.nmi_post if lane in LOW_LANES)
        n_upper = sum(1 for hi, _lo, lane in cfg.nmi_post if hi and lane in HIGH_LANES)
        counts = f"low_lane_writes={n_low} upper_lane_writes={n_upper}"
        assert min(n_low, n_upper) >= MIN_CLASS_WRITES, (
            f"CHK-NMI-LOCK FAIL: locked writes {counts}, at least {MIN_CLASS_WRITES} of each "
            f"are needed"
        )

        # Step 7: lock write cases.
        n0 = n1 = 0
        for k, lane in cfg.lock_writes:
            resp = await self._write(NMI_LOCK, k, lane, tolerant=True)
            got = await self._read64(NMI_LOCK)
            fc = field_compare(got, LOCK_FIELD, LOCK_FIELD)
            line = f"wdata=0x{k:x} lane={lane} resp={resp} expect_resp={RESP_OKAY} {fc.fields()}"
            assert fc.ok and resp == RESP_OKAY, f"CHK-NMI-LOCK FAIL: lock write: {line}"
            self.logger.info("CHK-NMI-LOCK PASS: %s", line)
            n0 += int(k == 0)
            n1 += int(k == M64)
        close_graded_window(self.logger)
        self.logger.info(
            "CHK-NMI-LOCK PASS: locked_writes=%d %s vec=0x%08x unchanged lock write-0 x%d and "
            "all-ones x%d stay 1",
            len(cfg.nmi_post),
            counts,
            vec,
            n0,
            n1,
        )

    async def _timeout_and_status(self) -> None:
        cfg = self.tcfg
        n_before = self.responses
        ones = dict.fromkeys(WO_REGS, 0)
        open_graded_window(TEST, self.logger)
        for name in WO_REGS:
            addr, field = SEP_CPU_CTRL.addr(name), SEP_CPU_CTRL.mask_all(name)
            for i, (v, lane) in enumerate(cfg.timeout[name]):
                resp = await self._write(addr, v, lane, tolerant=False, check="CHK-CC-INERT")
                self.logger.info(
                    "CHK-CC-INERT PASS: reg=%s write=%d wdata=0x%016x lane=%s resp=%d expect=0",
                    name,
                    i,
                    v,
                    lane,
                    resp,
                )
                ones[name] += int(lane in LOW_LANES and v & field != 0)
                fc = field_compare(await self._read64(TIMEOUT_INTERRUPT), TI_RESET, TI_FIELD)
                line = (
                    f"reg=TIMEOUT_INTERRUPT after {name} write={i} wdata=0x{v:016x} "
                    f"lane={lane} {fc.fields()}"
                )
                assert fc.ok, f"CHK-CC-TIMEOUT-INTR FAIL: {line}"
                self.logger.info("CHK-CC-TIMEOUT-INTR PASS: %s", line)
        close_graded_window(self.logger)
        n_timeout = self.responses - n_before
        assert n_timeout == 2 * N_WRITES, (
            f"CHK-CC-INERT FAIL: timeout writes responses={n_timeout}/{2 * N_WRITES}"
        )
        counts = " ".join(f"{name}_bit0_ones={n}" for name, n in ones.items())
        assert min(ones.values()) >= 1, (
            f"CTRL-MISSING CC-TIMEOUT-ONE: {counts}, at least 1 of each is needed"
        )
        self.logger.info(
            "CHK-CC-TIMEOUT-INTR PASS: reg=TIMEOUT_INTERRUPT reads 0x%x after each of %d writes %s",
            TI_RESET,
            n_timeout,
            counts,
        )

        # Step 9: status registers.
        base: dict[str, int] = {}
        for name, (addr, field) in SENSE_REGS.items():
            r1 = await self._read64(addr)
            await ClockCycles(cocotb.top.clk_i, STATUS_GAP)
            r2 = await self._read64(addr)
            assert (r1 & field) == (r2 & field), (
                f"CHK-CC-INERT FAIL: precondition, {name} bit 0 changed between the baseline "
                f"reads (0x{r1:x} -> 0x{r2:x}); a changing input cannot show an inert write"
            )
            base[name] = r2 & field
            self.logger.info("CTRL-CC-INERT-BASE: reg=%s reads=0x%x,0x%x", name, r1, r2)
        n_status = 0
        after: dict[str, int] = {}
        open_graded_window(TEST, self.logger)
        for name, (addr, field) in SENSE_REGS.items():
            v = cfg.sense_upper[name] | ((~base[name]) & field)
            lane = cfg.sense_lane[name]
            n0 = self.responses
            resp = await self._write(addr, v, lane, tolerant=True)
            n_status += self.responses - n0
            got = await self._read64(addr)
            fc = field_compare(got, base[name], field)
            line = f"reg={name} wdata=0x{v:016x} lane={lane} resp={resp} {fc.fields()}"
            assert fc.ok, f"CHK-CC-INERT FAIL: read-only bit changed by a write: {line}"
            self.logger.info("CHK-CC-INERT PASS: %s", line)
            after[name] = got & field
        close_graded_window(self.logger)
        total = n_timeout + n_status
        self.logger.info(
            "CHK-CC-INERT PASS: sep_sense=%d smc_sense=%d unchanged responses=%d/%d",
            after["SEP_FUSE_SENSE_STATUS"],
            after["SMC_FUSE_SENSE_STATUS"],
            total,
            2 * N_WRITES + len(SENSE_REGS),
        )

    # -- field-vector leg -----------------------------------------------------

    async def _fields_read(self, name: str) -> FieldCompare:
        """Read ``name`` and compare its field bits with the write model."""
        got = await self._read64(SEP_CPU_CTRL.addr(name))
        return field_compare(got, self.cc_model[name], SEP_CPU_CTRL.mask_all(name) & M32)

    async def _fields_check(self, name: str, step: str, exp: int, resp: int) -> None:
        """Grade ``name`` after a write to it, then every other register of the leg.

        The sweep runs after each graded write, because a later write of 0 can clear a
        wrong landing of an earlier write of 1.
        """
        self.cc_model[name] = exp
        fc = await self._fields_read(name)
        line = f"reg={name} step={step} resp={resp} {fc.fields()}"
        assert fc.ok, f"CHK-CC-FIELDS FAIL: {line}"
        self.logger.info("CHK-CC-FIELDS PASS: %s", line)
        self.cc_fields += 1
        seen = []
        for other in CC_REGS:
            if other == name:
                continue
            fc = await self._fields_read(other)
            assert fc.ok, (
                f"CHK-CC-FIELDS FAIL: reg={other} step=sweep after={name}/{step} {fc.fields()}"
            )
            seen.append(f"{other}=0x{fc.got & fc.mask:x}")
        self.logger.info(
            "CHK-CC-FIELDS PASS: step=sweep after=%s/%s unchanged=%d %s",
            name,
            step,
            len(seen),
            " ".join(seen),
        )
        self.cc_sweep += len(seen)

    async def _fields_step(self, name: str, step: str, value: int, lane: str, exp: int) -> None:
        resp = await self._write(
            SEP_CPU_CTRL.addr(name), value, lane, tolerant=False, check="CHK-CC-FIELDS"
        )
        await self._fields_check(name, step, exp, resp)

    async def _write_rw_fields(self, bit: int) -> None:
        """Write ``bit`` to every ``sw=rw`` field of the leg.

        The next sweep grades each value that no later write replaces.
        """
        cfg = self.tcfg
        for name in cfg.rw_order:
            value = SEP_CPU_CTRL.mask_all(name) & M32 if bit else 0
            lane1, lane0 = cfg.rw_lane[name]
            lane = lane1 if bit else lane0
            await self._write(SEP_CPU_CTRL.addr(name), value, lane, tolerant=False)
            self.cc_model[name] = value

    async def _field_vectors(self) -> None:
        """Write 1, hold, write 0, hold; write 0 over a background of 1; locks, W1P, RO, WO."""
        cfg = self.tcfg
        self.cc_model = {name: SEP_CPU_CTRL.reset(name) for name in CC_REGS}
        for name in RO_STATUS_REGS:
            got = await self._read64(SEP_CPU_CTRL.addr(name))
            field = SEP_CPU_CTRL.mask_all(name) & M32
            fc = field_compare(got, SEP_CPU_CTRL.reset(name) & field, field)
            assert fc.ok, f"CTRL-CC-FIELDS-BASE FAIL: reg={name} {fc.fields()}"
            self.logger.info("CTRL-CC-FIELDS-BASE: reg=%s %s", name, fc.fields())
        open_graded_window(TEST, self.logger)
        for name in cfg.rw_order:
            ones = SEP_CPU_CTRL.mask_all(name) & M32
            lane1, lane0 = cfg.rw_lane[name]
            await self._fields_step(name, f"write1/{lane1}", ones, lane1, ones)
            await self._fields_step(name, "hold1/hi", M64, "hi", ones)
            await self._fields_step(name, f"write0/{lane0}", 0, lane0, 0)
            await self._fields_step(name, "hold0/hi", M64, "hi", 0)
        # The other RW registers hold 1 during each write of 0 to an RW register or a
        # lock, so a landing of the 0 shows. The write back to 1 uses the same lane.
        await self._write_rw_fields(1)
        for name in cfg.rw_order:
            ones = SEP_CPU_CTRL.mask_all(name) & M32
            lane0 = cfg.rw_lane[name][1]
            await self._fields_step(name, f"write0_bg1/{lane0}", 0, lane0, 0)
            await self._write(
                SEP_CPU_CTRL.addr(name), ones, lane0, tolerant=False, check="CHK-CC-FIELDS"
            )
            self.cc_model[name] = ones
        for name in LOCK_REGS:
            lane = cfg.lock0_lane[name]
            await self._fields_step(name, f"write0/{lane}", 0, lane, 0)
        await self._write_rw_fields(0)
        await self._fields_step(KM_WIPE, "hold0/hi", M64, "hi", 0)
        for name in W1P_REGS:
            await self._fields_step(name, "write1/64", M64, "64", 0)
            await self._fields_step(name, "hold0/hi", M64, "hi", 0)
        for name in RO_STATUS_REGS:
            resp = await self._write(SEP_CPU_CTRL.addr(name), M64, "64", tolerant=True)
            self.logger.info(
                "INFO-CC-WR-RESP reg=%s wdata=0x%016x lane=64 resp=%d", name, M64, resp
            )
            await self._fields_check(name, "write1/64", SEP_CPU_CTRL.reset(name), resp)
        close_graded_window(self.logger)
        n_exp = 5 * len(RW_FIELD_REGS) + len(LOCK_REGS) + 1 + 2 * len(W1P_REGS)
        n_exp += len(RO_STATUS_REGS)
        assert self.cc_fields == n_exp, (
            f"CHK-CC-FIELDS FAIL: {self.cc_fields} register checks, expected {n_exp}"
        )
        n_sweep = n_exp * (len(CC_REGS) - 1)
        assert self.cc_sweep == n_sweep, (
            f"CHK-CC-FIELDS FAIL: {self.cc_sweep} sweep checks, expected {n_sweep}"
        )
        self.logger.info(
            "CHK-CC-FIELDS PASS: field-vector checks=%d sweep checks=%d",
            self.cc_fields,
            self.cc_sweep,
        )
        n_wo = 0
        for name in WO_REGS:
            seq = SepAxiAccessSeq(
                "ccshape_wo_rd", op=SepAxiOp.READ, addr=SEP_CPU_CTRL.addr(name), length=8, size=3
            )
            await self.start_seq(seq)
            self.logger.info(
                "CHK-CC-INERT PASS: reg=%s read response arrived resp=%d, rdata=0x%016x not graded",
                name,
                seq.resp_code,
                seq.rdata,
            )
            n_wo += 1
        line = f"write-only register read responses={n_wo}/{len(WO_REGS)}"
        assert n_wo == len(WO_REGS), f"CHK-CC-INERT FAIL: {line}"
        self.logger.info("CHK-CC-INERT PASS: %s", line)

    async def _csr_conc_rw(self) -> None:
        """CHK-CSR-CONC-RW on sep_cpu_ctrl_reg, with the graded window closed."""
        conc = SepCsrConcRw(self, self.tcfg.seed)
        blk = cpu_ctrl_block()
        await conc.run_block(blk)
        await conc.restore([blk])
        conc.summary(1)

    # -- scratch leg ----------------------------------------------------------

    def _all_regs(self) -> list[tuple[str, int, int]]:
        return [(b, i, BANKS[b][i]) for b in ("cold", "warm") for i in range(SCRATCH_N)]

    async def _read_all(self) -> dict[tuple[str, int], int]:
        return {(b, i): await self._read64(a) for b, i, a in self._all_regs()}

    async def _write_lanes(self, addr: int, v: int, *lanes: str) -> str:
        """Write a scratch register on each lane in order; return the OKAY codes as text."""
        resps = []
        for lane in lanes:
            resp = await self._write(addr, v, lane, tolerant=False, check="CHK-SCR-SHAPE")
            resps.append(f"resp_{lane}={resp}")
        return " ".join(resps)

    def _probe_cold(self, i: int) -> int:
        return self.rd(cocotb.top.scratch_cold_probe_o, M32 << (32 * i)) >> (32 * i)

    async def _sample_cold(self, i: int) -> int:
        """Word ``i`` of ``scratch_cold_probe_o`` one clock after a readback."""
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        probe = self._probe_cold(i)
        await RisingEdge(cocotb.top.clk_i)
        return probe

    async def _hi_first_mid(self, bank: str, i: int, addr: int, v: int, pre: int) -> str:
        """Write the high half alone, then grade that the low word is still ``pre``.

        Bits 63:32 have no field, so the high-half write changes no field: the
        64-bit readback and, for the cold bank, the probe word show the value
        from before that write.
        """
        resp = await self._write_lanes(addr, v, "hi")
        mid = await self._read64(addr)
        fc = field_compare(mid, pre, SCR_FIELD)
        probe = await self._sample_cold(i) if bank == "cold" else None
        text = f"{resp} after_hi: low_word=0x{mid & SCR_FIELD:08x} {fc.fields()}" + (
            "" if probe is None else f" cold_probe=0x{probe:08x}"
        )
        assert fc.ok, f"CHK-SCR-SHAPE FAIL: high-half write changed the low word: {text}"
        assert probe is None or probe == pre, (
            f"CHK-SCR-SHAPE FAIL: high-half write changed the cold probe word: {text}"
        )
        return text

    async def _write_bank(self, step: int) -> None:
        cfg = self.tcfg
        bank = cfg.events[step].split(":")[1]
        perm, shape, order = cfg.perm[step], cfg.shape[step], cfg.half_order[step]
        for j, i in enumerate(perm):
            lo, hi = cfg.values[step][j]
            addr = BANKS[bank][i]
            pre = self.snapshot[(bank, i)]
            hi_first = shape == "2x32" and order == "hi_first"
            if hi_first and hi == pre:
                # A high word equal to the stored low word cannot show a
                # high-half write that reaches the field.
                hi ^= 1
            open_graded_window(TEST, self.logger)
            mid = ""
            if hi_first:
                mid = " " + await self._hi_first_mid(bank, i, addr, (hi << 32) | lo, pre)
                resps = await self._write_lanes(addr, (hi << 32) | lo, "lo")
            else:
                lanes = ("64",) if shape == "64" else ("lo", "hi")
                resps = await self._write_lanes(addr, (hi << 32) | lo, *lanes)
            got = await self._read64(addr)
            close_graded_window(self.logger)
            fc = field_compare(got, lo, SCR_FIELD)
            probe = await self._sample_cold(i) if bank == "cold" else None
            line = (
                f"bank={bank} index={i} order={perm} shape={shape}"
                f"{'' if shape == '64' else '(' + order + ')'} low_word=0x{got & SCR_FIELD:08x} "
                f"upper32_written=0x{hi:08x} {resps} {fc.fields()}"
                + ("" if probe is None else f" cold_probe=0x{probe:08x}")
                + (f" before_hi=0x{pre:08x}{mid}" if hi_first else "")
            )
            assert fc.ok, f"CHK-SCR-SHAPE FAIL: {line}"
            assert probe is None or probe == lo, f"CHK-SCR-SHAPE FAIL: cold probe {line}"
            # Neighbour compare (control) against the snapshot.
            same = 0
            for b2, i2, a2 in self._all_regs():
                if (b2, i2) == (bank, i):
                    continue
                r = await self._read64(a2)
                exp = self.snapshot[(b2, i2)]
                assert (r & SCR_FIELD) == exp, (
                    f"CTRL-SCR-NEIGHBOUR FAIL: write bank={bank} index={i} changed "
                    f"bank={b2} index={i2}: 0x{r & SCR_FIELD:08x} != 0x{exp:08x}"
                )
                same += 1
            self.logger.info(
                "CTRL-SCR-NEIGHBOUR: bank=%s index=%d neighbours_unchanged=%d/%d",
                bank,
                i,
                same,
                2 * SCRATCH_N - 1,
            )
            self.logger.info("CHK-SCR-SHAPE PASS: %s", line)
            self.scr_shape_lines += 1
            self.snapshot[(bank, i)] = lo

    async def _wait_high(self, sig, name: str) -> int:
        for n in range(1, RESET_BOUND + 1):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            if self.rd(sig, allow_unknown=True):
                await RisingEdge(cocotb.top.clk_i)
                return n
        raise AssertionError(f"{name} did not read 1 within {RESET_BOUND} clk_i cycles")

    async def _reset_event(self, step: int) -> None:
        cfg = self.tcfg
        ev = cfg.events[step]
        dut = cocotb.top
        before = dict(self.snapshot)
        if ev == "WDT_PULSE":
            await RisingEdge(dut.clk_i)
            dut.wdt_rst_ni_i.value = 0
            await ClockCycles(dut.clk_i, PULSE_CYCLES)
            dut.wdt_rst_ni_i.value = 1
            n = await self._wait_high(dut.sep_cpu_reset_n_o, "sep_cpu_reset_n_o")
            self.logger.info(
                "INFO-WDT-PULSE: low=%d sep_cpu_reset_n_o high after %d", PULSE_CYCLES, n
            )
        else:
            await self.pulse_rst_ni(hold_cycles=PULSE_CYCLES, release_bound=RESET_BOUND)
        rb = await self._read_all()
        cls = {}
        for b in ("cold", "warm"):
            cleared = all((rb[(b, i)] & SCR_FIELD) == SCR_RESET for i in range(SCRATCH_N))
            retained = all((rb[(b, i)] & SCR_FIELD) == before[(b, i)] for i in range(SCRATCH_N))
            cls[b] = "cleared" if cleared else ("retained" if retained else "mixed")
        exp = SCR_RESET_EXPECT[ev]
        # Every word written since the last reset event differs from the reset value,
        # so a cleared bank and a retained bank read differently.
        armed = sum(int(v != SCR_RESET) for v in before.values())
        line = (
            f"step={step} event={ev} warm={cls['warm']} cold={cls['cold']} "
            f"expect_warm={exp['warm']} expect_cold={exp['cold']} armed_words={armed}/{len(before)}"
        )
        assert (cls["warm"], cls["cold"]) == (exp["warm"], exp["cold"]) and armed == len(before), (
            f"CHK-SCR-RESET FAIL: {line}"
        )
        self.logger.info("CHK-SCR-RESET PASS: %s", line)
        self.snapshot = {
            (b, i): (SCR_RESET if exp[b] == "cleared" else before[(b, i)])
            for b in ("cold", "warm")
            for i in range(SCRATCH_N)
        }

    async def _scratch(self) -> None:
        cfg = self.tcfg
        rb = await self._read_all()
        self.snapshot = {k: v & SCR_FIELD for k, v in rb.items()}
        self.logger.info(
            "INFO-SCR-SNAPSHOT LOG: %s",
            " ".join(f"{b}[{i}]=0x{v:08x}" for (b, i), v in self.snapshot.items()),
        )
        for step, ev in enumerate(cfg.events):
            if ev.startswith("WRITE_BANK"):
                await self._write_bank(step)
            else:
                await self._reset_event(step)

    # -- reference counter and scratch byte reads ------------------------------

    def _refcnt_land(self) -> int:
        """Last ``clk_ref_i`` edge after the write response at which a read that starts can
        still return the previous count. The write is accepted at or before its response, and
        a window of x periods holds at most floor(x) + 1 rising edges."""
        period = self._clock_periods_ns()
        ref = self._whole_ps(period["clk_ref_i"], "clk_ref_i period")
        cpu = self._whole_ps(period["clk_i"], "clk_i period")
        cross = REFCNT_CROSS_REF * ref + REFCNT_CROSS_CPU * cpu
        return cross // ref + 1 + REFCNT_READBACK

    async def _refcnt(self) -> None:
        cfg = self.tcfg
        land = self._refcnt_land()
        pins = SepPinEdgeCounter(("clk_ref_i",)).start()
        open_graded_window(TEST, self.logger)
        for i, w in enumerate(cfg.refcnt):
            old = await self._read64(REFCNT) & REFCNT_FIELD
            mark0 = pins.mark()
            await self._write(REFCNT, w, "64", tolerant=False)
            mark = pins.mark()
            v = prev = old
            for polls in range(1, REFCNT_POLL + 1):
                s = pins.since(mark, "clk_ref_i")
                v = await self._read64(REFCNT) & REFCNT_FIELD
                e = pins.since(mark, "clk_ref_i")
                lo, hi = w + max(0, s - land), w + e + REFCNT_ALLOW
                if lo <= v <= hi:
                    break
                old_max = old + pins.since(mark0, "clk_ref_i") + REFCNT_ALLOW
                assert s <= land and prev <= v <= old_max, (
                    f"CHK-REFCNT-HIGH FAIL: write={i} W=0x{w:016x} read 0x{v:016x} "
                    f"start_edges={s} edges={e} polls={polls} is not in "
                    f"[0x{lo:016x}, 0x{hi:016x}] and not the previous count in "
                    f"[0x{prev:016x}, 0x{old_max:016x}] (allowed up to start_edges={land})"
                )
                prev = v
            else:
                raise AssertionError(
                    f"CHK-REFCNT-HIGH FAIL: write={i} W=0x{w:016x} not read back in "
                    f"{REFCNT_POLL} reads (last 0x{v:016x})"
                )
            self.logger.info(
                "CHK-REFCNT-HIGH PASS: write=%d W=0x%016x old=0x%016x readback=0x%016x "
                "start_edges=%d edges=%d land_bound=%d polls=%d",
                i,
                w,
                old,
                v,
                s,
                e,
                land,
                polls,
            )
        close_graded_window(self.logger)
        await pins.stop()

    async def _scratch_bytes(self) -> None:
        cfg = self.tcfg
        addr = SCRATCH_WARM_ADDRS[cfg.byte_reg]
        exp = cfg.byte_word & SCR_FIELD
        await self._write(addr, cfg.byte_word, "64", tolerant=False)
        open_graded_window(TEST, self.logger)
        for k in BYTE_OFFSETS:
            got = await SepAxiRegDriver(self).read_byte(addr + k)
            want = (exp >> (8 * k)) & 0xFF
            line = f"warm[{cfg.byte_reg}] offset={k} word=0x{exp:08x} byte=0x{got:02x}"
            assert got == want, f"CHK-SCR-BYTE FAIL: {line} expected 0x{want:02x}"
            self.logger.info("CHK-SCR-BYTE PASS: %s", line)
        got = await self._read64(addr) & SCR_FIELD
        assert got == exp, f"CHK-SCR-BYTE FAIL: 64-bit readback 0x{got:08x} expected 0x{exp:08x}"
        self.logger.info("CHK-SCR-BYTE PASS: warm[%d] 64-bit readback=0x%08x", cfg.byte_reg, got)
        close_graded_window(self.logger)

    # -- leaf -----------------------------------------------------------------

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("INFO-SEED seed=%d", seed)
        self.tcfg = cfg = _Cfg(seed)
        self.responses = 0
        self.scr_shape_lines = 0
        self.cc_fields = 0
        self.cc_sweep = 0
        self.logger.info("INFO-DRAW ver=%s", " ".join(f"0x{v:016x}/{lane}" for v, lane in cfg.ver))
        self.logger.info(
            "INFO-DRAW nmi_pre=%s", " ".join(f"0x{v:016x}/{lane}" for v, lane in cfg.nmi_pre)
        )
        self.logger.info(
            "INFO-DRAW nmi_post=%s",
            " ".join(f"hi=0x{h:08x}/lo=0x{lo:08x}/{lane}" for h, lo, lane in cfg.nmi_post),
        )
        self.logger.info(
            "INFO-DRAW lock_writes=%s", " ".join(f"0x{k:x}/{lane}" for k, lane in cfg.lock_writes)
        )
        for name, vals in cfg.timeout.items():
            self.logger.info(
                "INFO-DRAW %s=%s", name, " ".join(f"0x{v:016x}/{lane}" for v, lane in vals)
            )
        self.logger.info(
            "INFO-DRAW sense_upper=%s sense_lane=%s",
            {k: hex(v) for k, v in cfg.sense_upper.items()},
            cfg.sense_lane,
        )
        self.logger.info(
            "INFO-DRAW rw_order=%s rw_lane=%s lock0_lane=%s",
            ",".join(cfg.rw_order),
            cfg.rw_lane,
            cfg.lock0_lane,
        )
        self.logger.info("INFO-DRAW events=%s", ",".join(cfg.events))
        self.logger.info(
            "INFO-DRAW refcnt=%s byte_reg=%d byte_word=0x%016x",
            " ".join(f"0x{w:016x}" for w in cfg.refcnt),
            cfg.byte_reg,
            cfg.byte_word,
        )
        for step, ev in enumerate(cfg.events):
            if ev.startswith("WRITE_BANK"):
                self.logger.info(
                    "INFO-DRAW step=%d %s perm=%s shape=%s half_order=%s values=%s",
                    step,
                    ev,
                    cfg.perm[step],
                    cfg.shape[step],
                    cfg.half_order[step],
                    " ".join(f"0x{h:08x}_{lo:08x}" for lo, h in cfg.values[step]),
                )
        self.logger.info(
            "INFO-CC-SHAPE env: reset_bound=%d clk_i pulse=%d status_gap=%d "
            "refcnt_allow=%d refcnt_land=%d refcnt_poll=%d",
            RESET_BOUND,
            PULSE_CYCLES,
            STATUS_GAP,
            REFCNT_ALLOW,
            self._refcnt_land(),
            REFCNT_POLL,
        )

        await self.bring_up_no_cpu()
        dut = cocotb.top
        await self._wait_high(dut.dbg_sep_reset_n_o, "dbg_sep_reset_n_o")

        await self._version_id()
        await self._field_vectors()
        await self._csr_conc_rw()
        await self._nmi()
        await self._timeout_and_status()
        await self._scratch()
        close_graded_window(self.logger)
        await self._refcnt()
        await self._scratch_bytes()

        n_scr = sum(1 for e in cfg.events if e.startswith("WRITE_BANK")) * SCRATCH_N
        assert self.scr_shape_lines == n_scr, (
            f"CHK-SCR-SHAPE FAIL: {self.scr_shape_lines} register checks, expected {n_scr}"
        )
        self.result_pass(TEST, seed, len(self.required_evidence))
