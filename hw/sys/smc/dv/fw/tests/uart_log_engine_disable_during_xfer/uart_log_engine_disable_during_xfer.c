/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/**
 * @brief UART Log Engine Disable During Transfer
 *
 * Verifies that disabling the log engine in the middle of a transfer halts it
 * and leaves the engine usable. The engine writes into the UART in internal
 * loopback, so the firmware counts the bytes it moved. Each abort must move at
 * least one byte and fewer than the entry holds, all from the slot, and none
 * once the UART is idle; a following 16-byte entry must then deliver exactly
 * its bytes in order without an error. Four entries pending together, on slots
 * 0, 2, 5 and 11 of a region whose every byte is different, must deliver 64
 * bytes as four runs of 16, each run the bytes of one of those slots in
 * increasing address order and each slot served once, and an entry on wrapper
 * 1 its 16 bytes in order. The first abort lands one register
 * access after the trigger and must not raise an error; the second lands after
 * a short spin, and its error status is only logged. The entry length read
 * while the engine is disabled is not specified, so it is only logged.
 */

#include <stdint.h>

#include "smc_io.h"
#include "smc_test.h"
#include "uart_16550_main_wo.h"

#define WRAP0_CTRL_REG \
    SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_LOG_ENGINE_CTRL_CTRL_BASE_ADDR(0)
#define WRAP0_UART_BASE SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_BASE_ADDR(0)
#define WRAP0_LE_BASE SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_CTRL_BASE_ADDR(0)

#define LE_CTRL_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_CTRL_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_BASE_ADDR(0))
#define LE_REGION_SIZE_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_LOG_REGION_SIZE_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_BASE_ADDR(0))
#define LE_REGION_ADDR_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_LOG_REGION_ADDR_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_BASE_ADDR(0))
#define LE_REGION_ADDR_HI_OFF \
    (LE_REGION_ADDR_OFF + LOG_ENGINE__LOG_REGION_ADDR__LOG_REGION_ADDR_HI_bp / 8u)
#define LE_WRITE_ADDR_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_LOG_WRITE_ADDR_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_BASE_ADDR(0))
#define LE_INTR_ENABLE_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_INTR_ENABLE_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_BASE_ADDR(0))
#define LE_INTR_STATUS_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_INTR_STATUS_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_BASE_ADDR(0))
#define LE_LOG_CTRL0_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_LOG_CTRL_BASE_ADDR(0, 0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_BASE_ADDR(0))

#define UART_RBR_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_RBR_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_BASE_ADDR(0))
#define UART_MCR_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_MCR_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_BASE_ADDR(0))
#define UART_IER_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_IER_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_BASE_ADDR(0))
#define UART_IIR_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_IIR_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_BASE_ADDR(0))
#define UART_LCR_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_LCR_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_BASE_ADDR(0))
#define UART_LSR_OFF \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_LSR_BASE_ADDR(0) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_BASE_ADDR(0))
#define UART_LSR_DR UART_16550_MAIN__LSR__DR_bm
#define UART_LSR_TEMT UART_16550_MAIN__LSR__TEMT_bm

#define LE_INTR_ERRORS \
    (LOG_ENGINE__INTR_STATUS__LOG_FETCH_ERR_bm | LOG_ENGINE__INTR_STATUS__LOG_WRITE_ERR_bm)
#define LE_INTR_ENABLE_ERRORS \
    (LOG_ENGINE__INTR_ENABLE__LOG_FETCH_ERR_bm | LOG_ENGINE__INTR_ENABLE__LOG_WRITE_ERR_bm)

#define LOG_BUFFER_BASE (SMC_TOP_SPM_MEMORY_BASE_ADDR + 0x40000u)
#define LOG_REGION_SIZE 0x100u // 16-byte slots
// The abort scenarios use a 32-byte slot: as deep as the UART TX FIFO, so the
// writer cannot finish before the disable one register access later lands.
#define ABORT_REGION_SIZE 0x200u // 32-byte slots
#define ABORT_ENTRY_BYTES 32u
#define RETRIGGER_ENTRY_BYTES 16u

