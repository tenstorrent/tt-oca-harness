/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include <string.h>

#include "bl1_csrng.h"
#include "csrng.h"
#include "edn.h"
#include "entropy_source.h"
#include "fake_bus.h"
#include "sep_addr.h"
#include "sep_bl1_status.h"
#include "unit.h"

#define MUBI4_T 0x6u
#define MUBI4_F 0x9u

#define ACMD_INSTANTIATE 1u
#define ACMD_GENERATE 3u
#define ACMD_UNINSTANTIATE 5u

#define CMD_ACMD(cmd) ((cmd)&0xFu)
#define CMD_FLAG0(cmd) (((cmd) >> 8) & 0xFu)
#define CMD_GLEN(cmd) (((cmd) >> 12) & 0x1FFFu)

#define FIELD(value, name) (((value)&name##_bm) >> name##_bp)

#define MAX_LOG 16u
#define GENBITS_WORDS 8u

// The CSRNG software interface as the driver sees it, plus the enables of the rest of the
// entropy chain. A command is acknowledged at once; a generate fills the genbits FIFO.
static struct {
    uint32_t esrc_ctrl;
    uint32_t edn_ctrl;
    uint32_t ctrl;
    int regwen_locked;
    int genbits_never_valid;
    int ctrl_off_ignored;          // a CTRL write that turns the software interface off is dropped
    uint32_t fail_acmd;            // a command with this acmd acknowledges with an error
    uint32_t err_code_on_generate; // ERR_CODE raised by a generate
    uint32_t ack, cmd_sts, err_code;
    uint32_t genbits[GENBITS_WORDS];
    unsigned genbits_head, genbits_count, genbits_underflows;
    uint32_t ctrl_writes[MAX_LOG];
    unsigned num_ctrl_writes;
    uint32_t cmds[MAX_LOG];
    unsigned num_cmds;
    unsigned cmds_while_sw_app_off;
} f;

static int sw_app_on(void) {
    return FIELD(f.ctrl, CSRNG__CTRL__SW_APP_ENABLE) == MUBI4_T;
}

static uint32_t csrng_read(void *ctx, uint32_t off) {
    (void)ctx;
    switch (SEP_TOP_CSRNG_BASE_ADDR + off) {
    case SEP_TOP_CSRNG_REGWEN_BASE_ADDR:
        return f.regwen_locked ? 0u : CSRNG__REGWEN__REGWEN_bm;
    case SEP_TOP_CSRNG_CTRL_BASE_ADDR:
        return f.ctrl;
    case SEP_TOP_CSRNG_SW_CMD_STS_BASE_ADDR:
        return CSRNG__SW_CMD_STS__CMD_RDY_bm | (f.ack << CSRNG__SW_CMD_STS__CMD_ACK_bp) |
               (f.cmd_sts << CSRNG__SW_CMD_STS__CMD_STS_bp);
    case SEP_TOP_CSRNG_GENBITS_VLD_BASE_ADDR:
        return f.genbits_count ? 1u : 0u;
    case SEP_TOP_CSRNG_GENBITS_BASE_ADDR:
        if (f.genbits_count == 0) {
            f.genbits_underflows++;
            return 0;
        }
        f.genbits_count--;
        return f.genbits[f.genbits_head++];
    case SEP_TOP_CSRNG_ERR_CODE_BASE_ADDR:
        return f.err_code;
    default:
        return 0;
    }
}

static void csrng_write(void *ctx, uint32_t off, uint32_t value) {
    (void)ctx;
    switch (SEP_TOP_CSRNG_BASE_ADDR + off) {
    case SEP_TOP_CSRNG_CTRL_BASE_ADDR:
        if (f.num_ctrl_writes < MAX_LOG) f.ctrl_writes[f.num_ctrl_writes++] = value;
        if (!f.regwen_locked &&
            !(f.ctrl_off_ignored && FIELD(value, CSRNG__CTRL__SW_APP_ENABLE) == MUBI4_F)) {
            f.ctrl = value;
        }
        break;
    case SEP_TOP_CSRNG_CMD_REQ_BASE_ADDR:
        if (!sw_app_on()) {
            f.cmds_while_sw_app_off++;
            break;
        }
        if (f.num_cmds < MAX_LOG) f.cmds[f.num_cmds++] = value;
        f.ack = 1;
        f.cmd_sts = CMD_ACMD(value) == f.fail_acmd ? 1u : 0u;
        if (CMD_ACMD(value) == ACMD_GENERATE) {
            f.err_code |= f.err_code_on_generate;
            if (!f.genbits_never_valid) {
                unsigned n = 4u * CMD_GLEN(value);
                if (n > GENBITS_WORDS) n = GENBITS_WORDS;
                for (unsigned i = 0; i < n; i++) f.genbits[i] = 0xA5A50001u + i;
                f.genbits_head = 0;
                f.genbits_count = n;
            }
        }
        break;
    default:
        break;
    }
}

