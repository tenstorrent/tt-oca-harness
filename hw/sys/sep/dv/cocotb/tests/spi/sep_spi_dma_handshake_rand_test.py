# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SPI-to-DMA hardware handshake: the trigger mask, GO persistence, the stop and no CHUNK_DONE.

The Secure DMA copies the SPI receive data register (``0x10B0_0024``, WRAP) to
SEP SRAM (INCREMENT) in hardware handshake mode, one chunk of CHUNK_DATA_SIZE
per SPI trigger (``hw/sys/sep/doc/dma.adoc``, OCAH Modifications;
``secure_dma.adoc``, CONTROL.HARDWARE_HANDSHAKE_ENABLE, CONTROL.GO,
STATUS.CHUNK_DONE, HANDSHAKE_INTR_ENABLE). The SPI trigger is the registered OR
of ``TXQD < TX_WATERMARK`` and ``RXQD >= RX_WATERMARK`` and does not depend on
EVENT_ENABLE or INTR_ENABLE (``hw/sys/sep/doc/spi.adoc``, DMA Trigger). Every
run except the TX-term cell sets TX_WATERMARK 0, so only the RX term raises the
trigger there.

The SPI responder is ``OcahSpiFlash`` bound on four lanes (``mode="quad_io"``,
``dq_out`` = ``spi_sd_o``, ``dq_in`` = ``spi_sd_i``); the testlist entry
passes ``+sep_spi_four_lane`` so the DUT receives ``spi_sd_i`` on every lane
(``tb/tb_top.sv``), and the leaf fails at start without it. The flash holds
unique words at address 0 for the READ (0x03) of the handshake runs, and
seeded data at three seeded addresses for the lane reads. The leaf builds one
``SepSpiByteOrder`` (``env/sep_spi_lane_responder.py``): every RXDATA word and
every destination word is graded against the flash-model bytes in the
ByteOrder = 1 order of OpenTitan spi_host "Input and Output Byte Ordering":
the first wire byte is bits 7:0 (``spi_controller.rdl:124-127``). The command
and address bytes are pushed with the first byte in TXDATA[7:0], in the same
order.

Runs, each from a cold reset (``rst_ni`` pulse, bounded wait for
``dbg_sep_reset_n_o``), since CFG_REGWEN locks the DMA configuration while a
handshake run keeps GO set:

* depth check (control): an Rx segment of 4*(W+1) bytes with no reader must not
  fill the RX FIFO; the leaf then drains the words;
* reference run (control): the host reads the flash stream through RXDATA; the
  sentinel is drawn as a word that equals no reference word;
* trigger cell: RX_WATERMARK = W_eq, drawn 1..4, with the chunk C = 4*W_eq
  bytes (C/4 == W); the host receives W_eq-1 words, then one more word;
* lane reads: one read at x1, x2 and x4, in a seeded order (READ 0x03, a drawn
  one of 0x3B/0xBB, a drawn one of 0x6B/0xEB), seeded address and length;
* normal-mode control: a 4096-byte memory-to-memory copy in chunks of 1024
  (no SPI traffic, no session), before the handshake run;
* handshake run, mask bit 0 set: the poll for the last word of chunk n sets
  t_fill, the window length of every later run (never an expected value);
* masked run, mask bit 0 clear and the drawn upper bits; the leaf drains the
  words after the check;
* stop run: n_stop chunks move; with GO still 1, a second Rx segment of W+1
  words after the trigger fell moves the next chunk; firmware clears GO, more
  Rx data arrives; the leaf drains the words after the check;
* interrupt-clear run, mask bit 0 set, CLEAR_INTR_SRC bit 0 = 1 and
  CLEAR_INTR_BUS bit 0 = 1, INTR_SRC_ADDR_0 a SEP SRAM word outside the
  destination, INTR_SRC_WR_VAL_0 a drawn word that differs from the word the
  leaf writes there first; the same copy as the handshake run. CLEAR_INTR_SRC
  bits 10:1 are a drawn mask, neither 0 nor 0x3FF; CLEAR_INTR_BUS is 1 on
  every source, enabled or disabled, so a clear write of any source reaches
  the DMA master tap and its SRAM word. INTR_SRC_ADDR_1..10 are distinct drawn SRAM words below the
  destination (outside every footprint of the leaf, inside the handshake
  range). Every clear word, source 0 included, is written with the sentinel
  and read back over the frontdoor before GO. INTR_SRC_WR_VAL_1..10 are
  distinct drawn words that differ from the sentinel, from INTR_SRC_WR_VAL_0
  and from the reset value 0;
* complement run: the interrupt-clear run with CLEAR_INTR_SRC bits 10:1
  inverted (bit 0 kept) and the same addresses, values and CLEAR_INTR_BUS, so
  every source 1..10 is enabled in one of the two runs and disabled in the
  other on every seed;
* second masked run: MASK 0 when the drawn upper bits are not 0, else a second
  drawn non-zero upper mask with bit 0 clear, so both masked classes run on
  every seed;
* TX-term cell: SPIEN 0, RX_WATERMARK 1 with RXQD 0, EVENT_ENABLE 0,
  INTR_ENABLE 0, TX_WATERMARK W_tx drawn 1..4; the host writes W_tx TXDATA
  words one at a time;
* clear-range run: the interrupt-clear run with RANGE_BASE at the destination,
  so INTR_SRC_ADDR_0 lies below the enabled memory range;
* clear-bus run: the interrupt-clear run with CLEAR_INTR_BUS bit 0 = 0 (the
  CTN/System fabric, tied off in SEP) and INTR_SRC_ADDR_0 = CLR_ADDR with
  bits 1:0 set;
* clear-unaligned run: the interrupt-clear run with CLEAR_INTR_SRC bit 0
  alone, CLEAR_INTR_BUS bit 0 = 1 and INTR_SRC_ADDR_0 = CLR_ADDR with bits
  1:0 set.

Wire monitor sessions: ``SepSpiWireMonitor`` (with the output-enable taps)
runs in each run with SPI traffic, except the clear-range and clear-bus runs,
whose RX bytes no rule states, and the clear-unaligned run, which logs its
destination words. It starts after the ``rst_ni`` release and
stops, with the bus idle, before the next ``rst_ni`` pulse. Each session
starts with an empty flash record and an empty monitor history, so the record
index and the monitor frame index stay aligned, and has its own
``SepSpiScoreboard``. The normal-mode run has no SPI traffic and no session.

FCOV gate (``env/sep_fcov_gate.py``): a handshake run opens the graded window
right before its GO write; the trigger cell, the lane reads and the TX-term
cell open it after their SPI set-up. A window closes after the last check of
its run passed; set-up, drains and the GO clear that leaves the engine idle run
with it closed. The pass label ``hs_mask_pass`` starts at 0 at each GO. The
sampler holds the cells of a run at their DUT events; after every check of the
run passed (handshake run: CHK-HS-DATA, CHK-HS-NOCHUNK, CHK-HS-GO leg total;
masked runs: CHK-HS-MASKED; stop run: CHK-HS-GO leg between_chunks,
CHK-HS-STOP; interrupt-clear and complement runs: CTRL-HS-CLR-IDX, CHK-HS-CLR
and CHK-HS-CLR-IDX) the leaf writes the bits of that run, holds them
LABEL_CLKS clocks and writes 0, then closes the window. Bit 0 releases
``cp_hs_mask``, bit 1 ``cp_intr_clear`` (interrupt-clear and complement runs
only), bit 2 the other cells (not in those two runs, which grade no
CHUNK_DONE). A FAIL raises with the window open; the close in the clean-up
then drops the held cells. The clear-range and clear-bus runs write no
``hs_mask_pass`` bit: after their CTRL line passed, each writes its
``open_value_leg_pass`` leg for LABEL_CLKS clocks instead. The clear-unaligned
run writes neither.

Checkers:
  CHK-HS-MASKED   mask bit 0 clear (both masked runs, ``run=``): the destination
                  keeps its sentinel while the trigger probe is high. Handshake
                  input 0 is the only connected input (``hw/sys/sep/doc/dma.adoc``,
                  "Only handshake input 0 is connected"), and MASK holds the
                  "Enable bits for incoming handshake interrupt wires"
                  (``secure_dma.rdl``, HANDSHAKE_INTR_ENABLE). CONTROL.GO
                  reads 1 at the end of the window: in handshake operation the
                  engine clears GO only once TOTAL_DATA_SIZE bytes have been
                  transferred (``secure_dma.rdl``, CONTROL.GO), and none moved.
  CHK-HS-GO       In handshake operation the engine keeps GO set across chunks
                  and clears it, setting STATUS.DONE, once TOTAL_DATA_SIZE
                  bytes have been transferred (secure_dma.adoc, CONTROL.GO).
                  Leg between_chunks (stop run, before the firmware clear):
                  GO reads 1 with at least one and fewer than all chunks moved.
                  Leg total (handshake run): after the destination holds
                  TOTAL_DATA_SIZE bytes and a further wait as long as t_fill,
                  GO reads 0 and STATUS.DONE reads 1 (handshake run), and with
                  INTR_ENABLE.DMA_DONE=1 PIC source 9 (bit 8 of
                  ``sep_internal_interrupts_probe_o``) rises once, after the
                  last AW of the DMA master to the destination, and is high at
                  the end of the wait ("An interrupt is raised when the entire
                  data transfer (as defined by `TOTAL_DATA_SIZE`) is
                  complete.", ``vendor/lowRISC/opentitan/upstream/hw/ip/dma/
                  doc/programmers_guide.md:34``). The
                  text states no clock for the clear, so GO and DONE read as
                  soon as the destination holds the total are logged only
                  (INFO-HS-GO-TOTAL). Controls: the normal-mode copy ends with
                  GO=0 and raises PIC source 9, a poll of the handshake run
                  before the total reads DONE=0, INTR_ENABLE reads back with
                  DMA_DONE=1, and the tap saw the destination writes.
  CHK-HS-STOP     re-trigger leg, GO=1: after the trigger fell, a second Rx
                  segment raises it again and the engine moves at least one more
                  chunk; the moved chunks equal the RX stream (the first segment,
                  then the second, each from flash address 0, compared word by
                  word, in the ByteOrder = 1 order, against the flash-model
                  bytes) and the words after them keep
                  their sentinel. "In response to the assertion of an
                  enabled bit of the `lsio_trigger_i` input, the DMA controller
                  will proceed to transfer an entire chunk of data from the
                  source to the destination." and "Whilst the `lsio_trigger_i`
                  input is not asserted, the DMA controller will remain in its
                  Idle state awaiting instruction to proceed with the next chunk
                  of the transfer." (``vendor/lowRISC/opentitan/upstream/hw/ip/
                  dma/doc/theory_of_operation.md:461,463``). Controls: the
                  trigger probe reads low before the second segment and rises in
                  it. Stop leg: after the GO clear the words after the moved
                  chunks keep their sentinel while the trigger probe is high,
                  the moved chunks keep the words read before the clear, and
                  CONTROL.GO reads 0 after the clear ("Firmware clears the go
                  bit to stop the hardware handshake operation earlier.",
                  secure_dma.adoc, CONTROL.GO).
  INFO-STOP-RETRIG re-trigger leg: the chunk count after the second segment,
                  the per-chunk fill map, the trigger level before the segment
                  and its rises. The chunks are graded by CHK-HS-STOP (at least
                  one more chunk, data and sentinel); the exact count has no
                  golden and is logged.
  CHK-HS-NOCHUNK  STATUS.CHUNK_DONE reads 0 at every poll of the handshake run,
                  and with INTR_ENABLE.DMA_CHUNK_DONE=1 PIC source 10 (bit 9 of
                  ``sep_internal_interrupts_probe_o``) stays low at every clock
                  from before GO to the end of the t_fill wait, so a CHUNK_DONE
                  pulse between two polls also fails.
  CHK-HS-DATA     handshake run: the n chunks the DMA moved, read from the
                  destination over the frontdoor, carry the flash bytes at
                  address 0 in the ByteOrder = 1 order, word for word and
                  in order. Controls: the reference words are distinct
                  (``ref_distinct``), so a chunk in the wrong place fails; and
                  HANDSHAKE_INTR_ENABLE.MASK, drawn off its reset value, reads
                  back as written after the fill (``mask_rb``), so a lost mask
                  write fails.
  CHK-HS-TRIG-EQ  trigger cell: with RXQD = W_eq-1 the trigger probe is low and
                  did not rise; the next word makes RXQD = W_eq, and the probe
                  rises once, after the last sample edge of that word, and reads
                  high (``RXQD >= RX_WATERMARK``, spi.adoc DMA Trigger).
                  Controls: STATUS.RXQD reads W_eq-1 and then W_eq.
  CHK-HS-TRIG-TX  TX-term cell: the trigger is ``TXQD < TX_WATERMARK`` with the
                  RX term false (spi.adoc DMA Trigger). The TX_WATERMARK write
                  with TXQD 0 raises the probe; after each of the first
                  W_tx-1 TXDATA words the probe reads 1 and has not fallen;
                  the W_tx-th word makes TXQD = W_tx and the probe falls once
                  and reads 0. The states with an edge are read after a
                  settle of TX_SETTLE_CLKS clocks; each state between them
                  is read after a watch for a fall of TRIG_RISE_CLKS clocks,
                  the bound of an expected edge. Controls: STATUS.TXQD reads the number
                  of words written at each state (else CTRL-MISSING), and the
                  probe reads 0 before the TX_WATERMARK write. The clocks from
                  the TX_WATERMARK write to the rise and from the last
                  TXDATA write to the fall are logged
                  (``INFO-HS-TRIG-TX-LAT``): the text states a registered OR and
                  no clock count, so the rise and the fall are graded inside
                  TRIG_RISE_CLKS only.
  CHK-HS-LANE-RX  lane reads: the RXDATA words of each read carry the seeded
                  flash bytes at its address in the ByteOrder = 1 order
                  (``width=``, ``bytes=``).
  CHK-SPI-SESSION-FRAMES  per session: the monitor saw at least one frame, and
                  every frame carries one scoreboard expectation whose bytes
                  cover the frame's RX segment (the handshake frame: the moved
                  chunks).
  CHK-SPI-SB-RX   per session (``SepSpiScoreboard.expect_rx``): the bytes the DUT
                  delivered (its words read in the ByteOrder = 1 order)
                  == the flash ``data_out`` prefix == the monitor wire decode
                  at the command's lane width.
  CHK-SPI-WIRE    per session: no wire or output-enable rule violation
                  (``SepSpiWireMonitor``), with the flash ledger and frame
                  shape.

  CHK-HS-CLR      interrupt-clear and complement runs (``run=``): at least
                  one AW on the DMA master tap (``dma_axi_req_probe_o``,
                  ``env/sep_dma_tap.py``) carries the address
                  INTR_SRC_ADDR_0, and that SRAM word reads
                  INTR_SRC_WR_VAL_0 over the frontdoor after the run, having
                  read the sentinel before GO (``pre=``). The tap carries no
                  write data, so the data comes from that readback.
                  Contract: "configure `CLEAR_INTR_SRC`, `CLEAR_INTR_BUS`,
                  `INTR_SRC_ADDR` and `INTR_SRC_WR_VAL` for the connected host
                  port (`CLEAR_INTR_BUS` bit 0 = 1)"
                  (``doc/programmer/src/sep-programming.adoc:817-820``); "DMA
                  issues writes with address from INTR_SRC_ADDR and write value
                  from INTR_SRC_WR_VAL corresponding to each bit set in this
                  register" (``vendor/lowRISC/opentitan/upstream/hw/ip/dma/data/
                  dma.hjson:758-759``, CLEAR_INTR_SRC). Control: the handshake run
                  (CLEAR_INTR_SRC = 0 from reset) moves its chunks with no AW to
                  that address. The clock of each clear write, the count of clear
                  writes and the WSTRB of the paired W beat are logged
                  (``INFO-HS-CLR``): the text says only "when ... lsio_trigger
                  becomes set".
  CHK-HS-CLR-IDX  interrupt-clear and complement runs (``run=``, ``idx=``),
                  per source i = 1..10, each with CLEAR_INTR_BUS bit i = 1:
                  enabled (CLEAR_INTR_SRC bit i = 1) -> at least one AW on the
                  DMA master tap at INTR_SRC_ADDR_i and that SRAM word reads
                  INTR_SRC_WR_VAL_i over the frontdoor after the run;
                  disabled (bit i = 0) -> no AW at INTR_SRC_ADDR_i and the
                  word still holds its sentinel. Contract: "DMA issues writes
                  with address from INTR_SRC_ADDR and write value from
                  INTR_SRC_WR_VAL corresponding to each bit set in this
                  register" (``vendor/lowRISC/opentitan/upstream/hw/ip/dma/
                  data/dma.hjson:757-759``, CLEAR_INTR_SRC; NumIntClearSources
                  11, ``:28-33``), CLEAR_INTR_BUS "1: OT-internal crossbar"
                  (``:773-775``) and ``hw/sys/sep/doc/dma.adoc:66-67`` (the
                  internal host port is the only route). No source runs on
                  bus 0 here: a write there goes to the tied-off CTN port,
                  which "does not complete" (``hw/sys/sep/doc/dma.adoc:75``),
                  and neither the tap nor the SRAM word would see it; bus 0 is
                  graded for source 0 by CHK-DMA-CLR-BUS0. Every
                  clear address lies inside the enabled range. Controls:
                  CHK-HS-CLR in the same run, ``CTRL-HS-CLR-IDX``, and for a
                  disabled source the enabled leg of the same source in the
                  other run (same address, same tap).
  CTRL-HS-CLR-IDX interrupt-clear and complement runs: CLEAR_INTR_SRC,
                  CLEAR_INTR_BUS, INTR_SRC_ADDR_0..10 and
                  INTR_SRC_WR_VAL_0..10 read back as written before GO, the
                  eleven clear words read the sentinel over the frontdoor
                  after their fill and before GO, and the trigger probe is
                  high in the window; else
                  ``CTRL-MISSING CTRL-HS-CLR-IDX``.
  INFO-HS-CLR     interrupt-clear and complement runs: the source 0 summary
                  (clear AW count, clocks, AxSIZE, WSTRB) and, per source
                  i = 0..10, the AW count, the clock of each AW from the tap
                  mark and the WSTRB of its first W beat (``idx<i>_aw``,
                  ``idx<i>_clks``, ``idx<i>_strb``). The first W beat of the
                  k-th AW of the window is W beat ``sum(len + 1)`` of the AWs
                  before it (AXI4 W beats follow AW order). Logged: the text
                  states no clock, count or strobe of a clear write.
  CHK-DMA-CLR-BUS0 clear-bus run (``variant=bus0``, CLEAR_INTR_BUS = 0): no
                  AW in the word of CLR_ADDR, the word of INTR_SRC_ADDR_0, on
                  the DMA master tap and that SRAM word still holds its sentinel after
                  the run. Contract:
                  CLEAR_INTR_BUS "0: CTN/System fabric 1: OT-internal
                  crossbar" (``vendor/lowRISC/opentitan/upstream/hw/ip/dma/
                  data/dma.hjson:773-775``) and "Address-space ID ``0x7``
                  selects the core's internal host port, the only route in
                  this wrapper. The upstream SoC control and system ports are
                  tied off" (``hw/sys/sep/doc/dma.adoc:66-67``), so a clear
                  write on bus 0 never reaches the host port. Control:
                  CHK-HS-CLR (bus 1, same tap and word),
                  ``CTRL-DMA-CLR-RANGE`` and ``CTRL-DMA-CLR-BUS0``: in the same
                  run, STATUS.BUSY rises on the DMA status tap at or after the
                  first rise of the trigger probe (both clocks counted from
                  marks taken together before GO; BUSY "may be set as long as
                  hardware handshake mode is active and triggered",
                  ``vendor/lowRISC/opentitan/upstream/hw/ip/dma/data/
                  dma.hjson:617-619``), or the tap shows at least one AR (the
                  source read follows the clear stage), so the engine took the
                  trigger; else ``CTRL-MISSING CHK-DMA-CLR-BUS0``. BUSY and GO
                  levels are logged.
  INFO-DMA-CLR-UNALIGNED clear-unaligned run: the AW addresses and first
                  WSTRB of the DMA master tap in the word of CLR_ADDR, the
                  word at CLR_ADDR after the run, STATUS, ERROR_CODE,
                  CONTROL.GO and the count of destination words that differ
                  from the flash-model bytes, logged. No text states where a
                  clear write to an address with bits 1:0 set lands, or
                  whether the engine completes, stalls or reports an error
                  for it: INTR_SRC_ADDR is a 32-bit rw address with no
                  alignment rule (``dma.hjson`` INTR_SRC_ADDR), and
                  ERROR_CODE has a destination-address error that such a
                  write could also fit. Control: ``CTRL-DMA-CLR-RANGE`` of
                  the same run (INTR_SRC_ADDR_0 reads back with bits 1:0 set).
  CTRL-DMA-CLR-BUS0-ADDR clear-unaligned run: at least one AW of the DMA
                  master tap lies in the word of CLR_ADDR, so the
                  INTR_SRC_ADDR_0 value of the clear-bus run, on bus 1,
                  writes in the word that CHK-DMA-CLR-BUS0 grades; else
                  CTRL-MISSING. It is the address-reach control of
                  CHK-DMA-CLR-BUS0.
  INFO-DMA-CLR-RANGE clear-range, clear-bus and clear-unaligned runs
                  (``variant=``): the AWs of the DMA master tap in the word
                  of CLR_ADDR and their B
                  responses, that SRAM word after the run, the chunks moved,
                  STATUS, ERROR_CODE and CONTROL.GO, logged. The range check
                  of the clear write stays logged; the bus 0 route is graded
                  (dma.hjson CLEAR_INTR_BUS, dma.adoc host-port-only route).
                  The run's STATUS, ERROR_CODE and GO stay logged. Control
                  (``CTRL-DMA-CLR-RANGE``, else CTRL-MISSING):
                  CLEAR_INTR_SRC, CLEAR_INTR_BUS, INTR_SRC_ADDR_0, RANGE_BASE
                  and HANDSHAKE_INTR_ENABLE read back as written before GO,
                  and the trigger probe is high in the window.

  CHK-SPI-BYTEORDER one line at the end of the leaf: no word matched only
                  the other in-word order, and STATUS.BYTEORDER of the last
                  STATUS read is 1 (``spi_controller.rdl:124-127``); the line
                  carries the word counts.

