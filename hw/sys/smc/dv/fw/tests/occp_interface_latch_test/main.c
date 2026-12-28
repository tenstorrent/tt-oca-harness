/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/*
 * Verifies that the ROM latches to the first interface with a valid OCCP command and leaves a
 * request on the other one unanswered for at least three latched round trips. Interfaces A and B
 * are I2C0 and I2C1 unless the testbench publishes an ordered pair drawn from I3C0, I3C1, I3C3,
 * I2C0 and I2C1 in scratch 11. With the STATUS_RPT_DISABLE strap set, Step 3's
 * GET_OCCP_COMMAND_COUNT must return Unsupported_StatusID.
 */

#include <string.h>

#include "metal/timer.h"
#include "occp_test_common.h"
#include "smc_defines.h"
#include "smc_strap.h"

/* Polls per I2C bus wait of a probe send and of B's response read. */
#define PROBE_POLL_BUDGET 10000
/* Polls per I2C bus wait of a command on A, except the send of the probe. The longest wait of a
 * live target is the ROM's receive-FIFO drain of 10000 iterations at a zero eFuse transport
 * timeout, about 25000 polls; a drawn eFuse timeout is shorter. */
#define A_I2C_POLL_LIMIT 50000
#define B_VERDICT_ROUND_TRIPS 3
/* Header reads that an I3C interface B must refuse. */
#define B_I3C_VERDICT_READS 4

/* Scratch 11 holds PAIR_MARKER in bits 31:24, interface B's slot in bits 15:8 and A's in bits 7:0;
 * 0 selects the I2C0/I2C1 draw. */
#define PAIR_SCRATCH 11
#define PAIR_MARKER 0xA5u

typedef enum { IFACE_I2C0 = 0, IFACE_I2C1 = 1 } iface_id_t;

/* Slots follow the ROM's polling order, so a slot is also the index the ROM logs on latching. */
typedef enum {
    SLOT_I3C0 = 0,
    SLOT_I3C1 = 1,
    SLOT_I3C3 = 2,
    SLOT_I2C0 = 3,
    SLOT_I2C1 = 4,
    SLOT_COUNT = 5
} slot_t;

typedef struct {
    bool is_i3c;
    uint8_t controller;
} slot_info_t;

static const slot_info_t kSlots[SLOT_COUNT] = {
    {true, 0}, {true, 1}, {true, 3}, {false, 0}, {false, 1},
};

_Static_assert((int)I3C_OK == (int)I2C_OK, "the probe send status is compared against I2C_OK");

typedef struct {
    occp_command_t cmd;
    uint16_t status_id;
    size_t len;
    uint8_t bytes[sizeof(occp_req_header_t) + sizeof(uint16_t) + 1];
} probe_t;

static void set_ctx_addr_bounds(test_context_t *ctx) {
    ctx->test_base_addr = OCCP_TEST_BASE_ADDR;
    ctx->test_upper_addr_bound = OCCP_TEST_BUFFER_SAFE_UPPER_ADDR;
}

static bool init_ctx_for_iface(test_context_t *ctx, iface_id_t iface) {
    simputshex32("init_ctx_for_iface: iface: ", iface);
    uint8_t controller = (iface == IFACE_I2C0) ? 0 : 1;
    I2C_Driver *drv = I2C_GetDriverInstance(controller);
    if (!drv) {
        simputs("FAIL: I2C_GetDriverInstance returned NULL\n");
        return false;
    }
    uint8_t i2c_addr =
        (controller == 0) ? (read_scratch(4) & 0x7F) : ((read_scratch(4) >> 8) & 0x7F);
    if (drv->init_i2c_ctrlr(drv, i2c_addr) != I2C_OK) {
        simputs("FAIL: I2C init failed\n");
        return false;
    }
    ctx->drv.i2c_drv = drv;
    ctx->type = DRIVER_TYPE_I2C;
    ctx->slave_addr = 0;
    ctx->timeout = A_I2C_POLL_LIMIT;
    return true;
}

/* The target's I3C static address is published in scratch 4 byte 2; the same address names one
 * target on each controller's own bus. */
