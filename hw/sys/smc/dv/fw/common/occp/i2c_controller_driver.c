/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "occp_test_common.h"
#include "virt_console.h"

#include "i2c_wrap.h"
#include "smc_addr.h"

/* Offset of an I2C register from its instance base, from the generated SMC map. */
#define I2C_REG_OFF(reg) \
    (SMC_TOP_SMC_I2C_WRAP_I2C_##reg##_BASE_ADDR(0) - SMC_TOP_SMC_I2C_WRAP_I2C_BASE_ADDR(0))
#define I2C_MAX_CONTROLLERS 2u
#define I2C_DEFAULT_TIMEOUT 10000u

#define debug_mode 1

#define I2C_CLOCK_PERIOD_NS 5u
// debug_mode shortens SCL for simulation: I2C_SCL_PERIOD_NS can only lengthen SCL beyond the
// speed-mode minimums, and debug_mode skips the clamp to the slowest target's period.
#if debug_mode
#define I2C_SCL_PERIOD_NS 240u
#define I2C_SDA_RISE_NS 20u
#define I2C_SDA_FALL_NS 20u
#else
#define I2C_SCL_PERIOD_NS 4000u
#define I2C_SDA_RISE_NS 120u
#define I2C_SDA_FALL_NS 120u
#endif
#define I2C_INPUT_DELAY_CYCLES 4u
#define I2C_CONTROLLER_TIMEOUT_CYCLES 0xffffffu

#define I2C_PARAM_FIFO_DEPTH 64u

#define DEBUG_PRINT 0

static inline void log_simputs(const char *msg) {
#if DEBUG_PRINT
    simputs(msg);
#else
    (void)msg;
#endif
}

static inline void log_simputshex16(const char *msg, uint16_t val) {
#if DEBUG_PRINT
    simputshex16(msg, val);
#else
    (void)msg;
    (void)val;
#endif
}

static inline void log_simputshex32(const char *msg, uint32_t val) {
#if DEBUG_PRINT
    simputshex32(msg, val);
#else
    (void)msg;
    (void)val;
#endif
}

typedef enum {
    kI2cSpeedStandard = 0,
    kI2cSpeedFast,
    kI2cSpeedFastPlus,
} i2c_speed_t;

typedef struct {
    uint16_t scl_time_high_cycles;
    uint16_t scl_time_low_cycles;
    uint16_t rise_cycles;
    uint16_t fall_cycles;
    uint16_t start_signal_setup_cycles;
    uint16_t start_signal_hold_cycles;
    uint16_t data_signal_setup_cycles;
    uint16_t data_signal_hold_cycles;
    uint16_t stop_signal_setup_cycles;
    uint16_t stop_signal_hold_cycles;
} i2c_timing_config_t;

typedef struct {
    uint32_t clock_period_nanos;
    uint32_t scl_period_nanos;
    uint32_t sda_rise_nanos;
    uint32_t sda_fall_nanos;
    i2c_speed_t lowest_target_device_speed;
} i2c_timing_input_t;

static uint8_t g_target_addr[I2C_MAX_CONTROLLERS];
static const uintptr_t kCtrlGateAddrs[I2C_MAX_CONTROLLERS] = {
    SMC_TOP_SMC_I2C_WRAP_I2C_CTRL_REGS_I2C_CTRL_BASE_ADDR(0),
    SMC_TOP_SMC_I2C_WRAP_I2C_CTRL_REGS_I2C_CTRL_BASE_ADDR(1),
};

static inline bool is_valid_controller(uint8_t i2c_id) {
    return i2c_id < I2C_MAX_CONTROLLERS;
}

static inline uintptr_t i2c_reg_base(int i2c_id) {
    return SMC_TOP_SMC_I2C_WRAP_I2C_BASE_ADDR(0) +
           (uintptr_t)i2c_id * SMC_TOP_SMC_I2C_WRAP_I2C_STRIDE;
}

static inline uintptr_t i2c_reg_addr(int i2c_id, uint32_t offset) {
    return i2c_reg_base(i2c_id) + offset;
}

static inline void write_i2c_reg(int i2c_id, uint32_t offset, uint32_t val) {
    write_reg(i2c_reg_addr(i2c_id, offset), val);
}

static inline uint32_t read_i2c_reg(int i2c_id, uint32_t offset) {
    return read_reg(i2c_reg_addr(i2c_id, offset));
}

static uint16_t round_up_divide(uint32_t a, uint32_t b) {
    return (uint16_t)(((a - 1u) / b) + 1u);
}

static i2c_timing_config_t default_timing_for_speed(i2c_speed_t speed,
                                                    uint32_t clock_period_nanos) {
    switch (speed) {
    case kI2cSpeedStandard:
        return (i2c_timing_config_t){
            .scl_time_high_cycles = round_up_divide(4000u, clock_period_nanos),
            .scl_time_low_cycles = round_up_divide(4700u, clock_period_nanos),
            .start_signal_setup_cycles = round_up_divide(4700u, clock_period_nanos),
            .start_signal_hold_cycles = round_up_divide(4000u, clock_period_nanos),
            .data_signal_setup_cycles = round_up_divide(250u, clock_period_nanos),
            .data_signal_hold_cycles = 1u,
            .stop_signal_setup_cycles = round_up_divide(4000u, clock_period_nanos),
            .stop_signal_hold_cycles = round_up_divide(4700u, clock_period_nanos),
        };
    case kI2cSpeedFast:
        return (i2c_timing_config_t){
            .scl_time_high_cycles = round_up_divide(600u, clock_period_nanos),
            .scl_time_low_cycles = round_up_divide(1300u, clock_period_nanos),
            .start_signal_setup_cycles = round_up_divide(600u, clock_period_nanos),
            .start_signal_hold_cycles = round_up_divide(600u, clock_period_nanos),
            .data_signal_setup_cycles = round_up_divide(100u, clock_period_nanos),
            .data_signal_hold_cycles = 1u,
            .stop_signal_setup_cycles = round_up_divide(600u, clock_period_nanos),
            .stop_signal_hold_cycles = round_up_divide(1300u, clock_period_nanos),
        };
    case kI2cSpeedFastPlus:
        return (i2c_timing_config_t){
            .scl_time_high_cycles = round_up_divide(260u, clock_period_nanos),
            .scl_time_low_cycles = round_up_divide(500u, clock_period_nanos),
            .start_signal_setup_cycles = round_up_divide(260u, clock_period_nanos),
            .start_signal_hold_cycles = round_up_divide(260u, clock_period_nanos),
            .data_signal_setup_cycles = round_up_divide(50u, clock_period_nanos),
            .data_signal_hold_cycles = 1u,
            .stop_signal_setup_cycles = round_up_divide(260u, clock_period_nanos),
            .stop_signal_hold_cycles = round_up_divide(500u, clock_period_nanos),
        };
    default:
        return (i2c_timing_config_t){0};
    }
}

static bool compute_timing(const i2c_timing_input_t *input, i2c_timing_config_t *config) {
    if (!input || !config) {
        return false;
    }

    const uint32_t kNanosPerKBaud = 1000000u;
    uint32_t lowest_speed_khz;
    switch (input->lowest_target_device_speed) {
    case kI2cSpeedStandard:
        lowest_speed_khz = 100u;
        break;
    case kI2cSpeedFast:
        lowest_speed_khz = 400u;
        break;
    case kI2cSpeedFastPlus:
        lowest_speed_khz = 1000u;
        break;
    default:
        return false;
    }

    *config =
        default_timing_for_speed(input->lowest_target_device_speed, input->clock_period_nanos);
    config->rise_cycles = round_up_divide(input->sda_rise_nanos, input->clock_period_nanos);
    config->fall_cycles = round_up_divide(input->sda_fall_nanos, input->clock_period_nanos);

    uint32_t scl_period_nanos = input->scl_period_nanos;

#if !debug_mode
    const uint32_t slowest_scl_period_nanos = kNanosPerKBaud / lowest_speed_khz;
    if (scl_period_nanos < slowest_scl_period_nanos) {
        scl_period_nanos = slowest_scl_period_nanos;
    }
#else
    (void)lowest_speed_khz;
#endif
    const uint16_t scl_period_cycles = round_up_divide(scl_period_nanos, input->clock_period_nanos);
    int32_t lengthened_high_cycles = (int32_t)scl_period_cycles -
                                     (int32_t)config->scl_time_low_cycles -
                                     (int32_t)config->rise_cycles - (int32_t)config->fall_cycles;
    if (lengthened_high_cycles > (int32_t)config->scl_time_high_cycles) {
        if (lengthened_high_cycles < 0 || lengthened_high_cycles > INT16_MAX) {
            return false;
        }
        config->scl_time_high_cycles = (uint16_t)lengthened_high_cycles;
    }

    if (config->scl_time_high_cycles < I2C_INPUT_DELAY_CYCLES) {
        config->scl_time_high_cycles = I2C_INPUT_DELAY_CYCLES;
    }
    if (config->scl_time_low_cycles < I2C_INPUT_DELAY_CYCLES) {
        config->scl_time_low_cycles = I2C_INPUT_DELAY_CYCLES;
    }

    {
        uint32_t active_cycles =
            (uint32_t)config->scl_time_high_cycles + (uint32_t)config->scl_time_low_cycles;
        uint16_t half = (uint16_t)(active_cycles / 2u);
        if (half < I2C_INPUT_DELAY_CYCLES) {
            half = I2C_INPUT_DELAY_CYCLES;
        }
        uint16_t other = (uint16_t)(active_cycles - half);
        if (other < I2C_INPUT_DELAY_CYCLES) {
            half = I2C_INPUT_DELAY_CYCLES;
            other = I2C_INPUT_DELAY_CYCLES;
        }
        config->scl_time_high_cycles = half;
        config->scl_time_low_cycles = other;
    }

    return true;
}

static void program_controller_timing(uint8_t i2c_id, const i2c_timing_config_t *config) {
    simputs("[I2C_CTRL][program_timing] enter\n");

    i2c__TIMING0_t timing0 = {.w = 0};
    timing0.f.THIGH = config->scl_time_high_cycles;
    timing0.f.TLOW = config->scl_time_low_cycles;
    simputshex32("[I2C_CTRL][program_timing] TIMING0 write begin: ", timing0.w);
    write_i2c_reg(i2c_id, I2C_REG_OFF(TIMING0), timing0.w);
    simputs("[I2C_CTRL][program_timing] TIMING0 write done\n");

    i2c__TIMING1_t timing1 = {.w = 0};
    timing1.f.T_R = config->rise_cycles;
    timing1.f.T_F = config->fall_cycles;
    simputshex32("[I2C_CTRL][program_timing] TIMING1 write begin: ", timing1.w);
    write_i2c_reg(i2c_id, I2C_REG_OFF(TIMING1), timing1.w);
    simputs("[I2C_CTRL][program_timing] TIMING1 write done\n");

    i2c__TIMING2_t timing2 = {.w = 0};
    timing2.f.TSU_STA = config->start_signal_setup_cycles;
    timing2.f.THD_STA = config->start_signal_hold_cycles;
    simputshex32("[I2C_CTRL][program_timing] TIMING2 write begin: ", timing2.w);
    write_i2c_reg(i2c_id, I2C_REG_OFF(TIMING2), timing2.w);
    simputs("[I2C_CTRL][program_timing] TIMING2 write done\n");

    i2c__TIMING3_t timing3 = {.w = 0};
    timing3.f.TSU_DAT = config->data_signal_setup_cycles;
    timing3.f.THD_DAT = config->data_signal_hold_cycles;
    simputshex32("[I2C_CTRL][program_timing] TIMING3 write begin: ", timing3.w);
    write_i2c_reg(i2c_id, I2C_REG_OFF(TIMING3), timing3.w);
    simputs("[I2C_CTRL][program_timing] TIMING3 write done\n");

    i2c__TIMING4_t timing4 = {.w = 0};
    timing4.f.TSU_STO = config->stop_signal_setup_cycles;
    timing4.f.T_BUF = config->stop_signal_hold_cycles;
    simputshex32("[I2C_CTRL][program_timing] TIMING4 write begin: ", timing4.w);
    write_i2c_reg(i2c_id, I2C_REG_OFF(TIMING4), timing4.w);
    simputs("[I2C_CTRL][program_timing] TIMING4 write done\n");
    simputs("[I2C_CTRL][program_timing] exit\n");
}

static void reset_controller_fifos(uint8_t i2c_id) {
    i2c__FIFO_CTRL_t fifo_ctrl = {.w = 0};
    fifo_ctrl.f.RXRST = 1;
    fifo_ctrl.f.FMTRST = 1;
    fifo_ctrl.f.TXRST = 1;
    simputshex32("[I2C_CTRL][reset_fifos] FIFO_CTRL write begin: ", fifo_ctrl.w);
    write_i2c_reg(i2c_id, I2C_REG_OFF(FIFO_CTRL), fifo_ctrl.w);
    simputs("[I2C_CTRL][reset_fifos] FIFO_CTRL write done\n");
}

static void configure_threshold(uint8_t i2c_id, uint16_t fmt_thresh, uint16_t rx_thresh) {
    i2c__HOST_FIFO_CONFIG_t host_cfg = {.w = 0};
    host_cfg.f.FMT_THRESH = fmt_thresh;
    host_cfg.f.RX_THRESH = rx_thresh;
    simputshex32("[I2C_CTRL][threshold] HOST_FIFO_CONFIG write begin: ", host_cfg.w);
    write_i2c_reg(i2c_id, I2C_REG_OFF(HOST_FIFO_CONFIG), host_cfg.w);
    simputs("[I2C_CTRL][threshold] HOST_FIFO_CONFIG write done\n");
}

static void clear_controller_interrupts(uint8_t i2c_id) {
    write_i2c_reg(i2c_id, I2C_REG_OFF(INTR_ENABLE), 0);
    write_i2c_reg(i2c_id, I2C_REG_OFF(INTR_STATE), 0xFFFFFFFF);
}

static void disable_controller(uint8_t i2c_id) {
    i2c__CTRL_t ctrl = {.w = read_i2c_reg(i2c_id, I2C_REG_OFF(CTRL))};
    ctrl.f.ENABLEHOST = 0;
    ctrl.f.ENABLETARGET = 0;
    write_i2c_reg(i2c_id, I2C_REG_OFF(CTRL), ctrl.w);
}

static void enable_controller(uint8_t i2c_id) {
    simputs("[I2C_CTRL][enable_controller] CTRL read begin\n");
    i2c__CTRL_t ctrl = {.w = read_i2c_reg(i2c_id, I2C_REG_OFF(CTRL))};
    simputshex32("[I2C_CTRL][enable_controller] CTRL read value: ", ctrl.w);
    ctrl.f.ENABLETARGET = 0;
    ctrl.f.ENABLEHOST = 1;
    ctrl.f.TX_STRETCH_CTRL_EN = 1;
    simputshex32("[I2C_CTRL][enable_controller] CTRL write begin: ", ctrl.w);
    write_i2c_reg(i2c_id, I2C_REG_OFF(CTRL), ctrl.w);
    simputs("[I2C_CTRL][enable_controller] CTRL write done\n");
}

static void configure_controller_timeout(uint8_t i2c_id) {
    simputshex32("[I2C_CTRL][timeout] HOST_TIMEOUT_CTRL write begin: ",
                 I2C_CONTROLLER_TIMEOUT_CYCLES);
    write_i2c_reg(i2c_id, I2C_REG_OFF(HOST_TIMEOUT_CTRL), I2C_CONTROLLER_TIMEOUT_CYCLES);
    simputs("[I2C_CTRL][timeout] HOST_TIMEOUT_CTRL write done\n");

    i2c__TIMEOUT_CTRL_t timeout_ctrl = {.w = 0};
    timeout_ctrl.f.VAL = I2C_CONTROLLER_TIMEOUT_CYCLES;
    timeout_ctrl.f.MODE = 1;
    timeout_ctrl.f.EN = 1;
    simputshex32("[I2C_CTRL][timeout] TIMEOUT_CTRL write begin: ", timeout_ctrl.w);
    write_i2c_reg(i2c_id, I2C_REG_OFF(TIMEOUT_CTRL), timeout_ctrl.w);
    simputs("[I2C_CTRL][timeout] TIMEOUT_CTRL write done\n");
}

static I2C_Status wait_for_host_idle(uint8_t i2c_id, uint32_t timeout) {
    // timeout == 0 means "no timeout" (infinite poll).
    if (timeout == 0) {
        uint32_t spin = 0;
        while (1) {
            i2c__STATUS_t status = {.w = read_i2c_reg(i2c_id, I2C_REG_OFF(STATUS))};
            if (status.f.HOSTIDLE) {
                return I2C_OK;
            }
            if (((++spin) & 0xFFFu) == 0u) {
                simputs("[I2C_CTRL][wait_for_host_idle] polling (no-timeout)...\n");
            }
        }
    }

    uint32_t remaining = timeout;
    while (remaining--) {
        i2c__STATUS_t status = {.w = read_i2c_reg(i2c_id, I2C_REG_OFF(STATUS))};
        if (status.f.HOSTIDLE) {
            return I2C_OK;
        }
    }

    simputs("[I2C_CTRL][wait_for_host_idle] TIMEOUT\n");
    return I2C_TIMEOUT;
}

static I2C_Status wait_for_fmt_space(uint8_t i2c_id, uint32_t timeout) {
    // timeout == 0 means "no timeout" (infinite poll).
    if (timeout == 0) {
        uint32_t spin = 0;
        while (1) {
            i2c__STATUS_t status = {.w = read_i2c_reg(i2c_id, I2C_REG_OFF(STATUS))};
            if (!status.f.FMTFULL) {
                i2c__HOST_FIFO_STATUS_t fifo = {
                    .w = read_i2c_reg(i2c_id, I2C_REG_OFF(HOST_FIFO_STATUS))};
                if (fifo.f.FMTLVL < I2C_PARAM_FIFO_DEPTH) {
                    return I2C_OK;
                }
            }
            if (((++spin) & 0xFFFu) == 0u) {
                simputs("[I2C_CTRL][wait_for_fmt_space] polling (no-timeout)...\n");
                simputs("STATUS.fmtfull=");
                simputshex16("", status.f.FMTFULL);
            }
        }
    }

    uint32_t remaining = timeout;
    uint32_t initial = remaining;
    while (remaining--) {
        i2c__STATUS_t status = {.w = read_i2c_reg(i2c_id, I2C_REG_OFF(STATUS))};
        if (!status.f.FMTFULL) {
            i2c__HOST_FIFO_STATUS_t fifo = {
                .w = read_i2c_reg(i2c_id, I2C_REG_OFF(HOST_FIFO_STATUS))};
            if (fifo.f.FMTLVL < I2C_PARAM_FIFO_DEPTH) {
                return I2C_OK;
            }
        }

        uint32_t elapsed = initial - remaining;
        if ((elapsed & 0xFFFu) == 0u) {
            simputs("[I2C_CTRL][wait_for_fmt_space] polling...\n");
            simputs("STATUS.fmtfull=");
            simputshex16("", status.f.FMTFULL);
        }
    }

    simputs("[I2C_CTRL][wait_for_fmt_space] TIMEOUT\n");
    return I2C_TIMEOUT;
}

static I2C_Status wait_for_rx_level(uint8_t i2c_id, size_t level, uint32_t timeout) {
    // timeout == 0 means "no timeout" (infinite poll).
    if (timeout == 0) {
        uint32_t spin = 0;
        while (1) {
            i2c__HOST_FIFO_STATUS_t fifo = {
                .w = read_i2c_reg(i2c_id, I2C_REG_OFF(HOST_FIFO_STATUS))};
            if (fifo.f.RXLVL >= level) {
                return I2C_OK;
            }
            if (((++spin) & 0xFFFu) == 0u) {
                simputs("[I2C_CTRL][wait_for_rx_level] polling (no-timeout)...\n");
                simputs("  HOST_FIFO.rxlvl=");
                simputshex16("", fifo.f.RXLVL);
            }
        }
    }

    uint32_t remaining = timeout;
    uint32_t initial = remaining;
    while (remaining--) {
        i2c__HOST_FIFO_STATUS_t fifo = {.w = read_i2c_reg(i2c_id, I2C_REG_OFF(HOST_FIFO_STATUS))};
        if (fifo.f.RXLVL >= level) {
            return I2C_OK;
        }

        uint32_t elapsed = initial - remaining;
        if ((elapsed & 0xFFFu) == 0u) {
            simputs("[I2C_CTRL][wait_for_rx_level] polling...\n");
            simputs("  HOST_FIFO.rxlvl=");
            simputshex16("", fifo.f.RXLVL);
        }
    }

    simputs("[I2C_CTRL][wait_for_rx_level] TIMEOUT\n");
    return I2C_TIMEOUT;
}

static uint8_t compose_address_byte(uint8_t target_addr, bool read) {
    return (uint8_t)(((target_addr & 0x7Fu) << 1) | (read ? 1u : 0u));
}

void I2C_release_reset(uint8_t i2c_id) {
    simputs("[I2C_CTRL][I2C_release_reset] enter\n");
    if (!is_valid_controller(i2c_id)) {
        simputs("[I2C_CTRL][I2C_release_reset] invalid controller id\n");
        return;
    }

    i2c_ctrl__I2C_CTRL_t ctrl_gate = {.w = read_reg(kCtrlGateAddrs[i2c_id])};
    ctrl_gate.f.I2C_EN = 0;
    ctrl_gate.f.I2C_CONTROLLER_MODE_EN = 1;
    write_reg(kCtrlGateAddrs[i2c_id], ctrl_gate.w);

    disable_controller(i2c_id);
    reset_controller_fifos(i2c_id);
    clear_controller_interrupts(i2c_id);

    simputs("[I2C_CTRL][I2C_release_reset] done\n");
}

I2C_Status init_i2c_ctrlr(I2C_Driver *drv, uint8_t i2c_addr) {
    log_simputs("[I2C_CTRL][init_i2c_ctrlr] enter\n");
    if (!drv || !is_valid_controller(drv->ctx.controller_id)) {
        simputs("[I2C_CTRL][init_i2c_ctrlr] invalid args or controller\n");
        return I2C_ERR_HW;
    }

    const uint8_t i2c_id = drv->ctx.controller_id;
    log_simputs("[I2C_CTRL][init_i2c_ctrlr] controller_id=");
    log_simputshex16("", i2c_id);
    log_simputs("[I2C_CTRL][init_i2c_ctrlr] target_addr=");
    log_simputshex16("", i2c_addr);
    I2C_release_reset(i2c_id);
    i2c_ctrl__I2C_CTRL_t ctrl_gate = {.w = read_reg(kCtrlGateAddrs[i2c_id])};
    ctrl_gate.f.I2C_EN = 1;
    ctrl_gate.f.I2C_CONTROLLER_MODE_EN = 1;
    write_reg(kCtrlGateAddrs[i2c_id], ctrl_gate.w);

    static const i2c_timing_input_t kDefaultTiming = {
        .clock_period_nanos = I2C_CLOCK_PERIOD_NS,
        .scl_period_nanos = I2C_SCL_PERIOD_NS,
        .sda_rise_nanos = I2C_SDA_RISE_NS,
        .sda_fall_nanos = I2C_SDA_FALL_NS,
        .lowest_target_device_speed = kI2cSpeedFast,
    };

    i2c_timing_config_t timing = {0};
    simputs("[I2C_CTRL][init_i2c_ctrlr] DEBUG: I2C_SCL_PERIOD_NS=");
    simputshex32("", I2C_SCL_PERIOD_NS);
    simputs(" I2C_SDA_RISE_NS=");
    simputshex32("", I2C_SDA_RISE_NS);
    simputs(" I2C_SDA_FALL_NS=");
    simputshex32("\n", I2C_SDA_FALL_NS);
    if (!compute_timing(&kDefaultTiming, &timing)) {
        simputs("[I2C_CTRL][init_i2c_ctrlr] compute_timing FAILED\n");
        return I2C_ERR_HW;
    }
    simputs("[I2C_CTRL][init_i2c_ctrlr] DEBUG: computed scl_period_cycles=");
    simputshex32("\n", (uint32_t)((timing.scl_time_high_cycles + timing.scl_time_low_cycles)));
    simputs("[I2C_CTRL][init_i2c_ctrlr] program_controller_timing begin\n");
    program_controller_timing(i2c_id, &timing);
    simputs("[I2C_CTRL][init_i2c_ctrlr] program_controller_timing done\n");

    simputs("[I2C_CTRL][init_i2c_ctrlr] reset_controller_fifos begin\n");
    reset_controller_fifos(i2c_id);
    simputs("[I2C_CTRL][init_i2c_ctrlr] reset_controller_fifos done\n");
    simputs("[I2C_CTRL][init_i2c_ctrlr] configure_threshold begin\n");
    configure_threshold(i2c_id, 0, 0);
    simputs("[I2C_CTRL][init_i2c_ctrlr] configure_threshold done\n");
    simputs("[I2C_CTRL][init_i2c_ctrlr] configure_controller_timeout begin\n");
    configure_controller_timeout(i2c_id);
    simputs("[I2C_CTRL][init_i2c_ctrlr] configure_controller_timeout done\n");

    g_target_addr[i2c_id] = i2c_addr & 0x7Fu;
    simputshex16("[I2C_CTRL][init_i2c_ctrlr] target_addr latched: ", g_target_addr[i2c_id]);
    simputs("[I2C_CTRL][init_i2c_ctrlr] enable_controller begin\n");
    enable_controller(i2c_id);
    simputs("[I2C_CTRL][init_i2c_ctrlr] enable_controller done\n");

    simputs("[I2C_CTRL][init_i2c_ctrlr] exit OK\n");
    return I2C_OK;
}

I2C_Status ctrlr_send_data_w_timeout(I2C_Driver *drv, const uint8_t *tx_buf, size_t tx_buf_len,
                                     int timeout) {

    if (!drv || !drv->ctx.initialized || !is_valid_controller(drv->ctx.controller_id) ||
        tx_buf == NULL) {
        simputs("[I2C_CTRL][TX TIMEOUT] invalid args or controller\n");
        return I2C_ERR_HW;
    }
    uint32_t effective_timeout = (timeout < 0) ? I2C_DEFAULT_TIMEOUT : (uint32_t)timeout;

    if (tx_buf_len == 0) {
        return I2C_TX_BUF_UNDERRUN;
    }

    const uint8_t i2c_id = drv->ctx.controller_id;

    simputs("[I2C_CTRL][TX] LEN==");
    simputshex16("", (uint32_t)tx_buf_len);
    I2C_Status status = wait_for_fmt_space(i2c_id, effective_timeout);
    if (status != I2C_OK) {
        return status;
    }

    i2c__FDATA_t addr_cmd = {.w = 0};
    addr_cmd.f.FBYTE = compose_address_byte(g_target_addr[i2c_id], false);
    addr_cmd.f.START = 1;
    write_i2c_reg(i2c_id, I2C_REG_OFF(FDATA), addr_cmd.w);
    log_simputs("[I2C_CTRL][TX] addr_cmd=");
    log_simputshex16("", addr_cmd.w);

    for (size_t i = 0; i < tx_buf_len; ++i) {
        status = wait_for_fmt_space(i2c_id, effective_timeout);
        if (status != I2C_OK) {
            return status;
        }
        i2c__FDATA_t data_cmd = {.w = 0};
        data_cmd.f.FBYTE = tx_buf[i];
        data_cmd.f.STOP = (i == tx_buf_len - 1);
        if (data_cmd.w & I2C__FDATA__STOP_bm) simputs("[I2C_CTRL][TX] stop bit\n");
        write_i2c_reg(i2c_id, I2C_REG_OFF(FDATA), data_cmd.w);
        log_simputs("[I2C_CTRL][TX] data_cmd=");
        log_simputshex16("", data_cmd.w);
    }

    I2C_Status final_status = wait_for_host_idle(i2c_id, effective_timeout);
    if (final_status != I2C_OK) {
        simputs("[I2C_CTRL][TX] wait_for_host_idle TIMEOUT/ERR\n");
    } else {
        simputs("[I2C_CTRL][TX] exit OK\n");
    }
    simputs("[I2C_CTRL][TX] DONE----------\n");
    i2c__HOST_FIFO_STATUS_t fifo_dbg = {.w = read_i2c_reg(i2c_id, I2C_REG_OFF(HOST_FIFO_STATUS))};
    simputs("fmtlvl=");
    simputshex16("", fifo_dbg.f.FMTLVL);
    simputs("rxlvl=");
    simputshex16("", fifo_dbg.f.RXLVL);

    return final_status;
}

I2C_Status ctrlr_send_data(I2C_Driver *drv, const uint8_t *tx_buf, size_t tx_buf_len) {
    log_simputs("[I2C_CTRL][ctrlr_send_data] enter\n");
    return ctrlr_send_data_w_timeout(drv, tx_buf, tx_buf_len, 0);
}

I2C_Status ctrlr_receive_data_w_timeout(I2C_Driver *drv, uint8_t *rx_buf, size_t rx_buf_len,
                                        size_t *bytes_received, int timeout) {

    simputs("[I2C_CTRL][RX] enter++++++++++\n");

    if (!drv || !drv->ctx.initialized || !is_valid_controller(drv->ctx.controller_id) ||
        rx_buf == NULL) {
        simputs("[I2C_CTRL][RX OUT] invalid args or controller\n");
        if (bytes_received != NULL) {
            *bytes_received = 0;
        }
        return I2C_ERR_HW;
    }

    const uint8_t i2c_id = drv->ctx.controller_id;

    // timeout: < 0 selects the default, 0 polls forever, > 0 is a polling-iteration count.
    uint32_t effective_timeout = (timeout < 0) ? I2C_DEFAULT_TIMEOUT : (uint32_t)timeout;

    if (rx_buf_len == 0) {
        if (bytes_received != NULL) {
            *bytes_received = 0;
        }
        return I2C_OK;
    }

    simputs("[I2C_CTRL][RX] LEN==");
    simputshex16("", (uint32_t)rx_buf_len);

    I2C_Status status = wait_for_fmt_space(i2c_id, effective_timeout);
    if (status != I2C_OK) {
        if (bytes_received != NULL) {
            *bytes_received = 0;
        }
        return status;
    }

    i2c__FDATA_t addr_cmd = {.w = 0};
    addr_cmd.f.FBYTE = compose_address_byte(g_target_addr[i2c_id], true);
    addr_cmd.f.START = 1;
    addr_cmd.f.STOP = 0;
    write_i2c_reg(i2c_id, I2C_REG_OFF(FDATA), addr_cmd.w);
    log_simputs("[I2C_CTRL][RX] addr_cmd=");
    simputshex16("", addr_cmd.w);

    // FDATA.FBYTE counts 1-256 bytes (0 means 256), so longer reads are chained with RCONT.
    // The controller NACKs the final byte but sends no STOP; the caller ends the transaction.
    size_t remaining = rx_buf_len;
    size_t received = 0;

    while (remaining > 0) {
        size_t chunk_len = (remaining > 256u) ? 256u : remaining;
        bool is_last_chunk = (remaining <= 256u);

        status = wait_for_fmt_space(i2c_id, effective_timeout);
        if (status != I2C_OK) {
            if (bytes_received != NULL) {
                *bytes_received = 0;
            }
            return status;
        }

        i2c__FDATA_t read_cmd = {.w = 0};
        read_cmd.f.FBYTE = (uint8_t)(chunk_len & I2C__FDATA__FBYTE_bm);
        read_cmd.f.READB = 1;
        read_cmd.f.RCONT = is_last_chunk ? 0 : 1;
        read_cmd.f.STOP = 0;
        write_i2c_reg(i2c_id, I2C_REG_OFF(FDATA), read_cmd.w);

        if (!is_last_chunk) {
            simputs("[I2C_CTRL][RX] remaining=");
            simputshex16("", remaining);
        } else {
            simputs("[I2C_CTRL][RX] last remaining=");
            simputshex16("", remaining);
        }

        log_simputs("[I2C_CTRL][RX] read_cmd=");
        log_simputshex32("", read_cmd.w);
        for (size_t i = 0; i < chunk_len; ++i) {
            status = wait_for_rx_level(i2c_id, 1, effective_timeout);
            if (status != I2C_OK) {
                if (bytes_received != NULL) {
                    *bytes_received = received;
                }
                return status;
            }
            i2c__RDATA_t rdata = {.w = read_i2c_reg(i2c_id, I2C_REG_OFF(RDATA))};
            log_simputs("[I2C_CTRL][RX] data_byte=");
            log_simputshex16("", (uint32_t)rdata.f.DATA);
            rx_buf[received++] = (uint8_t)rdata.f.DATA;
        }

        remaining -= chunk_len;
    }

    log_simputs("[I2C_CTRL][RX] read loop done\n");

    if (bytes_received != NULL) {
        *bytes_received = received;
    }

    log_simputs("[I2C_CTRL][RX] Received bytes: ");
    for (size_t i = 0; i < rx_buf_len; i++) {
        log_simputshex16("", rx_buf[i]);
        log_simputs(" ");
    }
    log_simputs("\n");

    simputs("[I2C_CTRL][RX] DONE-----------\n");

    i2c__HOST_FIFO_STATUS_t fifo_dbg = {.w = read_i2c_reg(i2c_id, I2C_REG_OFF(HOST_FIFO_STATUS))};
    simputs("fmtlvl=");
    simputshex16("", fifo_dbg.f.FMTLVL);
    simputs("rxlvl=");
    simputshex16("", fifo_dbg.f.RXLVL);

    return I2C_OK;
}

I2C_Status ctrlr_receive_data(I2C_Driver *drv, uint8_t *rx_buf, size_t rx_buf_len,
                              size_t *bytes_received) {
    log_simputs("[I2C_CTRL][ctrlr_receive_data] enter\n");
    return ctrlr_receive_data_w_timeout(drv, rx_buf, rx_buf_len, bytes_received, 0);
}

void wait_for_i2c_target_ready(I2C_Driver *drv) {
    if (!drv || !drv->ctx.initialized) {
        return;
    }
    log_simputs("[I2C_CTRL][wait_for_i2c_target_ready] enter\n");
    (void)wait_for_host_idle(drv->ctx.controller_id, I2C_DEFAULT_TIMEOUT);
}

I2C_Driver *I2C_GetDriverInstance(uint8_t i2c_id) {
    static I2C_Driver i2c_driver_instances[I2C_MAX_CONTROLLERS];
    static bool initialized[I2C_MAX_CONTROLLERS] = {false};

    if (!is_valid_controller(i2c_id)) {
        simputshex16("I2C_GetDriverInstance: Invalid i2c_id\n", i2c_id);
        return NULL;
    }

    I2C_Driver *i2c_driver_instance = &i2c_driver_instances[i2c_id];

    if (!initialized[i2c_id]) {
        simputs("[I2C_CTRL][I2C_GetDriverInstance] init new instance\n");
        i2c_driver_instance->init_i2c_ctrlr = init_i2c_ctrlr;
        i2c_driver_instance->ctrlr_send_data = ctrlr_send_data;
        i2c_driver_instance->ctrlr_send_data_w_timeout = ctrlr_send_data_w_timeout;
        i2c_driver_instance->ctrlr_receive_data = ctrlr_receive_data;
        i2c_driver_instance->ctrlr_receive_data_w_timeout = ctrlr_receive_data_w_timeout;
        i2c_driver_instance->release_reset = I2C_release_reset;
        i2c_driver_instance->ctx.controller_id = i2c_id;
        i2c_driver_instance->ctx.mode = TARGET_I2C_MASTER;
        i2c_driver_instance->ctx.initialized = true;
        initialized[i2c_id] = true;
    } else {
        simputs("[I2C_CTRL][I2C_GetDriverInstance] reuse existing instance\n");
        i2c_driver_instance->ctx.controller_id = i2c_id;
    }

    return i2c_driver_instance;
}
