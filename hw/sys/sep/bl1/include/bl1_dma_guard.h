/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// The only DMA SEP BL1 issues into SMC SRAM: staging the SMC BL1 image.

#pragma once

#include <stdint.h>

#include "bl1_result.h"

// Copies len bytes from src to dst with the secure DMA. dst is a SEP-view address, and
// [dst, dst + len) must be nonempty and lie inside the SEP view of the SMC BL1 image window;
// otherwise no copy is issued. Returns BL1_OK, or SEP_BL1_ERR_STAGE_COPY for a refused range
// or a failed transfer.
bl1_result_t bl1_dma_to_image_window(uint32_t dst, uint32_t src, uint32_t len);
