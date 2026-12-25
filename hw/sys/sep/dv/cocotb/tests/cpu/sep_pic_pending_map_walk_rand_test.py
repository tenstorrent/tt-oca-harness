# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Each driven source sets only its own meip bit; the crypto alerts reach source 33; the gateway cells and the boundary input follow the PIC register text.

Firmware ``pic_pending_map_walk_rand_test`` keeps ``mstatus.MIE`` at 0 and
drives, in the drawn orders, the 24 map sources (1 to 8, 12, 14, 18 to 30 and
33) over two map passes with complementary IP enable masks, the FIFO-empty
sources 19 and 22 after a real fill and drain, the SPI error cause, the 11
crypto alert kinds, the native errors, the DMA alert, the slotless blocks, the
gateway cells and the clear values, and prints every ``meip`` read. This test
draws every value from the run seed and patches it into the parameter block,
samples the aggregate vector ``sep_internal_interrupts_probe_o``, the ``irq``
field of ``sep_io_spi_req_o`` (``sep_io_spi_irq_w`` in ``tb_top``),
``crypto_alert_pulse_probe_o`` and
``pic_rd_data_probe_o`` at the firmware ``REQ`` lines, drives
``hmac_fifo_drain_stall_i``, ``kmac_fifo_drain_stall_i`` and
``sep_ext_interrupts_i`` on request, and grades:

* CHK-BASE         reset, map-release and final: every graded vector and
                   ``meip`` bit reads 0 (the band above 43 included); on VCS no
                   vector bit and no ``pic_rd_data_probe_o`` reset read is X,
                   and the tap equals the firmware word at the map-pass reads.
* CHK-VECTOR       the ``meip`` words of each map pass equal the OR vector of
                   the driven sources with IP enable 1; sources 12 and 33 show
                   a high vector clock; each map source except 19 and 22,
                   driven alone, sets only its own bit of ``meip[0..1]``.
* CHK-FIFO-EMPTY   sources 19 and 22 pending (``meip`` and vector) after the
                   fill under the drain stall and the drain with the enable at
                   1, and 0 after the enable clear, which changes no other bit
                   of ``meip[0..1]``. A fill that does not read
                   ``STATUS.fifo_full`` = 1 fails the check.
* CHK-SPI          vector bit 13 equals the SPI ``irq`` field, raised and after
                   the write-one-to-clear.
* CHK-ALERT12, CHK-ALERT-AGG, CHK-ALERT-IDX, CHK-ALERT-NONE,
  CHK-ALERT-NATIVE  the DMA alert on source 12, each crypto alert kind on
                   source 33 at exactly one receiver index of its block, the
                   pair trial, no source 33 with no write, or for a native
                   error.
* CHK-ALERT-IDLE   no source 33 in the idle-engine window: vector bit 32 has
                   no high clock from ``ia`` to ``ie``, while the done lines of
                   HMAC, KMAC and OTBN (vector bits 17, 20 and 29, their
                   ``INTR_ENABLE.done`` at 1 in the window) each rise at least
                   once (``interrupts.adoc:126-128, 138-140, 174-176``, "SEP CPU Interrupt
                   Vector Map" rows for sources 18, 21 and 30;
                   ``hw/sys/sep/doc/crypto.adoc:154-157``: source 33 is
                   the OR of the receiver pulses, the integrity fails and the
                   adapter ``err_o``; native interrupts are not in it). The
                   three engines read busy before and after the hold window.
                   ``+sep_neg_alert_idle=no_enable`` keeps the done enables at 0 (no
                   rise: the check fails); ``+sep_neg_alert_idle=alert`` writes
                   the HMAC ``ALERT_TEST`` in the window (bit 32 high: the
                   check fails).
* CHK-SRC17, CHK-IDLE-BAND  source 17 and the band above 43 read 0 in
                   ``meip``; live source 24 reads 1. A pending bit shows in
                   ``meip`` whatever its enable and priority are
                   (CHK-MASKED-VISIBLE). ``CTRL-BAND-ARM`` reads ``meie`` and
                   ``meipl`` of source 17 and of sources 44 to 255 back at 1.
* CHK-SRC39        vector bit 38 (source 39, the entropy pool pointer fault)
                   is 0 with no X on every clock from the reset release to
                   the end on which ``STATUS.pool_error`` of the entropy pool
                   reads 0 (``hw/sys/sep/doc/interrupts.adoc``, source 39: tied
                   to zero; ``hw/sys/sep/doc/entropy_pool.adoc``: the PIC line
                   follows ``pool_error``; both readings give 0 there).
                   ``CTRL-POOL-ERROR``: the number of those clocks, and the
                   clocks sampled with ``rst_ni`` low before the first
                   release (the watch starts before the release). 0 of either,
                   an X on ``pool_error`` on any clock, or ``pool_error`` = 1
                   on any clock fails the leaf. The leaf injects no pool
                   fault, and ``pool_error`` reports only a FIFO integrity
                   fault (``entropy_pool.adoc``; RDL ``STATUS.pool_error``).
                   ``pool_error`` is read every clock by a monitor-only
                   hierarchy read of the status word the pool returns on a
                   ``STATUS`` read (``hw/sys/sep/rtl/sep_entropy_fifo.sv``,
                   ``status_word``), at the field position of the RDL export.
* CHK-SLOTLESS     an AES encryption, an OTP read and a life-cycle controller
                   read move no vector bit; the AES output-valid flag rises,
                   DATA_OUT equals the FIPS-197 C.1 ciphertext and the AES
                   status reads done after the encryption; the OTP and
                   life-cycle reads return (``CTRL-SLOTLESS-READS``).
* CHK-SRC34        vector bit 33 (source 34, the locked-field access pulse)
                   does not change over the OTP read window, and the read
                   does not return ``0xBADCAB1E``: the read is of the
                   ``LC_STATE`` shadow, which ignores its lock bits
                   (``hw/sys/sep/doc/otp_fuse_controller.adoc:126-127``,
                   ``:286-287``), and source 34 pulses for a shadow access
                   that a field lock blocks (``hw/sys/sep/doc/interrupts.adoc:199-205``;
                   ``otp_fuse_controller.adoc:117-120``).
* CHK-ALERT-MEIP   meip[1] bit 1 (edge source 33) reads 0 before each alert
                   kind, and 1 after it, before its meigwclr write.
* CHK-MASKED-VISIBLE the held edge bits of sources 12 and 33 read 1 in
                   ``meip`` with ``meie`` 0 and ``meipl`` 0, both read back
                   for each source (VeeR EL2 PRM
                   ``docs/source/interrupts.md:504`` at the ``veer_el2``
                   ``rev`` in ``Bender.yml`` (upstream ``tt-Cores-VeeR-EL2``):
                   disabled requests are reported by default; ``:159``,
                   step 5 before the priority and enable steps). Control:
                   ``CTRL-PICIO`` reads ``picio=1`` (``:343``), else
                   ``CTRL-MISSING PICIO``.
* CHK-MASKED-CLEAR the held edge bits of sources 12 and 33 read 1 with
                   ``meie`` and ``meipl`` read back at 1, and the meip words equal
                   the reset baseline after the meigwclr writes to both.
* CHK-GW-CELL, CHK-EDGE-HOLD, CHK-HOLD, CHK-CLR-IDLE, CHK-GWCLR-VALUE,
  CHK-GW-NONVAC    the gateway cells LH, LL, EH and EL (EL: the hold after the
                   deassertion and the reassertion, and the clear), the edge
                   hold with its level twin, the level hold, the idle clear
                   and the clear values.
* CHK-GW-EL        each EL cell reads 1 at idle (input low after the
                   meigwclr, the active level) and 1 after the input rises
                   (the latched bit holds): VeeR EL2 PRM
                   ``docs/source/interrupts.md:68-69`` at the same ``rev`` (no
                   edge detection; an input left at its active level after
                   the clear stays pending) and ``:59-60`` (the IP flop holds
                   until firmware clears it). Control: ``CTRL-GW-EL-INPUT``
                   (on the ``pic_rd_data_probe_o`` copies of the five meip
                   reads of the cell, the source line on
                   ``sep_internal_interrupts_probe_o`` reads 0, 1, 0, 1, 1: the
                   input is high at the read after the last clear, so that
                   read grades a clear with the input inactive; the line does
                   not fall between the last two reads, and the copied meip
                   bits equal the firmware values).
* CTRL-HOLD-WINDOW each hold window that a check grades is at least
                   ``HOLD_CLK`` clocks: the no-write window, the window of each
                   native leg, the idle-engine hold, and the level hold (from
                   the last rise of the source line to the ``held`` meip read,
                   with the line at 0 at the read after the IP clear). The two
                   alert pulses of the pair trial are at least the drawn gap
                   apart. A miss fails the leaf.
* CTRL-PARAMS      every parameter word the firmware prints equals the word the
                   host patched; a mismatch fails the leaf.
* CTRL-GWCLR-WRITES  per source, the firmware count of its meigwclr writes
                   equals the write count at that entry on ``pic_wr_probe_o``,
                   and each source CHK-CLR-IDLE or CHK-GWCLR-LEVEL grades has
                   at least one; a mismatch fails the leaf.
* CHK-GWCLR-LEVEL  each LH cell reads 1 after a meigwclr write with its input
                   asserted: a level source keeps no IP bit, so pending follows
                   the active input (PRM ``interrupts.md:69``; ``:157-159``,
                   steps 3 to 5; ``:840`` and ``el2_pic.rdl:108-109``: meigwclr clears
                   the IP bit of edge-triggered sources). Control: on the
                   same source, an edge latched in edge mode reads 0 after a
                   meigwclr write of the same value.
* CHK-EXT-IN       the pending sources above 43 equal exactly
                   {44 + i for each asserted bit i of ``sep_ext_interrupts_i``}
                   (``interrupts.adoc:37-38``: bit i of ``extintsrc_req_i`` is
                   PIC source 44 + i), for one and for two asserted bits; the
                   assigned sources stay at their baseline, and the band
                   drops at the release. A walk after the final release
                   drives one bit at a time, for 19 bench-chosen bits of
                   ``sep_ext_interrupts_i``, with no other source pending
                   (source 24 low): the ``meip`` words read after each drive
                   (``pic_rd_data_probe_o`` copies) show exactly source
                   44 + i pending above 43 and the assigned sources at the
                   final baseline, and the read after the release shows none;
                   one line per walk step, with ``drive_bits`` and
                   ``pending_sources``.
                   ``+sep_neg_ext_walk=pair`` drives a second bit with each walk
                   bit (two pending: the check fails).
* CHK-KM-ERR-SRC   Key Manager error sources, with the Key Manager ROM
                   ``km_rom_err_src.parhex`` (``+km_rom_hex``). After the
                   release of ``SW_RESET_N.km_sw_rst_n`` the ROM sets
                   ``RECOVERABLE_ERR``: ``meip`` source 32 and vector bit 31
                   read 1, source 31 and vector bit 30 read 0. After one
                   mailbox word the ROM clears ``RECOVERABLE_ERR`` and runs
                   EBREAK: source 31 and vector bit 30 read 1, source 32 and
                   vector bit 31 read 0. In every cell ``meip[0]`` and
                   ``meip[1]`` (sources 0 to 63) show no other source, with the
                   excluded idle bits masked. After the reset hold source 31 and
                   vector bit 30 read 0: the reset cell grades the trap clear
                   only, because the ROM has already cleared
                   ``RECOVERABLE_ERR`` (``hw/sys/sep/doc/interrupts.adoc:178-184``;
                   ``hw/ip/key_manager/regs/km_csr.rdl:661-669``;
                   ``hw/ip/key_manager/doc/architecture.adoc:782-785,790-799``:
                   EBREAK with the interrupt masked traps, the trap signal
                   holds until a warm or cold reset). Before the release every
                   ``meip`` word reads 0 with the same mask. A bounded wait
                   that runs out fails its cell.
                   ``INFO-KM-ERR-SRC`` logs the rises of vector bit 32 from the
                   recoverable read to the trap read.
                   ``+sep_neg_km_err_src=nomsg`` sends no mailbox word (no
                   trap: the trap cell fails).
* CHK-EXT-ALL      every bit of ``sep_ext_interrupts_i`` asserted at once
                   shows as pending on exactly the sources 44 to 255, the
                   slots the PIC reserves for the boundary inputs
                   (``hw/sys/sep/doc/interrupts.adoc:33-38,267-269``); the port
                   is as wide as that band, the assigned sources stay at their
                   baseline, and the band drops to 0 at the release.
* CHK-GW-L2E       an event source held at its active level in level mode
                   switches to edge mode with the input asserted; ``meip``
                   reads 1 once the input settles in edge mode, 1 after a
                   ``meigwclr`` write with the input still asserted, 1 after
                   the input drops with no clear, and 0 after the next
                   ``meigwclr`` write (VeeR EL2 PRM
                   ``docs/source/interrupts.md:68-69``: no edge detection, an
                   input at the active level stays reported as pending after
                   the IP latch is cleared; ``:59-60``:
                   the IP flop holds until firmware clears it; ``:144``: the
                   ``meigwclr`` write clears it). ``meip`` read at once after
                   the switch, before any clear, is logged on the same line and
                   not graded (``:144`` tells firmware to clear the IP bit after
                   a type change). Control: ``CTRL-GW-LVL2EDGE`` (``meip``
                   reads 1 and ``meigwctrl`` reads level before the switch,
                   edge after it) and ``CTRL-GW-L2E-DROP`` (on the
                   ``pic_rd_data_probe_o`` copies of the ``settled``,
                   ``held_after_clr`` and ``released`` meip reads, the source
                   line on ``sep_internal_interrupts_probe_o`` reads 1, 1 and
                   0, with no rise between the first and the last, and the
                   copied meip bits equal the firmware values; CHK-GW-L2E is
                   not logged without it).

* CHK-SRC17-EDGE   source 17 (``ext_trng_irq_i``) in an active-high edge
                   gateway: ``meip`` bit 17 reads 0 before a pulse of the
                   drawn width (at least two clocks), 1 after the input
                   drops, 1 after the drawn hold with the input low, and 0
                   after the ``meigwclr`` write (``hw/sys/sep/doc/interrupts.adoc:120-123``).
* CHK-SRC17-LEVEL  source 17 in an active-high level gateway: ``meip`` bit 17
                   reads 0 with the input low, 1 with the input high, 1 after
                   a ``meigwclr`` write with the input high, 1 after the
                   drawn hold, and 0 after the input drops (``interrupts.adoc:116-119``:
                   the source follows the input, with no edge detection or
                   pulse stretching; PRM ``interrupts.md:69``). Control:
                   ``CTRL-SRC17-DRIVE`` (on the ``pic_rd_data_probe_o`` copies
                   of the graded reads after each drive, vector bit 16 reads
                   the driven level, the copied meip bits equal the firmware
                   values, the pulse is one rise and one fall at least two
                   clocks apart before the first read after it, the level
                   rises once and falls once, between the ``held`` and the
                   ``released`` reads, and each ``held`` read is at least the
                   drawn hold after the read before it). The ``meigwclr``
                   writes to source 17
                   are counted by ``CTRL-GWCLR-WRITES``.

Logged, not graded, out of contract: ``INFO-GWCLR-RACE``, a one-clock pulse
on the drawn boundary input in the clock of the ``meigwclr`` write to its
source, and one and two clocks before it (``CTRL-GWCLR-RACE``: in each attempt
the pin pulse lies 0, 1 or 2 clocks before the write on ``pic_wr_probe_o``):
``meip`` after the write. PRM ``interrupts.md:75-76`` allows a request shorter
than two PIC clocks to be dropped.

Malformed-pair leg (logged; its control fails the leaf, and
CHK-RAS-DMA_ALERT-MODE2 grades the level under the force):

* ``INFO-DMA-ALERT-INTEG`` the DMA alert receiver pair forced to one drawn value
                   on both wires (``dma_alert_inject_i``; ``CTRL-DMA-ALERT-INJ``:
                   the pair reads that value while the input is 1): vector
                   bit 11 (``dma_alert``, which also drives
                   ``sep_ras_o.dma_alert``) and ``meip`` bit 12 under the force,
                   after the release and after ``meigwclr``.

The pulse fields of ``sep_ras_o`` (``hw/sys/sep/doc/port_table.adoc``, row
``sep_ras_o``: one ``clk_i`` cycle per event; ``hw/sys/sep/rtl/sep_pkg.sv``,
``sep_ras_t`` field comments) are watched on every clock on the bench tap
``sep_ras_probe_o`` (``env/sep_ras_map``). Each half is its own check on its
own ``CHK-RAS-<FIELD>-<HALF> PASS|FAIL`` line; the leaf raises once at its end
if any failed:

* CHK-RAS-DMA_ALERT-IDLE   0 on every clock of ``d0``..``d1``, of each
                           ``aq<k>``..``ae<k>``, of ``nw0``..``nw1``,
                           ``pr0``..``pr1`` and of each native window
                           ``na<s>``..``nc<s>`` (no DMA alert there).
  CHK-RAS-DMA_ALERT-RISE   at least one rise in ``d1``..``d2`` (the DMA
                           ``ALERT_TEST`` write).
  CHK-RAS-DMA_ALERT-SHAPE  every high run there is one clock.
  CHK-RAS-DMA_ALERT-MODE2  under the alert pair force ``di0``..``di1``, the
                           field rises and has no fall from the rise to the
                           release mark ``di1`` (``port_table.adoc:131``: a
                           level for as long as an alert pair fails its
                           integrity check). Control
                           ``CTRL-RAS-DMA_ALERT-MODE2``: the pair reads the
                           forced value on every clock from the first forced
                           clock to ``di1``, and the rise is at least two
                           clocks before ``di1``.
* CHK-RAS-CRYPTO_ALERT-IDLE   0 on every clock of each ``aq<k>``..``aw<k>``,
                              of ``nw0``..``nw1`` and of the DMA alert
                              windows ``d0``..``d2``; the pair force window
                              ``di0``..``di2`` is left out (the field comment
                              names no alert pair).
  CHK-RAS-CRYPTO_ALERT-RISE   at least one rise in each ``aw<k>``..``ae<k>`` of
                              the 11 kinds.
  CHK-RAS-CRYPTO_ALERT-SHAPE  every high run there is one clock.
  CHK-RAS-CRYPTO_ALERT-PAIR   over the pair window ``pr0``..``pr1``, the field
                              is high on as many clocks as there are clocks
                              with a handshake (the union of the receiver
                              pulses ``crypto_alert_pulse_probe_o``), and its
                              high runs equal the runs of that union, in order
                              (``port_table.adoc:131``: each alert handshake
                              gives a one-cycle pulse; the delay is not
                              graded). Control
                              ``CTRL-RAS-CRYPTO_ALERT-PAIR``: each of the two
                              kinds pulses at least one receiver of its block.
* CHK-RAS-CSRNG_FATAL-IDLE, -RISE, -SHAPE, -TEST and the same four of
  CHK-RAS-EDN_FATAL, for the CSRNG and EDN fatal alert kinds: 0 on every clock
  of ``aq<k>``..``aw<k>``, of every other kind's ``aq<j>``..``ae<j>``, of
  ``nw0``..``nw1``, each ``na<s>``..``nc<s>``, ``d0``..``d2``, ``di0``..``di2``,
  and ``pr0``..``pr1`` when the pair holds no kind k; at least one rise in
  ``aw<k>``..``ae<k>``; every high run there is one clock; exactly one rise
  there ("ALERT_TEST sends one").
