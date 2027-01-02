# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Releases before 1.0.0 are early-stage: public interfaces (register maps, RTL
ports) may change in any release; the notes list what an adopter must change.

## [Unreleased]

### Changed

- The SEP watchdog, Secure DMA, AES, HMAC, KMAC and OTBN register bridges
  answer a write with no byte strobe set with OKAY and do not write the
  register. Such a write is the unstrobed half of an 8-byte write that
  selects only one 32-bit register. These bridges answered it with SLVERR,
  set the block bit of `PERIPH_BUS_ERR_STATUS` or
  `DMA_BUS_ERR_STATUS.reg_path_err`, and raised the bus-error interrupt (#4426).
- Vendored caliptra-rtl pins caliptra-rtl-fork `main` at `d5105c61` for both
  the key-vault subset and the i3c-core copy, and both `patches/` directories
  are empty. The key-vault subset takes upstream `dd8d8a0f`: `kv_fsm` uses a
  sparse state encoding, and an invalid encoding parks it in an error state
  that only reset leaves, with the Adams Bridge key-vault status reporting
  `ERROR` = `0x04`. It also takes upstream #1388 and #1402: a key-vault error
  response ends a `kv_fsm` transfer at that dword. The flops under its sparse
  state flop come from a vendor overlay that instantiates `prim_flop` (#4610).
- Vendored AoU pins tt-oca-harness-aou `49cada1`. The ports, parameters and
  defaults of `AOU_TOP` do not change (#2340, #2342).
  - Two TX lanes with the same `DEST_RP` value now block the activation:
    `ACTIVATE_START` stays set but the activation does not start, and the new
    read-only bit `DEST_RP.DEST_RP_DUP` [31] reads 1. Correct all fields in one
    write: the first write that makes the values unique starts the activation
    and locks `DEST_RP`. Before, the TX credit count went wrong with no
    indication. Give every lane
    below `RP_COUNT` a unique value, lanes without traffic included. A write to
    `DEST_RP` is ignored while `ACTIVATE_START` is set with unique values, and
    from the ActivateReq until the activation FSM is DISABLED again.
  - `AOU_SW_RESET` no longer clears an acknowledged FDI stall, and the D2D
    adapter can drain a TX flit that a LinkError interrupted. Write
    `AOU_SW_RESET` only with the FDI link down.
  - The AXI aggregator issues an AW, and each merged W beat, without waiting for
    the whole burst.
  - A build with several RPs on a 128- or 256-byte FDI can send several messages
    of a class per cycle, through deeper TX paths: confirm its timing.
  - If you keep your own file lists, add `AOU_TX_BUF_WINDOW.sv`. If you
    instantiate `AOU_CORE` directly, connect the new input `I_HW_RESETN` and
    drop `RPn_AGG_WCH_FIFO_DEPTH`; for `AOU_FDI_BRINGUP_CTRL`, drop
    `I_PL_STALLREQ` and `I_AOU_ACTIVATE_ST_ENABLED`.

### Fixed

- A write to an SMC or SEP register behind a 64-bit to 32-bit converter could
  get the DECERR or SLVERR response of an earlier write, also one of another
  manager, when at least three writes were in flight. In the SMC, a core store
  to an unmapped address during a DMA to registers made later stores to valid
  registers report an error, and the bus-error unit of another core could
  record it. An error in the first part of a burst of more than 128 beats of
  64 bits was lost, and the burst answered OKAY. Each write now gets the
  errors of its own accesses only. The vendored axi revision has the
  `axi_dw_downsizer` fix of pulp-platform/axi#451 (#4666).
- The first full 8-byte write to an SMC scratchpad bank after an uncore reset
  could raise `smc_ras_o.cluster_ded` with no memory error, and the flag then
  stayed high until a read of that bank. One of the two read-data registers of
  the bank had no reset, so the write moved its power-up value, or the last word
  read before the reset, into the error check. Both registers now reset to 0
  (#4646).
- A Test-Logic-Reset or TRST of the DTP TAP, while the JTAG boot-stall override
  held a stall that the pad-57 strap also requested, could release boot stall
  until the next primary reset. The override select and value now cross into
  the SMC clock on their own synchronizers, and boot stall releases only on a
  selection that reads 0 on two consecutive SMC clocks (#4517).
- The entropy source repetition-count test counted the first sample after it
  started as 2 when that sample was 0, so a first run of C - 1 zeros failed at
  `HEALTH_TEST_CTRL.REPETITION_LIMIT` = C. The first sample now counts as 1, as
  SP 800-90B 4.4.1 states, and a run of C - 1 identical samples no longer
  fails. The test starts at a 0-to-1 transition of `CTRL.MODULE_ENABLE` or of
  `HEALTH_TEST_CTRL.ENABLE` bit 0; from a start or a clear until the first
  sample, `REPETITION_TEST_COUNT` reads 0, not 1. Vendored OpenTitan takes the
  tester change of lowRISC/opentitan#32084 (#4567).
- An exclusive write (AWLOCK = 1) to SEP SRAM with every byte strobe low answered
  EXOKAY, though no exclusive read had armed it. It now answers OKAY. Vendored
  axi takes the `axi_to_detailed_mem` fix of pulp-platform/axi#479 from
  tenstorrent/tt-axi, together with the tt-axi `TerminateResp` and `AtopResp`
  parameters, whose defaults keep the SLVERR response, and the full-bandwidth read
  ID queue of `axi_dw_downsizer` (#4630).
- A write to the SEP secure DMA `STATUS` register that left `STATUS.ERROR`
  set, such as a write of 0, cleared `ERROR_CODE`, so software saw an error
  with no source. `ERROR_CODE` now clears only once `STATUS.ERROR` is clear.
  Vendored OpenTitan takes the clear condition of lowRISC/opentitan#31950
  (#3742).
- A later-chunk start of the SEP secure DMA, `GO` with `INITIAL_TRANSFER`
  clear, that was refused for a configuration error with bytes left still
  moved the source and destination address by one beat. After software
  corrected the error, the next chunk started one beat late, and the image and
  the digest were wrong. A refused start now captures no address, and the next
  chunk continues where the last one ended. Vendored OpenTitan takes the
  address capture condition of tenstorrent/tt-opentitan#6 (#4726).
- A chunk of the SEP secure DMA that started after software changed
  `TRANSFER_WIDTH`, with incrementing addresses and `WRAP` clear, began at the
  wrong byte: the address stepped by the new width, not by the width of the
  previous transaction. The copied data could be wrong and no error was
  reported. The chunk now continues at the next byte, provided that the size of
  the previous chunk is a multiple of its width. If the next byte is not aligned
  to the new width, the start ends in an address error and moves no data. A
  misaligned value in an address register that the chunk does not use no longer
  gives an address error. Vendored OpenTitan takes the transaction width change
  of lowRISC/opentitan#33218 from tenstorrent/tt-opentitan#7 (#4742).
- The SMC DV firmware driver returned only bits 7:0 of the Bus Error Unit
  `PHYS_ADDR` from `metal_buserror_get_event_address()`. It now returns the
  full address (#4662).
- The Bus Error Unit service sequence in the Programmer's Guide lost an error of
  another type that arrived between the read and the clear of `ACCRUED_ENABLE`.
  The sequence now clears `CAUSE` first and reads it again at the end (#4662).
- An SMC DMA launch with `COMPUTE_CFG.COMPUTE_ENABLE` set and `COMPUTE_OP` 0 made
  an assertion of the vendored iDMA fail in simulation, though the copy was
  correct. The register frontend now launches it as a plain copy, without the
  compute enable. The registers keep the written value (#4709).
- Documentation: the Technical Reference Manual PDF builds again, so the
  download of the current documentation no longer gives a 404 error. The SMC
  fabric and GPIO chapters now include the wrapper maps of the alias remap,
  output remap, filter and GPIO interface registers, which give the offset of
  each region, filter entry or pad. The documentation check of a pull request
  now fails when a PDF does not build (#4734).
- An SMC DMA read of `NEXT_ID_0` in the cycle the engine accepted a pending
  launch started a second transfer that reused the ID of the accepted command,
  so two transfers showed one ID. A read while a launch is pending now starts
  nothing (#4699).

## [0.8.1] - 2026-12-23 (Beta)

This patch release carries interface changes. Before you update from 0.8.0:

- Set the new `smu_cfg_t` fields `SEP_SEC_DISABLE_TOKEN_INSECURE_OK` (#4290),
  `JTAG_ENABLE` and `JTAG_IC_RESET_EXT_GATE` (#4413) in your configuration.
- If you instantiate `sep` or `sep_wrapper` directly: with the default all-zeros
  `SEP_SEC_DISABLE_TOKEN` they no longer elaborate (#4290). Set a token digest,
  or set `SEP_SEC_DISABLE_TOKEN_INSECURE_OK` to 1 for a reference or
  verification build.
- Connect the new `smu` and `smc` inputs, which have no default: the external
  JTAG block ports (#4413) and the SMC core boot address straps (#4535).
- Move SEP firmware to the SEP eFuse map 1.0 (#4185), and SMC firmware to the
  UART divisor rule, `clock / (16 * DL)` (#4475).
- Write the Key Manager mailbox `WRITE_DATA` as full 32-bit words: a partial
  write now answers SLVERR and pushes nothing, and a write with no strobe set
  answers OKAY and pushes nothing (#4467).
- Update constraints, waivers and scripts that name SEP, DTP or SMU crossbar
  instances: they move under `u_sep_dtp_wrap` (#4444).
- Use the generated `smc_top_window_pkg::SMC_TOP_SMC_EXTERNAL_WINDOW_SIZE` for
  the removed `smc_pkg::SmcExternalWindowSize` (#4430); write 4 KiB aligned
  values to `SEP_LOCAL_BASE_ADDR` and `SEP_GLOBAL_BASE_ADDR` (#4320).
- If you instantiate `AOU_TOP` or program `AOU_CON0`, follow the vendored AoU
  changes (#4542). `RPn_RX_W_FIFO_DEPTH` and `RPn_RX_R_FIFO_DEPTH` now count
  granules (600 by default, or 960 when `FDI_IF_WD0` is 2048; before, they
  counted entries: 88 by default, or 140 when an FDI width was 1024), so an
  override carried over from 0.8.0 still compiles but gives a much smaller
  store.
- If you keep your own file lists, add
  `hw/common/ocah_prim/rtl/prim_axi_to_axil_dw.sv` (#4323).

### Added

- SEP BL1, the first mutable SEP boot stage (`hw/sys/sep/bl1/`): from the SEP
  Boot ROM hand-off it parks SMC hart 0, stages SMC BL1 into SMC SRAM with the
  secure DMA, verifies it and measures it into soft-PCR slot 2, opens the SMC
  path to SEP mailbox 0, releases hart 0 and confirms it with a CSRNG
  challenge. A failure after the release has begun holds hart 0, points its
  reset vector back at the SMC Boot ROM and measures a failure record. The
  smu-vp virtual platform gains SMU boot scenarios that grade each SEP BL1
  decision (#4410).
- `make ocah-lint-constraint-module-names` and a CI job check that every module
  name in the synthesis, CDC, RDC and lint constraints is written through
  `${MODPREFIX}`, `cdc_mod` or `${PREFIX}`, so a design that renames its
  modules only sets the prefix (#3692).
- SMC and SMU outputs `i2c_interrupt_o[NumI2c-1:0]` and
  `i3c_interrupt_o[NumI3c-1:0]`: each I2C and I3C instance's interrupt, raw on
  the peripheral clock like `uart_interrupt_o`, so another CPU can take an
  instance's interrupt. The SMC PLIC sources are unchanged (#4483).
- External JTAG block build: `smu_cfg_t.JTAG_ENABLE` and the `dtp` parameter
  `JTAG_ENABLE` (default 1). With 0 (presets `ExtJtagCfg` at `CFG_IDX` 2 and
  `ExtJtagNoSepCfg` at `CFG_IDX` 3), the DTP holds no TAP, STAP, SIB or TDR, and
  keeps the cross-trigger network and the three JTAG2AXI bridge cores. 21 new
  `smu` ports and 20 new `dtp` ports carry the DEBUG_CONTROL controls, the
  IC_RESET overrides, the DMI TDR I/O of the bridges, the SMC and SEP CPU debug
  TAPs, `sep_dbg_disable_o` (from flops that reset to closed) and
  `powergood_stable_o`. The new inputs have no declared default. Their closed
  value is 0, except the `.val` half of the two IC_RESET slices, which is all
  ones. The adopter supplies the external JTAG block for this build; the
  harness has none. `hw/top/smu_wrapper.sv` ties the new inputs to their closed
  values (#4413).
- `jtag_dmi_tdr` holds the DTMCS and DMI TDRs of a JTAG2AXI bridge;
  `jtag_dmi2axi` is the bridge core and takes the DMI TDR I/O
  (`jtag_tap_pkg::dmi_tdr_req_t`, `dmi_tdr_rsp_t`) (#4413).
- SEP Boot ROM BL1 entry record (SEP-ROM-HOFF-050 and SEP-ROM-HOFF-060). Before
  the ICCM ECC pad and the BL1 copy, the ROM records the BL1 entry the hand-off
  locates, and the complement of the entry a second TOC parse derives, in
  ROM-private DCCM. The pre-hand-off self-check checks the pair twice, so it
  runs eight checks and its expected token changes. The jump loads the record
  once, releases the PMP rule it selects, and folds a
  disagreeing pair into the BL1 jump address with the token, so a record changed
  between the self-check and the jump's load faults on the first BL1 fetch
  unless it is changed to a value in 0x9000_0000-0x9004_FFFF (#4136).
- SMC core boot address straps: inputs `smc_core_reset_vector_strap_valid_i`
  and `smc_core_reset_vector_strap_i[55:0]` on `smc`, `smu`,
  `hw/top/smc_wrapper.sv` and `hw/top/smu_wrapper.sv`, with no declared
  default. Valid 1 boots every SMC core from the vector strap; valid 0 keeps
  `0xC004_0000`, the SMC Boot ROM. Both settle before the primary reset
  releases and hold until it next asserts (#4535).
- `CPU_CTRL.RESET_VECTOR_LOCK` (offset `0x38`): writing 1 makes every later
  `RESET_VECTOR` write a no-op that completes with OKAY, until the next primary
  reset clears it. A warm reset keeps the lock (#4535).

### Changed

- The UART divides its clock by the divisor latch value, as a 16550 does: the
  rate is `clock / (16 * DL)` for DL = {`DLM`, `DLL`} of 1 or more, and DL = 1
  gives the maximum, `clock / 16`. It divided by DL + 1 before, so firmware that
  subtracts 1 from the divisor it computes must stop doing so; a fixed divisor
  now runs faster (twice as fast at DL = 1). DL = 0 still disables the
  transmitter and the receiver (#4475).
- Vendored AoU pins tt-oca-harness-aou `674268e`. It brings upstream fixes for
  the RX flit position after a mid-flit `AOU_SW_RESET`, NOP flits sent without
  `pl_flit_cancel`, stray ReadData on the S port, split-read and ReadData FIFO
  overruns, and FDI credit races. `AOU_TOP` gains ten 16-bit `*USER` ports,
  reports outstanding counts per RP and drops `RX_{W,R}_FIFO_RS_EN`;
  `AOU_CON0` drops `CREDIT_MANAGE` and `AXI_SPLIT_TR_EN`. `RPn_RX_W_FIFO_DEPTH`
  and `RPn_RX_R_FIFO_DEPTH` keep their names but count granules: 600 by default,
  or 960 when `FDI_IF_WD0` is 2048 (before, entries: 88, or 140 when an FDI
  width was 1024). Upstream now carries the former local patches (#4542).
- `smu` instance paths under `u_dtp`, `gen_sep` and `gen_no_sep`, and the SMU
  AXI crossbar, inbound cut and ID-width converter instances, move under the new
  `u_sep_dtp_wrap` (`sep_dtp_wrap`). So do the `smu` nets that only those
  instances use, such as `sep_wdt_timer_rst_req`, `sep_lc_state`, `xbar_to_*`,
  `sep_smn_*_axi_*` and `dtp_xtrig_*`, keeping their names. The SMC watchdog and
  CPU JTAG reset inversions move into `sep_dtp_wrap` as well. The `smu` ports do
  not change (#4444).
- The DTP JTAG interface unit is `u_dtp.gen_jtag.u_jtag_intf_unit`, and the
  DTMCS and DMI TDRs of each JTAG2AXI bridge are `u_<bridge>_jtag2axi_tdr`. The
  debug-disable select register of each bridge core is
  `security_select_q_n0_scan` (#4413).
- The DTP gates the JTAG IC_RESET overrides with the lifecycle debug levels of
  `dbg_disable_i`, after the select of the external JTAG block inputs, in both
  builds. `stap_smc` gates the SMC fuse, warm and subsystem cold and warm
  overrides (new `dtp` parameter `JTAG_IC_RESET_SMC_GATE`), and `stap_sep`
  gates each SEP override. The new field `smu_cfg_t.JTAG_IC_RESET_EXT_GATE`,
  which `smu` passes to the new `dtp` parameter `JTAG_IC_RESET_EXT_GATE`,
  selects the levels that gate the external slice: `stap_smc` in each preset.
  The IC_RESET outputs of `dtp` are thus gated also when `dtp` is used alone;
  its default `JTAG_IC_RESET_SMC_GATE` gates no SMC override. The SMC cold and
  cool overrides stay open in each lifecycle state. While a level is closed, the
  gated override enables are 0. The TDR keeps its value, so a held override
  acts again when the level opens. The Security Disable Recovery must match the
  token before the `sep_reset_n` override can act (#4413).
- Each SMC `RESET_VECTOR` reads the boot address the straps select until
  software writes it, and a primary reset returns it there. While warm reset
  is asserted the cluster's reset vector is the selected address (#4535).
- I2C controller: clearing `CTRL.ENABLEHOST` during a transaction ends it with
  a STOP, which raises `INTR_STATE.CMD_COMPLETE`, and `STATUS.HOSTIDLE` returns
  to 1 after that STOP. The byte in progress and its acknowledge complete. A
  read byte is NACKed. After an acknowledged read address or read byte, the
  controller first reads the byte the target is sending and NACKs it. A START
  not yet begun is not issued, and entries not yet started stay in the FMT
  FIFO. Before, the controller released SCL and SDA with no STOP. A target that
  commits a write at its STOP, such as an EEPROM page write, acts on the bytes
  sent before the clear (#4481).

- The SEP eFuse map is the 1.0 fuse map, with the signing-policy lock rules
  (#4185). Register map changes:
  - `REQUIRED_SIGNERS` and `REQUIRED_ALGS` are 64 bits; `REQUIRED_SIGNERS` is
    read-write, the other policy fields set-only.
  - New `SIGNATURE_REVOKE` (`0x2E8`), `VERIFIER_REVOKE` (`0x3E8`, 128 bits) and
    `VERIFIER_VERSION` (`0x3F8`).
  - The spare registers 0 to 7 move to slots 33 to 40 from `0x2F0`, spare 7 is
    split into two registers, and spare 8 is removed.
  - `CHIPLET_PUBK_REVOKE` is renamed `PUBK_REVOKE`.
  - The read-lock bits of the six policy slots read as 0 and are reserved.
  `efuse_interface_controller` gains three lock-mask parameters, each 0 by
  default, so the SMC eFuse map is unchanged.
- `sep` stops at elaboration when `SEP_SEC_DISABLE_TOKEN` is all zeros or all
  ones, unless the new integer parameter `SEP_SEC_DISABLE_TOKEN_INSECURE_OK` is
  1 (0 by default on `sep` and `sep_wrapper`; only 0 and 1 are allowed). The computed digest and its valid bit
  have no reset, so a uniform power-up state could match such a digest with no
  token presented. On the SMU the opt-out is a new `smu_cfg_t` field of the
  same name, which both reference presets set to 1: an adopter's `smu_cfg_t`
  assignment pattern must now set it, and a product build must set a token
  digest that is neither all zeros nor all ones (#4290, #4570).
- The SEP CPU takes its reset vector from the reset-vector TDR of the VeeR
  debug TAP only while SEP core debug is permitted. While the SEP Core Debug
  STAP is disabled, and until fuse sensing completes, the core and its
  lockstep shadow reset to the Boot ROM base whatever the TDR holds; security
  disable permits the TDR vector. The JTAG read-back of the TDR is unchanged
  (#4193).
- The SEP CPU debug TAP is held in reset while SEP core debug is disabled, so
  the TAP, its reset-vector TDR and the DMI transport to the debug module stay
  at their reset values. The hold asserts at once and releases two TCK edges
  after debug is permitted; test mode does not release it. The ports of
  `sep_cpu` and of the vendored core do not change (#4226).
- The SEP CPU debug module takes no DMI request, and is held in reset, while
  SEP core debug is disabled: `dmi_core_enable_i` of `sep_cpu` is gated with
  the same level as #4193 and #4226. The SEP port `dmi_core_enable_i` stays
  (#4242).
- The SMC register map states the 4 MiB `smc_external` window
  (`BASE + 0x40_0000` to `0x7F_FFFF`) apart from its register extent; what the
  adopter places beyond the mandatory and supplementary blocks, and how holes
  and past-extent addresses answer, is up to the adopter. The window size now
  comes from the generated
  `smc_top_window_pkg::SMC_TOP_SMC_EXTERNAL_WINDOW_SIZE` (unchanged, 4 MiB),
  and `smc_pkg::SmcExternalWindowSize` is removed (#4430).
- The SMU CDC and RDC runs end without setup errors: setup lines that name
  modules no harness block elaborates are dropped, and the SMC, SEP and SMU
  waivers are anchored on the names the SMU run reports, with new waivers by
  mechanism (#4501). The SEP CPU-reset and Key Manager RDC waivers are scoped to
  what their reasons cover (#4180). The SMC and SMU CDC waivers cover the
  cool-reset cause record and the cool-reset pad-enable glitch by mechanism
  (#4512). A SEP RDC waiver covers each eFuse token go bit into the retained
  digest valid bit, which a reset can only clear (#4514).

- Documentation: the SMC DMA chapter and register descriptions state the request
  FIFO slot rule, what the destination receives for a read beat answered SLVERR
  or DECERR, which bytes remain where 2D destination rows overlap (`DST_STRIDE`
  0 included), the AxCACHE value before any alias remap, the execution and
  retirement order, and the read depth (#4468). The I3C wrapper states that each
  controller keeps 16 DAT and 16 DCT entries, so `TABLE_SIZE` overstates the
  depth: higher slots alias lower entries, and DCT writes are acknowledged and
  dropped (#4474). The SMC CPU chapter states the behaviours of the cluster
  boundary: while it isolates, the status crossings are forced to 0, and
  `WB_PC_CORE0` to `WB_PC_CORE3` keep the PCs recorded before; the READY and
  VALID levels of the L2 frontend isolation block while it blocks; the cluster's
  AXI ports at both isolation blocks use `cluster_uncore_reset_n`;
  `reset_timeout` rises at the edge that completes `timeout_value` + 1 cycles of
  wait; and the L2 frontend performs an exclusive access as a normal access and
  never answers `EXOKAY` (#4471). The Integrator Guide and the eFuse interface
  and architecture chapters state that every SHIM sends no response for a
  command that the eFuse controller withdraws and starts the next command only
  when it is idle again, and that a SHIM captures the request payload when a
  command starts, where the Integrator Guide said that it may sample the payload
  at any point while the command runs. The Programmer's Guide says to read a bit
  back after a program timeout, since the command can still complete (#4473).
  The SMU crossbar chapter states that an SMC request for the SMC window, at the
  local or the global base, is served inside the SMC and does not leave on
  `smc_out`, but an SMC M-mode or Xvisor output remap into the SMC aperture
  sends the request out on `smc_out` if the SMC outbound filter passes it, and
  the crossbar answers it with `DECERR`. A SEP AP or STEE output remap into the
  SMC aperture sends the request on `sep_out` to `smc_in` if the SEP outbound
  filter passes it, and so does every SEP request for the SMC aperture when that
  aperture ends at the top of the 56-bit address space. The Integrator Guide's
  `GLOBAL_BASE` description follows (#4470). The SMC watchdog register
  descriptions and the Programmer's Guide state that `SCALED_COUNT` is the low
  16 bits of `COUNT` shifted right by `wdogscale`, so it wraps to 0 every
  2^(16+`wdogscale`) counts and the compare condition ends there by itself; feed
  the watchdog, or set `wdogzerocmp`, before the wrap (#4457). The SMU overview
  and the TRM reset chapter state that the SMC primary domain, the DTP, the
  SEP's early infrastructure and the SMU AXI crossbar leave the primary reset
  `rst_primary_smc_clk_no` together, on the same `clk_smu_i` edge, and that the
  rest of the SEP, its processor included, then waits for SEP fuse sensing and
  the boot-sequence-done signal, so the SEP processor and the SMC cores start at
  independent times, where they described a release in a controlled sequence
  (#4454). The SMC memory map states that a write to a generated register block
  may strobe any subset of a register's byte lanes and changes only the field
  bits in the strobed lanes, except for `MUTEX`, `SEMA` and `REFERENCE_COUNTER`
  in `smc_cpu_ctrl`, and that an alias, M-mode or Xvisor remap region is
  programmed while its `valid` bit is clear and changed while enabled only with
  64-bit writes (#4453). The Integrator Guide, the SMC Boot ROM and CPU chapters
  and the SMU port table state that the configuration, test, repair and power
  pins of each memory macro are not ports of `smu`, `smc` or `sep` but belong to
  the adopter's memory implementation, and that the reference
  `smc_ip_integration.sv` and `sep_ip_integration.sv` tie them to zero, where
  the Integrator Guide said to connect `rom_cfg_i` and `mem_cfg_i`. The SMC Boot
  ROM chapter gives the members of `rom_req_t` and `rom_rsp_t`, with `wdata`,
  `wmode` and `wmask` held at 0 (#4441). The SMC CPU chapter and the bus error
  unit descriptions of `dec_error` and `deu_error` state that a D-cache data ECC
  error is reported only when a dirty line leaves the cache, on a writeback or a
  probe response, and that a data error in a clean line, correctable or
  uncorrectable, is repaired by fetching the line again with no bus error unit
  event and no `cluster_ded`; a tag error is reported on the access that reads
  the tag (#4439). The I2C register descriptions state the bus phases that
  `SCL_INTERFERENCE` and `ARBITRATION_LOST` cover and which one halts the
  controller, how `TARGET_NACK_COUNT` counts, what the target does when the
  controller releases SCL before the ACK hold time, when the host timeout
  counts, and that an unused SMBus input reads deasserted (#4440). The SEP
  chapter states that bit i of `extintsrc_req_i` is PIC source 44 + i, and where
  the ICCM and DCCM check bits come from and how they travel; the SMC and SMU port
  tables state that `ss_config_o` is the `SS_CONFIG` register flop, which
  `SS_CONFIG_LOCK` only protects from writes and the primary reset clears; the
  GPIO description states that the interrupt detector is not gated by
  `pad2core_en_o`, with a rule for firmware; and the SMC watchdog's start latency
  after the enabling write is implementation-defined (#4507). The SMU chapter and
  the Integrator Guide state the crossbar's DECERR answer (every beat `DECERR`,
  `RLAST` on the last read beat, read data `0xBADC_AB1E_BADC_AB1E`, one `DECERR`
  B after the last W beat), its ordering and capacity (same-ID order, one
  subordinate per ID, round-robin grant, at least 8 per ID, 16 IDs per target
  and 8 open writes), that requests reaching the SEP while it is held in reset
  are discarded and keep their ID until a primary reset, and what the primary
  reset does to the `smu_axi_in` register slice and to traffic in flight
  (#4480). The TRM reset chapter names the three sources of the primary reset
  (the stable cold reset, the de-glitched cool-reset pin and the isolation
  sequence's cool reset), states that the isolation cool reset is the SMU primary
  reset and that `ISOLATE_REQ_FLR_RESET_COUNTER_VALUE` = 0 blocks it, and that the
  hardware does not wait for `ss_reset_complete_i` (#4508). The SMC fabric chapter
  and register description state that the M-mode and Xvisor output remaps select
  their region from the address minus the local window base (`0xC100_0000`,
  `0xC180_0000`), also on the global copy, so `GLOBAL_BASE` must be 8 MiB aligned
  for the global copy to use the same regions; the hardware does not check this
  (#4504). The SMC reset unit's description states that a zero
  `ISOLATE_REQ_FLR_RESET_COUNTER_VALUE` still raises the isolation requests and
  only holds the reference-domain countdown, and so the cool reset (#4539). The
  `SMC_ATTRIBUTES` fields of the SMC CPU control block are described: each is a
  raw count or flag, and `num_cpu_interrupts` is the width of the interrupt
  vector to the CPU wrapper, external inputs first (#4509). The DTP chapter
  states its debug, boundary-scan, clock-stop and cross-trigger port contracts
  (#4506). The I2C `CTRL.LLPBK` description and the `ACQDATA.SIGNAL` value 0x5
  description are corrected (#4455). The SMC clock and reset chapter, the eFuse
  architecture chapter and the SMC Programmer's Guide state that security disable
  asserted before fuse sensing completes skips sensing, so the eFuse controller
  stays in reset and no program or read command reaches the fuse bank, also when
  the JTAG fuse-reset override releases the SMC fuse reset (#4587). The eFuse
  interface register descriptions and architecture chapter state when
  `EFUSE_READ_INTERFACE_READ_DATA` is loaded and valid, every `read_status`
  refusal cause, the masking of `program_enable` and `read_enable` while
  `efuse_req_error` is set, the illegal-state recovery of both state machines,
  and the responses to a refused read or program in secure test (#4588). The SMC
  interrupt chapter states that the live raw interrupt bits are low out of reset
  and stay low until software enables a condition and it occurs, with the reset
  values of the enables; the eFuse architecture chapter states that during
  sensing an access that an already-loaded lock blocks also raises the
  locked-field access interrupt (#4591). The SMC CPU chapter states that
  `smc_init_mem_done_o` is 0 while the memory-initialization reset is asserted,
  through the whole cold reset unless the JTAG fuse-reset override releases it;
  the reset unit description and the Programmer's Guide state which cool-reset
  pin falls the cause record does not keep (#4601).

### Fixed

- SMC and SMU `smc_fuse_reset_n_delayed_o` came from the last flop of its
  16-stage pipe in test mode too, so with `test_en_i` high it followed scan
  data rather than `scan_rst_ni`, and an integrator using it as a reset had to
  add a bypass mux. A `prim_rst_mux2_hf_n` after the pipe selects `scan_rst_ni`
  while `test_en_i` is high; functional behaviour, including the JTAG
  fuse-reset override, is unchanged (#4073).

- The SMC and SMU inputs `mem_repair_{done,success,abort}_i` and
  `mbist_{done,pass,abort}_i` reached the sticky `DFX_CTRL_STATUS.STATUS_SMU`
  bits without a synchronizer. They now pass through a three-flop synchronizer
  on the SMC clock, and the two done bits through two further flops, so a read
  never sees a done bit set with its result bits still clear. The inputs may come
  from any clock domain; each result bit must be set no later than its done bit
  (#4029).

- Secure DMA: a start with no bytes left, `GO` with `INITIAL_TRANSFER` clear
  after the chunk that completes `TOTAL_DATA_SIZE` or after `TOTAL_DATA_SIZE` is
  lowered to the bytes already moved, moved one more beat for a copy or a
  hardware-handshake start and set `DONE`, and for SHA-256/384/512 hung until
  `ABORT` or changed the digest. It now ends in `ERROR_CODE.SIZE_ERROR` before
  any read, write or SHA input, whatever the opcode (#4497).

- SEP `feat_ctrl_o`, `sep_fuse_dft_disable_o` and `smc_fuse_dft_disable_o`
  were a combinational decode of the lifecycle state, the shadow fuses, the
  DEMOTE bits and security disable, and leave the SMU as ports. The release of
  the shadow map after every cold reset could glitch a feature enable or a fuse
  DFT access path open for logic that samples them on another clock. Each
  leaves `sep_lifecycle_ctrl` from a flop on `clk_i`, outside scan, one cycle
  after the decode: `feat_ctrl_o` resets to all zeros and the fuse DFT
  disables to 1 (#4170).

- A single 8-byte access with AxCACHE bit 1 clear to a 32-bit SEP or SMC
  register block answered SLVERR with read data `0xBADCAB1EBADCAB1E`, as a debug
  system-bus read of a watchdog register pair did. The new
  `prim_axi_to_axil_dw` narrows these paths and marks such a single beat
  modifiable, so it is two 32-bit accesses, low word first, and is not atomic.
  A burst keeps its AxCACHE (#4323).

- A `CTRL.MODULE_ENABLE` clear and set with health testing enabled did not
  restart entropy source startup health testing. The shared window counter, the
  health-test counts and the latched mid-window failure carried over from before
  the clear, so `MAIN_SM_STATUS.BOOT_PHASE_DONE` set, and entropy was released,
  after less than one window of samples taken after the set. The 0-to-1
  transition now clears them, and `BOOT_PHASE_DONE` needs one complete passing
  window after it. `REPETITION_TEST_COUNT`, `APT_PATTERN_COUNT_1BIT`,
  `APT_PATTERN_COUNT_2BIT` and `MARKOV_TEST_COUNTS_0` restart from their
  cleared values at the transition (#4486).

- The SMC Boot ROM's OCCP access check let ReadData, WriteData and
  AuthenticateImage reach the SMC and SEP status rings at the top of SMC SRAM in
  every lifecycle, and ExecuteImage outside a secure lifecycle. These commands
  now answer error 0x06 (Invalid_Address) in every lifecycle when the range the
  check compares, the whole access or the 8 bytes at an image address, overlaps
  the SMC-local addresses `0xC015_EFE8` to `0xC015_FFFF`, as they do for the
  ROM-owned range `0xC006_0000` to `0xC006_63FF`. In a secure lifecycle (PROD,
  PROD_END) the access must also lie in the SEP-safe range `0xC006_6400` to
  `0xC015_AFFF`, which the ROM publishes in scratch 13 and 14, where it could
  reach `0xC015_FFFF`. A non-secure lifecycle still allows every other address
  (#4399).

- The SMC Boot ROM used the `head` and `tail` words of the SMC and SEP status
  rings, which other bus masters can write in SMC SRAM, without a bound check.
  It now loads each word once and checks it against the 512 slots. With either
  at 512 or more, a status write restarts the SMC ring at slot 0 and stores its
  entry there, and a read returns no entry and changes nothing, so GetStatus
  0x8000 and 0x8001 return 0 (#4399).

- The UART reception timeout stayed pending after a receive FIFO reset or a
  change of `FCR.FIFO_ENABLE`, and `IER.ERBFI` did not mask it. Both now clear
  it, and `IER.ERBFI` enables it, so `ITR.TRTI` forces it only while `ERBFI` is
  set (#4476).

- The I3C controller wrote the ENTDAA Provisional ID into the DCT with
  PID[47:32] in `PID_LO` and PID[31:0] in `PID_HI`. Vendored i3c-core now pins
  tt-i3c-core `36206607`, which stores PID[47:16] in `PID_HI` and PID[15:0] in
  `PID_LO` as MIPI I3C HCI Table 131 lays them out (#4422).

- An I3C controller ENTDAA with three or more targets gave the third and later
  targets the address of DAT entry `DEV_INDEX + 1`, the second target's, because
  the DAT index did not advance after each assignment; each target now gets the
  address of its own entry (#4722). A NACK on the `7E/W` that starts ENTDAA left
  the command without a response; it now ends with an `ADDRESS_HEADER` error
  response, queued on the NACK before the HDR exit (#4723). Vendored i3c-core now pins tt-i3c-core
  `d1cdb2e0`, which also takes the separate edge detection of the interrupt
  source and its force bit.

- The documentation build fetched its UI bundle from a pinned job artifact that
  the hosting service had since expired, so every build failed; it now fetches
  the bundle from a URL that does not expire (#4518).

- The SMU constraints now apply the SMC GPIO I/O delays after the AVS pad clocks
  exist: in synthesis only when the SMU owns its child clocks, and in the CDC
  and RDC flows after the AVS pad clocks are created, so the AVS pad delays take
  effect at the SMU as at the SMC (#4178).

- The integration filelists did not list
  `hw/common/ocah_prim/rtl/prim_axi_to_axil_dw.sv`, which #4323 added, nor the
  window packages `smc_window_pkg.sv` and `sep_window_pkg.sv` in the SMC and SMU
  simulation lists, so a build from the `dtp`, `smc` or `smu` lists could not
  resolve them. The lists are regenerated (#4606).

### RTL bugs

RTL bugs fixed on `main` since v0.8.0, each with the pull request that fixed it.

- The SEP and SMC OTP JTAG filters restricted JTAG only in PROD and RMA_SIP, so
  PROD_END and every invalid lifecycle encoding left the whole fuse block open
  to JTAG, and an untokened write from PROD or RMA_SIP could reach an invalid
  encoding. JTAG is now unrestricted only in TEST_DEV and RMA_CHIPLET. Token
  entry and the SMC `JTAG_PUBLIC_IDENTITY` read are unchanged (#4405).
- `SEP_LOCAL_BASE_ADDR` and `SEP_GLOBAL_BASE_ADDR` stored bits [11:0], and the
  window remaps subtracted an unaligned base from the address while the data
  stayed on its byte lanes. Both fields now hold address bits [55:12]: bits
  [11:0] read as zero and ignore writes, and both bases are 4 KiB aligned
  (#4320).
- A write queued behind the write that sets a SEP filter entry's
  `FILTER_CONFIG.locked` was routed before the lock took effect, so it reached
  the register block, answered OKAY and changed the locked entry. Each of the
  32 outbound and 16 inbound entry ports now holds its next write until the
  previous write's response is accepted; reads are not held, and writes to
  different entries still overlap (#4456).
- The SMC zeroer's `CTRL_STATUS.INT_EN` enabled the completion interrupt flop
  instead of gating its next value. A clear of `INT_EN` in the cycle after the
  pulse rose held `zeroer_intp_o` high until `INT_EN` was set again or a reset,
  and the level-sensitive SMC PLIC pended it again after every claim. The
  completion pulse is now one `clk_i` cycle wide whatever `INT_EN` does after it
  rises (#4457).
- The reference eFuse SHIM, `efuse_interface_shim`, stopped its program sequence
  when the eFuse controller withdrew a command before the response, on a read or
  program timeout or an enable change, so the next program resumed that
  sequence, programmed nothing and returned an error. A command that the
  reference SHIM has started now runs to its end and holds its program address
  from its start, a withdrawn command gets no response, and the next command
  starts only when the SHIM is idle (#4473).
- The retained valid bit of the secure-disable token digest has no reset, and a
  primary reset that cleared the token `go` bit could load it with 1, so a stale
  digest counted as valid for token matching after the reset. The bit now loads
  1 only on a completed hash (#4505).
- The SMC boot-stall JTAG override multiplexer could dip to 0 while its select
  moved with both inputs requesting a stall, and the sticky flop behind it then
  released boot stall until the next primary reset. It is now a hazard-free
  multiplexer, and the Programmer's Guide gives the update order of the override
  (#4173).
- A UART log-engine transfer did not complete when the SMC UART clock was gated
  while the log engine waited for a read response, and toggling `CTRL.EN` did not
  recover it. The UART clock now also waits until the log engines' fetch port has
  no request presented and none awaiting its response, so the transfer resumes
  when the clock is ungated (#4498).
- The SMC and SEP `REFERENCE_COUNTER` readback crosses the reference count into
  the CPU clock as a Gray code, bit by bit. A software reload changes many bits
  at once, so a read in the cycles after a reload could return a mix of the old
  and the new count. The readback now holds its last value until every accepted
  update has crossed, so it shows the previous count a few CPU cycles longer.
  The ports and the reload sequence do not change (#4375).
- A debugger write of `dmcontrol.ndmreset` = 1 reset the SEP core at once, with
  its LSU and IFU AXI masters, while the SEP fabric kept its state, so core
  writes in progress were cut. The SEP debug module now requests a debug halt
  first and asserts the core reset when the core is halted, which occurs only
  after the LSU and the IFU have no AXI access in progress. If the core does not
  halt within 65536 clock cycles of the last halt request, the debug module
  asserts the reset anyway, and an access in progress then does not complete
  (#4378).
- The SMC output `tdr_dbg_ctrl_clocks_stopped_by_cla_o` combined the
  asynchronous `tdr_dbg_ctrl_clock_stop_en_i` with the CLA halt request without
  a register, and the SMC PLIC sampled it on `clk_smc_i`, so a debugger change
  of the enable while the halt was held could raise a spurious interrupt or lose
  one; the same signal drives DTP clock-stop lane 0 in the SMU. A three-stage
  synchronizer now brings the enable into `clk_smc_i` and the output is
  registered there: a change of the enable reaches the output on the fourth
  `clk_smc_i` rising edge after it, and a change of the masked request on the
  next rising edge (#4368).
- While `STOP_AVS_CLOCK_ON_IDLE` holds `avs_clock_o` low, a target that pulls
  `avs_sdata_i` low to signal an interrupt does so asynchronously to
  `clk_reg_i`, and the AVSBus controller's interrupt detection took the pin
  unsynchronized. It now reads `avs_sdata_i` through a three-stage
  synchronizer. `AVS_SLAVE_ISSUED_INTERRUPT` rises at the next rise strobe when
  the AVS period minus the high time is four or more `clk_reg_i` cycles, else
  one AVS period later, and two periods later with the minimum divider of 2
  (#4367).
- In RAM mode, the start and limit registers of the vendored debug trace (DST)
  sink accepted values beyond the trace RAM, so its pointers aliased onto the low
  words of the RAM. They are now clamped to the RAM size (WARL), and writes to
  their high halves are ignored (#4370).
- The Key Manager mailbox steered a write's data beat by the address bus at the
  time of the data beat, so a register write whose data beat arrived after its
  address beat went to the FIFO path, got no response and stalled the requester.
  Each data beat now goes where its accepted address points (#4467).
- A Key Manager mailbox FIFO push ignored the write strobes, so a byte or
  halfword write to `WRITE_DATA` pushed a full word with undefined bytes. A push
  now needs all four strobes: a write with no strobe answers OKAY and pushes
  nothing, a write with some strobes answers SLVERR and pushes nothing. Software
  that writes `WRITE_DATA` must write full 32-bit words (#4467).

### Known issues

- The SEP production Boot ROM halts every boot in secure test mode
  (`TEST_EN` = 1): its fuse-secret lock write gets an error response (#4569).
- The external JTAG block build (`JTAG_ENABLE` = 0) has not been through CDC,
  RDC, timing or a CI lint of its configurations yet (#4520, #4521), and its
  documentation is incomplete (#4522).
- The SMU CDC run still reports crossings that open waivers cover: the
  reference-counter readback, the SPI pad data and the external CLA clock-stop
  output (#4534).

## [0.8.0] - 2026-12-15 (Beta)

### Added

- SEP scratch SRAM SECDED and boot ROM parity. Each SRAM word carries 8 Hsiao
  SECDED check bits and each boot ROM word one odd parity bit per data byte. A
  single-bit SRAM error is corrected and written back; a double-bit SRAM error
  or a ROM parity error answers the access with SLVERR. `sep_ras_t` reports
  them on the new pulses `sram_ecc_ce`, `sram_ecc_ue` and
  `boot_rom_parity_err` (#4101).
- `memory_interface` parameters `ENABLE_ECC`, `ENABLE_PARITY` and `INIT_WORDS`,
  off by default, and outputs `rdata_correctable_err_o`,
  `rdata_uncorrectable_err_o` and `init_done_o` (#4101).
- Reference SMC BL1 in `hw/sys/smc/bl1/`, the code SEP BL1 starts on SMC hart
  0: it answers the SEP challenge over SEP mailbox 0, reports each step in the
  POST word and the SMC ROM status ring, and parks. Its stage document is a
  Programmer's Guide appendix (#3674).
- SMU Boot Specification, the first Programmer's Guide appendix: the hardware
  release order, the strap-selected boot roles, the outcome for each lifecycle
  state and secure-boot setting, the boot phases, the waits between the SMC and
  the SEP, and the known deviations, as requirements with
  `SMU-BOOT-<AREA>-<NNN>` IDs (#3674).
- Programmer's Guide section "Running Code from an Adopter Window": where the
  SMC cores start after a cold reset, when a programmed `RESET_VECTOR[n]` takes
  effect, the SMC Boot ROM hand-off in each lifecycle state, and the caching
  rule for adopter windows (#4158).
- SMC DMA registers `COMPUTE_CFG`, `MX_CFG`, `SCALE_ADDRESS` and `SCALE_STRIDE`
  at `0x138`-`0x14C`, and the `CONFIG` fields `SRC_PROTOCOL` and
  `DST_PROTOCOL`. They only store their values: the SMC implements no compute
  operation and no protocol but AXI (#4123).
- DTP JTAG2AXI bridges are RISC-V Debug Modules: each bridge has a DTMCS and a
  DMI instruction (`SMC_OTP_DTMCS` `0x1B`, `SMC_OTP_DMI` `0x1C`, `SEP_OTP_DTMCS`
  `0x1D`, `SEP_OTP_DMI` `0x1E`, `SMC_DTMCS` `0x1F`, `SMC_DMI` `0x20`), and the
  System Bus Access registers issue the AXI transfers (#3918).
- `vendor/pulp-platform/riscv-dbg` vendors `tdr2axi` and the Debug Module
  sources it uses from `tenstorrent/tt-riscv-dbg` (#3918).
- `jtag_ptap` and `jtag_intf_unit` gain a `scan_rst_ni` port, which the DTP
  drives from its own `scan_rst_ni`, unconnected before. `dtp`,
  `jtag_intf_unit` and `jtag_ptap` keep `test_en_i`: while it is 1,
  `scan_rst_ni` replaces the synchronized resets of the JTAG2AXI bridges
  (#3918).
- ROM init-file parameters name the `$readmemh` image a ROM holds from time 0:
  `BOOT_ROM_INIT_FILE` on `sep_wrapper` and `sep_ip_integration` for the SEP
  boot ROM, `ROM_INIT_FILE` on `smc_wrapper` and `smc_ip_integration` for the
  SMC CPU ROM, and `SEP_BOOT_ROM_INIT_FILE` and `SMC_ROM_INIT_FILE` on
  `smu_wrapper`. Each defaults to `""`, which loads nothing (#4141).
- OCTS system timer fields `TIMER_START.RESYNC` (bit 1), `STATUS.SYNCED` (bit
  8) and `CTRL.LOAD_GUARD` (`[31:24]`, reset value 5), so `CTRL` resets to
  `0x0501_020A` (#4116).
- I2C `CTRL.RX_FULL_DROP_EN`, bit 8, reset value 0. At its reset value the
  controller holds SCL low while the RX FIFO is full and loses no read byte.
  Set to 1, it drops a read byte that finds the RX FIFO full and raises
  `INTR_STATE.RX_OVERFLOW`, as the controller did before (#4273).
- SEP Boot ROM pre-hand-off gate ledger and self-check (SEP-ROM-HOFF-040 and
  SEP-ROM-HOFF-050). Each slot attempt stamps the MANIFEST, CRYPTO, HASH and
  FUSELOCK gates in ROM-private DCCM. After the BL1 copy, and before the
  `EXEC_IMAGE` and `STARTING_BL1` reports and the PMP release, the ROM compares
  the ledger with `BOOT_GATE_EXPECT` (`0xF`), checks the manifest locus and the
  fuse-secret locks again, and halts with `ROM_ERR_HANDOFF_SELFCHECK_FAILED`
  (`0xF004`) on a mismatch. The self-check token enters the BL1 jump address,
  so a skipped check faults on the first BL1 fetch (#4067).
- `entropy_source` input `fifo_access_en_i`, the access gate of its three
  readable FIFOs, and the SEP eFuse map field `LC_DISABLE.entropy_dbg` (bit 4,
  `ENTROPY_DBG`), which drives it through the SEP feature-control vector.
  `LC_DISABLE.debug_reserved_dbg1` narrows to bits [23:5] (#4355).
- `smu_cfg_t` fields `JTAG_TEST_RST_BYPASS_ENABLE` and
  `SMC_DM_TEST_RST_BYPASS_ENABLE`, 0 in both presets. With 1 and
  `test_en_i` = 1, the combined TRST replaces the PTAP scan-control resets, and
  `scan_rst_ni` replaces the SMC CPU debug-module reset. A full `smu_cfg_t`
  struct literal that has no `default:` needs a value for both fields; 0 keeps
  the behaviour of earlier releases (#4296).
- SEP Boot ROM stack-top check before the hand-off to BL1. At the end of
  [S28], the reset stub checks that `sp` equals `__stack_top` and halts with
  `ROM_ERR_STACK_TOP_MISMATCH` (`0xF00A`) on a mismatch. SEP-ROM-HOFF-020 names
  the check point and the error code (#4301).

### Changed

- SEP inbound aperture: offset n of the `SEP_REGION_SIZE` window at
  `SEP_GLOBAL_BASE_ADDR` reaches SEP-local `0x1000_0000` + n instead of n, so
  an external initiator subtracts `0x1000_0000` from the offsets it used. The
  ports of SEP mailbox 0 are at offsets `0x00A0_0000` (outbound) and
  `0x00A0_0800` (inbound) of the aperture, where they were at `0x10A0_0000`
  and `0x10A0_0800`. The 16 MiB reset window covers SEP-local `0x1000_0000`
  through `0x10FF_FFFF`, the SRAM through the system CSRs.
  `smu_bl1_contract.h` gives the base as `SMU_BL1_SEP_APERTURE_LOCAL_BASE`
  (#4153).
- SMC `REGION_SIZE` (`smc_base_config`) and SEP `SEP_REGION_SIZE`
  (`sep_cpu_ctrl`) are read-only at 16 MiB, `0x0100_0000`, their reset value,
  and a write changes nothing. No other size works: a larger SMC window covers
  the M-mode and Xvisor remap windows at its base + 16 MiB, a larger SEP
  aperture covers the AP and STEE remap regions at SEP-local `0x1100_0000`,
  and a smaller one cuts units off. `GLOBAL_BASE` must be 16 MiB aligned.
  Firmware can no longer widen the SMC window over the PLIC, CLINT and
  bus-error units, so an access to them from the SMU or the SEP answers DECERR
  and only the SMC harts reach them (#3916).
- SEP eFuse lifecycle programming: the controller refuses a program of
  `LC_STATE[2]` (chiplet RMA) unless `LC_STATE[1]` (SiP RMA) was set in the
  fuses at the last sense, with the sticky error of the other refused
  programs. Burn `LC_STATE[1]`, apply a cold reset, then burn `LC_STATE[2]`. A
  shadow write or a program of `LC_STATE[1]` in the same boot does not count,
  the JTAG `sep_reset_n` override does not sense the fuses again, and while a
  SEC_DIS match holds off fuse sensing the program is always refused (#4074).
- SEP memory macros hold 72-bit words: `sep_sram_req_t.wdata` and `wmask`,
  `sep_sram_rsp_t.rdata` and `sep_boot_rom_rsp_t.rdata` widen from 64 to 72
  bits (`sep_pkg::SEP_SRAM_WORD_WIDTH`, `SEP_BOOT_ROM_WORD_WIDTH`). The SRAM
  macro needs no ECC of its own, and every write covers the whole word. The
  boot ROM image carries the parity in bits 71:64 of each word;
  `elf-to-vmem.py` writes it into `boot_rom.vmem` (#4101).
- Every SEP reset zeroes the scratch SRAM, one word per clock for 32768 clocks
  after the reset deasserts, and an SRAM access in that time waits until the
  zeroing is done. A CPU reset alone, such as a watchdog reset, keeps the SRAM
  (#4101).
- While the watchdog reset holds the SEP warm scratch registers, an access to
  them completes with SLVERR and read data 0. An access in the first two or
  three `clk_i` cycles after the reset asserts, or one in progress at that
  moment, can still get no response, and system CSR accesses then stall until
  the cold reset that must follow every watchdog reset (#4276).
- A command error on the SEP CSRNG software instance no longer sets bit 2 of
  `HW_EXC_STS` or raises `INTR_STATE.cs_hw_inst_exc`. Only bits 0 and 1, one
  for each hardware instance, can set; `SW_CMD_STS` reports the software
  instance (#4240).
- While `ENTROPY_DBG` disables the SEP entropy source FIFOs, a read of
  `FIFO_RDATA`, `BIW_OBS_RDATA` or `NOISE_OBS_RDATA` returns 0 and removes no
  word, and none of the three FIFOs captures. This applies to every initiator,
  the SEP CPU included, and to every lifecycle state where bit 4 of
  `FEAT_CTRL` is 0, such as PROD without DEMOTE_1. The levels, pointers and
  held words do not change, and the DRBG seed stream is not gated (#4355).
- The entropy source register block `entropy_source_reg` has flat AXI4-Lite
  ports `s_axil_*`, where it had the interface port
  `axi4lite_intf.slave s_axil`. The register map, the bus protocol and the
  ports of `entropy_source` do not change. The `entropy_source` Bender target
  no longer lists `hw/common/axi/axi_cg_snoop.sv`, and the SMC and SMU
  integration filelists no longer list `hw/common/axi/axi4lite_intf.sv` (#4358).
- `sep_ras_t` is three bits wider: `sram_ecc_ce`, `sram_ecc_ue` and
  `boot_rom_parity_err` follow `dccm_ecc_ue`, so logic that slices `sep_ras_o`
  by bit position instead of by field name must follow (#4101).
- Vendored dependencies move to common_cells v2: common_cells
  (tt-common_cells `749395d`), axi (tt-axi `a53c7e30`, with
  pulp-platform/axi#440) and iDMA v0.7.4 (tt-iDMA `5b97eea`) (#4123), then apb
  (tt-apb `19f9259e`), axi_stream (tt-axi_stream `ab0cafca`), obi (tt-obi
  `717e89c0`) and common_verification (tt-common_verification `132fb7d7`)
  (#4143). The common_cells modules take the `cc_` prefix, and the v1 names
  compile as deprecated wrappers. The harness changes that the axi, apb,
  common_cells and common_verification packages carried as `patches/` are in
  the forks. register_interface leaves the dependency graph, and the flows no
  longer pass the Bender target `register_interface_l1`.
- A single-beat 8-byte read with a non-modifiable ARCACHE (bit 1 clear) to a
  32-bit unit behind a 64-to-32 data width converter answers SLVERR with read
  data `0xBADCAB1EBADCAB1E`, where it answered OKAY. The converter makes the
  read a 2-beat INCR burst, which the burst splitter in front of the AXI4-Lite
  unit refuses for a non-modifiable transaction. Issue #4246 keeps open whether
  this answer stays (#4123).
- Vendored picorv32 pins tt-picorv32 `194e7084`, the fork's merge of the final
  upstream main. The vendored sources are unchanged (#4181).
- SMC DMA control interface, on the iDMA v0.7.4 register frontend; register
  offsets do not move. `CONFIG.ENABLED_ND` is 2 bits, `[11:10]`. With it 0 a
  command copies one row of `LENGTH` bytes whatever `NUM_REPETITIONS` holds,
  where it retired without copying. A read of `NEXT_ID_0` completes at once
  instead of waiting for room in the request FIFO, and a read made while the
  previous command still waits launches nothing and returns that command's ID,
  so read `STATUS_0[7:0]` for readiness before each launch. A sub-word write
  is merged and answered OKAY, where it was refused with an error, and
  unmapped words inside the block read 0 instead of `0xFFFFFFFF` (#4123).
- CDC and RDC: the max-delay procedures, the generated SMC and SMU max-delay
  lists and the waivers name the common_cells v2 hierarchy (#4123). The SMC
  reset definitions add `rst_fuse_smc_clk_no` (#4096). Integrator constraints
  and waivers that name the v1 cell hierarchy need the same change.
- CDC and RDC sign-off constraints state only what the hardware guarantees, so
  the crossings they hid are analysed. They no longer declare static
  `dbg_disable_i` (`dtp.static_signals.tcl` is removed), the SMC boot-stall
  JTAG overrides, the pad enables `core2pad_en_o` and `pad2core_en_o`, or the
  GPIO `DATA_CTRL` direction and interrupt fields. They no longer pin
  `ext_boot_seq_done_i` or `tdr_dbg_ctrl_clock_stop_en_i` by case analysis.
  They no longer declare that the SMC warm and telemetry resets assert only
  with the primary reset, that every clock stops while power-good is low, or
  that the reference-counter readback is gray-coded. SPICLK is a clock on
  `spi_clk_i` at the SMC top only and derives from SMUCLK at the SMU; the DTP
  TCK pass-through generated clocks apply at the DTP top only; the SMC top
  reports RDC on CDC paths; and the VeeR debug-module `ndmreset` is a
  declared reset. Waivers that covered more than their mechanism are narrowed
  to the block's own hierarchy and to exact sources, or removed. The crossings
  this exposes that no mechanism covers stay reported, so the unwaived counts
  rise at the SMC, SEP and SMU tops (#4102).
- Requirements the CDC and RDC constraints rely on, now stated in the guides.
  Drive `mem_repair_done_i`, `mem_repair_success_i`, `mem_repair_abort_i`,
  `mbist_done_i`, `mbist_pass_i` and `mbist_abort_i` to their final values
  before `ext_boot_seq_done_i` rises, and hold them until the next cold reset.
  The driver of the DTP `dbg_disable_i` launches each bit from a single flop
  and produces only nested values: a set Case 1 bit means every Case 2 and
  Case 3 bit is set, and a set Case 2 bit every Case 3 bit. Software must not
  change a pad's owner while the current owner is active, and the UART log
  engine `CTRL.UART_EN` and `I2C_CTRL.I2C_EN` count as owner selects (#4102).
- Bender targets: the `smc` target lists `prim_cdc_rand_delay.sv`, so a
  `SIMULATION` compile of the `smc` filelist needs no extra source. The
  scrambled RAM primitives `prim_ram_1p_scr_ext.sv` and
  `prim_ram_1p_adv_ext.sv` belong to the `sep` and `key_manager` targets only
  and leave the SMC filelists. The SMC and SMU integration filelists are
  regenerated (#4135).
- Verilator DV builds fail on what VCS and Xcelium reject: a module, interface
  or package declared twice, a variable with more than one driver, and a design
  unit found only through `+incdir`. The last check runs `slang` over the
  compile filelist and is skipped when `slang` is not on `PATH` (#4128, #4129).
- SEP fuse and secure-boot specification for the 1.0 release, aligned with the
  co-signer and post-quantum model of the OCA Payload Manifest. Specification
  only: the RDL, the generated register reference, the RTL and the ROM keep the
  0.5 map. In the 1.0 map `REQUIRED_SIGNERS` and `REQUIRED_ALGS` widen from 32
  to 64 bits, `SIGNATURE_REVOKE`, `VERIFIER_REVOKE` and `VERIFIER_VERSION` are
  new, `CHIPLET_PUBK_REVOKE` is renamed `PUBK_REVOKE`, and field offsets change
  from `REQUIRED_ALGS` onward; lock slots 0-31 do not move. The Life Cycle
  Controller chapter adds Secure-Boot Signing Model, Signature Algorithm
  Revocation and Policy Fuse Updates (#2921).
- A JTAG2AXI bridge that its `dbg_disable_i` field disables answers each AXI
  access from an error slave with DECERR (`sbcs.sberror` = 2) and sends no
  request to its target. Its registers stay accessible. The three bridge fields
  of `dbg_disable_i` are synchronized to `clk_i` (#3918).
- The JTAG2AXI bridges reset from `rst_n_i` only; TRST and Test-Logic-Reset
  reset their DTMCS and DMI registers (#3918).
- The default of `JTAG_OCH_VER`, which the `och_ver` field of JTAG_CAPS
  reports, is `8'h01`. This value identifies the PTAP instruction map with the
  DTMCS and DMI instructions of the JTAG2AXI bridges. The instruction map
  before it has `8'h00` (#3918).
- JTAG2AXI bridge integration. The `dtp` Bender target depends on the vendored
  `riscv-dbg` package. The DTP filelists drop `jtag2axi.sv` and
  `jtag_jtag2axi_caps_reg.sv` and add `jtag_dmi2axi.sv`, `rstgen_bypass.sv`
  and the `riscv-dbg` sources `dm_pkg.sv`, `dm_csrs.sv`, `dm_sba.sv`,
  `dmi_tdr_bridge.sv` and `tdr2axi.sv`. Every CDC element of the DTP is in a
  bridge, 16 in each, and `dtp_cdc_max_delay.tcl` and `smu_cdc_max_delay.tcl`
  list them. The functional CDC and RDC scenario of the DTP sets `test_en_i`
  and `scan_rst_ni` to 0 (#3918).
- Requirements of the JTAG2AXI bridges on the integration. A reset on
  `rst_n_i` also resets the AXI subordinates that the bridges access, so that
  no transfer stays open on one side. TRST does not assert or deassert at the
  rising TCK edge that leaves Update-DR of a DTMCS or DMI register: assert and
  release TRST only while TCK is stopped. OpenOCD reaches a bridge at the DMI
  level only, so its memory commands are not available; `riscv dmi_read` and
  `riscv dmi_write` on the System Bus Access registers access memory. This
  OpenOCD setup is validated in DTP simulation, not on hardware (#3918).
- SMC and SEP register targets own whole 4 KiB pages, so an AXI burst reaches
  one target. An access past the last register of a target alone in its page
  answers `SLVERR` with read data 0, or `0xBADCAB1E` from the wrapper of a
  vendored block, where the crossbar answered `DECERR`. Where register blocks
  share a page, each owns an aligned power-of-two window, and an address
  outside every window answers `DECERR` with read data `0xBADCAB1E`. A write to
  a locked SMC or SEP filter entry answers `SLVERR`, where it answered
  `DECERR`, at every word of the entry's 32-byte slot. The SMC DMA registers
  answer a burst with `SLVERR` and read data `0xBADCAB1E` on every beat, and
  the cross-trigger matrix answers `SLVERR` past its last `CT_Src` register.
  The TRM memory map chapter gives the rules (#3864).
- SMC and SEP register moves (#3864). In the SMC, the misc blocks (cold and
  cold-and-warm scratch, `chip_config`, `ndm_reset`) move from `0xC000_2800` to
  `0xC000_D000`, `DFX_CTRL_STATUS` from `0xC000_B800` to `0xC001_7000`,
  `zeroer_ctrl` from `0xC003_8200` to `0xC001_1000`, the eFuse controller
  registers from `0xC000_8000` to `0xC000_7000` and the eFuse shadow registers
  from `0xC000_7000` to `0xC000_7800`. In the SEP, EDN moves from SEP-local
  `0x1091_5800` to `0x1091_4000`. In the SEP eFuse page at `0x1093_0000`, the
  controller registers move from offset `0x400` to `0x000`, the security-token
  registers from `0x500` to `0x400` and the shadow registers from `0x000` to
  `0x800`. The Key Manager OTP page takes the same order: the controller
  registers move from `0x1_1400` to `0x1_1000`, the security-token registers
  from `0x1_1500` to `0x1_1400` and the shadow registers from `0x1_1000` to
  `0x1_1800`. Rebuild Key Manager firmware against the regenerated
  `key_manager_addr.h`. The Key Manager forwards every offset of that page on
  `efuse_req_o`, where it answered an offset outside the three register maps
  itself with SLVERR and read data `0xBADCAB1E`, so the eFuse controller at
  `OTP_EFUSE_REMAP_BASE` must decode the whole 4 KiB page. The SMC core
  watchdogs are in `smc_cluster_wdt_wrap`, the SMC eFuse blocks in
  `smc_efuse_wrap`, and the SEP scratch banks, eFuse blocks and remap controls
  in `sep_scratch_wrap`, `sep_efuse_wrap` and `sep_remap_wrap`. Their addresses
  do not change, but the generated names carry the wrapper name, for example
  `SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_BASE_ADDR`.
- Register generation: `make regen-regs` sizes the decode window of every unit
  from the map that places it, and writes the windows, the responses of each
  generated block and the address widths to `hw/common/regs/gen/windows.json`.
  The crossbar rules take the windows from the generated packages
  `smc_top_window_pkg` and `sep_top_window_pkg`, so a compile list of the SMC
  needs `hw/sys/smc/regs/gen/sv/smc_window_pkg.sv` and one of the SEP
  `hw/sys/sep/regs/gen/sv/sep_window_pkg.sv`; the Bender sources list them.
  Regeneration fails when a block placed directly in the SMC or SEP map does
  not start on a 4 KiB boundary, or when a window is not a power of two with a
  base that is a multiple of its size (#3971).
- OCTS system timer, as the OCA System Architecture Specification states. A
  primary takes only the first `TIMER_START.START` write after reset; a later
  write has no effect. A running primary also pulses sync-load when its count
  reaches the preset that the last `TIMER_PRESET_HI` write committed, once for
  each write, and keeps its count and credit interval. Write `TIMER_PRESET_LO`
  first. A secondary loads its preset on a sync-load pulse only while
  `STATUS.SYNCED` is 0, and `TIMER_START.RESYNC` clears that bit, so a
  secondary can join a running primary and the time of the primary and of the
  other secondaries does not change. After a load, a secondary ignores credit
  pulses for `CTRL.LOAD_GUARD` cycles of its own clock. `pulse_state_debug_o`
  carries the credit pulse in bit 1 and the sync-load pulse in bit 0, where it
  carried the pulse state machine state, and so do bits 7:6 of SMC debug bus
  lane 9 (#4116).
- I2C controller reads: while the RX FIFO is full, the controller holds SCL low
  after the eighth bit of the next read byte, before its ACK or NACK, until the
  FIFO has space, so no read byte is lost. Before, it dropped the byte and
  raised `INTR_STATE.RX_OVERFLOW`; `CTRL.RX_FULL_DROP_EN` set to 1 restores
  that. A hold has no time limit of its own. A bus timeout (`TIMEOUT_CTRL` in
  bus mode, reported as `CONTROLLER_EVENTS.BUS_TIMEOUT`) or a clear of
  `CTRL.ENABLEHOST` also ends it, and both drop the held byte. On a bus with
  SMBus or PMBus targets, which can reset their interface when SCL stays low
  for 25 ms or more, enable the bus timeout below 25 ms or set
  `CTRL.RX_FULL_DROP_EN` (#4273).
- JTAG STAP 3DCR reset value is `3'b100` (`{tms_hold, stap_sel, config_hold}`),
  where it was 0: TMS-Hold resets to 1, as IEEE 1838-2019 requires. After
  power-on, after TRST and on Test-Logic-Reset with Config-Hold 0, a deselected
  STAP holds its host TAP in Test-Logic-Reset, where the host TAP went to
  Run-Test/Idle on the first TCK. The host TAPs are the next die through the
  I/O STAP, the SMC CPU debug transport, the SEP CPU debug TAP and the extra
  STAP ports. The scan that selects a parked STAP must go from Update-DR
  directly to Run-Test/Idle. A deselect with TMS-Hold 1 resets the host TAP and
  drops a pending DMI request of the SMC debug transport (#4183).
- Integrator Guide requirements for the JTAG pads, which the power-on release
  of the TAPs relies on. `pwr_on_rst_ni` releases asynchronously to TCK, so
  while no debugger drives the PTAP pins, hold TRST_n low with a board
  pull-down, TMS high, TCK low and TDI high. A design that bonds no JTAG pins
  ties TRST_n to 0, TMS to 1, TCK to 0 and TDI to 1. The output enable of the
  TDO pad comes from `jtag_ptap_client_tdo_oen_o`. The GPIO Pin Requirements
  table gives the recommended pulls of the PTAP pins (#4177).
- SEP synthesis constraints: `sep_entropy_clocks.sdc` breaks the timing loop of
  each entropy ring oscillator with `set_disable_timing` on the feedback input
  of its enable NAND, and takes the ring and divider-tap counts from the
  netlist. SMU synthesis applies that file under the SEP instance, defines
  `ENTROPY_ROSC_CLK` on `entropy_rosc_sample_clk_i` and makes the entropy
  clocks asynchronous to the other SMU clocks. Before, the timing tool broke
  the loops at arcs of its own choice, and the divider flops had no clock in
  SMU synthesis (#4160).
- Vendored VeeR EL2 pins tt-Cores-VeeR-EL2 `bff44253`, the fork's merge of
  upstream main, and the SEP configuration snapshot is regenerated. The
  `sep_el2` Bender target and the SMU integration filelists set
  `TECH_SPECIFIC_EC_RV_TMR`, so `beh_lib.sv` does not define its behavioural
  `tmr` module. With `RV_LOCKSTEP_ENABLE`, `sep_cpu` drives the
  multibit-encoded lockstep ports of the core and reports every status value
  other than the encoded false as a detected corruption. With
  `RV_DCCM_WR_READBACK`, which the snapshot leaves unset, a DCCM write
  read-back mismatch is reported on `sep_ras_o.dccm_ecc_ue` (#4191).
- Vendored i3c-core pins tt-i3c-core `c8d06d4b`, which carries the five OCAH
  patches as commits and takes upstream `e38442b8`. Its `patches/` directory
  keeps no patch of i3c-core itself, only those of the bundled caliptra-rtl and
  cocotbext-i3c (#4292).
- Vendored iDMA pins tt-iDMA `b7c2efd0`, which carries the six OCAH patches as
  commits. Its `patches/` directory is empty, and the vendored sources change
  in whitespace only (#4151).
- In test mode (`test_en_i` = 1), `scan_rst_ni` now also resets the
  synchronizer stages of each `prim_sync_reset` instance, the eFuse release
  synchronizer, and the SMC CPU core and uncore resets. With `test_en_i` = 0
  nothing changes. The integration must qualify test mode with the life-cycle
  state; test mode must not be available in a life-cycle state in which the
  SMC is held (#4295).
- AVSBus controller clocking: the controller runs on `clk_reg_i` alone. A
  counter divides `clk_reg_i` by `AVS_CFG_1.CLK_DIVIDER_VALUE` into strobes
  that set and clear the `avs_clock_o` flop, drive `avs_mdata_o` and sample
  `avs_sdata_i`. `CLK_DIVIDER_VALUE` resets to 8 and
  `CLK_DIVIDER_DUTY_CYCLE_NUMERATOR` to `0x80`, the values the divider uses,
  so `AVS_CFG_1` resets to `0x8008_0000`. It reset to `0x0000_0003`, with both
  divider fields 0 while the divider used 4 and `0x80`. After reset the AVS
  clock is the peripheral clock divided by 8, where it was the reference clock
  divided by 4. A new divider or duty-cycle value takes effect at the start of
  the next AVS clock period. `avsbus_controller` has no `clk_ref_i`,
  `rst_ref_ni`, `rst_clk_div_ni` or `clk_test_i` port; remove their
  connections wherever it is instantiated. In the SMC, `avs_cg_en_i` stops
  only the peripheral clock of the controller. The SMC and SMU timing
  constraints define one AVS clock, `AVS_CLK_FROM_PERIPHERALCLK_GPIO` on
  `core2pad_o[49]`, where they defined a set for each source clock (#4182).
- Documentation: the SEP releases its own reset once its fuse sensing completes
  and `ext_boot_seq_done_i` is set, where the Integrator Guide said the SMC
  releases it; the SEP ROM boot flow orders the canary check and the fuse lock
  as the ROM does; SEP-ROM-SB-010 and SB-025 state the `SBOOT_DIS` exception
  (#3674). The SMC ROM hand-off to adopter window code uses no hook from the
  override inventory (#4158). The SMU, SMC and SEP port tables state what
  `test_en_i` drives (#4123). The SMC `GLOBAL_BASE`, `LOCAL_BASE` and
  `REGION_SIZE` registers are in `smc_base_config` at `0xC001_0000`, where the
  guides put them in the CPU Control block (#3916). The Integrator Guide states
  that the STAP 3DCR `tms_hold` bit resets to 1, so the TAPs behind the STAP
  host ports also stay in Test-Logic-Reset across the power-on release. The
  board pull-down of TRST_n must be stronger than the pull-up of the TRST pad,
  and a design can leave TRST_n unbonded only where a pull-down or a driver
  holds TCK low (#4229). The SMC fabric, memory map and overview chapters give
  the protocol and data width of each fabric target, one AXI4 manager port
  (MMIO) for the CPU cluster, and 14 peripheral crossbar targets, of which
  three leave the SMC. The Programmer's Guide adds the PWM `CTRL.PAD_EN` to the
  controls that change the owner of a pad. The SMC scan protection chapter
  gives the reset value and the set condition of the `state_change_completed`
  scan flags, where it said that the SMC drives them to 1 (#4325). The SMC
  `SMC_CONFIG.rom_flip_endianness` description states that the fuse
  byte-reverses every 64-bit word that the boot ROM returns, data loads
  included, where it named instruction fetches only. The eFuse architecture
  chapter names lifecycle encodings 0x2 and 0x3 and their token RMA_SIP, where
  it said RMA_SOP (#4374). The SMC memory map, fabric, DMA and zeroer
  chapters and the guides state that SMC register regions, the `smc_external`
  window included, support single-beat transactions only, where they said that
  a burst to a register unit is split into single-beat writes with a merged
  response. Firmware runs no code from a register region, sets no
  `allow_burst` on an inbound entry that covers one, limits the DMA to single
  beats on a side in one with `CONFIG.*_REDUCE_LEN` 1 and `CONFIG.*_MAX_LLEN`
  0, and does not point the zeroer at one (#4291). The Integrator Guide requires
  a cold reset on `rst_cold_ni` after every SMC or SEP watchdog reset, which the
  platform asserts and the SMU does not request. The SMC CPU chapter states that
  a warm reset, from a watchdog timeout or the JTAG IC_RESET fuse or warm
  override, skips the drain of the AXI boundary, so an access in flight can
  block its port and its late response can complete a later access of the
  restarted cluster, where it said the crossing had no functional consequence.
  The Programmer's Guide says to stop the SMC CPU accesses, for example with the
  uncore reset of `CPU_CTRL.RESET_CTRL`, before asserting the fuse or warm
  IC_RESET override, or to assert the cool or cold override before releasing it
  (#4406). The SMC clock and reset chapter and the memory map state that a
  write that answers `SLVERR` under a peripheral clock gate does not reach the
  peripheral, that every address of a gated window answers `SLVERR`, also one
  that answers `DECERR` while the clock runs, and that the interrupt outputs of
  a gated peripheral hold their level while its clock is stopped (#4400).

### Removed

- `test_en_i` on `sep_ip_integration` and `smc_ip_integration`, and on the
  blocks that only passed it to the test inputs of the vendored axi and
  common_cells cells: `cross_trigger_network`, `gpio`, `gpio_shim`,
  `gpio_filter`, `i2c_wrap`, `i3ccore_wrapper`, `pwm_wrap`, `uart_16550`,
  `uart_wrap`, `uart_log_engine_wrap`, `axi_filter_wrap`,
  `axi_lite_mailbox_unit`, the iDMA backend, frontend and request manager
  wrappers, `prim_axi_lite_err_slv`, `prim_axil_access_gate` and
  `prim_axil_prot_filter`. The vendored cells no longer have those inputs.
  Remove the connection wherever one of these is instantiated; `smu`, `smc`
  and `sep` keep `test_en_i` (#4123).
- `hw/common/sync.sv` and its module `sync`. `hw/common/tc_sync.sv` provides
  `tc_sync`, the synchronizer the common_cells v2 CDC cells instantiate
  (#4123).
- `hw/common/axi/axi4lite_intf.sv` and its interface `axi4lite_intf`, which
  no design uses (#4358).
- The vendored packages register_interface (`axi_to_reg_v2`, `periph_to_reg`,
  `reg_demux`, `reg_mux` and the interface `REG_BUS`) and unbent
  (`axi_err_unit_wrap` and the `bus_err_unit` modules), their `vendor_package`
  entries in `Bender.yml`, the register_interface override in `Bender.local`
  and their NOTICE entries. No harness RTL instantiates them and no integration
  filelist lists them; a design that uses them takes them from upstream
  (#4151).
- `SMU_BL1_SEP_REGION_SIZE` in `smu_bl1_contract.h`. The SMU BL1 contract no
  longer gives a `SEP_REGION_SIZE`, which it set to `0x2000_0000` (#3916).
- PTAP instructions `0x1B` to `0x2C` of the previous JTAG2AXI bridge: the
  `*_JTAG2AXI_CAPS` registers and the `*_AXI_SINGLE_OP`, `*_AXI_SERIES_CTRL`,
  `*_AXI_SERIES_DATA_INCR`, `*_AXI_SERIES_DATA_NO_INCR` and
  `*_AXI_SERIES_DATA_WITH_ERROR_STATUS` registers. Instructions `0x21` to `0x2C`
  select BYPASS (#3918).
- The `*_RD_PL_DEPTH` and `*_WR_PL_DEPTH` parameters of `jtag_ptap`,
  `jtag_intf_unit` and `dtp`, and the `SMC_OTP_RD_PL_DEPTH`,
  `SMC_OTP_WR_PL_DEPTH`, `SMC_RD_PL_DEPTH` and `SMC_WR_PL_DEPTH` fields of
  `smu_pkg::smu_cfg_t` (#3918).
- The simulation-only `+rom_bin64` / `+rom_hex` loader and zero fill of the SMC
  CPU ROM in `OCAH4CORECluster_rom_ext`. An integration that preloaded the ROM
  with those plusargs sets `ROM_INIT_FILE` (`SMC_ROM_INIT_FILE` on
  `smu_wrapper`) to a `$readmemh` image instead. With the default `""` nothing
  writes the ROM, so a four-state simulator reads X from it (#4141).
- The generated register modules and packages of `i2c_wrap`, `uart_wrap`,
  `uart_log_engine_wrap` and `telemetry_receiver_wrap`, which no design
  instantiated (#3971).
- The size and spacing parameters of the register wrappers:
  `I2C_CTRL_REG_MAP_SIZE`, `I2C_0__REG_MAP_SIZE` and `I2C_INSTANCE_SPACING` of
  `i2c_wrap`, `UART_LOG_ENGINE_WRAP_0__REG_MAP_SIZE`, `UART_REG_MAP_SIZE`,
  `LOG_ENGINE_REG_MAP_SIZE` and `UART_LOG_ENGINE_CTRL_REG_MAP_SIZE` of
  `uart_wrap`, `UART_REG_MAP_SIZE`, `LOG_ENGINE_REG_MAP_SIZE` and
  `UART_LOG_ENGINE_CTRL_REG_MAP_SIZE` of `uart_log_engine_wrap`, and
  `i2c_wrap_pkg::I2cInstanceSpacing` and
  `uart_wrap_pkg::UartLogEngineWrapSpacing`. The wrappers size each window
  from the address width of its register package. In `uart_wrap`,
  `UART_LOG_ENGINE_WRAP_SPACING` is also the window of each instance and must
  be a power of two (#3971).
- `AVS_CFG_1.AVS_CLOCK_SELECT` (bits 1:0) and
  `AVS_CFG_1.TURN_OFF_ALL_PREMUX_CLOCKS` (bit 10). Bits 7:0 and 15:10 are
  reserved: they read as 0 and writes to them are ignored. The module
  `avsbus_async_fifo` and its file are removed with the AVS clock domain
  (#4182).

### Fixed

- OTBN `UrndNoReseedOnReset_A` failed on the clock edge where OTBN's reset
  asserted, as every SEP reset of a running OTBN does, although `seed_en_q`
  was correctly 0. Simulations that reset a running SEP had to turn it off
  (#4120).
- SMC ROM booted, non-secure, on the invalid lifecycle values `0x4` and `0x5`,
  which it matched as RMA chiplet; it parks hart 0 on both, as the SEP ROM
  treats them (#3674).
- The SMC `BL0_PLLCLK` strap description was inverted: BL0 uses the PLL clock
  when the strap is asserted and the reference clock when it is clear (#3674).
- SMU elaboration in a synthesis front end that accepts only the synthesizable
  subset of SystemVerilog stopped at three constructs. The string parameter
  `PRELOAD_PLUSARG` of `efuse_shadow_regs` is declared only under `SIMULATION`
  without `EMULATION`, `smc_base` derives a debug bus bit from a count of set
  bits instead of `$onehot()`, and the eFuse controller cuts the APB address to
  `MIN_ADDR_WIDTH` of its register package before the narrower `s_apb_paddr`
  port. The simulation view is unchanged (#4134).
- A constraints read on a synthesized SEP or SMU netlist defined no TCM macro
  clock `SEPCLK_CPU_TCM`, and the clock bit took a data output delay: once
  `sep_cpu_tcm_req_o` flattens to a plain bus, `sep_cpu_tcm_req_o*clk` matches
  nothing. The constraints find the bit with `packed_clk_ports`, so the clock
  must stay the first member of `sep_cpu_tcm_req_t` (#4282).
- The Programmer's Guide, the SMC CPU description and the `RESET_VECTOR`
  description said that a warm reset restarts every SMC core at
  `0xC004_0000`. A warm reset keeps every `RESET_VECTOR`, so a core that
  `RESET_CTRL` releases when the warm reset ends, or later, starts at its
  programmed vector (#4189).
- The SMU boot failure table and the SMC ROM section said that SMC scratch
  register 15 keeps the first memory-health failure code for the rest of the
  boot. With `SMC_CONFIG.dft_ignore_error` set, the boot continues, and a later
  failure code, the `MEM_REPAIR_BYPASS` code or a ROM padding trap replaces it.
  The guides give the write order, and read the complete result from
  `DFX_CTRL_STATUS_SMU`, the `MEM_BIST_BYPASS` and `MEM_REPAIR_BYPASS` straps
  and `SMC_CONFIG.dft_ignore_error` (#4190).
- `NOTICE` listed antmicro/axi-vip as vendored, but the vendored i3c-core
  subset leaves it out. The entry and its empty patch directory are removed
  (#4272).
- The shared CDC and RDC setup configured `axi_cdc_clearable`,
  `cc_cdc_fifo_gray_clearable` and its source and destination modules, which
  only the previous JTAG2AXI bridge used. VC Static rejected each of these four
  lines with two `CDC_SETUP_IGNORE_COMMAND` errors. The lines are removed, and
  the CDC and RDC results do not change. The `smu_pkg` header no longer names
  pipeline fields, which `smu_cfg_t` does not have (#4300).
- The eFuse shadow register lock decode in `efuse_shadow_reg_access_control`
  called functions that read the field map and the lock inputs inside
  continuous assignments, so an event-driven simulator kept a stale decode: a
  lock set while the address stayed in one field was ignored, and a read of the
  first word of the supplementary shadow file never completed. The decode is
  now in `always_comb`; synthesis is not affected (#4403).
- The SMC and SMU synthesis and emulation integration filelists did not list the
  window packages that #3971 added, so a build from them stopped on the missing
  packages. `smc.synth.f` and `smc.emul.f` now list `smc_window_pkg.sv`, and
  `smu.synth.f` and `smu.emul.f` list `smc_window_pkg.sv` and
  `sep_window_pkg.sv` (#4328).

### RTL bugs

RTL bugs fixed on `main` since v0.7.0, each with the pull request that fixed it.

- The SEP inbound aperture rebased onto SEP-local `0x0`, where no SEP resource
  lives, so nothing in the SEP was reachable through the 16 MiB reset window
  (#4153).
- The SMC JTAG fuse-reset override released only the warm reset. The scratch
  RAM zero-fill and `smc_fuse_reset_n_delayed_o` stayed on the fuse reset, so
  with security disabled before fuse sensing no hart ran (#4096).
- The vendored `axi_demux` admitted one same-ID read fewer than `MaxTrans` per
  ID bucket (#4123).
- SEP `dbg_disable_o` was a combinational decode of the lifecycle state, the
  shadow fuses, the DEMOTE bits and security disable. A clock edge that
  changed several of them together, as the release of the shadow map does
  after every cold reset, could glitch a DTP debug gate open for long enough
  for its TCK synchronizer to capture it. Each bit leaves `sep_lifecycle_ctrl`
  from a flop that resets to disabled (#4118).
- The eFuse controller let a program of `LC_STATE[2]` through on a chiplet RMA
  token match alone, so a PROD part could be burned from `4'b0001` to
  `4'b0101`, which senses as an invalid lifecycle state on the next reset
  (#4074).
- A request that the isolated SMC L2 frontend held during a software uncore
  reset also held the cluster front port, which `CPU_CTRL` shared. A held read
  stalled every `RESET_TIMEOUT` read, and a held write stalled the `RESET_CTRL`
  write that releases the reset, from every manager, so only a cold reset
  recovered. `CPU_CTRL` is a local crossbar target of its own, and a held
  request blocks only the later accesses of the manager that sent it. Software
  must not access the L2 frontend while the uncore is held in reset (#4131).
- Entropy source: a clear of `CTRL.SHA256_WHITENING_ENABLE` while the whitener
  accumulated or hashed a block left the whitener busy, so no digest came out
  after whitening was set again, until a reset. A clear drops that block, and
  the first digest after whitening is set again covers 16 new words (#4241).
- Entropy source: with `CTRL.BYPASS_ENTROPY_COMPRESSOR` set, the 32-bit health
  test, which is off in that mode, reported adaptive-proportion, Markov and
  repetition failures from its held counts. They set `HEALTH_TEST_STATUS` and
  `INTR_STATUS.HEALTH_TEST_FAILED` and incremented the total and alert failure
  counters (#4241).
- An OCTS secondary whose `CTRL.STEP` does not divide `CREDIT_VAL` took its
  count up to `STEP` - 1 past the end of each credit window, and the next
  credit pulse moved the count back. The last step of a window adds only the
  credits left (#4293).
- The vendored I3C target ACKed every supported direct CCC sent to its static
  address before it had a dynamic address. It ACKs only SETDASA there (#4292).
- A read of `pmpaddr16` to `pmpaddr63` or `pmpcfg4` to `pmpcfg15` on the SEP
  VeeR EL2 core, which has 16 PMP entries, returned the value of one of entries
  0 to 15. An access to these CSRs raises an illegal instruction exception
  (#4191).
- An access to the SEP warm scratch registers while the watchdog reset held
  them got no response. Every later system CSR response then stalled, and the
  next warm scratch response went to the manager of the lost access. The
  access completes with SLVERR and read data 0 from an error slave (#4276).
- CSRNG decoded only bits [2:0] of the application command, so the reserved
  `acmd` values 0x9 to 0xD ran as Instantiate, Reseed, Generate, Update and
  Uninstantiate. Every `acmd` with bit 3 set acknowledges with `INVALID_ACMD`
  and sets `RECOV_ALERT_STS.CMD_STAGE_INVALID_ACMD_ALERT` (#4240).
- A command error on the CSRNG software instance set its bit in `HW_EXC_STS`
  (bit 2 in SEP) and raised `INTR_STATE.cs_hw_inst_exc`. Both report the
  hardware instances only; `SW_CMD_STS` reports the software instance (#4240).
- The SEP entropy source FIFOs `FIFO_RDATA`, `BIW_OBS_RDATA` and
  `NOISE_OBS_RDATA` captured and could be read in every lifecycle state. No
  hardware implemented the `ENTROPY_DBG` access gate that the TRNG and
  lifecycle controller chapters specify (#4355).
- Two reads of a free `CPU_CTRL.MUTEX[i]` one clock apart both got the lock: the
  lock and its register copy were two flops in series. A release by a write of 0
  or without byte strobes, followed by a read on the next clock, also left the
  lock with no owner. `MUTEX[i]` is now one register field that a read clears
  and a write sets (#4401).

### Known issues

- The integration filelists `smc.vcs.sim.f`, `smc.verilator.sim.f`,
  `smu.vcs.sim.f` and `smu.verilator.sim.f` do not list the window packages:
  `smc_window_pkg.sv`, and in the SMU lists also `sep_window_pkg.sv`, so a
  simulation built from them stops on the missing packages. Add the files, or
  regenerate the lists with `make ocah-update-integration-filelists`.
- Key Manager mailbox: a write to a register other than `WRITE_DATA` whose data
  beat arrives after its address beat gets no response and stalls the requester
  (#4303). A FIFO push ignores the write strobes, so a byte or halfword write to
  `WRITE_DATA` pushes a full word (#4407).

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

[Unreleased]: https://github.com/tenstorrent/tt-oca-harness/compare/v0.8.1...HEAD
[0.8.1]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.8.1
[0.8.0]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.8.0
[0.7.0]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.7.0
[0.6.0]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.6.0
[0.5.3]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.5.3
[0.5.2]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.5.2
[0.5.1]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.5.1
[0.5.0]: https://github.com/tenstorrent/tt-oca-harness/releases/tag/v0.5.0