// Bench bound, not a documented value: consecutive RBR-empty polls with TEMT
// set after which the loopback is taken as idle. One byte at the fastest
// divisor is 160 clocks; a poll is a handful of register reads, so this covers
// many byte times. No document bounds the time from a trigger to the first
// byte of an entry or from one entry to the next; a gap longer than this bound
// ends a drain early, and a count check then fails on a correct DUT. The
// failure lines of the count checks name this premise.
#define UART_IDLE_POLLS 2000u

// Drain RBR as bytes arrive until the UART has been idle (TEMT set, DR clear)
// for UART_IDLE_POLLS polls. Reading as they land keeps the count independent
// of the RX FIFO depth. Returns the byte count; *pattern_ok clears on the first
// byte that differs from expect(index).
static uint32_t drain_uart_rx_at(uint32_t uart_base, uint8_t (*expect)(uint32_t), int *pattern_ok) {
    uint32_t count = 0u;
    uint32_t idle = 0u;
    *pattern_ok = 1;
    while (idle < UART_IDLE_POLLS) {
        uint32_t lsr = read_reg(uart_base + UART_LSR_OFF);
        if ((lsr & UART_LSR_DR) != 0u) {
            uint8_t got = (uint8_t)(read_reg(uart_base + UART_RBR_OFF) & 0xFFu);
            if (got != expect(count)) *pattern_ok = 0;
            count++;
            idle = 0u;
        } else if ((lsr & UART_LSR_TEMT) != 0u) {
            idle++;
        }
    }
    return count;
}

static uint32_t drain_uart_rx(uint8_t (*expect)(uint32_t), int *pattern_ok) {
    return drain_uart_rx_at(WRAP0_UART_BASE, expect, pattern_ok);
}

// Scenario B: four 16-byte entries pending together. The log-engine documents
// give the delivery order inside and between messages: "The engine selects
// pending slots in round-robin order and completes one message before moving
// to the next" (index.adoc, Overview); "Scheduling is per message, not per
// byte" and "The write FSM sends bytes in increasing address order"
// (architecture.adoc, Arbitration and Data Transfer); "slot i starts at
// LOG_REGION_ADDR + (LOG_REGION_SIZE / 16) * i" (architecture.adoc, Memory
// Slots and Lengths). The region byte at offset i holds (0xC0 + i) mod 256, a
// different value at each of the 256 offsets, and the pending slots are 0, 2,
// 5 and 11. So the 64 bytes are four runs of 16: byte k of a run is
// (0xC0 + 16 * slot + k) mod 256 for one pending slot, and no slot is served
// twice. A run read from another slot (slot n + 4 for n, or an address taken
// from a running pointer, which would serve offsets 0, 16, 32 and 48) holds
// the bytes of a slot that is not pending and fails. The documents name
// neither the slot the round-robin starts from nor its direction, so the order
// of the four slots is not compared; it is returned for the log, first slot
// served in the low nibble.
#define MULTI_ENTRY_SLOTS 4u
#define MULTI_ENTRY_SLOT_BYTES 16u
#define MULTI_ENTRY_PENDING ((1u << 0) | (1u << 2) | (1u << 5) | (1u << 11))
#define MULTI_ENTRY_BYTES (MULTI_ENTRY_SLOTS * MULTI_ENTRY_SLOT_BYTES)
#define RUN_OK 0u
#define RUN_ERR_ORDER 1u  // a byte is not byte k of one pending slot at index k of its run
#define RUN_ERR_REPEAT 2u // a run is the run of a slot already served
#define RUN_NO_SLOT 0xFFu

struct run_result {
    uint32_t count;      // bytes received
    uint32_t err;        // first fault, RUN_OK when none
    uint32_t err_index;  // index of the first faulty byte
    uint32_t err_got;    // its value
    uint32_t slot_order; // slots in the order served, 4 bits each
};

