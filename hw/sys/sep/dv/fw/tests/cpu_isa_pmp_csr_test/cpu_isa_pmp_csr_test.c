// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// RV32 M, C, Zba, Zbb and Zbc instruction results, the Zbs illegal-instruction
// trap, the pmpaddr registers, mrac against a PMP-denied user-mode load, the
// minstret delta of a straight-line block, the mhpmcounter3-6 counts of a
// fixed block, a user-mode store and a user-mode fetch that the PMP denies, the
// firmware-initiated halt through mpmc, and a spin during which the host drives
// the MPC debug and the PMU halt and run requests.
// The last leg takes the RLB, MMWP and MML bits of mseccfg through their rules.
//
// The host (cocotb/tests/cpu/sep_cpu_isa_pmp_csr_test.py) draws the operands,
// the 16 pmpaddr values, the four mrac values and the seeded SRAM words, and
// patches them with the expected results of its instruction model into g_prm
// before reset release. The firmware grades nothing: it prints each result, CSR
// readback and trap record, and the host compares them with its table.
//
// This file is built for RV32I (fw.mk), so the only M, C, Zba, Zbb, Zbc or Zbs
// encodings it retires are the explicit instruction words of exec_op(), of
// the bset step, of instret_block() and of perf_block(). Each such word is written as data
// (.word / .half), so the assembler cannot replace it.
//
// Console lines:
//   M G <leg> / M C <leg>                  leg markers (sep_console_rec.h)
//   ROW i= op= r= / CROW i= op= r=         result of table row i (control rows after bset)
//   ZBS traps= mcause= mepc= pc=           the bset step
//   PMP0 r0..r15= / PMPC i= r0..r15=       pmpaddr readbacks after the drawn and the complement
//   writes
//   PMPX a= v= wtr= wmc= b= btr= bmc= n= ntr= n0= n15= aft= atr= amc=
//                                          pmpaddr16 and pmpaddr63 probes (pmpx_probe)
//   MSECCFG v= traps=
//   MRAC j= v= rb= traps= mcause= mscause= mepc= rok= rden= dword= cfg= addr2=
//                                          user-mode load pass (dword: the denied word that
//                                          machine mode reads after the load)
//   INSTRET r1= r2= pc1= pc2=
//   PERF p= e3..e6= c3..c6= h3..h6=        mhpmevent readback and mhpmcounter3-6 after
//                                          perf_block() (pass p of k_perf_ev; pass 2 holds
//                                          mhpmcounter5 inhibited)
//   PMPW w= cfg= traps= mcause= mscause= mepc= rd= aword= dword=
//                                          user-mode store pass (W bit w on the denied page)
//   PMPE x= cfg= addr1= traps= mcause= mscause= mepc=
//                                          user-mode fetch pass (X bit x on the target page)
//   REQ fwhalt / FWHALT c0= c1= mpmc=
//                                          mcycle before the mpmc halt write and after
//                                          the wake-up, and the mpmc readback
//   REQ halt / HALTSPIN n=                 the spin during which the host drives the MPC
//                                          and PMU halt and run requests
//   SMPA s= v= tr= mc= msc= pc=            one machine-mode access of the Smepmp leg (v: load
//                                          result, or the value a store writes)
//   SMPC s= sec= c0= c1= c2= c3= a0= tr=   mseccfg, pmpcfg0-3, pmpaddr0 and the traps of the
//                                          CSR accesses of that leg so far

#include <stdint.h>

#include "sep.h"
#include "sep_console_rec.h"
#include "sep_mailbox.h"
#include "sep_outbound_filter.h"

#define PRM_MAGIC 0x3529A15Au
#define NROW_MAX 306u
#define NCTRL 5u
#define NPMP 16u
#define NMRAC 4u

enum {
    P_MAGIC = 0,
    P_SEED,
    P_NROW,
    P_CTRL,                          // NCTRL row indices re-run after the bset trap
    P_PMP = P_CTRL + NCTRL,          // 16 drawn pmpaddr values
    P_MRAC = P_PMP + NPMP,           // 4 drawn mrac values
    P_AW = P_MRAC + NMRAC,           // 4 seeded words of the allowed region
    P_DW = P_AW + NMRAC,             // 4 seeded words of the denied region
    P_AREG = P_DW + NMRAC,           // allowed SRAM region base (4 KiB aligned)
    P_DREG,                          // denied SRAM region base (4 KiB aligned)
    P_ROWS,                          // NROW_MAX rows of {op, a, b, expected}
    P_PMPX = P_ROWS + 4u * NROW_MAX, // drawn value for pmpaddr16 and pmpaddr63
    P_NREG,                          // SRAM page that no PMP rule matches (Smepmp leg)
    P_WORDS,
};

volatile uint32_t g_prm[P_WORDS] = {
    [P_MAGIC] = PRM_MAGIC,
};

#define MRAC_BOOT 0xA8AAAAAAu // the crt0 value: regions side-effect except 0xC
#define MSTATUS_MPP 0x1800u
#define PMP_R 0x01u
#define PMP_W 0x02u
#define PMP_X 0x04u
#define PMP_NAPOT 0x18u
#define PMP_L 0x80u

// mseccfg (CSR 0x747) bits.
#define SEC_MML 0x1u
#define SEC_MMWP 0x2u
#define SEC_RLB 0x4u

