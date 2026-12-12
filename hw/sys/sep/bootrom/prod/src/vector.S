/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/* OCAH SEP Boot ROM reset entry: warm-reset dispatch, cold-boot init, rom_main,
 * then the stack-top check and the call of the BL1 hand-off.
 * Code runs from Boot ROM (0x10040000); data and stack live in DCCM (0xC0040000).
 * Reports only through cold_scratch and opens no outbound window. RV32IM, no RVC.
 */

    .option norvc
    .section .text.init, "ax", @progbits
    .globl _start
    .type  _start, @function

#include "errors.h"
#include "sep_addr.h"
#include "sep_smc_map.h"
#include "filter_ctrl_addr.h"
#include "errors.h"

#ifndef SEP_BL0
#error "vector.S encodes BL0 status words; build it with -DSEP_BL0"
#endif

/* No mailbox stores: a bus error on a reset or halt path raises NMI and loops. */
.equ SEP_COLD_SCRATCH_1, SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR(1)

/* DCCM base from EL2 snapshot: sadr=0xC0040000, size=128KiB → top=0xC0060000.
 * (Actual stack pointer uses __stack_top from the linker script.) */
.equ DCCM_BASE,      0xC0040000
.equ DCCM_STACK_TOP, 0xC0060000

#ifndef DCCM_SCRUB_BYTES
#define DCCM_SCRUB_BYTES 0x20000   /* 128KiB = full DCCM (snapshot dccm_size) */
#endif

#ifndef PMP_ENABLE
#define PMP_ENABLE 1
#endif

/* Warm-handler slot: SEP COLD scratch 7.
 *
 * The COLD bank, because the value has to survive the warm/watchdog reset it is
 * dispatching from: cold scratch reads 0 on a cold reset and retains across a
 * warm one. The WARM bank does not retain -- its arst_n is
 * sep_reset_n & wdt_rst_ni -- so a watchdog reset would clear the very register
 * the handler address was parked in.
 */
.equ SEP_COLD_SCRATCH_7, SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR(7)
.equ SEP_COLD_SCRATCH_0, SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR(0)

/* Reset-entry checks on the cold path. A CPU-only reset leaves the inbound
 * filter, the secure DMA and SEP_NMI_VEC as the previous stage left them, so
 * cold_boot takes them over before it uses the stack. */
.equ DMA_STATUS_ADDR,      SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR
.equ DMA_CONTROL_ADDR,     SEP_TOP_SECURE_DMA_CONTROL_BASE_ADDR
.equ INBOUND_RULE_BASE,    SEP_TOP_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_BASE_ADDR(0) + FILTER_CTRL_FILTER_CONFIG_BASE_ADDR
.equ INBOUND_RULE_STRIDE,  SEP_TOP_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_STRIDE
.equ NMI_VEC_ADDR,         SEP_TOP_SEP_CPU_CTRL_SEP_NMI_VEC_BASE_ADDR
.equ NMI_VEC_LOCK_ADDR,    SEP_TOP_SEP_CPU_CTRL_SEP_NMI_VEC_LOCK_BASE_ADDR
.equ RESET_CHECK_ERROR,    STATUS_ENCODE(STATUS_TYPE_ERROR, 0)
/* dma_quiesce's only success value: a skipped instruction cannot produce it. */
.equ DMA_QUIESCED,         0x5AA5A55A
.equ INBOUND_RULE_END,     INBOUND_RULE_BASE + INBOUND_RULE_COUNT * INBOUND_RULE_STRIDE

.if INBOUND_RULE_COUNT != SEP_TOP_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_NUM
.error "INBOUND_RULE_COUNT does not match the inbound filter's rule count"
.endif

/* ICCM address range for warm handler jump validation.
 *
 * ICCM, not SRAM: the spec requires a "valid ICCM address"
 * (sep-boot-flow.puml). A range of [SEP_SRAM_BASE, SEP_BOOT_ROM_BASE) is a
 * different memory entirely -- and a comment claiming "must be within ICCM" while
 * the constants said SRAM, so the code and its own documentation disagreed. */
.equ WARM_HANDLER_ICCM_BASE,   SEP_TOP_SEP_ICCM_BASE_ADDR
.equ WARM_HANDLER_ICCM_END,    SEP_TOP_SEP_ICCM_BASE_ADDR + SEP_TOP_SEP_ICCM_SIZE
.equ WARM_HANDLER_SRAM_BASE,   SEP_TOP_SEP_SRAM_BASE_ADDR
.equ WARM_HANDLER_SRAM_END,    SEP_TOP_SEP_SRAM_BASE_ADDR + SEP_TOP_SEP_SRAM_SIZE

/* MEM_REPAIR boot gate. */
.equ SMC_DFX_CTRL_STATUS_SMU,  SEP_SMC_GLOBAL_BASE + SMC_DFX_CTRL_STATUS_SMU_OFFSET
/* Index 10 is the agreed MBIST/MEM_REPAIR failure slot, read back by the
 * debugger and by DV. */
.equ SMC_SCRATCH_MBIST_FAIL,   SEP_SMC_GLOBAL_BASE + SMC_SCRATCH_OFFSET(10)

/* DFX_CTRL_STATUS_SMU fields (dfx_ctrl_status.rdl). All six are sticky-1,
 * software-read-only, and written by the external DFT controller. */
.equ DFT_MEM_REPAIR_SUCCESS,   (1 << 1)
.equ DFT_MBIST_DONE,           (1 << 4)
.equ DFT_MBIST_PASS,           (1 << 8)
.equ DFT_MBIST_ABORT,          (1 << 12)

