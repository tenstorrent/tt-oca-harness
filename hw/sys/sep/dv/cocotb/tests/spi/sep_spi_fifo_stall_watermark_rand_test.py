# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SPI host FIFO stalls, watermarks, queue depths and full/empty flags in STATUS.

RANDOMIZED. Drives the SPI host registers over the CPU-LSU splice and samples
the pad ports ``spi_sck_o`` and ``spi_cs_n_o`` on each core clock
(``env/sep_spi_pad_sampler.py``). The contract is the CONTROL, STATUS,
INTR_STATE and EVENT_ENABLE registers of
``vendor/lowRISC/opentitan/overlay/regs/spi_controller/regs/gen/adoc/spi_controller.adoc``.

Every seed runs the legs below once at each lane width x1, x2 and x4
(COMMAND.SPEED 0, 1, 2), in a seeded order. The TX watermark leg has no
segment and runs once. The TX and RX FIFO depths are found at run time from
STATUS (at the first width), graded by CHK-SPI-DEPTH-TX and CHK-SPI-DEPTH-RX,
and size the stimulus.

Depth sources: the SEP SPI host is the unmodified OpenTitan IP
(``doc/trm/src/revision.adoc:191``; "The SEP SPI host is the unmodified
OpenTitan SPI Host.", ``doc/programmer/src/sep-programming.adoc:836``). The
OpenTitan SPI_HOST features give the FIFO sizes: "288 bytes for TX data, 256
bytes for RX data"
(``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/README.md:26``), that is
72 TX words and 64 RX words, the ``TxDepth`` and ``RxDepth`` parameters of
``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/data/spi_host.hjson:93-107``
("The size of the Tx FIFO (in words)", "The size of the Rx FIFO (in words)").
The command queue size is the ``CmdDepth`` parameter of the same file ("The
size of the Cmd FIFO (one segment descriptor per entry)", 4). The OpenTitan
SPI_HOST theory of operation is
``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/theory_of_operation.md``.

Data. The lane responder (``env/sep_spi_lane_responder.py``, plusarg
``+sep_spi_four_lane``) drives seeded bytes on the response lanes in every Rx
segment; Tx words are seeded. The shared SPI monitor
(``env/sep_spi_wire_monitor.py``) decodes every frame from the pad taps, and
the scoreboard (``env/sep_spi_scoreboard.py``) grades each frame of each leg
at its width: Tx bytes queued against the wire decode; Rx bytes driven against
the wire decode and the RXDATA words the DUT delivered. SEP sets
``ByteOrder = 1`` (``spi_controller.rdl:124-127``), so the first wire byte is
bits 7:0 of a TXDATA or RXDATA word (``theory_of_operation.md:415-419``); one
``SepSpiByteOrder`` (``env/sep_spi_lane_responder.py``) grades every Tx and Rx
data word of the leaf in that order, and CHK-SPI-BYTEORDER grades it once per
leaf with STATUS.BYTEORDER = 1. Each width also runs one Tx and one Rx data
frame of seeded length.

Monitor sessions. The monitor runs from the first segment to the end, except
across each SW_RST abort: it stops before the aborted segment starts and restarts
after the abort, so it never sees a frame cut on purpose.

Checkers:
  CHK-SPI-TXSTALL  An active Tx segment that waits for TX data shows TXSTALL=1
                   and no sck edge in a stall window of 8 sck periods. After the
                   rest of the words arrive TXSTALL reads 0 and the segment ends
                   with 4*m*8/lanes sck cycles. Control: the same segment with
                   every word written first reads TXSTALL=0 in each STATUS read
                   taken while chip select is low, and at least one such read
                   exists. The stall window counts sck periods at the CLKDIV
                   that CONFIGOPTS reads back after each write, else
                   CTRL-MISSING (CTRL-SPI-CLKDIV logs the value).
  CHK-SPI-RXSTALL  An Rx segment of 1032 bytes with no RXDATA read reaches
                   RXFULL=1 and RXSTALL=1; no sck edge appears in the stall
                   window and RXQD does not move. The drain then delivers all
                   258 words and the segment ends. Control: sck toggles before
                   RXFULL.
  CHK-SPI-WM       TXWM reads 0 at TX_WATERMARK 0 and 1 at the TX depth plus 1,
                   at each graded occupancy q (0, 1, Wt-1, Wt and the TX
                   depth). RXWM equals
                   (RXQD >= RX_WATERMARK) one below and one above RX_WATERMARK
                   0, 1 and a drawn mid value, and reads 0 when a drain takes
                   RXQD to RX_WATERMARK minus 1. Control: TX_WATERMARK 1 with
                   TXQD 0 gives TXWM=1. Control: CONTROL reads back each
                   RX_WATERMARK value the leg writes before its RXWM reads,
                   else CTRL-MISSING. At the drawn control watermark Wt (1, a
                   mid value or the TX depth) TXWM equals (q < Wt) at each
                   occupancy q: TXWM "If high, the amount of data in the TX
                   FIFO has fallen below the level of CONTROL.TX_WATERMARK
                   words" (spi_host.hjson:282).
  CHK-SPI-WM-EQ    RXWM reads 1 when the drain after the RX_WATERMARK plus 1
                   segment takes RXQD to RX_WATERMARK (0, 1 and the mid value,
                   per width): the RX watermark is reached at a depth of
                   RX_WATERMARK words
                   (``vendor/lowRISC/opentitan/overlay/regs/spi_controller/regs/spi_controller.rdl:60-62``),
                   and STATUS.RXWM is high when the RX FIFO holds "greater
                   than or equal to" RX_WATERMARK words
                   (``spi_controller.rdl:118-119``), so RXWM sets at RXQD >=
                   RX_WATERMARK. One PASS line per
                   watermark; a drain that never reaches RXQD = RX_WATERMARK
                   fails. INFO-SPI-WM logs the same read.
  CHK-SPI-QD       With ACTIVE=0 each RXDATA read lowers RXQD by 1. TXFULL is
                   set with ACTIVE=1 during a Tx segment of twice the TX depth
                   in words, and that segment ends with every sck cycle. An Rx
                   segment of exactly the RX depth sets RXFULL; one more 4-byte
                   segment does not raise RXQD above the depth; the drain
                   count after it is logged (INFO-SPI-RX-EXTRA: no source states
                   a count). TXFULL/TXEMPTY and RXFULL/RXEMPTY
                   are never set together in any STATUS read; each of the four
                   flags is set in at least one read (control). In each
                   STATUS read with ACTIVE=0 of the per-width legs and of the
                   TX watermark leg, TXFULL = (TXQD == 73), TXEMPTY =
                   (TXQD == 0), RXFULL = (RXQD == 64) and RXEMPTY =
                   (RXQD == 0): the flags say that the FIFO "is full" or "is
                   empty" (spi_host.hjson:262-298), and the counts are exact
                   when not active (spi_host.hjson:324-335). Control: at least
                   one such read per width has 0 < RXQD < 64 while the FIFO
                   drains from RXFULL=1, so an RXFULL that stays set fails.
  CHK-SPI-QD-IDLE  Each STATUS read with ACTIVE=0 at a known FIFO content
                   shows TXQD and RXQD equal to the words in each FIFO: after
                   the COMMAND write of the TX stall leg (0 and 0), after each
                   idle Rx segment of the RX depth search and the RX
                   watermark leg (0 and r), after the RX-full idle segment
                   (0 and R), and after the extra 4-byte Rx segment behind the
                   full RX FIFO (0 and R: no RXDATA read and no TXDATA write
                   since, and a full FIFO of RxDepth words takes no more;
                   spi_host.hjson:98-101). A segment that stalls on the full
                   FIFO holds ACTIVE=1, so that read is graded only when the
                   segment ended with ACTIVE=0; INFO-SPI-QD-EXTRA logs per
                   width whether it was graded. RXQD/TXQD give "how many unread/unsent 32-bit
                   words are currently in the RX/TX FIFO"; only "When active"
                   may they under- or overestimate (spi_host.hjson:324-335).
                   A read with ACTIVE=1 is logged as INFO-SPI-QD. At least one
                   graded read per run (required evidence).
  CHK-SPI-QD-ACTIVE At each STATUS read of the RX stall drain with ACTIVE=1,
                   RXQD <= floor(lanes * e / 32) - d: e is the leading sck
                   edges on the pads from the COMMAND write to the end of the
                   read, d the RXDATA reads issued before it. RXQD counts
                   "unread 32-bit words" in the RX FIFO and "When active" may
                   only underestimate
                   (``vendor/lowRISC/opentitan/overlay/regs/spi_controller/regs/spi_controller.rdl:105-107``),
                   and the host packs the received bytes into 32-bit words
                   before the RX FIFO
                   (``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/theory_of_operation.md:667-668``),
                   so an RXQD above the complete words received and not yet
                   read fails. Both counts are taken at the pads and the bus, not
                   from STATUS. One PASS line per width with the sample
                   count, which must be at least 1 (the first drain read is
                   in the stalled segment).
  CHK-SPI-TXQD-ACTIVE At the stall-end STATUS read of the TX stall leg and at
                   each STATUS read of the TX-full leg (step 14), when the
                   read shows ACTIVE=1, w - ceil(lanes * e / 32) <= TXQD
                   <= min(w, 73): w is the TXDATA words written since the
                   clean state emptied the TX FIFO, e the leading sck edges
                   since the COMMAND write, 73 the words the TX FIFO takes
                   (CHK-SPI-DEPTH-TX). TXQD counts
                   "unsent 32-bit words [...] in the TX FIFO" and "When
                   active" may only overestimate
                   (``vendor/lowRISC/opentitan/overlay/regs/spi_controller/regs/spi_controller.rdl:98-100``),
                   so it shows a count the FIFO held at an earlier clock: at
                   most the words written by then and at most the effective
                   depth N+1
                   (``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/theory_of_operation.md:684-685``).
                   The word the byte select holds counts in TXQD (same
                   lines), and its last byte enters the 8-bit shift register
                   only after the first 24 bits of that word are out, so the
                   words handed past TXQD are at most the words shifted out,
                   rounded up: that gives the lower bound.
                   One PASS line per width (after the TX-full leg) with the
                   sample count of both legs. Control: at least one graded
                   read has a lower bound of 1 or more, else CTRL-MISSING.
  INFO-SPI-TXQD-ACTIVE At each STATUS read of the TX stall leg with ACTIVE=1:
                   TXQD, the TXDATA words written, the words shifted out
                   (floor(lanes * e / 32), e the leading sck edges since the
                   COMMAND write) and their difference. Logged, not graded:
                   no text gives the exact relation of TXQD to the words
                   shifted out (``theory_of_operation.md:684,699``);
                   CHK-SPI-TXQD-ACTIVE grades its bounds.
  CHK-SPI-CMDQD    COMMANDs are accepted while the head segment waits for
                   TX data; after one TXDATA word releases the head, every
                   queued command shows one chip-select-low window and the
                   queue empties. Control: the head is held (ACTIVE=1,
                   TXSTALL=1) and at least one COMMAND is accepted. Whether
                   and by how much CMDQD changes after each accepted COMMAND
                   is logged as INFO-SPI-CMDQD-STEP, not graded: the texts
                   conflict. CMDQD "Indicates how many unread 32-bit words
                   are currently in the command segment queue."
                   (``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/data/spi_host.hjson:320-321``)
                   and counts "unprocessed segments [...] in the FIFO"
                   (``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/theory_of_operation.md:394``),
                   but a descriptor can wait "in the Command Clock Domain
                   Crossing" (``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/programmers_guide.md:143``),
                   where CMDQD need not count it.
  CHK-SPI-EVENT-WM INTR_STATE.SPI_EVENT (Status type: the OR of the levels of
                   the sources EVENT_ENABLE selects) after a segment moves a
                   watermark: TX side, TX_WATERMARK k with n >= k words queued
                   (TXWM=0), then a Tx segment drains them (TXWM=1); RX side,
                   RX_WATERMARK k, then an Rx segment of n > k words (RXWM=1).
                   With EVENT_ENABLE.TXWM (RXWM) set SPI_EVENT reads 1; with
                   EVENT_ENABLE 0 (masked control) it reads 0. Controls:
                   before the segment STATUS shows the watermark flag 0 and
                   SPI_EVENT reads 0; after it STATUS shows the flag 1; and
                   CONTROL and EVENT_ENABLE read back the watermark and the
                   enable of the run, else CTRL-MISSING.
  CHK-SPI-SWRST-ABORT  CONTROL.SW_RST cuts a Tx segment at each width (x1, x2
                   and x4) after a drawn number of sck cycles. SW_RST clears
                   the internal state, not the registers. After the abort no
                   data lane output enable is on (``spi_sd_oe_o`` = 0) and chip
                   select is high (the CSB line can be deasserted by "resetting
                   the core FSM via the CONTROL.SW_RST register",
                   ``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/theory_of_operation.md:245``;
                   a data lane is driven only while chip select is asserted,
                   ``doc/integrator/src/smu-sep.adoc``, "SEP SPI Host Pin
                   Assignment"), and TXQD = RXQD = CMDQD = 0. Controls:
                   the last pad sample before the SW_RST write shows chip
                   select low and ``spi_sd_oe_o`` equal to the lane mask of the
                   Tx segment (0001 at x1, 0011 at x2, 1111 at x4), and the
                   window has fewer sck cycles than the segment. While
                   SW_RST = 1, before the release write, CONTROL reads back
                   SPIEN = 1 and OUTPUT_EN = 1 and ``spi_cs_oe_o`` =
                   ``spi_sck_oe_o`` = 1: SW_RST "Clears the internal
                   state (not registers)" (``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/data/spi_host.hjson:213``), so both
                   fields stay set, and OUTPUT_EN reads "Enable the SPI host
                   output buffers for the sck, csb, and sd lines."
                   (spi_host.hjson:222). Both watermarks hold their reset
                   value in this leg, so the same compare does not show a
                   cleared watermark. ``spi_cs_oe_o`` = ``spi_sck_oe_o`` = 1
                   also after the SW_RST release. Control: one pad sample before the
                   first CONTROL write that sets OUTPUT_EN reads cs_oe =
                   sck_oe = 0 (``doc/integrator/src/smu-sep.adoc:432-433``:
                   the host "drives no pad until software sets its
                   ``CONTROL.OUTPUT_EN``"), else CTRL-MISSING. One clean
                   frame (Tx then Rx, CSAAT) at the same width follows and is
                   graded by CHK-SPI-SB-FRAME.
  CHK-SPI-DEPTH-TX With no COMMAND (ACTIVE=0), STATUS.TXFULL reads 1 after 73
                   TXDATA writes: "the fifo is observed as having an effective
                   depth of N+1 where N is the parameterized depth"
                   (``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/theory_of_operation.md:684-685``),
                   N = TxDepth = 72 ("288 bytes for TX data",
                   ``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/README.md:26``).
                   Control: TXFULL reads 0 after 72 writes, else CTRL-MISSING.
  CHK-SPI-DEPTH-RX An idle Rx segment of 64 words with no RXDATA read leaves
                   STATUS.RXFULL = 1 ("When high, indicates that the receive
                   fifo is full.", spi_host.hjson:288) and RXQD = 64 ("how
                   many unread 32-bit words are currently in the RX FIFO",
                   spi_host.hjson:326-327), RxDepth = 64 ("256 bytes for RX
                   data",
                   ``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/README.md:26``).
                   Control: the 63-word
                   segment of the same search reads RXFULL = 0 and RXQD = 63,
                   else CTRL-MISSING.
  CHK-SPI-CMDQD-DEPTH After the CHK-SPI-CMDQD commands, the same leg writes
                   more COMMANDs behind the held head, each after a STATUS
                   read with READY=1, until READY stays 0 for 20000 core
                   clocks. CMDQD reads 4 or less in every STATUS read of the
                   leg: CMDQD "Indicates how many unread 32-bit words are
                   currently in the command segment queue."
                   (``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/data/spi_host.hjson:320-321``),
                   and CmdDepth "The size of the Cmd FIFO (one segment
                   descriptor per entry)" is 4 (spi_host.hjson:103-106; the
                   SEP host is the unmodified IP, ``doc/trm/src/revision.adoc:191``).
                   A host that accepts a fifth command shows CMDQD 5 and
                   fails. Controls: one STATUS read after an accepted COMMAND
                   shows READY=1 and CMDQD below 4, the largest READY return
                   time after an accepted COMMAND (logged) is below the
                   20000-clock window, and the fill ends because READY stays
                   0, not at the write cap; else CTRL-MISSING. The fill grades
                   no CMDQD step per COMMAND.
  INFO-SPI-CMDQD-FULL The CMDQD at which READY stays 0, the head count c0 and
                   the READY trail, with the CMDQD before and after each fill
                   COMMAND, are logged, not graded. "The register
                   STATUS.READY indicates that there is room in the command
                   FIFO." (``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/theory_of_operation.md:620``),
                   but "the core will immediately deassert STATUS.READY"
                   once a command is issued (theory_of_operation.md:373), and
                   "the SPI_HOST has room to queue up exactly one additional
                   segment descriptor" while a segment runs
                   (``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/programmers_guide.md:143-144``).
                   The texts give no single point at which READY stays 0, so
                   "CMDQD reaches 4 with the queue full" is not graded. No
                   sentence says whether the held head segment counts in
                   CMDQD, or that CMDQD rises by 1 per COMMAND accepted near
                   the full point (a descriptor can wait "in the Command Clock
                   Domain Crossing", programmers_guide.md:143).
  CHK-SPI-SB-FRAME Every frame of the width, as above (one scoreboard per width).
  CHK-SPI-LANE-DATA One line per width with ``width=`` and the Tx and Rx frame
                   and byte counts, after CHK-SPI-SB-FRAME of the width passed.
                   Control: at least one Tx and one Rx frame.
  CHK-SPI-WIRE     Every frame of the monitor sessions, in mode 0, keeps the
                   wire rules of ``OcahSpiMonitor``: sck and lane edges, X/Z on
                   every enabled lane, and the output-enable rules ``oe_idle``,
                   ``oe_lanes`` and ``oe_ctrl``. The aborted segment of each
                   SW_RST abort is outside the sessions. ``oe_data`` is not
                   graded, because the frames are raw segments.
  CHK-SPI-SESSION-FRAMES Per monitor session: every frame the monitor saw has
                   one scoreboard expectation, and the session has at least one
                   frame (its ``tally`` difference) and one graded frame.

Every CHK line of a per-width leg carries ``width=x1|x2|x4``, except
CHK-SPI-QD-IDLE (``where=``) and CHK-SPI-SB-FRAME (frame and byte counts); the
TX watermark leg has no segment and no width.

Not graded: TXQD while ACTIVE=1 outside the reads of CHK-SPI-TXQD-ACTIVE (logged
with INFO-SPI-QD and INFO-SPI-TXQD-ACTIVE),
RXQD while ACTIVE=1 outside the RX stall drain (INFO-SPI-QD), the CMDQD at which
READY stays 0 and the head-segment count of CMDQD (logged with
INFO-SPI-CMDQD-FULL), RX_WATERMARK 0x7F
against the reset value, overflow and underflow.

FCOV: the STATUS reads that CHK-SPI-QD-ACTIVE (RXQD), CHK-SPI-TXQD-ACTIVE
(TXQD) and CHK-SPI-CMDQD-DEPTH (CMDQD) grade carry the graded-read mark
``spi_fifo_qd_rd`` (``env/sep_fcov_gate.py``); the leaf adds 1 to
``spi_fifo_qd_pass`` after the check of those reads passed, which releases
their ACTIVE=1 cells of ``sep_spi_fifo_status_cg.cp_depth_counter``.

Run mode: no_cpu (target ``lsu_stub_all_live``), ``+skip_fuse_sense``,
``+sep_spi_four_lane``, no ``rst_ni`` pulse. Every draw comes from
``SepSeededRng`` and the run seed.
"""

from __future__ import annotations

from collections.abc import Callable

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly
from env.sep_fcov_gate import (
    SPI_FIFO_QD_CMDQD,
    SPI_FIFO_QD_RXQD,
    SPI_FIFO_QD_TXQD,
    bump_spi_fifo_qd_pass,
    close_graded_window,
    open_graded_window,
    set_spi_fifo_qd_graded_read,
)
from env.sep_field_compare import field_compare
from env.sep_seeded_rng import SepSeededRng
from env.sep_spi_lane_responder import (
    SepSpiByteOrder,
    SepSpiLaneResponder,
    run_lane_frame,
    spi_lane_fcov,
)
from env.sep_spi_pad_sampler import SepSpiPadSampler
from env.sep_spi_scoreboard import SepSpiScoreboard
from env.sep_spi_wire_monitor import SepSpiWireMonitor
from sep_base_test import sep_base_test
from sep_reg_meta import SPI_CONTROLLER
from seq_lib.sep_spi_host_csr_seq import (
    COMMAND,
    CONFIGOPTS,
    CONTROL,
    CTRL_OUTPUT_EN,
    CTRL_RX_WM,
    CTRL_SPIEN,
    CTRL_SW_RST,
    CTRL_TX_WM,
    EVENT_ENABLE,
    INTR_SPI_EVENT,
    INTR_STATE,
    RXDATA,
    TXDATA,
)
from seq_lib.sep_spi_host_ops import (
    DIR_DUMMY,
    DIR_RX,
    DIR_TX,
    EVT_RXWM,
    EVT_TXWM,
    SepSpiHostOps,
    SpiStatus,
    command_word,
    configopts_word,
)

TEST = "sep_spi_fifo_stall_watermark_rand_test"

_R = SPI_CONTROLLER
# Bits per sck cycle at COMMAND.SPEED 0, 1, 2 (spi_controller.adoc, COMMAND).
LANES = {0: 1, 1: 2, 2: 4}
# The sck idle level (CPOL 0); a leading edge leaves it.
SCK_IDLE = 0
WORD_BITS = 32
SPEED = {lanes: speed for speed, lanes in LANES.items()}
# The stall window, in sck periods (a test parameter).
STALL_PERIODS = 8
# The RX stall segment: more words than the 8-bit RXQD counts.
RX_STALL_BYTES = 1032
RX_STALL_WORDS = RX_STALL_BYTES // 4
# The largest value of the 8-bit queue-depth fields and of TX_WATERMARK.
QD_MAX = _R.field_mask("STATUS", "rxqd") >> _R.field_lsb("STATUS", "rxqd")
TX_WM_MAX = CTRL_TX_WM >> _R.field_lsb("CONTROL", "tx_watermark")
TX_WM_LSB = _R.field_lsb("CONTROL", "tx_watermark")
RX_WM_LSB = _R.field_lsb("CONTROL", "rx_watermark")
CFG_CLKDIV = _R.field_mask("CONFIGOPTS", "clkdiv")
CLKDIV_LSB = _R.field_lsb("CONFIGOPTS", "clkdiv")
ST_TXWM = _R.field_mask("STATUS", "txwm")
ST_RXWM = _R.field_mask("STATUS", "rxwm")
ST_TXSTALL = _R.field_mask("STATUS", "txstall")
ST_RXSTALL = _R.field_mask("STATUS", "rxstall")
ST_RXFULL = _R.field_mask("STATUS", "rxfull")
# The CLKDIV of the TX-full-while-active leg per lane width: every width
# takes 256 core clocks per TX word, so TXDATA writes outpace the segment.
TXFULL_CLKDIV = {1: 3, 2: 7, 4: 15}
# STATUS reads with TXFULL=1 and ACTIVE=0 before the TX-full leg stops waiting
# for the host to start the segment.
TXFULL_IDLE_READS = 64
PAYLOAD_POOL = 512
# Data frames: the largest Tx and Rx byte count of the per-width data frames.
DATA_BYTES_MAX = 32
# The SW_RST abort segment: at most this many words (also at most the TX depth).
ABORT_WORDS = 16
# RXDATA words a finished Rx segment leaves unread before the SW_RST abort.
ABORT_RX_WORDS = 2
# Data lane output enables of a Tx segment per lane count (spi_sd_oe_o[3:0]).
TX_OE_MASK = {1: 0b0001, 2: 0b0011, 4: 0b1111}
# The watermark event leg: at most this many TX words queued.
EVENT_TX_WORDS_MAX = 8
# Stated FIFO and queue depths: TxDepth 72 and RxDepth 64 words ("288 bytes for
# TX data, 256 bytes for RX data", spi_host/README.md:26), CmdDepth 4
# (spi_host.hjson:93-107). Software sees TxDepth + 1 TX words before TXFULL
# (spi_host/doc/theory_of_operation.md:684-685).
TX_DEPTH_WORDS = 72
TX_ACCEPT_WORDS = TX_DEPTH_WORDS + 1
RX_DEPTH_WORDS = 64
CMD_DEPTH = 4
# The command queue fill: READY must stay 0 for this many core clocks to end
# the fill (a test parameter; the fill control measures the READY return time
# after an accepted COMMAND below the bound). The fill writes at most one
# COMMAND more than the 4-bit CMDQD field counts.
CMDQ_FULL_WIN = 20_000
CMDQ_FILL_CAP = (_R.field_mask("STATUS", "cmdqd") >> _R.field_lsb("STATUS", "cmdqd")) + 1


class _CtrlMissing(AssertionError):
    pass


def _val(sig) -> int | None:
    v = sig.value
    return int(v) if v.is_resolvable else None


def _bin4(v: int | None) -> str:
    """A 4-bit output-enable value as logged: four binary digits, or X."""
    return "X" if v is None else f"{v:04b}"


@pyuvm.test()
class sep_spi_fifo_stall_watermark_rand_test(sep_base_test):
    """TX/RX stalls, TX/RX watermarks, RXQD per read, CMDQD and FIFO flags of the SPI host."""

    speed: int
    ctrl: int
    sb: SepSpiScoreboard
    _tq_samples: list[tuple[int, int, int]]
    data_tally: dict[str, list[int]]
    _marks: set[int]
    _sess_open: bool
    _sess_first: int
    _sess_tally: int
    _session: int

    required_evidence = (
        "CHK-SPI-TXSTALL",
        "CHK-SPI-RXSTALL",
        "CHK-SPI-WM",
        "CHK-SPI-WM-EQ",
        "CHK-SPI-QD",
        "CHK-SPI-QD-IDLE",
        "CHK-SPI-QD-ACTIVE",
        "CHK-SPI-TXQD-ACTIVE",
        "CHK-SPI-CMDQD",
        "CHK-SPI-CMDQD-DEPTH",
        "CHK-SPI-EVENT-WM",
        "CHK-SPI-SWRST-ABORT",
        "CHK-SPI-DEPTH-TX",
        "CHK-SPI-DEPTH-RX",
        "CHK-SPI-SB-FRAME",
        "CHK-SPI-LANE-DATA",
        "CHK-SPI-WIRE",
        "CHK-SPI-SESSION-FRAMES",
        "CHK-SPI-BYTEORDER",
    )

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------
    def _gate(self, graded: bool) -> None:
        if graded:
            open_graded_window(TEST, self.logger)
        else:
            close_graded_window(self.logger)

    def _fail(self, chk: str, msg: str) -> None:
        line = f"{chk} FAIL seed={self.seed} {msg}"
        self.logger.error(line)
        raise AssertionError(line)

    def _ctrl_missing(self, chk: str, msg: str) -> None:
        line = f"CTRL-MISSING {chk} seed={self.seed} {msg}"
        self.logger.error(line)
        raise _CtrlMissing(line)

    def _word(self) -> int:
        w = self.payload[self._pi % PAYLOAD_POOL]
        self._pi += 1
        return w

    @property
    def _w(self) -> str:
        """Lane width of the current pass, as logged: x1, x2 or x4."""
        return f"x{LANES[self.speed]}"

    def _data_bytes(self, n: int) -> bytes:
        """Seeded bytes of one segment (Tx data, or the bytes the responder drives)."""
        return bytes(self.data_rng.getrandbits(8) for _ in range(n))

    # ------------------------------------------------------------------
    # Scoreboard frames and monitor sessions
    # ------------------------------------------------------------------
    def _expect(self, mark: int, segments: list, *, delivered: bytes = b"", leg: str) -> None:
        """Register one frame with the scoreboard of the current width."""
        self.sb.expect_frame(
            mark,
            segments,
            delivered=delivered,
            label=f"width={self._w} leg={leg}",
        )
        self._marks.add(mark)
        for _, kind, value in segments:
            if kind in self.data_tally:
                self.data_tally[kind][0] += 1
                self.data_tally[kind][1] += len(value)

    def _tx_expect(self, mark: int, words: list[int], *, leg: str) -> None:
        """A Tx frame of the TXDATA ``words`` at the current width.

        ``data`` is the bytes ``pack_tx_words`` packs into ``words``; the
        scoreboard grades the wire in the leaf's in-word byte order.
        """
        data = b"".join((w & 0xFFFF_FFFF).to_bytes(4, "little") for w in words)
        self._expect(mark, [(LANES[self.speed], "tx", data)], leg=leg)

    def _rx_load(self, nbytes: int) -> tuple[int, bytes]:
        """Load the responder for one Rx frame at the current width; return (mark, bytes)."""
        rx = self._data_bytes(nbytes)
        self.rsp.load([(LANES[self.speed], "rx", rx)])
        return self.sb.frame_mark(), rx

    def _rx_expect(self, pending: tuple[int, bytes], words: list[int], *, leg: str) -> None:
        mark, rx = pending
        self._expect(
            mark,
            [(LANES[self.speed], "rx", rx)],
            delivered=self.order.bytes_of(
                words, len(rx), expect=rx, where=f"width={self._w} leg={leg}"
            ),
            leg=leg,
        )

    async def _drain_words(self, limit: int = QD_MAX + 2) -> list[int]:
        """RXDATA reads, each after a STATUS read with RXEMPTY=0, until RXEMPTY=1."""
        return list(await self.ops.drain_rx(limit=limit))

    async def _session_start(self) -> None:
        """Open a monitor session; a session that is still open goes on."""
        if self._sess_open:
            return
        self._sess_open = True
        self._sess_first = len(self.wire.monitor.get_transactions())
        self._sess_tally = sum(self.wire.tally.values())
        await self.wire.monitor.start()

    async def _session_end(self) -> None:
        """CHK-SPI-SESSION-FRAMES for the open session, then stop the monitor."""
        if not self._sess_open:
            return
        self._sess_open = False
        chk = "CHK-SPI-SESSION-FRAMES"
        end = len(self.wire.monitor.get_transactions())
        frames = range(self._sess_first, end)
        tally = sum(self.wire.tally.values()) - self._sess_tally
        graded = sorted(m for m in self._marks if self._sess_first <= m < end)
        unexpected = [i for i in frames if i not in self._marks]
        self._session += 1
        line = (
            f"session={self._session} width={self._w} first={self._sess_first} "
            f"frames={len(frames)} tally={tally} graded={len(graded)} "
            f"unexpected={unexpected[:5]}"
        )
        if unexpected:
            self._fail(chk, line)
        if tally <= 0 or not graded:
            self._fail(chk, f"{line} zero graded frames in the session")
        self.logger.info("%s PASS seed=%d %s", chk, self.seed, line)
        await self.wire.monitor.stop()

    def _period(self) -> int:
        """Core clocks per sck period at the current CLKDIV (CPOL=0, FULLCYC=0)."""
        return 2 * (self.clkdiv_now + 1)

    def _stall_win(self) -> int:
        return STALL_PERIODS * self._period()

    def _seg_bound(self, nbytes: int, speed: int) -> int:
        """Clock bound of one segment: four times its sck time plus a fixed margin."""
        return 4 * (nbytes * 8 // LANES[speed]) * self._period() + 20_000

    async def _clocks(self, n: int) -> None:
        if n > 0:
            await ClockCycles(cocotb.top.clk_i, n)

    async def _poll(
        self, pred: Callable[[SpiStatus], bool], bound_clks: int, what: str, chk: str
    ) -> SpiStatus:
        """Read STATUS until ``pred`` holds; fail ``chk`` after ``bound_clks`` clocks."""
        deadline = self.pads.now() + bound_clks
        st = None
        while True:
            st = await self.ops.read_status()
            if pred(st):
                return st
            if self.pads.now() > deadline:
                self._fail(chk, f"wait '{what}' expired after {bound_clks} clocks ({st.fmt()})")

    async def _graded_status(self, counters: int) -> SpiStatus:
        """STATUS read with the graded-read mark of ``counters`` (SPI_FIFO_QD_* bits).

        A check of the leaf compares those counters of this read. The sampler
        holds their ACTIVE=1 cells of cp_depth_counter until
        ``bump_spi_fifo_qd_pass``, which the leaf calls after that check passed.
        """
        set_spi_fifo_qd_graded_read(counters)
        try:
            return await self.ops.read_status()
        finally:
            set_spi_fifo_qd_graded_read(0)

    async def _write_control(self, *, tx_wm: int | None = None, rx_wm: int | None = None) -> None:
        """Write CONTROL with the named watermark changed and the other fields kept."""
        if tx_wm is not None:
            self.ctrl = (self.ctrl & ~CTRL_TX_WM) | (tx_wm << TX_WM_LSB)
        if rx_wm is not None:
            self.ctrl = (self.ctrl & ~CTRL_RX_WM) | (rx_wm << RX_WM_LSB)
        await self.ops.wr(CONTROL, self.ctrl)

    async def _set_clkdiv(self, clkdiv: int, chk: str) -> None:
        """Write CONFIGOPTS and read CLKDIV back; a mismatch is a missing control of ``chk``."""
        await self.ops.write_configopts(configopts_word(clkdiv=clkdiv))
        back = (await self.ops.rd(CONFIGOPTS) & CFG_CLKDIV) >> CLKDIV_LSB
        line = f"CONFIGOPTS readback clkdiv={back} want={clkdiv}"
        if back != clkdiv:
            self._ctrl_missing(chk, line)
        self.logger.info("CTRL-SPI-CLKDIV seed=%d %s chk=%s", self.seed, line, chk)
        self.clkdiv_now = clkdiv

    async def _clean(self) -> None:
        """SPI clean state, outside the graded window."""
        self._gate(False)
        await self.ops.clean_state()

    async def _sw_rst(self) -> None:
        self._gate(False)
        await self.ops.sw_rst()

    def _info_qd(self, st: SpiStatus, where: str) -> None:
        self.logger.info(
            "INFO-SPI-QD seed=%d txqd=%d rxqd=%d where=%s active=%d",
            self.seed,
            st.txqd,
            st.rxqd,
            where,
            st.active,
        )

    def _lead_edges(self, mark, st: SpiStatus) -> int:
        """Leading sck edges on the pads from ``mark`` to the end of the read ``st``."""
        edges = self.pads.sck_edges_between(mark.clk + 1, st.clk1 + 1)
        return sum(1 for _, lvl in edges if lvl != SCK_IDLE)

    def _info_txqd_active(self, st: SpiStatus, mark, written: int, where: str) -> None:
        """INFO-SPI-TXQD-ACTIVE: TXQD with the pad-side count of a read with ACTIVE=1."""
        if not st.active:
            return
        shifted = LANES[self.speed] * self._lead_edges(mark, st) // WORD_BITS
        self.logger.info(
            "INFO-SPI-TXQD-ACTIVE seed=%d width=%s where=%s txqd=%d written=%d shifted=%d unsent=%d",
            self.seed,
            self._w,
            where,
            st.txqd,
            written,
            shifted,
            written - shifted,
        )

    def _chk_qd_idle(self, st: SpiStatus, where: str, tx: int, rx: int) -> bool:
        """Grade TXQD/RXQD against the known FIFO content when ACTIVE=0; True when graded."""
        if st.active:
            self._info_qd(st, where)
            return False
        line = (
            f"seed={self.seed} where={where} txqd={st.txqd} expect_txqd={tx} "
            f"rxqd={st.rxqd} expect_rxqd={rx} active=0"
        )
        if st.txqd != tx or st.rxqd != rx:
            self._fail("CHK-SPI-QD-IDLE", line)
        self.logger.info("CHK-SPI-QD-IDLE PASS %s", line)
        return True

    def _chk_flags(self, reads: list[SpiStatus], where: str) -> int:
        """CHK-SPI-QD: the full and empty flags against TXQD and RXQD of each read with ACTIVE=0.

        Returns the number of reads graded.
        """
        idle = [s for s in reads if not s.active]
        for s in idle:
            got = (s.txfull, s.txempty, s.rxfull, s.rxempty)
            exp = (
                int(s.txqd == TX_ACCEPT_WORDS),
                int(s.txqd == 0),
                int(s.rxqd == RX_DEPTH_WORDS),
                int(s.rxqd == 0),
            )
            if got != exp:
                self._fail(
                    "CHK-SPI-QD",
                    f"{where} txqd={s.txqd} rxqd={s.rxqd} txfull/txempty/rxfull/rxempty="
                    f"{'/'.join(map(str, got))} expect={'/'.join(map(str, exp))} {s.fmt()}",
                )
        return len(idle)

    def _info_txstall(self, st: SpiStatus, where: str) -> None:
        chks = []
        if where == "tx_stall":
            chks.append("CHK-SPI-TXSTALL")
        if where == "pre_push" and not st.active:
            chks.append("CHK-SPI-QD-IDLE")
        self.logger.info(
            "INFO-SPI-TXSTALL seed=%d where=%s txstall=%d active=%d txqd=%d rxqd=%d cs_low=%d%s",
            self.seed,
            where,
            st.txstall,
            st.active,
            st.txqd,
            st.rxqd,
            int(self.pads.cs_low()),
            f" chk={','.join(chks)}" if chks else "",
        )

    def _done_read(self, st: SpiStatus, mark, windows: int) -> bool:
        """True when ``st`` ends a segment: the windows are complete before the read."""
        wins = self.pads.windows_since(mark)
        if len(wins) < windows:
            return False
        last_end = wins[windows - 1].end
        return (
            last_end is not None
            and st.clk0 is not None
            and st.clk0 >= last_end
            and st.active == 0
            and st.cmdqd == 0
        )

    async def _rx_segment(self, nwords: int, speed: int, chk: str) -> tuple[int, bytes]:
        """Rx segment of 4*nwords bytes, CSAAT=0, no RXDATA read; wait until done.

        Returns the frame mark and the bytes the responder drives.
        """
        pending = self._rx_load(4 * nwords)
        mark = self.pads.mark()
        await self.ops.issue_command(command_word(4 * nwords - 1, speed=speed, direction=DIR_RX))
        try:
            await self.ops.wait_segment_done(
                self.pads, mark, windows=1, bound_clks=self._seg_bound(4 * nwords, speed)
            )
        except AssertionError as exc:
            self._fail(chk, f"Rx segment of {4 * nwords} bytes not done: {exc}")
        return pending

    # ------------------------------------------------------------------
    # Scenario
    # ------------------------------------------------------------------
    async def run_scenario(self) -> None:
        self.seed = self.random_seed()
        rng = SepSeededRng(self.seed)
        # Draw order is fixed; values that depend on a depth found at run time
        # are drawn as raw values here and resolved when the depth is known.
        self.widths = [1, 2, 4]
        rng.shuffle(self.widths)
        self.tx_gap = rng.randrange(0, 65)
        self.rx_gap = rng.randrange(0, 33)
        self.rx_burst = rng.randrange(1, 9)
        self.clkdiv = rng.randrange(1, 4)
        self.mid_tx_raw = rng.getrandbits(16)
        self.mid_rx_raw = rng.getrandbits(16)
        self.tx_ctrl_class = rng.choice(["one", "mid", "depth"])
        self.rx_order = ["zero", "one", "mid"]
        rng.shuffle(self.rx_order)
        self.m_raw = rng.getrandbits(16)
        self.m1_raw = rng.getrandbits(16)
        self.n_cmds = rng.randrange(1, 4)
        self.payload = [rng.getrandbits(32) for _ in range(PAYLOAD_POOL)]
        self._pi = 0
        # Per width: data frame lengths, abort point, event draws.
        self.per_width = {
            w: {
                "tx_len": rng.randrange(1, DATA_BYTES_MAX + 1),
                "rx_len": rng.randrange(1, DATA_BYTES_MAX + 1),
                "abort_t_raw": rng.getrandbits(16),
                "clean_tx": rng.randrange(1, 9),
                "clean_rx": rng.randrange(1, 9),
                "ev_tx_n_raw": rng.getrandbits(16),
                "ev_tx_k_raw": rng.getrandbits(16),
                "ev_rx_k_raw": rng.getrandbits(16),
                "ev_rx_n_raw": rng.getrandbits(16),
            }
            for w in (1, 2, 4)
        }
        # Segment bytes come from their own stream, in leaf order.
        self.data_rng = SepSeededRng(rng.getrandbits(63))
        self.logger.info(
            "INFO-PLAN seed=%d widths=%s tx_gap_clk=%d rx_gap_clk=%d rx_burst=%d clkdiv=%d "
            "mid_tx_raw=%d mid_rx_raw=%d tx_ctrl_class=%s rx_order=%s m_raw=%d m1_raw=%d "
            "n_cmds=%d payload_words=%d payload0=0x%08x stall_periods=%d legs=%s",
            self.seed,
            ",".join(f"x{w}" for w in self.widths),
            self.tx_gap,
            self.rx_gap,
            self.rx_burst,
            self.clkdiv,
            self.mid_tx_raw,
            self.mid_rx_raw,
            self.tx_ctrl_class,
            ",".join(self.rx_order),
            self.m_raw,
            self.m1_raw,
            self.n_cmds,
            PAYLOAD_POOL,
            self.payload[0],
            STALL_PERIODS,
            "txdepth,[rxstall,rxdepth,txstall,txstall_ctrl,rxwm,cmdqd,txfull_active,"
            "rxfull_idle,data,event_wm,abort,flag_pairs] per width,txwm,txwm_ctrl",
        )
        for w in (1, 2, 4):
            self.logger.info(
                "INFO-PLAN seed=%d width=x%d %s",
                self.seed,
                w,
                " ".join(f"{k}={v}" for k, v in self.per_width[w].items()),
            )

        await self.bring_up_no_cpu()
        self.suppress_host_axi_transaction_info()
        self.pads = SepSpiPadSampler().start()
        self.pads.set_idle_level(SCK_IDLE)
        self.ops = SepSpiHostOps(self, clock=self.pads.now)
        self.wire = SepSpiWireMonitor(cocotb.top)
        # Every frame here is a raw segment frame, not a flash command; the
        # command-format oe_data check does not apply to it.
        self.wire.monitor.set_raw_frames(True)
        self.rsp = await SepSpiLaneResponder(cocotb.top).start()
        self._marks = set()
        self._sess_open = False
        self._sess_first = 0
        self._sess_tally = 0
        self._session = 0
        self.order = SepSpiByteOrder()
        self.speed = SPEED[self.widths[0]]
        try:
            await self._run()
        finally:
            self._gate(False)
            await self.pads.stop()
            await self.rsp.stop()

    async def _run(self) -> None:
        # Control for the SW_RST cs/sck output enables: one pad sample before the
        # first CONTROL write that sets OUTPUT_EN.
        await ClockCycles(cocotb.top.clk_i, 1)
        await ReadOnly()
        self.pre_en_oe = (_val(cocotb.top.spi_cs_oe_o), _val(cocotb.top.spi_sck_oe_o))
        await ClockCycles(cocotb.top.clk_i, 1)
        # Step 2: harness reset state, then the leaf configuration.
        self.ctrl = CTRL_SPIEN | CTRL_OUTPUT_EN | (0 << TX_WM_LSB) | (0x7F << RX_WM_LSB)
        await self.ops.wr(CONTROL, self.ctrl)
        await self._set_clkdiv(self.clkdiv, "CHK-SPI-RXSTALL")
        await self.ops.clean_state()
        st = await self.ops.read_status()
        self.logger.info(
            "INFO-START seed=%d txempty=%d rxempty=%d %s",
            self.seed,
            st.txempty,
            st.rxempty,
            st.fmt(),
        )

        self.tx_depth = await self._find_tx_depth()
        await self._session_start()
        for i, w in enumerate(self.widths):
            self.speed = SPEED[w]
            if self.clkdiv_now != self.clkdiv:
                self._gate(False)
                await self._set_clkdiv(self.clkdiv, "CHK-SPI-RXSTALL")
            self.sb = SepSpiScoreboard(
                self.wire, None, self.logger, seed=self.seed, order=self.order
            )
            self.data_tally = {"tx": [0, 0], "rx": [0, 0]}
            log0 = len(self.ops.status_log)
            rx_stall = await self._rx_stall_leg()
            if i == 0:
                self.rx_depth = await self._find_rx_depth(rx_stall["s"])
                self._resolve_draws()
            tx_stall = await self._tx_stall_leg()
            await self._tx_stall_control(tx_stall)
            qd = await self._rx_wm_leg()
            await self._cmdqd_leg()
            qd.update(await self._tx_full_active_leg())
            qd.update(await self._rx_full_idle_leg())
            await self._data_leg()
            await self._event_wm_leg()
            await self._abort_leg()
            self._flag_pairs(qd, log0)
            self._lane_data()
            await spi_lane_fcov(TEST, "data", lanes=w, rx=False)
            await spi_lane_fcov(TEST, "data", lanes=w, rx=True)
        await self._tx_wm_leg()
        await self._tx_wm_control()
        await self._session_end()
        await self.wire.finish(self.logger, seed=self.seed)
        self._gate(False)
        self.order.log_info(
            self.logger, self.seed, status_byteorder=self.ops.status_log[-1].byteorder
        )
        self.result_pass(TEST, self.seed, len(self.required_evidence))

    def _lane_data(self) -> None:
        """CHK-SPI-SB-FRAME for every frame of the width, then CHK-SPI-LANE-DATA."""
        self.sb.finish()
        (txf, txb), (rxf, rxb) = self.data_tally["tx"], self.data_tally["rx"]
        line = f"width={self._w} tx_frames={txf} tx_bytes={txb} rx_frames={rxf} rx_bytes={rxb}"
        if not txf or not rxf:
            self._ctrl_missing("CHK-SPI-LANE-DATA", line)
        self.logger.info("CHK-SPI-LANE-DATA PASS seed=%d %s", self.seed, line)

    # ---- step 3 -------------------------------------------------------
    async def _find_tx_depth(self) -> int:
        """Write TXDATA with no COMMAND until a STATUS read shows TXFULL=1."""
        written = 0
        full_before = None  # TXFULL of the read after TX_DEPTH_WORDS writes
        for _ in range(QD_MAX + 2):
            st = await self.ops.read_status()
            if written == TX_DEPTH_WORDS:
                full_before = st.txfull
            if st.active:
                self._fail("CHK-SPI-QD", f"ACTIVE=1 with no COMMAND ({st.fmt()})")
            if st.txfull:
                break
            await self.ops.wr(TXDATA, self._word())
            written += 1
        else:
            self._ctrl_missing("CHK-SPI-QD", f"TXFULL=0 after {written} TXDATA writes")
        self.logger.info(
            "INFO-DRAW seed=%d tx_depth=%d (words written before TXFULL=1)", self.seed, written
        )
        line = (
            f"written={written} expect={TX_ACCEPT_WORDS} txfull={st.txfull} active={st.active} "
            f"control_txfull_after_{TX_DEPTH_WORDS}={full_before}"
        )
        if written != TX_ACCEPT_WORDS:
            self._fail("CHK-SPI-DEPTH-TX", line)
        if full_before != 0:
            self._ctrl_missing("CHK-SPI-DEPTH-TX", line)
        self.logger.info("CHK-SPI-DEPTH-TX PASS seed=%d %s", self.seed, line)
        await self._sw_rst()
        if written < 3:
            self._fail("CHK-SPI-WM", f"TX depth {written} leaves no mid watermark in 2..depth-1")
        return written

    # ---- step 4 and 5 -------------------------------------------------
    async def _rx_stall_leg(self) -> dict:
        chk = "CHK-SPI-RXSTALL"
        await self._clean()
        self._gate(True)
        pending = self._rx_load(RX_STALL_BYTES)
        mark = self.pads.mark()
        await self.ops.issue_command(
            command_word(RX_STALL_BYTES - 1, speed=self.speed, direction=DIR_RX)
        )
        c_cmd = self.pads.now()
        st0 = await self._poll(
            lambda s: s.rxfull == 1 and s.rxstall == 1,
            self._seg_bound(RX_STALL_BYTES, self.speed),
            "RXFULL=1 and RXSTALL=1",
            chk,
        )
        toggles = len(self.pads.sck_edges_between(c_cmd, st0.clk1))
        if toggles == 0:
            self._ctrl_missing(chk, "no sck edge between the COMMAND write and RXFULL=1")
        await self._clocks(self._stall_win())
        st1 = await self.ops.read_status()
        edges = len(self.pads.sck_edges_between(st0.clk1, st1.clk0))
        span = st1.clk0 - st0.clk1
        self.logger.info(
            "INFO-RX-STALL-WINDOW seed=%d clocks=%d (>= %d) sck_edges=%d start: %s end: %s",
            self.seed,
            span,
            self._stall_win(),
            edges,
            st0.fmt(),
            st1.fmt(),
        )
        if st0.rxqd != st1.rxqd:
            self._ctrl_missing(chk, f"RXQD moved in the stall window: {st0.rxqd} -> {st1.rxqd}")
        if not (st1.rxfull == 1 and st1.rxstall == 1):
            fc = field_compare(st1.raw, ST_RXFULL | ST_RXSTALL, ST_RXFULL | ST_RXSTALL)
            self._fail(chk, f"end of the stall window: {fc.fields()}")
        if edges != 0:
            self._fail(chk, f"sck_edges_in_stall={edges} with RXFULL=1 and RXSTALL=1")

        # Step 5: drain in bursts with the drawn gap until the segment is done.
        drained = 0
        words: list[int] = []
        qd_samples: list[str] = []
        deadline = self.pads.now() + 4 * self._seg_bound(RX_STALL_BYTES, self.speed)
        while True:
            for _ in range(self.rx_burst):
                st = await self._graded_status(SPI_FIFO_QD_RXQD)
                if st.active:
                    self._chk_qd_active(st, mark, drained, qd_samples)
                    bump_spi_fifo_qd_pass()
                if st.rxempty:
                    break
                words.append(await self.ops.rd(RXDATA))
                drained += 1
            if st.rxempty and self._done_read(st, mark, 1):
                break
            if self.pads.now() > deadline:
                self._fail(chk, f"segment not done after drained_words={drained} ({st.fmt()})")
            await self._clocks(self.rx_gap)
        cycles = self.pads.leading_edges_since(mark)
        exp_cycles = RX_STALL_BYTES * 8 // LANES[self.speed]
        if drained != RX_STALL_WORDS:
            self._fail(chk, f"drained_words={drained} expect={RX_STALL_WORDS}")
        if cycles != exp_cycles:
            self._fail(chk, f"cycles={cycles}/{exp_cycles} drained_words={drained}")
        qd_line = (
            f"seed={self.seed} width={self._w} samples={len(qd_samples)} "
            f"rxqd/bound={','.join(qd_samples[:8])}{',...' if len(qd_samples) > 8 else ''}"
        )
        if not qd_samples:
            self._ctrl_missing("CHK-SPI-QD-ACTIVE", qd_line)
        self.logger.info("CHK-SPI-QD-ACTIVE PASS %s", qd_line)
        self._rx_expect(pending, words, leg="rx_stall")
        self.logger.info(
            "%s PASS seed=%d width=%s rxfull=1 rxstall=1 sck_edges_in_stall=0 "
            "ctrl_toggles_before_rxfull=%d drained_words=%d window_clk=%d rxqd_in_stall=%d "
            "cycles=%d/%d status_masked=0x%x mask=0x%x",
            chk,
            self.seed,
            self._w,
            toggles,
            drained,
            span,
            st0.rxqd,
            cycles,
            exp_cycles,
            st1.raw & (ST_RXFULL | ST_RXSTALL),
            ST_RXFULL | ST_RXSTALL,
        )
        return {"s": st0.rxqd}

    def _chk_qd_active(self, st: SpiStatus, mark, reads: int, samples: list[str]) -> None:
        """CHK-SPI-QD-ACTIVE at one drain STATUS read with ACTIVE=1 of the RX stall leg.

        The segment is the only one since ``mark`` and moves RX data only, so
        every leading sck edge since ``mark`` carries ``lanes`` received bits. A
        word counts when all its 32 bits are in.
        """
        edges = self._lead_edges(mark, st)
        bound = LANES[self.speed] * edges // WORD_BITS - reads
        samples.append(f"{st.rxqd}/{bound}")
        if st.rxqd > bound:
            self._fail(
                "CHK-SPI-QD-ACTIVE",
                f"width={self._w} rxqd={st.rxqd} bound={bound} lead_edges={edges} "
                f"rxdata_reads={reads} lanes={LANES[self.speed]} {st.fmt()}",
            )

    def _chk_txqd_active(
        self, st: SpiStatus, mark, written: int, samples: list[tuple[int, int, int]]
    ) -> None:
        """CHK-SPI-TXQD-ACTIVE at one STATUS read with ACTIVE=1 (TX stall end or TX-full leg).

        ``written`` is the TXDATA words written since the clean state emptied
        the TX FIFO and ``mark`` the pad mark at the COMMAND write. TXQD may
        only overestimate the unsent words while active, and the word the byte
        select holds counts as unsent, so TXQD lies between the words not yet
        handed to the shift register and the words written by then, capped at
        TX_ACCEPT_WORDS. Words handed on are at most ceil(lanes * e / 32), e
        the leading sck edges since ``mark``: the last byte of a word enters
        the shift register only after the first 24 bits of that word are out.
        """
        if not st.active:
            return
        edges = self._lead_edges(mark, st)
        low = max(0, written - (-(-LANES[self.speed] * edges // WORD_BITS)))
        bound = min(written, TX_ACCEPT_WORDS)
        samples.append((st.txqd, low, bound))
        if not low <= st.txqd <= bound:
            self._fail(
                "CHK-SPI-TXQD-ACTIVE",
                f"width={self._w} txqd={st.txqd} low={low} bound={bound} written={written} "
                f"lead_edges={edges} lanes={LANES[self.speed]} depth={TX_ACCEPT_WORDS} {st.fmt()}",
            )
        bump_spi_fifo_qd_pass()

    async def _find_rx_depth(self, s: int) -> int:
        """First idle Rx segment length r (from max(1, s-1) up) whose read shows RXFULL=1."""
        self._gate(False)
        r = max(1, s - 1)
        below = None  # STATUS after the RX_DEPTH_WORDS - 1 word segment
        while True:
            await self._clean()
            pending = await self._rx_segment(r, self.speed, "CHK-SPI-QD")
            st = await self.ops.read_status()
            if r == RX_DEPTH_WORDS - 1:
                below = st
            if st.rxfull:
                break
            self._chk_qd_idle(st, f"rx_depth_search r={r} rxfull=0", 0, r)
            self._rx_expect(pending, await self._drain_words(), leg=f"rx_depth_search_r{r}")
            if r >= QD_MAX:
                self._ctrl_missing("CHK-SPI-QD", f"RXFULL=0 at r={r}, the largest RXQD")
            r += 1
        self._chk_qd_idle(st, f"rx_depth_search r={r} rxfull=1", 0, r)
        self.logger.info(
            "INFO-DRAW seed=%d rx_depth=%d (search start %d)", self.seed, r, max(1, s - 1)
        )
        line = (
            f"width={self._w} words={r} expect_words={RX_DEPTH_WORDS} rxfull={st.rxfull} "
            f"rxqd={st.rxqd} expect_rxqd={RX_DEPTH_WORDS} active={st.active} "
            f"control_rxfull_at_{RX_DEPTH_WORDS - 1}={below.rxfull if below else None} "
            f"control_rxqd_at_{RX_DEPTH_WORDS - 1}={below.rxqd if below else None}"
        )
        if r != RX_DEPTH_WORDS or st.rxqd != RX_DEPTH_WORDS or st.active:
            self._fail("CHK-SPI-DEPTH-RX", line)
        if below is None or below.rxfull or below.rxqd != RX_DEPTH_WORDS - 1:
            self._ctrl_missing("CHK-SPI-DEPTH-RX", line)
        self.logger.info("CHK-SPI-DEPTH-RX PASS seed=%d %s", self.seed, line)
        self._rx_expect(pending, await self._drain_words(), leg=f"rx_depth_search_r{r}")
        await self._sw_rst()
        if r < 4:
            self._fail("CHK-SPI-WM", f"RX depth {r} leaves no mid watermark in 2..depth-2")
        return r

    def _resolve_draws(self) -> None:
        d, r = self.tx_depth, self.rx_depth
        self.mid_tx = 2 + self.mid_tx_raw % (d - 2)  # 2 .. D-1
        self.mid_rx = 2 + self.mid_rx_raw % (r - 3)  # 2 .. R-2
        self.tx_ctrl = {"one": 1, "mid": self.mid_tx, "depth": d}[self.tx_ctrl_class]
        self.m = 2 + self.m_raw % (d - 1)  # 2 .. D
        self.m1 = 1 + self.m1_raw % (self.m - 1)  # 1 .. m-1
        self.logger.info(
            "INFO-DRAW seed=%d mid_tx=%d mid_rx=%d tx_ctrl_wm=%d (%s) m=%d m1=%d",
            self.seed,
            self.mid_tx,
            self.mid_rx,
            self.tx_ctrl,
            self.tx_ctrl_class,
            self.m,
            self.m1,
        )

    # ---- step 6 and 7 -------------------------------------------------
    async def _tx_stall_leg(self) -> dict:
        chk = "CHK-SPI-TXSTALL"
        lanes = LANES[self.speed]
        m, m1 = self.m, self.m1
        words = [self._word() for _ in range(m)]
        self.tx_words = words
        self._tq_samples = []
        await self._clean()
        self._gate(True)
        fmark = self.sb.frame_mark()
        mark = self.pads.mark()
        await self.ops.issue_command(command_word(4 * m - 1, speed=self.speed, direction=DIR_TX))
        st_pre = await self.ops.read_status()
        self._info_txstall(st_pre, "pre_push")
        self._info_txqd_active(st_pre, mark, 0, "pre_push")
        self._chk_qd_idle(st_pre, "pre_push", 0, 0)
        for w in words[:m1]:
            await self.ops.push_tx(w)
        pre = 4 * m1 * 8 // lanes
        try:
            await self.pads.wait_leading_edges(pre, mark, self._seg_bound(4 * m1, self.speed))
        except AssertionError as exc:
            self._fail(chk, f"sck cycles of the first {m1} words: {exc}")
        st0 = await self._poll(lambda s: s.txstall == 1, self._seg_bound(4, 0), "TXSTALL=1", chk)
        self._info_txstall(st0, "tx_stall")
        self._info_txqd_active(st0, mark, m1, "tx_stall_start")
        await self._clocks(self._stall_win())
        st1 = await self._graded_status(SPI_FIFO_QD_TXQD)
        self._chk_txqd_active(st1, mark, m1, self._tq_samples)
        self._info_txqd_active(st1, mark, m1, "tx_stall_end")
        edges = len(self.pads.sck_edges_between(st0.clk1, st1.clk0))
        span = st1.clk0 - st0.clk1
        self.logger.info(
            "INFO-TX-STALL-WINDOW seed=%d m=%d m1=%d clocks=%d (>= %d) sck_edges=%d cycles_before=%d "
            "start: %s end: %s",
            self.seed,
            m,
            m1,
            span,
            self._stall_win(),
            edges,
            self.pads.leading_edges_since(mark),
            st0.fmt(),
            st1.fmt(),
        )
        if st1.txstall != 1:
            fc = field_compare(st1.raw, ST_TXSTALL, ST_TXSTALL)
            self._fail(chk, f"end of the stall window: {fc.fields()}")
        if edges != 0:
            self._fail(chk, f"sck_edges_in_stall={edges} with TXSTALL=1")
        await self._clocks(self.tx_gap)
        for w in words[m1:]:
            await self.ops.push_tx(w)
        # TXSTALL must drop while the segment still runs: a host that holds it
        # until the segment ends shows its first TXSTALL=0 read with chip
        # select high. The words left after the last write keep chip select
        # low for longer than one STATUS read.
        st2 = await self._poll(
            lambda s: s.txstall == 0 or not self.pads.cs_low(),
            self._seg_bound(4 * m, self.speed),
            "TXSTALL=0 or chip select high",
            chk,
        )
        in_seg = int(self.pads.cs_low())
        self._info_txqd_active(st2, mark, m, "tx_stall_released")
        if st2.txstall != 0 or not in_seg:
            self._fail(
                chk, f"TXSTALL still set with the data written: in_segment={in_seg} {st2.fmt()}"
            )
        try:
            await self.ops.wait_segment_done(
                self.pads, mark, windows=1, bound_clks=self._seg_bound(4 * m, self.speed)
            )
        except AssertionError as exc:
            self._fail(chk, f"segment not done: {exc}")
        cycles = self.pads.leading_edges_since(mark)
        exp = 4 * m * 8 // lanes
        if cycles != exp:
            self._fail(chk, f"cycles={cycles}/{exp}")
        self._tx_expect(fmark, words, leg="tx_stall")
        return {"cycles": cycles, "exp": exp, "st1": st1, "after": st2.txstall}

    async def _tx_stall_control(self, res: dict) -> None:
        chk = "CHK-SPI-TXSTALL"
        await self._clean()
        m = self.m
        for w in self.tx_words:
            await self.ops.push_tx(w)
        fmark = self.sb.frame_mark()
        mark = self.pads.mark()
        n0 = len(self.ops.status_log)
        await self.ops.issue_command(command_word(4 * m - 1, speed=self.speed, direction=DIR_TX))
        deadline = self.pads.now() + self._seg_bound(4 * m, self.speed)
        while True:
            st = await self.ops.read_status()
            if self._done_read(st, mark, 1):
                break
            if self.pads.now() > deadline:
                self._fail(chk, f"control segment not done ({st.fmt()})")
        reads = self.ops.status_log[n0:]
        wins = self.pads.windows_since(mark)
        inside = [
            s
            for s in reads
            if any(w.start <= s.clk0 and s.clk1 < w.end for w in wins if w.end is not None)
        ]
        stalled = [s for s in inside if s.txstall]
        cycles = self.pads.leading_edges_since(mark)
        self.logger.info(
            "INFO-TX-STALL-CONTROL seed=%d reads=%d reads_cs_low=%d txstall_set=%d cycles=%d/%d",
            self.seed,
            len(reads),
            len(inside),
            len(stalled),
            cycles,
            res["exp"],
        )
        if not inside:
            self._ctrl_missing(chk, "no STATUS read taken while chip select is low")
        if stalled:
            self._fail(chk, f"control: TXSTALL=1 with every word written ({stalled[0].fmt()})")
        self._tx_expect(fmark, self.tx_words, leg="tx_stall_control")
        self._gate(True)
        self.logger.info(
            "%s PASS seed=%d width=%s gap_clk=%d txstall=1 sck_edges_in_stall=0 "
            "txstall_after_push=%d cycles=%d/%d control_gap0_txstall=0 m=%d m1=%d "
            "control_reads_cs_low=%d status_masked=0x%x mask=0x%x",
            chk,
            self.seed,
            self._w,
            self.tx_gap,
            res["after"],
            res["cycles"],
            res["exp"],
            self.m,
            self.m1,
            len(inside),
            res["st1"].raw & ST_TXSTALL,
            ST_TXSTALL,
        )

    # ---- step 8 and 9 -------------------------------------------------
    async def _tx_wm_leg(self) -> None:
        chk = "CHK-SPI-WM"
        d = self.tx_depth
        wts = [0]
        if d + 1 <= TX_WM_MAX:
            wts.append(d + 1)
        else:
            self.logger.info(
                "INFO-TX-WATERMARK seed=%d depth+1=%d above %d: skipped",
                self.seed,
                d + 1,
                TX_WM_MAX,
            )
        wts.append(self.tx_ctrl)
        n0 = len(self.ops.status_log)
        flag_reads = 0
        flag_qs: list[int] = []
        await self._clean()
        for wt in wts:
            self._gate(True)
            await self._write_control(tx_wm=wt)
            qs = sorted({q for q in (0, 1, wt - 1, wt, d) if 0 <= q <= d})
            occ = 0
            for q in qs:
                while occ < q:
                    await self.ops.push_tx(self._word())
                    occ += 1
                st = await self._poll(
                    lambda s, q=q: s.txqd == q and s.active == 0,
                    20_000,
                    f"TXQD={q} with ACTIVE=0",
                    chk,
                )
                flag_reads += self._chk_flags(self.ops.status_log[n0:], f"leg=tx_wm wm={wt} q={q}")
                n0 = len(self.ops.status_log)
                flag_qs.append(st.txqd)
                flag = st.txwm
                expect = int(q < wt)
                fc = field_compare(st.raw, expect * ST_TXWM, ST_TXWM)
                if not fc.ok:
                    self._fail(chk, f"side=tx wm={wt} q={q} flag={flag} expect={expect}")
                self.logger.info(
                    "%s PASS seed=%d side=tx wm=%d q=%d flag=%d expect=%d status_masked=0x%x "
                    "mask=0x%x",
                    chk,
                    self.seed,
                    wt,
                    q,
                    flag,
                    expect,
                    st.raw & ST_TXWM,
                    ST_TXWM,
                )
            await self._sw_rst()
        self.logger.info(
            "CHK-SPI-QD PASS seed=%d leg=tx_wm idle_flag_reads=%d txqd=%s",
            self.seed,
            flag_reads,
            ",".join(map(str, flag_qs)),
        )
        await self._write_control(tx_wm=0)

    async def _tx_wm_control(self) -> None:
        await self._clean()
        await self._write_control(tx_wm=1)
        try:
            st = await self._poll(lambda s: s.txwm == 1, 20_000, "TXWM=1", "CHK-SPI-WM")
        except AssertionError as exc:
            self._ctrl_missing("CHK-SPI-WM", f"TX_WATERMARK=1 never gave TXWM=1: {exc}")
        if st.txqd != 0:
            self._ctrl_missing("CHK-SPI-WM", f"TXWM=1 read shows TXQD={st.txqd}, not 0")
        self.logger.info("CTRL-SPI-WM seed=%d side=tx wm=1 q=0 flag=1", self.seed)
        await self._write_control(tx_wm=0)

    # ---- step 10 and 11 -----------------------------------------------
    async def _rx_wm_leg(self) -> dict:
        chk = "CHK-SPI-WM"
        vals = {"zero": 0, "one": 1, "mid": self.mid_rx}
        steps_ok = 0
        for name in self.rx_order:
            wr = vals[name]
            self._gate(True)
            await self._write_control(rx_wm=wr)
            back = (await self.ops.rd(CONTROL) & CTRL_RX_WM) >> RX_WM_LSB
            if back != wr:
                self._ctrl_missing(chk, f"side=rx CONTROL.RX_WATERMARK reads {back}, wrote {wr}")
            self.logger.info(
                "CTRL-SPI-WM seed=%d side=rx wm=%d control_rx_watermark=%d", self.seed, wr, back
            )
            rs = ([wr - 1] if wr >= 1 else []) + [wr + 1]
            pending = None
            for r in rs:
                if pending is not None:
                    self._rx_expect(pending, await self._drain_words(), leg=f"rx_wm_{wr}_q{r - 2}")
                    pending = None
                await self._clean()
                self._gate(True)
                if r > 0:
                    pending = await self._rx_segment(r, self.speed, chk)
                st = await self._poll(
                    lambda s, r=r: s.rxqd == r and s.active == 0,
                    20_000,
                    f"RXQD={r} with ACTIVE=0",
                    chk,
                )
                self._chk_qd_idle(st, f"rx_wm wr={wr} r={r}", 0, r)
                expect = 1 if r > wr else 0
                fc = field_compare(st.raw, expect * ST_RXWM, ST_RXWM)
                if not fc.ok:
                    self._fail(chk, f"side=rx wm={wr} q={r} flag={st.rxwm} expect={expect}")
                self.logger.info(
                    "%s PASS seed=%d width=%s side=rx wm=%d q=%d flag=%d expect=%d "
                    "status_masked=0x%x mask=0x%x",
                    chk,
                    self.seed,
                    self._w,
                    wr,
                    r,
                    st.rxwm,
                    expect,
                    st.raw & ST_RXWM,
                    ST_RXWM,
                )
            # Step 11: drain after the Wr+1 run; each read lowers RXQD by 1.
            prev = rs[-1]
            crossed = False
            at_wm = False
            words: list[int] = []
            while True:
                st = await self.ops.read_status()
                if st.rxempty:
                    break
                words.append(await self.ops.rd(RXDATA))
                st2 = await self._poll(
                    lambda s, p=prev: s.rxqd != p, 20_000, f"RXQD below {prev}", "CHK-SPI-QD"
                )
                if st2.active != 0 or st2.rxqd != prev - 1:
                    self._fail(
                        "CHK-SPI-QD",
                        f"RXDATA read at RXQD={prev} gave RXQD={st2.rxqd} active={st2.active}",
                    )
                steps_ok += 1
                prev = st2.rxqd
                if st2.rxqd == wr:
                    if st2.rxwm != 1:
                        self._fail("CHK-SPI-WM-EQ", f"side=rx wm={wr} q={wr} flag=0 expect=1")
                    at_wm = True
                    self.logger.info(
                        "CHK-SPI-WM-EQ PASS seed=%d width=%s side=rx wm=%d q=%d flag=%d "
                        "expect=1 status_masked=0x%x mask=0x%x",
                        self.seed,
                        self._w,
                        wr,
                        wr,
                        st2.rxwm,
                        st2.raw & ST_RXWM,
                        ST_RXWM,
                    )
                    self.logger.info(
                        "INFO-SPI-WM seed=%d side=rx wm=%d q=%d flag=%d chk=CHK-SPI-WM-EQ",
                        self.seed,
                        wr,
                        wr,
                        st2.rxwm,
                    )
                if wr >= 1 and st2.rxqd == wr - 1:
                    if st2.rxwm != 0:
                        self._fail(chk, f"side=rx crossing=out wm={wr} q={wr - 1} flag=1")
                    crossed = True
                    self.logger.info(
                        "%s PASS seed=%d width=%s side=rx crossing=out wm=%d q=%d flag=0 "
                        "status_masked=0x%x mask=0x%x",
                        chk,
                        self.seed,
                        self._w,
                        wr,
                        wr - 1,
                        st2.raw & ST_RXWM,
                        ST_RXWM,
                    )
            if not at_wm:
                self._fail("CHK-SPI-WM-EQ", f"side=rx wm={wr}: the drain never reached RXQD={wr}")
            if wr >= 1 and not crossed:
                self._fail(
                    chk, f"side=rx crossing=out wm={wr}: the drain never reached RXQD={wr - 1}"
                )
            if pending is not None:
                self._rx_expect(pending, words, leg=f"rx_wm_{wr}_q{rs[-1]}")
            await self._sw_rst()
        return {"rxqd_steps": steps_ok}

    # ---- step 12 and 13 -----------------------------------------------
    async def _cmdqd_leg(self) -> None:
        chk = "CHK-SPI-CMDQD"
        await self._clean()
        self._gate(True)
        n0 = len(self.ops.status_log)
        mark0 = self.pads.mark()
        # CHK-SPI-CMDQD-DEPTH compares the CMDQD of every STATUS read from here
        # to the read that ends step 13.
        set_spi_fifo_qd_graded_read(SPI_FIFO_QD_CMDQD)
        # An 8-byte Tx head with one word queued: the core sends that word and
        # holds the segment in TXSTALL with ACTIVE=1 until one more word arrives.
        head = [self._word(), self._word()]
        fmark = self.sb.frame_mark()
        await self.ops.push_tx(head[0])
        await self.ops.issue_command(command_word(7, speed=self.speed, direction=DIR_TX))
        try:
            st = await self._poll(
                lambda s: s.active == 1 and s.txstall == 1, 20_000, "ACTIVE=1 and TXSTALL=1", chk
            )
        except AssertionError as exc:
            self._ctrl_missing(chk, f"the head segment is not held (ACTIVE=1, TXSTALL=1): {exc}")
        c0 = st.cmdqd
        prev = c0
        accepted = 0
        trail = [f"c0={c0}"]
        # Control reads of CHK-SPI-CMDQD-DEPTH: the CMDQD of each READY=1 read
        # below the bound, with the clocks from the last accepted COMMAND write
        # to the first READY=1 read after it.
        ctrl_reads: list[tuple[int, int]] = []
        t_acc = self.pads.now()
        t_ready: int | None = None
        for _ in range(self.n_cmds):
            st = await self.ops.read_status()
            if not st.ready:
                trail.append(f"ready=0@cmdqd={st.cmdqd}")
                break
            if t_ready is None:
                t_ready = self.pads.now()
            if accepted and st.cmdqd < CMD_DEPTH:
                ctrl_reads.append((st.cmdqd, t_ready - t_acc))
            await self.ops.wr(COMMAND, command_word(0, speed=0, direction=DIR_DUMMY))
            t_acc, t_ready = self.pads.now(), None
            accepted += 1
            # The CMDQD change per accepted COMMAND is logged, not graded. The
            # texts conflict: CMDQD counts "unread 32-bit words [...] in the
            # command segment queue" (spi_host.hjson:320-321) and "unprocessed
            # segments [...] in the FIFO" (theory_of_operation.md:394), but a
            # descriptor can wait "in the Command Clock Domain Crossing"
            # (programmers_guide.md:143), where CMDQD need not count it. The
            # 20000-clock read loop only bounds the wait for the log line.
            step_end = self.pads.now() + 20_000
            while True:
                st2 = await self.ops.read_status()
                if t_ready is None and st2.ready:
                    t_ready = self.pads.now()
                if st2.cmdqd != prev or self.pads.now() > step_end:
                    break
            self.logger.info(
                "INFO-SPI-CMDQD-STEP seed=%d prev=%d after=%d moved=%d",
                self.seed,
                prev,
                st2.cmdqd,
                int(st2.cmdqd != prev),
            )
            prev = st2.cmdqd
            trail.append(f"cmdqd={st2.cmdqd} ready={st2.ready}")
        self.logger.info("INFO-CMDQD seed=%d n=%d %s", self.seed, self.n_cmds, " ".join(trail))
        if accepted == 0:
            self._ctrl_missing(chk, "no COMMAND accepted behind the held head")
        full_st, lat_max = await self._cmdq_fill(prev, accepted, t_acc, t_ready, ctrl_reads, trail)
        accepted = full_st[1]
        held = full_st[0].cmdqd
        ready = full_st[0].ready

        # Step 13: release the queue.
        await self.ops.push_tx(head[1])
        try:
            await self.pads.wait_windows(1 + accepted, mark0, 200_000)
        except AssertionError as exc:
            self._fail(chk, f"cs_windows short after release: {exc}")
        st = await self._poll(
            lambda s: s.active == 0 and s.cmdqd == 0, 20_000, "ACTIVE=0 and CMDQD=0", chk
        )
        set_spi_fifo_qd_graded_read(0)
        got = len(self.pads.windows_since(mark0))
        if got != 1 + accepted:
            self._fail(chk, f"cs_windows={got}/{1 + accepted}")
        self._tx_expect(fmark, head, leg="cmdqd_head")
        for k in range(accepted):
            self._expect(fmark + 1 + k, [(1, "dummy", 1)], leg=f"cmdqd_dummy{k}")
        self.logger.info(
            "%s PASS seed=%d width=%s queued=%d cmdqd=%d ready=%d cs_windows=%d/%d drained=1 c0=%d",
            chk,
            self.seed,
            self._w,
            accepted,
            held,
            ready,
            got,
            1 + accepted,
            c0,
        )
        reads = self.ops.status_log[n0:]
        top = max(s.cmdqd for s in reads)
        dchk = "CHK-SPI-CMDQD-DEPTH"
        line = (
            f"width={self._w} status_reads={len(reads)} max_cmdqd={top} bound={CMD_DEPTH} "
            f"queued={accepted} full_win={CMDQ_FULL_WIN} control_below={len(ctrl_reads)} "
            f"control_cmdqd={ctrl_reads[0][0]} control_ready_clks_max={lat_max}"
        )
        if top > CMD_DEPTH:
            self._fail(dchk, line)
        self.logger.info("%s PASS seed=%d %s", dchk, self.seed, line)
        bump_spi_fifo_qd_pass()
        await spi_lane_fcov(TEST, "cmdq", lanes=LANES[self.speed])
        self.logger.info(
            "INFO-SPI-CMDQD-FULL seed=%d width=%s full_cmdqd=%d c0=%d queued=%d trail=%s",
            self.seed,
            self._w,
            held,
            c0,
            accepted,
            " ".join(trail),
        )
        await self._sw_rst()

    async def _cmdq_fill(
        self,
        prev: int,
        accepted: int,
        t_acc: int,
        t_ready: int | None,
        ctrl_reads: list[tuple[int, int]],
        trail: list[str],
    ) -> tuple[tuple[SpiStatus, int], int]:
        """Fill the command queue behind the held head (CHK-SPI-CMDQD-DEPTH).

        Writes COMMANDs, each after a STATUS read with READY=1, until READY
        stays 0 for CMDQ_FULL_WIN clocks. ``t_acc`` is the clock of the last
        accepted COMMAND write and ``t_ready`` that of the first READY=1 read
        after it, None when no read showed READY=1 yet. Adds to ``ctrl_reads``
        the CMDQD of each READY=1 read below CMD_DEPTH and the clocks from
        ``t_acc`` to ``t_ready``.
        Returns ((the READY=0 read, the accepted count), the largest READY
        return time).
        """
        dchk = "CHK-SPI-CMDQD-DEPTH"
        lat_max = max((lat for _, lat in ctrl_reads), default=0)
        while True:
            deadline = self.pads.now() + CMDQ_FULL_WIN
            while True:
                st = await self.ops.read_status()
                if st.ready or self.pads.now() > deadline:
                    break
            if not st.ready:
                break
            if t_ready is None:
                t_ready = self.pads.now()
            lat = t_ready - t_acc
            lat_max = max(lat_max, lat)
            if st.cmdqd < CMD_DEPTH:
                ctrl_reads.append((st.cmdqd, lat))
            if accepted >= CMDQ_FILL_CAP:
                self._ctrl_missing(dchk, f"READY=1 after {accepted} accepted COMMANDs ({st.fmt()})")
            await self.ops.wr(COMMAND, command_word(0, speed=0, direction=DIR_DUMMY))
            t_acc, t_ready = self.pads.now(), None
            accepted += 1
            # The CMDQD step of a fill COMMAND is logged in the trail, not
            # graded: no sentence states the step near the full point, and a
            # descriptor can wait in the command clock domain crossing
            # (vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/programmers_guide.md:143).
            step_end = self.pads.now() + 20_000
            while True:
                st2 = await self.ops.read_status()
                if t_ready is None and st2.ready:
                    t_ready = self.pads.now()
                if st2.cmdqd != prev or self.pads.now() > step_end:
                    break
            if st2.cmdqd > CMD_DEPTH:
                self._fail(
                    dchk, f"width={self._w} cmdqd={st2.cmdqd} bound={CMD_DEPTH} queued={accepted}"
                )
            trail.append(f"fill_cmdqd={prev}->{st2.cmdqd} ready={st2.ready}")
            prev = st2.cmdqd
        trail.append(f"full@cmdqd={st.cmdqd} ready=0 win={CMDQ_FULL_WIN}")
        if not ctrl_reads:
            self._ctrl_missing(
                dchk, f"no READY=1 read with CMDQD below {CMD_DEPTH} after an accepted COMMAND"
            )
        if lat_max >= CMDQ_FULL_WIN:
            self._ctrl_missing(
                dchk,
                f"READY returns {lat_max} clocks after an accepted COMMAND, "
                f"not below the {CMDQ_FULL_WIN}-clock fill window",
            )
        return (st, accepted), lat_max

    # ---- step 14 -------------------------------------------------------
    async def _tx_full_active_leg(self) -> dict:
        chk = "CHK-SPI-QD"
        self._gate(False)
        await self._set_clkdiv(TXFULL_CLKDIV[LANES[self.speed]], chk)
        await self._clean()
        self._gate(True)
        d = self.tx_depth
        n = d + d  # K = D
        sent: list[int] = []
        fmark = self.sb.frame_mark()
        mark = self.pads.mark()
        await self.ops.issue_command(command_word(4 * n - 1, speed=self.speed, direction=DIR_TX))
        written = 0
        full = None
        idle_full = 0
        while written < n and idle_full < TXFULL_IDLE_READS:
            st = await self._graded_status(SPI_FIFO_QD_TXQD)
            self._chk_txqd_active(st, mark, written, self._tq_samples)
            if st.txfull and st.active:
                full = st
                break
            if st.txfull:
                idle_full += 1
                continue
            sent.append(self._word())
            await self.ops.wr(TXDATA, sent[-1])
            written += 1
        if full is None:
            self._ctrl_missing(
                chk,
                f"no TXFULL=1 with ACTIVE=1 after {written} of {n} words "
                f"(TXFULL=1 with ACTIVE=0 in {idle_full} STATUS reads)",
            )
        self.logger.info(
            "INFO-TX-FULL-ACTIVE seed=%d width=%s written=%d txqd=%d %s",
            self.seed,
            self._w,
            written,
            full.txqd,
            full.fmt(),
        )
        tq = self._tq_samples
        pairs = ",".join(f"{lo}/{q}/{b}" for q, lo, b in tq[:8])
        tq_line = (
            f"seed={self.seed} width={self._w} samples={len(tq)} "
            f"low/txqd/bound={pairs}{',...' if len(tq) > 8 else ''} "
            f"max_txqd={max((q for q, _, _ in tq), default=0)}"
        )
        if not any(lo for _, lo, _ in tq):
            self._ctrl_missing(
                "CHK-SPI-TXQD-ACTIVE", f"{tq_line} no graded read with a lower bound >= 1"
            )
        self.logger.info("CHK-SPI-TXQD-ACTIVE PASS %s", tq_line)
        while written < n:
            sent.append(self._word())
            await self.ops.push_tx(sent[-1])
            written += 1
        try:
            await self.ops.wait_segment_done(
                self.pads, mark, windows=1, bound_clks=self._seg_bound(4 * n, self.speed)
            )
        except AssertionError as exc:
            self._fail(chk, f"TX-full segment not done: {exc}")
        cycles = self.pads.leading_edges_since(mark)
        exp = 4 * n * 8 // LANES[self.speed]
        if cycles != exp:
            self._fail(chk, f"txfull_cycles={cycles}/{exp}")
        self._tx_expect(fmark, sent, leg="tx_full_active")
        await self._sw_rst()
        return {"txfull_cycles": (cycles, exp), "txfull_txqd": full.txqd}

    # ---- step 15 -------------------------------------------------------
    async def _rx_full_idle_leg(self) -> dict:
        chk = "CHK-SPI-QD"
        r = self.rx_depth
        await self._clean()
        self._gate(True)
        first = await self._rx_segment(r, self.speed, chk)
        st = await self.ops.read_status()
        self._chk_qd_idle(st, f"rx_full_idle R={r}", 0, r)
        if st.rxfull != 1:
            fc = field_compare(st.raw, ST_RXFULL, ST_RXFULL)
            self._fail(chk, f"rxfull_at_R=0 after an Rx segment of {r} words: {fc.fields()}")
        extra = self._rx_load(4)
        mark = self.pads.mark()
        await self.ops.issue_command(command_word(3, speed=self.speed, direction=DIR_RX))
        win = self._stall_win()
        bound = self._seg_bound(4, self.speed) + 4 * win
        ended = "timeout"
        for _ in range(bound):
            if self.pads.windows_since(mark):
                ended = "cs_high"
                break
            edges = self.pads.sck_edges
            last = max(mark.clk, edges[-1][0] if edges else 0)
            if self.pads.now() - last >= win and self.pads.cs_low():
                ended = "stall_window"
                break
            await self._clocks(1)
        if ended == "timeout":
            self._fail(chk, "extra Rx segment: neither chip select high nor a quiet stall window")
        st_x = await self.ops.read_status()
        graded = self._chk_qd_idle(st_x, f"rx_full_idle extra segment ended={ended}", 0, r)
        self.logger.info(
            "INFO-SPI-QD-EXTRA seed=%d width=%s graded=%d active=%d ended=%s",
            self.seed,
            self._w,
            int(graded),
            st_x.active,
            ended,
        )
        if st_x.rxqd > r:
            self._fail(chk, f"rxqd_after_extra={st_x.rxqd} max={r}")
        words = 0
        got: list[int] = []
        deadline = self.pads.now() + 4 * bound + 20_000 * (r + 2)
        while True:
            st = await self.ops.read_status()
            if not st.rxempty:
                got.append(await self.ops.rd(RXDATA))
                words += 1
            elif self._done_read(st, mark, 1):
                break
            if self.pads.now() > deadline:
                self._fail(chk, f"extra segment not done, words={words} ({st.fmt()})")
        # No sentence states how many words the RX path holds past RXFULL
        # (spi_host/doc/theory_of_operation.md:780 names "the RX FIFO plus any intervening
        # buffers", with no count), so the count is logged. A returned extra
        # word is compared with the data of its segment.
        self.logger.info(
            "INFO-SPI-RX-EXTRA seed=%d width=%s words_after_extra=%d rx_depth=%d",
            self.seed,
            self._w,
            words,
            r,
        )
        self._rx_expect(first, got[:r], leg="rx_full_idle")
        if words == r + 1:
            self._rx_expect(extra, got[r:], leg="rx_full_idle_extra")
        await self._sw_rst()
        return {
            "rxfull_at_R": 1,
            "rxqd_after_extra": st_x.rxqd,
            "words_after_extra": words,
            "ended": ended,
        }

    # ---- data frames at the current width --------------------------------
    async def _data_leg(self) -> None:
        """One Tx and one Rx frame of seeded length at the current width."""
        lanes = LANES[self.speed]
        pw = self.per_width[lanes]
        await self._clean()
        self._gate(True)
        for kind, n in (("tx", pw["tx_len"]), ("rx", pw["rx_len"])):
            data = self._data_bytes(n)
            segs = [(lanes, kind, data)]
            fmark = self.sb.frame_mark()
            delivered = await run_lane_frame(self.ops, segs, responder=self.rsp, order=self.order)
            self._expect(fmark, segs, delivered=delivered, leg=f"data_{kind}")

    # ---- watermark events in INTR_STATE.SPI_EVENT ------------------------
    async def _event_wm_leg(self) -> None:
        chk = "CHK-SPI-EVENT-WM"
        pw = self.per_width[LANES[self.speed]]
        r = self.rx_depth
        n_tx = 1 + pw["ev_tx_n_raw"] % min(EVENT_TX_WORDS_MAX, self.tx_depth)  # 1 .. 8
        k_tx = 1 + pw["ev_tx_k_raw"] % n_tx  # 1 .. n_tx
        # RX_WATERMARK 0 gives RXWM=1 at RXQD=0, so k_rx starts at 1.
        k_rx = 1 + pw["ev_rx_k_raw"] % (r - 1)  # 1 .. R-1
        n_rx = k_rx + 1 + pw["ev_rx_n_raw"] % (r - k_rx)  # k_rx+1 .. R
        for enabled in (1, 0):
            await self._event_tx(chk, n_tx, k_tx, enabled)
            await self._event_rx(chk, n_rx, k_rx, enabled)
        await self.ops.wr(EVENT_ENABLE, 0)
        await self._write_control(tx_wm=0, rx_wm=0x7F)

    async def _event_setup(self, chk: str, side: str, k: int, enabled: int) -> tuple[int, int]:
        """Write watermark k and EVENT_ENABLE of ``side``; return both as read back."""
        if side == "tx":
            await self._write_control(tx_wm=k)
            event, mask, lsb = EVT_TXWM, CTRL_TX_WM, TX_WM_LSB
        else:
            await self._write_control(rx_wm=k)
            event, mask, lsb = EVT_RXWM, CTRL_RX_WM, RX_WM_LSB
        want = event if enabled else 0
        await self.ops.wr(EVENT_ENABLE, want)
        wm = (await self.ops.rd(CONTROL) & mask) >> lsb
        event_enable = await self.ops.rd(EVENT_ENABLE)
        if (wm, event_enable) != (k, want):
            self._ctrl_missing(
                chk,
                f"width={self._w} side={side} readback wm={wm} want={k} "
                f"event_enable=0x{event_enable:x} want=0x{want:x}",
            )
        return wm, event_enable

    async def _event_tx(self, chk: str, n: int, k: int, enabled: int) -> None:
        """TX_WATERMARK k, n >= k words queued, then a Tx segment drains them."""
        await self._clean()
        self._gate(True)
        setup = await self._event_setup(chk, "tx", k, enabled)
        words = [self._word() for _ in range(n)]
        for word in words:
            await self.ops.push_tx(word)
        st0 = await self._poll(
            lambda s: s.txqd == n and s.active == 0, 20_000, f"TXQD={n} with ACTIVE=0", chk
        )
        ist0 = await self.ops.rd(INTR_STATE)
        fmark = self.sb.frame_mark()
        mark = self.pads.mark()
        await self.ops.issue_command(command_word(4 * n - 1, speed=self.speed, direction=DIR_TX))
        try:
            await self.ops.wait_segment_done(
                self.pads, mark, windows=1, bound_clks=self._seg_bound(4 * n, self.speed)
            )
        except AssertionError as exc:
            self._fail(chk, f"width={self._w} side=tx segment not done: {exc}")
        st1 = await self.ops.read_status()
        ist1 = await self.ops.rd(INTR_STATE)
        self._tx_expect(fmark, words, leg=f"event_tx_en{enabled}")
        self._grade_event(chk, "tx", setup, n, enabled, (st0.txwm, ist0), (st1.txwm, ist1))

    async def _event_rx(self, chk: str, n: int, k: int, enabled: int) -> None:
        """RX_WATERMARK k, then an Rx segment of n > k words with no RXDATA read."""
        await self._clean()
        self._gate(True)
        setup = await self._event_setup(chk, "rx", k, enabled)
        st0 = await self._poll(
            lambda s: s.rxqd == 0 and s.active == 0, 20_000, "RXQD=0 with ACTIVE=0", chk
        )
        ist0 = await self.ops.rd(INTR_STATE)
        pending = await self._rx_segment(n, self.speed, chk)
        st1 = await self._poll(
            lambda s: s.rxqd == n and s.active == 0, 20_000, f"RXQD={n} with ACTIVE=0", chk
        )
        ist1 = await self.ops.rd(INTR_STATE)
        self._rx_expect(pending, await self._drain_words(), leg=f"event_rx_en{enabled}")
        self._grade_event(chk, "rx", setup, n, enabled, (st0.rxwm, ist0), (st1.rxwm, ist1))

    def _grade_event(
        self, chk: str, side: str, setup: tuple, n: int, enabled: int, before: tuple, after: tuple
    ) -> None:
        wm, event_enable = setup
        flag0, ev0 = before[0], int(bool(before[1] & INTR_SPI_EVENT))
        flag1, ev1 = after[0], int(bool(after[1] & INTR_SPI_EVENT))
        expect = 1 if enabled else 0
        line = (
            f"width={self._w} side={side} wm={wm} words={n} event_enable=0x{event_enable:x} "
            f"flag_before={flag0} spi_event_before={ev0} flag_after={flag1} "
            f"spi_event_after={ev1} expect={expect} intr_state=0x{after[1]:08x}"
        )
        if flag0 != 0 or ev0 != 0 or flag1 != 1:
            self._ctrl_missing(chk, line)
        if ev1 != expect:
            self._fail(chk, line)
        self.logger.info("%s PASS seed=%d %s", chk, self.seed, line)

    # ---- CONTROL.SW_RST abort at the current width -------------------------
    async def _abort_leg(self) -> None:
        chk = "CHK-SPI-SWRST-ABORT"
        dut = cocotb.top
        lanes = LANES[self.speed]
        pw = self.per_width[lanes]
        nwords = min(ABORT_WORDS, self.tx_depth)
        total = 4 * nwords * 8 // lanes
        t = 1 + pw["abort_t_raw"] % (total // 2)
        pre_exp_oe = TX_OE_MASK[lanes]
        await self._clean()
        self._gate(True)
        # The monitor never sees the Rx frame or the frame that the abort cuts.
        await self._session_end()
        # Work for SW_RST to flush in each queue: RXDATA words of a finished Rx
        # segment stay unread, and a second COMMAND waits behind the Tx segment.
        rx_bytes = 4 * ABORT_RX_WORDS
        await self.ops.issue_command(command_word(rx_bytes - 1, speed=self.speed, direction=DIR_RX))
        await self._poll(
            lambda s: s.active == 0 and s.cmdqd == 0 and s.rxqd == ABORT_RX_WORDS,
            self._seg_bound(rx_bytes, self.speed),
            f"abort Rx segment done: RXQD={ABORT_RX_WORDS}",
            chk,
        )
        for _ in range(nwords):
            await self.ops.push_tx(self._word())
        mark = self.pads.mark()
        await self.ops.issue_command(
            command_word(4 * nwords - 1, speed=self.speed, direction=DIR_TX)
        )
        await self.ops.issue_command(command_word(3, speed=self.speed, direction=DIR_TX))
        try:
            await self.pads.wait_leading_edges(t, mark, self._seg_bound(4 * nwords, self.speed))
        except AssertionError as exc:
            self._ctrl_missing(chk, f"width={self._w} dir=tx t={t}: {exc}")
        # Control: one STATUS read shows a TX word, an RX word and a queued
        # command, with the Tx segment still active.
        pre = await self.ops.read_status()
        # Control: the last pad sample before the SW_RST write shows the Tx
        # segment in flight, chip select low and its data lanes driven.
        cs_low = int(self.pads.cs_low())
        pre_sd_oe, pre_cs_n = _val(dut.spi_sd_oe_o), _val(dut.spi_cs_n_o)
        await self.ops.wr(CONTROL, self.ctrl | CTRL_SW_RST)
        await self._poll(
            lambda s: s.txempty == 1 and s.rxempty == 1,
            20_000,
            "SW_RST: TXEMPTY=1 and RXEMPTY=1",
            chk,
        )
        # The release write sets OUTPUT_EN and SPIEN again, so only a read
        # before it shows that SW_RST leaves them set.
        hold_mask = CTRL_SPIEN | CTRL_SW_RST | CTRL_OUTPUT_EN | CTRL_TX_WM | CTRL_RX_WM
        hold = await self.ops.rd(CONTROL) & hold_mask
        exp_hold = self.ctrl | CTRL_SW_RST
        await ReadOnly()
        hold_cs_oe, hold_sck_oe = _val(dut.spi_cs_oe_o), _val(dut.spi_sck_oe_o)
        await ClockCycles(dut.clk_i, 1)
        await self.ops.wr(CONTROL, self.ctrl)
        await ReadOnly()
        sd_oe, cs_n = _val(dut.spi_sd_oe_o), _val(dut.spi_cs_n_o)
        cs_oe, sck_oe = _val(dut.spi_cs_oe_o), _val(dut.spi_sck_oe_o)
        await ClockCycles(dut.clk_i, 1)
        st = await self.ops.read_status()
        cycles = self.pads.leading_edges_since(mark)
        self.rsp.clear()
        exp_sd_oe = 0
        line = (
            f"width={self._w} dir=tx words={nwords} t={t} cycles={cycles}/{total} "
            f"cs_low_at_sw_rst={cs_low} pre_cs_n={pre_cs_n} "
            f"pre_sd_oe={_bin4(pre_sd_oe)} expect_pre_sd_oe={pre_exp_oe:04b} "
            f"sd_oe={sd_oe} expect_sd_oe={exp_sd_oe} cs_n={cs_n} "
            f"pre_active={pre.active} pre_txqd={pre.txqd} pre_rxqd={pre.rxqd} "
            f"pre_cmdqd={pre.cmdqd} txqd={st.txqd} rxqd={st.rxqd} cmdqd={st.cmdqd} "
            f"hold_control=0x{hold:08x} expect_hold_control=0x{exp_hold:08x} "
            f"hold_cs_oe={hold_cs_oe} hold_sck_oe={hold_sck_oe} "
            f"output_en={int(bool(hold & CTRL_OUTPUT_EN))} cs_oe={cs_oe} sck_oe={sck_oe} "
            f"expect_cs_oe=1 expect_sck_oe=1 control_pre_enable_cs_oe={self.pre_en_oe[0]} "
            f"control_pre_enable_sck_oe={self.pre_en_oe[1]}"
        )
        if not self.ctrl & CTRL_OUTPUT_EN or self.pre_en_oe != (0, 0):
            self._ctrl_missing(chk, line)
        if not cs_low or pre_cs_n != 0 or pre_sd_oe != pre_exp_oe or cycles >= total:
            self._ctrl_missing(chk, line)
        if not pre.active or not pre.txqd or not pre.rxqd or not pre.cmdqd:
            self._ctrl_missing(chk, line)
        if hold != exp_hold or hold_cs_oe != 1 or hold_sck_oe != 1:
            self._fail(chk, line)
        if sd_oe != exp_sd_oe or cs_n != 1 or st.txqd or st.rxqd or st.cmdqd:
            self._fail(chk, line)
        if cs_oe != 1 or sck_oe != 1:
            self._fail(chk, line)
        self.logger.info("%s PASS seed=%d %s", chk, self.seed, line)
        await spi_lane_fcov(TEST, "abort", lanes=lanes, abort=0)

        # One clean frame at the same width: Tx then Rx, CSAAT on the Tx segment.
        await self._session_start()
        segs = [
            (lanes, "tx", self._data_bytes(pw["clean_tx"])),
            (lanes, "rx", self._data_bytes(pw["clean_rx"])),
        ]
        fmark = self.sb.frame_mark()
        delivered = await run_lane_frame(self.ops, segs, responder=self.rsp, order=self.order)
        self._expect(fmark, segs, delivered=delivered, leg="after_sw_rst")

    # ---- step 16 and the CHK-SPI-QD verdict ------------------------------
    def _flag_pairs(self, qd: dict, log0: int) -> None:
        """CHK-SPI-QD over the STATUS reads of the current width (from index ``log0``)."""
        chk = "CHK-SPI-QD"
        log = self.ops.status_log[log0:]
        both = [s for s in log if (s.txfull and s.txempty) or (s.rxfull and s.rxempty)]
        seen = {
            f: int(any(getattr(s, f) for s in log))
            for f in ("txfull", "txempty", "rxfull", "rxempty")
        }
        if both:
            self._fail(chk, f"pairs_both_set={len(both)} first: {both[0].fmt()}")
        flag_reads = self._chk_flags(log, f"width={self._w}")
        # Reads with 0 < RXQD < depth while the RX FIFO drains from RXFULL=1.
        draining = False
        drain_reads = 0
        for s in log:
            draining = s.rxqd != 0 and (draining or bool(s.rxfull))
            drain_reads += int(draining and not s.active and s.rxqd < RX_DEPTH_WORDS)
        if not drain_reads:
            self._ctrl_missing(
                chk,
                f"width={self._w} no read with ACTIVE=0 and 0 < RXQD < {RX_DEPTH_WORDS} "
                f"in a drain from RXFULL=1 ({len(log)} STATUS reads)",
            )
        missing = [f for f, v in seen.items() if not v]
        if missing:
            self._ctrl_missing(chk, f"flags never set in {len(log)} STATUS reads: {missing}")
        if qd["rxqd_steps"] == 0:
            self._ctrl_missing(chk, "no RXDATA read with ACTIVE=0 was graded")
        got, exp = qd["txfull_cycles"]
        self._gate(True)
        self.logger.info(
            "%s PASS seed=%d width=%s idle=1 rxqd_step_ok=1 txfull_active=1 txfull_cycles=%d/%d "
            "rxfull_at_R=1 rxqd_after_extra=%d max=%d words_after_extra_obs=%d pairs_both_set=0 "
            "seen_txfull=1 seen_txempty=1 seen_rxfull=1 seen_rxempty=1 rxqd_steps=%d "
            "txfull_txqd=%d extra_ended=%s status_reads=%d idle_flag_reads=%d "
            "rx_drain_from_full_reads=%d",
            chk,
            self.seed,
            self._w,
            got,
            exp,
            qd["rxqd_after_extra"],
            self.rx_depth,
            qd["words_after_extra"],
            qd["rxqd_steps"],
            qd["txfull_txqd"],
            qd["ended"],
            len(log),
            flag_reads,
            drain_reads,
        )