static uint32_t single_read(void *ctx, uint32_t off) {
    (void)off;
    return *(uint32_t *)ctx;
}

static void single_write(void *ctx, uint32_t off, uint32_t value) {
    (void)ctx;
    (void)off;
    (void)value;
    printf("FAIL the CSRNG driver wrote an entropy source or EDN register\n");
    unit_failures++;
}

// The chain as the SEP ROM leaves it: everything enabled, CSRNG's software interface off.
static void setup(void) {
    memset(&f, 0, sizeof f);
    f.esrc_ctrl =
        ENTROPY_SOURCE__CTRL__MODULE_ENABLE_bm | ENTROPY_SOURCE__CTRL__SHA256_WHITENING_ENABLE_bm;
    f.edn_ctrl = MUBI4_T << EDN__CTRL__EDN_ENABLE_bp;
    f.ctrl = (MUBI4_T << CSRNG__CTRL__ENABLE_bp) | (MUBI4_F << CSRNG__CTRL__SW_APP_ENABLE_bp) |
             (MUBI4_F << CSRNG__CTRL__READ_INT_STATE_bp) |
             (MUBI4_F << CSRNG__CTRL__FIPS_FORCE_ENABLE_bp);
    fake_bus_reset();
    fake_bus_map(SEP_TOP_CSRNG_BASE_ADDR, 0x100u, csrng_read, csrng_write, NULL);
    fake_bus_map_clock();
    fake_bus_map(SEP_TOP_ENTROPY_SOURCE_CTRL_BASE_ADDR, 4u, single_read, single_write,
                 &f.esrc_ctrl);
    fake_bus_map(SEP_TOP_EDN_CTRL_BASE_ADDR, 4u, single_read, single_write, &f.edn_ctrl);
}

static bl1_result_t run(uint32_t challenge[2]) {
    challenge[0] = 0xFFFFFFFFu;
    challenge[1] = 0xFFFFFFFFu;
    return bl1_csrng_challenge(challenge);
}

static int any_ctrl_write_reads_int_state(void) {
    for (unsigned i = 0; i < f.num_ctrl_writes; i++) {
        if (FIELD(f.ctrl_writes[i], CSRNG__CTRL__READ_INT_STATE) != MUBI4_F) return 1;
    }
    return 0;
}

// After any run that enabled the software interface: an uninstantiate was the last command,
// and the interface is off again with CSRNG still enabled.
static void check_cleanup(void) {
    CHECK(f.num_cmds > 0 && CMD_ACMD(f.cmds[f.num_cmds - 1u]) == ACMD_UNINSTANTIATE);
    CHECK_EQ(FIELD(f.ctrl, CSRNG__CTRL__SW_APP_ENABLE), MUBI4_F);
    CHECK_EQ(FIELD(f.ctrl, CSRNG__CTRL__ENABLE), MUBI4_T);
    CHECK_EQ(f.cmds_while_sw_app_off, 0u);
    CHECK(!any_ctrl_write_reads_int_state());
}

static void positive(void) {
    uint32_t c[2];
    setup();
    CHECK_EQ(run(c), BL1_OK);
    CHECK_EQ(c[0], 0xA5A50001u);
    CHECK_EQ(c[1], 0xA5A50002u);

    // CTRL is written whole: ENABLE and SW_APP_ENABLE true, READ_INT_STATE and FIPS_FORCE false.
    CHECK(f.num_ctrl_writes >= 2u);
    CHECK_EQ(f.ctrl_writes[0], (MUBI4_T << CSRNG__CTRL__ENABLE_bp) |
                                   (MUBI4_T << CSRNG__CTRL__SW_APP_ENABLE_bp) |
                                   (MUBI4_F << CSRNG__CTRL__READ_INT_STATE_bp) |
                                   (MUBI4_F << CSRNG__CTRL__FIPS_FORCE_ENABLE_bp));

    // Instantiate from the entropy source, one 128-bit generate, uninstantiate.
    CHECK_EQ(f.num_cmds, 3u);
    CHECK_EQ(CMD_ACMD(f.cmds[0]), ACMD_INSTANTIATE);
    CHECK_EQ(CMD_FLAG0(f.cmds[0]), MUBI4_F);
    CHECK_EQ(CMD_ACMD(f.cmds[1]), ACMD_GENERATE);
    CHECK_EQ(CMD_GLEN(f.cmds[1]), 1u);
    CHECK_EQ(f.genbits_count, 0u);
    CHECK_EQ(f.genbits_underflows, 0u);
    check_cleanup();
}

