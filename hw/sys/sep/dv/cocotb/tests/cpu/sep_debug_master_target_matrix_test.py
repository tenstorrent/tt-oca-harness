# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The core JTAG TAP and DMI path: enable gates, the debug-module system bus and the debug reset.

The leaf drives the core TAP pins (bench hook, ``jtag_bench_own_i`` = 1) through
``env/sep_jtag_dmi`` on the shared ``OcahJtagMasterDriver`` and reads the DMI
data from ``jtag_tdo_o``. It drives ``dmi_core_enable_i`` and
``dmi_uncore_enable_i`` (bench hooks); the bench holds ``dmi_uncore_rdata`` at 0.
One module serves four testlist entries, all on the full-CPU build, because the
EL2 debug module exists only in the full ``sep_cpu``:

* Entry C (``cpu`` run mode, ``sep_debug_master_target_matrix_test``): the core
  runs a two-instruction spin loop at the boot ROM base (``nop``; ``jal x0,
  -4``, written into the ROM macro by backdoor before ``rst_ni`` rises). Steps 1
  to 4 and 9 to 12 of the procedure, with the debug-halt leg and then the trigger leg between
  steps 10 and 11.
* Entry S (``no_cpu`` run mode on the ``default`` target,
  ``sep_debug_master_target_matrix_test_sba``, ``+sep_ext_port_responder``): the
  core is held by ``mpc_reset_run_req`` = 0 and the bench LSU master on the LSU
  force splice is the independent register path. Steps 1 to 8, the narrow and
  unsupported-size system-bus legs, the three local-alias legs, then the
  reset-controller and SPI host targets, the entropy pool, the extension port,
  the initiator-mix leg, an Adams Bridge (ABR) register, the boot ROM and
  ICCM, the AP and STEE remaps, the crypto-port targets, and
  a leg of six targets: an HMAC register in reset and two system registers
  (graded), and three targets logged on ``INFO-DBG-SBA``: not graded; no open
  specification question.
* Entry S_SEPDBG, SEP_DBG debug-master access (``no_cpu`` run mode on the ``default`` target,
  ``sep_debug_master_target_matrix_test_sba_sepdbg_open`` and ``_sepdbg_closed``,
  ``+sep_dbg_gate_obs``): the core is held as in entry S, the fuse sense is real
  on a TEST_DEV image with SIP_DBG and CHIPLET_DBG open and ``SYS_DIS.sep_debug``
  = 0 (open) or 1 (closed), named by ``+sep_dbg_gate_expect``. Steps 1 to 4, then
  with ``dmi_core_enable_i`` = 1 and ``dmi_uncore_enable_i`` = 0 one debug-master
  write and one read of SRAM word 0 at 32 bits, with a debug-master sentinel
  write of ``~wval`` and a bench LSU write of ``wval`` between them, so the read
  must reload ``sbdata0``. CTRL-DBG-SEPDBG-SENSE: sense is
  done, the ``SYS_DIS.sep_debug`` shadow read by the bench LSU master equals the
  plusarg, and SIP_DBG, CHIPLET_DBG and ``SIP_DIS`` read 0. CTRL-DBG-SEPDBG-SBA
  (``_sepdbg_open``): both accesses completed and ``sbcs.sbbusy`` reads 0.
  CHK-DBG-SEPDBG-SBA: in ``_sepdbg_open`` the write and the read end with ``sberror`` 0, SRAM word 0
  reads the written value by its probe and the read returns it, because with
  SEP core debug permitted the debug module takes DMI requests
  (``hw/sys/sep/doc/cpu.adoc``, Debug; ``hw/sys/sep/doc/port_table.adoc``,
  ``dmi_core_enable_i``). The line also logs ``dbg_disable_stap_sep_o`` and the
  raw ``FEAT_CTRL``. The entry then closes and reopens SEP core debug for
  CHK-DM-HOLD-RESET. Both entries grade CHK-DMI-CORE-EN-GATE at the end. The SBA
  matrix and the later legs do not run. In
  ``_sepdbg_closed`` SEP core debug is disabled, so the TAP is held in reset:
  after the TRST pulse the leaf grades CHK-TAP-HELD in place of CHK-DTMCS, does
  not run steps 2 to 4, and issues the same debug-master write and read of SRAM
  word 0, without the sentinel, for CHK-DBG-SEPDBG-BLOCKED.

Checks:
  CHK-TAP-HELD  : (``_sepdbg_closed`` only) over five TMS-high TCK cycles, an IR
                  scan of the ``dtmcs`` instruction and a 32-bit DR scan,
                  ``jtag_tdoEn_o`` reads 0 and ``dbg_disable_stap_sep_o`` reads
                  1 on every ``clk_i`` sample, with at least that many
                  ``jtag_tck_i`` rises and the passive JTAG monitor on the TAP
                  input pins showing one 32-bit DR scan under the ``dtmcs``
                  instruction: the TAP with the DMI transport is held
                  in reset while SEP core debug is disabled (cpu.adoc Reset
                  Vector; dtp-programming.adoc, SEP Reset Vector Redirect), so
                  no scan reaches Shift-IR or Shift-DR, the only states in
                  which TDO is enabled (IEEE 1149.1, listed at
                  doc/trm/src/referenced-documents.adoc:75;
                  port_table.adoc:33). Control: the
                  ``_sepdbg_open`` entry, with debug open, passes CHK-DTMCS;
                  CHK-TDOEN-SHIFT of ``sep_cpu_reset_entry_test`` grades the
                  enable at 1 in the shift states.
  CHK-DTMCS     : the first ``dtmcs`` read after the TAP reset is 0x0000_0071:
                  version 1, abits 7, dmistat 0, idle 0
                  (``hw/sys/sep/doc/cpu.adoc``, table SEP core debug TAP, the
                  ``dtmcs`` row; field positions: EL2 Programmer's Reference
                  Manual at the ``veer_el2`` ``rev`` in ``Bender.yml``,
                  upstream ``tt-Cores-VeeR-EL2``
                  ``docs/source/debugging.md``, section 12.1.1.2, Table 12.3).
  CHK-DMI-GATE  : a write of ``dmcontrol.dmactive`` = 1 with
                  ``dmi_core_enable_i`` low does not land: after the enable
                  rises ``dmactive`` reads 0 (``hw/sys/sep/doc/port_table.adoc``,
                  ``dmi_core_enable_i``). The DTM request tap before the core
                  and uncore mux (``dmi_req_probe_o``) shows exactly the two
                  requests the leaf issues with the enable low, one write and
                  one read at 0x10, so a write that never leaves the DTM
                  fails. Control: a write of 1 with the enable high reads
                  back 1. The read data with the enable low is logged only.
  CHK-DMI-ACTIVE: ``dmi_active_o`` (tap ``dmi_active_probe_o``, sampled on
                  every ``clk_i`` cycle) is high on at least one clock over
                  the DMI requests of steps 2 to 4 (``hw/sys/sep/doc/port_table.adoc``,
                  ``dmi_active_o``: "DMI active indicator"). The rise count is
                  logged only. An X sample fails the leaf. CTRL-DMI-REQUESTS:
                  the DTM request tap shows at least one request in the same
                  window (the leaf issues five: a write and a read in step 2,
                  a read in step 3, a write and a read in step 4); zero fails
                  the leaf.
  CHK-DMI-ACTIVE-IDLE: ``dmi_active_o`` is 0 on at least one ``clk_i``
                  cycle from the ``dtmcs`` read of step 1 to the last clock
                  before the first DMI request, when no DMI access is in
                  progress (same golden). An X sample fails the leaf.
  CHK-DBG-SBA   : (entry S) for each of the nine accesses (SRAM word 0 and its
                  local alias at 32 and 64 bits, ``WDOG_BARK_THOLD``, HMAC
                  ``MSG_LENGTH_LOWER``, ``SEP_SW_DEBUG``, cold scratch word 0,
                  secure DMA ``INTR_SRC_ADDR_0[0]`` at 32 bits), and for
                  ``SW_RESET_N`` and the SPI host ``CSID`` at 32 bits, compared
                  at the full access width (field mask for a register): the
                  independent path (``sram_word0_probe_o`` or the bench LSU
                  master) reads the debug-master write value, and the value
                  before the write differs from it. The bench LSU master then
                  writes a second drawn value ``new`` that differs from the
                  write value in a graded bit and reads it back; the debug-master
                  read returns ``new`` in the one R beat on PR-DBG-SB (the lane
                  of the access) and in ``sbdata``, and the independent path
                  still reads ``new`` after it. ``sbdata`` holds the write value
                  from the write, so a read whose data never arrives fails.
                  ``sberror`` reads 0 after the write and after the read; the R
                  beat code is logged (``rresp``), not graded: no TT text
                  states it. On
                  PR-DBG-SB each access shows one write and one read record
                  with ID bits [2:1] = 0, AWSIZE = ARSIZE = log2 of the access
                  bytes, AWLEN = ARLEN = 0, one W beat whose strobes are the byte
                  lanes of the access and one R beat (``hw/sys/sep/doc/cpu.adoc``,
                  chapter introduction: AXI4, 64-bit data). A 32-bit SRAM access
                  leaves the upper half of SRAM word 0 at its value before the
                  access at every independent read. ``SW_RESET_N`` fields are RW
                  (``hw/sys/sep/regs/gen/adoc/blocks/sep_reset_ctrl.adoc:24-30``);
                  its draws keep KM held and the TRNG released (their reset
                  values) and draw the OTBN, AES, HMAC, KMAC and Adams Bridge
                  bits. ``CSID`` is one RW field of 32 bits
                  (``vendor/lowRISC/opentitan/upstream/hw/ip/spi_host/doc/registers.md:262-264``).
                  The debug master reaches the reset controller and the SPI host
                  (``hw/sys/sep/doc/assets/sep_axi_connectivity.svg:123``, ``:142``).
  CHK-DBG-SB-NARROW: (entry S) one 1-byte access at an odd offset (1, 3, 5
                  or 7) and one 2-byte access at offset 2 or 6 of SRAM word 0,
                  in drawn order. The debug-master write changes only the
                  bytes of the access in the 64-bit word
                  (``sram_word0_probe_o``); the bench LSU master then writes a
                  drawn word whose bytes at the access differ from the write
                  value, and the debug-master read returns those bytes in the
                  low ``8 * size`` bits of ``sbdata`` and in the R beat at the
                  byte lanes of the address; the word is unchanged by the read.
                  On PR-DBG-SB the AW and AR address equal the issued address,
                  AxSIZE is 0 or 1, AxLEN 0, the W strobes are the bytes of the
                  access, ID bits [2:1] are 0; ``sberror`` reads 0 after both
                  (VeeR EL2 PRM ``debugging.md`` at the Bender pin bff44253,
                  ``sbcs`` and ``sbdata0`` tables: ``sbaccess`` 0 is 8 bits and
                  1 is 16 bits, and the bits above the access width are not
                  stated; AMBA AXI IHI 0022, narrow transfers and write strobes).
  CHK-DBG-SB-SIZE: (entry S) ``sbcs`` reads ``sbaccess128`` 0 and
                  ``sbaccess64``/``32``/``16``/``8`` 1 (EL2 PRM ``sbcs``
                  table, upstream ``tt-Cores-VeeR-EL2`` ``docs/source/debugging.md``
                  at the Bender pin bff44253, the ``veer_el2`` entry of
                  ``Bender.yml``; the PRM is not vendored). A read (``sbreadonaddr``)
                  and a write of a drawn word at SRAM word 0 with ``sbaccess`` =
                  4 (128 bits) each end with ``sberror`` 4, show no beat on
                  PR-DBG-SB and leave SRAM word 0 unchanged (VeeR EL2 PRM
                  ``debugging.md`` at bff44253, ``sbcs`` table: an access of a
                  size that is not supported is not performed and sets
                  ``sberror`` to 4). ``sberror`` reads 0 before each attempt, so
                  each 4 is the result of its own attempt; before the write
                  ``sbaccess`` reads 4 and ``sbreadonaddr`` 0. Control:
                  CTRL-DBG-SB-SIZE-CLEAR, an ``sbcs`` write of ``sbaccess`` 3
                  with W1C reads ``sberror`` 0.
  CHK-DBG-TRIG  : (entry C, trigger leg) an ``mcontrol`` execute trigger on the
                  second instruction of the spin loop (ROM base + 4), with
                  ``dpc`` set to the boot ROM base, written by Access
                  Register commands while the core is halted by ``haltreq``, halts the core after
                  ``resumereq``: ``allresumeack`` and ``allhalted`` read 1,
                  ``dcsr.cause`` reads 2 (it read 3 before), ``dpc`` reads the
                  trigger address (it read the ROM base before),
                  ``tdata1.hit`` reads 1 (it read 0 before),
                  and every command ends with ``cmderr`` 0 (VeeR EL2 PRM
                  ``debugging.md`` at bff44253: the ``tselect``, ``tdata1``
                  Match Control Register, ``tdata2``, ``dcsr`` and ``dpc``
                  tables). Controls: CTRL-DBG-TRIG-PROG and
                  CTRL-DBG-TRIG-RESUME (the trigger cleared, the core resumes
                  and retires). INFO-DBG-BRKPT logs ``ext_debug_bus_o[258]``;
                  no SEP document states that lane, so it is not graded.
  CHK-DMI-UNCORE: (entry C) with ``dmi_uncore_enable_i`` = 0,
                  ``dmi_uncore_en_o`` and ``dmi_uncore_wr_en_o`` are 0 on every
                  ``clk_i`` cycle from the end of step 1 to the end of step 9, which holds
                  DMI reads and writes at 0x50 and 0x7F and ``dmcontrol`` reads
                  with the core enable high and low
                  (``hw/sys/sep/doc/port_table.adoc``). The DTM request tap
                  (``dmi_req_probe_o``) shows, in the same cycles, exactly one
                  read and one write request at each of 0x50 and 0x7F with the
                  core enable high and again with it low (8 requests at 0x50
                  and above), so an access that never leaves the DTM fails.
                  The ``dmcontrol`` read of step 9 reaches the tap with the
                  core enable high and with it low.
                  Control: in the window with the enable at 1
                  ``dmi_uncore_en_o`` rises for a read and a write and
                  ``dmi_uncore_wr_en_o`` for the write.
  CHK-WDT-HALT-COUNT: (entry C, debug-halt leg) with ``WDOG_CTRL`` enable and
                  ``pause_in_sleep`` = 1, written by the debug master, and the
                  core halted by ``dmcontrol.haltreq``, the count tap
                  ``wdt_wdog_count_o`` advances by exactly the ``clk_wdt_i``
                  rising edges counted at the pin between two samples taken at
                  ``clk_wdt_i`` falling edges, HALT_TICKS apart
                  (``hw/sys/sep/doc/watchdog.adoc:23``: the timer keeps counting
                  while the CPU is halted in debug and ``pause_in_sleep`` has no
                  effect; ``doc/programmer/src/sep-programming.adoc:675-677``;
                  ``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:52``:
                  one increment per AON clock tick). Controls: CTRL-WDT-HALT-CTRL
                  (both thresholds read back 0xFFFF_FFFF and
                  ``WDOG_CTRL`` reads back enable and ``pause_in_sleep``, every
                  ``sberror`` 0; before each read, a debug-master write to SRAM
                  word 0 leaves ``sbdata0`` at a sentinel that differs from the
                  written fields), CTRL-WDT-HALT (``dmstatus.allhalted`` reads 1
                  before and after the samples and no retirement shows on the
                  trace port between them) and CTRL-WDT-HALT-RESUME
                  (``dmstatus.allresumeack`` reads 1 after ``resumereq`` and a
                  retirement follows).
  CHK-DBG-RST   : (entry C) after a ``dbg_rstb_i`` pulse ``dmactive`` reads 0, a
                  retirement follows on the trace port, and the
                  ``sep_cpu_reset_n`` and ``sep_reset_n`` taps and the core
                  reset ``core_rst_l`` (bit 6 of ``cpu_ndmreset_probe_o``,
                  which the debug module can also drive) stay high from
                  the start of the pulse to the readback
                  (``hw/sys/sep/doc/reset_controller.adoc:45-55``, the terms of
                  ``sep_reset_n`` and ``sep_cpu_reset_n``; ``:82``,
                  ``dbg_rstb_i``). Controls:
                  ``dmactive`` reads 1 before the pulse; one read request of
                  ``dmcontrol`` and no other request shows on the DTM tap, and
                  ``dmactive`` reads 1 after a write of 1, so the 0 comes from
                  the debug module and not from a held TAP; the ``wdt_rst_ni_i``
                  pulse of step 12 drops the ``sep_cpu_reset_n`` tap and the
                  core reset; the cold
                  reset holds the ``sep_reset_n`` tap low until its release.
  CHK-DBG-ALIAS-MOVE : (entry S) after the bench LSU master moves
                  ``SEP_LOCAL_BASE_ADDR`` to the drawn base B, a debug-master
                  access at B (32 and 64 bits) reaches SRAM word 0: graded as
                  CHK-DBG-SBA, and on the PR-DBG-IN/PR-DBG-OUT tap pair at
                  ``u_dbg_local_alias_remap`` the input address B leaves as
                  0x1000_0000 (``hw/sys/sep/doc/memory_map.adoc``, local alias;
                  ``hw/sys/sep/doc/cpu.adoc``, chapter introduction).
  CHK-DBG-ALIAS-OLD  : (entry S) with the base at B, a debug-master read and
                  write at the old alias 0xD000_0000 pass the remap unchanged:
                  the PR-DBG-OUT address equals the PR-DBG-IN address.
  CHK-DBG-ALIAS-BELOW: (entry S) the same for B - 8, just below the moved window.
                  Control of both: in the CHK-DBG-ALIAS-MOVE leg the same tap
                  pair shows a rewritten address.
  CHK-ALIAS-OUTSIDE: (entry S) the OLD and BELOW addresses lie in 0xD000_0000
                  to 0xFFFF_FFFF outside the window at B, so they reach no
                  target (``hw/sys/sep/doc/cpu.adoc:70-76``; the window runs
                  from B to 0xFFFF_FFFF, ``:59-68`` and the
                  ``SEP_LOCAL_BASE_ADDR`` description,
                  ``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl``):
                  ``sberror`` is not 0 after the write and after the read,
                  SRAM word 0 (``sram_word0_probe_o``) is unchanged over both,
                  and the read shows one R beat on PR-DBG-SB whose 32-bit lane
                  is not the low word of SRAM word 0 (``sbdata0`` keeps its
                  value on a bus error, so it is logged only). The
                  write value differs from that low word, so a write that lands
                  changes it. The debug system-bus error code is not stated, so
                  only a non-zero ``sberror`` is graded. Control: the
                  CHK-DBG-ALIAS-MOVE leg reaches the SRAM word with
                  ``sberror`` 0 and changes it.
  CHK-DBG-POOL-RD : (entry S) one 64-bit debug-master read of the entropy-pool
                  ``STATUS`` (``hw/sys/sep/doc/entropy_pool.adoc:34``,
                  non-destructive; ``:40-41``, one 64-bit access) shows one AR at
                  ``STATUS`` with ARSIZE 3 and one R beat (its code logged as
                  ``rresp``) on PR-DBG-SB, ``sberror`` 0, the bench LSU 64-bit reads of ``STATUS`` before
                  and after it agree, and ``sbdata`` equals both on the
                  ``STATUS`` fields
                  (``hw/sys/sep/doc/assets/sep_axi_connectivity.svg:149``).
  CHK-DBG-POOL-WR : (entry S) one 64-bit debug-master write of a drawn word to
                  ``STATUS`` shows one AW at ``STATUS`` and one W beat on
                  PR-DBG-SB, and its B beat answers SLVERR
                  (``hw/sys/sep/doc/entropy_pool.adoc:38-39``); ``sberror`` is
                  not 0 (RISC-V debug ``sbcs.sberror``, EL2 debug module, PRM
                  cited at ``hw/sys/sep/doc/cpu.adoc:23`` at the vendored core
                  revision (the ``veer_el2`` ``rev`` in ``Bender.yml``),
                  upstream ``tt-Cores-VeeR-EL2`` ``docs/source/debugging.md``,
                  sbcs table), and the LSU read of ``STATUS`` after it equals the
                  one before it on the fields. The word differs from that read
                  on the fields, so a write that wrongly lands changes the read
                  and fails the compare.
  CHK-DBG-EXT   : (entry S) a debug-master 64-bit read and write of a drawn word
                  of the extension window above the eFuse shim, once with the
                  bench responder set to OKAY and once to SLVERR. Each access
                  leaves once on PR-EXT at the issued address (AR with ARLEN 0
                  and ARSIZE 3, or AW and one W beat with the written data and
                  all strobes) (``hw/sys/sep/doc/fabric.adoc:172-175``), and the
                  PR-DBG-SB R or B beat carries the code the port returned, and
                  the R beat its word (``hw/sys/sep/regs/include/sep_memory_map.rdl:50``
                  ADOPTER, ``doc/trm/src/memory_map.adoc:188``: the
                  adopter's implementation answers). ``sberror`` is 0 for OKAY
                  and not 0 for SLVERR; an OKAY read returns the word in
                  ``sbdata``. The reply on PR-EXT-RSP is the bench value (CTL).
  CHK-DBGID-SHIM: (entry S, initiator-mix leg) the debug master writes a drawn
                  word (not the value before) to the eFuse SHIM register at
                  the base of the external window with 32 bits and the bench
                  LSU master reads it back; the bench LSU master then writes a
                  second drawn word, and a debug-master read returns that word
                  in ``sbdata`` and the bench LSU master reads it back. Both
                  debug-master accesses end with ``sberror`` 0. The
                  register is one 32-bit RW field
                  (``hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl``;
                  ``hw/sys/sep/doc/memory_map.adoc:164-170``); the debug master
                  reaches ``efuse_shim``
                  (``hw/sys/sep/doc/assets/sep_axi_connectivity.svg:159-164``).
                  After the instance the bench LSU master writes the RDL reset
                  value back (CTRL-RESTORE).
  CHK-DBGID-EXT : (entry S, initiator-mix leg) with the bench responder set to
                  OKAY, a debug-master 64-bit write and then a bench LSU 64-bit
                  write of two drawn words to one drawn word of the extension
                  window each leave once on PR-EXT at the issued address with
                  one W beat of the written data and all strobes
                  (``hw/sys/sep/doc/fabric.adoc:172-175``); ``sberror`` is 0
                  and the LSU write answers OKAY, the responder code
                  (``hw/sys/sep/regs/include/sep_memory_map.rdl:50``, ADOPTER). The AWID
                  of each on PR-EXT is logged on INFO-DBGID-EXT: no
                  specification states it.
  CHK-DBGID-EXT-RD: (entry S, initiator-mix leg) with the bench responder set to
                  OKAY and a drawn reply word per read, a debug-master 64-bit
                  read and then a bench LSU 64-bit read of one drawn word of the
                  extension window each leave once on PR-EXT as one AR at the
                  issued address and no AW
                  (``hw/sys/sep/doc/fabric.adoc:172-175``), and each returns its
                  reply word: in ``sbdata`` with ``sberror`` 0, and in the LSU R
                  beat with RRESP OKAY, the responder code
                  (``hw/sys/sep/regs/include/sep_memory_map.rdl:50``, ADOPTER).
                  The port ARLEN and ARSIZE are logged, not graded.
                  CTRL-DBGID-EXT-RD-ORDER: during the debug-master read one AR
                  at the word leaves on PR-DBG-SB and none on PR-LSU-XBAR, during
                  the LSU read one on PR-LSU-XBAR and none on PR-DBG-SB, and
                  PR-EXT shows one AR for each; the ARIDs are logged.
  CHK-DBGID-EFUSE-RD: (entry S, initiator-mix leg) the bench LSU master
                  writes a drawn word other than the RDL reset value to the eFuse
                  ``EFUSE_READ_REQ_TIMEOUT``; a debug-master 32-bit read returns
                  it in ``sbdata`` with ``sberror`` 0, and a bench LSU read
                  after it returns it too, both under the RDL field mask (every
                  field sw=rw, hw=r,
                  ``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:161-176``). After
                  the instance the bench LSU master writes the RDL reset value
                  back (CTRL-RESTORE). CTRL-DBGID-EFUSE-RD-ORDER: PR-DBG-SB shows
                  one AR at the register for the debug-master read and
                  PR-LSU-XBAR one AR at the register for the LSU read after it.
  CHK-DBGID-POOL-WR: (entry S, initiator-mix leg) with one inbound filter
                  entry programmed to admit the 8 bytes of the entropy-pool ``STATUS``
                  (read and write allowed, ``allow_ns`` 0, AxPROT 0), 64-bit
                  writes of drawn words to ``STATUS`` by the debug master, the
                  bench LSU master, the SMN-inbound master and the bench LSU
                  master, in that order: each LSU and SMN-inbound write answers
                  SLVERR and the debug-master write ends with ``sberror`` not 0
                  (``hw/sys/sep/doc/entropy_pool.adoc:38-39``; ``sberror`` as
                  for CHK-DBG-POOL-WR), the SMN-inbound write shows one AW at
                  ``STATUS`` on PR-XEXT (it reached the local crossbar,
                  ``hw/sys/sep/doc/fabric.adoc:66-77``;
                  ``sep_axi_connectivity.svg:146-151``), and the bench LSU
                  reads of ``STATUS`` before and after the writes agree on the
                  fields. Each word differs from the first read on the fields.
                  Entry S preloads the TEST_DEV shadow, in which
                  ``feat_ctrl.sep_debug`` is 1, so the inbound filter is
                  skipped (``hw/sys/sep/doc/fabric.adoc:260-262``) and no term grades
                  the filter entry.
  CHK-DBGID-POOL-RD: (entry S, initiator-mix leg) an SMN-inbound 64-bit read of
                  ``STATUS`` shows one AR at ``STATUS`` on PR-XEXT and returns
                  the ``STATUS`` fields of the bench LSU reads before and after
                  it (``hw/sys/sep/doc/entropy_pool.adoc:34``, non-destructive).
                  The read response code is logged (``rresp``), not graded.
                  The leg disables the filter entry after the read.
  CHK-DBG-ABR-WR: (entry S, ABR leg) a debug-master 32-bit write of a drawn
                  word to ABR ``global_intr_en_r`` (two RW fields, reset 0,
                  ``vendor/chipsalliance/adams-bridge/upstream/src/abr_top/rtl/abr_reg.rdl:476-485``)
                  shows one AW at the register and one B beat OKAY on
                  PR-DBG-SB, ``sberror`` reads 0, and the bench LSU master then
                  reads the drawn word on the field mask (a 32-bit access
                  writes one register, ``hw/sys/sep/doc/adams_bridge.adoc:65-67``;
                  the debug master reaches ``sep_crypto``,
                  ``sep_axi_connectivity.svg:128-129``). CTRL-DBG-ABR-PRE: the
                  bench LSU master reads the reset value 0 before the write, so
                  the write changes the register.
  CHK-DBG-ABR-RD: (entry S, ABR leg) the bench LSU master writes a second
                  drawn word that differs from the first and from the reset
                  value on the field mask and reads it back, and ``sbdata0``
                  read over the DMI (no read trigger set) still holds the
                  whole first word and differs from the second on the field
                  mask. A debug-master write to SRAM word 0 then leaves
                  ``sbdata0`` at a sentinel that differs from the second word
                  on every bit of the field mask, with ``sberror`` 0. A
                  debug-master 32-bit read of the register then shows one AR at
                  the register and one R beat OKAY on PR-DBG-SB, ``sberror``
                  reads 0, and the R-beat lane and ``sbdata`` both carry the
                  second word on the field mask, so a read that leaves
                  ``sbdata`` unchanged fails.
                  CTRL-DBG-ABR-REACH: PR-DBG-SB shows exactly that AW and that
                  AR, and PR-LSU-XBAR shows no AR or AW in the ABR aperture over
                  the two debug-master windows, so the debug master issued both
                  accesses. The leg writes the reset value back after the
                  windows and reads it (CTRL-RESTORE). The per-event interrupt
                  enables stay 0, so no ABR interrupt rises (``abr_reg.rdl:670-683``).
  CHK-DBG-NC    : (entry S) a debug-master 64-bit read and write at the boot ROM
                  base and at a drawn ICCM word: each shows its request on
                  PR-DBG-SB (one AR, or one AW and one W, at the issued address)
                  and its returned R or B beat, while PR-ROM and PR-XBAR-TCM take
                  no handshake (``hw/sys/sep/doc/assets/sep_axi_connectivity.svg``:
                  the ``cpu_tcm`` row, ``:93-98``, has only the DMA dot, and the
                  boot ROM row, ``:166-169``, the IFU and LSU dots). Positive
                  probes on the same tap objects, before the graded accesses and
                  outside every window: an LSU read of the boot ROM base gives a
                  PR-ROM request, and a secure DMA copy of one SRAM word to the
                  ICCM word gives a PR-XBAR-TCM AW (the DMA reaches ``cpu_tcm``,
                  ``:98``); each count must be at least 1. The response
                  code, ``sberror`` and read data are logged only
                  (``INFO-DBG-NOTCONN``). Not graded; no open specification
                  question.
  CHK-DBG-REMAP : (entry S) with AP region i and STEE region j programmed (valid,
                  drawn offset O at or above 4 GiB) and an outbound filter pair
                  over each remapped word, a debug-master 64-bit write and read
                  of word a of each region leave once on PR-OUT at
                  ``{O[55:19], a[18:0]}`` with AxUSER 0 in all 12 bits (``OTHERS``)
                  and NS 1 (AP) or the inverse of bit 55 of the remapped address
                  (STEE), and the W beat carries the written word
                  (``hw/sys/sep/doc/fabric.adoc:189-192``, ``:328-329``,
                  ``:336-337``). The reply on PR-OUT-RSP is the bench outbound
                  responder's (CTRL-DBG-REMAP-RSP: one B beat, or one R beat with
                  ``last`` 1, that answers OKAY).
  CHK-DBG-REMAP-SBERROR: (entry S) for each remap access whose CTRL-DBG-REMAP-RSP
                  reply is OKAY, ``sberror`` is 0 (RISC-V debug ``sbcs.sberror``,
                  through the EL2 PRM, as for CHK-DBG-EXT). The line also logs the
                  ``sbdata`` word of the read.
  CHK-DBG-OUT-BLOCKED: (entry S) with the AP and STEE filter pairs over the
                  remapped words of CHK-DBG-REMAP, a debug-master 64-bit read of
                  the next 8-byte granule of each region (local address bit 3
                  inverted) matches no enabled outbound filter entry (every
                  entry resets disabled, ``hw/ip/axi_filter/regs/filter_ctrl.rdl``),
                  so the filter blocks it (``hw/sys/sep/doc/fabric.adoc:253-258``):
                  one AR with the address of that granule shows on PR-DBG-SB,
                  no AR or AW leaves on PR-OUT, no reply on PR-OUT-RSP, one R beat
                  on PR-DBG-SB answers DECERR
                  (``hw/ip/axi_filter/doc/index.adoc:148-153``) and ``sberror``
                  is not 0.
  CHK-DBG-SBA-ISO: (entry S) with ``hmac_sw_rst_n`` written 0, a debug-master
                  4-byte read and write of HMAC ``MSG_LENGTH_LOWER`` each show
                  one AR or AW with the address of the register and
                  one R or B beat on PR-DBG-SB that answers SLVERR, the R beat
                  carries 0x1501A7ED in the 32-bit lane of the access, and
                  ``sberror`` is not 0 (``hw/sys/sep/doc/reset_controller.adoc:142-144``:
                  new transactions on an isolated path complete with SLVERR and
                  that read data; the HMAC host path is isolated, ``:156``;
                  the debug master reaches ``sep_crypto``,
                  ``hw/sys/sep/doc/assets/sep_axi_connectivity.svg:129``).
  CHK-DBG-SBA-REG: (entry S) 64-bit debug-master read and write of
                  ``START_ADDR`` of a disabled, unlocked inbound filter entry
                  and of ``DEMOTE_2``: one R or B beat each (its code logged as
                  ``resp``, not graded) and ``sberror`` reads 0;
                  before the instance the bench LSU master writes a drawn
                  non-zero ``start_addr`` and one drawn ``DEMOTE_2`` bit in
                  [63:2] (CTRL-DBG-SBA-PRELOAD: both read back non-zero), and
                  the read returns in ``sbdata`` the value the bench LSU
                  master read after that preload; after the write the bench LSU
                  master reads the written value on the ``start_addr`` field,
                  rounded to the granule only when START and END share one
                  (``hw/ip/axi_filter/regs/filter_ctrl.rdl:94-102``), and for
                  ``DEMOTE_2`` the value before OR the drawn bit (every field
                  ``onwrite = woset``,
                  ``hw/sys/sep/regs/blocks/sep_lifecycle_ctrl/sep_lifecycle_ctrl.rdl:22-45``).
                  The debug master reaches the system CSRs and ``sep_crypto``
                  (``hw/sys/sep/doc/fabric.adoc:295``;
                  ``sep_axi_connectivity.svg:129``, ``:136``).
  CHK-DBG-SBA-CRYPTO: (entry S) the debug master reaches every crypto-port
                  target (``sep_axi_connectivity.svg:129``). For the read-write
                  ``INTR_ENABLE`` of OTBN, KMAC, CSRNG, EDN and the entropy
                  source and the eFuse ``EFUSE_READ_REQ_TIMEOUT`` (sw=rw, no
                  hardware write): a 4-byte debug-master write of a drawn word
                  that the bench LSU master reads back under the RDL field mask,
                  and a debug-master read that returns, under the mask, the drawn
                  word the bench LSU master wrote just before, which differs from
                  the debug-master word and from the RDL reset under the mask;
                  ``sberror`` reads 0 for both. A target whose mask has one bit
                  has no such third value: its read returns the debug-master word
                  under the mask with one AR beat at the target address on
                  PR-DBG-SB. Two debug-master writes of 0 to the shadowed AES
                  ``CTRL_AUX_SHADOWED`` each show one AW at the register and one
                  B beat that answers OKAY on PR-DBG-SB with ``sberror`` 0, and
                  the bench LSU master reads the RDL reset before them and 0
                  after them. A
                  read and a write of the TRNG window base, which answers DECERR
                  with no TRNG fitted (``hw/sys/sep/doc/memory_map.adoc:91-93``;
                  read word 0xBADCAB1E, TRNG note of ``sep_memory_map.rdl``) each
                  show one AR or AW at that address and one R or B beat with that
                  code, the read that word in the
                  32-bit lane of the access, and ``sberror`` not 0. A read and a
                  write of a drawn word of the Reserved row after the OTBN window
                  each show one AR or AW at that word and one R or B beat on
                  PR-DBG-SB; the memory-map cell is stated at the SEP inbound AXI
                  port (``hw/sys/sep/doc/memory_map.adoc:71-74``),
                  so INFO-DBG-SBA-CRYPTO-HOLE logs the code, the read lane and
                  ``sberror`` of the debug master.
  CHK-DBG-AXPROT: (entry S) every AR and AW of each debug-master instance on
                  PR-DBG-SB carries AxPROT 0b001
                  (``hw/sys/sep/doc/cpu.adoc``, table ``sep-cpu-axprot-table``).
                  An instance whose debug master only writes carries no AR.
  CHK-DBG-SEPDBG-SBA: (entry S_SEPDBG, ``_sepdbg_open``) the debug-master write
                  of ``wval`` to SRAM word 0 ends with ``sberror`` 0 and the
                  probe reads ``wval``; the sentinel write ends with ``sberror``
                  0 and the probe reads the sentinel; after the bench LSU master
                  writes ``wval`` back, the debug-master read ends with
                  ``sberror`` 0 and returns ``wval``, and the probe still reads
                  it. With SEP core debug permitted the debug module takes DMI
                  requests (``hw/sys/sep/doc/cpu.adoc:302-306``,
                  ``hw/sys/sep/doc/port_table.adoc:48``). ``_sepdbg_closed``
                  grades CHK-DBG-SEPDBG-BLOCKED in its place.
  CHK-DBG-SEPDBG-BLOCKED: (entry S_SEPDBG, ``_sepdbg_closed``) the bench LSU
                  master writes a drawn word to SRAM word 0, and the leaf writes
                  ``dmcontrol.dmactive`` = 1. A debug-master write of ``wval``
                  and a debug-master read of SRAM word 0 then do not reach it.
                  The probe reads the LSU word after each access, and
                  ``sbaddress0`` does not read back the target address. The
                  read returns neither the LSU word nor ``wval``. The DTM
                  request tap (``dmi_req_probe_o``) shows no request, and
                  PR-DBG-SB shows no beat. When SEP core debug is disabled, the
                  TAP is held in reset and the debug module takes no DMI request
                  (``hw/sys/sep/doc/lifecycle_controller.adoc:800-809``,
                  ``hw/sys/sep/doc/cpu.adoc:302-306``,
                  ``hw/sys/sep/doc/port_table.adoc:48``). TDO of the held TAP
                  reads 0, which decodes as DMI status 0 with data 0, so
                  ``sberror`` is logged only. The check fails when the TAP hold
                  and the debug-module reset hold are both missing, and passes
                  when one of them is in place. CTRL-DBG-SEPDBG-STIM shows the
                  ``dmi`` scans at the TAP pins, ``dmi_core_enable_i`` at 1 and
                  the LSU word on the probe.
                  In ``_sepdbg_open`` the same accesses reach the word.
                  CHK-TAP-HELD, CHK-DM-HOLD-RESET and CHK-DMI-CORE-EN-GATE grade
                  the TAP hold, the reset hold and the enable gate one by one.
  CHK-DMI-CORE-EN-GATE: (entry S_SEPDBG) with ``dmi_core_enable_i`` = 1, on every
                  ``clk_i`` sample from the sense control to the last access of
                  the entry, the DMI core enable of the CPU
                  (``dmi_core_en_probe_o``) reads 0 while
                  ``dbg_disable_stap_sep_o`` reads 1, and 1 while it reads 0
                  (``hw/sys/sep/doc/cpu.adoc:303-306``,
                  ``hw/sys/sep/doc/port_table.adoc:48``). ``_sepdbg_closed`` has
                  the level 1 only; ``_sepdbg_open`` has both levels. An X or Z
                  on one of the three signals fails.
  CHK-DM-HOLD-RESET: (entry S_SEPDBG, ``_sepdbg_open``) with ``dmcontrol.dmactive``
                  read back as 1 and ``sbcs.sbbusy`` 0 (CTRL-DM-HOLD-SET), the
                  bench LSU master sets the ``SYS_DIS.sep_debug`` shadow bit and
                  then ``DEMOTE_1.demote``, so ``dbg_disable_stap_sep_o`` reads
                  0, 1, 0. After a Test-Logic-Reset the first DMI access is a
                  read of ``dmcontrol``, and ``dmactive`` reads 0: the debug
                  module is in reset while the level is 1, and each period with
                  SEP core debug permitted starts at its reset values
                  (``hw/sys/sep/doc/cpu.adoc:327-331``,
                  ``hw/sys/sep/doc/lifecycle_controller.adoc:807-809``; reset
                  value 0 of ``dmactive``: RISC-V Debug Specification 0.13,
                  ``dmcontrol``, the version of ``dmstatus.version`` 2,
                  ``hw/sys/sep/doc/cpu.adoc:324``). The DTM request tap
                  shows that one read and no other request from before the
                  close, and ``rst_ni`` and ``dbg_rstb_i`` read 1 on every
                  ``clk_i`` sample from the sense control, so no ``dmcontrol``
                  write and no other reset clears the bit. A write of 1 then reads back 1, so the 0 is not
                  the TDO of a held TAP.

