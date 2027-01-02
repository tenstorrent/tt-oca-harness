# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""REFERENCE_COUNTER, the watchdog and wakeup timers, the timer bus shape and WDOG_REGWEN.

no_cpu on ``lsu_stub_all_live`` with ``+skip_fuse_sense`` and
``+sep_edn_jtag_reset_waive`` (the ``sep_reset_n`` override pulse of leg L
resets the crypto engines without isolation). Nine legs run in one leaf, in
this order, over the CPU-LSU master on ``s_axi``:

* Leg R. ``REFERENCE_COUNTER`` counts ``clk_ref_i`` edges at five clock ratios
  ``k`` of {2, 3, 5, 8, 13} in a drawn order. At ``k`` = 5 a phase walk of reads
  puts the read-data sample at all five positions of the ``clk_ref_i`` period
  (positions from the pin edge times; each gap of 0 to 4 ``clk_i`` cycles is
  picked from the position of the previous sample toward a drawn order of
  targets); each read is at or above the one before it and moves by the
  ``clk_ref_i`` edges between the samples (CHK-REFCNT-PHASE; CTRL-MISSING unless
  all five positions occur). A 64-bit write reloads the counter with
  and without a carry into the high word, and a third write, with bits 47:4
  all ones and bit 55 set, carries into bits 63:48. A fourth write, with the
  low word a drawn 1 to 32 below 0xFFFF_FFF0, is read first after the low word
  has carried, and the read is in the reload window with the high word one
  above the written high word (CHK-REFCNT-LOW-CARRY;
  ``doc/programmer/src/sep-smc-common.adoc:526-528``). A cold reset restarts it
  (``hw/sys/sep/regs/gen/adoc/blocks/sep_cpu_ctrl.adoc``, ``REFERENCE_COUNTER``;
  ``hw/sys/sep/doc/clk_rst.adoc``, Clock Distribution). Of two writes with no
  poll between them, separated by 8 and by a drawn 9 to 12 ``clk_ref_i`` periods,
  the second one holds (CHK-REFCNT-SPACED;
  ``doc/programmer/src/sep-smc-common.adoc:523-525``).
* Leg T. The bark status and then the bite request follow the count reads that
  reach the bark and bite thresholds, neither earlier than threshold - A nor
  later than threshold + A + D_pass in count (D_pass: the most the count
  advances over one poll pass), a larger bark threshold barks later in
  count, thresholds near 2^32 do not wrap, and ``INTR_TEST`` forces the bark
  status without a bite (``hw/sys/sep/doc/watchdog.adoc``, Bark Interrupt and
  Bite Reset; ``aon_timer.adoc``). Three ``INTR_TEST`` writes (wakeup bit, bark
  bit, both; drawn order) with both timers counting force exactly their bits,
  clear on a write of 1, and leave both counts advancing by the ``clk_wdt_i``
  edges, within ``A_c``, over a wait after each force and after each clear, with no
  bite request (CHK-WDT-INTRTEST-COUNT); INFO-WDT-INTRTEST-WKUP-CAUSE logs ``WKUP_CAUSE``
  after each write. After a bark, a ``WDOG_BARK_THOLD`` raised a drawn 64 to 128
  counts above the count and a clear of the bark bit keep the bark line and
  status at 0 until the count reaches the new threshold (CHK-WDT-BARK-REARM). A
  write of 1 to ``ALERT_TEST`` gets a write
  response within the bounded wait (CTRL-WDT-ALERT-RESP, CTRL-MISSING
  otherwise), and the watchdog alert (tap ``wdt_alert_probe_o``) reads 0 before
  the write and rises within ``SRC13_WINDOW`` ``clk_i`` cycles after it
  (CTRL-WDT-ALERT-REACH, CTRL-MISSING otherwise), so a refused write fails the
  leaf. Over the same window PIC source 13 (vector bit 12 of the aggregator
  probe) has the rises and high clocks of the watchdog alert tap: the alert
  pulses "are ORed into ``wdt_alert_o``, which drives PIC source 13"
  (``hw/sys/sep/doc/watchdog.adoc:23``; CHK-WDT-ALERT-SRC13). INFO-WDT-ALERT-RESP logs the response code, not graded: no
  specification states the response code of a legal register write. With
  ``WDOG_CTRL`` enable and ``pause_in_sleep`` both 1, the count advance over
  ``WDT_WAIT`` ``clk_wdt_i`` periods matches the ``clk_wdt_i`` edges between
  the two count reads within ``A_c`` (CHK-WDT-PAUSE-RUN; ``pause_in_sleep`` "has
  no effect", ``hw/sys/sep/doc/watchdog.adoc:23``). The CPU is held off
  and the leaf requests no debug halt. Control CTRL-WDT-PAUSE-RUN: ``WDOG_CTRL`` reads
  both bits 1 before the first count read.
* Leg H. The watchdog runs with ``clk_i`` held low past its bite threshold; the
  count advances by the ``clk_wdt_i`` edges of the hold (CHK-WDT-CLKSTOP-COUNT),
  and the bite request rises in the hold at or above the bite threshold
  (CHK-WDT-CLKSTOP-BITE).
* Leg W. The wakeup expiry follows the 64-bit threshold across the 32-bit
  boundary at prescaler 0, 1 and a drawn value of 2 to 15, with both half
  orders, within the same early and late count bounds, and a larger threshold
  expires later in count.
* Leg S. Eleven watchdog registers, each at its own offset and so on the lane
  that its offset selects (both lanes together), answer 32-bit accesses of four
  patterns with the value their access type gives; ``WDOG_COUNT`` reads never
  fall while counting.
* Leg L. ``WDOG_REGWEN`` stays 0 after a write of 1, and ``regwen`` and the four
  thresholds keep their values over ``dbg_rstb_i`` (VCS, full-CPU build only), a
  software engine reset and a ``sep_reset_n`` override (CHK-REGWEN-HOLD). Each
  event reads its reset load low in the pulse (``dbg_rst_l_probe_o``,
  ``hmac_gated_rst_n_probe_o``, ``dbg_sep_reset_n_o``; ``sep_cpu_reset_n_o`` for
  ``wdt_rst_ni``) and logs CTRL-REGWEN-HOLD-EVENT or CTRL-REGWEN-WDTRST-EVENT
  with the value read; a load that does not fall fails as CTRL-MISSING. A
  ``wdt_rst_ni`` pulse returns every watchdog timer register to its
  register-description reset value and clears the bark interrupt
  (CHK-REGWEN-WDTRST), and the leg then programs and locks the thresholds
  again, so each event of the drawn order starts locked. The cold reset does
  the same from a preloaded state (CHK-REGWEN-COLD;
  ``hw/sys/sep/doc/clk_rst.adoc``, Reset Architecture). With ``WDOG_REGWEN`` = 0,
  a ``WDOG_CTRL`` write does not change it, and writes to ``WDOG_COUNT`` and the
  wakeup registers land.
* Leg P. A pet restarts the watchdog count and holds off the bark; bark
  threshold 0 barks once enabled; a bark and then a bite threshold written at or
  below the running count fire; a bite threshold below the bark threshold bites
  at most ``CLKSTOP_PAST`` counts above it, with the bark line and status at 0
  (CHK-WDT-BITE-FIRST,
  ``hw/sys/sep/doc/watchdog.adoc:29``).
* Leg K. The wakeup timer at prescaler 4095 with threshold 0 and the count
  preloaded 16 below the low-word carry: periods per count, the expired status
  and ``WKUP_CAUSE`` at the first prescaler completion, and a ``WKUP_CTRL``
  write that restarts the prescaler after ``WKUP_THOLD_HI`` = 1 moves the
  threshold above the count. The 32-step run crosses the low-word carry and the
  threshold 0x1_0000_0000.
* Leg C. A hi/lo read of the wakeup count across a low-word carry, and the
  hi/lo/hi read.

``aon_timer.adoc`` is
``vendor/lowRISC/opentitan/overlay/regs/aon_timer/regs/gen/adoc/aon_timer.adoc``.
Expected values come from the register description (generated register
metadata), the written values and the timer text below, never from a DUT read.
The timer core runs on ``clk_wdt_i``: "``clk_wdt_i`` | Watchdog timer clock. The
watchdog register interface uses ``clk_i``, with clock-domain crossings to the
timer core." (``hw/sys/sep/doc/clk_rst.adoc:25-26``), and the timer domain uses
"the dedicated watchdog clock (``clk_wdt_i``)"
(``hw/sys/sep/doc/watchdog.adoc:23``). The OpenTitan ``aon_timer`` README
gives the count unit: "Once the timer is enabled, it increments on every tick
of the AON clock." (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:52``, the
watchdog); "Once the timer is enabled, it increments on every tick of the AON
clock, divided by a pre-scaler. The number of cycles per tick is one more than
the 12-bit WKUP_CTRL.prescaler field."
(``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:31-32``, the wakeup timer);
"there is a "bark" on every AON clock tick when the count is at least
WDOG_BARK_THOLD" (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:55``). So:

* CHK-WDT-RATE. In each watchdog run (``pause_in_sleep`` = 0), over the passes
  after the count leaves its start value, ``|dcount - E_wdt| <= A_c``, where
  ``dcount`` is the difference of the first and last count reads and ``E_wdt``
  the ``clk_wdt_i`` edges between them. ``A_c`` bounds the variation of the
  count-copy lag, so the bound holds for every healthy DUT by construction.
* CHK-WDT-BARK-TIME. In the runs that start from a count of 0, the
  ``clk_wdt_i`` periods from the count start to the status read that first shows
  the bark are at least ``WDOG_BARK_THOLD - A_c``, and the periods to the status
  read of the pass before it are below ``WDOG_BARK_THOLD + A``. The count start
  is measured from the DUT: for each count read, its ``clk_wdt_i`` edge index
  minus the count read. Control: at least one status read before the bark
  (``bark_pass`` >= 1), else CTRL-MISSING, because the late bound needs that
  read.
* CHK-WKUP-TIME. In wakeup runs 1 and 2, ``|dcount x (p + 1) - E_wdt| <= p + A_c``
  (``p``: the prescaler; ``p`` covers the tick phase at the two reads).
* CHK-WKUP-READ-SET. Paths are in ``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/``.
  The wakeup timer counts up (``README.md:13-15``), by one per ``p + 1`` ``clk_wdt_i``
  ticks (``README.md:31-32``), and the ``WKUP_CTRL`` write that enables it resets the
  prescaler count (``doc/registers.md:42``). Each count read of a wakeup run is high,
  low, high word, with the low word read again when the high words differ
  (``doc/programmers_guide.md:30-46``). It is at or above the read before it, the first one
  at or above the preload, and at or below
  ``preload + E(enable write issue, read done) // (p + 1)``. The upper bound takes
  no allowance: a lagging copy is never above the live count. A read above the upper
  bound is the carry case when its high word equals the high word of the upper bound and
  the count minus 2^32 is at or above the lower bound. It is logged as a FAIL and the
  leaf goes on, so the later checks also run; the leaf fails at its end, or with the next
  check that fails. No bound uses the value of that read. Every other read outside the
  bounds ends the leaf at once.