.equ SMC_STRAPS_LO,            SEP_SMC_GLOBAL_BASE + SMC_STRAPS_LO_OFFSET
.equ SMC_STRAPS_HI,            SEP_SMC_GLOBAL_BASE + SMC_STRAPS_HI_OFFSET
/* BYPASS_SRAM_REPAIR, GPIO pin 13 -> STRAPS_LO[13]. It drives
 * skip_mem_repair_o, so repair NEVER RAN.
 *
 * The status bits then do not report on any repair that happened -- but do NOT
 * assume they read back 0. OCAH-MAS 16.1.7 says that when skip_mem_repair_o is
 * asserted the external repair logic "should skip operations and immediately
 * assert completion status", without saying which of done/success it asserts. A
 * bypassed part may therefore present done=1,success=0 (completion asserted,
 * nothing repaired) just as plausibly as done=1,success=1. In the first case,
 * reading success here would halt a legitimately strapped part. Skipping the arm
 * is the correct response under either reading, which is why this arm skips
 * outright rather than treating some particular value as a failure to excuse. */
.equ STRAP_BYPASS_SRAM_REPAIR,  (1 << 13)
/* MBIST_BYPASS, GPIO pin 54 -> STRAPS_HI[22] (54 - 32): "Ignore results of
 * Power-On MBIST for boot". Do not merge the two bypass arms: MBIST still RUNS
 * under this strap, so mbist_done sets normally and only the verdict is
 * discarded, whereas BYPASS_SRAM_REPAIR stops repair happening at all. */
.equ STRAP_MBIST_BYPASS_HI,     (1 << 22)

/* Bound on the wait for mbist_done. PLACEHOLDER, NOT CALIBRATED -- no expected
 * MBIST duration was available when this was written.
 *
 * COUNT AXI TRANSACTIONS, NOT INSTRUCTIONS. Each iteration performs one read of
 * a register on the far side of the SMC fabric, so the cost per iteration is a
 * bus round trip -- tens of cycles -- not the handful of instructions the loop
 * body looks like. An earlier draft used 1000000 on the assumption that this was
 * a cheap counting loop; at roughly 30 cycles per round trip that is ~30M cycles,
 * which is about 0.3 s of silicon boot latency and, worse, several HOURS of
 * simulation for a single timeout (a whole passing boot is ~1.6M clocks).
 *
 * 10000 bounds the worst case to roughly 300K cycles, about 3 ms at 100 MHz and a
 * fraction of a boot in simulation. It runs on REFCLK, the PLL not being up yet,
 * so it has no fixed wall-clock meaning either way.
 *
 * Replace with a measured MBIST duration plus margin when one exists. A timeout
 * is treated as a failure, so too small a value could stop a healthy part -- but
 * note the hardware releases the SEP CPU only after repair, and MBIST is expected
 * to be complete or nearly so by then, which is why a large margin is not needed.
 */
.equ MBIST_DONE_WAIT_ITERS,    10000

_start:
    /* Multi-hart safety: only hart0 proceeds (others park). */
    csrr    t0, mhartid
    bnez    t0, secondary_hart

    /* Set a trap vector before the first MMIO access. It has to be the
     * stack-free one: sp is not established until cold_boot, and trap_vector
     * pushes ra, so a trap taken here would store through a garbage sp --
     * likely outside DCCM, which is a bus error, which is an NMI, which is a
     * double fault. cold_boot re-points mtvec once sp exists. */
    la      t0, trap_vector_early
    csrw    mtvec, t0

    /* Configure VeeR EL2 MRAC before warm reset check so that the
     * cold_scratch read at 0x1080xxxx (region 1) gets correct
     * memory attributes (side-effect, non-cacheable). Cold, not warm: the
     * handler slot moved to COLD scratch 7, see the block above SEP_COLD_SCRATCH_7.
     * Both banks sit in region 1, so the MRAC value itself is unchanged. */
    li      t0, 0xAAAAAAA8
    csrw    0x7C0, t0

    /* ── [S01]: Warm reset detection ──────────────────────────────────
     * BL1 parks its re-entry address in cold_scratch[7] before arming the WDT. 0 -> cold boot;
     * in ICCM or (if allowed) SRAM -> poison the slot with -1 and jump; else hang. Runs before any DCCM
     * access so BL1 state survives.
     */
    li      t0, SEP_COLD_SCRATCH_7
    lw      t1, 0(t0)              /* t1 = warm handler address */
    beqz    t1, cold_boot          /* zero → cold boot */

    /* Range check: the handler must sit where BL1 may execute from, and per
     * SEP-ROM-MAN-060 that is EITHER SEP SRAM or ICCM -- placement follows the
     * manifest's TOC entry, so accepting only one region would reject a
     * legitimate handler for the other. SRAM base is below ICCM base, so the
     * ICCM window is tested first and anything below it falls through to SRAM. */
    li      t2, WARM_HANDLER_ICCM_BASE
    bltu    t1, t2, .Lwarm_try_sram /* below ICCM → maybe SRAM */
    li      t2, WARM_HANDLER_ICCM_END
    bltu    t1, t2, .Lwarm_range_ok /* inside ICCM → valid */
    j       warm_reset_hang         /* at/above ICCM end → invalid → hang */
.Lwarm_try_sram:
#if BL1_SRAM_EXEC_ENABLE
    /* SRAM execution is permitted in this build, so a handler there is valid.
     * This must track rom_handoff.c's cold-path policy exactly: accepting a
     * warm handler in a region the cold path would refuse to boot would let a
     * warm reset re-enter code the ROM would never have launched. */
    li      t2, WARM_HANDLER_SRAM_BASE
    bltu    t1, t2, warm_reset_hang /* below SRAM → invalid → hang */
    li      t2, WARM_HANDLER_SRAM_END
    bgeu    t1, t2, warm_reset_hang /* at/above SRAM end → invalid → hang */