The expected values are the drawn write values, the addresses of the generated
register map and the rules of the specification; no expected value is read
from the DUT except the independent-path reads of a live register. The
responses of the PIC base, the hole word and the word past the secure DMA map
are logged only; the specification states no debug-master response for them.

FCOV: each graded instance runs in its own owner window, opened before its
first access. The cells of the debug points and of the DMI points that the
instance hits are held by the sampler; the leaf releases the cells its checks
grade (``set_dbg_sba_pass``) and the debug AxPROT values
(``set_dbg_axprot_pass``) only after every check of the instance passed, then
closes the window. A FAIL closes the window first, and no later window opens.

Randomization (``SepSeededRng`` from the run seed): the order of the seven
targets, the size order of each SRAM target, every write value (redrawn while
it equals the value before the write), the LSU value ``new`` of each access
(redrawn while it equals the write value in the graded bits), the set-up value
of SRAM word 0, the moved base B (16 MiB aligned, 0xD100_0000 to 0xFF00_0000:
every legal base other than the reset value, ``hw/sys/sep/doc/cpu.adoc:59-68``;
4 KiB is required, and 16 MiB keeps the moved alias of SRAM
word 0 inside the window, which ends at 0xFFFF_FFFF and shortens as B rises,
while the reset alias and B - 8 stay below it), the size order of the
moved-alias leg and, per outside access, its 32-bit write value (redrawn while
it equals the low word of SRAM word 0). After the alias legs
the leaf draws, in this order: the reset-controller and CSID values, the
extension word and its reply and write words, the ICCM word, the DMA probe word,
the write words of the boot ROM and ICCM legs, and for AP then STEE the region,
the word offset, the remap offset and the write word; then for the logged leg
the hole word, the disabled inbound filter entry, the DEMOTE_2 rsvd bit,
the write word of each target, the preload ``start_addr`` (4 KiB aligned,
non-zero) and the preload DEMOTE_2 bit (redrawn while it equals the rsvd
bit). Every leg runs on every seed. Entry C uses
only the uncore DMI write data, which no check grades. The SEP_DBG access
entries draw their write word: ``_sepdbg_open`` redraws it while it equals SRAM
word 0 before the write. ``_sepdbg_closed`` draws the LSU word (redrawn while it
is 0), then its write word (redrawn while it is 0 or equals the LSU word). Every
entry also draws, from a separate stream of the seed, the TCK period (whole ps,
a multiple of 4, above 3 and below 8 clk_i periods, never a multiple of the
clk_i period) and the start phase of the first TAP operation after a clk_i
rising edge (0 to the period less 1 ps); these change TAP timing only and no
check grades them. Entry S draws, from a third stream
of the seed, the order and offsets of the narrow accesses, their write values
and LSU words, and the 128-bit write word, and from a fourth stream the
initiator-mix draws: the two SHIM words (redrawn while equal to the value
before or to each other), the extension word with its reply and two write
words, from a fifth stream the ABR write word (redrawn while it is 0 on the
field mask), and from two more streams the pool write word and the four pool
write words of the initiator mix (each redrawn while it equals the ``STATUS``
read on its fields). The extension-port read pair, the eFuse register read pair
and the crypto-port targets of entry S each draw from their own stream. Every
entry runs one seed per regression.

VCS only (``tools = ["vcs"]``), ``+skip_fuse_sense`` except the two SEP_DBG
access entries, which sense their preload image and compare the sensed
shadow to it (CHK-SENSE-BACKDOOR). Entries C and S also preload the shadow
with the TEST_DEV image (``+sep_shadow_reg_preload``): the core debug TAP is
held in reset while SEP core debug is disabled, as it is at the skip-sense
reset decode. The leaf fails on a build without the full ``sep_cpu``.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, Timer
from env.sep_axi_agent import SepAxiOp
from env.sep_efuse_plan import DFT_GATE_BITS, shadow_addr
from env.sep_efuse_test_lib import SepEfuseFd
from env.sep_fabric_common import (
    FILTER_ADDR_MASK,
    OTHERS_SOURCE_ID,
    OUTBOUND_MBX_MAGIC,
    RESP_DECERR,
    RESP_OKAY,
    RESP_SLVERR,
    SEP_SOURCE_ID,
    granule8,
    lsu_attrs,
    outbound_ns,
)
from env.sep_fabric_tap import SepFabricTap, TapMark, check_axprot
from env.sep_fcov_gate import (
    close_graded_window,
    dbg_sba_bits,
    open_graded_window,
    set_dbg_axprot_pass,
    set_dbg_sba_pass,
)
from env.sep_field_compare import field_compare, lane32
from env.sep_filter_model import FilterEntry
from env.sep_jtag_dmi import (
    DM_DMCONTROL,
    DM_DMSTATUS,
    DM_SBADDRESS0,
    DM_SBCS,
    DM_SBDATA0,
    DM_SBDATA1,
    DMCONTROL_DMACTIVE,
    DMCONTROL_HALTREQ,
    DMCONTROL_RESUMEREQ,
    DMI_OP_READ,
    DMI_OP_WRITE,
    DTMCS_BITS,
    IR_DMI,
    IR_DTMCS,
    IR_WIDTH,
    PIN_MAP,
    SBCS_SBACCESS_LSB,
    SBCS_SBBUSY,
    SBCS_SBBUSYERROR,
    SBCS_SBERROR_LSB,
    SBCS_SBERROR_MASK,
    SBCS_SBREADONADDR,
    DmiError,
    SepJtagDmi,
)
from env.sep_rom_image import rom_word_with_parity
from env.sep_seeded_rng import SepSeededRng
from ocah_jtag_vip import OcahJtagMasterDriver, OcahJtagMasterMonitor
from sep_base_test import sep_base_test
from sep_reg_meta import (
    INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0,
    SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0,
    SEP_RESET_CTRL,
    RegBlock,
    sym,
)
from seq_lib.sep_abr_bus_seq import ABR_WINDOW, GLOBAL_INTR_EN
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_dma_ops import SepDmaOps, SepMemWords
from seq_lib.sep_fabric_csr_bank_seq import (
    AP_BASE,
    DBW_LSB,
    DBW_MASK,
    F_ALLOW_BURST,
    F_ENTRY_ENABLED,
    FILTER_CONFIG,
    FILTER_END_ADDR,
    FILTER_START_ADDR,
    FILTER_STRIDE,
    INFILT_BASE,
    INFILT_ENTRIES,
    REMAP_ATTRS,
    REMAP_STRIDE,
    STEE_BASE,
)
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank
from seq_lib.sep_lcc_inbound_filter_gating_seq import SepLccDemoteSeq
from seq_lib.sep_outbound_remap_seq import (
    AP_REGION_BASE,
    IDX_START,
    N_REGIONS,
    STEE_REGION_BASE,
)
from seq_lib.sep_wdt_aon_seq import WDT_CDC_CLKS

TEST = "sep_debug_master_target_matrix_test"

_CPU_CTRL = RegBlock("SEP_CPU_CTRL")
_WDT = RegBlock("WDT_TIMER")
WDT_BARK = _WDT.addr("WDOG_BARK_THOLD")
WDT_BITE = _WDT.addr("WDOG_BITE_THOLD")
WDT_CTRL = _WDT.addr("WDOG_CTRL")
WDOG_CTRL_FIELDS = _WDT.mask("WDOG_CTRL")
WDOG_EN = _WDT.field_mask("WDOG_CTRL", "enable")
WDOG_PAUSE = _WDT.field_mask("WDOG_CTRL", "pause_in_sleep")
# Bark and bite thresholds of the debug-halt leg: no count of the leaf reaches them.
WDOG_FAR = 0xFFFF_FFFF
COUNT_MASK = _WDT.field_mask("WDOG_COUNT", "count")
# dmstatus fields (VeeR EL2 PRM debugging.md at the Bender pin bff44253, dmstatus table).
DMSTATUS_ALLHALTED = 1 << 9
DMSTATUS_ALLRESUMEACK = 1 << 17
_HMAC = RegBlock("HMAC")
_COLD = RegBlock("SEP_SCRATCH_WRAP_SCRATCH_COLD")
_DMA = RegBlock("SECURE_DMA")
_SPI = RegBlock("SPI_CONTROLLER")
_POOL = RegBlock("SEP_ENTROPY_POOL")

ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")
SRAM_WORD = sym("SEP_SRAM_MEM_BASE_ADDR")  # SRAM word 0: sram_word0_probe_o
# hw/sys/sep/doc/memory_map.adoc: 0xD000_0000 aliases 0x1000_0000; the alias of a
# direct address is the window base plus its offset from 0x1000_0000.
ALIAS_TARGET = sym("SEP_TOP_REG_MAP_BASE_ADDR")
LOCAL_BASE_ADDR = _CPU_CTRL.addr("SEP_LOCAL_BASE_ADDR")
LOCAL_BASE_RESET = _CPU_CTRL.reset("SEP_LOCAL_BASE_ADDR")
OLD_ALIAS = LOCAL_BASE_RESET + (SRAM_WORD - ALIAS_TARGET)
if SRAM_WORD % 8:
    raise RuntimeError("SRAM word 0 is not 8-byte aligned")

# Moved window base B (16 MiB aligned in [MOVED_LO, MOVED_HI]). The window runs
# from B to WINDOW_END and does not wrap (hw/sys/sep/doc/cpu.adoc:59-68).
WINDOW_END = 0xFFFF_FFFF
MOVED_ALIGN = 0x0100_0000
MOVED_LO = LOCAL_BASE_RESET + MOVED_ALIGN
MOVED_HI = (WINDOW_END + 1) - MOVED_ALIGN
if MOVED_LO <= OLD_ALIAS:
    raise RuntimeError("the reset alias of the SRAM word is not below the moved window")
if SRAM_WORD - ALIAS_TARGET + 8 > MOVED_ALIGN:
    raise RuntimeError("the moved alias of the SRAM word can fall past the window end")

# The five register targets, 32-bit only: (name, address, RDL field mask of the word).
REG_TARGETS = (
    ("WDOG_BARK_THOLD", _WDT.addr("WDOG_BARK_THOLD"), _WDT.mask("WDOG_BARK_THOLD")),
    ("HMAC_MSG_LENGTH_LOWER", _HMAC.addr("MSG_LENGTH_LOWER"), _HMAC.mask("MSG_LENGTH_LOWER")),
    ("SEP_SW_DEBUG", _CPU_CTRL.addr("SEP_SW_DEBUG"), _CPU_CTRL.mask32("SEP_SW_DEBUG")),
    ("SCRATCH_COLD_0", _COLD.addr("SCRATCH_0_"), _COLD.mask("SCRATCH_0_")),
    (
        "DMA_INTR_SRC_ADDR_0_0",
        sym("SECURE_DMA_INTR_SRC_ADDR_0_0__REG_ADDR"),
        _DMA.mask("INTR_SRC_ADDR_0"),
    ),
)
SRAM_TARGETS = (("SRAM_WORD", SRAM_WORD), ("SRAM_ALIAS", OLD_ALIAS))
for _n, _a, _m in REG_TARGETS:
    if _a % 4 or (_m & 0xFFFF_FFFF) == 0:
        raise RuntimeError(f"{_n}: not a 32-bit register word")

# SW_RESET_N (hw/sys/sep/regs/gen/adoc/blocks/sep_reset_ctrl.adoc:24-30, RW
# fields). The leg draws the OTBN, AES, HMAC, KMAC and Adams Bridge bits; KM
# stays held and the TRNG released (their reset values), because a KM release
# starts the Key Manager boot, which this leaf does not set up.
SW_RESET_N = SEP_RESET_CTRL.addr("SW_RESET_N")
SW_RESET_MASK = SEP_RESET_CTRL.mask32("SW_RESET_N")
SW_RESET_DEFAULT = SEP_RESET_CTRL.reset32("SW_RESET_N")
SW_RESET_FREE = 0
for _f in ("otbn_sw_rst_n", "aes_sw_rst_n", "hmac_sw_rst_n", "kmac_sw_rst_n", "abr_sw_rst_n"):
    SW_RESET_FREE |= SEP_RESET_CTRL.field_mask("SW_RESET_N", _f)
SW_RESET_FIXED = SW_RESET_DEFAULT & (
    SEP_RESET_CTRL.field_mask("SW_RESET_N", "km_sw_rst_n")
    | SEP_RESET_CTRL.field_mask("SW_RESET_N", "trng_sw_rst_n")
)
SPI_CSID = _SPI.addr("CSID")
SPI_CSID_MASK = _SPI.mask32("CSID")
SPI_CSID_RESET = _SPI.reset32("CSID")
# The register targets after the alias legs: (name, address, RDL field mask,
# fixed bits, drawn bits or None for every bit of the access, value restored
# after the instance).
APPENDED_TARGETS = (
    ("SW_RESET_N", SW_RESET_N, SW_RESET_MASK, SW_RESET_FIXED, SW_RESET_FREE, SW_RESET_DEFAULT),
    ("SPI_CSID", SPI_CSID, SPI_CSID_MASK, 0, None, SPI_CSID_RESET),
)

# Entropy pool STATUS (hw/sys/sep/regs/gen/adoc/blocks/sep_entropy_pool.adoc:25-29).
POOL_STATUS = sym("ENTROPY_POOL_STATUS_REG_ADDR")
POOL_STATUS_MASK = _POOL.mask("STATUS")

# Extension window above the eFuse shim (hw/sys/sep/doc/fabric.adoc:172-175).
EXT_BASE = sym("SEP_EXTERNAL_REG_MAP_BASE_ADDR")
EXT_FIRST = (EXT_BASE + sym("SEP_EXTERNAL_EFUSE_SHIM_CTRL_REG_MAP_SIZE") + 7) & ~7
EXT_LAST = EXT_BASE + sym("SEP_EXTERNAL_REG_MAP_SIZE") - 8
# The eFuse SHIM register at the base of the external window: one 32-bit RW field
# (hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl; hw/sys/sep/doc/memory_map.adoc:164-170).
SHIM_WORD = sym("SEP_EXTERNAL_EFUSE_SHIM_CTRL_REG_MAP_BASE_ADDR")
SHIM_RESET = sym("EFUSE_SHIM_CTRL_EFUSE_BANK_INIT_TIME_REG_DEFAULT") & 0xFFFF_FFFF
WORD32 = 0xFFFF_FFFF
# The inbound filter entry that admits the SMN-inbound accesses of the pool in the
# initiator-mix leg; the leg disables it again.
IN_ENTRY_POOL = 0
_DBGID_DRAW_SALT = 0x4442_4944
# Separates the extension-port read pair of the initiator-mix leg from the
# other streams of the same seed.
_DBGID_EXT_RD_SALT = 0x4445_5852
# Separates the eFuse register read pair of the initiator-mix leg from the other
# streams of the same seed.
_DBGID_EFUSE_RD_SALT = 0x4445_4652
# Separate the pool write words of the pool leg and of the initiator-mix leg from
# the other streams, so a redraw against the STATUS read moves no other draw.
_POOL_WR_SALT = 0x504F_4F4C
_DBGID_POOL_WR_SALT = 0x4450_574C
# The ABR register of the ABR leg: global_intr_en_r, fields error_en and notif_en,
# sw = rw, reset 0
# (vendor/chipsalliance/adams-bridge/upstream/src/abr_top/rtl/abr_reg.rdl:476-485).
# The per-event enables stay at their reset 0, so no ABR interrupt rises (:670-683).
ABR_GIE = GLOBAL_INTR_EN.addr
ABR_GIE_MASK = GLOBAL_INTR_EN.mask
ABR_GIE_RESET = sym("INTR_BLOCK_T_GLOBAL_INTR_EN_T_REG_DEFAULT")
_DBGABR_DRAW_SALT = 0x4442_4152

ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
ICCM_SIZE = sym("SEP_ICCM_MEM_SIZE")
# Liveness probe of the PR-XBAR-TCM tap: one 4-byte secure DMA copy from an SRAM
# word to the ICCM word (the DMA reaches cpu_tcm:
# hw/sys/sep/doc/assets/sep_axi_connectivity.svg:98).
DMA_PROBE_SRC = SRAM_WORD + 0x100
DMA_WORD_BYTES = 4
DMA_WIDTH_ENC = 2  # TRANSFER_WIDTH: 4-byte beats

# Targets of the step-22 leg. The specification states no debug-master response
# for PIC_BASE, HOLE and PAST (the memory-map codes are stated at the inbound
# port only), so those are logged; ISOLATED, FILT_START and LC_RSVD are graded.
PIC_BASE = sym("PIC_REG_MAP_BASE_ADDR")
HOLE_FIRST = 0x1080_4000  # unmapped words above the secure DMA register map
HOLE_LAST = 0x108F_FFF8
DMA_PAST = sym("SECURE_DMA_REG_MAP_BASE_ADDR") + sym("SECURE_DMA_REG_MAP_SIZE")
HMAC_RST_FIELD = SEP_RESET_CTRL.field_mask("SW_RESET_N", "hmac_sw_rst_n")
# A new transaction on an isolated path completes SLVERR with this read data in
# each 32-bit word (hw/sys/sep/doc/reset_controller.adoc:142-144).
ISO_DATA = 0x1501_A7ED
# Every DEMOTE_2 field is sw=rw with onwrite=woset
# (hw/sys/sep/regs/blocks/sep_lifecycle_ctrl/sep_lifecycle_ctrl.rdl:22-45), so a
# set bit stays set; that write is the last access of the leaf.
DEMOTE_2 = sym("SEP_LIFECYCLE_CTRL_DEMOTE_2_REG_ADDR")
F_LOCKED = INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.field_mask("FILTER_CONFIG", "locked")

