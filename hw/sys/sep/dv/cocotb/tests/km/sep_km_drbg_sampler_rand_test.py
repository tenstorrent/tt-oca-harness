# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""KM DRBG sampler: timeouts, counters, prefetch, write refusals, TRNG reset and stream errors.

no_cpu (``lsu_stub_all_live``) / ``+skip_fuse_sense`` / ``+esrc_noise_force`` /
``+km_rom_hex=km_rom_poke.parhex``. RAND-REP: the drawn timeout T, the order of
the timeout legs, the delay before the idle withdrawal and the TDATA of the partial beat; for the
external-stream legs (a second generator, ``draw_ext_plan``): the timeouts of
the interrupt-gate and assembly-timeout legs, the TSTRB order and TDATA of the
packing patterns, the partial-prefetch patterns and their gaps, the gap after
the dropped beat, the order of the pulse delays, the partial beat and the next
word of the assembly-reset leg and the two words of the held-word withdrawal.

Vehicle. The POKE KM image (``tests/km_fw/km_rom_poke.S``) runs the KM bus
operations that the host posts and reports what the DUT returned in KM SRAM
words 0 to 97 (``km_sram_probe_o``). Each reporting operation clears
IRQ_STATUS.AXI_SLVERR and AXI_DECERR before its access and reports them after
it as ``slv`` and ``dec``. Every value a check compares is a POKE readback of
the DUT or a sample of the KM entropy stream taps (``km_entropy_tvalid_o``,
``km_entropy_tready_o``, ``km_entropy_tdata_o``). The stream is stalled (the
entropy chain not yet initialized) until the active-read leg, which starts the
entropy initialization while a DATA read waits, and live after it. The
withdrawals of the stream-error leg come from the error inject ``HK-STRM`` at
the sampler sink (``km_strm_wd_*``); the partial beat and its withdrawal of the
prefetch-withdrawal leg come from the error inject ``HK-STRM-PAT``
(``km_strm_pat_*``), both in ``docs/SEP_TB_ARCH.adoc``. Before the entropy
initialization, the external-stream legs set ``EXT_TRNG_SRC_SEL`` bit 0 (read
back) and drive stream 0 through the External TRNG streams hook
(``env/sep_ext_trng_stream.py``), which shows TSTRB 0xF with TVALID 0 between
beats; the source withdraws a held beat in the held-word withdrawal and the
assembly-reset legs, so ``km_drbg_wd_waive_i`` turns the sampler assertion
``KmDrbgTvalidStability_A`` off for those two legs only (``docs/SEP_TB_ARCH.adoc``,
HK-STRM); each leg ends with no beat pending, and the
entropy initialization selects the internal source again (read back). The KM
CPU interrupt is read on the tap ``km_csr_irq_o``; no KM CPU interrupt line is
armed.

Specification. ``hw/ip/key_manager/doc/architecture.adoc``, sections "DRBG
Sampler", "Reads, prefetch and register access", "Errors and reset" and table
"Key Manager DRBG sampler states"; ``hw/ip/key_manager/regs/gen/adoc/km_drbg_sampler.adoc``,
sections "DRBG Sampler", "CFG", "STATUS", "PREFETCH_DATA";
``hw/sys/sep/doc/reset_controller.adoc``, section "Resetting the TRNG". Field
masks and resets come from the generated RDL headers
(``sep_km_drbg_sampler_rand_plan.py``).

