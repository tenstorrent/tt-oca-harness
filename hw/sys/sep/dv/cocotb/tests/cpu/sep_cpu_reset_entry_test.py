# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The CPU reset entry: default vector, reset-vector TDR redirect and persistence, TAP reset scope.

The test stages three code images by backdoor and drives the reset, run-request
and core TAP pins. The boot ROM holds code at 0x1004_0000 that stores marker
``M_ROM`` to the outbound mailbox; the SRAM holds code at the drawn vectors
``A1`` and ``A2`` that stores ``M1`` and ``M2``. Each sequence then jumps to one
common retention routine in the SRAM. The routine stores the entry values of
the first word of both scratch banks, ``WKUP_THOLD_LO`` and ``SEP_SW_DEBUG``,
writes a unique non-zero value to each, and then loops: it reads the four back,
compares them with the written values and stores a pass count (or a fail
record with the mismatch mask). The marker and routine words are read on the
PR-OUT tap (outbound write address and data). One sampler reads the CPU trace
port, the ``rom_req`` and ``ifu_req`` taps and the ``sep_cpu_reset_n`` and
``sep_reset_n`` taps on every ``clk_i`` rising edge from the power-on reset to the
end of the last graded step, and again over the run-request 0 leg.

In every vector check below, the first ``ifu_req`` read request after the
``sep_cpu_reset_n`` rise covers the expected vector (its address range
[addr, addr + (len + 1) * 2**size) holds it); the first retired PC and the
marker then confirm that the code at that vector ran. A test-side sampler and
each fabric tap count ``clk_i`` edges together, and a tap whose count falls
behind fails the leaf before its record is read.

Checks:
  CHK-RSTVEC-DEFAULT : after each cold reset with run request 1 and the TDR at
                       its default at the release, the first retired PC is
                       0x1004_0000 and the marker is ``M_ROM`` (rom.adoc Boot
                       ROM; cpu.adoc Reset Vector). In the first cold reset the
                       TDR holds ``A1`` before the ``jtag_trst_ni`` fall, so a
                       TRST that does not reset the TDR starts at ``A1``.
                       Positive probes in the same line: first cold reset,
                       ``jtag_trst_n_i`` reads 0 on a sample and no
                       ``jtag_tck_i`` rise has ``jtag_tms_i`` 1; second and
                       third, ``jtag_trst_n_i`` reads 1 and ``jtag_tck_i`` has
                       no rise on every sample; each,
                       ``dbg_disable_stap_sep_o`` reads 0 on the sample of the
                       ``sep_cpu_reset_n`` rise.
  CTRL-POWERON-TDR   : (control) in the first cold reset, before the
                       ``jtag_trst_ni`` fall, a scan of the TDR captures the
                       ``A1`` shifted in before it, so the TAP is out of its
                       hold and the TDR is not at its default. CTRL-MISSING
                       fails the leaf.
  CTRL-DBG-OPEN      : (control) after the third cold reset
                       ``dbg_disable_stap_sep_o`` reads 0: the sensed life-cycle
                       state permits SEP core debug, and the CPU uses the TDR
                       value only then (cpu.adoc Reset Vector). A leaf whose
                       fuse image keeps SEP core debug disabled raises here.
  CTRL-SENSE-DONE    : (control) ``sep_fuse_sense_done_o`` reads 1 after the
                       first boot, else CTRL-MISSING fails the leaf. The line
                       CTRL-COLD-SENSE gives the samples of the second cold reset
                       with it at 0, which CHK-TRST-SCOPE requires.
  CHK-RSTVEC         : after the TDR (IR 0x18) is shifted with ``A1`` and then
                       ``A2`` while the CPU is in reset, the first retired PC is
                       that vector and the marker is the one planted there.
                       Probe in the same line, here and in every check below
                       that grades a start at or away from a programmed vector
                       (CHK-RSTVEC-PERSIST, -PERSIST-DBG, CHK-RSTVEC-COLD-CLEAR and
                       CHK-RSTVEC-TAPRST): ``dbg_disable_stap_sep_o`` reads 0 on
                       the sample of the ``sep_cpu_reset_n`` rise, so the CPU
                       takes its vector from the TDR in that reset.
                       ``A2`` arrives in a 64-bit scan whose low word is
                       ~``A2``. The TDR is 32 bits long (cpu.adoc:322), so the
                       last 32 TDO bits of that scan equal its first 32 TDI
                       bits (``tail_eq_head=1`` in the rewrite line). The TDO
                       samples are also logged as INFO-RSTVEC-SHIFT.
  CHK-RSTVEC-PERSIST : after a ``wdt_rst_ni`` CPU reset the first retired PC is
                       ``A1`` again.
  CHK-RSTVEC-PERSIST-DBG : after a ``dbg_rstb_i`` pulse of the drawn width and
                       then a ``wdt_rst_ni`` CPU reset, the first fetch covers
                       ``A1``, the first retired PC is ``A1`` and the marker is
                       ``M1`` (cpu.adoc Reset Vector: a CPU reset does not change
                       the TDR; TRST, Test-Logic-Reset, a SEP cold reset and a
                       disabled SEP core debug level reset it;
                       reset_controller.adoc: ``dbg_rstb_i`` resets the debug
                       module, ``jtag_trst_ni`` the TAP). Positive probes in the same line: the
                       ``dbg_rstb_i`` pin reads 0 for the drawn width, the
                       ``sep_cpu_reset_n`` tap falls, ``jtag_trst_ni`` reads
                       1 on every sample of the leg, and the pulse reaches the
                       debug module: ``dmcontrol.dmactive``, written 1 over the
                       DMI before the pulse, reads 1 before the pulse and 0
                       after it, and a write of 1 then reads back as 1, which
                       shows that the debug path is alive after the pulse
                       (RISC-V External Debug Support 0.13.2,
                       ``dmcontrol`` 0x10: ``dmactive`` resets to 0; the EL2
                       PRM cited at cpu.adoc:23, Debug Support, names that
                       specification as the one the core conforms to). The other
                       ``dmcontrol`` bits are logged, not graded.
  CHK-RSTVEC-COLD-CLEAR: after an ``rst_ni`` cold reset with ``A1`` in the TDR
                       (SRAM images written again on the falling ``clk_i``
                       edge after the SRAM reset zeroing that follows the cold
                       reset) the first fetch covers 0x1004_0000, the first
                       retired PC is 0x1004_0000 and the marker is ``M_ROM``
                       (cpu.adoc Reset Vector: a SEP cold reset resets the TAP
                       and the TDR).
                       Positive probes: the reset is a cold epoch, the
                       ``sep_cpu_reset_n`` tap falls, ``jtag_trst_ni`` reads 1
                       on every sample of the leg and
                       ``sep_fuse_sense_done_o`` falls and reads 1 again. The
                       leg then gives five TMS-high TCK cycles and writes
                       ``A1`` under a CPU reset (CTRL-TDR-REARM: the start is
                       at ``A1`` with marker ``M1``), as the Programmer's Guide
                       redirect procedure states after a cold reset. This leg
                       and the CHK-RSTVEC-PERSIST-DBG leg run in a drawn order
                       after CHK-RSTVEC-PERSIST.
  CHK-RSTVEC-TAPRST  : after a TAP reset (``jtag_trst_ni`` or Test-Logic-Reset)
                       and a CPU reset the first retired PC is 0x1004_0000 and
                       the marker is ``M_ROM``, with the TDR at its default or
                       holding ``A2`` before the TAP reset. Positive probe in
                       the same line: the pins show the TAP reset (TRST: the
                       ``jtag_trst_n_i`` pin reads 0 on a sample and no
                       ``jtag_tck_i`` rise has ``jtag_tms_i`` 1; TLR: five or
                       more ``jtag_tck_i`` rises with ``jtag_tms_i`` 1 and
                       ``jtag_trst_n_i`` never 0). Control CTRL-TDR-ARM: before
                       the last TAP reset a CPU reset starts at ``A2`` with marker
                       ``M2``, so the TDR holds ``A2``; else the leaf fails.
  CHK-TRST-SCOPE     : during each TAP reset the ``sep_reset_n`` and
                       ``sep_cpu_reset_n`` taps stay high, the routine reports
                       two more passes with all four compares true and
                       ``scratch_cold_probe_o`` word 0 does not change, and
                       ``sep_fuse_sense_done_o`` stays high on every sample.
                       The pins show the TAP reset, as in CHK-RSTVEC-TAPRST.
                       Control: the CPU reset that follows clears the warm
                       scratch word, keeps the cold one and moves the
                       ``sep_cpu_reset_n`` tap, and the second cold reset drops
                       ``sep_fuse_sense_done_o``.
  CHK-NDMRESET-RESTART: in two places, with the TDR at ``A2`` (after
                       CTRL-TDR-ARM) and with the TDR at its default (after the
                       last scope leg), at a quiet point, ``dmcontrol`` is
                       written ``dmactive`` | ``ndmreset`` and then ``dmactive``
                       only. No instruction retires in the hold
                       window: from the completion of the first write to the
                       clk_i sample in which ``dmi_req_probe_o`` shows the DTM
                       write strobe of the second to ``dmcontrol`` (the
                       debug module takes ``ndmreset`` = 0 on the next edge),
                       so the window covers the ``dmcontrol`` read and the
                       whole second write. After that strobe the first PR-IFU
                       read request covers the vector that the TDR holds, the
                       first retired PC is that vector and the marker is ``M2``
                       for ``A2``, ``M_ROM`` for the default 0x1004_0000 (EL2 PRM
                       cited at cpu.adoc:23, Debug Support,
                       ``dmcontrol.ndmreset``: "Signal resets hart, but not DM";
                       cpu.adoc:367-369: ``ndmreset`` resets the core complex
                       only, and the TAP is not in the list; cpu.adoc:265-266:
                       TRST, Test-Logic-Reset, a SEP cold reset and a disabled
                       SEP core debug level reset the TDR). Each line names the
                       place (``tdr=programmed`` or ``tdr=default``), and the leaf
                       fails when one of the two places did not run. Control
                       CTRL-NDMRESET-DBG-OPEN at ``A2``: ``dbg_disable_stap_sep_o``
                       reads 0 before the first write and after the restart, the
                       condition under which the CPU uses the TDR
                       (cpu.adoc:261-263). Positive probes in the same line:
                       instructions retire in the window before the first write, the hold
                       window has samples, and the strobe of the second write
                       is seen (``clear_wr_seen=1``). ``ndmreset`` does not
                       move the ``sep_cpu_reset_n`` tap, so the restart is
                       anchored on that strobe. The wait for the restart
                       is bounded by W_obs clk_i cycles after the last DMI
                       access of the leg; a missing restart is a FAIL line of
                       this record, not a raise.
  CHK-NDMRESET-DM    : ``dmcontrol.dmactive`` reads 1 after the ``ndmreset``
                       write and after its clear (EL2 PRM ``dmcontrol.ndmreset``:
                       "but not DM"; RISC-V External Debug Support 0.13.2
                       ``dmcontrol.ndmreset``: "except for the DM"). Reach line
                       CTRL-NDMRESET-SET: the ``ndmreset`` bit reads 1 after
                       the first write and 0 after the second.
  CHK-NDMRESET-SCOPE : after the ``ndmreset`` restart, the restarted routine
                       reads each of the four registers it arms (scratch cold
                       and warm word 0, ``WKUP_THOLD_LO``, ``SEP_SW_DEBUG``)
                       at the value it wrote before the pulse. ``ndmreset``
                       resets the core complex only; the system and scratch
                       registers and the watchdog keep their state
                       (cpu.adoc:367-374). ``sep_reset_n`` reads a known 1 on
                       every ``clk_i`` cycle from the start of the ``ndmreset``
                       write to the first retirement of the restart: a debugger
                       ``ndmreset`` does not assert it (clk_rst.adoc:58). The
                       window must have samples. In the hold window of
                       CHK-NDMRESET-RESTART the ``sep_cpu_reset_n`` tap reads a
                       known 1 on every cycle too: it is ``sep_reset_n`` ANDed
                       with ``wdt_rst_ni`` (reset_controller.adoc:53-55), and
                       ``wdt_rst_ni`` stays 1. Control CTRL-NDMRESET-SCOPE-ARMED:
                       the last routine pass before the pulse compared all
                       four true, and each written value differs from the RDL
                       reset value of its register.
  CHK-NO-EARLY-RETIRE: no trace beat while the ``sep_cpu_reset_n`` tap is low,
                       in every cold reset and every CPU reset of the leaf.
                       The ``ndmreset`` hold is not a reset of this record; it
                       is graded in CHK-NDMRESET-RESTART.
  CHK-NO-EARLY-FETCH : no ``rom_req`` or ``ifu_req`` request while the
                       ``sep_cpu_reset_n`` tap is low, in the same resets.
                       Control: every reset with run request 1 shows an
                       ``ifu_req`` request after the tap rise, and one reset a
                       ``rom_req``. The run-request 0 reset is exempt from this
                       control only; its halted core has no fetch to show.
  CTRL-RUNREQ         : (control) the first retirement falls inside the
                       observation window after the tap rise, for the drawn
                       ``ext_boot_seq_done_i`` delay ``d`` after the power-on
                       TAP reset and for the zero delay.
  CTRL-TAPRST-IR      : (control) in step 7, the data register scan under IR
                       0x18 before the Test-Logic-Reset captures the TDR
                       content 0x1004_0000, so 0x18 is selected as the reset
                       starts.
  CTRL-TAPRST-SCAN    : (control) the ``A1`` shift after the Test-Logic-Reset
                       shows at least 32 ``jtag_tck_i`` rises while
                       ``wdt_rst_ni`` is low, and its capture is not the ROM
                       base that a scan of the TDR returns.
  CHK-WDT-STORE-RESP : every write to a WDT register pair (``WKUP_THOLD_HI/LO``,
                       ``WKUP_COUNT_HI/LO``, ``WDOG_BARK/BITE_THOLD``) reaches the
                       port and the written value reads back: (a) one
                       full-strobe 64-bit write per pair from the debug-module
                       system bus, (b) a CPU 32-bit store to the even word,
                       (c) a CPU 32-bit store to the odd word; (b) and (c)
                       reach the port as 4-byte writes (``mrac`` as the
                       firmware start-up sets it). One line per
                       access (watchdog.adoc Bus Interface: the 64-bit port is
                       narrowed to the 32-bit ``aon_timer`` register block).
                       The (a) read-back is two 32-bit system-bus reads, one
                       per word of the pair, graded on the bus: each an AR of
                       size 4 to its word after the write's B, and an R beat
                       whose lanes of that word carry the written word. A
                       64-bit access to a WDT register pair is two 32-bit
                       accesses, low word first, and is not atomic: the port
                       narrowing marks each single-beat access modifiable
                       (watchdog.adoc:19). CHK-WDT-SB64-READ grades the 64-bit
                       reads.
                       ``sberror`` of the write and of each read must be 0,
                       since only addresses outside the 64-byte register window
                       answer SLVERR (``hw/sys/sep/doc/watchdog.adoc:19``). For
                       the same reason BRESP of every write and RRESP of every
                       32-bit read is OKAY, the AXI response of a normal access
                       that succeeds (AMBA AXI IHI 0022 Issue E A3.4.4), and no
                       store of (b) and (c) raises a bus-error NMI.
                       Graded only in the ``_wdt_store`` entries.
  CHK-WDT-SB64-READ  : after those reads, one 64-bit system-bus read of the
                       ``WKUP_THOLD`` pair and one of the ``WKUP_COUNT`` pair,
                       counters disabled: the R beat and ``sbdata1:sbdata0``
                       carry the high word in bits 31:0 and the low word in
                       bits 63:32 (``watchdog.adoc:19``), as (a) wrote them,
                       RRESP is OKAY, the AXI response of a normal access that
                       succeeds (AMBA AXI IHI 0022 Issue E A3.4.4; the port is a
                       64-bit AXI slave, ``watchdog.adoc:19``), and ``sberror``
                       is 0. The two words of a pair
                       differ, and so do the two pairs, so swapped halves or a
                       stale ``sbdata`` fail. Graded only in the ``_wdt_store``
                       entries; every entry logs INFO-WDT-SB64-READ.
  CHK-STORE-NO-ERR-NMI: the mailbox holds no NMI record of the staged NMI
                       handler. Every store of the staged code goes to a mapped
                       address that answers OKAY (AMBA AXI IHI 0022 Issue E
                       A3.4.4), and the CPU raises the bus-error NMI for an
                       error response (cpu.adoc:74-75). Graded in every entry.
  CTRL-NMI-VEC-ARMED : (control of CHK-STORE-NO-ERR-NMI) in every start of the
                       staged code, the routine reads ``SEP_NMI_VEC`` back after
                       its write and before the first store to an armed register,
                       and the value is the handler address. So the NMI of an
                       error response enters the handler that stores the record.
                       A start with no read-back or with another value fails the
                       leaf (CTRL-MISSING). Checked in every entry.
  CHK-IFU-AXCACHE    : every AR handshake on the PR-IFU tap (the IFU port of
                       the core, ``arvalid`` and ``arready`` high) that the
                       sampler sees carries ARCACHE ``0b1111``: instruction fetches
                       carry ``0b1111`` (cpu.adoc:125). Control: at least one
                       handshake per reset epoch, except the run-request 0
                       epoch, whose halted core has no fetch to show.
  CHK-DBG-AXBURST, CHK-DBG-AXLOCK, CHK-DBG-AXQOS, CHK-DBG-AXCACHE:
                       every AW and AR that the debug-module system bus issues
                       in the (a) accesses carries the side-band value that the
                       EL2 PRM port table (cpu.adoc:23, core complex signals,
                       ``sb_axi_aw*`` and ``sb_axi_ar*``) states as hardwired:
                       AxBURST 0b01, AxLOCK 0, AxQOS 0b0000, AWCACHE 0b1111 and
                       ARCACHE 0b0000. Read on the PR-DBG-IN-ATTR tap (the
                       debug master before the fabric): one line per beat and a
                       summary per field and channel; an AW count other than
                       one per pair, or an AR count other than two per pair
                       plus the two 64-bit reads, fails.
  CHK-TDOEN-SHIFT    : ``jtag_tdoEn_o`` reads 1 at every TDO sample that the
                       JTAG driver takes in Shift-DR and in Shift-IR, over every
                       scan of the leaf. port_table.adoc:32-33 routes
                       ``jtag_tdo_o`` and its enable to the JTAG pads through
                       the DTP STAP, which conforms to IEEE 1149.1-2013
                       (jtag_intf_unit/doc/index.adoc:26): TDO is active only
                       in Shift-DR and Shift-IR. The sample is the driver's TDO
                       read (TCK low phase, ReadOnly). Both sample counts must
                       be non-zero.
  CHK-TDOEN-IDLE     : ``jtag_tdoEn_o`` reads 0 at every such sample in the
                       ten other TAP states that its scans pass (same source: TDO
                       is active only in Shift-DR and Shift-IR). One X or Z fails
                       too. Each of the ten states must have a sample; no
                       scan of the leaf enters Pause-DR, Pause-IR, Exit2-DR
                       or Exit2-IR.
  CHK-MEMIF-WDT-RST  : on every ``clk_i`` cycle of each ``wdt_rst_ni`` CPU
                       reset, the reset inputs of the SRAM and boot ROM memory
                       interfaces read 1: they are on ``sep_reset_no``
                       (reset_controller.adoc ``sep_reset_no``), and
                       ``wdt_rst_ni`` resets the SEP CPU and the SEP watchdog
                       only (port_table.adoc ``wdt_rst_ni``). ``sep_reset_n``
                       itself reads a known 1 on every cycle from the
                       ``wdt_rst_ni`` fall to the ``sep_cpu_reset_n`` rise: a
                       watchdog reset does not assert it (clk_rst.adoc:58).
                       Control: all three read 0 on at least one cycle of a
                       cold reset.
  CHK-RUNREQ0-HALT   : after every other leg, one more cold reset with
                       ``mpc_reset_run_req`` 0: the ``sep_cpu_reset_n`` tap
                       rises and no instruction retires within W_obs of the
                       rise (EL2 PRM, Multi-Core Debug Control and Status
                       Signals: 0 starts the core in Debug Mode halted).
                       Control: CTRL-RUNREQ shows a retirement inside W_obs
                       with run request 1.
  INFO-RUNREQ0-FETCH  : logged, not graded: the ``ifu_req`` cycles within W_obs
                       of the tap rise in that reset.

