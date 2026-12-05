/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Prints, as "NAME 0xVALUE" lines, the SEP-view addresses and layouts the virtual-platform
// boot scenarios poke, so they come from the same headers as the firmware.

#include <stddef.h>
#include <stdio.h>

#include "bl0_state.h"
#include "smu_bl1_contract.h"

#define FILTER_CONFIG_HI(idx) (SEP_TOP_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_BASE_ADDR(idx) + 4u)

static void put(const char *name, unsigned long value) {
    printf("%s 0x%08lx\n", name, value);
}

int main(void) {
    size_t secure_boot = offsetof(struct bl0_state, secure_boot);
    size_t sboot_dis = offsetof(struct bl0_state, sboot_dis);
    if (secure_boot / 4u != sboot_dis / 4u) {
        fprintf(stderr, "bl0_state.secure_boot and .sboot_dis no longer share a word\n");
        return 1;
    }
    put("BL0_SECURE_WORD", BL0_STATE_ADDR + secure_boot / 4u * 4u);
    put("BL0_SECURE_BOOT_SHIFT", secure_boot % 4u * 8u);
    put("BL0_SBOOT_DIS_SHIFT", sboot_dis % 4u * 8u);
    put("BL0_LC_STATE", BL0_STATE_ADDR + offsetof(struct bl0_state, lc_state));
    put("SMC_LC_STATE", SMU_BL1_SEP_VIEW(SMU_BL1_SMC_LC_STATE));
    put("SMC_RESET_CTRL", SMU_BL1_SEP_VIEW(SMU_BL1_SMC_RESET_CTRL));
    put("SMC_SCRATCH_STATUS_BUFFER",
        SMU_BL1_SEP_VIEW(SMU_BL1_SMC_SCRATCH(SMU_BL1_SCRATCH_STATUS_BUFFER)));
    put("SMC_SRAM", SMU_BL1_SEP_VIEW(SMU_BL1_SMC_SRAM_BASE));
    put("SMC_SRAM_LOCAL", SMU_BL1_SMC_SRAM_BASE);
    put("IMAGE_WINDOW_START", SMU_BL1_IMAGE_WINDOW_START);
    put("RESET_CTRL_IDLE", SMU_BL1_RESET_CTRL_IDLE);
    put("RESET_CTRL_UNCORE_BIT", SMU_BL1_RESET_CTRL_UNCORE_BIT);
    put("RESET_CTRL_HOLD_CORE0", SMU_BL1_RESET_CTRL_HOLD_CORE0);
    // The SMC Boot ROM splits the ring region into two equal rings; the SEP's is the second.
    put("SEP_RING", SMU_BL1_SEP_VIEW(SMU_BL1_RING_REGION_START +
                                     (SMU_BL1_RING_REGION_END - SMU_BL1_RING_REGION_START) / 2u));
    put("FILTER_ENTRY_CONFIG_HI", FILTER_CONFIG_HI(SMU_BL1_FILTER_ENTRY));
    return 0;
}