Controls: RX depth above W+1; mask=1 run fills the destination; trigger high in
each "never" window; 1 <= n_moved, and the chunks moved before the GO clear are
fewer than chunks_total; the normal-mode copy reads GO=0 at DONE, shows
CHUNK_DONE in a poll, and shows a rise of PIC source 10 (bit 9 of
``sep_internal_interrupts_probe_o``), so a dead or mis-bound bit-9 tap fails
the control of the line leg of CHK-HS-NOCHUNK; INTR_ENABLE reads back with
DMA_CHUNK_DONE=1 in the handshake run (``CTRL-HS-INTR-EN``); before each
handshake GO, HANDSHAKE_INTR_ENABLE.MASK reads back as written and the written
mask differs from its RDL reset value 0x7FF (``secure_dma.rdl``, MASK[10:0]), so a
lost write fails (``CTRL-HS-MASK-RB``; ``mask_rb=`` on the CHK-HS-DATA,
CHK-HS-STOP and interrupt-clear lines). A missing control logs CTRL-MISSING and
fails the leaf.

Probes: ``spi_lsio_trigger_probe_o``, ``dma_busy_probe_o``, ``spi_tx_qd_probe_o``
(logged), ``dma_axi_req_probe_o``, ``dbg_sep_reset_n_o``,
``sep_internal_interrupts_probe_o`` bit 9 (PIC source 10, DMA chunk done) and
bit 8 (PIC source 9, DMA done, CHK-HS-GO), the SPI pad ports and lane taps, and
the register frontdoor over ``s_axi``. The ``dma_axi_req_probe_o`` tap runs in
the handshake run, the interrupt-clear and complement runs, the clear-range,
clear-bus and clear-unaligned runs, the clear bus-error run and the clear-walk
reset run. Only the clear-walk reset run keeps it across an ``rst_ni`` fall,
and that run grades the tap up to the clock before the fall.