#else
    /* ICCM-only build: anything outside ICCM is invalid, SRAM included. */
    j       warm_reset_hang
#endif
.Lwarm_range_ok:

    /* Valid warm handler found.  Announce the decision BEFORE transferring
     * control: once we jr, the ROM never runs again, so this store is the only
     * record that the ROM took the warm path rather than falling into cold_boot.
     * STATUS_ENCODE(STATUS_TYPE_INFO, SEP_MSG_WARM_RESET_JUMP)
     * = (0x01 << 24) | (0x01 << 16) | 0x68 = 0x01010068
     * Written with t3/t4 so t1 (handler address) stays live for the jump. */
    li      t3, SEP_COLD_SCRATCH_1
    li      t4, 0x01010068
    sw      t4, 0(t3)

    /* Poison the slot with -1, which the range check rejects: a reset before
     * BL1 re-arms it hangs in warm_reset_hang rather than re-entering a stale
     * handler or cold booting over the state BL1 left. */
    li      t3, SEP_COLD_SCRATCH_7
    li      t4, -1
    sw      t4, 0(t3)

    /* Jump to warm reset handler. BL1 sets up its own sp/mtvec/PMP as needed. */
    jr      t1

    /* Invalid warm handler address — hang.
     * Do not fall through to cold boot; an invalid handler pointer
     * may indicate corruption or attack.
     * STATUS_ENCODE(STATUS_TYPE_ERROR, SEP_MSG_WARM_RESET_HANG)
     * = (0x0f << 24) | (0x01 << 16) | 0x69 = 0x0f010069
     * Stored once, outside the spin loop: a hang with no status left the
     * two arms indistinguishable from the outside (both are just a stopped
     * core), so this is what makes the reject observable.
     * A FAIL verdict on cold_scratch[0] means an earlier run halted with its
     * own code on cold_scratch[1]; that code is kept. */
warm_reset_hang:
    li      t0, SEP_COLD_SCRATCH_0
    lw      t1, 0(t0)
    li      t2, 0xDEADBEEF
    beq     t1, t2, 3f
    li      t0, SEP_COLD_SCRATCH_1
    li      t1, 0x0f010069
    sw      t1, 0(t0)
3:  wfi
    j       3b
    /* ── end warm reset ─────────────────────────────────────────── */

cold_boot:
    /* Status: entered _start (hart0) → scratch[1]
     * STATUS_ENCODE(STATUS_TYPE_DEBUG, SEP_MSG_BOOTROM_START)
     * = (0x80 << 24) | (0x01 << 16) | 0x44 = 0x80010044 */
    li      t0, SEP_COLD_SCRATCH_1
    li      t1, 0x80010044
    sw      t1, 0(t0)

    /* Disable interrupts during early init (defensive). */
    csrw    mie, zero
    csrci   mstatus, 0x8        /* clear MIE */

    /* PMP init:
     * Bind the cold-boot allowlist to M-mode with Smepmp. RLB must be set
     * before the first locked rule; MMWP is set only after every rule has
     * been programmed and read back.
     *
     * - PMP_ENABLE=0: skip PMP programming
     *
     * Regions:
     * - entry0: Boot ROM  0x1004_0000 .. 0x1004_FFFF (64KiB)  : R-X
     * - entry1: DCCM      0xC004_0000 .. 0xC005_FFFF (128KiB) : RW-
     * - entry2: unused
     * - entry3: SRAM      0x1000_0000 .. 0x1003_FFFF (256KiB) : RW-
     * - entry4: Periph    0x1080_0000 .. 0x10BF_FFFF (4MiB)   : RW-
     * - entry5: ICCM      0xC000_0000 .. 0xC003_FFFF (256KiB) : RW-
     * - entry6: SMC       0x4000_0000 .. 0x407F_FFFF (8MiB)   : RW-
     */
#if PMP_ENABLE
    /* Permit rewriting locked rules at hand-off. This write must precede L=1. */
    li      t0, 0x4
    csrw    0x747, t0                 /* mseccfg.RLB */

    /* NAPOT: pmpaddr = (base >> 2) | ((size >> 3) - 1). */
    li      t0, 0x04011fff             /* Boot ROM: 64KiB @ 0x1004_0000 */
    csrw    pmpaddr0, t0
    li      t0, 0x30013fff
    csrw    pmpaddr1, t0               /* DCCM: 128KiB @ 0xC004_0000 */
    li      t0, 0x04007fff
    csrw    pmpaddr3, t0               /* SEP SRAM: 256KiB @ 0x1000_0000 */
    li      t0, 0x0427ffff
    csrw    pmpaddr4, t0               /* Peripherals: 4MiB @ 0x1080_0000 */
    li      t0, 0x30007fff
    csrw    pmpaddr5, t0               /* ICCM: 256KiB @ 0xC000_0000 */
    li      t0, 0x100fffff
    csrw    pmpaddr6, t0               /* SMC boot aperture: 8MiB @ 0x4000_0000 */

    /* pmpcfg0 bytes: [entry3][entry2][entry1][entry0]
     * - NAPOT=0x18; R=0x1; W=0x2; X=0x4; L=0x80
     * - entry0 ROM  R-X: 0x18|0x05 = 0x1D
     * - entry1 DCCM RW-: 0x18|0x03 = 0x1B
     * - entry2 unused:   0x00
     * - entry3 SRAM RW-: 0x18|0x03 = 0x1B
     */
    li      t0, 0x9b009b9d
    csrw    pmpcfg0, t0
    csrr    t1, pmpcfg0
    bne     t0, t1, pmp_fail_hang

    /* pmpcfg1 bytes: [entry7][entry6][entry5][entry4]
     * - entry4 Periph RW-: 0x18|0x03 = 0x1B
     * - entry5 ICCM   RW-: 0x18|0x03 = 0x1B
     * - entry6 SMC    RW-: 0x18|0x03 = 0x1B
     * - entry7: unused (0x00)
     */
    li      t0, 0x009b9b9b
    csrw    pmpcfg1, t0
    csrr    t1, pmpcfg1
    bne     t0, t1, pmp_fail_hang

    /* Deny every unmatched M-mode access while retaining RLB for hand-off. */
    li      t0, 0x6
    csrw    0x747, t0                 /* mseccfg.RLB | mseccfg.MMWP */
    csrr    t1, 0x747
    bne     t0, t1, pmp_fail_hang

    /* Status: PMP configured → scratch[1]
     * STATUS_ENCODE(STATUS_TYPE_DEBUG, SEP_MSG_BOOTROM_PRESTART_DONE)
     * = (0x80 << 24) | (0x01 << 16) | 0x56 = 0x80010056 */
    li      t0, SEP_COLD_SCRATCH_1
    li      t1, 0x80010056
    sw      t1, 0(t0)
