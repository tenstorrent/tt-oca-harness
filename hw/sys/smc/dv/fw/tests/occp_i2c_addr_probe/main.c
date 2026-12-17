/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/*
 * OCCP I2C address probe - controller stimulus for the ADDR_SEL bus checks
 *
 * Runs on the controller instance with the BOOT_I2C strap set:
 *   1. GET_VERSION to the target address published in scratch 4;
 *   2. one write transfer to every address published in scratch 5 and 6;
 *   3. GET_VERSION to the published target address again;
 *   4. the verdict of the two GET_VERSION exchanges, written to target scratch 0 with an OCCP
 *      WriteData.
 *
 * A probe is the address byte and one data byte of 0x00, both flagged NAKOK, so the controller
 * neither halts nor reports when no target acknowledges. This image does not judge the
 * acknowledge bit of a probe; the testbench reads it from the bus.
 *
 * Scratch 5 and 6 hold four probe slots each, one per byte: bit 7 marks the slot valid and
 * bits 6:0 are the 7-bit address.
 */

#include "i2c_wrap.h"
#include "occp_test_common.h"
#include "smc_addr.h"
#include "smc_defines.h"
#include "smc_strap.h"
#include "smc_test.h"

/* Offset of an I2C register from its instance base, from the generated SMC map. */
#define I2C_REG_OFF(reg) \
    (SMC_TOP_SMC_I2C_WRAP_I2C_##reg##_BASE_ADDR(0) - SMC_TOP_SMC_I2C_WRAP_I2C_BASE_ADDR(0))
#define PROBE_SLOT_VALID 0x80u
#define PROBE_SLOTS_PER_WORD 4u
#define PROBE_FIRST_SCRATCH 5u
#define PROBE_SCRATCH_WORDS 2u
#define PROBE_IDLE_POLLS 100000u

static uintptr_t i2c_reg(uint8_t i2c_id, uint32_t offset) {
    return SMC_TOP_SMC_I2C_WRAP_I2C_BASE_ADDR(0) +
           (uintptr_t)i2c_id * SMC_TOP_SMC_I2C_WRAP_I2C_STRIDE + offset;
}

static bool wait_for_probe_done(uint8_t i2c_id) {
    for (uint32_t poll = 0; poll < PROBE_IDLE_POLLS; ++poll) {
        i2c__STATUS_t status = {.w = read_reg(i2c_reg(i2c_id, I2C_REG_OFF(STATUS)))};
        if (status.f.FMTEMPTY && status.f.HOSTIDLE) {
            return true;
        }
    }
    return false;
}

static bool probe_address(uint8_t i2c_id, uint8_t addr) {
    i2c__FDATA_t cmd = {.w = 0};
    cmd.f.FBYTE = (uint8_t)((addr & 0x7Fu) << 1);
    cmd.f.START = 1;
    cmd.f.NAKOK = 1;
    write_reg(i2c_reg(i2c_id, I2C_REG_OFF(FDATA)), cmd.w);

    cmd.w = 0;
    cmd.f.STOP = 1;
    cmd.f.NAKOK = 1;
    write_reg(i2c_reg(i2c_id, I2C_REG_OFF(FDATA)), cmd.w);

    simputshex16("I2C_PROBE: write transfer sent to address ", addr);
    return wait_for_probe_done(i2c_id);
}

static bool probe_published_addresses(uint8_t i2c_id) {
    bool done = true;
    for (uint32_t word = 0; word < PROBE_SCRATCH_WORDS; ++word) {
        uint32_t slots = read_scratch((uint8_t)(PROBE_FIRST_SCRATCH + word));
        simputshex32("I2C_PROBE: probe slots word: ", slots);
        for (uint32_t slot = 0; slot < PROBE_SLOTS_PER_WORD; ++slot) {
            uint8_t entry = (uint8_t)(slots >> (8u * slot));
            if ((entry & PROBE_SLOT_VALID) == 0u) {
                continue;
            }
            if (!probe_address(i2c_id, entry & 0x7Fu)) {
                simputs("I2C_PROBE: FAIL: the controller did not return to idle\n");
                done = false;
            }
        }
    }
    return done;
}

static bool get_version(test_context_t *ctx, const char *when) {
    uint32_t version = 0;
    int retval = occp_send_get_version_command(ctx, ctx->slave_addr, &version);
    simputs("I2C_PROBE: GET_VERSION ");
    simputs(when);
    if (retval != OCCP_SUCCESS || version != 0x1) {
        simputs(" the probes: FAIL\n");
        return false;
    }
    simputs(" the probes: PASS\n");
    return true;
}

int main(void) {
    static test_context_t test_ctx = {0};

    init_test(0);

    if (!smc_strap_is_set(SMC_STRAP_BOOT_I2C)) {
        simputs("FAIL: this image needs the BOOT_I2C strap\n");
        test_fail(TEST_STATUS_SCRATCH);
    }
    if (!initialize_interface(&test_ctx)) {
        simputs("FAIL: Interface initialization failed\n");
        test_fail(TEST_STATUS_SCRATCH);
    }

    test_ctx.test_base_addr = OCCP_TEST_BASE_ADDR;
    test_ctx.test_upper_addr_bound = OCCP_TEST_BUFFER_SAFE_UPPER_ADDR;
    test_ctx.overall_result = true;
    test_ctx.cmd_count = 0;
    test_ctx.exp_occp_last_error = 0;
    test_ctx.sram_scoreboard_idx = 0;

    const uint8_t i2c_id = test_ctx.drv.i2c_drv->ctx.controller_id;

    bool ok = get_version(&test_ctx, "before");
    ok = probe_published_addresses(i2c_id) && ok;
    ok = get_version(&test_ctx, "after") && ok;

    uint32_t result_code = ok ? SMC_SCRATCHPAD_SIM_PASS_CODE : SMC_SCRATCHPAD_SIM_FAIL_CODE;
    simputs(ok ? "ALL TESTS PASSED!\n" : "SOME TESTS FAILED!\n");
    occp_send_write_command(&test_ctx, test_ctx.slave_addr,
                            SMC_TOP_SMC_CPU_CTRL_SCRATCH_BASE_ADDR(0), (uint8_t *)&result_code,
                            sizeof(result_code));

    simputs("Done\n");
    while (true) {
        __asm__("wfi");
    }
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
