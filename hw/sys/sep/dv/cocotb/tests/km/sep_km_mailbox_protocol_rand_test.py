# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""KM mailbox STATUS, sticky errors, response modes, IRQ, flush and write separator follow the RDL.

no_cpu / +skip_fuse_sense. RANDCFG. KM stays in software reset.

``sep_km_command_set_rand_test`` uses the mailbox as a transport. A well-formed exchange
never reads an empty outbound FIFO or overruns a full inbound one, so it
cannot grade STATUS depth/full, the sticky error bits, IRQ_STATUS, or
SEP_CTRL's response modes and flush. Those accesses smash a frame in flight
and do not compose with a command stream.

KM is held (SW_RESET_N bit 0 = 0, the reset default). The SEP-facing mailbox
lives on cold reset, so the FIFOs and SEP registers stay alive while the KM
CPU cannot consume inbound words or push outbound ones. Fill, overflow and
underflow are then deterministic, and firmware cannot flush or fault the
mailbox under the host. A SEP_CTRL write after a deliberate underflow is a
register-block access, independent of the FIFO error path, and a 32-bit beat
must stay OKAY. A 64-bit beat at SEP_CTRL (offset 0x18) reaches past the
register file, and its single write response must be SLVERR or DECERR. One
BRESP covers the whole beat, so it cannot say which half, or which block,
refused it. The mailbox register block's own address decode is observed
instead (tb_top probe km_mbox_sep_wr_err_count_o / _addr_o): it must refuse
exactly one write, at the first offset past the RDL window, and the legal
32-bit writes must not trip it. The SEP_CTRL value after the beat is logged
and not graded because one BRESP cannot attribute the refusal to one half.
SEP_CTRL is then rewritten with a 32-bit beat so the cells after it start from
a known value.

