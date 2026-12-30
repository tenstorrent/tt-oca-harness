<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. -->

# SMC coverage scope

SMC scopes coverage in two files because the two simulators scope by different
things, and the two flows answer different questions:

| File | Flow | Mechanism | Population |
| --- | --- | --- | --- |
| `smc_cov_scope.hier` | VCS signoff | `-cm_hier` / `-cm_common_hier`, generated design-unit lists | the DUT minus the bench, the CPU subtree, the library and interconnect cells and the I3C controllers; the bench's coverage collectors under `hw/sys/smc/dv/cov/sv` keep their assertions and covergroups but leave the code and toggle metrics; every other functional third-party IP stays graded |
| `../verilator/smc_cov_scope.vlt` | public CI | `coverage_off -file`, globs | what SMC owns: `hw/sys/smc/rtl/**`, `hw/sys/smc/regs/**`, the `hw/top` shells and the `cov/sv` points |

Both are applied at **compile** time. A report-time filter prunes the report
pages and still grades the whole database, so scope that has to hold must keep
the code out of the database. Edit either file then `--rebuild` --
neither is fingerprinted.

The bench, the CPU subtree and the library cells leave the VCS database, as
they do in `hw/sys/sep/dv/cov/config/vcs/sep_cov_scope.hier`. The two scopes
are not one definition, so their figures do not compare directly. SMC drops
`ocah_prim` by source path and keeps one named unit of it graded,
`prim_axi_to_axil_dw`, where SEP names the cells it drops and keeps the rest
of that library graded. SEP drops the functional third-party IP its ownership
scope lists. In SMC, functional third-party IP stays graded regardless of
authorship, because SMC tests target it by name (the DMA, the debug and trace
blocks); the I3C controllers are the exception ("Why these exclusions"). VCS
scopes by design unit or instance, and the library and interconnect cells are
instantiated at hundreds of places inside SMC's own modules where no `-tree`
reaches them, so the scope generator reads the build filelists, takes every
module, interface and program compiled from the dropped trees, and writes one
`-module` line per unit under the reason it leaves; the file is regenerated
rather than kept by hand.

The Verilator scope keeps the narrower owned-files set. Verilator's
`coverage_off` takes source-path globs only, it does not apply to a file whose
last line has no newline (which is the state of several vendored files), and
the public runner compiles the coverage-instrumented model within a fixed
time budget, so widening its population to the vendored trees is a separate
decision with a measurement of its own.

## Generators

Every `.hier` and `.el` file in this directory is generated rather than kept
by hand; the generator is not part of this repository. The facts stay here:
the class tables below and `smc_reviewed_exclusions.toml` state what each
class excludes, why, and what retires it. A reader derives the same files from
the same merged database: urg's `-dump full_exclusions`
templates carry every checksum and signature, the run's raw report
(`cov/report_raw/modinfo.txt`) marks which points are uncovered where a class
is gated on it, and the class tables say which points each class takes.
`smc_assert_exclusions.el` and `smc_tie_exclusions.el` come from the same
inputs plus urg's assertion template (`-dump full_exclusions assert`). A point
another list excludes under a checksum urg applies is left to that list; a
point whose other entry carries a stale checksum is taken here. A list
regenerated after an RTL change, the formal `smc_unreachable.el` included,
regenerates these two in the same change.

## What the numbers are

The VCS figure is the SMC DUT minus the CPU subtree and the library cells,
functional third-party IP included. Not "SMC-owned RTL coverage": say which.
The Verilator figure is SMC-owned RTL. They also differ in what a point is --
Verilator's expression family against VCS's condition, FSM and toggle -- and
Verilator 5.050 leaves some vendored files instrumented that its scope names
(the known gap below), so quote the flow with the number.

## Population

The figure `hw/sys/smc/dv/docs/SMC_FCOV.adoc` quotes is the `run_dv.py` one:
scoped by `smc_cov_scope.hier` at compile time and graded after the lists
`coverage_policy.toml` names. No other exclusion set is read or merged into
it, and an exclusion accepted on another flow argues nothing on this one.

## What each file excludes

### `smc_cov_scope.hier` (VCS)

    -tree smc_uvm_top 1        TB top's own body, children kept
    // bench                   units compiled from hw/sys/smc/dv/tb,
                               hw/sys/smc/dv/models, the dv/ trees of the
                               hw/ip blocks (the eFuse bank model and its
                               register block) and the shared VIP under
                               hw/common/dv (the AXI interface and struct
                               bridge the SYS_OUT responder binds), as SEP
                               drops efuse_bank_model
    // cpu subtree             the chipyard-generated CPU cluster, the same
                               argument SEP uses to drop sep_cpu
    // library cells           vendor/pulp-platform/common_cells, the OpenTitan
                               prim library and the OCAH ocah_prim library, by
                               source path, functional units included, except
                               prim_axi_to_axil_dw, which stays graded ("Why
                               these exclusions")
    // interconnect cells      the vendored pulp AXI, APB, AXI-Stream and OBI
                               mux, demux, crossbar and converter children;
                               the SMC fabric wrappers that instantiate them
                               stay graded, so a decode or isolation fault
                               still lands on SMC's own module
    // package                 axi_pkg, which would report an assertion row
                               with no logic behind it
    // i3c controllers         -tree ...u_smc_peripherals.u_i3ccore_wrapper: the six
                               I3C controllers and their AXI-Lite demux, a large
                               third-party block that one SMC leaf reaches and
                               that has its own bench (hw/ip/i3ccore_wrap/dv),
                               the same argument SEP uses to drop sep_cpu
    // bench coverage          begin line+cond+fsm+branch+tgl ... end around the
       collectors              sixteen units compiled from hw/sys/smc/dv/cov/sv:
                               the functional-coverage collectors the bench top
                               instantiates beside the DUT. Their code is bench
                               code, so it leaves the code and toggle metrics;
                               their assertions and covergroups stay, as the SMU
                               scope keeps its own

The `-module` lines are generated from the filelists any build writes:

    python3 tools/dv/run_dv.py --dut smc --items smoke

VCS warns `VCM-HFUFF` once per listed unit the current elaboration did not
instantiate; that is the list being a superset of one build, not an error.

### `../verilator/smc_cov_scope.vlt`

Same intent expressed over source paths. These are the patterns the file
carries, verbatim — note the absence of a `/` after the leading `*`, for the
reason under "Verilator glob matching" below:

    coverage_off -file "*hw/sys/smc/dv/tb/tb_top.sv"
    coverage_off -file "*hw/sys/smc/dv/tb/smc_tb_if.sv"
    coverage_off -file "*hw/sys/smc/dv/tb/verilator_stubs/*"
    coverage_off -file "*hw/sys/smc/dv/models/*"
    coverage_off -file "*hw/sys/smc/dv/uvm/*"
    coverage_off -file "*verilated_std.sv"
    coverage_off -file "*chipyard_generated_files/*"
    coverage_off -file "*vendor/*"
    coverage_off -file "*hw/ip/*"
    coverage_off -file "*hw/common/*"

`hw/sys/smc/dv/cov/sv/*` is **not** excluded — those files carry
the `OCAH_FCOV_COVER` points that populate the `user` metric family.

## Exclusion files

`coverage_policy.toml` beside this file names eleven `-elfile` files the report
applies, the form `hw/sys/sep/dv/cov/config/vcs/coverage_policy.toml` uses,
and a twelfth, `smc_unreachable.el`, the points a formal unreachability analysis
proves no stimulus reaches, which `hw/sys/smc/dv/docs/SMC_FCOV.adoc` describes
under "Unreachability exclusion list".
Some classes in the eleven rest on a design-engineering review recorded in
`smc_reviewed_exclusions.toml`; those have their own section below.
The first four, `smc_reviewed_field_exclusions.el`, `smc_assert_exclusions.el`
and `smc_tie_exclusions.el` are written from urg's
exclusion templates and the run's raw report (`cov/report_raw`, written without
the exclusion files). Every entry lists a point that report marks uncovered,
rows, branch arms, FSM states and transitions and assertions alike, so a
reachable point is never hidden by a pattern. That rule is a backstop rather
than the argument:
each class states a fact, and the fact has to be narrow enough that its pattern
would not have named a reachable point to begin with, so no class in these
files takes a whole state variable or a whole signal. The two toggle files are
the exception: their classes state facts about whole signals or bit windows,
and the granularity policy below says which; the rows they write still follow
the graded run. The classes argue about values, and VCS scores a condition in
every zero-time delta: C5 therefore takes no pair whose sides are separate continuous
assignments, while D1, D2 and C13 rest on registers written at one edge and assume no
combinational process runs between their updates, which no measured run contradicts. F2 takes the edges into the always_comb
default's state that no case arm of the source produces, F3 the states of an
FSM that no tied-off response lets it reach, F4 a state whose decode arm a
parameter leaves unelaborated, and F6 the edge an enable-edge load cannot
supply. A vector is read from the
report's EXPRESSION table only: below it the report scores each operand again
under its own SUB-EXPRESSION heading, and a vector uncovered for an operand is
often covered for the expression containing it, so those rows are never merged
into the parent's. The class that takes operand rows, A6, reads each
operand table as its own point, paired with its template entry within one
source line. A
branch arm is read from the table of the construct at its source line. Where
the report scores a construct as paths through several decisions, as it does
for a case statement or an else-if chain, each path is read whole: its decision
columns come from the annotated source (a ternary whose `?` opens its own line takes
its selector from the line above), it is paired with its template entry by
its column values, and it is written only when one of its own decisions is out
of reach under a class's fact, or when its decisions have no common solution
(C1). A comparison is one opaque truth value to that test. The signals a feature class holds decide condition rows the same way, operand tables included: a row is written when it is out of reach with them held and within reach with them free. A ternary operand reads as the arm its selector picks, a ternary point as its selector, which is how urg scores it, and an operand inside an arm whose selector the held signals keep at the other value is never evaluated, so every row of it is out of reach. The held signals of one module are also tried together, with each comparison over N-trace signals alone at the value P1 gives it, and a row out of reach only jointly is credited to the first class whose signals it names. A module urg reports per parameter set is keyed by that set, so a
fact can hold for one section and not another. Condition and
branch entries of one module are written as separate blocks, each under its
own metric's checksum, since urg checks a block against the metric it holds. Where a
fact turns on which term of an expression a row holds away from a tied value,
the class reads the report's term list for that expression and decides the row
from it, rather than matching the expression by name:

    urg -dir <run dir>/cov/merged.vdb -dump full_exclusions tgl+line+fsm+cond+branch -report <dir>