# Crypto-port targets of the debug master (CHK-DBG-SBA-CRYPTO). Each field of a
# read-write target is sw=rw with no hardware write, so a read returns the last
# written value; the target gets its RDL reset value back afterwards.
_CRYPTO_SALT = 0x4352_5950
CRYPTO_RW_TARGETS = tuple(
    (f"{blk}.{reg}", RegBlock(blk).addr(reg), RegBlock(blk).mask32(reg), RegBlock(blk).reset32(reg))
    for blk, reg in (
        ("OTBN", "INTR_ENABLE"),
        ("KMAC", "INTR_ENABLE"),
        ("CSRNG", "INTR_ENABLE"),
        ("EDN", "INTR_ENABLE"),
        ("ENTROPY_SOURCE", "INTR_ENABLE"),
        ("SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL", "EFUSE_READ_REQ_TIMEOUT"),
    )
)
# The eFuse register of the initiator-mix read pair: every field sw=rw, hw=r
# (hw/ip/efuse/regs/efuse_interface_ctrl.rdl:161-176).
_EFUSE_CTRL = RegBlock("SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL")
EFUSE_RD_TIMEOUT = _EFUSE_CTRL.addr("EFUSE_READ_REQ_TIMEOUT")
EFUSE_RD_TIMEOUT_MASK = _EFUSE_CTRL.mask32("EFUSE_READ_REQ_TIMEOUT")
EFUSE_RD_TIMEOUT_RESET = _EFUSE_CTRL.reset32("EFUSE_READ_REQ_TIMEOUT")
# A shadowed register takes a value on the second of two equal writes.
_AES = RegBlock("AES")
AES_AUX = _AES.addr("CTRL_AUX_SHADOWED")
AES_AUX_MASK = _AES.mask32("CTRL_AUX_SHADOWED")
AES_AUX_RESET = _AES.reset32("CTRL_AUX_SHADOWED")
# The Reserved row between the OTBN window and AES.
CRYPTO_HOLE = sym("OTBN_REG_MAP_BASE_ADDR") + sym("OTBN_REG_MAP_SIZE")
CRYPTO_HOLE_WORDS = (sym("AES_REG_MAP_BASE_ADDR") - CRYPTO_HOLE) // 4
# With no TRNG fitted the TRNG window answers DECERR (hw/sys/sep/doc/memory_map.adoc:91-93)
# and the read word 0xBADCAB1E (TRNG note of sep_memory_map.rdl).
TRNG_BASE = sym("TRNG_REG_MAP_BASE_ADDR")
TRNG_RDATA = 0xBADC_AB1E

# AP and STEE output remap (hw/sys/sep/doc/fabric.adoc:189-192, :328-329).
REMAP_OFFSET_FIELD = SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0.field_mask(
    "REGION_REGION_ATTRS", "offset"
)
REMAP_VALID_FIELD = SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0.field_mask(
    "REGION_REGION_ATTRS", "valid"
)
REGION_MASK = (1 << IDX_START) - 1
ADDR_BITS = 56  # the outbound address width (hw/sys/sep/doc/fabric.adoc:183-184)
# (path, region window base, remap CSR base, outbound filter pair)
REMAP_PATHS = (
    ("ap", AP_REGION_BASE, AP_BASE, (0, 1)),
    ("stee", STEE_REGION_BASE, STEE_BASE, (2, 3)),
)

# AxPROT of the debug master (hw/sys/sep/doc/cpu.adoc, table
# sep-cpu-axprot-table).
AXPROT_DBG = 0b001


def _lsu_shape(addr: int, size: int, write: bool = False) -> dict:
    """Attributes of a VeeR EL2 LSU access of ``1 << size`` bytes at ``addr``.

    AxPROT 0b001 and SEP's source ID; the other attributes, WUSER on a write
    included, come from ``lsu_attrs``.
    """
    return {
        "prot": 0b001,
        "user": SEP_SOURCE_ID,
        "attrs": lsu_attrs(addr, size, write=write),
    }


# Narrow and unsupported-size system-bus legs (entry S). Byte offsets in SRAM
# word 0 are odd, halfword offsets are 2 or 6, so the two accesses set both
# low address bits (VeeR EL2 PRM debugging.md at the Bender pin bff44253, sbcs
# table: sbaccess 0 is 8-bit, 1 is 16-bit; sbaddress aligned to the size).
SB_BYTE_OFFS = (1, 3, 5, 7)
SB_HALF_OFFS = (2, 6)
_SB_DRAW_SALT = 0x5342_4E41
SBACCESS_128 = 4
SBACCESS_64 = 3
SBCS_SBACCESS_MASK = 0x7 << SBCS_SBACCESS_LSB
# sbcs.sbaccess128 [4] and sbaccess64/32/16/8 [3:0]. The EL2 PRM sbcs table
# (upstream tt-Cores-VeeR-EL2 docs/source/debugging.md at the Bender pin bff44253,
# the veer_el2 entry of Bender.yml; the PRM is not vendored) gives sbaccess128 = 0
# and the other four = 1.
SBCS_SBACCESS128 = 1 << 4
SBCS_SBACCESS_LE64 = 0xF
# sbcs.sberror 4: an access of unsupported size was requested (VeeR EL2 PRM
# debugging.md at the Bender pin bff44253, sbcs table).
SBERROR_SIZE = 4

# Trigger leg (entry C). CSR numbers and mcontrol fields: VeeR EL2 PRM
# debugging.md at the Bender pin bff44253, the tselect (0x7a0), tdata1 Match
# Control Register (0x7a1), tdata2 (0x7a2), dcsr (0x7b0) and dpc (0x7b1) tables.
CSR_TSELECT = 0x7A0
CSR_TDATA1 = 0x7A1
CSR_TDATA2 = 0x7A2
CSR_DCSR = 0x7B0
CSR_DPC = 0x7B1
# mcontrol: type 2, dmode 1, action 1 (enter Debug Mode), m 1, execute 1, match 0
# (address equal to tdata2).
MCONTROL_EXEC = (2 << 28) | (1 << 27) | (1 << 12) | (1 << 6) | (1 << 2)
MCONTROL_EXEC_LOAD_STORE = 0x7
# mcontrol.hit, set by the core when the trigger matches (VeeR EL2 PRM
# debugging.md at the Bender pin bff44253, Match Control Register, bit 20).
MCONTROL_HIT = 1 << 20
DCSR_CAUSE_LSB = 6
CAUSE_TRIGGER = 2
CAUSE_HALTREQ = 3
# ext_debug_bus_o bit of the core breakpoint status; observed only, no SEP
# document states the lane.
BRKPT_BIT = 258

# Cells each debug-master target releases after its check passes.
SBA_CELL = {
    "SRAM_WORD": "sram",
    "SRAM_ALIAS": "sram_alias",
    "MOVED_ALIAS": "sram_alias",
    "WDOG_BARK_THOLD": "wdt",
    "HMAC_MSG_LENGTH_LOWER": "hmac",
    "SEP_SW_DEBUG": "cpu_ctrl_sw_debug",
    "SCRATCH_COLD_0": "scratch_cold",
    "DMA_INTR_SRC_ADDR_0_0": "dma",
    "SW_RESET_N": "reset_ctrl_rw",
    "SPI_CSID": "spi_csid_rw",
}

# Environment choices (logged).
# The TCK period is a whole number of ps, a multiple of TCK_STEP_PS, strictly between
# TCK_MIN_CLKS and TCK_MAX_CLKS clk_i periods and never a multiple of the clk_i period.
TCK_STEP_PS = 4
TCK_MIN_CLKS = 3
TCK_MAX_CLKS = 8
_TCK_DRAW_SALT = 0x5443_4B50
TRST_TCK = 4  # TCK cycles of the jtag_trst_ni pulse
RETIRE_BOUND = 20_000  # clk_i cycles for a retirement on the trace port
PULSE_CLKS = 16  # clk_i cycles of the dbg_rstb_i and wdt_rst_ni_i pulses (test parameter)
TAP_BOUND = 2_000  # clk_i cycles for the sep_cpu_reset_n fall and rise
RST_HOLD = 20  # clk_i cycles of rst_ni low at bring-up
SETTLE = 8  # clk_i cycles after a system-bus access before a tap is read
DBG_LEVEL_BOUND = 64  # clk_i cycles from a debug close or open to its dbg_disable level
LABEL_HOLD = 2  # clk_i cycles a pass label holds its value
# sbcs reads while sbbusy is 1 (and DMI busy retries). A watchdog register sits in
# the clk_wdt_i domain (5 us period on this bench), so its access waits for the
# register CDC; a DMI read is two IR and two 41-bit DR scans, at least 0.4 us at the
# shortest drawn TCK, so 1024 reads bound it with margin.
SB_BUSY_READS = 1024
DMSTATUS_POLLS = 64  # dmstatus reads after a haltreq or resumereq before CTRL-MISSING
HALT_TICKS = 16  # clk_wdt_i rising edges between the two count samples of the halt leg
UNCORE_ADDRS = (0x50, 0x7F)  # lowest and highest 7-bit DMI address at or above 0x50
UNCORE_FIRST = UNCORE_ADDRS[0]
# dmi_req_probe_o (tb/sep_tb_signal_list.svh): bit 8 dmi_en, bit 7 dmi_wr_en,
# bits 6:0 dmi_addr of the DTM, before the core and uncore mux.
DTM_EN = 1 << 8
DTM_WR = 1 << 7
DTM_ADDR = 0x7F
# Core reset core_rst_l on cpu_ndmreset_probe_o.
NDM_CORE_RST_L = 1 << 6
# Two-instruction loop in ROM word 0: nop at the ROM base, jal x0, -4 at base + 4.
SPIN_WORD = (0xFFDF_F06F << 32) | 0x0000_0013
# dtmcs after the TAP reset: version 1, abits 7, dmistat 0, idle 0
# (hw/sys/sep/doc/cpu.adoc, table SEP core debug TAP; field positions: EL2 PRM at
# the veer_el2 rev in Bender.yml, upstream tt-Cores-VeeR-EL2
# docs/source/debugging.md, section 12.1.1.2, Table 12.3).
DTMCS_RESET = (7 << 4) | 1
# LC_DISABLE bit positions of SEP_DBG, CHIPLET_DBG and SIP_DBG (RDL fields
# sep_debug, chiplet_dbg, sip_debug of SEP_EFUSE_MAP LC_DISABLE).
SEP_DBG_BIT, CHIPLET_DBG_BIT, _, _, SIP_DBG_BIT = DFT_GATE_BITS


@dataclass
class _Access:
    target: str
    addr: int
    size: int
    mask: int
    before: int = 0
    wr: int = 0
    mid: int = 0
    new: int = 0
    new_rb: int = 0
    rd: int | None = None
    after: int | None = None
    sberr: tuple[int, int] = (0, 0)
    sb: tuple = ()
    # Whole SRAM word 0 (64 bits) at each independent read of an SRAM target, in
    # the order before, cpu_path, new_rb, cpu_path_end. Empty for a register.
    words: tuple = ()
    pair: tuple = ()
    # Drawn values are ``fixed | (draw & free)``; ``free`` None draws every bit.
    fixed: int = 0
    free: int | None = None


@dataclass(frozen=True)
class _DtmReq:
    """One DMI request on the DTM request tap and the enable levels of its cycle."""

    clk: int
    wr: int
    addr: int
    core_en: int
    uncore_en: int
    never: bool


def _h(v: int | None, w: int = 16) -> str:
    return "X" if v is None else f"0x{v:0{w}x}"