Every CPU reset is applied at a quiet point: after a pass-count store of the
routine has its write response, while the core runs the routine spin loop in
the SRAM. No load or store is then in flight, and an in-flight instruction
fetch goes to the SRAM, not to ``rom_req``. The SRAM images are written again
on the falling ``clk_i`` edge after the SRAM reset zeroing that follows each
cold reset, because the SRAM content across a cold reset is not stated.

The expected vectors come from the specification (0x1004_0000) and the drawn
``A1``/``A2``; the markers and written values come from the staged images. No
expected value is read from the DUT.

The core TAP pins are bench-owned for the whole leaf. The TAP is held in
reset while ``dbg_disable_o.stap_sep`` is 1, and the hold releases on the
second ``jtag_tck_i`` rise after the level falls. In the first cold reset the
leaf keeps ``ext_boot_seq_done_i`` low, so the CPU stays in reset while fuse
sense runs, waits for ``dbg_disable_stap_sep_o`` to read 0 (a bounded wait that
fails the leaf), gives two TMS-high TCK rises, which clock the TAP in reset and
release the hold. The main entries then shift ``A1`` into the TDR and scan it back
(CTRL-POWERON-TDR). ``jtag_trst_ni`` then goes from 1 to 0: the power-on TAP
reset. ``ext_boot_seq_done_i`` rises ``d``
``clk_i`` cycles after the TRST fall, so ``d`` is the delay from the TAP reset
to the last term of the CPU reset release. TRST stays low through the first
cold reset and rises after it with TCK, TMS and TDI idle, so the second and
third cold resets run with no ``jtag_trst_ni`` pulse and no TCK edge
(CHK-RSTVEC-DEFAULT grades both pins), and grade the start with the TDR at its
default. CHK-RSTVEC-COLD-CLEAR grades that a cold
reset resets a programmed TDR (cpu.adoc Reset Vector: a SEP cold reset resets the
TAP and the TDR). Every scan is driven
through ``env/sep_jtag_dmi`` on the shared ``OcahJtagMasterDriver``, with a TCK
period of the drawn number of ``clk_i`` periods.

The routine programs ``SEP_NMI_VEC`` with a handler in the SRAM and stores the
value it reads back to the mailbox before it arms the registers
(CTRL-NMI-VEC-ARMED). A store that ends in a bus error raises an NMI on VeeR EL2; the
handler stores ``mcause`` and ``mdseac`` to the mailbox, unlocks ``mdseac`` and
returns. The stores of this leaf get OKAY, so a record of the handler fails the
leaf (CHK-STORE-NO-ERR-NMI). ``sep_reset_wdt_sanity_test`` grades the NMI and
the ``mcause`` of a store that does get an error response (CHK-STORE-ERR-NMI).
The retention compares decide whether a register holds its value.

The ``ndmreset`` leg runs with the TDR at ``A2``, before the last scope leg, and
with the TDR at its default, after it. The restarted core runs the
entry that the TDR selects and the routine again, so the later legs start from a
routine pass as the earlier legs do. In the main entry the WDT store leg runs
after the second ``ndmreset`` leg. The bench sets a flag word in the SRAM with a 64-bit
debug-module system-bus write; the routine reads it after each spin and jumps to the store routine,
which issues the (b) and (c) stores, reads each register back and stores the
read value to the mailbox, then stores an end record and idles in a self-loop.
In the main entries the staged store routine holds no store: it stores the end
record and idles, so the retention loop stops before the (a) accesses write
``WKUP_THOLD_LO``. The CPU issues no 8-byte
store (RV32), so the full 64-bit write (a) comes from the debug-module system
bus (``sbaccess`` 64) through the core TAP with ``dmi_core_enable_i`` at 1, and
read back the same way. The write address, size, strobe and BRESP of each access
are read on the PR-LSU-XBAR tap (CPU) and the PR-DBG-SB tap (system bus). The
WDT is idle in this leaf (``WKUP_CTRL`` and ``WDOG_CTRL`` keep their reset
values, ``enable`` 0), so the six registers are plain read-write storage
(integration/rdl/sep/aon_timer.rdl: 32-bit ``sw = rw`` fields). The other
64-bit-aligned pairs are not written: ``ALERT_TEST`` and ``INTR_TEST`` are
write-only, ``WKUP_CTRL`` and ``WDOG_CTRL`` start the counters,
``WDOG_REGWEN``, ``INTR_STATE`` and ``WKUP_CAUSE`` clear on write.

Fuse sense. The CPU uses the TDR value only while SEP core debug is permitted
(``hw/sys/sep/doc/cpu.adoc``, Reset Vector: while ``dbg_disable_o.stap_sep``
is 1, which includes the time before fuse sensing completes, the CPU starts at
the Boot ROM base whatever the TDR holds). The permission is a life-cycle
decode of the sensed fuses, so the leaf runs real fuse sense: it stages the
``+sep_efuse_preload`` image (required), the sense runs at every cold reset,
the leaf fails unless ``sep_fuse_sense_done_o`` reads 1 before the second cold
reset, and CHK-TRST-SCOPE grades the port. A run with ``+skip_fuse_sense``
fails at set-up: the life-cycle decode then stays at its reset value, which
disables SEP core debug. The staged image must permit SEP core debug as
sensed, with no demotion write (CTRL-DBG-OPEN). These two controls run in the
main entries. The TAP reset reaches
only the VeeR debug TAP (``hw/sys/sep/doc/reset_controller.adoc``, SEP Reset
Controller), and fuse-sense done is in the cold reset domain
(``hw/sys/sep/doc/clk_rst.adoc``, Reset Architecture).

Entries. Each fuse image has two entries. The main entry runs every leg
except the CPU stores (b) and (c) and grades every checker but
CHK-WDT-STORE-RESP and CHK-WDT-SB64-READ; it parks the core in a store
routine with no store and then runs the system-bus accesses (a) for CHK-DBG-AXBURST,
CHK-DBG-AXLOCK, CHK-DBG-AXQOS and CHK-DBG-AXCACHE and does not grade their
data or response. The ``_wdt_store`` entry (``+sep_reset_entry_leg=wdt_store``)
runs the first cold reset, releases ``jtag_trst_ni``, waits for a routine pass
and then runs the WDT store leg, (b), (c) and (a), and grades only
CHK-WDT-STORE-RESP, CHK-WDT-SB64-READ and CHK-STORE-NO-ERR-NMI. It writes no
TDR value and grades neither
``sep_fuse_sense_done_o`` nor the SEP core debug permission; it stages the
image because the leaf requires real fuse sense.

cpu run mode (real core); entries with real fuse sense of a TEST_DEV image and
of an RMA_SiP image; Verilator and VCS.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, Timer
from env.sep_fabric_common import RESP_OKAY
from env.sep_fabric_tap import SepFabricTap, check_axfield
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_rstvec_persist_pass
from env.sep_mem_backdoor import sram_array, sram_ecc_word, wait_sram_init_done
from env.sep_rom_image import rom_word_with_parity
from env.sep_seeded_rng import SepSeededRng
from ocah_jtag_vip import OcahJtagState
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock, sym

TEST = "sep_cpu_reset_entry_test"
# +sep_reset_entry_leg value that selects the WDT store entry.
WDT_STORE_LEG = "wdt_store"

ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")
# hw/sys/sep/doc/rom.adoc:7-10 (RESET_VEC is the Boot ROM base) and
# hw/sys/sep/doc/cpu.adoc:252-253 (the TDR resets to the Boot ROM base): the first
# CPU fetch after reset with the default TDR is at the boot ROM base.
DEFAULT_RESET_PC = ROM_BASE
ROM_WORDS = sym("SEP_BOOT_ROM_MEM_SIZE") // 8
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_WORDS = sym("SEP_SRAM_MEM_SIZE") // 8

# Vector range of the contract (halfword aligned), and the routine address,
# below the vector range so no drawn image overlaps it.
VEC_LO = 0x1000_1000
VEC_HI = 0x1003_F000
ROUTINE = SRAM_BASE + 0x400
NMI_HANDLER = SRAM_BASE + 0x300
# Store-leg flag (one 64-bit SRAM word, written by a debug-module system-bus write) and
# store routine.
ST_FLAG = SRAM_BASE + 0x100
STORE_RT = SRAM_BASE + 0xC00

_CPU_CTRL = RegBlock("SEP_CPU_CTRL")
_WDT = RegBlock("WDT_TIMER")
_COLD = RegBlock("SEP_SCRATCH_WRAP_SCRATCH_COLD")
_WARM = RegBlock("SEP_SCRATCH_WRAP_SCRATCH_WARM")
_OUTF = RegBlock("OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_")

# Outbound mailbox (tb/sep_outbound_mbx.sv: STDOUT is the SMU_GLOBAL_BASE_ADDR
# reset value). The routine stores 32-bit words at these offsets.
MBX = _CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR") & _CPU_CTRL.mask("SMU_GLOBAL_BASE_ADDR")
OFF_MARK = 0x10
OFF_ENTRY = (0x20, 0x24, 0x28, 0x2C)
OFF_PASS = 0x30
OFF_FAIL = 0x34
OFF_NMI_CAUSE = 0x38
OFF_NMI_ADDR = 0x3C
OFF_ST_RD = 0x40
OFF_ST_DONE = 0x44
OFF_NMI_VEC = 0x48
ST_DONE = 0x5D0E_0519
MARKERS = {"M_ROM": 0x4D52_4F4D, "M1": 0x4D31_0001, "M2": 0x4D32_0002}
MARKER_NAME = {v: k for k, v in MARKERS.items()}

# The four armed registers, in routine order, with the unique value written.
ARMED = (
    ("SCRATCH_COLD_0", _COLD.addr("SCRATCH_0_"), _COLD.mask("SCRATCH_0_"), 0xC01D_5C01),
    ("SCRATCH_WARM_0", _WARM.addr("SCRATCH_0_"), _WARM.mask("SCRATCH_0_"), 0x3A3D_5C02),
    ("WKUP_THOLD_LO", _WDT.addr("WKUP_THOLD_LO"), _WDT.mask("WKUP_THOLD_LO"), 0x5EC0_7703),
    ("SEP_SW_DEBUG", _CPU_CTRL.addr("SEP_SW_DEBUG"), _CPU_CTRL.mask("SEP_SW_DEBUG"), 0x5D3B_0004),
)
for _n, _a, _m, _v in ARMED:
    # The routine compares the full 32-bit word, so every bit must be a field bit.
    if (_m & 0xFFFF_FFFF) != 0xFFFF_FFFF:
        raise RuntimeError(f"{_n}: field mask 0x{_m:x} does not cover bits 31:0")
V_COLD = ARMED[0][3]
# Warm scratch value after a CPU reset: its RDL reset value.
WARM_RESET = _WARM.reset("SCRATCH_0_") & 0xFFFF_FFFF

# WDT register pairs of the store leg: (even word, odd word) of one 64-bit
# aligned doubleword, each a 32-bit read-write field.
WDT_PAIRS = (
    ("WKUP_THOLD_HI", "WKUP_THOLD_LO"),
    ("WKUP_COUNT_HI", "WKUP_COUNT_LO"),
    ("WDOG_BARK_THOLD", "WDOG_BITE_THOLD"),
)
WDT_LO = sym("WDT_TIMER_REG_MAP_BASE_ADDR")
WDT_HI = WDT_LO + sym("WDT_TIMER_REG_MAP_SIZE")
for _p, (_e, _o) in enumerate(WDT_PAIRS):
    if _WDT.addr(_e) % 8 or _WDT.addr(_o) != _WDT.addr(_e) + 4:
        raise RuntimeError(f"{_e}/{_o} is not one 64-bit aligned doubleword")
    for _r in (_e, _o):
        if (_WDT.mask(_r) & 0xFFFF_FFFF) != 0xFFFF_FFFF:
            raise RuntimeError(f"{_r}: field mask does not cover bits 31:0")
# CPU accesses, in store-routine order: (kind, register, address, value).
# (b) a 32-bit store to the even word, (c) to the odd word.
CPU_ACCESSES = tuple(
    (kind, reg, _WDT.addr(reg), 0x5700_0000 | (p << 16) | (0xB0 if kind == "b" else 0xC0) << 8 | w)
    for p, pair in enumerate(WDT_PAIRS)
    for kind, w, reg in (("b", 0, pair[0]), ("c", 1, pair[1]))
)
# (a) one full-strobe 64-bit system-bus write per pair: (even register, value).
SBA_ACCESSES = tuple(
    (pair[0], ((0x5A00_A001 | (p << 16)) << 32) | (0x5A00_A000 | (p << 16)))
    for p, pair in enumerate(WDT_PAIRS)
)

# The pairs that one 64-bit system-bus read each covers: WKUP_THOLD and WKUP_COUNT, whose
# word order in a 64-bit access hw/sys/sep/doc/watchdog.adoc:19 states.
SB64_READS = SBA_ACCESSES[:2]

# Debug-master AXI side-band values that the EL2 PRM port table (cpu.adoc:23,
# core complex signals) states as hardwired: (record, field, width, AW, AR).
DBG_ATTR = (
    ("CHK-DBG-AXBURST", "burst", 2, 0b01, 0b01),
    ("CHK-DBG-AXLOCK", "lock", 1, 0, 0),
    ("CHK-DBG-AXQOS", "qos", 4, 0b0000, 0b0000),
    ("CHK-DBG-AXCACHE", "cache", 4, 0b1111, 0b0000),
)
# hw/sys/sep/doc/cpu.adoc:125: "Instruction fetches carry `0b1111`".
IFU_ARCACHE = 0b1111
DBG_ATTR_CITE = "EL2 PRM core complex signals, sb_axi_aw*/sb_axi_ar* hardwired (cpu.adoc:23)"
NDM_SCOPE_CITE = (
    "cpu.adoc:367-374, ndmreset resets the core complex only; clk_rst.adoc:58; "
    "reset_controller.adoc:53-55"
)

# The mailbox address has bit 55 clear, so the SMU path delivers it non-secure.
FILTER_CFG_OPEN = (
    _OUTF.field_mask("FILTER_CONFIG", "read_allowed")
    | _OUTF.field_mask("FILTER_CONFIG", "write_allowed")
    | _OUTF.field_mask("FILTER_CONFIG", "entry_enabled")
    | _OUTF.field_mask("FILTER_CONFIG", "allow_ns")
    | _OUTF.field_mask("FILTER_CONFIG", "allow_burst")
    | (_OUTF.reset("FILTER_CONFIG") & _OUTF.field_mask("FILTER_CONFIG", "data_bus_width"))
)

# dmi_req_probe_o (tb/sep_tb_signal_list.svh): bit 8 dmi_en, bit 7 dmi_wr_en,
# bits 6:0 dmi_addr. The one-clock DTM write strobe to dmcontrol (DMI 0x10); the
# debug module register takes the written value on the next clk_i edge.
DTM_DMCONTROL_WR = (1 << 8) | (1 << 7) | 0x10

# Environment choices (logged).
# clk_i cycles from the sep_cpu_reset_n rise: first retire and marker. An SRAM fetch after a
# SEP reset waits for the SRAM zeroing, one clock per word.
W_OBS = SRAM_WORDS + 10_000
RST_HOLD = 20  # clk_i cycles of each rst_ni and wdt_rst_ni pulse
PASS_BOUND = 400_000  # clk_i cycles for one routine pass record
# clk_i cycles from a reset release to the sep_cpu_reset_n rise; real fuse sense runs
# between the two after a cold reset.
RISE_BOUND = 200_000
# jtag_tck_i rises that release the core TAP reset hold after SEP core debug opens.
TAP_HOLD_TCK_RISES = 2
B_BOUND = 2_000  # clk_i cycles for the write responses of the outbound stores
QUIET = 8  # clk_i cycles after the last write response before a CPU reset
SPIN = 400  # spin-loop iterations after each routine pass
ST_SETTLE = 2_000  # clk_i cycles after the store-routine end record (late NMI records)
DBG_W_MIN, DBG_W_MAX = 2, 32  # clk_i cycles of the dbg_rstb_i pulse (drawn)


# ---- RV32I encoder for the staged images ----
ZERO, T0, T1, T2, S0, S1, A0, A1, A2, A3, A4, A5 = 0, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15
S2, S3, T3, T4, T5 = 18, 19, 28, 29, 30
GP, T6 = 3, 31
FENCE = 0x0FF0000F
MRET = 0x3020_0073
CSR_MCAUSE = 0x342
CSR_MDSEAC = 0xFC0  # VeeR EL2 D-bus error address capture
CSR_MDEAU = 0xBC0  # VeeR EL2 D-bus error address unlock
# VeeR EL2 mrac (region access control): two bits per 256 MiB region, bit 2r
# cacheable, bit 2r+1 side-effect. The SEP firmware value of fw/startup/crt0.s:
# every region side-effect except region 12 (ICCM, DCCM, PIC).
CSR_MRAC = 0x7C0
MRAC_SEP = 0xA8AA_AAAA


