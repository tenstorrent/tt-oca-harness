# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Peripheral bridge and DMA fault latches: set, clear matrix, masks, re-trigger and races.

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense``, Verilator and
VCS. The X-free part of CHK-CTRL is graded on VCS, where a read that returns
an X bit fails at the AXI master; Verilator logs ``x_free=na``.

Contract (``hw/sys/sep/doc/interrupts.adoc``, sources 41 to 43;
``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl``,
``PERIPH_BUS_ERR_STATUS``, ``PERIPH_BUS_ERR_CLEAR``, ``DMA_BUS_ERR_STATUS``,
``DMA_BUS_ERR_CLEAR``; ``hw/sys/sep/doc/crypto.adoc``, "Single-Beat Access
Only"; ``vendor/lowRISC/opentitan/overlay/regs/secure_dma/regs/gen/adoc/secure_dma.adoc``,
``ERROR_CODE``, ``STATUS``):

* a CPU access to an in-extent hole of the HMAC, KMAC or OTBN register
  bridge answers SLVERR and latches the block bit of ``PERIPH_BUS_ERR_STATUS``
  (``periph_bus_err_e``: aes 0, hmac 1, kmac 2, otbn 3, csrng 4, edn 5, wdt 6,
  spi 7); source 43 (vector bit 42) is the OR of the bits;
* a write of 1 to the SPI host ``ALERT_TEST.fatal_fault`` raises the SPI host
  fatal alert, which latches the spi bit (``hw/sys/sep/doc/spi.adoc:101-104``).
  No specification sentence states the response of that write, so it is
  logged as ``INFO-RESP`` and not graded; the alert is one-shot,
  so a clear leaves the bit at 0. The alert pair on ``spi_alert_tx_probe_o``
  reads idle before the write and fired within ``SPI_ALERT_WIN`` clocks of its
  issue (``CTRL-SPI-ALERT-TX``, ``spi.adoc:101-104``), so the bit comes from the
  alert. The bit sets after the alert handshake: the
  leaf waits up to ``SPI_ALERT_WIN`` clocks after the write response for the
  bit on ``sep_ras_probe_o``, and the status read after the wait grades it;
* a partial write (a byte strobe that misses a byte the register owns) to an
  AES or watchdog register answers SLVERR and latches that block's bit alone
  (``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:410-414``); the register
  value after it is logged as ``INFO-PARTIAL-KEPT`` and not graded;
* an 8-byte write (AxSIZE 3) that strobes only the low word of a register
  pair sends the high word with no byte strobe; the AES, HMAC, KMAC, OTBN,
  watchdog and Secure DMA register bridges each store the low word and answer
  the high word OKAY with no store and no latch (``hw/sys/sep/doc/crypto.adoc``, Crypto Register-Bridge Faults;
  ``hw/sys/sep/doc/watchdog.adoc``, Bus Interface; ``hw/sys/sep/doc/dma.adoc:62``;
  ``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl``, ``PERIPH_BUS_ERR_STATUS``
  and ``DMA_BUS_ERR_STATUS.reg_path_err``);
* the vector bit of each of sources 41, 42 and 43 rises in the run
  (``hw/sys/sep/doc/interrupts.adoc:22-23`` "Bit ``i`` of that vector is PIC
  source ``i + 1``"; the rows of sources 41 at ``:237-243``, 42 at
  ``:245-250`` and 43 at ``:252-264``); the other vector bits that move in
  the clock of each rise are logged as ``INFO-SRC<n>-COINCIDENT`` and not
  graded, because no sentence states which bits stay still then;
* each ``PERIPH_BUS_ERR_CLEAR`` bit clears only its own block; both clear
  registers read 0;
* ``DMA_BUS_ERR_CLEAR.clr`` clears both DMA latches for a written 1 only;
* a non-OKAY response to a DMA source read sets ``ERROR_CODE.BUS_ERROR`` and
  ``STATUS.ERROR``, latches ``host_path_err`` alone and raises source 42
  (vector bit 41);
* a fault in the same cycle as the clear of its own latch still latches.

Hooks: the error inject ``smn_outbound_rd_slverr_i`` of the outbound responder
(``tb/sep_outbound_mbx.sv``) answers every source read of a DMA copy with
SLVERR; the outbound port taps ``PR-OUT`` and ``PR-OUT-RSP`` count the source
reads and their SLVERR responses; the read-only tap
``sep_cpu_ctrl_err_pulse_probe_o`` ([8:0] fault pulses, [17:9] clear pulses,
order aes, hmac, kmac, otbn, csrng, edn, wdt, dma reg_path, dma host_path) is
the anchor of the same-cycle coincidence; the read-only tap
``spi_alert_tx_probe_o`` is the SPI host ``fatal_fault`` alert pair. The pulse tap has no spi pair, so the
races run on hmac, kmac and otbn only. The races drive the clear write and
the faulting access concurrently on the CPU-LSU master and sweep the offset
between them: each trial measures the clock of both pulses and moves the
offset by their distance, inside a bounded range and number of trials.

The read-only tap ``sep_internal_interrupts_probe_o`` is watched on every
clock (``env/sep_bit_watch.pic_vector_watch``) for each rise of vector bits 40,
41 and 42 and the other bits that move in its clock.

Randomization (``SepSeededRng`` from the run seed): the block order of hmac,
kmac, otbn and spi, the sweep order of hmac, kmac and otbn, the hole offset of
each of those three blocks, the read-or-write choice of each re-fault, the
clear order of all PERIPH_BUS_ERR_STATUS bits, the 1 to 3 clear masks (each
with at least two set bits, one of them the bit of aes, csrng, edn or wdt), the
re-trigger blocks (the cleared one from hmac, kmac and otbn), the DMA source address inside the
fixed outbound window and the copy size; then the order of the AES and
watchdog partial writes and, for each, the byte range of the strobe (1 to 3
contiguous lanes of the register word that miss a byte the register owns) and
the non-zero data of each strobed byte. Both partial-write legs run in every
seed. Then the unbacked word of each of the five other blocks and the HMAC
hole word of the external read; then the zero-strobe legs draw the bridge
order, the non-zero value held in each high word and the non-zero value
written to each low word. The watchdog leg draws from its own stream of the
run seed: the exclusive-access ID and the value it writes, one ID per held
register and the held write values, and the word past the watchdog register
window.

The watchdog clock runs at ``WDT_CLK_RATIO`` core periods so that the
full-strobe write of the watchdog register, which crosses the register clock
domain crossing, completes well inside the AXI timeout. The watchdog stays
disabled (``WDOG_CTRL.enable`` reset 0).

