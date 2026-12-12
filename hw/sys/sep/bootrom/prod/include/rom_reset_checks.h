/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/* Constants shared by the reset vector and C: the reset-entry halt codes, the
 * abort poll budget, and the register bits vector.S tests. Plain integer
 * #defines, without a u suffix, so the assembler reads them too. The generated
 * register headers are C-only; sep_dma.c and rom_main.c check the bit
 * positions here against them. */

#ifndef ROM_RESET_CHECKS_H
#define ROM_RESET_CHECKS_H

/* Halt codes, in the A (platform checks) area of errors.h. The two *_BASE codes
 * carry an inbound rule index in their low byte. */
#define ROM_ERR_DMA_ABORT_TIMEOUT_CODE (0xA003)
#define ROM_ERR_DMA_REABORT_TIMEOUT_CODE (0xA004)
#define ROM_ERR_DMA_RANGE_UNVERIFIED_CODE (0xA005)
#define ROM_ERR_NMI_VECTOR_UNVERIFIED_CODE (0xA006)
#define ROM_ERR_UNEXPECTED_NMI_CODE (0xA007)
#define ROM_ERR_INBOUND_RULE_LOCKED_BASE (0xA100)
#define ROM_ERR_INBOUND_RULE_STUCK_BASE (0xA200)
/* No rule recorded; also the index of the count-check failure. */
#define ROM_ERR_INBOUND_RULE_INDEX_NONE (0xFF)

/* STATUS reads before an abort counts as not drained, in vector.S and in the
 * C driver's timeout drain. An abort completes once the engine's outstanding
 * host requests have their responses, a few bus round trips. */
#define DMA_ABORT_POLLS (10000)

#define INBOUND_RULE_COUNT (16)

/* secure_dma CONTROL and STATUS bits. */
#define DMA_CONTROL_ABORT_BIT (27)
#define DMA_CONTROL_GO_BIT (31)
#define DMA_STATUS_BUSY_BIT (0)
#define DMA_STATUS_ABORTED_BIT (2)

/* FILTER_CONFIG: ENTRY_ENABLED in the low word, LOCKED (bit 63) in the high word. */
#define FILTER_CONFIG_ENTRY_ENABLED_BIT (4)
#define FILTER_CONFIG_LOCKED_HI_BIT (31)

/* SEP_NMI_VEC_LOCK.LOCK. */
#define SEP_NMI_VEC_LOCK_BIT (0)

#endif /* ROM_RESET_CHECKS_H */