#endif /* PMP_ENABLE */

    /* The PMP fences come before the reset-entry checks: from here on only the
     * Boot ROM is executable, so an NMI or trap that the state a previous stage
     * left could redirect lands in an instruction access fault, not in code
     * outside the ROM. */

    /* ── Reset-entry checks ─────────────────────────────────────────────
     * Nothing before `la sp` below reads or writes DCCM, and every failure
     * halts through reset_check_halt with the code in a0. In order:
     *   0. own SEP_NMI_VEC: halt if it is locked, else point it at
     *      rom_nmi_halt and read it back;
     *   1. quiesce the DMA;
     *   2. close every enabled, unlocked inbound rule; note the first
     *      enabled, locked one;
     *   3. quiesce the DMA again: nothing outside the CPU can start a write
     *      to a rule or the vector after this;
     *   4. verify every rule closed and the vector still the ROM's;
     *   5. poison cold_scratch[7].
     * A watchdog reset during steps 0-4 finds the slot still 0 and repeats
     * them. Each check makes success the taken branch, so a skipped branch
     * falls into the halt. */

    /* Step 0. A write to a locked vector has no documented bus response, and
     * an error response would raise an NMI through the inherited vector, so a
     * locked vector halts without a write. From the store below on, an NMI
     * halts in rom_nmi_halt. */
nmi_vec_take:
    li      t0, NMI_VEC_LOCK_ADDR
    lw      t1, 0(t0)
    lw      t2, 0(t0)
    or      t1, t1, t2
    andi    t1, t1, (1 << SEP_NMI_VEC_LOCK_BIT)
    beqz    t1, .Lnmi_vec_unlocked
    j       .Lnmi_vec_fail
.Lnmi_vec_unlocked:
    li      t0, NMI_VEC_ADDR
    la      t1, rom_nmi_halt
    sw      t1, 0(t0)
    lw      t2, 0(t0)
    lw      t3, 0(t0)
    beq     t2, t1, .Lnmi_vec_read1_ok
    j       .Lnmi_vec_fail
.Lnmi_vec_read1_ok:
    beq     t3, t1, .Lnmi_vec_owned
.Lnmi_vec_fail:
    li      a0, ROM_ERR_NMI_VECTOR_UNVERIFIED_CODE
    j       reset_check_halt
.Lnmi_vec_owned:

    /* Step 1. */
    li      a0, 0
    jal     dma_quiesce
    li      t0, DMA_QUIESCED
    beq     a0, t0, .Ldma_quiesced
    li      a0, ROM_ERR_DMA_ABORT_TIMEOUT_CODE
    j       reset_check_halt
.Ldma_quiesced:

    /* Step 2. Reads run twice and are OR'ed, so one read that misses an
     * enable or a lock cannot skip a rule or cause a write that DECERRs.
     * s0 = rule address, s1 = rules left, s2 = first locked index, s3 = index. */
inbound_rules_close:
    li      s0, INBOUND_RULE_BASE
    li      s1, INBOUND_RULE_COUNT
    li      s2, ROM_ERR_INBOUND_RULE_INDEX_NONE
    li      s3, 0
.Lclose_rule:
    lw      t0, 0(s0)
    lw      t1, 0(s0)
    or      t0, t0, t1
    andi    t0, t0, (1 << FILTER_CONFIG_ENTRY_ENABLED_BIT)
    beqz    t0, .Lclose_next
    lw      t0, 4(s0)
    lw      t1, 4(s0)
    or      t0, t0, t1
    srli    t0, t0, FILTER_CONFIG_LOCKED_HI_BIT
    beqz    t0, .Lclose_write
    li      t1, ROM_ERR_INBOUND_RULE_INDEX_NONE
    bne     s2, t1, .Lclose_next
    mv      s2, s3
    j       .Lclose_next
.Lclose_write:
    /* Clears the enable and both permissions. */
    sw      zero, 0(s0)
.Lclose_next:
    addi    s0, s0, INBOUND_RULE_STRIDE
    addi    s3, s3, 1
    addi    s1, s1, -1
    bnez    s1, .Lclose_rule

    /* Step 3. */
dma_requiesce:
    li      a0, 0
    jal     dma_quiesce
    li      t0, DMA_QUIESCED
    beq     a0, t0, .Ldma_requiesced
    li      a0, ROM_ERR_DMA_REABORT_TIMEOUT_CODE
    j       reset_check_halt
.Ldma_requiesced:

    /* Step 4. A rule counts as closed only when both reads show it disabled.
     * s4 = closed rules, s5 = iterations, s6 = first rule not closed. The
     * two counts are compared against separately loaded constants. */
inbound_rules_verify:
    li      s0, INBOUND_RULE_BASE
    li      s1, INBOUND_RULE_COUNT
    li      s3, 0
    li      s4, 0
    li      s5, 0
    li      s6, ROM_ERR_INBOUND_RULE_INDEX_NONE