// mcountinhibit bits 3-6 (mhpmcounter3-6); bits 0 and 2 (mcycle, minstret) at 0.
#define HPM_INHIBIT 0x78u
// mpmc value of the halt write: halt = 1, haltie = 0 (mstatus.mie unchanged).
#define MPMC_HALT 0x1u
// Loop iterations of the spin that the host halts and resumes twice.
#define HALT_SPIN 4000u

#define CSR_READ(n) \
    ({ \
        uint32_t v_; \
        __asm__ volatile("csrr %0, " #n : "=r"(v_)::"memory"); \
        v_; \
    })
#define CSR_WRITE(n, v) __asm__ volatile("csrw " #n ", %0" ::"r"(v) : "memory")

// ---- trap entry: save the caller-saved registers, call trap_c, mret ----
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

// ---- user-mode stub, alone in one 4 KiB ICCM page ----
// run_user(allowed, denied, entry, val) enters user mode at entry with s2 =
// allowed, s3 = denied, t3 = val and t4 = 0. umode_stub loads the allowed word
// into t3, the denied word into t4, and exits with ecall. The trap handler
// returns to umode_return in machine mode.
__asm__(".section .text.umode,\"ax\",@progbits\n"
        ".balign 4096\n"
        ".global umode_stub\n"
        "umode_stub:\n"
        "lw t3, 0(s2)\n"
        "lw t4, 0(s3)\n"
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
        "mv t3, a3\n"
        "li t4, 0\n"
        "csrw mepc, a2\n"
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
void run_user(uint32_t allowed, uint32_t denied, uint32_t entry, uint32_t val);
extern char umode_stub[];
extern char umode_return[];

// ---- user-mode store and fetch stubs, in one 4 KiB ICCM page ----
// umode_store loads the denied word into t4, stores t3 to the allowed word,
// then to the denied word (umode_store_deny), and exits with ecall
// (umode_store_exit). umode_fetch jumps to s3. umode_xtgt, alone in the next
// 4 KiB page, is the fetch target: one ecall.
__asm__(".section .text.umode_wx,\"ax\",@progbits\n"
        ".balign 4096\n"
        ".global umode_store\n"
        "umode_store:\n"
        "lw t4, 0(s3)\n"
        "sw t3, 0(s2)\n"
        ".global umode_store_deny\n"
        "umode_store_deny:\n"
        "sw t3, 0(s3)\n"
        ".global umode_store_exit\n"
        "umode_store_exit:\n"
        "ecall\n"
        ".global umode_fetch\n"
        "umode_fetch:\n"
        "jr s3\n"
        ".balign 4096\n"
        ".global umode_xtgt\n"
        "umode_xtgt:\n"
        "ecall\n"
        ".balign 4096\n"
        ".previous\n");
extern char umode_store[];
extern char umode_fetch[];
extern char umode_xtgt[];

volatile uint32_t g_user_sp;
static volatile uint32_t g_ntrap;
static volatile uint32_t g_mcause, g_mscause, g_mepc, g_t3, g_t4;

void trap_c(uint32_t *frame) {
    uint32_t mc = CSR_READ(mcause);
    uint32_t epc = CSR_READ(mepc);
    uint32_t mst = CSR_READ(mstatus);
    g_mcause = mc;
    g_mscause = CSR_READ(0x7FF);
    g_mepc = epc;
    g_t3 = frame[4];
    g_t4 = frame[5];
    g_ntrap = g_ntrap + 1u;
    if ((mst & MSTATUS_MPP) == 0u) {
        // A trap from user mode returns to umode_return in machine mode.
        CSR_WRITE(mepc, (uint32_t)(uintptr_t)umode_return);
        __asm__ volatile("csrs mstatus, %0" ::"r"(MSTATUS_MPP) : "memory");
    } else {
        // A machine-mode exception resumes after its 32-bit instruction word.
        CSR_WRITE(mepc, epc + 4u);
    }
}

// ---- the instruction rows: rd = rs1 = a0, rs2 = a1 ----
#define ROW_RR(enc) \
    do { \
        register uint32_t ra_ __asm__("a0") = a; \
        register uint32_t rb_ __asm__("a1") = b; \
        __asm__ volatile(".word " #enc : "+r"(ra_) : "r"(rb_) : "memory"); \
        r = ra_; \
    } while (0)
#define ROW_C(enc) \
    do { \
        register uint32_t ra_ __asm__("a0") = a; \
        register uint32_t rb_ __asm__("a1") = b; \
        __asm__ volatile(".half " #enc : "+r"(ra_) : "r"(rb_) : "memory"); \
        r = ra_; \
    } while (0)

static uint32_t __attribute__((noinline)) exec_op(uint32_t op, uint32_t a, uint32_t b) {
    uint32_t r = 0xDEADC0DEu;
    switch (op) {
    case 0:
        ROW_RR(0x02b50533);
        break; // mul a0, a0, a1
    case 1:
        ROW_RR(0x02b51533);
        break; // mulh
    case 2:
        ROW_RR(0x02b52533);
        break; // mulhsu
    case 3:
        ROW_RR(0x02b53533);
        break; // mulhu
    case 4:
        ROW_RR(0x02b54533);
        break; // div
    case 5:
        ROW_RR(0x02b55533);
        break; // divu
    case 6:
        ROW_RR(0x02b56533);
        break; // rem
    case 7:
        ROW_RR(0x02b57533);
        break; // remu
    case 8:
        ROW_C(0x952e);
        break; // c.add a0, a1
    case 9:
        ROW_C(0x1565);
        break; // c.addi a0, -7
    case 10:
        ROW_C(0x8d0d);
        break; // c.sub a0, a1
    case 11:
        ROW_C(0x0536);
        break; // c.slli a0, 13
    case 12:
        ROW_RR(0x20b52533);
        break; // sh1add
    case 13:
        ROW_RR(0x20b54533);
        break; // sh2add
    case 14:
        ROW_RR(0x20b56533);
        break; // sh3add
    case 15:
        ROW_RR(0x40b57533);
        break; // andn
    case 16:
        ROW_RR(0x40b56533);
        break; // orn
    case 17:
        ROW_RR(0x40b54533);
        break; // xnor
    case 18:
        ROW_RR(0x60051513);
        break; // clz a0, a0
    case 19:
        ROW_RR(0x60151513);
        break; // ctz
    case 20:
        ROW_RR(0x60251513);
        break; // cpop
    case 21:
        ROW_RR(0x0ab54533);
        break; // min
    case 22:
        ROW_RR(0x0ab55533);
        break; // minu
    case 23:
        ROW_RR(0x0ab56533);
        break; // max
    case 24:
        ROW_RR(0x0ab57533);
        break; // maxu
    case 25:
        ROW_RR(0x60b51533);
        break; // rol
    case 26:
        ROW_RR(0x60b55533);
        break; // ror
    case 27:
        ROW_RR(0x69855513);
        break; // rev8
    case 28:
        ROW_RR(0x28755513);
        break; // orc.b
    case 29:
        ROW_RR(0x60451513);
        break; // sext.b
    case 30:
        ROW_RR(0x60551513);
        break; // sext.h
    case 31:
        ROW_RR(0x0ab51533);
        break; // clmul
    case 32:
        ROW_RR(0x0ab53533);
        break; // clmulh
    case 33:
        ROW_RR(0x0ab52533);
        break; // clmulr
    default:
        break;
    }
    return r;
}

// bset a0, a0, a1 (Zbs), as a data word at the global label isa_bset.
static void __attribute__((noinline)) exec_bset(void) {
    register uint32_t ra_ __asm__("a0") = 0x11u;
    register uint32_t rb_ __asm__("a1") = 3u;
    __asm__ volatile(".global isa_bset\nisa_bset:\n.word 0x28b51533"
                     : "+r"(ra_)
                     : "r"(rb_)
                     : "memory");
}
extern char isa_bset[];

static uint32_t row(uint32_t i, uint32_t k) {
    return g_prm[P_ROWS + 4u * i + k];
}

static void put_row(const char *kind, uint32_t i) {
    uint32_t r = exec_op(row(i, 0), row(i, 1), row(i, 2));
    sep_mbx_puts(kind);
    rec_hex("i", i);
    rec_hex("op", row(i, 0));
    rec_hex("r", r);
    rec_end();
}

// ---- PMP ----
static void pmp_read_all(uint32_t *r) {
    r[0] = CSR_READ(pmpaddr0);
    r[1] = CSR_READ(pmpaddr1);
    r[2] = CSR_READ(pmpaddr2);
    r[3] = CSR_READ(pmpaddr3);
    r[4] = CSR_READ(pmpaddr4);
    r[5] = CSR_READ(pmpaddr5);
    r[6] = CSR_READ(pmpaddr6);
    r[7] = CSR_READ(pmpaddr7);
    r[8] = CSR_READ(pmpaddr8);
    r[9] = CSR_READ(pmpaddr9);
    r[10] = CSR_READ(pmpaddr10);
    r[11] = CSR_READ(pmpaddr11);
    r[12] = CSR_READ(pmpaddr12);
    r[13] = CSR_READ(pmpaddr13);
    r[14] = CSR_READ(pmpaddr14);
    r[15] = CSR_READ(pmpaddr15);
}

static void pmp_write(uint32_t i, uint32_t v) {
    switch (i) {
    case 0:
        CSR_WRITE(pmpaddr0, v);
        break;
    case 1:
        CSR_WRITE(pmpaddr1, v);
        break;
    case 2:
        CSR_WRITE(pmpaddr2, v);
        break;
    case 3:
        CSR_WRITE(pmpaddr3, v);
        break;
    case 4:
        CSR_WRITE(pmpaddr4, v);
        break;
    case 5:
        CSR_WRITE(pmpaddr5, v);
        break;
    case 6:
        CSR_WRITE(pmpaddr6, v);
        break;
    case 7:
        CSR_WRITE(pmpaddr7, v);
        break;
    case 8:
        CSR_WRITE(pmpaddr8, v);
        break;
    case 9:
        CSR_WRITE(pmpaddr9, v);
        break;
    case 10:
        CSR_WRITE(pmpaddr10, v);
        break;
    case 11:
        CSR_WRITE(pmpaddr11, v);
        break;
    case 12:
        CSR_WRITE(pmpaddr12, v);
        break;
    case 13:
        CSR_WRITE(pmpaddr13, v);
        break;
    case 14:
        CSR_WRITE(pmpaddr14, v);
        break;
    case 15:
        CSR_WRITE(pmpaddr15, v);
        break;
    default:
        break;
    }
}

static void pmp_cfg_zero(void) {
    CSR_WRITE(pmpcfg0, 0u);
    CSR_WRITE(pmpcfg1, 0u);
    CSR_WRITE(pmpcfg2, 0u);
    CSR_WRITE(pmpcfg3, 0u);
}

static void put_list(const uint32_t *r) {
    static const char *const key[NPMP] = {"r0", "r1", "r2",  "r3",  "r4",  "r5",  "r6",  "r7",
                                          "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"};
    for (uint32_t i = 0; i < NPMP; i++) {
        rec_hex(key[i], r[i]);
    }
    rec_end();
}

// Probe pmpaddr16 (CSR 0x3C0) or pmpaddr63 (CSR 0x3EF): write v, read it (b),
// write ~b to pmpaddr0 and pmpaddr15 and read both back (n0, n15), then read
// the probed CSR again (aft). Each access logs its trap count and mcause; a
// read that traps leaves 0 in its register.
#define PMPX_ACCESS(stmt, ntr, mc) \
    do { \
        uint32_t ntrap0_ = g_ntrap; \
        g_mcause = 0u; \
        stmt; \
        ntr = g_ntrap - ntrap0_; \
        mc = g_mcause; \
    } while (0)
#define PMPX_PROBE(csr) \
    do { \
        uint32_t b_ = 0u, a_ = 0u, wt_, wm_, bt_, bm_, at_, am_, nt_, nm_; \
        PMPX_ACCESS(CSR_WRITE(csr, v), wt_, wm_); \
        PMPX_ACCESS(__asm__ volatile("csrr %0, " #csr : "+r"(b_)::"memory"), bt_, bm_); \
        uint32_t n_ = ~b_; \
        PMPX_ACCESS( \
            { \
                CSR_WRITE(pmpaddr0, n_); \
                CSR_WRITE(pmpaddr15, n_); \
            }, \
            nt_, nm_); \
        uint32_t n0_ = CSR_READ(pmpaddr0); \
        uint32_t n15_ = CSR_READ(pmpaddr15); \
        PMPX_ACCESS(__asm__ volatile("csrr %0, " #csr : "+r"(a_)::"memory"), at_, am_); \
        sep_mbx_puts("PMPX"); \
        rec_hex("a", csr); \
        rec_hex("v", v); \
        rec_hex("wtr", wt_); \
        rec_hex("wmc", wm_); \
        rec_hex("b", b_); \
        rec_hex("btr", bt_); \
        rec_hex("bmc", bm_); \
        rec_hex("n", n_); \
        rec_hex("ntr", nt_); \
        rec_hex("n0", n0_); \
        rec_hex("n15", n15_); \
        rec_hex("aft", a_); \
        rec_hex("atr", at_); \
        rec_hex("amc", am_); \
        rec_end(); \
        (void)nm_; \
    } while (0)

static void pmpx_probe(uint32_t v) {
    PMPX_PROBE(0x3C0);
    PMPX_PROBE(0x3EF);
}

// NAPOT pmpaddr of a naturally aligned 4 KiB region.
static uint32_t napot4k(uint32_t base) {
    return (base >> 2) | 0x1FFu;
}

static uint32_t g_ir[4];

static void __attribute__((noinline)) instret_block(uint32_t *out) {
    // 72 instructions between the two minstret reads, no branch: a dependent
    // chain of 39 instructions, the last 8 of them compressed, a load-use pair,
    // and 31 independent instructions.
    __asm__ volatile("mv t5, %0\n"
                     ".global isa_r1\n"
                     "isa_r1:\n"
                     "csrr t3, minstret\n"
                     "addi t1, zero, 3\n"
                     ".rept 30\n addi t1, t1, 5\n .endr\n"
                     ".rept 8\n .half 0x0305\n .endr\n" // c.addi t1, 1
                     "lw t2, 0(t5)\n"
                     "addi t2, t2, 1\n"
                     ".rept 31\n xor t6, t1, t2\n .endr\n"
                     ".global isa_r2\n"
                     "isa_r2:\n"
                     "csrr t4, minstret\n"
                     "sw t3, 0(t5)\n"
                     "sw t4, 4(t5)\n"
                     :
                     : "r"(out)
                     : "t1", "t2", "t3", "t4", "t5", "t6", "memory");
}
extern char isa_r1[], isa_r2[];

// ---- performance counters ----
// Event numbers of mhpmevent3-6 for each pass: 9 multiplications, 10 divisions
// and remainders, 11 loads, 12 stores committed. The second pass rotates them,
// so every counter counts two events. The third pass writes the reserved event
// 100 to mhpmevent4 and 1000, above the highest event, to mhpmevent6, and keeps
// the mcountinhibit bit of mhpmcounter5 set through perf_block().
static const uint32_t k_perf_ev[3][4] = {
    {9u, 10u, 11u, 12u}, {12u, 9u, 10u, 11u}, {9u, 100u, 11u, 1000u}};
static const uint32_t k_perf_inh[3] = {0u, 0u, 0x20u};
static volatile uint32_t g_perf_buf[2];

// Between the two mcountinhibit writes: 5 mul, 3 div, 7 lw and 6 sw. inhibit is
// the mcountinhibit value of the first write (0 enables every counter).
static void __attribute__((noinline)) perf_block(volatile uint32_t *buf, uint32_t inhibit) {
    __asm__ volatile("li a0, 0x12345\n"
                     "li a1, 7\n"
                     "li t1, 0x5a\n"
                     "csrw 0x320, %1\n"
                     ".rept 5\n .word 0x02b50533\n .endr\n" // mul a0, a0, a1
                     ".rept 3\n .word 0x02b54533\n .endr\n" // div a0, a0, a1
                     ".rept 7\n lw t1, 0(%0)\n .endr\n"
                     ".rept 6\n sw t1, 4(%0)\n .endr\n"
                     "csrw 0x320, %2\n"
                     :
                     : "r"(buf), "r"(inhibit), "r"(HPM_INHIBIT)
                     : "a0", "a1", "t1", "memory");
}

static void perf_pass(uint32_t p) {
    const uint32_t *ev = k_perf_ev[p];
    CSR_WRITE(0x320, HPM_INHIBIT);
    CSR_WRITE(0x323, ev[0]);
    CSR_WRITE(0x324, ev[1]);
    CSR_WRITE(0x325, ev[2]);
    CSR_WRITE(0x326, ev[3]);
    CSR_WRITE(0xB03, 0u);
    CSR_WRITE(0xB04, 0u);
    CSR_WRITE(0xB05, 0u);
    CSR_WRITE(0xB06, 0u);
    CSR_WRITE(0xB83, 0u);
    CSR_WRITE(0xB84, 0u);
    CSR_WRITE(0xB85, 0u);
    CSR_WRITE(0xB86, 0u);
    perf_block(g_perf_buf, k_perf_inh[p]);
    uint32_t e3 = CSR_READ(0x323), e4 = CSR_READ(0x324);
    uint32_t e5 = CSR_READ(0x325), e6 = CSR_READ(0x326);
    uint32_t c3 = CSR_READ(0xB03), c4 = CSR_READ(0xB04);
    uint32_t c5 = CSR_READ(0xB05), c6 = CSR_READ(0xB06);
    uint32_t h3 = CSR_READ(0xB83), h4 = CSR_READ(0xB84);
    uint32_t h5 = CSR_READ(0xB85), h6 = CSR_READ(0xB86);
    sep_mbx_puts("PERF");
    rec_hex("p", p);
    rec_hex("e3", e3);
    rec_hex("e4", e4);
    rec_hex("e5", e5);
    rec_hex("e6", e6);
    rec_hex("c3", c3);
    rec_hex("c4", c4);
    rec_hex("c5", c5);
    rec_hex("c6", c6);
    rec_hex("h3", h3);
    rec_hex("h4", h4);
    rec_hex("h5", h5);
    rec_hex("h6", h6);
    rec_end();
}

// ---- firmware-initiated halt ----
// mcycle is read right before the mpmc write and right after it; the host
// wakes the core with a PMU run request once the trace has been quiet.
static void fw_halt(void) {
    uint32_t c0, c1;
    rec_req("fwhalt");
    rec_end();
    __asm__ volatile("csrr %0, mcycle\n"
                     "csrw 0x7C6, %2\n"
                     "csrr %1, mcycle\n"
                     : "=&r"(c0), "=r"(c1)
                     : "r"(MPMC_HALT)
                     : "memory");
    uint32_t mpmc = CSR_READ(0x7C6);
    sep_mbx_puts("FWHALT");
    rec_hex("c0", c0);
    rec_hex("c1", c1);
    rec_hex("mpmc", mpmc);
    rec_end();
}

// ---- user-mode store and fetch denials ----
// Each pass runs the same code at the same addresses; only the W bit (w) of the
// rule on the denied page, or the X bit (x) of the rule on the target page,
// differs. That rule always gives read, so the page always matches a rule.
static void pmp_store_pass(uint32_t w) {
    uint32_t areg = g_prm[P_AREG];
    uint32_t dreg = g_prm[P_DREG];
    uint32_t dw = g_prm[P_DW + w];
    uint32_t dperm = w ? (PMP_R | PMP_W) : PMP_R;
    *(volatile uint32_t *)areg = g_prm[P_AW + w];
    *(volatile uint32_t *)dreg = dw;
    __asm__ volatile("fence" ::: "memory");
    pmp_cfg_zero();
    CSR_WRITE(pmpaddr0, napot4k((uint32_t)(uintptr_t)umode_store));
    CSR_WRITE(pmpaddr1, napot4k(areg));
    CSR_WRITE(pmpaddr2, napot4k(dreg));
    CSR_WRITE(pmpcfg0, ((PMP_NAPOT | dperm) << 16) | ((PMP_NAPOT | PMP_R | PMP_W) << 8) |
                           (PMP_NAPOT | PMP_R | PMP_X));
    uint32_t cfg = CSR_READ(pmpcfg0);
    uint32_t n0 = g_ntrap;
    run_user(areg, dreg, (uint32_t)(uintptr_t)umode_store, ~dw);
    uint32_t nt = g_ntrap - n0;
    pmp_cfg_zero();
    __asm__ volatile("fence" ::: "memory");
    uint32_t aword = *(volatile uint32_t *)areg;
    uint32_t dword = *(volatile uint32_t *)dreg;
    sep_mbx_puts("PMPW");
    rec_hex("w", w);
    rec_hex("cfg", cfg);
    rec_hex("traps", nt);
    rec_hex("mcause", g_mcause);
    rec_hex("mscause", g_mscause);
    rec_hex("mepc", g_mepc);
    rec_hex("rd", g_t4);
    rec_hex("aword", aword);
    rec_hex("dword", dword);
    rec_end();
}

static void pmp_fetch_pass(uint32_t x) {
    uint32_t target = (uint32_t)(uintptr_t)umode_xtgt;
    uint32_t tperm = x ? (PMP_R | PMP_X) : PMP_R;
    pmp_cfg_zero();
    CSR_WRITE(pmpaddr0, napot4k((uint32_t)(uintptr_t)umode_store));
    CSR_WRITE(pmpaddr1, napot4k(target));
    CSR_WRITE(pmpcfg0, ((PMP_NAPOT | tperm) << 8) | (PMP_NAPOT | PMP_R | PMP_X));
    uint32_t cfg = CSR_READ(pmpcfg0);
    uint32_t addr1 = CSR_READ(pmpaddr1);
    uint32_t n0 = g_ntrap;
    run_user(0u, target, (uint32_t)(uintptr_t)umode_fetch, 0u);
    uint32_t nt = g_ntrap - n0;
    pmp_cfg_zero();
    sep_mbx_puts("PMPE");
    rec_hex("x", x);
    rec_hex("cfg", cfg);
    rec_hex("addr1", addr1);
    rec_hex("traps", nt);
    rec_hex("mcause", g_mcause);
    rec_hex("mscause", g_mscause);
    rec_hex("mepc", g_mepc);
    rec_end();
}

static void pmp_wx_leg(void) {
    pmp_store_pass(0u);
    pmp_store_pass(1u);
    pmp_fetch_pass(0u);
    pmp_fetch_pass(1u);
}

// ---- Smepmp ----
// MMWP and MML stay set until a PMP reset, so this leg is the last one, and the
// locked rules of entries 4 to 6 cover everything that the CPU uses after it:
// the ICCM, the DCCM (data, stack, vector table) and the console page, which
// also takes the completion words of crt0.
//
// The probe instructions sit at global labels, so the host knows the mepc of a
// denied access. A load that traps leaves MPROBE_NONE in its result.
#define MPROBE_NONE 0xDEADC0DEu
__asm__(".section .text.mprobe,\"ax\",@progbits\n"
        ".balign 4\n"
        ".global mprobe_load\n"
        "mprobe_load:\n"
        "mv t0, a0\n"
        "mv a0, a1\n"
        ".global mprobe_load_pc\n"
        "mprobe_load_pc:\n"
        "lw a0, 0(t0)\n"
        "ret\n"
        ".global mprobe_store\n"
        "mprobe_store:\n"
        ".global mprobe_store_pc\n"
        "mprobe_store_pc:\n"
        "sw a1, 0(a0)\n"
        "fence\n"
        "ret\n"
        ".previous\n");
uint32_t mprobe_load(uint32_t addr, uint32_t none);
void mprobe_store(uint32_t addr, uint32_t v);

// g_ntrap at the start of the leg plus the traps of the probe accesses.
static uint32_t g_smp_n0;

static void smp_acc(const char *step, uint32_t v, uint32_t n0) {
    uint32_t nt = g_ntrap - n0;
    g_smp_n0 += nt;
    sep_mbx_puts("SMPA");
    rec_str("s", step);
    rec_hex("v", v);
    rec_hex("tr", nt);
    rec_hex("mc", nt ? g_mcause : 0u);
    rec_hex("msc", nt ? g_mscause : 0u);
    rec_hex("pc", nt ? g_mepc : 0u);
    rec_end();
}

static void smp_load(const char *step, uint32_t addr) {
    uint32_t n0 = g_ntrap;
    uint32_t v = mprobe_load(addr, MPROBE_NONE);
    smp_acc(step, v, n0);
}

static void smp_store(const char *step, uint32_t addr, uint32_t v) {
    uint32_t n0 = g_ntrap;
    mprobe_store(addr, v);
    smp_acc(step, v, n0);
}

static void smp_csr(const char *step) {
    uint32_t sec = CSR_READ(0x747);
    uint32_t c0 = CSR_READ(pmpcfg0), c1 = CSR_READ(pmpcfg1);
    uint32_t c2 = CSR_READ(pmpcfg2), c3 = CSR_READ(pmpcfg3);
    uint32_t a0 = CSR_READ(pmpaddr0);
    uint32_t tr = g_ntrap - g_smp_n0;
    sep_mbx_puts("SMPC");
    rec_str("s", step);
    rec_hex("sec", sec);
    rec_hex("c0", c0);
    rec_hex("c1", c1);
    rec_hex("c2", c2);
    rec_hex("c3", c3);
    rec_hex("a0", a0);
    rec_hex("tr", tr);
    rec_end();
}

// NAPOT pmpaddr of a naturally aligned power-of-two region of size bytes.
static uint32_t napot(uint32_t base, uint32_t size) {
    return (base >> 2) | ((size >> 3) - 1u);
}

// Entry 0 holds the rule on page lp, entry 8 the rule on page np and entry 12
// the rule on page mp. The page below np is the other address of entry 0; the
// firmware does not access it.
static void smepmp_leg(void) {
    uint32_t lp = g_prm[P_DREG], mp = g_prm[P_AREG], np = g_prm[P_NREG];
    uint32_t lw = g_prm[P_DW], mw = g_prm[P_DW + 1], nw = g_prm[P_DW + 2];
    uint32_t lp_addr = napot4k(lp), other_addr = napot4k(np - 0x1000u);
    g_smp_n0 = g_ntrap;
    pmp_cfg_zero();
    *(volatile uint32_t *)lp = lw;
    *(volatile uint32_t *)mp = mw;
    *(volatile uint32_t *)np = nw;
    __asm__ volatile("fence" ::: "memory");

    // RLB can be set only while no entry has L = 1.
    CSR_WRITE(0x747, SEC_RLB);
    CSR_WRITE(pmpaddr0, lp_addr);
    CSR_WRITE(pmpcfg0, PMP_NAPOT | PMP_R);
    smp_csr("open");
    smp_store("open_st", lp, ~lw);
    CSR_WRITE(pmpcfg0, PMP_L | PMP_NAPOT | PMP_R);
    smp_csr("lock");
    smp_store("lock_st", lp, lw);
    smp_load("lock_ld", lp);

    CSR_WRITE(pmpcfg0, PMP_L | PMP_NAPOT | PMP_R | PMP_W);
    smp_csr("edit_cfg");
    smp_store("edit_st", lp, lw);
    smp_load("edit_ld", lp);
    CSR_WRITE(pmpaddr0, other_addr);
    smp_csr("edit_addr");
    CSR_WRITE(pmpaddr0, lp_addr);

    CSR_WRITE(0x747, 0u);
    smp_csr("rlb_clr");
    CSR_WRITE(pmpaddr0, other_addr);
    CSR_WRITE(pmpcfg0, PMP_NAPOT | PMP_R);
    smp_csr("locked_wr");
    CSR_WRITE(0x747, SEC_RLB);
    CSR_WRITE(pmpaddr0, other_addr);
    CSR_WRITE(pmpcfg0, PMP_NAPOT | PMP_R);
    smp_csr("rlb_again");

    CSR_WRITE(pmpaddr4, napot(SEP_TOP_SEP_ICCM_BASE_ADDR, SEP_TOP_SEP_ICCM_SIZE));
    CSR_WRITE(pmpaddr5, napot(SEP_TOP_SEP_DCCM_BASE_ADDR, SEP_TOP_SEP_DCCM_SIZE));
    CSR_WRITE(pmpaddr6, napot4k(SEP_STDOUT_ADDR));
    CSR_WRITE(pmpcfg1, ((PMP_L | PMP_NAPOT | PMP_R | PMP_W) << 16) |
                           ((PMP_L | PMP_NAPOT | PMP_R | PMP_W) << 8) |
                           (PMP_L | PMP_NAPOT | PMP_R | PMP_X));

    smp_load("nomatch_ld", np);
    smp_store("nomatch_st", np, ~nw);
    CSR_WRITE(0x747, SEC_MMWP);
    smp_csr("wp_set");
    smp_load("wp_ld", np);
    smp_store("wp_st", np, nw);
    CSR_WRITE(0x747, 0u);
    smp_csr("wp_clr");
    smp_load("wp_clr_ld", np);
    CSR_WRITE(pmpaddr8, napot4k(np));
    CSR_WRITE(pmpcfg2, PMP_NAPOT | PMP_R | PMP_W);
    smp_load("wp_rule_ld", np);

    CSR_WRITE(pmpaddr12, napot4k(mp));
    CSR_WRITE(pmpcfg3, PMP_NAPOT | PMP_R | PMP_W);
    smp_csr("ml_rule");
    smp_load("ml_open_ld", mp);
    CSR_WRITE(0x747, SEC_MML);
    smp_csr("ml_set");
    smp_load("ml_ld", mp);
    smp_store("ml_st", mp, ~mw);
    CSR_WRITE(0x747, 0u);
    CSR_WRITE(pmpcfg3, PMP_L | PMP_NAPOT | PMP_R | PMP_X);
    smp_csr("ml_exec");
    smp_load("ml_clr_ld", mp);
    CSR_WRITE(pmpcfg3, PMP_L | PMP_NAPOT | PMP_R | PMP_W);
    smp_csr("ml_mrule");
    smp_load("ml_mrule_ld", mp);
}

int main(void) {
    sep_outbound_filter_init();
    sep_mbx_puts("SEP CPU ISA PMP CSR test\n");
    uint32_t nrow = g_prm[P_NROW];
    if (g_prm[P_MAGIC] != PRM_MAGIC || nrow == 0u || nrow > NROW_MAX) {
        sep_mbx_puts("FAIL: parameter block not patched\n");
        return 1;
    }
    sep_mbx_puts("SEED");
    rec_hex("seed", g_prm[P_SEED]);
    rec_end();
    sep_mbx_puts("PARAMS");
    rec_hex("rows", nrow);
    rec_hex("areg", g_prm[P_AREG]);
    rec_hex("dreg", g_prm[P_DREG]);
    rec_hex("ustub", (uint32_t)(uintptr_t)umode_stub);
    rec_end();
    rec_mark(0, "setup");
    CSR_WRITE(mtvec, (uint32_t)(uintptr_t)&trap_entry);

    rec_mark(1, "isa");
    for (uint32_t i = 0; i < nrow; i++) {
        put_row("ROW", i);
    }

    rec_mark(1, "zbs");
    uint32_t n0 = g_ntrap;
    exec_bset();
    sep_mbx_puts("ZBS");
    rec_hex("traps", g_ntrap - n0);
    rec_hex("mcause", g_mcause);
    rec_hex("mepc", g_mepc);
    rec_hex("pc", (uint32_t)(uintptr_t)isa_bset);
    rec_end();
    for (uint32_t c = 0; c < NCTRL; c++) {
        put_row("CROW", g_prm[P_CTRL + c]);
    }

    rec_mark(1, "pmp");
    uint32_t rb[NPMP];
    pmp_cfg_zero();
    for (uint32_t i = 0; i < NPMP; i++) {
        pmp_write(i, g_prm[P_PMP + i]);
    }
    pmp_read_all(rb);
    sep_mbx_puts("PMP0");
    put_list(rb);
    for (uint32_t i = 0; i < NPMP; i++) {
        pmp_write(i, ~g_prm[P_PMP + i]);
        pmp_read_all(rb);
        sep_mbx_puts("PMPC");
        rec_hex("i", i);
        put_list(rb);
    }
    pmpx_probe(g_prm[P_PMPX]);
    n0 = g_ntrap;
    uint32_t msec = CSR_READ(0x747);
    sep_mbx_puts("MSECCFG");
    rec_hex("v", msec);
    rec_hex("traps", g_ntrap - n0);
    rec_end();

    rec_mark(1, "mrac");
    uint32_t areg = g_prm[P_AREG];
    uint32_t dreg = g_prm[P_DREG];
    uint32_t upage = (uint32_t)(uintptr_t)umode_stub;
    for (uint32_t j = 0; j < NMRAC; j++) {
        uint32_t aw = g_prm[P_AW + j];
        uint32_t dw = g_prm[P_DW + j];
        CSR_WRITE(0x7C0, g_prm[P_MRAC + j]);
        uint32_t mrb = CSR_READ(0x7C0);
        *(volatile uint32_t *)areg = aw;
        *(volatile uint32_t *)dreg = dw;
        __asm__ volatile("fence" ::: "memory");
        pmp_cfg_zero();
        CSR_WRITE(pmpaddr0, napot4k(upage));
        CSR_WRITE(pmpaddr1, napot4k(areg));
        CSR_WRITE(pmpaddr2, napot4k(dreg));
        CSR_WRITE(pmpcfg0,
                  (PMP_NAPOT << 16) | ((PMP_NAPOT | PMP_R) << 8) | (PMP_NAPOT | PMP_R | PMP_X));
        uint32_t cfg = CSR_READ(pmpcfg0), addr2 = CSR_READ(pmpaddr2);
        n0 = g_ntrap;
        g_mcause = 0u;
        g_t3 = 0u;
        g_t4 = 0u;
        run_user(areg, dreg, upage, 0u);
        uint32_t nt = g_ntrap - n0;
        pmp_cfg_zero();
        uint32_t dword = *(volatile uint32_t *)dreg;
        CSR_WRITE(0x7C0, MRAC_BOOT);
        sep_mbx_puts("MRAC");
        rec_hex("j", j);
        rec_hex("v", g_prm[P_MRAC + j]);
        rec_hex("rb", mrb);
        rec_hex("traps", nt);
        rec_hex("mcause", g_mcause);
        rec_hex("mscause", g_mscause);
        rec_hex("mepc", g_mepc);
        rec_hex("rok", g_t3);
        rec_hex("rden", g_t4);
        rec_hex("dword", dword);
        rec_hex("cfg", cfg);
        rec_hex("addr2", addr2);
        rec_end();
    }

    rec_mark(1, "trace");
    instret_block(g_ir);
    sep_mbx_puts("INSTRET");
    rec_hex("r1", g_ir[0]);
    rec_hex("r2", g_ir[1]);
    rec_hex("pc1", (uint32_t)(uintptr_t)isa_r1);
    rec_hex("pc2", (uint32_t)(uintptr_t)isa_r2);
    rec_end();

    rec_mark(0, "perf");
    perf_pass(0u);
    perf_pass(1u);
    perf_pass(2u);

    rec_mark(0, "pmpwx");
    pmp_wx_leg();

    rec_mark(0, "fwhalt");
    fw_halt();

    rec_mark(0, "halt");
    rec_req("halt");
    rec_end();
    rec_spin(HALT_SPIN);
    sep_mbx_puts("HALTSPIN");
    rec_hex("n", HALT_SPIN);
    rec_end();

    rec_mark(0, "smepmp");
    smepmp_leg();

    rec_mark(0, "end");
    sep_mbx_puts("PASS: CPU ISA PMP CSR\n");
    return 0;
}
