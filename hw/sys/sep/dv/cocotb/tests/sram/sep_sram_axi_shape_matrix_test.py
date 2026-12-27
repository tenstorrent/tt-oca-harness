# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP SRAM burst shapes, outstanding depth, refused burst types and a cold reset in flight.

The 256 KiB scratch SRAM at 0x1000_0000 serves INCR bursts of every length and
single-beat bursts of every type (``hw/sys/sep/doc/fabric.adoc``, Top Level
AXI4). A multi-beat FIXED or WRAP burst from the inbound master is refused: the
write ends with SLVERR and leaves SRAM unchanged, and every read beat returns
SLVERR (``hw/sys/sep/doc/fabric.adoc``, lines 62-65). A cold reset that lands
with an SRAM access outstanding leaves the interface usable: the SRAM interface
is reset by ``sep_reset_n``, which follows ``rst_ni``
(``hw/sys/sep/doc/reset_controller.adoc``, SEP Reset Controller).

Run mode: RAND-REP, no_cpu on ``lsu_stub_all_live`` with ``+skip_fuse_sense``
and ``ext_boot_seq_done_i`` at 1, so ``rst_ni`` is the only open term of the
reset-in-flight leg. Masters: the CPU-LSU master on ``s_axi`` and the inbound
master on ``m_axi``. The multi-beat bursts come from the inbound master, except
one long INCR burst of the CPU-LSU attribute leg. The
byte model holds only written bytes, and every read covers written bytes only
(Verilator is two-state).

Checkers:
  CHK-SRAM-OUTSTANDING  INCR bursts of lengths 1, 2, 7 and 16 in one 4 KiB page,
                        reads and writes interleaved with 1 to 4 outstanding:
                        every read beat returns the byte-model bytes of its
                        address with the ID of its request, every B beat
                        carries the ID of its write, and the peak count of
                        outstanding requests on ``m_axi`` equals the drawn
                        depth (``m_axi`` channel monitor).
  CHK-SRAM-REFUSE       FIXED bursts of lengths 2, 3, 8 and 16 and WRAP bursts of
                        lengths 2, 8 and 16 from the inbound master: the write
                        ends SLVERR and the words read back unchanged, and the
                        read of the same shape returns SLVERR on each of its
                        beats. Control: an INCR burst and a single-beat FIXED
                        burst with the same ID write and read back first.
  CHK-SRAM-SINGLE       a single-beat FIXED burst and a single-beat WRAP burst
                        (AxLEN = 0, error injection) on both masters answer OKAY,
                        the data lands, and the AW and AR handshakes carry the
                        drawn AxBURST and AxLEN = 0.
  CHK-SRAM-OTF          a CPU-LSU read and write each take ``rst_ni`` at a drawn
                        offset inside the response window; after the release a
                        write reads back with OKAY and no beat with the
                        abandoned ID appears on ``s_axi``.
  CHK-SRAM-OTF-REPLAY   the PR-SRAM request tap shows no request at the
                        abandoned address between the reset and the post-reset
                        write; the post-reset write shows on the tap, and a
                        response after the readback request carries the
                        post-reset value as read data.
  CHK-SRAM-OTF-REFUSE   per path (read, write) a refused 16-beat FIXED or WRAP
                        inbound burst takes ``rst_ni`` after ``m_axi`` data beat
                        k, drawn from 1 to 3 for the read and from 13 to 15 for
                        the write, while the burst error slave holds the burst
                        (CTRL-SRAM-OTF-REFUSE); after the release
                        and a new filter programming, a refused write and a
                        refused read of the same type and length N with another
                        ID answer as CHK-SRAM-REFUSE grades them: one B beat with
                        SLVERR and the words read back unchanged, then N R beats,
                        each SLVERR, RLAST on beat N only. The master drops the
                        abandoned burst, and no R or B beat with an ID the bench
                        did not issue after the reset appears on ``m_axi``
                        (``hw/sys/sep/doc/fabric.adoc``,
                        lines 62-65). With ``rst_ni`` still low and the SRAM
                        interface in reset, before the SRAM reset zeroing
                        (``hw/sys/sep/doc/reset_controller.adoc``), every word
                        the burst covers holds its background codeword in the
                        macro array, so the abandoned write landed no byte.
  CHK-SRAM-STRB         over a word written in full, one single-beat 8-byte
                        inbound write for each WSTRB 0x00 to 0x0F in a seeded
                        order, and one with a drawn 8-bit sparse strobe: the
                        write answers OKAY, and the word read back holds the
                        new data in each strobed lane and the stored word in
                        every other lane, so strobe 0x00 changes nothing (AMBA
                        AXI write strobes, through ``hw/sys/sep/doc/fabric.adoc``,
                        AXI4 crossbar and SRAM target). Then, in a second loop,
                        one such leg for each of the 214 non-contiguous strobes
                        from 0x10 to 0xFF, in a seeded order. Every leg of a loop
                        runs, and the leaf then fails once, naming each failing
                        leg.
  CHK-SRAM-EXCL-NOSTRB  over a word written in full, one single-beat 8-byte
                        inbound write with AWLOCK = 1 (exclusive), no exclusive
                        read before it, and WSTRB 0x00: the write answers OKAY
                        and the word reads back unchanged. An exclusive write
                        that no matching exclusive read has armed fails, and a
                        failed exclusive write answers OKAY (AMBA AXI, IHI 0022,
                        A7.2 exclusive accesses).
  CHK-SRAM-EXCL-FULL    the same with WSTRB 0xFF: the write answers OKAY (IHI
                        0022, A7.2). Whether the word then holds the new data
                        depends on an exclusive monitor no SEP document
                        specifies; the readback is logged
                        (INFO-SRAM-EXCL-FULL-DATA), not graded.
  CHK-SRAM-EXCL-BURST   over 2 to 16 words written in full, one inbound INCR
                        write of 8-byte beats with AWLOCK = 1 and no exclusive
                        read before it, in two legs. ``mixed``: one drawn beat
                        before the last has WSTRB 0xFF and every other beat
                        0x00. ``empty``: every beat has WSTRB 0x00. Each write
                        answers one OKAY B beat, and every word of a WSTRB 0x00
                        beat reads back unchanged (IHI 0022, A7.2, and write
                        strobes). The word of the 0xFF beat holds its stored or
                        its new value, as for CHK-SRAM-EXCL-FULL.
  CHK-SRAM-STREAM       a seeded stream of 4096 single-beat accesses: per master
                        1024 writes and 1024 8-byte reads, in a shuffled order,
                        to words over the full SRAM. A write to a word the byte
                        model does not hold in full writes all 8 bytes; a write
                        to a held word is, on the inbound master, an 8-byte beat
                        with a drawn non-zero WSTRB and, on the CPU-LSU master, a
                        drawn size of 1, 2, 4 or 8 bytes at an aligned offset.
                        Every access answers OKAY, the strobed beat carries its
                        drawn strobe, and every read returns the byte-model word.
                        A read targets only a word the model holds in full. After
                        the stream, every word the stream wrote is read again on
                        a drawn master and compared with the model.
  CHK-SRAM-XOUT         the inbound master (INCR bursts of 2 to 16 8-byte beats)
                        and the CPU-LSU master (single-beat 8-byte accesses) each
                        issue 3 to 5 reads and writes to disjoint words without
                        waiting; on each master at least two reads share one ID.
                        Every response is OKAY and every read returns the
                        byte-model bytes of its own request. On each port the R
                        and B beats carry only the IDs issued on that port, in
                        the issued count per ID; the R beats of one ID end each
                        burst in issue order (RLAST pattern); the k-th B beat of
                        an ID follows the k-th AW and the last W beat of that
                        write. Each written word then reads back on both masters
                        (AMBA AXI, IHI 0022, transaction identifiers and ordering;
                        ``hw/sys/sep/doc/fabric.adoc``, SRAM target).
  CHK-SRAM-BHOLD        on the CPU-LSU master and then on the inbound master,
                        single-beat writes of 1, 2, 4 or 8 bytes, each to its own
                        word written in full before, are issued on several IDs
                        with BREADY held low until a response waits at the SRAM
                        target (CTRL-SRAM-BHOLD). After the release each write has
                        exactly one B beat, with its ID and OKAY. The bench takes
                        no B beat before the release, so this step does not claim
                        that a B beat follows its AW and W beats; CHK-SRAM-XOUT
                        grades that order without a hold.
                        Each word then reads back on both masters with the new
                        bytes and its other bytes unchanged, and no further B
                        beat has arrived (AMBA AXI, IHI 0022, transaction
                        identifiers and ordering, and write strobes;
                        ``hw/sys/sep/doc/fabric.adoc``, SRAM target). Two OKAY B
                        beats of one ID look the same, so an exchange of the two
                        is not visible.
  CHK-SRAM-FLIP         one drawn data bit of a written word flipped in the SRAM
                        macro array: an 8-byte inbound read of the word answers
                        OKAY and returns the written word, ``sram_ecc_ce`` of
                        ``sep_ras_probe_o`` rises once and ``sram_ecc_ue`` does
                        not, and after the read the macro array holds the
                        written word with its check bits again (SECDED with
                        write-back: ``doc/integrator/src/smu-sep.adoc``, lines
                        111-115; ``hw/ip/memory_interface/README.adoc``, ECC).
                        The read data of the PR-SRAM tap and the PR-SRAM-MACRO
                        requests of the read are logged.
  CHK-SRAM-LSU-BURST    one CPU-LSU INCR write of 193 to 256 8-byte beats
                        (AxLEN 192 to 255) in a 2 KiB-aligned block, then an INCR
                        read of the same burst: the write answers one OKAY B
                        beat, every R beat answers OKAY with RLAST on the last
                        beat only, and the read returns the written data (the
                        SRAM target serves INCR bursts of every length,
                        ``hw/sys/sep/doc/fabric.adoc``, SRAM target).
  CHK-SRAM-LSU-EXCL     one CPU-LSU exclusive read (ARLOCK = 1) of a word written
                        in full, then an exclusive write (AWLOCK = 1) of new
                        data with the same ID and no other access to the word
                        between them: the read returns the stored word, the read
                        and the write answer the same code, OKAY or EXOKAY, and
                        the word reads back as the new data. A slave without
                        exclusive support answers OKAY and the write lands; with
                        an exclusive monitor this pair succeeds, answers EXOKAY
                        and the write lands (AMBA AXI, IHI 0022, A7.2 exclusive
                        accesses).
Controls (not counted): CTRL-SRAM-FILTER (inbound filter entry readback),
CTRL-SRAM-REACH (both masters write and read back the first and last word, each
of the 15 word-address bits and 128 drawn words), CTRL-SRAM-OTF-REFUSE (before
the ``rst_ni`` fall the ``m_axi`` monitor shows the request handshake, at least
one and fewer than N data beats of the abandoned burst, and no RLAST or B beat
of it, and the burst error slave ``u_dut.u_sep.u_sram_burst_err_slv`` holds the
burst: for the write an accepted AW waits for its WLAST (``w_fifo_empty`` = 0),
for the read an accepted AR waits or its R burst has beats left to send
(``r_fifo_empty`` = 0 or ``r_busy_q`` = 1); a monitor-only read on the falling
edge of the fall, logged with ``r_current_beat``; else the leaf fails),
CTRL-SRAM-STRB-PRE (the
CPU-LSU master reads back the full write of a strobe leg) and CTRL-SRAM-STRB
(the W handshake on ``m_axi`` carries the strobe of the leg and the written
data, and one B beat with the ID of the write follows). CTRL-SRAM-EXCL: the AW
handshake of an exclusive leg on ``m_axi`` carries AWLOCK = 1 and the address of
the leg, the W handshake carries its strobe and data, and one B beat with the ID
of the write follows. CTRL-SRAM-EXCL-BURST: the same for a burst leg, with
AWLEN = beats - 1 and the strobe and data of each W beat in order.
CTRL-SRAM-XOUT: on at
least one ``clk_i`` cycle a request of each master is outstanding (from its
request handshake to its last R or B beat, on the ``s_axi`` and ``m_axi``
channel monitors), and on each port two requests with one ID are outstanding
together, so the same-ID order grade compares requests in flight at once.
CTRL-SRAM-BHOLD: with the hold at rest, the other master issues a read of a
stored SRAM word that no held write touches. That read is accepted at its port
but gets no R beat, and the PR-SRAM tap shows no new SRAM request, for
``BHOLD_READ_MARGIN`` times the clocks the same read took before the hold. The two
masters share only the path into the SRAM, so the held responses block the SRAM
target itself. No B beat of the held master is taken, its BVALID waits with
BREADY low, and after the release the read returns OKAY and the stored word. A
DUT whose SRAM target still takes the read fails this control: the stimulus did
not reach the state, and the leaf prints no PASS for it.
CTRL-SRAM-LSU-ATTR: the AW and AR handshakes of the CPU-LSU burst on ``s_axi``
carry AxLEN = beats - 1 and the drawn AxQOS of each, and the W handshakes carry
the drawn WUSER of each beat. CTRL-SRAM-LSU-EXCL: the AR and AW handshakes of
the exclusive pair on ``s_axi`` carry ARLOCK = 1 and AWLOCK = 1.
CTRL-SRAM-FLIP: the macro array holds the written word with its check bits
(``sram_ecc_word``) before the flip and that 72-bit word with the drawn bit
flipped after it.

Logged, not graded: no specification or RDL states the result.
  INFO-SRAM-XOUT-DEPTH  the peak count of outstanding requests on each port and on
                 both ports together during CHK-SRAM-XOUT, the overlap clocks and
                 the IDs seen per port; no SEP document states an outstanding
                 limit or an ID-sharing rule.
  INFO-SRAM-LSU-QOS-USER the drawn AxQOS of the CPU-LSU burst and its WUSER[11:4]
                 values; no SEP document states a use of AxQOS or WUSER[11:4]
                 at the SRAM.
``ocah_axi_vip`` places a full strobe on an aligned 8-byte beat and does not
issue a sparse or zero strobe. The leaf drives ``m_axi_wstrb`` from the falling
edge after the VIP raises WVALID, so the DUT samples the drawn strobe on every
edge of that beat. The flip is a backdoor write of the 72-bit macro array word
(``u_sep_sram.gen_ram_inst[0].u_mem.mem``, public under Verilator).

Environment choices (logged): the per-access completion bound, the bound of the
waits on ``dbg_sep_reset_n_o``, and the quiet wait for a stale beat. The
response window W of a path counts the ``clk_i`` cycles from the edge that
transfers the request (AR, or the later of AW and W) to the edge that presents
the R or B beat; the reset falls half a cycle after edge ``o`` of that window,
with o = floor(``u_o`` * W).

The single-beat WRAP burst is an AXI4 length the bench checker of each master
rejects; the testlist passes ``+sep_axi_wrap_len1_inject``, with which that
checker reads such a request as a single-beat INCR burst and checks the rest
(``docs/SEP_TB_ARCH.adoc``, inject exceptions).

``ocah_axi_vip`` places the write beats of a burst on incrementing byte lanes.
That is the AXI4 lane rule for an INCR burst and for a WRAP burst whose window is
8 bytes or more, and not for a narrow FIXED burst or a WRAP window under 8
bytes. The refused write bursts therefore draw their size from the legal set of
their shape (FIXED: 8 bytes; WRAP of 2 beats: 4 or 8 bytes); the refused read
bursts draw from all four sizes. ``PR-SRAM`` carries the byte offset of the
request from the SRAM base ``SEP_SRAM_MEM_BASE_ADDR`` (``docs/SEP_TB_ARCH.adoc``,
PR-SRAM entry); the leaf compares it at 8-byte word granularity.

The graded window (owner code of this test) is open around the outstanding
bursts, the refused bursts, the single-beat bursts, the strobe legs of the first
loop and each reset in flight on the CPU-LSU master. The filter setup, the reach
control, the refusal controls, the stream, the two-master outstanding step, the
held-response step, the strobe legs of the second loop, the exclusive legs, the CPU-LSU attribute
leg, the open-value leg, the W measurement and each
reset in flight on a refused inbound burst run with the window closed. After
CHK-SRAM-STRB passes for a WSTRB 0x00 to 0x0F leg, the leaf writes that value
to the pass label of ``sep_sram_access_cg.cp_sram_wstrb``
(``set_sram_access_pass``).