.Lverify_rule:
    lw      t0, 0(s0)
    lw      t1, 0(s0)
    or      t0, t0, t1
    andi    t0, t0, (1 << FILTER_CONFIG_ENTRY_ENABLED_BIT)
    beqz    t0, .Lverify_closed
    li      t1, ROM_ERR_INBOUND_RULE_INDEX_NONE
    bne     s6, t1, .Lverify_next
    mv      s6, s3
    j       .Lverify_next
.Lverify_closed:
    addi    s4, s4, 1
.Lverify_next:
    addi    s5, s5, 1
    addi    s0, s0, INBOUND_RULE_STRIDE
    addi    s3, s3, 1
    addi    s1, s1, -1
    bnez    s1, .Lverify_rule

    li      t0, ROM_ERR_INBOUND_RULE_INDEX_NONE
    beq     s2, t0, .Lverify_none_locked
    li      a0, ROM_ERR_INBOUND_RULE_LOCKED_BASE
    or      a0, a0, s2
    j       reset_check_halt
.Lverify_none_locked:
    beq     s6, t0, .Lverify_none_open
    li      a0, ROM_ERR_INBOUND_RULE_STUCK_BASE
    or      a0, a0, s6
    j       reset_check_halt
.Lverify_none_open:
    li      t0, INBOUND_RULE_COUNT
    beq     s4, t0, .Lverify_closed_count_ok
    j       .Lverify_count_fail
.Lverify_closed_count_ok:
    li      t1, INBOUND_RULE_COUNT
    beq     s5, t1, .Lverify_iters_ok
    j       .Lverify_count_fail
.Lverify_iters_ok:
    /* The pointer, not only the counts, must have walked all 16 rules. */
    li      t1, INBOUND_RULE_END
    beq     s0, t1, .Lverify_rules_ok
.Lverify_count_fail:
    li      a0, ROM_ERR_INBOUND_RULE_STUCK_BASE | ROM_ERR_INBOUND_RULE_INDEX_NONE
    j       reset_check_halt
.Lverify_rules_ok:
    /* A DMA still running at step 0 could have rewritten the vector before
     * step 1 drained it. */
    li      t0, NMI_VEC_ADDR
    la      t3, rom_nmi_halt
    lw      t1, 0(t0)
    lw      t2, 0(t0)
    beq     t1, t3, .Lverify_vec_read1_ok
    j       .Lverify_vec_fail
.Lverify_vec_read1_ok:
    beq     t2, t3, .Lverify_vec_ok
    j       .Lverify_vec_fail
.Lverify_vec_ok:
    li      t0, NMI_VEC_LOCK_ADDR
    lw      t1, 0(t0)
    lw      t2, 0(t0)
    or      t1, t1, t2
    andi    t1, t1, (1 << SEP_NMI_VEC_LOCK_BIT)
    beqz    t1, .Lverify_dma_idle
.Lverify_vec_fail:
    li      a0, ROM_ERR_NMI_VECTOR_UNVERIFIED_CODE
    j       reset_check_halt
.Lverify_dma_idle:
    /* An inbound write accepted before step 2 closed its rule can still reach
     * CONTROL.GO after step 3 drained the engine. */
    li      t0, DMA_STATUS_ADDR
    li      t2, DMA_CONTROL_ADDR
    lw      t1, 0(t0)
    lw      t3, 0(t0)
    or      t1, t1, t3
    andi    t1, t1, (1 << DMA_STATUS_BUSY_BIT)
    lw      t3, 0(t2)
    lw      t4, 0(t2)
    or      t3, t3, t4
    srli    t3, t3, DMA_CONTROL_GO_BIT
    or      t1, t1, t3
    beqz    t1, .Lreset_checks_done
    li      a0, ROM_ERR_DMA_REABORT_TIMEOUT_CODE
    j       reset_check_halt
.Lreset_checks_done:
    /* ABORTED is sticky: clear the one the drains left, so a later abort is
     * judged by its own flag. */
    li      t0, DMA_STATUS_ADDR
    li      t1, (1 << DMA_STATUS_ABORTED_BIT)
    sw      t1, 0(t0)

    /* Step 5. -1 fails the range check, so a later warm reset with no handler
     * armed hangs with SEP_MSG_WARM_RESET_HANG instead of taking the beqz
     * early-out and cold booting; for a repeating watchdog that would be a
     * boot loop with no diagnosable stop. It follows step 3 because the DMA
     * can write cold_scratch[7] until that step has drained it. */
    li      t0, SEP_COLD_SCRATCH_7
    li      t1, -1
    sw      t1, 0(t0)

    /* Set stack near top of DCCM (from linker script). */
    la      sp, __stack_top

    /* Set global pointer for small-data accesses (gp-relative). */
    la      gp, __global_pointer$

    /* sp exists now, so upgrade from the stack-free early vector to the one
     * that can call into C and print a decoded trap. */
    la      t0, trap_vector
    csrw    mtvec, t0

    /* ── MEM_REPAIR boot gate ─────────────────────────────────────────────
     *
     * On-chip SRAMs carry redundancy; MBIST finds faulty cells at reset and the
     * repair logic swaps in spares. DFX_CTRL_STATUS_SMU.mem_repair_success says
     * whether that worked. If it did not, the memories may return wrong data,
     * and the ROM's entire job is comparing digests and deciding what to trust:
     * a single flipped cell can make const_time_eq() agree, or corrupt a derived
     * key, with nothing reporting an error. So a check that ran and failed is
     * fatal; only the bypass straps skip a check.
     *
     * WHY IT SITS HERE, IN ASSEMBLY. This runs before the DCCM scrub below, so
     * before anything writes DCCM and before the C runtime exists. The check used
     * to live in C (rom_main.c, after straps, PLL, lifecycle and chip-ID), which
     * meant a repair failure let the ROM compute and store the lifecycle -- the
     * input that decides whether secure boot is enforced -- in memory whose
     * integrity had not been established. Worse, LC_STATE_TEST_DEV is 0x0, so a
     * corrupted lc_state biases toward the permissive answer.
     *
     * Three instructions of setup are all it takes: the SMC base is a
     * compile-time constant here, so no preparation is needed.
     */
    li      t0, SMC_DFX_CTRL_STATUS_SMU
    lw      t1, 0(t0)                       /* t1 = raw DFT status, kept live */

    /* ---- Arm 1: memory repair --------------------------------------------
     * Skipped entirely when BYPASS_SRAM_REPAIR is strapped: repair never ran, so
     * the status bits are not a report on it and must not be read as one. See
     * STRAP_BYPASS_SRAM_REPAIR above for why the bits cannot simply be assumed
     * to be 0 either (OCAH-MAS 16.1.7). */
    li      t0, SMC_STRAPS_LO
    lw      t5, 0(t0)
    li      t4, STRAP_BYPASS_SRAM_REPAIR    /* (1<<13) exceeds andi's 12-bit imm */
    and     t2, t5, t4
    bnez    t2, 1f                          /* repair bypassed -> do not check */

    andi    t2, t1, DFT_MEM_REPAIR_SUCCESS
    beqz    t2, dft_gate_failed             /* ran and failed */

