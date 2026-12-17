# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Log Engine interrupts: test register, enable gating, clear, real bus errors.

Scenarios:

1. Interrupt test register — each INTR_TEST bit sets its INTR_STATUS bit
   and raises irq while enabled; writing the status bit clears both.
2. Enable gating — a forced status bit with its enable clear leaves irq low
   until the enable is set.
3. Fetch error — a SLVERR injected on the slot's first fetch beat sets
   LOG_FETCH_ERR and irq; the engine still makes one sink write per armed
   byte and clears the length. The bytes after the errored beat, when the
   message has any, arrive in message order. With the engine idle, a
   disable/enable cycle and a status clear leave it able to run a clean
   transfer.
4. Write error — a SLVERR injected on the first UART sink write sets
   LOG_WRITE_ERR and irq; the engine still makes one sink write per armed
   byte, every byte in message order, and the same idle disable/enable
   cycle and clean transfer follow.
5. Fetch error on a three-beat message — scenario 3 with a fixed 24-byte
   message, so the order compare covers the two beats after the errored
   one.
"""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import ClockCycles
from log_engine_base_test import (
    CYCLES_PER_BYTE,
    FETCH_BEAT_BYTES,
    LOG_REGION_ALIGNMENT,
    NUM_LOG_ENTRIES,
    REG,
    WRITE_ADDR,
    LogEngineTb,
    random_seed,
)
from ocah_axi_vip import RESP_SLVERR

SOURCES = ("log_fetch_err", "log_write_err")


def status_word(**bits: int) -> int:
    reg = REG.LOG_ENGINE_INTR_STATUS_reg_u()
    for name, value in bits.items():
        setattr(reg.f, name, value)
    return reg.val


async def wait_status(tb: LogEngineTb, source: str, budget_cycles: int, what: str):
    """Poll INTR_STATUS until ``source`` is set."""
    waited = 0
    while True:
        status = await tb.read_u(REG.LOG_ENGINE_INTR_STATUS_reg_u, REG.INTR_STATUS_REG_ADDR)
        if getattr(status.f, source):
            return status
        assert waited < budget_cycles, f"{what}: INTR_STATUS.{source} not set after {waited} cycles"
        await ClockCycles(tb.dut.clk, 20)
        waited += 20


def disarm(responder, kind: str, what: str) -> None:
    """Require that the responder answered its injected one-shot error, then clear the injection."""
    pending = responder.get_statistics()[f"{kind}_error_count"]
    assert pending == 0, f"{what}: the injected {kind} SLVERR was not answered"
    responder.clear_errors()


async def recover(
    tb: LogEngineTb, errored: int, payload: bytes, graded_from: int, source: str, what: str
) -> None:
    """Let the errored slot drain, disable the engine, clear the status, re-enable, prove a transfer.

    The engine advances on an error response as on a successful one, so it makes one sink write per
    byte of the errored message; the bytes from ``graded_from`` on are the payload's, in order, and
    a message no longer than ``graded_from`` is graded on its count alone. The bytes of an errored
    fetch beat are not graded, so a retry of that beat is not detected. No further sink write
    follows the message. Disabling the engine leaves LOG_CTRL as it is, so a message still in
    flight would restart from its first byte on re-enable.
    """
    dut = tb.dut
    length = len(payload)
    await tb.wait_done(errored, CYCLES_PER_BYTE * length + 400, f"{what} drain")
    await ClockCycles(dut.clk, 20)
    drained = tb.drain_written()
    assert len(drained) == length, (
        f"{what}: errored slot {errored} armed with {length} bytes,"
        f" the write port carried {len(drained)}"
    )
    assert drained[graded_from:] == list(payload[graded_from:]), (
        f"{what}: errored slot {errored} from byte {graded_from} expected"
        f" {payload[graded_from:].hex()}, captured {bytes(drained[graded_from:]).hex()}"
    )
    graded = len(payload[graded_from:])
    if graded:
        tb.log.info(
            "%s: errored slot %d drained all %d bytes; bytes %d to %d (%d) match the payload in order",
            what,
            errored,
            length,
            graded_from,
            length - 1,
            graded,
        )
    else:
        tb.log.info(
            "%s: errored slot %d drained all %d bytes; none lie past byte %d, so the order is not graded",
            what,
            errored,
            length,
            graded_from - 1,
        )
    await tb.write(REG.CTRL_REG_ADDR, 0)
    ctrl = await tb.read(REG.CTRL_REG_ADDR)
    assert ctrl == 0, f"{what}: CTRL reads 0x{ctrl:x} after the disable write"
    tb.log.info("%s: CTRL reads 0 with the engine idle", what)
    await tb.write(REG.INTR_STATUS_REG_ADDR, status_word(**{source: 1}))
    await ClockCycles(dut.clk, 4)
    assert int(dut.irq.value) == 0, f"{what}: irq still high after clearing {source}"
    assert not tb.written, (
        f"{what}: {len(tb.written)} sink writes after errored slot {errored} had drained"
    )
    tb.log.info("%s: irq low and no sink write since the drain", what)
    await tb.write(REG.CTRL_REG_ADDR, 1)
    index = random.randrange(NUM_LOG_ENTRIES)
    payload = random.randbytes(random.randint(1, 24))
    stream = await tb.transfer(index, payload, f"{what} recovery")
    assert stream == list(payload), (
        f"{what}: recovery transfer on slot {index} expected {len(payload)} bytes"
        f" {payload.hex()}, captured {len(stream)} bytes {bytes(stream).hex()}"
    )
    status = await tb.read_u(REG.LOG_ENGINE_INTR_STATUS_reg_u, REG.INTR_STATUS_REG_ADDR)
    assert status.val == 0, f"{what}: INTR_STATUS 0x{status.val:x} after a clean recovery transfer"
    tb.log.info("%s: recovered; slot %d moved %d bytes cleanly", what, index, len(payload))


@cocotb.test()
async def log_engine_interrupt_test(dut) -> None:
    tb = LogEngineTb(dut, name="log_engine_interrupt_test")
    seed = random_seed()
    random.seed(seed)
    tb.log.info("seed=%d", seed)

    await tb.start()
    await tb.configure(region_size=32 * LOG_REGION_ALIGNMENT)

    # ------------------------------------------------------------------
    tb.log.info("=" * 70)
    tb.log.info("TEST 1: interrupt test register and write-one-to-clear")
    tb.log.info("=" * 70)
    await tb.write(REG.INTR_ENABLE_REG_ADDR, status_word(log_fetch_err=1, log_write_err=1))
    for source in SOURCES:
        await tb.write(REG.INTR_TEST_REG_ADDR, status_word(**{source: 1}))
        await ClockCycles(dut.clk, 4)
        assert int(dut.irq.value) == 1, f"INTR_TEST.{source}: irq not raised"
        status = await tb.read_u(REG.LOG_ENGINE_INTR_STATUS_reg_u, REG.INTR_STATUS_REG_ADDR)
        assert status.val == status_word(**{source: 1}), (
            f"INTR_TEST.{source}: INTR_STATUS 0x{status.val:x}"
        )
        await tb.write(REG.INTR_STATUS_REG_ADDR, status_word(**{source: 1}))
        await ClockCycles(dut.clk, 4)
        assert int(dut.irq.value) == 0, (
            f"INTR_STATUS.{source}: irq still high after write-one-to-clear"
        )
        status = await tb.read_u(REG.LOG_ENGINE_INTR_STATUS_reg_u, REG.INTR_STATUS_REG_ADDR)
        assert status.val == 0, f"INTR_STATUS.{source}: 0x{status.val:x} after write-one-to-clear"
        tb.log.info("%s: forced, reported, raised irq, and cleared", source)

    # ------------------------------------------------------------------
    tb.log.info("=" * 70)
    tb.log.info("TEST 2: enable gating")
    tb.log.info("=" * 70)
    await tb.write(REG.INTR_ENABLE_REG_ADDR, 0)
    source = random.choice(SOURCES)
    await tb.write(REG.INTR_TEST_REG_ADDR, status_word(**{source: 1}))
    await ClockCycles(dut.clk, 4)
    status = await tb.read_u(REG.LOG_ENGINE_INTR_STATUS_reg_u, REG.INTR_STATUS_REG_ADDR)
    assert getattr(status.f, source) == 1, f"{source}: status not set while disabled"
    assert int(dut.irq.value) == 0, f"{source}: irq raised with INTR_ENABLE clear"
    await tb.write(REG.INTR_ENABLE_REG_ADDR, status_word(**{source: 1}))
    await ClockCycles(dut.clk, 4)
    assert int(dut.irq.value) == 1, f"{source}: irq not raised once enabled with status pending"
    await tb.write(REG.INTR_STATUS_REG_ADDR, status_word(**{source: 1}))
    await tb.write(REG.INTR_ENABLE_REG_ADDR, status_word(log_fetch_err=1, log_write_err=1))
    await ClockCycles(dut.clk, 4)
    assert int(dut.irq.value) == 0, "irq high with no status pending"
    tb.log.info("%s: status latched while masked, irq followed the enable", source)

    # ------------------------------------------------------------------
    tb.log.info("=" * 70)
    tb.log.info("TEST 3: fetch bus error")
    tb.log.info("=" * 70)
    index = random.randrange(NUM_LOG_ENTRIES)
    payload = random.randbytes(random.randint(1, 16))
    base = tb.load_slot(index, payload)
    tb.fetch_ram.inject_error(base, RESP_SLVERR, read=True, write=False)
    await tb.arm(index, len(payload))
    await wait_status(tb, "log_fetch_err", CYCLES_PER_BYTE * len(payload) + 400, "fetch error")
    await ClockCycles(dut.clk, 4)
    assert int(dut.irq.value) == 1, "fetch error: irq not raised"
    disarm(tb.fetch_ram, "read", "fetch error")
    tb.log.info("SLVERR on the slot %d fetch at 0x%x reported LOG_FETCH_ERR and irq", index, base)
    await recover(tb, index, payload, FETCH_BEAT_BYTES, "log_fetch_err", "fetch error")

    # ------------------------------------------------------------------
    tb.log.info("=" * 70)
    tb.log.info("TEST 4: write bus error")
    tb.log.info("=" * 70)
    index = random.randrange(NUM_LOG_ENTRIES)
    payload = random.randbytes(random.randint(1, 16))
    tb.load_slot(index, payload)
    tb.write_ram.inject_error(WRITE_ADDR, RESP_SLVERR, read=False, write=True)
    await tb.arm(index, len(payload))
    await wait_status(tb, "log_write_err", CYCLES_PER_BYTE * len(payload) + 400, "write error")
    await ClockCycles(dut.clk, 4)
    assert int(dut.irq.value) == 1, "write error: irq not raised"
    disarm(tb.write_ram, "write", "write error")
    tb.log.info("SLVERR on the first UART sink write reported LOG_WRITE_ERR and irq")
    await recover(tb, index, payload, 0, "log_write_err", "write error")

    # ------------------------------------------------------------------
    tb.log.info("=" * 70)
    tb.log.info("TEST 5: fetch bus error on a three-beat message")
    tb.log.info("=" * 70)
    index = random.randrange(NUM_LOG_ENTRIES)
    payload = random.randbytes(3 * FETCH_BEAT_BYTES)
    base = tb.load_slot(index, payload)
    tb.fetch_ram.inject_error(base, RESP_SLVERR, read=True, write=False)
    await tb.arm(index, len(payload))
    await wait_status(
        tb, "log_fetch_err", CYCLES_PER_BYTE * len(payload) + 400, "three-beat fetch error"
    )
    await ClockCycles(dut.clk, 4)
    assert int(dut.irq.value) == 1, "three-beat fetch error: irq not raised"
    disarm(tb.fetch_ram, "read", "three-beat fetch error")
    tb.log.info("SLVERR on the slot %d fetch at 0x%x reported LOG_FETCH_ERR and irq", index, base)
    await recover(tb, index, payload, FETCH_BEAT_BYTES, "log_fetch_err", "three-beat fetch error")

    tb.log.info("log_engine_interrupt_test PASSED (seed=%d)", seed)
