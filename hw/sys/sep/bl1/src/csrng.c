/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "bl1_csrng.h"

#include "sep_bl1_status.h"

bl1_result_t bl1_csrng_challenge(uint32_t challenge[2]) {
    challenge[0] = 0;
    challenge[1] = 0;
    return SEP_BL1_ERR_ENTROPY;
}
