// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// SEP CPU IFU/LSU local alias remap test. A CPU access inside the local alias
// window is remapped to (addr - (window base - SRAM base)); an access outside
// the window passes through unchanged. The window base is programmable, and the
// window runs from the base to 0xFFFF_FFFF (hw/sys/sep/doc/cpu.adoc); the
// inbound region size does not size this window, so the test does not program
// it. The separate alias-table remapper used by other masters is out of scope.
//
// The test must run on the real CPU: the no_cpu AXI splice sits after the
// remap, so a no_cpu driver would bypass it.
//
// Checks (main() returns the error count; startup/crt0.s emits the PASS/FAIL
// magic):
//   CHK-CSR       The window base CSR takes a non-reset value, then is restored.
//                 Both writes set bits [11:0], which read back as zero.
//   CHK-LSU-WR    An LSU write through the alias lands at the SRAM target.
//   CHK-LSU-RD    An LSU read through the alias returns the SRAM target.
//   CHK-BASE-LIVE With a non-reset base programmed, a write through that window
//                 lands at the SRAM target, so the remapper uses the CSR.
//   CHK-IFU       A function written to SRAM and called through the alias
//                 returns its expected value, so IFU fetches are remapped too.
//
// U-mode leg: the firmware enters user mode (MPP = 0, mret) at a stub alone in
// one 4 KiB ICCM page. The stub loads UMODE_PHYS, stores a marker to it and
// exits with ecall. PMP entry 0 grants R|X on the stub page and entry 1 grants
// R|W on the SRAM page that holds UMODE_PHYS; no other entry is written.
// Machine mode stores the preset marker to UMODE_PHYS before the leg and reads
// it back after; no other code touches that word. The leg prints one record,
// which the host grades:
//   UMODE-LEG mcause= mpp= mepc= ustub= ntrap= uaddr= pre= load= st= rb=
// The image fails unless mcause is 8 (ecall from U-mode), the trapped MPP is
// 0, one trap was taken, load equals pre and rb equals st.
//
// Moved-base legs: any base from 0xD000_0000 to 0xFFFF_FFFF is legal, and the
// base is a multiple of 4 KiB: bits [11:0] read as zero and ignore writes
// (sep_cpu_ctrl.rdl SEP_LOCAL_BASE_ADDR). An address X in the window reaches
// X - (base - 0x1000_0000), with base the value the register holds. Each leg
// writes a base with low bits set and prints the written value; the host
// grades against that value with bits [11:0] cleared. Each leg prints one
// record that the host grades; the image fails only when a DMA poll expires.
//   UBASE-IFU bp= brb= b0= x0= s0= r0= b1= x1= s1= r1=
//     bp is a legal base with bits 23:0 set, written to the base register and
//     read back as brb before the calls.
//     The CPU calls the alias address x0 with base b0 (the reset value) and x1
//     with b1 = b0 + 4 KiB + 1 written. Every 32-bit word around s0 and s1
//     holds the compressed pair "c.li a0, 10; c.jr ra", so the call returns 10
//     from whichever word the fetch returns. x1 - x0 = (s1 - s0) + 4 KiB, so
//     the call at b1 fetches at s1 only when the register holds b1 rounded
//     down to 4 KiB.
//   UBASE-IFU-B1 n1= c1= b1pre= b1post=
//     The call at b1 runs under the trap handler. n1 counts the traps it took
//     and c1 is the mcause of the last one (0 when n1 is 0); a trap returns
//     from the call with r1 = 0xFA017ED0. b1pre is the base register read
//     after the write of b1 and a fence, before the call; b1post is the base
//     register read after the call returns.
//   UBASE-DMA dir= base= x= phys= st= stc= w0= e0= w1= e1= w2= e2= w3= e3=
//     With b0 + 4 KiB + 4 written, the secure DMA copies 16 bytes from the
//     alias of phys to an SRAM buffer (dir=rd), and from phys to the alias of an
//     SRAM buffer (dir=wr). base is the written value. The destination holds
//     the complement of e before the copy; w is the destination after it. st is
//     STATUS at the end of the run; stc is STATUS read right after the write of
//     1 to DONE, ERROR and CHUNK_DONE.
//   UBASE-DMA1 dir= base= brb= x= phys= st= stc= w0= e0= w1= e1= w2= e2= w3= e3=
//     With b0 + 8 KiB + 1 written, the DMA copies 16 bytes from the alias
//     address x to an SRAM buffer (dir=rd) and from an SRAM buffer to x
//     (dir=wr); x reaches phys = x - (b0 + 8 KiB - 0x1000_0000). base is the
//     written value and brb the base register read right after the write; st
//     and stc are as in UBASE-DMA. w are the 16 destination bytes, read back
//     with byte loads as four little-endian words (dir=rd: at the SRAM buffer;
//     dir=wr: at phys). e are the 16 source bytes as staged by the firmware
//     (dir=rd: at phys; dir=wr: at the SRAM buffer). The destination is 0
//     before the copy.
//
// Leg select: the host patches g_leg (located by LEG_MAGIC) in the DTCM image.
// LEG_MAIN, the built value, runs every leg except UBASE-DMA and UBASE-DMA1;
// LEG_UBASE_DMA runs only UBASE-DMA and UBASE-DMA1. Any other value fails.
//
// Contention leg: the secure DMA copies CONT_LEN bytes inside the SRAM while
// the CPU calls a counting loop in the SRAM (a0 + n after n iterations) until
// the DMA is no longer busy. One record:
//   CONTEND n= calls= busy= sum= st= stc= nbad= csrc= cdst=
//     sum is the sum of the call results; busy counts the calls after which
//     STATUS.BUSY still read 1; nbad counts destination words that differ from
//     the source after the copy; csrc and cdst are word sums of both buffers;
//     stc is STATUS read right after the write of 1 to DONE, ERROR and CHUNK_DONE.

