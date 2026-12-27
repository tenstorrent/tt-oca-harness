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
register file, and its single write response must be SLVERR. One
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
  CHK-UFL      empty SEP_READ_DATA -> SLVERR, outbound_underflow latches in
               STATUS and IRQ_STATUS; the read data is logged as INFO-UFL-DATA,
               since no spec text states it
  CHK-CTRL     a 32-bit SEP_CTRL write immediately after that underflow is
               OKAY and reads back; the register is not the FIFO error path.
               A 64-bit write beat at SEP_CTRL returns SLVERR with no
               timeout (hw/sys/sep/doc/memory_map.adoc:83-85); the SEP_CTRL
               value after it is logged only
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
  CHK-OVR-RESP with inbound_overflow cleared, SEP_CTRL.inbound_overflow_resp
               turns the next overrun into OKAY; it sets the sticky bit again;
               depth stays 16
  CHK-OVR-HEAD the head word of the inbound FIFO (KM-INFIFO tap) is the first
               fill word, separator 0, after the fill and after each of the two
               overruns: an overrun that writes into the full FIFO at the read
               slot, or that moves the read pointer, fails (key_manager
               architecture.adoc:238, "A write to a full FIFO drops the incoming
               word without changing queued data")
  INFO-OVR-QUEUE the fill digest and the overflow word; the inbound entries
               behind the head, and the absence of the overflow word among
               them, are graded by CHK-KMBOX-OVR-DRAIN in
               sep_km_mailbox_km_side_rand_test
  Aggregator [14] is the KM mailbox line of sep_internal_interrupts_probe_o
  (hw/sys/sep/doc/interrupts.adoc:106-108, PIC source 15).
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
               by one per write, and the inbound head word is the first write.
               The KM is held here, so only the head word is visible; the
               order of every word of the same write shapes, popped by the
               KM, is graded by sep_km_mailbox_km_side_rand_test
               (CHK-KMBOX-BP-ORDER)
  CHK-MBX-BP-RD on m_axi: one and then two outstanding empty SEP_READ_DATA
               reads and a SEP_STATUS read with RREADY held: each OKAY with
               outbound_underflow_resp=1, outbound_underflow latches, and the
               outstanding SEP_STATUS read returns the empty golden with
               outbound_underflow set, which the first read latched
  CHK-MBX-BP-REG on m_axi: SEP_CTRL and SEP_IRQ_ENABLE written AW-first and
               W-first with BREADY held, then written again as two
               outstanding writes, then read with SEP_STATUS and
               SEP_IRQ_STATUS as four outstanding reads with RREADY held:
               every response OKAY, every read the written value or the empty
               golden, aggregator [14] 0
  CTRL-MBX-BP-SHAPE for every profiled call of the three legs above, the
               m_axi ports show the accesses outstanding together (2 for a
               write pair, 3 for the CHK-MBX-BP-RD reads, 4 for the
               CHK-MBX-BP-REG reads) and the response held with its
               valid at 1 and its ready at 0 for at least one clock; for
               each write call of CHK-MBX-BP-FIFO and CHK-MBX-BP-REG, the
               first AWVALID and WVALID samples show the drawn AW/W order,
               at least the drawn depth apart
  CHK-MBX-RDATA-WR a 32-bit write to SEP_READ_DATA (sw=r) pushes no word into
               either FIFO and sets no sticky error: SEP_STATUS and
               SEP_IRQ_STATUS stay at the empty golden. The outbound FIFO is
               empty (KM held), so a pop by the write is not observable and
               is not graded
  CTRL-MBX-RDATA-WR-REACH the SEP_READ_DATA write answers OKAY or SLVERR, never
               DECERR: the mailbox register block, not the fabric decode,
               answered it, so the write reached the block that
               CHK-MBX-RDATA-WR grades
  CHK-MBX-WSTRB with both FIFOs empty, a 1-byte, a 2-byte and a 3-byte write
               at SEP_WRITE_DATA (strobes 0x1, 0x3, 0x7), each with only some
               of the four byte strobes set, answer SLVERR and push no word:
               SEP_STATUS and SEP_IRQ_STATUS stay at the empty golden
               (km_mailbox_sep.rdl SEP_WRITE_DATA: a write with some strobes
               set pushes nothing and returns SLVERR)
  CTRL-MBX-WSTRB-PINS each partial write of CHK-MBX-WSTRB and CHK-MBX-SUBWORD
               shows its byte address on s_axi AWADDR and one W beat with the
               strobes of its bytes only
  CHK-MBX-SUBWORD      with both FIFOs empty, a byte write at SEP_WRITE_DATA+1 and
                       +3 and a halfword write at +2 each answer SLVERR and
                       push no word: STATUS and IRQ_STATUS stay at the empty
                       golden (``hw/ip/key_manager/doc/architecture.adoc:234-236``:
                       a write with some strobes set pushes nothing and returns
                       SLVERR; ``km_mailbox_sep.rdl:30``). Each failing write
                       logs one FAIL line; the later legs still run, and the
                       leaf raises after them.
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
               The 64-to-32 downsizer in front of the Key Manager
               (u_km_axi_to_axi_lite.u_axi_dw_converter) copies only the bytes
               inside the AxSIZE window, so the fill never reaches the register
               block. The check grades the end-to-end contract: the fill of a
               narrow store on the other lanes never reaches the register, and
               the register keeps its value. A path that delivers the fill and writes it
               fails a cell whose fill differs from the value held; a register
               that clears the unstrobed bytes fails a cell whose held value is
               not 0. The register block's end value under data on a strobe-0 lane
               is graded by CHK-KMBOX-UNSTROBED-LANE on full-width beats.
               flushed_by_km, outbound_overflow and inbound_underflow stay 0:
               only the KM sets them, and KM is held.
               ``+sep_neg_mbx_subword_fill``: the first SEP_IRQ_ENABLE store
               whose fill differs from the held value (fill 0x1F, held 0)
               becomes a 2-byte write at byte +0 that strobes the fill lane,
               so the register takes 0x1F and the check fails
  CTRL-MBX-SUBWORD-FILL each store reads its value before the store, and the
               s_axi pins show AWVALID and WVALID first high in the same cycle
               and one W beat with the single strobe of the written byte and
               the fill on its unstrobed lanes
  CHK-KMBOX-UNSTROBED-LANE on m_axi, one aligned 32-bit beat (AxSIZE 2) per
               store whose WSTRB covers only byte 3 of the register (sw=r bits,
               data 0) and whose WDATA carries 1s on bytes 0-2. The fill lies
               inside the transfer, so the register block receives it with
               those byte strobes at 0. The mailbox register block is an
               AXI4-Lite subordinate, which may use the strobes, ignore them
               and write the full word, or answer an error (AMBA AXI, IHI
               0022, B1.1). The check grades the end value under every one of
               these outcomes, not the use of the strobes
               (km_mailbox_sep.rdl):
                 SEP_IRQ_ENABLE [4:0] sw=rw at 0x1F reads 0x1F
                 SEP_CTRL [1:0] sw=rw at 0x3 reads 0x3. FLUSH [2] gets data 1
                   with both FIFOs empty: "Write 1 to flush ... Cleared by
                   hardware when flush completes" (rdl:359), so after a
                   bounded poll FLUSH reads 0, SEP_STATUS and SEP_IRQ_STATUS
                   read the empty golden whether the flush ran or not
                 SEP_WRITE_SEPARATOR set [0] sw=rw at 1 reads 1 and pushes no
                   word; the next SEP_WRITE_DATA word clears it (rdl:48)
                 SEP_STATUS inbound_overflow [20] and outbound_underflow [23]
                   at 1 (woclr, rdl:145/178): both read 1, or both read 0
                   after a full-word write; SEP_IRQ_STATUS keeps its copies
                 SEP_IRQ_STATUS inbound_overflow [2] and outbound_underflow [3]
                   at 1 (woclr, rdl:239/250): both read 1, or both read 0
                   after a full-word write; SEP_STATUS keeps its value
               Every other bit keeps its value. Every store answers OKAY or
               SLVERR, never DECERR; after SLVERR the register keeps the value
               it held. The cell PASS line gives ``resp`` and an outcome text;
               ``resp`` SLVERR is the error outcome, whatever the text says.
               A strobed write of 1 then clears the sticky bits.
               ``+sep_neg_kmbox_unstrobed``: the SEP_IRQ_ENABLE store (held
               0x1F) carries WSTRB 0x9 with byte 0 at 0, so the register
               takes 0 and the check fails
  CTRL-KMBOX-UNSTROBED-PRE each register reads its value before the store;
               the four sticky bits read 1 before their stores
  CTRL-KMBOX-UNSTROBED-PINS the m_axi pins show one AW (the register address,
               AWSIZE 2) and one W beat with WLAST 1, the raw WSTRB and the
               fill on the unstrobed lanes of the register
  INFO-KMBOX-UNSTROBED-KM-STICKY SEP_STATUS outbound_overflow [21],
               inbound_underflow [22] and SEP_IRQ_STATUS flushed_by_km [4]
               receive the same strobe-0 fill. Only the KM sets them and KM is
               held, so each reads 0 before the store and in every allowed end
               value; their set path is not exercised
  CHK-KMBOX-FLUSH-B2B on s_axi, with 1..16 seeded words queued in the
               inbound FIFO, a SEP_CTRL write with FLUSH=1 (W1) and a second
               SEP_CTRL write (W2) served in the next clock: strb0_off, a
               1-byte write of 0x00 to byte 1 (sw=r bits); strb0_on, a full
               32-bit write of other response-mode bits with FLUSH=0. W1 is
               OKAY, W2 OKAY (strb0_off: OKAY or SLVERR), FLUSH reads 0 within
               a bounded poll, the queued words are gone (SEP_STATUS and
               SEP_IRQ_STATUS at the empty golden: "Write 1 to flush all
               mailbox FIFOs", rdl:359), and SEP_CTRL holds W2's bits
               (strb0_on, sw=rw) or W1's bits, or 0 when an OKAY W2 wrote the
               full word (strb0_off; IHI 0022 B1.1; the master drives 0 on
               every lane of W2). A request of the leg
               without its response within the access timeout fails the check.
               Every write and read of the latency, search and contrast
               attempts is graded the same way: the responses above, and the
               SEP_CTRL read, FLUSH masked, returns the value before the pair,
               W1's bits, or the value W2 leaves
               ``+sep_neg_kmbox_flush_b2b=noflush``: the aimed W1 of each
               variant writes FLUSH=0, so the queued words stay and the check
               fails
  CTRL-KMBOX-FLUSH-B2B-AIM a SEP_CTRL read issued at a searched skew from W1
               aims at the clock W1 reaches the register block, so W1 waits
               one clock. The checks: the read returns the value before the
               pair at that skew and a later value one clock later; the W1 and W2
               B handshakes on s_axi are 1 clock apart; and the W1 AW-to-B
               latency is exactly the unaimed latency + 1. The later skew runs
               W1 and the read without W2 (a W2 AW would delay W1's B there)
               and must show the unaimed W1 latency, the read AR exactly one
               clock later, and the same read AR-to-R clocks. Every attempt also
               requires the W beats on the s_axi pins to match its writes:
               WSTRB covers the written bytes only (0x02 for the strb0_off W2)
               and every other lane carries 0. One search serves
               both variants; each variant repeats the contrast and the aimed
               run. A miss fails as CTRL-MISSING KMBOX-FLUSH-B2B-AIM
  INFO-KMBOX-FLUSH-B2B-SEARCH the write latency and every attempt of the
               skew search (skew, read first, B gap, W1 latency, W1-AW-to-AR
               clocks, read AR-to-R clocks)

Shards (``env/sep_shard.py``): without ``+sep_shard`` the leaf runs every leg.
``+sep_shard=1`` runs every leg except the register-write backpressure leg and
requires every check except CHK-MBX-BP-REG. ``+sep_shard=2`` runs the idle check
and the register-write backpressure leg only, from the reset state, and requires
CHK-HELD, CHK-IDLE and CHK-MBX-BP-REG. The two shards together require every
check of the leaf.

Logged only: which of OKAY and SLVERR the SEP_READ_DATA write answers
(INFO-MBX-RDATA-WR), the
read data of the held empty reads (INFO-MBX-BP-RD), and every sub-word or
unaligned access to SEP_WRITE_DATA+1..3 and SEP_READ_DATA+1..3 with its
response, data and the STATUS it leaves (INFO-MBX-SUBWORD; CHK-MBX-SUBWORD
grades the writes). No register text states the result of a sub-word read.

Randomization: the run seed selects the 16 inbound fill words and the
overflow word, which differs from every fill word. A separate salted stream of the same seed selects the armed
subset of the 16 write-separator words: N armed words in [1, 15] at drawn
positions, so every seed grades at least one armed and one unarmed word.
A third salted stream selects the backpressure legs: the AW/W order of three
extra FIFO writes (the first three cover all three orders), each AW/W gap
(1..4 clocks) and BREADY hold (32 + 8..24 clocks), the pair hold (32 +
16..32), the RREADY hold (32 + 8..24), the register-write order and gap, the
SEP_CTRL response bits and SEP_IRQ_ENABLE sticky-source bits written (two
different values each), and the data of the SEP_READ_DATA write and the
sub-word accesses. Each hold counts from the start of the call, so its first
32 clocks cover the arrival of the response. A fourth salted stream selects the
back-to-back SEP_CTRL leg: the response-mode values before the pair, of W1 and
of the full-word W2 (a permutation of 1..3, so none is 0), and the queued
inbound words of each variant (1..16).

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
from env.sep_ext_raw_write import SepExtRawWrite
from env.sep_reg_meta import CHeaderRegBlock, ip_c_header
from env.sep_seeded_rng import SepSeededRng
from env.sep_shard import sep_shard
from env.sep_w_lane_fill import SepWLaneFill
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from seq_lib.sep_abr_bus_seq import ACCESS_TIMEOUT_CYCLES, AbrBusWatch
from seq_lib.sep_axi_held_pipe_seq import PipeAccess, skewed_burst
from seq_lib.sep_km_mailbox_bp_seq import (
    BP_ANSWER_CLKS,
    BP_TIMEOUT_CYCLES,
    MboxAccess,
    SepKmMailboxBp,
    draw_fifo_cells,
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
    KM_IRQ_OUTBOUND_DATA_AVAIL,
    KM_IRQ_OUTBOUND_UNDERFLOW,
    KM_MBOX_BASE,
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
# Unstrobed-lane leg: every store strobes byte 3 of the register only, where each
# register holds sw=r bits, and writes 0 there; the fill rides on bytes 0-2.
_RAW_STRB = 0x8
_RAW_FILL = 0x00FF_FFFF
_NEG_UNSTROBED = "sep_neg_kmbox_unstrobed"
# Negative control of the unstrobed-lane leg: byte 0 is also strobed and
# carries 0, so the first store (SEP_IRQ_ENABLE, held 0x1F) clears the register.
_NEG_RAW_STRB = 0x9
_NEG_RAW_FILL = 0x00FF_FF00
_NEG_SUBWORD_FILL = "sep_neg_mbx_subword_fill"
# Back-to-back SEP_CTRL leg: its own draw stream, so no draw above moves.
_FB2B_SALT = 0x4642_3242 << 32
# W2 strobes byte 1 only (strobe 0 off), or the full word (strobe 0 on).
_FB2B_VARIANTS = ("strb0_off", "strb0_on")
_FB2B_WR_ID = 0
_FB2B_RD_ID = 1
# Clocks added on each side of the measured write latency to bound the skew search.
_FB2B_SKEW_MARGIN = 2
_FB2B_POLL = 16
_NEG_FLUSH_B2B = "sep_neg_kmbox_flush_b2b"
_NEG_FLUSH_B2B_MODES = ("noflush",)


def _spread(draw: int, bits: tuple[int, ...]) -> int:
    """Map the low bits of ``draw`` onto the register bits ``bits``."""
    return sum(b for i, b in enumerate(bits) if draw >> i & 1)


def _wr_beat(acc: PipeAccess) -> tuple[int, int]:
    """(WSTRB, WDATA) of a single-beat s_axi write: the written bytes strobed and
    0 on every other lane."""
    lane = acc.addr % _S_AXI_BYTES
    strb = ((1 << len(acc.data)) - 1) << lane
    return strb, int.from_bytes(acc.data, "little") << (8 * lane)


def _fail_tag(where: str) -> str:
    """``where`` with the word FAIL, for the message of a failed compare."""
    return where if "FAIL" in where else f"{where} FAIL"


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
        (data_avail << KM_IRQ_OUTBOUND_DATA_AVAIL)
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
        self.bp_cells = draw_fifo_cells(bp, _BP_EXTRA)
        self.bp_pair = (bp.getrandbits(32), bp.getrandbits(32))
        self.bp_b_hold = BP_ANSWER_CLKS + bp.randrange(16, 33)
        self.bp_r_hold = BP_ANSWER_CLKS + bp.randrange(8, 25)
        self.bp_reg_order = bp.choice(("aw_first", "w_first"))
        self.bp_reg_depth = bp.randrange(1, 5)
        # The second value of each register differs from the first, so a write
        # the outstanding pair loses reads back as the first value.
        ctrl0, en0 = bp.randrange(1, 4), bp.randrange(1, 8)
        self.bp_ctrl = (ctrl0, bp.choice([v for v in range(1, 4) if v != ctrl0]))
        self.bp_en = (en0, bp.choice([v for v in range(1, 8) if v != en0]))
        self.rdata_wr = bp.getrandbits(32)
        self.subword = tuple(bp.getrandbits(16) for _ in _SUBWORD)
        # Back-to-back SEP_CTRL leg: response-mode values (1..3, spread onto
        # the two response bits) before the pair (pre), of the flush write (x)
        # and of the full-word second write (y), pairwise different. pre is not
        # 0, so a strobes-ignored strb0_off W2 (full word 0) never reads as pre.
        # Per variant, the words queued in the inbound FIFO before the pair.
        fb = SepSeededRng(seed ^ _FB2B_SALT)
        self.fb2b_x = fb.randrange(1, 4)
        rest = [v for v in range(1, 4) if v != self.fb2b_x]
        self.fb2b_pre = fb.choice(rest)
        self.fb2b_y = next(v for v in rest if v != self.fb2b_pre)
        self.fb2b_fill = {
            v: tuple(fb.getrandbits(32) for _ in range(fb.randrange(1, KM_MBOX_DEPTH + 1)))
            for v in _FB2B_VARIANTS
        }

    def summary(self) -> str:
        return (
            f"seed={self.seed} depth={KM_MBOX_DEPTH} "
            f"fill0=0x{self.fill_words[0]:08x} overflow=0x{self.overflow_word:08x} "
            f"wsep_armed={sorted(self.wsep_armed)} "
            f"bp_cells={[(o, d, b) for o, d, b, _w in self.bp_cells]} "
            f"bp_b_hold={self.bp_b_hold} bp_r_hold={self.bp_r_hold} "
            f"bp_reg={self.bp_reg_order}/{self.bp_reg_depth} "
            f"bp_ctrl={self.bp_ctrl} bp_en={self.bp_en} "
            f"fb2b pre/x/y={self.fb2b_pre}/{self.fb2b_x}/{self.fb2b_y} "
            f"fb2b_fill_len={[len(self.fb2b_fill[v]) for v in _FB2B_VARIANTS]}"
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
            "CHK-MBX-RDATA-WR",
            "CHK-MBX-WSTRB",
            "CHK-MBX-SUBWORD",
            "CHK-MBX-SUBWORD-FILL",
            "CHK-KMBOX-UNSTROBED-LANE",
            "CHK-KMBOX-FLUSH-B2B",
        )
        shard = sep_shard(
            self,
            {
                1: tuple(c for c in self.required_evidence if c != "CHK-MBX-BP-REG"),
                2: ("CHK-HELD", "CHK-IDLE", "CHK-MBX-BP-REG"),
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
        if shard != 2:
            await self._chk_rdata_wr(cfg)
            await self._chk_wstrb()
            subword_fails = await self._chk_subword(cfg)
            await self._chk_subword_fill(cfg)
            async with self.bp.m_axi_window():
                await self._chk_unstrobed_lane(cfg)
            await self._chk_flush_b2b(cfg)
            if subword_fails:
                raise AssertionError("; ".join(subword_fails))

    def _mbox_wr_err_count(self) -> int:
        return self.rd(cocotb.top.km_mbox_sep_wr_err_count_o)

    def _irq_agg(self) -> int:
        vec = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << KM_MBOX_IRQ_AGG)
        return (vec >> KM_MBOX_IRQ_AGG) & 1

    async def _expect_status(self, where: str, **fields) -> None:
        got = await self.mb.read_status()
        exp = _pack_status(**fields)
        assert got == exp, f"{_fail_tag(where)}: STATUS 0x{got:08x} != golden 0x{exp:08x}"

    async def _expect_irq(self, where: str, **fields) -> None:
        got = await self.mb.read_irq_status()
        exp = _pack_irq(**fields)
        assert got == exp, f"{_fail_tag(where)}: IRQ_STATUS 0x{got:08x} != golden 0x{exp:08x}"

    async def _chk_idle(self) -> None:
        await self._expect_status("CHK-IDLE", inbound_depth=0)
        await self._expect_irq("CHK-IDLE", inbound_depth=0)
        assert self._irq_agg() == 0, "CHK-IDLE FAIL: aggregator [14] set at reset"
        self.logger.info(
            "CHK-IDLE PASS: empty STATUS/IRQ_STATUS match the golden; aggregator [14]=0"
        )

    async def _chk_underflow(self) -> None:
        # The driver packs X/Z as 0, so the bus monitor checks this error beat's
        # lanes for X/Z.
        mon = self.env.axi_monitor
        mon.open_error_rdata_window()
        try:
            resp, data = await self.mb.read_data_raw(expect_error=True)
        finally:
            mon.close_error_rdata_window()
        assert resp == RESP_SLVERR, (
            f"CHK-UFL FAIL: empty READ_DATA resp={resp} data=0x{data:08x}, expected SLVERR"
        )
        # architecture.adoc:238-240 states the response of an empty read, not its
        # data, so the data word is observed, not graded.
        self.logger.info(
            "INFO-UFL-DATA resp_mode=SLVERR resp=%d chk=CHK-UFL data=0x%08x; the spec states "
            "no read data for an empty-FIFO read",
            resp,
            data,
        )
        await self._expect_status("CHK-UFL", inbound_depth=0, outbound_underflow=1)
        await self._expect_irq("CHK-UFL", inbound_depth=0, outbound_underflow=1)
        self.logger.info("CHK-UFL PASS: empty READ_DATA -> SLVERR, outbound_underflow latched")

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
        resp, timed_out = await self.mb.write_ctrl_wide_raw(ctrl_64_lo)
        # hw/sys/sep/doc/memory_map.adoc:83-85: a generated register block answers
        # SLVERR to a 64-bit access to its last 32-bit register.
        assert not timed_out and resp == RESP_SLVERR, (
            f"CHK-CTRL FAIL: 64-bit write beat at SEP_CTRL returned resp={resp} "
            f"timed_out={timed_out}, expected SLVERR"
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
        assert resp == RESP_OKAY, (
            f"CHK-UFL-RESP FAIL: empty READ_DATA with resp-mode=OKAY returned "
            f"resp={resp} data=0x{data:08x}"
        )
        self.logger.info(
            "INFO-UFL-DATA resp_mode=OKAY resp=%d chk=CHK-UFL-RESP data=0x%08x; the spec "
            "states no read data for an empty-FIFO read",
            resp,
            data,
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

        await self.mb.write_status(1 << KM_STATUS_INBOUND_OVERFLOW)
        await self.mb.write_irq_status(1 << KM_IRQ_INBOUND_OVERFLOW)
        await self._expect_status("CHK-OVR-RESP FAIL (cleared)", inbound_depth=KM_MBOX_DEPTH)
        await self._expect_irq("CHK-OVR-RESP FAIL (cleared)", inbound_depth=KM_MBOX_DEPTH)
        await self.mb.write_ctrl(1 << KM_CTRL_INBOUND_OVERFLOW_RESP)
        resp = await self.mb.write_data_raw(cfg.overflow_word)
        assert resp == RESP_OKAY, (
            f"CHK-OVR-RESP FAIL: write-to-full with resp-mode=OKAY returned {resp}"
        )
        await self._expect_status("CHK-OVR-RESP", inbound_depth=KM_MBOX_DEPTH, inbound_overflow=1)
        await self._expect_irq("CHK-OVR-RESP", inbound_depth=KM_MBOX_DEPTH, inbound_overflow=1)
        head["okay"] = self.rd_known(cocotb.top.km_infifo_head_o)
        self.logger.info(
            "CHK-OVR-RESP PASS: resp-mode=OKAY on the next overrun; cleared sticky bit set again; "
            "depth still %d",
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
        assert await self._agg_after(_IRQ_EN_ERR) == 1, (
            "CHK-IRQ FAIL: aggregator [14] stayed 0 with overflow sticky and enable set"
        )
        irq_held = await self.mb.read_irq_status()
        agg = await self._agg_after(0)
        irq_after = await self.mb.read_irq_status()
        assert agg == 0, "CHK-IRQ FAIL: aggregator [14] stayed 1 after IRQ_ENABLE=0"
        assert irq_after == irq_held, (
            f"CHK-IRQ FAIL: IRQ_STATUS changed when enable cleared "
            f"(0x{irq_held:08x} -> 0x{irq_after:08x})"
        )
        assert await self._agg_after(_IRQ_EN_ERR) == 1, (
            "CHK-IRQ FAIL: aggregator [14] did not return with enable"
        )

        await self.mb.write_status(_STICKY_STATUS)
        await self.mb.write_irq_status(_STICKY_IRQ)
        irq_w1c = await self.mb.read_irq_status()
        assert self._irq_agg() == 0, (
            "CHK-IRQ FAIL: aggregator [14] stayed after W1C with the enable still set "
            f"(SEP_IRQ_STATUS read back 0x{irq_w1c:08x})"
        )
        await self._expect_status("CHK-IRQ-W1C", inbound_depth=KM_MBOX_DEPTH)
        await self._expect_irq("CHK-IRQ-W1C", inbound_depth=KM_MBOX_DEPTH)
        await self.mb.write_irq_enable(0)
        self.logger.info(
            "CHK-IRQ PASS: enable raises aggregator [14], disable drops the pin "
            "with IRQ_STATUS held, W1C clears both"
        )

    async def _agg_after(self, enable: int, chk: str = "") -> int:
        """Write SEP_IRQ_ENABLE, read it back, return aggregator [14]."""
        return (await self._enable_and_agg(enable, chk))[1]

    async def _enable_and_agg(self, enable: int, chk: str = "") -> tuple[int, int]:
        """Write SEP_IRQ_ENABLE, read it back; return (readback, aggregator [14]).

        A non-OKAY response or a read-back that differs from ``enable`` raises,
        prefixed with ``<chk> FAIL:`` when ``chk`` names the check it serves.
        """
        tag = f"{chk} FAIL: " if chk else ""
        try:
            await self.mb.write_irq_enable(enable)
            got = await self.mb.read_irq_enable()
        except AssertionError as e:
            raise AssertionError(f"{tag}{e}") from e
        if got != enable:
            raise AssertionError(f"{tag}SEP_IRQ_ENABLE read 0x{got:08x}, wrote 0x{enable:08x}")
        return got, self._irq_agg()

    async def _chk_flush(self) -> None:
        # Latch both sticky errors in both copies, so the flush can be shown to
        # clear neither: overflow by writing to the full inbound FIFO, underflow
        # by reading the empty outbound FIFO.
        resp = await self.mb.write_data_raw(0xA5A5_A5A5, expect_error=True)
        assert resp == RESP_SLVERR, "CHK-FLUSH FAIL: setup: write-to-full was not SLVERR"
        resp, _data = await self.mb.read_data_raw(expect_error=True)
        assert resp == RESP_SLVERR, "CHK-FLUSH FAIL: setup: empty READ_DATA was not SLVERR"
        sticky = {"inbound_overflow": 1, "outbound_underflow": 1}
        await self._expect_status("CHK-FLUSH setup", inbound_depth=KM_MBOX_DEPTH, **sticky)
        await self._expect_irq("CHK-FLUSH setup", inbound_depth=KM_MBOX_DEPTH, **sticky)
        # inbound_write_space_avail is a level: 0 while the inbound FIFO is full.
        en_full, space_full = await self._enable_and_agg(_IRQ_EN_SPACE, "CHK-MBX-IRQ-SPACE")
        await self._flush("CHK-FLUSH")

        # Full golden after the flush: inbound empty at depth 0, outbound still
        # empty, and both sticky errors still set in STATUS and IRQ_STATUS.
        await self._expect_status("CHK-FLUSH FAIL", inbound_depth=0, **sticky)
        await self._expect_irq("CHK-FLUSH FAIL", inbound_depth=0, **sticky)
        space_empty = await self._agg_after(_IRQ_EN_SPACE, "CHK-MBX-IRQ-SPACE")
        space_off = await self._agg_after(0, "CHK-MBX-IRQ-SPACE")
        exp_space = (0, 1, 0)
        got_space = (space_full, space_empty, space_off)
        assert got_space == exp_space and en_full == _IRQ_EN_SPACE, (
            f"CHK-MBX-IRQ-SPACE FAIL: aggregator [14] with only inbound_write_space_avail_en "
            f"(inbound full, inbound empty, enable cleared) = {got_space}, expected {exp_space}; "
            f"SEP_IRQ_ENABLE read back 0x{en_full:08x} with the inbound FIFO full, expected "
            f"0x{_IRQ_EN_SPACE:08x}"
        )
        self.logger.info(
            "CHK-MBX-IRQ-SPACE PASS: with only inbound_write_space_avail_en set (SEP_IRQ_ENABLE "
            "read back 0x%08x with the inbound FIFO full), aggregator [14] reads %d with the "
            "inbound FIFO full and %d after the flush emptied it; %d after the enable is "
            "cleared (sticky errors set, their enables 0)",
            en_full,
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
        try:
            zero_resp = (await self.mb.write_status(0), await self.mb.write_irq_status(0))
        except AssertionError as e:
            raise AssertionError(
                f"CHK-MBX-W1C-BIT FAIL: write of 0 to SEP_STATUS or SEP_IRQ_STATUS: {e}"
            ) from e
        assert zero_resp == (RESP_OKAY, RESP_OKAY), (
            f"CHK-MBX-W1C-BIT FAIL: write of 0 to (SEP_STATUS, SEP_IRQ_STATUS) resp="
            f"{zero_resp}, expected ({RESP_OKAY}, {RESP_OKAY}) (OKAY)"
        )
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
            "CHK-MBX-W1C-BIT PASS: a write of 0 to SEP_STATUS and SEP_IRQ_STATUS (resp %s, %s: "
            "OKAY) keeps both sticky errors; a write of 1 to inbound_overflow alone clears it "
            "and keeps outbound_underflow in both copies",
            *zero_resp,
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

    def _ctrl_shape(
        self, leg: str, *, out: int, held: str, hold: int, order: str | None = None, depth: int = 0
    ) -> None:
        """CTRL-MBX-BP-SHAPE: the call put at least ``out`` accesses outstanding
        at once and held the ``held`` ready ("b" or "r") at 0 for at least one
        sample with its valid at 1, as seen on the m_axi ports. For a write call with
        a drawn ``order``, the first AWVALID and WVALID samples of the call
        show that order, at least ``depth`` samples apart."""
        s = self.bp.shape
        ok, seen = self.bp.shape_check(out=out, held=held, order=order, depth=depth)
        assert ok, (
            f"CTRL-MBX-BP-SHAPE FAIL: {leg}: {s.text()}; expected at least {out} outstanding, "
            f"{held.upper()}READY held at least 1 sample (drawn hold {hold}), no unknown sample"
            + (f", AW/W order {order} gap >= {depth} (observed {seen})" if order else "")
        )
        self.logger.info(
            "CTRL-MBX-BP-SHAPE PASS: %s %s drawn_hold=%d drawn_order=%s drawn_depth=%d "
            "observed_order=%s observed_gap=%s",
            leg,
            s.text(),
            hold,
            order or "-",
            depth if order and order != "same" else 0,
            seen[0] if order and seen else "-",
            seen[1] if order and seen else "-",
        )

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
            self._ctrl_shape(
                f"BP-FIFO write {i}", out=1, held="b", hold=hold, order=order, depth=depth
            )
            await self._expect_status("CHK-MBX-BP-FIFO FAIL", inbound_depth=i)
        n = len(cfg.bp_cells)
        res = await self.bp.concurrent(
            [MboxAccess(KM_MBOX_WRITE_DATA, w) for w in cfg.bp_pair],
            profile_for("aw_first", 1, b_ready=cfg.bp_b_hold),
        )
        self._ctrl_shape(
            "BP-FIFO pair", out=2, held="b", hold=cfg.bp_b_hold, order="aw_first", depth=1
        )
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
            "held, then 2 outstanding writes with BREADY held (drawn hold %d clocks): each OKAY, "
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
        self._ctrl_shape("BP-RD three", out=3, held="r", hold=cfg.bp_r_hold)
        got = [(resp, False)] + [(r.resp, r.timed_out) for r in res]
        assert got == [(RESP_OKAY, False)] * 4, (
            f"CHK-MBX-BP-RD FAIL: empty SEP_READ_DATA reads and a SEP_STATUS read with RREADY "
            f"held {cfg.bp_r_hold} clocks returned {got}, expected OKAY each with no timeout "
            "(outbound_underflow_resp=1)"
        )
        # The single read above latched outbound_underflow before this STATUS read.
        exp_status = _pack_status(inbound_depth=0, outbound_underflow=1)
        assert res[2].data == exp_status, (
            f"CHK-MBX-BP-RD FAIL: the SEP_STATUS read outstanding with the empty reads returned "
            f"0x{res[2].data:08x}, expected 0x{exp_status:08x} (empty, outbound_underflow set)"
        )
        await self._expect_status("CHK-MBX-BP-RD FAIL", inbound_depth=0, outbound_underflow=1)
        await self._expect_irq("CHK-MBX-BP-RD FAIL", inbound_depth=0, outbound_underflow=1)
        self.logger.info(
            "CHK-MBX-BP-RD PASS: 1 then 2 outstanding empty SEP_READ_DATA reads and a "
            "SEP_STATUS read, RREADY held (drawn hold %d clocks): each OKAY with "
            "outbound_underflow_resp=1; the outstanding SEP_STATUS read 0x%08x; "
            "outbound_underflow latched in STATUS and IRQ_STATUS",
            cfg.bp_r_hold,
            res[2].data,
        )
        self.logger.info(
            "INFO-MBX-BP-RD empty read data 0x%08x, 0x%08x, 0x%08x",
            data,
            res[0].data,
            res[1].data,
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
        self._ctrl_shape(f"BP-REG {reg}", out=1, held="b", hold=hold, order=order, depth=depth)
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
        self._ctrl_shape("BP-REG write pair", out=2, held="b", hold=hold, order="same")
        rd = await self.bp.concurrent(
            [
                MboxAccess(KM_MBOX_CTRL),
                MboxAccess(KM_MBOX_IRQ_ENABLE),
                MboxAccess(KM_MBOX_STATUS),
                MboxAccess(KM_MBOX_IRQ_STATUS),
            ],
            profile_for("same", 0, r_ready=cfg.bp_r_hold),
        )
        self._ctrl_shape("BP-REG read four", out=4, held="r", hold=cfg.bp_r_hold)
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
            "CHK-MBX-BP-REG PASS: SEP_CTRL write (%s) and SEP_IRQ_ENABLE write (%s), AW and W "
            "at the drawn gap %d, BREADY held (drawn hold %d): read 0x%08x / 0x%08x; then 2 "
            "outstanding writes and 4 outstanding reads with RREADY held (drawn hold %d): all "
            "OKAY, reads 0x%08x / 0x%08x match the written values and 0x%08x / 0x%08x the empty "
            "STATUS/IRQ_STATUS golden; aggregator %d",
            cfg.bp_reg_order,
            other,
            cfg.bp_reg_depth,
            hold,
            *first,
            cfg.bp_r_hold,
            *vals,
            agg,
        )
        await self.mb.write_ctrl(0)
        await self.mb.write_irq_enable(0)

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
        self.logger.info("INFO-MBX-RDATA-WR resp=%d", resp)

    async def _partial_write(self, off: int, nbytes: int, data: int) -> int:
        """One ``nbytes`` write at SEP_WRITE_DATA + ``off``; CTRL-MBX-WSTRB-PINS grades its
        AWADDR and its one W beat on the s_axi pins. Returns the response."""
        obs = {"aw": None, "w": None, "beats": []}
        watch = cocotb.start_soon(self._watch_fill_beat(obs))
        try:
            resp, _ = await self.bp.ungraded(KM_MBOX_WRITE_DATA + off, nbytes, data)
        finally:
            watch.kill()
        addr = self.mb.base + KM_MBOX_WRITE_DATA + off
        strb = ((1 << nbytes) - 1) << (addr % _S_AXI_BYTES)
        seen = [b for b, _ in obs["beats"]]
        ok = obs.get("awaddr") == addr and seen == [strb]
        line = (
            f"CTRL-MBX-WSTRB-PINS {'PASS' if ok else 'FAIL'}: {nbytes}-byte write at "
            f"SEP_WRITE_DATA+{off}: s_axi AWADDR={obs.get('awaddr', 0):#010x} (want {addr:#010x}), "
            f"W beats WSTRB={[hex(b) for b in seen]} (want [{strb:#x}])"
        )
        assert ok, line
        self.logger.info("%s", line)
        return resp

    async def _chk_wstrb(self) -> None:
        # Pre-state from _chk_rdata_wr: both FIFOs empty, both stickies clear.
        for nbytes in (1, 2, 3):
            resp = await self._partial_write(0, nbytes, 0x5A5A)
            assert resp == RESP_SLVERR, (
                f"CHK-MBX-WSTRB FAIL: {nbytes}-byte write at SEP_WRITE_DATA answered "
                f"resp={resp}, expected SLVERR"
            )
            await self._expect_status(f"CHK-MBX-WSTRB FAIL ({nbytes}-byte write)", inbound_depth=0)
            await self._expect_irq(f"CHK-MBX-WSTRB FAIL ({nbytes}-byte write)", inbound_depth=0)
        self.logger.info(
            "CHK-MBX-WSTRB PASS: a 1-byte, a 2-byte and a 3-byte write at SEP_WRITE_DATA "
            "answered SLVERR and left SEP_STATUS and SEP_IRQ_STATUS at the empty golden: no "
            "push, no sticky"
        )

    async def _empty_mbox(self, where: str) -> None:
        await self._flush(where)
        await self.mb.write_status(_STICKY_STATUS)
        await self.mb.write_irq_status(_STICKY_IRQ)

    async def _chk_subword(self, cfg: SepKmMboxProtoCfg) -> list[str]:
        """Grade the three sub-word writes; return the FAIL line of each failing one."""
        # Pre-state from _chk_wstrb: both FIFOs empty, both stickies clear. The
        # writes come first in _SUBWORD. No register text states the result of a
        # sub-word read of SEP_READ_DATA, so the reads are logged only.
        exp_status, exp_irq = _pack_status(inbound_depth=0), _pack_irq(inbound_depth=0)
        writes, fails = [], []
        mon = self.env.axi_monitor
        for (reg, off, nbytes, is_wr), val in zip(_SUBWORD, cfg.subword, strict=True):
            mon.arm_expected_decerr(1)
            data = val & ((1 << (8 * nbytes)) - 1) if is_wr else None
            if is_wr:
                resp, rdata = await self._partial_write(off, nbytes, data), 0
            else:
                resp, rdata = await self.bp.ungraded(reg + off, nbytes)
            if resp != RESP_DECERR:
                mon.release_expected_decerr(1)
            status = await self.mb.read_status()
            irq = await self.mb.read_irq_status()
            self.logger.info(
                "INFO-MBX-SUBWORD %s %s+%d bytes=%d data=0x%x resp=%d rdata=0x%x "
                "STATUS=0x%08x IRQ_STATUS=0x%08x head=0x%x%s",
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
                " chk=CHK-MBX-SUBWORD" if is_wr else "",
            )
            if is_wr:
                writes.append(f"+{off}/{nbytes}B:resp={resp},STATUS=0x{status:08x}")
                status2, irq2 = await self.mb.read_status(), await self.mb.read_irq_status()
                bad = [
                    f"{name}=0x{got:x} expected 0x{exp:x}"
                    for name, got, exp in (
                        ("resp", resp, RESP_SLVERR),
                        ("STATUS", status, exp_status),
                        ("IRQ_STATUS", irq, exp_irq),
                        ("STATUS second read", status2, exp_status),
                        ("IRQ_STATUS second read", irq2, exp_irq),
                    )
                    if got != exp
                ]
                if bad:
                    fails.append(
                        f"CHK-MBX-SUBWORD FAIL ({nbytes}-byte write at SEP_WRITE_DATA+{off}): "
                        + ", ".join(bad)
                    )
                    self.logger.error("%s", fails[-1])
                    # The next write is graded from the empty state again.
                    await self._empty_mbox("CHK-MBX-SUBWORD recovery")
        assert len(writes) == 3, f"CHK-MBX-SUBWORD FAIL: {len(writes)} writes graded, expected 3"
        if not fails:
            self.logger.info(
                "CHK-MBX-SUBWORD PASS: sub-word writes at SEP_WRITE_DATA answered SLVERR and "
                "pushed no word: %s",
                " ".join(writes),
            )
        await self._empty_mbox("CHK-MBX-SUBWORD teardown")
        return fails

    async def _watch_fill_beat(self, obs: dict) -> None:
        """Sample the s_axi pins until killed.

        Records the first cycle AWVALID and WVALID are high, AWADDR in the first of
        them, and every W handshake as (WSTRB, WDATA).
        """
        dut = cocotb.top
        cycle = 0
        while True:
            await RisingEdge(dut.clk_i)
            cycle += 1
            if obs["aw"] is None and dut.s_axi_awvalid.value == 1:
                obs["aw"] = cycle
                obs["awaddr"] = self.rd(dut.s_axi_awaddr)
            if dut.s_axi_wvalid.value == 1:
                if obs["w"] is None:
                    obs["w"] = cycle
                if dut.s_axi_wready.value == 1:
                    obs["beats"].append(
                        (self.rd(dut.s_axi_wstrb), self.rd(dut.s_axi_wdata, allow_unknown=True))
                    )

    async def _fill_store(
        self, name: str, reg: int, off: int, fill: int, pre: int, *, strobe_fill: bool = False
    ) -> int:
        """One 1-byte write of 0x00 at ``reg + off`` with the register-relative
        ``fill`` on the other bytes of the register and 0 on every other inactive
        lane of the beat; returns the response.

        The write goes on the CPU-LSU splice with no timing profile, so AW and W
        leave together. CTRL-MBX-SUBWORD-FILL grades that on the s_axi pins: AWVALID
        and WVALID first high in the same cycle, and one W beat with the single
        strobe of byte ``off`` and the fill on its inactive lanes.

        ``strobe_fill`` (negative control, ``off`` 1 only): a 2-byte write at
        byte +0 instead, so byte 0 is strobed and carries the fill and byte 1
        carries 0x00.
        """
        addr = self.mb.base + reg
        lane0 = addr % _S_AXI_BYTES
        assert (fill >> (8 * off)) & 0xFF == 0 and lane0 + 4 <= _S_AXI_BYTES, (
            f"test bug: fill 0x{fill:08x} covers the strobed byte +{off} of {name}"
        )
        assert not strobe_fill or off == 1, "test bug: the fill-lane control needs byte +1"
        beat_fill = fill << (8 * lane0)
        nbytes, first = (2, 0) if strobe_fill else (1, off)
        strb = ((1 << nbytes) - 1) << (lane0 + first)
        active = ((1 << (8 * nbytes)) - 1) << (8 * (lane0 + first))
        obs = {"aw": None, "w": None, "beats": []}
        lane_fill = SepWLaneFill(self.env.axi_agent)
        watch = cocotb.start_soon(self._watch_fill_beat(obs))
        lane_fill.arm(beat_fill)
        try:
            resp, _ = await self.bp.ungraded(reg + first, nbytes, fill & 0xFF if strobe_fill else 0)
        finally:
            watch.kill()
            lane_fill.restore()
        beats = obs["beats"]
        ok = (
            obs["aw"] is not None
            and obs["aw"] == obs["w"]
            and len(beats) == 1
            and beats[0][0] == strb
            and beats[0][1] & ~active == beat_fill & ~active
            and (not strobe_fill or beats[0][1] & active == beat_fill & active)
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
        neg = self.subword_neg and fill != exp
        if neg:
            self.subword_neg = False
            self.logger.info(
                "INFO-NEG-CONTROL seed=%d plusarg=%s chk=CHK-MBX-SUBWORD-FILL: reg=%s held "
                "0x%08x: a 2-byte write at byte +0 strobes the fill lane with fill 0x%08x",
                self.random_seed(),
                _NEG_SUBWORD_FILL,
                name,
                exp,
                fill,
            )
        resp = await self._fill_store(name, reg, off, fill, pre, strobe_fill=neg)
        got = await self.mb._rd32(reg)
        assert got == exp, (
            f"CHK-MBX-SUBWORD-FILL FAIL: reg={name} byte +{off} write with fill 0x{fill:08x} "
            f"(resp={resp}) reads 0x{got:08x}, expected 0x{exp:08x}: the fill of a narrow "
            "store must not reach the register"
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
        # Pre-state from _chk_subword: both FIFOs empty, both stickies clear.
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
        self.subword_neg = _NEG_SUBWORD_FILL in cocotb.plusargs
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
            assert resp == RESP_OKAY, f"CHK-MBX-SUBWORD-FILL FAIL: setup: fill write resp={resp}"
        resp = await self.mb.write_data_raw(cfg.overflow_word, expect_error=True)
        assert resp == RESP_SLVERR, f"CHK-MBX-SUBWORD-FILL FAIL: setup: write-to-full resp={resp}"
        resp, _data = await self.mb.read_data_raw(expect_error=True)
        assert resp == RESP_SLVERR, f"CHK-MBX-SUBWORD-FILL FAIL: setup: empty READ_DATA resp={resp}"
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

    async def _raw_store(self, name: str, reg: int, pre: int, *, neg: bool = False) -> int:
        """One raw m_axi store into ``reg`` with 1s on bytes 0-2 and WSTRB
        on byte 3 only; grades the beat on the pins and returns BRESP.

        ``neg`` (negative control): WSTRB also strobes byte 0, which carries 0.
        """
        addr = self.mb.base + reg
        lane0 = addr % _S_AXI_BYTES
        strb, fill = (_NEG_RAW_STRB, _NEG_RAW_FILL) if neg else (_RAW_STRB, _RAW_FILL)
        wstrb = strb << lane0
        wdata = fill << (8 * lane0)
        res = await self.raw.write(addr, wdata, wstrb)
        reg_lanes = 0xFFFF_FFFF << (8 * lane0)
        ok = (
            res.aw == [(addr, 2)]
            and len(res.w) == 1
            and res.w[0][0] == wstrb
            and res.w[0][1] is not None
            and res.w[0][1] & reg_lanes == wdata
            and res.w[0][2] == 1
        )
        assert ok, (
            f"CTRL-KMBOX-UNSTROBED-PINS FAIL: reg={name}: m_axi AW {res.aw}, W "
            f"{[(hex(b), None if d is None else hex(d), last) for b, d, last in res.w]}; "
            f"expected AW (0x{addr:x}, 2) and one W beat WSTRB=0x{wstrb:02x} "
            f"WDATA=0x{wdata:016x} on the register lanes, WLAST=1"
        )
        assert res.resp in (RESP_OKAY, RESP_SLVERR), (
            f"CHK-KMBOX-UNSTROBED-LANE FAIL: reg={name} raw store resp={res.resp}, "
            "expected OKAY or SLVERR: the store did not reach the register block"
        )
        self.logger.info(
            "CTRL-KMBOX-UNSTROBED-PINS PASS: reg=%s pre=0x%08x m_axi AWADDR=0x%08x AWSIZE=2; "
            "one W beat WSTRB=0x%02x WDATA=0x%016x WLAST=1 resp=%d",
            name,
            pre,
            addr,
            res.w[0][0],
            res.w[0][1],
            res.resp,
        )
        return res.resp

    async def _grade_unstrobed(
        self, name: str, reg: int, held: int, cleared: int | None = None, self_clear: int = 0
    ) -> int:
        """Read ``reg`` (it must read ``held``), store fill 1s on its unstrobed
        bytes, and read it again; return the value read.

        IHI 0022 B1.1 lets an AXI4-Lite subordinate use the strobes, ignore them
        and write the full word, or answer an error. Using the strobes or an
        SLVERR leaves ``held``. The full-word write leaves ``held`` too, except a
        write-one-to-clear field at 1, which reads ``cleared``. ``self_clear``
        bits that the full-word write sets are cleared by hardware, so the read
        repeats, bounded, until they read 0.
        """
        pre = await self.mb._rd32(reg)
        assert pre == held, (
            f"CTRL-KMBOX-UNSTROBED-PRE FAIL: reg={name} reads 0x{pre:08x} before the "
            f"store, expected 0x{held:08x}"
        )
        self.logger.info("CTRL-KMBOX-UNSTROBED-PRE PASS: reg=%s pre=0x%08x", name, pre)
        neg = self.unstrobed_neg
        if neg:
            self.unstrobed_neg = False
            self.logger.info(
                "INFO-NEG-CONTROL seed=%d plusarg=%s chk=CHK-KMBOX-UNSTROBED-LANE: reg=%s held "
                "0x%08x: WSTRB 0x%x strobes byte 0, which carries 0",
                self.random_seed(),
                _NEG_UNSTROBED,
                name,
                held,
                _NEG_RAW_STRB,
            )
        resp = await self._raw_store(name, reg, pre, neg=neg)
        got = await self.mb._rd32(reg)
        for _ in range(16):
            if not got & self_clear:
                break
            await ClockCycles(cocotb.top.clk_i, 1)
            got = await self.mb._rd32(reg)
        allowed = [held]
        if cleared is not None and resp == RESP_OKAY:
            allowed.append(cleared)
        text = ",".join(f"0x{v:08x}" for v in allowed)
        assert got in allowed, (
            f"CHK-KMBOX-UNSTROBED-LANE FAIL: reg={name} fill=0x{_RAW_FILL:06x} on unstrobed "
            f"bytes 0-2 (resp={resp}) reads 0x{got:08x}, allowed {text}: with the strobes "
            "used, ignored (full word written) or an SLVERR, the register ends at one of these"
        )
        if cleared is None:
            outcome = "held (strobes used or ignored)"
        elif got == cleared:
            outcome = "cleared (full word written)"
        else:
            outcome = "held (strobes used or SLVERR)"
        self.unstrobed_cells += 1
        self.logger.info(
            "CHK-KMBOX-UNSTROBED-LANE cell PASS: reg=%s fill=0x%06x resp=%d rdata=0x%08x "
            "allowed=%s outcome=%s",
            name,
            _RAW_FILL,
            resp,
            got,
            text,
            outcome,
        )
        return got

    async def _chk_unstrobed_lane(self, cfg: SepKmMboxProtoCfg) -> None:
        # Pre-state from _chk_subword_fill: both FIFOs empty, stickies clear,
        # SEP_CTRL and SEP_IRQ_ENABLE 0.
        self.raw = SepExtRawWrite(
            self.env.ext_axi_agent,
            cocotb.top,
            cocotb.top.clk_i,
            "m_axi",
            timeout_ns=int(BP_TIMEOUT_CYCLES * self.cfg.sys_clk_period_ns),
        )
        self.unstrobed_cells = 0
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
        self.unstrobed_neg = _NEG_UNSTROBED in cocotb.plusargs
        ctrl_resp = (1 << KM_CTRL_INBOUND_OVERFLOW_RESP) | (1 << KM_CTRL_OUTBOUND_UNDERFLOW_RESP)
        await self.mb.write_ctrl(0)
        await self.mb.write_irq_enable(0)
        await self._expect_status("CTRL-KMBOX-UNSTROBED-PRE FAIL", inbound_depth=0)
        await self._expect_irq("CTRL-KMBOX-UNSTROBED-PRE FAIL", inbound_depth=0)

        # sw=rw cells hold 1 on every bit the fill sets, so the strobes used and
        # the full word written give the same value.
        await self.mb.write_irq_enable(en_all)
        await self._grade_unstrobed("SEP_IRQ_ENABLE", KM_MBOX_IRQ_ENABLE, en_all)
        await self.mb.write_irq_enable(0)

        # Both FIFOs are empty, so a FLUSH taken from the fill leaves the same
        # SEP-side state as no flush.
        await self.mb.write_ctrl(ctrl_resp)
        await self._grade_unstrobed(
            "SEP_CTRL", KM_MBOX_CTRL, ctrl_resp, self_clear=1 << KM_CTRL_FLUSH
        )
        await self._expect_status("CHK-KMBOX-UNSTROBED-LANE FAIL: SEP_CTRL.FLUSH", inbound_depth=0)
        await self._expect_irq("CHK-KMBOX-UNSTROBED-LANE FAIL: SEP_CTRL.FLUSH", inbound_depth=0)
        await self.mb.write_ctrl(0)

        await self.mb._wr32(KM_MBOX_WRITE_SEPARATOR, _WSEP_ARMED)
        await self._grade_unstrobed("SEP_WRITE_SEPARATOR", KM_MBOX_WRITE_SEPARATOR, _WSEP_ARMED)
        await self._expect_status(
            "CHK-KMBOX-UNSTROBED-LANE FAIL: SEP_WRITE_SEPARATOR", inbound_depth=0
        )
        resp = await self.mb.write_data_raw(cfg.fill_words[0])
        assert resp == RESP_OKAY, f"CHK-KMBOX-UNSTROBED-LANE FAIL: inbound word resp={resp}"
        await self._expect_status("CHK-KMBOX-UNSTROBED-LANE FAIL: inbound word", inbound_depth=1)
        await self._expect_wsep("CHK-KMBOX-UNSTROBED-LANE", "after the inbound word", _WSEP_RESET)
        await self._flush("CHK-KMBOX-UNSTROBED-LANE")
        await self._expect_status("CHK-KMBOX-UNSTROBED-LANE FAIL: flush", inbound_depth=0)

        # Latch inbound_overflow and outbound_underflow in both copies, as in
        # _chk_subword_fill: overrun the full inbound FIFO, read the empty
        # outbound FIFO, then flush.
        for word in cfg.fill_words:
            resp = await self.mb.write_data_raw(word)
            assert resp == RESP_OKAY, f"CTRL-KMBOX-UNSTROBED-PRE FAIL: fill write resp={resp}"
        resp = await self.mb.write_data_raw(cfg.overflow_word, expect_error=True)
        assert resp == RESP_SLVERR, f"CTRL-KMBOX-UNSTROBED-PRE FAIL: write-to-full resp={resp}"
        resp, _data = await self.mb.read_data_raw(expect_error=True)
        assert resp == RESP_SLVERR, f"CTRL-KMBOX-UNSTROBED-PRE FAIL: empty READ_DATA resp={resp}"
        await self._flush("CTRL-KMBOX-UNSTROBED-PRE")
        sticky = {"inbound_overflow": 1, "outbound_underflow": 1}
        km_only = (
            (1 << KM_STATUS_OUTBOUND_OVERFLOW) | (1 << KM_STATUS_INBOUND_UNDERFLOW),
            1 << KM_IRQ_FLUSHED_BY_KM,
        )
        # Write-one-to-clear cells: a full-word write clears the two latched
        # bits; the KM-only bits read 0 in every outcome.
        st_after = await self._grade_unstrobed(
            "SEP_STATUS",
            KM_MBOX_STATUS,
            _pack_status(inbound_depth=0, **sticky),
            _pack_status(inbound_depth=0),
        )
        await self._expect_irq(
            "CHK-KMBOX-UNSTROBED-LANE FAIL: SEP_STATUS", inbound_depth=0, **sticky
        )
        irq_after = await self._grade_unstrobed(
            "SEP_IRQ_STATUS",
            KM_MBOX_IRQ_STATUS,
            _pack_irq(inbound_depth=0, **sticky),
            _pack_irq(inbound_depth=0),
        )
        st = await self.mb.read_status()
        assert st == st_after, (
            f"CHK-KMBOX-UNSTROBED-LANE FAIL: SEP_IRQ_STATUS store changed SEP_STATUS "
            f"0x{st_after:08x} to 0x{st:08x}"
        )
        self.logger.info(
            "INFO-KMBOX-UNSTROBED-KM-STICKY seed=%d: outbound_overflow, inbound_underflow "
            "(SEP_STATUS bits 0x%08x) and flushed_by_km (SEP_IRQ_STATUS bits 0x%08x) receive "
            "the same strobe-0 fill; only the KM sets them and KM is held, so each reads 0 "
            "before the store and in every allowed end value; their set path is not "
            "exercised; STATUS=0x%08x IRQ_STATUS=0x%08x after the stores",
            cfg.seed,
            km_only[0],
            km_only[1],
            st,
            irq_after,
        )

        await self.mb.write_status(_STICKY_STATUS)
        await self.mb.write_irq_status(_STICKY_IRQ)
        await self._expect_status("CHK-KMBOX-UNSTROBED-LANE FAIL: W1C", inbound_depth=0)
        await self._expect_irq("CHK-KMBOX-UNSTROBED-LANE FAIL: W1C", inbound_depth=0)
        self.logger.info(
            "CHK-KMBOX-UNSTROBED-LANE PASS: %d raw m_axi stores over 5 registers "
            "(SEP_IRQ_ENABLE[4:0], SEP_CTRL[2:0], SEP_WRITE_SEPARATOR[0], SEP_STATUS[23:20], "
            "SEP_IRQ_STATUS[4:2]; 16 bits had data 1 with strobe 0) each ended at a value "
            "IHI 0022 B1.1 allows: the sw=rw and SET cells at the held value, SEP_CTRL with "
            "FLUSH 0 and both FIFOs empty, the four sticky bits held or cleared; a strobed "
            "write of 1 then cleared the sticky bits",
            self.unstrobed_cells,
        )

    # --- back-to-back SEP_CTRL writes behind a flush ------------------------------------
    def _fb2b_pair(self, cfg: SepKmMboxProtoCfg, variant: str, *, flush: bool) -> list:
        """W1 (SEP_CTRL = x, FLUSH = ``flush``) and W2 right behind it on one AXI ID."""
        ctrl = KM_MBOX_BASE + KM_MBOX_CTRL
        w1 = _spread(cfg.fb2b_x, _CTRL_RESP_BITS) | (int(flush) << KM_CTRL_FLUSH)
        first = PipeAccess(ctrl, _FB2B_WR_ID, 2, w1.to_bytes(4, "little"))
        if variant == "strb0_off":
            second = PipeAccess(ctrl + 1, _FB2B_WR_ID, 0, b"\x00")
        else:
            y = _spread(cfg.fb2b_y, _CTRL_RESP_BITS)
            second = PipeAccess(ctrl, _FB2B_WR_ID, 2, y.to_bytes(4, "little"))
        return [first, second]

    @staticmethod
    def _fb2b_require(variant: str, skew: int, evs: list, names: tuple[str, ...]) -> None:
        """Fail on every event of the leg that did not complete within the access timeout."""
        missing = [n for n, ev in zip(names, evs, strict=True) if not ev.is_set()]
        if missing:
            raise AssertionError(
                f"CHK-KMBOX-FLUSH-B2B FAIL: {variant} skew {skew}: {', '.join(missing)} "
                f"not received within {ACCESS_TIMEOUT_CYCLES} clocks"
            )

    @staticmethod
    def _fb2b_resps(variant: str, skew: int, wresp: list[int], rresp: int | None) -> None:
        """W1 and the read answer OKAY; W2 OKAY, or also SLVERR for ``strb0_off``."""
        w2_ok = (RESP_OKAY,) if variant != "strb0_off" else (RESP_OKAY, RESP_SLVERR)
        if (
            wresp[0] != RESP_OKAY
            or any(r not in w2_ok for r in wresp[1:])
            or rresp not in (None, RESP_OKAY)
        ):
            raise AssertionError(
                f"CHK-KMBOX-FLUSH-B2B FAIL: {variant} skew {skew}: W1/W2 resp={wresp} read "
                f"resp={rresp}; expected W1 OKAY, W2 in {w2_ok}, read OKAY"
            )

    async def _fb2b_try(
        self,
        cfg: SepKmMboxProtoCfg,
        variant: str,
        drv,
        rec,
        skew: int,
        *,
        fill: tuple[int, ...] = (),
        flush: bool = True,
        w2: bool = True,
    ) -> dict:
        """One attempt: optional inbound fill, SEP_CTRL = pre, then the pair (W1 only
        when ``w2`` is false) and a SEP_CTRL read ``skew`` clocks after W1 (before it
        when negative). Fails on a response or a read value of SEP_CTRL that no order
        of the accesses gives.

        ``hit``: the read returned pre, so it was served before W1. ``gap``: clocks
        between the B handshakes of W1 and W2 on s_axi (-1 without W2). ``b1_lat``: clocks from the AW
        handshake to the B handshake of W1 on s_axi. ``ar_off``: clocks from the AW
        handshake of W1 to the AR handshake of the read. ``ar_r``: clocks from the AR
        handshake to the R handshake of the read. ``w``: the (WSTRB, WDATA) of
        each W handshake on s_axi; ``valid`` requires the beats of ``writes``.
        """
        pre = _spread(cfg.fb2b_pre, _CTRL_RESP_BITS)
        for i, word in enumerate(fill, start=1):
            resp = await self.mb.write_data_raw(word)
            assert resp == RESP_OKAY, (
                f"CHK-KMBOX-FLUSH-B2B FAIL: {variant} fill word {i} resp={resp}, expected OKAY"
            )
        if fill:
            await self._expect_status("CHK-KMBOX-FLUSH-B2B FAIL: fill", inbound_depth=len(fill))
        # Every attempt starts from SEP_CTRL = pre, and this write is the last
        # register-block access before the pair, so a read that reaches the block
        # in the clock W1 does is served first.
        await self.mb.write_ctrl(pre)
        # The watch records the B of this write on the same edge the write returns.
        await ClockCycles(cocotb.top.clk_i, 2)
        aw0, ar0, b0, r0 = len(rec.aw), len(rec.ar), len(rec.b), len(rec.r)
        read = PipeAccess(KM_MBOX_BASE + KM_MBOX_CTRL, _FB2B_RD_ID, 2, nbytes=4)
        writes = self._fb2b_pair(cfg, variant, flush=flush)[: 2 if w2 else 1]
        obs = {"aw": None, "w": None, "beats": []}
        w_watch = cocotb.start_soon(self._watch_fill_beat(obs))
        try:
            wevs, revs = await skewed_burst(drv, writes, [read], skew)
            self._fb2b_require(
                variant, skew, [*wevs, *revs], ("W1 B", "W2 B")[: len(wevs)] + ("SEP_CTRL read R",)
            )
            await ClockCycles(cocotb.top.clk_i, 2)
        finally:
            w_watch.kill()
        beats = obs["beats"]
        want_beats = [_wr_beat(a) for a in writes]
        aws, ars, bs, rs = rec.aw[aw0:], rec.ar[ar0:], rec.b[b0:], rec.r[r0:]
        n = len(writes)
        valid = (
            len(aws) == n
            and len(ars) == 1
            and len(bs) == n
            and len(rs) == 1
            and beats == want_beats
        )
        rdata = int.from_bytes(bytes(revs[0].data.data[:4]), "little")
        wresp = [worst_resp(getattr(ev.data, "resp", None)) for ev in wevs]
        rresp = worst_resp(getattr(revs[0].data, "resp", None))
        self._fb2b_resps(variant, skew, wresp, rresp)
        allowed = [pre, _spread(cfg.fb2b_x, _CTRL_RESP_BITS)]
        if w2:
            # 0: a register block that ignores strobes writes the whole strb0_off beat.
            allowed.append(0 if variant == "strb0_off" else _spread(cfg.fb2b_y, _CTRL_RESP_BITS))
        if rdata & ~(1 << KM_CTRL_FLUSH) not in allowed:
            raise AssertionError(
                f"CHK-KMBOX-FLUSH-B2B FAIL: {variant} skew {skew}: SEP_CTRL read 0x{rdata:08x} "
                f"beside the pair, allowed {[hex(v) for v in allowed]} with FLUSH masked"
            )
        return {
            "skew": skew,
            "valid": valid,
            "hit": rdata == pre,
            "rdata": rdata,
            "w": [(f"0x{s:02x}", f"0x{d:016x}") for s, d in beats],
            "w_want": [(f"0x{s:02x}", f"0x{d:016x}") for s, d in want_beats],
            "gap": bs[1][0] - bs[0][0] if valid and w2 else -1,
            "b1_lat": bs[0][0] - aws[0][0] if valid else -1,
            "ar_off": ars[0][0] - aws[0][0] if valid else None,
            "ar_r": rs[0][0] - ars[0][0] if valid else None,
            "wresp": wresp,
            "rresp": rresp,
        }

    async def _fb2b_aim(self, cfg: SepKmMboxProtoCfg, drv, rec) -> tuple[int, int, int]:
        """Find the largest skew at which the SEP_CTRL read still returns pre.

        The read and the W1 path latencies do not depend on the seed or on W2, so
        one search with the strb0_on pair serves both variants. Returns (last
        skew that returns pre, first skew that does not, W1 AW-to-B clocks when W1
        is served in the clock it arrives).
        """
        await self.mb.write_ctrl(_spread(cfg.fb2b_pre, _CTRL_RESP_BITS))
        await ClockCycles(cocotb.top.clk_i, 2)
        aw0, b0 = len(rec.aw), len(rec.b)
        wevs, _ = await skewed_burst(drv, self._fb2b_pair(cfg, "strb0_on", flush=False)[:1], [], 0)
        self._fb2b_require("latency", 0, wevs, ("W1 B",))
        self._fb2b_resps(
            "latency", 0, [worst_resp(getattr(ev.data, "resp", None)) for ev in wevs], None
        )
        await ClockCycles(cocotb.top.clk_i, 2)
        if len(rec.aw) - aw0 != 1 or len(rec.b) - b0 != 1:
            raise AssertionError(
                "CTRL-MISSING KMBOX-FLUSH-B2B-AIM: the latency write shows "
                f"{len(rec.aw) - aw0} AW and {len(rec.b) - b0} B handshakes on s_axi, want 1 each"
            )
        lat = rec.b[-1][0] - rec.aw[-1][0]
        lo, hi = -(lat + _FB2B_SKEW_MARGIN), lat + _FB2B_SKEW_MARGIN
        span = (lo, hi)

        async def attempt(skew: int) -> dict:
            return await self._fb2b_try(cfg, "strb0_on", drv, rec, skew)

        log = [await attempt(lo), await attempt(hi)]
        ok = all(r["valid"] for r in log) and log[0]["hit"] and not log[1]["hit"]
        while ok and hi - lo > 1:
            mid = (lo + hi) // 2
            r = await attempt(mid)
            log.append(r)
            ok = r["valid"]
            if r["hit"]:
                lo = mid
            else:
                hi = mid
        tries = [
            f"s{r['skew']}:h{int(r['hit'])}:g{r['gap']}:l{r['b1_lat']}:o{r['ar_off']}:r{r['ar_r']}"
            + ("" if r["valid"] else f":w{r['w']}(want {r['w_want']})")
            for r in log
        ]
        self.logger.info(
            "INFO-KMBOX-FLUSH-B2B-SEARCH: b_latency=%d searched=[%d,%d] tries=%s",
            lat,
            span[0],
            span[1],
            tries,
        )
        if not ok or hi - lo != 1:
            raise AssertionError(
                f"CTRL-MISSING KMBOX-FLUSH-B2B-AIM: no skew bracket in {list(span)}: valid "
                f"bracket={ok} last_read_first={lo} first_read_after={hi}; tries={tries}"
            )
        return lo, hi, lat

    async def _chk_flush_b2b(self, cfg: SepKmMboxProtoCfg) -> None:
        """CHK-KMBOX-FLUSH-B2B: a SEP_CTRL write served in the clock after a flush write.

        A SEP_CTRL read aimed at the clock in which W1 reaches the register block is
        served first, so W1 waits one clock and W2 arrives in time to be served in
        the clock right after W1, while FLUSH still holds the value W1 wrote.
        """
        neg = cocotb.plusargs.get(_NEG_FLUSH_B2B)
        if neg is not None:
            if neg not in _NEG_FLUSH_B2B_MODES:
                raise ValueError(
                    f"+{_NEG_FLUSH_B2B}={neg}: expected one of {', '.join(_NEG_FLUSH_B2B_MODES)}"
                )
            self.logger.info(
                "INFO-NEG-CONTROL seed=%d plusarg=%s=%s chk=CHK-KMBOX-FLUSH-B2B: the aimed W1 "
                "of each variant writes FLUSH=0, so the queued inbound words stay",
                cfg.seed,
                _NEG_FLUSH_B2B,
                neg,
            )
        await self._expect_status("CHK-KMBOX-FLUSH-B2B FAIL: setup", inbound_depth=0)
        drv = self.env.axi_agent.driver.axi.driver
        watch = AbrBusWatch(("s_axi",))
        rec = watch.rec["s_axi"]
        watch.start()
        try:
            lo, hi, lat = await self._fb2b_aim(cfg, drv, rec)
            for variant in _FB2B_VARIANTS:
                await self._flush_b2b_variant(
                    cfg, variant, drv, rec, (lo, hi, lat), neg is not None
                )
        finally:
            watch.stop()
        await self.mb.write_ctrl(0)

    async def _flush_b2b_variant(
        self, cfg: SepKmMboxProtoCfg, variant: str, drv, rec, aim_at: tuple, neg: bool
    ) -> None:
        """Contrast at the first skew that does not return pre (W1 and the read, no
        W2), then the aimed run with the pair at the last skew that does.

        The contrast has no W2 because the burst splitter of the KM path does not look
        up a B counter in a clock in which it allocates an AW counter
        (``axi_burst_splitter_gran.sv:251-255``, ``:517-527``; ``cc_id_queue.sv:220-262``
        with ``FullBW`` 0): a W2 AW taken in the clock W1's B shows would delay W1's B
        by one clock. Expected at the contrast: W1 AW-to-B = ``lat``, AR one clock
        later than at the aimed skew. Expected at the aimed skew: W1 AW-to-B =
        ``lat`` + 1 (W1 served one clock late behind the read), the same read AR-to-R
        as at the contrast, and a W1-to-W2 B gap of 1.
        """
        lo, hi, lat = aim_at
        contrast = await self._fb2b_try(cfg, variant, drv, rec, hi, w2=False)
        fill = cfg.fb2b_fill[variant]
        aim = await self._fb2b_try(cfg, variant, drv, rec, lo, fill=fill, flush=not neg)
        hit = (
            aim["valid"]
            and contrast["valid"]
            and aim["hit"]
            and not contrast["hit"]
            and contrast["ar_off"] == aim["ar_off"] + 1
            and aim["b1_lat"] == lat + 1
            and contrast["b1_lat"] == lat
            and aim["ar_r"] == contrast["ar_r"]
            and aim["gap"] == 1
        )
        rows = {
            k: f"read_first={r['hit']} ar_off={r['ar_off']} w1_lat={r['b1_lat']} "
            f"ar_r={r['ar_r']} b_gap={r['gap']} valid={r['valid']} "
            f"w_beats={r['w']} (want {r['w_want']})"
            for k, r in (("aim", aim), ("contrast", contrast))
        }
        if not hit:
            raise AssertionError(
                f"CTRL-MISSING KMBOX-FLUSH-B2B-AIM: {variant}: unaimed W1 latency {lat}; at skew "
                f"{lo} {rows['aim']} (want read_first, w1_lat {lat + 1}, b_gap 1); at skew {hi} "
                f"without W2 {rows['contrast']} (want not read_first, ar_off +1, w1_lat {lat}, "
                "same ar_r)"
            )
        self.logger.info(
            "CTRL-KMBOX-FLUSH-B2B-AIM PASS: %s: the SEP_CTRL read issued %d clocks after W1 "
            "returns the pre value 0x%08x (served before W1); without W2 at %d it returns "
            "0x%08x (served after W1), its AR one clock later; W1 AW-to-B %d clocks at %d and "
            "%d at %d (unaimed %d); read AR-to-R %d clocks at both; W1/W2 B handshakes on "
            "s_axi %d clock apart at %d, so W2 was served in the clock after W1%s; W beats "
            "(WSTRB, WDATA) sampled on s_axi at %d: %s",
            variant,
            lo,
            aim["rdata"],
            hi,
            contrast["rdata"],
            aim["b1_lat"],
            lo,
            contrast["b1_lat"],
            hi,
            lat,
            aim["ar_r"],
            aim["gap"],
            lo,
            " (aimed W1 FLUSH=0 under the negative control)"
            if neg
            else ", while FLUSH held W1's 1",
            lo,
            aim["w"],
        )

        x = _spread(cfg.fb2b_x, _CTRL_RESP_BITS)
        for _ in range(_FB2B_POLL):
            ctrl = await self.mb.read_ctrl()
            if (ctrl & (1 << KM_CTRL_FLUSH)) == 0:
                break
        else:
            raise AssertionError(
                f"CHK-KMBOX-FLUSH-B2B FAIL: {variant}: SEP_CTRL.FLUSH still 1 after "
                f"{_FB2B_POLL} reads (0x{ctrl:08x})"
            )
        if variant == "strb0_on":
            allowed = (_spread(cfg.fb2b_y, _CTRL_RESP_BITS),)
        elif aim["wresp"][1] == RESP_SLVERR:
            allowed = (x,)
        else:
            # Strobes used: byte 0 keeps x. Strobes ignored: the full beat is written,
            # and the master drives 0 on every lane of W2.
            allowed = (x, 0)
        assert ctrl in allowed, (
            f"CHK-KMBOX-FLUSH-B2B FAIL: {variant}: SEP_CTRL 0x{ctrl:08x} after the pair, "
            f"allowed {[hex(v) for v in allowed]}"
        )
        await self._expect_status("CHK-KMBOX-FLUSH-B2B FAIL: after the pair", inbound_depth=0)
        await self._expect_irq("CHK-KMBOX-FLUSH-B2B FAIL: after the pair", inbound_depth=0)
        self.logger.info(
            "CHK-KMBOX-FLUSH-B2B PASS: %s: %d queued inbound words; W1 SEP_CTRL=0x%08x "
            "(FLUSH=1) then W2 %s in the next clock: resp=%s, read resp=%d; FLUSH reads 0, "
            "SEP_CTRL=0x%08x (allowed %s), STATUS and IRQ_STATUS at the empty golden",
            variant,
            len(fill),
            x | (1 << KM_CTRL_FLUSH),
            ("byte 1 = 0x00" if variant == "strb0_off" else "full word")
            + f" (sampled WSTRB {aim['w'][1][0]})",
            aim["wresp"],
            aim["rresp"],
            ctrl,
            [hex(v) for v in allowed],
        )
