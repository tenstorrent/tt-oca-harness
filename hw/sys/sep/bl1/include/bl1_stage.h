/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Staging SMC BL1 into its image window, and hashing it back from there.

#pragma once

#include <stdint.h>

#include "bl1_measure.h"
#include "bl1_result.h"
#include "bl1_zones.h"

// Copies the image from the payload the SEP ROM verified to load_addr, hashes the range back
// through the SEP view into digest, and requires it to equal the TOC hash. Returns BL1_OK,
// SEP_BL1_ERR_STAGE_COPY or SEP_BL1_ERR_STAGE_VERIFY.
bl1_result_t bl1_stage_smc_image(const struct bl1_image_desc *img,
                                 uint8_t digest[BL1_DIGEST_BYTES]);

// Hashes the staged range again and compares it with digest. Returns BL1_OK or
// SEP_BL1_ERR_REHASH.
bl1_result_t bl1_rehash_smc_image(const struct bl1_image_desc *img,
                                  const uint8_t digest[BL1_DIGEST_BYTES]);
