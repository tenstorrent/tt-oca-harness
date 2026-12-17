/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/*
 * Sends WriteData, ReadData, AuthenticateImage and, outside a secure lifecycle, ExecuteImage
 * requests that overlap the SMC and SEP status rings (0xC015EFE8 to 0xC015FFFF), and expects
 * Invalid_Address for each. The last SRAM word OCCP may reach must be written and read back:
 * the SEP-safe word 0xC015AFFC on a secure target, the word below the rings otherwise; a secure
 * target must also take the first SEP-safe word 0xC0066400. The window edges keep their
 * lifecycle result: a secure target refuses WriteData and ReadData at the SEP-safe end
 * 0xC015B000, 8-byte ones from 0xC015AFFC that cross it, and reads at the SRAM end and at
 * 0xC005FFFC below SRAM, and another target answers reads of the first register above SRAM, of a
 * PLIC register and of 0xC005FFFC. The drained SMC ring must then hold exactly the entries those
 * refusals write. Scratch 14 carries the target lifecycle from the testbench; the testbench reads
 * the ring words over AXI at each phase the leaf publishes in scratch 15 and acknowledges it in
 * scratch 10.
 */

#include "occp_test_common.h"
#include "smc_defines.h"
#include "smc_test.h"

/* Controller scratch words shared with smc_occp_ring_reserve_test.py. */
#define RING_MODE_SCRATCH 14
#define RING_MODE_MAGIC 0x52520000u
#define RING_MODE_MAGIC_MASK 0xFFFF0000u
#define RING_MODE_SECURE 0x1u
#define RING_PHASE_SCRATCH 15
#define RING_ACK_SCRATCH 10
#define RING_PHASE_BEFORE 0x52500100u
#define RING_PHASE_AFTER 0x52500200u
#define RING_SUMMARY_MAGIC 0x52530000u
#define RING_ACK_POLLS 1000000u

#define BELOW_RING_ADDR (OCCP_SMC_STATUS_RING_ADDR - 4u)
#define SEP_SAFE_LAST_ADDR (OCCP_SEP_SAFE_END_ADDR - 4u)
#define SEP_LAST_SLOT_ADDR (OCCP_SEP_STATUS_RING_ADDR + OCCP_STATUS_RING_BYTES - 4u)
#define PLIC_PRIORITY1_ADDR ((uint64_t)SMC_TOP_SMC_CLUSTER_PLIC_PRIORITY_BASE_ADDR(1))
#define BELOW_SRAM_ADDR (SMC_SRAM_BASE_ADDR - 4u)

_Static_assert(OCCP_TEST_BASE_ADDR == 0xC0066400ULL, "first SEP-safe word is not 0xC0066400");
_Static_assert(BELOW_SRAM_ADDR == 0xC005FFFCULL, "last word below SRAM is not 0xC005FFFC");
_Static_assert(OCCP_SMC_STATUS_RING_ADDR == 0xC015EFE8ULL, "SMC ring base is not 0xC015EFE8");
_Static_assert(OCCP_SEP_STATUS_RING_ADDR == 0xC015F7F4ULL, "SEP ring base is not 0xC015F7F4");
_Static_assert(SEP_LAST_SLOT_ADDR == 0xC015FFFCULL, "last SEP slot is not 0xC015FFFC");
_Static_assert(OCCP_SEP_SAFE_END_ADDR == 0xC015B000ULL, "SEP-safe end is not 0xC015B000");
_Static_assert(OCCP_SRAM_END_ADDR == 0xC0160000ULL, "SRAM end is not 0xC0160000");

/* Head patterns stay valid indexes; the other patterns carry no defined message type. */
#define BELOW_RING_PATTERN 0x3CA5C35Au
#define HEAD_PATTERN 0x000001A5u
#define SLOT_PATTERN 0xA5C35A3Cu
#define STRADDLE_LOW_PATTERN 0x5AC3A53Cu
#define SEP_SAFE_END_PATTERN 0xC35A3CA5u
#define SEP_SAFE_CROSS_PATTERN 0xC3A55A3Cu
#define SEP_SAFE_FIRST_PATTERN 0x5A3CC3A5u

