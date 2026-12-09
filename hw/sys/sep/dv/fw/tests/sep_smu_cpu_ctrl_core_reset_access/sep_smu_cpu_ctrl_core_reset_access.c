/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/* sep_smu_cpu_ctrl_core_reset_access - SEP side of smu_cpu_ctrl_core_reset_access_test.
 *
 * SEP BL1 reads and writes the SMC CPU_CTRL registers and SMC SRAM while SMC hart 0 is held in
 * reset and while it is pulsed. This image makes the same accesses, in the same two states,
 * through the same SEP view of the SMC. Each step is posted to cold_scratch[1] before its
 * access, so an access that never completes leaves the step it stalled in; the value each
 * step read goes to cold_scratch[2]. A wrong value puts its step in cold_scratch[3] and fails
 * the test through the mailbox verdict. */

#include <stdint.h>

#include "och_sep_common.h"
#include "sep_outbound_filter.h"
#include "sep_scratch_drv.h"
#include "smu_bl1_contract.h"
#include "test_completion.h"

#define RESET_CTRL SMU_BL1_SEP_VIEW(SMU_BL1_SMC_RESET_CTRL)
#define PULSE_COUNT SMU_BL1_SEP_VIEW(SMU_BL1_SMC_CORE_PULSE_COUNT)
#define SRAM_READ_WORD SMU_BL1_SEP_VIEW(SMU_BL1_IMAGE_WINDOW_START)
#define SRAM_WRITE_WORD SMU_BL1_SEP_VIEW(SMU_BL1_RW_WINDOW_START)
/* core_resets_done[0]: bit 0 of the pulse-count register's upper word. */
#define CORE0_RESET_DONE 1u
/* Bound on the wait for a pulse to complete, in register reads. */
#define PULSE_POLL_LIMIT 100000u

/* The SEP's outbound window: the SMC window through the testbench mailbox. */
#define OUTBOUND_START 0x40000000ULL
#define OUTBOUND_END 0x800000FFULL

#define SCRATCH_STEP 1u
#define SCRATCH_VALUE 2u
#define SCRATCH_FAILED_STEP 3u

enum step {
    STEP_FILTER_OPEN = 0x01,
    STEP_HOLD = 0x02,
    STEP_HELD_RESET_CTRL = 0x03,
    STEP_HELD_PULSE_COUNT = 0x04,
    STEP_HELD_SRAM_READ = 0x05,
    STEP_HELD_SRAM_WRITE = 0x06,
    STEP_RELEASE = 0x07,
    STEP_PULSE = 0x08,
    STEP_PULSED_RESET_CTRL = 0x09,
    STEP_PULSED_PULSE_COUNT = 0x0A,
    STEP_PULSED_SRAM_READ = 0x0B,
    STEP_PULSED_SRAM_WRITE = 0x0C,
    STEP_PULSE_DONE = 0x0D,
    STEP_DONE = 0xFF,
};

static void post(enum step s) {
    sep_scratch_wr(SCRATCH_STEP, (uint32_t)s);
}

static uint32_t rd(enum step s, uint32_t addr) {
    post(s);
    const uint32_t v = READ_REG(addr);
    sep_scratch_wr(SCRATCH_VALUE, v);
    return v;
}

static void wr(enum step s, uint32_t addr, uint32_t v) {
    post(s);
    WRITE_REG(addr, v);
    __asm__ volatile("fence iorw, iorw" ::: "memory");
}

__attribute__((noreturn)) static void fail(enum step s) {
    sep_scratch_wr(SCRATCH_FAILED_STEP, (uint32_t)s);
    test_fail((int)s);
    for (;;) __asm__ volatile("wfi");
}

static void expect(enum step s, uint32_t got, uint32_t want) {
    if (got != want) fail(s);
}

/* The accesses SEP BL1 makes in one reset state: both CPU_CTRL registers, an image-window
 * read and a writable-window write read back. */
static void access_all(enum step reset_ctrl, uint32_t pattern) {
    const uint32_t ctrl = rd(reset_ctrl, RESET_CTRL);
    if (reset_ctrl == STEP_HELD_RESET_CTRL) {
        expect(reset_ctrl, ctrl, SMU_BL1_RESET_CTRL_HOLD_CORE0);
    } else if (ctrl != SMU_BL1_RESET_CTRL_PULSE_CORE0 && ctrl != SMU_BL1_RESET_CTRL_IDLE) {
        fail(reset_ctrl);
    }
    (void)rd(reset_ctrl + 1, PULSE_COUNT);
    (void)rd(reset_ctrl + 1, PULSE_COUNT + 4u);
    (void)rd(reset_ctrl + 2, SRAM_READ_WORD);
    wr(reset_ctrl + 3, SRAM_WRITE_WORD, pattern);
    expect(reset_ctrl + 3, rd(reset_ctrl + 3, SRAM_WRITE_WORD), pattern);
}

int main(void) {
    post(STEP_FILTER_OPEN);
    sep_outbound_filter_init_range(OUTBOUND_START, OUTBOUND_END);

    wr(STEP_HOLD, RESET_CTRL, SMU_BL1_RESET_CTRL_HOLD_CORE0);
    access_all(STEP_HELD_RESET_CTRL, 0x5EB1A5E1u);

    wr(STEP_RELEASE, RESET_CTRL, SMU_BL1_RESET_CTRL_IDLE);
    expect(STEP_RELEASE, rd(STEP_RELEASE, RESET_CTRL), SMU_BL1_RESET_CTRL_IDLE);

    wr(STEP_PULSE, RESET_CTRL, SMU_BL1_RESET_CTRL_PULSE_CORE0);
    access_all(STEP_PULSED_RESET_CTRL, 0xA5E1C0DEu);

    for (uint32_t i = 0;; i++) {
        if (i == PULSE_POLL_LIMIT) fail(STEP_PULSE_DONE);
        if (rd(STEP_PULSE_DONE, RESET_CTRL) == SMU_BL1_RESET_CTRL_IDLE &&
            (rd(STEP_PULSE_DONE, PULSE_COUNT + 4u) & CORE0_RESET_DONE) != 0u) {
            break;
        }
    }

    post(STEP_DONE);
    test_pass(0);
    for (;;) __asm__ volatile("wfi");
}