Checkers:
  CHK-SMP-TO      a stalled active DATA read at T = 1, 2, 3 and 65535 ends in a
                  timeout after exactly T active cycles: one TREADY run of T
                  clocks with no handshake and no X/Z TREADY or TVALID
                  clock (architecture.adoc, CFG.TIMEOUT:
                  "times out after exactly TIMEOUT active cycles"); SLVERR,
                  data 0, TIMEOUT_ERR 1, STREAM_ERR 0,
                  COUNT_BAD + 1, DRBG_ERR 1, DRBG_READY 0; the CFG readback is
                  the written value; a write of 0 keeps TIMEOUT_ERR and a write
                  of 1 clears it. The drawn T and T = 256 are controls. Control:
                  the fed reads at T = 0 and 65535 complete OKAY with COUNT_GOOD
                  + 1 each.
  CHK-SMP-CNT     COUNT_BAD saturates at 0xFF and stays there after two more
                  reads, and each of the 258 stalled reads and the two further
                  reads answers SLVERR, one read at a time; a write of 0 keeps
                  a counter, a non-zero write clears COUNT_BAD from a low value
                  and from saturation and COUNT_GOOD from a low value. Control:
                  each counter is non-zero before each clear.
  CHK-SMP-CNT-SAT (``+sep_smp_sat=1`` leaf only) after the entropy chain starts
                  with the KM running, a 65540-read DATA loop on the live stream
                  saturates COUNT_GOOD at 0xFFFF from 0; two more reads answer
                  OKAY and leave it at 0xFFFF; a write of 0 keeps it and a
                  non-zero write clears it (km_drbg_sampler.rdl, COUNT_GOOD).
                  Control: ``CTRL-SMP-CNT-SAT-NONZERO``, the counter is non-zero
                  before the clear. That leaf runs no other leg.
  CHK-SMP-PRE     with a stalled stream and PREFETCH 1 the prefetch path holds
                  TREADY high with no handshake and no X/Z TREADY or TVALID
                  clock over the whole 1024-clock window, no word is held and
                  no timeout sets; with the live
                  stream a word is
                  held, PREFETCH_DATA reads it three times, DATA returns it
                  without a COUNT_GOOD count, and a handshake refills it;
                  PREFETCH 0 clears PREFETCHED and PREFETCH_DATA
                  (architecture.adoc:831-835). Controls: a stalled active read
                  at timeout 8 times out; each fed read pair takes a handshake;
                  DRBG_READY reads 1 while the held word blocks the stream.
  CHK-SMP-PRE-WITHDRAW
                  with PREFETCH 1 on the stalled stream, the prefetch path takes
                  a partial beat (TSTRB 0x1), and a withdrawal follows (TVALID 1
                  with TREADY 0, then TVALID 0). STREAM_ERR reads 1, COUNT_BAD
                  rises by exactly 1 plus TIMEOUT_ERR after the span, which
                  reads 0 before it (the span includes the DATA read that
                  gives the withdrawal its TREADY-low clock, which can time
                  out; architecture.adoc:846, 848), DRBG_ERR changes from 0
                  before the withdrawal to 1 and PREFETCHED reads 0
                  (PREFETCHED also 0 after the partial beat); the next DATA read returns the first live beat
                  and the next prefetched word (PREFETCH_DATA and DATA) is the
                  second live beat, with no byte of the partial beat
                  (architecture.adoc:860-864, 825-829, 834; trng.adoc:120 for
                  the full live beats). The check does not show whether the
                  withdrawal or the start of the DATA read drops the partial
                  byte; CHK-SMP-PRE-PARTIAL grades PREFETCHED after the same
                  partial beat with no withdrawal. Control: the same partial beat with no
                  withdrawal (a TVALID drop after a completed handshake) leaves
                  STREAM_ERR 0, COUNT_BAD and DRBG_ERR unchanged.
  CHK-SMP-PRE-ACTIVE
                  with PREFETCH 1, PREFETCHED 0 and a DATA read waiting on the
                  stalled stream (timeout off), the first live beat goes to the
                  read: OKAY, data equal to the first handshaken beat on
                  KM-ENTROPY, COUNT_GOOD + 1 (architecture.adoc:890-891, 882-885,
                  852). Controls: CFG reads PREFETCH 1 and timeout 0, STATUS reads
                  PREFETCHED 0 before the read, TREADY is high before the read
                  and the read start shows a TREADY-low stretch (length logged,
                  INFO-SMP-READ-DIP) before the entropy initialization starts.
  CHK-SMP-WR     writes to DATA and PREFETCH_DATA answer SLVERR and leave STATUS
                  and PREFETCH_DATA unchanged, on the stalled stream and again
                  with a prefetched word held (a known PREFETCH_DATA value).
                  Control: AXI_SLVERR reads 0 after each clear before the write.
  CHK-SMP-CFG-SUBWORD  after a word write sets PREFETCH and RSVD (sw = rw,
                  km_drbg_sampler.rdl), byte stores to CFG lanes 1 and 3, a
                  halfword store to lanes 2 and 3, a byte store of 0 to lane 0
                  and a byte store of 0xFF to lane 1 each end in an outcome AXI
                  allows (IHI 0022 Issue H.c, B1.1, "Write strobes"): OKAY with
                  the strobed lanes merged or the whole bus word written (the W
                  data ``km_axi_wr_data_o`` observed for the store; an
                  unobserved store fails); on SLVERR either of those or CFG
                  unchanged; never DECERR. The
                  exact value is INFO-SMP-CFG-SUBWORD. Controls:
                  CTRL-SMP-CFG-SUBWORD-SEED, the word write reads back;
                  CTRL-SMP-CFG-SUBWORD-RESTORE, a word write restores CFG and
                  at least one store had to change it.
  CHK-SMP-STATUS-SUBWORD  after the CFG stores and before the CFG restore, a
                  stalled DATA read at timeout 1 (SLVERR) sets TIMEOUT_ERR; then,
                  with no DATA read between: a word write of 1 to TIMEOUT_ERR and
                  STREAM_ERR (``onwrite = woclr``) and a word write of 1 to
                  COUNT_GOOD alone clear TIMEOUT_ERR (1 before), STREAM_ERR and
                  COUNT_GOOD to 0 and leave COUNT_BAD (non-zero) unchanged
                  ("Writing any non-zero value clears the field to 0; writing 0
                  has no effect", km_drbg_sampler.rdl, STATUS;
                  architecture.adoc:850-852). STREAM_ERR and COUNT_GOOD read 0
                  before the clears on the stalled stream (logged); CHK-SMP-STRM
                  and CHK-SMP-CNT grade their clears from 1 and from a non-zero
                  count. Then a byte store of 0x0C to the COUNT_BAD lane (1).
                  TIMEOUT_ERR, STREAM_ERR, COUNT_BAD and COUNT_GOOD
                  end in an outcome AXI allows (IHI 0022 Issue H.c, B1.1, "Write
                  strobes"): OKAY with the strobed lane written (COUNT_BAD 0) or
                  the observed W data written as a whole word; on SLVERR either of
                  those or STATUS unchanged; never DECERR. DRBG_READY and
                  PREFETCHED (sw = r) are not graded. Control
                  CTRL-SMP-STATUS-SUBWORD-SEED: the clears answer OKAY and
                  COUNT_BAD reads non-zero before the store.
  CHK-SMP-TRNG    the first DATA read after a TRNG reset with the KM held in
                  software reset completes OKAY with STREAM_ERR 0, COUNT_BAD 0
                  and DRBG_ERR 0. The pulse is seen on the reset-sequencer
                  probes: the TRNG gated reset is low for at least one clock,
                  every such clock has the three TRNG host paths isolated and
                  the KM warm reset low (reset_controller.adoc:208-211, 229-231),
                  and it is high before and after the pulse. Control: before the
                  pulse the producer offers a beat (TVALID 1) that the held
                  sampler does not take (TREADY 0).
  CHK-SMP-STRM    a withdrawal sets STREAM_ERR and DRBG_ERR (0 before the
                  withdrawal, 1 after it) with no read active
                  (COUNT_BAD + 1) and in the first active cycle of a read at
                  timeout 256, 1 and 2 (the DATA read completes SLVERR with
                  data 0, TIMEOUT_ERR 0 before the read, COUNT_BAD + 1 plus
                  TIMEOUT_ERR after the read): ``ST_STREAM_ERR`` completes with
                  SLVERR and zero data (``architecture.adoc`` "Errors and
                  reset" and the state table). These values hold whichever
                  event ends the read, so the stated priority of a stream error
                  over a timeout is not graded; ``INFO-SMP-STRM`` logs
                  TIMEOUT_ERR after the read;
                  a write of 0 keeps STREAM_ERR and a write of 1 clears it.
                  Controls: the stalled timeouts and the first read after the
                  TRNG reset leave STREAM_ERR 0; the sink TREADY is low in the
                  pulse clock of each case, so the pulse is a withdrawal and
                  not a handshake (a case whose pulse meets TREADY high is
                  CTRL-MISSING and is not graded, so no case can drop out of
                  the check unseen).
  CHK-SMP-IRQ-GATE
                  after a stalled DATA read times out (drawn T of 1 to 8: SLVERR,
                  data 0, TIMEOUT_ERR 1, IRQ_STATUS.DRBG_ERR 0 before and 1
                  after), ``km_csr_irq_o`` reads 0 on every clock of a 64-clock
                  window with IRQ_ENABLE 0, 1 on every clock of a 16-clock window
                  after IRQ_ENABLE is written to DRBG_ERR_EN alone, and 0 on every
                  clock of a 16-clock window after a write of 1 to DRBG_ERR, which
                  then reads 0 (architecture.adoc, "the logical OR of the masked
                  status bits"; km_csr.rdl DRBG_ERR, DRBG_ERR_EN). Each IRQ_ENABLE
                  write is read back. Control: the tap reads 0 before the timeout
                  with IRQ_ENABLE 0.
  CHK-SMP-PRE-PARTIAL
                  with PREFETCH 1, two drawn patterns of 2 to 4 beats with a
                  non-zero TSTRB that reach four valid bytes only with their last
                  beat, TVALID low after each handshake and a drawn wait (0, 1, 2
                  and 5 clocks each seed) before STATUS is read: PREFETCHED reads 0 after each beat but
                  the last and 1 after the last; PREFETCH_DATA equals the next
                  DATA read (OKAY), which holds the four TSTRB-selected bytes
                  in beat order at one byte placement for both words (as
                  CHK-SMP-PACK); STREAM_ERR
                  0, COUNT_BAD and COUNT_GOOD unchanged; one handshake per beat.
                  Also PREFETCHED reads 0 after the single partial beat
                  (TSTRB 0x1) with no withdrawal of the prefetch-withdrawal leg
                  (architecture.adoc, "Reads, prefetch and register access":
                  four valid bytes, partial beats need further handshakes, a
                  single prefetched word).
  CHK-SMP-PACK    with PREFETCH 0, every TSTRB 0x1 to 0xF once in drawn order and
                  two TSTRB 0x0 beats, queued before the reads: each DATA read
                  (OKAY) holds the first four TSTRB-selected bytes of its beats,
                  taken in beat order and lanes 0 to 3 within a beat, and one
                  byte placement (the in-word position of the k-th byte) holds
                  for every word of the leg; bytes past the fourth are not
                  carried into the next word (a pattern before the last drops
                  bytes, so a later read shows a carry); a TSTRB 0x0 beat takes
                  one handshake and packs no byte; the handshakes at the source
                  and on the KM entropy taps equal the queued beats; STREAM_ERR
                  and TIMEOUT_ERR 0, COUNT_BAD unchanged, COUNT_GOOD plus the
                  reads (architecture.adoc:830-833). The text does not state
                  where each byte lands in the word, so the placement is not
                  graded: the line logs the placements that fit
                  (``lane_maps``), and ``INFO-SMP-PACK-WORD`` logs each word
                  beside the word with the first byte at bits 7:0.
  CHK-SMP-TO-ASM  with PREFETCH 0 and a drawn T of 4 to 20, one beat with 1 to 3
                  valid bytes and then no beat, the idle port showing TSTRB 0xF
                  with TVALID 0: the DATA read answers SLVERR with data 0,
                  TIMEOUT_ERR 1 (0 before), STREAM_ERR 0, COUNT_BAD + 1,
                  IRQ_STATUS.DRBG_ERR 1 (0 before), one handshake
                  (architecture.adoc, CFG.TIMEOUT and "Errors and reset"; bytes
                  come only from handshaken beats, architecture.adoc:829-831).
  CHK-SMP-PRE-HELD-WD
                  with PREFETCH 1, a full beat fills the prefetched word, the
                  next beat waits with TREADY 0, and the source withdraws it
                  (one beat dropped, no read active): STREAM_ERR 1 (0 before),
                  COUNT_BAD + 1, TIMEOUT_ERR 0, COUNT_GOOD unchanged,
                  IRQ_STATUS.DRBG_ERR 1 (0 before), one handshake
                  (architecture.adoc:862-865). The text does not state whether
                  a held prefetched word survives a stream error, so
                  ``INFO-SMP-PRE-HELD-WD-WORD`` logs PREFETCHED and PREFETCH_DATA.
                  Control: ``CTRL-SMP-PRE-HELD-WD-OFFER``, the second beat shows
                  TVALID 1 and TREADY 0 on the KM entropy taps before the
                  withdrawal.
  CHK-SMP-ASM-RST with PREFETCH 0 and timeout 0, a DATA read takes a beat with 1
                  to 3 valid bytes and then TSTRB 0x0 beats; the KM is parked in
                  software reset while the beats flow, the source drops its
                  beats while the KM is held, and the KM is released. Then CFG
                  reads its reset value, STATUS reads COUNT_GOOD, COUNT_BAD,
                  TIMEOUT_ERR, STREAM_ERR and PREFETCHED 0, IRQ_STATUS.DRBG_ERR
                  0 (TIMEOUT_ERR reads 1 before this reset and PREFETCHED 1
                  before the second one below, so each restore is shown), and
                  the next DATA read of one full beat answers OKAY with
                  that beat's word, with no byte of the partial beat, COUNT_GOOD
                  1, COUNT_BAD 0 and no error (architecture.adoc:875-876, 827-828).
                  A second KM reset, taken with PREFETCH 1 and one prefetched
                  word held, also leaves CFG at its reset value and the same
                  STATUS fields 0.
                  Controls: ``CTRL-SMP-ASM-RST-PRE``, before the reset CFG reads
                  timeout 0, a DATA read with no beat offered answered SLVERR
                  and TIMEOUT_ERR reads 1, STREAM_ERR 1, COUNT_GOOD and
                  COUNT_BAD non-zero and IRQ_STATUS.DRBG_ERR 1 (left set by
                  CHK-SMP-PRE-HELD-WD); ``CTRL-SMP-ASM-RST-PF-PRE``, before the
                  second reset CFG reads PREFETCH 1, the beat transferred,
                  PREFETCHED reads 1, PREFETCH_DATA reads that beat's word and
                  COUNT_GOOD is non-zero; ``CTRL-SMP-ASM-RST-LIVE``, the clock
                  before the sampler TREADY falls shows TVALID 1 and TREADY 1
                  (a beat was in transfer when the reset reached the read), and
                  the KM is still held when the source drops its beats.
  CHK-SMP-STRM-CTRL
                  a full beat taken by the prefetch path and then TVALID low for a
                  drawn gap, and one-clock TVALID pulses that complete their
                  handshake in their first clock (queued 0, 1, 2 and a drawn 2 to
                  6 clocks after the TREADY rise of a waiting DATA read), set no
                  STREAM_ERR, no COUNT_BAD and no IRQ_STATUS.DRBG_ERR
                  (architecture.adoc, "A TVALID drop after a completed handshake
                  is not this violation"). Controls: the prefetch path took the
                  beat (PREFETCHED 1); each pulse met TREADY high and transferred
                  with no wait; CHK-SMP-STRM and CHK-SMP-PRE-WITHDRAW show that
                  a withdrawal sets STREAM_ERR.
  CHK-NONVAC      the idle case and each of the three first-active-cycle cases
                  were graded, and every control of a "no effect" check above
                  was seen.

Controls of the external-stream legs: ``CTRL-SMP-EXT-SEL`` (EXT_TRNG_SRC_SEL
reads back with bit 0 set before each leg) and ``CTRL-SMP-EXT-SEL-INTERNAL``
(it reads back the written value, bit 0 clear, after each entropy
initialization).

Log only: ``INFO-SMP-PRE-WITHDRAW-READ`` (the response of the DATA read whose
start gives the withdrawal its TREADY-low clock: the text does not state
whether that read ends through the stream error, so it is not graded; the
line also carries the exact COUNT_BAD delta of CHK-SMP-PRE-WITHDRAW),
``INFO-SMP-STRM`` (TIMEOUT_ERR and the exact COUNT_BAD delta of a withdrawal in
the first active cycle), ``INFO-SMP-NEXT-HELD``
(whether the refilled word differs), ``INFO-SMP-LOOP`` (the read-loop data
summary), ``INFO-SMP-STRM-CTRL-READS`` (the responses and data of the reads of
CHK-SMP-STRM-CTRL, not graded there), ``INFO-SMP-PACK-WORD`` and
``INFO-SMP-PRE-PARTIAL-WORD`` (each DATA word of CHK-SMP-PACK and
CHK-SMP-PRE-PARTIAL beside the word with the first byte at bits 7:0; no text
states the in-word byte position) and ``INFO-SMP-PRE-HELD-WD-WORD``.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env import sep_km_poke as kp
from env.sep_axi_agent import SepAxiItem, SepAxiOp
from env.sep_chk_log import SepChkLog
from env.sep_ext_trng_stream import SepExtTrngStream
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_km_pwd_pass,
    set_km_strm_pass,
)
from env.sep_reg_meta import EDN, ENTROPY_SOURCE, SEP_CPU_CTRL, sym
from env.sep_seeded_rng import SepSeededRng
from km import sep_km_drbg_sampler_rand_plan as pl
from pyuvm import uvm_sequence
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_esrc_bringup_seq import (
    SepEntropyCfg,
    SepEsrcConfigSeq,
    SepEsrcEnableGeneratorsSeq,
)
from seq_lib.sep_km_drbg_sampler_seq import SepKmTreadyMonitor
from seq_lib.sep_km_poke_seq import SepKmPoke
from seq_lib.sep_sw_reset_seq import SW_RESET_N_BIT, SepSwReset

TEST = "sep_km_drbg_sampler_rand_test"

# Bounds (clk_i cycles or KM loads). A timeout of a bound fails the leaf; it is
# not a verdict about the contract.
_SEP_RESET_BOUND = 20_000
_TVALID_BOUND = 400_000
_FIRE_BOUND = 2_000
_PREFETCH_POLL_LOADS = 4096
_BAD_LOOP_CYCLES = 4_000_000
_GOOD_LOOP_CYCLES = 60_000_000
_STALLED_LIST_CYCLES = 2_000_000
# The active-read list waits for the whole entropy initialization.
_ACTIVE_LIST_CYCLES = 3_000_000
_DIP_BOUND = 20_000
_PAT_SETTLE_CLKS = 8

_KM_BIT = 1 << SW_RESET_N_BIT["km"]
# trng_axi_isolated_probe_o: the EDN, CSRNG and entropy-source host paths.
_TRNG_ISO_ALL = 0b111
_TRNG_RELEASE_BOUND = 2_000
_SW_ALL = sum(1 << b for b in SW_RESET_N_BIT.values())

# External stream 0 (EXT_TRNG_SRC_SEL bit 0) feeds the KM sampler. The legs
# write the register reset value with that bit set.
_EXT = 0
_EXT_SEL = SEP_CPU_CTRL.reset("EXT_TRNG_SRC_SEL") | (1 << _EXT)
_EXT_SENT_BOUND = 256
# External-stream legs whose source withdraws a held beat (km_drbg_wd_waive_i).
_WD_WAIVE_LEGS = ("pre_held_wd", "asm_rst")
# Clocks from the end of a POKE sync to the beats of the DATA read that follows
# it: the KM image takes about a thousand clocks per op, and with PREFETCH 0 the
# sampler raises TREADY only once that read starts.
_DATA_READ_BOUND = 20_000
_PULSE_TVALID_BOUND = 16
# TSTRB 0x0 beats queued behind the partial beat of the assembly-reset leg: the
# stream must still offer beats when the KM warm reset reaches the sampler, some
# tens of clocks after the SW_RESET_N write starts.
_ASM_RST_ZERO_BEATS = 4096
_ASM_RST_BOUND = 4096
# Clocks the second beat of the held-word withdrawal waits with TREADY 0.
_HELD_WD_CLKS = 4
# km_csr_irq_o sample windows (clocks) of the interrupt-gate leg.
_IRQ_WINDOW = 16
_IRQ_LOW_WINDOW = 64

# Stimulus words of the write-refusal leg.
_DATA_WR_WORD = 0xA5A5_5A5A
_PDATA_WR_WORD = 0x5A5A_A5A5

# EDN in auto request mode only (BOOT_REQ_MODE false). Boot mode takes
# precedence when both modes are set and serves one boot Generate, 4095 blocks of
# 128 bits, and the COUNT_GOOD saturation loop reads more words than that. In auto
# mode EDN sends GENERATE_CMD again after each Generate and a Reseed after
# MAX_NUM_REQS_BETWEEN_RESEEDS Generates, once software sends the first
# instantiate through SW_CMD_REQ (edn.adoc, AUTO_REQ_MODE). Each Generate is
# 4095 blocks, so the legs other than the saturation loop read inside the first one.
_EDN_GLEN = 4095
_EDN_RESEED_EVERY = 1
_EDN_CMD_BOUND = 20_000
_EDN_CTRL = sym("EDN_CTRL_REG_ADDR")
_EDN_SW_CMD_REQ = sym("EDN_SW_CMD_REQ_REG_ADDR")
_EDN_SW_CMD_STS = sym("EDN_SW_CMD_STS_REG_ADDR")
_ESRC_FIPS_LOCK = sym("ENTROPY_SOURCE_FIPS_LOCK_REG_ADDR")
_ESRC_CTRL = sym("ENTROPY_SOURCE_CTRL_REG_ADDR")
_ESRC_MODULE_ENABLE = ENTROPY_SOURCE.fields("CTRL")["MODULE_ENABLE"]["bm"]
_EDN_STS = EDN.fields("SW_CMD_STS")
_EDN_RDY = _EDN_STS["CMD_REG_RDY"]["bm"] | _EDN_STS["CMD_RDY"]["bm"]
_EDN_ACK = _EDN_STS["CMD_ACK"]["bm"]
_EDN_CMD_STS = _EDN_STS["CMD_STS"]
_MUBI4_FALSE = EDN.fields("CTRL")["EDN_ENABLE"]["reset"]
_MUBI4_TRUE = (~_MUBI4_FALSE) & ((1 << EDN.fields("CTRL")["EDN_ENABLE"]["bw"]) - 1)
_EDN_CTRL_AUTO_ONLY = EDN.value(
    "CTRL",
    EDN_ENABLE=_MUBI4_TRUE,
    BOOT_REQ_MODE=_MUBI4_FALSE,
    AUTO_REQ_MODE=_MUBI4_TRUE,
    CMD_FIFO_RST=_MUBI4_FALSE,
)
_CMD_INSTANTIATE = EDN.reset("BOOT_INS_CMD")


class _EdnAutoOnlySeq(uvm_sequence):
    """Lock ESRC, enable EDN in auto request mode only and send the instantiate."""

    async def _access(self, op: SepAxiOp, addr: int, data: int = 0) -> int:
        item = SepAxiItem(f"edn_auto_0x{addr:08x}")
        item.op = op
        item.addr = addr
        item.length = 4
        item.wdata = data
        await self.start_item(item)
        await self.finish_item(item)
        return item.rdata if op == SepAxiOp.READ else 0

    async def _poll(self, mask: int, what: str) -> int:
        for _ in range(_EDN_CMD_BOUND):
            sts = await self._access(SepAxiOp.READ, _EDN_SW_CMD_STS)
            if sts & mask == mask:
                return sts
        raise AssertionError(f"EDN SW_CMD_STS showed no {what} within {_EDN_CMD_BOUND} reads")

    async def body(self) -> None:
        await self._access(
            SepAxiOp.WRITE, _ESRC_FIPS_LOCK, ENTROPY_SOURCE.value("FIPS_LOCK", LOCK=1)
        )
        await self._access(SepAxiOp.WRITE, _EDN_CTRL, _EDN_CTRL_AUTO_ONLY)
        await self._poll(_EDN_RDY, "CMD_REG_RDY and CMD_RDY")
        await self._access(SepAxiOp.WRITE, _EDN_SW_CMD_REQ, _CMD_INSTANTIATE)
        sts = await self._poll(_EDN_ACK, "CMD_ACK")
        code = (sts & _EDN_CMD_STS["bm"]) >> _EDN_CMD_STS["bp"]
        if code:
            raise AssertionError(f"EDN instantiate acknowledged with CMD_STS={code}")


_REQUIRED = (
    "CHK-SMP-TO",
    "CHK-SMP-CNT",
    "CHK-SMP-PRE",
    "CHK-SMP-PRE-WITHDRAW",
    "CHK-SMP-PRE-ACTIVE",
    "CHK-SMP-WR",
    "CHK-SMP-CFG-SUBWORD",
    "CHK-SMP-STATUS-SUBWORD",
    "CHK-SMP-TRNG",
    "CHK-SMP-STRM",
    "CHK-SMP-IRQ-GATE",
    "CHK-SMP-PRE-PARTIAL",
    "CHK-SMP-PACK",
    "CHK-SMP-TO-ASM",
    "CHK-SMP-PRE-HELD-WD",
    "CHK-SMP-ASM-RST",
    "CHK-SMP-STRM-CTRL",
    "CHK-NONVAC",
)
_REQUIRED_SAT = ("CHK-SMP-CNT-SAT",)


class _Ops:
    """A POKE list whose ops can be found by name."""

    def __init__(self) -> None:
        self.ops: list[kp.PokeOp] = []
        self.at: dict[str, int] = {}

    def add(self, name: str | None, *new: kp.PokeOp) -> None:
        if name is not None:
            self.at[name] = len(self.ops)
        self.ops.extend(new)


# Sub-word CFG stores (byte offset, size, data), all fields sw = rw
# (km_drbg_sampler.rdl): lanes 1 to 3 first, with data whose bit 0 is 0, then
# lane 0 with 0, then lane 1 with all ones while PREFETCH reads 0. When the W
# data repeats the store data on every lane, a whole-word write of the first
# stores clears PREFETCH and one of the last sets it.
_CFG_SUBWORD = ((1, 1, 0xFE), (3, 1, 0xFE), (2, 2, 0xFEFE), (0, 1, 0x00), (1, 1, 0xFF))
# Byte store (byte offset, size, data) to the STATUS lane of COUNT_BAD. When the W
# data repeats it on every lane, a whole-word write also writes 1 to
# TIMEOUT_ERR and STREAM_ERR and a non-zero value to COUNT_GOOD.
_STATUS_SUBWORD = (pl.ST_COUNT_BAD_LANE, 1, 0x0C)
_STATUS_GRADED = pl.ST_STICKY | pl.ST_COUNT_BAD | pl.ST_COUNT_GOOD


def _h(v: int | None) -> str:
    return "X" if v is None else f"0x{v:08x}"


def _bytes(seq: list[int]) -> str:
    return ",".join(f"{b:02x}" for b in seq)


def _maps(maps: frozenset[tuple[int, ...]]) -> str:
    return "|".join("".join(str(i) for i in m) for m in sorted(maps)) or "none"


def _clear_ops() -> list[kp.PokeOp]:
    """Write 1 to the sticky STATUS bits and to IRQ_STATUS.DRBG_ERR (counters untouched)."""
    return [kp.wr(pl.A_STATUS, pl.ST_STICKY), kp.wr(pl.A_IRQ_STATUS, pl.IRQ_DRBG_ERR)]


def _read_lists(
    head: list[kp.PokeOp], addr: int, n: int, tail: list[kp.PokeOp]
) -> list[list[kp.PokeOp]]:
    """POKE lists that run ``head``, then ``n`` loads of ``addr`` with one result slot
    each (``rdblk``, so each load has its own slv/dec), then ``tail``."""
    lists, cur = [], list(head)
    free = kp.N_SLOTS - sum(o.slots for o in cur)
    while n:
        k = min(n, free)
        if k:
            cur.append(kp.rdblk(addr, k, stride=0))
            n, free = n - k, free - k
        if n:
            lists.append(cur)
            cur, free = [], kp.N_SLOTS
    if sum(o.slots for o in tail) > free:
        lists.append(cur)
        cur = []
    lists.append(cur + list(tail))
    return lists


def _withdraw_bad_want(st_pre: int, st_post: int) -> int:
    """COUNT_BAD delta of one withdrawal plus the one DATA read in the span.

    COUNT_BAD counts each timeout and each stream error and saturates at 0xFF
    (architecture.adoc, STATUS.COUNT_BAD). The span holds at most one DATA read,
    so at most one timeout, and TIMEOUT_ERR reads 0 before it (the caller
    grades that), so the sticky TIMEOUT_ERR after it is that timeout count.
    """
    pre = pl.st(st_pre, "COUNT_BAD")
    return min(pre + 1 + pl.st(st_post, "TIMEOUT_ERR"), pl.COUNT_BAD_MAX) - pre


@pyuvm.test()
class sep_km_drbg_sampler_rand_test(sep_base_test):
    """DRBG sampler timeouts, counters, prefetch, write refusals, TRNG reset and withdrawals."""

    required_evidence = _REQUIRED

    # --- transport ---------------------------------------------------------------

    async def _run(self, ops, *, x_ok=(), **kw) -> list[kp.PokeResult]:
        """Run ``ops``. An unknown bit fails the leaf, except in the op indices ``x_ok``."""
        res = await self.poke.run(ops, allow_unknown=True, **kw)
        bad = [r for r in res if not r.known and r.index not in x_ok]
        if bad:
            raise AssertionError(
                "POKE result with an unknown bit: "
                + ", ".join(f"op {r.index} ({r.op.name})" for r in bad)
            )
        return res

    @staticmethod
    def _acc(
        res: list[kp.PokeResult], err: set[int] = frozenset(), skip: set[int] = frozenset()
    ) -> list[str]:
        """Response faults: an op in ``err`` must answer SLVERR (slv 1, dec 0); an op
        in ``skip`` is not graded; every other reporting op OKAY (slv 0, dec 0). Each
        graded op needs a clean clear before it."""
        out = []
        for r in res:
            if not r.op.reports or r.index in skip:
                continue
            want = 1 if r.index in err else 0
            if r.slv != want or r.dec or not r.clean:
                out.append(f"op{r.index}:{r.op.name}:slv={r.slv},dec={r.dec},clean={int(r.clean)}")
        return out

    def _status(self, v: int) -> int:
        self.rsvd["STATUS"] |= v & ~pl.STATUS_FIELDS & pl.WORD_MASK
        return v & pl.STATUS_FIELDS

    def _irq(self, v: int) -> int:
        self.rsvd["IRQ_STATUS"] |= v & ~pl.IRQ_FIELDS & pl.WORD_MASK
        return v & pl.IRQ_FIELDS

    def _gate(self, on: bool) -> None:
        if on:
            open_graded_window(TEST, self.logger)
        else:
            close_graded_window(self.logger)

    def _hs_between(self, c0: int, c1: int) -> int:
        """Handshakes in the TREADY runs that start after cycle ``c0`` and by ``c1``."""
        return sum(hs for start, _, hs in self.mon.runs if c0 < start <= c1)

    async def _mark(self, _k: int) -> None:
        """A sync op: keep the TREADY monitor cycle."""
        self.marks.append(self.mon.cycle)
        return None

    async def _wait_sep_reset_n(self) -> None:
        for _ in range(_SEP_RESET_BOUND):
            await RisingEdge(cocotb.top.clk_i)
            if self.rd(cocotb.top.dbg_sep_reset_n_o, allow_unknown=True):
                return
        raise AssertionError(f"dbg_sep_reset_n_o did not read 1 within {_SEP_RESET_BOUND} clocks")

    async def _wait_tvalid(self, bound: int = _TVALID_BOUND) -> tuple[int, int] | None:
        """Wait (bounded) for ``km_entropy_tvalid_o`` = 1; return (tvalid, tready) of that clock.

        TREADY of that clock is read known, so an X fails the leaf.
        """
        dut = cocotb.top
        for _ in range(bound):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.km_entropy_tvalid_o, allow_unknown=True):
                return 1, self.rd_known(dut.km_entropy_tready_o)
        return None

    async def _entropy_init(self, *, reset_trng: bool, what: str) -> None:
        """The entropy initialization: ESRC, CSRNG and EDN programming, the bounded
        startup poll for the first seed, then EDN enable. Without a TRNG reset it
        first clears ESRC CTRL.MODULE_ENABLE (``_esrc_disable``)."""
        await self.assert_noise_force_active()
        if not reset_trng:
            await self._esrc_disable()
        cfg = self.entropy_cfg
        await self.start_seq(
            SepEsrcConfigSeq(f"esrc_config_{what}", cfg=cfg, reset_trng=reset_trng)
        )
        sel = await self._cpu_ctrl_rd("EXT_TRNG_SRC_SEL")
        self.chk.ctrl(
            "SMP-EXT-SEL-INTERNAL",
            sel == cfg.ext_trng_src_sel and not sel & (1 << _EXT),
            init=what,
            sel=_h(sel),
            want=_h(cfg.ext_trng_src_sel),
        )
        await self.start_seq(SepEsrcEnableGeneratorsSeq(f"esrc_gens_{what}"))
        if not await self.wait_seed_ready():
            await self.report_entropy_stall()
            raise AssertionError(f"ESRC produced no seed in the {what} entropy initialization")
        await self.start_seq(_EdnAutoOnlySeq(f"edn_enable_{what}"))

    async def _esrc_disable(self) -> None:
        """Write ESRC CTRL with MODULE_ENABLE 0 and read it back.

        MODULE_ENABLE and every generator reset to 1 (entropy_source.rdl:46, :565),
        so from its last reset the entropy source health-tests the noise input,
        which the leaf holds until its noise driver starts. ALERT_THRESHOLD (4)
        failing windows put the main state machine in AlertHang, which only
        ``rst_ni`` or MODULE_ENABLE 0 ends (hw/ip/entropy_source/doc/architecture.adoc:137).
        The CTRL write of SepEsrcConfigSeq then gives the enable pulse that restarts
        startup health testing (hw/ip/entropy_source/doc/architecture.adoc:228).
        """
        off = ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=0)
        wr = SepAxiAccessSeq("wr_esrc_ctrl", op=SepAxiOp.WRITE, addr=_ESRC_CTRL, wdata=off, size=2)
        await self.start_seq(wr)
        rd = SepAxiAccessSeq("rd_esrc_ctrl", op=SepAxiOp.READ, addr=_ESRC_CTRL, size=2)
        await self.start_seq(rd)
        if not (wr.resp_ok and rd.resp_ok) or rd.rdata & _ESRC_MODULE_ENABLE:
            raise AssertionError(
                f"ESRC CTRL did not read MODULE_ENABLE 0 after the write of {_h(off)}: "
                f"wr_ok={int(wr.resp_ok)} rd_ok={int(rd.resp_ok)} ctrl={_h(rd.rdata)}"
            )

    async def _watch_trng_reset(self) -> None:
        """Count the clocks with the TRNG gated reset low until ``self._trng_watch_stop``.

        In each such clock the three TRNG host paths must read isolated and the
        KM warm reset low. An X or Z probe raises.
        """
        dut = cocotb.top
        w = self.trng_watch
        while not self._trng_watch_stop:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.trng_gated_rst_n_probe_o) == 0:
                w["rst_clks"] += 1
                if self.rd(dut.trng_axi_isolated_probe_o) != _TRNG_ISO_ALL:
                    w["not_isolated"] += 1
                if self.rd(dut.km_gated_rst_n_probe_o) != 0:
                    w["km_not_held"] += 1

    # --- HK-STRM ------------------------------------------------------------------

    def _strm(self, arm: int, mode: int = 0) -> None:
        dut = cocotb.top
        dut.km_strm_wd_mode_i.value = mode
        dut.km_strm_wd_arm_i.value = arm

    async def _strm_idle_pulse(self) -> tuple[int, int]:
        """Case a: one withdrawal with no read active. Returns (fired, tready)."""
        dut = cocotb.top
        tready_first = self.rd(dut.km_entropy_tready_o, allow_unknown=True)
        await ClockCycles(dut.clk_i, self.plan.pulse_delay + 1)
        self._strm(1, 0)
        fired = 0
        for _ in range(_FIRE_BOUND):
            await RisingEdge(dut.clk_i)
            if self.rd(dut.km_strm_wd_fired_o):
                fired = 1
                break
        await ClockCycles(dut.clk_i, 4)
        tready = self.rd(dut.km_strm_wd_tready_o)
        self._strm(0)
        await ClockCycles(dut.clk_i, 2)
        self.logger.info(
            "LOG HK-STRM case=a tready_first=%d delay=%d fired=%d tready_at_pulse=%d",
            tready_first,
            self.plan.pulse_delay,
            fired,
            tready,
        )
        return fired, tready

    # --- HK-STRM-PAT --------------------------------------------------------------

    def _pat(self, arm: int, data: int = 0) -> None:
        dut = cocotb.top
        dut.km_strm_pat_data_i.value = data & pl.WORD_MASK
        dut.km_strm_pat_arm_i.value = arm

    async def _pat_wait_beat(self) -> int:
        """Wait (bounded) for ``km_strm_pat_beat_o`` = 1, the partial beat that
        the sink takes. Returns 1 when it rose within ``_FIRE_BOUND`` clocks,
        else 0; the caller's named check grades it."""
        dut = cocotb.top
        for _ in range(_FIRE_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.km_strm_pat_beat_o):
                await RisingEdge(dut.clk_i)
                return 1
        await RisingEdge(dut.clk_i)
        return 0

    async def _pat_drop(self) -> dict[str, int]:
        """Drop the arm. The hook ends its force by forcing the live values and
        releases the sink nets only in a clock in which each live value equals the
        value it forced last. After ``_PAT_SETTLE_CLKS`` clocks: both readbacks
        read 0 and the sink TVALID equals the live TVALID."""
        dut = cocotb.top
        self._pat(0)
        await ClockCycles(dut.clk_i, _PAT_SETTLE_CLKS)
        await ReadOnly()
        out = {
            "beat_after_drop": self.rd(dut.km_strm_pat_beat_o),
            "fired_after_drop": self.rd(dut.km_strm_pat_fired_o),
            "sink_eq_live": int(
                self.rd(dut.km_strm_sink_tvalid_o, allow_unknown=True)
                == self.rd(dut.km_entropy_tvalid_o, allow_unknown=True)
            ),
        }
        await RisingEdge(dut.clk_i)
        return out

    @staticmethod
    def _pat_dropped(d: dict[str, int]) -> bool:
        return d["beat_after_drop"] == 0 and d["fired_after_drop"] == 0 and d["sink_eq_live"] == 1

    async def _active_release(self, out: dict) -> None:
        """Start the entropy initialization while a DATA read waits, and record the
        first two handshakes on KM-ENTROPY.

        Before the read the prefetch path requests (TREADY 1). A DATA read that
        starts stops the prefetch path, and the read path enters its request
        state (architecture.adoc:882, 890-891), so the read start shows a
        TREADY-low stretch and then TREADY high with the read waiting. The text
        gives no length for the stretch, so its length is logged.
        The entropy initialization starts after that clock. A handshake is a
        clock with ``km_entropy_tvalid_o`` and ``km_entropy_tready_o`` both 1;
        its word is ``km_entropy_tdata_o``.
        """
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        out["tready_at_start"] = self.rd_known(dut.km_entropy_tready_o)
        low = 0
        for n in range(_DIP_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            ready = self.rd_known(dut.km_entropy_tready_o)
            if ready == 0:
                low += 1
            elif low:
                out["read_start_clk"] = n
                out["dip_clks"] = low
                break
        else:
            raise AssertionError(
                f"no TREADY-low clock and return to TREADY high within {_DIP_BOUND} clocks "
                "after the active-read sync"
            )
        await RisingEdge(dut.clk_i)
        if self.noise is None:
            self.noise = self.start_esrc_noise_driver()
        init = cocotb.start_soon(self._entropy_init(reset_trng=False, what="active_read"))
        beats: list[int] = []
        for _ in range(_TVALID_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd_known(dut.km_entropy_tready_o) and self.rd_known(dut.km_entropy_tvalid_o):
                beats.append(self.rd_known(dut.km_entropy_tdata_o))
                if len(beats) == 2:
                    break
        out["beats"] = beats
        await RisingEdge(dut.clk_i)
        await init

    # --- scenario ----------------------------------------------------------------

    async def run_scenario(self) -> None:
        self.noise = None
        try:
            await self._scenario()
        finally:
            if self.noise is not None:
                await self.noise.stop()
                self.noise = None

    async def _scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        self.rng = SepSeededRng(seed)
        self.plan = pl.draw_plan(self.rng, seed)
        self.pat_word = self.rng.getrandbits(32)
        for name, value in [*self.plan.draws, ("pat_word", _h(self.pat_word))]:
            self.logger.info("DRAW %s=%s", name, value)
        self.ext_plan = pl.draw_ext_plan(seed)
        for name, value in self.ext_plan.draws:
            self.logger.info("DRAW %s=%s", name, value)
        self.chk = SepChkLog(self, TEST, seed)
        self.rsvd = {"STATUS": 0, "IRQ_STATUS": 0}
        self.controls: dict[str, bool] = {}
        self.marks: list[int] = []
        self.true_withdrawals = 0
        self.first_active_graded = 0
        self.entropy_cfg = SepEntropyCfg(glen=_EDN_GLEN, reseed_interval=_EDN_RESEED_EVERY)

        # Step 1: cold reset, stalled stream (no entropy initialization), KM boot.
        self._gate(False)
        await self.bring_up_no_cpu()
        await self._wait_sep_reset_n()
        self.swrst = SepSwReset(self)
        self.poke = SepKmPoke(self)
        self.mon = SepKmTreadyMonitor(self)
        self.mon.start()
        await self.swrst.release("km")
        await self.poke.wait_boot()
        self._gate(True)

        if cocotb.plusargs.get("sep_smp_sat") == "1":
            self.required_evidence = _REQUIRED_SAT
            await self._sat_only()
            self.chk.finish()
            return

        await self._step_reset_values()
        await self._step_timeouts()
        await self._step_writes()
        await self._step_stalled_prefetch()
        await self._step_bad_counter()
        await self._step_irq_gate()
        await self._step_ext_stream()
        await self._step_withdraw_and_active()
        await self._step_trng_reset()
        await self._step_first_read()
        await self._step_fed_twin()
        await self._step_good_clear()
        await self._step_live_prefetch()
        await self._step_counters()
        await self._step_stream_errors()
        await self._step_end()
        self.chk.finish()

    # Step 2.
    async def _step_reset_values(self) -> None:
        res = await self._run([kp.rd(pl.A_CFG), kp.rd(pl.A_STATUS), kp.rd(pl.A_IRQ_STATUS)])
        st = self._status(res[1].value)
        self.chk.ctrl(
            "SMP-RESET-VALUES",
            res[0].value == pl.CFG_RESET and st == pl.STATUS_RESET and not self._acc(res),
            cfg=_h(res[0].value),
            cfg_reset=_h(pl.CFG_RESET),
            status=_h(st),
            status_reset=_h(pl.STATUS_RESET),
        )
        self.logger.info("LOG reset irq_status=%s", _h(self._irq(res[2].value)))

    # Step 3.
    async def _step_timeouts(self) -> None:
        self.stalled_stream_err = []
        self.stalled_bad_delta = []
        for t in self.plan.t_order:
            ops = [
                kp.wr(pl.A_CFG, pl.cfg(t, 0)),
                kp.rd(pl.A_CFG),
                kp.wr(pl.A_IRQ_STATUS, pl.IRQ_DRBG_ERR),
                kp.wr(pl.A_STATUS, pl.ST_TIMEOUT_ERR),
                kp.rd(pl.A_IRQ_STATUS),
                kp.rd(pl.A_STATUS),
                kp.rd(pl.A_DATA),
                kp.rd(pl.A_STATUS),
                kp.rd(pl.A_IRQ_STATUS),
                kp.wr(pl.A_STATUS, 0),
                kp.rd(pl.A_STATUS),
                kp.wr(pl.A_STATUS, pl.ST_TIMEOUT_ERR),
                kp.rd(pl.A_STATUS),
                kp.wr(pl.A_IRQ_STATUS, pl.IRQ_DRBG_ERR),
            ]
            n0 = len(self.mon.runs)
            self.mon.take_xz()
            res = await self._run(ops, timeout_cycles=_STALLED_LIST_CYCLES)
            xz = self.mon.take_xz()
            runs = self.mon.runs[n0:]
            irq_pre, st_pre = self._irq(res[4].value), self._status(res[5].value)
            st, irq = self._status(res[7].value), self._irq(res[8].value)
            st_w0, st_w1 = self._status(res[10].value), self._status(res[12].value)
            self.chk.ctrl(
                "SMP-TO-CLEAR",
                not irq_pre & pl.IRQ_DRBG_ERR and not st_pre & pl.ST_TIMEOUT_ERR,
                t=t,
                drbg_err=int(bool(irq_pre & pl.IRQ_DRBG_ERR)),
                timeout_err=pl.st(st_pre, "TIMEOUT_ERR"),
            )
            delta = pl.st(st, "COUNT_BAD") - pl.st(st_pre, "COUNT_BAD")
            self.stalled_stream_err.append(pl.st(st, "STREAM_ERR"))
            self.stalled_bad_delta.append(delta)
            acc = self._acc(res, {6})
            tready_clks = [r[1] for r in runs]
            handshakes = sum(r[2] for r in runs)
            fields = dict(
                t=t,
                cfg_rd=_h(res[1].value),
                tready_runs=len(runs),
                tready_clks=tready_clks,
                handshakes=handshakes,
                xz_cycles=xz,
                slv=res[6].slv,
                dec=res[6].dec,
                data=_h(res[6].value),
                status_lo4=f"0x{st & pl.ST_FLAGS:x}",
                count_bad_delta=delta,
                drbg_err=int(bool(irq & pl.IRQ_DRBG_ERR)),
                drbg_ready=pl.st(st, "DRBG_READY"),
                timeout_err_w0=pl.st(st_w0, "TIMEOUT_ERR"),
                timeout_err_w1c=pl.st(st_w1, "TIMEOUT_ERR"),
                bad_responses=",".join(acc) or "none",
            )
            cond = (
                res[1].value == pl.cfg(t, 0)
                and tready_clks == [t]
                and handshakes == 0
                and xz == 0
                and res[6].value == 0
                and st & pl.ST_FLAGS == pl.ST_TIMEOUT_ERR
                and delta == 1
                and irq & pl.IRQ_DRBG_ERR
                and pl.st(st_w0, "TIMEOUT_ERR") == 1
                and pl.st(st_w1, "TIMEOUT_ERR") == 0
                and not acc
            )
            if t in pl.GRADED_STALLED_T:
                self.chk.ok("SMP-TO", cond, **fields)
            else:
                self.chk.ctrl("SMP-TO-OPEN", cond, control=1, **fields)

    # Step 4.
    async def _step_writes(self) -> None:
        ops = [
            kp.wr(pl.A_IRQ_STATUS, pl.IRQ_SLVERR, raw=True),
            kp.rd(pl.A_IRQ_STATUS, raw=True),
            kp.rd(pl.A_STATUS),
            kp.rd(pl.A_PDATA),
            kp.wr(pl.A_DATA, _DATA_WR_WORD),
            kp.rd(pl.A_IRQ_STATUS, raw=True),
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_IRQ_STATUS, pl.IRQ_SLVERR, raw=True),
            kp.rd(pl.A_IRQ_STATUS, raw=True),
            kp.wr(pl.A_PDATA, _PDATA_WR_WORD),
            kp.rd(pl.A_IRQ_STATUS, raw=True),
            kp.rd(pl.A_PDATA),
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_IRQ_STATUS, pl.IRQ_SLVERR, raw=True),
        ]
        res = await self._run(ops, x_ok={3, 11})
        clear = [int(bool(self._irq(res[i].value) & pl.IRQ_SLVERR)) for i in (1, 8)]
        after = [int(bool(self._irq(res[i].value) & pl.IRQ_SLVERR)) for i in (5, 10)]
        sts = [self._status(res[i].value) for i in (2, 6, 12)]
        # PREFETCH_DATA has no reset value. Both reads unknown: no compare here
        # (the held-word leg grades the same claim on a known value). One
        # unknown and one known, or two different known values: not kept.
        pdata_known = res[3].known and res[11].known
        pdata_kept = (
            res[3].value == res[11].value
            if pdata_known
            else (not res[3].known and not res[11].known)
        )
        self.chk.ctrl("SMP-WR-CLEAR", clear == [0, 0], clear_before=clear)
        acc = self._acc(res, {4, 9})
        self.chk.ok(
            "SMP-WR",
            res[4].slv == 1
            and res[9].slv == 1
            and after == [1, 1]
            and sts[0] == sts[1] == sts[2]
            and pdata_kept
            and not acc,
            data_wr_slv=res[4].slv,
            pdata_wr_slv=res[9].slv,
            axi_slverr=after,
            clear_before=clear,
            status=[_h(s) for s in sts],
            pdata=[_h(res[3].value), _h(res[11].value)],
            pdata_known=[int(res[3].known), int(res[11].known)],
            point="stalled",
            bad_responses=",".join(acc) or "none",
        )
        self.status_kept_after_wr = sts[0] == sts[2]
        await self._cfg_subword()

    async def _cfg_subword(self) -> None:
        """Sub-word CFG stores end in an outcome AXI allows; values logged.

        A word write first sets PREFETCH and RSVD, so lane 0 holds ones the
        lane 1 to 3 stores must keep when the slave merges the strobed lanes.
        AXI also lets it write the whole bus word (the W data the tb write
        capture observed for the store), or answer an error
        (``kp.stb_outcomes``). The exact value is INFO-SMP-CFG-SUBWORD. A word
        write restores CFG.
        """
        before = (await self._run([kp.rd(pl.A_CFG, raw=True)]))[0]
        seed = before.value | pl.CFG_PREFETCH | pl.CFG_RSVD
        wr = await self._run([kp.wr(pl.A_CFG, seed), kp.rd(pl.A_CFG)])
        self.chk.ctrl(
            "SMP-CFG-SUBWORD-SEED",
            before.known and wr[0].slv == 0 and wr[1].known and wr[1].value == seed,
            before=_h(before.value),
            cfg=_h(wr[1].value),
            want=_h(seed),
        )
        cur = wr[1].value
        live = 0
        for off, size, data in _CFG_SUBWORD:
            st, r = await self._run([kp.stb(pl.A_CFG + off, data, size), kp.rd(pl.A_CFG)])
            bus = self.poke.bus_word(st)
            merged, full = kp.stb_outcomes(
                cur, pl.A_CFG + off, size, data, pl.CFG_PREFETCH | pl.CFG_RSVD | pl.CFG_TIMEOUT, bus
            )
            known = r.known and st.flags_known
            slv, dec = (st.slv, st.dec) if known else (None, None)
            allowed = tuple(
                v for v in ((cur, merged, full) if slv else (merged, full)) if v is not None
            )
            live += cur not in allowed
            self.chk.ok(
                "SMP-CFG-SUBWORD",
                known and full is not None and not dec and r.value in allowed,
                offset=off,
                size=size,
                data=_h(data),
                w_data=_h(bus),
                slverr=slv,
                decerr=dec,
                allowed=",".join(_h(v) for v in allowed),
                rdata=_h(r.value),
            )
            self.chk.info(
                "SMP-CFG-SUBWORD",
                offset=off,
                size=size,
                before=_h(cur),
                rdata=_h(r.value),
                lanes_merged=_h(merged),
                whole_word=_h(full),
                chk="CHK-SMP-CFG-SUBWORD",
            )
            cur = r.value
        await self._status_subword()
        restore = await self._run([kp.wr(pl.A_CFG, before.value, raw=True), kp.rd(pl.A_CFG)])
        self.chk.ctrl(
            "SMP-CFG-SUBWORD-RESTORE",
            restore[1].known and restore[1].value == before.value and live > 0,
            cfg=_h(restore[1].value),
            before=_h(before.value),
            stores_that_must_change=live,
        )

    async def _status_subword(self) -> None:
        """Word clears of STATUS, then a byte store to the COUNT_BAD lane.

        A stalled DATA read at timeout 1 sets TIMEOUT_ERR and raises COUNT_BAD.
        The word writes clear TIMEOUT_ERR, STREAM_ERR and COUNT_GOOD and leave
        COUNT_BAD; the STATUS reads before and after them grade that. The
        stream is stalled and no withdrawal has run, so STREAM_ERR and
        COUNT_GOOD read 0 before the clears (logged). The byte store then ends
        in an outcome AXI allows; an OKAY store must change STATUS, because
        the strobed COUNT_BAD lane carries non-zero data in both the merged and
        the whole-word outcome. The whole word is the W data the tb write
        capture observed for the store; W data not observed, or without the
        store data on its strobed lane, fails the grade. No DATA read
        runs between the clears and the store.
        """
        off, size, data = _STATUS_SUBWORD
        a = pl.A_STATUS
        res = await self._run(
            [
                kp.wr(pl.A_CFG, pl.cfg(1, 0)),
                kp.rd(pl.A_DATA),
                kp.rd(a),
                kp.wr(a, pl.ST_STICKY),
                kp.wr(a, pl.CLR_GOOD_LOW),
                kp.rd(a),
                kp.stb(a + off, data, size),
                kp.rd(a),
                kp.wr(pl.A_IRQ_STATUS, pl.IRQ_DRBG_ERR),
            ]
        )
        pre_clear, before, st, r = res[2], res[5], res[6], res[7]
        pc = self._status(pre_clear.value)
        cur = self._status(before.value)
        cleared = ("TIMEOUT_ERR", "STREAM_ERR", "COUNT_GOOD")
        self.chk.ok(
            "SMP-STATUS-SUBWORD",
            pre_clear.known
            and before.known
            and res[1].slv == 1
            and pl.st(pc, "TIMEOUT_ERR") == 1
            and pl.st(pc, "COUNT_BAD") != 0
            and all(pl.st(cur, f) == 0 for f in cleared)
            and pl.st(cur, "COUNT_BAD") == pl.st(pc, "COUNT_BAD"),
            step="clear",
            data_slv=res[1].slv,
            pre_clear=_h(pre_clear.value),
            after_clear=_h(before.value),
            timeout_err=[pl.st(pc, "TIMEOUT_ERR"), pl.st(cur, "TIMEOUT_ERR")],
            stream_err=[pl.st(pc, "STREAM_ERR"), pl.st(cur, "STREAM_ERR")],
            count_good=[pl.st(pc, "COUNT_GOOD"), pl.st(cur, "COUNT_GOOD")],
            count_bad=[pl.st(pc, "COUNT_BAD"), pl.st(cur, "COUNT_BAD")],
        )
        self.chk.ctrl(
            "SMP-STATUS-SUBWORD-SEED",
            before.known and res[3].slv == 0 and res[4].slv == 0 and pl.st(cur, "COUNT_BAD") != 0,
            before=_h(before.value),
            count_bad=pl.st(cur, "COUNT_BAD"),
            clear_slv=[res[3].slv, res[4].slv],
        )
        lanes = kp.stb_lane_mask(a + off, size)
        bus = self.poke.bus_word(st)
        lane_data = kp.stb_lane_data(a + off, size, data)
        merged = pl.status_after_write(cur, lane_data, lanes)
        w = None if bus is None or bus & lanes != lane_data else bus
        full = None if w is None else pl.status_after_write(cur, w, pl.WORD_MASK)
        got = self._status(r.value) & _STATUS_GRADED
        changed = got != cur & _STATUS_GRADED
        known = before.known and r.known and st.flags_known
        slv, dec = (st.slv, st.dec) if known else (None, None)
        allowed = {
            v & _STATUS_GRADED
            for v in ((cur, merged, full) if slv else (merged, full))
            if v is not None
        }
        self.chk.ok(
            "SMP-STATUS-SUBWORD",
            known and full is not None and not dec and got in allowed and (slv or changed),
            before=_h(before.value),
            rdata=_h(r.value),
            offset=off,
            size=size,
            data=_h(data),
            w_data=_h(bus),
            slverr=slv,
            decerr=dec,
            changed=int(changed),
            allowed=",".join(_h(v) for v in sorted(allowed)),
        )

    # Step 5.
    async def _step_stalled_prefetch(self) -> None:
        t = pl.PREFETCH_T
        ops = [
            kp.wr(pl.A_CFG, pl.cfg(t, 0)),
            *_clear_ops(),
            kp.rd(pl.A_DATA),
            kp.rd(pl.A_STATUS),
            kp.rd(pl.A_IRQ_STATUS),
            kp.wr(pl.A_STATUS, pl.ST_TIMEOUT_ERR),
            kp.wr(pl.A_IRQ_STATUS, pl.IRQ_DRBG_ERR),
            kp.rd(pl.A_STATUS),
            kp.rd(pl.A_IRQ_STATUS),
            kp.wr(pl.A_CFG, pl.cfg(t, 1)),
            kp.rd(pl.A_STATUS),
            kp.sync(),
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_CFG, pl.cfg(t, 0)),
        ]

        async def window(_k: int) -> None:
            c0 = self.mon.cycle
            await ClockCycles(cocotb.top.clk_i, pl.PREFETCH_WINDOW_CLKS)
            self.window_cycles = self.mon.cycle - c0
            self.window_span = (c0, self.mon.cycle)
            return None

        n0 = len(self.mon.runs)
        self.mon.take_xz()
        res = await self._run(ops, on_sync=window)
        xz = self.mon.take_xz()
        st_to, irq_to = self._status(res[4].value), self._irq(res[5].value)
        st_clr, irq_clr = self._status(res[8].value), self._irq(res[9].value)
        acc = self._acc(res, {3})
        ctrl_ok = (
            res[3].value == 0
            and pl.st(st_to, "TIMEOUT_ERR") == 1
            and irq_to & pl.IRQ_DRBG_ERR
            and pl.st(st_clr, "TIMEOUT_ERR") == 0
            and not irq_clr & pl.IRQ_DRBG_ERR
            and not acc
        )
        self.controls["pre_active_timeout"] = bool(ctrl_ok)
        self.chk.ctrl(
            "SMP-PRE-ACTIVE-TIMEOUT",
            ctrl_ok,
            t=t,
            slv=res[3].slv,
            data=_h(res[3].value),
            timeout_err=pl.st(st_to, "TIMEOUT_ERR"),
            cleared=int(pl.st(st_clr, "TIMEOUT_ERR") == 0 and not irq_clr & pl.IRQ_DRBG_ERR),
        )
        before, after = self._status(res[11].value), self._status(res[13].value)
        runs = self.mon.runs[n0:]
        # The prefetch path requests on the stalled stream: one TREADY run with
        # no handshake covers every clock of the window.
        c0, c1 = self.window_span
        cover = [r for r in runs if r[0] <= c0 and r[0] + r[1] - 1 >= c1 and r[2] == 0]
        self.pre_stalled = {
            "ok": len(cover) == 1
            and xz == 0
            and pl.st(after, "PREFETCHED") == 0
            and pl.st(after, "TIMEOUT_ERR") == 0
            and pl.st(before, "TIMEOUT_ERR") == 0
            and pl.st(after, "COUNT_BAD") == pl.st(before, "COUNT_BAD"),
            "window": self.window_cycles,
            "prefetched": pl.st(after, "PREFETCHED"),
            "timeout_err": pl.st(after, "TIMEOUT_ERR"),
            "bad_before": pl.st(before, "COUNT_BAD"),
            "bad_after": pl.st(after, "COUNT_BAD"),
            "acc": acc,
            "tready_cover": f"{cover[0][0]}+{cover[0][1]}" if cover else "none",
            "span": f"{c0}-{c1}",
            "xz": xz,
        }
        self.logger.info(
            "LOG stalled prefetch window=%d status_before=%s status_after=%s tready_runs=%s",
            self.window_cycles,
            pl.status_text(before),
            pl.status_text(after),
            [r[1] for r in runs],
        )

    # Step 6.
    async def _step_bad_counter(self) -> None:
        head = [
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_STATUS, pl.CLR_BAD_LOW),
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_CFG, pl.cfg(1, 0)),
            kp.wr(pl.A_STATUS, pl.ST_STICKY),
            kp.rd(pl.A_STATUS),
        ]
        tail = [
            kp.rd(pl.A_STATUS),
            *[kp.rd(pl.A_DATA) for _ in range(pl.EXTRA_READS)],
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_STATUS, 0),
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_STATUS, pl.CLR_BAD_FULL),
            kp.rd(pl.A_STATUS),
            *_clear_ops(),
        ]
        lists = _read_lists(head, pl.A_DATA, pl.BAD_LOOP_READS, tail)
        runs = [await self._run(ops, timeout_cycles=_BAD_LOOP_CYCLES) for ops in lists]
        h, t = runs[0], runs[-1][len(runs[-1]) - len(tail) :]
        ne = pl.EXTRA_READS
        b = [
            pl.st(self._status(r.value), "COUNT_BAD")
            for r in (h[0], h[2], h[5], t[0], t[1 + ne], t[3 + ne], t[5 + ne])
        ]
        loop = [
            (d, f)
            for res in runs
            for r in res
            if r.op.name == "rdblk"
            for d, f in zip(r.data, r.flags)
        ]
        loop_slverr = sum(1 for _, f in loop if f.clean and (f.slv, f.dec) == (1, 0))
        acc = []
        for k, res in enumerate(runs):
            err = {t[1 + i].index for i in range(ne)} if k == len(runs) - 1 else set()
            blk = {r.index for r in res if r.op.name == "rdblk"}
            acc += [f"list{k}:{a}" for a in self._acc(res, err, skip=blk)]
        if len(loop) != pl.BAD_LOOP_READS or loop_slverr != pl.BAD_LOOP_READS:
            acc.append(f"loop_slverr={loop_slverr}/{pl.BAD_LOOP_READS}")
        self.bad = {
            "low_before": b[0],
            "clear_low": b[1],
            "start": b[2],
            "sat": b[3],
            "extra": b[4],
            "zero_write": b[5],
            "clear_full": b[6],
            "loop_slverr": loop_slverr,
            "acc": acc,
        }
        self.chk.ctrl(
            "SMP-CNT-BAD-NONZERO",
            0 < b[0] < pl.COUNT_BAD_MAX and b[5] != 0,
            bad_low_before=b[0],
            bad_before_full_clear=b[5],
        )
        or_loads = 0
        for d, _ in loop:
            or_loads |= d
        self.chk.info(
            "SMP-LOOP",
            side="bad",
            reads=len(loop),
            nonzero_loads=sum(1 for d, _ in loop if d),
            or_loads=_h(or_loads),
            loop_slverr=loop_slverr,
        )

    # After step 6: the KM CPU interrupt gate of a sampler timeout (stalled stream).
    async def _step_irq_gate(self) -> None:
        t = self.ext_plan.irq_t
        L = _Ops()
        L.add(None, kp.wr(pl.A_IRQ_ENABLE, pl.IRQ_ENABLE_RESET))
        L.add("en_off", kp.rd(pl.A_IRQ_ENABLE))
        L.add(None, kp.sync())
        L.add(None, kp.wr(pl.A_CFG, pl.cfg(t, 0)))
        L.add("cfg", kp.rd(pl.A_CFG))
        L.add(None, *_clear_ops())
        L.add("irq_pre", kp.rd(pl.A_IRQ_STATUS))
        L.add("data", kp.rd(pl.A_DATA))
        L.add("st", kp.rd(pl.A_STATUS))
        L.add("irq", kp.rd(pl.A_IRQ_STATUS))
        L.add("en_masked", kp.rd(pl.A_IRQ_ENABLE))
        L.add(None, kp.sync())
        L.add(None, kp.wr(pl.A_IRQ_ENABLE, pl.IRQ_EN_DRBG_ERR))
        L.add("en_on", kp.rd(pl.A_IRQ_ENABLE))
        L.add(None, kp.sync())
        L.add(None, kp.wr(pl.A_IRQ_STATUS, pl.IRQ_DRBG_ERR))
        L.add("irq_clr", kp.rd(pl.A_IRQ_STATUS))
        L.add(None, kp.sync())
        L.add(None, kp.wr(pl.A_IRQ_ENABLE, pl.IRQ_ENABLE_RESET))
        L.add("en_end", kp.rd(pl.A_IRQ_ENABLE))
        L.add(None, *_clear_ops(), kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 0)))
        windows = (_IRQ_WINDOW, _IRQ_LOW_WINDOW, _IRQ_WINDOW, _IRQ_WINDOW)
        ones: list[int] = []

        async def on_sync(k: int) -> None:
            ones.append(await self._tap_window(cocotb.top.km_csr_irq_o, windows[k]))
            return None

        res = await self._run(L.ops, on_sync=on_sync, timeout_cycles=_STALLED_LIST_CYCLES)
        at = L.at
        en = {n: res[at[n]].value for n in ("en_off", "en_masked", "en_on", "en_end")}
        drbg = {
            n: int(bool(self._irq(res[at[n]].value) & pl.IRQ_DRBG_ERR))
            for n in ("irq_pre", "irq", "irq_clr")
        }
        st = self._status(res[at["st"]].value)
        d = res[at["data"]]
        acc = self._acc(res, {at["data"]})
        self.chk.ctrl(
            "SMP-IRQ-GATE-IDLE",
            ones[0] == 0 and en["en_off"] == pl.IRQ_ENABLE_RESET,
            irq_enable=_h(en["en_off"]),
            irq_high_clks=f"{ones[0]}/{windows[0]}",
        )
        self.chk.ok(
            "SMP-IRQ-GATE",
            res[at["cfg"]].value == pl.cfg(t, 0)
            and drbg["irq_pre"] == 0
            and d.slv == 1
            and d.dec == 0
            and d.value == 0
            and pl.st(st, "TIMEOUT_ERR") == 1
            and drbg["irq"] == 1
            and en["en_masked"] == pl.IRQ_ENABLE_RESET
            and ones[1] == 0
            and en["en_on"] == pl.IRQ_EN_DRBG_ERR
            and ones[2] == windows[2]
            and drbg["irq_clr"] == 0
            and ones[3] == 0
            and en["en_end"] == pl.IRQ_ENABLE_RESET
            and not acc,
            t=t,
            cfg_rd=_h(res[at["cfg"]].value),
            data_slv=d.slv,
            data=_h(d.value),
            timeout_err=pl.st(st, "TIMEOUT_ERR"),
            drbg_err=[drbg["irq_pre"], drbg["irq"], drbg["irq_clr"]],
            irq_enable=[_h(en[n]) for n in ("en_masked", "en_on", "en_end")],
            irq_high_masked=f"{ones[1]}/{windows[1]}",
            irq_high_enabled=f"{ones[2]}/{windows[2]}",
            irq_high_cleared=f"{ones[3]}/{windows[3]}",
            bad_responses=",".join(acc) or "none",
        )

    async def _tap_window(self, sig, clks: int) -> int:
        """The clocks of a ``clks``-clock window in which ``sig`` reads 1, each
        sampled after ReadOnly(). An X or Z sample fails the leaf."""
        clk = cocotb.top.clk_i
        ones = 0
        for _ in range(clks):
            await RisingEdge(clk)
            await ReadOnly()
            ones += self.rd_known(sig)
        await RisingEdge(clk)
        return ones

    # --- external stream 0 --------------------------------------------------------

    async def _cpu_ctrl_wr(self, reg: str, value: int) -> None:
        addr = SEP_CPU_CTRL.addr(reg)
        seq = SepAxiAccessSeq(f"wr_{reg}", op=SepAxiOp.WRITE, addr=addr, wdata=value, size=2)
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"{reg} write @0x{addr:08x} not OKAY")

    async def _cpu_ctrl_rd(self, reg: str) -> int:
        addr = SEP_CPU_CTRL.addr(reg)
        seq = SepAxiAccessSeq(f"rd_{reg}", op=SepAxiOp.READ, addr=addr, size=2)
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"{reg} read @0x{addr:08x} not OKAY")
        return seq.rdata & pl.WORD_MASK

    # After the interrupt gate: stream 0 from the External TRNG streams hook. The internal
    # endpoint is idle (no entropy initialization yet), so the source switch
    # withdraws no beat. Each leg ends with no beat pending, so the release
    # of the pins drops no held beat; the entropy initialization of step 6a
    # selects the internal source again.
    async def _step_ext_stream(self) -> None:
        await RisingEdge(cocotb.top.clk_i)
        self.ext = SepExtTrngStream(cocotb.top, idle_strb=pl.STRB_ALL, logger=self.logger).start(
            streams=(_EXT,)
        )
        for name, leg in (
            ("pack", self._leg_pack),
            ("pre_partial", self._leg_pre_partial),
            ("strm_ctrl", self._leg_strm_ctrl),
            ("to_asm", self._leg_to_asm),
            ("pre_held_wd", self._leg_pre_held_wd),
            ("asm_rst", self._leg_asm_rst),
        ):
            await self._cpu_ctrl_wr("EXT_TRNG_SRC_SEL", _EXT_SEL)
            sel = await self._cpu_ctrl_rd("EXT_TRNG_SRC_SEL")
            self.chk.ctrl("SMP-EXT-SEL", sel == _EXT_SEL, leg=name, sel=_h(sel), want=_h(_EXT_SEL))
            # The source of these two legs withdraws a held beat, which the sampler
            # assertion KmDrbgTvalidStability_A forbids; it is off for their span only.
            cocotb.top.km_drbg_wd_waive_i.value = int(name in _WD_WAIVE_LEGS)
            await leg()
            await self.ext.wait_sent(_EXT, _EXT_SENT_BOUND)
            cocotb.top.km_drbg_wd_waive_i.value = 0
        await RisingEdge(cocotb.top.clk_i)
        await self.ext.stop(release=True)

    def _ext_beats(self, mark) -> list[tuple[int, int]]:
        """(TDATA, TSTRB) of each stream 0 transfer after ``mark``."""
        return [(b.data, b.strb) for b in self.ext.beats_since(mark, _EXT)]

    async def _wait_ext_beats(self, mark, n: int, bound: int = _EXT_SENT_BOUND) -> None:
        """Wait at most ``bound`` clocks until stream 0 has transferred ``n`` beats
        after ``mark``."""
        for _ in range(bound):
            if self.ext.clk > mark.clk and len(self.ext.beats_since(mark, _EXT)) >= n:
                return
            await RisingEdge(cocotb.top.clk_i)
        raise AssertionError(
            f"stream 0 transferred {len(self.ext.beats_since(mark, _EXT))} of {n} beats "
            f"within {bound} clocks"
        )

    async def _leg_pack(self) -> None:
        """PREFETCH 0: every pattern of beats is queued before the first DATA
        read; each read assembles one word."""
        patterns = self.ext_plan.pack_patterns
        beats = [b for p in patterns for b in p]
        n = len(patterns)
        L = _Ops()
        L.add(None, kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 0)))
        L.add("cfg", kp.rd(pl.A_CFG))
        L.add(None, *_clear_ops())
        L.add("pre", kp.rd(pl.A_STATUS))
        L.add(None, kp.sync())
        L.add("reads", kp.rdblk(pl.A_DATA, n, stride=0))
        L.add("post", kp.rd(pl.A_STATUS))
        L.add("irq", kp.rd(pl.A_IRQ_STATUS))
        L.add(None, *_clear_ops())
        span: dict = {}

        async def on_sync(_k: int) -> None:
            span["mark"] = self.ext.mark()
            span["c0"] = self.mon.cycle
            for data, strb in beats:
                self.ext.send(_EXT, [data], strb)
            return None

        res = await self._run(L.ops, on_sync=on_sync)
        await self.ext.wait_sent(_EXT, _EXT_SENT_BOUND)
        hs_taps = self._hs_between(span["c0"], self.mon.cycle)
        got = self._ext_beats(span["mark"])
        at = L.at
        rd = res[at["reads"]]
        words = list(rd.data)
        seqs = [pl.pack_seq(p)[0] for p in patterns]
        maps = pl.ALL_LANE_MAPS
        for w, sq in zip(words, seqs):
            maps &= pl.lane_maps(w, sq)
        want = [pl.pack(p)[0] for p in patterns]
        pre, post = self._status(res[at["pre"]].value), self._status(res[at["post"]].value)
        irq = self._irq(res[at["irq"]].value)
        good_want = min(pl.st(pre, "COUNT_GOOD") + n, pl.COUNT_GOOD_MAX)
        acc = self._acc(res) + [
            f"read{i}" for i, f in enumerate(rd.flags) if f.slv or f.dec or not f.clean
        ]
        self.chk.ok(
            "SMP-PACK",
            res[at["cfg"]].value == pl.cfg(pl.RESET_T, 0)
            and len(words) == n
            and bool(maps)
            and got == beats
            and hs_taps == len(beats)
            and pl.st(post, "STREAM_ERR") == 0
            and pl.st(post, "TIMEOUT_ERR") == 0
            and pl.st(post, "COUNT_BAD") == pl.st(pre, "COUNT_BAD")
            and pl.st(post, "COUNT_GOOD") == good_want
            and not irq & pl.IRQ_DRBG_ERR
            and not acc,
            words=[_h(w) for w in words],
            bytes_want=[_bytes(sq) for sq in seqs],
            lane_maps=_maps(maps),
            strb=[",".join(f"{s:x}" for _, s in p) for p in patterns],
            dropped_bytes=[pl.pack(p)[1] for p in patterns],
            strb0_beats=sum(1 for _, s in beats if s == 0),
            beats=len(beats),
            handshakes_src=len(got),
            handshakes_taps=hs_taps,
            count_good_delta=pl.st(post, "COUNT_GOOD") - pl.st(pre, "COUNT_GOOD"),
            count_good_want=good_want,
            stream_err=pl.st(post, "STREAM_ERR"),
            timeout_err=pl.st(post, "TIMEOUT_ERR"),
            bad_responses=",".join(acc) or "none",
        )
        self.chk.info(
            "SMP-PACK-WORD",
            chk="CHK-SMP-PACK",
            words=[_h(w) for w in words],
            byte0_first=[_h(w) for w in want],
            same=words == want,
        )

    async def _leg_pre_partial(self) -> None:
        """PREFETCH 1: the beats of each pattern arrive one per sync, each followed
        by its drawn gap; STATUS is read after each beat."""
        e = self.ext_plan
        gaps = iter(e.pre_gaps)
        ok = True
        maps = pl.ALL_LANE_MAPS
        byte0_first: list[str] = []
        f: dict[str, list] = {
            k: [] for k in ("strb", "gaps", "prefetched", "pdata", "data", "bytes_want", "flags")
        }
        for pattern in e.pre_patterns:
            n = len(pattern)
            pg = [next(gaps) for _ in pattern]
            L = _Ops()
            L.add(None, kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 1)))
            L.add("cfg", kp.rd(pl.A_CFG))
            L.add(None, *_clear_ops())
            L.add("pre", kp.rd(pl.A_STATUS))
            for j in range(n):
                L.add(None, kp.sync())
                L.add(f"b{j}", kp.rd(pl.A_STATUS))
            L.add("pdata", kp.rd(pl.A_PDATA))
            L.add("data", kp.rd(pl.A_DATA))
            L.add("post", kp.rd(pl.A_STATUS))
            L.add(None, kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 0)))
            mark = self.ext.mark()

            async def on_sync(k: int, pattern=pattern, pg=pg) -> None:
                data, strb = pattern[k]
                self.ext.send(_EXT, [data], strb)
                await self.ext.wait_sent(_EXT, _EXT_SENT_BOUND)
                if pg[k]:
                    await ClockCycles(cocotb.top.clk_i, pg[k])
                return None

            res = await self._run(L.ops, on_sync=on_sync)
            at = L.at
            got = self._ext_beats(mark)
            seq = pl.pack_seq(pattern)[0]
            byte0_first.append(_h(pl.pack(pattern)[0]))
            pre, post = self._status(res[at["pre"]].value), self._status(res[at["post"]].value)
            pf = [pl.st(self._status(res[at[f"b{j}"]].value), "PREFETCHED") for j in range(n)]
            pf_want = [0] * (n - 1) + [1]
            d, pdata = res[at["data"]], res[at["pdata"]].value
            maps &= pl.lane_maps(d.value, seq)
            acc = self._acc(res)
            ok = ok and (
                res[at["cfg"]].value == pl.cfg(pl.RESET_T, 1)
                and got == pattern
                and pl.st(pre, "PREFETCHED") == 0
                and pf == pf_want
                and pdata == d.value
                and d.slv == 0
                and pl.st(post, "STREAM_ERR") == 0
                and pl.st(post, "COUNT_BAD") == pl.st(pre, "COUNT_BAD")
                and pl.st(post, "COUNT_GOOD") == pl.st(pre, "COUNT_GOOD")
                and not acc
            )
            f["strb"].append(",".join(f"{s:x}" for _, s in pattern))
            f["gaps"].append(",".join(str(g) for g in pg))
            f["prefetched"].append("".join(str(v) for v in pf))
            f["pdata"].append(_h(pdata))
            f["data"].append(_h(d.value))
            f["bytes_want"].append(_bytes(seq))
            f["flags"].append(
                f"slv={d.slv},stream_err={pl.st(post, 'STREAM_ERR')},"
                f"good_delta={pl.st(post, 'COUNT_GOOD') - pl.st(pre, 'COUNT_GOOD')},"
                f"beats={len(got)}/{n},bad={','.join(acc) or 'none'}"
            )
        f["lane_maps"] = _maps(maps)
        self.pre_partial = {"ok": ok and bool(maps), "fields": f}
        self.chk.info(
            "SMP-PRE-PARTIAL-WORD",
            chk="CHK-SMP-PRE-PARTIAL",
            data=f["data"],
            byte0_first=byte0_first,
        )

    async def _leg_strm_ctrl(self) -> None:
        """A full beat to the prefetch path and then TVALID low for the drawn gap;
        then one-clock pulses, each queued a drawn number of clocks after the
        TREADY rise of a waiting DATA read."""
        e = self.ext_plan
        word, gap = e.strm_drop
        pulses = e.strm_pulses
        L = _Ops()
        L.add(None, kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 1)))
        L.add("cfg_pf", kp.rd(pl.A_CFG))
        L.add(None, *_clear_ops())
        L.add("pre", kp.rd(pl.A_STATUS))
        L.add(None, kp.sync())
        L.add("drop", kp.rd(pl.A_STATUS))
        L.add("drop_irq", kp.rd(pl.A_IRQ_STATUS))
        L.add("drop_data", kp.rd(pl.A_DATA))
        L.add(None, kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 0)))
        L.add("cfg_rd", kp.rd(pl.A_CFG))
        for j in range(len(pulses)):
            L.add(None, kp.sync())
            L.add(f"p{j}", kp.rd(pl.A_DATA))
        L.add("post", kp.rd(pl.A_STATUS))
        L.add("irq", kp.rd(pl.A_IRQ_STATUS))
        L.add(None, *_clear_ops())
        marks: list = []
        recs: list[dict] = []
        tasks: list = []

        async def on_sync(k: int) -> None:
            if tasks:
                await tasks[-1]
            marks.append(self.ext.mark())
            if k == 0:
                self.ext.send(_EXT, [word])
                await self.ext.wait_sent(_EXT, _EXT_SENT_BOUND)
                await ClockCycles(cocotb.top.clk_i, gap)
            else:
                recs.append({})
                delay, pword = pulses[k - 1]
                tasks.append(cocotb.start_soon(self._pulse(delay, pword, recs[-1])))
            return None

        res = await self._run(L.ops, on_sync=on_sync)
        if tasks:
            await tasks[-1]
        await self.ext.wait_sent(_EXT, _EXT_SENT_BOUND)
        at = L.at
        # One record segment per sync: from its mark to the next one.
        end = self.ext.mark()
        record = self.ext.beats_since(marks[0], _EXT)
        cuts = [m.n[_EXT] - marks[0].n[_EXT] for m in [*marks, end]]
        segs = [record[a:b] for a, b in zip(cuts, cuts[1:])]
        drop_beats = [(b.data, b.strb) for b in segs[0]]
        pulse_beats = segs[1:]
        pre, post = self._status(res[at["pre"]].value), self._status(res[at["post"]].value)
        drop = self._status(res[at["drop"]].value)
        drop_irq = self._irq(res[at["drop_irq"]].value)
        irq = self._irq(res[at["irq"]].value)
        reads = [res[at[f"p{j}"]] for j in range(len(pulses))]
        acc = self._acc(res)
        taken = (
            res[at["cfg_pf"]].value == pl.cfg(pl.RESET_T, 1)
            and drop_beats == [(word, pl.STRB_ALL)]
            and pl.st(drop, "PREFETCHED") == 1
        )
        self.chk.ctrl(
            "SMP-STRM-CTRL-TAKEN",
            taken,
            cfg=_h(res[at["cfg_pf"]].value),
            beats=len(drop_beats),
            prefetched=pl.st(drop, "PREFETCHED"),
        )
        pulse_ok = (
            res[at["cfg_rd"]].value == pl.cfg(pl.RESET_T, 0)
            and len(recs) == len(pulse_beats) == len(pulses)
        ) and all(
            r.get("tready_before") == 0
            and r.get("tvalid_clks") is not None
            and [(b.data, b.strb, b.wait) for b in bs] == [(pw, pl.STRB_ALL, 0)]
            for r, bs, (_, pw) in zip(recs, pulse_beats, pulses)
        )
        self.chk.ctrl(
            "SMP-STRM-CTRL-PULSE",
            pulse_ok,
            cfg=_h(res[at["cfg_rd"]].value),
            delays=[k for k, _ in pulses],
            tready_before=[r.get("tready_before") for r in recs],
            tvalid_clks=[r.get("tvalid_clks") for r in recs],
            beats=[len(bs) for bs in pulse_beats],
            wait=[bs[0].wait if bs else -1 for bs in pulse_beats],
        )
        self.chk.ok(
            "SMP-STRM-CTRL",
            taken
            and pulse_ok
            and pl.st(drop, "STREAM_ERR") == 0
            and pl.st(drop, "COUNT_BAD") == pl.st(pre, "COUNT_BAD")
            and not drop_irq & pl.IRQ_DRBG_ERR
            and pl.st(post, "STREAM_ERR") == 0
            and pl.st(post, "COUNT_BAD") == pl.st(pre, "COUNT_BAD")
            and not irq & pl.IRQ_DRBG_ERR
            and not acc,
            drop_gap=gap,
            stream_err=[
                pl.st(pre, "STREAM_ERR"),
                pl.st(drop, "STREAM_ERR"),
                pl.st(post, "STREAM_ERR"),
            ],
            count_bad=[pl.st(pre, "COUNT_BAD"), pl.st(drop, "COUNT_BAD"), pl.st(post, "COUNT_BAD")],
            drbg_err=[int(bool(drop_irq & pl.IRQ_DRBG_ERR)), int(bool(irq & pl.IRQ_DRBG_ERR))],
            pulses=len(pulses),
            bad_responses=",".join(acc) or "none",
        )
        self.chk.info(
            "SMP-STRM-CTRL-READS",
            drop_read=f"slv={res[at['drop_data']].slv},data={_h(res[at['drop_data']].value)}",
            drop_word=_h(word),
            pulse_slv=[r.slv for r in reads],
            pulse_data=[_h(r.value) for r in reads],
            pulse_words=[_h(w) for _, w in pulses],
        )

    async def _pulse(self, delay: int, word: int, rec: dict) -> None:
        """Wait (bounded) for the TREADY rise of the next DATA read, queue one full
        beat ``delay`` clocks after it, and record the clocks until TVALID shows.

        ``send`` only queues the beat; the driver puts it on the pins after the
        next rising edge, so queueing in the read-only phase writes no signal.
        """
        dut = cocotb.top
        for n in range(_DIP_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            ready = self.rd_known(dut.km_entropy_tready_o)
            if n == 0:
                rec["tready_before"] = ready
            if ready:
                break
        else:
            await RisingEdge(dut.clk_i)
            return
        for _ in range(delay):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
        self.ext.send(_EXT, [word])
        for c in range(1, _PULSE_TVALID_BOUND + 1):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd_known(dut.km_entropy_tvalid_o):
                rec["tvalid_clks"] = c
                break
        await RisingEdge(dut.clk_i)

    async def _leg_to_asm(self) -> None:
        """PREFETCH 0: one partial beat is queued before a DATA read, then no beat."""
        t = self.ext_plan.to_asm_t
        beat = self.ext_plan.to_asm_beat
        L = _Ops()
        L.add(None, kp.wr(pl.A_CFG, pl.cfg(t, 0)))
        L.add("cfg", kp.rd(pl.A_CFG))
        L.add(None, *_clear_ops())
        L.add("pre", kp.rd(pl.A_STATUS))
        L.add("irq_pre", kp.rd(pl.A_IRQ_STATUS))
        L.add(None, kp.sync())
        L.add("data", kp.rd(pl.A_DATA))
        L.add("post", kp.rd(pl.A_STATUS))
        L.add("irq", kp.rd(pl.A_IRQ_STATUS))
        L.add(None, *_clear_ops(), kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 0)))
        span: dict = {}

        async def on_sync(_k: int) -> None:
            span["mark"] = self.ext.mark()
            span["c0"] = self.mon.cycle
            self.ext.send(_EXT, [beat[0]], beat[1])
            return None

        res = await self._run(L.ops, on_sync=on_sync)
        await self.ext.wait_sent(_EXT, _EXT_SENT_BOUND)
        hs_taps = self._hs_between(span["c0"], self.mon.cycle)
        at = L.at
        got = self._ext_beats(span["mark"])
        pre, post = self._status(res[at["pre"]].value), self._status(res[at["post"]].value)
        irq_pre, irq = self._irq(res[at["irq_pre"]].value), self._irq(res[at["irq"]].value)
        d = res[at["data"]]
        bad_want = min(pl.st(pre, "COUNT_BAD") + 1, pl.COUNT_BAD_MAX)
        acc = self._acc(res, {at["data"]})
        self.chk.ok(
            "SMP-TO-ASM",
            res[at["cfg"]].value == pl.cfg(t, 0)
            and got == [beat]
            and hs_taps == 1
            and pl.st(pre, "TIMEOUT_ERR") == 0
            and not irq_pre & pl.IRQ_DRBG_ERR
            and d.slv == 1
            and d.dec == 0
            and d.value == 0
            and pl.st(post, "TIMEOUT_ERR") == 1
            and pl.st(post, "STREAM_ERR") == 0
            and pl.st(post, "COUNT_BAD") == bad_want
            and irq & pl.IRQ_DRBG_ERR
            and not acc,
            t=t,
            strb=f"0x{beat[1]:x}",
            idle_strb=f"0x{self.ext.idle_strb:x}",
            beats=len(got),
            handshakes_taps=hs_taps,
            slv=d.slv,
            dec=d.dec,
            data=_h(d.value),
            timeout_err=[pl.st(pre, "TIMEOUT_ERR"), pl.st(post, "TIMEOUT_ERR")],
            stream_err=pl.st(post, "STREAM_ERR"),
            count_bad=[pl.st(pre, "COUNT_BAD"), pl.st(post, "COUNT_BAD")],
            count_bad_want=bad_want,
            drbg_err=[int(bool(irq_pre & pl.IRQ_DRBG_ERR)), int(bool(irq & pl.IRQ_DRBG_ERR))],
            bad_responses=",".join(acc) or "none",
        )

    async def _leg_pre_held_wd(self) -> None:
        """PREFETCH 1: a beat fills the prefetched word, the next beat waits with
        TREADY 0, and the source withdraws it."""
        dut = cocotb.top
        w_held, w_wd = self.ext_plan.held_wd
        L = _Ops()
        L.add(None, kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 1)))
        L.add("cfg", kp.rd(pl.A_CFG))
        L.add(None, *_clear_ops())
        L.add("pre", kp.rd(pl.A_STATUS))
        L.add("irq_pre", kp.rd(pl.A_IRQ_STATUS))
        L.add(None, kp.sync())
        L.add("post", kp.rd(pl.A_STATUS))
        L.add("pdata", kp.rd(pl.A_PDATA))
        L.add("irq", kp.rd(pl.A_IRQ_STATUS))
        # STREAM_ERR and IRQ_STATUS.DRBG_ERR stay set into the assembly-reset
        # leg, which requires the KM reset to clear them.
        L.add(None, kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 0)))
        span: dict = {}

        async def on_sync(_k: int) -> None:
            span["mark"] = self.ext.mark()
            self.ext.send(_EXT, [w_held])
            await self._wait_ext_beats(span["mark"], 1)
            self.ext.send(_EXT, [w_wd])
            await ClockCycles(dut.clk_i, _HELD_WD_CLKS)
            await ReadOnly()
            span["offer"] = (
                self.rd_known(dut.km_entropy_tvalid_o),
                self.rd_known(dut.km_entropy_tready_o),
            )
            await RisingEdge(dut.clk_i)
            span["dropped"] = await self.ext.source_reset(_EXT)
            return None

        res = await self._run(L.ops, on_sync=on_sync)
        at = L.at
        got = self._ext_beats(span["mark"])
        pre, post = self._status(res[at["pre"]].value), self._status(res[at["post"]].value)
        irq_pre, irq = self._irq(res[at["irq_pre"]].value), self._irq(res[at["irq"]].value)
        offer_held = span["offer"] == (1, 0)
        self.chk.ctrl(
            "SMP-PRE-HELD-WD-OFFER",
            offer_held,
            tvalid=span["offer"][0],
            tready=span["offer"][1],
        )
        bad_want = min(pl.st(pre, "COUNT_BAD") + 1, pl.COUNT_BAD_MAX)
        acc = self._acc(res)
        self.chk.ok(
            "SMP-PRE-HELD-WD",
            res[at["cfg"]].value == pl.cfg(pl.RESET_T, 1)
            and offer_held
            and got == [(w_held, pl.STRB_ALL)]
            and span["dropped"] == 1
            and pl.st(pre, "STREAM_ERR") == 0
            and not irq_pre & pl.IRQ_DRBG_ERR
            and pl.st(post, "STREAM_ERR") == 1
            and pl.st(post, "TIMEOUT_ERR") == 0
            and pl.st(post, "COUNT_BAD") == bad_want
            and pl.st(post, "COUNT_GOOD") == pl.st(pre, "COUNT_GOOD")
            and irq & pl.IRQ_DRBG_ERR
            and not acc,
            beats=len(got),
            dropped=span["dropped"],
            stream_err=[pl.st(pre, "STREAM_ERR"), pl.st(post, "STREAM_ERR")],
            timeout_err=pl.st(post, "TIMEOUT_ERR"),
            count_bad=[pl.st(pre, "COUNT_BAD"), pl.st(post, "COUNT_BAD")],
            count_bad_want=bad_want,
            count_good=[pl.st(pre, "COUNT_GOOD"), pl.st(post, "COUNT_GOOD")],
            drbg_err=[int(bool(irq_pre & pl.IRQ_DRBG_ERR)), int(bool(irq & pl.IRQ_DRBG_ERR))],
            bad_responses=",".join(acc) or "none",
        )
        self.chk.info(
            "SMP-PRE-HELD-WD-WORD",
            prefetched=pl.st(post, "PREFETCHED"),
            prefetch_data=_h(res[at["pdata"]].value),
            held_word=_h(w_held),
        )

    async def _leg_asm_rst(self) -> None:
        """PREFETCH 0, timeout off: a DATA read takes a partial beat, then TSTRB
        0x0 beats; the KM warm reset reaches the sampler while the beats flow."""
        dut = cocotb.top
        beat = self.ext_plan.asm_rst_beat
        word = self.ext_plan.asm_rst_word
        L = _Ops()
        # A DATA read with no beat offered times out and sets TIMEOUT_ERR, which
        # the KM reset must then clear.
        L.add(None, kp.wr(pl.A_CFG, pl.cfg(pl.PREFETCH_T, 0)))
        L.add("to", kp.rd(pl.A_DATA))
        L.add(None, kp.wr(pl.A_CFG, pl.cfg(0, 0)))
        L.add("cfg", kp.rd(pl.A_CFG))
        L.add("pre", kp.rd(pl.A_STATUS))
        L.add("irq_pre", kp.rd(pl.A_IRQ_STATUS))
        L.add(None, kp.sync())
        L.add("data", kp.rd(pl.A_DATA))
        self._gate(False)
        await self.poke.prepare_reset()
        # The inbound FIFO keeps its words across a KM reset and the POKE boot
        # does not flush it, so a leftover word would read as a list header.
        await self.poke.mbox.flush()
        h = await self.poke.post(L.ops)
        await self.poke.wait(h, (kp.ST_SYNC,))
        mark = self.ext.mark()
        self.ext.send(_EXT, [beat[0]], beat[1])
        self.ext.send(_EXT, [0] * _ASM_RST_ZERO_BEATS, 0)
        await self.poke.reply_sync(h)
        await self._wait_ext_beats(mark, 2, _DATA_READ_BOUND)
        pre_res = self.poke.results(h, allow_unknown=True, partial=True)
        if any(not r.known for r in pre_res):
            raise AssertionError("POKE result with an unknown bit before the KM reset")
        pre_cfg = pre_res[L.at["cfg"]].value
        pre_to = pre_res[L.at["to"]]
        pre = self._status(pre_res[L.at["pre"]].value)
        irq_pre = self._irq(pre_res[L.at["irq_pre"]].value)
        park = cocotb.start_soon(self.swrst.park("km"))
        smp: list[tuple[int, int, int]] = []
        cut = None
        for _ in range(_ASM_RST_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            smp.append(
                (
                    self.rd(dut.km_gated_rst_n_probe_o),
                    self.rd_known(dut.km_entropy_tvalid_o),
                    self.rd_known(dut.km_entropy_tready_o),
                )
            )
            if len(smp) > 1 and smp[-1][0] == 0 and smp[-1][2] == 0:
                cut = len(smp) - 1
                break
        if cut is None:
            raise AssertionError(
                f"the sampler TREADY did not fall within {_ASM_RST_BOUND} clocks of the "
                "KM park write"
            )
        await park
        await RisingEdge(dut.clk_i)
        dropped = await self.ext.source_reset(_EXT)
        await ReadOnly()
        held_at_drop = self.rd(dut.km_gated_rst_n_probe_o) == 0
        await RisingEdge(dut.clk_i)
        await self.swrst.release("km")
        await self.poke.wait_boot()
        self._gate(True)
        live = smp[cut - 1][1:] == (1, 1) and held_at_drop
        self.chk.ctrl(
            "SMP-ASM-RST-LIVE",
            live,
            clocks_to_cut=cut,
            before_cut=f"tvalid={smp[cut - 1][1]},tready={smp[cut - 1][2]}",
            km_held_at_drop=int(held_at_drop),
            dropped=dropped,
        )
        self.chk.ctrl(
            "SMP-ASM-RST-PRE",
            pre_cfg == pl.cfg(0, 0)
            and pre_cfg != pl.CFG_RESET
            and pre_to.slv == 1
            and pl.st(pre, "TIMEOUT_ERR") == 1
            and pl.st(pre, "STREAM_ERR") == 1
            and pl.st(pre, "COUNT_GOOD") != 0
            and pl.st(pre, "COUNT_BAD") != 0
            and irq_pre & pl.IRQ_DRBG_ERR,
            cfg=_h(pre_cfg),
            timeout_read_slv=pre_to.slv,
            timeout_err=pl.st(pre, "TIMEOUT_ERR"),
            count_good=pl.st(pre, "COUNT_GOOD"),
            count_bad=pl.st(pre, "COUNT_BAD"),
            stream_err=pl.st(pre, "STREAM_ERR"),
            prefetched=pl.st(pre, "PREFETCHED"),
            drbg_err=int(bool(irq_pre & pl.IRQ_DRBG_ERR)),
        )
        L2 = _Ops()
        L2.add("cfg", kp.rd(pl.A_CFG))
        L2.add("rst", kp.rd(pl.A_STATUS))
        L2.add("irq_rst", kp.rd(pl.A_IRQ_STATUS))
        L2.add(None, kp.sync())
        L2.add("data", kp.rd(pl.A_DATA))
        L2.add("post", kp.rd(pl.A_STATUS))
        L2.add("irq", kp.rd(pl.A_IRQ_STATUS))
        L2.add(None, *_clear_ops())
        span: dict = {}

        async def on_sync(_k: int) -> None:
            span["mark"] = self.ext.mark()
            self.ext.send(_EXT, [word])
            return None

        res = await self._run(L2.ops, on_sync=on_sync)
        await self.ext.wait_sent(_EXT, _EXT_SENT_BOUND)
        at = L2.at
        got = self._ext_beats(span["mark"])
        rst, post = self._status(res[at["rst"]].value), self._status(res[at["post"]].value)
        irq_rst, irq = self._irq(res[at["irq_rst"]].value), self._irq(res[at["irq"]].value)
        d = res[at["data"]]
        want = word
        acc = self._acc(res)
        pf_cfg, pf_rst = await self._prefetch_reset_point(word)
        rst_fields = ("COUNT_GOOD", "COUNT_BAD", "TIMEOUT_ERR", "STREAM_ERR", "PREFETCHED")
        self.chk.ok(
            "SMP-ASM-RST",
            live
            and res[at["cfg"]].value == pl.CFG_RESET
            and all(pl.st(rst, f) == 0 for f in rst_fields)
            and pf_cfg == pl.CFG_RESET
            and all(pl.st(pf_rst, f) == 0 for f in rst_fields)
            and not irq_rst & pl.IRQ_DRBG_ERR
            and got == [(word, pl.STRB_ALL)]
            and d.value == want
            and pl.st(post, "COUNT_GOOD") == 1
            and pl.st(post, "COUNT_BAD") == 0
            and pl.st(post, "STREAM_ERR") == 0
            and pl.st(post, "TIMEOUT_ERR") == 0
            and not irq & pl.IRQ_DRBG_ERR
            and not acc,
            partial_strb=f"0x{beat[1]:x}",
            cfg=_h(res[at["cfg"]].value),
            cfg_reset=_h(pl.CFG_RESET),
            status_after_reset={f: pl.st(rst, f) for f in rst_fields},
            prefetch_point_cfg=_h(pf_cfg),
            prefetch_point_after_reset={f: pl.st(pf_rst, f) for f in rst_fields},
            data=_h(d.value),
            want=_h(want),
            count_good=pl.st(post, "COUNT_GOOD"),
            count_bad=pl.st(post, "COUNT_BAD"),
            stream_err=pl.st(post, "STREAM_ERR"),
            timeout_err=pl.st(post, "TIMEOUT_ERR"),
            drbg_err=[int(bool(irq_rst & pl.IRQ_DRBG_ERR)), int(bool(irq & pl.IRQ_DRBG_ERR))],
            bad_responses=",".join(acc) or "none",
        )

    async def _prefetch_reset_point(self, word: int) -> tuple[int, int]:
        """PREFETCH 1 with one prefetched word held and COUNT_GOOD non-zero; the KM
        is parked in software reset and released. Returns CFG and STATUS read
        after the release (architecture.adoc:875-876)."""
        L = _Ops()
        L.add(None, kp.wr(pl.A_CFG, pl.cfg(0, 1)))
        L.add(None, kp.sync())
        L.add("cfg", kp.rd(pl.A_CFG))
        L.add("pre", kp.rd(pl.A_STATUS))
        L.add("pdata", kp.rd(pl.A_PDATA))
        span: dict = {}

        async def on_sync(_k: int) -> None:
            span["mark"] = self.ext.mark()
            self.ext.send(_EXT, [word])
            await self._wait_ext_beats(span["mark"], 1)
            return None

        res = await self._run(L.ops, on_sync=on_sync)
        got = self._ext_beats(span["mark"])
        pre = self._status(res[L.at["pre"]].value)
        pre_cfg = res[L.at["cfg"]].value
        pdata = res[L.at["pdata"]].value
        acc = self._acc(res)
        self.chk.ctrl(
            "SMP-ASM-RST-PF-PRE",
            pre_cfg == pl.cfg(0, 1)
            and pre_cfg != pl.CFG_RESET
            and got == [(word, pl.STRB_ALL)]
            and pl.st(pre, "PREFETCHED") == 1
            and pdata == word
            and pl.st(pre, "COUNT_GOOD") != 0
            and not acc,
            cfg=_h(pre_cfg),
            beats=len(got),
            prefetched=pl.st(pre, "PREFETCHED"),
            prefetch_data=_h(pdata),
            word=_h(word),
            count_good=pl.st(pre, "COUNT_GOOD"),
            bad_responses=",".join(acc) or "none",
        )
        self._gate(False)
        await self.poke.prepare_reset()
        await self.poke.mbox.flush()
        await self.swrst.park("km")
        await self.swrst.release("km")
        await self.poke.wait_boot()
        self._gate(True)
        L2 = _Ops()
        L2.add("cfg", kp.rd(pl.A_CFG))
        L2.add("rst", kp.rd(pl.A_STATUS))
        res = await self._run(L2.ops)
        return res[L2.at["cfg"]].value, self._status(res[L2.at["rst"]].value)

    # Step 6a: the withdrawal of a partial prefetch word (stalled stream), then
    # the first live beats with a DATA read waiting.
    async def _step_withdraw_and_active(self) -> None:
        ops: list[kp.PokeOp] = []
        at: dict[str, int] = {}

        def add(name: str | None, *new: kp.PokeOp) -> None:
            if name is not None:
                at[name] = len(ops)
            ops.extend(new)

        # Control leg: the partial beat and then no withdrawal.
        add(None, kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 1)), *_clear_ops())
        add("tw_before", kp.rd(pl.A_STATUS))
        add(None, kp.sync())
        add("tw_after", kp.rd(pl.A_STATUS))
        add("tw_irq", kp.rd(pl.A_IRQ_STATUS))
        # Prefetch off and on: the partial word of the control leg is cleared.
        add(None, kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 0)), kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 1)))
        add(None, *_clear_ops())
        # Withdrawal leg: the partial beat, then the DATA read whose start gives
        # the TREADY-low clock of the withdrawal.
        add("wd_pre", kp.rd(pl.A_STATUS))
        add("wd_pre_irq", kp.rd(pl.A_IRQ_STATUS))
        add(None, kp.sync())
        add("wd_partial", kp.rd(pl.A_STATUS))
        add("wd_read", kp.rd(pl.A_DATA))
        add(None, kp.sync())
        add("wd_post", kp.rd(pl.A_STATUS))
        add("wd_irq", kp.rd(pl.A_IRQ_STATUS))
        add(None, *_clear_ops())
        # Active-read leg: timeout off, the entropy initialization starts while
        # the read waits.
        add(None, kp.wr(pl.A_CFG, pl.cfg(0, 1)))
        add("ar_cfg", kp.rd(pl.A_CFG))
        add("ar_before", kp.rd(pl.A_STATUS))
        add(None, kp.sync())
        add("ar_read", kp.rd(pl.A_DATA))
        add("ar_after", kp.rd(pl.A_STATUS))
        add(
            "next_poll",
            kp.poll(pl.A_STATUS, pl.ST_PREFETCHED, pl.ST_PREFETCHED, _PREFETCH_POLL_LOADS),
        )
        add("next_pdata", kp.rd(pl.A_PDATA))
        add("next_read", kp.rd(pl.A_DATA))
        add(None, kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 0)), *_clear_ops())

        hook: dict[str, object] = {}
        rel: dict = {}
        tasks: list = []
        await RisingEdge(cocotb.top.clk_i)
        set_km_pwd_pass(False, self.logger)

        async def on_sync(k: int) -> None:
            if k == 0:
                self._pat(1, self.pat_word)
                hook["twin_beat"] = await self._pat_wait_beat()
                hook["twin_fired"] = self.rd(cocotb.top.km_strm_pat_fired_o)
                hook["twin_drop"] = await self._pat_drop()
            elif k == 1:
                self._pat(1, self.pat_word)
                hook["beat"] = await self._pat_wait_beat()
            elif k == 2:
                hook["fired"] = self.rd(cocotb.top.km_strm_pat_fired_o)
                hook["drop"] = await self._pat_drop()
            else:
                tasks.append(cocotb.start_soon(self._active_release(rel)))
            return None

        res = await self._run(ops, on_sync=on_sync, timeout_cycles=_ACTIVE_LIST_CYCLES)
        if not tasks:
            raise AssertionError("the active-read sync did not run")
        await tasks[0]

        def stv(name: str) -> int:
            return self._status(res[at[name]].value)

        acc = self._acc(res, skip={at["wd_read"]})
        beats = rel.get("beats", [])
        b1 = beats[0] if beats else None
        b2 = beats[1] if len(beats) > 1 else None
        partial_word = (
            ((b2 << 8) | (self.pat_word & 0xFF)) & pl.WORD_MASK if b2 is not None else None
        )

        # Control: the partial beat alone is a completed handshake, not a withdrawal.
        tw0, tw1 = stv("tw_before"), stv("tw_after")
        pp = self.pre_partial
        self.chk.ok(
            "SMP-PRE-PARTIAL",
            pp["ok"] and pl.st(tw1, "PREFETCHED") == 0,
            single_beat_prefetched=pl.st(tw1, "PREFETCHED"),
            **pp["fields"],
        )
        tw_irq = self._irq(res[at["tw_irq"]].value)
        twin_ok = (
            hook.get("twin_beat") == 1
            and hook.get("twin_fired") == 0
            and self._pat_dropped(hook["twin_drop"])
            and pl.st(tw0, "STREAM_ERR") == 0
            and pl.st(tw1, "STREAM_ERR") == 0
            and pl.st(tw1, "COUNT_BAD") == pl.st(tw0, "COUNT_BAD")
            and not tw_irq & pl.IRQ_DRBG_ERR
        )
        self.controls["pre_withdraw_twin"] = bool(twin_ok)
        self.chk.ctrl(
            "SMP-PRE-WITHDRAW-TWIN",
            twin_ok,
            pattern_beat=hook.get("twin_beat", 0),
            pattern_fired=hook.get("twin_fired"),
            stream_err=pl.st(tw1, "STREAM_ERR"),
            count_bad=[pl.st(tw0, "COUNT_BAD"), pl.st(tw1, "COUNT_BAD")],
            drbg_err=int(bool(tw_irq & pl.IRQ_DRBG_ERR)),
            **hook["twin_drop"],
        )

        # The read that gave the withdrawal its TREADY-low clock: logged only.
        ra = res[at["wd_read"]]
        st_pre, st_part, st_post = stv("wd_pre"), stv("wd_partial"), stv("wd_post")
        wd_irq = self._irq(res[at["wd_irq"]].value)
        wd_pre_irq = self._irq(res[at["wd_pre_irq"]].value)
        self.chk.info(
            "SMP-PRE-WITHDRAW-READ",
            slv=ra.slv,
            dec=ra.dec,
            data=_h(ra.value),
            timeout_err=pl.st(st_post, "TIMEOUT_ERR"),
            count_bad_delta=pl.st(st_post, "COUNT_BAD") - pl.st(st_pre, "COUNT_BAD"),
            chk="CHK-SMP-PRE-WITHDRAW",
        )

        # Active read: setup controls.
        ar_cfg = res[at["ar_cfg"]].value
        st_b0, st_b1 = stv("ar_before"), stv("ar_after")
        setup_ok = (
            ar_cfg == pl.cfg(0, 1)
            and pl.st(st_b0, "PREFETCHED") == 0
            and pl.st(st_b0, "STREAM_ERR") == 0
            and pl.st(st_b0, "TIMEOUT_ERR") == 0
            and rel.get("tready_at_start") == 1
            and "read_start_clk" in rel
        )
        self.controls["pre_active_setup"] = bool(setup_ok)
        self.chk.ctrl(
            "SMP-PRE-ACTIVE-SETUP",
            setup_ok,
            cfg=_h(ar_cfg),
            cfg_want=_h(pl.cfg(0, 1)),
            status_before=_h(st_b0),
            tready_before_read=rel.get("tready_at_start"),
            read_start_clk=rel.get("read_start_clk", "none"),
        )
        self.chk.info("SMP-READ-DIP", dip_clks=rel.get("dip_clks", "none"))
        self.chk.ctrl(
            "SMP-PRE-DISCRIM",
            b1 is not None and b2 is not None and b1 != b2 and partial_word != b2,
            beats=[_h(b) for b in beats],
            partial_word=_h(partial_word) if partial_word is not None else "none",
        )

        rb, rc = res[at["ar_read"]], res[at["next_read"]]
        good_delta = pl.st(st_b1, "COUNT_GOOD") - pl.st(st_b0, "COUNT_GOOD")
        exp_b = b1
        self.chk.ok(
            "SMP-PRE-ACTIVE",
            b1 is not None
            and rb.slv == 0
            and rb.dec == 0
            and rb.value == exp_b
            and good_delta == 1
            and not acc,
            data=_h(rb.value),
            first_beat=_h(exp_b) if exp_b is not None else "none",
            slv=rb.slv,
            count_good_delta=good_delta,
            handshakes_seen=len(beats),
            bad_responses=",".join(acc) or "none",
        )

        poll = res[at["next_poll"]]
        prefetched_next = pl.st(poll.data[0], "PREFETCHED")
        pdata = res[at["next_pdata"]].value
        exp_c = b2
        bad_delta = pl.st(st_post, "COUNT_BAD") - pl.st(st_pre, "COUNT_BAD")
        bad_want = _withdraw_bad_want(st_pre, st_post)
        drop = hook.get("drop", {"beat_after_drop": -1, "fired_after_drop": -1, "sink_eq_live": 0})
        wd_passed = self.chk.ok(
            "SMP-PRE-WITHDRAW",
            hook.get("beat") == 1
            and hook.get("fired") == 1
            and self._pat_dropped(drop)
            and pl.st(st_pre, "STREAM_ERR") == 0
            and pl.st(st_pre, "PREFETCHED") == 0
            and pl.st(st_part, "PREFETCHED") == 0
            and pl.st(st_post, "STREAM_ERR") == 1
            and pl.st(st_pre, "TIMEOUT_ERR") == 0
            and bad_delta == bad_want
            and pl.st(st_post, "PREFETCHED") == 0
            and not wd_pre_irq & pl.IRQ_DRBG_ERR
            and wd_irq & pl.IRQ_DRBG_ERR
            and b2 is not None
            and rb.slv == 0
            and rb.value == b1
            and prefetched_next == 1
            and pdata == exp_c
            and rc.slv == 0
            and rc.value == exp_c
            and not acc,
            pattern_beat=hook.get("beat", 0),
            pattern_fired=hook.get("fired", 0),
            partial_prefetched=pl.st(st_part, "PREFETCHED"),
            stream_err=[pl.st(st_pre, "STREAM_ERR"), pl.st(st_post, "STREAM_ERR")],
            count_bad_delta=bad_delta,
            count_bad_delta_want=bad_want,
            timeout_err=[pl.st(st_pre, "TIMEOUT_ERR"), pl.st(st_post, "TIMEOUT_ERR")],
            prefetched_after=pl.st(st_post, "PREFETCHED"),
            drbg_err_pre=int(bool(wd_pre_irq & pl.IRQ_DRBG_ERR)),
            drbg_err=int(bool(wd_irq & pl.IRQ_DRBG_ERR)),
            next_read=_h(rb.value),
            next_prefetched=prefetched_next,
            next_pdata=_h(pdata),
            next_prefetch_read=_h(rc.value),
            live_beats=[_h(b) for b in beats],
            want_prefetch_word=_h(exp_c) if exp_c is not None else "none",
            partial_word=_h(partial_word) if partial_word is not None else "none",
            bad_responses=",".join(acc) or "none",
            **drop,
        )
        if wd_passed:
            await RisingEdge(cocotb.top.clk_i)
            set_km_pwd_pass(True, self.logger)
            await ClockCycles(cocotb.top.clk_i, 2)
        await RisingEdge(cocotb.top.clk_i)
        set_km_pwd_pass(False, self.logger)

    # Step 7.
    async def _step_trng_reset(self) -> None:
        dut = cocotb.top
        self._gate(False)
        await self.poke.prepare_reset()
        # The inbound FIFO keeps its words across a KM reset and the POKE boot
        # does not flush it, so a leftover word would read as a list header.
        await self.poke.mbox.flush()
        self.swrst.value = _SW_ALL
        await self.swrst.park("km")
        if self.noise is None:
            self.noise = self.start_esrc_noise_driver()
        # The KM is held, so the TRNG reset of this initialization withdraws no
        # beat that the sampler sees.
        await self._entropy_init(reset_trng=True, what="first")
        sample = await self._wait_tvalid()
        if sample is None:
            raise AssertionError(f"the entropy chain offered no beat within {_TVALID_BOUND} clocks")
        await RisingEdge(dut.clk_i)
        tvalid_before, tready_before = sample
        self.trng_pre = (tvalid_before, tready_before)
        self.controls["trng_offer_held"] = tvalid_before == 1 and tready_before == 0
        self.chk.ctrl(
            "SMP-TRNG-OFFER",
            self.controls["trng_offer_held"],
            tvalid_before=tvalid_before,
            tready_before=tready_before,
        )
        await ReadOnly()
        rst_before = self.rd(dut.trng_gated_rst_n_probe_o)
        await RisingEdge(dut.clk_i)
        self.trng_watch = {"rst_clks": 0, "not_isolated": 0, "km_not_held": 0}
        self._trng_watch_stop = False
        watch = cocotb.start_soon(self._watch_trng_reset())
        self._gate(True)
        await self.swrst.park("trng")
        await self.swrst.release("trng")
        rst_after = 0
        for _ in range(_TRNG_RELEASE_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            rst_after = self.rd(dut.trng_gated_rst_n_probe_o)
            if rst_after and self.trng_watch["rst_clks"]:
                break
        await RisingEdge(dut.clk_i)
        self._trng_watch_stop = True
        await ClockCycles(dut.clk_i, 2)
        watch.kill()
        self._gate(False)
        self.trng_watch.update(rst_before=rst_before, rst_after=rst_after)
        self.logger.info("LOG trng reset probes %s", self.trng_watch)
        swrst = await self.swrst.read_back()
        self.logger.info("LOG trng reset pulse done sw_reset_n=%s", _h(swrst))
        await self._entropy_init(reset_trng=False, what="after_trng_reset")
        if await self._wait_tvalid() is None:
            raise AssertionError(
                f"the entropy chain offered no beat within {_TVALID_BOUND} clocks after the "
                "TRNG reset"
            )
        await RisingEdge(dut.clk_i)
        await self.swrst.release("km")
        await self.poke.wait_boot()
        self._gate(True)

    # Step 8.
    async def _step_first_read(self) -> None:
        ops = [
            *_clear_ops(),
            kp.rd(pl.A_CFG),
            kp.rd(pl.A_STATUS),
            kp.rd(pl.A_DATA),
            kp.rd(pl.A_STATUS),
            kp.rd(pl.A_IRQ_STATUS),
        ]
        res = await self._run(ops)
        st, irq = self._status(res[5].value), self._irq(res[6].value)
        acc = self._acc(res)
        self.first_read_stream_err = pl.st(st, "STREAM_ERR")
        tw = self.trng_watch
        self.chk.ok(
            "SMP-TRNG",
            self.controls["trng_offer_held"]
            and tw["rst_before"] == 1
            and tw["rst_clks"] >= 1
            and tw["not_isolated"] == 0
            and tw["km_not_held"] == 0
            and tw["rst_after"] == 1
            and res[4].slv == 0
            and pl.st(st, "STREAM_ERR") == 0
            and pl.st(st, "COUNT_BAD") == 0
            and not irq & pl.IRQ_DRBG_ERR
            and not acc,
            tvalid_before=self.trng_pre[0],
            tready_before=self.trng_pre[1],
            trng_rst_before=tw["rst_before"],
            trng_rst_clks=tw["rst_clks"],
            trng_rst_not_isolated=tw["not_isolated"],
            trng_rst_km_not_held=tw["km_not_held"],
            trng_rst_after=tw["rst_after"],
            first_read_ok=int(res[4].slv == 0 and res[4].dec == 0),
            stream_err=pl.st(st, "STREAM_ERR"),
            count_bad=pl.st(st, "COUNT_BAD"),
            drbg_err=int(bool(irq & pl.IRQ_DRBG_ERR)),
            cfg=_h(res[2].value),
            status_before=_h(self._status(res[3].value)),
            data=_h(res[4].value),
            bad_responses=",".join(acc) or "none",
        )

    # Step 9.
    async def _step_fed_twin(self) -> None:
        self.fed_hs: list[int] = []
        fed_ok = []
        for t in pl.FED_T:
            ops = [
                kp.wr(pl.A_CFG, pl.cfg(t, 0)),
                kp.rd(pl.A_CFG),
                kp.rd(pl.A_STATUS),
                kp.rd(pl.A_DATA),
                kp.sync(),
                kp.rd(pl.A_DATA),
                kp.sync(),
                kp.rd(pl.A_STATUS),
                kp.rd(pl.A_IRQ_STATUS),
            ]
            self.marks = []
            res = await self._run(ops, on_sync=self._mark)
            hs = self._hs_between(self.marks[0], self.marks[1])
            self.fed_hs.append(hs)
            before, st = self._status(res[2].value), self._status(res[7].value)
            irq = self._irq(res[8].value)
            dgood = pl.st(st, "COUNT_GOOD") - pl.st(before, "COUNT_GOOD")
            acc = self._acc(res)
            ok = (
                res[1].value == pl.cfg(t, 0)
                and res[3].slv == 0
                and res[5].slv == 0
                and dgood == 2
                and pl.st(st, "STREAM_ERR") == 0
                and pl.st(st, "TIMEOUT_ERR") == 0
                and pl.st(st, "COUNT_BAD") == 0
                and not irq & pl.IRQ_DRBG_ERR
                and not acc
            )
            fed_ok.append(ok)
            self.chk.ctrl(
                "SMP-FED-TWIN",
                ok,
                t=t,
                slv=[res[3].slv, res[5].slv],
                count_good_delta=dgood,
                drbg_ready=pl.st(st, "DRBG_READY"),
                stream_err=pl.st(st, "STREAM_ERR"),
                count_bad=pl.st(st, "COUNT_BAD"),
                drbg_err=int(bool(irq & pl.IRQ_DRBG_ERR)),
                data=[_h(res[3].value), _h(res[5].value)],
                handshakes=hs,
                bad_responses=",".join(acc) or "none",
            )
        self.controls["fed_twin"] = all(fed_ok)

    # Step 10.
    async def _step_good_clear(self) -> None:
        ops = [
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_STATUS, 0),
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_STATUS, pl.CLR_GOOD_LOW),
            kp.rd(pl.A_STATUS),
        ]
        res = await self._run(ops)
        g = [pl.st(self._status(res[i].value), "COUNT_GOOD") for i in (0, 2, 4)]
        self.good_low = {"before": g[0], "zero_write": g[1], "clear": g[2], "acc": self._acc(res)}
        self.chk.ctrl("SMP-CNT-GOOD-NONZERO", 0 < g[0] < pl.COUNT_GOOD_MAX, good_low_before=g[0])

    # Step 11.
    async def _step_live_prefetch(self) -> None:
        ops = [
            kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 1)),
            kp.poll(pl.A_STATUS, pl.ST_PREFETCHED, pl.ST_PREFETCHED, _PREFETCH_POLL_LOADS),
            kp.rdblk(pl.A_PDATA, pl.PDATA_READS, stride=0),
            kp.wr(pl.A_PDATA, _PDATA_WR_WORD),
            kp.wr(pl.A_DATA, _DATA_WR_WORD),
            kp.rd(pl.A_PDATA),
            kp.rd(pl.A_STATUS),
            kp.sync(),
            kp.rd(pl.A_STATUS),
            kp.sync(),
            kp.rd(pl.A_DATA),
            kp.rd(pl.A_STATUS),
            kp.poll(pl.A_STATUS, pl.ST_PREFETCHED, pl.ST_PREFETCHED, _PREFETCH_POLL_LOADS),
            kp.sync(),
            kp.rd(pl.A_PDATA),
            kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 0)),
            kp.rd(pl.A_STATUS),
            kp.rd(pl.A_PDATA),
        ]
        self.marks = []
        tvalid_seen: list[int] = []

        async def on_sync(k: int) -> None:
            if k == 0:
                tvalid_seen.append(0 if await self._wait_tvalid() is None else 1)
                await RisingEdge(cocotb.top.clk_i)
            else:
                self.marks.append(self.mon.cycle)
            return None

        res = await self._run(ops, on_sync=on_sync)
        # Ops 3 to 6 are the held-word write refusals; the PREFETCH legs follow.
        wr_res, res = res[3:7], res[:3] + res[7:]
        held_wr_acc = self._acc(wr_res, {wr_res[0].index, wr_res[1].index})
        st_wr = self._status(wr_res[3].value)
        held = res[2].data[0]
        self.chk.ok(
            "SMP-WR",
            wr_res[0].slv == 1
            and wr_res[1].slv == 1
            and wr_res[2].value == held
            and pl.st(st_wr, "PREFETCHED") == 1
            and not held_wr_acc,
            point="held_word",
            pdata_wr_slv=wr_res[0].slv,
            data_wr_slv=wr_res[1].slv,
            pdata=[_h(held), _h(wr_res[2].value)],
            prefetched_after=pl.st(st_wr, "PREFETCHED"),
            bad_responses=",".join(held_wr_acc) or "none",
        )
        prefetched = pl.st(res[1].data[0], "PREFETCHED")
        pd = [res[2].data[i] for i in range(pl.PDATA_READS)]
        pd_flags = res[2].flags
        pd_acc = [f"pdata{i}" for i, f in enumerate(pd_flags) if f.slv or f.dec or not f.clean]
        st_held = self._status(res[4].value)
        st_after = self._status(res[7].value)
        refill = pl.st(res[8].data[0], "PREFETCHED")
        hs = self._hs_between(self.marks[0], self.marks[1])
        st_off = self._status(res[12].value)
        acc = self._acc(res) + pd_acc
        good_delta = pl.st(st_after, "COUNT_GOOD") - pl.st(st_held, "COUNT_GOOD")
        held_ready = int(bool(tvalid_seen and tvalid_seen[0]) and pl.st(st_held, "DRBG_READY") == 1)
        self.controls["held_drbg_ready"] = bool(held_ready)
        self.chk.ctrl(
            "SMP-PRE-HELD-READY",
            held_ready,
            tvalid_seen=tvalid_seen[0] if tvalid_seen else 0,
            drbg_ready=pl.st(st_held, "DRBG_READY"),
        )
        fed_ok = all(h >= 1 for h in self.fed_hs)
        self.controls["fed_handshakes"] = fed_ok
        self.chk.ctrl("SMP-PRE-FED-HANDSHAKE", fed_ok, fed_handshakes=self.fed_hs)
        ps = self.pre_stalled
        next_differs = int(res[10].value != res[6].value)
        self.chk.info("SMP-NEXT-HELD", next_held_differs=next_differs)
        self.chk.ok(
            "SMP-PRE",
            ps["ok"]
            and not ps["acc"]
            and prefetched == 1
            and pd[0] == pd[1] == pd[2]
            and pl.st(st_held, "PREFETCHED") == 1
            and res[6].slv == 0
            and res[6].value == pd[0]
            and good_delta == 0
            and hs >= 1
            and refill == 1
            and pl.st(st_off, "PREFETCHED") == 0
            and res[13].value == 0
            and not acc,
            control_active_timeout_err=int(self.controls["pre_active_timeout"]),
            stalled_window_clks=ps["window"],
            stalled_window_span=ps["span"],
            stalled_tready_cover=ps["tready_cover"],
            stalled_xz_cycles=ps["xz"],
            stalled_prefetched=ps["prefetched"],
            stalled_timeout_err=ps["timeout_err"],
            stalled_bad=[ps["bad_before"], ps["bad_after"]],
            prefetched=prefetched,
            pdata_reads=pl.PDATA_READS,
            pdata_stable=int(pd[0] == pd[1] == pd[2]),
            data_eq_held=int(res[6].value == pd[0]),
            good_delta=good_delta,
            refill_handshakes=hs,
            refill_prefetched=refill,
            next_held_differs=next_differs,
            disable_prefetched=pl.st(st_off, "PREFETCHED"),
            disable_pdata=_h(res[13].value),
            fed_handshakes=self.fed_hs,
            held_drbg_ready=held_ready,
            bad_responses=",".join(ps["acc"] + acc) or "none",
        )
        self.controls["pdata_live"] = pl.st(st_held, "PREFETCHED") == 1 and res[6].value == pd[0]

    # Step 12 and the CHK-SMP-CNT grade.
    async def _step_counters(self) -> None:
        bd = self.bad
        gl = self.good_low
        bad_ok = (
            bd["clear_low"] == 0
            and bd["start"] == 0
            and bd["sat"] == pl.COUNT_BAD_MAX
            and bd["extra"] == pl.COUNT_BAD_MAX
            and bd["zero_write"] == pl.COUNT_BAD_MAX
            and bd["clear_full"] == 0
            and not bd["acc"]
        )
        good_low_ok = gl["zero_write"] == gl["before"] and gl["clear"] == 0 and not gl["acc"]
        self.chk.ok(
            "SMP-CNT",
            bad_ok and good_low_ok,
            bad_sat=f"0x{bd['sat']:x}",
            bad_after_extra=f"0x{bd['extra']:x}",
            zero_write="kept"
            if bd["zero_write"] == pl.COUNT_BAD_MAX and gl["zero_write"] == gl["before"]
            else "changed",
            nonzero_write_clear=max(bd["clear_full"], gl["clear"], bd["clear_low"]),
            bad_clear_low=bd["clear_low"],
            bad_low_before=bd["low_before"],
            good_low_before=gl["before"],
            good_low_zero_write=gl["zero_write"],
            loop_reads=pl.BAD_LOOP_READS,
            loop_slverr=f"{bd['loop_slverr']}/{pl.BAD_LOOP_READS}",
            bad_responses=",".join(bd["acc"] + gl["acc"]) or "none",
        )

    async def _step_good_saturation(self) -> None:
        """The ``+sep_smp_sat=1`` leaf: COUNT_GOOD saturation on the live stream."""
        ops = [
            kp.wr(pl.A_CFG, pl.cfg(0, 0)),
            kp.wr(pl.A_STATUS, pl.CLR_GOOD_LOW),
            kp.rd(pl.A_STATUS),
            kp.rdloop(pl.A_DATA, pl.GOOD_LOOP_READS, stride=0),
            kp.rd(pl.A_STATUS),
            *[kp.rd(pl.A_DATA) for _ in range(pl.EXTRA_READS)],
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_STATUS, 0),
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_STATUS, pl.CLR_GOOD_FULL),
            kp.rd(pl.A_STATUS),
            kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T, 0)),
        ]
        res = await self._run(ops, timeout_cycles=_GOOD_LOOP_CYCLES)
        ne = pl.EXTRA_READS
        g = [
            pl.st(self._status(res[i].value), "COUNT_GOOD") for i in (2, 4, 5 + ne, 7 + ne, 9 + ne)
        ]
        extra_ok = sum(1 for r in res[5 : 5 + ne] if r.flags_known and (r.slv, r.dec) == (0, 0))
        acc = self._acc(res)
        self.chk.info(
            "SMP-LOOP",
            side="good",
            reads=pl.GOOD_LOOP_READS,
            nonzero_loads=res[3].data[0],
            or_loads=_h(res[3].data[1]),
            loop_slv=res[3].slv,
        )
        self.chk.ctrl("SMP-CNT-SAT-NONZERO", g[2] != 0, good_before_clear=_h(g[2]))
        self.chk.ok(
            "SMP-CNT-SAT",
            g[0] == 0
            and g[1] == pl.COUNT_GOOD_MAX
            and g[2] == pl.COUNT_GOOD_MAX
            and extra_ok == pl.EXTRA_READS
            and g[3] == pl.COUNT_GOOD_MAX
            and g[4] == 0
            and not acc,
            good_start=g[0],
            good_sat=_h(g[1]),
            good_after_extra=_h(g[2]),
            good_extra_reads_ok=f"{extra_ok}/{pl.EXTRA_READS}",
            zero_write=_h(g[3]),
            nonzero_write_clear=g[4],
            loop_reads=pl.GOOD_LOOP_READS,
            bad_responses=",".join(acc) or "none",
        )

    async def _sat_only(self) -> None:
        """Bring up the entropy chain with the KM running, then the saturation leg."""
        self.noise = self.start_esrc_noise_driver()
        await self._entropy_init(reset_trng=False, what="sat")
        if await self._wait_tvalid() is None:
            raise AssertionError(f"the entropy chain offered no beat within {_TVALID_BOUND} clocks")
        await self._step_good_saturation()
        self._gate(False)
        self.mon.stop()

    # Step 15.
    async def _step_stream_errors(self) -> None:
        cases = [("a", None), *pl.STRM_CASES]
        graded = 0
        for case, t in cases:
            idle = t is None
            await RisingEdge(cocotb.top.clk_i)
            set_km_strm_pass(False, self.logger)
            head = [kp.wr(pl.A_CFG, pl.cfg(pl.RESET_T if idle else t, 0))]
            head += [] if idle else [kp.rd(pl.A_CFG)]
            pre = [*_clear_ops(), kp.rd(pl.A_STATUS), kp.rd(pl.A_IRQ_STATUS)]
            body = [kp.sync()] if idle else [kp.sync(), kp.rd(pl.A_DATA), kp.sync()]
            tail = [
                kp.rd(pl.A_STATUS),
                kp.rd(pl.A_IRQ_STATUS),
                kp.wr(pl.A_STATUS, 0),
                kp.rd(pl.A_STATUS),
                kp.wr(pl.A_STATUS, pl.ST_STREAM_ERR),
                kp.rd(pl.A_STATUS),
                kp.wr(pl.A_STATUS, pl.ST_TIMEOUT_ERR),
                kp.wr(pl.A_IRQ_STATUS, pl.IRQ_DRBG_ERR | pl.IRQ_SLVERR),
            ]
            ops = head + pre + body + tail
            i_pre = len(head) + 2
            i_data = None if idle else len(head) + len(pre) + 1
            i_post = len(head) + len(pre) + len(body)
            hook: dict[str, int] = {}

            async def on_sync(k: int, idle=idle, hook=hook) -> None:
                if idle:
                    hook["fired"], hook["tready"] = await self._strm_idle_pulse()
                elif k == 0:
                    hook["tready_first"] = self.rd(
                        cocotb.top.km_entropy_tready_o, allow_unknown=True
                    )
                    self._strm(1, 1)
                else:
                    dut = cocotb.top
                    hook["fired"] = self.rd(dut.km_strm_wd_fired_o)
                    hook["tready"] = self.rd(dut.km_strm_wd_tready_o)
                    self._strm(0)
                    await ClockCycles(dut.clk_i, 2)
                return None

            res = await self._run(ops, on_sync=on_sync)
            if not hook.get("fired"):
                raise AssertionError(f"HK-STRM case {case}: the withdrawal inject did not fire")
            st_pre = self._status(res[i_pre].value)
            irq_pre = self._irq(res[i_pre + 1].value)
            st = self._status(res[i_post].value)
            irq = self._irq(res[i_post + 1].value)
            st_w0 = self._status(res[i_post + 3].value)
            st_w1 = self._status(res[i_post + 5].value)
            delta = pl.st(st, "COUNT_BAD") - pl.st(st_pre, "COUNT_BAD")
            acc = self._acc(res, set() if idle else {i_data})
            # A pulse that meets TREADY high is a handshake, not a withdrawal:
            # the case is not graded, and its missing control fails the leaf.
            if not self.chk.ctrl(
                "SMP-STRM-PULSE", not hook["tready"], case=case, tready_at_pulse=hook["tready"]
            ):
                continue
            self.true_withdrawals += 1
            graded += 1
            if not idle:
                self.first_active_graded += 1
            fields = dict(
                case=case if idle else f"first_active_t{t}",
                stream_err=pl.st(st, "STREAM_ERR"),
                drbg_err_pre=int(bool(irq_pre & pl.IRQ_DRBG_ERR)),
                drbg_err=int(bool(irq & pl.IRQ_DRBG_ERR)),
            )
            cond = (
                pl.st(st_pre, "STREAM_ERR") == 0
                and pl.st(st, "STREAM_ERR") == 1
                and not irq_pre & pl.IRQ_DRBG_ERR
                and irq & pl.IRQ_DRBG_ERR
                and pl.st(st_w0, "STREAM_ERR") == 1
                and pl.st(st_w1, "STREAM_ERR") == 0
                and not acc
            )
            if idle:
                cond = cond and delta == 1
            else:
                r = res[i_data]
                cfg_rd = res[1].value
                bad_want = _withdraw_bad_want(st_pre, st)
                cond = (
                    cond
                    and cfg_rd == pl.cfg(t, 0)
                    and r.slv == 1
                    and r.dec == 0
                    and r.value == 0
                    and pl.st(st_pre, "TIMEOUT_ERR") == 0
                    and delta == bad_want
                )
                fields.update(
                    contract=(
                        "key_manager/doc/architecture.adoc:887-888,892-894(Errors_and_reset)"
                    ),
                    cfg_rd=_h(cfg_rd),
                    cfg_want=_h(pl.cfg(t, 0)),
                    slv=r.slv,
                    dec=r.dec,
                    exp_resp="SLVERR(slv=1,dec=0)",
                    data=_h(r.value),
                    exp_data=_h(0),
                    count_bad_delta_want=bad_want,
                    timeout_err=[pl.st(st_pre, "TIMEOUT_ERR"), pl.st(st, "TIMEOUT_ERR")],
                )
            fields.update(
                count_bad_delta=delta,
                stream_err_w0=pl.st(st_w0, "STREAM_ERR"),
                stream_err_w1c=pl.st(st_w1, "STREAM_ERR"),
                tready_at_pulse=hook["tready"],
                bad_responses=",".join(acc) or "none",
            )
            passed = self.chk.ok("SMP-STRM", cond, **fields)
            if passed and not idle:
                await RisingEdge(cocotb.top.clk_i)
                set_km_strm_pass(True, self.logger)
                await ClockCycles(cocotb.top.clk_i, 2)
            if not idle:
                self.chk.info(
                    "SMP-STRM",
                    case=case,
                    timeout=t,
                    timeout_err=pl.st(st, "TIMEOUT_ERR"),
                    count_bad_delta=delta,
                    chk="CHK-SMP-STRM",
                )
        await RisingEdge(cocotb.top.clk_i)
        set_km_strm_pass(False, self.logger)
        self.logger.info("LOG stream errors graded=%d of %d", graded, len(cases))

    # End of the leaf.
    async def _step_end(self) -> None:
        self._gate(False)
        self._strm(0)
        self._pat(0)
        swrst = await self.swrst.read_back()
        if not swrst & _KM_BIT:
            self.swrst.value = swrst
            await self.swrst.release("km")
        no_err = all(e == 0 for e in self.stalled_stream_err) and self.first_read_stream_err == 0
        self.controls["strm_no_error_without_withdrawal"] = no_err
        self.chk.ctrl(
            "SMP-STRM-NOERR",
            no_err,
            stalled_stream_err=self.stalled_stream_err,
            first_read_stream_err=self.first_read_stream_err,
        )
        self.controls["wr_status_changes_on_read"] = all(d >= 1 for d in self.stalled_bad_delta)
        self.chk.ctrl(
            "SMP-WR-LIVE",
            self.controls["wr_status_changes_on_read"] and self.controls.get("pdata_live", False),
            stalled_bad_delta=self.stalled_bad_delta,
            pdata_live=int(self.controls.get("pdata_live", False)),
        )
        for reg, seen in self.rsvd.items():
            mask = ~(pl.STATUS_FIELDS if reg == "STATUS" else pl.IRQ_FIELDS) & pl.WORD_MASK
            self.logger.info("LOG RSVD reg=%s masked=%s seen_or=%s", reg, _h(mask), _h(seen))
        self.logger.info("LOG tready_monitor xz_cycles=%d runs=%d", self.mon.xz, len(self.mon.runs))
        self.mon.stop()
        if self.noise is not None:
            await self.noise.stop()
            self.noise = None
        self.chk.ok(
            "NONVAC",
            self.true_withdrawals == len(pl.STRM_CASES) + 1
            and self.first_active_graded == len(pl.STRM_CASES)
            and all(self.controls.values()),
            true_withdrawals=self.true_withdrawals,
            first_active_graded=f"{self.first_active_graded}/{len(pl.STRM_CASES)}",
            controls=sorted(k for k, v in self.controls.items() if v),
            missing=sorted(k for k, v in self.controls.items() if not v) or "none",
        )