1:  /* ---- Arm 2: MBIST ----------------------------------------------------
     * Required by sep-boot-flow.puml ("Check SMU MBIST results?"), which
     * the previous version of this gate did not implement at all.
     *
     * The wait is not defensive, it is required. OCAH-MAS releases the SEP CPU
     * "once memory repair is done or bypassed" -- repair only, MBIST is not
     * named -- while the SMC cluster waits for both. So MBIST may still be
     * running here, and reading mbist_pass without waiting would read a 0 that
     * means "not finished yet" and report it as a failure. */
    li      t0, SMC_STRAPS_HI
    lw      t5, 0(t0)
    li      t4, STRAP_MBIST_BYPASS_HI       /* (1<<22) exceeds andi's 12-bit imm */
    and     t2, t5, t4
    bnez    t2, 4f                          /* results to be ignored -> continue */

    /* Address and mask are loop invariants; hoisting them halves the work per
     * iteration. t0 and t4 must therefore survive the loop body, which only
     * writes t1, t2 and t3. */
    li      t0, SMC_DFX_CTRL_STATUS_SMU
    li      t4, DFT_MBIST_ABORT             /* (1<<12) exceeds andi's 12-bit imm */
    li      t3, MBIST_DONE_WAIT_ITERS
2:  lw      t1, 0(t0)                       /* refresh: sticky bits, so re-read */
    and     t2, t1, t4
    bnez    t2, dft_gate_failed             /* aborted -> verification incomplete */
    andi    t2, t1, DFT_MBIST_DONE
    bnez    t2, 3f                          /* done -> verdict is now valid */
    addi    t3, t3, -1
    bnez    t3, 2b
    j       dft_gate_failed                 /* timeout -> fail closed */

3:  andi    t2, t1, DFT_MBIST_PASS
    bnez    t2, 4f                          /* passed -> continue */

    /* ---- Shared failure path ---------------------------------------------
     * Reached by: repair ran and failed; MBIST aborted; MBIST timed out; MBIST
     * completed and failed. All four mean the same thing for boot safety --
     * this memory has not been shown to be trustworthy -- so they share one
     * response. The raw status word in scratch 10 is what distinguishes them
     * afterwards. */
dft_gate_failed:
    /* Record the raw status before doing anything else: if this read ever
     * returns 0 because the SMC window is not reachable this early, scratch 10
     * shows 0 and distinguishes "cannot read" from "really failed". */
    li      t0, SMC_SCRATCH_MBIST_FAIL
    sw      t1, 0(t0)

    /* STATUS_ENCODE(STATUS_TYPE_WARN, SEP_MSG_MBIST_FAIL)
     * = (0x08 << 24) | (0x01 << 16) | 0x219 = 0x08010219
     * The WARN word names the cause; the terminal ERROR word below follows it. */
    li      t0, SEP_COLD_SCRATCH_1
    li      t2, 0x08010219
    sw      t2, 0(t0)

    /* Stop. Do not fall through to the scrub -- writing 128KiB of memory that
     * just failed repair is exactly what must not happen.
     *
     * cold_scratch[1] gets STATUS_ENCODE(ERROR, 0xD001) = 0x0f01d001, the same
     * word rom_err_fail(ROM_ERR_DFT_GATE_BLOCKED) leaves, so the observable
     * contract survives the gate moving out of C. What cannot come along is the
     * simputs() console text -- there is no C runtime here -- and the bl0_state
     * error_code, which is not initialised this early.
     *
     * Scratch ONLY, deliberately: no mailbox write. The mailbox lives at
     * 0x80000000, inside the external SMU aperture, and whether anything is
     * mapped there is an SoC integration property. On a part where it is not,
     * the store takes a bus error, the bus error raises NMI, and a failure path
     * that was supposed to stop cleanly turns into an NMI loop. A halt path must
     * not depend on anything outside SEP. cold_scratch is a SEP register and is
     * always there.
     *
     * DV therefore cannot learn of this halt from fw_done; a test covering it
     * polls cold_scratch[1] instead. */
mem_repair_fail_hang:
    li      t0, SEP_COLD_SCRATCH_1
    li      t2, 0x0f01d001
    sw      t2, 0(t0)

5:  wfi
    j       5b

