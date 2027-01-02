<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. -->

# SMU VCS coverage scope

`smu_wrapper_cov_scope.hier` is passed to VCS at compile time as `-cm_hier`
plus `-cm_common_hier` (`[coverage.vcs]` in `smu_sim_cfg.toml`), so what it
drops never enters the coverage database. The file is generated from the
build filelists; its contents are not fingerprinted and VCS accepts a stale
file silently, so a build that changes the filelists needs a regenerated file
and `--rebuild`. Any build produces the filelists the generator reads:

```
python3 tools/dv/run_dv.py --dut smu --items smoke
```

## Generators

Every `.hier` and `.el` file in this directory is generated, and the
generators are not part of the open tree. The facts stay here: the class tables below state what each class
excludes, why, and what retires it. A reader without the companion derives
the same files from the same merged database: urg's `-dump full_exclusions`
templates carry every checksum and signature, the run's raw report
(`cov/report_raw/modinfo.txt`) marks which points are uncovered where a class
is gated on it, and the class tables say which points each class takes.

## The rule

The scope follows the rule `hw/sys/smc/dv/cov/config/vcs/smc_cov_scope.hier`
applies: the bench and the library and interconnect cells leave the database,
a block graded on a bench of its own leaves as an instance tree, and the rest
stays graded. `hw/sys/sep/dv/cov/config/vcs/sep_cov_scope.hier` is a different
definition: it names the `ocah_prim` cells it drops and keeps the others
graded, where SMC and SMU drop `ocah_prim` by source path, except
`prim_axi_to_axil_dw`.

| Drop | Form | Why |
|---|---|---|
| TB top's own body | `-tree smu_wrapper_uvm_top 1` | testbench code; its children are named below or stay |
| `u_dut.u_smu.u_smc`, `u_dut.u_smu.u_sep_dtp_wrap.u_dtp`, `u_dut.u_smu.u_sep_dtp_wrap.gen_sep.u_sep` | `-tree` | SMC, DTP and SEP are graded on their own benches (`hw/sys/smc/dv`, `hw/sys/dtp/dv`, `hw/sys/sep/dv`); grading them here attributes their holes to SMU, the argument SMC uses to drop its I3C controllers |
| `u_dut.u_smc_ip_integration`, `u_dut.u_sep_ip_integration` | `-tree` | adopter-side collateral of SMC and SEP, owned by those packages |
| `u_axi_out_bridge`, `u_axi_out_cut`, `u_axi_out_if` | `-tree` | bench-side AXI egress glue carrying the outbound port to the bench slave |
| bench units (every unit compiled from a `dv/` directory: testbench tops, models, VIP and the `hw/common/dv/shims` wire models such as the open-drain cross-trigger wire) | `-module` | testbench code, wherever the bench instantiates it; no DUT source lives under `dv/`. A bench stand-in named like the product cell it replaces is listed once, as the product |
| library cells (pulp `common_cells`, OpenTitan `prim*`, OCAH `ocah_prim`) | `-module` | dropped by source path, as the SMC scope does. `ocah_prim` holds functional units beside its leaf cells, and their branches leave the SMU score too. `prim_axi_to_axil_dw` is not listed, because the SMC scope keeps it graded; its instances are all inside the SMC and SEP trees, which this scope drops whole, so it adds nothing to the SMU figure |
| interconnect cells (vendored pulp AXI, APB, AXI-Stream, OBI) | `-module` | the pulp `axi_xbar` inside `smu_axi_xbar` and the `axi_iw_converter` ID adapters; `smu_axi_xbar`, which configures and wraps them, stays graded, so a decode fault lands on SMU's own module |
| `axi_pkg` | `-module` | a package, which would report an assertion row with no logic behind it |
| `cov/sv` monitors | `-module` inside `begin line+cond+fsm+branch+tgl` | bench code for the code and toggle metrics; outside that block they stay in the assertion metric, which carries their `cover property` points, and their covergroups are outside `-cm_hier` altogether |

The `-module` lines are generated because VCS scopes by design unit or
instance and a library cell is instantiated where no `-tree` reaches it. VCS
warns `VCM-HFUFF` once per listed unit the elaboration did not instantiate;
that is the list being a superset of one build, not an error.

What stays graded is the SMU's own logic: `hw/top/smu_wrapper.sv`,
`hw/sys/smu/rtl/smu.sv`, `smu_axi_xbar.sv` and any other unit instantiated under `u_smu` outside the three subsystem trees.
urg's `hierarchy.txt` for a finished run is the check: at the top it lists
`u_dut` and the `cov/sv` monitors and nothing else, and under `u_dut` it lists
`u_smu` and, below it, only those units.

## Two populations

`../verilator/smu_wrapper_cov_scope.vlt` keeps a narrower set: it turns
coverage off for `hw/sys/smu/rtl/*` as well, so the public Verilator figure
is the wrapper and the `cov/sv` points, while the VCS figure is the SMU block
under the rule above. Verilator's `coverage_off` takes source-path globs
only, and the public runner compiles the coverage-instrumented model in a
fixed time budget, so widening its population is a separate decision with a
measurement of its own. Quote the flow with the number.

## Toggle on every net

Toggle covers every net of the units the scope keeps, in both directions, as
on the SMC scope. `-cm_tgl portsonly` is not used: with `u_smu` graded the
kept population is not one wiring module, and `smu.sv` and
`smu_axi_xbar.sv` hold the region registers, address decode and ID
remapping whose internal nets a ports-only count would hide. SMC grades a
unit of OpenTitan origin on its ports only, at report time; no unit the SMU
scope keeps is of OpenTitan origin (the OpenTitan units in the build are
library cells above or sit inside the SEP and SMC trees), so there is no such
file here.

`-cm_noconst` and `-cm_seqnoconst` drop nets a constant drives from the toggle
population, so a port tied off is not a hole; the DTP scope sets the same two
options.

## Port toggle exclusions

