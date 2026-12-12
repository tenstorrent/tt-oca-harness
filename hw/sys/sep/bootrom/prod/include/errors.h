/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Status reporting interface. status_values.h is maintained by hand;
// hw/sys/sep/doc/gen_status_table.py generates the documentation table from it.

#ifndef __ERRORS_H_DEFINED__
#define __ERRORS_H_DEFINED__

#define STATUS_ID_BL0 1
#define STATUS_ID_BL1 2

#ifdef SEP_BL0
#define SEP_STATUS_ID STATUS_ID_BL0
#else
#define SEP_STATUS_ID STATUS_ID_BL1
#endif

/*
 * Type values must conform to OCCP specification
 * 0x0-0x7F are defined by OCCP
 * 0x80-0xFF are implementation specific
 */
#define STATUS_TYPE_INFO 0x01
#define STATUS_TYPE_WARN 0x08
#define STATUS_TYPE_ERROR 0x0f
#define STATUS_TYPE_DEBUG 0x80
#define STATUS_TYPE_INFO_EXT 0x81

// The type is shifted as an unsigned value in C, where 0x80 << 24 would overflow an int.
// The assembler has no casts and evaluates the shift without overflow.
#ifdef __ASSEMBLER__
#define STATUS_ENCODE(type, value) \
    ((((type)&0xFF) << 24) | ((SEP_STATUS_ID & 0xFF) << 16) | ((value)&0xFFFF))
#else
#define STATUS_ENCODE(type, value) \
    (((uint32_t)((type)&0xFF) << 24) | ((SEP_STATUS_ID & 0xFF) << 16) | ((value)&0xFFFF))
#endif

#include "status_values.h"

// ROM_ERR_STACK_TOP_MISMATCH for vector.S: the assembler reads neither the enum
// below nor a C integer suffix.
#define ROM_ERR_STACK_TOP_MISMATCH_ASM 0xF00A

// Reset-entry halt codes, shared with vector.S.
#include "rom_reset_checks.h"

#ifdef __ASSEMBLER__
// Assembly cannot call report_status(): vector.S stores STATUS_ENCODE words to
// cold_scratch[1] itself.
#else

#include <stdint.h>

#include "rom_mmio.h"
#include "sep.h"
#include "rom_virt_console.h"
#include "status_ring.h"

#define STATUS_OUT(code) \
    mmio_write32(SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR(1), (code))

// ── Terminal error codes: rom_err_fail() ──
//
// The ROM core's terminal codes. They keep the upper half zero, which is
// what lets rom_err_fail() also post them to cold_scratch[1]. A subsystem's own
// codes carry its tag in the upper half instead: 0x0002xxxx for the DMA driver
// (SEP_DMA_ERR_*, sep_dma.c) and 0x0003xxxx for the manifest module
// (OCA_BOOT_ERR_*, oca_boot.h). The nibble at [15:12] names the
// area: A platform checks, B C runtime, C SMC coordination, D DFT gate, E SPI
// bring-up, F boot core.
enum {
    ROM_ERR_SMC_SANITY_FAILED = 0x0000A001u,
    ROM_ERR_LIFECYCLE_INVALID = 0x0000A002u,
    // Raised by vector.S: A003, A004, A006, A1ii and A2ii before the C runtime exists, A007
    // whenever an NMI arrives while SEP_NMI_VEC points at rom_nmi_halt. rom_dma_init()
    // raises A005. The two *_BASE codes carry an inbound rule index in their low byte.
    ROM_ERR_DMA_ABORT_TIMEOUT = ROM_ERR_DMA_ABORT_TIMEOUT_CODE,
    ROM_ERR_DMA_REABORT_TIMEOUT = ROM_ERR_DMA_REABORT_TIMEOUT_CODE,
    ROM_ERR_DMA_RANGE_UNVERIFIED = ROM_ERR_DMA_RANGE_UNVERIFIED_CODE,
    ROM_ERR_NMI_VECTOR_UNVERIFIED = ROM_ERR_NMI_VECTOR_UNVERIFIED_CODE,
    ROM_ERR_UNEXPECTED_NMI = ROM_ERR_UNEXPECTED_NMI_CODE,
    ROM_ERR_INBOUND_RULE_LOCKED = ROM_ERR_INBOUND_RULE_LOCKED_BASE,
    ROM_ERR_INBOUND_RULE_STUCK = ROM_ERR_INBOUND_RULE_STUCK_BASE,
    ROM_ERR_RUNTIME_INIT_FAILED = 0x0000B001u,
    ROM_ERR_SMC_COORD_NOT_READY = 0x0000C001u,
    // Reserved in the error-code space only; the MEM_REPAIR gate is in
    // vector.S and reports STATUS_ENCODE(ERROR, SEP_MSG_MBIST_FAIL) directly,
    // since rom_err_fail() needs a C stack that does not exist that early.
    ROM_ERR_DFT_GATE_BLOCKED = 0x0000D001u,
    ROM_ERR_SPI_INIT_FAILED = 0x0000E001u,
    ROM_ERR_STACK_OVERFLOW = 0x0000F001u,
    ROM_ERR_CRYPTO_SELFTEST_FAILED = 0x0000F002u,
    ROM_ERR_FUSE_SECRETS_NOT_LOCKED = 0x0000F003u,
    ROM_ERR_HANDOFF_SELFCHECK_FAILED = 0x0000F004u,
    ROM_ERR_ROM_HASH_MISMATCH = 0x0000F005u,
    ROM_ERR_MEASUREMENT_FAILED = 0x0000F006u,
    ROM_ERR_BL0_STATE_OVERLAPS_STACK = 0x0000F007u,
    ROM_ERR_SBOOT_DIS_RSVD_SET = 0x0000F008u,
    ROM_ERR_ENTROPY_INIT_FAILED = 0x0000F009u,
    ROM_ERR_STACK_TOP_MISMATCH = 0x0000F00Au,
    ROM_ERR_CRYPTO_HW_FAULT_OTBN = 0x0000F00Bu,
    ROM_ERR_CRYPTO_HW_FAULT_ABR = 0x0000F00Cu,
    ROM_ERR_CRYPTO_HW_FAULT_HMAC = 0x0000F00Du,
    ROM_ERR_CRYPTO_HW_FAULT_AES = 0x0000F00Eu,
    ROM_ERR_CRYPTO_HW_FAULT_KDF = 0x0000F00Fu,
    ROM_ERR_SIGNATURE_POSTURE = 0x0000F010u,
    ROM_ERR_VERDICT_INCOHERENT = 0x0000F011u,
    ROM_ERR_DMA_ABORT_STUCK = 0x0000F012u,
};
_Static_assert(ROM_ERR_STACK_TOP_MISMATCH == ROM_ERR_STACK_TOP_MISMATCH_ASM,
               "vector.S raises a stack-top code that differs from errors.h");

