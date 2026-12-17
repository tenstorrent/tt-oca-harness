/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// SEP BL1: stages SMC BL1 into SMC SRAM, measures it, releases SMC hart 0 into it and confirms
// it is running. Each step posts one status value; the sequence and its failure handling are
// the state machine of the SEP BL1 stage document. An error once RESET_VECTOR[0] may hold the
// SMC BL1 entry holds hart 0 in reset and points the vector back at the SMC Boot ROM; once the
// release write has been issued, the failure is measured as well.

#include "bl1_csrng.h"
#include "bl1_flow.h"
#include "bl1_handoff.h"
#include "bl1_mailbox.h"
#include "bl1_measure.h"
#include "bl1_mmio.h"
#include "bl1_ring.h"
#include "bl1_secure_state.h"
#include "bl1_smc.h"
#include "bl1_stage.h"
#include "bl1_state.h"
#include "bl1_status.h"
#include "bl1_time.h"
#include "bl1_zones.h"
#include "harden.h"
#include "hmac_sha256.h"
#include "sep_addr.h"
#include "sep_bl1_status.h"
#include "sep_entropy.h"
#include "smu_bl1_contract.h"

#define RECORD_KIND_OFFSET 0x24u
#define RECORD_DIGEST_OFFSET 0x28u
#define RECORD_ERROR_OFFSET 0x48u

static const struct {
    uint32_t bit;
    uint32_t value;
} warning_values[] = {
    {BL1_WARN_ZONE_MISMATCH, SEP_BL1_WARN_ZONE_MISMATCH},
    {BL1_WARN_NOT_SECURE, SEP_BL1_WARN_NOT_SECURE},
    {BL1_WARN_LIFECYCLE, SEP_BL1_WARN_LIFECYCLE},
    {BL1_WARN_DEMOTED, SEP_BL1_WARN_DEMOTED},
    {BL1_WARN_STATUS_RING, SEP_BL1_WARN_STATUS_RING},
    {BL1_WARN_PARK_FORCED, SEP_BL1_WARN_PARK_FORCED},
};

static void bl1_state_init(struct bl1_state *st, const struct bl0_state *s0) {
    uint8_t *p = (uint8_t *)st;
    for (uint32_t i = 0; i < sizeof(*st); ++i) p[i] = 0;
    for (uint32_t slot = 0; slot < MEAS_NUM_SLOTS; ++slot)
        for (uint32_t i = 0; i < BL1_DIGEST_BYTES; ++i)
            st->soft_pcr[slot][i] = s0->soft_pcr[slot][i];
    st->start_magic = BL1_STATE_MAGIC;
    st->size = (uint32_t)sizeof(*st);
    st->end_magic = BL1_STATE_MAGIC;
}

