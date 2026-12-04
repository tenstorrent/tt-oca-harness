/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/* SEP BL1 entry, called by the SEP Boot ROM's BL1 handoff with the ROM's stack.
 *
 * .data runs from DCCM but ships in the ICCM image, which the LSU cannot read, so it is copied
 * from the ROM's SRAM copy of the image: bl0_state.bl1_image_src_addr plus .data's offset in
 * the image. Then .bss is cleared and main runs. main does not return; if it does, the hart
 * stops here.
 */

#include "bl1_state.h"

    .section .text.init, "ax"
    .globl _start
_start:
    li      t0, BL1_IMAGE_SRC_PTR_ADDR
    lw      t0, 0(t0)
    la      t1, __data_load_start
    li      t2, 0xC0000000
    sub     t1, t1, t2
    add     t0, t0, t1
    la      t1, __data_start
    la      t2, __data_end
1:  bgeu    t1, t2, 2f
    lw      t3, 0(t0)
    sw      t3, 0(t1)
    addi    t0, t0, 4
    addi    t1, t1, 4
    j       1b

2:  la      t1, __bss_start
    la      t2, __bss_end
3:  bgeu    t1, t2, 4f
    sw      zero, 0(t1)
    addi    t1, t1, 4
    j       3b

4:  call    main
5:  wfi
    j       5b