* CHK-RAS-ENTROPY_POOL_ERR-IDLE  the ``entropy_pool_err`` level is 0 with no X
  on every clock that CHK-SRC39 grades (``port_table.adoc:131`` and the
  ``sep_ras_t`` field comment it delegates to: always 0; the level follows
  ``pool_error``).

``INFO-RAS-<FIELD>-DELAY`` logs the clocks from the opening mark to the first
rise, and the pulse count: not graded; no open specification question.

Logged, not graded: ``INFO-RAS-DMA_ALERT-INTEG-FALL`` (the fall after the
pair release; no text states the fall delay), the rise delay after the first
forced clock on the CHK-RAS-DMA_ALERT-MODE2 line (no text states it) and
``INFO-RAS-CRYPTO_ALERT-MODE2`` (no crypto alert pair force in this leaf, so
the level of ``crypto_alert`` while a pair fails its integrity check is not
driven).

EDN adapter fault legs (the last of the leaf; only ``rst_ni`` ends the fault).
``+sep_edn_ack_sm_inject`` arms the bench force of one ``edn_ack_sm`` state
register to an illegal encoding (``edn_ack_sm_inj_sel``); the crypto adapter
leg forces one seeded endpoint of four, the pool adapter leg its one endpoint.
After the crypto leg the other three crypto endpoints are forced in seeded
order, and CTRL-EDN-FAULT-HELD reads that every crypto endpoint keeps its fault
state up to the reset. A cold reset (``rst_ni``, CPU
held off, no second boot) follows each adapter, so each adapter fault has its
own held interval and its own reset:

* CTRL-EDN-FAULT-INJECT  before the force, source 33 and
                   ``sep_ras_o.crypto_alert`` read 0 with no X and
                   neither adapter ``err_o`` is set on every clock of the
                   precondition window (after the cold reset too); the
                   forced field of ``edn_ack_sm_state_o`` reads the injected
                   value on the clock after the start, and the adapter's bit
                   of ``edn_adapter_err_o`` reads 1 there. A failed part
                   fails the leaf; the ``err_o`` part is judged after
                   CHK-PIC-CRYPTO-ALERT-HOLD and CHK-RAS-CRYPTO_ALERT-EDN-FAULT.
* CHK-PIC-CRYPTO-ALERT-HOLD  source 33 reads 1 with no X on every clock from
                   the bound after the inject to the end of the leg, also
                   after the force is released, with ``rst_ni`` high on each
                   of those clocks (``hw/sys/sep/doc/crypto.adoc``, Crypto
                   alert source: an adapter's ``err_o`` holds until reset,
                   keeping the source high; ``interrupts.adoc``, source 33).
* CHK-RAS-CRYPTO_ALERT-EDN-FAULT  ``sep_ras_o.crypto_alert`` reads 1 with no
                   X on every clock that CHK-PIC-CRYPTO-ALERT-HOLD grades
                   (``port_table.adoc:131``: ``crypto_alert`` is held high
                   from a crypto or pool EDN adapter fault until reset). The
                   line also logs the field's high runs from the start write
                   and the high clocks of the adapter ``err_o``.
* CTRL-EDN-FAULT-REST  each of the other three crypto endpoints reads the
                   injected value on the clock after its start write, so the
                   force reached its state register; a miss fails the leaf.
* CTRL-EDN-FAULT-HELD  with every force released, on each of the last 64
                   clocks before ``rst_ni`` falls, the four crypto fields of
                   ``edn_ack_sm_state_o`` hold one common value with no X. That
                   value is the held state of the drawn endpoint, whose fault
                   shows as ``err_o`` and source 33 at 1 on the same clocks. It
                   is not the injected value and not the state of any of the
                   four endpoints before the first force. No state encoding is
                   an expected value. A miss fails the leaf.
* CHK-EDN-FAULT-RESET-CLEAR  after each cold reset (one line per adapter),
                   source 33, ``sep_ras_o.crypto_alert`` and both adapter
                   ``err_o`` bits read 0 with no X, with ``rst_ni`` at 1, on
                   every clock of the 64 clocks from the ``rst_ni`` release
                   (the first is the first clock with ``rst_ni`` at 1 after a
                   clock with it at 0; an X counts apart and fails)
                   (``hw/sys/sep/doc/crypto.adoc``: ``err_o`` holds until
                   reset; ``port_table.adoc:131``: ``crypto_alert`` is held
                   high from an EDN adapter fault until reset).
* CTRL-EDN-FAULT-POR  the CPU is held off over each of these resets: from the
                   CPU reset release after the ``rst_ni`` rise to the end of
                   the bring-up, which is later than the 64 clocks, it retires
                   no instruction
                   (``mpc_reset_run_req`` 0 starts the core halted: EL2 PRM,
                   cpu.adoc:23, Multi-Core Debug Control and Status Signals).
                   A retirement fails the leaf.

Logged, not graded: ``INFO-IDLE-UNSTATED`` (sources 13, 15, 16, 37 and 38,
masked in every compare; source 39 is masked in the same compares and graded
by CHK-SRC39), ``INFO-SRC-SHAPE`` (the high clocks
and rises of each source line over the single-source walk, and the source 12
latency and shape; no specification states the shape of a source line, except
that source 33 pulses per crypto alert, which CHK-ALERT-AGG grades for each
alert kind).
Bench records:
``INFO-GWCLR-LEVEL`` (the LL cells, whose input is at the inactive level
during the meigwclr write, so the write has nothing to show) and
``INFO-FIFO-EMPTY`` (the KMAC ``INTR_STATE`` read-back; its bits are graded
by ``CTRL-MAP-STATE`` and CHK-FIFO-EMPTY). ``CTRL-VECTOR`` (control, fails the leaf on a
mismatch): in each map pass the level-source vector equals the expected OR
vector of the enabled sources.

The firmware brings the entropy stack up before the engine runs (AES masking
and the OTBN URND draw from EDN); this test drives the raw noise of the ring
oscillators (``start_esrc_noise_driver``), which needs ``+esrc_noise_force``.
The idle-engine window runs before the FIFO-empty set-up. The HMAC drain stall
holds the FIFO read side and the word valid to the SHA-2 engine; the firmware
releases it once the FIFO is full. The completion of that message is logged as
``INFO-HMAC-AFTER-STALL``, not graded.