static void generate_failures(void) {
    uint32_t c[2];

    setup();
    f.genbits_never_valid = 1;
    CHECK_EQ(run(c), SEP_BL1_ERR_ENTROPY);
    CHECK_EQ(c[0] | c[1], 0u);
    check_cleanup();

    setup();
    f.fail_acmd = ACMD_INSTANTIATE;
    CHECK_EQ(run(c), SEP_BL1_ERR_ENTROPY);
    CHECK_EQ(c[0] | c[1], 0u);
    for (unsigned i = 0; i < f.num_cmds; i++) CHECK(CMD_ACMD(f.cmds[i]) != ACMD_GENERATE);
    CHECK_EQ(FIELD(f.ctrl, CSRNG__CTRL__SW_APP_ENABLE), MUBI4_F);

    setup();
    f.fail_acmd = ACMD_GENERATE;
    CHECK_EQ(run(c), SEP_BL1_ERR_ENTROPY);
    CHECK_EQ(c[0] | c[1], 0u);
    check_cleanup();

    // The instance must be gone and the interface off before the challenge counts.
    setup();
    f.fail_acmd = ACMD_UNINSTANTIATE;
    CHECK_EQ(run(c), SEP_BL1_ERR_ENTROPY);
    CHECK_EQ(c[0] | c[1], 0u);
    check_cleanup();

    setup();
    f.ctrl_off_ignored = 1;
    CHECK_EQ(run(c), SEP_BL1_ERR_ENTROPY);
    CHECK_EQ(c[0] | c[1], 0u);

    setup();
    f.err_code_on_generate = CSRNG__ERR_CODE__SFIFO_GENBITS_ERR_bm;
    CHECK_EQ(run(c), SEP_BL1_ERR_ENTROPY);
    CHECK_EQ(c[0] | c[1], 0u);
    CHECK_EQ(FIELD(f.ctrl, CSRNG__CTRL__SW_APP_ENABLE), MUBI4_F);
}

// Nothing in CSRNG is touched when the chain is down or CTRL is locked.
static void chain_down(void) {
    uint32_t c[2];

    setup();
    f.esrc_ctrl &= ~(uint32_t)ENTROPY_SOURCE__CTRL__MODULE_ENABLE_bm;
    CHECK_EQ(run(c), SEP_BL1_ERR_ENTROPY);
    CHECK_EQ(c[0] | c[1], 0u);
    CHECK_EQ(f.num_ctrl_writes + f.num_cmds + f.cmds_while_sw_app_off, 0u);

    setup();
    f.ctrl = (f.ctrl & ~(uint32_t)CSRNG__CTRL__ENABLE_bm) | (MUBI4_F << CSRNG__CTRL__ENABLE_bp);
    CHECK_EQ(run(c), SEP_BL1_ERR_ENTROPY);
    CHECK_EQ(f.num_ctrl_writes + f.num_cmds + f.cmds_while_sw_app_off, 0u);

    setup();
    f.edn_ctrl = MUBI4_F << EDN__CTRL__EDN_ENABLE_bp;
    CHECK_EQ(run(c), SEP_BL1_ERR_ENTROPY);
    CHECK_EQ(f.num_ctrl_writes + f.num_cmds + f.cmds_while_sw_app_off, 0u);

    setup();
    f.regwen_locked = 1;
    CHECK_EQ(run(c), SEP_BL1_ERR_ENTROPY);
    CHECK_EQ(c[0] | c[1], 0u);
    CHECK_EQ(f.num_ctrl_writes + f.num_cmds + f.cmds_while_sw_app_off, 0u);
    // A locked REGWEN is not a chain that is down: the SEP ROM must not bring it up again.
    CHECK(bl1_entropy_chain_up());
}

void test_csrng(void) {
    positive();
    generate_failures();
    chain_down();
}
