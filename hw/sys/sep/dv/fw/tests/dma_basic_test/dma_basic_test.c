// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// SEP Secure DMA basic test. The CPU drives the Secure DMA and checks its
// register and copy-datapath contracts on bare sep; the copies are SRAM to SRAM
// unless a check says otherwise.
//
// main() returns the error count; startup/crt0.s turns it into the PASS/FAIL
// magic on the mailbox. Every checker logs a positive PASS line, because the
// absence of a FAIL line is not evidence. Each ERROR_CODE compare grades the
// named fields.
//
// Checks:
//   CHK-RESET      : every DMA config register, the 11 words of INTR_SRC_ADDR
//                    and of INTR_SRC_WR_VAL included, reads its documented reset
//                    value (named fields).
//   CHK-RANGE-REGWEN: an unconfigured range raises range_valid_error alone, and
//                    a limit below the base raises base_limit_error alone, each
//                    without STATUS.done and with STATUS.error=0 after its W1C;
//                    then a full valid range is locked, one-way until reset, and
//                    a base write is rejected: BASE, LIMIT and RANGE_VALID read
//                    the locked values.
//   CHK-CFG-REGWEN : the config lock engages while BUSY, so a config write does
//                    not land: SRC_ADDR_LO does not read the written 0xDEADBEEF
//                    or that value advanced by up to the transfer length
//                    (hardware also writes SRC_ADDR_LO, so no other readback is
//                    stated; the PASS line prints it). The lock releases when
//                    idle, and the write then lands.
//   CHK-COPY-MODE  : data integrity per address mode with a per-mode expected
//                    image and an untouched neighbor: INCR linear, FIXED-src
//                    replicates, FIXED-dst overwrites one location, WRAP (chunk <
//                    total) accumulates one copy per chunk.
//   CHK-CHUNK-DONE : the two-chunk WRAP copy of CHK-COPY-MODE raises
//                    STATUS.chunk_done, without done or error, after its
//                    non-final chunk, and a write of 1 to chunk_done reads back
//                    0 before the next GO and before the first GO. The final
//                    chunk sets done and leaves chunk_done 0.
//   CHK-WIDTH      : copy integrity for 1B/2B/4B transfer widths.
//   CHK-DONE-RW1C  : STATUS.done observed -> W1C -> reads back 0 (polled status).
//   CHK-ERR-OPCODE : an invalid opcode raises opcode_error alone and STATUS.error;
//                    CONTROL.OPCODE reads the opcode written;
//                    after the W1C, STATUS reads error=0 before the next GO;
//                    a subsequent good copy recovers.
//   CHK-ERR-ADDR   : four misaligned descriptors each raise STATUS.error and
//                    the ERROR_CODE bit of the misaligned side, no non-address
//                    bit and no STATUS.done; TRANSFER_WIDTH reads the width of
//                    the cell, and STATUS reads error=0 after each W1C; a
//                    subsequent good copy recovers.
//                    The other address bit is logged (INFO-ERR-ADDR-OTHER): the
//                    source and destination differ in alignment, and no text
//                    names the bit that the same-alignment rule raises.
//   CHK-ERR-ASID   : an unencoded ASID on src and on dst each raise asid_error
//                    exclusively; ADDR_SPACE_ID reads the pair of the cell;
//                    after each W1C, STATUS reads error=0 before the next GO;
//                    a subsequent good copy recovers.
//   CHK-ERR-SIZE   : an unencoded transfer width raises size_error exclusively;
//                    after the W1C, STATUS reads error=0 before the next GO;
//                    a subsequent good copy recovers.
//   CHK-ICCM       : SRAM->ICCM->SRAM round trip through the DMA returns every
//                    word over a sentinel pre-fill (every other copy here stays
//                    in SRAM; the CPU cannot access ICCM as data). The source
//                    words are overwritten before the return leg.
//   CHK-HOSTINTG   : a DMA-issued host command while the testbench injects a
//                    command integrity error raises exclusive host_path_err;
//                    CLEAR returns STATUS 0; a subsequent good copy recovers.
//   CHK-HOSTFABRIC : a DMA transfer whose destination is past the DMA CSR
//                    window completes a fabric non-OKAY and raises exclusive
//                    host_path_err with the inject pin low; CLEAR; recovery.
//   CTRL-DMA-PREWRITE: each source fill, destination clear and source overwrite
//                    in SRAM reads back as written before the DMA start that
//                    follows it; a lost word fails the check that owns the copy.

#include <stdint.h>

#include "sep_outbound_filter.h"
#include "sep_mailbox.h"
#include "sep_dma.h"

#define SRAM_BASE SEP_TOP_SEP_SRAM_BASE_ADDR
#define SRAM_SIZE SEP_TOP_SEP_SRAM_SIZE
#define DMA_PARAM_MAGIC 0xDA0A11C0u
#define ASID_OT_BOTH \
    SEP_DMA_ASID_PAIR(SECURE_DMA__ADDR_SPACE_ID__SRC_ASID_reset, \
                      SECURE_DMA__ADDR_SPACE_ID__SRC_ASID_reset)
#define DONE_OR_ERR (SECURE_DMA__STATUS__DONE_bm | SECURE_DMA__STATUS__ERROR_bm)
#define STATUS_RW1C \
    (SECURE_DMA__STATUS__DONE_bm | SECURE_DMA__STATUS__ERROR_bm | SECURE_DMA__STATUS__CHUNK_DONE_bm)
// Bounded so a transfer that never completes fails its checker (returns a STATUS
// with neither DONE nor ERROR) instead of wedging the whole run on one poll. A
// real 256 B copy completes in well under this many CSR-read iterations.
#define POLL_ITERS 4000
#define MAX_COPY_WORDS 8u
// Delay after each console marker, so the testbench can switch the integrity
// inject before the next host command; only a valid command is checked. The
// host fails a spin that is too short: CTRL-HOSTINTG-ARM-PIN requires the pin
// high at the control read and at the read after the command, and
// CTRL-HOSTINTG-HELD-PIN requires it low at the held read.
#define HOSTINTG_ARM_SPIN 4000u

// Scenario block. Layout: [0]=magic, [1]=src_off, [2]=dst_off, [3]=copy_bytes
// (16 or 32, 4-byte aligned), [4]=fill seed. The cocotb test patches this from
// the run seed; committed defaults keep a standalone directed image.
volatile uint32_t g_dma_params[5] = {
    DMA_PARAM_MAGIC, 0x0u, 0x800u, 0x10u, 0x1234567u,
};

static uint32_t src_base;
static uint32_t dst_base;
static uint32_t copy_bytes;
static uint32_t fill_seed;

static inline uint32_t rd(uint32_t a) {
    return *(volatile uint32_t *)a;
}
static inline void wr(uint32_t a, uint32_t v) {
    *(volatile uint32_t *)a = v;
}

// The named ERROR_CODE fields (secure_dma.h). Bits 31:8 are reserved with no
// stated reset, so no check grades them: rd_err() returns the named fields.
#define DMA_ERROR_CODE_FIELDS \
    (SECURE_DMA__ERROR_CODE__SRC_ADDR_ERROR_bm | SECURE_DMA__ERROR_CODE__DST_ADDR_ERROR_bm | \
     SECURE_DMA__ERROR_CODE__OPCODE_ERROR_bm | SECURE_DMA__ERROR_CODE__SIZE_ERROR_bm | \
     SECURE_DMA__ERROR_CODE__BUS_ERROR_bm | SECURE_DMA__ERROR_CODE__BASE_LIMIT_ERROR_bm | \
     SECURE_DMA__ERROR_CODE__RANGE_VALID_ERROR_bm | SECURE_DMA__ERROR_CODE__ASID_ERROR_bm)
static uint32_t rd_err(void) {
    uint32_t v = rd(SEP_TOP_SECURE_DMA_ERROR_CODE_BASE_ADDR);
    return v & (uint32_t)DMA_ERROR_CODE_FIELDS;
}