static void drain_uart_rx_runs(struct run_result *res) {
    uint32_t idle = 0u;
    uint32_t served = 0u;
    uint32_t slot = RUN_NO_SLOT;
    res->count = 0u;
    res->err = RUN_OK;
    res->err_index = 0u;
    res->err_got = 0u;
    res->slot_order = 0u;
    while (idle < UART_IDLE_POLLS) {
        uint32_t lsr = read_reg(WRAP0_UART_BASE + UART_LSR_OFF);
        if ((lsr & UART_LSR_DR) != 0u) {
            uint32_t got = read_reg(WRAP0_UART_BASE + UART_RBR_OFF) & 0xFFu;
            uint32_t k = res->count % MULTI_ENTRY_SLOT_BYTES;
            uint32_t fault = RUN_OK;
            // Bytes past the 64th are left to the count check.
            if (res->count < MULTI_ENTRY_BYTES) {
                if (k == 0u) {
                    // Every region byte is different, so the first byte of a
                    // run names the one slot it can come from
                    slot = ((got - 0xC0u) & 0xFFu) / MULTI_ENTRY_SLOT_BYTES;
                    if (((MULTI_ENTRY_PENDING >> slot) & 1u) == 0u) slot = RUN_NO_SLOT;
                }
                if (slot == RUN_NO_SLOT ||
                    got != ((0xC0u + MULTI_ENTRY_SLOT_BYTES * slot + k) & 0xFFu)) {
                    fault = RUN_ERR_ORDER;
                    slot = RUN_NO_SLOT;
                } else if (k == 0u) {
                    if (((served >> slot) & 1u) != 0u) fault = RUN_ERR_REPEAT;
                    served |= 1u << slot;
                    res->slot_order |= slot << (4u * (res->count / MULTI_ENTRY_SLOT_BYTES));
                }
            }
            if (fault != RUN_OK && res->err == RUN_OK) {
                res->err = fault;
                res->err_index = res->count;
                res->err_got = got;
            }
            res->count++;
            idle = 0u;
        } else if ((lsr & UART_LSR_TEMT) != 0u) {
            idle++;
        }
    }
}

static uint8_t abort_pattern_a(uint32_t index) {
    return (uint8_t)(0xA0u + index);
}
static uint8_t abort_pattern_c(uint32_t index) {
    return (uint8_t)(0xC0u + index);
}

// Abort check shared by scenarios A and C: the entry had started (at least one
// byte reached the UART) and moved fewer bytes than it holds, the bytes it did
// move are the slot's, and nothing follows once the UART is idle. A disable
// that landed before the first byte would prove nothing about halting, so
// zero fails too.
static void check_aborted_transfer(const char *tag, uint8_t (*expect)(uint32_t)) {
    int pattern_ok = 0;
    uint32_t moved = drain_uart_rx(expect, &pattern_ok);
    info_msg_hex32_s(0, "bytes moved before the disable took effect=", moved);
    if (moved == 0u) {
        info_msg_s(0, tag);
        info_msg_s(0,
                   "FAIL: no byte reached the UART before the disable, so no transfer was halted");
        test_fail(0);
    }
    if (moved >= ABORT_ENTRY_BYTES) {
        info_msg_s(0, tag);
        info_msg_s(0, "FAIL: the whole entry arrived, so nothing halted");
        test_fail(0);
    }
    if (!pattern_ok) {
        info_msg_s(0, tag);
        info_msg_s(0, "FAIL: a moved byte was not the slot's");
        test_fail(0);
    }
    int late_ok = 0;
    if (drain_uart_rx(expect, &late_ok) != 0u) {
        info_msg_s(0, tag);
        info_msg_s(0, "FAIL: bytes kept arriving after the UART had gone idle");
        test_fail(0);
    }
}

