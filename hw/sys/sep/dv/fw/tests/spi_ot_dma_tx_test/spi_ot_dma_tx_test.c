// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// SEP OpenTitan SPI host DMA-TX test (the TX complement of spi_ot_dma_rx_test).
// The Secure DMA, in hardware-handshake mode and paced by the SPI host's TX
// watermark trigger, streams a flash page program from SRAM into the TX FIFO a
// chunk at a time. Firmware then reads the flash back over SPI and checks it
// equals the programmed data. RX stays quiescent so the shared trigger is driven
// by the TX watermark alone.
//
// cocotb owns the scenario table (g_spi3_params, located by SPI3_PARAM_MAGIC):
// one boot walks the required transfer lengths, while the seed selects legal
// flash addresses, data and the program opcode of each case. A page program
// (0x02) sends the whole stream on one lane. A quad page program (0x32) sends
// the opcode and address on one lane with CS held, then the data on four
// lanes; the DMA stream is the same, and each segment takes its own words.
//
// After the sweep, the TX FIFO is filled until STATUS.TXFULL: the overflow
// error must still be clear there, and one write past full must then latch only
// the overflow error; software reset plus an error clear must then release the
// host for a real flash transfer.
//
// main returns the error count; crt0.s reports PASS/FAIL. Each checker logs a
// PASS line.

#include <stdint.h>

#include "sep_outbound_filter.h"
#include "sep_mailbox.h"
#include "sep_dma.h"
#include "sep_spi.h"

// Bit 0 of HANDSHAKE_INTR_ENABLE.MASK, from the generated register map.
#define DMA_HS_INTR_EN0 \
    ((1u << SECURE_DMA__HANDSHAKE_INTR_ENABLE__MASK_bp) & \
     SECURE_DMA__HANDSHAKE_INTR_ENABLE__MASK_bm)

#define TIMEOUT SEP_SPI_TIMEOUT
#define DMA_POLL_LIM 200000
#define MAX_WORDS 16
#define MAX_CASES 3
#define PARAM_STRIDE (3 + MAX_WORDS)
#define TX_WATERMARK 4 // words; the watermark fires while the TX FIFO holds fewer
#define DMA_CHUNK 16   // bytes (= TX_WATERMARK words) per refill
// Bound, in mcycle, on the drain after DMA DONE. DONE means every word is in
// the TX FIFO, so at most one case segment (the header word and MAX_WORDS data
// words) is left to shift. At one lane and CLKDIV 9 an sck period is 20 core
// clocks (spi.adoc, f_SCK = f_clk_i / (2 * (CLKDIV + 1))); the bound is four
// times that segment, for the CSN timing and the STATUS reads.
#define SPI_IDLE_CYCLES (4u * (1u + MAX_WORDS) * 32u * 20u)

// SRAM staging for the DMA source: the page program header, then the data words.
#define SRC_STAGING_OFF 0x5000u
#define SRC_BASE ((uint32_t)SEP_TOP_SEP_SRAM_BASE_ADDR + SRC_STAGING_OFF)

#define SPI3_PARAM_MAGIC 0x5A11D00Eu // lets cocotb locate the scenario block

// Scenario block. [0]=magic, [1]=case count, then each case is:
// [addr, nword count, program opcode (0x02 or 0x32), data[0..MAX_WORDS-1]].
// Volatile so cocotb-patched values are not folded. Defaults walk the same
// directed length cells, at both program widths.
volatile uint32_t g_spi3_params[2 + MAX_CASES * PARAM_STRIDE] = {
    SPI3_PARAM_MAGIC,
    3u,
    0x001000u,
    7u,
    SEP_SPI_OP_PP,
    0xC0DE0001u,
    0xC0DE0002u,
    0xC0DE0003u,
    0xC0DE0004u,
    0xC0DE0005u,
    0xC0DE0006u,
    0xC0DE0007u,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0x002000u,
    11u,
    SEP_SPI_OP_QPP,
    0xD0DE0001u,
    0xD0DE0002u,
    0xD0DE0003u,
    0xD0DE0004u,
    0xD0DE0005u,
    0xD0DE0006u,
    0xD0DE0007u,
    0xD0DE0008u,
    0xD0DE0009u,
    0xD0DE000Au,
    0xD0DE000Bu,
    0,
    0,
    0,
    0,
    0,
    0x003000u,
    15u,
    SEP_SPI_OP_PP,
    0xE0DE0001u,
    0xE0DE0002u,
    0xE0DE0003u,
    0xE0DE0004u,
    0xE0DE0005u,
    0xE0DE0006u,
    0xE0DE0007u,
    0xE0DE0008u,
    0xE0DE0009u,
    0xE0DE000Au,
    0xE0DE000Bu,
    0xE0DE000Cu,
    0xE0DE000Du,
    0xE0DE000Eu,
    0xE0DE000Fu,
    0,
};