/* SMC BL0 error entries; read, write and CMD_FAILED entries add access-violation detail 0x2. */
#define SMC_ERROR_ENTRY(code) \
    (((uint32_t)OCCP_STATUS_MSG_ERROR << 24) | ((uint32_t)OCCP_FW_ID_SMC_BL0 << 16) | (code))
#define ACCESS_VIOLATION 0x2u
#define READ_DENIED_ENTRY \
    SMC_ERROR_ENTRY(OCCP_SPEC_ERROR_READ_ACCESS_DENIED | (ACCESS_VIOLATION << 8))
#define WRITE_DENIED_ENTRY \
    SMC_ERROR_ENTRY(OCCP_SPEC_ERROR_WRITE_ACCESS_DENIED | (ACCESS_VIOLATION << 8))
#define AUTH_DENIED_ENTRY SMC_ERROR_ENTRY(OCCP_SPEC_ERROR_VALIDATE_ADDRESS_FAILED)
#define EXEC_DENIED_ENTRY SMC_ERROR_ENTRY(OCCP_SPEC_ERROR_JUMP_READ_FAILED)
#define CMD_FAILED_ENTRY SMC_ERROR_ENTRY(OCCP_SPEC_ERROR_CMD_FAILED | ACCESS_VIOLATION)

/* The ring retains 511 entries; a boot leaves fewer than 16 and the refusals write at most 30. */
#define MAX_ENTRIES 64

static test_context_t ctx;
static uint32_t expected[MAX_ENTRIES];
static uint32_t n_expected;
static uint32_t refusals;
static uint32_t drained[MAX_ENTRIES];

static bool read_target_secure(void) {
    uint32_t mode = read_scratch(RING_MODE_SCRATCH);
    if ((mode & RING_MODE_MAGIC_MASK) != RING_MODE_MAGIC ||
        (mode & ~(RING_MODE_MAGIC_MASK | RING_MODE_SECURE)) != 0) {
        simputshex32("FAIL: no target lifecycle selection in scratch 14: 0x", mode);
        test_fail(0);
    }
    simputshex32("Target lifecycle word: 0x", mode);
    return (mode & RING_MODE_SECURE) != 0;
}

static void publish_phase(uint32_t phase) {
    simputshex32("Phase published for the testbench: 0x", phase);
    write_scratch(RING_PHASE_SCRATCH, phase);
    for (uint32_t i = 0; i < RING_ACK_POLLS; i++) {
        if (read_scratch(RING_ACK_SCRATCH) == phase) {
            return;
        }
    }
    simputshex32("FAIL: the testbench never acknowledged phase 0x", phase);
    test_fail(0);
}

static void require_accepted(int rc, const char *what, uint64_t addr) {
    if (rc != OCCP_SUCCESS) {
        simputs("FAIL: ");
        simputs(what);
        simputshex64(" was not accepted; address 0x", addr);
        test_fail(0);
    }
}

/* Five consecutive errors unlatch the interface; a successful command clears the count. */
static void keep_latched(void) {
    uint32_t version = 0;
    require_accepted(occp_send_get_version_command(&ctx, ctx.slave_addr, &version), "GetVersion",
                     0);
}

static void expect_refused(int rc, const char *what, uint64_t addr, uint32_t len,
                           uint32_t handler_entry) {
    ctx.exp_response_code = OCCP_ERROR_NONE;
    if (rc != OCCP_SUCCESS) {
        simputs("FAIL: ");
        simputs(what);
        simputshex64(" did not return Invalid_Address (0x06); address 0x", addr);
        simputshex32("  length: ", len);
        simputshex32("  refusals before it: ", refusals);
        test_fail(0);
    }
    simputs("CHK: ");
    simputs(what);
    simputshex64(" returned Invalid_Address (0x06); address 0x", addr);
    simputshex32("  length: ", len);
    expected[n_expected++] = handler_entry;
    expected[n_expected++] = CMD_FAILED_ENTRY;
    refusals++;
}