// Recovery shared by scenarios A and C: with EN still 0 put the slot geometry
// back, re-enable, trigger a 16-byte entry and require exactly those 16 bytes.
static void check_retrigger_delivers(const char *tag, uint8_t (*expect)(uint32_t)) {
    write_reg(WRAP0_LE_BASE + LE_REGION_SIZE_OFF, LOG_REGION_SIZE);
    write_reg(WRAP0_LE_BASE + LE_INTR_STATUS_OFF, LE_INTR_ERRORS); // clear stale error status
    write_reg(WRAP0_LE_BASE + LE_CTRL_OFF, LOG_ENGINE__CTRL__EN_bm);
    write_reg(WRAP0_LE_BASE + LE_LOG_CTRL0_OFF, RETRIGGER_ENTRY_BYTES);
    {
        /* Poll bound: a 16-byte entry takes ~2600 peripheral clocks at the
         * fastest divisor, about 650 register reads at the 1.25 ns core clock;
         * the bound must expire before the harness timeout. */
        uint32_t timeout = 4000u;
        while (timeout > 0u && (read_reg(WRAP0_LE_BASE + LE_LOG_CTRL0_OFF) &
                                LOG_ENGINE__LOG_CTRL__LOG_LEN_bm) != 0u) {
            timeout--;
        }
        if (timeout == 0u) {
            info_msg_s(0, tag);
            info_msg_s(0, "FAIL: re-trigger: LOG_CTRL[0] did not hwclr");
            test_fail(0);
        }
    }
    int pattern_ok = 0;
    uint32_t moved = drain_uart_rx(expect, &pattern_ok);
    if (moved != RETRIGGER_ENTRY_BYTES || !pattern_ok) {
        info_msg_s(0, tag);
        info_msg_hex32_s(0, "FAIL: re-trigger delivered a wrong byte set, count=", moved);
        test_fail(0);
    }
    {
        uint32_t st = read_reg(WRAP0_LE_BASE + LE_INTR_STATUS_OFF) & LE_INTR_ERRORS;
        if (st != 0u) {
            info_msg_s(0, tag);
            info_msg_hex32_s(0, "FAIL: INTR_STATUS set after clean re-run=", st);
            test_fail(0);
        }
    }
}