static void spi_init(void) {
    // RX stays quiescent; the TX watermark drives the DMA refill trigger.
    sep_spi_host_init((TX_WATERMARK << SPI_CONTROLLER__CONTROL__TX_WATERMARK_bp) |
                      (1u << SPI_CONTROLLER__CONTROL__RX_WATERMARK_bp));
    spi_wr(SEP_TOP_SPI_CONTROLLER_EVENT_ENABLE_BASE_ADDR, SPI_CONTROLLER__EVENT_ENABLE__TXWM_bm);
}

// Waits for the flash to finish a page program; prints a FAIL line when the
// status read fails or WIP stays set.
static int flash_wait_wip_clear(void) {
    int rc = sep_spi_flash_wait_wip_clear();
    if (rc == -3) {
        sep_mbx_puts("FAIL: timeout waiting for WIP=0 after PAGE PROGRAM\n");
    } else if (rc) {
        sep_mbx_puts("FAIL: RDSR failed while polling WIP (no flash model)\n");
    }
    return rc;
}

// CHK-TRIGGER: the TX watermark status, which sources the DMA trigger, tracks
// the TX FIFO depth across the watermark. The trigger enables are checked for
// storage only.
static int chk_trigger(void) {
    int err = 0;

    // The SPI-side trigger enable reads back as programmed.
    uint32_t evt = spi_rd(SEP_TOP_SPI_CONTROLLER_EVENT_ENABLE_BASE_ADDR);
    if (!(evt & SPI_CONTROLLER__EVENT_ENABLE__TXWM_bm)) {
        sep_mbx_puts("FAIL: CHK-TRIGGER EVENT_ENABLE.TXWM not set\n");
        err++;
    }
    // The DMA handshake-interrupt enable clears interrupts and does not gate the
    // handshake; a stored 1 proves it is not stuck at zero.
    sep_dma_wr(SEP_TOP_SECURE_DMA_HANDSHAKE_INTR_ENABLE_BASE_ADDR, DMA_HS_INTR_EN0);
    if (sep_dma_rd(SEP_TOP_SECURE_DMA_HANDSHAKE_INTR_ENABLE_BASE_ADDR) != DMA_HS_INTR_EN0) {
        sep_mbx_puts("FAIL: CHK-TRIGGER HANDSHAKE_INTR_ENABLE did not retain bit 0 of MASK\n");
        err++;
    }

    // The watermark status is set while the FIFO is empty, clears once it fills
    // past the watermark, and sets again after a software-reset drain.
    uint32_t st = spi_rd(SEP_TOP_SPI_CONTROLLER_STATUS_BASE_ADDR);
    uint32_t txqd_empty = st & SPI_CONTROLLER__STATUS__TXQD_bm;
    int txwm_empty = !!(st & SPI_CONTROLLER__STATUS__TXWM_bm);

    for (uint32_t i = 0; i < TX_WATERMARK + 4u; i++) {
        spi_wr(SEP_TOP_SPI_CONTROLLER_TXDATA_BASE_ADDR(0), 0xD0000000u + i);
    }
    st = spi_rd(SEP_TOP_SPI_CONTROLLER_STATUS_BASE_ADDR);
    uint32_t txqd_full = st & SPI_CONTROLLER__STATUS__TXQD_bm;
    int txwm_full = !!(st & SPI_CONTROLLER__STATUS__TXWM_bm);

    spi_wr(SEP_TOP_SPI_CONTROLLER_CONTROL_BASE_ADDR,
           spi_rd(SEP_TOP_SPI_CONTROLLER_CONTROL_BASE_ADDR) |
               SPI_CONTROLLER__CONTROL__SW_RST_bm); // drain FIFO
    spi_wr(SEP_TOP_SPI_CONTROLLER_CONTROL_BASE_ADDR,
           spi_rd(SEP_TOP_SPI_CONTROLLER_CONTROL_BASE_ADDR) & ~SPI_CONTROLLER__CONTROL__SW_RST_bm);
    st = spi_rd(SEP_TOP_SPI_CONTROLLER_STATUS_BASE_ADDR);
    uint32_t txqd_drain = st & SPI_CONTROLLER__STATUS__TXQD_bm;
    int txwm_drain = !!(st & SPI_CONTROLLER__STATUS__TXWM_bm);

    sep_mbx_puts("CHK-TRIGGER TXQD empty=");
    sep_mbx_puthex(txqd_empty);
    sep_mbx_puts(" full=");
    sep_mbx_puthex(txqd_full);
    sep_mbx_puts(" drain=");
    sep_mbx_puthex(txqd_drain);
    sep_mbx_puts(" TXWM=");
    sep_mbx_puthex((uint32_t)((txwm_empty << 2) | (txwm_full << 1) | txwm_drain));
    sep_mbx_putc('\n');

    if (!(txqd_full > txqd_empty)) {
        sep_mbx_puts("FAIL: CHK-TRIGGER TXQD did not rise on fill\n");
        err++;
    }
    if (!(txwm_empty && !txwm_full && txwm_drain)) {
        sep_mbx_puts("FAIL: CHK-TRIGGER TXWM did not track TXQD vs watermark\n");
        err++;
    }
    if (err == 0) {
        sep_mbx_puts("CHK-TRIGGER PASS: TXWM(=lsio_trigger src) tracks TXQD across "
                     "wm (live); EVENT_ENABLE.TXWM programmed\n");
    }
    return err;
}

