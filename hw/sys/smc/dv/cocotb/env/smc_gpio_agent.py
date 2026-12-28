# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC OSS GPIO-observer UVM agent.

Passive agent that samples the OR-of-vector GPIO observability outputs
exposed at tb_top: ``tb_gpio_core2pad_any``, ``tb_gpio_core2pad_en_any``,
``tb_gpio_pad2core_en_any``.

NOTE: these are OR-reductions over the *whole* pad bus, which also carries
idle-high LSIO pads (e.g. UART TX). With no GPIO CSR programming they therefore
read **1** (not 0) at idle on both Verilator and VCS -- the aggregate value is
not GPIO-diagnostic, and no frontdoor stimulus can drive any of them to 0. All
three are consequently listed in ``env.smc_probe_liveness.UNBACKABLE_PROBES``:
a net tied to constant 1 reads exactly like the real aggregate, so their value is
an OBSERVED-ONLY diagnostic and never checked evidence.

The same SAMPLE therefore also captures the **raw pad-output bus vectors**
mirrored at tb_top (``tb_core2pad_o`` / ``tb_core2pad_en_o``).
Those move under real frontdoor GPIO CSR programming, which is what makes a
stated expectation on them backable, and they are what
``smc_gpio_output_driveback_test`` and
``seq_lib.smc_probe_positive_control.prove_gpio_pad_bus_probe`` use to isolate a
single GPIO wrap by delta. Of the input enables (``tb_pad2core_en_o``) it keeps
only the mask of bits that read X or Z.
"""

from __future__ import annotations

import cocotb
from pyuvm import (
    ConfigDB,
    uvm_agent,
    uvm_analysis_port,
    uvm_driver,
    uvm_sequencer,
)

from .smc_gpio_item import SmcGpioItem, SmcGpioOp


class SmcGpioDriver(uvm_driver):
    def build_phase(self) -> None:
        self.cfg = ConfigDB().get(self, "", "cfg")
        self.ap = uvm_analysis_port("ap", self)
        self.dut = None

    async def run_phase(self) -> None:
        self.dut = cocotb.top
        await self.cfg.reset_done.wait()
        self.logger.info("SMC GPIO observer driver ready")
        while True:
            item = await self.seq_item_port.get_next_item()
            if item.op is SmcGpioOp.SAMPLE:
                self._sample(item)
            else:
                raise ValueError(f"unsupported SmcGpioOp: {item.op}")
            self.ap.write(item)
            self.seq_item_port.item_done()

    @staticmethod
    def _vec_bits(value) -> tuple[int, int]:
        """Split a wide pad-bus vector into ``(known bits, X/Z mask)``.

        A bit that is X or Z reads 0 in the first word and 1 in the second. The
        scoreboard fails a sample whose pad enables have a mask that is not 0,
        and refuses to compare any vector with such a mask. A 2-state simulator
        always gives mask 0.
        """
        if value.is_resolvable:
            return int(value), 0
        bits = [c for c in str(value) if c != "_"]
        known = "".join("1" if c == "1" else "0" for c in bits)
        unknown = "".join("0" if c in "01" else "1" for c in bits)
        return int(known, 2), int(unknown, 2)

    def _sample(self, item: SmcGpioItem) -> None:
        dut = self.dut
        signals = {
            "core2pad_any": dut.tb_gpio_core2pad_any,
            "core2pad_en_any": dut.tb_gpio_core2pad_en_any,
            "pad2core_en_any": dut.tb_gpio_pad2core_en_any,
        }
        all_resolvable = True
        for attr, sig in signals.items():
            v = sig.value
            if v.is_resolvable:
                setattr(item, attr, int(v))
            else:
                all_resolvable = False
                setattr(item, attr, -1)
        item.resolvable = all_resolvable
        # Raw pad-output bus vectors, sampled in the same delta cycle as the
        # aggregates so a scoreboard cross-check between them is coherent.
        if hasattr(dut, "tb_core2pad_o") and hasattr(dut, "tb_core2pad_en_o"):
            item.core2pad_vec, item.core2pad_vec_unknown = self._vec_bits(dut.tb_core2pad_o.value)
            item.core2pad_en_vec, item.core2pad_en_vec_unknown = self._vec_bits(
                dut.tb_core2pad_en_o.value
            )
            item.vec_width = len(dut.tb_core2pad_en_o.value)
        _, item.pad2core_en_vec_unknown = self._vec_bits(dut.tb_pad2core_en_o.value)
        self.logger.info("Sampled %s", item)


class SmcGpioAgent(uvm_agent):
    def build_phase(self) -> None:
        self.cfg = ConfigDB().get(self, "", "cfg")
        self.sequencer = uvm_sequencer("sequencer", self)
        self.driver = SmcGpioDriver("driver", self)

    def connect_phase(self) -> None:
        self.driver.seq_item_port.connect(self.sequencer.seq_item_export)
        self.ap = self.driver.ap