int main(void) {
    info_msg_s(0, "smc_uart_log_engine_disable_during_xfer_test start");

    // Entry 0's slot starts at the region base
    volatile uint8_t *buf = (volatile uint8_t *)(uintptr_t)LOG_BUFFER_BASE;
    for (uint32_t i = 0; i < ABORT_ENTRY_BYTES; i++) {
        buf[i] = abort_pattern_a(i);
    }

    write_reg(WRAP0_LE_BASE + LE_CTRL_OFF, 0u);
    write_reg(WRAP0_CTRL_REG, UART_LOG_ENGINE_CTRL__CTRL__UART_EN_bm);

    /* UART at the fastest rate with 8-bit words, FIFOs and internal loopback,
     * so every byte the engine writes comes back on the receive side. The
     * engine writes to UART offset 0, which is the transmit register only
     * while divisor latch access is off, so the UART is set up first. */
    write_reg(WRAP0_UART_BASE + UART_LCR_OFF, UART_16550_MAIN__LCR__DLAB_bm);
    write_reg(WRAP0_UART_BASE + UART_RBR_OFF, 0x01u);
    write_reg(WRAP0_UART_BASE + UART_IER_OFF, 0x00u);
    write_reg(WRAP0_UART_BASE + UART_LCR_OFF, UART_16550_MAIN__LCR__WLS_bm);
    write_reg(WRAP0_UART_BASE + UART_IIR_OFF, UART_16550_MAIN_WO__FCR__FIFO_ENABLE_bm);
    write_reg(WRAP0_UART_BASE + UART_MCR_OFF, UART_16550_MAIN__MCR__LOOP_bm);
    write_reg(WRAP0_LE_BASE + LE_REGION_SIZE_OFF, ABORT_REGION_SIZE);
    write_reg(WRAP0_LE_BASE + LE_REGION_ADDR_OFF, LOG_BUFFER_BASE);
    write_reg(WRAP0_LE_BASE + LE_REGION_ADDR_HI_OFF, 0u);
    write_reg(WRAP0_LE_BASE + LE_WRITE_ADDR_OFF, WRAP0_UART_BASE + UART_RBR_OFF);
    /* Error status latches whether or not its interrupt is enabled; enabling
     * also drives the interrupt line on an error. */
    write_reg(WRAP0_LE_BASE + LE_INTR_ENABLE_OFF, LE_INTR_ENABLE_ERRORS);
    write_reg(WRAP0_LE_BASE + LE_CTRL_OFF, LOG_ENGINE__CTRL__EN_bm);

    //--------------------------------------------------------------------------
    // SCENARIO A: trigger entry 0 with the 32-byte slot and disable one register
    // access later, while the writer is still moving bytes.
    //--------------------------------------------------------------------------
    info_msg_s(0, "scenario A: disable mid-transfer");
    write_reg(WRAP0_LE_BASE + LE_LOG_CTRL0_OFF, ABORT_ENTRY_BYTES);

    uint32_t snap1 = read_reg(WRAP0_LE_BASE + LE_LOG_CTRL0_OFF);
    info_msg_hex32_s(0, "LOG_CTRL[0] post-trigger=", snap1);

    write_reg(WRAP0_LE_BASE + LE_CTRL_OFF, 0u);

    uint32_t snap2 = read_reg(WRAP0_LE_BASE + LE_LOG_CTRL0_OFF);
    info_msg_hex32_s(0, "LOG_CTRL[0] post-disable=", snap2);

    // Disabling must not raise an error
    {
        uint32_t s = read_reg(WRAP0_LE_BASE + LE_INTR_STATUS_OFF) & LE_INTR_ERRORS;
        if (s != 0u) {
            info_msg_hex32_s(0, "FAIL: INTR_STATUS unexpectedly set after disable=", s);
            test_fail(0);
        }
    }

    // The bytes that reached the UART before the disable took effect come back
    // through the loopback; count them as they land.
    check_aborted_transfer("scenario A", abort_pattern_a);

    //--------------------------------------------------------------------------
    // Re-enable and trigger a 16-byte entry: exactly those bytes must arrive.
    //--------------------------------------------------------------------------
    check_retrigger_delivers("scenario A re-trigger", abort_pattern_a);

    //--------------------------------------------------------------------------
    // SCENARIO B: four entries pending together, on slots 0, 2, 5 and 11, must
    // all complete and deliver their 64 bytes as four runs of 16, one pending
    // slot per run, each slot once.
    //--------------------------------------------------------------------------
    info_msg_s(0, "scenario B: multi-entry simultaneous trigger");

#define LE_LOG_CTRL_I_OFF(i) \
    (SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_LOG_CTRL_BASE_ADDR(0, (i)) - \
     SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_BASE_ADDR(0))

    // A different value at each of the 256 offsets. Scenario C's abort and
    // scenario D read the start of this pattern too
    for (uint32_t i = 0; i < LOG_REGION_SIZE; i++) {
        buf[i] = (uint8_t)(0xC0u + i);
    }

    write_reg(WRAP0_LE_BASE + LE_CTRL_OFF, LOG_ENGINE__CTRL__EN_bm);

    write_reg(WRAP0_LE_BASE + LE_LOG_CTRL_I_OFF(0), 16u);
    write_reg(WRAP0_LE_BASE + LE_LOG_CTRL_I_OFF(2), 16u);
    write_reg(WRAP0_LE_BASE + LE_LOG_CTRL_I_OFF(5), 16u);
    write_reg(WRAP0_LE_BASE + LE_LOG_CTRL_I_OFF(11), 16u);

    // LOG_LEN reads 0 from reset, so the poll below alone would pass with no
    // entry moved. The looped-back bytes are checked as they land: 64 bytes in
    // four runs of 16, each run one pending slot's bytes in increasing address
    // order, each slot once.
    {
        struct run_result res;
        drain_uart_rx_runs(&res);
        if (res.count != MULTI_ENTRY_BYTES) {
            info_msg_s(0, "FAIL: scenario B: four 16-byte entries did not deliver 64 bytes. "
                          "Premise (bench bound): no gap of UART_IDLE_POLLS idle polls before "
                          "the last byte");
            info_msg_hex32_s(0, "FAIL: scenario B: count=", res.count);
            test_fail(0);
        }
        if (res.err != RUN_OK) {
            if (res.err == RUN_ERR_REPEAT) {
                info_msg_s(0, "FAIL: scenario B: a run of 16 bytes is the run of a slot already "
                              "served, so one slot was sent twice and one not at all");
            } else {
                info_msg_s(0, "FAIL: scenario B: a byte is not the next byte of one pending slot "
                              "(0, 2, 5 or 11) in increasing address order (messages interleaved, "
                              "misordered or read from another slot)");
            }
            info_msg_hex32_s(0, "FAIL: scenario B: first wrong byte index=", res.err_index);
            info_msg_hex32_s(0, "FAIL: scenario B: first wrong byte value=", res.err_got);
            test_fail(0);
        }
        info_msg_hex32_s(0, "scenario B bytes delivered=", res.count);
        info_msg_hex32_s(
            0, "scenario B slots in the order served (first in the low nibble)=", res.slot_order);
    }

    {
        /* Poll bound: far longer than the four entries take to complete, and
         * it must expire before the harness timeout. */
        uint32_t timeout = 4000u;
        while (timeout > 0u) {
            uint32_t c0 =
                read_reg(WRAP0_LE_BASE + LE_LOG_CTRL_I_OFF(0)) & LOG_ENGINE__LOG_CTRL__LOG_LEN_bm;
            uint32_t c1 =
                read_reg(WRAP0_LE_BASE + LE_LOG_CTRL_I_OFF(2)) & LOG_ENGINE__LOG_CTRL__LOG_LEN_bm;
            uint32_t c2 =
                read_reg(WRAP0_LE_BASE + LE_LOG_CTRL_I_OFF(5)) & LOG_ENGINE__LOG_CTRL__LOG_LEN_bm;
            uint32_t c3 =
                read_reg(WRAP0_LE_BASE + LE_LOG_CTRL_I_OFF(11)) & LOG_ENGINE__LOG_CTRL__LOG_LEN_bm;
            if ((c0 | c1 | c2 | c3) == 0u) break;
            timeout--;
        }
        if (timeout == 0u) {
            info_msg_s(0, "FAIL: scenario B: 4-entry trigger did not all clear");
            test_fail(0);
        }
    }

    //--------------------------------------------------------------------------
    // SCENARIO C: disable a 32-byte entry a short time after it starts, then
    // require the same halt and recovery as scenario A.
    //--------------------------------------------------------------------------
    info_msg_s(0, "scenario C: second abort a short spin after the trigger");

    // Give the abort the 32-byte slot again; it now holds scenario B's pattern
    write_reg(WRAP0_LE_BASE + LE_CTRL_OFF, 0u);
    write_reg(WRAP0_LE_BASE + LE_INTR_STATUS_OFF, LE_INTR_ERRORS);
    write_reg(WRAP0_LE_BASE + LE_REGION_SIZE_OFF, ABORT_REGION_SIZE);

    write_reg(WRAP0_LE_BASE + LE_CTRL_OFF, LOG_ENGINE__CTRL__EN_bm);
    write_reg(WRAP0_LE_BASE + LE_LOG_CTRL0_OFF, ABORT_ENTRY_BYTES);

    // Short spin intended to let the first fetch go out before the disable
    for (volatile int i = 0; i < 50; i++) {
    }

    write_reg(WRAP0_LE_BASE + LE_CTRL_OFF, 0u);

    {
        uint32_t s = read_reg(WRAP0_LE_BASE + LE_INTR_STATUS_OFF) & LE_INTR_ERRORS;
        info_msg_hex32_s(0, "scenario C INTR_STATUS=", s);
        // INTR_STATUS after this abort is not pinned: an in-flight beat
        // may or may not have raised an error before the disable took effect.
    }

    // The halt itself is pinned: fewer than the entry's 32 bytes arrive, and
    // none after the UART goes idle. Then the engine must run a clean entry.
    check_aborted_transfer("scenario C", abort_pattern_c);
    check_retrigger_delivers("scenario C re-trigger", abort_pattern_c);

    //--------------------------------------------------------------------------
    // SCENARIO D: UART log engine wrapper 1 runs one entry to completion
    //--------------------------------------------------------------------------
    info_msg_s(0, "scenario D: drive replica[1] log_engine");

#define WRAP1_LE_BASE SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_LOG_ENGINE_CTRL_BASE_ADDR(1)
#define WRAP1_UART_BASE SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_BASE_ADDR(1)
#define WRAP1_CTRL_REG \
    SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_LOG_ENGINE_CTRL_CTRL_BASE_ADDR(1)
#define WRAP1_LE_CTRL_OFF LE_CTRL_OFF /* same offset within block */
#define WRAP1_LE_REGION_SIZE LE_REGION_SIZE_OFF
#define WRAP1_LE_REGION_ADDR LE_REGION_ADDR_OFF
#define WRAP1_LE_REGION_ADDR_HI LE_REGION_ADDR_HI_OFF
#define WRAP1_LE_WRITE_ADDR LE_WRITE_ADDR_OFF
#define WRAP1_LE_LOG_CTRL0 LE_LOG_CTRL0_OFF
#define WRAP1_UART_RBR UART_RBR_OFF
#define WRAP1_UART_MCR UART_MCR_OFF

    write_reg(WRAP1_CTRL_REG, UART_LOG_ENGINE_CTRL__CTRL__UART_EN_bm);
    // Same UART setup as wrapper 0, for the same reason
    write_reg(WRAP1_UART_BASE + UART_LCR_OFF, UART_16550_MAIN__LCR__DLAB_bm);
    write_reg(WRAP1_UART_BASE + UART_RBR_OFF, 0x01u);
    write_reg(WRAP1_UART_BASE + UART_IER_OFF, 0x00u);
    write_reg(WRAP1_UART_BASE + UART_LCR_OFF, UART_16550_MAIN__LCR__WLS_bm);
    write_reg(WRAP1_UART_BASE + UART_IIR_OFF, UART_16550_MAIN_WO__FCR__FIFO_ENABLE_bm);
    write_reg(WRAP1_UART_BASE + WRAP1_UART_MCR, UART_16550_MAIN__MCR__LOOP_bm);
    write_reg(WRAP1_LE_BASE + WRAP1_LE_REGION_SIZE, LOG_REGION_SIZE);
    write_reg(WRAP1_LE_BASE + WRAP1_LE_REGION_ADDR, LOG_BUFFER_BASE);
    write_reg(WRAP1_LE_BASE + WRAP1_LE_REGION_ADDR_HI, 0u);
    write_reg(WRAP1_LE_BASE + WRAP1_LE_WRITE_ADDR, WRAP1_UART_BASE + WRAP1_UART_RBR);
    write_reg(WRAP1_LE_BASE + WRAP1_LE_CTRL_OFF, LOG_ENGINE__CTRL__EN_bm);
    write_reg(WRAP1_LE_BASE + WRAP1_LE_LOG_CTRL0, 16u);

    // As in scenario B, LOG_LEN 0 is also the reset state: the 16 bytes of slot
    // 0 must come back through wrapper 1's loopback, in order.
    {
        int pattern_ok = 0;
        uint32_t moved = drain_uart_rx_at(WRAP1_UART_BASE, abort_pattern_c, &pattern_ok);
        if (moved != RETRIGGER_ENTRY_BYTES) {
            info_msg_s(0, "FAIL: scenario D: replica[1] did not deliver the 16 bytes of its "
                          "entry. Premise (bench bound): no gap of UART_IDLE_POLLS idle polls "
                          "before the last byte");
            info_msg_hex32_s(0, "FAIL: scenario D: count=", moved);
            test_fail(0);
        }
        if (!pattern_ok) {
            info_msg_s(0, "FAIL: scenario D: replica[1] delivered 16 bytes that are not slot "
                          "0's bytes in increasing address order");
            test_fail(0);
        }
        info_msg_hex32_s(0, "scenario D bytes delivered=", moved);
    }

    {
        /* Poll bound: a 16-byte entry takes ~2600 peripheral clocks at the
         * fastest divisor, about 650 register reads at the 1.25 ns core clock;
         * the bound must expire before the harness timeout. */
        uint32_t timeout = 4000u;
        while (timeout > 0u && (read_reg(WRAP1_LE_BASE + WRAP1_LE_LOG_CTRL0) &
                                LOG_ENGINE__LOG_CTRL__LOG_LEN_bm) != 0u) {
            timeout--;
        }
        if (timeout == 0u) {
            info_msg_s(0, "FAIL: scenario D: replica[1] log_engine did not hwclr");
            test_fail(0);
        }
    }
    write_reg(WRAP1_LE_BASE + WRAP1_LE_CTRL_OFF, 0u);
    write_reg(WRAP1_UART_BASE + WRAP1_UART_MCR, 0u);
    write_reg(WRAP1_CTRL_REG, 0u);

    // Cleanup
    write_reg(WRAP0_LE_BASE + LE_CTRL_OFF, 0u);
    write_reg(WRAP0_UART_BASE + UART_MCR_OFF, 0u);
    write_reg(WRAP0_CTRL_REG, 0u);

    info_msg_s(0, "smc_uart_log_engine_disable_during_xfer_test done");
    test_pass(0);
}