// Arm the Secure DMA in hardware-handshake mode: the source walks SRAM, the
// destination stays on the SPI TX FIFO, and each watermark trigger moves a chunk.
static void dma_arm_tx(uint32_t src, uint32_t total_bytes) {
    sep_dma_wr(SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_BASE_BASE_ADDR, 0x0);
    sep_dma_wr(SEP_TOP_SECURE_DMA_ENABLED_MEMORY_RANGE_LIMIT_BASE_ADDR, 0xFFFFFFFFu);
    sep_dma_wr(SEP_TOP_SECURE_DMA_RANGE_VALID_BASE_ADDR, SECURE_DMA__RANGE_VALID__RANGE_VALID_bm);
    sep_dma_wr(SEP_TOP_SECURE_DMA_SRC_ADDR_LO_BASE_ADDR, src);
    sep_dma_wr(SEP_TOP_SECURE_DMA_SRC_ADDR_HI_BASE_ADDR, 0x0);
    sep_dma_wr(SEP_TOP_SECURE_DMA_DST_ADDR_LO_BASE_ADDR,
               SEP_TOP_SPI_CONTROLLER_TXDATA_BASE_ADDR(0));
    sep_dma_wr(SEP_TOP_SECURE_DMA_DST_ADDR_HI_BASE_ADDR, 0x0);
    sep_dma_wr(SEP_TOP_SECURE_DMA_ADDR_SPACE_ID_BASE_ADDR,
               SEP_DMA_ASID_PAIR(SECURE_DMA__ADDR_SPACE_ID__SRC_ASID_reset,
                                 SECURE_DMA__ADDR_SPACE_ID__SRC_ASID_reset));
    sep_dma_wr(SEP_TOP_SECURE_DMA_TRANSFER_WIDTH_BASE_ADDR, SEP_DMA_WIDTH_4B);
    sep_dma_wr(SEP_TOP_SECURE_DMA_SRC_CONFIG_BASE_ADDR,
               SECURE_DMA__SRC_CONFIG__INCREMENT_bm); // walk SRAM
    sep_dma_wr(SEP_TOP_SECURE_DMA_DST_CONFIG_BASE_ADDR,
               SECURE_DMA__DST_CONFIG__WRAP_bm); // fixed TXDATA register
    sep_dma_wr(SEP_TOP_SECURE_DMA_TOTAL_DATA_SIZE_BASE_ADDR, total_bytes);
    sep_dma_wr(SEP_TOP_SECURE_DMA_CHUNK_DATA_SIZE_BASE_ADDR, DMA_CHUNK);
    sep_dma_wr(SEP_TOP_SECURE_DMA_HANDSHAKE_INTR_ENABLE_BASE_ADDR, DMA_HS_INTR_EN0);
    sep_dma_wr(SEP_TOP_SECURE_DMA_CONTROL_BASE_ADDR,
               SECURE_DMA__CONTROL__GO_bm | SECURE_DMA__CONTROL__INITIAL_TRANSFER_bm |
                   SECURE_DMA__CONTROL__HARDWARE_HANDSHAKE_ENABLE_bm | SEP_DMA_OPCODE_COPY);
}