static bool init_i3c_ctx(test_context_t *ctx, uint8_t controller) {
    simputshex32("init_i3c_ctx: controller: ", controller);
    uint8_t static_addr = (uint8_t)((read_scratch(4) >> 16) & 0xFFu);
    if (static_addr == 0) {
        simputs("FAIL: no I3C static address published in scratch 4 byte 2\n");
        return false;
    }
    I3C_Driver *drv = I3C_GetDriverInstance(controller);
    if (!drv) {
        simputs("FAIL: I3C_GetDriverInstance returned NULL\n");
        return false;
    }
    if (drv->init(drv, controller, 0, MANAGER) != I3C_OK) {
        simputs("FAIL: I3C init failed\n");
        return false;
    }
    if (drv->start(drv, 200) != I3C_OK) {
        simputs("FAIL: I3C start failed\n");
        return false;
    }
    simputshex16("Issuing SETDASA to static address: ", static_addr);
    if (drv->issue_setdasa(drv, static_addr, static_addr) != I3C_OK) {
        simputs("FAIL: SETDASA to the static address failed\n");
        return false;
    }
    ctx->drv.i3c_drv = drv;
    ctx->type = DRIVER_TYPE_I3C;
    ctx->slave_addr = static_addr;
    return true;
}

static bool init_ctx_for_slot(test_context_t *ctx, slot_t slot) {
    if (kSlots[slot].is_i3c) return init_i3c_ctx(ctx, kSlots[slot].controller);
    return init_ctx_for_iface(ctx, kSlots[slot].controller == 0 ? IFACE_I2C0 : IFACE_I2C1);
}

static void decode_pair(uint32_t field, slot_t *a, slot_t *b) {
    uint32_t slot_a = field & 0xFFu;
    uint32_t slot_b = (field >> 8) & 0xFFu;
    if ((field >> 24) != PAIR_MARKER || ((field >> 16) & 0xFFu) != 0) {
        simputshex32("FAIL: pair field without its valid marker: ", field);
        test_fail(0);
    }
    if (slot_a >= SLOT_COUNT || slot_b >= SLOT_COUNT) {
        simputshex32("FAIL: pair field names an interface outside the five: ", field);
        test_fail(0);
    }
    if (slot_a == slot_b) {
        simputshex32("FAIL: pair field names one interface twice: ", field);
        test_fail(0);
    }
    *a = (slot_t)slot_a;
    *b = (slot_t)slot_b;
}

static void log_slot(const char *name, slot_t slot) {
    simputs(name);
    simputs(kSlots[slot].is_i3c ? " transport: I3C\n" : " transport: I2C\n");
    simputs(name);
    simputshex32(" controller: ", kSlots[slot].controller);
}

static iface_id_t pick_random_iface(void) {
    uint32_t r = get_random_int() % 2;
    switch (r) {
    case 0:
        return IFACE_I2C0;
    case 1:
        return IFACE_I2C1;
    default:
        return IFACE_I2C0;
    }
}

static iface_id_t pick_distinct_iface(iface_id_t exclude) {
    while (1) {
        iface_id_t c = pick_random_iface();
        if (c != exclude) return c;
    }
}

static uint64_t cycle_count(void) {
    unsigned long long now = 0;
    if (metal_timer_get_cyclecount(0, &now) != 0) {
        simputs("FAIL: cycle counter unavailable\n");
        test_fail(0);
    }
    return now;
}

/* Ring-buffer status IDs pop an entry, so the probe draws only the four OCCP status IDs. */
static void build_probe(probe_t *p) {
    uint32_t draw = get_random_int() % 6;
    p->status_id = 0;
    switch (draw) {
    case 0:
        p->cmd = OCCP_GET_VERSION;
        break;
    case 1:
        p->cmd = OCCP_GET_VERSION_BOOT;
        break;
    default:
        p->cmd = OCCP_GET_STATUS;
        p->status_id = (uint16_t)(draw - 2);
        break;
    }
    uint16_t body_len = (p->cmd == OCCP_GET_STATUS) ? sizeof(p->status_id) : 0;
    bool has_body_crc = (body_len > 0) && ((get_random_int() % 2) == 0);
    occp_req_header_t hdr = occp_encode_header_word(p->cmd, body_len, has_body_crc);
    memcpy(p->bytes, &hdr, sizeof(hdr));
    p->len = sizeof(hdr);
    if (body_len > 0) {
        p->bytes[p->len++] = (uint8_t)(p->status_id & 0xFF);
        p->bytes[p->len++] = (uint8_t)(p->status_id >> 8);
    }
    if (has_body_crc) {
        p->bytes[p->len] = calculate_crc8(p->bytes + sizeof(hdr), body_len);
        p->len++;
    }
    simputshex16("Probe command: ", (uint16_t)p->cmd);
    simputshex16("Probe status ID: ", p->status_id);
    simputshex16("Probe length: ", (uint16_t)p->len);
}