#include <stdint.h>

#include "sep.h"
#include "sep_dma.h"
#include "sep_outbound_filter.h"
#include "sep_mailbox.h"

#define LEG_MAGIC 0xA11A5E1Eu
#define LEG_MAIN 0u
#define LEG_UBASE_DMA 1u
// Volatile so the patched value is not folded.
volatile uint32_t g_leg[2] = {LEG_MAGIC, LEG_MAIN};

#define SEP_LOCAL_BASE_ADDR_REG SEP_TOP_SEP_CPU_CTRL_SEP_LOCAL_BASE_ADDR_BASE_ADDR
#define WINDOW_BASE SEP_CPU_CTRL__SEP_LOCAL_BASE_ADDR_reset
// Distinct probe value, used only to prove the base CSR is writable at all.
#define ALT_WINDOW_BASE 0xE0000000u
// Set in every base write: the base is a multiple of 4 KiB, so these bits read
// as zero and the window stays at the aligned base.
#define BASE_WRITE_LOW_BITS 0xFFFu
#define TARGET_BASE SEP_TOP_SEP_SRAM_BASE_ADDR
#define ADJUST (WINDOW_BASE - TARGET_BASE)
#define ADJUST_ALT (ALT_WINDOW_BASE - TARGET_BASE)

#define SRAM_PHYS TARGET_BASE
#define ALIAS_FOR(phys) ((phys) + ADJUST) // physical target addr -> its alias addr
#define ALIAS_ALT(phys) ((phys) + ADJUST_ALT)

// SRAM layout for this test (within the SRAM responder, no overlap).
#define IFU_FN_PHYS (SRAM_PHYS + 0x000u) // 2 instr words live here
#define LSU_WR_PHYS (SRAM_PHYS + 0x308u)
#define LSU_RD_PHYS (SRAM_PHYS + 0x310u)
#define LSU_BASE_PHYS (SRAM_PHYS + 0x318u)

#define UMODE_PHYS (SRAM_PHYS + 0x320u)

#define MARK_LSU_WR 0xA11A1036u
#define MARK_LSU_RD 0xA11A0317u
#define MARK_BASE_LIVE 0xB15E0001u
#define MARK_UMODE_PRE 0x05E40001u
#define MARK_UMODE_ST 0x05E40002u
#define IFU_RET_VAL 42

// Encodings of "li a0, 42; ret": a leaf function that returns IFU_RET_VAL.
#define INSN_LI_A0_42 0x02A00513u
#define INSN_RET 0x00008067u

static inline void wr32(uint32_t addr, uint32_t v) {
    *(volatile uint32_t *)addr = v;
}
static inline uint32_t rd32(uint32_t addr) {
    return *(volatile uint32_t *)addr;
}

typedef int (*fn_t)(void);

#define MCAUSE_ECALL_U 8u
#define MSTATUS_MPP 0x1800u
#define PMP_R 0x01u
#define PMP_W 0x02u
#define PMP_X 0x04u
#define PMP_NAPOT 0x18u

