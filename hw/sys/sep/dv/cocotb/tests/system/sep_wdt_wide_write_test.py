# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A full-width write that strobes one 32-bit watchdog register answers OKAY.

The CPU-LSU master writes one aon_timer register with a single 8-byte beat
(AxSIZE = 3) whose WSTRB covers only that register's four bytes. The 64-to-32
downsizer in front of the watchdog splits the beat, and the half outside the
strobe reaches the neighbouring register with WSTRB 0, which writes no byte
(AMBA AXI write strobes).

  CHK-WDT-WIDE-WR  for WDOG_COUNT (low word, WSTRB 0x0F) and WDOG_BITE_THOLD
                   (high word, WSTRB 0xF0, beat at the aligned address): the
                   write answers OKAY, the register reads back the written
                   value, the neighbouring register keeps its value, and
                   PERIPH_BUS_ERR_STATUS.wdt stays 0.

Run mode: no_cpu with +skip_fuse_sense.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly
from env.sep_axi_agent import SepAxiOp
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_wdt_aon_seq import INTR_STATE, WDOG_BARK_THOLD, WDOG_BITE_THOLD, WDOG_COUNT

RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
PERIPH_STATUS_ADDR = SEP_CPU_CTRL.addr("PERIPH_BUS_ERR_STATUS")
WDT_ERR_BIT = SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_STATUS", "wdt")
STRB_BOUND = 200
# clk_wdt in core periods. At the default 1000x ratio, aon_timer's register CDC
# holds the access after a WDOG_COUNT write past the AXI access timeout.
WDT_CLK_RATIO = 8

# (register, its neighbour in the same 8-byte word, written value)
CASES = (
    ("WDOG_COUNT", WDOG_COUNT, INTR_STATE, 0x0000_1234),
    ("WDOG_BITE_THOLD", WDOG_BITE_THOLD, WDOG_BARK_THOLD, 0x00C0_FFEE),
)


@pyuvm.test()
class sep_wdt_wide_write_test(sep_base_test):
    """An 8-byte beat strobing one 32-bit watchdog register writes it and answers OKAY."""

    required_evidence = ("CHK-WDT-WIDE-WR",)

    async def _acc(self, op: SepAxiOp, addr: int, data: int = 0, nbytes: int = 4):
        kw = {"op": op, "addr": addr, "length": nbytes, "size": nbytes.bit_length() - 1}
        if op is SepAxiOp.READ:
            kw["allow_ungraded_read_resp"] = True
        else:
            kw["wdata"] = data
            kw["allow_unverified_write_resp"] = True
        seq = SepAxiAccessSeq("wdt_wide_acc", **kw)
        await self.start_seq(seq)
        assert not seq.timed_out, f"access 0x{addr:08x} timed out"
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF

    async def _rd_ok(self, addr: int) -> int:
        resp, v = await self._acc(SepAxiOp.READ, addr)
        assert resp == 0, f"read 0x{addr:08x} answered {RESP_NAME.get(resp, resp)}"
        return v

    async def _drive_strb(self, strb: int, seen: dict) -> None:
        """Hold ``s_axi_wstrb`` at ``strb`` from each falling edge until the W handshake."""
        top = cocotb.top
        for _ in range(STRB_BOUND):
            await FallingEdge(top.clk_i)
            if self.rd(top.s_axi_wvalid, allow_unknown=True) != 1:
                continue
            top.s_axi_wstrb.value = strb
            await ReadOnly()
            if self.rd(top.s_axi_wready, allow_unknown=True) == 1:
                seen["wstrb"] = self.rd(top.s_axi_wstrb)
                return

    async def run_scenario(self) -> None:
        self.cfg.wdt_clk_period_ns = WDT_CLK_RATIO * self.cfg.sys_clk_period_ns
        await self.bring_up_no_cpu()
        clk = cocotb.top.clk_i
        failures = []
        for name, reg, neighbour, value in CASES:
            high = bool(reg & 0x4)
            beat_addr = reg & ~0x7
            strb = 0xF0 if high else 0x0F
            before = await self._rd_ok(neighbour)
            seen: dict = {}
            drive = cocotb.start_soon(self._drive_strb(strb, seen))
            resp, _ = await self._acc(
                SepAxiOp.WRITE, beat_addr, value << (32 if high else 0), nbytes=8
            )
            await drive
            await ClockCycles(clk, 2)
            got = await self._rd_ok(reg)
            after = await self._rd_ok(neighbour)
            err = await self._rd_ok(PERIPH_STATUS_ADDR) & WDT_ERR_BIT
            line = (
                f"{name} @0x{beat_addr:08x} wstrb={seen.get('wstrb', 'none')!r} "
                f"resp={RESP_NAME.get(resp, resp)} readback=0x{got:08x} expect=0x{value:08x} "
                f"neighbour=0x{before:08x}->0x{after:08x} periph_bus_err.wdt={int(bool(err))}"
            )
            ok = (
                seen.get("wstrb") == strb
                and resp == 0
                and got == value
                and after == before
                and not err
            )
            self.logger.info(
                "%s %s", "CHK-WDT-WIDE-WR PASS:" if ok else "CHK-WDT-WIDE-WR FAIL:", line
            )
            if not ok:
                failures.append(line)
        assert not failures, "CHK-WDT-WIDE-WR FAIL: " + "; ".join(failures)
