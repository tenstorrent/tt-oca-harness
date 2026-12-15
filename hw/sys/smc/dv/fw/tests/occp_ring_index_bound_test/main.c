/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/*
 * Checks that the ROM never indexes a status ring through an out-of-range head or tail. At each
 * phase the leaf publishes in scratch 15, the testbench compares both rings with its model over
 * AXI, writes the next bad header word and acknowledges in scratch 10. With a bad SMC header the
 * leaf first reads the SMC ring with GetStatus, which must return the empty value 0, and lets
 * the testbench confirm that the read changed no ring word; it then makes the ROM write SMC ring
 * entries with a refused ReadData, which must restart the ring at slot 0, so GetStatus must
 * return those two entries in order and then 0. With a bad SEP header GetStatus 0x8000 must
 * return 0; with valid SEP indexes over one filled slot it must return that slot. Once the
 * testbench restores the headers, the next refusal must reach the SMC ring at its old head.
 */

#include "occp_test_common.h"
#include "smc_test.h"

/* Controller scratch words shared with smc_occp_ring_index_bound_test.py. */
#define PHASE_SCRATCH 15
#define ACK_SCRATCH 10
#define PHASE_SMC_HEAD 0x52490100u
#define PHASE_SMC_TAIL 0x52490200u
#define PHASE_SMC_HEAD_ABOVE 0x52490300u
#define PHASE_SMC_TAIL_ABOVE 0x52490400u
#define PHASE_NUM_ENTRIES_HEAD 0x52490500u
#define PHASE_NUM_ENTRIES_TAIL 0x52490600u
#define PHASE_SEP_HEAD 0x52490700u
#define PHASE_SEP_TAIL 0x52490800u
#define PHASE_SEP_READ 0x52490900u
#define PHASE_RESTORED 0x52490A00u
/* Added to an SMC phase once GetStatus 0x8001 has read through the bad header. */
#define PHASE_READ_DONE 0x80u
#define SUMMARY_MAGIC 0x52495300u
#define ACK_POLLS 1000000u
/* The word the testbench stores in the one SEP slot between the valid SEP indexes. */
#define SEP_SLOT_FILL 0x5A5AC3C3u

/* SMC BL0 error entries of a refused ReadData, both with access-violation detail 0x2. */
#define SMC_ERROR_ENTRY(code) \
    (((uint32_t)OCCP_STATUS_MSG_ERROR << 24) | ((uint32_t)OCCP_FW_ID_SMC_BL0 << 16) | (code))
#define ACCESS_VIOLATION 0x2u
#define READ_DENIED_ENTRY \
    SMC_ERROR_ENTRY(OCCP_SPEC_ERROR_READ_ACCESS_DENIED | (ACCESS_VIOLATION << 8))
#define CMD_FAILED_ENTRY SMC_ERROR_ENTRY(OCCP_SPEC_ERROR_CMD_FAILED | ACCESS_VIOLATION)

#define MAX_ENTRIES 64

static test_context_t ctx;
static uint32_t drained[MAX_ENTRIES];

static void publish_phase(uint32_t phase) {
    simputshex32("Phase published for the testbench: 0x", phase);
    write_scratch(PHASE_SCRATCH, phase);
    for (uint32_t i = 0; i < ACK_POLLS; i++) {
        if (read_scratch(ACK_SCRATCH) == phase) {
            return;
        }
    }
    simputshex32("FAIL: the testbench never acknowledged phase 0x", phase);
    test_fail(0);
}

/* Five consecutive errors unlatch the interface; a successful command clears the count. */
static void keep_latched(void) {
    uint32_t version = 0;
    if (occp_send_get_version_command(&ctx, ctx.slave_addr, &version) != OCCP_SUCCESS) {
        simputs("FAIL: GetVersion was not accepted\n");
        test_fail(0);
    }
}

/* The ROM writes READ_DENIED and CMD_FAILED for this refusal. */
static void provoke_status_entries(void) {
    uint32_t sink = 0;
    ctx.exp_response_code = OCCP_INVALID_ADDRESS;
    int rc = occp_send_read_command(&ctx, ctx.slave_addr, OCCP_SMC_STATUS_RING_ADDR,
                                    (uint8_t *)&sink, sizeof(sink));
    ctx.exp_response_code = OCCP_ERROR_NONE;
    if (rc != OCCP_SUCCESS) {
        simputs("FAIL: ReadData at the SMC ring did not return Invalid_Address (0x06)\n");
        test_fail(0);
    }
    keep_latched();
}

static void expect_status(bool sep, uint32_t want, const char *what) {
    uint32_t status = ~want;
    int rc = sep ? occp_send_get_sep_status_command(&ctx, ctx.slave_addr, &status)
                 : occp_send_get_smc_status_command(&ctx, ctx.slave_addr, &status);
    if (rc != OCCP_SUCCESS || status != want) {
        simputs("FAIL: ");
        simputs(what);
        simputshex32(" returned 0x", status);
        simputshex32("  want: 0x", want);
        simputshex32("  rc: ", (uint32_t)rc);
        test_fail(0);
    }
    simputs("CHK: ");
    simputs(what);
    simputshex32(" returned 0x", status);
}