def _i(op: int, f3: int, rd: int, rs1: int, imm: int) -> int:
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def _lui(rd: int, imm20: int) -> int:
    return ((imm20 & 0xFFFFF) << 12) | (rd << 7) | 0x37


def _addi(rd: int, rs1: int, imm: int) -> int:
    return _i(0x13, 0, rd, rs1, imm)


def _ori(rd: int, rs1: int, imm: int) -> int:
    return _i(0x13, 6, rd, rs1, imm)


def _slli(rd: int, rs1: int, sh: int) -> int:
    return _i(0x13, 1, rd, rs1, sh & 0x1F)


def _or(rd: int, rs1: int, rs2: int) -> int:
    return (rs2 << 20) | (rs1 << 15) | (6 << 12) | (rd << 7) | 0x33


def _lw(rd: int, rs1: int, off: int) -> int:
    return _i(0x03, 2, rd, rs1, off)


def _sw(rs2: int, rs1: int, off: int) -> int:
    return (
        (((off >> 5) & 0x7F) << 25)
        | (rs2 << 20)
        | (rs1 << 15)
        | (2 << 12)
        | ((off & 0x1F) << 7)
        | 0x23
    )


def _jalr(rd: int, rs1: int, off: int) -> int:
    return _i(0x67, 0, rd, rs1, off)


def _branch(f3: int, rs1: int, rs2: int, off: int) -> int:
    return (
        (((off >> 12) & 1) << 31)
        | (((off >> 5) & 0x3F) << 25)
        | (rs2 << 20)
        | (rs1 << 15)
        | (f3 << 12)
        | (((off >> 1) & 0xF) << 8)
        | (((off >> 11) & 1) << 7)
        | 0x63
    )


def _jal(rd: int, off: int) -> int:
    return (
        (((off >> 20) & 1) << 31)
        | (((off >> 1) & 0x3FF) << 21)
        | (((off >> 11) & 1) << 20)
        | (((off >> 12) & 0xFF) << 12)
        | (rd << 7)
        | 0x6F
    )


def _csrr(rd: int, csr: int) -> int:
    return (csr << 20) | (2 << 12) | (rd << 7) | 0x73


def _csrw0(csr: int) -> int:
    return (csr << 20) | (1 << 12) | 0x73


def _csrw(csr: int, rs1: int) -> int:
    return (csr << 20) | (rs1 << 15) | (1 << 12) | 0x73


def _li(rd: int, v: int) -> list[int]:
    v &= 0xFFFF_FFFF
    hi = ((v + 0x800) >> 12) & 0xFFFFF
    lo = (v - (hi << 12)) & 0xFFF
    return [_lui(rd, hi), _addi(rd, rd, lo)]


class _Asm:
    """A tiny two-pass assembler: 32-bit words, labels, branches and jumps."""

    def __init__(self) -> None:
        self.items: list = []
        self.labels: dict[str, int] = {}

    def op(self, *words: int) -> None:
        self.items.extend(words)

    def label(self, name: str) -> None:
        self.labels[name] = len(self.items)

    def br(self, f3: int, rs1: int, rs2: int, target: str) -> None:
        self.items.append(("b", f3, rs1, rs2, target))

    def j(self, target: str) -> None:
        self.items.append(("j", target))

    def words(self) -> list[int]:
        out = []
        for idx, it in enumerate(self.items):
            if isinstance(it, int):
                out.append(it)
            elif it[0] == "b":
                out.append(_branch(it[1], it[2], it[3], 4 * (self.labels[it[4]] - idx)))
            else:
                out.append(_jal(ZERO, 4 * (self.labels[it[1]] - idx)))
        return out


def entry_words(marker: int) -> list[int]:
    """Set mrac, open the outbound mailbox window, store ``marker``, jump to the routine.

    ``mrac`` takes the SEP firmware start-up value, so each register store leaves
    the core at its own size.
    """
    w = _li(T0, MRAC_SEP) + [_csrw(CSR_MRAC, T0)]
    w += _li(T0, MBX)
    for reg, val in (
        ("START_ADDR", MBX),
        ("END_ADDR", MBX + 0xFF),
        ("FILTER_CONFIG", FILTER_CFG_OPEN),
    ):
        w += _li(T1, _OUTF.addr(reg)) + _li(T2, val & 0xFFFF_FFFF)
        w += [_sw(T2, T1, 0)] + _li(T2, val >> 32) + [_sw(T2, T1, 4)]
    w += [FENCE] + _li(T2, marker) + [_sw(T2, T0, OFF_MARK), FENCE]
    w += _li(T3, ROUTINE) + [_jalr(ZERO, T3, 0)]
    return w


def nmi_words() -> list[int]:
    """NMI handler: store mcause and mdseac to the mailbox, unlock mdseac, return.

    A store that ends in a bus error raises an NMI on VeeR EL2. The handler makes
    each such error a mailbox record, which fails the leaf
    (CHK-STORE-NO-ERR-NMI), and resumes the routine. It uses only gp and t6,
    which the routine does not use.
    """
    w = _li(GP, MBX)
    w += [_csrr(T6, CSR_MCAUSE), _sw(T6, GP, OFF_NMI_CAUSE)]
    w += [_csrr(T6, CSR_MDSEAC), _sw(T6, GP, OFF_NMI_ADDR), FENCE]
    w += [_csrw0(CSR_MDEAU), MRET]
    return w


def routine_words() -> list[int]:
    """The common retention routine (never returns)."""
    a = _Asm()
    regs = (S0, S1, S2, S3)
    vals = (A0, A1, A2, A3)
    a.op(*_li(T0, MBX))
    a.op(*_li(T1, _CPU_CTRL.addr("SEP_NMI_VEC")), *_li(T2, NMI_HANDLER), _sw(T2, T1, 0), FENCE)
    a.op(_lw(T1, T1, 0), _sw(T1, T0, OFF_NMI_VEC))
    for r, (_n, addr, _m, _v) in zip(regs, ARMED):
        a.op(*_li(r, addr))
    for r, off in zip(regs, OFF_ENTRY):
        a.op(_lw(T1, r, 0), _sw(T1, T0, off))
    a.op(FENCE)
    for r, v, (_n, _a, _m, val) in zip(regs, vals, ARMED):
        a.op(*_li(v, val), _sw(v, r, 0))
    a.op(FENCE, _addi(A4, ZERO, 0), _addi(A5, ZERO, 0))
    a.label("loop")
    a.op(_addi(T3, ZERO, 0))
    for k, (r, v) in enumerate(zip(regs, vals)):
        a.op(_lw(T1, r, 0))
        a.br(0, T1, v, f"ok{k}")  # beq
        a.op(_ori(T3, T3, 1 << k))
        a.label(f"ok{k}")
    a.br(1, T3, ZERO, "fail")  # bne
    a.op(_addi(A4, A4, 1), _sw(A4, T0, OFF_PASS), FENCE)
    a.j("spin")
    a.label("fail")
    a.op(_addi(A5, A5, 1), _slli(T4, A5, 8), _or(T4, T4, T3), _sw(T4, T0, OFF_FAIL), FENCE)
    a.label("spin")
    a.op(*_li(T5, SPIN))
    a.label("spin_loop")
    a.op(_addi(T5, T5, -1))
    a.br(1, T5, ZERO, "spin_loop")
    # Store-leg flag: 0 continues the loop, any other value starts the store routine.
    a.op(*_li(T1, ST_FLAG), _lw(T1, T1, 0))
    a.br(0, T1, ZERO, "loop")  # beq
    a.op(*_li(T3, STORE_RT), _jalr(ZERO, T3, 0))
    return a.words()


def store_words(accesses: tuple = CPU_ACCESSES) -> list[int]:
    """WDT store routine: each of ``accesses``, a fence, a read-back to the mailbox; then idle.

    With no accesses it stores the end record and idles, which parks the core
    out of the retention loop.
    """
    w = _li(T0, MBX)
    for _k, _r, addr, val in accesses:
        w += _li(S0, addr) + _li(A0, val) + [_sw(A0, S0, 0), FENCE]
        w += [_lw(T1, S0, 0), _sw(T1, T0, OFF_ST_RD), FENCE]
    w += _li(T2, ST_DONE) + [_sw(T2, T0, OFF_ST_DONE), FENCE]
    w += [_jal(ZERO, 0)]
    return w


def _to_bytes(words: list[int]) -> bytes:
    return b"".join((w & 0xFFFF_FFFF).to_bytes(4, "little") for w in words)


ENTRY_BYTES = len(_to_bytes(entry_words(0)))
ROUTINE_BYTES = len(_to_bytes(routine_words()))
STORE_BYTES = len(_to_bytes(store_words()))
if NMI_HANDLER + len(_to_bytes(nmi_words())) > ROUTINE or ROUTINE + ROUTINE_BYTES > STORE_RT:
    raise RuntimeError("the routine overlaps the store routine")
if STORE_RT + STORE_BYTES > VEC_LO or ST_FLAG + 8 > NMI_HANDLER:
    raise RuntimeError("the store routine or flag overlaps another image")


@dataclass
class _Epoch:
    """One reset: from its assertion to the next reset assertion."""

    idx: int
    kind: str  # cold | cpu
    start_clk: int
    tap_low: int = 0
    sep_low: int = 0
    # CPU reset only, from its assertion to the tap rise: samples of
    # sep_reset_n, and among them the samples at 0 and at X or Z.
    sep_rst: list = field(default_factory=lambda: [0, 0, 0])
    # Samples with sep_fuse_sense_done_o at 0 (X and Z do not count).
    sense_low: int = 0
    # The cold reset with mpc_reset_run_req 0.
    run_req0: bool = False
    rise_clk: int | None = None
    # dbg_disable_stap_sep_o on the sample of the tap rise (None when not 0 or 1).
    dis_at_rise: int | None = None
    first_retire: tuple[int, int] | None = None
    retired_in_window: int = 0
    early_retire: list = field(default_factory=list)
    early_fetch: list = field(default_factory=list)
    # PR-IFU AR handshakes in this epoch (CHK-IFU-AXCACHE control).
    ifu_ar_hs: int = 0
    first_rom_fetch_clk: int | None = None
    first_ifu_fetch_clk: int | None = None
    # The first PR-IFU AR request after the tap rise: (clk, addr, len, size);
    # a field that is not fully known is None.
    first_ifu_ar: tuple | None = None
    # ifu_req cycles within W_OBS clk_i cycles of the tap rise.
    ifu_req_in_window: int = 0
    # Cycles of the reset assertion (rst_ni low for a cold reset, wdt_rst_ni
    # low for a CPU reset) and, among them, the cycles with each memory-
    # interface reset not 1 (0, X or Z) and at 0: (sram, rom).
    rst_clk: int = 0
    memif_not1: list = field(default_factory=lambda: [0, 0])
    memif_low: list = field(default_factory=lambda: [0, 0])


@dataclass
class _Scope:
    """Tap levels sampled during one TAP-reset window."""

    samples: int = 0
    sep_low: int = 0
    cpu_low: int = 0
    # Samples with sep_fuse_sense_done_o not 1 (0, X or Z).
    sense_low: int = 0


@dataclass
class _TapWatch:
    """TAP pin levels sampled during one TAP reset, or over a cold reset with the TAP idle."""

    samples: int = 0
    # Samples with jtag_trst_n_i not 1, and with jtag_tck_i not 0 or 1.
    trst_not1: int = 0
    tck_not01: int = 0
    # Samples with jtag_trst_n_i at 0.
    trst_low: int = 0
    # jtag_tck_i 0 -> 1 transitions sampled with jtag_tms_i at 1.
    tms_high_rises: int = 0
    # Every jtag_tck_i 0 -> 1 transition.
    tck_rises: int = 0
    tck_prev: int | None = None

    def ok(self, via: str) -> bool:
        """TRST: the pin went low and no TCK rise had TMS high.

        TLR: five TMS-high TCK rises with TRST high.
        IDLE: TRST high and no TCK rise on every sample, both pins known.
        """
        if via == "IDLE":
            return self.samples > 0 and not (self.trst_not1 or self.tck_rises or self.tck_not01)
        if via == "TRST":
            return self.trst_low > 0 and self.tms_high_rises == 0
        return self.tms_high_rises >= 5 and self.trst_low == 0

    def text(self) -> str:
        return f"trst_low={self.trst_low} tms_high_tck_rises={self.tms_high_rises}"

    def idle_text(self) -> str:
        return (
            f"tap_samples={self.samples} trst_not1={self.trst_not1} "
            f"tck_rises={self.tck_rises} tck_not01={self.tck_not01}"
        )


@dataclass
class _LegWatch:
    """Pin levels sampled during one persistence leg."""

    samples: int = 0
    # Samples with jtag_trst_ni not 1 (0, X or Z).
    trst_low: int = 0
    # Samples with dbg_rstb_i at 0, and the longest run of such samples.
    dbg_low: int = 0
    dbg_run: int = 0
    cur_run: int = 0


@dataclass
class _NdmWatch:
    """Trace and fetch samples around one ``dmcontrol.ndmreset`` pulse.

    Phases: ``pre`` (the core runs the routine), ``set`` (the ``ndmreset``
    write is in flight), ``held`` (from the completion of that write to the
    clock in which the clear write takes effect in the debug module) and
    ``release`` (the clocks after it). The leg sets ``pre``, ``set`` and
    ``held``, and ``clear_sent`` when it starts the clear write. The sampler
    ends ``held`` on the first ``dmi_req_probe_o`` sample after ``clear_sent``
    that shows the DTM write strobe to ``dmcontrol``: that sample is the last
    ``held`` clock, because the ``ndmreset`` bit takes the written 0 on the
    next clk_i edge. ``ndmreset`` is 1 for the whole ``held`` phase, so the
    first retirement and the first PR-IFU request of ``release`` follow the
    restart.
    """

    phase: str = "pre"
    pre_retire: int = 0
    held_clk: int = 0
    held_retire: list = field(default_factory=list)
    held_fetch: int = 0
    # Held samples of sep_cpu_reset_n at 0, and at X or Z.
    held_cpu_tap_low: int = 0
    held_cpu_tap_x: int = 0
    # From the start of the ndmreset write to the first retirement of the restart:
    # samples of sep_reset_n, and among them the samples at 0 and at X or Z.
    sep_rst: list = field(default_factory=lambda: [0, 0, 0])
    clear_sent: bool = False
    # Held clocks from the start of the clear write to its dmcontrol strobe.
    held_clear_clk: int = 0
    # The clk of the clear write's dmcontrol strobe, the last held clock.
    release_clk: int | None = None
    first_retire: tuple[int, int] | None = None
    # The first PR-IFU AR request of the release phase: (clk, addr, len, size).
    first_ifu_ar: tuple | None = None


class _TdoEnTally:
    """Stands in for the TDO handle that the JTAG driver reads; counts ``jtag_tdoEn_o``.

    The driver reads ``value`` once per TCK cycle, in ReadOnly in the TCK low
    phase, before it advances its tracked TAP state, so the tracked state is
    the state of that cycle. Each read samples ``jtag_tdoEn_o`` at that point
    and counts it per state as 0, 1 or unknown (X or Z). The tally never raises:
    the driver reads an exception from ``value`` as TDO 0, so an error is
    recorded and graded by the leaf. Every other attribute is the wrapped
    handle's.
    """

    SHIFT = (OcahJtagState.SHIFT_DR, OcahJtagState.SHIFT_IR)
    # The states outside the shift states that an IR or a DR scan passes.
    IDLE = (
        OcahJtagState.TEST_LOGIC_RESET,
        OcahJtagState.RUN_TEST_IDLE,
        OcahJtagState.SELECT_DR_SCAN,
        OcahJtagState.CAPTURE_DR,
        OcahJtagState.EXIT1_DR,
        OcahJtagState.UPDATE_DR,
        OcahJtagState.SELECT_IR_SCAN,
        OcahJtagState.CAPTURE_IR,
        OcahJtagState.EXIT1_IR,
        OcahJtagState.UPDATE_IR,
    )

    def __init__(self, inner, tap, tdo_en) -> None:
        self._inner = inner
        self._tap = tap
        self._en = tdo_en
        # State name -> [samples at 0, samples at 1, samples X or Z].
        self.counts: dict[str, list[int]] = {}
        self.samples = 0
        # The first shift samples that are not 1: (sample index, state, value).
        self.shift_bad: list[tuple[int, str, str]] = []
        # The first samples outside the shift states that are not 0, same fields.
        self.idle_bad: list[tuple[int, str, str]] = []
        self.errors: list[str] = []

    @property
    def value(self):
        try:
            state = self._tap.get_current_state()
            bits = str(self._en.value)
            slot = {"0": 0, "1": 1}.get(bits, 2)
            self.counts.setdefault(state.name, [0, 0, 0])[slot] += 1
            if state in self.SHIFT and slot != 1 and len(self.shift_bad) < 8:
                self.shift_bad.append((self.samples, state.name, bits))
            if state not in self.SHIFT and slot != 0 and len(self.idle_bad) < 8:
                self.idle_bad.append((self.samples, state.name, bits))
            self.samples += 1
        except Exception as exc:  # noqa: BLE001 - recorded and graded by the leaf.
            if len(self.errors) < 4:
                self.errors.append(repr(exc))
        return self._inner.value

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


@dataclass
class _Rec:
    seq: int
    clk: int
    off: int
    val: int


