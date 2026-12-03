# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An SMN inbound master cannot write SEP SRAM while the ROM verifies a manifest.

The ROM stages the manifest body at the base of SEP SRAM and the payload after it, then
hashes and verifies them in place. The SMN inbound initiator reaches the SEP SRAM target
on the local crossbar, gated only by the inbound filter. Out of reset the filter blocks
every access no rule hits (``BLOCK_BY_DEFAULT``), every rule resets disabled, and the
ROM programs none, so with ``feat_ctrl.sep_debug`` clear every inbound access must be
refused with DECERR.

This runs the boot of ``sep_firmware_demotion_decision_no_flag_prod_test`` (PROD, so
sep_debug is 0; signed RSA-3072 primary; secure boot enforced) and drives the ``m_axi``
external master at three points of the primary slot's verification:
``MANIFEST_PRIMARY`` (staging), ``PUBK_AUTHORIZED`` (after the key check, before the
signature check) and ``RSA_EXEC`` (during the modexp). At each it writes a pattern into
the staged body's signed region, mid-SRAM and the last SRAM word, and reads the first.

Every access must answer DECERR, not OKAY and not a timeout, with sep_debug reading 0 at
the time. The boot outcome must be unchanged: the base test requires the primary to
verify and boot BL1 with no slot error and no backup read, which a write landing in the
signed region would break.
"""

from __future__ import annotations

import logging

import cocotb
import pyuvm
from cocotb.triggers import RisingEdge
from env.sep_rom_console import rom_console_task
from ocah_axi_vip import OcahAxiMasterAgent
from rom_fw.sep_firmware_demotion_decision_no_flag_prod_test import (
    sep_firmware_demotion_decision_no_flag_prod_test,
)
from sep_reg_meta import sym

_SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
_SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
# Manifest body at the SRAM base (oca_boot.c); 0x100 is inside its signed region.
_WRITE_TARGETS = (
    _SRAM_BASE + 0x100,
    _SRAM_BASE + _SRAM_SIZE // 2,
    _SRAM_BASE + _SRAM_SIZE - 4,
)
_READ_TARGET = _SRAM_BASE + 0x100
_PATTERN = 0xA5C3_3C5A
# Verification phases of the primary slot, in console order.
_PHASES = ("MANIFEST_PRIMARY", "PUBK_AUTHORIZED", "RSA_EXEC")
_MANIFEST_OK = "MANIFEST_OK"
_AXI_DECERR = 3
_AXI_TIMEOUT_NS = 50_000
_SEP_DEBUG_BIT = 0x1


@pyuvm.test()
class sep_inbound_sram_write_blocked_test(sep_firmware_demotion_decision_no_flag_prod_test):
    """PROD boot with inbound SEP SRAM writes during verification: all DECERR, boot intact."""

    async def run_scenario(self) -> None:
        dut = cocotb.top
        # Built before reset so the inbound port idles from time 0.
        self._ext = OcahAxiMasterAgent.from_prefix(
            dut,
            "m_axi",
            dut.clk_i,
            dut.rst_ni,
            name="sep_inbound_sram_writer",
            reset_active_level=False,
            data_width=64,
            timeout_ns=_AXI_TIMEOUT_NS,
            raise_on_error=False,
        ).sequence
        self._probe_console: list[str] = []
        self._probes: list[dict] = []
        quiet = logging.getLogger("sep_inbound_sram_writer.console")
        quiet.setLevel(logging.WARNING)
        cocotb.start_soon(rom_console_task(quiet, sink=self._probe_console))
        cocotb.start_soon(self._inbound_writer(dut))
        await super().run_scenario()
        self._check_inbound()

    async def _wait_for(self, dut, marker: str) -> None:
        seen = 0
        while True:
            lines = self._probe_console
            if any(marker in line for line in lines[seen:]):
                return
            seen = len(lines)
            await RisingEdge(dut.clk_i)

    async def _inbound_writer(self, dut) -> None:
        common = {"size": 2, "check_response": False, "timeout_ns": _AXI_TIMEOUT_NS}
        for phase in _PHASES:
            await self._wait_for(dut, phase)
            probe = {
                "phase": phase,
                "lines": len(self._probe_console),
                "sep_debug": self.rd(dut.lcc_feat_ctrl_probe_o) & _SEP_DEBUG_BIT,
            }
            for addr in _WRITE_TARGETS:
                res = await self._ext.write_bytes_result(
                    addr, _PATTERN.to_bytes(4, "little"), **common
                )
                self._probes.append({**probe, "op": "write", "addr": addr, "res": res})
            res = await self._ext.read_bytes_result(_READ_TARGET, 4, **common)
            self._probes.append({**probe, "op": "read", "addr": _READ_TARGET, "res": res})
            self.logger.info(
                "inbound probe at %s: sep_debug=%d, %s",
                phase,
                probe["sep_debug"],
                ", ".join(
                    f"{p['op']} 0x{p['addr']:08x} resp={p['res'].resp}"
                    for p in self._probes
                    if p["phase"] == phase
                ),
            )

    def _check_inbound(self) -> None:
        console = self._probe_console
        i_ok = next((i for i, line in enumerate(console) if _MANIFEST_OK in line), -1)
        assert i_ok >= 0, f"ROM never printed {_MANIFEST_OK}. Console: {console}"

        # CHK-INBOUND-STIMULUS: every phase was probed, and before verification ended.
        probed = {p["phase"] for p in self._probes}
        missing = [ph for ph in _PHASES if ph not in probed]
        assert not missing, (
            f"no inbound access was issued at {missing}: the ROM never printed them, so "
            f"verification was not probed there. Console: {console}"
        )
        late = sorted({p["phase"] for p in self._probes if p["lines"] > i_ok})
        assert not late, (
            f"the probes at {late} were issued after {_MANIFEST_OK}, not during verification"
        )
        assert all(p["sep_debug"] == 0 for p in self._probes), (
            "sep_debug read 1 during a probe, so the inbound filter was bypassed and the "
            "probe could not test it"
        )
        self.logger.info(
            "CHK-INBOUND-STIMULUS PASS: %d inbound accesses at %s, all before %s, sep_debug=0",
            len(self._probes),
            ", ".join(_PHASES),
            _MANIFEST_OK,
        )

        # CHK-INBOUND-BLOCKED: the filter refused every one with DECERR.
        bad = [
            f"{p['phase']} {p['op']} 0x{p['addr']:08x}: "
            + ("timeout" if p["res"].timed_out else f"resp={p['res'].resp}")
            for p in self._probes
            if p["res"].timed_out or p["res"].resp != _AXI_DECERR
        ]
        assert not bad, (
            f"inbound accesses to SEP SRAM were not refused with DECERR during verification: {bad}"
        )
        self.logger.info(
            "CHK-INBOUND-BLOCKED PASS: all %d SEP SRAM writes and reads answered DECERR",
            len(self._probes),
        )
