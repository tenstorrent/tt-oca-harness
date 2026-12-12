/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "bl1_csrng.h"

#include "bl1_mmio.h"
#include "bl1_time.h"
#include "csrng.h"
#include "edn.h"
#include "entropy_source.h"
#include "sep_addr.h"
#include "sep_bl1_status.h"

#define MUBI4_TRUE 0x6u
#define MUBI4_FALSE 0x9u

#define CSRNG_CTRL(sw_app) \
    ((uint32_t)((MUBI4_TRUE << CSRNG__CTRL__ENABLE_bp) | \
                ((sw_app) << CSRNG__CTRL__SW_APP_ENABLE_bp) | \
                (MUBI4_FALSE << CSRNG__CTRL__READ_INT_STATE_bp) | \
                (MUBI4_FALSE << CSRNG__CTRL__FIPS_FORCE_ENABLE_bp)))

// Command words: {glen[24:12], flag0[11:8], clen[7:4] = 0, acmd[3:0]}. flag0 false on
// instantiate seeds the instance from the entropy source.
#define CSRNG_CMD(acmd, glen) ((uint32_t)(((glen) << 12) | (MUBI4_FALSE << 8) | (acmd)))
#define CMD_INSTANTIATE CSRNG_CMD(1u, 0u)
#define CMD_GENERATE_128 CSRNG_CMD(3u, 1u)
#define CMD_UNINSTANTIATE CSRNG_CMD(5u, 0u)

#define GENBITS_BLOCK_WORDS 4u

static uint32_t field(uint32_t addr, uint32_t bm, uint32_t bp) {
    return (bl1_read32(addr) & bm) >> bp;
}

int bl1_entropy_chain_up(void) {
    return (bl1_read32(SEP_TOP_ENTROPY_SOURCE_CTRL_BASE_ADDR) &
            ENTROPY_SOURCE__CTRL__MODULE_ENABLE_bm) != 0u &&
           field(SEP_TOP_EDN_CTRL_BASE_ADDR, EDN__CTRL__EDN_ENABLE_bm, EDN__CTRL__EDN_ENABLE_bp) ==
               MUBI4_TRUE &&
           field(SEP_TOP_CSRNG_CTRL_BASE_ADDR, CSRNG__CTRL__ENABLE_bm, CSRNG__CTRL__ENABLE_bp) ==
               MUBI4_TRUE;
}

// Writes CTRL and requires it to read back, which needs REGWEN open.
static int set_ctrl(uint32_t value) {
    bl1_write32(SEP_TOP_CSRNG_CTRL_BASE_ADDR, value);
    return bl1_read32(SEP_TOP_CSRNG_CTRL_BASE_ADDR) == value;
}

static int poll(uint32_t addr, uint32_t bm) {
    struct bl1_deadline d = bl1_deadline_us(SMU_BL1_CSRNG_TIMEOUT_US);
    do {
        if (bl1_read32(addr) & bm) return 1;
    } while (!bl1_expired(&d));
    return 0;
}

static int issue(uint32_t cmd) {
    if (!poll(SEP_TOP_CSRNG_SW_CMD_STS_BASE_ADDR, CSRNG__SW_CMD_STS__CMD_RDY_bm)) return 0;
    bl1_write32(SEP_TOP_CSRNG_CMD_REQ_BASE_ADDR, cmd);
    return 1;
}

// A command completes with CMD_ACK; CMD_STS then carries its verdict.
static int acknowledged_ok(void) {
    return poll(SEP_TOP_CSRNG_SW_CMD_STS_BASE_ADDR, CSRNG__SW_CMD_STS__CMD_ACK_bm) &&
           (bl1_read32(SEP_TOP_CSRNG_SW_CMD_STS_BASE_ADDR) & CSRNG__SW_CMD_STS__CMD_STS_bm) == 0u;
}

// A generate acknowledges only once its genbits have been read, so the block is read first.
static int generate(uint32_t block[GENBITS_BLOCK_WORDS]) {
    if (!issue(CMD_GENERATE_128) ||
        !poll(SEP_TOP_CSRNG_GENBITS_VLD_BASE_ADDR, CSRNG__GENBITS_VLD__GENBITS_VLD_bm)) {
        return 0;
    }
    for (uint32_t i = 0; i < GENBITS_BLOCK_WORDS; i++) {
        block[i] = bl1_read32(SEP_TOP_CSRNG_GENBITS_BASE_ADDR);
    }
    return acknowledged_ok() && bl1_read32(SEP_TOP_CSRNG_ERR_CODE_BASE_ADDR) == 0u;
}

bl1_result_t bl1_csrng_challenge(uint32_t challenge[2]) {
    volatile uint32_t block[GENBITS_BLOCK_WORDS] = {0};
    int ok = 0;

    challenge[0] = 0;
    challenge[1] = 0;
    if (!bl1_entropy_chain_up() ||
        (bl1_read32(SEP_TOP_CSRNG_REGWEN_BASE_ADDR) & CSRNG__REGWEN__REGWEN_bm) == 0u) {
        return SEP_BL1_ERR_ENTROPY;
    }

    if (set_ctrl(CSRNG_CTRL(MUBI4_TRUE)) && issue(CMD_INSTANTIATE) && acknowledged_ok() &&
        generate((uint32_t *)block)) {
        challenge[0] = block[0];
        challenge[1] = block[1];
        ok = 1;
    }
    // Uninstantiating erases the instance, so nothing later can draw on this seed.
    if (!issue(CMD_UNINSTANTIATE) || !acknowledged_ok()) ok = 0;
    if (!set_ctrl(CSRNG_CTRL(MUBI4_FALSE))) ok = 0;

    for (uint32_t i = 0; i < GENBITS_BLOCK_WORDS; i++) block[i] = 0;
    if (!ok) {
        ((volatile uint32_t *)challenge)[0] = 0;
        ((volatile uint32_t *)challenge)[1] = 0;
        return SEP_BL1_ERR_ENTROPY;
    }
    return BL1_OK;
}
