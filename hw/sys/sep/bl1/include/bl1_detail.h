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

// SEP_BL1_ERR_PARK: the sub-step that failed.
#define BL1_DETAIL_PARK_RESET_CTRL 0x1u // RESET_CTRL did not read idle, uncore included
#define BL1_DETAIL_PARK_FORCE 0x2u      // the forced park's reset pulse did not complete
#define BL1_DETAIL_PARK_DMA_BUSY 0x3u   // the SMC data accelerator never went idle
