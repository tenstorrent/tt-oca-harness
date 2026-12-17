// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// SEP CPU LSU local-alias twin test. The 768 MiB window at SEP_LOCAL_BASE_ADDR
// (reset 0xD000_0000) rewrites to 0x1000_0000 (hw/sys/sep/doc/fabric.adoc,
// "Address Remapping"), so an alias address answers as its direct twin. After
// the reset-base accesses the firmware moves the window to the patched base,
// repeats the scratch and SPI CSID twins and a marker write through the moved
// window, and restores the reset base. The test draws the moved base 16 MiB
// aligned in [0xD100_0000, 0xEF00_0000], inside the legal range of
// hw/sys/sep/doc/cpu.adoc ("SEP_LOCAL_BASE_ADDR", 0xD000_0000 to 0xFFFF_FFFF).
//
// Bus-error leg (hw/sys/sep/doc/cpu.adoc, alias window): with the window moved
// to the patched base, an address in 0xD000_0000 to 0xFFFF_FFFF below the new
// window reaches no target. The firmware loads from and stores to the reset-base
// alias of the scratch word, and fetches at the reset-base alias of a two-word
// SRAM routine. Each access is armed: the NMI handler records the bus-error NMI
// of the load and the store, the mtvec handler records the fetch exception and
// resumes after the fetch. The same three accesses at the moved alias of the
// same words are the controls. The leg runs before the seed writes, so its SRAM
// writes and fetches precede the SRAM accesses that the test pairs with them.
//
// Unmapped-alias leg (hw/sys/sep/doc/cpu.adoc, alias window): with the window
// back at its reset base, the alias 0xDF00_0000 rewrites to 0x1F00_0000, a
// Reserved row of the SEP Local region that answers DECERR. The firmware loads
// from and stores to it, each armed: the NMI handler records the bus-error NMI.
//
// The firmware only drives the accesses and prints what it read. The cocotb
// test sep_cpu_lsu_alias_window_twin_test seeds the values, patches them into
// g_twin_params, and grades every printed value against them. main() returns
// a non-zero error count only when the parameter block is not the patched
// one, so a stale image cannot pass.
//
// Console lines (one per access group):
//   TWIN-PARAMS scratch=<v> csid=<v> sram_start=<v> sram_end=<v> marker=<v>
//               local_base=<v> moved_base=<v> moved_marker=<v>
//   TWIN-ATTR word=<addr> alias=<addr> neutral=<addr> mrac_side_effect=<v>
//             mrac_cacheable=<v> mrac_neutral=<v> mrac_restored=<v>
//                                          mrac read back around the attribute accesses
//   TWIN-BUSERR-CTL base=<v> readback=<v> ld=<v> st=<v> fn=<v> nmi=<n> traps=<n>
//                                          moved-alias load, store readback, fetch
//   TWIN-BUSERR kind=<ld|st|if> addr=<addr> n=<n> mcause=<v> addr_csr=<v> mepc=<v>
//               scratch=<v>                one armed access outside the moved window
//   TWIN-BUSERR-RESTORE readback=<v>       CSR read back after the reset base write
//   TWIN-UNMAPPED kind=<ld|st> addr=<addr> n=<n> mcause=<v> addr_csr=<v>
//                                          one armed access to the unmapped alias
//   TWIN unit=<name> d1=<v> a=<v> d2=<v>   static word: direct, alias, direct
//   TWIN unit=<name> d1=<v> a=<v>          SRAM word: direct, alias
//   TWIN-WR alias=<addr> direct=<v>        marker write through the alias
//   TWIN-MOVED-BASE base=<v> readback=<v>  moved base written, CSR read back
//   TWIN-MOVED unit=<name> d1=<v> a=<v> d2=<v>
//                                          static word: direct, moved alias, direct
//   TWIN-MOVED-WR alias=<addr> direct=<v>  marker write through the moved alias
//   TWIN-MOVED-RESTORE readback=<v>        CSR read back after the reset base write
//   TWIN-NMI-STRAY n=<n> mcause=<v>        NMIs taken while no access was armed

#include <stdint.h>