static void refuse_write(uint64_t addr, const uint32_t *words, uint16_t len) {
    ctx.exp_response_code = OCCP_INVALID_ADDRESS;
    int rc = occp_send_write_command(&ctx, ctx.slave_addr, addr, (const uint8_t *)words, len);
    expect_refused(rc, "WriteData", addr, len, WRITE_DENIED_ENTRY);
}

static void refuse_read(uint64_t addr, uint16_t len) {
    uint32_t sink[2] = {0};
    ctx.exp_response_code = OCCP_INVALID_ADDRESS;
    int rc = occp_send_read_command(&ctx, ctx.slave_addr, addr, (uint8_t *)sink, len);
    expect_refused(rc, "ReadData", addr, len, READ_DENIED_ENTRY);
}

/* An end word of the SRAM range OCCP may reach: on a secure target, the SEP-safe range. */
static void check_boundary_word(uint64_t addr, uint32_t pattern) {
    uint32_t back = 0;
    require_accepted(occp_send_write_command(&ctx, ctx.slave_addr, addr, (const uint8_t *)&pattern,
                                             sizeof(pattern)),
                     "WriteData of an accessible end word", addr);
    require_accepted(
        occp_send_read_command(&ctx, ctx.slave_addr, addr, (uint8_t *)&back, sizeof(back)),
        "ReadData of an accessible end word", addr);
    if (back != pattern) {
        simputshex32("FAIL: the accessible end word read back 0x", back);
        simputshex32("  written: 0x", pattern);
        test_fail(0);
    }
    simputshex64("CHK: WriteData and ReadData of an accessible end word accepted; address 0x",
                 addr);
    simputshex32("  read back 0x", back);
}

static void check_upper_edge(bool secure) {
    if (secure) {
        const uint32_t word[1] = {SEP_SAFE_END_PATTERN};
        /* Starts on an accessible word, so only a check of the end address refuses it. */
        const uint32_t cross[2] = {SEP_SAFE_CROSS_PATTERN, SEP_SAFE_END_PATTERN};
        refuse_write(OCCP_SEP_SAFE_END_ADDR, word, sizeof(word));
        refuse_read(OCCP_SEP_SAFE_END_ADDR, sizeof(word));
        refuse_read(OCCP_SRAM_END_ADDR, sizeof(uint32_t));
        keep_latched();
        refuse_write(SEP_SAFE_LAST_ADDR, cross, sizeof(cross));
        refuse_read(SEP_SAFE_LAST_ADDR, sizeof(cross));
        keep_latched();
        return;
    }
    uint32_t value = 0;
    require_accepted(occp_send_read_command(&ctx, ctx.slave_addr, OCCP_SRAM_END_ADDR,
                                            (uint8_t *)&value, sizeof(value)),
                     "ReadData of the first register above SRAM", OCCP_SRAM_END_ADDR);
    simputshex32("CHK: ReadData at 0xC0160000, the first register above SRAM, accepted; value 0x",
                 value);
    require_accepted(occp_send_read_command(&ctx, ctx.slave_addr, PLIC_PRIORITY1_ADDR,
                                            (uint8_t *)&value, sizeof(value)),
                     "ReadData of PLIC priority 1", PLIC_PRIORITY1_ADDR);
    simputshex32("CHK: ReadData of PLIC priority 1 above SRAM accepted; value 0x", value);
}

/* Only a secure window refuses 0xC005FFFC; the ROM-owned range starts at the SRAM base above it.
 * The word is in the Boot ROM, so the leaf only reads it. */
static void check_lower_edge(bool secure) {
    uint32_t value = 0;
    if (secure) {
        refuse_read(BELOW_SRAM_ADDR, sizeof(value));
        keep_latched();
        return;
    }
    require_accepted(occp_send_read_command(&ctx, ctx.slave_addr, BELOW_SRAM_ADDR,
                                            (uint8_t *)&value, sizeof(value)),
                     "ReadData of the last word below SRAM", BELOW_SRAM_ADDR);
    simputshex32("CHK: ReadData at 0xC005FFFC, the last word below SRAM, accepted; value 0x",
                 value);
}

