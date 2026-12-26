# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared AXI VIP selftest: a narrow WRAP burst drives the lanes it wraps to.

A WRAP burst returns to the low address of its aligned container when it
reaches the high one, and every beat uses the byte lanes of its own address
(IHI 0022 A3.4.1 and A3.4.2). On the 32-bit ``s_axi`` stack the master
issues a two-beat, one-byte WRAP write that starts at word offset 3, so its
container is offsets 2 and 3 and the second beat wraps to offset 2. It then
reads the same burst back. The test judges WSTRB and the WDATA lane of both
beats at the wires, the responder word through the backdoor (offsets 3 and
2 take the two bytes in beat order, offsets 0 and 1 keep the preload), and
the bytes the read returns in beat order. A master that advances its write
lanes past the container on the second beat fails the strobe check; one
that does so only on the read fails the read check.
"""

from __future__ import annotations

import logging

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge
from ocah_axi_vip_harness import build_full_stack, scenario_rng, start_clock_reset
from ocah_checker import OcahChecker

log = logging.getLogger("cocotb.tb.ocah_axi_wrap_burst_strobe_test")

CHK_STRB = "CHK-AXI-WRAP-STRB-LANES"
CHK_WDATA = "CHK-AXI-WRAP-WDATA-LANE"
CHK_RESP = "CHK-AXI-WRAP-WRITE-RESP"
CHK_MEM = "CHK-AXI-WRAP-MEM-BYTES"
CHK_READ = "CHK-AXI-WRAP-READ-LANES"
CTRL_BEATS = "CHK-AXI-WRAP-BEATS"

BURST_WRAP = 2
BEATS = 2
# Lane of each beat: the start offset, then the low offset of the 2-byte container.
LANES = (3, 2)
WORD = 0x1000
ADDR = WORD + LANES[0]
WATCH_CYCLES = 400


def _high(handle) -> bool:
    value = handle.value
    return value.is_resolvable and bool(int(value))


async def observe_w_beats(dut, count: int) -> list[tuple[int, int]]:
    """Collect (wstrb, wdata) of the next ``count`` W handshakes on s_axi."""
    beats: list[tuple[int, int]] = []
    for _ in range(WATCH_CYCLES):
        await RisingEdge(dut.clk)
        await ReadOnly()
        if _high(dut.s_axi_wvalid) and _high(dut.s_axi_wready):
            beats.append((int(dut.s_axi_wstrb.value), int(dut.s_axi_wdata.value)))
            if len(beats) == count:
                break
    return beats


@cocotb.test()
async def ocah_axi_wrap_burst_strobe_test(dut) -> None:
    await start_clock_reset(dut)
    master, slave = build_full_stack(dut)
    await master.start()
    seq = master.sequence
    rng = scenario_rng("wrap_burst_strobe")
    checker = OcahChecker(
        name="ocah_axi_wrap_burst_strobe",
        required_ids=(CHK_STRB, CHK_WDATA, CHK_RESP, CHK_MEM, CHK_READ, CTRL_BEATS),
        logger=log,
    )

    base = rng.getrandbits(32)
    # Two different non-zero bytes that occur nowhere in the preloaded word,
    # so a beat on the wrong lane or in the wrong order changes the word and a
    # read of the wrong lane returns a byte that is not in the payload.
    taken = {0} | {(base >> (8 * lane)) & 0xFF for lane in range(4)}
    payload = rng.sample([b for b in range(256) if b not in taken], BEATS)
    log.info(
        "WRAP burst: addr=0x%08x size=0 beats=%d base=0x%08x bytes=%s",
        ADDR,
        BEATS,
        base,
        " ".join(f"{b:02x}" for b in payload),
    )

    preload = await seq.write_result(WORD, base)
    assert preload.ok, f"preload write resp=0x{preload.resp:x}"

    observer = cocotb.start_soon(observe_w_beats(dut, BEATS))
    wres = await seq.burst_write_result(ADDR, payload, size=0, burst=BURST_WRAP)
    beats = await observer

    checker.expect_equal(CTRL_BEATS, len(beats), BEATS, context="W handshakes observed")
    checker.expect_true(CHK_RESP, wres.ok, context=f"resp=0x{wres.resp:x}")
    for index, (strb, wdata) in enumerate(beats):
        lane = LANES[index]
        checker.expect_equal(CHK_STRB, strb, 1 << lane, context=f"beat {index} wstrb=0x{strb:x}")
        checker.expect_equal(
            CHK_WDATA,
            (wdata >> (8 * lane)) & 0xFF,
            payload[index],
            context=f"beat {index} wdata lane {lane}",
        )

    expected_word = base
    for lane, byte in zip(LANES, payload):
        expected_word = (expected_word & ~(0xFF << (8 * lane))) | (byte << (8 * lane))
    checker.expect_equal(
        CHK_MEM,
        slave.sequence.read32(WORD),
        expected_word,
        context="responder word after the WRAP burst",
    )

    rres = await seq.burst_read_result(ADDR, BEATS, size=0, burst=BURST_WRAP)
    checker.expect_equal(
        CHK_READ,
        list(rres.data_words),
        payload,
        context="bytes a WRAP read returns, one per beat",
    )

    checker.finalize()
    await master.stop()