Checkers:
  CHK-HELD     SW_RESET_N bit 0 reads 0: KM is held, so no firmware peer
  CHK-IDLE     reset STATUS and IRQ_STATUS match the empty golden
  CHK-UFL      empty SEP_READ_DATA -> SLVERR, data 0, outbound_underflow
               latches in STATUS and IRQ_STATUS
  CHK-CTRL     a 32-bit SEP_CTRL write immediately after that underflow is
               OKAY and reads back; the register is not the FIFO error path.
               A 64-bit write beat at SEP_CTRL returns SLVERR or DECERR
               with no timeout; the SEP_CTRL value after it is logged only
  CHK-CTRL-EP  the mailbox register block's address decode refuses the upper
               word of that 64-bit beat: its write-refusal count steps by
               exactly one, at the first offset past the RDL window
               (KM_MAILBOX_SEP_REG_MAP_SIZE), and does not step on the
               32-bit SEP_CTRL writes before and after it
  CHK-UFL-RESP SEP_CTRL.outbound_underflow_resp turns the same empty read
               into OKAY; the sticky bits stay set
  CHK-UFL-W1C  write-1-to-clear drops both sticky copies
  CHK-FILL     16 seeded writes fill inbound; STATUS depth/full/empty and
               IRQ_STATUS.inbound_write_space_avail track the golden
  CHK-OVR      a 17th write -> SLVERR, inbound_overflow latches, depth stays 16
  CHK-OVR-RESP SEP_CTRL.inbound_overflow_resp turns the next overrun into
               OKAY; the sticky bit stays; depth stays 16
  CHK-OVR-HEAD the head word of the inbound FIFO (KM-INFIFO tap) is the first
               fill word, separator 0, after the fill and after each of the two
               overruns: an overrun that writes into the full FIFO at the read
               slot, or that moves the read pointer, fails (key_manager
               architecture.adoc:234, "A write to a full FIFO drops the incoming
               word without changing queued data")
  INFO-OVR-QUEUE the fill digest and the overflow word; the inbound entries
               behind the head, and the absence of the overflow word among
               them, are graded by CHK-KMBOX-OVR-DRAIN in
               sep_km_mailbox_km_side_rand_test
  Aggregator [14] is the KM mailbox line of sep_internal_interrupts_probe_o
  (hw/sys/sep/doc/interrupts.adoc:104-106, PIC source 15).
  CHK-IRQ      enabling the two error IRQs raises aggregator [14]; clearing
               the enable drops the pin while IRQ_STATUS stays; W1C drops both
  CHK-FLUSH    CTRL.FLUSH empties the full inbound FIFO, self-clears, and
               leaves inbound_overflow and outbound_underflow set in STATUS
               and IRQ_STATUS until W1C. The outbound FIFO is
               empty before and after: with KM held nothing can push into
               it, so this leaf grades only the inbound flush. A non-empty
               outbound flush belongs to sep_km_mailbox_km_side_rand_test
  CHK-SEP-WSEP SEP_WRITE_SEPARATOR reads its reset value 0 before any write
               to it. Then 16 SEP_WRITE_DATA words go into the empty inbound
               FIFO. For each armed word: after a write of SET the register
               reads 1, and still 1 after a SEP_STATUS read; the data write
               is OKAY and steps STATUS.inbound_depth by one; the register
               then reads 0 (km_mailbox_sep.rdl: "Cleared by hardware when
               that write completes")
  CTRL-SEP-WSEP-UNARMED  each unarmed SEP_WRITE_DATA word (OKAY, depth +1)
               leaves SEP_WRITE_SEPARATOR at 0, so a register that a data
               write sets, or that holds 1 with no arm, fails
  CHK-MBX-IRQ-SPACE with only inbound_write_space_avail_en set, aggregator
               [14] reads 0 while the inbound FIFO is full and 1 after the
               flush empties it, and 0 after the enable is cleared
               (km_mailbox_sep.rdl IRQ_STATUS: "1 = space available, 0 =
               full"; architecture.adoc "Mailbox Transport": the enabled
               sources OR into one interrupt)
  CHK-MBX-W1C-BIT a write of 0 to SEP_STATUS and SEP_IRQ_STATUS keeps both
               sticky errors set; a write of 1 to inbound_overflow alone
               clears it and keeps outbound_underflow in both copies
  CHK-MBX-IRQ-UFL outbound_underflow alone, with only outbound_underflow_en,
               raises aggregator [14]; its write-1-to-clear drops it
  CHK-MBX-BP-FIFO on the external master m_axi, through one inbound-filter
               entry over the mailbox registers: SEP_WRITE_DATA writes with AW
               before W, W before AW and both together, BREADY held, then two
               writes outstanding at once: each is OKAY, inbound_depth steps
               by one per write, and the inbound head word is the first write
  CHK-MBX-BP-RD on m_axi: one and then two outstanding empty SEP_READ_DATA
               reads and a SEP_STATUS read with RREADY held: each OKAY with
               outbound_underflow_resp=1, outbound_underflow latches
  CHK-MBX-BP-REG on m_axi: SEP_CTRL and SEP_IRQ_ENABLE written AW-first and
               W-first with BREADY held, then written again as two
               outstanding writes, then read with SEP_STATUS and
               SEP_IRQ_STATUS as four outstanding reads with RREADY held:
               every response OKAY, every read the written value or the empty
               golden, aggregator [14] 0
  CHK-MBX-BP-ORDER on m_axi, a register access and then a FIFO access
               outstanding together, the response held: SEP_WRITE_SEPARATOR
               then SEP_WRITE_DATA with BREADY held give two OKAY B beats and
               exactly one inbound word, which carries the separator; SEP_STATUS
               then SEP_READ_DATA (empty, SEP_CTRL 0) with RREADY held give two
               R beats, OKAY with the STATUS golden and then SLVERR with data 0.
               The register block answers later than the FIFO path, so a DUT
               that lets the FIFO write answer while the register B waits
               loses a B and fails. The SEP fabric takes the register R at once
               and passes the FIFO read on later, so the two R beats do not
               meet at the mailbox; SepROnePath_A in km_mailbox.sv checks that
  CTRL-MBX-BP-SHAPE for every profiled call of the four legs above, the
               m_axi ports show the accesses outstanding together (two or
               more for a concurrent call) and the response held with its
               valid at 1 and its ready at 0 for at least one clock
  CHK-MBX-RDATA-WR a 32-bit write to SEP_READ_DATA (sw=r) pushes no word into
               either FIFO and sets no sticky error: SEP_STATUS and
               SEP_IRQ_STATUS stay at the empty golden. The outbound FIFO is
               empty (KM held), so a pop by the write is not observable and
               is not graded
  CTRL-MBX-RDATA-WR-REACH the SEP_READ_DATA write answers OKAY or SLVERR, never
               DECERR: the mailbox register block, not the fabric decode,
               answered it, so the write reached the block that
               CHK-MBX-RDATA-WR grades
  CHK-MBX-WSTRB with both FIFOs empty, a 1-byte and a 2-byte write at
               SEP_WRITE_DATA, each with only some of the four byte strobes
               set, answer SLVERR and push no word: SEP_STATUS and
               SEP_IRQ_STATUS stay at the empty golden (km_mailbox_sep.rdl
               SEP_WRITE_DATA: a write with some strobes set pushes nothing
               and returns SLVERR)
  CHK-MBX-SUBWORD-FILL with both FIFOs empty, a 1-byte write of 0x00 to byte
               +1 of a register (+3 of SEP_STATUS) carries a fill on the
               register's unstrobed bytes and 0 on every other unstrobed lane.
               An unstrobed lane carries no data (AMBA AXI, IHI 0022, "Write
               strobes"), and the strobed byte holds only sw=r reserved or
               separator bits, so each register has one allowed value: the
               value before the store. The response is OKAY or SLVERR, never
               DECERR; either one leaves that value. Per register
               (km_mailbox_sep.rdl):
                 SEP_IRQ_ENABLE 0 with fill 0x00 or 0x1F reads 0; 0x1F with
                   fill 0x1F or 0x00 reads 0x1F (fields [4:0] sw=rw hw=r,
                   rsvd[31:5] sw=r)
                 SEP_CTRL 0 with fill 0x00 or 0x03 reads 0; 0x3 with fill 0x07
                   or 0x00 reads 0x3. FLUSH is "Cleared by hardware when flush completes"
                   (rdl:359), so a store that took the fill bit 2 also reads 0x3
                   once the empty FIFOs flush
                 SEP_WRITE_SEPARATOR 0 with fill 0x01 reads 0; 1 with fill
                   0x01 reads 1, and the next
                   SEP_WRITE_DATA word (OKAY, inbound_depth 1) clears it: "Write
                   1 to set message separator on next inbound write. Cleared
                   by hardware when that write completes" (rdl:48)
                 SEP_IRQ_STATUS with inbound_overflow and outbound_underflow
                   latched (a write to the full inbound FIFO, an empty
                   SEP_READ_DATA read, then a flush), fill 0x1C on bits 4:2
                   ("Sticky, write 1 to clear", rdl:234/245/256): bits 4:2 read
                   0b011, as before; SEP_STATUS keeps its copies
                 SEP_STATUS with the same stickies, fill 0xF0 on byte 2 (bits
                   23:20, "Sticky, write 1 to clear", rdl:140/151/162/173): bits
                   23:20 read 0b1001, as before; SEP_IRQ_STATUS keeps its copies
               A cell whose fill differs from the value held fails a store
               that takes the fill; a cell whose fill equals it fails a store
               that clears the unstrobed bytes.
               flushed_by_km, outbound_overflow and inbound_underflow stay 0:
               only the KM sets them, and KM is held
  CTRL-MBX-SUBWORD-FILL each store reads its value before the store, and the
               s_axi pins show AWVALID and WVALID first high in the same cycle
               and one W beat with the single strobe of the written byte and
               the fill on its unstrobed lanes

Shards (``env/sep_shard.py``): without ``+sep_shard`` the leaf runs every leg.
``+sep_shard=1`` runs every leg except the register-write and order backpressure
legs and requires every check except CHK-MBX-BP-REG and CHK-MBX-BP-ORDER.
``+sep_shard=2`` runs the idle check and those two legs only, from the reset
state, and requires CHK-HELD, CHK-IDLE, CHK-MBX-BP-REG and CHK-MBX-BP-ORDER. The
two shards together require every check of the leaf.

Logged only: which of OKAY and SLVERR the SEP_READ_DATA write answers
(OBS-MBX-RDATA-WR), the
read data of the held empty reads (INFO-MBX-BP-RD), and every sub-word or
unaligned access to SEP_WRITE_DATA+1..3 and SEP_READ_DATA+1..3 with its
response, data and the STATUS it leaves (OBS-MBX-SUBWORD). No register text
states the result of a sub-word mailbox access; it is an open spec question.

Randomization: the run seed selects the 16 inbound fill words and the
overflow word, which differs from every fill word. A separate salted stream of the same seed selects the armed
subset of the 16 write-separator words: N armed words in [1, 15] at drawn
positions, so every seed grades at least one armed and one unarmed word.
A third salted stream selects the backpressure legs: the AW/W order of three
extra FIFO writes (the first three cover all three orders), each AW/W gap
(1..4 clocks) and BREADY hold (32 + 8..24 clocks), the pair hold (32 +
16..32), the RREADY hold (32 + 8..24), the register-write order and gap, the
SEP_CTRL response bits and SEP_IRQ_ENABLE sticky-source bits written (two
different values each), the data of the SEP_READ_DATA write and the
sub-word accesses, and the data word of the order leg, which reuses the pair
hold and the RREADY hold. Each hold counts from the start of the call, so its first
32 clocks cover the arrival of the response.

Not covered:
  * Inbound entries 2 to 16 after an overrun. KM-INFIFO shows the head word
    only, the KM is held so no entry is popped, and the flush discards the
    entries unread, so this leaf grades only the head word of "without
    changing queued data" (CHK-OVR-HEAD). CHK-KMBOX-OVR-DRAIN in
    sep_km_mailbox_km_side_rand_test grades entries 2 to 16, where the KM
    pops them.
  * inbound_underflow, outbound_overflow, and flushed_by_km need the KM CPU
    as the peer, so this test does not grade them.
  * STATUS.inbound_separator updates only when the KM pops inbound;
    STATUS.outbound_separator only when the SEP pops a KM-pushed word.
  * outbound_read_data_avail stays 0 because KM never pushes.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_chk_log import word_digest
from env.sep_reg_meta import CHeaderRegBlock, ip_c_header
from env.sep_seeded_rng import SepSeededRng
from env.sep_shard import sep_shard
from env.sep_w_lane_fill import SepWLaneFill
from sep_base_test import sep_base_test
from seq_lib.sep_km_mailbox_bp_seq import (
    BP_TIMEOUT_CYCLES,
    ORDERS,
    MboxAccess,
    SepKmMailboxBp,
    profile_for,
)
from seq_lib.sep_km_mailbox_seq import (
    KM_CTRL_FLUSH,
    KM_CTRL_INBOUND_OVERFLOW_RESP,
    KM_CTRL_OUTBOUND_UNDERFLOW_RESP,
    KM_IRQ_EN_FLUSHED_BY_KM,
    KM_IRQ_EN_INBOUND_OVERFLOW,
    KM_IRQ_EN_INBOUND_SPACE_AVAIL,
    KM_IRQ_EN_OUTBOUND_DATA_AVAIL,
    KM_IRQ_EN_OUTBOUND_UNDERFLOW,
    KM_IRQ_FLUSHED_BY_KM,
    KM_IRQ_INBOUND_OVERFLOW,
    KM_IRQ_INBOUND_SPACE_AVAIL,
    KM_IRQ_OUTBOUND_UNDERFLOW,
    KM_MBOX_CTRL,
    KM_MBOX_DEPTH,
    KM_MBOX_IRQ_AGG,
    KM_MBOX_IRQ_ENABLE,
    KM_MBOX_IRQ_STATUS,
    KM_MBOX_READ_DATA,
    KM_MBOX_SIZE,
    KM_MBOX_STATUS,
    KM_MBOX_WRITE_DATA,
    KM_MBOX_WRITE_SEPARATOR,
    KM_STATUS_INBOUND_DEPTH_LSB,
    KM_STATUS_INBOUND_DEPTH_MASK,
    KM_STATUS_INBOUND_EMPTY,
    KM_STATUS_INBOUND_FULL,
    KM_STATUS_INBOUND_OVERFLOW,
    KM_STATUS_INBOUND_UNDERFLOW,
    KM_STATUS_OUTBOUND_DEPTH_LSB,
    KM_STATUS_OUTBOUND_DEPTH_MASK,
    KM_STATUS_OUTBOUND_EMPTY,
    KM_STATUS_OUTBOUND_FULL,
    KM_STATUS_OUTBOUND_OVERFLOW,
    KM_STATUS_OUTBOUND_UNDERFLOW,
    RESP_DECERR,
    RESP_OKAY,
    RESP_SLVERR,
    SepKmMailbox,
)
from seq_lib.sep_sw_reset_seq import SW_RESET_N_BIT, SepSwReset

# Sticky copies live in both STATUS and IRQ_STATUS; flush must not clear them.
_STICKY_STATUS = (1 << KM_STATUS_INBOUND_OVERFLOW) | (1 << KM_STATUS_OUTBOUND_UNDERFLOW)
_STICKY_IRQ = (1 << KM_IRQ_INBOUND_OVERFLOW) | (1 << KM_IRQ_OUTBOUND_UNDERFLOW)
_IRQ_EN_ERR = (1 << KM_IRQ_EN_INBOUND_OVERFLOW) | (1 << KM_IRQ_EN_OUTBOUND_UNDERFLOW)
_IRQ_EN_SPACE = 1 << KM_IRQ_EN_INBOUND_SPACE_AVAIL

_KMBX_SEP = CHeaderRegBlock(
    "KM_MAILBOX_SEP", ip_c_header("key_manager").with_name("km_mailbox_sep.h")
)
_WSEP_RESET = _KMBX_SEP.reset("WRITE_SEPARATOR_REG")
_WSEP_ARMED = _WSEP_RESET | _KMBX_SEP.fields("WRITE_SEPARATOR_REG")["SET"]["bm"]
# The armed-subset draw uses its own stream; fill_words and overflow_word do
# not depend on it.
_WSEP_SALT = 0x5753_4550 << 32
# The backpressure and sub-word legs draw from their own stream as well.
_BP_SALT = 0x4250_4D42 << 32
_BP_EXTRA = 3
# A BREADY or RREADY hold counts from the start of the call, not from the
# response, so every drawn hold adds these clocks for the m_axi response to
# arrive. CTRL-MBX-BP-SHAPE fails a call whose response did not wait.
_BP_ANSWER_CLKS = 32
# SEP_CTRL response-mode bits and the SEP_IRQ_ENABLE bits of sticky sources
# (overflow, underflow, flushed_by_km): a drawn 1..3 / 1..7 maps onto them,
# so the register-block leg never enables a level source.
_CTRL_RESP_BITS = ((1 << KM_CTRL_INBOUND_OVERFLOW_RESP), (1 << KM_CTRL_OUTBOUND_UNDERFLOW_RESP))
_EN_STICKY_BITS = (
    (1 << KM_IRQ_EN_INBOUND_OVERFLOW),
    (1 << KM_IRQ_EN_OUTBOUND_UNDERFLOW),
    (1 << KM_IRQ_EN_FLUSHED_BY_KM),
)
# Sub-word accesses: (register offset, byte offset inside it, bytes, is a write).
_SUBWORD = (
    (KM_MBOX_WRITE_DATA, 1, 1, True),
    (KM_MBOX_WRITE_DATA, 2, 2, True),
    (KM_MBOX_WRITE_DATA, 3, 1, True),
    (KM_MBOX_READ_DATA, 1, 1, False),
    (KM_MBOX_READ_DATA, 2, 2, False),
    (KM_MBOX_READ_DATA, 3, 1, False),
)
# s_axi data width in bytes: the fill and the strobe sit on lanes of this beat.
_S_AXI_BYTES = 8


def _spread(draw: int, bits: tuple[int, ...]) -> int:
    """Map the low bits of ``draw`` onto the register bits ``bits``."""
    return sum(b for i, b in enumerate(bits) if draw >> i & 1)


def _pack_status(
    *,
    inbound_depth: int,
    outbound_depth: int = 0,
    inbound_overflow: int = 0,
    outbound_underflow: int = 0,
) -> int:
    inbound_empty = int(inbound_depth == 0)
    inbound_full = int(inbound_depth >= KM_MBOX_DEPTH)
    outbound_empty = int(outbound_depth == 0)
    outbound_full = int(outbound_depth >= KM_MBOX_DEPTH)
    return (
        (inbound_empty << KM_STATUS_INBOUND_EMPTY)
        | (inbound_full << KM_STATUS_INBOUND_FULL)
        | (outbound_empty << KM_STATUS_OUTBOUND_EMPTY)
        | ((inbound_depth & KM_STATUS_INBOUND_DEPTH_MASK) << KM_STATUS_INBOUND_DEPTH_LSB)
        | ((outbound_depth & KM_STATUS_OUTBOUND_DEPTH_MASK) << KM_STATUS_OUTBOUND_DEPTH_LSB)
        | (inbound_overflow << KM_STATUS_INBOUND_OVERFLOW)
        | (outbound_underflow << KM_STATUS_OUTBOUND_UNDERFLOW)
        | (outbound_full << KM_STATUS_OUTBOUND_FULL)
    )


def _pack_irq(
    *,
    inbound_depth: int,
    inbound_overflow: int = 0,
    outbound_underflow: int = 0,
    outbound_depth: int = 0,
) -> int:
    space = int(inbound_depth < KM_MBOX_DEPTH)
    data_avail = int(outbound_depth > 0)
    return (
        (data_avail << 0)
        | (space << KM_IRQ_INBOUND_SPACE_AVAIL)
        | (inbound_overflow << KM_IRQ_INBOUND_OVERFLOW)
        | (outbound_underflow << KM_IRQ_OUTBOUND_UNDERFLOW)
    )


class SepKmMboxProtoCfg:
    """Single source of truth: seeded inbound fill words and armed separator words."""

    def __init__(self, seed: int) -> None:
        self.seed = seed
        rng = SepSeededRng(seed)
        words = []
        while len(words) < KM_MBOX_DEPTH:
            w = rng.getrandbits(32)
            if w not in words:
                words.append(w)
        self.fill_words = tuple(words)
        overflow_word = rng.getrandbits(32)
        while overflow_word in words:
            overflow_word = rng.getrandbits(32)
        self.overflow_word = overflow_word
        wsep = SepSeededRng(seed ^ _WSEP_SALT)
        n_armed = wsep.randrange(1, KM_MBOX_DEPTH)
        self.wsep_armed = frozenset(wsep.sample(range(1, KM_MBOX_DEPTH + 1), n_armed))
        bp = SepSeededRng(seed ^ _BP_SALT)
        cells = []
        for order in (*ORDERS, *(bp.choice(ORDERS) for _ in range(_BP_EXTRA))):
            hold = _BP_ANSWER_CLKS + bp.randrange(8, 25)
            cells.append((order, bp.randrange(1, 5), hold, bp.getrandbits(32)))
        self.bp_cells = tuple(cells)
        self.bp_pair = (bp.getrandbits(32), bp.getrandbits(32))
        self.bp_b_hold = _BP_ANSWER_CLKS + bp.randrange(16, 33)
        self.bp_r_hold = _BP_ANSWER_CLKS + bp.randrange(8, 25)
        self.bp_reg_order = bp.choice(("aw_first", "w_first"))
        self.bp_reg_depth = bp.randrange(1, 5)
        # The second value of each register differs from the first, so a write
        # the outstanding pair loses reads back as the first value.
        ctrl0, en0 = bp.randrange(1, 4), bp.randrange(1, 8)
        self.bp_ctrl = (ctrl0, bp.choice([v for v in range(1, 4) if v != ctrl0]))
        self.bp_en = (en0, bp.choice([v for v in range(1, 8) if v != en0]))
        self.rdata_wr = bp.getrandbits(32)
        self.subword = tuple(bp.getrandbits(16) for _ in _SUBWORD)
        self.bp_order_word = bp.getrandbits(32)

    def summary(self) -> str:
        return (
            f"seed={self.seed} depth={KM_MBOX_DEPTH} "
            f"fill0=0x{self.fill_words[0]:08x} overflow=0x{self.overflow_word:08x} "
            f"wsep_armed={sorted(self.wsep_armed)} "
            f"bp_cells={[(o, d, b) for o, d, b, _w in self.bp_cells]} "
            f"bp_b_hold={self.bp_b_hold} bp_r_hold={self.bp_r_hold} "
            f"bp_reg={self.bp_reg_order}/{self.bp_reg_depth} "
            f"bp_ctrl={self.bp_ctrl} bp_en={self.bp_en}"
        )


@pyuvm.test()
class sep_km_mailbox_protocol_rand_test(sep_base_test):
    """KM mailbox STATUS, sticky errors, response modes, IRQ, flush and separator follow the RDL."""

    async def run_scenario(self) -> None:
        cfg = SepKmMboxProtoCfg(self.random_seed())
        self.logger.info("km mailbox protocol: %s", cfg.summary())
        self.required_evidence = (
            "CHK-HELD",
            "CHK-IDLE",
            "CHK-CTRL",
            "CHK-CTRL-EP",
            "CHK-FILL",
            "CHK-OVR",
            "CHK-OVR-RESP",
            "CHK-OVR-HEAD",
            "CHK-UFL",
            "CHK-UFL-RESP",
            "CHK-UFL-W1C",
            "CHK-IRQ",
            "CHK-FLUSH",
            "CHK-SEP-WSEP",
            "CHK-MBX-IRQ-SPACE",
            "CHK-MBX-W1C-BIT",
            "CHK-MBX-IRQ-UFL",
            "CHK-MBX-BP-FIFO",
            "CHK-MBX-BP-RD",
            "CHK-MBX-BP-REG",
            "CHK-MBX-BP-ORDER",
            "CHK-MBX-RDATA-WR",
            "CHK-MBX-WSTRB",
            "CHK-MBX-SUBWORD-FILL",
        )
        shard2_only = ("CHK-MBX-BP-REG", "CHK-MBX-BP-ORDER")
        shard = sep_shard(
            self,
            {
                1: tuple(c for c in self.required_evidence if c not in shard2_only),
                2: ("CHK-HELD", "CHK-IDLE", *shard2_only),
            },
        )

        await self.bring_up_no_cpu()
        self.mb = SepKmMailbox(self)
        self.swrst = SepSwReset(self)

        rst = await self.swrst.read_back()
        assert (rst & (1 << SW_RESET_N_BIT["km"])) == 0, (
            f"CHK-HELD FAIL: KM released (SW_RESET_N=0x{rst:08x}); "
            "this leaf needs the KM CPU held so it cannot drain the FIFOs"
        )
        self.logger.info("CHK-HELD PASS: KM held, SW_RESET_N=0x%02x", rst)

        await self._chk_idle()
        if shard != 2:
            await self._chk_underflow()
            await self._chk_fill(cfg)
            await self._chk_overflow(cfg)
            await self._chk_irq()
            await self._chk_flush()
            await self._chk_wsep(cfg)
        self.bp = SepKmMailboxBp(self)
        async with self.bp.m_axi_window():
            if shard != 2:
                await self._chk_bp_fifo(cfg)
                await self._chk_bp_read(cfg)
            if shard != 1:
                await self._chk_bp_reg(cfg)
                await self._chk_bp_order(cfg)
        if shard != 2:
            await self._chk_rdata_wr(cfg)
            await self._chk_wstrb()
            await self._obs_subword(cfg)
            await self._chk_subword_fill(cfg)

    def _mbox_wr_err_count(self) -> int:
        return self.rd(cocotb.top.km_mbox_sep_wr_err_count_o)

    def _irq_agg(self) -> int:
        vec = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << KM_MBOX_IRQ_AGG)
        return (vec >> KM_MBOX_IRQ_AGG) & 1

    async def _expect_status(self, where: str, **fields) -> None:
        got = await self.mb.read_status()
        exp = _pack_status(**fields)
        assert got == exp, f"{where}: STATUS 0x{got:08x} != golden 0x{exp:08x}"

    async def _expect_irq(self, where: str, **fields) -> None:
        got = await self.mb.read_irq_status()
        exp = _pack_irq(**fields)
        assert got == exp, f"{where}: IRQ_STATUS 0x{got:08x} != golden 0x{exp:08x}"

    async def _chk_idle(self) -> None:
        await self._expect_status("CHK-IDLE", inbound_depth=0)
        await self._expect_irq("CHK-IDLE", inbound_depth=0)
        assert self._irq_agg() == 0, "CHK-IDLE FAIL: aggregator [14] set at reset"
        self.logger.info(
            "CHK-IDLE PASS: empty STATUS/IRQ_STATUS match the golden; aggregator [14]=0"
        )

    async def _chk_underflow(self) -> None:
        # The data half of this check expects 0 on an error beat; the driver
        # packs X/Z as 0, so the bus monitor checks this beat's lanes too.
        mon = self.env.axi_monitor
        mon.open_error_rdata_window()
        try:
            resp, data = await self.mb.read_data_raw(expect_error=True)
        finally:
            mon.close_error_rdata_window()
        assert resp == RESP_SLVERR and not data, (
            f"CHK-UFL FAIL: empty READ_DATA resp={resp} data=0x{data:08x}, expected SLVERR and 0"
        )
        await self._expect_status("CHK-UFL", inbound_depth=0, outbound_underflow=1)
        await self._expect_irq("CHK-UFL", inbound_depth=0, outbound_underflow=1)
        self.logger.info("CHK-UFL PASS: empty READ_DATA -> SLVERR + 0, outbound_underflow latched")

        # Register-block write, not a FIFO pop: must stay OKAY after underflow.
        # This 32-bit write is also the positive control for the 64-bit leg:
        # the same register, reached with a legal beat, accepts the write.
        ctrl_32 = 1 << KM_CTRL_OUTBOUND_UNDERFLOW_RESP
        ep_err0 = self._mbox_wr_err_count()
        await self.mb.write_ctrl(ctrl_32)
        ctrl = await self.mb.read_ctrl()
        assert ctrl == ctrl_32, (
            f"CHK-CTRL FAIL: 32-bit SEP_CTRL write 0x{ctrl_32:08x} read back 0x{ctrl:08x}"
        )
        ep_err1 = self._mbox_wr_err_count()
        assert ep_err1 == ep_err0, (
            f"CHK-CTRL-EP FAIL: the legal 32-bit SEP_CTRL write stepped the mailbox "
            f"register-block write-refusal count {ep_err0} -> {ep_err1}"
        )

        # 64-bit beat at SEP_CTRL: its upper half is past the register file.
        # The beat has one BRESP, which cannot say which half was refused, so
        # only the response is graded. The low word differs from ctrl_32 in one
        # response-mode bit, so the logged readback shows whether it landed.
        ctrl_64_lo = ctrl_32 | (1 << KM_CTRL_INBOUND_OVERFLOW_RESP)
        # One credit: the monitor fails an unexpected DECERR in check_phase.
        # SLVERR consumes nothing, so that response returns the credit.
        mon = self.env.axi_monitor
        mon.arm_expected_decerr(1)
        resp, timed_out = await self.mb.write_ctrl_wide_raw(ctrl_64_lo)
        if timed_out or resp != RESP_DECERR:
            mon.release_expected_decerr(1)
        assert not timed_out and resp in (RESP_SLVERR, RESP_DECERR), (
            f"CHK-CTRL FAIL: 64-bit write beat at SEP_CTRL returned resp={resp} "
            f"timed_out={timed_out}, expected SLVERR or DECERR"
        )
        ep_err2 = self._mbox_wr_err_count()
        ep_addr = self.rd(cocotb.top.km_mbox_sep_wr_err_addr_o)
        past_window = KM_MBOX_SIZE & 0x1F
        assert KM_MBOX_CTRL + 4 == KM_MBOX_SIZE, (
            f"test bug: SEP_CTRL (0x{KM_MBOX_CTRL:02x}) is not the last word of the "
            f"0x{KM_MBOX_SIZE:02x}-byte window, so a 64-bit beat there does not reach past it"
        )
        assert ep_err2 == ep_err1 + 1 and ep_addr == past_window, (
            f"CHK-CTRL-EP FAIL: after the 64-bit beat the mailbox register-block "
            f"write-refusal count went {ep_err1} -> {ep_err2} (expected +1) and the last "
            f"refused offset is 0x{ep_addr:02x} (expected 0x{past_window:02x}, the first "
            "offset past the RDL window)"
        )
        ctrl_after_wide = await self.mb.read_ctrl()
        self.logger.info(
            "CHK-CTRL info: SEP_CTRL after the 64-bit beat reads 0x%08x "
            "(32-bit value 0x%08x, beat low word 0x%08x); not graded",
            ctrl_after_wide,
            ctrl_32,
            ctrl_64_lo,
        )
        # Rewrite with a legal beat so the cells below start from ctrl_32.
        await self.mb.write_ctrl(ctrl_32)
        ctrl = await self.mb.read_ctrl()
        assert ctrl == ctrl_32, (
            f"CHK-CTRL FAIL: 32-bit SEP_CTRL rewrite 0x{ctrl_32:08x} read back 0x{ctrl:08x}"
        )
        ep_err3 = self._mbox_wr_err_count()
        assert ep_err3 == ep_err2, (
            f"CHK-CTRL-EP FAIL: the legal 32-bit SEP_CTRL rewrite stepped the mailbox "
            f"register-block write-refusal count {ep_err2} -> {ep_err3}"
        )
        self.logger.info(
            "CHK-CTRL PASS: 32-bit SEP_CTRL write after underflow is OKAY and reads "
            "back 0x%08x; 64-bit beat at SEP_CTRL returned resp=%d",
            ctrl_32,
            resp,
        )
        self.logger.info(
            "CHK-CTRL-EP PASS: the mailbox register block refused exactly one write, "
            "at offset 0x%02x (first offset past the 0x%02x-byte window), during the "
            "64-bit beat (count %d -> %d); the 32-bit SEP_CTRL writes before and after "
            "left the count unchanged; beat resp=%d",
            ep_addr,
            KM_MBOX_SIZE,
            ep_err1,
            ep_err2,
            resp,
        )

        resp, data = await self.mb.read_data_raw()
        assert resp == RESP_OKAY and not data, (
            f"CHK-UFL-RESP FAIL: empty READ_DATA with resp-mode=OKAY returned "
            f"resp={resp} data=0x{data:08x}"
        )
        await self._expect_status("CHK-UFL-RESP", inbound_depth=0, outbound_underflow=1)
        await self._expect_irq("CHK-UFL-RESP", inbound_depth=0, outbound_underflow=1)
        self.logger.info(
            "CHK-UFL-RESP PASS: resp-mode=OKAY on the same empty read; sticky bits still set"
        )

        await self.mb.write_ctrl(0)
        await self.mb.write_status(1 << KM_STATUS_OUTBOUND_UNDERFLOW)
        await self.mb.write_irq_status(1 << KM_IRQ_OUTBOUND_UNDERFLOW)
        await self._expect_status("CHK-UFL-W1C", inbound_depth=0)
        await self._expect_irq("CHK-UFL-W1C", inbound_depth=0)
        self.logger.info("CHK-UFL-W1C PASS: both sticky copies clear")

    async def _chk_fill(self, cfg: SepKmMboxProtoCfg) -> None:
        for i, word in enumerate(cfg.fill_words, start=1):
            resp = await self.mb.write_data_raw(word)
            assert resp == RESP_OKAY, f"CHK-FILL FAIL: write {i} resp={resp}, expected OKAY"
            await self._expect_status("CHK-FILL", inbound_depth=i)
            await self._expect_irq("CHK-FILL", inbound_depth=i)
        self.logger.info(
            "CHK-FILL PASS: %d seeded writes filled inbound; STATUS and space-avail tracked",
            KM_MBOX_DEPTH,
        )

    async def _chk_overflow(self, cfg: SepKmMboxProtoCfg) -> None:
        # KM-INFIFO {separator, data}; the fill words carry separator 0.
        head = {"fill": self.rd_known(cocotb.top.km_infifo_head_o)}
        resp = await self.mb.write_data_raw(cfg.overflow_word, expect_error=True)
        assert resp == RESP_SLVERR, f"CHK-OVR FAIL: write-to-full resp={resp}, expected SLVERR"
        await self._expect_status("CHK-OVR", inbound_depth=KM_MBOX_DEPTH, inbound_overflow=1)
        await self._expect_irq("CHK-OVR", inbound_depth=KM_MBOX_DEPTH, inbound_overflow=1)
        head["slverr"] = self.rd_known(cocotb.top.km_infifo_head_o)
        self.logger.info(
            "CHK-OVR PASS: 17th write -> SLVERR, inbound_overflow latched, depth stays %d",
            KM_MBOX_DEPTH,
        )

        await self.mb.write_ctrl(1 << KM_CTRL_INBOUND_OVERFLOW_RESP)
        resp = await self.mb.write_data_raw(cfg.overflow_word)
        assert resp == RESP_OKAY, (
            f"CHK-OVR-RESP FAIL: write-to-full with resp-mode=OKAY returned {resp}"
        )
        await self._expect_status("CHK-OVR-RESP", inbound_depth=KM_MBOX_DEPTH, inbound_overflow=1)
        await self._expect_irq("CHK-OVR-RESP", inbound_depth=KM_MBOX_DEPTH, inbound_overflow=1)
        head["okay"] = self.rd_known(cocotb.top.km_infifo_head_o)
        self.logger.info(
            "CHK-OVR-RESP PASS: resp-mode=OKAY on the next overrun; depth still %d",
            KM_MBOX_DEPTH,
        )
        await self.mb.write_ctrl(0)

        exp_head = cfg.fill_words[0]
        got = ", ".join(f"{k}=0x{v:08x}" for k, v in head.items())
        assert all(v == exp_head for v in head.values()), (
            f"CHK-OVR-HEAD FAIL: inbound head word {got}, expected 0x{exp_head:08x} "
            f"(first fill word) at each; overflow word 0x{cfg.overflow_word:08x}"
        )
        self.logger.info(
            "CHK-OVR-HEAD PASS: inbound head word %s, expected 0x%08x (first fill word); "
            "overflow word 0x%08x not at the head",
            got,
            exp_head,
            cfg.overflow_word,
        )
        self.logger.info(
            "INFO-OVR-QUEUE inbound entries 2..%d and the absence of the overflow word "
            "behind the head are graded by CHK-KMBOX-OVR-DRAIN in "
            "sep_km_mailbox_km_side_rand_test; fill_sha=%s overflow=0x%08x",
            KM_MBOX_DEPTH,
            word_digest(cfg.fill_words),
            cfg.overflow_word,
        )

    async def _chk_irq(self) -> None:
        # Overflow sticky is still set from CHK-OVR. Underflow is clear.
        # Enable only the error IRQs so space-avail cannot hold the pin.
        await self.mb.write_irq_enable(_IRQ_EN_ERR)
        await ClockCycles(cocotb.top.clk_i, 2)
        assert self._irq_agg() == 1, (
            "CHK-IRQ FAIL: aggregator [14] stayed 0 with overflow sticky and enable set"
        )
        irq_held = await self.mb.read_irq_status()
        await self.mb.write_irq_enable(0)
        await ClockCycles(cocotb.top.clk_i, 2)
        irq_after = await self.mb.read_irq_status()
        assert self._irq_agg() == 0, "CHK-IRQ FAIL: aggregator [14] stayed 1 after IRQ_ENABLE=0"
        assert irq_after == irq_held, (
            f"CHK-IRQ FAIL: IRQ_STATUS changed when enable cleared "
            f"(0x{irq_held:08x} -> 0x{irq_after:08x})"
        )
        await self.mb.write_irq_enable(_IRQ_EN_ERR)
        await ClockCycles(cocotb.top.clk_i, 2)
        assert self._irq_agg() == 1, "CHK-IRQ FAIL: aggregator [14] did not return with enable"

        await self.mb.write_status(_STICKY_STATUS)
        await self.mb.write_irq_status(_STICKY_IRQ)
        await ClockCycles(cocotb.top.clk_i, 2)
        assert self._irq_agg() == 0, (
            "CHK-IRQ FAIL: aggregator [14] stayed after W1C with the enable still set"
        )
        await self._expect_status("CHK-IRQ-W1C", inbound_depth=KM_MBOX_DEPTH)
        await self._expect_irq("CHK-IRQ-W1C", inbound_depth=KM_MBOX_DEPTH)
        await self.mb.write_irq_enable(0)
        self.logger.info(
            "CHK-IRQ PASS: enable raises aggregator [14], disable drops the pin "
            "with IRQ_STATUS held, W1C clears both"
        )

    async def _agg_after(self, enable: int) -> int:
        """Write SEP_IRQ_ENABLE, read it back, return aggregator [14]."""
        await self.mb.write_irq_enable(enable)
        got = await self.mb.read_irq_enable()
        if got != enable:
            raise AssertionError(f"SEP_IRQ_ENABLE read 0x{got:08x}, wrote 0x{enable:08x}")
        return self._irq_agg()

    async def _chk_flush(self) -> None:
        # Latch both sticky errors in both copies, so the flush can be shown to
        # clear neither: overflow by writing to the full inbound FIFO, underflow
        # by reading the empty outbound FIFO.
        resp = await self.mb.write_data_raw(0xA5A5_A5A5, expect_error=True)
        assert resp == RESP_SLVERR, "CHK-FLUSH setup: write-to-full was not SLVERR"
        resp, _data = await self.mb.read_data_raw(expect_error=True)
        assert resp == RESP_SLVERR, "CHK-FLUSH setup: empty READ_DATA was not SLVERR"
        sticky = {"inbound_overflow": 1, "outbound_underflow": 1}
        await self._expect_status("CHK-FLUSH setup", inbound_depth=KM_MBOX_DEPTH, **sticky)
        await self._expect_irq("CHK-FLUSH setup", inbound_depth=KM_MBOX_DEPTH, **sticky)
        # inbound_write_space_avail is a level: 0 while the inbound FIFO is full.
        space_full = await self._agg_after(_IRQ_EN_SPACE)
        await self._flush("CHK-FLUSH")

        # Full golden after the flush: inbound empty at depth 0, outbound still
        # empty, and both sticky errors still set in STATUS and IRQ_STATUS.
        await self._expect_status("CHK-FLUSH FAIL", inbound_depth=0, **sticky)
        await self._expect_irq("CHK-FLUSH FAIL", inbound_depth=0, **sticky)
        space_empty = await self._agg_after(_IRQ_EN_SPACE)
        space_off = await self._agg_after(0)
        exp_space = (0, 1, 0)
        got_space = (space_full, space_empty, space_off)
        assert got_space == exp_space, (
            f"CHK-MBX-IRQ-SPACE FAIL: aggregator [14] with only inbound_write_space_avail_en "
            f"(inbound full, inbound empty, enable cleared) = {got_space}, expected {exp_space}"
        )
        self.logger.info(
            "CHK-MBX-IRQ-SPACE PASS: with only inbound_write_space_avail_en set, aggregator [14] "
            "reads %d with the inbound FIFO full and %d after the flush emptied it; %d after "
            "the enable is cleared (sticky errors set, their enables 0)",
            *got_space,
        )
        self.logger.info(
            "CHK-FLUSH PASS: flush emptied the full inbound FIFO, self-cleared, and left "
            "inbound_overflow and outbound_underflow set in STATUS and IRQ_STATUS "
            "(outbound was empty throughout)"
        )
        await self._chk_w1c_bits()

    async def _chk_w1c_bits(self) -> None:
        # Pre-state: both sticky errors set in STATUS and IRQ_STATUS, inbound empty.
        both = {"inbound_overflow": 1, "outbound_underflow": 1}
        await self.mb.write_status(0)
        await self.mb.write_irq_status(0)
        await self._expect_status("CHK-MBX-W1C-BIT FAIL (write 0)", inbound_depth=0, **both)
        await self._expect_irq("CHK-MBX-W1C-BIT FAIL (write 0)", inbound_depth=0, **both)
        await self.mb.write_status(1 << KM_STATUS_INBOUND_OVERFLOW)
        await self.mb.write_irq_status(1 << KM_IRQ_INBOUND_OVERFLOW)
        await self._expect_status(
            "CHK-MBX-W1C-BIT FAIL (clear overflow)", inbound_depth=0, outbound_underflow=1
        )
        await self._expect_irq(
            "CHK-MBX-W1C-BIT FAIL (clear overflow)", inbound_depth=0, outbound_underflow=1
        )
        self.logger.info(
            "CHK-MBX-W1C-BIT PASS: a write of 0 to SEP_STATUS and SEP_IRQ_STATUS keeps both "
            "sticky errors; a write of 1 to inbound_overflow alone clears it and keeps "
            "outbound_underflow in both copies"
        )

        # outbound_underflow alone, with only its enable: the error term drives [14].
        ufl_on = await self._agg_after(1 << KM_IRQ_EN_OUTBOUND_UNDERFLOW)
        await self.mb.write_status(1 << KM_STATUS_OUTBOUND_UNDERFLOW)
        await self.mb.write_irq_status(1 << KM_IRQ_OUTBOUND_UNDERFLOW)
        ufl_clr = await self._agg_after(1 << KM_IRQ_EN_OUTBOUND_UNDERFLOW)
        await self.mb.write_irq_enable(0)
        await self._expect_status("CHK-MBX-IRQ-UFL FAIL", inbound_depth=0)
        await self._expect_irq("CHK-MBX-IRQ-UFL FAIL", inbound_depth=0)
        assert (ufl_on, ufl_clr) == (1, 0), (
            f"CHK-MBX-IRQ-UFL FAIL: aggregator [14] with only outbound_underflow_en and "
            f"outbound_underflow set = {ufl_on} (expected 1); after W1C = {ufl_clr} (expected 0)"
        )
        self.logger.info(
            "CHK-MBX-IRQ-UFL PASS: outbound_underflow alone with only its enable raises "
            "aggregator [14] (1); its W1C drops it (0); STATUS and IRQ_STATUS read clean"
        )

    async def _expect_wsep(self, record: str, where: str, exp: int) -> int:
        got = await self.mb._rd32(KM_MBOX_WRITE_SEPARATOR)
        assert got == exp, (
            f"{record} FAIL: {where}: SEP_WRITE_SEPARATOR 0x{got:08x} != golden 0x{exp:08x}"
        )
        return got

    async def _chk_wsep(self, cfg: SepKmMboxProtoCfg) -> None:
        # Pre-state from _chk_flush: inbound empty and stickies clear, so the
        # 16 words never write to a full FIFO.
        reset = await self._expect_wsep("CHK-SEP-WSEP", "reset read", _WSEP_RESET)
        n_armed = len(cfg.wsep_armed)
        n_unarmed = KM_MBOX_DEPTH - n_armed
        assert n_armed >= 1 and n_unarmed >= 1, (
            f"CHK-SEP-WSEP FAIL: armed={n_armed} unarmed={n_unarmed}; each must be >= 1"
        )
        seen = {"arm": set(), "status": set(), "armed_after": set(), "unarmed_after": set()}
        for i, word in enumerate(cfg.fill_words, start=1):
            armed = i in cfg.wsep_armed
            if armed:
                await self.mb._wr32(KM_MBOX_WRITE_SEPARATOR, _WSEP_ARMED)
                seen["arm"].add(
                    await self._expect_wsep("CHK-SEP-WSEP", f"word {i} after arm", _WSEP_ARMED)
                )
            await self._expect_status("CHK-SEP-WSEP FAIL", inbound_depth=i - 1)
            if armed:
                seen["status"].add(
                    await self._expect_wsep(
                        "CHK-SEP-WSEP", f"word {i} after a SEP_STATUS read", _WSEP_ARMED
                    )
                )
            resp = await self.mb.write_data_raw(word)
            assert resp == RESP_OKAY, (
                f"CHK-SEP-WSEP FAIL: word {i} SEP_WRITE_DATA resp={resp}, expected OKAY"
            )
            await self._expect_status("CHK-SEP-WSEP FAIL", inbound_depth=i)
            if armed:
                seen["armed_after"].add(
                    await self._expect_wsep(
                        "CHK-SEP-WSEP", f"word {i} after the armed data write", _WSEP_RESET
                    )
                )
            else:
                seen["unarmed_after"].add(
                    await self._expect_wsep(
                        "CTRL-SEP-WSEP-UNARMED",
                        f"word {i} after the unarmed data write",
                        _WSEP_RESET,
                    )
                )

        def _vals(key: str) -> str:
            return ",".join(f"0x{v:08x}" for v in sorted(seen[key]))

        self.logger.info(
            "CHK-SEP-WSEP PASS: reset=0x%08x (golden 0x%08x); armed=%d at %s; "
            "after arm=%s, after SEP_STATUS read=%s (golden 0x%08x); after each OKAY "
            "data write (depth +1)=%s (golden 0x%08x); final depth=%d",
            reset,
            _WSEP_RESET,
            n_armed,
            sorted(cfg.wsep_armed),
            _vals("arm"),
            _vals("status"),
            _WSEP_ARMED,
            _vals("armed_after"),
            _WSEP_RESET,
            KM_MBOX_DEPTH,
        )
        self.logger.info(
            "CTRL-SEP-WSEP-UNARMED PASS: unarmed=%d; after each OKAY data write "
            "(depth +1)=%s (golden 0x%08x)",
            n_unarmed,
            _vals("unarmed_after"),
            _WSEP_RESET,
        )

    async def _flush(self, where: str) -> None:
        await self.mb.write_ctrl(1 << KM_CTRL_FLUSH)
        for _ in range(16):
            if (await self.mb.read_ctrl() & (1 << KM_CTRL_FLUSH)) == 0:
                return
            await ClockCycles(cocotb.top.clk_i, 1)
        raise AssertionError(f"{where} FAIL: CTRL.flush did not self-clear")

    def _ctrl_shape(self, leg: str, *, out: int, held: str, hold: int) -> None:
        """CTRL-MBX-BP-SHAPE: the call put ``out`` accesses outstanding at once
        and held the ``held`` ready ("b" or "r") at 0 for at least one sample
        with its valid at 1, as seen on the m_axi ports."""
        s = self.bp.shape
        got_out = s.w_out if held == "b" else s.r_out
        got_held = s.b_held if held == "b" else s.r_held
        ok = s.unknown == 0 and got_out >= out and got_held >= 1
        assert ok, (
            f"CTRL-MBX-BP-SHAPE FAIL: {leg}: {s.text()}; expected {out} outstanding, "
            f"{held.upper()}READY held at least 1 sample (drawn hold {hold}), no unknown sample"
        )
        self.logger.info("CTRL-MBX-BP-SHAPE PASS: %s %s drawn_hold=%d", leg, s.text(), hold)

    async def _chk_bp_fifo(self, cfg: SepKmMboxProtoCfg) -> None:
        # Pre-state from _chk_wsep: inbound full, stickies clear, SEP_CTRL 0.
        await self._flush("CHK-MBX-BP-FIFO setup")
        await self._expect_status("CHK-MBX-BP-FIFO setup", inbound_depth=0)
        for i, (order, depth, hold, word) in enumerate(cfg.bp_cells, start=1):
            resp = await self.bp.write(
                KM_MBOX_WRITE_DATA, word, profile_for(order, depth, b_ready=hold)
            )
            assert resp == RESP_OKAY, (
                f"CHK-MBX-BP-FIFO FAIL: write {i} ({order}, {depth} clocks, BREADY held "
                f"{hold}) resp={resp}, expected OKAY"
            )
            self._ctrl_shape(f"BP-FIFO write {i}", out=1, held="b", hold=hold)
            await self._expect_status("CHK-MBX-BP-FIFO FAIL", inbound_depth=i)
        n = len(cfg.bp_cells)
        res = await self.bp.concurrent(
            [MboxAccess(KM_MBOX_WRITE_DATA, w) for w in cfg.bp_pair],
            profile_for("aw_first", 1, b_ready=cfg.bp_b_hold),
        )
        self._ctrl_shape("BP-FIFO pair", out=2, held="b", hold=cfg.bp_b_hold)
        got = [(r.resp, r.timed_out) for r in res]
        assert got == [(RESP_OKAY, False)] * 2, (
            f"CHK-MBX-BP-FIFO FAIL: two outstanding SEP_WRITE_DATA writes returned {got}, "
            "expected OKAY each with no timeout"
        )
        await self._expect_status("CHK-MBX-BP-FIFO FAIL", inbound_depth=n + 2)
        head = self.rd_known(cocotb.top.km_infifo_head_o)
        exp_head = cfg.bp_cells[0][3]
        assert head == exp_head, (
            f"CHK-MBX-BP-FIFO FAIL: inbound head word 0x{head:08x}, expected the first "
            f"write 0x{exp_head:08x}"
        )
        self.logger.info(
            "CHK-MBX-BP-FIFO PASS: %d SEP_WRITE_DATA writes with AW/W orders %s and BREADY "
            "held, then 2 outstanding writes with BREADY held %d clocks: each OKAY, "
            "inbound_depth stepped to %d, head word 0x%08x (first write)",
            n,
            [o for o, _d, _b, _w in cfg.bp_cells],
            cfg.bp_b_hold,
            n + 2,
            head,
        )
        await self._flush("CHK-MBX-BP-FIFO teardown")
        await self._expect_status("CHK-MBX-BP-FIFO FAIL", inbound_depth=0)

    async def _chk_bp_read(self, cfg: SepKmMboxProtoCfg) -> None:
        # SEP_CTRL.outbound_underflow_resp=1 (km_mailbox_sep.rdl: 1=OKAY) keeps the
        # empty reads OKAY, so the held R beats carry a known response.
        await self.mb.write_ctrl(1 << KM_CTRL_OUTBOUND_UNDERFLOW_RESP)
        prof = profile_for("same", 0, r_ready=cfg.bp_r_hold)
        resp, data = await self.bp.read(KM_MBOX_READ_DATA, prof)
        self._ctrl_shape("BP-RD single", out=1, held="r", hold=cfg.bp_r_hold)
        res = await self.bp.concurrent(
            [
                MboxAccess(KM_MBOX_READ_DATA),
                MboxAccess(KM_MBOX_READ_DATA),
                MboxAccess(KM_MBOX_STATUS),
            ],
            prof,
        )
        self._ctrl_shape("BP-RD three", out=2, held="r", hold=cfg.bp_r_hold)
        got = [(resp, False)] + [(r.resp, r.timed_out) for r in res]
        assert got == [(RESP_OKAY, False)] * 4, (
            f"CHK-MBX-BP-RD FAIL: empty SEP_READ_DATA reads and a SEP_STATUS read with RREADY "
            f"held {cfg.bp_r_hold} clocks returned {got}, expected OKAY each with no timeout "
            "(outbound_underflow_resp=1)"
        )
        await self._expect_status("CHK-MBX-BP-RD FAIL", inbound_depth=0, outbound_underflow=1)
        await self._expect_irq("CHK-MBX-BP-RD FAIL", inbound_depth=0, outbound_underflow=1)
        self.logger.info(
            "CHK-MBX-BP-RD PASS: 1 then 2 outstanding empty SEP_READ_DATA reads and a "
            "SEP_STATUS read, RREADY held %d clocks: each OKAY with outbound_underflow_resp=1; "
            "outbound_underflow latched in STATUS and IRQ_STATUS",
            cfg.bp_r_hold,
        )
        self.logger.info(
            "INFO-MBX-BP-RD read data 0x%08x, 0x%08x, 0x%08x; outstanding SEP_STATUS 0x%08x",
            data,
            res[0].data,
            res[1].data,
            res[2].data,
        )
        await self.mb.write_ctrl(0)
        await self.mb.write_status(1 << KM_STATUS_OUTBOUND_UNDERFLOW)
        await self.mb.write_irq_status(1 << KM_IRQ_OUTBOUND_UNDERFLOW)
        await self._expect_status("CHK-MBX-BP-RD FAIL", inbound_depth=0)
        await self._expect_irq("CHK-MBX-BP-RD FAIL", inbound_depth=0)

    async def _bp_reg_write(
        self, reg: str, offset: int, data: int, order: str, depth: int, hold: int
    ) -> int:
        """One ordered write of CHK-MBX-BP-REG; a write with no B response fails the check."""
        (res,) = await self.bp.concurrent(
            [MboxAccess(offset, data)], profile_for(order, depth, b_ready=hold)
        )
        assert not res.timed_out, (
            f"CHK-MBX-BP-REG FAIL: the {reg} write ({order}, {depth} clocks between AW and W, "
            f"BREADY held {hold}) got no B response in {BP_TIMEOUT_CYCLES} clocks; "
            f"{self.bp.shape.text()}"
        )
        self._ctrl_shape(f"BP-REG {reg}", out=1, held="b", hold=hold)
        return res.resp

    async def _chk_bp_reg(self, cfg: SepKmMboxProtoCfg) -> None:
        ctrl = [_spread(d, _CTRL_RESP_BITS) for d in cfg.bp_ctrl]
        en = [_spread(d, _EN_STICKY_BITS) for d in cfg.bp_en]
        other = "w_first" if cfg.bp_reg_order == "aw_first" else "aw_first"
        hold = cfg.bp_b_hold
        r1 = await self._bp_reg_write(
            "SEP_CTRL", KM_MBOX_CTRL, ctrl[0], cfg.bp_reg_order, cfg.bp_reg_depth, hold
        )
        r2 = await self._bp_reg_write(
            "SEP_IRQ_ENABLE", KM_MBOX_IRQ_ENABLE, en[0], other, cfg.bp_reg_depth, hold
        )
        first = (await self.mb.read_ctrl(), await self.mb.read_irq_enable())
        wr = await self.bp.concurrent(
            [MboxAccess(KM_MBOX_CTRL, ctrl[1]), MboxAccess(KM_MBOX_IRQ_ENABLE, en[1])],
            profile_for("same", 0, b_ready=hold),
        )
        self._ctrl_shape("BP-REG write pair", out=2, held="b", hold=hold)
        rd = await self.bp.concurrent(
            [
                MboxAccess(KM_MBOX_CTRL),
                MboxAccess(KM_MBOX_IRQ_ENABLE),
                MboxAccess(KM_MBOX_STATUS),
                MboxAccess(KM_MBOX_IRQ_STATUS),
            ],
            profile_for("same", 0, r_ready=cfg.bp_r_hold),
        )
        self._ctrl_shape("BP-REG read four", out=2, held="r", hold=cfg.bp_r_hold)
        agg = self._irq_agg()
        resps = [r1, r2] + [r.resp for r in wr + rd]
        stuck = any(r.timed_out for r in wr + rd)
        exp = (ctrl[1], en[1], _pack_status(inbound_depth=0), _pack_irq(inbound_depth=0))
        vals = tuple(r.data for r in rd)
        ok = (
            resps == [RESP_OKAY] * len(resps)
            and not stuck
            and first == (ctrl[0], en[0])
            and vals == exp
            and agg == 0
        )
        assert ok, (
            f"CHK-MBX-BP-REG FAIL: resps={resps} stuck={stuck}; after the ordered writes "
            f"SEP_CTRL/SEP_IRQ_ENABLE = {[hex(v) for v in first]} (expected "
            f"{[hex(ctrl[0]), hex(en[0])]}); outstanding reads of SEP_CTRL, SEP_IRQ_ENABLE, "
            f"SEP_STATUS, SEP_IRQ_STATUS = {[hex(v) for v in vals]} (expected "
            f"{[hex(v) for v in exp]}); aggregator [14]={agg} (expected 0, no sticky set)"
        )
        self.logger.info(
            "CHK-MBX-BP-REG PASS: SEP_CTRL write (%s) and SEP_IRQ_ENABLE write (%s), %d clocks "
            "apart, BREADY held %d: read 0x%08x / 0x%08x; then 2 outstanding writes "
            "(0x%08x, 0x%08x) and 4 outstanding reads with RREADY held %d: all OKAY, reads "
            "match the written values and the empty STATUS/IRQ_STATUS golden; aggregator 0",
            cfg.bp_reg_order,
            other,
            cfg.bp_reg_depth,
            hold,
            *first,
            ctrl[1],
            en[1],
            cfg.bp_r_hold,
        )
        await self.mb.write_ctrl(0)
        await self.mb.write_irq_enable(0)

    async def _chk_bp_order(self, cfg: SepKmMboxProtoCfg) -> None:
        # Pre-state from _chk_bp_reg: both FIFOs empty, SEP_CTRL 0 (an empty
        # read answers SLVERR) and SEP_WRITE_SEPARATOR 0. Each pair issues a
        # register access and then a FIFO access on one AXI ID, so the FIFO
        # access reaches the mailbox while the register block still owes its
        # response on the B or R channel that both paths share.
        word = cfg.bp_order_word
        wr = await self.bp.concurrent(
            [
                MboxAccess(KM_MBOX_WRITE_SEPARATOR, _WSEP_ARMED),
                MboxAccess(KM_MBOX_WRITE_DATA, word),
            ],
            profile_for("same", 0, b_ready=cfg.bp_b_hold),
        )
        self._ctrl_shape("BP-ORDER write pair", out=2, held="b", hold=cfg.bp_b_hold)
        status_wr = await self.mb.read_status()
        head = self.rd_known(cocotb.top.km_infifo_head_o)
        wsep = await self.mb._rd32(KM_MBOX_WRITE_SEPARATOR)
        rd = await self.bp.concurrent(
            [MboxAccess(KM_MBOX_STATUS), MboxAccess(KM_MBOX_READ_DATA)],
            profile_for("same", 0, r_ready=cfg.bp_r_hold),
        )
        self._ctrl_shape("BP-ORDER read pair", out=2, held="r", hold=cfg.bp_r_hold)
        status_rd = await self.mb.read_status()
        got_b = [(r.resp, r.timed_out) for r in wr]
        got_r = [(r.resp, r.timed_out, hex(r.data)) for r in rd]
        exp_status = _pack_status(inbound_depth=1)
        exp_head = (1 << 32) | word
        exp_r = [(RESP_OKAY, False, hex(exp_status)), (RESP_SLVERR, False, hex(0))]
        exp_status_rd = _pack_status(inbound_depth=1, outbound_underflow=1)
        ok = (
            got_b == [(RESP_OKAY, False)] * 2
            and status_wr == exp_status
            and head == exp_head
            and wsep == _WSEP_RESET
            and got_r == exp_r
            and status_rd == exp_status_rd
        )
        assert ok, (
            f"CHK-MBX-BP-ORDER FAIL: SEP_WRITE_SEPARATOR then SEP_WRITE_DATA with BREADY held "
            f"{cfg.bp_b_hold}: B (resp, timed_out) {got_b}, expected two OKAY; SEP_STATUS "
            f"0x{status_wr:08x} (expected 0x{exp_status:08x}, inbound_depth 1); inbound head "
            f"0x{head:09x} (expected 0x{exp_head:09x}, separator set); SEP_WRITE_SEPARATOR "
            f"0x{wsep:08x} (expected 0x{_WSEP_RESET:08x}). SEP_STATUS then SEP_READ_DATA with "
            f"RREADY held {cfg.bp_r_hold}: R (resp, timed_out, data) {got_r}, expected {exp_r}; "
            f"SEP_STATUS 0x{status_rd:08x} (expected 0x{exp_status_rd:08x})"
        )
        self.logger.info(
            "CHK-MBX-BP-ORDER PASS: SEP_WRITE_SEPARATOR then SEP_WRITE_DATA outstanding with "
            "BREADY held %d: two OKAY B beats, inbound_depth 1, head word 0x%09x (separator "
            "set); SEP_STATUS then empty SEP_READ_DATA outstanding with RREADY held %d: R "
            "beats OKAY 0x%08x then SLVERR 0x0",
            cfg.bp_b_hold,
            head,
            cfg.bp_r_hold,
            rd[0].data,
        )
        await self._flush("CHK-MBX-BP-ORDER teardown")
        await self.mb.write_status(1 << KM_STATUS_OUTBOUND_UNDERFLOW)
        await self.mb.write_irq_status(1 << KM_IRQ_OUTBOUND_UNDERFLOW)
        await self._expect_status("CHK-MBX-BP-ORDER FAIL", inbound_depth=0)
        await self._expect_irq("CHK-MBX-BP-ORDER FAIL", inbound_depth=0)

    async def _chk_rdata_wr(self, cfg: SepKmMboxProtoCfg) -> None:
        # SEP_READ_DATA is sw=r (km_mailbox_sep.rdl). No register text states
        # which of OKAY and SLVERR answers a write; DECERR is the interconnect's
        # answer for an address with no target, so it means the write never
        # reached the mailbox. The outbound FIFO is empty with the KM held, so
        # the effect graded is no push and no sticky error.
        # One credit: a DECERR fails CTRL-MBX-RDATA-WR-REACH below and is not
        # counted a second time by the monitor.
        mon = self.env.axi_monitor
        mon.arm_expected_decerr(1)
        resp, _ = await self.bp.ungraded(KM_MBOX_READ_DATA, 4, cfg.rdata_wr)
        if resp != RESP_DECERR:
            mon.release_expected_decerr(1)
        assert resp in (RESP_OKAY, RESP_SLVERR), (
            f"CTRL-MBX-RDATA-WR-REACH FAIL: the 32-bit write of 0x{cfg.rdata_wr:08x} to "
            f"SEP_READ_DATA answered resp={resp}, expected OKAY or SLVERR (not DECERR)"
        )
        self.logger.info(
            "CTRL-MBX-RDATA-WR-REACH PASS: the 32-bit write of 0x%08x to SEP_READ_DATA "
            "answered resp=%d (expected OKAY or SLVERR, not DECERR)",
            cfg.rdata_wr,
            resp,
        )
        await self._expect_status("CHK-MBX-RDATA-WR FAIL", inbound_depth=0)
        await self._expect_irq("CHK-MBX-RDATA-WR FAIL", inbound_depth=0)
        self.logger.info(
            "CHK-MBX-RDATA-WR PASS: a 32-bit write of 0x%08x to SEP_READ_DATA (sw=r) left "
            "SEP_STATUS and SEP_IRQ_STATUS at the empty golden: no push, no sticky",
            cfg.rdata_wr,
        )
        self.logger.info("OBS-MBX-RDATA-WR resp=%d", resp)

    async def _chk_wstrb(self) -> None:
        # Pre-state from _chk_rdata_wr: both FIFOs empty, both stickies clear.
        for nbytes in (1, 2):
            resp, _ = await self.bp.ungraded(KM_MBOX_WRITE_DATA, nbytes, 0x5A5A)
            assert resp == RESP_SLVERR, (
                f"CHK-MBX-WSTRB FAIL: {nbytes}-byte write at SEP_WRITE_DATA answered "
                f"resp={resp}, expected SLVERR"
            )
            await self._expect_status(f"CHK-MBX-WSTRB FAIL ({nbytes}-byte write)", inbound_depth=0)
            await self._expect_irq(f"CHK-MBX-WSTRB FAIL ({nbytes}-byte write)", inbound_depth=0)
        self.logger.info(
            "CHK-MBX-WSTRB PASS: a 1-byte and a 2-byte write at SEP_WRITE_DATA answered "
            "SLVERR and left SEP_STATUS and SEP_IRQ_STATUS at the empty golden: no push, "
            "no sticky"
        )

    async def _obs_subword(self, cfg: SepKmMboxProtoCfg) -> None:
        # No register text states the result of a sub-word or unaligned access to
        # SEP_WRITE_DATA or SEP_READ_DATA (spec question). Each access is logged
        # with the STATUS it leaves; nothing is graded.
        mon = self.env.axi_monitor
        for (reg, off, nbytes, is_wr), val in zip(_SUBWORD, cfg.subword, strict=True):
            mon.arm_expected_decerr(1)
            data = val & ((1 << (8 * nbytes)) - 1) if is_wr else None
            resp, rdata = await self.bp.ungraded(reg + off, nbytes, data)
            if resp != RESP_DECERR:
                mon.release_expected_decerr(1)
            status = await self.mb.read_status()
            irq = await self.mb.read_irq_status()
            self.logger.info(
                "OBS-MBX-SUBWORD %s %s+%d bytes=%d data=0x%x resp=%d rdata=0x%x "
                "STATUS=0x%08x IRQ_STATUS=0x%08x head=0x%x",
                "write" if is_wr else "read",
                "SEP_WRITE_DATA" if reg == KM_MBOX_WRITE_DATA else "SEP_READ_DATA",
                off,
                nbytes,
                data if is_wr else 0,
                resp,
                rdata,
                status,
                irq,
                self.rd(cocotb.top.km_infifo_head_o, allow_unknown=True),
            )
        await self._flush("OBS-MBX-SUBWORD teardown")
        await self.mb.write_status(
            (1 << KM_STATUS_INBOUND_OVERFLOW) | (1 << KM_STATUS_OUTBOUND_UNDERFLOW)
        )
        await self.mb.write_irq_status(
            (1 << KM_IRQ_INBOUND_OVERFLOW) | (1 << KM_IRQ_OUTBOUND_UNDERFLOW)
        )

    async def _watch_fill_beat(self, obs: dict) -> None:
        """Sample the s_axi pins for one fill store.

        Records the first cycle AWVALID and WVALID are high and every W
        handshake as (WSTRB, WDATA).
        """
        dut = cocotb.top
        cycle = 0
        while True:
            await RisingEdge(dut.clk_i)
            cycle += 1
            if obs["aw"] is None and dut.s_axi_awvalid.value == 1:
                obs["aw"] = cycle
            if dut.s_axi_wvalid.value == 1:
                if obs["w"] is None:
                    obs["w"] = cycle
                if dut.s_axi_wready.value == 1:
                    obs["beats"].append(
                        (self.rd(dut.s_axi_wstrb), self.rd(dut.s_axi_wdata, allow_unknown=True))
                    )

    async def _fill_store(self, name: str, reg: int, off: int, fill: int, pre: int) -> int:
        """One 1-byte write of 0x00 at ``reg + off`` with the register-relative
        ``fill`` on the other bytes of the register and 0 on every other inactive
        lane of the beat; returns the response.

        The write goes on the CPU-LSU splice with no timing profile, so AW and W
        leave together. CTRL-MBX-SUBWORD-FILL grades that on the s_axi pins: AWVALID
        and WVALID first high in the same cycle, and one W beat with the single
        strobe of byte ``off`` and the fill on its inactive lanes.
        """
        addr = self.mb.base + reg
        lane0 = addr % _S_AXI_BYTES
        assert (fill >> (8 * off)) & 0xFF == 0 and lane0 + 4 <= _S_AXI_BYTES, (
            f"test bug: fill 0x{fill:08x} covers the strobed byte +{off} of {name}"
        )
        beat_fill = fill << (8 * lane0)
        strb = 1 << (lane0 + off)
        active = 0xFF << (8 * (lane0 + off))
        obs = {"aw": None, "w": None, "beats": []}
        lane_fill = SepWLaneFill(self.env.axi_agent)
        watch = cocotb.start_soon(self._watch_fill_beat(obs))
        lane_fill.arm(beat_fill)
        try:
            resp, _ = await self.bp.ungraded(reg + off, 1, 0)
        finally:
            watch.kill()
            lane_fill.restore()
        beats = obs["beats"]
        ok = (
            obs["aw"] is not None
            and obs["aw"] == obs["w"]
            and len(beats) == 1
            and beats[0][0] == strb
            and beats[0][1] & ~active == beat_fill
        )
        assert ok, (
            f"CTRL-MBX-SUBWORD-FILL FAIL: reg={name}: s_axi first AWVALID cycle {obs['aw']}, "
            f"first WVALID cycle {obs['w']}, W beats {[(hex(b), hex(d)) for b, d in beats]}; "
            f"expected AW and W in one cycle and one beat with WSTRB=0x{strb:02x} and "
            f"0x{beat_fill:016x} on the inactive lanes"
        )
        assert resp in (RESP_OKAY, RESP_SLVERR), (
            f"CHK-MBX-SUBWORD-FILL FAIL: reg={name} 1-byte write at +{off} resp={resp}, "
            "expected OKAY or SLVERR"
        )
        self.logger.info(
            "CTRL-MBX-SUBWORD-FILL PASS: reg=%s pre=0x%08x read before the store; s_axi AWVALID "
            "and WVALID first high in cycle %d; one W beat WSTRB=0x%02x WDATA=0x%016x",
            name,
            pre,
            obs["aw"],
            beats[0][0],
            beats[0][1],
        )
        return resp

    async def _grade_fill(self, name: str, reg: int, off: int, fill: int, exp: int) -> None:
        """Read ``reg`` (it must read ``exp``), store into it with ``fill``, and read
        it again: the single allowed outcome of the store is ``exp``."""
        pre = await self.mb._rd32(reg)
        assert pre == exp, (
            f"CHK-MBX-SUBWORD-FILL FAIL: setup: reg={name} reads 0x{pre:08x} before the "
            f"store, expected 0x{exp:08x}"
        )
        resp = await self._fill_store(name, reg, off, fill, pre)
        got = await self.mb._rd32(reg)
        assert got == exp, (
            f"CHK-MBX-SUBWORD-FILL FAIL: reg={name} byte +{off} write with fill 0x{fill:08x} "
            f"(resp={resp}) reads 0x{got:08x}, expected 0x{exp:08x}: an unstrobed lane "
            "carries no data"
        )
        self.logger.info(
            "CHK-MBX-SUBWORD-FILL PASS reg=%s byte=+%d fill=0x%08x resp=%d rdata=0x%08x "
            "(expected 0x%08x)",
            name,
            off,
            fill,
            resp,
            got,
            exp,
        )

    async def _chk_subword_fill(self, cfg: SepKmMboxProtoCfg) -> None:
        # Pre-state from _obs_subword: both FIFOs empty, both stickies clear.
        # SEP_CTRL and SEP_IRQ_ENABLE are written 0 here so the leg owns them.
        await self.mb.write_ctrl(0)
        await self.mb.write_irq_enable(0)
        await self._expect_status("CHK-MBX-SUBWORD-FILL setup", inbound_depth=0)
        await self._expect_irq("CHK-MBX-SUBWORD-FILL setup", inbound_depth=0)
        en_all = sum(
            1 << b
            for b in (
                KM_IRQ_EN_OUTBOUND_DATA_AVAIL,
                KM_IRQ_EN_INBOUND_SPACE_AVAIL,
                KM_IRQ_EN_INBOUND_OVERFLOW,
                KM_IRQ_EN_OUTBOUND_UNDERFLOW,
                KM_IRQ_EN_FLUSHED_BY_KM,
            )
        )
        ctrl_resp = (1 << KM_CTRL_INBOUND_OVERFLOW_RESP) | (1 << KM_CTRL_OUTBOUND_UNDERFLOW_RESP)
        ctrl_flush = ctrl_resp | (1 << KM_CTRL_FLUSH)

        # Cells whose fill differs from the value held fail a store that takes
        # the fill; the cells whose fill equals it fail a store that clears the
        # unstrobed bytes.
        await self._grade_fill("SEP_IRQ_ENABLE", KM_MBOX_IRQ_ENABLE, 1, 0, 0)
        await self._grade_fill("SEP_IRQ_ENABLE", KM_MBOX_IRQ_ENABLE, 1, en_all, 0)
        await self.mb.write_irq_enable(en_all)
        await self._grade_fill("SEP_IRQ_ENABLE", KM_MBOX_IRQ_ENABLE, 1, en_all, en_all)
        await self._grade_fill("SEP_IRQ_ENABLE", KM_MBOX_IRQ_ENABLE, 1, 0, en_all)
        await self.mb.write_irq_enable(0)

        await self._grade_fill("SEP_CTRL", KM_MBOX_CTRL, 1, 0, 0)
        await self._grade_fill("SEP_CTRL", KM_MBOX_CTRL, 1, ctrl_resp, 0)
        await self.mb.write_ctrl(ctrl_resp)
        await self._grade_fill("SEP_CTRL", KM_MBOX_CTRL, 1, ctrl_flush, ctrl_resp)
        await self._grade_fill("SEP_CTRL", KM_MBOX_CTRL, 1, 0, ctrl_resp)
        await self.mb.write_ctrl(0)

        await self._grade_fill(
            "SEP_WRITE_SEPARATOR", KM_MBOX_WRITE_SEPARATOR, 1, _WSEP_ARMED, _WSEP_RESET
        )
        await self.mb._wr32(KM_MBOX_WRITE_SEPARATOR, _WSEP_ARMED)
        await self._grade_fill(
            "SEP_WRITE_SEPARATOR", KM_MBOX_WRITE_SEPARATOR, 1, _WSEP_ARMED, _WSEP_ARMED
        )
        resp = await self.mb.write_data_raw(cfg.fill_words[0])
        assert resp == RESP_OKAY, (
            f"CHK-MBX-SUBWORD-FILL FAIL: SEP_WRITE_DATA after the separator store resp={resp}"
        )
        await self._expect_status("CHK-MBX-SUBWORD-FILL FAIL", inbound_depth=1)
        wsep = await self._expect_wsep(
            "CHK-MBX-SUBWORD-FILL", "after the inbound word", _WSEP_RESET
        )
        self.logger.info(
            "CHK-MBX-SUBWORD-FILL PASS reg=SEP_WRITE_SEPARATOR the next inbound word (OKAY, "
            "inbound_depth 1) clears it: rdata=0x%08x (expected 0x%08x)",
            wsep,
            _WSEP_RESET,
        )
        await self._flush("CHK-MBX-SUBWORD-FILL")

        # Latch inbound_overflow and outbound_underflow in both copies: a write
        # to the full inbound FIFO and a read of the empty outbound FIFO. The
        # flush empties inbound and keeps both stickies (CHK-FLUSH).
        for word in cfg.fill_words:
            resp = await self.mb.write_data_raw(word)
            assert resp == RESP_OKAY, f"CHK-MBX-SUBWORD-FILL setup: fill write resp={resp}"
        resp = await self.mb.write_data_raw(cfg.overflow_word, expect_error=True)
        assert resp == RESP_SLVERR, f"CHK-MBX-SUBWORD-FILL setup: write-to-full resp={resp}"
        resp, _data = await self.mb.read_data_raw(expect_error=True)
        assert resp == RESP_SLVERR, f"CHK-MBX-SUBWORD-FILL setup: empty READ_DATA resp={resp}"
        await self._flush("CHK-MBX-SUBWORD-FILL setup")
        sticky = {"inbound_overflow": 1, "outbound_underflow": 1}
        irq_w1c = sum(
            1 << b
            for b in (KM_IRQ_INBOUND_OVERFLOW, KM_IRQ_OUTBOUND_UNDERFLOW, KM_IRQ_FLUSHED_BY_KM)
        )
        st_w1c = sum(
            1 << b
            for b in (
                KM_STATUS_INBOUND_OVERFLOW,
                KM_STATUS_OUTBOUND_OVERFLOW,
                KM_STATUS_INBOUND_UNDERFLOW,
                KM_STATUS_OUTBOUND_UNDERFLOW,
            )
        )
        await self._grade_fill(
            "SEP_IRQ_STATUS", KM_MBOX_IRQ_STATUS, 1, irq_w1c, _pack_irq(inbound_depth=0, **sticky)
        )
        await self._expect_status("CHK-MBX-SUBWORD-FILL FAIL", inbound_depth=0, **sticky)
        await self._grade_fill(
            "SEP_STATUS", KM_MBOX_STATUS, 3, st_w1c, _pack_status(inbound_depth=0, **sticky)
        )
        await self._expect_irq("CHK-MBX-SUBWORD-FILL FAIL", inbound_depth=0, **sticky)

        await self.mb.write_status(_STICKY_STATUS)
        await self.mb.write_irq_status(_STICKY_IRQ)
        await self._expect_status("CHK-MBX-SUBWORD-FILL teardown", inbound_depth=0)
        await self._expect_irq("CHK-MBX-SUBWORD-FILL teardown", inbound_depth=0)