Negative controls of the held-response step (scratch runs only, never in a
testlist), on both masters: ``+sep_neg_sram_bhold=dup`` issues the first write
twice and ``+sep_neg_sram_bhold=data`` inverts the data of the first write on the
bus, so CHK-SRAM-BHOLD must FAIL; ``+sep_neg_sram_bhold=nohold`` leaves BREADY
free, so CTRL-SRAM-BHOLD must FAIL.
"""

from __future__ import annotations

import dataclasses
from collections import Counter
from itertools import zip_longest

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, with_timeout
from env.sep_axi_chan_mon import SepAxiChanMon, SepAxiReadyHold
from env.sep_bit_watch import SepBitWatch
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_open_value_leg_pass,
    set_sram_access_pass,
)
from env.sep_field_compare import field_compare
from env.sep_mem_backdoor import sram_array, sram_ecc_word
from env.sep_ras_map import check_tap_width, ras_bit
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from sep_reg_meta import INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0, sym
from seq_lib.sep_fabric_csr_bank_seq import (
    F_ALLOW_BURST,
    F_ALLOW_NS,
    F_ENTRY_ENABLED,
    F_READ_ALLOWED,
    F_WRITE_ALLOWED,
)
from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter, SepInboundFilterCfg
from seq_lib.sep_sram_inbound_burst_seq import SepSramByteModel

TEST = "sep_sram_axi_shape_matrix_test"

SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
SRAM_LAST = SRAM_BASE + SRAM_SIZE - 1
WORD = 8
N_WORDS = SRAM_SIZE // WORD
WORD_BITS = N_WORDS.bit_length() - 1  # 15 word-address bits
PAGE = 0x1000
SLOT = 0x200
SIZES = (1, 2, 4, 8)
SIZE_ENC = {1: 0, 2: 1, 4: 2, 8: 3}
FIXED, INCR, WRAP = 0, 1, 2
BURST_NAME = {FIXED: "FIXED", INCR: "INCR", WRAP: "WRAP"}
OKAY, EXOKAY, SLVERR = 0, 1, 2
RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
M64 = (1 << 64) - 1

# AxPROT of every inbound access: bit 1 set (non-secure). The filter entry sets
# allow_ns = 1 to match it (hw/ip/axi_filter/doc/index.adoc, Match).
PROT_INBOUND = 0b010
FILTER_ENTRY = 0
INCR_LENS = (1, 2, 7, 16)
FIXED_LENS = (2, 3, 8, 16)
WRAP_LENS = (2, 8, 16)
N_REACH_DRAWN = 128
# s_axi carries a 3-bit ID and m_axi a 6-bit ID (tb/sep_tb_signal_list.svh).
S_IDS = range(1, 8)
M_IDS = range(1, 64)
MASTERS = ("cpu_lsu", "inbound")

# Environment choices (logged).
ACCESS_NS = 50_000  # completion bound of one access
RESET_BOUND = 2_000  # clk_i cycles for dbg_sep_reset_n_o to follow rst_ni
FOLLOW_BOUND = 2_000  # clk_i cycles for a request handshake or a response
QUIET_CYCLES = 256  # quiet wait for a stale beat after the post-reset readback
SETTLE_CYCLES = 8  # idle clocks between bursts of one phase
# Seed salts of the strobe and flip legs, so the draws above keep their seed mapping.
LEG_SALT = 0x5A5 << 48
WALK_SALT = 0x5A6 << 48
# Every WSTRB value of the low four lanes of the 8-byte inbound beat.
WALK_STRBS = range(16)
# Seed salts of the second strobe loop, the stream and the two-master step.
SPARSE_WALK_SALT = 0x5A7 << 48
STREAM_SALT = 0x5A8 << 48
XOUT_SALT = 0x5A9 << 48
EXCL_SALT = 0x5AA << 48
LSU_SALT = 0x5AB << 48
EXCL_BURST_SALT = 0x5AC << 48
BHOLD_SALT = 0x5AD << 48
# Exclusive bursts of 8-byte beats: a power-of-two total of at most 128 bytes,
# aligned to that total (IHI 0022, A7.2 exclusive access restrictions).
EXCL_BURST_BEATS = (2, 4, 8, 16)
EXCL_BURST_BLOCK = 128
# CPU-LSU attribute leg: INCR burst length range (AxLEN 192 to 255, so AxLEN
# bits 7 and 6 are both 1), and the SEP source ID in AxUSER/WUSER[3:0] (the low
# nibble every CPU-LSU access carries, hw/sys/sep/doc/cpu.adoc).
LSU_BEATS = (193, 256)
LSU_BLOCK = 256 * WORD
LSU_SRC_ID = 0xF
# Every non-contiguous strobe with a lane above 3 set: the 240 values 0x10-0xFF
# less the 26 contiguous runs that reach lane 4 or above.
N_SPARSE_WALK = 214
# Stream quotas per master: 8-byte reads, full writes of a word not held in
# full, and writes over a held word (strobed on inbound, narrow on CPU-LSU).
STREAM_READS = 1024
STREAM_NEW_WRITES = 512
STREAM_HELD_WRITES = 512
# Two-master outstanding step: requests per master, and inbound burst lengths.
XOUT_REQS = (3, 5)
XOUT_BEATS = (2, 16)
# Inbound IDs of the step lie above the 3-bit s_axi ID range.
XOUT_M_IDS = range(8, 64)
# Held-response step: per master (IDs, writes per ID). The writes go out in rounds
# that use each ID once. The counts are a stimulus choice; CTRL-SRAM-BHOLD shows
# whether they are enough.
BHOLD = {"cpu_lsu": (3, 3), "inbound": (4, 4)}
# The hold ends once no handshake and no SRAM access has occurred for this many
# clocks after the first completed SRAM write.
BHOLD_QUIET = 16
# The read of the other master is watched for this many times its unheld duration.
BHOLD_READ_MARGIN = 4
NEG_BHOLD = "sep_neg_sram_bhold"
# Reset in flight on a refused inbound burst: the burst length and, per path,
# the range of the m_axi data beat k after which rst_ni falls. The burst error
# slave sends R beats back to back, and the R path back to m_axi takes several
# clocks, so the reset lands early in the R stream to find beats not yet sent.
# The error slave takes W beats only after their AW, so the reset lands late in
# the W stream, before WLAST leaves m_axi. CTRL-SRAM-OTF-REFUSE reads the error
# slave state at the fall and fails when it does not hold the burst.
OTF_REFUSE_BEATS = 16
OTF_REFUSE_K = {"RD": (1, 3), "WR": (OTF_REFUSE_BEATS - 3, OTF_REFUSE_BEATS - 1)}
REQUIRED_EVIDENCE = (
    "CHK-SRAM-OUTSTANDING",
    "CHK-SRAM-REFUSE",
    "CHK-SRAM-SINGLE",
    "CHK-SRAM-OTF",
    "CHK-SRAM-OTF-REPLAY",
    "CHK-SRAM-OTF-REFUSE",
    "CHK-SRAM-STRB",
    "CHK-SRAM-EXCL-NOSTRB",
    "CHK-SRAM-EXCL-FULL",
    "CHK-SRAM-EXCL-BURST",
    "CHK-SRAM-STREAM",
    "CHK-SRAM-XOUT",
    "CHK-SRAM-BHOLD",
    "CHK-SRAM-FLIP",
    "CHK-SRAM-LSU-BURST",
    "CHK-SRAM-LSU-EXCL",
)

PROG_FIELDS = (
    F_ENTRY_ENABLED
    | F_READ_ALLOWED
    | F_WRITE_ALLOWED
    | F_ALLOW_BURST
    | F_ALLOW_NS
    | INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.field_mask("FILTER_CONFIG", "src_id")
)


def _w(v: int) -> str:
    s = f"{v & M64:016x}"
    return f"0x{s[:8]}_{s[8:]}"


def beat_addrs(burst: int, start: int, beats: int, size: int) -> list[int]:
    """AXI4 beat addresses of an aligned burst (IHI 0022, A3.4.1)."""
    if burst == FIXED:
        return [start] * beats
    if burst == INCR:
        return [start + i * size for i in range(beats)]
    span = beats * size
    lo = start - start % span
    return [lo + (start - lo + i * size) % span for i in range(beats)]


def contiguous(strb: int) -> bool:
    """True when the set bits of a nonzero strobe form one run."""
    run = strb >> ((strb & -strb).bit_length() - 1)
    return run & (run + 1) == 0


SPARSE_WALK_STRBS = [s for s in range(0x10, 0x100) if not contiguous(s)]
assert len(SPARSE_WALK_STRBS) == N_SPARSE_WALK, "non-contiguous strobe set 0x10-0xFF"


def words_of(addrs: list[int], size: int) -> list[int]:
    """The 8-byte words the bytes of the beats fall in, in first-touch order."""
    out: list[int] = []
    for a in addrs:
        for b in range(a, a + size):
            w = b - b % WORD
            if w not in out:
                out.append(w)
    return out


class _Burst:
    """One drawn burst of the outstanding or refusal steps."""

    def __init__(
        self, tag: str, op: str, burst: int, addr: int, beats: int, size: int, axi_id: int
    ):
        self.tag = tag
        self.op = op
        self.burst = burst
        self.addr = addr
        self.beats = beats
        self.size = size
        self.axi_id = axi_id
        self.data = b""

    @property
    def nbytes(self) -> int:
        return self.beats * self.size

    def fmt(self) -> str:
        return (
            f"{self.tag}:{self.op}/{BURST_NAME[self.burst]}/len={self.beats}/size={self.size}"
            f"/id={self.axi_id}/@0x{self.addr:08x}"
        )


class _Cfg:
    """Seed-drawn configuration of the leaf (single source of truth)."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.rng = rng
        used: set[int] = set()

        def uniq64() -> int:
            while True:
                v = rng.getrandbits(64)
                if v not in used and v != 0:
                    used.add(v)
                    return v

        n_pages = SRAM_SIZE // PAGE

        # Reach control: first word, last word, each word-address bit, drawn words.
        fixed = [SRAM_BASE, SRAM_BASE + SRAM_SIZE - WORD]
        fixed += [SRAM_BASE + (WORD << k) for k in range(WORD_BITS)]
        self.reach: dict[str, list[tuple[int, int, int]]] = {}
        for m in MASTERS:
            pool = set(fixed)
            drawn: list[int] = []
            while len(drawn) < N_REACH_DRAWN:
                a = SRAM_BASE + rng.randrange(N_WORDS) * WORD
                if a not in pool:
                    pool.add(a)
                    drawn.append(a)
            addrs = fixed + drawn
            sizes = list(SIZES) + [rng.choice(SIZES) for _ in range(len(addrs) - len(SIZES))]
            rng.shuffle(sizes)
            self.reach[m] = [(a, s, uniq64()) for a, s in zip(addrs, sizes)]

        # Outstanding depth: one page, eight 512-byte slots; phase A writes, phase B
        # reads of A interleaved with new writes, phase C reads of the B writes.
        self.depth = rng.randrange(1, 5)
        self.page_o = SRAM_BASE + rng.randrange(n_pages) * PAGE
        ids = rng.sample(list(M_IDS), 16)
        slots = list(range(8))
        rng.shuffle(slots)

        def incr(tag: str, op: str, beats: int, slot: int, axi_id: int) -> _Burst:
            size = rng.choice(SIZES)
            n = beats * size
            off = rng.randrange(0, (SLOT - n) // size + 1) * size
            b = _Burst(tag, op, INCR, self.page_o + slot * SLOT + off, beats, size, axi_id)
            if op == "W":
                b.data = bytes(rng.getrandbits(8) for _ in range(n))
            return b

        lens_a = list(INCR_LENS)
        rng.shuffle(lens_a)
        self.phase_a = [incr(f"A{i}", "W", n, slots[i], ids[i]) for i, n in enumerate(lens_a)]
        lens_b = list(INCR_LENS)
        rng.shuffle(lens_b)
        b_writes = [incr(f"B{i}", "W", n, slots[4 + i], ids[4 + i]) for i, n in enumerate(lens_b)]
        b_reads = [
            _Burst(f"R{a.tag}", "R", INCR, a.addr, a.beats, a.size, ids[8 + i])
            for i, a in enumerate(self.phase_a)
        ]
        self.phase_b = b_reads + b_writes
        rng.shuffle(self.phase_b)
        self.phase_c = [
            _Burst(f"R{w.tag}", "R", INCR, w.addr, w.beats, w.size, ids[12 + i])
            for i, w in enumerate(b_writes)
        ]

        # Refused bursts: one 512-byte slot each in a second page. The burst sits in
        # the low 256 bytes, the INCR control burst in the high 256 bytes.
        pages = [p for p in range(n_pages) if SRAM_BASE + p * PAGE != self.page_o]
        self.page_r = SRAM_BASE + rng.choice(pages) * PAGE
        cases = [(FIXED, n) for n in FIXED_LENS] + [(WRAP, n) for n in WRAP_LENS]
        rng.shuffle(cases)
        r_ids = rng.sample(list(M_IDS), len(cases))

        def refused_shape(slot: int, burst: int, beats: int) -> tuple[int, int, int]:
            """Start address, write size and read size of a refused burst in ``slot``."""
            if burst == FIXED:
                wsize = 8
                start = slot + rng.randrange(0, 256 // WORD) * WORD
            else:
                legal = [s for s in SIZES if s * beats >= WORD]
                wsize = rng.choice(legal)
                span = beats * wsize
                lo = slot + rng.randrange(0, (256 - 2 * span) // span + 1) * span
                start = lo + rng.randrange(beats) * wsize
            rsize = rng.choice(SIZES) if burst == FIXED else wsize
            return start, wsize, rsize

        self.refuse: list[dict] = []
        for i, (burst, beats) in enumerate(cases):
            slot = self.page_r + i * SLOT
            start, wsize, rsize = refused_shape(slot, burst, beats)
            b = _Burst(f"X{i}", "W", burst, start, beats, wsize, r_ids[i])
            words = words_of(beat_addrs(burst, start, beats, wsize), wsize)
            self.refuse.append(
                {
                    "b": b,
                    "rsize": rsize,
                    "ctrl": slot + 256,
                    "fixed": uniq64(),
                    "bg": [uniq64() for _ in words],
                    "incr": bytes(rng.getrandbits(8) for _ in range(beats * WORD)),
                }
            )

        # Single-beat FIXED and WRAP on each master.
        s_ids = rng.sample(list(S_IDS), 2)
        m_ids = rng.sample([i for i in M_IDS if i not in ids and i not in r_ids], 2)
        self.single: list[tuple[str, int, int, int, int]] = []
        for k, burst in enumerate((FIXED, WRAP)):
            for m in MASTERS:
                a = SRAM_BASE + rng.randrange(N_WORDS) * WORD
                axi_id = s_ids[k] if m == "cpu_lsu" else m_ids[k]
                self.single.append((m, burst, a, uniq64(), axi_id))

        # Reset in flight on the CPU-LSU master.
        self.paths = ["RD", "WR"]
        rng.shuffle(self.paths)
        self.otf: dict[str, dict[str, int]] = {}
        for p in ("RD", "WR"):
            a, a2 = (SRAM_BASE + w * WORD for w in rng.sample(range(N_WORDS), 2))
            abandon, post_w, post_r = rng.sample(list(S_IDS), 3)
            self.otf[p] = {
                "u": rng.getrandbits(32),
                "addr": a,
                "data": uniq64(),
                "id": abandon,
                "post_addr": a2,
                "post_data": uniq64(),
                "post_wid": post_w,
                "post_rid": post_r,
            }
        meas = rng.sample(range(N_WORDS), 1)[0]
        self.meas_addr = SRAM_BASE + meas * WORD
        self.meas_data = uniq64()
        self.meas_ids = rng.sample(list(S_IDS), 2)

        # Strobe legs on the inbound master, each over a word written in full: every
        # WSTRB 0x00-0x0F in a seeded order, then the drawn 8-bit sparse strobe.
        # Each new value differs from the stored one in every byte, so each lane
        # shows which value it holds.
        leg = SepSeededRng(seed ^ LEG_SALT)
        a_sparse, a_flip = (SRAM_BASE + w * WORD for w in leg.sample(range(N_WORDS), 2))
        sparse = [s for s in range(1, 0xFF) if not contiguous(s)]
        pres: set[int] = set()

        def strb_leg(rng: SepSeededRng, kind: str, strb: int, addr: int) -> dict:
            pre = 0
            while pre == 0 or pre in pres:
                pre = rng.getrandbits(64)
            pres.add(pre)
            diff = int.from_bytes(bytes(rng.randrange(1, 256) for _ in range(WORD)), "little")
            return {
                "kind": kind,
                "strb": strb,
                "addr": addr,
                "pre": pre,
                "data": pre ^ diff,
                "id": rng.choice(M_IDS),
                "lsu_id": rng.choice(S_IDS),
            }

        sparse_leg = strb_leg(leg, "sparse", leg.choice(sparse), a_sparse)
        self.flip = {
            "addr": a_flip,
            "value": leg.getrandbits(64),
            "bit": leg.randrange(64),
            "id": leg.choice(M_IDS),
        }
        walk = SepSeededRng(seed ^ WALK_SALT)
        masks = list(WALK_STRBS)
        walk.shuffle(masks)
        free = [w for w in range(N_WORDS) if SRAM_BASE + w * WORD not in (a_sparse, a_flip)]
        words = walk.sample(free, len(masks))
        self.strb_legs = [
            strb_leg(walk, "walk", m, SRAM_BASE + w * WORD) for m, w in zip(masks, words)
        ] + [sparse_leg]

        # Second strobe loop: every non-contiguous strobe 0x10-0xFF, own word each.
        sw = SepSeededRng(seed ^ SPARSE_WALK_SALT)
        sw_strbs = list(SPARSE_WALK_STRBS)
        sw.shuffle(sw_strbs)
        taken = {a_sparse, a_flip, *(x["addr"] for x in self.strb_legs)}
        sw_free = [w for w in range(N_WORDS) if SRAM_BASE + w * WORD not in taken]
        self.sparse_walk_legs = [
            strb_leg(sw, "sparse_walk", st, SRAM_BASE + w * WORD)
            for st, w in zip(sw_strbs, sw.sample(sw_free, len(sw_strbs)))
        ]

        # Two-master outstanding step: inbound bursts in one page, CPU-LSU words in
        # another, neither page used by the outstanding or refusal steps.
        xo = SepSeededRng(seed ^ XOUT_SALT)
        xo_used: set[int] = set()

        def xo_uniq64() -> int:
            while True:
                v = xo.getrandbits(64)
                if v not in xo_used and v != 0:
                    xo_used.add(v)
                    return v

        def xo_ops(ids: list[int]) -> list[tuple[str, int]]:
            """Op kinds and IDs: two reads share ids[0]; further reads draw
            ids[0] or ids[1], writes ids[2] or ids[3]."""
            n = xo.randrange(XOUT_REQS[0], XOUT_REQS[1] + 1)
            kinds = ["R", "R", "W"] + [xo.choice(("R", "W")) for _ in range(n - 3)]
            xo.shuffle(kinds)
            out, n_r = [], 0
            for k in kinds:
                if k == "R":
                    out.append((k, ids[0] if n_r < 2 else xo.choice(ids[:2])))
                    n_r += 1
                else:
                    out.append((k, xo.choice(ids[2:])))
            return out

        def payload(beats: int) -> bytes:
            return b"".join(xo_uniq64().to_bytes(WORD, "little") for _ in range(beats))

        xo_pages = [
            SRAM_BASE + p * PAGE
            for p in range(n_pages)
            if SRAM_BASE + p * PAGE not in (self.page_o, self.page_r)
        ]
        pg_si, pg_lsu = xo.sample(xo_pages, 2)
        si: list[tuple[str, _Burst, bytes]] = []
        for i, (k, axi_id) in enumerate(xo_ops(xo.sample(list(XOUT_M_IDS), 4))):
            beats = xo.randrange(XOUT_BEATS[0], XOUT_BEATS[1] + 1)
            off = xo.randrange(0, (SLOT - beats * WORD) // WORD + 1) * WORD
            b = _Burst(f"XS{i}", k, INCR, pg_si + i * SLOT + off, beats, WORD, axi_id)
            if k == "W":
                b.data = payload(beats)
            si.append(("inbound", b, payload(beats) if k == "R" else b""))
        lsu: list[tuple[str, _Burst, bytes]] = []
        lsu_ops = xo_ops(xo.sample(list(S_IDS), 4))
        lsu_words = xo.sample(range(PAGE // WORD), len(lsu_ops))
        for i, ((k, axi_id), w) in enumerate(zip(lsu_ops, lsu_words)):
            b = _Burst(f"XL{i}", k, INCR, pg_lsu + w * WORD, 1, WORD, axi_id)
            if k == "W":
                b.data = payload(1)
            lsu.append(("cpu_lsu", b, payload(1) if k == "R" else b""))
        self.xout = [op for pair in zip_longest(lsu, si) for op in pair if op is not None]

        # Stream: per master the read and write quotas in one shuffled list; the
        # CPU-LSU sizes of the held-word writes in equal shares. Addresses, IDs,
        # data and strobes are drawn from the same stream while it runs.
        self.stream_rng = SepSeededRng(seed ^ STREAM_SALT)
        quota = (("R", STREAM_READS), ("WN", STREAM_NEW_WRITES), ("WH", STREAM_HELD_WRITES))
        self.stream_ops = [(m, k) for m in MASTERS for k, n in quota for _ in range(n)]
        self.stream_rng.shuffle(self.stream_ops)
        self.stream_lsu_sizes = list(SIZES) * (STREAM_HELD_WRITES // len(SIZES))
        self.stream_rng.shuffle(self.stream_lsu_sizes)
        # Words the stream leaves alone: the strobe, flip, reset-in-flight, measure
        # and two-master words. Every other later step writes its words in full
        # before it grades them.
        self.stream_avoid = taken | {x["addr"] for x in self.sparse_walk_legs}
        self.stream_avoid |= {v[k] for v in self.otf.values() for k in ("addr", "post_addr")}
        self.stream_avoid.add(self.meas_addr)
        for _m, b, _p in self.xout:
            self.stream_avoid.update(words_of(beat_addrs(b.burst, b.addr, b.beats, b.size), WORD))

        # Exclusive (AWLOCK = 1) inbound writes with no exclusive read before them:
        # WSTRB 0x00, then WSTRB 0xFF, each on its own word, written in full first.
        ex = SepSeededRng(seed ^ EXCL_SALT)
        ex_free = [w for w in range(N_WORDS) if SRAM_BASE + w * WORD not in self.stream_avoid]
        self.excl_legs = [
            strb_leg(ex, "excl", st, SRAM_BASE + w * WORD)
            for st, w in zip((0x00, 0xFF), ex.sample(ex_free, 2))
        ]

        # CPU-LSU attribute leg: one INCR burst of LSU_BEATS 8-byte beats in a
        # LSU_BLOCK-aligned block, with a drawn AxQOS on the write and its
        # complement on the read, a drawn WUSER[11:4] value and its complement on
        # alternate beats, and an exclusive read and write of one more word. The
        # stream may have written these words; the leg writes each in full before
        # it reads it.
        lx = SepSeededRng(seed ^ LSU_SALT)
        lsu_taken = self.stream_avoid | {x["addr"] for x in self.excl_legs}
        blocks = [
            SRAM_BASE + k * LSU_BLOCK
            for k in range(SRAM_SIZE // LSU_BLOCK)
            if not any(
                SRAM_BASE + k * LSU_BLOCK + i * WORD in lsu_taken for i in range(LSU_BLOCK // WORD)
            )
            and (SRAM_BASE + k * LSU_BLOCK) // PAGE * PAGE not in (self.page_o, self.page_r)
        ]
        beats = lx.randrange(LSU_BEATS[0], LSU_BEATS[1] + 1)
        user = lx.randrange(1, 0xFF)
        qos = lx.randrange(1, 0xF)
        base = lx.choice(blocks)
        lsu_taken |= {base + i * WORD for i in range(LSU_BLOCK // WORD)}
        ex_word = lx.choice([w for w in range(N_WORDS) if SRAM_BASE + w * WORD not in lsu_taken])
        burst_id, excl_id = lx.sample(list(S_IDS), 2)
        self.lsu = {
            "addr": base,
            "beats": beats,
            "data": [lx.getrandbits(64) for _ in range(beats)],
            "qos_w": qos,
            "qos_r": qos ^ 0xF,
            "wuser": [
                ((user if i % 2 == 0 else user ^ 0xFF) << 4) | LSU_SRC_ID for i in range(beats)
            ],
            "id": burst_id,
            "excl_addr": SRAM_BASE + ex_word * WORD,
            "excl_pre": lx.getrandbits(64),
            "excl_data": lx.getrandbits(64),
            "excl_id": excl_id,
        }

        # Reset in flight on a refused inbound burst, in the free slot of page_r:
        # per path the burst type, size and start, the beat k after which rst_ni
        # falls (OTF_REFUSE_K), the abandoned ID and the ID of the post-reset
        # refused bursts.
        slot = self.page_r + len(cases) * SLOT
        beats = OTF_REFUSE_BEATS
        self.otf_refuse_paths = ["RD", "WR"]
        rng.shuffle(self.otf_refuse_paths)
        self.otf_refuse: dict[str, dict] = {}
        for p in ("RD", "WR"):
            burst = rng.choice((FIXED, WRAP))
            start, wsize, rsize = refused_shape(slot, burst, beats)
            abandon, post_id = rng.sample(list(M_IDS), 2)
            size = rsize if p == "RD" else wsize
            words = words_of(beat_addrs(burst, start, beats, wsize), wsize)
            k_lo, k_hi = OTF_REFUSE_K[p]
            k = rng.randrange(k_lo, k_hi + 1)
            bg = [uniq64() for _ in words]
            data = b""
            if p == "WR":
                # Each byte of the abandoned write differs from its background
                # byte and from 0x00 and 0xFF, so a byte it lands shows.
                held = {
                    w + i: (v >> (8 * i)) & 0xFF for w, v in zip(words, bg) for i in range(WORD)
                }
                data = bytes(
                    0x5A if held[a + i] in (0x00, 0xFF) else ~held[a + i] & 0xFF
                    for a in beat_addrs(burst, start, beats, size)
                    for i in range(size)
                )
            self.otf_refuse[p] = {
                "b": _Burst(f"Z{p}", p[0], burst, start, beats, size, abandon),
                "k": k,
                "data": data,
                "post": _Burst(f"Z{p}post", "W", burst, start, beats, wsize, post_id),
                "rsize": rsize,
                "bg": bg,
                "words": words,
            }

        # Exclusive inbound bursts, each in its own 128-byte block, its words
        # written in full first. The mixed leg runs first, so the empty leg also
        # follows a strobed burst.
        xb = SepSeededRng(seed ^ EXCL_BURST_SALT)
        lsu_taken.add(self.lsu["excl_addr"])
        free = [
            a
            for a in range(SRAM_BASE, SRAM_BASE + SRAM_SIZE, EXCL_BURST_BLOCK)
            if a // PAGE * PAGE not in (self.page_o, self.page_r)
            and lsu_taken.isdisjoint(range(a, a + EXCL_BURST_BLOCK, WORD))
        ]
        self.excl_bursts = []
        for kind, block in zip(("mixed", "empty"), xb.sample(free, 2)):
            n = xb.choice(EXCL_BURST_BEATS)
            strbs = [0x00] * n
            if kind == "mixed":
                strbs[xb.randrange(n - 1)] = 0xFF
            span = n * WORD
            pre = [xb.getrandbits(64) for _ in range(n)]
            self.excl_bursts.append(
                {
                    "kind": kind,
                    "strbs": strbs,
                    "addr": block + xb.randrange(EXCL_BURST_BLOCK // span) * span,
                    "pre": pre,
                    "data": [v ^ M64 for v in pre],
                    "id": xb.choice(M_IDS),
                }
            )

        # Held-response step: per master the writes in issue order, each with the
        # stored word it changes, on words no later step uses. The new bytes
        # differ from the stored bytes. Each master has an 8-byte and a narrow write.
        bh = SepSeededRng(seed ^ BHOLD_SALT)
        bh_taken = lsu_taken | {
            x["addr"] + i * WORD for x in self.excl_bursts for i in range(len(x["strbs"]))
        }
        bh_free = [
            w
            for w in range(N_WORDS)
            if SRAM_BASE + w * WORD not in bh_taken
            and SRAM_BASE + w * WORD // PAGE * PAGE != self.page_r
        ]
        self.bhold: dict[str, list[tuple[_Burst, int]]] = {}
        # Per held master, the word (address, stored value) the other master reads.
        self.bhold_read: dict[str, tuple[int, int]] = {}
        bh_words = bh.sample(bh_free, sum(n * r + 1 for n, r in BHOLD.values()))
        for m, (n_ids, rounds) in BHOLD.items():
            self.bhold_read[m] = (SRAM_BASE + bh_words.pop() * WORD, bh.getrandbits(64))
            pool = bh.sample(list(S_IDS if m == "cpu_lsu" else M_IDS), n_ids)
            order = [i for _ in range(rounds) for i in bh.sample(pool, n_ids)]
            sizes = [WORD, bh.choice(SIZES[:-1])]
            sizes += [bh.choice(SIZES) for _ in range(len(order) - len(sizes))]
            bh.shuffle(sizes)
            self.bhold[m] = []
            for k, (axi_id, size) in enumerate(zip(order, sizes)):
                pre = bh.getrandbits(64)
                off = bh.randrange(WORD // size) * size
                b = _Burst(
                    f"H{k}", "W", INCR, SRAM_BASE + bh_words.pop() * WORD + off, 1, size, axi_id
                )
                stored = pre.to_bytes(WORD, "little")[off : off + size]
                b.data = bytes(v ^ bh.randrange(1, 256) for v in stored)
                self.bhold[m].append((b, pre))

    def draw_lines(self) -> list[str]:
        out = []
        for m in MASTERS:
            rows = self.reach[m]
            out.append(
                f"reach_{m} words={len(rows)} sizes="
                + ",".join(str(s) for _, s, _ in rows)
                + " drawn="
                + ",".join(f"0x{a:08x}" for a, _, _ in rows[2 + WORD_BITS :])
            )
        out.append(f"depth={self.depth} page_o=0x{self.page_o:08x}")
        out.append("phase_a=" + " ".join(b.fmt() for b in self.phase_a))
        out.append("phase_b=" + " ".join(b.fmt() for b in self.phase_b))
        out.append("phase_c=" + " ".join(b.fmt() for b in self.phase_c))
        out.append(
            f"page_r=0x{self.page_r:08x} refuse="
            + " ".join(f"{r['b'].fmt()}/rsize={r['rsize']}" for r in self.refuse)
        )
        out.append(
            "single="
            + " ".join(f"{m}/{BURST_NAME[bt]}/@0x{a:08x}/id={i}" for m, bt, a, _, i in self.single)
        )
        out.append(
            "otf_order="
            + ",".join(self.paths)
            + " "
            + " ".join(
                f"{p}:u_o=0x{v['u']:08x}({v['u'] / 2**32:.6f})/@0x{v['addr']:08x}/id={v['id']}"
                f"/post@0x{v['post_addr']:08x}/post_ids={v['post_wid']},{v['post_rid']}"
                for p, v in self.otf.items()
            )
        )
        out.append(f"meas=@0x{self.meas_addr:08x} ids={self.meas_ids}")
        out.append(
            " ".join(
                f"strb_{x['kind']}=0x{x['strb']:02x}/@0x{x['addr']:08x}/pre={_w(x['pre'])}"
                f"/data={_w(x['data'])}/id={x['id']}/lsu_id={x['lsu_id']}"
                for x in self.strb_legs
            )
            + f" flip=@0x{self.flip['addr']:08x}/value={_w(self.flip['value'])}"
            f"/bit={self.flip['bit']}/id={self.flip['id']}"
        )
        out.append(
            f"sparse_walk legs={len(self.sparse_walk_legs)} "
            + " ".join(
                f"0x{x['strb']:02x}/@0x{x['addr']:08x}/id={x['id']}" for x in self.sparse_walk_legs
            )
        )
        out.append(
            f"stream accesses={len(self.stream_ops)} per_master reads={STREAM_READS} "
            f"new_writes={STREAM_NEW_WRITES} held_writes={STREAM_HELD_WRITES} "
            f"avoid_words={len(self.stream_avoid)}"
        )
        out.append("xout=" + " ".join(f"{m}/{b.fmt()}" for m, b, _ in self.xout))
        for m, ops in self.bhold.items():
            addr, value = self.bhold_read[m]
            out.append(
                f"bhold_{m}="
                + " ".join(f"{b.fmt()}/pre={_w(pre)}" for b, pre in ops)
                + f" other_read=@0x{addr:08x}/value={_w(value)}"
            )
        x = self.lsu
        out.append(
            f"lsu_attr=@0x{x['addr']:08x}/len={x['beats']}/qos_w=0x{x['qos_w']:x}"
            f"/qos_r=0x{x['qos_r']:x}/wuser=0x{x['wuser'][0]:03x},0x{x['wuser'][1]:03x}"
            f"/id={x['id']} excl=@0x{x['excl_addr']:08x}/pre={_w(x['excl_pre'])}"
            f"/data={_w(x['excl_data'])}/id={x['excl_id']}"
        )
        out.append(
            "excl="
            + " ".join(
                f"0x{x['strb']:02x}/@0x{x['addr']:08x}/pre={_w(x['pre'])}/data={_w(x['data'])}"
                f"/id={x['id']}"
                for x in self.excl_legs
            )
        )
        out.append(
            "excl_burst="
            + " ".join(
                f"{x['kind']}/@0x{x['addr']:08x}/strbs={bytes(x['strbs']).hex()}/id={x['id']}"
                f"/pre0={_w(x['pre'][0])}"
                for x in self.excl_bursts
            )
        )
        out.append(
            "otf_refuse_order="
            + ",".join(self.otf_refuse_paths)
            + " "
            + " ".join(
                f"{p}:{v['b'].fmt()}/k={v['k']}/post_id={v['post'].axi_id}/rsize={v['rsize']}"
                for p, v in self.otf_refuse.items()
            )
        )
        return out


@pyuvm.test()
class sep_sram_axi_shape_matrix_test(sep_base_test):
    """SRAM burst shapes, refused burst types, outstanding depth and a reset in flight."""

    required_evidence = REQUIRED_EVIDENCE

    # ---- access primitives ---------------------------------------------------
    def _axi(self, master: str):
        agent = self.env.axi_agent if master == "cpu_lsu" else self.env.ext_axi_agent
        return agent.driver.axi

    def _mon(self, master: str) -> SepAxiChanMon:
        return self.mon_s if master == "cpu_lsu" else self.mon_m

    def _issue(
        self,
        master: str,
        op: str,
        burst: int,
        addr: int,
        *,
        beats: int,
        size: int,
        axi_id: int,
        data: bytes = b"",
        lock: int = 0,
        qos: int = 0,
        wuser: list[int] | None = None,
    ):
        """Start one access on the VIP master; returns its completion event."""
        axi = self._axi(master)
        kw = {"burst": burst, "size": SIZE_ENC[size]}
        if master == "inbound":
            kw["prot"] = PROT_INBOUND
        if lock:
            kw["lock"] = lock
        if qos:
            kw["qos"] = qos
        if wuser is not None and op == "W":
            kw["wuser"] = wuser
        if op == "W":
            assert len(data) == beats * size, "write payload does not match the burst shape"
            return axi.init_write(address=addr, data=data, awid=axi_id, **kw)
        return axi.init_read(address=addr, length=beats * size, arid=axi_id, **kw)

    async def _wait(self, ev, what: str):
        try:
            await with_timeout(ev.wait(), ACCESS_NS, "ns")
        except Exception as exc:
            raise AssertionError(f"{what}: no completion within {ACCESS_NS} ns") from exc
        if ev.data is None:
            raise AssertionError(f"{what}: the master dropped the access")
        return ev.data

    async def _single(
        self,
        master: str,
        op: str,
        addr: int,
        size: int,
        *,
        axi_id: int,
        data: bytes = b"",
        burst: int = INCR,
    ) -> tuple[int, bytes]:
        """One single-beat access to completion; returns (worst response, read bytes)."""
        ev = self._issue(master, op, burst, addr, beats=1, size=size, axi_id=axi_id, data=data)
        raw = await self._wait(ev, f"{master} {op} {BURST_NAME[burst]} @0x{addr:08x}")
        code = worst_resp(getattr(raw, "resp", None))
        rd = bytes(getattr(raw, "data", b"") or b"") if op == "R" else b""
        return code, rd

    async def _write_word(self, master: str, addr: int, value: int, size: int, axi_id: int) -> None:
        """Write one 64-bit word with single-beat accesses of ``size`` bytes."""
        raw = value.to_bytes(WORD, "little")
        for off in range(0, WORD, size):
            code, _ = await self._single(
                master, "W", addr + off, size, axi_id=axi_id, data=raw[off : off + size]
            )
            if code != OKAY:
                raise AssertionError(
                    f"{master} write @0x{addr + off:08x} size={size} answered "
                    f"{RESP_NAME.get(code, code)}, expected OKAY"
                )
        self.model.write(addr, raw)

    async def _read_word(self, master: str, addr: int, axi_id: int) -> int:
        code, rd = await self._single(master, "R", addr, WORD, axi_id=axi_id)
        if code != OKAY or len(rd) != WORD:
            raise AssertionError(
                f"{master} read @0x{addr:08x} answered {RESP_NAME.get(code, code)} "
                f"with {len(rd)} bytes, expected OKAY and 8 bytes"
            )
        return int.from_bytes(rd, "little")

    def _beats(self, mon: SepAxiChanMon, mark, ch: str, axi_id: int):
        return [b for b in mon.since(mark, ch) if b.axi_id == axi_id]

    # ---- step 2: inbound filter entry ----------------------------------------
    async def _filter(self) -> None:
        filt = SepInboundFilter(self)
        cfg = SepInboundFilterCfg(entry=FILTER_ENTRY, allow_addr=SRAM_BASE)
        await filt.program_rule(
            cfg,
            read_allowed=True,
            write_allowed=True,
            allow_burst=True,
            end_addr=SRAM_LAST,
            allow_ns=True,
        )
        want_cfg = cfg.config_word(
            read_allowed=True, write_allowed=True, allow_burst=True, allow_ns=True
        )
        checks = (
            ("FILTER_CONFIG", cfg.cfg_addr, want_cfg, PROG_FIELDS),
            (
                "START_ADDR",
                cfg.start_addr_reg,
                SRAM_BASE,
                INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.mask32("START_ADDR"),
            ),
            (
                "START_ADDR_HI",
                cfg.start_addr_reg + 4,
                0,
                INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.mask("START_ADDR") >> 32,
            ),
            (
                "END_ADDR",
                cfg.end_addr_reg,
                SRAM_LAST,
                INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.mask32("END_ADDR"),
            ),
            (
                "END_ADDR_HI",
                cfg.end_addr_reg + 4,
                0,
                INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.mask("END_ADDR") >> 32,
            ),
        )
        parts = []
        for name, addr, want, mask in checks:
            got = await filt.read_cpu(addr)
            fc = field_compare(got, want, mask)
            parts.append(f"{name}: {fc.fields()}")
            if not fc.ok:
                msg = f"CTRL-SRAM-FILTER FAIL: entry {FILTER_ENTRY} {name} readback {fc.fields()}"
                self.logger.error(msg)
                raise AssertionError(msg)
        self.logger.info(
            "CTRL-SRAM-FILTER: entry=%d entry_enabled=1 read_allowed=1 write_allowed=1 "
            "allow_burst=1 src_id=0 allow_ns=1 range=0x%08x..0x%08x %s",
            FILTER_ENTRY,
            SRAM_BASE,
            SRAM_LAST,
            " | ".join(parts),
        )

    # ---- step 3: reach control -----------------------------------------------
    async def _reach(self) -> None:
        for m in MASTERS:
            rows = self.plan.reach[m]
            for addr, size, value in rows:
                await self._write_word(m, addr, value, size, 1)
            bad = []
            for addr, _size, _value in rows:
                got = await self._read_word(m, addr, 1)
                exp = self.model.word(addr)
                if got != exp:
                    bad.append(f"@0x{addr:08x} got={_w(got)} exp={_w(exp)}")
            sizes = sorted({s for _, s, _ in rows})
            line = (
                f"CTRL-SRAM-REACH: words={len(rows)} first=1 last=1 bits_walked={WORD_BITS} "
                f"mismatches={len(bad)} master={m} sizes={sizes}"
            )
            if bad or sizes != list(SIZES):
                self.logger.error("%s FAIL first: %s", line, "; ".join(bad[:4]))
                raise AssertionError(f"{line} FAIL")
            self.logger.info(line)

    # ---- step 4: outstanding depth -------------------------------------------
    async def _run_phase(self, ops: list[_Burst], depth: int) -> list[str]:
        """Issue ``ops`` in order with at most ``depth`` outstanding; grade each one."""
        mon = self.mon_m
        mark = mon.mark()
        pending: list[tuple[_Burst, object]] = []
        clk = cocotb.top.clk_i
        for op in ops:
            waited = 0
            while sum(1 for _, ev in pending if not ev.is_set()) >= depth:
                await RisingEdge(clk)
                waited += 1
                if waited > FOLLOW_BOUND:
                    raise AssertionError(
                        f"CHK-SRAM-OUTSTANDING FAIL: {depth} accesses outstanding for "
                        f"{FOLLOW_BOUND} clocks before {op.fmt()}"
                    )
            ev = self._issue(
                "inbound",
                op.op,
                op.burst,
                op.addr,
                beats=op.beats,
                size=op.size,
                axi_id=op.axi_id,
                data=op.data,
            )
            pending.append((op, ev))
        bad: list[str] = []
        for op, ev in pending:
            raw = await self._wait(ev, f"CHK-SRAM-OUTSTANDING {op.fmt()}")
            if op.op == "W":
                bs = self._beats(mon, mark, "b", op.axi_id)
                if len(bs) != 1 or bs[0].resp != OKAY:
                    bad.append(
                        f"{op.fmt()} B beats with its ID: "
                        f"{[(b.clk, b.resp) for b in bs]}, expected one OKAY"
                    )
                self.model.write(op.addr, op.data)
            else:
                rs = self._beats(mon, mark, "r", op.axi_id)
                lasts = [b.last for b in rs]
                if (
                    len(rs) != op.beats
                    or any(b.resp != OKAY for b in rs)
                    or lasts != [0] * (op.beats - 1) + [1]
                ):
                    bad.append(
                        f"{op.fmt()} R beats with its ID: "
                        f"{[(b.clk, b.resp, b.last) for b in rs]}, expected {op.beats} OKAY "
                        "with RLAST on the last"
                    )
                got = bytes(getattr(raw, "data", b"") or b"")
                exp = bytes(self.model.mem[op.addr + i] for i in range(op.nbytes))
                if got != exp:
                    bad.append(f"{op.fmt()} data {got.hex()} expected {exp.hex()}")
        await ClockCycles(clk, SETTLE_CYCLES)
        issued = {op.axi_id for op in ops}
        foreign = [
            (b.ch, b.axi_id, b.clk)
            for b in mon.since(mark)
            if b.ch in ("b", "r") and b.axi_id not in issued
        ]
        if foreign:
            bad.append(f"response beats with IDs this phase did not issue: {foreign}")
        self._peak = max(self._peak, self._depth_peak(mon.since(mark)))
        return bad

    @staticmethod
    def _depth_peak(beats) -> int:
        """Peak count of accepted AR/AW without their last R or B.

        In one clock the completions count before the requests, so a request
        accepted on the clock of the previous last response does not overlap it.
        """

        def done(b) -> bool:
            return b.ch == "b" or (b.ch == "r" and b.last == 1)

        cur = peak = 0
        for b in sorted(beats, key=lambda x: (x.clk, 0 if done(x) else 1)):
            if b.ch in ("ar", "aw"):
                cur += 1
            elif done(b):
                cur -= 1
            peak = max(peak, cur)
        return peak

    async def _outstanding(self) -> None:
        c = self.plan
        self._peak = 0
        open_graded_window(TEST, self.logger)
        bad = await self._run_phase(c.phase_a, 1)
        bad += await self._run_phase(c.phase_b, c.depth)
        bad += await self._run_phase(c.phase_c, c.depth)
        close_graded_window(self.logger)
        n = len(c.phase_a) + len(c.phase_b) + len(c.phase_c)
        if self._peak != c.depth:
            bad.append(
                f"peak outstanding on m_axi {self._peak}, expected the drawn depth {c.depth}"
            )
        if bad:
            msg = f"CHK-SRAM-OUTSTANDING FAIL: depth={c.depth} bursts={n} " + "; ".join(bad[:6])
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CHK-SRAM-OUTSTANDING PASS: depth=%d bursts=%d id_match=1 data_match=1 "
            "lengths=%s peak=%d",
            c.depth,
            n,
            list(INCR_LENS),
            self._peak,
        )
        self.n_checks += 1

    # ---- step 5: refused FIXED and WRAP bursts --------------------------------
    async def _refuse_case(self, r: dict) -> None:
        b, rsize, ctrl, value, incr_data = r["b"], r["rsize"], r["ctrl"], r["fixed"], r["incr"]
        addrs = beat_addrs(b.burst, b.addr, b.beats, b.size)
        words = words_of(addrs, b.size)
        # Background: every touched word with single-beat 8-byte writes.
        for w, bg in zip(words, r["bg"]):
            await self._write_word("inbound", w, bg, WORD, b.axi_id)
        # Control: an INCR burst and a single-beat FIXED burst with the same ID.
        ev = self._issue(
            "inbound", "W", INCR, ctrl, beats=b.beats, size=WORD, axi_id=b.axi_id, data=incr_data
        )
        raw = await self._wait(ev, f"refusal control INCR write {b.fmt()}")
        ctl_ok = worst_resp(getattr(raw, "resp", None)) == OKAY
        self.model.write(ctrl, incr_data)
        fx = value.to_bytes(WORD, "little")
        code, _ = await self._single(
            "inbound", "W", words[0], WORD, axi_id=b.axi_id, data=fx, burst=FIXED
        )
        ctl_ok &= code == OKAY
        self.model.write(words[0], fx)
        ev = self._issue("inbound", "R", INCR, ctrl, beats=b.beats, size=WORD, axi_id=b.axi_id)
        raw = await self._wait(ev, f"refusal control INCR read {b.fmt()}")
        ctl_ok &= worst_resp(getattr(raw, "resp", None)) == OKAY
        ctl_ok &= bytes(getattr(raw, "data", b"") or b"") == incr_data
        code, rd = await self._single("inbound", "R", words[0], WORD, axi_id=b.axi_id, burst=FIXED)
        ctl_ok &= code == OKAY and rd == fx
        if not ctl_ok:
            msg = (
                f"CHK-SRAM-REFUSE FAIL: {b.fmt()} control: the INCR burst at 0x{ctrl:08x} or the "
                "single-beat FIXED burst with the same ID did not write and read back with OKAY"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-SRAM-REFUSE seen: %s INCR burst @0x%08x and single-beat FIXED @0x%08x "
            "wrote and read back with OKAY",
            b.fmt(),
            ctrl,
            words[0],
        )
        bs, rs, changed, pre, post = await self._refused_pair(
            b, rsize, "CHK-SRAM-REFUSE", graded=True
        )
        bresp = [x.resp for x in bs]
        rresp = [x.resp for x in rs]
        ok = (
            bresp == [SLVERR]
            and not changed
            and len(rs) == b.beats
            and all(r == SLVERR for r in rresp)
            and [x.last for x in rs] == [0] * (b.beats - 1) + [1]
        )
        line = (
            f"type={BURST_NAME[b.burst]} len={b.beats} master=inbound "
            f"bresp={'/'.join(RESP_NAME.get(r, str(r)) for r in bresp) or 'none'} "
            f"unchanged={int(not changed)} rbeats={len(rs)} "
            f"{'all_SLVERR' if rresp and all(r == SLVERR for r in rresp) else 'rresp=' + str(rresp)} "
            f"wsize={b.size} rsize={rsize} id={b.axi_id} start=0x{b.addr:08x} words={len(words)}"
        )
        if not ok:
            detail = "; ".join(f"@0x{w:08x} pre={_w(pre[w])} post={_w(post[w])}" for w in changed)
            msg = f"CHK-SRAM-REFUSE FAIL: {line} {detail}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CHK-SRAM-REFUSE PASS: %s", line)
        self.n_checks += 1

    async def _refused_pair(self, b: _Burst, rsize: int, chk: str, *, graded: bool):
        """Refused write of ``b`` with data unlike the stored bytes, then the read.

        Every word the write touches must hold its byte-model value. Returns the
        B beats and R beats with the ID of ``b`` on ``m_axi``, the words the write
        changed, and the word values before and after the write. With ``graded``
        set, the FCOV graded window is open around each burst.
        """
        mon = self.mon_m
        addrs = beat_addrs(b.burst, b.addr, b.beats, b.size)
        words = words_of(addrs, b.size)
        pre = {w: await self._read_word("inbound", w, b.axi_id) for w in words}
        for w in words:
            if pre[w] != self.model.word(w):
                raise AssertionError(
                    f"{chk} FAIL: {b.fmt()} pre-read @0x{w:08x} {_w(pre[w])} differs "
                    f"from the byte model {_w(self.model.word(w))}"
                )
        pre_bytes = {}
        for w, v in pre.items():
            for i, byte in enumerate(v.to_bytes(WORD, "little")):
                pre_bytes[w + i] = byte
        data = b"".join(bytes((~pre_bytes[a + i]) & 0xFF for i in range(b.size)) for a in addrs)
        beats = {}
        for op, size in (("W", b.size), ("R", rsize)):
            if graded:
                open_graded_window(TEST, self.logger)
            mark = mon.mark()
            ev = self._issue(
                "inbound",
                op,
                b.burst,
                b.addr,
                beats=b.beats,
                size=size,
                axi_id=b.axi_id,
                data=data if op == "W" else b"",
            )
            await self._wait(ev, f"{chk} {b.fmt()} {'write' if op == 'W' else 'read'}")
            await ClockCycles(cocotb.top.clk_i, 2)
            beats[op] = self._beats(mon, mark, "b" if op == "W" else "r", b.axi_id)
            if graded:
                close_graded_window(self.logger)
            if op == "W":
                post = {w: await self._read_word("inbound", w, b.axi_id) for w in words}
        changed = [w for w in words if post[w] != pre[w]]
        return beats["W"], beats["R"], changed, pre, post

    # ---- steps 6 and 7: single-beat FIXED and WRAP ------------------------------
    async def _ax_shapes(self, prefix: str, axi_id: int, out: list) -> None:
        """Record (channel, AxBURST, AxLEN) of every AW and AR handshake of ``axi_id``."""
        top = cocotb.top
        sig = {
            ch: [
                getattr(top, f"{prefix}_{ch}{f}") for f in ("valid", "ready", "id", "burst", "len")
            ]
            for ch in ("aw", "ar")
        }
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            for ch, (v, r, i, burst, ln) in sig.items():
                if int(v.value) and int(r.value) and int(i.value) == axi_id:
                    out.append((ch, int(burst.value), int(ln.value)))

    async def _single_case(self, master: str, burst: int, addr: int, value: int, axi_id: int):
        mon = self._mon(master)
        raw = value.to_bytes(WORD, "little")
        ax: list = []
        open_graded_window(TEST, self.logger)
        sampler = cocotb.start_soon(self._ax_shapes(mon.prefix, axi_id, ax))
        mark = mon.mark()
        wcode, _ = await self._single(master, "W", addr, WORD, axi_id=axi_id, data=raw, burst=burst)
        rcode, rd = await self._single(master, "R", addr, WORD, axi_id=axi_id, burst=burst)
        await ClockCycles(cocotb.top.clk_i, 2)
        sampler.cancel()
        bs = [x.resp for x in self._beats(mon, mark, "b", axi_id)]
        rs = [x.resp for x in self._beats(mon, mark, "r", axi_id)]
        close_graded_window(self.logger)
        landed = int(rd == raw)
        bus_ax = [(ch, BURST_NAME.get(ax_burst, ax_burst), ln) for ch, ax_burst, ln in ax]
        want_ax = [("aw", BURST_NAME[burst], 0), ("ar", BURST_NAME[burst], 0)]
        ok = (
            wcode == OKAY
            and rcode == OKAY
            and bs == [OKAY]
            and rs == [OKAY]
            and landed
            and bus_ax == want_ax
        )
        line = (
            f"type={BURST_NAME[burst]} master={master} "
            f"resp={'OKAY' if wcode == rcode == OKAY else f'{RESP_NAME.get(wcode)}/{RESP_NAME.get(rcode)}'} "
            f"landed={landed} axlen=0 id={axi_id} @0x{addr:08x} data={_w(value)} "
            f"bus_ax={bus_ax} want_ax={want_ax} "
            f"bus_b={bs} bus_r={rs} control_incr_landed={int(self.reach_ok)}"
        )
        if not ok:
            msg = f"CHK-SRAM-SINGLE FAIL: {line} read={rd.hex()}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.model.write(addr, raw)
        self.logger.info("CHK-SRAM-SINGLE PASS: %s", line)
        self.n_checks += 1

    # ---- response window W --------------------------------------------
    async def _follow(self, op: str, axi_id: int, *, land_at: int | None) -> dict[str, int | None]:
        """Sample the s_axi pins each clock (read-only phase) after an issue.

        ``anchor`` is the sample that shows the last request handshake (taken on
        the next edge), ``resp`` the sample that shows the response handshake.
        With ``land_at`` set, returns at sample ``anchor + 1 + land_at`` if no
        response showed by then.
        """
        top = cocotb.top
        st: dict[str, int | None] = {"anchor": None, "resp": None, "aw": None, "w": None}

        def hi(name: str) -> bool:
            v = getattr(top, f"s_axi_{name}").value
            return v.is_resolvable and int(v) == 1

        def idv(name: str) -> int | None:
            v = getattr(top, f"s_axi_{name}").value
            return int(v) if v.is_resolvable else None

        for cyc in range(1, FOLLOW_BOUND + 1):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if op == "RD":
                if (
                    st["anchor"] is None
                    and hi("arvalid")
                    and hi("arready")
                    and idv("arid") == axi_id
                ):
                    st["anchor"] = cyc
                if hi("rvalid") and hi("rready") and idv("rid") == axi_id:
                    st["resp"] = cyc
                    return st
            else:
                if st["aw"] is None and hi("awvalid") and hi("awready") and idv("awid") == axi_id:
                    st["aw"] = cyc
                if st["w"] is None and hi("wvalid") and hi("wready"):
                    st["w"] = cyc
                if st["anchor"] is None and st["aw"] is not None and st["w"] is not None:
                    st["anchor"] = max(st["aw"], st["w"])
                if hi("bvalid") and hi("bready") and idv("bid") == axi_id:
                    st["resp"] = cyc
                    return st
            if (
                land_at is not None
                and st["anchor"] is not None
                and cyc >= st["anchor"] + 1 + land_at
            ):
                return st
        raise AssertionError(
            f"{op} id={axi_id}: no {'response' if land_at is None else 'request handshake'} "
            f"within {FOLLOW_BOUND} clocks ({st})"
        )

    async def _measure(self) -> dict[str, int]:
        c = self.plan
        wid, rid = c.meas_ids
        data = c.meas_data.to_bytes(WORD, "little")
        win: dict[str, int] = {}
        ev = self._issue(
            "cpu_lsu", "W", INCR, c.meas_addr, beats=1, size=WORD, axi_id=wid, data=data
        )
        st = await self._follow("WR", wid, land_at=None)
        raw = await self._wait(ev, "W measurement write")
        wcode = worst_resp(getattr(raw, "resp", None))
        win["WR"] = st["resp"] - st["anchor"] - 1
        self.model.write(c.meas_addr, data)
        ev = self._issue("cpu_lsu", "R", INCR, c.meas_addr, beats=1, size=WORD, axi_id=rid)
        st2 = await self._follow("RD", rid, land_at=None)
        raw = await self._wait(ev, "W measurement read")
        rcode = worst_resp(getattr(raw, "resp", None))
        rd = bytes(getattr(raw, "data", b"") or b"")
        win["RD"] = st2["resp"] - st2["anchor"] - 1
        live = wcode == OKAY and rcode == OKAY and rd == data
        self.logger.info(
            "CTRL-SRAM-W: WR anchor=%s resp=%s W=%d resp_code=%s | RD anchor=%s resp=%s W=%d "
            "resp_code=%s data=%s expected=%s live=%d",
            st["anchor"],
            st["resp"],
            win["WR"],
            RESP_NAME.get(wcode),
            st2["anchor"],
            st2["resp"],
            win["RD"],
            RESP_NAME.get(rcode),
            rd.hex(),
            data.hex(),
            int(live),
        )
        if not live or min(win.values()) < 1:
            raise AssertionError(
                f"CHK-SRAM-OTF FAIL: the no-reset measurement did not complete with the drawn "
                f"data or left no cycle to land a reset in (W={win}, live={int(live)})"
            )
        return win

    # ---- reset in flight ------------------------------------------------
    async def _wait_level(self, sig, level: int, bound: int, what: str) -> int:
        """Clocks until ``sig`` reads ``level``. A wait for 0 raises on X/Z, so an
        unknown sample never counts as low; a wait for 1 resolves X/Z to 0 and
        keeps waiting."""
        top = cocotb.top
        for cyc in range(1, bound + 1):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if self.rd(sig, allow_unknown=level != 0) == level:
                return cyc
        raise AssertionError(f"{what}: {sig._name} did not read {level} within {bound} clocks")

    async def _otf(self, path: str, w: int) -> None:
        c = self.plan
        v = c.otf[path]
        top = cocotb.top
        o = (v["u"] * w) >> 32
        self.logger.info("INFO-DRAW-SCALED %s u_o=%.6f W=%d o=%d", path, v["u"] / 2**32, w, o)
        data = v["data"].to_bytes(WORD, "little")
        if path == "RD":
            # Setup (window closed): the read address holds a written value.
            await self._write_word("cpu_lsu", v["addr"], v["data"], WORD, v["post_wid"])
        open_graded_window(TEST, self.logger)
        mon = self.mon_s
        mark = mon.mark()
        tap_mark = self.sram_tap.mark()
        op = "R" if path == "RD" else "W"
        ev = self._issue(
            "cpu_lsu",
            op,
            INCR,
            v["addr"],
            beats=1,
            size=WORD,
            axi_id=v["id"],
            data=data if op == "W" else b"",
        )
        st = await self._follow(path, v["id"], land_at=o)
        await FallingEdge(top.clk_i)
        top.rst_ni.value = 0
        fall_clk = mon.clk
        fall_tap = self.sram_tap.mark()
        low = await self._wait_level(top.dbg_sep_reset_n_o, 0, RESET_BOUND, "reset assert")
        await FallingEdge(top.clk_i)
        top.rst_ni.value = 1
        rel = await self._wait_level(top.dbg_sep_reset_n_o, 1, RESET_BOUND, "reset release")
        await self.wait_fuse_sense()
        dropped = ev.is_set() and ev.data is None
        # Midflight from the channel monitor record.
        ch_req = "ar" if path == "RD" else "aw"
        req = self._beats(mon, mark, ch_req, v["id"])
        rsp_ch = "r" if path == "RD" else "b"
        rsp_before = [b for b in self._beats(mon, mark, rsp_ch, v["id"]) if b.clk <= fall_clk]
        midflight = int(
            bool(req) and req[0].clk < fall_clk and not rsp_before and st["resp"] is None
        )
        # Post-reset write and readback with other IDs.
        post = v["post_data"].to_bytes(WORD, "little")
        mark_post = mon.mark()
        wcode, _ = await self._single(
            "cpu_lsu", "W", v["post_addr"], WORD, axi_id=v["post_wid"], data=post
        )
        rcode, rd = await self._single("cpu_lsu", "R", v["post_addr"], WORD, axi_id=v["post_rid"])
        self.model.write(v["post_addr"], post)
        await ClockCycles(top.clk_i, QUIET_CYCLES)
        stale = [
            (b.ch, b.clk)
            for b in mon.since(mark)
            if b.ch in ("r", "b") and b.axi_id == v["id"] and b.clk > fall_clk
        ]
        post_b = [b.resp for b in self._beats(mon, mark_post, "b", v["post_wid"])]
        post_r = [b.resp for b in self._beats(mon, mark_post, "r", v["post_rid"])]
        close_graded_window(self.logger)
        readback = int.from_bytes(rd, "little") if len(rd) == WORD else None
        ok = (
            midflight
            and dropped
            and wcode == OKAY
            and rcode == OKAY
            and rd == post
            and post_b == [OKAY]
            and post_r == [OKAY]
            and not stale
        )
        line = (
            f"path={path} offset={o}/{w} midflight={midflight} "
            f"readback={'X' if readback is None else hex(readback)} "
            f"resp={'OKAY' if wcode == rcode == OKAY else f'{RESP_NAME.get(wcode)}/{RESP_NAME.get(rcode)}'} "
            f"stale_beats={len(stale)} req_clk={req[0].clk if req else None} fall_after_clk={fall_clk} "
            f"anchor={st['anchor']} dropped_in_master={int(dropped)} reset_low_clks={low} "
            f"release_clks={rel} quiet={QUIET_CYCLES}"
        )
        if not ok:
            msg = f"CHK-SRAM-OTF FAIL: {line} expected={post.hex()} stale={stale}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CHK-SRAM-OTF PASS: %s", line)
        self.n_checks += 1
        # Replay check on the PR-SRAM request tap.
        reqs = self.sram_tap.since(fall_tap, "req")
        rsps = self.sram_tap.since(fall_tap, "rsp")
        ab_off = (v["addr"] - SRAM_BASE) & ~(WORD - 1)
        post_off = (v["post_addr"] - SRAM_BASE) & ~(WORD - 1)

        def off(beat) -> int | None:
            return None if beat.addr is None else beat.addr & ~(WORD - 1)

        ctl_w = [b for b in reqs if b.we == 1 and off(b) == post_off]
        first_w = ctl_w[0].seq if ctl_w else None
        replay = [b for b in reqs if off(b) == ab_off and (first_w is None or b.seq < first_w)]
        unknown = [b for b in reqs if b.addr is None or b.we is None]
        ctl_r = [
            b
            for b in reqs
            if b.we == 0 and off(b) == post_off and (first_w is not None and b.seq > first_w)
        ]
        # The response beat after the readback request must carry the post-reset
        # value as macro read data; a beat with other data does not count.
        post_w = int.from_bytes(post, "little")
        ctl_rsp = [r for r in rsps if ctl_r and r.seq > ctl_r[0].seq]
        rsp_seen = int(any(r.rdata == post_w for r in ctl_rsp))
        rsp_rdata = ",".join("X" if r.rdata is None else f"0x{r.rdata:x}" for r in ctl_rsp[:2])
        line = (
            f"path={path} offset={o}/{w} replay={len(replay)} control_write_seen={int(bool(ctl_w))} "
            f"control_rsp_seen={rsp_seen} control_rsp_rdata=[{rsp_rdata}] want_rdata=0x{post_w:x} "
            f"abandoned_off=0x{ab_off:05x} post_off=0x{post_off:05x} "
            f"tap_reqs_after_fall={len(reqs)} pre_fall_reqs={len(self.sram_tap.since(tap_mark, 'req')) - len(reqs)}"
        )
        if replay or not ctl_w or not rsp_seen or unknown:
            msg = (
                f"CHK-SRAM-OTF-REPLAY FAIL: {line} replays={[b.fmt() for b in replay]} "
                f"unknown={[b.fmt() for b in unknown]}"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CHK-SRAM-OTF-REPLAY PASS: %s", line)
        self.n_checks += 1

    # ---- reset in flight on a refused inbound burst ------------------------------
    async def _follow_beats(self, op: str, axi_id: int, k: int) -> int:
        """Sample the m_axi pins each clock (read-only phase) until data beat ``k``.

        Counts R beats with ``axi_id`` (``op`` "R") or W beats (``op`` "W") and
        returns the count at the sample that shows beat ``k``. Returns earlier
        when the burst ends (RLAST, or a B beat with ``axi_id``) before beat
        ``k``; the caller's reach control then fails.
        """
        top = cocotb.top

        def hi(name: str) -> bool:
            v = getattr(top, f"m_axi_{name}").value
            return v.is_resolvable and int(v) == 1

        def idv(name: str) -> int | None:
            v = getattr(top, f"m_axi_{name}").value
            return int(v) if v.is_resolvable else None

        n = 0
        for _ in range(FOLLOW_BOUND):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if op == "R":
                if hi("rvalid") and hi("rready") and idv("rid") == axi_id:
                    n += 1
                    if hi("rlast"):
                        return n
            else:
                if hi("wvalid") and hi("wready"):
                    n += 1
                if hi("bvalid") and hi("bready") and idv("bid") == axi_id:
                    return n
            if n >= k:
                return n
        raise AssertionError(
            f"{op} id={axi_id}: {n} of {k} data beats on m_axi within {FOLLOW_BOUND} clocks"
        )

    @staticmethod
    def _err_slv_state() -> dict[str, int | None]:
        """Monitor-only read of the SRAM burst error slave state; None for X or Z.

        ``w_fifo_empty`` is 0 while an accepted AW waits for its WLAST;
        ``r_fifo_empty`` is 0 while an accepted AR waits to start; ``r_busy_q``
        is 1 while an R burst is in progress, with ``r_current_beat`` + 1 beats
        left to send.
        """
        es = cocotb.top.u_dut.u_sep.u_sram_burst_err_slv
        out: dict[str, int | None] = {}
        for name in ("w_fifo_empty", "r_fifo_empty", "r_busy_q", "r_current_beat"):
            val = getattr(es, name).value
            out[name] = int(val) if val.is_resolvable else None
        return out

    async def _otf_refuse(self, path: str) -> None:
        """Land rst_ni inside a refused burst, then grade the next refused burst."""
        v = self.plan.otf_refuse[path]
        b, post_b, k = v["b"], v["post"], v["k"]
        top = cocotb.top
        mon = self.mon_m
        rch, dch = ("ar", "r") if path == "RD" else ("aw", "w")
        for w, bg in zip(v["words"], v["bg"]):
            await self._write_word("inbound", w, bg, WORD, post_b.axi_id)
        mark = mon.mark()
        ev = self._issue(
            "inbound",
            b.op,
            b.burst,
            b.addr,
            beats=b.beats,
            size=b.size,
            axi_id=b.axi_id,
            data=v["data"],
        )
        seen = await self._follow_beats(b.op, b.axi_id, k)
        await FallingEdge(top.clk_i)
        held = self._err_slv_state()
        top.rst_ni.value = 0
        fall_clk = mon.clk
        low = await self._wait_level(top.dbg_sep_reset_n_o, 0, RESET_BOUND, "reset assert")
        await FallingEdge(top.clk_i)
        # The SRAM reset zeroing after the release overwrites every word, so the
        # words the abandoned write covered are read from the macro array while
        # the SRAM interface is still in reset.
        memif_rst_n = self.rd(top.pr_sram_memif_rst_n_o)
        held_words = {w: self.rd(sram_array()[(w - SRAM_BASE) // WORD]) for w in v["words"]}
        top.rst_ni.value = 1
        rel = await self._wait_level(top.dbg_sep_reset_n_o, 1, RESET_BOUND, "reset release")
        await self.wait_fuse_sense()
        dropped = ev.is_set() and ev.data is None
        # Reach control from the channel monitor record.
        req = [x for x in self._beats(mon, mark, rch, b.axi_id) if x.clk <= fall_clk]
        if path == "RD":
            data_before = [x for x in self._beats(mon, mark, "r", b.axi_id) if x.clk <= fall_clk]
            ended = any(x.last == 1 for x in data_before)
        else:
            data_before = [x for x in mon.since(mark, "w") if x.clk <= fall_clk]
            ended = any(x.clk <= fall_clk for x in self._beats(mon, mark, "b", b.axi_id))
        n_before = len(data_before)
        if path == "RD":
            # An AR waiting in the R FIFO, or an R burst with beats left to send.
            in_slave = held["r_busy_q"] == 1 or held["r_fifo_empty"] == 0
        else:
            # The AW ID waits in the W FIFO until the WLAST handshake pops it.
            in_slave = held["w_fifo_empty"] == 0
        ctrl = (
            f"path={path} {b.fmt()} k={k} follower_beats={seen} req_handshakes={len(req)} "
            f"{dch}_beats_before_fall={n_before} ended_before_fall={int(ended)} "
            f"fall_after_clk={fall_clk} err_slv_at_fall: "
            + " ".join(f"{n}={'X' if x is None else x}" for n, x in held.items())
            + f" held_in_err_slv={int(in_slave)}"
        )
        # A reach failure is raised after the CHK grade below, so a refused write
        # that lands in the SRAM still shows in the abandoned-word read-back.
        fails: list[str] = []
        if req and 1 <= n_before < b.beats and not ended and in_slave:
            self.logger.info("CTRL-SRAM-OTF-REFUSE: %s", ctrl)
        else:
            fails.append(
                f"CTRL-SRAM-OTF-REFUSE FAIL: {ctrl}; rst_ni did not land while the burst "
                "error slave held the burst"
            )
            self.logger.error(fails[-1])
        await self._filter()
        # A byte the abandoned write landed reads its write data; a refused burst
        # changes no word, so each word must still hold its background codeword.
        landed: list[int] = []
        bg_words = sum(held_words[w] == sram_ecc_word(bg) for w, bg in zip(v["words"], v["bg"]))
        if path == "WR":
            addrs = beat_addrs(b.burst, b.addr, b.beats, b.size)
            for j, a in enumerate(addrs):
                for i in range(b.size):
                    x = a + i
                    got = (held_words[x - x % WORD] >> (8 * (x % WORD))) & 0xFF
                    if got == v["data"][j * b.size + i] and x not in landed:
                        landed.append(x)
        for w, bg in zip(v["words"], v["bg"]):
            await self._write_word("inbound", w, bg, WORD, post_b.axi_id)
        bs, rs, changed, pre, post = await self._refused_pair(
            post_b, v["rsize"], "CHK-SRAM-OTF-REFUSE", graded=False
        )
        await ClockCycles(top.clk_i, QUIET_CYCLES)
        # After the fall the bench issues on m_axi only post_b.axi_id (background
        # writes, reads and the refused pair), so an R or B beat with any other
        # ID answers no request.
        issued = {post_b.axi_id}
        stale = [
            (x.ch, x.axi_id, x.clk)
            for x in mon.since(mark)
            if x.ch in ("r", "b") and x.clk > fall_clk and x.axi_id not in issued
        ]
        bresp = [x.resp for x in bs]
        rresp = [x.resp for x in rs]
        n = post_b.beats
        ok = (
            dropped
            and bresp == [SLVERR]
            and not changed
            and len(rs) == n
            and all(r == SLVERR for r in rresp)
            and [x.last for x in rs] == [0] * (n - 1) + [1]
            and not stale
            and not landed
            and memif_rst_n == 0
            and bg_words == len(v["words"])
        )
        line = (
            f"path={path} type={BURST_NAME[b.burst]} len={n} landed_after_beat={n_before} "
            f"in_reset_memif_rst_n={memif_rst_n} abandoned_words={len(v['words'])} "
            f"abandoned_landed_bytes={len(landed)} "
            f"abandoned_bg_codeword={bg_words}/{len(v['words'])} "
            f"bresp={'/'.join(RESP_NAME.get(r, str(r)) for r in bresp) or 'none'} "
            f"unchanged={int(not changed)} rbeats={len(rs)} "
            f"{'all_SLVERR' if rresp and all(r == SLVERR for r in rresp) else 'rresp=' + str(rresp)} "
            f"rlast={[x.last for x in rs]} stale_beats={len(stale)} issued_ids={sorted(issued)} abandoned_id={b.axi_id} "
            f"post_id={post_b.axi_id} wsize={post_b.size} rsize={v['rsize']} "
            f"start=0x{post_b.addr:08x} dropped_in_master={int(dropped)} reset_low_clks={low} "
            f"release_clks={rel} quiet={QUIET_CYCLES}"
        )
        if not ok:
            detail = "; ".join(f"@0x{w:08x} pre={_w(pre[w])} post={_w(post[w])}" for w in changed)
            landed_at = ",".join(f"0x{x:08x}" for x in landed[:8])
            fails.append(
                f"CHK-SRAM-OTF-REFUSE FAIL: {line} stale={stale} landed=[{landed_at}] {detail}"
            )
            self.logger.error(fails[-1])
        if fails:
            raise AssertionError(" | ".join(fails))
        self.logger.info("CHK-SRAM-OTF-REFUSE PASS: %s", line)
        self.n_checks += 1

    # ---- strobe legs and the stored-bit flip ------------------------------------
    async def _leg_pass(self, leg: str) -> None:
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        set_open_value_leg_pass(leg, self.logger)
        await ClockCycles(clk, 2)
        set_open_value_leg_pass(None, self.logger)

    async def _drive_strb(self, strb: int, seen: dict) -> None:
        """Drive the strobe of one W beat; ``seen`` then holds its strobe and data."""
        beats: list[tuple[int, int]] = []
        await self._drive_strbs([strb], beats)
        if beats:
            seen["wstrb"], seen["wdata"] = beats[0]

    async def _drive_strbs(self, strbs: list[int], seen: list[tuple[int, int]]) -> None:
        """Drive ``m_axi_wstrb`` to the strobe of each W beat in turn, at each falling
        edge while WVALID is high.

        The falling edge whose read-only phase shows WVALID and WREADY high ends a
        beat, so the W handshake on the next rising edge takes its strobe; ``seen``
        gets the strobe and data of that beat. Bounded by FOLLOW_BOUND clocks;
        ``seen`` stays short on a timeout.
        """
        top = cocotb.top
        for _ in range(FOLLOW_BOUND):
            await FallingEdge(top.clk_i)
            if self.rd(top.m_axi_wvalid, allow_unknown=True) != 1:
                continue
            top.m_axi_wstrb.value = strbs[len(seen)]
            await ReadOnly()
            if self.rd(top.m_axi_wready, allow_unknown=True) == 1:
                seen.append((self.rd(top.m_axi_wstrb), self.rd(top.m_axi_wdata)))
                if len(seen) == len(strbs):
                    return

    async def _strb_leg(self, x: dict) -> str | None:
        """One strobe leg; returns None when CHK-SRAM-STRB passed, else the failure."""
        seed, kind, strb, addr, axi_id = self.plan.seed, x["kind"], x["strb"], x["addr"], x["id"]
        clk = cocotb.top.clk_i
        tag = f"seed={seed} kind={kind} wstrb=0x{strb:02x} @0x{addr:08x}"
        await self._write_word("inbound", addr, x["pre"], WORD, axi_id)
        pre_rb = await self._read_word("cpu_lsu", addr, x["lsu_id"])
        pre_fields = f"{tag} readback={_w(pre_rb)} expect={_w(x['pre'])}"
        if pre_rb != x["pre"]:
            msg = f"CTRL-MISSING SRAM-STRB-PRE: {pre_fields}"
            self.logger.error(msg)
            await self._write_word("inbound", addr, x["pre"], WORD, axi_id)
            return msg
        self.logger.info("CTRL-SRAM-STRB-PRE seen: %s", pre_fields)
        mark = self.mon_m.mark()
        tap_mark = self.sram_tap.mark()
        macro_mark = self.macro_tap.mark()
        seen: dict = {}
        drive = cocotb.start_soon(self._drive_strb(strb, seen))
        ev = self._issue(
            "inbound",
            "W",
            INCR,
            addr,
            beats=1,
            size=WORD,
            axi_id=axi_id,
            data=x["data"].to_bytes(WORD, "little"),
        )
        raw = await self._wait(ev, f"{kind} strobe write @0x{addr:08x}")
        await drive
        await ClockCycles(clk, 2)
        bresp = [b.resp for b in self._beats(self.mon_m, mark, "b", axi_id)]
        wstrb, wdata = seen.get("wstrb"), seen.get("wdata")
        reached = wstrb == strb and wdata == x["data"] and len(bresp) == 1
        fields = (
            f"seed={seed} kind={kind} wstrb={'none' if wstrb is None else f'0x{wstrb:02x}'} "
            f"expect=0x{strb:02x} wdata_match={int(wdata == x['data'])} b_beats={len(bresp)} "
            f"@0x{addr:08x} id={axi_id}"
        )
        if not reached:
            msg = f"CTRL-MISSING SRAM-STRB: {fields}"
            self.logger.error(msg)
            await self._write_word("inbound", addr, x["pre"], WORD, axi_id)
            return msg
        self.logger.info("CTRL-SRAM-STRB seen: %s", fields)
        got = await self._read_word("inbound", addr, axi_id)
        off = addr - SRAM_BASE
        reqs = [
            f"we={b.we}/strb={'X' if b.strb is None else f'0x{b.strb:02x}'}"
            for b in self.sram_tap.since(tap_mark, "req")
            if b.addr is not None and b.addr & ~(WORD - 1) == off and b.we == 1
        ]
        wmask = [
            "X" if b.wmask is None else f"0x{b.wmask:016x}"
            for b in self.macro_tap.since(macro_mark, "req")
            if b.addr == off // WORD and b.we == 1
        ]
        lanes = int.from_bytes(bytes(0xFF if strb >> i & 1 else 0 for i in range(WORD)), "little")
        expect = (x["pre"] & ~lanes | x["data"] & lanes) & M64
        code = worst_resp(getattr(raw, "resp", None))
        line = (
            f"{tag} pre={_w(x['pre'])} wdata={_w(x['data'])} bresp={RESP_NAME.get(code, code)} "
            f"readback={_w(got)} expect={_w(expect)} sram_req=[{','.join(reqs)}] "
            f"macro_wmask=[{','.join(wmask)}]"
        )
        await self._write_word("inbound", addr, x["pre"], WORD, axi_id)
        if got != expect or code != OKAY:
            msg = f"CHK-SRAM-STRB FAIL: {line} xor={_w(got ^ expect)}"
            self.logger.error(msg)
            return msg
        self.logger.info("CHK-SRAM-STRB PASS: %s", line)
        return None

    async def _aw_seen(self, addr: int, seen: dict) -> None:
        """Record AWLOCK, AWLEN and AWADDR of the first AW handshake on ``m_axi`` at ``addr``.

        Bounded by FOLLOW_BOUND clocks; ``seen`` stays empty on a timeout.
        """
        top = cocotb.top
        for _ in range(FOLLOW_BOUND):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if (
                self.rd(top.m_axi_awvalid, allow_unknown=True) == 1
                and self.rd(top.m_axi_awready, allow_unknown=True) == 1
                and self.rd(top.m_axi_awaddr, allow_unknown=True) == addr
            ):
                seen["awlock"] = self.rd(top.m_axi_awlock, allow_unknown=True)
                seen["awlen"] = self.rd(top.m_axi_awlen, allow_unknown=True)
                seen["awaddr"] = addr
                return

    async def _excl_leg(self, x: dict) -> str | None:
        """One exclusive write leg; returns None when its check passed, else the failure."""
        seed, strb, addr, axi_id = self.plan.seed, x["strb"], x["addr"], x["id"]
        chk = "CHK-SRAM-EXCL-NOSTRB" if strb == 0 else "CHK-SRAM-EXCL-FULL"
        tag = f"seed={seed} awlock=1 wstrb=0x{strb:02x} @0x{addr:08x} id={axi_id}"
        await self._write_word("inbound", addr, x["pre"], WORD, axi_id)
        mark = self.mon_m.mark()
        aw: dict = {}
        w: dict = {}
        watch = cocotb.start_soon(self._aw_seen(addr, aw))
        drive = cocotb.start_soon(self._drive_strb(strb, w))
        ev = self._issue(
            "inbound",
            "W",
            INCR,
            addr,
            beats=1,
            size=WORD,
            axi_id=axi_id,
            data=x["data"].to_bytes(WORD, "little"),
            lock=1,
        )
        raw = await self._wait(ev, f"exclusive write wstrb=0x{strb:02x} @0x{addr:08x}")
        await drive
        await watch
        await ClockCycles(cocotb.top.clk_i, 2)
        bresp = [b.resp for b in self._beats(self.mon_m, mark, "b", axi_id)]
        wstrb = w.get("wstrb")
        ctrl = (
            f"{tag} seen_awlock={aw.get('awlock', 'none')} "
            f"seen_wstrb={'none' if wstrb is None else f'0x{wstrb:02x}'} "
            f"wdata_match={int(w.get('wdata') == x['data'])} b_beats={len(bresp)}"
        )
        if not (
            aw.get("awlock") == 1
            and wstrb == strb
            and w.get("wdata") == x["data"]
            and len(bresp) == 1
        ):
            msg = f"CTRL-MISSING SRAM-EXCL: {ctrl}"
            self.logger.error(msg)
            await self._write_word("inbound", addr, x["pre"], WORD, axi_id)
            return msg
        self.logger.info("CTRL-SRAM-EXCL seen: %s", ctrl)
        got = await self._read_word("inbound", addr, axi_id)
        code = worst_resp(getattr(raw, "resp", None))
        expect_code = OKAY
        line = (
            f"{tag} pre={_w(x['pre'])} wdata={_w(x['data'])} bresp={RESP_NAME.get(code, code)} "
            f"expect_bresp={RESP_NAME[expect_code]} readback={_w(got)}"
        )
        await self._write_word("inbound", addr, x["pre"], WORD, axi_id)
        if strb == 0:
            line += f" expect={_w(x['pre'])}"
            ok = code == expect_code and got == x["pre"]
        else:
            # Whether the write lands depends on an exclusive monitor that no SEP
            # document specifies, so the data is logged and not graded.
            self.logger.info(
                "INFO-SRAM-EXCL-FULL-DATA %s landed=%d unchanged=%d (no SEP document "
                "specifies an exclusive monitor)",
                tag,
                int(got == x["data"]),
                int(got == x["pre"]),
            )
            ok = code == expect_code
        if not ok:
            msg = f"{chk} FAIL: {line}"
            self.logger.error(msg)
            return msg
        self.logger.info("%s PASS: %s", chk, line)
        self.n_checks += 1
        return None

    async def _excl_burst_leg(self, x: dict) -> str | None:
        """One exclusive burst leg; returns None when its check passed, else the failure."""
        addr, axi_id, strbs = x["addr"], x["id"], x["strbs"]
        n = len(strbs)
        tag = (
            f"seed={self.plan.seed} kind={x['kind']} awlock=1 len={n} "
            f"strbs={bytes(strbs).hex()} @0x{addr:08x} id={axi_id}"
        )
        for i, v in enumerate(x["pre"]):
            await self._write_word("inbound", addr + i * WORD, v, WORD, axi_id)
        mark = self.mon_m.mark()
        aw: dict = {}
        w: list[tuple[int, int]] = []
        watch = cocotb.start_soon(self._aw_seen(addr, aw))
        drive = cocotb.start_soon(self._drive_strbs(strbs, w))
        ev = self._issue(
            "inbound",
            "W",
            INCR,
            addr,
            beats=n,
            size=WORD,
            axi_id=axi_id,
            data=b"".join(v.to_bytes(WORD, "little") for v in x["data"]),
            lock=1,
        )
        await self._wait(ev, f"exclusive burst write {tag}")
        await drive
        await watch
        await ClockCycles(cocotb.top.clk_i, 2)
        bresp = [b.resp for b in self._beats(self.mon_m, mark, "b", axi_id)]
        beats_ok = w == list(zip(strbs, x["data"]))
        ctrl = (
            f"{tag} seen_awlock={aw.get('awlock', 'none')} seen_awlen={aw.get('awlen', 'none')} "
            f"w_beats={len(w)} w_match={int(beats_ok)} b_beats={len(bresp)}"
        )
        reached = (
            aw.get("awlock") == 1 and aw.get("awlen") == n - 1 and beats_ok and len(bresp) == 1
        )
        if reached:
            self.logger.info("CTRL-SRAM-EXCL-BURST seen: %s", ctrl)
        got = [await self._read_word("inbound", addr + i * WORD, axi_id) for i in range(n)]
        for i, v in enumerate(x["pre"]):
            await self._write_word("inbound", addr + i * WORD, v, WORD, axi_id)
        if not reached:
            msg = f"CTRL-MISSING SRAM-EXCL-BURST: {ctrl}"
            self.logger.error(msg)
            return msg
        # The word of a strobed beat holds either value: no SEP document states
        # whether the SRAM has an exclusive monitor.
        bad = [
            i
            for i, (s, g, old, new) in enumerate(zip(strbs, got, x["pre"], x["data"]))
            if g != old and not (s and g == new)
        ]
        line = (
            f"{tag} bresp={RESP_NAME.get(bresp[0], bresp[0])} expect_bresp=OKAY "
            f"unchanged={sum(g == old for g, old in zip(got, x['pre']))} "
            f"empty_beats={strbs.count(0)} bad_words={bad}"
        )
        if bresp != [OKAY] or bad:
            msg = f"CHK-SRAM-EXCL-BURST FAIL: {line}"
            self.logger.error(msg)
            return msg
        self.logger.info("CHK-SRAM-EXCL-BURST PASS: %s", line)
        self.n_checks += 1
        return None

    async def _excl_walk(self) -> list[str]:
        """Every exclusive leg; returns the failures for the end of the leaf."""
        results = [await self._excl_leg(x) for x in self.plan.excl_legs]
        results += [await self._excl_burst_leg(x) for x in self.plan.excl_bursts]
        return [m for m in results if m]

    async def _lsu_ax_seen(self, ch: str, addr: int, seen: dict) -> None:
        """Record AxLEN, AxQOS and AxLOCK of the first ``ch`` (aw or ar) handshake on
        ``s_axi`` at ``addr``. Bounded by FOLLOW_BOUND clocks; ``seen`` stays empty
        on a timeout.
        """
        top = cocotb.top

        def pin(f: str):
            return self.rd(getattr(top, f"s_axi_{ch}{f}"), allow_unknown=True)

        for _ in range(FOLLOW_BOUND):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if pin("valid") == 1 and pin("ready") == 1 and pin("addr") == addr:
                for f in ("len", "qos", "lock"):
                    seen[f] = pin(f)
                return

    async def _lsu_w_seen(self, beats: int, seen: list) -> None:
        """Record WUSER of each W handshake on ``s_axi`` up to ``beats`` beats or
        WLAST. Bounded by FOLLOW_BOUND clocks per beat.
        """
        top = cocotb.top
        idle = 0
        while len(seen) < beats and idle < FOLLOW_BOUND:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if (
                self.rd(top.s_axi_wvalid, allow_unknown=True) == 1
                and self.rd(top.s_axi_wready, allow_unknown=True) == 1
            ):
                idle = 0
                seen.append(self.rd(top.s_axi_wuser, allow_unknown=True))
                if self.rd(top.s_axi_wlast, allow_unknown=True) == 1:
                    return
            else:
                idle += 1

    async def _lsu_attr_leg(self) -> list[str]:
        """CPU-LSU burst and exclusive pair; returns the failures for the end of the leaf."""
        x = self.plan.lsu
        n, addr, axi_id = x["beats"], x["addr"], x["id"]
        tag = f"seed={self.plan.seed} @0x{addr:08x} len={n} id={axi_id}"
        fails: list[str] = []
        payload = b"".join(v.to_bytes(WORD, "little") for v in x["data"])
        mark = self.mon_s.mark()
        aw: dict = {}
        users: list = []
        watch = cocotb.start_soon(self._lsu_ax_seen("aw", addr, aw))
        wwatch = cocotb.start_soon(self._lsu_w_seen(n, users))
        ev = self._issue(
            "cpu_lsu",
            "W",
            INCR,
            addr,
            beats=n,
            size=WORD,
            axi_id=axi_id,
            data=payload,
            qos=x["qos_w"],
            wuser=x["wuser"],
        )
        await self._wait(ev, f"CPU-LSU INCR write len={n} @0x{addr:08x}")
        await watch
        await wwatch
        ar: dict = {}
        watch = cocotb.start_soon(self._lsu_ax_seen("ar", addr, ar))
        ev = self._issue(
            "cpu_lsu", "R", INCR, addr, beats=n, size=WORD, axi_id=axi_id, qos=x["qos_r"]
        )
        rraw = await self._wait(ev, f"CPU-LSU INCR read len={n} @0x{addr:08x}")
        await watch
        self.model.write(addr, payload)
        ctrl = (
            f"{tag} aw_len={aw.get('len')} aw_qos={aw.get('qos')} ar_len={ar.get('len')} "
            f"ar_qos={ar.get('qos')} w_beats={len(users)} wuser_match={int(users == x['wuser'])}"
        )
        if not (
            aw.get("len") == n - 1
            and ar.get("len") == n - 1
            and aw.get("qos") == x["qos_w"]
            and ar.get("qos") == x["qos_r"]
            and users == x["wuser"]
        ):
            msg = f"CTRL-MISSING SRAM-LSU-ATTR: {ctrl}"
            self.logger.error(msg)
            fails.append(msg)
        else:
            self.logger.info("CTRL-SRAM-LSU-ATTR seen: %s", ctrl)
        self.logger.info(
            "INFO-SRAM-LSU-QOS-USER %s qos_w=0x%x qos_r=0x%x wuser=0x%03x,0x%03x (no SEP "
            "document states a use of AxQOS or WUSER[11:4] at the SRAM)",
            tag,
            x["qos_w"],
            x["qos_r"],
            x["wuser"][0],
            x["wuser"][1],
        )
        await ClockCycles(cocotb.top.clk_i, 2)
        bresp = [b.resp for b in self._beats(self.mon_s, mark, "b", axi_id)]
        rs = self._beats(self.mon_s, mark, "r", axi_id)
        rresp = [b.resp for b in rs]
        rlast = [i for i, b in enumerate(rs) if b.last == 1]
        rd = bytes(getattr(rraw, "data", b"") or b"")
        bad_beats = [
            i
            for i in range(n)
            if rd[i * WORD : (i + 1) * WORD] != payload[i * WORD : (i + 1) * WORD]
        ]
        line = (
            f"{tag} bresp={[RESP_NAME.get(c, c) for c in bresp]} "
            f"rresp_not_okay={sum(1 for c in rresp if c != OKAY)} r_beats={len(rresp)} "
            f"rlast_at={rlast} "
            f"data_bytes={len(rd)} bad_beats={bad_beats[:4]} expect=OKAY,{n} beats"
        )
        if (
            bresp == [OKAY]
            and rresp == [OKAY] * n
            and rlast == [n - 1]
            and len(rd) == n * WORD
            and not bad_beats
        ):
            self.logger.info("CHK-SRAM-LSU-BURST PASS: %s", line)
            self.n_checks += 1
        else:
            msg = f"CHK-SRAM-LSU-BURST FAIL: {line}"
            self.logger.error(msg)
            fails.append(msg)
        msg = await self._lsu_excl_pair()
        if msg:
            fails.append(msg)
        return fails

    async def _lsu_excl_pair(self) -> str | None:
        """CPU-LSU exclusive read then exclusive write of one word, same ID, no
        access to the word between them; returns the failure, else None."""
        x = self.plan.lsu
        addr, axi_id, new = x["excl_addr"], x["excl_id"], x["excl_data"]
        tag = f"seed={self.plan.seed} @0x{addr:08x} id={axi_id}"
        await self._write_word("cpu_lsu", addr, x["excl_pre"], WORD, axi_id)
        ar: dict = {}
        watch = cocotb.start_soon(self._lsu_ax_seen("ar", addr, ar))
        ev = self._issue("cpu_lsu", "R", INCR, addr, beats=1, size=WORD, axi_id=axi_id, lock=1)
        rraw = await self._wait(ev, f"CPU-LSU exclusive read @0x{addr:08x}")
        await watch
        aw: dict = {}
        watch = cocotb.start_soon(self._lsu_ax_seen("aw", addr, aw))
        ev = self._issue(
            "cpu_lsu",
            "W",
            INCR,
            addr,
            beats=1,
            size=WORD,
            axi_id=axi_id,
            data=new.to_bytes(WORD, "little"),
            lock=1,
        )
        wraw = await self._wait(ev, f"CPU-LSU exclusive write @0x{addr:08x}")
        await watch
        got = await self._read_word("cpu_lsu", addr, axi_id)
        self.model.write(addr, got.to_bytes(WORD, "little"))
        ctrl = f"{tag} arlock={ar.get('lock')} awlock={aw.get('lock')}"
        if not (ar.get("lock") == 1 and aw.get("lock") == 1):
            msg = f"CTRL-MISSING SRAM-LSU-EXCL: {ctrl}"
            self.logger.error(msg)
            return msg
        self.logger.info("CTRL-SRAM-LSU-EXCL seen: %s", ctrl)
        rcode = worst_resp(getattr(rraw, "resp", None))
        bcode = worst_resp(getattr(wraw, "resp", None))
        rd = int.from_bytes(bytes(getattr(rraw, "data", b"") or b"")[:WORD], "little")
        line = (
            f"{tag} pre={_w(x['excl_pre'])} rdata={_w(rd)} rresp={RESP_NAME.get(rcode, rcode)} "
            f"wdata={_w(new)} bresp={RESP_NAME.get(bcode, bcode)} readback={_w(got)} "
            "expect=rdata==pre,rresp in OKAY|EXOKAY,bresp==rresp,readback==wdata"
        )
        ok = rd == x["excl_pre"] and rcode in (OKAY, EXOKAY) and bcode == rcode and got == new
        if not ok:
            msg = f"CHK-SRAM-LSU-EXCL FAIL: {line}"
            self.logger.error(msg)
            return msg
        self.logger.info("CHK-SRAM-LSU-EXCL PASS: %s", line)
        self.n_checks += 1
        return None

    async def _sram_pass(self, point: int, cell: int) -> None:
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        set_sram_access_pass(point, cell, self.logger)
        await ClockCycles(clk, 2)
        set_sram_access_pass(0, log=self.logger)

    async def _strb_walk(self) -> None:
        """Every strobe leg; the leaf fails once after the last leg, naming each failure."""
        legs = self.plan.strb_legs
        fails: list[str] = []
        open_graded_window(TEST, self.logger)
        for x in legs:
            msg = await self._strb_leg(x)
            if msg is not None:
                fails.append(msg)
            elif x["kind"] == "walk":
                await self._sram_pass(1, x["strb"])
        close_graded_window(self.logger)
        if fails:
            raise AssertionError(
                f"CHK-SRAM-STRB FAIL: {len(fails)} of {len(legs)} legs: " + " | ".join(fails)
            )
        self.logger.info(
            "CHK-SRAM-STRB PASS: legs=%d walk=%d order=%s sparse=%s",
            len(legs),
            sum(x["kind"] == "walk" for x in legs),
            ",".join(f"0x{x['strb']:02x}" for x in legs if x["kind"] == "walk"),
            ",".join(f"0x{x['strb']:02x}" for x in legs if x["kind"] == "sparse"),
        )
        self.n_checks += 1

    async def _sparse_walk(self) -> None:
        """One strobe leg per non-contiguous strobe 0x10-0xFF; window closed."""
        legs = self.plan.sparse_walk_legs
        fails: list[str] = []
        for x in legs:
            msg = await self._strb_leg(x)
            if msg is not None:
                fails.append(msg)
        if fails or len(legs) != N_SPARSE_WALK:
            raise AssertionError(
                f"CHK-SRAM-STRB FAIL: sparse_walk {len(fails)} of {len(legs)} legs "
                f"(want {N_SPARSE_WALK}): " + " | ".join(fails)
            )
        self.logger.info(
            "CHK-SRAM-STRB PASS: sparse_walk legs=%d strobes=0x10..0xFF non-contiguous order=%s",
            len(legs),
            ",".join(f"0x{x['strb']:02x}" for x in legs),
        )
        self.n_checks += 1

    async def _flip_leg(self) -> None:
        f = self.plan.flip
        seed, addr, value, axi_id = self.plan.seed, f["addr"], f["value"], f["id"]
        mask = 1 << f["bit"]
        clk = cocotb.top.clk_i
        widx = (addr - SRAM_BASE) // WORD
        clean = sram_ecc_word(value)
        await self._write_word("inbound", addr, value, WORD, axi_id)
        word = sram_array()[widx]
        await RisingEdge(clk)
        await ReadOnly()
        before = self.rd(word)
        await FallingEdge(clk)
        word.value = before ^ mask
        await RisingEdge(clk)
        await ReadOnly()
        after = self.rd(word)
        fields = (
            f"seed={seed} @0x{addr:08x} bit={f['bit']} before=0x{before:018x} "
            f"backdoor=0x{after:018x} expect=0x{clean ^ mask:018x}"
        )
        if before != clean or after != clean ^ mask:
            msg = f"CTRL-MISSING SRAM-FLIP: {fields}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-SRAM-FLIP seen: %s", fields)
        check_tap_width(cocotb.top.sep_ras_probe_o)
        ras = SepBitWatch(
            cocotb.top.sep_ras_probe_o,
            {b: ras_bit(b) for b in ("sram_ecc_ce", "sram_ecc_ue")},
            name="sep_ras_probe_o",
        ).start()
        await RisingEdge(clk)
        ras_mark = ras.mark()
        tap_mark = self.sram_tap.mark()
        macro_mark = self.macro_tap.mark()
        code, rd = await self._single("inbound", "R", addr, WORD, axi_id=axi_id)
        await ClockCycles(clk, SETTLE_CYCLES)
        await ReadOnly()
        healed = self.rd(word)
        ce_rises = ras.rises_since(ras_mark, "sram_ecc_ce")
        ue_rises = ras.rises_since(ras_mark, "sram_ecc_ue")
        await RisingEdge(clk)
        await ras.stop()
        rdata = int.from_bytes(rd, "little") if len(rd) == WORD else None
        memif = [
            "X" if b.rdata is None else _w(b.rdata) for b in self.sram_tap.since(tap_mark, "rsp")
        ]
        macro = [b.fmt() for b in self.macro_tap.since(macro_mark, "req")]
        line = (
            f"seed={seed} @0x{addr:08x} bit={f['bit']} written={_w(value)} "
            f"stored=0x{after:018x} resp={RESP_NAME.get(code, code)} "
            f"rdata={'none' if rdata is None else _w(rdata)} expect={_w(value)} "
            f"sram_ecc_ce_rises={ce_rises} sram_ecc_ue_rises={ue_rises} after_read=0x{healed:018x} "
            f"expect_after=0x{clean:018x} memif_rdata=[{','.join(memif)}] "
            f"macro_reqs=[{', '.join(macro)}]"
        )
        await self._write_word("inbound", addr, value, WORD, axi_id)
        if code != OKAY or rdata != value or ce_rises != 1 or ue_rises != 0 or healed != clean:
            msg = f"CHK-SRAM-FLIP FAIL: {line}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CHK-SRAM-FLIP PASS: %s", line)
        self.n_checks += 1
        await self._leg_pass("sram_macro_bit_flip")

    # ---- long mixed stream ------------------------------------------------------------
    async def _stream(self) -> None:
        c = self.plan
        rng = c.stream_rng
        model = self.model

        def held(a: int) -> bool:
            return all(a + i in model.mem for i in range(WORD))

        pool = sorted(
            a for a in {k - k % WORD for k in model.mem} if held(a) and a not in c.stream_avoid
        )
        if not pool:
            raise AssertionError("CHK-SRAM-STREAM FAIL: no word held in full before the stream")
        written: list[int] = []
        written_set: set[int] = set()
        bad: list[str] = []
        n = Counter()
        lsu_sizes = iter(c.stream_lsu_sizes)

        def note(what: str, code: int, got: bytes | None = None, exp: bytes | None = None):
            if code != OKAY or got != exp:
                bad.append(
                    f"{what} resp={RESP_NAME.get(code, code)}"
                    + ("" if exp is None else f" read={got.hex()} want={exp.hex()}")
                )

        for m, kind in c.stream_ops:
            axi_id = rng.choice(S_IDS) if m == "cpu_lsu" else rng.choice(M_IDS)
            if kind == "R":
                src = written if written and rng.randrange(4) else pool
                addr = rng.choice(src)
                code, rd = await self._single(m, "R", addr, WORD, axi_id=axi_id)
                note(
                    f"{m} R id={axi_id} @0x{addr:08x}",
                    code,
                    rd,
                    model.span(addr, WORD).to_bytes(WORD, "little"),
                )
                n["graded_reads"] += 1
                continue
            if kind == "WN":
                addr = SRAM_BASE + rng.randrange(N_WORDS) * WORD
                while addr in c.stream_avoid or held(addr):
                    addr = SRAM_BASE + rng.randrange(N_WORDS) * WORD
                new = rng.getrandbits(64).to_bytes(WORD, "little")
                code, _ = await self._single(m, "W", addr, WORD, axi_id=axi_id, data=new)
                note(f"{m} W full id={axi_id} @0x{addr:08x}", code)
                model.write(addr, new)
                pool.append(addr)
                n["new_writes"] += 1
            else:
                addr = rng.choice(pool)
                stored = model.span(addr, WORD).to_bytes(WORD, "little")
                new = bytes(b ^ rng.randrange(1, 256) for b in stored)
                if m == "inbound":
                    strb = rng.randrange(1, 256)
                    seen: dict = {}
                    drive = cocotb.start_soon(self._drive_strb(strb, seen))
                    ev = self._issue(
                        "inbound", "W", INCR, addr, beats=1, size=WORD, axi_id=axi_id, data=new
                    )
                    raw = await self._wait(ev, f"stream strobed write @0x{addr:08x}")
                    await drive
                    what = f"inbound W wstrb=0x{strb:02x} id={axi_id} @0x{addr:08x}"
                    note(what, worst_resp(getattr(raw, "resp", None)))
                    if seen.get("wstrb") != strb or seen.get("wdata") != int.from_bytes(
                        new, "little"
                    ):
                        bad.append(f"{what}: the W beat carried wstrb={seen.get('wstrb')}")
                    for i in range(WORD):
                        if strb >> i & 1:
                            model.write(addr + i, new[i : i + 1])
                    n["strobed_inbound"] += 1
                else:
                    size = next(lsu_sizes)
                    off = rng.randrange(WORD // size) * size
                    chunk = new[off : off + size]
                    code, _ = await self._single(
                        "cpu_lsu", "W", addr + off, size, axi_id=axi_id, data=chunk
                    )
                    note(f"cpu_lsu W size={size} id={axi_id} @0x{addr + off:08x}", code)
                    model.write(addr + off, chunk)
                    n["lsu_held"] += 1
                    n["lsu_narrow"] += size < WORD
            if addr not in written_set:
                written_set.add(addr)
                written.append(addr)
        for addr in written:
            m = rng.choice(MASTERS)
            axi_id = rng.choice(S_IDS) if m == "cpu_lsu" else rng.choice(M_IDS)
            code, rd = await self._single(m, "R", addr, WORD, axi_id=axi_id)
            note(
                f"re-read {m} id={axi_id} @0x{addr:08x}",
                code,
                rd,
                model.span(addr, WORD).to_bytes(WORD, "little"),
            )
            n["reread_words"] += 1
        per = len(MASTERS)
        plan_ok = (
            n["graded_reads"] == per * STREAM_READS
            and n["new_writes"] == per * STREAM_NEW_WRITES
            and n["strobed_inbound"] == STREAM_HELD_WRITES
            and n["lsu_held"] == STREAM_HELD_WRITES
            and n["lsu_narrow"] > 0
            and n["reread_words"] == len(written) > 0
        )
        writes = n["new_writes"] + n["strobed_inbound"] + n["lsu_held"]
        line = (
            f"accesses={len(c.stream_ops)} writes={writes} "
            f"reads={n['graded_reads']} graded_reads={n['graded_reads']} "
            f"strobed_inbound={n['strobed_inbound']} lsu_held={n['lsu_held']} "
            f"lsu_narrow={n['lsu_narrow']} reread_words={n['reread_words']} "
            f"start_pool={len(pool) - n['new_writes']} mismatches={len(bad)}"
        )
        if bad or not plan_ok:
            msg = f"CHK-SRAM-STREAM FAIL: {line} plan_ok={int(plan_ok)} " + "; ".join(bad[:6])
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CHK-SRAM-STREAM PASS: %s", line)
        self.n_checks += 1

    # ---- two masters outstanding ---------------------------------------------------
    @staticmethod
    def _intervals(beats) -> list[tuple[int, int]]:
        """[request clock, last-response clock) of each transaction in ``beats``.

        Per ID, the k-th AR pairs with the k-th R beat with RLAST and the k-th
        AW with the k-th B beat."""
        out = []
        for req_ch, done in (
            ("ar", lambda b: b.ch == "r" and b.last == 1),
            ("aw", lambda b: b.ch == "b"),
        ):
            ids = {b.axi_id for b in beats if b.ch == req_ch}
            for i in ids:
                reqs = [b.clk for b in beats if b.ch == req_ch and b.axi_id == i]
                ends = [b.clk for b in beats if done(b) and b.axi_id == i]
                out += list(zip(reqs, ends))
        return out

    @classmethod
    def _same_id_peak(cls, beats) -> int:
        """Peak count of outstanding requests that share one ID on one request channel."""
        return max(
            (
                cls._depth_peak([b for b in beats if b.ch in chans and b.axi_id == i])
                for chans in (("ar", "r"), ("aw", "b"))
                for i in {b.axi_id for b in beats if b.ch == chans[0]}
            ),
            default=0,
        )

    def _grade_port(self, m: str, mon: SepAxiChanMon, mark, mine) -> list[str]:
        """Response grades of one port for CHK-SRAM-XOUT and CHK-SRAM-BHOLD.

        ``mine`` is (burst, completion) in issue order."""
        beats = mon.since(mark)
        bad: list[str] = []
        for b, raw in mine:
            code = worst_resp(getattr(raw, "resp", None))
            if code != OKAY:
                bad.append(f"{m} {b.fmt()} resp={RESP_NAME.get(code, code)}")
            if b.op == "R":
                got = bytes(getattr(raw, "data", b"") or b"")
                exp = bytes(self.model.mem[b.addr + i] for i in range(b.nbytes))
                if got != exp:
                    bad.append(f"{m} {b.fmt()} data {got.hex()} expected {exp.hex()}")
        reads = [b for b, _ in mine if b.op == "R"]
        writes = [b for b, _ in mine if b.op == "W"]
        want_r = Counter()
        for b in reads:
            want_r[b.axi_id] += b.beats
        got_r = Counter(x.axi_id for x in beats if x.ch == "r")
        want_b = Counter(b.axi_id for b in writes)
        got_b = Counter(x.axi_id for x in beats if x.ch == "b")
        if got_r != want_r or got_b != want_b:
            bad.append(
                f"{m} response IDs R={dict(got_r)} B={dict(got_b)}, issued "
                f"R={dict(want_r)} B={dict(want_b)}"
            )
        bad += [
            f"{m} {x.ch.upper()} beat id={x.axi_id} "
            f"resp={RESP_NAME.get(x.resp, x.resp)} clk={x.clk}"
            for x in beats
            if x.ch in ("r", "b") and x.resp != OKAY
        ]
        for i in want_r:
            want = [bit for b in reads if b.axi_id == i for bit in [0] * (b.beats - 1) + [1]]
            got = [x.last for x in beats if x.ch == "r" and x.axi_id == i]
            if got != want:
                bad.append(f"{m} id={i} RLAST order {got}, issue order {want}")
        aw = [x for x in beats if x.ch == "aw"]
        wb = [x.clk for x in beats if x.ch == "w"]
        if [x.axi_id for x in aw] != [b.axi_id for b in writes] or len(wb) != sum(
            b.beats for b in writes
        ):
            bad.append(
                f"{m} AW IDs {[x.axi_id for x in aw]} and {len(wb)} W beats, issued "
                f"{[b.axi_id for b in writes]} with {sum(b.beats for b in writes)} beats"
            )
        else:
            wlast, pos = [], 0
            for b in writes:
                pos += b.beats
                wlast.append(wb[pos - 1])
            for i in want_b:
                reqs = [max(x.clk, wl) for x, wl in zip(aw, wlast) if x.axi_id == i]
                bclk = [x.clk for x in beats if x.ch == "b" and x.axi_id == i]
                if len(bclk) != len(reqs) or any(bc <= rq for bc, rq in zip(bclk, reqs)):
                    bad.append(f"{m} id={i} B clocks {bclk} do not follow AW/W-last {reqs}")
        return bad

    async def _xout(self) -> None:
        c = self.plan
        clk = cocotb.top.clk_i
        seed = c.seed
        for m, b, prime in c.xout:
            if b.op != "R":
                continue
            ev = self._issue(
                m, "W", INCR, b.addr, beats=b.beats, size=WORD, axi_id=b.axi_id, data=prime
            )
            raw = await self._wait(ev, f"CHK-SRAM-XOUT prime {m} {b.fmt()}")
            code = worst_resp(getattr(raw, "resp", None))
            if code != OKAY:
                raise AssertionError(
                    f"CHK-SRAM-XOUT FAIL: prime write {m} {b.fmt()} answered "
                    f"{RESP_NAME.get(code, code)}, expected OKAY"
                )
            self.model.write(b.addr, prime)
        await ClockCycles(clk, SETTLE_CYCLES)
        offset = self.mon_s.clk - self.mon_m.clk
        mark_s, mark_m = self.mon_s.mark(), self.mon_m.mark()
        evs = [
            self._issue(
                m, b.op, INCR, b.addr, beats=b.beats, size=b.size, axi_id=b.axi_id, data=b.data
            )
            for m, b, _ in c.xout
        ]
        raws = [
            await self._wait(ev, f"CHK-SRAM-XOUT {m} {b.fmt()}")
            for (m, b, _), ev in zip(c.xout, evs)
        ]
        await ClockCycles(clk, SETTLE_CYCLES)
        bad: list[str] = []
        ports = (("cpu_lsu", self.mon_s, mark_s), ("inbound", self.mon_m, mark_m))
        for m, mon, mark in ports:
            mine = [(b, raw) for (mm, b, _), raw in zip(c.xout, raws) if mm == m]
            bad += self._grade_port(m, mon, mark, mine)
        for _m, b, _p in c.xout:
            if b.op == "W":
                self.model.write(b.addr, b.data)
        # Overlap and depth, on the s_axi clock count.
        s_beats = self.mon_s.since(mark_s)
        m_beats = [dataclasses.replace(x, clk=x.clk + offset) for x in self.mon_m.since(mark_m)]
        s_busy = {t for lo, hi in self._intervals(s_beats) for t in range(lo, hi)}
        m_busy = {t for lo, hi in self._intervals(m_beats) for t in range(lo, hi)}
        both = sorted(s_busy & m_busy)
        ids = {
            p: sorted({x.axi_id for x in beats if x.ch in ("ar", "aw")})
            for p, beats in (("si", m_beats), ("lsu", s_beats))
        }
        self.logger.info(
            "INFO-SRAM-XOUT-DEPTH seed=%d si_peak=%d lsu_peak=%d both_peak=%d si_ids=%s "
            "lsu_ids=%s overlap_clocks=%d clk_offset=%d",
            seed,
            self._depth_peak(m_beats),
            self._depth_peak(s_beats),
            self._depth_peak(s_beats + m_beats),
            ids["si"],
            ids["lsu"],
            len(both),
            offset,
        )
        same = {"lsu": self._same_id_peak(s_beats), "si": self._same_id_peak(m_beats)}
        if not both or min(same.values()) < 2:
            msg = (
                f"CTRL-SRAM-XOUT FAIL: seed={seed} overlap_clocks={len(both)} (s_axi busy "
                f"{len(s_busy)} clocks, m_axi busy {len(m_busy)} clocks), same-ID peak "
                f"lsu={same['lsu']} si={same['si']}; want a clock with a request of each master "
                f"outstanding and two same-ID requests outstanding together on each port"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-SRAM-XOUT PASS: seed=%d overlap_clocks=%d first=%d last=%d (s_axi clock count) "
            "same_id_peak lsu=%d si=%d",
            seed,
            len(both),
            both[0],
            both[-1],
            same["lsu"],
            same["si"],
        )
        # Every written word reads back on both masters.
        for m, b, _ in c.xout:
            if b.op != "W":
                continue
            for w in words_of(beat_addrs(b.burst, b.addr, b.beats, b.size), WORD):
                for rm in MASTERS:
                    got = await self._read_word(rm, w, 1)
                    if got != self.model.word(w):
                        bad.append(
                            f"read-back {rm} @0x{w:08x} {_w(got)} expected {_w(self.model.word(w))}"
                        )
        n_si = sum(m == "inbound" for m, _, _ in c.xout)
        line = (
            f"seed={seed} si_reqs={n_si} lsu_reqs={len(c.xout) - n_si} "
            f"reads={sum(b.op == 'R' for _, b, _ in c.xout)} "
            f"writes={sum(b.op == 'W' for _, b, _ in c.xout)}"
        )
        if bad:
            msg = f"CHK-SRAM-XOUT FAIL: {line} " + "; ".join(bad[:6])
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CHK-SRAM-XOUT PASS: %s resp=OKAY id_route=1 same_id_order=1 data_match=1 "
            "readback_both=1",
            line,
        )
        self.n_checks += 1

    # ---- write responses held at the master ----------------------------------------
    async def _bhold_master(self, m: str, neg: str) -> tuple[bool, list[str]]:
        """Hold BREADY of ``m`` until a response waits at the SRAM, then release it.

        Returns whether the backpressure reached the SRAM target, and the
        CHK-SRAM-BHOLD mismatches.
        """
        clk = cocotb.top.clk_i
        n_ids, _rounds = BHOLD[m]
        other = next(o for o in MASTERS if o != m)
        mon, omon, tap = self._mon(m), self._mon(other), self.sram_tap
        rd_addr, rd_value = self.plan.bhold_read[m]
        await self._write_word(other, rd_addr, rd_value, WORD, 1)
        t0 = omon.clk
        idle_word = await self._read_word(other, rd_addr, 1)
        rd_idle = omon.clk - t0
        ops = [b for b, _ in self.plan.bhold[m]]
        for b, pre in self.plan.bhold[m]:
            await self._write_word(m, b.addr - b.addr % WORD, pre, WORD, b.axi_id)
        issue = [(b, b.data) for b in ops]
        if neg == "dup":
            issue.append(issue[0])
        elif neg == "data":
            issue[0] = (ops[0], bytes(v ^ 0xFF for v in ops[0].data))

        hold = SepAxiReadyHold(self, mon.prefix)
        await RisingEdge(clk)
        mark, tap_mark = mon.mark(), tap.mark()
        stall0 = mon.waiting_clocks("b")
        try:
            if neg != "nohold":
                hold.hold("b")
            evs = [
                self._issue(m, "W", INCR, b.addr, beats=1, size=b.size, axi_id=b.axi_id, data=data)
                for b, data in issue
            ]
            last, quiet = (0, 0), 0
            while quiet < BHOLD_QUIET:
                await FallingEdge(clk)
                if mon.clk - mark.clk > FOLLOW_BOUND:
                    raise AssertionError(
                        f"CTRL-SRAM-BHOLD FAIL: {m} did not come to rest within "
                        f"{FOLLOW_BOUND} clocks with BREADY held"
                    )
                now = (len(mon.since(mark)), len(tap.since(tap_mark)))
                quiet = quiet + 1 if now == last and tap.count(tap_mark, "rsp") else 0
                last = now
            done = tap.count(tap_mark, "rsp")
            accepted = mon.count(mark, "aw")
            omark, rd_mark = omon.mark(), tap.mark()
            rd_ev = self._issue(other, "R", INCR, rd_addr, beats=1, size=WORD, axi_id=1)
            rd_wait = BHOLD_READ_MARGIN * rd_idle
            await ClockCycles(clk, rd_wait)
            await FallingEdge(clk)
            taken = mon.count(mark, "b")
            b_waits = mon.valid_waiting("b")
            stall = mon.waiting_clocks("b") - stall0
            held = mon.clk - mark.clk
            rd_accepted = len(self._beats(omon, omark, "ar", 1))
            rd_answered = len(self._beats(omon, omark, "r", 1))
            sram_reqs = tap.count(rd_mark, "req")
        finally:
            hold.release_all()
        raw = await self._wait(rd_ev, f"CTRL-SRAM-BHOLD {other} read after the release of {m}")
        rd_code = worst_resp(getattr(raw, "resp", None))
        rd_word = int.from_bytes(bytes(getattr(raw, "data", b"") or b""), "little")
        ctrl_ok = (
            taken == 0
            and b_waits
            and rd_accepted == 1
            and rd_answered == 0
            and sram_reqs == 0
            and rd_code == OKAY
            and idle_word == rd_word == rd_value
        )
        line = (
            f"seed={self.plan.seed} master={m} writes={len(ops)} ids={n_ids} "
            f"aw_accepted={accepted} sram_writes_done={done} "
            f"b_taken={taken} bvalid_waits={int(b_waits)} bvalid_wait_clocks={stall} "
            f"hold_clocks={held} read_master={other} read_addr=0x{rd_addr:08x} "
            f"read_idle_clocks={rd_idle} read_watch_clocks={rd_wait} "
            f"read_accepted={rd_accepted} read_answered={rd_answered} sram_reqs={sram_reqs} "
            f"read_after_release={RESP_NAME.get(rd_code, rd_code)} "
            f"read_idle_word={_w(idle_word)} read_word={_w(rd_word)} exp_word={_w(rd_value)}"
        )
        if ctrl_ok:
            self.logger.info("CTRL-SRAM-BHOLD PASS: %s", line)
        else:
            self.logger.error(
                "CTRL-SRAM-BHOLD FAIL: %s; want b_taken=0, bvalid_waits=1, read_accepted=1, "
                "read_answered=0, sram_reqs=0 and both reads OKAY with exp_word",
                line,
            )

        raws = [
            await self._wait(ev, f"CHK-SRAM-BHOLD {m} {b.fmt()}") for (b, _), ev in zip(issue, evs)
        ]
        bad = self._grade_port(m, mon, mark, list(zip(ops, raws)))
        for b in ops:
            self.model.write(b.addr, b.data)
        for b in ops:
            w = b.addr - b.addr % WORD
            for rm in MASTERS:
                got = await self._read_word(rm, w, 1)
                if got != self.model.word(w):
                    bad.append(
                        f"{m} {b.fmt()} read-back {rm} {_w(got)} expected {_w(self.model.word(w))}"
                    )
        n_b = mon.count(mark, "b")
        if n_b != len(ops):
            bad.append(f"{m} {n_b} B beats after the read-back for {len(ops)} writes")
        return ctrl_ok, bad

    async def _bhold(self) -> None:
        neg = cocotb.plusargs.get(NEG_BHOLD, "off")
        if neg not in ("off", "dup", "data", "nohold"):
            raise AssertionError(f"+{NEG_BHOLD}={neg}: want dup, data or nohold")
        self.logger.info("NEG-CONTROL sram_bhold=%s", neg)
        fails = []
        for m in BHOLD:
            ctrl_ok, bad = await self._bhold_master(m, neg)
            if not ctrl_ok:
                fails.append(f"CTRL-SRAM-BHOLD FAIL: master={m}")
            if bad:
                msg = f"CHK-SRAM-BHOLD FAIL: seed={self.plan.seed} master={m} " + "; ".join(bad[:6])
                self.logger.error(msg)
                fails.append(msg)
        if fails:
            raise AssertionError(" | ".join(fails))
        self.logger.info(
            "CHK-SRAM-BHOLD PASS: seed=%d %s resp=OKAY b_per_write=1 id_route=1 readback_both=1",
            self.plan.seed,
            " ".join(f"{m}_writes={len(ops)}" for m, ops in self.plan.bhold.items()),
        )
        self.n_checks += 1

    # ---- scenario ------------------------------------------------------------------
    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        plan = _Cfg(seed)
        self.plan = plan
        for line in plan.draw_lines():
            self.logger.info("DRAW %s", line)
        self.logger.info(
            "ENV bounds: access=%d ns reset_follow=%d clk follow=%d clk quiet=%d clk",
            ACCESS_NS,
            RESET_BOUND,
            FOLLOW_BOUND,
            QUIET_CYCLES,
        )
        self.n_checks = 0
        self.model = SepSramByteModel()

        await self.bring_up_no_cpu()
        self.mon_s = SepAxiChanMon("s_axi").start()
        self.mon_m = SepAxiChanMon("m_axi").start()
        await ClockCycles(cocotb.top.clk_i, 2)

        await self._filter()
        self.reach_ok = False
        await self._reach()
        self.reach_ok = True
        await self._outstanding()
        for r in plan.refuse:
            await self._refuse_case(r)
        for m, burst, addr, value, axi_id in plan.single:
            await self._single_case(m, burst, addr, value, axi_id)
        await self._stream()
        await self._xout()

        self.sram_tap = SepFabricTap("PR-SRAM").start()
        self.macro_tap = SepFabricTap("PR-SRAM-MACRO").start()
        await self._bhold()
        await self._strb_walk()
        await self._sparse_walk()
        excl_fails = await self._excl_walk()
        excl_fails += await self._lsu_attr_leg()
        await self._flip_leg()
        await self.macro_tap.stop()
        windows = await self._measure()
        for path in plan.paths:
            await self._otf(path, windows[path])
        close_graded_window(self.logger)
        # The inbound filter entry is in the sep_reset_n domain, which rst_ni
        # resets (hw/sys/sep/doc/clk_rst.adoc), so each reset leg programs it again.
        await self._filter()
        for path in plan.otf_refuse_paths:
            await self._otf_refuse(path)
        await self.sram_tap.stop()
        await self.mon_s.stop()
        await self.mon_m.stop()
        if excl_fails:
            raise AssertionError(" | ".join(excl_fails))
        self.result_pass(TEST, seed, self.n_checks)
