# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
# KM ROM for the Key Manager error sources of sep_pic_pending_map_walk_rand_test
# (PIC sources 31 and 32). Not rom_main: the leaf needs the recoverable error
# output set alone, then the trap alone, under the control of the SEP firmware.
#
# PicoRV32 is RV32E (x0-x15 only). Do not use x16+.
#
# The image grades nothing. The host test grades the PIC pending bits.
#
#   1. Write RECOVERABLE_ERR = 1. The register drives the recoverable error
#      output (hw/ip/key_manager/regs/km_csr.rdl, RECOVERABLE_ERR).
#   2. Wait for one word in the inbound mailbox (KM_STATUS.INBOUND_EMPTY = 0)
#      and read it. The SEP firmware writes the word after it has read the
#      recoverable error source.
#   3. Write RECOVERABLE_ERR = 0 and read it back, so that the clear lands
#      before the trap.
#   4. EBREAK. Every CPU interrupt is masked out of reset, so the CPU enters
#      the trap state and halts; the unrecoverable error output stays set
#      until the Key Manager CPU is reset
#      (hw/ip/key_manager/doc/architecture.adoc, Unrecoverable Faults).
#
# Build (output committed as ../km_rom_err_src.parhex):
#   make -C hw/sys/sep/dv/cocotb/tests/km_fw ../km_rom_err_src.parhex

#include "key_manager_addr.h"
#include "km_fields.inc"

    .equ RECOV_ERR,       KEY_MANAGER_KMCSR_RECOVERABLE_ERR_BASE_ADDR
    # RECOVERABLE_ERR.recoverable_err is bit 0 (km_csr.rdl).
    .equ RECOV_ERR_SET,   1
    .equ MBOX_BASE,       KEY_MANAGER_MAILBOX_KM_BASE_ADDR
    .equ MBOX_READ_DATA,  (KEY_MANAGER_MAILBOX_KM_KM_READ_DATA_BASE_ADDR - KEY_MANAGER_MAILBOX_KM_BASE_ADDR)
    .equ MBOX_STATUS,     (KEY_MANAGER_MAILBOX_KM_KM_STATUS_BASE_ADDR - KEY_MANAGER_MAILBOX_KM_BASE_ADDR)
    .equ MBOX_INBOUND_EMPTY, KM_MAILBOX_KM__STATUS_REG__INBOUND_EMPTY_bm

    .section .text
    .globl _start
_start:
    # x1 RECOVERABLE_ERR, x2 mailbox base, x3 scratch
    li    x1, RECOV_ERR
    li    x2, MBOX_BASE
    li    x3, RECOV_ERR_SET
    sw    x3, 0(x1)
    # Unbounded poll: the SEP-side wait is bounded and the KM reset hold ends it.
1:  lw    x3, MBOX_STATUS(x2)
    andi  x3, x3, MBOX_INBOUND_EMPTY
    bnez  x3, 1b
    lw    x3, MBOX_READ_DATA(x2)
    sw    x0, 0(x1)
    lw    x3, 0(x1)
    ebreak
2:  j     2b