Clear-stage abort, bus error and reset (after the clear-range, clear-bus and
clear-unaligned runs):

  CHK-DMA-CLR-BUS0-ABORT  at the end of the clear-bus run (CLEAR_INTR_BUS = 0,
                  the clear write goes to the tied-off CTN port and gets no
                  response): a write of CONTROL.ABORT sets STATUS.ABORTED
                  within ABORT_POLL_BOUND STATUS reads, a write of 1 to
                  ABORTED clears it, and then a memory-to-memory copy of
                  CLR_REC_WORDS drawn words, with no reset and handshake off,
                  reads DONE=1, ERROR=0 and ERROR_CODE 0 and its destination
                  equals the source words (``secure_dma.rdl:241-244,308-309``
                  CONTROL.ABORT, STATUS.ABORTED; ``sep-programming.adoc``:
                  "request `CONTROL.ABORT` and wait for `STATUS.ABORTED`
                  before reusing its buffers or configuration"). Controls:
                  CTRL-DMA-CLR-BUS0 of the same run, and
                  ``CTRL-DMA-CLR-BUS0-STUCK`` (else CTRL-MISSING): before the
                  ABORT write STATUS reads BUSY=1 and DONE=0 and CONTROL.GO
                  reads 1, so the ABORT ends a transfer that waits on the
                  clear write.
  CHK-DMA-CLR-BUSERR clear-error run: the interrupt-clear run with
                  INTR_SRC_ADDR_0 at the base of the AXI extension aperture,
                  which leaves SEP on the extension port
                  (``hw/sys/sep/doc/fabric.adoc:172-175``) that the bench ties
                  to DECERR (``hw/sys/sep/doc/port_table.adoc:126``). The clear
                  write shows an AW at that address on the DMA master tap with
                  a DECERR B response; STATUS.ERROR reads 1 and
                  ERROR_CODE.BUS_ERROR reads 1 ("The bus transfer returned an
                  error.", ``secure_dma.rdl`` ERROR_CODE); a write of 1 to
                  STATUS.ERROR clears it. The AR count on the tap from the
                  mark before GO to the STATUS read is logged on
                  INFO-DMA-CLR-BUSERR-AR: no text states whether the source
                  read follows a failed clear write. Control (else
                  CTRL-MISSING): the clear registers read back as written
                  before GO and the trigger probe is high in the window.
  CHK-DMA-CLR-WALK-RST clear-walk reset run: first a copy with TOTAL_DATA_SIZE
                  and CHUNK_DATA_SIZE 0 sets STATUS.ERROR and ERROR_CODE
                  ("TOTAL_DATA_SIZE or CHUNK_SIZE are zero", ``secure_dma.rdl``
                  ERROR_CODE.SIZE_ERROR); after an ``rst_ni`` pulse STATUS and
                  ERROR_CODE read their RDL reset values. A transfer starts
                  only after STATUS.ERROR is cleared, which clears ERROR_CODE
                  (``vendor/lowRISC/opentitan/upstream/hw/ip/dma/doc/
                  programmers_guide.md:106``, ``dma.hjson:672``), so the walk
                  itself holds no error at its fall. CLEAR_INTR_SRC selects source 10
                  only, on the host bus, so the engine passes the ten unset
                  sources before the clear write. ``rst_ni`` falls on the
                  clock ``walk_delay`` (2..10, drawn) after the first clock on
                  which the trigger probe reads 1, which lies before the
                  clear write of source 10. After the SEP reset release
                  STATUS, CONTROL, ERROR_CODE, CLEAR_INTR_SRC, CLEAR_INTR_BUS
                  and HANDSHAKE_INTR_ENABLE read their RDL reset values
                  (``secure_dma.rdl:205-254,289-375,383-403``),
                  and a memory-to-memory copy of CLR_REC_WORDS drawn words
                  reads DONE=1, ERROR=0 and ERROR_CODE 0 and its destination
                  equals the source words (``hw/sys/sep/doc/
                  reset_controller.adoc:45-52``: ``sep_reset_no`` asserts
                  asynchronously and resets the DMA). Control
                  (``CTRL-DMA-CLR-WALK-RST``, else CTRL-MISSING): the error
                  copy reads STATUS.ERROR 1 and an ERROR_CODE off its RDL
                  reset value before its pulse, the clear
                  registers read back as written before GO,
                  HANDSHAKE_INTR_ENABLE.MASK reads back before GO as the
                  written mask, which differs from its RDL reset value (a
                  seed whose mask equals it redraws bits 10:1), the trigger
                  probe rises within the bound, BUSY reads 0 on the clock
                  before that rise and 1 on the last clock before the
                  ``rst_ni`` fall (BUSY "may be set as long as hardware
                  handshake mode is active and triggered", ``secure_dma.rdl``
                  STATUS.BUSY), and the DMA master tap, from the mark before
                  GO to the clock before the ``rst_ni`` fall, shows no AW in
                  the word of CLR_ADDR and no AR. The BUSY samples of the
                  window are logged.

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense, both simulators,
``+sep_spi_four_lane``. Every draw comes from ``SepSeededRng`` and the run seed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_bit_watch import BitWatchTimeout, SepBitWatch
from env.sep_dma_tap import SepDmaTap
from env.sep_efuse_image import SepEfuseImage
from env.sep_fcov_gate import (
    HS_MASK_PASS_INTR_CLEAR,
    HS_MASK_PASS_MASK,
    HS_MASK_PASS_RUN,
    close_graded_window,
    open_graded_window,
    set_hs_mask_pass,
    set_open_value_leg_pass,
)
from env.sep_field_compare import field_compare
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import agg_from_pic
from env.sep_spi_lane_responder import SepSpiByteOrder, spi_lane_fcov, word_image
from env.sep_spi_pad_sampler import SepSpiPadSampler, SpiPadTimeout
from env.sep_spi_scoreboard import SepSpiScoreboard
from env.sep_spi_wire_monitor import SepSpiWireMonitor
from ocah_spi_vip import OcahSpiFlash
from sep_base_test import sep_base_test
from sep_reg_meta import sym
from seq_lib.sep_dma_ops import (
    CFG_REGWEN as DMA_CFG_REGWEN,
)
from seq_lib.sep_dma_ops import (
    CONTROL as DMA_CONTROL,
)
from seq_lib.sep_dma_ops import (
    ERROR_CODE,
    HANDSHAKE_INTR_ENABLE,
    INTR_ENABLE,
    OP_COPY,
    RANGE_BASE,
    SECURE_DMA,
    DmaStatus,
    SepDmaOps,
    SepMemWords,
    asid_word,
)
from seq_lib.sep_dma_ops import (
    STATUS as DMA_STATUS,
)
from seq_lib.sep_spi_host_csr_seq import (
    CONTROL as SPI_CONTROL,
)
from seq_lib.sep_spi_host_csr_seq import (
    CSID,
    CTRL_OUTPUT_EN,
    CTRL_SPIEN,
    EVENT_ENABLE,
    RXDATA,
    SPI_CONTROLLER,
)
from seq_lib.sep_spi_host_csr_seq import (
    INTR_ENABLE as SPI_INTR_ENABLE,
)
from seq_lib.sep_spi_host_ops import (
    DIR_DUMMY,
    DIR_RX,
    DIR_TX,
    SPEED_DUAL,
    SPEED_QUAD,
    SPEED_STD,
    SepSpiHostOps,
    command_word,
    configopts_word,
)

TEST = "sep_spi_dma_handshake_rand_test"

M32 = 0xFFFF_FFFF
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
# Handshake range: the SRAM base to 0x10BF_FFFF, which holds the SPI host page
# and the SRAM destination (memory_map.adoc).
HS_RANGE_BASE = SRAM_BASE
HS_RANGE_LIMIT = 0x10BF_FFFF
# Normal-mode range: the SEP SRAM.
NM_RANGE_LIMIT = SRAM_BASE + SRAM_SIZE - 1
ASID = asid_word(7, 7)

# Destination of the handshake runs and the normal-mode footprints (SRAM).
HS_DST = SRAM_BASE + 0x1000
# INTR_SRC_ADDR_0 of the interrupt-clear run: an SRAM word below HS_DST, inside
# the handshake range and outside every destination.
CLR_ADDR = SRAM_BASE + 0x800
CLEAR_INTR_SRC = SECURE_DMA.addr("CLEAR_INTR_SRC")
CLEAR_INTR_BUS = SECURE_DMA.addr("CLEAR_INTR_BUS")
CLR_SRC_MASK = SECURE_DMA.field_mask("CLEAR_INTR_SRC", "source")
CLR_BUS_MASK = SECURE_DMA.field_mask("CLEAR_INTR_BUS", "bus")
# NumIntClearSources: one CLEAR_INTR_SRC bit per clearing source.
N_CLR = CLR_SRC_MASK.bit_length()
INTR_SRC_ADDR = tuple(sym(f"SECURE_DMA_INTR_SRC_ADDR_0_{i}__REG_ADDR") for i in range(N_CLR))
INTR_SRC_WR_VAL = tuple(sym(f"SECURE_DMA_INTR_SRC_WR_VAL_0_{i}__REG_ADDR") for i in range(N_CLR))
INTR_SRC_ADDR_0 = INTR_SRC_ADDR[0]
INTR_SRC_WR_VAL_0 = INTR_SRC_WR_VAL[0]
# Interrupt-clear and complement runs: the draw stream of sources 1..10.
CLR_IDX_SALT = 0x434C_4958
CLR_IDX_RUNS = ("clear", "clear_comp")
# Clear-range, clear-bus and clear-unaligned runs: their own draw stream, the
# variants with the RANGE_BASE, CLEAR_INTR_BUS and INTR_SRC_ADDR_0 each writes,
# and the fixture leg of each.
CLR_SALT = 0x434C_5252
# INTR_SRC_ADDR_0 of the clear-bus and clear-unaligned runs: CLR_ADDR with both
# bits below the word set. The tap and the SRAM word stay at CLR_ADDR.
CLR_ADDR_UNALIGNED = CLR_ADDR | 0x3
CLR_VARIANTS = (
    ("outside_range", HS_DST, 0x1, "dma_clr_outside_range", CLR_ADDR),
    ("bus0", HS_RANGE_BASE, 0x0, "dma_clr_bus0", CLR_ADDR_UNALIGNED),
    ("unaligned", HS_RANGE_BASE, 0x1, None, CLR_ADDR_UNALIGNED),
)
# Clear-stage abort and bus error: the extension-aperture clear address, the
# recovery copy size, the STATUS read bound of the ABORTED wait and the DECERR code.
CLR_ERR_ADDR = sym("SEP_EXTERNAL_XIP_REGION_MEM_BASE_ADDR")
CLR_REC_WORDS = 16
ABORT_POLL_BOUND = 400
AXI_RESP_DECERR = 3
BUS_ERR_MASK = SECURE_DMA.field_mask("ERROR_CODE", "bus_error")
ERROR_CODE_MASK = SECURE_DMA.mask32("ERROR_CODE")
ST_ABORTED = SECURE_DMA.field_mask("STATUS", "aborted")
# Clear-walk reset run: source 10 alone, so the ten unset sources come first;
# the clocks from the trigger rise to the rst_ni fall; the run's draw stream;
# the registers graded against their RDL reset values after the reset.
WALK_SRC = 1 << (N_CLR - 1)
WALK_DELAY = (2, 10)
WALK_SALT = 0x434C_5754
WALK_RESET_REGS = (
    "STATUS",
    "CONTROL",
    "ERROR_CODE",
    "CLEAR_INTR_SRC",
    "CLEAR_INTR_BUS",
    "HANDSHAKE_INTR_ENABLE",
)
ST_ERROR = SECURE_DMA.field_mask("STATUS", "error")
NM_SRC = SRAM_BASE + 0x8000
NM_DST = SRAM_BASE + 0x10000
NM_TOTAL = 4096
NM_CHUNK = 1024

CTRL_RX_WM_LSB = SPI_CONTROLLER.field_lsb("CONTROL", "rx_watermark")
CTRL_TX_WM_LSB = SPI_CONTROLLER.field_lsb("CONTROL", "tx_watermark")
GO_MASK = SECURE_DMA.field_mask("CONTROL", "go")
HS_ENABLE_MASK = SECURE_DMA.field_mask("CONTROL", "hardware_handshake_enable")
INTR_EN_CHUNK = SECURE_DMA.field_mask("INTR_ENABLE", "dma_chunk_done")
INTR_EN_DONE = SECURE_DMA.field_mask("INTR_ENABLE", "dma_done")
HS_MASK_FIELD = SECURE_DMA.field_mask("HANDSHAKE_INTR_ENABLE", "mask")
HS_MASK_RESET = SECURE_DMA.reset32("HANDSHAKE_INTR_ENABLE") & HS_MASK_FIELD

# OcahSpiFlash READ: opcode 0x03 then a 24-bit address, sent low byte of the
# TXDATA word first. Address 0.
FLASH_READ = 0x03
FLASH_ADDR = 0
READ_CMD_WORD = FLASH_READ
READ_CMD_BYTES = 4
FLASH_WORDS = 64

# Flash read commands per lane width, and their shape: the address lane count
# and the dummy clocks between the address and the data (the 0x3B, 0x6B, 0xBB
# and 0xEB formats of the four-lane flash model; READ has no dummy clock).
LANE_OPCODES = {1: (0x03,), 2: (0x3B, 0xBB), 4: (0x6B, 0xEB)}
LANE_SHAPE = {0x03: (1, 0), 0x3B: (1, 8), 0x6B: (1, 8), 0xBB: (2, 4), 0xEB: (4, 6)}
SPEED = {1: SPEED_STD, 2: SPEED_DUAL, 4: SPEED_QUAD}
FOUR_LANE_PLUSARG = "sep_spi_four_lane"

# The committed default OTP image: the harness disable vectors, never randomized.
EFUSE_IMAGE = (
    Path(__file__).resolve().parents[3] / "tb" / "efuse_preloads" / "sep_efuse_default.hex"
)

# Bounds.
SENSE_CYCLES = 20_000
STABLE_READS = 8
TRIG_RISE_CLKS = 200
CS_HIGH_CLKS = 2_000
# TX-term cell: clocks from a TXQD/TX_WATERMARK change to the level read at a
# state with an edge, and the STATUS reads allowed for TXQD to show a written word.
TX_SETTLE_CLKS = 16
TX_QD_READS = 50
# Clocks the pass label is held before it returns to 0.
LABEL_CLKS = 2


def unique_words(rng: SepSeededRng, k: int, *, exclude: set[int] | None = None) -> list[int]:
    """``k`` distinct 32-bit words drawn in order from ``rng``, none in ``exclude``."""
    seen = set(exclude or ())
    out: list[int] = []
    while len(out) < k:
        w = rng.getrandbits(32)
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def w_starts(aw) -> list[int | None]:
    """Index in the W record of the first beat of each AW (AXI4: W beats follow AW order).

    None from the first AW whose burst length the tap did not resolve.
    """
    out: list[int | None] = []
    n: int | None = 0
    for b in aw:
        out.append(n)
        n = None if n is None or b.len is None else n + b.len + 1
    return out


@dataclass(frozen=True)
class _ClearPlan:
    """Clearing sources 0..N_CLR-1 of the interrupt-clear and complement runs."""

    addr: tuple[int, ...]  # INTR_SRC_ADDR_i
    val: tuple[int, ...]  # INTR_SRC_WR_VAL_i
    src: tuple[int, int]  # CLEAR_INTR_SRC per run


class _Cfg:
    """Every draw of the leaf, from the run seed."""

    def __init__(self, seed: int) -> None:
        self.seed = seed
        self.rng = SepSeededRng(seed)
        r = self.rng
        self.chunk = 4 * r.randrange(1, 5)  # C: 4..16, multiple of 4
        self.n = r.randrange(2, 9)  # chunk count 2..8
        self.mask_hi = r.getrandbits(10)  # HANDSHAKE_INTR_ENABLE.MASK bits 10:1
        # A mask equal to the RDL reset cannot show by readback, before GO or after
        # the fill, that its write landed.
        while self.mask_on & HS_MASK_FIELD == HS_MASK_RESET:
            self.mask_hi = r.getrandbits(10)
        self.n_stop = r.randrange(1, self.n)  # 1..n-1
        self.clkdiv = r.randrange(0, 8)
        self.wm = r.randrange(self.chunk // 4, 8)  # W: C/4..7
        self.flash_words = unique_words(r, FLASH_WORDS)
        # Normal-mode control data: unique source words and a sentinel outside them.
        self.nm_src = unique_words(r, NM_TOTAL // 4)
        self.nm_sentinel = unique_words(r, 1, exclude=set(self.nm_src))[0]
        # Trigger cell: RX_WATERMARK W_eq and the chunk C_eq = 4 * W_eq bytes (C/4 == W).
        self.eq_wm = r.randrange(1, 5)
        # Lane reads: one per width, in a seeded order, each in its own 4 KiB
        # sector (sector 0 holds the handshake words).
        self.lane_order = [1, 2, 4]
        r.shuffle(self.lane_order)
        sectors = r.sample(range(1, 4096), 3)
        self.lane_reads: dict[int, tuple[int, int, bytes]] = {}
        for lanes, sector in zip((1, 2, 4), sectors):
            opcode = r.choice(LANE_OPCODES[lanes])
            addr = (sector << 12) | r.randrange(0, 0x400)
            data = bytearray(r.getrandbits(8) for _ in range(4 * r.randrange(2, 9)))
            if data[1] == data[0]:
                data[1] ^= 0xFF  # at least two distinct bytes by construction
            self.lane_reads[lanes] = (opcode, addr, bytes(data))

    @property
    def eq_chunk(self) -> int:
        return 4 * self.eq_wm

    @property
    def cw(self) -> int:
        return self.chunk // 4

    @property
    def mask_on(self) -> int:
        return 0x001 | (self.mask_hi << 1)

    @property
    def mask_off(self) -> int:
        return self.mask_hi << 1

    @property
    def extra_bytes(self) -> int:
        return 4 * (self.wm + 1)

    @property
    def chunks_total_stop(self) -> int:
        # Room for the first segment, the re-trigger segment and one unmoved chunk.
        return self.n_stop + 2 * -(-self.extra_bytes // self.chunk) + 1

    def flash_bytes(self) -> bytes:
        return b"".join(w.to_bytes(4, "little") for w in self.flash_words)

    def seg_clks(self, rx_bytes: int) -> int:
        """Clock bound of one Tx+Rx frame: 8 bits per byte, 2*(CLKDIV+1) clocks per bit."""
        return 4 * (READ_CMD_BYTES + rx_bytes) * 8 * 2 * (self.clkdiv + 1) + 50_000


@dataclass
class _RxExpect:
    """One frame's RX expectation of a monitor session."""

    lanes: int
    opcode: int
    got: int  # bytes registered with the scoreboard
    want: int  # bytes of the frame's RX segment the expectation covers
    label: str


@dataclass
class _Session:
    """One wire monitor session: from an ``rst_ni`` release to the next pulse."""

    tag: str
    sb: SepSpiScoreboard
    rx: list[_RxExpect] = field(default_factory=list)


@pyuvm.test()
class sep_spi_dma_handshake_rand_test(sep_base_test):
    """SPI-to-DMA hardware handshake: mask, GO, stop, chunk, data and trigger rules."""

    required_evidence = (
        "CHK-HS-MASKED",
        "CHK-HS-GO",
        "CHK-HS-STOP",
        "CHK-HS-NOCHUNK",
        "CHK-HS-DATA",
        "CHK-HS-TRIG-EQ",
        "CHK-HS-TRIG-TX",
        "CHK-HS-LANE-RX",
        "CHK-HS-CLR",
        "CHK-HS-CLR-IDX",
        "CHK-DMA-CLR-BUS0",
        "CHK-DMA-CLR-BUS0-ABORT",
        "CHK-DMA-CLR-BUSERR",
        "CHK-DMA-CLR-WALK-RST",
        "CHK-SPI-SESSION-FRAMES",
        "CHK-SPI-SB-RX",
        "CHK-SPI-WIRE",
        "CHK-SPI-BYTEORDER",
    )

    # The open wire monitor session; None between sessions.
    sess: _Session | None = None
    # HANDSHAKE_INTR_ENABLE.MASK read back by the last _hs_start before its GO.
    hs_mask_rb: int = -1

    # ---- logging helpers ---------------------------------------------------
    def _fail(self, chk: str, line: str) -> None:
        msg = f"{chk} FAIL seed={self.cfg_.seed} {line}"
        self.logger.error(msg)
        raise AssertionError(msg)

    def _ctrl_missing(self, chk: str, line: str) -> None:
        msg = f"CTRL-MISSING {chk} seed={self.cfg_.seed} {line}"
        self.logger.error(msg)
        raise AssertionError(msg)

    def _pass(self, chk: str, line: str) -> None:
        self.logger.info("%s PASS seed=%d %s", chk, self.cfg_.seed, line)
        self.n_checks += 1

    # ---- wire monitor sessions ---------------------------------------------
    async def _session_begin(self, tag: str) -> None:
        """Clear the flash record, the monitor history and its frame tally, then start the monitor."""
        self.flash.clear_transactions()
        self.wire.monitor.clear_history()
        self.wire.tally.clear()
        sb = SepSpiScoreboard(self.wire, self.flash, self.logger, seed=self.cfg_.seed)
        self.sess = _Session(tag, sb)
        # Negative-control hook: skip the next line for one tag; the
        # zero-frame rule of CHK-SPI-SESSION-FRAMES fails.
        await self.wire.monitor.start()

    def _rx_bytes(self, words: list[int], expect: bytes, where: str) -> bytes:
        """The bytes ``words`` carry, read in the ByteOrder = 1 order.

        ``expect`` is the flash-model golden of the words. The result equals
        ``expect`` exactly when every word carries it in that order; a word
        count that does not match ``expect`` returns every word, so the caller's
        compare fails.
        """
        if 4 * len(words) != len(expect):
            return word_image(words, self.order.order)
        return self.order.bytes_of(words, len(expect), expect=expect, where=where)

    def _expect_rx(
        self, opcode: int, lanes: int, data: bytes, *, want: int, label: str, addr: int = FLASH_ADDR
    ) -> None:
        """Register the bytes the DUT delivered for one read at ``addr`` of the open session."""
        sess = self.sess
        if sess is None:
            raise AssertionError(f"{label}: RX expectation outside a monitor session")
        full = f"{sess.tag}:{label} width=x{lanes}"
        sess.sb.expect_rx(opcode, data, source="dut", label=full, addr=addr)
        sess.rx.append(_RxExpect(lanes, opcode, len(data), want, full))

    async def _session_end(self) -> None:
        """Bus idle, monitor stop, then the session checks; returns with no session open."""
        cfg = self.cfg_
        sess = self.sess
        assert sess is not None
        await self.spi.poll_status(
            lambda s: s.active == 0 and s.cmdqd == 0, 2_000, f"session {sess.tag}: bus idle"
        )
        for _ in range(CS_HIGH_CLKS):
            if not self.pads.cs_low():
                break
            await ClockCycles(cocotb.top.clk_i, 1)
        else:
            self._fail("CHK-SPI-SESSION-FRAMES", f"session={sess.tag} chip select still low")
        await ClockCycles(cocotb.top.clk_i, 4)
        await self.wire.monitor.stop()
        frames = sum(self.wire.tally.values())
        short = [e.label for e in sess.rx if e.got != e.want]
        line = (
            f"session={sess.tag} frames={frames} expectations={len(sess.rx)} "
            f"widths={','.join(f'x{e.lanes}' for e in sess.rx) or '-'} "
            f"bytes={sum(e.got for e in sess.rx)} short={','.join(short) or '-'}"
        )
        if frames == 0 or frames != len(sess.rx) or short:
            self._fail("CHK-SPI-SESSION-FRAMES", line)
        await self.wire.finish(self.logger, seed=cfg.seed, flash=self.flash)
        sess.sb.finish()
        self._pass("CHK-SPI-SESSION-FRAMES", line)
        for e in sess.rx:
            await spi_lane_fcov(TEST, "data", lanes=e.lanes, rx=True)
        self.sess = None

    # ---- reset and SPI -----------------------------------------------------
    async def _cold_reset(self, tag: str, *, session: bool = True) -> None:
        """Non-graded cold reset: session end, window closed, rst_ni pulse, SEP reset release."""
        if self.sess is not None:
            await self._session_end()
        close_graded_window(self.logger)
        await self.flash.stop()
        rel = await self.pulse_rst_ni(max_sense_cycles=SENSE_CYCLES)
        self.flash.init_signals()
        await self.flash.start()
        self.logger.info(
            "INFO-RESET LOG run=%s release_clks=%d sep_reset_n_at_hold_end=%d",
            tag,
            rel["release_clks"],
            rel["sep_reset_n_at_hold_end"],
        )
        if session:
            await self._session_begin(tag)

    async def _spi_config(self, wm: int) -> None:
        cfg = self.cfg_
        spi = self.spi
        await spi.wr(SPI_CONTROL, CTRL_SPIEN | CTRL_OUTPUT_EN | (wm << CTRL_RX_WM_LSB))
        await spi.wr(EVENT_ENABLE, 0)
        await spi.wr(SPI_INTR_ENABLE, 0)
        await spi.wr(CSID, 0)
        await spi.write_configopts(configopts_word(clkdiv=cfg.clkdiv))

    async def _spi_sequence(self, rx_bytes: int, *, wm: int | None = None):
        """The READ (0x03, address 0) of every run; returns the pad mark taken before it."""
        spi = self.spi
        await self._spi_config(self.cfg_.wm if wm is None else wm)
        await spi.push_tx(READ_CMD_WORD)
        mark = self.pads.mark()
        await spi.issue_command(
            command_word(READ_CMD_BYTES - 1, speed=SPEED_STD, direction=DIR_TX, csaat=1)
        )
        await spi.issue_command(
            command_word(rx_bytes - 1, speed=SPEED_STD, direction=DIR_RX, csaat=0)
        )
        return mark

    async def _drain_words(self, want: int, mark, what: str) -> list[int]:
        """Read RXDATA until the frame after ``mark`` ended and the RX FIFO is empty."""
        words: list[int] = []
        bound = self.cfg_.seg_clks(4 * want)
        t0 = self.tw.clk
        while True:
            if self.tw.clk - t0 > bound:
                self._fail(
                    "CHK-SPI-SESSION-FRAMES",
                    f"{what}: RX drain did not end in {bound} clocks "
                    f"({len(words)} of {want} words)",
                )
            st = await self.spi.read_status()
            if not st.rxempty:
                words.append(await self.spi.rd(RXDATA) & M32)
                continue
            if self.pads.windows_since(mark) and st.active == 0 and st.cmdqd == 0:
                return words

    # ---- DMA ---------------------------------------------------------------
    async def _hs_start(
        self,
        *,
        mask: int,
        total: int,
        dst_words: int,
        rx_bytes: int,
        range_base: int = HS_RANGE_BASE,
    ):
        """Step 5: program the handshake copy, open the graded window, GO, then the SPI sequence.

        The window opens after the set-up and before the GO write, with the
        pass label at 0. HANDSHAKE_INTR_ENABLE.MASK is read back before GO
        into ``hs_mask_rb``. Returns the clock of the GO write and the pad mark
        of the SPI frame.
        """
        cfg = self.cfg_
        dma = self.dma
        await dma.program_range(range_base, HS_RANGE_LIMIT)
        await dma.wr(SECURE_DMA.addr("ADDR_SPACE_ID"), ASID)
        await self.mem.fill(HS_DST, [self.sentinel] * dst_words)
        await dma.program_transfer(
            src=RXDATA,
            dst=HS_DST,
            total=total,
            chunk=cfg.chunk,
            width_enc=2,
            src_inc=False,
            src_wrap=True,
            dst_inc=True,
            dst_wrap=False,
        )
        want = mask & HS_MASK_FIELD
        await dma.wr(HANDSHAKE_INTR_ENABLE, want)
        self.hs_mask_rb = await dma.rd(HANDSHAKE_INTR_ENABLE) & HS_MASK_FIELD
        rb_line = (
            f"mask_rb=0x{self.hs_mask_rb:03x} expect_mask=0x{want:03x} "
            f"mask_reset=0x{HS_MASK_RESET:03x}"
        )
        if self.hs_mask_rb != want or want == HS_MASK_RESET:
            self._ctrl_missing("CTRL-HS-MASK-RB", rb_line)
        self.logger.info("CTRL-HS-MASK-RB PASS seed=%d %s", cfg.seed, rb_line)
        open_graded_window(TEST, self.logger)
        set_hs_mask_pass(0, self.logger)
        t_go = self.tw.clk
        await dma.go(opcode=OP_COPY, hs=1, initial=1)
        mark = await self._spi_sequence(rx_bytes)
        return t_go, mark

    async def _release(self, bits: int) -> None:
        """Every check of the run passed: the pass label releases the held cells."""
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        set_hs_mask_pass(bits, self.logger)
        await ClockCycles(clk, LABEL_CLKS)
        set_hs_mask_pass(0, self.logger)

    def _probe_log(self, tag: str) -> None:
        self.logger.info(
            "INFO-PROBE LOG run=%s dma_busy_probe_o=%s spi_tx_qd_probe_o=%s",
            tag,
            self.busy.level(),
            self.rd(cocotb.top.spi_tx_qd_probe_o, allow_unknown=True),
        )

    def _go_cmp(self, raw: int):
        return field_compare(raw, GO_MASK, GO_MASK)

    async def _wait_clocks(self, until: int) -> None:
        if until > self.tw.clk:
            await ClockCycles(cocotb.top.clk_i, until - self.tw.clk)

    async def _stable_image(self, n_words: int, t_fill: int, what: str) -> list[int]:
        """Destination words once two reads ``t_fill`` clocks apart are equal."""
        img1 = await self.mem.read(HS_DST, n_words)
        for _ in range(STABLE_READS):
            await self._wait_clocks(self.tw.clk + t_fill)
            img2 = await self.mem.read(HS_DST, n_words)
            if img2 == img1:
                return img1
            img1 = img2
        self._ctrl_missing(
            "CHK-HS-STOP", f"{what}: destination not stable after {STABLE_READS} reads"
        )
        raise AssertionError  # unreachable: _ctrl_missing raises

    def _filled(self, img: list[int], n_chunks: int) -> list[bool]:
        """Per chunk of ``img``: True when no word of the chunk holds the sentinel."""
        cw = self.cfg_.cw
        return [
            all(w != self.sentinel for w in img[c * cw : (c + 1) * cw]) for c in range(n_chunks)
        ]

    # ---- runs --------------------------------------------------------------
    def _clear_plan(self) -> _ClearPlan:
        """The draws of the interrupt-clear and complement runs.

        The source 0 value is the appended draw of the leaf stream; every other
        draw comes from the CLR_IDX_SALT stream, so the later draws of the leaf
        stream keep their per-seed values.
        """
        cfg = self.cfg_
        # Appended draw: the clear value, never the word written there first.
        clr_val = unique_words(cfg.rng, 1, exclude={self.sentinel})[0]
        rng = SepSeededRng(cfg.seed ^ CLR_IDX_SALT)
        # Neither 0 nor all ones, so each run has an enabled source next to a disabled one.
        upper = rng.randrange(1, (1 << (N_CLR - 1)) - 1)
        src = tuple(1 | (u << 1) for u in (upper, ~upper & (CLR_SRC_MASK >> 1)))
        # Below the destination: outside every footprint, inside the handshake range.
        slots = [a for a in range(SRAM_BASE, HS_DST, 4) if a != CLR_ADDR]
        addr = (CLR_ADDR, *rng.sample(slots, N_CLR - 1))
        val = (clr_val, *unique_words(rng, N_CLR - 1, exclude={self.sentinel, clr_val, 0}))
        self.logger.info(
            "INFO-DRAW seed=%d clear_addr=0x%08x clear_wr_val=0x%08x clear_pre=0x%08x "
            "clear_src=%s idx_addr=%s idx_wr_val=%s",
            cfg.seed,
            CLR_ADDR,
            clr_val,
            self.sentinel,
            ",".join(f"0x{s:03x}" for s in src),
            ",".join(f"{a:08x}" for a in addr[1:]),
            ",".join(f"{v:08x}" for v in val[1:]),
        )
        return _ClearPlan(addr, val, src)

    async def _clear_run(
        self,
        plan: _ClearPlan,
        k: int,
        nw: int,
        rx_bytes: int,
        t_fill: int,
        hs_clr_aw: int,
        hs_aw: int,
    ) -> None:
        """CHK-HS-CLR and CHK-HS-CLR-IDX in run ``CLR_IDX_RUNS[k]`` of ``plan``.

        The handshake run (CLEAR_INTR_SRC = 0) is the control of CHK-HS-CLR:
        ``hs_aw`` AWs and ``hs_clr_aw`` of them at CLR_ADDR. The wait after the
        last word lands is ``t_fill``, the clocks the handshake run took from GO
        to its last word.
        """
        cfg = self.cfg_
        dma = self.dma
        run = CLR_IDX_RUNS[k]
        src, bus = plan.src[k], CLR_BUS_MASK
        await self._cold_reset(run)
        for a in plan.addr:
            await self.mem.fill(a, [self.sentinel])
        pre = [(await self.mem.read(a, 1))[0] for a in plan.addr]
        pre_bad = [f"idx{i}=0x{w:08x}" for i, w in enumerate(pre) if w != self.sentinel]
        regs = [("clear_intr_src", CLEAR_INTR_SRC, src), ("clear_intr_bus", CLEAR_INTR_BUS, bus)]
        for i in range(N_CLR):
            regs.append((f"intr_src_addr_{i}", INTR_SRC_ADDR[i], plan.addr[i]))
            regs.append((f"intr_src_wr_val_{i}", INTR_SRC_WR_VAL[i], plan.val[i]))
        for _, reg, v in regs:
            await dma.wr(reg, v)
        rb_bad = []
        for name, reg, v in regs:
            got = await dma.rd(reg)
            if got != v:
                rb_bad.append(f"{name}=0x{got:x}/0x{v:x}")
        self.dtap.start()
        m_tap = self.dtap.mark()
        m_trig = self.trig.mark()
        t_go, _ = await self._hs_start(
            mask=cfg.mask_on, total=cfg.n * cfg.chunk, dst_words=nw, rx_bytes=rx_bytes
        )
        bound = cfg.seg_clks(rx_bytes)
        last_addr = HS_DST + 4 * (nw - 1)
        polls = 0
        while (await self.mem.read(last_addr, 1))[0] == self.sentinel:
            polls += 1
            if self.tw.clk - t_go > bound:
                self._fail(
                    "CHK-HS-CLR",
                    f"run={run} last word of chunk {cfg.n} still holds the sentinel {bound} "
                    f"clocks after GO (polls={polls})",
                )
        t_last = self.tw.clk
        await self._wait_clocks(t_last + t_fill)
        trig_high = self.trig.high_clocks_since(m_trig)
        ev = self.dtap.since(m_tap)
        words = [(await self.mem.read(a, 1))[0] for a in plan.addr]
        dest = await self.mem.read(HS_DST, nw)
        aw_at = [[j for j, b in enumerate(ev.aw) if b.addr == a] for a in plan.addr]
        starts = w_starts(ev.aw)

        def strb(j: int) -> str:
            s = starts[j]
            beat = ev.w[s] if s is not None and s < len(ev.w) else None
            return "-" if beat is None or beat.strb is None else f"0x{beat.strb:x}"

        clr_idx = aw_at[0]
        clr_rb, clr_val = words[0], plan.val[0]
        self.logger.info(
            "INFO-HS-CLR LOG seed=%d run=%s clear_aw=%d aw_total=%d clear_aw_clks=%s "
            "clear_aw_size=%s clear_w_strb=%s go_tap_clk=%d last_word_clks_after_go=%d %s",
            cfg.seed,
            run,
            len(clr_idx),
            len(ev.aw),
            ",".join(str(ev.aw[j].clk - m_tap.clk) for j in clr_idx) or "-",
            ",".join(str(ev.aw[j].size) for j in clr_idx) or "-",
            ",".join(strb(j) for j in clr_idx) or "-",
            m_tap.clk,
            t_last - t_go,
            " ".join(
                f"idx{i}_aw={len(js)} "
                f"idx{i}_clks={','.join(str(ev.aw[j].clk - m_tap.clk) for j in js) or '-'} "
                f"idx{i}_strb={','.join(strb(j) for j in js) or '-'}"
                for i, js in enumerate(aw_at)
            ),
        )
        self._probe_log(run)
        ctrl = (
            f"run={run} words={len(regs)} readback_bad={','.join(rb_bad) or '-'} "
            f"sentinel=0x{self.sentinel:08x} pre={','.join(f'{w:08x}' for w in pre)} "
            f"pre_bad={','.join(pre_bad) or '-'} "
            f"clear_src=0x{src:03x} clear_bus=0x{bus:03x} trigger_high_clk={trig_high} "
            f"mask_rb=0x{self.hs_mask_rb:03x}"
        )
        if rb_bad or pre_bad or trig_high < 1:
            self._ctrl_missing("CTRL-HS-CLR-IDX", ctrl)
        self.logger.info("CTRL-HS-CLR-IDX PASS seed=%d %s", cfg.seed, ctrl)
        line = (
            f"run={run} clear_addr=0x{CLR_ADDR:08x} clear_aw={len(clr_idx)} "
            f"readback=0x{clr_rb:08x} expect=0x{clr_val:08x} pre=0x{pre[0]:08x} "
            f"clear_src=0x{src:03x} clear_bus=0x{bus:03x} control_hs_aw={hs_aw} "
            f"control_hs_clear_aw={hs_clr_aw} window_clks={t_fill} "
            f"mask_rb=0x{self.hs_mask_rb:03x}"
        )
        if hs_aw < 1 or hs_clr_aw != 0:
            self._ctrl_missing("CHK-HS-CLR", line)
        if not clr_idx or clr_rb != clr_val:
            self._fail("CHK-HS-CLR", line)
        self._pass("CHK-HS-CLR", line)
        idx_lines, idx_bad = [], []
        for i in range(1, N_CLR):
            on = bool(src >> i & 1)
            want = plan.val[i] if on else self.sentinel
            idx_line = (
                f"run={run} idx={i} leg={'enabled' if on else 'disabled'} "
                f"addr=0x{plan.addr[i]:08x} aw={len(aw_at[i])} expect_aw={'>=1' if on else '0'} "
                f"readback=0x{words[i]:08x} expect=0x{want:08x} bus={bus >> i & 1} "
                f"clear_src=0x{src:03x} clear_bus=0x{bus:03x} mask_rb=0x{self.hs_mask_rb:03x}"
            )
            idx_lines.append(idx_line)
            if bool(aw_at[i]) != on or words[i] != want:
                idx_bad.append(idx_line)
        if idx_bad:
            self._fail("CHK-HS-CLR-IDX", " | ".join(idx_bad))
        for idx_line in idx_lines:
            self._pass("CHK-HS-CLR-IDX", idx_line)
        await self._release(HS_MASK_PASS_MASK | HS_MASK_PASS_INTR_CLEAR)
        close_graded_window(self.logger)
        # Leave GO clear for the next run, also on a DUT that kept it set.
        await dma.wr(DMA_CONTROL, dma.last_control & ~GO_MASK)
        await self.dtap.stop()
        got = self._rx_bytes(dest, cfg.flash_bytes()[: 4 * nw], run)
        self._expect_rx(FLASH_READ, 1, got, want=4 * nw, label=run)

    async def _depth_check(self) -> None:
        cfg = self.cfg_
        await self._cold_reset("depth")
        rx_bytes = cfg.extra_bytes
        mark = await self._spi_sequence(rx_bytes)
        try:
            await self.pads.wait_windows(1, mark, cfg.seg_clks(rx_bytes))
        except SpiPadTimeout as exc:
            self._ctrl_missing("CTRL-HS-DEPTH", f"segment of {rx_bytes} bytes did not end: {exc}")
        st = await self.spi.poll_status(lambda s: s.active == 0, 2_000, "depth: ACTIVE=0")
        self.logger.info(
            "CTRL-HS-DEPTH LOG seed=%d rx_bytes=%d rxqd=%d rxfull=%d",
            cfg.seed,
            rx_bytes,
            st.rxqd,
            st.rxfull,
        )
        if st.rxfull:
            self._ctrl_missing(
                "CTRL-HS-DEPTH", f"RXFULL=1 after {rx_bytes // 4} words; RX depth is not above W+1"
            )
        words = await self.spi.drain_rx()
        got = self._rx_bytes(words, cfg.flash_bytes()[:rx_bytes], "depth")
        self._expect_rx(FLASH_READ, 1, got, want=rx_bytes, label="depth")

    async def _reference_run(self) -> list[int]:
        cfg = self.cfg_
        await self._cold_reset("reference")
        rx_bytes = cfg.n * cfg.chunk + cfg.extra_bytes
        n_words = rx_bytes // 4
        mark = await self._spi_sequence(rx_bytes)
        words: list[int] = []
        bound = cfg.seg_clks(rx_bytes)
        t0 = self.tw.clk
        while True:
            if self.tw.clk - t0 > bound:
                self._ctrl_missing(
                    "CHK-HS-DATA",
                    f"reference read did not end in {bound} clocks ({len(words)} words)",
                )
            st = await self.spi.read_status()
            if not st.rxempty:
                words.append(await self.spi.rd(RXDATA) & M32)
                continue
            if self.pads.windows_since(mark) and st.active == 0 and st.cmdqd == 0:
                break
        if len(words) != n_words:
            self._ctrl_missing(
                "CHK-HS-DATA", f"reference stream has {len(words)} words, segment holds {n_words}"
            )
        got = self._rx_bytes(words, cfg.flash_bytes()[:rx_bytes], "reference")
        self._expect_rx(FLASH_READ, 1, got, want=rx_bytes, label="reference")
        return words

    async def _trigger_cell(self) -> None:
        """CHK-HS-TRIG-EQ: the trigger rises at RXQD == RX_WATERMARK (C/4 == W)."""
        cfg = self.cfg_
        w = cfg.eq_wm
        await self._cold_reset("trigger")
        # Spec rule: trigger = RXQD >= RX_WATERMARK (TX_WATERMARK 0 keeps the TX term low).
        # Negative-control hook: set ``rule_wm = w + 1``; the level
        # expected at RXQD == W turns 0 and CHK-HS-TRIG-EQ fails.
        rule_wm = w
        exp_below = int(w - 1 >= rule_wm)
        exp_at = int(w >= rule_wm)
        await self._spi_config(w)
        open_graded_window(TEST, self.logger)
        m_below = self.trig.mark()
        below_bytes = 4 * (w - 1)
        if below_bytes:
            mark_a = await self._spi_sequence(below_bytes, wm=w)
            await self.spi.wait_segment_done(
                self.pads, mark_a, bound_clks=cfg.seg_clks(below_bytes)
            )
        await ClockCycles(cocotb.top.clk_i, 4)
        st_below = await self.spi.read_status()
        lvl_below = self.tw.level()
        rises_below = self.trig.rises_since(m_below)
        m_at = self.trig.mark()
        mark_b = await self._spi_sequence(4, wm=w)
        wins = await self.spi.wait_segment_done(self.pads, mark_b, bound_clks=cfg.seg_clks(4))
        try:
            rise = await self.trig.wait_rise(m_at, TRIG_RISE_CLKS)
        except BitWatchTimeout:
            rise = None
        st_at = await self.spi.read_status()
        lvl_at = self.tw.level()
        rises_at = self.trig.rises_since(m_at)
        # Both watchers count the same clk_i edges, so the offset converts a
        # trigger clock to a pad clock.
        offset = self.tw.clk - self.pads.now()
        last_edge = wins[0].leading_edge_clks[-1] if wins[0].leading_edge_clks else None
        rise_pad = None if rise is None else rise - offset
        after_last_bit = int(
            rise_pad is not None and last_edge is not None and rise_pad > last_edge
        )
        line = (
            f"width=x1 bytes={4 * w} wm={w} chunk={cfg.eq_chunk} "
            f"rxqd_below={st_below.rxqd} trig_below={lvl_below} rises_below={rises_below} "
            f"rxqd_at={st_at.rxqd} trig_at={lvl_at} rises_at={rises_at} "
            f"rise_pad_clk={rise_pad} last_sample_edge_clk={last_edge} "
            f"after_last_bit={after_last_bit} expect_below={exp_below} expect_at={exp_at}"
        )
        if st_below.rxqd != w - 1 or st_at.rxqd != w:
            self._ctrl_missing("CHK-HS-TRIG-EQ", line)
        ok_below = lvl_below == exp_below and rises_below == exp_below
        ok_at = lvl_at == exp_at and rises_at == exp_at and bool(after_last_bit) == bool(exp_at)
        if not (ok_below and ok_at):
            self._fail("CHK-HS-TRIG-EQ", line)
        self._pass("CHK-HS-TRIG-EQ", line)
        await spi_lane_fcov(TEST, "trigger")
        close_graded_window(self.logger)
        words = await self.spi.drain_rx()
        fb = cfg.flash_bytes()
        if below_bytes:
            got = self._rx_bytes(words[: w - 1], fb[:below_bytes], "trigger_below")
            self._expect_rx(FLASH_READ, 1, got, want=below_bytes, label="trigger_below")
        got = self._rx_bytes(words[w - 1 :], fb[:4], "trigger_at")
        self._expect_rx(FLASH_READ, 1, got, want=4, label="trigger_at")

    async def _masked_run(
        self, tag: str, mask: int, nw: int, rx_bytes: int, t_fill: int, mask1_filled: int
    ) -> None:
        """CHK-HS-MASKED: with MASK bit 0 clear the engine moves nothing while the trigger is high."""
        cfg = self.cfg_
        await self._cold_reset(tag)
        m_trig = self.trig.mark()
        t_go, masked_mark = await self._hs_start(
            mask=mask, total=cfg.n * cfg.chunk, dst_words=nw, rx_bytes=rx_bytes
        )
        masked_written = 0
        polls = 0
        while self.tw.clk - t_go < t_fill:
            img = await self.mem.read(HS_DST, nw)
            polls += 1
            masked_written += sum(1 for w in img if w != self.sentinel)
        img = await self.mem.read(HS_DST, nw)
        end_written = sum(1 for w in img if w != self.sentinel)
        trig_high = self.trig.high_clocks_since(m_trig)
        control = await self.dma.rd(DMA_CONTROL)
        go_masked = self._go_cmp(control)
        self._probe_log(tag)
        # HARDWARE_HANDSHAKE_ENABLE is sw=rw, hw=r and resets to 0; only the GO
        # write of this run sets it.
        hs_enable = int(bool(control & HS_ENABLE_MASK))
        # MASK bit 0 is clear, so the written mask differs from the reset 0x7FF.
        mask_rb = await self.dma.rd(HANDSHAKE_INTR_ENABLE) & HS_MASK_FIELD
        go_line = (
            f"run={tag} hs_enable={hs_enable} expect=1 control=0x{control:08x} "
            f"mask_rb=0x{mask_rb:03x} expect_mask=0x{mask & HS_MASK_FIELD:03x}"
        )
        if not hs_enable or mask_rb != mask & HS_MASK_FIELD:
            self._ctrl_missing("CTRL-HS-MASKED-GO", go_line)
        self.logger.info("CTRL-HS-MASKED-GO PASS seed=%d %s", cfg.seed, go_line)
        # Negative-control hook: ``go_exp = 0`` for one run; CHK-HS-MASKED fails while
        # the cp_hs_mask terms (trigger high, no write) still hold.
        go_exp = 1
        line = (
            f"run={tag} dest_sentinel_kept={int(masked_written == 0 and end_written == 0)} "
            f"go={int(go_masked.ok)} expect_go={go_exp} {go_masked.fields()} "
            f"control_mask1_filled={mask1_filled} trigger_high_clk={trig_high} "
            f"window_clks={t_fill} dest_polls={polls} words_written_end={end_written} "
            f"mask=0x{mask & HS_MASK_FIELD:03x}"
        )
        if trig_high < 1:
            self._ctrl_missing("CHK-HS-MASKED", line)
        if masked_written or end_written or int(go_masked.ok) != go_exp:
            self._fail("CHK-HS-MASKED", line)
        self._pass("CHK-HS-MASKED", line)
        await self._release(HS_MASK_PASS_MASK | HS_MASK_PASS_RUN)
        close_graded_window(self.logger)
        # The masked frame's words stay in the RX FIFO; the host reads them out.
        masked_words = await self._drain_words(rx_bytes // 4, masked_mark, f"{tag} run")
        got = self._rx_bytes(masked_words, cfg.flash_bytes()[:rx_bytes], tag)
        self._expect_rx(FLASH_READ, 1, got, want=rx_bytes, label=tag)

    async def _clear_obs_run(
        self,
        variant: str,
        range_base: int,
        bus: int,
        leg: str | None,
        clr_addr: int,
        rng: SepSeededRng,
        t_fill: int,
    ) -> None:
        """INFO-DMA-CLR-RANGE: the handshake copy with a clear write the text does not cover."""
        cfg = self.cfg_
        dma = self.dma
        nw = cfg.n * cfg.cw
        rx_bytes = cfg.n * cfg.chunk + cfg.extra_bytes
        await self._cold_reset(f"clear_{variant}", session=False)
        clr_val = unique_words(rng, 1, exclude={self.sentinel})[0]
        await self.mem.fill(CLR_ADDR, [self.sentinel])
        await dma.wr(CLEAR_INTR_SRC, 0x1)
        await dma.wr(CLEAR_INTR_BUS, bus)
        await dma.wr(INTR_SRC_ADDR_0, clr_addr)
        await dma.wr(INTR_SRC_WR_VAL_0, clr_val)
        self.dtap.start()
        m_tap = self.dtap.mark()
        m_trig = self.trig.mark()
        t_go, _ = await self._hs_start(
            mask=cfg.mask_on,
            total=cfg.n * cfg.chunk,
            dst_words=nw,
            rx_bytes=rx_bytes,
            range_base=range_base,
        )
        rb = {
            "clear_intr_src": await dma.rd(CLEAR_INTR_SRC),
            "clear_intr_bus": await dma.rd(CLEAR_INTR_BUS),
            "intr_src_addr_0": await dma.rd(INTR_SRC_ADDR_0),
            "range_base": await dma.rd(RANGE_BASE),
            "hs_mask": await dma.rd(HANDSHAKE_INTR_ENABLE),
        }
        want = {
            "clear_intr_src": 0x1,
            "clear_intr_bus": bus,
            "intr_src_addr_0": clr_addr,
            "range_base": range_base,
            "hs_mask": cfg.mask_on & HS_MASK_FIELD,
        }
        # Twice the clocks the handshake run took from GO to its last word.
        await self._wait_clocks(t_go + 2 * t_fill)
        trig_high = self.trig.high_clocks_since(m_trig)
        ev = self.dtap.since(m_tap)
        st = await dma.read_status()
        ecode = await dma.rd(ERROR_CODE)
        control = await dma.rd(DMA_CONTROL)
        go = int(bool(control & GO_MASK))
        hs_enable = int(bool(control & HS_ENABLE_MASK))
        clr_rb = (await self.mem.read(CLR_ADDR, 1))[0]
        moved = sum(self._filled(await self.mem.read(HS_DST, nw), cfg.n))
        clr_idx = [i for i, b in enumerate(ev.aw) if (b.addr & ~0x3) == CLR_ADDR]
        line = (
            f"variant={variant} "
            + " ".join(f"{k}=0x{rb[k]:x}/0x{want[k]:x}" for k in rb)
            + f" trigger_high_clk={trig_high} window_clks={2 * t_fill}"
            + f" hs_enable={hs_enable} control=0x{control:08x}"
        )
        if rb != want or trig_high < 1 or not hs_enable:
            self._ctrl_missing("CTRL-DMA-CLR-RANGE", line)
        self.logger.info("CTRL-DMA-CLR-RANGE PASS seed=%d %s", cfg.seed, line)
        if variant == "bus0":
            # Reach control: the engine took the trigger. STATUS.BUSY rose on
            # the status tap at or after the first trigger rise (both clocks
            # counted from marks taken together before GO), or the tap shows a
            # source read, which follows the clear stage.
            trig_rise = [c - m_trig.clk for c in self.trig.rise_clks_since(m_trig, "trig")]
            busy_rise = [c - m_tap.clk for c in ev.rises("busy")]
            took = bool(trig_rise) and any(b >= trig_rise[0] for b in busy_rise)
            reach = (
                f"variant={variant} trig_rise_clk={trig_rise[0] if trig_rise else '-'} "
                f"busy_rise_clks={','.join(map(str, busy_rise)) or '-'} "
                f"ar_total={len(ev.ar)} expect=busy_rise_ge_trig_rise_or_ar_ge_1 "
                f"busy={int(bool(st.busy))} go={go} trigger_high_clk={trig_high}"
            )
            if not (took or ev.ar):
                self._ctrl_missing("CHK-DMA-CLR-BUS0", reach)
            self.logger.info("CTRL-DMA-CLR-BUS0 PASS seed=%d %s", cfg.seed, reach)
            line = (
                f"contract=dma.hjson:773-775,hw/sys/sep/doc/dma.adoc:66-67 variant={variant} "
                f"clear_aw={len(clr_idx)} expect_aw=0 clear_word=0x{clr_rb:08x} "
                f"expect=0x{self.sentinel:08x}"
            )
            if clr_idx or clr_rb != self.sentinel:
                self._fail("CHK-DMA-CLR-BUS0", line)
            self._pass("CHK-DMA-CLR-BUS0", line)
        if variant == "unaligned":
            await self._clear_unaligned(ev, clr_addr, clr_val, clr_rb, st, ecode, go, nw)
        if leg is not None:
            set_open_value_leg_pass(leg, self.logger)
            await ClockCycles(cocotb.top.clk_i, LABEL_CLKS)
            set_open_value_leg_pass(None, self.logger)
        close_graded_window(self.logger)
        self.logger.info(
            "INFO-DMA-CLR-RANGE LOG seed=%d variant=%s clear_addr=0x%08x range_base=0x%08x "
            "intr_src_addr_0=0x%08x clear_bus=%d clear_aw=%d clear_b_resp=%s aw_total=%d "
            "clear_word=0x%08x "
            "clear_wr_val=0x%08x pre=0x%08x chunks_moved=%d/%d go=%d error_code=0x%x %s%s",
            cfg.seed,
            variant,
            CLR_ADDR,
            range_base,
            clr_addr,
            bus,
            len(clr_idx),
            ",".join(str(ev.b[i].resp) if i < len(ev.b) else "-" for i in clr_idx) or "-",
            len(ev.aw),
            clr_rb,
            clr_val,
            self.sentinel,
            moved,
            cfg.n,
            go,
            ecode,
            st.fmt(),
            " chk=CHK-DMA-CLR-BUS0" if variant == "bus0" else "",
        )
        if variant == "bus0":
            await self._bus0_abort(rng)
        else:
            await dma.wr(DMA_CONTROL, dma.last_control & ~GO_MASK)
        await self.dtap.stop()

    async def _clear_unaligned(
        self, ev, clr_addr: int, clr_val: int, clr_rb: int, st, ecode: int, go: int, nw: int
    ) -> None:
        """INFO-DMA-CLR-UNALIGNED of the clear-unaligned run."""
        cfg = self.cfg_
        dest = await self.mem.read(HS_DST, nw)
        want = cfg.flash_bytes()[: 4 * nw]
        got = self._rx_bytes(dest, want, "clear_unaligned")
        bad = [i for i in range(nw) if got[4 * i : 4 * i + 4] != want[4 * i : 4 * i + 4]]
        starts = w_starts(ev.aw)
        near = [j for j, b in enumerate(ev.aw) if CLR_ADDR <= b.addr < CLR_ADDR + 4]

        def strb(j: int) -> str:
            s = starts[j]
            beat = ev.w[s] if s is not None and s < len(ev.w) else None
            return "-" if beat is None or beat.strb is None else f"0x{beat.strb:x}"

        self.logger.info(
            "INFO-DMA-CLR-UNALIGNED LOG seed=%d intr_src_addr_0=0x%08x clear_aw_addr=%s "
            "clear_w_strb=%s word_at=0x%08x word=0x%08x wr_val=0x%08x sentinel=0x%08x "
            "error_code=0x%x go=%d words=%d words_bad=%d first_bad=%s %s",
            cfg.seed,
            clr_addr,
            ",".join(f"0x{ev.aw[j].addr:08x}" for j in near) or "-",
            ",".join(strb(j) for j in near) or "-",
            CLR_ADDR,
            clr_rb,
            clr_val,
            self.sentinel,
            ecode,
            go,
            nw,
            len(bad),
            bad[0] if bad else "-",
            st.fmt(),
        )
        # Reach control of CHK-DMA-CLR-BUS0: the INTR_SRC_ADDR_0 value of the
        # bus-0 run, on bus 1, puts a write in the word that run grades.
        reach = (
            f"variant=unaligned intr_src_addr_0=0x{clr_addr:08x} word_at=0x{CLR_ADDR:08x} "
            f"clear_aw_in_word={len(near)} expect_aw_ge=1"
        )
        if not near:
            self._ctrl_missing("CTRL-DMA-CLR-BUS0-ADDR", reach)
        self.logger.info("CTRL-DMA-CLR-BUS0-ADDR PASS seed=%d %s", cfg.seed, reach)

    async def _bus0_abort(self, rng: SepSeededRng) -> None:
        """CHK-DMA-CLR-BUS0-ABORT: ABORT out of the unanswered clear write, then a clean copy."""
        dma = self.dma
        # The transfer waits on the unanswered clear write: BUSY=1, DONE=0 and
        # GO=1 before the ABORT, so ABORTED below ends a stuck transfer.
        st_pre = await dma.read_status()
        go_pre = int(bool(await dma.rd(DMA_CONTROL) & GO_MASK))
        stuck = (
            f"variant=bus0 busy={int(bool(st_pre.busy))} done={int(bool(st_pre.done))} "
            f"go={go_pre} expect=busy1_done0_go1 {st_pre.fmt()}"
        )
        if not (st_pre.busy and not st_pre.done and go_pre):
            self._ctrl_missing("CTRL-DMA-CLR-BUS0-STUCK", stuck)
        self.logger.info("CTRL-DMA-CLR-BUS0-STUCK PASS seed=%d %s", self.cfg_.seed, stuck)
        await dma.abort()
        st = None
        for _ in range(ABORT_POLL_BOUND):
            st = await dma.read_status()
            if st.aborted:
                break
        assert st is not None
        await dma.wr(DMA_STATUS, ST_ABORTED)
        st_a = await dma.read_status()
        rec, rec_ok = await self._recovery_copy(rng)
        line = (
            f"variant=bus0 aborted={st.aborted} bound={ABORT_POLL_BOUND} "
            f"aborted_after_w1c={st_a.aborted} {rec}"
        )
        if not (st.aborted and not st_a.aborted and rec_ok):
            self._fail("CHK-DMA-CLR-BUS0-ABORT", line)
        self._pass("CHK-DMA-CLR-BUS0-ABORT", line)

    async def _recovery_copy(self, rng: SepSeededRng) -> tuple[str, bool]:
        """A copy of CLR_REC_WORDS drawn words with handshake off: the log fields and the verdict.

        The verdict holds when the copy reads DONE=1, ERROR=0 and ERROR_CODE 0,
        the destination equals the source words and the word after it holds
        the sentinel.
        """
        dma = self.dma
        words = unique_words(rng, CLR_REC_WORDS, exclude={self.sentinel})
        await dma.clean_state()
        await dma.wr(DMA_CONTROL, 0)
        await dma.program_range(SRAM_BASE, NM_RANGE_LIMIT)
        await self.mem.fill(NM_SRC, words)
        await self.mem.fill(NM_DST, [self.sentinel] * (CLR_REC_WORDS + 1))
        n = 4 * CLR_REC_WORDS
        await dma.program_transfer(src=NM_SRC, dst=NM_DST, total=n, chunk=n, width_enc=2)
        await dma.go(opcode=OP_COPY, hs=0, initial=1)
        res = await dma.run_to_done(n, busy=self.busy)
        ecode = await dma.rd(ERROR_CODE)
        img = await self.mem.read(NM_DST, CLR_REC_WORDS + 1)
        bad = sum(1 for a, b in zip(img, words) if a != b)
        fc_e = field_compare(ecode, 0, ERROR_CODE_MASK)
        tail_ok = img[-1] == self.sentinel
        fields = (
            f"recovery_done={res.status.done} recovery_error={res.status.error} "
            f"error_code[{fc_e.fields()}] mem_mismatch={bad} tail_ok={int(tail_ok)}"
        )
        ok = bool(res.status.done and not res.status.error and fc_e.ok and bad == 0 and tail_ok)
        return fields, ok

    async def _clear_err_run(self, rng: SepSeededRng, t_fill: int) -> None:
        """CHK-DMA-CLR-BUSERR: a clear write that the extension port answers with DECERR."""
        cfg = self.cfg_
        dma = self.dma
        nw = cfg.n * cfg.cw
        await self._cold_reset("clear_buserr", session=False)
        clr_val = unique_words(rng, 1, exclude={self.sentinel})[0]
        await dma.wr(CLEAR_INTR_SRC, 0x1)
        await dma.wr(CLEAR_INTR_BUS, 0x1)
        await dma.wr(INTR_SRC_ADDR_0, CLR_ERR_ADDR)
        await dma.wr(INTR_SRC_WR_VAL_0, clr_val)
        self.dtap.start()
        m_tap = self.dtap.mark()
        m_trig = self.trig.mark()
        t_go, _ = await self._hs_start(
            mask=cfg.mask_on,
            total=cfg.n * cfg.chunk,
            dst_words=nw,
            rx_bytes=cfg.n * cfg.chunk + cfg.extra_bytes,
        )
        rb = (
            await dma.rd(CLEAR_INTR_SRC),
            await dma.rd(CLEAR_INTR_BUS),
            await dma.rd(INTR_SRC_ADDR_0),
        )
        await self._wait_clocks(t_go + 2 * t_fill)
        trig_high = self.trig.high_clocks_since(m_trig)
        ev = self.dtap.since(m_tap)
        st = await dma.read_status()
        ecode = await dma.rd(ERROR_CODE)
        await dma.wr(DMA_STATUS, ST_ERROR)
        st_c = await dma.read_status()
        close_graded_window(self.logger)
        idx = [i for i, b in enumerate(ev.aw) if b.addr == CLR_ERR_ADDR]
        resp = [ev.b[i].resp if i < len(ev.b) else None for i in idx]
        ctrl = (
            f"clear_intr_src=0x{rb[0]:x}/0x1 clear_intr_bus=0x{rb[1]:x}/0x1 "
            f"intr_src_addr_0=0x{rb[2]:08x}/0x{CLR_ERR_ADDR:08x} trigger_high_clk={trig_high}"
        )
        if rb != (0x1, 0x1, CLR_ERR_ADDR) or trig_high < 1:
            self._ctrl_missing("CHK-DMA-CLR-BUSERR", ctrl)
        line = (
            f"contract=fabric.adoc:172-175,port_table.adoc:126,secure_dma.rdl:ERROR_CODE "
            f"clear_addr=0x{CLR_ERR_ADDR:08x} clear_aw={len(idx)} "
            f"clear_b_resp={','.join(str(r) for r in resp) or '-'} "
            f"expect_resp={AXI_RESP_DECERR} error={st.error} "
            f"bus_error={int(bool(ecode & BUS_ERR_MASK))} error_code=0x{ecode:x} "
            f"error_after_w1c={st_c.error} {ctrl}"
        )
        if not (
            idx
            and all(r == AXI_RESP_DECERR for r in resp)
            and st.error
            and ecode & BUS_ERR_MASK
            and not st_c.error
        ):
            self._fail("CHK-DMA-CLR-BUSERR", line)
        self._pass("CHK-DMA-CLR-BUSERR", line)
        self.logger.info("INFO-DMA-CLR-BUSERR-AR seed=%d ar_total=%d", cfg.seed, len(ev.ar))
        await dma.wr(DMA_CONTROL, dma.last_control & ~GO_MASK)
        await self.dtap.stop()

    async def _reset_after_trigger(self, delay: int, bound: int) -> dict:
        """Drive ``rst_ni`` low ``delay`` clocks after the first clock the trigger probe reads 1.

        Samples the trigger and BUSY probes on every clock in the read-only
        phase. Returns the clocks to the rise (None when the probe did not rise
        within ``bound`` clocks; then ``rst_ni`` is not driven), BUSY on the
        clock before the rise, BUSY on each clock from the rise to the last
        clock before the fall, and the DMA tap mark taken on the clock of the
        fall, which covers the beats up to the clock before it (None when
        ``rst_ni`` is not driven).
        """
        dut = cocotb.top
        clk = dut.clk_i
        busy_pre = None
        for k in range(1, bound + 1):
            await RisingEdge(clk)
            await ReadOnly()
            busy = self.rd(dut.dma_busy_probe_o)
            if self.rd(dut.spi_lsio_trigger_probe_o):
                break
            busy_pre = busy
        else:
            return {"rise": None, "busy_pre": busy_pre, "busy": [], "tap": None}
        trace = [busy]
        for _ in range(delay - 1):
            await RisingEdge(clk)
            await ReadOnly()
            trace.append(self.rd(dut.dma_busy_probe_o))
        await RisingEdge(clk)
        m_fall = self.dtap.mark()
        dut.rst_ni.value = 0
        return {"rise": k, "busy_pre": busy_pre, "busy": trace, "tap": m_fall}

    async def _walk_error_load(self) -> tuple[int, int]:
        """STATUS.ERROR and ERROR_CODE set by a copy of TOTAL_DATA_SIZE 0; returns both reads."""
        dma = self.dma
        await dma.program_range(SRAM_BASE, NM_RANGE_LIMIT)
        await dma.program_transfer(src=NM_SRC, dst=NM_DST, total=0, chunk=0, width_enc=2)
        await dma.go(opcode=OP_COPY, hs=0, initial=1)
        st = await dma.read_status()
        for _ in range(ABORT_POLL_BOUND):
            if st.error:
                break
            st = await dma.read_status()
        return st.raw, await dma.rd(ERROR_CODE)

    async def _clear_walk_reset(self) -> None:
        """CHK-DMA-CLR-WALK-RST: rst_ni falls while the engine passes the unset clear sources."""
        cfg = self.cfg_
        dma = self.dma
        rng = SepSeededRng(cfg.seed ^ WALK_SALT)
        delay = rng.randrange(WALK_DELAY[0], WALK_DELAY[1] + 1)
        clr_val = unique_words(rng, 1, exclude={self.sentinel})[0]
        rx_bytes = 4 * cfg.wm
        await self._cold_reset("clear_walk_reset", session=False)
        # STATUS.ERROR and ERROR_CODE hold an error before an rst_ni pulse, so
        # their reset reads after it show values that the reset cleared.
        err_st, err_code = await self._walk_error_load()
        err_code_reset = SECURE_DMA.reset32("ERROR_CODE")
        await self._cold_reset("clear_walk_error_reset", session=False)
        err_cmps = [
            (
                f"err_reset_{name.lower()}",
                field_compare(
                    await dma.rd(SECURE_DMA.addr(name)),
                    SECURE_DMA.reset32(name),
                    SECURE_DMA.mask32(name),
                ),
            )
            for name in ("STATUS", "ERROR_CODE")
        ]
        regs = (
            ("clear_intr_src", CLEAR_INTR_SRC, WALK_SRC),
            ("clear_intr_bus", CLEAR_INTR_BUS, WALK_SRC),
            ("intr_src_addr_10", INTR_SRC_ADDR[N_CLR - 1], CLR_ADDR),
            ("intr_src_wr_val_10", INTR_SRC_WR_VAL[N_CLR - 1], clr_val),
        )
        for _, reg, v in regs:
            await dma.wr(reg, v)
        rb_bad = []
        for name, reg, v in regs:
            got = await dma.rd(reg)
            if got != v:
                rb_bad.append(f"{name}=0x{got:x}/0x{v:x}")
        # HANDSHAKE_INTR_ENABLE holds a value off its reset value before GO, so
        # its reset read after the rst_ni pulse shows a value that the reset cleared.
        walk_mask = cfg.mask_on & HS_MASK_FIELD
        await dma.wr(HANDSHAKE_INTR_ENABLE, walk_mask)
        hs_rb = await dma.rd(HANDSHAKE_INTR_ENABLE) & HS_MASK_FIELD
        bound = cfg.seg_clks(rx_bytes)
        self.dtap.start()
        m_tap = self.dtap.mark()
        hit = cocotb.start_soon(self._reset_after_trigger(delay, bound))
        await self._hs_start(
            mask=walk_mask, total=cfg.n * cfg.chunk, dst_words=cfg.n * cfg.cw, rx_bytes=rx_bytes
        )
        w = await hit
        # The clear write of source 10 and the source read follow the walk of
        # sources 0..9: neither shows on the DMA master before the rst_ni fall.
        ev = self.dtap.between(m_tap, w["tap"]) if w["tap"] is not None else None
        await self.dtap.stop()
        clr_aw = None if ev is None else sum(1 for b in ev.aw if (b.addr & ~0x3) == CLR_ADDR)
        ar_pre = None if ev is None else len(ev.ar)
        busy = w["busy"]
        ctrl = (
            f"err_status=0x{err_st:x} err_error_code=0x{err_code:x} "
            f"err_error_code_reset=0x{err_code_reset:x} "
            f"readback_bad={','.join(rb_bad) or '-'} hs_mask=0x{walk_mask:03x} "
            f"hs_mask_rb=0x{hs_rb:03x} hs_mask_reset=0x{HS_MASK_RESET:03x} walk_delay={delay} "
            f"trig_rise_clks={w['rise'] if w['rise'] is not None else '-'} bound={bound} "
            f"busy_pre_rise={w['busy_pre']} busy_last={busy[-1] if busy else '-'} "
            f"busy_trace={''.join(map(str, busy)) or '-'} "
            f"clear_aw_pre_fall={'-' if clr_aw is None else clr_aw} "
            f"ar_pre_fall={'-' if ar_pre is None else ar_pre} expect_aw=0 expect_ar=0"
        )
        if (
            not err_st & ST_ERROR
            or not (err_code ^ err_code_reset) & ERROR_CODE_MASK
            or rb_bad
            or hs_rb != walk_mask
            or hs_rb == HS_MASK_RESET
            or w["rise"] is None
            or w["busy_pre"] != 0
            or not busy
            or busy[-1] != 1
            or clr_aw != 0
            or ar_pre != 0
        ):
            self._ctrl_missing("CTRL-DMA-CLR-WALK-RST", ctrl)
        self.logger.info("CTRL-DMA-CLR-WALK-RST PASS seed=%d %s", cfg.seed, ctrl)
        await self._cold_reset("clear_walk_release", session=False)
        cmps = err_cmps
        for name in WALK_RESET_REGS:
            fc = field_compare(
                await dma.rd(SECURE_DMA.addr(name)),
                SECURE_DMA.reset32(name),
                SECURE_DMA.mask32(name),
            )
            cmps.append((name, fc))
        line = (
            "contract=secure_dma.rdl:205-254,289-403,reset_controller.adoc:45-52 "
            f"walk_delay={delay} " + " ".join(f"{name.lower()}[{fc.fields()}]" for name, fc in cmps)
        )
        if not all(fc.ok for _, fc in cmps):
            self._fail("CHK-DMA-CLR-WALK-RST", line)
        rec, rec_ok = await self._recovery_copy(rng)
        line += f" {rec}"
        if not rec_ok:
            self._fail("CHK-DMA-CLR-WALK-RST", line)
        self._pass("CHK-DMA-CLR-WALK-RST", line)

    async def _tx_cell(self, w: int) -> None:
        """CHK-HS-TRIG-TX: the TX term of the trigger, ``TXQD < TX_WATERMARK``."""
        cfg = self.cfg_
        spi = self.spi
        await self._cold_reset("tx_term", session=False)
        # Set-up, window closed: SPIEN 0 (the TX FIFO keeps its words, no
        # command runs), RX_WATERMARK 1 with RXQD 0 (RX term false),
        # TX_WATERMARK 0, EVENT_ENABLE 0, INTR_ENABLE 0.
        ctrl0 = 1 << CTRL_RX_WM_LSB
        await spi.wr(EVENT_ENABLE, 0)
        await spi.wr(SPI_INTR_ENABLE, 0)
        await spi.wr(SPI_CONTROL, ctrl0)
        await ClockCycles(cocotb.top.clk_i, TX_SETTLE_CLKS)
        st0 = await spi.read_status()
        lvl0 = self.tw.level()
        pre = f"pre_txqd={st0.txqd} pre_rxqd={st0.rxqd} pre_trig={lvl0}"
        if st0.txqd != 0 or st0.rxqd != 0 or lvl0 != 0:
            self._ctrl_missing("CHK-HS-TRIG-TX", f"wm={w} {pre}")
        # Spec rule: trigger = TXQD < TX_WATERMARK while the RX term is false.
        # Negative-control hook: ``txqd <= w``; the state at TXQD = W expects 1 and
        # CHK-HS-TRIG-TX fails there.

        def rule(txqd: int) -> int:
            return int(txqd < w)

        # Negative-control hook: write W + 1 (or 0) while the rule keeps W; the state
        # at TXQD = W (or TXQD = 0) fails and its cell is not sampled.
        wm_written = w
        open_graded_window(TEST, self.logger)
        m_cell = self.trig.mark()
        t_wr = self.tw.clk
        await spi.wr(SPI_CONTROL, ctrl0 | (wm_written << CTRL_TX_WM_LSB))
        states: list[str] = []
        ctrl_bad: list[str] = []
        bad: list[str] = []
        t_edge: dict[str, int | None] = {"rise": None, "fall": None}
        t_last = None
        for k in range(w + 1):
            if k:
                await spi.push_tx(k)
                t_last = self.tw.clk
            exp = rule(k)
            # The first state raises the probe, the state at TXQD = W lowers it;
            # each wait is bounded and a miss fails below.
            want = "rise" if k == 0 else ("fall" if k == w else None)
            if want == "rise" and exp:
                try:
                    t_edge["rise"] = await self.trig.wait_rise(m_cell, TRIG_RISE_CLKS)
                except BitWatchTimeout:
                    bad.append(f"k={k}:no_rise")
            elif want == "fall" and not exp:
                try:
                    t_edge["fall"] = await self.trig.wait_level(0, TRIG_RISE_CLKS)
                except BitWatchTimeout:
                    bad.append(f"k={k}:no_fall")
            st = None
            for _ in range(TX_QD_READS):
                st = await spi.read_status()
                if st.txqd == k:
                    break
            if want is None:
                # A state with no edge expected: watch for a fall for as long as
                # an expected edge may take.
                try:
                    await self.trig.wait_level(0, TRIG_RISE_CLKS)
                except BitWatchTimeout:
                    pass
            else:
                await ClockCycles(cocotb.top.clk_i, TX_SETTLE_CLKS)
            lvl = self.tw.level()
            falls = len(self.trig.fall_clks_since(m_cell))
            rises = self.trig.rises_since(m_cell)
            states.append(f"{k}:txqd={st.txqd},trig={lvl},exp={exp},rises={rises},falls={falls}")
            if st.txqd != k or st.rxqd != 0:
                ctrl_bad.append(f"k={k}")
            # The state at TXQD 0 raises the probe once; it falls only at a
            # state the rule makes 0.
            if lvl != exp or rises != 1 or falls != int(not exp):
                bad.append(f"k={k}")
            if bad or ctrl_bad:
                break
        lat_rise = None if t_edge["rise"] is None else t_edge["rise"] - t_wr
        lat_fall = None if None in (t_edge["fall"], t_last) else t_edge["fall"] - t_last
        self.logger.info(
            "INFO-HS-TRIG-TX-LAT LOG seed=%d wm=%d rise_clks_after_wm_write=%s "
            "fall_clks_after_last_word=%s",
            cfg.seed,
            w,
            lat_rise,
            lat_fall,
        )
        line = (
            f"wm={w} wm_written={wm_written} rx_watermark=1 spien=0 {pre} "
            f"states={';'.join(states)} bad={','.join(bad) or '-'}"
        )
        if ctrl_bad:
            self._ctrl_missing("CHK-HS-TRIG-TX", f"{line} txqd_mismatch={','.join(ctrl_bad)}")
        if bad:
            self._fail("CHK-HS-TRIG-TX", line)
        self._pass("CHK-HS-TRIG-TX", line)
        close_graded_window(self.logger)

    async def _lane_read(self, lanes: int, opcode: int, addr: int, nbytes: int) -> list[int]:
        """One flash read at ``lanes`` lanes; returns the RXDATA words."""
        spi = self.spi
        addr_lanes, dummy = LANE_SHAPE[opcode]
        a = addr.to_bytes(3, "big")
        if addr_lanes == 1:
            tx_segs = [(1, bytes([opcode]) + a)]
        else:
            tx_segs = [(1, bytes([opcode])), (addr_lanes, a)]
        # Each TX segment takes its own TXDATA words: the host drops the unused
        # bytes of a word at the end of a segment.
        for _, seg in tx_segs:
            padded = seg + b"\0" * (-len(seg) % 4)
            for j in range(0, len(padded), 4):
                await spi.push_tx(int.from_bytes(padded[j : j + 4], "little"))
        mark = self.pads.mark()
        for seg_lanes, seg in tx_segs:
            await spi.issue_command(
                command_word(len(seg) - 1, speed=SPEED[seg_lanes], direction=DIR_TX, csaat=1)
            )
        if dummy:
            await spi.issue_command(
                command_word(dummy - 1, speed=SPEED[lanes], direction=DIR_DUMMY, csaat=1)
            )
        await spi.issue_command(
            command_word(nbytes - 1, speed=SPEED[lanes], direction=DIR_RX, csaat=0)
        )
        return await self._drain_words(nbytes // 4, mark, f"lane read x{lanes}")

    async def _lane_leg(self) -> None:
        """CHK-HS-LANE-RX: one read at x1, x2 and x4, in the seeded order."""
        cfg = self.cfg_
        await self._cold_reset("lanes")
        # The rst_ni pulse clears the SPI host configuration (SPIEN, CONFIGOPTS).
        await self._spi_config(cfg.wm)
        open_graded_window(TEST, self.logger)
        for lanes in cfg.lane_order:
            opcode, addr, data = cfg.lane_reads[lanes]
            words = await self._lane_read(lanes, opcode, addr, len(data))
            delivered = self._rx_bytes(words, data, f"lane_x{lanes}")
            line = (
                f"width=x{lanes} opcode=0x{opcode:02x} addr=0x{addr:06x} bytes={len(data)} "
                f"expected={data.hex()} delivered={delivered.hex()}"
            )
            if delivered != data:
                self._fail("CHK-HS-LANE-RX", line)
            self._pass("CHK-HS-LANE-RX", line)
            # Negative-control hook: for lanes == 2 register
            # ``delivered`` with one byte flipped (XOR 0xFF); the byte count
            # stays the same, so CHK-SPI-SB-RX fails on the x2 byte compare.
            self._expect_rx(
                opcode, lanes, delivered, want=len(data), label=f"lane_x{lanes}", addr=addr
            )
        close_graded_window(self.logger)

    async def run_scenario(self) -> None:
        self.cfg_ = cfg = _Cfg(self.random_seed())
        self.n_checks = 0
        self.sess = None
        self.order = SepSpiByteOrder()
        dut = cocotb.top
        if FOUR_LANE_PLUSARG not in cocotb.plusargs:
            raise AssertionError(
                f"{TEST} needs +{FOUR_LANE_PLUSARG}: the DUT must receive spi_sd_i on every lane"
            )
        self.logger.info(
            "INFO-PLAN seed=%d runs=depth,reference,trigger,lanes,normal,handshake,masked,stop,clear,"
            "clear_comp,masked_alt,tx_term,clear_outside_range,clear_bus0,clear_unaligned,"
            "clear_buserr,clear_walk_reset graded=trigger,lanes,"
            "handshake,masked,stop,clear,clear_comp,masked_alt,tx_term checks=CHK-HS-MASKED,"
            "CHK-HS-GO,CHK-HS-STOP,CHK-HS-NOCHUNK,CHK-HS-DATA,CHK-HS-TRIG-EQ,CHK-HS-TRIG-TX,"
            "CHK-HS-LANE-RX,CHK-HS-CLR,CHK-HS-CLR-IDX,CHK-DMA-CLR-BUS0,CHK-DMA-CLR-BUS0-ABORT,"
            "CHK-DMA-CLR-BUSERR,CHK-DMA-CLR-WALK-RST,"
            "CHK-SPI-SESSION-FRAMES,CHK-SPI-SB-RX,CHK-SPI-WIRE",
            cfg.seed,
        )
        self.logger.info(
            "INFO-DRAW seed=%d chunk=%d n=%d mask_hi=0x%03x n_stop=%d clkdiv=%d wm=%d "
            "chunks_total_stop=%d eq_wm=%d eq_chunk=%d",
            cfg.seed,
            cfg.chunk,
            cfg.n,
            cfg.mask_hi,
            cfg.n_stop,
            cfg.clkdiv,
            cfg.wm,
            cfg.chunks_total_stop,
            cfg.eq_wm,
            cfg.eq_chunk,
        )
        self.logger.info(
            "INFO-DRAW seed=%d flash_addr=0x%06x flash_words=%s",
            cfg.seed,
            FLASH_ADDR,
            ",".join(f"{w:08x}" for w in cfg.flash_words),
        )
        self.logger.info(
            "INFO-DRAW seed=%d lane_order=%s lane_reads=%s",
            cfg.seed,
            ",".join(f"x{lanes}" for lanes in cfg.lane_order),
            " ".join(
                f"x{lanes}:op=0x{op:02x},addr=0x{addr:06x},bytes={len(data)}"
                for lanes, (op, addr, data) in sorted(cfg.lane_reads.items())
            ),
        )
        self.logger.info(
            "INFO-DRAW seed=%d nm_sentinel=0x%08x nm_src_words=%d",
            cfg.seed,
            cfg.nm_sentinel,
            len(cfg.nm_src),
        )

        self.write_efuse_image(SepEfuseImage().load(str(EFUSE_IMAGE)))
        await self.bring_up_no_cpu(max_cycles=SENSE_CYCLES)
        self.suppress_host_axi_transaction_info()
        self.tw = SepBitWatch(dut.spi_lsio_trigger_probe_o, {"trig": 0}).start()
        self.trig = self.tw
        self.busy = SepBitWatch(dut.dma_busy_probe_o, {"busy": 0}).start()
        self.irq = SepBitWatch(
            dut.sep_internal_interrupts_probe_o,
            {"chunk": agg_from_pic("DMA chunk done"), "done": agg_from_pic("DMA transfer done")},
        ).start()
        self.pads = SepSpiPadSampler(keep_edges=False).start()
        self.spi = SepSpiHostOps(self, clock=self.pads.now)
        self.dma = SepDmaOps(self)
        self.mem = SepMemWords(self)
        # Runs only inside the handshake and interrupt-clear runs and never
        # across an rst_ni release; the clear-walk reset run stops it after the
        # rst_ni fall it drives.
        self.dtap = SepDmaTap(dut)
        self.wire = SepSpiWireMonitor(dut, name="sep_spi_hs_wire")
        self.flash = OcahSpiFlash(
            dut.spi_cs_n_o,
            dut.spi_sck_o,
            dq_out=dut.spi_sd_o,
            dq_in=dut.spi_sd_i,
            mode="quad_io",
            name="sep_spi_hs_flash",
        )
        self.flash.write_memory(FLASH_ADDR, cfg.flash_bytes())
        for _, addr, data in cfg.lane_reads.values():
            self.flash.write_memory(addr, data)
        self.flash.init_signals()
        await self.flash.start()
        try:
            await self._body()
        finally:
            close_graded_window(self.logger)
            if self.sess is not None:
                # Only after an earlier failure: stop without grading.
                self.sess = None
                try:
                    await self.wire.monitor.stop()
                except AssertionError as exc:
                    self.logger.error("SPI wire monitor stop after a failure: %s", exc)
            await self.flash.stop()
            for w in (self.tw, self.busy, self.irq):
                await w.stop()
            await self.dtap.stop()
            await self.pads.stop()
        self.result_pass(TEST, cfg.seed, self.n_checks)

    async def _normal_control(self) -> dict:
        """Normal-mode control (no SPI traffic, no monitor session): a memory-to-memory copy."""
        cfg = self.cfg_
        await self._cold_reset("normal", session=False)
        dma = self.dma
        await dma.program_range(SRAM_BASE, NM_RANGE_LIMIT)
        await dma.wr(SECURE_DMA.addr("ADDR_SPACE_ID"), ASID)
        await self.mem.fill(NM_SRC, cfg.nm_src)
        await self.mem.fill(NM_DST, [cfg.nm_sentinel] * (NM_TOTAL // 4))
        await dma.program_transfer(
            src=NM_SRC, dst=NM_DST, total=NM_TOTAL, chunk=NM_CHUNK, width_enc=2
        )
        await dma.wr(INTR_ENABLE, INTR_EN_CHUNK | INTR_EN_DONE)
        m_irq = self.irq.mark()
        await dma.go(opcode=OP_COPY, hs=0, initial=1)
        res = await dma.run_to_done(NM_TOTAL, busy=self.busy, w1c_chunk_done=True)
        st = res.status
        statuses = list(res.statuses)
        if st.busy:
            st = await dma.poll_status(lambda s: s.busy == 0, 2_000, "normal mode: BUSY=0")
            statuses.append(st)
        irq_rises = self.irq.rises_since(m_irq, "chunk")
        nm_done_rises = self.irq.rises_since(m_irq, "done")
        nm_chunk_polls = sum(s.chunk_done for s in statuses)
        go_nm = self._go_cmp(await dma.rd(DMA_CONTROL))
        nm_img = await self.mem.read(NM_DST, NM_TOTAL // 4)
        self.logger.info(
            "CTRL-HS-NORMAL LOG seed=%d done=%d error=%d polls=%d polls_with_chunk_done=%d "
            "chunk_irq_rises=%d go_writes=%d go=%d image_equal=%d",
            cfg.seed,
            st.done,
            st.error,
            len(statuses),
            nm_chunk_polls,
            irq_rises,
            res.go_writes,
            int(bool(go_nm.got & GO_MASK)),
            int(nm_img == cfg.nm_src),
        )
        if not st.done or st.error:
            self._ctrl_missing("CHK-HS-GO", f"normal-mode copy did not end in DONE: {st.fmt()}")
        return {
            "polls": len(statuses),
            "chunk_polls": nm_chunk_polls,
            "chunk_irq_rises": irq_rises,
            "done_irq_rises": nm_done_rises,
            "go": int(bool(go_nm.got & GO_MASK)),
        }

    def _grade_nochunk(self, hs_polls, hs_irq_rises: int, hs_irq_high: int, hs_intr_en: int, nm):
        """CHK-HS-NOCHUNK on the handshake run, with the normal-mode controls."""
        hs_chunk_polls = sum(st.chunk_done for st in hs_polls)
        line = (
            f"polls_with_chunk_done={hs_chunk_polls} polls={len(hs_polls)} "
            f"chunk_irq_rises={hs_irq_rises} chunk_irq_high_clks={hs_irq_high} "
            f"control_normal_polls={nm['polls']} control_chunk_irq_rises={nm['chunk_irq_rises']} "
            f"control_normal_polls_with_chunk_done={nm['chunk_polls']} "
            f"control_hs_intr_enable=0x{hs_intr_en:08x}"
        )
        # The poll leg and the line leg each need their own control: a dead or
        # mis-bound bit-9 tap reads 0 here, and so does a handshake run whose
        # INTR_ENABLE.DMA_CHUNK_DONE write did not land.
        if nm["chunk_polls"] < 1 or nm["chunk_irq_rises"] < 1 or not hs_intr_en & INTR_EN_CHUNK:
            self._ctrl_missing("CHK-HS-NOCHUNK", line)
        if hs_chunk_polls or hs_irq_rises or hs_irq_high:
            self._fail("CHK-HS-NOCHUNK", line)
        self._pass("CHK-HS-NOCHUNK", line)

    def _grade_go_total(
        self,
        *,
        ctl_total: int,
        st_total: DmaStatus,
        ctl_after: int,
        st_after: DmaStatus,
        done_before_total: list[int],
        hs_done_rises: list[int],
        hs_done_level: int,
        hs_dst_aw: list[int],
        hs_intr_en: int,
        nm,
        t_fill: int,
    ) -> None:
        """CHK-HS-GO, leg ``total`` (handshake run).

        "For hardware handshake operation, the DMA engine keeps the `go` bit
        set across chunks and clears it, setting `status.done`, once
        `total_data_size` bytes have been transferred." (secure_dma.adoc,
        CONTROL.GO): GO=0 with DONE=1 after the t_fill wait that follows the
        total. "An interrupt is raised when the entire data transfer (as
        defined by `TOTAL_DATA_SIZE`) is complete." (dma programmers_guide.md,
        Transfer Completion): with INTR_ENABLE.DMA_DONE=1, PIC source 9 (bit 8
        of sep_internal_interrupts_probe_o) rises once, after the last write to
        the destination, and is high at the end of the wait. The text states
        no clock for the clear, so CONTROL and STATUS read as soon as the
        destination holds the total are logged only.
        """
        cfg = self.cfg_
        go_at_total = int(bool(ctl_total & GO_MASK))
        go_after_total = int(bool(ctl_after & GO_MASK))
        last_dst_aw = max(hs_dst_aw) if hs_dst_aw else None
        done_irq_after_last_write = int(
            len(hs_done_rises) == 1 and last_dst_aw is not None and hs_done_rises[0] > last_dst_aw
        )
        line = (
            f"leg=total go_after_total={go_after_total} "
            f"done_after_total={st_after.done} control_after_total=0x{ctl_after:08x} "
            f"done_irq_rises={len(hs_done_rises)} done_irq_level={hs_done_level} "
            f"done_irq_after_last_write={done_irq_after_last_write} "
            f"control_normal_go={nm['go']} "
            f"control_done_before_total={int(0 in done_before_total)} "
            f"control_normal_done_irq_rises={nm['done_irq_rises']} "
            f"control_dst_aw={len(hs_dst_aw)}"
        )
        # Controls: the normal-mode copy ends with GO=0 and raises the done
        # line (a dead or mis-bound bit-8 tap fails), a poll of the handshake
        # run before the total reads DONE=0 (a DONE bit that reads 1 regardless
        # fails), INTR_ENABLE.DMA_DONE reads back set, and the tap saw the
        # destination writes the done rise is ordered against.
        if (
            nm["go"] != 0
            or 0 not in done_before_total
            or nm["done_irq_rises"] < 1
            or not hs_intr_en & INTR_EN_DONE
            or not hs_dst_aw
        ):
            self._ctrl_missing("CHK-HS-GO", line)
        self.logger.info(
            "INFO-HS-GO-TOTAL seed=%d go_at_total=%d done_at_total=%d control_at_total=0x%08x "
            "t_fill=%d",
            cfg.seed,
            go_at_total,
            st_total.done,
            ctl_total,
            t_fill,
        )
        if (
            go_after_total != 0
            or st_after.done != 1
            or not done_irq_after_last_write
            or hs_done_level != 1
        ):
            self._fail("CHK-HS-GO", line)
        self._pass("CHK-HS-GO", line)

    def _grade_go_between(self, go_before: int, n_moved: int, n_re: int, n_tot: int) -> None:
        """CHK-HS-GO, leg ``between_chunks`` (stop run): GO reads 1 below the total."""
        line = (
            f"leg=between_chunks go_held_between_chunks={go_before} "
            f"chunks_moved={n_re} chunks_total={n_tot}"
        )
        # Control: at least one chunk moved and fewer than the total.
        if n_moved < 1 or n_re >= n_tot:
            self._ctrl_missing("CHK-HS-GO", line)
        if go_before != 1:
            self._fail("CHK-HS-GO", line)
        self._pass("CHK-HS-GO", line)

    async def _body(self) -> None:
        cfg = self.cfg_
        nw = cfg.n * cfg.cw

        # Steps 1-3: depth check (control).
        await self._depth_check()

        # Step 4: reference run (control) and the sentinel.
        ref = await self._reference_run()
        ref_set = set(ref)
        self.sentinel = unique_words(cfg.rng, 1, exclude=ref_set)[0]
        ref_distinct = int(len(set(ref[:nw])) == nw)
        # Golden of CHK-HS-DATA: the flash bytes at address 0, in stream order.
        fb = cfg.flash_bytes()
        golden = fb[: 4 * nw]
        # Negative-control hook: reverse the chunk order of ``golden``
        # (chunks of cfg.chunk bytes); CHK-HS-DATA fails.
        ref_img = word_image(ref[:nw], self.order.order)
        ref_match = sum(1 for i in range(0, 4 * nw, 4) if ref_img[i : i + 4] == golden[i : i + 4])
        self.logger.info(
            "CTRL-HS-REF LOG seed=%d words=%d ref_distinct=%d ref_match_golden=%d/%d "
            "sentinel=0x%08x ref=%s",
            cfg.seed,
            len(ref),
            ref_distinct,
            ref_match,
            nw,
            self.sentinel,
            ",".join(f"{w:08x}" for w in ref),
        )

        # Trigger cell and lane reads.
        await self._trigger_cell()
        await self._lane_leg()

        # Steps 10-12: normal-mode control, before the handshake run so that
        # CHK-HS-NOCHUNK and CHK-HS-GO grade inside the handshake window.
        nm = await self._normal_control()

        # Steps 5-6: handshake run, mask bit 0 set.
        await self._cold_reset("handshake")
        rx_bytes = cfg.n * cfg.chunk + cfg.extra_bytes
        bound = cfg.seg_clks(rx_bytes)
        await self.dma.wr(INTR_ENABLE, INTR_EN_CHUNK | INTR_EN_DONE)
        # Control of the line legs of CHK-HS-NOCHUNK and CHK-HS-GO: INTR_ENABLE
        # resets to 0, so a lost write would also keep bits 9 and 8 low.
        hs_intr_en = await self.dma.rd(INTR_ENABLE)
        self.logger.info(
            "CTRL-HS-INTR-EN LOG seed=%d intr_enable=0x%08x chunk_en=%d done_en=%d",
            cfg.seed,
            hs_intr_en,
            int(bool(hs_intr_en & INTR_EN_CHUNK)),
            int(bool(hs_intr_en & INTR_EN_DONE)),
        )
        m_hs_irq = self.irq.mark()
        self.dtap.start()
        m_hs_tap = self.dtap.mark()
        t_go, _ = await self._hs_start(
            mask=cfg.mask_on, total=cfg.n * cfg.chunk, dst_words=nw, rx_bytes=rx_bytes
        )
        hs_polls: list[DmaStatus] = []
        last_addr = HS_DST + 4 * (nw - 1)
        while True:
            if self.tw.clk - t_go > bound:
                msg = (
                    f"FAIL-DMA-TIMEOUT seed={cfg.seed}: last word of chunk {cfg.n} still holds the "
                    f"sentinel {bound} clocks after GO (polls={len(hs_polls)})"
                )
                self.logger.error(msg)
                raise AssertionError(msg)
            hs_polls.append(await self.dma.read_status())
            if (await self.mem.read(last_addr, 1))[0] != self.sentinel:
                break
        t_fill = self.tw.clk - t_go
        # The MASK write of this run differs from its reset value (draw), so this
        # read-back after the fill shows the write landed; it does not move the
        # GO-to-poll timing.
        mask_rb = await self.dma.rd(HANDSHAKE_INTR_ENABLE) & HS_MASK_FIELD
        mask_exp = cfg.mask_on & HS_MASK_FIELD
        dest = await self.mem.read(HS_DST, nw)
        got = self._rx_bytes(dest, golden, "handshake")
        mismatch = [i for i in range(nw) if got[4 * i : 4 * i + 4] != golden[4 * i : 4 * i + 4]]
        line = (
            f"width=x1 bytes={4 * nw} words={nw} chunks={cfg.n} chunk={cfg.chunk} wm={cfg.wm} "
            f"mask=0x{cfg.mask_on:03x} mask_rb_go=0x{self.hs_mask_rb:03x} mask_rb=0x{mask_rb:03x} "
            f"mask_exp=0x{mask_exp:03x} mismatch={len(mismatch)} "
            f"first_mismatch_word={mismatch[0] if mismatch else '-'} ref_distinct={ref_distinct} "
            f"dest={','.join(f'{w:08x}' for w in dest)}"
        )
        if not ref_distinct or mask_rb != mask_exp:
            self._ctrl_missing("CHK-HS-DATA", line)
        if mismatch:
            self._fail("CHK-HS-DATA", line)
        self._pass("CHK-HS-DATA", line)
        self._expect_rx(FLASH_READ, 1, got, want=4 * nw, label="handshake")
        self.logger.info(
            "INFO-T-FILL LOG seed=%d t_fill_clks=%d polls=%d", cfg.seed, t_fill, len(hs_polls)
        )
        # CHK-HS-GO at the total: CONTROL and STATUS once the destination holds
        # TOTAL_DATA_SIZE bytes (logged), and again after a further t_fill wait
        # (graded).
        n_polls_before_total = len(hs_polls)
        ctl_total = await self.dma.rd(DMA_CONTROL)
        st_total = await self.dma.read_status()
        t1 = self.tw.clk
        while self.tw.clk - t1 < t_fill:
            hs_polls.append(await self.dma.read_status())
        ctl_after = await self.dma.rd(DMA_CONTROL)
        st_after = await self.dma.read_status()
        hs_done_rises = self.irq.rise_clks_since(m_hs_irq, "done")
        hs_done_level = self.irq.level("done")
        hs_ev = self.dtap.since(m_hs_tap)
        # The tap and the interrupt watch count the same clk_i edges from
        # marks taken at one time step, so a tap clock maps onto the watch.
        tap_to_irq = m_hs_irq.clk - m_hs_tap.clk
        hs_dst_aw = [
            b.clk + tap_to_irq
            for b in hs_ev.aw
            if b.addr is not None and HS_DST <= b.addr < HS_DST + 4 * nw
        ]
        # Control of CHK-HS-CLR: CLEAR_INTR_SRC = 0 from reset.
        hs_clr_aw = sum(1 for b in hs_ev.aw if b.addr == CLR_ADDR)
        hs_aw = len(hs_ev.aw)
        hs_irq_rises = self.irq.rises_since(m_hs_irq, "chunk")
        hs_irq_high = self.irq.high_clocks_since(m_hs_irq, "chunk")
        self._probe_log("handshake")
        for i, st in enumerate(hs_polls):
            self.logger.debug("INFO-HS-POLL %d %s", i, st.fmt())
        hs_chunk_polls = sum(st.chunk_done for st in hs_polls)
        self.logger.info(
            "INFO-HS-POLL LOG seed=%d polls=%d polls_with_chunk_done=%d chunk_irq_rises=%d "
            "chunk_irq_high_clks=%d last=%s",
            cfg.seed,
            len(hs_polls),
            hs_chunk_polls,
            hs_irq_rises,
            hs_irq_high,
            hs_polls[-1].fmt(),
        )
        self._grade_nochunk(hs_polls, hs_irq_rises, hs_irq_high, hs_intr_en, nm)
        self._grade_go_total(
            ctl_total=ctl_total,
            st_total=st_total,
            ctl_after=ctl_after,
            st_after=st_after,
            done_before_total=[p.done for p in hs_polls[:n_polls_before_total]],
            hs_done_rises=hs_done_rises,
            hs_done_level=hs_done_level,
            hs_dst_aw=hs_dst_aw,
            hs_intr_en=hs_intr_en,
            nm=nm,
            t_fill=t_fill,
        )
        await self._release(HS_MASK_PASS_MASK | HS_MASK_PASS_RUN)
        close_graded_window(self.logger)
        # Leave GO clear for the next run, also on a DUT that kept it set.
        await self.dma.wr(DMA_CONTROL, self.dma.last_control & ~GO_MASK)
        await self.dtap.stop()
        mask1_filled = 1  # the poll above ended on a non-sentinel last word

        # Step 7: masked run, mask bit 0 clear.
        await self._masked_run("masked", cfg.mask_off, nw, rx_bytes, t_fill, mask1_filled)

        # Step 8: stop run.
        await self._cold_reset("stop")
        n_tot = cfg.chunks_total_stop
        tot_words = n_tot * cfg.cw
        rx_stop = cfg.n_stop * cfg.chunk + cfg.extra_bytes
        t_go, pad_mark = await self._hs_start(
            mask=cfg.mask_on, total=n_tot * cfg.chunk, dst_words=tot_words, rx_bytes=rx_stop
        )
        await self.spi.wait_segment_done(self.pads, pad_mark, bound_clks=cfg.seg_clks(rx_stop))
        img1 = await self._stable_image(tot_words, t_fill, "first segment")
        filled = self._filled(img1, n_tot)
        n_moved = sum(filled)
        self.logger.info(
            "INFO-STOP-PRE LOG seed=%d n_moved=%d chunks_total=%d filled=%s",
            cfg.seed,
            n_moved,
            n_tot,
            "".join(str(int(f)) for f in filled),
        )
        # Engine state while GO is 1 and the trigger is low: STATUS.BUSY,
        # CFG_REGWEN and the DMA busy output, read before the re-trigger.
        wait_st = DmaStatus(await self.dma.rd(DMA_STATUS))
        wait_regwen = await self.dma.rd(DMA_CFG_REGWEN)
        self.logger.info(
            "INFO-DMA-HS-WAIT LOG seed=%d busy=%d cfg_regwen=0x%x busy_probe=%s",
            cfg.seed,
            wait_st.busy,
            wait_regwen,
            self.busy.level(),
        )
        # Re-trigger leg, GO still 1: the DMA drained RXQD below RX_WATERMARK, so
        # the trigger is low; a second segment of W+1 words raises it again and
        # the engine moves the next chunk (OpenTitan DMA theory of operation:
        # an assertion of an enabled trigger moves an entire chunk; while it is
        # not asserted the engine waits for the next chunk).
        # Stream of the RX FIFO: the first segment, then the second segment;
        # each segment is a READ at flash address 0, so the golden is the
        # flash-model bytes of each, never the reference run's RXDATA words.
        stream = fb[:rx_stop] + fb[: cfg.extra_bytes]
        re_low_before = int(self.tw.level() == 0)
        m_re = self.trig.mark()
        mark_re = await self._spi_sequence(cfg.extra_bytes)
        await self.spi.wait_segment_done(
            self.pads, mark_re, bound_clks=cfg.seg_clks(cfg.extra_bytes)
        )
        img_re = await self._stable_image(tot_words, t_fill, "re-trigger segment")
        re_rises = self.trig.rises_since(m_re)
        filled_re = self._filled(img_re, n_tot)
        n_re = sum(filled_re)
        re_words = n_re * cfg.cw
        re_want = stream[: 4 * re_words]
        re_data = int(
            len(re_want) == 4 * re_words
            and self._rx_bytes(img_re[:re_words], re_want, "stop_retrigger_dest") == re_want
            and all(w == self.sentinel for w in img_re[re_words:])
        )
        self.logger.info(
            "INFO-STOP-RETRIG chk=CHK-HS-STOP seed=%d n_moved_retrigger=%d filled=%s "
            "trigger_low_before=%d trigger_rises=%d",
            cfg.seed,
            n_re,
            "".join(str(int(f)) for f in filled_re),
            re_low_before,
            re_rises,
        )
        # Step 9: GO clear, more Rx data.
        # Control: GO still reads 1 before the clear, so the stop is caused by
        # the firmware write and not by an engine that cleared GO itself.
        go_before = int(bool(await self.dma.rd(DMA_CONTROL) & GO_MASK))
        self._grade_go_between(go_before, n_moved, n_re, n_tot)
        stop_ctrl = self.dma.last_control & ~GO_MASK
        m_trig = self.trig.mark()
        await self.dma.wr(DMA_CONTROL, stop_ctrl)
        t_clr = self.tw.clk
        mark_more = await self._spi_sequence(cfg.extra_bytes)
        await self._wait_clocks(t_clr + t_fill)
        trig_high = self.trig.high_clocks_since(m_trig)
        # "Firmware clears the go bit to stop the hardware handshake operation
        # earlier." (secure_dma.adoc, CONTROL.GO): GO reads 0 after the clear.
        go_after_clear = int(bool(await self.dma.rd(DMA_CONTROL) & GO_MASK))
        img3 = await self.mem.read(HS_DST, tot_words)
        after = img3[re_words:]
        after_kept = int(all(w == self.sentinel for w in after))
        moved_kept = int(img3[:re_words] == img_re[:re_words])
        self._probe_log("stop")
        line = (
            f"n_stop={cfg.n_stop} n_moved={n_moved} n_moved_retrigger={n_re} "
            f"chunks_total={n_tot} re_data_match={re_data} "
            f"control_re_trigger_low_before={re_low_before} "
            f"control_re_trigger_rises={re_rises} "
            f"dest_after_clear_sentinel={after_kept} trigger_high_clk={trig_high} "
            f"window_clks={t_fill} go_before_clear={go_before} "
            f"control_after_clear=0x{stop_ctrl:08x} go_after_clear={go_after_clear} "
            f"moved_unchanged={moved_kept} mask_rb=0x{self.hs_mask_rb:03x}"
        )
        # GO=1 before the clear is graded by CHK-HS-GO (leg=between_chunks) above.
        if n_moved < 1 or n_re >= n_tot or trig_high < 1:
            self._ctrl_missing("CHK-HS-STOP", line)
        if not re_low_before or re_rises < 1:
            self._ctrl_missing("CHK-HS-STOP", line)
        # With GO=1 the trigger that rises again moves the next chunk.
        if n_re <= n_moved or not re_data:
            self._fail("CHK-HS-STOP", line)
        if not (after_kept and moved_kept) or go_after_clear != 0:
            self._fail("CHK-HS-STOP", line)
        self._pass("CHK-HS-STOP", line)
        await self._release(HS_MASK_PASS_MASK | HS_MASK_PASS_RUN)
        close_graded_window(self.logger)
        # The words the DMA left in the RX FIFO (rest of the first two frames,
        # then the third frame) go out through RXDATA.
        moved = img3[:re_words]
        held = rx_stop // 4 + cfg.extra_bytes // 4
        rest = await self._drain_words(
            held - len(moved) + cfg.extra_bytes // 4, mark_more, "stop run after the GO clear"
        )
        got = moved + rest
        f1, f2 = rx_stop // 4, held
        for label, seg, n in (
            ("stop_first", got[:f1], rx_stop),
            ("stop_retrigger", got[f1:f2], cfg.extra_bytes),
            ("stop_more", got[f2:], cfg.extra_bytes),
        ):
            self._expect_rx(FLASH_READ, 1, self._rx_bytes(seg, fb[:n], label), want=n, label=label)

        # Interrupt-clear run and its complement run: the handshake copy with
        # the clear writes.
        plan = self._clear_plan()
        for k in range(len(CLR_IDX_RUNS)):
            await self._clear_run(plan, k, nw, rx_bytes, t_fill, hs_clr_aw, hs_aw)

        # Appended draws: the second masked run and the TX-term cell. The
        # second masked run takes the masked class the first one did not.
        alt_hi = 1 + cfg.rng.randrange(HS_MASK_FIELD >> 1)
        mask_alt = 0 if cfg.mask_hi else alt_hi << 1
        tx_wm = cfg.rng.randrange(1, 5)
        self.logger.info(
            "INFO-DRAW seed=%d alt_hi=0x%03x mask_alt=0x%03x tx_wm=%d",
            cfg.seed,
            alt_hi,
            mask_alt,
            tx_wm,
        )
        await self._masked_run("masked_alt", mask_alt, nw, rx_bytes, t_fill, mask1_filled)
        await self._tx_cell(tx_wm)

        # Clear-range, clear-bus and clear-unaligned runs.
        clr_rng = SepSeededRng(cfg.seed ^ CLR_SALT)
        for variant, range_base, bus, leg, clr_addr in CLR_VARIANTS:
            await self._clear_obs_run(variant, range_base, bus, leg, clr_addr, clr_rng, t_fill)
        await self._clear_err_run(clr_rng, t_fill)
        await self._clear_walk_reset()
        last = self.spi.status_log[-1] if self.spi.status_log else None
        self.order.log_info(
            self.logger, cfg.seed, status_byteorder=None if last is None else last.byteorder
        )