#if PMP_ENABLE
pmp_fail_hang:
    /* The PMP policy did not become active exactly as programmed. */
    li      a0, 0xF004
    j       reset_check_halt
#endif
4:
    /* Memory scrub (DCCM):
     * Clear DCCM before initializing runtime sections.
     *
     * The default is a full 128KiB scrub, matching TT-S behaviour. Because a
     * store writes its ECC, this scrub is what establishes DCCM's ECC state:
     * on silicon DCCM powers up with random contents and random ECC, and a
     * sub-word store read-modify-writes the word it lands in.
     *
     * The scrub covers ALL of DCCM, the bl0_state reserve at the top included,
     * and is deliberately not clamped to __stack_top. init_bl0_state() writes
     * that struct byte by byte, so leaving the reserve unscrubbed would put
     * those first stores on words whose ECC was never established. Nothing
     * needs bl0_state to survive the scrub either: on the cold path
     * init_bl0_state() rewrites the struct afterwards, and on the warm path the
     * ROM jumps to BL1's handler before touching DCCM at all, so this code
     * never runs. Holding the stack off bl0_state is the reserve's only job.
     *
     * If RTL sim runtime becomes an issue, override at build time with a
     * smaller scrub length:
     *   make -C fw/sep/bootcode clean all DCCM_SCRUB_BYTES=0x2000
     * DCCM_SCRUB_BYTES=0 disables the scrub entirely and leaves DCCM's ECC to
     * whatever wrote it last. Firmware owns that step; do not disable it to let
     * a testbench preload stand in.
     *
     * Note: `.data copy` will populate initialized data afterwards.
     */
    li      t0, DCCM_BASE           /* start at DCCM base (0xC0040000) */
    li      t1, DCCM_SCRUB_BYTES
    beqz    t1, 1f                  /* skip scrub if DCCM_SCRUB_BYTES=0 */
    add     t1, t0, t1              /* scrub end = base + count */
0:
    sw      zero, 0(t0)
    addi    t0, t0, 4
    bltu    t0, t1, 0b
1:

    /* Minimal C runtime init: copy .data and clear .bss (in DCCM). */
    la      t0, __data_load_start
    la      t1, __data_start
    la      t2, __data_end
    beq     t1, t2, 1f
0:
    lw      t3, 0(t0)
    sw      t3, 0(t1)
    addi    t0, t0, 4
    addi    t1, t1, 4
    bltu    t1, t2, 0b
1:

    la      t0, __bss_start
    la      t1, __bss_end
    beq     t0, t1, 3f
2:
    sw      zero, 0(t0)
    addi    t0, t0, 4
    bltu    t0, t1, 2b
3:

    /* Status: runtime init done (scrub + .data/.bss) → scratch[1]
     * STATUS_ENCODE(STATUS_TYPE_DEBUG, SEP_MSG_RUNTIME_INIT_OK)
     * = (0x80 << 24) | (0x01 << 16) | 0x211 = 0x80010211 */
    li      t0, SEP_COLD_SCRATCH_1
    li      t1, 0x80010211
    sw      t1, 0(t0)

    /* [S04]-[S28]: rom_main returns once the [S28] stack canary check passes. */
    call    rom_main

    /* [S28] stack-top check: rom_main must return with sp back where cold_boot
     * set it. Any other sp means control arrived here from a deeper frame or
     * with an unbalanced stack. */
    la      t0, __stack_top
    bne     sp, t0, stack_top_mismatch

    /* [S29] starts with HANDOFF_CHECK. rom_handoff_bl1 returns only with an
     * error code, which reaches the failure routine unchanged in a0. Each halt
     * call is followed by an illegal instruction, so a skipped call traps. */
    li      t0, SEP_COLD_SCRATCH_1
    li      t1, STATUS_ENCODE(STATUS_TYPE_DEBUG, SEP_MSG_HANDOFF_CHECK)
    sw      t1, 0(t0)
    call    rom_handoff_bl1
    call    rom_err_fail_ext
    .4byte  0

stack_top_mismatch:
    /* The failure routine needs a valid stack; t0 holds __stack_top. */
    mv      sp, t0
    li      a0, ROM_ERR_STACK_TOP_MISMATCH_ASM
    call    rom_err_fail_ext
    .4byte  0

    /* dma_quiesce: abort the secure DMA and wait until it is drained.
     * Leaf, called with jal before the stack exists; uses t0-t3 and a0-a2.
     * Returns a0 = DMA_QUIESCED when drained, anything else when
     * DMA_ABORT_POLLS ran out or GO stayed set.
     *
     * BUSY clears in the cycle the abort lands, while granted requests may
     * still have responses to come; ABORTED sets only once nothing is
     * outstanding. So drained means two consecutive STATUS reads with
     * ABORTED set and BUSY clear, then CONTROL.GO clear. A stale ABORTED is
     * cleared first so it cannot pass for this abort. */
dma_quiesce:
    li      a0, 0
    li      t0, DMA_STATUS_ADDR
    li      t2, DMA_CONTROL_ADDR
    li      t1, (1 << DMA_STATUS_ABORTED_BIT)
    sw      t1, 0(t0)                       /* W1C */
    li      t1, (1 << DMA_CONTROL_ABORT_BIT)
    sw      t1, 0(t2)
    li      t3, DMA_ABORT_POLLS
    li      a1, 0                           /* consecutive drained reads */
    li      a2, 2
.Lquiesce_poll:
    lw      t1, 0(t0)
    andi    t1, t1, (1 << DMA_STATUS_ABORTED_BIT) | (1 << DMA_STATUS_BUSY_BIT)
    xori    t1, t1, (1 << DMA_STATUS_ABORTED_BIT)
    beqz    t1, .Lquiesce_drained_read
    li      a1, 0
    j       .Lquiesce_next