static int check_probe_success_body(test_context_t *ctx, const probe_t *p,
                                    const occp_resp_header_t *hdr) {
    static const uint8_t kVersion100[4] = {1, 0, 0, 0};
    uint8_t body[sizeof(uint32_t) + 1];
    size_t received = 0;
    if (hdr->length != sizeof(uint32_t) || !hdr->body_crc_present) {
        simputs("ifaceA probe: success response lacks a 4-byte body with CRC\n");
        return OCCP_ERR;
    }
    int body_status;
    if (ctx->type == DRIVER_TYPE_I3C) {
        I3C_Driver *i3c = ctx->drv.i3c_drv;
        do {
            body_status = i3c->read(i3c, (uint8_t)ctx->slave_addr, body, sizeof(body));
        } while (body_status == I3C_ERR_CMD_FAILED);
    } else {
        body_status = ctx->drv.i2c_drv->ctrlr_receive_data_w_timeout(
            ctx->drv.i2c_drv, body, sizeof(body), &received, ctx->timeout);
    }
    if (body_status != I2C_OK) {
        return OCCP_INTERFACE_ERR;
    }
    if (calculate_crc8(body, sizeof(uint32_t)) != body[sizeof(uint32_t)]) {
        simputs("ifaceA probe: body CRC mismatch\n");
        return OCCP_ERR;
    }
    if (p->cmd != OCCP_GET_STATUS && memcmp(body, kVersion100, sizeof(kVersion100)) != 0) {
        simputs("ifaceA probe: version is not 1.0.0\n");
        return OCCP_ERR;
    }
    return OCCP_SUCCESS;
}

/*
 * Returns A's complete round trip for the probe in cycles; fails the test on a wrong response.
 * The ROM may drain its receive FIFO for its whole transport timeout before it answers, so an I2C A
 * needs the A_I2C_POLL_LIMIT of its context. An I3C A has no limit.
 */
static uint64_t time_probe_on_a(test_context_t *ctx, const probe_t *p) {
    I2C_Driver *drv = ctx->drv.i2c_drv;
    occp_error_code_t saved_code = ctx->exp_response_code;
    occp_resp_header_t hdr;

    uint64_t start = cycle_count();
    I2C_Status sent;
    if (ctx->type == DRIVER_TYPE_I3C) {
        I3C_Driver *i3c = ctx->drv.i3c_drv;
        sent = (I2C_Status)i3c->write(i3c, (uint8_t)ctx->slave_addr, p->bytes, p->len);
    } else {
        sent = drv->ctrlr_send_data_w_timeout(drv, p->bytes, p->len, PROBE_POLL_BUDGET);
    }
    if (sent != I2C_OK) {
        simputshex16("FAIL: ifaceA probe send did not complete, status ", (uint16_t)sent);
        test_fail(0);
    }
    ctx->exp_response_code = (p->cmd == OCCP_GET_STATUS && ctx->status_reporting_disabled)
                                 ? OCCP_UNSUPPORTED_STATUS
                                 : OCCP_ERROR_NONE;
    int rc = occp_get_response_header(ctx, ctx->slave_addr, &hdr);
    if (rc == OCCP_SUCCESS && !hdr.error) rc = check_probe_success_body(ctx, p, &hdr);
    ctx->exp_response_code = saved_code;
    uint64_t round_trip = cycle_count() - start;
    if (rc != OCCP_SUCCESS) {
        if (rc == OCCP_INTERFACE_ERR) simputs("FAIL: ifaceA did not complete the probe response\n");
        simputshex16("FAIL: ifaceA probe response, code ", (uint16_t)rc);
        test_fail(0);
    }
    if (round_trip == 0) {
        simputs("FAIL: cycle counter did not advance over the ifaceA probe\n");
        test_fail(0);
    }
    simputshex64("ifaceA probe answered; T_A cycles: ", round_trip);
    return round_trip;
}

