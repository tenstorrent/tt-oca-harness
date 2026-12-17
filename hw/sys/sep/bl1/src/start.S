/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/* SEP BL1 entries.
 *
 * _start, from the SEP Boot ROM's BL1 handoff. The stack starts directly below bl1_state, so
 * it cannot grow into it, and the trap vector becomes bl1_trap before anything else runs.
 * .bss is cleared next. .data runs from DCCM but ships in the ICCM image, which the LSU cannot
 * read, so it is then copied from the ROM's SRAM copy of the image:
 * bl0_state.bl1_image_src_addr plus .data's offset in the image. Then main runs. main does not
 * return; if it does, the hart stops here.
 *
 * bl1_warm_entry, from the ROM's warm-reset dispatch. DCCM has survived the reset, so .data
 * and .bss are kept as they were; only the stack and the trap vector are set again.
 *
 * bl1_trap, the trap vector: it points mtvec at bl1_halt, so a second trap stops the hart,
 * then sets a fresh stack and reports the trap through bl1_trap_main().
 */

#include "bl1_state.h"

    .section .text.init, "ax"
    .globl _start
_start:
    li      sp, BL1_STATE_ADDR
    la      t0, bl1_trap
    csrw    mtvec, t0
    la      t1, __bss_start
    la      t2, __bss_end
1:  bgeu    t1, t2, 2f
    sw      zero, 0(t1)
    addi    t1, t1, 4
    j       1b

2:  li      t0, BL1_IMAGE_SRC_PTR_ADDR
    lw      t0, 0(t0)
    la      t1, __data_load_start
    li      t2, 0xC0000000
    sub     t1, t1, t2
    add     t0, t0, t1
    la      t1, __data_start
    la      t2, __data_end
3:  bgeu    t1, t2, 4f
    lw      t3, 0(t0)
    sw      t3, 0(t1)
    addi    t0, t0, 4
    addi    t1, t1, 4
    j       3b

4:  call    main
    j       bl1_halt

    .text
    .globl bl1_warm_entry
    .balign 4
bl1_warm_entry:
    li      sp, BL1_STATE_ADDR
    la      t0, bl1_halt
    csrw    mtvec, t0
    call    bl1_warm_main

    .balign 4
bl1_trap:
    la      t0, bl1_halt
    csrw    mtvec, t0
    li      sp, BL1_STATE_ADDR
    csrr    a0, mcause
    call    bl1_trap_main

    /* A trap here, or a return from a C entry, stops the hart with interrupts off. */
    .balign 4
bl1_halt:
    csrci   mstatus, 8
5:  wfi
    j       5b
