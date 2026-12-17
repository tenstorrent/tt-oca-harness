/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "bl1_stage.h"

#include "bl1_dma_guard.h"
#include "hmac_sha256.h"
#include "sep_bl1_status.h"
#include "smu_bl1_contract.h"

// The staged range as the SEP reads it. bl1_check_smc_image() has confined it to the image
// window, below 4 GiB.
static const uint8_t *staged(const struct bl1_image_desc *img) {
    return (const uint8_t *)(uintptr_t)SMU_BL1_SEP_VIEW((uint32_t)img->load_addr);
}

bl1_result_t bl1_stage_smc_image(const struct bl1_image_desc *img,
                                 uint8_t digest[BL1_DIGEST_BYTES]) {
    const uint32_t len = (uint32_t)img->length;
    if (bl1_dma_to_image_window((uint32_t)(uintptr_t)staged(img), (uint32_t)(uintptr_t)img->bytes,
                                len) != BL1_OK) {
        return SEP_BL1_ERR_STAGE_COPY;
    }
    if (sha256(staged(img), len, digest) != 0 || !bl1_digest_equal(digest, img->hash)) {
        return SEP_BL1_ERR_STAGE_VERIFY;
    }
    return BL1_OK;
}

bl1_result_t bl1_rehash_smc_image(const struct bl1_image_desc *img,
                                  const uint8_t digest[BL1_DIGEST_BYTES]) {
    uint8_t now[BL1_DIGEST_BYTES];
    if (sha256(staged(img), (uint32_t)img->length, now) != 0 || !bl1_digest_equal(now, digest)) {
        return SEP_BL1_ERR_REHASH;
    }
    return BL1_OK;
}
