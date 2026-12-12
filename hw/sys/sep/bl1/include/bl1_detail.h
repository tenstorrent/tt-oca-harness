/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Detail words reported in cold_scratch[3] with an error. SEP_BL1_ERR_WARM_RESET reports the
// status value of the interrupted step instead. Keep this file to plain #define lines: the
// virtual-platform scenarios parse it as text.

#pragma once

// SEP_BL1_ERR_SECURE_STATE_MISMATCH: the input that disagrees.
#define BL1_DETAIL_SECURE_BOOT 0x1u
#define BL1_DETAIL_SBOOT_DIS 0x2u
#define BL1_DETAIL_LC_STATE 0x3u
#define BL1_DETAIL_SMC_LC_STATE 0x4u
#define BL1_DETAIL_SBOOT_DIS_RSVD 0x5u // a reserved SBOOT_DIS fuse bit reads 1

// SEP_BL1_ERR_PARK: the sub-step that failed.
#define BL1_DETAIL_PARK_RESET_CTRL 0x1u // RESET_CTRL did not read idle, uncore included
#define BL1_DETAIL_PARK_FORCE 0x2u      // RESET_CTRL did not read the forced park's hold
#define BL1_DETAIL_PARK_DMA_BUSY 0x3u   // the SMC data accelerator never went idle

// SEP_BL1_ERR_RELEASE: the sub-step that failed.
#define BL1_DETAIL_RELEASE_RESET_CTRL 0x1u // RESET_CTRL read neither idle nor the hold
#define BL1_DETAIL_RELEASE_PARK_REQ 0x2u   // the park request did not read back cleared
#define BL1_DETAIL_RELEASE_VECTOR 0x3u     // RESET_VECTOR[0] did not read back
#define BL1_DETAIL_RELEASE_DIGEST 0x4u     // the staged digest no longer matched
#define BL1_DETAIL_RELEASE_STEP 0x5u       // the step token was not FILTER_OPEN
#define BL1_DETAIL_RELEASE_PULSE 0x6u      // the pulse did not complete, or the hold did not clear

// SEP_BL1_ERR_REHASH: the sub-step that failed; 0 when the re-hash differs.
#define BL1_DETAIL_REHASH_UNCORE 0x1u // the SMC uncore was in reset

// Added to any detail when hart 0 did not read back held, or RESET_VECTOR[0] did not read back
// the SMC Boot ROM's reset vector, after a failure.
#define BL1_DETAIL_CONTAIN_FAILED 0x80000000u

// SEP_BL1_ERR_FILTER: the sub-step that failed.
#define BL1_DETAIL_FILTER_LOCKED 0x1u   // entry 15 was locked with different settings
#define BL1_DETAIL_FILTER_READBACK 0x2u // entry 15 did not read back as written
#define BL1_DETAIL_FILTER_APERTURE 0x3u // SEP_GLOBAL_BASE_ADDR holds another aperture
