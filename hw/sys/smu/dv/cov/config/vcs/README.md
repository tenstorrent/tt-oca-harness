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
| `AXI-USER` | `aw/ar/w/r/b.user` on both crossbar ports | the SMU neither reads nor writes the user sideband: the 12-bit user word (`smu_axi_xbar_pkg.sv` 50) rides beside each channel through the pulp crossbar (`smu_axi_xbar.sv` 105-136) and the ID converters (`smu.sv` 1055-1101), and no SMU unit reads it | an SMU decode or remap that reads the user sideband |
| `AXI-DATA` | `w.data`, `w.strb`, `r.data` on both crossbar ports | the data path passes through the crossbar (`smu_axi_xbar.sv` 105-136) and the ID converters (`smu.sv` 1055-1101) untouched; address and id stay graded because the crossbar decodes and remaps them | an SMU unit that inspects or rewrites data or strobe |
| `ATB-PAYLOAD` | `telemetry_atdata_i`, `telemetry_atid_i` | `smu_wrapper.sv` (454-455) and `smu.sv` (763-764) connect both words straight to the SMC telemetry receivers, which consume them and are graded on the SMC bench | SMU logic that reads the ATB data or id, or the receivers moving out of the SMC |
| `DFT` | `test_en_i`, `scan_rst_ni` | bench scope: `tb_wrapper_top.sv` (1322-1323) ties them to their functional values 0 and 1, and no leaf exercises scan insertion or the scan-mode reset bypass | a DFT bench that drives scan enable and scan reset |
| `RTL-CONSTANT` | `lsio_interface_select_o` | driven from a constant inside the SMU: the LSIO select follows the SPI enable `smu.sv` (1121, 1123) takes from `sep_io_pkg::ot_spi_pad_map`, which sets it to 1 (`sep_io_pkg.sv` 81), with SEP present; `-cm_noconst` keeps it because the constant is assigned inside the SMU | the SPI enable becoming programmable |
| `UNION-ALIAS` | `smc_shadow_regs_o.locks.*`, `smc_shadow_regs_o.fields.*` | `efuse_map_t` is a packed union (`smc_efuse_pkg.sv` 170-174); urg lists the same 8192 flops under three views, and `values` carries every bit once | `efuse_map_t` ceasing to be a union |
| `SEP-OWNED` | `sep_cpu_trace_o`, `sep_lockstep_*`, `sep_ext_interrupts_i`, `entropy_rosc_sample_clk_i`, `lc_sigint_err_o` | `smu.sv` only routes them between `u_sep` and its ports (919-921, 928, 958, 1115); each is graded on the SEP bench. Bench scope beside that: the CPU trace moves only under SEP firmware that drives it, the lockstep pair is inert unless the SEP CPU is built with `RV_LOCKSTEP_ENABLE` (`sep_cpu.sv` 112-117), and `lc_sigint_err_o` needs a fault injected in the SEP (`LC-SIGINT-ENCODED` below) | SMU logic that consumes one of them |
| `REGISTER-WIDTH` | `sep_region_size_o[55:32]` | `sep_cpu_ctrl` SEP_REGION_SIZE carries its size in [31:0] and reserves [63:32], so the port's upper bits are zero-extension; `smu_toggle_exclusions.el` takes the same bits of `smu`'s port | SEP_REGION_SIZE.size widening past bit 31 |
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
An entry names only what the raw report marks uncovered: a toggle field wholly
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
renamed it or removed it. `BENCH-NO-ECC-INJECTION` and the condition rows of
`LC-SIGINT-ENCODED` have no record left. `UNION-ALIAS` has no record in this
file either: its records are in `smu_wrapper_toggle_exclusions.el`.

The table below states the facts of the first three sections of the file. The
`sep_dtp_wrap` section and the second `smu` section have their own table under
"SEP and DTP wrapper records".

