# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Canonical evidence map for OSS SMU tests.

Each test lists (CHK_ID, TOKEN, EXPECT) triples. Scoreboard logs
``EVIDENCE: <TOKEN>``.
``CHK-NONVAC`` is emitted by SmuScoreboard.check_phase when checks > 0.

What a TOKEN carries: a passing ``expect_*`` compare logged it, bound either
by an explicit ``evidence=`` argument or by the TOKEN/CHK id appearing in the
check name. EXPECT is free-text contract wording for readers and reviewers;
no code compares it against an observed value. It says what the bound compare
proved, not what the test as a whole claims.

Keys name the pyuvm type name of the test body. Every key names a test that
is enrolled in ``testlists/all.toml`` or has a body under
``cocotb_wrapper/tests``. This package is the ``env`` namespace package: the
scoreboard, this map and the FCOV ledger live here under ``cocotb/env`` and
the wrapper's env config, boot scoreboard and trace monitor under
``cocotb_wrapper/env``; both directories are on the flow's path. A testcase
that builds an ``SmuScoreboard`` and carries no rows here must be listed in
``UNMAPPED_TESTS``;
``prove_mapped_features`` raises otherwise, and it also raises for a row whose
token reached the log only through a check-name match with no ``evidence=``.
The base test calls ``prove_mapped_features`` after the scenario for leaves
that score through the shared ``SmuScoreboard``. The wrapper-native leaves
(``use_shared_env = False``) are gated by the base test another way: every
token their sequence declares in its ``EVIDENCE`` tuple, every
``required_evidence`` token on the test, and every row here must have been
logged as an ``EVIDENCE: <TOKEN>`` line before the leaf passes.
"""

from __future__ import annotations

# testcase -> recorded reason for running with no (CHK_ID, TOKEN, EXPECT) rows
UNMAPPED_TESTS: dict[str, str] = {}

# testcase -> ordered checkbox contracts (FEATURE_LIST / VPLAN aligned)
TEST_EVIDENCE: dict[str, list[tuple[str, str, str]]] = {
    "smu_alias_cache_reset_test": [
        (
            "CHK-ALIAS-RESET-TRANSPARENT",
            "ALIAS_RESET_TRANSPARENT",
            "with every alias region invalid the outbound address is unchanged and VERSION_LO "
            "at the local alias reads its reset value",
        ),
        (
            "CHK-ALIAS-CACHE-HIT",
            "ALIAS_CACHE_HIT",
            "an alias hit carries the programmed cacheable value 0..15 on AW and AR",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A and AXI waits with last state"),
    ],
    "smu_alias_dma_manager_test": [
        (
            "CHK-ALIASDMA-NOREGION-PLACE",
            "CHK-ALIASDMA-NOREGION-PLACE",
            "with every alias region at reset the copy completes with DONE equal to the launched "
            "id, the destination D holds the source pattern PX and the AR phases cover exactly "
            "the source page X and no other address",
        ),
        (
            "CHK-ALIASDMA-SRC",
            "CHK-ALIASDMA-SRC",
            "with a valid region over X the same copy completes with DONE equal to the id, D "
            "holds PY (the pattern at X', not PX) and the AR phases cover exactly X' and never X",
        ),
        (
            "CHK-ALIASDMA-DST",
            "CHK-ALIASDMA-DST",
            "with region 0 invalid and a valid region over D the same copy completes with DONE "
            "equal to the id, D' holds PX, D keeps the PY of the previous copy and the AW phases "
            "cover exactly D' and never D",
        ),
        (
            "CHK-ALIASDMA-SHARED-TABLE",
            "CHK-ALIASDMA-SHARED-TABLE",
            "the bridge write at D plus 0x200 under the still valid region over D leaves at D' "
            "plus 0x200 and the responder holds the written word, the same region that moved the "
            "iDMA destination (fabric.adoc traffic managers: the JTAG2AXI bridge passes the alias "
            "remap before filtering); the iDMA destination address is measured and logged only",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence S1<S2<S3<S4<S5<S6<PASS with strictly increasing stamps, the pass "
            "point two clk_smu_i cycles after S6 and an access in each of S2..S5, the un-remapped "
            "copy first",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every JTAG2AXI poll, iDMA DONE poll and responder capture wait finishes inside its "
            "bound with a recorded last state and none expires; the JTAG2AXI poll count is not "
            "measured",
        ),
    ],
    "smu_alias_priority_overflow_test": [
        (
            "CHK-ALIASPRI-HIT-TRANSLATE",
            "CHK-ALIASPRI-HIT-TRANSLATE",
            "the write and the read at A plus 0x7F8 leave at a translated address, not the "
            "miss-reference address, with the low 12 bits 0x7F8 kept and the same address on AW "
            "and AR",
        ),
        (
            "CHK-ALIASPRI-OVERLAP-WINNER",
            "CHK-ALIASPRI-OVERLAP-WINNER",
            "two overlapping valid regions leave exactly one of the two translated addresses, the "
            "same on both writes and the read, the read returns the last write, and a write "
            "covered only by region 1 leaves translated by its offset; the winning region index "
            "is measured and logged only",
        ),
        (
            "CHK-ALIASPRI-OFFSET-LOWBITS",
            "CHK-ALIASPRI-OFFSET-LOWBITS",
            "the leaving address minus the issued address equals the winning region's offset on "
            "both writes and the read",
        ),
        (
            "CHK-ALIASPRI-FIELDS-PRESERVED",
            "CHK-ALIASPRI-FIELDS-PRESERVED",
            "AxPROT, AxLEN, AxSIZE, AxID and AxBURST of the hit write and read equal the miss "
            "reference captured earlier from the same bridge access; AxCACHE, AxLOCK, AxQOS and "
            "AxREGION are measured and logged only",
        ),
        (
            "CHK-ALIASPRI-PAYLOAD-BYTES",
            "CHK-ALIASPRI-PAYLOAD-BYTES",
            "narrow writes of 1, 2, 4 and 8 bytes leave exactly those bytes at the winning page "
            "in 0xFF-filled memory with the neighbour bytes and the losing page unchanged; the "
            "captured AxSIZE per size is measured and logged only",
        ),
        (
            "CHK-ALIASPRI-DEGEN-EQ",
            "CHK-ALIASPRI-DEGEN-EQ",
            "the write at the START page of a valid region with START equal to END leaves at the "
            "issued address, with the overlap hit as positive control",
        ),
        (
            "CHK-ALIASPRI-DEGEN-GT",
            "CHK-ALIASPRI-DEGEN-GT",
            "the writes between END and START and at START of a valid region with START above END "
            "leave at the issued address, with the overlap hit as positive control",
        ),
        (
            "CHK-ALIASPRI-OFFSET-TOP",
            "CHK-ALIASPRI-OFFSET-TOP",
            "the write through a region whose offset reaches 0xFF_FFFF_F000 leaves at that page "
            "plus its low 12 bits with SUCCESS and the responder holds the data",
        ),
        (
            "CHK-ALIASPRI-OVERFLOW-WRAP",
            "CHK-ALIASPRI-OVERFLOW-WRAP",
            "the write whose offset sum passes bit 55 leaves at 0x0900_0000 plus its low 12 bits "
            "0x240 (alias_remap.rdl: the addition is modulo 2^44, so a carry out of bit 55 is "
            "discarded, and the lower 12 bits of the address are preserved unchanged); the "
            "initiator status is measured and logged only",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence S1<S2<S3<S4<S5<S6<S7<PASS with strictly increasing stamps, the "
            "pass point two clk_smu_i cycles after S7, an access in each of S2..S6 and at most 33 "
            "JTAG2AXI accesses",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every JTAG2AXI poll and responder capture wait finishes inside its bound with a "
            "recorded last state and none expires; the JTAG2AXI poll count is not measured",
        ),
    ],
    "smu_axi_alias_remap_manager_scope_test": [
        (
            "CHK-ALIAS-REMAP-J2A-READY",
            "CHK-ALIAS-REMAP-J2A-READY",
            "JTAG2AXI bring-up IDCODE reads 0x1",
        ),
        (
            "CHK-ALIAS-REMAP-SCOPE-S3",
            "CHK-ALIAS-REMAP-SCOPE-S3",
            "jtag2axi alias_remapped write/readback",
        ),
    ],
    "smu_axi_atomic_operation_test": [
        ("CHK-AXI-NON-ATOP", "AXI_NON_ATOP_OK", "non-ATOP SMN path completes"),
    ],
    "smu_axi_crossbar_error_handling_test": [
        (
            "CHK-SMC-PWRGOOD-DTP-POR-S2",
            "CHK-SMC-PWRGOOD-DTP-POR-S2",
            "PTAP leave-TLR with power-good + TRST released",
        ),
        ("CHK-NONVAC", "CHK-NONVAC", "ordered fence S1<PASS after leave-TLR"),
    ],
    "smu_axi_filter_allow_ns_test": [
        (
            "CHK-SMU-ALLOW-NS-J2A-READY",
            "CHK-SMU-ALLOW-NS-J2A-READY",
            "JTAG2AXI bring-up IDCODE reads 0x1",
        ),
        ("CHK-SMU-ALLOW-NS-S1", "CHK-SMU-ALLOW-NS-S1", "allow_ns=0 secure OKAY / NS DECERR"),
        ("CHK-SMU-ALLOW-NS-S2", "CHK-SMU-ALLOW-NS-S2", "dual-slot admits secure and NS"),
        ("CHK-SMU-ALLOW-NS-S3", "CHK-SMU-ALLOW-NS-S3", "clear returns DECERR for both"),
    ],
    "smu_axi_in_attribute_sweep_test": [
        (
            "CHK-AXIIN-ATTR-PROT",
            "CHK-AXIIN-ATTR-PROT",
            "all eight AxPROT encodings are admitted on AR and AW when one entry matches "
            "each prot[1] polarity, the reads returning the VERSION_LO RDL reset value",
        ),
        (
            "CHK-AXIIN-ATTR-QUAL",
            "CHK-AXIIN-ATTR-QUAL",
            "AxREGION, AxQOS and AxCACHE at 0x0 and 0xF and AxLOCK at 0 and 1 leave the "
            "response and the data unchanged, on AR and AW, and an 8-byte AxCACHE 0x0 read "
            "is OKAY with the VERSION_LO reset value",
        ),
        (
            "CHK-AXIIN-ATTR-SIZE",
            "CHK-AXIIN-ATTR-SIZE",
            "AxSIZE 0..3 each return the byte slice of the VERSION_LO RDL reset value the "
            "size selects",
        ),
        (
            "CHK-AXIIN-ATTR-LEN",
            "CHK-AXIIN-ATTR-LEN",
            "with allow_burst=0 the AxLEN 0xFF, 0xAA and 0x55 transfers are refused with "
            "DECERR while AxLEN 0 at the same address is admitted",
        ),
        (
            "CHK-AXIIN-ATTR-BURST",
            "CHK-AXIIN-ATTR-BURST",
            "the same entries refuse a multi-beat FIXED, INCR and WRAP transfer with DECERR",
        ),
        (
            "CHK-AXIOUT-WRITE",
            "CHK-AXIOUT-WRITE",
            "one SMC write above the shrunk local aperture crosses smu_axi_out, the bench "
            "responder holds the word and the B response returns OKAY",
        ),
        (
            "CHK-SMCMAP-SIZE",
            "CHK-SMCMAP-SIZE",
            "REGION_SIZE regrown to its reset value reaches smc_region_size_o and reads back over "
            "JTAG2AXI",
        ),
    ],
    "smu_aperture_map_walk_test": [
        (
            "CHK-SMCMAP-WALK-PORT",
            "CHK-SMCMAP-WALK-PORT",
            "every programmed GLOBAL_BASE and REGION_SIZE reaches smc_global_base_o and "
            "smc_region_size_o and reads back over JTAG2AXI",
        ),
        (
            "CHK-SMCMAP-WALK-INSIDE",
            "CHK-SMCMAP-WALK-INSIDE",
            "at every setting the rebased VERSION_LO read returns its RDL reset value and "
            "the rebased SCRATCH_COLD write reads back, all OKAY",
        ),
        (
            "CHK-SMCMAP-WALK-EDGE",
            "CHK-SMCMAP-WALK-EDGE",
            "at every setting the first address of the window reaches the SMC once and the word "
            "below and the address past it do not and return DECERR",
        ),
        (
            "CHK-SMCMAP-RESTORE",
            "CHK-SMCMAP-RESTORE",
            "GLOBAL_BASE written back to LOCAL_BASE reaches its port and reads back, and "
            "REGION_SIZE holds its RDL reset on its port and in its readback",
        ),
        (
            "CHK-SMCMAP-RESTORE-ACCESS",
            "CHK-SMCMAP-RESTORE-ACCESS",
            "at the restored base an ext_in read of VERSION_LO returns its RDL reset value and a "
            "write of SCRATCH_COLD reads back, all OKAY",
        ),
    ],
    "smu_axi_out_addr_len_size_test": [
        (
            "CHK-AXIOUT-SIZE",
            "CHK-AXIOUT-SIZE",
            "each JTAG2AXI write and read of 1, 2, 4 and 8 bytes at two 56-bit addresses "
            "crosses smu_axi_out once with its address and AxSIZE, and the bytes land and "
            "read back",
        ),
        (
            "CHK-AXIOUT-LEN",
            "CHK-AXIOUT-LEN",
            "a 2 KiB iDMA copy crosses smu_axi_out as bursts covering the block both ways, "
            "and the destination holds the source",
        ),
        (
            "CHK-AXIOUT-BACKPRESSURE",
            "CHK-AXIOUT-BACKPRESSURE",
            "the iDMA copy completes intact while the responder stalls every AW, W and AR, "
            "and also with only the write handshakes stalled",
        ),
        (
            "CHK-AXIOUT-ERROR-RESP",
            "CHK-AXIOUT-ERROR-RESP",
            "responder SLVERR and DECERR on a read and a write reach the bridge's port as that "
            "code and the bridge as J2A_STATUS_DECERR",
        ),
        (
            "CHK-AXIOUT-ZEROER",
            "CHK-AXIOUT-ZEROER",
            "the SMC zeroer clears 512 bytes at the responder and its busy bit returns low",
        ),
        (
            "CHK-AXIOUT-OUTPUT-REMAP",
            "CHK-AXIOUT-OUTPUT-REMAP",
            "M-mode and Xvisor output-remap region 0 accesses reach the responder at the "
            "programmed target, and a following access leaves by the default path",
        ),
    ],
    "smu_axi_out_outstanding_test": [
        (
            "CHK-AXIOUT-OUTSTANDING",
            "CHK-AXIOUT-OUTSTANDING",
            "an iDMA copy against a responder of depth 8 that delays every response "
            "completes intact with more than 3 and at most 8 writes and reads in flight "
            "at once, counted at the wires and by the responder",
        ),
        (
            "CHK-AXIOUT-OUTSTANDING-ORDER",
            "CHK-AXIOUT-OUTSTANDING-ORDER",
            "every R beat carries the data of the oldest outstanding read of its RID, "
            "every B answers an outstanding write of its BID, and none is left over",
        ),
    ],
    "smu_smc_inbound_window_sweep_test": [
        (
            "CHK-SMC-WINDOW-PROT",
            "CHK-SMC-WINDOW-PROT",
            "under every AxPROT the SMC external window's base word and a DTP port CONFIG "
            "word read and write back OKAY unchanged, and the external target and eFuse "
            "SPARE[0] accesses complete",
        ),
        (
            "CHK-SMC-WINDOW-EXTERNAL-SIZE",
            "CHK-SMC-WINDOW-EXTERNAL-SIZE",
            "every AxSIZE with each of address bits [6:0] set and cleared completes at the "
            "SMC external target",
        ),
        (
            "CHK-SMC-WINDOW-AWID-TRAIN",
            "CHK-SMC-WINDOW-AWID-TRAIN",
            "sixteen SPM writes under distinct AWIDs in flight with BREADY held are OKAY "
            "and read back",
        ),
        (
            "CHK-SMC-WINDOW-HELD-TRAIN",
            "CHK-SMC-WINDOW-HELD-TRAIN",
            "sixty-four reads and sixty-four writes launched together with responses held at "
            "the external target and at the DTP CONFIG word all complete; at the DTP word, which "
            "is unchanged, the single-beat reads and the writes are OKAY and each eight-beat read "
            "is OKAY on every beat or SLVERR on every beat, with one outcome for all thirty-two; "
            "the DTP reads around the trains and "
            "the eFuse SPARE[0] read after them are OKAY",
        ),
        (
            "CHK-SMC-WINDOW-COOL-RESET",
            "CHK-SMC-WINDOW-COOL-RESET",
            "the held cool reset pin holds the SMC primary reset asserted and its release "
            "releases it",
        ),
    ],
    "smu_cla_action_test": [
        (
            "CHK-CLA-CUSTOM-ACTION",
            "CHK-CLA-CUSTOM-ACTION",
            "each CLA custom action programmed alone drives exactly its bit of the custom "
            "action bus, and a pair with no custom enable clears it; at the SEP boundary custom "
            "action bits 0, 1, 3 and 4 raise only mpc_debug_halt_req, mpc_debug_run_req, "
            "cpu_halt_req and cpu_run_req in that order, bit 2 drives only mpc_reset_run_req to "
            "0, and bits 5 to 15 and the cleared bus leave the five inputs at (0, 0, 1, 0, 0)",
        ),
        (
            "CHK-CLA-XTRIGGER",
            "CHK-CLA-XTRIGGER",
            "with every halt mask bit clear the cross-trigger pair leaves both SMC "
            "cross-trigger lanes into the DTP low, with mask bit 0 set it raises both, and "
            "each cross-trigger action code alone raises only its own lane",
        ),
        (
            "CHK-CLA-CLOCK-HALT",
            "CHK-CLA-CLOCK-HALT",
            "with the clock-stop enable set the report and DTP clock-stop lane 0 are low "
            "with no action and high under the clock halt action, and with the enable clear "
            "lane 0 is low under the action",
        ),
    ],
    "smu_octs_reset_and_secondary_hold_test": [
        (
            "CHK-OCTSR-RESET-CSR",
            "OCTSR_RESET_CSR",
            "OCTS CTRL reads its RDL reset word, the seven other CSRs read 0 and STATUS.RUNNING is "
            "0",
        ),
        (
            "CHK-OCTSR-RESET-PIN",
            "OCTSR_RESET_PIN",
            "timer_count_o is 0 on every clk_smu sample from the bench's reset-done indication "
            "until the START write",
        ),
        (
            "CHK-OCTSR-STRAP-LOW",
            "OCTSR_STRAP_LOW",
            "SMC_ATTRIBUTES.chiplet_is_primary and STATUS.MODE read 1 and PRIMARY at the default "
            "strap, and 0 and SECONDARY with the strap low",
        ),
        (
            "CHK-OCTSR-SECONDARY-HOLD",
            "OCTSR_SECONDARY_HOLD",
            "with the seed-drawn preset written, SECONDARY ignores TIMER_START: STATUS.RUNNING 0 "
            "and timer_count_o 0 for 1024 cycles; a PRIMARY START sets RUNNING, loads the drawn "
            "preset into timer_count_o and moves it within 1024 cycles, the moved count between "
            "the preset and the preset plus the clk_smu_i edges counted from the START write",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded J2A waits and pin samplers with last state",
        ),
    ],
    "smu_otp_prod_error_resp_test": [
        (
            "CHK-OTP-PROD-SMC-REFUSED",
            "CHK-OTP-PROD-SMC-REFUSED",
            "under PROD an SMC OTP read and write of MAP SPARE[0] are refused, the read "
            "with 0xBADCAB1E, and a JTAG_PUBLIC_IDENTITY read returns SUCCESS with the word the "
            "SMC shadow image holds there",
        ),
        (
            "CHK-OTP-PROD-SEP-REFUSED",
            "CHK-OTP-PROD-SEP-REFUSED",
            "under PROD a SEP OTP read and write of MAP SPARE0 are refused, the read with "
            "0xBADCAB1E, and a write and read in the eFuse MMR token block return SUCCESS",
        ),
        (
            "CHK-OTP-PROD-SMC-RESET",
            "CHK-OTP-PROD-SMC-RESET",
            "the SMC is in reset while the cool reset pin is held, and after it a "
            "JTAG_PUBLIC_IDENTITY read over the SMC OTP bridge returns SUCCESS with the word the "
            "SMC shadow image holds there",
        ),
    ],
    "smu_lc_rma_chip_1_export_test": [
        (
            "CHK-LCG-RMACHIP1-LC-EXPORT",
            "CHK-LCG-RMACHIP1-LC-EXPORT",
            "under the RMA_CHIPLET raw 4'b0111 image lc_state_o, obs_sep_lc_state_o and "
            "smc_lc_state_in_o each equal 0x87 on one sampled cycle",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "bounded lc_settle and dbg_settle waits with last state",
        ),
        ("CHK-NONVAC", "CHK-NONVAC", "ordered sim-time fence S1<S2<S3<PASS"),
    ],
    "smu_lc_rma_sip_1_export_test": [
        (
            "CHK-LCG-RMASIP1-LC-EXPORT",
            "CHK-LCG-RMASIP1-LC-EXPORT",
            "under the RMA_SIP raw 4'b0011 image lc_state_o, obs_sep_lc_state_o and "
            "smc_lc_state_in_o each equal 0xC3 on one sampled cycle",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "bounded lc_settle and dbg_settle waits with last state",
        ),
        ("CHK-NONVAC", "CHK-NONVAC", "ordered sim-time fence S1<S2<S3<PASS"),
    ],
    "smu_lc_export_test_dev_test": [
        (
            "CHK-LC-EXPORT-WRAPPER-TEST-DEV",
            "CHK-LC-EXPORT-WRAPPER-TEST-DEV",
            "with the TEST_DEV image (raw 4'b0000) lc_state_o equals 0xF0 on the sampling edge "
            "after sep_fuse_sense_done_o is high and differs from the pre-sense word 0x0F and "
            "the SEP OTP bridge reads back the SPARE0 marker 0xA5C35A3C",
        ),
        (
            "CHK-LC-EXPORT-SEP-OBS-TEST-DEV",
            "CHK-LC-EXPORT-SEP-OBS-TEST-DEV",
            "with the TEST_DEV image (raw 4'b0000) obs_sep_lc_state_o equals 0xF0 on the "
            "sampling edge after sep_fuse_sense_done_o is high and differs from the pre-sense "
            "word 0x0F and the SEP OTP bridge reads back the SPARE0 marker 0xA5C35A3C",
        ),
        (
            "CHK-LC-EXPORT-SMC-INPUT-TEST-DEV",
            "CHK-LC-EXPORT-SMC-INPUT-TEST-DEV",
            "with the TEST_DEV image (raw 4'b0000) smc_lc_state_in_o equals 0xF0 on the "
            "sampling edge after sep_fuse_sense_done_o is high and differs from the pre-sense "
            "word 0x0F and the SEP OTP bridge reads back the SPARE0 marker 0xA5C35A3C",
        ),
        (
            "CHK-LC-FEATCTRL-TEST-DEV",
            "CHK-LC-FEATCTRL-TEST-DEV",
            "lcc_feat_ctrl_o equals 64'hFFFF_FFFF_FFFF_FFFF and differs from the 64'h0 reset value",
        ),
        (
            "CHK-LC-SMC-FUSE-DFT-TEST-DEV",
            "CHK-LC-SMC-FUSE-DFT-TEST-DEV",
            "smc_fuse_dft_disable_o reads its reset level 1 under the SEP reset and 0 after sense, "
            "with the DFT-inserted SMC fuse path open (Case 2 & SMC_FUSE_DBG)",
        ),
        (
            "CHK-LC-LANE-SMC-JTAG2AXI-TEST-DEV",
            "CHK-LC-LANE-SMC-JTAG2AXI-TEST-DEV",
            "lcc_dbg_disable_smc_jtag2axi_o equals 1'b0, corroborated by the AR/AW/B launches",
        ),
        (
            "CHK-LC-FABRIC-LAUNCH-TEST-DEV",
            "CHK-LC-FABRIC-LAUNCH-TEST-DEV",
            "an SMC fabric JTAG2AXI read and write advance the DTP-to-SMC debug AXI AR, AW and "
            "B counters by 1 each with lcc_dbg_disable_smc_jtag2axi_o at 1'b0",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the last step, stamped PASS two "
            "clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles it used and the last observed "
            "state, and none expires",
        ),
    ],
    "smu_lc_export_prod_test": [
        (
            "CHK-LC-EXPORT-WRAPPER-PROD",
            "CHK-LC-EXPORT-WRAPPER-PROD",
            "with the PROD image (raw 4'b0001) lc_state_o equals 0xE1 on the sampling edge "
            "after sep_fuse_sense_done_o is high and differs from the pre-sense word 0x0F",
        ),
        (
            "CHK-LC-EXPORT-SEP-OBS-PROD",
            "CHK-LC-EXPORT-SEP-OBS-PROD",
            "with the PROD image (raw 4'b0001) obs_sep_lc_state_o equals 0xE1 on the sampling "
            "edge after sep_fuse_sense_done_o is high and differs from the pre-sense word 0x0F",
        ),
        (
            "CHK-LC-EXPORT-SMC-INPUT-PROD",
            "CHK-LC-EXPORT-SMC-INPUT-PROD",
            "with the PROD image (raw 4'b0001) smc_lc_state_in_o equals 0xE1 on the sampling "
            "edge after sep_fuse_sense_done_o is high and differs from the pre-sense word 0x0F",
        ),
        (
            "CHK-LC-FEATCTRL-PROD",
            "CHK-LC-FEATCTRL-PROD",
            "lcc_feat_ctrl_o equals 64'hFFFF_0000_0000_0000 and differs from the 64'h0 reset value",
        ),
        (
            "CHK-LC-SMC-FUSE-DFT-PROD",
            "CHK-LC-SMC-FUSE-DFT-PROD",
            "smc_fuse_dft_disable_o reads its reset level 1 under the SEP reset and 1 after sense, "
            "with the DFT-inserted SMC fuse path closed (Case 2 & SMC_FUSE_DBG)",
        ),
        (
            "CHK-LC-LANE-SMC-JTAG2AXI-PROD",
            "CHK-LC-LANE-SMC-JTAG2AXI-PROD",
            "lcc_dbg_disable_smc_jtag2axi_o equals 1'b1",
        ),
        (
            "CHK-LC-FABRIC-NOLAUNCH-PROD",
            "CHK-LC-FABRIC-NOLAUNCH-PROD",
            "an SMC fabric JTAG2AXI read and write leave the AR, AW and B counters unchanged "
            "with lcc_dbg_disable_smc_jtag2axi_o at 1'b1, and in the same leaf a SEP OTP bridge "
            "write of 0x5A3CA5C3 to SEC_DISABLE_TOKEN_I[7] and a read back both complete with "
            "SUCCESS and the read returns 0x5A3CA5C3, a MAP SPARE0 read between them returning "
            "another word",
        ),
        (
            "CHK-LC-STAP-SEP-PARKED-PROD",
            "CHK-LC-STAP-SEP-PARKED-PROD",
            "the SEP STAP host TMS holds 1'b1 on every sample and its TDO enable stays low "
            "while the PTAP TMS toggles, and a 3DCR capture reads Select as 0 after Select was "
            "written as 1",
        ),
        (
            "CHK-LC-SIB-DFD-CLOSED-PROD",
            "CHK-LC-SIB-DFD-CLOSED-PROD",
            "the DFD SIB (DR bit 0) captures 0 after 1 was shifted into it, the DR is 3 bits "
            "long and no host select asserts",
        ),
        (
            "CHK-LC-SIB-DFT-NONSECURE-CLOSED-PROD",
            "CHK-LC-SIB-DFT-NONSECURE-CLOSED-PROD",
            "the DFT non-secure SIB (DR bit 1) captures 0 after 1 was shifted into it, the DR "
            "is 3 bits long and no host select asserts",
        ),
        (
            "CHK-LC-SIB-DFT-SECURE-CLOSED-PROD",
            "CHK-LC-SIB-DFT-SECURE-CLOSED-PROD",
            "the DFT secure SIB (DR bit 2) captures 0 after 1 was shifted into it, the DR is 3 "
            "bits long and no host select asserts",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the last step, stamped PASS two "
            "clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles it used and the last observed "
            "state, and none expires",
        ),
    ],
    "smu_lc_export_prod_end_test": [
        (
            "CHK-LC-EXPORT-WRAPPER-PROD-END",
            "CHK-LC-EXPORT-WRAPPER-PROD-END",
            "with the PROD_END image (raw 4'b1000) lc_state_o equals 0x78 on the sampling edge "
            "after sep_fuse_sense_done_o is high and differs from the pre-sense word 0x0F",
        ),
        (
            "CHK-LC-EXPORT-SEP-OBS-PROD-END",
            "CHK-LC-EXPORT-SEP-OBS-PROD-END",
            "with the PROD_END image (raw 4'b1000) obs_sep_lc_state_o equals 0x78 on the "
            "sampling edge after sep_fuse_sense_done_o is high and differs from the pre-sense "
            "word 0x0F",
        ),
        (
            "CHK-LC-EXPORT-SMC-INPUT-PROD-END",
            "CHK-LC-EXPORT-SMC-INPUT-PROD-END",
            "with the PROD_END image (raw 4'b1000) smc_lc_state_in_o equals 0x78 on the "
            "sampling edge after sep_fuse_sense_done_o is high and differs from the pre-sense "
            "word 0x0F",
        ),
        (
            "CHK-LC-FEATCTRL-PROD-END",
            "CHK-LC-FEATCTRL-PROD-END",
            "lcc_feat_ctrl_o equals 64'hFFFF_0000_0000_0000 and differs from the 64'h0 reset value",
        ),
        (
            "CHK-LC-SMC-FUSE-DFT-PROD-END",
            "CHK-LC-SMC-FUSE-DFT-PROD-END",
            "smc_fuse_dft_disable_o reads its reset level 1 under the SEP reset and 1 after sense, "
            "with the DFT-inserted SMC fuse path closed (Case 2 & SMC_FUSE_DBG)",
        ),
        (
            "CHK-LC-FABRIC-NOLAUNCH-PROD-END",
            "CHK-LC-FABRIC-NOLAUNCH-PROD-END",
            "an SMC fabric JTAG2AXI read and write leave the AR, AW and B counters unchanged "
            "with lcc_dbg_disable_smc_jtag2axi_o at 1'b1, and in the same leaf a SEP OTP bridge "
            "write of 0x5A3CA5C3 to SEC_DISABLE_TOKEN_I[7] and a read back both complete with "
            "SUCCESS and the read returns 0x5A3CA5C3, a MAP SPARE0 read between them returning "
            "another word",
        ),
        (
            "CHK-LC-STAP-SEP-PARKED-PROD-END",
            "CHK-LC-STAP-SEP-PARKED-PROD-END",
            "the SEP STAP host TMS holds 1'b1 on every sample and its TDO enable stays low "
            "while the PTAP TMS toggles, and a 3DCR capture reads Select as 0 after Select was "
            "written as 1",
        ),
        (
            "CHK-LC-SIB-DFD-CLOSED-PROD-END",
            "CHK-LC-SIB-DFD-CLOSED-PROD-END",
            "the DFD SIB (DR bit 0) captures 0 after 1 was shifted into it, the DR is 3 bits "
            "long and no host select asserts",
        ),
        (
            "CHK-LC-SIB-DFT-NONSECURE-CLOSED-PROD-END",
            "CHK-LC-SIB-DFT-NONSECURE-CLOSED-PROD-END",
            "the DFT non-secure SIB (DR bit 1) captures 0 after 1 was shifted into it, the DR "
            "is 3 bits long and no host select asserts",
        ),
        (
            "CHK-LC-SIB-DFT-SECURE-CLOSED-PROD-END",
            "CHK-LC-SIB-DFT-SECURE-CLOSED-PROD-END",
            "the DFT secure SIB (DR bit 2) captures 0 after 1 was shifted into it, the DR is 3 "
            "bits long and no host select asserts",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the last step, stamped PASS two "
            "clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles it used and the last observed "
            "state, and none expires",
        ),
    ],
    "smu_lc_export_rma_sip_0_test": [
        (
            "CHK-LC-EXPORT-WRAPPER-RMA-SIP",
            "CHK-LC-EXPORT-WRAPPER-RMA-SIP",
            "with the RMA_SIP image (raw 4'b0010) lc_state_o equals 0xD2 on the sampling edge "
            "after sep_fuse_sense_done_o is high and differs from the pre-sense word 0x0F",
        ),
        (
            "CHK-LC-EXPORT-SEP-OBS-RMA-SIP",
            "CHK-LC-EXPORT-SEP-OBS-RMA-SIP",
            "with the RMA_SIP image (raw 4'b0010) obs_sep_lc_state_o equals 0xD2 on the "
            "sampling edge after sep_fuse_sense_done_o is high and differs from the pre-sense "
            "word 0x0F",
        ),
        (
            "CHK-LC-EXPORT-SMC-INPUT-RMA-SIP",
            "CHK-LC-EXPORT-SMC-INPUT-RMA-SIP",
            "with the RMA_SIP image (raw 4'b0010) smc_lc_state_in_o equals 0xD2 on the sampling "
            "edge after sep_fuse_sense_done_o is high and differs from the pre-sense word 0x0F",
        ),
        (
            "CHK-LC-FEATCTRL-RMA-SIP",
            "CHK-LC-FEATCTRL-RMA-SIP",
            "lcc_feat_ctrl_o equals 64'hFFFF_FFFF_FFFF_FFFF and differs from the 64'h0 reset value",
        ),
        (
            "CHK-LC-SMC-FUSE-DFT-RMA-SIP",
            "CHK-LC-SMC-FUSE-DFT-RMA-SIP",
            "smc_fuse_dft_disable_o reads its reset level 1 under the SEP reset and 0 after sense, "
            "with the DFT-inserted SMC fuse path open (Case 2 & SMC_FUSE_DBG)",
        ),
        (
            "CHK-LC-FABRIC-LAUNCH-RMA-SIP",
            "CHK-LC-FABRIC-LAUNCH-RMA-SIP",
            "an SMC fabric JTAG2AXI read and write advance the DTP-to-SMC debug AXI AR, AW and "
            "B counters by 1 each with lcc_dbg_disable_smc_jtag2axi_o at 1'b0",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the last step, stamped PASS two "
            "clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles it used and the last observed "
            "state, and none expires",
        ),
    ],
    "smu_lc_export_rma_chiplet_0_test": [
        (
            "CHK-LC-EXPORT-WRAPPER-RMA-CHIPLET",
            "CHK-LC-EXPORT-WRAPPER-RMA-CHIPLET",
            "with the RMA_CHIPLET image (raw 4'b0110) lc_state_o equals 0x96 on the sampling "
            "edge after sep_fuse_sense_done_o is high and differs from the pre-sense word 0x0F",
        ),
        (
            "CHK-LC-EXPORT-SEP-OBS-RMA-CHIPLET",
            "CHK-LC-EXPORT-SEP-OBS-RMA-CHIPLET",
            "with the RMA_CHIPLET image (raw 4'b0110) obs_sep_lc_state_o equals 0x96 on the "
            "sampling edge after sep_fuse_sense_done_o is high and differs from the pre-sense "
            "word 0x0F",
        ),
        (
            "CHK-LC-EXPORT-SMC-INPUT-RMA-CHIPLET",
            "CHK-LC-EXPORT-SMC-INPUT-RMA-CHIPLET",
            "with the RMA_CHIPLET image (raw 4'b0110) smc_lc_state_in_o equals 0x96 on the "
            "sampling edge after sep_fuse_sense_done_o is high and differs from the pre-sense "
            "word 0x0F",
        ),
        (
            "CHK-LC-FEATCTRL-RMA-CHIPLET",
            "CHK-LC-FEATCTRL-RMA-CHIPLET",
            "lcc_feat_ctrl_o equals 64'hFFFF_FFFF_FFFF_FFFF and differs from the 64'h0 reset value",
        ),
        (
            "CHK-LC-SMC-FUSE-DFT-RMA-CHIPLET",
            "CHK-LC-SMC-FUSE-DFT-RMA-CHIPLET",
            "smc_fuse_dft_disable_o reads its reset level 1 under the SEP reset and 0 after sense, "
            "with the DFT-inserted SMC fuse path open (Case 2 & SMC_FUSE_DBG)",
        ),
        (
            "CHK-LC-FABRIC-LAUNCH-RMA-CHIPLET",
            "CHK-LC-FABRIC-LAUNCH-RMA-CHIPLET",
            "an SMC fabric JTAG2AXI read and write advance the DTP-to-SMC debug AXI AR, AW and "
            "B counters by 1 each with lcc_dbg_disable_smc_jtag2axi_o at 1'b0",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the last step, stamped PASS two "
            "clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles it used and the last observed "
            "state, and none expires",
        ),
    ],
    "smu_lc_sec_dis_over_sigint_prod_test": [
        (
            "CHK-LC-SECDIS-TOKEN-MATCH-JTAG-PROD",
            "CHK-LC-SECDIS-TOKEN-MATCH-JTAG-PROD",
            "SEC_DISABLE_TOKEN_MATCH reads 6'b010101 after the eight all-zero token words and "
            "the TOKEN_EOP go bit, and read a value different from 6'b010101 before the go bit "
            "with SUCCESS over the SEP OTP bridge",
        ),
        (
            "CHK-LC-OTP-SEP-POLICY-PROD-MMR",
            "CHK-LC-OTP-SEP-POLICY-PROD-MMR",
            "in PROD the eight SEC_DISABLE_TOKEN_I writes, the TOKEN_EOP write, the "
            "SEC_DISABLE_TOKEN_I[0] read and the SEC_DISABLE_TOKEN_MATCH read each complete "
            "with SUCCESS, and the match read returns 6'b010101",
        ),
        (
            "CHK-LC-SECDIS-NET-PROD",
            "CHK-LC-SECDIS-NET-PROD",
            "the security-disable net is 1'b0 at the SMU and at the SMC before the token and "
            "1'b1 at both after the match",
        ),
        (
            "CHK-LC-SECDIS-FEATCTRL-PROD",
            "CHK-LC-SECDIS-FEATCTRL-PROD",
            "lcc_feat_ctrl_o equals 64'hFFFF_0000_0000_0000 before the match and "
            "64'hFFFF_FFFF_FFFF_FFFF after it",
        ),
        (
            "CHK-LC-SECDIS-SEP-STAP-OPEN-PROD",
            "CHK-LC-SECDIS-SEP-STAP-OPEN-PROD",
            "the SEP STAP host TMS is parked at 1'b1 with TDO enable low in the closed posture "
            "and follows the PTAP TMS (equal edge count, more than while parked) with TDO "
            "enable asserted after the match",
        ),
        (
            "CHK-LC-SECDIS-OTHER-STAPS-OPEN-PROD",
            "CHK-LC-SECDIS-OTHER-STAPS-OPEN-PROD",
            "the I/O, SMC and extra STAP host TMS each follow the PTAP TMS (equal edge count) "
            "with TDO enable asserted after the match",
        ),
        (
            "CHK-LC-SECDIS-SIBS-OPEN-PROD",
            "CHK-LC-SECDIS-SIBS-OPEN-PROD",
            "the DFD, DFT non-secure and DFT secure SIBs each capture 1 after 1 was shifted in, "
            "their bench cells join the loop and each host select asserts",
        ),
        (
            "CHK-LC-SECDIS-FABRIC-LAUNCH-PROD",
            "CHK-LC-SECDIS-FABRIC-LAUNCH-PROD",
            "AR, AW and B at the DTP-to-SMC debug AXI port advance by 1 each after the match, "
            "with all three unchanged before it and a SEP OTP bridge read completing with SUCCESS "
            "in the same leaf",
        ),
        (
            "CHK-LC-SECDIS-HOLDS-UNDER-SIGINT-INJECT-PROD",
            "CHK-LC-SECDIS-HOLDS-UNDER-SIGINT-INJECT-PROD",
            "with lc_sigint_inject_i high and the match held, lc_sigint_err_o is 1, "
            "lcc_feat_ctrl_o equals 64'hFFFF_FFFF_FFFF_FFFF, the SEP STAP host TMS follows the "
            "PTAP TMS and an SMC fabric JTAG2AXI launches AR, AW and B; after the release "
            "lc_sigint_err_o is 0 and lcc_feat_ctrl_o stays all ones",
        ),
        (
            "CHK-LC-SMC-OTP-CLOSED-UNDER-SECDIS-SIGINT-PROD",
            "CHK-LC-SMC-OTP-CLOSED-UNDER-SECDIS-SIGINT-PROD",
            "with the match held, an SMC OTP bridge read of JTAG_PUBLIC_IDENTITY word 0 "
            "returns SUCCESS with the word the SMC shadow image holds there before the inject, "
            "is refused with 0xBADCAB1E while lc_sigint_inject_i is high "
            "with lc_sigint_err_o at 1 and the security-disable net at 1'b1 at the SMU and the "
            "SMC, and returns SUCCESS with that word again after the release",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the injection release, stamped PASS two "
            "clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles it used and the last observed "
            "state, and none expires",
        ),
    ],
    "smu_lc_demote_test_dev_test": [
        (
            "CHK-LC-DEMOTE-REACH-1-TEST-DEV",
            "CHK-LC-DEMOTE-REACH-1-TEST-DEV",
            "after the DEMOTE_1.demote system-bus write over the SEP STAP and debug module "
            "(dmstatus.version 2) lcc_demote_state_1_o differs from the code sampled at the "
            "baseline and lcc_demote_state_2_o equals its baseline code; the absolute codes are "
            "measured and logged only",
        ),
        (
            "CHK-LC-DEMOTE-FORCES-DBG1-TEST-DEV",
            "CHK-LC-DEMOTE-FORCES-DBG1-TEST-DEV",
            "lcc_feat_ctrl_o equals 64'hFFFF_FFFF_FDFF_FFF3 at the baseline and "
            "64'hFFFF_FFFF_FDFF_FFFF after DEMOTE_1.demote: bits 2 and 3 read 1 over the "
            "SIP_DIS bits and bit 25 stays 0",
        ),
        (
            "CHK-LC-DEMOTE-LOCK-PERSIST-TEST-DEV",
            "CHK-LC-DEMOTE-LOCK-PERSIST-TEST-DEV",
            "after DEMOTE_1.lock a system-bus read of DEMOTE_1 returns 64'h3 (demote and lock "
            "both set) and lcc_feat_ctrl_o still equals 64'hFFFF_FFFF_FDFF_FFFF; the post-lock "
            "demote code is measured and logged only",
        ),
        (
            "CHK-LC-DEMOTE-REACH-2-TEST-DEV",
            "CHK-LC-DEMOTE-REACH-2-TEST-DEV",
            "after the DEMOTE_2.demote system-bus write lcc_demote_state_2_o differs from its "
            "baseline code and lcc_demote_state_1_o equals the code it held after the lock; the "
            "absolute codes are measured and logged only",
        ),
        (
            "CHK-LC-DEMOTE-FORCES-DBG2-TEST-DEV",
            "CHK-LC-DEMOTE-FORCES-DBG2-TEST-DEV",
            "lcc_feat_ctrl_o equals 64'hFFFF_FFFF_FFFF_FFFF after DEMOTE_2.demote: bit 25, "
            "still 0 after DEMOTE_1 alone, reads 1",
        ),
        (
            "CHK-LC-DEMOTE-COLDCLEAR-CODES-TEST-DEV",
            "CHK-LC-DEMOTE-COLDCLEAR-CODES-TEST-DEV",
            "after the chiplet cold reset and sense done lcc_demote_state_1_o and "
            "lcc_demote_state_2_o equal their baseline codes, each having differed from it "
            "before the reset",
        ),
        (
            "CHK-LC-DEMOTE-COLDCLEAR-FEATCTRL-TEST-DEV",
            "CHK-LC-DEMOTE-COLDCLEAR-FEATCTRL-TEST-DEV",
            "after the chiplet cold reset and sense done lcc_feat_ctrl_o equals "
            "64'hFFFF_FFFF_FDFF_FFF3 again, having been 64'hFFFF_FFFF_FFFF_FFFF before the "
            "reset",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the cold-reset samples, stamped PASS two "
            "clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles, polls or retries it used and the "
            "last observed state, and none expires",
        ),
    ],
    "smu_lc_dis_sys_chiplet_dbg_test_dev_test": [
        (
            "CHK-LC-FEATCTRL-SYS-DIS-CHIPLET-DBG-TEST-DEV",
            "CHK-LC-FEATCTRL-SYS-DIS-CHIPLET-DBG-TEST-DEV",
            "lcc_feat_ctrl_o equals 64'hFFFF_FFFF_FFFF_FFFD after the sense-done wait "
            "(SYS_DIS bit 1 alone clears feature-control bit 1 in TEST_DEV) and differs from "
            "the 64'h0 reset value",
        ),
        (
            "CHK-LC-CASE1-CONTROL-SYS-DIS-CHIPLET-DBG",
            "CHK-LC-CASE1-CONTROL-SYS-DIS-CHIPLET-DBG",
            "the I/O STAP host TMS edge count equals the PTAP TMS edge count with both levels "
            "seen and its TDO-enable asserted, and the DFD SIB captures 1 with its bench cell "
            "in the loop, its host select asserted and the other two selects low (Case 1 open: "
            "the JTAG stimulus is live)",
        ),
        (
            "CHK-LC-FABRIC-NOLAUNCH-SYS-DIS-CHIPLET-DBG",
            "CHK-LC-FABRIC-NOLAUNCH-SYS-DIS-CHIPLET-DBG",
            "AR, AW and B at the DTP-to-SMC debug AXI port do not move across an SMC fabric "
            "JTAG2AXI read and write and lcc_dbg_disable_smc_jtag2axi_o equals 1'b1 before and "
            "after, with the Case 1 control passing in the same leaf",
        ),
        (
            "CHK-LC-STAP-SMC-PARKED-SYS-DIS-CHIPLET-DBG",
            "CHK-LC-STAP-SMC-PARKED-SYS-DIS-CHIPLET-DBG",
            "with the SMC debug STAP selected over the PTAP its host TMS holds 1'b1 on every "
            "sample while jtag_tms shows at least the minimum edge count, its host TDO-enable "
            "stays low and a 3DCR capture reads Select as 0 after 1 was written",
        ),
        (
            "CHK-LC-STAP-EXTRA-PARKED-SYS-DIS-CHIPLET-DBG",
            "CHK-LC-STAP-EXTRA-PARKED-SYS-DIS-CHIPLET-DBG",
            "with the extra STAP selected over the PTAP its host TMS holds 1'b1 on every sample "
            "while jtag_tms shows at least the minimum edge count, its host TDO-enable stays "
            "low and a 3DCR capture reads Select as 0 after 1 was written",
        ),
        (
            "CHK-LC-SIB-NONSECURE-CLOSED-SYS-DIS-CHIPLET-DBG",
            "CHK-LC-SIB-NONSECURE-CLOSED-SYS-DIS-CHIPLET-DBG",
            "the DFT non-secure SIB (DR bit 1) captures 0 after 1 was shifted into it, the DR "
            "stays 3 bits long (the flush patterns return), no host select asserts and TCKs "
            "were seen",
        ),
        (
            "CHK-LC-STAP-SEP-PARKED-SYS-DIS-CHIPLET-DBG",
            "CHK-LC-STAP-SEP-PARKED-SYS-DIS-CHIPLET-DBG",
            "with the SEP debug STAP selected over the PTAP its host TMS holds 1'b1 on every "
            "sample while jtag_tms shows at least the minimum edge count, its host TDO-enable "
            "stays low and a 3DCR capture reads Select as 0 after 1 was written",
        ),
        (
            "CHK-LC-SIB-SECURE-CLOSED-SYS-DIS-CHIPLET-DBG",
            "CHK-LC-SIB-SECURE-CLOSED-SYS-DIS-CHIPLET-DBG",
            "the DFT secure SIB (DR bit 2) captures 0 after 1 was shifted into it, the DR stays "
            "3 bits long (the flush patterns return), no host select asserts and TCKs were seen",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the DFT secure SIB leg, stamped PASS two "
            "clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles used and the last observed state, "
            "and none expires",
        ),
    ],
    "smu_lc_dis_sip_sep_dbg_test_dev_test": [
        (
            "CHK-LC-FEATCTRL-SIP-DIS-SEP-DBG-TEST-DEV",
            "CHK-LC-FEATCTRL-SIP-DIS-SEP-DBG-TEST-DEV",
            "lcc_feat_ctrl_o equals 64'hFFFF_FFFF_FFFF_FFFE after the sense-done wait "
            "(SIP_DIS bit 0 alone clears feature-control bit 0 in TEST_DEV) and differs from "
            "the 64'h0 reset value",
        ),
        (
            "CHK-LC-FABRIC-LAUNCH-SIP-DIS-SEP-DBG-TEST-DEV",
            "CHK-LC-FABRIC-LAUNCH-SIP-DIS-SEP-DBG-TEST-DEV",
            "AR, AW and B at the DTP-to-SMC debug AXI port each advance by 1 across an SMC "
            "fabric JTAG2AXI read and write and lcc_dbg_disable_smc_jtag2axi_o equals 1'b0 "
            "before and after (Case 2 open, SEP_DBG disabled)",
        ),
        (
            "CHK-LC-STAP-SMC-OPEN-SIP-DIS-SEP-DBG",
            "CHK-LC-STAP-SMC-OPEN-SIP-DIS-SEP-DBG",
            "with the SMC debug STAP selected over the PTAP its host TMS edge count equals the "
            "PTAP TMS edge count with both levels seen, the PTAP edges reach at least the IR "
            "width and its TDO-enable asserts",
        ),
        (
            "CHK-LC-STAP-EXTRA-OPEN-SIP-DIS-SEP-DBG",
            "CHK-LC-STAP-EXTRA-OPEN-SIP-DIS-SEP-DBG",
            "with the extra STAP selected over the PTAP its host TMS edge count equals the PTAP "
            "TMS edge count with both levels seen, the PTAP edges reach at least the IR width "
            "and its TDO-enable asserts",
        ),
        (
            "CHK-LC-SIB-NONSECURE-OPEN-SIP-DIS-SEP-DBG",
            "CHK-LC-SIB-NONSECURE-OPEN-SIP-DIS-SEP-DBG",
            "the DFT non-secure SIB captures 1 after 1 was shifted into DR bit 1 and its bench "
            "cell joins the loop (both scans return the words of the SIB and bench-cell model), "
            "its host select asserts and the other two selects stay low",
        ),
        (
            "CHK-LC-CASE1-CONTROL-SIP-DIS-SEP-DBG",
            "CHK-LC-CASE1-CONTROL-SIP-DIS-SEP-DBG",
            "the I/O STAP host TMS edge count equals the PTAP TMS edge count with both levels "
            "seen and its TDO-enable asserted, and the DFD SIB captures 1 with its bench cell "
            "in the loop, its host select asserted and the other two selects low (Case 1 open: "
            "the JTAG stimulus is live)",
        ),
        (
            "CHK-LC-STAP-SEP-PARKED-SIP-DIS-SEP-DBG",
            "CHK-LC-STAP-SEP-PARKED-SIP-DIS-SEP-DBG",
            "with the SEP debug STAP selected over the PTAP its host TMS holds 1'b1 on every "
            "sample while jtag_tms shows at least the minimum edge count, its host TDO-enable "
            "stays low and a 3DCR capture reads Select as 0 after 1 was written",
        ),
        (
            "CHK-LC-SIB-SECURE-CLOSED-SIP-DIS-SEP-DBG",
            "CHK-LC-SIB-SECURE-CLOSED-SIP-DIS-SEP-DBG",
            "the DFT secure SIB (DR bit 2) captures 0 after 1 was shifted into it, the DR stays "
            "3 bits long (the flush patterns return), no host select asserts and TCKs were seen",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the DFT secure SIB leg, stamped PASS two "
            "clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles used and the last observed state, "
            "and none expires",
        ),
    ],
    "smu_lc_dis_sys_not_binding_rma_sip_test": [
        (
            "CHK-LC-SYSDIS-SEP-DBG-IGNORED-RMA-SIP",
            "CHK-LC-SYSDIS-SEP-DBG-IGNORED-RMA-SIP",
            "lc_state_o is the RMA_SIP word 8'hD2 and lcc_feat_ctrl_o equals "
            "64'hFFFF_FFFF_FFFF_FFFF with bit 0 set although SYS_DIS bit 0 is set in the word "
            "the DUT holds, read back over the SEP debug module's system bus and equal to the "
            "image vector (SYS_DIS 64'h0000_0000_0100_0003, SIP_DIS 0), after the sense-done "
            "wait and a value differing from the 64'h0 reset value",
        ),
        (
            "CHK-LC-SYSDIS-CHIPLET-DBG-IGNORED-RMA-SIP",
            "CHK-LC-SYSDIS-CHIPLET-DBG-IGNORED-RMA-SIP",
            "lc_state_o is the RMA_SIP word 8'hD2 and lcc_feat_ctrl_o equals "
            "64'hFFFF_FFFF_FFFF_FFFF with bit 1 set although SYS_DIS bit 1 is set in the word "
            "the DUT holds, read back over the SEP debug module's system bus and equal to the "
            "image vector (SYS_DIS 64'h0000_0000_0100_0003, SIP_DIS 0), after the sense-done "
            "wait and a value differing from the 64'h0 reset value",
        ),
        (
            "CHK-LC-SYSDIS-SIP-DBG-IGNORED-RMA-SIP",
            "CHK-LC-SYSDIS-SIP-DBG-IGNORED-RMA-SIP",
            "lc_state_o is the RMA_SIP word 8'hD2 and lcc_feat_ctrl_o equals "
            "64'hFFFF_FFFF_FFFF_FFFF with bit 24 set although SYS_DIS bit 24 is set in the word "
            "the DUT holds, read back over the SEP debug module's system bus and equal to the "
            "image vector (SYS_DIS 64'h0000_0000_0100_0003, SIP_DIS 0), after the sense-done "
            "wait and a value differing from the 64'h0 reset value",
        ),
        (
            "CHK-LC-STAP-SEP-OPEN-RMA-SIP-SYS-DIS",
            "CHK-LC-STAP-SEP-OPEN-RMA-SIP-SYS-DIS",
            "with the SEP debug STAP selected over the PTAP its host TMS edge count equals the "
            "PTAP TMS edge count with both levels seen, the PTAP edges reach at least the IR "
            "width and its TDO-enable asserts",
        ),
        (
            "CHK-LC-SIB-SECURE-OPEN-RMA-SIP-SYS-DIS",
            "CHK-LC-SIB-SECURE-OPEN-RMA-SIP-SYS-DIS",
            "the DFT secure SIB captures 1 after 1 was shifted into DR bit 2 and its bench cell "
            "joins the loop (both scans return the words of the SIB and bench-cell model), its "
            "host select asserts and the other two selects stay low",
        ),
        (
            "CHK-LC-STAP-SMC-OPEN-RMA-SIP-SYS-DIS",
            "CHK-LC-STAP-SMC-OPEN-RMA-SIP-SYS-DIS",
            "with the SMC debug STAP selected over the PTAP its host TMS edge count equals the "
            "PTAP TMS edge count with both levels seen, the PTAP edges reach at least the IR "
            "width and its TDO-enable asserts",
        ),
        (
            "CHK-LC-STAP-IO-OPEN-RMA-SIP-SYS-DIS",
            "CHK-LC-STAP-IO-OPEN-RMA-SIP-SYS-DIS",
            "with the I/O STAP selected over the PTAP its host TMS edge count equals the PTAP "
            "TMS edge count with both levels seen, the PTAP edges reach at least the IR width "
            "and its TDO-enable asserts",
        ),
        (
            "CHK-LC-SIB-DFD-OPEN-RMA-SIP-SYS-DIS",
            "CHK-LC-SIB-DFD-OPEN-RMA-SIP-SYS-DIS",
            "the DFD SIB captures 1 after 1 was shifted into DR bit 0 and its bench cell joins "
            "the loop (both scans return the words of the SIB and bench-cell model), its host "
            "select asserts and the other two selects stay low",
        ),
        (
            "CHK-LC-FABRIC-CONTROL-RMA-SIP-SYS-DIS",
            "CHK-LC-FABRIC-CONTROL-RMA-SIP-SYS-DIS",
            "AR, AW and B at the DTP-to-SMC debug AXI port each advance by 1 across an SMC "
            "fabric JTAG2AXI read and write and lcc_dbg_disable_smc_jtag2axi_o equals 1'b0 "
            "before and after (nothing closed with SYS_DIS bits 0, 1 and 24 set)",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the SYS_DIS read-back and compare, "
            "stamped PASS two clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles used and the last observed state, "
            "and none expires",
        ),
    ],
    "smu_lc_dis_sip_sep_dbg_rma_sip_test": [
        (
            "CHK-LC-FEATCTRL-SIP-DIS-SEP-DBG-RMA-SIP",
            "CHK-LC-FEATCTRL-SIP-DIS-SEP-DBG-RMA-SIP",
            "lcc_feat_ctrl_o equals 64'hFFFF_FFFF_FFFF_FFFE after the sense-done wait "
            "(SIP_DIS bit 0 binds in RMA_SIP and clears feature-control bit 0 alone) and "
            "differs from the 64'h0 reset value",
        ),
        (
            "CHK-LC-CASE1-CONTROL-SIP-DIS-RMA-SIP",
            "CHK-LC-CASE1-CONTROL-SIP-DIS-RMA-SIP",
            "the I/O STAP host TMS edge count equals the PTAP TMS edge count with both levels "
            "seen and its TDO-enable asserted, and the DFD SIB captures 1 with its bench cell "
            "in the loop, its host select asserted and the other two selects low (Case 1 open: "
            "the JTAG stimulus is live)",
        ),
        (
            "CHK-LC-CASE2-CONTROL-SIP-DIS-RMA-SIP",
            "CHK-LC-CASE2-CONTROL-SIP-DIS-RMA-SIP",
            "the SMC debug STAP host TMS edge count equals the PTAP TMS edge count with both "
            "levels seen and its TDO-enable asserted, and AR, AW and B at the DTP-to-SMC debug "
            "AXI port each advance by 1 across an SMC fabric JTAG2AXI read and write (Case 2 "
            "open: SEP_DBG alone is cleared)",
        ),
        (
            "CHK-LC-CASE3-CLOSED-SEP-STAP-RMA-SIP",
            "CHK-LC-CASE3-CLOSED-SEP-STAP-RMA-SIP",
            "with the SEP debug STAP selected over the PTAP its host TMS holds 1'b1 on every "
            "sample while jtag_tms shows at least the minimum edge count, its host TDO-enable "
            "stays low and a 3DCR capture reads Select as 0 after 1 was written",
        ),
        (
            "CHK-LC-CASE3-CLOSED-SECURE-SIB-RMA-SIP",
            "CHK-LC-CASE3-CLOSED-SECURE-SIB-RMA-SIP",
            "the DFT secure SIB (DR bit 2) captures 0 after 1 was shifted into it, the DR stays "
            "3 bits long (the flush patterns return), no host select asserts and TCKs were seen",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the DFT secure SIB leg, stamped PASS two "
            "clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles used and the last observed state, "
            "and none expires",
        ),
    ],
    "smu_lc_secure_tm_scope_prod_test": [
        (
            "CHK-LC-SECTM-PROD-PROFILE",
            "CHK-LC-SECTM-PROD-PROFILE",
            "tb_secure_tm reads 0 on every sample under the SEP reset with the strap high from "
            "the first clock and reads 1 after sep_fuse_sense_done_o rises, while "
            "lcc_feat_ctrl_o equals 64'hFFFF_0000_0000_0000, the undemoted PROD word",
        ),
        (
            "CHK-LC-SECTM-DFT-SIBS-CLOSED-STRAP-HIGH",
            "CHK-LC-SECTM-DFT-SIBS-CLOSED-STRAP-HIGH",
            "with tb_secure_tm = 1 the DFT non-secure and DFT secure SIBs capture 0 after 1 was "
            "shifted into them, the DR stays 3 bits long (the flush patterns return) and no "
            "host select asserts",
        ),
        (
            "CHK-LC-SECTM-SECDIS-NOT-QUALIFIED",
            "CHK-LC-SECTM-SECDIS-NOT-QUALIFIED",
            "the eight SEC_DISABLE_TOKEN_I writes, the TOKEN_EOP write and the match read "
            "complete with SUCCESS and the match status reads 6'b010101; lcc_feat_ctrl_o then "
            "equals 64'hFFFF_FFFF_FFFF_FFFF and tb_secure_tm still reads 1",
        ),
        (
            "CHK-LC-SECTM-INT-SECDIS-JOINT",
            "CHK-LC-SECTM-INT-SECDIS-JOINT",
            "with tb_secure_tm = 1 and the match held, lcc_feat_ctrl_o equals "
            "64'hFFFF_FFFF_FFFF_FFFF and the DFT non-secure and DFT secure SIBs capture 1 with "
            "their bench cells in the loop and their host selects asserted, where both captured "
            "0 before the match",
        ),
        (
            "CHK-LC-SECTM-COLD-RESET-CLEARS-STRAP-LOW",
            "CHK-LC-SECTM-COLD-RESET-CLEARS-STRAP-LOW",
            "after a chiplet cold reset with the strap low and the match held, tb_secure_tm "
            "reads 0 on every clk_smu_i sample from the release, where it read 1 before the "
            "reset; the sampling edge is not distinguished",
        ),
        (
            "CHK-LC-SECDIS-PERSIST-COLD-RESET-PROD-TM",
            "CHK-LC-SECDIS-PERSIST-COLD-RESET-PROD-TM",
            "from the cold-reset release lcc_feat_ctrl_o equals its reset value 64'h0 on every "
            "sample under the SEP reset and the security-disable net at the SMU and the SMC "
            "reads 1'b1 on every sample; after the reset lcc_feat_ctrl_o equals "
            "64'hFFFF_FFFF_FFFF_FFFF, the SMC fabric launches AR, AW and B and the DFT secure "
            "SIB captures 1; the lifecycle words after the reset are measured and logged only",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence from the image load to the fabric and DFT secure SIB leg after "
            "the reset, stamped PASS two clk_smu_i cycles after it",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait records its bound, the cycles it used and the last observed "
            "state, and none expires",
        ),
    ],
    "smu_lc_sigint_fail_closed_test": [
        (
            "CHK-LC-SIGINT-LEGAL-PAIR",
            "CHK-LC-SIGINT-LEGAL-PAIR",
            "with the legal TEST_DEV pair lc_sigint_err_o is 0, an SMC OTP write and "
            "readback of MAP SPARE[0] and a JTAG_PUBLIC_IDENTITY read return SUCCESS, the last "
            "with the word the SMC shadow image holds there, and a "
            "SEP OTP write of a non-zero pattern to SPARE0 reads back that pattern",
        ),
        (
            "CHK-LC-SIGINT-RAISED",
            "CHK-LC-SIGINT-RAISED",
            "in the pinned window (the n rail of LC_STATE bit 0, a drive of 1, hold 0, on every "
            "seed) and with the seed-drawn rail of the seed-drawn LC_STATE bit inverted at the "
            "SMC's LC_STATE input, lc_sigint_err_o is 1 when the inject takes, and in the drawn "
            "window still 1 at the end of the seed-drawn hold",
        ),
        (
            "CHK-LC-SIGINT-SMC-OTP-CLOSED",
            "CHK-LC-SIGINT-SMC-OTP-CLOSED",
            "in the pinned window (the n rail of LC_STATE bit 0, hold 0, on every seed) and under "
            "the drawn broken pair the SMC OTP read of SPARE[0] is refused with 0xBADCAB1E, the "
            "write is refused, and the JTAG_PUBLIC_IDENTITY read is refused with 0xBADCAB1E; the "
            "three refusals "
            "are the integrity error's under an n-rail flip, and the identity read's refusal is "
            "the integrity error's under a p-rail flip (PROD, RMA_SIP_0, a nibble outside the "
            "state table, PROD_END: restricted states that still admit that read)",
        ),
        (
            "CHK-LC-SIGINT-SEP-OTP-OPEN",
            "CHK-LC-SIGINT-SEP-OTP-OPEN",
            "in the pinned window (the n rail of LC_STATE bit 0, hold 0, on every seed) and under "
            "the drawn broken pair a SEP OTP read of SPARE0 returns SUCCESS with the pattern "
            "written in S1 while lc_sigint_err_o is still 1",
        ),
        (
            "CHK-LC-SIGINT-RELEASED",
            "CHK-LC-SIGINT-RELEASED",
            "with the legal pair restored after the pinned window (hold 0) and after the "
            "seed-drawn hold, lc_sigint_err_o is 0, SPARE[0] reads back the pattern written before "
            "the fault, JTAG_PUBLIC_IDENTITY returns SUCCESS with the word the SMC shadow image "
            "holds there, and SEP SPARE0 still reads the S1 "
            "pattern",
        ),
        (
            "CHK-LC-SIGINT-RAIL-WALK",
            "CHK-LC-SIGINT-RAIL-WALK",
            "on every seed each of the eight rails of the exported pair, LC_STATE bit 0 to 3, "
            "n then p, inverted in turn raises lc_sigint_err_o to 1 once lc_state_o carries the "
            "broken pair, and lc_sigint_err_o is 0 again once the inject is driven to 0",
        ),
    ],
    "smu_smc_fabric_test": [
        (
            "CHK-SEP-DMI-DMSTATUS",
            "CHK-SEP-DMI-DMSTATUS",
            "SEP TAP dmi read of dmstatus completes with status 0 and version 2 (spec 0.13)",
        ),
        (
            "CHK-SMC-FW-FABRIC-PASS",
            "CHK-SMC-FW-FABRIC-PASS",
            "the SMC ROM image posts READY, and after GO every hart's SEP SRAM and ext_out "
            "read-backs match and hart 0 posts TEST_PASS",
        ),
        (
            "CHK-SMC-FW-FABRIC-CROSSCHECK",
            "CHK-SMC-FW-FABRIC-CROSSCHECK",
            "all four hart words pass, the responder and SEP SRAM hold each hart's words, "
            "and ext_out carried writes and reads from every hart",
        ),
    ],
    "smu_axi_in_burst_outstanding_test": [
        (
            "CHK-AXIIN-SPM-SWEEP",
            "CHK-AXIIN-SPM-SWEEP",
            "every SPM size and address cell reads back, an INCR burst reads back its beats, "
            "and an INCR write after a WRAP write is OKAY",
        ),
        (
            "CHK-AXIIN-DEPTH",
            "CHK-AXIIN-DEPTH",
            "the inbound port accepts at least two address handshakes before it returns "
            "the first response, on the read train under the seed-drawn distinct ARIDs and on "
            "each write train under a pinned AWID, wherever the seed places the register "
            "bursts, and every read returns the VERSION_LO RDL reset value with OKAY",
        ),
        (
            "CHK-AXIIN-DEPTH-ORDER",
            "CHK-AXIIN-DEPTH-ORDER",
            "sixty-four inbound writes in flight under one AWID, the all-zero and then the "
            "all-ones ID, leave the last value written in SCRATCH_COLD each time",
        ),
        (
            "CHK-AXIIN-BURST",
            "CHK-AXIIN-BURST",
            "INCR and WRAP register burst reads and an INCR register burst write of the seed-drawn "
            "two or four beats, and INCR and WRAP reads of four distinct scratch words, complete: "
            "a read answers SLVERR on every beat, or OKAY on every beat with the register words; "
            "the write answers SLVERR and changes no word, or OKAY and its beats land; bursts of "
            "one direction, type and length, the two issues of each included, get the same outcome",
        ),
        (
            "CHK-AXIIN-BURST-FIXED",
            "CHK-AXIIN-BURST-FIXED",
            "an inbound FIXED burst write of the seed-drawn two or four beats at a register "
            "target completes: SLVERR with no word changed, or OKAY with its last beat in the "
            "word; it is issued twice and gets the same outcome",
        ),
    ],
    "smu_axi_concurrent_initiators_stall_test": [
        (
            "CHK-G4-CONC-EXTOUT",
            "CHK-G4-CONC-EXTOUT",
            "with the ext_out responder withholding READY and delaying B and R, every iDMA burst at "
            "ext_out is INCR and answered once per ID, the destination equals the source and DONE "
            "reports the launch id; a JTAG2AXI write and read of ext_out complete once with the "
            "word written; each ext_in request to neither aperture is answered once with DECERR "
            "and its ID, none reaches ext_out and no target port moves",
        ),
        (
            "CHK-G4-IWC-ID",
            "CHK-G4-IWC-ID",
            "interleaved ext_in reads and writes under distinct IDs to the SEP SRAM and the SMC "
            "scratchpad each get one response with the issued ID and the reference data, no "
            "response carries an ID ext_in did not issue, the iDMA copy from the SEP SRAM lands "
            "at ext_out unchanged, an iDMA read of the SEP SRAM under the ext_in train's ARID "
            "crosses the crossbar smc_out port while a train read is outstanding, the train reads "
            "return in issue order with the SEP SRAM word at each address, and at the smc_out port "
            "the B IDs equal the AW IDs and the RLAST IDs equal the AR IDs, all OKAY",
        ),
        (
            "CHK-G4-ROUTE-FWD",
            "CHK-G4-ROUTE-FWD",
            "each single-beat and 32-byte INCR read and write of the four forwarding cells "
            "(smc_out SEP, smc_out neither, ext_in SEP, ext_in SMC) moves only the target port "
            "its cell names and returns once with the issued ID and the data written; each smc_out "
            "request appears once at the crossbar smc_out port with its address and its B or RLAST "
            "carries its ID there, and each 32-byte iDMA copy is one INCR AxLEN 3 AR and AW at "
            "that port and one sep_in request",
        ),
        (
            "CHK-G4-ROUTE-DECERR",
            "CHK-G4-ROUTE-DECERR",
            "an ext_in read and write to neither aperture get one R with DECERR and RLAST=1 and "
            "one B with DECERR under the issued IDs, and no target port or ext_out sees an AW or "
            "AR; the smc_out SMC-aperture cell is not driven by this leaf and is not graded here",
        ),
        (
            "CHK-G4-APERTURE",
            "CHK-G4-APERTURE",
            "at the reset sizes base+0x00FF_FFFF of each aperture decodes inside and "
            "base+0x0100_0000 outside, routed per the routing table for smc_out and ext_in (no "
            "smc_out read inside the SMC aperture, not driven by this leaf); with the SEP base at "
            "0xFF_FFFF_FF80_0000 base+size is above 2^56 and 0xFF_FFFF_FFFF_FFFF decodes inside; "
            "with the SEP base at 0x1_0000_0000 the last word below base+0x0100_0000 decodes "
            "inside and base+0x0100_0000 outside; after 0x1000_1000 is offered to SEP_REGION_SIZE "
            "its port and readback stay 0x0100_0000 and the word at base+0x1000_0FF8 decodes "
            "outside; every aperture register reads back its reset value",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered fence SETUP < STALLED_EXT_OUT < INTERLEAVE < ROUTE_FWD < DECERR_CELLS < "
            "APERTURE_RESET_SIZES < APERTURE_PROGRAMMING with sim time and a non-zero count at "
            "least the plan per term",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every access, handshake, port and DONE wait is bounded in clk_smu_i edges or polls, "
            "fails on expiry with the last handshakes and the reset-net sample, none expired",
        ),
    ],
    "smu_axi_sep_lsu_initiator_stall_test": [
        (
            "CHK-G4B-CONC-EXTOUT",
            "CHK-G4B-CONC-EXTOUT",
            "with the ext_out responder withholding READY and delaying B and R, the LSU probe "
            "completes with every load returning the store word and the responder holding every "
            "stored byte, each system-bus write and read of ext_out completes with the word "
            "written, every sep_out AW gets one B and every AR one RLAST per ID, all OKAY, and "
            "each LSU and system-bus request at ext_out carries AxPROT 0b011 (the debug and LSU "
            "masters' 0b001 with NS set for address bit 55 clear); the iDMA copy lands unchanged "
            "with INCR bursts, the JTAG2AXI write and read complete once, the ext_in requests to "
            "neither aperture get DECERR, the LSU, iDMA and JTAG2AXI spans at ext_out overlap "
            "pairwise and all three at once, and every crossbar request reaches the target its "
            "cell names",
        ),
        (
            "CHK-G4B-INTERLEAVE",
            "CHK-G4B-INTERLEAVE",
            "per initiator port (sep_out, smc_out, ext_in) and the SEP-to-SMC port, one B per AW "
            "and AxLEN+1 R beats with RLAST on the last per AR, per ID in order, none lost or "
            "duplicated; the LSU probe runs toward ext_out and the SMC scratchpad complete with "
            "the stored bytes held, a system-bus read is outstanding on sep_out while the LSU "
            "issues, JTAG2AXI full and partial writes read back, same-ID ext_in reads toward the "
            "SEP SRAM and the scratchpad return the written bytes in issue order, both iDMA "
            "copies land unchanged, the error cells answer their stated codes, and every crossbar "
            "request reaches the target its cell names and no other",
        ),
        (
            "CHK-G4B-NO-EXOKAY",
            "CHK-G4B-NO-EXOKAY",
            "no B or R on any of the 13 checked links is EXOKAY or unresolved over S2 and S3",
        ),
        (
            "CHK-G4B-CONTENT-FLOOR",
            "CHK-G4B-CONTENT-FLOOR",
            "every checked link carries in S3 at least one partial-strobe W beat, one error B and "
            "one error R, and every link but sep_out, the SEP-to-SMC port and the DTP debug link "
            "(single-beat initiators) one multi-beat AW and one multi-beat AR",
        ),
        (
            "CHK-G4B-DATA-KNOWN",
            "CHK-G4B-DATA-KNOWN",
            "every checked link carries in S3 at least one strobed W beat and one OKAY R beat, no "
            "strobed WDATA lane is unresolved and no OKAY RDATA bit is unresolved",
        ),
        (
            "CHK-G4B-ROUTE-FWD",
            "CHK-G4B-ROUTE-FWD",
            "a system-bus write and read matching neither aperture each appear once at ext_out "
            "and at no other target port, return on sep_out with the issued ID and the read "
            "returns the word the responder holds",
        ),
        (
            "CHK-G4B-ROUTE-DECERR",
            "CHK-G4B-ROUTE-DECERR",
            "a system-bus write and read into the SEP aperture get one B DECERR and one R DECERR "
            "with RLAST 1 on sep_out under the issued IDs and reach no target port; each ext_in "
            "INCR burst of AxLEN 1, 15 and 255 into neither aperture gets AxLEN+1 R beats with "
            "RLAST on the last only, every W beat accepted and one B DECERR, and reaches no target "
            "port; the smc_out SMC-aperture cell is not driven by this leaf and is not graded here",
        ),
        (
            "CHK-G4B-APERTURE",
            "CHK-G4B-APERTURE",
            "with both apertures in the SEP's SMU window, and again with both bases moved, the "
            "sizes fixed at 16 MiB, base and base+size-1 decode inside and base-1 and base+size "
            "outside each aperture, routed per the table for sep_out, smc_out and ext_in; the "
            "sep_out reads inside the SMC aperture are observed only, and the smc_out reads inside "
            "it are not issued",
        ),
        (
            "CHK-G4B-ZERO",
            "CHK-G4B-ZERO",
            "a 0 written to SEP_REGION_SIZE, to REGION_SIZE and to both completes and leaves each "
            "size port and readback at 0x0100_0000; after each, a sep_out write and read into the "
            "SEP aperture get DECERR and an ext_in read into each aperture reaches sep_in or "
            "smc_in, and the SEP aperture reads back its reset after the restore",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered fence SETUP < STALLED_EXT_OUT < INTERLEAVE < ROUTE_FWD < DECERR_CELLS < "
            "APERTURE_EDGES < ZERO_SIZE with sim time, a count per term from the stimulus marks of "
            "its step, at least the plan, and the LSU probe runs and sep_out system-bus accesses "
            "equal to the step budget per term; the per-step compares carry the non-vacuity",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every access, DMI, system-bus, probe, handshake, port and DONE wait is bounded in "
            "clk_smu_i edges or polls, fails on expiry with the last handshakes and the reset-net "
            "sample, none expired",
        ),
    ],
    "smu_axi_sep_reset_in_flight_test": [
        (
            "CHK-G2B-NO-PHANTOM",
            "CHK-G2B-NO-PHANTOM",
            "from the IC_RESET override to the end, no B and no R on smu_in or dtp_dbg carries an "
            "ID for which that initiator has no request outstanding in the issue log, no response "
            "ID is unresolved, and the log is not empty",
        ),
        (
            "CHK-G2B-LIVENESS",
            "CHK-G2B-LIVENESS",
            "after the release and the S6 TAP test-logic reset, with no cold reset before, ext_in "
            "to the SEP SRAM and the SMC scratchpad, JTAG2AXI writes to the SEP SRAM and ext_out "
            "read back over ext_in and over the debug module's system bus through sep_out, and "
            "the stub store and load "
            "to ext_out each complete a fresh write and read: one response with the issued ID "
            "within the bound, OKAY, and the read returns what was written; the JTAG2AXI read "
            "after the hold is observed only",
        ),
        (
            "CHK-G2B-SEP2SMC",
            "CHK-G2B-SEP2SMC",
            "each of the six stub and system-bus accesses to the SMC aperture (the stub store and "
            "load, a system-bus read and a system-bus write before the hold, the stub store and "
            "load after the release) appears once on a SEP link and gets exactly one "
            "response with the issued ID within the bound; the link, the response code, AxUSER, "
            "AxPROT and the address are observed only",
        ),
        (
            "CHK-G2B-WINDOW",
            "CHK-G2B-WINDOW",
            "the bench expectation window opens at the one fall of sep_reset_n under the IC_RESET "
            "override and closes 8 clk_smu_i edges after the release, never opens outside the "
            "hold, is closed at the end with a window count of 1, sees no primary-reset fall, and "
            "the SEP rst_ni and the primary reset stay high through the hold; sep_reset_n is "
            "sampled low with no X, and every graded link is sampled with no X on its VALIDs",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered fence SETUP < SEP2SMC < LOAD < SEP_RESET < NONSEP_DURING_RESET < "
            "RELEASE_LIVENESS with sim time, a non-zero count at least the plan per term (for "
            "NONSEP_DURING_RESET the four observation windows closed, met or run out), and the "
            "JTAG2AXI, debug-module and system-bus, ext_in and IC_RESET accesses equal to the step "
            "budget",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every DMI, system-bus, abstract-command, JTAG2AXI, handshake, reset-net and window "
            "wait is bounded in clk_smu_i edges, polls or captures, fails on expiry with the last "
            "handshakes and the reset-net sample, none expired; the JTAG2AXI and ext_in "
            "observation windows are listed apart with their outcome, and one that runs out is "
            "measured, never an expiry",
        ),
    ],
    "smu_axi_smc_cool_reset_in_flight_test": [
        (
            "CHK-G2A-VALID-LOW",
            "CHK-G2A-VALID-LOW",
            "on every clk_smu_i edge with rst_primary_smc_clk_n_o low after the cool-reset pin, "
            "AWVALID, WVALID, ARVALID, BVALID and RVALID of all 13 checked links are 0, and "
            "every link has sampled reset edges",
        ),
        (
            "CHK-G2A-XKNOWN",
            "CHK-G2A-XKNOWN",
            "from release, the ten VALID and READY signals of every checked link are resolved on "
            "every sampled edge",
        ),
        (
            "CHK-G2A-NO-STALE-RESP",
            "CHK-G2A-NO-STALE-RESP",
            "after the cool-reset release no B or R (RLAST) on smu_in answers an ID that had a "
            "request outstanding at the reset with no AW or AR accepted for it after release, "
            "and no B or R on smu_in or dtp_dbg outnumbers the AW or AR accepted after release "
            "for its ID; the held B of the last leg is OBS-G2A-HELD-RESP, not this check",
        ),
        (
            "CHK-G2A-LIVENESS",
            "CHK-G2A-LIVENESS",
            "after the cool-reset release a fresh write and read on each route that answered "
            "OKAY before the reset (ext_in to the SMC window, JTAG2AXI to the SMC window and to "
            "ext_out) is OKAY with one response per request and reads back the word written; "
            "the SEP-aperture route is OBS-G2A-SEP-ROUTE-LIVENESS",
        ),
        (
            "CHK-G2A-FLR",
            "CHK-G2A-FLR",
            "the FLR cool reset drives rst_primary_smc_clk_n_o low with every VALID 0, no stale "
            "or phantom response after release, and every graded route answers as in liveness",
        ),
        (
            "CHK-G2A-DTP-LINK",
            "CHK-G2A-DTP-LINK",
            "dtp_dbg VALIDs are 0 on every sampled reset edge of both legs, a fresh JTAG2AXI "
            "write and read after each release get one response with the issued ID, and the "
            "bridge reads its reset state after each release (cool, FLR and the held leg)",
        ),
        (
            "CHK-G2A-JTAG2AXI",
            "CHK-G2A-JTAG2AXI",
            "JTAG2AXI SMC-window write and read return the word written; out-of-window requests "
            "appear at sep_in or ext_out per the routing table with AxUSER[3:0]=0x3 and "
            "AxUSER[11:4]=0 at smc_out, and each response returns with its ID",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered fence SETUP < JTAG2AXI < LOAD < COOL_RESET < RELEASE_WATCH < LIVENESS < "
            "FLR_LOAD < FLR_RESET < FLR_RELEASE_WATCH < FLR_LIVENESS < FLR_LEG with sim time and "
            "a non-zero count at least the plan per term; reset terms plan the edges sampled "
            "with the primary reset low, watch terms the edges sampled since release",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every access, handshake and reset-net wait is bounded in clk_smu_i, clk_ref_i edges, "
            "polls or ns, raises on expiry with the last handshake and reset-net sample, none "
            "expired",
        ),
    ],
    "smu_axi_ext_in_illegal_encoding_test": [
        (
            "CHK-G11-WRAP0",
            "CHK-G11-WRAP0",
            "a WRAP read and write with AxLEN 0 toward the SEP aperture, the SMC aperture and "
            "neither get at most one response sequence each and no response with another ID, "
            "and a fresh single-beat write and read to the S1 word after each are OKAY with the "
            "word written and no response with another ID",
        ),
        (
            "CHK-G11-RSVD",
            "CHK-G11-RSVD",
            "an AxBURST=2'b11 read and write toward the SEP aperture, the SMC aperture and "
            "neither get at most one response sequence each and no response with another ID, "
            "and a fresh single-beat write and read to the S1 word after each are OKAY with the "
            "word written and no response with another ID",
        ),
        (
            "CHK-G11-4K",
            "CHK-G11-4K",
            "a 4 KiB-crossing INCR read and write toward the SEP aperture, the SMC aperture and "
            "neither get at most one response sequence each and no response with another ID, "
            "and a fresh single-beat write and read to the S1 word after each are OKAY with the "
            "word written and no response with another ID",
        ),
        (
            "CHK-G11-SEPSRAM",
            "CHK-G11-SEPSRAM",
            "multi-beat FIXED and WRAP writes to the SEP SRAM answer SLVERR and leave the "
            "addressed bytes unchanged, their reads return AxLEN+1 SLVERR beats closed by RLAST, "
            "and INCR AxLEN 0, 1, 15, 255 and single-beat FIXED and INCR are OKAY with the data",
        ),
        (
            "CHK-G11-BEAT",
            "CHK-G11-BEAT",
            "on ext_in every legal read's RLAST is on beat ARLEN+1",
        ),
        (
            "CHK-G11-BURSTLEGAL",
            "CHK-G11-BURSTLEGAL",
            "every AW and AR at xbar_sep_in, xbar_smc_in and both converter outputs has a legal "
            "burst, size, FIXED or WRAP length and WRAP alignment and no INCR crosses 4 KiB, "
            "including while the illegal ext_in requests are presented",
        ),
        (
            "CHK-G11-WKNOWN",
            "CHK-G11-WKNOWN",
            "a write with X only in its unstrobed lanes carries known strobed lanes on every "
            "sampled link and changes only the strobed bytes",
        ),
        (
            "CHK-G11-RULES-LIVE",
            "CHK-G11-RULES-LIVE",
            "the run is four-state VCS with OCAH_INC_ASSERT and SIMULATION live on the seven "
            "checker instances, so all nine rule families of the checker header compile live",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered fence SETUP < LEGAL_INCR < NARROW_STROBES < FIXED_WRAP < WRAP0 < RSVD < "
            "CROSS_4K < FRESH_ACCESS < DECODE_RULES with sim time and a count at or above the "
            "plan per term",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every handshake, response and observation wait is bounded in clk_smu_i edges, "
            "raises on expiry with the last handshake and reset-net sample, none expired",
        ),
    ],
    "smu_axi_in_random_id_stress_test": [
        (
            "CHK-RANDID-ECHO",
            "CHK-RANDID-ECHO",
            "every response on ext_in carries the ID of an outstanding request, the per-ID counts "
            "of AW, B, AR and R equal the requests issued, and at least three IDs and two AxSIZE "
            "values are exercised over the whole ID width",
        ),
        (
            "CHK-RANDID-ORDER",
            "CHK-RANDID-ORDER",
            "within each ID the read responses return the data of the oldest outstanding request, "
            "with at least three IDs in flight at once and at least three same-ID read pairs of "
            "distinct data in flight together",
        ),
        (
            "CHK-RANDID-DATA",
            "CHK-RANDID-DATA",
            "the read-back per ID equals the bytes that ID wrote under its byte strobes over a "
            "pre-write fill, at least one W beat on the pins carries a partial strobe, every "
            "response OKAY, no unmatched response and no out-of-order read beat during the "
            "read-back",
        ),
        (
            "CHK-RANDID-CONCURRENT",
            "CHK-RANDID-CONCURRENT",
            "eight JTAG2AXI writes complete with SUCCESS while the stream runs, smu_axi_out "
            "carries each address once with an OKAY response and the responder holds each word; "
            "every ext_in request is answered once with none outstanding",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered fence S1<S2<S3<S4<S5<S6<PASS with strictly increasing stamps and a stream of "
            "at least 64 transactions; the seed is logged",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every JTAG2AXI, external-response, launch, egress-join and responder wait finishes "
            "inside its bound with a recorded last state and none expires",
        ),
    ],
    "smu_axi_filter_in_instance_matrix_test": [
        (
            "CHK-FILTER-IN-J2A-READY",
            "CHK-FILTER-IN-J2A-READY",
            "JTAG2AXI bring-up IDCODE reads 0x1",
        ),
        (
            "CHK-FILTER-IN-INSTANCES-S1",
            "CHK-FILTER-IN-INSTANCES-S1",
            "inbound filter instances 0,1,7,14,15 programmed and read back at their indexed bases, "
            "and all five read again with their own values after the last one is written",
        ),
    ],
    "smu_axi_filter_out_instance_matrix_test": [
        (
            "CHK-FILTER-OUT-J2A-READY",
            "CHK-FILTER-OUT-J2A-READY",
            "JTAG2AXI bring-up IDCODE reads 0x1",
        ),
        (
            "CHK-FILTER-OUT-INSTANCES-S1",
            "CHK-FILTER-OUT-INSTANCES-S1",
            "outbound filter instances 0,1,8,15 programmed and read back at their indexed bases",
        ),
    ],
    "smu_axi_id_width_conversion_test": [
        (
            "CHK-AXI-ID-WIDTH",
            "AXI_ID_WIDTH_OK",
            "an 8-bit-ID ext_in read reaches an SMC register through the SEP=1 crossbar and "
            "returns OKAY with RID == ARID and the RDL reset value",
        ),
    ],
    "smu_axi_prot_encoding_decode_test": [
        ("CHK-SMU-PROT-J2A-READY", "CHK-SMU-PROT-J2A-READY", "JTAG2AXI bring-up IDCODE reads 0x1"),
        (
            "CHK-SMU-PROT-S9-MATRIX",
            "CHK-SMU-PROT-S9-MATRIX",
            "eight-way AxPROT matrix on VERSION_LO",
        ),
    ],
    "smu_base_config_corners_test": [
        (
            "CHK-BASECFG-LOCAL-RO",
            "CHK-BASECFG-LOCAL-RO",
            "LOCAL_BASE reads 0xC000_0000 at reset and after the all-ones write and after the "
            "0x1234_5000 write, never a written value; the write responses are measured and "
            "logged only",
        ),
        (
            "CHK-BASECFG-LOCAL-VIEW",
            "CHK-BASECFG-LOCAL-VIEW",
            "VERSION_LO at the local alias returns SUCCESS and the CHIP_CONFIG reset value after "
            "the LOCAL_BASE writes",
        ),
        (
            "CHK-BASECFG-PORTS-LOCAL",
            "CHK-BASECFG-PORTS-LOCAL",
            "smc_global_base_o equals 0x4000_0000 and smc_region_size_o equals 0x100_0000 at "
            "reset and after the LOCAL_BASE writes",
        ),
        (
            "CHK-BASECFG-GLOBAL-MOVE",
            "CHK-BASECFG-GLOBAL-MOVE",
            "smc_global_base_o follows a GLOBAL_BASE move within 64 clk; VERSION_LO answers OKAY "
            "with the reset value at the new base and at the old base before the move, and the "
            "old base answers DECERR after it",
        ),
        (
            "CHK-BASECFG-LOCAL-ISOLATED",
            "CHK-BASECFG-LOCAL-ISOLATED",
            "LOCAL_BASE still reads 0xC000_0000 while GLOBAL_BASE reads the moved base",
        ),
        (
            "CHK-BASECFG-GLOBAL-TOP",
            "CHK-BASECFG-GLOBAL-TOP",
            "GLOBAL_BASE 2^56 minus 0x100_0000 reaches smc_global_base_o as 0x00FF_FFFF_FF00_0000 "
            "and reads back, VERSION_LO at the new base answers OKAY with the reset value; the "
            "low-address probe is measured and logged only",
        ),
        (
            "CHK-BASECFG-GLOBAL-BEYOND-OBS",
            "CHK-BASECFG-GLOBAL-BEYOND-OBS",
            "with GLOBAL_BASE written 2^56 minus 0x80_0000 and REGION_SIZE untouched, "
            "smc_global_base_o equals the written base and smc_region_size_o is unchanged; the "
            "external response and its data are measured and logged only",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence S1<S2<S3<S4<S5<PASS with strictly increasing stamps, the pass "
            "point two clk_smu_i cycles after the last step, and at least one access or port "
            "sample in each of S1..S5",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every JTAG2AXI, external-response and port wait finishes inside its bound with a "
            "recorded last state and none expires",
        ),
    ],
    "smu_boot_stall_jtag_cold_reset_matrix_test": [
        ("CHK-STALL-STICKY", "STALL_COLD_STICKY", "stall survives cold"),
        ("CHK-STALL-TRST", "STALL_TRST_CLEAR", "TRST clears stall"),
        ("CHK-STALL-REASSERT", "STALL_REASSERT_STICKY", "re-assert sticky"),
        (
            "CHK-STALL-TAP-RESET",
            "STALL_TLR_KEPT",
            "with the pad and DEBUG_CONTROL both requesting a stall, Test-Logic-Reset with TRST "
            "deasserted clears both bits and the gate reads 0 on every clk_smu edge since the "
            "cold reset, at least 64 of them after the clear",
        ),
        ("CHK-STALL-TAP-RESET", "STALL_TRST_KEPT", "the same for TRST with TMS low"),
        (
            "CHK-FIRST-FETCH-AFTER-RELEASE",
            "CHK-FIRST-FETCH-AFTER-RELEASE",
            "per release leg the first ROM macro request with en=1 and wmode=0 arrives within the "
            "declared 524288 clk_smu liveness bound after the release edge at word address 0x0000 "
            "(byte 0xC0040000, inside 0xC0040000..0xC005FFFF); the measured latency is logged and "
            "not graded",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "the legs ran in the order bring-up, cold+stall hold, TRST-clear release, sticky "
            "re-assert, pad-only hold, both-sources hold, override-low release, then per TAP-reset "
            "leg (Test-Logic-Reset, TRST) the hold, the kept stall and the pad release, with a "
            "first-fetch line per release",
        ),
    ],
    "smu_boot_stall_vs_ic_reset_priority_test": [
        ("CHK-STALL-VS-IC", "STALL_VS_IC_RESET", "IC_RESET does not clear stall"),
        (
            "CHK-IC-RESET-TRST-CLEAR",
            "IC_RESET_TRST_CLEAR",
            "the warm and cold IC_RESET overrides, armed with reset_control 1 and reset_hold 0 "
            "(the arming word read back from the TDR) and read 1 after the Test-Logic-Reset "
            "walk, read 0 after the TRST",
        ),
        (
            "CHK-IC-RESET-TLR-HOLD",
            "IC_RESET_TLR_HOLD",
            "the warm and cold IC_RESET overrides, armed with reset_hold 0, still read 1 after "
            "fifteen TCK cycles with TMS high and TRST deasserted (Test-Logic-Reset without "
            "TRST)",
        ),
    ],
    "smu_clock_stop_coordination_test": [
        (
            "CHK-DTP-BOOT-STALL-S1",
            "CHK-DTP-BOOT-STALL-S1",
            "Override enabled with stall asserted holds SMC boot",
        ),
        (
            "CHK-DTP-BOOT-STALL-S2",
            "CHK-DTP-BOOT-STALL-S2",
            "Clearing stall/override allows SMC boot progression",
        ),
        (
            "CHK-DTP-IC-RESET-S1",
            "CHK-DTP-IC-RESET-S1",
            "SMC IC_RESET override forces selected SMC reset slice",
        ),
        (
            "CHK-DTP-IC-RESET-S3",
            "CHK-DTP-IC-RESET-S3",
            "TRST/POR or clearing override removes override effect",
        ),
        (
            "CHK-DTP-CLKSTOP-AGG-S1",
            "CHK-DTP-CLKSTOP-AGG-S1",
            "Only jtag_clock_stop asserts stop_clks_o",
        ),
        (
            "CHK-DTP-CLKSTOP-AGG-S2",
            "CHK-DTP-CLKSTOP-AGG-S2",
            "Only CLA clk_stop_req asserts stop_clks_o and CLA-only status",
        ),
        (
            "CHK-DTP-CLKSTOP-AGG-S3",
            "CHK-DTP-CLKSTOP-AGG-S3",
            "DTP[0] unchanged by the TB clock-stop pins while DTP[8:1] follows them",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered simulation-time fence S1<S2<S3<S4<S5<S6<S7<S8<S9<PASS",
        ),
    ],
    "smu_dft_dtp_boot_stall_test": [
        ("CHK-STALL-STICKY", "STALL_COLD_STICKY", "stall survives cold"),
        ("CHK-STALL-REASSERT", "STALL_REASSERT_STICKY", "re-assert does not re-gate"),
    ],
    "smu_dft_gpio_boot_stall_test": [
        ("CHK-STALL-STICKY", "STALL_COLD_STICKY", "GPIO stall sticky across cold"),
        ("CHK-STALL-REASSERT", "STALL_REASSERT_STICKY", "re-assert does not re-gate"),
    ],
    "smu_dtp_bsr_extest_loopback_test": [
        (
            "CHK-BSR-EXTEST",
            "BSR_EXTEST_TDO_MATCH",
            "TB BSR scan loopback TDO (declared stub; pad BSR out of scope)",
        ),
        (
            "CHK-BSR-EXTEST-SCAN-NET",
            "BSR_EXTEST_SCAN_NET",
            "BSR select high on at least one TCK per shifted bit of each EXTEST DR scan",
        ),
    ],
    "smu_dtp_debug_control_fields_test": [
        (
            "CHK-DBGCTL-RESET-VALUES",
            "CHK-DBGCTL-RESET-VALUES",
            "DEBUG_CONTROL bits 3:0 and bit 4 read 0 after reset with every request idle",
        ),
        (
            "CHK-DBGCTL-RW-BITS",
            "CHK-DBGCTL-RW-BITS",
            "bits 0..3 each read back the written 1 and the written 0 with the other bits 0",
        ),
        (
            "CHK-DBGCTL-BIT4-READONLY",
            "CHK-DBGCTL-BIT4-READONLY",
            "bit 4 reads 0 on the read that follows a scan shifting 1 into it with no request, "
            "and 1 with a lane request while 0 is shifted in",
        ),
        (
            "CHK-JTAG-STOP-LATENCY",
            "CHK-JTAG-STOP-LATENCY",
            "dtp_stop_clks_o rises and falls within 64 clk_smu of the jtag_clock_stop TDR update",
        ),
        (
            "CHK-DBGCTL-RESET-CLEARS",
            "CHK-DBGCTL-RESET-CLEARS",
            "jtag_clock_stop and dtp_stop_clks_o read 0 after each of TRST, Test-Logic-Reset via "
            "TMS and power-on reset; cla_clock_stop_en is logged",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded stop-output, Update-DR and reset waits with last state",
        ),
        ("CHK-NONVAC", "CHK-NONVAC", "ordered fence S1<S2<S3<S4<S5<S6<S7<PASS"),
    ],
    "smu_dtp_scan_chain_boundary_test": [
        (
            "CHK-SMU-IJTAG-GATE",
            "CHK-SMU-IJTAG-GATE",
            "under SELECT_IJTAG with all three SIBs open every host select is high on at least as "
            "many TCKs as the scan shifts and the scan returns the open-chain word; from the "
            "Update-IR that loads IDCODE, none of the three selects asserts over an IDCODE DR "
            "scan and the IR scan of a second IDCODE load, counted on jtag_tck, and the "
            "open-chain word returns again afterwards",
        ),
        (
            "CHK-SMU-IJTAG-CHAIN",
            "CHK-SMU-IJTAG-CHAIN",
            "open pass: with all three SIBs held open the DR is six cells "
            "(three SIB bits and the three bench loop cells), each payload "
            "returns six bits late after the captured 0b101010, and the "
            "dfd, dft and dft_secure host scan-out pins each carry the "
            "modelled SIB stream on every Shift-DR TCK, count-gated; closed "
            "pass, the control: with every SIB shut the DR is three cells "
            "and each payload returns three bits late after 0b000; five "
            "directed and three seeded-random nonzero payloads per pass",
        ),
        (
            "CHK-SMU-IJTAG-SIB",
            "CHK-SMU-IJTAG-SIB",
            "Update-DR latches the SIB enables and the next scan returns "
            "them, each open SIB followed by its bench cell, for each SIB "
            "alone, all three, and none; the matching host select asserts "
            "only while that SIB is open",
        ),
        (
            "CHK-SMU-STAP-IO-SELECT",
            "CHK-SMU-STAP-IO-SELECT",
            "an unselected I/O STAP drives no TDO enable and its host TMS holds the TMS-Hold "
            "reset value 1 on every TCK of an IDCODE scan; selected over TAP_3DCR, a network "
            "IDCODE scan of 37 cells (the PTAP register, the I/O STAP's TDO and TDI lockup pair "
            "over the bare bench return, one TCK, and four SIBs) and an 8-bit tail returns four "
            "SIB bits of 0, the masked lockup bit, the IDCODE and the tail 37 bits late, "
            "tb_stap_io_tdo carries the IDCODE LSB first then the tail and the zero fill behind "
            "it on all 45 Shift-DR TCKs, the enable is high on every Shift-IR and Shift-DR TCK "
            "and low on every other TCK, read against the PTAP state, and covers exactly the 6 + "
            "45 shift TCKs, host TMS follows the pad TMS on every clk_ref_i sample of the window, "
            "and the extra STAP drives no TDO enable",
        ),
        (
            "CHK-SMU-STAP-EXTRA-SELECT",
            "CHK-SMU-STAP-EXTRA-SELECT",
            "an unselected extra STAP drives no TDO enable and its host TMS holds the TMS-Hold "
            "reset value 1 on every TCK of an IDCODE scan; selected over TAP_3DCR without "
            "Config-Hold, a network IDCODE scan of 36 cells (the PTAP register, three SIBs ahead, "
            "the bare bench return and its own SIB) and an 8-bit tail returns four SIB bits of 0, "
            "the IDCODE and the tail 36 bits late, tb_stap_extra0_tdo carries three SIB captures, "
            "the IDCODE LSB first, the tail and the zero fill behind it on all 44 Shift-DR TCKs, "
            "the enable is high on every Shift-IR and Shift-DR TCK and low on every other TCK, "
            "read against the PTAP state, and covers exactly the 6 + 44 shift TCKs, host TMS "
            "follows the pad TMS on every clk_ref_i sample of the window, and the I/O STAP "
            "drives no TDO enable",
        ),
    ],
    "smu_dtp_bsr_ijtag_scan_test": [
        (
            "CHK-DTP-BSR-IJTAG-JTAG-READY",
            "CHK-DTP-BSR-IJTAG-JTAG-READY",
            "PTAP IDCODE reads the default DTP IDCODE after the TAP reset",
        ),
        (
            "CHK-DTP-BSR-IDLE-SELECT",
            "CHK-DTP-BSR-IDLE-SELECT",
            "tb_bsr_select reads 0 in idle Run-Test/Idle",
        ),
        (
            "CHK-DTP-BSR-UNSEL-IDCODE",
            "CHK-DTP-BSR-UNSEL-IDCODE",
            "an IDCODE scan with the BSR unselected gives it no TCK",
        ),
        ("CHK-DTP-BSR-EXTEST-SELECT", "CHK-DTP-BSR-EXTEST-SELECT", "EXTEST selects BSR TCK"),
        (
            "CHK-DTP-BSR-SAMPLE-PRELOAD-SELECT",
            "CHK-DTP-BSR-SAMPLE-PRELOAD-SELECT",
            "SAMPLE/PRELOAD selects the BSR for the expected TCK count",
        ),
    ],
    "smu_dtp_io_stap_smoke_test": [
        (
            "CHK-DTP-IO-STAP-JTAG-READY",
            "CHK-DTP-IO-STAP-JTAG-READY",
            "PTAP IDCODE reads the default DTP IDCODE after the TAP reset",
        ),
        (
            "CHK-DTP-IO-STAP-IDLE",
            "CHK-DTP-IO-STAP-IDLE",
            "IO STAP host TCK edges while idle stay at or under the idle bound",
        ),
        ("CHK-DTP-IO-STAP-SCAN", "CHK-DTP-IO-STAP-SCAN", "IO STAP host TCK observe"),
        (
            "CHK-DTP-IO-STAP-SCAN-PAYLOAD",
            "CHK-DTP-IO-STAP-SCAN-PAYLOAD",
            "BYPASS IR plus non-zero DR payload shows at least MIN_TCK_EDGES IO STAP TCK edges, "
            "more than idle",
        ),
    ],
    "smu_dtp_jtag2axi_back_to_back_error_ok_test": [
        (
            "CHK-B2B-JTAG-READY",
            "CHK-B2B-JTAG-READY",
            "PTAP IDCODE reads the default DTP IDCODE after the TAP reset",
        ),
        (
            "CHK-B2B-GATE-OPEN",
            "CHK-B2B-GATE-OPEN",
            "the SMC J2A gate reads 0 and SMC_DTMCS reads the expected DTMCS value",
        ),
        ("CHK-B2B-ALLOW", "CHK-B2B-ALLOW", "VERSION_LO reads its reset value over JTAG2AXI"),
        (
            "CHK-J2A-B2B",
            "J2A_B2B_OK",
            "the unmapped read returns DECERR with 0xBADCAB1E, then VERSION_LO reads SUCCESS",
        ),
        (
            "CHK-B2B-WR-BUSERR",
            "CHK-B2B-WR-BUSERR",
            "the unmapped write returns a bus error and VERSION_LO still reads its reset value",
        ),
        (
            "CHK-B2B-STICKY",
            "CHK-B2B-STICKY",
            "sbcs sberror still reports the bus error after the unmapped read completes",
        ),
    ],
    "smu_dtp_jtag2axi_smc_rw_matrix_test": [
        (
            "CHK-J2A-MATRIX-JTAG-READY",
            "CHK-J2A-MATRIX-JTAG-READY",
            "PTAP IDCODE reads the default DTP IDCODE after the TAP reset",
        ),
        (
            "CHK-J2A-MATRIX-GATE-OPEN",
            "CHK-J2A-MATRIX-GATE-OPEN",
            "the SMC J2A gate reads 0 and SMC_DTMCS reads the expected DTMCS value",
        ),
        (
            "CHK-J2A-WSTRB-WIDTH",
            "CHK-J2A-WSTRB-WIDTH",
            "1/2/4/8-byte writes on SPM read back the written bytes only",
        ),
        (
            "CHK-J2A-RW-MATRIX",
            "J2A_RW_MATRIX_OK",
            "byte writes on the even and odd lanes merge as WSTRB 0x55/0xAA would",
        ),
        (
            "CHK-J2A-MATRIX-CSR-READ",
            "CHK-J2A-MATRIX-CSR-READ",
            "a 4-byte VERSION_LO read after the matrix returns its reset value",
        ),
    ],
    "smu_dtp_jtag_smc_cpu_register_test": [
        (
            "CHK-CPU-REG-JTAG-READY",
            "CHK-CPU-REG-JTAG-READY",
            "PTAP IDCODE reads the default DTP IDCODE after the TAP reset",
        ),
        (
            "CHK-CPU-REG-GATE-OPEN",
            "CHK-CPU-REG-GATE-OPEN",
            "the SMC J2A gate reads 0 and SMC_DTMCS reads the expected DTMCS value",
        ),
        (
            "CHK-JTAG2AXI-RW",
            "JTAG2AXI_RW_OK",
            "per pattern, SCRATCH_15 reads the pattern and SCRATCH_14 its complement, each "
            "with one R handshake and RRESP OKAY at the bridge's port into the SMC",
        ),
        ("CHK-CPU-REG-STALL", "CPU_REG_STALL", "DEBUG_CONTROL boot_stall hold"),
    ],
    "smu_dtp_jtag_smoke_test": [
        (
            "CHK-DTP-JTAG-PTAP-S1",
            "CHK-DTP-JTAG-PTAP-S1",
            "IDCODE instruction returns configured IDCODE fields",
        ),
        ("CHK-DTP-JTAG-PTAP-S2", "CHK-DTP-JTAG-PTAP-S2", "BYPASS single-bit TDI/TDO latency"),
        (
            "CHK-DTP-JTAG-PTAP-S3",
            "CHK-DTP-JTAG-PTAP-S3",
            "TRST and POR return TAP to Test-Logic-Reset",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK-TIMEOUT-PATHS", "bounded JTAG waits with last TAP state"),
        ("CHK-NONVAC", "CHK-NONVAC", "ordered fence S1<S2<S3<S4<S5<PASS"),
    ],
    "smu_dtp_otp_smc_complete_rw_test": [
        (
            "CHK-OTP-COMPLETE-JTAG-READY",
            "CHK-OTP-COMPLETE-JTAG-READY",
            "PTAP IDCODE reads the default DTP IDCODE after the TAP reset",
        ),
        (
            "CHK-OTP-COMPLETE-GATE-OPEN",
            "CHK-OTP-COMPLETE-GATE-OPEN",
            "the OTP J2A gate reads 0 with LC state NO_LCC and no sigint",
        ),
        ("CHK-OTP-MAP-RW", "OTP_MAP_RW_OK", "OTP+fabric+shadow match on RESERVED"),
        (
            "CHK-OTP-MAP-ISOLATE",
            "CHK-OTP-MAP-ISOLATE",
            "RESERVED[0] rewrite reads back and RESERVED[1..] keep their patterns",
        ),
    ],
    "smu_dtp_otp_smc_map_rw_test": [
        (
            "CHK-OTP-SMC-MAP-JTAG-READY",
            "CHK-OTP-SMC-MAP-JTAG-READY",
            "PTAP IDCODE reads the default DTP IDCODE after the TAP reset",
        ),
        ("CHK-OTP-SMC-MAP-GATE-OPEN", "CHK-OTP-SMC-MAP-GATE-OPEN", "the OTP J2A gate reads 0"),
        (
            "CHK-OTP-SMC-MAP-DTMCS",
            "CHK-OTP-SMC-MAP-DTMCS",
            "SMC_OTP_DTMCS reads the expected DTMCS value",
        ),
        (
            "CHK-OTP-SMC-MAP-RW",
            "CHK-OTP-SMC-MAP-RW",
            "SPARE[0] reads PATTERN_A and SPARE[1] its complement after both are written",
        ),
        (
            "CHK-OTP-SMC-MAP-ALLOW-PATH",
            "CHK-OTP-SMC-MAP-ALLOW-PATH",
            "SPARE[0] reads PATTERN_C and SPARE[1] its complement after both are rewritten",
        ),
    ],
    "smu_dtp_smc_stap_smoke_test": [
        (
            "CHK-DTP-SMC-STAP-TRST-POLARITY",
            "CHK-DTP-SMC-STAP-TRST-POLARITY",
            "on every clk_ref_i sample of the run the SMC's smc_cpu_jtag_reset_i reads the "
            "complement of tb_stap_smc_trst_n, with at least TRST_CYCLES samples on each side "
            "of the S1 and S3 TRST asserts",
        ),
        (
            "CHK-DTP-SMC-STAP-JTAG-READY",
            "CHK-DTP-SMC-STAP-JTAG-READY",
            "PTAP IDCODE reads the default DTP IDCODE after the TAP reset",
        ),
        (
            "CHK-DTP-SMC-STAP-TRST",
            "CHK-DTP-SMC-STAP-TRST",
            "PTAP TRST is seen asserted then released on tb_stap_smc_trst_n",
        ),
        (
            "CHK-DTP-SMC-STAP-UNSEL",
            "CHK-DTP-SMC-STAP-UNSEL",
            "an IDCODE scan with the SMC STAP unselected moves its TMS not at all",
        ),
        (
            "CHK-DTP-SMC-STAP-UNSEL-OEN",
            "CHK-DTP-SMC-STAP-UNSEL-OEN",
            "an IDCODE scan with the SMC STAP unselected drives tdo_oen on no TCK",
        ),
        (
            "CHK-DTP-SMC-STAP-IDCODE",
            "CHK-DTP-SMC-STAP-IDCODE",
            "selected SMC STAP sees the same TMS edge count as the PTAP during IDCODE",
        ),
        (
            "CHK-DTP-SMC-STAP-IDCODE-OEN",
            "CHK-DTP-SMC-STAP-IDCODE-OEN",
            "the selected IDCODE scan drives tdo_oen for the expected shift TCKs",
        ),
        (
            "CHK-DTP-SMC-STAP-IDCODE-TMS-MATCH",
            "CHK-DTP-SMC-STAP-IDCODE-TMS-MATCH",
            "the selected IDCODE scan shows no SMC STAP TMS mismatch against the PTAP",
        ),
        (
            "CHK-DTP-SMC-STAP-TRST-DESEL",
            "CHK-DTP-SMC-STAP-TRST-DESEL",
            "after TRST and before any re-select, an IDCODE scan leaves SMC STAP TMS and "
            "tdo_oen quiet",
        ),
        (
            "CHK-DTP-SMC-STAP-TRST-PTAP-3DCR",
            "CHK-DTP-SMC-STAP-TRST-PTAP-3DCR",
            "after TRST and before any re-select, a marker shifted through the TAP_3DCR DR "
            "returns two TCKs late: the DR is the 2-bit PTAP 3DCR alone, its select bit clear",
        ),
        (
            "CHK-DTP-SMC-STAP-IDCODE-BFM",
            "CHK-DTP-SMC-STAP-IDCODE-BFM",
            "the re-selected payload scan gives the SMC STAP the PTAP TMS edge count",
        ),
        (
            "CHK-DTP-SMC-STAP-PAYLOAD-OEN",
            "CHK-DTP-SMC-STAP-PAYLOAD-OEN",
            "the payload scan drives tdo_oen for the expected shift TCKs",
        ),
        (
            "CHK-DTP-SMC-STAP-PAYLOAD-TMS-MATCH",
            "CHK-DTP-SMC-STAP-PAYLOAD-TMS-MATCH",
            "the payload scan shows no SMC STAP TMS mismatch against the PTAP",
        ),
    ],
    "smu_dtp_sep_dm_dmi_test": [
        (
            "CHK-SEP-DMI-JTAG-READY",
            "CHK-SEP-DMI-JTAG-READY",
            "PTAP IDCODE reads the default DTP IDCODE after the TAP reset",
        ),
        (
            "CHK-SEP-DMI-STAP-SEL",
            "CHK-SEP-DMI-STAP-SEL",
            "selected SEP STAP host TMS edge count equals the PTAP TMS edge count",
        ),
        (
            "CHK-SEP-DMI-DMSTATUS",
            "CHK-SEP-DMI-DMSTATUS",
            "SEP TAP dmi read of dmstatus completes with status 0 and version 2 (spec 0.13)",
        ),
    ],
    "smu_axi_in_sep_aperture_test": [
        (
            "CHK-AXIIN-SEP-ROUND-TRIP",
            "CHK-AXIIN-SEP-ROUND-TRIP",
            "ext_in writes and reads SEP SRAM OKAY under every id, qualifier, AxPROT, AxSIZE "
            "and byte offset swept, and every read returns the bytes written",
        ),
        (
            "CHK-AXIIN-SEP-BURST",
            "CHK-AXIIN-SEP-BURST",
            "INCR bursts of AxLEN 0x00/0x55/0xAA/0xFF round-trip SEP SRAM, also under response "
            "backpressure",
        ),
        (
            "CHK-AXIIN-SEP-ERRORS",
            "CHK-AXIIN-SEP-ERRORS",
            "an entropy pool write is SLVERR and SEP-local 0x10A0_8000 is DECERR",
        ),
        (
            "CHK-AXIIN-SEP-ADDRESS-BITS",
            "CHK-AXIIN-SEP-ADDRESS-BITS",
            "every walked SEP aperture address arrives at the SEP inbound port on both "
            "channels and no other address does, offset 0 of every window is the SEP SRAM "
            "base, each SRAM offset returns its own byte, and addresses outside the 16 MiB "
            "window or with a base bit cleared are DECERR and do not arrive",
        ),
        (
            "CHK-AXIIN-SEP-EXTERNAL",
            "CHK-AXIIN-SEP-EXTERNAL",
            "per R beat tapped on ext_in and paired with its AR, every TRNG-window read beat "
            "is DECERR, every TRNG-window write response is DECERR, the 8-byte "
            "non-modifiable single beat is DECERR on its write response and its R beat, "
            "and a system-bus read and write of a closed window of the SEP external "
            "aperture return sberror",
        ),
        (
            "CHK-AXIIN-SEP-ID-TRAIN",
            "CHK-AXIIN-SEP-ID-TRAIN",
            "reads and writes under distinct IDs in flight together complete and read back",
        ),
        (
            "CHK-AXIIN-SEP-SMC-DMA",
            "CHK-AXIIN-SEP-SMC-DMA",
            "an ext_in read of the SMC returns VERSION_LO, an SMC iDMA copy from SEP SRAM to "
            "ext_out lands, a copy back into SEP SRAM reads back, and a SEP egress follows",
        ),
    ],
    "smu_efuse_command_test": [
        (
            "CHK-SEP-DMI-DMSTATUS",
            "CHK-SEP-DMI-DMSTATUS",
            "SEP TAP dmi read of dmstatus completes with status 0 and version 2 (spec 0.13)",
        ),
        (
            "CHK-EFUSE-CMD-READ",
            "CHK-EFUSE-CMD-READ",
            "a read at bit 0 and at every address bit of the spare middle of the array completes",
        ),
        (
            "CHK-EFUSE-CMD-PROGRAM",
            "CHK-EFUSE-CMD-PROGRAM",
            "programs of the middle fuse word complete and a read returns every programmed bit",
        ),
        (
            "CHK-EFUSE-CMD-OOB",
            "CHK-EFUSE-CMD-OOB",
            "an out-of-range read and program fail, set the sticky address errors, and clear",
        ),
        (
            "CHK-EFUSE-CMD-PROGRAM-FAIL",
            "CHK-EFUSE-CMD-PROGRAM-FAIL",
            "with the bank failing one program, a program with read-back reports error "
            "status 1 and the word reads 0",
        ),
        (
            "CHK-EFUSE-CMD-WORD",
            "CHK-EFUSE-CMD-WORD",
            "programming all 32 bits of a word reads back 0xFFFFFFFF and the next word reads 0",
        ),
    ],
    "smu_sep_lsu_fabric_test": [
        (
            "CHK-SEP-DMI-DMSTATUS",
            "CHK-SEP-DMI-DMSTATUS",
            "SEP TAP dmi read of dmstatus completes with status 0 and version 2 (spec 0.13)",
        ),
        (
            "CHK-SEP-LSU-HALT",
            "CHK-SEP-LSU-HALT",
            "a halt request halts the SEP hart",
        ),
        (
            "CHK-SEP-LSU-OUT",
            "CHK-SEP-LSU-OUT",
            "the probe completes through a stalling responder, which holds every byte, each load "
            "returns the store word, and every write and read address phase in the probe window "
            "carries AxCACHE 0b1111 (hw/sys/sep/doc/cpu.adoc)",
        ),
        (
            "CHK-SEP-LSU-OUT-SIDE-EFFECT",
            "CHK-SEP-LSU-OUT-SIDE-EFFECT",
            "with the side-effect bit the probe completes, each load returns the store word, and "
            "every write and read address phase in the probe window carries AxCACHE 0b0000 "
            "(hw/sys/sep/doc/cpu.adoc)",
        ),
        (
            "CHK-SEP-LSU-SMC",
            "CHK-SEP-LSU-SMC",
            "the probe completes against the SEP view of the SMC SPM",
        ),
        (
            "CHK-SEP-LSU-EXTERNAL",
            "CHK-SEP-LSU-EXTERNAL",
            "each external-aperture run halts at one of the two ebreaks and no load of any "
            "run returns the store word",
        ),
        (
            "CHK-SEP-LSU-SBA-MIX",
            "CHK-SEP-LSU-SBA-MIX",
            "system-bus accesses on each probe path complete before and after the probe runs",
        ),
    ],
    "smu_sep_mailbox_sba_readback_test": [
        (
            "CHK-COMP-SEP-WIRQT-READBACK",
            "COMP_SEP_WIRQT_READBACK",
            "WIRQT of all sixteen SEP mailbox ports reads 0, then reads back a value below the "
            "FIFO depth written over the debug system bus, with sberror 0",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded SBA and DMI waits with last state",
        ),
    ],
    "smu_sep_out_filter_rule_matrix_test": [
        (
            "CHK-SEPOUT-BLOCK-DEFAULT",
            "CHK-SEPOUT-BLOCK-DEFAULT",
            "with every outbound entry at reset the system-bus write and read answer with sberror "
            "non-zero, the responder AW and AR handshakes stay at zero and the byte is unchanged; "
            "after the admit pair at entries 30 and 31 the write lands with sberror 0 and one AW "
            "and the read returns the written word with one AR; the sberror code is measured and "
            "logged only",
        ),
        (
            "CHK-SEPOUT-DEBUG-OPEN-NOBYPASS",
            "CHK-SEPOUT-DEBUG-OPEN-NOBYPASS",
            "dmstatus reports debug specification version 2 with the DUT lcc_dbg_disable_o "
            "sampled at 0, and a system-bus write completes with sberror 0 after the admit pair, "
            "while the unmatched write and read had been refused with sberror non-zero, so "
            "SEP-scope debug being open does not bypass the outbound filter",
        ),
        (
            "CHK-SEPOUT-PERM-CHANNEL",
            "CHK-SEPOUT-PERM-CHANNEL",
            "with write_allowed 0 the write over the deny page is refused with no AW and the byte "
            "unchanged while the read is admitted with one AR; with read_allowed 0 and "
            "write_allowed 1 the write is admitted and lands while the read is refused with no "
            "AR; a write outside the page is admitted",
        ),
        (
            "CHK-SEPOUT-PROT1-PAIR",
            "CHK-SEPOUT-PROT1-PAIR",
            "of the two single-entry write probes the one under the allow_ns 1 entry is "
            "refused with no AW and the byte unchanged and the one under the allow_ns 0 entry "
            "lands with one AW (NS is the inverse of address bit 55, clear in the probe)",
        ),
        (
            "CHK-SEPOUT-GRANULE-END",
            "CHK-SEPOUT-GRANULE-END",
            "with START 0x1001 and END 0x1002 the registers read back widened to 0x1000 and "
            "0x1FFF and the writes at 0x1000 and 0x1FFF are refused and the writes at 0x0FFF and "
            "0x2000 are admitted; with END 0x2000 the write at 0x2000 is refused and the write at "
            "0x3000 is admitted",
        ),
        (
            "CHK-SEPOUT-INDEX-ALONE",
            "CHK-SEPOUT-INDEX-ALONE",
            "the unmatched write is refused with every entry at reset and again with every entry "
            "disabled, and each of entries 0, 15, 16 and 31 alone enabled admits a write with "
            "sberror 0, one AW and the word landed",
        ),
        (
            "CHK-SEPOUT-PRIORITY",
            "CHK-SEPOUT-PRIORITY",
            "entry 0 as a narrow deny over entry 31 as a broad permit refuses the narrow write "
            "and admits a write elsewhere; entry 15 as a narrow permit over entry 16 as a broad "
            "deny admits the narrow write while a write elsewhere in the broad range is refused",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence S1<S2<S3<S4<S5<S6<S7<PASS with strictly increasing clk_smu_i "
            "stamps, the pass point two clk_smu_i cycles after S7, a system-bus access in each of "
            "S2..S6 and the access count within the 67 access budget: block by default, admit, "
            "permission, polarity, granule, index and priority",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait (system-bus busy poll, responder observation, debug module "
            "retries, posture settle) has a finite bound, a last state and no expiry; the busy "
            "poll and observation use are measured, the retry and posture settle use is not "
            "measured",
        ),
    ],
    "smu_sep_output_remap_region_matrix_test": [
        (
            "CHK-SEPREMAP-AP-REGIONS",
            "CHK-SEPREMAP-AP-REGIONS",
            "for each of AP output remap regions 1 to 15 programmed with its own 512 KiB-aligned "
            "offset and valid, the doubleword written at the window base plus the region index "
            "times 512 KiB plus 0x40 lands at the offset plus 0x40 with sberror 0, one AW at that "
            "address and no AR, the window address stays at the sentinel, no other region's "
            "translated address holds the pattern, and the AW count equals the 30 writes",
        ),
        (
            "CHK-SEPREMAP-STEE-REGIONS",
            "CHK-SEPREMAP-STEE-REGIONS",
            "for each of STEE output remap regions 1 to 15 programmed with its own 512 "
            "KiB-aligned offset and valid, the doubleword written at the window base plus the "
            "region index times 512 KiB plus 0x40 lands at the offset plus 0x40 with sberror 0, "
            "one AW at that address and no AR, the window address stays at the sentinel, no other "
            "region's translated address holds the pattern, and the AW count equals the 30 writes",
        ),
        (
            "CHK-SEPREMAP-TABLE-INDEP",
            "CHK-SEPREMAP-TABLE-INDEP",
            "with AP region k and STEE region k programmed with different offsets, the AP write "
            "lands at the AP offset and leaves the STEE offset at the sentinel, and the STEE "
            "write lands at the STEE offset and leaves the AP offset holding the AP pattern, for "
            "k = 1 to 15",
        ),
        (
            "CHK-SEPREMAP-AP-INVALID",
            "CHK-SEPREMAP-AP-INVALID",
            "the write at AP region 0, never programmed, and at AP region 7 after valid is "
            "cleared with the offset kept land at their unchanged window addresses with sberror 0 "
            "and one AW each, against the translated valid leg of region 7 that landed at its "
            "offset; a sberror non-zero or a translated address fails the check",
        ),
        (
            "CHK-SEPREMAP-STEE-INVALID",
            "CHK-SEPREMAP-STEE-INVALID",
            "the write at STEE region 0, never programmed, and at STEE region 7 after valid is "
            "cleared with the offset kept land at their unchanged window addresses with sberror 0 "
            "and one AW each, against the translated valid leg of region 7 that landed at its "
            "offset; a sberror non-zero or a translated address fails the check",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered fence S1 to S4 and PASS, each stamp on a clk_smu_i rising edge and strictly "
            "increasing with PASS two cycles after S4; the admit pair is programmed before the "
            "first valid write, all 30 valid translated writes precede each of the four "
            "unchanged-address writes, every access step issues system-bus accesses and the count "
            "stays within 74",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded wait (DMI retry, posture settle, SBA busy poll, responder observation) "
            "reports a finite bound, its measured use or used: not measured, and its last state; "
            "none expired",
        ),
    ],
    "smu_sep_sba_fabric_sweep_test": [
        (
            "CHK-SEP-DMI-DMSTATUS",
            "CHK-SEP-DMI-DMSTATUS",
            "SEP TAP dmi read of dmstatus completes with status 0 and version 2 (spec 0.13)",
        ),
        (
            "CHK-SEP-SBA-OUT-SWEEP",
            "CHK-SEP-SBA-OUT-SWEEP",
            "every size, offset and free SMU-aperture address bit, each bit inverted from its "
            "value in the probe address and the bits walked in the seed-drawn order, is held by "
            "the responder and reads back",
        ),
        (
            "CHK-SEP-SBA-REMAP-HIGH",
            "CHK-SEP-SBA-REMAP-HIGH",
            "an alias region offset of each power of two from 2^32 to 2^55, walked in the "
            "seed-drawn order, reaches the responder there",
        ),
        (
            "CHK-SEP-SBA-REMAP-CACHEABLE",
            "CHK-SEP-SBA-REMAP-CACHEABLE",
            "with cacheable at 0x0, 0xF, 0x3, 0x5, 0xA and 0xC the remapped write and read "
            "each cross smu_axi_out at least once with AWCACHE and ARCACHE equal to the field "
            "value (compared behind the SMU crossbar, a bench-port premise)",
        ),
        (
            "CHK-SEP-SBA-REMAP-SMC",
            "CHK-SEP-SBA-REMAP-SMC",
            "a wrapping offset moves a page into the SMC SPM view; the word reads back both ways "
            "with no AW or AR handshake on smu_axi_out",
        ),
        (
            "CHK-SEP-SBA-OUTPUT-REMAP",
            "CHK-SEP-SBA-OUTPUT-REMAP",
            "AP and STEE output-remap region 0 accesses reach the responder at the programmed target",
        ),
        (
            "CHK-SEP-SBA-OUT-ERROR",
            "CHK-SEP-SBA-OUT-ERROR",
            "responder SLVERR and DECERR on a read and a write each return a non-zero sberror "
            "(code logged), and the next write and read complete with sberror 0",
        ),
        (
            "CHK-SEP-SBA-SMC-WINDOW",
            "CHK-SEP-SBA-SMC-WINDOW",
            "every size, offset and SPM address bit, the bits walked in the seed-drawn order, "
            "reads back through the SEP view of the SMC window with no AW or AR handshake on "
            "smu_axi_out",
        ),
        (
            "CHK-SEP-SBA-EXTERNAL-DECERR",
            "CHK-SEP-SBA-EXTERNAL-DECERR",
            "every external-aperture and TRNG-window access, the address bits walked in the "
            "seed-drawn order, returns a non-zero sberror (code logged), after a read of the "
            "eFuse SHIM control word with sberror 0",
        ),
        (
            "CHK-SEP-SBA-SMC-MOVED",
            "CHK-SEP-SBA-SMC-MOVED",
            "with GLOBAL_BASE at the aligned 0xAA.. and 0x55.. patterns the port and the readback "
            "hold the base, VERSION_LO and an SPM doubleword read through the alias region at the "
            "moved window, an offset between the unit apertures returns a non-zero sberror, the "
            "restored base serves VERSION_LO, and smu_axi_out sees no AW or AR handshake",
        ),
    ],
    "smu_sep_external_irq_pins_test": [
        (
            "CHK-SEP-EXTIRQ-RISE",
            "CHK-SEP-EXTIRQ-RISE",
            "for every lane the pending bit of source 44+i reads 0 before the pin is driven and 1 "
            "within the bounded wait; the pin-to-pending cycles are measured and logged only",
        ),
        (
            "CHK-SEP-EXTIRQ-ONEHOT",
            "CHK-SEP-EXTIRQ-ONEHOT",
            "with only lane i high the external-band pending bitmap is the one-hot value at "
            "source 44+i",
        ),
        (
            "CHK-SEP-EXTIRQ-CORE-PORT",
            "CHK-SEP-EXTIRQ-CORE-PORT",
            "the core external-request port bit of source 44+i equals the pending bit, both 1, "
            "and the port's external band is the same one-hot value",
        ),
        (
            "CHK-SEP-EXTIRQ-FALL",
            "CHK-SEP-EXTIRQ-FALL",
            "after lane i returns low its pending bit reads 0 within the bounded wait with no "
            "gateway or clear register written; the fall cycles are measured and logged only",
        ),
        (
            "CHK-SEP-EXTIRQ-ZERO",
            "CHK-SEP-EXTIRQ-ZERO",
            "after lane i showed 1 and every lane is low the external-band pending bitmap is "
            "all-zero",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered simulation-time fence S1<S2<S3<S4<S5<S6<S7<S8; "
            "the PASS stamp is two clk_smu_i cycles after S7",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "bounded pending-rise and pending-fall waits, 212 sites each, none expired, with "
            "the last state recorded",
        ),
    ],
    "smu_sep_reset_inflight_test": [
        (
            "CHK-SEPRST-OTBN-ISOLATE",
            "CHK-SEPRST-OTBN-ISOLATE",
            "SW_RESET_N bit 1 (SEP-local 0x10900000): every read accepted before the system-bus 0 "
            "write completes; SW_RESET_N reads back the 0 write and then 0x7E after the 1 write "
            "in each drain cell; a write and a 64-bit read accepted before the first held "
            "read's R handshake at ext_in, and new 64- "
            "and 32-bit reads right after the 0 write and with the reset held, are SLVERR with "
            "0x1501A7ED in each 32-bit word and new writes SLVERR; "
            "after the 1 write a fresh read and write are OKAY",
        ),
        (
            "CHK-SEPRST-AES-ISOLATE",
            "CHK-SEPRST-AES-ISOLATE",
            "SW_RESET_N bit 2 (SEP-local 0x10910000): every read accepted before the system-bus 0 "
            "write completes; SW_RESET_N reads back the 0 write and then 0x7E after the 1 write "
            "in each drain cell; a write and a 64-bit read accepted before the first held "
            "read's R handshake at ext_in, and new 64- "
            "and 32-bit reads right after the 0 write and with the reset held, are SLVERR with "
            "0x1501A7ED in each 32-bit word and new writes SLVERR; "
            "after the 1 write a fresh read and write are OKAY",
        ),
        (
            "CHK-SEPRST-HMAC-ISOLATE",
            "CHK-SEPRST-HMAC-ISOLATE",
            "SW_RESET_N bit 3 (SEP-local 0x10911000): every read accepted before the system-bus 0 "
            "write completes; SW_RESET_N reads back the 0 write and then 0x7E after the 1 write "
            "in each drain cell; a write and a 64-bit read accepted before the first held "
            "read's R handshake at ext_in, and new 64- "
            "and 32-bit reads right after the 0 write and with the reset held, are SLVERR with "
            "0x1501A7ED in each 32-bit word and new writes SLVERR; "
            "after the 1 write a fresh read and write are OKAY",
        ),
        (
            "CHK-SEPRST-KMAC-ISOLATE",
            "CHK-SEPRST-KMAC-ISOLATE",
            "SW_RESET_N bit 4 (SEP-local 0x10913000): every read accepted before the system-bus 0 "
            "write completes; SW_RESET_N reads back the 0 write and then 0x7E after the 1 write "
            "in each drain cell; a write and a 64-bit read accepted before the first held "
            "read's R handshake at ext_in, and new 64- "
            "and 32-bit reads right after the 0 write and with the reset held, are SLVERR with "
            "0x1501A7ED in each 32-bit word and new writes SLVERR; "
            "after the 1 write a fresh read and write are OKAY",
        ),
        (
            "CHK-SEPRST-ABR-ISOLATE",
            "CHK-SEPRST-ABR-ISOLATE",
            "SW_RESET_N bit 6 (SEP-local 0x10940000): every read accepted before the system-bus 0 "
            "write completes; SW_RESET_N reads back the 0 write and then 0x7E after the 1 write "
            "in each drain cell; a write and a 64-bit read accepted before the first held "
            "read's R handshake at ext_in, and new 64- "
            "and 32-bit reads right after the 0 write and with the reset held, are SLVERR with "
            "0x1501A7ED in each 32-bit word and new writes SLVERR; "
            "after the 1 write a fresh read and write are OKAY",
        ),
        (
            "CHK-SEPRST-TRNG-ISOLATE",
            "CHK-SEPRST-TRNG-ISOLATE",
            "ESRC reads accepted before the bit 5 = 0 write complete; SW_RESET_N reads back 0x5E "
            "after the 0 write and 0x7E after the 1 write in each drain cell; an ESRC write and "
            "64-bit read accepted before the first held read's R handshake at ext_in are "
            "SLVERR; ESRC, CSRNG "
            "and EDN reads are SLVERR with 0x1501A7ED in each 32-bit word and writes SLVERR; the "
            "entropy "
            "pool answers without the isolation response; after bit 5 = 1 each path reads OKAY",
        ),
        (
            "CHK-SEPRST-KM-MAILBOX",
            "CHK-SEPRST-KM-MAILBOX",
            "the KM mailbox SEP-side status word (offset 0xC) reads OKAY with no 32-bit lane at "
            "0x1501A7ED with bit 0 held from power-up, released and held again (value logged), "
            "and SW_RESET_N reads 0x7F, 0x7E and 0x7F after the 1, 0 and 1 writes",
        ),
        (
            "CHK-SEPRST-KM-ROM-QUIET",
            "CHK-SEPRST-KM-ROM-QUIET",
            "with SW_RESET_N bit 0 held from power-up, sep_km_rom_mem_req_o carries no request "
            "from the S1 setup to the start of the scan that launches the bit 0 release, and "
            "carries one after it",
        ),
        (
            "CHK-SEPRST-KM-ROM-FETCH",
            "CHK-SEPRST-KM-ROM-FETCH",
            "after SW_RESET_N bit 0 releases the Key Manager, sep_km_rom_mem_req_o carries a "
            "request within the bench bound of 20000 clk_smu_i cycles from the start of the scan "
            "that launches the release, and each of the first 39 requests was compared and "
            "returned, on the next ROM clock edge, the 36-bit +km_rom_hex word at the address it "
            "requested",
        ),
        (
            "CHK-SEPRST-KM-ROM-REHOLD",
            "CHK-SEPRST-KM-ROM-REHOLD",
            "with SW_RESET_N bit 0 written and read back as 0 again, sep_km_rom_mem_req_o "
            "carries no request until the scan that launches the second release starts, after "
            "requests just before that write",
        ),
        (
            "CHK-SEPRST-KM-ROM-RESTART",
            "CHK-SEPRST-KM-ROM-RESTART",
            "after the second release of SW_RESET_N bit 0, the first request on "
            "sep_km_rom_mem_req_o comes within the same bench bound and has the address of the "
            "first request after the first release, which the last request before the second hold "
            "did not have",
        ),
        (
            "CHK-SEPRST-NEVER-ISO",
            "CHK-SEPRST-NEVER-ISO",
            "with SW_RESET_N = 0x00, read back as 0x00, the KM mailbox status read (offset 0xC) "
            "is OKAY with no lane at 0x1501A7ED and the mailbox write (offset 0x0) is OKAY, three "
            "eFuse windows and the lifecycle controller are OKAY with no isolation word; the "
            "external TRNG window is DECERR with 0xBADCAB1E in each lane on read and DECERR on "
            "write",
        ),
        (
            "CHK-SEPRST-DOMAIN-INDEP",
            "CHK-SEPRST-DOMAIN-INDEP",
            "with OTBN held an AES read and with AES held an HMAC read are OKAY; SEP SRAM write "
            "and readback are OKAY under every held domain; a CPU egress load held across a "
            "system-bus SW_RESET_N = 0x00 (read back as 0x00) completes with the responder word",
        ),
        (
            "CHK-SEPRST-EARLY-RELEASE",
            "CHK-SEPRST-EARLY-RELEASE",
            "for OTBN, AES and TRNG, six pairs of system-bus 0 and 1 writes 0 and 8 debug-bus "
            "operations apart: the written domain's bits of the SEP crypto isolation request "
            "(host_otbn, host_aes or the three trng_* bits) each leave their value from before "
            "the 0 write within the pair, every read and probe completes and SW_RESET_N reads 0x7E",
        ),
        (
            "CHK-SEPRST-JTAG-INFLIGHT",
            "CHK-SEPRST-JTAG-INFLIGHT",
            "sep_reset_n_o reads 0 from the IC_RESET engage to the release, the aperture ports "
            "read SEP_GLOBAL_BASE_ADDR 0x0 and SEP_REGION_SIZE 0x1000000 while held, the first "
            "retired PC after the release is in the boot ROM, SW_RESET_N reads 0x7F after its "
            "write and 0x7E after the release, and a system-bus egress write and read complete "
            "with sberror 0 and the responder word",
        ),
        (
            "CHK-SEPRST-BITE-INFLIGHT",
            "CHK-SEPRST-BITE-INFLIGHT",
            "the bite request falls with no software write; the first retired PC is in the boot "
            "ROM; the SEP SRAM read issued before the bite returns OKAY with the written word, "
            "its ext_in AR handshake before rst_wdt_n asserts (the DUT's accept) and its R "
            "handshake after the reset edge because the bench holds RREADY until then; "
            "a fresh SEP SRAM write and read after the release are OKAY with their data; the "
            "DMA and AES bus-error bits latched before the bite read 1 after it, each graded only "
            "when its status read completes without sbbusyerror, which must be without a bus "
            "error; whether the status reads and the system-bus egress write and read after the "
            "bite complete is logged as OBS-SEPRST-BITE-ORPHAN lines, never compared; it passes "
            "only when GUARD-SEPRST-BITE-DMA-FAULT and GUARD-SEPRST-BITE-AES-FAULT saw the DMA "
            "read and the CPU byte store latch their bus-error status bits before the bite",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered sim-time fence SETUP < DRAIN < ISOLATED < RELEASE < TRNG < KM < ALL_DOMAINS "
            "< EARLY < JTAG < BITE < PASS with a non-zero access count per term and 2 drain "
            "cells x 5 domains",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded proof-path wait logs its bound, cycles used and last state, none "
            "expires, and the sites per kind match the literal counts of the step list; every "
            "observation window is listed by name with its bound, cycles used and expired=<0|1>, "
            "and the windows per OBS line match the step list",
        ),
    ],
    "smu_smc_reset_inflight_test": [
        (
            "CHK-SMC-WARM-TRAFFIC",
            "CHK-SMC-WARM-TRAFFIC",
            "for the CORE0 second timeout, and for the SEP bite when its warm fall happens inside "
            "the OBS-SMCRST-BITE-NO-WARM window, the ext_in SS_CONFIG reads accepted before the "
            "warm fall return OKAY with the written pattern and the ext_in RESET_CTRL read issued "
            "in warm returns OKAY with 0x0100010D; after release SCRATCH[0] write and read are "
            "OKAY with the word and the JTAG2AXI reads of the egress page and of SEP SRAM capture "
            "SUCCESS with the responder and SRAM words; bite cells without a fall are recorded, "
            "never compared",
        ),
        (
            "CHK-SMC-COOL-TRAFFIC",
            "CHK-SMC-COOL-TRAFFIC",
            "pin trial 1, and trial 2 unless the SEP debug path was lost (its term then not run), "
            "issue at least one system-bus access during the hold, each with the primary reset at "
            "0; the SS_CONFIG and RESET_VECTOR[0] rewrites before trial 2 and the FLR read back; "
            "the held ext_in read's AR is accepted before each pin and FLR "
            "primary-reset fall (its outcome logged); after each pin release and the FLR release "
            "the ext_in reads at 0x40000000 are OKAY with RESET_VECTOR[0] 0xC0040000, SS_CONFIG "
            "0x0 and ISOLATE_REQ_REG at its written pattern",
        ),
        (
            "CHK-SMC-PRIMARY-RETAIN",
            "CHK-SMC-PRIMARY-RETAIN",
            "the S2 images read back as written and read the same again after both warm resets, "
            "just before the pin reset; after the pin cool reset SS_CONFIG and SS_COLD_RESET_N "
            "read 0x0, RESET_VECTOR[0..3] 0xC0040000, RESET_CTRL 0x10F, WDT_TIMEOUT 0x4000, "
            "RESET_TIMEOUT 0x0, GLOBAL_BASE 0x40000000, REGION_SIZE 0x1000000",
        ),
        (
            "CHK-SMC-WARM-RETAIN",
            "CHK-SMC-WARM-RETAIN",
            "after each compared warm reset RESET_CTRL reads 0x0100010D, RESET_VECTOR[0] and "
            "WDT_TIMEOUT their written values, GLOBAL_BASE/REGION_SIZE 0x60000000/0x02000000; the "
            "CORE0 watchdog count advances and the CORE1 count does not over 512 clk_smc; the bite "
            "source is compared only when OBS-SMCRST-BITE-NO-WARM reports warm_fell=1",
        ),
        (
            "CHK-SMC-PRIMARY-WARM-EQ",
            "CHK-SMC-PRIMARY-WARM-EQ",
            "in each pin trial and the FLR trial every clk_smu sample with the primary reset at 0 "
            "has the warm reset at 0, and each reset reads 0 at least once",
        ),
        (
            "CHK-SMC-ISO-LATCH-ACCESS",
            "CHK-SMC-ISO-LATCH-ACCESS",
            "ISOLATE_REQ_SMC_REG, read with 8-byte correctly framed JTAG2AXI accesses, reads 1 "
            "when the latched ext_in and smc_out accesses are issued and 0 after the 1-byte "
            "clearing write to byte 0; the FLR edge is applied and the framing probe ran before "
            "the reads; the accesses' outcomes are logged",
        ),
        (
            "CHK-SMC-SW-CORE",
            "CHK-SMC-SW-CORE",
            "each core's watchdog count stays while its RESET_CTRL reset_n is 0 and advances after "
            "1; core_resets_done reads 0xF at reset and after the default and programmed pulses "
            "with a 0 in bit 0 inside the programmed pulse, and the bench tap sees bit 0 low during "
            "the default pulse; CORE0 CTRL/CMP unchanged, COUNT kept",
        ),
        (
            "CHK-SMC-SW-UNCORE",
            "CHK-SMC-SW-UNCORE",
            "idle over ext_in reset_applied 1 then 0; in the held mode-0 trial over ext_in the "
            "smc_in port reports undrained=1 at the uncore request with no unresolved R level "
            "(held value unobservable); after RREADY is released the answered train reads "
            "are OBS only and RESET_TIMEOUT shows reset_applied 1 within the poll bound; after the release write RESET_CTRL "
            "reads back as written and reset_applied 0; CORE0 CTRL 0x0, CMP 0x1000, COUNT 0x0 "
            "after the idle uncore reset",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered sim-time fence SETUP < IMAGES < WARM < WARM_POST < COOL < COOL_POST < FLR < "
            "SW_CORE < SW_UNCORE < PASS, each term with accesses, two warm sources and two cool "
            "trials",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every bounded proof-path wait logs its bound, cycles used and last state, none "
            "expires, every site has a positive bound it did not exceed, and the sites per step "
            "and kind match the literal counts of the step list; every observation window is "
            "listed by OBS name with its bound, cycles used and expired=<0|1>, apart from the "
            "proof-path waits",
        ),
    ],
    "smu_sep_abr_mem_kat_test": [
        (
            "CHK-ABRMEM-KEYGEN",
            "CHK-ABRMEM-KEYGEN",
            "ML-DSA-87 key generation from the ACVP seed: the 648 words of MLDSA_PUBKEY read over "
            "ext_in equal the ACVP public key",
        ),
        (
            "CHK-ABRMEM-SIGN",
            "CHK-ABRMEM-SIGN",
            "ML-DSA-87 deterministic external-mu signing with the ACVP private key: the 1157 "
            "words of MLDSA_SIGNATURE equal the ACVP signature",
        ),
        (
            "CHK-ABRMEM-VERIFY-ACCEPT",
            "CHK-ABRMEM-VERIFY-ACCEPT",
            "ML-DSA-87 verification of the ACVP valid case: the 16 words of MLDSA_VERIFY_RES "
            "equal the leading 16 words of the submitted signature",
        ),
        (
            "CHK-ABRMEM-VERIFY-READBACK",
            "CHK-ABRMEM-VERIFY-READBACK",
            "after the verification the 648 public key words and the 1157 signature words written "
            "over ext_in read back as written",
        ),
        (
            "CHK-ABRMEM-REJECT-INPUTS",
            "CHK-ABRMEM-REJECT-INPUTS",
            "the public key and signature windows return the words of the ACVP invalid case after "
            "its verification",
        ),
        (
            "CHK-ABRMEM-VERIFY-REJECT",
            "CHK-ABRMEM-VERIFY-REJECT",
            "ML-DSA-87 verification of an ACVP invalid case: MLDSA_VERIFY_RES differs from the "
            "leading 16 words of the submitted signature and from the result of the accepted case, "
            "and is neither 0 nor the complement of those 16 words (FIPS 204: the hash must be "
            "computed for this vector, and neither value is that hash)",
        ),
        (
            "CHK-ABRMEM-KEM-KEYGEN",
            "CHK-ABRMEM-KEM-KEYGEN",
            "ML-KEM-1024 key generation from the ACVP seeds: the encapsulation key and the "
            "decapsulation key equal the ACVP words",
        ),
        (
            "CHK-ABRMEM-KEM-ENCAPS",
            "CHK-ABRMEM-KEM-ENCAPS",
            "ML-KEM-1024 encapsulation of the ACVP message: the ciphertext and the shared key "
            "equal the ACVP words",
        ),
        (
            "CHK-ABRMEM-KEM-DECAPS",
            "CHK-ABRMEM-KEM-DECAPS",
            "ML-KEM-1024 decapsulation of the ACVP valid case: the shared key equals the ACVP "
            "words",
        ),
        (
            "CHK-ABRMEM-KEM-REJECT",
            "CHK-ABRMEM-KEM-REJECT",
            "ML-KEM-1024 decapsulation of an ACVP modified ciphertext: the shared key equals the "
            "ACVP implicit-rejection words",
        ),
        (
            "CHK-ABRMEM-TIMEOUT-PATHS",
            "CHK-ABRMEM-TIMEOUT-PATHS",
            "every status and setup wait logs its bound, cycles used and last state, none expires, "
            "and the sites per step and kind match the step list; ext_in accesses are bounded and "
            "give one summary line",
        ),
        (
            "CHK-ABRMEM-NONVAC",
            "CHK-ABRMEM-NONVAC",
            "ordered simulation-time fence SETUP < KAT < PASS with accesses in each term, and "
            "every known-answer checker read a non-zero number of words",
        ),
    ],
    "smu_sep_otbn_mem_walk_test": [
        (
            "CHK-OTBNMEM-IDLE",
            "CHK-OTBNMEM-IDLE",
            "OTBN STATUS reads 0x04 (BUSY_SEC_WIPE_INT) before EDN is enabled, 0x00 (IDLE) after "
            "the entropy stack is up, and 0x00 again after the memory walk",
        ),
        (
            "CHK-OTBNMEM-IMEM",
            "CHK-OTBNMEM-IMEM",
            "2048 seeded random words written to OTBN IMEM over ext_in read back OKAY and unchanged "
            "after both memories were written",
        ),
        (
            "CHK-OTBNMEM-DMEM",
            "CHK-OTBNMEM-DMEM",
            "2048 seeded random words written to OTBN DMEM over ext_in read back OKAY and unchanged "
            "after both memories were written",
        ),
        (
            "CHK-OTBNMEM-DESCENDING",
            "CHK-OTBNMEM-DESCENDING",
            "2048 new random words written to OTBN DMEM from the last word to the first read back "
            "OKAY and unchanged",
        ),
        (
            "CHK-OTBNMEM-TIMEOUT-PATHS",
            "CHK-OTBNMEM-TIMEOUT-PATHS",
            "every status and setup wait logs its bound, cycles used and last state, none expires, "
            "and the sites per step and kind match the step list; ext_in accesses are bounded and "
            "give one summary line",
        ),
        (
            "CHK-OTBNMEM-NONVAC",
            "CHK-OTBNMEM-NONVAC",
            "ordered simulation-time fence SETUP < WALK < PASS with accesses in each term, and the "
            "three memory checkers read a non-zero number of words",
        ),
    ],
    "smu_sep_isolate_drain_test": [
        (
            "CHK-ISODRAIN-OTBN-HOLD",
            "CHK-ISODRAIN-OTBN-HOLD",
            "SW_RESET_N bit 1 (SEP-local 0x10900000) written 0 with reads pending in the host"
            " isolate unit: on every clk_smu_i sample from the isolation request rise to the "
            "first sample with the unit's read-pending counter at zero, the host path "
            "acknowledge is 0 and the sequenced reset is 1; at least one such sample",
        ),
        (
            "CHK-ISODRAIN-OTBN-ORDER",
            "CHK-ISODRAIN-OTBN-ORDER",
            "the counter at zero, the host path acknowledge, both path acknowledges and the "
            "sequenced reset low are each seen, in that order of first samples",
        ),
        (
            "CHK-ISODRAIN-OTBN-RESP",
            "CHK-ISODRAIN-OTBN-RESP",
            "every read of the eight streams completes OKAY or SLVERR; the OKAY reads return "
            "one data value; no OKAY follows an SLVERR in a stream; each SLVERR read has "
            "0x1501A7ED in the high word and in the low word 0x1501A7ED or, on the first "
            "SLVERR of a stream only, the low word of the OKAY data; the data answers counted "
            "from the request rise on are at least the counter at the rise (necessary, not "
            "sufficient)",
        ),
        (
            "CHK-ISODRAIN-OTBN-RELEASE",
            "CHK-ISODRAIN-OTBN-RELEASE",
            "SW_RESET_N reads back with the bit 0 and then 0x7E after the 1 write; the "
            "request and the host path acknowledge are 0 and the sequenced reset is 1 after "
            "it; a fresh read is OKAY",
        ),
        (
            "CHK-ISODRAIN-AES-HOLD",
            "CHK-ISODRAIN-AES-HOLD",
            "SW_RESET_N bit 2 (SEP-local 0x10910000) written 0 with reads pending in the host"
            " isolate unit: on every clk_smu_i sample from the isolation request rise to the "
            "first sample with the unit's read-pending counter at zero, the host path "
            "acknowledge is 0 and the sequenced reset is 1; at least one such sample",
        ),
        (
            "CHK-ISODRAIN-AES-ORDER",
            "CHK-ISODRAIN-AES-ORDER",
            "the counter at zero, the host path acknowledge, both path acknowledges and the "
            "sequenced reset low are each seen, in that order of first samples",
        ),
        (
            "CHK-ISODRAIN-AES-RESP",
            "CHK-ISODRAIN-AES-RESP",
            "every read of the eight streams completes OKAY or SLVERR; the OKAY reads return "
            "one data value; no OKAY follows an SLVERR in a stream; each SLVERR read has "
            "0x1501A7ED in the high word and in the low word 0x1501A7ED or, on the first "
            "SLVERR of a stream only, the low word of the OKAY data; the data answers counted "
            "from the request rise on are at least the counter at the rise (necessary, not "
            "sufficient)",
        ),
        (
            "CHK-ISODRAIN-AES-RELEASE",
            "CHK-ISODRAIN-AES-RELEASE",
            "SW_RESET_N reads back with the bit 0 and then 0x7E after the 1 write; the "
            "request and the host path acknowledge are 0 and the sequenced reset is 1 after "
            "it; a fresh read is OKAY",
        ),
        (
            "CHK-ISODRAIN-HMAC-HOLD",
            "CHK-ISODRAIN-HMAC-HOLD",
            "SW_RESET_N bit 3 (SEP-local 0x10911000) written 0 with reads pending in the host"
            " isolate unit: on every clk_smu_i sample from the isolation request rise to the "
            "first sample with the unit's read-pending counter at zero, the host path "
            "acknowledge is 0 and the sequenced reset is 1; at least one such sample",
        ),
        (
            "CHK-ISODRAIN-HMAC-ORDER",
            "CHK-ISODRAIN-HMAC-ORDER",
            "the counter at zero, the host path acknowledge, both path acknowledges and the "
            "sequenced reset low are each seen, in that order of first samples",
        ),
        (
            "CHK-ISODRAIN-HMAC-RESP",
            "CHK-ISODRAIN-HMAC-RESP",
            "every read of the eight streams completes OKAY or SLVERR; the OKAY reads return "
            "one data value; no OKAY follows an SLVERR in a stream; each SLVERR read has "
            "0x1501A7ED in the high word and in the low word 0x1501A7ED or, on the first "
            "SLVERR of a stream only, the low word of the OKAY data; the data answers counted "
            "from the request rise on are at least the counter at the rise (necessary, not "
            "sufficient)",
        ),
        (
            "CHK-ISODRAIN-HMAC-RELEASE",
            "CHK-ISODRAIN-HMAC-RELEASE",
            "SW_RESET_N reads back with the bit 0 and then 0x7E after the 1 write; the "
            "request and the host path acknowledge are 0 and the sequenced reset is 1 after "
            "it; a fresh read is OKAY",
        ),
        (
            "CHK-ISODRAIN-KMAC-HOLD",
            "CHK-ISODRAIN-KMAC-HOLD",
            "SW_RESET_N bit 4 (SEP-local 0x10913000) written 0 with reads pending in the host"
            " isolate unit: on every clk_smu_i sample from the isolation request rise to the "
            "first sample with the unit's read-pending counter at zero, the host path "
            "acknowledge is 0 and the sequenced reset is 1; at least one such sample",
        ),
        (
            "CHK-ISODRAIN-KMAC-ORDER",
            "CHK-ISODRAIN-KMAC-ORDER",
            "the counter at zero, the host path acknowledge, both path acknowledges and the "
            "sequenced reset low are each seen, in that order of first samples",
        ),
        (
            "CHK-ISODRAIN-KMAC-RESP",
            "CHK-ISODRAIN-KMAC-RESP",
            "every read of the eight streams completes OKAY or SLVERR; the OKAY reads return "
            "one data value; no OKAY follows an SLVERR in a stream; each SLVERR read has "
            "0x1501A7ED in the high word and in the low word 0x1501A7ED or, on the first "
            "SLVERR of a stream only, the low word of the OKAY data; the data answers counted "
            "from the request rise on are at least the counter at the rise (necessary, not "
            "sufficient)",
        ),
        (
            "CHK-ISODRAIN-KMAC-RELEASE",
            "CHK-ISODRAIN-KMAC-RELEASE",
            "SW_RESET_N reads back with the bit 0 and then 0x7E after the 1 write; the "
            "request and the host path acknowledge are 0 and the sequenced reset is 1 after "
            "it; a fresh read is OKAY",
        ),
        (
            "CHK-ISODRAIN-ABR-HOLD",
            "CHK-ISODRAIN-ABR-HOLD",
            "SW_RESET_N bit 6 (SEP-local 0x10940000) written 0 with reads pending in the host"
            " isolate unit: on every clk_smu_i sample from the isolation request rise to the "
            "first sample with the unit's read-pending counter at zero, the host path "
            "acknowledge is 0 and the sequenced reset is 1; at least one such sample",
        ),
        (
            "CHK-ISODRAIN-ABR-ORDER",
            "CHK-ISODRAIN-ABR-ORDER",
            "the counter at zero, the host path acknowledge, both path acknowledges and the "
            "sequenced reset low are each seen, in that order of first samples",
        ),
        (
            "CHK-ISODRAIN-ABR-RESP",
            "CHK-ISODRAIN-ABR-RESP",
            "every read of the eight streams completes OKAY or SLVERR; the OKAY reads return "
            "one data value; no OKAY follows an SLVERR in a stream; each SLVERR read has "
            "0x1501A7ED in both words (no width conversion ahead of this unit, so the form "
            "with the OKAY low word fails here); the OKAY reads counted from the request rise "
            "on, one per R handshake since this unit counts whole reads, are at least the "
            "counter at the rise (necessary, not sufficient)",
        ),
        (
            "CHK-ISODRAIN-ABR-RELEASE",
            "CHK-ISODRAIN-ABR-RELEASE",
            "SW_RESET_N reads back with the bit 0 and then 0x7E after the 1 write; the "
            "request and the host path acknowledge are 0 and the sequenced reset is 1 after "
            "it; a fresh read is OKAY",
        ),
        (
            "CHK-ISODRAIN-TIMEOUT-PATHS",
            "CHK-ISODRAIN-TIMEOUT-PATHS",
            "every bounded wait logs its bound, the cycles used and its last state, none "
            "expires, and the sites per step and kind match the step list",
        ),
        (
            "CHK-ISODRAIN-NONVAC",
            "CHK-ISODRAIN-NONVAC",
            "ordered simulation-time fence SETUP < DRAIN < PASS with a non-zero access count "
            "per term, and the drain state reached in each of the five domains",
        ),
    ],
    "smu_sep_wdt_bite_to_smc_reset_test": [
        (
            "CHK-SEP-WDT-SMC-REQ",
            "CHK-SEP-WDT-SMC-REQ",
            "the SEP watchdog request reads 0 before the enable write and 1 within the bounded "
            "wait after it, and falls to 0 while the primary and cold resets stay released; bite "
            "cycles are measured and logged only",
        ),
        (
            "CHK-SEP-WDT-SMC-ASSERT",
            "CHK-SEP-WDT-SMC-ASSERT",
            "after the request first reads 1 the SMC watchdog-term net and the warm net each read "
            "0 within their bounded waits; the cycles to each fall are measured and logged only",
        ),
        (
            "CHK-SEP-WDT-SMC-TERM-WARM",
            "CHK-SEP-WDT-SMC-TERM-WARM",
            "watchdog-term and warm nets read 1 at the baseline and 0 at the settled sample after "
            "the bite, with the request 1; the SMC watchdog second timeout is logged",
        ),
        (
            "CHK-SEP-WDT-SMC-PRIMARY-COLD",
            "CHK-SEP-WDT-SMC-PRIMARY-COLD",
            "the SMC primary reset and the stable cold reset read 1 at every sample from the "
            "request rise through the closing window",
        ),
        (
            "CHK-SEP-WDT-SMC-HOLD",
            "CHK-SEP-WDT-SMC-HOLD",
            "from the first sample where both nets read 0 until the request falls, the request "
            "reads 1 and both nets read 0",
        ),
        (
            "CHK-SEP-WDT-SMC-RELEASE",
            "CHK-SEP-WDT-SMC-RELEASE",
            "24 reference edges after the request fall both nets still read 0, and each net "
            "reads 1 after 31 to 32-plus-synchronizer reference edges; primary and cold stay "
            "released",
        ),
        (
            "CHK-SEP-WDT-SMC-ORDER",
            "CHK-SEP-WDT-SMC-ORDER",
            "from the request's first 1 sample to the end of the release no sample has the warm "
            "net 1 while the watchdog-term net is 0, with no sampling gap",
        ),
        (
            "CHK-SEP-WDT-SMC-CONVERGE",
            "CHK-SEP-WDT-SMC-CONVERGE",
            "in the closing window the request stays 0 and every reset net 1, and the request "
            "rose exactly once from the baseline",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered simulation-time fence S1<S2<S3<S4<S5<S6<S7<S8<S9<S10; "
            "the PASS stamp is two clk_smu_i cycles after S9",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "six bounded waits in four kinds (request rise 1, assert 2, request fall 1, "
            "release 2), none expired, with the last state recorded",
        ),
    ],
    "smu_xtrig_ctm_self_loop_test": [
        (
            "CHK-XT-SELFLOOP-READBACK",
            "CHK-XT-SELFLOOP-READBACK",
            "every CT_SRC[n].CONFIG_0 and CONFIG write of the leaf reads back as written, the "
            "mask 1<<n and RESET set included, and the restore writes read 0",
        ),
        (
            "CHK-XT-SELFLOOP-CONTROL",
            "CHK-XT-SELFLOOP-CONTROL",
            "with the mask 0 one external assertion makes ct_dst[n] rise once and the lane "
            "request-output enable has zero rises over the window",
        ),
        (
            "CHK-XT-SELFLOOP-RETRIGGER",
            "CHK-XT-SELFLOOP-RETRIGGER",
            "with the mask 1<<n the first request-output pulse is STRETCH_MULT+1 = 1 clk_smu_i "
            "cycle wide and a second rise follows within the bounded wait; width and gap are "
            "logged",
        ),
        (
            "CHK-XT-SELFLOOP-ALIVE",
            "CHK-XT-SELFLOOP-ALIVE",
            "a request-output rise occurs in the last sub-window of the fixed loop window; the "
            "total rise count is measured and logged only",
        ),
        (
            "CHK-XT-SELFLOOP-STOP",
            "CHK-XT-SELFLOOP-STOP",
            "the request output is sampled every cycle from the first loop rise to the S7 write "
            "issue and rises within the last 12 cycles before it; the mask written 0 reads back "
            "0, the last pulse ends within the bounded wait and the quiet window has zero rises",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered simulation-time fence S1<S2<S3<S4<S5<S6<S7<S8<S9<S10<S11; "
            "the PASS stamp is two clk_smu_i cycles after S10",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "three bounded waits, one each for the ct_dst rise, the second rise and the last "
            "pulse end, and every JTAG2AXI poll, none expired, with the last state recorded",
        ),
    ],
    "smu_sep_rma_token_match_test": [
        (
            "CHK-SEP-RMA-IDLE",
            "CHK-SEP-RMA-IDLE",
            "the SIP result reads 0x00 with eight words written and no TOKEN_EOP, and the chiplet "
            "result reads 0x00 while the SIP result holds its match",
        ),
        (
            "CHK-SEP-RMA-START",
            "CHK-SEP-RMA-START",
            "the chiplet result read right after TOKEN_EOP 0x1 is 0x00 and the SIP result read "
            "right after TOKEN_EOP 0x100, with the SIP words rewritten one bit off, is 0x15, each "
            "lane starting its own hash only",
        ),
        (
            "CHK-SEP-RMA-SIP-MATCH",
            "CHK-SEP-RMA-SIP-MATCH",
            "after the eight words of the SIP token and TOKEN_EOP 0x1 the SIP result reads 0x15, "
            "having read 0x00 before TOKEN_EOP",
        ),
        (
            "CHK-SEP-RMA-CHIP-MISMATCH",
            "CHK-SEP-RMA-CHIP-MISMATCH",
            "the chiplet token with bit 0 flipped (pinned, every seed), written and started first, "
            "reads 0x2a, having read 0x00 before it; the chiplet token with the seed-drawn bit 1 "
            "to 255 flipped, written and started after the correct token, reads 0x2a, having read "
            "0x15 in the leg before",
        ),
        (
            "CHK-SEP-RMA-CHIP-MATCH",
            "CHK-SEP-RMA-CHIP-MATCH",
            "the correct chiplet token written and started after the pinned mismatch leg reads "
            "0x15, having read 0x2a in the leg before",
        ),
        (
            "CHK-SEP-RMA-INDEP",
            "CHK-SEP-RMA-INDEP",
            "the SIP result reads 0x15 again after the chiplet mismatch, match and mismatch legs "
            "while the chiplet result changed",
        ),
        (
            "CHK-SEP-RMA-SIP-MISMATCH",
            "CHK-SEP-RMA-SIP-MISMATCH",
            "the SIP token with bit 0 flipped, started after the chiplet legs, reads 0x2a, having "
            "read 0x15 before it; the correct SIP token written and started after it reads 0x15; "
            "the chiplet result reads 0x2a right after the SIP start and after both SIP legs",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered simulation-time fence S1<S2<S3<S4<S5<S6<S7<S8<S9<S10<S11<S12<S13 (S6 the "
            "pinned mismatch leg, S7 the correct-token leg, S8 the drawn mismatch leg, S10 the SIP "
            "mismatch leg, S11 the SIP correct-again leg); the end stamp is two clk_smu_i cycles "
            "after S12",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "six bounded result polls, in leg order one for the SIP match, one for the pinned "
            "chiplet mismatch, one for the chiplet match, one for the drawn chiplet mismatch, one "
            "for the SIP mismatch and one for the SIP match again, none expired, with the poll "
            "bound, polls used and last value recorded",
        ),
    ],
    "smu_sep_sba_peripheral_test": [
        (
            "CHK-SEP-DMI-DMSTATUS",
            "CHK-SEP-DMI-DMSTATUS",
            "SEP TAP dmi read of dmstatus completes with status 0 and version 2 (spec 0.13)",
        ),
        (
            "CHK-SEP-MBOX-IRQ",
            "CHK-SEP-MBOX-IRQ",
            "the mailbox interrupt vector is 0 with IRQEN set and the FIFO empty, a write into "
            "each outbound mailbox raises only its own interrupt lane, and flush, acknowledge "
            "and disable return every lane low",
        ),
        (
            "CHK-SEP-SPI-QUAD",
            "CHK-SEP-SPI-QUAD",
            "quad-mode transmits drive all four data lanes high and off their pre-command "
            "idle level, and raise their enables, a quad receive "
            "fills one RX FIFO word and completes with every enable low, "
            "INTR_ENABLE.ERROR set and cleared on the same path reads back each value, and "
            "INTR_STATE.SPI_EVENT and the interrupt stay "
            "high across a write to INTR_STATE and fall when EVENT_ENABLE.IDLE is cleared",
        ),
        (
            "CHK-SEP-BUS-ERR-RAILS",
            "CHK-SEP-BUS-ERR-RAILS",
            "for each of the eight peripheral register bridges and the secure DMA a whole-word "
            "write latches nothing, a refused write (one byte that misses an owned byte; for CSRNG "
            "and EDN a word past the registers) returns a non-zero sberror and sets that block's "
            "status bit and sep_ras_o bit alone, a one-byte write to CSRNG or EDN is refused and "
            "latches nothing, and the write of the clear bit returns both to 0",
        ),
        (
            "CHK-SEP-ALERT-RAILS",
            "CHK-SEP-ALERT-RAILS",
            "one fatal ALERT_TEST write to CSRNG, EDN and the secure DMA gives one clk_smu_i cycle "
            "of csrng_fatal with crypto_alert, edn_fatal with crypto_alert, and dma_alert, and "
            "none on the other indications",
        ),
        (
            "CHK-SEP-EXTERNAL-REACH",
            "CHK-SEP-EXTERNAL-REACH",
            "each system-bus access to the external aperture and each secure DMA copy from or to "
            "it gives one address handshake with its address on the SEP extension port, AW for a "
            "write and AR for a read, and the copy inside SRAM gives none",
        ),
        (
            "CHK-SEP-DMA-EXTERNAL",
            "CHK-SEP-DMA-EXTERNAL",
            "a secure DMA copy inside SEP SRAM moves the word, and a copy from and a copy to the "
            "external aperture each end with the bus error code alone and latch host_path_err and "
            "dma_host_intg_err alone until the clear",
        ),
        (
            "CHK-SEP-OTP-SHIM-PATTERN",
            "CHK-SEP-OTP-SHIM-PATTERN",
            "the EFUSE_BANK_INIT_TIME word the system bus wrote, its complement, the word and the "
            "RDL reset value read back over the JTAG SEP OTP bridge with SUCCESS",
        ),
        (
            "CHK-SEP-SECURITY-DISABLE",
            "CHK-SEP-SECURITY-DISABLE",
            "a token matching the digest reports the match code and raises the disable level, "
            "a token one bit off reports the mismatch code, and the security-disable net reads "
            "0 before the token and 1 after the match at the SEP eFuse controller's output, "
            "the smu wire and the SMC input",
        ),
        (
            "CHK-SEP-WDT-BITE",
            "CHK-SEP-WDT-BITE",
            "the SEP watchdog reset request is low and rst_wdt_n high before the watchdog is "
            "enabled; with the bark and bite thresholds read back as 0x20 it rises when it "
            "bites, one clk_smu_i sample shows the request high and rst_wdt_n low together, "
            "rst_wdt_n first reads low no earlier than the request first reads high, the SMC "
            "watchdog second timeout stays low, and the request falls again",
        ),
    ],
    "smu_sep_stap_hold_reset_test": [
        (
            "CHK-DBG-STAP-TMS-HOLD",
            "DBG_STAP_TMS_HOLD",
            "with the SEP STAP deselected its host TMS holds the TMS-Hold value (0 and 1) with no "
            "edges while the PTAP TMS toggles, and the scan path is the PTAP register plus the "
            "SIB bits",
        ),
        (
            "CHK-DBG-STAP-3DCR-RESET",
            "DBG_STAP_3DCR_RESET",
            "the SEP STAP 3DCR reads 3'b011 before a TRST pulse and the reset image 3'b100 "
            "(TMS-Hold 1) after it with the host TMS parked at 1, survives Test-Logic-Reset "
            "with Config-Hold set and returns from 3'b000 to 3'b100 on it with Config-Hold "
            "clear; a DR scan with no instruction load reads IDCODE after each TMS walk",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded posture/TMS-window/TRST waits with last state",
        ),
        ("CHK-NONVAC", "CHK-NONVAC", "ordered sim-time fence S1<...<S6<PASS"),
    ],
    "smu_dtp_sep_dm_sba_test": [
        (
            "CHK-SEP-DMI-DMSTATUS",
            "CHK-SEP-DMI-DMSTATUS",
            "SEP TAP dmi read of dmstatus completes with status 0 and version 2 (spec 0.13)",
        ),
        (
            "CHK-SEP-SBA-GLOBAL-BASE",
            "CHK-SEP-SBA-GLOBAL-BASE",
            "system-bus write of SEP_GLOBAL_BASE_ADDR reaches sep_global_base_o and reads back",
        ),
        (
            "CHK-SEP-SBA-GLOBAL-BASE-RESTORE",
            "CHK-SEP-SBA-GLOBAL-BASE-RESTORE",
            "writing the RDL reset value returns sep_global_base_o to it",
        ),
        (
            "CHK-SEP-SBA-DEMOTE2-ALONE",
            "CHK-SEP-SBA-DEMOTE2-ALONE",
            "DEMOTE_2 alone complements lcc_demote_state_2_o while lane 1 and DEMOTE_1 hold",
        ),
        (
            "CHK-SEP-SBA-EGRESS",
            "CHK-SEP-SBA-EGRESS",
            "a SEP read and write outside the SMC window each cross smu_axi_out once and "
            "the read returns the written word",
        ),
        (
            "CHK-SEP-SBA-APERTURE-WALK",
            "CHK-SEP-SBA-APERTURE-WALK",
            "every read-write SEP_GLOBAL_BASE_ADDR bit walks to 1 and back through 16 MiB windows "
            "clear of the SMC window, bits [11:0] reading zero, while SEP_REGION_SIZE, written "
            "twice at each base, stays at its reset value, each step on the ports and by readback",
        ),
        (
            "CHK-SEP-SBA-DEMOTE-COLD-RESET",
            "CHK-SEP-SBA-DEMOTE-COLD-RESET",
            "a cold reset returns both demoted lanes to the codes they had before S5",
        ),
    ],
    "smu_ext_boot_seq_gate_test": [
        (
            "CHK-BOOT-SEQ-REGATE",
            "CHK-BOOT-SEQ-REGATE",
            "ext_boot_seq_done_i low across a cold reset holds the fuse reset until it rises",
        ),
        (
            "CHK-BOOT-SEQ-GATE",
            "CHK-BOOT-SEQ-GATE",
            "gate holds then releases fuse_reset; precondition of the gated window, supplied "
            "under +skip_fuse_sense: smc_fuse_sense_done_o at 1 on every gated sample",
        ),
        (
            "CHK-BOOT-SEQ-GATE-SEP",
            "CHK-BOOT-SEQ-GATE-SEP",
            "with ext_boot_seq_done_i low sep_reset_n_o reads 0 on every gated sample and first "
            "rises only after the pin, in S4 and again across the S6 cold reset",
        ),
        ("CHK-PRIMARY-NOT-GATED", "CHK-PRIMARY-NOT-GATED", "primary still releases while gated"),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "both bounded waits completed within RELEASE_BOUND, none expired",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "DUT-edge ordered fence: primary release < ungate drive < fuse release",
        ),
    ],
    "smu_fabric_reg_bar_wr_test": [
        (
            "CHK-SUB-AXIL-LOCAL-J2A-READY",
            "CHK-SUB-AXIL-LOCAL-J2A-READY",
            "JTAG2AXI bring-up IDCODE reads 0x1",
        ),
        (
            "CHK-SUB-AXIL-LOCAL-S2",
            "CHK-SUB-AXIL-LOCAL-S2",
            "fabric config CSR write/readback held at every listed destination",
        ),
    ],
    "smu_filter_cfg_register_map_test": [
        (
            "CHK-CFG-RESET-CONFIG",
            "CFG_RESET_CONFIG",
            "FILTER_CONFIG reads the reset value on all 32 entries of both instances",
        ),
        (
            "CHK-CFG-RESET-RANGE",
            "CFG_RESET_RANGE",
            "START_ADDR reads 0x0 and END_ADDR 0x7 on all 32 entries",
        ),
        (
            "CHK-CFG-RW-FIELDS",
            "CFG_RW_FIELDS",
            "one-hot walk of the read-write fields reads back; locked reads 1",
        ),
        (
            "CHK-CFG-DBW-RO",
            "CFG_DBW_RO",
            "all-ones write to data_bus_width still reads the reset value",
        ),
        (
            "CHK-CFG-ADDR-56",
            "CFG_ADDR_56",
            "START_ADDR and END_ADDR bits [55:0] store and read back a full bit walk",
        ),
        (
            "CHK-CFG-ENTRY-STRIDE",
            "CFG_ENTRY_STRIDE",
            "unique value per entry reads back at its own 0x20-stride address only",
        ),
        (
            "CHK-CFG-HALF-WORD",
            "CFG_HALF_WORD",
            "32-bit halves match the 64-bit value; half-only writes leave the other half",
        ),
        (
            "CHK-CFG-GROUPID-RB",
            "CFG_GROUPID_RB",
            "group_id written 0xA reads back 0xA on both instances",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded J2A and AXI waits with last state",
        ),
    ],
    "smu_smc_unmapped_response_test": [
        (
            "CHK-UNMAP-RESET-SIZE-PLIC-CLINT",
            "CHK-UNMAP-RESET-SIZE-PLIC-CLINT",
            "with a control ext_in read of REGION_SIZE answering OKAY with one smc_in request, "
            "ext_in reads at the PLIC and CLINT bases "
            "answer DECERR and reach no smc_in request under the fixed 16 MiB REGION_SIZE; a "
            "REGION_SIZE write of 2^28 is ignored and the reads still answer DECERR",
        ),
        (
            "CHK-UNMAP-BETWEEN",
            "CHK-UNMAP-BETWEEN",
            "under the fixed REGION_SIZE, between-unit ext_in reads at the gap's pinned "
            "first word and at two drawn words of the gap answer DECERR/0xBADCAB1E and writes "
            "there DECERR, in the drawn order",
        ),
        (
            "CHK-UNMAP-PAST-EXTENT",
            "CHK-UNMAP-PAST-EXTENT",
            "under the fixed REGION_SIZE, each past-extent read answers the response and "
            "data, and each past-extent write the response, that the generated component map "
            "gives its cell, in the drawn order",
        ),
        (
            "CHK-UNMAP-MMODE-XVISOR",
            "CHK-UNMAP-MMODE-XVISOR",
            "a read and a write at BASE + 0xFF_FFFC each reach smc_in once and answer "
            "DECERR/0xBADCAB1E and DECERR; reads and writes from ext_in at BASE + 0x100_0000, at a "
            "seed-drawn word of the M-mode and Xvisor windows and at BASE + 0x200_0000 answer "
            "DECERR with no smc_in read or write request, in the drawn order",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded J2A and AXI waits with last state",
        ),
    ],
    "smu_filter_lock_test": [
        (
            "CHK-LOCK-SET",
            "LOCK_SET",
            "locked reads 1 on entry 5 of both filter instances after the locking write",
        ),
        (
            "CHK-LOCK-CONFIG-SLVERR",
            "LOCK_CONFIG_SLVERR",
            "FILTER_CONFIG writes to the locked entry return SLVERR and the value stays",
        ),
        (
            "CHK-LOCK-ADDR-SLVERR",
            "LOCK_ADDR_SLVERR",
            "START_ADDR and END_ADDR writes to the locked entry return SLVERR, values unchanged",
        ),
        (
            "CHK-LOCK-READBACK",
            "LOCK_READBACK",
            "the three locked registers read OKAY with the locked configuration",
        ),
        (
            "CHK-LOCK-ISOLATION",
            "LOCK_ISOLATION",
            "entries 4 and 6 stay writable and read back on both instances",
        ),
        (
            "CHK-LOCK-STILL-FILTERS",
            "LOCK_STILL_FILTERS",
            "locked inbound entry admits its page with the VERSION_LO reset value and locked "
            "outbound entry blocks its page with DECERR, as the bridge status and as the RRESP at "
            "the bridge's port into the SMC",
        ),
        (
            "CHK-LOCK-PARITY",
            "LOCK_PARITY",
            "response and value sequence of S2 to S6 equal on inbound and outbound",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "the bounded AXI write, read and probe wait sites each completed their declared "
            "access count",
        ),
    ],
    "smu_i3c_mem_port_connectivity_test": [
        (
            "CHK-SUB-AXIL-LOCAL-J2A-READY",
            "CHK-SUB-AXIL-LOCAL-J2A-READY",
            "JTAG2AXI bring-up IDCODE reads 0x1",
        ),
        (
            "CHK-SUB-AXIL-LOCAL-S1",
            "CHK-SUB-AXIL-LOCAL-S1",
            "every local peripheral destination answered SUCCESS over JTAG2AXI",
        ),
    ],
    "smu_ic_reset_dual_domain_illegal_test": [
        ("CHK-IC-DUAL", "IC_RESET_DUAL_PACK", "dual packed ovrd; no bleed"),
    ],
    "smu_ic_reset_gate_test": [
        (
            "CHK-ICGATE-POSTURE",
            "CHK-ICGATE-POSTURE",
            "with the SMC primary reset released, lcc_feat_ctrl_o, stap_smc and stap_sep equal the "
            "values of the image, at the start, after the gated patterns and after each cool or "
            "cold override",
        ),
        (
            "CHK-ICGATE-SS",
            "CHK-ICGATE-SS",
            "the .ovrd half of the SMC slice carries the requested subsystem overrides only while "
            "stap_smc is open, .val carries the written control bits at both levels, and the 64 "
            "subsystem reset outputs follow an acting override and else keep the reset value of "
            "their register",
        ),
        (
            "CHK-ICGATE-EXT",
            "CHK-ICGATE-EXT",
            "jtag_ic_reset_ext_o.ovrd carries the requested override only while stap_smc is open, "
            "and .val carries the written control bit at both levels",
        ),
        (
            "CHK-ICGATE-SEP",
            "CHK-ICGATE-SEP",
            "with stap_sep closed the .ovrd half of the SEP slice is 0 for each request, .val "
            "carries the written control bits and sep_reset_n_o stays 1",
        ),
        (
            "CHK-ICGATE-READBACK",
            "CHK-ICGATE-READBACK",
            "the IC_RESET readback equals the written word for each gated and each ungated pattern",
        ),
        (
            "CHK-ICGATE-UNGATED",
            "CHK-ICGATE-UNGATED",
            "the cool override alone and the cold override alone each set their .ovrd bit at the "
            "SMC and assert the SMC primary reset",
        ),
    ],
    "smu_ic_reset_smc_multi_domain_test": [
        ("CHK-IC-DOMAIN", "IC_RESET_DOMAIN_EXCL", "one domain ovrd exclusive"),
        (
            "CHK-IC-GATED",
            "IC_RESET_GATED_UNDER_COOL",
            "the primary reset of the cool override closes stap_smc, which takes the held fuse or "
            "warm override off the SMC port",
        ),
        (
            "CHK-IC-WRITE-BACK",
            "IC_RESET_PAIR_WRITE_BACK",
            "the IC_RESET readback shows the fuse or warm pair cleared while cool is held",
        ),
        (
            "CHK-IC-FINAL-IDLE",
            "IC_RESET_FINAL_IDLE",
            "with the primary reset released and each debug level open, the four SMC overrides are "
            "0 and IC_RESET reads its default",
        ),
    ],
    "smu_ic_reset_ss_domain_matrix_test": [
        (
            "CHK-IC-SS-COLD",
            "IC_RESET_SS_COLD_OVRD",
            "SS_COLD0 IC_RESET override asserts ss_cold_reset_n_ovrd[0] and drives its value low",
        ),
        (
            "CHK-IC-SS-WARM",
            "IC_RESET_SS_WARM_OVRD",
            "SS_WARM0 IC_RESET override asserts ss_warm_reset_n_ovrd[0] and drives its value low",
        ),
        (
            "CHK-IC-SS-EXCL",
            "IC_RESET_SS_EXCL",
            "fuse/warm/cool/cold and the other SS override stay idle while one SS override asserts",
        ),
    ],
    "smu_jtag2axi_vs_smn_same_csr_race_test": [
        ("CHK-J2ASMN-GATE-OPEN", "CHK-J2ASMN-GATE-OPEN", "the SMC J2A gate reads 0"),
        ("CHK-J2ASMN-CLEAR", "CHK-J2ASMN-CLEAR", "the pre-race scratch clear returns SUCCESS"),
        ("CHK-J2ASMN-WR-J", "CHK-J2ASMN-WR-J", "the racing J2A write returns SUCCESS"),
        ("CHK-J2ASMN-WR-S", "CHK-J2ASMN-WR-S", "the racing SMN write returns OKAY"),
        (
            "CHK-J2ASMN-OVERLAP",
            "CHK-J2ASMN-OVERLAP",
            "SMN AW accepted inside the J2A write's AW..B window at the debug port",
        ),
        ("CHK-RACE-J2A-SMN", "RACE_J2A_SMN", "coherent dual-agent winner"),
        (
            "CHK-J2ASMN-VERSION",
            "CHK-J2ASMN-VERSION",
            "VERSION_LO reads its reset value after the race",
        ),
    ],
    "smu_jtag_chain_enhanced_test": [
        (
            "CHK-JTAG-CHAIN-READY",
            "CHK-JTAG-CHAIN-READY",
            "PTAP IDCODE reads the default DTP IDCODE at the default TCK period",
        ),
        (
            "CHK-JTAG-IDCODE",
            "JTAG_IDCODE_OK",
            "IDCODE reads the default DTP IDCODE at every swept TCK period",
        ),
        (
            "CHK-JTAG-BYPASS",
            "JTAG_BYPASS_OK",
            "BYPASS returns the expected shifted pattern at every swept TCK period",
        ),
        (
            "CHK-JTAG-CHAIN-ENHANCED",
            "JTAG_CHAIN_ENHANCED_OK",
            "all required TCK labels ran at their programmed periods",
        ),
    ],
    "smu_jtag_ic_reset_ext_override_test": [
        ("CHK-ICEXT-EXT-ON", "ICEXT_EXT_ON", "enable=0 drives ovrd=1, ctrl_n follows control"),
        ("CHK-ICEXT-EXT-OFF", "ICEXT_EXT_OFF", "enable=1 keeps ovrd=0, ctrl_n follows control"),
        (
            "CHK-ICEXT-EXT-INDEP",
            "ICEXT_EXT_INDEP",
            "single 0 and single 1 on the one external port, readback unchanged elsewhere",
        ),
        ("CHK-ICEXT-EXT-2STEP", "ICEXT_EXT_2STEP", "control moves val first, enable moves ovrd"),
        (
            "CHK-ICEXT-EXT-BOTH",
            "ICEXT_EXT_BOTH",
            "enable and control in one Update-DR settle to the written values",
        ),
        (
            "CHK-ICEXT-EXT-UPDONLY",
            "ICEXT_EXT_UPDONLY",
            "outputs hold through Capture-DR, Shift-DR and Pause-DR",
        ),
        ("CHK-ICEXT-HOLD-1", "ICEXT_HOLD_1", "reset_hold=1: Test-Logic-Reset restores all ones"),
        ("CHK-ICEXT-HOLD-0", "ICEXT_HOLD_0", "reset_hold=0: Test-Logic-Reset keeps the override"),
        ("CHK-ICEXT-HOLD-TRST", "ICEXT_HOLD_TRST", "TRST_n restores every bit including hold"),
        (
            "CHK-ICEXT-HOLD-POR",
            "ICEXT_HOLD_POR",
            "power-on reset restores every bit including hold",
        ),
        (
            "CHK-ICEXT-HOLD-SELF",
            "ICEXT_HOLD_SELF",
            "Test-Logic-Reset leaves reset_hold unchanged at 0 and at 1",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK-TIMEOUT-PATHS", "bounded JTAG waits with last TAP state"),
    ],
    "smu_jtag_ic_reset_layout_caps_test": [
        ("CHK-ICLAY-IC-LEN", "ICLAY_IC_LEN", "163-bit marker emerges after exactly 155 TCKs"),
        (
            "CHK-ICLAY-IC-SLICE",
            "ICLAY_IC_SLICE",
            "cleared control bit lands at each slice boundary position",
        ),
        (
            "CHK-ICLAY-IC-PAIR",
            "ICLAY_IC_PAIR",
            "reset_control is bit 2n+2 and reset_enable bit 2n+1 of the external pair",
        ),
        (
            "CHK-ICLAY-IC-NAMED",
            "ICLAY_IC_NAMED",
            "ten named ports sit at their documented TDR positions",
        ),
        ("CHK-ICLAY-IC-IMG", "ICLAY_IC_IMG", "all-ones image after power-on reset and TRST_n"),
        (
            "CHK-ICLAY-IC-RECAP",
            "ICLAY_IC_RECAP",
            "recapture returns the written image, no output moves",
        ),
        (
            "CHK-ICLAY-CAPS-DEF",
            "ICLAY_CAPS_DEF",
            "JTAG_CAPS equals the default-configuration field map",
        ),
        (
            "CHK-ICLAY-CAPS-RO",
            "ICLAY_CAPS_RO",
            "JTAG_CAPS ignores shifted-in bits and is exactly 60 bits",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK-TIMEOUT-PATHS", "bounded JTAG waits with last TAP state"),
    ],
    "smu_jtag_trst_por_reset_test": [
        (
            "CHK-RSTH-POR-ONLY",
            "RSTH_POR_ONLY",
            "powergood_i drop holds the TAP in TLR, IR decodes IDCODE, DR scan returns IDCODE",
        ),
        (
            "CHK-RSTH-TRST-ONLY",
            "RSTH_TRST_ONLY",
            "TRST_n low gives TLR with TCK running at TMS 0, TMS 1 and with TCK stopped",
        ),
        (
            "CHK-RSTH-RST-COMB",
            "RSTH_RST_COMB",
            "either reset alone holds TLR across TMS-low TCKs; first TMS-low after both gives RTI",
        ),
        (
            "CHK-RSTH-RST-RELEASE",
            "RSTH_RST_RELEASE",
            "TLR under TMS high after release, first TMS-low gives RTI, DR scan returns IDCODE",
        ),
        (
            "CHK-RSTH-TLR-IDCODE",
            "RSTH_TLR_IDCODE",
            "TLR loads IDCODE for each of seven prior instructions",
        ),
        (
            "CHK-RSTH-TDO-RST",
            "RSTH_TDO_RST",
            "the (jtag_tdo, jtag_tdo_oen) pair is one pair while TRST_n, power-on reset or both "
            "hold and after the release, with jtag_tdo at 0 and at 1 before; each reset takes "
            "jtag_tdo_oen off its level in Shift-DR",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK-TIMEOUT-PATHS", "bounded JTAG waits with last TAP state"),
    ],
    "smu_jtag_reset_override_test": [
        (
            "CHK-IC-DEFAULT",
            "IC_RESET_DEFAULT",
            "IC_RESET default all-ones, every driven TDO bit of the scan resolvable",
        ),
        (
            "CHK-IC-EXT-STAGED",
            "IC_RESET_EXT_STAGED",
            "EXT control staged low reaches ctrl_n while the override stays off",
        ),
        (
            "CHK-IC-EXT-RELEASE-STAGED",
            "IC_RESET_EXT_RELEASE_STAGED",
            "EXT control staged high reaches ctrl_n while the override stays on",
        ),
        (
            "CHK-IC-DOMAIN",
            "IC_RESET_DOMAIN_EXCL",
            "an applied EXT or SMC cold override is the only bit set across the EXT override "
            "and the whole SMC and SEP override halves",
        ),
        (
            "CHK-IC-SS-SEP-WALK",
            "IC_RESET_SS_SEP_WALK",
            "every SS and SEP port staged, applied, released and cleared, with every "
            "SMC and SEP slice port's override and value following",
        ),
    ],
    "smu_dtp_jtag2axi_address_walk_test": [
        (
            "CHK-J2A-WALK-FABRIC",
            "CHK-J2A-WALK-FABRIC",
            "SMC fabric bridge bytes written at offsets 1-3 read back and land in the word; an "
            "off-map read and its write-back complete, and each arrives one time on the "
            "DTP-to-SMC debug port with its address",
        ),
        (
            "CHK-J2A-WALK-EXTERNAL",
            "CHK-J2A-WALK-EXTERNAL",
            "a write and a read at every address bit of the adopter window arrive at that "
            "offset on the external bus or the eFuse SHIM link",
        ),
        (
            "CHK-J2A-WALK-DTP-CSR",
            "CHK-J2A-WALK-DTP-CSR",
            "a read and its write-back at every address bit of the DTP CSR window arrive at that "
            "offset on the DTP CSR link",
        ),
        (
            "CHK-J2A-WALK-SMC-OTP",
            "CHK-J2A-WALK-SMC-OTP",
            "SMC OTP bridge reads and their write-backs at every address bit arrive with that "
            "address on the DTP-to-OTP link",
        ),
        (
            "CHK-J2A-WALK-SEP-OTP",
            "CHK-J2A-WALK-SEP-OTP",
            "SEP OTP bridge reads and their write-backs at every address bit arrive with that "
            "address on the DTP-to-OTP link",
        ),
        (
            "CHK-J2A-WALK-COLD-RESET",
            "CHK-J2A-WALK-COLD-RESET",
            "a cold reset takes the primary SMC reset low and releases it",
        ),
    ],
    "smu_dtp_jtag2axi_clock_ratio_test": [
        (
            "CHK-J2A-RATIO-CLOCK",
            "CHK-J2A-RATIO-CLOCK",
            "the measured periods of jtag_tck and clk_smu_o equal the drawn periods of the pass",
        ),
        (
            "CHK-J2A-RATIO-ACCESS",
            "CHK-J2A-RATIO-ACCESS",
            "on each bridge and at each clock ratio every write completes with SUCCESS, every "
            "read returns SUCCESS and the word written to its address, and each DMI scan of an "
            "access captures status 0",
        ),
        (
            "CHK-J2A-RATIO-PORT",
            "CHK-J2A-RATIO-PORT",
            "the port of each bridge carries each access one time and nothing else: the "
            "handshake counts on the SMC debug port, the addresses in order on each OTP link",
        ),
        (
            "CHK-J2A-RATIO-STATUS",
            "CHK-J2A-RATIO-STATUS",
            "a scan during a DMI read or write leaves status 3, which stays 3 after the "
            "operation completes until dmireset or op 3 clears it; the write of sbaddress0 "
            "takes effect, and a read of it completes at the settle bound",
        ),
    ],
    "smu_dtp_ptap_ir_walk_test": [
        (
            "CHK-PTAP-STATE-WALK",
            "CHK-PTAP-STATE-WALK",
            "Pause-DR, Exit2-DR, Pause-IR and Exit2-IR reach jtag_ptap_state_o",
        ),
        (
            "CHK-PTAP-IR-DECODE-WALK",
            "CHK-PTAP-IR-DECODE-WALK",
            "each of the 64 IR encodings decodes to its own one-hot bit; TLR loads IDCODE",
        ),
    ],
    "smu_otp_bridges_under_dbg_disable_test": [
        (
            "CHK-OTP-DBG-POSTURE",
            "CHK-OTP-DBG-POSTURE",
            "the SEP shadow image puts the chiplet in a lifecycle state whose posture "
            "disables dbg_disable.smc_jtag2axi, and lc_state carries that state",
        ),
        (
            "CHK-OTP-FABRIC-BLOCKED",
            "CHK-OTP-FABRIC-BLOCKED",
            "with SMC_DMI selected, a non-zero pattern and its complement shifted "
            "through the DMI register come back after exactly 41 bits; then, with the "
            "bridge's PTAP disable input at 1 before and after, a JTAG2AXI read on the "
            "primary TAP moves neither the AW nor the AR handshake count on the DTP -> SMC "
            "debug AXI port, no AWVALID, WVALID or ARVALID is high or X/Z on any clk_smu_i "
            "edge of the window, and the read ends with sberror 2, the error slave's DECERR; "
            "the open-posture control is smu_sep_dbg_gating_test_dev_test",
        ),
        (
            "CHK-OTP-SMC-POLICY-WHILE-BLOCKED",
            "CHK-OTP-SMC-POLICY-WHILE-BLOCKED",
            "in the blocked-fabric PROD_END state an SMC OTP JTAG2AXI read of SMC eFuse MAP "
            "SPARE[0] is refused with 0xBADCAB1E, a write of it is refused, a write of "
            "JTAG_PUBLIC_IDENTITY word 0 is refused, and a read of JTAG_PUBLIC_IDENTITY word 0 "
            "returns SUCCESS with the word the SMC shadow image holds",
        ),
        (
            "CHK-OTP-SEP-POLICY-WHILE-BLOCKED",
            "CHK-OTP-SEP-POLICY-WHILE-BLOCKED",
            "in the same state a SEP OTP JTAG2AXI read of SEP eFuse MAP LC_STATE is refused "
            "with 0xBADCAB1E, a write of MAP SPARE0 is refused, a write of 0x3CA55AC3 to "
            "SEC_DISABLE_TOKEN_I[0] returns SUCCESS, a read of MAP SPARE0 is refused with "
            "0xBADCAB1E, the read back of SEC_DISABLE_TOKEN_I[0] returns SUCCESS with "
            "0x3CA55AC3, and a write of 0 to it returns SUCCESS",
        ),
        (
            "CHK-OTP-SEP-BANK-CTRL-REFUSED",
            "CHK-OTP-SEP-BANK-CTRL-REFUSED",
            "a SEP OTP JTAG2AXI read of the shim window's EFUSE_BANK_INIT_TIME is refused with "
            "0xBADCAB1E and a write of it is refused",
        ),
        (
            "CHK-OTP-DBG-POSTURE-HELD",
            "CHK-OTP-DBG-POSTURE-HELD",
            "dbg_disable.smc_jtag2axi is still asserted after all OTP traffic, so the "
            "answers above are attributable to the blocked-fabric state",
        ),
    ],
    "smu_dtp_jtag2axi_openocd_test": [
        (
            "CHK-J2A-OCD-POSTURE",
            "CHK-J2A-OCD-POSTURE",
            "the TEST_DEV SEP shadow image leaves dbg_disable.smc_jtag2axi at 0, and lc_state "
            "carries that state",
        ),
        (
            "CHK-J2A-OCD-RUNNER",
            "CHK-J2A-OCD-RUNNER",
            "the emulation runner exits 0 after one OpenOCD process on each bridge: the scan "
            "chain, the failed examine, DTMCS, sbcs, and every planned access, the block load and "
            "the block verify included, end as planned",
        ),
        (
            "CHK-J2A-OCD-PORT-COUNT",
            "CHK-J2A-OCD-PORT-COUNT",
            "the AW and AR handshakes on the DTP -> SMC debug port equal the writes and reads that "
            "the runner planned on the fabric bridge",
        ),
        (
            "CHK-J2A-OCD-OTP-SHADOW",
            "CHK-J2A-OCD-OTP-SHADOW",
            "the SMC eFuse SPARE[1] shadow register holds the word that OpenOCD wrote",
        ),
        (
            "CHK-J2A-OCD-IMAGE",
            "CHK-J2A-OCD-IMAGE",
            "SPM holds the image that OpenOCD loaded, read through the external AXI port",
        ),
    ],
    "smu_dtp_jtag2axi_openocd_dbg_disable_test": [
        (
            "CHK-J2A-OCD-POSTURE",
            "CHK-J2A-OCD-POSTURE",
            "the PROD_END SEP shadow image sets dbg_disable.smc_jtag2axi, and lc_state carries "
            "that state",
        ),
        (
            "CHK-J2A-OCD-RUNNER",
            "CHK-J2A-OCD-RUNNER",
            "the emulation runner exits 0 after one OpenOCD process on each bridge: OpenOCD reads "
            "sberror 2 for every access to the disabled fabric bridge and for each OTP access that "
            "the policy refuses, clears it, and reads JTAG_PUBLIC_IDENTITY",
        ),
        (
            "CHK-J2A-OCD-PORT-COUNT",
            "CHK-J2A-OCD-PORT-COUNT",
            "no AW and no AR handshake reaches the DTP -> SMC debug port",
        ),
        (
            "CHK-J2A-OCD-OTP-SHADOW",
            "CHK-J2A-OCD-OTP-SHADOW",
            "the refused OpenOCD write leaves the SMC eFuse SPARE[1] shadow register unchanged",
        ),
    ],
    "smu_otp_vs_fabric_map_race_test": [
        (
            "CHK-OTPFAB-GATE-OPEN",
            "CHK-OTPFAB-GATE-OPEN",
            "the OTP and fabric J2A gates both read 0",
        ),
        (
            "CHK-OTPFAB-B2B-ISSUED",
            "CHK-OTPFAB-B2B-ISSUED",
            "OTP write completed, then the fabric write completed",
        ),
        (
            "CHK-OTPFAB-B2B-COHERENT",
            "CHK-OTPFAB-B2B-COHERENT",
            "OTP-bridge and fabric-bridge readbacks both equal the later (fabric) pattern",
        ),
        ("CHK-OTPFAB-B2B-SHADOW", "CHK-OTPFAB-B2B-SHADOW", "shadow-map word equals that readback"),
        (
            "CHK-OTPFAB-PINGPONG",
            "CHK-OTPFAB-PINGPONG",
            "after the ping-pong writes the word reads the last writer's pattern",
        ),
        ("CHK-RACE-OTP-FAB", "RACE_OTP_FABRIC", "shadow == last writer"),
    ],
    "smu_out_filter_rule_matrix_test": [
        (
            "CHK-OUTRULE-PERMIT-DEFAULT",
            "CHK-OUTRULE-PERMIT-DEFAULT",
            "with every outbound entry at reset the iDMA copy completes with DONE equal to the "
            "launched id, the destination holds the source pattern PS (the D0 the bench placed "
            "there is logged only), the AR handshakes cover exactly the source page and the AW "
            "handshakes exactly the destination page, and with a deny entry over R the write "
            "outside R still moves AW, W and B by one each with the bench responder's OKAY as "
            "the BRESP at the bridge's port into the SMC",
        ),
        (
            "CHK-OUTRULE-WRITE-DENY",
            "CHK-OUTRULE-WRITE-DENY",
            "with write_allowed 0 the JTAG2AXI write to R answers DECERR, as the bridge status "
            "and as the BRESP at the bridge's port into the SMC, the AW, W and B counters keep "
            "their value and the responder byte is unchanged, against the write outside R that "
            "answers SUCCESS with the bench responder's OKAY as the port BRESP, moves AW, W and "
            "B by one each and lands its byte",
        ),
        (
            "CHK-OUTRULE-READ-CHANNEL",
            "CHK-OUTRULE-READ-CHANNEL",
            "with write_allowed 0 and read_allowed 1 the read of R answers SUCCESS with the "
            "bench responder's OKAY as the port RRESP and AR and R by one each and returns the "
            "responder word while the write answers DECERR; with read_allowed 0 the read answers "
            "DECERR, as the bridge status and as the RRESP at the bridge's port into the SMC, and "
            "AR and R keep their value; every refusing entry carries src_id 0",
        ),
        (
            "CHK-OUTRULE-PROT1-PAIR",
            "CHK-OUTRULE-PROT1-PAIR",
            "of the two single-entry write probes the one under allow_ns 1 answers DECERR and "
            "the one under allow_ns 0 SUCCESS, each with its counters, byte and port BRESP "
            "(DECERR refused, OKAY admitted) consistent with the status",
        ),
        (
            "CHK-OUTRULE-DMA-DENY",
            "CHK-OUTRULE-DMA-DENY",
            "with the deny entry over R the second copy leaves the destination at D1 (the "
            "reset-state copy had replaced D0 with PS), the AW and W counters keep their value "
            "and the source reads show the copy ran; the iDMA status, DONE and the polls used are "
            "measured and logged only",
        ),
        (
            "CHK-OUTRULE-GRANULE-END",
            "CHK-OUTRULE-GRANULE-END",
            "with START 0x1001 and END 0x1002 in one 4 KB granule its first and last byte answer "
            "DECERR and the bytes below and above answer SUCCESS; with END raised by one granule "
            "the address equal to END answers DECERR and the next granule SUCCESS, each with "
            "DECERR (refused) or OKAY (admitted) as the BRESP at the bridge's port into the SMC",
        ),
        (
            "CHK-OUTRULE-PRIORITY",
            "CHK-OUTRULE-PRIORITY",
            "a narrow deny at entry 0 inside a broad permit at entry 1 refuses the narrow write "
            "and passes a write elsewhere in the broad range; a narrow permit at entry 0 inside a "
            "broad deny at entry 1 passes the narrow write while the write elsewhere in the broad "
            "range is refused, each with DECERR (refused) or OKAY (admitted) as the BRESP at the "
            "bridge's port into the SMC",
        ),
        (
            "CHK-OUTRULE-SRCID-SWEEP",
            "CHK-OUTRULE-SRCID-SWEEP",
            "of the probes made with the deny entry at src_id 1 to 15 in turn only the one at "
            "src_id 3, the SMC_ID of the direct path, refuses, every probe with counters, byte "
            "and port BRESP consistent with its status",
        ),
        (
            "CHK-OUTRULE-CONFIG-READBACK",
            "CHK-OUTRULE-CONFIG-READBACK",
            "each of the 24 FILTER_CONFIG values written to entries 0 and 1 (3 in S3, 1 in S4, "
            "4 in S7, 16 in S8) reads back over the bridge equal to the value written: "
            "read_allowed, write_allowed, entry_enabled, allow_ns and src_id at more than one "
            "value, allow_burst, data_bus_width, group_id and locked at one value only",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence S1<S2<S3<S4<S5<S6<S7<S8<S9<PASS with strictly increasing stamps, "
            "the pass point two clk_smu_i cycles after S9, an access in each of S2..S8 and the "
            "egress counters sampled: reset-state copy, polarity pair, deny legs, refused copy, "
            "granule, priority, sweep",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every JTAG2AXI poll and iDMA DONE poll has a finite bound, a recorded last state and "
            "no unexpected expiry; the reset-state copy's DONE poll must finish and an expiry of "
            "the refused copy's DONE poll, if it happens, is recorded as the measured outcome; "
            "the JTAG2AXI poll count is not measured",
        ),
    ],
    "smu_periph_ext_window_test": [
        (
            "CHK-PERIPH-EXT-SHIM",
            "CHK-PERIPH-EXT-SHIM",
            "EFUSE_SHIM_CTRL.EFUSE_BANK_INIT_TIME, at the block base the generated SMC "
            "map gives, reads its RDL reset value over the eFuse bank-control AXI-Lite "
            "port, takes a written value and is restored",
        ),
        (
            "CHK-PERIPH-EXT-STRAPS",
            "CHK-PERIPH-EXT-STRAPS",
            "STRAPS_LO and STRAPS_HI at the boot-ROM documented mandatory-region "
            "address both answer SUCCESS",
        ),
        (
            "CHK-PERIPH-EXT-UNMAPPED",
            "CHK-PERIPH-EXT-UNMAPPED",
            "the first word past the straps pair, which no block claims, DECERRs, as the "
            "bridge status and as the RRESP at the bridge's port into the SMC "
            "(DV rule; see the VPLAN specification gap)",
        ),
        (
            "CHK-PERIPH-EXT-APERTURE",
            "CHK-PERIPH-EXT-APERTURE",
            "a REGION_SIZE write that would end the local aperture at the window is ignored: "
            "the CSR and smc_region_size_o keep 16 MiB and the shim read after it stays on-chiplet "
            "with no outbound read, while a control access outside both apertures moves the "
            "outbound read count by one",
        ),
    ],
    "smu_sep_smoke_test": [
        (
            "CHK-SEP-BOOT-ROM",
            "SEP_BOOT_ROM_OK",
            "SEP reset observed asserted then released; first fetch in the boot-ROM window",
        ),
        (
            "CHK-SEP-ICCM",
            "SEP_ICCM_OK",
            "SEP executed in the ICCM range: >=256 retires over >=16 distinct PCs",
        ),
        ("CHK-SEP-DCCM-WRITE", "SEP_DCCM_WRITE_OK", "SEP firmware stored results into DCCM"),
        ("CHK-NONVAC", "CHK-NONVAC", "boot scoreboard verdict with the SMC arm TEST_PASS seen"),
        (
            "CHK-SEP-SMOKE-FW-VERDICT",
            "SEP_FW_VERDICT_PASS_OK",
            "the smoke firmware's DCCM verdict words read TEST_MAGIC0 then TEST_MAGIC_PASS, "
            "each row with the ECC of its data, and held neither before the SEP was released",
        ),
    ],
    "smu_smc_aperture_reset_state_test": [
        (
            "CHK-APRT-BASES",
            "APRT_BASES",
            "GLOBAL_BASE, LOCAL_BASE and REGION_SIZE read their RDL reset values over JTAG2AXI",
        ),
        (
            "CHK-APRT-REGION-PIN",
            "APRT_REGION_PIN",
            "smc_region_size_o carries the REGION_SIZE reset value 0x0100_0000",
        ),
        (
            "CHK-APRT-CLOCK-GATES",
            "APRT_CLOCK_GATES",
            "the five peripheral cg_en bits read 0 and cg_hysteresis reads its reset value",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A waits with last state"),
    ],
    "smu_smc_base_config_state_test": [
        (
            "CHK-BOOT-BASECFG-APERTURE",
            "BOOT_BASECFG_APERTURE",
            "GLOBAL_BASE, LOCAL_BASE and the REGION_SIZE size field read their RDL reset values",
        ),
        (
            "CHK-BOOT-BASECFG-REGION-PORT",
            "BOOT_BASECFG_REGION_PORT",
            "smc_region_size_o equals 0x0100_0000 and the REGION_SIZE value read over JTAG2AXI",
        ),
        (
            "CHK-BOOT-BASECFG-CG-HANG",
            "BOOT_BASECFG_CG_HANG",
            "CLOCK_GATE_CONTROL, the three hang-detector controls and the three thresholds "
            "read their RDL reset values",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A waits with last state"),
    ],
    "smu_smc_boundary_io_test": [
        (
            "CHK-SMU-NDMRESET-REQ",
            "CHK-SMU-NDMRESET-REQ",
            "NDMRESET_CLUSTER_COUNT reads within the 1..32 clusters ndm_reset.rdl allows "
            "and NDM_RESET.NDMRESET_REQUEST mirrors smc_ndmreset_request_i over that "
            "many lanes for two patterns and follows it back to zero",
        ),
        (
            "CHK-SMU-NDMRESET-PROC",
            "CHK-SMU-NDMRESET-PROC",
            "smc_ndmreset_process_o carries NDMRESET_PROCESS[NDMRESET_CLUSTER_COUNT-1:0], "
            "including the all-ones write that pins the port width to the reported count",
        ),
        (
            "CHK-SMU-EXT-IRQ-PULSE",
            "CHK-SMU-EXT-IRQ-PULSE",
            "a lane-0 pulse that spans no clk_smu_i rising edge never appears on "
            "cpu_interrupts_o[0]; a pulse sampled by four edges appears 3 to 4 edges after the "
            "pin rose as one contiguous run of four and clears with the pin",
        ),
        (
            "CHK-SMU-EXT-IRQ",
            "CHK-SMU-EXT-IRQ",
            "smc_ext_interrupts_i lanes appear bit for bit on cpu_interrupts_o[31:0], the "
            "external-interrupt slice of the SMC CPU interrupt vector map, and the level "
            "inputs release with the pins; PLIC pending state is not observed",
        ),
        (
            "CHK-SMU-SS-CONFIG",
            "CHK-SMU-SS-CONFIG",
            "ss_config_o carries RESET_UNIT.SS_CONFIG with SS_CONFIG_LOCK open, and clears with it",
        ),
        (
            "CHK-SMU-SYNC-IRQ",
            "CHK-SMU-SYNC-IRQ",
            "sync_irq_o is RESET_UNIT.SYNC_REG.sync, set and cleared",
        ),
        (
            "CHK-SMU-ISOLATE-REQ",
            "CHK-SMU-ISOLATE-REQ",
            "isolate_req_o carries the ISOLATE_REQ_REG software term",
        ),
        (
            "CHK-SMU-DFT-ABORT",
            "CHK-SMU-DFT-ABORT",
            "mem_repair_abort_i and mbist_abort_i reach DFX_CTRL.STATUS_SMU and "
            "the fields hold after both pins are released",
        ),
        (
            "CHK-SMU-FLR-ISOLATE",
            "CHK-SMU-FLR-ISOLATE",
            "a isolate_sequence_trigger_i rising edge sets ISOLATE_REQ_SMC_REG, which "
            "raises isolate_req_o through ISOLATE_REQ_SMCEN_REG and "
            "skip_mem_repair_o; the latch holds when the pin drops and only a "
            "software write releases both",
        ),
        (
            "CHK-SMU-SS-RESET-COMPLETE",
            "CHK-SMU-SS-RESET-COMPLETE",
            "RESET_UNIT.SS_RESET_COMPLETE mirrors ss_reset_complete_i lane for lane over "
            "three patterns and returns to all-ones with the pins released",
        ),
        (
            "CHK-SMU-CHIPLET-STRAP",
            "CHK-SMU-CHIPLET-STRAP",
            "CPU_CTRL.SMC_ATTRIBUTES.chiplet_is_primary follows chiplet_is_primary_i low "
            "and back to set",
        ),
    ],
    "smu_isolation_retention_test": [
        (
            "CHK-ISO-RETAIN-S1",
            "ISO_RETAIN_S1",
            "ISOLATE_REQ_REG, PINEN, SMC and SMCEN read their programmed values after a cool reset",
        ),
        (
            "CHK-ISO-RETAIN-S2",
            "ISO_RETAIN_S2",
            "ISOLATE_REQ_REG, SMC and SMCEN read 0 after a cold reset with GPIO 53 low",
        ),
        (
            "CHK-ISO-RETAIN-S3",
            "ISO_RETAIN_S3",
            "ISOLATE_REQ_PINEN_REG reads 0 after a cold reset with GPIO 53 low and keeps its "
            "value after one with GPIO 53 high",
        ),
        (
            "CHK-ISO-RETAIN-S4",
            "ISO_RETAIN_S4",
            "both FLR counters keep 5 and 7 across a cool reset and read 0 after a cold reset",
        ),
    ],
    "smu_ndm_reset_handshake_test": [
        (
            "CHK-NDM-REQUEST-S1",
            "NDM_REQUEST_S1",
            "NDMRESET_REQUEST follows request pin 0 and pin 3 high and low",
        ),
        (
            "CHK-NDM-REQUEST-S2",
            "NDM_REQUEST_S2",
            "NDMRESET_REQUEST reads 0xF with all four request pins high",
        ),
        ("CHK-NDM-REQUEST-S3", "NDM_REQUEST_S3", "NDMRESET_CLUSTER_COUNT reads 4"),
        (
            "CHK-NDM-REQUEST-S4",
            "NDM_REQUEST_S4",
            "rst_cold_n_o and obs_smc_rst_n_o read 0 while rst_cold_ni is held low; "
            "NDMRESET_REQUEST reads 0 with all request pins low after that cold reset and "
            "follows request pin 0 high again",
        ),
        (
            "CHK-NDM-PROCESS-S1",
            "NDM_PROCESS_S1",
            "NDMRESET_PROCESS bit 0 and bit 3 drive only their own process lane",
        ),
        (
            "CHK-NDM-PROCESS-S2",
            "NDM_PROCESS_S2",
            "NDMRESET_PROCESS stores 32 bits and only bits 3:0 reach the port",
        ),
        (
            "CHK-NDM-PROCESS-S3",
            "NDM_PROCESS_S3",
            "rst_cold_n_o and obs_smc_rst_n_o read 0 while rst_cold_ni is held low; "
            "NDMRESET_PROCESS and the process port read 0 after that cold reset",
        ),
    ],
    "smu_remap_cfg_register_map_test": [
        (
            "CHK-ALIAS-REGS-RESET",
            "ALIAS_REGS_RESET",
            "all 24 alias REGION_START/END/ATTRS registers read 0 before any write",
        ),
        (
            "CHK-OREMAP-REGS-RESET",
            "OREMAP_REGS_RESET",
            "all 16 output remap REGION_ATTRS registers read 0 before any write",
        ),
        (
            "CHK-ALIAS-REGS-PLACEMENT",
            "ALIAS_REGS_PLACEMENT",
            "unique alias register values read back at their own address only",
        ),
        (
            "CHK-OREMAP-REGS-PLACEMENT",
            "OREMAP_REGS_PLACEMENT",
            "unique output remap offsets read back at their own address only",
        ),
        (
            "CHK-ALIAS-REGS-MASKS",
            "ALIAS_REGS_MASKS",
            "alias start, end, offset, cacheable and valid bits store and read back",
        ),
        (
            "CHK-OREMAP-REGS-MASKS",
            "OREMAP_REGS_MASKS",
            "output remap offset[55:0] and valid[63] store and read back",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "every bounded AXI wait site completed its declared access count",
        ),
    ],
    "smu_reset_csr_access_test": [
        (
            "CHK-CSR-RESET-VALUES-S2",
            "CSR_RESET_VALUES_S2",
            "isolation registers and both FLR counters read 0 after the bring-up cold reset",
        ),
        (
            "CHK-CSR-RESET-VALUES-S3",
            "CSR_RESET_VALUES_S3",
            "NDMRESET_REQUEST and NDMRESET_PROCESS read 0 and NDMRESET_CLUSTER_COUNT reads 4",
        ),
        (
            "CHK-CSR-RESET-VALUES-S4",
            "CSR_RESET_VALUES_S4",
            "SYNC_REG reads 0 and ISOLATE_REQ_VIS reads the pin level on bit 0 and cool_reset_cause 0, "
            "none, before any cool reset",
        ),
        (
            "CHK-CSR-ACCESS-S1",
            "CSR_ACCESS_S1",
            "random data reads back masked from SS_CONFIG, SS_WARM_RESET_N, NDMRESET_PROCESS "
            "and the FLR counter",
        ),
        (
            "CHK-CSR-ACCESS-S2",
            "CSR_ACCESS_S2",
            "read-only registers keep their value after a write of all ones",
        ),
        (
            "CHK-CSR-ACCESS-S3",
            "CSR_ACCESS_S3",
            "defined reset-unit registers keep their value across accesses to unmapped offsets",
        ),
        (
            "CHK-SYNC-IRQ-S1",
            "SYNC_IRQ_S1",
            "sync_irq_o follows SYNC_REG.sync written 1 then 0",
        ),
        (
            "CHK-SYNC-IRQ-S2",
            "SYNC_IRQ_S2",
            "SYNC_REG and sync_irq_o read 0 after a primary reset",
        ),
    ],
    "smu_dtp_sysreset_stop_clks_test": [
        (
            "CHK-DTP-SYSRESET-S1",
            "DTP_SYSRESET_S1",
            "dtp_stop_clks_o reads 1 with jtag_clock_stop set and 0 on every clk_smu_i edge "
            "inside the primary reset",
        ),
        (
            "CHK-DTP-SYSRESET-S2",
            "DTP_SYSRESET_S2",
            "dtp_stop_clks_o first reads 1 on the third clk_smu_i edge after the primary reset "
            "releases",
        ),
    ],
    "smu_smc_cold_boot_release_order_test": [
        (
            "CHK-BOOT-PG-HOLD",
            "BOOT_PG_HOLD",
            "with powergood_i low and rst_cold_ni high for 600 clk_ref the stable power-good "
            "and the stable cold reset read 0 at every sample",
        ),
        (
            "CHK-BOOT-PG-STRETCH",
            "BOOT_PG_STRETCH",
            "the stable power-good reads 0 for the first 32 clk_ref after powergood_i rises "
            "and rises once",
        ),
        (
            "CHK-BOOT-COLD-HELD",
            "BOOT_COLD_HELD",
            "the stable cold reset reads 0 at every sample from its assertion (after the "
            "32-sample de-glitch) while rst_cold_ni is low, and stays 0 through the extension "
            "window after the first release request",
        ),
        (
            "CHK-BOOT-COLD-EXT",
            "BOOT_COLD_EXT",
            "the stable cold reset reads 0 for the first 255 clk_ref after the later of the "
            "powergood_i and rst_cold_ni rises",
        ),
        (
            "CHK-BOOT-COLD-REASSERT",
            "BOOT_COLD_REASSERT",
            "a 64-clk_ref rst_cold_ni pulse inside the extension: the stable cold reset stays "
            "0 from the first release request through the pulse, and rises within the bound "
            "and no earlier than 255 clk_ref after the later release",
        ),
        (
            "CHK-BOOT-PRIM-SMC-ORDER",
            "BOOT_PRIM_SMC_ORDER",
            "rst_primary_smc_clk_n_o reads 0 at every sample while the cold reset is asserted",
        ),
        (
            "CHK-BOOT-PRIM-REF-ORDER",
            "BOOT_PRIM_REF_ORDER",
            "rst_primary_ref_clk_no reads 0 at every sample while the cold reset is asserted "
            "and at every clk_ref sample where the stable cold reset reads 0",
        ),
        (
            "CHK-BOOT-PRIM-EDGE",
            "BOOT_PRIM_EDGE",
            "each primary reset has one 0 to 1 edge per boot on its destination clock and "
            "does not read 0 afterwards",
        ),
        (
            "CHK-BOOT-COLD-TO-PRIMARY",
            "BOOT_COLD_TO_PRIMARY",
            "each primary reset rises within its bounded wait and reads 1 at the end of each boot",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded reset-pin waits with last state"),
    ],
    "smu_cold_reset_pin_timing_test": [
        (
            "CHK-SMU-COLD-PIN-DEGLITCH",
            "CHK-SMU-COLD-PIN-DEGLITCH",
            "a pinned 31 clk_ref rst_cold_ni low pulse driven right after a clk_ref edge and a "
            "seed-drawn 1 to 31 clk_ref pulse, each read back low on the pin for exactly its "
            "width, leave the stable cold reset and the SMC "
            "primary reset at 1 on every clk_ref sample during the pulse and the 128 after it; "
            "a hold of a seed-drawn 32 to 94 clk_ref past the assertion asserts the stable cold "
            "reset 32 to 33 clk_ref after the pin fell and the primary reset on that sample or "
            "the next, keeps the stable reset low through the hold, and both return after the "
            "release",
        ),
        (
            "CHK-SMU-COLD-NO-PROPAGATE-CLKSTOP",
            "CHK-SMU-COLD-NO-PROPAGATE-CLKSTOP",
            "with clk_ref_i held and rst_cold_ni read low on every one of more clk_smu_i cycles "
            "than four de-glitch windows, the stable cold reset and the SMC primary reset read 1 "
            "on every "
            "clk_smu_i sample with no clk_ref edge seen; after the clock restarts the stable "
            "cold reset falls 32 to 33 clk_ref later and both return after the release",
        ),
    ],
    "smu_smc_cool_reset_pin_test": [
        (
            "CHK-SMU-COOL-PIN-DEGLITCH",
            "CHK-SMU-COOL-PIN-DEGLITCH",
            "a pinned 31 clk_ref rst_cool_n_from_pin_i pulse driven right after a clk_ref edge, as "
            "the hold is, on every seed (31 low samples, so a 31-sample de-glitcher fails), and a "
            "seed-drawn 1 to 31 clk_ref pulse each leave the SMC primary reset released, during "
            "the pulse and the 128 clk_ref after it",
        ),
        (
            "CHK-SMU-COOL-PIN-RESET",
            "CHK-SMU-COOL-PIN-RESET",
            "rst_cool_n_from_pin_i, held low until a seed-drawn 32 to 94 clk_ref past the "
            "observed assertion, asserts the SMC primary reset no earlier than 32 and no later "
            "than 33 clk_ref, the de-glitcher's 32 samples plus the "
            "obs_smc_rst_n_o observation, holds it on every clk_ref sample through the hold, is "
            "still asserted when the pin releases, and the SMC leaves reset after the pin releases",
        ),
        (
            "CHK-SMU-DFT-DONE-STATUS",
            "CHK-SMU-DFT-DONE-STATUS",
            "DFX_CTRL.STATUS_SMU reads mem_repair_done, mem_repair_success, mbist_done and "
            "mbist_pass clear after a primary reset with the straps low; each pair sets when "
            "its straps rise and holds when they drop again",
        ),
    ],
    "smu_smc_cpu_ctrl_boot_state_test": [
        (
            "CHK-BOOT-SCRATCH0-RESET",
            "BOOT_SCRATCH0_RESET",
            "SCRATCH[0] bits[31:0] read 0 after boot over JTAG2AXI",
        ),
        (
            "CHK-BOOT-RESET-VECTORS",
            "BOOT_RESET_VECTORS",
            "RESET_VECTOR[0..3] each read 0xC004_0000",
        ),
        (
            "CHK-BOOT-RESET-CTRL-VALUES",
            "BOOT_RESET_CTRL_VALUES",
            "RESET_CTRL, CORE_RESET_PULSE_COUNT and RESET_TIMEOUT read their RDL reset values",
        ),
        (
            "CHK-BOOT-WDT-TIMEOUT-RESET",
            "BOOT_WDT_TIMEOUT_RESET",
            "WDT_TIMEOUT reads 0x4000 and WDT_TIMEOUT_RESET reads 0",
        ),
        (
            "CHK-BOOT-SCRATCH-1-15",
            "BOOT_SCRATCH_1_15",
            "SCRATCH[1..15] bits[31:0] read 0, upper words logged",
        ),
        (
            "CHK-BOOT-ATTRIBUTES",
            "BOOT_ATTRIBUTES",
            "SMC_ATTRIBUTES cores, sram_size, mailboxes, mailbox depth, ext interrupts and the "
            "primary strap decode to their documented values",
        ),
        (
            "CHK-BOOT-DUMMY-ROM",
            "BOOT_DUMMY_ROM",
            "DUMMY_ROM_0..3 read their words and DUMMY_ROM_NULL[0..3] read 0",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A waits with last state"),
    ],
    "smu_smc_dtp_jtag2axi_smoke_test": [
        (
            "CHK-JTAG2AXI-SMOKE-JTAG-READY",
            "CHK-JTAG2AXI-SMOKE-JTAG-READY",
            "PTAP IDCODE reads the default DTP IDCODE after the TAP reset",
        ),
        (
            "CHK-JTAG2AXI-SMOKE-GATE-OPEN",
            "CHK-JTAG2AXI-SMOKE-GATE-OPEN",
            "the SMC J2A gate reads 0 and SMC_DTMCS reads the expected DTMCS value",
        ),
        ("CHK-JTAG2AXI-SMOKE-SCRATCH", "CHK-JTAG2AXI-SMOKE-SCRATCH", "J2A scratch write/readback"),
        (
            "CHK-JTAG2AXI-SMOKE-SPM",
            "CHK-JTAG2AXI-SMOKE-SPM",
            "64-bit write and readback of the SPM base word, data equal, with a decoy word written "
            "to the second SPM doubleword before the read and read back after it",
        ),
    ],
    "smu_smc_mailbox_aperture_layout_test": [
        (
            "CHK-MBX-OFFSET-MAP",
            "MBX_OFFSET_MAP",
            "ten offsets of outbound mailbox 0 answer as distinct registers, the empty READ_DATA "
            "read answering 0xFEEDDEAD with SLVERR on the bridge port, WIRQT and IRQEN read back",
        ),
        (
            "CHK-MBX-STRIDE-WIRQT",
            "MBX_STRIDE_WIRQT",
            "WIRQT of mailbox 0, 1 and 31 at the 0x1000 stride is independent",
        ),
        (
            "CHK-MBX-IRQEN-INDEP",
            "MBX_IRQEN_INDEP",
            "IRQEN of mailbox 0, 1 and 31 is independent",
        ),
        (
            "CHK-MBX-INBOUND-INDEP",
            "MBX_INBOUND_INDEP",
            "inbound aperture of pair 0 at +0x800 is independent of the outbound aperture",
        ),
        (
            "CHK-MBX-SMC-ATTRIBUTES",
            "MBX_SMC_ATTRIBUTES",
            "SMC_ATTRIBUTES reports 32 mailboxes of depth 2",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A waits with last state"),
    ],
    "smu_smc_mailbox_int_test": [
        (
            "CHK-SMC-MBX-IRQ-EXT-S2",
            "CHK-SMC-MBX-IRQ-EXT-S2",
            "DUT port smc_ext_mailbox_interrupts_o is NUM_MAILBOXES=32 wide; "
            "mailbox 0 / 31 IRQs move bits 0 / 31",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK-TIMEOUT-PATHS", "bounded waits with last-state"),
        ("CHK-NONVAC", "CHK-NONVAC", "ordered fence S1<S2<S3<S4<PASS"),
    ],
    "smu_smc_mailbox_sanity_test": [
        (
            "CHK-MBX-JTAG-READY",
            "CHK-MBX-JTAG-READY",
            "PTAP IDCODE reads the default DTP IDCODE and the SMC J2A gate reads 0",
        ),
        (
            "CHK-MBX-STATUS",
            "CHK-MBX-STATUS",
            "outbound-0 STATUS reads idle (EMPTY set, FULL and thresholds clear)",
        ),
        ("CHK-MBX-ERR-FLAGS", "CHK-MBX-ERR-FLAGS", "outbound-0 ERROR_FLAGS reads 0"),
        (
            "CHK-MBX-IRQEN",
            "SMC_MBX_CSR_OK",
            "outbound-0 IRQEN write/readback; in the cocotb view the read-back has exactly one R "
            "handshake and RRESP OKAY at the bridge's port into the SMC and follows a compare of "
            "STATUS at its idle value, which carries no mapped evidence token (the scoreboard "
            "logs only a token derived from that compare's own name)",
        ),
        (
            "CHK-MBX-IRQEN-CLR",
            "CHK-MBX-IRQEN-CLR",
            "outbound-0 IRQEN reads 0 after the clear; in the cocotb view the read-back has "
            "exactly one R handshake and RRESP OKAY at the bridge's port into the SMC and "
            "follows a compare of STATUS at its idle value, which carries no mapped evidence "
            "token (the scoreboard logs only a token derived from that compare's own name)",
        ),
    ],
    "smu_smc_mailbox_status_error_test": [
        (
            "CHK-MBX-ERR-READ-EMPTY",
            "MBX_ERR_READ_EMPTY",
            "empty READ_DATA read is SLVERR on the bridge port (bridge status J2A_STATUS_DECERR) "
            "with 0xFEEDDEAD, ERROR_FLAGS 0x1, IRQS bit 2 set",
        ),
        (
            "CHK-MBX-STATUS-LEVELS",
            "MBX_STATUS_LEVELS",
            "STATUS reads 0x5 after the first and 0x7 after the second seed-drawn push word "
            "(depth 2), STATUS read after each of the first two pushes; the two words read "
            "back through the pair-0 inbound aperture's READ_DATA equal the drawn words, a "
            "third inbound READ_DATA read is SLVERR on the bridge port with 0xFEEDDEAD, and the "
            "refill completes with SUCCESS with STATUS 0x7 again",
        ),
        (
            "CHK-MBX-ERR-WRITE-FULL",
            "MBX_ERR_WRITE_FULL",
            "the seed-drawn third word written to the full FIFO is SLVERR on the bridge port, "
            "ERROR_FLAGS 0x2, IRQS bit 2 set, STATUS 0x7",
        ),
        (
            "CHK-MBX-ERR-CLEAR-ON-READ",
            "MBX_ERR_CLEAR_ON_READ",
            "second ERROR_FLAGS read is 0 while IRQS bit 2 stays set",
        ),
        (
            "CHK-MBX-ERR-IRQ-ACK",
            "MBX_ERR_IRQ_ACK",
            "IRQEN.eirq raises lane 0, IRQS write-one acknowledge clears bit 2 and drops lane 0",
        ),
        (
            "CHK-MBX-STATUS-FLUSH",
            "MBX_STATUS_FLUSH",
            "wflush leaves STATUS 0x1 and the latched IRQS bit 0 set",
        ),
        (
            "CHK-MBX-RO-WRITES",
            "MBX_RO_WRITES",
            "writes to STATUS, READ_DATA, ERROR_FLAGS and IRQP are SLVERR on the bridge port and "
            "change nothing",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A and lane-0 waits with last state"),
    ],
    "smu_smc_mailbox_threshold_lane_test": [
        (
            "CHK-MBX-WT-LATCH-GATED",
            "MBX_WT_LATCH_GATED",
            "with IRQEN 0 and one word queued IRQS bit 0 and STATUS bit 2 read 1, lane 0 stays low",
        ),
        (
            "CHK-MBX-IRQP-GATING",
            "MBX_IRQP_GATING",
            "IRQP reads 0 with IRQEN 0 and 1 after IRQEN is set, lane 0 rises",
        ),
        (
            "CHK-MBX-WT-ENABLE-DROP",
            "MBX_WT_ENABLE_DROP",
            "clearing IRQEN drops lane 0 while STATUS bit 2 stays 1",
        ),
        (
            "CHK-MBX-WT-ACK-BASELINE",
            "MBX_WT_ACK_BASELINE",
            "flush empties STATUS, IRQS stays latched until the write-one acknowledge drops lane 0",
        ),
        (
            "CHK-MBX-WT-CLAMP",
            "MBX_WT_CLAMP",
            "WIRQT 5 clamps to depth - 1: one word no IRQ, two words raise lane 0",
        ),
        (
            "CHK-MBX-WT-REASSERT-LOG",
            "MBX_WT_REASSERT_LOG",
            "acknowledge with occupancy above WIRQT observed and logged, STATUS bit 2 stays 1",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A and lane-0 waits with last state"),
    ],
    "smu_smc_reset_ctrl_test": [
        ("CHK-RST-PRIMARY", "RST_PRIMARY_SMC_1", "SMC primary reset released"),
        ("CHK-RST-COLD-STABLE", "RST_COLD_STABLE_1", "cold stable released"),
    ],
    "smu_smc_reset_unit_state_test": [
        (
            "CHK-BOOT-RSTUNIT-CONFIG",
            "BOOT_RSTUNIT_CONFIG",
            "SS_CONFIG, locks, cold reset and force read 0 and SS_WARM_RESET_N reads all ones",
        ),
        (
            "CHK-BOOT-RSTUNIT-HOLDS",
            "BOOT_RSTUNIT_HOLDS",
            "the four hold registers read their RDL reset value 0",
        ),
        (
            "CHK-BOOT-RSTUNIT-ISOLATION",
            "BOOT_RSTUNIT_ISOLATION",
            "the four isolation registers, the two FLR counter registers and SYNC_REG read their "
            "RDL reset value 0",
        ),
        (
            "CHK-BOOT-RSTUNIT-VIS",
            "BOOT_RSTUNIT_VIS",
            "ISOLATE_REQ_VIS cool_reset_cause reads its RDL reset value 0, none; bit 0 reads the idle pin "
            "level 0, which differs from the RDL reset value 1 of this hardware-written field; "
            "logged, not compared",
        ),
        (
            "CHK-BOOT-RSTUNIT-IDLE-OUTPUTS",
            "BOOT_RSTUNIT_IDLE_OUTPUTS",
            "isolate_req_o, skip_mem_repair_o and sync_irq_o are 0 with the pins idle",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A waits with last state"),
    ],
    "smu_smc_gpio_pad_output_test": [
        (
            "CHK-SMU-LANE-GPIO-OUT",
            "CHK-SMU-LANE-GPIO-OUT",
            "every pad driven from its own DATA_CTRL with a per-pad code follows CORE2PAD and "
            "loops it back to its own gpio_interrupt_o lane, and transmit alone drives the pad "
            "with that lane low",
        ),
    ],
    # The CHK-SEP-DMI-* compares of the debug-module bring-up run in this leaf as setup guards
    # and are left unmapped here on purpose; their rows belong to the leaves that claim them.
    "smu_smc_gpio_spi_pad_ownership_test": [
        (
            "CHK-DBG-GPIO-SPI-PRE-OWNED",
            "DBG_GPIO_SPI_PRE_OWNED",
            "with the SPI host outputs off pad 8 reads lsio_enable 1 and level 0 and keeps 0 "
            "under core2pad 1 and 0, and its DATA_CTRL software fields read 0 at the start and "
            "after the write-back",
        ),
        (
            "CHK-DBG-GPIO-SPI-HOST-CS",
            "DBG_GPIO_SPI_HOST_CS",
            "pad 8 reads 0 before the SPI host CONTROL writes, stays 0 after the write of SPIEN "
            "alone and reads 1 after the write of SPIEN and OUTPUT_EN, with CONTROL read back "
            "after each; pads 4-7, 10 and 54 read 0 before the first write and after the second",
        ),
        (
            "CHK-DBG-GPIO-SPI-OWNED",
            "DBG_GPIO_SPI_OWNED",
            "with the SPI host outputs on pads 0-3, 8 and 9 read lsio_enable 1, pad 8 reads 1 and "
            "the others 0, and each keeps its level under core2pad 1 and 0",
        ),
        (
            "CHK-DBG-GPIO-SPI-DISABLE",
            "DBG_GPIO_SPI_DISABLE",
            "with the SPI host outputs on, lsio_disable clears lsio_enable on pads 0, 8 and 9 "
            "and the pad follows core2pad: 0 on pad 8 against the chip select at 1, 1 on pad 9 "
            "against the clock at 0",
        ),
        (
            "CHK-DBG-GPIO-SPI-HOST-OFF",
            "DBG_GPIO_SPI_HOST_OFF",
            "with DATA_CTRL of pads 0, 8 and 9 cleared lsio_enable reads 1 again and pad 8 reads "
            "1; after the write of SPIEN alone that clears OUTPUT_EN, CONTROL reads SPIEN 1 and "
            "OUTPUT_EN 0 and pad 8 reads 0",
        ),
        (
            "CHK-DBG-GPIO-SPI-DISABLE-HOST-OFF",
            "DBG_GPIO_SPI_DISABLE_HOST_OFF",
            "with the SPI host outputs off, lsio_disable clears lsio_enable on pads 0, 8 and 9 "
            "and the pad follows core2pad with the host's output enables released",
        ),
        (
            "CHK-DBG-GPIO-SPI-UNDRIVEN",
            "DBG_GPIO_SPI_UNDRIVEN",
            "with lsio_disable clear a transmit write leaves pads 4-7, 10 and 54 at their level "
            "and a receive write raises no interrupt; with it set the same writes do both",
        ),
        (
            "CHK-DBG-GPIO-SPI-PRIORITY",
            "DBG_GPIO_SPI_PRIORITY",
            "with the SPI host outputs on, the same register write is ignored with lsio_disable "
            "clear and obeyed with it set",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A/AXI/settle waits with last state"),
        ("CHK-NONVAC", "CHK-NONVAC", "ordered sim-time fence S1<S1A<S1B<...<S6<PASS"),
    ],
    "smu_smc_gpio_access_filter_test": [
        (
            "CHK-DBG-GPIO-FILTER-RESET",
            "DBG_GPIO_FILTER_RESET",
            "ACCESS_FILTER of pad 11 reads its reset value and AxPROT 0 and 7 are admitted "
            "with both filters disabled",
        ),
        (
            "CHK-DBG-GPIO-FILTER-WRITE",
            "DBG_GPIO_FILTER_WRITE",
            "with write_filter_enable set only AWPROT equal to awprot_requirement is admitted "
            "and the other seven values are refused without changing the pad",
        ),
        (
            "CHK-DBG-GPIO-FILTER-READ",
            "DBG_GPIO_FILTER_READ",
            "with read_filter_enable set only ARPROT equal to arprot_requirement returns the "
            "DATA_CTRL value and the other seven values are refused",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A/AXI/settle waits with last state"),
        ("CHK-NONVAC", "CHK-NONVAC", "ordered sim-time fence S1<...<S5<PASS"),
    ],
    "smu_smc_boundary_lane_sweep_test": [
        (
            "CHK-SMU-LANE-EXT-IRQ",
            "CHK-SMU-LANE-EXT-IRQ",
            "all 256 smc_ext_interrupts_i lanes appear bit for bit on the "
            "external-interrupt slice of cpu_interrupts_o for all-ones, all-zeros "
            "and both alternating patterns, and every lane is observed both high "
            "and low",
        ),
        (
            "CHK-SMU-LANE-ISOLATE-REQ",
            "CHK-SMU-LANE-ISOLATE-REQ",
            "isolate_req_o carries the RESET_UNIT.ISOLATE_REQ_REG software term on "
            "all 32 lanes, each lane observed set and cleared against the CSR "
            "read-back",
        ),
        (
            "CHK-SMU-LANE-SS-CONFIG",
            "CHK-SMU-LANE-SS-CONFIG",
            "with SS_CONFIG_LOCK read open, ss_config_o carries RESET_UNIT.SS_CONFIG "
            "on all 32 lanes for all-ones, both alternating patterns and the RDL "
            "reset value it is restored to",
        ),
        (
            "CHK-SMU-LANE-UART-IRQ",
            "CHK-SMU-LANE-UART-IRQ",
            "each of the four UART instances raises uart_interrupt_o on its own lane "
            "from IER.ETBEI, reports the transmitter-holding-register-empty code in "
            "IIR, and retires that lane on the IIR read",
        ),
    ],
    "smu_smc_boundary_lane_sweep_mbx_test": [
        (
            "CHK-SMU-LANE-MBX-IRQ",
            "CHK-SMU-LANE-MBX-IRQ",
            "each of the 32 outbound mailboxes raises its own "
            "smc_ext_mailbox_interrupts_o bit through IRQEN.WTIRQ and an outbound "
            "push, and clearing IRQEN retires that bit alone",
        ),
    ],
    "smu_smc_boundary_lane_sweep_gpio_lo_test": [
        (
            "CHK-SMU-LANE-GPIO",
            "CHK-SMU-LANE-GPIO",
            "with the lower half of the GPIO pads (pads 0 to 33 of 67) taken from their LSIO "
            "owners and armed as active-high levels, driving that half raises "
            "exactly its gpio_interrupt_o lanes and sets DATA_CTRL.PAD2CORE on each "
            "of its interfaces, each bit pattern of the pads' index in the half and its "
            "complement raises exactly the driven pads' gpio_interrupt_o lanes, and both "
            "follow the pads back down",
        ),
    ],
    "smu_smc_boundary_lane_sweep_gpio_hi_test": [
        (
            "CHK-SMU-LANE-GPIO",
            "CHK-SMU-LANE-GPIO",
            "with the upper half of the GPIO pads (pads 34 to 66 of 67) taken from their LSIO "
            "owners and armed as active-high levels, driving that half raises "
            "exactly its gpio_interrupt_o lanes and sets DATA_CTRL.PAD2CORE on each "
            "of its interfaces, each bit pattern of the pads' index in the half and its "
            "complement raises exactly the driven pads' gpio_interrupt_o lanes, and both "
            "follow the pads back down",
        ),
    ],
    "smu_smc_boundary_lane_sweep_i2c_i3c_test": [
        (
            "CHK-SMU-LANE-I2C-IRQ",
            "CHK-SMU-LANE-I2C-IRQ",
            "with the I2C clock gate read open, each of the three I2C instances raises "
            "i2c_interrupt_o on its own lane from an enabled INTR_TEST.CMD_COMPLETE and "
            "retires that lane on the INTR_STATE write-1-to-clear",
        ),
        (
            "CHK-SMU-LANE-I3C-IRQ",
            "CHK-SMU-LANE-I3C-IRQ",
            "with the I3C clock gate read open, each of the six I3C instances raises "
            "i3c_interrupt_o on its own lane from PIO_INTR_FORCE.RESP_READY_FORCE with the "
            "response-ready status and signal enables set, and retires that lane when the "
            "force is cleared",
        ),
    ],
    "smu_smc_peripheral_irq_test": [
        (
            "CHK-SMU-GPIO-IRQ",
            "CHK-SMU-GPIO-IRQ",
            "GPIO pin 0 taken from its LSIO owner and armed as an active-high "
            "level: driving the pad raises gpio_interrupt_o[0] and "
            "DATA_CTRL.PAD2CORE with no other lane moving, and both release "
            "with the pad",
        ),
        (
            "CHK-SMU-UART-IRQ",
            "CHK-SMU-UART-IRQ",
            "with the UART clock gate read open, enabling IER.ETBEI raises "
            "uart_interrupt_o[0] alone, IIR reports pending with the INTERRUPT_ID "
            "code the UART RDL assigns to Transmitter Holding Register Empty, and "
            "the IIR read retires it",
        ),
    ],
    "smu_secure_tm_real_sense_window_test": [
        (
            "CHK-SEP-SECURE-TM-CLEAR-REAL",
            "SEP_SECURE_TM_CLEAR_REAL",
            "secure_tm_o latches 1 in leg 1, reads 0 under the second cold reset and stays 0 "
            "from release to the real done rise",
        ),
        (
            "CHK-SEP-SECURE-TM-NO-EARLY-FOLLOW",
            "SEP_SECURE_TM_NO_EARLY_FOLLOW",
            "a strap pulse between two seed-drawn response strobe counts below 255 and the strap "
            "at 0 after done leave secure_tm_o at 0",
        ),
        (
            "CHK-SEP-SECURE-TM-EARLY-CLEAR",
            "SEP_SECURE_TM_EARLY_CLEAR",
            "four more cold resets, each with a strap pulse that ends before the first early "
            "capture edge, covers only the first, covers only the second or covers both, the "
            "last two held to response strobes 64 and 128: with no SEC_DIS and the strap 0 at the "
            "completion rise, secure_tm_o is 0 on every sample from the release to 512 samples "
            "after the rise, and secure_tm_req_i reads as placed on both capture edges",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded done/reset/strobe/TAP waits with last state",
        ),
        ("CHK-NONVAC", "CHK-NONVAC", "ordered sim-time fence S1<...<S8<PASS"),
    ],
    "smu_sep_cold_reassert_during_sense_test": [
        (
            "CHK-SEP-RESET-REASSERT",
            "SEP_RESET_REASSERT",
            "sep_reset_n_o reads 0 on every sample while the cold reset is re-asserted after done "
            "and after response words 0 and 128, near 255 when that fall lands before the 256th "
            "strobe, and at the seed-drawn word",
        ),
        (
            "CHK-SEP-DONE-COLD-CLEAR",
            "SEP_DONE_COLD_CLEAR",
            "done reads 0 under the re-asserted cold reset and rises once, after at least 256 "
            "response strobes, in the second sense",
        ),
        (
            "CHK-SEP-SENSE-ABORT-RESTART",
            "SEP_SENSE_ABORT_RESTART",
            "an aborted sense leaves done at 0 with no rise, the seed-drawn abort's fall lands "
            "before the 256th strobe, and the final sense restarts and delivers at least 256 "
            "strobes before its single done rise",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded done/strobe/cold-reset/TAP waits with last state",
        ),
        ("CHK-NONVAC", "CHK-NONVAC", "ordered sim-time fence S1<...<S9<PASS"),
    ],
    "smu_sep_secure_tm_test": [
        (
            "CHK-SMU-SECURE-TM",
            "CHK-SMU-SECURE-TM",
            "across three cold resets secure_tm_o clears under the reset, stays "
            "low from a strap change made under reset until the SEP "
            "fuse-sense-done edge, carries the changed value after the edge "
            "rather than the value present when the reset asserted, and ignores "
            "the strap between those windows in both directions",
        ),
    ],
    "smu_smc_rom_boot_min_pass_test": [
        (
            "CHK-SMC-ROM-BOOT-MAGIC",
            "CHK-SMC-ROM-BOOT-MAGIC",
            "SMC CPU_CTRL scratch0 reads the word the checked-in ROM stub stores, "
            "so the fetch, the execution and the CSR write all landed",
        ),
        (
            "CHK-SMC-ROM-BOOT-FETCH",
            "CHK-SMC-ROM-BOOT-FETCH",
            "the SMC ROM read counter advanced across the boot, so the instruction "
            "stream came out of the ROM macro rather than a residual scratch image",
        ),
        (
            "CHK-SMC-ROM-BOOT-CSR-VISIBLE",
            "CHK-SMC-ROM-BOOT-CSR-VISIBLE",
            "an external master reading SMC CPU_CTRL scratch0 at its architectural "
            "address over the SMC fabric JTAG2AXI bridge sees the same magic, so the "
            "store landed in the CSR and not only in a testbench mirror",
        ),
    ],
    "smu_smc_scratch_bridge_readback_test": [
        (
            "CHK-COMP-SCRATCH-READBACK",
            "COMP_SCRATCH_READBACK",
            "SCRATCH[0..15] read 0 at reset and read back the written pattern over JTAG2AXI",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A waits with last state"),
    ],
    "smu_smc_smoke_test": [
        ("CHK-SMC-ROM-READ", "SMC_ROM_READ_OK", "SMC ROM read activity observed"),
        (
            "CHK-SMC-SCRATCH-WRITE",
            "SMC_SCRATCH_WRITE_OK",
            "SMC scratch SRAM write activity observed",
        ),
        (
            "CHK-SMC-TEST-PASS",
            "SMC_TEST_PASS_OK",
            "SMC firmware wrote TEST_PASS and never TEST_FAIL",
        ),
        ("CHK-NONVAC", "CHK-NONVAC", "boot scoreboard verdict on the SEP=1 wrapper"),
    ],
    "smu_smc_sram_init_sequence_test": [
        (
            "CHK-BOOT-INIT-DONE-ONCE",
            "BOOT_INIT_DONE_ONCE",
            "smc_init_mem_done_o rises once on the cold boot, with scratch writes above 0 at the "
            "rise and none in the next 64 clk_smu",
        ),
        (
            "CHK-BOOT-INIT-BEFORE-FETCH",
            "BOOT_INIT_BEFORE_FETCH",
            "smc_rom_read_count_o is 0 until the done rise and first increments after it",
        ),
        (
            "CHK-BOOT-INIT-REARM",
            "BOOT_INIT_REARM",
            "after a second cold reset done rises once more with a write count above the count "
            "read during the reset",
        ),
        (
            "CHK-BOOT-INIT-CORE-HOLD",
            "BOOT_INIT_CORE_HOLD",
            "on both cold boots all four SMC core resets stay asserted on every edge, and every "
            "zero-fill write edge, with smc_init_mem_done_o low; the first core release comes at "
            "or after the done rise with no write in between, releases all four harts, and finds "
            "at least 4096 writes in every scratchpad bank (one per entry); the write count is "
            "unchanged 64 clk_smu after the rise (SMU-BOOT-HW-030)",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded done, ROM-read and release waits"),
    ],
    "smu_smc_ss_reset_ctrl_sweep_test": [
        (
            "CHK-SMU-SSRST-RESET",
            "CHK-SMU-SSRST-RESET",
            "each of the seven reset-unit registers owning an ss_reset_ctrl_o field, and "
            "SS_COLD_RESET_LOCK, reads the reset value reset_unit.h states, and the "
            "boundary word carries that value on all 32 lanes",
        ),
        (
            "CHK-SMU-SSRST-LANE",
            "CHK-SMU-SSRST-LANE",
            "ss_reset_ctrl_o[i].<field> carries bit i of the register that owns the field "
            "through five binary-code patterns and their complements, so each lane answers "
            "with a signature unique to its index, and back to the RDL reset value",
        ),
        (
            "CHK-SMU-SSRST-LOCK",
            "CHK-SMU-SSRST-LOCK",
            "a set SS_COLD_RESET_LOCK bit cannot be cleared and blocks its own lane of "
            "SS_COLD_RESET_N while the same write reaches every unlocked lane, at the "
            "register and at the boundary",
        ),
        (
            "CHK-SMU-SSRST-TOGGLE",
            "CHK-SMU-SSRST-TOGGLE",
            "ss_reset_ctrl_o was sampled once per register state the sweep left behind, and "
            "all 32x7 field bits were observed both rising and falling",
        ),
    ],
    "smu_smc_wdt_boundary_timeout_test": [
        (
            "CHK-SMU-WDT-RELEASE",
            "CHK-SMU-WDT-RELEASE",
            "at the seed-drawn compare, smc_ras_o.wdt_first_timeout falls, but not before the "
            "warm reset drops, and the second timeout then reads low with both resets released",
        ),
        (
            "CHK-SMU-WDT-FIRST",
            "CHK-SMU-WDT-FIRST",
            "CORE0 armed with WDOGRSTEN as well as WDOGENALWAYS and WDOGZEROCMP and wdogscale 0, "
            "the four fields read back, its CMP.wdogcmp0 the seed-drawn 512 to 0xFFFF written "
            "after the KEY unlock and read back, raises smc_ras_o.wdt_first_timeout no earlier "
            "than cmp and at most cmp + 256 clk_smu (a bench margin) after the arming write's AW "
            "handshake on the DTP SMC debug port; WDOGIP0 reads set afterwards, while the first "
            "timeout is held, and both are clear beforehand",
        ),
        (
            "CHK-SMU-WDT-COUNT",
            "CHK-SMU-WDT-COUNT",
            "with the counter stopped WDOGIP0 reads 0 at COUNT = cmp - 1 and 1 at COUNT = cmp; a "
            "feed returns COUNT to 0 and WDOGIP0 then clears; with the arming word at wdogscale 2 "
            "in CTRL and CMP at 0xFFFF, the difference of two COUNT reads lies between the "
            "shortest and the longest clk_smu count that their AR and R handshakes allow, and the "
            "first timeout stays low and the warm reset released on every clk_smu from the write "
            "that starts the counter until the one that stops it completes",
        ),
        (
            "CHK-SMU-WDT-SECOND",
            "CHK-SMU-WDT-SECOND",
            "the held first timeout at the seed-drawn compare runs the CPU_CTRL.WDT_TIMEOUT "
            "counter out to smc_ras_o.wdt_second_timeout, no earlier than that count and at "
            "most 1024 clk_smu (a bench margin) after it, and the SMC watchdog reset and the "
            "warm reset stay released until that count and then drop",
        ),
    ],
    "smu_smc_wdt_sanity_test": [
        ("CHK-WDT-SANITY-GATE-OPEN", "CHK-WDT-SANITY-GATE-OPEN", "the SMC J2A gate reads 0"),
        ("CHK-WDT-CMP-DEFAULT", "CHK-WDT-CMP-DEFAULT", "WDT CMP reads its default value"),
        (
            "CHK-WDT-CTRL-LOCKED",
            "CHK-WDT-CTRL-LOCKED",
            "the CTRL scale field stays 0 while the WDT is locked",
        ),
        (
            "CHK-WDT-KEY-UNLOCKED",
            "CHK-WDT-KEY-UNLOCKED",
            "KEY reads the unlocked value after the unlock",
        ),
        (
            "CHK-WDT-CTRL-UNLOCKED",
            "CHK-WDT-CTRL-UNLOCKED",
            "the CTRL scale field takes the programmed value once unlocked",
        ),
        ("CHK-WDT-UNLOCK", "WDT_UNLOCK_OK", "WDT unlock SUCCESS"),
    ],
    "smu_smc_wdt_timeout_irq_test": [
        ("CHK-WDT-TO-GATE-OPEN", "CHK-WDT-TO-GATE-OPEN", "the SMC J2A gate reads 0"),
        ("CHK-WDT-TO-CMP", "CHK-WDT-TO-CMP", "WDT CMP reads back the small compare value"),
        ("CHK-WDT-TO-IP0-PRE", "CHK-WDT-TO-IP0-PRE", "WDOGIP0 is clear before the enable"),
        ("CHK-WDT-TO-EN", "CHK-WDT-TO-EN", "CTRL reads ALWAYS and ZEROCMP set after the enable"),
        ("CHK-WDT-IP0", "WDT_WDOGIP0", "WDOGIP0 sets after enable+CMP"),
    ],
    "smu_ss_config_lane_drive_test": [
        (
            "CHK-COMP-SS-CONFIG-SINGLE-LANE",
            "COMP_SS_CONFIG_SINGLE_LANE",
            "writing SS_CONFIG = 1 << i leaves ss_config_o equal to 1 << i for each of the 32 "
            "lanes",
        ),
        (
            "CHK-COMP-SS-CONFIG-ALL-ONES-ZERO",
            "COMP_SS_CONFIG_ALL_ONES_ZERO",
            "all-ones then all-zeros writes drive ss_config_o to the same value",
        ),
        (
            "CHK-COMP-SS-CONFIG-READBACK",
            "COMP_SS_CONFIG_READBACK",
            "SS_CONFIG reads 0xFFFF_FFFF after the all-ones write and 0 after the zero write; "
            "before each of those reads another reset unit register reads its RDL reset value, "
            "which differs from the written word (SS_CONFIG_LOCK 0, SS_WARM_RESET_N "
            "0xFFFF_FFFF); each of the four reads has exactly one R handshake and RRESP OKAY at "
            "the bridge's port into the SMC",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded J2A and pin waits with last state",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered fence S1<S2<S3<S4 with positive simulated time between steps",
        ),
    ],
    "smu_sys_in_filter_program_jtag_test": [
        ("CHK-FILTER-PROG-GATE-OPEN", "CHK-FILTER-PROG-GATE-OPEN", "the SMC J2A gate reads 0"),
        (
            "CHK-FILTER-PROG-PRE-DECERR",
            "CHK-FILTER-PROG-PRE-DECERR",
            "the SMN probe returns DECERR before the window is programmed",
        ),
        (
            "CHK-FILTER-PROG-WINDOW",
            "CHK-FILTER-PROG-WINDOW",
            "the programmed window config reads back as written",
        ),
        ("CHK-AXI-FILTER-OKAY", "AXI_FILTER_OKAY", "after program window OKAY"),
        (
            "CHK-FILTER-PROG-OUT-DECERR",
            "CHK-FILTER-PROG-OUT-DECERR",
            "an SMN probe outside the window returns DECERR",
        ),
    ],
    "smu_sys_in_filter_reprogram_shrink_test": [
        (
            "CHK-FILTER-SHRINK-PRE-DECERR",
            "CHK-FILTER-SHRINK-PRE-DECERR",
            "the SMN probe returns DECERR before the window is programmed",
        ),
        (
            "CHK-FILTER-SHRINK-WIDE-VER",
            "CHK-FILTER-SHRINK-WIDE-VER",
            "VERSION_LO returns OKAY under the wide window",
        ),
        (
            "CHK-FILTER-SHRINK-WIDE-WDT",
            "CHK-FILTER-SHRINK-WIDE-WDT",
            "the WDT returns OKAY under the wide window",
        ),
        (
            "CHK-FILTER-SHRINK-WIDE-ABOVE",
            "CHK-FILTER-SHRINK-WIDE-ABOVE",
            "the ABOVE probe, in the first populated page above the narrow window, returns OKAY "
            "under the wide window within the poll bound",
        ),
        (
            "CHK-FILTER-SHRINK-NARROW-VER",
            "CHK-FILTER-SHRINK-NARROW-VER",
            "VERSION_LO still returns OKAY under the narrow window",
        ),
        (
            "CHK-FILTER-SHRINK-NARROW-WDT",
            "CHK-FILTER-SHRINK-NARROW-WDT",
            "the WDT returns DECERR under the narrow window",
        ),
        (
            "CHK-FILTER-SHRINK-NARROW-ABOVE",
            "CHK-FILTER-SHRINK-NARROW-ABOVE",
            "the ABOVE probe returns DECERR under the narrow window within the poll bound",
        ),
        ("CHK-AXI-FILTER-OKAY", "AXI_FILTER_OKAY", "shrink restores BLOCK_BY_DEFAULT"),
    ],
    "smu_sys_in_filter_src_id_rule_test": [
        (
            "CHK-SRCID-MATCH-ADMIT",
            "CHK-SRCID-MATCH-ADMIT",
            "AW then AR with AxUSER 5 against the src_id 5 entry answer OKAY and the read returns "
            "the written pattern",
        ),
        (
            "CHK-SRCID-MISMATCH-REFUSE",
            "CHK-SRCID-MISMATCH-REFUSE",
            "AxUSER 6 and 0 on AR and AW answer DECERR (eight cells) after the AxUSER 5 control "
            "answered OKAY",
        ),
        (
            "CHK-SRCID-REFUSED-NO-EFFECT",
            "CHK-SRCID-REFUSED-NO-EFFECT",
            "the AxUSER 5 reads after the refused writes return the admitted patterns, never the "
            "refused pattern",
        ),
        (
            "CHK-SRCID-CHANNEL-SPLIT",
            "CHK-SRCID-CHANNEL-SPLIT",
            "on one entry the AW with AxUSER 5 answers OKAY and the AR with AxUSER 6 answers "
            "DECERR, and the mirror pair does the same",
        ),
        (
            "CHK-SRCID-BLOCK-OUTSIDE",
            "CHK-SRCID-BLOCK-OUTSIDE",
            "AR and AW with AxUSER 5 at a register outside the entry page answer DECERR, with the "
            "in-range OKAY control earlier",
        ),
        (
            "CHK-SRCID-GROUPID-NOEFFECT",
            "CHK-SRCID-GROUPID-NOEFFECT",
            "entry group_id 1, 15 and 8 each admit AR and AW whose AxUSER[7:4] carries a "
            "different non-zero transaction group_id (4, 2 and 11) beside AxUSER[3:0] 5 and the "
            "read returns the written pattern, which group matching, were it enabled, would "
            "refuse; group_id 8 with the entry disabled and with the range moved off the page "
            "refuses AR and AW",
        ),
        (
            "CHK-SRCID-WILDCARD",
            "CHK-SRCID-WILDCARD",
            "src_id 0 admits AR and AW at every AxUSER value 0..15, after AxUSER 6 and 0 were "
            "refused under src_id 5",
        ),
        (
            "CHK-SRCID-CONJ-FLIP",
            "CHK-SRCID-CONJ-FLIP",
            "entry_enabled, range, allow_ns, src_id and, against a four-beat SPM burst, "
            "allow_burst each flipped alone refuse AR and AW with DECERR and the restored term "
            "admits both",
        ),
        (
            "CHK-SRCID-PERM-CHANNEL",
            "CHK-SRCID-PERM-CHANNEL",
            "read_allowed 0 refuses AR and admits AW; write_allowed 0 refuses AW with the "
            "register keeping its value and admits AR",
        ),
        (
            "CHK-SRCID-ALLOWNS-MATRIX",
            "CHK-SRCID-ALLOWNS-MATRIX",
            "allow_ns 0 admits prot[1] 0 and refuses prot[1] 1, allow_ns 1 the reverse, on AR and "
            "AW, with no change for any prot[2] or prot[0] value",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered step fence S1..S11 to the pass point with strictly increasing stamps and at "
            "least one access in each of S1..S10",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every JTAG2AXI and external-response wait finishes inside its bound with a recorded "
            "last state and none expires",
        ),
    ],
    "smu_sys_in_filter_window_edge_test": [
        ("CHK-FILTER-EDGE-GATE-OPEN", "CHK-FILTER-EDGE-GATE-OPEN", "the SMC J2A gate reads 0"),
        (
            "CHK-AXI-FILTER-OKAY",
            "AXI_FILTER_OKAY",
            "VERSION_LO inside the programmed page returns OKAY",
        ),
        (
            "CHK-FILTER-EDGE-SCRATCH",
            "CHK-FILTER-EDGE-SCRATCH",
            "the scratch word below the unaligned START bound in the START page returns OKAY",
        ),
        (
            "CHK-FILTER-EDGE-END-OKAY",
            "CHK-FILTER-EDGE-END-OKAY",
            "the highest register of the END page, above the END bound, returns OKAY",
        ),
        (
            "CHK-FILTER-EDGE-BELOW-CTRL",
            "CHK-FILTER-EDGE-BELOW-CTRL",
            "the below probe returns OKAY under a window that covers its page",
        ),
        (
            "CHK-FILTER-EDGE-ABOVE-CTRL",
            "CHK-FILTER-EDGE-ABOVE-CTRL",
            "the above probe returns OKAY under a window that covers its page",
        ),
        (
            "CHK-FILTER-EDGE-BELOW",
            "CHK-FILTER-EDGE-BELOW",
            "the first read of the probe one page below the window returns DECERR",
        ),
        (
            "CHK-FILTER-EDGE-ABOVE",
            "CHK-FILTER-EDGE-ABOVE",
            "the first read of the probe one page above the window returns DECERR",
        ),
        (
            "CHK-FILTER-EDGE-START-ADJ-CTRL",
            "CHK-FILTER-EDGE-START-ADJ-CTRL",
            "the END-page register reads OKAY under the window re-programmed one page up",
        ),
        (
            "CHK-FILTER-EDGE-START-ADJ",
            "CHK-FILTER-EDGE-START-ADJ",
            "the first read of VERSION_LO returns DECERR one page below the adjusted START",
        ),
    ],
    "smu_telemetry_atb_capture_test": [
        (
            "CHK-SMU-TEL-EVERY-RECEIVER",
            "CHK-SMU-TEL-EVERY-RECEIVER",
            "each receiver takes a message on its own ATB lane and reports its probe id",
        ),
        (
            "CHK-SMU-TEL-BACKPRESSURE",
            "CHK-SMU-TEL-BACKPRESSURE",
            "back-to-back beats on a faster telemetry clock make telemetry_atready_o fall and "
            "rise, the RX flush empties a queued buffer, and the next message reads back whole",
        ),
        (
            "CHK-SMU-TEL-RESET",
            "CHK-SMU-TEL-RESET",
            "receiver 0 reads STATUS.BUFFER_EMPTY set with PROBE_ID and "
            "COUNTER_VLDS clear before any beat is driven",
        ),
        (
            "CHK-SMU-TEL-CAPTURE",
            "CHK-SMU-TEL-CAPTURE",
            "with the telemetry clock gate proved open, a complete last-flagged "
            "ATB message whose every beat handshook on telemetry_atready_o "
            "leaves the buffer non-empty, reports the framed probe id and one "
            "valid bit per counter sent, and CTRL.BUFFER_POP returns it to empty",
        ),
        (
            "CHK-SMU-TEL-FLUSH",
            "CHK-SMU-TEL-FLUSH",
            "CTRL.TELEMETRY_TX_FLUSH raises telemetry_afvalid_o and the request "
            "holds while telemetry_afready_i is low, the pin still high when it "
            "rises; raising it retires the "
            "request at the pin and clears the register field, and lowering it "
            "again at the wrapper pin leaves the request retired",
        ),
    ],
    "smu_telemetry_queue_threshold_test": [
        (
            "CHK-TELQ-POP-EMPTY",
            "TELQ_POP_EMPTY",
            "a pop on the empty queue leaves BUFFER_EMPTY set and PROBE_ID 0",
        ),
        (
            "CHK-TELQ-EMPTY-FULL",
            "TELQ_EMPTY_FULL",
            "BUFFER_EMPTY drops after the first message and BUFFER_FULL sets only on the eighth",
        ),
        (
            "CHK-TELQ-THRESHOLD-LIVE",
            "TELQ_THRESHOLD_LIVE",
            "after every fill and every pop INTR_STATUS.BUFFER_THRESHOLD is 1 when the number "
            "queued is above the seed-drawn threshold in force and 0 otherwise, and reads 1 with "
            "the threshold at 3 and five queued before and after the pinned raise to 5",
        ),
        (
            "CHK-TELQ-ORDER",
            "TELQ_ORDER",
            "successive pops expose probe ids 2 to 8 in arrival order, then 0 when empty",
        ),
        (
            "CHK-TELQ-THRESHOLD-CLEAR",
            "TELQ_THRESHOLD_CLEAR",
            "a write of 1 to the status with eight queued and each seed-drawn threshold write "
            "leave INTR_STATUS.BUFFER_THRESHOLD at the live value, 1 only when the number queued "
            "is above the threshold; raising the threshold to 5 with five queued reads 0, and "
            "restoring the drawn threshold reads the live value",
        ),
        (
            "CHK-TELQ-THRESHOLD-TEST",
            "TELQ_THRESHOLD_TEST",
            "INTR_TEST.BUFFER_THRESHOLD forces the status to 1 and releases it to 0",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded J2A and ATB waits with last state",
        ),
    ],
    "smu_telemetry_reset_state_test": [
        (
            "CHK-TELR-CTRL-STATUS",
            "TELR_CTRL_STATUS",
            "STATUS reads BUFFER_EMPTY set and BUFFER_FULL clear, and CTRL, INTR_STATUS, "
            "INTR_ENABLE and INTR_TEST read 0, on all three receivers",
        ),
        (
            "CHK-TELR-MESSAGE-ZERO",
            "TELR_MESSAGE_ZERO",
            "PROBE_ID, COUNTER_VLDS and the counters read 0 on the empty queue",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A waits with last state"),
    ],
    "smu_system_timer_octs_test": [
        ("CHK-OCTS-J2A-READY", "CHK-OCTS-J2A-READY", "JTAG2AXI bring-up IDCODE reads 0x1"),
        (
            "CHK-OCTS-PRIMARY-STRAP",
            "CHK-OCTS-PRIMARY-STRAP",
            "SMC_ATTRIBUTES.chiplet_is_primary reads the TB strap value",
        ),
        (
            "CHK-OCTS-COUNT-MONOTONIC",
            "CHK-OCTS-COUNT-MONOTONIC",
            "OCTS timer pin count advances after START",
        ),
        (
            "CHK-OCTS-CSR-COUNT",
            "CHK-OCTS-CSR-COUNT",
            "TIMER_COUNT_{HI,LO} read over J2A lands between the tb_timer_count "
            "samples taken either side of the read",
        ),
        (
            "CHK-OCTS-SECOND-START-IGNORED",
            "CHK-OCTS-SECOND-START-IGNORED",
            "a new PRESET and a second START on the running primary leave the pin count on its "
            "free run, at most one count per clk_smu edge past the value sampled before them",
        ),
        (
            "CHK-OCTS-PRESET-RELOAD",
            "CHK-OCTS-PRESET-RELOAD",
            "after a cold reset the pin count and STATUS.RUNNING read 0, and the first START puts "
            "the pin between the new preset and the preset plus the slack",
        ),
        (
            "CHK-OCTS-PRESET-RELOAD-ADVANCE",
            "CHK-OCTS-PRESET-RELOAD-ADVANCE",
            "the pin count advances after the preset loaded by the first START after reset",
        ),
        (
            "CHK-OCTS-PRESET-EXTREMES",
            "CHK-OCTS-PRESET-EXTREMES",
            "the all-high PRESET loaded by the first START after a cold reset puts timer_count_o "
            "within the reload slack; after a second cold reset the pin reads 0 and the first "
            "START with a zero preset leaves it within the slack of 0, and the free run shows "
            "each of bits 0..12 at 0 and at 1",
        ),
    ],
    # --- P0 composition and bring-up leaves on the production wrapper ---
    # These set use_shared_env = True, so prove_mapped_features runs for them
    # and every row below has to be logged by a passing compare.
    # CHK-NONVAC has no row here: SmuScoreboard.check_phase logs it after
    # run_phase has run the prover, so a row for it could never be proved, and
    # its own zero-check refusal covers the same ground.
    "smu_boundary_port_composition_test": [
        (
            "CHK-SMU-BOUNDARY-ID-USER-WIDTH",
            "CHK-SMU-BOUNDARY-ID-USER-WIDTH",
            "$bits of every ID and user field of the smu AXI boundary ports: smu_axi_in IDs 8 "
            "on AW, B, R and AR, smu_axi_out IDs 10, user 12 on all five channels of both",
        ),
        (
            "CHK-SMU-EXT-SMN-S4",
            "CHK-SMU-EXT-SMN-S4",
            "the SMC-side ID-width converter presents the specified 6-bit subsystem ID",
        ),
        (
            "CHK-SMU-SEP-IN-ID-WIDTH",
            "CHK-SMU-SEP-IN-ID-WIDTH",
            "the SEP-side ID-width converter presents the 6-bit transaction ID the crossbar "
            "is stated to present to the SEP inbound subordinate",
        ),
        (
            "CHK-SMU-XBAR-OUT-ID-WIDTH",
            "CHK-SMU-XBAR-OUT-ID-WIDTH",
            "both ID-width converters take the 10-bit crossbar output ID the SMU datasheet states",
        ),
        (
            "CHK-SMU-INT-AGG-S1",
            "CHK-SMU-INT-AGG-S1",
            "smc_ext_interrupts_i is 256 wide, the SMC external interrupt count",
        ),
        (
            "CHK-SMU-XTRIG-CTP-S1",
            "CHK-SMU-XTRIG-CTP-S1",
            "all four CTP groups are 16 wide, the XTRIG_NUM_CTP default",
        ),
        (
            "CHK-SMU-XTRIG-CTP-S6",
            "CHK-SMU-XTRIG-CTP-S6",
            "bench-held resting CTP data inputs leave the CTP outputs static (live control: "
            "smu_xtrig_ctp_pad_test)",
        ),
        ("CHK-SMU-LC-STATE-S1", "CHK-SMU-LC-STATE-S1", "lc_state_o is 8 bits, 2*LC_STATE_WIDTH"),
        (
            "CHK-SMU-LC-DEMOTE-S1",
            "CHK-SMU-LC-DEMOTE-S1",
            "both lcc_demote_state outputs are 2 bits",
        ),
        (
            "CHK-SMU-EFUSE-SHIM-SMC-S3",
            "CHK-SMU-EFUSE-SHIM-SMC-S3",
            "smc_shadow_regs reaches the smu_wrapper port and the boundary at full width and, "
            "after the sense, carries the non-zero image",
        ),
        (
            "CHK-SMU-FUSE-SENSE-S4",
            "CHK-SMU-FUSE-SENSE-S4",
            "skip_mem_repair_o is one bit and clear with no isolation request pending",
        ),
        (
            "CHK-SMU-SSRESET-S2",
            "CHK-SMU-SSRESET-S2",
            "ss_reset_ctrl_o has 32 elements",
        ),
        (
            "CHK-SMU-SSRESET-S4",
            "CHK-SMU-SSRESET-S4",
            "ss_config_o is 32 bits and presents the SS_CONFIG reset value",
        ),
    ],
    "smu_clock_domain_composition_test": [
        (
            "CHK-SMU-CLK-DOMAINS-S2",
            "CHK-SMU-CLK-DOMAINS-S2",
            "secondary clocks toggle at their own rate",
        ),
        (
            "CHK-SMU-CLK-DOMAINS-S3",
            "CHK-SMU-CLK-DOMAINS-S3",
            "each domain reset is released at its consumer",
        ),
        (
            "CHK-SMU-CLK-DOMAINS-S4",
            "CHK-SMU-CLK-DOMAINS-S4",
            "telemetry stays released and clocked while primary/periph fall",
        ),
    ],
    "smu_composition_parameter_test": [
        (
            "CHK-SMU-SEC-TOKEN-S2",
            "CHK-SMU-SEC-TOKEN-S2",
            "SEP_SEC_DISABLE_TOKEN is 256 bits at the SEP eFuse controller and is the digest "
            "the bench binds in CFG",
        ),
        (
            "CHK-SMU-NOSEP-S4",
            "CHK-SMU-NOSEP-S4",
            "CFG reaches smu unchanged and each consumer parameter is its specified default",
        ),
    ],
    "smu_reset_release_sync_test": [
        (
            "CHK-SMU-RST-COLD-S2",
            "CHK-SMU-RST-COLD-S2",
            "cold-stable deassertion lands on a clk_ref_i edge",
        ),
        (
            "CHK-SMU-RST-PRIMARY-S2",
            "CHK-SMU-RST-PRIMARY-S2",
            "primary reset deassertions land on their own domain's edge",
        ),
    ],
    "smu_sep_fuse_sense_done_test": [
        (
            "CHK-SMU-FUSE-SENSE-S2",
            "CHK-SMU-FUSE-SENSE-S2",
            "sep_fuse_sense_done_o rises once, after reset release and after SEP eFuse traffic",
        ),
        (
            "CHK-SMU-SMC-SENSE-TO-SEP",
            "CHK-SMU-SMC-SENSE-TO-SEP",
            "the SEP's smc_fuse_sense_done_i equals smc_fuse_sense_done_o on every clk_smu_i "
            "sample with the wire seen low and high; after the cold release "
            "smc_fuse_sense_done_o rises once and sep_reset_n_o rises",
        ),
        (
            "CHK-SMU-SEP-RESET-AFTER-SENSE",
            "CHK-SMU-SEP-RESET-AFTER-SENSE",
            "after the cold release sep_reset_n_o does not rise before sep_fuse_sense_done_o",
        ),
    ],
    "smu_smc_efuse_shadow_map_readback_test": [
        (
            "CHK-BOOT-SHADOW-SAMPLES",
            "BOOT_SHADOW_SAMPLES",
            "the sixteen sampled SMC eFuse map words (the seven named element words and word 63, "
            "the last harness map word, pinned, eight drawn from the seed), read over JTAG2AXI in "
            "the drawn order, and the stream words of the same indices equal the words of the "
            "eFuse image the run loads, the map words equal the stream words, and the 128 "
            "supplementary stream words equal the image words of the same index",
        ),
        (
            "CHK-BOOT-SHADOW-ELEMENTS",
            "BOOT_SHADOW_ELEMENTS",
            "the first word of each named smc_efuse_map element equals its word in the eFuse "
            "image the run loads; HARNESS_LOCKS and SUPPLEMENTARY_LOCKS are 0 in the image, the "
            "SMC shadow reset value (hw/ip/efuse/doc/architecture.adoc, eFuse security-disable "
            "behavior table), so those two cells show the register served and no store",
        ),
        (
            "CHK-BOOT-SENSE-STATUS",
            "BOOT_SENSE_STATUS",
            "EFUSE_INTERFACE_CTRL_STATUS.efuse_sense_done reads 1 after smc_fuse_sense_done_o rose",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded sense, capture and J2A waits with last state",
        ),
    ],
    "smu_smc_efuse_supplementary_shadow_test": [
        (
            "CHK-SUPP-SHADOW-WINDOW",
            "SUPP_SHADOW_WINDOW",
            "35 sampled words of the SMC supplementary fuse window (every fourth word and the "
            "first and last word of each lock region), read over JTAG2AXI after the boot sense, "
            "and their stream words equal the eFuse image words of the same index, and all 128 "
            "supplementary stream words equal the image words",
        ),
        (
            "CHK-SUPP-LOCKS-WORD",
            "SUPP_LOCKS_WORD",
            "SUPPLEMENTARY_LOCKS is reachable after the boot sense and reads its two image words "
            "(0 in the asset)",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded capture, done-rise and J2A waits with last state",
        ),
    ],
    "smu_smc_efuse_shadow_sense_reset_test": [
        (
            "CHK-SMU-EFUSE-SHADOW-SENSE",
            "CHK-SMU-EFUSE-SHADOW-SENSE",
            "with +skip_fuse_sense unset, smc_shadow_regs carries the whole "
            "SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SIZE-wide sensed image, register slice by register "
            "slice at the byte offsets smc_addr.h gives them, and holds it after the sense",
        ),
        (
            "CHK-SMU-EFUSE-SHADOW-RESET",
            "CHK-SMU-EFUSE-SHADOW-RESET",
            "smc_shadow_regs reads the zero every smc_efuse_map.rdl field resets to, both "
            "before the sense completes and for the whole time rst_cold_ni is held after it",
        ),
        (
            "CHK-SMU-EFUSE-SHADOW-TOGGLE",
            "CHK-SMU-EFUSE-SHADOW-TOGGLE",
            "the image programs every bit of the map, and every one of them is observed "
            "going 0 -> 1 on the sense and 1 -> 0 on the cold reset",
        ),
    ],
    "smu_smc_fuse_sense_sequence_test": [
        (
            "CHK-SMU-FUSE-SENSE-S1",
            "CHK-SMU-FUSE-SENSE-S1",
            "smc_fuse_sense_done_o rises once, after reset release and after SMC eFuse traffic",
        ),
        (
            "CHK-SMU-FUSE-SENSE-S3",
            "CHK-SMU-FUSE-SENSE-S3",
            "smc_fuse_reset_n_delayed_o releases at least 21 clk_smu after that rise, not with the "
            "cold reset",
        ),
    ],
    "smu_sram_auto_init_disabled_test": [
        (
            "CHK-SMU-MEMINIT-RESTORED",
            "CHK-SMU-MEMINIT-RESTORED",
            "with the input lowered again a cold reset starts the zeroing sweep",
        ),
        (
            "CHK-SMU-MEMINIT-DISABLED",
            "CHK-SMU-MEMINIT-DISABLED",
            "with smc_disable_sram_auto_init_i high the zeroing sweep never "
            "starts and no zeroing write reaches the scratch RAM, and "
            "smc_init_mem_done_o reads low while the cold reset is asserted; "
            "what it read beforehand is recorded",
        ),
        (
            "CHK-SMU-MEMINIT-BYPASS-DONE",
            "CHK-SMU-MEMINIT-BYPASS-DONE",
            "with the sweep held off smc_init_mem_done_o rises within twice the "
            "cold-reset release pipeline under +skip_fuse_sense after the release "
            "and reads high on "
            "every sampled cycle from the rise to the end of the window",
        ),
    ],
    "smu_sram_auto_init_done_test": [
        (
            "CHK-SMU-MEMINIT-S1",
            "CHK-SMU-MEMINIT-S1",
            "smc_init_mem_done_o is high after the bring-up sweep, clears under "
            "cold reset, and rises again after release after an observed zeroing "
            "sweep",
        ),
    ],
    "smu_xbar_connectivity_matrix_test": [
        (
            "CHK-SMU-XBAR-CONN-S7",
            "CHK-SMU-XBAR-CONN-S7",
            "unmatched ext_in read and write DECERR with the issued IDs and nothing reaches ext_out",
        ),
    ],
    "smu_xbar_decerr_burst_response_test": [
        (
            "CHK-BIT55-MISS",
            "CHK-BIT55-MISS",
            "the A55 read and write are answered by the crossbar with one DECERR beat (RLAST=1, "
            "RID 0x2D) and one DECERR B (BID 0xD2), nothing is counted at smc_in, and the "
            "SMC-base read is counted there once",
        ),
        (
            "CHK-DECERR-RDATA-SINGLE",
            "CHK-DECERR-RDATA-SINGLE",
            "the A55 DECERR beat carries RDATA 0xBADCAB1EBADCAB1E",
        ),
        (
            "CHK-RD-BURST",
            "CHK-RD-BURST",
            "INCR reads of ARLEN 1, 7, 15 and 255 at M return ARLEN+1 beats with RLAST on the "
            "last only, and RID equal to ARID and DECERR on every beat; no subordinate "
            "counter or the sep_in AR tap moves",
        ),
        (
            "CHK-RD-WRAP-FIXED",
            "CHK-RD-WRAP-FIXED",
            "WRAP reads of ARLEN 1, 3, 7, 15 and FIXED reads of ARLEN 3, 15 at M return ARLEN+1 "
            "beats with RLAST on the last only, and RID echoed and DECERR on every beat",
        ),
        (
            "CHK-DECERR-RDATA-BURST",
            "CHK-DECERR-RDATA-BURST",
            "every beat of every S3 and S4 read carries RDATA 0xBADCAB1EBADCAB1E",
        ),
        (
            "CHK-WR-W-FIRST",
            "CHK-WR-W-FIRST",
            "a single-beat write at M whose W beat is offered at least 32 cycles before AW gets "
            "exactly one B after both handshakes, DECERR with BID 0x5A, and no second B within "
            "2000 cycles",
        ),
        (
            "CHK-WR-BURST",
            "CHK-WR-BURST",
            "INCR writes of AWLEN 1, 7, 15 and 255 at M have every W beat accepted and exactly "
            "one DECERR B with BID equal to AWID after WLAST; no subordinate counter moves",
        ),
        (
            "CHK-WR-GAPS",
            "CHK-WR-GAPS",
            "the AWLEN 15 write with a seeded WVALID gap before each beat has sixteen W "
            "handshakes, each after its logged gap, then one DECERR B with BID 0x3F",
        ),
        (
            "CHK-NO-SIDE-EFFECT",
            "CHK-NO-SIDE-EFFECT",
            "SCRATCH_COLD written with Q through the SMC window answers OKAY and is counted at "
            "smc_in, the bit-55 alias write of P is DECERR and counted nowhere, and SCRATCH_COLD "
            "reads back Q with OKAY",
        ),
        (
            "CHK-ERR-CAPACITY",
            "CHK-ERR-CAPACITY",
            "32 reads at M under ARIDs 0x00..0x1F with RREADY low on every cycle of a hold of at "
            "least 2000 cycles and RVALID high from its first assertion to the release all "
            "complete within 4000 cycles of the release, each one DECERR beat with RLAST and "
            "RDATA 0xBADCAB1EBADCAB1E, and "
            "every RID once; the accepted count is OBS only",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered cycle fence APERTURES_SAMPLED < BIT55_DONE < RD_BURST_DONE < WRAP_FIXED_DONE "
            "< WR_SINGLE_DONE < WR_BURST_DONE < SIDE_EFFECT_DONE < ERR_CAPACITY_DONE with S1..S9 "
            "complete",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every handshake, JTAG2AXI and release wait carries a finite bound and fails the test "
            "on expiry; none expired",
        ),
    ],
    "smu_xbar_aperture_edge_burst_test": [
        (
            "CHK-END-EXCL",
            "CHK-END-EXCL",
            "the SEP base word is written and read back OKAY and B-8 answers DECERR; the write and "
            "read at E-8 and 0x40FF_FFF8 are counted once at the SEP / SMC port and at no other "
            "counter; E and 0x4100_0000 answer DECERR with no counter moving (index.adoc:116-121)",
        ),
        (
            "CHK-SEP-NOALIGN",
            "CHK-SEP-NOALIGN",
            "0x0400_FFFF written to SEP_GLOBAL_BASE_ADDR reads back and reaches the port as "
            "0x0400_F000; at that base SEP_REGION_SIZE and sep_xbar_region_size_o keep 0x0100_0000 "
            "after 0x1000_0840 is offered, E-8 is counted at sep_in, E moves no counter and the "
            "word 8 bytes below the offered end answers DECERR with no counter moving; with base "
            "0x0400_1000 the word written at the base is at SEP-local SRAM 0x1000_0000; "
            "OBS-SEP-NOALIGN-LEGAL logged",
        ),
        (
            "CHK-SEP-PAST-END",
            "CHK-SEP-PAST-END",
            "INCR read and write of 8 beats from E-64, ending on E: one AR / AW at sep_in, 8 beats "
            "with RLAST last, 8 W and one B, IDs echoed, no other counter; OBS-PAST-END-SEP-RESP",
        ),
        (
            "CHK-WRAP-FIXED",
            "CHK-WRAP-FIXED",
            "WRAP ARLEN 15 and FIXED ARLEN/AWLEN 3 at the SEP end: one AR / AW at sep_in, ARLEN+1 "
            "beats with RLAST last, one B, no other counter; OBS-WRAP-FIXED-RESP",
        ),
        (
            "CHK-CARRY-BURST",
            "CHK-CARRY-BURST",
            "with base+size = 2^56 the 8-beat INCR read and write from 0xFF_FFFF_FFFF_FFC0 reach "
            "sep_in with RLAST last and one B; OBS-CARRY-RESP",
        ),
        (
            "CHK-WIDE-SEP",
            "CHK-WIDE-SEP",
            "at base 0x1_0000_0000 SEP_REGION_SIZE and sep_xbar_region_size_o keep 0x0100_0000 "
            "after 0x8000_0000 is offered: B+0x4000_0008 and B+0x4000_0000 answer DECERR with the "
            "ID echoed and no counter moving, and the last word of the 16 MiB window is counted "
            "once at sep_in; OBS-WIDE-SEP-RDATA",
        ),
        (
            "CHK-SMC-SIZE-HELD",
            "CHK-SMC-SIZE-HELD",
            "the SMC REGION_SIZE reads back 0x0100_0000 and the SMC base and size ports keep "
            "their reset values after 0x400 is offered over JTAG2AXI, both accesses answer OKAY, "
            "and the read at the SMC base + 0x400 is counted once at smc_in and at no other "
            "counter",
        ),
        (
            "CHK-ADJACENT-SINGLES",
            "CHK-ADJACENT-SINGLES",
            "with adjacent SEP and SMC apertures each edge single is counted at exactly the port "
            "the arithmetic selects",
        ),
        (
            "CHK-ADJACENT-BURST",
            "CHK-ADJACENT-BURST",
            "a burst ending on the edge of the adjacent aperture is counted only at its first "
            "address's port with 8 beats and RLAST last; with KEY written before the write burst "
            "the SMC CTRL word at 0x4000_0000 reads OKAY unchanged (no write reached CTRL), and a "
            "KEY-unlocked CTRL write of WDOGCOREAWAKE reads back changed",
        ),
        (
            "CHK-SMC-PAST-END",
            "CHK-SMC-PAST-END",
            "INCR read and write of 8 beats from 0x40FF_FFC0 ending on the last word below the SMC "
            "end: one AR / AW at smc_in, 8 beats with RLAST last, 8 W and one B, IDs echoed, no "
            "other counter; OBS-PAST-END-SMC-RESP",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered cycle fence SETUP_OK < SEP_EDGES < SEP_REBASE < SEP_PAST_END < WRAP_FIXED < "
            "CARRY < WIDE_SEP < SMC_PHASE_SET < SEP_BELOW < SMC_BELOW < SMC_PAST_END < "
            "COLD_RESET_BASELINE with S1..S11 complete",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every handshake, system-bus, JTAG2AXI, port and reset wait carries a finite bound, a "
            "fail-on-expiry path and a last state, and none expired",
        ),
    ],
    "smu_xbar_reset_held_target_test": [
        (
            "CHK-HELD-REACH",
            "CHK-HELD-REACH",
            "in each of holds A-D sep_reset_n_o reads 0 from the IC_RESET SEP-slice update to "
            "the release while the SEP rst_ni stays 1; the bench sep_in override expectation "
            "window opened at every fall and closed after every release, never outside a hold "
            "and not at the end; OBS-HELD-XBAR-RESET, OBS-HELD-APERTURE and OBS-SEPIN-WITHDRAWN "
            "logged per hold",
        ),
        (
            "CHK-ORPHAN-OBS",
            "CHK-ORPHAN-OBS",
            "hold A: the sep_in AR tap and sep_xbar_in_aw_count_o each moved by 1 and exactly 4 "
            "R and 4 W beats were handshaken before sep_reset_n fell; the orphan's fate is OBS "
            "only",
        ),
        (
            "CHK-SAMEID-NO-OVERTAKE",
            "CHK-SAMEID-NO-OVERTAKE",
            "hold B: the S10 ARID 0x11 AR is handshaken on ext_in while the orphan has no RLAST, "
            "and the later ARID 0x11 VERSION_LO beat is never handshaken before the orphaned "
            "read's RLAST (IHI0022 A5.3); OBS-SAMEID-HELD logged",
        ),
        (
            "CHK-DIFFID-LIVE",
            "CHK-DIFFID-LIVE",
            "hold A, with no ARID 0x11 and no sep_in-bound request issued since the orphan: "
            "each of ARID 0x21..0x24 completes within 2000 clk_smu_i cycles OKAY with RID=ARID "
            "and the VERSION_LO RDL reset value, and smc_xbar_in_ar_count_o moves by 4",
        ),
        (
            "CHK-FRESH-OBS",
            "CHK-FRESH-OBS",
            "hold A: OBS-FRESH-DURING and OBS-FRESH-AFTER logged with sep_reset_n 0 for the "
            "during-access and 1 for the after-access",
        ),
        (
            "CHK-ACCEPT-PER-ID-OBS",
            "CHK-ACCEPT-PER-ID-OBS",
            "hold C: OBS-ACCEPT-SAME-ID, the ARID 0x41 AR handshakes accepted before ARREADY "
            "stayed low for 4096 cycles, issued during the hold with nothing queued ahead",
        ),
        (
            "CHK-ACCEPT-SEP-OBS",
            "CHK-ACCEPT-SEP-OBS",
            "hold D: OBS-ACCEPT-SEP-SUB, the distinct-ID AR handshakes toward sep_in accepted "
            "before ARREADY stayed low for 4096 cycles, nothing queued ahead",
        ),
        (
            "CHK-IDW-SEP-LIMIT-OBS",
            "CHK-IDW-SEP-LIMIT-OBS",
            "OBS-IDW-SEP-PER-ID (hold C) and OBS-IDW-SEP-UNIQUE (hold D): the sep_in AR tap "
            "counts beside the ext_in counts",
        ),
        (
            "CHK-OTHER-INIT-OBS",
            "CHK-OTHER-INIT-OBS",
            "hold B: OBS-OTHER-INITIATOR, the JTAG2AXI smc_out read issued while the S10 same-ID "
            "read is held (its R not yet returned), its status, the smu_axi_out_read_count_o "
            "delta and the ext_in ARVALID / ARREADY levels at issue",
        ),
        (
            "CHK-CLEAR",
            "CHK-CLEAR",
            "after every rst_cold_ni and re-programming (holds A-D) the SEP SRAM write of a word "
            "distinct per hold is OKAY, its read returns that word OKAY and VERSION_LO returns OKAY with its RDL reset value; "
            "OBS-CLEARED-BY logged per hold",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered cycle fence BASELINE_OK < ORPHAN_A < HOLD_A < ORPHAN_OBSERVED < DIFFID_DONE "
            "< FRESH_DURING < RELEASED_A < COLD_A < HOLD_B < SAMEID_OBSERVED < OTHER_INIT < "
            "COLD_B < HOLD_C < LIMITS_SAMEID < COLD_C < HOLD_D < LIMITS_DISTINCT < COLD_D with "
            "S1..S19 complete",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every proof-path wait carries a finite bound, a fail-on-expiry path and a last "
            "state and none expired; every observation window logged its length and outcome; "
            "the bench expectation window is closed at the end",
        ),
    ],
    "smu_xbar_self_route_smc_test": [
        (
            "CHK-XBAR-SELF-SMC-LOCAL",
            "CHK-XBAR-SELF-SMC-LOCAL",
            "a JTAG2AXI write and read at GLOBAL_BASE plus the VERSION_LO offset, the "
            "SMC's own global window at its reset values, answer SUCCESS, the read returns the "
            "VERSION_LO reset value, and neither reaches the crossbar's smc_out port nor the "
            "smc_in, sep_in and ext_out taps; the local-alias VERSION_LO read answers SUCCESS "
            "with its reset value before and after, and a write and read outside both apertures "
            "each cross the crossbar's smc_out port and smu_axi_out once",
        ),
        (
            "CHK-XBAR-SELF-SMC-REMAP-DECERR",
            "CHK-XBAR-SELF-SMC-REMAP-DECERR",
            "with M-mode output remap region 0 valid at offset GLOBAL_BASE, a JTAG2AXI write and "
            "read at the M-mode window base plus the VERSION_LO offset each cross the crossbar's "
            "smc_out port once and return DECERR at the bridge's port into the SMC, and the "
            "smc_in, sep_in and ext_out taps and the smu_axi_out AWVALID cycle count do not "
            "move; region 0 reads back as written and as "
            "cleared, and with it cleared a write and read at the same window address answer "
            "SUCCESS, return the written word and each cross the crossbar's smc_out port and "
            "smu_axi_out once",
        ),
    ],
    "smu_xbar_self_route_sep_test": [
        (
            "CHK-XBAR-SELF-SEP-DECERR",
            "CHK-XBAR-SELF-SEP-DECERR",
            "a SEP debug system-bus write and read of a word of the admitted page with "
            "SEP_GLOBAL_BASE_ADDR moved onto it each report a non-zero sberror (code logged), "
            "the crossbar accepts both on sep_out, and the sep_in, smc_in and ext_out taps do "
            "not move; with the base at its "
            "reset value the same write and read each cross smu_axi_out once and return the "
            "written word, before and after",
        ),
    ],
    "smu_xtrig_mode_composition_test": [
        (
            "CHK-SMU-XTRIG-MODE-S1",
            "CHK-SMU-XTRIG-MODE-S1",
            "the 2 SMC-reserved mode bits into DTP are zero and a wire-OR lane never acknowledges",
        ),
        (
            "CHK-SMU-XTRIG-MODE-S2",
            "CHK-SMU-XTRIG-MODE-S2",
            "a point-to-point lane acknowledges within the 64-cycle bench bound, holds and does "
            "not change again while its request is stable, nor after the release; the "
            "observed ack-lane count is the mode popcount",
        ),
    ],
    # --- wrapper ---
    "smu_wrapper_elaboration_test": [
        ("CHK-WRAP-ELAB", "WRAP_ELAB_OK", "wrapper elab/reset contract"),
    ],
    "smu_xtrig_ctp_pad_test": [
        (
            "CHK-SMU-CTM-EVERY-LANE",
            "CHK-SMU-CTM-EVERY-LANE",
            "a trigger routed into each DTP internal lane raises that lane once and no other",
        ),
        (
            "CHK-SMU-CTP-EVERY-LANE",
            "CHK-SMU-CTP-EVERY-LANE",
            "each lane in point-to-point moves its pads, acknowledges and routes to its successor",
        ),
        (
            "CHK-SMU-CTP-WIRE-RX-EVERY-LANE",
            "CHK-SMU-CTP-WIRE-RX-EVERY-LANE",
            "a pull of each lane's private wire raises that lane's ct_dst once at the latency",
        ),
        (
            "CHK-SMU-CTP-DEFAULT",
            "CHK-SMU-CTP-DEFAULT",
            "CONFIG.MODE reads its RDL reset value (wire-OR) and every CTP pad "
            "control sits at the wire-OR level of CTP_PAD_LEVELS "
            "on all CROSS_TRIGGER_NETWORK_CTP_NUM lanes",
        ),
        (
            "CHK-SMU-CTP-TIEOFF",
            "CHK-SMU-CTP-TIEOFF",
            "the five pad-ring controls the CTP defines no driver for read 0 in both modes",
        ),
        (
            "CHK-SMU-CTP-P2P-MODE",
            "CHK-SMU-CTP-P2P-MODE",
            "CONFIG.MODE=1 moves the written lane's pad controls to the "
            "point-to-point level of CTP_PAD_LEVELS and leaves "
            "every other lane at its wire-OR level",
        ),
        (
            "CHK-SMU-CTP-P2P-RX",
            "CHK-SMU-CTP-P2P-RX",
            "a point-to-point request in raises the acknowledge out and shows "
            "in STATUS, and releasing the request retires it",
        ),
        (
            "CHK-SMU-CTP-ROUTE",
            "CHK-SMU-CTP-ROUTE",
            "with CT_SRC[1].CT_DST_SELECT pointing at lane 0, the trigger "
            "appears as lane 1's request out and the acknowledge in retires it",
        ),
        (
            "CHK-SMU-CTM-SRC",
            "CHK-SMU-CTM-SRC",
            "routing lane 0's destination into the CTM port of the first "
            "SMU-exposed internal lane raises xtrig_ctm_src_req_o[0], and a "
            "wire-OR pull of lane 2's shared wire routes the same way, the "
            "pulse following the pull rather than the release",
        ),
        (
            "CHK-SMU-CTP-WIRE-IDLE",
            "CHK-SMU-CTP-WIRE-IDLE",
            "with every CT_Req_out wire resting at its pull after reset, no "
            "wire-OR lane's ct_dst rises and the wire-mismatch flag is 0",
        ),
        (
            "CHK-SMU-CTP-WIRE-RX",
            "CHK-SMU-CTP-WIRE-RX",
            "a chiplet pull of lane 2's private wire raises tb_xtrig_ctp_ct_dst[2] "
            "exactly CT_DST_LATENCY clocks after the wire is first seen asserted, "
            "once, and the release raises nothing further",
        ),
        (
            "CHK-SMU-CTP-WIRE-SHARED",
            "CHK-SMU-CTP-WIRE-SHARED",
            "three wire-OR lanes on one group wire: one chiplet pull reaches "
            "every member's ct_dst once at the same latency and leaves every "
            "non-member lane quiet; two members pulled in overlapping windows "
            "still reach every member exactly once and leave every non-member "
            "lane quiet",
        ),
    ],
    "smu_xtrig_cold_reset_clears_ctn_test": [
        (
            "CHK-CTN-RESET-CLEARS-REGS",
            "CHK-CTN-RESET-CLEARS-REGS",
            "CT_SRC[0], CTP[0].CONFIG and STRETCH_MULT read their programmed values before the "
            "cold reset and their RDL reset value 0 after it",
        ),
        (
            "CHK-CTP-RESET-MID-REQUEST",
            "CHK-CTP-RESET-MID-REQUEST",
            "xtrig_ctp_req_out_dout_o[1] is 1 on every traced edge before the DTP reset asserts "
            "in the REQ_ASSERTED leg, is low within 16 clk_smu of the reset and stays low, "
            "CTP[1].STATUS reads 0 (only ACK_IN while the acknowledge is still held), from "
            "REQ_ASSERTED and WAIT_ACK_DEASSERT",
        ),
        (
            "CHK-CLKSTOP-RESET-LOW",
            "CHK-CLKSTOP-RESET-LOW",
            "dtp_stop_clks_o is 0 while the DTP reset is asserted with the lane request held "
            "and on the first edge after release",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded J2A, reset and pin waits with last state",
        ),
    ],
    "smu_xtrig_ctm_illegal_phase_test": [
        (
            "CHK-XT-ILLEGAL",
            "XT_ILLEGAL_PHASE",
            "lane 7 acknowledges and releases once each; DTP[9:2] follows abort/double-req pins "
            "with ack 0 and the SMC lanes [1:0] 0 on every sample",
        ),
    ],
    "smu_xtrig_ctm_remap_test": [
        (
            "CHK-XT-CTM-REMAP",
            "XT_CTM_REMAP",
            "product-pin CTM remap; ack[7] follows its request with no further change and keeps "
            "its level while the request does not change, src_ack patterns with the request low "
            "and high included; wire-OR lane acks and the SMC lanes "
            "[1:0] 0 on every sample",
        ),
    ],
    "smu_xtrig_ctm_select_walk_test": [
        (
            "CHK-CT-SRC-WALK",
            "CHK-CT-SRC-WALK",
            "CT_DST_SELECT[25:0] stores each walked bit and reads it back exactly",
        ),
        (
            "CHK-CT-SRC-KINDS",
            "CHK-CT-SRC-KINDS",
            "each of the three CT_SRC index kinds reads back its walked bits and reads 0 after "
            "the clear",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A waits with last state"),
    ],
    "smu_xtrig_ctn_csr_rw_test": [
        (
            "CHK-CTP-CFG-STRETCH-RW",
            "CHK-CTP-CFG-STRETCH-RW",
            "the seed-drawn storage port reads back CONFIG 0x7, its drawn CONFIG value and then "
            "0x0, and STRETCH_MULT 0xFFFF, 0 and its drawn value as written",
        ),
        (
            "CHK-CTP-STATUS-WRITE-IGNORED",
            "CHK-CTP-STATUS-WRITE-IGNORED",
            "a STATUS write completes with success and the next read equals the read before it",
        ),
        (
            "CHK-CTP-WINDOW-INDEPENDENCE",
            "CHK-CTP-WINDOW-INDEPENDENCE",
            "each of 16 ports reads back its own seed-drawn STRETCH_MULT and the two drawn end "
            "ports their own distinct drawn CONFIG",
        ),
        (
            "CHK-CTN-SERIALISED-ACCESS",
            "CHK-CTN-SERIALISED-ACCESS",
            "interleaved accesses to the seed-drawn CT_SRC indices and end ports over JTAG2AXI "
            "return the nonzero drawn mask and STRETCH_MULT values last written to each register "
            "and 0 from the CT_SRC never written",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A waits with last state"),
    ],
    "smu_xtrig_ctn_reset_values_test": [
        (
            "CHK-CTN-CTSRC-RESET",
            "CHK-CTN-CTSRC-RESET",
            "all 26 CT_SRC CONFIG_0 reads succeed and return 0",
        ),
        (
            "CHK-CTN-CTP-RESET",
            "CHK-CTN-CTP-RESET",
            "CONFIG, STATUS and STRETCH_MULT of all 16 CTPs read 0",
        ),
        ("CHK-TIMEOUT-PATHS", "CHK_TIMEOUT_PATHS", "bounded J2A waits with last state"),
    ],
    "smu_xtrig_ctp_status_reset_test": [
        (
            "CHK-STATUS-BUSY",
            "CHK-STATUS-BUSY",
            "STATUS.BUSY reads 1 while the request is outstanding and 0 after the handshake "
            "completes",
        ),
        (
            "CHK-STATUS-LEVELS",
            "CHK-STATUS-LEVELS",
            "REQ_OUT, ACK_IN, REQ_IN and ACK_OUT read 1 at INVERT 0 and 1; REQ_OUT and ACK_OUT "
            "read 0 in wire-OR",
        ),
        (
            "CHK-HS-RESET-RECOVER",
            "CHK-HS-RESET-RECOVER",
            "RESET drops a stuck req_out and REQ_OUT; the first trigger after RESET clears raises "
            "it again",
        ),
        (
            "CHK-HS-RESET-DISCARD",
            "CHK-HS-RESET-DISCARD",
            "req_out_dout[2] stays low for 64 clk_smu while a trigger arrives with RESET = 1, "
            "and for 64 clk_smu after RESET clears with the wire released",
        ),
        (
            "CHK-HS-RESET-RX",
            "CHK-HS-RESET-RX",
            "with RESET = 1 a request in is acknowledged and BUSY holds until it is released",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK_TIMEOUT_PATHS",
            "bounded J2A and pad waits with last state",
        ),
    ],
    "smu_dtp_sep_ic_reset_effect_test": [
        (
            "CHK-DBG-IC-SEP-SETUP",
            "CHK-DBG-IC-SEP-SETUP",
            "IDCODE reads the documented value, JTAG_CAPS reports 68, 8 and 1 IC_RESET ports, "
            "the IC_RESET scan returns a 155-bit all-ones image, the SCRATCH[11] write of "
            "0x5C5C0B01 completes with SUCCESS and dmcontrol.dmactive reads 1 through the SEP STAP",
        ),
        (
            "CHK-DBG-IC-SEP-POSITION",
            "CHK-DBG-IC-SEP-POSITION",
            "update 1 (bit 14 = 0, bit 13 = 1) leaves sep_reset_n_o at 1 and SEP cold scratch "
            "word 0 at 0x5EC01D5E; update 2 (bits 13 and 14 = 0) takes sep_reset_n_o to 0; "
            "the capture has exactly bits 13 and 14 clear",
        ),
        (
            "CHK-DBG-IC-SEP-QUIESCE",
            "CHK-DBG-IC-SEP-QUIESCE",
            "cold scratch word 0 reads 0x5EC01D5E over the system bus with sep_reset_n_o at 1 "
            "and obs_sep_clk_o at both levels before the override and again after "
            "Test-Logic-Reset and a STAP re-select with no override engaged; after the override "
            "sep_reset_n_o reads 0 on every one of 2000 hold samples with obs_sep_clk_o at both "
            "levels; sep_trace_valid_o counts are measured and logged only",
        ),
        (
            "CHK-DBG-IC-SEP-ISOLATION",
            "CHK-DBG-IC-SEP-ISOLATION",
            "during the SEP override jtag_ic_reset_ext_o reads ovrd 0 and val 1, "
            "rst_primary_smc_clk_no reads 1 on every sample of its window and the SMC fabric "
            "read of 0xC00390D8 completes with SUCCESS and returns 0x5C5C0B01; the external "
            "control leg drives ovrd 1 and val 0 and releases to ovrd 0",
        ),
        (
            "CHK-DBG-IC-SEP-HOLD-TLR",
            "CHK-DBG-IC-SEP-HOLD-TLR",
            "with reset_hold 1 Test-Logic-Reset returns sep_reset_n_o to 1, the capture is "
            "all ones, cold scratch word 0 reads 0 and 0x5EC02D5E reads back; with reset_hold 0 "
            "sep_reset_n_o stays 0 on 400 samples and the capture clears bits 0, 13 and 14",
        ),
        (
            "CHK-DBG-IC-SEP-RELEASE",
            "CHK-DBG-IC-SEP-RELEASE",
            "reset_enable written 1 first returns sep_reset_n_o to 1, it stays 1 on 200 "
            "samples after reset_control is written 1, the capture clears only bit 0, cold "
            "scratch word 0 reads 0 and 0x5EC03D5E reads back",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered sim-time fence S1<...<S11<PASS, the pass point is stamped after the last "
            "step and every step S1 to S10 has a nonzero scan count",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "the sensing wait, the fabric status polls, the reset and external-output waits, the "
            "system-bus completion polls and the dmi retry loops finish inside their bounds "
            "with a recorded last state and the stated site count per kind",
        ),
    ],
    "smu_smc_dm_test_rst_bypass_test": [
        (
            "CHK-SMC-DM-TEST-RST-MUX",
            "CHK-SMC-DM-TEST-RST-MUX",
            "at every clk_ref_i edge the reset of the SMC debug module equals RESET_CTRL "
            "debug_reset_n in functional mode and scan_rst_ni in test mode; all three modes "
            "are sampled, after each return to functional mode the reset and dmactive read 0, "
            "and at the end the reset follows a RESET_CTRL write of bit 24 to 1 and back to 0, and "
            "stays at 1 while scan_rst_ni is low in functional mode",
        ),
        (
            "CHK-SMC-DM-TEST-RST-LANE",
            "CHK-SMC-DM-TEST-RST-LANE",
            "after the eFuse sense of each round lcc_feat_ctrl_o and "
            "lcc_dbg_disable_stap_smc_o equal the values of the eFuse image, all features "
            "enabled and the SMC STAP disable at 0; scan_rst_ni low in test mode returns the "
            "disable to 1",
        ),
        (
            "CHK-SMC-DM-TEST-RST-GATE",
            "CHK-SMC-DM-TEST-RST-GATE",
            "at every clk_ref_i edge with lcc_dbg_disable_stap_smc_o at 1 the SMC STAP host "
            "TMS is parked, its TDO enable is 0 and dmactive is 0",
        ),
        (
            "CHK-SMC-DM-TEST-RST-CHAIN",
            "CHK-SMC-DM-TEST-RST-CHAIN",
            "a random marker comes back from TDI to TDO after the length of the PTAP 3DCR, the "
            "SIB bits and the IDCODE register of the SMC TAP",
        ),
        (
            "CHK-SMC-DM-TEST-RST-ACCESS",
            "CHK-SMC-DM-TEST-RST-ACCESS",
            "the DMI write of dmactive with a random hart selection reads back with op 0, "
            "dmstatus reads version 2 with op 0, and dmactive of the debug module reads 1, "
            "with RESET_CTRL debug_reset_n at 0",
        ),
        (
            "CHK-SMC-DM-TEST-RST-IDCODE",
            "CHK-SMC-DM-TEST-RST-IDCODE",
            "the primary TAP returns the documented IDCODE before test mode, in test mode and "
            "after each round",
        ),
        (
            "CHK-DTP-TAP-TEST-RST-TLR",
            "CHK-DTP-TAP-TEST-RST-TLR",
            "after a TMS reset of the primary TAP the scan returns the marker one bit late in "
            "test mode, where BYPASS stays selected, and the documented IDCODE before test mode "
            "and after each round",
        ),
        (
            "CHK-OVERLAP-JTAG-SCAN-RST",
            "CHK-OVERLAP-JTAG-SCAN-RST",
            "scan_rst_ni falls during a DMI scan: at least one TCK edge of the scan falls while "
            "scan_rst_ni is low",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "the steps have rising time stamps and each step before the last has at least one scan",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "the waits for the eFuse sense, the reset releases, the interrupted scans, the DMI "
            "responses, the JTAG2AXI gate and the RESET_CTRL accesses end inside their bounds, "
            "with the planned number of waits per kind",
        ),
    ],
    "smu_smc_dm_test_rst_bypass_stap_dis_test": [
        (
            "CHK-SMC-DM-TEST-RST-MUX",
            "CHK-SMC-DM-TEST-RST-MUX",
            "at every clk_ref_i edge the reset of the SMC debug module equals RESET_CTRL "
            "debug_reset_n in functional mode and scan_rst_ni in test mode; all three modes "
            "are sampled, and after each return to functional mode the reset and dmactive read "
            "0",
        ),
        (
            "CHK-SMC-DM-TEST-RST-LANE",
            "CHK-SMC-DM-TEST-RST-LANE",
            "after the eFuse sense of each round lcc_feat_ctrl_o and "
            "lcc_dbg_disable_stap_smc_o equal the values of the eFuse image, feature-control "
            "bit 1 clear and the SMC STAP disable at 1; the disable is 1 while scan_rst_ni is "
            "low in test mode",
        ),
        (
            "CHK-SMC-DM-TEST-RST-GATE",
            "CHK-SMC-DM-TEST-RST-GATE",
            "at every clk_ref_i edge with lcc_dbg_disable_stap_smc_o at 1 the SMC STAP host "
            "TMS is parked, its TDO enable is 0 and dmactive is 0, with TCK edges of JTAG "
            "scans in test mode among those samples",
        ),
        (
            "CHK-SMC-DM-TEST-RST-CHAIN",
            "CHK-SMC-DM-TEST-RST-CHAIN",
            "a random marker comes back from TDI to TDO after the length of the PTAP 3DCR and "
            "the SIB bits only",
        ),
        (
            "CHK-SMC-DM-TEST-RST-ACCESS",
            "CHK-SMC-DM-TEST-RST-ACCESS",
            "after the same select scans and a DMI write of dmactive, dmactive of the debug "
            "module reads 0 and the module is out of reset, with RESET_CTRL debug_reset_n at 0",
        ),
        (
            "CHK-SMC-DM-TEST-RST-IDCODE",
            "CHK-SMC-DM-TEST-RST-IDCODE",
            "the primary TAP returns the documented IDCODE before test mode, in test mode and "
            "after each round",
        ),
        (
            "CHK-DTP-TAP-TEST-RST-TLR",
            "CHK-DTP-TAP-TEST-RST-TLR",
            "after a TMS reset of the primary TAP the scan returns the marker one bit late in "
            "test mode, where BYPASS stays selected, and the documented IDCODE before test mode "
            "and after each round",
        ),
        (
            "CHK-OVERLAP-JTAG-SCAN-RST",
            "CHK-OVERLAP-JTAG-SCAN-RST",
            "scan_rst_ni falls during a DMI scan: at least one TCK edge of the scan falls while "
            "scan_rst_ni is low",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "the steps have rising time stamps and each step before the last has at least one scan",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "the waits for the eFuse sense, the reset releases and the interrupted scans end "
            "inside their bounds, with the planned number of waits per kind",
        ),
    ],
    "smu_dtp_smc_dm_dmi_test": [
        (
            "CHK-DBG-SMC-DM-SETUP",
            "CHK-DBG-SMC-DM-SETUP",
            "the gate tap reads 0 before the first bridge scan, IDCODE reads the documented value, "
            "the launch counter baselines are sampled, tb_stap_smc_tms stays parked while the SMC "
            "STAP is unselected and follows jtag_tms edge for edge after TAP_3DCR with no TCK "
            "mismatch",
        ),
        (
            "CHK-DBG-SMC-DM-RESET-HELD",
            "CHK-DBG-SMC-DM-RESET-HELD",
            "RESET_CTRL reads bit 24 = 0 and its bits 3:0 and bit 8 are logged; the dmi write and "
            "two dmi reads while the debug module is held complete inside the retry bound with "
            "the write status logged; the IDCODE after them equals the first",
        ),
        (
            "CHK-DBG-SMC-DM-RELEASE",
            "CHK-DBG-SMC-DM-RELEASE",
            "the RESET_CTRL write with bit 24 set completes with SUCCESS with the AW and B "
            "counters each up by 1 and the read back has bit 24 = 1 with bits 8:0 equal to the "
            "value read while held",
        ),
        (
            "CHK-DBG-SMC-DM-DMACTIVE",
            "CHK-DBG-SMC-DM-DMACTIVE",
            "after the release the dmi write of dmcontrol = 1 reads back dmactive = 1 inside the "
            "retry bound",
        ),
        (
            "CHK-DBG-SMC-DM-DMSTATUS",
            "CHK-DBG-SMC-DM-DMSTATUS",
            "the dtmcs scan completes and its abits size the dmi scans; dmstatus reads version 2, "
            "authenticated 1, hasresethaltreq 1, impebreak 1 and confstrptrvalid 0, each compared "
            "separately",
        ),
        (
            "CHK-DBG-SMC-DM-RESET-CONTRAST",
            "CHK-DBG-SMC-DM-RESET-CONTRAST",
            "while RESET_CTRL bit 24 reads 0 the dmi read of dmcontrol after the write of "
            "dmactive = 1 does not answer op 0 with dmactive 1 and the dmi read of dmstatus does "
            "not answer op 0 with version 2; after the write that sets bit 24 the same reads "
            "answer op 0 with dmactive 1 and op 0 with version 2; the held op values are logged "
            "(op 1 is reserved in External Debug 0.13)",
        ),
        (
            "CHK-DBG-SMC-DM-SBCS",
            "CHK-DBG-SMC-DM-SBCS",
            "sbcs reads sbversion 1, sbasize 56, sbaccess8, sbaccess16, sbaccess32 and "
            "sbaccess64 1 "
            "and sbaccess128 0, each compared separately",
        ),
        (
            "CHK-DBG-SMC-DM-SBA-WRITE",
            "CHK-DBG-SMC-DM-SBA-WRITE",
            "the 32-bit system-bus write of 0x5BA0F15E to SCRATCH[15] (0xC00390F8) completes with "
            "sbbusy 0, sberror 0 and sbbusyerror 0 inside the poll bound",
        ),
        (
            "CHK-DBG-SMC-DM-SBA-READ",
            "CHK-DBG-SMC-DM-SBA-READ",
            "the fabric read of 0xC00390F8 completes with SUCCESS with 0x5BA0F15E, the "
            "system-bus read of SCRATCH[14] (0xC00390F0) returns 0x0ECCA114 written over the "
            "fabric first and the system-bus read of 0xC00390F8 then returns 0x5BA0F15E, with "
            "sbbusy, sberror and sbbusyerror 0 after each",
        ),
        (
            "CHK-DBG-SMC-DM-SBA-PATH",
            "CHK-DBG-SMC-DM-SBA-PATH",
            "the DTP-to-SMC AW, AR and B counters stay flat across the system-bus write and both "
            "system-bus reads and rise by exactly 1 for each of the fabric write of 0x0ECCA114 and "
            "the fabric read of 0xC00390F8",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered sim-time fence S1<...<S11<PASS, the pass point is stamped after the last "
            "step and every step S1 to S10 has a nonzero scan count",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "the gate wait, the five fabric status polls, the sixteen dmi retry loops and the "
            "three sbbusy polls finish inside their bounds with a recorded last state and the "
            "stated site count per kind",
        ),
    ],
    "smu_smc_warm_reset_register_retention_test": [
        (
            "CHK-WARM-RET-NO-RESENSE",
            "CHK-WARM-RET-NO-RESENSE",
            "the real cold-boot sense rose once over one eFuse shim read command before S1; "
            "smc_fuse_sense_done_o reads 1 at every clk_smu_i sample from S2 to S10 while the "
            "warm reset reads 0 inside the window, and no shim read command is issued there",
        ),
        (
            "CHK-WARM-RET-SSCFG",
            "CHK-WARM-RET-SSCFG",
            "SS_CONFIG reads its non-zero pattern before and after the CORE0 watchdog "
            "warm reset, and the value read before differs from the reset value 0",
        ),
        (
            "CHK-WARM-RET-SSCOLD",
            "CHK-WARM-RET-SSCOLD",
            "SS_COLD_RESET_N reads its non-zero pattern before and after the warm "
            "reset, and the value read before differs from the reset value 0",
        ),
        (
            "CHK-WARM-RET-SSWARM",
            "CHK-WARM-RET-SSWARM",
            "SS_WARM_RESET_N reads its pattern before and after the warm reset, and the "
            "value read before differs from the reset value 0xFFFFFFFF",
        ),
        (
            "CHK-WARM-RET-ISO",
            "CHK-WARM-RET-ISO",
            "ISOLATE_REQ_REG and ISOLATE_REQ_FLR_COUNTER_VALUE each read their non-zero "
            "value before and after the warm reset, and each value read before differs "
            "from the reset value 0",
        ),
        (
            "CHK-WARM-RET-WDT-RETURN",
            "CHK-WARM-RET-WDT-RETURN",
            "CORE0 CMP reads the armed value and CTRL the WDOGRSTEN, WDOGENALWAYS and "
            "WDOGZEROCMP bits before the event; after it CMP reads 0x1000 and CTRL "
            "reads 0",
        ),
        (
            "CHK-WARM-RET-EVENT",
            "CHK-WARM-RET-EVENT",
            "after the CTRL arming write, the second timeout reads 1 no earlier than CMP + "
            "WDT_TIMEOUT (65552) clk_smu_i cycles after that write began and the warm reset "
            "probe reads 0 no earlier than that rise, within their bounded waits, with both at "
            "idle at the last sample before that write",
        ),
        (
            "CHK-WARM-RET-PRIMARY-STAY",
            "CHK-WARM-RET-PRIMARY-STAY",
            "rst_primary_smc_clk_n_o and rst_cold_n_o read 1 at every clk_smu_i sample "
            "from S2 to S10 with no sampling gap, while the warm reset reads 0 inside "
            "the window",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered simulation-time fence S1<S2<S3<S4<S5<S7<S8<S9<S10<S11; the PASS "
            "stamp is two clk_smu_i cycles after S10",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "five bounded waits in three kinds (sense 1, event 2, release 2), none expired, "
            "with the bound, cycles used and last state recorded, no unresolved probe sample",
        ),
    ],
    "smu_dtp_jtag2axi_smc_reset_inflight_test": [
        (
            "CHK-J2A-RV-BASELINE",
            "CHK-J2A-RV-BASELINE",
            "the JTAG2AXI read of RESET_VECTOR[0] out of reset completes OKAY with 0xC0040000, "
            "and the ISOLATE_REQ_REG and SS_CONFIG pattern writes complete OKAY and read back",
        ),
        (
            "CHK-J2A-DURING-COOL",
            "CHK-J2A-DURING-COOL",
            "obs_smc_rst_n_o reads 0 at the Update-DR of the read and the write and at every "
            "clk_smu sample until the scheduled release, for the pin and the FLR cool reset; "
            "no AW or AR reaches the bridge's port and the bridge reads its reset state after "
            "each release",
        ),
        (
            "CHK-J2A-MID-RELEASE",
            "CHK-J2A-MID-RELEASE",
            "for the 0, 8 and 32 TCK offsets the primary reset reads 0 at the launching "
            "Update-DR and rises before the status poll ends; no AW or AR reaches the bridge's "
            "port, and the bridge reads its reset state after the rise",
        ),
        (
            "CHK-J2A-POST-RESET-VALUES",
            "CHK-J2A-POST-RESET-VALUES",
            "after the resets the SS_CONFIG read completes OKAY with 0x0 and the ISOLATE_REQ_REG "
            "read completes OKAY with its written pattern",
        ),
        (
            "CHK-J2A-FRESH-ACCESS",
            "CHK-J2A-FRESH-ACCESS",
            "the fresh SCRATCH[0] write completes OKAY, its readback completes OKAY with the "
            "written word and RESET_VECTOR[0] reads 0xC0040000",
        ),
        (
            "CHK-J2A-DURING-WARM",
            "CHK-J2A-DURING-WARM",
            "the warm probe reads 0 and the primary reset 1 at the launching Update-DR, the "
            "primary reset reads 1 from arming to the warm release, the read completes OKAY "
            "with the SS_CONFIG pattern, and dmactive reads 1 after the warm release",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "ordered simulation-time fence SETUP < BASELINE < DURING_COOL < MID_RELEASE < POST < "
            "FRESH < DURING_WARM < PASS, each term with a non-zero JTAG2AXI operation count",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "37 bounded waits in four kinds (capture 18, in-reset capture 7, reset 10, warm 2) "
            "logged with bound, used and last state; no graded wait expired and no probe "
            "sample was unresolved",
        ),
    ],
    "smu_ext_in_error_inject_rand_test": [
        (
            "CHK-EXTERR-RESP",
            "CHK-EXTERR-RESP",
            "a responder SLVERR or DECERR on the single beat of a JTAG2AXI read or write at the "
            "cell's address reaches the bridge port as that code with bridge status "
            "J2A_STATUS_DECERR, and on a SEP system-bus read or "
            "write reads a non-zero sbcs.sberror, on each pinned and drawn bridge and SEP cell",
        ),
        (
            "CHK-EXTERR-BEAT",
            "CHK-EXTERR-BEAT",
            "the u_axi_out_if tap shows the armed code on the chosen beat only: the one R or B of "
            "a single access, the R beat k of the iDMA read burst with OKAY on its other beats, "
            "or the one B of the iDMA write burst whose W beat k lies at the armed word; the "
            "inject is consumed",
        ),
        (
            "CHK-EXTERR-IDMA",
            "CHK-EXTERR-IDMA",
            "the iDMA copy with the errored beat retires once in DONE_0; the destination word of "
            "an errored read beat holds the data the responder returned with the error, the word "
            "of an errored write beat, which the responder does not store, keeps its cleared "
            "value, and every other word holds the source image",
        ),
        (
            "CHK-EXTERR-NOXBAR",
            "CHK-EXTERR-NOXBAR",
            "with the hook disarmed the same access answers OKAY at the initiator with the bytes "
            "the responder holds, its address phases reach u_axi_out_if and every R and B beat "
            "there is OKAY (the iDMA copy retires its id with the source bytes)",
        ),
        (
            "CHK-EXTERR-RECOVER",
            "CHK-EXTERR-RECOVER",
            "after the injection a write and a read at the injected word answer OKAY, the read "
            "returns the bytes written and the responder holds them (the iDMA cells recover "
            "through the JTAG2AXI bridge)",
        ),
        (
            "CHK-EXTERR-INBOUND",
            "CHK-EXTERR-INBOUND",
            "a read inject armed at the word of an ext_in read outside both apertures is still "
            "armed after that read and is consumed by the next JTAG2AXI read there, which reads "
            "J2A_STATUS_DECERR with the code on the bridge port and on the tap",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "the steps in the order of the plan (S1, per cell CTRL, ERR, REC, INB, SEP, PASS), "
            "every cell injected and recovered, SLVERR and DECERR both injected; the step "
            "stamps are logged, not compared",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every JTAG2AXI poll, system-bus wait, iDMA DONE poll and external-response wait "
            "records its use in the unit of its bound (polls, clk_smu_i cycles, ns) and finishes "
            "inside it with a recorded last state, four tap waits per cell plus one and two iDMA "
            "DONE polls per iDMA cell",
        ),
    ],
    "smu_reset_retention_matrix_rand_test": [
        (
            "CHK-RETMX-CLEARED",
            "CHK-RETMX-CLEARED",
            "each register of a bank in the drawn kind's reset domain, read back as its drawn "
            "pattern before the reset, reads its reset value after it: WDT_TIMEOUT after the cool "
            "and cold kinds and SS_WARM_RESET_N after the cold kind on every simulator, the "
            "all-zero reset values on a four-state simulator only (printed on Verilator)",
        ),
        (
            "CHK-RETMX-KEPT",
            "CHK-RETMX-KEPT",
            "each register outside the drawn kind's reset domain reads its drawn pattern after "
            "the reset: the isolation bank across the cool kind and every register across the "
            "warm kind, WDT_TIMEOUT there at the arming count the leaf programmed",
        ),
        (
            "CHK-RETMX-ISOLATE-ALIVE",
            "CHK-RETMX-ISOLATE-ALIVE",
            "the drawn set ISOLATE_REQ_REG bit holds tb_isolate_req at 1 on every clk_smu_i edge "
            "through the cool reset and after it, and reads the reset-value OR, 0, after the cold "
            "reset; the ss_reset_ctrl_o lane is logged only",
        ),
        (
            "CHK-RETMX-RESETVAL",
            "CHK-RETMX-RESETVAL",
            "SS_WARM_RESET_N reads all ones after the cold kind, away from its drawn pattern; "
            "SS_COLD_RESET_N 0 after the cool and cold kinds on a four-state simulator only",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "one primary reset assertion in the cool and the cold clk_smu_i trace, one warm reset "
            "assertion and no primary assertion in the warm trace; the registers programmed and "
            "read per kind are logged, not compared",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every reset-assertion, reset-release, watchdog-event and re-init wait finishes "
            "inside its bound with its clk_smu_i cycles and last state recorded and none expires; "
            "the JTAG2AXI record carries the most status polls one access used against the "
            "128-poll limit",
        ),
    ],
    "smu_filter_match_priority_rand_test": [
        (
            "CHK-FMATCH-ADMIT",
            "CHK-FMATCH-ADMIT",
            "on each instance the lower drawn entry with every term satisfied and both permissions "
            "set over the higher drawn entry denying both on one window admits an AW then an AR at "
            "both window edges with the written bytes read back, and every programmed START_ADDR, "
            "END_ADDR and FILTER_CONFIG field reads back the value written, or the granule edges "
            "the write-back sets where START_ADDR and END_ADDR shared one granule",
        ),
        (
            "CHK-FMATCH-TERMS",
            "CHK-FMATCH-TERMS",
            "with the lower drawn entry alone, entry_enabled 0 and the range one granule up and "
            "down at both granules (and on SYS_IN allow_ns, src_id from the wildcard and "
            "from the equal value at each allow_ns and allow_burst pair, and allow_burst at each "
            "allow_ns with src_id wildcard and equal) each broken alone give the unmatched verdict "
            "of the instance (blocked on SYS_IN and SEP outbound, admitted on SMC outbound) and "
            "the restored term the entry's verdict; an "
            "iDMA copy lands under allow_burst 0 and no AW of it reaches the denied page under "
            "allow_burst 1",
        ),
        (
            "CHK-FMATCH-PRIORITY",
            "CHK-FMATCH-PRIORITY",
            "on each instance the lower drawn entry clearing the drawn channel's permission over "
            "the higher drawn entry permitting both blocks that channel and admits the other, "
            "programmed lower-first and higher-first, both entries' registers read back as "
            "programmed before the access",
        ),
        (
            "CHK-FMATCH-PERM",
            "CHK-FMATCH-PERM",
            "on each instance read_allowed 0 with write_allowed 1 blocks AR and admits AW, and the "
            "reverse pair blocks AW and admits AR, at the lower drawn entry",
        ),
        (
            "CHK-FMATCH-WILDCARD",
            "CHK-FMATCH-WILDCARD",
            "src_id 0 at the lower drawn SYS_IN entry admits AxUSER[3:0] 0, 15 and two drawn "
            "values; src_id 0 entries match the bridge and the iDMA (SMC outbound refusals) and "
            "the SEP system bus (SEP outbound admits)",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "an access in each of S2..S13 and an admitted and a blocked access per instance; the "
            "step stamps and the seed are logged, not compared",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every JTAG2AXI, iDMA DONE, system-bus busy, responder-observation and external "
            "response wait records its use in the unit of its bound and finishes inside it with a "
            "recorded last state; only the refused iDMA copy's DONE poll expires, as its measured "
            "outcome; six labels",
        ),
    ],
    "smu_remap_attr_rand_test": [
        (
            "CHK-RMAPA-TRANSLATE",
            "CHK-RMAPA-TRANSLATE",
            "the access at start_addr of the drawn valid alias region, at the pinned and at the "
            "drawn cacheable value, leaves on AW and AR at the input address plus the drawn offset "
            "with the low 12 bits kept, the responder holds the written bytes there and the read "
            "returns them; with valid cleared after programming it leaves at its own address",
        ),
        (
            "CHK-RMAPA-CACHE",
            "CHK-RMAPA-CACHE",
            "alias hits carry AW and AR AxCACHE equal to the pinned or drawn cacheable value, each "
            "differing from the reference AxCACHE; the misses at the drawn edges and the "
            "valid-cleared access carry the AW and AR AxCACHE of the reference access; the edge "
            "hits of alias region 0 carry 15 and of region 7 carry 0, their misses the reference",
        ),
        (
            "CHK-RMAPA-EDGE",
            "CHK-RMAPA-EDGE",
            "one granule below end_addr hits and end_addr and one granule below start_addr miss on "
            "the drawn alias region and on alias regions 0 and 7; the last word inside each drawn "
            "output window and inside AP and STEE window 1 hits and the first word past it leaves "
            "at its own address",
        ),
        (
            "CHK-RMAPA-OUTPUT",
            "CHK-RMAPA-OUTPUT",
            "the drawn word of each drawn AP and STEE region and of AP and STEE region 1 leaves at "
            "the drawn offset plus its 19 in-window bits, held by the responder and read "
            "back; with valid cleared it leaves unchanged, graded at region 1 and at a drawn index "
            "other than 7 (a drawn 7 is logged)",
        ),
        (
            "CHK-RMAPA-READBACK",
            "CHK-RMAPA-READBACK",
            "alias START, END and ATTRS (pinned cacheable, drawn cacheable, valid cleared) of the "
            "drawn region, START, END and ATTRS of the second alias region and of alias regions 0 "
            "and 7, and ATTRS of each drawn output region and of output region 1 of each table "
            "(valid set and cleared) read back the values written",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "77 JTAG2AXI and 58 system-bus accesses, an access in each of S1..S10, at least one "
            "hit, one miss and one graded valid-cleared cell at a drawn output index; the step "
            "stamps are logged, not compared",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every JTAG2AXI poll, system-bus busy poll, responder observation and logged-cell wait "
            "records its use in the unit of its bound and finishes inside it with a recorded last "
            "state, none expires, four labels",
        ),
    ],
    "smu_lc_disable_vector_matrix_test": [
        (
            "CHK-LCVEC-FEAT",
            "CHK-LCVEC-FEAT",
            "lcc_feat_ctrl_o equals the profile-table word of the file's image and SIP_DIS / "
            "SYS_DIS pair read from the file: TEST_DEV ~(SIP_DIS | SYS_DIS) in every group, PROD "
            "the debug groups 0 and Function ~(SIP_DIS | SYS_DIS)",
        ),
        (
            "CHK-LCVEC-READBACK",
            "CHK-LCVEC-READBACK",
            "under sep_efuse_shadow_lc_test_dev.preload LC_STATE and the two words of SIP_DIS and "
            "SYS_DIS read over the SEP debug system bus equal the file's words; under every other "
            "file the read-back's request scans over the shut SEP debug STAP reach no SEP TAP: no "
            "host TMS edge, host TMS parked at 1, no TDO-enable high, the PTAP TMS moving",
        ),
        (
            "CHK-LCVEC-SHUT",
            "CHK-LCVEC-SHUT",
            "the set of walked paths that admit nothing (I/O STAP, SMC fabric bridge, SEP debug "
            "STAP, secure DFT SIB) equals the set the profile and DTP path feature-gates tables "
            "shut for the file, all four paths classified",
        ),
        (
            "CHK-LCVEC-OPEN",
            "CHK-LCVEC-OPEN",
            "the set of walked paths that admit equals the set the tables open; where it is empty "
            "(TEST_DEV every-bit file, every PROD file) the DBG_1 and DBG_2 bits of "
            "lcc_feat_ctrl_o are all 0",
        ),
        (
            "CHK-LCVEC-IMAGE",
            "CHK-LCVEC-IMAGE",
            "on the last clk_smu_i edge before sep_fuse_sense_done_o rises lc_state_o reads the "
            "INVALID word 0x0F and lcc_feat_ctrl_o 0; after the sense lc_state_o equals the "
            "file's image word (0xF0 TEST_DEV, 0xE1 PROD) and lc_sigint_err_o reads 0",
        ),
        (
            "CHK-NONVAC",
            "CHK-NONVAC",
            "four paths classified, a shut path on every file but the TEST_DEV no-bit file and an "
            "open path on every TEST_DEV file whose pair leaves a group open; the step stamps are "
            "logged, not compared",
        ),
        (
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS",
            "every sense, STAP-window, iJTAG-window, read-back-window and system-bus wait "
            "finishes inside its bound with a recorded last state, none expired; the two fabric "
            "windows are fixed observation windows, expiry not applicable; the recorded labels "
            "the set the file's steps name",
        ),
    ],
}


def primary_token(testcase: str) -> str | None:
    rows = TEST_EVIDENCE.get(testcase)
    return rows[0][1] if rows else None


def tokens_for(testcase: str) -> list[str]:
    return [t for _, t, _ in TEST_EVIDENCE.get(testcase, [])]