@pyuvm.test()
class sep_cpu_reset_entry_test(sep_base_test):
    """Default reset vector, TDR redirect and persistence, TAP reset scope."""

    build_env = False

    # ---------------------------------------------------------------- set-up
    def _draw(self) -> None:
        seed = self.random_seed()
        rng = SepSeededRng(seed)
        self.logger.info("INFO-SEED seed=%d", seed)
        n = (VEC_HI - VEC_LO) // 2 + 1
        s1 = rng.randrange(n)
        self.a1 = VEC_LO + 2 * s1
        # A2: any slot at least one image apart from A1.
        m = (ENTRY_BYTES + 1) // 2
        ex_lo, ex_hi = max(0, s1 - m + 1), min(n - 1, s1 + m - 1)
        k = rng.randrange(n - (ex_hi - ex_lo + 1))
        s2 = k if k < ex_lo else k + (ex_hi - ex_lo + 1)
        self.a2 = VEC_LO + 2 * s2
        self.tck_clks = 4 + rng.randrange(13)
        self.trst_tck = 2 + rng.randrange(49)
        self.d = rng.randrange(201)
        # Persistence legs: drawn after every earlier draw, so A1, A2, the TCK
        # period, the TRST width and d keep their values for a seed.
        self.dbg_w = DBG_W_MIN + rng.randrange(DBG_W_MAX - DBG_W_MIN + 1)
        self.persist_order = ("dbg", "cold") if rng.randrange(2) == 0 else ("cold", "dbg")
        self.logger.info("INFO-DRAW A1=0x%08x", self.a1)
        self.logger.info("INFO-DRAW A2=0x%08x image_bytes=%d", self.a2, ENTRY_BYTES)
        self.logger.info(
            "INFO-DRAW tck_period=%d clk_i periods (%d ps)",
            self.tck_clks,
            self.tck_period_ps,
        )
        self.logger.info("INFO-DRAW trst_width=%d TCK cycles", self.trst_tck)
        self.logger.info("INFO-DRAW d=%d clk_i cycles", self.d)
        self.logger.info(
            "INFO-DRAW persist dbg_width=%d clk_i cycles order=%s",
            self.dbg_w,
            ",".join(self.persist_order),
        )
        self.logger.info(
            "INFO-ENV W_obs=%d rst_hold=%d pass_bound=%d rise_bound=%d quiet=%d spin=%d routine=0x%08x "
            "store_routine=0x%08x st_settle=%d",
            W_OBS,
            RST_HOLD,
            PASS_BOUND,
            RISE_BOUND,
            QUIET,
            SPIN,
            ROUTINE,
            STORE_RT,
            ST_SETTLE,
        )

    @property
    def tck_period_ps(self) -> int:
        return int(round(self.tck_clks * self.cfg.sys_clk_period_ns * 1000))

    def _mem(self, which: str):
        ipi = cocotb.top.u_dut.u_sep_ip_integration
        if which == "rom":
            return ipi.u_sep_boot_rom.mem
        return sram_array()

    def _write_image(self, which: str, base: int, nwords: int, blobs: dict[int, bytes]) -> None:
        """Write the words that hold ``blobs`` (address -> bytes), other bytes 0, with the
        parity or ECC bits of the macro."""
        img: dict[int, bytearray] = {}
        for addr, data in blobs.items():
            for i, b in enumerate(data):
                widx, lane = divmod(addr + i - base, 8)
                if not 0 <= widx < nwords:
                    raise ValueError(f"image byte 0x{addr + i:08x} is outside the {which} macro")
                img.setdefault(widx, bytearray(8))[lane] = b
        mem = self._mem(which)
        for widx, word in sorted(img.items()):
            value = int.from_bytes(bytes(word), "little")
            mem[widx].value = (rom_word_with_parity if which == "rom" else sram_ecc_word)(value)
        self.logger.info(
            "INFO-STAGE %s words=%d %s",
            which,
            len(img),
            " ".join(f"0x{a:08x}+{len(d)}" for a, d in blobs.items()),
        )

    def _stage_rom(self) -> None:
        self._write_image(
            "rom", ROM_BASE, ROM_WORDS, {ROM_BASE: _to_bytes(entry_words(MARKERS["M_ROM"]))}
        )

    def _stage_sram(self) -> None:
        self._write_image(
            "sram",
            SRAM_BASE,
            SRAM_WORDS,
            {
                ST_FLAG: bytes(8),
                NMI_HANDLER: _to_bytes(nmi_words()),
                ROUTINE: _to_bytes(routine_words()),
                STORE_RT: _to_bytes(store_words(self.store_accesses)),
                self.a1: _to_bytes(entry_words(MARKERS["M1"])),
                self.a2: _to_bytes(entry_words(MARKERS["M2"])),
            },
        )

    async def _stage_sram_after_init(self) -> None:
        await wait_sram_init_done(next_reset=True)
        self._stage_sram()

    # ---------------------------------------------------------------- sampler
    async def _sampler(self) -> None:
        dut = cocotb.top
        prev_rst = prev_wdt = None
        while not self._stop:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            self.clk += 1
            rst = self.rd(dut.rst_ni)
            wdt = self.rd(dut.wdt_rst_ni_i)
            if (prev_rst is None and rst == 0) or (prev_rst == 1 and rst == 0):
                self.epochs.append(_Epoch(len(self.epochs), "cold", self.clk))
            elif prev_wdt == 1 and wdt == 0 and rst == 1:
                self.epochs.append(_Epoch(len(self.epochs), "cpu", self.clk))
            prev_rst, prev_wdt = rst, wdt
            cpu_tap = self._rd_or_none(dut.sep_cpu_reset_n_o)
            if cpu_tap is None and not (self.ndm is not None and self.ndm.phase == "held"):
                raise AssertionError(f"sep_cpu_reset_n is X or Z at clk {self.clk}")
            sep_tap = self._rd_or_none(dut.dbg_sep_reset_n_o)
            sep_wins = []
            if self.ndm is not None and self.ndm.phase != "pre" and self.ndm.first_retire is None:
                sep_wins.append(self.ndm.sep_rst)
            if self.epochs and self.epochs[-1].kind == "cpu" and self.epochs[-1].rise_clk is None:
                sep_wins.append(self.epochs[-1].sep_rst)
            for win in sep_wins:
                win[0] += 1
                win[1] += sep_tap == 0
                win[2] += sep_tap is None
            if sep_tap is None and not sep_wins:
                raise AssertionError(f"sep_reset_n is X or Z at clk {self.clk}")
            sense = self._rd_or_none(dut.sep_fuse_sense_done_o)
            tv = self.rd(dut.cpu_trace_valid_o)
            pc = self.rd(dut.cpu_trace_addr_o) if tv else None
            rom_req = self.rd(dut.pr_rom_req_o)
            ifu_req = self.rd(dut.pr_ifu_arvalid_o)
            if ifu_req and self._rd_or_none(dut.pr_ifu_arready_o) == 1:
                cache = self._rd_or_none(dut.pr_ifu_arcache_o)
                self.ifu_ar_cache[cache] = self.ifu_ar_cache.get(cache, 0) + 1
                if self.epochs:
                    self.epochs[-1].ifu_ar_hs += 1
                if cache != IFU_ARCACHE and len(self.ifu_ar_bad) < 8:
                    self.ifu_ar_bad.append((self.clk, self._rd_or_none(dut.pr_ifu_araddr_o), cache))
            if self.leg is not None:
                lw = self.leg
                lw.samples += 1
                lw.trst_low += self._rd_or_none(dut.jtag_trst_n_i) != 1
                if self._rd_or_none(dut.dbg_rstb_i) == 0:
                    lw.dbg_low += 1
                    lw.cur_run += 1
                    lw.dbg_run = max(lw.dbg_run, lw.cur_run)
                else:
                    lw.cur_run = 0
            if self.tapw is not None:
                tw = self.tapw
                trst = self._rd_or_none(dut.jtag_trst_n_i)
                tw.samples += 1
                tw.trst_low += trst == 0
                tw.trst_not1 += trst != 1
                tck = self._rd_or_none(dut.jtag_tck_i)
                tw.tck_not01 += tck not in (0, 1)
                if tw.tck_prev == 0 and tck == 1:
                    tw.tck_rises += 1
                    tw.tms_high_rises += self._rd_or_none(dut.jtag_tms_i) == 1
                tw.tck_prev = tck
            if self.scope is not None:
                self.scope.samples += 1
                self.scope.sep_low += sep_tap == 0
                self.scope.cpu_low += cpu_tap == 0
                self.scope.sense_low += sense != 1
            nw = self.ndm
            if nw is not None:
                if nw.phase == "pre":
                    nw.pre_retire += tv
                elif nw.phase == "held":
                    nw.held_clk += 1
                    nw.held_fetch += ifu_req
                    nw.held_cpu_tap_low += cpu_tap == 0
                    nw.held_cpu_tap_x += cpu_tap is None
                    if tv:
                        nw.held_retire.append((self.clk, pc))
                    if nw.clear_sent:
                        nw.held_clear_clk += 1
                        if self._rd_or_none(dut.dmi_req_probe_o) == DTM_DMCONTROL_WR:
                            nw.phase = "release"
                            nw.release_clk = self.clk
                elif nw.phase == "release":
                    if tv and nw.first_retire is None:
                        nw.first_retire = (self.clk, pc)
                    if ifu_req and nw.first_ifu_ar is None:
                        nw.first_ifu_ar = (
                            self.clk,
                            self._rd_or_none(dut.pr_ifu_araddr_o),
                            self._rd_or_none(dut.pr_ifu_arlen_o),
                            self._rd_or_none(dut.pr_ifu_arsize_o),
                        )
            if not self.epochs:
                continue
            ep = self.epochs[-1]
            if (rst if ep.kind == "cold" else wdt) == 0:
                ep.rst_clk += 1
                for k, sig in enumerate((dut.pr_sram_memif_rst_n_o, dut.pr_rom_memif_rst_n_o)):
                    lvl = self._rd_or_none(sig)
                    ep.memif_not1[k] += lvl != 1
                    ep.memif_low[k] += lvl == 0
            if cpu_tap == 0:
                ep.tap_low += 1
                if tv:
                    ep.early_retire.append((self.clk, pc))
                if rom_req or ifu_req:
                    ep.early_fetch.append((self.clk, rom_req, ifu_req))
            elif ep.tap_low and ep.rise_clk is None:
                ep.rise_clk = self.clk
                ep.dis_at_rise = self._rd_or_none(dut.dbg_disable_stap_sep_o)
            if sep_tap == 0:
                ep.sep_low += 1
            if sense == 0:
                ep.sense_low += 1
            if ep.rise_clk is not None and cpu_tap:
                if tv:
                    if ep.first_retire is None:
                        ep.first_retire = (self.clk, pc)
                    if self.clk - ep.rise_clk < W_OBS:
                        ep.retired_in_window += 1
                if rom_req and ep.first_rom_fetch_clk is None:
                    ep.first_rom_fetch_clk = self.clk
                if ifu_req and self.clk - ep.rise_clk < W_OBS:
                    ep.ifu_req_in_window += 1
                if ifu_req and ep.first_ifu_fetch_clk is None:
                    ep.first_ifu_fetch_clk = self.clk
                    ep.first_ifu_ar = (
                        self.clk,
                        self._rd_or_none(dut.pr_ifu_araddr_o),
                        self._rd_or_none(dut.pr_ifu_arlen_o),
                        self._rd_or_none(dut.pr_ifu_arsize_o),
                    )

    def _rd_or_none(self, sig) -> int | None:
        try:
            return self.rd(sig)
        except AssertionError:
            return None

    # ---------------------------------------------------------------- tap health
    def _tap_started(self, tap: SepFabricTap) -> SepFabricTap:
        """Start ``tap`` and record its sample count against the sampler's."""
        tap.start()
        self.tap_base[tap.name] = (self.clk, tap.clk)
        return tap

    def _tap_live(self, tap: SepFabricTap) -> None:
        """Raise unless ``tap`` took one sample per sampler clock since it started.

        The tap and the sampler both count ``clk_i`` rising edges, so a tap task
        that ended, was cancelled or raised stops counting while the sampler goes
        on; its record then holds only part of the window that is graded.
        """
        if self._stop:
            # The sampler has stopped; the last check before the stop covers the window.
            return
        base_clk, base_tap = self.tap_base[tap.name]
        drift = (self.clk - base_clk) - (tap.clk - base_tap)
        if abs(drift) > 1:
            raise AssertionError(
                f"TAP FAIL: {tap.name} stopped sampling: sampler_clk={self.clk - base_clk} "
                f"tap_clk={tap.clk - base_tap}"
            )

    # ---------------------------------------------------------------- mailbox
    def _mbx(self) -> list[_Rec]:
        """Outbound word stores (PR-OUT AW paired in order with its single W beat)."""
        self._tap_live(self.out_tap)
        aws = [b for b in self.out_tap.beats if b.ch == "aw"]
        ws = [b for b in self.out_tap.beats if b.ch == "w"]
        while len(self.recs) < min(len(aws), len(ws)):
            i = len(self.recs)
            aw, w = aws[i], ws[i]
            if aw.len != 0 or not w.last:
                raise AssertionError(f"outbound write {i} is not a single beat: {aw.fmt()}")
            # A 32-bit store leaves on the 64-bit port with its lane in the strobe.
            if w.strb not in (0x0F, 0xF0):
                raise AssertionError(f"outbound write {i} strobe 0x{w.strb:x} for {aw.fmt()}")
            lane = 1 if w.strb == 0xF0 else 0
            off = (aw.addr & ~7) + 4 * lane - MBX
            val = (w.data >> (32 * lane)) & 0xFFFF_FFFF
            self.recs.append(_Rec(i, self.clk, off, val))
        return self.recs

    async def _poll_rec(self, after: int, off: int, bound: int) -> _Rec | None:
        for _ in range(bound):
            for r in self._mbx()[after:]:
                if r.off == off:
                    return r
            await RisingEdge(cocotb.top.clk_i)
        return None

    async def _wait_rec(self, after: int, off: int, bound: int, what: str) -> _Rec:
        rec = await self._poll_rec(after, off, bound)
        if rec is None:
            raise AssertionError(
                f"{what}: no mailbox store at +0x{off:x} within {bound} clk_i cycles"
            )
        return rec

    def _fails_since(self, after: int) -> list[_Rec]:
        return [r for r in self._mbx()[after:] if r.off == OFF_FAIL]

    async def _wait_b_drain(self) -> None:
        for _ in range(B_BOUND):
            self._tap_live(self.out_tap)
            self._tap_live(self.rsp_tap)
            n_aw = sum(1 for b in self.out_tap.beats if b.ch == "aw")
            n_b = sum(1 for b in self.rsp_tap.beats if b.ch == "b")
            if n_b >= n_aw:
                return
            await RisingEdge(cocotb.top.clk_i)
        raise AssertionError(f"outbound write responses outstanding after {B_BOUND} cycles")

    # ---------------------------------------------------------------- resets
    async def _new_epoch(self, n_before: int) -> _Epoch:
        for _ in range(8):
            if len(self.epochs) > n_before:
                return self.epochs[-1]
            await RisingEdge(cocotb.top.clk_i)
        raise AssertionError("the sampler saw no reset assertion")

    async def _cold_pulse(self, during=None) -> tuple[_Epoch, int]:
        """Pulse rst_ni with clocks running; write the SRAM images once the SRAM reset
        zeroing that follows it is done.

        ``during`` runs while it is held.
        """
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        mark = len(self._mbx())
        n = len(self.epochs)
        dut.rst_ni.value = 0
        ep = await self._new_epoch(n)
        cocotb.start_soon(self._stage_sram_after_init())
        await ClockCycles(dut.clk_i, RST_HOLD)
        if during is not None:
            await during()
        dut.rst_ni.value = 1
        return ep, mark

    async def _quiet_point(self) -> None:
        """Wait for the next routine pass and its write response (core in the SRAM spin loop)."""
        rec = await self._wait_rec(len(self._mbx()), OFF_PASS, PASS_BOUND, "quiet point")
        self.last_pass = rec
        await self._wait_b_drain()
        await ClockCycles(cocotb.top.clk_i, QUIET)

    async def _cpu_reset(self, during=None) -> tuple[_Epoch, int]:
        """A wdt_rst_ni CPU reset at a quiet point; ``during`` runs while it is held."""
        dut = cocotb.top
        await self._quiet_point()
        await RisingEdge(dut.clk_i)
        mark = len(self._mbx())
        n = len(self.epochs)
        dut.wdt_rst_ni_i.value = 0
        ep = await self._new_epoch(n)
        await ClockCycles(dut.clk_i, RST_HOLD - 1)
        await RisingEdge(dut.clk_i)
        if during is not None:
            await during()
        dut.wdt_rst_ni_i.value = 1
        return ep, mark

    async def _entry(self, ep: _Epoch, mark: int, what: str) -> tuple[int | None, str, list]:
        """Wait for the tap rise, the first retirement and the marker of the run of ``ep``.

        Returns (first PC, marker name, entry words). The first retirement and the
        marker must fall within W_obs clk_i cycles of the tap rise.
        """
        dut = cocotb.top
        for _ in range(RISE_BOUND):
            if ep.rise_clk is not None:
                break
            await RisingEdge(dut.clk_i)
        else:
            raise AssertionError(f"{what}: sep_cpu_reset_n tap did not rise in {RISE_BOUND} cycles")
        while ep.first_retire is None and self.clk - ep.rise_clk < W_OBS:
            await RisingEdge(dut.clk_i)
        marker = None
        while self.clk - ep.rise_clk < W_OBS:
            marks = [r for r in self._mbx()[mark:] if r.off == OFF_MARK]
            if marks:
                marker = marks[0]
                break
            await RisingEdge(dut.clk_i)
        first_pc = ep.first_retire[1] if ep.first_retire else None
        if first_pc is None:
            raise AssertionError(
                f"{what}: CTRL-RUNREQ FAIL no instruction retired within {W_OBS} clk_i cycles "
                "of the sep_cpu_reset_n rise"
            )
        if marker is None:
            raise AssertionError(f"{what}: no marker store within {W_OBS} cycles of the tap rise")
        entry = []
        for off in OFF_ENTRY:
            r = await self._wait_rec(marker.seq + 1, off, PASS_BOUND, f"{what} entry word")
            entry.append(r.val)
        name = MARKER_NAME.get(marker.val, f"0x{marker.val:08x}")
        self.logger.info(
            "INFO-ENTRY LOG %s epoch=%d kind=%s rise_clk=%d first_retire_clk=%d first_pc=0x%08x "
            "marker=%s entry=%s",
            what,
            ep.idx,
            ep.kind,
            ep.rise_clk,
            ep.first_retire[0],
            first_pc,
            name,
            " ".join(f"0x{v:08x}" for v in entry),
        )
        return first_pc, name, entry

    # ---------------------------------------------------------------- grading
    def _fail(self, text: str) -> None:
        """Record a failure; the graded window closes first, so no bin samples after it."""
        close_graded_window(self.logger)
        self.failures.append(text)

    def _grade(self, chk: str, ok: bool, text: str) -> None:
        if ok:
            self.logger.info("%s PASS: %s", chk, text)
            self.n_checks += 1
        else:
            self.logger.error("%s FAIL: %s", chk, text)
            self._fail(f"{chk}: {text}")

    @staticmethod
    def _fetch_text(ep: _Epoch | _NdmWatch) -> str:
        if ep.first_ifu_ar is None:
            return "first_fetch=none"
        _c, addr, alen, asize = ep.first_ifu_ar
        h = "X" if addr is None else f"0x{addr:08x}"
        return (
            f"first_fetch={h} len={'X' if alen is None else alen} "
            f"size={'X' if asize is None else asize}"
        )

    @staticmethod
    def _fetch_covers(ep: _Epoch | _NdmWatch, vector: int) -> bool:
        """True when the first PR-IFU AR request after the tap rise reads ``vector``.

        The request covers the bytes [addr, addr + (len + 1) * 2**size); the
        instruction at ``vector`` is in that range.
        """
        if ep.first_ifu_ar is None or None in ep.first_ifu_ar:
            return False
        _c, addr, alen, asize = ep.first_ifu_ar
        return addr <= vector < addr + (alen + 1) * (1 << asize)

    def _grade_vector(
        self,
        chk: str,
        prefix: str,
        ep: _Epoch,
        pc,
        marker,
        exp_pc: int,
        exp_marker: str,
        probe_ok: bool = True,
        tdr_in_use: bool = False,
    ):
        """The first fetch request reads the vector; the first retirement and marker confirm it.

        ``probe_ok`` carries the positive probes of the leg; their values are in
        ``prefix``. ``tdr_in_use`` adds the probe that SEP core debug is
        permitted on the sample of the tap rise, the condition under which the
        CPU takes its vector from the TDR (cpu.adoc Reset Vector).
        """
        ok = probe_ok and self._fetch_covers(ep, exp_pc) and pc == exp_pc and marker == exp_marker
        if tdr_in_use:
            ok = ok and ep.dis_at_rise == 0
            prefix += f"dbg_disable_stap_sep_o_at_release={ep.dis_at_rise} "
        text = f"{prefix}{self._fetch_text(ep)} first_pc=0x{pc:08x} marker={marker}"
        if not ok:
            text += f" expected first_fetch covering 0x{exp_pc:08x} first_pc=0x{exp_pc:08x} marker={exp_marker}"
        self._grade(chk, ok, text)
        return ok

    async def _persist_passed(self, ok: bool) -> None:
        """Pulse the persistence pass label after a passing persistence check.

        ``cp_rstvec_persist`` holds the class of the latest CPU reset release
        and samples it only on this rise, so a failing leg and the redirect
        legs feed no cell.
        """
        if not ok:
            return
        set_rstvec_persist_pass(True, self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_rstvec_persist_pass(False, self.logger)

    # ---------------------------------------------------------------- legs
    async def _power_on(self, tap_reset: bool = True, load_tdr: bool = False) -> tuple[_Epoch, int]:
        """Step 4: the first cold reset; with ``tap_reset`` the power-on TAP reset, then
        ext_boot_seq_done_i d cycles after the TRST fall. ``load_tdr`` programs ``A1``
        before the TRST fall.

        Without ``tap_reset`` ext_boot_seq_done_i rises d cycles after the rst_ni
        release and jtag_trst_ni stays high.
        """
        dut = cocotb.top
        self.drive_idle_defaults(dut, cpu_run=True, rst_vec=0)
        dut.ext_boot_seq_done_i.value = 0
        for pin, val in (("jtag_tck_i", 0), ("jtag_tms_i", 1), ("jtag_tdi_i", 0)):
            getattr(dut, pin).value = val
        dut.jtag_trst_n_i.value = 1
        dut.jtag_bench_own_i.value = 1
        await self.assert_cold_reset(dut)
        await Timer(1, units="ns")
        self._set_pin(dut, "dbg_rstb_i", 0)
        self._stage_rom()
        cocotb.start_soon(self._stage_sram_after_init())
        self.start_clocks(dut)
        cocotb.start_soon(self._sampler())
        self._tap_started(self.out_tap)
        self._tap_started(self.rsp_tap)
        ep = await self._new_epoch(0)
        open_graded_window(TEST, self.logger)
        await ClockCycles(dut.clk_i, RST_HOLD)
        dut.rst_ni.value = 1
        self._set_pin(dut, "dbg_rstb_i", 1)
        if tap_reset:
            await self._power_on_tap_reset(load_tdr)
        await ClockCycles(dut.clk_i, self.d)
        dut.ext_boot_seq_done_i.value = 1
        return ep, 0

    async def _power_on_tap_reset(self, load_tdr: bool) -> None:
        """Reset the core TAP while ext_boot_seq_done_i holds the CPU in reset.

        The TAP reset is ``jtag_trst_ni`` ANDed with a hold that stays asserted
        while ``dbg_disable_o.stap_sep`` is 1 and releases on the second
        ``jtag_tck_i`` rise after it falls
        (``doc/programmer/src/dtp-programming.adoc:614-616``). Fuse sense and the
        debug level do not wait for ext_boot_seq_done_i; the CPU reset does. So the
        leaf waits for the level to read 0 with the CPU reset still low and gives two
        TMS-high TCK rises, which release the hold. With ``load_tdr`` it shifts
        ``A1`` into the TDR and scans the TDR again; a capture other than ``A1``
        fails the leaf (CTRL-POWERON-TDR). It then takes ``jtag_trst_ni`` from 1 to 0, which
        resets the TAP and the TDR. TRST stays low through the first cold reset.
        """
        dut = cocotb.top
        dis = cpu = None
        for n in range(RISE_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            dis = self._rd_or_none(dut.dbg_disable_stap_sep_o)
            cpu = self._rd_or_none(dut.sep_cpu_reset_n_o)
            if cpu != 0 or dis == 0:
                break
        if dis != 0 or cpu != 0:
            raise AssertionError(
                f"power-on TAP reset: dbg_disable_stap_sep_o={dis} sep_cpu_reset_n_o={cpu} "
                f"after {n + 1} clk_i cycles with ext_boot_seq_done_i=0 (expect 0 and 0)"
            )
        await FallingEdge(dut.clk_i)
        half = self.tck_period_ps // 2
        for _ in range(TAP_HOLD_TCK_RISES):
            await Timer(half, units="ps")
            dut.jtag_tck_i.value = 1
            await Timer(half, units="ps")
            dut.jtag_tck_i.value = 0
        await Timer(half, units="ps")
        if load_tdr:
            from env.sep_jtag_dmi import RSTVEC_BITS

            self._make_dmi()
            await self._program(self.a1)
            cap = await self.dmi.shift_dr_known(self.a1, RSTVEC_BITS, "power-on TDR read")
            line = f"ext_boot_seq_done_i=0 capture=0x{cap:08x} expect=0x{self.a1:08x}"
            if cap != self.a1:
                self.logger.error("CTRL-MISSING POWERON-TDR: %s", line)
                raise AssertionError(f"CTRL-MISSING POWERON-TDR: {line}")
            self.logger.info("CTRL-POWERON-TDR: %s", line)
            await FallingEdge(dut.clk_i)
            self.tapw = _TapWatch()
        dut.jtag_trst_n_i.value = 0
        if load_tdr:
            self.dmi.tap.sync_model(OcahJtagState.TEST_LOGIC_RESET)
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        cpu = self._rd_or_none(dut.sep_cpu_reset_n_o)
        trst = self._rd_or_none(dut.jtag_trst_n_i)
        if cpu != 0:
            raise AssertionError(
                f"power-on TAP reset: sep_cpu_reset_n_o={cpu} at the TRST fall (expect 0)"
            )
        self.logger.info(
            "INFO-TAP power-on TAP reset: dbg_disable_stap_sep_o=0 after %d clk_i cycles, "
            "tms_high_tck_rises=%d, jtag_trst_ni=%s, sep_cpu_reset_n=0 ext_boot_seq_done_i=0",
            n + 1,
            TAP_HOLD_TCK_RISES,
            trst,
        )
        await FallingEdge(dut.clk_i)

    def _grade_default(self, label: str, via: str, ep: _Epoch, pc, marker) -> None:
        """CHK-RSTVEC-DEFAULT with the TAP pins of this cold reset as its probe."""
        tw, self.tapw = self.tapw, None
        pins = tw.idle_text() if via == "IDLE" else f"tdr_before=0x{self.a1:08x} {tw.text()}"
        self._grade_vector(
            "CHK-RSTVEC-DEFAULT",
            f"reset={label} via={via} {pins} ",
            ep,
            pc,
            marker,
            DEFAULT_RESET_PC,
            "M_ROM",
            tw.ok(via),
            tdr_in_use=True,
        )

    async def _run_req_leg(self, ep: _Epoch, mark: int, d: int, label: str, via: str) -> None:
        pc, marker, _ = await self._entry(ep, mark, label)
        while self.clk - ep.rise_clk < W_OBS:
            await RisingEdge(cocotb.top.clk_i)
        self.logger.info(
            "CTRL-RUNREQ: run_req=%d d=%d first_pc=0x%08x retired_in_window=%d window=%d",
            self.rd(cocotb.top.mpc_reset_run_req),
            d,
            pc,
            ep.retired_in_window,
            W_OBS,
        )
        self._grade_default(label, via, ep, pc, marker)

    async def _run_req0_leg(self) -> None:
        """CHK-RUNREQ0-HALT: one cold reset with run request 0, after every other leg.

        The EL2 PRM (cpu.adoc:23; Multi-Core Debug Control and Status Signals)
        states that ``mpc_reset_run_req`` 0 starts the core in Debug Mode
        halted, so no instruction retires in the W_obs window after the tap
        rise. No spec states the instruction fetch of a halted core, so the
        PR-IFU request cycles are logged (INFO-RUNREQ0-FETCH). The epoch is
        marked, so the two checks that need a fetch per epoch do not need one
        here. The run request returns to 1 after the window.
        """
        dut = cocotb.top
        self._stop = False
        cocotb.start_soon(self._sampler())
        dut.mpc_reset_run_req.value = 0
        # No mailbox read here: the PR-OUT tap samples across the sampler
        # restart, so its liveness count does not match the sampler's.
        await RisingEdge(dut.clk_i)
        n = len(self.epochs)
        dut.rst_ni.value = 0
        ep = await self._new_epoch(n)
        ep.run_req0 = True
        cocotb.start_soon(self._stage_sram_after_init())
        await ClockCycles(dut.clk_i, RST_HOLD)
        dut.rst_ni.value = 1
        for _ in range(RISE_BOUND):
            if ep.rise_clk is not None:
                break
            await RisingEdge(dut.clk_i)
        if ep.rise_clk is not None:
            while self.clk - ep.rise_clk < W_OBS:
                await RisingEdge(dut.clk_i)
        run_req = self._rd_or_none(dut.mpc_reset_run_req)
        self._grade(
            "CHK-RUNREQ0-HALT",
            ep.rise_clk is not None and ep.retired_in_window == 0 and run_req == 0,
            f"run_req={run_req} retired_in_window={ep.retired_in_window} window={W_OBS} "
            f"rise={'none' if ep.rise_clk is None else 'seen'}",
        )
        self.logger.info("INFO-RUNREQ0-FETCH ifu_req_clk=%d window=%d", ep.ifu_req_in_window, W_OBS)
        dut.mpc_reset_run_req.value = 1
        self._stop = True
        await ClockCycles(dut.clk_i, 2)

    async def _tap_reset(self, via: str) -> _TapWatch:
        """Apply the TAP reset; return the TRST and TMS-high TCK counts sampled at the pins."""
        if via != "TRST":
            # Leave Test-Logic-Reset first (a TRST leaves the TAP there), so the
            # five TMS-high clocks make a real Test-Logic-Reset entry.
            await self.dmi.tap.step_tms(0)
        self.tapw = _TapWatch()
        if via == "TRST":
            await self.dmi.trst_pulse(tck_cycles=self.trst_tck, tms=0)
        else:
            await self.dmi.tlr()
        await RisingEdge(cocotb.top.clk_i)
        tw, self.tapw = self.tapw, None
        return tw

    async def _program(self, vector: int) -> None:
        cap = await self.dmi.shift_rstvec(vector)
        self.logger.info(
            "INFO-TDR-SHIFT IR=0x18 vector=0x%08x (capture 0x%08x not graded)", vector, cap
        )

    async def _tap_then_cpu_reset(self, via: str, tdr: str) -> None:
        """Step 7: a TAP reset, then a CPU reset; the core starts at the ROM base.

        Test-Logic-Reset leg: the instruction is 0x18 before the TAP reset, and a
        32-bit DR shift of A1 follows it while the CPU is held in reset, the
        condition under which cpu.adoc (Reset Vector) states that a TDR shift
        redirects the fetch (step 8 is the control: the same shift under IR
        0x18 redirects to A1). Test-Logic-Reset restores the default
        instruction, so that shift does not reach the TDR and the core starts at
        the ROM base. A TAP that keeps 0x18 loads A1 and the core starts at A1.
        CTRL-TAPRST-IR: before the Test-Logic-Reset, a 32-bit DR scan under the
        IR 0x18 shift shifts in the ROM base and captures the ROM base, the TDR
        content after the TRST leg. A scan through BYPASS or IDCODE captures a
        different word, so the line shows that 0x18 is selected as the reset
        starts. The scan writes the value the TDR already holds.
        CTRL-TAPRST-SCAN: the A1 shift after the Test-Logic-Reset shows at least
        32 TCK rises on the pins while wdt_rst_ni is low, and its capture is not
        the ROM base that a scan of the TDR returns, so a skipped scan, or one
        that still reaches the TDR, fails.
        """
        from env.sep_jtag_dmi import IR_RSTVEC, IR_WIDTH, RSTVEC_BITS

        await self._quiet_point()
        extra = ""
        during = None
        ir_ok = True
        if via == "TLR":
            await self.dmi.tap.step_tms(0)
            await self.dmi.tap.shift_ir(IR_RSTVEC, IR_WIDTH, back_to_rti=False)
            cap = await self.dmi.shift_dr_known(DEFAULT_RESET_PC, RSTVEC_BITS, "rstvec TLR scan")
            ir_ok = cap == DEFAULT_RESET_PC
            line = (
                f"ir=0x{IR_RSTVEC:02x} dr_in=0x{DEFAULT_RESET_PC:08x} capture=0x{cap:08x} "
                f"expect=0x{DEFAULT_RESET_PC:08x}"
            )
            tag = "CTRL-TAPRST-IR" if ir_ok else "CTRL-MISSING TAPRST-IR"
            self.logger.info("%s: %s", tag, line)
            if not ir_ok:
                self._fail(f"{tag}: {line}")
        tw = await self._tap_reset(via)
        extra = tw.text() + " "
        scan: dict = {}
        scan_ok = True
        if via == "TLR":

            async def _stage() -> None:
                self._stage_sram()
                self.tapw = _TapWatch()
                scan["cap"] = await self.dmi.shift_dr_known(
                    self.a1, RSTVEC_BITS, "rstvec staging scan"
                )
                await RisingEdge(cocotb.top.clk_i)
                scan["tck"] = self.tapw.tck_rises
                scan["rst"] = self._rd_or_none(cocotb.top.wdt_rst_ni_i)
                self.tapw = None

            during = _stage
        ep, mark = await self._cpu_reset(during)
        if via == "TLR":
            scan_ok = (
                scan.get("tck", 0) >= RSTVEC_BITS
                and scan.get("rst") == 0
                and scan.get("cap", DEFAULT_RESET_PC) != DEFAULT_RESET_PC
            )
            line = (
                f"dr_in=0x{self.a1:08x} tck_rises={scan.get('tck', 0)} "
                f"wdt_rst_ni={scan.get('rst')} capture=0x{scan.get('cap', 0):08x} "
                f"expect=tck_rises>={RSTVEC_BITS},wdt_rst_ni=0,capture!=0x{DEFAULT_RESET_PC:08x}"
            )
            tag = "CTRL-TAPRST-SCAN" if scan_ok else "CTRL-MISSING TAPRST-SCAN"
            self.logger.info("%s: %s", tag, line)
            if not scan_ok:
                self._fail(f"{tag}: {line}")
            extra += (
                f"ir_before=0x{IR_RSTVEC:02x} ir_capture=0x{cap:08x} "
                f"dr_after_capture=0x{scan.get('cap', 0):08x} "
                f"dr_after_tck_rises={scan.get('tck', 0)} "
            )
        pc, marker, _ = await self._entry(ep, mark, f"step7 {via}")
        self._grade_vector(
            "CHK-RSTVEC-TAPRST",
            f"via={via} tdr={tdr} {extra}",
            ep,
            pc,
            marker,
            DEFAULT_RESET_PC,
            "M_ROM",
            tw.ok(via) and ir_ok and scan_ok,
            tdr_in_use=True,
        )

    async def _program_wide(self, vector: int) -> tuple[bool, str]:
        """A 64-bit shift through IR 0x18: bits 31:0 are ~``vector``, bits 63:32 ``vector``.

        The TDR is 32 bits long (cpu.adoc:322) and keeps the last bits shifted in,
        which hold ``vector[31:1]``; the following CPU reset grades that vector
        (CHK-RSTVEC). A 32-bit register returns the head word as the last 32 TDO
        bits. Returns whether it did, and the text of the two words, for the
        CHK-RSTVEC line. INFO-RSTVEC-SHIFT also logs the smallest TDR length that
        the TDO samples fit.
        """
        from env.sep_jtag_dmi import IR_RSTVEC, IR_WIDTH, RSTVEC_BITS

        bits = 2 * RSTVEC_BITS
        head = ~vector & 0xFFFF_FFFF
        scan = (vector << RSTVEC_BITS) | head
        await self.dmi.tap.shift_ir(IR_RSTVEC, IR_WIDTH, back_to_rti=False)
        cap = await self.dmi.shift_dr_known(scan, bits, "rstvec length scan")
        tail = cap >> RSTVEC_BITS
        # A TDR of length n returns TDI bit k - n on TDO bit k, for k >= n.
        fit = next(
            (n for n in range(1, bits) if ((cap >> n) ^ scan) & ((1 << (bits - n)) - 1) == 0),
            None,
        )
        self.logger.info(
            "INFO-RSTVEC-SHIFT: IR=0x%02x bits=%d tdi_head=0x%08x tdo_tail=0x%08x "
            "tail_eq_head=%d tdr_len_fit=%s vector=0x%08x (tail_eq_head graded in CHK-RSTVEC)",
            IR_RSTVEC,
            bits,
            head,
            tail,
            int(tail == head),
            "none" if fit is None else str(fit),
            vector,
        )
        ok = tail == head
        return ok, f"tdi_head=0x{head:08x} tdo_tail=0x{tail:08x} tail_eq_head={int(ok)} "

    async def _dbg_pulse(self, width: int) -> None:
        """Drive dbg_rstb_i low for ``width`` clk_i cycles, then high."""
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        self._set_pin(dut, "dbg_rstb_i", 0)
        await ClockCycles(dut.clk_i, width)
        self._set_pin(dut, "dbg_rstb_i", 1)

    async def _dmactive(self) -> tuple[int, int]:
        """Read ``dmcontrol`` over the DMI; return (``dmactive``, the whole word)."""
        from env.sep_jtag_dmi import DM_DMCONTROL, DMCONTROL_DMACTIVE

        word = await self.dmi.dmi_read(DM_DMCONTROL)
        return int(bool(word & DMCONTROL_DMACTIVE)), word

    async def _persist_dbg_leg(self) -> None:
        """A dbg_rstb_i pulse at a quiet point, then a wdt_rst_ni CPU reset; the TDR keeps A1.

        Reach probe: ``dmcontrol.dmactive`` is written 1 over the DMI before the
        pulse and read before and after it. A dead debug path also reads 0, so
        the leg then writes ``dmactive`` 1, reads it back as 1, writes 0 and
        reads it back as 0. A pulse that reaches the debug
        module returns ``dmactive`` to its reset value 0 (RISC-V External Debug
        Support 0.13.2, ``dmcontrol``, which the EL2 PRM cited at cpu.adoc:23
        names as the debug specification of the core). The DMI accesses run with
        ``dmi_core_enable_i`` at 1 and finish before the CPU reset.
        """
        from env.sep_jtag_dmi import DM_DMCONTROL, DMCONTROL_DMACTIVE

        dut = cocotb.top
        dut.dmi_core_enable_i.value = 1
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        dm_before, word_before = await self._dmactive()
        await self._quiet_point()
        set_rstvec_persist_pass(False, self.logger)
        self.leg = _LegWatch()
        await self._dbg_pulse(self.dbg_w)
        dm_after, word_after = await self._dmactive()
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        dm_control, _ = await self._dmactive()
        await self.dmi.dmi_write(DM_DMCONTROL, 0)
        dm_restored, _ = await self._dmactive()
        dut.dmi_core_enable_i.value = 0
        ep, mark = await self._cpu_reset()
        pc, marker, _ = await self._entry(ep, mark, "persist dbg")
        lw, self.leg = self.leg, None
        # The sampler reads the pin on the clk_i edge of each write, so the run
        # is the drawn width, or one more when the release lands after the read.
        probe_ok = (
            self.dbg_w <= lw.dbg_run <= self.dbg_w + 1
            and lw.dbg_low == lw.dbg_run
            and lw.trst_low == 0
            and ep.kind == "cpu"
            and ep.tap_low > 0
            and dm_before == 1
            and dm_after == 0
            and dm_control == 1
            and dm_restored == 0
        )
        ok = self._grade_vector(
            "CHK-RSTVEC-PERSIST-DBG",
            f"dbg_width={self.dbg_w} dbg_rstb_low_run={lw.dbg_run} dbg_rstb_low={lw.dbg_low} "
            f"trst_low={lw.trst_low} samples={lw.samples} kind={ep.kind} "
            f"cpu_tap_low={ep.tap_low} dmactive_before={dm_before} dmactive_after={dm_after} "
            f"dmactive_control={dm_control} dmactive_restored={dm_restored} "
            f"(exp 1/0/1/0; dmcontrol 0x{word_before:08x}/0x{word_after:08x} logged) ",
            ep,
            pc,
            marker,
            self.a1,
            "M1",
            probe_ok,
            tdr_in_use=True,
        )
        await self._persist_passed(ok)

    async def _cold_clear_leg(self) -> None:
        """An rst_ni cold reset at a quiet point clears the TDR; then A1 is written again."""
        dut = cocotb.top
        await self._quiet_point()
        self.leg = _LegWatch()
        ep, mark = await self._cold_pulse()
        pc, marker, _ = await self._entry(ep, mark, "cold clear")
        lw, self.leg = self.leg, None
        await ReadOnly()
        sense_after = self._rd_or_none(dut.sep_fuse_sense_done_o)
        await RisingEdge(dut.clk_i)
        probe_ok = (
            ep.kind == "cold"
            and ep.tap_low > 0
            and lw.trst_low == 0
            and lw.dbg_low == 0
            and ep.sense_low > 0
            and sense_after == 1
        )
        self._grade_vector(
            "CHK-RSTVEC-COLD-CLEAR",
            f"kind={ep.kind} cpu_tap_low={ep.tap_low} trst_low={lw.trst_low} "
            f"dbg_rstb_low={lw.dbg_low} samples={lw.samples} tdr_before=0x{self.a1:08x} "
            f"sense=real sense_done_low={ep.sense_low} sense_done_after={sense_after} ",
            ep,
            pc,
            marker,
            DEFAULT_RESET_PC,
            "M_ROM",
            probe_ok,
            tdr_in_use=True,
        )
        # A cold reset also resets the TAP state and the instruction register:
        # the debugger initializes the TAP again with five TMS-high TCK cycles
        # and writes the TDR again (doc/programmer/src/dtp-programming.adoc,
        # SEP Reset Vector Redirect). The later legs start from A1.
        await self.dmi.tlr()

        async def _arm_a1() -> None:
            await self._program(self.a1)

        ep, mark = await self._cpu_reset(_arm_a1)
        pc, marker, _ = await self._entry(ep, mark, "re-arm A1")
        armed = (pc, marker, ep.dis_at_rise) == (self.a1, "M1", 0) and self._fetch_covers(
            ep, self.a1
        )
        if not armed:
            self._fail(
                f"cold re-arm precondition: {self._fetch_text(ep)} first_pc=0x{pc:08x} "
                f"marker={marker} dbg_disable_stap_sep_o_at_release={ep.dis_at_rise}, "
                f"expected 0x{self.a1:08x} M1 0"
            )
        self.logger.info(
            "%s: vector=0x%08x first_pc=0x%08x marker=%s dbg_disable_stap_sep_o_at_release=%s",
            "CTRL-TDR-REARM" if armed else "CTRL-MISSING TDR-REARM",
            self.a1,
            pc,
            marker,
            ep.dis_at_rise,
        )

    async def _scope_leg(self, via: str, tdr: str, cur_mark: int) -> int:
        """Step 11 sub-leg: retention across a TAP reset, then the CPU reset."""
        dut = cocotb.top
        start = await self._wait_rec(cur_mark, OFF_PASS, PASS_BOUND, f"scope {via} start")
        probe0 = self.rd(dut.scratch_cold_probe_o, mask=0xFFFF_FFFF)
        self.logger.info(
            "INFO-TRST-SCOPE LOG via=%s tdr=%s start_pass=%d scratch_cold_probe0=0x%08x",
            via,
            tdr,
            start.val,
            probe0,
        )
        self.scope = _Scope()
        tw = await self._tap_reset(via)
        end = len(self._mbx())
        p1 = await self._wait_rec(end, OFF_PASS, PASS_BOUND, f"scope {via} pass 1")
        p2 = await self._wait_rec(p1.seq + 1, OFF_PASS, PASS_BOUND, f"scope {via} pass 2")
        scope, self.scope = self.scope, None
        probe1 = self.rd(dut.scratch_cold_probe_o, mask=0xFFFF_FFFF)
        fails = self._fails_since(start.seq)
        bad_mask = 0
        for f in fails:
            bad_mask |= f.val & 0xF
        retained = 4 - bin(bad_mask).count("1")
        ep, mark = await self._cpu_reset()
        pc, marker, entry = await self._entry(ep, mark, f"scope {via}")
        self._grade_vector(
            "CHK-RSTVEC-TAPRST",
            f"via={via} tdr={tdr} {tw.text()} ",
            ep,
            pc,
            marker,
            DEFAULT_RESET_PC,
            "M_ROM",
            tw.ok(via),
            tdr_in_use=True,
        )
        warm_cleared = int(entry[1] == WARM_RESET and entry[0] == V_COLD and ep.tap_low > 0)
        sense_ok = scope.sense_low == 0 and self.control_sense_low > 0
        sense_text = (
            f" sense=real sep_fuse_sense_done_low={scope.sense_low} "
            f"control_cold_sense_done_low={self.control_sense_low}"
        )
        ok = (
            scope.sep_low == 0
            and scope.cpu_low == 0
            and not fails
            and p2.val > p1.val > start.val
            and probe0 == probe1 == V_COLD
            and warm_cleared == 1
            and self.control_sep_low > 0
            and sense_ok
            and tw.ok(via)
        )
        self._grade(
            "CHK-TRST-SCOPE",
            ok,
            f"via={via} tdr={tdr} {tw.text()} sep_reset_n_low={scope.sep_low} "
            f"sep_cpu_reset_n_low={scope.cpu_low} regs_retained={retained}/4 "
            f"control_warm_cleared={warm_cleared} samples={scope.samples} "
            f"passes={start.val}->{p1.val}->{p2.val} probe0=0x{probe0:08x}->0x{probe1:08x} "
            f"entry_cold=0x{entry[0]:08x} entry_warm=0x{entry[1]:08x} "
            f"cpu_tap_low={ep.tap_low} control_sep_reset_low={self.control_sep_low}"
            f"{sense_text}",
        )
        return mark

    async def _ndmreset_leg(self, tdr: str, vector: int, marker_name: str) -> int:
        """A ``dmcontrol.ndmreset`` pulse at a quiet point: the hart restarts, the DM stays active.

        ``dmactive`` is written 1 first, because the ``ndmreset`` bit is held in
        reset while ``dmactive`` is 0. The watch opens before the quiet point,
        so its ``pre`` phase holds routine retirements. ``dmactive`` is read
        while ``ndmreset`` is 1. The ``held`` phase lasts through that read and
        the clear write, up to the clock of the clear write's ``dmcontrol``
        strobe on ``dmi_req_probe_o``; the sampler then opens ``release``.
        The leg grades through ``_grade`` and does not raise on a missing
        restart; a DMI error raises, as in the other legs.

        ``vector`` is the value that the TDR holds, and ``marker_name`` the marker
        of the code there. Returns the mailbox index after the restart marker, so
        a wait from it cannot take a record of the run before the pulse.
        """
        from env.sep_jtag_dmi import DM_DMCONTROL, DMCONTROL_DMACTIVE, DMCONTROL_NDMRESET

        dut = cocotb.top
        where = f"tdr={tdr} vector=0x{vector:08x}"
        programmed = vector != DEFAULT_RESET_PC
        dis_before = await self._dbg_disable() if programmed else None
        dut.dmi_core_enable_i.value = 1
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        dm_pre, word_pre = await self._dmactive()
        nw = self.ndm = _NdmWatch()
        await self._quiet_point()
        before = self.last_pass
        mark = len(self._mbx())
        nw.phase = "set"
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        nw.phase = "held"
        dm_held, word_held = await self._dmactive()
        nw.clear_sent = True
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        dm_after, word_after = await self._dmactive()
        dut.dmi_core_enable_i.value = 0
        t0 = self.clk
        marker = None
        while self.clk - t0 < W_OBS:
            if nw.first_retire is not None:
                marker = next((r for r in self._mbx()[mark:] if r.off == OFF_MARK), None)
                if marker is not None:
                    break
            await RisingEdge(dut.clk_i)
        entry: list[int | None] = [None] * len(OFF_ENTRY)
        if marker is not None:
            for k, off in enumerate(OFF_ENTRY):
                r = await self._poll_rec(marker.seq + 1, off, PASS_BOUND)
                entry[k] = None if r is None else r.val
        self.ndm = None
        if programmed:
            dis_after = await self._dbg_disable()
            line = (
                f"{where} dbg_disable_stap_sep_o before={dis_before} after_restart={dis_after} "
                "(expect 0 and 0: cpu.adoc Reset Vector, the CPU uses the TDR only while SEP "
                "core debug is permitted)"
            )
            opened = (dis_before, dis_after) == (0, 0)
            tag = "CTRL-NDMRESET-DBG-OPEN" if opened else "CTRL-MISSING NDMRESET-DBG-OPEN"
            self.logger.info("%s: %s", tag, line)
            if not opened:
                self._fail(f"{tag}: {line}")

        set_ok = bool(word_held & DMCONTROL_NDMRESET) and not word_after & DMCONTROL_NDMRESET
        line = (
            f"{where} dmcontrol pre=0x{word_pre:08x} held=0x{word_held:08x} after=0x{word_after:08x} "
            f"ndmreset held={int(bool(word_held & DMCONTROL_NDMRESET))} "
            f"after={int(bool(word_after & DMCONTROL_NDMRESET))} expect held=1 after=0"
        )
        tag = "CTRL-NDMRESET-SET" if set_ok else "CTRL-MISSING NDMRESET-SET"
        self.logger.info("%s: %s", tag, line)
        if not set_ok:
            self._fail(f"{tag}: {line}")
        self._grade(
            "CHK-NDMRESET-DM",
            dm_held == 1 and dm_after == 1,
            f"{where} dmactive_pre={dm_pre} dmactive_held={dm_held} dmactive_after={dm_after} (exp 1/1)",
        )

        pc = None if nw.first_retire is None else nw.first_retire[1]
        name = None if marker is None else MARKER_NAME.get(marker.val, f"0x{marker.val:08x}")
        ok = (
            nw.pre_retire > 0
            and nw.held_clk > 0
            and nw.release_clk is not None
            and not nw.held_retire
            and self._fetch_covers(nw, vector)
            and pc == vector
            and name == marker_name
        )
        lat = (
            "none"
            if nw.first_retire is None or nw.release_clk is None
            else str(nw.first_retire[0] - nw.release_clk)
        )
        text = (
            f"{where} pre_retire={nw.pre_retire} held_clk={nw.held_clk} "
            f"held_clear_clk={nw.held_clear_clk} held_end=dmcontrol_wr "
            f"clear_wr_seen={int(nw.release_clk is not None)} "
            f"held_retire={len(nw.held_retire)} first_held={nw.held_retire[:4]} "
            f"{self._fetch_text(nw)} first_pc={'none' if pc is None else f'0x{pc:08x}'} "
            f"marker={name or 'none'} retire_after_release_clk={lat} window={W_OBS}"
        )
        if not ok:
            text += (
                f" expected pre_retire>0 held_clk>0 clear_wr_seen=1 held_retire=0 first_fetch covering "
                f"0x{vector:08x} first_pc=0x{vector:08x} marker={marker_name}"
            )
        self._grade("CHK-NDMRESET-RESTART", ok, text)
        self.logger.info(
            "INFO-NDMRESET %s held_ifu_req_clk=%d (logged)",
            where,
            nw.held_fetch,
        )

        def h(v):
            return "none" if v is None else f"0x{v:08x}"

        resets = (
            _COLD.reset("SCRATCH_0_"),
            _WARM.reset("SCRATCH_0_"),
            _WDT.reset("WKUP_THOLD_LO"),
            _CPU_CTRL.reset("SEP_SW_DEBUG"),
        )
        regs = " ".join(
            f"{n}={h(v)}->{h(a)}(rdl_reset={h(rv & 0xFFFF_FFFF)})"
            for (n, _a, _m, v), a, rv in zip(ARMED, entry, resets)
        )
        before_txt = "none" if before is None else before.val
        armed_ok = before is not None and all(
            v != rv & 0xFFFF_FFFF for (_n, _a, _m, v), rv in zip(ARMED, resets)
        )
        tag = "CTRL-NDMRESET-SCOPE-ARMED" if armed_ok else "CTRL-MISSING NDMRESET-SCOPE-ARMED"
        self.logger.info("%s: %s before_pass=%s %s", tag, where, before_txt, regs)
        if not armed_ok:
            self._fail(f"{tag}: {where} before_pass={before_txt} {regs}")
        self._grade(
            "CHK-NDMRESET-SCOPE",
            marker is not None
            and all(a == v for (_n, _a, _m, v), a in zip(ARMED, entry))
            and nw.sep_rst[0] > 0
            and nw.sep_rst[1:] == [0, 0]
            and nw.held_clk > 0
            and nw.held_cpu_tap_low == nw.held_cpu_tap_x == 0,
            f"{where} marker={name or 'none'} {regs} sep_reset_n_clk={nw.sep_rst[0]} "
            f"sep_reset_n_low={nw.sep_rst[1]} sep_reset_n_x={nw.sep_rst[2]} "
            f"held_clk={nw.held_clk} held_sep_cpu_reset_n_low={nw.held_cpu_tap_low} "
            f"held_sep_cpu_reset_n_x={nw.held_cpu_tap_x} "
            f"expect entry=written sep_reset_n=1 held sep_cpu_reset_n=1 ({NDM_SCOPE_CITE})",
        )
        self.ndm_places.append(tdr)
        return len(self._mbx()) if marker is None else marker.seq + 1

    async def _dbg_disable(self) -> int | None:
        """``dbg_disable_stap_sep_o`` on a settled ``clk_i`` edge; None when not 0 or 1."""
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        dis = self._rd_or_none(dut.dbg_disable_stap_sep_o)
        await RisingEdge(dut.clk_i)
        return dis

    def _grade_dbg_attr(self) -> None:
        """CHK-DBG-AX*: every debug-master AW and AR beat of the system-bus leg, per field."""
        tap = self.attr_tap
        for chk, fld, width, aw, ar in DBG_ATTR:
            for ch, exp in (("aw", aw), ("ar", ar)):
                if tap is None:
                    fails = [f"{chk} FAIL: master=debug ch={ch} field={fld} tap not started"]
                    self.logger.error(fails[0])
                else:
                    try:
                        fails = check_axfield(
                            self.logger,
                            chk,
                            tap,
                            "debug",
                            ch,
                            fld,
                            exp,
                            width,
                            DBG_ATTR_CITE,
                            expect_count=len(SBA_ACCESSES)
                            if ch == "aw"
                            else 2 * len(SBA_ACCESSES) + len(SB64_READS),
                        )
                    except AssertionError as exc:
                        fails = [f"{chk} FAIL: master=debug ch={ch} field={fld} {exc}"]
                        self.logger.error(fails[0])
                # check_axfield logs every PASS and FAIL line; this collects them.
                if fails:
                    self._fail("; ".join(fails))
                else:
                    self.n_checks += 1

    def _grade_tdoen(self) -> None:
        """CHK-TDOEN-SHIFT and CHK-TDOEN-IDLE from the TDO-enable tally."""
        t = self.tdoen
        if t is None:
            self._grade("CHK-TDOEN-SHIFT", False, "TDO-enable tally not installed")
            self._grade("CHK-TDOEN-IDLE", False, "TDO-enable tally not installed")
            return
        zero = [0, 0, 0]
        dr = t.counts.get(OcahJtagState.SHIFT_DR.name, zero)
        ir = t.counts.get(OcahJtagState.SHIFT_IR.name, zero)
        ok = dr[1] > 0 and ir[1] > 0 and not (dr[0] or dr[2] or ir[0] or ir[2]) and not t.errors
        self._grade(
            "CHK-TDOEN-SHIFT",
            ok,
            f"shift_dr samples={sum(dr)} en1={dr[1]} en0={dr[0]} enx={dr[2]} "
            f"shift_ir samples={sum(ir)} en1={ir[1]} en0={ir[0]} enx={ir[2]} "
            f"first_bad={t.shift_bad} errors={t.errors} expect=1 at every shift sample, "
            "both counts non-zero (port_table.adoc:32-33, jtag_intf_unit/doc/index.adoc:26)",
        )
        shift = {s.name for s in _TdoEnTally.SHIFT}
        idle = {s: c for s, c in t.counts.items() if s not in shift}
        en0, en1, enx = (sum(c[k] for c in idle.values()) for k in range(3))
        unseen = [s.name for s in _TdoEnTally.IDLE if s.name not in idle]
        self._grade(
            "CHK-TDOEN-IDLE",
            en0 > 0 and not (en1 or enx or unseen or t.errors),
            f"samples={en0 + en1 + enx} en1={en1} en0={en0} enx={enx} "
            + (
                " ".join(f"{s}:en0={c[0]},en1={c[1]},enx={c[2]}" for s, c in sorted(idle.items()))
                or "-"
            )
            + f" unseen={unseen} first_bad={t.idle_bad} errors={t.errors} expect=0 at every sample "
            "outside Shift-DR and Shift-IR, every state of a scan sampled "
            "(port_table.adoc:32-33, jtag_intf_unit/doc/index.adoc:26)",
        )

    # ---------------------------------------------------------------- scenario
    async def run_scenario(self) -> None:
        self.clk = 0
        self._stop = False
        self.epochs: list[_Epoch] = []
        # PR-IFU AR handshakes: ARCACHE value -> count, and the first mismatches.
        self.ifu_ar_cache: dict[int | None, int] = {}
        self.ifu_ar_bad: list[tuple] = []
        self.scope: _Scope | None = None
        self.tapw: _TapWatch | None = None
        self.leg: _LegWatch | None = None
        self.recs: list[_Rec] = []
        self.failures: list[str] = []
        self.n_checks = 0
        self.last_pass = None
        self.ndm: _NdmWatch | None = None
        self.tdoen: _TdoEnTally | None = None
        self.attr_tap: SepFabricTap | None = None
        self.out_tap = SepFabricTap("PR-OUT")
        self.rsp_tap = SepFabricTap("PR-OUT-RSP")
        self.tap_base: dict[str, tuple[int, int]] = {}
        self._fuse_mode()
        self._draw()
        self.st_rows: list[dict] = []
        self.sb64_rows: list[dict] = []
        self.st_errors: list[str] = []
        wdt_store = cocotb.plusargs.get("sep_reset_entry_leg", "") == WDT_STORE_LEG
        self.store_accesses = CPU_ACCESSES if wdt_store else ()
        if wdt_store:
            self.required_evidence = (
                "CHK-WDT-STORE-RESP",
                "CHK-WDT-SB64-READ",
                "CHK-STORE-NO-ERR-NMI",
            )
            try:
                await self._wdt_store_steps()
            except BaseException:
                close_graded_window(self.logger)
                raise
            self._grade_store_resp()
            self._grade_no_err_nmi()
            if self.failures:
                raise AssertionError("; ".join(self.failures))
            self.result_pass(TEST, self.random_seed(), self.n_checks)
            return
        self.required_evidence = (
            "CHK-RSTVEC-DEFAULT",
            "CHK-NO-EARLY-RETIRE",
            "CHK-NO-EARLY-FETCH",
            "CHK-IFU-AXCACHE",
            "CHK-RSTVEC",
            "CHK-RSTVEC-PERSIST",
            "CHK-RSTVEC-PERSIST-DBG",
            "CHK-RSTVEC-COLD-CLEAR",
            "CHK-RSTVEC-TAPRST",
            "CHK-TRST-SCOPE",
            "CHK-NDMRESET-RESTART",
            "CHK-NDMRESET-DM",
            "CHK-NDMRESET-SCOPE",
            "CHK-TDOEN-SHIFT",
            "CHK-TDOEN-IDLE",
            "CHK-DBG-AXBURST",
            "CHK-DBG-AXLOCK",
            "CHK-DBG-AXQOS",
            "CHK-DBG-AXCACHE",
            "CHK-MEMIF-WDT-RST",
            "CHK-RUNREQ0-HALT",
            "CHK-STORE-NO-ERR-NMI",
        )

        try:
            await self._graded_steps()
        except BaseException:
            # A raised failure closes the window too, so no bin samples after it.
            close_graded_window(self.logger)
            raise
        late_fails = self._fails_since(0)
        if late_fails:
            self.failures.append(
                "routine compare fail records: "
                + " ".join(f"0x{r.val:08x}@{r.seq}" for r in late_fails)
            )
        self._grade_no_err_nmi()
        self._grade_memif_wdt_rst()
        self._grade_tdoen()
        self._grade_dbg_attr()
        await self._run_req0_leg()
        # These two read every reset epoch of the leaf, the run-request 0 one included.
        self._grade_no_early()
        self._grade_ifu_axcache()
        if self.failures:
            raise AssertionError("; ".join(self.failures))
        self.result_pass(TEST, self.random_seed(), self.n_checks)

    async def _graded_steps(self) -> None:
        """Steps 4-12 and both ``ndmreset`` legs inside the graded window; it closes after the last leg."""
        dut = cocotb.top
        self.ndm_places: list[str] = []
        # Steps 4-6: three cold resets with the TDR at its default at the release.
        # The first loads A1 into the TDR and applies the power-on TAP reset
        # before the CPU reset releases; TRST then rises with TCK idle, so the
        # second and third run with no jtag_trst_ni pulse and no TCK edge, and
        # grade the start with the TDR at its default (CHK-RSTVEC-COLD-CLEAR
        # grades the reset of a programmed TDR).
        ep, mark = await self._power_on(load_tdr=True)
        await self._run_req_leg(ep, mark, self.d, "cold1", "TRST")
        self.control_sep_low = ep.sep_low
        dut.jtag_trst_n_i.value = 1
        await ClockCycles(dut.clk_i, 2)
        self.tapw = _TapWatch()
        self.logger.info(
            "INFO-TAP jtag_trst_ni=%d tck=%d tms=%d",
            self.rd(dut.jtag_trst_n_i),
            self.rd(dut.jtag_tck_i),
            self.rd(dut.jtag_tms_i),
        )
        await self._sense_done_after_first_boot()
        ep, mark = await self._cold_pulse()
        await self._run_req_leg(ep, mark, 0, "cold2", "IDLE")
        self.tapw = _TapWatch()
        # A cold reset from a sensed state drops fuse-sense done (real sense).
        self.control_sense_low = ep.sense_low
        self.logger.info(
            "CTRL-COLD-SENSE: cold2 sep_fuse_sense_done_low=%d sep_reset_n_low=%d sense=real",
            ep.sense_low,
            ep.sep_low,
        )
        ep, mark = await self._cold_pulse()
        pc, marker, _ = await self._entry(ep, mark, "cold3")
        self._grade_default("cold3", "IDLE", ep, pc, marker)
        await self._debug_open_control(ep)

        await self._jtag_legs()
        await self._ndmreset_leg("default", DEFAULT_RESET_PC, "M_ROM")

        # Step 12: park the routine, then the system-bus accesses for the CHK-DBG-AX* checks.
        await self._store_legs((self._park_leg, self._sba_store_leg))
        self.failures += [e for e in self.st_errors if e.startswith("_park_leg:")]
        for e in self.st_errors:
            if not e.startswith("_park_leg:"):
                self.logger.info(
                    "INFO-STORE-LEG-ERROR %s (CHK-DBG-AX* grade the beats that reached the tap)", e
                )
        if self.ndm_places != ["programmed", "default"]:
            self._fail(f"CTRL-MISSING NDMRESET-PLACES: ndmreset legs run: {self.ndm_places}")

    async def _wdt_store_steps(self) -> None:
        """The ``_wdt_store`` entry: first cold reset, TRST release, then the WDT store leg."""
        dut = cocotb.top
        ep, mark = await self._power_on()
        await self._entry(ep, mark, "cold1")
        dut.jtag_trst_n_i.value = 1
        await ClockCycles(dut.clk_i, 2)
        self._make_dmi()
        # Five TMS-high cycles put the TAP in Test-Logic-Reset before the first
        # scan (doc/programmer/src/dtp-programming.adoc, SEP Reset Vector Redirect).
        await self.dmi.tlr()
        await self._store_legs((self._cpu_store_leg, self._sba_store_leg))

    async def _store_legs(self, legs: tuple) -> None:
        """Run ``legs`` from a quiet point; the graded window closes after the last one."""
        dut = cocotb.top
        await self._quiet_point()
        for leg in legs:
            try:
                await leg()
            except AssertionError as exc:
                # Graded at the end with the other store results, so the other
                # checks of the leaf still run; the window closes here.
                close_graded_window(self.logger)
                self.st_errors.append(f"{leg.__name__}: {exc}")
        self._tap_live(self.out_tap)
        self._tap_live(self.rsp_tap)
        self._stop = True
        await ClockCycles(dut.clk_i, 2)
        close_graded_window(self.logger)

    def _fuse_mode(self) -> None:
        """Require real fuse sense and stage its preload image."""
        self.control_sense_low = 0
        if "skip_fuse_sense" in cocotb.plusargs:
            raise AssertionError(
                "this leaf needs real fuse sense: with +skip_fuse_sense the life-cycle decode "
                "stays at reset, SEP core debug is disabled and the CPU does not use the TDR"
            )
        if "sep_efuse_preload" not in cocotb.plusargs:
            raise AssertionError(
                "real fuse sense needs +sep_efuse_preload; a drawn image is not a fixed run mode"
            )
        image = self.select_efuse_image()
        self.write_efuse_image(image)
        self.logger.info(
            "INFO-CFG fuse sense real lc_raw=0x%x rise_bound=%d", image.lc_raw(), RISE_BOUND
        )

    async def _debug_open_control(self, ep: _Epoch) -> None:
        """CTRL-DBG-OPEN: the sensed life-cycle state permits SEP core debug.

        Read after the entry of the third cold reset and on the sample of its
        tap rise. The TDR legs that follow need the permission; without it
        every one of them would start at the boot ROM base.
        """
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        dis = self._rd_or_none(dut.dbg_disable_stap_sep_o)
        await RisingEdge(dut.clk_i)
        opened = (dis, ep.dis_at_rise) == (0, 0)
        line = (
            f"dbg_disable_stap_sep_o={dis} at_cold3_release={ep.dis_at_rise} (expect 0 and 0: "
            "cpu.adoc Reset Vector, the CPU uses the TDR only while SEP core debug is permitted)"
        )
        self.logger.info("%s: %s", "CTRL-DBG-OPEN" if opened else "CTRL-MISSING DBG-OPEN", line)
        if not opened:
            raise AssertionError(f"SEP core debug is not permitted with this fuse image: {line}")

    async def _sense_done_after_first_boot(self) -> None:
        """Fuse-sense done reads 1 after the first boot, then the shadow matches."""
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        sense = self._rd_or_none(dut.sep_fuse_sense_done_o)
        await RisingEdge(dut.clk_i)
        if sense != 1:
            line = f"sep_fuse_sense_done_o={sense} after the first boot, expected 1 (real sense)"
            self.logger.error("CTRL-MISSING SENSE-DONE: %s", line)
            raise AssertionError(f"CTRL-MISSING SENSE-DONE: {line}")
        self._check_efuse_shadow_after_sense()
        self.logger.info(
            "CTRL-SENSE-DONE: sep_fuse_sense_done_o=1 after the first boot (real sense)"
        )

    def _make_dmi(self) -> None:
        """The core TAP driver and the DMI on it; TDO samples go through the TDO-enable tally."""
        dut = cocotb.top
        from env.sep_jtag_dmi import IR_WIDTH, PIN_MAP, SepJtagDmi
        from ocah_jtag_vip import OcahJtagMasterDriver

        tap = OcahJtagMasterDriver(
            dut,
            name="sep_core_tap",
            tck_period_ns=self.tck_period_ps,
            ir_width=IR_WIDTH,
            tap_type="dtm",
            signal_map=dict(PIN_MAP),
            time_unit="ps",
        )
        self.dmi = SepJtagDmi(tap, dut=dut, log=self.logger)
        self.dmi.take_pins()
        self.tdoen = _TdoEnTally(tap.bus.tdo, tap, dut.jtag_tdoEn_o)
        tap.bus.tdo = self.tdoen

    async def _jtag_legs(self) -> None:
        from env.sep_jtag_dmi import DM_DMCONTROL

        # Step 7: TAP reset with the default TDR, by TRST and by Test-Logic-Reset.
        await self._tap_then_cpu_reset("TRST", "default")
        await self._tap_then_cpu_reset("TLR", "default")

        # Step 8: redirect to A1 (SRAM written again while the CPU is in reset).
        async def _arm_a1() -> None:
            self._stage_sram()
            await self._program(self.a1)

        ep, mark = await self._cpu_reset(_arm_a1)
        pc, marker, _ = await self._entry(ep, mark, "redirect")
        self._grade_vector(
            "CHK-RSTVEC",
            f"leg=redirect vector=0x{self.a1:08x} ",
            ep,
            pc,
            marker,
            self.a1,
            "M1",
            tdr_in_use=True,
        )

        # Step 9: persistence across a CPU reset.
        set_rstvec_persist_pass(False, self.logger)
        ep, mark = await self._cpu_reset()
        pc, marker, _ = await self._entry(ep, mark, "persist")
        ok = self._grade_vector(
            "CHK-RSTVEC-PERSIST",
            "after wdt reset ",
            ep,
            pc,
            marker,
            self.a1,
            "M1",
            tdr_in_use=True,
        )
        await self._persist_passed(ok)

        # Step 9, continued: persistence across a debug-module reset and across a
        # cold reset, in the drawn order.
        for leg in self.persist_order:
            await (self._persist_dbg_leg() if leg == "dbg" else self._cold_clear_leg())

        # Step 10: rewrite to A2.
        wide: dict = {}

        async def _arm_a2_wide() -> None:
            wide["ok"], wide["text"] = await self._program_wide(self.a2)

        async def _arm_a2() -> None:
            await self._program(self.a2)

        ep, mark = await self._cpu_reset(_arm_a2_wide)
        pc, marker, _ = await self._entry(ep, mark, "rewrite")
        self._grade_vector(
            "CHK-RSTVEC",
            f"leg=rewrite vector=0x{self.a2:08x} {wide['text']}",
            ep,
            pc,
            marker,
            self.a2,
            "M2",
            wide["ok"],
            tdr_in_use=True,
        )

        # Step 11: TAP reset scope, four sub-legs in the contract order.
        mark = await self._scope_leg("TRST", "programmed", mark)
        mark = await self._scope_leg("TLR", "default", mark)
        mark = await self._scope_leg("TRST", "default", mark)
        ep, mark = await self._cpu_reset(_arm_a2)
        pc, marker, _ = await self._entry(ep, mark, "re-arm A2")
        # Precondition of the ndmreset leg and of the last sub-leg: the TDR holds A2.
        armed = (pc, marker, ep.dis_at_rise) == (self.a2, "M2", 0) and self._fetch_covers(
            ep, self.a2
        )
        if not armed:
            self._fail(
                f"re-arm precondition: {self._fetch_text(ep)} first_pc=0x{pc:08x} marker={marker} "
                f"dbg_disable_stap_sep_o_at_release={ep.dis_at_rise}, "
                f"expected 0x{self.a2:08x} M2 0"
            )
        self.logger.info(
            "%s: vector=0x%08x first_pc=0x%08x marker=%s dbg_disable_stap_sep_o_at_release=%s",
            "CTRL-TDR-ARM" if armed else "CTRL-MISSING TDR-ARM",
            self.a2,
            pc,
            marker,
            ep.dis_at_rise,
        )
        mark = await self._ndmreset_leg("programmed", self.a2, "M2")
        # The last sub-leg starts with the debug module inactive.
        dut = cocotb.top
        dut.dmi_core_enable_i.value = 1
        await self.dmi.dmi_write(DM_DMCONTROL, 0)
        dut.dmi_core_enable_i.value = 0
        await self._scope_leg("TLR", "programmed", mark)

    # ---------------------------------------------------------------- WDT stores
    @staticmethod
    def _writes(tap: SepFabricTap) -> list[tuple]:
        """(aw, w, b) per write on ``tap``: W in AW order, B by ID in AW order."""
        aws = [b for b in tap.beats if b.ch == "aw"]
        ws = [b for b in tap.beats if b.ch == "w"]
        bs = [b for b in tap.beats if b.ch == "b"]
        used: set[int] = set()
        out = []
        for k, aw in enumerate(aws):
            w = ws[k] if k < len(ws) else None
            b = next(
                (x for x in bs if x.seq not in used and x.id == aw.id and x.seq > aw.seq), None
            )
            if b is not None:
                used.add(b.seq)
            out.append((aw, w, b))
        return out

    @staticmethod
    def _reads(tap: SepFabricTap) -> list[tuple]:
        """(ar, r) per read on ``tap``: the first R of the AR's ID after the AR."""
        ars = [b for b in tap.beats if b.ch == "ar"]
        rs = [b for b in tap.beats if b.ch == "r"]
        used: set[int] = set()
        out = []
        for ar in ars:
            r = next(
                (x for x in rs if x.seq not in used and x.id == ar.id and x.seq > ar.seq), None
            )
            if r is not None:
                used.add(r.seq)
            out.append((ar, r))
        return out

    async def _start_store_routine(self) -> int:
        """Set the SRAM flag, wait for the store routine end record; return the mailbox mark.

        The flag is a 64-bit system-bus write of the debug module (frontdoor), with
        ``dmi_core_enable_i`` at 1 for the write only.
        """
        from env.sep_jtag_dmi import DM_DMCONTROL, DMCONTROL_DMACTIVE

        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        mark = len(self._mbx())
        dut.dmi_core_enable_i.value = 1
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        err = await self.dmi.sba_write(ST_FLAG, 1, size=8)
        dut.dmi_core_enable_i.value = 0
        self.logger.info("INFO-STORE-LEG: flag set at 0x%08x sberror=%d", ST_FLAG, err)
        if err:
            raise AssertionError(f"store-leg flag write at 0x{ST_FLAG:08x}: sberror={err}")
        await self._wait_rec(mark, OFF_ST_DONE, PASS_BOUND, "store routine end")
        await self._wait_b_drain()
        return mark

    async def _park_leg(self) -> None:
        """Main entry: the store routine holds no store, so the core leaves the retention loop.

        The (a) accesses write ``WKUP_THOLD_LO``, which the retention loop compares.
        """
        await self._start_store_routine()

    async def _cpu_store_leg(self) -> None:
        """(b) and (c): the store routine, started by the SRAM flag at a quiet point."""
        dut = cocotb.top
        tap = self._tap_started(SepFabricTap("PR-LSU-XBAR"))
        mark = await self._start_store_routine()
        await ClockCycles(dut.clk_i, ST_SETTLE)
        self._tap_live(tap)
        await tap.stop()
        recs = self._mbx()[mark:]
        rds = [r.val for r in recs if r.off == OFF_ST_RD]
        causes = [r for r in recs if r.off == OFF_NMI_CAUSE]
        addrs = [r for r in recs if r.off == OFF_NMI_ADDR]
        nmis = [(c.val, a.val) for c, a in zip(causes, addrs)]
        wdt = [
            x for x in self._writes(tap) if x[0].addr is not None and WDT_LO <= x[0].addr < WDT_HI
        ]
        self.logger.info(
            "INFO-STORE-LEG LOG wdt_writes=%d readbacks=%d nmi=%s",
            len(wdt),
            len(rds),
            " ".join(f"mcause=0x{c:08x}/mdseac=0x{a:08x}" for c, a in nmis) or "-",
        )
        for i, (kind, reg, addr, val) in enumerate(CPU_ACCESSES):
            aw, w, b = wdt[i] if i < len(wdt) else (None, None, None)
            self.st_rows.append(
                {
                    "kind": kind,
                    "master": "cpu",
                    "reg": reg,
                    "addr": addr,
                    "aw": aw,
                    "w": w,
                    "b": b,
                    "exp": val,
                    "rd": rds[i] if i < len(rds) else None,
                    "nmi": [c for c, a in nmis if a == addr],
                    "sberr": None,
                }
            )
        if len(wdt) != len(CPU_ACCESSES):
            self.st_errors.append(
                f"{len(wdt)} WDT writes on PR-LSU-XBAR, expected {len(CPU_ACCESSES)}"
            )

    async def _sba_store_leg(self) -> None:
        """(a): one full-strobe 64-bit system-bus write per pair, read back as two 32-bit words.

        All writes go first, then the reads in the same order, so before each
        read ``sbdata0`` holds another word and not the one the read must
        capture. One 64-bit read of each pair of ``SB64_READS`` follows, for
        CHK-WDT-SB64-READ.
        """
        from env.sep_jtag_dmi import DM_DMCONTROL, DM_SBDATA0, DMCONTROL_DMACTIVE

        dut = cocotb.top
        dut.dmi_core_enable_i.value = 1
        tap = self._tap_started(SepFabricTap("PR-DBG-SB"))
        self.attr_tap = self._tap_started(SepFabricTap("PR-DBG-IN-ATTR"))
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        vals = [val for _, val in SBA_ACCESSES]
        if len(set(vals)) != len(vals):
            raise RuntimeError(f"(a) values are not pairwise distinct: {vals}")
        werrs = [await self.dmi.sba_write(_WDT.addr(reg), val, size=8) for reg, val in SBA_ACCESSES]
        res = []
        for (reg, val), werr in zip(SBA_ACCESSES, werrs, strict=True):
            addr = _WDT.addr(reg)
            words = []
            for raddr in (addr, addr + 4):
                exp = val >> (32 * (raddr % 8 // 4)) & 0xFFFF_FFFF
                pre = await self.dmi.dmi_read(DM_SBDATA0)
                self.logger.info(
                    "INFO-WDT-SBDATA-PRE reg=%s addr=0x%08x sbdata0=0x%08x expect=0x%08x",
                    reg,
                    raddr,
                    pre,
                    exp,
                )
                rd, rerr = await self.dmi.sba_read(raddr, size=4)
                words.append({"addr": raddr, "exp": exp, "rd": rd, "rerr": rerr, "pre": pre})
            res.append((reg, addr, val, werr, words))
        sb64 = [await self.dmi.sba_read(_WDT.addr(reg), size=8) for reg, _ in SB64_READS]
        await ClockCycles(dut.clk_i, QUIET)
        self._tap_live(tap)
        self._tap_live(self.attr_tap)
        await tap.stop()
        await self.attr_tap.stop()
        dut.dmi_core_enable_i.value = 0
        wdt = [
            x for x in self._writes(tap) if x[0].addr is not None and WDT_LO <= x[0].addr < WDT_HI
        ]
        wdt_rd = [
            x for x in self._reads(tap) if x[0].addr is not None and WDT_LO <= x[0].addr < WDT_HI
        ]
        for i, (reg, addr, val, werr, words) in enumerate(res):
            aw, w, b = wdt[i] if i < len(wdt) else (None, None, None)
            for k, word in enumerate(words):
                j = 2 * i + k
                word["ar"], word["r"] = wdt_rd[j] if j < len(wdt_rd) else (None, None)
            rd = words[0]["rd"] | words[1]["rd"] << 32
            self.st_rows.append(
                {
                    "kind": "a",
                    "master": "sba",
                    "reg": f"{reg}+next",
                    "addr": addr,
                    "aw": aw,
                    "w": w,
                    "b": b,
                    "exp": val,
                    "rd": rd,
                    "words": words,
                    "nmi": [],
                    "sberr": (werr, max(x["rerr"] for x in words)),
                }
            )
        n_rd = 2 * len(SBA_ACCESSES) + len(SB64_READS)
        beats = (
            wdt_rd[-len(SB64_READS) :] if len(wdt_rd) == n_rd else [(None, None)] * len(SB64_READS)
        )
        for (reg, val), (rd64, rerr64), (ar64, r64) in zip(SB64_READS, sb64, beats, strict=True):
            resp = None if r64 is None else r64.resp
            data = None if r64 is None else r64.data
            text = (
                f"reg={reg}+next ar_addr={'X' if ar64 is None or ar64.addr is None else hex(ar64.addr)} "
                f"ar_size={'X' if ar64 is None else ar64.size} "
                f"ar_len={'X' if ar64 is None else ar64.len} "
                f"rresp={'X' if resp is None else resp} "
                f"rdata={'X' if data is None else f'0x{data:016x}'} sberror={rerr64} "
                f"sbdata=0x{rd64:016x} exp=0x{val:016x}"
            )
            chk = " chk=CHK-WDT-SB64-READ" if self.store_accesses else ""
            self.logger.info("INFO-WDT-SB64-READ %s%s", text, chk)
            ok = (
                ar64 is not None
                and ar64.addr == _WDT.addr(reg)
                and ar64.size == 3
                and resp == RESP_OKAY
                and data == val
                and rd64 == val
                and rerr64 == 0
            )
            self.sb64_rows.append({"ok": ok, "text": text})
        if len(wdt) != len(SBA_ACCESSES):
            self.st_errors.append(
                f"{len(wdt)} WDT writes on PR-DBG-SB, expected {len(SBA_ACCESSES)}"
            )
        if len(wdt_rd) != n_rd:
            self.st_errors.append(f"{len(wdt_rd)} WDT reads on PR-DBG-SB, expected {n_rd}")

    def _nmi_vec_control(self, recs: list[_Rec]) -> None:
        """CTRL-NMI-VEC-ARMED: one line per start; a start runs from its marker to the next."""
        starts = [i for i, r in enumerate(recs) if r.off == OFF_MARK]
        bad = [] if starts else ["no marker record, so no start to check"]
        for n, (lo, hi) in enumerate(zip(starts, [*starts[1:], len(recs)])):
            vecs = [r.val for r in recs[lo:hi] if r.off == OFF_NMI_VEC]
            line = (
                f"start={n} marker={MARKER_NAME.get(recs[lo].val, hex(recs[lo].val))} "
                f"SEP_NMI_VEC={' '.join(f'0x{v:08x}' for v in vecs) or '-'} "
                f"expect=0x{NMI_HANDLER:08x}"
            )
            if vecs == [NMI_HANDLER]:
                self.logger.info("CTRL-NMI-VEC-ARMED seen: %s", line)
            else:
                bad.append(line)
        for line in bad:
            self.logger.error("CTRL-MISSING NMI-VEC-ARMED: %s", line)
            self._fail(f"CTRL-MISSING NMI-VEC-ARMED: {line}")

    def _grade_no_err_nmi(self) -> None:
        """CHK-STORE-NO-ERR-NMI: the staged NMI handler stored no record in the leaf.

        Every store of the staged code goes to a mapped address and gets OKAY
        (AMBA AXI IHI 0022 Issue E A3.4.4); the CPU raises a bus-error NMI only
        for an error response (cpu.adoc:74-75). ``mailbox_records`` counts the
        words that the same path delivered. CTRL-NMI-VEC-ARMED: each start of
        the staged code read the handler address back from ``SEP_NMI_VEC``.
        """
        recs = self._mbx()
        self._nmi_vec_control(recs)
        nmi = [r for r in recs if r.off in (OFF_NMI_CAUSE, OFF_NMI_ADDR)]
        causes = sum(r.off == OFF_NMI_CAUSE for r in nmi)
        self._grade(
            "CHK-STORE-NO-ERR-NMI",
            not nmi and bool(recs),
            f"nmi_records={causes} expect=0 mailbox_records={len(recs)} "
            + (
                " ".join(
                    f"{'mcause' if r.off == OFF_NMI_CAUSE else 'mdseac'}=0x{r.val:08x}@{r.seq}"
                    for r in nmi
                )
                or "-"
            ),
        )

    def _grade_store_resp(self) -> None:
        """One CHK-WDT-STORE-RESP line per access: the access reaches the port and the value reads back.

        An (a) read-back counts only from the bus: per word of the pair, an AR
        of size 4 to the word after the write's B, and an R beat whose lanes of
        that word carry the written word, which is also what ``sbdata0``
        returns. ``sbdata0`` must hold another value before each read, so the
        read is what put the written word there. ``sberror`` of the write and
        of both reads must be 0, because only addresses outside the register
        window answer SLVERR (``hw/sys/sep/doc/watchdog.adoc:19``). For the same
        reason BRESP and each RRESP must be OKAY (AMBA AXI IHI 0022 Issue E
        A3.4.4), and a CPU store must raise no bus-error NMI. Then one
        CHK-WDT-SB64-READ line per 64-bit read of ``SB64_READS``.
        """

        def word_ok(x, b) -> bool:
            ar, r = x["ar"], x["r"]
            lanes = 32 * (x["addr"] % 8 // 4)
            return (
                ar is not None
                and r is not None
                and b is not None
                and ar.seq > b.seq
                and ar.addr == x["addr"]
                and ar.size == 2
                and r.resp == RESP_OKAY
                and r.data is not None
                and r.data >> lanes & 0xFFFF_FFFF == x["exp"]
                and x["rd"] == x["exp"]
                and x["pre"] != x["exp"]
            )

        def h(v, width=8):
            return "X" if v is None else f"0x{v:0{width}x}"

        for err in self.st_errors:
            self._grade("CHK-WDT-STORE-RESP", False, f"leg error: {err}")
        for row in self.st_rows:
            aw, w, b = row["aw"], row["w"], row["b"]
            resp = None if b is None else b.resp
            # A 32-bit store drives the byte lanes of its word in the 64-bit beat.
            lane = 0x0F if row["addr"] % 8 == 0 else 0xF0
            ok = (
                aw is not None
                and w is not None
                and aw.addr == row["addr"]
                and resp == RESP_OKAY
                and not row["nmi"]
                and row["rd"] == row["exp"]
                and (row["kind"] != "a" or (aw.size == 3 and w.strb == 0xFF))
                and (row["kind"] == "a" or (aw.size == 2 and w.strb == lane))
                and (row["sberr"] is None or row["sberr"] == (0, 0))
            )
            if row["kind"] == "a":
                ok = ok and w.data == row["exp"] and all(word_ok(x, b) for x in row["words"])
            width = 16 if row["kind"] == "a" else 8
            text = (
                f"access=({row['kind']}) master={row['master']} reg={row['reg']} "
                f"addr={h(row['addr'])} bus_addr={h(None if aw is None else aw.addr)} "
                f"size={'X' if aw is None else aw.size} strb={h(None if w is None else w.strb, 2)} "
                f"resp={'X' if resp is None else resp} "
                f"wrote={h(row['exp'], width)} read={h(row['rd'], width)}"
            )
            if row["nmi"]:
                text += " nmi_mcause=" + ",".join(f"0x{c:08x}" for c in row["nmi"])
            if row["sberr"] is not None:
                text += f" sberror_wr={row['sberr'][0]} sberror_rd={row['sberr'][1]}"
            if row["kind"] == "a":
                text += f" wdata={h(None if w is None else w.data, 16)}"
                for x in row["words"]:
                    ar, r = x["ar"], x["r"]
                    text += (
                        f" rd[{h(x['addr'])}]:"
                        f"ar_addr={h(None if ar is None else ar.addr)}"
                        f",ar_size={'X' if ar is None else ar.size}"
                        f",ar_after_b={int(ar is not None and b is not None and ar.seq > b.seq)}"
                        f",rresp={'X' if r is None or r.resp is None else r.resp}"
                        f",rdata={h(None if r is None else r.data, 16)}"
                        f",expect={h(x['exp'])},sbdata0_pre={h(x['pre'])}"
                    )
            self._grade("CHK-WDT-STORE-RESP", ok, text)
        for row in self.sb64_rows:
            self._grade("CHK-WDT-SB64-READ", row["ok"], row["text"])

    def _grade_memif_wdt_rst(self) -> None:
        cpu = [e for e in self.epochs if e.kind == "cpu"]
        cold = [e for e in self.epochs if e.kind == "cold"]
        bad = [(e.idx, *e.memif_not1) for e in cpu if any(e.memif_not1) or e.rst_clk == 0]
        ctl = [e.idx for e in cold if all(e.memif_low)]
        sep_clk, sep_low, sep_x = (sum(e.sep_rst[k] for e in cpu) for k in range(3))
        sep_bad = [(e.idx, *e.sep_rst) for e in cpu if e.sep_rst[0] == 0 or any(e.sep_rst[1:])]
        sep_ctl = [e.idx for e in cold if e.sep_low]
        self._grade(
            "CHK-MEMIF-WDT-RST",
            bool(cpu) and not bad and bool(ctl) and not sep_bad and bool(sep_ctl),
            f"cpu_resets={len(cpu)} wdt_low_clk={','.join(str(e.rst_clk) for e in cpu)} "
            f"memif_not_1(epoch,sram,rom)={bad} control_cold_memif_low={ctl} "
            f"sep_reset_n_clk={sep_clk} sep_reset_n_low={sep_low} sep_reset_n_x={sep_x} "
            f"sep_reset_n_bad(epoch,clk,low,x)={sep_bad} control_cold_sep_reset_n_low={sep_ctl}",
        )

    def _grade_ifu_axcache(self) -> None:
        total = sum(self.ifu_ar_cache.values())
        exempt = [e.idx for e in self.epochs if e.run_req0]
        no_hs = [e.idx for e in self.epochs if e.ifu_ar_hs == 0 and not e.run_req0]
        seen = ",".join(
            f"{'X' if k is None else f'0b{k:04b}'}:{n}"
            for k, n in sorted(
                self.ifu_ar_cache.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)
            )
        )
        self._grade(
            "CHK-IFU-AXCACHE",
            bool(self.epochs) and not no_hs and not self.ifu_ar_bad,
            f"expect=0b{IFU_ARCACHE:04b} handshakes={total} arcache_counts={seen or '-'} "
            f"epochs={len(self.epochs)} epochs_without_handshake={no_hs} "
            f"exempt_run_req0={exempt} "
            f"first_mismatch(clk,addr,cache)={self.ifu_ar_bad[:4]}",
        )

    def _grade_no_early(self) -> None:
        eps = self.epochs
        no_low = [e.idx for e in eps if e.tap_low == 0]
        retire_bad = [(e.idx, e.kind, r) for e in eps for r in e.early_retire]
        fetch_bad = [(e.idx, e.kind, f) for e in eps for f in e.early_fetch]
        ctl_retire = next((e.first_retire[0] - e.start_clk for e in eps if e.first_retire), None)
        ctl_fetch = next(
            (e.first_rom_fetch_clk - e.start_clk for e in eps if e.first_rom_fetch_clk), None
        )
        # Every reset with run request 1 fetches through the IFU after the tap
        # rise (the ROM entry and the SRAM vectors both run the routine in the
        # SRAM), so such an epoch with no ifu_req after the rise shows a dead or
        # unbound tap. A core halted by run request 0 need not fetch.
        exempt = [e.idx for e in eps if e.run_req0]
        no_ifu = [e.idx for e in eps if e.first_ifu_fetch_clk is None and not e.run_req0]
        ifu_after_rise = ",".join(
            f"{e.idx}:{e.kind}:"
            + ("none" if e.first_ifu_fetch_clk is None else str(e.first_ifu_fetch_clk - e.rise_clk))
            for e in eps
        )
        kinds = f"cold={sum(e.kind == 'cold' for e in eps)} cpu={sum(e.kind == 'cpu' for e in eps)}"
        self._grade(
            "CHK-NO-EARLY-RETIRE",
            not retire_bad and not no_low and ctl_retire is not None,
            f"resets={len(eps)} ({kinds}) retire_before_release={len(retire_bad)} "
            f"control_retire_cycle={ctl_retire} tap_never_low={no_low} first={retire_bad[:4]}",
        )
        self._grade(
            "CHK-NO-EARLY-FETCH",
            not fetch_bad and not no_low and ctl_fetch is not None and not no_ifu,
            f"resets={len(eps)} ({kinds}) fetch_before_release={len(fetch_bad)} "
            f"control_fetch_cycle={ctl_fetch} ifu_req_after_rise={ifu_after_rise} "
            f"no_ifu_req={no_ifu} exempt_run_req0={exempt} tap_never_low={no_low} "
            f"first={fetch_bad[:4]}",
        )
