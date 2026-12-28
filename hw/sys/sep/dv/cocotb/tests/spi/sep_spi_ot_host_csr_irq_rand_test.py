# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The OT SPI host CSRs, interrupts, error bits, watermark and enable follow the spi_host spec.

A combined-per-group `[RAND-REP]` for the OT SPI host control plane: register R/W,
TX FIFO, command queue, interrupts, error handling, watermark and enable/disable.
The legs below run segments at CONFIGOPTS CLKDIV 1 and at a drawn CLKDIV of 1 to 3,
and read RXDATA to move the RX FIFO levels (RXWM, RXFULL, UNDERFLOW). The SCK period
at a programmed divider is graded by ``sep_spi_pad_timing_cfg_rand_test``, not
here. Drives the upstream
OpenTitan spi_host CSRs (@0x10B0_0000, NUM_CS=1) directly over the CPU-LSU AXI splice
(no_cpu, no firmware, no flash BFM).
This is the host control plane, distinct from `sep_spi_ot_flash_cmd_rand_test`
(flash command datapath) and `sep_spi_ot_dma_rx_test` (flash READ + DMA).

Randomization (single source of randomness): SepSpiHostCfg seeds
legal field values for the register R/W walk + two watermark thresholds from the
runner seed, one from 2-4 and one from 5-8, in seeded order, each with its own
fill depth. CHK-WATERMARK grades both on every seed. The golden is the documented
reset values + RW/W1C/RO field semantics
(seq_lib/sep_spi_host_csr_seq.py, taken from the generated spi_controller reg
block, which reggen derives from upstream spi_host.hjson).