// Set when a case leaves the host active; the later cases and the overflow
// check need an idle host, so the sweep stops there.
static int g_spi_stuck;

static inline uint32_t read_mcycle(void) {
    uint32_t c;
    __asm__ volatile("csrr %0, mcycle" : "=r"(c));
    return c;
}

// Waits until STATUS.ACTIVE reads 0, for at most `budget` mcycle.
static int spi_wait_idle_cycles(uint32_t budget) {
    uint32_t t0 = read_mcycle();
    do {
        if (!(spi_rd(SEP_TOP_SPI_CONTROLLER_STATUS_BASE_ADDR) &
              SPI_CONTROLLER__STATUS__ACTIVE_bm)) {
            return 0;
        }
    } while (read_mcycle() - t0 < budget);
    return -1;
}

static int run_case(uint32_t case_idx, uint32_t addr, uint32_t opcode, volatile uint32_t *data,
                    uint32_t nwords) {
    int errors = 0;
    uint32_t rd[MAX_WORDS];

    if (nwords < 1 || nwords > MAX_WORDS) {
        sep_mbx_puts("FAIL: bad nwords\n");
        return 1;
    }
    if (opcode != SEP_SPI_OP_PP && opcode != SEP_SPI_OP_QPP) {
        sep_mbx_puts("FAIL: bad program opcode\n");
        return 1;
    }
    uint32_t lanes = sep_spi_flash_data_lanes(opcode);
    sep_mbx_puts("SCENARIO case=");
    sep_mbx_puthex(case_idx);
    sep_mbx_puts(" addr=");
    sep_mbx_puthex(addr);
    sep_mbx_puts(" nwords=");
    sep_mbx_puthex(nwords);
    sep_mbx_puts(" op=");
    sep_mbx_puthex(opcode);
    sep_mbx_putc('\n');

    // Stage the DMA source in SRAM: the page program header, then the data words.
    volatile uint32_t *src = (volatile uint32_t *)SRC_BASE;
    src[0] = sep_spi_pack_hdr(opcode, addr);
    for (uint32_t i = 0; i < nwords; i++) src[1 + i] = data[i];
    __asm__ volatile("fence" ::: "memory");
    uint32_t total_bytes = (1u + nwords) * 4u; // header word + data words

    // More than one chunk means the watermark-triggered refill must repeat.
    sep_mbx_puts("DMA-TX case=");
    sep_mbx_puthex(case_idx);
    sep_mbx_puts(" chunks=");
    sep_mbx_puthex((total_bytes + DMA_CHUNK - 1) / DMA_CHUNK);
    sep_mbx_putc('\n');

    spi_init();

    // Write enable directly, then send the page program through the DMA.
    if (sep_spi_flash_wren()) {
        sep_mbx_puts("FAIL: WREN timeout\n");
        return 1;
    }
    if (spi_wait_ready(TIMEOUT)) {
        sep_mbx_puts("FAIL: SPI not ready\n");
        return 1;
    }

    // Issue the TX commands before starting the DMA: the host stalls for TX data
    // and the DMA feeds it on each watermark trigger. A quad program takes the
    // header word in a standard segment with CS held, then the data words in a
    // quad segment.
    if (opcode == SEP_SPI_OP_PP) {
        spi_wr(SEP_TOP_SPI_CONTROLLER_COMMAND_BASE_ADDR,
               sep_spi_cmd_word(SPI_CMD_DIR_TX, total_bytes, 0, SPI_CMD_SPEED_STD));
    } else {
        spi_wr(SEP_TOP_SPI_CONTROLLER_COMMAND_BASE_ADDR,
               sep_spi_cmd_word(SPI_CMD_DIR_TX, 4, 1, SPI_CMD_SPEED_STD));
        if (spi_wait_ready(TIMEOUT)) {
            sep_mbx_puts("FAIL: SPI not ready for the quad data segment\n");
            return 1;
        }
        spi_wr(SEP_TOP_SPI_CONTROLLER_COMMAND_BASE_ADDR,
               sep_spi_cmd_word(SPI_CMD_DIR_TX, nwords * 4u, 0, SPI_CMD_SPEED_QUAD));
    }
    dma_arm_tx(SRC_BASE, total_bytes);

    // --- CHK-DMA-DONE: the handshake transfer completes without error ---
    // Done must still read set on a second read after the poll, so a read does
    // not clear it and it does not drop by itself, and must then clear on
    // write-one. Chunk-done is raised only for multi-chunk memory-to-memory
    // transfers, so it is not checked here; dma_basic_test covers it.
    uint32_t st = 0;
    int t = DMA_POLL_LIM;
    while (t-- > 0) {
        st = sep_dma_rd(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
        if (st & (SECURE_DMA__STATUS__DONE_bm | SECURE_DMA__STATUS__ERROR_bm)) break;
    }
    if (!(st & SECURE_DMA__STATUS__DONE_bm) || (st & SECURE_DMA__STATUS__ERROR_bm) ||
        sep_dma_rd(SEP_TOP_SECURE_DMA_ERROR_CODE_BASE_ADDR) != 0) {
        sep_mbx_puts("FAIL: CHK-DMA-DONE status=");
        sep_mbx_puthex(st);
        sep_mbx_putc('\n');
        errors++;
    } else {
        uint32_t pre = sep_dma_rd(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
        if (!(pre & SECURE_DMA__STATUS__DONE_bm)) {
            sep_mbx_puts("FAIL: CHK-DMA-DONE DMA DONE not sticky before W1C pre=");
            sep_mbx_puthex(pre);
            sep_mbx_putc('\n');
            errors++;
        } else {
            sep_dma_wr(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR,
                       SECURE_DMA__STATUS__DONE_bm | SECURE_DMA__STATUS__CHUNK_DONE_bm);
            __asm__ volatile("fence" ::: "memory");
            uint32_t post = sep_dma_rd(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
            if (post & (SECURE_DMA__STATUS__DONE_bm | SECURE_DMA__STATUS__CHUNK_DONE_bm)) {
                sep_mbx_puts("FAIL: CHK-DMA-DONE DMA STATUS RW1C did not read back clear post=");
                sep_mbx_puthex(post);
                sep_mbx_putc('\n');
                errors++;
            } else {
                sep_mbx_puts("CHK-DMA-DONE PASS: done held after the poll, RW1C reads back "
                             "clear pre=");
                sep_mbx_puthex(pre);
                sep_mbx_puts(" post=");
                sep_mbx_puthex(post);
                sep_mbx_puts(" (handshake mode: chunk_done is not a handshake status)\n");
            }
        }
    }

    // --- CHK-SPI-IDLE: SPI drains and reports no error ---
    int idle_ok = spi_wait_idle_cycles(SPI_IDLE_CYCLES) == 0;
    if (!idle_ok) {
        sep_mbx_puts("FAIL: CHK-SPI-IDLE STATUS.ACTIVE still 1 after SPI_IDLE_CYCLES\n");
        g_spi_stuck = 1;
        return errors + 1;
    }
    uint32_t serr = spi_rd(SEP_TOP_SPI_CONTROLLER_ERROR_STATUS_BASE_ADDR);
    if (serr != 0) {
        sep_mbx_puts("FAIL: CHK-SPI-IDLE ERROR_STATUS=");
        sep_mbx_puthex(serr);
        sep_mbx_putc('\n');
        errors++;
    } else if (idle_ok) {
        sep_mbx_puts("CHK-SPI-IDLE PASS: OT SPI idle + ERROR_STATUS==0\n");
    }

    // --- Precondition, not a checker: the flash finishes the program ---
    // The flash model is always ready, so this wait fails only when the flash
    // does not respond.
    if (flash_wait_wip_clear()) {
        errors++;
        return errors;
    }

    // --- CHK-DMA-TX: read the flash back -> it equals the DMA-fed data ---
    if (sep_spi_flash_read(SEP_SPI_OP_READ, addr, rd, nwords)) {
        sep_mbx_puts("FAIL: flash READ timeout\n");
        return errors + 1;
    }
    int data_ok = 1, any_nonerased = 0;
    for (uint32_t i = 0; i < nwords; i++) {
        // A flash that was never programmed reads erased, so an erased readback
        // must fail even where the compare alone would pass.
        if (rd[i] != 0xFFFFFFFFu) any_nonerased = 1;
        if (rd[i] != data[i]) {
            sep_mbx_puts("FAIL: CHK-DMA-TX word ");
            sep_mbx_puthex(i);
            sep_mbx_puts(" got ");
            sep_mbx_puthex(rd[i]);
            sep_mbx_puts(" exp ");
            sep_mbx_puthex(data[i]);
            sep_mbx_putc('\n');
            errors++;
            data_ok = 0;
        }
    }
    if (data_ok) {
        sep_mbx_puts("CHK-DMA-TX PASS: flash content == SRAM source "
                     "(SRAM->DMA->TXFIFO->flash) op=");
        sep_mbx_puthex(opcode);
        sep_mbx_puts(" width=x");
        sep_mbx_putc((char)('0' + lanes));
        sep_mbx_puts(" bytes=");
        sep_mbx_puthex(nwords * 4u);
        sep_mbx_putc('\n');
    }
    // --- CHK-NONVAC: the flash returned real content, not erased 0xFF ---
    if (data_ok && any_nonerased) {
        sep_mbx_puts("CHK-NONVAC PASS: programmed data differs from erased 0xFF\n");
    } else if (!any_nonerased) {
        sep_mbx_puts("FAIL: CHK-NONVAC flash readback was all-0xFF; the page "
                     "reads erased, so the content compare is vacuous\n");
        errors++;
    }

    return errors;
}

// CHK-ERR-OVERFLOW: one TX FIFO write past full must latch only the overflow
// error. The watermark-paced DMA never reaches this edge, so nothing else in the
// test proves the flow control exists. A latched error holds the host until
// software clears it, so this check runs last and ends with a software reset,
// an error clear and a real flash transfer.
#define TXFULL_WRITE_LIM 256

static int chk_err_overflow(void) {
    int err = 0;

    // No command is outstanding, so nothing drains the FIFO: fill it until the
    // host reports full.
    uint32_t writes = 0;
    while (writes < TXFULL_WRITE_LIM &&
           !(spi_rd(SEP_TOP_SPI_CONTROLLER_STATUS_BASE_ADDR) & SPI_CONTROLLER__STATUS__TXFULL_bm)) {
        spi_wr(SEP_TOP_SPI_CONTROLLER_TXDATA_BASE_ADDR(0), 0xE0000000u + writes);
        writes++;
    }
    if (writes >= TXFULL_WRITE_LIM) {
        sep_mbx_puts("FAIL: CHK-ERR-OVERFLOW STATUS.TXFULL never asserted after ");
        sep_mbx_puthex(writes);
        sep_mbx_puts(" TXDATA writes\n");
        return err + 1;
    }
    // At STATUS.TXFULL every write so far fit in the FIFO, so the overflow
    // error must still be clear: a host that latches it one write early fails.
    uint32_t es_full = spi_rd(SEP_TOP_SPI_CONTROLLER_ERROR_STATUS_BASE_ADDR);
    sep_mbx_puts("CHK-ERR-OVERFLOW TXFULL after writes=");
    sep_mbx_puthex(writes);
    sep_mbx_puts(" ERROR_STATUS at TXFULL=");
    sep_mbx_puthex(es_full);
    sep_mbx_putc('\n');
    if (es_full & SPI_CONTROLLER__ERROR_STATUS__OVERFLOW_bm) {
        sep_mbx_puts("FAIL: CHK-ERR-OVERFLOW ERROR_STATUS.OVERFLOW set at TXFULL, before "
                     "any write past full\n");
        err++;
    }

    // The error status is clean here (CHK-SPI-IDLE checked it per case), so the
    // one write past full is the only thing that can set a bit.
    spi_wr(SEP_TOP_SPI_CONTROLLER_TXDATA_BASE_ADDR(0), 0xE0FFFFFFu);
    uint32_t es = spi_rd(SEP_TOP_SPI_CONTROLLER_ERROR_STATUS_BASE_ADDR);
    if (es != SPI_CONTROLLER__ERROR_STATUS__OVERFLOW_bm) {
        sep_mbx_puts("FAIL: CHK-ERR-OVERFLOW ERROR_STATUS=");
        sep_mbx_puthex(es);
        sep_mbx_puts(" exp ");
        sep_mbx_puthex(SPI_CONTROLLER__ERROR_STATUS__OVERFLOW_bm);
        sep_mbx_putc('\n');
        err++;
    }

    // Recovery: the host must not leave software reset until both FIFOs report
    // empty; then clear the error latch.
    const uint32_t empty = SPI_CONTROLLER__STATUS__TXEMPTY_bm | SPI_CONTROLLER__STATUS__RXEMPTY_bm;
    uint32_t ctrl = spi_rd(SEP_TOP_SPI_CONTROLLER_CONTROL_BASE_ADDR);
    spi_wr(SEP_TOP_SPI_CONTROLLER_CONTROL_BASE_ADDR, ctrl | SPI_CONTROLLER__CONTROL__SW_RST_bm);
    uint32_t rst_st = 0;
    int rst_t = TIMEOUT;
    while (rst_t-- > 0) {
        rst_st = spi_rd(SEP_TOP_SPI_CONTROLLER_STATUS_BASE_ADDR);
        if ((rst_st & empty) == empty) break;
    }
    if ((rst_st & empty) != empty) {
        sep_mbx_puts("FAIL: CHK-ERR-OVERFLOW SW_RST held but STATUS.TXEMPTY/RXEMPTY "
                     "never both set, STATUS=");
        sep_mbx_puthex(rst_st);
        sep_mbx_putc('\n');
        err++;
    }
    spi_wr(SEP_TOP_SPI_CONTROLLER_CONTROL_BASE_ADDR, ctrl & ~SPI_CONTROLLER__CONTROL__SW_RST_bm);
    spi_wr(SEP_TOP_SPI_CONTROLLER_ERROR_STATUS_BASE_ADDR, 0xFFFFFFFFu);
    uint32_t residual = spi_rd(SEP_TOP_SPI_CONTROLLER_ERROR_STATUS_BASE_ADDR);
    if (residual != 0) {
        sep_mbx_puts("FAIL: CHK-ERR-OVERFLOW ERROR_STATUS did not W1C-clear, residual=");
        sep_mbx_puthex(residual);
        sep_mbx_putc('\n');
        err++;
    }

    // A released host completes a real status read; a host still held returns
    // nothing and the status read fails.
    uint8_t sr = 0;
    if (sep_spi_flash_rdsr(&sr)) {
        sep_mbx_puts("FAIL: CHK-ERR-OVERFLOW RDSR failed after recovery; the "
                     "host did not resume\n");
        err++;
    }
    if (err == 0) {
        sep_mbx_puts("CHK-ERR-OVERFLOW PASS: OVERFLOW clear at STATUS.TXFULL, a TXDATA "
                     "write past full latched only ERROR_STATUS.OVERFLOW, W1C released "
                     "it, and the host ran a flash RDSR again\n");
    }
    return err;
}

int main(void) {
    int errors = 0;

    /* Staging offset must stay inside the generated SEP SRAM aperture. */
    if (SRC_STAGING_OFF + ((1u + MAX_WORDS) * 4u) > (uint32_t)SEP_TOP_SEP_SRAM_SIZE) {
        sep_mbx_puts("FAIL: SRC staging offset outside SEP SRAM\n");
        return 1;
    }

    sep_outbound_filter_init();
    sep_mbx_puts("SEP SPI OT DMA TX test\n");

    if (g_spi3_params[0] != SPI3_PARAM_MAGIC) {
        sep_mbx_puts("FAIL: bad param magic\n");
        return 1;
    }
    uint32_t ncases = g_spi3_params[1];
    if (ncases < 1 || ncases > MAX_CASES) {
        sep_mbx_puts("FAIL: bad case count\n");
        return 1;
    }
    sep_mbx_puts("RAND-REP cases=");
    sep_mbx_puthex(ncases);
    sep_mbx_putc('\n');

    spi_init();
    // Check the trigger source once before the transfer sweep relies on it.
    errors += chk_trigger();

    for (uint32_t c = 0; c < ncases; c++) {
        uint32_t base = 2u + c * PARAM_STRIDE;
        uint32_t addr = g_spi3_params[base];
        uint32_t nwords = g_spi3_params[base + 1u];
        uint32_t opcode = g_spi3_params[base + 2u];
        volatile uint32_t *data = &g_spi3_params[base + 3u];
        errors += run_case(c, addr, opcode, data, nwords);
        if (g_spi_stuck) {
            return errors;
        }
    }

    // Last: the TX-FIFO flow-control error edge the paced DMA never reaches.
    errors += chk_err_overflow();

    if (errors == 0) {
        sep_mbx_puts("PASS: OT SPI DMA-TX program/readback all OK\n");
    }
    return errors;
}