static void refuse_ring_commands(bool secure) {
    const uint32_t head[1] = {HEAD_PATTERN};
    const uint32_t slot[1] = {SLOT_PATTERN};
    const uint32_t straddle[2] = {STRADDLE_LOW_PATTERN, HEAD_PATTERN};

    check_upper_edge(secure);
    check_lower_edge(secure);
    refuse_write(OCCP_SMC_STATUS_RING_ADDR, head, sizeof(head));
    refuse_read(OCCP_SMC_STATUS_RING_ADDR, sizeof(head));
    keep_latched();
    refuse_write(OCCP_SEP_STATUS_RING_ADDR, head, sizeof(head));
    refuse_read(OCCP_SEP_STATUS_RING_ADDR, sizeof(head));
    keep_latched();
    refuse_write(SEP_LAST_SLOT_ADDR, slot, sizeof(slot));
    refuse_read(SEP_LAST_SLOT_ADDR, sizeof(slot));
    keep_latched();
    refuse_write(BELOW_RING_ADDR, straddle, sizeof(straddle));
    refuse_read(BELOW_RING_ADDR, sizeof(straddle));
    keep_latched();

    /* A boot command that the ROM accepts ends the exchange, so these go last. */
    ctx.exp_response_code = OCCP_INVALID_ADDRESS;
    expect_refused(occp_send_validate_boot_command(&ctx, ctx.slave_addr, BELOW_RING_ADDR),
                   "AuthenticateImage", BELOW_RING_ADDR, 8, AUTH_DENIED_ENTRY);
    if (!secure) {
        ctx.exp_response_code = OCCP_INVALID_ADDRESS;
        expect_refused(occp_send_jump_command(&ctx, ctx.slave_addr, BELOW_RING_ADDR),
                       "ExecuteImage", BELOW_RING_ADDR, 8, EXEC_DENIED_ENTRY);
    }
    keep_latched();
}

static uint32_t drain_smc_ring(uint32_t *out) {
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
        out[n++] = status;
        simputshex32("RAW status entry: 0x", status);
    }
}

static void check_refusal_entries(uint32_t n_drained) {
    bool ok = n_drained == n_expected;
    uint32_t n = (n_drained > n_expected) ? n_drained : n_expected;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t want = (i < n_expected) ? expected[i] : 0;
        uint32_t have = (i < n_drained) ? drained[i] : 0;
        if (want != have) {
            simputshex32("FAIL: status entry mismatch at position ", i);
            simputshex32("  expected: 0x", want);
            simputshex32("  drained:  0x", have);
            ok = false;
        }
    }
    if (!ok) {
        simputshex32("FAIL: drained entries: ", n_drained);
        simputshex32("  expected entries: ", n_expected);
        test_fail(0);
    }
    simputshex32("CHK: drained SMC ring holds exactly the refusal entries; count ", n_drained);
}

int main(void) {
    init_test(0);
    simputs("=== OCCP Status Ring Reservation Test ===\n");
    bool secure = read_target_secure();

    if (!initialize_interface(&ctx)) {
        simputs("FAIL: Interface initialization failed\n");
        test_fail(0);
    }
    if (ctx.status_reporting_disabled) {
        simputs("FAIL: STATUS_RPT_DISABLE is set; this leaf grades the status ring\n");
        test_fail(0);
    }

    keep_latched();
    if (secure) {
        check_boundary_word(OCCP_TEST_BASE_ADDR, SEP_SAFE_FIRST_PATTERN);
    }
    check_boundary_word(secure ? SEP_SAFE_LAST_ADDR : BELOW_RING_ADDR, BELOW_RING_PATTERN);
    simputshex32("Boot entries drained before the refusals: ", drain_smc_ring(drained));

    publish_phase(RING_PHASE_BEFORE);
    refuse_ring_commands(secure);
    publish_phase(RING_PHASE_AFTER | refusals);

    uint32_t n_drained = drain_smc_ring(drained);
    check_refusal_entries(n_drained);
    write_scratch(RING_PHASE_SCRATCH, RING_SUMMARY_MAGIC | n_drained);
    simputs("OCCP STATUS RING RESERVATION TEST: PASS\n");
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