static uint32_t le32(const uint8_t *p) {
    return p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

// Posts each warning raised since a check began, once.
static void post_warnings(uint32_t before) {
    const uint32_t raised = get_bl1_state()->warnings & ~before;
    for (uint32_t i = 0; i < sizeof warning_values / sizeof warning_values[0]; i++) {
        if (raised & warning_values[i].bit) bl1_post(BL1_STATUS_WARN, warning_values[i].value);
    }
}

static void report_word(const char *key, uint32_t value) {
    bl1_puts(key);
    bl1_puthex32(value);
    bl1_puts("\n");
}

static void report_digest(const char *key, const uint8_t *digest) {
    bl1_puts(key);
    bl1_puthex_bytes(digest, BL1_DIGEST_BYTES);
    bl1_puts("\n");
}

// The debug report the virtual-platform scenarios read, printed before the verdict.
static void report(void) {
    const struct bl1_state *st = get_bl1_state();
    const struct bl0_state *s0 = get_bl0_state();
    report_word("BL1_ERROR=", st->error);
    report_word("BL1_DETAIL=", st->detail);
    report_word("BL1_WARNINGS=", st->warnings);
    report_word("BL1_RESET_CTRL=", bl1_smc_reset_ctrl());
    report_word("BL1_RECORD_KIND=", le32(st->smc_bl1_record + RECORD_KIND_OFFSET));
    report_digest("BL1_BL0_PCR0=", s0->soft_pcr[0]);
    report_digest("BL1_BL0_PCR1=", s0->soft_pcr[1]);
    report_digest("BL1_PCR0=", st->soft_pcr[0]);
    report_digest("BL1_PCR1=", st->soft_pcr[1]);
    report_digest("BL1_PCR2=", st->soft_pcr[SMU_BL1_MEAS_SLOT_SMC_BL1]);
}

__attribute__((noreturn)) static void finish(uint32_t verdict) {
    get_bl1_state()->warnings |= bl1_ring_flush();
    report();
    bl1_verdict(verdict);
    __asm__ volatile("csrci mstatus, 8");
    for (;;) __asm__ volatile("wfi");
}

// The staged record with kind 2, no digest and the error: what slot 2 attests after a failure
// once SMC BL1 may have run.
static void extend_failure_record(uint32_t error) {
    struct bl1_state *st = get_bl1_state();
    uint8_t *rec = st->smc_bl1_record;
    rec[RECORD_KIND_OFFSET] = (uint8_t)BL1_RECORD_KIND_FAILURE;
    for (uint32_t i = 1; i < 4u; i++) rec[RECORD_KIND_OFFSET + i] = 0;
    for (uint32_t i = 0; i < BL1_DIGEST_BYTES; i++) rec[RECORD_DIGEST_OFFSET + i] = 0;
    for (uint32_t i = 0; i < 4u; i++) rec[RECORD_ERROR_OFFSET + i] = (uint8_t)(error >> (8u * i));
    (void)bl1_pcr_extend(st->soft_pcr[SMU_BL1_MEAS_SLOT_SMC_BL1], rec, BL1_RECORD_BYTES, sha256);
}

void bl1_stop_failed(uint32_t error, uint32_t detail) {
    static int stopping;
    struct bl1_state *st = get_bl1_state();
    // A failure inside this function, from a driver it calls, stops without the measurement.
    const int first = !stopping;
    stopping = 1;
    if (bl1_smc_vector_set()) {
        const int held = bl1_smc_hold();
        if (!bl1_smc_restore_vector() || !held) detail |= BL1_DETAIL_CONTAIN_FAILED;
        if (first && bl1_smc_release_issued()) extend_failure_record(error);
    }
    if (bl1_ring_attached() && !bl1_smc_uncore_up()) bl1_ring_detach();
    st->error = error;
    st->detail = detail;
    bl1_post_detail(detail);
    bl1_post(BL1_STATUS_ERROR, error);
    finish(SEP_BL1_TEST_FAIL_CODE);
}

// The SEP ROM's entropy bring-up stops through here when it fails.
void rom_err_fail_ext(uint32_t error_code) {
    bl1_stop_failed(SEP_BL1_ERR_ENTROPY, error_code);
}

static void require(bl1_result_t r, uint32_t detail) {
    if (r != BL1_OK) bl1_stop_failed(r, detail);
}

static void secure_state_check(const struct bl0_state *s0, const uint8_t *manifest_body) {
    uint32_t detail = 0;
    const uint32_t before = get_bl1_state()->warnings;
    require(bl1_recheck_secure_state(s0, manifest_body, &detail, &get_bl1_state()->warnings),
            detail);
    post_warnings(before);
}

// Waits for the SMC Boot ROM to set SRAM_INIT, then reads the zone registers once each.
static void check_zones(void) {
    const uint32_t status_reg =
        SMU_BL1_SEP_VIEW(SMU_BL1_SMC_SCRATCH(SMU_BL1_SCRATCH_STATUS_TO_SEP));
    const uint32_t start_reg = SMU_BL1_SEP_VIEW(SMU_BL1_SMC_SCRATCH(SMU_BL1_SCRATCH_SAFE_START));
    const uint32_t size_reg = SMU_BL1_SEP_VIEW(SMU_BL1_SMC_SCRATCH(SMU_BL1_SCRATCH_SAFE_SIZE));
    struct bl1_smc_zone_regs regs;

    struct bl1_deadline d = bl1_deadline_us(SMU_BL1_SRAM_INIT_TIMEOUT_US);
    bl1_post_cpu_ctrl(status_reg);
    do {
        regs.status_lo = bl1_read32(status_reg);
    } while ((regs.status_lo & SMU_BL1_STATUS_SRAM_INIT) == 0u && !bl1_expired(&d));
    bl1_post_cpu_ctrl(start_reg);
    regs.start_off_lo = bl1_read32(start_reg);
    regs.start_off_hi = bl1_read32(start_reg + 4u);
    bl1_post_cpu_ctrl(size_reg);
    regs.size_lo = bl1_read32(size_reg);
    regs.size_hi = bl1_read32(size_reg + 4u);

    const uint32_t before = get_bl1_state()->warnings;
    require(bl1_check_smc_zone(&regs, &get_bl1_state()->warnings), 0);
    post_warnings(before);
}

static void measure(const struct bl1_image_desc *img, const uint8_t *digest) {
    struct bl1_state *st = get_bl1_state();
    struct bl1_smc_record rec;
    rec.load_addr = img->load_addr;
    rec.entry_point = img->entry_point;
    rec.length = (uint32_t)img->length;
    rec.kind = BL1_RECORD_KIND_STAGED;
    rec.error = 0;
    for (uint32_t i = 0; i < sizeof rec.type; i++) rec.type[i] = SMU_BL1_SMC_IMAGE_TYPE[i];
    for (uint32_t i = 0; i < BL1_DIGEST_BYTES; i++) rec.digest[i] = digest[i];
    bl1_record_serialize(&rec, st->smc_bl1_record);
    require(bl1_pcr_extend(st->soft_pcr[SMU_BL1_MEAS_SLOT_SMC_BL1], st->smc_bl1_record,
                           BL1_RECORD_BYTES, sha256),
            0);
}

int main(void) {
    bl1_warm_arm();
    const struct bl0_state *s0 = get_bl0_state();
    struct bl1_state *st = get_bl1_state();
    bl1_state_init(st, s0);
    bl1_step(SEP_BL1_STARTED);
    bl1_puts("SEP BL1\n");
    bl1_step(SEP_BL1_WARM_HANDLER_ARMED);

    struct bl1_handoff handoff;
    uint32_t detail = 0;
    const uint32_t sram_end = SEP_TOP_SEP_SRAM_BASE_ADDR + SEP_TOP_SEP_SRAM_SIZE;
    const uint32_t mfst = s0->sep_sram_manifest_addr;
    const uint32_t sram_bytes =
        (mfst >= SEP_TOP_SEP_SRAM_BASE_ADDR && mfst < sram_end) ? sram_end - mfst : 0u;
    require(bl1_check_handoff(s0, (const uint8_t *)(uintptr_t)mfst, sram_bytes, &handoff, &detail),
            detail);
    bl1_step(SEP_BL1_HANDOFF_OK);

    const uint8_t *manifest_body = (const uint8_t *)(uintptr_t)handoff.manifest_addr;
    secure_state_check(s0, manifest_body);
    bl1_step(SEP_BL1_SECURE_STATE_OK);

    check_zones();
    bl1_step(SEP_BL1_ZONES_OK);
    const uint32_t before_ring = st->warnings;
    st->warnings |= bl1_smc_uncore_up() ? bl1_ring_attach() : BL1_WARN_STATUS_RING;
    post_warnings(before_ring);

    struct bl1_image_desc img;
    require(bl1_find_smc_image(handoff.payload, handoff.payload_len, &img), 0);
    require(bl1_check_smc_image(&img), 0);
    // From here until the re-hash, no status goes to SMC SRAM: the park's first uncore check
    // follows this step's status.
    bl1_ring_suspend();
    bl1_step(SEP_BL1_IMAGE_LOCATED);

    const uint32_t before_park = st->warnings;
    require(bl1_smc_park(&detail, &st->warnings), detail);
    post_warnings(before_park);
    bl1_step(SEP_BL1_SMC_PARKED);

    uint8_t digest[BL1_DIGEST_BYTES];
    require(bl1_stage_smc_image(&img, digest), 0);
    bl1_step(SEP_BL1_STAGED_VERIFIED);
    measure(&img, digest);
    bl1_step(SEP_BL1_MEASURED);

    secure_state_check(s0, manifest_body);
    bl1_step(SEP_BL1_SECURE_STATE_RECHECKED);

    bl1_mbox_drain();
    require(bl1_open_smc_path(&detail), detail);
    bl1_step(SEP_BL1_FILTER_OPEN);

    // The SEP ROM brings the entropy chain up only for its own crypto, which a boot without
    // secure boot does not run. Bringing it up again would pulse its reset under the ROM's
    // locks, so it is brought up only when it is down.
    if (!bl1_entropy_chain_up()) (void)sep_entropy_init();
    uint32_t challenge[2];
    require(bl1_csrng_challenge(challenge), 0);
    uint64_t ch = (uint64_t)challenge[1] << 32 | challenge[0];
    ((volatile uint32_t *)challenge)[0] = 0;
    ((volatile uint32_t *)challenge)[1] = 0;

    if (st->step != BL1_STEP_TOKEN(SEP_BL1_FILTER_OPEN) ||
        harden_u32(st->step) != BL1_STEP_TOKEN(SEP_BL1_FILTER_OPEN)) {
        bl1_stop_failed(SEP_BL1_ERR_RELEASE, BL1_DETAIL_RELEASE_STEP);
    }
    const uint32_t entry = (uint32_t)(img.load_addr + img.entry_point);
    require(bl1_smc_release(entry, digest, img.hash, &detail), detail);
    bl1_step(SEP_BL1_RELEASED);

    bl1_mbox_send_challenge(ch);
    bl1_step(SEP_BL1_CHALLENGE_SENT);
    const bl1_result_t confirmed = bl1_mbox_await_confirmation(ch);
    *(volatile uint64_t *)&ch = 0;
    require(confirmed, 0);
    bl1_step(SEP_BL1_CONFIRMED);

    if (!bl1_smc_uncore_up()) bl1_stop_failed(SEP_BL1_ERR_REHASH, BL1_DETAIL_REHASH_UNCORE);
    require(bl1_rehash_smc_image(&img, digest), 0);
    bl1_step(SEP_BL1_REHASH_OK);
    if (!bl1_smc_uncore_up()) bl1_stop_failed(SEP_BL1_ERR_REHASH, BL1_DETAIL_REHASH_UNCORE);
    const uint32_t before_flush = st->warnings;
    st->warnings |= bl1_ring_flush();
    post_warnings(before_flush);

    if (!bl1_smc_restore_vector()) {
        bl1_stop_failed(SEP_BL1_ERR_RELEASE, BL1_DETAIL_RELEASE_VECTOR);
    }
    bl1_step(SEP_BL1_VECTOR_RESTORED);
    bl1_step(SEP_BL1_DONE);
    finish(SEP_BL1_TEST_PASS_CODE);
}