#define CSR_READ(n) \
    ({ \
        uint32_t v_; \
        __asm__ volatile("csrr %0, " #n : "=r"(v_)::"memory"); \
        v_; \
    })
#define CSR_WRITE(n, v) __asm__ volatile("csrw " #n ", %0" ::"r"(v) : "memory")

// Trap entry for the U-mode leg and guarded_call: save the caller-saved
// registers, call trap_c, mret.
__asm__(".section .text.trap_entry,\"ax\",@progbits\n"
        ".balign 4\n"
        ".global trap_entry\n"
        "trap_entry:\n"
        "addi sp, sp, -64\n"
        "sw ra, 0(sp)\n sw t0, 4(sp)\n sw t1, 8(sp)\n sw t2, 12(sp)\n"
        "sw t3, 16(sp)\n sw t4, 20(sp)\n sw t5, 24(sp)\n sw t6, 28(sp)\n"
        "sw a0, 32(sp)\n sw a1, 36(sp)\n sw a2, 40(sp)\n sw a3, 44(sp)\n"
        "sw a4, 48(sp)\n sw a5, 52(sp)\n sw a6, 56(sp)\n sw a7, 60(sp)\n"
        "mv a0, sp\n"
        "call trap_c\n"
        "lw ra, 0(sp)\n lw t0, 4(sp)\n lw t1, 8(sp)\n lw t2, 12(sp)\n"
        "lw t3, 16(sp)\n lw t4, 20(sp)\n lw t5, 24(sp)\n lw t6, 28(sp)\n"
        "lw a0, 32(sp)\n lw a1, 36(sp)\n lw a2, 40(sp)\n lw a3, 44(sp)\n"
        "lw a4, 48(sp)\n lw a5, 52(sp)\n lw a6, 56(sp)\n lw a7, 60(sp)\n"
        "addi sp, sp, 64\n"
        "mret\n"
        ".previous\n");
void trap_entry(void);

// User-mode stub, alone in one 4 KiB ICCM page. run_user(addr, marker) enters
// user mode at umode_stub with s2 = addr and s3 = marker. The stub loads the
// word at addr into t3, stores the marker to addr and exits with ecall. The
// trap handler returns to umode_return in machine mode.
__asm__(".section .text.umode,\"ax\",@progbits\n"
        ".balign 4096\n"
        ".global umode_stub\n"
        "umode_stub:\n"
        "lw t3, 0(s2)\n"
        "sw s3, 0(s2)\n"
        "ecall\n"
        ".balign 4096\n"
        ".section .text.run_user,\"ax\",@progbits\n"
        ".balign 4\n"
        ".global run_user\n"
        "run_user:\n"
        "addi sp, sp, -16\n"
        "sw ra, 0(sp)\n sw s2, 4(sp)\n sw s3, 8(sp)\n"
        "la t0, g_user_sp\n"
        "sw sp, 0(t0)\n"
        "mv s2, a0\n"
        "mv s3, a1\n"
        "li t3, 0\n"
        "la t0, umode_stub\n"
        "csrw mepc, t0\n"
        "li t0, 0x1800\n"
        "csrc mstatus, t0\n"
        "mret\n"
        ".global umode_return\n"
        "umode_return:\n"
        "la t0, g_user_sp\n"
        "lw sp, 0(t0)\n"
        "lw ra, 0(sp)\n lw s2, 4(sp)\n lw s3, 8(sp)\n"
        "addi sp, sp, 16\n"
        "ret\n"
        ".previous\n");
void run_user(uint32_t addr, uint32_t marker);

// guarded_call(fn) calls fn with a0 = 0xFA017ED0 and returns its a0. A trap
// taken in fn returns from guarded_call through umode_return, with the a0 of
// the trapped instruction.
__asm__(".section .text.guarded_call,\"ax\",@progbits\n"
        ".balign 4\n"
        ".global guarded_call\n"
        "guarded_call:\n"
        "addi sp, sp, -16\n"
        "sw ra, 0(sp)\n sw s2, 4(sp)\n sw s3, 8(sp)\n"
        "la t0, g_user_sp\n"
        "sw sp, 0(t0)\n"
        "mv t1, a0\n"
        "li a0, 0xFA017ED0\n"
        "jalr t1\n"
        "lw ra, 0(sp)\n lw s2, 4(sp)\n lw s3, 8(sp)\n"
        "addi sp, sp, 16\n"
        "ret\n"
        ".previous\n");
uint32_t guarded_call(fn_t fn);
extern char umode_stub[];
extern char umode_return[];

volatile uint32_t g_user_sp;
static volatile uint32_t g_ntrap;
static volatile uint32_t g_mcause, g_mepc, g_mpp, g_t3;

// Every trap taken while mtvec points at trap_entry ends the leg: the handler
// records it and returns to umode_return in machine mode.
void trap_c(uint32_t *frame) {
    g_mcause = CSR_READ(mcause);
    g_mepc = CSR_READ(mepc);
    g_mpp = CSR_READ(mstatus) & MSTATUS_MPP;
    g_t3 = frame[4];
    g_ntrap = g_ntrap + 1u;
    CSR_WRITE(mepc, (uint32_t)(uintptr_t)umode_return);
    __asm__ volatile("csrs mstatus, %0" ::"r"(MSTATUS_MPP) : "memory");
}

// NAPOT pmpaddr of a naturally aligned 4 KiB region.
static uint32_t napot4k(uint32_t base) {
    return ((base & ~0xFFFu) >> 2) | 0x1FFu;
}

static void put_field(const char *key, uint32_t v) {
    sep_mbx_putc(' ');
    sep_mbx_puts(key);
    sep_mbx_putc('=');
    sep_mbx_puthex(v);
}

// One load and one store to UMODE_PHYS from user mode. Returns the error count.
static int umode_leg(void) {
    uint32_t ustub = (uint32_t)(uintptr_t)umode_stub;
    uint32_t mtvec_saved = CSR_READ(mtvec);
    wr32(UMODE_PHYS, MARK_UMODE_PRE);
    __asm__ volatile("fence" ::: "memory");
    CSR_WRITE(pmpcfg0, 0u);
    CSR_WRITE(pmpaddr0, napot4k(ustub));
    CSR_WRITE(pmpaddr1, napot4k(UMODE_PHYS));
    CSR_WRITE(pmpcfg0, ((PMP_NAPOT | PMP_R | PMP_W) << 8) | (PMP_NAPOT | PMP_R | PMP_X));
    CSR_WRITE(mtvec, (uint32_t)(uintptr_t)&trap_entry);
    g_ntrap = 0u;
    g_mcause = 0u;
    g_mpp = MSTATUS_MPP;
    g_t3 = 0u;
    run_user(UMODE_PHYS, MARK_UMODE_ST);
    CSR_WRITE(mtvec, mtvec_saved);
    CSR_WRITE(pmpcfg0, 0u);
    __asm__ volatile("fence" ::: "memory");
    uint32_t rb = rd32(UMODE_PHYS);

    sep_mbx_puts("UMODE-LEG");
    put_field("mcause", g_mcause);
    put_field("mpp", g_mpp);
    put_field("mepc", g_mepc);
    put_field("ustub", ustub);
    put_field("ntrap", g_ntrap);
    put_field("uaddr", UMODE_PHYS);
    put_field("pre", MARK_UMODE_PRE);
    put_field("load", g_t3);
    put_field("st", MARK_UMODE_ST);
    put_field("rb", rb);
    sep_mbx_putc('\n');

    if (g_ntrap != 1u || g_mcause != MCAUSE_ECALL_U || g_mpp != 0u || g_t3 != MARK_UMODE_PRE ||
        rb != MARK_UMODE_ST) {
        sep_mbx_puts("FAIL: U-mode leg did not load the preset, store the marker and ecall\n");
        return 1;
    }
    return 0;
}

// ---- Moved-base legs ----
#define BASE_GRANULE 0x1000u
// The base register value after a write of b.
#define BASE_HELD(b) ((b) & ~(BASE_GRANULE - 1u))
// Written bases; each has bits [11:0] set, which the register drops.
#define BASE_IFU1 (WINDOW_BASE + BASE_GRANULE + 1u)
#define BASE_U4 (WINDOW_BASE + BASE_GRANULE + 4u)
#define BASE_U1 (WINDOW_BASE + 2u * BASE_GRANULE + 1u)
#define BASE_LOW_ONES (WINDOW_BASE | 0x00FFFFFFu)
// The address of phys in the window at base b.
#define ALIAS_AT(b, phys) ((phys) + ((b)-TARGET_BASE))
// The address that x in the window at base b reaches.
#define ALIAS_PHYS(b, x) ((x) - ((b)-TARGET_BASE))
#define SLED0_PHYS (SRAM_PHYS + 0x1000u)
#define SLED1_PHYS (SRAM_PHYS + 0x2000u)
// Sled words below and above each sled address.
#define SLED_BELOW 16u
#define SLED_ABOVE 48u
// c.li a0, 10 (0x4529) at the lower halfword, c.jr ra (0x8082) at the upper one.
#define INSN_SLED 0x80824529u
#define UB_SRC_PHYS (SRAM_PHYS + 0x3000u)
#define UB_DST_PHYS (SRAM_PHYS + 0x3100u)
#define UB_WSRC_PHYS (SRAM_PHYS + 0x3200u)
#define UB_WDST_PHYS (SRAM_PHYS + 0x3300u)
#define UB1_SRC_PHYS (SRAM_PHYS + 0x3400u)
#define UB1_DST_PHYS (SRAM_PHYS + 0x3500u)
#define UB1_WDST_PHYS (SRAM_PHYS + 0x3600u)
#define UB_WORDS 4u
#define UB_SEED 0x5EB0A11Au
#define DMA_POLL_ITERS 20000
#define DMA_END (SECURE_DMA__STATUS__DONE_bm | SECURE_DMA__STATUS__ERROR_bm)
#define DMA_W1C \
    (SECURE_DMA__STATUS__DONE_bm | SECURE_DMA__STATUS__ERROR_bm | SECURE_DMA__STATUS__CHUNK_DONE_bm)

static uint32_t lcg_next(uint32_t *x) {
    *x = *x * 1664525u + 1013904223u;
    return *x;
}

// Polls STATUS until DONE or ERROR; returns STATUS. An expired poll counts one
// error and returns the last STATUS.
static uint32_t dma_wait(int *errors) {
    uint32_t st;
    int t = DMA_POLL_ITERS;
    do {
        st = rd32(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
    } while (!(st & DMA_END) && --t > 0);
    if (!(st & DMA_END)) {
        sep_mbx_puts("FAIL: DMA run neither done nor error\n");
        (*errors)++;
    }
    return st;
}

// W1C-clears STATUS after the run and reads it back into *stc.
static uint32_t dma_copy(uint32_t src, uint32_t dst, uint32_t len, uint32_t *stc, int *errors) {
    wr32(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, DMA_W1C);
    sep_dma_copy_start(src, dst, len);
    uint32_t st = dma_wait(errors);
    wr32(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, DMA_W1C);
    *stc = rd32(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
    return st;
}

static void fill_sled(uint32_t phys) {
    for (uint32_t a = phys - SLED_BELOW; a < phys + SLED_ABOVE; a += 4u) wr32(a, INSN_SLED);
}

static void ubase_ifu_leg(void) {
    fill_sled(SLED0_PHYS);
    fill_sled(SLED1_PHYS);
    __asm__ volatile("fence rw, rw" ::: "memory");
    __asm__ volatile(".word 0x0000100f" ::: "memory"); // fence.i
    uint32_t x0 = ALIAS_AT(WINDOW_BASE, SLED0_PHYS);
    uint32_t x1 = ALIAS_AT(BASE_HELD(BASE_IFU1), SLED1_PHYS);
    wr32(SEP_LOCAL_BASE_ADDR_REG, BASE_LOW_ONES);
    uint32_t brb = rd32(SEP_LOCAL_BASE_ADDR_REG);
    wr32(SEP_LOCAL_BASE_ADDR_REG, WINDOW_BASE);
    int r0 = ((fn_t)x0)();
    uint32_t mtvec_saved = CSR_READ(mtvec);
    CSR_WRITE(mtvec, (uint32_t)(uintptr_t)&trap_entry);
    g_ntrap = 0u;
    g_mcause = 0u;
    wr32(SEP_LOCAL_BASE_ADDR_REG, BASE_IFU1);
    __asm__ volatile("fence rw, rw" ::: "memory");
    uint32_t b1pre = rd32(SEP_LOCAL_BASE_ADDR_REG);
    uint32_t r1 = guarded_call((fn_t)x1);
    uint32_t b1post = rd32(SEP_LOCAL_BASE_ADDR_REG);
    wr32(SEP_LOCAL_BASE_ADDR_REG, WINDOW_BASE);
    CSR_WRITE(mtvec, mtvec_saved);
    sep_mbx_puts("UBASE-IFU");
    put_field("bp", BASE_LOW_ONES);
    put_field("brb", brb);
    put_field("b0", WINDOW_BASE);
    put_field("x0", x0);
    put_field("s0", SLED0_PHYS);
    put_field("r0", (uint32_t)r0);
    put_field("b1", BASE_IFU1);
    put_field("x1", x1);
    put_field("s1", SLED1_PHYS);
    put_field("r1", r1);
    sep_mbx_putc('\n');
    sep_mbx_puts("UBASE-IFU-B1");
    put_field("n1", g_ntrap);
    put_field("c1", g_mcause);
    put_field("b1pre", b1pre);
    put_field("b1post", b1post);
    sep_mbx_putc('\n');
}

// One 16-byte DMA copy src -> dst at the current base. e are the source words
// staged at src_phys, the destination at dst_phys starts as their complement.
static void ubase_dma_copy(const char *dir, uint32_t base, uint32_t x, uint32_t phys, uint32_t src,
                           uint32_t src_phys, uint32_t dst, uint32_t dst_phys, int *errors) {
    uint32_t e[UB_WORDS];
    uint32_t seed = UB_SEED ^ src_phys;
    for (uint32_t i = 0; i < UB_WORDS; i++) {
        e[i] = lcg_next(&seed);
        wr32(src_phys + 4u * i, e[i]);
        wr32(dst_phys + 4u * i, ~e[i]);
    }
    __asm__ volatile("fence rw, rw" ::: "memory");
    wr32(SEP_LOCAL_BASE_ADDR_REG, base);
    uint32_t stc;
    uint32_t st = dma_copy(src, dst, 4u * UB_WORDS, &stc, errors);
    wr32(SEP_LOCAL_BASE_ADDR_REG, WINDOW_BASE);
    sep_mbx_puts("UBASE-DMA dir=");
    sep_mbx_puts(dir);
    put_field("base", base);
    put_field("x", x);
    put_field("phys", phys);
    put_field("st", st);
    put_field("stc", stc);
    for (uint32_t i = 0; i < UB_WORDS; i++) {
        char k[3] = {'w', (char)('0' + i), 0};
        put_field(k, rd32(dst_phys + 4u * i));
        k[0] = 'e';
        put_field(k, e[i]);
    }
    sep_mbx_putc('\n');
}

// Four bytes at addr as a little-endian word, read with byte loads so addr
// need not be aligned.
static uint32_t rd8x4(uint32_t addr) {
    uint32_t v = 0;
    for (uint32_t i = 0; i < 4u; i++) {
        uint32_t byte = *(volatile uint8_t *)(addr + i);
        v |= byte << (8u * i);
    }
    return v;
}

// Four bytes at addr as a little-endian word, taken from the words staged at
// stage_phys.
static uint32_t staged8x4(const uint32_t *stage, uint32_t stage_phys, uint32_t addr) {
    uint32_t v = 0;
    for (uint32_t i = 0; i < 4u; i++) {
        uint32_t off = addr + i - stage_phys;
        v |= ((stage[off / 4u] >> (8u * (off % 4u))) & 0xFFu) << (8u * i);
    }
    return v;
}

// One 16-byte DMA copy with base BASE_U1 written. e_phys is the source address the
// staged words give e for, dst_phys the destination address w is read at.
static void ubase1_dma_copy(const char *dir, uint32_t x, uint32_t src, uint32_t dst,
                            uint32_t e_phys, uint32_t dst_phys, const uint32_t *stage,
                            int *errors) {
    wr32(SEP_LOCAL_BASE_ADDR_REG, BASE_U1);
    uint32_t brb = rd32(SEP_LOCAL_BASE_ADDR_REG);
    uint32_t stc;
    uint32_t st = dma_copy(src, dst, 4u * UB_WORDS, &stc, errors);
    wr32(SEP_LOCAL_BASE_ADDR_REG, WINDOW_BASE);
    sep_mbx_puts("UBASE-DMA1 dir=");
    sep_mbx_puts(dir);
    put_field("base", BASE_U1);
    put_field("brb", brb);
    put_field("x", x);
    put_field("phys", ALIAS_PHYS(BASE_HELD(BASE_U1), x));
    put_field("st", st);
    put_field("stc", stc);
    for (uint32_t i = 0; i < UB_WORDS; i++) {
        char k[3] = {'w', (char)('0' + i), 0};
        put_field(k, rd8x4(dst_phys + 4u * i));
        k[0] = 'e';
        put_field(k, staged8x4(stage, UB1_SRC_PHYS - 8u, e_phys + 4u * i));
    }
    sep_mbx_putc('\n');
}

static int ubase_dma_legs(void) {
    int errors = 0;
    uint32_t xr = ALIAS_AT(BASE_HELD(BASE_U4), UB_SRC_PHYS);
    ubase_dma_copy("rd", BASE_U4, xr, UB_SRC_PHYS, xr, UB_SRC_PHYS, UB_DST_PHYS, UB_DST_PHYS,
                   &errors);
    uint32_t xw = ALIAS_AT(BASE_HELD(BASE_U4), UB_WDST_PHYS);
    ubase_dma_copy("wr", BASE_U4, xw, UB_WDST_PHYS, UB_WSRC_PHYS, UB_WSRC_PHYS, xw, UB_WDST_PHYS,
                   &errors);
    uint32_t stage[2u * UB_WORDS];
    uint32_t seed = UB_SEED;
    for (uint32_t i = 0; i < 2u * UB_WORDS; i++) {
        stage[i] = lcg_next(&seed);
        wr32(UB1_SRC_PHYS - 8u + 4u * i, stage[i]);
        wr32(UB1_DST_PHYS + 4u * i, 0u);
        wr32(UB1_WDST_PHYS - 8u + 4u * i, 0u);
    }
    __asm__ volatile("fence rw, rw" ::: "memory");
    uint32_t x1r = ALIAS_AT(BASE_HELD(BASE_U1), UB1_SRC_PHYS);
    ubase1_dma_copy("rd", x1r, x1r, UB1_DST_PHYS, UB1_SRC_PHYS, UB1_DST_PHYS, stage, &errors);
    uint32_t x1w = ALIAS_AT(BASE_HELD(BASE_U1), UB1_WDST_PHYS);
    ubase1_dma_copy("wr", x1w, UB1_SRC_PHYS, x1w, UB1_SRC_PHYS, UB1_WDST_PHYS, stage, &errors);
    return errors;
}

// ---- Contention leg ----
#define LOOP_PHYS (SRAM_PHYS + 0x4000u)
#define CONT_SRC_PHYS (SRAM_PHYS + 0x8000u)
#define CONT_DST_PHYS (SRAM_PHYS + 0x10000u)
#define CONT_LEN 0x1000u
#define CONT_N 32u
#define CONT_MAX_CALLS 1000u
#define CONT_SEED 0xC0A7E5D1u
// addi a0, a0, 1; addi a1, a1, -1; bne a1, x0, -8; ret.
#define INSN_ADDI_A0_1 0x00150513u
#define INSN_ADDI_A1_M1 0xFFF58593u
#define INSN_BNE_A1_M8 0xFE059CE3u

typedef uint32_t (*loop_fn_t)(uint32_t acc, uint32_t n);

static int contend_leg(void) {
    int errors = 0;
    wr32(LOOP_PHYS + 0u, INSN_ADDI_A0_1);
    wr32(LOOP_PHYS + 4u, INSN_ADDI_A1_M1);
    wr32(LOOP_PHYS + 8u, INSN_BNE_A1_M8);
    wr32(LOOP_PHYS + 12u, INSN_RET);
    uint32_t seed = CONT_SEED;
    for (uint32_t a = 0; a < CONT_LEN; a += 4u) {
        uint32_t v = lcg_next(&seed);
        wr32(CONT_SRC_PHYS + a, v);
        wr32(CONT_DST_PHYS + a, ~v);
    }
    __asm__ volatile("fence rw, rw" ::: "memory");
    __asm__ volatile(".word 0x0000100f" ::: "memory"); // fence.i
    loop_fn_t fn = (loop_fn_t)LOOP_PHYS;
    wr32(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, DMA_W1C);
    sep_dma_copy_start(CONT_SRC_PHYS, CONT_DST_PHYS, CONT_LEN);
    uint32_t calls = 0, busy = 0, sum = 0, st;
    do {
        sum += fn(0u, CONT_N);
        calls++;
        st = rd32(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
        if (st & SECURE_DMA__STATUS__BUSY_bm) busy++;
    } while ((st & SECURE_DMA__STATUS__BUSY_bm) && calls < CONT_MAX_CALLS);
    st = dma_wait(&errors);
    wr32(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR, DMA_W1C);
    uint32_t stc = rd32(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR);
    uint32_t nbad = 0, csrc = 0, cdst = 0;
    for (uint32_t a = 0; a < CONT_LEN; a += 4u) {
        uint32_t s = rd32(CONT_SRC_PHYS + a);
        uint32_t d = rd32(CONT_DST_PHYS + a);
        csrc += s;
        cdst += d;
        if (s != d) nbad++;
    }
    sep_mbx_puts("CONTEND");
    put_field("n", CONT_N);
    put_field("calls", calls);
    put_field("busy", busy);
    put_field("sum", sum);
    put_field("st", st);
    put_field("stc", stc);
    put_field("nbad", nbad);
    put_field("csrc", csrc);
    put_field("cdst", cdst);
    sep_mbx_putc('\n');
    return errors;
}

int main(void) {
    int errors = 0;

    sep_outbound_filter_init();
    sep_mbx_puts("SEP CPU IFU/LSU alias-remap test\n");

    uint32_t leg = g_leg[1];
    if (g_leg[0] != LEG_MAGIC || (leg != LEG_MAIN && leg != LEG_UBASE_DMA)) {
        sep_mbx_puts("FAIL: bad leg select magic=");
        sep_mbx_puthex(g_leg[0]);
        sep_mbx_puts(" leg=");
        sep_mbx_puthex(leg);
        sep_mbx_putc('\n');
        return 1;
    }
    if (leg == LEG_UBASE_DMA) {
        errors = ubase_dma_legs();
        if (errors == 0) {
            sep_mbx_puts("PASS: CPU alias-remap DMA legs at moved bases ran\n");
        }
        return errors;
    }

    // CHK-CSR: probe the window base CSR with a non-reset value, then restore
    // the operating base for the alias accesses below. The operating base is
    // the reset value, so writing only that would read back the same from a
    // read-only or disconnected CSR.
    wr32(SEP_LOCAL_BASE_ADDR_REG, ALT_WINDOW_BASE | BASE_WRITE_LOW_BITS);
    uint32_t alt_rb = rd32(SEP_LOCAL_BASE_ADDR_REG);
    wr32(SEP_LOCAL_BASE_ADDR_REG, WINDOW_BASE | BASE_WRITE_LOW_BITS);
    uint32_t base_rb = rd32(SEP_LOCAL_BASE_ADDR_REG);
    if (alt_rb != ALT_WINDOW_BASE) {
        sep_mbx_puts("FAIL: alias CSR is not writable, alt readback=");
        sep_mbx_puthex(alt_rb);
        sep_mbx_putc('\n');
        errors++;
    } else if (base_rb != WINDOW_BASE) {
        sep_mbx_puts("FAIL: alias CSR readback base=");
        sep_mbx_puthex(base_rb);
        sep_mbx_putc('\n');
        errors++;
    } else {
        sep_mbx_puts("CHK-CSR PASS: SEP_LOCAL_BASE writable (wrote 0xe0000fff, read 0xe0000000), "
                     "restored (wrote 0xd0000fff, read 0xd0000000) (768MiB window -> "
                     "0x10000000)\n");
    }

    // CHK-LSU-WR: write THROUGH the alias, read back at the physical target.
    wr32(ALIAS_FOR(LSU_WR_PHYS), MARK_LSU_WR);
    uint32_t wr_seen = rd32(LSU_WR_PHYS);
    if (wr_seen != MARK_LSU_WR) {
        sep_mbx_puts("FAIL: LSU alias write not at phys target, got ");
        sep_mbx_puthex(wr_seen);
        sep_mbx_putc('\n');
        errors++;
    } else {
        sep_mbx_puts("CHK-LSU-WR PASS: write@0xd0000308 -> phys 0x10000308 == marker\n");
    }

    // CHK-LSU-RD: write at the physical target, read THROUGH the alias.
    wr32(LSU_RD_PHYS, MARK_LSU_RD);
    uint32_t rd_seen = rd32(ALIAS_FOR(LSU_RD_PHYS));
    if (rd_seen != MARK_LSU_RD) {
        sep_mbx_puts("FAIL: LSU alias read != phys target, got ");
        sep_mbx_puthex(rd_seen);
        sep_mbx_putc('\n');
        errors++;
    } else {
        sep_mbx_puts("CHK-LSU-RD PASS: read@0xd0000310 -> phys 0x10000310 == marker\n");
    }

    // CHK-BASE-LIVE: with the alternate base programmed, a write through that
    // window must land in SRAM. A remapper hardwired at the operating base would
    // send it elsewhere.
    wr32(SEP_LOCAL_BASE_ADDR_REG, ALT_WINDOW_BASE | BASE_WRITE_LOW_BITS);
    wr32(ALIAS_ALT(LSU_BASE_PHYS), MARK_BASE_LIVE);
    uint32_t base_seen = rd32(LSU_BASE_PHYS);
    wr32(SEP_LOCAL_BASE_ADDR_REG, WINDOW_BASE | BASE_WRITE_LOW_BITS);
    if (base_seen != MARK_BASE_LIVE) {
        sep_mbx_puts("FAIL: alias remapper ignored programmed base, phys got ");
        sep_mbx_puthex(base_seen);
        sep_mbx_putc('\n');
        errors++;
    } else {
        sep_mbx_puts("CHK-BASE-LIVE PASS: write@0xe0000318 with base written 0xe0000fff -> "
                     "phys 0x10000318 == marker (remapper consumes SEP_LOCAL_BASE)\n");
    }

    // CHK-IFU: place a leaf function in SRAM, then CALL it through the alias so the
    // IFU fetch is remapped. fence.i flushes any stale prefetch before the fetch.
    wr32(IFU_FN_PHYS + 0, INSN_LI_A0_42);
    wr32(IFU_FN_PHYS + 4, INSN_RET);
    __asm__ volatile("fence rw, rw" ::: "memory");
    __asm__ volatile(".word 0x0000100f" ::: "memory"); // fence.i (sync IFU)
    fn_t fn = (fn_t)ALIAS_FOR(IFU_FN_PHYS);
    int ifu_ret = fn();
    if (ifu_ret != IFU_RET_VAL) {
        sep_mbx_puts("FAIL: IFU alias fetch returned ");
        sep_mbx_puthex((uint32_t)ifu_ret);
        sep_mbx_putc('\n');
        errors++;
    } else {
        sep_mbx_puts("CHK-IFU PASS: call@0xd0000000 -> IFU fetch remapped to "
                     "phys 0x10000000 -> returned 42\n");
    }

    errors += umode_leg();
    ubase_ifu_leg();
    errors += contend_leg();

    if (errors == 0) {
        sep_mbx_puts("PASS: CPU IFU+LSU local-alias-remap verified\n");
    }
    return errors;
}