// Records error_code and halts; defined in rom_main.c.
__attribute__((noreturn)) void rom_err_fail_ext(uint32_t error_code);

// Engine ids, reported in the INFO_EXT word after ERROR CRYPTO_HW_FAULT. They
// follow the order of ROM_ERR_CRYPTO_HW_FAULT_OTBN..KDF.
enum rom_crypto_engine {
    ROM_ENGINE_OTBN = 1,
    ROM_ENGINE_ABR = 2,
    ROM_ENGINE_HMAC = 3,
    ROM_ENGINE_AES = 4,
    ROM_ENGINE_KDF = 5,
};

// Masks interrupts, zeroes SEP SRAM, which can hold a decrypted payload, then locks
// the fuse secrets. Defined in rom_main.c.
void rom_scrub_and_lock(void);

// Halts for device faults, which no other manifest slot can get past. Each
// masks interrupts, reports, zeroes SEP SRAM, locks the fuse secrets and stops
// through rom_err_fail_ext(). Raw values are reported in one 16-bit INFO_EXT
// word. Defined in rom_main.c, where they do not return; they are declared here
// without noreturn so the compiler keeps each caller's fail-closed return.
//
// ERROR CRYPTO_HW_FAULT, INFO_EXT engine, INFO_EXT raw driver error or ABR diag
// stage; fatal ROM_ERR_CRYPTO_HW_FAULT_<engine>.
void rom_crypto_fault_halt(enum rom_crypto_engine engine, uint32_t raw);
// ERROR SIGNATURE_POSTURE_INVALID, INFO_EXT raw; fatal ROM_ERR_SIGNATURE_POSTURE.
void rom_posture_halt(uint32_t raw);
// ERROR CRYPTO_HW_FAULT, INFO_EXT raw; fatal ROM_ERR_VERDICT_INCOHERENT.
void rom_verdict_incoherent_halt(uint32_t raw);
// ERROR DMA_ERROR, INFO_EXT secure DMA STATUS; fatal ROM_ERR_DMA_ABORT_STUCK.
void rom_dma_stuck_halt(uint32_t status);

// ── Final verdict channel: cold_scratch[0] ──
// Only the terminal outcome goes here, so one read gives one answer. It is
// SEP-internal and writable from the first instruction, unlike the mailbox at
// 0x80000000 behind the outbound AXI filter. The error code is on cold_scratch[1].
#define TEST_PASS_CODE 0xACAFACA1u
#define TEST_FAIL_CODE 0xDEADBEEFu

#define VERDICT_OUT(code) \
    mmio_write32(SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR(0), (code))

// The ROM only ever reports FAIL. A successful boot ends in BL1, which reports
// PASS itself.
static inline void rom_test_fail(void) {
    VERDICT_OUT(TEST_FAIL_CODE);
}

#define LOG(msg, val) simputshex32(msg " ", (uint32_t)(val))

/**
 * Function to report status
 * @param type what kind of status (info | warning | error | debug)
 * @param value which error is this
 */
static inline void report_status(uint8_t type, uint16_t value) {
    uint32_t status;

    status = STATUS_ENCODE(type, value);

    STATUS_OUT(status);

    if (type == STATUS_TYPE_DEBUG) return;

    status_ring_buffer_insert(status);
}

#endif // __ASSEMBLER__

#endif // __ERRORS_H_DEFINED__
