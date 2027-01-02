# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The core runs RV32 M, C, Zba, Zbb and Zbc, traps Zbs, keeps 16 distinct pmpaddr registers, mrac grants no permission, lockstep_status_o stays 0 under every lockstep_ctrl_i value, mhpmcounter3-6 count their selected events, a PMP rule without W or X denies a user-mode store or fetch, and the core halts and resumes through mpmc, the MPC debug interface and the PMU interface.

Firmware ``cpu_isa_pmp_csr_test`` is built for RV32I. Its only M, C, Zba, Zbb,
Zbc or Zbs encodings are the explicit instruction words of the table rows, of
``bset``, of the ``c.addi`` words of the ``minstret`` block and of the mul and
div words of the performance-counter block (the crt0 start-up code before
``main`` and the completion code after it are outside the graded window). This
test draws the operands, the 16 ``pmpaddr`` values, the four ``mrac`` values and the seeded SRAM words from the
run seed, computes the expected result of every row with an instruction model
written from the ratified ISA text (``env/sep_rv_isa_golden`` for M, Zba, Zbb
and Zbc, ``_c_model`` below for the four C rows), patches operands and
expected results into the DCCM parameter block before reset release, follows
the console (``env/sep_fw_console``: graded window on ``M G`` / ``M C``) and
counts the CPU trace retirements of the ``minstret`` block. It grades:

* CHK-ISA (host) every row result equals the model value; ``bset`` traps once
  with ``mcause`` 2 at the ``bset`` word; one row of each extension, re-run
  after the trap, equals the model value (control). The image holds each row
  encoding (checked against an independent encoder before the boot).
* CHK-PMP (host) the complement write of entry i changes the readback of entry
  i and leaves the other 15 readbacks unchanged, for every i; ``mseccfg``
  reads without a trap. Readbacks are logged and never compared with the
  drawn values or with each other: the implemented width and granularity are
  not claimed.
* CHK-PMP16 (host) a further drawn word is written to ``pmpaddr16`` and
  ``pmpaddr63`` (CSR 0x3C0 and 0x3EF) and read back (before); the firmware then
  writes the complement of the before-read to ``pmpaddr0`` and ``pmpaddr15``
  and reads the probed CSR again (after). The VeeR EL2 PRM at the Bender pin
  (``physical-memory-protection.md``, table "CSR configurations for RV-32")
  gives a 16-entry core 4 ``pmpcfgX`` and 16 ``pmpaddrX`` CSRs, and the core
  has 16 entries (``hw/sys/sep/doc/cpu.adoc``). RISC-V Privileged
  Architecture 20211203, ``priv-csrs.tex``: "Attempts to access a non-existent
  CSR raise an illegal instruction exception." and, for a WARL field, "allow
  any value to be written while guaranteeing to return a legal value whenever
  read [...] the range of supported values can be determined by attempting to
  write a desired setting then reading to see if the value was retained";
  ``machine.tex`` section 3.7.1: "All PMP CSR fields are WARL and may be
  read-only zero". A CSR passes when each of its three accesses traps once with
  ``mcause`` 2 (a non-existent CSR), or when none traps and the before-read and
  the after-read are both 0 (read-only zero). CTRL-PMP16-NEIGHBOUR: the
  neighbour writes do not trap and both
  neighbours read back a value other than the before-read, so an alias of
  either neighbour changes the after-read. The check runs after every other
  check of the leaf.
* CHK-MRAC (host) for each drawn ``mrac`` value the CSR reads back the drawn
  value, the user-mode load from the PMP-denied SRAM region traps with
  ``mcause`` 5 and ``mscause`` 3, ``pmpcfg0`` and ``pmpaddr2`` read back the
  written rule, and the denied word does not reach its register; the
  allowed-region load of the same run returns the stored word (control), and a
  machine-mode read of the denied region after the load returns the word that
  the run stored there, so a lost store fails. Each
  2-bit region field of a draw is 0b00, 0b01 or 0b10, a legal value of a R/W
  WARL field, so it reads back as written (VeeR EL2 PRM at bff44253,
  ``memory-map.md``, Region Access Control Register: fields "R/W", registers
  "WARL", "'11' ... is illegal"). A field with both bits set is not drawn. A
  draw equal to the start-up value ``MRAC_BOOT`` is redrawn, so a core that
  ignores the write fails the readback.
* CHK-TRACE-INSTRET (host) the ``minstret`` delta over the straight-line block
  and the retirements that the trace monitor counts from the first ``minstret``
  read up to the second are both ``INSTRET_BLOCK_RETIRES``, the number of
  instructions in the block. The block spans fewer bytes than 4 times that
  count, so it holds compressed instructions.
* CHK-LOCKSTEP-INERT (host, VCS) while the instruction rows run inside the
  graded window, the bench drives the ``tb_top`` variable ``lockstep_ctrl_i``
  (wired to the ``sep_wrapper`` port) through all four values in a drawn
  order and holds each value for at least ``LS_MIN_RETIRED`` retired
  instructions; ``lockstep_status_o`` reads 0 on every ``clk_i`` of the run
  (``hw/sys/sep/doc/port_table.adoc``: the status reads 0 unless the core is
  built with ``RV_LOCKSTEP_ENABLE``; ``hw/sys/sep/doc/cpu.adoc``: lockstep is
  disabled in the checked-in configuration). The line logs the retired count
  of each held value, the retirements with each control bit (bit 0, bit 1) at
  1 and the rises of each bit at the variable, so a walk that did not
  change the variable or retired too few instructions fails. No cited
  specification states which bit holds which control, so the check names the
  bits by position and the layout is logged (``INFO-LOCKSTEP-LAYOUT``). Not graded; no open
  specification question. Verilator does not take a cocotb
  write of that variable: the leg is skipped there with an ``INFO-LOCKSTEP-SKIP``
  line and the check is required evidence on VCS only.

* CHK-PERF (host) two passes over a fixed block of 5 ``mul``, 3 ``div``, 7
  ``lw`` and 6 ``sw`` between two ``mcountinhibit`` writes. Pass 0 selects
  events 9, 10, 11, 12 on ``mhpmevent3``-``6``, pass 1 rotates them to 12, 9,
  10, 11. Each ``mhpmevent`` reads back the written event, each
  ``mhpmcounter`` low word equals the block count of its event and each high
  word is 0. VeeR EL2 PRM (the PRM below: tt-Cores-VeeR-EL2 ``docs/source`` at
  the Bender pin bff44253 (the ``veer_el2`` revision in ``Bender.yml``; the PRM
  is not vendored)), ``performance.md``: counters 3 to 6 are functional, the event table (9 multiplications, 10 divisions and
  remainders, 11 loads, 12 stores committed; "IP, 0/1"), the selectors are
  WARL and a reserved value reads 0. The pinned RTL agrees
  (``vendor/chipsalliance/Cores-VeeR-EL2/upstream/design/dec/el2_dec_tlu_ctl.sv``:
  events 9 to 12 at :2623-2626, ``mcycle`` stops in pmu/fw-halt at :1805-1808,
  ``mpmc`` at :2158-2167).
* CHK-HPM-SEL (host) in a third pass, ``mhpmevent3`` and ``mhpmevent5`` read
  back 9 and 11, and ``mhpmevent4`` and ``mhpmevent6`` read 0 after a write of
  the reserved event 100 and of 1000, above the highest supported event 516
  (VeeR EL2 PRM at ``tt-Cores-VeeR-EL2@bff442536``, ``performance.md:56``: a
  reserved or larger value sets the selector to 0; ``:235-237``: events 57 to
  511 are Reserved; ``:254``: 516 is the highest event).
* CHK-HPM-HOLD (host) in the same pass, with the ``mcountinhibit`` bit of
  ``mhpmcounter5`` set through the block, ``mhpmcounter3`` (event 9) counts the
  5 multiplications, and ``mhpmcounter4`` (event 0 after the reserved write),
  ``mhpmcounter5`` (event 11, inhibited) and ``mhpmcounter6`` (event 0) read 0
  in both halves (``performance.md:65-67``: event 0 counts nothing;
  ``:259-261``: a reserved event does not increment; RISC-V Privileged
  Architecture 20211203, ``machine.tex``, Machine Counter-Inhibit CSR: a set
  HPMn bit stops the counter). CTRL-HPM-HOLD-LIVE: pass 0 counted the 7 loads
  on ``mhpmcounter5`` with event 11 and the same block, so the held counter had
  events to miss.
* CHK-FWHALT (host) the firmware reads ``mcycle``, writes ``mpmc`` = 1 (halt,
  haltie 0) and reads ``mcycle`` again. The trace shows no record for
  ``HALT_IDLE`` clocks within ``HALT_BOUND`` clocks of the ``REQ fwhalt`` line
  and for ``HOLD_IDLE`` further clocks; then the bench drives
  ``i_cpu_run_req_i`` and requires the PMU run handshake (below) and a
  retirement within ``RUN_BOUND`` clocks. The ``mcycle`` delta across the halt
  is above 0 (the counter is live) and below ``FWHALT_MCYCLE_MAX``, which is
  smaller than the quiet clocks, and ``mpmc`` reads 0. PRM at bff44253, ``power.md``: "Core Firmware-Initiated
  Halt", the Core Activity States table (pmu/fw-halt: "mcycle not
  incremented"), "Core Wake-Up Events" (PMU run request) and the ``mpmc``
  table (halt R0/W1, haltie R/W).