Checkers:
  CHK-CTRL        status 0 after reset and after legal reads; vector 40..42 0.
  CHK-PARTIAL-WR  a partial write to ``AES.CTRL_AUX_REGWEN`` and to
                  ``WDT_TIMER.WDOG_BARK_THOLD`` answers SLVERR, raises the
                  fault pulse of that block, gives PERIPH_BUS_ERR_STATUS = that
                  block's bit alone and vector bit 42 = 1. The register reads
                  its RDL reset value before the write
                  (``integration/rdl/sep/aes.rdl:135`` ``CTRL_AUX_REGWEN[0:0] =
                  0x1``; ``integration/rdl/sep/aon_timer.rdl:86``
                  ``threshold[31:0] = 0x0``). No specification sentence states
                  the register value after the refused write, so the read after
                  it is logged as ``INFO-PARTIAL-KEPT`` and not graded. Sources:
                  ``sep_cpu_ctrl.rdl:410-414`` "a partial write: a byte strobe
                  that misses a byte the register owns ... also received
                  SLVERR"; ``hw/sys/sep/doc/crypto.adoc:155-161`` (AES bridge
                  bit); ``hw/sys/sep/doc/watchdog.adoc:19`` (watchdog bridge);
                  ``hw/sys/sep/doc/interrupts.adoc:254-258`` (source 43 is the
                  OR of the AES and watchdog bits). Control: a full-strobe
                  write of the RDL reset value to the same register before the
                  leg answers OKAY and latches nothing (``CTRL-FULL-STROBE``).
  CHK-PARTIAL-CLR a write of that block's PERIPH_BUS_ERR_CLEAR bit returns the
                  status to 0 and vector bit 42 to 0.
  CHK-ZERO-STROBE per block of ``ZERO_STROBE_REG`` (aes, hmac, kmac, otbn,
                  wdt, dma_reg), an 8-byte write of a drawn non-zero value
                  that strobes only the low word of a storage pair (WSTRB
                  0x0F; twice for the shadowed AES word) answers OKAY; the
                  low word reads the written value, so the beat reached the
                  block; the high word, which the downsizer sends with no
                  byte strobe and which holds a drawn non-zero value, reads
                  that value after the write; PERIPH_BUS_ERR_STATUS and
                  DMA_BUS_ERR_STATUS read 0; vector bits 40 and 42 read 0;
                  and the pulse probe shows no fault pulse of that block.
                  CTRL-ZERO-STROBE-HOLD: the high word reads the drawn value
                  before the write. CTRL-ZERO-STROBE-BEAT: each s_axi AW
                  handshake carried that address with AWSIZE 3 and AWLEN 0,
                  and each W handshake carried WSTRB 0x0F.
  CHK-PAST-EXT-WR a write to the first word past the decoded extent of CSRNG
                  and of EDN answers SLVERR, raises the fault pulse of that
                  block, gives PERIPH_BUS_ERR_STATUS = that block's bit alone
                  and vector bit 42 = 1. Sources:
                  ``hw/sys/sep/regs/include/sep_memory_map.rdl:31-34``
                  (``ocah_past_extent_resp`` bresp SLVERR;
                  ``ocah_past_extent_note`` "Up to offset 0x7F the <unit> ...
                  also latches PERIPH_BUS_ERR_STATUS.<unit>");
                  ``sep_cpu_ctrl.rdl:410-414`` "The faulting access also
                  received SLVERR synchronously";
                  ``hw/sys/sep/doc/interrupts.adoc:252-256`` (source 43 is the
                  OR of the per-block bits, CSRNG and EDN included).
  CHK-PAST-EXT-CLR
                  a write of that block's PERIPH_BUS_ERR_CLEAR bit returns the
                  status to 0 and vector bit 42 to 0.
  CHK-RAS-PAST-EXT
                  the csrng and edn bits of ``sep_ras_o.periph_bus_err`` equal
                  the leaf's latch model of PERIPH_BUS_ERR_STATUS after the
                  status read of the refused write (that block's bit 1, the
                  other 0) and after the status read of its clear (both 0).
                  Sources: ``sep_cpu_ctrl.rdl:410-414`` (the bit latches on the
                  faulting access and is held until its clear bit is written);
                  ``hw/sys/sep/doc/port_table.adoc:131`` (``sep_ras_o`` carries
                  the per-block sticky register-bridge faults, indexed by
                  ``periph_bus_err_e``).
  CHK-SRC41-RISE, CHK-SRC42-RISE, CHK-SRC43-RISE
                  vector bit 40, 41 and 42 each rise at least once in the run
                  (``interrupts.adoc:22-23``; source rows ``:237-243``,
                  ``:245-250``, ``:252-264``).
  INFO-SRC41-COINCIDENT, INFO-SRC42-COINCIDENT, INFO-SRC43-COINCIDENT
                  logged only: the number of rises of that bit at which
                  another vector bit differs from its value of the clock
                  before, and for the first 16 of them the clock and those
                  bits (the six bits with an unstated idle level are not
                  compared).
  CHK-RESP        a hole write answers SLVERR. The response of an SPI
                  ALERT_TEST write is logged as ``INFO-RESP`` and not graded.
  CHK-LATCH       PERIPH_BUS_ERR_STATUS equals the faulted set.
  CTRL-SPI-ALERT-TX
                  each spi ALERT_TEST write: the SPI host ``fatal_fault`` alert
                  pair on ``spi_alert_tx_probe_o`` reads idle (complementary,
                  and the pair read before the first such write) before the write and the fired pair (both wires flipped) on a
                  clock of the ``SPI_ALERT_WIN`` window from the write issue
                  (``hw/sys/sep/doc/spi.adoc:101-104``), before the status read
                  of CHK-LATCH.
  CHK-OR          vector bit 42 equals (status != 0).
  CHK-CLR-MATRIX  a clear bit clears only its own block: every status bit with
                  all eight bits latched, the drain of the eight bits, and the
                  clear of each unlatched bit of ``REFUSED_WR_BLOCKS``.
  CTRL-NONVAC     each matrix and mask step starts with at least two bits.
  CHK-MASK        a mask clear gives the faulted set AND NOT mask: each mask with
                  the four bits of ``BLOCKS`` latched, then with all eight.
  CTRL-CLR-TAKEN  each matrix, drain, mask, partial-write (aes, wdt) and
                  past-extent (csrng, edn) clear write shows, after the
                  write, the clear pulse on ``sep_cpu_ctrl_err_pulse_probe_o``
                  of every written bit that has one (all bits but spi),
                  whether that bit was latched or not. This
                  shows that the register took a write whose bit leaves an
                  unlatched status unchanged. The spi bit has no pulse; it is
                  latched in every step, so its status drop grades the write.
  CHK-AGAIN       a cleared block re-latches; a re-fault keeps the other bits.
                  The status after the clear and after each re-fault equals
                  the stimulus model, and vector bit 42 is 1 after the
                  re-latch.
  CHK-CLR-READ0   both clear registers read 0 with both status registers set.
  CHK-DMA-CLR     write 0 keeps, write 1 clears both, no cross-set. In
                  ``cell=reg_clear`` a write of 1 with reg_path_err alone set
                  gives DMA_BUS_ERR_STATUS = 0 and vector bits 40 and 41 = 0
                  (``sep_cpu_ctrl.rdl:385-396``). In
                  ``cell=both`` the DMA register-path fault answers SLVERR and,
                  before the clear, vector bits 40 and 41 are both 1. The
                  response of each write of 0 is logged as
                  ``INFO-DMA-CLR-WR0-RESP``; control ``CTRL-DMA-CLR-WR0-TAKEN``
                  requires it to be neither SLVERR nor DECERR.
  CHK-HOST        a SLVERR DMA source read latches host_path_err alone.
  CHK-DMA-HOST-HOLD
                  after the host-path fault, a write of 1 to DMA STATUS.ERROR
                  reads ERROR = 0 and leaves host_path_err = 1 and source 42
                  (vector bit 41) high. Sources:
                  ``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:364-366``
                  "Secure DMA bridge fault status. Each bit is latched in
                  hardware and held until the corresponding DMA_BUS_ERR_CLEAR
                  write. These bits also drive dedicated PIC sources.";
                  ``hw/sys/sep/doc/interrupts.adoc:246-247`` source 42 "DMA
                  host-path integrity/bus fault";
                  ``hw/sys/sep/doc/dma.adoc:148-149`` "Status completion and
                  error bits are write-one-to-clear". Control: the next cell
                  (``cell=host_only`` of CHK-DMA-CLR) writes 1 to
                  DMA_BUS_ERR_CLEAR and needs host_path_err = 0 and source 42
                  low (``sep_cpu_ctrl.rdl:395-396`` "Writing 1 emits a single-cycle
                  clear pulse to both latches").
  CHK-RACE        a same-cycle fault and clear leaves the latch set. The
                  whole status register is graded: for a peripheral latch,
                  PERIPH_BUS_ERR_STATUS equals the other latched bits of the
                  stimulus model plus the raced bit; for the DMA host path,
                  DMA_BUS_ERR_STATUS equals host_path_err alone and vector bit
                  40 is 0. The response of the peripheral clear write is logged
                  in ``INFO-RACE-TRIAL`` (``wr=``) and not graded; control
                  ``CTRL-RACE-CLR-TAKEN`` requires the clear pulse of the trial
                  on ``sep_cpu_ctrl_err_pulse_probe_o``, which shows that the
                  register took the write. Control ``CTRL-RACE-LATCHED``
                  requires the status register to read the raced bit as 1
                  before the clear and the fault of every trial.
  CHK-BRIDGE-HOLE-SI
                  an SI 32-bit read of a drawn unbacked HMAC word, through an
                  inbound entry that allows it, answers SLVERR with 0xFFFFFFFF
                  (``hw/sys/sep/regs/include/sep_memory_map.rdl:29``, the HMAC
                  hole response; the response is the answer at the inbound
                  AXI port,
                  ``hw/sys/sep/doc/memory_map.adoc:71-74``). The read runs with
                  the owner window closed.

Watchdog leg on the SMN inbound master (``m_axi``), last, with the owner
window closed. Inbound filter entry 0 allows reads and writes on the watchdog
4 KiB page and is written back to its RDL reset afterwards. Every access is a
single-beat INCR access with AxSIZE 2. The watchdog stays disabled
(``WDOG_CTRL.enable`` and ``WKUP_CTRL.enable`` reset 0), so the threshold
registers it writes are plain storage. Every value is a seed draw, an earlier
write of the leg or the RDL reset 0 (``integration/rdl/sep/aon_timer.rdl:38``,
``:45``, ``:86``, ``:93``). The latches of ``sep_ras_o`` stay under the
per-clock compare through the leg.

  CHK-WDT-MAXI-EXCL
                  an exclusive read (ARLOCK = 1) and an exclusive write
                  (AWLOCK = 1) with one ID and no other access between them to
                  ``WDOG_BITE_THOLD``: the exclusive read answers OKAY with the
                  stored value, the exclusive write answers OKAY, and a normal
                  read then answers OKAY with the value of the exclusive write
                  (AMBA AXI protocol specification (IHI 0022 Issue E), A7.2:
                  with no access between them the exclusive write updates the
                  location, with or without exclusive support at the slave).
                  The port is converted to AXI4-Lite
                  (``hw/sys/sep/doc/watchdog.adoc:19``), which has no exclusive
                  access (IHI 0022 B1.1), and a slave without exclusive support
                  answers an exclusive access OKAY (A7.2.5). The register is
                  then written back to its RDL reset and read back. Control
                  ``CTRL-WDT-MAXI-LOCK``: the AR and AW handshakes on ``m_axi``
                  carry ARLOCK = 1 and AWLOCK = 1.
  CHK-WDT-MAXI-HOLD
                  with BREADY held low on ``m_axi``, ``WDT_HOLD_PER_REG``
                  writes to each of ``WDOG_BARK_THOLD``, ``WDOG_BITE_THOLD``,
                  ``WKUP_THOLD_HI`` and ``WKUP_THOLD_LO``, one drawn ID per
                  register, all answer OKAY after the release; with RREADY held
                  low, as many reads, each ID moving to another register on
                  every read, answer OKAY with the last value written to their
                  register, and the four values differ (IHI 0022 Issue E,
                  A3.2.1: a source holds VALID until READY; A6, transaction
                  ordering: accesses with one ID to one address take effect in
                  issue order, and the read data of one ID returns in issue
                  order).
                  The four registers are then written back to their RDL reset
                  and read back. Control ``CTRL-WDT-MAXI-HOLD``: responses
                  wait with READY low for at least half of ``WDT_HOLD_QUEUE``
                  clocks, and after the release each ID has one response per
                  access.
                  The number of accesses issued and the waiting clocks are
                  logged as ``INFO-WDT-MAXI-HOLD`` and not graded.
  CHK-WDT-MAXI-HOLE
                  a write and a read of a drawn word of the watchdog page past
                  its 64-byte register window: the write answers SLVERR, the
                  read answers SLVERR with read data 0xBADCAB1E, and the four
                  hold registers then read back their last written value
                  (``hw/sys/sep/doc/watchdog.adoc:19``: the demux "answers the
                  rest of the 4 KiB page with SLVERR and read data
                  0xBADCAB1E"; ``hw/sys/sep/regs/include/sep_memory_map.rdl:23``,
                  the Past Extent cell of the watchdog row).

FCOV: the owner window is open over each graded instance. The pass label
``bfault_pass`` (``env/sep_fcov_gate.set_bfault_pass``) is written 0 at the
start of each graded instance and 1 after its checks pass; the sampler holds
every legal outcome of this leaf's points until that rise. The race trials run
with the window closed; only the graded read after a same-cycle coincidence
opens it. The rises of sources 41 to 43 in the window that the sampler sees
with no other compared bit moving (``cp_src_exclusive_other`` bins s41 to
s43; that compare is the sampler's own, not a graded check) are held until
the end of the run: after CHK-SRC41/42/43-RISE passes, the leaf sets the bit
of its source in ``exo_pass`` (``env/sep_fcov_gate.set_exo_pass``), which
samples the held rises of that source.

``sep_ras_o`` (``hw/sys/sep/doc/port_table.adoc:131``, row ``sep_ras_o``, which indexes
``periph_bus_err`` "by ``periph_bus_err_e``" and states "The ``sep_pkg::sep_ras_t`` field
comments state how each one is held and cleared"; ``hw/sys/sep/rtl/sep_pkg.sv``,
``sep_ras_t`` and ``periph_bus_err_e``): ``dma_reg_bus_err`` is
the DMA register-bridge fault, a level sticky until DMA_BUS_ERR_CLEAR;
``periph_bus_err[i]`` is the register-bridge fault of block ``i`` of
``periph_bus_err_e`` (aes 0, hmac 1, kmac 2, otbn 3, csrng 4, edn 5, wdt 6), a
level sticky until its PERIPH_BUS_ERR_CLEAR bit. A write of 1 is the clear
(``sep_cpu_ctrl.rdl:395-396``, ``:413-414``, ``:480-481``). The leaf compares the bench tap
``sep_ras_probe_o`` (``env/sep_ras_map``) on every clock with its latch model
(the faults it drove minus the bits it cleared), per field and per block bit
of ``periph_bus_err_e``, never through the PERIPH_BUS_ERR_STATUS field mask.
The span from a fault access to the next status read, and from a clear write
to the next status read, is a transition span; inside it the field keeps its
old value up to the clear pulse of its own latch on
``sep_cpu_ctrl_err_pulse_probe_o`` and is not compared after that pulse.
Each half is its own check on its own line, named
``CHK-RAS-DMA_REG_BUS_ERR-<HALF>`` and ``CHK-RAS-PERIPH_BUS_ERR_<BLOCK>-<HALF>``
for BLOCK in AES, HMAC, KMAC, OTBN, WDT. The spi bit is not compared here:
the pulse tap has no spi clear pulse to end its clear span.

                  IDLE  0 on every clock from the first graded step to the
                        first fault of that latch.
                  RISE  1 at the status read after each fault of that latch.
                  SHAPE 1 on every clock of each model-1 span, across every
                        clear of another bit, every mask clear that excludes it
                        and every DMA_BUS_ERR_CLEAR write of 0.
                  CLEAR 0 at the status read after each clear of that latch,
                        the clear pulse seen, and 0 on every clock after it to
                        the next fault.

The leaf raises once at its end if any half failed. Not compared: the raced
block bit during its same-cycle trials (``INFO-RAS-PERIPH_BUS_ERR-RACE``) and
the bits at 0 during the accesses to blocks outside the PERIPH_BUS_ERR_STATUS
bits and from
the SI (``INFO-RAS-PERIPH_BUS_ERR-HOLE``): no sentence states the field there.
The csrng and edn bits are not compared on every clock: they are graded at the
status reads of the CHK-PAST-EXT-WR leg only (CHK-RAS-PAST-EXT). The later
faults of the clear-matrix, mask and re-trigger legs raise them again and are
not graded on this tap. Their levels after each fault and clear of the
CHK-PAST-EXT-WR leg and their high clocks over the run are logged
(``INFO-RAS-PERIPH_BUS_ERR-CSRNG_EDN``). The delays from the fault access to
the rise and from the clear pulse to the fall are logged as
``INFO-RAS-DMA_REG_BUS_ERR-DELAY`` and ``INFO-RAS-PERIPH_BUS_ERR-DELAY``.

Observed only (``INFO-DMA-HOST-CLR``): STATUS.ERROR and ERROR_CODE.BUS_ERROR
after a write of 1 to DMA_BUS_ERR_CLEAR while both are set. No sentence states
whether DMA_BUS_ERR_CLEAR changes the DMA report, so the leaf logs the values
and grades nothing.

The expected latch set of CHK-CLR-MATRIX and CHK-MASK, before and after each
clear, is the set of faults the leaf drove minus the bits it cleared, never a
status read.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, NextTimeStep, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_axi_chan_mon import SepAxiChanMon, SepAxiReadyHold
from env.sep_bit_watch import pic_vector_watch
from env.sep_decode_resp import expected_unbacked, sep_map_row
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import (
    close_graded_window,
    exo_pass_bit,
    open_graded_window,
    set_bfault_pass,
    set_exo_pass,
)
from env.sep_field_compare import field_compare
from env.sep_filter_model import FilterEntry
from env.sep_pic_map import vec_bit
from env.sep_ras_map import PERIPH_BUS_ERR_BLOCKS, RasChkLines, check_tap_width, ras_bit
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from sep_reg_meta import (
    AES,
    HMAC,
    KMAC,
    OTBN,
    SEP_CPU_CTRL,
    SPI_CONTROLLER,
    WDT_TIMER,
    register_fields,
    sym,
)
from sep_reg_meta import sep_reg as _sep_reg
from seq_lib.sep_axi_access_seq import (
    SepAxiAccessSeq,
    capture_addr_handshake,
    capture_w_handshake,
    take_handshake,
)
from seq_lib.sep_dma_ops import (
    _D,
    ST_BUSY,
    ST_ERROR,
    SepDmaOps,
    control_word,
)
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank
from seq_lib.sep_irq_aggregator_seq import (
    DMA_CLEAR_ADDR,
    DMA_HOST_PATH_BIT,
    DMA_REG_PATH_BIT,
    DMA_STATUS_ADDR,
    IRQ_DMA_HOST_PATH,
    IRQ_DMA_REG_PATH,
    IRQ_PERIPH_OR,
    PERIPH_CLEAR_ADDR,
    PERIPH_STATUS_ADDR,
    dma_reg_unmapped_addr,
    hmac_reg_unmapped_addr,
    kmac_reg_unmapped_addr,
    otbn_reg_unmapped_addr,
)
from seq_lib.sep_sram_inbound_burst_seq import capture_ax

TEST = "sep_cpu_bridge_fault_matrix_rand_test"
RESP_OKAY, RESP_SLVERR, RESP_DECERR = 0, 2, 3
RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}

# Blocks with a fault/clear pulse pair on sep_cpu_ctrl_err_pulse_probe_o that
# the hole legs and the races reach.
TAPPED_BLOCKS = ("hmac", "kmac", "otbn")
BLOCKS = (*TAPPED_BLOCKS, "spi")
PERIPH_BITS = PERIPH_BUS_ERR_BLOCKS
BIT = {n: SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_STATUS", n) for n in PERIPH_BITS}
PERIPH_MASK = SEP_CPU_CTRL.mask32("PERIPH_BUS_ERR_STATUS")
DMA_MASK = SEP_CPU_CTRL.mask32("DMA_BUS_ERR_STATUS")
PERIPH_CLR_MASK = SEP_CPU_CTRL.mask32("PERIPH_BUS_ERR_CLEAR")
DMA_CLR_MASK = SEP_CPU_CTRL.mask32("DMA_BUS_ERR_CLEAR")
# In-extent hole range of each block: from the first word after its CSR block to
# the start of its next region (seq_lib/sep_irq_aggregator_seq.py).
HOLE_RANGE = {
    "hmac": (hmac_reg_unmapped_addr(), sym("HMAC_MSG_FIFO_MEM_BASE_ADDR")),
    "kmac": (kmac_reg_unmapped_addr(), sym("KMAC_STATE_MEM_BASE_ADDR")),
    "otbn": (otbn_reg_unmapped_addr(), sym("OTBN_IMEM_MEM_BASE_ADDR")),
}
# SPI host fault: a write of 1 to ALERT_TEST.fatal_fault (hw/sys/sep/doc/spi.adoc:101-104).
SPI_ALERT_ADDR = SPI_CONTROLLER.addr("ALERT_TEST")
SPI_ALERT_DATA = SPI_CONTROLLER.field_mask("ALERT_TEST", "fatal_fault")
# clk_i cycles from the ALERT_TEST write issue to the fatal_fault alert on
# spi_alert_tx_probe_o, and from the write response to the spi bit on the RAS tap:
# the bound of the alert window of sep_spi_ot_host_csr_irq_rand_test.
SPI_ALERT_WIN = 64
# spi_alert_tx_probe_o is the pair {alert_p, alert_n}: idle is complementary, and an
# alert flips both wires.
SPI_ALERT_PAIR = 0b11
SPI_RAS_BIT = ras_bit("periph_bus_err", PERIPH_BUS_ERR_BLOCKS.index("spi"))
LEGAL = {
    "hmac": HMAC.addr("CFG"),
    "kmac": KMAC.addr("STATUS"),
    "otbn": OTBN.addr("STATUS"),
    "spi": SPI_CONTROLLER.addr("STATUS"),
}
# sep_cpu_ctrl_err_pulse_probe_o bit of each latch: fault pulse, clear pulse.
PROBE_ORDER = ("aes", "hmac", "kmac", "otbn", "csrng", "edn", "wdt", "dma_reg", "dma_host")
PROBE_SET = {n: i for i, n in enumerate(PROBE_ORDER)}
PROBE_CLR = {n: i + len(PROBE_ORDER) for i, n in enumerate(PROBE_ORDER)}
# PERIPH_BUS_ERR_CLEAR bits with a clear pulse on the tap (every bit but spi).
PULSED_CLR_MASK = sum(BIT[n] for n in PERIPH_BITS if n in PROBE_CLR)
VEC_MASK = (1 << IRQ_DMA_REG_PATH) | (1 << IRQ_DMA_HOST_PATH) | (1 << IRQ_PERIPH_OR)

BUS_ERROR = _D.field_mask("ERROR_CODE", "bus_error")
ASID_RESET = _D.reset32("ADDR_SPACE_ID")
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
# Fixed outbound source window inside the SMU aperture at its reset values,
# above 0x8000_1000 and away from the responder console and verdict words.
SMU_BASE = SEP_CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR")
WIN_LO = SMU_BASE + 0x0001_0000
WIN_HI = WIN_LO + 0xFFFF
OUT_PAIR = (2, 3)
DST = SRAM_BASE + 0x0002_0000
MAX_COPY = 256

ERR_POLL_BOUND = 400  # STATUS reads in a wait for ERROR
RACE_TRIALS = 16  # trials of one same-cycle sweep
RACE_RANGE = 64  # largest offset magnitude, clocks
VEC_SETTLE = 4  # each sample follows a STATUS read; bits 40-42 are levels (sep.sv:559-563)
VIP_NS = 20_000
LABEL_CLK = 2  # clocks after a pass-label write before the next bus access

# Partial-write legs: one register in each of the two bridge blocks that no
# hole leg reaches. The owned bytes come from the generated field masks; the
# golden of the register value is its RDL reset.
PARTIAL_REG = {"aes": (AES, "CTRL_AUX_REGWEN"), "wdt": (WDT_TIMER, "WDOG_BARK_THOLD")}
PARTIAL_BLOCKS = tuple(PARTIAL_REG)


# Zero-strobe legs, one per bridge that acknowledges a zero-strobe write. Each
# leg writes a drawn non-zero value to the low word of an 8-byte pair with strobe
# 0x0F, so the downsizer sends the high word with no byte strobe. Both words are
# storage that software reads back and that starts no operation; the high word
# holds a drawn non-zero value that a stored 0 would change. The AES low word is
# shadowed, so its leg writes it twice; the AES high word is CTRL_AUX_REGWEN
# (rw0c, reset 1). The AES IV registers ignore writes while AES is not idle. The
# HMAC low word is INTR_STATE (rw1c): INTR_TEST first sets hmac_done, and the
# write of that bit clears it; the HMAC high word INTR_ENABLE holds hmac_err
# only, so no HMAC interrupt rises. OTBN DMEM takes bus writes while OTBN is
# idle. A word with no RDL reset (DMEM) keeps the drawn value after the leg.
@dataclass(frozen=True)
class ZeroPair:
    lo: int
    hi: int
    names: str
    lo_mask: int
    hi_mask: int
    lo_reset: int | None
    hi_reset: int | None
    lo_writes: int = 1
    # rw1c low word: (INTR_TEST address) that sets the bits the write clears.
    w1c_set: int | None = None


def _zero_pair(blk, lo: str, hi: str, lo_writes: int = 1) -> ZeroPair:
    def rst(name: str) -> int | None:
        return None if blk.unreset_mask(name) & blk.mask32(name) else blk.reset32(name)

    return ZeroPair(
        blk.addr(lo),
        blk.addr(hi),
        f"{lo}/{hi}",
        blk.mask32(lo),
        blk.mask32(hi),
        rst(lo),
        rst(hi),
        lo_writes,
    )


_OTBN_DMEM = sym("OTBN_DMEM_MEM_BASE_ADDR")
ZERO_STROBE_REG = {
    "aes": _zero_pair(AES, "CTRL_AUX_SHADOWED", "CTRL_AUX_REGWEN", lo_writes=2),
    "hmac": ZeroPair(
        HMAC.addr("INTR_STATE"),
        HMAC.addr("INTR_ENABLE"),
        "INTR_STATE/INTR_ENABLE",
        HMAC.field_mask("INTR_STATE", "hmac_done"),
        HMAC.field_mask("INTR_ENABLE", "hmac_err"),
        None,
        HMAC.reset32("INTR_ENABLE"),
        w1c_set=HMAC.addr("INTR_TEST"),
    ),
    "kmac": _zero_pair(KMAC, "PREFIX_1_", "PREFIX_2_"),
    "otbn": ZeroPair(
        _OTBN_DMEM, _OTBN_DMEM + 4, "DMEM[0]/DMEM[1]", 0xFFFF_FFFF, 0xFFFF_FFFF, None, None
    ),
    "wdt": _zero_pair(WDT_TIMER, "WDOG_BARK_THOLD", "WDOG_BITE_THOLD"),
    "dma_reg": _zero_pair(_D, "SRC_ADDR_LO", "SRC_ADDR_HI"),
}
ZERO_STROBE_WSTRB = 0x0F
# Watchdog clock in core periods for this leaf (sim-timing knob, as in the
# watchdog register leaves): the full-strobe write of WDOG_BARK_THOLD crosses
# the register clock domain crossing and completes in a few watchdog clocks.
WDT_CLK_RATIO = 8

# Watchdog leg on the SMN inbound master. The registers are plain storage while
# WDOG_CTRL.enable and WKUP_CTRL.enable hold their reset 0.
WDT_ROW = sep_map_row(sym("WDT_TIMER_REG_MAP_BASE_ADDR"))
WDT_EXCL_REG = "WDOG_BITE_THOLD"
WDT_HOLD_REGS = ("WDOG_BARK_THOLD", "WDOG_BITE_THOLD", "WKUP_THOLD_HI", "WKUP_THOLD_LO")
# The inbound ID remapper keeps four IDs with four accesses each in flight, so
# one ID per register and five accesses per ID outnumber it and the held
# responses back up from the m_axi pins to the watchdog port.
WDT_HOLD_PER_REG = 5
WDT_HOLD_QUEUE = 256  # clocks the hold lasts after the first response waits
WDT_HOLD_FILL = 4_000  # clocks for the first response to reach the held pins
WDT_HOLD_DRAIN = 40_000  # clocks for the set to complete after the release
WDT_ACC_BOUND = 4_000  # clocks for one unheld m_axi access
_WDT_MAXI_SALT = 0x5744_544D

# Refused-write word of CSRNG and EDN: the first word past the decoded extent.
# sep_memory_map.rdl:31-34 (ocah_past_extent_resp, ocah_past_extent_note): up
# to offset 0x7F the unit answers a write SLVERR and latches its
# PERIPH_BUS_ERR_STATUS bit. Every CSRNG and EDN offset inside the extent is a
# register, and the lane adapter refuses a partial strobe before the bridge
# (hw/ip/drbg/doc/architecture.adoc:81-87), so a word in this span is the
# only access that latches either bit.
PAST_EXT_BLOCKS = ("csrng", "edn")


def _past_ext_word(block: str) -> tuple[int, int]:
    """(address, expected write response) of the refused-write word of ``block``."""
    row = sep_map_row(sym(f"{block.upper()}_REG_MAP_BASE_ADDR"))
    addr = row.base + row.extent
    exp = expected_unbacked(addr, "w")
    if not exp.latch.startswith(f"PERIPH_BUS_ERR_STATUS.{block}"):
        raise RuntimeError(f"0x{addr:08x}: the memory map states latch {exp.latch!r} for {block}")
    return addr, exp.resp


PAST_EXT = {b: _past_ext_word(b) for b in PAST_EXT_BLOCKS}
# Blocks whose bit only a partial write or a past-extent write latches here.
REFUSED_WR_BLOCKS = (*PARTIAL_BLOCKS, *PAST_EXT_BLOCKS)

# Register blocks outside the PERIPH_BUS_ERR_STATUS bits, by generated
# block name. Their unbacked word is a drawn in-extent hole where the generated
# memory map gives the window one, else the first word past the extent.
OTHER_BLOCKS = (
    ("esrc", "ENTROPY_SOURCE"),
    ("km", "KM_MAILBOX_SEP"),
    ("otp", "SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL"),
    ("lc", "SEP_LIFECYCLE_CTRL"),
    ("abr", "ABR"),
)


def _draw_nonzero(rng: SepSeededRng, mask: int, avoid: tuple[int | None, ...]) -> int:
    """A value inside ``mask`` that is not 0 and not in ``avoid``."""
    while True:
        v = rng.getrandbits(32) & mask
        if v and v not in avoid:
            return v


def _unbacked_words(block: str) -> tuple[str, list[int]]:
    """("hole", in-extent words no register or memory backs) or ("past", [first past word])."""
    row = sep_map_row(sym(f"{block}_REG_MAP_BASE_ADDR"))
    top = row.base + row.extent
    if row.hole is None:
        return "past", [top]
    mems = [
        int(v)
        for k, v in vars(_sep_reg).items()
        if k.endswith("_MEM_BASE_ADDR") and row.base <= int(v) < top
    ]
    top = min([top, *mems])
    backed: set[int] = set()
    for a in range(row.base, top, 4):
        try:
            width, _ = register_fields(a)
        except KeyError:
            continue
        backed.update(a + 4 * k for k in range(max(1, width // 32)))
    return "hole", [a for a in range(row.base, top, 4) if a not in backed]


# The three bridge-fault sources whose vector bits the leaf watches on every clock.
RISE_SRC = (41, 42, 43)

# sep_ras_o latches the leaf grades per clock: key -> (check name, tap bit). The
# csrng and edn bits are graded at the status reads of the past-extent leg
# (CHK-RAS-PAST-EXT).
RAS_PBE_GRADED = ("aes", "hmac", "kmac", "otbn", "wdt")
RAS_PBE_UNCOMPARED = {
    n: ras_bit("periph_bus_err", PERIPH_BUS_ERR_BLOCKS.index(n)) for n in PAST_EXT_BLOCKS
}
RAS_LATCH = {
    "dma_reg": ("RAS-DMA_REG_BUS_ERR", ras_bit("dma_reg_bus_err")),
    **{
        n: (
            f"RAS-PERIPH_BUS_ERR_{n.upper()}",
            ras_bit("periph_bus_err", PERIPH_BUS_ERR_BLOCKS.index(n)),
        )
        for n in RAS_PBE_GRADED
    },
}
RAS_HALVES = ("IDLE", "RISE", "SHAPE", "CLEAR")


def _owned_bytes(mask: int) -> int:
    """Lane mask (bit k = byte k of the word) of the bytes holding a field bit."""
    return sum(1 << k for k in range(4) if (mask >> (8 * k)) & 0xFF)


def _partial_ranges(mask: int) -> list[tuple[int, int]]:
    """(offset, bytes) of every 1-3 lane contiguous strobe that misses an owned byte."""
    owned = _owned_bytes(mask)
    out = []
    for off in range(4):
        for n in range(1, 4):
            lanes = ((1 << n) - 1) << off
            if off + n <= 4 and owned & ~lanes:
                out.append((off, n))
    return out


class _Cfg:
    """Seed-drawn plan of the leaf."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.block_order = list(BLOCKS)
        rng.shuffle(self.block_order)
        self.sweep_order = list(TAPPED_BLOCKS)
        rng.shuffle(self.sweep_order)
        self.hole = {}
        for b in TAPPED_BLOCKS:
            lo, hi = HOLE_RANGE[b]
            self.hole[b] = lo + 4 * rng.randrange((hi - lo) // 4)
        self.refault_ops = ["rd" if rng.getrandbits(1) else "wr" for _ in range(96)]
        self.clear_order = list(PERIPH_BITS)
        rng.shuffle(self.clear_order)
        # Each mask is a PERIPH_BUS_ERR_CLEAR value: at least two bits, one of
        # them the bit of a block that no hole or alert leg latches.
        self.masks = []
        for _ in range(rng.randrange(1, 4)):
            while True:
                mk = rng.randrange(1, 1 << len(PERIPH_BITS))
                names = [n for i, n in enumerate(PERIPH_BITS) if mk >> i & 1]
                if len(names) >= 2 and any(n not in BLOCKS for n in names):
                    break
            self.masks.append(sum(BIT[n] for n in names))
        self.retrig_clear = rng.choice(TAPPED_BLOCKS)
        self.retrig_set = rng.choice([b for b in TAPPED_BLOCKS if b != self.retrig_clear])
        self.dma_size = 4 * rng.randrange(1, MAX_COPY // 4 + 1)
        span = (WIN_HI + 1 - WIN_LO - self.dma_size) // 4
        self.dma_src = WIN_LO + 4 * rng.randrange(span + 1)
        # Partial-write legs (drawn after every earlier draw): the block order,
        # then per block the strobe byte range and the non-zero strobed bytes.
        self.partial_order = list(PARTIAL_BLOCKS)
        rng.shuffle(self.partial_order)
        self.partial: dict[str, tuple[int, int, int]] = {}
        for b in PARTIAL_BLOCKS:
            blk, reg = PARTIAL_REG[b]
            cands = _partial_ranges(blk.mask32(reg))
            off, n = cands[rng.randrange(len(cands))]
            data = 0
            for k in range(n):
                data |= rng.randrange(1, 0x100) << (8 * k)
            self.partial[b] = (off, n, data)
        # Unbacked word of each other register block, then the SI HMAC hole.
        self.other: dict[str, tuple[str, int]] = {}
        for name, block in OTHER_BLOCKS:
            kind, words = _unbacked_words(block)
            self.other[name] = (kind, words[rng.randrange(len(words))])
        lo, hi = HOLE_RANGE["hmac"]
        self.si_hole = lo + 4 * rng.randrange((hi - lo) // 4)
        # Zero-strobe legs (drawn after every earlier draw): the block order,
        # then per block the non-zero values of its high and low words.
        self.zero_order = list(ZERO_STROBE_REG)
        rng.shuffle(self.zero_order)
        self.zero_hold: dict[str, int] = {}
        self.zero_lo: dict[str, int] = {}
        for b, zp in ZERO_STROBE_REG.items():
            self.zero_hold[b] = _draw_nonzero(rng, zp.hi_mask, ())
            self.zero_lo[b] = _draw_nonzero(rng, zp.lo_mask, (zp.lo_reset,))

    def planned_faults(self) -> tuple[int, int]:
        """(hole writes, spi ALERT_TEST writes) the plan drives outside the race legs.

        Replays the latch model of the leaf from the draws alone: the latch leg
        faults each block once; each restore faults every block of the block
        order that the model holds clear, with the next refault op; a clear
        removes its bits; the re-trigger leg faults its two blocks with the next
        ops. A spi fault is the ALERT_TEST write, not a hole write, and takes an
        op too. The faults of ``REFUSED_WR_BLOCKS`` take no op and are not counted.
        """
        ops = itertools.cycle(self.refault_ops)
        latched = set(BLOCKS)
        n, n_spi = len(TAPPED_BLOCKS), 1

        def fault(b: str) -> None:
            nonlocal n, n_spi
            n += next(ops) == "wr" and b != "spi"
            n_spi += b == "spi"
            latched.add(b)

        def restore() -> None:
            for b in self.block_order:
                if b not in latched:
                    fault(b)

        for b in self.clear_order:
            restore()
            latched.discard(b)
        restore()
        latched.clear()
        for mk in (*self.masks, *self.masks):
            restore()
            latched.difference_update(n for n in PERIPH_BITS if mk & BIT[n])
        restore()
        latched.discard(self.retrig_clear)
        fault(self.retrig_clear)
        fault(self.retrig_set)
        return n, n_spi

    def draw_lines(self) -> list[str]:
        return [
            f"block_order={','.join(self.block_order)} sweep_order={','.join(self.sweep_order)}",
            "holes=" + ",".join(f"{b}:0x{a:08x}" for b, a in self.hole.items()),
            "clear_order=" + ",".join(self.clear_order),
            "masks=" + ",".join(f"0x{m:02x}" for m in self.masks),
            f"retrigger clear={self.retrig_clear} still_set={self.retrig_set}",
            f"dma_src=0x{self.dma_src:08x} dma_size={self.dma_size}",
            "refault_ops=" + "".join("r" if o == "rd" else "w" for o in self.refault_ops),
            "partial_order="
            + ",".join(self.partial_order)
            + " partial="
            + ",".join(f"{b}:off{o}/bytes{n}/data0x{d:x}" for b, (o, n, d) in self.partial.items()),
            "other="
            + ",".join(f"{b}:{k}:0x{a:08x}" for b, (k, a) in self.other.items())
            + f" si_hole=0x{self.si_hole:08x}",
            "zero_order="
            + ",".join(self.zero_order)
            + " zero_hold="
            + ",".join(f"{b}:0x{v:08x}" for b, v in self.zero_hold.items())
            + " zero_lo="
            + ",".join(f"{b}:0x{v:08x}" for b, v in self.zero_lo.items()),
        ]


class _PulseRec:
    """Clock-indexed record of the nonzero samples of the fault/clear pulse tap."""

    def __init__(self) -> None:
        self.clk = 0
        self.recs: list[tuple[int, int]] = []
        self._task = None

    def start(self) -> "_PulseRec":
        self._task = cocotb.start_soon(self._run())
        return self

    async def _run(self) -> None:
        dut = cocotb.top
        sig = dut.sep_cpu_ctrl_err_pulse_probe_o
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            self.clk += 1
            v = sig.value
            if not v.is_resolvable:
                raise AssertionError(f"PULSE-TAP-XZ FAIL: err pulse probe={v} clk={self.clk}")
            if int(v):
                self.recs.append((self.clk, int(v)))

    def mark(self) -> int:
        return len(self.recs)

    def clocks(self, mark: int, bit: int) -> list[int]:
        return [c for c, v in self.recs[mark:] if v >> bit & 1]

    async def stop(self) -> None:
        if self._task is not None:
            self._task.kill()
            self._task = None


class _RasCmp:
    """Per-clock compare of the graded sep_ras_o latches with the leaf's latch model.

    Each latch is in one state: ``cmp`` (compared with ``exp``), ``rise`` (a
    fault is in flight; not compared), ``clr_wait`` (a clear write is in
    flight; still compared with 1 up to the clear pulse of its own latch),
    ``clr`` (the clear pulse was seen; not compared), ``off`` (suspended) and
    ``resume`` (suspended until the next status read). ``settle`` ends the
    ``rise``, ``clr_wait``, ``clr`` and ``resume`` states at a status read,
    so a clear of a latch still in ``rise`` raises.
    A mismatch while ``exp`` is 1 is a SHAPE miss; while ``exp`` is 0 it is an
    IDLE miss before the first fault of the latch and a CLEAR miss after it.
    """

    def __init__(self) -> None:
        self.clk = 0
        self.bits = ""
        self.exp = dict.fromkeys(RAS_LATCH, 0)
        self.state = dict.fromkeys(RAS_LATCH, "cmp")
        self.faulted = dict.fromkeys(RAS_LATCH, False)
        self.n = {(k, h): 0 for k in RAS_LATCH for h in ("IDLE", "SHAPE", "CLEAR")}
        self.ev = {(k, h): 0 for k in RAS_LATCH for h in ("RISE", "CLEAR")}
        self.miss: dict[tuple[str, str], list] = {(k, h): [] for k in RAS_LATCH for h in RAS_HALVES}
        self.t0 = dict.fromkeys(RAS_LATCH, 0)
        self.seen: dict[str, int | None] = dict.fromkeys(RAS_LATCH)
        self.rise_lat: dict[str, list] = {k: [] for k in RAS_LATCH}
        self.fall_lat: dict[str, list] = {k: [] for k in RAS_LATCH}
        self.off_high = dict.fromkeys(RAS_LATCH, 0)
        self.uncompared_high = dict.fromkeys(RAS_PBE_UNCOMPARED, 0)
        self._task = None

    def start(self) -> "_RasCmp":
        check_tap_width(cocotb.top.sep_ras_probe_o)
        self._task = cocotb.start_soon(self._run())
        return self

    async def stop(self) -> None:
        if self._task is not None:
            self._task.kill()
            self._task = None

    def level(self, k: str) -> str:
        """The last sampled value of latch ``k`` ('0', '1', or an X/Z character)."""
        return self.bits[len(self.bits) - 1 - RAS_LATCH[k][1]] if self.bits else "-"

    def past_ext_levels(self) -> dict[str, str]:
        """The last sampled csrng and edn levels of the tap ('0', '1', or an X/Z character)."""
        b = self.bits
        return {n: b[len(b) - 1 - bit] if b else "-" for n, bit in RAS_PBE_UNCOMPARED.items()}

    def _half(self, k: str) -> str:
        if self.exp[k]:
            return "SHAPE"
        return "CLEAR" if self.faulted[k] else "IDLE"

    async def _run(self) -> None:
        dut = cocotb.top
        tap, pulse = dut.sep_ras_probe_o, dut.sep_cpu_ctrl_err_pulse_probe_o
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            self.clk += 1
            v = tap.value
            b = getattr(v, "binstr", None)
            self.bits = (b if b is not None else str(v)).strip()
            pv = pulse.value
            pw = int(pv) if pv.is_resolvable else 0
            for n, bit in RAS_PBE_UNCOMPARED.items():
                self.uncompared_high[n] += self.bits[len(self.bits) - 1 - bit] == "1"
            for k, st in self.state.items():
                got = self.level(k)
                if st == "rise" and got == "1" and self.seen[k] is None:
                    self.seen[k] = self.clk
                if st == "clr" and got == "0" and self.seen[k] is None:
                    self.seen[k] = self.clk
                if st in ("off", "resume"):
                    self.off_high[k] += got == "1"
                    continue
                if st == "clr_wait" and pw >> PROBE_CLR[k] & 1:
                    self.state[k] = "clr"
                    self.t0[k] = self.clk
                    self.seen[k] = self.clk if got == "0" else None
                    continue
                if st not in ("cmp", "clr_wait"):
                    continue
                h = self._half(k)
                self.n[(k, h)] += 1
                if got != str(self.exp[k]):
                    self.miss[(k, h)].append((self.clk, got))

    def begin_rise(self, k: str) -> None:
        if self.state[k] in ("off", "resume") or (self.exp[k] and self.state[k] == "cmp"):
            return
        self.state[k] = "rise"
        self.t0[k] = self.clk
        self.seen[k] = None

    def begin_clear(self, k: str) -> None:
        if self.state[k] == "rise":
            raise AssertionError(f"clear of {k} sent before a status read ended its rise")
        if self.state[k] == "cmp" and self.exp[k]:
            self.state[k] = "clr_wait"

    def suspend(self, keys) -> None:
        for k in keys:
            self.state[k] = "off"

    def resume(self, keys) -> None:
        for k in keys:
            self.state[k] = "resume"

    def settle(self, keys, model: dict[str, int]) -> None:
        """End the transition of each of ``keys`` at a status read; ``model`` is the latch model."""
        for k in keys:
            st, got = self.state[k], self.level(k)
            if st == "rise":
                self.ev[(k, "RISE")] += 1
                if got != "1":
                    self.miss[(k, "RISE")].append((self.clk, got))
                self.rise_lat[k].append(None if self.seen[k] is None else self.seen[k] - self.t0[k])
                self.exp[k], self.faulted[k] = 1, True
            elif st in ("clr_wait", "clr"):
                self.ev[(k, "CLEAR")] += 1
                if st == "clr_wait" or got != "0":
                    pulse = "seen" if st == "clr" else "missing"
                    self.miss[(k, "CLEAR")].append((self.clk, f"{got}/pulse_{pulse}"))
                self.fall_lat[k].append(
                    None if st != "clr" or self.seen[k] is None else self.seen[k] - self.t0[k]
                )
                self.exp[k] = 0
            elif st == "resume":
                self.exp[k] = model[k]
            else:
                continue
            self.state[k] = "cmp"


@pyuvm.test()
class sep_cpu_bridge_fault_matrix_rand_test(sep_base_test):
    """Bridge-fault latches: multi-block set, clear matrix, masks, re-trigger, DMA host path, races."""

    # Stimulus model of PERIPH_BUS_ERR_STATUS: the faulted blocks not yet cleared.
    latched: int

    required_evidence = (
        "CHK-CTRL",
        "CHK-PARTIAL-WR",
        "CHK-PARTIAL-CLR",
        "CHK-ZERO-STROBE",
        "CHK-PAST-EXT-WR",
        "CHK-PAST-EXT-CLR",
        "CHK-RAS-PAST-EXT",
        "CHK-SRC41-RISE",
        "CHK-SRC42-RISE",
        "CHK-SRC43-RISE",
        "CHK-RESP",
        "CHK-LATCH",
        "CHK-OR",
        "CHK-CLR-MATRIX",
        "CHK-MASK",
        "CHK-AGAIN",
        "CHK-CLR-READ0",
        "CHK-DMA-CLR",
        "CHK-HOST",
        "CHK-DMA-HOST-HOLD",
        "CHK-RACE",
        "CHK-WDT-MAXI-EXCL",
        "CHK-WDT-MAXI-HOLD",
        "CHK-WDT-MAXI-HOLE",
        *(f"CHK-{name}-{h}" for name, _ in RAS_LATCH.values() for h in RAS_HALVES),
    )

    # ---- log helpers -----------------------------------------------------------
    def _pass(self, chk: str, line: str) -> None:
        self.logger.info("%s PASS seed=%d %s", chk, self.c.seed, line)
        self.n_checks += 1
        self.counts[chk] = self.counts.get(chk, 0) + 1

    def _fail(self, chk: str, line: str) -> None:
        """Close the owner window first, so no held outcome of this run samples, then raise."""
        close_graded_window(self.logger)
        msg = f"{chk} FAIL seed={self.c.seed} {line}"
        self.logger.error(msg)
        raise AssertionError(msg)

    def _ctrl_missing(self, line: str) -> None:
        close_graded_window(self.logger)
        msg = f"CTRL-MISSING seed={self.c.seed} {line}"
        self.logger.error(msg)
        raise AssertionError(msg)

    def _expected_counts(self) -> dict[str, int]:
        """Number of PASS lines each checker logs for this seed's draws."""
        c = self.c
        n_blk, n_bits, n_masks = len(BLOCKS), len(PERIPH_BITS), len(c.masks)
        n_wr, n_spi = c.planned_faults()
        exp = {
            "CHK-CTRL": 1,
            "CHK-PARTIAL-WR": len(PARTIAL_BLOCKS),
            "CHK-PARTIAL-CLR": len(PARTIAL_BLOCKS),
            "CHK-ZERO-STROBE": len(ZERO_STROBE_REG),
            "CHK-PAST-EXT-WR": len(PAST_EXT),
            "CHK-PAST-EXT-CLR": len(PAST_EXT),
            "CHK-RAS-PAST-EXT": len(PAST_EXT),
            "CHK-RESP": n_wr + self.race_wr_faults,
            "CTRL-SPI-ALERT-TX": n_spi,
            "CTRL-SPI-ALERT-NO-BRIDGE-ERR": n_spi,
            "CHK-LATCH": n_blk,
            "CHK-OR": n_blk,
            "CHK-BRIDGE-HOLE-SI": 1,
            "CHK-WDT-MAXI-EXCL": 1,
            "CHK-WDT-MAXI-HOLD": 3,
            "CHK-WDT-MAXI-HOLE": 1,
            "CHK-CLR-READ0": 1,
            "CHK-DMA-CLR": 4,
            "CTRL-DMA-CLR-WR0-TAKEN": 3,
            "CTRL-NONVAC": n_bits + len(REFUSED_WR_BLOCKS) + 2 * n_masks,
            "CHK-CLR-MATRIX": 2 * n_bits + len(REFUSED_WR_BLOCKS),
            "CHK-MASK": 2 * n_masks,
            "CTRL-CLR-TAKEN": 2 * sum(b in PROBE_CLR for b in PERIPH_BITS)
            + len(REFUSED_WR_BLOCKS)
            + 2 * sum(1 for mk in c.masks if mk & PULSED_CLR_MASK)
            + len(PARTIAL_BLOCKS)
            + len(PAST_EXT),
            "CHK-AGAIN": 2,
            "CHK-HOST": 1,
            "CHK-DMA-HOST-HOLD": 1,
            "CHK-RACE": len(TAPPED_BLOCKS) + 1,
            "CTRL-RACE-CLR-TAKEN": len(TAPPED_BLOCKS),
            "CTRL-RACE-LATCHED": len(TAPPED_BLOCKS) + 1,
        }
        exp.update({f"CHK-SRC{src}-RISE": 1 for src in RISE_SRC})
        return exp

    # ---- FCOV pass label -----------------------------------------------------------
    async def _arm(self) -> None:
        """Start a graded instance: bfault_pass 0 drops every held outcome."""
        set_bfault_pass(False, self.logger)
        await ClockCycles(cocotb.top.clk_i, LABEL_CLK)

    async def _release(self) -> None:
        """The checks of this instance passed: bfault_pass 1 samples the held outcomes."""
        set_bfault_pass(True, self.logger)
        await ClockCycles(cocotb.top.clk_i, LABEL_CLK)

    async def _open(self) -> None:
        """Open the owner window right before a graded step and start an instance."""
        open_graded_window(TEST, self.logger)
        await self._arm()

    # ---- accesses ----------------------------------------------------------------
    async def _acc(
        self, op: SepAxiOp, addr: int, data: int = 0, nbytes: int = 4, size: int = 2
    ) -> tuple[int, int]:
        """One single-beat access of ``nbytes`` bytes from ``addr`` (inside one word), AxSIZE ``size``."""
        kw = {"op": op, "addr": addr, "length": nbytes, "size": size}
        if op is SepAxiOp.READ:
            kw["allow_ungraded_read_resp"] = True
        else:
            kw["wdata"] = data & ((1 << (8 * nbytes)) - 1)
            kw["allow_unverified_write_resp"] = True
        seq = SepAxiAccessSeq("fault_acc", **kw)
        await self.start_seq(seq)
        if seq.timed_out:
            raise AssertionError(f"CPU-LSU access 0x{addr:08x} timed out")
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF

    async def _rd_ok(self, addr: int) -> int:
        resp, v = await self._acc(SepAxiOp.READ, addr)
        if resp != RESP_OKAY:
            raise AssertionError(f"read 0x{addr:08x} answered {RESP_NAME.get(resp, resp)}")
        return v

    async def _wr_ok(self, addr: int, v: int) -> str:
        """Write ``v`` to a clear register; SLVERR or DECERR raises. Returns the response name.

        No specification sentence states the response of a clear write, so it is
        logged (``INFO-CLR-WR-RESP``) and OKAY is not graded; an error response
        means the register did not take the write.
        The checks after the write grade the latch state it leaves.

        A write of a 1 to a clear register starts the clear span of each
        sep_ras_o latch it names.
        """
        if addr == PERIPH_CLEAR_ADDR:
            for n in RAS_PBE_GRADED:
                if v & BIT[n]:
                    self.ras.begin_clear(n)
        elif addr == DMA_CLEAR_ADDR and v & DMA_CLR_MASK:
            self.ras.begin_clear("dma_reg")
        resp, _ = await self._acc(SepAxiOp.WRITE, addr, v)
        name = RESP_NAME.get(resp, str(resp))
        self.logger.info(
            "INFO-CLR-WR-RESP seed=%d addr=0x%08x data=0x%x resp=%s", self.c.seed, addr, v, name
        )
        if resp in (RESP_SLVERR, RESP_DECERR):
            raise AssertionError(f"write 0x{addr:08x} answered {name}")
        return name

    async def _dma_clear_wr0(self) -> str:
        """Write 0 to DMA_BUS_ERR_CLEAR; log the response as ``INFO-DMA-CLR-WR0-RESP``.

        No specification sentence states the response of that write, so OKAY is not
        graded. CTRL-DMA-CLR-WR0-TAKEN requires a response other than SLVERR and
        DECERR: an error response means the register did not take the write, and
        "write 0 keeps the latch" would then prove nothing. Returns the response name.
        """
        resp, _ = await self._acc(SepAxiOp.WRITE, DMA_CLEAR_ADDR, 0)
        name = RESP_NAME.get(resp, str(resp))
        self.logger.info("INFO-DMA-CLR-WR0-RESP seed=%d resp=%s", self.c.seed, name)
        line = f"addr=0x{DMA_CLEAR_ADDR:08x} data=0 resp={name}"
        if resp in (RESP_SLVERR, RESP_DECERR):
            self._fail("CTRL-DMA-CLR-WR0-TAKEN", line)
        self._pass("CTRL-DMA-CLR-WR0-TAKEN", line)
        return name

    def _ras_model(self) -> dict[str, int]:
        return {n: int(bool(self.latched & BIT[n])) for n in RAS_PBE_GRADED}

    async def _periph(self) -> int:
        v = await self._rd_ok(PERIPH_STATUS_ADDR)
        self.ras.settle(RAS_PBE_GRADED, self._ras_model())
        return v

    async def _dma(self) -> int:
        v = await self._rd_ok(DMA_STATUS_ADDR)
        self.ras.settle(("dma_reg",), {})
        return v

    async def _vec(self) -> int:
        await ClockCycles(cocotb.top.clk_i, VEC_SETTLE)
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        v = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, VEC_MASK)
        await NextTimeStep()
        return v

    @staticmethod
    def _b(vec: int, idx: int) -> int:
        return (vec >> idx) & 1

    def _next_op(self) -> str:
        op = self.c.refault_ops[self.op_i % len(self.c.refault_ops)]
        self.op_i += 1
        return op

    async def _spi_alert_wait(self, was_set: bool) -> None:
        """Wait for the spi bit on the RAS tap, at most SPI_ALERT_WIN clocks.

        A bit that was already set shows no edge, so the wait runs the whole
        bound and the alert completes before any later clear.
        """
        tap = cocotb.top.sep_ras_probe_o
        for _ in range(SPI_ALERT_WIN):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            v = tap.value
            if not was_set and v.is_resolvable and int(v) >> SPI_RAS_BIT & 1:
                break
        await NextTimeStep()

    async def _spi_alert_watch(self) -> tuple[int, cocotb.Task]:
        """Read the idle pair of spi_alert_tx_probe_o, then watch for the fired pair.

        The idle pair must be complementary and equal to the pair read before the
        first ALERT_TEST write, when no alert has been sent since reset, so an
        alert still in its handshake is not read as idle. The watch starts before the
        ALERT_TEST write is issued, because the alert receiver acknowledges the
        alert before the write response returns, and returns the first of
        SPI_ALERT_WIN clocks with the fired pair, or -1.
        """
        tap = cocotb.top.spi_alert_tx_probe_o
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        v = tap.value
        idle = int(v) if v.is_resolvable else -1
        await NextTimeStep()
        if idle not in (0b01, 0b10):
            self._fail("CTRL-SPI-ALERT-TX", f"block=spi alert tap {v} before the write (not idle)")
        if self.spi_alert_idle is None:
            self.spi_alert_idle = idle
        elif idle != self.spi_alert_idle:
            self._fail(
                "CTRL-SPI-ALERT-TX",
                f"block=spi alert tap 0b{idle:02b} before the write, "
                f"first idle 0b{self.spi_alert_idle:02b} (alert in handshake)",
            )
        fired = idle ^ SPI_ALERT_PAIR

        async def watch() -> int:
            for i in range(SPI_ALERT_WIN):
                await RisingEdge(cocotb.top.clk_i)
                await ReadOnly()
                w = tap.value
                if w.is_resolvable and int(w) == fired:
                    await NextTimeStep()
                    return i
            await NextTimeStep()
            return -1

        return idle, cocotb.start_soon(watch())

    async def _fault(self, b: str, op: str) -> int:
        """One faulting access to ``b``; grades the response; updates the model.

        The fault of spi is the ALERT_TEST write; it ignores ``op`` and logs the
        response as ``INFO-RESP`` without a grade. CTRL-SPI-ALERT-TX requires the
        fatal_fault alert on spi_alert_tx_probe_o (``hw/sys/sep/doc/spi.adoc:101-104``)
        within SPI_ALERT_WIN clocks of the write issue, and
        CTRL-SPI-ALERT-NO-BRIDGE-ERR requires a response other than SLVERR, so the
        spi bit that CHK-LATCH grades follows the alert and not a bridge error.
        """
        if b in RAS_LATCH:
            self.ras.begin_rise(b)
        if b == "spi":
            idle, watch = await self._spi_alert_watch()
            resp, _ = await self._acc(SepAxiOp.WRITE, SPI_ALERT_ADDR, SPI_ALERT_DATA)
            self.logger.info(
                "INFO-RESP seed=%d block=spi op=alert_test addr=0x%08x resp=%s",
                self.c.seed,
                SPI_ALERT_ADDR,
                RESP_NAME.get(resp, resp),
            )
            # spi.adoc:99-100: a bridge SLVERR also sets the spi bit, so the bit
            # follows the alert only when the write does not answer SLVERR.
            resp_line = f"block=spi op=alert_test resp={RESP_NAME.get(resp, resp)}"
            if resp == RESP_SLVERR:
                self._fail("CTRL-SPI-ALERT-NO-BRIDGE-ERR", resp_line)
            self._pass("CTRL-SPI-ALERT-NO-BRIDGE-ERR", resp_line)
            clk = await watch
            line = (
                f"block=spi idle=0b{idle:02b} fired=0b{idle ^ SPI_ALERT_PAIR:02b} "
                f"alert_clk={clk} window={SPI_ALERT_WIN}"
            )
            if clk < 0:
                self._fail("CTRL-SPI-ALERT-TX", line)
            self._pass("CTRL-SPI-ALERT-TX", line)
            await self._spi_alert_wait(bool(self.latched & BIT[b]))
            self.latched |= BIT[b]
            return resp
        addr = self.c.hole[b]
        # The in-extent hole response of the block (sep_memory_map.rdl, via expected_unbacked).
        if op == "wr":
            self.wr_faults += 1
            exp = expected_unbacked(addr, "w").resp
            resp, _ = await self._acc(SepAxiOp.WRITE, addr, 0xA5A5_0000 | (addr & 0xFFFF))
            line = (
                f"block={b} op=wr addr=0x{addr:08x} resp={RESP_NAME.get(resp, resp)} "
                f"expect={RESP_NAME[exp]}"
            )
            if resp != exp:
                self._fail("CHK-RESP", line)
            self._pass("CHK-RESP", line)
        else:
            exp = expected_unbacked(addr, "r").resp
            resp, _ = await self._acc(SepAxiOp.READ, addr)
            line = (
                f"seed={self.c.seed} block={b} op=rd addr=0x{addr:08x} "
                f"resp={RESP_NAME.get(resp, resp)}"
            )
            if resp != exp:
                close_graded_window(self.logger)
                msg = f"CTRL-RESP FAIL {line} expect={RESP_NAME[exp]}"
                self.logger.error(msg)
                raise AssertionError(msg)
            self.logger.info("CTRL-RESP LOG %s", line)
        self.latched |= BIT[b]
        return resp

    async def _refused_write(self, b: str) -> None:
        """Latch the bit of a ``REFUSED_WR_BLOCKS`` block; another response than SLVERR fails."""
        if b in PARTIAL_REG:
            self.ras.begin_rise(b)
            blk, reg = PARTIAL_REG[b]
            off, n, data = self.c.partial[b]
            addr, exp = blk.addr(reg) + off, RESP_SLVERR
        else:
            (addr, exp), n = PAST_EXT[b], 4
            data = 0xA5A5_0000 | (addr & 0xFFFF)
        resp, _ = await self._acc(SepAxiOp.WRITE, addr, data, nbytes=n)
        line = f"block={b} op=refused_wr addr=0x{addr:08x} resp={RESP_NAME.get(resp, resp)}"
        if resp != exp:
            self._ctrl_missing(f"CTRL-RESP {line} expect={RESP_NAME[exp]}")
        self.logger.info("CTRL-RESP LOG seed=%d %s", self.c.seed, line)
        self.latched |= BIT[b]

    async def _restore(self) -> None:
        """Latch every bit of ``BLOCKS`` that the model holds clear."""
        for b in self.c.block_order:
            if not self.latched & BIT[b]:
                await self._fault(b, self._next_op())

    async def _restore_all(self) -> None:
        """Latch every PERIPH_BUS_ERR_STATUS bit that the model holds clear."""
        await self._restore()
        for b in REFUSED_WR_BLOCKS:
            if not self.latched & BIT[b]:
                await self._refused_write(b)

    def _set_names(self, v: int) -> str:
        return ",".join(n for n in PERIPH_BITS if v & BIT[n]) or "none"

    # ---- legs --------------------------------------------------------------------
    async def _leg_ctrl(self) -> None:
        sim = str(getattr(cocotb, "SIM_NAME", "") or "").lower()
        x_free = "na" if "verilator" in sim else "1"
        p = await self._periph()
        d = await self._dma()
        vec = await self._vec()
        reads = []
        for b in self.c.block_order:
            resp, v = await self._acc(SepAxiOp.READ, LEGAL[b])
            reads.append((b, resp, v))
        p2 = await self._periph()
        d2 = await self._dma()
        vec2 = await self._vec()
        line = (
            f"legal_reads={len(reads)} status=0x{p2 & PERIPH_MASK:x} dma_status=0x{d2 & DMA_MASK:x} "
            f"reset_status=0x{p & PERIPH_MASK:x}/0x{d & DMA_MASK:x} vec40_42="
            f"{self._b(vec2, 40)}{self._b(vec2, 41)}{self._b(vec2, 42)} x_free={x_free} "
            + " ".join(f"{b}:{RESP_NAME.get(r, r)}" for b, r, _ in reads)
        )
        fcs = [
            field_compare(p, SEP_CPU_CTRL.reset32("PERIPH_BUS_ERR_STATUS"), PERIPH_MASK),
            field_compare(d, SEP_CPU_CTRL.reset32("DMA_BUS_ERR_STATUS"), DMA_MASK),
            field_compare(p2, 0, PERIPH_MASK),
            field_compare(d2, 0, DMA_MASK),
        ]
        ok = (
            all(f.ok for f in fcs)
            and (vec & VEC_MASK) == 0
            and (vec2 & VEC_MASK) == 0
            and all(r == RESP_OKAY for _, r, _ in reads)
        )
        if not ok:
            self._fail("CHK-CTRL", line)
        self._pass("CHK-CTRL", line)
        await self._release()

    async def _partial(self, b: str) -> None:
        """Partial write to the register of ``b``: SLVERR, own bit alone; value after it logged."""
        c = self.c
        blk, reg = PARTIAL_REG[b]
        addr = blk.addr(reg)
        fmask = blk.mask32(reg)
        rst = blk.reset32(reg)
        off, n, data = c.partial[b]
        lanes = ((1 << n) - 1) << off
        # Entry read and the full-strobe twin, outside the owner window.
        close_graded_window(self.logger)
        pre = await self._rd_ok(addr)
        st0 = await self._periph()
        resp_c, _ = await self._acc(SepAxiOp.WRITE, addr, rst)
        st1 = await self._periph()
        vec_c = await self._vec()
        ctl = (
            f"block={b} reg={reg} addr=0x{addr:08x} wdata=0x{rst:x} strobe=0xf "
            f"resp={RESP_NAME.get(resp_c, resp_c)} status_before=0x{st0 & PERIPH_MASK:02x} "
            f"status_after=0x{st1 & PERIPH_MASK:02x} vec42={self._b(vec_c, 42)}"
        )
        self.logger.info("CTRL-FULL-STROBE LOG seed=%d %s", c.seed, ctl)
        if resp_c != RESP_OKAY or st0 & PERIPH_MASK or st1 & PERIPH_MASK or self._b(vec_c, 42):
            self._ctrl_missing(f"CTRL-FULL-STROBE {ctl} expect=OKAY,status=0,vec42=0")
        # The graded partial write.
        await self._open()
        mk = self.pulses.mark()
        exp_resp = RESP_SLVERR
        self.ras.begin_rise(b)
        resp, _ = await self._acc(SepAxiOp.WRITE, addr + off, data, nbytes=n)
        st = await self._periph()
        vec = await self._vec()
        post = await self._rd_ok(addr)
        pulses = self.pulses.clocks(mk, PROBE_SET[b])
        f_st = field_compare(st, BIT[b], PERIPH_MASK)
        f_pre = field_compare(pre, rst, fmask)
        f_post = field_compare(post, rst, fmask)
        line = (
            f"block={b} reg={reg} addr=0x{addr + off:08x} lanes=0x{lanes:x} "
            f"owned=0x{_owned_bytes(fmask):x} wdata=0x{data:x} resp={RESP_NAME.get(resp, resp)} "
            f"expect={RESP_NAME[exp_resp]} fault_pulse_clks={pulses} "
            f"status=0x{st & PERIPH_MASK:02x} exp_status=0x{BIT[b]:02x} vec42={self._b(vec, 42)} "
            f"pre=0x{pre:08x} rdl_reset=0x{rst:x} field_mask=0x{fmask:x} "
            f"status[{f_st.fields()}] pre[{f_pre.fields()}]"
        )
        ok = (
            resp == exp_resp and len(pulses) >= 1 and f_st.ok and self._b(vec, 42) == 1 and f_pre.ok
        )
        if not ok:
            self._fail("CHK-PARTIAL-WR", line)
        self._pass("CHK-PARTIAL-WR", line)
        # No specification sentence states the register value after a refused
        # partial write: the read after it is logged only.
        self.logger.info(
            "INFO-PARTIAL-KEPT LOG seed=%d block=%s reg=%s pre=0x%08x chk=CHK-PARTIAL-WR post=0x%08x "
            "rdl_reset=0x%x field_mask=0x%x post_fields_equal_reset=%d",
            c.seed,
            b,
            reg,
            pre,
            post,
            rst,
            fmask,
            int(f_post.ok),
        )
        if fmask != 0xFFFF_FFFF:
            self.logger.info(
                "INFO-PARTIAL-RSVD LOG seed=%d block=%s reg=%s pre_raw=0x%08x post_raw=0x%08x "
                "reason=bits_outside_the_rdl_fields_have_no_stated_value",
                c.seed,
                b,
                reg,
                pre,
                post,
            )
        self.latched |= BIT[b]
        text, ok = await self._clear_write(BIT[b])
        line = f"block={b} clear=0x{BIT[b]:02x} {text}"
        if not ok:
            self._fail("CHK-PARTIAL-CLR", line)
        self._pass("CHK-PARTIAL-CLR", line)
        await self._release()

    async def _zero_strobe(self, b: str) -> None:
        """8-byte beat that strobes only the low word: OKAY, low word stored, high word kept."""
        zp = ZERO_STROBE_REG[b]
        if zp.lo % 8 or zp.hi != zp.lo + 4:
            raise AssertionError(f"{b} {zp.names} 0x{zp.lo:08x} is not an 8-byte pair")
        hold, val = self.c.zero_hold[b], self.c.zero_lo[b]
        await self._wr_hold(zp.hi, hold)
        pre = await self._rd_ok(zp.hi)
        if pre != hold:
            self._ctrl_missing(
                f"CTRL-ZERO-STROBE-HOLD block={b} {zp.names} wrote=0x{hold:08x} read=0x{pre:08x}"
            )
        if zp.w1c_set is not None:
            await self._wr_hold(zp.w1c_set, val)
        lo_pre = await self._rd_ok(zp.lo)
        lo_want = lo_pre & ~val if zp.w1c_set is not None else val
        if zp.w1c_set is not None and lo_pre & val != val:
            self._ctrl_missing(
                f"CTRL-ZERO-STROBE-HOLD block={b} {zp.names} set=0x{val:08x} read=0x{lo_pre:08x}"
            )
        self.logger.info(
            "CTRL-ZERO-STROBE-HOLD LOG seed=%d block=%s pair=%s hold=0x%08x pre=0x%08x lo_pre=0x%08x",
            self.c.seed,
            b,
            zp.names,
            hold,
            pre,
            lo_pre,
        )
        mk = self.pulses.mark()
        resps, beats = [], []
        for _ in range(zp.lo_writes):
            aw = cocotb.start_soon(capture_addr_handshake("aw"))
            w = cocotb.start_soon(capture_w_handshake())
            resp, _ = await self._acc(SepAxiOp.WRITE, zp.lo, val, size=3)
            resps.append(resp)
            beats.append((take_handshake(aw), take_handshake(w)))
        st = await self._periph()
        d = await self._dma()
        vec = await self._vec()
        post = await self._rd_ok(zp.hi)
        lo_post = await self._rd_ok(zp.lo)
        pulses = self.pulses.clocks(mk, PROBE_SET[b])
        beat = " ".join(
            f"aw={a and {k: hex(v) for k, v in a.items()}} wstrb={w and hex(w['strb'])}"
            for a, w in beats
        )
        if any(
            not a
            or not w
            or (a["addr"], a["size"], a["len"]) != (zp.lo, 3, 0)
            or w["strb"] != ZERO_STROBE_WSTRB
            for a, w in beats
        ):
            self._ctrl_missing(f"CTRL-ZERO-STROBE-BEAT block={b} {beat}")
        self.logger.info("CTRL-ZERO-STROBE-BEAT LOG seed=%d block=%s %s", self.c.seed, b, beat)
        line = (
            f"block={b} pair={zp.names} addr=0x{zp.lo:08x} {beat} writes={zp.lo_writes} "
            f"resp={','.join(RESP_NAME.get(r, str(r)) for r in resps)} "
            f"lo_pre=0x{lo_pre:08x} lo_wdata=0x{val:08x} lo_post=0x{lo_post:08x} "
            f"lo_want=0x{lo_want:08x} "
            f"zero_strobe_word=0x{zp.hi:08x} hold=0x{hold:08x} pre=0x{pre:08x} post=0x{post:08x} "
            f"periph=0x{st & PERIPH_MASK:02x} dma=0x{d & DMA_MASK:x} "
            f"vec40={self._b(vec, 40)} vec42={self._b(vec, 42)} fault_pulse_clks={pulses}"
        )
        ok = (
            all(r == RESP_OKAY for r in resps)
            and lo_post == lo_want
            and post == hold
            and not st & PERIPH_MASK
            and not d & DMA_MASK
            and not self._b(vec, 40)
            and not self._b(vec, 42)
            and not pulses
        )
        if not ok:
            self._fail("CHK-ZERO-STROBE", line)
        self._pass("CHK-ZERO-STROBE", line)
        if zp.lo_reset is not None:
            for _ in range(zp.lo_writes):
                await self._wr_hold(zp.lo, zp.lo_reset, "CTRL-ZERO-STROBE-RESTORE")
        if zp.hi_reset is not None:
            await self._wr_hold(zp.hi, zp.hi_reset, "CTRL-ZERO-STROBE-RESTORE")

    async def _wr_hold(self, addr: int, v: int, tag: str = "CTRL-ZERO-STROBE-HOLD") -> None:
        resp, _ = await self._acc(SepAxiOp.WRITE, addr, v)
        if resp != RESP_OKAY:
            self._ctrl_missing(f"{tag} write 0x{addr:08x}=0x{v:08x} answered {resp}")

    async def _leg_zero_strobe(self) -> None:
        """Outside the owner window: a zero-strobe write latches nothing to sample."""
        close_graded_window(self.logger)
        for b in self.c.zero_order:
            await self._zero_strobe(b)
        await self._open()

    async def _leg_partial(self) -> None:
        for b in self.c.partial_order:
            await self._partial(b)

    async def _past_ext(self, b: str) -> None:
        """Refused write to the past-extent word of ``b``: SLVERR, own bit alone, then its clear."""
        addr, exp_resp = PAST_EXT[b]
        await self._open()
        mk = self.pulses.mark()
        resp, _ = await self._acc(SepAxiOp.WRITE, addr, 0xA5A5_0000 | (addr & 0xFFFF))
        st = await self._periph()
        vec = await self._vec()
        pulses = self.pulses.clocks(mk, PROBE_SET[b])
        f_st = field_compare(st, BIT[b], PERIPH_MASK)
        line = (
            f"block={b} addr=0x{addr:08x} resp={RESP_NAME.get(resp, resp)} "
            f"expect={RESP_NAME[exp_resp]} fault_pulse_clks={pulses} "
            f"status=0x{st & PERIPH_MASK:02x} exp_status=0x{BIT[b]:02x} vec42={self._b(vec, 42)} "
            f"status[{f_st.fields()}]"
        )
        if resp != exp_resp or not pulses or not f_st.ok or self._b(vec, 42) != 1:
            self._fail("CHK-PAST-EXT-WR", line)
        self._pass("CHK-PAST-EXT-WR", line)
        self.latched |= BIT[b]
        exp_set, got_set = self._past_ext_model(), self.ras.past_ext_levels()
        text, ok = await self._clear_write(BIT[b])
        line = f"block={b} clear=0x{BIT[b]:02x} {text}"
        if not ok:
            self._fail("CHK-PAST-EXT-CLR", line)
        self._pass("CHK-PAST-EXT-CLR", line)
        exp_clr, got_clr = self._past_ext_model(), self.ras.past_ext_levels()
        self.past_ext_tap[b] = (got_set[b], got_clr[b])
        line = (
            f"block={b} after_fault={got_set} exp_after_fault={exp_set} "
            f"after_clear={got_clr} exp_after_clear={exp_clr}"
        )
        if got_set != exp_set or got_clr != exp_clr:
            self._fail("CHK-RAS-PAST-EXT", line)
        self._pass("CHK-RAS-PAST-EXT", line)
        await self._release()

    def _past_ext_model(self) -> dict[str, str]:
        """Expected csrng and edn tap levels: the latch model of PERIPH_BUS_ERR_STATUS."""
        return {n: str(int(bool(self.latched & BIT[n]))) for n in PAST_EXT_BLOCKS}

    async def _leg_past_ext(self) -> None:
        for b in PAST_EXT_BLOCKS:
            await self._past_ext(b)

    async def _leg_src_rise(self) -> None:
        """CHK-SRC41/42/43-RISE and INFO-SRC41/42/43-COINCIDENT over the run since the watcher mark.

        After each check passes, the bit of its source joins ``exo_pass``,
        which releases the held ``cp_src_exclusive_other`` rises of that
        source; the label returns to 0 after the last check.
        """
        released = 0
        for src in RISE_SRC:
            key = f"s{src}"
            try:
                rises = self.vw.rises_since(self.vw_mark, key)
            except AssertionError as exc:
                # An idle or dead watcher.
                self._fail(f"CHK-SRC{src}-RISE", f"src={src} vec_bit={vec_bit(src)} {exc}")
            line = (
                f"src={src} vec_bit={vec_bit(src)} rises={len(rises)} "
                f"rise_clks={[r.clk for r in rises][:8]}"
            )
            if not rises:
                self._fail(f"CHK-SRC{src}-RISE", line)
            moved = self.vw.smears_since(self.vw_mark, key)
            self.logger.info(
                "INFO-SRC%d-COINCIDENT seed=%d src=%d vec_bit=%d rises=%d coincident=%d moved=%s",
                src,
                self.c.seed,
                src,
                vec_bit(src),
                len(rises),
                len(moved),
                [
                    (clk, [b for b in range(m.bit_length()) if (m >> b) & 1])
                    for clk, m in moved[:16]
                ],
            )
            self._pass(f"CHK-SRC{src}-RISE", line)
            released |= exo_pass_bit(src)
            set_exo_pass(released, self.logger)
            await ClockCycles(cocotb.top.clk_i, LABEL_CLK)
        set_exo_pass(0, self.logger)

    async def _leg_latch(self) -> None:
        resps = []
        for b in self.c.block_order:
            await self._arm()
            resps.append(await self._fault(b, "wr"))
            st = await self._periph()
            vec = await self._vec()
            fc = field_compare(st, self.latched, PERIPH_MASK)
            line = (
                f"set={self._set_names(self.latched)} status=0x{st & PERIPH_MASK:02x} "
                f"vec42={self._b(vec, 42)} resp="
                + ",".join(RESP_NAME[r] for r in resps)
                + f" [{fc.fields()}]"
            )
            if not fc.ok or self._b(vec, 42) != 1:
                self._fail("CHK-LATCH", line)
            self._pass("CHK-LATCH", line)
            orl = f"vec42={self._b(vec, 42)} status=0x{st & PERIPH_MASK:02x}"
            if self._b(vec, 42) != int(bool(st & PERIPH_MASK)):
                self._fail("CHK-OR", orl)
            self._pass("CHK-OR", orl)
            await self._release()

    async def _info_hole(
        self, init: str, block: str, addr: int, access, expect: str = ""
    ) -> tuple[int, int]:
        """INFO-BRIDGE-HOLE: one unbacked-word read and the fault latch state around it.

        No line states whether a fault in a block outside the
        PERIPH_BUS_ERR_STATUS bits, or a fault from the SI, latches a bit. The
        line logs the response, the read data, the status, vector bit 42 and
        the fault pulses; a bit the access set is cleared again so the stimulus
        model holds. Returns the response and the read data.
        """
        before = await self._periph()
        mark = self.pulses.mark()
        resp, rdata = await access()
        st = await self._periph()
        vec = await self._vec()
        pulse = 0
        for _clk, v in self.pulses.recs[mark:]:
            pulse |= v
        self.logger.info(
            "INFO-BRIDGE-HOLE init=%s block=%s addr=0x%08x resp=%s rdata=0x%08x "
            "periph_status=0x%x vec42=%d err_pulse=0x%x%s%s",
            init,
            block,
            addr,
            RESP_NAME.get(resp, resp),
            rdata,
            st & PERIPH_MASK,
            self._b(vec, 42),
            pulse,
            f" map={expect}" if expect else "",
            " chk=CHK-BRIDGE-HOLE-SI" if init == "si" else "",
        )
        new = st & PERIPH_MASK & ~before
        if new:
            await self._wr_ok(PERIPH_CLEAR_ADDR, new)
        return resp, rdata

    async def _leg_other_holes(self) -> None:
        close_graded_window(self.logger)
        # No sentence states whether these accesses latch a bit, so the bits at
        # 0 are not compared until the next status read after the leg.
        hole_off = [n for n in RAS_PBE_GRADED if not self.latched & BIT[n]]
        self.ras.suspend(hole_off)
        mon = self.env.axi_monitor
        for name, (_kind, addr) in self.c.other.items():
            exp = expected_unbacked(addr, "r")

            # A DECERR credit only where the map states DECERR, so a DECERR
            # elsewhere fails on the bus monitor.
            async def _lsu(addr: int = addr, decerr: bool = exp.resp == RESP_DECERR):
                if decerr:
                    mon.arm_expected_decerr(1)
                resp, rdata = await self._acc(SepAxiOp.READ, addr)
                if decerr and resp != RESP_DECERR:
                    mon.release_expected_decerr(1)
                return resp, rdata

            expect = f"{RESP_NAME[exp.resp]}/0x{exp.rdata:08x}"
            await self._info_hole("lsu", name, addr, _lsu, expect)
        ibank = SepFilterBank(self, "in")
        await ibank.program(
            0,
            FilterEntry(
                start=self.c.si_hole,
                end=self.c.si_hole + 3,
                enabled=True,
                read_allowed=True,
                allow_ns=True,
            ),
        )

        async def _si() -> tuple[int, int]:
            ext = self.env.ext_axi_monitor
            ext.open_error_rdata_window()
            seq = SepAxiAccessSeq(
                "si_hmac_hole",
                op=SepAxiOp.READ,
                addr=self.c.si_hole,
                length=4,
                size=2,
                allow_ungraded_read_resp=True,
            )
            try:
                await self.start_ext_seq(seq)
            finally:
                ext.close_error_rdata_window()
            if seq.timed_out:
                raise AssertionError(f"SI read 0x{self.c.si_hole:08x} timed out")
            return seq.resp_code, seq.rdata & 0xFFFF_FFFF

        resp, rdata = await self._info_hole("si", "hmac", self.c.si_hole, _si)
        si_exp = expected_unbacked(self.c.si_hole, "r")
        line = (
            f"init=si block=hmac addr=0x{self.c.si_hole:08x} resp={RESP_NAME.get(resp, resp)} "
            f"rdata=0x{rdata:08x} expect={RESP_NAME.get(si_exp.resp, si_exp.resp)}/0x{si_exp.rdata:08x} "
            f"({si_exp.cell})"
        )
        if (resp, rdata) != (si_exp.resp, si_exp.rdata):
            self._fail("CHK-BRIDGE-HOLE-SI", line)
        self._pass("CHK-BRIDGE-HOLE-SI", line)
        await ibank.restore_reset(0)
        self.ras_chk.info(
            "RAS-PERIPH_BUS_ERR-HOLE",
            not_compared=hole_off or "none",
            high_clk=[f"{n}:{self.ras.off_high[n]}" for n in hole_off] or "none",
        )
        self.ras.resume(hole_off)

    async def _dma_reg_fault(self) -> tuple[int, int]:
        self.ras.begin_rise("dma_reg")
        resp, _ = await self._acc(SepAxiOp.READ, dma_reg_unmapped_addr())
        self.logger.info(
            "CTRL-RESP LOG seed=%d block=dma_reg op=rd addr=0x%08x resp=%s",
            self.c.seed,
            dma_reg_unmapped_addr(),
            RESP_NAME.get(resp, resp),
        )
        return resp, await self._dma()

    async def _leg_dma_reg(self) -> None:
        close_graded_window(self.logger)
        resp, d = await self._dma_reg_fault()
        vec = await self._vec()
        self.ctrl_reg_path_err = int(bool(d & DMA_REG_PATH_BIT))
        self.logger.info(
            "CTRL-LATCH LOG seed=%d block=dma_reg resp=%s dma_status=0x%x vec40=%d",
            self.c.seed,
            RESP_NAME.get(resp, resp),
            d & DMA_MASK,
            self._b(vec, 40),
        )
        if resp != RESP_SLVERR or (d & DMA_MASK) != DMA_REG_PATH_BIT or self._b(vec, 40) != 1:
            self._ctrl_missing(
                f"CTRL-LATCH dma_reg set-up resp={resp} dma_status=0x{d:x} vec40={self._b(vec, 40)}"
            )
        # Precondition read of PERIPH_BUS_ERR_STATUS, outside the owner window.
        p = await self._periph()
        await self._open()
        pc = await self._acc(SepAxiOp.READ, PERIPH_CLEAR_ADDR)
        dc = await self._acc(SepAxiOp.READ, DMA_CLEAR_ADDR)
        f1 = field_compare(pc[1], 0, PERIPH_CLR_MASK)
        f2 = field_compare(dc[1], 0, DMA_CLR_MASK)
        line = (
            f"periph_status=0x{p & PERIPH_MASK:x} periph_clear=0x{pc[1] & PERIPH_CLR_MASK:x} "
            f"dma_status=0x{d & DMA_MASK:x} dma_clear=0x{dc[1] & DMA_CLR_MASK:x} "
            f"resp={RESP_NAME.get(pc[0])}/{RESP_NAME.get(dc[0])} periph_clear[{f1.fields()}] "
            f"dma_clear[{f2.fields()}]"
        )
        if (
            not (p & PERIPH_MASK)
            or not (d & DMA_MASK)
            or not f1.ok
            or not f2.ok
            or pc[0] != RESP_OKAY
            or dc[0] != RESP_OKAY
        ):
            self._fail("CHK-CLR-READ0", line)
        self._pass("CHK-CLR-READ0", line)
        await self._release()
        # Register-path write of 0, then the write of 1.
        await self._arm()
        r0 = await self._dma_clear_wr0()
        d0 = await self._dma()
        v0 = await self._vec()
        line = (
            f"write0=still_set write0_resp={r0} reg_path_err={int(bool(d0 & DMA_REG_PATH_BIT))} "
            f"vec40={self._b(v0, 40)} dma_status=0x{d0 & DMA_MASK:x}"
        )
        if (d0 & DMA_MASK) != DMA_REG_PATH_BIT or self._b(v0, 40) != 1:
            self._fail("CHK-DMA-CLR", line)
        self._pass("CHK-DMA-CLR", line)
        await self._release()
        # Register-path write of 1 with reg_path_err alone set: both latches
        # read 0 after it (sep_cpu_ctrl.rdl:385-396, DMA_BUS_ERR_CLEAR "Write 1
        # to clear both DMA_BUS_ERR_STATUS bits") and source 41 falls with its
        # latch (interrupts.adoc:237-243).
        await self._arm()
        wr1 = await self._wr_ok(DMA_CLEAR_ADDR, 1)
        d1 = await self._dma()
        v1 = await self._vec()
        line = (
            f"cell=reg_clear write1_resp={wr1} reg_path_err={int(bool(d1 & DMA_REG_PATH_BIT))} "
            f"host_path_err={int(bool(d1 & DMA_HOST_PATH_BIT))} vec40={self._b(v1, 40)} "
            f"vec41={self._b(v1, 41)} dma_status=0x{d1 & DMA_MASK:x} exp_dma_status=0x0"
        )
        if d1 & DMA_MASK or self._b(v1, 40) or self._b(v1, 41):
            self._fail("CHK-DMA-CLR", line)
        self._pass("CHK-DMA-CLR", line)
        await self._release()

    async def _clear_write(self, bits: int) -> tuple[str, bool]:
        """Write ``bits`` to the clear register and grade against the stimulus model.

        The expected latch set before the write is the model set of the faults
        this leaf drove (``self.latched``) and after it that set minus ``bits``;
        neither comes from a status read. Returns (compare text, ok).
        """
        exp_before = self.latched & PERIPH_MASK
        before = await self._periph()
        mk = self.pulses.mark()
        resp = await self._wr_ok(PERIPH_CLEAR_ADDR, bits)
        self.latched &= ~bits
        exp_after = self.latched & PERIPH_MASK
        after = await self._periph()
        vec = await self._vec()
        self._clear_taken(mk, bits, exp_before)
        fb = field_compare(before, exp_before, PERIPH_MASK)
        fc = field_compare(after, exp_after, PERIPH_MASK)
        text = (
            f"before=0x{before & PERIPH_MASK:02x} exp_before=0x{exp_before:02x} "
            f"write=0x{bits:02x} resp={resp} after=0x{after & PERIPH_MASK:02x} exp_after=0x{exp_after:02x} "
            f"vec42={self._b(vec, 42)} [{fc.fields()}]"
        )
        ok = fb.ok and fc.ok and self._b(vec, 42) == int(bool(exp_after))
        return text, ok

    def _clear_taken(self, mark: int, bits: int, exp_before: int) -> None:
        """CTRL-CLR-TAKEN: each written bit with a clear pulse shows that pulse since ``mark``."""
        pulsed = [n for n in PERIPH_BITS if n in PROBE_CLR and bits & BIT[n]]
        if not pulsed:
            return
        clks = {n: self.pulses.clocks(mark, PROBE_CLR[n]) for n in pulsed}
        line = f"write=0x{bits:02x} latched_before=0x{exp_before:02x} " + " ".join(
            f"{n}_clear_clks={clks[n]}" for n in pulsed
        )
        if not all(clks.values()):
            missing = ",".join(n for n in pulsed if not clks[n])
            self._fail("CTRL-CLR-TAKEN", f"{line} missing={missing}")
        self._pass("CTRL-CLR-TAKEN", line)

    async def _clear_step(self, chk: str, bits: int, tag: str) -> None:
        exp_before = self.latched & PERIPH_MASK
        nb = bin(exp_before).count("1")
        nv = f"step={tag} latched_before=0x{exp_before:02x} bits={nb}"
        if nb < 2:
            self._fail("CTRL-NONVAC", nv)
        self._pass("CTRL-NONVAC", nv)
        text, ok = await self._clear_write(bits)
        line = f"{tag} {text}"
        if not ok:
            self._fail(chk, line)
        self._pass(chk, line)

    async def _leg_matrix(self) -> None:
        open_graded_window(TEST, self.logger)
        for b in self.c.clear_order:
            await self._arm()
            await self._restore_all()
            await self._clear_step("CHK-CLR-MATRIX", BIT[b], f"cleared={b} latched")
            await self._release()
        # Drain to zero, one latched bit at a time in the clear order. The
        # restore faults are graded by CHK-RESP and by the first drain step's
        # comparison of the status before the clear with the model.
        await self._arm()
        await self._restore_all()
        order = self.c.clear_order
        for k, b in enumerate(order):
            if k:
                await self._arm()
            text, ok = await self._clear_write(BIT[b])
            line = f"drain={k + 1}/{len(order)} cleared={b} {text}"
            if not ok:
                self._fail("CHK-CLR-MATRIX", line)
            self._pass("CHK-CLR-MATRIX", line)
            await self._release()
        # Clears of an unlatched bit beside the latched bits of BLOCKS.
        for b in order:
            if b in BLOCKS:
                continue
            await self._arm()
            await self._restore()
            await self._clear_step("CHK-CLR-MATRIX", BIT[b], f"cleared={b} unlatched")
            await self._release()

    async def _leg_masks(self) -> None:
        # The bits of REFUSED_WR_BLOCKS are clear when the leg starts and stay
        # clear through the first pass; the second pass latches all bits.
        for latched, restore in (("blocks", self._restore), ("all", self._restore_all)):
            for k, mk in enumerate(self.c.masks):
                await self._arm()
                await restore()
                await self._clear_step(
                    "CHK-MASK", mk, f"step={k + 1} latched={latched} mask=0x{mk:02x}"
                )
                await self._release()

    async def _leg_again(self) -> None:
        c = self.c
        await self._arm()
        await self._restore_all()
        exp_full = self.latched & PERIPH_MASK
        full = await self._periph()
        b = c.retrig_clear
        await self._wr_ok(PERIPH_CLEAR_ADDR, BIT[b])
        self.latched &= ~BIT[b]
        exp_mid = self.latched & PERIPH_MASK
        mid = await self._periph()
        await self._fault(b, self._next_op())
        after = await self._periph()
        vec = await self._vec()
        others = after & ~BIT[b] & PERIPH_MASK
        exp_others = self.latched & ~BIT[b]
        line = (
            f"block={b} relatched={int(bool(after & BIT[b]))} others_kept=0x{others:02x} "
            f"restored_status=0x{full & PERIPH_MASK:02x} exp_restored=0x{exp_full:02x} "
            f"cleared_status=0x{mid & PERIPH_MASK:02x} exp_cleared=0x{exp_mid:02x} "
            f"after=0x{after & PERIPH_MASK:02x} vec42={self._b(vec, 42)}"
        )
        if (
            (full & PERIPH_MASK) != exp_full
            or (mid & PERIPH_MASK) != exp_mid
            or not after & BIT[b]
            or others != exp_others
            or self._b(vec, 42) != 1
        ):
            self._fail("CHK-AGAIN", line)
        self._pass("CHK-AGAIN", line)
        await self._release()
        b2 = c.retrig_set
        # Precondition read; the arm after it drops its outcomes.
        before = await self._periph()
        await self._arm()
        exp_after = self.latched & PERIPH_MASK
        await self._fault(b2, self._next_op())
        after = await self._periph()
        line = (
            f"block={b2} still_set=1 before=0x{before & PERIPH_MASK:02x} "
            f"after=0x{after & PERIPH_MASK:02x} exp_after=0x{exp_after:02x} "
            f"others_kept=0x{after & ~BIT[b2] & PERIPH_MASK:02x}"
        )
        if (
            not before & BIT[b2]
            or (after & PERIPH_MASK) != (before & PERIPH_MASK)
            or (after & PERIPH_MASK) != exp_after
        ):
            self._fail("CHK-AGAIN", line)
        self._pass("CHK-AGAIN", line)
        await self._release()

    # ---- DMA host path -------------------------------------------------------------
    async def _idle_check(self, tag: str, bus_err: int | None = None) -> None:
        """CTRL-DMA-IDLE: STATUS.BUSY and STATUS.ERROR clear, and DMA_BUS_ERR_STATUS
        clear when ``bus_err`` is given."""
        st = await self.dma.read_status()
        line = (
            f"seed={self.c.seed} {tag}: status=0x{st.raw:x} busy={int(bool(st.raw & ST_BUSY))} "
            f"error={int(bool(st.raw & ST_ERROR))}"
        )
        if bus_err is not None:
            line += f" bus_err_status=0x{bus_err & DMA_MASK:02x}"
        if st.raw & (ST_BUSY | ST_ERROR) or (bus_err or 0) & DMA_MASK:
            self._ctrl_missing(f"DMA-IDLE {line}")
        self.logger.info("CTRL-DMA-IDLE seen %s", line)

    async def _w1c_error(self) -> None:
        await self.dma.wr(_D.addr("STATUS"), ST_ERROR)

    async def _failing_copy(self, size: int) -> tuple[object, int, int]:
        """A copy from the outbound window whose source reads answer SLVERR."""
        dut = cocotb.top
        await self.dma.program_transfer(src=self.c.dma_src, dst=DST, total=size, chunk=size)
        m_ar = self.out.mark()
        m_r = self.out_rsp.mark()
        dut.smn_outbound_rd_slverr_i.value = 1
        await self.dma.go()
        st = None
        for _ in range(ERR_POLL_BOUND):
            st = await self.dma.read_status()
            if st.error or st.done:
                break
        dut.smn_outbound_rd_slverr_i.value = 0
        ars = len(self.out.since(m_ar, "ar"))
        slv = sum(1 for b in self.out_rsp.since(m_r, "r") if b.resp == RESP_SLVERR)
        return st, ars, slv

    async def _leg_host(self) -> None:
        c = self.c
        close_graded_window(self.logger)
        await self._wr_ok(DMA_CLEAR_ADDR, 1)
        bus_err = await self._dma()
        for idx, ns in zip(OUT_PAIR, (False, True)):
            await self.obank.program(
                idx,
                FilterEntry(
                    start=WIN_LO,
                    end=WIN_HI,
                    enabled=True,
                    read_allowed=True,
                    write_allowed=False,
                    allow_ns=ns,
                    allow_burst=True,
                    src_id=0,
                ),
            )
        await self.dma.program_range(0x0, 0xFFFF_FFFF, valid=True)
        await self.dma.wr(_D.addr("ADDR_SPACE_ID"), ASID_RESET)
        await self._idle_check("before host copy", bus_err)
        await self._open()
        st, ars, slv = await self._failing_copy(c.dma_size)
        ecode = await self.dma.rd(_D.addr("ERROR_CODE"))
        d = await self._dma()
        vec = await self._vec()
        line = (
            f"side=src slverr_reads={slv} src_reads={ars} error={st.error} "
            f"bus_error={int(bool(ecode & BUS_ERROR))} bus_err_status=0x{d & DMA_MASK:02x} "
            f"vec41={self._b(vec, 41)} vec40={self._b(vec, 40)} "
            f"ctrl_reg_path_err={self.ctrl_reg_path_err} done={st.done} "
            f"error_code=0x{ecode:x} size={c.dma_size} src=0x{c.dma_src:08x}"
        )
        ok = (
            slv >= 1
            and st.error == 1
            and ecode & BUS_ERROR
            and (d & DMA_MASK) == DMA_HOST_PATH_BIT
            and self._b(vec, 41) == 1
            and self._b(vec, 40) == 0
            and self.ctrl_reg_path_err == 1
        )
        if not ok:
            self._fail("CHK-HOST", line)
        self._pass("CHK-HOST", line)
        await self._release()

        # A write of 1 to STATUS.ERROR leaves the host-path latch and source 42.
        await self._arm()
        await self._w1c_error()
        st_w = await self.dma.read_status()
        d = await self._dma()
        vec = await self._vec()
        line = (
            f"after=status_error_w1c error={st_w.error} "
            f"host_path_err={int(bool(d & DMA_HOST_PATH_BIT))} "
            f"bus_err_status=0x{d & DMA_MASK:02x} vec41={self._b(vec, 41)}"
        )
        if st_w.error != 0 or not d & DMA_HOST_PATH_BIT or self._b(vec, 41) != 1:
            self._fail("CHK-DMA-HOST-HOLD", line)
        self._pass("CHK-DMA-HOST-HOLD", line)
        await self._release()

        # Host-path clear cells; cell=host_only is the control of CHK-DMA-HOST-HOLD.
        before = d & DMA_MASK
        await self._arm()
        r0 = await self._dma_clear_wr0()
        a0 = await self._dma()
        await self._wr_ok(DMA_CLEAR_ADDR, 1)
        a1 = await self._dma()
        v1 = await self._vec()
        line = (
            f"cell=host_only before=0x{before:x} write0_resp={r0} after_write0=0x{a0 & DMA_MASK:x} "
            f"after_write1=0x{a1 & DMA_MASK:x} vec40={self._b(v1, 40)} vec41={self._b(v1, 41)}"
        )
        if (
            before != DMA_HOST_PATH_BIT
            or (a0 & DMA_MASK) != DMA_HOST_PATH_BIT
            or a1 & DMA_MASK
            or self._b(v1, 40)
            or self._b(v1, 41)
        ):
            self._fail("CHK-DMA-CLR", line)
        self._pass("CHK-DMA-CLR", line)
        await self._release()
        close_graded_window(self.logger)
        await self._w1c_error()
        await self._idle_check("before second host copy")
        # cell=both: a second host-path fault and a register-path fault, then the
        # write of 0 and the write of 1.
        await self._open()
        st2, _, slv2 = await self._failing_copy(c.dma_size)
        if not st2.error or not slv2:
            self._fail("CHK-DMA-CLR", f"cell=both set-up copy: {st2.fmt()} slverr_reads={slv2}")
        resp_r, d_r = await self._dma_reg_fault()
        before = d_r & DMA_MASK
        vb = await self._vec()
        r0 = await self._dma_clear_wr0()
        a0 = await self._dma()
        await self._wr_ok(DMA_CLEAR_ADDR, 1)
        a1 = await self._dma()
        v1 = await self._vec()
        line = (
            f"cell=both reg_fault_resp={RESP_NAME.get(resp_r, resp_r)} before=0x{before:x} "
            f"before_vec40={self._b(vb, 40)} before_vec41={self._b(vb, 41)} "
            f"write0_resp={r0} after_write0=0x{a0 & DMA_MASK:x} "
            f"after_write1=0x{a1 & DMA_MASK:x} vec40={self._b(v1, 40)} vec41={self._b(v1, 41)}"
        )
        both = DMA_HOST_PATH_BIT | DMA_REG_PATH_BIT
        if (
            resp_r != RESP_SLVERR
            or before != both
            or self._b(vb, 40) != 1
            or self._b(vb, 41) != 1
            or (a0 & DMA_MASK) != both
            or a1 & DMA_MASK
            or self._b(v1, 40)
            or self._b(v1, 41)
        ):
            self._fail("CHK-DMA-CLR", line)
        self._pass("CHK-DMA-CLR", line)
        await self._release()
        close_graded_window(self.logger)
        st_c = await self.dma.read_status()
        ecode_c = await self.dma.rd(_D.addr("ERROR_CODE"))
        self.logger.info(
            "INFO-DMA-HOST-CLR LOG seed=%d after=dma_bus_err_clear error=%d bus_error=%d "
            "reason=no_sentence_states_whether_dma_bus_err_clear_changes_the_dma_report",
            self.c.seed,
            st_c.error,
            int(bool(ecode_c & BUS_ERROR)),
        )
        await self._w1c_error()

    # ---- same-cycle races -------------------------------------------------------------
    def _vip(self):
        return self.env.axi_agent.driver.axi

    async def _vip_wr(self, addr: int, data: int, axi_id: int = 0) -> int:
        r = await self._vip().write_bytes_result(
            addr,
            (data & 0xFFFF_FFFF).to_bytes(4, "little"),
            size=2,
            id=axi_id,
            check_response=False,
            timeout_ns=VIP_NS,
        )
        return r.resp

    async def _vip_rd(self, addr: int, axi_id: int = 0) -> int:
        r = await self._vip().read_bytes_result(
            addr, 4, size=2, id=axi_id, check_response=False, timeout_ns=VIP_NS
        )
        return r.resp

    async def _pair(self, first, second, gap: int) -> tuple:
        """Start ``first``; ``gap`` clocks later start ``second``; await both."""
        t1 = cocotb.start_soon(first)
        if gap:
            await ClockCycles(cocotb.top.clk_i, gap)
        t2 = cocotb.start_soon(second)
        return await t1, await t2

    def _next_offset(self, tried: set, d: int, delta: int) -> int | None:
        est = d + delta
        for cand in (est, est + 1, est - 1, est + 2, est - 2):
            if abs(cand) <= RACE_RANGE and cand not in tried:
                return cand
        for cand in range(-RACE_RANGE, RACE_RANGE + 1):
            if cand not in tried:
                return cand
        return None

    async def _race_periph(self, b: str) -> None:
        sb, cb = PROBE_SET[b], PROBE_CLR[b]
        tried: set = set()
        d = 0
        hole = self.c.hole[b]
        # The trials run with the owner window closed; only the graded read
        # after a coincidence opens it. Only the clear and the faults of ``b``
        # touch PERIPH_BUS_ERR_STATUS, so every other bit keeps its model value.
        close_graded_window(self.logger)
        exp_others = self.latched & ~BIT[b] & PERIPH_MASK
        self.ras.suspend((b,))
        for trial in range(1, RACE_TRIALS + 1):
            if not self.latched & BIT[b] or not (await self._periph()) & BIT[b]:
                self.race_wr_faults += 1
                await self._fault(b, "wr")
            pre = await self._periph()
            pre_line = (
                f"kind=periph block={b} trial={trial} status_before=0x{pre & PERIPH_MASK:02x}"
            )
            if not pre & BIT[b]:
                self._fail("CTRL-RACE-LATCHED", pre_line)
            tried.add(d)
            mk = self.pulses.mark()
            wr = self._vip_wr(PERIPH_CLEAR_ADDR, BIT[b])
            rd = self._vip_rd(hole)
            if d >= 0:
                wresp, rresp = await self._pair(wr, rd, d)
            else:
                rresp, wresp = await self._pair(rd, wr, -d)
            await ClockCycles(cocotb.top.clk_i, 4)
            sets, clrs = self.pulses.clocks(mk, sb), self.pulses.clocks(mk, cb)
            coin = sorted(set(sets) & set(clrs))
            self.logger.info(
                "INFO-RACE-TRIAL LOG seed=%d kind=periph block=%s trial=%d offset=%d fault_clks=%s "
                "clear_clks=%s wr=%s rd=%s",
                self.c.seed,
                b,
                trial,
                d,
                sets,
                clrs,
                RESP_NAME.get(wresp),
                RESP_NAME.get(rresp),
            )
            resp_line = f"kind=periph block={b} wr={RESP_NAME.get(wresp)} rd={RESP_NAME.get(rresp)}"
            if rresp != RESP_SLVERR:
                self._fail("CHK-RACE", resp_line)
            # No text states the response of the clear write; the clear pulse shows
            # that the register took it.
            clr_line = f"{resp_line} clear_clks={clrs}"
            if not clrs:
                self._fail("CTRL-RACE-CLR-TAKEN", clr_line)
            if coin:
                self._pass("CTRL-RACE-LATCHED", pre_line)
                self._pass("CTRL-RACE-CLR-TAKEN", clr_line)
                await self._open()
                st = await self._periph()
                vec = await self._vec()
                later = [s for s in self.pulses.clocks(mk, sb) if s > coin[0]]
                exp = exp_others | BIT[b]
                line = (
                    f"kind=periph block={b} coincident=1 later_faults={len(later)} "
                    f"status_after=0x{st & PERIPH_MASK:02x} exp_status=0x{exp:02x} "
                    f"vec42={self._b(vec, 42)} offset={d} trials={trial} clk={coin[0]}"
                )
                if later or (st & PERIPH_MASK) != exp or self._b(vec, 42) != 1:
                    self._fail("CHK-RACE", line)
                self._pass("CHK-RACE", line)
                await self._release()
                close_graded_window(self.logger)
                self.latched = exp
                self.ras_chk.info("RAS-PERIPH_BUS_ERR-RACE", block=b, level_after=self.ras.level(b))
                self.ras.resume((b,))
                # The status read ends the suspension of ``b``.
                await self._periph()
                return
            st = await self._periph()
            # The race outcome of ``b`` in a trial without a coincidence depends on
            # the order of the two pulses; the other bits stay at the model.
            self.latched = exp_others | (st & BIT[b])
            if not sets:
                self._fail("CHK-RACE", f"kind=periph block={b} missing pulse sets={sets}")
            nd = self._next_offset(tried, d, clrs[0] - sets[0])
            if nd is None:
                break
            d = nd
        self._fail("CHK-RACE", f"kind=periph block={b} coincident=0 after {len(tried)} trials")

    async def _race_dma(self) -> None:
        dut = cocotb.top
        sb, cb = PROBE_SET["dma_host"], PROBE_CLR["dma_host"]
        tried: set = set()
        d = 0
        src = self.c.dma_src
        # The trials run with the owner window closed; only the graded read
        # after a coincidence opens it.
        close_graded_window(self.logger)
        for trial in range(1, RACE_TRIALS + 1):
            tried.add(d)
            await self._w1c_error()
            await self._idle_check(f"race trial {trial} latch")
            st, _, _ = await self._failing_copy(4)
            if not st.error:
                self._fail("CHK-RACE", f"kind=dma latch copy did not error: {st.fmt()}")
            await self._w1c_error()
            await self._idle_check(f"race trial {trial} second copy")
            pre = await self._dma()
            pre_line = f"kind=dma trial={trial} status_before=0x{pre & DMA_MASK:02x}"
            if not pre & DMA_HOST_PATH_BIT:
                self._fail("CTRL-RACE-LATCHED", pre_line)
            await self.dma.program_transfer(src=src, dst=DST, total=4, chunk=4)
            mk = self.pulses.mark()
            dut.smn_outbound_rd_slverr_i.value = 1
            go = self._vip_wr(_D.addr("CONTROL"), self._go_word)
            clr = self._vip_wr(DMA_CLEAR_ADDR, 1, axi_id=1)
            await self._pair(go, clr, d)
            for _ in range(ERR_POLL_BOUND):
                s2 = await self.dma.read_status()
                if s2.error or s2.done:
                    break
            dut.smn_outbound_rd_slverr_i.value = 0
            await ClockCycles(dut.clk_i, 4)
            sets, clrs = self.pulses.clocks(mk, sb), self.pulses.clocks(mk, cb)
            coin = sorted(set(sets) & set(clrs))
            self.logger.info(
                "INFO-RACE-TRIAL LOG seed=%d kind=dma trial=%d offset=%d fault_clks=%s clear_clks=%s "
                "error=%d",
                self.c.seed,
                trial,
                d,
                sets,
                clrs,
                s2.error,
            )
            if coin:
                self._pass("CTRL-RACE-LATCHED", pre_line)
                await self._open()
                dst_ = await self._dma()
                vec = await self._vec()
                later = [s for s in self.pulses.clocks(mk, sb) if s > coin[0]]
                line = (
                    f"kind=dma coincident=1 later_faults={len(later)} "
                    f"status_after=0x{dst_ & DMA_MASK:02x} exp_status=0x{DMA_HOST_PATH_BIT:02x} "
                    f"vec41={self._b(vec, 41)} vec40={self._b(vec, 40)} offset={d} "
                    f"trials={trial} clk={coin[0]}"
                )
                if (
                    later
                    or (dst_ & DMA_MASK) != DMA_HOST_PATH_BIT
                    or self._b(vec, 41) != 1
                    or self._b(vec, 40) != 0
                ):
                    self._fail("CHK-RACE", line)
                self._pass("CHK-RACE", line)
                await self._release()
                close_graded_window(self.logger)
                await self._w1c_error()
                return
            if not sets or not clrs:
                self._fail("CHK-RACE", f"kind=dma missing pulse sets={sets} clrs={clrs}")
            nd = self._next_offset(tried, d, sets[0] - clrs[0])
            if nd is None or nd < 0:
                nd = next((x for x in range(RACE_RANGE + 1) if x not in tried), None)
            if nd is None:
                break
            d = nd
        self._fail("CHK-RACE", f"kind=dma coincident=0 after {len(tried)} trials")

    # ---- watchdog on the SMN inbound master ------------------------------------------
    async def _xm(
        self, chk: str, op: str, addr: int, data: int = 0, *, axi_id: int = 0, lock: int = 0
    ) -> tuple[int, int]:
        """One single-beat 32-bit ``m_axi`` access; (response, read data).

        ``op`` is "rd" or "wr". A missing response within WDT_ACC_BOUND clocks fails ``chk``.
        """
        drv = self.env.ext_axi_agent.driver.axi.driver
        if op == "wr":
            ev = drv.init_write(addr, data, awid=axi_id, size=2, lock=lock)
        else:
            ev = drv.init_read(addr, 4, arid=axi_id, size=2, lock=lock)
        for _ in range(WDT_ACC_BOUND):
            if ev.is_set():
                break
            await RisingEdge(cocotb.top.clk_i)
        if not ev.is_set() or ev.data is None:
            self._fail(
                chk,
                f"m_axi {op} 0x{addr:08x} id={axi_id} lock={lock}: no response "
                f"within {WDT_ACC_BOUND} clocks",
            )
        rdata = int.from_bytes(bytes(ev.data.data), "little") & 0xFFFF_FFFF if op == "rd" else 0
        return worst_resp(ev.data.resp), rdata

    async def _wdt_rw(self, chk: str, name: str, value: int) -> str | None:
        """Write ``value`` to watchdog register ``name`` and read it back; None when
        both answer OKAY and the read returns it, else the row of the miss."""
        addr, mask = WDT_TIMER.addr(name), WDT_TIMER.mask32(name)
        bresp = (await self._xm(chk, "wr", addr, value))[0]
        rresp, got = await self._xm(chk, "rd", addr)
        if bresp == RESP_OKAY and rresp == RESP_OKAY and (got & mask) == (value & mask):
            return None
        return (
            f"{name} bresp={RESP_NAME.get(bresp, bresp)} rresp={RESP_NAME.get(rresp, rresp)} "
            f"rdata=0x{got & mask:08x} expect=0x{value & mask:08x}"
        )

    async def _wdt_excl(self, rng: SepSeededRng) -> None:
        chk = "CHK-WDT-MAXI-EXCL"
        addr, mask = WDT_TIMER.addr(WDT_EXCL_REG), WDT_TIMER.mask32(WDT_EXCL_REG)
        pre = rng.randrange(1, mask)
        new = ~pre & mask
        lock_id = rng.randrange(1 << len(cocotb.top.m_axi_arid))
        tag = f"reg={WDT_EXCL_REG} @0x{addr:08x} id={lock_id}"
        bresp = (await self._xm(chk, "wr", addr, pre, axi_id=lock_id))[0]
        if bresp != RESP_OKAY:
            self._fail(
                chk, f"{tag} setup write pre=0x{pre:08x} bresp={RESP_NAME.get(bresp, bresp)}"
            )
        ar_task = cocotb.start_soon(capture_ax("ar", "m_axi"))
        rresp, rdata = await self._xm(chk, "rd", addr, axi_id=lock_id, lock=1)
        ar = take_handshake(ar_task) or {}
        aw_task = cocotb.start_soon(capture_ax("aw", "m_axi"))
        bresp = (await self._xm(chk, "wr", addr, new, axi_id=lock_id, lock=1))[0]
        aw = take_handshake(aw_task) or {}
        nresp, got = await self._xm(chk, "rd", addr, axi_id=lock_id)
        ctrl = f"{tag} arlock={ar.get('lock')} awlock={aw.get('lock')} expect=1,1"
        if ar.get("lock") != 1 or aw.get("lock") != 1:
            self._ctrl_missing(f"CTRL-WDT-MAXI-LOCK {ctrl}")
        self.logger.info("CTRL-WDT-MAXI-LOCK seen seed=%d %s", self.c.seed, ctrl)
        restore = await self._wdt_rw(chk, WDT_EXCL_REG, WDT_TIMER.reset32(WDT_EXCL_REG))
        line = (
            f"{tag} pre=0x{pre:08x} rdata=0x{rdata & mask:08x} rresp={RESP_NAME.get(rresp, rresp)} "
            f"wdata=0x{new:08x} bresp={RESP_NAME.get(bresp, bresp)} readback=0x{got & mask:08x} "
            f"nresp={RESP_NAME.get(nresp, nresp)} restore={restore or 'ok'} "
            "expect=rdata==pre,readback==wdata,rresp=bresp=nresp=OKAY"
        )
        if (
            any(r != RESP_OKAY for r in (rresp, bresp, nresp))
            or (rdata & mask) != (pre & mask)
            or (got & mask) != (new & mask)
            or restore is not None
        ):
            self._fail(chk, line)
        self._pass(chk, line)

    async def _wdt_held(self, mon: SepAxiChanMon, hold, ch: str, plan: list) -> list:
        """Issue ``plan`` ((register, ID, value) per access) with ``ch`` READY held.

        Returns (register, ID, value, response, read data) per access.
        """
        drv = self.env.ext_axi_agent.driver.axi.driver
        mark = mon.mark()
        wait0 = mon.waiting_clocks(ch)

        def issue() -> list:
            if ch == "b":
                return [drv.init_write(WDT_TIMER.addr(r), v, awid=i, size=2) for r, i, v in plan]
            return [drv.init_read(WDT_TIMER.addr(r), 4, arid=i, size=2) for r, i, _ in plan]

        evs = await self.run_held_response_set(
            mon,
            hold,
            ch,
            issue,
            fill_cap=WDT_HOLD_FILL,
            queue_clocks=WDT_HOLD_QUEUE,
            drain_cap=WDT_HOLD_DRAIN,
            guard="CHK-WDT-MAXI-HOLD",
        )
        await ClockCycles(cocotb.top.clk_i, 2)
        waited = mon.waiting_clocks(ch) - wait0
        beats = mon.since(mark, ch)
        ids = sorted({i for _, i, _ in plan})
        per_id = {i: sum(1 for b in beats if b.axi_id == i) for i in ids}
        want = {i: sum(1 for _, j, _ in plan if j == i) for i in ids}
        self.logger.info(
            "INFO-WDT-MAXI-HOLD seed=%d ch=%s issued=%d waiting_clocks=%d per_id=%s",
            self.c.seed,
            ch,
            len(plan),
            waited,
            per_id,
        )
        ctrl = (
            f"ch={ch} waiting_clocks={waited} per_id={per_id} expect>={WDT_HOLD_QUEUE // 2},{want}"
        )
        if waited < WDT_HOLD_QUEUE // 2 or per_id != want:
            self._ctrl_missing(f"CTRL-WDT-MAXI-HOLD {ctrl}")
        self.logger.info("CTRL-WDT-MAXI-HOLD seen seed=%d %s", self.c.seed, ctrl)
        out = []
        for (r, i, v), ev in zip(plan, evs):
            if ev.data is None:
                self._fail(
                    "CHK-WDT-MAXI-HOLD", f"ch={ch} {r} id={i}: the master dropped the access"
                )
            got = int.from_bytes(bytes(ev.data.data), "little") & 0xFFFF_FFFF if ch == "r" else 0
            out.append((r, i, v, worst_resp(ev.data.resp), got))
        return out

    async def _wdt_hold(self, rng: SepSeededRng) -> dict[str, int]:
        """CHK-WDT-MAXI-HOLD under a held BREADY, then a held RREADY; returns the last
        value written to each register."""
        chk = "CHK-WDT-MAXI-HOLD"
        width = len(cocotb.top.m_axi_awid)
        ids = dict(zip(WDT_HOLD_REGS, rng.sample(range(1 << width), len(WDT_HOLD_REGS))))
        writes, final = [], {}
        for _ in range(WDT_HOLD_PER_REG):
            for r in WDT_HOLD_REGS:
                v = rng.randrange(1, WDT_TIMER.mask32(r) + 1)
                while v in final.values():
                    v = rng.randrange(1, WDT_TIMER.mask32(r) + 1)
                writes.append((r, ids[r], v))
                final[r] = v
        self.logger.info(
            "INFO-DRAW wdt_maxi_hold ids=%s final=%s",
            ids,
            {r: f"0x{v:08x}" for r, v in final.items()},
        )
        mon = SepAxiChanMon("m_axi").start()
        hold = SepAxiReadyHold(self, "m_axi")
        try:
            wr = await self._wdt_held(mon, hold, "b", writes)
            # Consecutive reads of one ID go to different registers, whose values
            # differ, so read data returned out of order within the ID miscompares.
            regs = WDT_HOLD_REGS
            reads = [
                (r, ids[regs[(k + n) % len(regs)]], final[r])
                for n in range(WDT_HOLD_PER_REG)
                for k, r in enumerate(regs)
            ]
            rd = await self._wdt_held(mon, hold, "r", reads)
        finally:
            hold.release_all()
            await mon.stop()
        for ch, res in (("b", wr), ("r", rd)):
            rows, ok = [], True
            for r, i, v, resp, got in res:
                mask = WDT_TIMER.mask32(r)
                good = resp == RESP_OKAY and (ch == "b" or (got & mask) == (v & mask))
                ok = ok and good
                data = "" if ch == "b" else f",rdata=0x{got & mask:08x},expect=0x{v & mask:08x}"
                rows.append(f"[{r} id={i} resp={RESP_NAME.get(resp, resp)}{data}]")
            line = f"ch={ch} accesses={len(res)} expect=OKAY " + " ".join(rows)
            if not ok:
                self._fail(chk, line)
            self._pass(chk, line)
        return final

    async def _wdt_hole(self, rng: SepSeededRng, final: dict[str, int]) -> None:
        chk = "CHK-WDT-MAXI-HOLE"
        page_end = WDT_ROW.end + 1
        addr = WDT_ROW.past_from + 4 * rng.randrange((page_end - WDT_ROW.past_from) // 4)
        wdata = rng.randrange(1, 1 << 32)
        exp_w, exp_r = expected_unbacked(addr, "w"), expected_unbacked(addr, "r")
        bresp = (await self._xm(chk, "wr", addr, wdata))[0]
        ext = self.env.ext_axi_monitor
        ext.open_error_rdata_window()
        try:
            rresp, rdata = await self._xm(chk, "rd", addr)
        finally:
            ext.close_error_rdata_window()
        kept = []
        for r, v in final.items():
            resp, got = await self._xm(chk, "rd", WDT_TIMER.addr(r))
            mask = WDT_TIMER.mask32(r)
            if resp != RESP_OKAY or (got & mask) != (v & mask):
                kept.append(
                    f"{r} resp={RESP_NAME.get(resp, resp)} rdata=0x{got & mask:08x} "
                    f"expect=0x{v & mask:08x}"
                )
        line = (
            f"addr=0x{addr:08x} wdata=0x{wdata:08x} bresp={RESP_NAME.get(bresp, bresp)} "
            f"rresp={RESP_NAME.get(rresp, rresp)} rdata=0x{rdata:08x} "
            f"expect={RESP_NAME[exp_w.resp]},{RESP_NAME[exp_r.resp]}/0x{exp_r.rdata:08x} "
            f"window_kept={kept or 'all ' + str(len(final))}"
        )
        if bresp != exp_w.resp or (rresp, rdata) != (exp_r.resp, exp_r.rdata) or kept:
            self._fail(chk, line)
        self._pass(chk, line)

    async def _leg_wdt_maxi(self) -> None:
        """CHK-WDT-MAXI-EXCL, CHK-WDT-MAXI-HOLD and CHK-WDT-MAXI-HOLE on ``m_axi``."""
        close_graded_window(self.logger)
        rng = SepSeededRng(self.c.seed ^ _WDT_MAXI_SALT)
        ibank = SepFilterBank(self, "in")
        await ibank.program(
            0,
            FilterEntry(
                start=WDT_ROW.base,
                end=WDT_ROW.end,
                enabled=True,
                read_allowed=True,
                write_allowed=True,
                allow_ns=True,
            ),
        )
        await self._wdt_excl(rng)
        final = await self._wdt_hold(rng)
        await self._wdt_hole(rng, final)
        fails = []
        for r in WDT_HOLD_REGS:
            row = await self._wdt_rw("CHK-WDT-MAXI-HOLD", r, WDT_TIMER.reset32(r))
            if row:
                fails.append(row)
        line = f"restore regs={','.join(WDT_HOLD_REGS)} expect=OKAY,RDL reset {fails or 'all ok'}"
        if fails:
            self._fail("CHK-WDT-MAXI-HOLD", line)
        self._pass("CHK-WDT-MAXI-HOLD", line)
        await ibank.restore_reset(0)

    # ---- sep_ras_o latches -----------------------------------------------------------
    def _ras_grade(self) -> None:
        """Log each CHK-RAS-<FIELD>-<HALF> check per latch, then the INFO-RAS lines."""
        r = self.ras
        for k, (name, bit) in RAS_LATCH.items():
            for h in RAS_HALVES:
                n, ev, miss = r.n.get((k, h)), r.ev.get((k, h)), r.miss[(k, h)]
                self.ras_chk.ok(
                    f"{name}-{h}",
                    n != 0 and ev != 0 and not miss,
                    tap_bit=bit,
                    clocks="na" if n is None else n,
                    events="na" if ev is None else ev,
                    misses=len(miss),
                    first=miss[:4],
                )
            field = "RAS-DMA_REG_BUS_ERR" if k == "dma_reg" else "RAS-PERIPH_BUS_ERR"
            self.ras_chk.info(
                f"{field}-DELAY",
                **({} if k == "dma_reg" else {"block": k}),
                fault_to_rise_clk=r.rise_lat[k][:8],
                clear_pulse_to_fall_clk=r.fall_lat[k][:8],
            )
        self.ras_chk.info(
            "RAS-PERIPH_BUS_ERR-CSRNG_EDN",
            tap_after_fault=[f"{n}:{s}" for n, (s, _) in self.past_ext_tap.items()],
            tap_after_clear=[f"{n}:{c}" for n, (_, c) in self.past_ext_tap.items()],
            high_clk=[f"{n}:{v}" for n, v in r.uncompared_high.items()],
        )

    # ---- scenario ----------------------------------------------------------------------
    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.c = c = _Cfg(seed)
        self.n_checks = 0
        self.counts: dict[str, int] = {}
        self.wr_faults = 0
        self.race_wr_faults = 0
        self.op_i = 0
        self.latched = 0
        self.past_ext_tap: dict[str, tuple[str, str]] = {}
        self.spi_alert_idle: int | None = None
        self.ctrl_reg_path_err = 0
        self.logger.info("INFO-SEED seed=%d", seed)
        for d in c.draw_lines():
            self.logger.info("INFO-DRAW %s", d)
        self.cfg.wdt_clk_period_ns = WDT_CLK_RATIO * self.cfg.sys_clk_period_ns
        self.logger.info(
            "INFO-WDT-CLK clk_wdt=%s ns (%dx core)",
            self.cfg.wdt_clk_period_ns,
            WDT_CLK_RATIO,
        )
        await self.bring_up_no_cpu()
        self.suppress_host_axi_transaction_info()
        self.dma = SepDmaOps(self)
        self.obank = SepFilterBank(self, "out")
        self.out = SepFabricTap("PR-OUT").start()
        self.out_rsp = SepFabricTap("PR-OUT-RSP").start()
        self.pulses = _PulseRec().start()
        self.vw = pic_vector_watch({f"s{s}": vec_bit(s) for s in RISE_SRC}).start()
        self.vw_mark = self.vw.mark()
        self._go_word = control_word(go=1, initial=1)
        self.ras = _RasCmp().start()
        self.ras_chk = RasChkLines(self.logger, seed)

        await self._open()
        await self._leg_ctrl()
        await self._leg_partial()
        await self._leg_zero_strobe()
        await self._leg_past_ext()
        await self._leg_latch()
        await self._leg_other_holes()
        await self._leg_dma_reg()
        await self._leg_matrix()
        await self._leg_masks()
        await self._leg_again()
        await self._leg_host()
        for b in c.sweep_order:
            await self._race_periph(b)
        await self._race_dma()
        await self._leg_src_rise()
        await self._leg_wdt_maxi()
        exp = self._expected_counts()
        diff = {k: (self.counts.get(k, 0), n) for k, n in exp.items() if self.counts.get(k, 0) != n}
        diff.update({k: (n, 0) for k, n in self.counts.items() if k not in exp})
        if diff:
            self._ctrl_missing(f"CTRL-CHK-COUNTS got/expected={diff}")
        self.logger.info(
            "CTRL-CHK-COUNTS seen seed=%d names=%d lines=%d wr_faults=%d planned_wr_faults=%d "
            "race_wr_faults=%d planned_spi_faults=%d",
            seed,
            len(exp),
            sum(exp.values()),
            self.wr_faults,
            exp["CHK-RESP"] - self.race_wr_faults,
            self.race_wr_faults,
            exp["CTRL-SPI-ALERT-TX"],
        )
        close_graded_window(self.logger)
        self._ras_grade()
        await self.ras.stop()
        await self.vw.stop()
        await self.pulses.stop()
        await self.out.stop()
        await self.out_rsp.stop()
        if self.ras_chk.fails:
            raise AssertionError(
                f"{len(self.ras_chk.fails)} RAS check(s) failed: " + "; ".join(self.ras_chk.fails)
            )
        self.result_pass(TEST, seed, self.n_checks, f" counts={self.counts}")
