# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Entropy-pool DATA reads on the external SMN-inbound master with RREADY held.

The CPU-LSU splice holds RREADY at 1, so only the external master (``m_axi``)
can hold a pool read response. ``window`` opens inbound-filter entry 0 over the
pool page for reads and disables it on exit (``SepInboundFilter.window``).
``hold_on`` holds the VIP master RREADY at 0 for ``hold`` clocks from that call;
``issue`` starts 64-bit ``DATA`` reads on one AXI ID, so reads on several IDs
stay outstanding together.
``results`` waits for every started read and returns (response, data,
timed_out) in issue order.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager

import cocotb
from env.sep_spec_tables import window
from ocah_axi_vip import AxiTimingProfile

from seq_lib.sep_entropy_pool_seq import POOL_POP
from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter

_EPOOL = window("EPOOL")
# One 64-bit beat: AxSIZE 3 (entropy_pool.adoc, Access Policy).
_POOL_SIZE = 3
_POOL_BYTES = 8


class SepPoolHeldReads:
    def __init__(self, test, *, hold: int, timeout_cycles: int) -> None:
        self.test = test
        self.hold = hold
        self.timeout_ns = int(timeout_cycles * test.cfg.sys_clk_period_ns)
        self.tasks: list = []
        self.ids: list[int] = []

    def window(self) -> AbstractAsyncContextManager[None]:
        return SepInboundFilter(self.test).window(
            _EPOOL.base, _EPOOL.end, write=False, what="the entropy pool"
        )

    def _driver(self):
        master = getattr(getattr(self.test.env.ext_axi_agent, "driver", None), "axi", None)
        drv = getattr(master, "driver", None)
        if master is None or drv is None or not hasattr(drv, "set_timing"):
            raise RuntimeError(
                "no VIP master with set_timing() behind env.ext_axi_agent.driver.axi.driver; "
                "a held pool read would run with RREADY at 1"
            )
        return master, drv

    def hold_on(self) -> None:
        self._driver()[1].set_timing(AxiTimingProfile(r_ready_delay=self.hold))

    def issue(self, axi_id: int, count: int) -> None:
        master, _drv = self._driver()
        for _ in range(count):
            call = master.read_bytes_result(
                POOL_POP,
                _POOL_BYTES,
                size=_POOL_SIZE,
                id=axi_id,
                check_response=False,
                timeout_ns=self.timeout_ns,
                allow_timeout=True,
            )
            self.tasks.append(cocotb.start_soon(call))
            self.ids.append(axi_id)

    async def results(self) -> list[tuple[int, int, bool]]:
        try:
            raw = [await t for t in self.tasks]
        finally:
            self._driver()[1].set_timing(AxiTimingProfile())
        out = []
        for r in raw:
            data = 0 if r.timed_out else int.from_bytes(bytes(r.data_bytes[:_POOL_BYTES]), "little")
            out.append((int(r.resp), data, bool(r.timed_out)))
        return out