.Lquiesce_drained_read:
    addi    a1, a1, 1
    bgeu    a1, a2, .Lquiesce_drained
.Lquiesce_next:
    addi    t3, t3, -1
    bnez    t3, .Lquiesce_poll
    ret
.Lquiesce_drained:
    lw      t1, 0(t2)
    srli    t1, t1, DMA_CONTROL_GO_BIT
    beqz    t1, .Lquiesce_ok
    ret
.Lquiesce_ok:
    li      a0, DMA_QUIESCED
    ret

    /* reset_check_halt: the halt of the PMP readback and of every reset-entry
     * check, with the ROM_ERR_* code in a0. Leaves the record rom_err_fail() leaves --
     * STATUS_ENCODE(ERROR, code) on cold_scratch[1], the FAIL verdict on
     * cold_scratch[0] -- with no stack, console or mailbox.
     * The halt is terminal: the slot is poisoned first, so any later CPU-only
     * reset, one during these stores included, ends in warm_reset_hang, which
     * keeps this record. Only a reset that clears cold scratch runs the checks
     * again. */
reset_check_halt:
    li      t0, SEP_COLD_SCRATCH_7
    li      t1, -1
    sw      t1, 0(t0)
    li      t0, SEP_COLD_SCRATCH_1
    li      t1, RESET_CHECK_ERROR
    or      t1, t1, a0
    sw      t1, 0(t0)
    li      t0, SEP_COLD_SCRATCH_0
    li      t1, 0xDEADBEEF
    sw      t1, 0(t0)
.Lreset_check_spin:
    wfi
    j       .Lreset_check_spin

    /* rom_nmi_halt: the NMI target from step 0 of cold_boot until BL1
     * installs its own. A store or non-blocking load bus error is an NMI on
     * VeeR EL2, so any such error in the ROM ends here. */
    .globl  rom_nmi_halt
    .balign 4
rom_nmi_halt:
    /* mcause tells a watchdog bark from a bus error; mdseac (0xFC0) holds the
     * bus error's address. Each store is overwritten by the next, ending with
     * the halt word, so an observer of cold_scratch[1] sees all three. */
    li      t0, SEP_COLD_SCRATCH_1
    csrr    t1, mcause
    sw      t1, 0(t0)
    csrr    t1, 0xFC0
    sw      t1, 0(t0)
    li      a0, ROM_ERR_UNEXPECTED_NMI_CODE
    j       reset_check_halt

    .align  4
trap_vector_early:
    /* Trap handler for the window before cold_boot establishes sp: touches no
     * memory except cold scratch, and calls nothing.
     *
     * The halt is terminal, as reset_check_halt's is: the slot is poisoned
     * first, so a later CPU-only reset ends in warm_reset_hang and keeps the
     * record below. Before step 5 the slot is still 0, and the PMP fences make
     * this handler the end of an NMI through a vector the ROM does not own.
     *
     * Diagnostics go to cold_scratch[1] in sequence -- status, mcause, mtval,
     * mepc, then the status again -- each store overwriting the last. That last
     * store is the point: a bus observer (the tb
     * samples this register every cycle) reconstructs the whole sequence, while
     * a post-mortem register read on silicon finds a decodable status rather
     * than a bare CSR value it cannot identify.
     *
     * cold_scratch is a SEP register, so these stores cannot leave the
     * subsystem and cannot themselves fault. Nothing here may reach the mailbox
     * at 0x80000000 -- see the note by the constants at the top of this file. */
    li      t0, SEP_COLD_SCRATCH_7
    li      t1, -1
    sw      t1, 0(t0)
    li      t0, SEP_COLD_SCRATCH_1
    li      t1, 0x0f010028              /* STATUS_ENCODE(ERROR, SEP_MSG_GENERAL_EXCEPTION) */
    sw      t1, 0(t0)
    csrr    t2, mcause                  /* reference: ECR  */
    sw      t2, 0(t0)
    csrr    t2, mtval                   /* reference: EFA  */
    sw      t2, 0(t0)
    csrr    t2, mepc                    /* reference: ERET */
    sw      t2, 0(t0)
    sw      t1, 0(t0)                   /* leave a decodable status resting here */

    /* Terminal verdict. cold_scratch[0] is a SEP register, writable this early,
     * carrying none of the addressing risk of the DV outbound mailbox the rest
     * of the ROM used to use. The whole ROM now reports here -- the C paths via
     * errors.h TEST_FAIL_CODE, which is this same 0xDEADBEEF and the value the
     * reference uses, so one constant covers all three.
     *
     * Only the exception handler does this, not mem_repair_fail_hang: a repair
     * failure is a gated outcome, not an unexpected fault. */
    li      t0, SEP_COLD_SCRATCH_0
    li      t2, 0xDEADBEEF
    sw      t2, 0(t0)
3:  wfi
    j       3b

    .align  4
trap_vector:
    /* On any trap, read key CSRs and call C handler for debug output.
     * Requires sp to be valid; mtvec only points here after cold_boot sets it,
     * and trap_vector_early covers everything before that. */
    addi    sp, sp, -4
    sw      ra, 0(sp)
    csrr    a0, mcause
    csrr    a1, mepc
    csrr    a2, mtval
    csrr    a3, mstatus
    call    trap_handler_c
    /* trap_handler_c does not return, but just in case: */
    lw      ra, 0(sp)
    addi    sp, sp, 4
2:  wfi
    j       2b

secondary_hart:
    /* Secondary harts: set mtvec then park. The stack-free vector, not
     * trap_vector -- these harts never reach cold_boot, so they never get an
     * sp, and trap_vector would push ra through whatever sp holds at reset. */
    la      t0, trap_vector_early
    csrw    mtvec, t0
4:  wfi
    j       4b

    .size _start, .-_start
