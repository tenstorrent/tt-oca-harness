# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""UART 16550 release and masking of a latched reception timeout.

Each leg starts from a fresh FIFO-mode reception timeout (FIFOs enabled,
IER.ERBFI=1, one character received, four idle character times, IIR id 6 and
irq high) and then applies one software action:

(a) FCR.FIFO_ENABLE=0                        -> CHK-TO-FIFODIS
(b) FCR.RCVR_FIFO_RESET=1 with FIFOs enabled -> CHK-TO-RXRST
(c) IER=0 with FIFOs enabled                 -> CHK-TO-IERMASK, then
    IER.ERBFI=1 again                        -> CHK-TO-IERUNMASK

``../doc/architecture.adoc`` (interrupt service table): a receive FIFO reset or
a change of FCR.FIFO_ENABLE clears the latched timeout, and IER.ERBFI controls
it. So (a) and (b) leave no interrupt pending, (c) drops irq while the latch
stays set, and re-enabling ERBFI reports it again until an RBR read releases
it (control). Every mismatch is collected and reported together.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles
from uart_16550_base_test import (
    MAIN,
    TIMEOUT_CHAR_CNT,
    WO,
    Uart16550Tb,
)

IIR_TIMEOUT_LOW_NIBBLE = 0xC  # INTERRUPT_PENDING=0, INTERRUPT_ID=6
IIR_NONE_FIFO_OFF = 0x01  # FIFOS_ENABLED=0, INTERRUPT_PENDING=1
IIR_NONE_FIFO_ON = 0xC1  # FIFOS_ENABLED=3, INTERRUPT_PENDING=1


async def observe(tb: Uart16550Tb, tag: str) -> tuple[int, int]:
    """Return (IIR byte, irq) after a few settle cycles."""
    await ClockCycles(tb.dut.clk, 10)
    irq = int(tb.dut.irq.value)
    iir = await tb.read_iir()
    tb.log.info(
        "%s iir=0x%02x (id=0x%x pending=%d) irq=%d",
        tag,
        iir.val & 0xFF,
        iir.f.interrupt_id,
        iir.f.interrupt_pending,
        irq,
    )
    return iir.val & 0xFF, irq


async def arm_timeout(tb: Uart16550Tb, leg: str) -> None:
    """Fresh FIFO-mode timeout: one character, then four idle character times."""
    await tb.reset()
    await tb.configure(fifos=True)
    ier = MAIN.UART_16550_MAIN_IER_reg_u()
    ier.f.erbfi = 1
    await tb.write(MAIN.IER_REG_ADDR, ier.val)
    await tb.send_chars([0x5A])
    await tb.wait_frames(1)
    await tb.wait_frames(TIMEOUT_CHAR_CNT)
    iir, irq = await observe(tb, f"{leg} armed")
    assert irq == 1, f"{leg}: timeout precondition: irq not raised"
    assert (iir & 0xF) == IIR_TIMEOUT_LOW_NIBBLE, (
        f"{leg}: timeout precondition: IIR low nibble 0x{iir & 0xF:x}, expected 0xC"
    )


async def fcr_write(tb: Uart16550Tb, *, fifo_enable: int, rcvr_fifo_reset: int = 0) -> None:
    fcr = WO.UART_16550_MAIN_WO_FCR_reg_u()
    fcr.f.fifo_enable = fifo_enable
    fcr.f.rcvr_fifo_reset = rcvr_fifo_reset
    await tb.write(WO.FCR_REG_ADDR, fcr.val)


@cocotb.test()
async def uart_16550_timeout_latch_release_test(dut) -> None:
    tb = Uart16550Tb(dut, name="uart_16550_timeout_latch_release_test")
    await tb.start()
    fails: list[str] = []

    def check(tag: str, iir: int, irq: int, exp_iir: int, exp_irq: int) -> None:
        line = f"{tag} iir=0x{iir:02x} irq={irq} expected iir=0x{exp_iir:02x} irq={exp_irq}"
        tb.log.info(line)
        if (iir, irq) != (exp_iir, exp_irq):
            fails.append(line)

    # ---- leg (a): FIFO_ENABLE=0 after a latched timeout ------------------
    await arm_timeout(tb, "leg-a")
    await fcr_write(tb, fifo_enable=0)
    await tb.wait_frames(1)
    check("CHK-TO-FIFODIS", *await observe(tb, "leg-a after FIFO_ENABLE=0"), IIR_NONE_FIFO_OFF, 0)

    # ---- leg (b): RCVR_FIFO_RESET with FIFOs enabled ---------------------
    await arm_timeout(tb, "leg-b")
    await fcr_write(tb, fifo_enable=1, rcvr_fifo_reset=1)
    await tb.wait_frames(1)
    check("CHK-TO-RXRST", *await observe(tb, "leg-b after RCVR_FIFO_RESET"), IIR_NONE_FIFO_ON, 0)

    # ---- leg (c): IER=0 masks, IER.ERBFI=1 reports it again --------------
    await arm_timeout(tb, "leg-c")
    await tb.write(MAIN.IER_REG_ADDR, 0)
    check("CHK-TO-IERMASK", *await observe(tb, "leg-c after IER=0"), IIR_NONE_FIFO_ON, 0)
    ier = MAIN.UART_16550_MAIN_IER_reg_u()
    ier.f.erbfi = 1
    await tb.write(MAIN.IER_REG_ADDR, ier.val)
    check("CHK-TO-IERUNMASK", *await observe(tb, "leg-c after IER.ERBFI=1"), 0xCC, 1)

    # ---- control: FIFOs enabled, RBR read --------------------------------
    await tb.read(MAIN.RBR_REG_ADDR)
    check("CHK-TO-CTRL", *await observe(tb, "control after RBR read"), IIR_NONE_FIFO_ON, 0)

    assert not fails, "CHK-TO FAIL:\n" + "\n".join(fails)
    tb.log.info("uart_16550_timeout_latch_release_test PASSED")