#include "sep.h"
#include "sep_mailbox.h"
#include "sep_outbound_filter.h"

#define TWIN_PARAM_MAGIC 0xA7C1D3E5u

#define WINDOW_BASE SEP_CPU_CTRL__SEP_LOCAL_BASE_ADDR_reset
#define LOCAL_BASE_REG SEP_TOP_SEP_CPU_CTRL_SEP_LOCAL_BASE_ADDR_BASE_ADDR
#define SRAM_BASE SEP_TOP_SEP_SRAM_BASE_ADDR
#define SRAM_SIZE SEP_TOP_SEP_SRAM_SIZE
// The alias window maps onto the local region (hw/sys/sep/doc/fabric.adoc, SEP
// CPU local-alias traffic). The test patches the first direct address of that
// region, SEP_TOP_REG_MAP_BASE_ADDR of the generated map, into g_twin_params[6].
#define ALIAS_OF(direct) ((direct) + (WINDOW_BASE - g_twin_params[6]))
// Alias of a direct address with the window at the moved base g_twin_params[7].
#define MOVED_OF(direct) ((direct) + (g_twin_params[7] - g_twin_params[6]))

// One static word per unit class. The cold scratch word and the SPI host CSID
// are writable; SEP_VERSION_ID and COMPONENT_ID are read-only; AES
// CTRL_SHADOWED is read only, because a write that AES ignores while it is
// not idle has no stated result.
#define SCRATCH_WORD SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR(3)
#define AES_WORD SEP_TOP_AES_CTRL_SHADOWED_BASE_ADDR
#define SYS_CSR_WORD SEP_TOP_SEP_CPU_CTRL_SEP_VERSION_ID_BASE_ADDR
#define SPI_WORD SEP_TOP_SPI_CONTROLLER_CSID_BASE_ADDR
#define ESRC_WORD SEP_TOP_ENTROPY_SOURCE_COMPONENT_ID_BASE_ADDR
#define SRAM_START_WORD SRAM_BASE
#define SRAM_END_WORD (SRAM_BASE + SRAM_SIZE - 4u)
// SRAM word of the LSU attribute accesses. It is 8-byte aligned, so a cacheable
// access, which the core issues 8-byte aligned, keeps its address, and it is
// neither SRAM word of the twin. Must equal _ATTR_OFF of the cocotb test.
#define ATTR_WORD (SRAM_BASE + 0x40u)
// SRAM word of the accesses with region 0xD neither cacheable nor side-effect.
// Must equal _ATTR_NEUTRAL_OFF of the cocotb test.
#define ATTR_NEUTRAL_WORD (SRAM_BASE + 0x48u)
// SRAM routine of the bus-error leg: "li a0, 42; ret". Must equal _CODE_OFF of
// the cocotb test.
#define CODE_WORD (SRAM_BASE + 0x80u)
#define INSN_LI_A0_42 0x02A00513u
#define INSN_RET 0x00008067u
#define CODE_RET_VAL 42u

// mrac (CSR 0x7C0) holds two bits per 256 MiB region r, bit 2r cacheable and
// bit 2r+1 side-effect. MRAC_BOOT is the crt0 value: every region side-effect
// except region 0xC. MRAC_CACHEABLE also makes region 0xD (the alias window at
// its reset base) cacheable and not side-effect; MRAC_NEUTRAL makes region 0xD
// neither cacheable nor side-effect. Each must equal the cocotb test constant.
#define MRAC_BOOT 0xA8AAAAAAu
#define MRAC_CACHEABLE 0xA4AAAAAAu
#define MRAC_NEUTRAL 0xA0AAAAAAu

#define CSR_MDSEAC 0xFC0
#define CSR_MDEAU 0xBC0
#define NMI_VEC_ADDR SEP_TOP_SEP_CPU_CTRL_SEP_NMI_VEC_BASE_ADDR
// Bounds the wait for the imprecise NMI after an armed access.
#define NMI_WAIT_LIMIT 1000u
// Markers of the bus-error leg: the control store through the moved alias, and
// the store outside the window, which must not reach the scratch word.
#define BUSERR_CTL_MARK 0xC7A11E55u
#define BUSERR_ST_MARK 0x0DEC0E44u
// Offset of the unmapped-alias accesses from the reset base: the alias of
// 0x1F00_0000. Must equal _UNMAPPED_OFF of the cocotb test.
#define UNMAPPED_OFF 0x0F000000u
#define UNMAPPED_ST_MARK 0x0DEC0F1Fu