Every expected value comes from the stimulus model (the drawn sources, enables,
gateway cells and clear values; ``env/sep_pic_map``) and the PIC register text. Two
checks grade a stated relation against a DUT value: CHK-RAS-CRYPTO_ALERT-PAIR against
the alert receiver pulses, and CHK-MASKED-CLEAR against the reset ``meip`` read that
CHK-BASE grades. cpu run mode, ``+skip_fuse_sense``,
``+sep_shadow_reg_preload`` with the TEST_DEV image (no check of this leaf
grades the life-cycle value), ``+esrc_noise_force``,
``+sep_edn_ack_sm_inject`` and ``+sep_edn_ack_sm_assert_waive`` (the
assertions the illegal state trips by construction; four-state simulator only),
``+km_rom_hex=km_rom_err_src.parhex`` (the Key Manager ROM of CHK-KM-ERR-SRC).
"""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_bit_watch import SepBitWatch
from env.sep_boot_scoreboard import SepBootScoreboard
from env.sep_dtcm_param_patch import patch_param_block
from env.sep_fcov_gate import set_open_value_leg_pass
from env.sep_fw_console import SepFwConsole, parse_kv
from env.sep_pic_map import (
    EXCLUDED_IDLE_SOURCES,
    FIRST_BOUNDARY_SOURCE,
    MEIP_WORDS,
    NUM_SOURCES,
    NUM_VEC,
    SRC_CRYPTO_ALERT,
    SRC_DMA_ALERT,
    SRC_HMAC_FIFO_EMPTY,
    SRC_KMAC_FIFO_EMPTY,
    SRC_MAILBOX,
    SRC_SPI,
    SRC_TIED,
    VEC_GRADED,
    assigned_masked,
    boundary_pending,
    idle_unstated_values,
    meip_idle_mask_words,
    meip_masked,
    meip_words,
    vec_bit,
    vec_mask,
)
from env.sep_ras_map import RasChkLines, check_tap_width, ras_bit
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import pic
from sep_base_test import sep_base_test
from sep_reg_meta import AES, CSRNG, HMAC, KMAC, RegBlock, sym

_TEST = "sep_pic_pending_map_walk_rand_test"
_DV_ROOT = str(Path(__file__).resolve().parents[3])
_FW_DIR = os.path.join(_DV_ROOT, "fw", "build", "tests", "pic_pending_map_walk_rand_test")
_ITCM_HEX = os.path.join(_FW_DIR, "pic_pending_map_walk_rand_test.itcm.hex")
_DTCM_HEX = os.path.join(_FW_DIR, "pic_pending_map_walk_rand_test.dtcm.hex")
_BANNER = "SEP PIC pending map walk test"
_ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
_MAX_RUN_CYCLES = 12_000_000
_NO_BOOT_CYCLES = 80_000
# The one CSRNG INTR_ENABLE bit the quiet window keeps set (generated field mask).
_CSRNG_EN_CTRL = CSRNG.fields("INTR_ENABLE")["CS_CMD_REQ_DONE"]["bm"]

# ---- Source model (hw/sys/sep/doc/interrupts.adoc via env/sep_pic_map) ----
SRC_HMAC_DONE = pic("HMAC done")
SRC_HMAC_ERR = pic("HMAC error")
SRC_KMAC_DONE = pic("KMAC done")
SRC_KMAC_ERR = pic("KMAC error")
SRC_CSRNG_CMD_DONE = pic("CSRNG command request done")
SRC_CSRNG_ENTROPY = pic("CSRNG entropy request")
SRC_CSRNG_EXC = pic("CSRNG HW instance exception")
SRC_CSRNG_FATAL = pic("CSRNG fatal error")
SRC_EDN_CMD_DONE = pic("EDN command request done")
SRC_EDN_FATAL = pic("EDN fatal error")
SRC_OTBN_DONE = pic("OTBN done")
SRC_CTRL = SRC_CSRNG_CMD_DONE
MAP = (
    *SRC_MAILBOX,
    SRC_DMA_ALERT,
    SRC_SPI,
    SRC_HMAC_DONE,
    SRC_HMAC_FIFO_EMPTY,
    SRC_HMAC_ERR,
    SRC_KMAC_DONE,
    SRC_KMAC_FIFO_EMPTY,
    SRC_KMAC_ERR,
    SRC_CSRNG_CMD_DONE,
    SRC_CSRNG_ENTROPY,
    SRC_CSRNG_EXC,
    SRC_CSRNG_FATAL,
    SRC_EDN_CMD_DONE,
    SRC_EDN_FATAL,
    SRC_OTBN_DONE,
    SRC_CRYPTO_ALERT,
)
# Sources whose IP INTR_ENABLE bit the pass 1 mask draws, by IP.
MASK_IPS = {
    "hmac": (SRC_HMAC_DONE, SRC_HMAC_ERR),
    "kmac": (SRC_KMAC_DONE, SRC_KMAC_ERR),
    "csrng": (SRC_CSRNG_CMD_DONE, SRC_CSRNG_ENTROPY, SRC_CSRNG_EXC, SRC_CSRNG_FATAL),
    "edn": (SRC_EDN_CMD_DONE, SRC_EDN_FATAL),
    "otbn": (SRC_OTBN_DONE,),
    "spi": (SRC_SPI,),
}
DRAWN = tuple(s for v in MASK_IPS.values() for s in v)
FIFO_EMPTY = (SRC_HMAC_FIFO_EMPTY, SRC_KMAC_FIFO_EMPTY)
# The single-source walk drives each map source alone, except the FIFO-empty
# sources, whose enable-clear cell isolates their bit instead.
SINGLE_SRCS = tuple(s for s in MAP if s not in FIFO_EMPTY)
PULSE = (SRC_DMA_ALERT, SRC_CRYPTO_ALERT)
ALWAYS = (*SRC_MAILBOX, *PULSE)
# Alert kinds: (block, kind, receiver index range) (crypto.adoc alert table).
ALERTS = (
    ("hmac", "fatal_fault", (0, 0)),
    ("otbn", "fatal", (1, 2)),
    ("otbn", "recov", (1, 2)),
    ("aes", "recov_ctrl_update_err", (3, 4)),
    ("aes", "fatal_fault", (3, 4)),
    ("kmac", "fatal_fault_err", (5, 6)),
    ("kmac", "recov_operation_err", (5, 6)),
    ("csrng", "fatal", (7, 8)),
    ("csrng", "recov", (7, 8)),
    ("edn", "fatal", (9, 10)),
    ("edn", "recov", (9, 10)),
)
N_ALERT_IDX = 11
# Native error sources and the OTBN done interrupt (firmware k_native_map order).
NATIVE = (
    (SRC_HMAC_ERR, "hmac", "native"),
    (SRC_KMAC_ERR, "kmac", "native"),
    (SRC_CSRNG_FATAL, "csrng", "native"),
    (SRC_EDN_FATAL, "edn", "native"),
    (SRC_OTBN_DONE, "otbn", "non_alert"),
)
# Gateway sources (firmware k_gw_map order) and cells (meigwctrl: type bit 1, polarity bit 0).
GW_EVENT = (SRC_HMAC_DONE, SRC_KMAC_DONE, SRC_CSRNG_CMD_DONE, SRC_EDN_CMD_DONE)
GW_SRCS = (*SRC_MAILBOX, *GW_EVENT)
CELLS = ("LH", "LL", "EH", "EL")
# Level cells: (idle, asserted, deasserted); EH adds 0 after meigwclr (el2_pic.adoc).
CELL_MODEL = {"LH": (0, 1, 0), "LL": (1, 0, 1), "EH": (0, 1, 1)}
CLR_DIRECTED = (0x0, 0x1, 0x8000_0000, 0xFFFF_FFFF)
FIRST_BAND = 44
LAST_SRC = 255
# Test parameters (clocks; FIFO writes).
HOLD_CLK = 2000
SETTLE_CLK = 64
FILL_MAX = 64
GAP_MAX = 64

P_MAGIC_WORD = 0x3A1C9E21
# Fields of the firmware PARAMS and PARAMS2 lines: word index in the patched block.
PARAM_WORDS = {
    "seed": 1, "mask1": 27, "gwcell": 28, "clrx": 31, "ext": 32, "akind": 25, "apair": 24,
    "nord": 26, "o1a": 2, "o1d": 5, "o2a": 6, "o2d": 9, "g1a": 10, "g2a": 16, "aord0": 22,
    "gword0": 29, "idle0": 33, "idle1": 34, "l2e": 38, "t17": 39, "neg": 40,
}  # fmt: skip
# Salt of the open-value leg draws, so the draws above keep their seed mapping.
_LEG_SALT = 0x4F56_4C47 << 32
# Salt of the EDN adapter fault endpoint draw.
_EDN_SALT = 0x4544_4E46 << 32
# The tb_top EDN ack state machine inject hook: edn_ack_sm_inj_sel 1-4 force
# crypto adapter endpoints 0-3, 5 the pool adapter endpoint; the state of the
# endpoint of select s is the 9-bit field at 9 * (s - 1) of edn_ack_sm_state_o,
# and edn_adapter_err_o carries err_o of each adapter.
EDN_CRYPTO_SELS = (1, 2, 3, 4)
EDN_POOL_SEL = 5
EDN_STATE_W = 9
EDN_ERR_BIT = {"crypto": 0, "pool": 1}
# Fault leg clocks: the precondition window, the forced clocks, the clocks from
# the inject to the first graded clock, and the clocks after the release.
FAULT_PRE_CLK = 64
FAULT_FORCE_CLK = 16
FAULT_BOUND = 4
FAULT_POST_CLK = HOLD_CLK
# meigwclr race: the pulse clock relative to the write clock, per timed attempt
# (attempt 0 is untimed, attempt RACE_CALIB measures the write clock), and the
# bound on each attempt.
RACE_CALIB = 1
RACE_OFFSETS = (0, -1, -2)
RACE_BOUND = 4096
# Source 17 cells: the edge pulse width (clocks; interrupts.adoc: at least two)
# and the hold after the drop (edge) or after the clear (level).
T17_WIDTH = (2, 16)
T17_HOLD = (SETTLE_CLK, HOLD_CLK)
# Read data of a shadow access that a field lock blocks (otp_fuse_controller.adoc).
LOCKED_RDATA = 0xBADCAB1E
# sep_ras_o pulse fields this leaf grades, and the alert kind that drives each
# fatal field through ALERT_TEST.
RAS_FIELDS = ("dma_alert", "crypto_alert", "csrng_fatal", "edn_fatal")
RAS_FATAL_KIND = {"csrng_fatal": ("csrng", "fatal"), "edn_fatal": ("edn", "fatal")}
RAS_HALVES = {
    "dma_alert": ("IDLE", "RISE", "SHAPE", "MODE2"),
    "crypto_alert": ("IDLE", "RISE", "SHAPE", "PAIR"),
    "csrng_fatal": ("IDLE", "RISE", "SHAPE", "TEST"),
    "edn_fatal": ("IDLE", "RISE", "SHAPE", "TEST"),
}

# PIC source 39 (entropy pool pointer fault) and its sep_ras_o level, graded on
# every clock on which STATUS.pool_error reads 0. The status word is the value
# the pool returns on a STATUS read; it is read by hierarchy, monitor only.
SRC_POOL_ERR = pic("Entropy pool pointer fault")
RAS_POOL_ERR = "entropy_pool_err"
POOL_ERROR = RegBlock("SEP_ENTROPY_POOL").field_mask("STATUS", "pool_error")
POOL_STATUS_PATH = ("u_dut", "u_sep", "u_entropy_fifo", "status_word")

# Status fields of the idle window and the KMAC fifo_empty state (register export).
HMAC_IDLE = HMAC.field_mask("STATUS", "hmac_idle")
KMAC_IDLE = KMAC.field_mask("STATUS", "sha3_idle")
AES_IDLE = AES.field_mask("STATUS", "idle")
# AES STATUS after one automatic-mode block whose output is read and whose unit
# is idle (AES register description, STATUS): idle 1, input_ready 1, stall 0,
# output_valid 0, both alert bits 0. output_lost has no meaning in automatic
# mode and stays outside the mask.
AES_DONE_MASK = (
    AES_IDLE
    | AES.field_mask("STATUS", "input_ready")
    | AES.field_mask("STATUS", "stall")
    | AES.field_mask("STATUS", "output_valid")
    | AES.field_mask("STATUS", "alert_recov_ctrl_update_err")
    | AES.field_mask("STATUS", "alert_fatal_fault")
)
AES_DONE_WANT = AES_IDLE | AES.field_mask("STATUS", "input_ready")
# FIPS-197 Appendix C.1 (AES-128): the ciphertext of the firmware key
# 000102..0f and plaintext 00112233..ff, as DATA_OUT_0..3 little-endian words.
AES_C1_OUT = (0xD8E0C469, 0x30047B6A, 0x80B7CDD8, 0x5AC5B470)
# OTBN STATUS value BUSY_EXECUTE (otbn.hjson, STATUS).
OTBN_BUSY_EXECUTE = 0x01
KMAC_FE_STATE = KMAC.field_mask("INTR_STATE", "fifo_empty")
# meip word 0 offset in the PIC and the meip word stride (register export).
MEIP0_OFF = sym("PIC_MEIP_0__REG_OFFSET")
MEIP_STRIDE = sym("PIC_MEIP_1__REG_OFFSET") - MEIP0_OFF
# meigwclr entry 1 offset and the entry stride (register export).
GWCLR1_OFF = sym("PIC_MEIGWCLR_1__REG_OFFSET")
GWCLR_STRIDE = sym("PIC_MEIGWCLR_2__REG_OFFSET") - GWCLR1_OFF

# Idle window done lines: HMAC done, KMAC done and OTBN done.
IDLE_DONE_SRCS = (18, 21, 30)
# Boundary walk (firmware N_WALK steps from step WALK_STEP0): one bench-chosen
# bit of sep_ext_interrupts_i per step, spread over the port.
WALK_BITS = (19, 20, 36, 51, 52, 68, 83, 84, 100, 115, 116, 132, 147, 148, 164, 179, 180, 196, 211)
WALK_STEP0 = 8
# Key Manager error sources (interrupts.adoc:178-184).
SRC_KM_UNREC = 31
SRC_KM_REC = 32
KM_ROM_HEX = "km_rom_err_src.parhex"
# Negative controls: plusarg, its values, and the P_NEG word of the firmware.
NEG_IDLE = "sep_neg_alert_idle"
NEG_IDLE_WORD = {"no_enable": 1, "alert": 2}
NEG_KM = "sep_neg_km_err_src"
NEG_KM_WORD = {"nomsg": 1 << 8}
NEG_EXT = "sep_neg_ext_walk"


def ext_sources(bits) -> list[int]:
    """The PIC sources of the driven boundary bits: bit i of ``extintsrc_req_i`` is
    source 44 + i (``interrupts.adoc:37-38``)."""
    return sorted(FIRST_BOUNDARY_SOURCE + b for b in bits)


def _pack(vals, bits: int, words: int) -> list[int]:
    per = 32 // bits
    out = [0] * words
    for i, v in enumerate(vals):
        assert 0 <= v < (1 << bits)
        out[i // per] |= v << (bits * (i % per))
    return out


def _shuffled(rng: SepSeededRng, seq) -> list:
    out = list(seq)
    rng.shuffle(out)
    return out


@dataclass(frozen=True)
class WalkCfg:
    """The seeded stimulus. A pure function of the run seed and the port width."""

    seed: int
    ord1: tuple[int, ...]
    ord2: tuple[int, ...]
    gap1: tuple[int, ...]
    gap2: tuple[int, ...]
    alert_order: tuple[int, ...]
    pair: tuple[int, int]
    pair_gap: int
    akind: tuple[int, int, int, int]  # pass 1, pass 2, single, masked
    native_order: tuple[int, ...]
    mask1: int
    gw_cell: tuple[int, ...]
    gw_order: tuple[int, ...]
    clr_x: int
    ext: tuple[int, int, int]
    ext_width: int
    dinj_val: int
    l2e: int
    t17_width: int
    t17_hold: int
    t17_level_first: int
    edn_sel: int
    edn_rest: tuple[int, ...]

    @classmethod
    def from_seed(cls, seed: int, ext_width: int) -> "WalkCfg":
        rng = SepSeededRng(seed)
        ord1 = tuple(_shuffled(rng, range(len(MAP))))
        ord2 = tuple(_shuffled(rng, range(len(MAP))))
        gap1 = tuple(rng.randrange(0, GAP_MAX + 1) for _ in MAP)
        gap2 = tuple(rng.randrange(0, GAP_MAX + 1) for _ in MAP)
        alert_order = tuple(_shuffled(rng, range(len(ALERTS))))
        k1 = rng.randrange(len(ALERTS))
        k2 = rng.choice([k for k in range(len(ALERTS)) if ALERTS[k][0] != ALERTS[k1][0]])
        pair_gap = rng.randrange(0, GAP_MAX + 1)
        akind = tuple(rng.randrange(len(ALERTS)) for _ in range(4))
        native_order = tuple(_shuffled(rng, range(len(NATIVE))))
        mask1 = 0
        for srcs in MASK_IPS.values():
            bits = 0
            while bits == 0:
                bits = rng.getrandbits(len(srcs))
            for i, s in enumerate(srcs):
                if (bits >> i) & 1:
                    mask1 |= 1 << s
        ev = _shuffled(rng, range(4))
        mb = _shuffled(rng, [0, 1, 2, 3] + [rng.randrange(4) for _ in range(4)])
        gw_cell = tuple(mb + ev)
        gw_order = tuple(_shuffled(rng, range(len(GW_SRCS))))
        clr_x = rng.getrandbits(32)
        assert ext_width >= 2, f"sep_ext_interrupts_i is {ext_width} bits wide"
        b1 = rng.randrange(ext_width)
        b2, b3 = rng.sample(range(ext_width), 2)
        leg = SepSeededRng(seed ^ _LEG_SALT)
        dinj_val = leg.getrandbits(1)
        l2e = GW_SRCS.index(leg.choice(GW_EVENT))
        t17_width = leg.randrange(T17_WIDTH[0], T17_WIDTH[1] + 1)
        t17_hold = leg.randrange(T17_HOLD[0], T17_HOLD[1] + 1)
        t17_level_first = leg.getrandbits(1)
        edn = SepSeededRng(seed ^ _EDN_SALT)
        edn_sel = edn.choice(EDN_CRYPTO_SELS)
        edn_rest = tuple(_shuffled(edn, [s for s in EDN_CRYPTO_SELS if s != edn_sel]))
        return cls(seed, ord1, ord2, gap1, gap2, alert_order, (k1, k2), pair_gap, akind,
                   native_order, mask1, gw_cell, gw_order, clr_x, (b1, b2, b3), ext_width,
                   dinj_val, l2e, t17_width, t17_hold, t17_level_first, edn_sel,
                   edn_rest)  # fmt: skip

    def enabled(self, src: int, pas: int) -> bool:
        on = bool((self.mask1 >> src) & 1)
        return on if pas == 1 else not on

    def words(self) -> list[int]:
        return [
            P_MAGIC_WORD,
            self.seed & 0xFFFF_FFFF,
            *_pack(self.ord1, 5, 4),
            *_pack(self.ord2, 5, 4),
            *_pack(self.gap1, 8, 6),
            *_pack(self.gap2, 8, 6),
            *_pack(self.alert_order, 4, 2),
            self.pair[0] | (self.pair[1] << 4) | (self.pair_gap << 8),
            self.akind[0] | (self.akind[1] << 4) | (self.akind[2] << 8) | (self.akind[3] << 12),
            sum(v << (3 * i) for i, v in enumerate(self.native_order)),
            self.mask1,
            sum(v << (2 * i) for i, v in enumerate(self.gw_cell)),
            *_pack(self.gw_order, 4, 2),
            self.clr_x,
            self.ext[0] | (self.ext[1] << 8) | (self.ext[2] << 16),
            meip_idle_mask_words()[0],
            meip_idle_mask_words()[1],
            HOLD_CLK,
            SETTLE_CLK,
            FILL_MAX,
            self.l2e,
            self.t17_hold | (self.t17_level_first << 16),
        ]

    def cell(self, src: int) -> str:
        return CELLS[self.gw_cell[GW_SRCS.index(src)]]


def idle_unstated_line(vec: int | None = None, words=None) -> str:
    """``INFO-IDLE-UNSTATED LOG ...`` without source 39, which CHK-SRC39 grades."""
    vals = idle_unstated_values(vec, words)
    vals.pop(f"src{SRC_POOL_ERR}")
    return "INFO-IDLE-UNSTATED LOG " + " ".join(f"{k}={v}" for k, v in vals.items())


def _value_bits(sig) -> tuple[int, int]:
    """(value with X/Z read as 0, mask of the X/Z bits) of a vector signal."""
    v = sig.value
    if v.is_resolvable:
        return int(v), 0
    s = getattr(v, "binstr", None)
    s = (s if s is not None else str(v)).strip()
    val = xm = 0
    for c in s:
        val = (val << 1) | (c == "1")
        xm = (xm << 1) | (c not in "01")
    return val, xm


def _hexw(words) -> str:
    return ",".join(f"0x{w:08x}" for w in words)


def _arm_fields(kv) -> tuple[int, int, int, int]:
    return tuple(int(kv[k]) for k in ("meie12", "pri12", "meie33", "pri33"))


@pyuvm.test()
class sep_pic_pending_map_walk_rand_test(sep_base_test):
    """meip pending map, FIFO-empty, alert, gateway and boundary-input contracts of the SEP PIC."""

    required_evidence = (
        "CHK-BASE",
        "CHK-VECTOR",
        "CHK-FIFO-EMPTY",
        "CHK-SPI",
        "CHK-ALERT12",
        "CHK-ALERT-AGG",
        "CHK-ALERT-IDX",
        "CHK-ALERT-IDLE",
        "CHK-ALERT-NONE",
        "CHK-ALERT-NATIVE",
        "CHK-SRC17",
        "CHK-SRC39",
        "CHK-IDLE-BAND",
        "CHK-SLOTLESS",
        "CHK-SRC34",
        "CHK-SRC17-EDGE",
        "CHK-SRC17-LEVEL",
        "CHK-ALERT-MEIP",
        "CHK-MASKED-VISIBLE",
        "CHK-MASKED-CLEAR",
        "CHK-GW-CELL",
        "CHK-GW-EL",
        "CHK-GWCLR-LEVEL",
        "CHK-EDGE-HOLD",
        "CHK-HOLD",
        "CHK-CLR-IDLE",
        "CHK-GWCLR-VALUE",
        "CHK-GW-NONVAC",
        "CHK-EXT-IN",
        "CHK-EXT-ALL",
        "CHK-KM-ERR-SRC",
        "CHK-GW-L2E",
        "CHK-PIC-CRYPTO-ALERT-HOLD",
        "CHK-RAS-CRYPTO_ALERT-EDN-FAULT",
        "CHK-EDN-FAULT-RESET-CLEAR",
        *(f"CHK-RAS-{f.upper()}-{h}" for f, halves in RAS_HALVES.items() for h in halves),
        f"CHK-RAS-{RAS_POOL_ERR.upper()}-IDLE",
        "CHK-FW-IDENTITY",
        "CHK-FW-MBX-PASS",
    )

    # The CPU owns the CPU-LSU port; the leaf drives no bus master.
    build_env = False

    def build_phase(self) -> None:
        super().build_phase()
        self.sb = SepBootScoreboard("sb", self)

    # ---- logging ----
    def _pass(self, name: str, text: str) -> None:
        self.logger.info("%s PASS seed=%d %s", name, self.wc.seed, text)
        self.n_pass[name] += 1

    def _check(self, ok: bool, name: str, text: str) -> None:
        assert ok, f"{name} FAIL seed={self.wc.seed} {text}"
        self._pass(name, text)

    # ---- host requests ----
    def _on_mark(self, kv: dict) -> None:
        tag = kv["t"]
        self.marks[tag] = (
            self.w.mark(),
            self.wa.mark(),
            self.w.level("b11"),
            self.w.level("b32"),
            self.wv.mark(),
            (self.wr.mark(), {f: self.wr.level(f) for f in RAS_FIELDS}),
        )

    async def _req_mark(self, kv: dict) -> None:
        self._on_mark(kv)

    async def _req_vec(self, kv: dict) -> None:
        vec, xm = _value_bits(self.dut.sep_internal_interrupts_probe_o)
        spi, sxm = _value_bits(self.dut.sep_io_spi_irq_w)
        tag = kv["t"]
        self.vecs[tag] = (vec, xm, spi, sxm)
        self.vec_marks[tag] = self.w.mark()
        if tag not in self.marks:
            self._on_mark(kv)

    async def _drive_stall(self, ip: str, kv: dict) -> None:
        self.logger.info("INFO-STALL-DRIVE LOG ip=%s on=%d", ip, int(kv["on"]))
        await RisingEdge(self.dut.clk_i)
        getattr(self.dut, f"{ip}_fifo_drain_stall_i").value = 1 if kv["on"] else 0

    async def _req_stall(self, kv: dict) -> None:
        await self._drive_stall("hmac", kv)

    async def _req_kstall(self, kv: dict) -> None:
        await self._drive_stall("kmac", kv)

    async def _req_ext(self, kv: dict) -> None:
        step = int(kv["step"])
        b1, b2, b3 = self.wc.ext
        mask = {0: 1 << b1, 2: (1 << b2) | (1 << b3), 4: 1 << b1}.get(step, 0)
        if step == 6:
            mask = (1 << self.wc.ext_width) - 1
        if step >= WALK_STEP0 and (step - WALK_STEP0) % 2 == 0:
            bit = WALK_BITS[(step - WALK_STEP0) // 2]
            mask = 1 << bit
            if self.neg_ext == "pair":
                mask |= 1 << ((bit + 1) % self.wc.ext_width)
        await RisingEdge(self.dut.clk_i)
        self.dut.sep_ext_interrupts_i.value = mask
        self.logger.info("INFO-EXT-DRIVE LOG step=%d mask=0x%x", step, mask)

    async def _req_dinj(self, kv: dict) -> None:
        clk = self.dut.clk_i
        await RisingEdge(clk)
        if kv["t"] != "on":
            self.dut.dma_alert_inject_i.value = 0
            self.dinj_on = False
            self._on_mark({"t": "di1"})
            return
        self.dut.dma_alert_inject_val_i.value = self.wc.dinj_val
        self.dut.dma_alert_inject_i.value = 1
        self.dinj_on = True
        self._on_mark({"t": "di0"})
        pair = self.dut.dma_alert_rx_probe_o
        want = 0b11 if self.wc.dinj_val else 0b00
        while True:
            await RisingEdge(clk)
            await ReadOnly()
            if not self.dinj_on:
                return
            self.dinj_clk += 1
            inj, pv = self.dut.dma_alert_inject_i.value, pair.value
            if inj.is_resolvable and int(inj) == 1 and pv.is_resolvable and int(pv) == want:
                if self.dinj_forced == 0:
                    self.dinj_first_ras_clk = self.wr.clk
                self.dinj_forced += 1
            elif self.dinj_forced:
                self.dinj_lapse += 1

    async def _req_trng(self, kv: dict) -> None:
        """Drive ``ext_trng_irq_i``: a pulse of the drawn width, or the level 1 or 0."""
        clk, pin, t = self.dut.clk_i, self.dut.ext_trng_irq_drive_i, kv["t"]
        await RisingEdge(clk)
        self.t17_marks[t] = self.wv.mark()
        pin.value = 0 if t == "off" else 1
        if t == "pulse":
            await ClockCycles(clk, self.wc.t17_width)
            pin.value = 0

    async def _req_race(self, kv: dict) -> None:
        """Time a one-clock pulse of boundary bit b1 against the next meigwclr write.

        Clock n is the n-th rising edge after the request line. Attempt
        RACE_CALIB records the clock of the write; attempt i > RACE_CALIB drives
        the pin to 1 on clock d + RACE_OFFSETS[i - RACE_CALIB - 1] only, d being
        that write clock. Attempt 0 drives nothing.
        """
        clk, pin, wsig = self.dut.clk_i, self.dut.sep_ext_interrupts_i, self.dut.pic_wr_probe_o
        i, src = int(kv["i"]), int(kv["src"])
        bit = 1 << self.wc.ext[0]
        off = GWCLR1_OFF + (src - 1) * GWCLR_STRIDE
        target = None
        if i > RACE_CALIB and self.race_d is not None:
            target = self.race_d + RACE_OFFSETS[i - RACE_CALIB - 1]
        pulse = wr = None
        n = 0
        while n < RACE_BOUND:
            await RisingEdge(clk)
            n += 1
            if n == target:
                pin.value = bit
            elif target is not None and n == target + 1:
                pin.value = 0
            await ReadOnly()
            pv = pin.value
            if pulse is None and pv.is_resolvable and int(pv) & bit:
                pulse = n
            w = wsig.value
            if wr is None and w.is_resolvable and (int(w) >> 15) & 1 and (int(w) & 0x7FFF) == off:
                wr = n
            if wr is not None and (target is None or n > target):
                break
        if n == target:
            await RisingEdge(clk)
            pin.value = 0
        if i == RACE_CALIB:
            self.race_d = wr
        self.race.append((i, src, target, pulse, wr))

    async def _req_win(self, kv: dict) -> None:
        op = next(k for k in kv if k in ("aes", "otp", "lcc"))
        if kv[op]:
            bits = {f"v{i}": i for i in range(NUM_VEC)}
            self.slot_watch[op] = SepBitWatch(
                self.dut.sep_internal_interrupts_probe_o, bits, name=f"vec_{op}"
            ).start()
            return
        w = self.slot_watch[op]
        ctrl = f"v{vec_bit(SRC_CTRL)}"
        close = w.mark()
        rec = (
            w.clk,
            {i: len(w.bits[f"v{i}"].rises) + len(w.bits[f"v{i}"].falls) for i in range(NUM_VEC)},
            w.bits[ctrl].high_clocks,
        )
        # The watcher starts once per window, so a sample after the close mark
        # shows that it sampled every clock from the open to the close.
        await RisingEdge(self.dut.clk_i)
        await RisingEdge(self.dut.clk_i)
        try:
            w.high_clocks_since(close, ctrl)
            live = "live"
        except AssertionError as exc:
            live = f"{exc}"
        await w.stop()
        self.slot_rec[op] = (*rec, live)

    async def _rd_tap(self) -> None:
        """Copies of the PIC read data at every PIC read (pic_rd_data_probe_o).

        Each copy also carries the source vector (``sep_internal_interrupts_probe_o``)
        and the ``vec_all`` watcher clock of the same sample.
        """
        sig, vec = self.dut.pic_rd_data_probe_o, self.dut.sep_internal_interrupts_probe_o
        while True:
            await RisingEdge(self.dut.clk_i)
            await ReadOnly()
            val, xm = _value_bits(sig)
            if (val >> 47) & 1 and not (xm >> 47) & 1:
                self.rd_caps.append(
                    (
                        len(self.con.lines),
                        (val >> 32) & 0x7FFF,
                        val & 0xFFFF_FFFF,
                        xm & 0xFFFF_FFFF,
                        _value_bits(vec),
                        self.wv.clk,
                    )
                )

    async def _pool_err_tap(self) -> None:
        """Per clock: ``STATUS.pool_error``, vector bit 38 and the ``entropy_pool_err`` level.

        Vector bit 38 and the RAS level are counted only on clocks where
        ``pool_error`` reads 0; a clock with ``pool_error`` X or 1 is counted
        apart, and CTRL-POOL-ERROR fails on it. Clocks with ``rst_ni`` low are
        counted apart and not graded. The tap starts before the first reset
        release, so its first graded clock is the release clock, and runs
        through the EDN adapter fault legs. ``pre_release`` counts the clocks
        with ``rst_ni`` low before that release.
        """
        status = self.pool_status
        rst_ni = self.dut.rst_ni
        vec = self.dut.sep_internal_interrupts_probe_o
        ras = self.dut.sep_ras_probe_o
        vb, rb = vec_bit(SRC_POOL_ERR), ras_bit(RAS_POOL_ERR)
        pe = self.pool_err
        while True:
            await RisingEdge(self.dut.clk_i)
            await ReadOnly()
            rst, rstx = _value_bits(rst_ni)
            if not rst & ~rstx & 1:
                pe["rst_low"] += 1
                pe["pre_release"] += int(not pe["released"])
                continue
            pe["released"] = 1
            st, sxm = _value_bits(status)
            if sxm & POOL_ERROR:
                pe["pool_error_x"] += 1
                continue
            if st & POOL_ERROR:
                pe["pool_error_1"] += 1
                continue
            pe["clk"] += 1
            v, vxm = _value_bits(vec)
            r, rxm = _value_bits(ras)
            pe["src39_high"] += (v >> vb) & 1
            pe["src39_x"] += (vxm >> vb) & 1
            pe["ras_high"] += (r >> rb) & 1
            pe["ras_x"] += (rxm >> rb) & 1

    def _chk_pool_err_idle(self) -> None:
        """CTRL-POOL-ERROR, CHK-RAS-ENTROPY_POOL_ERR-IDLE and CHK-SRC39."""
        pe = self.pool_err
        ctrl = (
            f"pool_error0_clk={pe['clk']} pool_error1_clk={pe['pool_error_1']} "
            f"pool_error_x_clk={pe['pool_error_x']} rst_low_clk={pe['rst_low']} "
            f"pre_release_clk={pe['pre_release']}"
        )
        if pe["pre_release"] == 0 or pe["clk"] == 0 or pe["pool_error_x"] or pe["pool_error_1"]:
            raise AssertionError(f"CTRL-POOL-ERROR FAIL seed={self.wc.seed} {ctrl}")
        self.logger.info("CTRL-POOL-ERROR seed=%d %s", self.wc.seed, ctrl)
        self._ras(
            pe["ras_high"] == 0 and pe["ras_x"] == 0,
            RAS_POOL_ERR,
            "IDLE",
            window="release..end",
            pool_error0_clk=pe["clk"],
            high_clk=pe["ras_high"],
            x_clk=pe["ras_x"],
        )
        self._check(
            pe["src39_high"] == 0 and pe["src39_x"] == 0,
            "CHK-SRC39",
            f"window=release..end pool_error0_clk={pe['clk']} "
            f"vec_bit{vec_bit(SRC_POOL_ERR)}_high_clk={pe['src39_high']} "
            f"vec_bit{vec_bit(SRC_POOL_ERR)}_x_clk={pe['src39_x']}",
        )

    async def _gwclr_tap(self) -> None:
        """Count the PIC writes at each meigwclr entry on ``pic_wr_probe_o``, one per clock."""
        sig = self.dut.pic_wr_probe_o
        while True:
            await RisingEdge(self.dut.clk_i)
            await ReadOnly()
            v = sig.value
            if not v.is_resolvable or not (int(v) >> 15) & 1:
                continue
            off = (int(v) & 0x7FFF) - GWCLR1_OFF
            if 0 <= off and off % GWCLR_STRIDE == 0:
                self.gwclr_bus[off // GWCLR_STRIDE + 1] += 1

    # ---- record helpers ----
    def _lines(self, prefix: str) -> list[tuple[int, dict]]:
        out = []
        for i, (_c, t) in enumerate(self.con.lines):
            if t.startswith(prefix + " ") or t == prefix:
                out.append((i, parse_kv(t[len(prefix) :])))
        return out

    def _meip(self, tag: str) -> tuple[int, list[int]]:
        hits = [(i, kv) for i, kv in self._lines("MEIP") if kv.get("t") == tag]
        assert len(hits) == 1, f"expected one 'MEIP t={tag}' line, got {len(hits)}"
        i, kv = hits[0]
        return i, [kv[f"w{k}"] for k in range(MEIP_WORDS)]

    def _taps(self, line_idx: int) -> dict[int, tuple[int, int]]:
        """The last PIC read-data copy per meip word before console line ``line_idx``."""
        out: dict[int, tuple[int, int]] = {}
        for li, addr, data, xm, *_ in self.rd_caps:
            if li == line_idx and MEIP0_OFF <= addr < MEIP0_OFF + MEIP_STRIDE * MEIP_WORDS:
                out[(addr - MEIP0_OFF) // MEIP_STRIDE] = (data, xm)
        return out

    def _mark(self, tag: str):
        assert tag in self.marks, f"no host mark '{tag}' (firmware REQ missing)"
        return self.marks[tag]

    def _live(self, watch: int, t0: str, t1: str, bit: str):
        """The marks of ``t0`` and ``t1`` on one watcher, with its record live between them.

        Each watcher starts once, so a sample after the closing mark shows that it
        sampled every clock from ``t0`` to ``t1``; the query raises otherwise.
        """
        w = (self.w, self.wa)[watch]
        m0, m1 = self._mark(t0)[watch], self._mark(t1)[watch]
        assert m0.clk <= m1.clk, f"marks {t0}/{t1} out of order on {w.name}"
        w.high_clocks_since(m0, bit)
        w.high_clocks_since(m1, bit)
        return m0, m1

    def _high(self, t0: str, t1: str, bit: str, watch: int = 0) -> int:
        m0, m1 = self._live(watch, t0, t1, bit)
        return m1.high[bit] - m0.high[bit]

    def _vec(self, tag: str) -> tuple[int, int, int, int]:
        assert tag in self.vecs, f"no vector sample '{tag}' (firmware REQ missing)"
        return self.vecs[tag]

    @staticmethod
    def _four_state() -> bool:
        return "vcs" in str(getattr(cocotb, "SIM_NAME", "") or "").lower()

    def _vec_bit_x(self, tag: str, b: int) -> tuple[int, bool, str]:
        """(bit b of vector sample ``tag``, X-free on that bit, log text).

        On a 4-state simulator an X or Z on the bit is not X-free, so a check that
        expects 0 cannot pass on an X read as 0. A 2-state simulator logs ``na``.
        """
        v, xm, _, _ = self._vec(tag)
        bit, xb = (v >> b) & 1, (xm >> b) & 1
        if not self._four_state():
            return bit, True, "na"
        return bit, xb == 0, str(xb)

    # ---- checks ----
    def _exp_srcs(self, pas: int) -> set[int]:
        srcs = set(ALWAYS) | {s for s in DRAWN if self.wc.enabled(s, pas)}
        if pas == 1:
            srcs |= {SRC_HMAC_FIFO_EMPTY, SRC_KMAC_FIFO_EMPTY}
        return srcs

    def _ctrl_map_state(self) -> None:
        """CTRL-MAP-STATE: each event source's INTR_TEST write set its INTR_STATE bit."""
        for pas in (1, 2):
            recs = [kv for _, kv in self._lines("CTRL-MAP-STATE") if int(kv["p"]) == pas]
            got = {int(kv["src"]): int(kv["state"]) for kv in recs}
            if sorted(got) != sorted(DRAWN) or len(recs) != len(DRAWN):
                raise AssertionError(
                    f"CTRL-MISSING CTRL-MAP-STATE pass={pas} srcs={sorted(got)} want={sorted(DRAWN)}"
                )
            low = sorted(src for src, st in got.items() if st != 1)
            assert not low, (
                f"CTRL-MISSING CTRL-MAP-STATE seed={self.wc.seed} pass={pas} state0={low}"
            )

    def _chk_vector(self) -> None:
        self._ctrl_map_state()
        for pas in (1, 2):
            tag = f"p{pas}"
            _, got = self._meip(tag)
            srcs = self._exp_srcs(pas)
            exp = meip_words(srcs)
            gm, em = meip_masked(got), meip_masked(exp)
            h11 = self._high_between(tag, "b11")
            h32 = self._high_between(tag, "b32")
            self.logger.info(idle_unstated_line(words=got))
            self._check(
                gm == em and h11 > 0 and h32 > 0,
                "CHK-VECTOR",
                f"cell=pass{pas} drawn={','.join(str(s) for s in sorted(srcs))} meip0=0x{got[0]:08x} "
                f"meip1=0x{got[1]:08x} exp0=0x{exp[0]:08x} exp1=0x{exp[1]:08x} "
                f"meip2_7={_hexw(got[2:])} src12_high_clk={h11} src33_high_clk={h32}",
            )
            # Control: the level-source vector feeding the PIC equals the
            # expected OR vector, so a meip compare is not met by a dead line.
            vec, xm, _, _ = self._vec(tag)
            lvl_mask = VEC_GRADED & ~vec_mask(PULSE)
            exp_vec = vec_mask(srcs - set(PULSE)) & lvl_mask
            body = (
                f"pass={pas} probe_equal={int((vec & lvl_mask) == exp_vec)} vec=0x{vec:011x} "
                f"exp=0x{exp_vec:011x} mask=0x{lvl_mask:011x} xz=0x{xm:x}"
            )
            if (vec & lvl_mask) != exp_vec or xm & lvl_mask:
                raise AssertionError(f"CTRL-MISSING CTRL-VECTOR seed={self.wc.seed} {body}")
            self.logger.info("CTRL-VECTOR LOG %s", body)
        # Single-source reads: each source alone sets its own bit and no other
        # bit of meip[0] and meip[1], so a swap or an extra mapping fails.
        singles = [kv for _, kv in self._lines("SINGLE")]
        order = [int(kv["src"]) for kv in singles]
        want_order = [MAP[i] for i in self.wc.ord1 if MAP[i] in SINGLE_SRCS]
        assert order == want_order, f"single-source walk ran {order}, drawn {want_order}"
        idle = meip_idle_mask_words()
        for kv in singles:
            src = int(kv["src"])
            got = (kv["meip0"], kv["meip1"])
            exp = meip_words([src])[:2]
            gm = tuple(g & ~m & 0xFFFF_FFFF for g, m in zip(got, idle[:2], strict=True))
            self._check(
                gm == tuple(exp),
                "CHK-VECTOR",
                f"cell=single src={src} meip0=0x{got[0]:08x} meip1=0x{got[1]:08x} "
                f"exp0=0x{exp[0]:08x} exp1=0x{exp[1]:08x} "
                f"rsvd_idle=0x{got[0] & idle[0]:08x},0x{got[1] & idle[1]:08x}",
            )
        # No spec states the shape of a source line over the single-source
        # walk; the source 33 pulse per crypto alert is graded by CHK-ALERT-AGG.
        m0, m1 = self._mark("s0")[4], self._mark("s1")[4]
        for kv in singles:
            src = int(kv["src"])
            bit = f"v{vec_bit(src)}"
            self.wv.high_clocks_since(m1, bit)
            high = m1.high[bit] - m0.high[bit]
            rises = m1.rises[bit] - m0.rises[bit]
            self.logger.info(
                "INFO-SRC-SHAPE LOG src=%d high_clk=%d rises=%d shape=%s",
                src,
                high,
                rises,
                "pulse" if high == rises else "level",
            )

    def _high_between(self, tag: str, bit: str) -> int:
        """High clocks of ``bit`` from the mark ``tag`` to the vector sample of the same tag."""
        m0 = self._mark(tag)[0]
        assert tag in self.vec_marks, f"no vector sample '{tag}' (firmware REQ missing)"
        m1 = self.vec_marks[tag]
        return m1.high[bit] - m0.high[bit]

    def _chk_base(self) -> None:
        four_state = self._four_state()
        # Control of the meip X part: the tap equals the firmware word at the map-pass reads.
        ctrl_reads = ctrl_match = ctrl_nonzero = 0
        for tag in ("p1", "p2"):
            li, words = self._meip(tag)
            taps = self._taps(li)
            for w in range(MEIP_WORDS):
                ctrl_reads += 1
                if w in taps and taps[w][1] == 0 and taps[w][0] == words[w]:
                    ctrl_match += 1
                    ctrl_nonzero += int(words[w] != 0)
        li0, base = self._meip("reset")
        base_m = meip_masked(base)
        for when, tag in (("reset", "reset"), ("map_release", "r1"), ("map_release", "r2"),
                          ("final", "final")):  # fmt: skip
            li, words = self._meip(tag)
            vec, xm, _, _ = self._vec(tag)
            band = boundary_pending(words)
            wm = meip_masked(words)
            self.logger.info(idle_unstated_line(vec=vec))
            self.logger.info(idle_unstated_line(words=words))
            ok = (vec & VEC_GRADED) == 0 and not band and all(w == 0 for w in wm) and wm == base_m
            text = (
                f"when={when} tag={tag} vec_masked=0x{vec & VEC_GRADED:011x} band_zero={int(not band)} "
                f"meip={_hexw(words)} meip_masked_equal_baseline={int(wm == base_m)} "
                f"vec_x_free={int(xm == 0) if four_state else 'na'}"
            )
            if four_state:
                ok = ok and xm == 0
            if when == "reset":
                taps = self._taps(li0)
                x_seen = sum(1 for d, x in taps.values() if x)
                text += (
                    f" meip_reads={len(taps)} x_seen={x_seen if four_state else 'na'} "
                    f"ctrl_reads={ctrl_reads} ctrl_match={ctrl_match} ctrl_nonzero={ctrl_nonzero}"
                )
                ok = (
                    ok and len(taps) == MEIP_WORDS and ctrl_match == ctrl_reads and ctrl_nonzero > 0
                )
                if four_state:
                    ok = ok and x_seen == 0
            self._check(ok, "CHK-BASE", text)

    def _chk_fifo_empty(self) -> None:
        fills = {kv["ip"]: kv for _, kv in self._lines("FILL")}
        fes = {kv["ip"]: kv for _, kv in self._lines("FE")}
        for ip, src in (("hmac", SRC_HMAC_FIFO_EMPTY), ("kmac", SRC_KMAC_FIFO_EMPTY)):
            f, fe = fills[ip], fes[ip]
            b = vec_bit(src)
            v0, x0_ok, x0_txt = self._vec_bit_x(f"fe{ip[0]}0", b)
            v1, x1_ok, x1_txt = self._vec_bit_x(f"fe{ip[0]}1", b)
            text = (
                f"ip={ip} src={src} exp_before=1 meip_before={fe['meip_before']} vec_before={v0} "
                f"exp_after=0 meip_after={fe['meip_after']} vec_after={v1} fill_writes={f['writes']} "
                f"fifo_full={f['full']} fifo_empty={f['empty']} "
                f"vec_before_x={x0_txt} vec_after_x={x1_txt}"
            )
            ok = (
                int(f["full"]) == 1
                and int(f["empty"]) == 1
                and int(fe["meip_before"]) == 1
                and v0 == 1
                and int(fe["meip_after"]) == 0
                and v1 == 0
                and x0_ok
                and x1_ok
            )
            if ip == "kmac":
                ok = ok and bool(f["intr_state"] & KMAC_FE_STATE)
                text += f" intr_state=0x{f['intr_state']:08x}"
            # The other map sources stay asserted across the enable clear, so
            # meip[0] and meip[1] change only in the bit of this source.
            idle = meip_idle_mask_words()
            diff = [
                (fe[f"w{k}_before"] ^ fe[f"w{k}_after"]) & ~idle[k] & 0xFFFF_FFFF for k in (0, 1)
            ]
            own = meip_words([src])[:2]
            ok = ok and diff == own
            text += (
                f" w0_before=0x{fe['w0_before']:08x} w0_after=0x{fe['w0_after']:08x} "
                f"w1_before=0x{fe['w1_before']:08x} w1_after=0x{fe['w1_after']:08x} "
                f"diff=0x{diff[0]:08x},0x{diff[1]:08x} exp_diff=0x{own[0]:08x},0x{own[1]:08x}"
            )
            self._check(ok, "CHK-FIFO-EMPTY", text)

    def _chk_spi(self) -> None:
        b = vec_bit(SRC_SPI)
        _, _, i1, ix1 = self._vec("spi1")
        _, _, i0, ix0 = self._vec("spi0")
        b1, x1_ok, x1_txt = self._vec_bit_x("spi1", b)
        b0, x0_ok, x0_txt = self._vec_bit_x("spi0", b)
        self._check(
            b1 == 1 and i1 == 1 and b0 == 0 and i0 == 0 and not (ix1 or ix0) and x1_ok and x0_ok,
            "CHK-SPI",
            f"cause=error bit13={b1} port_irq={i1} after_w1c_bit13={b0} after_w1c_port_irq={i0} "
            f"bit13_x={x1_txt} after_w1c_bit13_x={x0_txt}",
        )

    def _alert_idx(self, t0: str, t1: str) -> set[int]:
        m0, m1 = self._live(1, t0, t1, "a0")
        return {
            i
            for i in range(N_ALERT_IDX)
            if m1.high[f"a{i}"] - m0.high[f"a{i}"] > 0 or m1.rises[f"a{i}"] - m0.rises[f"a{i}"] > 0
        }

    def _chk_alerts(self) -> int:
        ctrl = 0
        for k in self.wc.alert_order:
            blk, kind, (lo, hi) = ALERTS[k]
            q, w, e = f"aq{k}", f"aw{k}", f"ae{k}"
            pre = self._high(q, w, "b32")
            pre_lvl = self._mark(w)[3]
            hc = self._high(w, e, "b32")
            back = self._mark(e)[3]
            ctrl += hc
            self._check(
                pre == 0 and pre_lvl == 0 and hc > 0 and back == 0,
                "CHK-ALERT-AGG",
                f"block={blk} kind={kind} pic33_high_cycles={hc} pre_window_high={pre} back={back}",
            )
            idx = self._alert_idx(w, e)
            pv = sum(1 << i for i in idx)
            self._check(
                len(idx) == 1 and lo <= min(idx) <= hi,
                "CHK-ALERT-IDX",
                f"block={blk} kind={kind} idx={','.join(map(str, sorted(idx))) or 'none'} "
                f"range={lo}-{hi} pulse_vector=0x{pv:03x}",
            )
        # Source 33 is an edge gateway: its pending bit holds after the alert
        # pulse until the meigwclr write that follows each read.
        alerts = [kv for _, kv in self._lines("ALERT")]
        pre_bits = [(kv["pre1"] >> 1) & 1 for kv in alerts]
        bits = [(kv["meip1"] >> 1) & 1 for kv in alerts]
        kinds = [int(kv["k"]) for kv in alerts]
        self._check(
            kinds == list(self.wc.alert_order) and not any(pre_bits) and all(bits),
            "CHK-ALERT-MEIP",
            f"kinds={','.join(map(str, kinds))} before_bit1={','.join(map(str, pre_bits))} want=0 "
            f"meip1_bit1={','.join(map(str, bits))} want=1",
        )
        # Pair trial.
        k1, k2 = self.wc.pair
        hc = self._high("pr0", "pr1", "b32")
        idx = self._alert_idx("pr0", "pr1")
        r1, r2 = ALERTS[k1][2], ALERTS[k2][2]
        in1 = [i for i in idx if r1[0] <= i <= r1[1]]
        in2 = [i for i in idx if r2[0] <= i <= r2[1]]
        self._check(
            hc > 0 and len(idx) == 2 and len(in1) == 1 and len(in2) == 1,
            "CHK-ALERT-IDX",
            f"pair={ALERTS[k1][0]}.{ALERTS[k1][1]}+{ALERTS[k2][0]}.{ALERTS[k2][1]} "
            f"drawn_gap={self.wc.pair_gap} idx={','.join(map(str, sorted(idx)))} "
            f"ranges={r1[0]}-{r1[1]},{r2[0]}-{r2[1]} pic33_high_cycles={hc}",
        )
        # No-write window.
        nw = self._high("nw0", "nw1", "b32")
        self._check(
            nw == 0 and ctrl > 0,
            "CHK-ALERT-NONE",
            f"pic33_high_cycles={nw} ctrl_high_cycles={ctrl}",
        )
        # Native errors.
        for n in self.wc.native_order:
            src, blk, kind = NATIVE[n]
            own = (self._vec(f"nb{src}")[0] >> vec_bit(src)) & 1
            p33 = self._high(f"na{src}", f"nb{src}", "b32")
            c33 = self._high(f"nb{src}", f"nc{src}", "b32")
            key = "native_src" if kind == "native" else "src"
            self._check(
                own == 1 and p33 == 0 and c33 > 0,
                "CHK-ALERT-NATIVE",
                f"block={blk} kind={kind} {key}={src} native_bit={own} pic33_high_cycles={p33} "
                f"ctrl_alert_cycles={c33}",
            )
        # DMA alert on source 12.
        pre = self._high("d0", "d1", "b11")
        pre_lvl = self._mark("d1")[2]
        hc = self._high("d1", "d2", "b11")
        rises = self.w.rise_clks_since(self._mark("d1")[0], "b11")
        lat = (rises[0] - self._mark("d1")[0].clk) if rises else -1
        shape = "pulse" if self._mark("d2")[2] == 0 else "level"
        self.logger.info(
            "INFO-SRC-SHAPE LOG src=12 kind=dma_alert high_clk=%d shape=%s latency_clk=%d",
            hc,
            shape,
            lat,
        )
        self._check(
            pre == 0 and pre_lvl == 0 and hc > 0,
            "CHK-ALERT12",
            f"pre_window_src12={pre} src12_high_cycles={hc}",
        )
        return ctrl

    def _chk_idle(self, ctrl: int) -> None:
        st = {kv["when"]: kv for _, kv in self._lines("IDLE-STATUS")}
        busy = {}
        for when in ("before", "after"):
            s = st[when]
            busy[when] = (
                int(not (s["hmac"] & HMAC_IDLE))
                + int(not (s["kmac"] & KMAC_IDLE))
                + int(s["otbn"] == OTBN_BUSY_EXECUTE)
            )
        hc = self._high("ia", "ie", "b32")
        aes_busy = int(not (st["before"]["aes"] & AES_IDLE))
        # Each done line rises in the window: the window covers native engine interrupts.
        m0, m1 = self._mark("ia")[4], self._mark("ie")[4]
        rises = {}
        for src in IDLE_DONE_SRCS:
            bit = f"v{vec_bit(src)}"
            self.wv.high_clocks_since(m1, bit)
            rises[src] = m1.rises[bit] - m0.rises[bit]
        self._check(
            hc == 0 and busy["before"] == 3 and busy["after"] == 3 and all(rises.values()),
            "CHK-ALERT-IDLE",
            f"pic33_high_cycles={hc} engines_busy={busy['before']} engines_busy_after={busy['after']} "
            f"done_rises={','.join(f'src{s}:{n}' for s, n in rises.items())} "
            f"aes_busy={aes_busy} ctrl_high_cycles={ctrl} window_clk={m1.clk - m0.clk} "
            f"status_before=hmac:0x{st['before']['hmac']:x},kmac:0x{st['before']['kmac']:x},"
            f"otbn:0x{st['before']['otbn']:x}",
        )

    def _ctrl_band_arm(self) -> None:
        """CTRL-BAND-ARM: ``meie`` and ``meipl`` of source 17 and of the band read back 1."""
        recs = [kv for _, kv in self._lines("CTRL-BAND-ARM")]
        got = [tuple(int(kv[k]) for k in ("src17", "band", "band_n")) for kv in recs]
        n = LAST_SRC - FIRST_BAND + 1
        if got != [(1, n, n)]:
            raise AssertionError(
                f"CTRL-MISSING BAND-ARM seed={self.wc.seed} src17,band,band_n={got} "
                f"want=[(1, {n}, {n})]"
            )

    def _chk_ctrl_window(self) -> None:
        self._ctrl_band_arm()
        _, words = self._meip("ctrl")
        live = (words[0] >> SRC_CTRL) & 1
        b17v, b17x_ok, b17x_txt = self._vec_bit_x("ctrl", vec_bit(SRC_TIED))
        b17m = (words[0] >> SRC_TIED) & 1
        self.logger.info(idle_unstated_line(words=words))
        self._check(
            live == 1 and b17v == 0 and b17m == 0 and b17x_ok,
            "CHK-SRC17",
            f"live_src={SRC_CTRL} live_bit={live} bit17={b17m} vec_bit16={b17v} vec_bit16_x={b17x_txt}",
        )
        band = boundary_pending(words)
        hi1 = words[1] >> (FIRST_BAND - 32)
        self._check(
            live == 1 and not band,
            "CHK-IDLE-BAND",
            f"live_src={SRC_CTRL} live_bit={live} meip1_hi=0x{hi1:x} meip2_7={_hexw(words[2:])}",
        )

    def _chk_slotless(self) -> None:
        q = [kv for _, kv in self._lines("CTRL-QUIET")]
        assert q, "no CTRL-QUIET record"
        en = q[0]
        cleared = int(
            all(en[f"en_{ip}"] == 0 for ip in ("hmac", "kmac", "edn", "otbn", "spi"))
            and en["en_csrng"] == _CSRNG_EN_CTRL
        )
        idle_bits = {vec_bit(s) for s in EXCLUDED_IDLE_SOURCES}
        src34 = vec_bit(34)
        ctrl_bit = vec_bit(SRC_CTRL)
        for op in ("aes", "otp", "lcc"):
            assert op in self.slot_rec, f"no slotless window for {op}"
            clks, changes, ctrl_high, live = self.slot_rec[op]
            assert live == "live", f"CHK-SLOTLESS FAIL op={op} watcher not live at close: {live}"
            masked = set(idle_bits)
            if op == "otp":
                masked.add(src34)
                src34_changes = changes[src34]
            other = sum(n for i, n in changes.items() if i not in masked)
            text = (
                f"op={op} ctrl_src24_high_clk={ctrl_high} window_clk={clks} "
                f"other_bits_changed_clk={other} ip_enables_cleared={cleared}"
            )
            ok = (
                other == 0 and ctrl_high == clks and clks > 0 and cleared == 1
                and changes[ctrl_bit] == 0
            )  # fmt: skip
            if op in ("otp", "lcc"):
                # The reads must complete, so the window is not idle.
                rd_rec = [kv for _, kv in self._lines("CTRL-SLOTLESS-READS")]
                if len(rd_rec) != 1:
                    raise AssertionError(
                        f"CTRL-MISSING SLOTLESS-READS seed={self.wc.seed} records={rd_rec}"
                    )
                text += f" {op}_read=0x{rd_rec[0][op]:08x}"
            if op == "aes":
                # The encryption must also complete, so the window is not idle.
                st = [kv for _, kv in self._lines("CTRL-AES-STATUS")]
                assert len(st) == 1, f"expected one CTRL-AES-STATUS record, got {len(st)}"
                status, cfg_ok = st[0]["status"], int(st[0]["cfg_ok"])
                valid = int(st[0]["valid"])
                out = tuple(st[0][f"out{k}"] for k in range(4))
                ok = (
                    ok and cfg_ok == 1 and valid == 1 and out == AES_C1_OUT
                    and status & AES_DONE_MASK == AES_DONE_WANT
                )  # fmt: skip
                text += (
                    f" aes_status=0x{status:08x} field_mask=0x{AES_DONE_MASK:02x} "
                    f"want=0x{AES_DONE_WANT:02x} cfg_ok={cfg_ok} output_valid={valid} "
                    f"out={_hexw(out)} want_out={_hexw(AES_C1_OUT)}"
                )
            self._check(ok, "CHK-SLOTLESS", text)
        # The OTP read is of the LC_STATE shadow, which ignores its lock bits,
        # so no field lock blocks it and source 34 does not pulse.
        otp = [kv for _, kv in self._lines("CTRL-SLOTLESS-READS")][0]["otp"]
        self._check(
            src34_changes == 0 and otp != LOCKED_RDATA,
            "CHK-SRC34",
            f"op=otp field=LC_STATE vec_bit{src34}_changed_clk={src34_changes} "
            f"otp_read=0x{otp:08x} locked_rdata=0x{LOCKED_RDATA:08x} "
            f"window_clk={self.slot_rec['otp'][0]}",
        )

    def _chk_masked_visible(self) -> None:
        pio = [kv for _, kv in self._lines("CTRL-PICIO")]
        if len(pio) != 1 or int(pio[0]["picio"]) != 1:
            raise AssertionError(
                f"CTRL-MISSING PICIO seed={self.wc.seed} records={pio}: "
                "meip need not report a disabled source"
            )
        mv = [kv for _, kv in self._lines("MASKED")]
        assert len(mv) == 1, f"expected one MASKED line, got {len(mv)}"
        m = mv[0]
        b33, b12 = int(m["meip1_bit1"]), int(m["src12_bit"])
        arm = _arm_fields(m)
        self._check(
            b33 == 1 and b12 == 1 and arm == (0, 0, 0, 0),
            "CHK-MASKED-VISIBLE",
            f"meie12,pri12,meie33,pri33={arm} want=(0, 0, 0, 0) "
            f"meip1_bit1={b33} src12_bit={b12} want=1,1",
        )

    def _ctrl_gwclr_writes(self) -> None:
        """CTRL-GWCLR-WRITES: each meigwclr write of the firmware reaches the PIC.

        Per source, the firmware count of its meigwclr writes equals the write
        count on ``pic_wr_probe_o``, and every source that CHK-CLR-IDLE or
        CHK-GWCLR-LEVEL grades, and source 17, has at least one write, so a
        graded write that never reaches the PIC fails here.
        """
        fw = {int(kv["src"]): int(kv["n"]) for _, kv in self._lines("GWCLR-WR")}
        graded = {s for s in GW_SRCS if self.wc.cell(s) == "LH"}
        graded.add(next(s for s in GW_EVENT if self.wc.cell(s) == "EH"))
        graded.add(SRC_TIED)
        bad = []
        for src in sorted(set(fw) | set(self.gwclr_bus) | graded):
            n_fw, n_bus = fw.get(src, 0), self.gwclr_bus[src]
            ok = n_fw == n_bus and (n_fw > 0 or src not in graded)
            self.logger.info(
                "CTRL-GWCLR-WRITES %s seed=%d src=%d fw=%d bus=%d graded=%d",
                "PASS" if ok else "FAIL",
                self.wc.seed,
                src,
                n_fw,
                n_bus,
                int(src in graded),
            )
            if not ok:
                bad.append(src)
        assert not bad, f"CTRL-GWCLR-WRITES FAIL seed={self.wc.seed} sources={bad}"

    def _chk_gateway(self) -> None:
        gws = {int(kv["src"]): kv for _, kv in self._lines("GW")}
        assert sorted(gws) == sorted(GW_SRCS), f"gateway cells ran for {sorted(gws)}"
        lh_asserted = []
        twin: dict[str, int] = {}
        for src in GW_SRCS:
            kv = gws[src]
            cell = self.wc.cell(src)
            cls = "event" if src in GW_EVENT else "mailbox"
            vals = (int(kv["idle"]), int(kv["asserted"]), int(kv["deasserted"]))
            if cell == "EL":
                self._ctrl_gw_el_input(src)
                # The gateway has no edge detector: the input held low (active)
                # after the clear reads pending, and the latch holds when it rises.
                self._check(
                    vals[:2] == (1, 1),
                    "CHK-GW-EL",
                    f"src={src} class={cls} cfg=0x{kv['cfg']:x} idle={vals[0]} "
                    f"asserted={vals[1]} want_idle=1 want_asserted=1",
                )
                el = (vals[2], int(kv["reasserted"]), int(kv["after_clr2"]))
                self._check(
                    el == (1, 1, 0) and kv["clr_val"] == self.wc.clr_x,
                    "CHK-GW-CELL",
                    f"src={src} class={cls} type=edge pol=low cfg=0x{kv['cfg']:x} "
                    f"after_deassert={el[0]} reasserted={el[1]} after_clr={el[2]} "
                    f"clr_val=0x{kv['clr_val']:08x}",
                )
                continue
            if cell == "LH":
                # A level source keeps no IP bit, so the clear leaves the active
                # input pending.
                # Control: the same meigwclr write drops an edge latched on
                # this source, so the write reaches the source.
                ctl = (int(kv["ectl_latched"]), int(kv["ectl_clr"]))
                self._check(
                    int(kv["lclr"]) == 1 and ctl == (1, 0),
                    "CHK-GWCLR-LEVEL",
                    f"src={src} class={cls} cell=LH lclr={int(kv['lclr'])} want=1 "
                    f"ctl_edge_latched={ctl[0]} ctl_edge_after_clr={ctl[1]} want_ctl=1,0",
                )
            elif cell == "LL":
                self.logger.info(
                    "INFO-GWCLR-LEVEL LOG src=%d cell=LL lclr=%d", src, int(kv["lclr"])
                )
            exp = CELL_MODEL[cell]
            ok = vals == exp
            text = (
                f"src={src} class={cls} type={'edge' if cell[0] == 'E' else 'level'} "
                f"pol={'high' if cell[1] == 'H' else 'low'} cfg=0x{kv['cfg']:x} start={vals[0]} "
                f"asserted={vals[1]} after_deassert={vals[2]}"
            )
            if cell == "EH":
                ok = ok and int(kv["after_clr"]) == 0 and kv["clr_val"] == self.wc.clr_x
                text += f" after_clr={int(kv['after_clr'])} clr_val=0x{kv['clr_val']:08x}"
            if cell == "LH":
                lh_asserted.append(vals[1])
                twin.setdefault(cls, vals[2])
            self._check(ok, "CHK-GW-CELL", text)
        for src in GW_SRCS:
            if self.wc.cell(src) != "EH":
                continue
            cls = "event" if src in GW_EVENT else "mailbox"
            held = int(gws[src]["deasserted"])
            self._check(
                held == 1 and twin.get(cls) == 0,
                "CHK-EDGE-HOLD",
                f"src={src} type=edge held={held} level_twin_dropped={int(twin.get(cls) == 0)} "
                f"twin_class={cls}",
            )
        self._check(
            len(lh_asserted) > 0 and any(a == 1 for a in lh_asserted),
            "CHK-GW-NONVAC",
            f"lh_cells={len(lh_asserted)} asserted_bit={int(any(a == 1 for a in lh_asserted))}",
        )
        # Clear-value corner on the event EH source.
        eh = next(s for s in GW_EVENT if self.wc.cell(s) == "EH")
        clr = [kv for _, kv in self._lines("GWCLR")]
        want = [*CLR_DIRECTED, self.wc.clr_x]
        clr_vals = [kv["v"] for kv in clr]
        clr_held = [int(kv["held"]) for kv in clr]
        clr_after = [int(kv["after"]) for kv in clr]
        self._check(
            clr_vals == want and all(h == 1 for h in clr_held) and all(a == 0 for a in clr_after)
            and all(int(kv["src"]) == eh for kv in clr),
            "CHK-GWCLR-VALUE",
            f"src={eh} values={','.join(f'0x{v:X}' for v in clr_vals)} "
            f"held_before={','.join(map(str, clr_held))} after_clr={','.join(map(str, clr_after))}",
        )  # fmt: skip
        ci = [kv for _, kv in self._lines("CLRIDLE")]
        assert len(ci) == 1, "expected one CLRIDLE line"
        c = ci[0]
        dropped = int(int(gws[eh]["after_clr"]) == 0 and clr_after[-1] == 0)
        self._check(
            int(c["meip_before"]) == 0 and int(c["meip_after"]) == 0 and c["clr_val"] == self.wc.clr_x
            and dropped == 1,
            "CHK-CLR-IDLE",
            f"src={eh} type=edge meip_before={int(c['meip_before'])} clr_val=0x{c['clr_val']:08x} "
            f"meip_after={int(c['meip_after'])} ctrl_held_dropped={dropped}",
        )  # fmt: skip
        hd = [kv for _, kv in self._lines("HOLD")]
        assert len(hd) == 1, "expected one HOLD line"
        h = hd[0]
        lh = next(s for s in GW_EVENT if self.wc.cell(s) == "LH")
        self._check(
            int(h["src"]) == lh and int(h["meip"]) == 1 and int(h["after_ip_clear"]) == 0,
            "CHK-HOLD",
            f"src={lh} meip={int(h['meip'])} after_ip_clear={int(h['after_ip_clear'])} "
            f"line_high_clk={self.level_hold_clk}",
        )

    def _chk_ext(self) -> None:
        _, base = self._meip("ext_base")
        base_a = assigned_masked(base)
        ok0 = (base[0] >> SRC_CTRL) & 1 == 1 and not boundary_pending(base)
        b1, b2, b3 = self.wc.ext
        for n, ton, toff, drive in ((1, "ext1", "ext1r", (b1,)), (2, "ext2", "ext2r", (b2, b3))):
            _, on = self._meip(ton)
            _, off = self._meip(toff)
            pend = boundary_pending(on)
            rel = boundary_pending(off)
            same = assigned_masked(on) == base_a and assigned_masked(off) == base_a
            live = all((w[0] >> SRC_CTRL) & 1 for w in (base, on, off))
            want = ext_sources(drive)
            self._check(
                ok0 and pend == want and same and not rel and live,
                "CHK-EXT-IN",
                f"cell={ton} bits_asserted={n} drive_bits={sorted(drive)} pending_sources={pend} "
                f"expected_sources={want} assigned_same={int(same)} after_release={len(rel)} "
                f"ctrl_src24={int(live)} width={self.wc.ext_width}",
            )
        self._chk_ext_walk()
        band = list(range(FIRST_BOUNDARY_SOURCE, NUM_SOURCES))
        _, on = self._meip("extall")
        _, off = self._meip("extallr")
        pend = boundary_pending(on)
        rel = boundary_pending(off)
        same = assigned_masked(on) == base_a and assigned_masked(off) == base_a
        missing = sorted(set(band) - set(pend))
        self._check(
            pend == band and not rel and same and self.wc.ext_width == len(band),
            "CHK-EXT-ALL",
            f"sources={band[0]}..{band[-1]} pending={len(pend)}/{len(band)} missing={missing[:8]} "
            f"after_release={len(rel)} assigned_same={int(same)} width={self.wc.ext_width}",
        )

    def _tap_words(self, line_idx: int, what: str) -> list[int]:
        """The eight meip words of the tap copies before console line ``line_idx``, no X."""
        taps = self._taps(line_idx)
        ok = len(taps) == MEIP_WORDS and not any(x for _, x in taps.values())
        assert ok, f"CHK-EXT-IN FAIL seed={self.wc.seed} {what}: meip tap copies {taps}"
        return [taps[w][0] for w in range(MEIP_WORDS)]

    def _chk_ext_walk(self) -> None:
        """CHK-EXT-IN, walk cells: one boundary bit at a time with no other source pending."""
        _, base = self._meip("final")
        base_a = assigned_masked(base)
        on_l, off_l = self._lines("EXTW"), self._lines("EXTWR")
        ks = [int(kv["k"]) for _, kv in on_l]
        assert ks == list(range(len(WALK_BITS))) == [int(kv["k"]) for _, kv in off_l], (
            f"CHK-EXT-IN FAIL seed={self.wc.seed} walk steps on={ks} "
            f"off={[int(kv['k']) for _, kv in off_l]} want={len(WALK_BITS)}"
        )
        for (li_on, kv_on), (li_off, kv_off), bit in zip(on_l, off_l, WALK_BITS, strict=True):
            on = self._tap_words(li_on, f"walk drive_bit={bit} drive")
            off = self._tap_words(li_off, f"walk drive_bit={bit} release")
            pend, rel = boundary_pending(on), boundary_pending(off)
            same = assigned_masked(on) == base_a and assigned_masked(off) == base_a
            ctrl = (on[0] >> SRC_CTRL) & 1
            fw_on, fw_off = int(kv_on["n"]), int(kv_off["n"])
            want = ext_sources((bit,))
            self._check(
                pend == want and fw_on == 1 and not rel and fw_off == 0 and same and ctrl == 0,
                "CHK-EXT-IN",
                f"cell=walk k={kv_on['k']} bits_asserted=1 drive_bits=[{bit}] "
                f"pending_sources={pend} expected_sources={want} fw_count={fw_on} "
                f"assigned_same={int(same)} "
                f"after_release={len(rel)} fw_count_release={fw_off} ctrl_src24={ctrl} "
                f"width={self.wc.ext_width}",
            )

    def _chk_km_err(self) -> None:
        """CHK-KM-ERR-SRC: sources 31 and 32 follow the Key Manager trap and RECOVERABLE_ERR.

        ``meip[0..1]`` hold exactly the source of the cell, with the excluded idle
        bits masked; before the release every ``meip`` word holds none.
        """
        recs = [kv for _, kv in self._lines("KMERR")]
        assert len(recs) == 1, f"expected one KMERR line, got {len(recs)}"
        r = recs[0]
        _, pre = self._meip("final")
        idle = meip_idle_mask_words()

        def bits(w0: int, w1: int) -> tuple[int, int]:
            return (w0 >> SRC_KM_UNREC) & 1, (w1 >> (SRC_KM_REC - 32)) & 1

        def vbits(tag: str) -> tuple[int, int, bool, str]:
            u, ux, utxt = self._vec_bit_x(tag, vec_bit(SRC_KM_UNREC))
            c, cx, ctxt = self._vec_bit_x(tag, vec_bit(SRC_KM_REC))
            return u, c, ux and cx, f"{utxt},{ctxt}"

        cells = (
            ("recoverable", "to_r", "r0", "r1", "kmr", (0, 1), [SRC_KM_REC]),
            ("trap", "to_t", "t0", "t1", "kmt", (1, 0), [SRC_KM_UNREC]),
            ("reset", "to_h", "h0", "h1", "kmh", (0, 0), []),
        )
        for cell, to, k0, k1, tag, want, srcs in cells:
            got = bits(r[k0], r[k1])
            words = [r[k] & ~m & 0xFFFF_FFFF for k, m in zip((k0, k1), idle)]
            want_words = meip_words(srcs)[:2]
            u, c, x_ok, x_txt = vbits(tag)
            ok = int(r[to]) == 0 and words == want_words and (u, c) == want and x_ok
            text = (
                f"cell={cell} src31,src32={got} vec_bit30,vec_bit31={(u, c)} want={want} "
                f"wait_ran_out={int(r[to])} meip0=0x{r[k0]:08x} meip1=0x{r[k1]:08x} "
                f"meip_graded={_hexw(words)} meip_want={_hexw(want_words)} vec_x={x_txt}"
            )
            if cell == "recoverable":
                pre_words = meip_masked(pre)
                ok = ok and not any(pre_words)
                text += (
                    f" before_release={bits(pre[0], pre[1])} before_release_meip={_hexw(pre_words)}"
                )
            self._check(ok, "CHK-KM-ERR-SRC", text)
        m0, m1 = self.vec_marks["kmr"], self.vec_marks["kmt"]
        self.w.high_clocks_since(m1, "b32")
        self.logger.info(
            "INFO-KM-ERR-SRC LOG src33_rises_kmr_to_kmt=%d src33_high_cycles=%d",
            m1.rises["b32"] - m0.rises["b32"],
            m1.high["b32"] - m0.high["b32"],
        )

    def _t17_reads(self, line_idx: int, n: int, body: str) -> list[tuple[int, int, int, int]]:
        """The last ``n`` tap copies of meip word 0 before console line ``line_idx``.

        Each is (meip bit 17, vector bit 16, X on either, ``vec_all`` clock).
        """
        caps = [c for c in self.rd_caps if c[0] == line_idx and c[1] == MEIP0_OFF]
        if len(caps) < n:
            raise AssertionError(
                f"CTRL-MISSING SRC17-DRIVE: {body} meip_reads={len(caps)} want={n}"
            )
        vb = vec_bit(SRC_TIED)
        return [
            (
                (c[2] >> SRC_TIED) & 1,
                (c[4][0] >> vb) & 1,
                ((c[3] >> SRC_TIED) | (c[4][1] >> vb)) & 1,
                c[5],
            )
            for c in caps[-n:]
        ]

    def _t17_edges(self, t: str, until: int) -> tuple[list[int], list[int]]:
        """Rise and fall clocks of vector bit 16 from the host drive ``t`` to clock ``until``."""
        bit, m = f"v{vec_bit(SRC_TIED)}", self.t17_marks[t]
        self.wv.high_clocks_since(m, bit)
        rises = [c for c in self.wv.rise_clks_since(m, bit) if c <= until]
        falls = [c for c in self.wv.fall_clks_since(m, bit) if c <= until]
        return rises, falls

    def _chk_src17_gateway(self) -> None:
        """CTRL-SRC17-DRIVE, CHK-SRC17-EDGE and CHK-SRC17-LEVEL."""
        reqs = {kv["t"]: i for i, kv in self._lines("REQ trng")}
        e, lv = self._lines("T17E"), self._lines("T17L")
        body = f"seed={self.wc.seed} width={self.wc.t17_width} hold={self.wc.t17_hold}"
        if len(e) != 1 or len(lv) != 1 or sorted(reqs) != ["off", "on", "pulse"]:
            raise AssertionError(
                f"CTRL-MISSING SRC17-DRIVE: {body} T17E={len(e)} T17L={len(lv)} reqs={sorted(reqs)}"
            )
        if sorted(self.t17_marks) != ["off", "on", "pulse"]:
            raise AssertionError(
                f"CTRL-MISSING SRC17-DRIVE: {body} drives={sorted(self.t17_marks)}"
            )
        (ei, ekv), (li, lkv) = e[0], lv[0]
        # Edge: dropped, held and after_clr follow the pulse.
        er = self._t17_reads(ei, 3, body)
        e_fw = tuple(int(ekv[k]) for k in ("dropped", "held", "after_clr"))
        rises, falls = self._t17_edges("pulse", er[-1][3])
        width = falls[0] - rises[0] if len(rises) == 1 and len(falls) == 1 else 0
        e_hold = er[1][3] - er[0][3]
        e_ok = (
            width >= 2
            and e_hold >= self.wc.t17_hold
            and falls[0] < er[0][3]
            and all(r[1] == 0 and r[2] == 0 for r in er)
            and tuple(r[0] for r in er) == e_fw
        )
        # Level: asserted, clr_high and held before the "off" request line;
        # released after it.
        lr = self._t17_reads(reqs["off"], 3, body) + self._t17_reads(li, 1, body)
        l_fw = tuple(int(lkv[k]) for k in ("asserted", "clr_high", "held", "released"))
        l_rises, l_falls = self._t17_edges("on", lr[-1][3])
        l_hold = lr[2][3] - lr[1][3]
        l_ok = (
            l_hold >= self.wc.t17_hold
            and len(l_rises) == 1
            and len(l_falls) == 1
            and lr[2][3] < l_falls[0] < lr[3][3]
            and tuple(r[1] for r in lr) == (1, 1, 1, 0)
            and not any(r[2] for r in lr)
            and tuple(r[0] for r in lr) == l_fw
        )
        body += (
            f" pulse_rises={len(rises)} pulse_falls={len(falls)} pulse_high_clk={width} "
            f"edge_line={[r[1] for r in er]} edge_tap_meip={[r[0] for r in er]} "
            f"level_rises={len(l_rises)} level_falls={len(l_falls)} "
            f"level_line={[r[1] for r in lr]} level_tap_meip={[r[0] for r in lr]} "
            f"read_clks={[r[3] for r in er + lr]} edge_hold_clk={e_hold} level_hold_clk={l_hold}"
        )
        if not (e_ok and l_ok):
            raise AssertionError(f"CTRL-MISSING SRC17-DRIVE: {body}")
        self.logger.info("CTRL-SRC17-DRIVE LOG %s", body)
        e_got = (int(ekv["idle"]), *e_fw)
        self._check(
            e_got == (0, 1, 1, 0),
            "CHK-SRC17-EDGE",
            f"gateway=edge pol=high width_clk={width} hold_clk={e_hold} "
            f"idle,dropped,held,after_clr={e_got} want=(0, 1, 1, 0)",
        )
        l_got = (int(lkv["idle"]), *l_fw)
        self._check(
            l_got == (0, 1, 1, 1, 0),
            "CHK-SRC17-LEVEL",
            f"gateway=level pol=high hold_clk={l_hold} "
            f"idle,asserted,clr_high,held,released={l_got} want=(0, 1, 1, 1, 0)",
        )

    # ---- sep_ras_o pulse fields ----
    def _ras(self, ok: bool, field: str, half: str, **fields) -> None:
        self.ras_chk.ok(f"RAS-{field.upper()}-{half}", ok, **fields)

    def _ras_win(self, t0: str, t1: str, field: str) -> tuple[int, list, int | None]:
        """(high clocks, [(rise clock, run length or None)], level at ``t0``) of ``field``.

        The window is the samples after the mark ``t0`` up to the mark ``t1``. A
        run whose fall the watcher never saw has length None.
        """
        (m0, lv0), (m1, _) = self._mark(t0)[5], self._mark(t1)[5]
        assert m0.clk <= m1.clk, f"marks {t0}/{t1} out of order on {self.wr.name}"
        self.wr.high_clocks_since(m1, field)
        high = m1.high[field] - m0.high[field]
        rises = [c for c in self.wr.rise_clks_since(m0, field) if c <= m1.clk]
        falls = self.wr.fall_clks_since(m0, field)
        runs = [(r, next((f - r for f in falls if f > r), None)) for r in rises]
        return high, runs, lv0[field]

    def _ras_pulse_halves(self, field: str, ctrl: list[str], rise: list[str]) -> None:
        """IDLE over the windows ``ctrl`` and RISE, SHAPE over the windows ``rise``.

        Each window is ``t0..t1``. IDLE: 0 at the opening mark and on every clock
        after it. RISE: at least one rise in each window. SHAPE: every high run
        in each window is one clock.
        """
        bad_ctrl = []
        for win in ctrl:
            high, _, lv = self._ras_win(*win.split(".."), field)
            if high or lv != 0:
                bad_ctrl.append(f"{win}:high={high},open={lv}")
        self._ras(not bad_ctrl, field, "IDLE", windows=len(ctrl), exp=0, nonzero=bad_ctrl or "none")
        no_rise, bad_w, delays, counts = [], [], [], []
        for win in rise:
            t0, t1 = win.split("..")
            _, runs, _ = self._ras_win(t0, t1, field)
            counts.append(len(runs))
            if not runs:
                no_rise.append(win)
                continue
            delays.append(runs[0][0] - self._mark(t0)[5][0].clk)
            bad_w += [f"{win}:{w}" for _, w in runs if w != 1]
        self._ras(
            not no_rise, field, "RISE", windows=len(rise), rises=counts, no_rise=no_rise or "none"
        )
        self._ras(
            not no_rise and not bad_w,
            field,
            "SHAPE",
            windows=len(rise),
            exp_width=1,
            bad_width=bad_w or "none",
        )
        self.ras_chk.info(
            f"RAS-{field.upper()}-DELAY",
            windows=rise,
            open_to_first_rise_clk=delays,
            pulses=counts,
        )

    def _ras_dma_alert_mode2(self) -> None:
        """CHK-RAS-DMA_ALERT-MODE2: under the pair force the field rises and holds to ``di1``."""
        f = "dma_alert"
        (m0, _), (m1, _) = self._mark("di0")[5], self._mark("di1")[5]
        self.wr.high_clocks_since(m1, f)
        rises = [c for c in self.wr.rise_clks_since(m0, f) if c <= m1.clk]
        falls = self.wr.fall_clks_since(m0, f)
        first = self.dinj_first_ras_clk
        rise = rises[0] if rises else None
        drop = [c for c in falls if rise is not None and rise < c <= m1.clk]
        span = m1.clk - rise + 1 if rise is not None else 0
        lat = rise - first if rise is not None and first is not None else None
        ctrl = (
            f"seed={self.wc.seed} val={self.wc.dinj_val} forced_clk={self.dinj_forced} "
            f"lapse_clk={self.dinj_lapse} rise_clk={rise} hold_clk={span}"
        )
        if self.dinj_forced == 0 or self.dinj_lapse or (rise is not None and span < 2):
            raise AssertionError(f"CTRL-MISSING RAS-DMA_ALERT-MODE2: {ctrl}")
        self.logger.info("CTRL-RAS-DMA_ALERT-MODE2 LOG %s", ctrl)
        # port_table.adoc:131: a level for as long as an alert pair fails its
        # integrity check. The rise delay is not stated and is only logged.
        self._ras(
            rise is not None and not drop,
            f,
            "MODE2",
            mode="pair_force",
            val=self.wc.dinj_val,
            first_forced_clk=first,
            rise_clk=rise,
            rise_after_forced_clk=lat,
            hold_clk=span,
            falls_before_release=drop[:4] or "none",
        )
        after = self.wr.fall_clks_since(m1, f)
        self.ras_chk.info(
            "RAS-DMA_ALERT-INTEG-FALL", release_to_fall_clk=after[0] - m1.clk if after else "none"
        )

    def _ras_crypto_alert_pair(self) -> None:
        """CHK-RAS-CRYPTO_ALERT-PAIR: the field pulses once per handshake clock over ``pr0..pr1``.

        A handshake is one high clock of a receiver pulse on
        ``crypto_alert_pulse_probe_o`` (``prim_alert_receiver`` ``alert_o``).
        The field is one bit, so handshakes of several receivers in one clock
        show as one high clock: the golden is the union of the receiver pulse
        clocks. The field's high runs equal the runs of that union, in order;
        the delay between them is not stated and is not graded.
        """
        f = "crypto_alert"
        high, runs, _ = self._ras_win("pr0", "pr1", f)
        a0, a1 = self._mark("pr0")[1], self._mark("pr1")[1]
        per_idx, clks = [], set()
        for i in range(N_ALERT_IDX):
            b = f"a{i}"
            per_idx.append(self.wa.high_clocks_since(a0, b) - self.wa.high_clocks_since(a1, b))
            falls = self.wa.fall_clks_since(a0, b)
            for r in (c for c in self.wa.rise_clks_since(a0, b) if c <= a1.clk):
                end = next((c for c in falls if c > r), a1.clk + 1)
                clks.update(range(r, min(end, a1.clk + 1)))
        hs = sum(per_idx)
        hs_runs, prev = [], None
        for c in sorted(clks):
            if prev is not None and c == prev + 1:
                hs_runs[-1] += 1
            else:
                hs_runs.append(1)
            prev = c
        field_runs = [w for _, w in runs]
        kinds = [ALERTS[k] for k in self.wc.pair]
        hit = [sum(per_idx[lo : hi + 1]) for _, _, (lo, hi) in kinds]
        ctrl = (
            f"seed={self.wc.seed} kinds={','.join(f'{b}.{k}' for b, k, _ in kinds)} "
            f"handshakes_per_kind={hit}"
        )
        if not all(hit):
            raise AssertionError(f"CTRL-MISSING RAS-CRYPTO_ALERT-PAIR: {ctrl}")
        self.logger.info("CTRL-RAS-CRYPTO_ALERT-PAIR LOG %s", ctrl)
        self._ras(
            high == len(clks) and field_runs == hs_runs,
            f,
            "PAIR",
            window="pr0..pr1",
            high_clk=high,
            handshake_clks=len(clks),
            run_lengths=field_runs or "none",
            handshake_runs=hs_runs or "none",
            handshakes=hs,
            per_receiver=per_idx,
        )

    def _chk_ras(self) -> None:
        """The CHK-RAS-<FIELD>-<HALF> checks of ``RAS_HALVES``, then the INFO-RAS lines.

        Each IDLE half covers every window of the leaf in which the cited text
        sends nothing on that field: the DMA alert is source 12 and no crypto
        alert (``interrupts.adoc``; ``crypto.adoc`` alert routing table), and a
        fatal field pulses only for its own block's fatal alert.
        """
        order = self.wc.alert_order
        alert_wins = [f"aq{k}..ae{k}" for k in order]
        native_wins = [f"na{s}..nc{s}" for s, _, _ in NATIVE]
        self._ras_pulse_halves(
            "dma_alert",
            ["d0..d1", *alert_wins, "nw0..nw1", "pr0..pr1", *native_wins],
            ["d1..d2"],
        )
        self._ras_dma_alert_mode2()
        self._ras_pulse_halves(
            "crypto_alert",
            [*(f"aq{k}..aw{k}" for k in order), "nw0..nw1", "d0..d2"],
            [f"aw{k}..ae{k}" for k in order],
        )
        self._ras_crypto_alert_pair()
        self.ras_chk.info("RAS-CRYPTO_ALERT-MODE2", driven=0, pair_force=0)
        for f, kind in RAS_FATAL_KIND.items():
            k = next(i for i, a in enumerate(ALERTS) if a[:2] == kind)
            idle = [f"aq{k}..aw{k}", *(w for j, w in zip(order, alert_wins) if j != k)]
            idle += ["nw0..nw1", *native_wins, "d0..d2", "di0..di2"]
            if k not in self.wc.pair:
                idle.append("pr0..pr1")
            self._ras_pulse_halves(f, idle, [f"aw{k}..ae{k}"])
            _, runs, _ = self._ras_win(f"aw{k}", f"ae{k}", f)
            self._ras(
                len(runs) == 1,
                f,
                "TEST",
                mode="alert_test",
                kind=f"{kind[0]}.{kind[1]}",
                window=f"aw{k}..ae{k}",
                pulses=len(runs),
                exp=1,
            )

    # ---- malformed DMA alert pair (logged; the control fails the leaf) ----
    def _leg_dma_alert_integ(self) -> None:
        seed, v = self.wc.seed, self.wc.dinj_val
        recs = [kv for _, kv in self._lines("DINJ")]
        if len(recs) != 1 or self.dinj_forced == 0:
            raise AssertionError(
                f"CTRL-MISSING DMA-ALERT-INJ: seed={seed} forced_clk={self.dinj_forced} "
                f"window_clk={self.dinj_clk} val={v} records={len(recs)}"
            )
        self.logger.info(
            "CTRL-DMA-ALERT-INJ LOG seed=%d val=%d forced_clk=%d window_clk=%d",
            seed,
            v,
            self.dinj_forced,
            self.dinj_clk,
        )
        r = recs[0]
        m0, m1 = self._mark("di0")[0], self._mark("di1")[0]
        rises = [c for c in self.w.rise_clks_since(m0, "b11") if c <= m1.clk]
        self.logger.info(
            "INFO-DMA-ALERT-INTEG LOG val=%d src12_high_clk=%d rise_clk=%d level_at_release=%d "
            "release_high_clk=%d level_after=%d meip12_under=%d meip12_held=%d meip12_after_clr=%d "
            "chk=CHK-RAS-DMA_ALERT-MODE2",
            v,
            self._high("di0", "di1", "b11"),
            rises[0] - m0.clk if rises else -1,
            self._mark("di1")[2],
            self._high("di1", "di2", "b11"),
            self._mark("di2")[2],
            int(r["under"]),
            int(r["held"]),
            int(r["after_clr"]),
        )

    def _leg_gw_level_to_edge(self) -> None:
        seed, src = self.wc.seed, GW_SRCS[self.wc.l2e]
        hits = self._lines("GWL2E")
        recs = [kv for _, kv in hits]
        r = recs[0] if len(recs) == 1 else {}
        reach = (
            int(r.get("src", -1)) == src,
            int(r.get("before", 0)),
            int(r.get("type_before", 1)),
            int(r.get("type_after", 0)),
        )
        body = (
            f"seed={seed} src={src} meip_before={reach[1]} type_before={reach[2]} "
            f"type_after={reach[3]} records={len(recs)}"
        )
        if reach != (True, 1, 0, 1):
            raise AssertionError(f"CTRL-MISSING GW-LVL2EDGE: {body}")
        self.logger.info("CTRL-GW-LVL2EDGE LOG %s", body)
        keys = ("settled", "held_after_clr", "released", "after_clr")
        got = tuple(int(r[k]) for k in keys)
        self._ctrl_gw_l2e_drop(hits[0][0], src, got)
        self._check(
            got == (1, 1, 1, 0),
            "CHK-GW-L2E",
            " ".join(f"{k}={v}" for k, v in zip(keys, got))
            + f" want=(1, 1, 1, 0) after_switch={int(r['after'])}",
        )

    def _src_reads(self, prefix: str, src: int, n: int) -> list[tuple[int, int, int, int]]:
        """The last ``n`` tap copies of the meip word of ``src`` before its ``prefix`` line.

        Each is (source line, meip bit, X on either, ``vec_all`` clock); fewer
        copies than ``n`` are returned as they are.
        """
        idx = next((i for i, kv in self._lines(prefix) if int(kv["src"]) == src), None)
        addr, vb = MEIP0_OFF + MEIP_STRIDE * (src // 32), vec_bit(src)
        return [
            (
                (vec >> vb) & 1,
                (data >> (src % 32)) & 1,
                ((xm >> (src % 32)) | (vxm >> vb)) & 1,
                clk,
            )
            for li, a, data, xm, (vec, vxm), clk in self.rd_caps
            if li == idx and a == addr
        ][-n:]

    def _ctrl_gw_el_input(self, src: int) -> None:
        """CTRL-GW-EL-INPUT: the source line follows the drive at the five meip reads of an EL cell.

        The firmware reads the source's meip word at idle, asserted, deasserted,
        reasserted and after the last clear; the line reads 0, 1, 0, 1, 1 there
        and does not fall between the last two, so the clear and the read after
        it see the input inactive.
        """
        kv = next(kv for _, kv in self._lines("GW") if int(kv["src"]) == src)
        fw = [int(kv[k]) for k in ("idle", "asserted", "deasserted", "reasserted", "after_clr2")]
        reads = self._src_reads("GW", src, 5)
        line, meip = [r[0] for r in reads], [r[1] for r in reads]
        clks = [r[3] for r in reads]
        falls = [
            c for c in self.wv.bits[f"v{vec_bit(src)}"].falls if clks and clks[-2] < c <= clks[-1]
        ]
        body = (
            f"seed={self.wc.seed} src={src} line={line} want=[0, 1, 0, 1, 1] "
            f"line_after_clr={line[-1] if line else 'none'} falls_after_reassert={len(falls)} "
            f"tap_meip={meip} fw_meip={fw} x={sum(r[2] for r in reads)} read_clks={clks}"
        )
        if line != [0, 1, 0, 1, 1] or falls or meip != fw or any(r[2] for r in reads):
            raise AssertionError(f"CTRL-MISSING GW-EL-INPUT: {body}")
        self.logger.info("CTRL-GW-EL-INPUT LOG %s", body)

    def _measure_hold_window(self) -> tuple[bool, str]:
        """The measured hold windows and pair separation: (long enough, log text)."""
        marks = {"no_write": ("nw0", "nw1"), "idle": ("i0", "i1")}
        marks |= {f"native{s}": (f"na{s}", f"nb{s}") for s, _, _ in NATIVE}
        clks = {k: self._mark(t1)[0].clk - self._mark(t0)[0].clk for k, (t0, t1) in marks.items()}
        src = next(s for s in GW_EVENT if self.wc.cell(s) == "LH")
        reads = self._src_reads("HOLD", src, 2)
        line, x = [r[0] for r in reads], sum(r[2] for r in reads)
        rises = [c for c in self.wv.bits[f"v{vec_bit(src)}"].rises if reads and c <= reads[0][3]]
        self.level_hold_clk = clks["level"] = reads[0][3] - rises[-1] if rises else 0
        m0 = self._mark("pr0")[1]
        end = self._mark("pr1")[1].clk
        first = [
            min(
                (
                    c
                    for i in range(ALERTS[k][2][0], ALERTS[k][2][1] + 1)
                    for c in self.wa.rise_clks_since(m0, f"a{i}")
                    if c <= end
                ),
                default=None,
            )
            for k in self.wc.pair
        ]
        gap = None if None in first else first[1] - first[0]
        body = (
            f"seed={self.wc.seed} want_clk>={HOLD_CLK} "
            + " ".join(f"{k}={v}" for k, v in clks.items())
            + f" level_src={src} level_line={line} level_x={x} pair_gap_clk={gap} "
            f"drawn_gap={self.wc.pair_gap}"
        )
        ok = (
            min(clks.values()) >= HOLD_CLK
            and line == [1, 0]
            and not x
            and gap is not None
            and gap >= self.wc.pair_gap
        )
        return ok, body

    def _ctrl_hold_window(self, ok: bool, body: str) -> None:
        """CTRL-HOLD-WINDOW: every measured window and the pair separation are long enough."""
        if not ok:
            raise AssertionError(f"CTRL-MISSING HOLD-WINDOW: {body}")
        self.logger.info("CTRL-HOLD-WINDOW LOG %s", body)

    def _ctrl_gw_l2e_drop(self, line_idx: int, src: int, got: tuple[int, ...]) -> None:
        """CTRL-GW-L2E-DROP: the source line is high at ``settled`` and ``held_after_clr``, low at ``released``.

        The firmware reads the source's meip word six times before the GWL2E
        line (before, after, settled, held_after_clr, released, after_clr);
        the tap copies of the third to fifth reads carry the firmware's values
        and the source vector of the same clock. Between the third and the
        fifth the line has no rise.
        """
        addr = MEIP0_OFF + MEIP_STRIDE * (src // 32)
        caps = [c for c in self.rd_caps if c[0] == line_idx and c[1] == addr]
        vb, sb = vec_bit(src), src % 32
        body = f"seed={self.wc.seed} src={src} vec_bit={vb} meip_reads={len(caps)}"
        if len(caps) < 6:
            raise AssertionError(f"CTRL-MISSING GW-L2E-DROP: {body}")
        reads = caps[-4:-1]
        clks = tuple(c[5] for c in reads)
        rises = [c for c in self.wv.bits[f"v{vb}"].rises if clks[0] < c <= clks[2]]
        line = tuple((c[4][0] >> vb) & 1 for c in reads)
        meip = tuple((c[2] >> sb) & 1 for c in reads)
        x_free = not any((c[4][1] >> vb) & 1 or (c[3] >> sb) & 1 for c in reads)
        body += (
            f" line_at_settled={line[0]} line_at_held={line[1]} line_at_released={line[2]} "
            f"rises_between={len(rises)} tap_meip={meip} fw_meip={got[:3]} "
            f"read_clks={clks} x_free={int(x_free)}"
        )
        if line != (1, 1, 0) or rises or meip != got[:3] or not x_free:
            raise AssertionError(f"CTRL-MISSING GW-L2E-DROP: {body}")
        self.logger.info("CTRL-GW-L2E-DROP LOG %s", body)

    def _leg_gwclr_race(self) -> None:
        seed = self.wc.seed
        recs = {int(kv["i"]): kv for _, kv in self._lines("GWRACE")}
        att = {a[0]: a for a in self.race}
        n = len(RACE_OFFSETS) + RACE_CALIB + 1
        if sorted(recs) != list(range(n)) or sorted(att) != list(range(n)):
            raise AssertionError(
                f"CTRL-MISSING GWCLR-RACE: seed={seed} records={sorted(recs)} "
                f"attempts={sorted(att)} want={n}"
            )
        for i, offset in enumerate(RACE_OFFSETS, start=RACE_CALIB + 1):
            _, src, _, pulse, wr = att[i]
            if pulse is None or wr is None or pulse - wr != offset:
                raise AssertionError(
                    f"CTRL-MISSING GWCLR-RACE: seed={seed} attempt={i} offset={offset} "
                    f"pulse_clk={pulse} gwclr_wr_clk={wr}"
                )
            self.logger.info(
                "CTRL-GWCLR-RACE LOG seed=%d attempt=%d offset=%d src=%d bit=%d pulse_clk=%d "
                "gwclr_wr_clk=%d calib_wr_clk=%d",
                seed,
                i,
                offset,
                src,
                self.wc.ext[0],
                pulse,
                wr,
                self.race_d,
            )
            self.logger.info(
                "INFO-GWCLR-RACE LOG src=%d wr_minus_pulse=%d pulse_clk=%d gwclr_wr_clk=%d "
                "before=%d after=%d",
                src,
                wr - pulse,
                pulse,
                wr,
                int(recs[i]["before"]),
                int(recs[i]["after"]),
            )

    # ---- EDN adapter fault legs (last; only rst_ni ends a fault) ----
    def _edn_states(self) -> dict[int, tuple[int, int]]:
        """(state with X/Z bits as 0, 1 when a bit is X/Z) of each crypto endpoint, by select."""
        st, xm = _value_bits(self.dut.edn_ack_sm_state_o)
        mask = (1 << EDN_STATE_W) - 1
        return {
            s: ((st >> sh) & mask, int((xm >> sh) & mask != 0))
            for s, sh in ((s, EDN_STATE_W * (s - 1)) for s in EDN_CRYPTO_SELS)
        }

    def _edn_fault_sample(self, sel: int) -> dict[str, int]:
        """One ``clk_i`` sample of the fault leg signals; a bit that reads X or Z counts as 0."""
        d = self.dut
        vec, vxm = _value_bits(d.sep_internal_interrupts_probe_o)
        ras, rxm = _value_bits(d.sep_ras_probe_o)
        err, exm = _value_bits(d.edn_adapter_err_o)
        st, sxm = _value_bits(d.edn_ack_sm_state_o)
        rst, rstx = _value_bits(d.rst_ni)
        vb, rb, sh = vec_bit(SRC_CRYPTO_ALERT), ras_bit("crypto_alert"), EDN_STATE_W * (sel - 1)
        smask = (1 << EDN_STATE_W) - 1
        return {
            "src33": (vec >> vb) & 1 & ~(vxm >> vb),
            "src33_x": (vxm >> vb) & 1,
            "ras": (ras >> rb) & 1 & ~(rxm >> rb),
            "ras_x": (rxm >> rb) & 1,
            "err": err & ~exm & 0b11,
            "err_x": exm & 0b11,
            "state": (st >> sh) & smask,
            "state_x": int((sxm >> sh) & smask != 0),
            "rst": rst & ~rstx & 1,
        }

    async def _edn_fault_leg(self, adapter: str, sel: int) -> None:
        """Force one ``edn_ack_sm`` of ``adapter`` illegal and grade the hold of source 33.

        Clock 0 is the clock of the start write; clock 1, the clock after it, is
        the inject clock. The graded interval is clock ``1 + FAULT_BOUND`` to the
        last clock of the leg; the release write lands on clock
        ``FAULT_FORCE_CLK + 1``.
        """
        dut, clk, seed = self.dut, self.dut.clk_i, self.wc.seed
        eb = EDN_ERR_BIT[adapter]
        val, vxm = _value_bits(dut.edn_ack_sm_inj_val)
        pre = Counter()
        for _ in range(FAULT_PRE_CLK):
            await RisingEdge(clk)
            await ReadOnly()
            s = self._edn_fault_sample(sel)
            pre["src33"] += s["src33"]
            pre["src33_x"] += s["src33_x"]
            pre["ras"] += s["ras"]
            pre["ras_x"] += s["ras_x"]
            pre["err"] += int(s["err"] != 0 or s["err_x"] != 0)
        if adapter == "crypto":
            self.edn_before = self._edn_states()
        await RisingEdge(clk)
        dut.edn_ack_sm_inj_sel.value = sel
        release = FAULT_FORCE_CLK + 1
        last = release + FAULT_POST_CLK
        first_graded = 1 + FAULT_BOUND
        at_inject: dict[str, int] = {}
        hold = Counter()
        first_low = first_rise = None
        runs: list[list] = []
        ras_prev = 0
        for n in range(last + 1):
            if n > 0:
                await RisingEdge(clk)
                if n == release:
                    dut.edn_ack_sm_inj_sel.value = 0
            await ReadOnly()
            s = self._edn_fault_sample(sel)
            if n == 1:
                at_inject = s
            if n >= 1 and first_rise is None and s["src33"]:
                first_rise = n - 1
            if s["ras"] and not ras_prev:
                runs.append([n - 1, None])
            elif ras_prev and not s["ras"]:
                runs[-1][1] = n - 1 - runs[-1][0]
            ras_prev = s["ras"]
            if n < first_graded:
                continue
            hold["clk"] += 1
            hold["after_release"] += int(n > release)
            hold["high"] += s["src33"]
            hold["x"] += s["src33_x"]
            hold["rst_low"] += int(not s["rst"])
            hold["ras_high"] += s["ras"]
            hold["err_high"] += (s["err"] >> eb) & 1
            if first_low is None and not s["src33"]:
                first_low = n - 1
        ctrl = (
            f"seed={seed} adapter={adapter} sel={sel} ep={sel - 1 if adapter == 'crypto' else 0} "
            f"inj_val=0x{val:03x} pre_clk={FAULT_PRE_CLK} pre_src33_high_clk={pre['src33']} "
            f"pre_src33_x_clk={pre['src33_x']} pre_ras_high_clk={pre['ras']} "
            f"pre_ras_x_clk={pre['ras_x']} pre_err_clk={pre['err']} "
            f"state_at_inject=0x{at_inject['state']:03x} state_x={at_inject['state_x']} "
            f"err_at_inject=0b{at_inject['err']:02b} err_x=0b{at_inject['err_x']:02b} "
            f"force_clk={FAULT_FORCE_CLK} release_clk={release}"
        )
        reach = (
            vxm == 0
            and pre["src33"] == 0
            and pre["src33_x"] == 0
            and pre["ras"] == 0
            and pre["ras_x"] == 0
            and pre["err"] == 0
            and at_inject["state_x"] == 0
            and at_inject["state"] == val
        )
        if not reach:
            raise AssertionError(f"CTRL-MISSING EDN-FAULT-INJECT {ctrl}")
        self.logger.info("CTRL-EDN-FAULT-INJECT LOG %s", ctrl)
        name = "CHK-PIC-CRYPTO-ALERT-HOLD"
        ok = (
            hold["clk"] > 0
            and hold["after_release"] > 0
            and hold["high"] == hold["clk"]
            and hold["x"] == 0
            and hold["rst_low"] == 0
        )
        text = (
            f"adapter={adapter} seed={seed} sel={sel} bound_clk={FAULT_BOUND} "
            f"graded_clk={hold['clk']} after_release_clk={hold['after_release']} "
            f"high_clk={hold['high']} x_clk={hold['x']} rst_low_clk={hold['rst_low']} "
            f"first_low_clk={'none' if first_low is None else first_low} "
            f"rise_after_inject_clk={'none' if first_rise is None else first_rise}"
        )
        assert ok, f"{name} FAIL {text}"
        self.logger.info("%s PASS %s", name, text)
        self.n_pass[name] += 1
        # port_table.adoc:131: crypto_alert is held high from a crypto or pool
        # EDN adapter fault until reset. An X reads 0, so it fails the count.
        ras_ok = self.ras_chk.ok(
            "RAS-CRYPTO_ALERT-EDN-FAULT",
            hold["ras_high"] == hold["clk"],
            adapter=adapter,
            graded_clk=hold["clk"],
            high_clk=hold["ras_high"],
            runs=[f"{r}:{'open' if w is None else w}" for r, w in runs] or "none",
            err_high_clk=hold["err_high"],
        )
        assert ras_ok, self.ras_chk.fails[-1]
        self.n_pass["CHK-RAS-CRYPTO_ALERT-EDN-FAULT"] += 1
        if not (at_inject["err"] >> eb) & 1 or (at_inject["err_x"] >> eb) & 1:
            raise AssertionError(
                f"CTRL-MISSING EDN-FAULT-INJECT {ctrl}: err_o of the {adapter} adapter reads 0"
            )

    async def _edn_fault_rest(self) -> None:
        """Force each crypto endpoint the leg did not draw, ``FAULT_FORCE_CLK`` clocks each.

        The read on the clock after the start write is of the forced register, so
        it shows that the force arrived; ``_edn_fault_held`` reads the hold.
        """
        dut, clk, seed = self.dut, self.dut.clk_i, self.wc.seed
        val, _ = _value_bits(dut.edn_ack_sm_inj_val)
        seen = []
        for sel in self.wc.edn_rest:
            await RisingEdge(clk)
            dut.edn_ack_sm_inj_sel.value = sel
            await RisingEdge(clk)
            await ReadOnly()
            s = self._edn_fault_sample(sel)
            seen.append(f"{sel}:0x{s['state']:03x}:{s['state_x']}")
            if s["state_x"] or s["state"] != val:
                raise AssertionError(
                    f"CTRL-MISSING EDN-FAULT-REST seed={seed} sel={sel} inj_val=0x{val:03x} "
                    f"state_at_inject=0x{s['state']:03x} state_x={s['state_x']}"
                )
            await ClockCycles(clk, FAULT_FORCE_CLK - 1)
        await RisingEdge(clk)
        dut.edn_ack_sm_inj_sel.value = 0
        self.logger.info(
            "CTRL-EDN-FAULT-REST LOG seed=%d inj_val=0x%03x force_clk=%d sel:state:x=%s",
            seed,
            val,
            FAULT_FORCE_CLK,
            ",".join(seen),
        )

    async def _edn_fault_held(self) -> None:
        """CTRL-EDN-FAULT-HELD: every crypto endpoint keeps its fault state up to the reset.

        No force is active. Samples ``FAULT_PRE_CLK`` clocks, from ``FAULT_BOUND``
        clocks after the call, and returns in the read-only phase of the last
        one; ``pulse_rst_ni`` drops ``rst_ni`` at the next clock.
        """
        clk, drawn = self.dut.clk_i, self.wc.edn_sel
        inj, _ = _value_bits(self.dut.edn_ack_sm_inj_val)
        seen: dict[int, set] = {s: set() for s in EDN_CRYPTO_SELS}
        n = Counter()
        for i in range(FAULT_BOUND + FAULT_PRE_CLK):
            await RisingEdge(clk)
            await ReadOnly()
            if i < FAULT_BOUND:
                continue
            n["clk"] += 1
            for sel, state in self._edn_states().items():
                seen[sel].add(state)
            s = self._edn_fault_sample(drawn)
            n["fault"] += int(s["rst"] and s["src33"] and s["err"] & 1)
        held = min(seen[drawn])
        before = self.edn_before
        ok = (
            n["fault"] == n["clk"]
            and held[1] == 0
            and held[0] != inj
            and all(seen[s] == {held} for s in EDN_CRYPTO_SELS)
            and all(x == 0 and state != held[0] for state, x in before.values())
        )
        text = (
            f"seed={self.wc.seed} drawn_sel={drawn} clk={n['clk']} "
            f"err_and_src33_high_clk={n['fault']} inj_val=0x{inj:03x} sel:before:x="
            + ",".join(f"{s}:0x{st:03x}:{x}" for s, (st, x) in before.items())
            + " sel:held:x="
            + ",".join(f"{s}:0x{st:03x}:{x}" for s in seen for st, x in sorted(seen[s]))
        )
        if not ok:
            raise AssertionError(f"CTRL-MISSING EDN-FAULT-HELD {text}")
        self.logger.info("CTRL-EDN-FAULT-HELD LOG %s", text)

    async def _edn_fault_reset(self, adapter: str) -> None:
        """Cold reset with the CPU held off after the ``adapter`` fault, then grade the clear.

        crypto.adoc and port_table.adoc state that an adapter fault holds source 33
        and ``crypto_alert`` until reset: on every clock of ``FAULT_PRE_CLK`` from
        the ``rst_ni`` release, source 33, ``sep_ras_o.crypto_alert`` and both adapter
        ``err_o`` bits read 0 with no X, with ``rst_ni`` at 1. The sampler runs from
        before the reset; its first graded clock is the first with ``rst_ni`` at 1
        after a clock with it at 0.

        CTRL-EDN-FAULT-POR: from the CPU reset release after the ``rst_ni`` rise to the
        end of the bring-up the CPU retires no instruction, because ``mpc_reset_run_req`` 0 starts it
        halted (EL2 PRM, cpu.adoc:23, Multi-Core Debug Control and Status Signals).
        """
        dut, clk = self.dut, self.dut.clk_i
        at_rise: dict[str, int] = {}

        async def _baseline() -> None:
            await RisingEdge(dut.rst_ni)
            at_rise["retired"] = self.cpu_trace_mon.trace_count
            at_rise["run_req"] = self.rd(dut.mpc_reset_run_req)

        n = Counter()
        sel = EDN_POOL_SEL if adapter == "pool" else self.wc.edn_sel

        async def _clear_window() -> None:
            while n["clk"] < FAULT_PRE_CLK:
                await RisingEdge(clk)
                await ReadOnly()
                s = self._edn_fault_sample(sel)
                if n["clk"] == 0 and (not s["rst"] or n["low_before"] == 0):
                    n["low_before"] += int(not s["rst"])
                    continue
                n["clk"] += 1
                n["src33"] += s["src33"]
                n["src33_x"] += s["src33_x"]
                n["ras"] += s["ras"]
                n["ras_x"] += s["ras_x"]
                n["err"] += int(s["err"] != 0)
                n["err_x"] += int(s["err_x"] != 0)
                n["rst_low"] += int(not s["rst"])

        await RisingEdge(clk)
        dut.mpc_reset_run_req.value = 0
        if adapter == "crypto":
            await self._edn_fault_held()
        tasks = [cocotb.start_soon(_baseline()), cocotb.start_soon(_clear_window())]
        por = await self.pulse_rst_ni()
        for t in tasks:
            t.cancel()
        ok = n["clk"] == FAULT_PRE_CLK and all(
            n[k] == 0 for k in ("src33", "src33_x", "ras", "ras_x", "err", "err_x", "rst_low")
        )
        self._check(
            ok,
            "CHK-EDN-FAULT-RESET-CLEAR",
            f"adapter={adapter} rst_low_before_clk={n['low_before']} graded_clk={n['clk']} "
            f"src33_high_clk={n['src33']} "
            f"src33_x_clk={n['src33_x']} ras_high_clk={n['ras']} ras_x_clk={n['ras_x']} "
            f"err_high_clk={n['err']} err_x_clk={n['err_x']} rst_low_clk={n['rst_low']}",
        )
        retired = self.cpu_trace_mon.trace_count - at_rise["retired"] if at_rise else None
        text = (
            f"seed={self.wc.seed} adapter={adapter} run_req={at_rise.get('run_req')} "
            f"sep_reset_n_at_hold_end={por['sep_reset_n_at_hold_end']} "
            f"release_clks={por['release_clks']} retired_after_reset={retired}"
        )
        if at_rise.get("run_req") != 0 or retired != 0:
            raise AssertionError(f"CTRL-MISSING EDN-FAULT-POR {text}")
        self.logger.info("CTRL-EDN-FAULT-POR LOG %s", text)

    async def _edn_fault_legs(self) -> None:
        """The crypto adapter leg, a cold reset, the pool adapter leg and a cold reset.

        The CPU stays held off through both resets, so no second boot runs.
        """
        dut = self.dut
        assert len(dut.edn_ack_sm_state_o) == EDN_STATE_W * EDN_POOL_SEL, (
            f"edn_ack_sm_state_o is {len(dut.edn_ack_sm_state_o)} bits wide"
        )
        await self._edn_fault_leg("crypto", self.wc.edn_sel)
        await self._edn_fault_rest()
        await self._edn_fault_reset("crypto")
        await self._edn_fault_leg("pool", EDN_POOL_SEL)
        await self._edn_fault_reset("pool")

    async def _pass_legs(self, legs: tuple[str, ...]) -> None:
        """Raise the FCOV pass label of each leg whose control passed (two clocks each)."""
        clk = self.dut.clk_i
        for leg in legs:
            await RisingEdge(clk)
            set_open_value_leg_pass(leg, self.logger)
            await ClockCycles(clk, 2)
            set_open_value_leg_pass(None, self.logger)

    def _ctrl_params(self) -> None:
        """CTRL-PARAMS: every parameter word the firmware prints equals the patched word."""
        w = [*self.wc.words(), self.neg_word]
        recs = [kv for p in ("PARAMS", "PARAMS2") for _, kv in self._lines(p)]
        got = {k: int(v) for kv in recs for k, v in kv.items()}
        want = {k: w[i] for k, i in PARAM_WORDS.items()}
        text = f"seed={self.wc.seed} records={len(recs)} words={len(got)}"
        if len(recs) != 2 or got != want:
            bad = {k: (got.get(k), v) for k, v in want.items() if got.get(k) != v}
            raise AssertionError(f"CTRL-MISSING PARAMS: {text} (got, patched)={bad}")
        self.logger.info("CTRL-PARAMS LOG %s all equal the patched words", text)

    # ---- scenario ----
    async def run_scenario(self) -> None:
        self.dut = cocotb.top
        width = len(self.dut.sep_ext_interrupts_i)
        self.wc = WalkCfg.from_seed(self.random_seed(), width)
        c = self.wc
        self.logger.info("INFO-SEED seed=%d", c.seed)
        for arg in ("sep_edn_ack_sm_inject", "sep_edn_ack_sm_assert_waive"):
            if arg not in cocotb.plusargs:
                raise AssertionError(f"CTRL-MISSING EDN-FAULT-INJECT seed={c.seed} no +{arg}")
        km_rom = cocotb.plusargs.get("km_rom_hex")
        if km_rom is None or os.path.basename(str(km_rom)) != KM_ROM_HEX:
            raise AssertionError(f"CTRL-MISSING KM-ERR-SRC seed={c.seed} +km_rom_hex={km_rom}")
        self.neg_word = 0
        for arg, table in ((NEG_IDLE, NEG_IDLE_WORD), (NEG_KM, NEG_KM_WORD)):
            val = cocotb.plusargs.get(arg)
            if val is not None:
                if val not in table:
                    raise ValueError(f"+{arg}={val}: expected one of {sorted(table)}")
                self.neg_word |= table[val]
        self.neg_ext = cocotb.plusargs.get(NEG_EXT)
        if self.neg_ext not in (None, "pair"):
            raise ValueError(f"+{NEG_EXT}={self.neg_ext}: expected pair")
        if self.neg_word or self.neg_ext:
            self.logger.info(
                "INFO-NEG-CONTROL LOG word=0x%x ext_walk=%s", self.neg_word, self.neg_ext
            )
        self.logger.info("INFO-DRAW order_pass1=%s", ",".join(str(MAP[i]) for i in c.ord1))
        self.logger.info("INFO-DRAW order_pass2=%s", ",".join(str(MAP[i]) for i in c.ord2))
        self.logger.info("INFO-DRAW gaps_pass1=%s", ",".join(map(str, c.gap1)))
        self.logger.info("INFO-DRAW gaps_pass2=%s", ",".join(map(str, c.gap2)))
        self.logger.info(
            "INFO-DRAW alert_order=%s",
            ",".join(f"{ALERTS[k][0]}.{ALERTS[k][1]}" for k in c.alert_order),
        )
        self.logger.info(
            "INFO-DRAW alert_pair=%d,%d alert_gap=%d", c.pair[0], c.pair[1], c.pair_gap
        )
        self.logger.info("INFO-DRAW alert_kind_pass1=%d pass2=%d single=%d masked=%d", *c.akind)
        self.logger.info(
            "INFO-DRAW native_order=%s", ",".join(str(NATIVE[n][0]) for n in c.native_order)
        )
        self.logger.info(
            "INFO-DRAW enable_mask_pass1=%s", ",".join(f"{s}:{int(c.enabled(s, 1))}" for s in DRAWN)
        )
        self.logger.info("INFO-DRAW gateway=%s", ",".join(f"{s}:{c.cell(s)}" for s in GW_SRCS))
        self.logger.info(
            "INFO-DRAW gateway_order=%s", ",".join(str(GW_SRCS[g]) for g in c.gw_order)
        )
        self.logger.info("INFO-DRAW clear_value=0x%08x", c.clr_x)
        self.logger.info("INFO-DRAW boundary_bit=%d boundary_pair=%d,%d width=%d", *c.ext, width)
        self.logger.info(
            "INFO-DRAW dma_alert_pair_val=%d level_to_edge_src=%d", c.dinj_val, GW_SRCS[c.l2e]
        )
        self.logger.info(
            "INFO-DRAW src17_width=%d src17_hold=%d src17_level_first=%d",
            c.t17_width,
            c.t17_hold,
            c.t17_level_first,
        )
        self.logger.info(
            "INFO-DRAW edn_fault_crypto_ep=%d edn_fault_rest_ep=%s",
            c.edn_sel - 1,
            ",".join(str(s - 1) for s in c.edn_rest),
        )
        patched = os.path.join(os.getcwd(), "sep_dtcm_pic_walk.hex")
        patch_param_block(_DTCM_HEX, patched, P_MAGIC_WORD, [*c.words(), self.neg_word])

        self.n_pass: Counter = Counter()
        self.marks: dict = {}
        self.vecs: dict = {}
        self.vec_marks: dict = {}
        self.slot_watch: dict = {}
        self.slot_rec: dict = {}
        self.rd_caps: list = []
        self.dinj_on = False
        self.dinj_clk = self.dinj_forced = self.dinj_lapse = 0
        self.t17_marks: dict = {}
        self.dinj_first_ras_clk: int | None = None
        self.ras_chk = RasChkLines(self.logger, c.seed)
        self.race: list = []
        self.race_d = None
        self.gwclr_bus: Counter = Counter()
        self.dut.dma_alert_inject_i.value = 0
        self.dut.dma_alert_inject_val_i.value = 0
        vec = self.dut.sep_internal_interrupts_probe_o
        self.w = SepBitWatch(
            vec, {"b11": vec_bit(SRC_DMA_ALERT), "b32": vec_bit(SRC_CRYPTO_ALERT)}, name="vec"
        )
        self.wa = SepBitWatch(
            self.dut.crypto_alert_pulse_probe_o,
            {f"a{i}": i for i in range(N_ALERT_IDX)},
            name="alert",
        )
        self.wv = SepBitWatch(vec, {f"v{i}": i for i in range(NUM_VEC)}, name="vec_all")
        check_tap_width(self.dut.sep_ras_probe_o)
        self.wr = SepBitWatch(
            self.dut.sep_ras_probe_o, {f: ras_bit(f) for f in RAS_FIELDS}, name="sep_ras"
        )
        self.pool_status = self.dut
        for name in POOL_STATUS_PATH:
            h = getattr(self.pool_status, name, None)
            if h is None:
                raise AssertionError(
                    f"CTRL-MISSING POOL-ERROR seed={c.seed} the build exposes no "
                    f"{'.'.join(POOL_STATUS_PATH)}"
                )
            self.pool_status = h
        self.pool_err: Counter = Counter()
        tasks = []

        async def _after_release() -> None:
            # These watchers start once the CPU runs; the first REQ comes later.
            self.w.start()
            self.wa.start()
            self.wv.start()
            self.wr.start()
            tasks.append(cocotb.start_soon(self._rd_tap()))
            tasks.append(cocotb.start_soon(self._gwclr_tap()))

        self.sb.expected_line = _BANNER
        self.con = SepFwConsole(self, graded_test=_TEST).start()
        self.con.on_mark(
            lambda leg, kind: self.logger.info("INFO-LEG LOG %s %s clk=%d", kind, leg, self.con.clk)
        )
        self.con.on_request("m", self._req_mark)
        self.con.on_request("vec", self._req_vec)
        self.con.on_request("stall", self._req_stall)
        self.con.on_request("kstall", self._req_kstall)
        self.con.on_request("ext", self._req_ext)
        self.con.on_request("win", self._req_win)
        self.con.on_request("dinj", self._req_dinj)
        self.con.on_request("race", self._req_race)
        self.con.on_request("trng", self._req_trng)
        # The firmware brings the entropy stack up for the AES and OTBN runs; the
        # ring oscillators take their raw noise from this driver (+esrc_noise_force).
        noise = self.start_esrc_noise_driver()
        self.pool_tap = cocotb.start_soon(self._pool_err_tap())
        try:
            await self.boot_firmware(
                self.sb,
                _ITCM_HEX,
                patched,
                rst_vec=_ICCM_BASE >> 1,
                max_run_cycles=_MAX_RUN_CYCLES,
                no_boot_cycles=_NO_BOOT_CYCLES,
                after_bring_up_hook=_after_release,
            )
        finally:
            await self.con.stop()
            await noise.stop()
            for t in tasks:
                t.cancel()
            await self.w.stop()
            await self.wa.stop()
            await self.wv.stop()
            await self.wr.stop()
            self.dut.sep_ext_interrupts_i.value = 0
            self.dut.dma_alert_inject_i.value = 0
            self.dut.ext_trng_irq_drive_i.value = 0
            self.dut.hmac_fifo_drain_stall_i.value = 0
            self.dut.kmac_fifo_drain_stall_i.value = 0
        assert self.sb.fw_done and self.sb.fw_pass, "firmware did not complete with PASS"
        for r in self.con.recs:
            if not r.name.startswith("CHK-"):
                self.logger.info("%s (firmware)", r.text)
        self._chk_ras()
        self._ctrl_params()
        hold_window = self._measure_hold_window()
        self._chk_base()
        self._chk_vector()
        self._chk_fifo_empty()
        self._chk_spi()
        ctrl = self._chk_alerts()
        self._chk_idle(ctrl)
        self._chk_ctrl_window()
        self._chk_slotless()
        self._ctrl_gwclr_writes()
        self._chk_gateway()
        # The CHK lines come first, so a lost alert or level fails on its own check.
        self._ctrl_hold_window(*hold_window)
        self._chk_ext()
        self._chk_km_err()
        self._chk_src17_gateway()
        self._chk_masked_visible()
        um = [kv for _, kv in self._lines("UNMASKED")]
        assert len(um) == 1, f"expected one UNMASKED line, got {len(um)}"
        arm = _arm_fields(um[0])
        _, ms = self._meip("masked_set")
        held = [(ms[s // 32] >> (s % 32)) & 1 for s in (SRC_DMA_ALERT, SRC_CRYPTO_ALERT)]
        _, mc = self._meip("masked_clr")
        base = self._meip("reset")[1]
        self._check(
            arm == (1, 1, 1, 1) and held == [1, 1] and meip_masked(mc) == meip_masked(base),
            "CHK-MASKED-CLEAR",
            f"meie12,pri12,meie33,pri33={arm} want=(1, 1, 1, 1) "
            f"held_src12={held[0]} held_src33={held[1]} meip={_hexw(mc)} "
            f"baseline={_hexw(base)} (unstated idle sources masked)",
        )
        n_eh = sum(1 for s in GW_SRCS if c.cell(s) == "EH")
        want = {
            "CHK-BASE": 4,
            "CHK-VECTOR": 2 + len(SINGLE_SRCS),
            "CHK-FIFO-EMPTY": 2,
            "CHK-SPI": 1,
            "CHK-ALERT12": 1,
            "CHK-ALERT-AGG": len(ALERTS),
            "CHK-ALERT-IDX": len(ALERTS) + 1,
            "CHK-ALERT-IDLE": 1,
            "CHK-ALERT-NONE": 1,
            "CHK-ALERT-NATIVE": len(NATIVE),
            "CHK-SRC17": 1,
            "CHK-SRC39": 1,
            "CHK-IDLE-BAND": 1,
            "CHK-SLOTLESS": 3,
            "CHK-SRC34": 1,
            "CHK-SRC17-EDGE": 1,
            "CHK-SRC17-LEVEL": 1,
            "CHK-ALERT-MEIP": 1,
            "CHK-MASKED-VISIBLE": 1,
            "CHK-MASKED-CLEAR": 1,
            "CHK-GW-CELL": len(GW_SRCS),
            "CHK-GW-EL": sum(1 for s in GW_SRCS if c.cell(s) == "EL"),
            "CHK-GWCLR-LEVEL": sum(1 for s in GW_SRCS if c.cell(s) == "LH"),
            "CHK-EDGE-HOLD": n_eh,
            "CHK-HOLD": 1,
            "CHK-CLR-IDLE": 1,
            "CHK-GWCLR-VALUE": 1,
            "CHK-GW-NONVAC": 1,
            "CHK-GW-L2E": 1,
            "CHK-EXT-IN": 2 + len(WALK_BITS),
            "CHK-EXT-ALL": 1,
            "CHK-KM-ERR-SRC": 3,
            "CHK-PIC-CRYPTO-ALERT-HOLD": 2,
            "CHK-RAS-CRYPTO_ALERT-EDN-FAULT": 2,
            "CHK-EDN-FAULT-RESET-CLEAR": 2,
        }
        self._leg_dma_alert_integ()
        self._leg_gw_level_to_edge()
        self._leg_gwclr_race()
        await self._pass_legs(("dma_alert_pair_force", "gw_level_to_edge", "gwclr_same_cycle"))
        if self.ras_chk.fails:
            raise AssertionError(
                f"{len(self.ras_chk.fails)} RAS check(s) failed: " + "; ".join(self.ras_chk.fails)
            )
        await self._edn_fault_legs()
        self.pool_tap.cancel()
        self._chk_pool_err_idle()
        if self.ras_chk.fails:
            raise AssertionError(
                f"{len(self.ras_chk.fails)} RAS check(s) failed: " + "; ".join(self.ras_chk.fails)
            )
        bad = {k: (self.n_pass[k], v) for k, v in want.items() if self.n_pass[k] != v}
        assert not bad, f"CHK-COUNT FAIL (got, want): {bad}"
        self.logger.info("INFO-CHK-COUNT LOG %s", " ".join(f"{k}={v}" for k, v in want.items()))
        self.result_pass(_TEST, c.seed, len(want))
