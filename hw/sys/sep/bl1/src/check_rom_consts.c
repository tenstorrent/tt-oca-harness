/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Compile-only: the SEP Boot ROM's view of the SMC coordination registers must equal the
// stage contract's. Cross-compiled, because sep_smc_interface.h needs the generated register
// headers.

#include "sep_smc_interface.h"
#include "smu_bl1_contract.h"

_Static_assert(SMU_BL1_SCRATCH_PARK_REQ == SMC_SCRATCH_PARK_REQ_IDX &&
                   SMU_BL1_SCRATCH_STATUS_TO_SEP == SMC_SCRATCH_STATUS_TO_SEP_IDX &&
                   SMU_BL1_SCRATCH_STATUS_BUFFER == SMC_SCRATCH_STATUS_BUFFER_ADDR_IDX &&
                   SMU_BL1_SCRATCH_SAFE_START == SMC_SCRATCH_SEP_SAFE_SRAM_START_IDX &&
                   SMU_BL1_SCRATCH_SAFE_SIZE == SMC_SCRATCH_SEP_SAFE_SRAM_SIZE_IDX,
               "coordination scratch indices differ from the SEP ROM's");
_Static_assert(SMU_BL1_STATUS_SRAM_INIT == SMC_SEP_STATUS_SRAM_INIT &&
                   SMU_BL1_STATUS_BUFFER_READY == SMC_SEP_STATUS_BUFFER_READY &&
                   SMU_BL1_STATUS_HART0_PARKED == SMC_SEP_STATUS_HART0_PARKED,
               "scratch 9 bits differ from the SEP ROM's");
_Static_assert(SMU_BL1_PARK_REQ_VALUE == SMC_PARK_REQ_VALUE,
               "park request value differs from the SEP ROM's");