/* Stops at the first failed command, so later commands do not wait again. */
static void run_command_on_a(test_context_t *ctx, const char *step) {
    execute_random_commands(ctx, 1);
    if (!ctx->overall_result) {
        simputs("FAIL: the random command on ifaceA failed in ");
        simputs(step);
        test_fail(0);
    }
}

static bool get_status_and_check_cmd_count(test_context_t *ctx, uint8_t expected_cmd_count) {
    uint32_t status_data = 0;
    int retval = occp_send_get_occp_command_count_command(ctx, ctx->slave_addr, &status_data);
    if (retval != OCCP_SUCCESS) {
        simputs("FAIL: GET_OCCP_COMMAND_COUNT failed\n");
        ctx->overall_result = false;
        return false;
    }
    if (ctx->status_reporting_disabled) {
        return true;
    }
    uint8_t actual_cmd_count = status_data & 0xFF;
    if (actual_cmd_count != expected_cmd_count) {
        simputshex16("FAIL: cmd_count mismatch after status, expected ", expected_cmd_count);
        simputshex16(", actual ", actual_cmd_count);
        simputs("\n");
        ctx->overall_result = false;
        return false;
    }
    return true;
}

int main(void) {
    static test_context_t ctxA = {0};
    static test_context_t ctxB = {0};

    init_test(0);

    uint32_t pair_field = read_scratch(PAIR_SCRATCH);
    simputshex32("latch pair field: ", pair_field);
    slot_t slotA;
    slot_t slotB;
    if (pair_field == 0) {
        iface_id_t ifaceA = pick_random_iface();
        simputshex32("ifaceA: ", ifaceA);
        iface_id_t ifaceB = pick_distinct_iface(ifaceA);
        simputshex32("ifaceB: ", ifaceB);
        slotA = (ifaceA == IFACE_I2C0) ? SLOT_I2C0 : SLOT_I2C1;
        slotB = (ifaceB == IFACE_I2C0) ? SLOT_I2C0 : SLOT_I2C1;
    } else {
        decode_pair(pair_field, &slotA, &slotB);
    }
    simputshex32("ifaceA slot: ", slotA);
    log_slot("ifaceA", slotA);
    simputshex32("ifaceB slot: ", slotB);
    log_slot("ifaceB", slotB);

    ctxA.overall_result = true;
    ctxA.cmd_count = 0;
    ctxA.exp_occp_last_error = 0;
    set_ctx_addr_bounds(&ctxA);
    ctxA.status_reporting_disabled = smc_strap_is_set(SMC_STRAP_STATUS_RPT_DISABLE);
    simputs("=== OCCP Interface Latch Test ===\n");

    simputs("Waiting for target to be ready...\n");
    {
        gpio_intf__DATA_CTRL_t gpio_control;
        gpio_control.w = read_gpio(58, GPIO_INTF_DATA_CTRL_BASE_ADDR);
        gpio_control.f.interface_enable = 1;
        gpio_control.f.enable_rx_tx = 2;
        write_gpio(58, GPIO_INTF_DATA_CTRL_BASE_ADDR, gpio_control.w);
        do {
            gpio_control.w = read_gpio(58, GPIO_INTF_DATA_CTRL_BASE_ADDR);
        } while (gpio_control.f.pad2core == 0);
    }

    if (!init_ctx_for_slot(&ctxA, slotA)) {
        simputs("FAIL: init ifaceA\n");
        test_fail(0);
    }
    if (!init_ctx_for_slot(&ctxB, slotB)) {
        simputs("FAIL: init ifaceB\n");
        test_fail(0);
    }

    // The draw is unused but advances the random sequence that later steps consume.
    int num_initial_commands = (get_random_int() % 2) ? (1) : ((get_random_int() % 10) + 1);
    simputs("Step 1: Send valid commands on ifaceA to trigger latch\n");
    run_command_on_a(&ctxA, "Step 1\n");

    simputs("Step 2: Time a probe on ifaceA, then send the same probe on ifaceB\n");
    probe_t probe;
    build_probe(&probe);
    uint64_t t_a = time_probe_on_a(&ctxA, &probe);
    increment_cmd_count(&ctxA);

    I2C_Driver *drvB = ctxB.drv.i2c_drv;
    uint64_t b_sent_at;
    if (ctxB.type == DRIVER_TYPE_I3C) {
        I3C_Driver *i3cB = ctxB.drv.i3c_drv;
        I3C_Status b_sent_i3c = i3cB->write(i3cB, (uint8_t)ctxB.slave_addr, probe.bytes, probe.len);
        b_sent_at = cycle_count();
        if (b_sent_i3c != I3C_OK) {
            simputshex16("FAIL: ifaceB probe send did not complete, status ", (uint16_t)b_sent_i3c);
            test_fail(0);
        }
    } else {
        I2C_Status b_sent =
            drvB->ctrlr_send_data_w_timeout(drvB, probe.bytes, probe.len, PROBE_POLL_BUDGET);
        b_sent_at = cycle_count();
        if (b_sent != I2C_OK) {
            simputshex16("FAIL: ifaceB probe send did not complete, status ", (uint16_t)b_sent);
            test_fail(0);
        }
    }
    simputshex64("ifaceB probe send complete at cycle: ", b_sent_at);

    simputs("Step 3: Verify cmd_count unchanged on ifaceA after ifaceB attempts\n");
    if (!get_status_and_check_cmd_count(&ctxA, (uint8_t)ctxA.cmd_count)) {
        test_fail(0);
    }
    increment_cmd_count(&ctxA);

    simputs("Step 4: Sanity check ifaceA remains responsive\n");
    run_command_on_a(&ctxA, "Step 4\n");

    simputs("Step 5: Expect no response on ifaceB\n");
    uint64_t verdict_at;
    do {
        verdict_at = cycle_count();
    } while (verdict_at - b_sent_at < B_VERDICT_ROUND_TRIPS * t_a);
    simputshex64("ifaceB verdict at cycle: ", verdict_at);
    uint8_t b_resp[sizeof(occp_resp_header_t)];
    if (ctxB.type == DRIVER_TYPE_I3C) {
        I3C_Driver *i3cB = ctxB.drv.i3c_drv;
        for (uint32_t i = 0; i < B_I3C_VERDICT_READS; i++) {
            I3C_Status b_read_i3c =
                i3cB->read(i3cB, (uint8_t)ctxB.slave_addr, b_resp, sizeof(b_resp));
            simputs("ifaceB verdict read controller: ");
            simputhex32(i3cB->ctx.controller_id);
            simputs(" index: ");
            simputhex32(i);
            simputs(" status: ");
            simputhex16((uint16_t)b_read_i3c);
            simputs("\n");
            if (b_read_i3c != I3C_ERR_CMD_FAILED) {
                simputs("FAIL: ifaceB verdict read was not refused while latched to ifaceA\n");
                test_fail(0);
            }
        }
        simputs("ifaceB ignored: every verdict read refused\n");
    } else {
        size_t b_received = 0;
        I2C_Status b_read = drvB->ctrlr_receive_data_w_timeout(drvB, b_resp, sizeof(b_resp),
                                                               &b_received, PROBE_POLL_BUDGET);
        if (b_read != I2C_TIMEOUT || b_received != 0) {
            simputshex16("FAIL: ifaceB answered while latched to ifaceA, status ",
                         (uint16_t)b_read);
            simputshex16("ifaceB bytes received: ", (uint16_t)b_received);
            test_fail(0);
        }
        simputs("ifaceB ignored: no response\n");
    }

    if (ctxA.overall_result) {
        simputs("\nOCCP INTERFACE LATCH TEST PASSED!\n");
        test_pass(0);
    } else {
        simputs("\nOCCP INTERFACE LATCH TEST FAILED!\n");
        test_fail(0);
    }
}
