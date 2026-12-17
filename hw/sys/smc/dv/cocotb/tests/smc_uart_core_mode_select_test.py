# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The UART mode selectors no leaf drives: FIFOs off, DMA mode 1, line loopback.

On all four wrappers: turn the FIFOs off with a character unread and send two
more through the receiver buffer register, then two back to back so the second
overwrites the unread first without an overrun; select DMA mode 1 with the
receive trigger at four characters and check the reception timeout below the
trigger and the round trip with it reached; then time the reception timeout
on the raw interrupt line with IER.ERBFI set and check that IER 0 masks it. On
wrapper 0, whose receive pad the testbench drives: set MCR.LINE_LOOPBACK, check
the four MSR level bits read 0 and that nothing is received, and burst more
characters than the transmit FIFO holds so it fills and drains.
"""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_uart_core_mode_select_test_seq import smc_uart_core_mode_select_test_seq
from smc_base_test import smc_base_test

# Directed stimulus floor, written out here rather than read back from
# `seq.accesses`: a floor derived from the sequence's own counter shrinks with a
# sequence that silently stopped issuing accesses. Every leg polls, so the real
# count is higher and depends on the baud rate.
#
# 4 wrappers, at least 80 SEP_IN AXI accesses each:
#   UART setup and restore                                              10 + 8
#   receiver-buffer leg: the parked character and its poll, FCR off, IIR,
#     LSR, then per character a THR write, a poll and an RBR read, the
#     drained LSR read, the overwrite pair with its drain poll, two LSR
#     reads and an RBR read, FCR on, IIR and its LSR read    5 + 3 x 2 + 1 + 6 + 3
#   DMA-mode leg: FCR, IER, the timed-out character with its poll, its IIR
#     poll, its RBR read and the drained IIR, then four characters with a
#     drain poll each, one IIR poll, four RBR reads, IER and FCR
#                                                        7 + 2 x 4 + 1 + 4 + 2
#   timed timeout leg: four divisor and format writes, FCR, IER, IIR, LSR,
#     the character and its poll, IIR, IER, IIR, IER, IER, IIR, RBR, IIR,
#     IER                                                            8 + 2 + 9
#
# plus 80 on wrapper 0 for the line-loopback leg: the divisor change, the two
# MCR writes with the two MSR reads of the loopback control, FCR, two MSR
# reads, the quiet character and its drain poll, the 64-character burst and
# the two LSR reads around it, and the MCR restore.
UART_CORE_MODE_SELECT_MIN_CSR_ACCESSES = 4 * 80 + 80


@pyuvm.test()
class smc_uart_core_mode_select_test(smc_base_test):
    """Drive the UART mode selectors no other leaf moves, and check each one."""

    required_evidence = (
        "CHK-UART-DMA-MODE-1",
        "CHK-UART-LINE-LOOPBACK",
        "CHK-UART-RBR-OVERWRITE-NO-OE",
        "CHK-UART-RBR-PATH",
        "CHK-UART-RX-TIMEOUT",
        "CHK-UART-RX-TIMEOUT-4CHAR",
        "CHK-UART-RX-TIMEOUT-ERBFI-MASK",
    )
    min_evidence = 7

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_uart_core_mode_select_test_seq("smc_uart_core_mode_select_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        await self.record_protocol_vip(
            SmcProtocolVipKind.UART_LOG,
            type(self).__name__,
            min_csr_accesses=UART_CORE_MODE_SELECT_MIN_CSR_ACCESSES,
            csr_accesses=seq.accesses,
            proxy=False,
            details=(
                f"{seq.uarts} UARTs, {seq.rbr_bytes} bytes through RBR, "
                f"{seq.dma_bytes} bytes in DMA mode 1, {seq.timeout_legs} timeout legs, "
                f"{seq.overwrite_legs} RBR overwrite legs, {seq.timed_legs} timed timeout legs "
                f"({', '.join(f'w{w}={c:.2f}' for w, c in sorted(seq.timed_chars.items()))} "
                f"character times), "
                f"{seq.line_loopback_legs} line-loopback leg with {seq.burst_bytes} "
                f"burst characters"
            ),
        )