* CHK-MPC-HALT (host) at ``REQ halt`` the bench raises
  ``tb_mpc_debug_halt_req`` for ``HALT_REQ_HOLD`` clocks and drops it; a run
  of ``HALT_IDLE`` quiet trace clocks starts within ``HALT_BOUND`` clocks of
  the raise, and the trace has no record from that start to ``HOLD_IDLE``
  clocks after the drop; ``tb_mpc_debug_run_req`` rises and a retirement
  follows within ``RUN_BOUND`` clocks; the run request drops ``RUN_HOLD``
  clocks later. PRM at bff44253, ``power.md``: the Debug Resume Requests
  table (MPC Halt = 1, MPC Run = 0: "Waiting for MPC Run"), the
  ``mpc_debug_halt_req`` and ``mpc_debug_run_req`` rows ("The core exits the
  halt state and starts execution again"). The halt is graded on the CPU
  trace only. The halt acknowledges and the halt status have no bench probe,
  and no cited specification places them on ``ext_debug_bus_o``
  (``port_table.adoc``: "24 lanes of 16 bits"; ``interrupts.adoc`` names only
  ``[367:364]``). ``INFO-CPU-DBGLANE`` logs the clocks from each halt request
  to bit 256 (MPC halt) and bit 260 (PMU halt) at the positions of
  ``hw/sys/sep/rtl/sep.sv``, and the rises of the logged bits; not graded.
* CHK-PMU-HALT (host) then ``tb_cpu_halt_req`` the same way, and the wake-up
  through ``i_cpu_run_req_i``. PMU run
  handshake (also in CHK-FWHALT):
  ``o_cpu_run_ack_o`` is 0 before the request, rises within ``ACK_BOUND``
  clocks of it and stays 1 while the request is held; the bench drops the
  request on the rise and the acknowledge falls within ``ACK_BOUND`` clocks
  (PRM at bff44253, ``power.md``, ``cpu_run_req`` and ``cpu_run_ack`` row). Each leg ends
  before the firmware prints ``HALTSPIN``. ``cpu_halt_ack_o`` and
  ``cpu_halt_status_o`` are logged in ``INFO-CPU-DBGLANE`` only.
* ``tb_dmi_uncore_rdata`` walks 0x5555_5555, 0xAAAA_AAAA, 0xFFFF_FFFF and 0
  during the halt spin. The input has no consumer while
  ``dmi_uncore_enable_i`` is 0 (``hw/sys/sep/doc/port_table.adoc``, DMI rows),
  so the walk is logged (``INFO-DMI-UNCORE-RDATA``) and not graded.
* CHK-PMP-STORE-DENY (host) a user-mode stub loads the word of an SRAM page
  whose rule gives R and not W, stores to a page whose rule gives R and W, then
  stores to the first page. The load returns the word, so the rule matches; the
  second store traps once with ``mcause`` 7, ``mscause`` 3 and ``mepc`` at that
  store, and a machine-mode read returns the word unchanged. VeeR EL2 PRM at the
  Bender pin bff44253, ``physical-memory-protection.md``: "*W* - write
  permission; when set to *1*, allows data store to the corresponding address
  region; otherwise memory access will result in a store access-fault
  exception"; table "PMP related exception codes" (1 fetch, 5 load, 7 store);
  "Whenever a PMP access fault exception is raised, the machine secondary cause
  register (`mscause`) value is *0x03*". CTRL-PMP-STORE-TWIN: the store to the
  R and W page lands, and a second pass at the same addresses with W = 1 on the
  denied page reaches the ``ecall`` (``mcause`` 8) and its store lands.
* CHK-PMP-EXEC-DENY (host) user mode jumps to an ICCM page whose rule gives R
  and not X: one trap with ``mcause`` 1, ``mscause`` 3 and ``mepc`` at the
  target. Same PRM file: "*X* - execute permission; when set to *1*, allows
  instruction fetch from the corresponding address region; otherwise memory
  access will result in an instruction access-fault exception".
  CTRL-PMP-EXEC-TWIN: with X = 1 in the same rule, the ``ecall`` at the same
  target executes (``mcause`` 8, ``mepc`` at the target). In user mode an
  address with no matching rule faults too, so each denied page has a rule with
  R = 1 and one bit differs between the two passes. The load shows the match of
  the store page; ``pmpcfg0`` and ``pmpaddr1`` must read back the written rule of
  the fetch page in each pass. These checks grade no held FCOV cell and release
  no bit.

* Smepmp (host), the last leg of the firmware, all accesses in machine mode.
  Golden: RISC-V ISA Manual, release 20250508, ``src/smepmp.adoc`` ("Smepmp"
  Extension, Version 1.0), section Proposal, and ``src/machine.adoc``, section
  Locking and Privilege Mode; ``hw/sys/sep/doc/cpu.adoc`` (Processor Core): 16
  PMP entries "with Smepmp enabled"; ``mcause`` and ``mscause`` from the PRM
  file above. A denied access traps once at the probe instruction; an allowed
  access does not trap. No CSR access of the leg traps (count in each CSR
  record). These checks grade no held FCOV cell.

  * CHK-SMEPMP-LOCK-MMODE a rule with R only lets a store land while L = 0
    (control: ``pmpcfg0`` and ``pmpaddr0`` read back the rule), and denies it with
    ``mcause`` 7 once L = 1; the word keeps the first store. "When the L bit is set, these permissions are enforced for all
    privilege modes. When the L bit is clear, any M-mode access matching the PMP
    entry will succeed".
  * CHK-SMEPMP-RLB-EDIT ``mseccfg.RLB`` reads 1 after the write; the locked rule
    then takes W = 1 and a store lands, and its ``pmpaddr`` takes another value.
    "When ``mseccfg.RLB`` is 1 *locked* PMP rules may be removed/modified and
    *locked* PMP entries may be edited."
  * CHK-SMEPMP-RLB-LOCKOUT with RLB cleared, a write to the locked ``pmpcfg`` and
    ``pmpaddr`` changes neither, a write of RLB = 1 reads back 0, and a further
    write of the entry still changes neither. The same record needs the edits
    of CHK-SMEPMP-RLB-EDIT, so a core that never edits a locked rule fails.
    "When ``mseccfg.RLB`` is 0 and ``pmpcfg.L`` is 1 in any rule or entry
    (including disabled entries), then ``mseccfg.RLB`` remains 0 and any further
    modifications to ``mseccfg.RLB`` are ignored until a *PMP reset*."
  * CHK-SMEPMP-MMWP a load and a store to a page that no rule matches complete
    while MMWP = 0 (control). With MMWP = 1 they trap with ``mcause`` 5 and 7,
    after a write of 0, and after the write that sets MML with MMWP = 0, the bit
    reads 1; after the write of 0 the load traps again, and with a rule on the
    page the load returns the word of the first store (control). "once
    set it cannot be unset until a *PMP reset*. When set it changes the default
    PMP policy for M-mode when accessing memory regions that don't have a
    matching PMP rule, to *denied* instead of *ignored*."
  * CHK-SMEPMP-MML a load from a page whose rule has L = 0 and R, W = 1 completes
    while MML = 0 (control). With MML = 1 the load and a store trap with
    ``mcause`` 5 and 7, after a write of 0 the bit reads 1 and the load traps
    again, a write of L, R and X to the entry leaves its ``pmpcfg`` unchanged, and
    a write of L, R and W lands and the load completes (control). "An
    _S/U-mode-only_ rule is *enforced* on Supervisor and User modes and *denied*
    on Machine mode."; "Adding a rule with executable privileges that either is
    *M-mode-only* or a *locked* *Shared-Region* is not possible and such
    ``pmpcfg`` writes are ignored, leaving ``pmpcfg`` unchanged."

Expected values come from the drawn stimulus, the ISA model and the PRM,
never from a DUT read. cpu run mode, ``+skip_fuse_sense``, Verilator and VCS.

FCOV pass label ``isa_pmp_pass`` (``env/sep_fcov_gate.set_isa_pmp_pass``): the
sampler holds the ``cp_pmp_entry``, ``cp_mrac_no_perm``, ``cp_lockstep_inert``,
``cp_instr_class`` and ``cp_traced_event`` (taken trap) cells of this owner as
pending while the firmware runs, because the host grades the console only
after the run. The leaf adds each bit to the label as soon as the checks that
grade its cell pass: the class bit after CHK-ISA, bit i of ``cp_pmp_entry``
after CHK-PMP of entry i, the ``mrac`` and trap bits after CHK-MRAC (CHK-ISA
grades the ``bset`` trap and passed first), the lockstep bits after
CHK-LOCKSTEP-INERT. CHK-TRACE-INSTRET, CHK-PERF, CHK-HPM-SEL, CHK-HPM-HOLD,
CHK-FWHALT, CHK-MPC-HALT, CHK-PMU-HALT and CHK-PMP16 grade no held cell and release no bit. A FAIL closes the window and writes 0, so the cells of the
failing check and of every later check never sample.
"""

from __future__ import annotations

import glob
import os
from dataclasses import dataclass, field
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import Event, ReadOnly, RisingEdge
from env.sep_boot_scoreboard import SepBootScoreboard
from env.sep_dtcm_param_patch import parse_hex_cells, patch_param_block
from env.sep_fcov_gate import (
    ISA_PMP_PASS_ICLS,
    ISA_PMP_PASS_LS_BIT0,
    ISA_PMP_PASS_LS_BIT1,
    ISA_PMP_PASS_MRAC,
    ISA_PMP_PASS_TRAP,
    close_graded_window,
    set_isa_pmp_pass,
)
from env.sep_fw_console import SepFwConsole
from env.sep_rv_isa_golden import evaluate
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import sym

TEST = "sep_cpu_isa_pmp_csr_test"
_FW = "cpu_isa_pmp_csr_test"
_DV_ROOT = str(Path(__file__).resolve().parents[3])
_FW_DIR = os.path.join(_DV_ROOT, "fw", "build", "tests", _FW)
_ITCM_HEX = os.path.join(_FW_DIR, f"{_FW}.itcm.hex")
_DTCM_HEX = os.path.join(_FW_DIR, f"{_FW}.dtcm.hex")
_BANNER = "SEP CPU ISA PMP CSR test"
_ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
_SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
_SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
_MAX_RUN_CYCLES = 20_000_000
_NO_BOOT_CYCLES = 80_000
_M32 = 0xFFFF_FFFF

# Parameter block (fw/tests/cpu_isa_pmp_csr_test, enum P_*).
P_MAGIC = 0x3529A15A
NROW_MAX = 306
NCTRL = 5
NPMP = 16
NMRAC = 4
# The mrac value that fw/startup/crt0.s writes and the firmware restores after
# each mrac iteration.
MRAC_BOOT = 0xA8AAAAAA

# Two 4 KiB naturally aligned SRAM regions that the firmware uses for nothing
# else: the PMP-allowed and the PMP-denied region of the mrac step.
ALLOW_REG = _SRAM_BASE + _SRAM_SIZE - 0x2000
DENY_REG = _SRAM_BASE + _SRAM_SIZE - 0x1000
# The SRAM page that no PMP rule matches in the Smepmp leg. The page below it is
# only written to pmpaddr0.
NOMATCH_REG = _SRAM_BASE + _SRAM_SIZE - 0x3000

# RISC-V cause codes (Privileged Architecture, mcause table).
MCAUSE_ILLEGAL = 2
MCAUSE_LOAD_FAULT = 5
MCAUSE_FETCH_FAULT = 1
MCAUSE_STORE_FAULT = 7
MCAUSE_ECALL_U = 8
# mscause of a PMP access fault (VeeR EL2 PRM, physical-memory-protection.md).
MSCAUSE_PMP = 3

# mseccfg bits, pmpcfg bytes, the low bits of a 4 KiB NAPOT pmpaddr, the value that
# a denied load of the Smepmp leg leaves in its register, and the CSR records of
# that leg in order.
SEC_MML = 1 << 0
SEC_MMWP = 1 << 1
SEC_RLB = 1 << 2
# RISC-V Privileged Architecture, pmpcfg layout: R bit 0, W bit 1, X bit 2, A
# bits 4:3 (NAPOT = 3), L bit 7; pmpaddr holds address bits 33:2, and a NAPOT
# region of 4 KiB has its 9 low bits at 1.
CFG_R = 0x19  # NAPOT, R
CFG_RX = 0x1D  # NAPOT, R, X
CFG_L_R = 0x99  # L, NAPOT, R
CFG_L_RW = 0x9B  # L, NAPOT, R, W
CFG_RW = 0x1B  # NAPOT, R, W
CFG_NONE = 0x18  # NAPOT, no permission
NAPOT_4K = 0x1FF
MPROBE_NONE = 0xDEADC0DE
SMP_CSR_STEPS = (
    "open",
    "lock",
    "edit_cfg",
    "edit_addr",
    "rlb_clr",
    "locked_wr",
    "rlb_again",
    "wp_set",
    "wp_clr",
    "ml_rule",
    "ml_set",
    "ml_exec",
    "ml_mrule",
)
SMEPMP_EVIDENCE = (
    "CHK-SMEPMP-LOCK-MMODE",
    "CHK-SMEPMP-RLB-EDIT",
    "CHK-SMEPMP-RLB-LOCKOUT",
    "CHK-SMEPMP-MMWP",
    "CHK-SMEPMP-MML",
)

# lockstep_ctrl_i bits. hw/sys/sep/doc/port_table.adoc:58 names two controls
# (disable corruption detection, error-injection enable) but states no bit
# position, so the leaf names the bits by position only and walks all four
# values; no check or bin depends on which bit holds which control. The layout
# is logged (INFO-LOCKSTEP-LAYOUT).
LS_BIT0 = 1 << 0
LS_BIT1 = 1 << 1
LS_VALUES = (0, LS_BIT0, LS_BIT1, LS_BIT0 | LS_BIT1)
# lockstep_status_o.corruption_detected reads 0 in the checked-in configuration
# (hw/sys/sep/doc/port_table.adoc, lockstep_status_o row: "Reads 0 unless the
# core is built with RV_LOCKSTEP_ENABLE"; hw/sys/sep/doc/cpu.adoc, Dual Core
# Lock Step row: "Disabled in the checked-in SEP configuration").
LS_STATUS_GOLDEN = 0
# Retired instructions held at each control value, and the clock bound of one
# hold. Choices of the bench; the specification states no count.
LS_MIN_RETIRED = 64
LS_MAX_HOLD_CLOCKS = 200_000

# tb_top ports of the core halt and run interfaces of sep_wrapper.
PIN_MPC_HALT = "tb_mpc_debug_halt_req"
PIN_MPC_RUN = "tb_mpc_debug_run_req"
PIN_PMU_HALT = "tb_cpu_halt_req"
PIN_PMU_RUN = "i_cpu_run_req_i"
PIN_RUN_ACK = "o_cpu_run_ack_o"
PIN_DMI_RDATA = "tb_dmi_uncore_rdata"
DMI_RDATA_WALK = (0x5555_5555, 0xAAAA_AAAA, 0xFFFF_FFFF, 0)
# Clock counts of the halt legs. Choices of the bench: the PRM at bff44253 states no
# latency. HALT_IDLE quiet clocks mark the core halted; the running firmware
# retires on far fewer clocks than that.
HALT_IDLE = 1024
HALT_BOUND = 4096
HOLD_IDLE = 1024
RUN_BOUND = 2048
ACK_BOUND = 2048
RUN_HOLD = 64
# Clocks the bench holds an MPC or PMU halt request: room for a quiet run of
# HALT_IDLE clocks that starts within HALT_BOUND clocks of the raise.
HALT_REQ_HOLD = HALT_BOUND + HALT_IDLE
# Upper bound of the mcycle delta across the firmware halt: the instructions around the
# halt and the wake-up, far below the HALT_IDLE + HOLD_IDLE halted clocks.
FWHALT_MCYCLE_MAX = 512
MPMC_AFTER_WAKE = 0  # halt reads 0 (R0/W1); haltie reads the written 0
# Instructions of instret_block() (fw/tests/cpu_isa_pmp_csr_test) from isa_r1 up to
# isa_r2, in program order: csrr minstret, addi, 30 addi, 8 c.addi, lw, addi and 31 xor.
# The block has no branch, so each one retires once.
INSTRET_BLOCK_RETIRES = 1 + 1 + 30 + 8 + 1 + 1 + 31
# Fixed block of perf_block() and the event selections of its two passes.
PERF_BLOCK = {9: 5, 10: 3, 11: 7, 12: 6}
PERF_EVENTS = ((9, 10, 11, 12), (12, 9, 10, 11))
# Third pass: reserved event 100 and 1000 (above the highest event, 516) on
# mhpmevent4 and mhpmevent6, mhpmcounter5 held by its mcountinhibit bit.
HPM_HOLD_EVENTS = (9, 100, 11, 1000)
# ext_debug_bus_o bits logged in INFO-CPU-DBGLANE, with the clocks from each halt
# request to its acknowledge bit. The positions are those of hw/sys/sep/rtl/sep.sv;
# no cited specification states them (port_table.adoc: 24 lanes of 16 bits;
# interrupts.adoc: only [367:364]), so no check reads them.
DBGLANE_BITS = (
    ("mpc_debug_halt_ack", 256),
    ("mpc_debug_run_ack", 257),
    ("cpu_halt_ack", 260),
    ("cpu_halt_status", 261),
    ("debug_mode_status", 262),
    ("cpu_run_ack", 263),
    ("perfcnt0", 363),
    ("perfcnt1", 362),
    ("perfcnt2", 361),
    ("perfcnt3", 360),
)
ACK_MPC_HALT = dict(DBGLANE_BITS)["mpc_debug_halt_ack"]
ACK_PMU_HALT = dict(DBGLANE_BITS)["cpu_halt_ack"]


def _r_type(f7: int, f3: int, op: int = 0x33) -> int:
    """R-type word with rd = rs1 = a0 (x10), rs2 = a1 (x11)."""
    return (f7 << 25) | (11 << 20) | (10 << 15) | (f3 << 12) | (10 << 7) | op


def _i_unary(imm12: int, f3: int) -> int:
    """OP-IMM word with rd = rs1 = a0 and a fixed 12-bit function field."""
    return (imm12 << 20) | (10 << 15) | (f3 << 12) | (10 << 7) | 0x13


# Firmware op id order (exec_op), extension, ratified encoding with rd = rs1 =
# a0 and rs2 = a1. The C rows hold their immediates in the encoding:
# c.addi a0, -7 and c.slli a0, 13.
OPS: tuple[tuple[str, str, int, int], ...] = (
    ("mul", "M", _r_type(0x01, 0), 4),
    ("mulh", "M", _r_type(0x01, 1), 4),
    ("mulhsu", "M", _r_type(0x01, 2), 4),
    ("mulhu", "M", _r_type(0x01, 3), 4),
    ("div", "M", _r_type(0x01, 4), 4),
    ("divu", "M", _r_type(0x01, 5), 4),
    ("rem", "M", _r_type(0x01, 6), 4),
    ("remu", "M", _r_type(0x01, 7), 4),
    ("c.add", "C", (0b1001 << 12) | (10 << 7) | (11 << 2) | 0b10, 2),
    ("c.addi", "C", (0b000 << 13) | (1 << 12) | (10 << 7) | (0b11001 << 2) | 0b01, 2),
    ("c.sub", "C", (0b100011 << 10) | (2 << 7) | (0b00 << 5) | (3 << 2) | 0b01, 2),
    ("c.slli", "C", (0b000 << 13) | (0 << 12) | (10 << 7) | (13 << 2) | 0b10, 2),
    ("sh1add", "Zba", _r_type(0x10, 2), 4),
    ("sh2add", "Zba", _r_type(0x10, 4), 4),
    ("sh3add", "Zba", _r_type(0x10, 6), 4),
    ("andn", "Zbb", _r_type(0x20, 7), 4),
    ("orn", "Zbb", _r_type(0x20, 6), 4),
    ("xnor", "Zbb", _r_type(0x20, 4), 4),
    ("clz", "Zbb", _i_unary(0x600, 1), 4),
    ("ctz", "Zbb", _i_unary(0x601, 1), 4),
    ("cpop", "Zbb", _i_unary(0x602, 1), 4),
    ("min", "Zbb", _r_type(0x05, 4), 4),
    ("minu", "Zbb", _r_type(0x05, 5), 4),
    ("max", "Zbb", _r_type(0x05, 6), 4),
    ("maxu", "Zbb", _r_type(0x05, 7), 4),
    ("rol", "Zbb", _r_type(0x30, 1), 4),
    ("ror", "Zbb", _r_type(0x30, 5), 4),
    ("rev8", "Zbb", _i_unary(0x698, 5), 4),
    ("orc.b", "Zbb", _i_unary(0x287, 5), 4),
    ("sext.b", "Zbb", _i_unary(0x604, 1), 4),
    ("sext.h", "Zbb", _i_unary(0x605, 1), 4),
    ("clmul", "Zbc", _r_type(0x05, 1), 4),
    ("clmulh", "Zbc", _r_type(0x05, 3), 4),
    ("clmulr", "Zbc", _r_type(0x05, 2), 4),
)
BSET = ("bset", "Zbs", _r_type(0x14, 1), 4)
EXTS = ("M", "C", "Zba", "Zbb", "Zbc")
# Fixed corner pairs of every op: division by zero, the signed overflow case
# 0x8000_0000 / -1, and the corner values 0, 1, 0xFFFF_FFFF and 0x8000_0000.
CORNERS = (
    (0, 1),
    (1, 0),
    (0xFFFF_FFFF, 0x8000_0000),
    (0x8000_0000, 0xFFFF_FFFF),
    (0xFFFF_FFFF, 0xFFFF_FFFF),
    (0x8000_0000, 0),
)
N_SEEDED = 3


def _c_model(op: str, a: int, b: int) -> int:
    """The four C rows, from the RVC expansions of the ratified ISA text:
    c.add rd = rd + rs2, c.addi rd = rd + sext(nzimm), c.sub rd' = rd' - rs2',
    c.slli rd = rd << shamt."""
    if op == "c.add":
        return (a + b) & _M32
    if op == "c.addi":
        return (a - 7) & _M32
    if op == "c.sub":
        return (a - b) & _M32
    if op == "c.slli":
        return (a << 13) & _M32
    raise KeyError(op)


def model(op: str, a: int, b: int) -> int:
    return _c_model(op, a, b) if op.startswith("c.") else evaluate(op, a, b)


def load_symbols(fw_dir: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for path in glob.glob(os.path.join(fw_dir, f"{_FW}*.sym")):
        with open(path) as fh:
            for line in fh:
                parts = line.split()
                if len(parts) == 3:
                    try:
                        out[parts[2]] = int(parts[0], 16)
                    except ValueError:
                        continue
    return out


@dataclass
class IsaCfg:
    """The seeded stimulus. A pure function of the run seed."""

    seed: int
    rows: list[tuple[int, int, int, int]] = field(default_factory=list)  # op id, a, b, exp
    ctrl: list[int] = field(default_factory=list)
    pmp: list[int] = field(default_factory=list)
    mrac: list[int] = field(default_factory=list)
    aw: list[int] = field(default_factory=list)
    dw: list[int] = field(default_factory=list)
    ls_order: list[int] = field(default_factory=list)
    pmpx: int = 0

    @classmethod
    def from_seed(cls, seed: int) -> "IsaCfg":
        rng = SepSeededRng(seed)
        cfg = cls(seed)
        for k, (name, _ext, _enc, _len) in enumerate(OPS):
            pairs = list(CORNERS) + [
                (rng.getrandbits(32), rng.getrandbits(32)) for _ in range(N_SEEDED)
            ]
            for a, b in pairs:
                cfg.rows.append((k, a, b, model(name, a, b)))
        for ext in EXTS:
            idx = [i for i, r in enumerate(cfg.rows) if OPS[r[0]][1] == ext]
            cfg.ctrl.append(rng.choice(idx))
        while len(cfg.pmp) < NPMP:
            v = rng.getrandbits(32)
            if v not in cfg.pmp:  # a draw equal to an earlier one is redrawn
                cfg.pmp.append(v)
        while len(cfg.mrac) < NMRAC:
            v = sum(rng.choice((0, 1, 2)) << (2 * r) for r in range(16))
            if v != MRAC_BOOT:  # a draw equal to the start-up value is redrawn
                cfg.mrac.append(v)
        for _ in range(NMRAC):
            aw = rng.getrandbits(32) | 1
            dw = rng.getrandbits(32) | 1
            while dw == aw:
                dw = rng.getrandbits(32) | 1
            cfg.aw.append(aw)
            cfg.dw.append(dw)
        # Appended after every earlier draw, so the staged image of a seed
        # does not move.
        cfg.ls_order = list(LS_VALUES)
        rng.shuffle(cfg.ls_order)
        cfg.pmpx = rng.getrandbits(32) or 1
        return cfg

    def words(self) -> list[int]:
        out = [P_MAGIC, self.seed & _M32, len(self.rows)]
        out += self.ctrl
        out += self.pmp + self.mrac + self.aw + self.dw
        out += [ALLOW_REG, DENY_REG]
        for r in self.rows:
            out += list(r)
        out += [0] * (4 * (NROW_MAX - len(self.rows)))
        out.append(self.pmpx)
        out.append(NOMATCH_REG)
        return out

    def draw_lines(self) -> list[str]:
        out = [
            f"DRAW rows={len(self.rows)} corners={len(CORNERS)} seeded_per_op={N_SEEDED} "
            f"ctrl_rows={','.join(str(i) for i in self.ctrl)}",
            "DRAW pmpaddr=" + ",".join(f"0x{v:08x}" for v in self.pmp),
            "DRAW mrac=" + ",".join(f"0x{v:08x}" for v in self.mrac),
            "DRAW allowed_words="
            + ",".join(f"0x{v:08x}" for v in self.aw)
            + " denied_words="
            + ",".join(f"0x{v:08x}" for v in self.dw)
            + f" allowed_region=0x{ALLOW_REG:08x} denied_region=0x{DENY_REG:08x}",
            "DRAW lockstep_order=" + ",".join(str(v) for v in self.ls_order),
            f"DRAW pmpx=0x{self.pmpx:08x}",
        ]
        return out


def _image_bytes(path: str) -> bytes:
    cells = parse_hex_cells(path)
    top = max(cells) + 1
    return bytes(cells.get(a, 0) for a in range(top))


def _list(kv: dict) -> list[int]:
    return [int(kv[f"r{i}"]) for i in range(NPMP)]


@pyuvm.test()
class sep_cpu_isa_pmp_csr_test(sep_base_test):
    """RV32 M/C/Zba/Zbb/Zbc results, the Zbs trap, pmpaddr non-aliasing, mrac, minstret and inert lockstep."""

    build_env = False
    required_evidence = (
        "CHK-ISA",
        "CHK-PMP",
        "CHK-MRAC",
        "CHK-TRACE-INSTRET",
        "CHK-PMP16",
        "CHK-PERF",
        "CHK-HPM-SEL",
        "CHK-HPM-HOLD",
        "CHK-FWHALT",
        "CHK-MPC-HALT",
        "CHK-PMU-HALT",
        "CHK-PMP-STORE-DENY",
        "CHK-PMP-EXEC-DENY",
    )
    required_evidence += SMEPMP_EVIDENCE

    def build_phase(self) -> None:
        super().build_phase()
        self.sb = SepBootScoreboard("sb", self)

    async def _trace(self, pc1: int, pc2: int) -> None:
        """Count the retirements from the record at ``pc1`` up to, and not
        including, the record at ``pc2``. Exception and interrupt records are
        counted apart."""
        dut = cocotb.top
        counting = False
        n = 0
        events = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if not int(dut.cpu_trace_valid_o.value):
                continue
            pc = int(dut.cpu_trace_addr_o.value) & _M32
            ev = int(dut.dbg_cpu_trace_exc_o.value) or int(dut.cpu_trace_interrupt_o.value)
            if not counting and pc == pc1 and not ev:
                counting = True
                n = 0
                events = 0
            if counting:
                if pc == pc2 and not ev:
                    self.trace_window = (n, events)
                    return
                if ev:
                    events += 1
                else:
                    n += 1

    def _check_image(self) -> None:
        """Each row encoding and the bset word are in the instruction image."""
        img = _image_bytes(_ITCM_HEX)
        missing = []
        for name, _ext, enc, ln in OPS + (BSET,):
            if img.find(enc.to_bytes(ln, "little")) < 0:
                missing.append(name)
        if missing:
            raise AssertionError(f"instruction image lacks the encodings of {missing}")
        self.logger.info(
            "CTRL-ISA-ENC LOG encodings_in_image=%d/%d (independent encoder)",
            len(OPS) + 1,
            len(OPS) + 1,
        )

    def _chk_isa(self, sy: dict[str, int]) -> int:
        cfg = self.tcfg
        rows = [r.kv for r in self._recs("ROW")]
        if len(rows) != len(cfg.rows):
            raise AssertionError(f"CHK-ISA FAIL: {len(rows)} ROW lines, table has {len(cfg.rows)}")
        bad = []
        per_ext = dict.fromkeys(EXTS, 0)
        for i, (kv, (op, a, b, exp)) in enumerate(zip(rows, cfg.rows, strict=True)):
            got = int(kv["r"])
            if int(kv["i"]) != i or int(kv["op"]) != op or got != exp:
                bad.append(
                    f"row={i} op={OPS[op][0]} a=0x{a:08x} b=0x{b:08x} exp=0x{exp:08x} got=0x{got:08x}"
                )
            else:
                per_ext[OPS[op][1]] += 1
        zbs = self._recs("ZBS")
        if len(zbs) != 1:
            raise AssertionError(f"CHK-ISA FAIL: {len(zbs)} ZBS lines")
        z = zbs[0].kv
        pc = sy["isa_bset"]
        zbs_ok = (
            int(z["traps"]) == 1 and int(z["mcause"]) == MCAUSE_ILLEGAL and int(z["mepc"]) == pc
        )
        crows = [r.kv for r in self._recs("CROW")]
        ctrl_bad = []
        for kv, idx in zip(crows, cfg.ctrl, strict=False):
            op, a, b, exp = cfg.rows[idx]
            if int(kv["i"]) != idx or int(kv["r"]) != exp:
                ctrl_bad.append(
                    f"row={idx} op={OPS[op][0]} exp=0x{exp:08x} got=0x{int(kv['r']):08x}"
                )
        if len(crows) != NCTRL:
            ctrl_bad.append(f"{len(crows)} CROW lines, expected {NCTRL}")
        body = (
            "; ".join(f"ext={e} ops={per_ext[e]} ok" for e in EXTS)
            + f"; Zbs mcause=0x{int(z['mcause']):x} traps={int(z['traps'])} mepc=0x{int(z['mepc']):08x}"
            f" bset_pc=0x{pc:08x}; control_rows={NCTRL - len(ctrl_bad)}/{NCTRL} ok"
        )
        if bad or not zbs_ok or ctrl_bad:
            raise AssertionError(
                f"CHK-ISA FAIL seed={cfg.seed}: {body}; wrong rows: {bad[:8]} ({len(bad)} total); "
                f"control: {ctrl_bad}"
            )
        self.logger.info("CHK-ISA PASS: seed=%d %s", cfg.seed, body)
        return 1

    def _chk_pmp16(self) -> int:
        recs = self._recs("PMPX")
        addrs = [int(rec.kv["a"]) for rec in recs]
        if addrs != [0x3C0, 0x3EF]:
            raise AssertionError(f"CHK-PMP16 FAIL: PMPX lines for CSRs {addrs}, want 0x3c0,0x3ef")
        bad = []
        for rec in recs:
            kv = {k: int(x) for k, x in rec.kv.items()}
            body = (
                f"a=0x{kv['a']:03x} v=0x{kv['v']:08x} before=0x{kv['b']:08x} "
                f"neighbour_wr=0x{kv['n']:08x} pmpaddr0=0x{kv['n0']:08x} "
                f"pmpaddr15=0x{kv['n15']:08x} after=0x{kv['aft']:08x} "
                f"traps=wr:{kv['wtr']},rd:{kv['btr']},rd:{kv['atr']} "
                f"mcause=0x{kv['wmc']:x},0x{kv['bmc']:x},0x{kv['amc']:x}"
            )
            if kv["ntr"] or kv["n0"] == kv["b"] or kv["n15"] == kv["b"]:
                raise AssertionError(
                    f"CTRL-PMP16-NEIGHBOUR FAIL: neighbour_traps={kv['ntr']} {body}"
                )
            self.logger.info("CTRL-PMP16-NEIGHBOUR PASS: neighbours differ from before; %s", body)
            traps = (kv["wtr"], kv["btr"], kv["atr"])
            causes = (kv["wmc"], kv["bmc"], kv["amc"])
            if traps == (1, 1, 1) and causes == (MCAUSE_ILLEGAL,) * 3:
                leg = "illegal_instruction"
            elif traps == (0, 0, 0) and kv["b"] == 0 and kv["aft"] == 0:
                leg = "read_only_zero"
            else:
                leg = None
            self.logger.info("CHK-PMP16 %s: leg=%s %s", "PASS" if leg else "FAIL", leg, body)
            if leg is None:
                bad.append(body)
        if bad:
            raise AssertionError(f"CHK-PMP16 FAIL: {'; '.join(bad)}")
        return len(recs)

    def _chk_pmp(self) -> int:
        p0 = self._recs("PMP0")
        pc = self._recs("PMPC")
        ms = self._recs("MSECCFG")
        if len(p0) != 1 or len(pc) != NPMP or len(ms) != 1:
            raise AssertionError(
                f"CHK-PMP FAIL: {len(p0)} PMP0, {len(pc)} PMPC, {len(ms)} MSECCFG lines"
            )
        prev = _list(p0[0].kv)
        changed = 0
        unchanged = 0
        aliases = []
        entry_pass = 0
        for i, rec in enumerate(pc):
            if int(rec.kv["i"]) != i:
                raise AssertionError(f"CHK-PMP FAIL: PMPC line {i} has i={rec.kv['i']}")
            cur = _list(rec.kv)
            self.logger.info(
                "INFO-PMP-READBACK LOG after_complement=%d readback=%s chk=CHK-PMP",
                i,
                ",".join(f"0x{v:08x}" for v in cur),
            )
            if cur[i] != prev[i]:
                changed += 1
            others = [j for j in range(NPMP) if j != i and cur[j] != prev[j]]
            if others:
                aliases.append((i, others))
            else:
                unchanged += 1
            if cur[i] != prev[i] and not others:
                entry_pass |= 1 << i
            prev = cur
        ms_traps = int(ms[0].kv["traps"])
        lst = ",".join(f"0x{v:08x}" for v in _list(p0[0].kv))
        body = (
            f"entries={NPMP} complement_changed={changed} others_unchanged={unchanged} "
            f"aliases={len(aliases)} readback={lst}; mseccfg=0x{int(ms[0].kv['v']):08x} "
            f"mseccfg_traps={ms_traps}"
        )
        if changed != NPMP or unchanged != NPMP or aliases or ms_traps != 0:
            raise AssertionError(f"CHK-PMP FAIL: {body} alias_detail={aliases}")
        self.logger.info("CHK-PMP PASS: %s; mseccfg read ok", body)
        self.pmp_entry_pass = entry_pass
        return 1

    def _chk_mrac(self) -> int:
        cfg = self.tcfg
        recs = self._recs("MRAC")
        if len(recs) != NMRAC:
            raise AssertionError(f"CHK-MRAC FAIL: {len(recs)} MRAC lines, expected {NMRAC}")
        want_cfg = CFG_NONE << 16 | CFG_R << 8 | CFG_RX
        want_addr2 = (DENY_REG >> 2) | NAPOT_4K
        for j, rec in enumerate(recs):
            kv = rec.kv
            mc = int(kv["mcause"])
            rok = int(kv["rok"])
            rden = int(kv["rden"])
            dword = int(kv["dword"])
            body = (
                f"mrac=0x{cfg.mrac[j]:08x} mrac_readback=0x{int(kv['rb']):08x} denied "
                f"mcause=0x{mc:x} traps={int(kv['traps'])} allowed_reg=0x{rok:08x} "
                f"allowed_word=0x{cfg.aw[j]:08x} denied_reg=0x{rden:08x} "
                f"denied_word=0x{cfg.dw[j]:08x} denied_mem=0x{dword:08x}"
                f" mscause=0x{int(kv['mscause']):x} cfg=0x{int(kv['cfg']):x}"
                f" addr2=0x{int(kv['addr2']):08x}"
            )
            ok = (
                int(kv["j"]) == j
                and int(kv["v"]) == cfg.mrac[j]
                and int(kv["rb"]) == cfg.mrac[j]
                and mc == MCAUSE_LOAD_FAULT
                and int(kv["mscause"]) == MSCAUSE_PMP
                and int(kv["cfg"]) == want_cfg
                and int(kv["addr2"]) == want_addr2
                and int(kv["traps"]) == 1
                and rok == cfg.aw[j]
                and dword == cfg.dw[j]
                and rden != cfg.dw[j]
            )
            if not ok:
                raise AssertionError(f"CHK-MRAC FAIL: {body}")
            self.logger.info("CHK-MRAC PASS: %s allowed=ok", body)
        return NMRAC

    def _chk_instret(self, sy: dict[str, int]) -> int:
        recs = self._recs("INSTRET")
        if len(recs) != 1:
            raise AssertionError(f"CHK-TRACE-INSTRET FAIL: {len(recs)} INSTRET lines")
        kv = recs[0].kv
        if int(kv["pc1"]) != sy["isa_r1"] or int(kv["pc2"]) != sy["isa_r2"]:
            raise AssertionError(
                f"CHK-TRACE-INSTRET FAIL: firmware block 0x{int(kv['pc1']):08x}-"
                f"0x{int(kv['pc2']):08x} disagrees with the symbol listing"
            )
        delta = (int(kv["r2"]) - int(kv["r1"])) & _M32
        win = getattr(self, "trace_window", None)
        if win is None:
            raise AssertionError("CHK-TRACE-INSTRET FAIL: the trace never retired the block")
        n, events = win
        size = sy["isa_r2"] - sy["isa_r1"]
        body = (
            f"delta_instret={delta} trace_retires={n} expect={INSTRET_BLOCK_RETIRES} "
            f"trace_events={events} block_bytes={size} "
            f"r1=0x{int(kv['r1']):08x} r2=0x{int(kv['r2']):08x}"
        )
        want = INSTRET_BLOCK_RETIRES
        if delta != want or n != want or events or size >= 4 * want:
            raise AssertionError(f"CHK-TRACE-INSTRET FAIL: {body}")
        self.logger.info("CHK-TRACE-INSTRET PASS: %s", body)
        return 1

    @staticmethod
    def _retired(dut) -> bool:
        """A retired instruction on the CPU trace at this clock (no exception,
        no interrupt record)."""
        v = dut.cpu_trace_valid_o.value
        if not v.is_resolvable or not int(v):
            return False
        e = dut.dbg_cpu_trace_exc_o.value
        i = dut.cpu_trace_interrupt_o.value
        return e.is_resolvable and i.is_resolvable and not int(e) and not int(i)

    def _on_mark(self, leg: str, kind: str) -> None:
        """Note the console clock of the first ``M G isa`` and ``M C end``
        markers, and start the lockstep walk at ``M G isa``."""
        if kind == "G" and leg == "isa" and self.ls_open_clk is None:
            self.ls_open_clk = self.con.clk
            self._isa_open.set()
        if kind == "C" and leg == "end" and self.ls_close_clk is None:
            self.ls_close_clk = self.con.clk
        if kind == "C" and leg == "perf" and self.lane_task is None:
            self.lane_task = cocotb.start_soon(self._lane_mon())
        if kind == "C" and leg == "end" and self.lane_task is not None:
            self.lane_task.cancel()

    async def _lockstep_walk(self) -> None:
        """Drive ``lockstep_ctrl_i`` through the drawn order. Each value is held
        until ``LS_MIN_RETIRED`` instructions retire with the variable at that
        value, bounded by ``LS_MAX_HOLD_CLOCKS``; then the variable returns
        to 0."""
        dut = cocotb.top
        await self._isa_open.wait()
        # The graded window opens on the clk_i edge after the marker line.
        await RisingEdge(dut.clk_i)
        await RisingEdge(dut.clk_i)
        self.ls_walk_start = self.con.clk
        for v in self.tcfg.ls_order:
            dut.lockstep_ctrl_i.value = v
            n = 0
            clocks = 0
            while n < LS_MIN_RETIRED and clocks < LS_MAX_HOLD_CLOCKS:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                clocks += 1
                cv = dut.lockstep_ctrl_i.value
                if cv.is_resolvable and int(cv) == v and self._retired(dut):
                    n += 1
            self.ls_holds.append((v, n, clocks))
            await RisingEdge(dut.clk_i)
            if n < LS_MIN_RETIRED:
                break
        dut.lockstep_ctrl_i.value = 0
        self.ls_walk_end = self.con.clk

    async def _lockstep_mon(self) -> None:
        """On every clk_i: ``lockstep_status_o`` against the golden, the rises
        of each control bit at the ``lockstep_ctrl_i`` variable and the
        retirements with each control bit at 1."""
        dut = cocotb.top
        st = self.ls_stat
        prev = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            st["clocks"] += 1
            sv = dut.lockstep_status_o.value
            if not sv.is_resolvable or int(sv) != LS_STATUS_GOLDEN:
                st["status_bad"] += 1
                if st["first_bad"] is None:
                    st["first_bad"] = f"{sv}@clk{self.con.clk}"
            cv = dut.lockstep_ctrl_i.value
            ctrl = int(cv) if cv.is_resolvable else 0
            ret = self._retired(dut)
            for bit, key in ((LS_BIT0, "b0"), (LS_BIT1, "b1")):
                if ctrl & bit and not prev & bit:
                    st[f"{key}_rises"] += 1
                if ctrl & bit and ret:
                    st[f"{key}_retired"] += 1
            prev = ctrl

    def _chk_lockstep(self) -> int:
        st = self.ls_stat
        order = [v for v, _n, _c in self.ls_holds]
        held = order == self.tcfg.ls_order and all(
            n >= LS_MIN_RETIRED for _v, n, _c in self.ls_holds
        )
        marks = (self.ls_open_clk, self.ls_walk_start, self.ls_walk_end, self.ls_close_clk)
        inside = None not in marks and marks[0] < marks[1] and marks[2] < marks[3]
        body = (
            f"order={','.join(str(v) for v in self.tcfg.ls_order)} "
            f"holds(value:retired/clocks)={','.join(f'{v}:{n}/{c}' for v, n, c in self.ls_holds)} "
            f"min_retired={LS_MIN_RETIRED} retired_bit0_1={st['b0_retired']} "
            f"retired_bit1_1={st['b1_retired']} bit0_rises={st['b0_rises']} "
            f"bit1_rises={st['b1_rises']} status_clocks={st['clocks']} "
            f"status_not_golden_clocks={st['status_bad']} golden={LS_STATUS_GOLDEN} "
            f"first_not_golden={st['first_bad']} walk_clk={marks[1]}-{marks[2]} "
            f"window_clk={marks[0]}-{marks[3]}"
        )
        ok = (
            held
            and inside
            and st["clocks"] > 0
            and st["status_bad"] == 0
            and st["b0_rises"] >= 1
            and st["b1_rises"] >= 1
            and st["b0_retired"] >= 2 * LS_MIN_RETIRED
            and st["b1_retired"] >= 2 * LS_MIN_RETIRED
        )
        if not ok:
            raise AssertionError(f"CHK-LOCKSTEP-INERT FAIL: {body}")
        self.logger.info("CHK-LOCKSTEP-INERT PASS: %s", body)
        return 1

    # ---- halt and run legs ----
    async def _clock(self) -> bool:
        """One ``clk_i`` edge (read-only phase); True when the CPU trace carries
        a record or an unknown valid."""
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        v = dut.cpu_trace_valid_o.value
        return not v.is_resolvable or bool(int(v))

    @staticmethod
    def _bit(sig) -> int:
        """A 1-bit read; -1 when unknown."""
        v = sig.value
        return int(v) if v.is_resolvable else -1

    async def _drive(self, pin: str, value: int) -> None:
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        getattr(dut, pin).value = value

    async def _wait_quiet(self, bound: int, run: int) -> int | None:
        """Clocks to the start of ``run`` consecutive quiet clocks, if that run
        starts within ``bound`` clocks; None otherwise."""
        quiet = 0
        for n in range(bound + run):
            if await self._clock():
                quiet = 0
            else:
                quiet += 1
                if quiet >= run:
                    return n + 1 - run
        return None

    async def _active(self, clocks: int) -> int:
        """Clocks with a trace record among the next ``clocks``."""
        return sum([await self._clock() for _ in range(clocks)])

    @staticmethod
    def _lane(bit: int) -> str:
        """``ext_debug_bus_o[bit]`` as a character of its binary string."""
        v = cocotb.top.ext_debug_bus_o.value
        s = getattr(v, "binstr", None) or str(v)
        return s[len(s) - 1 - bit]

    async def _held_halt(self, pin: str, ack: int, r: dict) -> None:
        """Hold ``pin`` at 1 for ``HALT_REQ_HOLD`` clocks and drop it. Records the
        clocks to the start of the first ``HALT_IDLE`` quiet clocks (``halt``),
        the trace records from that start to the drop (``held_active``) and the
        clocks to the first 1 on ``ext_debug_bus_o[ack]`` (``req_to_ack``, logged
        only)."""
        await self._drive(pin, 1)
        quiet = 0
        for n in range(1, HALT_REQ_HOLD + 1):
            active = await self._clock()
            if r["req_to_ack"] is None and self._lane(ack) == "1":
                r["req_to_ack"] = n
            if r["halt"] is not None:
                r["held_active"] += int(active)
                continue
            quiet = 0 if active else quiet + 1
            if quiet >= HALT_IDLE:
                r["halt"] = n - HALT_IDLE
        await self._drive(pin, 0)

    async def _halt_req(self, pin: str | None, r: dict, ack: int = 0) -> bool:
        """Halt the core and count the trace records of the ``HOLD_IDLE`` clocks
        after the halt. ``pin`` None leaves the halt to the firmware; otherwise
        the bench holds ``pin`` for ``HALT_REQ_HOLD`` clocks. False when the core
        never went quiet."""
        r.update(halt=None, held_active=0)
        if pin is None:
            r["halt"] = await self._wait_quiet(HALT_BOUND, HALT_IDLE)
        else:
            r["req_to_ack"] = None
            await self._held_halt(pin, ack, r)
        if r["halt"] is None:
            return False
        r["held_active"] += await self._active(HOLD_IDLE)
        return True

    async def _run_req(self, pin: str, ack: str | None, r: dict) -> None:
        """Raise the run request ``pin``; record the clocks to the first trace
        record and, with ``ack``, the acknowledge handshake. The request drops on
        the acknowledge rise, or ``RUN_HOLD`` clocks after the first record when
        there is no acknowledge."""
        dut = cocotb.top
        r.update(resume=None, ack0=None, ack_rise=None, ack_fall=None, ack_low_held=0)
        if ack is not None:
            r["ack0"] = self._bit(getattr(dut, ack))
        await self._drive(pin, 1)
        req = True
        n = 0
        dropped = 0
        while n < RUN_BOUND + 2 * ACK_BOUND:
            active = await self._clock()
            n += 1
            if r["resume"] is None and active:
                r["resume"] = n
            if ack is not None:
                a = self._bit(getattr(dut, ack))
                if req and r["ack_rise"] is None and a == 1:
                    r["ack_rise"] = n
                elif req and r["ack_rise"] is not None and a != 1:
                    r["ack_low_held"] += 1
                elif not req and r["ack_fall"] is None and a == 0:
                    r["ack_fall"] = n - dropped
                want_drop = r["ack_rise"] is not None
            else:
                want_drop = r["resume"] is not None and n >= r["resume"] + RUN_HOLD
            if req and want_drop:
                await self._drive(pin, 0)
                n += 1
                req = False
                dropped = n
            if not req and r["resume"] is not None and (ack is None or r["ack_fall"] is not None):
                break
        if req:
            await self._drive(pin, 0)

    async def _req_fwhalt(self, _kv: dict) -> None:
        r = self.hl["fwhalt"]
        if await self._halt_req(None, r):
            await self._run_req(PIN_PMU_RUN, PIN_RUN_ACK, r)
        r["done_clk"] = self.con.clk

    async def _req_halt(self, _kv: dict) -> None:
        r = self.hl["mpc"]
        if await self._halt_req(PIN_MPC_HALT, r, ACK_MPC_HALT):
            await self._run_req(PIN_MPC_RUN, None, r)
        r["done_clk"] = self.con.clk
        r = self.hl["pmu"]
        if await self._halt_req(PIN_PMU_HALT, r, ACK_PMU_HALT):
            await self._run_req(PIN_PMU_RUN, PIN_RUN_ACK, r)
        r["done_clk"] = self.con.clk
        dut = cocotb.top
        for v in DMI_RDATA_WALK:
            await self._drive(PIN_DMI_RDATA, v)
            await RisingEdge(dut.clk_i)
        self.logger.info(
            "INFO-DMI-UNCORE-RDATA LOG walk=%s: no consumer while dmi_uncore_enable_i=0 "
            "(port_table.adoc DMI rows); not graded",
            ",".join(f"0x{v:08x}" for v in DMI_RDATA_WALK),
        )

    async def _lane_mon(self) -> None:
        """Count the rises of the DBGLANE_BITS of ``ext_debug_bus_o``."""
        dut = cocotb.top
        prev = dict.fromkeys(self.lane_rises, "0")
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            v = dut.ext_debug_bus_o.value
            s = getattr(v, "binstr", None) or str(v)
            for name, bit in DBGLANE_BITS:
                b = s[len(s) - 1 - bit]
                if b == "1" and prev[name] != "1":
                    self.lane_rises[name] += 1
                prev[name] = b

    def _run_body(self, r: dict) -> tuple[list[str], str]:
        """Faults and text of a PMU run handshake record."""
        bad = []
        if r.get("resume") is None or r["resume"] > RUN_BOUND:
            bad.append("no retirement within RUN_BOUND of the run request")
        if r.get("ack0") != 0:
            bad.append("run ack not 0 before the request")
        if r.get("ack_rise") is None or r["ack_rise"] > ACK_BOUND:
            bad.append("run ack did not rise within ACK_BOUND")
        if r.get("ack_low_held"):
            bad.append("run ack fell while the request was held")
        if r.get("ack_fall") is None or r["ack_fall"] > ACK_BOUND:
            bad.append("run ack did not fall within ACK_BOUND of the request drop")
        body = (
            f"run_req_to_retire={r.get('resume')} ack_before={r.get('ack0')} "
            f"ack_rise={r.get('ack_rise')} ack_low_while_req={r.get('ack_low_held')} "
            f"ack_fall_after_drop={r.get('ack_fall')}"
        )
        return bad, body

    def _halt_body(self, r: dict) -> tuple[list[str], str]:
        bad = []
        held = "req_to_ack" in r
        if r.get("halt") is None:
            bad.append(f"no {HALT_IDLE} quiet clocks within {HALT_BOUND} of the request")
        elif r.get("held_active"):
            bad.append("trace records after the core went quiet")
        body = (
            f"req_to_quiet={r.get('halt')} quiet_run={HALT_IDLE} "
            f"req_hold={HALT_REQ_HOLD if held else 'na'} "
            f"active_after_quiet_to_{HOLD_IDLE}_after_{'drop' if held else 'quiet'}"
            f"={r.get('held_active')}"
        )
        return bad, body

    def _in_spin(self, r: dict) -> list[str]:
        spin = self._recs("HALTSPIN")
        if len(spin) != 1:
            return [f"{len(spin)} HALTSPIN lines"]
        if r.get("done_clk") is None or r["done_clk"] >= spin[0].clk:
            return ["the leg did not end before HALTSPIN"]
        return []

    def _chk_perf(self) -> int:
        recs = self._recs("PERF")
        if [int(rec.kv["p"]) for rec in recs] != [0, 1, 2]:
            raise AssertionError(f"CHK-PERF FAIL: {len(recs)} PERF lines, want passes 0,1,2")
        self.perf_hold = (recs[0].kv, recs[2].kv)
        recs = recs[:2]
        for rec, evs in zip(recs, PERF_EVENTS, strict=True):
            kv = {k: int(v) for k, v in rec.kv.items()}
            bad = []
            for k, ev in zip((3, 4, 5, 6), evs, strict=True):
                exp = PERF_BLOCK[ev]
                if kv[f"e{k}"] != ev or kv[f"c{k}"] != exp or kv[f"h{k}"] != 0:
                    bad.append(
                        f"mhpmcounter{k} event={kv[f'e{k}']}/{ev} "
                        f"count=0x{kv[f'h{k}']:x}_{kv[f'c{k}']:08x}/{exp}"
                    )
            body = f"pass={kv['p']} " + " ".join(
                f"c{k}:event{ev}={kv[f'c{k}']}/{PERF_BLOCK[ev]}"
                for k, ev in zip((3, 4, 5, 6), evs, strict=True)
            )
            if bad:
                raise AssertionError(f"CHK-PERF FAIL: {body}; {bad}")
            self.logger.info("CHK-PERF PASS: %s; high words 0; selectors read back", body)
        return len(recs)

    def _chk_hpm_hold(self) -> int:
        """CHK-HPM-SEL and CHK-HPM-HOLD on the third perf pass."""
        p0, p2 = ({k: int(v) for k, v in kv.items()} for kv in self.perf_hold)
        sel = tuple(p2[f"e{k}"] for k in (3, 4, 5, 6))
        want_sel = (9, 0, 11, 0)
        body = f"selectors={sel} want={want_sel} written={HPM_HOLD_EVENTS}"
        if sel != want_sel:
            raise AssertionError(f"CHK-HPM-SEL FAIL: {body}")
        self.logger.info("CHK-HPM-SEL PASS: %s", body)
        live_txt = f"pass0_mhpmcounter5_event11={p0['c5']} want={PERF_BLOCK[11]}"
        if p0["e5"] != 11 or p0["c5"] != PERF_BLOCK[11]:
            msg = f"CTRL-MISSING HPM-HOLD-LIVE: {live_txt}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-HPM-HOLD-LIVE: %s", live_txt)
        cnt = tuple(p2[f"c{k}"] for k in (3, 4, 5, 6))
        high = tuple(p2[f"h{k}"] for k in (3, 4, 5, 6))
        want = (PERF_BLOCK[9], 0, 0, 0)
        body = (
            f"mhpmcounter3..6={cnt} want={want} high={high} "
            f"hpm4=reserved hpm5=inhibited hpm6=selector_above_max"
        )
        if cnt != want or any(high):
            raise AssertionError(f"CHK-HPM-HOLD FAIL: {body}")
        self.logger.info("CHK-HPM-HOLD PASS: %s", body)
        return 2

    def _chk_fwhalt(self) -> int:
        recs = self._recs("FWHALT")
        r = self.hl["fwhalt"]
        if len(recs) != 1:
            raise AssertionError(f"CHK-FWHALT FAIL: {len(recs)} FWHALT lines")
        kv = {k: int(v) for k, v in recs[0].kv.items()}
        delta = (kv["c1"] - kv["c0"]) & _M32
        bad, body = self._halt_body(r)
        if r.get("halt") is not None:
            b2, t2 = self._run_body(r)
            bad += b2
            body += " " + t2
        if r.get("done_clk") is None or r["done_clk"] >= recs[0].clk:
            bad.append("the wake-up did not come before the FWHALT line")
        if not 0 < delta < FWHALT_MCYCLE_MAX:
            bad.append(
                f"mcycle advanced {delta} across the halt, want 1 to {FWHALT_MCYCLE_MAX - 1}"
            )
        if kv["mpmc"] != MPMC_AFTER_WAKE:
            bad.append(f"mpmc reads 0x{kv['mpmc']:x}")
        body += (
            f" mcycle_delta={delta} min=1 max={FWHALT_MCYCLE_MAX} quiet_clocks>={HALT_IDLE + HOLD_IDLE}"
            f" mpmc=0x{kv['mpmc']:x}/0x{MPMC_AFTER_WAKE:x}"
        )
        if bad:
            raise AssertionError(f"CHK-FWHALT FAIL: {body}; {bad}")
        self.logger.info("CHK-FWHALT PASS: %s", body)
        return 1

    def _chk_mpc(self) -> int:
        r = self.hl["mpc"]
        bad, body = self._halt_body(r)
        if r.get("halt") is not None and (r.get("resume") is None or r["resume"] > RUN_BOUND):
            bad.append("no retirement within RUN_BOUND of the MPC run request")
        bad += self._in_spin(r)
        body += f" run_req_to_retire={r.get('resume')} run_hold={RUN_HOLD}"
        if bad:
            raise AssertionError(f"CHK-MPC-HALT FAIL: {body}; {bad}")
        self.logger.info("CHK-MPC-HALT PASS: %s", body)
        return 1

    def _chk_pmu(self) -> int:
        r = self.hl["pmu"]
        bad, body = self._halt_body(r)
        if r.get("halt") is not None:
            b2, t2 = self._run_body(r)
            bad += b2
            body += " " + t2
        bad += self._in_spin(r)
        if bad:
            raise AssertionError(f"CHK-PMU-HALT FAIL: {body}; {bad}")
        self.logger.info("CHK-PMU-HALT PASS: %s", body)
        return 1

    def _grade(self, name: str, faults: list[str], body: str) -> list[str]:
        """Log one PASS or FAIL line; the FAIL text, or an empty list."""
        if not faults:
            self.logger.info("%s PASS: %s", name, body)
            return []
        msg = f"{name} FAIL: {body}; {faults}"
        self.logger.error(msg)
        return [msg]

    def _chk_pmp_wx(self, sy: dict[str, int]) -> int:
        """CHK-PMP-STORE-DENY and CHK-PMP-EXEC-DENY with their twins."""
        wr = [{k: int(v) for k, v in rec.kv.items()} for rec in self._recs("PMPW")]
        ex = [{k: int(v) for k, v in rec.kv.items()} for rec in self._recs("PMPE")]
        if [kv["w"] for kv in wr] != [0, 1] or [kv["x"] for kv in ex] != [0, 1]:
            raise AssertionError(
                f"CHK-PMP-STORE-DENY FAIL: {len(wr)} PMPW and {len(ex)} PMPE lines, want 2 and 2"
            )

        def cmp(kv: dict[str, int], want: dict[str, int]) -> tuple[list[str], str]:
            bad = [f"{k}=0x{kv[k]:x} want 0x{v:x}" for k, v in want.items() if kv[k] != v]
            return bad, " ".join(f"{k}=0x{v:x}" for k, v in kv.items())

        dw = self.tcfg.dw
        new = [w ^ _M32 for w in dw]
        fails: list[str] = []
        bad, body = cmp(
            wr[0],
            {
                "traps": 1,
                "mcause": MCAUSE_STORE_FAULT,
                "mscause": MSCAUSE_PMP,
                "mepc": sy["umode_store_deny"],
                "rd": dw[0],
                "dword": dw[0],
            },
        )
        fails += self._grade("CHK-PMP-STORE-DENY", bad, body)
        bad, body = cmp(
            wr[1],
            {
                "traps": 1,
                "mcause": MCAUSE_ECALL_U,
                "mepc": sy["umode_store_exit"],
                "aword": new[1],
                "dword": new[1],
            },
        )
        if wr[0]["aword"] != new[0]:
            bad.append(f"w=0 aword=0x{wr[0]['aword']:x} want 0x{new[0]:x}")
        body += f" w0_aword=0x{wr[0]['aword']:x}"
        fails += self._grade("CTRL-PMP-STORE-TWIN", bad, body)
        # pmpcfg0: entry 0 is the stub page (R, X), entry 1 the target page.
        addr1 = (sy["umode_xtgt"] >> 2) | NAPOT_4K
        want = {
            "cfg": CFG_R << 8 | CFG_RX,
            "addr1": addr1,
            "traps": 1,
            "mcause": MCAUSE_FETCH_FAULT,
            "mscause": MSCAUSE_PMP,
            "mepc": sy["umode_xtgt"],
        }
        fails += self._grade("CHK-PMP-EXEC-DENY", *cmp(ex[0], want))
        want = {
            "cfg": CFG_RX << 8 | CFG_RX,
            "addr1": addr1,
            "traps": 1,
            "mcause": MCAUSE_ECALL_U,
            "mepc": sy["umode_xtgt"],
        }
        fails += self._grade("CTRL-PMP-EXEC-TWIN", *cmp(ex[1], want))
        if fails:
            raise AssertionError("; ".join(fails))
        return 2

    def _chk_smepmp(self, sy: dict[str, int]) -> int:
        """The CHK-SMEPMP checks on the SMPA (access) and SMPC (CSR) records."""
        lw, mw, nw = self.tcfg.dw[:3]
        ld_pc, st_pc = sy["mprobe_load_pc"], sy["mprobe_store_pc"]

        def ok(v: int) -> tuple[int, ...]:
            return (v & _M32, 0, 0, 0, 0)

        def no_st(v: int) -> tuple[int, ...]:
            return (v & _M32, 1, MCAUSE_STORE_FAULT, MSCAUSE_PMP, st_pc)

        no_ld = (MPROBE_NONE, 1, MCAUSE_LOAD_FAULT, MSCAUSE_PMP, ld_pc)
        # Step: (value, traps, mcause, mscause, mepc). A load of the word after a
        # store step shows whether that store landed.
        lock = {"open_st": ok(~lw), "lock_st": no_st(lw), "lock_ld": ok(~lw)}
        edit = {"edit_st": ok(lw), "edit_ld": ok(lw)}
        mmwp = {
            "nomatch_ld": ok(nw),
            "nomatch_st": ok(~nw),
            "wp_ld": no_ld,
            "wp_st": no_st(nw),
            "wp_clr_ld": no_ld,
            "wp_rule_ld": ok(~nw),
        }
        mml = {
            "ml_open_ld": ok(mw),
            "ml_ld": no_ld,
            "ml_st": no_st(~mw),
            "ml_clr_ld": no_ld,
            "ml_mrule_ld": ok(mw),
        }
        arecs = [rec.kv for rec in self._recs("SMPA")]
        crecs = [rec.kv for rec in self._recs("SMPC")]
        steps = [kv["s"] for kv in arecs]
        csteps = [kv["s"] for kv in crecs]
        if steps != [*lock, *edit, *mmwp, *mml] or csteps != list(SMP_CSR_STEPS):
            raise AssertionError(f"CHK-SMEPMP FAIL: SMPA steps {steps}, SMPC steps {csteps}")
        acc = {kv["s"]: tuple(int(kv[k]) for k in ("v", "tr", "mc", "msc", "pc")) for kv in arecs}
        csr = {kv["s"]: {k: int(v) for k, v in kv.items() if k != "s"} for kv in crecs}
        c0 = {s: r["c0"] & 0xFF for s, r in csr.items()}
        c3 = {s: r["c3"] & 0xFF for s, r in csr.items()}
        a0 = {s: r["a0"] for s, r in csr.items()}
        sec = {s: r["sec"] for s, r in csr.items()}
        ctr = {s: r["tr"] for s, r in csr.items()}
        fails: list[str] = []

        def grade(name: str, want: dict[str, tuple[int, ...]], conds: dict[str, bool]) -> None:
            bad = [
                f"{s} want {'/'.join(f'0x{x:x}' for x in w)}"
                for s, w in want.items()
                if acc[s] != w
            ]
            bad += [text for text, good in conds.items() if not good]
            body = " ".join(f"{s}={'/'.join(f'0x{x:x}' for x in acc[s])}" for s in want)
            regs = {
                "CHK-SMEPMP-LOCK-MMODE": ("open", "lock"),
                "CHK-SMEPMP-RLB-EDIT": ("lock", "edit_cfg", "edit_addr", "rlb_clr"),
                "CHK-SMEPMP-RLB-LOCKOUT": ("lock", "edit_cfg", "edit_addr", *SMP_CSR_STEPS[4:7]),
                "CHK-SMEPMP-MMWP": ("rlb_again", "wp_set", "wp_clr", "ml_set"),
                "CHK-SMEPMP-MML": SMP_CSR_STEPS[9:],
            }[name]
            bad += [f"{s}: {ctr[s]} CSR accesses trapped" for s in regs if ctr[s]]
            body += " csr(sec/cfg0/cfg3/addr0/traps): " + " ".join(
                f"{s}=0x{sec[s]:x}/0x{c0[s]:02x}/0x{c3[s]:02x}/0x{a0[s]:08x}/{ctr[s]}" for s in regs
            )
            fails.extend(self._grade(name, bad, body.strip()))

        edited = {
            "RLB does not read 1 after the write": bool(sec["lock"] & SEC_RLB),
            "the locked pmpcfg did not take W with RLB=1": c0["edit_cfg"] == CFG_L_RW,
            "the locked pmpaddr did not change with RLB=1": a0["edit_addr"] != a0["edit_cfg"],
            "the pmpaddr was not restored with RLB=1": a0["rlb_clr"] == a0["edit_cfg"],
        }
        grade(
            "CHK-SMEPMP-LOCK-MMODE",
            lock,
            {
                "the L=0 rule is not R": c0["open"] == CFG_R,
                "the L=0 rule is not on the page": a0["open"] == ((DENY_REG >> 2) | NAPOT_4K),
                "the rule is not L,R": c0["lock"] == CFG_L_R,
            },
        )
        grade("CHK-SMEPMP-RLB-EDIT", edit, edited)
        kept = (c0["rlb_clr"], a0["rlb_clr"])
        grade(
            "CHK-SMEPMP-RLB-LOCKOUT",
            {},
            {
                "no edit of a locked rule before the lock-out": all(edited.values()),
                "RLB does not read 0 after the clear": not sec["rlb_clr"] & SEC_RLB,
                "the locked entry changed with RLB=0": (c0["locked_wr"], a0["locked_wr"]) == kept,
                "RLB set while an entry is locked": not sec["rlb_again"] & SEC_RLB,
                "the locked entry changed after the RLB write": (c0["rlb_again"], a0["rlb_again"])
                == kept,
            },
        )
        grade(
            "CHK-SMEPMP-MMWP",
            mmwp,
            {
                "MMWP reads 1 before the write": not sec["rlb_again"] & SEC_MMWP,
                "MMWP does not read 1 after the write": bool(sec["wp_set"] & SEC_MMWP),
                "MMWP cleared by a write of 0": bool(sec["wp_clr"] & SEC_MMWP),
                "MMWP cleared by the MML write": bool(sec["ml_set"] & SEC_MMWP),
            },
        )
        grade(
            "CHK-SMEPMP-MML",
            mml,
            {
                "MML reads 1 before the write": not sec["ml_rule"] & SEC_MML,
                "the rule is not R,W with L=0": c3["ml_rule"] == CFG_RW,
                "MML does not read 1 after the write": bool(sec["ml_set"] & SEC_MML),
                "MML cleared by a write of 0": bool(sec["ml_exec"] & SEC_MML),
                "the L,R,X rule write changed pmpcfg": c3["ml_exec"] == c3["ml_rule"],
                "the L,R,W rule write did not land": c3["ml_mrule"] == CFG_L_RW,
            },
        )
        if fails:
            raise AssertionError("; ".join(fails))
        return len(SMEPMP_EVIDENCE)

    def _obs_lane(self) -> None:
        self.logger.info(
            "INFO-CPU-DBGLANE LOG rises %s mpc_req_to_ack(bit%d)=%s pmu_req_to_ack(bit%d)=%s: "
            "ext_debug_bus_o bit positions of sep.sv, stated by no cited specification "
            "(port_table.adoc: 24 lanes of 16 bits; interrupts.adoc: only [367:364]); not graded",
            " ".join(f"{k}={v}" for k, v in self.lane_rises.items()),
            ACK_MPC_HALT,
            self.hl["mpc"].get("req_to_ack"),
            ACK_PMU_HALT,
            self.hl["pmu"].get("req_to_ack"),
        )

    async def _release_cells(self, bits: int) -> None:
        """Add ``bits`` to ``isa_pmp_pass`` and hold two clocks; only the added bits rise."""
        dut = cocotb.top
        self.isa_pmp_mask |= bits
        await RisingEdge(dut.clk_i)
        set_isa_pmp_pass(self.isa_pmp_mask, self.logger)
        await RisingEdge(dut.clk_i)
        await RisingEdge(dut.clk_i)

    def _recs(self, prefix: str):
        from env.sep_fw_console import ConsoleRec, parse_kv

        out = []
        for clk, text in self.con.lines:
            if text.split(" ", 1)[0] == prefix:
                out.append(ConsoleRec(clk, prefix, "LOG", parse_kv(text), text))
        return out

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.tcfg = cfg = IsaCfg.from_seed(seed)
        self.logger.info("INFO-SEED seed=%d", seed)
        for line in cfg.draw_lines():
            self.logger.info("INFO-%s", line)
        sy = load_symbols(_FW_DIR)
        need = ("isa_r1", "isa_r2", "isa_bset", "umode_stub", "trap_entry")
        need += ("umode_store", "umode_store_deny", "umode_store_exit", "umode_xtgt")
        need += ("mprobe_load_pc", "mprobe_store_pc")
        missing = [n for n in need if n not in sy]
        if missing:
            raise AssertionError(f"firmware symbol listing lacks {missing} in {_FW_DIR}")
        for name in ("umode_stub", "umode_store", "umode_xtgt"):
            if sy[name] & 0xFFF:
                raise AssertionError(f"{name} 0x{sy[name]:08x} is not 4 KiB aligned")
        self._check_image()
        dtcm = os.path.join(os.getcwd(), "sep_dtcm_isa_pmp.hex")
        patch_param_block(_DTCM_HEX, dtcm, P_MAGIC, cfg.words())
        self.sb.expected_line = _BANNER
        dut = cocotb.top
        missing = [
            p
            for p in (PIN_MPC_HALT, PIN_MPC_RUN, PIN_PMU_HALT, PIN_DMI_RDATA)
            if not hasattr(dut, p)
        ]
        if missing:
            raise AssertionError(f"tb_top lacks the halt/run ports {missing}")
        self.hl: dict[str, dict] = {"fwhalt": {}, "mpc": {}, "pmu": {}}
        self.lane_rises = dict.fromkeys((n for n, _b in DBGLANE_BITS), 0)
        self.lane_task = None
        sim = str(getattr(cocotb, "SIM_NAME", "") or "")
        ls_leg = "verilator" not in sim.lower()
        self.ls_stat = {
            "clocks": 0,
            "status_bad": 0,
            "first_bad": None,
            "b0_rises": 0,
            "b1_rises": 0,
            "b0_retired": 0,
            "b1_retired": 0,
        }
        self.ls_holds: list[tuple[int, int, int]] = []
        self.ls_open_clk = self.ls_close_clk = None
        self.ls_walk_start = self.ls_walk_end = None
        self._isa_open = Event()
        set_isa_pmp_pass(0, self.logger)
        self.con = SepFwConsole(self, graded_test=TEST)
        self.con.on_mark(self._on_mark)
        self.con.on_request("fwhalt", self._req_fwhalt)
        self.con.on_request("halt", self._req_halt)
        self.con.start()
        tasks = [cocotb.start_soon(self._trace(sy["isa_r1"], sy["isa_r2"]))]
        self.logger.info(
            "INFO-LOCKSTEP-LAYOUT LOG ctrl_width=%d bit_roles=not_stated: port_table.adoc:58 "
            "names the two controls and no bit position; the walk drives all four values",
            len(dut.lockstep_ctrl_i),
        )
        if ls_leg:
            self.required_evidence = type(self).required_evidence + ("CHK-LOCKSTEP-INERT",)
            tasks.append(cocotb.start_soon(self._lockstep_mon()))
            tasks.append(cocotb.start_soon(self._lockstep_walk()))
        else:
            self.logger.info(
                "INFO-LOCKSTEP-SKIP LOG simulator=%s: the lockstep_ctrl_i leg runs on VCS only "
                "(the Verilator build takes no cocotb write of that tb_top variable)",
                sim,
            )
        close_graded_window(self.logger)
        try:
            await self.boot_firmware(
                self.sb,
                _ITCM_HEX,
                dtcm,
                rst_vec=_ICCM_BASE >> 1,
                max_run_cycles=_MAX_RUN_CYCLES,
                no_boot_cycles=_NO_BOOT_CYCLES,
            )
        finally:
            for t in tasks:
                t.cancel()
            if self.lane_task is not None:
                self.lane_task.cancel()
            await self.con.stop()
            if ls_leg:
                dut.lockstep_ctrl_i.value = 0
        assert self.sb.fw_done and self.sb.fw_pass, "firmware did not complete with PASS"
        seeds = self.con.text_lines("SEED")
        if not seeds or f"seed=0x{seed & _M32:08x}" not in seeds[0]:
            raise AssertionError(f"firmware did not run the patched block: {seeds}")
        self.isa_pmp_mask = 0
        try:
            n = self._chk_isa(sy)
            await self._release_cells(1 << ISA_PMP_PASS_ICLS)
            n += self._chk_pmp()
            await self._release_cells(self.pmp_entry_pass)
            n += self._chk_mrac()
            await self._release_cells((1 << ISA_PMP_PASS_MRAC) | (1 << ISA_PMP_PASS_TRAP))
            n += self._chk_instret(sy)
            if ls_leg:
                n += self._chk_lockstep()
                await self._release_cells((1 << ISA_PMP_PASS_LS_BIT0) | (1 << ISA_PMP_PASS_LS_BIT1))
            self._obs_lane()
            n += self._chk_perf()
            n += self._chk_hpm_hold()
            n += self._chk_fwhalt()
            n += self._chk_mpc()
            n += self._chk_pmu()
            n += self._chk_pmp_wx(sy)
            n += self._chk_smepmp(sy)
            n += self._chk_pmp16()
        except AssertionError:
            close_graded_window(self.logger)
            set_isa_pmp_pass(0, self.logger)
            raise
        set_isa_pmp_pass(0, self.logger)
        await RisingEdge(dut.clk_i)
        self.result_pass(TEST, seed, n)