// Program + start one transfer (caller has set the locked full range), poll until
// DONE or ERROR (robust against BUSY-assert latency), and return final STATUS.
static uint32_t dma_run_asid(uint32_t src, uint32_t dst, uint32_t total, uint32_t chunk,
                             uint32_t width, uint32_t src_cfg, uint32_t dst_cfg, uint32_t opcode,
                             uint32_t asid) {
    wr(SEP_TOP_SECURE_DMA_SRC_ADDR_LO_BASE_ADDR, src);
    wr(SEP_TOP_SECURE_DMA_SRC_ADDR_HI_BASE_ADDR, 0);
    wr(SEP_TOP_SECURE_DMA_DST_ADDR_LO_BASE_ADDR, dst);
    wr(SEP_TOP_SECURE_DMA_DST_ADDR_HI_BASE_ADDR, 0);
    wr(SEP_TOP_SECURE_DMA_ADDR_SPACE_ID_BASE_ADDR, asid);
    wr(SEP_TOP_SECURE_DMA_TRANSFER_WIDTH_BASE_ADDR, width);
    wr(SEP_TOP_SECURE_DMA_TOTAL_DATA_SIZE_BASE_ADDR, total);
    wr(SEP_TOP_SECURE_DMA_CHUNK_DATA_SIZE_BASE_ADDR, chunk);
    wr(SEP_TOP_SECURE_DMA_SRC_CONFIG_BASE_ADDR, src_cfg);
    wr(SEP_TOP_SECURE_DMA_DST_CONFIG_BASE_ADDR, dst_cfg);
    wr(SEP_TOP_SECURE_DMA_CONTROL_BASE_ADDR, SECURE_DMA__CONTROL__GO_bm |
                                                 SECURE_DMA__CONTROL__INITIAL_TRANSFER_bm |
                                                 (opcode << SECURE_DMA__CONTROL__OPCODE_bp));

    uint32_t st = 0;
    int t = POLL_ITERS;
    do {
        st = rd(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
    } while (!(st & DONE_OR_ERR) && --t > 0);
    return st;
}

// The ASID every transfer uses unless it is the ASID itself under test.
static uint32_t dma_run(uint32_t src, uint32_t dst, uint32_t total, uint32_t chunk, uint32_t width,
                        uint32_t src_cfg, uint32_t dst_cfg, uint32_t opcode) {
    return dma_run_asid(src, dst, total, chunk, width, src_cfg, dst_cfg, opcode, ASID_OT_BOTH);
}

// STATUS.chunk_done record of the last dma_run_chunked() call, graded by
// chk_chunk_done(): the chunks that stopped with chunk_done and neither done nor
// error, the STATUS reads after each write of 1 to chunk_done that still show the
// bit, the STATUS of the last of those reads, and STATUS read once more after the
// poll that ended the transfer, before any write to it.
static struct {
    uint32_t raised;
    uint32_t w1c_held;
    uint32_t w1c_st;
    uint32_t final_st;
} chunk_obs;

// Write 1 to STATUS.chunk_done and read STATUS back; a read that still shows the
// bit is counted in chunk_obs.w1c_held.
static void chunk_done_w1c(void) {
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, SECURE_DMA__STATUS__CHUNK_DONE_bm);
    uint32_t st = rd(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
    if (st & SECURE_DMA__STATUS__CHUNK_DONE_bm) {
        chunk_obs.w1c_held++;
        chunk_obs.w1c_st = st;
    }
}

// Write 1 to the STATUS RW1C bits after an error leg and read STATUS back
// before the next GO, because GO also clears STATUS.error. STATUS.error is
// write-one-to-clear (hw/sys/sep/doc/dma.adoc:148-149;
// vendor/lowRISC/opentitan/overlay/regs/secure_dma/regs/secure_dma.rdl:310-317),
// so the readback must show ERROR = 0. Returns the readback.
static uint32_t error_w1c(const char *chk, int *e) {
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);
    uint32_t st = rd(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
    if (st & SECURE_DMA__STATUS__ERROR_bm) {
        sep_mbx_puts("FAIL: ");
        sep_mbx_puts(chk);
        sep_mbx_puts(" STATUS.error still set after its write of 1, STATUS ");
        sep_mbx_puthex(st);
        sep_mbx_putc('\n');
        (*e)++;
    }
    return st;
}

// Multi-chunk transfer (chunk < total). In pure memory-to-memory mode the Secure
// DMA completes ONE chunk per GO (it raises CHUNK_DONE and drops BUSY, with no
// LSIO handshake wired for SRAM on bare sep), so firmware paces the chunks: clear
// CHUNK_DONE and re-GO with INITIAL_TRANSFER=0 until the final chunk raises DONE.
// Returns the final STATUS (DONE on success, ERROR, or the last poll on timeout)
// and fills chunk_obs.
static uint32_t dma_run_chunked(uint32_t src, uint32_t dst, uint32_t total, uint32_t chunk,
                                uint32_t width, uint32_t src_cfg, uint32_t dst_cfg,
                                uint32_t opcode) {
    wr(SEP_TOP_SECURE_DMA_SRC_ADDR_LO_BASE_ADDR, src);
    wr(SEP_TOP_SECURE_DMA_SRC_ADDR_HI_BASE_ADDR, 0);
    wr(SEP_TOP_SECURE_DMA_DST_ADDR_LO_BASE_ADDR, dst);
    wr(SEP_TOP_SECURE_DMA_DST_ADDR_HI_BASE_ADDR, 0);
    wr(SEP_TOP_SECURE_DMA_ADDR_SPACE_ID_BASE_ADDR, ASID_OT_BOTH);
    wr(SEP_TOP_SECURE_DMA_TRANSFER_WIDTH_BASE_ADDR, width);
    wr(SEP_TOP_SECURE_DMA_TOTAL_DATA_SIZE_BASE_ADDR, total);
    wr(SEP_TOP_SECURE_DMA_CHUNK_DATA_SIZE_BASE_ADDR, chunk);
    wr(SEP_TOP_SECURE_DMA_SRC_CONFIG_BASE_ADDR, src_cfg);
    wr(SEP_TOP_SECURE_DMA_DST_CONFIG_BASE_ADDR, dst_cfg);

    chunk_obs.raised = 0;
    chunk_obs.w1c_held = 0;
    chunk_obs.w1c_st = 0;
    chunk_done_w1c(); // a bit left from an earlier transfer cannot count below

    uint32_t st = 0;
    uint32_t initial = SECURE_DMA__CONTROL__INITIAL_TRANSFER_bm;
    for (uint32_t guard = 0; guard < 64; guard++) { // bounded chunk count
        wr(SEP_TOP_SECURE_DMA_CONTROL_BASE_ADDR,
           SECURE_DMA__CONTROL__GO_bm | initial | (opcode << SECURE_DMA__CONTROL__OPCODE_bp));
        int t = POLL_ITERS;
        do {
            st = rd(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
        } while (!(st & (DONE_OR_ERR | SECURE_DMA__STATUS__CHUNK_DONE_bm)) && --t > 0);
        if (st & (SECURE_DMA__STATUS__DONE_bm | SECURE_DMA__STATUS__ERROR_bm)) {
            break; // whole transfer finished (or errored)
        }
        if (!(st & SECURE_DMA__STATUS__CHUNK_DONE_bm)) {
            break; // timed out with no progress
        }
        chunk_obs.raised++;
        chunk_done_w1c(); // arm the next chunk
        initial = 0;
    }
    chunk_obs.final_st = rd(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
    return st;
}

// SRAM pre-writes of the whole run, printed by CTRL-DMA-PREWRITE.
static struct {
    uint32_t fills;
    uint32_t words;
} prewrites;

// Read one pre-written SRAM word back; a word that does not hold its pre-write
// fails ``chk``, the check whose verdict depends on it. Returns 1 on a mismatch.
static int prewrite_bad(const char *chk, uint32_t addr, uint32_t exp) {
    uint32_t got = rd(addr);
    prewrites.words++;
    if (got == exp) {
        return 0;
    }
    sep_mbx_puts("FAIL: ");
    sep_mbx_puts(chk);
    sep_mbx_puts(" pre-write at ");
    sep_mbx_puthex(addr);
    sep_mbx_puts(" got ");
    sep_mbx_puthex(got);
    sep_mbx_puts(" exp ");
    sep_mbx_puthex(exp);
    sep_mbx_putc('\n');
    return 1;
}

static uint32_t next_fill(uint32_t lfsr) {
    return lfsr * 1664525u + 1013904223u;
}

// Fill ``n`` source words from the seed and read them back for ``chk``.
static int fill_src_words(const char *chk, uint32_t n, uint32_t *snap) {
    volatile uint32_t *s = (volatile uint32_t *)src_base;
    uint32_t lfsr = fill_seed;
    for (uint32_t i = 0; i < n; i++) {
        lfsr = next_fill(lfsr);
        s[i] = lfsr;
        if (snap != 0) {
            snap[i] = lfsr;
        }
    }
    __asm__ volatile("fence" ::: "memory");
    int e = 0;
    lfsr = fill_seed;
    for (uint32_t i = 0; i < n; i++) {
        lfsr = next_fill(lfsr);
        e += prewrite_bad(chk, src_base + 4u * i, lfsr);
    }
    prewrites.fills++;
    return e;
}

// Write ``value`` to ``n`` words at ``base`` and read them back for ``chk``.
static int set_words(const char *chk, uint32_t base, uint32_t n, uint32_t value) {
    for (uint32_t i = 0; i < n; i++) {
        wr(base + 4u * i, value);
    }
    __asm__ volatile("fence" ::: "memory");
    int e = 0;
    for (uint32_t i = 0; i < n; i++) {
        e += prewrite_bad(chk, base + 4u * i, value);
    }
    prewrites.fills++;
    return e;
}

// Clear ``n`` destination words to a sentinel so untouched-neighbor checks are real.
static int clear_dst_words(const char *chk, uint32_t n, uint32_t sentinel) {
    return set_words(chk, dst_base, n, sentinel);
}

// ---- CHK-RESET: read the documented reset values (call FIRST, before any write) ----

// One field's generated RDL reset, placed at its generated bit position.
#define DMA_FRST(reg, fld) \
    ((uint32_t)SECURE_DMA__##reg##__##fld##_reset << SECURE_DMA__##reg##__##fld##_bp)

// Whole-register reset of the multi-field registers: the OR of every field's
// generated reset (secure_dma.h), so a changed RDL field reset moves the
// expectation with it.
#define DMA_CONTROL_RESET \
    (DMA_FRST(CONTROL, OPCODE) | DMA_FRST(CONTROL, HARDWARE_HANDSHAKE_ENABLE) | \
     DMA_FRST(CONTROL, DIGEST_SWAP) | DMA_FRST(CONTROL, INITIAL_TRANSFER) | \
     DMA_FRST(CONTROL, ABORT) | DMA_FRST(CONTROL, GO))
#define DMA_ADDR_SPACE_ID_RESET \
    (DMA_FRST(ADDR_SPACE_ID, SRC_ASID) | DMA_FRST(ADDR_SPACE_ID, DST_ASID))
#define DMA_INTR_ENABLE_RESET \
    (DMA_FRST(INTR_ENABLE, DMA_DONE) | DMA_FRST(INTR_ENABLE, DMA_CHUNK_DONE) | \
     DMA_FRST(INTR_ENABLE, DMA_ERROR))
#define DMA_SRC_CONFIG_RESET (DMA_FRST(SRC_CONFIG, INCREMENT) | DMA_FRST(SRC_CONFIG, WRAP))
#define DMA_DST_CONFIG_RESET (DMA_FRST(DST_CONFIG, INCREMENT) | DMA_FRST(DST_CONFIG, WRAP))
#define DMA_STATUS_RESET \
    (DMA_FRST(STATUS, BUSY) | DMA_FRST(STATUS, DONE) | DMA_FRST(STATUS, ABORTED) | \
     DMA_FRST(STATUS, ERROR) | DMA_FRST(STATUS, SHA2_DIGEST_VALID) | DMA_FRST(STATUS, CHUNK_DONE))
#define DMA_ERROR_CODE_RESET \
    (DMA_FRST(ERROR_CODE, SRC_ADDR_ERROR) | DMA_FRST(ERROR_CODE, DST_ADDR_ERROR) | \
     DMA_FRST(ERROR_CODE, OPCODE_ERROR) | DMA_FRST(ERROR_CODE, SIZE_ERROR) | \
     DMA_FRST(ERROR_CODE, BUS_ERROR) | DMA_FRST(ERROR_CODE, BASE_LIMIT_ERROR) | \
     DMA_FRST(ERROR_CODE, RANGE_VALID_ERROR) | DMA_FRST(ERROR_CODE, ASID_ERROR))

// Named-field mask of each multi-field register: the OR of its generated field
// masks. Bits outside the named fields are reserved with no stated reset
// (vendor/lowRISC/opentitan/upstream/hw/ip/dma/doc/registers.md, "Reset mask"
// of each register), so CHK-RESET grades the named fields.
#define DMA_CONTROL_FIELDS \
    (SECURE_DMA__CONTROL__OPCODE_bm | SECURE_DMA__CONTROL__HARDWARE_HANDSHAKE_ENABLE_bm | \
     SECURE_DMA__CONTROL__DIGEST_SWAP_bm | SECURE_DMA__CONTROL__INITIAL_TRANSFER_bm | \
     SECURE_DMA__CONTROL__ABORT_bm | SECURE_DMA__CONTROL__GO_bm)
#define DMA_ADDR_SPACE_ID_FIELDS \
    (SECURE_DMA__ADDR_SPACE_ID__SRC_ASID_bm | SECURE_DMA__ADDR_SPACE_ID__DST_ASID_bm)
#define DMA_INTR_ENABLE_FIELDS \
    (SECURE_DMA__INTR_ENABLE__DMA_DONE_bm | SECURE_DMA__INTR_ENABLE__DMA_CHUNK_DONE_bm | \
     SECURE_DMA__INTR_ENABLE__DMA_ERROR_bm)
#define DMA_SRC_CONFIG_FIELDS \
    (SECURE_DMA__SRC_CONFIG__INCREMENT_bm | SECURE_DMA__SRC_CONFIG__WRAP_bm)
#define DMA_DST_CONFIG_FIELDS \
    (SECURE_DMA__DST_CONFIG__INCREMENT_bm | SECURE_DMA__DST_CONFIG__WRAP_bm)
#define DMA_STATUS_FIELDS \
    (SECURE_DMA__STATUS__BUSY_bm | SECURE_DMA__STATUS__DONE_bm | SECURE_DMA__STATUS__ABORTED_bm | \
     SECURE_DMA__STATUS__ERROR_bm | SECURE_DMA__STATUS__SHA2_DIGEST_VALID_bm | \
     SECURE_DMA__STATUS__CHUNK_DONE_bm)

// Compare the named fields of one register with its reset value; returns 1 on a mismatch.
static int chk_reset_reg(const char *name, uint32_t addr, uint32_t exp, uint32_t fields) {
    uint32_t raw = rd(addr);
    uint32_t got = raw & fields;
    if (got == exp) {
        return 0;
    }
    sep_mbx_puts("FAIL: CHK-RESET ");
    sep_mbx_puts(name);
    sep_mbx_puts(" at ");
    sep_mbx_puthex(addr);
    sep_mbx_puts(" got ");
    sep_mbx_puthex(got);
    sep_mbx_puts(" exp ");
    sep_mbx_puthex(exp);
    sep_mbx_putc('\n');
    return 1;
}

static int chk_reset(void) {
    int e = 0;
    struct {
        const char *name;
        uint32_t addr;
        uint32_t exp;
        uint32_t fields;
    } regs[] = {
        // Single-field registers use the generated field reset and mask.
        // Multi-field registers have only per-field resets, so the expectation
        // is their OR (DMA_*_RESET above) over the named fields (DMA_*_FIELDS).
        {"TRANSFER_WIDTH", SEP_TOP_SECURE_DMA_TRANSFER_WIDTH_BASE_ADDR,
         SECURE_DMA__TRANSFER_WIDTH__TRANSACTION_WIDTH_reset,
         SECURE_DMA__TRANSFER_WIDTH__TRANSACTION_WIDTH_bm},
        {"CONTROL", SEP_TOP_SECURE_DMA_CONTROL_BASE_ADDR, DMA_CONTROL_RESET, DMA_CONTROL_FIELDS},
        {"SRC_CONFIG", SEP_TOP_SECURE_DMA_SRC_CONFIG_BASE_ADDR, DMA_SRC_CONFIG_RESET,
         DMA_SRC_CONFIG_FIELDS},
        {"DST_CONFIG", SEP_TOP_SECURE_DMA_DST_CONFIG_BASE_ADDR, DMA_DST_CONFIG_RESET,
         DMA_DST_CONFIG_FIELDS},
        {"CFG_REGWEN", SEP_TOP_SECURE_DMA_CFG_REGWEN_BASE_ADDR,
         SECURE_DMA__CFG_REGWEN__REGWEN_reset, SECURE_DMA__CFG_REGWEN__REGWEN_bm},
        {"RANGE_REGWEN", SEP_TOP_SECURE_DMA_RANGE_REGWEN_BASE_ADDR,
         SECURE_DMA__RANGE_REGWEN__REGWEN_reset, SECURE_DMA__RANGE_REGWEN__REGWEN_bm},
        {"RANGE_VALID", SEP_TOP_SECURE_DMA_RANGE_VALID_BASE_ADDR,
         SECURE_DMA__RANGE_VALID__RANGE_VALID_reset, SECURE_DMA__RANGE_VALID__RANGE_VALID_bm},
        {"STATUS", SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, DMA_STATUS_RESET, DMA_STATUS_FIELDS},
        {"ERROR_CODE", SEP_TOP_SECURE_DMA_ERROR_CODE_BASE_ADDR, DMA_ERROR_CODE_RESET,
         DMA_ERROR_CODE_FIELDS},
        {"SRC_ADDR_LO", SEP_TOP_SECURE_DMA_SRC_ADDR_LO_BASE_ADDR,
         SECURE_DMA__SRC_ADDR_LO__SRC_ADDR_LO_reset, SECURE_DMA__SRC_ADDR_LO__SRC_ADDR_LO_bm},
        {"DST_ADDR_LO", SEP_TOP_SECURE_DMA_DST_ADDR_LO_BASE_ADDR,
         SECURE_DMA__DST_ADDR_LO__DST_ADDR_LO_reset, SECURE_DMA__DST_ADDR_LO__DST_ADDR_LO_bm},
        {"SRC_ADDR_HI", SEP_TOP_SECURE_DMA_SRC_ADDR_HI_BASE_ADDR,
         SECURE_DMA__SRC_ADDR_HI__SRC_ADDR_HI_reset, SECURE_DMA__SRC_ADDR_HI__SRC_ADDR_HI_bm},
        {"DST_ADDR_HI", SEP_TOP_SECURE_DMA_DST_ADDR_HI_BASE_ADDR,
         SECURE_DMA__DST_ADDR_HI__DST_ADDR_HI_reset, SECURE_DMA__DST_ADDR_HI__DST_ADDR_HI_bm},
        {"ADDR_SPACE_ID", SEP_TOP_SECURE_DMA_ADDR_SPACE_ID_BASE_ADDR, DMA_ADDR_SPACE_ID_RESET,
         DMA_ADDR_SPACE_ID_FIELDS},
        {"ENABLED_MEMORY_RANGE_BASE", SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_BASE_BASE_ADDR,
         SECURE_DMA__ENABLED_MEMORY_RANGE_BASE__BASE_reset,
         SECURE_DMA__ENABLED_MEMORY_RANGE_BASE__BASE_bm},
        {"ENABLED_MEMORY_RANGE_LIMIT", SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_LIMIT_BASE_ADDR,
         SECURE_DMA__ENABLED_MEMORY_RANGE_LIMIT__LIMIT_reset,
         SECURE_DMA__ENABLED_MEMORY_RANGE_LIMIT__LIMIT_bm},
        {"INTR_ENABLE", SEP_TOP_SECURE_DMA_INTR_ENABLE_BASE_ADDR, DMA_INTR_ENABLE_RESET,
         DMA_INTR_ENABLE_FIELDS},
        {"HANDSHAKE_INTR_ENABLE", SEP_TOP_SECURE_DMA_HANDSHAKE_INTR_ENABLE_BASE_ADDR,
         SECURE_DMA__HANDSHAKE_INTR_ENABLE__MASK_reset, SECURE_DMA__HANDSHAKE_INTR_ENABLE__MASK_bm},
        {"CLEAR_INTR_SRC", SEP_TOP_SECURE_DMA_CLEAR_INTR_SRC_BASE_ADDR,
         SECURE_DMA__CLEAR_INTR_SRC__SOURCE_reset, SECURE_DMA__CLEAR_INTR_SRC__SOURCE_bm},
        {"CLEAR_INTR_BUS", SEP_TOP_SECURE_DMA_CLEAR_INTR_BUS_BASE_ADDR,
         SECURE_DMA__CLEAR_INTR_BUS__BUS_reset, SECURE_DMA__CLEAR_INTR_BUS__BUS_bm},
        {"TOTAL_DATA_SIZE", SEP_TOP_SECURE_DMA_TOTAL_DATA_SIZE_BASE_ADDR,
         SECURE_DMA__TOTAL_DATA_SIZE__DATA_SIZE_reset, SECURE_DMA__TOTAL_DATA_SIZE__DATA_SIZE_bm},
        {"CHUNK_DATA_SIZE", SEP_TOP_SECURE_DMA_CHUNK_DATA_SIZE_BASE_ADDR,
         SECURE_DMA__CHUNK_DATA_SIZE__DATA_SIZE_reset, SECURE_DMA__CHUNK_DATA_SIZE__DATA_SIZE_bm},
    };
    const uint32_t nregs = (uint32_t)(sizeof(regs) / sizeof(regs[0]));
    for (uint32_t i = 0; i < nregs; i++) {
        e += chk_reset_reg(regs[i].name, regs[i].addr, regs[i].exp, regs[i].fields);
    }
    for (uint32_t i = 0; i < SEP_TOP_SECURE_DMA_INTR_SRC_ADDR_0_NUM; i++) {
        e += chk_reset_reg("INTR_SRC_ADDR", SEP_TOP_SECURE_DMA_INTR_SRC_ADDR_0_BASE_ADDR(i),
                           SECURE_DMA__INTR_SRC_ADDR_0__ADDR_0_reset,
                           SECURE_DMA__INTR_SRC_ADDR_0__ADDR_0_bm);
    }
    for (uint32_t i = 0; i < SEP_TOP_SECURE_DMA_INTR_SRC_WR_VAL_0_NUM; i++) {
        e += chk_reset_reg("INTR_SRC_WR_VAL", SEP_TOP_SECURE_DMA_INTR_SRC_WR_VAL_0_BASE_ADDR(i),
                           SECURE_DMA__INTR_SRC_WR_VAL_0__WR_VAL_0_reset,
                           SECURE_DMA__INTR_SRC_WR_VAL_0__WR_VAL_0_bm);
    }
    if (!e) {
        sep_mbx_puts("CHK-RESET PASS: ");
        sep_mbx_puthex(nregs + SEP_TOP_SECURE_DMA_INTR_SRC_ADDR_0_NUM +
                       SEP_TOP_SECURE_DMA_INTR_SRC_WR_VAL_0_NUM);
        sep_mbx_puts(" DMA config register words, named fields at documented reset values\n");
    }
    return e;
}

// ---- CHK-CFG-REGWEN: HW auto-lock while BUSY rejects a config write ----
static int chk_cfg_regwen(void) {
    int e = 0;
    // A 256 B copy (64 beats) stays BUSY long enough for the CPU to observe the
    // lock on its very next CSR read, without bloating sim time.
    const uint32_t len = 0x100u;
    e += fill_src_words("CHK-CFG-REGWEN", len / 4, 0);
    wr(SEP_TOP_SECURE_DMA_SRC_ADDR_LO_BASE_ADDR, src_base);
    wr(SEP_TOP_SECURE_DMA_SRC_ADDR_HI_BASE_ADDR, 0);
    wr(SEP_TOP_SECURE_DMA_DST_ADDR_LO_BASE_ADDR, dst_base);
    wr(SEP_TOP_SECURE_DMA_DST_ADDR_HI_BASE_ADDR, 0);
    wr(SEP_TOP_SECURE_DMA_ADDR_SPACE_ID_BASE_ADDR, ASID_OT_BOTH);
    wr(SEP_TOP_SECURE_DMA_TRANSFER_WIDTH_BASE_ADDR, SEP_DMA_WIDTH_4B);
    wr(SEP_TOP_SECURE_DMA_TOTAL_DATA_SIZE_BASE_ADDR, len);
    wr(SEP_TOP_SECURE_DMA_CHUNK_DATA_SIZE_BASE_ADDR, len);
    wr(SEP_TOP_SECURE_DMA_SRC_CONFIG_BASE_ADDR, SECURE_DMA__SRC_CONFIG__INCREMENT_bm);
    wr(SEP_TOP_SECURE_DMA_DST_CONFIG_BASE_ADDR, SECURE_DMA__DST_CONFIG__INCREMENT_bm);
    wr(SEP_TOP_SECURE_DMA_CONTROL_BASE_ADDR,
       SECURE_DMA__CONTROL__GO_bm | SECURE_DMA__CONTROL__INITIAL_TRANSFER_bm | SEP_DMA_OPCODE_COPY);

    // Sample BUSY + CFG_REGWEN immediately; the copy must still be running.
    uint32_t st = rd(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
    uint32_t regwen_busy = rd(SEP_TOP_SECURE_DMA_CFG_REGWEN_BASE_ADDR);
    if (!(st & SECURE_DMA__STATUS__BUSY_bm)) {
        sep_mbx_puts("FAIL: CHK-CFG-REGWEN copy finished too fast to observe BUSY\n");
        return e + 1;
    }
    if (regwen_busy != SEP_DMA_REGWEN_LOCKED) {
        sep_mbx_puts("FAIL: CHK-CFG-REGWEN not locked while BUSY, got ");
        sep_mbx_puthex(regwen_busy);
        sep_mbx_putc('\n');
        e++;
    }
    // A config write while locked does not land. Hardware also writes
    // SRC_ADDR_LO and advances it by at most the transfer length, so a
    // readback in [0xDEADBEEF, 0xDEADBEEF + len] is the written value.
    wr(SEP_TOP_SECURE_DMA_SRC_ADDR_LO_BASE_ADDR, 0xDEADBEEFu);
    uint32_t after = rd(SEP_TOP_SECURE_DMA_SRC_ADDR_LO_BASE_ADDR);
    if ((uint32_t)(after - 0xDEADBEEFu) <= len) {
        sep_mbx_puts("FAIL: CHK-CFG-REGWEN config write not rejected while locked, got ");
        sep_mbx_puthex(after);
        sep_mbx_putc('\n');
        e++;
    }
    // Drain the copy.
    int t = POLL_ITERS;
    do {
        st = rd(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
    } while (!(st & DONE_OR_ERR) && --t > 0);
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);

    uint32_t regwen_idle = rd(SEP_TOP_SECURE_DMA_CFG_REGWEN_BASE_ADDR);
    if (regwen_idle != SEP_DMA_REGWEN_UNLOCKED) {
        sep_mbx_puts("FAIL: CHK-CFG-REGWEN not unlocked when idle, got ");
        sep_mbx_puthex(regwen_idle);
        sep_mbx_putc('\n');
        e++;
    }
    // The same config write now lands.
    wr(SEP_TOP_SECURE_DMA_SRC_ADDR_LO_BASE_ADDR, 0xDEADBEEFu);
    if (rd(SEP_TOP_SECURE_DMA_SRC_ADDR_LO_BASE_ADDR) != 0xDEADBEEFu) {
        sep_mbx_puts("FAIL: CHK-CFG-REGWEN config write rejected while idle\n");
        e++;
    }
    if (!e) {
        sep_mbx_puts("CHK-CFG-REGWEN PASS: locked 0x9 while BUSY, SRC_ADDR_LO busy readback ");
        sep_mbx_puthex(after);
        sep_mbx_puts(" outside the written band [0xDEADBEEF, ");
        sep_mbx_puthex(0xDEADBEEFu + len);
        sep_mbx_puts("]; unlocked 0x6 when idle (write lands)\n");
    }
    return e;
}

// ---- CHK-RANGE-REGWEN: range gating + RANGE_REGWEN lock (one-way until reset) ----
static int chk_range_regwen(void) {
    int e = 0;
    // (a) Range gating: RANGE_VALID still 0 (reset) -> a transfer errors.
    // EXCLUSIVE compare, like (a2): the descriptor is otherwise legal (4-byte
    // width, aligned addresses, non-zero sizes, OT ASID, COPY opcode, BASE 0 not
    // above LIMIT 0), so range_valid_error is the only named bit it may raise.
    uint32_t st = dma_run(src_base, dst_base, 0x10u, 0x10u, SEP_DMA_WIDTH_4B,
                          SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                          SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
    uint32_t err = rd_err();
    if (!(st & SECURE_DMA__STATUS__ERROR_bm) ||
        err != SECURE_DMA__ERROR_CODE__RANGE_VALID_ERROR_bm) {
        sep_mbx_puts("FAIL: CHK-RANGE-REGWEN RANGE_VALID=0 did not raise "
                     "range_valid_error alone (status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(" err ");
        sep_mbx_puthex(err);
        sep_mbx_puts(")\n");
        e++;
    }
    // A refused start completes no transfer.
    if (st & SECURE_DMA__STATUS__DONE_bm) {
        sep_mbx_puts("FAIL: CHK-RANGE-REGWEN RANGE_VALID=0 set STATUS.done\n");
        e++;
    }
    const uint32_t w1c_valid = error_w1c("CHK-RANGE-REGWEN RANGE_VALID=0", &e);

    // (a2) An inverted range: limit below base raises base_limit_error. This has
    // to run here, while the range registers are still writable -- the
    // RANGE_REGWEN lock below is one-way until reset, so after it latches, a write to
    // BASE or LIMIT is rejected and the range stays whatever was locked in.
    wr(SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_BASE_BASE_ADDR, 0x00002000u);
    wr(SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_LIMIT_BASE_ADDR, 0x00001000u);
    wr(SEP_TOP_SECURE_DMA_RANGE_VALID_BASE_ADDR, 0x1u);
    st = dma_run(src_base, dst_base, 0x10u, 0x10u, SEP_DMA_WIDTH_4B,
                 SECURE_DMA__SRC_CONFIG__INCREMENT_bm, SECURE_DMA__DST_CONFIG__INCREMENT_bm,
                 SEP_DMA_OPCODE_COPY);
    err = rd_err();
    // EXCLUSIVE compare: an ERROR_CODE that raises base_limit_error together with
    // an address or width bit means the block mis-classified the fault, and a
    // subset test would call that a pass.
    if (!(st & SECURE_DMA__STATUS__ERROR_bm) ||
        err != SECURE_DMA__ERROR_CODE__BASE_LIMIT_ERROR_bm) {
        sep_mbx_puts("FAIL: CHK-RANGE-REGWEN limit below base did not raise "
                     "base_limit_error alone (status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(" err ");
        sep_mbx_puthex(err);
        sep_mbx_puts(")\n");
        e++;
    }
    if (st & SECURE_DMA__STATUS__DONE_bm) {
        sep_mbx_puts("FAIL: CHK-RANGE-REGWEN inverted range set STATUS.done\n");
        e++;
    }
    const uint32_t w1c_inverted = error_w1c("CHK-RANGE-REGWEN inverted range", &e);

    // (b) Program a full valid range, then close the RANGE_REGWEN lock.
    // Positive control first: write a NON-reset value and prove it lands. Otherwise the
    // post-lock "still reads the old value" check below is satisfied identically by a
    // working REGWEN, a read-only register, and a missing decode.
    wr(SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_BASE_BASE_ADDR, 0x00001000u);
    if (rd(SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_BASE_BASE_ADDR) != 0x00001000u) {
        sep_mbx_puts("FAIL: CHK-RANGE-REGWEN RANGE_BASE not writable before lock\n");
        return e + 1;
    }
    wr(SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_BASE_BASE_ADDR, 0x0u);
    wr(SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_LIMIT_BASE_ADDR, 0xFFFFFFFFu);
    wr(SEP_TOP_SECURE_DMA_RANGE_VALID_BASE_ADDR, 0x1u);
    wr(SEP_TOP_SECURE_DMA_RANGE_REGWEN_BASE_ADDR, SEP_DMA_REGWEN_LOCKED);
    if (rd(SEP_TOP_SECURE_DMA_RANGE_REGWEN_BASE_ADDR) != SEP_DMA_REGWEN_LOCKED) {
        sep_mbx_puts("FAIL: CHK-RANGE-REGWEN did not latch locked\n");
        e++;
    }
    // (c) A range-register write must now be rejected (one-way until reset).
    wr(SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_BASE_BASE_ADDR, 0xCAFE0000u);
    // The testbench finds this write and the BASE read after it on the LSU bus
    // (CTRL-DMA-REFUSED-WR). The other two reads show that the whole range is
    // the locked one, not a value left from the inverted range above.
    const uint32_t base = rd(SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_BASE_BASE_ADDR);
    const uint32_t limit = rd(SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_LIMIT_BASE_ADDR);
    const uint32_t valid =
        rd(SEP_TOP_SECURE_DMA_RANGE_VALID_BASE_ADDR) & SECURE_DMA__RANGE_VALID__RANGE_VALID_bm;
    if (base != 0x0u || limit != 0xFFFFFFFFu || valid != 0x1u) {
        sep_mbx_puts("FAIL: CHK-RANGE-REGWEN locked range got BASE ");
        sep_mbx_puthex(base);
        sep_mbx_puts(" LIMIT ");
        sep_mbx_puthex(limit);
        sep_mbx_puts(" RANGE_VALID ");
        sep_mbx_puthex(valid);
        sep_mbx_puts(" exp 0x00000000 0xffffffff 0x00000001\n");
        e++;
    }
    if (!e) {
        sep_mbx_puts("CHK-RANGE-REGWEN PASS: RANGE_VALID=0 raised range_valid_error "
                     "exclusively, limit-below-base raised base_limit_error exclusively, "
                     "both with no STATUS.done, STATUS after W1C ");
        sep_mbx_puthex(w1c_valid);
        sep_mbx_putc(' ');
        sep_mbx_puthex(w1c_inverted);
        sep_mbx_puts(" (error=0); locked 0x9, after a refused BASE write BASE ");
        sep_mbx_puthex(base);
        sep_mbx_puts(" LIMIT ");
        sep_mbx_puthex(limit);
        sep_mbx_puts(" RANGE_VALID ");
        sep_mbx_puthex(valid);
        sep_mbx_putc('\n');
    }
    return e;
}

// Verify ``n`` destination words match ``expect[i]`` and ``DST[n]`` is the sentinel.
static int check_words(const uint32_t *expect, uint32_t n, uint32_t sentinel, const char *tag) {
    volatile uint32_t *d = (volatile uint32_t *)dst_base;
    for (uint32_t i = 0; i < n; i++) {
        if (d[i] != expect[i]) {
            sep_mbx_puts("FAIL: ");
            sep_mbx_puts(tag);
            sep_mbx_puts(" word ");
            sep_mbx_puthex(i);
            sep_mbx_puts(" got ");
            sep_mbx_puthex(d[i]);
            sep_mbx_puts(" exp ");
            sep_mbx_puthex(expect[i]);
            sep_mbx_putc('\n');
            return 1;
        }
    }
    if (d[n] != sentinel) {
        sep_mbx_puts("FAIL: ");
        sep_mbx_puts(tag);
        sep_mbx_puts(" neighbor word clobbered ");
        sep_mbx_puthex(d[n]);
        sep_mbx_putc('\n');
        return 1;
    }
    return 0;
}

// Run one address-mode copy and verify its expected image + neighbor. Always logs
// the STATUS + ERROR_CODE on a no-clean-DONE failure (no silent short-circuit), so
// the kept log names which mode failed and why.
static int run_mode(const char *tag, uint32_t total, uint32_t chunk, uint32_t src_cfg,
                    uint32_t dst_cfg, const uint32_t *exp, uint32_t nexp, uint32_t sentinel) {
    int bad = clear_dst_words(tag, nexp + 1, sentinel);
    uint32_t st = (chunk < total)
                      ? dma_run_chunked(src_base, dst_base, total, chunk, SEP_DMA_WIDTH_4B, src_cfg,
                                        dst_cfg, SEP_DMA_OPCODE_COPY)
                      : dma_run(src_base, dst_base, total, chunk, SEP_DMA_WIDTH_4B, src_cfg,
                                dst_cfg, SEP_DMA_OPCODE_COPY);
    if (!(st & SECURE_DMA__STATUS__DONE_bm) || (st & SECURE_DMA__STATUS__ERROR_bm)) {
        sep_mbx_puts("FAIL: ");
        sep_mbx_puts(tag);
        sep_mbx_puts(" no clean DONE, status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(" err ");
        sep_mbx_puthex(rd_err());
        sep_mbx_putc('\n');
        bad = 1;
    } else if (check_words(exp, nexp, sentinel, tag)) {
        bad = 1;
    }
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);
    return bad;
}

// ---- CHK-CHUNK-DONE: STATUS.chunk_done of the last multi-chunk copy ----
// vendor/lowRISC/opentitan/overlay/regs/secure_dma/regs/secure_dma.rdl, STATUS.CHUNK_DONE:
// "Transfer of a single chunk is complete. Only raised for multi-chunk
// memory-to-memory transfers.", onwrite = woclr. Each of the nchunks - 1
// non-final chunks stops with chunk_done and neither done nor error, and each
// write of 1 to chunk_done reads back 0. The final chunk stops with done and
// without chunk_done: "The chunk that completes TOTAL_DATA_SIZE sets STATUS.DONE
// instead of STATUS.CHUNK_DONE" (doc/programmer/src/sep-programming.adoc:782-783).
static int chk_chunk_done(uint32_t nchunks) {
    int e = 0;
    if (chunk_obs.raised != nchunks - 1u) {
        sep_mbx_puts("FAIL: CHK-CHUNK-DONE non-final chunks with chunk_done ");
        sep_mbx_puthex(chunk_obs.raised);
        sep_mbx_puts(" exp ");
        sep_mbx_puthex(nchunks - 1u);
        sep_mbx_puts(" final status ");
        sep_mbx_puthex(chunk_obs.final_st);
        sep_mbx_putc('\n');
        e++;
    }
    if (chunk_obs.w1c_held != 0) {
        sep_mbx_puts("FAIL: CHK-CHUNK-DONE chunk_done still set after its write of 1 on ");
        sep_mbx_puthex(chunk_obs.w1c_held);
        sep_mbx_puts(" reads, status ");
        sep_mbx_puthex(chunk_obs.w1c_st);
        sep_mbx_putc('\n');
        e++;
    }
    if ((chunk_obs.final_st & (SECURE_DMA__STATUS__DONE_bm | SECURE_DMA__STATUS__CHUNK_DONE_bm)) !=
        SECURE_DMA__STATUS__DONE_bm) {
        sep_mbx_puts("FAIL: CHK-CHUNK-DONE final chunk did not set done alone, status ");
        sep_mbx_puthex(chunk_obs.final_st);
        sep_mbx_putc('\n');
        e++;
    }
    if (!e) {
        sep_mbx_puts("CHK-CHUNK-DONE PASS: chunk_done on ");
        sep_mbx_puthex(chunk_obs.raised);
        sep_mbx_puts(" of ");
        sep_mbx_puthex(nchunks);
        sep_mbx_puts(" chunks without done or error; each write of 1 reads back 0; "
                     "final chunk done=1 chunk_done=0, status ");
        sep_mbx_puthex(chunk_obs.final_st);
        sep_mbx_putc('\n');
    }
    return e;
}

// ---- CHK-COPY-MODE: per address-mode expected image + neighbor ----
static int chk_copy_mode(void) {
    int e = 0;
    const uint32_t SENT = 0xA5A5A5A5u;
    uint32_t snap[MAX_COPY_WORDS];
    uint32_t exp[MAX_COPY_WORDS];
    const uint32_t nwords = copy_bytes / 4u;
    const uint32_t half = nwords / 2u;

    // snap is the independent expected image, computed and not re-read from SRAM.
    e += fill_src_words("CHK-COPY-MODE", nwords, snap);

    // (1) INCR/INCR linear copy: dst[i] = src[i].
    for (uint32_t i = 0; i < nwords; i++) {
        exp[i] = snap[i];
    }
    e +=
        run_mode("CHK-COPY-MODE INCR", copy_bytes, copy_bytes, SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                 SECURE_DMA__DST_CONFIG__INCREMENT_bm, exp, nwords, SENT);

    // (2) FIXED src (re-read in place) + INCR dst: dst[i] = src[0] (replicate).
    for (uint32_t i = 0; i < nwords; i++) {
        exp[i] = snap[0];
    }
    e +=
        run_mode("CHK-COPY-MODE FIXED-src", copy_bytes, copy_bytes, SECURE_DMA__SRC_CONFIG__WRAP_bm,
                 SECURE_DMA__DST_CONFIG__INCREMENT_bm, exp, nwords, SENT);

    // (3) INCR src + FIXED dst (overwrite in place): dst[0] = src[last], dst[1] untouched.
    exp[0] = snap[nwords - 1u];
    e += run_mode("CHK-COPY-MODE FIXED-dst", copy_bytes, copy_bytes,
                  SECURE_DMA__SRC_CONFIG__INCREMENT_bm, SECURE_DMA__DST_CONFIG__WRAP_bm, exp, 1,
                  SENT);

    // (4) WRAP src (chunk < total) + INCR dst: two chunks of half words; the source
    // wraps to its start each chunk, so dst = first half twice.
    for (uint32_t i = 0; i < half; i++) {
        exp[i] = snap[i];
        exp[half + i] = snap[i];
    }
    e += run_mode("CHK-COPY-MODE WRAP-src", copy_bytes, copy_bytes / 2u,
                  (SECURE_DMA__SRC_CONFIG__INCREMENT_bm | SECURE_DMA__SRC_CONFIG__WRAP_bm),
                  SECURE_DMA__DST_CONFIG__INCREMENT_bm, exp, nwords, SENT);

    if (!e) {
        sep_mbx_puts("CHK-COPY-MODE PASS: INCR linear / FIXED-src replicate / "
                     "FIXED-dst overwrite / WRAP chunk-accumulate, neighbors intact\n");
    }
    return e + chk_chunk_done(2u); // the WRAP-src copy is the last multi-chunk copy
}

// ---- CHK-WIDTH: INCR copy integrity at 1B / 2B / 4B ----
static int chk_width(void) {
    int e = 0;
    const uint32_t SENT = 0x5A5A5A5Au;
    const uint32_t bytes = copy_bytes;
    volatile uint8_t *sb = (volatile uint8_t *)src_base;
    volatile uint8_t *db = (volatile uint8_t *)dst_base;
    uint32_t widths[3] = {SEP_DMA_WIDTH_1B, SEP_DMA_WIDTH_2B, SEP_DMA_WIDTH_4B};

    e += fill_src_words("CHK-WIDTH", bytes / 4, 0);
    for (int w = 0; w < 3; w++) {
        e += clear_dst_words("CHK-WIDTH", bytes / 4 + 1, SENT);
        uint32_t st = dma_run(src_base, dst_base, bytes, bytes, widths[w],
                              SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                              SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
        // Read the width back: the copy alone cannot tell the widths apart, since
        // a width register that ignored writes would still copy every byte.
        uint32_t wr_rb = rd(SEP_TOP_SECURE_DMA_TRANSFER_WIDTH_BASE_ADDR) &
                         SECURE_DMA__TRANSFER_WIDTH__TRANSACTION_WIDTH_bm;
        if (wr_rb != widths[w]) {
            sep_mbx_puts("FAIL: CHK-WIDTH TRANSFER_WIDTH readback ");
            sep_mbx_puthex(wr_rb);
            sep_mbx_puts(" != written ");
            sep_mbx_puthex(widths[w]);
            sep_mbx_putc('\n');
            e++;
        }
        int bad = (!(st & SECURE_DMA__STATUS__DONE_bm) || (st & SECURE_DMA__STATUS__ERROR_bm));
        for (uint32_t i = 0; i < bytes && !bad; i++) {
            if (db[i] != sb[i]) bad = 1;
        }
        if (bad) {
            sep_mbx_puts("FAIL: CHK-WIDTH width-enc ");
            sep_mbx_puthex(widths[w]);
            sep_mbx_puts(" copy mismatch (status ");
            sep_mbx_puthex(st);
            sep_mbx_puts(")\n");
            e++;
        }
        wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);
    }
    if (!e) {
        sep_mbx_puts("CHK-WIDTH PASS: TRANSFER_WIDTH 1B/2B/4B each read back as written, copies "
                     "byte-exact\n");
    }
    return e;
}

// ---- CHK-DONE-RW1C: STATUS.done observed -> W1C -> reads back 0 ----
static int chk_done_rw1c(void) {
    int e = 0;
    const uint32_t SENT = 0x33333333u;
    const uint32_t nwords = copy_bytes / 4u;
    e += fill_src_words("CHK-DONE-RW1C", nwords, 0);
    e += clear_dst_words("CHK-DONE-RW1C", nwords + 1, SENT);
    uint32_t st = dma_run(src_base, dst_base, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                          SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                          SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
    if (!(st & SECURE_DMA__STATUS__DONE_bm)) {
        sep_mbx_puts("FAIL: CHK-DONE-RW1C STATUS.done not observed\n");
        return e + 1;
    }
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, SECURE_DMA__STATUS__DONE_bm); // W1C
    uint32_t after = rd(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
    if (after & SECURE_DMA__STATUS__DONE_bm) {
        sep_mbx_puts("FAIL: CHK-DONE-RW1C STATUS.done did not clear, got ");
        sep_mbx_puthex(after);
        sep_mbx_putc('\n');
        e++;
    }
    if (!e) {
        sep_mbx_puts("CHK-DONE-RW1C PASS: STATUS.done set then W1C-cleared to 0\n");
    }
    return e;
}

// ---- CHK-ERR-ADDR: the engine's address validation ----
// Four cells: a transfer whose source or destination address does not meet the
// alignment its width requires, at both the 4-byte and the 2-byte width. Each
// address "Must be aligned to the transfer width" (secure_dma.rdl:74, :82, :91,
// :100), so the misaligned side's bit ("address is invalid", :338, :343) must
// rise, and no non-address bit may. The other side is aligned to the width but
// not to its partner, and "Source and destination address must have the same
// alignment" (:83, :92, :101) names no bit, so the other address bit is logged
// only. A clean transfer after the four proves the engine recovers. The
// inverted-range leg (limit below base) is NOT here: it must run before
// chk_range_regwen closes the one-way RANGE_REGWEN lock, so it lives in that
// function.
#define DMA_ADDR_ERR_BITS \
    (SECURE_DMA__ERROR_CODE__SRC_ADDR_ERROR_bm | SECURE_DMA__ERROR_CODE__DST_ADDR_ERROR_bm)
static int chk_err_addr(void) {
    int e = 0;
    struct {
        const char *name;
        uint32_t src, dst, width, want;
    } cells[] = {
        {"src misaligned for 4B", src_base + 1u, dst_base, SEP_DMA_WIDTH_4B,
         SECURE_DMA__ERROR_CODE__SRC_ADDR_ERROR_bm},
        {"dst misaligned for 4B", src_base, dst_base + 2u, SEP_DMA_WIDTH_4B,
         SECURE_DMA__ERROR_CODE__DST_ADDR_ERROR_bm},
        {"src misaligned for 2B", src_base + 1u, dst_base, SEP_DMA_WIDTH_2B,
         SECURE_DMA__ERROR_CODE__SRC_ADDR_ERROR_bm},
        {"dst misaligned for 2B", src_base, dst_base + 1u, SEP_DMA_WIDTH_2B,
         SECURE_DMA__ERROR_CODE__DST_ADDR_ERROR_bm},
    };
    const uint32_t ncells = (uint32_t)(sizeof(cells) / sizeof(cells[0]));
    const uint32_t nwords = copy_bytes / 4u;
    uint32_t w1c_st[sizeof(cells) / sizeof(cells[0])];

    for (uint32_t c = 0; c < ncells; c++) {
        uint32_t st = dma_run(cells[c].src, cells[c].dst, copy_bytes, copy_bytes, cells[c].width,
                              SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                              SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
        uint32_t err = rd_err();
        // An odd address is misaligned at 4B too, so only the readback shows that
        // a 2B cell ran at 2B.
        uint32_t width = rd(SEP_TOP_SECURE_DMA_TRANSFER_WIDTH_BASE_ADDR) &
                         SECURE_DMA__TRANSFER_WIDTH__TRANSACTION_WIDTH_bm;
        uint32_t other = DMA_ADDR_ERR_BITS & ~cells[c].want;
        sep_mbx_puts("INFO-ERR-ADDR-OTHER LOG cell=");
        sep_mbx_puthex(c);
        sep_mbx_puts(" want=");
        sep_mbx_puthex(cells[c].want);
        sep_mbx_puts(" err=");
        sep_mbx_puthex(err);
        sep_mbx_puts(" other_bit=");
        sep_mbx_putc((err & other) ? '1' : '0');
        sep_mbx_puts(" width=");
        sep_mbx_puthex(width);
        sep_mbx_putc('\n');
        if (width != cells[c].width) {
            sep_mbx_puts("FAIL: CHK-ERR-ADDR ");
            sep_mbx_puts(cells[c].name);
            sep_mbx_puts(" TRANSFER_WIDTH readback ");
            sep_mbx_puthex(width);
            sep_mbx_puts(" != written ");
            sep_mbx_puthex(cells[c].width);
            sep_mbx_putc('\n');
            e++;
        }
        if (!(st & SECURE_DMA__STATUS__ERROR_bm) || !(err & cells[c].want) ||
            (err & ~DMA_ADDR_ERR_BITS)) {
            sep_mbx_puts("FAIL: CHK-ERR-ADDR ");
            sep_mbx_puts(cells[c].name);
            sep_mbx_puts(" expected err bit ");
            sep_mbx_puthex(cells[c].want);
            sep_mbx_puts(" and no non-address bit, got ");
            sep_mbx_puthex(err);
            sep_mbx_puts(" status ");
            sep_mbx_puthex(st);
            sep_mbx_putc('\n');
            e++;
        }
        if (st & SECURE_DMA__STATUS__DONE_bm) {
            sep_mbx_puts("FAIL: CHK-ERR-ADDR ");
            sep_mbx_puts(cells[c].name);
            sep_mbx_puts(" set STATUS.done on a refused transfer\n");
            e++;
        }
        w1c_st[c] = error_w1c("CHK-ERR-ADDR", &e);
    }

    // Prove the engine still copies after the refusals. The range registers are
    // locked by now, so they are left alone; the inverted-range leg lives in
    // CHK-RANGE-REGWEN, which runs while they are still writable.
    uint32_t snap[MAX_COPY_WORDS];
    e += fill_src_words("CHK-ERR-ADDR", nwords, snap);
    e += clear_dst_words("CHK-ERR-ADDR", nwords + 1, 0xA5A5A5A5u);
    uint32_t st = dma_run(src_base, dst_base, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                          SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                          SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
    uint32_t err = rd_err();
    if (!(st & SECURE_DMA__STATUS__DONE_bm) || (st & SECURE_DMA__STATUS__ERROR_bm) || err != 0) {
        sep_mbx_puts("FAIL: CHK-ERR-ADDR recovery copy did not succeed\n");
        e++;
    } else {
        volatile uint32_t *d = (volatile uint32_t *)dst_base;
        for (uint32_t i = 0; i < nwords; i++) {
            if (d[i] != snap[i]) {
                sep_mbx_puts("FAIL: CHK-ERR-ADDR recovery copy mismatch at word ");
                sep_mbx_puthex(i);
                sep_mbx_putc('\n');
                e++;
                break;
            }
        }
    }
    if (!e) {
        sep_mbx_puts("CHK-ERR-ADDR PASS: 4 misaligned descriptors, covering the "
                     "source and destination alignment checks at both 4-byte and "
                     "2-byte width (TRANSFER_WIDTH read back per cell), each set "
                     "STATUS.error and the ERROR_CODE bit of the misaligned side with "
                     "no non-address bit, none set STATUS.done, STATUS after W1C");
        for (uint32_t c = 0; c < ncells; c++) {
            sep_mbx_putc(' ');
            sep_mbx_puthex(w1c_st[c]);
        }
        sep_mbx_puts(" (error=0), and the engine copied correctly afterwards\n");
    }
    return e;
}

// ---- CHK-ERR-OPCODE: invalid opcode -> opcode_error -> clear -> recovery ----
static int chk_err_opcode(void) {
    int e = 0;
    const uint32_t SENT = 0xC3C3C3C3u;
    const uint32_t nwords = copy_bytes / 4u;
    uint32_t snap[MAX_COPY_WORDS];
    e += fill_src_words("CHK-ERR-OPCODE", nwords, snap);
    uint32_t st = dma_run(src_base, dst_base, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                          SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                          SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_INVALID);
    uint32_t err = rd_err();
    uint32_t opcode = (rd(SEP_TOP_SECURE_DMA_CONTROL_BASE_ADDR) & SECURE_DMA__CONTROL__OPCODE_bm) >>
                      SECURE_DMA__CONTROL__OPCODE_bp;
    if (opcode != SEP_DMA_OPCODE_INVALID) {
        sep_mbx_puts("FAIL: CHK-ERR-OPCODE CONTROL.OPCODE readback ");
        sep_mbx_puthex(opcode);
        sep_mbx_puts(" != written ");
        sep_mbx_puthex(SEP_DMA_OPCODE_INVALID);
        sep_mbx_putc('\n');
        e++;
    }
    // Exclusive: only opcode_error may be set.
    if (!(st & SECURE_DMA__STATUS__ERROR_bm) || err != SECURE_DMA__ERROR_CODE__OPCODE_ERROR_bm) {
        sep_mbx_puts("FAIL: CHK-ERR-OPCODE invalid opcode did not set opcode_error "
                     "exclusively (status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(" err ");
        sep_mbx_puthex(err);
        sep_mbx_puts(")\n");
        e++;
    }
    if (st & SECURE_DMA__STATUS__DONE_bm) {
        sep_mbx_puts("FAIL: CHK-ERR-OPCODE STATUS.done set on an errored transfer\n");
        e++;
    }
    const uint32_t w1c_st = error_w1c("CHK-ERR-OPCODE", &e);

    // Recovery: a subsequent good COPY succeeds with no error.
    e += clear_dst_words("CHK-ERR-OPCODE", nwords + 1, SENT);
    st = dma_run(src_base, dst_base, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                 SECURE_DMA__SRC_CONFIG__INCREMENT_bm, SECURE_DMA__DST_CONFIG__INCREMENT_bm,
                 SEP_DMA_OPCODE_COPY);
    err = rd_err();
    if (!(st & SECURE_DMA__STATUS__DONE_bm) || (st & SECURE_DMA__STATUS__ERROR_bm) || err != 0) {
        sep_mbx_puts("FAIL: CHK-ERR-OPCODE recovery copy did not succeed (status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(" err ");
        sep_mbx_puthex(err);
        sep_mbx_puts(")\n");
        e++;
    } else {
        volatile uint32_t *d = (volatile uint32_t *)dst_base;
        for (uint32_t i = 0; i < nwords; i++) {
            if (d[i] != snap[i]) {
                sep_mbx_puts("FAIL: CHK-ERR-OPCODE recovery copy word ");
                sep_mbx_puthex(i);
                sep_mbx_puts(" got ");
                sep_mbx_puthex(d[i]);
                sep_mbx_puts(" exp ");
                sep_mbx_puthex(snap[i]);
                sep_mbx_putc('\n');
                e++;
            }
        }
    }
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);
    if (!e) {
        sep_mbx_puts("CHK-ERR-OPCODE PASS: CONTROL.OPCODE readback ");
        sep_mbx_puthex(opcode);
        sep_mbx_puts(" -> opcode_error EXCLUSIVE + STATUS.error, STATUS after W1C ");
        sep_mbx_puthex(w1c_st);
        sep_mbx_puts(" (error=0), recovery copy matches source\n");
    }
    return e;
}

// ---- CHK-HOSTINTG: DMA-issued command + inject -> exclusive host_path_err ----
static int chk_host_intg(void) {
    int e = 0;
    const uint32_t SENT = 0x5A5A5A5Au;
    const uint32_t nwords = copy_bytes / 4u;
    uint32_t snap[MAX_COPY_WORDS];
    const uint32_t host_bit = SEP_CPU_CTRL__DMA_BUS_ERR_STATUS__HOST_PATH_ERR_bm;
    const uint32_t status_addr = SEP_TOP_SEP_CPU_CTRL_DMA_BUS_ERR_STATUS_BASE_ADDR;
    const uint32_t clear_addr = SEP_TOP_SEP_CPU_CTRL_DMA_BUS_ERR_CLEAR_BASE_ADDR;

    uint32_t bus = rd(status_addr);
    if (bus != 0) {
        sep_mbx_puts("FAIL: CHK-HOSTINTG DMA_BUS_ERR_STATUS=");
        sep_mbx_puthex(bus);
        sep_mbx_puts(" at baseline, expected 0\n");
        return 1;
    }

    e += fill_src_words("CHK-HOSTINTG", nwords, snap);
    e += clear_dst_words("CHK-HOSTINTG", nwords + 1, SENT);

    // The testbench raises the inject on this marker; it must be high before GO.
    sep_mbx_puts("CHK-HOSTINTG-ARM\n");
    for (volatile uint32_t i = 0; i < HOSTINTG_ARM_SPIN; i++) {
    }

    // Control: with the inject pin high and no DMA command issued yet, the
    // latch is still clear, so the error below comes from the DMA command.
    bus = rd(status_addr);
    if (bus != 0) {
        sep_mbx_puts("FAIL: CHK-HOSTINTG DMA_BUS_ERR_STATUS=");
        sep_mbx_puthex(bus);
        sep_mbx_puts(" with the inject pin high before GO, expected 0\n");
        return 1;
    }

    // The engine must actually terminate: a DMA that issues one command and
    // then wedges still latches host_path_err, so the error alone does not
    // prove liveness.
    uint32_t st_intg = dma_run(src_base, dst_base, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                               SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                               SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
    if (!(st_intg & DONE_OR_ERR)) {
        sep_mbx_puts("FAIL: CHK-HOSTINTG DMA neither completed nor errored, STATUS=");
        sep_mbx_puthex(st_intg);
        sep_mbx_putc('\n');
        e++;
    }
    bus = rd(status_addr);
    if (bus != host_bit) {
        sep_mbx_puts("FAIL: CHK-HOSTINTG DMA_BUS_ERR_STATUS=");
        sep_mbx_puthex(bus);
        sep_mbx_puts(" after the injected command, expected exclusive host_path_err\n");
        e++;
    }

    sep_mbx_puts("CHK-HOSTINTG-RELEASE\n");
    for (volatile uint32_t i = 0; i < HOSTINTG_ARM_SPIN; i++) {
    }

    // The latch is sticky until DMA_BUS_ERR_CLEAR (hw/sys/sep/doc/dma.adoc:72-74):
    // with the pin low again, STATUS still holds host_path_err. The testbench
    // requires aggregator bit 41 high up to CHK-HOSTINTG-HELD, and the pin low on
    // a clock after its release at this read (CTRL-HOSTINTG-HELD-PIN).
    bus = rd(status_addr);
    if (bus != host_bit) {
        sep_mbx_puts("FAIL: CHK-HOSTINTG DMA_BUS_ERR_STATUS=");
        sep_mbx_puthex(bus);
        sep_mbx_puts(" after the pin release, expected exclusive host_path_err\n");
        e++;
    }
    sep_mbx_puts("CHK-HOSTINTG-HELD\n");

    // The clear register always reads 0, so reading it back proves nothing;
    // the status returning to 0 is the contract.
    wr(clear_addr, SEP_CPU_CTRL__DMA_BUS_ERR_CLEAR__CLR_bm);
    bus = rd(status_addr);
    if (bus != 0) {
        sep_mbx_puts("FAIL: CHK-HOSTINTG after CLEAR STATUS=");
        sep_mbx_puthex(bus);
        sep_mbx_puts(", expected 0\n");
        e++;
    }
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);

    e += clear_dst_words("CHK-HOSTINTG", nwords + 1, SENT);
    uint32_t st = dma_run(src_base, dst_base, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                          SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                          SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
    uint32_t err = rd_err();
    if (!(st & SECURE_DMA__STATUS__DONE_bm) || (st & SECURE_DMA__STATUS__ERROR_bm) || err != 0) {
        sep_mbx_puts("FAIL: CHK-HOSTINTG recovery copy did not succeed (status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(" err ");
        sep_mbx_puthex(err);
        sep_mbx_puts(")\n");
        e++;
    } else {
        volatile uint32_t *d = (volatile uint32_t *)dst_base;
        for (uint32_t i = 0; i < nwords; i++) {
            if (d[i] != snap[i]) {
                sep_mbx_puts("FAIL: CHK-HOSTINTG recovery copy word ");
                sep_mbx_puthex(i);
                sep_mbx_puts(" got ");
                sep_mbx_puthex(d[i]);
                sep_mbx_puts(" exp ");
                sep_mbx_puthex(snap[i]);
                sep_mbx_putc('\n');
                e++;
            }
        }
    }
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);
    if (!e) {
        sep_mbx_puts("CHK-HOSTINTG PASS: STATUS 0 with the pin high before GO; exclusive "
                     "host_path_err after injected command integrity, held after the pin "
                     "release; CLEAR; recovery copy matches source\n");
    }
    return e;
}

// ---- CHK-HOSTFABRIC: DMA dest past the CSR window -> exclusive host_path_err ----
static int chk_host_fabric(void) {
    int e = 0;
    const uint32_t SENT = 0x3C3C3C3Cu;
    const uint32_t nwords = copy_bytes / 4u;
    uint32_t snap[MAX_COPY_WORDS];
    const uint32_t host_bit = SEP_CPU_CTRL__DMA_BUS_ERR_STATUS__HOST_PATH_ERR_bm;
    const uint32_t status_addr = SEP_TOP_SEP_CPU_CTRL_DMA_BUS_ERR_STATUS_BASE_ADDR;
    const uint32_t clear_addr = SEP_TOP_SEP_CPU_CTRL_DMA_BUS_ERR_CLEAR_BASE_ADDR;
    // First word past the DMA CSR window. The locked range covers every address,
    // so the engine issues the command. The check grades a non-OKAY response
    // through host_path_err (hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl),
    // not a response code: the local crossbar has no path from the DMA to the DMA
    // CSR port, and no spec sentence states which refusal code such a request gets.
    // The host requires a non-OKAY B of this write (CHK-HOSTFABRIC-BRESP) and logs
    // its code (INFO-DMA-PAST-EXTENT-RESP).
    const uint32_t dead = SEP_TOP_SECURE_DMA_BASE_ADDR + SEP_TOP_SECURE_DMA_SIZE;

    uint32_t bus = rd(status_addr);
    if (bus != 0) {
        sep_mbx_puts("FAIL: CHK-HOSTFABRIC DMA_BUS_ERR_STATUS=");
        sep_mbx_puthex(bus);
        sep_mbx_puts(" at baseline, expected 0\n");
        return 1;
    }

    e += fill_src_words("CHK-HOSTFABRIC", nwords, snap);
    sep_mbx_puts("CHK-HOSTFABRIC-ARM\n");
    // As above: the transfer must terminate, or a wedged engine passes on a
    // latch the fabric raised from its first beat.
    uint32_t st_fab = dma_run(src_base, dead, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                              SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                              SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
    if (!(st_fab & DONE_OR_ERR)) {
        sep_mbx_puts("FAIL: CHK-HOSTFABRIC DMA neither completed nor errored, STATUS=");
        sep_mbx_puthex(st_fab);
        sep_mbx_putc('\n');
        e++;
    }
    bus = rd(status_addr);
    if (bus != host_bit) {
        sep_mbx_puts("FAIL: CHK-HOSTFABRIC DMA_BUS_ERR_STATUS=");
        sep_mbx_puthex(bus);
        sep_mbx_puts(" after dest ");
        sep_mbx_puthex(dead);
        sep_mbx_puts(", expected exclusive host_path_err\n");
        e++;
    }

    // The clear register always reads 0, so reading it back proves nothing;
    // the status returning to 0 is the contract.
    wr(clear_addr, SEP_CPU_CTRL__DMA_BUS_ERR_CLEAR__CLR_bm);
    bus = rd(status_addr);
    if (bus != 0) {
        sep_mbx_puts("FAIL: CHK-HOSTFABRIC after CLEAR STATUS=");
        sep_mbx_puthex(bus);
        sep_mbx_puts(", expected 0\n");
        e++;
    }
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);

    e += clear_dst_words("CHK-HOSTFABRIC", nwords + 1, SENT);
    uint32_t st = dma_run(src_base, dst_base, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                          SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                          SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
    uint32_t err = rd_err();
    if (!(st & SECURE_DMA__STATUS__DONE_bm) || (st & SECURE_DMA__STATUS__ERROR_bm) || err != 0) {
        sep_mbx_puts("FAIL: CHK-HOSTFABRIC recovery copy did not succeed (status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(" err ");
        sep_mbx_puthex(err);
        sep_mbx_puts(")\n");
        e++;
    } else {
        volatile uint32_t *d = (volatile uint32_t *)dst_base;
        for (uint32_t i = 0; i < nwords; i++) {
            if (d[i] != snap[i]) {
                sep_mbx_puts("FAIL: CHK-HOSTFABRIC recovery copy word ");
                sep_mbx_puthex(i);
                sep_mbx_puts(" got ");
                sep_mbx_puthex(d[i]);
                sep_mbx_puts(" exp ");
                sep_mbx_puthex(snap[i]);
                sep_mbx_putc('\n');
                e++;
            }
        }
    }
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);
    if (!e) {
        sep_mbx_puts("CHK-HOSTFABRIC PASS: exclusive host_path_err after a non-OKAY "
                     "response to a past-extent dest; CLEAR; recovery copy matches source\n");
    }
    return e;
}

// ---- CHK-ERR-ASID: an unencoded ASID -> asid_error -> clear -> recovery ----
// SEP_DMA_ASID_INVALID is outside the legal ASID encodings in drivers/sep_dma.h,
// so it must raise asid_error.
static int chk_err_asid(void) {
    int e = 0;
    const uint32_t SENT = 0xA5A5A5A5u;
    const uint32_t nwords = copy_bytes / 4u;
    const uint32_t ASID_BAD = SEP_DMA_ASID_INVALID;
    uint32_t snap[MAX_COPY_WORDS];
    e += fill_src_words("CHK-ERR-ASID", nwords, snap);

    struct {
        const char *name;
        uint32_t asid;
    } cells[] = {
        {"src asid unencoded", SEP_DMA_ASID_PAIR(ASID_BAD, SEP_DMA_ASID_OT)},
        {"dst asid unencoded", SEP_DMA_ASID_PAIR(SEP_DMA_ASID_OT, ASID_BAD)},
    };
    const uint32_t ncells = (uint32_t)(sizeof(cells) / sizeof(cells[0]));
    uint32_t w1c_st[sizeof(cells) / sizeof(cells[0])];
    uint32_t asid_rb[sizeof(cells) / sizeof(cells[0])];

    for (uint32_t c = 0; c < ncells; c++) {
        uint32_t st =
            dma_run_asid(src_base, dst_base, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                         SECURE_DMA__SRC_CONFIG__INCREMENT_bm, SECURE_DMA__DST_CONFIG__INCREMENT_bm,
                         SEP_DMA_OPCODE_COPY, cells[c].asid);
        uint32_t err = rd_err();
        // Both cells raise asid_error, so only the readback shows which side
        // held the unencoded ASID.
        asid_rb[c] = rd(SEP_TOP_SECURE_DMA_ADDR_SPACE_ID_BASE_ADDR) & DMA_ADDR_SPACE_ID_FIELDS;
        if (asid_rb[c] != cells[c].asid) {
            sep_mbx_puts("FAIL: CHK-ERR-ASID ");
            sep_mbx_puts(cells[c].name);
            sep_mbx_puts(" ADDR_SPACE_ID readback ");
            sep_mbx_puthex(asid_rb[c]);
            sep_mbx_puts(" != written ");
            sep_mbx_puthex(cells[c].asid);
            sep_mbx_putc('\n');
            e++;
        }
        // Exclusive, like the opcode and address cells: an ERROR_CODE that also
        // raises another bit is a different defect and must not read as a pass.
        if (!(st & SECURE_DMA__STATUS__ERROR_bm) || err != SECURE_DMA__ERROR_CODE__ASID_ERROR_bm) {
            sep_mbx_puts("FAIL: CHK-ERR-ASID ");
            sep_mbx_puts(cells[c].name);
            sep_mbx_puts(" did not set asid_error exclusively (status ");
            sep_mbx_puthex(st);
            sep_mbx_puts(" err ");
            sep_mbx_puthex(err);
            sep_mbx_puts(")\n");
            e++;
        }
        if (st & SECURE_DMA__STATUS__DONE_bm) {
            sep_mbx_puts("FAIL: CHK-ERR-ASID STATUS.done set on an errored transfer\n");
            e++;
        }
        w1c_st[c] = error_w1c("CHK-ERR-ASID", &e);
    }

    // Recovery: a good COPY at the legal ASID still succeeds.
    e += clear_dst_words("CHK-ERR-ASID", nwords + 1, SENT);
    uint32_t st = dma_run(src_base, dst_base, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                          SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                          SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
    uint32_t err = rd_err();
    if (!(st & SECURE_DMA__STATUS__DONE_bm) || (st & SECURE_DMA__STATUS__ERROR_bm) || err != 0) {
        sep_mbx_puts("FAIL: CHK-ERR-ASID recovery copy did not succeed (status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(" err ");
        sep_mbx_puthex(err);
        sep_mbx_puts(")\n");
        e++;
    } else {
        volatile uint32_t *d = (volatile uint32_t *)dst_base;
        for (uint32_t i = 0; i < nwords; i++) {
            if (d[i] != snap[i]) {
                sep_mbx_puts("FAIL: CHK-ERR-ASID recovery copy word ");
                sep_mbx_puthex(i);
                sep_mbx_putc('\n');
                e++;
            }
        }
    }
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);
    if (!e) {
        sep_mbx_puts("CHK-ERR-ASID PASS: unencoded src and dst ASID each raised "
                     "asid_error EXCLUSIVE + STATUS.error, ADDR_SPACE_ID readback src ");
        sep_mbx_puthex(asid_rb[0]);
        sep_mbx_puts(" dst ");
        sep_mbx_puthex(asid_rb[1]);
        sep_mbx_puts(" as written, STATUS after W1C src ");
        sep_mbx_puthex(w1c_st[0]);
        sep_mbx_puts(" dst ");
        sep_mbx_puthex(w1c_st[1]);
        sep_mbx_puts(" (error=0), recovery copy matches source\n");
    }
    return e;
}

// ---- CHK-ERR-SIZE: an unencoded transfer width -> size_error -> recovery ----
// SEP_DMA_WIDTH_INVALID is outside the legal width encodings in
// drivers/sep_dma.h, so it must raise size_error. Distinct from CHK-ERR-ADDR,
// where the width is legal and the address is not.
static int chk_err_size(void) {
    int e = 0;
    const uint32_t SENT = 0x5A5A5A5Au;
    const uint32_t nwords = copy_bytes / 4u;
    const uint32_t WIDTH_BAD = SEP_DMA_WIDTH_INVALID;
    uint32_t snap[MAX_COPY_WORDS];
    e += fill_src_words("CHK-ERR-SIZE", nwords, snap);

    uint32_t st = dma_run(src_base, dst_base, copy_bytes, copy_bytes, WIDTH_BAD,
                          SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                          SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
    uint32_t err = rd_err();
    if (!(st & SECURE_DMA__STATUS__ERROR_bm) || err != SECURE_DMA__ERROR_CODE__SIZE_ERROR_bm) {
        sep_mbx_puts("FAIL: CHK-ERR-SIZE width 0x3 did not set size_error exclusively (status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(" err ");
        sep_mbx_puthex(err);
        sep_mbx_puts(")\n");
        e++;
    }
    if (st & SECURE_DMA__STATUS__DONE_bm) {
        sep_mbx_puts("FAIL: CHK-ERR-SIZE STATUS.done set on an errored transfer\n");
        e++;
    }
    const uint32_t w1c_st = error_w1c("CHK-ERR-SIZE", &e);

    e += clear_dst_words("CHK-ERR-SIZE", nwords + 1, SENT);
    st = dma_run(src_base, dst_base, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                 SECURE_DMA__SRC_CONFIG__INCREMENT_bm, SECURE_DMA__DST_CONFIG__INCREMENT_bm,
                 SEP_DMA_OPCODE_COPY);
    err = rd_err();
    if (!(st & SECURE_DMA__STATUS__DONE_bm) || (st & SECURE_DMA__STATUS__ERROR_bm) || err != 0) {
        sep_mbx_puts("FAIL: CHK-ERR-SIZE recovery copy did not succeed (status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(")\n");
        e++;
    } else {
        volatile uint32_t *d = (volatile uint32_t *)dst_base;
        for (uint32_t i = 0; i < nwords; i++) {
            if (d[i] != snap[i]) {
                sep_mbx_puts("FAIL: CHK-ERR-SIZE recovery copy word ");
                sep_mbx_puthex(i);
                sep_mbx_putc('\n');
                e++;
            }
        }
    }
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);
    if (!e) {
        sep_mbx_puts("CHK-ERR-SIZE PASS: transfer width 0x3 -> size_error EXCLUSIVE + "
                     "STATUS.error, STATUS after W1C ");
        sep_mbx_puthex(w1c_st);
        sep_mbx_puts(" (error=0), recovery copy matches source\n");
    }
    return e;
}

// ---- CHK-ICCM: SRAM -> ICCM -> SRAM round trip through the DMA ----
// Every other copy in this test lands in SRAM. ICCM is a separate destination
// memory on a different port, so a DMA that can reach SRAM and not ICCM passes
// every check above.
//
// The CPU cannot stand in as the witness here: a store to ICCM from the core
// takes a store access fault on this configuration, so the check
// cannot pre-fill or read back ICCM directly. Instead the DMA carries the data
// out to ICCM and back to a second SRAM region, and the comparison is done
// there. Only the DMA touches ICCM, which is what the check is about.
//
// The return region is pre-filled with a sentinel by the CPU, so a round trip
// that moved nothing leaves the sentinel in place and fails the compare rather
// than matching by accident. The source words are overwritten between the two
// legs, so a return leg that reads the SRAM source instead of ICCM fails too.
#define ICCM_DMA_OFFSET 0x20000u
#define ICCM_DMA_DST (SEP_TOP_SEP_ICCM_BASE_ADDR + ICCM_DMA_OFFSET)
// Every SRAM offset in main() is range-checked; this one is a constant, so it
// is checked at build time instead. The copy must also fit above the offset.
_Static_assert(ICCM_DMA_OFFSET + (MAX_COPY_WORDS * 4u) <= SEP_TOP_SEP_ICCM_SIZE,
               "ICCM DMA destination runs past the end of the instruction memory");
static int chk_iccm_copy(void) {
    int e = 0;
    const uint32_t nwords = copy_bytes / 4u;
    const uint32_t SENT = 0x1CC11CC1u;
    uint32_t snap[MAX_COPY_WORDS];
    e += fill_src_words("CHK-ICCM", nwords, snap);

    // Return region, placed clear of dst_base so it cannot collide with the
    // untouched-neighbour word the later checkers inspect at dst_base. main()
    // guarantees dst_base + 0x100 is still inside SRAM.
    const uint32_t ret_base = dst_base + 0x80u;
    volatile uint32_t *ret = (volatile uint32_t *)ret_base;
    e += set_words("CHK-ICCM", ret_base, nwords, SENT);

    // Outbound: SRAM -> ICCM.
    uint32_t st = dma_run(src_base, ICCM_DMA_DST, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                          SECURE_DMA__SRC_CONFIG__INCREMENT_bm,
                          SECURE_DMA__DST_CONFIG__INCREMENT_bm, SEP_DMA_OPCODE_COPY);
    uint32_t err = rd_err();
    if (!(st & SECURE_DMA__STATUS__DONE_bm) || (st & SECURE_DMA__STATUS__ERROR_bm) || err != 0) {
        sep_mbx_puts("FAIL: CHK-ICCM SRAM->ICCM leg did not complete cleanly (status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(" err ");
        sep_mbx_puthex(err);
        sep_mbx_puts(")\n");
        e++;
        wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);
        return e;
    }
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);

    e += set_words("CHK-ICCM", src_base, nwords, SENT);

    // Return: ICCM -> SRAM.
    st = dma_run(ICCM_DMA_DST, ret_base, copy_bytes, copy_bytes, SEP_DMA_WIDTH_4B,
                 SECURE_DMA__SRC_CONFIG__INCREMENT_bm, SECURE_DMA__DST_CONFIG__INCREMENT_bm,
                 SEP_DMA_OPCODE_COPY);
    err = rd_err();
    if (!(st & SECURE_DMA__STATUS__DONE_bm) || (st & SECURE_DMA__STATUS__ERROR_bm) || err != 0) {
        sep_mbx_puts("FAIL: CHK-ICCM ICCM->SRAM leg did not complete cleanly (status ");
        sep_mbx_puthex(st);
        sep_mbx_puts(" err ");
        sep_mbx_puthex(err);
        sep_mbx_puts(")\n");
        e++;
    } else {
        __asm__ volatile("fence" ::: "memory");
        uint32_t moved = 0;
        for (uint32_t i = 0; i < nwords; i++) {
            uint32_t got = ret[i];
            if (got != snap[i]) {
                sep_mbx_puts("FAIL: CHK-ICCM round-trip word ");
                sep_mbx_puthex(i);
                sep_mbx_puts(" got ");
                sep_mbx_puthex(got);
                sep_mbx_puts(" exp ");
                sep_mbx_puthex(snap[i]);
                sep_mbx_putc('\n');
                e++;
            }
            if (got != SENT) moved++;
        }
        // A source image that happened to equal the sentinel everywhere would
        // make the compare above pass with nothing written, so report how many
        // words actually changed and fail if none did.
        if (moved == 0) {
            sep_mbx_puts("FAIL: CHK-ICCM no word changed from the sentinel -- nothing "
                         "came back from ICCM\n");
            e++;
        }
    }
    wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, STATUS_RW1C);
    if (!e) {
        sep_mbx_puts("CHK-ICCM PASS: SRAM->ICCM->SRAM round trip through the DMA "
                     "returned every word equal to the source over the sentinel\n");
    }
    return e;
}

int main(void) {
    int errors = 0;

    sep_outbound_filter_init(); // open the console window
    sep_mbx_puts("SEP DMA basic test\n");

    if (g_dma_params[0] != DMA_PARAM_MAGIC) {
        sep_mbx_puts("FAIL: bad DMA param magic\n");
        return 1;
    }
    src_base = SRAM_BASE + g_dma_params[1];
    dst_base = SRAM_BASE + g_dma_params[2];
    copy_bytes = g_dma_params[3];
    fill_seed = g_dma_params[4];
    if (copy_bytes < 16u || copy_bytes > (MAX_COPY_WORDS * 4u) || (copy_bytes & 0xFu) ||
        (g_dma_params[1] & 0xFu) || (g_dma_params[2] & 0xFu) ||
        (g_dma_params[1] + 0x100u) > SRAM_SIZE || (g_dma_params[2] + 0x100u) > SRAM_SIZE) {
        sep_mbx_puts("FAIL: bad DMA param range\n");
        return 1;
    }
    sep_mbx_puts("SCENARIO src=");
    sep_mbx_puthex(src_base);
    sep_mbx_puts(" dst=");
    sep_mbx_puthex(dst_base);
    sep_mbx_puts(" nbytes=");
    sep_mbx_puthex(copy_bytes);
    sep_mbx_puts(" fill=");
    sep_mbx_puthex(fill_seed);
    sep_mbx_putc('\n');

    errors += chk_reset();        // must run before any DMA write
    errors += chk_range_regwen(); // proves gating, then locks a full valid range
                                  // that all later transfers rely on
    errors += chk_cfg_regwen();
    errors += chk_copy_mode();
    errors += chk_width();
    errors += chk_done_rw1c();
    errors += chk_err_opcode();
    errors += chk_err_addr();
    errors += chk_err_asid();
    errors += chk_err_size();
    errors += chk_iccm_copy();
    errors += chk_host_intg();
    errors += chk_host_fabric();

    if (errors == 0) {
        sep_mbx_puts("CTRL-DMA-PREWRITE PASS: ");
        sep_mbx_puthex(prewrites.words);
        sep_mbx_puts(" SRAM words of ");
        sep_mbx_puthex(prewrites.fills);
        sep_mbx_puts(" fills each read back as written\n");
        sep_mbx_puts("PASS: DMA basic -- reset/cfg-regwen/range-regwen/copy-mode/"
                     "width/done-rw1c/err-opcode/err-addr/err-asid/err-size/iccm/"
                     "host-intg/host-fabric all OK\n");
    }
    return errors;
}
