# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Releases before 1.0.0 are early-stage: public interfaces (register maps, RTL
ports) may change between minor versions. A patch stays compatible with the
minor release it updates.

## [Unreleased]

### Added

- DTP JTAG2AXI bridges are RISC-V Debug Modules: each bridge has a DTMCS and a
  DMI instruction (`SMC_OTP_DTMCS` `0x1B`, `SMC_OTP_DMI` `0x1C`, `SEP_OTP_DTMCS`
  `0x1D`, `SEP_OTP_DMI` `0x1E`, `SMC_DTMCS` `0x1F`, `SMC_DMI` `0x20`), and the
  System Bus Access registers issue the AXI transfers.
- `vendor/pulp-platform/riscv-dbg` vendors `tdr2axi` and the Debug Module
  sources it uses from `tenstorrent/tt-riscv-dbg`.
- `jtag_ptap` and `jtag_intf_unit` gain a `scan_rst_ni` port, which the DTP
  drives from its `scan_rst_ni` for the test-mode reset of the bridges.
- ROM init-file parameters name the `$readmemh` image a ROM holds from time 0:
  `BOOT_ROM_INIT_FILE` on `sep_wrapper` and `sep_ip_integration` for the SEP
  boot ROM, `ROM_INIT_FILE` on `smc_wrapper` and `smc_ip_integration` for the
  SMC CPU ROM, and `SEP_BOOT_ROM_INIT_FILE` and `SMC_ROM_INIT_FILE` on
  `smu_wrapper`. Each defaults to `""`, which loads nothing (#2748).
- `smu_cfg_t` fields `JTAG_TEST_RST_BYPASS_ENABLE` and
  `SMC_DM_TEST_RST_BYPASS_ENABLE`, 0 in both presets. With 1 and
  `test_en_i` = 1, the combined TRST replaces the PTAP scan-control resets, and
  `scan_rst_ni` replaces the SMC CPU debug-module reset. A full `smu_cfg_t`
  struct literal that has no `default:` needs a value for both fields; 0 keeps
  the behaviour of earlier releases.

### Changed

- The SEP watchdog, Secure DMA, AES, HMAC, KMAC and OTBN register bridges
  answer a write with no byte strobe set with OKAY and do not write the
  register. Such a write is the unstrobed half of an 8-byte write that
  selects only one 32-bit register. These bridges answered it with SLVERR,
  set the block bit of `PERIPH_BUS_ERR_STATUS` or
  `DMA_BUS_ERR_STATUS.reg_path_err`, and raised the bus-error interrupt.
- A JTAG2AXI bridge that its `dbg_disable_i` field disables answers each AXI
  access from an error slave with DECERR (`sbcs.sberror` = 2) and sends no
  request to its target. Its registers stay accessible. The three bridge fields
  of `dbg_disable_i` are synchronized to `clk_i`.
- The JTAG2AXI bridges reset from `rst_n_i` only; TRST and Test-Logic-Reset
  reset their DTMCS and DMI registers.
- The default of `JTAG_OCH_VER`, which the `och_ver` field of JTAG_CAPS
  reports, is `8'h01`. This value identifies the PTAP instruction map with the
  DTMCS and DMI instructions of the JTAG2AXI bridges. The instruction map
  before it has `8'h00`.
- In test mode (`test_en_i` = 1), `scan_rst_ni` now also resets the
  synchronizer stages of each `prim_sync_reset` instance, the eFuse release
  synchronizer, and the SMC CPU core and uncore resets. With `test_en_i` = 0
  nothing changes. The integration must qualify test mode with the life-cycle
  state; test mode must not be available in a life-cycle state in which the
  SMC is held.

### Removed

- PTAP instructions `0x1B` to `0x2C` of the previous JTAG2AXI bridge: the
  `*_JTAG2AXI_CAPS` registers and the `*_AXI_SINGLE_OP`, `*_AXI_SERIES_CTRL`,
  `*_AXI_SERIES_DATA_INCR`, `*_AXI_SERIES_DATA_NO_INCR` and
  `*_AXI_SERIES_DATA_WITH_ERROR_STATUS` registers. Instructions `0x21` to `0x2C`
  select BYPASS.
- The `*_RD_PL_DEPTH` and `*_WR_PL_DEPTH` parameters of `jtag_ptap`,
  `jtag_intf_unit` and `dtp`, and the `SMC_OTP_RD_PL_DEPTH`,
  `SMC_OTP_WR_PL_DEPTH`, `SMC_RD_PL_DEPTH` and `SMC_WR_PL_DEPTH` fields of
  `smu_pkg::smu_cfg_t`.
- The simulation-only `+rom_bin64` / `+rom_hex` loader and zero fill of the SMC
  CPU ROM in `OCAH4CORECluster_rom_ext`. An integration that preloaded the ROM
  with those plusargs sets `ROM_INIT_FILE` (`SMC_ROM_INIT_FILE` on
  `smu_wrapper`) to a `$readmemh` image instead. With the default `""` nothing
  writes the ROM, so a four-state simulator reads X from it (#2748).

### Fixed

- OTBN `UrndNoReseedOnReset_A` failed on the clock edge where OTBN's reset
  asserted, as every SEP reset of a running OTBN does, although `seed_en_q`
  was correctly 0. Simulations that reset a running SEP had to turn it off.
- CSRNG decoded only bits [2:0] of the application command, so the reserved
  `acmd` values 0x9 to 0xD ran as Instantiate, Reseed, Generate, Update and
  Uninstantiate. Every `acmd` with bit 3 set now acknowledges with
  `INVALID_ACMD` and sets `RECOV_ALERT_STS.CMD_STAGE_INVALID_ACMD_ALERT`.
- A command error on the CSRNG software instance set its bit in `HW_EXC_STS`
  (bit 2 in SEP) and raised `INTR_STATE.cs_hw_inst_exc`. Both now report the
  hardware instances only; `SW_CMD_STS` reports the software instance.

## [0.7.0] - 2026-12-01 (Beta)

### Added

- SMC supplementary fuse region: `smu_cfg_t.SMC_SUPPLEMENTARY_FUSE` gives its
  window, word count and lock regions; its shadow file sits behind the same
  JTAG mux and lifecycle policy as the harness map, and the new SMU output
  `smc_supplementary_shadow_regs_o` carries it to adopter logic (#3487).
- SMU output `feat_ctrl_o`, the SEP lifecycle feature-control vector that
  `FEAT_CTRL` reads, so adopter debug, DFT and function features can be gated
  on it; all ones when `CFG.SEP` is 0 (#3739).
- `smu_cfg_t.SMC_CHIPLET_TYPE` sets `CHIP_CONFIG.CHIPLET_TYPE`, which the SMC
  ROM combines with the `ADDR_SEL` straps into the fallback I2C/I3C address;
  the default stays 0 (#3815).
- SMU input `isolate_req_ack_i[31:0]`: the isolate sequence ends its wait once
  every subsystem enabled in `ISOLATE_REQ_SMCEN_REG` acknowledges, and the
  `ISOLATE_REQ_FLR_COUNTER_VALUE` count becomes a timeout. With the
  acknowledges tied low the full count runs, as before. The new
  `ISOLATE_REQ_ACK_CAPTURE` and `ISOLATE_REQ_VIS.cool_reset_cause` (none, pin,
  sequence acknowledge, sequence timeout) tell boot firmware what ended the
  last cool reset (#3985).
- Cross trigger toggle mode: each trigger is one level change on a single wire,
  with no pulse-width agreement and no acknowledge. Internal cross trigger lanes
  select it per lane (#3898, #3899).
- `memory_interface` `READ_FLOP_STAGES` registers macro read data and valid for
  long SRAM and ROM read paths; `smu_cfg_t.SEP_SRAM_READ_FLOP_STAGES` and
  `SEP_BOOT_ROM_READ_FLOP_STAGES` set them for the SEP, 0 by default (#4119).
- TRNG ring oscillators sit in one module, `entropy_rosc_array`, that a build
  can replace with a hard macro under the same name; the Bender target
  `entropy_rosc_stub` selects a loop-free stand-in for synthesis. The
  Integrator Guide states what a replacement must meet (#3905).
- SEP debug bus: AXI handshake lanes for the SMN, CPU, DMA, SMC and external
  ports, and the eFuse and crypto isolation FSM states (#3970).

### Changed

- SMU top level: `cfg_flr_pf_active_i` is renamed `isolate_sequence_trigger_i`;
  it starts the isolate-then-cool-reset sequence for any cause, with the same
  behaviour (#3985). New ports `isolate_req_ack_i`, `feat_ctrl_o` and
  `smc_supplementary_shadow_regs_o` (#3985, #3739, #3487).
- SMC eFuse map: `LOCKS` is renamed `HARNESS_LOCKS` and `SUPPLEMENTARY_LOCKS`
  takes `0x8`, so every later field moves up 8 bytes (`JTAG_PUBLIC_IDENTITY`
  `0x10`, `I2C_I3C_ID` `0x30`, `SMC_CONFIG` `0x78`, `OCCP_TRANSPORT_TIMEOUT`
  `0x80`) and the spare area shrinks (#3487).
- SMC `CHIP_CONFIG.CHIP_ID` is renamed `CHIPLET_TYPE`, with the encoding 0
  memory, 1 CPU, 2 AI compute, 3 Ethernet, and the `CHIP_ID[3:0]` strap fields
  are named `ADDR_SEL`; the pins keep their names (#3815).
- `XTRIG_INT_CT_MODE` (`cross_trigger_network`, `dtp`, `smu_cfg_t`) holds one
  `cross_trigger_port_pkg::ctp_int_cfg_t` per lane, a 2-bit mode and the
  stretch, instead of one bit. A value written for the old vector does not
  compile; `CtpIntCfgDefault` keeps the previous default. The core input
  `mode_wire_or_i` becomes `mode_i`, and `dtp_pkg::DefaultIntCtMode` is removed
  (#3898, #3899).
- eFuse command interface: `FUSE_COMMAND_PROGRAM_READ_BACK` is removed and
  `fuse_command_e` is 1 bit wide (READ, PROGRAM). Read-back verification
  belongs to the adopter shim, and `EFUSE_PROGRAM_CTRL` bit 18 is reserved
  (#3583).
- A write to a write-locked or a read of a read-locked eFuse shadow field, and a
  JTAG eFuse access the lifecycle gate blocks, complete with SLVERR instead of
  OKAY or DECERR; the data stays `0xBADCAB1E` (#3581).
- Every SMC initiator issues AxPROT `0x1`. The output paths set NS: 1 through
  the Xvisor remap, the inverse of address bit 55 through the M-mode remap and
  the direct path (#4023).
- SEP `sep_ras_t.periph_bus_err` gains the SPI host bit, and SPI host
  register-bus faults set `PERIPH_BUS_ERR_STATUS.spi` (#4048).
- SMC debug bus: the lanes that duplicated CSR-visible state (writeback PCs,
  interrupts) carry AXI handshakes and the zeroer, iDMA, OCTS, CPU zero-fill,
  I2C and eFuse FSM states; the SEP drops lanes duplicating PIC and token-match
  state. The SMC lane map, CLA action codes and DST trace format are documented
  (#3970, #4022).
- The SEP VeeR EL2 core uses `load_to_use_plus1`, giving the DCCM read paths
  an extra cycle at the cost of one stall when an instruction uses the load
  just before it (#4019).
- The SMC cluster reset synchronizers take `scan_rst_ni` under `test_en_i`
  (#3865).
- `prim_axi_lite_to_apb_single` takes struct ports instead of interfaces
  (#3986).
- SEP ROM applies the `STATUS_RPT` fuse policy (force on, force off, follow the
  strap) to the status ring (#3765). The SMC ROM no longer touches the
  adopter-owned GPIO `hw2_ovrd` aperture (#4078).
- CDC and RDC: the SMC and SEP pad-boundary constraints apply only at the
  block's own top, synchronized reset roots are declared on the stage output
  port, and the SMU waivers take `PREFIX` tokens, so they hold when the SMU sits
  under an integrator's top (#3973, #3975, #3980).
- Documentation: CLA event encodings, the held CLA debug interrupt, DST sink
  read pointer and timestamp tie-off (#3858, #3859, #3860, #4021); SMC core
  physical memory attributes (#3913); `ext_boot_seq_done_i` held until every
  SMC memory, L1 caches included, is safe (#3914); eFuse done-bit and refused
  start behaviour (#4056); I2C `FIFO_ERROR`, `TSU_DAT` and `T_BUF` (#3709,
  #3710, #3911); SEP behaviours previously unstated (#4047); the Class 2 scan
  rule at `secure_tm` = 0 (#4058); and corrections to the SMC programmer's guide
  on CLINT, eFuse shadow refresh, `LOCKS`, reset vector and straps (#3753,
  #3754, #3755, #3820, #3821).

### Removed

- SEP eFuse `ROM_CTL` fields `rom_endianness_ctrl` and `rom_swap_ctrl`. No SEP
  logic read them. `ROM_CTL` is now reserved; its offset and lock slot are
  unchanged (#3883).

### Fixed

- SMC ROM halted after an MBIST abort even with `SMC_CONFIG.dft_ignore_error`
  set, and every hart, not only the boot hart, ran the memory checks (#4016).
- SEP ROM left the class key in memory after an `aes_init()` failure, and
  reported `MANIFEST_LOAD_START` once more than the slots it tried (#3784).
- `FuseCommandReadWordCountValid_A` failed every boot sense with supplementary
  fuse words (#4093).
- SMC DCache marked uncached responses X when unrequested byte lanes were X
  (#3965).

### RTL bugs

RTL bugs fixed on `main` since v0.6.0, each with the pull request that fixed it.

- CSRNG `HW_EXC_STS` cleared one cycle after a hardware instance exception,
  so software read 0 (#3733).
- CSRNG CTR_DRBG V counter saturated at V[31:0] = `0xFFFFFFFF` instead of
  wrapping, so a Generate repeated its last block (#3732).
- A TRNG reset zeroed an EDN word already acknowledged to AES, KMAC or OTBN,
  which took 0, and OTBN RND failed its FIPS check (#3731).
- Entropy source `ANY_FAIL_COUNT` counted the last failing health-test window
  again at the end of the clean window after it (#3730).
- Entropy source raw-noise observe FIFO could repeat a sample, and lose the
  next, when a sample-clock edge landed just before a `clk_i` edge (#3740).
- Entropy source raw-noise observe FIFO wrote each word before its 32nd sample,
  so the first word after a restart had a 0 in bit 0 (#3729).
- JTAG2AXI: a series read dequeued on the `SERIES_CTRL` update edge returned
  the previous programming's word to the new one (#3629).
- eFuse transient RMA: a CHIPLET token match blocked because `RMA_SIP` was not
  yet set used up the update, so a later match needed a reset (#3915).
- SMC peripheral clock gating stopped the I2C, UART, I3C, AVSBus or telemetry
  clock with an access in flight, which hung that access until a primary reset
  (#4055).
- Deselected SMC UART, I2C and I3C input pads returned 0, so a disabled UART
  received breaks with `MSR.CTS` set and tied-off SMBus inputs read asserted
  (#3711).
- The SMC CLA clock-stop interrupt (PLIC source 321) stayed asserted with no way
  to acknowledge it (#3857).
- SEP SPI host register-bus integrity faults reached no status bit, interrupt
  or RAS output (#4048).
- SMC direct outbound requests left secure whatever their target (#4023).

## [0.6.0] - 2026-11-07 (Beta)

### Added

- SEP secure DMA zero-fill opcode, `CONTROL.OPCODE` 4 (#3081).
- SMC cluster MMIO covers I3C instance 5 at `0xC003F000`, which took an access
  fault (#3362).
- SMC PWM controller (OpenTitan PWM, 4 channels) at `0xC000C000`, driving GPIO
  59-62 (#3624).
- Alias remap debug: per-channel miss flags `no_write_hit` and `no_read_hit` in
  the SMC and SEP debug buses, which could not tell a miss from a hit on the
  last region (#3165).
- `MODPREFIX` names the modules in the CDC, RDC and synthesis constraints, so
  RTL with prefixed module names only needs it set (#3687).
- Yosys synthesis swaps in IHP SG13G2 implementations of the prim cells, from
  `flows/synth/pdk` (#3043).

### Changed

- SMU top level: the GPIO pad ports widen from 65 to 67
  (`smc_pkg::NumGpioWraps`; GPIO 0-62 bonded, 63-66 unbonded). The PWM takes
  GPIO 59-62, which were two reserved pads and Cool Reset In and Out; Cool Reset
  and every pad after it move up by two (#3624).
- SMU top level: the SMC RAS outputs `smc_cluster_ded_o`,
  `smc_wdt_first_timeout_o` and `smc_wdt_second_timeout_o` are grouped into
  `smc_ras_o` (`smc_pkg::smc_ras_t`), which adds the AXI hang timeouts, the
  eFuse lifecycle integrity error and the UART and I2C integrity errors. A new
  `sep_ras_o` (`sep_pkg::sep_ras_t`) exports the SEP lockstep, watchdog, ICCM
  and DCCM ECC, Key Manager, DMA, crypto, bus and entropy faults, and is 0 when
  `CFG.SEP` is 0. `lc_sigint_err_o` is the OR of both structs' `lc_sigint_err`
  (#3339). `smc_ras_o.cluster_ded` is not held (#3500).
- SMU memory interfaces answer every read on the next clock and carry the macro
  clock in the request: the SEP SRAM and boot ROM (now `sep_boot_rom_req_t` and
  `sep_boot_rom_rsp_t`), Key Manager ROM and SRAM, I3C DAT, DCT and RLT
  memories and trace sink RAMs gain a `clk` field and drop `gnt`, `rvalid`,
  `rerror` and `q_valid` where they had them. The SEP SRAM request is
  `{clk, req, we, addr, wdata, wmask}` (#3360). Each memory clock, including
  the trace, I3C and Adams Bridge ones on packed-array ports, is constrained as
  a generated clock (#3360, #3579).
- SEP outbound traffic sets its security state and source ID per path: the AP
  output remap forces NS to 1, and the SMU aperture and addresses at or above
  4 GiB take NS from the inverse of address bit 55. `output_remap` gains
  `PROT_NS_OVERRIDE_EN`, `PROT_NS_OVERRIDE_VAL` and `PROT_NS_FROM_ADDR_EN`, off
  by default (#3225).
- Register blocks answer SLVERR only past their end, and OKAY in gaps and
  between instances of arrayed blocks (#3514, #3518). SMC writes past the unit
  extents and into the `misc_wrap`, `i2c_wrap`, `uart_wrap` and
  `uart_log_engine_wrap` gaps are declared DECERR, which the crossbars already
  answered; the RDL and memory map said SLVERR (#3294).
- SEP ROM memory clears, including the SRAM scrub, use the secure DMA zero fill
  and read back their first, middle and last words; a failed clear stops the
  boot (#3631).
- eFuse read and program interfaces refuse a command to a locked target, or any
  command in secure test mode, before issuing it; a command already in flight
  completes (#3315). The SHA digest sticky bits are flops instead of latches
  (#3304).
- `prim_sync_reset` goes through the `ocah_prim_generic` technology swap and
  uses the prim synchronizer cells (#3193).
- SEP watchdog reset clears the bite, and a cold reset must follow every
  watchdog timeout (#3341). The SMC second-stage watchdog flag is qualified by
  the first-stage timeout (#3502).
- SMC fabric demuxes look up the full AXI ID, so IDs sharing their low bits no
  longer stall each other across ports (#3308).
- `test_en_i` drives the SEP clock-gater and AXI cell test inputs and the
  scan-reset bypass of the CDC primitives, which were tied to 0 (#3221).
- SEP `LC_STATE` resets to `0x0F`, the INVALID hold before fuse sensing (#3450).
- Configuration checks run at elaboration through `OCAH_ASSERT_STATIC` (#3034).
- Integrator Guide: `smu_axi_in` carries no AXI atomics (#3591), the SMU
  forwards illegal AXI burst encodings unchecked (#3593), and the NS and source
  ID contract at the SMU AXI boundary is stated (#3585).
- AVSBus controller cites PMBus 1.3 Part III (#3394).
- AoU RTL moves to upstream 080724c. `AOU_TOP` gains `O_LP_LINKERROR` and
  `INT_FDI_LINK_DOWN` and loses `I_SW_DEACTIVATE_START` and `I_SW_RETRAIN_REQ`;
  nothing in this tree instantiates it (#3274, #3412).

### Fixed

- SMC ROM: the hex image failed to build when `.rodata` ended 4 bytes off an
  8-byte word (#3271).

### RTL bugs

RTL bugs fixed on `main` since v0.5.3, each with the pull request that fixed it.

- SEP Boot ROM set FIPS lock with the entropy FIFO enabled, so later software
  could read the DRBG seed (#3402).
- Key Manager wipe left keys already delivered to the crypto engines valid
  (#3260).
- Any write with a byte strobe set cleared SMC FLR isolation (#3359).
- TRNG divider and downsample counters loaded their CSR values asynchronously;
  they count up to them (#3413).
- Scratchpad and BEU accesses hung while an SMC core was held in reset (#3319).
- Zeroer changed WLAST while WVALID was high (#3626).
- `rr_arb_tree` left its round-robin register undriven with `FairArb=0`
  (#3398).
- SEP secure DMA set `STATUS.ABORTED` while granted writes could still land
  (#3163).
- Narrow AXI-Lite writes at byte lanes 1-3 reached TL-UL unaligned and were
  dropped with SLVERR (#3164).
- Mailbox `WIRQT` and `RIRQT` were declared 8 bits wide, so their generated
  collateral dropped the upper bytes (#3076).
- SMC DMA clock gate waited for its busy hysteresis instead of opening as soon
  as the DMA had work (#3516). iDMA read-write coupler channel fix (#3025).
- I2C bus timeout mid-byte corrupted the next transaction (#3166).
- SEP entropy-path counter and FSM faults reached no alert, and simulations with
  assertions failed at time 0 (#3326).
- SEP Boot ROM accepted the SMC invalid manifest offset (#3511) and misaligned
  boot storage addresses (#3261), and could skip the halt on a failed memory
  check (#3401).
- SMC firmware let the SEP reset hart 0 with stores still in its D-cache
  (#3503).
- SMC DFD register accesses hung while `DEBUG_CTRL.cg_en` stopped the DFD
  clock; they now get SLVERR (#3310).
- Isolated SEP 64-bit reads returned `0x1501A7ED` only in the lower 32 bits,
  with zeros above (#3305).
- A zero-size SEP or SMC aperture broke the SMU crossbar's `addr_decode` rule
  check, raising runtime errors on every SEP production boot (#3273).
- The SMU eFuse shim size check used the example `smc_external` RDL's size
  instead of the `smc_external` window (#3485).
- OTBN `LOAD_CHECKSUM` advanced on host reads of IMEM and DMEM, so reading back
  a loaded program failed the load check (#3677). The SEP mock OTP key
  responder acknowledged after OTBN had dropped its request (#3676).
- Key Manager ROM entered the unrecoverable fault path with IRQs unmasked
  (#3332), let its ISR send stale TX words during RX overflow recovery (#3395),
  never cleared `IRQ_STATUS.otp_change` (#3397), and handed over with the
  scramble's write-lock errors set (#3691).
- Telemetry receiver dropped the first byte of a message whose first beat came
  in the cycle after the previous message ended (#3313).
- UART: an input already asserted at reset made the first MSR read report a
  delta and raise the modem status interrupt (#3312).
- I2C ignored `CTRL.LLPBK` on `smbalert_ni` in controller mode (#3311).

## [0.5.3] - 2026-10-09 (Beta)

### Added

- Native arm64 container image, published with the amd64 one under the same
  tag, so arm64 hosts such as Apple silicon no longer emulate x86_64 (#3012).
- `scripts/docker-run.sh` commands to list, refresh, prune and remove local
  images, and `OCAH_IMAGE_FALLBACK=main`, which runs the image CI last verified
  on `main` while a checkout's image is unpublished (#3027).

### Changed

- Documentation links point at `docs.tenstorrent.com/tt-oca-harness` (#3011).
- SMU inbound AXI port registered, which adds a cycle of latency, and SMU and
  SMC I/O delay constraints refreshed (#3007). I/O delay budgets come from a
  shared `io_delay_budgets.tcl` (#3024).
- Starting guide: memory requirement raised for synthesis, with a warning for
  synthesis on macOS (#3026).
- SEP Boot ROM: obsolete SPI pad-select hook removed (#2998).
- `peakrdl-rawheader` floats from 0.2.9, and the include-guard rewrite is
  dropped. Generated headers are unchanged (#3003).
- SMC regblock-wide scoreboard grades write responses (#2972).
- DV dashboard: each run gets its own trend point (#3006).
- Container images for amd64 build on the standard GitHub runner (#3017).

### Fixed

- Container: `HOME` set, so Verilator builds through `ccache` work under Podman.
  SMC DV runs failed with `ccache: error: not an absolute path: ""` (#3016).
- Container: Python packages that load native libraries work in the image
  without bundled uv dependencies, which now includes GNU coreutils (#3010).
- Container: `make format-nix` warns to run on the host instead of failing
  (#3023).
- `scripts/docker-run.sh` finds a loaded image with Docker 29 and later
  (#3015).
- Missing `make` aliases restored, and documented `CHECK=1` settings honoured
  (#3013).
- Documentation: the `vale` acronym check no longer times out, and PDF builds
  set a UTF-8 locale (#3021).
- DV: personal access tokens are redacted in environment snapshots (#3018), and
  host paths and host names are kept out of dashboard data (#3019).
- DV: `sep_km_handover_test` waits for the key-manager handover before the warm
  reset (#2997), and `smu_jtag_reset_override_test` waives the crypto EDN
  request-hold checks (#2917).

### RTL bugs

RTL bugs fixed on `main` since v0.5.2. Each entry is the issue and the pull
request that closed it.

- SEP secure DMA drove AxPROT 0, so AXI filters that pass the SEP CPU rejected
  its transfers. It now drives privileged secure data (#2995, #3005).

## [0.5.2] - 2026-10-08 (Beta)

### Changed

- SMC and SEP production ROMs take register definitions and SMC window offsets
  from the generated headers instead of hardcoded copies (#2992, #2994, #2549).
- The two longest SEP key-manager tests log less and run in under half the
  time (#2996).
- Weekly issue summaries close the earlier ones again (#2987).

### Fixed

- Container: `perl` on `PATH`, which cocotb's Verilator runner needs. DV runs in
  the container failed with `No such file or directory: 'perl'` (#3000).
- Starting guide: Podman machine on macOS sized to the memory requirement. The
  2 GB default fails firmware builds with `Killed signal terminated program lto1`
  (#2993).
- Starting guide: `run_dv.py` examples use the `smc` DUT and describe only wave
  options that exist (#2999).

### RTL bugs

RTL bugs fixed on `main` since v0.5.1. Each entry is the issue and the pull
request that closed it.

None.

## [0.5.1] - 2026-10-07 (Beta)

### Added

- Hang-detector status register, so software can identify which detector hung
  (#2944, #2367).
- Vivado elaboration flow for the emulation view, enabled for the SMU (#2954).
- `make update-integration-filelists` as the single entry point for
  `integration/filelists/` (#2931).
- SystemRDL `desc` text in the generated C headers (#2924).
- AXI VIP slave that serves several outstanding requests (#2964).
- DV scenarios for wide register-block strobes (#2923, #2940), the I3C5 CSR
  window from the SMC CPU (#2961), and an LC signature fault (#2959).
- SEP phase 3 verification plan and its phase 2 coverage groups (#2970).
- DTP DV bench prepared for publication, with its AXI responder patches in the
  shared VIP (#2980, #2968).
- Virtual-platform jobs as pull-request gates (#2981).
- Podman on macOS in `scripts/docker-run.sh` (#2979).
- Repository links in the documentation site header (#2952).
- Weekly issue summaries, charts, and a dedicated discussion category
  (#2930, #2947, #2948).

### Changed

- SMC external window split into mandatory and supplementary regions (#2922).
  The virtual platform follows the new strap and PVT offsets (#2976).
- SEP virtual-platform suite reduced to the critical smoke tests (#2919).
- Generic prim cells stay on the emulation filelists (#2951).
- `peakrdl-rawheader` 0.2.8 replaces the local svpkg template. Generated raw
  C header macro names are unchanged (#2939, #2901).
- SEP regression drops data-only reseeds and shortens the key-manager share
  walk (#2936).
- Starting guide leads with the prebuilt container (#2982).
- Release policy stated as semantic versioning (#2932).
- SEP threat model, SEP SPI, and SMC CPU sections clarified (#2918). The SMU
  AXI4 crossbar outline is dashed where the SEP is (#2945, #2933).
- DV comment hygiene across SMC, SMU, SEP, and DTP
  (#2955, #2957, #2958, #2962, #2965, #2966, #2967, #2974).

### Fixed

- GPIO interrupt lines sized from the total wrap count, so every wrap reaches
  the peripheral interrupt output (#2950).
- Each Bender source is listed once. `make lint-bender-sources` fails when one
  manifest lists a path twice under targets that can match together
  (#2975, #2911).
- SMU elaboration. The cross-trigger mode localparam keeps the full function
  result, and the DTP port takes the slice (#2954).
- Output-delay constraints no longer sit on top of de-skew constraints (#2973).
- Parameter assignments that synthesis reads only when they occupy one line
  (#2941).
- Remaining CDC and RDC violations (#2984).
- SMC lint findings from the weekly checks (#2978).
- `.envrc` dev-shell override syntax (#2937).
- DV runner keeps the checkout and run provenance (#2934, #2900).
- DTP VCS unreachability list matches the current RTL (#2971, #2953).
- DTP coverage-tier and unreachability claims (#2943).

### RTL bugs

RTL bugs fixed on `main` since v0.5.0. Each entry is the issue and the pull
request that closed it.

None.

## [0.5.0] - 2026-10-05 (Beta)

First public release of the Open Chiplet Atlas (OCA) Harness.

### Added

- RTL for the OCAH subsystems — `smc`, `sep`, `smu`, `dtp` — with the reusable IP
  blocks and shared primitives they build on (`hw/common/`, `hw/ip/`).
- SystemRDL register descriptions and their generated collateral (SystemVerilog,
  C headers, IP-XACT, HTML/AsciiDoc), plus the register-generation flow.
- Documentation set — Technical Reference Manual, Integrator Guide, Getting
  Started, and per-subsystem datasheets — published to the project site.
- Integrator-facing register, IP-XACT and timing indexes under `integration/`.
- Lint, format and DV tooling, and a Nix-based reproducible environment with a
  container for the RISC-V firmware toolchain.

[Unreleased]: https://github.com/tenstorrent/tt-oca-harness/compare/v0.7.0...HEAD
[0.7.0]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.7.0
[0.6.0]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.6.0
[0.5.3]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.5.3
[0.5.2]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.5.2
[0.5.1]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.5.1
[0.5.0]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.5.0