@pyuvm.test()
class sep_debug_master_target_matrix_test(sep_base_test):
    """DMI enable gates, debug-module system-bus targets and the debug reset."""

    def build_phase(self) -> None:
        # Entry S uses the bench LSU master as the independent register path; in
        # entry C the core owns the LSU.
        self.entry_c = "cpu_boot" in cocotb.plusargs
        self.gate_obs = "sep_dbg_gate_obs" in cocotb.plusargs
        self.tap_held = False
        self.build_env = not self.entry_c
        super().build_phase()

    # ---------------------------------------------------------------- set-up
    def _draw(self) -> None:
        seed = self.random_seed()
        self.rng = SepSeededRng(seed)
        self.logger.info("INFO-SEED seed=%d", seed)
        rng = self.rng
        targets = [n for n, _ in SRAM_TARGETS] + [n for n, _, _ in REG_TARGETS]
        rng.shuffle(targets)
        self.sram_sizes = {}
        for name, _ in SRAM_TARGETS:
            sizes = [4, 8]
            rng.shuffle(sizes)
            self.sram_sizes[name] = sizes
        self.target_order = targets
        self.sram_init = rng.getrandbits(64)
        self.moved_base = MOVED_LO + MOVED_ALIGN * rng.randrange(
            (MOVED_HI - MOVED_LO) // MOVED_ALIGN + 1
        )
        moved_sizes = [4, 8]
        rng.shuffle(moved_sizes)
        self.moved_sizes = moved_sizes
        self.logger.info("INFO-DRAW target_order=%s", ",".join(targets))
        self.logger.info(
            "INFO-DRAW sram_sizes=%s",
            " ".join(f"{n}:{'/'.join(str(s) for s in v)}" for n, v in self.sram_sizes.items()),
        )
        self.logger.info("INFO-DRAW sram_init=0x%016x", self.sram_init)
        self.logger.info(
            "INFO-DRAW moved_base=0x%08x moved_sizes=%s",
            self.moved_base,
            "/".join(str(s) for s in moved_sizes),
        )
        self._draw_tck(seed)
        self.logger.info(
            "INFO-ENV tck_period_ps=%d trst_tck=%d retire_bound=%d pulse_clks=%d tap_bound=%d "
            "rst_hold=%d settle=%d sb_busy_reads=%d uncore_addrs=%s",
            self.tck_period_ps,
            TRST_TCK,
            RETIRE_BOUND,
            PULSE_CLKS,
            TAP_BOUND,
            RST_HOLD,
            SETTLE,
            SB_BUSY_READS,
            ",".join(f"0x{a:02x}" for a in UNCORE_ADDRS),
        )

    def _shape(self, acc: _Access, v: int) -> int:
        return v if acc.free is None else acc.fixed | (v & acc.free)

    def _draw_value(self, acc: _Access) -> int:
        """A write value of the full access width that differs from ``before``."""
        bits = 8 * acc.size
        while True:
            v = self._shape(acc, self.rng.getrandbits(bits))
            if v != acc.before:
                return v

    def _draw_word32_except(self, *excluded: int) -> int:
        """A 32-bit word that is none of ``excluded``."""
        while True:
            word = self.rng.getrandbits(32)
            if word not in excluded:
                return word

    def _draw_word(self) -> int:
        """A 64-bit write word with no outbound-mailbox magic word in either half."""
        while True:
            d = self.rng.getrandbits(64)
            if (d & 0xFFFF_FFFF) not in OUTBOUND_MBX_MAGIC and (d >> 32) not in OUTBOUND_MBX_MAGIC:
                return d

    # ---------------------------------------------------------------- sampler
    async def _sampler(self) -> None:
        """Per clk_i: reset taps, trace port, DTM requests, DMI uncore outputs."""
        dut = cocotb.top
        prev_cpu = None
        while not self._stop:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            self.clk += 1
            cpu_tap = self.rd(dut.sep_cpu_reset_n_o)
            sep_tap = self.rd(dut.dbg_sep_reset_n_o)
            if not self.released:
                self.cold_sep_low += sep_tap == 0
            if self.entry_c and self.rd(dut.cpu_trace_valid_o):
                self.retired += 1
            if self.dbg_window:
                self.dbg_samples += 1
                self.dbg_cpu_low += cpu_tap == 0
                self.dbg_sep_low += sep_tap == 0
            if self.core_rst_on:
                self.core_rst_low += self.rd(dut.cpu_ndmreset_probe_o, NDM_CORE_RST_L) == 0
            if prev_cpu == 1 and cpu_tap == 0:
                self.cpu_falls += 1
            if prev_cpu == 0 and cpu_tap == 1:
                self.cpu_rises += 1
            prev_cpu = cpu_tap
            if self.dtm_on:
                act = self.rd(dut.dmi_active_probe_o)
                self.dmi_act_high += act == 1
                self.dmi_act_rises += self.prev_act == 0 and act == 1
                self.prev_act = act
                if self.rd(dut.dmi_req_probe_o, DTM_EN):
                    req = self.rd(dut.dmi_req_probe_o)
                    self.dtm.append(
                        _DtmReq(
                            clk=self.clk,
                            wr=int((req & DTM_WR) != 0),
                            addr=req & DTM_ADDR,
                            core_en=self.rd(dut.dmi_core_enable_i),
                            uncore_en=self.rd(dut.dmi_uncore_enable_i),
                            never=self.uncore_never,
                        )
                    )
                if not self.dtm:
                    self.dmi_idle_clk += 1
                    self.dmi_idle_low += act == 0
            if self.core_en_on:
                level = str(dut.dbg_disable_stap_sep_o.value)
                pin = str(dut.dmi_core_enable_i.value)
                self.core_en_rows[(pin, level, str(dut.dmi_core_en_probe_o.value))] += 1
                if self.dbg_levels[-1:] != [level]:
                    self.dbg_levels.append(level)
                resets = (str(dut.rst_ni.value), str(dut.dbg_rstb_i.value))
                self.rst_not1 += resets != ("1", "1")
            if self.uncore_armed:
                en = self.rd(dut.dmi_uncore_en_o)
                wr = self.rd(dut.dmi_uncore_wr_en_o)
                if self.uncore_never:
                    self.never_cycles += 1
                    self.never_en += en
                    self.never_wr += wr
                if self.uncore_ctl is not None:
                    self.uncore_ctl["en"] += en and not self.prev_en
                    self.uncore_ctl["wr"] += wr and not self.prev_wr
                self.prev_en, self.prev_wr = en, wr

    def _pair_mark(self) -> tuple[TapMark, TapMark]:
        return self.din_tap.mark(), self.dout_tap.mark()

    def _pair_since(self, mark: tuple[TapMark, TapMark]) -> tuple[list, list]:
        pin = [(b.ch, b.addr) for b in self.din_tap.since(mark[0])]
        pout = [(b.ch, b.addr) for b in self.dout_tap.since(mark[1])]
        return pin, pout

    # ---------------------------------------------------------------- grading
    def _grade(self, chk: str, ok: bool, text: str) -> bool:
        """Log one check; a FAIL closes the owner window before it is recorded."""
        self.n_checks += 1
        if ok:
            self.logger.info("%s PASS: %s", chk, text)
        else:
            close_graded_window(self.logger)
            self.logger.error("%s FAIL: %s", chk, text)
            self.failures.append(f"{chk}: {text}")
        return ok

    def _ctrl(self, name: str, ok: bool, line: str) -> None:
        """Log one control; a miss is recorded and fails the leaf at the end."""
        if ok:
            self.logger.info("CTRL-%s: %s", name, line)
        else:
            self.logger.error("CTRL-MISSING %s: %s", name, line)
            self.failures.append(f"CTRL-MISSING {name}: {line}")

    async def _sbdata_sentinel(self, want: int, mask: int) -> tuple[int, int]:
        """Leave ``sbdata0`` at ``want ^ mask``; returns (sentinel, ``sberror``).

        A later read whose data never reaches ``sbdata0`` then reads the sentinel,
        which differs from ``want`` on every bit of ``mask``. A write of
        ``sbdata0`` starts a bus write to ``sbaddress`` (RISC-V Debug
        Specification 0.13, ``sbdata0``), so the sentinel goes to SRAM word 0,
        which every leg writes or samples before it grades the word.
        """
        sentinel = (want ^ mask) & WORD32
        return sentinel, await self.dmi.sba_write(SRAM_WORD, sentinel)

    async def _inst_open(
        self, *, axprot: bool = True, reads: bool = True, writes: bool = True
    ) -> None:
        """Start one graded instance: both labels 0, the AxPROT tap, the owner window.

        ``reads=False`` marks an instance whose debug master only writes, and
        ``writes=False`` one whose debug master only reads. No window opens
        after a FAIL. Every label and window write runs after a clock edge,
        outside a read-only phase.
        """
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        set_dbg_sba_pass(0)
        set_dbg_axprot_pass(False)
        self.axp_tap = SepFabricTap("PR-DBG-SB").start() if axprot else None
        self.axp_reads = reads
        self.axp_writes = writes
        await RisingEdge(clk)
        if not self.failures:
            open_graded_window(TEST, self.logger)
        await RisingEdge(clk)

    def _grade_axprot(self) -> bool:
        """CHK-DBG-AXPROT on the AR and AW records of the instance.

        In a write-only instance the AR record must be empty, and in a
        read-only instance the AW record.
        """
        ok = True
        only = {
            "ar": None if self.axp_reads else "writes",
            "aw": None if self.axp_writes else "reads",
        }
        for ch in ("ar", "aw"):
            self.n_checks += 1
            try:
                if only[ch]:
                    self.axp_tap.check_life()
                    n = sum(1 for b in self.axp_tap.beats if b.ch == ch)
                    msg = (
                        f"master=dbg ch={ch} count={n} expect_count=0 "
                        f"(the debug master only {only[ch]} in this instance)"
                    )
                    if n:
                        self.logger.error("CHK-DBG-AXPROT FAIL: %s", msg)
                        raise AssertionError(f"CHK-DBG-AXPROT FAIL: {msg}")
                    self.logger.info("CHK-DBG-AXPROT PASS: %s", msg)
                    continue
                check_axprot(self.logger, "CHK-DBG-AXPROT", self.axp_tap, "dbg", ch, AXPROT_DBG)
            except AssertionError as exc:
                close_graded_window(self.logger)
                self.failures.append(str(exc))
                ok = False
        return ok

    async def _inst_close(self, cells: int) -> None:
        """End one instance: CHK-DBG-AXPROT, the release of ``cells``, the window close.

        The release runs only when every check of the run so far passed. The
        labels hold LABEL_HOLD clocks and return to 0 before the window closes.
        """
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        axprot = self.axp_tap is not None
        if axprot:
            await self.axp_tap.stop()
            self._grade_axprot()
            self.axp_tap = None
        if not self.failures:
            set_dbg_sba_pass(cells, self.logger)
            set_dbg_axprot_pass(axprot, self.logger)
            await ClockCycles(clk, LABEL_HOLD)
            set_dbg_sba_pass(0)
            set_dbg_axprot_pass(False)
            await RisingEdge(clk)
        close_graded_window(self.logger)

    # ---------------------------------------------------------------- bring-up
    def _stage_rom(self) -> None:
        mem = cocotb.top.u_dut.u_sep_ip_integration.u_sep_boot_rom.mem
        word = rom_word_with_parity(SPIN_WORD)
        mem[0].value = word
        self.logger.info("INFO-STAGE rom word0 <- 0x%018x", word)

    def _check_rom_stage(self) -> None:
        """CTRL-STAGE-ROM: the staged spin loop is in the ROM array after the bring-up."""
        word = int(cocotb.top.u_dut.u_sep_ip_integration.u_sep_boot_rom.mem[0].value)
        want = rom_word_with_parity(SPIN_WORD)
        line = f"rom word0=0x{word:018x} expect=0x{want:018x} (nop; jal x0, -4 at 0x{ROM_BASE:08x})"
        if word != want:
            self.logger.error("CTRL-MISSING STAGE-ROM: %s", line)
            self.failures.append(f"CTRL-MISSING STAGE-ROM: {line}")
        else:
            self.logger.info("CTRL-STAGE-ROM: %s", line)

    async def _bring_up(self) -> None:
        """Step 1: cold reset with dbg_rstb_i low until the rst_ni release."""
        dut = cocotb.top
        if self.entry_c:

            async def _hook() -> None:
                self._stage_rom()
                cocotb.start_soon(self._sampler())

            await self.bring_up_cpu_boot(0, pre_reset_hook=_hook)
            self._check_rom_stage()
        else:
            # The OTP model reads the image file when rst_ni first reads 1, inside
            # assert_cold_reset; the image is also the post-sense golden.
            if self.gate_obs:
                self.write_efuse_image(self.select_efuse_image())
            self.drive_idle_defaults(dut, cpu_run=False)
            await self.assert_cold_reset(dut)
            self._set_pin(dut, "dbg_rstb_i", 0)
            self.start_clocks(dut)
            cocotb.start_soon(self._sampler())
            await ClockCycles(dut.clk_i, RST_HOLD)
            dut.rst_ni.value = 1
            self._set_pin(dut, "dbg_rstb_i", 1)
            await ClockCycles(dut.clk_i, 2)
            self.cfg.reset_done.set()
            await self.wait_fuse_sense()
        # The sampler counts the sep_reset_n tap low cycles until here.
        self.released = True
        self._ctrl(
            "COLD",
            self.cold_sep_low > 0,
            f"sep_reset_n tap low for {self.cold_sep_low} clk_i cycles of the cold reset",
        )

    def _draw_tck(self, seed: int) -> None:
        """Draw the TCK period and its start phase from a separate salted stream."""
        clk_ps = int(round(self.cfg.sys_clk_period_ns * 1000))
        lo = TCK_MIN_CLKS * clk_ps // TCK_STEP_PS + 1
        hi = (TCK_MAX_CLKS * clk_ps - 1) // TCK_STEP_PS + 1
        rng = SepSeededRng(seed ^ _TCK_DRAW_SALT)
        period = TCK_STEP_PS * rng.randrange(lo, hi)
        while period % clk_ps == 0:
            period = TCK_STEP_PS * rng.randrange(lo, hi)
        self.tck_period_ps = period
        self.tck_phase_ps = rng.randrange(period)
        self.logger.info(
            "INFO-DRAW tck_period_ps=%d tck_phase_ps=%d clk_i_period_ps=%d seed=%d",
            self.tck_period_ps,
            self.tck_phase_ps,
            clk_ps,
            seed,
        )

    async def _tap_setup(self) -> None:
        """Step 1: TAP pins to the bench, TRST pulse, Run-Test/Idle, DMI selected."""
        dut = cocotb.top
        tap = OcahJtagMasterDriver(
            dut,
            name="sep_core_tap",
            tck_period_ns=self.tck_period_ps,
            ir_width=IR_WIDTH,
            tap_type="dtm",
            signal_map=dict(PIN_MAP),
            time_unit="ps",
        )
        self.dmi = SepJtagDmi(tap, dut=dut, log=self.logger, busy_bound=SB_BUSY_READS)
        self.dmi.take_pins()
        await RisingEdge(dut.clk_i)
        if self.tck_phase_ps:
            await Timer(self.tck_phase_ps, units="ps")
        await self.dmi.trst_pulse(tck_cycles=TRST_TCK)
        if self.tap_held:
            await self._tap_held()
            return
        await tap.goto_state("RUN_TEST_IDLE")
        await tap.shift_ir(IR_DMI, IR_WIDTH, back_to_rti=True)
        dtmcs = await self.dmi.read_dtmcs()
        self._grade(
            "CHK-DTMCS",
            dtmcs == DTMCS_RESET,
            f"dtmcs=0x{dtmcs:08x} expect=0x{DTMCS_RESET:08x}",
        )
        # The TAP is out of reset: the sampler records DTM requests from here.
        self.dtm_on = True

    async def _wait_retire(self, after: int, what: str) -> int:
        for _ in range(RETIRE_BOUND):
            if self.retired > after:
                return self.retired
            await RisingEdge(cocotb.top.clk_i)
        raise AssertionError(f"{what}: no retirement within {RETIRE_BOUND} clk_i cycles")

    # ---------------------------------------------------------------- steps 2-4
    async def _gate(self) -> None:
        dut = cocotb.top
        await self._inst_open(axprot=False)
        # Step 2: the write with the enable low; the read data is logged only.
        dut.dmi_core_enable_i.value = 0
        await ClockCycles(dut.clk_i, 2)
        mark = len(self.dtm)
        act_high, act_rises = self.dmi_act_high, self.dmi_act_rises
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        gated_rd = await self.dmi.dmi_read(DM_DMCONTROL)
        await ClockCycles(dut.clk_i, SETTLE)
        gated = [(r.wr, r.addr, r.core_en) for r in self.dtm[mark:]]
        n_wr = gated.count((1, DM_DMCONTROL, 0))
        n_rd = gated.count((0, DM_DMCONTROL, 0))
        n_other = len(gated) - n_wr - n_rd
        # Step 3.
        dut.dmi_core_enable_i.value = 1
        await ClockCycles(dut.clk_i, 2)
        after = await self.dmi.dmi_read(DM_DMCONTROL)
        # Step 4: control with the enable high.
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        ctl = await self.dmi.dmi_read(DM_DMCONTROL)
        enabled_rd_after = after & DMCONTROL_DMACTIVE
        control_rd = ctl & DMCONTROL_DMACTIVE
        ok = self._grade(
            "CHK-DMI-GATE",
            n_wr == 1 and n_rd == 1 and n_other == 0 and enabled_rd_after == 0 and control_rd == 1,
            f"dtm_wr_0x10_enable0={n_wr} dtm_rd_0x10_enable0={n_rd} dtm_other={n_other} "
            f"enabled_rd_after={enabled_rd_after} control_wr=1 "
            f"control_rd={control_rd} gated_rd_obs=0x{gated_rd:08x} "
            f"dmcontrol_after=0x{after:08x} dmcontrol_control=0x{ctl:08x}",
        )
        requests = len(self.dtm) - mark
        high_clk = self.dmi_act_high - act_high
        act_line = f"requests={requests} rises={self.dmi_act_rises - act_rises} high_clk={high_clk}"
        self._ctrl("DMI-REQUESTS", requests >= 1, act_line)
        self._grade("CHK-DMI-ACTIVE", requests >= 1 and high_clk >= 1, act_line)
        self._grade(
            "CHK-DMI-ACTIVE-IDLE",
            self.dmi_idle_low >= 1,
            f"pre_request_clk={self.dmi_idle_clk} low_clk={self.dmi_idle_low}",
        )
        await self._inst_close(dbg_sba_bits("enable0_core", "enable1_core") if ok else 0)

    # ---------------------------------------------------------------- entry S
    async def _lsu(
        self, op: SepAxiOp, addr: int, data: int = 0, length: int = 4, *, lsu_shape: bool = False
    ) -> int:
        """One bench LSU access; ``lsu_shape`` gives it the attributes of a VeeR EL2 LSU access."""
        size = 2 if length == 4 else 3
        seq = SepAxiAccessSeq(
            f"dbgm_{op.value}_0x{addr:08x}",
            op=op,
            addr=addr,
            wdata=data,
            length=length,
            size=size,
            allow_unverified_write_resp=op is SepAxiOp.WRITE,
            allow_ungraded_read_resp=op is SepAxiOp.READ,
            **(_lsu_shape(addr, size, op is SepAxiOp.WRITE) if lsu_shape else {}),
        )
        # A watchdog register access waits for the clk_wdt_i register CDC of the
        # previous write, which is longer than the default bus timeout.
        saved = self.cfg.axi_timeout_ns
        if addr == WDT_BARK:
            self.cfg.axi_timeout_ns = max(saved, WDT_CDC_CLKS * self.cfg.wdt_clk_period_ns)
        try:
            await self.start_seq(seq)
        finally:
            self.cfg.axi_timeout_ns = saved
        if seq.timed_out:
            raise AssertionError(f"LSU {op.value} @0x{addr:08x} got no response")
        if seq.resp_code != 0:
            raise AssertionError(f"LSU {op.value} @0x{addr:08x} resp={seq.resp_code}")
        return int(seq.rdata) & ((1 << (8 * length)) - 1)

    def _probe(self, size: int) -> int:
        word = self.rd(cocotb.top.sram_word0_probe_o)
        return word & ((1 << (8 * size)) - 1)

    @staticmethod
    def _is_sram(acc: _Access) -> bool:
        return acc.target in ("SRAM_WORD", "SRAM_ALIAS", "MOVED_ALIAS")

    async def _independent(self, acc: _Access) -> int:
        if self._is_sram(acc):
            acc.words = (*acc.words, self._probe(8))
            return self._probe(acc.size)
        return await self._lsu(SepAxiOp.READ, acc.addr)

    async def _independent_write(self, acc: _Access, value: int) -> None:
        """Write the location by the bench LSU master (SRAM word at its direct address)."""
        addr = SRAM_WORD if self._is_sram(acc) else acc.addr
        await self._lsu(SepAxiOp.WRITE, addr, value, length=acc.size)
        await ClockCycles(cocotb.top.clk_i, SETTLE)

    def _draw_new(self, acc: _Access) -> int:
        """A value that differs from the debug-master write value in a graded bit."""
        while True:
            v = self._shape(acc, self.rng.getrandbits(8 * acc.size))
            if (v ^ acc.wr) & acc.mask:
                return v

    async def _sba_access(self, acc: _Access) -> None:
        """Step 7: before, debug write, CPU-path value, LSU write, debug read, after.

        Between the debug-master write and the debug-master read the bench LSU
        master writes a second drawn value, so the read value differs from the
        value that ``sbdata`` holds from the write.
        """
        acc.before = await self._independent(acc)
        acc.wr = self._draw_value(acc)
        sb_mark = self.sb_tap.mark()
        lx_mark = self.lx_tap.mark()
        pair_mark = self._pair_mark()
        try:
            werr = await self.dmi.sba_write(acc.addr, acc.wr, size=acc.size)
            await ClockCycles(cocotb.top.clk_i, SETTLE)
            acc.mid = await self._independent(acc)
            acc.new = self._draw_new(acc)
            await self._independent_write(acc, acc.new)
            acc.new_rb = await self._independent(acc)
            acc.rd, rerr = await self.dmi.sba_read(acc.addr, size=acc.size)
        except DmiError:
            pin, pout = self._pair_since(pair_mark)
            self.logger.error(
                "CHK-DBG-SBA FAIL: stall target=%s addr=0x%08x size=%d dbg_sb=%s dbg_in=%s dbg_out=%s",
                acc.target,
                acc.addr,
                acc.size,
                " ".join(x.fmt() for x in self.sb_tap.since(sb_mark)) or "-",
                pin,
                pout,
            )
            self.logger.error(
                "CHK-DBG-SBA FAIL: stall lsu_xbar=%s rvalid=%s rready=%s",
                " ".join(x.fmt() for x in self.lx_tap.since(lx_mark)) or "-",
                cocotb.top.pr_dbg_sb_rvalid_o.value,
                cocotb.top.pr_dbg_sb_rready_o.value,
            )
            raise
        acc.sberr = (werr, rerr)
        await ClockCycles(cocotb.top.clk_i, SETTLE)
        acc.after = await self._independent(acc)
        acc.sb = tuple(self.sb_tap.since(sb_mark))
        acc.pair = self._pair_since(pair_mark)

    def _sb_shape(self, acc: _Access) -> tuple[bool, str]:
        beats = acc.sb
        aw = [b for b in beats if b.ch == "aw"]
        ar = [b for b in beats if b.ch == "ar"]
        w = [b for b in beats if b.ch == "w"]
        r = [b for b in beats if b.ch == "r"]
        bb = [b for b in beats if b.ch == "b"]
        ids = [b.id for b in aw + ar + bb + r]
        id_hi = 0
        for i in ids:
            id_hi |= 0b11 if i is None else (i >> 1) & 0b11
        # AXI4 single transfer on the 64-bit debug master (hw/sys/sep/doc/cpu.adoc,
        # chapter introduction): AxSIZE = log2 of the access bytes, AxLEN = 0, one
        # W beat whose strobes are the byte lanes of the access, one R beat.
        exp_size = acc.size.bit_length() - 1
        exp_strb = ((1 << acc.size) - 1) << (acc.addr & (8 - acc.size))
        aw_size = aw[0].size if len(aw) == 1 else None
        ar_size = ar[0].size if len(ar) == 1 else None
        aw_len = aw[0].len if len(aw) == 1 else None
        ar_len = ar[0].len if len(ar) == 1 else None
        strb = w[0].strb if len(w) == 1 else None
        ok = (
            len(aw) == 1
            and len(ar) == 1
            and bool(ids)
            and id_hi == 0
            and len(w) == 1
            and len(r) == 1
            and aw_size == exp_size
            and ar_size == exp_size
            and aw_len == 0
            and ar_len == 0
            and strb == exp_strb
        )

        def h(v: int | None) -> str:
            return "X" if v is None else f"0x{v:x}"

        text = (
            f"id_hi=0b{id_hi:02b} beats=w{len(w)}/r{len(r)} records=aw{len(aw)}/ar{len(ar)} "
            f"bus_aw=0x{(aw[0].addr or 0) if aw else 0:08x} "
            f"bus_ar=0x{(ar[0].addr or 0) if ar else 0:08x} "
            f"awsize={h(aw_size)} arsize={h(ar_size)} exp_axsize={exp_size} "
            f"awlen={h(aw_len)} arlen={h(ar_len)} wstrb={h(strb)} exp_wstrb=0x{exp_strb:02x}"
        )
        return ok, text

    @staticmethod
    def _r_beat(acc: _Access) -> tuple[int | None, int | None]:
        """(data, resp) of the one R beat of the access on PR-DBG-SB.

        The data is the lane of the access (``lane32`` for 4 bytes, the whole
        beat for 8). None when the access has no R beat, more than one, or a
        data or response field that holds X or Z.
        """
        r = [b for b in acc.sb if b.ch == "r"]
        if len(r) != 1:
            return None, None
        data, resp = r[0].data, r[0].resp
        if data is not None and acc.size == 4:
            data = lane32(data, acc.addr)
        return data, resp

    def _value_ok(self, acc: _Access) -> tuple[bool, str]:
        # Write leg: the CPU path reads the debug-master write value. Read leg:
        # the bench LSU master then writes ``new``, and the R beat of the
        # debug-master read on PR-DBG-SB and the sbdata readback both carry
        # ``new``. sbdata holds ``wr`` from the write, and ``new`` differs from
        # ``wr`` in a graded bit, so a read whose data never arrives fails.
        r_data, r_resp = self._r_beat(acc)
        mask = acc.mask
        pairs = (
            ("cpu_path", acc.mid, acc.wr),
            ("new_rb", acc.new_rb, acc.new),
            ("r_data", r_data, acc.new),
            ("rd", acc.rd, acc.new),
            ("cpu_path_end", acc.after, acc.new),
        )
        ok = True
        rsvd = []
        for name, got, exp in pairs:
            if got is None:
                ok = False
                rsvd.append(f"rsvd_{name}=X")
                continue
            c = field_compare(got, exp, mask)
            ok = ok and c.ok
            rsvd.append(f"rsvd_{name}=0x{c.rsvd:x}")
        if self._is_sram(acc):
            cmp = f"mask=0x{mask:x}"
            if acc.size == 4:
                # A 32-bit SRAM access leaves the upper half of the 64-bit word as
                # it was before the access; a write issued at a wider size changes it.
                ups = [wd >> 32 for wd in acc.words]
                up_ok = len(ups) == 4 and all(u == ups[0] for u in ups)
                ok = ok and up_ok
                cmp += " upper=" + "/".join(f"0x{u:08x}" for u in ups)
                cmp += f" upper_kept={int(up_ok)}"
        else:
            cmp = f"field_mask=0x{mask:x} " + " ".join(rsvd)
        ok = ok and acc.before != acc.wr and acc.sberr == (0, 0)
        w = 2 * acc.size

        def h(v: int | None) -> str:
            return "X" if v is None else f"0x{v:0{w}x}"

        text = (
            f"target={acc.target} addr=0x{acc.addr:08x} size={acc.size} "
            f"before={h(acc.before)} wr={h(acc.wr)} cpu_path={h(acc.mid)} "
            f"new={h(acc.new)} new_rb={h(acc.new_rb)} r_data={h(r_data)} rd={h(acc.rd)} "
            f"cpu_path_end={h(acc.after)} sberror_wr={acc.sberr[0]} sberror_rd={acc.sberr[1]} "
            f"rresp={'X' if r_resp is None else r_resp} {cmp}"
        )
        return ok, text

    def _log_pair(self, acc: _Access) -> None:
        pin, pout = acc.pair
        self.logger.info(
            "INFO-DBG-PAIR: graded_by=CHK-DBG-SBA target=%s in=%s out=%s",
            acc.target,
            ",".join(f"{c}:0x{a:08x}" for c, a in pin),
            ",".join(f"{c}:0x{a:08x}" for c, a in pout),
        )

    async def _sba_instance(self, acc: _Access) -> None:
        """One CHK-DBG-SBA access in its own owner window."""
        await self._inst_open()
        await self._sba_access(acc)
        v_ok, v_text = self._value_ok(acc)
        s_ok, s_text = self._sb_shape(acc)
        ok = self._grade("CHK-DBG-SBA", v_ok and s_ok, f"{v_text} {s_text}")
        self._log_pair(acc)
        cells = dbg_sba_bits(SBA_CELL[acc.target], "id_hi_zero_r", "id_hi_zero_w")
        await self._inst_close(cells if ok else 0)

    async def _sba_matrix(self) -> None:
        """Steps 5 to 8: nine accesses in the drawn order, each graded in its own window."""
        dut = cocotb.top
        dut.dmi_core_enable_i.value = 1
        # Set-up: SRAM word 0 holds a known value before the first access.
        await self._lsu(SepAxiOp.WRITE, SRAM_WORD, self.sram_init, length=8)
        await ClockCycles(dut.clk_i, SETTLE)
        got = self._probe(8)
        if got != self.sram_init:
            raise AssertionError(
                f"set-up: SRAM word 0 reads 0x{got:016x}, wrote 0x{self.sram_init:016x}"
            )
        self.logger.info("CTRL-SRAM-INIT: sram_word0=0x%016x", got)
        # Step 5.
        self.sb_tap = SepFabricTap("PR-DBG-SB").start()
        self.lx_tap = SepFabricTap("PR-LSU-XBAR").start()
        self.din_tap = SepFabricTap("PR-DBG-IN").start()
        self.dout_tap = SepFabricTap("PR-DBG-OUT").start()
        accs: list[_Access] = []
        addrs = dict(SRAM_TARGETS)
        regs = {n: (a, m) for n, a, m in REG_TARGETS}
        for name in self.target_order:
            if name in addrs:
                for size in self.sram_sizes[name]:
                    acc = _Access(name, addrs[name], size, (1 << (8 * size)) - 1)
                    await self._sba_instance(acc)
                    accs.append(acc)
            else:
                a, m = regs[name]
                acc = _Access(name, a, 4, m & 0xFFFF_FFFF)
                await self._sba_instance(acc)
                accs.append(acc)
        # Step 8.
        await self.sb_tap.stop()
        if len(accs) != 9:
            raise AssertionError(f"{len(accs)} accesses ran, expected 9")

    # ------------------------------------------------ entry S, narrow and size legs
    @staticmethod
    def _lane(word: int, off: int, size: int) -> int:
        return (word >> (8 * off)) & ((1 << (8 * size)) - 1)

    async def _sb_narrow_leg(self) -> None:
        """CHK-DBG-SB-NARROW: one byte and one halfword access inside SRAM word 0, drawn order."""
        rng = SepSeededRng(self.random_seed() ^ _SB_DRAW_SALT)
        self.sb_rng = rng
        shapes = [(1, rng.choice(SB_BYTE_OFFS)), (2, rng.choice(SB_HALF_OFFS))]
        rng.shuffle(shapes)
        self.logger.info("INFO-DRAW sb_narrow=%s", ",".join(f"size{s}@+{o}" for s, o in shapes))
        tap = SepFabricTap("PR-DBG-SB").start()
        for size, off in shapes:
            await self._sb_narrow_instance(tap, size, off)
        await tap.stop()

    async def _sb_narrow_instance(self, tap: SepFabricTap, size: int, off: int) -> None:
        """Debug write of ``size`` bytes at SRAM word 0 + ``off``, LSU rewrite, debug read.

        The debug write changes only the bytes of the access in the 64-bit word;
        after the bench LSU master writes a new word, the debug read returns the
        same bytes of it in ``sbdata`` (low ``8 * size`` bits; the specification
        leaves the other bits open) and in the R beat lane of the address.
        """
        clk = cocotb.top.clk_i
        rng = self.sb_rng
        addr = SRAM_WORD + off
        await self._inst_open()
        before = self._probe(8)
        wr = rng.getrandbits(8 * size)
        while wr == self._lane(before, off, size):
            wr = rng.getrandbits(8 * size)
        mark = tap.mark()
        werr = await self.dmi.sba_write(addr, wr, size=size)
        await ClockCycles(clk, SETTLE)
        mid = self._probe(8)
        new = rng.getrandbits(64)
        while self._lane(new, off, size) == wr:
            new = rng.getrandbits(64)
        await self._lsu(SepAxiOp.WRITE, SRAM_WORD, new, length=8, lsu_shape=True)
        await ClockCycles(clk, SETTLE)
        new_rb = self._probe(8)
        rd, rerr = await self.dmi.sba_read(addr, size=size)
        await ClockCycles(clk, SETTLE)
        after = self._probe(8)
        acc = _Access("SRAM_NARROW", addr, size, (1 << (8 * size)) - 1, sb=tuple(tap.since(mark)))
        s_ok, s_text = self._sb_shape(acc)
        aw = [b.addr for b in acc.sb if b.ch == "aw"]
        ar = [b.addr for b in acc.sb if b.ch == "ar"]
        r = [b for b in acc.sb if b.ch == "r"]
        r_lane = None
        if len(r) == 1 and r[0].data is not None:
            r_lane = self._lane(r[0].data, off, size)
        lane_mask = ((1 << (8 * size)) - 1) << (8 * off)
        exp_mid = (before & ~lane_mask) | (wr << (8 * off))
        exp_rd = self._lane(new, off, size)
        ok = (
            s_ok
            and aw == [addr]
            and ar == [addr]
            and mid == exp_mid
            and new_rb == new
            and r_lane == exp_rd
            and (rd & acc.mask) == exp_rd
            and after == new
            and werr == 0
            and rerr == 0
        )
        w = 2 * size
        self._grade(
            "CHK-DBG-SB-NARROW",
            ok,
            f"addr=0x{addr:08x} size={size} offset={off} bus_aw={','.join(f'0x{a:08x}' for a in aw if a is not None) or '-'} "
            f"bus_ar={','.join(f'0x{a:08x}' for a in ar if a is not None) or '-'} "
            f"word_before=0x{before:016x} wr=0x{wr:0{w}x} word_after_wr=0x{mid:016x} "
            f"exp_word=0x{exp_mid:016x} lsu_new=0x{new:016x} new_rb=0x{new_rb:016x} "
            f"sbdata=0x{rd:08x} r_lane={_h(r_lane, w)} exp_rd=0x{exp_rd:0{w}x} "
            f"word_end=0x{after:016x} sberror_wr={werr} sberror_rd={rerr} {s_text}",
        )
        await self._inst_close(0)

    def _sbcs_size(self, code: int, *, read_on_addr: bool) -> int:
        """sbcs write value: ``sbaccess`` = ``code``, sticky errors cleared (W1C)."""
        v = (code << SBCS_SBACCESS_LSB) | SBCS_SBBUSYERROR | SBCS_SBERROR_MASK
        return v | SBCS_SBREADONADDR if read_on_addr else v

    async def _sb_size_leg(self) -> None:
        """CHK-DBG-SB-SIZE: a read and a write with ``sbaccess`` = 4 (128 bits) do not run.

        VeeR EL2 PRM ``debugging.md`` at bff44253, ``sbcs`` table: an
        unsupported size when the DM starts a bus access means the access is
        not performed and ``sberror`` is set to 4. 128 bits is unsupported: ``sbcs.sbaccess128``
        = 0 (EL2 PRM ``sbcs`` table, cited at ``SBCS_SBACCESS128``). Graded: the
        capability bits, ``sberror`` 0 before each attempt and 4 after it, ``sbaccess``
        4 and ``sbreadonaddr`` 0 read back before the write, no beat on PR-DBG-SB
        and SRAM word 0 unchanged (the write word differs from it).
        CTRL-DBG-SB-SIZE-CLEAR: a following ``sbcs`` write of a 64-bit size with W1C reads ``sberror`` 0.
        """
        clk = cocotb.top.clk_i
        rng = self.sb_rng
        tap = SepFabricTap("PR-DBG-SB").start()
        await self._inst_open(axprot=False)
        before = self._probe(8)
        wword = rng.getrandbits(64)
        while wword == before:
            wword = rng.getrandbits(64)
        self.logger.info("INFO-DRAW sb_size128_write=0x%016x", wword)
        caps = await self.dmi.dmi_read(DM_SBCS)
        mark = tap.mark()
        await self.dmi.dmi_write(DM_SBCS, self._sbcs_size(SBACCESS_128, read_on_addr=True))
        await self.dmi.dmi_write(DM_SBADDRESS0, SRAM_WORD)
        rs = await self.dmi.wait_sbbusy_clear()
        await ClockCycles(clk, SETTLE)
        mid = self._probe(8)
        rd_beats = tap.since(mark)
        mark = tap.mark()
        await self.dmi.dmi_write(DM_SBCS, self._sbcs_size(SBACCESS_128, read_on_addr=False))
        armed = await self.dmi.dmi_read(DM_SBCS)
        await self.dmi.dmi_write(DM_SBADDRESS0, SRAM_WORD)
        await self.dmi.dmi_write(DM_SBDATA1, wword >> 32)
        await self.dmi.dmi_write(DM_SBDATA0, wword & 0xFFFF_FFFF)
        ws = await self.dmi.wait_sbbusy_clear()
        await ClockCycles(clk, SETTLE)
        after = self._probe(8)
        wr_beats = tap.since(mark)
        await tap.stop()
        rerr = (rs & SBCS_SBERROR_MASK) >> SBCS_SBERROR_LSB
        werr = (ws & SBCS_SBERROR_MASK) >> SBCS_SBERROR_LSB
        caps_ok = (
            not (caps & SBCS_SBACCESS128) and (caps & SBCS_SBACCESS_LE64) == SBCS_SBACCESS_LE64
        )
        armed_code = (armed & SBCS_SBACCESS_MASK) >> SBCS_SBACCESS_LSB
        ok = (
            caps_ok
            and not (caps | armed) & SBCS_SBERROR_MASK
            and armed_code == SBACCESS_128
            and not armed & SBCS_SBREADONADDR
            and rerr == SBERROR_SIZE
            and werr == SBERROR_SIZE
            and not rd_beats
            and not wr_beats
            and mid == before
            and after == before
        )
        self._grade(
            "CHK-DBG-SB-SIZE",
            ok,
            f"sbaccess={SBACCESS_128} addr=0x{SRAM_WORD:08x} sbcs_caps=0x{caps & 0x1F:02x} "
            f"exp_caps=0x{SBCS_SBACCESS_LE64:02x} sberror_rd={rerr} sberror_wr={werr} "
            f"sberror_before_rd={(caps & SBCS_SBERROR_MASK) >> SBCS_SBERROR_LSB} "
            f"sberror_before_wr={(armed & SBCS_SBERROR_MASK) >> SBCS_SBERROR_LSB} "
            f"sbaccess_before_wr={armed_code} "
            f"sbreadonaddr_before_wr={int(bool(armed & SBCS_SBREADONADDR))} "
            f"exp_sberror={SBERROR_SIZE} beats_rd={len(rd_beats)} beats_wr={len(wr_beats)} "
            f"word_before=0x{before:016x} word_after_rd=0x{mid:016x} "
            f"word_after_wr=0x{after:016x} wword=0x{wword:016x}",
        )
        await self.dmi.dmi_write(DM_SBCS, self._sbcs_size(SBACCESS_64, read_on_addr=False))
        end = await self.dmi.dmi_read(DM_SBCS)
        code = (end & SBCS_SBACCESS_MASK) >> SBCS_SBACCESS_LSB
        self._ctrl(
            "DBG-SB-SIZE-CLEAR",
            not end & SBCS_SBERROR_MASK and code == SBACCESS_64,
            f"sbcs=0x{end:08x} sbaccess={code} sberror={(end & SBCS_SBERROR_MASK) >> SBCS_SBERROR_LSB}",
        )
        await self._inst_close(0)

    @staticmethod
    def _rewritten(acc: _Access) -> bool:
        pin, pout = acc.pair
        return bool(pin) and len(pin) == len(pout) and any(i[1] != o[1] for i, o in zip(pin, pout))

    async def _alias_legs(self) -> None:
        """The moved local-alias legs: MOVE, OLD and BELOW, each in its own window."""
        base = self.moved_base
        # Set-up: move the window with the bench LSU master and read it back.
        await self._lsu(SepAxiOp.WRITE, LOCAL_BASE_ADDR, base)
        rb = await self._lsu(SepAxiOp.READ, LOCAL_BASE_ADDR)
        if rb != base:
            raise AssertionError(
                f"set-up: SEP_LOCAL_BASE_ADDR reads 0x{rb:08x}, wrote 0x{base:08x}"
            )
        self.logger.info("CTRL-BASE-MOVE: SEP_LOCAL_BASE_ADDR=0x%08x readback=0x%08x", base, rb)
        self.sb_tap = SepFabricTap("PR-DBG-SB").start()
        moved_addr = base + (SRAM_WORD - ALIAS_TARGET)
        moved: list[_Access] = []
        for size in self.moved_sizes:
            acc = _Access("MOVED_ALIAS", moved_addr, size, (1 << (8 * size)) - 1)
            await self._inst_open()
            await self._sba_access(acc)
            moved.append(acc)
            v_ok, v_text = self._value_ok(acc)
            s_ok, s_text = self._sb_shape(acc)
            pin, pout = acc.pair
            exp_out = SRAM_WORD
            p_ok = (
                sorted(c for c, _ in pin) == ["ar", "aw"]
                and sorted(c for c, _ in pout) == ["ar", "aw"]
                and all(a == acc.addr for _, a in pin)
                and all(a == exp_out for _, a in pout)
            )
            ok = self._grade(
                "CHK-DBG-ALIAS-MOVE",
                v_ok and s_ok and p_ok,
                f"base=0x{base:08x} {v_text} {s_text} "
                f"dbg_in={','.join(f'{c}:0x{a:08x}' for c, a in pin)} "
                f"dbg_out={','.join(f'{c}:0x{a:08x}' for c, a in pout)} "
                f"expected_out=0x{exp_out:08x}",
            )
            cells = dbg_sba_bits(SBA_CELL[acc.target], "id_hi_zero_r", "id_hi_zero_w")
            await self._inst_close(cells if ok else 0)
        control = int(all(self._rewritten(a) for a in moved) and bool(moved))
        move_ok = int(
            bool(moved)
            and all(a.sberr == (0, 0) for a in moved)
            and all(a.mid == a.wr and a.before != a.wr for a in moved)
        )
        for chk, addr in (
            ("CHK-DBG-ALIAS-OLD", OLD_ALIAS),
            ("CHK-DBG-ALIAS-BELOW", base - 8),
        ):
            await self._inst_open()
            probe0 = self._probe(8)
            pair_mark = self._pair_mark()
            val = self.rng.getrandbits(32)
            while val == probe0 & 0xFFFF_FFFF:
                val = self.rng.getrandbits(32)
            werr = await self.dmi.sba_write(addr, val, size=4)
            await ClockCycles(cocotb.top.clk_i, SETTLE)
            probe_wr = self._probe(8)
            sb_mark = self.sb_tap.mark()
            rd, rerr = await self.dmi.sba_read(addr, size=4)
            await ClockCycles(cocotb.top.clk_i, SETTLE)
            rsp = self._beats(self.sb_tap, sb_mark, "r")
            lane = lane32(rsp[0].data, addr) if len(rsp) == 1 else None
            probe1 = self._probe(8)
            pin, pout = self._pair_since(pair_mark)
            ok = (
                sorted(c for c, _ in pin) == ["ar", "aw"]
                and sorted(c for c, _ in pout) == ["ar", "aw"]
                and all(a == addr for _, a in pin)
                and pout == pin
                and control == 1
            )
            self._grade(
                chk,
                ok,
                f"base=0x{base:08x} addr=0x{addr:08x} "
                f"dbg_in={','.join(f'{c}:0x{a:08x}' for c, a in pin)} "
                f"dbg_out={','.join(f'{c}:0x{a:08x}' for c, a in pout)} "
                f"control_rewrite={control}",
            )
            sram_lo = probe0 & 0xFFFF_FFFF
            self._grade(
                "CHK-ALIAS-OUTSIDE",
                werr != 0
                and rerr != 0
                and probe_wr == probe0
                and probe1 == probe0
                and lane is not None
                and lane != sram_lo
                and move_ok == 1,
                f"leg={chk} window=0x{base:08x}..0x{WINDOW_END:08x} addr=0x{addr:08x} "
                f"wr=0x{val:08x} sberror_wr={werr} sberror_rd={rerr} expect_sberror=nonzero "
                f"r_beats={len(rsp)} r_lane={_h(lane, 8)} sram_lo=0x{sram_lo:08x} "
                f"sbdata=0x{rd:08x} "
                f"sram_word0=0x{probe0:016x}->0x{probe_wr:016x}->0x{probe1:016x} "
                f"control_move={move_ok}",
            )
            await self._inst_close(0)
        await self.sb_tap.stop()
        # Clean-up: the window back at its reset base.
        want = LOCAL_BASE_RESET & 0xFFFF_FFFF
        await self._lsu(SepAxiOp.WRITE, LOCAL_BASE_ADDR, want)
        rb = await self._lsu(SepAxiOp.READ, LOCAL_BASE_ADDR)
        self._ctrl(
            "BASE-RESTORE",
            rb == want,
            f"SEP_LOCAL_BASE_ADDR readback=0x{rb:08x} expect=0x{want:08x}",
        )

    # ------------------------------------------------- entry S, after the alias legs
    def _beats(self, tap: SepFabricTap, mark: TapMark, ch: str) -> list:
        return tap.since(mark, ch)

    async def _appended_targets(self) -> None:
        """SW_RESET_N and the SPI host CSID, graded as CHK-DBG-SBA."""
        for name, addr, mask, fixed, free, restore in APPENDED_TARGETS:
            acc = _Access(name, addr, 4, mask, fixed=fixed, free=free)
            await self._sba_instance(acc)
            # Clean-up, outside the window: the reset value back.
            await self._lsu(SepAxiOp.WRITE, addr, restore)
            rb = await self._lsu(SepAxiOp.READ, addr)
            if (rb ^ restore) & mask:
                raise AssertionError(
                    f"clean-up: {name} reads 0x{rb:08x}, wrote 0x{restore:08x} (mask 0x{mask:x})"
                )
            self.logger.info("CTRL-RESTORE: %s=0x%08x readback=0x%08x", name, restore, rb)

    @staticmethod
    def _pool_word(rng: SepSeededRng, status: int) -> int:
        """A 64-bit word that differs from ``status`` on the STATUS fields."""
        w = rng.getrandbits(64)
        while not (w ^ status) & POOL_STATUS_MASK:
            w = rng.getrandbits(64)
        return w

    async def _pool_leg(self) -> None:
        """CHK-DBG-POOL-RD and CHK-DBG-POOL-WR in one window."""
        clk = cocotb.top.clk_i
        await self._inst_open()
        before = await self._lsu(SepAxiOp.READ, POOL_STATUS, length=8)
        mark = self.sb_tap.mark()
        rd, rerr = await self.dmi.sba_read(POOL_STATUS, size=8)
        await ClockCycles(clk, SETTLE)
        ar = self._beats(self.sb_tap, mark, "ar")
        r = self._beats(self.sb_tap, mark, "r")
        after = await self._lsu(SepAxiOp.READ, POOL_STATUS, length=8)
        c0 = field_compare(rd, before, POOL_STATUS_MASK)
        c1 = field_compare(rd, after, POOL_STATUS_MASK)
        # STATUS does not move over the leg: the LSU reads before and after agree.
        stable = field_compare(before, after, POOL_STATUS_MASK)
        r_data = r[0].data if len(r) == 1 else None
        rd_ok = self._grade(
            "CHK-DBG-POOL-RD",
            len(ar) == 1
            and ar[0].addr == POOL_STATUS
            and ar[0].size == 3
            and ar[0].len == 0
            and len(r) == 1
            and r_data == rd
            and rerr == 0
            and stable.ok
            and c0.ok
            and c1.ok,
            f"addr=0x{POOL_STATUS:08x} ar={len(ar)} r={len(r)} "
            f"arsize={_h(ar[0].size if ar else None, 1)} sberror={rerr} "
            f"sbdata={_h(rd)} r_data={_h(r_data)} lsu_before={_h(before)} "
            f"lsu_after={_h(after)} lsu_stable={int(stable.ok)} field_mask=0x{POOL_STATUS_MASK:x} "
            f"rsvd_obs=0x{c0.rsvd:x} rresp={_h(r[0].resp if r else None, 1)}",
        )
        wval = self._pool_word(SepSeededRng(self.random_seed() ^ _POOL_WR_SALT), after)
        self.logger.info("INFO-DRAW pool_write=0x%016x", wval)
        mark = self.sb_tap.mark()
        werr = await self.dmi.sba_write(POOL_STATUS, wval, size=8)
        await ClockCycles(clk, SETTLE)
        aw = self._beats(self.sb_tap, mark, "aw")
        w = self._beats(self.sb_tap, mark, "w")
        b = self._beats(self.sb_tap, mark, "b")
        after_wr = await self._lsu(SepAxiOp.READ, POOL_STATUS, length=8)
        c2 = field_compare(after_wr, after, POOL_STATUS_MASK)
        bresp = b[0].resp if len(b) == 1 else None
        wr_ok = self._grade(
            "CHK-DBG-POOL-WR",
            len(aw) == 1
            and aw[0].addr == POOL_STATUS
            and len(w) == 1
            and w[0].data == wval
            and len(b) == 1
            and bresp == RESP_SLVERR
            and werr != 0
            and c2.ok,
            f"addr=0x{POOL_STATUS:08x} aw={len(aw)} w={len(w)} b={len(b)} "
            f"wdata={_h(wval)} bus_wdata={_h(w[0].data if w else None)} "
            f"bresp={_h(bresp, 1)} expect_bresp=0x{RESP_SLVERR:x} sberror={werr} "
            f"lsu_before={_h(after)} lsu_after={_h(after_wr)} field_mask=0x{POOL_STATUS_MASK:x} "
            f"wdata_diff=0x{(wval ^ after) & POOL_STATUS_MASK:x}",
        )
        cells = 0
        if rd_ok:
            cells |= dbg_sba_bits("pool_status_r64")
        if wr_ok:
            cells |= dbg_sba_bits("pool_w_slverr")
        await self._inst_close(cells)

    def _ext_program(self, code: int, rword: int) -> None:
        top = cocotb.top
        top.ext_port_rsp_bresp_i.value = code
        top.ext_port_rsp_rresp_i.value = code
        top.ext_port_rsp_rdata_i.value = rword

    async def _ext_leg(self) -> None:
        """CHK-DBG-EXT: OKAY and SLVERR replies of the extension port, read and write."""
        clk = cocotb.top.clk_i
        on = self.rd(cocotb.top.ext_port_rsp_on_o)
        if on != 1:
            msg = (
                "CTRL-MISSING EXT-RSP: ext_port_rsp_on_o=0; the entry needs +sep_ext_port_responder"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        word = EXT_FIRST + 8 * self.rng.randrange((EXT_LAST - EXT_FIRST) // 8 + 1)
        self.logger.info("INFO-DRAW ext_word=0x%08x", word)
        ext = SepFabricTap("PR-EXT").start()
        rsp = SepFabricTap("PR-EXT-RSP").start()
        for code in (RESP_OKAY, RESP_SLVERR):
            rword = self.rng.getrandbits(64)
            wword = self.rng.getrandbits(64)
            self.logger.info(
                "INFO-DRAW ext_code=%d ext_reply=0x%016x ext_write=0x%016x", code, rword, wword
            )
            self._ext_program(code, rword)
            await self._inst_open()
            # Read.
            em, rm, sm = ext.mark(), rsp.mark(), self.sb_tap.mark()
            rd, rerr = await self.dmi.sba_read(word, size=8)
            await ClockCycles(clk, SETTLE)
            p_ar = self._beats(ext, em, "ar")
            p_aw = self._beats(ext, em, "aw")
            p_r = self._beats(rsp, rm, "r")
            s_ar = self._beats(self.sb_tap, sm, "ar")
            s_r = self._beats(self.sb_tap, sm, "r")
            sr = s_r[0] if len(s_r) == 1 else None
            rd_ok = self._grade(
                "CHK-DBG-EXT",
                len(p_ar) == 1
                and not p_aw
                and p_ar[0].addr == word
                and p_ar[0].len == 0
                and p_ar[0].size == 3
                and len(s_ar) == 1
                and s_ar[0].addr == word
                and sr is not None
                and sr.resp == code
                and sr.data == rword
                and (rerr == 0) == (code == RESP_OKAY)
                and (code != RESP_OKAY or rd == rword),
                f"dir=R code={code} addr=0x{word:08x} port_ar={len(p_ar)} port_aw={len(p_aw)} "
                f"port_addr={_h(p_ar[0].addr if p_ar else None, 8)} "
                f"port_arlen={_h(p_ar[0].len if p_ar else None, 1)} "
                f"port_arsize={_h(p_ar[0].size if p_ar else None, 1)} dbg_ar={len(s_ar)} "
                f"dbg_r={len(s_r)} dbg_rresp={_h(sr.resp if sr else None, 1)} "
                f"dbg_rdata={_h(sr.data if sr else None)} reply={_h(rword)} sberror={rerr} "
                f"sbdata={_h(rd)}",
            )
            self.logger.info(
                "INFO-EXT-RSP-DRIVE: dir=R port_r=%s set_code=%d set_word=0x%016x",
                " ".join(x.fmt() for x in p_r) or "-",
                code,
                rword,
            )
            # Write.
            em, rm, sm = ext.mark(), rsp.mark(), self.sb_tap.mark()
            werr = await self.dmi.sba_write(word, wword, size=8)
            await ClockCycles(clk, SETTLE)
            p_aw = self._beats(ext, em, "aw")
            p_ar = self._beats(ext, em, "ar")
            p_w = self._beats(ext, em, "w")
            p_b = self._beats(rsp, rm, "b")
            s_aw = self._beats(self.sb_tap, sm, "aw")
            s_b = self._beats(self.sb_tap, sm, "b")
            sb = s_b[0] if len(s_b) == 1 else None
            wr_ok = self._grade(
                "CHK-DBG-EXT",
                len(p_aw) == 1
                and not p_ar
                and p_aw[0].addr == word
                and len(p_w) == 1
                and p_w[0].data == wword
                and p_w[0].strb == 0xFF
                and len(s_aw) == 1
                and s_aw[0].addr == word
                and sb is not None
                and sb.resp == code
                and (werr == 0) == (code == RESP_OKAY),
                f"dir=W code={code} addr=0x{word:08x} port_aw={len(p_aw)} port_ar={len(p_ar)} "
                f"port_addr={_h(p_aw[0].addr if p_aw else None, 8)} port_w={len(p_w)} "
                f"port_wdata={_h(p_w[0].data if p_w else None)} wdata={_h(wword)} "
                f"port_wstrb={_h(p_w[0].strb if p_w else None, 2)} dbg_aw={len(s_aw)} "
                f"dbg_b={len(s_b)} dbg_bresp={_h(sb.resp if sb else None, 1)} sberror={werr}",
            )
            self.logger.info(
                "INFO-EXT-RSP-DRIVE: dir=W port_b=%s set_code=%d",
                " ".join(x.fmt() for x in p_b) or "-",
                code,
            )
            cell = "ext_ok" if code == RESP_OKAY else "ext_err"
            await self._inst_close(dbg_sba_bits(cell) if rd_ok and wr_ok else 0)
        await ext.stop()
        await rsp.stop()

    # ------------------------------------------------ entry S, initiator mix
    async def _acc(
        self, op: SepAxiOp, addr: int, data: int = 0, *, length: int = 8, si: bool = False
    ) -> tuple[int, int]:
        """One single-beat access of the bench LSU master (VeeR EL2 LSU attributes)
        or, with ``si``, the SMN-inbound master (AxPROT 0, AxUSER 0). Returns
        (response code, data).
        """
        size = 2 if length == 4 else 3
        seq = SepAxiAccessSeq(
            f"dbgid_{'si' if si else 'lsu'}_{op.value}_0x{addr:08x}",
            op=op,
            addr=addr,
            wdata=data,
            length=length,
            size=size,
            allow_unverified_write_resp=op is SepAxiOp.WRITE,
            allow_ungraded_read_resp=op is SepAxiOp.READ,
            **({"prot": 0, "user": 0} if si else _lsu_shape(addr, size, op is SepAxiOp.WRITE)),
        )
        if si:
            await self.start_ext_seq(seq)
        else:
            await self.start_seq(seq)
        if seq.timed_out:
            raise AssertionError(f"{'SI' if si else 'LSU'} {op.value} @0x{addr:08x} timed out")
        return seq.resp_code, int(seq.rdata) & ((1 << (8 * length)) - 1)

    async def _initiator_mix_leg(self) -> None:
        """CHK-DBGID-SHIM, CHK-DBGID-EXT, CHK-DBGID-EXT-RD, CHK-DBGID-EFUSE-RD,
        CHK-DBGID-POOL-WR and CHK-DBGID-POOL-RD.

        Each target takes a debug-master access and then an access of another
        initiator, so the target sees requests of two initiators in turn.
        """
        rng = SepSeededRng(self.random_seed() ^ _DBGID_DRAW_SALT)
        await self._mix_shim(rng)
        await self._mix_ext(rng)
        await self._mix_ext_read()
        await self._mix_efuse_read()
        await self._mix_pool(rng)

    async def _mix_shim(self, rng: SepSeededRng) -> None:
        """The SHIM register: debug-master write, bench LSU read and write, debug-master read."""
        clk = cocotb.top.clk_i
        before = await self._lsu(SepAxiOp.READ, SHIM_WORD, lsu_shape=True)
        v_dbg = rng.getrandbits(32)
        while v_dbg == before:
            v_dbg = rng.getrandbits(32)
        v_lsu = rng.getrandbits(32)
        while v_lsu == v_dbg:
            v_lsu = rng.getrandbits(32)
        self.logger.info("INFO-DRAW shim_dbg=0x%08x shim_lsu=0x%08x", v_dbg, v_lsu)
        await self._inst_open()
        werr = await self.dmi.sba_write(SHIM_WORD, v_dbg, size=4)
        await ClockCycles(clk, SETTLE)
        rb_dbg = await self._lsu(SepAxiOp.READ, SHIM_WORD, lsu_shape=True)
        await self._lsu(SepAxiOp.WRITE, SHIM_WORD, v_lsu, lsu_shape=True)
        rd, rerr = await self.dmi.sba_read(SHIM_WORD, size=4)
        self._grade(
            "CHK-DBGID-SHIM",
            werr == 0 and rerr == 0 and rb_dbg == v_dbg and (rd & WORD32) == v_lsu,
            f"dir=dbg addr=0x{SHIM_WORD:08x} before=0x{before:08x} wdata=0x{v_dbg:08x} "
            f"lsu_read=0x{rb_dbg:08x} lsu_wdata=0x{v_lsu:08x} sbdata=0x{rd & WORD32:08x} "
            f"expect_sbdata=0x{v_lsu:08x} sberror_wr={werr} sberror_rd={rerr}",
        )
        rb_lsu = await self._lsu(SepAxiOp.READ, SHIM_WORD, lsu_shape=True)
        self._grade(
            "CHK-DBGID-SHIM",
            rb_lsu == v_lsu,
            f"dir=lsu addr=0x{SHIM_WORD:08x} after_dbg=0x{v_dbg:08x} wdata=0x{v_lsu:08x} "
            f"lsu_read=0x{rb_lsu:08x}",
        )
        await self._inst_close(0)
        await self._lsu(SepAxiOp.WRITE, SHIM_WORD, SHIM_RESET, lsu_shape=True)
        rb = await self._lsu(SepAxiOp.READ, SHIM_WORD, lsu_shape=True)
        if rb != SHIM_RESET:
            raise AssertionError(f"clean-up: SHIM reads 0x{rb:08x}, wrote 0x{SHIM_RESET:08x}")
        self.logger.info("CTRL-RESTORE: SHIM=0x%08x readback=0x%08x", SHIM_RESET, rb)

    async def _mix_ext(self, rng: SepSeededRng) -> None:
        """An extension-port word: debug-master write, then bench LSU write, responder OKAY."""
        clk = cocotb.top.clk_i
        word = EXT_FIRST + 8 * rng.randrange((EXT_LAST - EXT_FIRST) // 8 + 1)
        rword = rng.getrandbits(64)
        w_dbg = rng.getrandbits(64)
        w_lsu = rng.getrandbits(64)
        while w_lsu == w_dbg:
            w_lsu = rng.getrandbits(64)
        self.logger.info(
            "INFO-DRAW mix_ext_word=0x%08x reply=0x%016x dbg=0x%016x lsu=0x%016x",
            word,
            rword,
            w_dbg,
            w_lsu,
        )
        self._ext_program(RESP_OKAY, rword)
        ext = SepFabricTap("PR-EXT").start()
        await self._inst_open(reads=False)
        ids = {}
        for who in ("dbg", "lsu"):
            wval = w_dbg if who == "dbg" else w_lsu
            m = ext.mark()
            if who == "dbg":
                err = await self.dmi.sba_write(word, wval, size=8)
                ok_rsp = err == 0
                rsp_txt = f"sberror={err}"
            else:
                resp, _ = await self._acc(SepAxiOp.WRITE, word, wval)
                ok_rsp = resp == RESP_OKAY
                rsp_txt = f"bresp={resp} expect_bresp={RESP_OKAY}"
            await ClockCycles(clk, SETTLE)
            p_aw = self._beats(ext, m, "aw")
            p_w = self._beats(ext, m, "w")
            ids[who] = p_aw[0].id if len(p_aw) == 1 else None
            self._grade(
                "CHK-DBGID-EXT",
                ok_rsp
                and len(p_aw) == 1
                and p_aw[0].addr == word
                and len(p_w) == 1
                and p_w[0].data == wval
                and p_w[0].strb == 0xFF,
                f"dir={who} addr=0x{word:08x} port_aw={len(p_aw)} "
                f"port_addr={_h(p_aw[0].addr if p_aw else None, 8)} port_w={len(p_w)} "
                f"port_wdata={_h(p_w[0].data if p_w else None)} wdata={_h(wval)} "
                f"port_wstrb={_h(p_w[0].strb if p_w else None, 2)} {rsp_txt}",
            )
        self.logger.info(
            "INFO-DBGID-EXT: port awid dbg=%s lsu=%s (no specification value)",
            _h(ids["dbg"], 2),
            _h(ids["lsu"], 2),
        )
        await self._inst_close(0)
        await ext.stop()

    async def _mix_ext_read(self) -> None:
        """An extension-port word: debug-master read, then bench LSU read, responder OKAY.

        The pair has its own stream, so the draws of the later mix legs keep their
        seed mapping. Each read gets its own reply word.
        """
        clk = cocotb.top.clk_i
        rng = SepSeededRng(self.random_seed() ^ _DBGID_EXT_RD_SALT)
        word = EXT_FIRST + 8 * rng.randrange((EXT_LAST - EXT_FIRST) // 8 + 1)
        replies = {"dbg": rng.getrandbits(64), "lsu": rng.getrandbits(64)}
        while replies["lsu"] == replies["dbg"]:
            replies["lsu"] = rng.getrandbits(64)
        self.logger.info(
            "INFO-DRAW mix_ext_rd_word=0x%08x reply_dbg=0x%016x reply_lsu=0x%016x",
            word,
            replies["dbg"],
            replies["lsu"],
        )
        ext = SepFabricTap("PR-EXT").start()
        await self._inst_open(writes=False)
        order = []
        src = {}
        for who in ("dbg", "lsu"):
            self._ext_program(RESP_OKAY, replies[who])
            m = ext.mark()
            sb_m, lx_m = self.sb_tap.mark(), self.lx_tap.mark()
            if who == "dbg":
                rd, err = await self.dmi.sba_read(word, size=8)
                ok_rsp = err == 0
                rsp_txt = f"sberror={err}"
            else:
                resp, rd = await self._acc(SepAxiOp.READ, word)
                ok_rsp = resp == RESP_OKAY
                rsp_txt = f"rresp={resp} expect_rresp={RESP_OKAY}"
            await ClockCycles(clk, SETTLE)
            p_ar = self._beats(ext, m, "ar")
            p_aw = self._beats(ext, m, "aw")
            order.append(p_ar[0].id if len(p_ar) == 1 else None)
            src[who] = (
                [b.addr for b in self._beats(self.sb_tap, sb_m, "ar")],
                [b.addr for b in self._beats(self.lx_tap, lx_m, "ar")],
            )
            self._grade(
                "CHK-DBGID-EXT-RD",
                ok_rsp
                and len(p_ar) == 1
                and not p_aw
                and p_ar[0].addr == word
                and rd == replies[who],
                f"dir={who} addr=0x{word:08x} port_ar={len(p_ar)} port_aw={len(p_aw)} "
                f"port_addr={_h(p_ar[0].addr if p_ar else None, 8)} "
                f"port_arlen={_h(p_ar[0].len if p_ar else None, 1)} "
                f"port_arsize={_h(p_ar[0].size if p_ar else None, 1)} "
                f"rdata={_h(rd)} reply={_h(replies[who])} {rsp_txt}",
            )
        self._ctrl(
            "DBGID-EXT-RD-ORDER",
            None not in order
            and src["dbg"][0] == [word]
            and word not in src["dbg"][1]
            and src["lsu"][1] == [word]
            and word not in src["lsu"][0],
            f"PR-DBG-SB ar={[hex(a) for a in src['dbg'][0]]} then PR-LSU-XBAR "
            f"ar={[hex(a) for a in src['lsu'][1]]}, one PR-EXT AR each "
            f"(arid dbg={_h(order[0], 2)} lsu={_h(order[1], 2)}): one AR at 0x{word:08x} "
            "from each initiator, the debug-master read first",
        )
        await self._inst_close(0)
        await ext.stop()

    async def _mix_efuse_read(self) -> None:
        """``EFUSE_READ_REQ_TIMEOUT``: bench LSU write of a drawn word, debug-master
        read, then bench LSU read. The pair has its own stream.
        """
        clk = cocotb.top.clk_i
        addr, mask = EFUSE_RD_TIMEOUT, EFUSE_RD_TIMEOUT_MASK
        rng = SepSeededRng(self.random_seed() ^ _DBGID_EFUSE_RD_SALT)
        value = rng.getrandbits(32) & mask
        while value == EFUSE_RD_TIMEOUT_RESET & mask:
            value = rng.getrandbits(32) & mask
        self.logger.info("INFO-DRAW mix_efuse_rd addr=0x%08x value=0x%08x", addr, value)
        await self._lsu(SepAxiOp.WRITE, addr, value, lsu_shape=True)
        await self._inst_open(writes=False)
        sb_m, lx_m = self.sb_tap.mark(), self.lx_tap.mark()
        rd, err = await self.dmi.sba_read(addr, size=4)
        await ClockCycles(clk, SETTLE)
        sb_ar = self._beats(self.sb_tap, sb_m, "ar")
        lx_dbg = self._beats(self.lx_tap, lx_m, "ar")
        lx_m = self.lx_tap.mark()
        got = await self._lsu(SepAxiOp.READ, addr, lsu_shape=True)
        await ClockCycles(clk, SETTLE)
        lx_ar = self._beats(self.lx_tap, lx_m, "ar")
        for who, data, rsp in (("dbg", rd, f"sberror={err}"), ("lsu", got, "rresp=OKAY")):
            fc = field_compare(data, value, mask)
            self._grade(
                "CHK-DBGID-EFUSE-RD",
                fc.ok and (who == "lsu" or err == 0),
                f"dir={who} addr=0x{addr:08x} rdata=0x{data & WORD32:08x} "
                f"expect=0x{value:08x} field_mask=0x{mask:x} {rsp}",
            )
        self._ctrl(
            "DBGID-EFUSE-RD-ORDER",
            [b.addr for b in sb_ar] == [addr]
            and [b.addr for b in lx_ar] == [addr]
            and not any(b.addr == addr for b in lx_dbg),
            f"PR-DBG-SB ar={[hex(b.addr) for b in sb_ar]} "
            f"arid={[hex(b.id) for b in sb_ar]} then PR-LSU-XBAR "
            f"ar={[hex(b.addr) for b in lx_ar]} arid={[hex(b.id) for b in lx_ar]}: "
            f"one AR at 0x{addr:08x} each, the debug-master read first",
        )
        await self._inst_close(0)
        await self._lsu(SepAxiOp.WRITE, addr, EFUSE_RD_TIMEOUT_RESET, lsu_shape=True)
        rb = await self._lsu(SepAxiOp.READ, addr, lsu_shape=True)
        if (rb ^ EFUSE_RD_TIMEOUT_RESET) & mask:
            raise AssertionError(
                f"clean-up: EFUSE_READ_REQ_TIMEOUT reads 0x{rb:08x}, "
                f"wrote 0x{EFUSE_RD_TIMEOUT_RESET:08x}"
            )
        self.logger.info(
            "CTRL-RESTORE: EFUSE_READ_REQ_TIMEOUT=0x%08x readback=0x%08x",
            EFUSE_RD_TIMEOUT_RESET,
            rb,
        )

    async def _mix_pool(self, rng: SepSeededRng) -> None:
        """Entropy-pool STATUS legs; inbound entry ``IN_ENTRY_POOL`` is reset afterwards,
        also when a leg raises.
        """
        ibank = SepFilterBank(self, "in")
        try:
            await self._mix_pool_legs(rng, ibank)
        finally:
            await ibank.program(IN_ENTRY_POOL, FilterEntry())

    async def _mix_pool_legs(self, rng: SepSeededRng, ibank: SepFilterBank) -> None:
        """Entropy-pool STATUS: writes of the debug master, the bench LSU master and the
        SMN-inbound master, then an SMN-inbound read and a bench LSU read.
        """
        clk = cocotb.top.clk_i
        await ibank.program(
            IN_ENTRY_POOL,
            FilterEntry(
                start=POOL_STATUS,
                end=POOL_STATUS + 7,
                enabled=True,
                read_allowed=True,
                write_allowed=True,
                allow_ns=False,
                src_id=0,
            ),
        )
        xext = SepFabricTap("PR-XEXT").start()
        before = await self._lsu(SepAxiOp.READ, POOL_STATUS, length=8, lsu_shape=True)
        prng = SepSeededRng(self.random_seed() ^ _DBGID_POOL_WR_SALT)
        wvals = [self._pool_word(prng, before) for _ in range(4)]
        self.logger.info("INFO-DRAW mix_pool_writes=%s", ",".join(f"0x{v:016x}" for v in wvals))
        await self._inst_open(reads=False)
        sb_m = self.sb_tap.mark()
        werr = await self.dmi.sba_write(POOL_STATUS, wvals[0], size=8)
        await ClockCycles(clk, SETTLE)
        sb_aw = self._beats(self.sb_tap, sb_m, "aw")
        sb_w = self._beats(self.sb_tap, sb_m, "w")
        sb_b = self._beats(self.sb_tap, sb_m, "b")
        sb_bresp = sb_b[0].resp if len(sb_b) == 1 else None
        r_lsu1, _ = await self._acc(SepAxiOp.WRITE, POOL_STATUS, wvals[1])
        m = xext.mark()
        r_si, _ = await self._acc(SepAxiOp.WRITE, POOL_STATUS, wvals[2], si=True)
        await ClockCycles(clk, SETTLE)
        x_aw = self._beats(xext, m, "aw")
        r_lsu2, _ = await self._acc(SepAxiOp.WRITE, POOL_STATUS, wvals[3])
        after = await self._lsu(SepAxiOp.READ, POOL_STATUS, length=8, lsu_shape=True)
        stable = field_compare(after, before, POOL_STATUS_MASK)
        self._grade(
            "CHK-DBGID-POOL-WR",
            werr != 0
            and len(sb_aw) == 1
            and sb_aw[0].addr == POOL_STATUS
            and len(sb_w) == 1
            and sb_w[0].data == wvals[0]
            and sb_bresp == RESP_SLVERR
            and (r_lsu1, r_si, r_lsu2) == (RESP_SLVERR,) * 3
            and len(x_aw) == 1
            and x_aw[0].addr == POOL_STATUS
            and stable.ok,
            f"addr=0x{POOL_STATUS:08x} order=dbg,lsu,si,lsu sberror={werr} "
            f"dbg_aw={len(sb_aw)} dbg_aw_addr={_h(sb_aw[0].addr if sb_aw else None, 8)} "
            f"dbg_w={len(sb_w)} dbg_wdata={_h(sb_w[0].data if sb_w else None)} "
            f"dbg_bresp={_h(sb_bresp, 1)} "
            f"bresp_lsu={r_lsu1} bresp_si={r_si} bresp_lsu2={r_lsu2} "
            f"expect_bresp={RESP_SLVERR} xext_aw={len(x_aw)} "
            f"xext_addr={_h(x_aw[0].addr if x_aw else None, 8)} lsu_before={_h(before)} "
            f"lsu_after={_h(after)} field_mask=0x{POOL_STATUS_MASK:x} "
            f"wdata_diff={','.join(f'0x{(v ^ before) & POOL_STATUS_MASK:x}' for v in wvals)}",
        )
        m = xext.mark()
        rresp, si_data = await self._acc(SepAxiOp.READ, POOL_STATUS, si=True)
        await ClockCycles(clk, SETTLE)
        x_ar = self._beats(xext, m, "ar")
        after_rd = await self._lsu(SepAxiOp.READ, POOL_STATUS, length=8, lsu_shape=True)
        c0 = field_compare(si_data, after, POOL_STATUS_MASK)
        c1 = field_compare(si_data, after_rd, POOL_STATUS_MASK)
        self._grade(
            "CHK-DBGID-POOL-RD",
            len(x_ar) == 1 and x_ar[0].addr == POOL_STATUS and c0.ok and c1.ok,
            f"addr=0x{POOL_STATUS:08x} order=si,lsu xext_ar={len(x_ar)} "
            f"xext_addr={_h(x_ar[0].addr if x_ar else None, 8)} si_data={_h(si_data)} "
            f"lsu_before={_h(after)} lsu_after={_h(after_rd)} "
            f"field_mask=0x{POOL_STATUS_MASK:x} rresp={rresp}",
        )
        await self._inst_close(0)
        await xext.stop()

    # ------------------------------------------------ entry S, ABR register
    @staticmethod
    def _abr_hits(beats: list, ch: str) -> int:
        return sum(
            1
            for b in beats
            if b.ch == ch and b.addr is not None and ABR_WINDOW.base <= b.addr <= ABR_WINDOW.end
        )

    async def _abr_leg(self) -> None:
        """CHK-DBG-ABR-WR, CHK-DBG-ABR-RD and CTRL-DBG-ABR-REACH on ABR ``global_intr_en_r``.

        A debug-master write and read of the register, each in its own tap window;
        the bench LSU accesses lie before, between and after the windows, and between
        them the bench LSU writes a second word that differs from the debug-master
        word and from the reset value on the field mask, which the debug-master read
        must return. The register returns to its reset value whatever the outcome.
        """
        clk = cocotb.top.clk_i
        rng = SepSeededRng(self.random_seed() ^ _DBGABR_DRAW_SALT)
        wval = rng.getrandbits(32)
        while not wval & ABR_GIE_MASK:
            wval = rng.getrandbits(32)
        want = wval & ABR_GIE_MASK
        # The bench LSU word of the read differs from the debug-master word and from
        # the reset value on the field mask, so an ``sbdata`` that keeps the write
        # word fails the read grade.
        rval = rng.getrandbits(32)
        while rval & ABR_GIE_MASK in (0, want, ABR_GIE_RESET & ABR_GIE_MASK):
            rval = rng.getrandbits(32)
        rwant = rval & ABR_GIE_MASK
        self.logger.info("INFO-DRAW abr_global_intr_en=0x%08x read_word=0x%08x", wval, rval)
        try:
            pre = await self._lsu(SepAxiOp.READ, ABR_GIE, lsu_shape=True)
            self._ctrl(
                "DBG-ABR-PRE",
                (pre ^ ABR_GIE_RESET) & ABR_GIE_MASK == 0,
                f"pre-read addr=0x{ABR_GIE:08x} value=0x{pre:08x} "
                f"expect_reset=0x{ABR_GIE_RESET:08x} field_mask=0x{ABR_GIE_MASK:x}",
            )
            await self._inst_open()
            sb_m, lx_m = self.sb_tap.mark(), self.lx_tap.mark()
            werr = await self.dmi.sba_write(ABR_GIE, wval, size=4)
            await ClockCycles(clk, SETTLE)
            w_sb, w_lx = self.sb_tap.since(sb_m), self.lx_tap.since(lx_m)
            lsu_rb = await self._lsu(SepAxiOp.READ, ABR_GIE, lsu_shape=True)
            aw = [b for b in w_sb if b.ch == "aw"]
            bb = [b for b in w_sb if b.ch == "b"]
            bresp = bb[0].resp if len(bb) == 1 else None
            self._grade(
                "CHK-DBG-ABR-WR",
                len(aw) == 1
                and aw[0].addr == ABR_GIE
                and len(bb) == 1
                and bresp == RESP_OKAY
                and werr == 0
                and (lsu_rb ^ want) & ABR_GIE_MASK == 0,
                f"dbg write addr=0x{ABR_GIE:08x} wval=0x{wval:08x} aw_beats={len(aw)} "
                f"aw_addr={_h(aw[0].addr if aw else None, 8)} b_beats={len(bb)} "
                f"resp={_h(bresp, 1)} sberror={werr} lsu_rb=0x{lsu_rb:08x} "
                f"expect=0x{want:08x} field_mask=0x{ABR_GIE_MASK:x}",
            )
            await self._lsu(SepAxiOp.WRITE, ABR_GIE, rval, lsu_shape=True)
            new_rb = await self._lsu(SepAxiOp.READ, ABR_GIE, lsu_shape=True)
            # sba_write leaves sbreadondata 0, so this DMI read starts no bus read.
            sb_pre = await self.dmi.dmi_read(DM_SBDATA0)
            sentinel, serr = await self._sbdata_sentinel(rwant, ABR_GIE_MASK)
            sb_m, lx_m = self.sb_tap.mark(), self.lx_tap.mark()
            rd, rerr = await self.dmi.sba_read(ABR_GIE, size=4)
            await ClockCycles(clk, SETTLE)
            r_sb, r_lx = self.sb_tap.since(sb_m), self.lx_tap.since(lx_m)
            ar = [b for b in r_sb if b.ch == "ar"]
            rr = [b for b in r_sb if b.ch == "r"]
            r_one = rr[0] if len(rr) == 1 else None
            rresp = r_one.resp if r_one else None
            rdata = lane32(r_one.data, ABR_GIE) if r_one and r_one.data is not None else None
            sbdata = rd & WORD32
            self._grade(
                "CHK-DBG-ABR-RD",
                len(ar) == 1
                and ar[0].addr == ABR_GIE
                and r_one is not None
                and rresp == RESP_OKAY
                and rerr == 0
                and rdata is not None
                and (new_rb ^ rwant) & ABR_GIE_MASK == 0
                and (sb_pre & WORD32) == wval
                and (sb_pre ^ rwant) & ABR_GIE_MASK != 0
                and serr == 0
                and (rdata ^ rwant) & ABR_GIE_MASK == 0
                and (sbdata ^ rwant) & ABR_GIE_MASK == 0,
                f"dbg read addr=0x{ABR_GIE:08x} ar_beats={len(ar)} "
                f"ar_addr={_h(ar[0].addr if ar else None, 8)} r_beats={len(rr)} "
                f"resp={_h(rresp, 1)} sberror={rerr} r_lane={_h(rdata, 8)} "
                f"sbdata_pre=0x{sb_pre:08x} expect_pre=0x{wval:08x} "
                f"sentinel=0x{sentinel:08x} sentinel_sberror={serr} sbdata=0x{sbdata:08x} "
                f"lsu_before=0x{lsu_rb:08x} lsu_wr=0x{rval:08x} lsu_new_rb=0x{new_rb:08x} "
                f"expect=0x{rwant:08x} dbg_wdata_masked=0x{want:08x} "
                f"field_mask=0x{ABR_GIE_MASK:x}",
            )
            lx_ar = self._abr_hits(w_lx + r_lx, "ar")
            lx_aw = self._abr_hits(w_lx + r_lx, "aw")
            self._ctrl(
                "DBG-ABR-REACH",
                [b.addr for b in ar] == [ABR_GIE]
                and [b.addr for b in aw] == [ABR_GIE]
                and lx_ar == 0
                and lx_aw == 0,
                f"ar=[{' '.join(_h(b.addr, 8) for b in ar) or '-'}] "
                f"aw=[{' '.join(_h(b.addr, 8) for b in aw) or '-'}] on PR-DBG-SB, "
                f"lsu_xbar_ar_to_abr={lx_ar} lsu_xbar_aw_to_abr={lx_aw}",
            )
            self.logger.info(
                "INFO-DBG-ABR: sberror_wr=%d bresp=%s sberror_rd=%d rresp=%s sbdata=0x%08x",
                werr,
                _h(bresp, 1),
                rerr,
                _h(rresp, 1),
                sbdata,
            )
            await self._inst_close(0)
        finally:
            # Clean-up, outside the windows: the reset value back.
            await self._lsu(SepAxiOp.WRITE, ABR_GIE, ABR_GIE_RESET, lsu_shape=True)
            rb = await self._lsu(SepAxiOp.READ, ABR_GIE, lsu_shape=True)
            self._ctrl(
                "RESTORE",
                (rb ^ ABR_GIE_RESET) & ABR_GIE_MASK == 0,
                f"ABR_GLOBAL_INTR_EN=0x{ABR_GIE_RESET:08x} readback=0x{rb:08x}",
            )
        self.logger.info(
            "INFO-DBG-ABR-ID: the debug-master ID on the ABR port has no tap; not graded"
        )

    async def _nc_leg(self) -> None:
        """CHK-DBG-NC: the boot ROM base and an ICCM word, read and write."""
        clk = cocotb.top.clk_i
        iccm = ICCM_BASE + 8 * self.rng.randrange(ICCM_SIZE // 8)
        self.logger.info("INFO-DRAW iccm_word=0x%08x", iccm)
        rom = SepFabricTap("PR-ROM").start()
        tcm = SepFabricTap("PR-XBAR-TCM").start()
        live_rom, live_tcm = await self._nc_live(rom, tcm, iccm)
        for name, addr, cell in (("ROM", ROM_BASE, "rom"), ("ICCM", iccm, "iccm")):
            wval = self.rng.getrandbits(64)
            self.logger.info("INFO-DRAW nc_write target=%s value=0x%016x", name, wval)
            await self._inst_open()
            passed = []
            for d in ("r", "w"):
                rm, tm, sm = rom.mark(), tcm.mark(), self.sb_tap.mark()
                if d == "r":
                    data, err = await self.dmi.sba_read(addr, size=8)
                else:
                    data, err = None, await self.dmi.sba_write(addr, wval, size=8)
                await ClockCycles(clk, SETTLE)
                n_rom = len(rom.since(rm))
                n_tcm = len(tcm.since(tm))
                req = self._beats(self.sb_tap, sm, "ar" if d == "r" else "aw")
                w = self._beats(self.sb_tap, sm, "w")
                rsp = self._beats(self.sb_tap, sm, d if d == "r" else "b")
                ok = self._grade(
                    "CHK-DBG-NC",
                    len(req) == 1
                    and req[0].addr == addr
                    and (d == "r" or (len(w) == 1 and w[0].data == wval))
                    and len(rsp) == 1
                    and n_rom == 0
                    and n_tcm == 0
                    and live_rom >= 1
                    and live_tcm >= 1,
                    f"target={name} dir={d.upper()} addr=0x{addr:08x} dbg_req={len(req)} "
                    f"dbg_addr={_h(req[0].addr if req else None, 8)} dbg_w={len(w)} "
                    f"dbg_rsp={len(rsp)} pr_rom_beats={n_rom} pr_xbar_tcm_beats={n_tcm} "
                    f"probe_pr_rom_beats={live_rom} probe_pr_xbar_tcm_beats={live_tcm}",
                )
                self.logger.info(
                    "INFO-DBG-NOTCONN: target=%s dir=%s resp=%s sberror=%d data=%s",
                    name,
                    d.upper(),
                    _h(rsp[0].resp if rsp else None, 1),
                    err,
                    _h(data),
                )
                if ok:
                    passed.append(f"{cell}_{d}")
            await self._inst_close(dbg_sba_bits(*passed) if len(passed) == 2 else 0)
        await rom.stop()
        await tcm.stop()

    async def _nc_live(self, rom: SepFabricTap, tcm: SepFabricTap, iccm: int) -> tuple[int, int]:
        """Positive probes of the two silence taps, outside every window.

        An LSU read of the boot ROM base must put a request on PR-ROM, and a
        secure DMA copy of one SRAM word to the ICCM word must put a write on
        PR-XBAR-TCM. The counts are read on the tap objects that CHK-DBG-NC
        reads; a count of 0 fails CHK-DBG-NC and prints CTRL-MISSING NC-LIVE.
        """
        clk = cocotb.top.clk_i
        word = self.rng.getrandbits(32)
        self.logger.info("INFO-DRAW nc_probe_word=0x%08x", word)
        rm = rom.mark()
        await self.start_seq(
            SepAxiAccessSeq(
                "nc_probe_rom_rd",
                op=SepAxiOp.READ,
                addr=ROM_BASE,
                length=8,
                size=3,
                allow_ungraded_read_resp=True,
            )
        )
        await ClockCycles(clk, SETTLE)
        live_rom = len(rom.since(rm, "req"))
        dma = SepDmaOps(self)
        await SepMemWords(self).fill(DMA_PROBE_SRC, [word])
        await dma.clean_state()
        await dma.program_range(0x0, 0xFFFF_FFFF, valid=True)
        await dma.program_transfer(
            src=DMA_PROBE_SRC,
            dst=iccm,
            total=DMA_WORD_BYTES,
            chunk=DMA_WORD_BYTES,
            width_enc=DMA_WIDTH_ENC,
        )
        tm = tcm.mark()
        await dma.go()
        st = await dma.poll_status(
            lambda x: bool(x.done or x.error), dma.done_bound(DMA_WORD_BYTES), "nc probe"
        )
        await ClockCycles(clk, SETTLE)
        live_tcm = len(tcm.since(tm, "aw"))
        line = (
            f"lsu_rom_read pr_rom_req={live_rom} dma_copy src=0x{DMA_PROBE_SRC:08x} "
            f"dst=0x{iccm:08x} status={st.fmt()} pr_xbar_tcm_aw={live_tcm}"
        )
        if live_rom >= 1 and live_tcm >= 1:
            self.logger.info("CTRL-NC-LIVE: %s", line)
        else:
            self.logger.error("CTRL-MISSING NC-LIVE: %s", line)
            self.failures.append(f"CTRL-MISSING NC-LIVE: {line}")
        return live_rom, live_tcm

    async def _crypto_leg(self) -> None:
        """Step 21: debug-master accesses of every crypto-port target in one instance.

        CHK-DBG-SBA-CRYPTO grades, for each read-write target, a debug-master
        write of a drawn word that the bench LSU master then reads back under the
        RDL field mask, and a debug-master read of a second drawn word that the
        bench LSU master wrote first, distinct from the debug-master word and the
        reset under the mask; both with ``sberror`` 0. A one-bit target has no
        such word: its read is graded against the debug-master word with one AR
        beat at the target and one R beat whose 32-bit lane carries that word
        under the mask on PR-DBG-SB. Two writes of 0 to the shadowed AES
        ``CTRL_AUX_SHADOWED`` move the bench LSU readback from the RDL reset to
        0. A read and a write of the TRNG window each show one AR or AW at its
        base and one R or B beat on PR-DBG-SB with the memory-map code (the read
        also its word in the 32-bit lane) and ``sberror`` not 0. A read and a
        write of a drawn word of the Reserved row after OTBN each show one AR or
        AW at that word and one R or B beat; INFO-DBG-SBA-CRYPTO-HOLE logs the
        code, lane and ``sberror``.
        """
        clk = cocotb.top.clk_i
        rng = SepSeededRng(self.random_seed() ^ _CRYPTO_SALT)
        draws = []
        for name, addr, mask, reset in CRYPTO_RW_TARGETS:
            wr = rng.getrandbits(32)
            while not (wr ^ reset) & mask:
                wr = rng.getrandbits(32)
            new = None
            if bin(mask).count("1") >= 2:
                new = rng.getrandbits(32)
                while not (new ^ wr) & mask or not (new ^ reset) & mask:
                    new = rng.getrandbits(32)
            draws.append((name, addr, mask, reset, wr, new))
        hole = CRYPTO_HOLE + 4 * rng.randrange(CRYPTO_HOLE_WORDS)
        self.logger.info(
            "INFO-DRAW crypto hole=0x%08x %s",
            hole,
            " ".join(
                f"{n}:wr=0x{w:08x},new={'-' if v is None else f'0x{v:08x}'}"
                for n, _a, _m, _r, w, v in draws
            ),
        )
        await self._inst_open()
        for name, addr, mask, reset, wr, new in draws:
            err = await self.dmi.sba_write(addr, wr)
            await ClockCycles(clk, SETTLE)
            got = await self._lsu(SepAxiOp.READ, addr)
            fc = field_compare(got, wr, mask)
            self._grade(
                "CHK-DBG-SBA-CRYPTO",
                fc.ok and err == 0,
                f"target={name} dir=W addr=0x{addr:08x} wr=0x{wr:08x} lsu_rb=0x{got:08x} "
                f"field_mask=0x{mask:x} sberror={err}",
            )
            if new is not None:
                await self._lsu(SepAxiOp.WRITE, addr, new)
                data, err = await self.dmi.sba_read(addr)
                fc = field_compare(data, new, mask)
                self._grade(
                    "CHK-DBG-SBA-CRYPTO",
                    fc.ok and err == 0,
                    f"target={name} dir=R addr=0x{addr:08x} lsu_wr=0x{new:08x} "
                    f"sbdata={_h(data, 8)} field_mask=0x{mask:x} sberror={err}",
                )
            else:
                sm = self.sb_tap.mark()
                data, err = await self.dmi.sba_read(addr)
                await ClockCycles(clk, SETTLE)
                ar = [b.addr for b in self._beats(self.sb_tap, sm, "ar")]
                rsp = self._beats(self.sb_tap, sm, "r")
                lane = lane32(rsp[0].data, addr) if len(rsp) == 1 else None
                fc = field_compare(data, wr, mask)
                self._grade(
                    "CHK-DBG-SBA-CRYPTO",
                    fc.ok
                    and err == 0
                    and ar == [addr]
                    and lane is not None
                    and field_compare(lane, wr, mask).ok,
                    f"target={name} dir=R addr=0x{addr:08x} dbg_wr=0x{wr:08x} "
                    f"sbdata={_h(data, 8)} field_mask=0x{mask:x} sberror={err} "
                    f"ar={' '.join(_h(a, 8) for a in ar) or '-'} r_beats={len(rsp)} "
                    f"r_lane={_h(lane, 8)}",
                )
            await self._lsu(SepAxiOp.WRITE, addr, reset)
        before = await self._lsu(SepAxiOp.READ, AES_AUX) & AES_AUX_MASK
        sm = self.sb_tap.mark()
        errs = [await self.dmi.sba_write(AES_AUX, 0) for _ in range(2)]
        await ClockCycles(clk, SETTLE)
        aw = [b.addr for b in self._beats(self.sb_tap, sm, "aw")]
        codes = [b.resp for b in self._beats(self.sb_tap, sm, "b")]
        after = await self._lsu(SepAxiOp.READ, AES_AUX) & AES_AUX_MASK
        self._grade(
            "CHK-DBG-SBA-CRYPTO",
            before == AES_AUX_RESET
            and after == 0
            and aw == [AES_AUX] * 2
            and codes == [RESP_OKAY] * 2
            and errs == [0, 0],
            f"target=AES.CTRL_AUX_SHADOWED dir=W addr=0x{AES_AUX:08x} wr=0x0,0x0 "
            f"lsu_before=0x{before:x} expect_before=0x{AES_AUX_RESET:x} lsu_after=0x{after:x} "
            f"field_mask=0x{AES_AUX_MASK:x} aw={' '.join(_h(a, 8) for a in aw) or '-'} "
            f"resp={' '.join(_h(c, 1) for c in codes) or '-'} sberror={errs}",
        )
        for _ in range(2):
            await self._lsu(SepAxiOp.WRITE, AES_AUX, AES_AUX_RESET)
        for name, addr in (("TRNG", TRNG_BASE), ("CRYPTO_HOLE", hole)):
            for d in ("r", "w"):
                sm = self.sb_tap.mark()
                if d == "r":
                    _data, err = await self.dmi.sba_read(addr)
                else:
                    err = await self.dmi.sba_write(addr, rng.getrandbits(32))
                await ClockCycles(clk, SETTLE)
                rsp = self._beats(self.sb_tap, sm, d if d == "r" else "b")
                lane = lane32(rsp[0].data, addr) if d == "r" and len(rsp) == 1 else None
                req = [b.addr for b in self._beats(self.sb_tap, sm, "ar" if d == "r" else "aw")]
                if name == "CRYPTO_HOLE":
                    self._grade(
                        "CHK-DBG-SBA-CRYPTO",
                        len(rsp) == 1 and req == [addr],
                        f"target={name} dir={d.upper()} addr=0x{addr:08x} beats={len(rsp)} "
                        f"a{d}={' '.join(_h(a, 8) for a in req) or '-'}",
                    )
                    self.logger.info(
                        "INFO-DBG-SBA-CRYPTO-HOLE: dir=%s addr=0x%08x resp=%s lane=%s sberror=%d "
                        "(memory_map.adoc states the cell at the SEP inbound AXI port only)",
                        d.upper(),
                        addr,
                        " ".join(_h(b.resp, 1) for b in rsp) or "-",
                        _h(lane, 8),
                        err,
                    )
                    continue
                code, word = RESP_DECERR, TRNG_RDATA if d == "r" else None
                self._grade(
                    "CHK-DBG-SBA-CRYPTO",
                    len(rsp) == 1
                    and req == [addr]
                    and rsp[0].resp == code
                    and err != 0
                    and (word is None or lane == word),
                    f"target={name} dir={d.upper()} addr=0x{addr:08x} beats={len(rsp)} "
                    f"a{d}={' '.join(_h(a, 8) for a in req) or '-'} "
                    f"resp={' '.join(_h(b.resp, 1) for b in rsp) or '-'} expect_resp=0x{code:x} "
                    f"sberror={err} lane={_h(lane, 8)} expect_lane={_h(word, 8)}",
                )
        await self._inst_close(0)

    async def _sba_info_leg(self) -> None:
        """Step 22: debug-master read and write of six targets in one instance.

        CHK-DBG-AXPROT grades the AR and AW beats of the instance.
        CHK-DBG-SBA-ISO grades both accesses of ISOLATED (HMAC in software
        reset): the PR-DBG-SB R or B beat answers SLVERR, the R beat carries
        ``0x1501A7ED`` in the 32-bit lane of the access, and ``sberror`` is not
        0. CHK-DBG-SBA-REG grades the bench-LSU readback after the write to
        FILT_START (the written value on the ``start_addr`` field, rounded only
        when START and END share a granule) and to LC_RSVD (the value before
        the write OR the written bit), and the debug-master read of each, which
        returns in ``sbdata`` the bench-LSU value read after a non-zero preload
        (CTRL-DBG-SBA-PRELOAD). Each
        of the four register accesses shows one R or B beat on PR-DBG-SB, whose
        code is logged and not graded, and ``sberror`` reads 0. PIC_BASE, HOLE and PAST are logged as INFO-DBG-SBA.
        """
        clk = cocotb.top.clk_i
        hole = HOLE_FIRST + 8 * self.rng.randrange((HOLE_LAST - HOLE_FIRST) // 8 + 1)
        # An unlocked entry makes the FILT_START write a legal access, whose golden
        # response is OKAY (filter_ctrl.rdl, locked: a locked entry refuses writes).
        disabled = {}
        for i in range(INFILT_ENTRIES):
            cfg = await self._lsu(
                SepAxiOp.READ, INFILT_BASE + i * FILTER_STRIDE + FILTER_CONFIG, length=8
            )
            if not cfg & (F_ENTRY_ENABLED | F_LOCKED):
                disabled[i] = cfg
        if not disabled:
            raise AssertionError("set-up: no disabled and unlocked inbound filter entry")
        filt = self.rng.choice(list(disabled))
        filt_start = INFILT_BASE + filt * FILTER_STRIDE + FILTER_START_ADDR
        demote_bit = 2 + self.rng.randrange(62)
        targets = (
            ("PIC_BASE", PIC_BASE, 4),
            ("HOLE", hole, 8),
            ("PAST", DMA_PAST, 4),
            ("ISOLATED", _HMAC.addr("MSG_LENGTH_LOWER"), 4),
            ("FILT_START", filt_start, 8),
            ("LC_RSVD", DEMOTE_2, 8),
        )
        wvals = {
            name: (1 << demote_bit) if name == "LC_RSVD" else self.rng.getrandbits(8 * size)
            for name, _addr, size in targets
        }
        # Non-zero preloads: the debug-master read of each target then returns a
        # value that the reset-valued registers around it do not hold.
        pre_start = self.rng.randrange(1, 1 << 44) << 12
        pre_bit = demote_bit
        while pre_bit == demote_bit:
            pre_bit = 2 + self.rng.randrange(62)
        self.logger.info(
            "INFO-DRAW sba_obs hole=0x%08x filt_entry=%d demote_bit=%d writes=%s "
            "pre_start=0x%x pre_bit=%d",
            hole,
            filt,
            demote_bit,
            " ".join(f"{n}:0x{v:x}" for n, v in wvals.items()),
            pre_start,
            pre_bit,
        )
        sw_rst = await self._lsu(SepAxiOp.READ, SW_RESET_N)
        start_orig = await self._lsu(SepAxiOp.READ, filt_start, length=8)
        await self._lsu(SepAxiOp.WRITE, filt_start, pre_start & 0xFFFF_FFFF)
        await self._lsu(SepAxiOp.WRITE, filt_start + 4, pre_start >> 32)
        await self._lsu(SepAxiOp.WRITE, DEMOTE_2 + 4 * (pre_bit // 32), 1 << (pre_bit % 32))
        start_before = await self._lsu(SepAxiOp.READ, filt_start, length=8)
        end_rb = await self._lsu(
            SepAxiOp.READ, filt_start - FILTER_START_ADDR + FILTER_END_ADDR, length=8
        )
        lc_before = await self._lsu(SepAxiOp.READ, DEMOTE_2, length=8)
        pre = (
            f"start_rb={_h(start_before)} pre_start=0x{pre_start:x} "
            f"field_mask=0x{FILTER_ADDR_MASK:x} lc_rb={_h(lc_before)} pre_bit={pre_bit}"
        )
        if start_before & FILTER_ADDR_MASK and lc_before >> pre_bit & 1:
            self.logger.info("CTRL-DBG-SBA-PRELOAD: %s", pre)
        else:
            self.logger.error("CTRL-MISSING DBG-SBA-PRELOAD: %s", pre)
            self.failures.append(f"CTRL-MISSING DBG-SBA-PRELOAD: {pre}")
        # START_ADDR write-back (hw/ip/axi_filter/regs/filter_ctrl.rdl:94-102): the
        # granule is 4 KiB with allow_burst, else 2^data_bus_width bytes; hardware
        # writes the rounded START back only when START and END share a granule.
        cfg = disabled[filt]
        gran = 0x1000 if cfg & F_ALLOW_BURST else 1 << ((cfg >> DBW_LSB) & DBW_MASK)
        start_w = wvals["FILT_START"] & FILTER_ADDR_MASK
        same = start_w // gran == (end_rb & FILTER_ADDR_MASK) // gran
        before = {"FILT_START": start_before, "LC_RSVD": lc_before}
        expect = {
            "FILT_START": start_w & ~(gran - 1) if same else start_w,
            "LC_RSVD": lc_before | wvals["LC_RSVD"],
        }
        await self._inst_open()
        for name, addr, size in targets:
            if name == "ISOLATED":
                await self._lsu(SepAxiOp.WRITE, SW_RESET_N, sw_rst & ~HMAC_RST_FIELD)
            for d in ("r", "w"):
                sm = self.sb_tap.mark()
                if d == "r":
                    data, err = await self.dmi.sba_read(addr, size=size)
                else:
                    data, err = None, await self.dmi.sba_write(addr, wvals[name], size=size)
                await ClockCycles(clk, SETTLE)
                rsp = self._beats(self.sb_tap, sm, d if d == "r" else "b")
                codes = " ".join(_h(b.resp, 1) for b in rsp) or "-"
                if name == "ISOLATED":
                    lane = lane32(rsp[0].data, addr) if d == "r" and len(rsp) == 1 else None
                    ax = [b.addr for b in self._beats(self.sb_tap, sm, "ar" if d == "r" else "aw")]
                    self._grade(
                        "CHK-DBG-SBA-ISO",
                        ax == [addr]
                        and len(rsp) == 1
                        and rsp[0].resp == RESP_SLVERR
                        and err != 0
                        and (d == "w" or lane == ISO_DATA),
                        f"target=ISOLATED dir={d.upper()} addr=0x{addr:08x} "
                        f"pr_dbg_sb_a{d}=[{','.join(_h(a, 8) for a in ax)}] beats={len(rsp)} "
                        f"resp={codes} expect_resp=0x{RESP_SLVERR:x} sberror={err} "
                        + (
                            f"r_data={_h(rsp[0].data if rsp else None)} lane={_h(lane, 8)} "
                            f"expect_lane=0x{ISO_DATA:08x}"
                            if d == "r"
                            else "expect_sberror=nonzero"
                        ),
                    )
                elif name in expect:
                    mask = FILTER_ADDR_MASK if name == "FILT_START" else (1 << 64) - 1
                    if d == "r":
                        got, exp = data, before[name]
                    else:
                        got, exp = await self._lsu(SepAxiOp.READ, addr, length=8), expect[name]
                    fc = field_compare(got, exp, mask)
                    # The request address on PR-DBG-SB is the address the debug
                    # master issues; the preloaded value grades where the read lands.
                    ax = [b.addr for b in self._beats(self.sb_tap, sm, "ar" if d == "r" else "aw")]
                    self._grade(
                        "CHK-DBG-SBA-REG",
                        fc.ok and len(rsp) == 1 and err == 0 and ax == [addr],
                        f"target={name} dir={d.upper()} addr=0x{addr:08x} "
                        f"pr_dbg_sb_{'ar' if d == 'r' else 'aw'}={[_h(a) for a in ax]} "
                        f"wr={'-' if d == 'r' else _h(wvals[name])} "
                        f"{'sbdata' if d == 'r' else 'lsu_rb'}={_h(got)} expect={_h(exp)} "
                        f"field_mask=0x{mask:x} resp={codes} sberror={err}"
                        + (
                            f" end={_h(end_rb)} granule=0x{gran:x} same_granule={int(same)}"
                            if name == "FILT_START"
                            else f" before={_h(lc_before)}"
                        ),
                    )
                else:
                    self.logger.info(
                        "INFO-DBG-SBA target=%s dir=%s addr=0x%08x resp=%s sberror=%d data=%s",
                        name,
                        d.upper(),
                        addr,
                        codes,
                        err,
                        "-" if d == "w" else _h(data),
                    )
            if name == "ISOLATED":
                await self._lsu(SepAxiOp.WRITE, SW_RESET_N, sw_rst)
            if name == "FILT_START":
                await self._lsu(SepAxiOp.WRITE, filt_start, start_orig & 0xFFFF_FFFF)
                await self._lsu(SepAxiOp.WRITE, filt_start + 4, start_orig >> 32)
        await self._inst_close(0)

    async def _remap_program(self, csr_base: int, region: int, word: int) -> None:
        attrs = csr_base + region * REMAP_STRIDE + REMAP_ATTRS
        await self._lsu(SepAxiOp.WRITE, attrs, word & 0xFFFF_FFFF)
        await self._lsu(SepAxiOp.WRITE, attrs + 4, word >> 32)
        got = await self._lsu(SepAxiOp.READ, attrs) | (
            await self._lsu(SepAxiOp.READ, attrs + 4) << 32
        )
        fc = field_compare(got, word, REMAP_OFFSET_FIELD | REMAP_VALID_FIELD)
        if not fc.ok:
            raise AssertionError(f"set-up: remap region {region} attrs {fc.fields()}")
        self.logger.info(
            "CTRL-REMAP-PROGRAM: csr=0x%08x region=%d %s", csr_base, region, fc.fields()
        )

    async def _remap_leg(self) -> None:
        """CHK-DBG-REMAP: a debug-master write and read of one AP and one STEE word."""
        clk = cocotb.top.clk_i
        filt = SepFilterBank(self, "out")
        classes = []
        for path, region_base, csr_base, pair in REMAP_PATHS:
            region = self.rng.randrange(N_REGIONS)
            intra = self.rng.randrange(1 << IDX_START) & ~7
            local = region_base + (region << IDX_START) + intra
            while True:
                offset = self.rng.getrandbits(ADDR_BITS - IDX_START) << IDX_START
                if offset >> 32:
                    break
            translated = offset | (local & REGION_MASK)
            wval = self._draw_word()
            self.logger.info(
                "INFO-DRAW remap path=%s region=%d local=0x%08x offset=0x%014x translated=0x%014x "
                "write=0x%016x",
                path,
                region,
                local,
                offset,
                translated,
                wval,
            )
            await self._remap_program(csr_base, region, offset | REMAP_VALID_FIELD)
            lo, hi = granule8(translated)
            for idx, ns in zip(pair, (0, 1)):
                await filt.program(
                    idx,
                    FilterEntry(
                        start=lo,
                        end=hi,
                        enabled=True,
                        read_allowed=True,
                        write_allowed=True,
                        allow_ns=bool(ns),
                        src_id=OTHERS_SOURCE_ID,
                    ),
                )
            classes.append((path, csr_base, region, local, translated, wval, pair))
        out = SepFabricTap("PR-OUT").start()
        rsp = SepFabricTap("PR-OUT-RSP").start()
        for path, _csr, _region, local, translated, wval, _pair in classes:
            ns = outbound_ns(path, translated)
            await self._inst_open()
            passed = []
            for d in ("w", "r"):
                om, rm, sm = out.mark(), rsp.mark(), self.sb_tap.mark()
                if d == "w":
                    err = await self.dmi.sba_write(local, wval, size=8)
                    data = None
                else:
                    data, err = await self.dmi.sba_read(local, size=8)
                await ClockCycles(clk, SETTLE)
                ach = "aw" if d == "w" else "ar"
                cap = self._beats(out, om, ach)
                other = self._beats(out, om, "ar" if d == "w" else "aw")
                ow = self._beats(out, om, "w")
                req = self._beats(self.sb_tap, sm, ach)
                c = cap[0] if len(cap) == 1 else None
                prot1 = None if c is None or c.prot is None else (c.prot >> 1) & 1
                ok = self._grade(
                    "CHK-DBG-REMAP",
                    c is not None
                    and not other
                    and c.addr == translated
                    and c.user == OTHERS_SOURCE_ID
                    and prot1 == ns
                    and (d == "r" or (len(ow) == 1 and ow[0].data == wval))
                    and len(req) == 1
                    and req[0].addr == local,
                    f"path={path} dir={d.upper()} local=0x{local:08x} dbg_req={len(req)} "
                    f"out_captures={len(cap)} out_other={len(other)} "
                    f"out_addr={_h(c.addr if c else None, 14)} expect_addr=0x{translated:014x} "
                    f"out_user={_h(c.user if c else None, 3)} "
                    f"expect_user=0x{OTHERS_SOURCE_ID:03x} ns={_h(prot1, 1)} expect_ns={ns} "
                    f"out_w={len(ow)} out_wdata={_h(ow[0].data if ow else None)} "
                    f"wdata={_h(wval) if d == 'w' else 'na'}",
                )
                reply = self._beats(rsp, rm, "b" if d == "w" else "r")
                rb = reply[0] if len(reply) == 1 else None
                last = None if rb is None else rb.fields.get("last")
                rsp_ok = rb is not None and rb.resp == RESP_OKAY and (d == "w" or last == 1)
                out_resp = "none" if rb is None else _h(rb.resp, 1)
                self._ctrl(
                    "DBG-REMAP-RSP",
                    rsp_ok,
                    f"path={path} dir={d.upper()} out_rsp={len(reply)} out_resp={out_resp} "
                    f"expect_resp=0x{RESP_OKAY:x} "
                    f"out_last={'na' if last is None else last}",
                )
                sb_ok = rsp_ok and self._grade(
                    "CHK-DBG-REMAP-SBERROR",
                    err == 0,
                    f"path={path} dir={d.upper()} out_resp={out_resp} sberror={err} "
                    f"expect_sberror=0 data={_h(data) if d == 'r' else 'na'}",
                )
                if ok and sb_ok:
                    passed.append(f"{path}_{d}")
            await self._inst_close(dbg_sba_bits(*passed) if len(passed) == 2 else 0)
        # The 8-byte granule next to each remapped word matches no enabled
        # outbound filter entry, so the filter blocks a read of it.
        await self._inst_open(writes=False)
        for path, _csr, _region, local, translated, _w, _pair in classes:
            blk = local ^ 8
            om, rm, sm = out.mark(), rsp.mark(), self.sb_tap.mark()
            _data, err = await self.dmi.sba_read(blk, size=8)
            await ClockCycles(clk, SETTLE)
            left = self._beats(out, om, "ar") + self._beats(out, om, "aw")
            reply = self._beats(rsp, rm, "r")
            sb = self._beats(self.sb_tap, sm, "r")
            req = [b.addr for b in self._beats(self.sb_tap, sm, "ar")]
            self._grade(
                "CHK-DBG-OUT-BLOCKED",
                not left
                and not reply
                and req == [blk]
                and len(sb) == 1
                and sb[0].resp == RESP_DECERR
                and err != 0,
                f"path={path} dir=R local=0x{blk:08x} translated=0x{translated ^ 8:014x} "
                f"pr_dbg_sb_ar=[{','.join(_h(a, 8) for a in req)}] "
                f"out_captures={len(left)} out_rsp={len(reply)} dbg_r={len(sb)} "
                f"resp={' '.join(_h(b.resp, 1) for b in sb) or '-'} "
                f"expect_resp=0x{RESP_DECERR:x} sberror={err}",
            )
        await self._inst_close(0)
        await out.stop()
        await rsp.stop()
        # Clean-up, outside the windows: regions invalid, filter entries at reset.
        for _path, csr_base, region, _l, _t, _w, pair in classes:
            await self._remap_program(csr_base, region, 0)
            for idx in pair:
                await filt.restore_reset(idx)

    async def _after_alias(self) -> None:
        self.sb_tap = SepFabricTap("PR-DBG-SB").start()
        await self._appended_targets()
        await self._pool_leg()
        await self._ext_leg()
        await self._initiator_mix_leg()
        await self._abr_leg()
        await self._nc_leg()
        await self._remap_leg()
        await self._crypto_leg()
        await self._sba_info_leg()
        await self.sb_tap.stop()
        await self.lx_tap.stop()
        await self.din_tap.stop()
        await self.dout_tap.stop()

    # ------------------------------------------------ entry S_SEPDBG, SEP_DBG access
    async def _tap_held(self) -> None:
        """CHK-TAP-HELD: with SEP core debug disabled no scan reaches Shift-IR or Shift-DR.

        The EL2 debug TAP with the DMI transport is in reset while SEP core
        debug is disabled (hw/sys/sep/doc/cpu.adoc, Reset Vector;
        doc/programmer/src/dtp-programming.adoc, SEP Reset Vector Redirect).
        A TAP in reset stays in Test-Logic-Reset, so ``jtag_tdoEn_o``, which is
        1 only in Shift-DR and Shift-IR (IEEE 1149.1, listed at
        doc/trm/src/referenced-documents.adoc:75; port_table.adoc:33), reads 0 over five
        TMS-high clocks, an IR scan of the ``dtmcs`` instruction and a 32-bit DR
        scan. The captured DR bits are logged only.
        """
        dut = cocotb.top
        tap = self.dmi.tap
        pin_monitor = OcahJtagMasterMonitor(dut, name="sep_held_tap_pins", signal_map=dict(PIN_MAP))
        await pin_monitor.start()
        t = {"samples": 0, "en_not0": 0, "dis_not1": 0, "tck_rises": 0}
        done = False

        async def _sample() -> None:
            prev = None
            while not done:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                t["samples"] += 1
                t["en_not0"] += str(dut.jtag_tdoEn_o.value) != "0"
                t["dis_not1"] += str(dut.dbg_disable_stap_sep_o.value) != "1"
                tck = str(dut.jtag_tck_i.value)
                t["tck_rises"] += prev == "0" and tck == "1"
                prev = tck

        cocotb.start_soon(_sample())
        await self.dmi.tlr()
        await tap.goto_state("RUN_TEST_IDLE")
        await tap.shift_ir(IR_DTMCS, IR_WIDTH, back_to_rti=False)
        cap = await tap.shift_dr(0, DTMCS_BITS, back_to_rti=True)
        await RisingEdge(dut.clk_i)
        done = True
        await ClockCycles(dut.clk_i, SETTLE)
        await pin_monitor.stop()
        # One 32-bit DR scan under the dtmcs instruction needs both scans at the pins.
        scans = [
            (item.instruction, item.bit_count) for item in pin_monitor.get_dr_transactions()
        ].count((IR_DTMCS, DTMCS_BITS))
        min_rises = 5 + IR_WIDTH + DTMCS_BITS
        self._grade(
            "CHK-TAP-HELD",
            t["samples"] > 0
            and t["en_not0"] == 0
            and t["dis_not1"] == 0
            and t["tck_rises"] >= min_rises
            and scans == 1,
            f"samples={t['samples']} tdoen_not0={t['en_not0']} "
            f"dbg_disable_stap_sep_o_not1={t['dis_not1']} tck_rises={t['tck_rises']} "
            f"dtmcs_scans={scans} expect tdoen_not0=0 dbg_disable_stap_sep_o_not1=0 "
            f"tck_rises>={min_rises} dtmcs_scans=1",
        )
        self.logger.info("INFO-TAP-HELD-CAPTURE dtmcs_scan=%s (not graded)", cap)

    async def _sepdbg_blocked(self) -> None:
        """CHK-DBG-SEPDBG-BLOCKED: with SEP core debug disabled no access reaches SRAM word 0.

        The debug module takes no DMI request when SEP core debug is disabled
        (hw/sys/sep/doc/cpu.adoc, Debug; hw/sys/sep/doc/lifecycle_controller.adoc,
        table DTP path feature gates, SEP CPU debug module DMI requests). The
        bench LSU master first writes a drawn word to SRAM word 0, then the leaf
        issues one debug-master write and one read of that word.

        TDO of the held TAP reads 0, which decodes as DMI status 0 with data 0.
        The access helpers then return as after a success, so their ``sberror``
        is logged only, and both drawn words differ from 0.
        """
        dut = cocotb.top
        lsu_word = self._draw_word32_except(0)
        wval = self._draw_word32_except(0, lsu_word)
        await self._lsu(SepAxiOp.WRITE, SRAM_WORD, lsu_word)
        await ClockCycles(dut.clk_i, SETTLE)
        sram_before = self._probe(4)

        pin_monitor = OcahJtagMasterMonitor(dut, name="sep_core_tap_pins", signal_map=dict(PIN_MAP))
        await pin_monitor.start()
        sb_tap = SepFabricTap("PR-DBG-SB").start()
        sb_mark = sb_tap.mark()
        self.dtm_on = True
        # Five TMS-high clocks put the state tracker of the monitor in
        # Test-Logic-Reset, whatever state the pins were in at its start.
        await self.dmi.tlr()
        # With dmactive 0 the debug module holds its system-bus registers in
        # reset, so the accesses miss SRAM word 0 even in a design with no gate.
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        werr = await self.dmi.sba_write(SRAM_WORD, wval, size=4)
        sbaddr = await self.dmi.dmi_read(DM_SBADDRESS0)
        await ClockCycles(dut.clk_i, SETTLE)
        sram_wr = self._probe(4)
        rdata, rerr = await self.dmi.sba_read(SRAM_WORD, size=4)
        await ClockCycles(dut.clk_i, SETTLE)
        sram_end = self._probe(4)
        self.dtm_on = False
        sb_beats = sb_tap.count(sb_mark)
        await sb_tap.stop()
        await pin_monitor.stop()

        scans = [
            self.dmi.request_fields(item.tdi_value)
            for item in pin_monitor.get_dr_transactions()
            if item.instruction == IR_DMI and item.bit_count == self.dmi.dmi_bits
        ]
        sbcs = (2 << SBCS_SBACCESS_LSB) | SBCS_SBBUSYERROR | SBCS_SBERROR_MASK
        n_sbcs_wr = scans.count((DM_SBCS, sbcs, DMI_OP_WRITE))
        n_sbcs_rd = scans.count((DM_SBCS, sbcs | SBCS_SBREADONADDR, DMI_OP_WRITE))
        n_active_wr = scans.count((DM_DMCONTROL, DMCONTROL_DMACTIVE, DMI_OP_WRITE))
        n_addr_wr = scans.count((DM_SBADDRESS0, SRAM_WORD, DMI_OP_WRITE))
        n_data_wr = scans.count((DM_SBDATA0, wval, DMI_OP_WRITE))
        n_data_rd = scans.count((DM_SBDATA0, 0, DMI_OP_READ))
        # The monitor reads the bench pins, which drive the TAP only while
        # jtag_bench_own_i is 1.
        bench_own = self.rd_known(dut.jtag_bench_own_i)
        core_en = self.rd_known(dut.dmi_core_enable_i)
        # The write and the read each program sbaddress0.
        self._ctrl(
            "DBG-SEPDBG-STIM",
            n_active_wr == 1
            and n_sbcs_wr == 1
            and n_sbcs_rd == 1
            and n_addr_wr == 2
            and n_data_wr == 1
            and n_data_rd == 1
            and bench_own == 1
            and core_en == 1
            and self.dmi_idle_clk > 0
            and sram_before == lsu_word,
            f"dmi_scans={len(scans)} dmactive_wr={n_active_wr} sbcs_setup_wr={n_sbcs_wr} "
            f"sbcs_setup_rd={n_sbcs_rd} sbaddress0_wr={n_addr_wr} "
            f"sbdata0_wr={n_data_wr} sbdata0_rd={n_data_rd} bench_own={bench_own} "
            f"core_en={core_en} "
            f"dtm_samples={self.dmi_idle_clk} "
            f"lsu_word=0x{lsu_word:08x} sram_before=0x{sram_before:08x}",
        )
        self._grade(
            "CHK-DBG-SEPDBG-BLOCKED",
            sram_wr == lsu_word
            and sram_end == lsu_word
            and sbaddr != SRAM_WORD
            and rdata not in (lsu_word, wval)
            and len(self.dtm) == 0
            and sb_beats == 0,
            f"seed={self.random_seed()} image=closed "
            f"stap_sep_dis={self.rd_known(dut.dbg_disable_stap_sep_o)} "
            f"core_en={core_en} "
            f"target=SRAM_WORD addr=0x{SRAM_WORD:08x} wval=0x{wval:08x} "
            f"lsu_word=0x{lsu_word:08x} sram_after_wr=0x{sram_wr:08x} "
            f"sram_end=0x{sram_end:08x} sbaddress0=0x{sbaddr:08x} rdata=0x{rdata:08x} "
            f"dtm_requests={len(self.dtm)} dbg_sb_beats={sb_beats} "
            f"sberror_wr=0x{werr:x} sberror_rd=0x{rerr:x} (sberror not graded)",
        )

    async def _sepdbg_gate(self) -> None:
        """One debug-master write and read of SRAM word 0 with the sensed SEP_DBG image.

        The sense of the image is a control. In the open image the debug module
        takes DMI requests, so CHK-DBG-SEPDBG-SBA grades ``sberror`` 0 and the
        written value in SRAM word 0 and in the read data. In the closed image
        CHK-DBG-SEPDBG-BLOCKED grades the same two accesses as blocked. In the
        open image, between the write and the read, a debug-master sentinel
        write leaves ``sbdata0`` and SRAM word 0 at ``~wval`` and the bench LSU
        master writes ``wval`` back, so a read that does not reload ``sbdata0``
        returns the sentinel.
        """
        dut = cocotb.top
        dut.dmi_core_enable_i.value = 1
        dut.dmi_uncore_enable_i.value = 0
        await ClockCycles(dut.clk_i, 2)
        self.core_en_on = True
        fd = SepEfuseFd(self)
        sys_dis = await fd.rd64(shadow_addr("SYS_DIS"))
        sip_dis = await fd.rd64(shadow_addr("SIP_DIS"))
        feat = await fd.feat_ctrl()
        done = self.rd(dut.sep_fuse_sense_done_o)
        core_en = self.rd_known(dut.dmi_core_enable_i)
        uncore_en = self.rd_known(dut.dmi_uncore_enable_i)
        dis = sys_dis | sip_dis
        sep_dbg = (sys_dis >> SEP_DBG_BIT) & 1
        feat_sep_dbg = (feat >> SEP_DBG_BIT) & 1
        sip_dbg = (dis >> SIP_DBG_BIT) & 1
        chiplet_dbg = (dis >> CHIPLET_DBG_BIT) & 1
        self._ctrl(
            "DBG-SEPDBG-SENSE",
            done == 1
            and sep_dbg == self.gate_expect
            and sip_dbg == 0
            and chiplet_dbg == 0
            and sip_dis == 0
            and core_en == 1
            and uncore_en == 0,
            f"sys_dis_sep_debug={sep_dbg} feat_ctrl_sep_debug={feat_sep_dbg} "
            f"sip_debug={sip_dbg} chiplet_dbg={chiplet_dbg} sip_dis=0x{sip_dis:016x} "
            f"core_en={core_en} uncore_en={uncore_en} sense_done={done} "
            f"expect={self.gate_expect}",
        )
        if self.tap_held:
            await self._sepdbg_blocked()
            self._grade_core_en_gate()
            return
        before = self._probe(4)
        wval = self._draw_word32_except(before)

        # A DmiError leaves the done flag of its access at 0 and its record at X.
        errors = []
        wr_done = rd_done = 0
        werr = rerr = rdata = sbcs = None
        sbaddr_wr = None
        sram_wr = None
        sentinel = serr = sram_sent = sram_rd = None
        try:
            werr = await self.dmi.sba_write(SRAM_WORD, wval, size=4)
            wr_done = 1
            sram_wr = self._probe(4)
            sbaddr_wr = await self.dmi.dmi_read(DM_SBADDRESS0)
            # The read must reload sbdata0: the sentinel write leaves it at
            # ~wval, and the bench LSU master then puts wval back in SRAM word 0.
            sentinel, serr = await self._sbdata_sentinel(wval, WORD32)
            sram_sent = self._probe(4)
            await self._lsu(SepAxiOp.WRITE, SRAM_WORD, wval)
            await ClockCycles(dut.clk_i, SETTLE)
            sram_rd = self._probe(4)
        except DmiError as exc:
            errors.append(f"wr:{exc}")
        try:
            rdata, rerr = await self.dmi.sba_read(SRAM_WORD, size=4)
            rd_done = 1
        except DmiError as exc:
            errors.append(f"rd:{exc}")
        sram_end = self._probe(4)
        sbaddr = None
        try:
            sbcs = await self.dmi.dmi_read(DM_SBCS)
            sbaddr = await self.dmi.dmi_read(DM_SBADDRESS0)
        except DmiError as exc:
            errors.append(f"sbcs:{exc}")
        # sbaddress0 resets to 0, so reading back the target after the write
        # shows that the write reached the debug module. The read leaves
        # sbaddress0 unchanged; its sbcs set-up, the only one that sets
        # sbreadonaddr, shows that the read reached the debug module.
        self._ctrl(
            "DBG-SEPDBG-SBA",
            rd_done == 1
            and wr_done == 1
            and sbcs is not None
            and not sbcs & SBCS_SBBUSY
            and sbcs & SBCS_SBREADONADDR
            and sbaddr_wr == SRAM_WORD
            and sbaddr == SRAM_WORD,
            f"rd_done={rd_done} wr_done={wr_done} sbcs={_h(sbcs, 8)} "
            f"sbaddress0_wr={_h(sbaddr_wr, 8)} sbaddress0={_h(sbaddr, 8)}"
            + "".join(f" dmi_error={e!r}" for e in errors),
        )
        self._grade(
            "CHK-DBG-SEPDBG-SBA",
            werr == 0
            and sram_wr == wval
            and serr == 0
            and sram_sent == sentinel
            and sram_rd == wval
            and rerr == 0
            and rdata == wval
            and sram_end == wval,
            f"seed={self.random_seed()} image=open sys_dis_sep_debug={sep_dbg} "
            f"stap_sep_dis={self.rd_known(dut.dbg_disable_stap_sep_o)} "
            f"feat_ctrl=0x{feat:016x} feat_ctrl_sep_debug={feat_sep_dbg} "
            f"target=SRAM_WORD addr=0x{SRAM_WORD:08x} wval=0x{wval:08x} "
            f"sram_before=0x{before:08x} sberror_wr={_h(werr, 1)} "
            f"sram_after_wr={_h(sram_wr, 8)} sentinel={_h(sentinel, 8)} "
            f"sberror_sentinel={_h(serr, 1)} sram_after_sentinel={_h(sram_sent, 8)} "
            f"sram_before_rd={_h(sram_rd, 8)} sberror_rd={_h(rerr, 1)} "
            f"rdata={_h(rdata, 8)} sram_end={_h(sram_end, 8)}",
        )
        await self._dm_hold_leg(fd, sys_dis)
        self._grade_core_en_gate()

    async def _wait_dbg_level(self, level: int) -> None:
        """Wait, bounded, for ``dbg_disable_stap_sep_o`` to read ``level``."""
        dut = cocotb.top
        for _ in range(DBG_LEVEL_BOUND):
            await RisingEdge(dut.clk_i)
            if self.rd_known(dut.dbg_disable_stap_sep_o) == level:
                return
        self.logger.error(
            "dbg_disable_stap_sep_o did not read %d within %d clk_i cycles", level, DBG_LEVEL_BOUND
        )

    async def _dm_hold_leg(self, fd: SepEfuseFd, sys_dis: int) -> None:
        """CHK-DM-HOLD-RESET: a close and reopen of SEP core debug resets the debug module.

        A set of the ``SYS_DIS.sep_debug`` shadow bit closes SEP core debug and
        ``DEMOTE_1.demote`` opens it again (TEST_DEV: the demotion forces DBG_1
        open over the disable vectors). The close waits for an idle system bus,
        because it can corrupt or hang an access in progress
        (hw/sys/sep/doc/cpu.adoc:332-335).
        """
        dut = cocotb.top
        errors = []
        set_word = sbcs = None
        try:
            await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
            set_word = await self.dmi.dmi_read(DM_DMCONTROL)
            sbcs = await self.dmi.dmi_read(DM_SBCS)
        except DmiError as exc:
            errors.append(f"set:{exc}")
        armed = (
            set_word is not None
            and bool(set_word & DMCONTROL_DMACTIVE)
            and sbcs is not None
            and not sbcs & SBCS_SBBUSY
        )
        self._ctrl(
            "DM-HOLD-SET",
            armed,
            f"dmcontrol_set={_h(set_word, 8)} sbcs={_h(sbcs, 8)} expect dmactive=1 sbbusy=0"
            + "".join(f" dmi_error={e!r}" for e in errors),
        )
        if not armed:
            return

        await ClockCycles(dut.clk_i, SETTLE)
        mark = len(self.dtm)
        await fd.wr64(shadow_addr("SYS_DIS"), sys_dis | (1 << SEP_DBG_BIT))
        await self._wait_dbg_level(1)
        await ClockCycles(dut.clk_i, SETTLE)
        await self.start_seq(SepLccDemoteSeq(group=1))
        await self._wait_dbg_level(0)

        # The TAP leaves its hold on the second TCK rise after the open; the five
        # TMS-high clocks also bring the state tracker of the driver to the TAP state.
        after = ctl = None
        reopened: list[_DtmReq] = []
        try:
            await self.dmi.tlr()
            after = await self.dmi.dmi_read(DM_DMCONTROL)
            await ClockCycles(dut.clk_i, SETTLE)
            reopened = self.dtm[mark:]
            await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
            ctl = await self.dmi.dmi_read(DM_DMCONTROL)
        except DmiError as exc:
            errors.append(f"reopen:{exc}")
        n_rd = [(r.wr, r.addr, r.core_en) for r in reopened].count((0, DM_DMCONTROL, 1))
        n_other = len(reopened) - n_rd
        # A TAP that stays held returns 0 for every read: the one read request at the
        # DTM and the control read of 1 show that the 0 comes from the debug module.
        self._grade(
            "CHK-DM-HOLD-RESET",
            self.dbg_levels == ["0", "1", "0"]
            and self.rst_not1 == 0
            and after is not None
            and not after & DMCONTROL_DMACTIVE
            and n_rd == 1
            and n_other == 0
            and ctl is not None
            and bool(ctl & DMCONTROL_DMACTIVE),
            f"seed={self.random_seed()} dbg_disable_stap_sep_o={','.join(self.dbg_levels)} "
            f"dmcontrol_set={_h(set_word, 8)} dmcontrol_reopen={_h(after, 8)} "
            f"dmcontrol_control={_h(ctl, 8)} dtm_rd_0x10={n_rd} dtm_other={n_other} "
            f"resets_not1={self.rst_not1} expect levels=0,1,0 dmactive set=1 reopen=0 control=1 "
            f"dtm_rd_0x10=1 dtm_other=0 resets_not1=0"
            + "".join(f" dmi_error={e!r}" for e in errors),
        )

    def _grade_core_en_gate(self) -> None:
        """CHK-DMI-CORE-EN-GATE: the DMI core enable of the CPU is 0 while SEP core debug is off.

        Each sampled row is (``dmi_core_enable_i``, ``dbg_disable_stap_sep_o``,
        ``dmi_core_en_probe_o``); an X or Z in any of them is a row of its own and
        fails. The open entry has both levels, the closed entry only 1.
        """
        self.core_en_on = False
        gated, enabled = ("1", "1", "0"), ("1", "0", "1")
        want = {gated} if self.tap_held else {gated, enabled}
        rows = self.core_en_rows
        bad = {"/".join(k): n for k, n in sorted(rows.items()) if k not in (gated, enabled)}
        self._grade(
            "CHK-DMI-CORE-EN-GATE",
            set(rows) == want,
            f"seed={self.random_seed()} image={'closed' if self.tap_held else 'open'} "
            f"samples={sum(rows.values())} disabled_en0={rows[gated]} permitted_en1={rows[enabled]} "
            f"bad_pin/stap_sep/core_en={bad} expect core_en=0 while stap_sep=1"
            + ("" if self.tap_held else ", core_en=1 while stap_sep=0"),
        )

    # ---------------------------------------------------------------- entry C
    async def _uncore_never(self) -> None:
        """Step 9: accesses at 0x50 and 0x7F and a dmcontrol read, core enable high, then low.

        The owner window opens here and stays open through the step 10 control
        and the grade of CHK-DMI-UNCORE.
        """
        dut = cocotb.top
        await self._inst_open(axprot=False)
        self.uncore_mark = len(self.dtm)
        for core_en in (1, 0):
            dut.dmi_core_enable_i.value = core_en
            await ClockCycles(dut.clk_i, 2)
            low = await self.dmi.dmi_read(DM_DMCONTROL)
            self.logger.info("INFO-UNCORE-LOW: core_en=%d dmcontrol=0x%08x", core_en, low)
            for addr in UNCORE_ADDRS:
                rd = await self.dmi.dmi_read(addr)
                await self.dmi.dmi_write(addr, self.rng.getrandbits(32))
                self.logger.info(
                    "INFO-UNCORE-RD: core_en=%d addr=0x%02x rdata=0x%08x", core_en, addr, rd
                )
        dut.dmi_core_enable_i.value = 1
        await ClockCycles(dut.clk_i, SETTLE)
        self.uncore_never = False

    async def _uncore_control(self) -> dict[str, int]:
        """Step 10: the read and the write at 0x50 with dmi_uncore_enable_i at 1."""
        dut = cocotb.top
        dut.dmi_uncore_enable_i.value = 1
        await ClockCycles(dut.clk_i, 2)
        res = {}
        self.uncore_ctl = {"en": 0, "wr": 0}
        rd = await self.dmi.dmi_read(UNCORE_ADDRS[0])
        await ClockCycles(dut.clk_i, SETTLE)
        res["rd_en"], res["rd_wr"] = self.uncore_ctl["en"], self.uncore_ctl["wr"]
        self.uncore_ctl = {"en": 0, "wr": 0}
        await self.dmi.dmi_write(UNCORE_ADDRS[0], self.rng.getrandbits(32))
        await ClockCycles(dut.clk_i, SETTLE)
        res["wr_en"], res["wr_wr"] = self.uncore_ctl["en"], self.uncore_ctl["wr"]
        self.uncore_ctl = None
        dut.dmi_uncore_enable_i.value = 0
        await ClockCycles(dut.clk_i, 2)
        self.logger.info(
            "INFO-UNCORE-CTL-RD: class=bench_value rdata=0x%08x bench_rdata=0x00000000", rd
        )
        return res

    def _grade_uncore(self, ctl: dict[str, int]) -> bool:
        never = [r for r in self.dtm if r.never]
        upper = [(r.core_en, r.addr, r.wr) for r in never if r.addr >= UNCORE_FIRST]
        never_uncore_en = sum(r.uncore_en for r in never)
        low = sorted(
            {
                r.core_en
                for r in self.dtm[self.uncore_mark :]
                if r.never and r.wr == 0 and r.addr == DM_DMCONTROL
            }
        )
        reach = low == [0, 1]
        want = sorted((c, a, w) for c in (0, 1) for a in UNCORE_ADDRS for w in (0, 1))
        ok = (
            self.never_en == 0
            and self.never_wr == 0
            and self.never_cycles > 0
            and sorted(upper) == want
            and never_uncore_en == 0
            and ctl["rd_en"] >= 1
            and ctl["wr_en"] >= 1
            and ctl["wr_wr"] >= 1
            and reach
        )
        return self._grade(
            "CHK-DMI-UNCORE",
            ok,
            f"en_o_cycles={self.never_en} wr_en_o_cycles={self.never_wr} "
            f"dtm_reqs={len(never)} dtm_at_or_above_0x50={len(upper)} "
            f"dtm_upper_core0={sum(1 for u in upper if u[0] == 0)} "
            f"dtm_upper_core1={sum(1 for u in upper if u[0] == 1)} "
            f"dtm_upper_cells_ok={int(sorted(upper) == want)} "
            f"dtm_uncore_enable_high={never_uncore_en} "
            f"control_en_o_rise={ctl['rd_en'] + ctl['wr_en']} "
            f"control_wr_en_o_rise={ctl['wr_wr']} window_cycles={self.never_cycles} "
            f"control_read_en_o_rise={ctl['rd_en']} control_read_wr_en_o_rise={ctl['rd_wr']} "
            f"control_write_en_o_rise={ctl['wr_en']} "
            f"dmcontrol_rd_core_en={low}" + ("" if reach else " reason=reach"),
        )

    async def _dbg_reset(self) -> dict[str, int]:
        """Step 11: dbg_rstb_i pulse with dmactive set.

        The owner window opens here and stays open through step 12 and the
        grade of CHK-DBG-RST.
        """
        dut = cocotb.top
        before = await self.dmi.dmi_read(DM_DMCONTROL)
        await self._inst_open(axprot=False)
        self.dbg_window = self.core_rst_on = True
        dut.dbg_rstb_i.value = 0
        await ClockCycles(dut.clk_i, PULSE_CLKS)
        dut.dbg_rstb_i.value = 1
        at_release = self.retired
        await self._wait_retire(at_release, "after dbg_rstb_i")
        mark = len(self.dtm)
        after = await self.dmi.dmi_read(DM_DMCONTROL)
        self.dbg_window = self.core_rst_on = False
        await ClockCycles(dut.clk_i, SETTLE)
        reqs = [(r.wr, r.addr, r.core_en) for r in self.dtm[mark:]]
        n_rd = reqs.count((0, DM_DMCONTROL, 1))
        # A held TAP also reads 0: the one read request at the DTM and the control
        # read of 1 show that the 0 comes from the debug module.
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        control = await self.dmi.dmi_read(DM_DMCONTROL)
        return {
            "before": before & DMCONTROL_DMACTIVE,
            "after": after & DMCONTROL_DMACTIVE,
            "dtm_rd": n_rd,
            "dtm_other": len(reqs) - n_rd,
            "control": control & DMCONTROL_DMACTIVE,
            "pc_advance": self.retired - at_release,
            "cpu_low": self.dbg_cpu_low,
            "sep_low": self.dbg_sep_low,
            "core_low": self.core_rst_low,
            "samples": self.dbg_samples,
        }

    async def _wdt_control(self) -> tuple[int, int]:
        """Step 12: wdt_rst_ni_i pulse; the sep_cpu_reset_n tap falls and rises.

        Returns whether it did, and the clocks with the core reset low.
        """
        dut = cocotb.top
        falls0, rises0 = self.cpu_falls, self.cpu_rises
        self.core_rst_low = 0
        self.core_rst_on = True
        await RisingEdge(dut.clk_i)
        dut.wdt_rst_ni_i.value = 0
        await ClockCycles(dut.clk_i, PULSE_CLKS)
        dut.wdt_rst_ni_i.value = 1
        for _ in range(TAP_BOUND):
            if self.cpu_falls > falls0 and self.cpu_rises > rises0:
                return 1, self.core_rst_low
            await RisingEdge(dut.clk_i)
        self.logger.info(
            "INFO-WDT-CONTROL: sep_cpu_reset_n tap falls=%d rises=%d within %d clk_i cycles",
            self.cpu_falls - falls0,
            self.cpu_rises - rises0,
            TAP_BOUND,
        )
        return 0, self.core_rst_low

    async def _poll_dmstatus(self, bit: int) -> int:
        """Read ``dmstatus`` until every bit of ``bit`` is 1, at most DMSTATUS_POLLS reads.

        Returns the last value read.
        """
        st = 0
        for _ in range(DMSTATUS_POLLS):
            st = await self.dmi.dmi_read(DM_DMSTATUS)
            if (st & bit) == bit:
                break
        return st

    async def _halt_wdt(self) -> None:
        """Debug-halt leg (entry C, after step 10): the watchdog counts while the core is halted.

        CHK-WDT-HALT-COUNT. "SEP ties ``wdt_debug_sleep_mode_i`` low, so the timer
        keeps counting while the CPU is halted in debug and
        ``WDOG_CTRL.pause_in_sleep`` has no effect." (``hw/sys/sep/doc/watchdog.adoc:23``;
        also ``doc/programmer/src/sep-programming.adoc:675-677``). "Once the timer
        is enabled, it increments on every tick of the AON clock."
        (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:52``). The
        debug master writes both thresholds to WDOG_FAR and ``WDOG_CTRL`` to
        enable and ``pause_in_sleep`` = 1; a ``dmcontrol.haltreq`` halts the core.
        The count tap ``wdt_wdog_count_o`` is sampled at a ``clk_wdt_i`` falling
        edge, then again at the falling edge after HALT_TICKS rising edges counted
        at the pin; the count advance equals those edges, with no allowance: the
        count flop takes one step per rising edge and both samples fall between
        rising edges. Controls: CTRL-WDT-HALT-CTRL (both thresholds and
        ``WDOG_CTRL`` read back the written fields over a ``sbdata0`` sentinel that differs on those fields,
        every ``sberror`` 0); CTRL-WDT-HALT (``dmstatus.allhalted``
        reads 1 before the first and after the second sample, and the trace port
        shows no retirement between them); CTRL-WDT-HALT-RESUME (after a
        ``resumereq``, ``dmstatus.allresumeack`` reads 1 and a retirement follows).
        """
        dut = cocotb.top
        want = WDOG_EN | WDOG_PAUSE
        werr = [
            await self.dmi.sba_write(WDT_BARK, WDOG_FAR),
            await self.dmi.sba_write(WDT_BITE, WDOG_FAR),
            await self.dmi.sba_write(WDT_CTRL, want),
        ]
        serr = []
        rerr = []
        got = []
        for addr, exp, mask in (
            (WDT_BARK, WDOG_FAR, WORD32),
            (WDT_BITE, WDOG_FAR, WORD32),
            (WDT_CTRL, want, WDOG_CTRL_FIELDS),
        ):
            _, e = await self._sbdata_sentinel(exp, mask)
            serr.append(e)
            val, e = await self.dmi.sba_read(addr)
            rerr.append(e)
            got.append(val & mask)
        bark, bite, ctrl = got
        ctrl_ok = got == [WDOG_FAR, WDOG_FAR, want] and not any(werr + serr + rerr)
        self._ctrl(
            "WDT-HALT-CTRL",
            ctrl_ok,
            f"wdog_ctrl=0x{ctrl:x} expect=0x{want:x} bark_thold=0x{bark:x} "
            f"bite_thold=0x{bite:x} expect_thold=0x{WDOG_FAR:x} sberror_sentinel={serr} "
            f"sberror_wr={werr} sberror_rd={rerr}",
        )
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE | DMCONTROL_HALTREQ)
        st0 = await self._poll_dmstatus(DMSTATUS_ALLHALTED)
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        ret0 = self.retired
        await FallingEdge(dut.clk_wdt_i)
        c0 = self.rd(dut.wdt_wdog_count_o)
        edges = 0
        for _ in range(HALT_TICKS):
            await RisingEdge(dut.clk_wdt_i)
            edges += 1
        await FallingEdge(dut.clk_wdt_i)
        c1 = self.rd(dut.wdt_wdog_count_o)
        ret1 = self.retired
        st1 = await self.dmi.dmi_read(DM_DMSTATUS)
        halt_ok = bool(st0 & DMSTATUS_ALLHALTED and st1 & DMSTATUS_ALLHALTED) and ret1 == ret0
        self._ctrl(
            "WDT-HALT",
            halt_ok,
            f"dmstatus_before=0x{st0:08x} dmstatus_after=0x{st1:08x} retired_between={ret1 - ret0}",
        )
        dcount = (c1 - c0) & COUNT_MASK
        self._grade(
            "CHK-WDT-HALT-COUNT",
            ctrl_ok and halt_ok and dcount == edges,
            f"seed={self.random_seed()} wdog_ctrl=0x{ctrl:x} count0=0x{c0:x} count1=0x{c1:x} "
            f"dcount={dcount} clk_wdt_edges={edges} allow=0 halted={int(halt_ok)}",
        )
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE | DMCONTROL_RESUMEREQ)
        st2 = await self._poll_dmstatus(DMSTATUS_ALLRESUMEACK)
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        ret2 = await self._wait_retire(self.retired, "after resumereq")
        self._ctrl(
            "WDT-HALT-RESUME",
            bool(st2 & DMSTATUS_ALLRESUMEACK),
            f"dmstatus=0x{st2:08x} retired={ret2}",
        )

    async def _brkpt_sampler(self, obs: dict) -> None:
        """Per clk_i while ``obs['on']``: high clocks, rises and falls of BRKPT_BIT."""
        dut = cocotb.top
        prev = None
        while obs["on"]:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            v = int(self.rd(dut.ext_debug_bus_o, 1 << BRKPT_BIT, allow_unknown=True) != 0)
            obs["high"] += v
            obs["rises"] += prev == 0 and v == 1
            obs["falls"] += prev == 1 and v == 0
            prev = v

    async def _trigger_leg(self) -> None:
        """Trigger leg (entry C, after the debug-halt leg): an execute trigger halts the core.

        CHK-DBG-TRIG. With the core halted by ``haltreq`` (``dcsr.cause`` 3), the
        leaf writes by Access Register commands ``tselect`` = 0, ``tdata2`` = the
        address of the second instruction of the spin loop (ROM base + 4),
        ``tdata1`` = an ``mcontrol`` execute
        trigger in M mode with ``dmode`` 1 and ``action`` 1, and ``dpc`` = the
        ROM base, then sends
        ``resumereq``. The core resumes at the ROM base and the trigger enters
        Debug Mode at the second instruction: ``dmstatus.allresumeack`` and
        ``allhalted`` read
        1, ``dcsr.cause`` reads 2 (trigger), ``dpc`` moved from the ROM base to
        the trigger address
        (VeeR EL2 PRM ``debugging.md`` at bff44253, the Match Control Register,
        ``dcsr`` and ``dpc`` tables) and
        ``tdata1.hit`` reads 1 (the same PRM, Match Control Register: the core
        sets ``hit`` when the trigger matches), and every
        command ends with ``cmderr`` 0. Controls: CTRL-DBG-TRIG-PROG
        (``allhalted`` and ``dcsr.cause`` 3 before the resume, ``tdata1`` and
        ``tdata2`` read back the trigger with ``hit`` 0, ``tselect`` reads 0 and
        ``dpc`` the ROM base) and CTRL-DBG-TRIG-RESUME (``tdata1``
        written 0 reads execute, store and load 0; after ``resumereq``
        ``allresumeack`` reads 1 and a retirement follows). INFO-DBG-BRKPT logs the
        high clocks, rises and falls of ``ext_debug_bus_o[258]``; no SEP
        document states that lane, so it is not graded.
        """
        dmi = self.dmi
        trig_addr = ROM_BASE + 4
        await self._inst_open(axprot=False)
        brk = {"on": True, "high": 0, "rises": 0, "falls": 0}
        cocotb.start_soon(self._brkpt_sampler(brk))
        await dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE | DMCONTROL_HALTREQ)
        st0 = await self._poll_dmstatus(DMSTATUS_ALLHALTED)
        await dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        dcsr0, e_dcsr0 = await dmi.reg_access(CSR_DCSR)
        errs = [e_dcsr0]
        for regno, val in (
            (CSR_TSELECT, 0),
            (CSR_TDATA2, trig_addr),
            (CSR_TDATA1, MCONTROL_EXEC),
            (CSR_DPC, ROM_BASE),
        ):
            errs.append((await dmi.reg_access(regno, val))[1])
        tdata1, e_t1 = await dmi.reg_access(CSR_TDATA1)
        tdata2, e_t2 = await dmi.reg_access(CSR_TDATA2)
        # data0 holds the non-zero tdata2 here, so a tselect of 0 is a new value.
        tselect, e_ts = await dmi.reg_access(CSR_TSELECT)
        dpc0, e_dpc0 = await dmi.reg_access(CSR_DPC)
        errs += [e_t1, e_t2, e_ts, e_dpc0]
        cause0 = (dcsr0 >> DCSR_CAUSE_LSB) & 7
        self._ctrl(
            "DBG-TRIG-PROG",
            bool(st0 & DMSTATUS_ALLHALTED)
            and cause0 == CAUSE_HALTREQ
            and (tdata1 & MCONTROL_EXEC) == MCONTROL_EXEC
            and not tdata1 & MCONTROL_HIT
            and tdata2 == trig_addr
            and tselect == 0
            and dpc0 == ROM_BASE
            and not any(errs),
            f"dmstatus=0x{st0:08x} dcsr_cause={cause0} tselect=0x{tselect:x} "
            f"tdata1=0x{tdata1:08x} tdata2=0x{tdata2:08x} dpc=0x{dpc0:08x} cmderr={errs}",
        )
        ret0 = self.retired
        await dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE | DMCONTROL_RESUMEREQ)
        st1 = await self._poll_dmstatus(DMSTATUS_ALLRESUMEACK | DMSTATUS_ALLHALTED)
        await dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        halted = (st1 & DMSTATUS_ALLHALTED) and (st1 & DMSTATUS_ALLRESUMEACK)
        dcsr1 = dpc = t1_hit = None
        if halted:
            dcsr1, e_dcsr1 = await dmi.reg_access(CSR_DCSR)
            dpc, e_dpc = await dmi.reg_access(CSR_DPC)
            t1_hit, e_hit = await dmi.reg_access(CSR_TDATA1)
            errs += [e_dcsr1, e_dpc, e_hit]
        cause1 = None if dcsr1 is None else (dcsr1 >> DCSR_CAUSE_LSB) & 7
        hit = None if t1_hit is None else int(bool(t1_hit & MCONTROL_HIT))
        self._grade(
            "CHK-DBG-TRIG",
            bool(halted)
            and cause1 == CAUSE_TRIGGER
            and dpc == trig_addr
            and hit == 1
            and not any(errs),
            f"dmstatus=0x{st1:08x} dcsr_cause={_h(cause1, 1)} exp_cause={CAUSE_TRIGGER} "
            f"dpc_before=0x{dpc0:08x} dpc={_h(dpc, 8)} exp_dpc=0x{trig_addr:08x} "
            f"tdata1={_h(t1_hit, 8)} hit={hit} "
            f"exp_hit=1 hit_before={int(bool(tdata1 & MCONTROL_HIT))} cause_before={cause0} "
            f"retired_between={self.retired - ret0} cmderr={errs}",
        )
        if halted:
            _, e_clr = await dmi.reg_access(CSR_TDATA1, 0)
            t1_end, e_rb = await dmi.reg_access(CSR_TDATA1)
            await dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE | DMCONTROL_RESUMEREQ)
            st2 = await self._poll_dmstatus(DMSTATUS_ALLRESUMEACK)
            await dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
            ret2 = await self._wait_retire(self.retired, "after the trigger resumereq")
            self._ctrl(
                "DBG-TRIG-RESUME",
                not t1_end & MCONTROL_EXEC_LOAD_STORE
                and not e_clr
                and not e_rb
                and bool(st2 & DMSTATUS_ALLRESUMEACK),
                f"tdata1=0x{t1_end:08x} dmstatus=0x{st2:08x} retired={ret2}",
            )
        await ClockCycles(cocotb.top.clk_i, SETTLE)
        brk["on"] = False
        self.logger.info(
            "INFO-DBG-BRKPT: ext_debug_bus_o[%d] high_clk=%d rises=%d falls=%d over the "
            "trigger leg; not graded, no SEP document states the lane",
            BRKPT_BIT,
            brk["high"],
            brk["rises"],
            brk["falls"],
        )
        await self._inst_close(0)

    # ---------------------------------------------------------------- scenario
    async def run_scenario(self) -> None:
        dut = cocotb.top
        if not self.full_cpu_build():
            msg = "CTRL-MISSING FULL-CPU: the build has the CPU stub, which has no EL2 debug module"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.clk = 0
        self._stop = False
        self.released = False
        self.cold_sep_low = 0
        self.retired = 0
        self.dbg_window = False
        self.dbg_samples = self.dbg_cpu_low = self.dbg_sep_low = 0
        self.cpu_falls = self.cpu_rises = 0
        self.core_rst_on = False
        self.core_rst_low = 0
        self.uncore_armed = False
        self.uncore_never = False
        self.dtm_on = False
        self.dtm: list[_DtmReq] = []
        self.dmi_act_high = self.dmi_act_rises = 0
        self.dmi_idle_clk = self.dmi_idle_low = 0
        self.prev_act = None
        self.core_en_on = False
        self.core_en_rows: Counter[tuple[str, str, str]] = Counter()
        self.dbg_levels: list[str] = []
        self.rst_not1 = 0
        self.uncore_ctl = None
        self.never_cycles = self.never_en = self.never_wr = 0
        self.prev_en = self.prev_wr = 0
        self.failures: list[str] = []
        self.n_checks = 0
        self.axp_tap = None
        self.axp_reads = True
        self.axp_writes = True
        if self.entry_c:
            self.required_evidence = (
                "CHK-DTMCS",
                "CHK-DMI-GATE",
                "CHK-DMI-ACTIVE",
                "CHK-DMI-ACTIVE-IDLE",
                "CHK-DMI-UNCORE",
                "CHK-WDT-HALT-COUNT",
                "CHK-DBG-TRIG",
                "CHK-DBG-RST",
            )
            entry = "C"
        elif self.gate_obs:
            expect = cocotb.plusargs.get("sep_dbg_gate_expect")
            if expect not in ("0", "1"):
                raise AssertionError(
                    f"+sep_dbg_gate_obs needs +sep_dbg_gate_expect=0 or 1, got {expect!r}"
                )
            self.gate_expect = int(expect)
            self.tap_held = self.gate_expect == 1
            self.required_evidence = (
                (
                    "CHK-TAP-HELD",
                    "CHK-SENSE-BACKDOOR",
                    "CHK-DBG-SEPDBG-BLOCKED",
                    "CHK-DMI-CORE-EN-GATE",
                )
                if self.tap_held
                else (
                    "CHK-DTMCS",
                    "CHK-DMI-GATE",
                    "CHK-DMI-ACTIVE",
                    "CHK-DMI-ACTIVE-IDLE",
                    "CHK-SENSE-BACKDOOR",
                    "CHK-DBG-SEPDBG-SBA",
                    "CHK-DM-HOLD-RESET",
                    "CHK-DMI-CORE-EN-GATE",
                )
            )
            entry = "S_SEPDBG"
        else:
            entry = "S"
            self.required_evidence = (
                "CHK-DTMCS",
                "CHK-DMI-GATE",
                "CHK-DMI-ACTIVE",
                "CHK-DMI-ACTIVE-IDLE",
                "CHK-DBG-SBA",
                "CHK-DBG-SB-NARROW",
                "CHK-DBG-SB-SIZE",
                "CHK-DBG-ALIAS-MOVE",
                "CHK-DBG-ALIAS-OLD",
                "CHK-DBG-ALIAS-BELOW",
                "CHK-ALIAS-OUTSIDE",
                "CHK-DBG-POOL-RD",
                "CHK-DBG-POOL-WR",
                "CHK-DBG-EXT",
                "CHK-DBGID-SHIM",
                "CHK-DBGID-EXT",
                "CHK-DBGID-EXT-RD",
                "CHK-DBGID-EFUSE-RD",
                "CHK-DBGID-POOL-WR",
                "CHK-DBGID-POOL-RD",
                "CHK-DBG-ABR-WR",
                "CHK-DBG-ABR-RD",
                "CHK-DBG-NC",
                "CHK-DBG-REMAP",
                "CHK-DBG-REMAP-SBERROR",
                "CHK-DBG-OUT-BLOCKED",
                "CHK-DBG-SBA-ISO",
                "CHK-DBG-SBA-REG",
                "CHK-DBG-SBA-CRYPTO",
                "CHK-DBG-AXPROT",
            )
        self.logger.info(
            "INFO-BUILD: entry=%s full_cpu=1 required_evidence=%s",
            entry,
            ",".join(self.required_evidence),
        )
        self._draw()

        await self._bring_up()
        await self._tap_setup()
        if self.entry_c:
            # The uncore never window covers every DMI access from step 1.
            self.uncore_armed = True
            self.uncore_never = True
            first = await self._wait_retire(0, "first retirement after the cold reset")
            self.logger.info("CTRL-RETIRE: first retirement seen (count %d)", first)
        if not self.tap_held:
            await self._gate()
        if self.entry_c:
            await self._uncore_never()
            ctl = await self._uncore_control()
            ok = self._grade_uncore(ctl)
            await self._inst_close(
                dbg_sba_bits(
                    "enable0_core",
                    "enable0_upper",
                    "enable1_core",
                    "enable1_upper",
                    "disabled_lower_never",
                    "disabled_upper_never",
                )
                if ok
                else 0
            )
            await self._halt_wdt()
            await self._trigger_leg()
            dbg = await self._dbg_reset()
            wdt_low, wdt_core_low = await self._wdt_control()
            ok = (
                dbg["before"] == 1
                and dbg["after"] == 0
                and dbg["dtm_rd"] == 1
                and dbg["dtm_other"] == 0
                and dbg["control"] == 1
                and dbg["pc_advance"] > 0
                and dbg["cpu_low"] == 0
                and dbg["sep_low"] == 0
                and dbg["core_low"] == 0
                and dbg["samples"] > 0
                and wdt_low == 1
                and wdt_core_low > 0
                and self.cold_sep_low > 0
            )
            ok = self._grade(
                "CHK-DBG-RST",
                ok,
                f"dmactive {dbg['before']}->{dbg['after']} after dbg_rstb_i; "
                f"dmactive_control={dbg['control']} dtm_rd_0x10={dbg['dtm_rd']} "
                f"dtm_other={dbg['dtm_other']} "
                f"pc_advance={dbg['pc_advance']} sep_cpu_reset_n_low={dbg['cpu_low']} "
                f"sep_reset_n_low={dbg['sep_low']} core_rst_l_low={dbg['core_low']} "
                f"control_wdt_sep_cpu_reset_n_low={wdt_low} "
                f"control_wdt_core_rst_l_low={wdt_core_low} "
                f"window_samples={dbg['samples']} control_cold_sep_reset_n_low={self.cold_sep_low}",
            )
            await self._inst_close(dbg_sba_bits("dmactive_cleared") if ok else 0)
        elif self.gate_obs:
            await self._sepdbg_gate()
        else:
            await self._sba_matrix()
            await self._sb_narrow_leg()
            await self._sb_size_leg()
            await self._alias_legs()
            await self._after_alias()
        dut.dmi_core_enable_i.value = 0
        self.dmi.release_pins()
        self._stop = True
        await ClockCycles(dut.clk_i, 2)
        close_graded_window(self.logger)
        if self.failures:
            raise AssertionError("; ".join(self.failures))
        self.result_pass(TEST, self.random_seed(), self.n_checks)
