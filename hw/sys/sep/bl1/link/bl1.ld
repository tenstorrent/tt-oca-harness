/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/* SEP BL1: code in ICCM, data in DCCM.
 *
 *   ICCM 0xC0000000, 256 KiB: .text, then the load image of .data
 *   DCCM 0xC0040000, 128 KiB less 512 B: .data and .bss. The top 512 bytes hold
 *        bl1_state (256 B) and, above it, bl0_state's reserve (256 B).
 *
 * The LSU cannot reach ICCM, so everything BL1 loads or stores lives in DCCM, and .rodata is
 * merged into .data. The SEP Boot ROM copies the image into ICCM as one blob; start.S copies
 * .data from the ROM's SRAM copy of that blob, whose address bl0_state carries, at the
 * offset the load address below gives it. BL1 keeps the ROM's stack, which starts just below
 * bl0_state's reserve and grows down: through bl1_state's reserve first, then towards .bss.
 */

OUTPUT_ARCH("riscv")

MEMORY {
    iccm (rx) : ORIGIN = 0xC0000000, LENGTH = 0x40000
    dccm (rw) : ORIGIN = 0xC0040000, LENGTH = 0x1FE00
}

ENTRY(_start)

SECTIONS {
    . = ORIGIN(iccm);

    .text : {
        *(.text.init)
        *(.text)
        *(.text.*)
        . = ALIGN(4);
    } > iccm

    . = ORIGIN(dccm);

    .data : ALIGN(4) {
        __data_start = .;
        *(.rodata)
        *(.rodata.*)
        *(.srodata)
        *(.srodata.*)
        *(.data)
        *(.data.*)
        *(.sdata)
        *(.sdata.*)
        . = ALIGN(4);
        __data_end = .;
    } > dccm AT> iccm
    __data_load_start = LOADADDR(.data);

    .bss (NOLOAD) : ALIGN(4) {
        __bss_start = .;
        *(.bss)
        *(.bss.*)
        *(.sbss)
        *(.sbss.*)
        . = ALIGN(4);
        __bss_end = .;
    } > dccm

    ASSERT(__data_load_start + (__data_end - __data_start) <= ORIGIN(iccm) + LENGTH(iccm),
           "BL1 load image overflows ICCM")
    ASSERT(__bss_end <= ORIGIN(dccm) + LENGTH(dccm),
           "BL1 data overflows its DCCM window and would overlap bl1_state")
}