| Class | Fact | Retired by |
|---|---|---|
| `MEM-MACRO` | data, mask, strobe, parity and ECC words of the SMC and SEP RAM, ROM and TCM interfaces; `smu.sv` connects each such `u_smc`/`u_sep` port straight to its own port and `smu_wrapper.sv` connects that to `hw/top/smc_ip_integration.sv` or `hw/top/sep_ip_integration.sv`, where the macros are; no SMU logic reads or writes the words | an SMU process on these words, or the macros moving under `u_smu` |
| `MEM-MACRO-CONTROL` | address, request, enable, write-enable, mode and handshake fields of the same interfaces; `smu.sv` (797-850, 930-971) connects each interface whole between `u_smc` or `u_sep` and its own port, `smu_wrapper.sv` carries it whole to the macros, and no SMU logic reads or drives a field; the rows left uncovered record which rows the owning CPU or controller touched, which the SMC and SEP benches grade | an SMU process on one of these interfaces, or a macro moving under `u_smu` |
| `AXSIZE-BUS-WIDTH` | AxSIZE[2] of every AXI4 channel in scope: each carries a 64-bit data bus (`smu_axi_xbar_pkg.sv` 31 and the `smc_pkg`/`sep_pkg` channel types), and AXI4 allows no transfer size wider than the bus, so AxSIZE stays at or below 3 | an AXI4 channel wider than 64 bits |
| `SEP-OTP-DBG-TIED` | the SMC and SEP OTP bridge terms of the SEP debug-disable vector, `sep_dbg_disable` in `sep_dtp_wrap`; `sep_lifecycle_ctrl.sv` (274-275, 295-296) assigns both 1'b0; the records are in the `sep_dtp_wrap` and second `smu` sections | `sep_lifecycle_ctrl` driving either term from the lifecycle state |
| `EXT-TRNG-STREAM-TIED` | the external TRNG AXI-stream requests into the SEP. `hw/top/sep_ip_integration.sv` (721) assigns every stream '{default: '0}, so tdata, tstrb and tvalid are constant in this integration | an integration shell that connects an external TRNG stream source |
| `SEP-DEBUG-LANES` | bits [383:0] of the external debug bus in `smu`, the SEP half: `sep.sv` (1314-1408) packs SEP-internal status into 24 sixteen-bit lanes and `smu.sv` (564-567) only concatenates it under the adopter's bits for the SMC debug mux; the SEP bench grades each source | SMU logic that reads a SEP debug lane |
| `JTAG2AXI-FIXED` | AXI attributes the DTP JTAG bridges drive as constants: AxID 0, AxLEN 0, INCR, AxLOCK 0, AxCACHE 4'b0010, AxPROT 3'b000, AxQOS and AxREGION 0 (`jtag_dmi2axi.sv` 27-28, 244-248; `tdr2axi.sv` 245-289; `axi_lite_to_axi.sv` 39-67), and the ID 0 that comes back in the response. `sep_dtp_wrap.sv` connects each bridge straight to its target port (476-481), and `dtp.sv` (531-589) overrides neither AxPROT nor AxCACHE. Only the bits those constants hold at 0 are taken | a JTAG bridge that programs any of these attributes |
| `AXI-USER` | the user sideband, which the pulp crossbar and the ID converters copy beside the channel | an SMU decode or remap that reads it |
| `AXI-DATA` | write data, write strobe and read data of every AXI and AXI-Lite channel; the SMU decodes addresses and converts ids and passes data through | an SMU unit that inspects or rewrites data or strobe |
| `RTL-CONSTANT` | `lsio_interface_select_o` following the SPI enable `smu.sv` takes from `sep_io_pkg::ot_spi_pad_map`, which sets it to 1 with SEP present | the SPI enable becoming programmable |
| `RTL-CONSTANT` | the SEP SPI pad fields `sep_io_pkg::ot_spi_pad_map` (`sep_io_pkg.sv` 79-96) assigns a constant -- enable, txd[7:4], the dqs and dq[7:4] enables and the three mem_rebar pads -- on `sep_spi_*` in `smu`; their source `gen_sep.sep_spi_pads.*` is in `sep_dtp_wrap` (`sep_dtp_wrap.sv` 837-854), whose section takes them; `-cm_noconst` does not see through the function call | `ot_spi_pad_map` driving one of these fields from a register or a port |
| `UNION-ALIAS` | the `locks` and `fields` views of the packed-union eFuse shadow map; `values` stays graded | `efuse_map_t` ceasing to be a union |
| `SEP-OWNED` | `sep_cpu_trace_o`, the lockstep pair, `sep_ext_interrupts_i` and `entropy_rosc_sample_clk_i`, which `smu.sv` only routes and the SEP bench grades | SMU logic consuming one of them |
| `REGISTER-WIDTH` | bits [55:32] of `smu`'s `sep_region_size_o`: `sep_cpu_ctrl` SEP_REGION_SIZE carries its size in [31:0] and reserves [63:32], so the 56-bit port is that field zero-extended, and `smu.sv` hands the crossbar only [31:0] | SEP_REGION_SIZE.size widening past bit 31 |
| `REGISTER-FIXED` | bits [31:0] of `smu`'s `sep_region_size_o`: `sep_cpu_ctrl` SEP_REGION_SIZE.size is read-only at `0x0100_0000` (`sep_cpu_ctrl.rdl`; `hw/sys/sep/doc/fabric.adoc`, "Address Remapping"), so the field is a constant, and so is the crossbar's `sep_region_size_i`, which `smu.sv` feeds from those bits. `smc_region_size_o` of `smu` and `smu_wrapper` and `smc_region_size_i` of the crossbar: `smc_base_config` REGION_SIZE.size is read-only at `0x0100_0000` (`smc_base_config.rdl`: "16MB (0x100_0000), fixed"), so every bit is a constant | SEP_REGION_SIZE.size or the SMC REGION_SIZE.size becoming software-writable |
| `LC-SIGINT-ENCODED` | design fact: `efuse_shadow_regs.sv` (282-285, 350) keeps the raw 4-bit LC_STATE and re-encodes it with `prim_diff_encode_multi`, so the word the SEP exports is always a valid differential pair and the decoders in `sep_lifecycle_ctrl.sv` and `smc_efuse_wrapper.sv` fire only on corruption in flight. Takes `lc_sigint_err_o` in `smu`. The OR of the SEP and SMC errors that drives it is in `sep_dtp_wrap` (`sep_dtp_wrap.sv` 832), and its condition rows have no record | a fault-injection bench that corrupts the exported pair |
| `ATOP-DISABLED` | `smu_axi_xbar.sv` (107) builds the crossbar with `ATOPs(1'b0)` and `tb_wrapper_top.sv` ties the inbound AWATOP to 0; takes every `aw.atop` field | a crossbar built with ATOPs enabled |
| `FIXED-OUTBOUND-ATTRIBUTES` | AxQOS, AxLOCK, AxBURST[1] and AxPROT[2] on the outbound path, and AxREGION on its SMC part, which no SMC initiator moves. The CPU's MMIO port has AxQOS 0, AxLOCK 0 and INCR (`OCAH4CORECluster_Queue1_AXI4BundleARW.sv` 124) and AxREGION 0 (`smc_4core_cpu.sv` 522, 526); the zeroer drives constants (`zeroer.sv` 402-424); the iDMA frontend zeroes every option but INCR and AxCACHE (`idma_generated.sv` 30969, 30987-30991); the log port and the JTAG bridge leave them 0 (`axi_lite_to_axi.sv` 39-67). The SMC input fabric sets AxPROT to 3'b001 for all of them (`smc_input_fabric.sv` 279-294, `smc_pkg.sv` 306), and the output fabric rewrites bit 1 only (`smc_output_fabric.sv` 134-135, 278-279). SEP traffic past the crossbar holds the same bits at 0 (SEP-INITIATOR-FIXED) | an initiator on the outbound path that programs any of these attributes |
| `SEP-INITIATOR-FIXED` | AxLEN, AxLOCK, AxQOS, AxBURST[1], AxPROT[2:1] and ID bits 2 and 5 on the SEP's outbound channel up to the crossbar's `sep_out` port and on the dedicated SEP-to-SMC channel. Only the load/store unit, the debug system bus and the secure DMA reach them (`sep_local_axi_xbar_pkg.sv` 140-146); the load/store unit issues AxLEN 0, INCR, AxLOCK 0, AxQOS 0, AxPROT 3'b001 and a bus-buffer index below four as ID (`el2_lsu_bus_buffer.sv` 213, 519, 878-904), the system bus the same attributes with ID 0 (`el2_dbg.sv` 756-790), the DMA AxPROT 0 (`tlul_to_axi_lite.sv` 158) with FIXED and zero AxLEN, AxLOCK, AxQOS and ID (`axi_lite_to_axi.sv` 38-66); the crossbar puts an initiator index of at most 3 in ID bits [5:3] | a SEP initiator on these channels that issues bursts, locks, QoS, non-secure or instruction accesses, or IDs of four or more |
| `OUTBOUND-FIXED-ATTRIBUTES` | AxQOS, AxLOCK, AxBURST[1] and AxPROT[2] on the crossbar's `ext_out` port and the boundary past it, which carry only SMC and SEP traffic (`smu_axi_xbar_pkg.sv` 128-133). No SMC initiator moves them: the CPU's MMIO port has AxQOS 0, AxLOCK 0 and INCR (`OCAH4CORECluster_Queue1_AXI4BundleARW.sv` 124), the zeroer drives constants (`zeroer.sv` 402-424), the iDMA frontend zeroes every option but INCR and AxCACHE (`idma_generated.sv` 30969, 30987-30991), the log port and the JTAG bridge leave them 0 (`axi_lite_to_axi.sv` 39-67), and the SMC input fabric sets AxPROT to 3'b001 (`smc_input_fabric.sv` 279-294). Every SEP initiator holds them at 0 too (SEP-INITIATOR-FIXED). AxPROT[1] follows address bit 55 (`smc_output_fabric.sv` 134-135, `sep_system_peripherals.sv` 380-381) and stays graded | an initiator on the outbound path that programs any of these attributes |
| `DECERR-SLAVE-RESPONSE` | the response code of the SEP external aperture and the external TRNG window: `hw/top/sep_ip_integration.sv` (760-795) terminates both in DECERR slaves, which drive the code as a constant (`axi_err_slv.sv` 145, 197) | an integration that connects a peripheral to either port |
| `SEP-EXTERNAL-WINDOW` | address bits [31:30] of the SEP external aperture. The local crossbar sends only addresses above the eFuse shim window and below 0x4000_0000 there (`sep_local_axi_xbar.sv` 202-208), so both bits stay 0. Bit 29 rises with the first request and falls on a reset of the `axi_cut` in front of the port (`sep.sv` 494-509), and stays graded | a local crossbar rule that widens the external aperture |
| `TRNG-WINDOW` | address bits 31, 30, 29, [27:24], 22, 21, 19, 18, 17 and 15 of the external TRNG window. The crypto interconnect sends only single-beat accesses to 0x1091_7000-0x1091_7FFF to that port (`sep_crypto_pkg.sv` 110-111), so the bits that are 0 in the window base never move. The bits that are 1 rise with the first request and fall on a reset of the `axi_cut` in front of the port (`sep_crypto_axi_interconnect.sv` 959-975), and stay graded | a TRNG window that moves or grows past 4 KiB |
| `EFUSE-COMMAND-LENGTH` | the fuse-command word-count bits that never move: [5:1] and [12:8] of the SMC port's 13-bit count, [7:1] of the SEP port's 9-bit count. The read and program interfaces ask for one word (`efuse_read_interface.sv` 152, `efuse_program_interface.sv` 164) and the sense for the whole shadow file: 192 words on SMC (the 64-word harness map and the 128-word example supplementary region `smu_wrapper` enables by default) and 256 on SEP (`efuse_shadow_regs.sv` 517-518) | a fuse-command source that asks for another word count |
| `ID-REMAP-TABLE` | ID bits [5:4] on the SEP and SMC inbound ports: each crossbar ID converter is built for 16 unique IDs (`smu.sv` 1058, 1082), so `axi_id_remap` drives its 4-bit table index zero-extended (`axi_id_remap.sv` 131, 198-200) | a converter built for more than 16 unique IDs |
| `SEP-EXTERNAL-ID` | ID bit 2 on the SEP external aperture port: the local crossbar prepends the initiator index above a 3-bit ID (`sep_local_axi_xbar_pkg.sv` 22-23, 141-145), and the load/store unit (bus-buffer index below four, `el2_lsu_bus_buffer.sv` 213), system bus and DMA (ID 0, `el2_dbg.sv` 756-790, `sep_dma_wrap.sv` 274-285) and the inbound remapper (four IDs, `sep_system_peripherals.sv` 642) never set it | an initiator of the external aperture with IDs of four or more |
| `ZEROER-WRITE-ONLY` | read ID bit 3 on the SMC's outbound path: the data accelerator mux puts the accelerator index there (`smc_data_accelerator_wrap.sv` 234-249; the zeroer is 1, `smc_pkg.sv` 334-335), the other input-fabric ports zero-extend into it (`prim_axi_id_prepend_wrap.sv` 35, 54; `axi_lite_to_axi.sv` 57-64), and the zeroer never reads (`zeroer.sv` 445-446) | a data accelerator at index 1 that reads |
| `EFUSE-SHIM-CSR-OKAY` | bit 0 of the response code of the SMC and SEP eFuse bank-control ports. The eFuse interface shim answers each from its register block (`efuse_interface_shim.sv` 82-111), which reports OKAY or SLVERR (`efuse_shim_ctrl_reg.sv` 209-213), so bit 0 is 0; bit 1 rises on an access past the register and stays graded | a shim that answers DECERR or EXOKAY |
| `EFUSE-SHIM-DEBUG` | bits 3, 4 and 12 of the eFuse shim debug bus (`efuse_interface_shim.sv` 577-584): design fact for bit 3, which none of the six read states (156-163) sets; bench scope for bits 4 and 12, the `prim_count` redundancy errors (118-137, 289-308), which rise only when the redundant counters disagree, a fault this bench does not inject | a read state machine with more than eight states, or counter fault injection |
| `DTP-CSR-OFFSET` | address bits 13, 15, 30 and 31 of the DTP CSR port. `smc_peripherals.sv` (762-789) subtracts the window base from the address and registers the result, so the port holds 0 or an offset inside the 4 KiB window (`smc_window_pkg.sv` 20) | a DTP window of more than 8 KiB, or a rebase other than the window base |
| `OTP-BRIDGE-DEPTH` | the AW, W and AR ready of the SMC and SEP OTP JTAG bridge ports. Each is the spill-register ready of the eFuse wrapper's access-control demux (`smc_efuse_wrapper.sv` 232-248, `sep_efuse_wrapper.sv` 306-322: every channel spilled into two slots), which falls only with both slots full, and the bridge sends no new request before the previous response is back (`tdr2axi.sv` 245-282 with MaxRequests 1; `axi_lite_from_mem.sv`) | an OTP bridge that keeps more than one request in flight |
| `BENCH-NO-ECC-INJECTION` | bench scope: `smc_ras_o.cluster_ded`, a registered OR of the SMC cluster's uncorrectable ECC flags (`smc_4core_cpu.sv` 191-196); this bench cannot corrupt a cluster memory word | an ECC injection path such as the SMC bench's `tb_cpu_ecc_poke_*` (`hw/sys/smc/dv/tb/tb_top.sv` 1087-1088) |
| `SMC-EXTERNAL-WINDOW` | address bits [29:23] of the SMC external window: the SMC peripheral crossbar sends only `0xC040_0000`-`0xC07F_FFFF` there (`smc_periph_axi_lite_xbar.sv` 145-149) | an SMC external window that moves or grows past 4 MiB |
| `XBAR-CONNECTIVITY` | the crossbar output ID carries the input port index in bits [9:8]; `smu_axi_xbar_pkg.sv` (127-133) routes ext_in (port 2) nowhere near `ext_out` and smc_out (port 1) nowhere near `smc_in`, so bit 9 on `ext_out` and past it, and bit 8 on `smc_in` and past it, stay 0 | a connectivity matrix that adds either route |
| `APERTURE-ALIGNMENT` | `smc_base_config.rdl` requires GLOBAL_BASE to be aligned to REGION_SIZE, which is read-only at 16 MiB, so a legal base keeps bits [16:0] at 0, and with them rule start and rule end bits [16:0]. Takes only those base, start and end bits; the size port is under `REGISTER-FIXED` | a REGION_SIZE that software can set below 128 KiB |

