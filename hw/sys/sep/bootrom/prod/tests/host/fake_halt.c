/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "fake_halt.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "errors.h"
#include "status_ring.h"

fake_halt_t g_halt;
fake_status_t g_status;

void fake_halt_reset(void) {
    memset(&g_halt, 0, sizeof(g_halt));
}

void fake_status_reset(void) {
    memset(&g_status, 0, sizeof(g_status));
}

__attribute__((noreturn)) static void halt(fake_halt_kind_e kind, uint32_t engine, uint32_t raw,
                                           uint32_t code) {
    ++g_halt.count;
    g_halt.kind = kind;
    g_halt.engine = engine;
    g_halt.raw = raw;
    g_halt.code = code;
    if (g_halt.on_halt != NULL) {
        g_halt.on_halt();
    }
    if (!g_halt.armed) {
        fprintf(stderr, "unexpected halt: kind %d engine %u raw 0x%x code 0x%x\n", (int)kind,
                (unsigned)engine, (unsigned)raw, (unsigned)code);
        abort();
    }
    longjmp(g_halt.jmp, 1);
}

void rom_crypto_fault_halt(enum rom_crypto_engine engine, uint32_t raw) {
    halt(FAKE_HALT_CRYPTO_FAULT, (uint32_t)engine, raw,
         ROM_ERR_CRYPTO_HW_FAULT_OTBN + ((uint32_t)engine - ROM_ENGINE_OTBN));
}

void rom_posture_halt(uint32_t raw) {
    halt(FAKE_HALT_POSTURE, 0u, raw, ROM_ERR_SIGNATURE_POSTURE);
}

void rom_verdict_incoherent_halt(uint32_t raw) {
    halt(FAKE_HALT_VERDICT, 0u, raw, ROM_ERR_VERDICT_INCOHERENT);
}

void rom_dma_stuck_halt(uint32_t status) {
    halt(FAKE_HALT_DMA_STUCK, 0u, status, ROM_ERR_DMA_ABORT_STUCK);
}

void rom_err_fail_ext(uint32_t error_code) {
    halt(FAKE_HALT_ERR_FAIL, 0u, 0u, error_code);
}

void init_status_reporting(void) {
    ++g_status.inits;
}

void status_ring_buffer_insert(uint32_t value) {
    if (g_status.count < FAKE_STATUS_MAX_WORDS) {
        g_status.words[g_status.count++] = value;
    } else {
        ++g_status.dropped;
    }
}

int fake_status_find(uint8_t type, uint16_t value) {
    const uint32_t want = STATUS_ENCODE((uint32_t)type, (uint32_t)value);
    for (uint32_t i = 0; i < g_status.count; ++i) {
        if (g_status.words[i] == want) {
            return (int)i;
        }
    }
    return -1;
}