static void expect_empty(bool sep, const char *what) {
    expect_status(sep, 0, what);
}

/*
 * The SMC header the testbench wrote for this phase is out of range: a read returns nothing, and
 * the refusal's two entries restart the ring.
 */
static void check_smc_case(uint32_t phase, const char *read_what) {
    publish_phase(phase);
    expect_empty(false, read_what);
    publish_phase(phase | PHASE_READ_DONE);
    provoke_status_entries();
    expect_status(false, READ_DENIED_ENTRY, "GetStatus 0x8001 after the restart, first entry");
    expect_status(false, CMD_FAILED_ENTRY, "GetStatus 0x8001 after the restart, second entry");
    expect_empty(false, "GetStatus 0x8001 after the restart's two entries");
}

static uint32_t drain_smc_ring(void) {
    uint32_t n = 0;
    for (;;) {
        uint32_t status = 0;
        if (occp_send_get_smc_status_command(&ctx, ctx.slave_addr, &status) != OCCP_SUCCESS) {
            simputshex32("FAIL: GetStatus 0x8001 failed after entries: ", n);
            test_fail(0);
        }
        if (status == 0) {
            return n;
        }
        if (n == MAX_ENTRIES) {
            simputshex32("FAIL: status ring still not empty after entries: ", n);
            test_fail(0);
        }
        drained[n++] = status;
        simputshex32("RAW status entry: 0x", status);
    }
}

static void check_recorded_again(uint32_t n) {
    if (n != 2 || drained[0] != READ_DENIED_ENTRY || drained[1] != CMD_FAILED_ENTRY) {
        simputshex32("FAIL: drained entries after the restore: ", n);
        simputshex32("  first:  0x", n > 0 ? drained[0] : 0);
        simputshex32("  second: 0x", n > 1 ? drained[1] : 0);
        simputshex32("  want:   0x", READ_DENIED_ENTRY);
        simputshex32("  then:   0x", CMD_FAILED_ENTRY);
        test_fail(0);
    }
    simputs("CHK: after the restore the SMC ring holds exactly the refusal's two entries\n");
}

int main(void) {
    init_test(0);
    simputs("=== OCCP Status Ring Index Bound Test ===\n");

    if (!initialize_interface(&ctx)) {
        simputs("FAIL: Interface initialization failed\n");
        test_fail(0);
    }
    if (ctx.status_reporting_disabled) {
        simputs("FAIL: STATUS_RPT_DISABLE is set; this leaf reads the status rings\n");
        test_fail(0);
    }

    keep_latched();
    simputshex32("Boot entries drained before the first phase: ", drain_smc_ring());

    check_smc_case(PHASE_SMC_HEAD, "GetStatus 0x8001 with the SMC head at 512");
    check_smc_case(PHASE_SMC_TAIL, "GetStatus 0x8001 with the SMC tail at 512");
    check_smc_case(PHASE_SMC_HEAD_ABOVE, "GetStatus 0x8001 with the SMC head above 512");
    check_smc_case(PHASE_SMC_TAIL_ABOVE, "GetStatus 0x8001 with the SMC tail above 512");
    check_smc_case(PHASE_NUM_ENTRIES_HEAD,
                   "GetStatus 0x8001 with the SMC head at 512 and num_entries above it");
    check_smc_case(PHASE_NUM_ENTRIES_TAIL,
                   "GetStatus 0x8001 with the SMC tail at 512 and num_entries above it");

    publish_phase(PHASE_SEP_HEAD);
    expect_empty(true, "GetStatus 0x8000 with the SEP head at 512");

    publish_phase(PHASE_SEP_TAIL);
    expect_empty(true, "GetStatus 0x8000 with the SEP tail at 512");

    publish_phase(PHASE_SEP_READ);
    expect_status(true, SEP_SLOT_FILL, "GetStatus 0x8000 with one entry between valid SEP indexes");
    expect_empty(true, "GetStatus 0x8000 after the SEP entry was read");

    publish_phase(PHASE_RESTORED);
    provoke_status_entries();
    uint32_t n = drain_smc_ring();
    check_recorded_again(n);
    expect_empty(true, "GetStatus 0x8000 with the SEP header restored");

    write_scratch(PHASE_SCRATCH, SUMMARY_MAGIC | n);
    simputs("OCCP STATUS RING INDEX BOUND TEST: PASS\n");
    test_pass(0);
}

int other_main(int hartid) {
    (void)hartid;
    while (1) {
        __asm__("wfi");
    }
}

int secondary_main(void) {
    int hartid = metal_cpu_get_current_hartid();
    if (hartid == 0) {
        return main();
    } else {
        return other_main(hartid);
    }
}