### SEP and DTP wrapper records

`sep_dtp_wrap` holds the SEP and the DTP and routes their ports, and `smu`
carries most of those nets once more. The file's `sep_dtp_wrap` section and its
second `smu` section take only the bits the raw report marks uncovered, in the
direction it marks missing. A class has one of three grounds. The RTL or an
integration tie-off holds the bit constant. Or the SMU only routes the bit and
the test the class names grades it on the owner's bench. Or, for `AXI-USER`
alone, the bit is a sideband the SMU copies and no SMU logic reads.

A bit that is constant 1 behind a resettable flop is not constant: it rises
with the first transfer and falls on the next reset. No class in this table
takes such a bit.

| Class | Fact | Retired by |
|---|---|---|
| `ABR-ADDRESS-PAD` | the zero-extension bits of the Adams Bridge memory addresses. The INST0 address is 10 bits wide and the INST1 address 6 bits (`abr_params_pkg.sv` 64-68), and `sep_crypto_abr_wrapper.sv` (302-317, 327-342) casts both to the 11-bit port field (`sep_crypto_pkg.sv` 253-263), so INST0 bit 10 and INST1 bits [10:6] are 0 | a memory of more than 1024 words on INST0 or 64 on INST1 |
| `MEM-MACRO` | the used address bits, enables and data of the Adams Bridge memory ports. `sep_dtp_wrap.sv` (673-674) connects `abr_mem_req_o` and `abr_mem_rsp_i` whole between `u_sep` and the wrapper's own ports, `smu.sv` and `smu_wrapper.sv` carry them whole to the macros in `hw/top/sep_ip_integration.sv`, and no SMU logic reads or drives a field. The ports have no parity field. The SEP bench grades the stored words through the results computed from them: the public key in `sep_abr_mldsa_keygen_kat_test`, the signature and the verify verdict in `sep_abr_mldsa_sign_verify_kat_test`, and the keys, ciphertext and shared key in `sep_abr_mlkem_kat_test` (`hw/sys/sep/dv/testlists/crypto.toml`) | an SMU process on these ports, or the macros moving under `u_smu` |
| `MEM-MACRO` | the OTBN instruction and data memory ports. `sep_dtp_wrap.sv` (667-671) connects `sep_crypto_pka_imem_sram_*` and `sep_crypto_pka_dmem_sram_*` whole between `u_sep` and the wrapper's own ports, `smu.sv` and `smu_wrapper.sv` carry them whole to the macros in `hw/top/sep_ip_integration.sv`, and no SMU logic reads or drives a field. The SEP bench grades them: `sep_otbn_load_checksum_read_test` writes and reads back the first, a drawn and the last word of both memories, which covers address and data, and `sep_otbn_compute_rand_test` compares data memory and ERR_BITS with a model, where a wrong integrity bit raises an error (`hw/sys/sep/dv/testlists/crypto.toml`) | an SMU process on these ports, or the macros moving under `u_smu` |
| `MEM-MACRO` | SEP boot ROM address bits and read-data bit 32, a data bit: each word is 64 data bits below 8 parity bits (`sep_pkg.sv` 323, 352). `sep_dtp_wrap.sv` (655-656) connects the ROM port straight between `u_sep` and the wrapper's own port, and no SMU logic reads or drives a bit; which words are fetched follows from the ROM image. The SEP bench grades both in `sep_boot_rom_aperture_sweep_test`, which compares loads across an image of seeded words with the image (`hw/sys/sep/dv/testlists/memory.toml`) | an SMU process on this port, or the macro moving under `u_smu` |
| `MEM-MACRO` | SEP ICCM write-data bits. `sep_dtp_wrap.sv` (649-650) connects the TCM port straight between `u_sep` and the wrapper's own port, and no SMU logic reads or drives a bit; the bits left open are the ones the loaded firmware image holds constant. The SEP bench writes and reads back every ICCM address bit and each stored bit, check bits included, in `sep_tcm_dma_aperture_ecc_test` (`hw/sys/sep/dv/testlists/memory.toml`) | an SMU process on this port, or the macro moving under `u_smu` |
| `MEM-MACRO` | SEP Key Manager ROM and SRAM bits. `sep_dtp_wrap.sv` (687-690) connects both ports straight between `u_sep` and the wrapper's own ports, and no SMU logic reads or drives a bit; the words follow from the Key Manager image. The SEP bench grades ROM fetch and SRAM data in `sep_km_mem_smoke_test` and `sep_km_sram_scrambler_key_rand_test`, and the SRAM parity in `sep_km_fault_inject_rand_test_host_walk3`, where a flip on each of the four lanes is reported and a clean run raises no fault (`hw/sys/sep/dv/testlists/km.toml`) | an SMU process on these ports, or a macro moving under `u_smu` |
| `EXT-JTAG-TIED` | the inputs of an external JTAG block. `hw/top/smu_wrapper.sv` (458-470) ties the IC_RESET slices to the closed constants of lines 408-409 and the DMI TDR and CPU client TAP controls to 0, and the default configuration has JTAG_ENABLE 1 (`smu_pkg.sv` 213), which uses the JTAG block inside the SMU | an integration that connects an external JTAG block |
| `AXI-USER` | AXI user sideband words. The pulp crossbar and the ID converters copy them beside the channel (`smu_axi_xbar.sv` 105-136, `sep_dtp_wrap.sv` 762-821), and no SMU logic reads them, so a bit that does not move here hides no SMU function. Traffic from outside the SMU can carry other user values, so for the inbound requests and for every response the only ground is that nothing in the SMU reads the bits. On the requests the SEP and the SMC issue, bits [11:4] are also constant 0, because `sep_system_peripherals.sv` (318-351, 377-379), `sep_cpu.sv` (546-556) and `smc_output_fabric.sv` (282-326) assign a 4-bit source ID (`sep_pkg.sv` 536-539, `smc_pkg.sv` 300-303), and the whole word is 0 on the JTAG bridge port (`axi_lite_to_axi.sv` 39-67) | an SMU decode or remap that reads the user field |
| `SEP-INITIATOR-FIXED` | AXI attributes every SEP initiator on these ports drives as constants. Only the load/store unit, the debug module's system bus and the secure DMA reach the outbound and SMC paths (`sep_local_axi_xbar_pkg.sv` 139-145), and the SEP external and eFuse shim targets get nothing else either: the inbound port is routed there, but the SMU crossbar and the inbound window remap confine it to the 16 MiB SEP aperture at 0x1000_0000 (`sep_system_peripherals.sv` 550-563). The load/store unit issues AxLEN 0, INCR, AxLOCK 0, AxQOS 0, AxPROT 3'b001 and an ID below four (`el2_lsu_bus_buffer.sv` 213, 878-904), the system bus the same with ID 0 (`el2_dbg.sv` 797-828), and the DMA AxPROT 3'b001 (`sep_dma_wrap.sv` 85, 293-297) with FIXED and zero AxLEN, AxLOCK, AxQOS and ID (`axi_lite_to_axi.sv` 39-67). The crossbar puts an initiator index of at most 3 in ID bits [5:3]. So AxLEN, AxLOCK, AxQOS, AxBURST[1], AxPROT[2:1] and ID bits 2 and 5 cannot move; the outbound path sets AxPROT[1] from address bit 55 (`sep_system_peripherals.sv` 380-381) and it stays graded there | a SEP initiator that issues bursts, locks, QoS, non-secure or instruction accesses, or IDs of four or more |
| `SEP-INITIATOR-FIXED` | AxPROT[2:1] on the SEP eFuse bank-control port. The load/store unit, the system bus and the secure DMA drive AxPROT 3'b001 (`el2_lsu_bus_buffer.sv` 878-904, `el2_dbg.sv` 797-828, `sep_dma_wrap.sv` 85, 293-297), and the only other source, the OTP JTAG bridge, drives 3'b000 (`jtag_dmi2axi.sv` 27) | an initiator of this port that issues non-secure or instruction accesses |
| `SEP-EXTERNAL-ID` | ID bit 2 on the SEP external aperture port. The SEP local crossbar prepends the initiator index above a 3-bit initiator ID (`sep_local_axi_xbar_pkg.sv` 22, 32, 139-145); the load/store unit's ID is a bus-buffer entry index below four (`el2_lsu_bus_buffer.sv` 213), and the system bus and the DMA send ID 0 (`el2_dbg.sv` 797-828, `axi_lite_to_axi.sv` 39-67) | an initiator of the external aperture with IDs of four or more |
| `FIXED-OUTBOUND-ATTRIBUTES` | AxQOS, AxLOCK, AxBURST[1] and AxPROT[2] on the outbound path, and AxREGION on its SMC part, which no SMC initiator moves. The CPU's MMIO port has AxQOS 0, AxLOCK 0 and INCR (`OCAH4CORECluster_Queue1_AXI4BundleARW.sv` 124) and AxREGION 0 (`smc_4core_cpu.sv` 522, 526); the zeroer drives constants (`zeroer.sv` 402-424); the iDMA frontend zeroes every option but INCR and AxCACHE (`idma_generated.sv` 30969, 30987-30991); the log port and the JTAG bridge leave them 0 (`axi_lite_to_axi.sv` 39-67). The SMC input fabric sets AxPROT to 3'b001 for all of them (`smc_input_fabric.sv` 279-294, `smc_pkg.sv` 306), and the output fabric rewrites bit 1 only (`smc_output_fabric.sv` 134-135, 278-279). SEP traffic past the crossbar holds the same bits at 0 (SEP-INITIATOR-FIXED) | an initiator on the outbound path that programs any of these attributes |
| `EXT-TRNG-STREAM-TIED` | the external TRNG AXI-stream requests into the SEP. `hw/top/sep_ip_integration.sv` (721) assigns every stream '{default: '0}, so tdata, tstrb and tvalid are constant in this integration | an integration shell that connects an external TRNG stream source |
| `DECERR-SLAVE-RESPONSE` | the read data and response code of the SEP external aperture. `hw/top/sep_ip_integration.sv` (729-743) terminates the port in an error slave with DECERR and a constant read word, and `axi_err_slv.sv` (146, 197-198) drives both as constants | an integration that connects a peripheral to the port |
| `DECERR-SLAVE-RESPONSE` | the read data and response code of the external TRNG window. `hw/top/sep_ip_integration.sv` (709-719) terminates the port in `prim_axi_lite_err_slv`, whose response code and read word are parameters (`prim_axi_lite_err_slv.sv` 17-20, 94-96) that `axi_err_slv.sv` (146, 197-198) drives as constants | an integration that connects a TRNG to the port |
| `ATOP-DISABLED` | AXI atomic operations. `smu_axi_xbar.sv` (107) builds the crossbar with ATOPs(1'b0), `tb_wrapper_top.sv` (666) ties the inbound AWATOP to 0, and the SEP, SMC and JTAG bridge initiators issue none (`sep_cpu.sv` 558-561, `zeroer.sv` 408, `axi_lite_to_axi.sv` 39-47) | a crossbar built with ATOPs enabled |
| `AXSIZE-BUS-WIDTH` | AxSIZE[2] of the AXI4 channels. Every AXI4 channel in scope carries a 64-bit data bus (`smu_axi_xbar_pkg.sv` 31, the `smc_pkg` and `sep_pkg` channel types), and the AXI4 specification does not allow a transfer size wider than the data bus, so AxSIZE stays at or below 3 | an AXI4 channel wider than 64 bits |
| `REGISTER-FIXED` | SMC region-size port. `smc_base_config` REGION_SIZE.size is read-only at 0x0100_0000 (`hw/sys/smc/regs/blocks/smc_base_config/smc_base_config.rdl` 33-41), so every bit of the port is a constant | REGION_SIZE.size becoming software-writable |
| `REGISTER-FIXED` | SEP region-size bits of the register field. `sep_cpu_ctrl` SEP_REGION_SIZE.size is read-only at 0x0100_0000 (`hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl` 206-215), so bits [31:0] of the port are a constant | SEP_REGION_SIZE.size becoming software-writable |
| `REGISTER-WIDTH` | SEP region-size bits above the register field. `sep_cpu_ctrl` SEP_REGION_SIZE carries its size in bits [31:0] and reserves [63:32], so bits [55:32] of the port are zero-extension | SEP_REGION_SIZE.size widening past bit 31 |
| `SRAM-WMASK-ECC` | the write mask of the SEP SRAM. `memory_interface.sv` (495-496) assigns it all ones when ENABLE_ECC is set, because a word is stored whole with its check bits, and `sep.sv` (792) sets ENABLE_ECC for this memory | a SEP SRAM built without ECC, or a memory interface that writes part of an ECC word |
| `TRNG-WINDOW` | address bits 31, 30, 29, [27:24], 22, 21, 19, 18, 17 and 15 of the external TRNG window. The crypto interconnect sends only single-beat accesses to 0x1091_7000-0x1091_7FFF to that port (`sep_crypto_pkg.sv` 110-111), so the bits that are 0 in the window base never move. The bits that are 1 rise with the first request and fall on a reset of the `axi_cut` in front of the port (`sep_crypto_axi_interconnect.sv` 959-975), and stay graded | a TRNG window that moves or grows past 4 KiB |
| `JTAG2AXI-FIXED` | AXI attributes the DTP JTAG bridges drive as constants: AxID 0, AxLEN 0, INCR, AxLOCK 0, AxCACHE 4'b0010, AxPROT 3'b000, AxQOS and AxREGION 0 (`jtag_dmi2axi.sv` 27-28, 244-248; `tdr2axi.sv` 245-289; `axi_lite_to_axi.sv` 39-67), and the ID 0 that comes back in the response. `sep_dtp_wrap.sv` connects each bridge straight to its target port (476-481), and `dtp.sv` (531-589) overrides neither AxPROT nor AxCACHE. Only the bits those constants hold at 0 are taken | a JTAG bridge that programs any of these attributes |
| `EFUSE-SHIM-WINDOW` | address bits [31:30] and [28:3] of the SEP eFuse bank-control port. The window is the four bytes at 0x2000_0000 (SEP_EFUSE_SHIM_SIZE in `smu_pkg.sv` 242; `sep_local_axi_xbar.sv` 209-215 on the CPU side, `sep_efuse_wrapper.sv` 151-154 and 288-300 on the JTAG side), and only these two sides reach the port (`sep_efuse_wrapper.sv` 350-372). A 64-bit access is split into the words at offsets 0 and 4, so bit 2 can move and stays graded with bits [1:0] | a shim window of more than eight bytes, or one at another base |
| `RTL-CONSTANT` | the SEP SPI pad fields `sep_io_pkg::ot_spi_pad_map` (`sep_io_pkg.sv` 79-97) assigns a constant: enable 1, txd[7:4] 0, `dqs_oe_n` and `dqs_ie_n` 1, `dq_oe_n`[7:4] and `dq_ie_n`[7:4] 1, and the three `mem_rebar` pads 0. `sep_dtp_wrap.sv` (837-854) computes `sep_spi_pads` from that function and assigns each field to its `sep_spi_*` port; `-cm_noconst` does not see through the function call | `ot_spi_pad_map` driving one of these fields from a register or a port |
| `SEP-DEBUG-LANES` | constant bits of the SEP debug bus. `sep.sv` (1314-1408) packs literals into the lane of `axi_debug`[1] (1323) and above the 14-bit isolation state (1380), `ocah_debug_axi.svh` (13) puts 2'h0 on top of each AXI lane, the instruction fetch unit issues no write (`el2_ifu_mem_ctl.sv` 1215-1231), which fixes its write valid, WLAST and BREADY copies, the load/store unit ties WLAST to 1 (`el2_lsu_bus_buffer.sv` 892) and no register sits between it and bit 122 (`sep_cpu.sv` 566-748), and the program counter is halfword aligned (`el2_dec.sv` 601). Bits 28 and 29 copy the response code of the external aperture, which its error slave holds at DECERR (`hw/top/sep_ip_integration.sv` 729-743) | a debug lane that carries live status in one of these bits |
| `SEP-DEBUG-LANES` | three copies of instruction-fetch channel bits on the SEP debug bus (`sep.sv` 1314-1324, `ocah_debug_axi.svh` 7-19): read-response error bit 93 of the boot ROM lane, and read-address valid 102 and read-response error bit 109 of the SRAM lane. The SMU only passes the bus on to the SMC debug mux. The SEP bench grades the nets they copy: `sep_boot_rom_parity_test` requires SLVERR on a boot ROM fetch with bad parity, and `sep_cpu_demux_unmapped_fetch_test` requires the SRAM fetch and its SLVERR on an uncorrectable word (`hw/sys/sep/dv/testlists/memory.toml`) | SMU logic that reads a SEP debug lane |
| `SEP-DEBUG-LANES` | the ECC event bits [367:364] and bits [287:286], which copy trap cause bits [3:2], of the SEP debug bus (`sep.sv` 1326-1408). The SMU only passes the bus on to the SMC debug mux. The SEP bench compares both with the expected event and cause in `sep_tcm_ecc_cpu_trap_test`, and the ECC bits for DMA reads in `sep_tcm_dma_aperture_ecc_test` (`hw/sys/sep/dv/testlists/memory.toml`) | SMU logic that reads a SEP debug lane |
| `APERTURE-ALIGNMENT` | SMC aperture base bits no legal setting reaches. `smc_base_config.rdl` requires GLOBAL_BASE to be aligned to REGION_SIZE, which is read-only at 16 MiB (0x0100_0000), so a legal base keeps bits [16:0] at 0 | a REGION_SIZE that software can set below 128 KiB |
| `ID-REMAP-TABLE` | ID bits [5:4] on the SEP and SMC inbound ports past the crossbar's ID width converters. Each converter is built for 16 unique slave-port IDs (`sep_dtp_wrap.sv` 775, 799), so `axi_id_remap` drives its 4-bit table index zero-extended to the 6-bit port (`axi_id_remap.sv` 131, 199-200) | a converter built for more than 16 unique IDs |
| `DTP-CSR-OFFSET` | address bits 13, 15, 30 and 31 of the DTP CSR port. `smc_peripherals.sv` (762-789) subtracts the window base from the address and registers the result, so the port holds 0 or an offset inside the 4 KiB window (`smc_window_pkg.sv` 20) | a DTP window of more than 8 KiB, or a rebase other than the window base |
| `SEP-EXTERNAL-WINDOW` | address bits [31:30] of the SEP external aperture. The local crossbar sends only addresses above the eFuse shim window and below 0x4000_0000 there (`sep_local_axi_xbar.sv` 202-208), so both bits stay 0. Bit 29 rises with the first request and falls on a reset of the `axi_cut` in front of the port (`sep.sv` 494-509), and stays graded | a local crossbar rule that widens the external aperture |
| `XBAR-CONNECTIVITY` | the top bit of the crossbar's output ID, which carries the input port index (`ext_in` is port 2). `smu_axi_xbar_pkg.sv` (128-133) gives `ext_in` no path to `ext_out`, so on `ext_out` and past it that bit stays 0 | a crossbar connectivity matrix that routes `ext_in` to `ext_out` |
| `XBAR-CONNECTIVITY` | the low bit of the input-port index in the crossbar's output ID on the SMC port. `smu_axi_xbar_pkg.sv` (128-133) routes `sep_out` (port 0) and `ext_in` (port 2) to `smc_in` and not `smc_out` (port 1), so bit 8 stays 0 there | a crossbar connectivity matrix that routes `smc_out` to `smc_in` |
| `EFUSE-COMMAND-LENGTH` | bits [7:1] of the SEP fuse-command word count. The read and program interfaces ask for one word (`efuse_read_interface.sv` 143) and the sense for the whole shadow file, 256 words on SEP (`efuse_shadow_regs.sv` 43, 554-555; `sep_efuse_pkg.sv` 321, 330; `sep_efuse_wrapper.sv` 460), so only bits 0 and 8 move | a fuse-command source that asks for another word count |
| `OTP-BRIDGE-DEPTH` | the AW, W and AR ready of the SMC and SEP OTP JTAG bridge ports. Each is the spill-register ready of the eFuse wrapper's access-control demux (`smc_efuse_wrapper.sv` 232-248, `sep_efuse_wrapper.sv` 306-322: every channel spilled into two slots), which falls only with both slots full, and the bridge sends no new request before the previous response is back (`tdr2axi.sv` 245-282 with MaxRequests 1; `axi_lite_from_mem.sv`) | an OTP bridge that keeps more than one request in flight |
| `SEP-OTP-DBG-TIED` | the SMC and SEP OTP bridge terms of the SEP debug-disable vector. `sep_lifecycle_ctrl.sv` (274-275, 295-296) assigns both 1'b0 | `sep_lifecycle_ctrl` driving either term from the lifecycle state |
| `ZEROER-WRITE-ONLY` | read ID bit 3 on the SMC's outbound path. That bit is the index the data accelerator mux prepends (`smc_data_accelerator_wrap.sv` 249-279; the zeroer is 1, `smc_pkg.sv` 339), the other input-fabric ports zero-extend their IDs into it (`smc_input_fabric.sv` 187-265), and the zeroer never issues a read (`zeroer.sv` 415-425) | a data accelerator at index 1 that reads |
| `LOCKSTEP-ABSENT` | the SEP CPU lockstep control and status. `tb_wrapper_top.sv` (1856) holds the control at 0, and `sep_cpu.sv` (483-493) assigns the status 0 when the SEP CPU is built without RV_LOCKSTEP_ENABLE, which also keeps `sep_ras_o.lockstep_err` at 0 | a build with RV_LOCKSTEP_ENABLE |
| `EFUSE-SHIM-CSR-OKAY` | bit 0 of the response code of the SEP eFuse bank-control port. The shim answers from its register block (`efuse_interface_shim.sv` 82-111), which reports OKAY or SLVERR (`efuse_shim_ctrl_reg.sv` 209-213), so bit 0 is 0; bit 1 rises on an access past the register and stays graded | a shim that answers DECERR or EXOKAY |
| `RAS-CONSTANT` | sep_ras_o.entropy_pool_err. The entropy pool FIFO is built without hardened pointers (`sep_entropy_fifo.sv` 187-206, Secure 1'b0), so its error output is 0 (`sep_pkg.sv` 509) | an entropy pool with hardened pointers |
| `SEP-RAS-FAULT` | SEP error rails that rise only on a fault inside the SEP. `sep_dtp_wrap.sv` (725) and `smu.sv` pass the bundle on, and the SMU bench raises bus-error and alert rails of the bundle but injects none of the eleven faults named here. The SEP bench grades each rail: `token_match_fault` in `sep_efuse_token_match_fault_pic_test`, `entropy_fill_stall` in `sep_entropy_pool_aperture_test`, `km_correctable` in `sep_km_command_protocol_rand_test_shard2`, `km_uncorrectable` in `sep_km_cpu_protect_rand_test`, `boot_rom_parity_err` in `sep_boot_rom_parity_test`, `sram_ecc_ue` and `sram_ecc_ce` in `sep_sram_ecc_test`, and the four ICCM and DCCM rails in `sep_tcm_ecc_cpu_trap_test` (hw/sys/sep/dv/testlists/) | SMU logic that combines one of these rails, or fault injection on this bench |
| `SEP-OWNED` | CPU trace bits `sep_dtp_wrap.sv` (638) only routes. Trap cause bits [4:2] move with the interrupt and access-fault traps whose exact cause `sep_tcm_ecc_cpu_trap_test` compares on the trace port (`hw/sys/sep/dv/testlists/memory.toml`), and address bit 0 is constant because the program counter is halfword aligned (`el2_dec.sv` 601) | SMU logic that consumes the trace |
| `REGISTER-WIDTH` | read-data bits 26 and 30 of the DTP CSR port. No cross-trigger register has them: the matrix select word is 26 bits wide (DefaultNumCtmPorts in `dtp_pkg.sv` 20-29; `cross_trigger_matrix_reg.sv` 336) and the port registers end at bit 15 (`cross_trigger_port_reg.sv` 422-434), and the crossbar's error read word 0xBADCAB1E (`axi_err_slv.sv` 25) holds both at 0 | a cross-trigger matrix of more than 26 ports, or another error read word |

The other open bits of `sep_dtp_wrap` stay graded. The ones close to a class
above are:

- bits [22:17] of the SMC aperture base;
- bits [2:0] and 29 of the eFuse bank-control address and bit 1 of its response;
- AxREGION[3:2] and WLAST of the SEP external aperture, and address bit 29;
- the external TRNG address bits that are 1 in the window base, and BREADY and
  RREADY on that port;
- bit 11 of the DTP CSR address;
- BREADY on `smu_axi_out`, and AWREADY and ARREADY on the SEP's outbound port:
  four of the eight request slots behind that port are shared with the SMC, so
  the two together can fill them;
- the trap value and the upper program-counter bits of the CPU trace;
- the debug-bus bits outside `SEP-DEBUG-LANES`. BREADY and RREADY of the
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