`smu_wrapper.sv` is wiring: three instances, no assign, no process, no
generate. Every port is a point-to-point connection to a subsystem port, so
the wrapper's ports are graded per field, with the fields below left out
through
`smu_wrapper_toggle_exclusions.el` (`-elfile`, named by the policy's
`[[native_files]]`). The file is written from urg's `-dump full_exclusions
tgl` template of the merged database, so the module checksum and every field
signature come from urg.

| Class | Fields | Why they are not the wrapper's to toggle | Retired by |
|---|---|---|---|
| `AXI-USER` | `aw/ar.user[11:4]` and `w/r/b.user` on both crossbar ports | nothing reads these bits. AxUSER[3:0] is the source ID the SEP and SMC filters compare, so it stays graded; AxUSER[11:4] is reserved and the filters ignore it, and WUSER, BUSER and RUSER carry no defined attribute (`doc/integrator/src/smu-composition.adoc` 237-240). The crossbar (`smu_axi_xbar.sv` 105-136) and the ID converters (`sep_dtp_wrap.sv` 772-818) copy the words beside the channel. Traffic from outside the SMU can move these bits, so the ground is that no unit reads them | a filter that compares the group ID, or a specification that gives one of these bits a meaning |
| `UNION-ALIAS` | `smc_shadow_regs_o.fields.*`, except the lock and spare-tail fields | `efuse_map_t` is a packed union (`smc_efuse_pkg.sv` 151-155); urg lists the same 2048 bits under three views, and `values` stays graded and carries every bit once | `efuse_map_t` ceasing to be a union |
| `SEP-OWNED` | `sep_cpu_trace_o` trap cause [4:2] and address bit 0, and `sep_lockstep_*` | `smu.sv` only routes them between `u_sep_dtp_wrap` and its ports (755, 919-922). `sep_tcm_ecc_cpu_trap_test` compares the exact trap cause on the SEP bench, address bit 0 is constant because the program counter is halfword aligned (`el2_dec.sv` 601), and the lockstep pair is inert unless the SEP CPU is built with `RV_LOCKSTEP_ENABLE` (`sep_cpu.sv` 483-493) | SMU logic that consumes one of them, or a build with `RV_LOCKSTEP_ENABLE` |
| `REGISTER-WIDTH` | `sep_region_size_o[55:32]` | `sep_cpu_ctrl` SEP_REGION_SIZE carries its size in [31:0] and has no field in [63:32], so the port's upper bits are zero-extension; `smu_toggle_exclusions.el` takes the same bits of `smu`'s port | SEP_REGION_SIZE.size widening past bit 31 |
| `REGISTER-FIXED` | `sep_region_size_o[31:0]` | `sep_cpu_ctrl` SEP_REGION_SIZE.size is read-only (`sw = r`, `hw = r`) at `0x0100_0000` (`sep_cpu_ctrl.rdl`; `hw/sys/sep/doc/fabric.adoc`, "Address Remapping"), so the field's bits are a constant; `smu_toggle_exclusions.el` takes the same bits of `smu`'s port | SEP_REGION_SIZE.size becoming software-writable |

Everything else on the port list is graded per field, both directions, and a
field that stays uncovered is a stimulus gap for a leaf on this bench.

## Block exclusions

`smu_toggle_exclusions.el` (`-elfile`, named by the policy's `[[native_files]]`)
leaves out toggle points of `smu`, `smu_wrapper`, `smu_axi_xbar` and
`sep_dtp_wrap`, each for a stated fact. The file is written from urg's `-dump full_exclusions` templates of the merged
database and the run's raw report, so every checksum and signature comes from
urg:

```
urg -dir <run dir>/cov/merged.vdb -dump full_exclusions tgl+line+cond+branch -report <dir>
```

The file is generated from an `all` run, the coverage set: a point `all`
leaves uncovered is uncovered in `hosted` too, so the file holds for both.
An entry of the `sep_dtp_wrap` section and of the second `smu` section names
only what the raw report marks uncovered. The records of the older sections can
hold covered bits too. A new entry is formed this way: a toggle field wholly
uncovered is excluded whole, otherwise each uncovered range in the direction
the report marks missing, clipped to the bits a class names (and, where a
class names a direction for a bit window, only that direction); a partly
uncovered multi-dimensional range is written index by index, as are the
declared bits a report's "Other bits of" row stands for, and a class that
names a bit window leaves such a range graded; a condition row or branch arm
is taken only where the report says Not Covered, and a line block only where
the report covers none of its first line's statements. Fields
`smu_wrapper_toggle_exclusions.el` already names are skipped.

Records that name a signal or condition their module no longer has were removed
by hand, without a regeneration. The design moved the object to `sep_dtp_wrap`,
renamed it or removed it. `BENCH-NO-ECC-INJECTION` has no record left.
`UNION-ALIAS` has no record in this file either: its records are in
`smu_wrapper_toggle_exclusions.el`. Two signals have no record in either file
and stay graded. `smu_lc_sigint_fail_closed_test` raises `lc_sigint_err_o`.
Most bits of `lsio_interface_select_o` follow pad enables that software programs
(`smc_padring.sv` 285-513).

The table below states the facts of the first three sections of the file. The
`sep_dtp_wrap` section and the second `smu` section have their own table under
"SEP and DTP wrapper records". The lockstep record of the first `smu` section
is `LOCKSTEP-ABSENT`, which that table states.

| Class | Fact | Retired by |
|---|---|---|
| `MEM-MACRO` | data, mask, strobe, parity and ECC words of the SMC and SEP RAM, ROM and TCM interfaces. `smu.sv` connects each such port of `u_smc` and `u_sep_dtp_wrap` straight to its own port, `smu_wrapper.sv` connects that to `hw/top/smc_ip_integration.sv` or `hw/top/sep_ip_integration.sv`, where the macros are, and no SMU logic reads or writes the words. That is the whole ground: this record names no test that grades the words | an SMU process that reads or drives these words, or the macros moving under `u_smu` |
| `MEM-MACRO-CONTROL` | address, request, enable, write-enable, mode and handshake fields of the SMC and SEP RAM, ROM and TCM interfaces. `smu.sv` connects each interface whole between `u_smc` or `u_sep_dtp_wrap` and its own port (681-692, 707-708, 730-736, 892-916), `smu_wrapper.sv` carries it whole to the macros in `hw/top/smc_ip_integration.sv` and `hw/top/sep_ip_integration.sv`, and no SMU logic reads or drives a field. The bits left open record which rows the owning CPU, Adams Bridge, PKA, Key Manager, I3C or trace controller touched. The pass-through is the whole ground: this record names no test that grades the fields | an SMU process on one of these interfaces, or a macro moving under `u_smu` |
| `AXSIZE-BUS-WIDTH` | AxSIZE[2] of the AXI4 channels. Every AXI4 channel in scope carries a 64-bit data bus (`smu_axi_xbar_pkg.sv` 30, the `smc_pkg` and `sep_pkg` channel types), and the AXI4 specification does not allow a transfer size wider than the data bus, so AxSIZE is at or below 3 on every valid request. The specification does not constrain the value on an idle channel | an AXI4 channel wider than 64 bits |
| `SEP-OTP-DBG-TIED` | the SMC and SEP OTP bridge terms of the SEP debug-disable vector, `sep_dbg_disable` in `sep_dtp_wrap`; `sep_lifecycle_ctrl.sv` (274-275, 295-296) assigns both 1'b0; the records are in the `sep_dtp_wrap` and second `smu` sections | `sep_lifecycle_ctrl` driving either term from the lifecycle state |
| `EXT-TRNG-STREAM-TIED` | the external TRNG AXI-stream requests into the SEP. `hw/top/sep_ip_integration.sv` (721) assigns every stream '{default: '0}, so tdata, tstrb and tvalid are constant in this integration | an integration shell that connects an external TRNG stream source |
| `SEP-DEBUG-LANES` | constant bits of the external debug bus in `smu`, whose lower half is the SEP debug bus. `sep.sv` (1326-1408) packs literal zeros in bits [351:336] (1346) and [223:208] (1383), and bit 304 is bit 0 of the program counter, which is halfword aligned (`el2_dec.sv` 601). `smu.sv` (564-567) only concatenates the bus under the adopter's bits. The other bits are the ECC event bits [367:364] of the SEP debug bus (`sep.sv` 1334-1338). The SMU only passes the bus on to the SMC debug mux. The SEP bench reads these four bits and compares them with the expected event, for CPU accesses in `sep_tcm_ecc_cpu_trap_test` and for DMA reads in `sep_tcm_dma_aperture_ecc_test` (`hw/sys/sep/dv/testlists/memory.toml`) | SMU logic that reads a SEP debug lane |
| `JTAG2AXI-FIXED` | AXI attributes the DTP JTAG bridges drive as constants: AxID 0, AxLEN 0, INCR, AxLOCK 0, AxCACHE 4'b0010, AxPROT 3'b000, AxQOS and AxREGION 0 (`jtag_dmi2axi.sv` 27-28, 244-248; `tdr2axi.sv` 245-289; `axi_lite_to_axi.sv` 39-67), and the ID 0 that comes back in the response. `sep_dtp_wrap.sv` connects each bridge straight to its target port (476-481), and `dtp.sv` (531-589) overrides neither AxPROT nor AxCACHE. Only the bits those constants hold at 0 are taken | a JTAG bridge that programs any of these attributes |
| `AXI-USER` | AXI user bits that nothing reads. AxUSER[3:0] is the source ID the SEP and SMC inbound and outbound filters compare (`sep_system_peripherals.sv` 424-434, 505-515; `smc_input_fabric.sv` 490-500; `smc_output_fabric.sv` 425-435), so it stays graded on every AR and AW channel but one: the JTAG bridge's, whose user word is a constant 0 (`axi_lite_to_axi.sv` 39-67). AxUSER[11:4] is reserved and the filters ignore it (`doc/integrator/src/smu-composition.adoc` 237-240): [7:4] is a group ID whose compare is off in all four filters, and [11:8] reaches no filter input (`axi_filter_wrap.sv` 173-174, 200-201). WUSER, BUSER and RUSER carry no defined attribute and no filter takes them. The pulp crossbar and the ID converters copy the words beside the channel (`smu_axi_xbar.sv` 105-136, `sep_dtp_wrap.sv` 772-818). Traffic from outside the SMU can move these bits, so the ground is that no unit reads them, not that they are constant | a filter that compares the group ID, or a specification that gives one of these bits a meaning |
| `AXI-DATA` | AXI and AXI-Lite write data, write strobe and read data words. The SMU decodes addresses and converts ids but passes the data path through untouched, so the bits measure the payload the SMC, SEP, DTP and bench masters chose. `smu.sv` connects each channel whole between `u_smc`, `u_sep_dtp_wrap` and its own ports (603-618, 834-849, 898-899, 908-909, 917-918), and `smu_wrapper.sv` carries the external channels whole to the integration shells (572-573, 580-581, 608-609, 614-615, 636-637). The pass-through is the whole ground: this record names no test that grades the words | an SMU unit that inspects or rewrites data or strobe |
| `RTL-CONSTANT` | the SEP SPI pad fields `sep_io_pkg::ot_spi_pad_map` (`sep_io_pkg.sv` 79-97) assigns a constant: enable 1, txd[7:4] 0, `dqs_oe_n` and `dqs_ie_n` 1, `dq_oe_n`[7:4] and `dq_ie_n`[7:4] 1, and the three `mem_rebar` pads 0. `sep_dtp_wrap.sv` (837-854) computes them from that function and drives each `sep_spi_*` net of `smu`; `-cm_noconst` does not see through the function call, so the nets stay in the toggle population | `ot_spi_pad_map` driving one of these fields from a register or a port |
| `UNION-ALIAS` | the `fields` view of the packed-union eFuse shadow map, in `smu_wrapper_toggle_exclusions.el` only; `values` stays graded | `efuse_map_t` ceasing to be a union |
| `SEP-OWNED` | CPU trace bits `smu.sv` (919) only routes. Trap cause bits [4:2] move with the interrupt and access-fault traps whose exact cause `sep_tcm_ecc_cpu_trap_test` compares on the trace port (`hw/sys/sep/dv/testlists/memory.toml`), and address bit 0 is constant because the program counter is halfword aligned (`el2_dec.sv` 601) | SMU logic that consumes the trace |
| `REGISTER-WIDTH` | bits [55:32] of `smu`'s `sep_region_size_o`: `sep_cpu_ctrl` SEP_REGION_SIZE carries its size in [31:0] and has no field in [63:32], so the 56-bit port is that field zero-extended, and `smu.sv` hands the crossbar only [31:0] | SEP_REGION_SIZE.size widening past bit 31 |
| `REGISTER-FIXED` | bits [31:0] of `smu`'s `sep_region_size_o`: `sep_cpu_ctrl` SEP_REGION_SIZE.size is read-only at `0x0100_0000` (`sep_cpu_ctrl.rdl`; `hw/sys/sep/doc/fabric.adoc`, "Address Remapping"), so the field is a constant, and so is the crossbar's `sep_region_size_i`, which `smu.sv` feeds from those bits. `smc_region_size_o` of `smu` and `smu_wrapper` and `smc_region_size_i` of the crossbar: `smc_base_config` REGION_SIZE.size is read-only at `0x0100_0000` (`smc_base_config.rdl`: "16MB (0x100_0000), fixed"), so every bit is a constant | SEP_REGION_SIZE.size or the SMC REGION_SIZE.size becoming software-writable |
| `ATOP-DISABLED` | `smu_axi_xbar.sv` (107) builds the crossbar with `ATOPs(1'b0)` and `tb_wrapper_top.sv` ties the inbound AWATOP to 0; takes every `aw.atop` field | a crossbar built with ATOPs enabled |
| `FIXED-OUTBOUND-ATTRIBUTES` | AxQOS, AxLOCK, AxBURST[1] and AxPROT[2] on the outbound path, and AxREGION on its SMC part, which no SMC initiator moves. The CPU's MMIO port has AxQOS 0, AxLOCK 0 and INCR (`OCAH4CORECluster_Queue1_AXI4BundleARW.sv` 124) and AxREGION 0 (`smc_4core_cpu.sv` 522, 526); the zeroer drives constants (`zeroer.sv` 402-424); the iDMA frontend zeroes every option but INCR and AxCACHE (`idma_generated.sv` 30969, 30987-30991); the log port and the JTAG bridge leave them 0 (`axi_lite_to_axi.sv` 39-67). The SMC input fabric sets AxPROT to 3'b001 for all of them (`smc_input_fabric.sv` 279-294, `smc_pkg.sv` 306), and the output fabric rewrites bit 1 only (`smc_output_fabric.sv` 134-135, 278-279). SEP traffic past the crossbar holds the same bits at 0 (SEP-INITIATOR-FIXED) | an initiator on the outbound path that programs any of these attributes |
| `SEP-INITIATOR-FIXED` | AXI attributes every SEP initiator on these ports drives as constants. Only the load/store unit, the debug module's system bus and the secure DMA reach the outbound and SMC paths (`sep_local_axi_xbar_pkg.sv` 139-145), and the SEP external and eFuse shim targets get nothing else either: the inbound port is routed there, but the address rule of the SMU crossbar sends it only addresses inside the 16 MiB SEP aperture (`smu_axi_xbar.sv` 69-79), which the inbound remap moves to 0x1000_0000 (`sep_system_peripherals.sv` 550-562). The remap passes an address outside its window through unchanged (`axi_window_remap.sv` 52-53), so it is the crossbar rule alone that keeps inbound traffic off these two targets. The load/store unit issues AxLEN 0, INCR, AxLOCK 0, AxQOS 0, AxPROT 3'b001 and an ID below four (`el2_lsu_bus_buffer.sv` 213, 878-904), the system bus the same with ID 0 (`el2_dbg.sv` 797-828), and the DMA AxPROT 3'b001 (`sep_dma_wrap.sv` 85, 293-297) with FIXED and zero AxLEN, AxLOCK, AxQOS and ID (`axi_lite_to_axi.sv` 39-67). The crossbar puts an initiator index of at most 3 in ID bits [5:3]. So AxLEN, AxLOCK, AxQOS, AxBURST[1], AxPROT[2:1] and ID bits 2 and 5 cannot move; the outbound path sets AxPROT[1] from address bit 55 (`sep_system_peripherals.sv` 380-381) and it stays graded there | a SEP initiator that issues bursts, locks, QoS, non-secure or instruction accesses, or IDs of four or more |
| `OUTBOUND-FIXED-ATTRIBUTES` | AxQOS, AxLOCK, AxBURST[1] and AxPROT[2] on the crossbar's `ext_out` port and the boundary past it, which carry only SMC and SEP traffic (`smu_axi_xbar_pkg.sv` 128-133). No SMC initiator moves them: the CPU's MMIO port has AxQOS 0, AxLOCK 0 and INCR (`OCAH4CORECluster_Queue1_AXI4BundleARW.sv` 124), the zeroer drives constants (`zeroer.sv` 402-424), the iDMA frontend zeroes every option but INCR and AxCACHE (`idma_generated.sv` 30969, 30987-30991), the log port and the JTAG bridge leave them 0 (`axi_lite_to_axi.sv` 39-67), and the SMC input fabric sets AxPROT to 3'b001 (`smc_input_fabric.sv` 279-294). Every SEP initiator holds them at 0 too (SEP-INITIATOR-FIXED). AxPROT[1] follows address bit 55 (`smc_output_fabric.sv` 134-135, `sep_system_peripherals.sv` 380-381) and stays graded | an initiator on the outbound path that programs any of these attributes |
| `DECERR-SLAVE-RESPONSE` | the response code of the SEP external aperture and the external TRNG window. `hw/top/sep_ip_integration.sv` (709-719, 729-743) terminates both in DECERR slaves, and `axi_err_slv.sv` (146, 197-198), which `prim_axi_lite_err_slv` wraps, drives the code as a constant, so its bits never move | an integration that connects a peripheral to either port |
| `SEP-EXTERNAL-WINDOW` | address bits [31:30] of the SEP external aperture. The local crossbar sends only addresses above the eFuse shim window and below 0x4000_0000 there (`sep_local_axi_xbar.sv` 202-208), so both bits stay 0. Bit 29 rises with the first request and falls on a reset of the `axi_cut` in front of the port (`sep.sv` 494-509), and stays graded | a local crossbar rule that widens the external aperture |
| `TRNG-WINDOW` | address bits 31, 30, 29, [27:24], 22, 21, 19, 18, 17 and 15 of the external TRNG window. The crypto interconnect sends only single-beat accesses to 0x1091_7000-0x1091_7FFF to that port (`sep_crypto_pkg.sv` 110-111), so the bits that are 0 in the window base never move. The bits that are 1 rise with the first request and fall on a reset of the `axi_cut` in front of the port (`sep_crypto_axi_interconnect.sv` 959-975), and stay graded | a TRNG window that moves or grows past 4 KiB |
| `EFUSE-COMMAND-LENGTH` | bits [5:1] and [12:8] of the SMC fuse-command word count, which is 13 bits wide to count the harness map and the largest supplementary region (`smc_efuse_pkg.sv` 99-101, 110). The read interface asks for one word (`efuse_read_interface.sv` 143), the program interface leaves the count at 0 (`efuse_program_interface.sv` 73, 146-161) and the sense asks for the 64 harness words plus the 128 words of the example supplementary region that `smu_wrapper` enables by default, 192 words (`efuse_shadow_regs.sv` 554-555; `smu_wrapper.sv` 46; `smc_supplementary_fuse_example_pkg.sv` 15), so only bits 0, 6 and 7 move | a fuse-command source that asks for another word count |
| `ID-REMAP-TABLE` | ID bits [5:4] on the SEP and SMC inbound ports past the crossbar's ID width converters. Each converter is built for 16 unique slave-port IDs (`sep_dtp_wrap.sv` 775, 799), so it remaps through `axi_id_remap`, which drives the 4-bit table index zero-extended to the 6-bit port (`axi_id_remap.sv` 131, 198-200) | a converter built for more than 16 unique IDs |
| `SEP-EXTERNAL-ID` | ID bit 2 on the SEP external aperture port. The SEP local crossbar prepends the initiator index above a 3-bit initiator ID (`sep_local_axi_xbar_pkg.sv` 22, 32, 139-145); the load/store unit's ID is a bus-buffer entry index below four (`el2_lsu_bus_buffer.sv` 213), and the system bus and the DMA send ID 0 (`el2_dbg.sv` 797-828, `axi_lite_to_axi.sv` 39-67) | an initiator of the external aperture with IDs of four or more |
| `ZEROER-WRITE-ONLY` | read ID bit 3 on the SMC's outbound path. That bit is the index the data accelerator mux prepends (`smc_data_accelerator_wrap.sv` 249-279; the zeroer is 1, `smc_pkg.sv` 339), the other input-fabric ports zero-extend their IDs into it (`smc_input_fabric.sv` 187-265), and the zeroer never issues a read (`zeroer.sv` 415-425) | a data accelerator at index 1 that reads |
| `EFUSE-SHIM-CSR-OKAY` | bit 0 of the response code of the SMC and SEP eFuse bank-control ports. The eFuse interface shim answers each from its register block (`efuse_interface_shim.sv` 82-111), which reports OKAY or SLVERR (`efuse_shim_ctrl_reg.sv` 209-213), so bit 0 is 0; bit 1 rises on an access past the register and stays graded | a shim that answers DECERR or EXOKAY |
| `EFUSE-SHIM-DEBUG` | bits 3, 4 and 12 of the eFuse shim debug bus (`efuse_interface_shim.sv` 577-584). Bit 3 is the top bit of the read state, whose six states (160-167) never set it; bits 4 and 12 are the read and write init-cycle counters' error outputs, which `prim_count` raises only when its redundant counters disagree (124-142, 289-307), a fault this bench does not inject | a read state machine with more than eight states, or counter fault injection |
| `DTP-CSR-OFFSET` | address bits 13, 15, 30 and 31 of the DTP CSR port. `smc_peripherals.sv` (762-789) subtracts the window base from the address and registers the result, so the port holds 0 or an offset inside the 4 KiB window (`smc_window_pkg.sv` 20). The same fact holds for bits 12, 14 and [29:16], which this list does not take: the report shows them uncovered and they stay graded | a DTP window of more than 8 KiB, or a rebase other than the window base |
| `OTP-BRIDGE-DEPTH` | the AW, W and AR ready of the SMC and SEP OTP JTAG bridge ports. Each is the spill-register ready of the eFuse wrapper's access-control demux (`smc_efuse_wrapper.sv` 232-248, `sep_efuse_wrapper.sv` 306-322: every channel spilled into two slots), which falls only with both slots full, and the bridge sends no new request before the previous response is back (`tdr2axi.sv` 245-282 with MaxRequests 1; `axi_lite_from_mem.sv`) | an OTP bridge that keeps more than one request in flight |
| `BENCH-NO-ECC-INJECTION` | bench scope: `smc_ras_o.cluster_ded`, a registered OR of the SMC cluster's uncorrectable ECC flags (`smc_4core_cpu.sv` 191-196); this bench cannot corrupt a cluster memory word | an ECC injection path such as the SMC bench's `tb_cpu_ecc_poke_*` (`hw/sys/smc/dv/tb/tb_top.sv` 1087-1088) |
| `SMC-EXTERNAL-WINDOW` | address bits [29:23] of the SMC external window. The SMC peripheral crossbar sends only 0xC040_0000-0xC07F_FFFF there (`smc_periph_axi_lite_xbar.sv` 176-188, `smc_addr.h` SMC_TOP_SMC_EXTERNAL), where those bits are 0 | an SMC external window that moves or grows past 4 MiB |
| `XBAR-CONNECTIVITY` | the crossbar output ID carries the input port index in bits [9:8]; `smu_axi_xbar_pkg.sv` (127-133) routes ext_in (port 2) nowhere near `ext_out` and smc_out (port 1) nowhere near `smc_in`, so bit 9 on `ext_out` and past it, and bit 8 on `smc_in` and past it, stay 0 | a connectivity matrix that adds either route |

### SEP and DTP wrapper records

`sep_dtp_wrap` holds the SEP and the DTP and routes their ports, and `smu`
carries most of those nets once more. The file's `sep_dtp_wrap` section and its
second `smu` section take only the bits the raw report marks uncovered, in the
direction it marks missing. A class has one of four grounds:

- The RTL or an integration tie-off holds the bit constant.
- The SMU only routes the bit, and the enrolled test that the class names
  compares it on the owner's bench. This ground does not claim that the bit is
  unreachable on this bench. Many of these bits can be moved here. A test that
  checks only a result computed from the bits is not enough. When a class also
  states that a bit cannot move here, as `SEP-RAS-FAULT` does, that fact is
  proved from the RTL and the bench as well.
- No unit in the SMU, the SEP or the SMC reads the bit. This is the ground of
  `AXI-USER` alone. Traffic from outside the SMU can move these bits, so the
  class does not claim that they are constant or unreachable.
- The AXI specification forbids the value on a valid request. This is the
  ground of `AXSIZE-BUS-WIDTH` alone, whose bit no SMU logic reads either.

A bit that is constant 1 behind a resettable flop is not constant: it rises
with the first transfer and falls on the next reset. No class in this table
takes such a bit.

| Class | Fact | Retired by |
|---|---|---|
| `ABR-ADDRESS-PAD` | the zero-extension bits of the Adams Bridge memory addresses. The INST0 address is 10 bits wide and the INST1 address 6 bits (`abr_params_pkg.sv` 64-68), and `sep_crypto_abr_wrapper.sv` (302-317, 327-342) casts both to the 11-bit port field (`sep_crypto_pkg.sv` 253-263), so INST0 bit 10 and INST1 bits [10:6] are 0 | a memory of more than 1024 words on INST0 or 64 on INST1 |
| `MEM-MACRO` | SEP boot ROM address bits and read-data bit 32, a data bit: each word is 64 data bits below 8 parity bits (`sep_pkg.sv` 323, 352). `sep_dtp_wrap.sv` (655-656) connects the ROM port straight between `u_sep` and the wrapper's own port, and no SMU logic reads or drives a bit. A longer or different ROM image can move these bits on this bench. On the SEP bench, `sep_boot_rom_aperture_sweep_test` compares loads of seeded words across every address bit with the image, and the word address and read data on the port with the expected word for eight drawn loads (`hw/sys/sep/dv/testlists/memory.toml`) | an SMU process on this port, or the macro moving under `u_smu` |
| `MEM-MACRO` | SEP ICCM write-data bits. `sep_dtp_wrap.sv` (649-650) connects the TCM port straight between `u_sep` and the wrapper's own port, and no SMU logic reads or drives a bit. Other firmware can move these bits on this bench. On the SEP bench, `sep_tcm_dma_aperture_ecc_test` checks that words written across every ICCM address bit read back equal, and compares the word written back after a corrected error on this port (`hw/sys/sep/dv/testlists/memory.toml`) | an SMU process on this port, or the macro moving under `u_smu` |
| `MEM-MACRO` | SEP Key Manager ROM and SRAM read-data bits. `sep_dtp_wrap.sv` (687-690) connects both ports straight between `u_sep` and the wrapper's own ports, and no SMU logic reads or drives a bit. Another Key Manager image can move these bits on this bench. In `sep_km_sram_scrambler_key_rand_test` on the SEP bench, firmware copies seeded words from the ROM to the SRAM with the scrambler off, and the test compares the stored words and the words read back with the seeded ones (`hw/sys/sep/dv/testlists/km.toml`) | an SMU process on these ports, or a macro moving under `u_smu` |
| `EXT-JTAG-TIED` | the inputs of an external JTAG block. `hw/top/smu_wrapper.sv` (458-470) ties the IC_RESET slices to the closed constants of lines 408-409 and the DMI TDR and CPU client TAP controls to 0, and the default configuration has JTAG_ENABLE 1 (`smu_pkg.sv` 213), which uses the JTAG block inside the SMU | an integration that connects an external JTAG block |
| `AXI-USER` | AXI user bits that nothing reads. AxUSER[3:0] is the source ID the SEP and SMC inbound and outbound filters compare (`sep_system_peripherals.sv` 424-434, 505-515; `smc_input_fabric.sv` 490-500; `smc_output_fabric.sv` 425-435), so it stays graded on every AR and AW channel but one: the JTAG bridge's, whose user word is a constant 0 (`axi_lite_to_axi.sv` 39-67). AxUSER[11:4] is reserved and the filters ignore it (`doc/integrator/src/smu-composition.adoc` 237-240): [7:4] is a group ID whose compare is off in all four filters, and [11:8] reaches no filter input (`axi_filter_wrap.sv` 173-174, 200-201). WUSER, BUSER and RUSER carry no defined attribute and no filter takes them. The pulp crossbar and the ID converters copy the words beside the channel (`smu_axi_xbar.sv` 105-136, `sep_dtp_wrap.sv` 772-818). Traffic from outside the SMU can move these bits, so the ground is that no unit reads them, not that they are constant | a filter that compares the group ID, or a specification that gives one of these bits a meaning |
| `SEP-INITIATOR-FIXED` | AXI attributes every SEP initiator on these ports drives as constants. Only the load/store unit, the debug module's system bus and the secure DMA reach the outbound and SMC paths (`sep_local_axi_xbar_pkg.sv` 139-145), and the SEP external and eFuse shim targets get nothing else either: the inbound port is routed there, but the address rule of the SMU crossbar sends it only addresses inside the 16 MiB SEP aperture (`smu_axi_xbar.sv` 69-79), which the inbound remap moves to 0x1000_0000 (`sep_system_peripherals.sv` 550-562). The remap passes an address outside its window through unchanged (`axi_window_remap.sv` 52-53), so it is the crossbar rule alone that keeps inbound traffic off these two targets. The load/store unit issues AxLEN 0, INCR, AxLOCK 0, AxQOS 0, AxPROT 3'b001 and an ID below four (`el2_lsu_bus_buffer.sv` 213, 878-904), the system bus the same with ID 0 (`el2_dbg.sv` 797-828), and the DMA AxPROT 3'b001 (`sep_dma_wrap.sv` 85, 293-297) with FIXED and zero AxLEN, AxLOCK, AxQOS and ID (`axi_lite_to_axi.sv` 39-67). The crossbar puts an initiator index of at most 3 in ID bits [5:3]. So AxLEN, AxLOCK, AxQOS, AxBURST[1], AxPROT[2:1] and ID bits 2 and 5 cannot move; the outbound path sets AxPROT[1] from address bit 55 (`sep_system_peripherals.sv` 380-381) and it stays graded there | a SEP initiator that issues bursts, locks, QoS, non-secure or instruction accesses, or IDs of four or more |
| `SEP-INITIATOR-FIXED` | AxPROT[2:1] on the SEP eFuse bank-control port. The load/store unit, the system bus and the secure DMA drive AxPROT 3'b001 (`el2_lsu_bus_buffer.sv` 878-904, `el2_dbg.sv` 797-828, `sep_dma_wrap.sv` 85, 293-297), and the only other source, the OTP JTAG bridge, drives 3'b000 (`jtag_dmi2axi.sv` 27) | an initiator of this port that issues non-secure or instruction accesses |
| `SEP-EXTERNAL-ID` | ID bit 2 on the SEP external aperture port. The SEP local crossbar prepends the initiator index above a 3-bit initiator ID (`sep_local_axi_xbar_pkg.sv` 22, 32, 139-145); the load/store unit's ID is a bus-buffer entry index below four (`el2_lsu_bus_buffer.sv` 213), and the system bus and the DMA send ID 0 (`el2_dbg.sv` 797-828, `axi_lite_to_axi.sv` 39-67) | an initiator of the external aperture with IDs of four or more |
| `FIXED-OUTBOUND-ATTRIBUTES` | AxQOS, AxLOCK, AxBURST[1] and AxPROT[2] on the outbound path, and AxREGION on its SMC part, which no SMC initiator moves. The CPU's MMIO port has AxQOS 0, AxLOCK 0 and INCR (`OCAH4CORECluster_Queue1_AXI4BundleARW.sv` 124) and AxREGION 0 (`smc_4core_cpu.sv` 522, 526); the zeroer drives constants (`zeroer.sv` 402-424); the iDMA frontend zeroes every option but INCR and AxCACHE (`idma_generated.sv` 30969, 30987-30991); the log port and the JTAG bridge leave them 0 (`axi_lite_to_axi.sv` 39-67). The SMC input fabric sets AxPROT to 3'b001 for all of them (`smc_input_fabric.sv` 279-294, `smc_pkg.sv` 306), and the output fabric rewrites bit 1 only (`smc_output_fabric.sv` 134-135, 278-279). SEP traffic past the crossbar holds the same bits at 0 (SEP-INITIATOR-FIXED) | an initiator on the outbound path that programs any of these attributes |
| `EXT-TRNG-STREAM-TIED` | the external TRNG AXI-stream requests into the SEP. `hw/top/sep_ip_integration.sv` (721) assigns every stream '{default: '0}, so tdata, tstrb and tvalid are constant in this integration | an integration shell that connects an external TRNG stream source |
| `DECERR-SLAVE-RESPONSE` | the read data and response code of the SEP external aperture. `hw/top/sep_ip_integration.sv` (729-743) terminates the port in an error slave with DECERR and a constant read word, and `axi_err_slv.sv` (146, 197-198) drives both as constants | an integration that connects a peripheral to the port |
| `DECERR-SLAVE-RESPONSE` | the read data and response code of the external TRNG window. `hw/top/sep_ip_integration.sv` (709-719) terminates the port in `prim_axi_lite_err_slv`, whose response code and read word are parameters (`prim_axi_lite_err_slv.sv` 17-20, 94-96) that `axi_err_slv.sv` (146, 197-198) drives as constants | an integration that connects a TRNG to the port |
| `ATOP-DISABLED` | AXI atomic operations. `smu_axi_xbar.sv` (107) builds the crossbar with ATOPs(1'b0), `tb_wrapper_top.sv` (666) ties the inbound AWATOP to 0, and the SEP, SMC and JTAG bridge initiators issue none (`sep_cpu.sv` 558-561, `zeroer.sv` 408, `axi_lite_to_axi.sv` 39-47) | a crossbar built with ATOPs enabled |
| `AXSIZE-BUS-WIDTH` | AxSIZE[2] of the AXI4 channels. Every AXI4 channel in scope carries a 64-bit data bus (`smu_axi_xbar_pkg.sv` 30, the `smc_pkg` and `sep_pkg` channel types), and the AXI4 specification does not allow a transfer size wider than the data bus, so AxSIZE is at or below 3 on every valid request. The specification does not constrain the value on an idle channel | an AXI4 channel wider than 64 bits |
| `REGISTER-FIXED` | SMC region-size port. `smc_base_config` REGION_SIZE.size is read-only at 0x0100_0000 (`hw/sys/smc/regs/blocks/smc_base_config/smc_base_config.rdl` 33-41), so every bit of the port is a constant | REGION_SIZE.size becoming software-writable |
| `REGISTER-FIXED` | SEP region-size bits of the register field. `sep_cpu_ctrl` SEP_REGION_SIZE.size is read-only at 0x0100_0000 (`hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl` 206-220), so bits [31:0] of the port are a constant | SEP_REGION_SIZE.size becoming software-writable |
| `REGISTER-WIDTH` | SEP region-size bits above the register field. `sep_cpu_ctrl` SEP_REGION_SIZE carries its size in bits [31:0] and has no field in [63:32] (`hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl` 206-220), so bits [55:32] of the port are zero-extension | SEP_REGION_SIZE.size widening past bit 31 |
| `SRAM-WMASK-ECC` | the write mask of the SEP SRAM. `memory_interface.sv` (495-496) assigns it all ones when ENABLE_ECC is set, because a word is stored whole with its check bits, and `sep.sv` (792) sets ENABLE_ECC for this memory | a SEP SRAM built without ECC, or a memory interface that writes part of an ECC word |
| `TRNG-WINDOW` | address bits 31, 30, 29, [27:24], 22, 21, 19, 18, 17 and 15 of the external TRNG window. The crypto interconnect sends only single-beat accesses to 0x1091_7000-0x1091_7FFF to that port (`sep_crypto_pkg.sv` 110-111), so the bits that are 0 in the window base never move. The bits that are 1 rise with the first request and fall on a reset of the `axi_cut` in front of the port (`sep_crypto_axi_interconnect.sv` 959-975), and stay graded | a TRNG window that moves or grows past 4 KiB |
| `JTAG2AXI-FIXED` | AXI attributes the DTP JTAG bridges drive as constants: AxID 0, AxLEN 0, INCR, AxLOCK 0, AxCACHE 4'b0010, AxPROT 3'b000, AxQOS and AxREGION 0 (`jtag_dmi2axi.sv` 27-28, 244-248; `tdr2axi.sv` 245-289; `axi_lite_to_axi.sv` 39-67), and the ID 0 that comes back in the response. `sep_dtp_wrap.sv` connects each bridge straight to its target port (476-481), and `dtp.sv` (531-589) overrides neither AxPROT nor AxCACHE. Only the bits those constants hold at 0 are taken | a JTAG bridge that programs any of these attributes |
| `EFUSE-SHIM-WINDOW` | address bits [31:30] and [28:3] of the SEP eFuse bank-control port. The window is the four bytes at 0x2000_0000 (SEP_EFUSE_SHIM_SIZE in `smu_pkg.sv` 242; `sep_local_axi_xbar.sv` 209-215 on the CPU side, `sep_efuse_wrapper.sv` 151-154 and 288-300 on the JTAG side), and only these two sides reach the port (`sep_efuse_wrapper.sv` 350-372). A 64-bit access is split into the words at offsets 0 and 4, so bit 2 can move and stays graded with bits [1:0] | a shim window of more than eight bytes, or one at another base |
| `RTL-CONSTANT` | the SEP SPI pad fields `sep_io_pkg::ot_spi_pad_map` (`sep_io_pkg.sv` 79-97) assigns a constant: enable 1, txd[7:4] 0, `dqs_oe_n` and `dqs_ie_n` 1, `dq_oe_n`[7:4] and `dq_ie_n`[7:4] 1, and the three `mem_rebar` pads 0. `sep_dtp_wrap.sv` (837-854) computes `sep_spi_pads` from that function and assigns each field to its `sep_spi_*` port; `-cm_noconst` does not see through the function call | `ot_spi_pad_map` driving one of these fields from a register or a port |
| `SEP-DEBUG-LANES` | constant bits of the SEP debug bus. `sep.sv` (1314-1408) packs literals into the lane of `axi_debug`[1] (1323) and above the 14-bit isolation state (1380), `ocah_debug_axi.svh` (13) puts 2'h0 on top of each AXI lane, the instruction fetch unit issues no write (`el2_ifu_mem_ctl.sv` 1215-1231), which fixes its write valid, WLAST and BREADY copies, the load/store unit ties WLAST to 1 (`el2_lsu_bus_buffer.sv` 892) and no register sits between it and bit 122 (`sep_cpu.sv` 566-748), and the program counter is halfword aligned (`el2_dec.sv` 601). Bits 28 and 29 copy the response code of the external aperture, which its error slave holds at DECERR (`hw/top/sep_ip_integration.sv` 729-743) | a debug lane that carries live status in one of these bits |
| `SEP-DEBUG-LANES` | the ECC event bits [367:364] of the SEP debug bus (`sep.sv` 1334-1338). The SMU only passes the bus on to the SMC debug mux. The SEP bench reads these four bits and compares them with the expected event, for CPU accesses in `sep_tcm_ecc_cpu_trap_test` and for DMA reads in `sep_tcm_dma_aperture_ecc_test` (`hw/sys/sep/dv/testlists/memory.toml`) | SMU logic that reads a SEP debug lane |
| `ID-REMAP-TABLE` | ID bits [5:4] on the SEP and SMC inbound ports past the crossbar's ID width converters. Each converter is built for 16 unique slave-port IDs (`sep_dtp_wrap.sv` 775, 799), so `axi_id_remap` drives its 4-bit table index zero-extended to the 6-bit port (`axi_id_remap.sv` 131, 199-200) | a converter built for more than 16 unique IDs |
| `DTP-CSR-OFFSET` | address bits 13, 15, 30 and 31 of the DTP CSR port. `smc_peripherals.sv` (762-789) subtracts the window base from the address and registers the result, so the port holds 0 or an offset inside the 4 KiB window (`smc_window_pkg.sv` 20). The same fact holds for bits 12, 14 and [29:16], which this list does not take: the report shows them uncovered and they stay graded | a DTP window of more than 8 KiB, or a rebase other than the window base |
| `SEP-EXTERNAL-WINDOW` | address bits [31:30] of the SEP external aperture. The local crossbar sends only addresses above the eFuse shim window and below 0x4000_0000 there (`sep_local_axi_xbar.sv` 202-208), so both bits stay 0. Bit 29 rises with the first request and falls on a reset of the `axi_cut` in front of the port (`sep.sv` 494-509), and stays graded | a local crossbar rule that widens the external aperture |
| `XBAR-CONNECTIVITY` | the top bit of the crossbar's output ID, which carries the input port index (`ext_in` is port 2). `smu_axi_xbar_pkg.sv` (128-133) gives `ext_in` no path to `ext_out`, so on `ext_out` and past it that bit stays 0 | a crossbar connectivity matrix that routes `ext_in` to `ext_out` |
| `XBAR-CONNECTIVITY` | the low bit of the input-port index in the crossbar's output ID on the SMC port. `smu_axi_xbar_pkg.sv` (128-133) routes `sep_out` (port 0) and `ext_in` (port 2) to `smc_in` and not `smc_out` (port 1), so bit 8 stays 0 there | a crossbar connectivity matrix that routes `smc_out` to `smc_in` |
| `EFUSE-COMMAND-LENGTH` | bits [7:1] of the SEP fuse-command word count. The read interface asks for one word (`efuse_read_interface.sv` 143), the program interface leaves the count at 0 (`efuse_program_interface.sv` 73, 146-161) and the sense asks for the whole shadow file, 256 words on SEP (`efuse_shadow_regs.sv` 43, 554-555; `sep_efuse_pkg.sv` 321, 330; `sep_efuse_wrapper.sv` 460), so only bits 0 and 8 move | a fuse-command source that asks for another word count |
| `OTP-BRIDGE-DEPTH` | the AW, W and AR ready of the SMC and SEP OTP JTAG bridge ports. Each is the spill-register ready of the eFuse wrapper's access-control demux (`smc_efuse_wrapper.sv` 232-248, `sep_efuse_wrapper.sv` 306-322: every channel spilled into two slots), which falls only with both slots full, and the bridge sends no new request before the previous response is back (`tdr2axi.sv` 245-282 with MaxRequests 1; `axi_lite_from_mem.sv`) | an OTP bridge that keeps more than one request in flight |
| `SEP-OTP-DBG-TIED` | the SMC and SEP OTP bridge terms of the SEP debug-disable vector. `sep_lifecycle_ctrl.sv` (274-275, 295-296) assigns both 1'b0 | `sep_lifecycle_ctrl` driving either term from the lifecycle state |
| `ZEROER-WRITE-ONLY` | read ID bit 3 on the SMC's outbound path. That bit is the index the data accelerator mux prepends (`smc_data_accelerator_wrap.sv` 249-279; the zeroer is 1, `smc_pkg.sv` 339), the other input-fabric ports zero-extend their IDs into it (`smc_input_fabric.sv` 187-265), and the zeroer never issues a read (`zeroer.sv` 415-425) | a data accelerator at index 1 that reads |
| `LOCKSTEP-ABSENT` | the SEP CPU lockstep control and status. `tb_wrapper_top.sv` (1856) holds the control at 0, and `sep_cpu.sv` (483-493) assigns the status 0 when the SEP CPU is built without RV_LOCKSTEP_ENABLE, which also keeps `sep_ras_o.lockstep_err` at 0 | a build with RV_LOCKSTEP_ENABLE |
| `EFUSE-SHIM-CSR-OKAY` | bit 0 of the response code of the SEP eFuse bank-control port. The shim answers from its register block (`efuse_interface_shim.sv` 82-111), which reports OKAY or SLVERR (`efuse_shim_ctrl_reg.sv` 209-213), so bit 0 is 0; bit 1 rises on an access past the register and stays graded | a shim that answers DECERR or EXOKAY |
| `RAS-CONSTANT` | sep_ras_o.entropy_pool_err. The entropy pool FIFO is built without hardened pointers (`sep_entropy_fifo.sv` 187-206, Secure 1'b0), so its error output is 0 (`sep_pkg.sv` 509) | an entropy pool with hardened pointers |
| `SEP-RAS-FAULT` | seven rails of the SEP error bundle that rise only on a fault inside the SEP. The ECC rails need a stored word that does not match its check bits. The SEP SRAM interface writes every word with check bits before it grants an access (`memory_interface.sv` 458-476), this bench loads every ICCM and DCCM word with them (`tb_wrapper_top.sv` 1326-1456), and every later write encodes them. The core is built without the DCCM write read-back check, the other source of `dccm_ecc_ue` (`sep_cpu.sv` 476-477). `token_match_fault` needs three identical comparators with the same inputs to disagree (`efuse_triple_redundant_comparator.sv` 40-149). `sep_dtp_wrap.sv` (725) and `smu.sv` pass the bundle on. The SEP bench injects each fault and compares each rail: `token_match_fault` in `sep_efuse_token_match_fault_pic_test`, `sram_ecc_ue` and `sram_ecc_ce` in `sep_sram_ecc_test`, and the four ICCM and DCCM rails in `sep_tcm_ecc_cpu_trap_test` (hw/sys/sep/dv/testlists/) | SMU logic that combines one of these rails, or a test on this bench that raises one |
| `SEP-OWNED` | CPU trace bits `sep_dtp_wrap.sv` (638) only routes. Trap cause bits [4:2] move with the interrupt and access-fault traps whose exact cause `sep_tcm_ecc_cpu_trap_test` compares on the trace port (`hw/sys/sep/dv/testlists/memory.toml`), and address bit 0 is constant because the program counter is halfword aligned (`el2_dec.sv` 601) | SMU logic that consumes the trace |
| `REGISTER-WIDTH` | read-data bits 26 and 30 of the DTP CSR port. No cross-trigger register has them: the matrix select word is 26 bits wide (DefaultNumCtmPorts in `dtp_pkg.sv` 20-29; `cross_trigger_matrix_reg.sv` 336) and the port registers end at bit 15 (`cross_trigger_port_reg.sv` 422-434), and the crossbar's error read word 0xBADCAB1E (`axi_err_slv.sv` 25) holds both at 0 | a cross-trigger matrix of more than 26 ports, or another error read word |

The other open bits of `sep_dtp_wrap` stay graded. The ones close to a class
above are:

- the used address bits, enables and data of the Adams Bridge memory ports,
  `abr_mem_req_o` and `abr_mem_rsp_i`: 5904 uncovered bit directions. The SMU
  only routes these ports, and no bench compares them. The SEP known-answer
  tests check the results computed from the stored words, not the port bits.
  Only the constant address bits are excluded here, in `ABR-ADDRESS-PAD`. The
  older `MEM-MACRO` and `MEM-MACRO-CONTROL` records of `smu` and `smu_wrapper`
  still exclude the same ports in those modules;
- the OTBN instruction and data memory ports, `sep_crypto_pka_imem_sram_*` and
  `sep_crypto_pka_dmem_sram_*`: 2158 uncovered bit directions. The SMU only
  routes these ports, and no test compares their address, mask, data or
  integrity bits (one SEP test counts write strobes). OTBN scrambles the address
  and the data before they reach the port (`otbn.sv` 360-398, 580-619). The SEP
  tests compare the descrambled words that the host reads back and the results
  that OTBN computes, not the port bits. The older `MEM-MACRO` and
  `MEM-MACRO-CONTROL` records of `smu` and `smu_wrapper` still exclude the same
  ports in those modules;
- bits [3:1] of the Key Manager SRAM write parity,
  `sep_km_sram_mem_req_o.wparity`: 6 uncovered bit directions. The SEP tests
  check the result of the parity checker, not the parity bits. The older
  `MEM-MACRO` record of `smu` still excludes the port in that module;
- `sep_ras_o.km_correctable` and `sep_ras_o.km_uncorrectable`, here and in
  `smu`. Neither needs a fault. `km_correctable` is the level of the
  RECOVERABLE_ERR bit that Key Manager firmware writes (`sep_pkg.sv` 492,
  `sep.sv` 1261), and firmware raises `km_uncorrectable` when it stops in a
  trap. This bench loads any Key Manager ROM image through `+km_rom_hex`
  (`tb_wrapper_top.sv` 1578-1588), so an image that does both can probably move
  the two rails. This was read from the RTL and has not been simulated;
- `sep_ras_o.boot_rom_parity_err`, here and in `smu`. The bench loads the words
  of the selected boot ROM image as they are, parity bits included, so an image
  with a wrong parity bit would raise it. This has not been simulated either;
- `sep_ras_o.entropy_fill_stall`, here and in `smu`. It rises when a pool
  request waits more than 4096 cycles for the entropy network
  (`sep_entropy_fifo.sv` 215-254), and software can probably cause that on this
  bench: bring up the entropy chain as `smu_sep_entropy_test` does, wait for
  the first EDN acknowledge, disable EDN through SBA while the pool has a
  request pending, and wait more than 4096 cycles. This stimulus was read from
  the RTL and has not been simulated;
- bits [22:0] of the SMC aperture base: software can write them, the crossbar
  decodes with them (`smu_axi_xbar.sv` 69-79), and no hardware enforces the
  alignment to 16 MiB that `smc_base_config.rdl` asks for;
- bits [2:0] and 29 of the eFuse bank-control address and bit 1 of its response;
- AxREGION[3:2] and WLAST of the SEP external aperture, and address bit 29;
- the external TRNG address bits that are 1 in the window base, and BREADY and
  RREADY on that port;
- the source ID, AxUSER[3:0], of every AR and AW channel except the JTAG
  bridge's, whose user word is a constant 0;
- bit 11 of the DTP CSR address, and bits 12, 14 and [29:16], which cannot move
  either and which the report shows uncovered;
- BREADY on `smu_axi_out`, and AWREADY and ARREADY on the SEP's outbound port:
  four of the eight request slots behind that port are shared with the SMC, so
  the two together can fill them;
- the trap value and the upper program-counter bits of the CPU trace;
- the debug-bus bits outside `SEP-DEBUG-LANES`. No SEP test reads the copies of
  the trap cause (287, 286) or of the instruction-fetch channel (93, 102, 109)
  on the bus. BREADY and RREADY of the
  load/store lane, bits 117 and 121, are among them: the core ties both to 1,
  but the demux behind it lowers them while the boot ROM port answers
  (`axi_demux_simple.sv` 507-517, `cc_rr_arb_tree.sv` 235-240).

### Bits no class takes

The SEP aperture base takes no class: `smu_dtp_sep_dm_sba_test` walks it. The
SEP region size is read-only at 16 MiB and `REGISTER-FIXED` takes its bits
[31:0]. On the SEP's outbound
and dedicated SMC channels only the fields `SEP-INITIATOR-FIXED` names are
taken; `smu_sep_sba_fabric_sweep_test` and `smu_sep_lsu_fabric_test` drive the
rest, so a bit left uncovered there is a stimulus gap.

Cover properties are not excluded here. The ones a legal operating mode of
this bench cannot reach -- the two EXOKAY responses, the lifecycle
signal-integrity error and the zero SMC window -- are the Phase 2 set of
`hw/sys/smu/dv/docs/SMU_FCOV.adoc`, left out of the compile rather than
excluded from a report.

Address, id and handshake fields outside the classes that name them stay
graded, and a hole in one is a stimulus gap.

## Covergroups from vendored RTL

`-cm_hier` scopes line, condition, FSM, toggle and branch, and `-cm_common_hier`
extends it to assertions; neither reaches a covergroup. A covergroup declared
inside RTL is graded wherever the elaboration instantiates it, so the six
`cg_bus_event_fsm_transitions` groups the chipsalliance I3C core declares in
`i3c_target_fsm.sv` land in urg's GROUP score beside the wrapper's own
`cov/sv` covergroups, and none of the wrapper leaves drive an I3C bus event.
`smu_wrapper_group_exclusions.el` (`-elfile`, named by the policy's
`[[native_files]]`) drops them at report time. The file is written from urg's
`-dump full_exclusions group` template of the merged database, so the
definition checksum and every instance path come from urg. Every covergroup
under `u_dut` must fall in a class the table below names; generation fails on
one that does not, so a covergroup a future vendored block adds is a decision,
not a silent inclusion.

| Class | Covergroups | Why they are not the wrapper's to fill |
|---|---|---|
| `VENDORED-I3C` | `xi3c_target_fsm::cg_bus_event_fsm_transitions`, six instances | the I3C controllers' internals are graded by `hw/ip/i3ccore_wrap/dv`; the wrapper reaches them only through the SMC |

What remains in GROUP is the `u_smu_*_fcov::cg_*` set, the covergroup half of
the wrapper's functional coverage; `cov/sv` cover properties are the other
half and are read under `assertion`.

## The graded population

The figure `hw/sys/smu/dv/docs/SMU_COVERAGE_POLICY.adoc` quotes is the
`run_dv.py` one, scoped by `smu_wrapper_cov_scope.hier` at compile time and
graded after the lists `smu_wrapper_coverage_policy.toml` names. No other
exclusion set is merged into it, and an exclusion accepted on another flow
argues nothing here.

## Reading a finished run

```
python3 tools/dv/run_dv.py --dut smu --tool vcs --items all --cov
```

`all` is the coverage set, as it is for SEP: the whole package regression,
including the SEP firmware and lifecycle leaves whose images the
`c_compile` stage builds with the RISC-V toolchain. `hosted` is the
toolchain-free subset the workflows run and leaves that stimulus out.

The runner compiles with the scope, runs the group, merges, writes the urg
report with the exclusion files, and prints one `coverage` line with every
family as raw/effective; `smu_wrapper_coverage_policy.toml` floors `user` at
100 percent and sets no code-metric floor, so the `coverage=PASS` or `FAIL`
the result carries grades the cover-property population alone. The SV-UVM
view (`--framework uvm`) reports the same families against
`smu_wrapper_uvm_coverage_policy.toml`, the same scope and exclusion files
with no `[[thresholds]]` row, so its `--cov` run reports the figures and
gates none of them. Nothing else is run. `toggle` is urg's TOGGLE column
after the exclusions; `user` is the cov/sv `cover property` points, which the
runner reads from the cover-property summary of `cov/report/asserts.txt`;
`assertion` is urg's ASSERT column, those points together with the
`assert property` statements left in scope. Per-port detail is in the `Port
Details` rows of the module's section in `cov/report/modinfo.txt`, with
`Excluded` and the class annotation on every field the exclusion file dropped.
The same payload, sideband and SEP-owned fields reappear as ports and nets of
`smu` and are graded there until a class of the same kind names them.

No public CI job runs the VCS flow for this DUT.