* Exact early bound (CHK-WDT-ORDER, CHK-WDT-MAX, CHK-WKUP-WIDE). On the
  ``clk_i`` edge where the bark line, the bite request or the wakeup bit of
  ``aon_wkup_probe_o`` first rises, the count tap (``wdt_wdog_count_o``, or the
  low word of ``aon_wkup_probe_o``) is at or above the threshold
  (``README.md:35,55-56``; for the watchdog, CHK-WDT-FIRE-NOT-EARLY: each "fires once
  the watchdog count reaches its own threshold", ``hw/sys/sep/doc/watchdog.adoc:29``),
  so an event fails when the tap is below the threshold at the rise. ``A`` stays
  only in the bounds on the bus reads. No text states the latency from the
  threshold to the rise at the bark and bite taps, so a watchdog compare that is
  early by no more than that latency is not distinguished; the wakeup bit is the
  unregistered output of the timer core, so an early wakeup fails with no
  allowance. INFO-WDT-BITE-LAT logs, for each run of CHK-WDT-ORDER
  and CHK-WDT-MAX, the count tap at the first bark and bite rise minus its
  threshold.

Each of these windows also requires ``dcount x (p + 1) > 2 x bound``, so a count
at half or twice the stated rate is outside the bound. CHK-WDT-ENABLE: with
``WDOG_CTRL.enable`` = 0 two ``WDOG_COUNT`` reads ``WDT_WAIT`` ``clk_wdt_i``
periods apart are equal and the bark stays 0; after the write of enable 1 two
such reads advance ("When set to 1, the watchdog timer will count.",
``vendor/lowRISC/opentitan/overlay/regs/aon_timer/regs/gen/adoc/aon_timer.adoc:105``;
"Each timer increases its count as long as its enable signal ... is set",
``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/doc/theory_of_operation.md:4``).
Control: CTRL-WDT-ENABLE (the count reaches 2 with enable 1 before the leg).
Environment choices (logged): the edge allowance ``a`` of leg R, the count
allowance ``A``, the clock period ``P_w`` of ``clk_wdt_i``, poll
bounds and wait lengths.

Legs L, P, K and C grade these sentences
(``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/`` is ``<aon>``, and
``vendor/lowRISC/opentitan/overlay/regs/aon_timer/regs/aon_timer.rdl`` is
``<aon_rdl>``). A read of
the timer returns a copy of the count from the clock-domain crossing ("Register
reads via the TL-UL interface (SYS domain) are synchronized to the slow clock (AON
domain)", ``<aon>/doc/theory_of_operation.md:25``). The copy is taken at or before
the read and may lag the live count by up to the allowance ``A_c``: no sentence gives
its age. A read follows the landing of every earlier write: "If software needs to guarantee
completion of a register write then it can read back the register value. This
will guarantee the completion of all previous writes to the peripheral."
(``<aon>/doc/theory_of_operation.md:27-28``). ``E(t0, t1)`` is the ``clk_wdt_i``
edges in (t0, t1].

* CHK-REGWEN-LOCK-SCOPE. ``WDOG_CTRL``, ``WDOG_BARK_THOLD`` and
  ``WDOG_BITE_THOLD`` carry ``regwen: "WDOG_REGWEN"``
  (``<aon>/data/aon_timer.hjson:257``, ``:274``, ``:287``); "Once cleared, the
  watchdog configuration will be locked until the next reset." (``:247``).
  ``WDOG_COUNT`` and ``WKUP_*`` carry no ``regwen`` (``:168-239``,
  ``:295-308``). With regwen 0 a ``WDOG_CTRL`` write reads back unchanged, and
  writes to ``WDOG_COUNT``, ``WKUP_CTRL``, ``WKUP_COUNT_HI/LO`` and
  ``WKUP_THOLD_HI/LO`` read back the written value. CTRL-REGWEN-LOCKED grades the
  thresholds: after a write to each with regwen 0, each reads back its value from
  before the lock, and each write has a completed AXI response (not a timeout);
  the line logs both read-backs and both response codes.
* CHK-WDT-PET. "Pet the watchdog by writing zero to the WDOG_COUNT register."
  (``<aon>/doc/programmers_guide.md:13``). The first count read after the pet is
  below the count read before it and at most ``E(pet write, read done)``.
* CHK-WDT-PET-HOLD. "To prevent the count reaching the bark or bite thresholds,
  software is expected to periodically reset the count" (``<aon>/README.md:57``).
  A pet at a count below ``WDOG_BARK_THOLD - 31`` gives a bark status of 0 on
  every status read up to one issued ``WDOG_BARK_THOLD + A + 1`` periods after
  the enable read-back, where an unpetted run barks (CHK-WDT-BARK-TIME).
  Controls: every count read of the hold window is below
  ``WDOG_BARK_THOLD - A_c``, so the petted count stays clear of the threshold
  (CTRL-MISSING otherwise); CTRL-WDT-PET-BARK: the same run barks later, at a
  count of at least ``WDOG_BARK_THOLD - A``.
* CHK-WDT-PET-BITE. A bite comes only "when the count is at least
  ``WDOG_BITE_THOLD``" (``<aon>/README.md:56``) and a pet "resets the count to
  zero" (``<aon>/README.md:57-58``; ``doc/programmers_guide.md:13``), so a pet
  after the bark and before the bite threshold keeps ``wdt_timer_rst_req_o`` at
  0 on every ``clk_i`` edge up to ``WDOG_BITE_THOLD + A + 1`` periods after the
  enable read-back, where an unpetted run bites; the bark status
  (``INTR_STATE.wdog_timer_bark``, rw1c, ``doc/registers.md:224``) stays 1
  until its write-1-to-clear and reads 0 after it. Bite threshold
  ``WDOG_BARK_THOLD + PET_BITE_GAP``. Controls: CTRL-WDT-PET-BITE, both
  thresholds of the run read back as written before the enable; the bark is
  set before the pet, and the count read before the pet is below
  ``WDOG_BITE_THOLD - A`` (CTRL-MISSING otherwise).
* CHK-WDT-THOLD-ZERO. "If the timer is enabled, there is a "bark" on every AON
  clock tick when the count is at least WDOG_BARK_THOLD." (``<aon>/README.md:55``).
  With ``WDOG_BARK_THOLD`` = 0 the bark status is 1 at the status read issued
  ``1 + A`` periods after the enable read-back. Control CTRL-WDT-THOLD-ZERO: the
  status is 0 with the timer disabled.
* CHK-WDT-THOLD-BELOW. ``:55`` and "If the timer is enabled, there is also a
  "bite" on every AON clock tick when the count is at least WDOG_BITE_THOLD."
  (``<aon>/README.md:56``). A bark threshold, then a bite threshold, written at
  or below a count read taken before the write give the bark status 1, then
  ``wdt_timer_rst_req_o`` = 1, ``1 + A`` periods after the threshold read-back.
  Control CTRL-WDT-THOLD-BELOW: each is 0 before its write.
* CHK-REGWEN-WDTRST (leg L). The watchdog reset "resets the watchdog timer and
  its registers" (``hw/sys/sep/doc/clk_rst.adoc:62``); "The `aon_timer`,
  including its registers, and its alert receivers are reset by the SEP watchdog
  reset ..., which asserts on cold reset and on every watchdog reset"
  (``hw/sys/sep/doc/watchdog.adoc:23``). After each ``wdt_rst_ni_i`` pulse of the
  drawn order, the first reads and the reads ``WDT_WAIT`` periods later give
  every register of ``AON`` its reset value from the generated register
  metadata (``regwen`` 1, ``<aon_rdl>:67``; the thresholds 0, ``<aon_rdl>:38``,
  ``:45``, ``:86``, ``:93``; the controls, counts, ``INTR_STATE`` and
  ``WKUP_CAUSE`` from the same file), and the bark interrupt (tap
  ``wdt_bark_probe_o``) reads 0. Control CTRL-REGWEN-WDTRST-ARMED: just before
  the pulse the five lock registers read their locked values; ``WDOG_CTRL``
  reads ``pause_in_sleep`` = 1 from the lock; ``WKUP_CAUSE`` reads 1 after one
  wakeup expiry from the locked threshold (a write cannot set it);
  ``WKUP_CTRL``, ``WKUP_COUNT_HI``, ``WKUP_COUNT_LO`` and ``WDOG_COUNT`` read
  the ``WDTRST_PRELOAD`` values written with ``WDOG_REGWEN`` = 0; both
  ``INTR_STATE`` bits read 1 after an ``INTR_TEST`` write; and the bark
  interrupt reads 1. Every register of ``AON`` reads unlike its reset value.
  CHK-REGWEN-COLD uses the same preload before the cold reset.
* CHK-BITE-CLEAR (legs T, P and H, at each held bite request). "A SEP bite
  asserts `wdt_rst_ni`, and this reset clears the bite. The capture holds the
  bite for at least one `clk_i` cycle" (``hw/sys/sep/doc/reset_controller.adoc:58-60``);
  the watchdog reset is ``wdt_rst_ni`` "captured by the 2-flop `u_wdt_rst_sync`"
  (``:56``), and its release to the timer domain is synchronized to ``clk_wdt_i``
  (``hw/sys/sep/doc/clk_rst.adoc:62``). No sentence states when the reset asserts
  in the timer domain. The bench does not feed the bite back, so the leaf holds
  ``wdt_rst_ni_i`` low until the request falls, for at most ``BITE_FALL_WDT``
  (4) ``clk_wdt_i`` periods, a logged environment bound wide enough for an
  asynchronous or a ``clk_wdt_i``-synchronized assertion, and then releases it.
  ``wdt_timer_rst_req_o`` reads 1 at the ``clk_i`` edge before the pulse
  (control) and at the first edge of the pulse, reads 0 within the bound, and
  stays 0 over ``BITE_STAY_CLKS`` ``clk_i`` cycles after the release. The
  ``clk_i`` edge of the fall is logged as INFO-BITE-CLEAR-EDGE and not graded.
  The request stays 0 because ``WDOG_CTRL.enable``
  resets to 0 ("When set to 1, the watchdog timer will count.",
  ``<aon_rdl>:73-74``) and a bite needs an enabled timer (``<aon>/README.md:56``).
  Controls of the same pulse: ``sep_cpu_reset_n_o`` reads 0 (the pulse reaches
  the SEP, ``clk_rst.adoc:60``), and the SEP reset tap ``dbg_sep_reset_n_o``
  stays 1 ("A watchdog reset restarts the CPU without asserting the
  boot-qualified SEP reset", ``clk_rst.adoc:60``), so the watchdog reset and not
  the SEP reset clears the bite. At the end of the stay window the bark
  interrupt (tap ``wdt_bark_probe_o``) reads 0, as ``INTR_STATE`` resets to 0,
  and the watchdog alert (tap ``wdt_alert_probe_o``) reads 0 on every edge from
  the edge before the pulse to the end of that window. A receiver that keeps
  its state over the pulse while its sender resets raises no alert in this
  window, so this clause does not show that the receivers take the watchdog
  reset.
* CHK-BITE-HOLD (whole leaf). ``wdt_timer_rst_req_o`` "Holds until `wdt_rst_ni`
  resets the watchdog." (``hw/sys/sep/doc/port_table.adoc:26``;
  ``doc/integrator/src/smu-sep.adoc:58-60``), and the watchdog reset is
  "Asserted by cold reset and by `wdt_rst_ni`" (``hw/sys/sep/doc/clk_rst.adoc:62``).
  A sampler reads ``wdt_timer_rst_req_o``, ``wdt_rst_ni_i`` and ``rst_ni`` in the
  read-only phase of every ``clk_i`` rising edge from the bring-up to the end of
  the leaf. A span opens at a request sample of 1 after a sample other than 1,
  with both resets high, and closes at the first sample where ``wdt_rst_ni_i`` or
  ``rst_ni`` reads 0. The request reads 1 at every other sample of a span; a span
  still open at the end of the leaf fails, and a leaf with no span fails as
  CTRL-MISSING. Every bite request of the leaf (the runs of leg T, leg H, and the
  threshold-below and bite-before-bark runs of leg P) ends in a CHK-BITE-CLEAR
  pulse.
* CHK-WDT-NO-SPURIOUS (whole leaf). The watchdog alert is ``fatal_fault``,
  raised on a fatal bus integrity fault (``<aon>/data/aon_timer.hjson:42-46``),
  and a bite needs an enabled timer at a count at or above ``WDOG_BITE_THOLD``
  (``<aon>/README.md:56``). Two ``SepBitWatch`` watchers read
  ``wdt_timer_rst_req_o`` and the alert tap ``wdt_alert_probe_o`` on every
  ``clk_i`` edge from the bring-up to the end of the leaf. The bite request
  does not rise in legs R, W, S, L, K and C (leg L holds the ``wdt_rst_ni_i``
  pulses and the cold reset); the alert does not rise in any leg, except from
  the ``ALERT_TEST`` write to the end of leg T. Controls on the same watchers:
  the alert rises after the ``ALERT_TEST`` write and the bite request rises in
  leg T (CTRL-MISSING otherwise).
* CHK-WKUP-PRESC-MAX. "The number of cycles per tick is one more than the
  12-bit WKUP_CTRL.prescaler field." (``<aon>/README.md:32``). At prescaler 4095
  the ``clk_wdt_i`` edges ``E`` over N = 32 consecutive count steps satisfy
  ``|E - N x 4096| < N/2``: a step is located to within the edges ``u`` of two
  back-to-back ``WKUP_COUNT_LO`` reads (edge indices taken at the pin before and
  after each read, plus one edge for an index taken in the time step of an
  edge), so ``E`` lies in a measured bracket of width ``u1 + u2 + 2``, and
  N x 4096 must lie in it. The width must be below N (CTRL-MISSING otherwise),
  so the measurement error is below N/2 and N x 4095 and N x 4097 fall outside.
  The steps after the enable and the restart writes against the write landing
  are logged only (the landing bracket is wider than one period of difference).
* CHK-WKUP-THOLD-ZERO. "Each time the pre-scaler completes when the count is at
  or above the threshold, two outputs become high" (``<aon>/README.md:35``); "The
  wakeup signal (`wkup_req_o`) stays high until software explicitly acknowledges
  it by software writing 0 to WKUP_CAUSE" (``<aon>/README.md:41``) and
  WKUP_CAUSE.cause is "AON timer requested wakeup, write 0 to clear."
  (``<aon>/data/aon_timer.hjson:350-351``). With
  threshold 0, the ``wkup_timer_expired`` status and ``WKUP_CAUSE`` read 0 at
  reads done at most 4096 periods after the enable write, and 1 at reads issued
  ``A`` periods after the count steps from the preload. Control
  CTRL-WKUP-THOLD-ZERO: those early reads exist.
* CHK-WKUP-RESTART. "Each write to the register resets the internal prescaler
  count." (``<aon>/data/aon_timer.hjson:171``). A ``WKUP_CTRL`` write of the same
  value, ``restart_gap`` periods after the ``WKUP_THOLD_HI`` write and the status
  and cause clears that follow the first count step, moves the next step: a read
  of the old count is issued at least 4096 periods after the first step.
* CHK-WKUP-CROSS-4095. The wakeup timer is a 64-bit timer read through
  ``WKUP_COUNT_HI`` and ``WKUP_COUNT_LO`` (``<aon>/README.md:29-30``), and the
  expired status and ``WKUP_CAUSE`` become high when the prescaler completes with
  the count at or above the threshold (``<aon>/README.md:35``, ``:41``). With the
  threshold 0x1_0000_0000 and both cleared: status and cause read 0 at count
  0xFFFF_FFF2; after the 32-step run (count 0x1_0000_0012) ``WKUP_COUNT_HI``
  reads 1 and status and cause read 1.
* CHK-WKUP-CARRY-READ. ``<aon>/doc/programmers_guide.md:24-29`` (a read of
  ``WKUP_COUNT_HI`` gives 0x1, the count then increments past the low-word
  carry, a read of ``WKUP_COUNT_LO`` gives the low word, and "The final 64-bit
  value of `0x1_0000_0000` is incorrect.") and the hi/lo/hi pseudo code
  (``:33-45``). At prescaler 0 with the count preloaded 256 below the carry: the
  HI read is 0x1, the LO read is the low word in its count bounds, the second HI
  read is 0x2, and the hi/lo/hi value is in its count bounds, above the hi/lo
  value. Count bounds: ``[preload + E(enable read-back, issue) - 1 - A_c, preload +
  E(enable write, completion)]``, one count per period (``<aon>/README.md:31-32``,
  prescaler 0). ``A_c`` covers the age of the count copy, which no sentence states.
  Control CTRL-WKUP-CARRY: the HI read completes fewer than 256
  periods after the enable write and the LO read is issued more than 256 + A_c
  periods after the read-back, so the carry falls between them even in a copy
  that lags by A_c.

The checks of legs P and K use ``A`` where a status crosses into ``clk_i``, the
same crossing that CHK-WDT-BARK-TIME bounds by ``A`` periods on every run, so a
healthy DUT cannot exceed it here. CHK-WDT-PET-BITE and the bite event of
CHK-WDT-THOLD-BELOW also use ``A`` in the wait before the last sample of
``wdt_timer_rst_req_o``, which does not cross into ``clk_i``. The count bounds of
CHK-WDT-PET, CHK-WKUP-PRESC-MAX and CHK-WKUP-RESTART use no allowance: a lagging
copy only lowers a CHK-WDT-PET read, and the two bracketed steps of CHK-WKUP-PRESC-MAX see the
same copy age while no synchronizer delay is armed. The lower count bounds of
CHK-WKUP-CARRY-READ use ``A_c`` for the age of the count copy.

``A_c`` is ``A`` plus the extra destination cycle that one synchronizer can take when
its random delay is armed (``env/sep_cdc_mode.py``: 0 or 1). It enters only the bounds
that rest on the age of the count copy: the rate bound of CHK-WDT-RATE and
CHK-WKUP-TIME, the early bound of CHK-WDT-BARK-TIME, CHK-WDT-INTRTEST-COUNT,
CHK-WDT-PAUSE-RUN, the count controls of CHK-WDT-PET-HOLD and CHK-WDT-BARK-REARM, the
lower bounds of CHK-WKUP-CARRY-READ and, with the delay armed, the bracket of
CHK-WKUP-PRESC-MAX. A late bound and a status crossing keep ``A``.

Leg H grades the count and the bite request. The timer core runs on
``clk_wdt_i`` (``hw/sys/sep/doc/clk_rst.adoc:25-26``;
``hw/sys/sep/doc/port_table.adoc:22``, "``clk_wdt_i`` ... 200 kHz clock for
watchdog timer."; ``hw/sys/sep/doc/watchdog.adoc:23``, the timer domain reset is
synchronized to ``clk_wdt_i``) and the count "increments on every tick of the
AON clock" (``<aon>/README.md:52``), so the count advances while ``clk_i`` is
stopped. ``wdt_timer_rst_req_o`` is "the bite reset request" (``watchdog.adoc:29``),
the bite occurs "on every
AON clock tick when the count is at least ``WDOG_BITE_THOLD``"
(``<aon>/README.md:56``), and the request is "driven on the AON domain"
(``<aon>/doc/theory_of_operation.md:9``), so it rises while ``clk_i`` is
stopped. The watchdog clock input is "independent of the system clock so that
the WDT can detect system clock failures"
(``doc/integrator/src/smu-sep.adoc:51-53``;
``doc/trm/src/clock_domains.adoc:84-86``). The leg enables the
watchdog from a count of 0 with a drawn bark and bite threshold, reads
``WDOG_COUNT`` once, and then holds ``clk_i`` low over ``N`` ``clk_wdt_i``
periods, ``N`` = the bite threshold minus the count tap at the hold start plus
``CLKSTOP_PAST`` (8, at least 4).

* CHK-WDT-CLKSTOP-COUNT. ``|dcount - E_wdt| <= 1``: ``dcount`` is the count tap
  ``wdt_wdog_count_o`` at the end of the hold minus the tap at its start, and
  ``E_wdt`` the ``clk_wdt_i`` rising edges counted at the pin between the two
  taps. The start tap is read at a ``clk_i`` falling edge, which can share a time
  step with a ``clk_wdt_i`` rise (both clocks start on the ``PHASE_GRID_PS``
  grid), so it may read before or after that increment; the end tap is read at a
  ``clk_wdt_i`` falling edge. A count that stops with ``clk_i`` (``dcount`` 0) or
  runs at half rate is outside the bound when ``E_wdt`` is at least
  ``CLKSTOP_MIN_E`` (CTRL-MISSING otherwise).
* CHK-WDT-CLKSTOP-BITE. The ``sep`` output ``wdt_timer_rst_req_o`` is 0 at the
  hold start (precondition), rises inside the hold, reads 1 at its end, and the
  count tap ``wdt_wdog_count_o`` at the rise is at or above the bite threshold.
  A bite comes "on every AON clock tick when the count is at least"
  ``WDOG_BITE_THOLD``; no text states whether that count is the value before or
  after the tick, or how many register stages lie between the bite and
  ``wdt_timer_rst_req_o``. The tap at the rise therefore reads the threshold or
  above under every reading, and a rise while the tap is below the threshold
  fails. A bite one tick early that reads the threshold at the rise is the
  legal value of another reading, so the exact offset is logged, not graded
  (``count_tap_before_rise``: the tap at the last ``clk_wdt_i`` falling edge
  before the rise). No upper latency bound is stated; the hold runs
  ``CLKSTOP_PAST`` ticks past the threshold. The line also logs the count taps
  at both ends of the hold, the ``clk_wdt_i`` edges between them, and the time
  and ``clk_wdt_i`` edge index of the rise.
* INFO-WDT-CLKSTOP-AFTER. After ``clk_i`` runs again: a ``WDOG_COUNT`` read, the
  bark status and the bite pin.
* CTRL-CLKI-STOPPED. No ``clk_i`` rising edge at the pin in the hold window, else
  the leaf fails: without it neither check shows anything about a stopped clock.

The leg ends as leg T does: the baseline sets the far thresholds and, when the
bite request holds, a ``wdt_rst_ni_i`` pulse clears it (CHK-BITE-CLEAR).

Checkers: CHK-REFCNT-RATE, CHK-REFCNT-PHASE, CHK-REFCNT-WRITE, CHK-REFCNT-LOW-CARRY,
CHK-REFCNT-RESET, CHK-REFCNT-SPACED, CHK-WDT-ORDER, CHK-WDT-THOLD-MONO, CHK-WDT-MAX,
CHK-WDT-INTRTEST, CHK-WKUP-WIDE, CHK-WKUP-LATER, CHK-WKUP-READ-SET,
CHK-WDT-SHAPE, CHK-WDT-COHERENT,
CHK-REGWEN-STICKY, CHK-REGWEN-HOLD, CHK-REGWEN-WDTRST, CHK-REGWEN-COLD, CHK-BITE-CLEAR,
CHK-BITE-HOLD, CHK-WDT-RATE, CHK-WDT-BARK-TIME, CHK-WKUP-TIME, CHK-REGWEN-LOCK-SCOPE, CHK-WDT-PET,
CHK-WDT-PET-HOLD, CHK-WDT-PET-BITE, CHK-WDT-THOLD-ZERO, CHK-WDT-THOLD-BELOW, CHK-WKUP-PRESC-MAX,
CHK-WKUP-THOLD-ZERO, CHK-WKUP-RESTART, CHK-WKUP-CROSS-4095, CHK-WKUP-CARRY-READ,
CHK-WDT-CLKSTOP-COUNT,
CHK-WDT-CLKSTOP-BITE, CHK-WDT-BARK-REARM, CHK-WDT-INTRTEST-COUNT, CHK-WDT-NO-SPURIOUS,
CHK-WDT-BITE-FIRST, CHK-WDT-FIRE-NOT-EARLY, CHK-WDT-PAUSE-RUN, CHK-WDT-ALERT-SRC13,
CHK-WDT-ENABLE.
Controls (not counted): CTRL-WDT-ENABLE, CTRL-WDT-INTRTEST-EN, CTRL-WDT-THOLD, CTRL-WDT-PAUSE,
CTRL-WKUP-SMALL, CTRL-WKUP-CAUSE, CTRL-REGWEN-LOCKED, CTRL-REGWEN-HOLD-EVENT, CTRL-REGWEN-WDTRST-ARMED,
CTRL-REGWEN-WDTRST-EVENT, CTRL-WDT-PET-BARK,
CTRL-WDT-THOLD-ZERO, CTRL-WDT-THOLD-BELOW, CTRL-WKUP-THOLD-ZERO, CTRL-WKUP-CARRY,
CTRL-CLKI-STOPPED, CTRL-REFCNT-SPACED, CTRL-WDT-PAUSE-RUN, CTRL-WDT-ALERT-RESP,
CTRL-WDT-ALERT-REACH, CTRL-WDT-INTRTEST-WKUP-CAUSE, CTRL-WDT-INTRTEST-DIS,
CTRL-WDT-PET-BITE, CTRL-WDT-INTR-WRITE, CTRL-WKUP-CAUSE-WRITE, CTRL-REGWEN-STICKY-WRITE,
CTRL-REGWEN-LOCK-WRITE, CTRL-FULL-CPU. CTRL-FULL-CPU is printed only on a failure.
Observations (not graded): every ``INFO-`` line that the leaf prints.

The graded window (owner code of this test) opens at leg R and closes for the
run-up of the enable leg, the pause-in-sleep run, leg H, the small wakeup control
runs, the preload before each ``wdt_rst_ni_i`` pulse and before the cold reset of leg L,
the CTRL-WDT-PET-BARK run, the count wait of CHK-WDT-THOLD-BELOW, the CHK-WDT-BITE-FIRST
run, and at the end of the leaf. The sampler holds every cell the window fills and
samples the held cells once, when the leaf writes the release bit of its pass
label after every check passed; a failing leaf writes the drop bit. The bark-line
cells of ``cp_thold_order`` fill only inside the graded runs of CHK-WDT-ORDER and
CHK-WDT-MAX, whose PASS line carries the bark-line clause (tap ``wdt_bark_probe_o``).
"""

from __future__ import annotations

import bisect

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, with_timeout
from cocotb.utils import get_sim_time
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import SepBitWatch
from env.sep_cdc_mode import cdc_extra_cycles
from env.sep_edge_timer import SepEdgeTimer, SepPinEdgeCounter
from env.sep_fabric_common import RESP_OKAY
from env.sep_fcov_gate import (
    TIMER_CONTRACT_PASS_DROP,
    TIMER_CONTRACT_PASS_ORDER_RUN,
    TIMER_CONTRACT_PASS_RELEASE,
    close_graded_window,
    open_graded_window,
    set_open_value_leg_pass,
    set_timer_contract_pass,
)
from env.sep_field_compare import field_compare
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import agg_from_pic
from env.sep_wkup_count_check import wkup_count_bounds
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL, WDT_TIMER
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_resp_handshake, take_handshake
from seq_lib.sep_sw_reset_seq import SepSwReset
from seq_lib.sep_wdt_aon_seq import (
    INTR_STATE,
    INTR_TEST,
    WDOG_BARK_THOLD,
    WDOG_BITE_THOLD,
    WDOG_COUNT,
    WDOG_CTRL,
    WDOG_REGWEN,
    WKUP_CAUSE,
    WKUP_COUNT_HI,
    WKUP_COUNT_LO,
    WKUP_CTRL,
    WKUP_THOLD_HI,
    WKUP_THOLD_LO,
    SepWdtAon,
)

TEST = "sep_timer_clock_contract_test"
M32 = 0xFFFF_FFFF
M64 = (1 << 64) - 1

REFCNT = SEP_CPU_CTRL.addr("REFERENCE_COUNTER")
REFCNT_FIELD = SEP_CPU_CTRL.field_mask("REFERENCE_COUNTER", "rc")
ALERT_TEST = WDT_TIMER.addr("ALERT_TEST")
ALERT_FATAL = WDT_TIMER.field_mask("ALERT_TEST", "fatal_fault")
BARK_BIT = WDT_TIMER.field_mask("INTR_STATE", "wdog_timer_bark")
WKUP_BIT = WDT_TIMER.field_mask("INTR_STATE", "wkup_timer_expired")
INTR_FIELDS = WDT_TIMER.mask("INTR_STATE")
WDOG_CTRL_FIELDS = WDT_TIMER.mask("WDOG_CTRL")
WDOG_EN = WDT_TIMER.field_mask("WDOG_CTRL", "enable")
WDOG_PAUSE = WDT_TIMER.field_mask("WDOG_CTRL", "pause_in_sleep")
WKUP_CTRL_FIELDS = WDT_TIMER.mask("WKUP_CTRL")
WKUP_EN = WDT_TIMER.field_mask("WKUP_CTRL", "enable")
WKUP_PRESC_LSB = WDT_TIMER.field_lsb("WKUP_CTRL", "prescaler")
REGWEN_FIELD = WDT_TIMER.field_mask("WDOG_REGWEN", "regwen")
CAUSE_FIELD = WDT_TIMER.field_mask("WKUP_CAUSE", "cause")

# Register name -> (address, field mask, RDL reset value).
AON = {
    name: (WDT_TIMER.addr(name), WDT_TIMER.mask(name), WDT_TIMER.reset(name))
    for name in (
        "WKUP_CTRL",
        "WKUP_THOLD_HI",
        "WKUP_THOLD_LO",
        "WKUP_COUNT_HI",
        "WKUP_COUNT_LO",
        "WDOG_REGWEN",
        "WDOG_CTRL",
        "WDOG_BARK_THOLD",
        "WDOG_BITE_THOLD",
        "WDOG_COUNT",
        "INTR_STATE",
        "WKUP_CAUSE",
    )
}
WALK_REGS = (
    "WKUP_CTRL",
    "WKUP_THOLD_HI",
    "WKUP_THOLD_LO",
    "WKUP_COUNT_HI",
    "WKUP_COUNT_LO",
    "WDOG_BARK_THOLD",
    "WDOG_BITE_THOLD",
)
THOLD_REGS = ("WDOG_BARK_THOLD", "WDOG_BITE_THOLD", "WKUP_THOLD_HI", "WKUP_THOLD_LO")
# Leg L, before each wdt_rst_ni pulse: values unlike the reset value, written to the
# registers that a write changes with WDOG_REGWEN = 0 (the wakeup timer is disabled,
# so its count holds; WDOG_COUNT takes the write while the watchdog is locked).
WDTRST_PRELOAD = {
    "WKUP_CTRL": (5 << WKUP_PRESC_LSB) & WKUP_CTRL_FIELDS & ~WKUP_EN,
    "WKUP_COUNT_HI": 0x0000_00A5,
    "WKUP_COUNT_LO": 0x5A5A_0001,
    "WDOG_COUNT": 0x0000_0001,
}

# Environment choices (logged; the specification gives no tolerance).
RATIOS = (2, 3, 5, 8, 13)
P_W = 8  # clk_wdt_i period in clk_i periods
EDGE_ALLOW = 2  # a: clk_ref_i edges
COUNT_ALLOW = 4  # A: clk_wdt_i counts
RATE_WAIT_REF = 400  # clk_ref_i periods between the two rate reads
POLL_GAP = 2  # clk_i cycles between poll reads of a register write
POLL_READS = 200  # bound on the poll reads of one register write
REFCNT_POLL = 400  # bound on the reads of the reload poll
WDT_WAIT = 64  # clk_wdt_i periods of the wait in the controls and leg L
SRC13_WINDOW = 4 * P_W * 16  # clk_i cycles of the PIC source 13 sample after ALERT_TEST
RESET_BOUND = 4_000  # clk_i cycles for a reset tap to read 1
OVRD_CYCLES = 24  # clk_i cycles the sep_reset_n override holds the reset
PULSE_CYCLES = 16  # clk_i cycles of a wdt_rst_ni or dbg_rstb_i pulse
BITE_FALL_WDT = 4  # clk_wdt_i periods bound on the bite fall in a wdt_rst_ni pulse
BITE_STAY_CLKS = WDT_WAIT * P_W  # clk_i cycles the bite stays 0 after the pulse release
PHASE_GRID_PS = 125  # grid of the drawn clock start phases (one tenth of a clk_i period)
REF_SETTLE = 64  # clk_ref_i cycles between the bring-up and the first rate read
WALK_RATIO = 5  # k of the phase walk: positions 0 to k - 1 of the clk_ref_i period
WALK_READS_MAX = 2 * WALK_RATIO  # bound on the phase-walk reads
TWO40 = 1 << 40
FAR = 1 << 33  # least distance of a reload value from the count before its write
WDOG_FAR_BARK = 0xFFFF_0000  # bark threshold far above every count of leg P
WDOG_FAR_BITE = 0xFFFF_FFF0  # bite threshold far above every count of leg P
PET_BITE_GAP = 64  # WDOG_BITE_THOLD - WDOG_BARK_THOLD of the pet-after-bark run
BITE_FIRST_BITE = 0x40  # bite threshold of the bite-before-bark run
BITE_FIRST_BARK = 0x400  # bark threshold of the bite-before-bark run
PRESC_MAX = WDT_TIMER.field_mask("WKUP_CTRL", "prescaler") >> WKUP_PRESC_LSB  # largest value
PRESC_EARLY = 64  # clk_wdt_i periods before an expected count step that a poll starts
PRESC_LATE = 512  # clk_wdt_i periods after an expected count step that a poll gives up
CARRY_MARGIN = 256  # counts from the leg K carry preload to the 32-bit carry
PRESC_RUN = 32  # N: count steps between the two bracketed steps of CHK-WKUP-PRESC-MAX
# Leg K count preload: 16 counts below the low-word carry, so the CHK-WKUP-PRESC-MAX run
# crosses the carry. It is written with the timer disabled (<aon>/doc/programmers_guide.md:55-56).
WKUP_K_PRELOAD = 0xFFFF_FFF0
# clk_wdt_i periods of the leg H hold past the bite threshold (at least 4), and the counts past
# the threshold that CHK-WDT-BITE-FIRST allows at the bite rise.
CLKSTOP_PAST = 8
CLKSTOP_RUN = 8  # clk_i cycles after the leg H restart before the first read
# Least E_wdt of the leg H hold at which a stopped count (dcount 0) and a half-rate count
# both miss the bound of 1 of CHK-WDT-CLKSTOP-COUNT.
CLKSTOP_MIN_E = 4
# Spaced reload pair of leg R. SPACED_MIN_REF: "separate consecutive writes by at least
# eight reference-clock periods" (doc/programmer/src/sep-smc-common.adoc:523-525).
SPACED_MIN_REF = 8
# Last clk_ref_i edge since a write at which a read can still be the previous count.
RELOAD_LAND = SPACED_MIN_REF + EDGE_ALLOW
SPACED_MAX_REF = 12  # largest drawn spacing (environment choice)
# clk_ref_i period of the pairs, in clk_i periods: longer than the issue-to-AW time of a
# write, and not one of RATIOS (the pairs are not a rate pass).
SPACED_RATIO = 16
SPACED_STAY_READS = 16  # reads after the first readback in the window that stay in it
# Bark re-arm of leg T: the new WDOG_BARK_THOLD is the count read after the bark plus a
# drawn gap in [REARM_GAP_LO, REARM_GAP_HI] clk_wdt_i periods (environment choice: wide
# enough for the threshold write, its read-back and the clear before the count gets there).
REARM_GAP_LO = 64
REARM_GAP_HI = 128
LEG_T_SALT = 0x7E_A12B  # salt of the leg T re-arm and INTR_TEST draw stream
W_C48_SALT = 0x48_C0A1  # salt of the leg R high-chunk carry reload draw
W_LC_SALT = 0x10_CA77  # salt of the leg R low-class carry reload draw
LC_BELOW_MAX = 32  # largest distance of the low-class carry reload below 0xFFFF_FFF0
# Negative control: the low-class carry reload is read before its carry.
_NEG_LOW_CARRY = "sep_neg_refcnt_low_carry"
# Legs whose every clk_i edge CHK-WDT-NO-SPURIOUS grades for a wdt_timer_rst_req_o rise.
# The other legs run bite requests on purpose.
NO_BITE_LEGS = ("R", "W", "S", "L", "K", "C")


async def _aw_handshake() -> int:
    """Simulation time (ps) of the next ``s_axi`` AW handshake.

    Sampled in ReadOnly after each ``clk_i`` edge, the phase that
    ``capture_resp_handshake`` uses for B, so the two times compare directly.
    """
    dut = cocotb.top
    while True:
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        if dut.s_axi_awvalid.value == 1 and dut.s_axi_awready.value == 1:
            return int(get_sim_time("ps"))


def _gap(order: list[int]) -> str:
    return ",".join(str(g) for g in order)


def _hexmap(regs: dict[str, int]) -> str:
    return ",".join(f"{n}:0x{v:x}" for n, v in regs.items())


def _level(sig) -> int | None:
    """A 1-bit ``sig`` as 0 or 1, or None when it reads X, Z or another unknown."""
    v = sig.value
    bits = getattr(v, "binstr", None)
    bits = (bits if bits is not None else str(v)).strip()
    return int(bits) if bits in ("0", "1") else None


class _Cfg:
    """Seed-drawn configuration of the leaf (single source of truth)."""

    def __init__(self, seed: int, sys_ps: int, *, dbg_cell: bool) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.ratios = list(RATIOS)
        rng.shuffle(self.ratios)
        # Start phases on a PHASE_GRID_PS grid, so every delay is exact at the
        # simulator precision.
        self.ref_phase_ps = [
            PHASE_GRID_PS * rng.randrange(0, k * sys_ps // PHASE_GRID_PS) for k in self.ratios
        ]
        self.wdt_phase_ps = PHASE_GRID_PS * rng.randrange(0, P_W * sys_ps // PHASE_GRID_PS)
        self.walk_targets = list(range(WALK_RATIO))
        rng.shuffle(self.walk_targets)
        # Reload values. Each value is at least FAR away from the count before its
        # write (the count after bring-up, the other reload value, and 2^40, the
        # arm value of the cold-reset step), so a read taken before the write
        # lands can never fall inside the window [W, W + edges + a].
        lim = (1 << 64) - (1 << 32)

        def far(w: int, others: tuple[int, ...]) -> bool:
            return w >= FAR and all(abs(w - o) > FAR for o in others)

        while True:
            w = rng.randrange(0, lim)
            if (w & M32) < 0xFFFF_FFF0 and far(w, (TWO40,)):
                self.w_lo = w
                break
        while True:
            w = (rng.randrange(0, lim >> 32) << 32) | rng.randrange(0xFFFF_FFF0, 1 << 32)
            if far(w, (TWO40, self.w_lo)):
                self.w_hi = w
                break
        self.reload_order = ["W_lo", "W_hi"]
        rng.shuffle(self.reload_order)
        # Third reload, always last: bits 47:4 all ones, so the count carries into
        # bits 63:48 within 16 clk_ref_i edges, with bit 55 set and bits 63:48 below
        # 0xFFFF so the carry does not wrap the count. It draws from its own salted
        # stream, so every draw above keeps its seed mapping.
        rng_c = SepSeededRng(seed ^ W_C48_SALT)
        while True:
            w = (rng_c.randrange(0x80, 0xFFFF) << 48) | 0xFFFF_FFFF_FFF0 | rng_c.randrange(0, 16)
            if (w >> 55) & 1 and far(w, (TWO40, self.w_lo, self.w_hi)):
                self.w_c48 = w
                break
        self.reload_order.append("W_c48")
        # Fourth reload, after the three above: low word lc_below below 0xFFFF_FFF0,
        # so it is in the low class and carries into bit 32 2^32 - low clk_ref_i
        # edges after the load. It draws from its own salted stream.
        rng_lc = SepSeededRng(seed ^ W_LC_SALT)
        self.lc_below = rng_lc.randrange(1, LC_BELOW_MAX + 1)
        while True:
            w = (rng_lc.randrange(0, lim >> 32) << 32) | (0xFFFF_FFF0 - self.lc_below)
            if far(w, (TWO40, self.w_lo, self.w_hi, self.w_c48)):
                self.w_lc = w
                break
        self.b = rng.randrange(32, 65)
        self.d = rng.randrange(self.b + 32, self.b + 65)
        self.b2 = rng.randrange(self.b + 32, self.b + 65)
        self.bm = rng.randrange(0xFFFF_FF00, 0xFFFF_FF11)
        self.dm = rng.randrange(self.bm + 32, self.bm + 49)
        self.p_m = rng.randrange(2, 16)
        self.presc = [0, 1, self.p_m]
        rng.shuffle(self.presc)
        self.p_m_order = rng.choice(("hi_first", "lo_first"))
        self.ts = rng.randrange(40, 201)
        self.g = rng.randrange(16, 33)
        self.r = rng.randrange(40, 57)
        self.walk_order = list(WALK_REGS)
        rng.shuffle(self.walk_order)
        self.walk_one = {name: 1 << rng.randrange(32) for name in WALK_REGS}
        self.walk_one["INTR"] = 1 << rng.randrange(2)
        self.walk_one["WDOG_CTRL"] = 1 << rng.randrange(2)
        self.walk_one["WKUP_CAUSE"] = 1 << rng.randrange(32)
        self.read_gaps = [rng.randrange(0, 41) for _ in range(64)]
        self.coh_bark = rng.randrange(0xFFFF_0000, 0xFFFF_8000)
        self.coh_bite = rng.randrange(self.coh_bark + 1, 1 << 32)
        self.xb, self.xd, self.xh, self.xl = (rng.randrange(1, 1 << 32) for _ in range(4))
        self.locked_b = self.xb ^ rng.randrange(1, 1 << 32)
        self.locked_d = self.xd ^ rng.randrange(1, 1 << 32)
        events = ["WDT_PULSE", "SW_RESET", "OVRD"] + (["DBG_PULSE"] if dbg_cell else [])
        rng.shuffle(events)
        self.events = events
        self.repeat = rng.randrange(1, 4)
        self.cold_bark = rng.randrange(1, 1 << 32)
        # Leg L lock scope: the bit flips of the locked WDOG_CTRL write and the
        # flips of the writable registers (each nonzero, so every write changes
        # the register).
        self.scope_ctrl_flip = rng.choice((WDOG_EN, WDOG_PAUSE, WDOG_EN | WDOG_PAUSE))
        self.scope_count_flip = rng.randrange(1, 1 << 32)
        self.scope_presc_flip = rng.randrange(1, PRESC_MAX + 1) << WKUP_PRESC_LSB
        self.scope_wk_flip = [rng.randrange(1, 1 << 32) for _ in range(4)]
        # Leg P: pet run bark threshold and pet count; the count at which a
        # threshold at or below the count is written, and its offsets.
        self.pb = rng.randrange(96, 161)
        self.pet_at = rng.randrange(self.pb // 2, self.pb - 31)
        self.below_c = rng.randrange(32, 65)
        self.below_off = rng.randrange(0, 17)
        self.bite_off = rng.randrange(0, 17)
        # Leg K: clk_wdt_i periods from the first count step to the restart write.
        self.restart_gap = rng.randrange(512, 1025)
        # Leg H: bark and bite thresholds of the clk_i hold run.
        self.hb = rng.randrange(32, 65)
        self.hd = rng.randrange(self.hb + 32, self.hb + 65)
        # Leg R spaced pairs (drawn after every other value, so the earlier draws do not
        # move): pair 0 is spaced SPACED_MIN_REF clk_ref_i edges, pair 1 a drawn d above
        # it. Each value is at least FAR away from every earlier reload value, the arm
        # value and the other value of its pair, so a read of the count before V2 lands
        # can never fall inside the window [V2, V2 + edges + a].
        self.spaced_d = [SPACED_MIN_REF, rng.randrange(SPACED_MIN_REF + 1, SPACED_MAX_REF + 1)]
        self.spaced = []
        seen = [TWO40, self.w_lo, self.w_hi, self.w_c48, self.w_lc]
        for _ in self.spaced_d:
            pair = []
            for _v in range(2):
                while True:
                    w = rng.randrange(0, lim)
                    if far(w, tuple(seen)):
                        break
                pair.append(w)
                seen.append(w)
            self.spaced.append(tuple(pair))
        # Leg T bark re-arm and INTR_TEST count steps draw from their own salted
        # stream, so every draw above keeps its seed mapping.
        rng_t = SepSeededRng(seed ^ LEG_T_SALT)
        self.rearm_gap = rng_t.randrange(REARM_GAP_LO, REARM_GAP_HI + 1)
        self.intrtest_order = [WKUP_BIT, BARK_BIT, WKUP_BIT | BARK_BIT]
        rng_t.shuffle(self.intrtest_order)

    def order_of(self, p: int) -> str:
        if p == 0:
            return "hi_first"
        if p == 1:
            return "lo_first"
        return self.p_m_order

    def patterns(self, name: str) -> list[int]:
        return [0, M32, self.walk_one[name], 0xA5A5_A5A5]


@pyuvm.test()
class sep_timer_clock_contract_test(sep_base_test):
    """REFERENCE_COUNTER, watchdog, wakeup timer, timer bus shape and WDOG_REGWEN."""

    required_evidence = (
        "CHK-REFCNT-RATE",
        "CHK-REFCNT-PHASE",
        "CHK-REFCNT-WRITE",
        "CHK-REFCNT-LOW-CARRY",
        "CHK-REFCNT-RESET",
        "CHK-REFCNT-SPACED",
        "CHK-WDT-ORDER",
        "CHK-WDT-THOLD-MONO",
        "CHK-WDT-MAX",
        "CHK-WDT-INTRTEST",
        "CHK-WKUP-WIDE",
        "CHK-WKUP-LATER",
        "CHK-WKUP-READ-SET",
        "CHK-WDT-SHAPE",
        "CHK-WDT-COHERENT",
        "CHK-REGWEN-STICKY",
        "CHK-REGWEN-HOLD",
        "CHK-REGWEN-WDTRST",
        "CHK-REGWEN-COLD",
        "CHK-BITE-CLEAR",
        "CHK-BITE-HOLD",
        "CHK-WDT-RATE",
        "CHK-WDT-BARK-TIME",
        "CHK-WKUP-TIME",
        "CHK-REGWEN-LOCK-SCOPE",
        "CHK-WDT-PET",
        "CHK-WDT-PET-HOLD",
        "CHK-WDT-PET-BITE",
        "CHK-WDT-THOLD-ZERO",
        "CHK-WDT-THOLD-BELOW",
        "CHK-WKUP-PRESC-MAX",
        "CHK-WKUP-THOLD-ZERO",
        "CHK-WKUP-RESTART",
        "CHK-WKUP-CROSS-4095",
        "CHK-WKUP-CARRY-READ",
        "CHK-WDT-CLKSTOP-COUNT",
        "CHK-WDT-CLKSTOP-BITE",
        "CHK-WDT-BARK-REARM",
        "CHK-WDT-INTRTEST-COUNT",
        "CHK-WDT-NO-SPURIOUS",
        "CHK-WDT-BITE-FIRST",
        "CHK-WDT-FIRE-NOT-EARLY",
        "CHK-WDT-PAUSE-RUN",
        "CHK-WDT-ALERT-SRC13",
        "CHK-WDT-ENABLE",
    )

    # -- primitives -----------------------------------------------------------

    def _now(self) -> int:
        return int(get_sim_time("ps"))

    def _edges(self, pin: str, t0: int, t1: int) -> int:
        """Rising edges of ``pin`` at the pin with a time in (t0, t1]."""
        e = self.pins.edge_times(pin)
        return bisect.bisect_right(e, t1) - bisect.bisect_right(e, t0)

    def _ref_pos(self, t: int, k: int) -> int:
        """Position of time ``t`` in the ``clk_ref_i`` period, 0 to ``k`` - 1.

        From the pin edge times: the offset of ``t`` after the last ``clk_ref_i``
        rising edge at or before it, in units of one k-th of that edge's period.
        """
        e = self.pins.edge_times("clk_ref_i")
        j = bisect.bisect_right(e, t) - 1
        return (t - e[j]) * k // (e[j] - e[j - 1])

    async def _refcnt_read(self) -> tuple[int, int]:
        """One 64-bit REFERENCE_COUNTER read. Returns (value, read-data sample time)."""
        task = cocotb.start_soon(capture_resp_handshake("r"))
        seq = SepAxiAccessSeq("refcnt_rd", op=SepAxiOp.READ, addr=REFCNT, length=8, size=3)
        await self.start_seq(seq)
        t = take_handshake(task)
        if not seq.resp_ok or t is None:
            raise AssertionError(f"REFERENCE_COUNTER read resp={seq.resp_code} t={t}")
        return seq.rdata & REFCNT_FIELD, t

    async def _refcnt_write(self, value: int) -> int:
        """One 64-bit REFERENCE_COUNTER write. Returns the B handshake time."""
        task = cocotb.start_soon(capture_resp_handshake("b"))
        seq = SepAxiAccessSeq(
            "refcnt_wr", op=SepAxiOp.WRITE, addr=REFCNT, wdata=value, length=8, size=3
        )
        await self.start_seq(seq)
        t = take_handshake(task)
        if not seq.resp_ok or t is None:
            raise AssertionError(f"REFERENCE_COUNTER write resp={seq.resp_code} t={t}")
        return t

    async def _rd(self, addr: int) -> int:
        return await self.wdt.read(addr)

    async def _wr(self, addr: int, value: int) -> None:
        await self.wdt.write(addr, value & M32)

    async def _wr_logged(self, tag: str, addr: int, value: int, what: str) -> None:
        """Write one timer register and log its B handshake as ``CTRL-<tag>``.

        For a write whose graded readback equals the value before it, this line
        shows that the write reached the DUT. A write with no B, or with a
        response other than OKAY, fails the leaf as ``CTRL-MISSING <tag>``.
        """
        wseq = SepAxiAccessSeq(
            f"{tag.lower()}_wr",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=value & M32,
            length=4,
            size=self.wdt._AXI_SIZE,
        )
        await self.start_seq(wseq)
        b_line = (
            f"{what} write=0x{value & M32:x} timed_out={int(wseq.timed_out)} "
            f"bresp={wseq.resp_code} expect={RESP_OKAY}"
        )
        if wseq.timed_out or wseq.resp_code != RESP_OKAY:
            raise AssertionError(f"CTRL-MISSING {tag}: {b_line}")
        self.logger.info("CTRL-%s: %s", tag, b_line)

    async def _poll_eq(self, name: str, addr: int, want: int, mask: int, chk: str) -> int:
        """Poll a timer register until its field bits equal ``want``. Returns the read."""
        got = 0
        for n in range(1, POLL_READS + 1):
            got = await self._rd(addr)
            if (got & mask) == (want & mask):
                return got
            await ClockCycles(cocotb.top.clk_i, POLL_GAP)
        raise AssertionError(
            f"{chk} FAIL: {name} never read 0x{want & mask:x} on mask 0x{mask:x} in "
            f"{POLL_READS} reads (last 0x{got:08x})"
        )

    async def _shape_before(self, name: str, addr: int, wv: int, mask: int, hold: int = 0) -> int:
        """Return a read of ``name`` whose field bits differ from ``wv``.

        When the register already holds ``wv``, the complement (with the ``hold``
        bits kept 0) is written and polled first, so the graded write of ``wv``
        must change the register and a dropped write fails its poll.
        """
        before = await self._rd(addr)
        if (before & mask) == (wv & mask):
            alt = ~wv & mask & ~hold
            await self._wr(addr, alt)
            before = await self._poll_eq(name, addr, alt, mask, "CHK-WDT-SHAPE")
        assert (before & mask) != (wv & mask), (
            f"CHK-WDT-SHAPE FAIL: {name} reads 0x{before & mask:x} before the write of "
            f"0x{wv & mask:x}; the write cannot be told from a dropped one"
        )
        return before

    async def _wait_wdt(self, periods: int) -> None:
        await ClockCycles(cocotb.top.clk_wdt_i, periods)

    async def _wait_high(self, sig, name: str) -> int:
        for n in range(1, RESET_BOUND + 1):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            if self.rd(sig, allow_unknown=True):
                await RisingEdge(cocotb.top.clk_i)
                return n
        raise AssertionError(f"{name} did not read 1 within {RESET_BOUND} clk_i cycles")

    async def _sample2_at_ar(self, sig_a, sig_b) -> tuple[int, int]:
        """``sig_a`` and ``sig_b`` at the next s_axi AR handshake (read-only phase)."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if dut.s_axi_arvalid.value == 1 and dut.s_axi_arready.value == 1:
                return self.rd(sig_a), self.rd(sig_b)

    async def _wdt_phase_at_ar(self) -> tuple[int, int]:
        """clk_i periods since the last clk_wdt_i rise, and the clk_i count, at the next AR."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if dut.s_axi_arvalid.value == 1 and dut.s_axi_arready.value == 1:
                last = self.pins.edges["clk_wdt_i"][-1]
                return (self._now() - last) // self.sys_ps, self.pins.count["clk_i"]

    def _gate(self, on: bool) -> None:
        self._win = on
        if on:
            open_graded_window(TEST, self.logger)
        else:
            close_graded_window(self.logger)

    def _fail(self, msg: str) -> None:
        """Close the graded window, then fail the leaf with ``msg``."""
        self._gate(False)
        raise AssertionError(msg)

    async def _ungraded(self) -> bool:
        """Close the graded window over a control step. Returns the window state before."""
        await RisingEdge(cocotb.top.clk_i)
        was = self._win
        self._gate(False)
        return was

    async def _regraded(self, was: bool) -> None:
        """Open the graded window again after a control step, if it was open before."""
        await RisingEdge(cocotb.top.clk_i)
        if was:
            self._gate(True)

    def _tc_write(self, bits: int) -> None:
        self._tc = bits
        set_timer_contract_pass(bits, self.logger)

    async def _tc_order_run(self, on: bool) -> None:
        """Raise or lower the graded-run bit of the pass label after a clk_i edge."""
        await RisingEdge(cocotb.top.clk_i)
        bits = (
            self._tc | TIMER_CONTRACT_PASS_ORDER_RUN
            if on
            else self._tc & ~TIMER_CONTRACT_PASS_ORDER_RUN
        )
        self._tc_write(bits)

    async def _tc_release(self) -> None:
        """Pulse the release bit of the pass label after every check of the leaf passed.

        The sampler holds every legal cell of this owner at its event and samples
        the held cells on the rise of ``TIMER_CONTRACT_PASS_RELEASE``. The write runs
        after a clock edge, never in a read-only phase.
        """
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        self._tc_write(self._tc | TIMER_CONTRACT_PASS_RELEASE)
        await ClockCycles(dut.clk_i, 2)
        self._tc_write(self._tc & ~TIMER_CONTRACT_PASS_RELEASE)

    # -- leg R ------------------------------------------------------------------

    async def _reload_poll(
        self, tw: int, w: int, old: tuple[int, int], chk: str
    ) -> tuple[int, int, int, int]:
        """Poll REFERENCE_COUNTER after a write of ``w`` (B handshake at ``tw``), grading every read.

        ``old`` is a count and its time from before the write. With e the
        ``clk_ref_i`` edges since ``tw``, each read is one of two counts, and any
        other value fails at that read:

        * the written count, in [w + max(0, e - RELOAD_LAND), w + e + a] ("at or just
          above the written value", hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:20);
        * up to e = RELOAD_LAND, the previous count: not below the old read before it
          and at most the edges since ``old`` plus ``a`` above ``old`` ("The readback
          keeps the previous count until the reload lands",
          doc/programmer/src/sep-smc-common.adoc:521-522; "never returns a mix of the
          old and new count", doc/trm/src/clock_domains.adoc:114).

        A load that is off by no more than the window width, 8 + 2 x ``a``, and that
        shows no read below ``w``, can pass. Returns (first readback of the written
        count, polls, edges since the write, reads of the previous count).
        """
        v_old, t_old = old
        prev = v_old
        for polls in range(1, REFCNT_POLL + 1):
            v, t = await self._refcnt_read()
            e = self._edges("clk_ref_i", tw, t)
            lo, hi = w + max(0, e - RELOAD_LAND), w + e + EDGE_ALLOW
            if lo <= v <= hi:
                return v, polls, e, polls - 1
            old_hi = v_old + self._edges("clk_ref_i", t_old, t) + EDGE_ALLOW
            if e > RELOAD_LAND or not prev <= v <= old_hi:
                self._fail(
                    f"{chk} FAIL: W=0x{w:016x} read {polls} 0x{v:016x} E={e} not in "
                    f"[0x{lo:016x}, 0x{hi:016x}] and not the previous count in "
                    f"[0x{prev:016x}, 0x{old_hi:016x}] (allowed up to E={RELOAD_LAND})"
                )
            prev = v
        self._fail(f"{chk} FAIL: W=0x{w:016x} not read back in {REFCNT_POLL} reads")

    async def _leg_r(self) -> None:
        cfg = self.tcfg
        dut = cocotb.top
        sys_ps = self.sys_ps
        # The counter leaves reset through a reset synchronizer on clk_ref_i whose
        # latency the specification does not state; the rate passes start after it.
        await ClockCycles(dut.clk_ref_i, REF_SETTLE)
        for idx, k in enumerate(cfg.ratios):
            if idx:
                await FallingEdge(dut.clk_ref_i)
                self.restart_clock(
                    "clk_ref_i", k * self.cfg.sys_clk_period_ns, cfg.ref_phase_ps[idx]
                )
                await ClockCycles(dut.clk_ref_i, 8)
            self.logger.info(
                "INFO-LEG-R ratio=%d clk_ref_period_ps=%d start_phase_ps=%d",
                k,
                k * sys_ps,
                cfg.ref_phase_ps[idx],
            )
            r1, t1 = await self._refcnt_read()
            await ClockCycles(dut.clk_ref_i, RATE_WAIT_REF)
            r2, t2 = await self._refcnt_read()
            delta = r2 - r1
            e = self._edges("clk_ref_i", t1, t2)
            n = self._edges("clk_i", t1, t2)
            diff = abs(delta - e)
            line = f"k={k} delta={delta} E_ref={e} abs_diff={diff} clk_i_cycles={n} allowance={EDGE_ALLOW}"
            assert diff <= EDGE_ALLOW, f"CHK-REFCNT-RATE FAIL: {line}"
            assert abs(delta - n) * 4 > n, (
                f"CHK-REFCNT-RATE FAIL: delta within 25% of clk_i: {line}"
            )
            if abs(n - k * e) > k:
                self._fail(f"CTRL-MISSING CHK-REFCNT-RATE: clk_ref_i is not clk_i / {k}: {line}")
            self.logger.info("CHK-REFCNT-RATE PASS: %s", line)
            if k == WALK_RATIO:
                # Each gap (0 to k - 1 clk_i cycles) aims the next read-data sample at
                # the next unreached target position. One clk_i cycle moves the
                # position by one, so the gap is the target minus the position of the
                # previous sample minus the completion-to-completion cycles of a gap-0
                # read (lat, measured on each read), mod k. Claim: the completing clk_i
                # edge of the walk reads takes every position of the clk_ref_i period
                # (CHK-REFCNT-PHASE in hw/sys/sep/dv/docs/test_contracts/memory_boot_reset.adoc,
                # cp_xdomain_phase in hw/sys/sep/dv/docs/SEP_FCOV.adoc).
                prev, tp = r2, t2
                pos_prev = self._ref_pos(tp, k)
                lat = 0
                deltas, edges, diffs, gaps, positions = [], [], [], [], []
                for _ in range(WALK_READS_MAX):
                    left = [p for p in cfg.walk_targets if p not in positions]
                    if not left:
                        break
                    g = (left[0] - pos_prev - lat) % k
                    if g:
                        await ClockCycles(dut.clk_i, g)
                    v, t = await self._refcnt_read()
                    d = v - prev
                    ee = self._edges("clk_ref_i", tp, t)
                    assert v >= prev, (
                        f"CHK-REFCNT-PHASE FAIL: read fell 0x{prev:x} -> 0x{v:x} gap={g}"
                    )
                    pos_prev = self._ref_pos(t, k)
                    lat = (self._edges("clk_i", tp, t) - g) % k
                    deltas.append(d)
                    edges.append(ee)
                    diffs.append(abs(d - ee))
                    gaps.append(g)
                    positions.append(pos_prev)
                    prev, tp = v, t
                line = (
                    f"k={k} gaps={_gap(gaps)} positions={_gap(positions)} "
                    f"targets={_gap(cfg.walk_targets)} reads={len(positions)} deltas={deltas} "
                    f"E_ref={edges} monotone=1 max_abs_diff={max(diffs)} allowance={EDGE_ALLOW}"
                )
                assert max(diffs) <= EDGE_ALLOW, f"CHK-REFCNT-PHASE FAIL: {line}"
                if min(edges) <= EDGE_ALLOW:
                    self._fail(
                        f"CTRL-MISSING CHK-REFCNT-PHASE: a step of {min(edges)} edges is not "
                        f"above the allowance, so a stopped count would pass it: {line}"
                    )
                if set(positions) != set(range(k)):
                    self._fail(f"CTRL-MISSING CHK-REFCNT-PHASE: not all {k} positions: {line}")
                self.logger.info("CHK-REFCNT-PHASE PASS: %s", line)

        # Reload: W_lo and W_hi in the drawn order, then W_c48.
        reload_value = {"W_lo": cfg.w_lo, "W_hi": cfg.w_hi, "W_c48": cfg.w_c48}
        for tag in cfg.reload_order:
            w = reload_value[tag]
            old = await self._refcnt_read()
            tw = await self._refcnt_write(w)
            first, polls, e_w, stale = await self._reload_poll(tw, w, old, "CHK-REFCNT-WRITE")
            prev = first
            for _ in range(16):
                v, _t = await self._refcnt_read()
                assert v >= prev, f"CHK-REFCNT-WRITE FAIL: read fell 0x{prev:x} -> 0x{v:x}"
                prev = v
            while self._edges("clk_ref_i", tw, self._now()) < 32:
                await RisingEdge(dut.clk_ref_i)
            last, t = await self._refcnt_read()
            assert last >= prev, f"CHK-REFCNT-WRITE FAIL: read fell 0x{prev:x} -> 0x{last:x}"
            e = self._edges("clk_ref_i", tw, t)
            lo, hi = w + e - RELOAD_LAND, w + e + EDGE_ALLOW
            assert lo <= last <= hi, (
                f"CHK-REFCNT-WRITE FAIL: W=0x{w:016x} last read 0x{last:016x} E={e} not in "
                f"[0x{lo:016x}, 0x{hi:016x}]"
            )
            carry = int((w & M32) >= 0xFFFF_FFF0)
            want_hi = (w >> 32) + carry
            assert (last >> 32) == want_hi, (
                f"CHK-REFCNT-WRITE FAIL: W=0x{w:016x} high word 0x{last >> 32:x} after 32 "
                f"edges, expected 0x{want_hi:x} (carry={carry})"
            )
            self.logger.info(
                "CHK-REFCNT-WRITE PASS: W=0x%016x first_readback=0x%016x polls=%d monotone=1 "
                "carry=%d E_w=%d stale_reads=%d last=0x%016x E_last=%d "
                "last_window=[0x%016x, 0x%016x]",
                w,
                first,
                polls,
                carry,
                e_w,
                stale,
                last,
                e,
                lo,
                hi,
            )

        await self._low_carry_reload()

        # Spaced pairs: two writes SPACED_MIN_REF or more clk_ref_i edges apart, no poll
        # between them.
        await self._spaced_clock()
        for idx, d in enumerate(cfg.spaced_d):
            v1, v2 = cfg.spaced[idx]
            await self._spaced_pair(idx, v1, v2, d)

        # Cold reset with the counter armed at 2^40 or above.
        old = await self._refcnt_read()
        tw = await self._refcnt_write(TWO40)
        armed, polls, e_a, stale = await self._reload_poll(tw, TWO40, old, "CHK-REFCNT-RESET")
        self.logger.info(
            "INFO-REFCNT-ARMED LOG: armed_readback=0x%016x polls=%d E_since_write=%d stale_reads=%d",
            armed,
            polls,
            e_a,
            stale,
        )
        rises = len(self.rst_timer.rises())
        await self.pulse_rst_ni(hold_cycles=PULSE_CYCLES, release_bound=RESET_BOUND)
        t_rel = self.rst_timer.rises()[rises]
        r_r, t_r = await self._refcnt_read()
        e_r = self._edges("clk_ref_i", t_rel, t_r)
        assert r_r < TWO40 and r_r <= e_r + EDGE_ALLOW, (
            f"CHK-REFCNT-RESET FAIL: armed_readback=0x{armed:x} first_read=0x{r_r:x} "
            f"E_since_release={e_r} allowance={EDGE_ALLOW}"
        )
        prev = r_r
        for _ in range(16):
            v, _t = await self._refcnt_read()
            assert v >= prev, f"CHK-REFCNT-RESET FAIL: read fell 0x{prev:x} -> 0x{v:x}"
            prev = v
        assert prev > r_r, f"CHK-REFCNT-RESET FAIL: no increase after the reset (0x{r_r:x})"
        self.logger.info(
            "CHK-REFCNT-RESET PASS: armed_readback=0x%016x first_read=0x%x E_since_release=%d "
            "last=0x%x",
            armed,
            r_r,
            e_r,
            prev,
        )

    async def _low_carry_reload(self) -> None:
        """CHK-REFCNT-LOW-CARRY: a low-class reload read first after its carry into bit 32.

        A reload "crosses into the reference-clock domain in at most three
        reference-clock periods plus three CPU-clock periods", eight being "a
        margin over that window" (doc/programmer/src/sep-smc-common.adoc:526-528),
        and the counter then counts each clk_ref_i edge. W has low word
        0xFFFF_FFF0 - lc_below. The leaf reads nothing until
        2^32 - low(W) + SPACED_MIN_REF + EDGE_ALLOW edges have passed since the B
        of W, so the first read must be in [W + e - SPACED_MIN_REF - a, W + e + a]
        (e: edges from the B to the read) and above the carry: its high word is the
        written high word + 1. A DUT that drops the load, loads late, does not
        carry from bit 31 or carries twice reads outside that span or with another
        high word.
        """
        cfg = self.tcfg
        dut = cocotb.top
        chk = "CHK-REFCNT-LOW-CARRY"
        w = cfg.w_lc
        wait = RELOAD_LAND
        if _NEG_LOW_CARRY not in cocotb.plusargs:
            wait += (1 << 32) - (w & M32)
        tw = await self._refcnt_write(w)
        while self._edges("clk_ref_i", tw, self._now()) < wait:
            await RisingEdge(dut.clk_ref_i)
        v, t = await self._refcnt_read()
        e = self._edges("clk_ref_i", tw, t)
        lo = w + e - RELOAD_LAND
        hi = w + e + EDGE_ALLOW
        want_hi = (w >> 32) + 1
        line = (
            f"W=0x{w:016x} below_fff0={cfg.lc_below} first_read=0x{v:016x} E_w={e} "
            f"window=[0x{lo:016x}, 0x{hi:016x}] high=0x{v >> 32:x} want_high=0x{want_hi:x}"
        )
        if not (lo <= v <= hi) or (v >> 32) != want_hi:
            self._fail(f"{chk} FAIL: {line}")
        self.logger.info("%s PASS: %s", chk, line)

    async def _spaced_clock(self) -> None:
        """Run ``clk_ref_i`` at SPACED_RATIO with its rising edges half a ``clk_i`` period off.

        The clock restarts on a ``clk_i`` rising edge, so no ``clk_ref_i`` rising edge
        meets a ``clk_i`` rising edge; the bench edge count of the pair then equals the
        count that the FCOV sampler takes at the ``clk_i`` edges of the handshakes.
        """
        dut = cocotb.top
        phase = PHASE_GRID_PS * max(1, (self.sys_ps // 2) // PHASE_GRID_PS)
        await FallingEdge(dut.clk_ref_i)
        await RisingEdge(dut.clk_i)
        self.restart_clock("clk_ref_i", SPACED_RATIO * self.cfg.sys_clk_period_ns, phase)
        await ClockCycles(dut.clk_ref_i, 8)
        self.logger.info(
            "INFO-LEG-R spaced ratio=%d clk_ref_period_ps=%d start_phase_ps=%d",
            SPACED_RATIO,
            SPACED_RATIO * self.sys_ps,
            phase,
        )

    async def _spaced_pair(self, idx: int, v1: int, v2: int, d: int) -> None:
        """CHK-REFCNT-SPACED: of two writes d clk_ref_i edges apart, the second one holds.

        Spec: "separate consecutive writes by at least eight reference-clock
        periods" (doc/programmer/src/sep-smc-common.adoc:523-525), and the readback
        is "at or just above the written value"
        (hw/sys/sep/regs/gen/adoc/blocks/sep_cpu_ctrl.adoc:103-106). V1 is written,
        then V2 with no read between, d edges after the B handshake of V1 (counted
        to the AW handshake of V2, which is at least the separation of any other
        reading of the rule). Each poll read must be the count of V1 or the count of
        V2 (``_reload_poll``, edges counted from the B of V2), and the next
        SPACED_STAY_READS reads must stay monotone and at most the edges plus a
        above V2. A DUT that loses V2 while V1 crosses the clock domain, or lets V1
        land after V2, never reads V2 or leaves its window: V1 and V2 are more than
        2^33 apart.
        """
        dut = cocotb.top
        p = self.sys_ps
        chk = "CHK-REFCNT-SPACED"
        tb1 = await self._refcnt_write(v1)
        while self._edges("clk_ref_i", tb1 + p, self._now()) < d:
            await RisingEdge(dut.clk_ref_i)
            await ReadOnly()
        await RisingEdge(dut.clk_i)
        aw_task = cocotb.start_soon(_aw_handshake())
        tb2 = await self._refcnt_write(v2)
        taw = take_handshake(aw_task)
        if taw is None:
            self._fail(f"CTRL-MISSING {chk}: pair={idx} no AW handshake seen for V2")
        # The sampler takes each handshake at the clk_i edge after it; count the same span.
        d_seen = self._edges("clk_ref_i", tb1 + p, taw + p)
        ref = self.pins.edge_times("clk_ref_i")
        lo = bisect.bisect_right(ref, tb1)
        hi = bisect.bisect_right(ref, taw + p)
        on_clk = sum(1 for t in ref[lo:hi] if (t - tb1) % p == 0)
        ctrl = (
            f"pair={idx} d_planned={d} d_seen={d_seen} t_b1={tb1} t_aw2={taw} t_b2={tb2} "
            f"ref_edges_on_clk_i={on_clk}"
        )
        if d_seen != d or on_clk:
            self._fail(f"CTRL-MISSING {chk}: {ctrl}")
        self.logger.info("CTRL-REFCNT-SPACED: %s", ctrl)
        want = v2
        first, polls, e_2, stale = await self._reload_poll(tb2, want, (v1, tb1), chk)
        self.logger.info(
            "INFO-REFCNT-SPACED-LAT: pair=%d polls=%d stale_reads=%d E_since_b2=%d",
            idx,
            polls,
            stale,
            e_2,
        )
        prev = first
        bound = first
        for n in range(1, SPACED_STAY_READS + 1):
            v, t = await self._refcnt_read()
            bound = v2 + self._edges("clk_ref_i", tb2, t) + EDGE_ALLOW
            if not (prev <= v <= bound):
                self._fail(
                    f"{chk} FAIL: pair={idx} V2=0x{v2:016x} stay read {n} 0x{v:016x} not in "
                    f"[0x{prev:016x}, 0x{bound:016x}] (V1=0x{v1:016x} d={d})"
                )
            prev = v
        self.logger.info(
            "%s PASS: pair=%d d=%d V1=0x%016x V2=0x%016x first_readback=0x%016x polls=%d "
            "stale_reads=%d E_since_b2=%d stay_reads=%d monotone=1 last=0x%016x last_bound=0x%016x",
            chk,
            idx,
            d,
            v1,
            v2,
            first,
            polls,
            stale,
            e_2,
            SPACED_STAY_READS,
            prev,
            bound,
        )

    # -- leg T ------------------------------------------------------------------

    async def _wdt_baseline(self, bx: int, dx: int, c0: int) -> None:
        dut = cocotb.top
        for attempt in (0, 1):
            await self._wr(WDOG_CTRL, 0)
            await self._wr(INTR_STATE, BARK_BIT)
            await self._wr(WDOG_COUNT, c0)
            await self._wr(WDOG_BARK_THOLD, bx)
            await self._wr(WDOG_BITE_THOLD, dx)
            ok = False
            cnt = st = req = 0
            for _ in range(POLL_READS):
                cnt = await self._rd(WDOG_COUNT)
                st = await self._rd(INTR_STATE)
                req = self.rd(dut.wdt_timer_rst_req_o)
                if cnt == c0 and not (st & BARK_BIT) and not req:
                    ok = True
                    break
                await ClockCycles(dut.clk_i, POLL_GAP)
            if ok:
                return
            if attempt == 0 and cnt == c0 and not (st & BARK_BIT) and req:
                # The bite request holds until wdt_rst_ni asserts; the watchdog
                # reset clears it (reset_controller.adoc:58-60).
                self.logger.info("INFO-WDT-BITE-HOLD: wdt_timer_rst_req_o=1 at the baseline")
                await self._bite_clear("baseline")
                continue
            break
        raise AssertionError(
            f"WDT baseline failed: WDOG_COUNT=0x{cnt:x} (want 0x{c0:x}) INTR_STATE=0x{st:x} "
            f"wdt_timer_rst_req_o={req}"
        )

    async def _bite_clear(self, where: str) -> None:
        """CHK-BITE-CLEAR: a ``wdt_rst_ni_i`` pulse clears a held bite request.

        ``wdt_timer_rst_req_o`` reads 1 at the ``clk_i`` edge before the pulse
        (control) and at edge 1 of the pulse ("The capture holds the bite for at
        least one `clk_i` cycle", reset_controller.adoc:59-60). The pulse holds
        until the request reads 0, for at most ``BITE_FALL_WDT`` ``clk_wdt_i``
        periods (environment bound; no sentence times the assertion in the timer
        domain), and the request stays 0 over ``BITE_STAY_CLKS`` cycles after the
        release (``WDOG_CTRL.enable`` resets to 0). At the end of that window the
        bark interrupt (tap ``wdt_bark_probe_o``) reads 0, as ``INTR_STATE``
        resets to 0, and the watchdog alert (tap ``wdt_alert_probe_o``) reads 0 on
        every edge from the edge before the pulse. A receiver that keeps its state
        over the pulse while its sender resets raises no alert in this window, so
        this clause does not show the receiver reset. The fall edge is logged
        as INFO-BITE-CLEAR-EDGE. Controls: ``sep_cpu_reset_n_o`` reads 0 in the
        pulse and ``dbg_sep_reset_n_o`` (the SEP reset) stays 1 over the pulse
        and the stay window (clk_rst.adoc:60).
        """
        dut = cocotb.top
        seed = self.tcfg.seed
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        before = self.rd(dut.wdt_timer_rst_req_o)
        bark_before = self.rd(dut.wdt_bark_probe_o)
        srn_low = int(not self.rd(dut.dbg_sep_reset_n_o))
        alert_high = self.rd(dut.wdt_alert_probe_o)
        await RisingEdge(dut.clk_i)
        dut.wdt_rst_ni_i.value = 0
        mark = self.pins.mark()
        trace = []
        cpu_low = 0
        fall = None
        wdt_edges = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            v = self.rd(dut.wdt_timer_rst_req_o)
            trace.append(v)
            cpu_low |= int(not self.rd(dut.sep_cpu_reset_n_o))
            srn_low |= int(not self.rd(dut.dbg_sep_reset_n_o))
            alert_high += self.rd(dut.wdt_alert_probe_o)
            wdt_edges = self.pins.since(mark, "clk_wdt_i")
            if not v:
                fall = len(trace)
                break
            if wdt_edges >= BITE_FALL_WDT:
                break
        await RisingEdge(dut.clk_i)
        dut.wdt_rst_ni_i.value = 1
        stay_high = 0
        for _ in range(BITE_STAY_CLKS):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            stay_high += self.rd(dut.wdt_timer_rst_req_o)
            srn_low |= int(not self.rd(dut.dbg_sep_reset_n_o))
            alert_high += self.rd(dut.wdt_alert_probe_o)
        bark_after = self.rd(dut.wdt_bark_probe_o)
        await RisingEdge(dut.clk_i)
        await self._wait_high(dut.sep_cpu_reset_n_o, "sep_cpu_reset_n_o")
        self.n_bite_clear += 1
        self.logger.info(
            "INFO-BITE-CLEAR-EDGE: seed=%d where=%s n=%d fall_clk_i_edge=%s clk_wdt_i_edges=%d",
            seed,
            where,
            self.n_bite_clear,
            fall,
            wdt_edges,
        )
        line = (
            f"seed={seed} where={where} n={self.n_bite_clear} before={before} "
            f"pulse_trace={''.join(str(v) for v in trace)} fell={int(fall is not None)} "
            f"bound_wdt={BITE_FALL_WDT} clk_wdt_i_edges={wdt_edges} stay_clks={BITE_STAY_CLKS} "
            f"stay_high={stay_high} bark_before={bark_before} bark_after={bark_after} "
            f"alert_high={alert_high} cpu_reset_low={cpu_low} sep_reset_low={srn_low}"
        )
        if not before or not cpu_low or srn_low:
            raise AssertionError(f"CTRL-MISSING CHK-BITE-CLEAR: {line}")
        clauses = (
            ("held_one_cycle", trace[0] == 1),
            ("fall_in_bound", fall is not None),
            ("low_after_release", stay_high == 0),
            ("bark_cleared", bark_after == 0),
            ("no_alert", alert_high == 0),
        )
        failed = [name for name, held in clauses if not held]
        if failed:
            raise AssertionError(f"CHK-BITE-CLEAR FAIL: {line} failed={','.join(failed)}")
        self.logger.info("CHK-BITE-CLEAR PASS: %s", line)

    async def _rise_counts(self, rise: dict, events: dict) -> None:
        """For each event, the count tap at the first 0-to-1 edge of its line.

        ``events`` maps a name to (line reader, count reader); both read taps on
        the same ``clk_i`` edge.
        """
        prev = dict.fromkeys(events)
        while True:
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            for k, (line, count) in events.items():
                v = line()
                if prev[k] == 0 and v == 1 and k not in rise:
                    rise[k] = count()
                prev[k] = v

    async def _bite_hold_watch(self) -> None:
        """Sampler of CHK-BITE-HOLD, on every ``clk_i`` rising edge until it is killed.

        Reads ``wdt_timer_rst_req_o``, ``wdt_rst_ni_i`` and ``rst_ni`` in the
        read-only phase. A span opens at a request sample of 1 after a sample
        other than 1, with both resets high, and closes at the first sample where
        either reset reads 0. A request sample other than 1 inside an open span,
        with both resets high, is a fault; the first fault is kept for the grade.
        """
        dut = cocotb.top
        st = self.bite_hold
        prev = None
        clk = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            clk += 1
            req = _level(dut.wdt_timer_rst_req_o)
            wdt_low = _level(dut.wdt_rst_ni_i) == 0
            rst_low = _level(dut.rst_ni) == 0
            span = st["open"]
            if span is not None:
                if wdt_low or rst_low:
                    span["close"] = clk
                    span["by"] = "wdt_rst_ni" if wdt_low else "rst_ni"
                    st["spans"].append(span)
                    st["open"] = None
                elif req != 1 and st["fault"] is None:
                    st["fault"] = (
                        f"span={len(st['spans'])} rise_clk={span['rise']} clk={clk} "
                        f"wdt_timer_rst_req_o={'x' if req is None else req}"
                    )
            elif req == 1 and prev != 1 and not (wdt_low or rst_low):
                st["open"] = {"rise": clk}
            prev = req

    def _grade_bite_hold(self) -> None:
        """CHK-BITE-HOLD: the bite request holds from each rise to a watchdog or cold reset."""
        self.bite_hold_task.kill()
        st = self.bite_hold
        spans = st["spans"]
        span_txt = ",".join(f"{x['rise']}-{x['close']}:{x['by']}" for x in spans) or "none"
        line = (
            f"seed={self.tcfg.seed} spans={len(spans)} rise_close_reset={span_txt} "
            f"open_at_end={'none' if st['open'] is None else st['open']['rise']} "
            f"bite_clears={self.n_bite_clear}"
        )
        if st["fault"] is not None:
            raise AssertionError(f"CHK-BITE-HOLD FAIL: fell before a reset: {st['fault']} {line}")
        if st["open"] is not None:
            raise AssertionError(f"CHK-BITE-HOLD FAIL: rise with no reset before the end: {line}")
        if not spans:
            raise AssertionError(f"CTRL-MISSING CHK-BITE-HOLD: no bite request rise: {line}")
        self.logger.info("CHK-BITE-HOLD PASS: %s", line)

    async def _wdt_run(self, bx: int, dx: int, c0: int, chk: str) -> dict:
        """One watchdog run (baseline, enable, poll loop). Returns the pass list."""
        dut = cocotb.top
        await self._wdt_baseline(bx, dx, c0)
        await self._tc_order_run(True)
        rise: dict = {}
        wdog = lambda: self.rd(dut.wdt_wdog_count_o)  # noqa: E731
        events = {
            "bark": (lambda: self.rd(dut.wdt_bark_probe_o), wdog),
            "bite": (lambda: self.rd(dut.wdt_timer_rst_req_o), wdog),
        }
        watch = cocotb.start_soon(self._rise_counts(rise, events))
        await self._wr(WDOG_CTRL, WDOG_EN)
        t_en = self._now()
        passes = []
        limit = (dx - c0 + 128) * P_W * 4
        start = self.pins.count["clk_i"]
        while True:
            task = cocotb.start_soon(
                self._sample2_at_ar(dut.wdt_timer_rst_req_o, dut.wdt_bark_probe_o)
            )
            st = await self._rd(INTR_STATE)
            t_st = self._now()
            seen = take_handshake(task)
            assert seen is not None, f"{chk} FAIL: no AR handshake seen for the INTR_STATE read"
            bite, line = seen
            xing = cocotb.start_soon(self._wdt_phase_at_ar())
            cnt = await self._rd(WDOG_COUNT)
            t_c = self._now()
            seen_x = take_handshake(xing)
            if seen_x is not None:
                phase, ci_ar = seen_x
                self.logger.info(
                    "INFO-WDT-XING-LAT run=%s wdt_phase_clk=%d ar_to_r_clk=%d count=0x%x",
                    chk,
                    phase,
                    self.pins.count["clk_i"] - ci_ar,
                    cnt,
                )
            passes.append(
                {
                    "bark": int(bool(st & BARK_BIT)),
                    "bite": bite,
                    "line": line,
                    "count": cnt,
                    "t": t_st,
                    "tc": t_c,
                }
            )
            if passes[-1]["bark"] and bite and cnt >= dx:
                break
            if self.pins.count["clk_i"] - start > limit:
                raise AssertionError(
                    f"{chk} FAIL: bx=0x{bx:x} dx=0x{dx:x} c0=0x{c0:x}: no pass with bark set, "
                    f"bite high and count >= dx within {limit} clk_i cycles (last {passes[-1]})"
                )
        watch.kill()
        await self._tc_order_run(False)
        counts = [p["count"] for p in passes]
        d_pass = max([b - a for a, b in zip(counts, counts[1:])] or [0])
        return {"passes": passes, "t_en": t_en, "d_pass": d_pass, "rise": rise}

    def _grade_order(self, run: dict, bx: int, dx: int, c0: int, chk: str, tag: str) -> dict:
        passes = run["passes"]
        a = COUNT_ALLOW
        late = a + run["d_pass"]
        prev = c0
        bark_pass = bite_pass = None
        for i, p in enumerate(passes):
            c = p["count"]
            assert c >= prev, f"{chk} FAIL: run={tag} count fell 0x{prev:x} -> 0x{c:x} pass={i}"
            prev = c
            if p["bark"] and c < bx - a:
                raise AssertionError(
                    f"{chk} FAIL: run={tag} bark set at pass {i} with count 0x{c:x} < bx - A "
                    f"(bx=0x{bx:x} A={a})"
                )
            if p["bite"] and not p["bark"]:
                raise AssertionError(f"{chk} FAIL: run={tag} bite high with bark clear at pass {i}")
            if p["bite"] and c < dx - a:
                raise AssertionError(
                    f"{chk} FAIL: run={tag} bite high at pass {i} with count 0x{c:x} < dx - A "
                    f"(dx=0x{dx:x} A={a})"
                )
            if bark_pass is None and p["bark"]:
                bark_pass = i
            if bite_pass is None and p["bite"]:
                bite_pass = i
        assert bark_pass is not None and bite_pass is not None
        # Late bound in count space: the count read of the last pass before the
        # status read that shows the event is below threshold + A + D_pass (A: the
        # count copy lag; D_pass: the most the count advances over one pass).
        for ev, at, thr in (("bark", bark_pass, bx), ("bite", bite_pass, dx)):
            before = passes[at - 1]["count"] if at else c0
            assert before < thr + late, (
                f"{chk} FAIL: run={tag} {ev} late: first seen at pass {at}, the count read of "
                f"the pass before was 0x{before:x} >= threshold 0x{thr:x} + A {a} + D_pass "
                f"{run['d_pass']}"
            )
        assert bark_pass < bite_pass, (
            f"{chk} FAIL: run={tag} bark first seen at pass {bark_pass}, not before the bite "
            f"at pass {bite_pass} (bx=0x{bx:x} dx=0x{dx:x})"
        )
        # The bark interrupt line (tap wdt_bark_probe_o), sampled at the AR of each
        # status read: "``intr_wdog_timer_bark_o``, the watchdog bark interrupt"
        # (hw/sys/sep/doc/watchdog.adoc:29). A status read of 0 means the bark had
        # not fired at its AR, so the line reads 0 there; after the
        # first status read of 1 (sticky until a write of 1) the line reads 1 at every
        # later AR. bark_pass < bite_pass gives at least one later pass.
        early = [i for i, p in enumerate(passes) if not p["bark"] and p["line"]]
        after = [p["line"] for p in passes[bark_pass + 1 :]]
        line_txt = (
            f"run={tag} bark_line_high_with_status0={early} "
            f"bark_line_after_bark_pass={after} bark_pass={bark_pass}"
        )
        if early or not after or not all(after):
            self._fail(f"{chk} FAIL: bark line: {line_txt}")
        # CHK-WDT-FIRE-NOT-EARLY: each event fires "once the watchdog count reaches its own
        # threshold" (hw/sys/sep/doc/watchdog.adoc:29), so the count tap at the
        # first rise of each event is at or above its threshold, with no allowance.
        rise = run["rise"]
        rise_txt = (
            f"count_at_bark_rise={rise.get('bark')} count_at_bite_rise={rise.get('bite')} "
            f"bark_thold={bx} bite_thold={dx}"
        )
        if "bark" not in rise or "bite" not in rise:
            raise AssertionError(f"{chk} FAIL: run={tag} event rise: {rise_txt}")
        eq_txt = f"seed={self.tcfg.seed} chk={chk} run={tag} {rise_txt}"
        if rise["bark"] < bx or rise["bite"] < dx:
            raise AssertionError(f"CHK-WDT-FIRE-NOT-EARLY FAIL: {eq_txt}")
        self.logger.info("CHK-WDT-FIRE-NOT-EARLY PASS: %s", eq_txt)
        # No text states the latency from the threshold to the rise at the taps, so a
        # compare that fires one count late (">" for ">=") is not graded.
        above = {ev: rise[ev] - thr for ev, thr in (("bark", bx), ("bite", dx))}
        self.logger.info(
            "INFO-WDT-BITE-LAT: seed=%d chk=CHK-WDT-FIRE-NOT-EARLY run_chk=%s run=%s "
            "bark_rise_minus_thold=%d bite_rise_minus_thold=%d bark_thold=%d bite_thold=%d",
            self.tcfg.seed,
            chk,
            tag,
            above["bark"],
            above["bite"],
            bx,
            dx,
        )
        return {
            "line_txt": f"{line_txt} {rise_txt}",
            "count_at_bark": passes[bark_pass]["count"],
            "count_at_bite": passes[bite_pass]["count"],
            "bark_pass": bark_pass,
            "bite_pass": bite_pass,
            "late": late,
            "t_bark": passes[bark_pass]["t"],
        }

    def _precondition(self, run: dict, min_gap: int, tag: str) -> None:
        d = run["d_pass"]
        self.logger.info(
            "INFO-D-PASS LOG: run=%s D_pass=%d min_gap=%d allowance=%d",
            tag,
            d,
            min_gap,
            COUNT_ALLOW,
        )
        assert 2 * d < min_gap - COUNT_ALLOW, (
            f"precondition FAIL: run={tag} 2 x D_pass ({2 * d}) is not below the smallest "
            f"threshold gap of the leg minus A ({min_gap} - {COUNT_ALLOW})"
        )

    def _grade_rate(self, run: dict, c_start: int, p: int, chk: str, tag: str) -> str:
        """Count rate against ``clk_wdt_i`` edges, one count per (p + 1) periods.

        Only the passes whose count read is above ``c_start`` are used, so the
        enable crossing before the count leaves its start value is not in the
        window. Returns the graded fields.
        """
        seed = self.tcfg.seed
        per = p + 1
        bound = p + self.copy_age
        started = [x for x in run["passes"] if x["count"] > c_start]
        if len(started) < 2:
            raise AssertionError(
                f"{chk} FAIL: seed={seed} run={tag} {len(started)} count reads above the "
                f"start value 0x{c_start:x}, need 2"
            )
        first, last = started[0], started[-1]
        dcount = last["count"] - first["count"]
        e = self._edges("clk_wdt_i", first["tc"], last["tc"])
        diff = abs(dcount * per - e)
        line = (
            f"seed={seed} run={tag} p={p} dcount={dcount} E_wdt={e} abs_diff={diff} "
            f"bound={bound} reads={len(started)}"
        )
        if dcount * per <= 2 * bound:
            raise AssertionError(
                f"{chk} FAIL: window too short (dcount x (p+1) <= 2 x bound): {line}"
            )
        if diff > bound:
            raise AssertionError(f"{chk} FAIL: {line}")
        return line

    def _grade_bark_time(self, run: dict, r: dict, bx: int, tag: str) -> str:
        """Bark time from a count of 0, in ``clk_wdt_i`` periods. Returns the fields."""
        seed = self.tcfg.seed
        t0 = run["t_en"]
        passes = run["passes"]
        starts = [
            self._edges("clk_wdt_i", t0, x["tc"]) - x["count"] for x in passes if x["count"] > 0
        ]
        if not starts:
            raise AssertionError(
                f"CHK-WDT-BARK-TIME FAIL: seed={seed} run={tag} no count read above 0"
            )
        k = r["bark_pass"]
        if k < 1:
            raise AssertionError(
                f"CTRL-MISSING CHK-WDT-BARK-TIME: seed={seed} run={tag} bark_pass={k}: "
                "no status read before the bark, so the late bound has no pass to grade"
            )
        seen = self._edges("clk_wdt_i", t0, passes[k]["t"]) - max(starts)
        before = self._edges("clk_wdt_i", t0, passes[k - 1]["t"]) - min(starts)
        line = (
            f"seed={seed} run={tag} bark_thold={bx} periods_at_bark_seen={seen} "
            f"periods_at_pass_before={before} start_spread={max(starts) - min(starts)} "
            f"allowance={COUNT_ALLOW} copy_age={self.copy_age} bark_pass={k}"
        )
        # max(starts) belongs to the oldest copy, so its age enters the early bound only.
        if seen < bx - self.copy_age:
            raise AssertionError(f"CHK-WDT-BARK-TIME FAIL: bark early: {line}")
        if before >= bx + COUNT_ALLOW:
            raise AssertionError(f"CHK-WDT-BARK-TIME FAIL: bark late: {line}")
        return line

    async def _leg_t(self) -> None:
        cfg = self.tcfg
        dut = cocotb.top
        b, d, b2, bm, dm = cfg.b, cfg.d, cfg.b2, cfg.bm, cfg.dm
        d2 = b2 + (d - b)
        min_gap = min(b, d - b, b2 - b, 32, dm - bm)

        # Base run.
        base = await self._wdt_run(b, d, 0, "CHK-WDT-ORDER")
        self._precondition(base, min_gap, "base")
        rb = self._grade_order(base, b, d, 0, "CHK-WDT-ORDER", "base")
        self.logger.info(
            "CHK-WDT-ORDER PASS: run=base bark=%d bite=%d allowance=%d count_at_bark=%d "
            "bark_early=0 bite_with_bark_clear=0 bite_early=0 count_at_bite=%d passes=%d "
            "bark_pass=%d bite_pass=%d late_bound=%d %s",
            b,
            d,
            COUNT_ALLOW,
            rb["count_at_bark"],
            rb["count_at_bite"],
            len(base["passes"]),
            rb["bark_pass"],
            rb["bite_pass"],
            rb["late"],
            rb["line_txt"],
        )
        self.logger.info(
            "CHK-WDT-RATE PASS: %s", self._grade_rate(base, 0, 0, "CHK-WDT-RATE", "base")
        )

        # Larger bark threshold.
        larger = await self._wdt_run(b2, d2, 0, "CHK-WDT-ORDER")
        self._precondition(larger, min_gap, "larger")
        rl = self._grade_order(larger, b2, d2, 0, "CHK-WDT-ORDER", "larger")
        self.logger.info(
            "CHK-WDT-ORDER PASS: run=larger bark=%d bite=%d allowance=%d count_at_bark=%d "
            "bark_early=0 bite_with_bark_clear=0 bite_early=0 count_at_bite=%d passes=%d "
            "bark_pass=%d bite_pass=%d late_bound=%d %s",
            b2,
            d2,
            COUNT_ALLOW,
            rl["count_at_bark"],
            rl["count_at_bite"],
            len(larger["passes"]),
            rl["bark_pass"],
            rl["bite_pass"],
            rl["late"],
            rl["line_txt"],
        )
        c1, c2 = rb["count_at_bark"], rl["count_at_bark"]
        line = (
            f"b={b} count_at_bark={c1} b2={b2} count_at_bark2={c2} allowance={COUNT_ALLOW} "
            f"later={int(c2 > c1)}"
        )
        assert c2 >= b2 - COUNT_ALLOW and c2 > c1, f"CHK-WDT-THOLD-MONO FAIL: {line}"
        self.logger.info("CHK-WDT-THOLD-MONO PASS: %s", line)
        self.logger.info(
            "CHK-WDT-RATE PASS: %s", self._grade_rate(larger, 0, 0, "CHK-WDT-RATE", "larger")
        )
        for run, r, bx, tag in ((base, rb, b, "base"), (larger, rl, b2, "larger")):
            self.logger.info("CHK-WDT-BARK-TIME PASS: %s", self._grade_bark_time(run, r, bx, tag))

        # Thresholds near 2^32.
        mx = await self._wdt_run(bm, dm, bm - 32, "CHK-WDT-MAX")
        self._precondition(mx, min_gap, "max")
        rm = self._grade_order(mx, bm, dm, bm - 32, "CHK-WDT-MAX", "max")
        self.logger.info(
            "CHK-WDT-RATE PASS: %s", self._grade_rate(mx, bm - 32, 0, "CHK-WDT-RATE", "max")
        )
        assert min(p["count"] for p in mx["passes"]) >= bm - 32
        self.logger.info(
            "CHK-WDT-MAX PASS: b=0x%x d=0x%x count_at_bark=0x%x count_at_bite=0x%x early=0 %s",
            bm,
            dm,
            rm["count_at_bark"],
            rm["count_at_bite"],
            rm["line_txt"],
        )

        # Enable leg. The run-up to a count of 2 is a control with the window
        # closed; the window opens after the disabling write. WDOG_CTRL.enable
        # (aon_timer.adoc:105, "When set to 1, the watchdog timer will count.";
        # theory_of_operation.md:4, "Each timer increases its count as long as
        # its enable signal ... is set"): with enable 0 two WDOG_COUNT reads
        # WDT_WAIT clk_wdt_i periods apart are equal, with enable 1 the second
        # read is larger.
        bx, dx = 0xFFFF_0000, 0xFFFF_0010
        self._gate(False)
        await self._wdt_baseline(bx, dx, 0)
        await self._wr(WDOG_CTRL, WDOG_EN)
        for _ in range(POLL_READS):
            c = await self._rd(WDOG_COUNT)
            if c >= 2:
                break
        assert c >= 2, f"CTRL-WDT-ENABLE FAIL: count never reached 2 (0x{c:x})"
        self.logger.info("CTRL-WDT-ENABLE: count=0x%x reached 2 with enable 1", c)
        await self._wr(WDOG_CTRL, 0)
        self._gate(True)
        await self._wait_wdt(WDT_WAIT)
        r1 = await self._rd(WDOG_COUNT)
        await self._wait_wdt(WDT_WAIT)
        r2 = await self._rd(WDOG_COUNT)
        st = await self._rd(INTR_STATE)
        await self._wr(WDOG_CTRL, WDOG_EN)
        await self._wait_wdt(WDT_WAIT)
        r3 = await self._rd(WDOG_COUNT)
        await self._wait_wdt(WDT_WAIT)
        r4 = await self._rd(WDOG_COUNT)
        line = (
            f"disabled_at_count={c} enable0_reads=0x{r1:x},0x{r2:x} equal={int(r1 == r2)} "
            f"bark={int(bool(st & BARK_BIT))} enable1_reads=0x{r3:x},0x{r4:x} "
            f"advance={int(r4 > r3)} reenabled_advance={int(r3 > r2)} wait_wdt={WDT_WAIT}"
        )
        assert r1 == r2 and not (st & BARK_BIT) and r4 > r3 and r3 > r2, (
            f"CHK-WDT-ENABLE FAIL: {line}"
        )
        self.logger.info("CHK-WDT-ENABLE PASS: %s", line)
        await self._wr(WDOG_CTRL, 0)

        # Forced bark with enable 0 and 1.
        await self._wdt_baseline(bx, dx, 0)
        samples = {"high": 0, "n": 0, "last": 0}
        stop = {"v": False}

        async def _watch() -> None:
            while not stop["v"]:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                samples["n"] += 1
                samples["last"] = self._now()
                samples["high"] += self.rd(dut.wdt_timer_rst_req_o)

        watch = cocotb.start_soon(_watch())
        for en in (0, 1):
            want = WDOG_EN if en else 0
            tag = "CTRL-WDT-INTRTEST-EN" if en else "CTRL-WDT-INTRTEST-DIS"
            if en:
                await self._wr(WDOG_CTRL, WDOG_EN)
            ctl = await self._poll_eq("WDOG_CTRL", WDOG_CTRL, want, WDOG_CTRL_FIELDS, tag)
            self.logger.info(
                "%s: WDOG_CTRL=0x%x expect=0x%x field_mask=0x%x",
                tag,
                ctl & WDOG_CTRL_FIELDS,
                want,
                WDOG_CTRL_FIELDS,
            )
            await self._wr(INTR_TEST, BARK_BIT)
            await self._poll_eq("INTR_STATE", INTR_STATE, BARK_BIT, BARK_BIT, "CHK-WDT-INTRTEST")
            await self._wr(INTR_STATE, BARK_BIT)
            await self._poll_eq("INTR_STATE", INTR_STATE, 0, BARK_BIT, "CHK-WDT-INTRTEST")
            cnt = await self._rd(WDOG_COUNT)
            assert cnt < bx, f"CHK-WDT-INTRTEST FAIL: count 0x{cnt:x} not far below bx"
            self._rst_req_quiet(watch, samples, "CHK-WDT-INTRTEST", f"enable={en}")
            self.logger.info(
                "CHK-WDT-INTRTEST PASS: enable=%d status=1 cleared=1 bite=0 count=0x%x "
                "rst_req_samples=%d",
                en,
                cnt,
                samples["n"],
            )
        await self._intrtest_count(watch, samples)
        # The watcher ends only on the stop flag, so a normal join shows that it sampled
        # every clk_i edge from the first force to the end of the counting writes.
        t_end = self._now()
        stop["v"] = True
        await watch
        assert samples["last"] >= t_end and samples["high"] == 0, (
            f"CHK-WDT-INTRTEST FAIL: wdt_timer_rst_req_o high on {samples['high']} of "
            f"{samples['n']} clk_i edges, last sample {samples['last']} ps, window end {t_end} ps"
        )
        await self._wr(WDOG_CTRL, 0)
        await self._bark_rearm()

        # pause_in_sleep and ALERT_TEST.
        await self._wr(WDOG_CTRL, WDOG_PAUSE)
        v1 = await self._poll_eq(
            "WDOG_CTRL", WDOG_CTRL, WDOG_PAUSE, WDOG_CTRL_FIELDS, "CTRL-WDT-PAUSE"
        )
        await self._wr(WDOG_CTRL, 0)
        v0 = await self._poll_eq("WDOG_CTRL", WDOG_CTRL, 0, WDOG_CTRL_FIELDS, "CTRL-WDT-PAUSE")
        self.logger.info("CTRL-WDT-PAUSE: write1_read=0x%x write0_read=0x%x", v1, v0)
        await self._pause_run(bx, dx)
        # Vector bit 12 is PIC source 13, the WDT alert (hw/sys/sep/doc/interrupts.adoc:22-23:
        # bit i is PIC source i + 1; :96-98: source 13 is the WDT alert).
        src13 = SepBitWatch(
            cocotb.top.sep_internal_interrupts_probe_o,
            {"src13": agg_from_pic("WDT alert")},
            name="src13",
        ).start()
        seed = self.tcfg.seed
        alert = SepBitWatch(cocotb.top.wdt_alert_probe_o, name="wdt_alert").start()
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        alert_pre = self.rd(cocotb.top.wdt_alert_probe_o)
        await RisingEdge(cocotb.top.clk_i)
        if alert_pre != 0:
            msg = (
                f"CTRL-MISSING WDT-ALERT-REACH: seed={seed} wdt_alert=1 before the ALERT_TEST write"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        ma = alert.mark()
        m13 = src13.mark()
        # CHK-WDT-NO-SPURIOUS does not grade the alert from here to the end of leg T.
        self.nospur_alert_test = self.nospur_alert.mark()
        seq = SepAxiAccessSeq(
            "alert_test",
            op=SepAxiOp.WRITE,
            addr=ALERT_TEST,
            wdata=ALERT_FATAL,
            length=4,
            size=2,
            allow_unverified_write_resp=True,
        )
        await self.start_seq(seq)
        if seq.timed_out:
            msg = f"CTRL-MISSING WDT-ALERT-RESP: seed={seed} no write response (timed out)"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-WDT-ALERT-RESP seen: seed=%d write response received", seed)
        self.logger.info("INFO-WDT-ALERT-RESP seed=%d bresp=%d", seed, seq.resp_code)
        await ClockCycles(cocotb.top.clk_i, SRC13_WINDOW)
        alert_rises = alert.rises_since(ma)
        alert_high = alert.high_clocks_since(ma)
        alert_edges = (
            [c - ma.clk for c in alert.rise_clks_since(ma)],
            [c - ma.clk for c in alert.fall_clks_since(ma)],
        )
        await alert.stop()
        if alert_rises == 0:
            msg = (
                f"CTRL-MISSING WDT-ALERT-REACH: seed={seed} no rise of wdt_alert in "
                f"{SRC13_WINDOW} clk_i cycles after the ALERT_TEST write"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-WDT-ALERT-REACH seen: seed=%d wdt_alert rises=%d in %d clk_i cycles",
            seed,
            alert_rises,
            SRC13_WINDOW,
        )
        # The alert pulses "are ORed into wdt_alert_o, which drives PIC source 13"
        # (hw/sys/sep/doc/watchdog.adoc:23). Both taps read that net, so the compare
        # grades that vector bit 12 carries the watchdog alert.
        src_rises = src13.rises_since(m13)
        src_high = src13.high_clocks_since(m13)
        src_edges = (
            [c - m13.clk for c in src13.rise_clks_since(m13)],
            [c - m13.clk for c in src13.fall_clks_since(m13)],
        )
        await src13.stop()
        line = (
            f"seed={seed} src=13 rises={src_rises} high_clk={src_high} "
            f"rise_fall_clk={src_edges} exp_rises={alert_rises} exp_high_clk={alert_high} "
            f"exp_rise_fall_clk={alert_edges} window_clk={SRC13_WINDOW}"
        )
        if (src_rises, src_high, src_edges) != (alert_rises, alert_high, alert_edges):
            raise AssertionError(f"CHK-WDT-ALERT-SRC13 FAIL: {line}")
        self.logger.info("CHK-WDT-ALERT-SRC13 PASS: %s", line)

    def _rst_req_quiet(self, watch, samples: dict, chk: str, where: str) -> None:
        """Fail ``chk`` when the ``wdt_timer_rst_req_o`` watcher of leg T ended or read a 1."""
        if watch.done():
            watch.result()
            raise AssertionError(
                f"{chk} FAIL: wdt_timer_rst_req_o watcher ended early ({where} "
                f"samples={samples['n']})"
            )
        if samples["high"]:
            raise AssertionError(
                f"{chk} FAIL: wdt_timer_rst_req_o high on {samples['high']} of "
                f"{samples['n']} clk_i edges ({where})"
            )

    async def _both_counts(self) -> dict[str, tuple[int, int, int]]:
        """The watchdog and wakeup counts, each with its issue and completion time.

        The wakeup count of the step stays below 2^32, so its high word needs no
        coherent read: any other high word moves the count out of its bounds.
        """
        wdog = await self._timed_rd(WDOG_COUNT)
        lo, s, e = await self._timed_rd(WKUP_COUNT_LO)
        hi = await self._rd(WKUP_COUNT_HI)
        return {"wdog": wdog, "wkup": ((hi << 32) | lo, s, e)}

    async def _count_interval(self, prev: dict, step: str, chk: str, done: list[str]) -> dict:
        """Wait ``WDT_WAIT`` periods, read both counts and grade each advance since ``prev``.

        The advance lies in ``[E_min - A_c, E_max + A_c]``, the ``clk_wdt_i`` edges
        inside and around the two reads (prescaler 0: one count per edge). Returns
        the new reads and appends one record per count to ``done``.
        """
        a = self.copy_age
        await self._wait_wdt(WDT_WAIT)
        now = await self._both_counts()
        for name, (c1, s1, e1) in now.items():
            c0, s0, e0 = prev[name]
            e_min = self._edges("clk_wdt_i", e0, s1)
            e_max = self._edges("clk_wdt_i", s0, e1)
            rec = f"{step}:{name}=0x{c0:x}->0x{c1:x}(d={c1 - c0},E={e_min}..{e_max})"
            # A count that stops advances by less than E_min - A_c only in a window
            # above 2 A_c; one that restarts from 0 falls below it only from a count above the
            # width of the read bracket plus A_c.
            if e_min <= 2 * a or c0 <= e_max - e_min + a:
                raise AssertionError(
                    f"CTRL-MISSING {chk}: seed={self.tcfg.seed} window too short or count too low "
                    f"to show a stopped or restarted count: {rec} allow={a}"
                )
            if not e_min - a <= c1 - c0 <= e_max + a:
                raise AssertionError(
                    f"{chk} FAIL: seed={self.tcfg.seed} a count did not advance at the clk_wdt_i "
                    f"rate: {rec} allow={a}"
                )
            done.append(rec)
        return now

    async def _intrtest_count(self, watch, samples: dict) -> None:
        """CHK-WDT-INTRTEST-COUNT and INFO-WDT-INTRTEST-WKUP-CAUSE.

        "Each timer increases its count as long as its enable signal ... is set"
        (``<aon>/doc/theory_of_operation.md:4``); an ``INTR_TEST`` field write
        forces its interrupt (``<aon>/data/aon_timer.hjson:326-341``). With the
        watchdog enabled under the far thresholds of the forced-bark step and the
        wakeup timer enabled at prescaler 0 under a threshold of 2^32, the leaf
        writes ``INTR_TEST`` once per mask of the drawn ``intrtest_order`` (the
        wakeup bit, the bark bit, both). After each write the two ``INTR_STATE``
        bits read the mask, and a write of 1 to both bits (rw1c,
        ``<aon>/doc/registers.md:224-225``) clears them. Both counts first run
        ``WDT_WAIT`` ``clk_wdt_i`` periods, so a restart from 0 shows. After each
        force and after each clear the leaf waits ``WDT_WAIT`` periods and reads
        both: each advance since the read before equals the ``clk_wdt_i`` edges
        between the reads within ``A_c``, one count per period
        (``<aon>/README.md:31-32,52``). ``wdt_timer_rst_req_o`` reads 0 on every
        ``clk_i`` edge of the step (the watcher of CHK-WDT-INTRTEST).

        No line says whether a forced interrupt sets ``WKUP_CAUSE``:
        INFO-WDT-INTRTEST-WKUP-CAUSE logs it after each write. Control: it reads 0
        before the first write. The step ends with ``WKUP_CAUSE`` written 0 and
        read 0, and the wakeup timer stopped.
        """
        cfg = self.tcfg
        seed = cfg.seed
        chk = "CHK-WDT-INTRTEST-COUNT"
        both = BARK_BIT | WKUP_BIT
        ctl = await self._rd(WDOG_CTRL)
        if ctl & WDOG_CTRL_FIELDS != WDOG_EN:
            raise AssertionError(
                f"CTRL-MISSING {chk}: seed={seed} WDOG_CTRL=0x{ctl:x} expect=0x{WDOG_EN:x}"
            )
        await self._wr(WKUP_CTRL, 0)
        await self._poll_eq("WKUP_CTRL", WKUP_CTRL, 0, WKUP_CTRL_FIELDS, chk)
        for name, val in (
            ("WKUP_THOLD_HI", 1),
            ("WKUP_THOLD_LO", 0),
            ("WKUP_COUNT_HI", 0),
            ("WKUP_COUNT_LO", 0),
        ):
            await self._wr(AON[name][0], val)
            await self._poll_eq(name, AON[name][0], val, AON[name][1], chk)
        await self._wr(INTR_STATE, both)
        await self._poll_eq("INTR_STATE", INTR_STATE, 0, both, chk)
        await self._wr(WKUP_CAUSE, 0)
        cause_pre = await self._poll_eq(
            "WKUP_CAUSE", WKUP_CAUSE, 0, CAUSE_FIELD, "CTRL-WDT-INTRTEST-WKUP-CAUSE"
        )
        self.logger.info(
            "CTRL-WDT-INTRTEST-WKUP-CAUSE: seed=%d wkup_cause_before=0x%x expect=0x0",
            seed,
            cause_pre & CAUSE_FIELD,
        )
        await self._wr(WKUP_CTRL, WKUP_EN)
        await self._poll_eq("WKUP_CTRL", WKUP_CTRL, WKUP_EN, WKUP_CTRL_FIELDS, chk)
        await self._wait_wdt(WDT_WAIT)
        first = counts = await self._both_counts()
        advances: list[str] = []
        steps = []
        for mask in cfg.intrtest_order:
            await self._wr(INTR_TEST, mask)
            st = await self._poll_eq("INTR_STATE", INTR_STATE, mask, mask, chk)
            if st & both != mask:
                raise AssertionError(
                    f"{chk} FAIL: seed={seed} INTR_TEST mask=0x{mask:x} INTR_STATE=0x{st:x}: "
                    f"bits 0x{st & both:x}, expect exactly the forced bits 0x{mask:x}"
                )
            counts = await self._count_interval(counts, f"force_0x{mask:x}", chk, advances)
            await self._wr(INTR_STATE, both)
            cl = await self._poll_eq("INTR_STATE", INTR_STATE, 0, both, chk)
            counts = await self._count_interval(counts, f"clear_0x{mask:x}", chk, advances)
            cause = await self._rd(WKUP_CAUSE)
            self.logger.info(
                "INFO-WDT-INTRTEST-WKUP-CAUSE: seed=%d mask=0x%x wkup_cause=0x%x "
                "wkup_cause_before=0x%x",
                seed,
                mask,
                cause & CAUSE_FIELD,
                cause_pre & CAUSE_FIELD,
            )
            steps.append(f"0x{mask:x}:0x{st & both:x}->0x{cl & both:x}")
        self._rst_req_quiet(watch, samples, chk, "INTR_TEST writes")
        line = (
            f"seed={seed} writes={len(steps)} mask_forced_cleared={','.join(steps)} "
            f"wdog_count=0x{first['wdog'][0]:x}->0x{counts['wdog'][0]:x} "
            f"wkup_count=0x{first['wkup'][0]:x}->0x{counts['wkup'][0]:x} rst_req_high=0 "
            f"rst_req_samples={samples['n']} allow={self.copy_age} wait_wdt={WDT_WAIT} "
            f"advances={','.join(advances)}"
        )
        self.logger.info("%s PASS: %s", chk, line)
        await self._wr(WKUP_CAUSE, 0)
        await self._poll_eq(
            "WKUP_CAUSE", WKUP_CAUSE, 0, CAUSE_FIELD, "CTRL-WDT-INTRTEST-WKUP-CAUSE"
        )
        await self._wr(WKUP_CTRL, 0)
        await self._poll_eq("WKUP_CTRL", WKUP_CTRL, 0, WKUP_CTRL_FIELDS, chk)

    async def _bark_rearm(self) -> None:
        """CHK-WDT-BARK-REARM: a bark threshold raised above the count after a bark re-arms it.

        "there is a "bark" on every AON clock tick when the count is at least
        WDOG_BARK_THOLD" (``<aon>/README.md:55``), and ``wdog_timer_bark`` is
        rw1c (``<aon>/doc/registers.md:224``). The watchdog runs from 0 under the
        bark threshold ``b`` and the far bite threshold until the bark status
        reads 1. The leaf reads the count ``c``, writes ``WDOG_BARK_THOLD`` =
        ``c`` + ``rearm_gap`` (the new threshold N) and polls it back (a read back
        completes the earlier writes, ``<aon>/doc/theory_of_operation.md:27-28``),
        waits ``A`` periods, the status crossing bound of CHK-WDT-BARK-TIME, so a
        bark of a tick before the write has reached the status, writes 1 to the
        bark bit and polls it to 0. From there:

        * the bark line (tap ``wdt_bark_probe_o``) reads 0 on every ``clk_i``
          edge where the count tap ``wdt_wdog_count_o`` is below N, and the count
          tap is at or above N at the first rise of the line;
        * passes of a status read and a count read: a status of 1 comes with a
          count read at or above N - A, and the count read of the pass before the
          first status of 1 is below N + A + D_pass.

        Control: the count read after the clear is below N - A_c, so the
        re-armed window is not empty (CTRL-MISSING otherwise).
        """
        cfg = self.tcfg
        dut = cocotb.top
        seed = cfg.seed
        chk = "CHK-WDT-BARK-REARM"
        b = cfg.b
        await self._wdt_baseline(b, WDOG_FAR_BITE, 0)
        await self._wr(WDOG_CTRL, WDOG_EN)
        await self._poll_eq("INTR_STATE", INTR_STATE, BARK_BIT, BARK_BIT, chk)
        c_bark = await self._rd(WDOG_COUNT)
        new = c_bark + cfg.rearm_gap
        await self._wr(WDOG_BARK_THOLD, new)
        await self._poll_eq("WDOG_BARK_THOLD", WDOG_BARK_THOLD, new, AON["WDOG_BARK_THOLD"][1], chk)
        await self._wait_wdt(COUNT_ALLOW)
        await self._wr(INTR_STATE, BARK_BIT)
        await self._poll_eq("INTR_STATE", INTR_STATE, 0, BARK_BIT, chk)
        mon = {"n": 0, "bad": 0, "first_bad": None, "rise": None, "prev": None}
        stop = {"v": False}

        async def _line_watch() -> None:
            while not stop["v"]:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                v = self.rd(dut.wdt_bark_probe_o)
                c = self.rd(dut.wdt_wdog_count_o)
                mon["n"] += 1
                if v and c < new:
                    mon["bad"] += 1
                    if mon["first_bad"] is None:
                        mon["first_bad"] = (mon["n"], c)
                if mon["prev"] == 0 and v == 1 and mon["rise"] is None:
                    mon["rise"] = c
                mon["prev"] = v

        lw = cocotb.start_soon(_line_watch())
        c_clear = await self._rd(WDOG_COUNT)
        if c_clear >= new - self.copy_age or c_bark < b - COUNT_ALLOW:
            raise AssertionError(
                f"CTRL-MISSING {chk}: seed={seed} b={b} count_at_bark={c_bark} "
                f"new_thold={new} count_after_clear={c_clear} allowance={COUNT_ALLOW}"
            )
        passes = []
        limit = (new - c_clear + 128) * P_W * 4
        start = self.pins.count["clk_i"]
        while True:
            st = await self._rd(INTR_STATE)
            cnt = await self._rd(WDOG_COUNT)
            passes.append((int(bool(st & BARK_BIT)), cnt))
            if passes[-1][0] and mon["rise"] is not None:
                break
            if lw.done():
                lw.result()
                raise AssertionError(f"{chk} FAIL: seed={seed} bark line watcher ended early")
            if self.pins.count["clk_i"] - start > limit:
                raise AssertionError(
                    f"{chk} FAIL: seed={seed} new_thold={new}: no pass with the status set "
                    f"and a line rise within {limit} clk_i cycles (last {passes[-1]}, "
                    f"line_rise_count={mon['rise']})"
                )
        stop["v"] = True
        await lw
        await self._wr(WDOG_CTRL, 0)
        counts = [c_clear] + [c for _, c in passes]
        d_pass = max(y - x for x, y in zip(counts, counts[1:]))
        k = next(i for i, (s, _) in enumerate(passes) if s)
        before = passes[k - 1][1] if k else c_clear
        early = [(i, c) for i, (s, c) in enumerate(passes) if s and c < new - COUNT_ALLOW]
        line = (
            f"seed={seed} b={b} count_at_bark={c_bark} gap={cfg.rearm_gap} new_thold={new} "
            f"count_after_clear={c_clear} line_samples={mon['n']} "
            f"line_high_below_thold={mon['bad']} first_bad={mon['first_bad']} "
            f"count_at_line_rise={mon['rise']} status_pass={k} count_at_status={passes[k][1]} "
            f"count_before_status={before} early_status={early} allowance={COUNT_ALLOW} "
            f"d_pass={d_pass}"
        )
        clauses = (
            ("line_low_below_thold", mon["bad"] == 0),
            ("line_rise_at_thold", mon["rise"] >= new),
            ("status_not_early", not early),
            ("status_not_late", before < new + COUNT_ALLOW + d_pass),
        )
        failed = [name for name, held in clauses if not held]
        if failed:
            raise AssertionError(f"{chk} FAIL: {line} failed={','.join(failed)}")
        self.logger.info("%s PASS: %s", chk, line)

    async def _grade_no_spurious(self) -> None:
        """CHK-WDT-NO-SPURIOUS: no watchdog alert or bite request rise without its stimulus.

        The alert is ``fatal_fault``, "triggered when a fatal TL-UL bus integrity
        fault is detected" (``<aon>/data/aon_timer.hjson:42-46``), and a bite
        comes only "If the timer is enabled ... when the count is at least
        WDOG_BITE_THOLD" (``<aon>/README.md:56``). Two watchers started after the
        bring-up read ``wdt_alert_probe_o`` and ``wdt_timer_rst_req_o`` on every
        ``clk_i`` edge (read-only phase). The bite request has no rise in the
        legs of ``NO_BITE_LEGS``, which include the ``wdt_rst_ni_i`` pulses and
        the cold reset of leg L. The alert has no rise from the bring-up to the
        end of the leaf, except from the ``ALERT_TEST`` write of leg T to the end
        of leg T. Controls on the same watchers: the alert rises after the
        ``ALERT_TEST`` write, and the bite request rises in leg T
        (CTRL-MISSING otherwise).
        """
        seed = self.tcfg.seed
        rq, al = self.nospur_req, self.nospur_alert
        win = self.nospur_win
        legs = list(win)
        req_rises = {}
        req_samples = {}
        for leg in NO_BITE_LEGS:
            (r0, _), (r1, _) = win[leg]
            req_samples[leg] = r1.clk - r0.clk
            if req_samples[leg] <= 0:
                raise AssertionError(
                    f"CTRL-MISSING CHK-WDT-NO-SPURIOUS: seed={seed} leg={leg} no clk_i sample"
                )
            req_rises[leg] = [c for c in rq.rise_clks_since(r0) if c <= r1.clk]
        (t_r0, _), (t_r1, t_a1) = win["T"]
        bite_rises = [c for c in rq.rise_clks_since(t_r0) if c <= t_r1.clk]
        a_first = win[legs[0]][0][1]
        a_last = win[legs[-1]][1][1]
        at0, at1 = self.nospur_alert_test.clk, t_a1.clk
        al_all = [c for c in al.rise_clks_since(a_first) if c <= a_last.clk]
        al_test = [c for c in al_all if at0 < c <= at1]
        al_other = [c for c in al_all if not at0 < c <= at1]
        await rq.stop()
        await al.stop()
        bad_req = {k: v for k, v in req_rises.items() if v}
        line = (
            f"seed={seed} legs={','.join(NO_BITE_LEGS)} "
            f"rst_req_rise_clks={bad_req or 0} "
            f"rst_req_samples={req_samples} alert_rise_clks={al_other or 0} "
            f"alert_samples={a_last.clk - a_first.clk - (at1 - at0)} "
            f"alert_test_window_clks={at0}-{at1} ctrl_alert_test_rises={len(al_test)} "
            f"ctrl_leg_t_bite_rises={len(bite_rises)}"
        )
        if not al_test or not bite_rises:
            raise AssertionError(f"CTRL-MISSING CHK-WDT-NO-SPURIOUS: {line}")
        if bad_req or al_other:
            raise AssertionError(f"CHK-WDT-NO-SPURIOUS FAIL: {line}")
        self.logger.info("CHK-WDT-NO-SPURIOUS PASS: %s", line)

    async def _pause_run(self, bx: int, dx: int) -> None:
        """CHK-WDT-PAUSE-RUN: ``pause_in_sleep`` = 1 leaves the watchdog count rate unchanged.

        "SEP ties ``wdt_debug_sleep_mode_i`` low, so the timer keeps counting while
        the CPU is halted in debug and ``WDOG_CTRL.pause_in_sleep`` has no effect."
        (``hw/sys/sep/doc/watchdog.adoc:23``; also
        ``doc/programmer/src/sep-programming.adoc:675-677``). With enable and
        ``pause_in_sleep`` both 1, the count advance between two reads lies in
        ``[E_min - A_c, E_max + A_c]``, where ``E_min`` and ``E_max`` are the
        ``clk_wdt_i`` edges inside and around the two reads. The graded window
        is closed over the run.
        """
        seed = self.tcfg.seed
        want = WDOG_EN | WDOG_PAUSE
        was = await self._ungraded()
        await self._wdt_baseline(bx, dx, 0)
        await self._wr(WDOG_CTRL, want)
        for _ in range(POLL_READS):
            ctrl = await self._rd(WDOG_CTRL)
            if ctrl & WDOG_CTRL_FIELDS == want:
                break
            await ClockCycles(cocotb.top.clk_i, POLL_GAP)
        if ctrl & WDOG_CTRL_FIELDS != want:
            msg = (
                f"CTRL-MISSING WDT-PAUSE-RUN: seed={seed} wdog_ctrl=0x{ctrl & WDOG_CTRL_FIELDS:x} "
                f"expect=0x{want:x}"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-WDT-PAUSE-RUN seen: seed=%d wdog_ctrl=0x%x", seed, ctrl)
        set_open_value_leg_pass("wdt_pause_in_sleep_set", self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_open_value_leg_pass(None, self.logger)
        c0, s0, e0 = await self._timed_rd(WDOG_COUNT)
        await self._wait_wdt(WDT_WAIT)
        c1, s1, e1 = await self._timed_rd(WDOG_COUNT)
        st = await self._rd(INTR_STATE)
        await self._wr(WDOG_CTRL, 0)
        a = self.copy_age
        e_min = self._edges("clk_wdt_i", e0, s1)
        e_max = self._edges("clk_wdt_i", s0, e1)
        line = (
            f"seed={seed} wdog_ctrl=0x{ctrl:x} count0=0x{c0:x} count1=0x{c1:x} "
            f"dcount={c1 - c0} clk_wdt_edges_min={e_min} clk_wdt_edges_max={e_max} "
            f"allow={a} wait_wdt={WDT_WAIT} bark={int(bool(st & BARK_BIT))}"
        )
        if e_min <= 2 * a:
            raise AssertionError(f"CTRL-MISSING CHK-WDT-PAUSE-RUN: window too short: {line}")
        if not e_min - a <= c1 - c0 <= e_max + a:
            raise AssertionError(f"CHK-WDT-PAUSE-RUN FAIL: {line}")
        self.logger.info("CHK-WDT-PAUSE-RUN PASS: %s", line)
        await self._regraded(was)

    # -- leg H ------------------------------------------------------------------

    async def _leg_h(self) -> None:
        """Watchdog with ``clk_i`` held low past the bite threshold.

        CHK-WDT-CLKSTOP-COUNT grades the count over the hold; CHK-WDT-CLKSTOP-BITE
        grades the bite request rise in the hold.
        """
        cfg = self.tcfg
        dut = cocotb.top
        hb, hd = cfg.hb, cfg.hd
        wdt_ps = P_W * self.sys_ps
        self._gate(False)
        await self._wdt_baseline(hb, hd, 0)
        await self._wr(WDOG_CTRL, WDOG_EN)
        # The read-back follows the landing of the enable (theory_of_operation.md:27-28),
        # so the count runs on every clk_wdt_i edge of the hold.
        await self._poll_eq(
            "WDOG_CTRL", WDOG_CTRL, WDOG_EN, WDOG_CTRL_FIELDS, "CHK-WDT-CLKSTOP-COUNT"
        )
        c_rd = await self._rd(WDOG_COUNT)
        # Hold clk_i at its low level: stop it at a falling edge, with a restart
        # delay that ends after the hold window.
        await FallingEdge(dut.clk_i)
        c_start = self.rd(dut.wdt_wdog_count_o)
        req_start = self.rd(dut.wdt_timer_rst_req_o)
        if c_start >= hd or req_start:
            raise AssertionError(
                f"precondition FAIL: leg H count tap 0x{c_start:x} at the hold start is not "
                f"below the bite threshold 0x{hd:x} or wdt_timer_rst_req_o={req_start}"
            )
        n_hold = hd - c_start + CLKSTOP_PAST
        hold_ps = (n_hold + 2) * wdt_ps
        rise = {"t": None, "count": None, "before": None}

        async def _watch_rise() -> None:
            await RisingEdge(dut.wdt_timer_rst_req_o)
            rise["t"] = self._now()
            await ReadOnly()
            rise["count"] = self.rd(dut.wdt_wdog_count_o)

        async def _watch_before() -> None:
            while True:
                await FallingEdge(dut.clk_wdt_i)
                if rise["t"] is not None:
                    return
                rise["before"] = self.rd(dut.wdt_wdog_count_o)

        watch = cocotb.start_soon(_watch_rise())
        before = cocotb.start_soon(_watch_before())
        mark = self.pins.mark()
        t0 = self._now()
        self.restart_clock("clk_i", self.cfg.sys_clk_period_ns, hold_ps)
        await ClockCycles(dut.clk_wdt_i, n_hold)
        await FallingEdge(dut.clk_wdt_i)
        t1 = self._now()
        n_clk = self.pins.since(mark, "clk_i")
        e_wdt = self._edges("clk_wdt_i", t0, t1)
        c_end = self.rd(dut.wdt_wdog_count_o)
        req_end = self.rd(dut.wdt_timer_rst_req_o)
        t_rise = rise["t"]
        for task in (watch, before):
            if not task.done():
                task.cancel()
        line = f"window_ps={t1 - t0} hold_ps={hold_ps} clk_i_edges={n_clk} E_wdt={e_wdt} N={n_hold}"
        if n_clk != 0:
            raise AssertionError(f"CTRL-CLKI-STOPPED FAIL: {line}")
        self.logger.info("CTRL-CLKI-STOPPED: %s", line)
        c_rise, c_before = rise["count"], rise["before"]
        rise_ok = t_rise is not None and t0 < t_rise <= t1 and c_rise is not None
        bite_line = (
            f"seed={cfg.seed} bark_thold={hb} bite_thold={hd} count_read=0x{c_rd:x} "
            f"count_tap_start=0x{c_start:x} count_tap_end=0x{c_end:x} dcount={c_end - c_start} "
            f"E_wdt={e_wdt} rst_req_start={req_start} rst_req_end={req_end} "
            f"rst_req_rise_ps={'none' if t_rise is None else t_rise - t0} "
            f"rst_req_rise_E_wdt={'none' if t_rise is None else self._edges('clk_wdt_i', t0, t_rise)} "
            f"count_tap_at_rise={'none' if c_rise is None else f'0x{c_rise:x}'} "
            f"count_tap_before_rise={'none' if c_before is None else f'0x{c_before:x}'} "
            "exp=rise_in_hold,count_at_rise>=bite_thold,rst_req_end=1"
        )
        if not (rise_ok and c_rise >= hd and req_end == 1):
            raise AssertionError(f"CHK-WDT-CLKSTOP-BITE FAIL: {bite_line}")
        self.logger.info("CHK-WDT-CLKSTOP-BITE PASS: %s", bite_line)
        dcount = c_end - c_start
        count_line = (
            f"seed={cfg.seed} count_tap_start=0x{c_start:x} count_tap_end=0x{c_end:x} "
            f"dcount={dcount} E_wdt={e_wdt} abs_diff={abs(dcount - e_wdt)} bound=1 "
            f"min_E_wdt={CLKSTOP_MIN_E}"
        )
        if e_wdt < CLKSTOP_MIN_E:
            raise AssertionError(f"CTRL-MISSING CHK-WDT-CLKSTOP-COUNT: {count_line}")
        if abs(dcount - e_wdt) > 1:
            raise AssertionError(f"CHK-WDT-CLKSTOP-COUNT FAIL: {count_line}")
        self.logger.info("CHK-WDT-CLKSTOP-COUNT PASS: %s", count_line)
        # clk_i runs again at its period once the restart delay ends.
        bound_ps = hold_ps + 4 * self.sys_ps
        await with_timeout(RisingEdge(dut.clk_i), bound_ps, "ps")
        t_restart = self._now()
        await ClockCycles(dut.clk_i, CLKSTOP_RUN)
        c_after = await self._rd(WDOG_COUNT)
        st = await self._rd(INTR_STATE)
        self.logger.info(
            "INFO-WDT-CLKSTOP-AFTER: WDOG_COUNT=0x%x bark=%d rst_req=%d clk_i_restart_ps=%d",
            c_after,
            int(bool(st & BARK_BIT)),
            self.rd(dut.wdt_timer_rst_req_o),
            t_restart - t0,
        )
        # The far thresholds of leg T; a wdt_rst_ni_i pulse clears a held bite
        # request (CHK-BITE-CLEAR).
        await self._wdt_baseline(0xFFFF_0000, 0xFFFF_0010, 0)
        self._gate(True)

    # -- leg W ------------------------------------------------------------------

    async def _wkup_count(self) -> tuple[int, int, bool]:
        """One 64-bit wakeup count read by the method of ``<aon>/doc/programmers_guide.md:24-46``.

        When the two high words differ, the low word is read again and the count is the
        second high word with the new low word. Returns (value, time of the low-word read
        that is used, low word read again).
        """
        hi = await self._rd(WKUP_COUNT_HI)
        lo = await self._rd(WKUP_COUNT_LO)
        t_lo = self._now()
        hi2 = await self._rd(WKUP_COUNT_HI)
        if hi != hi2:
            lo = await self._rd(WKUP_COUNT_LO)
            t_lo = self._now()
        return (hi2 << 32) | lo, t_lo, hi != hi2

    async def _wkup_run(self, p: int, order: str, thr: int, pre: int, tag: str) -> dict:
        ctrl = p << WKUP_PRESC_LSB
        await self._wr(WKUP_CTRL, ctrl)
        regs = {
            "WKUP_THOLD_HI": (WKUP_THOLD_HI, thr >> 32),
            "WKUP_THOLD_LO": (WKUP_THOLD_LO, thr & M32),
            "WKUP_COUNT_HI": (WKUP_COUNT_HI, pre >> 32),
            "WKUP_COUNT_LO": (WKUP_COUNT_LO, pre & M32),
        }
        names = (
            ("WKUP_THOLD_HI", "WKUP_THOLD_LO", "WKUP_COUNT_HI", "WKUP_COUNT_LO")
            if order == "hi_first"
            else ("WKUP_THOLD_LO", "WKUP_THOLD_HI", "WKUP_COUNT_LO", "WKUP_COUNT_HI")
        )
        for name in names:
            addr, val = regs[name]
            await self._wr(addr, val)
            await self._poll_eq(name, addr, val, AON[name][1], "CHK-WKUP-WIDE")
        await self._wr(INTR_STATE, WKUP_BIT)
        st0 = await self._poll_eq("INTR_STATE", INTR_STATE, 0, WKUP_BIT, "CHK-WKUP-WIDE")
        rise: dict = {}
        probe = cocotb.top.aon_wkup_probe_o
        events = {"wkup": (lambda: self.rd(probe, 1 << 32) >> 32, lambda: self.rd(probe, M32))}
        watch = cocotb.start_soon(self._rise_counts(rise, events))
        t_wr = self._now()
        await self._wr(WKUP_CTRL, ctrl | WKUP_EN)
        t_en = self._now()
        passes = []
        reads = rereads = 0
        recorded = len(self.read_set_fails)
        after_bad = False
        gap = thr - pre
        limit = (gap + 64) * (p + 1) * P_W * 8
        start = self.pins.count["clk_i"]
        prev = pre
        while True:
            st = await self._rd(INTR_STATE)
            t_st = self._now()
            cnt, t_c, reread = await self._wkup_count()
            reads += 1
            rereads += reread
            edges = self._edges("clk_wdt_i", t_wr, self._now())
            low, top = wkup_count_bounds(prev, pre, edges, p)
            if not low <= cnt <= top:
                msg = (
                    f"CHK-WKUP-READ-SET FAIL: run={tag} p={p} preload=0x{pre:x} "
                    f"read={reads} reread={int(reread)} count=0x{cnt:x} "
                    f"bounds=[0x{low:x},0x{top:x}]"
                )
                if not (low <= cnt - (1 << 32) and cnt >> 32 == top >> 32):
                    raise AssertionError(msg)
                # The pass is left out: ``prev``, the pass list and every bound made from
                # it hold good counts only. The expired status is sticky, so the next
                # pass still shows it.
                self.logger.error(msg)
                self.read_set_fails.append(msg)
                after_bad = True
            else:
                passes.append(
                    {
                        "st": int(bool(st & WKUP_BIT)),
                        "count": cnt,
                        "t": t_st,
                        "tc": t_c,
                        "after_bad": after_bad,
                    }
                )
                after_bad = False
                prev = cnt
                if passes[-1]["st"]:
                    break
            if self.pins.count["clk_i"] - start > limit:
                raise AssertionError(
                    f"CHK-WKUP-WIDE FAIL: run={tag} p={p} thr=0x{thr:x}: the expired status "
                    f"did not set within {limit} clk_i cycles (last count 0x{prev:x})"
                )
        watch.kill()
        if len(self.read_set_fails) == recorded:
            self.logger.info(
                "CHK-WKUP-READ-SET PASS: run=%s p=%d preload=0x%x reads=%d rereads=%d last=0x%x "
                "last_bound=0x%x",
                tag,
                p,
                pre,
                reads,
                rereads,
                prev,
                top,
            )
        # A step over a pass that was left out spans two passes and is not one pass advance.
        steps = [b["count"] - a["count"] for a, b in zip(passes, passes[1:]) if not b["after_bad"]]
        d_pass = max(steps or [0])
        return {
            "rise": rise,
            "passes": passes,
            "t_en": t_en,
            "status_before": st0 & WKUP_BIT,
            "d_pass": d_pass,
            "n": passes[-1]["count"],
            "t": passes[-1]["t"],
        }

    def _grade_wide(self, run: dict, thr: int, pre: int, tag: str) -> int:
        """Early and late bounds of the expiry in count space. Returns the late bound."""
        passes = run["passes"]
        for i, x in enumerate(passes):
            if x["st"] and x["count"] < thr - COUNT_ALLOW:
                raise AssertionError(
                    f"CHK-WKUP-WIDE FAIL: run={tag} status set at pass {i} with count "
                    f"0x{x['count']:x} < thr - A (thr=0x{thr:x} A={COUNT_ALLOW})"
                )
        # The run stops at the first pass that reads the status set. The count read
        # of the pass before it is below thr + A + D_pass (A: the count copy lag;
        # D_pass: the most the count advances over one pass).
        # Exact early bound: the wakeup core's count low word at the first rise of
        # its wakeup output is at or above the threshold low word (aon_timer
        # README.md: the wakeup fires when the count reaches the threshold).
        got = run["rise"].get("wkup")
        if got is None or got < (thr & M32):
            raise AssertionError(
                f"CHK-WKUP-WIDE FAIL: run={tag} count low word at the wakeup rise {got} "
                f"< threshold low word 0x{thr & M32:x}"
            )
        late = COUNT_ALLOW + run["d_pass"]
        before = passes[-2]["count"] if len(passes) > 1 else pre
        assert before < thr + late, (
            f"CHK-WKUP-WIDE FAIL: run={tag} expiry late: the count read of the pass before the "
            f"status set was 0x{before:x} >= thr 0x{thr:x} + A {COUNT_ALLOW} + D_pass "
            f"{run['d_pass']}"
        )
        return late

    async def _wkup_stop(self) -> None:
        await self._wr(WKUP_CTRL, 0)
        await self._poll_eq("WKUP_CTRL", WKUP_CTRL, 0, WKUP_CTRL_FIELDS, "CHK-WKUP-WIDE")
        await self._wr(INTR_STATE, WKUP_BIT)
        await self._poll_eq("INTR_STATE", INTR_STATE, 0, WKUP_BIT, "CHK-WKUP-WIDE")

    async def _leg_w(self) -> None:
        cfg = self.tcfg
        r = cfg.r
        pre = 0xFFFF_FFF0
        thr1, thr2 = (1 << 32) | r, (1 << 32) | (2 * r)
        min_gap = min(thr1 - pre, thr2 - thr1)
        for p in cfg.presc:
            order = cfg.order_of(p)
            self.logger.info("INFO-LEG-W p=%d half_order=%s", p, order)
            # Control run (window closed).
            self._gate(False)
            ctl = await self._wkup_run(p, order, cfg.ts, cfg.ts - cfg.g, "control")
            line = (
                f"p={p} thr=0x0_{cfg.ts:x} preload=0x0_{cfg.ts - cfg.g:x} "
                f"status_before={ctl['status_before']} status_after=1"
            )
            assert ctl["status_before"] == 0, f"CTRL-WKUP-SMALL FAIL: {line}"
            self.logger.info("CTRL-WKUP-SMALL: %s", line)
            await self._wkup_stop()
            self._gate(True)
            runs = []
            for k, thr in ((1, thr1), (2, thr2)):
                run = await self._wkup_run(p, order, thr, pre, f"run{k}")
                self._precondition(run, min_gap, f"wkup p={p} run{k}")
                late = self._grade_wide(run, thr, pre, f"p={p} run{k}")
                self.logger.info(
                    "CHK-WKUP-TIME PASS: %s",
                    self._grade_rate(run, pre, p, "CHK-WKUP-TIME", f"wkup_run{k}"),
                )
                assert run["status_before"] == 0
                self.logger.info(
                    "CHK-WKUP-WIDE PASS: p=%d run=%d class=CROSS32 thr=0x%x_%08x preload=0x%x_%08x "
                    "allowance=%d status_before=0 count_at_expiry=0x%x passes=%d half_order=%s "
                    "late_bound=%d count_lo_at_wkup_rise=0x%x",
                    p,
                    k,
                    thr >> 32,
                    thr & M32,
                    pre >> 32,
                    pre & M32,
                    COUNT_ALLOW,
                    run["n"],
                    len(run["passes"]),
                    order,
                    late,
                    run["rise"]["wkup"],
                )
                runs.append(run)
                await self._wkup_stop()
            n1, n2 = runs[0]["n"], runs[1]["n"]
            line = f"p={p} r={r} n1=0x{n1:x} n2=0x{n2:x} allowance={COUNT_ALLOW} status_between=0"
            assert n2 >= thr2 - COUNT_ALLOW and n2 > n1, f"CHK-WKUP-LATER FAIL: {line}"
            self.logger.info("CHK-WKUP-LATER PASS: %s", line)

    # -- leg S ------------------------------------------------------------------

    async def _leg_s(self) -> None:
        cfg = self.tcfg
        cause = await self._rd(WKUP_CAUSE)
        assert cause & CAUSE_FIELD, (
            f"CTRL-WKUP-CAUSE FAIL: WKUP_CAUSE=0x{cause:x} after the wakeup expiries"
        )
        # The wakeup request and the wakeup interrupt of the timer have no stated
        # consumer: the internal interrupt vector is logged at the cause read.
        self.logger.info(
            "INFO-WKUP-CONSUMER wkup_cause=0x%x sep_internal_interrupts=0x%x",
            cause & CAUSE_FIELD,
            self.rd(cocotb.top.sep_internal_interrupts_probe_o, allow_unknown=True),
        )
        t_clear = self._now()
        await self._wr(WKUP_CAUSE, 0)
        after = await self._poll_eq("WKUP_CAUSE", WKUP_CAUSE, 0, CAUSE_FIELD, "CTRL-WKUP-CAUSE")
        # The clear crosses the same clock boundary as a set would, so its measured landing
        # time bounds the wait before a WKUP_CAUSE write is graded.
        landing_ps = self._now() - t_clear
        self.logger.info(
            "CTRL-WKUP-CAUSE: before_clear=%d after_clear=%d landing_ps=%d",
            cause & 1,
            after & CAUSE_FIELD,
            landing_ps,
        )

        n_checks = 0
        lanes = set()
        differs = {name: False for name in WALK_REGS}
        for pi in range(4):
            for name in cfg.walk_order:
                addr, mask, reset = AON[name]
                pat = cfg.patterns(name)[pi]
                hold = WKUP_EN if name == "WKUP_CTRL" else 0
                wv = pat & ~hold
                before = await self._shape_before(name, addr, wv, mask, hold)
                await self._wr(addr, wv)
                got = await self._poll_eq(name, addr, wv, mask, "CHK-WDT-SHAPE")
                lane = "hi" if addr & 0x4 else "lo"
                fc = field_compare(got, wv, mask)
                lanes.add(lane)
                n_checks += 1
                differs[name] |= (got & mask) != (reset & mask)
                self.logger.info(
                    "CHK-WDT-SHAPE PASS: reg=%s lane=%s before=0x%x %s",
                    name,
                    lane,
                    before & mask,
                    fc.fields(),
                )
            # WKUP_CAUSE (RW0C): a write cannot set it. A write lands no later than twice
            # the measured landing time of the clear plus 16 clk_wdt_i periods, so the
            # cause is read back-to-back from the write response to the end of that
            # window, and every read is graded.
            pat = cfg.patterns("WKUP_CAUSE")[pi]
            await self._wr_logged("WKUP-CAUSE-WRITE", WKUP_CAUSE, pat, "reg=WKUP_CAUSE")
            t_wr = self._now()
            reads = []
            while True:
                got = await self._rd(WKUP_CAUSE)
                reads.append(got)
                now = self._now()
                if now - t_wr >= 2 * landing_ps and self._edges("clk_wdt_i", t_wr, now) >= 16:
                    break
            bad = [r for r in reads if not field_compare(r, 0, CAUSE_FIELD).ok]
            fc = field_compare(bad[0] if bad else reads[-1], 0, CAUSE_FIELD)
            assert not bad, (
                f"CHK-WDT-SHAPE FAIL: WKUP_CAUSE set by a write of 0x{pat:x}: {fc.fields()} "
                f"set_reads={len(bad)}/{len(reads)} window=2x{landing_ps}ps+16 clk_wdt_i"
            )
            self.logger.info(
                "CHK-WDT-SHAPE PASS: reg=WKUP_CAUSE pattern=0x%08x %s reads=%d "
                "window=2x%dps+16 clk_wdt_i",
                pat,
                fc.fields(),
                len(reads),
                landing_ps,
            )
            n_checks += 1
        assert all(differs.values()), f"CHK-WDT-SHAPE FAIL: dead register {differs}"

        # Interrupt registers.
        for pi in range(4):
            pat = cfg.patterns("INTR")[pi]
            await self._wr(INTR_STATE, M32)
            await self._poll_eq("INTR_STATE", INTR_STATE, 0, INTR_FIELDS, "CHK-WDT-SHAPE")
            await self._wr_logged("WDT-INTR-WRITE", INTR_TEST, pat, "reg=INTR_TEST")
            r_test = await self._poll_eq(
                "INTR_STATE", INTR_STATE, pat & INTR_FIELDS, INTR_FIELDS, "CHK-WDT-SHAPE"
            )
            await self._wr_logged("WDT-INTR-WRITE", INTR_TEST, M32, "reg=INTR_TEST")
            r_all = await self._poll_eq(
                "INTR_STATE", INTR_STATE, INTR_FIELDS, INTR_FIELDS, "CHK-WDT-SHAPE"
            )
            await self._wr_logged("WDT-INTR-WRITE", INTR_STATE, pat, "reg=INTR_STATE")
            r_clr = await self._poll_eq(
                "INTR_STATE", INTR_STATE, INTR_FIELDS & ~pat, INTR_FIELDS, "CHK-WDT-SHAPE"
            )
            await self._wr(INTR_STATE, M32)
            n_checks += 3
            self.logger.info(
                "CHK-WDT-SHAPE PASS: reg=INTR_STATE/INTR_TEST pattern=0x%08x field_mask=0x%x "
                "after_test=0x%x expect=0x%x after_test_all=0x%x expect=0x%x "
                "after_w1c=0x%x expect=0x%x",
                pat,
                INTR_FIELDS,
                r_test & INTR_FIELDS,
                pat & INTR_FIELDS,
                r_all & INTR_FIELDS,
                INTR_FIELDS,
                r_clr & INTR_FIELDS,
                INTR_FIELDS & ~pat,
            )

        # WDOG_CTRL walk with the thresholds far above the count.
        await self._wr(WDOG_BARK_THOLD, 0xFFFF_FFF0)
        await self._wr(WDOG_BITE_THOLD, 0xFFFF_FFF8)
        await self._wr(WDOG_COUNT, 0)
        lanes.add("hi" if WDOG_CTRL & 0x4 else "lo")
        for pi in range(4):
            pat = cfg.patterns("WDOG_CTRL")[pi]
            before = await self._shape_before("WDOG_CTRL", WDOG_CTRL, pat, WDOG_CTRL_FIELDS)
            await self._wr(WDOG_CTRL, pat)
            got = await self._poll_eq(
                "WDOG_CTRL", WDOG_CTRL, pat, WDOG_CTRL_FIELDS, "CHK-WDT-SHAPE"
            )
            self.logger.info(
                "CHK-WDT-SHAPE PASS: reg=WDOG_CTRL pattern=0x%08x before=0x%x readback=0x%x "
                "field_mask=0x%x",
                pat,
                before & WDOG_CTRL_FIELDS,
                got,
                WDOG_CTRL_FIELDS,
            )
            n_checks += 1
        await self._wr(WDOG_CTRL, 0)
        await self._poll_eq("WDOG_CTRL", WDOG_CTRL, 0, WDOG_CTRL_FIELDS, "CHK-WDT-SHAPE")
        assert lanes == {"lo", "hi"}, f"CHK-WDT-SHAPE FAIL: lanes {lanes}"
        self.logger.info(
            "CHK-WDT-SHAPE PASS: regs=%d lanes=2 patterns=4 exact types=RW|RW1C|W|RW0C checks=%d",
            len(WALK_REGS) + 4,
            n_checks,
        )

        # Coherent count reads.
        await self._wr(WDOG_COUNT, 0)
        await self._poll_eq("WDOG_COUNT", WDOG_COUNT, 0, AON["WDOG_COUNT"][1], "CHK-WDT-COHERENT")
        await self._wr(WDOG_CTRL, WDOG_EN)
        gaps = iter(cfg.read_gaps)
        segs: list[list[int]] = [[], []]
        ctrl_reads: list[int] = []
        for i in range(1, 33):
            await ClockCycles(cocotb.top.clk_i, next(gaps) + 1)
            segs[0].append(await self._rd(WDOG_COUNT))
            if i in (8, 24):
                ctrl_reads.append(await self._rd(WDOG_CTRL))
            if i == 16:
                await self._wr(WDOG_BARK_THOLD, cfg.coh_bark)
                await self._wr(WDOG_BITE_THOLD, cfg.coh_bite)
                for name, val in (
                    ("WDOG_BARK_THOLD", cfg.coh_bark),
                    ("WDOG_BITE_THOLD", cfg.coh_bite),
                ):
                    got = await self._poll_eq(
                        name, AON[name][0], val, AON[name][1], "CHK-WDT-COHERENT"
                    )
                    self.logger.info(
                        "CTRL-WDT-THOLD: reg=%s lane=%s pattern=0x%08x readback=0x%08x "
                        "timer=enabled",
                        name,
                        "hi" if AON[name][0] & 4 else "lo",
                        val,
                        got,
                    )
        await self._wr(WDOG_CTRL, 0)
        await self._wr(WDOG_COUNT, 0x1000)
        await self._poll_eq(
            "WDOG_COUNT", WDOG_COUNT, 0x1000, AON["WDOG_COUNT"][1], "CHK-WDT-COHERENT"
        )
        await self._wr(WDOG_CTRL, WDOG_EN)
        for _ in range(32):
            await ClockCycles(cocotb.top.clk_i, next(gaps) + 1)
            segs[1].append(await self._rd(WDOG_COUNT))
        await self._wr(WDOG_CTRL, 0)
        seg_inc = [0, 0]
        for si, seg in enumerate(segs):
            for a, b in zip(seg, seg[1:]):
                assert b >= a, f"CHK-WDT-COHERENT FAIL: segment {si} count fell 0x{a:x} -> 0x{b:x}"
                seg_inc[si] += int(b > a)
            assert seg_inc[si] >= 1, (
                f"CHK-WDT-COHERENT FAIL: segment {si} increases={seg_inc[si]}, expected at least 1"
            )
        inc = sum(seg_inc)
        for c in ctrl_reads:
            fc = field_compare(c, WDOG_EN, WDOG_CTRL_FIELDS)
            assert fc.ok, f"CHK-WDT-COHERENT FAIL: WDOG_CTRL while counting {fc.fields()}"
        assert segs[1][0] >= 0x1000, f"CHK-WDT-COHERENT FAIL: first read 0x{segs[1][0]:x} < 0x1000"
        assert inc >= 3, f"CHK-WDT-COHERENT FAIL: only {inc} increases"
        self.logger.info(
            "CHK-WDT-COHERENT PASS: reads=%d segments=2 monotone=1 increases=%d "
            "seg0_increases=%d seg1_increases=%d ctrl_reads=%d ctrl=1",
            len(segs[0]) + len(segs[1]),
            inc,
            seg_inc[0],
            seg_inc[1],
            len(ctrl_reads),
        )

    # -- leg L ------------------------------------------------------------------

    async def _read_lock_state(self) -> dict[str, int]:
        out = {"WDOG_REGWEN": await self._rd(WDOG_REGWEN)}
        for name in THOLD_REGS:
            out[name] = await self._rd(AON[name][0])
        return out

    def _locked(self) -> dict[str, int]:
        """The leg L locked values: ``regwen`` 0 and the four drawn thresholds."""
        cfg = self.tcfg
        return {
            "WDOG_REGWEN": 0,
            "WDOG_BARK_THOLD": cfg.xb,
            "WDOG_BITE_THOLD": cfg.xd,
            "WKUP_THOLD_HI": cfg.xh,
            "WKUP_THOLD_LO": cfg.xl,
        }

    def _armed(self, st: dict[str, int]) -> int:
        """Registers of ``st`` that read their locked value, each unlike its reset value."""
        return sum(
            1
            for name, w in self._locked().items()
            if (st[name] & AON[name][1]) == (w & AON[name][1])
            and (w & AON[name][1]) != (AON[name][2] & AON[name][1])
        )

    def _grade_hold(self, st: dict[str, int], ev: str, when: str) -> None:
        for name, w in self._locked().items():
            fc = field_compare(st[name], w, AON[name][1])
            assert fc.ok, f"CHK-REGWEN-HOLD FAIL: event={ev} {when} reg={name} {fc.fields()}"

    async def _lock_ctrl(self, chk: str) -> None:
        """``WDOG_CTRL`` = ``pause_in_sleep`` only (the watchdog stays disabled), a
        value unlike its reset value, before the lock."""
        await self._wr(WDOG_CTRL, WDOG_PAUSE)
        await self._poll_eq("WDOG_CTRL", WDOG_CTRL, WDOG_PAUSE, WDOG_CTRL_FIELDS, chk)

    async def _relock(self, chk: str) -> None:
        """Program ``WDOG_CTRL`` and the four thresholds to their leg L values and
        clear ``WDOG_REGWEN``."""
        await self._lock_ctrl(chk)
        locked = self._locked()
        for name in THOLD_REGS:
            await self._wr(AON[name][0], locked[name])
            await self._poll_eq(name, AON[name][0], locked[name], AON[name][1], chk)
        await self._wr(WDOG_REGWEN, 0)
        await self._poll_eq("WDOG_REGWEN", WDOG_REGWEN, 0, REGWEN_FIELD, chk)

    async def _wdt_reset_event(self, rep: int) -> None:
        """CHK-REGWEN-WDTRST, control CTRL-REGWEN-WDTRST-ARMED.

        A ``wdt_rst_ni_i`` pulse resets the watchdog timer and its registers
        (clk_rst.adoc:62; watchdog.adoc:23). Before the pulse the five lock
        registers read their locked values, and ``_preload_aon`` moves every
        register of ``AON`` away from its reset value and sets the bark interrupt
        (tap ``wdt_bark_probe_o``).
        The first reads after the pulse and the reads ``WDT_WAIT`` periods later
        give every register of ``AON`` its reset value from the generated register
        metadata, and the bark interrupt reads 0. The leg then programs and locks
        the thresholds again, so the next event starts locked.
        """
        seed = self.tcfg.seed
        regs = ("WDOG_REGWEN",) + THOLD_REGS
        st = await self._read_lock_state()
        armed = self._armed(st)
        if armed != len(regs):
            raise AssertionError(
                f"CTRL-MISSING CHK-REGWEN-WDTRST: seed={seed} rep={rep} armed_before="
                f"{armed}/{len(regs)} {st}"
            )
        preload, bark_before = await self._preload_aon("CHK-REGWEN-WDTRST", f"rep={rep}")
        self.logger.info(
            "CTRL-REGWEN-WDTRST-ARMED: rep=%d armed_before=%d/%d preloaded=%s bark_before=%d",
            rep,
            armed,
            len(regs),
            ",".join(preload),
            bark_before,
        )
        await self._event("WDT_PULSE", "CHK-REGWEN-WDTRST")
        for when in ("first", "after_wait"):
            if when == "after_wait":
                await self._wait_wdt(WDT_WAIT)
            st = await self._grade_aon_reset(
                "CHK-REGWEN-WDTRST", f"rep={rep} {when}", "after the wdt_rst_ni pulse"
            )
        self.logger.info(
            "CHK-REGWEN-WDTRST PASS: seed=%d rep=%d regs=%d reset_values=1 regwen=%d bark=0x%x "
            "bite=0x%x wkup_hi=0x%x wkup_lo=0x%x wdog_count=0x%x intr_state=0x%x bark_irq=0 "
            "reads=first,after_wait armed_before=%d/%d preloaded=%d",
            seed,
            rep,
            len(AON),
            st["WDOG_REGWEN"] & REGWEN_FIELD,
            st["WDOG_BARK_THOLD"],
            st["WDOG_BITE_THOLD"],
            st["WKUP_THOLD_HI"],
            st["WKUP_THOLD_LO"],
            st["WDOG_COUNT"],
            st["INTR_STATE"],
            armed,
            len(regs),
            len(preload),
        )
        await self._relock("CHK-REGWEN-WDTRST")

    async def _read_all_aon(self) -> dict[str, int]:
        return {name: await self._rd(AON[name][0]) for name in AON}

    async def _preload_aon(self, chk: str, tag: str) -> tuple[list[str], int]:
        """Move every register of ``AON`` away from its reset value. The lock
        holds ``WDOG_REGWEN``, the thresholds and ``WDOG_CTRL`` (``_lock_ctrl``).
        The wakeup timer runs one expiry from its locked threshold to set
        ``WKUP_CAUSE``, which a write cannot set. The leg then writes
        ``WDTRST_PRELOAD`` (``WKUP_CTRL`` first, which stops the wakeup timer)
        and sets both ``INTR_STATE`` bits through ``INTR_TEST``. Control: every
        register of ``AON`` reads unlike its reset value and the bark interrupt
        (tap ``wdt_bark_probe_o``) reads 1."""
        dut = cocotb.top
        cfg = self.tcfg
        was = await self._ungraded()
        for name, val in (("WKUP_COUNT_HI", cfg.xh), ("WKUP_COUNT_LO", cfg.xl)):
            await self._wr(AON[name][0], val)
            await self._poll_eq(name, AON[name][0], val, AON[name][1], f"CTRL-MISSING {chk}")
        await self._wr(WKUP_CTRL, WKUP_EN)
        await self._poll_eq(
            "WKUP_CAUSE", WKUP_CAUSE, CAUSE_FIELD, CAUSE_FIELD, f"CTRL-MISSING {chk}"
        )
        for name, v in WDTRST_PRELOAD.items():
            await self._wr(AON[name][0], v)
        await self._wr(INTR_TEST, BARK_BIT | WKUP_BIT)
        pre = await self._read_all_aon()
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        bark_before = self.rd(dut.wdt_bark_probe_o)
        preload = [
            name for name in AON if (pre[name] & AON[name][1]) != (AON[name][2] & AON[name][1])
        ]
        if len(preload) != len(AON) or not bark_before:
            raise AssertionError(
                f"CTRL-MISSING {chk}: seed={self.tcfg.seed} {tag} preloaded={preload} "
                f"bark_before={bark_before} {pre}"
            )
        await self._regraded(was)
        return preload, bark_before

    async def _grade_aon_reset(self, chk: str, tag: str, after: str) -> dict[str, int]:
        """Every register of ``AON`` reads its reset value from the generated
        register metadata, and the bark interrupt (tap ``wdt_bark_probe_o``)
        reads 0."""
        dut = cocotb.top
        seed = self.tcfg.seed
        st = await self._read_all_aon()
        for name in AON:
            fc = field_compare(st[name], AON[name][2], AON[name][1])
            assert fc.ok, f"{chk} FAIL: seed={seed} {tag} reg={name} {after} {fc.fields()}"
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        bark = self.rd(dut.wdt_bark_probe_o)
        assert bark == 0, f"{chk} FAIL: seed={seed} {tag} wdt_bark_probe_o={bark} {after}"
        return st

    def _event_reached(self, chk: str, ev: str, load: str, low: int) -> None:
        """Control of ``chk``: the reset load of event ``ev`` read 0 in the pulse."""
        line = f"seed={self.tcfg.seed} event={ev} load={load} low={low}"
        if low != 0:
            raise AssertionError(f"CTRL-MISSING {chk}: {line}")
        self.logger.info("%s-EVENT: %s", chk.replace("CHK-", "CTRL-", 1), line)

    async def _event(self, ev: str, chk: str = "CHK-REGWEN-HOLD") -> None:
        dut = cocotb.top
        if ev == "WDT_PULSE":
            await RisingEdge(dut.clk_i)
            dut.wdt_rst_ni_i.value = 0
            await ClockCycles(dut.clk_i, PULSE_CYCLES)
            await ReadOnly()
            low = self.rd(dut.sep_cpu_reset_n_o)
            await RisingEdge(dut.clk_i)
            dut.wdt_rst_ni_i.value = 1
            self._event_reached(chk, ev, "sep_cpu_reset_n_o", low)
            await self._wait_high(dut.sep_cpu_reset_n_o, "sep_cpu_reset_n_o")
        elif ev == "DBG_PULSE":
            # Runs only on the full-CPU build, where dbg_rstb_i resets the EL2 debug
            # module; the debug reset input of the core wrapper (tap dbg_rst_l_probe_o,
            # tied to 1 on the CPU stub build) must read 0 in the pulse.
            await RisingEdge(dut.clk_i)
            dut.dbg_rstb_i.value = 0
            await ClockCycles(dut.clk_i, PULSE_CYCLES)
            await ReadOnly()
            low = self.rd(dut.dbg_rst_l_probe_o)
            await RisingEdge(dut.clk_i)
            dut.dbg_rstb_i.value = 1
            self._event_reached(chk, ev, "dbg_rst_l_probe_o", low)
            await ClockCycles(dut.clk_i, PULSE_CYCLES)
            self.n_dbg += 1
        elif ev == "SW_RESET":
            hmac = dut.hmac_gated_rst_n_probe_o
            self.swrst.value = await self.swrst.read_back()
            await self.swrst.park("hmac")
            for n in range(RESET_BOUND):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                if not self.rd(hmac):
                    break
            low = self.rd(hmac)
            self._event_reached(chk, ev, "hmac_gated_rst_n_probe_o", low)
            await RisingEdge(dut.clk_i)
            await self.swrst.release("hmac")
            await self._wait_high(hmac, "ip_rst_n[3]")
        elif ev == "OVRD":
            await RisingEdge(dut.clk_i)
            dut.jtag_sep_reset_n_val_i.value = 0
            dut.jtag_sep_reset_n_ovrd_i.value = 1
            await ClockCycles(dut.clk_i, OVRD_CYCLES)
            await ReadOnly()
            low = self.rd(dut.dbg_sep_reset_n_o)
            await RisingEdge(dut.clk_i)
            dut.jtag_sep_reset_n_ovrd_i.value = 0
            self._event_reached(chk, ev, "dbg_sep_reset_n_o", low)
            await self._wait_high(dut.dbg_sep_reset_n_o, "dbg_sep_reset_n_o")
        else:
            raise ValueError(ev)

    async def _lock_scope(self) -> None:
        """CHK-REGWEN-LOCK-SCOPE, with ``WDOG_REGWEN`` = 0 and both thresholds locked.

        A write to ``WDOG_CTRL`` does not change it; writes to ``WDOG_COUNT`` and
        the five wakeup registers land. Each write flips bits of the value read
        before it, so a landed write and an ignored write read differently. The
        landed wakeup writes come after the locked ``WDOG_CTRL`` write and are read
        back before ``WDOG_CTRL`` is read, so that read follows the completion of
        the locked write. ``WKUP_THOLD_HI`` and ``WKUP_THOLD_LO`` get their leg L
        values back at the end.
        """
        cfg = self.tcfg
        seed = cfg.seed
        chk = "CHK-REGWEN-LOCK-SCOPE"
        ctrl0 = await self._rd(WDOG_CTRL)
        ctrl_try = (ctrl0 ^ cfg.scope_ctrl_flip) & WDOG_CTRL_FIELDS
        # Any response code is accepted (the code of a locked write is not stated);
        # the B handshake itself shows that the write reached the DUT.
        wseq = SepAxiAccessSeq(
            "wdt_ctrl_locked_wr",
            op=SepAxiOp.WRITE,
            addr=WDOG_CTRL,
            wdata=ctrl_try,
            size=self.wdt._AXI_SIZE,
            allow_unverified_write_resp=True,
        )
        await self.start_seq(wseq)
        b_line = f"write=0x{ctrl_try:x} timed_out={int(wseq.timed_out)} bresp={wseq.resp_code}"
        if wseq.timed_out or wseq.resp_code not in (0, 1, 2, 3):
            raise AssertionError(f"CTRL-MISSING REGWEN-LOCK-WRITE: seed={seed} {b_line}")
        self.logger.info("CTRL-REGWEN-LOCK-WRITE: seed=%d %s", seed, b_line)
        landed = []
        wk = (
            ("WKUP_CTRL", WKUP_CTRL, cfg.scope_presc_flip, WKUP_CTRL_FIELDS),
            ("WKUP_COUNT_HI", WKUP_COUNT_HI, cfg.scope_wk_flip[0], AON["WKUP_COUNT_HI"][1]),
            ("WKUP_COUNT_LO", WKUP_COUNT_LO, cfg.scope_wk_flip[1], AON["WKUP_COUNT_LO"][1]),
            ("WKUP_THOLD_HI", WKUP_THOLD_HI, cfg.scope_wk_flip[2], AON["WKUP_THOLD_HI"][1]),
            ("WKUP_THOLD_LO", WKUP_THOLD_LO, cfg.scope_wk_flip[3], AON["WKUP_THOLD_LO"][1]),
        )
        for name, addr, flip, mask in wk:
            old = await self._rd(addr)
            new = (old ^ flip) & mask
            await self._wr(addr, new)
            await self._poll_eq(name, addr, new, mask, chk)
            landed.append(f"{name}=0x{old & mask:x}->0x{new:x}")
        ctrl1 = await self._rd(WDOG_CTRL)
        fc = field_compare(ctrl1, ctrl0, WDOG_CTRL_FIELDS)
        assert fc.ok, (
            f"{chk} FAIL: seed={seed} WDOG_CTRL changed by a write of 0x{ctrl_try:x} with "
            f"WDOG_REGWEN = 0: {fc.fields()}"
        )
        old = await self._rd(WDOG_COUNT)
        new = old ^ cfg.scope_count_flip
        await self._wr(WDOG_COUNT, new)
        await self._poll_eq("WDOG_COUNT", WDOG_COUNT, new, AON["WDOG_COUNT"][1], chk)
        landed.append(f"WDOG_COUNT=0x{old:x}->0x{new:x}")
        for name, val in (("WKUP_THOLD_HI", cfg.xh), ("WKUP_THOLD_LO", cfg.xl)):
            await self._wr(AON[name][0], val)
            await self._poll_eq(name, AON[name][0], val, AON[name][1], chk)
        self.logger.info(
            "%s PASS: seed=%d regwen=0 WDOG_CTRL=0x%x write=0x%x bresp=%d unchanged=1 landed=%s",
            chk,
            seed,
            ctrl1 & WDOG_CTRL_FIELDS,
            ctrl_try,
            wseq.resp_code,
            ",".join(landed),
        )

    async def _leg_l(self) -> None:
        cfg = self.tcfg
        r0 = await self._rd(WDOG_REGWEN)
        assert r0 & REGWEN_FIELD, f"CHK-REGWEN-STICKY FAIL: regwen reads 0x{r0:x} before the clear"
        await self._lock_ctrl("CHK-REGWEN-HOLD")
        for name, val in zip(THOLD_REGS, (cfg.xb, cfg.xd, cfg.xh, cfg.xl)):
            await self._wr(AON[name][0], val)
            await self._poll_eq(name, AON[name][0], val, AON[name][1], "CHK-REGWEN-HOLD")
        await self._wr(WDOG_REGWEN, 0)
        await self._poll_eq("WDOG_REGWEN", WDOG_REGWEN, 0, REGWEN_FIELD, "CHK-REGWEN-STICKY")
        await self._wr_logged(
            "REGWEN-STICKY-WRITE", WDOG_REGWEN, REGWEN_FIELD, "reg=WDOG_REGWEN after_clear=1"
        )
        await self._wait_wdt(WDT_WAIT)
        r1 = await self._rd(WDOG_REGWEN)
        fc = field_compare(r1, 0, REGWEN_FIELD)
        assert fc.ok, f"CHK-REGWEN-STICKY FAIL: write of 1 after the clear {fc.fields()}"
        self.logger.info("CHK-REGWEN-STICKY PASS: before=1 write1_after_clear regwen=0")
        # A completed AXI response is 0 to 3; a write with no response reads -1.
        rb = await self.wdt.write_tolerant(WDOG_BARK_THOLD, cfg.locked_b)
        rd = await self.wdt.write_tolerant(WDOG_BITE_THOLD, cfg.locked_d)
        await self._wait_wdt(WDT_WAIT)
        lb = await self._rd(WDOG_BARK_THOLD)
        ld = await self._rd(WDOG_BITE_THOLD)
        values = f"bark=0x{lb:08x} bark_bresp={rb} bite=0x{ld:08x} bite_bresp={rd}"
        assert lb == cfg.xb and ld == cfg.xd and 0 <= rb <= 3 and 0 <= rd <= 3, (
            f"CTRL-REGWEN-LOCKED FAIL: {values} after locked writes of bark=0x{cfg.locked_b:x} "
            f"bite=0x{cfg.locked_d:x} (each write needs a completed response)"
        )
        self.logger.info("CTRL-REGWEN-LOCKED: %s", values)
        await self._lock_scope()

        done = []
        n_wdtrst = 0
        for rep in range(cfg.repeat):
            for ev in cfg.events:
                if ev == "WDT_PULSE":
                    await self._wdt_reset_event(rep)
                    n_wdtrst += 1
                    continue
                await self._event(ev)
                st0 = await self._read_lock_state()
                self._grade_hold(st0, ev, "first")
                await self._wait_wdt(WDT_WAIT)
                st = await self._read_lock_state()
                self._grade_hold(st, ev, "after_wait")
                done.append(ev)
                self.logger.info(
                    "CHK-REGWEN-HOLD PASS: rep=%d event=%s first=%s after_wait=%s expect=%s",
                    rep,
                    ev,
                    _hexmap(st0),
                    _hexmap(st),
                    _hexmap(self._locked()),
                )
        assert n_wdtrst == cfg.repeat, (
            f"CHK-REGWEN-WDTRST FAIL: the wdt_rst_ni event ran {n_wdtrst} times, expected "
            f"{cfg.repeat}"
        )
        assert done, "CHK-REGWEN-HOLD FAIL: no hold event ran"
        if self.dbg_cell:
            # On the VCS full-CPU build the dbg_rstb_i cell must have run and been graded.
            assert self.n_dbg == cfg.repeat and self.n_dbg == done.count("DBG_PULSE"), (
                f"CHK-REGWEN-HOLD FAIL: event=DBG_PULSE ran {self.n_dbg} times, expected "
                f"{cfg.repeat}; the dbg_rstb_i cell was not graded"
            )
            self.logger.info(
                "CHK-REGWEN-HOLD PASS: event=DBG_PULSE count=%d expect regwen=0 "
                "bark=0x%08x bite=0x%08x wkup_hi=0x%08x wkup_lo=0x%08x unchanged",
                self.n_dbg,
                cfg.xb,
                cfg.xd,
                cfg.xh,
                cfg.xl,
            )
        self.logger.info(
            "CHK-REGWEN-HOLD PASS: events=%s expect regwen=0 bark=0x%08x bite=0x%08x "
            "wkup_hi=0x%08x wkup_lo=0x%08x unchanged",
            ",".join(done),
            cfg.xb,
            cfg.xd,
            cfg.xh,
            cfg.xl,
        )

        # Cold reset. Controls: the registers read their locked values just
        # before it, whichever event of the drawn order came last, and the
        # preloaded registers and the bark interrupt read unlike their reset values.
        armed = self._armed(await self._read_lock_state())
        assert armed == 5, f"CHK-REGWEN-COLD FAIL: armed_before={armed}/5"
        preload, _ = await self._preload_aon("CHK-REGWEN-COLD", "cold")
        await self.pulse_rst_ni(hold_cycles=PULSE_CYCLES, release_bound=RESET_BOUND)
        st = await self._grade_aon_reset("CHK-REGWEN-COLD", "cold", "after the cold reset")
        await self._wr(WDOG_BARK_THOLD, cfg.cold_bark)
        await self._poll_eq(
            "WDOG_BARK_THOLD",
            WDOG_BARK_THOLD,
            cfg.cold_bark,
            AON["WDOG_BARK_THOLD"][1],
            "CHK-REGWEN-COLD",
        )
        self.logger.info(
            "CHK-REGWEN-COLD PASS: regs=%d reset_values=1 regwen=%d bark=%d bite=%d wkup_hi=%d "
            "wkup_lo=%d wdog_count=0x%x intr_state=0x%x bark_irq=0 write_lands=1 armed_before=%d/5 "
            "preloaded=%d",
            len(AON),
            st["WDOG_REGWEN"] & REGWEN_FIELD,
            st["WDOG_BARK_THOLD"],
            st["WDOG_BITE_THOLD"],
            st["WKUP_THOLD_HI"],
            st["WKUP_THOLD_LO"],
            st["WDOG_COUNT"],
            st["INTR_STATE"],
            armed,
            len(preload),
        )

    # -- leg P ------------------------------------------------------------------

    async def _timed_rd(self, addr: int) -> tuple[int, int, int]:
        """One register read. Returns (value, issue time, completion time)."""
        s = self._now()
        v = await self._rd(addr)
        return v, s, self._now()

    async def _pet(self) -> None:
        """CHK-WDT-PET and CHK-WDT-PET-HOLD, control CTRL-WDT-PET-BARK."""
        cfg = self.tcfg
        seed = cfg.seed
        pb, pet_at = cfg.pb, cfg.pet_at
        a = COUNT_ALLOW
        await self._wdt_baseline(pb, WDOG_FAR_BITE, 0)
        await self._wr(WDOG_CTRL, WDOG_EN)
        await self._poll_eq("WDOG_CTRL", WDOG_CTRL, WDOG_EN, WDOG_CTRL_FIELDS, "CHK-WDT-PET")
        # The read-back follows the landing of the enable, so the count starts
        # no later than t_en_rb (theory_of_operation.md:27-28).
        t_en_rb = self._now()
        start = self.pins.count["clk_wdt_i"]
        limit = 4 * pb + 512

        def _late(what: str) -> None:
            if self.pins.count["clk_wdt_i"] - start > limit:
                raise AssertionError(
                    f"CHK-WDT-PET FAIL: seed={seed} {what} within {limit} clk_wdt_i periods"
                )

        # Before the pet: the count climbs to pet_at, below pb - 31.
        cnt = 0
        while cnt < pet_at:
            st = await self._rd(INTR_STATE)
            cnt = await self._rd(WDOG_COUNT)
            assert not (st & BARK_BIT), (
                f"CHK-WDT-PET-HOLD FAIL: seed={seed} bark set before the pet with count "
                f"0x{cnt:x} < bark threshold {pb}"
            )
            _late(f"count never reached pet_at={pet_at} (last 0x{cnt:x})")
        c_before = cnt
        t_pet = self._now()
        await self._wr(WDOG_COUNT, 0)
        c_after, _s, d_after = await self._timed_rd(WDOG_COUNT)
        e_pet = self._edges("clk_wdt_i", t_pet, d_after)
        line = (
            f"seed={seed} count_before=0x{c_before:x} count_after=0x{c_after:x} "
            f"E_since_pet_write={e_pet}"
        )
        if not (c_after < c_before and c_after <= e_pet):
            raise AssertionError(f"CHK-WDT-PET FAIL: count does not restart from 0: {line}")
        self.logger.info("CHK-WDT-PET PASS: %s", line)

        # The hold window ends with a status read issued pb + A + 1 clk_wdt_i
        # periods after the enable read-back: from the count start, CHK-WDT-BARK-TIME
        # shows a bark by bx + A periods, so an unpetted run barks before that read.
        hold_end = pb + a + 1
        reads = 0
        max_cnt = c_after
        while True:
            st, s_st, _d = await self._timed_rd(INTR_STATE)
            cnt = await self._rd(WDOG_COUNT)
            reads += 1
            max_cnt = max(max_cnt, cnt)
            if st & BARK_BIT:
                raise AssertionError(
                    f"CHK-WDT-PET-HOLD FAIL: seed={seed} bark set after the pet with count "
                    f"0x{cnt:x}, status read {reads} (bark threshold {pb})"
                )
            if self._edges("clk_wdt_i", t_en_rb, s_st) >= hold_end:
                break
            _late("the hold window did not close")
        if max_cnt >= pb - self.copy_age:
            raise AssertionError(
                f"CTRL-MISSING CHK-WDT-PET-HOLD: seed={seed} count 0x{max_cnt:x} reached "
                f"pb - A_c in the hold window (pb={pb}, A_c={self.copy_age})"
            )
        self.logger.info(
            "CHK-WDT-PET-HOLD PASS: seed=%d bark_thold=%d pet_at_count=%d status_reads=%d "
            "bark=0 hold_end_periods=%d max_count=%d",
            seed,
            pb,
            c_before,
            reads,
            hold_end,
            max_cnt,
        )

        # Control: the same run barks once the petted count reaches pb.
        was = await self._ungraded()
        while True:
            st = await self._rd(INTR_STATE)
            cnt = await self._rd(WDOG_COUNT)
            if st & BARK_BIT:
                break
            _late("no bark after the pet")
        if cnt < pb - a:
            raise AssertionError(
                f"CTRL-MISSING CHK-WDT-PET-HOLD: seed={seed} bark with count 0x{cnt:x} < "
                f"pb - A ({pb} - {a})"
            )
        await self._wr(WDOG_CTRL, 0)
        await self._wr(INTR_STATE, BARK_BIT)
        self.logger.info("CTRL-WDT-PET-BARK: seed=%d bark=1 count=%d pb=%d", seed, cnt, pb)
        await self._regraded(was)

    async def _thold_zero(self) -> None:
        """CHK-WDT-THOLD-ZERO, control CTRL-WDT-THOLD-ZERO."""
        dut = cocotb.top
        seed = self.tcfg.seed
        a = COUNT_ALLOW
        await self._wdt_baseline(0, WDOG_FAR_BITE, 0)
        await self._wait_wdt(WDT_WAIT)
        st0 = await self._rd(INTR_STATE)
        if st0 & BARK_BIT:
            raise AssertionError(
                f"CTRL-MISSING CHK-WDT-THOLD-ZERO: seed={seed} bark set with the watchdog "
                f"disabled (INTR_STATE=0x{st0:x})"
            )
        self.logger.info("CTRL-WDT-THOLD-ZERO: seed=%d enable=0 bark_thold=0 bark=0", seed)
        await self._wr(WDOG_CTRL, WDOG_EN)
        await self._poll_eq("WDOG_CTRL", WDOG_CTRL, WDOG_EN, WDOG_CTRL_FIELDS, "CHK-WDT-THOLD-ZERO")
        await ClockCycles(dut.clk_wdt_i, 1 + a)
        st1 = await self._rd(INTR_STATE)
        line = f"seed={seed} bark_thold=0 enable=1 wait_periods={1 + a} INTR_STATE=0x{st1:x}"
        if not (st1 & BARK_BIT):
            raise AssertionError(f"CHK-WDT-THOLD-ZERO FAIL: no bark: {line}")
        self.logger.info("CHK-WDT-THOLD-ZERO PASS: %s bark=1", line)
        await self._wr(WDOG_CTRL, 0)
        await self._poll_eq("WDOG_CTRL", WDOG_CTRL, 0, WDOG_CTRL_FIELDS, "CHK-WDT-THOLD-ZERO")
        await self._wr(INTR_STATE, BARK_BIT)
        await self._poll_eq("INTR_STATE", INTR_STATE, 0, BARK_BIT, "CHK-WDT-THOLD-ZERO")

    async def _thold_below(self) -> None:
        """CHK-WDT-THOLD-BELOW for the bark and then the bite, control CTRL-WDT-THOLD-BELOW.

        Each threshold is written at or below a count read taken before the
        write; the count only rises, so the threshold is at or below the count
        when the write lands. The read-back of the threshold follows the landing
        (theory_of_operation.md:27-28). One clk_wdt_i period later the compare
        holds on a tick; ``A`` more periods cover the crossing to the status, as
        CHK-WDT-BARK-TIME grades on every run. The bite request is the
        ``wdt_timer_rst_req_o`` port.
        """
        dut = cocotb.top
        cfg = self.tcfg
        seed = cfg.seed
        a = COUNT_ALLOW
        await self._wdt_baseline(WDOG_FAR_BARK, WDOG_FAR_BITE, 0)
        await self._wr(WDOG_CTRL, WDOG_EN)
        # The count wait is set-up: no coherence check grades its back-to-back reads.
        was = await self._ungraded()
        start = self.pins.count["clk_wdt_i"]
        cnt = 0
        while cnt < cfg.below_c:
            cnt = await self._rd(WDOG_COUNT)
            if self.pins.count["clk_wdt_i"] - start > 16 * cfg.below_c + 512:
                raise AssertionError(
                    f"CHK-WDT-THOLD-BELOW FAIL: seed={seed} count never reached "
                    f"{cfg.below_c} (last 0x{cnt:x})"
                )
        for ev, addr, off in (
            ("bark", WDOG_BARK_THOLD, cfg.below_off),
            ("bite", WDOG_BITE_THOLD, cfg.bite_off),
        ):
            c_read = await self._rd(WDOG_COUNT)
            if ev == "bark":
                await self._regraded(was)
            st = await self._rd(INTR_STATE)
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            req = self.rd(dut.wdt_timer_rst_req_o)
            await RisingEdge(dut.clk_i)
            before = int(bool(st & BARK_BIT)) if ev == "bark" else req
            if before:
                raise AssertionError(
                    f"CTRL-MISSING CHK-WDT-THOLD-BELOW: seed={seed} {ev} already set before "
                    f"the threshold write (count 0x{c_read:x})"
                )
            thr = c_read - off
            name = "WDOG_BARK_THOLD" if ev == "bark" else "WDOG_BITE_THOLD"
            await self._wr(addr, thr)
            await self._poll_eq(name, addr, thr, AON[name][1], "CHK-WDT-THOLD-BELOW")
            await ClockCycles(dut.clk_wdt_i, 1 + a)
            if ev == "bark":
                st1 = await self._rd(INTR_STATE)
                got = int(bool(st1 & BARK_BIT))
            else:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                got = self.rd(dut.wdt_timer_rst_req_o)
                await RisingEdge(dut.clk_i)
            line = (
                f"seed={seed} event={ev} count_before_write=0x{c_read:x} threshold=0x{thr:x} "
                f"offset={off} before=0 wait_periods={1 + a} after={got}"
            )
            if got != 1:
                raise AssertionError(f"CHK-WDT-THOLD-BELOW FAIL: {line}")
            self.logger.info("CHK-WDT-THOLD-BELOW PASS: %s", line)
        self.logger.info("CTRL-WDT-THOLD-BELOW: seed=%d bark=0 bite=0 before each write", seed)
        # The bite request holds until wdt_rst_ni asserts; the watchdog reset
        # clears it (reset_controller.adoc:58-60).
        await self._bite_clear("thold_below")

    async def _pet_after_bark(self) -> None:
        """CHK-WDT-PET-BITE: a pet after the bark keeps the bite request low."""
        dut = cocotb.top
        seed = self.tcfg.seed
        pb = self.tcfg.pb
        pd = pb + PET_BITE_GAP
        a = COUNT_ALLOW
        await self._wdt_baseline(pb, pd, 0)
        # Each threshold reads back once it lands in the clk_wdt_i domain.
        rb = {}
        for name, addr, want in (
            ("WDOG_BARK_THOLD", WDOG_BARK_THOLD, pb),
            ("WDOG_BITE_THOLD", WDOG_BITE_THOLD, pd),
        ):
            rb[name] = await self._poll_eq(name, addr, want, AON[name][1], "CTRL-WDT-PET-BITE")
        self.logger.info(
            "CTRL-WDT-PET-BITE LOG: seed=%d bark_thold_rb=0x%x bite_thold_rb=0x%x",
            seed,
            rb["WDOG_BARK_THOLD"] & AON["WDOG_BARK_THOLD"][1],
            rb["WDOG_BITE_THOLD"] & AON["WDOG_BITE_THOLD"][1],
        )
        req = SepBitWatch(dut.wdt_timer_rst_req_o, name="wdt_timer_rst_req_o").start()
        await self._wr(WDOG_CTRL, WDOG_EN)
        await self._poll_eq("WDOG_CTRL", WDOG_CTRL, WDOG_EN, WDOG_CTRL_FIELDS, "CHK-WDT-PET-BITE")
        t_en_rb = self._now()
        mr = req.mark()
        start = self.pins.count["clk_wdt_i"]
        limit = 4 * pd + 512
        while True:
            st = await self._rd(INTR_STATE)
            cnt = await self._rd(WDOG_COUNT)
            if st & BARK_BIT:
                break
            if self.pins.count["clk_wdt_i"] - start > limit:
                raise AssertionError(
                    f"CTRL-MISSING CHK-WDT-PET-BITE: seed={seed} no bark within {limit} "
                    f"clk_wdt_i periods (last count 0x{cnt:x}, bark threshold {pb})"
                )
        if cnt >= pd - a:
            raise AssertionError(
                f"CTRL-MISSING CHK-WDT-PET-BITE: seed={seed} count 0x{cnt:x} at the bark read "
                f"is not below WDOG_BITE_THOLD - A ({pd} - {a})"
            )
        await self._wr(WDOG_COUNT, 0)
        end = pd + a + 1
        while True:
            st_end, s_st, _d = await self._timed_rd(INTR_STATE)
            if self._edges("clk_wdt_i", t_en_rb, s_st) >= end:
                break
        rises = req.rises_since(mr)
        high = req.high_clocks_since(mr)
        await self._wr(WDOG_CTRL, 0)
        await self._wr(INTR_STATE, BARK_BIT)
        st_clr = await self._poll_eq("INTR_STATE", INTR_STATE, 0, BARK_BIT, "CHK-WDT-PET-BITE")
        await req.stop()
        bark_end = int(bool(st_end & BARK_BIT))
        line = (
            f"seed={seed} bark_thold={pb} bite_thold={pd} "
            f"bite_thold_rb={rb['WDOG_BITE_THOLD'] & AON['WDOG_BITE_THOLD'][1]} "
            f"count_at_bark_read=0x{cnt:x} "
            f"window_periods={end} rst_req_rises={rises} rst_req_high_clk={high} "
            f"bark_at_window_end={bark_end} bark_after_w1c={int(bool(st_clr & BARK_BIT))}"
        )
        if rises or high or not bark_end or st_clr & BARK_BIT:
            raise AssertionError(f"CHK-WDT-PET-BITE FAIL: {line}")
        self.logger.info("CHK-WDT-PET-BITE PASS: %s", line)

    async def _bite_first(self) -> None:
        """CHK-WDT-BITE-FIRST: a bite threshold below the bark threshold bites with no bark.

        "The bark and bite thresholds are independent: each fires once the
        watchdog count reaches its own threshold, whether or not the other has
        fired." (``hw/sys/sep/doc/watchdog.adoc:29``). With the bite threshold
        ``BITE_FIRST_BITE`` below the bark threshold ``BITE_FIRST_BARK``, the bite
        request rises, the count tap ``wdt_wdog_count_o`` on the ``clk_i`` edge of
        the first rise is at or above the bite threshold and at most
        ``CLKSTOP_PAST`` counts above it, the bark line (tap ``wdt_bark_probe_o``)
        reads 0 on every ``clk_i`` edge from the enable write to the end of the
        status read, and that read shows the bark status 0. Control: a
        ``WDOG_COUNT`` read after the status read is below the bark threshold, so
        the bark is not due at the status read (CTRL-MISSING otherwise). No text
        states the latency from the threshold to the rise: ``CLKSTOP_PAST`` is the
        allowance that CHK-WDT-CLKSTOP-BITE gives the same path. The wait of 64
        periods past the threshold is a limit for a bite that never rises; it
        grades no latency.
        """
        dut = cocotb.top
        chk = "CHK-WDT-BITE-FIRST"
        was = await self._ungraded()
        await self._wdt_baseline(BITE_FIRST_BARK, BITE_FIRST_BITE, 0)
        watch = SepBitWatch(dut.wdt_timer_rst_req_o, name="wdt_timer_rst_req_o").start()
        bark = SepBitWatch(dut.wdt_bark_probe_o, name="wdt_bark_probe_o").start()
        mw, mb = watch.mark(), bark.mark()
        rise: dict = {}
        events = {
            "bite": (
                lambda: self.rd(dut.wdt_timer_rst_req_o),
                lambda: self.rd(dut.wdt_wdog_count_o),
            )
        }
        tap = cocotb.start_soon(self._rise_counts(rise, events))
        await self._wr(WDOG_CTRL, WDOG_EN)
        for _ in range((BITE_FIRST_BITE + 64) * P_W):
            await RisingEdge(dut.clk_i)
            if watch.rises_since(mw):
                break
        tap.kill()
        st = await self._rd(INTR_STATE)
        bark_high = bark.high_clocks_since(mb)
        cnt = await self._rd(WDOG_COUNT)
        bite_cnt = rise.get("bite")
        count_bound = BITE_FIRST_BITE + CLKSTOP_PAST
        line = (
            f"seed={self.tcfg.seed} bite_thold=0x{BITE_FIRST_BITE:x} "
            f"bark_thold=0x{BITE_FIRST_BARK:x} "
            f"bite_rise_clk={watch.rise_clks_since(mw)[:1] or 'none'} "
            f"count_at_bite_rise={'none' if bite_cnt is None else f'0x{bite_cnt:x}'} "
            f"count_bound=0x{count_bound:x} "
            f"bark_line_high_clk={bark_high} bark_status={int(bool(st & BARK_BIT))} "
            f"count_after_status=0x{cnt:x}"
        )
        await watch.stop()
        await bark.stop()
        await self._wr(WDOG_CTRL, 0)
        if self.rd(dut.wdt_timer_rst_req_o):
            await self._bite_clear("bite_first")
        if cnt >= BITE_FIRST_BARK:
            raise AssertionError(f"CTRL-MISSING {chk}: count reached the bark threshold: {line}")
        bite_ok = bite_cnt is not None and BITE_FIRST_BITE <= bite_cnt <= count_bound
        if not bite_ok or bark_high or st & BARK_BIT:
            raise AssertionError(f"{chk} FAIL: {line}")
        self.logger.info("%s PASS: %s", chk, line)
        await self._regraded(was)

    async def _leg_p(self) -> None:
        await self._pet()
        await self._pet_after_bark()
        await self._thold_zero()
        await self._thold_below()
        await self._bite_first()

    # -- leg K ------------------------------------------------------------------

    def _widx(self) -> int:
        """The ``clk_wdt_i`` rising-edge index at the pin now."""
        return self.pins.count["clk_wdt_i"]

    async def _wk_step(self, old: int, new: int, i_ref: int, due: int, chk: str, tag: str) -> dict:
        """Read ``WKUP_COUNT_LO`` back to back until it steps from ``old`` to ``new``.

        Returns the issue time and ``clk_wdt_i`` edge index of the last read of
        ``old`` (``s_o``, ``i_s``), the completion time, edge index and value of the
        first read of ``new`` (``d_n``, ``i_d``, ``v``) and the reads. A first read of ``new``
        means the step came before the poll window; any other value, or no step
        within PRESC_LATE periods after ``due`` edges from ``i_ref``, fails.
        """
        seed = self.tcfg.seed
        s_old = i_old = None
        n = 0
        while True:
            i_s = self._widx()
            v, s, d = await self._timed_rd(WKUP_COUNT_LO)
            i_d = self._widx()
            n += 1
            if v == new:
                if s_old is None:
                    raise AssertionError(
                        f"{chk} FAIL: seed={seed} {tag}: the first poll read is already "
                        f"0x{new:x}; the count stepped before the poll window"
                    )
                return {"s_o": s_old, "i_s": i_old, "d_n": d, "i_d": i_d, "v": v, "reads": n}
            if v != old:
                raise AssertionError(
                    f"{chk} FAIL: seed={seed} {tag}: WKUP_COUNT_LO read 0x{v:x}, expected "
                    f"0x{old:x} or 0x{new:x}"
                )
            s_old, i_old = s, i_s
            if i_d - i_ref > due + PRESC_LATE:
                raise AssertionError(
                    f"{chk} FAIL: seed={seed} {tag}: no step to 0x{new:x} within "
                    f"{due + PRESC_LATE} clk_wdt_i periods"
                )

    async def _leg_k(self) -> None:
        """Wakeup timer at prescaler 4095 with threshold 0, and the restart write.

        The count starts at ``WKUP_K_PRELOAD``. The count reads of ``_wk_step`` are
        the low word of the preload plus the steps since the enable: the 64-bit
        count carries into ``WKUP_COUNT_HI`` (``<aon>/README.md:29-32``).
        """
        dut = cocotb.top
        cfg = self.tcfg
        seed = cfg.seed
        a = COUNT_ALLOW
        per = PRESC_MAX + 1
        ctrl = PRESC_MAX << WKUP_PRESC_LSB
        pre = WKUP_K_PRELOAD

        def lo(k: int) -> int:
            return (pre + k) & M32

        await self._wr(WKUP_CTRL, ctrl)
        await self._poll_eq("WKUP_CTRL", WKUP_CTRL, ctrl, WKUP_CTRL_FIELDS, "CHK-WKUP-PRESC-MAX")
        for name, val in (
            ("WKUP_THOLD_HI", 0),
            ("WKUP_THOLD_LO", 0),
            ("WKUP_COUNT_LO", pre),
            ("WKUP_COUNT_HI", 0),
        ):
            await self._wr(AON[name][0], val)
            await self._poll_eq(name, AON[name][0], val, AON[name][1], "CHK-WKUP-PRESC-MAX")
        await self._wr(INTR_STATE, WKUP_BIT)
        await self._poll_eq("INTR_STATE", INTR_STATE, 0, WKUP_BIT, "CHK-WKUP-THOLD-ZERO")
        await self._wr(WKUP_CAUSE, 0)
        await self._poll_eq("WKUP_CAUSE", WKUP_CAUSE, 0, CAUSE_FIELD, "CHK-WKUP-THOLD-ZERO")

        t_en = self._now()
        i_en = self._widx()
        await self._wr(WKUP_CTRL, ctrl | WKUP_EN)
        await self._poll_eq(
            "WKUP_CTRL", WKUP_CTRL, ctrl | WKUP_EN, WKUP_CTRL_FIELDS, "CHK-WKUP-PRESC-MAX"
        )
        t_en_rb = self._now()
        await ClockCycles(dut.clk_wdt_i, per - PRESC_EARLY)
        st0 = await self._rd(INTR_STATE)
        cause0, _s, d_pair = await self._timed_rd(WKUP_CAUSE)
        e_pair = self._edges("clk_wdt_i", t_en, d_pair)
        if e_pair > per:
            raise AssertionError(
                f"CTRL-MISSING CHK-WKUP-THOLD-ZERO: seed={seed} the early status and cause "
                f"reads completed {e_pair} clk_wdt_i periods after the enable write, above {per}"
            )
        self.logger.info(
            "CTRL-WKUP-THOLD-ZERO: seed=%d early_reads_E=%d status=%d cause=%d",
            seed,
            e_pair,
            int(bool(st0 & WKUP_BIT)),
            cause0 & CAUSE_FIELD,
        )
        if (st0 & WKUP_BIT) or (cause0 & CAUSE_FIELD):
            raise AssertionError(
                f"CHK-WKUP-THOLD-ZERO FAIL: seed={seed} expired status {int(bool(st0 & WKUP_BIT))}"
                f" cause {cause0 & CAUSE_FIELD} at E={e_pair} <= {per} periods after the enable "
                "write, before the first prescaler completion"
            )
        st_1 = await self._wk_step(lo(0), lo(1), i_en, per, "CHK-WKUP-THOLD-ZERO", "enable")
        d1n = st_1["d_n"]
        await ClockCycles(dut.clk_wdt_i, a)
        st1 = await self._rd(INTR_STATE)
        cause1 = await self._rd(WKUP_CAUSE)
        line = (
            f"seed={seed} prescaler={PRESC_MAX} thold=0 preload=0x{pre:x} early_E={e_pair} "
            "early_status=0 "
            f"early_cause=0 status_after_step={int(bool(st1 & WKUP_BIT))} "
            f"cause_after_step={cause1 & CAUSE_FIELD} wait_periods={a}"
        )
        if not ((st1 & WKUP_BIT) and (cause1 & CAUSE_FIELD)):
            raise AssertionError(f"CHK-WKUP-THOLD-ZERO FAIL: not set at the first step: {line}")
        self.logger.info("CHK-WKUP-THOLD-ZERO PASS: %s", line)

        # Threshold 0x1_0000_0000: above the count until the run crosses the carry.
        # It moves before the clears, else threshold 0 sets them again at the next
        # completion (<aon>/README.md:44).
        cross = "CHK-WKUP-CROSS-4095"
        await self._wr(WKUP_THOLD_HI, 1)
        thold_hi_rd = await self._poll_eq(
            "WKUP_THOLD_HI", WKUP_THOLD_HI, 1, AON["WKUP_THOLD_HI"][1], cross
        )
        await self._wr(INTR_STATE, WKUP_BIT)
        await self._poll_eq("INTR_STATE", INTR_STATE, 0, WKUP_BIT, cross)
        await self._wr(WKUP_CAUSE, 0)
        await self._poll_eq("WKUP_CAUSE", WKUP_CAUSE, 0, CAUSE_FIELD, cross)

        # Restart write with the same value, restart_gap periods after the clears.
        await ClockCycles(dut.clk_wdt_i, cfg.restart_gap)
        t_w = self._now()
        i_w = self._widx()
        await self._wr(WKUP_CTRL, ctrl | WKUP_EN)
        await self._poll_eq(
            "WKUP_CTRL", WKUP_CTRL, ctrl | WKUP_EN, WKUP_CTRL_FIELDS, "CHK-WKUP-RESTART"
        )
        t_w_rb = self._now()
        await ClockCycles(dut.clk_wdt_i, per - PRESC_EARLY)
        st_2 = await self._wk_step(lo(1), lo(2), i_w, per, "CHK-WKUP-RESTART", "restart")
        st_below = await self._rd(INTR_STATE)
        cause_below = await self._rd(WKUP_CAUSE)
        e_restart = self._edges("clk_wdt_i", d1n, st_2["s_o"])
        line = (
            f"seed={seed} restart_gap={cfg.restart_gap} E_first_step_to_last_old_read="
            f"{e_restart} period={per}"
        )
        if e_restart < per:
            raise AssertionError(f"CHK-WKUP-RESTART FAIL: {line}")
        self.logger.info(
            "CHK-WKUP-RESTART PASS: %s thold_hi=1 count=0x%x_after_one_period", line, lo(1)
        )
        # The step after each write against the write landing: the landing lies
        # between the write and its read-back, so this bracket is wider than one
        # period of difference and is logged, not graded.
        self.logger.info(
            "INFO-WKUP-STEP-AFTER-WRITE LOG: seed=%d enable=[%d,%d) restart=[%d,%d) period=%d",
            seed,
            self._edges("clk_wdt_i", t_en_rb, st_1["s_o"]),
            self._edges("clk_wdt_i", t_en, st_1["d_n"]),
            self._edges("clk_wdt_i", t_w_rb, st_2["s_o"]),
            self._edges("clk_wdt_i", t_w, st_2["d_n"]),
            per,
        )

        # CHK-WKUP-PRESC-MAX: N = PRESC_RUN count steps from the step to 2 to the
        # step to 2 + N. Each step lies at an edge between the issue of the last
        # read of the old count and the end of the first read of the new count;
        # the edge indices are taken at the pin before and after each read, so a
        # step is known to within u = i_d - i_s edges (two back-to-back reads plus
        # one edge for an index taken in the time step of an edge). A read shows the
        # count copy. With a fixed refresh period of the copy that divides 4096, both
        # steps have the same copy age (s = 0); a random synchronizer delay moves the
        # refresh, so the two ages differ by up to s = A_c. The N steps take E edges
        # with i_s2 - i_d1 - 1 - s <= E <= i_d2 - i_s1 + 1 + s, a bracket of width
        # u1 + u2 + 2 + 2s. With that width below N, N x 4096 inside the bracket excludes
        # N x 4095 and N x 4097.
        due = PRESC_RUN * per
        i_mark = st_2["i_d"]
        await ClockCycles(dut.clk_wdt_i, due - PRESC_EARLY - (self._widx() - i_mark))
        st_3 = await self._wk_step(
            lo(1 + PRESC_RUN), lo(2 + PRESC_RUN), i_mark, due, "CHK-WKUP-PRESC-MAX", "run"
        )
        spread = self.copy_age if self.cdc_extra else 0
        e_lo = st_3["i_s"] - st_2["i_d"] - 1 - spread
        e_hi = st_3["i_d"] - st_2["i_s"] + 1 + spread
        u1 = st_2["i_d"] - st_2["i_s"]
        u2 = st_3["i_d"] - st_3["i_s"]
        width = e_hi - e_lo
        line = (
            f"seed={seed} prescaler={PRESC_MAX} N={PRESC_RUN} preload=0x{pre:x} "
            f"steps=0x{lo(2):x}->0x{lo(2 + PRESC_RUN):x} expected={due} "
            f"edges_bracket=[{e_lo},{e_hi}] width={width} u_first={u1} u_last={u2} copy_age_spread={spread} "
            f"mid_error={(e_lo + e_hi) / 2 - due:+.1f} bound={PRESC_RUN / 2}"
        )
        if width >= PRESC_RUN:
            raise AssertionError(
                f"CTRL-MISSING CHK-WKUP-PRESC-MAX: bracket width not below N: {line}"
            )
        if not (e_lo <= due <= e_hi):
            raise AssertionError(f"CHK-WKUP-PRESC-MAX FAIL: {line}")
        self.logger.info("CHK-WKUP-PRESC-MAX PASS: %s", line)

        hi_run = await self._rd(WKUP_COUNT_HI)
        st_above = await self._rd(INTR_STATE)
        cause_above = await self._rd(WKUP_CAUSE)
        line = (
            f"seed={seed} thold_hi_read=0x{thold_hi_rd:x} expected=0x1 "
            f"count_lo_below_read=0x{st_2['v']:x} expected=0x{lo(2):x} "
            f"status_below={int(bool(st_below & WKUP_BIT))} "
            f"cause_below={cause_below & CAUSE_FIELD} "
            f"count_lo_after_run_read=0x{st_3['v']:x} expected=0x{lo(2 + PRESC_RUN):x} "
            f"count_hi_after_run=0x{hi_run:x} expected=0x1 "
            f"status_after_run={int(bool(st_above & WKUP_BIT))} "
            f"cause_after_run={cause_above & CAUSE_FIELD}"
        )
        clauses = (
            ("count_hi", hi_run == 1),
            ("status_below", not (st_below & WKUP_BIT)),
            ("cause_below", not (cause_below & CAUSE_FIELD)),
            ("status_after", bool(st_above & WKUP_BIT)),
            ("cause_after", bool(cause_above & CAUSE_FIELD)),
        )
        failed = [name for name, held in clauses if not held]
        if failed:
            raise AssertionError(f"{cross} FAIL: {line} failed={','.join(failed)}")
        self.logger.info("%s PASS: %s", cross, line)

        await self._wkup_stop()
        await self._wr(WKUP_CAUSE, 0)
        await self._poll_eq("WKUP_CAUSE", WKUP_CAUSE, 0, CAUSE_FIELD, "CHK-WKUP-THOLD-ZERO")

    async def _leg_carry(self) -> None:
        """CHK-WKUP-CARRY-READ, control CTRL-WKUP-CARRY, at prescaler 0.

        With prescaler 0 the count rises by one per clk_wdt_i period after the
        enable write lands. A read returns a copy of the count taken at or
        before the read, which may lag the live count by up to A_c counts. So the
        count of a read is within
        [pre + E(read-back, issue) - 1 - A_c, pre + E(enable write, completion)].
        The upper bounds take no allowance: a lagging copy is never above the
        live count.
        """
        dut = cocotb.top
        seed = self.tcfg.seed
        chk = "CHK-WKUP-CARRY-READ"
        age = self.copy_age
        pre = (1 << 32) | ((1 << 32) - CARRY_MARGIN)
        await self._wr(WKUP_CTRL, 0)
        await self._poll_eq("WKUP_CTRL", WKUP_CTRL, 0, WKUP_CTRL_FIELDS, chk)
        for name, val in (
            ("WKUP_THOLD_HI", M32),
            ("WKUP_THOLD_LO", M32),
            ("WKUP_COUNT_LO", pre & M32),
            ("WKUP_COUNT_HI", pre >> 32),
        ):
            await self._wr(AON[name][0], val)
            await self._poll_eq(name, AON[name][0], val, AON[name][1], chk)
        t_en = self._now()
        await self._wr(WKUP_CTRL, WKUP_EN)
        await self._poll_eq("WKUP_CTRL", WKUP_CTRL, WKUP_EN, WKUP_CTRL_FIELDS, chk)
        t_rb = self._now()

        # programmers_guide.md:33-45, with a wait between the HI and LO reads that
        # puts the LO carry between them.
        hi1, _s, d_h = await self._timed_rd(WKUP_COUNT_HI)
        e_h = self._edges("clk_wdt_i", t_en, d_h)
        # The LO read waits A_c periods more, so even a copy that lags by A_c already
        # holds the carried count.
        await ClockCycles(dut.clk_wdt_i, CARRY_MARGIN + 1 + age)
        lo, s_l, d_l = await self._timed_rd(WKUP_COUNT_LO)
        hi2 = await self._rd(WKUP_COUNT_HI)
        lo2, s_l2, d_l2 = lo, s_l, d_l
        if hi1 != hi2:
            lo2, s_l2, d_l2 = await self._timed_rd(WKUP_COUNT_LO)
        result = (hi2 << 32) | lo2
        naive = (hi1 << 32) | lo
        e_l_lo = self._edges("clk_wdt_i", t_rb, s_l)
        if e_h >= CARRY_MARGIN or e_l_lo - 1 - age < CARRY_MARGIN:
            raise AssertionError(
                f"CTRL-MISSING {chk}: seed={seed} HI read done E={e_h} (need < {CARRY_MARGIN}) "
                f"LO read issued E={e_l_lo} after the read-back (need > {CARRY_MARGIN} + A_c {age})"
            )
        self.logger.info(
            "CTRL-WKUP-CARRY: seed=%d hi_read_E=%d lo_read_E=%d carry_between=1",
            seed,
            e_h,
            e_l_lo,
        )
        lo_min = e_l_lo - 1 - age - CARRY_MARGIN
        lo_max = self._edges("clk_wdt_i", t_en, d_l) - CARRY_MARGIN
        r_min = pre + self._edges("clk_wdt_i", t_rb, s_l2) - 1 - age
        r_max = pre + self._edges("clk_wdt_i", t_en, d_l2)
        line = (
            f"seed={seed} preload=0x{pre:x} hi=0x{hi1:x} lo=0x{lo:x} lo_bounds=[{lo_min},"
            f"{lo_max}] naive=0x{naive:x} hi2=0x{hi2:x} lo2=0x{lo2:x} result=0x{result:x} "
            f"result_bounds=[0x{r_min:x},0x{r_max:x}] allow={age} "
            f"lag_lo={e_l_lo - 1 - CARRY_MARGIN - lo}"
        )
        clauses = (
            ("hi1", hi1 == 1),
            ("lo_bounds", lo_min <= lo <= lo_max),
            ("naive", naive < (2 << 32)),
            ("hi2", hi2 == 2),
            ("result_bounds", r_min <= result <= r_max),
            ("naive_lt_result", naive < result),
        )
        failed = [name for name, held in clauses if not held]
        if failed:
            raise AssertionError(f"{chk} FAIL: {line} failed={','.join(failed)}")
        self.logger.info("%s PASS: %s", chk, line)
        await self._wkup_stop()

    # -- leaf -------------------------------------------------------------------

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("INFO-SEED seed=%d", seed)
        vcs = "vcs" in cocotb.SIM_NAME.lower()
        # The dbg_rstb_i cell of CHK-REGWEN-HOLD runs on VCS on the full-CPU build only,
        # selected from the build the leaf runs on (the stub CPU has no load on the pin).
        full_cpu = self.full_cpu_build()
        self.dbg_cell = vcs and full_cpu
        self.n_dbg = 0
        self.n_bite_clear = 0
        self.read_set_fails: list[str] = []
        # The full-CPU testlist entry passes +sep_require_full_cpu: there the dbg_rstb_i
        # cell is required, so a build or simulator without it fails the leaf.
        if "sep_require_full_cpu" in cocotb.plusargs and not self.dbg_cell:
            msg = (
                "CTRL-FULL-CPU FAIL: +sep_require_full_cpu needs the VCS full-CPU build for the "
                f"dbg_rstb_i cell (full_cpu={int(full_cpu)} vcs={int(vcs)})"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "INFO-DBG-EVENT: build=%s tool=%s dbg_rstb_i_cell=%s reason=%s",
            "full_cpu" if full_cpu else "cpu_stub",
            "vcs" if vcs else "verilator",
            "run" if self.dbg_cell else "skipped",
            "VCS full-CPU build"
            if self.dbg_cell
            else ("no dbg_rstb_i load on this build" if not full_cpu else "VCS only"),
        )
        self.sys_ps = int(round(self.cfg.sys_clk_period_ns * 1000))
        self.tcfg = cfg = _Cfg(seed, self.sys_ps, dbg_cell=self.dbg_cell)
        # A_c: the oldest count copy, in clk_wdt_i periods. Each copy waits for the
        # acknowledge of the one before it, so a delayed synchronizer adds a period.
        # A count read that follows a set status keeps A as its early bound: the event is
        # registered on the edge that takes the count from its compare value to the next
        # one, so the live count is already threshold + 1, and a copy A + 1 periods old
        # still reads threshold - A.
        self.cdc_extra = cdc_extra_cycles()
        self.copy_age = COUNT_ALLOW + self.cdc_extra
        self.logger.info(
            "ENV count_allow=%d cdc_extra=%d copy_age=%d (clk_wdt_i periods)",
            COUNT_ALLOW,
            self.cdc_extra,
            self.copy_age,
        )
        self.logger.info(
            "INFO-DRAW clocks ratios=%s ref_phase_ps=%s wdt_phase_ps=%d P_w=%d",
            cfg.ratios,
            cfg.ref_phase_ps,
            cfg.wdt_phase_ps,
            P_W,
        )
        self.logger.info(
            "INFO-DRAW leg_r walk_targets=%s W_lo=0x%016x W_hi=0x%016x W_c48=0x%016x reload_order=%s "
            "W_lc=0x%016x",
            cfg.walk_targets,
            cfg.w_lo,
            cfg.w_hi,
            cfg.w_c48,
            cfg.reload_order,
            cfg.w_lc,
        )
        self.logger.info(
            "INFO-DRAW leg_r spaced d=%s pairs=%s",
            cfg.spaced_d,
            [f"0x{a:016x},0x{b:016x}" for a, b in cfg.spaced],
        )
        self.logger.info(
            "INFO-DRAW leg_t b=%d d=%d b2=%d bm=0x%x dm=0x%x rearm_gap=%d intrtest_order=%s",
            cfg.b,
            cfg.d,
            cfg.b2,
            cfg.bm,
            cfg.dm,
            cfg.rearm_gap,
            [hex(m) for m in cfg.intrtest_order],
        )
        self.logger.info(
            "INFO-DRAW leg_w presc_order=%s p_m=%d p_m_order=%s Ts=%d g=%d r=%d",
            cfg.presc,
            cfg.p_m,
            cfg.p_m_order,
            cfg.ts,
            cfg.g,
            cfg.r,
        )
        self.logger.info(
            "INFO-DRAW leg_s walk_order=%s walk_one=%s coh_bark=0x%x coh_bite=0x%x read_gaps=%s",
            cfg.walk_order,
            {k: hex(v) for k, v in cfg.walk_one.items()},
            cfg.coh_bark,
            cfg.coh_bite,
            cfg.read_gaps,
        )
        self.logger.info(
            "INFO-DRAW leg_l Xb=0x%x Xd=0x%x Xh=0x%x Xl=0x%x locked=0x%x,0x%x events=%s repeat=%d "
            "cold_bark=0x%x",
            cfg.xb,
            cfg.xd,
            cfg.xh,
            cfg.xl,
            cfg.locked_b,
            cfg.locked_d,
            cfg.events,
            cfg.repeat,
            cfg.cold_bark,
        )
        self.logger.info(
            "INFO-DRAW leg_p_k scope_flips=0x%x,0x%x,0x%x,%s pb=%d pet_at=%d below_c=%d "
            "below_off=%d bite_off=%d restart_gap=%d",
            cfg.scope_ctrl_flip,
            cfg.scope_count_flip,
            cfg.scope_presc_flip,
            [hex(v) for v in cfg.scope_wk_flip],
            cfg.pb,
            cfg.pet_at,
            cfg.below_c,
            cfg.below_off,
            cfg.bite_off,
            cfg.restart_gap,
        )
        self.logger.info(
            "INFO-DRAW leg_h bark=%d bite=%d clkstop_past=%d", cfg.hb, cfg.hd, CLKSTOP_PAST
        )
        self.logger.info(
            "INFO-TIMER-ENV: a=%d A=%d P_w=%d rate_wait_ref=%d poll_reads=%d "
            "reload_land=%d ref_settle=%d wdt_wait=%d reset_bound=%d ovrd_cycles=%d "
            "pulse_cycles=%d bite_fall_wdt=%d bite_stay_clks=%d dbg_event=%s",
            EDGE_ALLOW,
            COUNT_ALLOW,
            P_W,
            RATE_WAIT_REF,
            POLL_READS,
            RELOAD_LAND,
            REF_SETTLE,
            WDT_WAIT,
            RESET_BOUND,
            OVRD_CYCLES,
            PULSE_CYCLES,
            BITE_FALL_WDT,
            BITE_STAY_CLKS,
            "run" if self.dbg_cell else "skipped (VCS full-CPU build only)",
        )

        k0 = cfg.ratios[0]
        self.cfg.ref_clk_period_ns = k0 * self.cfg.sys_clk_period_ns
        self.cfg.wdt_clk_period_ns = P_W * self.cfg.sys_clk_period_ns
        self.clock_phases_ps = {
            "clk_ref_i": cfg.ref_phase_ps[0],
            "clk_wdt_i": cfg.wdt_phase_ps,
        }
        self.pins = SepPinEdgeCounter(("clk_i", "clk_ref_i", "clk_wdt_i"), keep=1 << 16).start()
        self.rst_timer = SepEdgeTimer(cocotb.top.rst_ni, name="rst_ni").start()
        await self.bring_up_no_cpu()
        await self._wait_high(cocotb.top.dbg_sep_reset_n_o, "dbg_sep_reset_n_o")
        self.wdt = SepWdtAon(self)
        self.swrst = SepSwReset(self)
        self.bite_hold = {"spans": [], "open": None, "fault": None}
        self.bite_hold_task = cocotb.start_soon(self._bite_hold_watch())
        self.nospur_req = SepBitWatch(
            cocotb.top.wdt_timer_rst_req_o, name="wdt_rst_req_nospur"
        ).start()
        self.nospur_alert = SepBitWatch(
            cocotb.top.wdt_alert_probe_o, name="wdt_alert_nospur"
        ).start()
        self.nospur_win = {}

        self._tc = 0
        self._gate(True)
        try:
            for name, leg in (
                ("R", self._leg_r),
                ("T", self._leg_t),
                ("H", self._leg_h),
                ("W", self._leg_w),
                ("S", self._leg_s),
                ("L", self._leg_l),
                ("P", self._leg_p),
                ("K", self._leg_k),
                ("C", self._leg_carry),
            ):
                m0 = (self.nospur_req.mark(), self.nospur_alert.mark())
                await leg()
                self.nospur_win[name] = (m0, (self.nospur_req.mark(), self.nospur_alert.mark()))
            await self._grade_no_spurious()
            self._grade_bite_hold()
            if self.read_set_fails:
                raise AssertionError("; ".join(self.read_set_fails))
        except BaseException as exc:
            # A failing leaf drops every held cell of its owner.
            await RisingEdge(cocotb.top.clk_i)
            self._tc_write(self._tc | TIMER_CONTRACT_PASS_DROP)
            self._gate(False)
            recorded = "; ".join(self.read_set_fails)
            if isinstance(exc, Exception) and recorded not in str(exc):
                raise AssertionError(f"{str(exc) or repr(exc)}; recorded: {recorded}") from exc
            raise
        await self._tc_release()
        self._gate(False)
        self.result_pass(TEST, seed, len(self.required_evidence))