| File | Class | Fact |
| --- | --- | --- |
| `smc_regblock_exclusions.el` | A1 NO-STALL | a PeakRDL regblock without external registers hardwires `cpuif_req_stall_rd/wr` to zero: the stall branches and each stall sub-expression row that needs a stall input at one cannot occur. The handshake's valid-without-ready rows stay graded, since the cpuif holds a third request while two are in flight and its ready drops |
| `smc_regblock_exclusions.el` | A2 NO-ERROR | a regblock generated with "No valid address check" never sets `decoded_err`, `cpuif_wr_err` or `cpuif_rd_err`: its error branches and SLVERR responses cannot occur. `avsbus_controller.sv:1315` ORs its block's `pslverr` into its own, so that row with the block's error alone cannot occur either |
| `smc_regblock_exclusions.el` | A3 NO-READ-CHANNEL | the UART's read-channel select has no branch for the write-only register map, and `axi_lite_demux` raises a port's AR valid only when that port is selected, so that block's `arvalid` is never asserted. Its `axil_arvalid` register and `axil_ar_accept` stay low, every request is a write, and `readback_done`, `cpuif_rd_ack` and the external read ack (generated as zero) never rise: a row or branch path needing any of them high cannot occur. A row with `ar_accept` low and `aw_accept` high stays graded; the write-only map's FCR decode row for a read (`uart_16550_main_wo_reg.sv:256`) follows |
| `smc_regblock_exclusions.el` | A6 SINGLEPULSE-RETAIN | the RDL declares the field `singlepulse`, so its storage holds a written one for a single cycle and the cpuif takes no second write in that cycle, which leaves the storage at zero at every accepted write. The retain row of the write-data ternary, and each row of its retain operand that asks for the storage at one, cannot occur; this holds at any cpuif width. A W1C or plain write-only field keeps its value between writes and stays graded |
| `smc_regblock_exclusions.el` | A7 SINGLEPULSE-LOADS | PeakRDL sets a singlepulse field's `load_next` on its software-write arm and on the else arm that clears it back to zero, so the storage loads on every clock out of reset and the path of its flop that skips the load cannot occur. A field with any arm that leaves `load_next` at zero stays graded |
| `smc_regblock_exclusions.el` | A10 HW-WRITE-EVERY-CYCLE | `filter_ctrl.rdl` gives START_ADDR and END_ADDR `hw = rw` with no write enable, so PeakRDL ends each field's `always_comb` with an else arm marked `// HW Write` that sets `load_next` as the software-write arm does (`filter_ctrl_reg.sv:540-552`); the storage loads on every clock out of reset and the path of its flop that skips the load cannot occur. The detector is A7's with that arm in place of the singlepulse clear |
| `smc_regblock_exclusions.el` | B7 DFX-INPUTS-TIED | **a bench fact, not a design one.** `smc.sv:253-258` and `smc_dfx_ctrl_status_wrap.sv:40-45` pass `mem_repair_done`, `mem_repair_success`, `mbist_done` and `mbist_pass` straight to the DFX status register's sticky fields, whose `load_next` is that input, and `hw/sys/smc/dv/tb/tb_top.sv` ties all four to one in both instances because the boot sequencer waits on them. The input-low arm of each sticky field and the no-load path of its flop have no stimulus. **Bench ports that drive those inputs retire the class** |
| `smc_regblock_exclusions.el` | C1 CONTRADICTORY-PATH | urg lists every combination of an if and else-if chain's decisions as a path. PeakRDL's response logic tests `cpuif_rd_ack` and `cpuif_wr_ack` alone inside `if (cpuif_rd_ack \|\| cpuif_wr_ack)`, so the path with the OR true and both acks false needs a contradiction. A path is written only when its own decisions, over the same signals, have no common solution |
| `smc_regblock_exclusions.el` | A8 EXTERNAL-ACK-SAME-CYCLE | in `i2c_reg`, `cpu_ctrl_reg`, `uart_16550_main_reg`, `uart_16550_main_wo_reg`, `system_timer_octs_reg`, `reset_unit_reg` and `avsbus_controller_reg` the integration drives every external register's `wr_ack` and `rd_ack` from that register's `req` and direction in the same cycle (for example `i2c_core.sv:420`, `uart_core.sv:741-750`, `smc_cpu_ctrl_wrap.sv:454-462`, `avsbus_controller.sv:988-992`), and PeakRDL gates `req` and `is_external` on the same direction, so `external_pending` never sets and the stall inputs it drives hold zero: the stall rows and paths and the pending-set row cannot occur. The handshake's valid-without-ready rows stay graded |
| `smc_regblock_exclusions.el` | A9 ADDRESS-FIXED | `smc_internal_regs.sv` feeds `output_remap_reg` `{1'b0, addr[2:0]}`, and `uart_log_engine_ctrl_reg` is selected only inside its four-byte window at an eight-byte aligned base, so each block's `cpuif_addr` and `rd_mux_addr` hold zero and a row needing either nonzero cannot occur |
| `smc_regblock_exclusions.el` | C3 NO-EXTERNAL-WRITE | the main UART map's only external register, RBR, is read-only, so PeakRDL gives `external_wr_ack` a constant zero and a row needing an external write acked cannot occur |
| `smc_regblock_exclusions.el` | C4 STROBE-CARRIES-DIRECTION | PeakRDL folds the direction into the decode strobe of a read-only or write-only register and into the `req` it presents for an external one, so neither is high in the other direction. A row needing that, in the block or in `i2c_core`, `uart_core` or `avsbus_controller`, which consume those reqs, cannot occur. `avsbus_controller.sv:988-990` ANDs the AVS_CMD and AVS_READBACK reqs with `req_is_wr` and its negation, which the block latches from `pwrite` in the setup phase, and its `axi_lite_to_apb` (`:308-334`) holds `pwrite` through access, so `R_avs_cmd_wr_en` and `R_avs_readback_rd_en` carry the direction of the transfer in flight. The test rewrites each strobe, req or enable as itself and its direction and takes a row only when that makes it unsatisfiable. The strobe-and-data rows of `avsbus_controller_reg` itself stay graded: a write with a byte lane off holds its data with that lane's enable low (`avsbus_controller_reg.sv:53,63`). The same fact takes `uart_16550_main_reg.sv:1414`'s internal-write operand with the external term set, since RBR, the map's only external register, is read-only (`:262`) |
| `smc_toggle_module_exclusions.el` | T1 OPENTITAN-PORTS-ONLY | a unit that comes from OpenTitan is graded on its ports for toggle, its internals being verified upstream; every other unit the scope keeps is graded on all of its nets. Origin is the source's copyright line, not the unit's name, and the generator re-checks it. The ten units and their qualifying lines are listed below |
| `smc_xor_network_exclusions.el` | X1 XOR-NETWORK | a CRC or parity network is an XOR of four or more terms; condition coverage enumerates 2^n input combinations of a function the tests compare by its output |
| `smc_fsm_exclusions.el` | F2 DEFAULT | `avsbus_controller.cur_state` has `next_state = AVS_IDLE` as its always_comb default, which the extractor lists as an edge from every state; every state has a case arm and every arm assigns next_state, so the default never fires. `AVS_IDLE`, `AVS_SLAVE_RESYNC` and `AVS_END_LAST_SUBFRAME` assign AVS_IDLE in their own arm, reach it in the ordinary sequence, and stay graded |
| `smc_fsm_exclusions.el` | F3 TIEOFF | `smc_dfd_wrap` ties every `m_trc_axi_*` response input to zero, so `trace_axi_master` never completes a response handshake and cannot pass REQ_HANDSHAKE: the states an `aw_ready`, `w_ready` or `b_valid` is needed to enter, and the edges touching them, cannot occur. The request it issues on `valid_i` needs no response, so RESET_VALUE, REQ_HANDSHAKE and the edge between them stay graded |
| `smc_fsm_exclusions.el` | F4 PARAM-OFF | `efuse_interface_controller.efuse_reg_select` selects EFUSE_MMR_REG_MAP only when the instance has lifecycle state (`hw/ip/efuse/doc/memmap.adoc`); `smc_efuse_wrapper` sets `HAS_LC_STATE = 0`, so the arm is not elaborated and the state and its edges have no access that reaches them. `axi_lite_to_tlul` answers a zero-strobe write by itself only with `ACK_ZERO_STROBE_WRITE` set (`axi_lite_to_tlul.sv:31,152-155`); `pwm_wrap.sv:127-139` leaves it at zero, so `IDLE->AXI_B_RESP` has no arm |
| `smc_fsm_exclusions.el` | F6 ENABLE-EDGE | the bus monitor enters ST_BUS_BUSY_HIGH from its ST_BUS_BUSY_LOW arm on an idle bus, and from the monitor enable's rising edge in multi-controller mode, where the disabled branch has already parked the register at ST_BUS_FREE; ST_BUS_BUSY_STOP has no arm to ST_BUS_BUSY_HIGH and cannot be the register's value at that edge, so only an edge from there cannot occur. The edge from ST_BUS_BUSY_LOW is the ordinary sequence and stays graded |
| `smc_fsm_exclusions.el` | F7 SCL-HELD-LOW | `i2c_bus_monitor.sv:121` raises `start_det_trigger` only on a falling SDA while SCL is high on two samples, and `:106` clears the pending flag whenever SCL is low, so a target state driving `scl_d = 1'b0` holds the wired-AND SCL low for its whole duration and `start_detect_i` cannot rise in it: the fan-in override to ACQUIRE_START (`i2c_target_fsm.sv:1032`) cannot fire from the seven stretch states |
| `smc_fsm_exclusions.el` | F8 NO-INTERFERENCE | `i2c_core.sv:628-630` gates `sda_released_but_low` on `scl_sync` and the interference and arbitration-lost terms on the transmitting flag, so a state leaving `transmitting_o` at zero, or holding SCL low, makes the term identically false and the override it feeds cannot fire from it: eight target states for `->WAIT_FOR_STOP` (`i2c_target_fsm.sv:1036`). The controller's `->IDLE` override (`i2c_controller_fsm.sv:1099`) also takes `bus_timeout_i` and a failed symbol, which no state gates, so its edges stay graded. A state whose own arm assigns the same destination for another reason keeps that edge graded |
| `smc_fsm_exclusions.el` | F9 LOOP-INDEX-EXTRACTION | **a property of the extraction.** `telemetry_receiver.block_index` is a loop index local to an `always_comb` (declared `:185`, set `:189`, walked by the `for` at `:191`) with no flop behind it; the values and transitions the extractor records are sampled from that combinational loop and none is a state of the design. Only its uncovered points are written, so the sampled values it did record stay in the score |
| `smc_fsm_exclusions.el` | B4 SRAM-AUTOINIT-BYPASSED | **a bench fact, not a design one.** The CPU scratch SRAM is zeroed by a hardware sequence (`smc_4core_cpu.sv:443-476`) unless `smc_disable_sram_auto_init_i` is high, and `hw/sys/smc/dv/tb/tb_top.sv` ties it high, so MEM_ZERO_BUSY and its edges never run. **A bench that deasserts the input retires the class** |
| `smc_disabled_feature_exclusions.el` | P1 NTRACE-OFF | the DFD top instantiates the trace wrapper with `NUM_NTRACE_INST(0)` and `NTRACE_SUPPORT(0)`, and `trace_wrapper.sv` gives `Core_fuse_enable_Ntrace` a constant zero at zero instances, so every N-trace signal of the sink reads zero. A `trace_sink` row is taken only where the report's own term list shows it asking one of those signals for a value zero forbids; a row every N-trace term of which sits at zero stays graded, whatever the expression's other signals are. In `mmrs` the shared clock-disable and reset terms name other DFD blocks beside the N-trace one and stay graded, and so do the NTR sink's address decode and WARL checks: with the sink absent `NTR_SINK_BLK_IDX` equals `FUNNEL_BLK_IDX` (`mmrs.sv:252-253`), so they decode funnel accesses at offsets 0x10 to 0x1C. Five N-trace signals sit at one, not zero: `TrntrFlushTimeoutDone_ANY` resets to one (`trace_sink.sv:2295-2306`), `trntrRamModeBP_ANY` and `trntrMemModeBP_ANY` compare zero against a zero threshold with `<=` (`:1778`, `:1788`), and `trntrcoreFrameFillComplete_ANY` and its `_d1` copy read one because the write count they reduce stays at zero (`:1218`, `:1240`, `:1280-1286`). The interleave flops enable only on an N-trace term and hold zero (`:2121-2147`). With the NTR sink register block absent (`mmrs.sv:1029`), the register-derived N-trace terms, the north source flag, the flush-timeout counter and the TNIF previous grant (`tnif.sv:64-73`) follow; `mmrs.sv:694` forms `Trntrissrammode` as the negation of that absent block's zero RAM mode, so it reads one; `trace_funnel.sv:206-212` maps no N-trace core, so its N-trace pid vector is zero |
| `smc_disabled_feature_exclusions.el` | P2 SKIP-TIED-OFF | both SMC fabrics instantiate the AXI filter with `filter_skip_i` tied to zero, so the arm the filter decision takes when it is high never runs; the arm it takes when low is the one the fabrics use and stays graded |
| `smc_disabled_feature_exclusions.el` | P3 WREN-TIED | the CLA assigns twenty of its MMR hardware write-enables a constant one (`cla_counter.sv`, `core_logic_analyzer.sv`), so the enable never reads zero and the write-data ternary never takes its else arm. In the SMC's timestamp scheme 0 (`smc_dfd_wrap.sv:194`) `core_logic_analyzer.sv:260` drives the CLA timestamp's upper write enable with a constant one as well |
| `smc_disabled_feature_exclusions.el` | P4 SINGLE-SOURCE | with one trace source the two-source term of `TrRamPendPkt*WrEn` is always false and the per-way pending count stays at zero (`trace_sink.sv` pending logic), so every pending valid and enable and every south-port valid reads zero. A row is taken only where the report's term list shows it out of reach with those held at zero and within reach with them free; the pending RAM's source field is RAM content and is left free, so rows ordinary trace traffic reaches stay graded. The pending entries are flops reset to zero and written only by a pending write (`trace_sink.sv:1348-1356`, `:1443-1446`), so their source, way and address fields and the read inhibits (`:1370-1383`) never read one. The DST pending-packet read inhibit is set only under a pending write or valid (`trace_sink.sv:1369-1383`), so it holds zero too |
| `smc_disabled_feature_exclusions.el` | P5 INSTR-TYPE-CONST | `mmrs.sv:606` assigns `MmrWrInstrType` a constant zero and every DFD MMR block (CLA, DST, DST sink, funnel) latches `reg_wr_instr_type` from it alone, so neither encoding the two `instr_type` comparisons of `update_value` test is ever presented and their true rows cannot occur; the write-data ternaries that pass the type to `update_value` stay graded |
| `smc_disabled_feature_exclusions.el` | P8 WREN-TIED-ZERO | `MMR_CDbgEapStatus_F_Rsvd3116_WrEn` is its CLA write structure's field and nothing else, and the CLA gives that structure a zero default and never names the field, so the enable holds zero and the then arm of the ternary it selects is unreachable; this is the converse of P3. It is the block's only reserved-field enable that qualifies: `ClaCtrlStatus`, `ClaTimestampConfig`, `MuxSelHi`, `MuxSelLo`, `LfsrMask` and `ClaTimestampOffset` each add a `reg_write & reg_addr` term that a software write to the register asserts, and the report marks all of those arms covered. The timestamp-capture enable is its structure field alone too (`cla_mmr.sv:9707`), and scheme 0 leaves that structure at zero (`core_logic_analyzer.sv:249`); TsCapture's enable ORs a register write with a structure field the CLA never names (`cla_mmr.sv:8644`), so only the row that needs that field high is taken |
| `smc_disabled_feature_exclusions.el` | P9 DEBUG-WIDTH-64 | `core_logic_analyzer` derives `DBG_SIGNAL_CONFIG` from `DEBUG_SIGNAL_WIDTH == 128` and `smc_dfd_wrap.sv:182` passes 64, so the `cla_snapshot_mmr_hi_blk` generate that drives every snapshot `Hi` write enable is not elaborated and each holds zero. The report agrees: all sixteen `Hi` true arms are uncovered and all sixteen `Lo` true arms, assigned outside that generate, are covered |
| `smc_disabled_feature_exclusions.el` | P10 PACKET-SHORTER-THAN-BANK | each accumulator bank spans `BANK_DATA_WIDTH_IN_BYTES` bytes, 32 here (`accumulator.sv:63-67`), and the packetizer is elaborated with `PACKET_WIDTH_IN_BYTES = VLT_PACKET_WIDTH / 8`, which a 64-bit debug bus makes 10 (`VLT_HDR_WIDTH = 8 + DEBUG_SIGNAL_WIDTH/8`), so one write cannot both start at or below a bank's first byte and end past its last: `target_write_byte_boundary_crosses_bank_range` is false for the life of the design. Only the row that needs it true is taken; the `equals_range_end` and `wraparound` rows of the same condition stay graded |
| `smc_disabled_feature_exclusions.el` | P11 UART-SELF-CHECK | each UART holding register stores `~^data` beside its data, written with the valid flag and cleared with it (`uart_core.sv:226-247`, `:434-456`), and each `prim_fifo_sync_parity` stores `{~^data, data}` and guards its pointers with a redundant `prim_count`, so a valid entry always has odd parity and `~^{parity, data}` reads one only on corrupted storage. The rows that need `thr_err`, `rbr_err` or either FIFO error at one follow |
| `smc_disabled_feature_exclusions.el` | P12 BREAK-IMPLIES-FRAMING | `uart_core.sv:347` forms `allzero_err` as the framing error of an all-zero frame and stores it as `break_err` beside `framing_err` in both the FIFO (`:363-364`) and the holding register (`:401-402`), so the `rx_char_err` row with `break_err` alone cannot occur. `uart_16550_main_reg` latches the two into the sticky LSR.BI and LSR.FE on the same cycle and clears both on the same LSR read, so its `intr` row with LSR.BI alone cannot occur either |
| `smc_disabled_feature_exclusions.el` | P6 LC-STATE-OFF | `smc_efuse_wrapper` instantiates the eFuse with `HAS_LC_STATE = 0`, so the lifecycle-state arms of `efuse_interface_controller`, `efuse_shadow_regs`, `efuse_shadow_reg_access_control` and `efuse_guard` are never entered and the RMA token comparisons they hold have no access that reaches them; the fuse-sense, security-disable and image-lock terms outside those arms stay graded. The arms are named by source region (`efuse_guard.sv:150-171`, `efuse_shadow_reg_access_control.sv:102`, `efuse_shadow_regs.sv:468-526` and its lifecycle-state arms at `:609`, `:635`, `:658` and `:693`), and a region covers the operand tables of its conditions as well as their top rows. For toggle, the nets those arms alone write hold their reset or default value: the sensed lifecycle and RMA token nets of `efuse_shadow_regs` (`efuse_shadow_regs.sv:462-526,626`) and the lifecycle outputs of `efuse_guard` (`efuse_guard.sv:135,147-150,171`) |
| `smc_disabled_feature_exclusions.el` | P7 NO-ERROR-CAP | `idma_backend_wrapper` elaborates the backend with `ErrorCap = NO_ERROR_HANDLING`, whose bypass gives the legalizer's `flush_i` and `kill_i` a constant zero, so a term needing either asserted is false for the life of the design; the `r_ready_i`/`w_ready_i` backpressure rows and the software-writable `opt_tf_q.decouple_rw` branch stay graded |
| `smc_disabled_feature_exclusions.el` | P13 CLAMP-TIED | `generic_ipx_clk_rst_ctrl` forms `o_gated_func_clamp` as `i_func_clamp \| i_fuse_dis`; `smc_dfd_wrap` ties both to zero for the CLA, DST source, DST sink and funnel, and the DFD top ties both to one for the NTR sink; the trace network interface clamp is the AND of the DST inputs and the absent N-trace side's, and the MMR interface clamp the AND over every block, so both are zero. Each gated clamp is constant, and the ternary arm the other value selects in `cla_wrapper`, `trace_wrapper`, `dst_wrapper`, `tnif_wrapper` and `mmrs` cannot occur. With the NTR sink absent every block of `mmrs`' clamp vector is a zero clamp, so `clamp_hit` (`mmrs.sv:626`), which `mmr_req_ctrl` returns as `rsp_err`, is zero and `apb2mmr`'s error row that needs it cannot occur. Every `generic_ipx_clk_rst_ctrl` instance (`clk_rst_wrapper.sv:139-332`, `mmrs.sv:324-447`) takes one value for both `i_func_clamp` and `i_fuse_dis`, the NTR sink also ties its clock-disable value and control to one (`dfd_top_cla_dst_apb.sv:425-428,590-593`) so its clock-enable select is zero, and `trace_funnel.sv:248` ANDs the enabled sources with the funnel's zero clamp |
| `smc_disabled_feature_exclusions.el` | P14 JTAG-MMR-TIED | `smc_dfd_wrap` ties `i_jtag_mmr_req_vld` to zero, `mmrs` tests it directly and `mmr_req_ctrl` sets `gnt_is_jtag` from it alone, so no arm selecting the JTAG request can occur |
| `smc_disabled_feature_exclusions.el` | P15 SECURE-TM-TIED | `smc_efuse_wrapper` ties `secure_tm_i` to zero, so the secure-test-mode arms of `efuse_shadow_regs`, `efuse_shadow_reg_access_control` and `efuse_guard` cannot occur. The program-lock and read-lock arms beside them stay graded; the copy of `(sw_lock_bits[2:1] == 2'b11)` in the `secure_tm_i` arm of `efuse_shadow_reg_access_control.sv:129` is named by its region |
| `smc_disabled_feature_exclusions.el` | P16 SINK-ENABLE-CONST | the DFD top elaborates `mmrs` with `NTRACE_SUPPORT(0)` and default `TRACE_SINK_SUPPORT` and `DST_SUPPORT` of one, so `NTR_SINK_EN` is zero and `DST_SINK_EN` one, and the arm of each `if` on them that the constant does not select cannot occur. `CLA_EN`, `DST_EN` and `TRACE_SINK_SUPPORT` are one and `NTR_EN` zero (`mmrs.sv:87-92`), so each clamp and fuse term they select is read with them |
| `smc_disabled_feature_exclusions.el` | P17 ONE-TRACE-CORE | the DFD top passes the trace wrapper `NUM_CORES` as the larger of `NUM_DST_INST(1)` and `NUM_NTRACE_INST(0)`, and the wrapper passes it to the trace sink, so the then arm of `NUM_CORES > 1` cannot occur, and the south-channel frame start it guards stays at its zero default, which closes the arm that needs it (`trace_sink.sv:779`). The south write pointer is an OR over no cores (`trace_sink.sv:600-610`), so the south write way reads zero; a core's pointer never matches its own pending frame (`:911`), so the overflow-pending flop (`:872-881`) never sets; and the north way is the staged OR of each valid core's pointer, staged with the valid (`:514-540`, `:625`), so a non-zero way comes with the north write enable. `trace_network.sv:64-66,149-205` gives each `trace_hop` one core in its path and zero upstream repeaters and hops to the tail, so `num_cores_enabled` is at most one (`trace_hop.sv:104-108`) and the setup counter never leaves its target of zero (`:81-96`) |
| `smc_disabled_feature_exclusions.el` | P19 NTR-RAM-READ-TIED | the DFD top connects the trace wrapper's `trRamDataRdEn` to a constant zero, so the trace sink's `trRamDataRdEn_ANY` is zero and the N-trace RAM data read never occurs: the `InsnTraceRdEn` rows that need it high and the read-address and read-enable arms it selects (`trace_sink.sv:1673`, `:1675`, `:1679`) cannot occur |
| `smc_disabled_feature_exclusions.el` | P20 TCOUNT-SELECT-PAIRED | the I2C FSMs reload their counter by `tcount_sel` only under `load_tcount` and assign it only named values, so the case's `default` item cannot occur in either FSM; the target assigns `T_NO_DELAY` only beside `load_tcount = 0` (`i2c_target_fsm.sv:706-707`, `:1011-1012`), every reload pairing `T_SETUP_DATA` or `T_HOLD_DATA`, so its `T_NO_DELAY` item cannot occur either. The controller does reload with `T_NO_DELAY`, so that item stays graded |
| `smc_disabled_feature_exclusions.el` | P22 DFD-CONTROL-TIED | `smc_dfd_wrap.sv` ties the DFD top's `i_critical_signal_hold`, `i_dst_clk_dis` and `i_timestamp` to zero and `i_sdtrig_control` to `TRIG_TRACE_NONE`, so the warm-reset override terms of `clk_rst_wrapper`, its DST clock-disable extension, the CLA time-match event and the DST sdtrig start and stop hold zero: a row or path needing one of them high cannot occur; `dst_wrapper.sv:56` casts that constant into `trig_control_e`, so its TRIG_TRACE_ON and TRIG_TRACE_OFF comparisons (`:101-102`) never hold |
| `smc_disabled_feature_exclusions.el` | P25 SINK-WRITEBACK-TIED | `trace_sink.sv:2359-2364` gives the DST RAM-control write structure a zero default and sets only the empty and enable enables, `:2425` assigns the read-pointer-high write structure zero, and `trace_funnel.sv:330-333` tie the RAM start and limit write structures to zero, and `trace_funnel.sv:293-295` and `mmrs.sv:1375` tie the funnel's control and disable-input write structures to zero, so the stop-on-wrap, mode, active, start, limit and read-pointer-high hardware enables `dst_sink_mmr` ORs with a software write hold zero, as do `funnel_mmr`'s control, empty and disable-input enables, and each hardware-write row cannot occur |
| `smc_disabled_feature_exclusions.el` | P26 OUTPUT-FLOP-PARAM | urg reports `tt_debug_bus_mux`'s condition coverage as one section per parameter set, and each section's members agree on `DISABLE_OUTPUT_FLOP`: the L3 muxes elaborate it at 1 and the L2 and CLA muxes at 0 (`smc_dfd_wrap.sv:104`, `:160`). In each section the comparisons on the parameter (`tt_debug_bus_mux.sv:162`, `:168`) are constant, so the row needing the other value cannot occur, and at 1 the toggle-mode arm (`:169-173`) that tests it at 0 never executes. The fact is keyed by section; the branch report merges the sections, so its arms stay graded |
| `smc_disabled_feature_exclusions.el` | C5 SIGNAL-IDENTITY | the source defines one signal from another, so a row that needs them apart cannot occur. A pair is taken only where VCS cannot score it in a zero-time delta: one process writes both sides, or the condition sits in a clocked process, which samples settled values. `cla_arithmetic_compare.sv:22-26` derives `compare_equal` and `below_compare_int` in one `always_comb`, and `efuse_shadow_reg_access_control.sv:167-190` raises `write_locked_o` in the same `always_comb` only on the arm that forwards no request. In clocked processes, `uart_core.sv:139` tests `tx_enable` and `rx_enable`, which `:970-971` assign the same expression, `:235` tests `thr_rready`, which includes `thr_rvalid` (`:157,191,197`), and `system_timer_octs_core.sv:305-331` tests `credit_gen_pulse`, which includes `enable` (`:296`). Pairs whose sides are separate continuous assignments scored combinationally are not taken, since VCS scores them in the zero-time delta between the two assignments. The test rewrites the dependent signal and takes a row only when that makes it unsatisfiable |
| `smc_disabled_feature_exclusions.el` | P27 PAGE-WIDTH-BOUND | `idma_legalizer_page_splitter.sv:37-39` forms `page_addr_width` as `OffsetWidth` plus the 3-bit `max_llen_i` or 8 and clamps it at 12. `OffsetWidth` is `$clog2(StrbWidth)`, 3 on the SMC's 64-bit backend, so the width is at most 11 and the clamp arm and its condition row never occur |
| `smc_disabled_feature_exclusions.el` | P29 FIELD-MAP-LOCKS | `smc_efuse_pkg.sv:196-247` gives every field `WriteUnlock` and `ReadUnlock` save the LOCKS meta-field, which is `WriteSetOnly` under the all-ones index the lock lookups never lock (`efuse_shadow_reg_access_control.sv:113-128`, `efuse_guard.sv:152-165`), and an unmapped address reads lock zero. No address carries the write-lock or read-lock code or lock bit 3, and a set-only address is never hardware write-locked. Programming or reading a locked field stays graded, and so does the guard's lock row with no operation in flight, which VCS scores in the zero-time delta between the interface's idle flag and the lock it derives from the address |
| `smc_disabled_feature_exclusions.el` | P30 CCG-HYST-OFF | both `generic_ccg` instances set `HYST_EN` to zero (`smc_dfd_wrap.sv:82-84`, `tt_debug_bus_mux.sv:119`), so `hyst_on` is a constant zero (`generic_ccg.sv:64-65`) |
| `smc_disabled_feature_exclusions.el` | P31 OCTS-CREDIT-SPEC | **a property of the register specification.** `system_timer_octs.rdl:32-39` requires CREDIT_VAL to exceed PULSE_WIDTH, and `system_timer_octs_core.sv:349` counts a PULSE_WIDTH of zero as one, and `CreditValGreaterThanPulseWidth_A` (`:381`) states the same bound on that effective width, so CREDIT_VAL is at least two and above the pulse width. The enable only ever sets (`:108-114`), and until it does the credit counter is held at zero (`:219-221`), so the row at `:296` with the enable low and the counter at CREDIT_VAL minus one cannot occur. A pulse lasts its width (`:305-331`), a credit follows the last credit or counter reset by CREDIT_VAL cycles, a start resets the counter (`:219-221`), and CREDIT_VAL and PULSE_WIDTH change in one register write, so the row at `:316` with a credit during an active pulse cannot occur either. **A specification that admits a CREDIT_VAL at or below the pulse width retires the class** |
| `smc_disabled_feature_exclusions.el` | C6 EARLIER-ARM-TAKES | an else arm or later else-if runs only when the tests before it fail, so a row an earlier test takes is never evaluated: `smc_cpu_ctrl_wrap.sv:169` makes `reset_wdt_count` high whenever a core's `wdt_timeout_cluster_i` is low and the counter's `if` takes that reload first (`:180`); `vlt_packet_compression.sv:389` takes a timestamp packet without a grant before `:395`; `avsbus_controller.sv:564` takes a retry with a countdown above zero before `:569`; `i2c_controller_fsm.sv:762` takes `!trans_started && !scl_i` before `:766` and `:778`, and `:1055` and `:1060` take a disable mid-transaction before `:1065`; `idma_axi_read.sv:151` takes a non-last beat before `:154`; and `vlt_packet_compression.sv:451` sits inside `else if (retry_ts_packet_tx)` (`:447`), so its third term is always one. The rows are listed by their report terms in `EARLIER_ARM_ROWS` |
| `smc_disabled_feature_exclusions.el` | C7 ENUM-MEMBERS-ONLY | a variable assigned only members of its enum never takes a non-member: `efuse_shadow_regs.sv:529-588` resets the sense state to `ST_IDLE` and names one of its four members in every assignment, so the `default` item (`:581-582`) never runs; the program, read and sense requesters issue only `READ`, `PROGRAM` or `PROGRAM_READ_BACK` or the all-zero default (`efuse_program_interface.sv:140`, `efuse_read_interface.sv:131`, `efuse_shadow_regs.sv:389`), never the unused `2'b11` (`efuse_pkg.sv:179-183`) that `efuse_interface_shim.sv:514` and `:545-547` need after their `READ` test. |
| `smc_disabled_feature_exclusions.el` | C8 APB-PHASE-ORDER | `axi_lite_to_apb.sv:286,307-308,335-336` drives `penable` only with `psel` and holds the request from setup until `pready`; the local crossbar (`smc_local_xbar.sv:380-400`), `avsbus_controller.sv:315-341` and `prim_axi_lite_to_apb_single.sv:100-120` use it, `apb_demux.sv:39-40` gates `psel` and `penable` with one select, and `mmrs.sv:769` passes `psel` through the interface clamp P13 holds at zero. `apb2mmr.sv:68` raises `pready` only from `psel`, `penable` and `rsp_vld`, and `mmr_req_ctrl.sv:60-62,222-226` answers two cycles after a grant the setup phase raises at the earliest and grants nothing more meanwhile, so no response meets a setup phase. Rows needing `penable` without `psel`, `pready` without `penable`, or a setup-phase response cannot occur; `apb2mmr`'s decode-miss rows stay graded, as the crossbar forwards the whole `SMC_CLA` window (`smc_local_xbar.sv:373-378`) to the MMR blocks |
| `smc_disabled_feature_exclusions.el` | C9 W2C-PULSE | `cla_node_eap.sv:145-152` pulses `reset_eap_status_w2c` on the rising edge of an EAP status W2C bit, and the CLA loads its zero write-back on that cycle (`core_logic_analyzer.sv:464-517`, `cla_mmr.sv:4336-4337`); `mmr_req_ctrl.sv:60-62,222` grants nothing for two cycles after a grant, so no software write lands on the clearing cycle and the bit is never high two cycles running |
| `smc_disabled_feature_exclusions.el` | C10 VALID-WITH-COMMAND | `efuse_program_interface.sv:140-141` sets the request's program command and valid together and `:155,163,178,195` clear both to the all-zero default; the read and sense requesters issue only `READ`, so `efuse_interface_shim.sv:351` never sees a program command without valid |
| `smc_disabled_feature_exclusions.el` | C13 COUNTER-VALID-PAIRED | `idma_axi_write.sv:259-278,319-332` resets the write beat counter and its valid flag together, loads them together, and clears the flag in the cycle the counter steps from one to zero, so the counter is zero whenever the flag is low (`:263`). `system_timer_octs_core.sv:236-240` holds the count at zero until a start or sync load, and `:108-114` sets the sticky enable on the same edge, so `reg_running_o`'s row with the enable low and a nonzero count (`:350`) cannot occur |
| `smc_disabled_feature_exclusions.el` | C14 STROBE-MASK-NONZERO | `idma_axi_write.sv:130` shifts an all-ones first mask by an offset below the strobe width, and `:136-145` masks a first-and-last beat from its offset to its tailer, which the legalizer forms as the offset plus a burst length of at least one (`idma_generated.sv:5772-5781,5930`; zero lengths rejected at `:8649-8654`). Neither mask is zero, so the rows at `:190` and `:195` that need an empty buffer to cover it cannot occur |
| `smc_disabled_feature_exclusions.el` | C15 UNSIGNED-WRAP-DECODE | `smc_padring.sv:123-133` decodes the GPIO window with a 32-bit subtraction (`gpio_pkg::AddrWidth`) from `SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_BASE_ADDR(0)` = 0xC0003000, so an address below the base wraps to at least 0x3FFFD000 and its index is far above `NumGpioWraps` = 65; the in-window test never passes below the base |
| `smc_disabled_feature_exclusions.el` | C16 DST-READ-WRAP-BOUND | three facts hold together. The trace write master drops `ready_o` on its first request and regains it only through a response the F3 tie never gives (`trace_axi_master.sv:128-210`), so the DST read-address flop, which advances only on a write-out (`trace_sink.sv:1942-1947`), moves at most once per reset; the memory-mode start is `Trcustomramsmemlimitlow_ANY` (`:399`), the absent NTR sink's register that `mmrs.sv:1029` holds at zero (P1); and the set count is then the constant `TRC_SIZE >> 5` over the set (`:400`, `:414-422`), 64 for the 16 KB trace RAM. The flop reads only 0 or 1, so the wrap at `:1961` never sets and the rows at `:890` and `:909` that need it cannot occur. **A B response on the trace write port retires the F3 part, an NTR sink build or a writable memory-mode start the P1 part, and a trace RAM whose set count is odd the last** |
| `smc_disabled_feature_exclusions.el` | A11 APB-ACK-FIRST-ACTIVE-CYCLE | the APB cpuif raises `is_active` and `cpuif_req` on one edge (`efuse_interface_ctrl_reg.sv:46-72`), and these blocks ack every request in that cycle: `efuse_interface_ctrl_reg.sv:631,687-691` ack from the request with no stall, and `avsbus_controller_reg.sv:1055-1059,1163-1168` ack external registers from their own request (A8) and internal ones from the request. `is_active` is never high without an ack (`:68`) |
| `smc_disabled_feature_exclusions.el` | D1 SINGLE-OUTSTANDING-DEMUX | each block sits directly behind an `axi_lite_demux` with `MaxTrans(1)` (`smc_internal_regs.sv:274-823`, `smc_ip_integration.sv:227`, `smc_misc_wrap.sv:72`, `telemetry_receiver_wrap.sv:98`, `uart_log_engine_wrap.sv:134`, `i2c_wrap.sv:144`, `uart_16550.sv:170`). The demux raises AR valid only while its R FIFO is not full (`axi_lite_demux.sv:386-400`), pushed at the AR handshake and popped at R, and W valid only while its B FIFO is not full (`:305-330`), pushed at the W handshake and popped at B; the block answers R or B only after the accept that empties its AR or W holding register (`output_remap_reg.sv:80-117`). Each AR and W therefore arrives with ready high, and the AR and W valid-without-ready rows cannot occur. The write-only UART map's read channel stays A3's. That map takes no reads, and its demux's W FIFO holds an AW's select until the W is taken (`axi_lite_demux.sv:255-261`) while the B FIFO holds each W back until the previous B, so when the next AW can first arrive the block holds the previous AW and W with no response in flight (`uart_16550_main_wo_reg.sv:106-110`, stall `:223-224` never set under A8) and accepts them; its AW valid-without-ready row and the accept-with-ack rows at `:107` and `:109` cannot occur. urg scores the `( ! (axil_ar_accept \|\| axil_aw_accept) )` operand at `uart_16550_main_wo_reg.sv:109` by its inner value (its no-accept row is covered), so its row 1 is the same accept-with-ack case. Behind two or more MaxTrans-1 stages in series (filter: `smc_internal_regs.sv:263,306` and `:429,471`; log engine and its control: `uart_wrap.sv:116`, `uart_log_engine_wrap.sv:134`; UART main and DL: adding the mux at `:275` and `uart_16550.sv:161`), each stage holds the next AW until W passes it and the inner stage's AW spill adds a cycle, so the next AW reaches the block two cycles after W is taken, while a held read defers the write accept by one cycle at most (the read then sets `prev_was_rd`, and the MaxTrans-1 FIFOs keep one read and no write response in flight); their AW row cannot occur. `cpu_ctrl_reg` and `zeroer_ctrl_reg` sit behind `axi_to_axi_lite` instead, whose requests do meet a busy block, so all their handshake rows stay graded. Single-stage demux-fronted blocks that take reads keep the AW row graded, since a held read can win the arbitration the cycle the next AW arrives. **A deeper MaxTrans or a shorter chain retires the respective part** |
| `smc_disabled_feature_exclusions.el` | D2 W-FOLLOWS-AW | the same blocks take their W from a demux master port that raises W valid only once the select its AW pushed is in the W FIFO, and holds that AW valid until its handshake (`axi_lite_demux.sv:230-308`). The block keeps `awready` and `wready` equal except while it holds an AW without its W (`output_remap_reg.sv:114-117`), so a W is never taken before its AW and the `axil_awvalid && axil_wvalid` row with W alone cannot occur. Blocks behind an xbar or a filter demux stay graded: a spill register on AW after the W FIFO push could let W arrive first. `cpu_ctrl_reg` and `zeroer_ctrl_reg` stay graded as under D1, and so does the W-alone row at `uart_16550_main_wo_reg.sv:107`. |
| `smc_disabled_feature_exclusions.el` | B9 SECURITY-DISABLE-TIED | **a bench fact, not a design one.** `hw/sys/smc/dv/tb/tb_top.sv` ties `sep_security_disable_i` to zero in the SMC_DUAL instance (`:6441`) and drives it in the primary instance from `tb_sep_security_disable` (`:1454`), which is zero unless the run carries `+smc_sep_security_disable` (only `smc_efuse_security_disable_bypass_test` and `smc_sec_dis_fuse_reset_ovrd_test` do), and `smc_efuse_wrapper.sv:360` passes it unchanged to `efuse_interface_controller` and its shadow registers, so the security-disable terms of the auto-sense gate (`efuse_interface_controller.sv:739`), the shadow-register mux (`:438`) and the fuse-sense load hold zero in every other leaf. **The class holds for the SMC_DUAL instance and for the primary instance at the hook's default 0; it is retired for the primary instance only in a run that carries `+smc_sep_security_disable`** |
| `smc_disabled_feature_exclusions.el` | B8 DFD-BENCH-INPUTS-TIED | **a bench fact, not a design one.** `hw/sys/smc/dv/tb/tb_top.sv` ties `xtrigger_ss_i` to zero in both instances; it reaches the CLA crosstrigger input unchanged, so the crosstrigger edge and the timestamp load it arms hold zero. **A bench port that drives that input retires the class** |
| `smc_disabled_feature_exclusions.el` | B6 SIM-ONLY-FUSE-BYPASS | **a property of this bench and its policy, not of the design.** `efuse_shadow_regs.sv:151-205` reads `+skip_fuse_sense` in simulation-only initial blocks and `:163` ties `sim_skip_fuse_sense` to zero outside simulation; with the plusarg set the shadow registers take a preload file or zeros in place of the sensed fuse image (`:443-446`, `:485`). The SMC DV package takes no skipped fuse sense as evidence and no SMC testlist entry passes the plusarg, so the plusarg arms, the preload flag the initial block sets only with `sim_skip_fuse_sense` high (`:176-190`), and every row or branch path that needs `sim_skip_fuse_sense` high never run. **A policy change admitting the plusarg retires the class** |
| `smc_disabled_feature_exclusions.el` | B12 BANK-MODEL-NO-SLVERR | **a property of this bench, not of the design.** `smc_ip_integration.sv:145-160` answers the eFuse shim with `efuse_bank_model`, whose `efuse_bank_reg` drives `pslverr` from `cpuif_rd_err \| cpuif_wr_err` with both tied to zero (`efuse_bank_reg.sv:77,194,216-221`). No read, program or read-back returns SLVERR, so the read-back error row (`efuse_interface_shim.sv:448`) and the sense status (`:220`, `efuse_shadow_regs.sv:513`) cannot show one; the model's injected program failures corrupt the data, which the mismatch term still grades. **A bank model or macro that can return SLVERR retires the class** |
| `smc_assert_exclusions.el` | FPV-SECCM | `prim_assert_sec_cm.svh:20-22,36-40,61-62` expand `OCAH_OT_ASSERT_PRIM_COUNT_ERROR_TRIGGER_ALERT` as `$rose(<count>.err_o) \|-> ##[0:30] alert_p` on the `prim_count` that guards a FIFO pointer (`prim_fifo_sync_cnt.sv:74-115`). `prim_count.sv:142-154` raises `err_o` only when the primary and secondary counters no longer sum to all ones, `:118-123` load both from one commit, and `:79-81` tie `fpv_force`, the only other term in `cnt_q`, to `'0` outside `PrimCountFpv`, so without an injected fault the antecedent is never sampled true. The forty checks `i2c_core.sv:558-582` and `uart_16550.sv:349-360` place are excluded only while the run attempts them with no real success; every other assertion of those instances stays graded |
| `smc_tie_exclusions.el` | HIER-COPY | the scratch RAM and I3C DAT, DCT and RLT memory wires are graded on the ports of `smc_ip_integration`, where the memory macros sit (`smc_ip_integration.sv:62-64,365-366` and `:97-102,537-606`); `smc_wrapper.sv:222-227,236-239` declare the wires and `:391-401` and `:446-462` only connect `smc` to `smc_ip_integration`, `smc.sv:389-393,510-527` only pass the ports to `u_smc_cpu_wrapper` (`:786-787`) and `u_smc_peripherals` (`:974-979`), and `smc_peripherals.sv:350-367` only pass them to the I3C wrapper (`:1481-1486`), so the copies at `u_dut`, `u_smc` and `u_smc_peripherals` record the transitions of the graded port and leave the score while uncovered |
| `smc_tie_exclusions.el` | AXI-SIDEBAND-CONST | a sideband field a literal drives, each group citing its assignment: the zeroer master port (`zeroer.sv:398-421`) on `axi_mst_mux_req[1]` of the data accelerator wrap (`smc_data_accelerator_wrap.sv:233`); the iDMA legalizer's AW and AR size and user and W user (`idma_generated.sv:5884-5891,4017-4024`, `idma_axi_write.sv:306`) on `axi_mst_mux_req[0]` (`:203`); the user fields and AW size both ports tie alike on the mux output `mst_axi_req_o` (`:234-263`) and its copies `axi_in_data_accel_req_i` and `axi_to_input_mux_req.data_accel` in the input fabric (`smc_base.sv:493,725`, `smc_fabric.sv:279`, `axi_alias_remap.sv:134-171`); the log port's `axi_lite_to_axi` request literal (`smc_input_fabric.sv:255-266`, `axi_lite_to_axi.sv:39-68`) on `log_axi_req` and, cache aside, `axi_to_input_mux_req.log`; the cluster MMIO port's region and user ties and forced `CACHE_MODIFIABLE` bit (`smc_4core_cpu.sv:522-530`) on `axi_in_mmio_req_i`, `axi_mmio_port_req_prepend_id` and `axi_to_input_mux_req.mmio` (`axi_isolate.sv:365`, `smc_cpu_wrapper.sv:287`, `smc.sv:674,774`, `smc_base.sv:545`, `smc_fabric.sv:277`, `prim_axi_id_prepend_wrap.sv:36-67`); and the output fabric's user overrides `SmcSrcId`, `MmodeSrcId` and `OthersSrcId` (`smc_output_fabric.sv:265-314`, `output_remap.sv:130-143`, `prim_axi_user_override.sv:4-7`, `smc_pkg.sv:294-296`) on each remap path's user and bits [11:4] of the mux output's. The input fabric puts the literal `SmcInitiatorProt` (3'b001, `smc_pkg.sv:306`) on the prot of its JTAG, log, MMIO and data accelerator inputs (`smc_input_fabric.sv:279-295`), so all three bits are constant on each input before and after its remap, and bits [2:1] are zero on the mux output and its copies up to the local and output fabrics (`smc_fabric.sv:283-331,387`, `smc_local_fabric.sv:134,152`). Every field the source does not tie, the data accelerator control path, every response user and the mailbox request prot stay graded |
| `smc_disabled_feature_exclusions.el` | B15 ROM-LOADER-ERROR-ARMS | **a property of this bench, not of the design.** `OCAH4CORECluster_mem_swaps.sv:237-275` reads `+rom_bin64` or `+rom_hex` in a simulation-only initial block, opens the named file and loads it. Every graded SMC testlist entry passes `+rom_hex` with an image that exists (`testlists/cpu.toml`), so the arms that report a missing file (`:243`, `:259`) or no plusarg at all (`:273`) are bench misconfigurations the `$error` names, not paths of the design; the `+rom_bin64` arm stays graded, since the `holdout` production-ROM run mode passes it. **A graded entry without a ROM plusarg, or one naming a missing file, retires the class** |

A regblock whose stall is `external_pending` (it has external registers)
gets A2 only; a regblock that decodes errors gets neither. A regeneration
shows when the committed files no longer match the templates.

`smc_group_exclusions.el` is a covergroup exclusion. `-cm_hier` scopes line, condition,
FSM, toggle and branch, and `-cm_common_hier` extends it to assertions;
neither reaches a covergroup, so a covergroup declared inside RTL is graded
wherever the elaboration instantiates it. The six
`cg_bus_event_fsm_transitions` groups the chipsalliance I3C core declares in
`i3c_target_fsm.sv` therefore land in urg's GROUP score beside SMC's own
`cov/sv` covergroups even though the scope file drops the `u_i3ccore_wrapper`
tree from every code metric. `smc_group_exclusions.el` is written from urg's
group template, so the definition checksum and every instance path come from
urg. Every covergroup under `u_dut` must fall in a named class; one that does
not stops the generation.

    urg -dir <run dir>/cov/merged.vdb -dump full_exclusions group -report <dir>

| File | Class | Fact |
| --- | --- | --- |
| `smc_group_exclusions.el` | VENDORED-I3C | the I3C controllers' internals are graded by `hw/ip/i3ccore_wrap/dv`; SMC reaches them through its own fabric and grades that reach with the `cov/sv` points |

What remains in GROUP is the `u_smc_*_fcov::cg_*` set, the covergroup half of
SMC's functional coverage; the `cov/sv` cover properties are the other half
and are read under `assertion`.

### Points that stay graded

These points can occur, so no class that states a design or bench fact takes
them, and a future regeneration leaves them graded. A unit graded on its ports
(T1 to T12, with A13 and F11) or the reviewed F10 can still hold one, on the
ground of that review:

| Point | The line that makes it reachable |
| --- | --- |
| a register's software-write row with a byte lane off (`next_c = (storage & ~decoded_wr_biten) \| ...`, for example `log_engine_reg.sv:634`) | the SMC AXI agent issues one- and two-byte writes and writes with an explicit strobe (`_start_strobed_write` in `smc_sys_axi_agent.py`) |
| a write-data-with-enable-low row (`decoded_wr_data[n] & decoded_wr_biten[n]`), and a UART THR write with its data lane unstrobed (`uart_core.sv:751-753`) | the same method drives the written data on lanes whose strobe is low, and drives an empty strobe; `smc_axil_narrow_zero_strobe_write_test` does both |
| an I2C target or controller transition the closing overrides take: start detect, target disable, stop detect, bus timeout, arbitration loss, a failed symbol | `i2c_target_fsm.sv:1027-1047` and `i2c_controller_fsm.sv:1099` take them from any state; F7 and F8 name the target states that cannot see the event |
| a state's edge to the reset state that only the reset assignment makes | the block's reset in that state: `avsbus_controller.sv:393`, `efuse_interface_shim.sv:497`, `efuse_shadow_regs.sv:587`, `smc_cool_reset_wrap.sv:567-571`, `zeroer.sv:359` |
| AxUSER bits [3:0] on a net inside a T2, T7 or T8 unit that no literal drives | `smc_4core_cpu.sv:258,280`, `trace_axi_master.sv:149`, `idma_generated.sv:5923` and `idma_axi_write.sv:292` pass the field through. The nets a literal drives stay excluded: `smc_4core_cpu.sv:524-535`, `dfd_top_cla_dst_apb.sv:567,572,585`, `smc_dfd_wrap.sv:309,316`, `trace_axi_master.sv:132,214`, `idma_axi_write.sv:306` |

## Why these exclusions

The chipyard-generated CPU cluster dominates the unscoped denominator and is
reached only by the CPU-boot tests, so an unscoped headline is a statement
about a core nobody grades here -- the same reason SEP drops `sep_cpu`. The
six I3C controllers are the same case at the peripheral level: a few SMC leaves
reach them, and `hw/ip/i3ccore_wrap/dv` grades their internals. The library
cells (pulp `common_cells`, OpenTitan `prim*`, OCAH `ocah_prim`) leave by
source path, and the vendored interconnect cells (pulp AXI/APB mux, demux,
crossbar and converter children) are a parameterised library inside the
fabric; SMC's own fabric wrappers around them stay graded. Everything else
the build compiles stays graded: the vendored DMA, debug and trace blocks, and
the `hw/ip` and `hw/common` blocks SMC integrates, because SMC tests drive them
by name and their reachability from the SMC boundary is part of what this
bench claims. The Verilator public-CI scope keeps the narrower
owned-files set for the reasons above.

The path rule takes the other functional units of `ocah_prim` with the leaf
cells, so the SMC score does not show their branches. `prim_axi_to_axil_dw` is
the one named exception and stays graded, as it does in SEP. It narrows the
peripheral and CLA register ports of `smc_local_xbar`, and it marks a request
modifiable when `aw.len` or `ar.len` is zero. Both branches depend on the
request, not on a parameter, and SMC tests reach them. The `axi_dw_converter`
and `axi_to_axi_lite` inside it are interconnect cells and leave; the nets
between them belong to the primitive and stay. What checks the zero-length arm
is a 64-bit access with AxCACHE 0, which has to answer OKAY with both 32-bit
halves right:

| Port of `smc_local_xbar` | Leaf | Access |
| --- | --- | --- |
| CLA (index 4) | `smc_dfd_mmr_lane_test` | read and write of the DST sink's ScratchLo/ScratchHi pair |
| peripheral (index 3) | `smc_axil_endpoint_prot_sweep_test` | read and write-back of the 64-bit eFuse map register `I2C_I3C_ID[0]` |
| peripheral (index 3), on the SMU bench | `smu_axi_in_attribute_sweep_test` | read of VERSION_LO/VERSION_HI, read and write of two SCRATCH_COLD words |

No SMC leaf checks that access to a pair of 32-bit registers on the peripheral
port. `smc_dma_reg_byte_lane_merge_test` makes it on the DMA control port
(index 1), which does not use the primitive: `idma_frontend_wrapper` carries
the same rule inline and stays graded.

## Known gap in the Verilator scope

`coverage_off -file "*vendor/*"` drops chipsalliance/i3c-core and
lowRISC/opentitan but **not** `vendor/pulp-platform/**` or
`vendor/tenstorrent/tt-hw-debug/**`. No file pattern reaches those two trees
(`*pulp-platform/*` and `*tt-hw-debug/*` are inert), so they stay in the
denominator. Patterns that do nothing are not carried in the scope file:
config that looks like scope and does nothing is worse than a documented gap.

The SYS_OUT responder is the shared VIP slave agent, class code with no RTL to
score; only its interface instance and struct bridge sit in the TB body. VCS
has no equivalent gap: `-module` names every unit regardless of where its
source file ends.

## Verilator glob matching

`coverage_off -file` matches the path as Verilator **opened** the file, not the
absolute path it records in the generated code. The filelist is absolute, but
files reached through `+incdir+` are opened relative, so a pattern has to cover
both forms:

| Pattern | relative open | absolute open |
| --- | --- | --- |
| `*/vendor/*` | not matched | matched |
| `*vendor/*` | matched | matched |
| `*vendor*` | matched | matched |

A leading `*/` therefore scopes only half the tree and says nothing about it.
The relatively-opened half then stays fully instrumented while the build
succeeds and nothing warns. Verify a scope
change by counting `__vlCoverInsert` sites per source bucket in the generated
model, not by the build passing.

## VCS bring-up checklist

On a VCS run check that: the compile accepts `-lca -cm_common_hier`;
the committed `smc_cov_scope.hier` names every unit compiled from the dropped
trees (a unit added to a vendored tree since the file was generated would
otherwise be graded, and VCS accepts a stale scope file silently); and `u_dut`
matches
`smc_uvm_top` in every column, which is what shows assertions were scoped too.

## VCS scope behaviour

- **An include-list does not restrict instrumentation.** `+tree` leaves the
  design database unscoped; only `-tree` takes effect, and VCS accepts the
  file silently either way. Name what to drop.
- **`-cm_hier` alone does not scope assertions.** It governs line, condition,
  FSM, toggle and branch only; without `-cm_common_hier` the excluded
  hierarchy is gone from the code metrics but still graded for assertions.
- **`-cm_common_hier` needs `-lca`.** An opt-in switch, not a separate
  licence.

## Toggle granularity

A toggle class takes the granularity of its fact:

| Granularity | When | Rows |
| --- | --- | --- |
| whole signal | the fact is about the signal itself: a union view that aliases flops another view counts, a port that carries a graded net unchanged, a constant, a tie-off, a net inside a unit graded on its ports | the bit-directions of the signal the run's raw report leaves uncovered: one whole-signal row when every bit-direction is, bit or part selects with their direction otherwise |
| bit window | the fact names some bits of a signal, such as a tie-off of part of a bus | the bit-directions of the window the run leaves uncovered, written the same way |
| per bit, report-gated | the fact is about individual points, as the review classes are, which record that design engineering reviewed a point as not exercised; the SMU `MEM-MACRO` class is the precedent | each bit and direction the run's raw report leaves uncovered |

Whole signal and bit window are the granularity of the pattern a class
states, read from urg's templates. The rows written follow the graded run:
every class, whatever its pattern, writes only the bit-directions the run's raw
report leaves uncovered, so no point a leaf covers leaves the score. That is a
rule of this package, not a consequence of the facts: a unit graded on its
ports, a union view or a copied port would otherwise take covered bits too, and
they stay graded. The files therefore belong to one graded run, are
regenerated from each, and a regeneration compares them against the run it is
given. Where a fact's whole signal is uncovered the file names it in one row,
which keeps the files smaller than a per-bit listing.

The whole-signal and bit-window rows are split by scope:
`smc_toggle_module_exclusions.el` holds the rows true of every instance of a
module, one block per module, and
`smc_toggle_instance_exclusions.el` the rows true of one instance, each block
with its `ModuleName:` annotation: a unit root, the cell of one bus bit, a
module urg reports per parameter set (it takes no toggle exclusion on such a
module section), or a module only some of whose instances a fact reaches. A
module whose instances all sit inside one unit is written once, at module
scope; a module row keeps what the module's report section, the union of its
instances, leaves uncovered, and an instance that leaves more uncovered gets
the rest on an instance row. The per-bit classes stay in the file of their
category, `smc_regblock_exclusions.el` for A12 and
`smc_reviewed_field_exclusions.el` for R1 to R9. A signal belongs to the first class that names
it, in the order of the table, and a per-bit class leaves alone every bit a
whole-signal or bit-window class takes. UNION-ALIAS, EFUSE-IMAGE-COPY,
EFUSE-FIELD-MAP-CONST, VERSION-ID-CONST and ERR-SLV-CONST are design facts, as
are the constant-net classes RACL-OFF to FIELD-LOCK-CONST, and ATOP-ZERO and
PARTIAL-VECTOR the bench's; T1 to T12 grade a unit on its ports.

The two toggle scope files are written from the toggle plan and the run's raw
report, which gives the unit roots' port lists and the uncovered
bit-directions:

    urg -dir <run dir>/cov/merged.vdb -dump full_exclusions tgl+line+fsm+cond+branch -report <dir>

| Class | Scope (file) | Pattern granularity | Fact | Retired by |
| --- | --- | --- | --- | --- |
| T1 OPENTITAN-PORTS-ONLY | module | whole signal | a unit of OpenTitan origin is graded on its ports; the nets it declares inside are excluded while uncovered (the section below) | the source losing its OpenTitan origin |
| T2-DFD-PORTS-ONLY | module and instance | whole signal | the DFD wrapper (CLA, DST, trace and MMR blocks of tt-hw-debug) is graded on its ports, as design engineering reviewed: the root keeps the ports the report lists under Port Details, and its other nets and every net of every instance beneath it are excluded while uncovered | design engineering withdrawing the review of the unit |
| T3-PADRING-PORTS-ONLY | module and instance | whole signal | the GPIO pad ring (every GPIO interface, access filter and register block) is graded on its ports, as design engineering reviewed: the root keeps the ports the report lists under Port Details, and its other nets and every net of every instance beneath it are excluded while uncovered | design engineering withdrawing the review of the unit |
| T4-UART-I2C-PORTS-ONLY | module and instance | whole signal | the UART log-engine wrappers and the I2C controller, target FSM and bus monitor units is graded on its ports, as design engineering reviewed: the root keeps the ports the report lists under Port Details, and its other nets and every net of every instance beneath it are excluded while uncovered | design engineering withdrawing the review of the unit |
| T5-FILTER-PORTS-ONLY | instance | whole signal | the AXI traffic filters, their filter-control register blocks and the alias and output remap units is graded on its ports, as design engineering reviewed: the root keeps the ports the report lists under Port Details, and its other nets and every net of every instance beneath it are excluded while uncovered | design engineering withdrawing the review of the unit |
| T6-TELEMETRY-PORTS-ONLY | module and instance | whole signal | the telemetry receiver wrapper is graded on its ports, as design engineering reviewed: the root keeps the ports the report lists under Port Details, and its other nets and every net of every instance beneath it are excluded while uncovered | design engineering withdrawing the review of the unit |
| T7-CPU-PORTS-ONLY | module and instance | whole signal | the CPU wrapper and its ROM bridge is graded on its ports, as design engineering reviewed: the root keeps the ports the report lists under Port Details, and its other nets and every net of every instance beneath it are excluded while uncovered | design engineering withdrawing the review of the unit |
| T8-DMA-ZEROER-PORTS-ONLY | module and instance | whole signal | the iDMA wrapper and the zeroer is graded on its ports, as design engineering reviewed: the root keeps the ports the report lists under Port Details, and its other nets and every net of every instance beneath it are excluded while uncovered | design engineering withdrawing the review of the unit |
| T9-IP-INTEGRATION-PORTS-ONLY | module and instance | whole signal | the IP integration shell (memories, eFuse shim, I3C and PLL models it hosts) is graded on its ports, as design engineering reviewed: the root keeps the ports the report lists under Port Details, and its other nets and every net of every instance beneath it are excluded while uncovered | design engineering withdrawing the review of the unit |
| T10-CDC-SYNC-PORTS-ONLY | module and instance | whole signal | the peripheral clock-domain crossings and the synchronizer cells is graded on its ports, as design engineering reviewed: the root keeps the ports the report lists under Port Details, and its other nets and every net of every instance beneath it are excluded while uncovered | design engineering withdrawing the review of the unit |
| T11-AVS-PORTS-ONLY | instance | whole signal | the AVS bus CRC units and register block is graded on its ports, as design engineering reviewed: the root keeps the ports the report lists under Port Details, and its other nets and every net of every instance beneath it are excluded while uncovered | design engineering withdrawing the review of the unit |
| T12-FABRIC-PORTS-ONLY | instance | whole signal | the peripheral AXI-Lite crossbar and the clock-gate snoopers is graded on its ports, as design engineering reviewed: the root keeps the ports the report lists under Port Details, and its other nets and every net of every instance beneath it are excluded while uncovered | design engineering withdrawing the review of the unit |
| UNION-ALIAS | module | whole signal | `efuse_map_t` is a packed union (`smc_efuse_pkg.sv:151-155`), so urg lists the same 8192 flops under its `values`, `fields` and `locks` views; the uncovered bits of the `fields` and `locks` views of every `efuse_map_t` net are excluded and `values` carries each bit once. Source: the package; the SMU's `UNION-ALIAS` states the same fact | `efuse_map_t` ceasing to be a union |
| EFUSE-IMAGE-COPY | module | whole signal | the `values` view of a port that carries a shadow-image net unchanged: `efuse_shadow_regs.sv:716` assigns `shadow_efuse_o` from `shadow_efuse_masked`, `efuse_interface_controller.sv:716` and `:801` connect it to `shadow_regs` and `efuse_guard.shadow_regs_i`, and `smc_efuse_wrapper.sv:366`, `smc_peripherals.sv:1425`, `smc.sv:929` and `smc_wrapper.sv:288` carry the controller's `shadow_regs_o` up without logic. The image stays graded on `shadow_efuse_values`, `shadow_efuse.values`, `shadow_efuse_masked.values` and the controller's gated `shadow_regs_o.values` (`efuse_interface_controller.sv:443`) | logic between a copy and its source |
| EFUSE-FIELD-MAP-CONST | module | whole signal | `smc_efuse_wrapper.sv:403` connects `efuse_field_map_i` to the localparam `smc_efuse_pkg::EfuseFieldMap` (`smc_efuse_pkg.sv:255`) and `:404` connects `supplementary_field_map_i` to the localparam `SupplementaryFieldMap` (`smc_efuse_wrapper.sv:308`); the controller passes them on unchanged (`efuse_interface_controller.sv:732`, `:828`, `:929`); the elements only the longer supplementary map has stay at module scope, so urg warns that they are missing from the main map's parameterization; `-cm_noconst` does not prune a struct constant passed through ports. Every element of the map in the four eFuse modules that take it | a field map that is programmable or loaded from fuses |
| VERSION-ID-CONST | module | whole signal | `smc_version_id_wrap.sv` builds the version identifier from `prim_rev_cell` instances whose sources are tied to 1'b0 and 1'b1 (`prim_rev_cell.sv:13-17`), and `smc_misc_wrap.sv:154-193` copies it into the chip_config block's hardware inputs; the scope drops `prim_rev_cell`, so the constant is not pruned | a version identifier driven from anything other than tied revision cells |
| ATOP-ZERO | module; instance for a module elaborated per parameter set | whole signal | **bench scope for the inbound ports.** No initiator of this bench issues an atomic: `hw/sys/smc/dv/tb/tb_top.sv` ties AWATOP to zero on the SEP, system and JTAG ports (`:1026`, `:1079`, `:1132`), the CPU MMIO port ties it (`smc_4core_cpu.sv:523`), the iDMA legalizer (`idma_generated.sv:5924`), the zeroer (`zeroer.sv:408`) and the log engine's `axi_lite_to_axi` (`axi_lite_to_axi.sv:40-47`) issue none, and the fabrics are built without ATOP support (`smc_local_xbar.sv:185`, `smc_input_fabric.sv:404,561,595,619,653`, `smc_output_fabric.sv:242`). Every `aw.atop` field outside the ports-only units | an initiator that issues atomics, or a bench port that drives AWATOP |
| ERR-SLV-CONST | module; instance for a module elaborated per parameter set | whole signal | `axi_err_slv.sv:144-147` and `:195-203` assign `err_resp.b` and `err_resp.r` to `'0` and then set only id, resp, data (the `RespData` parameter, `64'hCA11AB1EBADCAB1E` by default, which no SMC instance overrides), last and valid, so `b.user` and `r.user` are zero and `r.data` is a constant on every net that carries the response unchanged: `err_slv_resp` in `axi_filter_wrap` (`axi_filter_wrap.sv:287-299`) and `sys_err_slv_resp` and `sep_err_slv_resp` in `smc_input_fabric` (`smc_input_fabric.sv:530-542`, `:566-578`); the error slave itself is a library cell the scope drops. The error port of the data accelerator's control demux, `dma_ctrl_demux_resp[1]` (`smc_data_accelerator_wrap.sv:86,142-154`), is the same slave. id, resp, last and valid stay graded. Reviewer: DE | an error slave that passes user or data through, or a `RespData` chosen per transaction |
| RACL-OFF | instance (`smc_toggle_instance_exclusions.el`) | whole signal | `pwm_wrap.sv:146-161` builds the PWM register top with `EnableRacl(1'b0)`, ties `racl_policies_i` to `'0` and leaves `racl_error_o` open, so `pwm_reg_top.sv:927-929` holds the role vectors at zero, `:958-960` makes the RACL hits equal the address hits and `:967-978` never raises a RACL error. The policy inputs, the role vectors and the error log fields are constant; the address hits and `request_address` stay graded. The condition row that needs a hit without a permitted hit (`:967`) goes to `smc_disabled_feature_exclusions.el` | a PWM instance with RACL enabled |
| TLUL-CONST | instance (`smc_toggle_instance_exclusions.el`) | whole signal; bit window where only some bits are fixed | the PWM's TL-UL channel comes from `axi_lite_to_tlul`, which issues one request shape: word-aligned address (`axi_lite_to_tlul.sv:86`), `a_size` 2, zero source, mask integrity and user fields (`:126-130`) and opcodes GET, PUT_FULL and PUT_PARTIAL only (`:167,207,209`), so `a_opcode[1]` is zero. The response repeats it: `tlul_adapter_reg.sv:171-182` ties param, sink and user and echoes size and source, and the integrity generators are off (`pwm_reg_top.sv:129-133`). Condition rows of `tlul_err` and `tlul_adapter_reg` that need another size, opcode or an instruction fetch go to `smc_disabled_feature_exclusions.el`; the fault-only integrity rows and every row an address or strobe value reaches stay graded | a TL-UL host that issues other sizes or opcodes, or integrity generation switched on |
| REGION-SIZE-CONST | instance (`smc_toggle_instance_exclusions.el`) | whole signal | the local base and region size fields of `smc_base_config.rdl:22-41` are read-only to software and hardware, so `smc_base_config_reg.sv:548-549` drives them as constants with no register, and `smc_base_config_wrap.sv:170`, `smc_fabric.sv:274,326`, `smc_local_fabric.sv:121` and `smc_input_fabric.sv:379` pass them on unchanged. The region end computed from them (`smc_input_fabric.sv:380`) follows the programmable base and stays graded | a writable region size |
| REMAP-LOW-BITS | instance (`smc_toggle_instance_exclusions.el`) | bit window | an alias remap translates whole pages: `smc_alias_remap_wrap.sv:88-91` fills the address bits below `AliasRemapIdxStart` (12, `smc_pkg.sv:282`) of its region bases and offsets with zero | a remap granule below 4 KiB |
| RESERVED-READ-BITS | instance (`smc_toggle_instance_exclusions.el`) | bit window | read-data bits no register field drives: the zero byte `smc_cpu_ctrl_wrap.sv:428` puts above the write-back PC, all but bits 0, 4 and 8 of `i2c_ctrl_reg` (`i2c_ctrl_reg.sv:386-392`), bits [31:4] of `pwm_ctrl_reg` (`pwm_ctrl_reg.sv:322-325`) and bits [63:56] of `smc_base_config_reg` (`smc_base_config_reg.sv:1190-1243`) | a field added at one of those positions |
| RESP-BIT0-CONST | instance (`smc_toggle_instance_exclusions.el`) | bit window | these AXI-Lite slaves answer OKAY or SLVERR only, so bit 0 of `b.resp` and `r.resp` is zero: the mailbox (`axi_lite_mailbox.sv:315,318,366-474`), the PeakRDL AXI-Lite blocks (for example `filter_ctrl_reg.sv:210-214`), the SLVERR slaves behind the disabled filters (`smc_internal_regs.sv:521-530,716-725`) and `axi_lite_to_tlul` (`:122-123,189,228`). A port behind a demux that can answer DECERR stays graded | a slave that returns EXOKAY or DECERR |
| SENSE-COMMAND-CONST | instance (`smc_toggle_instance_exclusions.el`) | whole signal; bit window where only some bits are fixed | the eFuse sense request always starts at address zero and reads one fixed length (`efuse_shadow_regs.sv:540,553-557,589`), the supplementary map issues no sense, and the program interface never sets a read word count (`efuse_program_interface.sv:146-148`); `efuse_interface_controller.sv:596,753,846-848,970` only pass those fields to the shim | a sense of part of the image |
| LOG-PORT-READ-ONLY | instance (`smc_toggle_instance_exclusions.el`) | whole signal | the log engine only fetches: `log_engine.sv:196-199,221` ties the write enable of its memory port to zero, so `axi_lite_from_mem.sv:101-114` never raises AW or W. The write channels of the fetch request on both sides of its clock crossing, and the write response, never move. The write address after the alias remap follows the remap offset and stays graded | a log engine that writes through this port |
| FIELD-LOCK-CONST | instance (`smc_toggle_instance_exclusions.el`) | bit window | every field of the supplementary eFuse map is locked by WriteUnlock and ReadUnlock (`smc_efuse_pkg.sv:303-328`), so its software lock bits stay zero and no write is setup-only; in the main map only `HARNESS_LOCKS` is WriteSetOnly (`:184`), which leaves bits [3] and [1:0] of its lock vector zero. The condition rows of `efuse_shadow_reg_access_control.sv:111` and `efuse_shadow_regs.sv:406-407` that need a setup-only write in the supplementary map go to `smc_disabled_feature_exclusions.el` | a map field with another lock kind |
| A12-REGBLOCK-FIELDS-REVIEWED | `smc_regblock_exclusions.el` | per bit, report-gated | design engineering reviewed the point as not exercised by this bench (the review section) | an enrolled leaf that covers the point, or design engineering withdrawing the review |
| R1-EFUSE-FIELDS | `smc_reviewed_field_exclusions.el` | per bit, report-gated | design engineering reviewed the point as not exercised by this bench (the review section) | an enrolled leaf that covers the point, or design engineering withdrawing the review |
| R2-FABRIC-WINDOWS | `smc_reviewed_field_exclusions.el` | per bit, report-gated | design engineering reviewed the point as not exercised by this bench (the review section) | an enrolled leaf that covers the point, or design engineering withdrawing the review |
| R3-SHELL-PASSTHROUGH | `smc_reviewed_field_exclusions.el` | per bit, report-gated | design engineering reviewed the point as not exercised by this bench (the review section) | an enrolled leaf that covers the point, or design engineering withdrawing the review |
| R4-CPU-INTERFACE | `smc_reviewed_field_exclusions.el` | per bit, report-gated | design engineering reviewed the point as not exercised by this bench (the review section) | an enrolled leaf that covers the point, or design engineering withdrawing the review |
| R5-DMA | `smc_reviewed_field_exclusions.el` | per bit, report-gated | design engineering reviewed the point as not exercised by this bench (the review section) | an enrolled leaf that covers the point, or design engineering withdrawing the review |
| R6-DFD | `smc_reviewed_field_exclusions.el` | per bit, report-gated | design engineering reviewed the point as not exercised by this bench (the review section) | an enrolled leaf that covers the point, or design engineering withdrawing the review |
| R7-MEMORY-INTERFACE | `smc_reviewed_field_exclusions.el` | per bit, report-gated | design engineering reviewed the point as not exercised by this bench (the review section) | an enrolled leaf that covers the point, or design engineering withdrawing the review |
| R8-SYNC-CELLS | `smc_reviewed_field_exclusions.el` | per bit, report-gated | design engineering reviewed the point as not exercised by this bench (the review section) | an enrolled leaf that covers the point, or design engineering withdrawing the review |
| R9-PERIPHERAL-FIELDS | `smc_reviewed_field_exclusions.el` | per bit, report-gated | design engineering reviewed the point as not exercised by this bench (the review section) | an enrolled leaf that covers the point, or design engineering withdrawing the review |
| FPV-SECCM | instance (`smc_assert_exclusions.el`) | per assertion, report-gated | a `prim_count` redundant-pointer fault check whose antecedent rises only on an injected fault (the table above); written only while the run attempts it with no real success | a fault-injection leaf that corrupts a pointer flop, or an alert path a functional stimulus can raise |
| HIER-COPY | instance (`smc_tie_exclusions.el`) | whole signal, report-gated | a pass-through copy of a scratch RAM or I3C table memory wire graded on the ports of `smc_ip_integration` (the table above); every uncovered bit-direction of the copies at `u_dut`, `u_smc` and `u_smc_peripherals` that no class above takes | logic between a copy and the graded port |
| AXI-SIDEBAND-CONST | instance (`smc_tie_exclusions.el`) | whole signal; bit window where only some bits are literal | an AXI sideband field a converter, a master or a user override assigns a literal (the table above); the uncovered bit-directions of each named field that no class above takes | a source that drives the field, or a stage that no longer passes it through |
| PARTIAL-VECTOR | module and instance | per bit, report-gated | **bench and stimulus scope.** A multi-bit payload vector with at least one bit-direction covered in the graded run: the toggled bits show the net is driven and observed on this bench, and the untoggled ones depend on the address, data or user values the enrolled leaves happen to drive, so they are a stimulus-value gap, not a connectivity or logic gap. Takes the vector's remaining uncovered bit-directions that no class above takes. Single-bit nets, vectors with no covered bit-direction, the eFuse image and vectors whose leaf name says bit identity carries meaning stay graded (below). Reviewer: DE + DV peer | a leaf that drives those values, or the vector becoming fully covered |

PARTIAL-VECTOR leaves a vector graded when its last member name, after a
PeakRDL `next`, `value`, `d` or `q`, contains one of these tokens, because
its bit identity carries meaning and an untoggled bit is a missing case rather
than a missing value: `valid`, `vld`, `ready`, `rdy`, `en`, `ena`, `enable`,
`enables`, `we`, `re`, `wen`, `ren`, `wr`, `rd` (handshakes and enables);
`strb`, `strobe`, `wmask`, `mask`, `be`, `biten` (lanes); `sel`, `select`,
`gnt`, `grant`, `req`, `ack`, `onehot`, `hit`, `pass` (selection);
`irq`, `intr`, `interrupt`, `interrupts`, `err`, `error`, `errors`, `resp`,
`status` (per-source and response codes); `prot`, `cache`, `burst`, `size`,
`len`, `qos`, `region`, `atop`, `id`, `last`, `lock`, `locks`, `cmd`,
`opcode`, `op`, `mode` (attribute and command encodings); `state`, `st`, `fsm`
(state); `clk`, `rst`, `reset`. It also leaves alone the eFuse image (`values`
views and `shadow_efuse_values`), which a patterned preload exercises, and
every vector with no covered bit-direction, which is a real gap.

Left graded, because a leaf can toggle it or no fact covers it:

- the eFuse image itself, on the four signals named under EFUSE-IMAGE-COPY:
  the eFuse image leaves sense full-width patterned images and the graded run
  covers it, so UNION-ALIAS and EFUSE-IMAGE-COPY take nothing on that run;
- scratch RAM, L1 cache and I3C DCT and DAT memory words on the shells: the
  CPU and the I3C controller write them, so firmware and an I3C leaf reach
  them;
- mailbox data, the AXI filter, alias and output remap register data and the
  CPU write-back PC: firmware writes or reads them;
- address high bits behind a demultiplexer: `axi_lite_demux.sv:229` and `:394`
  copy AW and AR to every master port, so a port's address follows every
  access the demultiplexer forwards and no window holds it;
- AxPROT, AxUSER, AxQOS and AxREGION on the inbound path: the bench drives them
  from its ports (`tb_top.sv:848-991`), and leaves vary AxPROT;
- external interrupt sources 2 to 255, which have bench pins, and every
  synchronizer cell;
- every bit-direction the run covers inside a class's pattern: the covered
  bits of the union views and image copies, and every covered net inside the
  ports-only units.

## Units graded on their ports

T1 to T12 grade a unit on its ports: the unit's own ports stay in the score
and the points inside it leave. T1 is decided from the source and is described
here; T2 to T12 are the units design engineering reviewed, in the section
below. Their toggle nets sit in the two toggle files and their line blocks and
condition rows in `smc_ports_only_exclusions.el`, each while the run leaves
it uncovered. `-cm_tgl portsonly`
applies to a whole run and cannot name one unit, and a `begin tgl(portsonly)
... end` block in `smc_cov_scope.hier` is not an option either:
`hw/sys/smu/dv/cov/config/vcs/README.md` records that VCS keeps the toggle
points of the subtrees a hierarchy file drops once a metric block is present,
and this scope drops 603 units that way. The nets are therefore excluded at
report time, which also means the effect shows up without a `--rebuild`.

A unit qualifies on the copyright line of the source the build compiles it
from, checked again whenever the file is generated. Units compiled from
`vendor/lowRISC/` are all `prim*` library cells the scope already drops, and
the lowRISC-headered files under `vendor/chipsalliance/i3c-core/` sit inside
the I3C wrapper the scope drops as a tree, so neither is named here. A child
module of a listed unit is its own unit: unless it is listed too, it keeps all
of its nets.

| Unit | Source | Copyright line |
| --- | --- | --- |
| `i2c` | `hw/ip/i2c/rtl/i2c.sv` | `Copyright lowRISC contributors (OpenTitan project).` |
| `i2c_core` | `hw/ip/i2c/rtl/i2c_core.sv` | same |
| `i2c_controller_fsm` | `hw/ip/i2c/rtl/i2c_controller_fsm.sv` | same |
| `i2c_target_fsm` | `hw/ip/i2c/rtl/i2c_target_fsm.sv` | same |
| `i2c_bus_monitor` | `hw/ip/i2c/rtl/i2c_bus_monitor.sv` | same |
| `uart_16550` | `hw/ip/uart/uart_16550/rtl/uart_16550.sv` | `Copyright lowRISC contributors.` |
| `uart_core` | `hw/ip/uart/uart_16550/rtl/uart_core.sv` | same |
| `uart_rx` | `hw/ip/uart/uart_16550/rtl/uart_rx.sv` | same |
| `uart_tx` | `hw/ip/uart/uart_16550/rtl/uart_tx.sv` | same |

A listed unit that the database does not hold contributes no entry, and the
generator names it as skipped.

    urg -dir <run dir>/cov/merged.vdb -dump full_exclusions tgl+line+fsm+cond+branch -report <dir>

## Exclusions design engineering reviewed

`smc_reviewed_exclusions.toml` records exclusions design engineering reviewed,
by category and against this tree's names: an `[[object]]` names a module or an
instance and the toggle signals, selects, line blocks, FSM points or condition
rows it covers, and a `[[unit]]` names an instance graded on its ports. Each
entry carries its class and the number of the reviewed list it comes from;
the class carries the fact, the retiring condition and the reviewer.
The manifest is resolved against urg's templates, keeping only the points the
run's raw report (`cov/report_raw/modinfo.txt`) marks uncovered: a toggle per
bit and direction, a line block by its source line, an FSM state or transition
by name and a condition row by source line and vector. Nothing a leaf covers is
waived. Like the SMU `MEM-MACRO` class the rows are therefore report-gated:
they belong to one graded run, are regenerated from each graded run, and a
regeneration compares them against the run it is given. The toggle nets of a
`[[unit]]` are planned with the toggle files' classes and gated the same way,
and an `[[object]]` leaves alone the bits a toggle-file class names. Inside a unit, a PeakRDL register
block's line and condition points take A13 and FSM points F11, so each lands
in the file of its category; a point is written once, to the first entry that
names it. The A, F and R classes land in the files of their category, the line
and condition points of the T classes in `smc_ports_only_exclusions.el` and
their toggle nets in the toggle files, all from the same plan.

| File | Class | Fact | Retired by | Reviewer |
| --- | --- | --- | --- | --- |
| `smc_regblock_exclusions.el` | A12-REGBLOCK-FIELDS-REVIEWED | design engineering reviewed these PeakRDL register-block fields and interface bits as not exercised by the SMC bench. | an enrolled leaf that covers the point, or design engineering withdrawing the review | DE + DV peer |
| `smc_regblock_exclusions.el` | A13-REGBLOCK-IN-PORTS-ONLY-UNIT | this PeakRDL register block sits inside a unit graded on its ports (a T-series class), which design engineering reviewed excluding whole; its line blocks and condition rows are excluded while uncovered, and its toggle nets go with the unit's. | an enrolled leaf that covers the point, or design engineering withdrawing the review of the enclosing unit | DE + DV peer |
| `smc_fsm_exclusions.el` | F10-FSM-REVIEWED | design engineering reviewed these FSM states and transitions as not exercised by the SMC bench. | an enrolled leaf that covers the point, or design engineering withdrawing the review | DE + DV peer |
| `smc_fsm_exclusions.el` | F11-FSM-IN-PORTS-ONLY-UNIT | this FSM sits inside a unit graded on its ports (a T-series class), which design engineering reviewed excluding whole; its states and transitions are excluded while uncovered. | an enrolled leaf that covers the point, or design engineering withdrawing the review of the enclosing unit | DE + DV peer |
| toggle files, `smc_ports_only_exclusions.el` | T2-DFD-PORTS-ONLY | the DFD wrapper (CLA, DST, trace and MMR blocks of tt-hw-debug) is graded on its ports: design engineering reviewed excluding the instance whole, and here its own ports stay graded, so the SMC's connection to it is still measured, while every net inside it and every instance beneath it is excluded while uncovered: toggle, line blocks and condition rows alike. | design engineering withdrawing the review of the unit, after which every net inside it is graded; a leaf that covers one of its points drops that point at the next regeneration | DE + DV peer |
| toggle files, `smc_ports_only_exclusions.el` | T3-PADRING-PORTS-ONLY | the GPIO pad ring (every GPIO interface, access filter and register block) is graded on its ports: design engineering reviewed excluding the instance whole, and here its own ports stay graded, so the SMC's connection to it is still measured, while every net inside it and every instance beneath it is excluded while uncovered: toggle, line blocks and condition rows alike. | design engineering withdrawing the review of the unit, after which every net inside it is graded; a leaf that covers one of its points drops that point at the next regeneration | DE + DV peer |
| toggle files, `smc_ports_only_exclusions.el` | T4-UART-I2C-PORTS-ONLY | the UART log-engine wrappers and the I2C controller, target FSM and bus monitor units is graded on its ports: design engineering reviewed excluding the instance whole, and here its own ports stay graded, so the SMC's connection to it is still measured, while every net inside it and every instance beneath it is excluded while uncovered: toggle, line blocks and condition rows alike. | design engineering withdrawing the review of the unit, after which every net inside it is graded; a leaf that covers one of its points drops that point at the next regeneration | DE + DV peer |
| toggle files, `smc_ports_only_exclusions.el` | T5-FILTER-PORTS-ONLY | the AXI traffic filters, their filter-control register blocks and the alias and output remap units is graded on its ports: design engineering reviewed excluding the instance whole, and here its own ports stay graded, so the SMC's connection to it is still measured, while every net inside it and every instance beneath it is excluded while uncovered: toggle, line blocks and condition rows alike. | design engineering withdrawing the review of the unit, after which every net inside it is graded; a leaf that covers one of its points drops that point at the next regeneration | DE + DV peer |
| toggle files, `smc_ports_only_exclusions.el` | T6-TELEMETRY-PORTS-ONLY | the telemetry receiver wrapper is graded on its ports: design engineering reviewed excluding the instance whole, and here its own ports stay graded, so the SMC's connection to it is still measured, while every net inside it and every instance beneath it is excluded while uncovered: toggle, line blocks and condition rows alike. | design engineering withdrawing the review of the unit, after which every net inside it is graded; a leaf that covers one of its points drops that point at the next regeneration | DE + DV peer |
| toggle files, `smc_ports_only_exclusions.el` | T7-CPU-PORTS-ONLY | the CPU wrapper and its ROM bridge is graded on its ports: design engineering reviewed excluding the instance whole, and here its own ports stay graded, so the SMC's connection to it is still measured, while every net inside it and every instance beneath it is excluded while uncovered: toggle, line blocks and condition rows alike. | design engineering withdrawing the review of the unit, after which every net inside it is graded; a leaf that covers one of its points drops that point at the next regeneration | DE + DV peer |
| toggle files, `smc_ports_only_exclusions.el` | T8-DMA-ZEROER-PORTS-ONLY | the iDMA wrapper and the zeroer is graded on its ports: design engineering reviewed excluding the instance whole, and here its own ports stay graded, so the SMC's connection to it is still measured, while every net inside it and every instance beneath it is excluded while uncovered: toggle, line blocks and condition rows alike. | design engineering withdrawing the review of the unit, after which every net inside it is graded; a leaf that covers one of its points drops that point at the next regeneration | DE + DV peer |
| toggle files, `smc_ports_only_exclusions.el` | T9-IP-INTEGRATION-PORTS-ONLY | the IP integration shell (memories, eFuse shim, I3C and PLL models it hosts) is graded on its ports: design engineering reviewed excluding the instance whole, and here its own ports stay graded, so the SMC's connection to it is still measured, while every net inside it and every instance beneath it is excluded while uncovered: toggle, line blocks and condition rows alike. | design engineering withdrawing the review of the unit, after which every net inside it is graded; a leaf that covers one of its points drops that point at the next regeneration | DE + DV peer |
| toggle files, `smc_ports_only_exclusions.el` | T10-CDC-SYNC-PORTS-ONLY | the peripheral clock-domain crossings and the synchronizer cells is graded on its ports: design engineering reviewed excluding the instance whole, and here its own ports stay graded, so the SMC's connection to it is still measured, while every net inside it and every instance beneath it is excluded while uncovered: toggle, line blocks and condition rows alike. | design engineering withdrawing the review of the unit, after which every net inside it is graded; a leaf that covers one of its points drops that point at the next regeneration | DE + DV peer |
| toggle files, `smc_ports_only_exclusions.el` | T11-AVS-PORTS-ONLY | the AVS bus CRC units and register block is graded on its ports: design engineering reviewed excluding the instance whole, and here its own ports stay graded, so the SMC's connection to it is still measured, while every net inside it and every instance beneath it is excluded while uncovered: toggle, line blocks and condition rows alike. | design engineering withdrawing the review of the unit, after which every net inside it is graded; a leaf that covers one of its points drops that point at the next regeneration | DE + DV peer |
| toggle files, `smc_ports_only_exclusions.el` | T12-FABRIC-PORTS-ONLY | the peripheral AXI-Lite crossbar and the clock-gate snoopers is graded on its ports: design engineering reviewed excluding the instance whole, and here its own ports stay graded, so the SMC's connection to it is still measured, while every net inside it and every instance beneath it is excluded while uncovered: toggle, line blocks and condition rows alike. | design engineering withdrawing the review of the unit, after which every net inside it is graded; a leaf that covers one of its points drops that point at the next regeneration | DE + DV peer |
| `smc_reviewed_field_exclusions.el` | R1-EFUSE-FIELDS | design engineering reviewed these eFuse image and field-map bits as not exercised by the SMC bench. | an enrolled leaf that covers the point, or design engineering withdrawing the review | DE + DV peer |
| `smc_reviewed_field_exclusions.el` | R2-FABRIC-WINDOWS | design engineering reviewed these fabric, filter and remap window and configuration bits as not exercised by the SMC bench. | an enrolled leaf that covers the point, or design engineering withdrawing the review | DE + DV peer |
| `smc_reviewed_field_exclusions.el` | R3-SHELL-PASSTHROUGH | design engineering reviewed these pass-through ports of the SMC hierarchy shells as not exercised by the SMC bench. | an enrolled leaf that covers the point, or design engineering withdrawing the review | DE + DV peer |
| `smc_reviewed_field_exclusions.el` | R4-CPU-INTERFACE | design engineering reviewed these CPU wrapper interface bits as not exercised by the SMC bench. | an enrolled leaf that covers the point, or design engineering withdrawing the review | DE + DV peer |
| `smc_reviewed_field_exclusions.el` | R5-DMA | design engineering reviewed these iDMA and zeroer bits as not exercised by the SMC bench. | an enrolled leaf that covers the point, or design engineering withdrawing the review | DE + DV peer |
| `smc_reviewed_field_exclusions.el` | R6-DFD | design engineering reviewed these debug and trace bits as not exercised by the SMC bench. | an enrolled leaf that covers the point, or design engineering withdrawing the review | DE + DV peer |
| `smc_reviewed_field_exclusions.el` | R7-MEMORY-INTERFACE | design engineering reviewed these memory interface words as not exercised by the SMC bench. | an enrolled leaf that covers the point, or design engineering withdrawing the review | DE + DV peer |
| `smc_reviewed_field_exclusions.el` | R8-SYNC-CELLS | design engineering reviewed these synchronizer-cell nets as not exercised by the SMC bench. | an enrolled leaf that covers the point, or design engineering withdrawing the review | DE + DV peer |
| `smc_reviewed_field_exclusions.el` | R9-PERIPHERAL-FIELDS | design engineering reviewed these peripheral (UART, I2C, GPIO, telemetry, mailbox, timer) bits as not exercised by the SMC bench. | an enrolled leaf that covers the point, or design engineering withdrawing the review | DE + DV peer |

    urg -dir <run dir>/cov/merged.vdb -dump full_exclusions tgl+line+fsm+cond+branch -report <dir>

### Exclusions that rest on what the tests do

The classes below exclude points that no line of the RTL holds constant. Their
ground is that this bench does not exercise the point, that the stimulus does
not vary the value, or that the net copies one graded elsewhere. A test can
reach many of them. Counts are uncovered toggle bit-directions, FSM rows for
F10, in the graded run:

| Class | Ground | Held |
| --- | --- | --- |
| PARTIAL-VECTOR | stimulus gap | 48,636 |
| HIER-COPY | pass-through copy | 13,817 |
| R3-SHELL-PASSTHROUGH | pass-through, reviewed | 2,253 |
| R2-FABRIC-WINDOWS | not exercised, reviewed | 8,964 |
| R4-CPU-INTERFACE | not exercised, reviewed | 7,997 |
| R9-PERIPHERAL-FIELDS | not exercised, reviewed | 5,959 |
| A12-REGBLOCK-FIELDS-REVIEWED | not exercised, reviewed | 5,513 |
| R5-DMA | not exercised, reviewed | 988 |
| R1-EFUSE-FIELDS | not exercised, reviewed | 150 |
| R6-DFD | not exercised, reviewed | 122 |
| R7-MEMORY-INTERFACE | not exercised, reviewed | 24 |
| R8-SYNC-CELLS | not exercised, reviewed | 0 |
| F10-FSM-REVIEWED | not exercised, reviewed | 264 rows |

Together they hold 94,423 toggle bit-directions. The same database graded
without them gives 92.13 toggle and 68.25 FSM, against 97.04 and 96.41 with
them. T1 to T12 are not in this table: they grade a unit on its ports, which
is a scope decision.