#define CSR_READ(n) \
    ({ \
        uint32_t v_; \
        __asm__ volatile("csrr %0, " #n : "=r"(v_)::"memory"); \
        v_; \
    })
#define CSR_WRITE(n, v) __asm__ volatile("csrw " #n ", %0" ::"r"(v) : "memory")
#define FENCE() __asm__ volatile("fence" ::: "memory")

// Layout: [0]=magic, [1]=scratch value, [2]=CSID value, [3]=SRAM start-word
// value, [4]=SRAM last-word value, [5]=marker, [6]=local region base,
// [7]=moved window base, [8]=marker through the moved window. The test patches
// the block from the run seed and the generated map; the committed defaults
// keep a standalone directed image.
volatile uint32_t g_twin_params[9] = {
    TWIN_PARAM_MAGIC, 0x5C7A7C11u, 0x0000C51Du, 0x5A7A0001u, 0x5A7AFFFCu,
    0x3A7CE7EDu,      0x10000000u, 0xE0000000u, 0x030BE7EDu,
};

// Written by the handlers. An NMI counts toward an access only while that
// access has armed g_nmi_armed; any other NMI is stray.
static volatile uint32_t g_nmi_armed;
static volatile uint32_t g_nmi_n, g_nmi_mcause, g_nmi_mdseac;
static volatile uint32_t g_nmi_stray, g_nmi_stray_mcause;
static volatile uint32_t g_trap_n, g_trap_mcause, g_trap_mepc;

// Records the NMI and returns to the interrupted code. Writing mdeau unlocks
// mdseac; until then the core raises no NMI for a later D-bus error.
__attribute__((interrupt("machine"), aligned(4), used)) static void twin_nmi(void) {
    uint32_t mcause = CSR_READ(mcause);
    uint32_t mdseac;
    __asm__ volatile("csrr %0, %1" : "=r"(mdseac) : "i"(CSR_MDSEAC));
    __asm__ volatile("csrw %0, zero" ::"i"(CSR_MDEAU));
    if (!g_nmi_armed) {
        g_nmi_stray++;
        g_nmi_stray_mcause = mcause;
        return;
    }
    g_nmi_n++;
    g_nmi_mcause = mcause;
    g_nmi_mdseac = mdseac;
}

// Records the exception and resumes at the address fetch_at() left in mscratch.
__attribute__((interrupt("machine"), aligned(4), used)) static void twin_trap(void) {
    g_trap_n++;
    g_trap_mcause = CSR_READ(mcause);
    g_trap_mepc = CSR_READ(mepc);
    CSR_WRITE(mepc, CSR_READ(mscratch));
}

static inline void wr32(uint32_t addr, uint32_t v) {
    *(volatile uint32_t *)addr = v;
}

static inline uint32_t rd32(uint32_t addr) {
    return *(volatile uint32_t *)addr;
}

static void put_kv(const char *key, uint32_t v) {
    sep_mbx_puts(key);
    sep_mbx_puthex(v);
}

static void twin_static(const char *tag, const char *name, uint32_t direct, uint32_t alias) {
    uint32_t d1 = rd32(direct);
    uint32_t a = rd32(alias);
    uint32_t d2 = rd32(direct);
    sep_mbx_puts(tag);
    sep_mbx_puts(" unit=");
    sep_mbx_puts(name);
    put_kv(" d1=", d1);
    put_kv(" a=", a);
    put_kv(" d2=", d2);
    sep_mbx_puts("\n");
}

// Calls the routine at addr and returns its a0. A fetch exception resumes after
// the call, with a0 still 0.
static uint32_t fetch_at(uint32_t addr) {
    register uint32_t a0 __asm__("a0") = 0;
    __asm__ volatile("la t0, 1f\n"
                     "csrw mscratch, t0\n"
                     "jalr ra, 0(%1)\n"
                     "1:\n"
                     : "+r"(a0)
                     : "r"(addr)
                     : "t0", "ra", "memory");
    return a0;
}

static void nmi_arm(void) {
    g_nmi_n = 0;
    g_nmi_mcause = 0;
    g_nmi_mdseac = 0;
    g_nmi_armed = 1;
}

static void nmi_wait_disarm(void) {
    for (uint32_t i = 0; i < NMI_WAIT_LIMIT && g_nmi_n == 0; i++) {
    }
    g_nmi_armed = 0;
}

static void put_buserr(const char *kind, uint32_t addr, uint32_t n, uint32_t mcause,
                       uint32_t addr_csr, uint32_t mepc) {
    sep_mbx_puts("TWIN-BUSERR kind=");
    sep_mbx_puts(kind);
    put_kv(" addr=", addr);
    put_kv(" n=", n);
    put_kv(" mcause=", mcause);
    put_kv(" addr_csr=", addr_csr);
    put_kv(" mepc=", mepc);
    put_kv(" scratch=", rd32(SCRATCH_WORD));
    sep_mbx_puts("\n");
}

// Bus-error leg. The window moves to g_twin_params[7]; the moved alias of a
// word is inside it and the reset-base alias is below it.
static void buserr_leg(void) {
    uint32_t nmi_vec;
    __asm__ volatile("lla %0, twin_nmi" : "=r"(nmi_vec));
    wr32(NMI_VEC_ADDR, nmi_vec);
    uint32_t mtvec_saved = CSR_READ(mtvec);
    uint32_t trap_vec;
    __asm__ volatile("lla %0, twin_trap" : "=r"(trap_vec));
    CSR_WRITE(mtvec, trap_vec);

    wr32(CODE_WORD + 0u, INSN_LI_A0_42);
    wr32(CODE_WORD + 4u, INSN_RET);
    FENCE();
    __asm__ volatile(".word 0x0000100f" ::: "memory"); // fence.i

    wr32(LOCAL_BASE_REG, g_twin_params[7]);
    uint32_t base_rb = rd32(LOCAL_BASE_REG);

    // Controls: load, store and fetch at the moved alias, armed.
    nmi_arm();
    g_trap_n = 0;
    wr32(MOVED_OF(SCRATCH_WORD), BUSERR_CTL_MARK);
    FENCE();
    uint32_t ctl_ld = rd32(MOVED_OF(SCRATCH_WORD));
    uint32_t ctl_st = rd32(SCRATCH_WORD);
    uint32_t ctl_fn = fetch_at(MOVED_OF(CODE_WORD));
    nmi_wait_disarm();
    uint32_t ctl_nmi = g_nmi_n;
    uint32_t ctl_traps = g_trap_n;

    // Load outside the window.
    uint32_t out = ALIAS_OF(SCRATCH_WORD);
    nmi_arm();
    (void)rd32(out);
    nmi_wait_disarm();
    uint32_t ld_n = g_nmi_n, ld_mc = g_nmi_mcause, ld_a = g_nmi_mdseac;

    // Store outside the window.
    nmi_arm();
    wr32(out, BUSERR_ST_MARK);
    FENCE();
    nmi_wait_disarm();
    uint32_t st_n = g_nmi_n, st_mc = g_nmi_mcause, st_a = g_nmi_mdseac;

    // Fetch outside the window.
    uint32_t out_fn = ALIAS_OF(CODE_WORD);
    g_trap_n = 0;
    g_trap_mcause = 0;
    g_trap_mepc = 0;
    (void)fetch_at(out_fn);
    uint32_t if_n = g_trap_n, if_mc = g_trap_mcause, if_epc = g_trap_mepc;

    wr32(LOCAL_BASE_REG, WINDOW_BASE);
    uint32_t restore_rb = rd32(LOCAL_BASE_REG);
    CSR_WRITE(mtvec, mtvec_saved);

    put_kv("TWIN-BUSERR-CTL base=", g_twin_params[7]);
    put_kv(" readback=", base_rb);
    put_kv(" ld=", ctl_ld);
    put_kv(" st=", ctl_st);
    put_kv(" fn=", ctl_fn);
    put_kv(" nmi=", ctl_nmi);
    put_kv(" traps=", ctl_traps);
    sep_mbx_puts("\n");
    put_buserr("ld", out, ld_n, ld_mc, ld_a, 0u);
    put_buserr("st", out, st_n, st_mc, st_a, 0u);
    put_buserr("if", out_fn, if_n, if_mc, 0u, if_epc);
    put_kv("TWIN-BUSERR-RESTORE readback=", restore_rb);
    sep_mbx_puts("\n");
}

static void put_unmapped(const char *kind, uint32_t addr, uint32_t n, uint32_t mcause,
                         uint32_t addr_csr) {
    sep_mbx_puts("TWIN-UNMAPPED kind=");
    sep_mbx_puts(kind);
    put_kv(" addr=", addr);
    put_kv(" n=", n);
    put_kv(" mcause=", mcause);
    put_kv(" addr_csr=", addr_csr);
    sep_mbx_puts("\n");
}

// Unmapped-alias leg. The window is at its reset base; the NMI vector of the
// bus-error leg stays installed.
static void unmapped_leg(void) {
    uint32_t a = WINDOW_BASE + UNMAPPED_OFF;
    nmi_arm();
    (void)rd32(a);
    nmi_wait_disarm();
    uint32_t ld_n = g_nmi_n, ld_mc = g_nmi_mcause, ld_a = g_nmi_mdseac;

    nmi_arm();
    wr32(a, UNMAPPED_ST_MARK);
    FENCE();
    nmi_wait_disarm();
    uint32_t st_n = g_nmi_n, st_mc = g_nmi_mcause, st_a = g_nmi_mdseac;

    put_unmapped("ld", a, ld_n, ld_mc, ld_a);
    put_unmapped("st", a, st_n, st_mc, st_a);
}

static void twin_sram(const char *name, uint32_t direct) {
    uint32_t d1 = rd32(direct);
    uint32_t a = rd32(ALIAS_OF(direct));
    sep_mbx_puts("TWIN unit=");
    sep_mbx_puts(name);
    put_kv(" d1=", d1);
    put_kv(" a=", a);
    sep_mbx_puts("\n");
}

int main(void) {
    sep_outbound_filter_init();
    sep_mbx_puts("SEP CPU LSU alias twin test\n");

    if (g_twin_params[0] != TWIN_PARAM_MAGIC) {
        sep_mbx_puts("FAIL: bad twin param magic\n");
        return 1;
    }
    sep_mbx_puts("TWIN-PARAMS");
    put_kv(" scratch=", g_twin_params[1]);
    put_kv(" csid=", g_twin_params[2]);
    put_kv(" sram_start=", g_twin_params[3]);
    put_kv(" sram_end=", g_twin_params[4]);
    put_kv(" marker=", g_twin_params[5]);
    put_kv(" local_base=", g_twin_params[6]);
    put_kv(" moved_base=", g_twin_params[7]);
    put_kv(" moved_marker=", g_twin_params[8]);
    sep_mbx_puts("\n");

    // LSU attribute accesses: one store and one load of ATTR_WORD direct
    // (region 1, side-effect under MRAC_BOOT), then one store and one load of
    // its alias with region 0xD cacheable, then one store and one load of the
    // alias of ATTR_NEUTRAL_WORD with region 0xD neither cacheable nor
    // side-effect, then MRAC_BOOT again. The fences
    // put each access on the bus before the next one and before the mrac
    // change. They run before the seed writes, because the test pairs the
    // SRAM reads of the twin with the last two SRAM writes, and the twin
    // accesses below run under MRAC_BOOT.
    uint32_t mrac_se = CSR_READ(0x7C0);
    wr32(ATTR_WORD, 0x5EFFEC75u);
    FENCE();
    (void)rd32(ATTR_WORD);
    FENCE();
    CSR_WRITE(0x7C0, MRAC_CACHEABLE);
    uint32_t mrac_c = CSR_READ(0x7C0);
    wr32(ALIAS_OF(ATTR_WORD), 0xCAC4EAB1u);
    FENCE();
    (void)rd32(ALIAS_OF(ATTR_WORD));
    FENCE();
    CSR_WRITE(0x7C0, MRAC_NEUTRAL);
    uint32_t mrac_n = CSR_READ(0x7C0);
    wr32(ALIAS_OF(ATTR_NEUTRAL_WORD), 0x0E070A15u);
    FENCE();
    (void)rd32(ALIAS_OF(ATTR_NEUTRAL_WORD));
    FENCE();
    CSR_WRITE(0x7C0, MRAC_BOOT);
    put_kv("TWIN-ATTR word=", ATTR_WORD);
    put_kv(" alias=", ALIAS_OF(ATTR_WORD));
    put_kv(" neutral=", ALIAS_OF(ATTR_NEUTRAL_WORD));
    put_kv(" mrac_side_effect=", mrac_se);
    put_kv(" mrac_cacheable=", mrac_c);
    put_kv(" mrac_neutral=", mrac_n);
    put_kv(" mrac_restored=", CSR_READ(0x7C0));
    sep_mbx_puts("\n");

    buserr_leg();
    unmapped_leg();

    // Seed each writable static word and both SRAM words at the direct address.
    wr32(SCRATCH_WORD, g_twin_params[1]);
    wr32(SPI_WORD, g_twin_params[2]);
    wr32(SRAM_START_WORD, g_twin_params[3]);
    wr32(SRAM_END_WORD, g_twin_params[4]);

    twin_static("TWIN", "scratch", SCRATCH_WORD, ALIAS_OF(SCRATCH_WORD));
    twin_static("TWIN", "aes_word", AES_WORD, ALIAS_OF(AES_WORD));
    twin_static("TWIN", "sys_csr", SYS_CSR_WORD, ALIAS_OF(SYS_CSR_WORD));
    twin_static("TWIN", "spi_word", SPI_WORD, ALIAS_OF(SPI_WORD));
    twin_static("TWIN", "esrc_word", ESRC_WORD, ALIAS_OF(ESRC_WORD));

    twin_sram("sram_start", SRAM_START_WORD);
    twin_sram("sram_end", SRAM_END_WORD);

    // Marker through the alias of the cold scratch word, read at the direct
    // address.
    wr32(ALIAS_OF(SCRATCH_WORD), g_twin_params[5]);
    uint32_t back = rd32(SCRATCH_WORD);
    put_kv("TWIN-WR alias=", ALIAS_OF(SCRATCH_WORD));
    put_kv(" direct=", back);
    sep_mbx_puts("\n");

    // Moved window: program the patched base and read the CSR back, repeat the
    // scratch and SPI CSID twins through it, write a second marker through the
    // moved alias of the scratch word and read it back direct, then restore the
    // reset base.
    wr32(LOCAL_BASE_REG, g_twin_params[7]);
    put_kv("TWIN-MOVED-BASE base=", g_twin_params[7]);
    put_kv(" readback=", rd32(LOCAL_BASE_REG));
    sep_mbx_puts("\n");

    twin_static("TWIN-MOVED", "scratch", SCRATCH_WORD, MOVED_OF(SCRATCH_WORD));
    twin_static("TWIN-MOVED", "spi_word", SPI_WORD, MOVED_OF(SPI_WORD));

    wr32(MOVED_OF(SCRATCH_WORD), g_twin_params[8]);
    back = rd32(SCRATCH_WORD);
    put_kv("TWIN-MOVED-WR alias=", MOVED_OF(SCRATCH_WORD));
    put_kv(" direct=", back);
    sep_mbx_puts("\n");

    wr32(LOCAL_BASE_REG, WINDOW_BASE);
    put_kv("TWIN-MOVED-RESTORE readback=", rd32(LOCAL_BASE_REG));
    sep_mbx_puts("\n");

    put_kv("TWIN-NMI-STRAY n=", g_nmi_stray);
    put_kv(" mcause=", g_nmi_stray_mcause);
    sep_mbx_puts("\n");
    sep_mbx_puts("TWIN-DONE\n");
    return 0;
}