Checks (each emits a positive CHK-X PASS line; assert fails the test on a bad DUT):
  CHK-RESET     : every control reg reads its documented reset value; STATUS
                  reads ACTIVE, TXFULL, RXFULL, TXQD, RXQD and CMDQD 0.
  CHK-SPI-STATUS-RESET: STATUS reads TXSTALL, RXSTALL, TXWM and RXWM at their
                  RDL reset value 0x0 (spi_controller.rdl, STATUS). READY,
                  TXEMPTY, RXEMPTY and BYTEORDER are logged only
                  (INFO-SPI-STATUS-RESET): the RDL gives reset 0x0, while the
                  field text (an empty FIFO, the unmodified IP with ByteOrder
                  1) gives 1; not graded; no open specification question.
  CHK-REG-RW    : each RW reg write->readback exact; bits outside the writable
                  mask (RO/reserved) read 0.
  CHK-INTR      : INTR_STATE.ERROR is an Event latch -- INTR_TEST sets it with
                  INTR_ENABLE clear (the enable gates only the outgoing line),
                  a write of 0 to INTR_TEST does not clear it, and W1C does.
                  INTR_STATE.SPI_EVENT is Status-type and a write of 1 to
                  INTR_TEST.SPI_EVENT sets it
                  (vendor/lowRISC/opentitan/overlay/regs/spi_controller/regs/
                  spi_controller.rdl:45 "Write 1 to force
                  !!INTR_STATE.spi_event to 1."). With EVENT_ENABLE = 0, a
                  write of 0 to INTR_TEST returns SPI_EVENT to 0 and drops the
                  line: SPI_EVENT is a "Level-sensitive status of the
                  conditions selected by EVENT_ENABLE ... not a latched error
                  event" (hw/sys/sep/doc/spi.adoc:85-87) and "follows the level
                  of the events selected by EVENT_ENABLE"
                  (doc/programmer/src/sep-programming.adoc:836-837).
                  INTR_ENABLE raises and drops sep_internal_interrupts[13]
                  (PIC source 14) for both sources.
  CHK-SPI-ALERT-TEST: with INTR_ENABLE = both bits, a write of 1 to
                  ALERT_TEST.fatal_fault leaves INTR_STATE 0 and
                  sep_internal_interrupts[13] 0 on every clk_i cycle of the
                  sample window, which opens when the write is issued
                  because the alert receiver acknowledges the pair before
                  the write response returns. The SPI line is the OR of the error and
                  SPI-event interrupts (hw/sys/sep/doc/spi.adoc, Interrupts),
                  and ALERT_TEST triggers an alert event, not an interrupt
                  (vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/
                  registers.md, ALERT_TEST). Controls: the ALERT_TEST write
                  gets a write response (CTRL-SPI-ALERT-RESP, else
                  CTRL-MISSING); the fatal_fault alert pair of the SPI host
                  (tap spi_alert_tx_probe_o) reads idle before the write and
                  fired inside the window (CTRL-SPI-ALERT-REACH, else
                  CTRL-MISSING); INTR_TEST.ERROR at the same enable raises the
                  line inside the same window. The response code is logged,
                  not graded (INFO-SPI-ALERT-RESP): no specification states
                  the response code of a legal register write. The other
                  vector bits of the same window are logged
                  (INFO-SPI-ALERT-TEST).
  CHK-SPI-BUS-ERR: on each read of a write-only register and each write to a
                  read-only register (the accesses of INFO-SPI-WO-RO-ACCESS), a
                  SLVERR response gives PERIPH_BUS_ERR_STATUS equal to the spi
                  bit alone, sep_ras_o.periph_bus_err[spi] 1 and PIC source 43
                  (sep_internal_interrupts bit 42) 1; an OKAY response gives all
                  three 0. A write of PERIPH_BUS_ERR_CLEAR.spi returns all three
                  to 0, and the baseline before the first access is 0
                  (hw/sys/sep/doc/spi.adoc, Register-Bus Faults). Control
                  (CTRL-SPI-BUS-ERR-RESP, else CTRL-MISSING): the accesses give at
                  least one OKAY and one SLVERR response.
  CHK-SPI-ALERT-BUS-ERR: the write of 1 to ALERT_TEST.fatal_fault sets
                  PERIPH_BUS_ERR_STATUS to the spi bit alone, sep_ras_o
                  periph_bus_err[spi] 1 and PIC source 43 1; a write of
                  PERIPH_BUS_ERR_CLEAR.spi returns all three to 0, and they
                  are still 0 after the INTR_TEST control window of
                  CHK-SPI-ALERT-TEST. The graded FCOV window is open from the
                  ALERT_TEST write to the end of the sample window and
                  samples ``sep_ras_cg.cp_ras_rise.periph_bus_err_spi``.
                  The controls are those of CHK-SPI-ALERT-TEST: the alert
                  pair reads idle before the write and fired inside the
                  window (CTRL-SPI-ALERT-REACH), and the write does not
                  answer SLVERR (CTRL-SPI-ALERT-NO-BRIDGE-ERR; a bridge
                  error also sets the bit, hw/sys/sep/doc/spi.adoc:98-100), so
                  the bit comes from the alert (spi.adoc:100-103). The
                  response code of the write is logged (INFO-SPI-ALERT-RESP).
  CHK-SPI-INTG-FAULT: the bench input ``spi_host_intg_inject_i`` forces the
                  command-integrity checker input of the SPI host register
                  block for one STATUS read. The fatal_fault alert is sent,
                  PERIPH_BUS_ERR_STATUS equals the spi bit alone, the RAS bit
                  and PIC source 43 are 1, and the alert is sent again after
                  each of three PERIPH_BUS_ERR_CLEAR.spi writes, each of which
                  reads the bit set again. At least one of the three rounds
                  shows the RAS bit fall. INTR_STATE reads 0 and the SPI line
                  (PIC source 14) stays 0 throughout. The fault stays latched
                  in the core, so this leg runs after all other legs.
                  Controls: the alert pair fires after the forced error
                  (CTRL-SPI-INTG-REACH, else CTRL-MISSING); one clear round
                  shows the bit fall (CTRL-SPI-INTG-CLEAR, else CTRL-MISSING).
                  The response code of the forced read is logged, not graded
                  (INFO-SPI-INTG-RESP): no specification states it.
  CHK-ERR-W1C   : each drivable ERROR_STATUS bit is set by its exact trigger and
                  W1C-clears -- UNDERFLOW (read empty RXDATA), CMDINVAL (COMMAND
                  SPEED=reserved), CSIDINVAL (CSID at the top of the field, out of
                  range for any NumCS, + COMMAND), OVERFLOW (fill until the DUT
                  reports STATUS.TXFULL with the core disabled, then one beat more),
                  CMDBUSY (queue until STATUS.READY drops, then one command more).
                  ACCESSINVAL is not claimed: the RDL defines it as a TXDATA write
                  with no bytes enabled, which neither this AXI master nor the
                  wrapper's bridge can present to the core.
  CHK-WATERMARK : STATUS.TXWM moves as the TX FIFO occupancy crosses TX_WATERMARK
                  (occupancy proven by STATUS.TXQD), for one threshold from
                  each half of the draw range.
  CHK-ENABLE    : SPIEN=0 with OUTPUT_EN=1 holds a queued TX command off (FIFO
                  not drained); setting SPIEN alone lets it execute (FIFO drains).
  CHK-NONVAC    : every walked reg reads back different from its observed pre-write
                  value, so no entry in the walk is a no-op against a tied-off decode.
  CHK-ZERO-STRB : a 64-bit beat that enables only the CONTROL half returns OKAY,
                  lands that write, and leaves ERROR_STATUS clear. The empty
                  STATUS half is the neighbour the 64-to-32 downsizer would
                  present as WSTRB==0; the wrapper acks that beat locally.

The checks above run first, with the graded FCOV window closed except around the
ALERT_TEST write of CHK-SPI-ALERT-TEST (open from the write to the end of its
sample window, for the ``periph_bus_err_spi`` bin of ``sep_ras_cg``; the leaf
drops the held SPI cells of that window) and at the
CONTROL write that sets the TX_WATERMARK of each CHK-WATERMARK pass: the sampler
holds that value and samples ``sep_spi_host_rand_cg.cp_tx_wm`` when the leaf
writes the same value to ``spi_tx_wm_pass`` after the CHK-WATERMARK PASS line.
Four legs follow
that grade only the cells the checks above do not grade, against
``vendor/lowRISC/opentitan/overlay/regs/spi_controller/regs/gen/adoc/spi_controller.adoc``,
``hw/sys/sep/doc/spi.adoc`` (Features), ``hw/sys/sep/doc/interrupts.adoc`` and
the OpenTitan SPI_HOST theory of operation
(``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/theory_of_operation.md``,
cited below as ``theory_of_operation.md``)
(PIC source 14 is ``sep_internal_interrupts_probe_o`` index 13). The legs start
from the SPI clean state with CONTROL SPIEN=1 OUTPUT_EN=1, CONFIGOPTS CLKDIV 1
and CSID 0, and read the pads through ``env/sep_spi_pad_sampler.py``.

  L1 CHK-SPI-EVENT  : INTR_STATE.SPI_EVENT equals the OR of the levels of the
                      sources that EVENT_ENABLE selects (TXEMPTY, TXWM, RXFULL,
                      RXWM in two passes over five FIFO states; the
                      TXEMPTY-only, RXFULL-only, IDLE and READY sequences), and
                      0 after the mask step. STATUS must show the levels the
                      stimulus names, and every EVENT_ENABLE write must read
                      back under the field mask, else CTRL-MISSING.
  L1 CHK-SPI-EVENT-SRC : five source steps each grade SPI_EVENT (the OR of
                      the STATUS levels of the selected sources), INTR_STATE.ERROR
                      0 and PIC source 14 before and after one level change:
                      RXWM falls (RXDATA reads below RX_WATERMARK=2) with
                      EVENT_ENABLE.RXWM 1 (after a write that selects RXWM and
                      TXEMPTY, both high) and with EVENT_ENABLE 0, READY
                      falls and rises with EVENT_ENABLE 0, and TXWM rises
                      (TX_WATERMARK above TXQD=1) with EVENT_ENABLE = TXWM
                      and with EVENT_ENABLE 0, TXEMPTY 0 in both. STATUS must
                      show the level change, else CTRL-MISSING.
  L1 CHK-SPI-LINE   : PIC source 14 equals (SPI_EVENT and INTR_ENABLE.SPI_EVENT)
                      or (ERROR and INTR_ENABLE.ERROR) at each state read, with
                      a twin sample at INTR_ENABLE=3 where INTR_STATE equals
                      the read at INTR_ENABLE=I, and on the 16-cell line
                      walk. The three walk cells INTR_ENABLE 0, 1 and 2 with
                      INTR_STATE none log CTRL-SPI-LINE and fail the leaf on
                      a mismatch; CHK-SPI-LINE grades the other 13 cells, the
                      ERROR state at INTR_ENABLE 0 (line 0) and 1 (line 1)
                      included.
  L2 CHK-SPI-ERR-KIND : each of the five error kinds sets ERROR_STATUS to its own
                      bit alone and sets INTR_STATE.ERROR, which survives the
                      ERROR_STATUS clear and clears on its own W1C.
  L2 CHK-SPI-CSID-RANGE : a COMMAND at a drawn CSID from 2 to 0xFFFFFFFE sets
                      ERROR_STATUS to CSIDINVAL alone; CSID=1 is logged only
                      (INFO-SPI-CSID1): at NumCS=1 the OpenTitan SPI_HOST theory
                      of operation says both "in this case the CSID value is
                      ignored" (theory_of_operation.md:205) and "Submitting a
                      command segment to an invalid CSID (one larger or equal
                      to NumCS) will trigger a ERROR_STATUS.CSIDINVAL event"
                      (theory_of_operation.md:597), so CSID=1 has no single
                      stated result.
  L2 CHK-SPI-ERR-MASK : accumulated kinds OR into ERROR_STATUS, a drawn W1C mask
                      clears only its bits and a write of 0 clears nothing. A
                      drawn configurable kind injected with its ERROR_ENABLE
                      bit clear (ERROR_ENABLE read back before the injection)
                      sets ERROR_STATUS to its own bit alone and leaves
                      INTR_STATE.ERROR at 0 (masked=1 line). Sources:
                      theory_of_operation.md:605 "Clearing the bit
                      corresponding bit in the ERROR_ENABLE register in the
                      suppresses interrupts for that class of error event";
                      theory_of_operation.md:606 "The ERROR_STATUS register
                      will continue to report all violations even if a
                      particular class of error event has been disabled.";
                      hw/sys/sep/doc/spi.adoc:80 "An enabled error event or an
                      INTR_TEST write sets it." Control: the bit and
                      INTR_STATE.ERROR read 0 before the injection, and the
                      same kind with ERROR_ENABLE set gives INTR_STATE.ERROR=1
                      (CHK-SPI-ERR-KIND), else CTRL-MISSING.
  L2 CHK-SPI-CMDBUSY0 : a COMMAND written while READY=0 and ACTIVE=0 (SPIEN=0)
                      sets ERROR_STATUS to CMDBUSY alone;
                      STATUS.CMDQD of the READY=0 exit read equals the
                      accepted COMMAND writes.
  L3 CHK-SPI-STRB   : an 8-byte write with strobe 0x0F, 0xF0 or 0xFF at the
                      pairs 0x00, 0x18, 0x28 and 0x30 returns OKAY, lands the
                      strobed half by its register type and keeps the other
                      half.
  L3 CHK-SPI-STRB-ACCESSINVAL : at every cell except the 0x30 pair and the
                      empty TXDATA half below, ERROR_STATUS.ACCESSINVAL reads 0
                      after the write. A half with no strobes is completed by
                      the bridge with no TL-UL request (hw/sys/sep/doc/spi.adoc:54-58),
                      and only a TXDATA write with no bytes enabled sets the
                      bit (spi_host.hjson ERROR_STATUS.ACCESSINVAL). Control:
                      ACCESSINVAL reads 0 before the write, else CTRL-MISSING.
  L3 CHK-SPI-STRB-EMPTY : the 8-byte write at the TXDATA pair (0x28) with strobe
                      0xF0 leaves the TXDATA half without strobes. The bridge
                      completes that half locally with OKAY and sends no
                      TL-UL request; forwarding it would set
                      ERROR_STATUS.ACCESSINVAL (hw/sys/sep/doc/spi.adoc:54-58;
                      ACCESSINVAL in hw/sys/sep/regs/gen/ipxact/sep.xml). With
                      ERROR_STATUS and INTR_STATE 0 before the write, the
                      ERROR_ENABLE half lands, TXQD stays 0, INTR_STATE reads
                      0 (no error event, hw/sys/sep/doc/spi.adoc:80; no event
                      source selected, hw/sys/sep/doc/spi.adoc:85-87) and
                      ERROR_STATUS.ACCESSINVAL reads 0.
                      No frontdoor stimulus sets ACCESSINVAL (its only cause
                      is the forwarded empty write), so CHK-SPI-STRB-EMPTY and
                      CHK-SPI-STRB-ACCESSINVAL show that the bit is not raised,
                      not that the core can raise it.
  L3 CHK-SPI-STRB-TX: the TXDATA half queues one word only when strobed.
  L3 CHK-SPI-STRB-CTRL : strobe 0xFF changes both halves of each pair.
  L4 CHK-SPI-SWRST  : SW_RST written at a drawn sck cycle of a Tx segment reads
                      back 1, empties both FIFOs and the core, keeps the
                      registers, and a clean command then runs.
  L4 CHK-SPI-SPIEN  : SPIEN=0 holds 1 to 3 queued commands (ACTIVE=0) off the pads
                      for 4*T clocks; SPIEN=1 runs them in order.
  L4 CHK-SPI-CMDINVAL-SPIEN1 : with SPIEN=1, a COMMAND with the reserved SPEED
                      sets ERROR_STATUS to CMDINVAL alone, and a legal Tx
                      COMMAND queued behind it, with its TXDATA word in the
                      FIFO, drives no sck edge in 4*T clocks before the write
                      of 1 to ERROR_STATUS.CMDINVAL. Sources:
                      theory_of_operation.md:596 "Specifying a command segment
                      with an invalid width (speed) ... will trigger a
                      ERROR_STATUS.CMDINVAL error event"; :601 "They will also
                      halt the IP until the corresponding bit is cleared".
                      Neither depends on SPIEN. T is the chip-select window of
                      a reference Dummy segment of the same sck count;
                      CHK-SPI-SPIEN, run just before on the same sampler,
                      grades the sck edge counts, so a dead sck tap fails
                      there.
                      Control (CTRL-SPI-CMDINVAL-SPIEN1, else CTRL-MISSING):
                      CONTROL reads SPIEN=1 and ERROR_STATUS reads 0 before
                      the reserved COMMAND. Control
                      (CTRL-SPI-CMDINVAL-QUEUED, else CTRL-MISSING): the
                      write of the Tx COMMAND raises STATUS.CMDQD by 1 and
                      STATUS.TXQD reads at least 1 after it, or the window
                      shows sck edges. Logged only
                      (INFO-SPI-CMDINVAL-SPIEN1): STATUS (CMDQD, ACTIVE, TXQD)
                      and the chip select windows while CMDINVAL halts the
                      IP. SW_RST then empties both queues before the write of
                      1, because the core assumes a valid speed and no text
                      states what a popped reserved command does.

Run mode: no_cpu with +skip_fuse_sense. The graded window carries this test's
code during the stimulus and checks of the four legs only. It is closed during
the checks above, the control cells, the logged-only injections and the
housekeeping steps (the SPI clean state, the SW_RST helper, the injection
restore and the register set-up of the L2 single kinds, the accumulation, CMDBUSY with ACTIVE low, every
strobe cell, SW_RST and SPIEN legs). The masked-kind injection opens it at the
access that raises the kind. The sampler holds every owner-410 sample taken
inside the window; the leaf releases the held samples (pass label
``spi_csr_irq_pass``, bit 0) after the last check of each instance has passed:
each L1 state read and source step, each line-walk cell, each single kind, the
accumulation, the write of 0, the masked kind, CMDBUSY with ACTIVE low, each
strobe cell and the SW_RST and SPIEN legs. Each release names the cell
families that the checks of its instance grade (the ``_FAM_*`` sets below);
the sampler drops the held cells of every other family, so a source change,
an SPI_EVENT change or a SPIEN cell inside an error, strobe or SW_RST instance
fills no cell. A cell that a read keys (a source level at STATUS, an SPI_EVENT
edge or an INTR_ENABLE x INTR_STATE cell at INTR_STATE, the masked kind, the
UNDERFLOW, CSID and empty-half cells at ERROR_STATUS, the SW_RST hold at
CONTROL) is held only at a read that the leaf marks as graded
(``spi_csr_irq_rd``): the STATUS and INTR_STATE reads of each state read (the
twin included) and source sample, the INTR_STATE read of each graded line-walk
cell, the ERROR_STATUS read that CHK-SPI-ERR-KIND and CHK-SPI-CSID-RANGE grade
after the own-bit poll, the INTR_STATE read of the masked kind, the ERROR_STATUS
read of CHK-SPI-STRB-EMPTY, the three CONTROL reads of CHK-SPI-SWRST, the
STATUS reads of the CMDBUSY fill loop and the STATUS read after the SPIEN=0
queue. The last of those STATUS reads before a release keys READY, ACTIVE and
the CMDQD class: CHK-SPI-CMDBUSY0 grades the READY=0 ACTIVE=0 exit read of the
fill loop (``SPI_CSR_IRQ_FAM_QF``: cp_ready_x_active and the CMDQD cell of
cp_depth_counter) and CHK-SPI-SPIEN grades the CMDQD of the read after the
queue (``SPI_CSR_IRQ_FAM_QD``: the CMDQD cell of cp_depth_counter). Set-up
polls, waits and logged reads carry no mark and hold nothing. A FAIL or
CTRL-MISSING line writes the drop bit (bit 1) and closes the window before the
leaf stops. RANDCFG and RAND-REP draws of the legs come from ``SepSeededRng``
and the run seed and are logged on the PLAN and DRAW lines.
CHK-SPI-ALERT-INTEG runs after the four legs: the bench forces the pair at the input
of the SPI host alert receiver to a drawn 2'b00 or 2'b11 for a drawn 1 to 4 clocks
(SPI host alert sender inject). The integrity fail sets PERIPH_BUS_ERR_STATUS.spi, the
RAS bit and PIC source 43, leaves INTR_STATE 0, and a PERIPH_BUS_ERR_CLEAR.spi write
returns all three to 0. CTRL-SPI-INTEG-TERM reads the alert latch 0 and the integrity
fail 1 on the first forced clock. CHK-SPI-INTG-FAULT runs last.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, NextTimeStep, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_fcov_gate import (
    SPI_CSR_IRQ_FAM_CBZ,
    SPI_CSR_IRQ_FAM_CF,
    SPI_CSR_IRQ_FAM_CV,
    SPI_CSR_IRQ_FAM_DOM,
    SPI_CSR_IRQ_FAM_EA,
    SPI_CSR_IRQ_FAM_IES,
    SPI_CSR_IRQ_FAM_IL,
    SPI_CSR_IRQ_FAM_IT,
    SPI_CSR_IRQ_FAM_MK,
    SPI_CSR_IRQ_FAM_OF,
    SPI_CSR_IRQ_FAM_QD,
    SPI_CSR_IRQ_FAM_QF,
    SPI_CSR_IRQ_FAM_RC,
    SPI_CSR_IRQ_FAM_SEC,
    SPI_CSR_IRQ_FAM_SW,
    SPI_CSR_IRQ_FAM_SZ,
    SPI_CSR_IRQ_FAM_TE,
    SPI_CSR_IRQ_FAM_UF,
    SPI_CSR_IRQ_FAM_ZS,
    SPI_CSR_IRQ_PASS_DROP,
    SPI_CSR_IRQ_PASS_RELEASE,
    close_graded_window,
    open_graded_window,
    set_open_value_leg_pass,
    set_spi_csr_irq_graded_read,
    set_spi_csr_irq_pass,
    set_spi_tx_wm_pass,
)
from env.sep_field_compare import field_compare
from env.sep_pair_inject import SepPairInject
from env.sep_ras_map import PERIPH_BUS_ERR_BLOCKS, check_tap_width, ras_bit
from env.sep_reg_meta import SEP_CPU_CTRL, SPI_CONTROLLER
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import agg_from_pic
from env.sep_spi_pad_sampler import SepSpiPadSampler
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_irq_aggregator_seq import IRQ_PERIPH_OR, PERIPH_CLEAR_ADDR, PERIPH_STATUS_ADDR
from seq_lib.sep_spi_host_csr_seq import (
    CMD_DIR_TX,
    CMD_SPEED_RESERVED,
    COMMAND,
    CONFIGOPTS,
    CONTROL,
    CSID,
    CTRL_OUTPUT_EN,
    CTRL_RESET,
    CTRL_RX_WM,
    CTRL_SPIEN,
    CTRL_SW_RST,
    CTRL_TX_WM_LSB,
    ERR_ACCESSINVAL,
    ERR_CMDBUSY,
    ERR_CMDINVAL,
    ERR_CSIDINVAL,
    ERR_OVERFLOW,
    ERR_STATUS_MASK,
    ERR_UNDERFLOW,
    ERROR_ENABLE,
    ERROR_STATUS,
    EVENT_ENABLE,
    INTR_ENABLE,
    INTR_ERROR,
    INTR_SPI_EVENT,
    INTR_STATE,
    INTR_STATE_MASK,
    INTR_TEST,
    RESET_VALUES,
    RXDATA,
    ST_ACTIVE,
    ST_CMDQD,
    ST_READY,
    ST_RXEMPTY,
    ST_RXFULL,
    ST_RXQD,
    ST_TXEMPTY,
    ST_TXFULL,
    ST_TXQD,
    ST_TXWM,
    STATUS,
    TXDATA,
    SepSpiHost,
    SepSpiHostCfg,
)
from seq_lib.sep_spi_host_ops import (
    DIR_DUMMY,
    DIR_RX,
    DIR_TX,
    EVT_IDLE,
    EVT_READY,
    EVT_RXFULL,
    EVT_RXWM,
    EVT_TXEMPTY,
    EVT_TXWM,
    SepSpiHostOps,
    SpiStatus,
    command_word,
    configopts_word,
)

# Bounded-wait budgets. Every one of these fails its own checker on expiry.
# CHK-ENABLE's negative window is not a constant: it is _NEG_WINDOW_MARGIN times
# the drain latency the enabled leg measures on this build, floored at
# _NEG_WINDOW_FLOOR so a 1-poll calibration cannot shrink it to a window a merely
# slow device would survive.
_DRAIN_POLLS = 200
_ENABLED_POLLS = 2000
_NEG_WINDOW_MARGIN = 4
_NEG_WINDOW_FLOOR = 32
# Runaway guards for the two error triggers that fill until the DUT reports its
# own boundary (STATUS.TXFULL / STATUS.READY). They are loop bounds, not expected
# depths: reaching either fails the checker rather than passing it.
_FILL_LIMIT = 512
_CMD_LIMIT = 64
_SPI_AGG = agg_from_pic("SPI IRQ")
# clk_i cycles sampled from the issue of the ALERT_TEST write; the INTR_TEST
# control must raise the SPI line inside the same window.
_ALERT_WIN = 64
# The SPI bit of PERIPH_BUS_ERR_STATUS / _CLEAR, of sep_ras_o.periph_bus_err and
# of the peripheral register-bridge fault PIC source (hw/sys/sep/doc/spi.adoc,
# Register-Bus Faults).
_PBE_SPI = PERIPH_BUS_ERR_BLOCKS.index("spi")
_PBE_SPI_MASK = SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_STATUS", "spi")
_PBE_SPI_CLR = SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_CLEAR", "spi")
_RESP_OKAY = 0
_RESP_SLVERR = 2
# Clear rounds of the integrity-fault leg. Each round must show the bit set
# again after the clear; at least one must also show it fall.
_INTG_ROUNDS = 3
# spi_alert_tx_probe_o is the differential pair {alert_p, alert_n}. The leaf
# takes the idle levels from the tap before the ALERT_TEST write (they must be
# complementary) and counts an alert as a flip of both wires from idle.
_ALERT_PAIR = 0b11
# Alert integrity leg: the receiver pair idles at {alert_p, alert_n} = 2'b01; the leg
# forces a drawn 2'b00 or 2'b11 for a drawn 1 to 4 clocks from its own salted stream.
_INTEG_SALT = 0x5350_4947
_INTEG_WIDTH = (1, 4)
_INTEG_PAIR_IDLE = 0b01
# spi_alert_rx_terms_o = {alert_err_q, alert_o, integ_fail_o}: the first forced clock
# reads the latch 0 and the integrity fail 1; the latch holds 1 from the next clock.
_INTEG_TERM_FIRST = 0b001
_INTEG_TERM_HELD = 0b101
# Negative controls of the alert integrity leg (scratch runs only, never in a
# testlist): legal = value 2'b01, noclear = no PERIPH_BUS_ERR_CLEAR.spi write after
# the inject, latched = an ALERT_TEST write and no PERIPH_BUS_ERR_CLEAR.spi write
# before the inject, so the alert latch reads 1, off = no inject.
_NEG_SPI_INTEG = "sep_neg_spi_integ"

# ---- Legs L1 to L4 -----------------------------------------------------------
TEST = "sep_spi_ot_host_csr_irq_rand_test"
# Cell families each release samples: the families that the checks of that
# instance grade. The release drops the held cells of every other family.
# State reads and source steps: CHK-SPI-EVENT / CHK-SPI-EVENT-SRC grade
# SPI_EVENT against the source levels and CHK-SPI-LINE grades PIC source 14.
_FAM_EVENT = SPI_CSR_IRQ_FAM_SEC | SPI_CSR_IRQ_FAM_EA | SPI_CSR_IRQ_FAM_IES
# Line walk: CHK-SPI-LINE grades INTR_STATE (both bits) and PIC source 14.
_FAM_WALK = _FAM_EVENT | SPI_CSR_IRQ_FAM_IT
# Error kinds: CHK-SPI-ERR-KIND, CHK-SPI-CSID-RANGE, CHK-SPI-ERR-MASK and
# CHK-SPI-CMDBUSY0 grade ERROR_STATUS and INTR_STATE.ERROR.
_FAM_ERR = (
    SPI_CSR_IRQ_FAM_CF
    | SPI_CSR_IRQ_FAM_RC
    | SPI_CSR_IRQ_FAM_IL
    | SPI_CSR_IRQ_FAM_MK
    | SPI_CSR_IRQ_FAM_UF
    | SPI_CSR_IRQ_FAM_OF
    | SPI_CSR_IRQ_FAM_CV
    | SPI_CSR_IRQ_FAM_CBZ
)
# Strobe cells: CHK-SPI-STRB and CHK-SPI-STRB-EMPTY grade the halves,
# ERROR_STATUS of the 0x30 pair and ACCESSINVAL of the empty TXDATA half.
_FAM_STRB = SPI_CSR_IRQ_FAM_ZS | SPI_CSR_IRQ_FAM_TE | SPI_CSR_IRQ_FAM_CF
# SW_RST leg: CHK-SPI-SWRST grades SW_RST, the FIFOs and the registers.
_FAM_SWRST = SPI_CSR_IRQ_FAM_SW | SPI_CSR_IRQ_FAM_DOM
# SPIEN leg: CHK-SPI-SPIEN grades the hold and the run on the pads, and the
# CMDQD of the STATUS read after the queued commands.
_FAM_SPIEN = SPI_CSR_IRQ_FAM_SZ | SPI_CSR_IRQ_FAM_QD
_R = SPI_CONTROLLER
ALERT_TEST = _R.addr("ALERT_TEST")
# Write-only registers read, and read-only registers written, by _info_wo_ro.
_WO_READS = (
    ("COMMAND", COMMAND),
    ("TXDATA", TXDATA),
    ("INTR_TEST", INTR_TEST),
    ("ALERT_TEST", ALERT_TEST),
)
_RO_WRITES = (("STATUS", STATUS), ("RXDATA", RXDATA))
_WO_RO_SALT = 0x574F_524F
# Draws of the SPIEN=1 CMDINVAL leg: the Tx word and its byte count.
_CMDINVAL_SALT = 0x4349_4E31
_LEG_CHECKS = (
    "CHK-SPI-EVENT",
    "CHK-SPI-EVENT-SRC",
    "CHK-SPI-LINE",
    "CHK-SPI-ERR-KIND",
    "CHK-SPI-CSID-RANGE",
    "CHK-SPI-ERR-MASK",
    "CHK-SPI-CMDBUSY0",
    "CHK-SPI-STRB",
    "CHK-SPI-STRB-EMPTY",
    "CHK-SPI-STRB-TX",
    "CHK-SPI-STRB-CTRL",
    "CHK-SPI-STRB-ACCESSINVAL",
    "CHK-SPI-SWRST",
    "CHK-SPI-SPIEN",
    "CHK-SPI-CMDINVAL-SPIEN1",
)
_OPEN_CHECKS = 11
# Separates the leg stream from the SepSpiHostCfg stream of the same seed.
_LEG_SALT = 0x5350_4931
_CTRL_BASE = CTRL_RESET | CTRL_SPIEN | CTRL_OUTPUT_EN
_CTRL_TX_WM_LSB = _R.field_lsb("CONTROL", "tx_watermark")
_CTRL_RX_WM_LSB = _R.field_lsb("CONTROL", "rx_watermark")
_CTRL_RX_WM_RESET = (CTRL_RESET & _R.field_mask("CONTROL", "rx_watermark")) >> _CTRL_RX_WM_LSB
_ERR_EN_ALL = _R.reset32("ERROR_ENABLE")
_EV_EN_MASK = _R.mask32("EVENT_ENABLE")
_ST_TXQD_LSB = _R.field_lsb("STATUS", "txqd")


def _txqd(st: int) -> int:
    """STATUS.TXQD as a word count."""
    return (st & ST_TXQD) >> _ST_TXQD_LSB


_CFG_BASE = configopts_word(clkdiv=1)
_SPEED_RESERVED = 3
_CMD_DUMMY = command_word(0, direction=DIR_DUMMY)

# Event sources: EVENT_ENABLE bit and the STATUS level (spi_controller.adoc).
_EVT = {
    "TXEMPTY": EVT_TXEMPTY,
    "TXWM": EVT_TXWM,
    "RXFULL": EVT_RXFULL,
    "RXWM": EVT_RXWM,
    "IDLE": EVT_IDLE,
    "READY": EVT_READY,
}
_LEVEL = {
    "TXEMPTY": lambda s: s.txempty,
    "TXWM": lambda s: s.txwm,
    "RXFULL": lambda s: s.rxfull,
    "RXWM": lambda s: s.rxwm,
    "IDLE": lambda s: 1 - s.active,
    "READY": lambda s: s.ready,
}
_FIFO_SRCS = ("TXEMPTY", "TXWM", "RXFULL", "RXWM")
_EV_FIFO_ALL = EVT_TXEMPTY | EVT_TXWM | EVT_RXFULL | EVT_RXWM
# L1 FIFO states: TX_WATERMARK, RX_WATERMARK, TX words, Rx segment bytes and the
# levels of TXEMPTY, TXWM, RXFULL and RXWM that STATUS must show.
_L1_STATES = {
    "F": (1, 2, 2, 0, (0, 0, 0, 0)),
    "T1": (0, 2, 0, 0, (1, 0, 0, 0)),
    "T2": (2, 2, 1, 0, (0, 1, 0, 0)),
    "T3": (0, 2, 1, 12, (0, 0, 0, 1)),
    "T4": (2, 2, 0, 0, (1, 1, 0, 0)),
}
_RXFULL_SEG_BYTES = 1032
# The line walk: (state, stimulus, SPI_EVENT, ERROR). "none" ends the walk again.
_WALK = (("none", 0, 0), ("error", 0, 1), ("both", 1, 1), ("event", 1, 0), ("none", 0, 0))

# Error kinds: own ERROR_STATUS bit (spi_controller.adoc, ERROR_STATUS).
_KIND_BIT = {
    "CSIDINVAL": ERR_CSIDINVAL,
    "CMDINVAL": ERR_CMDINVAL,
    "UNDERFLOW": ERR_UNDERFLOW,
    "OVERFLOW": ERR_OVERFLOW,
    "CMDBUSY": ERR_CMDBUSY,
}
_CMD_KINDS = ("CSIDINVAL", "CMDINVAL", "CMDBUSY")

# L3 pairs: offset -> (low register, high register). Each entry: (name, address,
# compare mask, write-one-to-clear).
_SPI_BASE = INTR_STATE
_STRB_PAIRS = {
    INTR_STATE - _SPI_BASE: (
        ("INTR_STATE", INTR_STATE, INTR_ERROR, True),
        ("INTR_ENABLE", INTR_ENABLE, _R.mask32("INTR_ENABLE"), False),
    ),
    CONFIGOPTS - _SPI_BASE: (
        ("CONFIGOPTS", CONFIGOPTS, _R.mask32("CONFIGOPTS"), False),
        ("CSID", CSID, _R.mask32("CSID"), False),
    ),
    TXDATA - _SPI_BASE: (
        ("TXDATA", TXDATA, 0, False),
        ("ERROR_ENABLE", ERROR_ENABLE, _R.mask32("ERROR_ENABLE"), False),
    ),
    ERROR_STATUS - _SPI_BASE: (
        ("ERROR_STATUS", ERROR_STATUS, ERR_STATUS_MASK, True),
        ("EVENT_ENABLE", EVENT_ENABLE, _R.mask32("EVENT_ENABLE"), False),
    ),
}
_OFF_INTR = INTR_STATE - _SPI_BASE
_OFF_TXDATA = TXDATA - _SPI_BASE
_OFF_ERR_STATUS = ERROR_STATUS - _SPI_BASE
_STROBES = (0x0F, 0xF0, 0xFF)
# The strobe that leaves the low (TXDATA) half of the 0x28 pair without strobes.
_STRB_HIGH_ONLY = 0xF0
_IE_EVENT = _R.field_mask("INTR_ENABLE", "spi_event")
_IE_ERROR = _R.field_mask("INTR_ENABLE", "error")

# L4 Tx segment of the SW_RST point, in 32-bit words (8 sck cycles per byte).
_SWRST_SEG_WORDS = 4

# Bounds: STATUS or register reads, accepted COMMAND writes and clk_i cycles.
_POLL_READS = 64
_READY_ACCEPT_LIMIT = 16
_SEG_BOUND_CLKS = 400_000
_RX_DRAIN_READS = 4_000


@pyuvm.test()
class sep_spi_ot_host_csr_irq_rand_test(sep_base_test):
    """Each control-plane CHK (CSR, IRQ, error, watermark, enable) holds on the OT SPI host."""

    required_evidence = (
        "CHK-RESET",
        "CHK-SPI-STATUS-RESET",
        "CHK-REG-RW",
        "CHK-NONVAC",
        "CHK-ZERO-STRB",
        "CHK-INTR",
        "CHK-SPI-ALERT-TEST",
        "CHK-SPI-BUS-ERR",
        "CHK-SPI-ALERT-BUS-ERR",
        "CHK-SPI-INTG-FAULT",
        "CHK-SPI-ALERT-INTEG",
        "CHK-ERR-W1C",
        "CHK-WATERMARK",
        "CHK-ENABLE",
        *_LEG_CHECKS,
    )

    async def run_scenario(self) -> None:
        self.scfg = SepSpiHostCfg(self.random_seed())
        self.spi = SepSpiHost(self)
        self.logger.info("INFO-SPI-HOST-CFG: %s", self.scfg.summary())

        await self.bring_up_no_cpu()
        close_graded_window(self.logger)

        await self._chk_reset()
        await self._chk_reg_rw()
        await self._info_wo_ro()
        await self._chk_alert_test()
        await self._chk_zero_strb()
        await self._chk_intr()
        await self._chk_err_w1c()
        for half, wm, fill in self.scfg.tx_wm_reps:
            await self._chk_watermark(half, wm, fill)
        await self._chk_enable()
        await self._extension_legs()
        await self._chk_alert_integ()
        await self._chk_intg_fault()

    # ---- helpers ----------------------------------------------------------
    async def _sw_rst_pulse(self) -> None:
        """Hold the core soft-reset until both FIFOs drain, then release it.

        CONTROL.SW_RST is a level, and the RDL documents that SW_RST drains the
        CDC FIFOs rather than resetting them and that software must confirm both
        are empty before releasing the IP. Releasing early would make the
        occupancy assertions in the watermark and CMDBUSY facets read a depth
        this test did not create, and never releasing would leave the core held
        in reset for every facet below, so both edges are explicit here.
        """
        await self.spi.wr(CONTROL, CTRL_RESET | CTRL_SW_RST)
        drained = False
        for _ in range(_DRAIN_POLLS):
            st = await self.spi.rd(STATUS)
            if (st & ST_TXEMPTY) and (st & ST_RXEMPTY) and (st & (ST_TXQD | ST_RXQD)) == 0:
                drained = True
                break
        await self.spi.wr(CONTROL, CTRL_RESET)
        if not drained:
            raise AssertionError(
                f"SW_RST held but the FIFOs did not drain in {_DRAIN_POLLS} polls "
                f"(STATUS=0x{st:08x})"
            )

    async def _clear_error_status(self) -> None:
        await self.spi.wr(ERROR_STATUS, ERR_STATUS_MASK)  # W1C every defined bit

    # ---- CHK-RESET --------------------------------------------------------
    async def _chk_reset(self) -> None:
        for name, (addr, exp) in RESET_VALUES.items():
            got = await self.spi.rd(addr)
            assert got == exp, f"CHK-RESET FAIL {name}@0x{addr:08x} 0x{got:08x} != 0x{exp:08x}"
        st = await self.spi.rd(STATUS)
        assert not (st & ST_ACTIVE), f"CHK-RESET FAIL STATUS.ACTIVE set: 0x{st:08x}"
        assert not (st & ST_TXFULL), f"CHK-RESET FAIL STATUS.TXFULL set: 0x{st:08x}"
        assert not (st & ST_RXFULL), f"CHK-RESET FAIL STATUS.RXFULL set: 0x{st:08x}"
        assert not (st & (ST_TXQD | ST_RXQD | ST_CMDQD)), (
            f"CHK-RESET FAIL STATUS queue depths nonzero: 0x{st:08x}"
        )
        self.logger.info(
            "CHK-RESET PASS: %d control regs at documented reset + STATUS idle (0x%08x)",
            len(RESET_VALUES),
            st,
        )

        def field(f: str) -> int:
            return (st & _R.field_mask("STATUS", f)) >> _R.field_lsb("STATUS", f)

        graded = {f: field(f) for f in ("txstall", "rxstall", "txwm", "rxwm")}
        text = " ".join(f"{f}={v}" for f, v in graded.items())
        assert not any(graded.values()), (
            f"CHK-SPI-STATUS-RESET FAIL: status=0x{st:08x} {text} expect 0 (RDL reset)"
        )
        self.logger.info("CHK-SPI-STATUS-RESET PASS: status=0x%08x %s expect=0", st, text)
        self.logger.info(
            "INFO-SPI-STATUS-RESET status=0x%08x ready=%d txempty=%d rxempty=%d byteorder=%d",
            st,
            *(field(f) for f in ("ready", "txempty", "rxempty", "byteorder")),
        )

    # ---- PERIPH_BUS_ERR_STATUS.spi ---------------------------------------
    async def _pbe(self) -> tuple[int, int, int]:
        """(PERIPH_BUS_ERR_STATUS, sep_ras_o.periph_bus_err[spi], PIC source 43 level)."""
        status = await self.spi.rd(PERIPH_STATUS_ADDR)
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        bit = ras_bit("periph_bus_err", _PBE_SPI)
        ras = (self.rd_known(cocotb.top.sep_ras_probe_o, mask=1 << bit) >> bit) & 1
        vec = cocotb.top.sep_internal_interrupts_probe_o
        line = (self.rd_known(vec, mask=1 << IRQ_PERIPH_OR) >> IRQ_PERIPH_OR) & 1
        await NextTimeStep()
        return status, ras, line

    async def _pbe_clear(self) -> None:
        await self.spi.wr(PERIPH_CLEAR_ADDR, _PBE_SPI_CLR)

    @staticmethod
    def _pbe_text(tag: str, got: tuple[int, int, int]) -> str:
        return f"{tag}=(status=0x{got[0]:x},ras={got[1]},src43={got[2]})"

    # ---- INFO-SPI-WO-RO-ACCESS + CHK-SPI-BUS-ERR -------------------------
    async def _info_wo_ro(self) -> None:
        """Log the response and data of a read of each write-only register and of a
        write to each read-only register, with ERROR_STATUS after each write.

        CHK-SPI-BUS-ERR grades the bridge fault path of PERIPH_BUS_ERR_STATUS.spi
        on the same accesses (hw/sys/sep/doc/spi.adoc, Register-Bus Faults): an
        access that completes with SLVERR sets the SPI bit alone, the RAS bit and
        PIC source 43; an access that completes with OKAY leaves all three 0; a
        write of PERIPH_BUS_ERR_CLEAR.spi returns all three to 0.
        """
        check_tap_width(cocotb.top.sep_ras_probe_o)
        rng = SepSeededRng(self.random_seed() ^ _WO_RO_SALT)
        seed = self.random_seed()
        clean = (0, 0, 0)
        await self._pbe_clear()
        base = await self._pbe()
        steps = [self._pbe_text("base", base)]
        ok = base == clean
        resps: list[int] = []

        async def grade(name: str, resp: int) -> None:
            nonlocal ok
            resps.append(resp)
            got = await self._pbe()
            bit = int(resp == _RESP_SLVERR)
            exp = (_PBE_SPI_MASK if bit else 0, bit, bit)
            steps.append(f"{name}:resp={resp}:{self._pbe_text('got', got)}")
            ok = ok and resp in (_RESP_OKAY, _RESP_SLVERR) and got == exp
            if bit:
                await self._pbe_clear()
                clr = await self._pbe()
                steps.append(self._pbe_text("clr", clr))
                ok = ok and clr == clean

        for name, addr in _WO_READS:
            seq = SepAxiAccessSeq(
                f"spi_wo_rd_0x{addr:08x}",
                op=SepAxiOp.READ,
                addr=addr,
                length=4,
                allow_ungraded_read_resp=True,
            )
            await self.start_seq(seq)
            self.logger.info(
                "INFO-SPI-WO-RO-ACCESS reg=%s dir=R resp=%d data=0x%08x err_status=-",
                name,
                seq.resp_code,
                seq.rdata & 0xFFFF_FFFF,
            )
            await grade(f"{name}/R", seq.resp_code)
        for name, addr in _RO_WRITES:
            word = rng.getrandbits(32)
            seq = SepAxiAccessSeq(
                f"spi_ro_wr_0x{addr:08x}",
                op=SepAxiOp.WRITE,
                addr=addr,
                wdata=word,
                length=4,
                allow_unverified_write_resp=True,
            )
            await self.start_seq(seq)
            es = await self.spi.rd(ERROR_STATUS)
            self.logger.info(
                "INFO-SPI-WO-RO-ACCESS reg=%s dir=W resp=%d data=0x%08x err_status=0x%08x",
                name,
                seq.resp_code,
                word,
                es,
            )
            await grade(f"{name}/W", seq.resp_code)
        await self._clear_error_status()
        text = f"seed={seed} " + " ".join(steps)
        if _RESP_SLVERR not in resps or _RESP_OKAY not in resps:
            msg = f"CTRL-MISSING SPI-BUS-ERR-RESP {text}: need one OKAY and one SLVERR access"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-SPI-BUS-ERR-RESP seed=%d okay=%d slverr=%d",
            seed,
            resps.count(_RESP_OKAY),
            resps.count(_RESP_SLVERR),
        )
        assert ok, f"CHK-SPI-BUS-ERR FAIL: {text}"
        self.logger.info("CHK-SPI-BUS-ERR PASS: %s", text)

    # ---- CHK-REG-RW (+ CHK-NONVAC) ---------------------------------------
    async def _chk_reg_rw(self) -> None:
        for name, addr, wmask, impl_mask, val in self.scfg.rw_regs:
            # The baseline for CHK-NONVAC is the observed pre-write value, not the
            # reset table: the readback below is already asserted equal to the
            # written value, so a reset-table compare would grade the stimulus.
            pre = await self.spi.rd(addr)
            # Guarantee the write is observable. If the seeded value happens to
            # equal what the register already holds, flip its lowest writable bit,
            # so CHK-NONVAC grades the DUT for EVERY register on EVERY seed.
            target = val if val != pre else val ^ (wmask & -wmask)
            await self.spi.wr(addr, target)
            rb = await self.spi.rd(addr)
            assert rb == target, (
                f"CHK-REG-RW FAIL {name}@0x{addr:08x} readback 0x{rb:08x} "
                f"!= written 0x{target:08x} (wmask 0x{wmask:08x})"
            )
            assert rb != pre, (
                f"CHK-NONVAC FAIL {name}@0x{addr:08x} readback 0x{rb:08x} equals the "
                f"observed pre-write value -- the write changed nothing observable"
            )
            # Drive the bits the generated block does not implement and require
            # them to read back zero. The probe pattern is built from impl_mask,
            # not from wmask: CONTROL's SW_RST is implemented but outside the walk,
            # since driving it here would soft-reset the core mid-walk.
            probe = ~impl_mask & 0xFFFF_FFFF
            if probe:
                await self.spi.wr(addr, target | probe)
                rb2 = await self.spi.rd(addr)
                assert (rb2 & probe) == 0, (
                    f"CHK-REG-RW FAIL {name} unimplemented bits hold storage: 0x{rb2 & probe:08x}"
                )
                assert (rb2 & wmask) == target, (
                    f"CHK-REG-RW FAIL {name} writable bits disturbed by an "
                    f"unimplemented-bit write: 0x{rb2 & wmask:08x} != 0x{target:08x}"
                )
        self.logger.info(
            "CHK-REG-RW PASS: %d RW regs write->readback exact; unimplemented bits "
            "hold no storage and do not disturb the writable ones",
            len(self.scfg.rw_regs),
        )
        self.logger.info(
            "CHK-NONVAC PASS: all %d walked regs differ from their observed pre-write value",
            len(self.scfg.rw_regs),
        )
        # Restore every walked reg to its reset value for the later facets.
        for name, addr, _, _, _ in self.scfg.rw_regs:
            await self.spi.wr(addr, RESET_VALUES[name][1])

    # ---- CHK-ZERO-STRB ----------------------------------------------------
    async def _chk_zero_strb(self) -> None:
        # CONTROL sits at an 8-byte-aligned address; STATUS is the next word.
        # A 64-bit beat (AxSIZE=3) that carries only four payload bytes enables
        # the CONTROL half. The 64-to-32 downsizer then presents the STATUS
        # half with WSTRB==0. Without the wrapper ack that beat returns SLVERR
        # from the upstream register file.
        await self._clear_error_status()
        pre_ctrl = await self.spi.rd(CONTROL)
        written = CTRL_RESET | CTRL_OUTPUT_EN
        if written == pre_ctrl:
            written = CTRL_RESET
        await self.spi.wr(CONTROL, written, length=4, size=3)
        got = await self.spi.rd(CONTROL)
        assert got == written, (
            f"CHK-ZERO-STRB FAIL: CONTROL readback 0x{got:08x} != written 0x{written:08x} "
            f"-- the enabled half of the 64-bit beat did not land"
        )
        es = await self.spi.rd(ERROR_STATUS)
        assert es == 0, (
            f"CHK-ZERO-STRB FAIL: ERROR_STATUS 0x{es:08x} after the 64-bit beat "
            f"(ACCESSINVAL 0x{ERR_ACCESSINVAL:x} must stay clear)"
        )
        await self.spi.wr(CONTROL, CTRL_RESET)
        self.logger.info(
            "CHK-ZERO-STRB PASS: 64-bit CONTROL write with a 4-byte payload "
            "returned OKAY, landed 0x%08x, ERROR_STATUS stayed 0",
            written,
        )

    # ---- CHK-INTR ---------------------------------------------------------
    async def _chk_intr(self) -> None:
        # Graded against the upstream OpenTitan interrupt contract the SEP
        # inherits with the block. The two sources are deliberately different
        # types, so each gets the check its type states:
        #
        #   ERROR is Event-type. INTR_TEST.ERROR sets the INTR_STATE.ERROR
        #   latch; a write of 0 to INTR_TEST does not clear it and only a write
        #   of 1 back to INTR_STATE does. INTR_ENABLE gates the outgoing
        #   interrupt line, never the state bit, so the whole leg runs with the
        #   enable clear and the latch is still required to set.
        #
        #   SPI_EVENT is Status-type. INTR_STATE.SPI_EVENT is read-only, a
        #   write of 1 to INTR_TEST.SPI_EVENT forces it to 1, and with
        #   EVENT_ENABLE = 0 it follows the selected event level back to 0 once
        #   INTR_TEST is written back to 0 (spi.adoc:85-87,
        #   sep-programming.adoc:836-837).
        #
        # The wrapper ORs the two core lines onto one SEP interrupt. That OR
        # is sampled on sep_internal_interrupts[13].
        #
        # EVENT_ENABLE and ERROR_STATUS are clean here, so INTR_TEST is the only
        # source either bit can have.
        await self._clear_error_status()
        await self.spi.wr(INTR_TEST, 0)
        await self.spi.wr(INTR_ENABLE, 0)
        await self.spi.wr(INTR_STATE, INTR_STATE_MASK)  # W1C the event latch
        st = await self.spi.rd(INTR_STATE)
        assert st == 0, f"CHK-INTR FAIL baseline: INTR_STATE 0x{st:08x} with every source clear"
        await self.poll_internal_irq(_SPI_AGG, 0)

        # ERROR: Event latch, set with the enable clear, cleared only by W1C.
        await self.spi.wr(INTR_TEST, INTR_ERROR)
        st = await self.spi.rd(INTR_STATE)
        assert st & INTR_ERROR, (
            f"CHK-INTR FAIL ERROR: INTR_TEST did not set the state latch while "
            f"INTR_ENABLE is clear -- the enable gates the line, not the state "
            f"(0x{st:08x})"
        )
        await self.poll_internal_irq(_SPI_AGG, 0)
        await self.spi.wr(INTR_TEST, 0)
        # Control: the write of 0 landed (a non-OKAY write response raises in
        # spi.wr), so the latch read below grades a write the DUT took.
        self.logger.info(
            "CTRL-ZERO-WR LOG seed=%d reg=INTR_TEST data=0x0 bresp=OKAY", self.random_seed()
        )
        st = await self.spi.rd(INTR_STATE)
        assert st & INTR_ERROR, (
            f"CHK-INTR FAIL ERROR: the state latch followed INTR_TEST down instead of "
            f"holding until W1C (0x{st:08x})"
        )
        await self.spi.wr(INTR_ENABLE, INTR_ERROR)
        await self.poll_internal_irq(_SPI_AGG, 1)
        await self.spi.wr(INTR_STATE, INTR_ERROR)
        st = await self.spi.rd(INTR_STATE)
        assert not (st & INTR_ERROR), (
            f"CHK-INTR FAIL ERROR: W1C did not clear the latch (0x{st:08x})"
        )
        await self.poll_internal_irq(_SPI_AGG, 0)
        await self.spi.wr(INTR_ENABLE, 0)

        # SPI_EVENT: Status-type, read-only, follows the INTR_TEST force level.
        await self.spi.wr(INTR_TEST, INTR_SPI_EVENT)
        st = await self.spi.rd(INTR_STATE)
        assert st & INTR_SPI_EVENT, (
            f"CHK-INTR FAIL SPI_EVENT: INTR_TEST did not force the status bit (0x{st:08x})"
        )
        await self.poll_internal_irq(_SPI_AGG, 0)
        await self.spi.wr(INTR_ENABLE, INTR_SPI_EVENT)
        await self.poll_internal_irq(_SPI_AGG, 1)
        await self.spi.wr(INTR_TEST, 0)
        st = await self.spi.rd(INTR_STATE)
        assert not (st & INTR_SPI_EVENT), (
            f"CHK-INTR FAIL SPI_EVENT: releasing INTR_TEST left the status bit set "
            f"(0x{st:08x}) -- with EVENT_ENABLE = 0 the status follows the event level"
        )
        await self.poll_internal_irq(_SPI_AGG, 0)
        await self.spi.wr(INTR_ENABLE, 0)
        self.logger.info(
            "CHK-INTR PASS: INTR_STATE.ERROR latches on INTR_TEST with INTR_ENABLE "
            "clear and aggregator [%d] held off, holds across an INTR_TEST release, "
            "raises the aggregator only after INTR_ENABLE, and clears both on W1C; "
            "INTR_TEST forces INTR_STATE.SPI_EVENT to 1 and its release returns it to 0 "
            "with EVENT_ENABLE = 0, and INTR_ENABLE gates its aggregator line on and off",
            _SPI_AGG,
        )

    async def _line_window(self) -> tuple[int, int, int, int]:
        """(high cycles of the SPI line, first high cycle or -1, OR of the known
        changed bits of the whole vector, first cycle at which the SPI host alert
        tap reads the fired pair or -1) over _ALERT_WIN clk_i cycles."""
        sig = cocotb.top.sep_internal_interrupts_probe_o
        tap = cocotb.top.spi_alert_tx_probe_o
        high, first, base, diff, alert = 0, -1, None, 0, -1
        for i in range(_ALERT_WIN):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            bit = (self.rd_known(sig, mask=1 << _SPI_AGG) >> _SPI_AGG) & 1
            high += bit
            if bit and first < 0:
                first = i
            v = sig.value
            if v.is_resolvable:
                base = int(v) if base is None else base
                diff |= int(v) ^ base
            if alert < 0 and self.rd_known(tap) == self._alert_fired:
                alert = i
        await NextTimeStep()
        return high, first, diff, alert

    async def _drop_held(self) -> None:
        """Drop the owner-410 cells held while the window was open outside a leg."""
        await RisingEdge(cocotb.top.clk_i)
        set_spi_csr_irq_pass(SPI_CSR_IRQ_PASS_DROP, self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_spi_csr_irq_pass(0, self.logger)

    async def _fault_trace(self, stop: list) -> dict[str, int]:
        """Count, on each clk_i edge until ``stop`` is non-empty: falls and rises of
        sep_ras_o.periph_bus_err[spi], fatal_fault alerts the SPI host sends, and
        cycles with the SPI interrupt line high."""
        dut = cocotb.top
        bit = ras_bit("periph_bus_err", _PBE_SPI)
        out = {"fall": 0, "rise": 0, "alert": 0, "line": 0}
        prev, prev_tap = None, self._alert_idle
        while not stop:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            v = (self.rd_known(dut.sep_ras_probe_o, mask=1 << bit) >> bit) & 1
            if prev is not None:
                out["fall"] += int(prev == 1 and v == 0)
                out["rise"] += int(prev == 0 and v == 1)
            prev = v
            tap = self.rd_known(dut.spi_alert_tx_probe_o)
            fired = self._alert_fired
            out["alert"] += int(tap == fired and prev_tap != fired)
            prev_tap = tap
            vec = dut.sep_internal_interrupts_probe_o
            out["line"] += (self.rd_known(vec, mask=1 << _SPI_AGG) >> _SPI_AGG) & 1
        await NextTimeStep()
        return out

    async def _traced(self, action) -> dict[str, int]:
        """Run ``action`` and _ALERT_WIN clk_i cycles after it under _fault_trace."""
        stop: list = []
        trace = cocotb.start_soon(self._fault_trace(stop))
        await action()
        await ClockCycles(cocotb.top.clk_i, _ALERT_WIN)
        stop.append(True)
        return await trace

    async def _chk_intg_fault(self) -> None:
        """CHK-SPI-INTG-FAULT: a TL-UL command-integrity error on the SPI host
        register bus raises the fatal_fault alert, which sets
        PERIPH_BUS_ERR_STATUS.spi, the RAS bit and PIC source 43, repeats until
        reset so the bit sets again after each clear, and leaves INTR_STATE and
        the SPI interrupt line 0 (hw/sys/sep/doc/spi.adoc, Register-Bus Faults).
        The bench forces the checker input for one register read
        (spi_host_intg_inject_i); the fault stays latched in the core, so this
        runs last."""
        dut = cocotb.top
        seed = self.random_seed()
        await self._clear_error_status()
        await self.spi.wr(INTR_ENABLE, INTR_STATE_MASK)
        await self.spi.wr(INTR_STATE, INTR_STATE_MASK)
        await self._pbe_clear()
        pre = await self._pbe()
        ist_pre = await self.spi.rd(INTR_STATE)
        ien = await self.spi.rd(INTR_ENABLE)
        steps = [
            self._pbe_text("pre", pre),
            f"intr_state_pre=0x{ist_pre:x}",
            f"intr_enable_rb=0x{ien:x}",
        ]
        ok = pre == (0, 0, 0) and ist_pre == 0 and ien == INTR_STATE_MASK
        resp: list[int] = []

        async def inject() -> None:
            dut.spi_host_intg_inject_i.value = 1
            seq = SepAxiAccessSeq(
                "spi_intg_rd",
                op=SepAxiOp.READ,
                addr=STATUS,
                length=4,
                allow_ungraded_read_resp=True,
            )
            await self.start_seq(seq)
            dut.spi_host_intg_inject_i.value = 0
            resp.append(seq.resp_code)

        tr = await self._traced(inject)
        self.logger.info("INFO-SPI-INTG-RESP seed=%d resp=%d", seed, resp[0])
        if tr["alert"] == 0:
            msg = (
                f"CTRL-MISSING SPI-INTG-REACH seed={seed} no fatal_fault alert on the SPI "
                f"host alert tap after the forced integrity error ({tr})"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-SPI-INTG-REACH seed=%d alerts=%d", seed, tr["alert"])
        got = await self._pbe()
        steps.append(f"inject:{tr}:{self._pbe_text('got', got)}")
        set_state = (_PBE_SPI_MASK, 1, 1)
        ok = ok and got == set_state and tr["rise"] >= 1 and tr["line"] == 0
        falls = 0
        for r in range(_INTG_ROUNDS):
            tr = await self._traced(self._pbe_clear)
            got = await self._pbe()
            steps.append(f"clr{r}:{tr}:{self._pbe_text('got', got)}")
            falls += tr["fall"]
            ok = ok and got == set_state and tr["alert"] >= 1 and tr["line"] == 0
        ist = await self.spi.rd(INTR_STATE)
        steps.append(f"intr_state=0x{ist:x}")
        ok = ok and ist == 0
        await self.spi.wr(INTR_ENABLE, 0)
        text = f"seed={seed} " + " ".join(steps)
        if falls == 0:
            msg = f"CTRL-MISSING SPI-INTG-CLEAR {text}: no clear round shows the bit fall"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-SPI-INTG-CLEAR seed=%d falls=%d", seed, falls)
        assert ok, f"CHK-SPI-INTG-FAULT FAIL: {text}"
        self.logger.info("CHK-SPI-INTG-FAULT PASS: %s", text)

    async def _chk_alert_integ(self) -> None:
        """CHK-SPI-ALERT-INTEG: an alert integrity fail sets PERIPH_BUS_ERR_STATUS.spi.

        The bench forces the pair at the input of the SPI host alert receiver to a
        drawn 2'b00 or 2'b11 for a drawn 1 to 4 clocks (SPI host alert sender inject,
        ``docs/SEP_TB_ARCH.adoc``). The receiver's "alert pulse and its integrity
        failure both set the bit", which "holds until firmware writes
        PERIPH_BUS_ERR_CLEAR.spi", drives the RAS bit and the peripheral bus error PIC
        source, and "Neither fault sets INTR_STATE" (``hw/sys/sep/doc/spi.adoc:94-110``;
        ``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:407-416,467-474,537-542``;
        ``hw/sys/sep/doc/port_table.adoc:131``). Runs with the graded window closed,
        after the ALERT_TEST and extension legs and before CHK-SPI-INTG-FAULT, whose
        repeated alert would hold the pulse term at 1.
        """
        dut = cocotb.top
        neg = cocotb.plusargs.get(_NEG_SPI_INTEG, "")
        rng = SepSeededRng(self.scfg.seed ^ _INTEG_SALT)
        value = rng.choice((0b00, 0b11))
        width = rng.randrange(_INTEG_WIDTH[0], _INTEG_WIDTH[1] + 1)
        if neg == "legal":
            value = _INTEG_PAIR_IDLE
        self.logger.info(
            "INFO-DRAW alert_integ: value=0b%s width=%d neg=%s",
            format(value, "02b"),
            width,
            neg or "none",
        )

        def taps() -> tuple[int, int]:
            return self.rd(dut.spi_alert_rx_probe_o), self.rd(dut.spi_alert_rx_terms_o)

        dut.spi_alert_integ_inject_i.value = 0
        await self._clear_error_status()
        await self.spi.wr(INTR_STATE, INTR_STATE_MASK)
        if neg == "latched":
            await self.start_seq(
                SepAxiAccessSeq(
                    "spi_integ_latched_wr",
                    op=SepAxiOp.WRITE,
                    addr=ALERT_TEST,
                    wdata=1,
                    length=4,
                    allow_unverified_write_resp=True,
                )
            )
            await ClockCycles(dut.clk_i, _ALERT_WIN)
        else:
            await self._pbe_clear()
        pre = await self._pbe()
        ist_pre = await self.spi.rd(INTR_STATE)
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        pair_pre, terms_pre = taps()
        await NextTimeStep()
        pre_txt = (
            f"{self._pbe_text('pre', pre)} intr_state_pre=0x{ist_pre:x} "
            f"pair=0b{pair_pre:02b} terms=0b{terms_pre:03b}"
        )
        fails = []
        if pre != (0, 0, 0) or ist_pre or pair_pre != _INTEG_PAIR_IDLE or terms_pre:
            fails.append(f"CTRL-MISSING SPI-INTEG-PRE: {pre_txt}")
        else:
            self.logger.info("CTRL-SPI-INTEG-PRE PASS: %s", pre_txt)

        inj = SepPairInject(dut.spi_alert_integ_inject_i, dut.spi_alert_integ_inject_val_i, taps)
        if neg != "off":
            await inj.start(value)
            await inj.hold(width)
            await inj.stop(_INTEG_PAIR_IDLE)
        else:
            await ClockCycles(dut.clk_i, width + 2)
        forced = inj.forced()
        post = await self._pbe()
        ist = await self.spi.rd(INTR_STATE)
        if neg != "noclear":
            await self._pbe_clear()
        clr = await self._pbe()

        want = [_INTEG_TERM_FIRST] + [_INTEG_TERM_HELD] * (width - 1)
        n_val = sum(1 for t in forced if t[0] == value)
        term_txt = (
            f"value=0b{value:02b} width={width} forced_clk={len(forced)} value_clk={n_val} "
            f"terms={[f'{t[1]:03b}' for t in forced]} want={[f'{w:03b}' for w in want]}"
        )
        chk_txt = (
            f"value=0b{value:02b} width={width} {self._pbe_text('post', post)} "
            f"intr_state=0x{ist:x} {self._pbe_text('clr', clr)}"
        )
        if not forced:
            fails.append(f"CTRL-MISSING SPI-INTEG-TERM: {term_txt}")
        elif n_val != width or [t[1] for t in forced] != want:
            fails.append(f"CTRL-SPI-INTEG-TERM FAIL: {term_txt}")
        else:
            self.logger.info("CTRL-SPI-INTEG-TERM PASS: %s", term_txt)
        if post == (_PBE_SPI_MASK, 1, 1) and ist == 0 and clr == (0, 0, 0):
            self.logger.info("CHK-SPI-ALERT-INTEG PASS: %s", chk_txt)
        else:
            fails.append(f"CHK-SPI-ALERT-INTEG FAIL: {chk_txt}")
        for line in fails:
            self.logger.error(line)
        if fails:
            raise AssertionError("; ".join(fails))

    async def _chk_alert_test(self) -> None:
        await self._clear_error_status()
        await self.spi.wr(INTR_TEST, 0)
        await self.spi.wr(INTR_ENABLE, INTR_STATE_MASK)
        await self.spi.wr(INTR_STATE, INTR_STATE_MASK)
        pre = await self.spi.rd(INTR_STATE)
        await self.poll_internal_irq(_SPI_AGG, 0)
        seed = self.random_seed()
        await self._pbe_clear()
        pbe = [self._pbe_text("pre", await self._pbe())]
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        alert_pre = self.rd_known(cocotb.top.spi_alert_tx_probe_o)
        await NextTimeStep()
        self._alert_idle = alert_pre
        self._alert_fired = alert_pre ^ _ALERT_PAIR
        if alert_pre not in (0b01, 0b10):
            msg = (
                f"CTRL-MISSING SPI-ALERT-REACH seed={seed} alert tap 0b{alert_pre:02b} before "
                f"the ALERT_TEST write (an idle pair is complementary)"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        alert_wr = SepAxiAccessSeq(
            "spi_alert_test_wr",
            op=SepAxiOp.WRITE,
            addr=ALERT_TEST,
            wdata=1,
            length=4,
            allow_unverified_write_resp=True,
        )
        open_graded_window(TEST, self.logger)
        window = cocotb.start_soon(self._line_window())
        await self.start_seq(alert_wr)
        if alert_wr.timed_out:
            msg = (
                f"CTRL-MISSING SPI-ALERT-RESP seed={seed} no ALERT_TEST write response (timed out)"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-SPI-ALERT-RESP seed=%d reg=ALERT_TEST data=0x1 write response received", seed
        )
        self.logger.info("INFO-SPI-ALERT-RESP seed=%d bresp=%d", seed, alert_wr.resp_code)
        # spi.adoc:98-100: a bridge SLVERR also sets the SPI bit of
        # PERIPH_BUS_ERR_STATUS, so the bit follows the alert only without one.
        if alert_wr.resp_code == _RESP_SLVERR:
            msg = (
                f"CTRL-MISSING SPI-ALERT-NO-BRIDGE-ERR seed={seed} the ALERT_TEST write "
                f"answered SLVERR, so the bridge can set the SPI bit"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-SPI-ALERT-NO-BRIDGE-ERR seed=%d bresp=%d", seed, alert_wr.resp_code)
        high, _first, diff, alert_clk = await window
        close_graded_window(self.logger)
        await self._drop_held()
        if alert_clk < 0:
            msg = (
                f"CTRL-MISSING SPI-ALERT-REACH seed={seed} no fatal_fault alert on the SPI host "
                f"alert tap in {_ALERT_WIN} clk_i cycles from the ALERT_TEST write"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-SPI-ALERT-REACH seed=%d alert seen at clk=%d", seed, alert_clk)
        st = await self.spi.rd(INTR_STATE)
        pbe.append(self._pbe_text("post", await self._pbe()))
        await self._pbe_clear()
        pbe.append(self._pbe_text("clr", await self._pbe()))
        self.logger.info(
            "INFO-SPI-ALERT-TEST vec_diff=0x%x (bits %d and %d excluded) chk=CHK-SPI-ALERT-TEST",
            diff & ~((1 << _SPI_AGG) | (1 << IRQ_PERIPH_OR)),
            _SPI_AGG,
            IRQ_PERIPH_OR,
        )
        # Control: an interrupt source at the same enable raises the line in
        # the same window.
        await self.spi.wr(INTR_TEST, INTR_ERROR)
        ctl_high, ctl_first, _, _ = await self._line_window()
        await self.spi.wr(INTR_TEST, 0)
        await self.spi.wr(INTR_STATE, INTR_ERROR)
        await self.poll_internal_irq(_SPI_AGG, 0)
        await self.spi.wr(INTR_ENABLE, 0)
        pbe.append(self._pbe_text("late", await self._pbe()))
        exp = [
            self._pbe_text(t, v)
            for t, v in (
                ("pre", (0, 0, 0)),
                ("post", (_PBE_SPI_MASK, 1, 1)),
                ("clr", (0, 0, 0)),
                ("late", (0, 0, 0)),
            )
        ]
        pbe_text = f"seed={seed} {' '.join(pbe)}"
        assert pbe == exp, f"CHK-SPI-ALERT-BUS-ERR FAIL: {pbe_text} expect {' '.join(exp)}"
        self.logger.info("CHK-SPI-ALERT-BUS-ERR PASS: %s", pbe_text)
        text = (
            f"seed={seed} intr_state_pre=0x{pre:08x} intr_state=0x{st:08x} "
            f"line_high_clk={high} window={_ALERT_WIN} control_intr_test_rise_clk={ctl_first} "
            f"control_high_clk={ctl_high}"
        )
        assert pre == 0 and st == 0 and high == 0 and ctl_high > 0, (
            f"CHK-SPI-ALERT-TEST FAIL: {text}"
        )
        self.logger.info("CHK-SPI-ALERT-TEST PASS: %s", text)

    # ---- CHK-ERR-W1C ------------------------------------------------------
    async def _trigger_err(self, label: str, bit: int, trigger) -> None:
        await self._clear_error_status()
        es = await self.spi.rd(ERROR_STATUS)
        assert es == 0, f"CHK-ERR-W1C FAIL {label}: ERROR_STATUS not clean pre-trigger (0x{es:08x})"
        await trigger()
        es = await self.spi.rd(ERROR_STATUS)
        assert es & bit, (
            f"CHK-ERR-W1C FAIL {label}: bit 0x{bit:06x} not set (ERROR_STATUS 0x{es:08x})"
        )
        # Exclusivity: the baseline above established ERROR_STATUS == 0, so this
        # trigger is the only thing that can have set a bit. Without it a DUT that
        # raises every error bit on any stimulus passes all five sub-checks.
        assert es == bit, (
            f"CHK-ERR-W1C FAIL {label}: trigger also set 0x{es & ~bit & 0xFFFF_FFFF:06x} "
            f"(ERROR_STATUS 0x{es:08x}, expected only 0x{bit:06x})"
        )
        await self.spi.wr(ERROR_STATUS, bit)  # W1C the exact bit
        es = await self.spi.rd(ERROR_STATUS)
        assert not (es & bit), f"CHK-ERR-W1C FAIL {label}: W1C did not clear (0x{es:08x})"

    async def _chk_err_w1c(self) -> None:
        async def trig_underflow():
            await self.spi.rd(RXDATA)  # read empty RX FIFO

        async def trig_cmdinval():
            await self.spi.wr(CSID, 0)
            await self.spi.wr(COMMAND, CMD_DIR_TX | CMD_SPEED_RESERVED)  # SPEED=reserved

        async def trig_csidinval():
            # CSID is a full 32-bit field and the RDL fixes no NumCS, so the
            # trigger uses the top of the field: out of range for any NumCS, and
            # therefore not an assumption about this integration.
            await self.spi.wr(CSID, 0xFFFF_FFFF)
            await self.spi.wr(COMMAND, CMD_DIR_TX)  # otherwise-legal command
            await self.spi.wr(CSID, 0)  # restore

        async def trig_overflow():
            # Disable the core here rather than inheriting SPIEN=0 from an earlier
            # facet, so the TX FIFO never drains. Fill until the DUT reports
            # STATUS.TXFULL, then write ONE beat past it: the boundary comes from
            # the DUT's own occupancy report, so no depth is imported from the
            # design's source. The loop bound is a DV-owned runaway guard --
            # exhausting it fails the test.
            await self.spi.wr(CONTROL, CTRL_RESET)
            for _ in range(_FILL_LIMIT):
                if await self.spi.rd(STATUS) & ST_TXFULL:
                    break
                await self.spi.wr(TXDATA, 0x5A5A_5A5A)
            else:
                raise AssertionError(
                    f"CHK-ERR-W1C FAIL OVERFLOW: STATUS.TXFULL never set after "
                    f"{_FILL_LIMIT} TXDATA writes with the core disabled"
                )
            await self.spi.wr(TXDATA, 0x5A5A_5A5A)  # one beat past full

        async def trig_cmdbusy():
            # Enable the core with an empty TX FIFO so each TX command stalls in
            # the queue. Queue until the DUT drops STATUS.READY (queue full), then
            # write one more command: that write sets ERROR_STATUS.CMDBUSY. Same
            # shape as OVERFLOW -- the depth is observed, never imported.
            await self.spi.wr(CONTROL, CTRL_RESET | CTRL_SPIEN | CTRL_OUTPUT_EN)
            for _ in range(_CMD_LIMIT):
                if not (await self.spi.rd(STATUS) & ST_READY):
                    break
                await self.spi.wr(COMMAND, CMD_DIR_TX)
            else:
                raise AssertionError(
                    f"CHK-ERR-W1C FAIL CMDBUSY: STATUS.READY never dropped after "
                    f"{_CMD_LIMIT} queued TX commands"
                )
            await self.spi.wr(COMMAND, CMD_DIR_TX)  # one command past a full queue

        await self._trigger_err("UNDERFLOW", ERR_UNDERFLOW, trig_underflow)
        await self._trigger_err("CMDINVAL", ERR_CMDINVAL, trig_cmdinval)
        await self._trigger_err("CSIDINVAL", ERR_CSIDINVAL, trig_csidinval)
        await self._trigger_err("OVERFLOW", ERR_OVERFLOW, trig_overflow)
        await self._sw_rst_pulse()  # drain the full TX FIFO
        await self._trigger_err("CMDBUSY", ERR_CMDBUSY, trig_cmdbusy)
        await self._sw_rst_pulse()
        # ACCESSINVAL is NOT graded here. The RDL defines it as a TXDATA write
        # with no bytes enabled (ERROR_STATUS.ACCESSINVAL), which is unreachable
        # from this path twice over: the AXI master cannot emit a zero-strobe
        # beat (ocah_axi_master_driver.check_strb rejects any partial strobe),
        # and the wrapper's bridge answers a zero-strobe write itself rather
        # than forwarding it (axi_lite_to_tlul ACK_ZERO_STROBE_WRITE). Any other
        # byte count that happens to raise the bit would be an expectation taken
        # from the device, so the condition stays unclaimed.
        self.logger.info(
            "CHK-ERR-W1C PASS: UNDERFLOW/CMDINVAL/CSIDINVAL/OVERFLOW/CMDBUSY each "
            "set by their own trigger + W1C-clear (ACCESSINVAL not claimed: its "
            "documented zero-byte-write trigger reaches neither the bus nor the core)"
        )

    # ---- CHK-WATERMARK ----------------------------------------------------
    async def _chk_watermark(self, half: str, wm: int, fill: int) -> None:
        await self._sw_rst_pulse()
        # Program TX_WATERMARK; keep core disabled so the FIFO does not drain.
        # The graded window is open for this CONTROL write only: the sampler
        # holds the TX_WATERMARK it writes until the release after the PASS line.
        ctrl = CTRL_RESET | (wm << CTRL_TX_WM_LSB)
        open_graded_window(TEST, self.logger)
        await self.spi.wr(CONTROL, ctrl)
        close_graded_window(self.logger)
        st_empty = await self.spi.rd(STATUS)
        assert _txqd(st_empty) == 0, f"CHK-WATERMARK FAIL FIFO not empty: 0x{st_empty:08x}"
        # STATUS.TXWM: high while the amount of data in the TX FIFO has fallen
        # below CONTROL.TX_WATERMARK words -- so an empty FIFO sets it. The
        # polarity is the whole of this facet, so it is taken from the register
        # description rather than from the design.
        assert st_empty & ST_TXWM, (
            f"CHK-WATERMARK FAIL STATUS.TXWM clear while TXQD=0 < wm (0x{st_empty:08x})"
        )
        for _ in range(wm - 1):
            await self.spi.wr(TXDATA, 0xA5A5_A5A5)
        st_below = await self.spi.rd(STATUS)
        assert _txqd(st_below) == wm - 1, (
            f"CHK-WATERMARK FAIL TXQD={_txqd(st_below)} != {wm - 1} below wm={wm} (0x{st_below:08x})"
        )
        assert st_below & ST_TXWM, (
            f"CHK-WATERMARK FAIL STATUS.TXWM clear at TXQD={_txqd(st_below)} < wm={wm} "
            f"(0x{st_below:08x})"
        )
        await self.spi.wr(TXDATA, 0xA5A5_A5A5)  # the word that reaches the threshold
        st_at = await self.spi.rd(STATUS)
        assert _txqd(st_at) == wm, (
            f"CHK-WATERMARK FAIL TXQD={_txqd(st_at)} != {wm} at wm={wm} (0x{st_at:08x})"
        )
        assert not (st_at & ST_TXWM), (
            f"CHK-WATERMARK FAIL STATUS.TXWM still set at TXQD={_txqd(st_at)} == wm={wm} (0x{st_at:08x})"
        )
        extra = fill - wm
        for _ in range(extra):
            await self.spi.wr(TXDATA, 0xA5A5_A5A5)
        st_full = await self.spi.rd(STATUS)
        txqd = _txqd(st_full)
        assert txqd == fill, f"CHK-WATERMARK FAIL TXQD 0x{txqd:x} != filled {fill} (wm={wm})"
        assert not (st_full & ST_TXWM), (
            f"CHK-WATERMARK FAIL STATUS.TXWM set after filling past wm={wm} (0x{st_full:08x})"
        )
        self.logger.info(
            "CHK-WATERMARK PASS: %s half wm=%d, observed TXQD/TXWM %d/%d -> %d/%d -> %d/%d "
            "-> %d/%d (tx_wm = qd < wm)",
            half,
            wm,
            _txqd(st_empty),
            int(bool(st_empty & ST_TXWM)),
            _txqd(st_below),
            int(bool(st_below & ST_TXWM)),
            _txqd(st_at),
            int(bool(st_at & ST_TXWM)),
            txqd,
            int(bool(st_full & ST_TXWM)),
        )
        await self._release_tx_wm(wm)
        await self._sw_rst_pulse()

    async def _release_tx_wm(self, wm: int) -> None:
        """Release the held TX_WATERMARK of the CONTROL write that CHK-WATERMARK graded.

        The sampler holds the value of that write and samples ``cp_tx_wm`` when
        ``spi_tx_wm_pass`` rises to the same value. Call only after the
        CHK-WATERMARK PASS line of ``wm``.
        """
        await RisingEdge(cocotb.top.clk_i)
        set_spi_tx_wm_pass(wm, self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_spi_tx_wm_pass(0, self.logger)

    # ---- CHK-ENABLE -------------------------------------------------------
    async def _queue_one_tx(self) -> None:
        """Leave exactly one word in the TX FIFO with a TX command queued."""
        await self._sw_rst_pulse()
        await self.spi.wr(TXDATA, 0xDEAD_BEEF)
        st = await self.spi.rd(STATUS)
        assert _txqd(st) == 1, f"one TXDATA write left TXQD={_txqd(st)} (0x{st:08x})"
        await self.spi.wr(COMMAND, CMD_DIR_TX)

    async def _poll_drain(self, budget: int) -> int:
        """Polls until STATUS.TXEMPTY, or 0 if it never drained within budget."""
        for i in range(1, budget + 1):
            if await self.spi.rd(STATUS) & ST_TXEMPTY:
                return i
        return 0

    async def _chk_enable(self) -> None:
        """CHK-ENABLE: SPIEN gates command execution.

        The negative leg needs a window long enough that "did not drain" means
        "was held off" rather than "is slow". Measure the enabled drain first and
        derive the window from it, so the bound is calibrated against this build
        instead of being a hand-picked constant.
        """
        # Calibrate: how long does the queued command take to execute when enabled?
        await self._queue_one_tx()
        await self.spi.wr(CONTROL, CTRL_RESET | CTRL_SPIEN | CTRL_OUTPUT_EN)
        calib = await self._poll_drain(_ENABLED_POLLS)
        assert calib, (
            f"CHK-ENABLE FAIL: the queued command did not execute with SPIEN=1 within "
            f"{_ENABLED_POLLS} polls -- cannot calibrate the negative window"
        )
        # Floor the window: a 1-poll calibration would otherwise leave a 4-poll
        # negative window, which a device that ignored SPIEN but merely took five
        # polls to execute would pass.
        window = max(_NEG_WINDOW_MARGIN * calib, _NEG_WINDOW_FLOOR)

        # Negative leg: same stimulus, SPIEN=0, held for the calibrated window.
        # OUTPUT_EN only enables the pad buffers, and SPIEN alone gates
        # transactions, so the hold window runs with OUTPUT_EN=1: a device that
        # gated commands on OUTPUT_EN instead of SPIEN would execute here.
        await self._queue_one_tx()  # _sw_rst_pulse leaves SPIEN=0
        await self.spi.wr(CONTROL, CTRL_RESET | CTRL_OUTPUT_EN)
        ctrl_hold = await self.spi.rd(CONTROL)
        assert (ctrl_hold & (CTRL_SPIEN | CTRL_OUTPUT_EN)) == CTRL_OUTPUT_EN, (
            f"CHK-ENABLE FAIL: hold-window CONTROL 0x{ctrl_hold:08x} is not SPIEN=0 OUTPUT_EN=1"
        )
        assert not await self._poll_drain(window), (
            f"CHK-ENABLE FAIL: command executed while SPIEN=0 (drained within {window} "
            f"polls, at least {_NEG_WINDOW_MARGIN}x the {calib}-poll enabled drain)"
        )
        st_held = await self.spi.rd(STATUS)
        assert _txqd(st_held) == 1, (
            f"CHK-ENABLE FAIL: TXQD={_txqd(st_held)} after the SPIEN=0 window -- the "
            f"queued command consumed the FIFO without STATUS.TXEMPTY (0x{st_held:08x})"
        )
        assert not (st_held & ST_TXEMPTY), (
            f"CHK-ENABLE FAIL: TXEMPTY set while SPIEN=0 held the command (0x{st_held:08x})"
        )

        # Positive leg: setting SPIEN, and changing no other bit, releases that
        # same queued command.
        await self.spi.wr(CONTROL, ctrl_hold | CTRL_SPIEN)
        ctrl_rel = await self.spi.rd(CONTROL)
        assert ctrl_rel ^ ctrl_hold == CTRL_SPIEN, (
            f"CHK-ENABLE FAIL: release CONTROL 0x{ctrl_rel:08x} differs from the hold value "
            f"0x{ctrl_hold:08x} in more than SPIEN"
        )
        released = await self._poll_drain(_ENABLED_POLLS)
        assert released, "CHK-ENABLE FAIL: command did not execute after SPIEN=1"
        self.logger.info(
            "CHK-ENABLE PASS: CONTROL=0x%08x (SPIEN=0, OUTPUT_EN=1) held the command for "
            "%d polls (at least %dx the %d-poll enabled drain, TXQD stayed 1); "
            "CONTROL=0x%08x "
            "(SPIEN only changed) drained it in %d",
            ctrl_hold,
            window,
            _NEG_WINDOW_MARGIN,
            calib,
            ctrl_rel,
            released,
        )
        await self._sw_rst_pulse()
        await self._clear_error_status()

    # ======================================================================
    # Legs L1 to L4
    # ======================================================================
    async def _extension_legs(self) -> None:
        self.seed = self.random_seed()
        self.checks = 0
        self.draw = self._leg_draw(SepSeededRng(self.seed ^ _LEG_SALT))
        self._log_plan()
        self.pads = SepSpiPadSampler().start()
        self.ops = SepSpiHostOps(self, clock=self.pads.now)
        self.intr_en = self.draw["I"]
        self.ev_en = 0
        self.kind_intr: dict[str, int] = {}
        self._win = False
        try:
            await self._leg_setup()
            self._window(True)
            await self._leg_l1()
            await self._leg_l2()
            await self._leg_l3()
            await self._leg_l4()
        except BaseException:
            set_spi_csr_irq_pass(SPI_CSR_IRQ_PASS_DROP, self.logger)
            raise
        finally:
            close_graded_window(self.logger)
            await self.pads.stop()
        self.result_pass(TEST, self.seed, self.checks + _OPEN_CHECKS)

    # ---- draws ------------------------------------------------------------
    def _leg_draw(self, rng: SepSeededRng) -> dict:
        d: dict = {"I": rng.randrange(4)}
        d["state_ev"] = {
            t: sum(
                b
                for i, b in enumerate(_EVT[x] for x in _FIFO_SRCS)
                if (rng.getrandbits(4) >> i) & 1
            )
            for t in ("T1", "T2", "T3", "T4")
        }
        d["walk_order"] = [0, 1, 2, 3]
        rng.shuffle(d["walk_order"])
        d["state_order"] = ["T1", "T2", "T3", "T4"]
        rng.shuffle(d["state_order"])
        d["kind_order"] = list(_KIND_BIT)
        rng.shuffle(d["kind_order"])
        d["cmd_kind"] = rng.choice(_CMD_KINDS)
        d["depth"] = rng.randrange(2, 4)
        d["ud_order"] = ["UNDERFLOW", "OVERFLOW"]
        rng.shuffle(d["ud_order"])
        injected = 0
        for k in [d["cmd_kind"], *d["ud_order"][: d["depth"] - 1]]:
            injected |= _KIND_BIT[k]
        # A 6-bit mask with at least one injected bit inside and one outside.
        while True:
            mask = rng.getrandbits(6)
            if mask & injected and injected & ~mask:
                break
        d["clear_mask"] = mask
        d["masked_kind"] = rng.choice(list(_KIND_BIT))
        d["csid_v"] = rng.randrange(2, 0xFFFF_FFFF)
        d["pair_order"] = list(_STRB_PAIRS)
        rng.shuffle(d["pair_order"])
        d["strobe_order"] = {}
        for off in d["pair_order"]:
            order = list(_STROBES)
            rng.shuffle(order)
            d["strobe_order"][off] = order
        d["strb_data"] = self._draw_strobe_data(rng)
        d["swrst"] = self._draw_swrst(rng)
        n = rng.randrange(1, 4)
        d["spien_lens"] = rng.sample(range(64), n)
        return d

    @staticmethod
    def _draw_strobe_data(rng: SepSeededRng) -> dict:
        """Data words per (pair, strobe): implemented bits, unique per register, not the content."""
        content = {
            "INTR_ENABLE": 0,
            "CONFIGOPTS": 0,
            "CSID": 0,
            "ERROR_ENABLE": _ERR_EN_ALL,
            "EVENT_ENABLE": 0,
        }
        used: dict[str, set[int]] = {k: {v} for k, v in content.items()}
        out = {}
        for off, halves in _STRB_PAIRS.items():
            for strb in _STROBES:
                words = []
                for name, _addr, mask, w1c in halves:
                    if w1c:
                        words.append(_R.mask32(name))
                    elif name == "TXDATA":
                        words.append(rng.getrandbits(32))
                    else:
                        while True:
                            v = rng.getrandbits(32) & mask
                            if v not in used[name]:
                                break
                        used[name].add(v)
                        words.append(v)
                out[(off, strb)] = tuple(words)
        return out

    @staticmethod
    def _draw_swrst(rng: SepSeededRng) -> dict:
        rx_wm = rng.choice([v for v in range(256) if v != _CTRL_RX_WM_RESET])
        seg_cycles = 32 * _SWRST_SEG_WORDS
        return {
            # CLKDIV 1 to 3 keeps the segment short; FULLCYC stays 0.
            "configopts": configopts_word(
                clkdiv=rng.randrange(1, 4),
                csnidle=rng.randrange(16),
                csntrail=rng.randrange(16),
                csnlead=rng.randrange(16),
                cpha=rng.randrange(2),
                cpol=rng.randrange(2),
            ),
            "error_enable": rng.randrange(0, _ERR_EN_ALL),
            "event_enable": rng.randrange(1, 64),
            "control": _CTRL_BASE & ~CTRL_RX_WM
            | (rng.randrange(1, 256) << _CTRL_TX_WM_LSB)
            | (rx_wm << _CTRL_RX_WM_LSB),
            "t": rng.randrange(1, seg_cycles // 2 + 1),
            "extra": rng.randrange(1, 5),
            "clean_len": rng.randrange(0, 32),
        }

    def _log_plan(self) -> None:
        d = self.draw
        self.logger.info(
            "INFO-PLAN %s seed=%d legs=L1,L2,L3,L4 window_code=410 l1_states=F,T1,T2,T3,T4 "
            "passes=A,B walk_cells=16 kinds=5 strobe_cells=12",
            TEST,
            self.seed,
        )
        self.logger.info(
            "INFO-DRAW seed=%d intr_en=%d state_ev={%s} walk_order=%s state_order=%s kind_order=%s "
            "cmd_kind=%s depth=%d ud_order=%s clear_mask=0x%02x masked_kind=%s csid_v=0x%08x "
            "pair_order=%s strobe_order={%s} swrst={%s} spien_lens=%s",
            self.seed,
            d["I"],
            ",".join(f"{k}:0x{v:02x}" for k, v in d["state_ev"].items()),
            d["walk_order"],
            d["state_order"],
            d["kind_order"],
            d["cmd_kind"],
            d["depth"],
            d["ud_order"],
            d["clear_mask"],
            d["masked_kind"],
            d["csid_v"],
            [f"0x{o:02x}" for o in d["pair_order"]],
            ",".join(
                f"0x{o:02x}:" + "/".join(f"{s:02x}" for s in v)
                for o, v in d["strobe_order"].items()
            ),
            ",".join(f"{k}:0x{v:x}" for k, v in d["swrst"].items()),
            d["spien_lens"],
        )
        for (off, strb), words in d["strb_data"].items():
            self.logger.info(
                "INFO-DRAW seed=%d strb_data off=0x%02x strb=0x%02x lo=0x%08x hi=0x%08x",
                self.seed,
                off,
                strb,
                words[0],
                words[1],
            )

    # ---- common helpers ---------------------------------------------------
    def _window(self, graded: bool) -> None:
        self._win = graded
        if graded:
            open_graded_window(TEST, self.logger)
        else:
            close_graded_window(self.logger)

    async def _release(self, fam: int) -> None:
        """Release the held owner-410 samples of the instance whose checks all passed.

        The sampler holds every owner-410 sample taken inside the window and,
        when bit 0 of ``spi_csr_irq_pass`` rises, samples the held cells of the
        families ``fam`` names (the families that the checks of this instance
        grade) and drops the others; bit 1 (written by a FAIL) and a reset drop
        them. A window close keeps them. Call only after every check of the
        instance has passed.
        """
        await RisingEdge(cocotb.top.clk_i)
        set_spi_csr_irq_pass(SPI_CSR_IRQ_PASS_RELEASE | fam, self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_spi_csr_irq_pass(0, self.logger)

    async def _graded_rd(self, addr: int) -> int:
        """Read ``addr`` with the graded-read mark: a check of this instance compares the value.

        The sampler holds a cell that a read keys only at a read with the mark;
        every other read of the window holds none.
        """
        set_spi_csr_irq_graded_read(True)
        try:
            return await self.ops.rd(addr)
        finally:
            set_spi_csr_irq_graded_read(False)

    async def _graded_status(self) -> SpiStatus:
        """STATUS read with the graded-read mark (see ``_graded_rd``)."""
        set_spi_csr_irq_graded_read(True)
        try:
            return await self.ops.read_status()
        finally:
            set_spi_csr_irq_graded_read(False)

    async def _clean(self) -> None:
        """SPI clean state as housekeeping: the graded window is closed while it runs."""
        was = self._win
        self._window(False)
        await self.ops.clean_state()
        self._window(was)

    async def _sw_rst(self) -> None:
        """SW_RST helper as housekeeping: the graded window is closed while it runs."""
        was = self._win
        self._window(False)
        await self.ops.sw_rst()
        self._window(was)

    def _pass(self, chk: str, values: str) -> None:
        self.checks += 1
        self.logger.info("%s PASS seed=%d %s", chk, self.seed, values)

    def _fail(self, chk: str, values: str) -> None:
        """Drop the held samples, close the graded window, log the FAIL line and stop."""
        set_spi_csr_irq_pass(SPI_CSR_IRQ_PASS_DROP, self.logger)
        close_graded_window(self.logger)
        line = f"{chk} FAIL seed={self.seed} {values}"
        self.logger.error(line)
        raise AssertionError(line)

    def _grade(self, chk: str, ok: bool, values: str) -> None:
        if ok:
            self._pass(chk, values)
        else:
            self._fail(chk, values)

    def _ctrl_missing(self, name: str, values: str) -> None:
        set_spi_csr_irq_pass(SPI_CSR_IRQ_PASS_DROP, self.logger)
        close_graded_window(self.logger)
        line = f"CTRL-MISSING {name} seed={self.seed} {values}"
        self.logger.error(line)
        raise AssertionError(line)

    async def _pic14(self) -> int:
        """PIC source 14 on the next clk_i edge."""
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        vec = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << _SPI_AGG)
        await NextTimeStep()
        return (vec >> _SPI_AGG) & 1

    async def _set_ev(self, value: int) -> None:
        """Write EVENT_ENABLE and read it back; a readback that differs under the field mask fails."""
        await self.ops.wr(EVENT_ENABLE, value)
        rb = await self.ops.rd(EVENT_ENABLE) & _EV_EN_MASK
        if rb != value & _EV_EN_MASK:
            self._ctrl_missing(
                "SPI-EVENT-ENABLE",
                f"EVENT_ENABLE wrote=0x{value:02x} readback=0x{rb:02x} mask=0x{_EV_EN_MASK:02x}",
            )
        self.ev_en = rb

    async def _poll_reg(self, addr: int, mask: int, what: str) -> int:
        """Read ``addr`` until every ``mask`` bit reads 1, at most _POLL_READS reads."""
        got = 0
        for _ in range(_POLL_READS):
            got = await self.ops.rd(addr)
            if got & mask == mask:
                return got
        raise AssertionError(f"wait '{what}' expired after {_POLL_READS} reads (0x{got:08x})")

    async def _idle_done(self, what: str) -> SpiStatus:
        return await self.ops.poll_status(
            lambda s: s.active == 0 and s.cmdqd == 0, 2_000, f"{what}: ACTIVE=0 and CMDQD=0"
        )

    async def _segment(self, cmd: int, *, windows: int = 1) -> list:
        mark = self.pads.mark()
        await self.ops.issue_command(cmd)
        return await self.ops.wait_segment_done(
            self.pads, mark, windows=windows, bound_clks=_SEG_BOUND_CLKS
        )

    async def _leg_setup(self) -> None:
        await self._clean()
        await self.ops.wr(CONTROL, _CTRL_BASE)
        await self.ops.write_configopts(_CFG_BASE)
        await self.ops.wr(CSID, 0)
        await self.ops.wr(INTR_ENABLE, self.intr_en)
        self.pads.set_idle_level(0)
        ist = await self.ops.rd(INTR_STATE)
        if ist & INTR_ERROR:
            self._ctrl_missing(
                "CTRL-SPI-LEG-SETUP", f"INTR_STATE.ERROR=1 after the SPI clean state (0x{ist:08x})"
            )
        self.logger.info("INFO-LEG-SETUP LOG seed=%d intr_state=0x%08x", self.seed, ist)

    # ---- L1 ---------------------------------------------------------------
    async def _state_read(self, tag: str, levels: dict[str, int], *, mask_step: int = 0) -> None:
        """Sample STATUS, INTR_STATE and PIC 14 at INTR_ENABLE=I and at the enabled twin."""
        selected = [s for s in _EVT if self.ev_en & _EVT[s]]
        unnamed = [s for s in selected if s not in levels]
        if unnamed:
            raise AssertionError(f"{tag}: selected sources {unnamed} have no named level")
        st = await self._graded_status()
        wrong = {s: _LEVEL[s](st) for s, lvl in levels.items() if _LEVEL[s](st) != lvl}
        if wrong:
            self._ctrl_missing(
                "CTRL-SPI-EVENT",
                f"state={tag} named levels {levels} but STATUS shows {wrong} ({st.fmt()})",
            )
        expect_ev = int(any(levels[s] for s in selected))
        ist = await self._graded_rd(INTR_STATE)
        pic = await self._pic14()
        await self.ops.wr(INTR_ENABLE, _IE_EVENT | _IE_ERROR)
        ist_twin = await self._graded_rd(INTR_STATE)
        twin = await self._pic14()
        await self.ops.wr(INTR_ENABLE, self.intr_en)
        event = int(bool(ist & INTR_SPI_EVENT))
        error = int(bool(ist & INTR_ERROR))
        src = ",".join(levels)
        lvl = "".join(str(levels[s]) for s in levels)
        self._grade(
            "CHK-SPI-EVENT",
            event == expect_ev,
            f"state={tag} ev_en_rb=0x{self.ev_en:02x} src={src} level={lvl} event={event} "
            f"expect={expect_ev} mask_step={mask_step}",
        )
        i = self.intr_en
        expect_pic = expect_ev & int(bool(i & _IE_EVENT))
        # INTR_ENABLE does not gate either state bit (hw/sys/sep/doc/spi.adoc:90-91).
        twin_state = ist_twin & INTR_STATE_MASK
        expect_twin_state = (INTR_SPI_EVENT if event else 0) | (INTR_ERROR if error else 0)
        self._grade(
            "CHK-SPI-LINE",
            pic == expect_pic
            and twin == expect_ev
            and error == 0
            and twin_state == expect_twin_state,
            f"state={tag} intr_en={i} pic14={pic} expect={expect_pic} twin_pic14={twin} "
            f"twin_expect={expect_ev} intr_error={error} twin_intr_state=0x{twin_state:x} "
            f"expect_twin_intr_state=0x{expect_twin_state:x}",
        )
        await self._release(_FAM_EVENT)

    async def _l1_fifo_state(self, name: str, pass_ev: int) -> None:
        tx_wm, rx_wm, words, rx_bytes, lvls = _L1_STATES[name]
        await self._set_ev(pass_ev)
        await self._clean()
        await self._set_ev(pass_ev)
        await self.ops.wr(
            CONTROL,
            _CTRL_BASE & ~CTRL_RX_WM
            | (tx_wm << _CTRL_TX_WM_LSB)
            | ((rx_wm << _CTRL_RX_WM_LSB) & CTRL_RX_WM),
        )
        for w in range(words):
            await self.ops.push_tx(0x1100_0000 | w)
        if rx_bytes:
            await self._segment(command_word(rx_bytes - 1, direction=DIR_RX))
            await self.ops.poll_status(
                lambda s: s.rxqd == rx_bytes // 4 and s.active == 0, 2_000, f"{name}: RXQD"
            )
        else:
            await self.ops.poll_status(
                lambda s: s.txqd == words and s.active == 0, 2_000, f"{name}: TXQD={words}"
            )
        levels = dict(zip(_FIFO_SRCS, lvls))
        await self._state_read(name, levels)
        if pass_ev and name != "F":
            await self._set_ev(self.draw["state_ev"][name])
            await self._state_read(f"{name}-drawn", levels)

    async def _l1_rxfull_seq(self, ev: int) -> None:
        await self._set_ev(ev)
        await self._clean()
        await self._set_ev(ev)
        await self.ops.wr(CONTROL, _CTRL_BASE)
        await self._state_read("RXFULL-pre", {"RXFULL": 0})
        mark = self.pads.mark()
        await self.ops.issue_command(command_word(_RXFULL_SEG_BYTES - 1, direction=DIR_RX))
        st = await self.ops.poll_status(
            lambda s: s.rxfull == 1 and s.rxstall == 1, 20_000, "RXFULL=1 and RXSTALL=1"
        )
        self.logger.info("INFO-L1-RXFULL LOG seed=%d ev_en=0x%02x %s", self.seed, ev, st.fmt())
        await self._state_read("RXFULL-full", {"RXFULL": 1})
        words = 0
        for _ in range(_RX_DRAIN_READS):
            st = await self.ops.read_status()
            if not st.rxempty:
                await self.ops.rd(RXDATA)
                words += 1
            elif self.pads.count_windows(mark) >= 1 and st.active == 0 and st.cmdqd == 0:
                break
        else:
            raise AssertionError(f"RXFULL segment not drained after {_RX_DRAIN_READS} reads")
        self.logger.info("INFO-L1-RXFULL LOG seed=%d drained_words=%d", self.seed, words)
        await self._state_read("RXFULL-drained", {"RXFULL": 0})

    async def _stall_head(self, word: int) -> None:
        """Hold a Tx head segment in TXSTALL with ACTIVE=1.

        The segment is 8 bytes and one of its two words is queued, so the core
        sends that word and stalls inside the segment until one more TXDATA
        word arrives.
        """
        await self.ops.push_tx(word)
        await self.ops.issue_command(command_word(7, direction=DIR_TX))
        await self.ops.poll_status(
            lambda s: s.active == 1 and s.txstall == 1, 2_000, "ACTIVE=1 and TXSTALL=1"
        )

    async def _l1_ready_low(self) -> int:
        """Stall a Tx head segment and fill the queue until READY=0; returns accepted writes."""
        await self._stall_head(0x4400_0001)
        accepted = 0
        while True:
            st = await self.ops.read_status()
            if not st.ready:
                return accepted
            if accepted >= _READY_ACCEPT_LIMIT:
                self._ctrl_missing(
                    "CTRL-SPI-EVENT-SRC",
                    f"READY=1 after {accepted} accepted COMMAND writes ({st.fmt()})",
                )
            await self.ops.wr(COMMAND, _CMD_DUMMY)
            accepted += 1

    # ---- L1 source steps (CHK-SPI-EVENT-SRC) -------------------------------
    def _expect_ev(self, st: SpiStatus) -> int:
        """SPI_EVENT golden: the OR of the STATUS levels of the selected sources."""
        return int(any(_LEVEL[s](st) for s in _EVT if self.ev_en & _EVT[s]))

    async def _src_sample(self, name: str, src: str) -> tuple:
        """STATUS, INTR_STATE and PIC source 14 at one step of a source step."""
        st = await self._graded_status()
        ist = await self._graded_rd(INTR_STATE)
        pic = await self._pic14()
        return (
            name,
            st,
            _LEVEL[src](st),
            self.ev_en,
            int(bool(ist & INTR_SPI_EVENT)),
            int(bool(ist & INTR_ERROR)),
            pic,
            self._expect_ev(st),
        )

    def _src_grade(self, tag: str, steps: list[tuple], extra: str) -> None:
        """CHK-SPI-EVENT-SRC over the steps of one source step.

        At each step SPI_EVENT equals the OR of the STATUS levels of the
        sources that EVENT_ENABLE selects ("Level-sensitive status of the
        conditions selected by EVENT_ENABLE", hw/sys/sep/doc/spi.adoc:85-87),
        INTR_STATE.ERROR reads 0, and PIC source 14 equals SPI_EVENT and
        INTR_ENABLE.SPI_EVENT (hw/sys/sep/doc/spi.adoc:71-73, 89-90).
        """
        ie_ev = int(bool(self.intr_en & _IE_EVENT))
        ok = True
        parts = []
        for name, _st, level, ev_en, event, error, pic, exp in steps:
            exp_pic = exp & ie_ev
            ok = ok and event == exp and error == 0 and pic == exp_pic
            parts.append(
                f"{name}:ev_en=0x{ev_en:02x},level={level},event={event},expect={exp},"
                f"intr_error={error},pic14={pic},expect_pic14={exp_pic}"
            )
        self._grade(
            "CHK-SPI-EVENT-SRC",
            ok,
            f"step={tag} intr_en={self.intr_en} {' '.join(parts)} {extra}",
        )

    async def _l1_rxwm_fall(self, en: int) -> None:
        """RXWM falls with EVENT_ENABLE.RXWM at ``en``; CHK-SPI-EVENT-SRC grades every step.

        Set-up with the window closed: the SPI clean state, RX_WATERMARK=2 and
        an Rx segment of 12 bytes, so STATUS shows RXQD=3 and RXWM=1 with
        TXEMPTY=1. With ``en`` = 1 the window opens before a write of
        EVENT_ENABLE = RXWM | TXEMPTY (two selected sources high: SPI_EVENT
        rises), then EVENT_ENABLE = RXWM. With ``en`` = 0, EVENT_ENABLE stays 0
        while TXEMPTY and RXWM are high. RXDATA reads drain the FIFO below the
        watermark, and STATUS must show RXWM=0 (else CTRL-MISSING).
        """
        tx_wm, rx_wm, _, rx_bytes, _ = _L1_STATES["T3"]
        tag = f"RXWM-en{en}"
        self._window(False)
        await self._clean()
        await self._set_ev(0)
        await self.ops.wr(
            CONTROL,
            _CTRL_BASE & ~CTRL_RX_WM
            | (tx_wm << _CTRL_TX_WM_LSB)
            | ((rx_wm << _CTRL_RX_WM_LSB) & CTRL_RX_WM),
        )
        await self._segment(command_word(rx_bytes - 1, direction=DIR_RX))
        await self.ops.poll_status(
            lambda s: s.rxqd == rx_bytes // 4 and s.active == 0, 2_000, f"{tag}: RXQD"
        )
        self._window(True)
        steps = []
        if en:
            await self._set_ev(EVT_RXWM | EVT_TXEMPTY)
            steps.append(await self._src_sample("both", "RXWM"))
            await self._set_ev(EVT_RXWM)
        steps.append(await self._src_sample("before", "RXWM"))
        st = steps[-1][1]
        if st.rxwm != 1 or st.txempty != 1:
            self._ctrl_missing(
                "CTRL-SPI-EVENT-SRC",
                f"{tag}: RXWM=1 and TXEMPTY=1 needed before the drain ({st.fmt()})",
            )
        reads = 0
        while st.rxqd >= rx_wm:
            if reads >= _POLL_READS:
                self._ctrl_missing(
                    "CTRL-SPI-EVENT-SRC", f"{tag}: RXQD={st.rxqd} after {reads} RXDATA reads"
                )
            await self.ops.rd(RXDATA)
            reads += 1
            st = await self.ops.read_status()
        steps.append(await self._src_sample("after", "RXWM"))
        st1 = steps[-1][1]
        if st1.rxwm != 0:
            self._ctrl_missing("CTRL-SPI-EVENT-SRC", f"{tag}: RXWM=1 after the drain ({st1.fmt()})")
        self._src_grade(
            tag,
            steps,
            f"rx_wm={rx_wm} rxqd_before={steps[-2][1].rxqd} rxqd_after={st1.rxqd} drained={reads}",
        )
        await self._release(_FAM_EVENT)
        self._window(False)

    async def _l1_ready_off(self) -> None:
        """READY falls and rises with EVENT_ENABLE = 0; CHK-SPI-EVENT-SRC grades every step.

        Set-up with the window closed: the SPI clean state, CONTROL with
        SPIEN=1, EVENT_ENABLE = 0 (read back, else CTRL-MISSING). The window
        opens before the Tx head stall and the dummy COMMANDs that drop READY,
        and stays open through the TXDATA word that lets the queue drain and
        READY rise. STATUS must show READY=1, 0, 1 at the three steps (else
        CTRL-MISSING).
        """
        tag = "READY-en0"
        self._window(False)
        await self._clean()
        await self.ops.wr(CONTROL, _CTRL_BASE)
        await self._set_ev(0)
        self._window(True)
        steps = [await self._src_sample("ready", "READY")]
        accepted = await self._l1_ready_low()
        steps.append(await self._src_sample("low", "READY"))
        await self.ops.push_tx(0x4400_0002)
        await self._idle_done(f"{tag} release")
        steps.append(await self._src_sample("done", "READY"))
        levels = [step[2] for step in steps]
        if levels != [1, 0, 1]:
            self._ctrl_missing(
                "CTRL-SPI-EVENT-SRC", f"{tag}: READY levels {levels}, expected [1, 0, 1]"
            )
        self._src_grade(tag, steps, f"accepted={accepted}")
        await self._release(_FAM_EVENT)
        self._window(False)

    async def _l1_txwm_rise(self, en: int) -> None:
        """TXWM rises with EVENT_ENABLE.TXWM at ``en``; CHK-SPI-EVENT-SRC grades every step.

        Set-up with the window closed: the SPI clean state, CONTROL with
        TX_WATERMARK=0 and the T2 RX_WATERMARK, and the T2 TXDATA words with no
        command, so STATUS shows TXEMPTY=0 and TXWM=0. The window opens before
        a write of EVENT_ENABLE = TXWM with ``en`` = 1, or 0 with ``en`` = 0
        (read back, else CTRL-MISSING); a CONTROL write then sets the T2
        TX_WATERMARK, which is above TXQD, so TXWM rises while TXEMPTY stays 0
        and no other source is selected. STATUS must show TXWM=0 before and
        TXWM=1 after, both with TXEMPTY=0 (else CTRL-MISSING).
        """
        tx_wm, rx_wm, words, _, _ = _L1_STATES["T2"]
        tag = f"TXWM-en{en}"
        ev = EVT_TXWM if en else 0
        ctrl = _CTRL_BASE & ~CTRL_RX_WM | ((rx_wm << _CTRL_RX_WM_LSB) & CTRL_RX_WM)
        self._window(False)
        await self._clean()
        await self._set_ev(0)
        await self.ops.wr(CONTROL, ctrl)
        for w in range(words):
            await self.ops.push_tx(0x6600_0000 | w)
        self._window(True)
        await self._set_ev(ev)
        steps = [await self._src_sample("before", "TXWM")]
        await self.ops.wr(CONTROL, ctrl | (tx_wm << _CTRL_TX_WM_LSB))
        steps.append(await self._src_sample("after", "TXWM"))
        st0, st1 = steps[0][1], steps[1][1]
        if (st0.txwm, st0.txempty, st1.txwm, st1.txempty) != (0, 0, 1, 0):
            self._ctrl_missing(
                "CTRL-SPI-EVENT-SRC",
                f"{tag}: TXWM=0 then 1 with TXEMPTY=0 needed ({st0.fmt()} then {st1.fmt()})",
            )
        self._src_grade(tag, steps, f"tx_wm={tx_wm} txqd={st1.txqd}")
        await self._release(_FAM_EVENT)
        self._window(False)

    async def _l1_src_steps(self) -> None:
        """The source level changes the state reads do not reach, each graded on its own."""
        await self._l1_rxwm_fall(1)
        await self._l1_rxwm_fall(0)
        await self._l1_ready_off()
        await self._l1_txwm_rise(1)
        await self._l1_txwm_rise(0)
        self._window(True)

    async def _leg_l1(self) -> None:
        for pass_ev in (_EV_FIFO_ALL, 0):
            for name in ["F", *self.draw["state_order"]]:
                await self._l1_fifo_state(name, pass_ev)
            await self._set_ev(pass_ev)
            await self._clean()

        # TXEMPTY only, with the mask step.
        await self._clean()
        await self.ops.wr(CONTROL, _CTRL_BASE)
        await self._set_ev(EVT_TXEMPTY)
        await self._state_read("TXEMPTY-only", {"TXEMPTY": 1})
        await self._set_ev(0)
        await self._state_read("TXEMPTY-mask", {"TXEMPTY": 1}, mask_step=1)
        await self._set_ev(EVT_TXEMPTY)
        await self.ops.push_tx(0x2200_0000)
        await self._state_read("TXEMPTY-word", {"TXEMPTY": 0})
        await self._segment(command_word(3, direction=DIR_TX))
        await self._state_read("TXEMPTY-sent", {"TXEMPTY": 1})

        # RXFULL only, then the same sequence with EVENT_ENABLE=0.
        await self._l1_rxfull_seq(EVT_RXFULL)
        await self._l1_rxfull_seq(0)

        # IDLE level.
        await self._clean()
        await self.ops.wr(CONTROL, _CTRL_BASE)
        await self._set_ev(EVT_IDLE)
        await self._state_read("IDLE-idle", {"IDLE": 1})
        mark = self.pads.mark()
        await self._stall_head(0x3300_0001)
        await self._state_read("IDLE-active", {"IDLE": 0})
        await self.ops.push_tx(0x3300_0000)
        await self.ops.wait_segment_done(self.pads, mark, bound_clks=_SEG_BOUND_CLKS)
        await self._state_read("IDLE-done", {"IDLE": 1})

        # READY level.
        await self._clean()
        await self.ops.wr(CONTROL, _CTRL_BASE)
        await self._set_ev(EVT_READY)
        await self._state_read("READY-ready", {"READY": 1})
        accepted = await self._l1_ready_low()
        self.logger.info("INFO-L1-READY LOG seed=%d accepted=%d", self.seed, accepted)
        await self._state_read("READY-low", {"READY": 0})
        await self._set_ev(0)
        await self._state_read("READY-low-masked", {"READY": 0})
        await self._set_ev(EVT_READY)
        await self.ops.push_tx(0x4400_0000)
        await self._idle_done("READY leg")
        await self._state_read("READY-done", {"READY": 1})

        await self._l1_src_steps()
        await self._l1_line_walk()

    async def _l1_line_walk(self) -> None:
        for i in self.draw["walk_order"]:
            first_ctl = i in (0, 1, 2)
            self._window(not first_ctl)
            await self._clean()
            await self._set_ev(0)
            await self.ops.wr(INTR_ENABLE, i)
            for n, (state, ev, err) in enumerate(_WALK):
                control = state == "none" and i in (0, 1, 2)
                if n:
                    self._window(not control)
                    if state == "error":
                        await self.ops.wr(INTR_TEST, INTR_ERROR)
                    elif state == "both":
                        await self._set_ev(EVT_TXEMPTY)
                    elif state == "event":
                        await self.ops.wr(INTR_STATE, INTR_ERROR)
                    else:
                        await self._set_ev(0)
                ist = await (self.ops.rd(INTR_STATE) if control else self._graded_rd(INTR_STATE))
                pic = await self._pic14()
                expect = (ev & int(bool(i & _IE_EVENT))) | (err & int(bool(i & _IE_ERROR)))
                got_state = (int(bool(ist & INTR_SPI_EVENT)), int(bool(ist & INTR_ERROR)))
                values = (
                    f"intr_en={i} state={state} pic14={pic} expect={expect} "
                    f"intr_state=0x{ist & INTR_STATE_MASK:x} expect_state=0x{(ev << 1) | err:x}"
                )
                ok = pic == expect and got_state == (ev, err)
                if control:
                    self.logger.info("CTRL-SPI-LINE LOG seed=%d %s", self.seed, values)
                    if not ok:
                        self._ctrl_missing("CTRL-SPI-LINE", values)
                else:
                    self._grade("CHK-SPI-LINE", ok, f"walk=1 {values}")
                await self._release(_FAM_WALK)
        self.intr_en = self.draw["I"]
        await self.ops.wr(INTR_ENABLE, self.intr_en)
        self._window(True)

    # ---- L2 ---------------------------------------------------------------
    async def _inject(self, kind: str, *, csid: int | None = None) -> None:
        """One error injection; every COMMAND write except the CMDBUSY one waits for READY=1."""
        ctx = await self._inject_setup(kind, csid=csid)
        await self._inject_step(kind)
        await self._inject_restore(kind, ctx)

    async def _inject_setup(self, kind: str, *, csid: int | None = None) -> int:
        """Bring the core to the point where one DUT access raises ``kind``.

        Returns the CONTROL value that the CMDINVAL restore writes back (0 for
        the other kinds).
        """
        ctrl = 0
        if kind == "CSIDINVAL":
            await self.ops.wr(CSID, self.draw["csid_v"] if csid is None else csid)
            await self.ops.wait_ready()
        elif kind == "CMDINVAL":
            ctrl = await self.ops.rd(CONTROL)
            await self.ops.wr(CONTROL, ctrl & ~CTRL_SPIEN)
            await self.ops.wait_ready()
        elif kind == "UNDERFLOW":
            await self.ops.poll_status(
                lambda s: s.rxempty == 1 and s.active == 0, 2_000, "RXEMPTY=1 and ACTIVE=0"
            )
        elif kind == "OVERFLOW":
            for _ in range(_FILL_LIMIT):
                st = await self.ops.read_status()
                if st.txfull:
                    break
                await self.ops.wr(TXDATA, 0x5500_0000)
            else:
                self._ctrl_missing(
                    "CTRL-SPI-ERR-KIND", f"TXFULL=0 after {_FILL_LIMIT} TXDATA writes"
                )
        elif kind == "CMDBUSY":
            await self._l1_ready_low()
        else:
            raise ValueError(kind)
        return ctrl

    async def _inject_step(self, kind: str) -> None:
        """The one DUT access that raises ``kind`` after ``_inject_setup``."""
        if kind == "CSIDINVAL":
            await self.ops.wr(COMMAND, _CMD_DUMMY)
        elif kind == "CMDINVAL":
            await self.ops.wr(COMMAND, command_word(0, speed=_SPEED_RESERVED))
        elif kind == "UNDERFLOW":
            await self.ops.rd(RXDATA)
        elif kind == "OVERFLOW":
            await self.ops.wr(TXDATA, 0x5500_0000)
        elif kind == "CMDBUSY":
            await self.ops.wr(COMMAND, _CMD_DUMMY)
        else:
            raise ValueError(kind)

    async def _inject_restore(self, kind: str, ctrl: int) -> None:
        """Undo the set-up of ``kind``: CSID back to 0, or the CMDINVAL flush.

        Housekeeping: the graded window is closed while it runs, so the CONTROL
        write that restores SPIEN after the CMDINVAL flush arms no SPIEN cell.
        """
        was = self._win
        self._window(False)
        if kind == "CSIDINVAL":
            await self.ops.wr(CSID, 0)
        elif kind == "CMDINVAL":
            await self.ops.sw_rst()
            await self.ops.poll_status(
                lambda s: s.cmdqd == 0 and s.active == 0, 2_000, "CMDINVAL flush: CMDQD=0"
            )
            await self.ops.wr(CONTROL, ctrl)
        self._window(was)

    async def _inject_cmdinval(self) -> None:
        """CMDINVAL: a reserved-SPEED COMMAND written with SPIEN=0, then the SW_RST helper.

        SPIEN=0 holds the command in the queue and SW_RST clears the queue, so
        the core never pops a reserved speed. ERROR_STATUS is a register and
        keeps CMDINVAL across SW_RST. CONTROL returns to its value before the
        injection once CMDQD reads 0.
        """
        await self._inject("CMDINVAL")

    async def _kind_entry(self) -> tuple[int, int]:
        await self._clean()
        await self.ops.wr(INTR_ENABLE, 0)
        await self._set_ev(0)
        es = await self.ops.rd(ERROR_STATUS)
        ie = int(bool(await self.ops.rd(INTR_STATE) & INTR_ERROR))
        if es or ie:
            self._ctrl_missing(
                "CTRL-SPI-ERR-KIND",
                f"ERROR_STATUS=0x{es:02x} INTR_STATE.ERROR={ie} after the clean state",
            )
        return es, ie

    async def _l2_single(self, kind: str, csid0_es: int) -> None:
        bit = _KIND_BIT[kind]
        self._window(False)
        _, ie0 = await self._kind_entry()
        self._window(True)
        await self._inject(kind)
        await self._poll_reg(ERROR_STATUS, bit, f"{kind}: own ERROR_STATUS bit")
        es = await self._graded_rd(ERROR_STATUS)
        self.logger.info(
            "CTRL-SPI-ERR-OWN LOG seed=%d kind=%s err_status=0x%02x own_bit=0x%02x",
            self.seed,
            kind,
            es,
            bit,
        )
        ie1 = int(bool(await self.ops.rd(INTR_STATE) & INTR_ERROR))
        self.kind_intr[kind] = ie1
        if kind == "CSIDINVAL":
            self._grade(
                "CHK-SPI-CSID-RANGE",
                es == ERR_CSIDINVAL and ie1 == 1,
                f"csid=0x{self.draw['csid_v']:08x} err_status=0x{es:02x} "
                f"expect=0x{ERR_CSIDINVAL:02x} intr_error={ie1} "
                f"control_csid0_err_status=0x{csid0_es:02x}",
            )
        await self.ops.wr(ERROR_STATUS, bit)
        es2 = await self.ops.rd(ERROR_STATUS)
        ie2 = int(bool(await self.ops.rd(INTR_STATE) & INTR_ERROR))
        if es2 & ERR_STATUS_MASK:
            self._ctrl_missing(
                "CTRL-SPI-ERR-W1C", f"kind={kind} err_status=0x{es2:02x} after its W1C"
            )
        await self.ops.wr(INTR_STATE, INTR_ERROR)
        ie3 = int(bool(await self.ops.rd(INTR_STATE) & INTR_ERROR))
        self._grade(
            "CHK-SPI-ERR-KIND",
            (ie1, ie2, ie3) == (1, 1, 0) and (es & ERR_STATUS_MASK) == bit,
            f"kind={kind} intr_error={ie1} after_status_w1c={ie2} after_intr_w1c={ie3} "
            f"control_intr_error_before={ie0} err_status=0x{es & ERR_STATUS_MASK:02x} "
            f"expect_err_status=0x{bit:02x} err_status_rsvd=0x{es & ~ERR_STATUS_MASK:x} "
            f"err_status_after_w1c=0x{es2 & ERR_STATUS_MASK:02x}",
        )
        await self._release(_FAM_ERR)
        if kind == "CMDBUSY":
            self._window(False)
            await self.ops.push_tx(0x6600_0000)
            await self._idle_done("CMDBUSY release")
            self._window(True)

    async def _l2_csid1(self) -> None:
        self._window(False)
        await self._kind_entry()
        await self._inject("CSIDINVAL", csid=1)
        es = 0
        for _ in range(16):
            es = await self.ops.rd(ERROR_STATUS)
            if es & ERR_CSIDINVAL:
                break
        st = await self.ops.read_status()
        ie = int(bool(await self.ops.rd(INTR_STATE) & INTR_ERROR))
        self.logger.info(
            "INFO-SPI-CSID1 LOG seed=%d csid=0x1 err_status=0x%02x intr_error=%d active=%d cmdqd=%d "
            "reason=the OT spi_host theory of operation says CSID is ignored at NumCS=1 and "
            "also that a CSID >= NumCS is CSIDINVAL",
            self.seed,
            es,
            ie,
            st.active,
            st.cmdqd,
        )
        await self._clean()
        self._window(True)

    async def _l2_accumulate(self, kinds: list[str]) -> int:
        """Inject ``kinds`` in order with the SW_RST helper after each; returns the OR of bits.

        The clean state and the SW_RST helper run with the graded window closed.
        """
        await self._clean()
        bits = 0
        for k in kinds:
            await self._inject(k)
            await self._sw_rst()
            bits |= _KIND_BIT[k]
        return bits

    async def _leg_l2(self) -> None:
        d = self.draw
        # Control for CSID-RANGE: a COMMAND with CSID=0 sets no error bit.
        self._window(False)
        await self._kind_entry()
        await self._segment(_CMD_DUMMY)
        csid0_es = await self.ops.rd(ERROR_STATUS)
        self.logger.info("CTRL-SPI-CSID0 LOG seed=%d err_status=0x%02x", self.seed, csid0_es)
        if csid0_es:
            self._ctrl_missing(
                "CTRL-SPI-CSID0", f"ERROR_STATUS=0x{csid0_es:02x} after a COMMAND with CSID=0"
            )
        self._window(True)

        for kind in d["kind_order"]:
            await self._l2_single(kind, csid0_es)
            if kind == "CSIDINVAL":
                await self._l2_csid1()

        # Accumulation and the drawn clear mask.
        kinds = [d["cmd_kind"], *d["ud_order"][: d["depth"] - 1]]
        expect_old = await self._l2_accumulate(kinds)
        old = await self.ops.rd(ERROR_STATUS)
        mask = d["clear_mask"]
        hit, kept = mask & expect_old, expect_old & ~mask
        if not (hit and kept):
            self._ctrl_missing(
                "CTRL-SPI-ERR-MASK", f"clear mask 0x{mask:02x} hit=0x{hit:02x} kept=0x{kept:02x}"
            )
        await self.ops.wr(ERROR_STATUS, mask)
        got = await self.ops.rd(ERROR_STATUS)
        self._grade(
            "CHK-SPI-ERR-MASK",
            old == expect_old and got == kept,
            f"kinds={','.join(kinds)} old=0x{old:02x} expect_old=0x{expect_old:02x} "
            f"mask=0x{mask:02x} hit=0x{hit:02x} kept=0x{kept:02x} got=0x{got:02x} "
            f"expect=0x{kept:02x}",
        )
        await self._release(_FAM_ERR)

        # A write of 0 clears no bit.
        expect = await self._l2_accumulate([d["cmd_kind"], "UNDERFLOW", "OVERFLOW"])
        await self.ops.wr(ERROR_STATUS, 0)
        # Control: the write of 0 landed (a non-OKAY write response raises in
        # ops.wr), so the readback below grades a write the DUT took.
        self.logger.info("CTRL-ZERO-WR LOG seed=%d reg=ERROR_STATUS data=0x0 bresp=OKAY", self.seed)
        got = await self.ops.rd(ERROR_STATUS)
        self._grade(
            "CHK-SPI-ERR-MASK",
            got == expect,
            f"zero_write=1 cmd_kind={d['cmd_kind']} got=0x{got:02x} expect=0x{expect:02x}",
        )
        await self._release(_FAM_ERR)
        await self._clean()

        await self._l2_masked()
        await self._l2_cmdbusy0()

    async def _l2_masked(self) -> None:
        """The masked kind: ERROR_STATUS holds its own bit alone and INTR_STATE.ERROR stays 0.

        Control: ERROR_STATUS and INTR_STATE.ERROR read 0 at entry
        (_kind_entry), ERROR_ENABLE reads back with only the kind's bit clear,
        and the unmasked twin of the same kind in the single-kind loop set
        INTR_STATE.ERROR. The graded window is open from the access that
        raises the kind to the INTR_STATE read and its check; the set-up and
        the restore run with it closed.
        """
        self._window(False)
        kind = self.draw["masked_kind"]
        bit = _KIND_BIT[kind]
        es0, ie0 = await self._kind_entry()
        twin_ie = self.kind_intr.get(kind)
        if twin_ie != 1:
            self._ctrl_missing(
                "CTRL-SPI-ERR-MASK", f"masked kind={kind} unmasked twin intr_error={twin_ie}"
            )
        een_mask = _R.mask32("ERROR_ENABLE")
        een_exp = _ERR_EN_ALL & ~bit
        await self.ops.wr(ERROR_ENABLE, een_exp)
        een = await self.ops.rd(ERROR_ENABLE)
        if not field_compare(een, een_exp, een_mask).ok:
            self._ctrl_missing(
                "CTRL-SPI-ERR-MASK",
                f"masked kind={kind} ERROR_ENABLE=0x{een & een_mask:02x} "
                f"expected 0x{een_exp:02x} before the injection",
            )
        ctrl = await self._inject_setup(kind)
        self._window(True)
        await self._inject_step(kind)
        es = 0
        for _ in range(_POLL_READS):
            es = await self.ops.rd(ERROR_STATUS)
            if es & bit:
                break
        values = (
            f"masked=1 kind={kind} error_enable=0x{een & een_mask:02x} "
            f"expect_error_enable=0x{een_exp:02x} err_status=0x{es & ERR_STATUS_MASK:02x} "
            f"expect_err_status=0x{bit:02x} err_status_rsvd=0x{es & ~ERR_STATUS_MASK:x}"
        )
        if not es & bit:
            self._fail("CHK-SPI-ERR-MASK", f"{values} own_bit_reads={_POLL_READS} own_bit=0")
        ie = int(bool(await self._graded_rd(INTR_STATE) & INTR_ERROR))
        self._grade(
            "CHK-SPI-ERR-MASK",
            (es & ERR_STATUS_MASK) == bit and ie == 0,
            f"{values} intr_error={ie} expect_intr_error=0 "
            f"control_err_status_before=0x{es0:02x} control_intr_error_before={ie0} "
            f"control_twin_intr_error={twin_ie}",
        )
        await self._release(_FAM_ERR)
        self._window(False)
        await self._inject_restore(kind, ctrl)
        await self.ops.wr(ERROR_ENABLE, _ERR_EN_ALL)
        await self._clean()

    async def _l2_cmdbusy0(self) -> None:
        """CHK-SPI-CMDBUSY0; the set-up and the release run with the graded window closed."""
        self._window(False)
        await self._clean()
        await self.ops.wr(CONTROL, _CTRL_BASE & ~CTRL_SPIEN)
        await self.ops.wr(ERROR_ENABLE, _ERR_EN_ALL)
        self._window(True)
        accepted = 0
        control_busy = 0
        while True:
            st = await self._graded_status()
            if not st.ready and not st.active:
                if accepted < 1:
                    self._ctrl_missing(
                        "CTRL-SPI-CMDBUSY0",
                        f"READY=0 before any accepted COMMAND write ({st.fmt()})",
                    )
                break
            if not st.ready:
                self._ctrl_missing(
                    "CTRL-SPI-CMDBUSY0", f"READY=0 with ACTIVE=1 while SPIEN=0 ({st.fmt()})"
                )
            if accepted >= _READY_ACCEPT_LIMIT:
                self._ctrl_missing(
                    "CTRL-SPI-CMDBUSY0",
                    f"READY=1 after {accepted} accepted COMMAND writes ({st.fmt()})",
                )
            await self.ops.wr(COMMAND, _CMD_DUMMY)
            accepted += 1
            control_busy |= await self.ops.rd(ERROR_STATUS) & ERR_CMDBUSY
        mark = self.pads.mark()
        await self.ops.wr(COMMAND, _CMD_DUMMY)
        es = 0
        for _ in range(_POLL_READS):
            es = await self.ops.rd(ERROR_STATUS)
            if es & ERR_CMDBUSY:
                break
        self._grade(
            "CHK-SPI-CMDBUSY0",
            (es & ERR_STATUS_MASK) == ERR_CMDBUSY and not control_busy and st.cmdqd == accepted,
            f"writes={accepted} error_enable=0x{_ERR_EN_ALL:02x} ready={st.ready} "
            f"active={st.active} cmdqd={st.cmdqd} accepted={accepted} cmdbusy={int(bool(es & ERR_CMDBUSY))} "
            f"control_cmdbusy={int(bool(control_busy))} err_status=0x{es & ERR_STATUS_MASK:02x} "
            f"expect_err_status=0x{ERR_CMDBUSY:02x} err_status_rsvd=0x{es & ~ERR_STATUS_MASK:x}",
        )
        await self._release(_FAM_ERR | SPI_CSR_IRQ_FAM_QF)
        self._window(False)
        await self.ops.wr(ERROR_STATUS, ERR_CMDBUSY)
        await self.ops.wr(CONTROL, _CTRL_BASE)
        await self.pads.wait_windows(accepted, mark, _SEG_BOUND_CLKS)
        await self._idle_done("CMDBUSY0 release")
        await self._clean()

    # ---- L3 ---------------------------------------------------------------
    async def _strobe_cell(self, off: int, strb: int) -> None:
        """One strobe cell. The set-up and the entry reads run with the graded window
        closed; it opens before the 8-byte write and closes after the cell's checks
        (at the TXDATA pair, before the segment that empties the queue).
        """
        (lo_name, lo_addr, lo_mask, lo_w1c), (hi_name, hi_addr, hi_mask, hi_w1c) = _STRB_PAIRS[off]
        self._window(False)
        await self._clean()
        await self.ops.wr(CONTROL, _CTRL_BASE)
        await self.ops.write_configopts(0)
        await self.ops.wr(CSID, 0)
        await self.ops.wr(ERROR_ENABLE, _ERR_EN_ALL)
        await self.ops.wr(INTR_ENABLE, 0)
        await self._set_ev(0)
        model = {
            "INTR_STATE": 0,
            "INTR_ENABLE": 0,
            "CONFIGOPTS": 0,
            "CSID": 0,
            "ERROR_ENABLE": _ERR_EN_ALL,
            "ERROR_STATUS": 0,
            "EVENT_ENABLE": 0,
        }
        if off == _OFF_INTR:
            await self.ops.wr(INTR_TEST, INTR_ERROR)
            model["INTR_STATE"] = INTR_ERROR
        elif off == _OFF_ERR_STATUS:
            await self._inject_cmdinval()
            es = await self._poll_reg(
                ERROR_STATUS, ERR_CMDINVAL, "CMDINVAL before the strobed write"
            )
            if es != ERR_CMDINVAL:
                self._ctrl_missing(
                    "CTRL-SPI-STRB",
                    f"ERROR_STATUS=0x{es:02x} before the strobed write, "
                    f"expected 0x{ERR_CMDINVAL:02x}",
                )
            model["ERROR_STATUS"] = ERR_CMDINVAL
        tx = off == _OFF_TXDATA
        st0 = await self.ops.read_status()
        if tx and (st0.active or st0.txqd or st0.rxqd):
            self._ctrl_missing(
                "CTRL-SPI-STRB", f"pair 0x{off:02x} needs ACTIVE=0 and empty FIFOs ({st0.fmt()})"
            )
        lo_old = None if tx else await self.ops.rd(lo_addr)
        hi_old = await self.ops.rd(hi_addr)
        for name, got, mask in ((lo_name, lo_old, lo_mask), (hi_name, hi_old, hi_mask)):
            if got is not None and not field_compare(got, model[name], mask).ok:
                self._ctrl_missing(
                    "CTRL-SPI-STRB",
                    f"off=0x{off:02x} {name}=0x{got:08x} before the cell, expected "
                    f"0x{model[name]:08x} on mask 0x{mask:08x}",
                )
        lo_data, hi_data = self.draw["strb_data"][(off, strb)]
        empty = tx and strb == _STRB_HIGH_ONLY
        acc_cell = not empty and off != _OFF_ERR_STATUS
        pre = (0, 0)
        if empty:
            pre = await self._strobe_empty_entry()
        elif acc_cell:
            es0 = await self.ops.rd(ERROR_STATUS)
            if es0 & ERR_ACCESSINVAL:
                self._ctrl_missing(
                    "CTRL-SPI-STRB",
                    f"CHK-SPI-STRB-ACCESSINVAL off=0x{off:02x} strb=0x{strb:02x} "
                    f"ERROR_STATUS=0x{es0 & ERR_STATUS_MASK:02x} before the write, "
                    "ACCESSINVAL expected 0",
                )
        self._window(True)
        resp = await self.ops.wr_strobed64(_SPI_BASE + off, (hi_data << 32) | lo_data, strb)
        lo_new = None if tx else await self.ops.rd(lo_addr)
        hi_new = await self.ops.rd(hi_addr)

        def expect(name: str, data: int, w1c: bool, strobed: bool) -> int:
            if not strobed:
                return model[name]
            return model[name] & ~data if w1c else data

        exp_hi = expect(hi_name, hi_data, hi_w1c, bool(strb & 0xF0))
        fc_hi = field_compare(hi_new, exp_hi, hi_mask)
        ok = resp == 0 and fc_hi.ok
        lo_txt = "lo=- expect_lo=- lo_mask=-"
        if not tx:
            exp_lo = expect(lo_name, lo_data, lo_w1c, bool(strb & 0x0F))
            fc_lo = field_compare(lo_new, exp_lo, lo_mask)
            ok = ok and fc_lo.ok
            lo_txt = (
                f"lo=0x{lo_new & lo_mask:08x} expect_lo=0x{exp_lo & lo_mask:08x} "
                f"lo_mask=0x{lo_mask:08x} lo_rsvd=0x{fc_lo.rsvd:x}"
            )
        self._grade(
            "CHK-SPI-STRB",
            ok,
            f"off=0x{off:02x} strb=0x{strb:02x} resp={'OKAY' if resp == 0 else resp} "
            f"{lo_txt} hi=0x{hi_new & hi_mask:08x} expect_hi=0x{exp_hi & hi_mask:08x} "
            f"hi_mask=0x{hi_mask:08x} hi_rsvd=0x{fc_hi.rsvd:x} pair={lo_name},{hi_name}",
        )
        if empty:
            await self._strobe_empty_check(
                pre,
                resp == 0 and fc_hi.ok,
                f"off=0x{off:02x} strb=0x{strb:02x} resp={'OKAY' if resp == 0 else resp} "
                f"{hi_name.lower()}_landed={int(fc_hi.ok)} {hi_name.lower()}=0x{hi_new & hi_mask:08x} "
                f"{hi_name.lower()}_before=0x{hi_old & hi_mask:08x}",
                st0.txqd,
            )
        elif acc_cell:
            es = await self.ops.rd(ERROR_STATUS)
            acc = int(bool(es & ERR_ACCESSINVAL))
            self._grade(
                "CHK-SPI-STRB-ACCESSINVAL",
                acc == 0,
                f"off=0x{off:02x} strb=0x{strb:02x} accessinval={acc} expect_accessinval=0 "
                f"control_accessinval_before=0 err_status=0x{es & ERR_STATUS_MASK:02x}",
            )
        txqd_after = None
        if tx:
            txqd_after = await self._strobe_tx(strb, st0.txqd)
        if strb == 0xFF:
            hi_changed = (hi_new ^ hi_old) & hi_mask
            lo_changed = txqd_after != st0.txqd if tx else (lo_new ^ lo_old) & lo_mask
            self._grade(
                "CHK-SPI-STRB-CTRL",
                bool(hi_changed and lo_changed),
                f"off=0x{off:02x} strb=0xFF both_changed={int(bool(hi_changed and lo_changed))}",
            )
        await self._release(_FAM_STRB)
        self._window(False)

    async def _strobe_empty_entry(self) -> tuple[int, int]:
        """ERROR_STATUS and INTR_STATE before the empty-half write; returns both reads.

        The SPI clean state at the start of the cell wrote 1 to every
        ERROR_STATUS bit, ACCESSINVAL included. Both reads run with the graded
        window closed (cell set-up).
        """
        es = await self.ops.rd(ERROR_STATUS)
        ist = await self.ops.rd(INTR_STATE)
        if es & ERR_STATUS_MASK or ist & INTR_STATE_MASK:
            self._ctrl_missing(
                "CTRL-SPI-STRB",
                f"off=0x{_OFF_TXDATA:02x} strb=0x{_STRB_HIGH_ONLY:02x} "
                f"ERROR_STATUS=0x{es & ERR_STATUS_MASK:02x} "
                f"INTR_STATE=0x{ist & INTR_STATE_MASK:x} before the write, expected 0",
            )
        return es, ist

    async def _strobe_empty_check(
        self, pre: tuple[int, int], live: bool, head: str, txqd_before: int
    ) -> None:
        """CHK-SPI-STRB-EMPTY after the 0x28 write with strobe 0xF0.

        ``live`` is the strobed half's result (OKAY and the ERROR_ENABLE half
        landed), which CHK-SPI-STRB graded. STATUS and INTR_STATE are read and
        graded before the ERROR_STATUS read, so a FAIL on either stops the
        leaf before that read. The ERROR_STATUS read comes last: no SPI write
        runs between the strobed write and it.
        """
        st = await self.ops.read_status()
        ist = await self.ops.rd(INTR_STATE)
        values = (
            f"{head} txqd={st.txqd} expect_txqd={txqd_before} txempty={st.txempty} "
            f"intr_state=0x{ist & INTR_STATE_MASK:x} expect_intr_state=0x0 "
            f"control_err_status_before=0x{pre[0] & ERR_STATUS_MASK:02x} "
            f"control_intr_state_before=0x{pre[1] & INTR_STATE_MASK:x}"
        )
        if not (live and st.txqd == txqd_before and st.txempty == 1 and not ist & INTR_STATE_MASK):
            self._fail("CHK-SPI-STRB-EMPTY", f"{values} accessinval=-")
        es = await self._graded_rd(ERROR_STATUS)
        acc = int(bool(es & ERR_ACCESSINVAL))
        self._grade(
            "CHK-SPI-STRB-EMPTY",
            acc == 0,
            f"{values} accessinval={acc} expect_accessinval=0 "
            f"err_status=0x{es & ERR_STATUS_MASK:02x}",
        )

    async def _strobe_tx(self, strb: int, txqd_before: int) -> int:
        """Grade the TXDATA half by TXQD; return TXQD after the strobed write."""
        if strb & 0x0F:
            st = await self.ops.poll_status(
                lambda s: s.txqd == 1, 2_000, "TXQD=1 after TXDATA half"
            )
        else:
            st = await self.ops.read_status()
        exp_qd = txqd_before + (1 if strb & 0x0F else 0)
        exp_empty = 0 if strb & 0x0F else 1
        # The segment that empties the queue is housekeeping of the cell: the
        # graded window closes before it, so its TXDATA write is no strobe cell.
        self._window(False)
        mark = self.pads.mark()
        await self.ops.issue_command(command_word(3, direction=DIR_TX))
        if not strb & 0x0F:
            await self.ops.push_tx(0x7700_0000)
        await self.ops.wait_segment_done(self.pads, mark, bound_clks=_SEG_BOUND_CLKS)
        after = await self.ops.read_status()
        self._grade(
            "CHK-SPI-STRB-TX",
            st.txqd == exp_qd
            and st.txempty == exp_empty
            and after.txempty == 1
            and after.txqd == 0,
            f"strb=0x{strb:02x} txqd_before={txqd_before} txqd_after={st.txqd} "
            f"expect_txqd={exp_qd} txempty={st.txempty} "
            f"txempty_after_segment={after.txempty} txqd_after_segment={after.txqd}",
        )
        await self._sw_rst()
        return st.txqd

    async def _leg_l3(self) -> None:
        for off in self.draw["pair_order"]:
            for strb in self.draw["strobe_order"][off]:
                await self._strobe_cell(off, strb)
        await self._clean()
        await self.ops.wr(CONTROL, _CTRL_BASE)
        await self.ops.write_configopts(_CFG_BASE)

    # ---- L4 ---------------------------------------------------------------
    async def _leg_l4(self) -> None:
        await self._l4_swrst()
        await self._l4_spien()
        await self._l4_cmdinval_spien1()

    async def _l4_swrst(self) -> None:
        sw = self.draw["swrst"]
        armed = {
            "CONFIGOPTS": (CONFIGOPTS, sw["configopts"]),
            "ERROR_ENABLE": (ERROR_ENABLE, sw["error_enable"]),
            "EVENT_ENABLE": (EVENT_ENABLE, sw["event_enable"]),
            "CONTROL": (CONTROL, sw["control"]),
        }
        self._window(False)
        await self._clean()
        await self.ops.write_configopts(sw["configopts"])
        await self.ops.wr(ERROR_ENABLE, sw["error_enable"])
        await self._set_ev(sw["event_enable"])
        await self.ops.wr(CONTROL, sw["control"])
        nonreset = 0
        for name, (addr, value) in armed.items():
            got = await self.ops.rd(addr)
            rst = _R.reset32(name)
            nonreset += int(value != rst)
            self.logger.info(
                "INFO-L4-SWRST-ARM LOG seed=%d reg=%s value=0x%08x read=0x%08x reset=0x%08x",
                self.seed,
                name,
                value,
                got,
                rst,
            )
        if nonreset != len(armed):
            self._ctrl_missing(
                "CTRL-SPI-SWRST", f"{len(armed) - nonreset} armed L4 values equal the reset value"
            )
        cpol = (sw["configopts"] >> _R.field_lsb("CONFIGOPTS", "cpol")) & 1
        self.pads.set_idle_level(cpol)
        mark = self.pads.mark()
        self._window(True)
        await self.ops.issue_command(command_word(4 * _SWRST_SEG_WORDS - 1, direction=DIR_TX))
        for w in range(_SWRST_SEG_WORDS + sw["extra"]):
            await self.ops.push_tx(0x8800_0000 | w)
        edges = await self.pads.wait_leading_edges(sw["t"], mark, _SEG_BOUND_CLKS)
        before = await self.ops.read_status()
        await self.ops.wr(CONTROL, sw["control"] | CTRL_SW_RST)
        self.logger.info(
            "INFO-L4-SWRST-POINT LOG seed=%d t=%d edges=%d cs_low=%d %s",
            self.seed,
            sw["t"],
            edges,
            int(self.pads.cs_low()),
            before.fmt(),
        )
        if not before.active and before.txqd + before.rxqd == 0:
            self._ctrl_missing("CTRL-SPI-SWRST", f"no work at the SW_RST point ({before.fmt()})")
        hold = int(bool(await self._graded_rd(CONTROL) & CTRL_SW_RST))
        empty = await self.ops.poll_status(
            lambda s: s.txempty == 1 and s.rxempty == 1, 2_000, "SW_RST: TXEMPTY=1 and RXEMPTY=1"
        )
        # CONTROL is graded from a read taken while SW_RST is held and the
        # FIFOs are empty: the release write below rewrites every CONTROL
        # field, so a read after it cannot show a field that SW_RST cleared.
        fc = field_compare(
            await self._graded_rd(CONTROL), sw["control"] | CTRL_SW_RST, _R.mask32("CONTROL")
        )
        self.logger.info(
            "INFO-L4-SWRST-REG LOG seed=%d reg=CONTROL held %s", self.seed, fc.fields()
        )
        kept = [fc.ok]
        await self.ops.wr(CONTROL, sw["control"])
        # CONTROL.SW_RST is sw = rw (spi_controller.rdl:78-86): the release write of 0 reads back 0.
        rel_swrst = int(bool(await self._graded_rd(CONTROL) & CTRL_SW_RST))
        rel = await self.ops.read_status()
        for name, (addr, value) in armed.items():
            if name == "CONTROL":
                continue
            fc = field_compare(await self.ops.rd(addr), value, _R.mask32(name))
            self.logger.info(
                "INFO-L4-SWRST-REG LOG seed=%d reg=%s %s", self.seed, name, fc.fields()
            )
            kept.append(fc.ok)
        await self.ops.wait_ready()
        wins = await self._segment(command_word(sw["clean_len"], direction=DIR_DUMMY))
        clean = wins[0].leading_edges
        exp = sw["clean_len"] + 1
        self._grade(
            "CHK-SPI-SWRST",
            hold == 1
            and empty.txempty == 1
            and empty.rxempty == 1
            and (rel.active, rel.txqd, rel.rxqd) == (0, 0, 0)
            and rel_swrst == 0
            and all(kept)
            and clean == exp,
            f"t={sw['t']} active_before={before.active} txqd_before={before.txqd} "
            f"rxqd_before={before.rxqd} hold_read={hold} release_read={rel_swrst} "
            f"txempty={empty.txempty} "
            f"rxempty={empty.rxempty} active={rel.active} txqd={rel.txqd} rxqd={rel.rxqd} "
            f"regs_kept={int(all(kept))} nonreset={nonreset} clean_cycles={clean}/{exp}",
        )
        await self._release(_FAM_SWRST)
        self._window(False)
        await self._clean()
        await self.ops.wr(CONTROL, _CTRL_BASE)
        await self.ops.write_configopts(_CFG_BASE)
        await self.ops.wr(ERROR_ENABLE, _ERR_EN_ALL)
        await self._set_ev(0)
        self.pads.set_idle_level(0)

    async def _l4_spien(self) -> None:
        lens = self.draw["spien_lens"]
        await self._clean()
        self._window(False)
        ref = await self._segment(command_word(max(lens), direction=DIR_DUMMY))
        t_seg = ref[0].end - ref[0].start
        self._window(True)
        await self.ops.wr(CONTROL, _CTRL_BASE & ~CTRL_SPIEN)
        accepted = 0
        for ln in lens:
            st = await self.ops.read_status()
            if not st.ready:
                break
            await self.ops.wr(COMMAND, command_word(ln, direction=DIR_DUMMY))
            accepted += 1
        hold_mark = self.pads.mark()
        st = await self._graded_status()
        self.logger.info(
            "INFO-L4-SPIEN LOG seed=%d accepted=%d cmdqd=%d t_seg=%d",
            self.seed,
            accepted,
            st.cmdqd,
            t_seg,
        )
        if accepted < 1:
            self._ctrl_missing("CTRL-SPI-SPIEN", "no COMMAND accepted with SPIEN=0")
        window = 4 * t_seg
        await ClockCycles(cocotb.top.clk_i, window)
        quiet_wins = self.pads.windows_since(hold_mark, complete_only=False)
        quiet_edges = self.pads.sck_edges_between(hold_mark.clk + 1, self.pads.now() + 1)
        pad_activity = len(quiet_wins) + len(quiet_edges) + int(self.pads.cs_low())
        run_mark = self.pads.mark()
        await self.ops.wr(CONTROL, _CTRL_BASE)
        wins = await self.pads.wait_windows(accepted, run_mark, _SEG_BOUND_CLKS)
        await self._idle_done("SPIEN release")
        cycles = [w.leading_edges for w in wins]
        exp = [ln + 1 for ln in lens[:accepted]]
        # vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/theory_of_operation.md:633:
        # "Before any commands are processed, the block must be enabled by writing
        # one to the CONTROL.SPIEN register." With SPIEN=0 from
        # the clean state no command starts, so STATUS.ACTIVE reads 0.
        self._grade(
            "CHK-SPI-SPIEN",
            st.cmdqd == accepted
            and st.active == 0
            and pad_activity == 0
            and cycles == exp
            and t_seg < window,
            f"n={len(lens)} accepted={accepted} cmdqd={st.cmdqd} active={st.active} t_seg={t_seg} "
            f"window_clk={window} pad_activity={pad_activity} "
            f"released_in_order={int(cycles == exp)} cycles={cycles} expect={exp}",
        )
        await self._release(_FAM_SPIEN)
        self._window(False)
        await self._clean()

    async def _l4_cmdinval_spien1(self) -> None:
        """A reserved-SPEED COMMAND with SPIEN=1 and a legal Tx COMMAND queued behind it."""
        rng = SepSeededRng(self.seed ^ _CMDINVAL_SALT)
        word = rng.getrandbits(32)
        n_bytes = rng.randrange(1, 5)
        await self._clean()
        self._window(False)
        await self.ops.wr(CONTROL, _CTRL_BASE)
        ref = await self._segment(command_word(8 * n_bytes - 1, direction=DIR_DUMMY))
        t_seg = ref[0].end - ref[0].start
        window = 4 * t_seg
        await self._idle_done("CMDINVAL reference")
        ctrl = await self.ops.rd(CONTROL)
        es0 = await self.ops.rd(ERROR_STATUS)
        ctrl_line = (
            f"control=0x{ctrl:08x} spien={int(bool(ctrl & CTRL_SPIEN))} error_status=0x{es0:08x}"
        )
        if not ctrl & CTRL_SPIEN or es0:
            self._ctrl_missing("CTRL-SPI-CMDINVAL-SPIEN1", ctrl_line)
        self.logger.info("CTRL-SPI-CMDINVAL-SPIEN1 PASS seed=%d %s", self.seed, ctrl_line)
        mark = self.pads.mark()
        await self.ops.wr(COMMAND, command_word(0, speed=_SPEED_RESERVED))
        await self.ops.push_tx(word)
        st_before = await self.ops.issue_command(command_word(n_bytes - 1, direction=DIR_TX))
        st_after = await self.ops.read_status()
        await ClockCycles(cocotb.top.clk_i, window)
        es = await self.ops.rd(ERROR_STATUS)
        st_pre = await self.ops.read_status()
        held_edges = len(self.pads.sck_edges_between(mark.clk + 1, self.pads.now() + 1))
        held_wins = len(self.pads.windows_since(mark, complete_only=False))
        # A host that runs the Tx command pops it at once; its sck edges show
        # that it was queued, and the check below fails on them.
        queued = st_after.cmdqd == st_before.cmdqd + 1 and st_after.txqd >= 1
        queued_line = (
            f"cmdqd_before={st_before.cmdqd} cmdqd_after={st_after.cmdqd} "
            f"txqd_after={st_after.txqd} sck_edges_before_w1c={held_edges}"
        )
        if not (queued or held_edges):
            self._ctrl_missing("CTRL-SPI-CMDINVAL-QUEUED", queued_line)
        self.logger.info("CTRL-SPI-CMDINVAL-QUEUED PASS seed=%d %s", self.seed, queued_line)
        self._grade(
            "CHK-SPI-CMDINVAL-SPIEN1",
            es == ERR_CMDINVAL and held_edges == 0 and t_seg > 0,
            f"error_status=0x{es:08x} expect=0x{ERR_CMDINVAL:08x} "
            f"sck_edges_before_w1c={held_edges} window_clk={window} t_seg={t_seg} "
            f"tx_bytes={n_bytes}",
        )
        set_open_value_leg_pass("spi_cmdinval_spien1", self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_open_value_leg_pass(None, self.logger)
        self.logger.info(
            "INFO-SPI-CMDINVAL-SPIEN1 LOG seed=%d tx_word=0x%08x tx_bytes=%d cs_windows_held=%d "
            "cmdqd_held=%d active_held=%d txqd_held=%d",
            self.seed,
            word,
            n_bytes,
            held_wins,
            st_pre.cmdqd,
            st_pre.active,
            st_pre.txqd,
        )
        # SW_RST empties the command queue while CMDINVAL still halts the core,
        # so the core never pops the reserved speed; ERROR_STATUS keeps CMDINVAL.
        await self._sw_rst()
        await self.ops.poll_status(
            lambda s: s.cmdqd == 0 and s.active == 0, 2_000, "CMDINVAL flush: CMDQD=0"
        )
        await self.ops.wr(ERROR_STATUS, ERR_STATUS_MASK)
        await self._clean()
