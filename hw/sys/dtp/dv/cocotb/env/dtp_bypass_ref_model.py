# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""bypass reference model: scans under a bypass-class instruction return delayed TDI.

Every DR scan of at most 64 bits while a bypass-class instruction is active
and the PTAP 3DCR select is clear returns TDI delayed by one TCK (the
one-bit bypass register: both IEEE encodings, every opcode with no register
of its own, 0x0F, 0x10-0x17 and 0x21-0x3C, and each boundary-scan
instruction the build disables, which behaves as BYPASS ("Boundary Scan
Support", PTAP document)), INV_BYPASS the inverted delayed image behind a
captured 1, and ZERO_LENGTH_BYPASS TDI itself. Consumes the reconstructed
scan stream (``write``) and the per-TCK event stream (``event_export``)
through a ``DtpJtagIrModel``, reads the build's boundary-scan enables and
re-baselines on power-on reset through the TB interface, and publishes one
``DtpExpectedItem`` per scan item so the scoreboard pairs the two streams in
lockstep; scans outside the contract carry none. No comparison, no
reporting. The SV-UVM twin is ``dtp_bypass_ref_model``.
"""

from __future__ import annotations

from ocah_jtag_vip import OcahJtagEvent, OcahJtagScanItem, OcahJtagTapRefModel
from ocah_lib import OcahRefModel
from pyuvm import ConfigDB

from .dtp_expected_item import DtpAnalysisImp, DtpExpectedItem
from .dtp_jtag_ir_model import DtpJtagIrModel
from .dtp_types import DtpJtagInstr

__all__ = ["DtpBypassRefModel"]

MAX_SCAN_BITS = 64

# The one-bit bypass register: both IEEE encodings and every opcode with no
# register of its own, undefined or reserved for RISC-V debug.
_ONE_BIT_BYPASS = frozenset(
    [
        int(DtpJtagInstr.BYPASS_00),
        int(DtpJtagInstr.BYPASS_3F),
        int(DtpJtagInstr.UNDEFINED_BYPASS_0F),
        *range(int(DtpJtagInstr.RISCV_RESERVED_0), int(DtpJtagInstr.RISCV_RESERVED_7) + 1),
        *range(int(DtpJtagInstr.UNDEFINED_BYPASS_21), int(DtpJtagInstr.UNDEFINED_BYPASS_3C) + 1),
    ]
)
# Each boundary-scan instruction with the TB-interface enables that must all
# be set for it to select the boundary-scan register.
_BOUNDARY_SCAN_ENABLES: dict[int, tuple[str, ...]] = {
    int(DtpJtagInstr.SAMPLE_PRELOAD): ("cfg_bsr_enable",),
    int(DtpJtagInstr.EXTEST): ("cfg_bsr_enable",),
    int(DtpJtagInstr.EXTEST_TRAIN): ("cfg_bsr_enable", "cfg_extest_train_enable"),
    int(DtpJtagInstr.EXTEST_PULSE): ("cfg_bsr_enable", "cfg_extest_pulse_enable"),
    int(DtpJtagInstr.INTEST): ("cfg_bsr_enable", "cfg_intest_enable"),
}


class DtpBypassRefModel(OcahRefModel):
    """Reconstructed scans in, one expectation (or no contract) per scan out."""

    def build_phase(self) -> None:
        super().build_phase()
        self.tb_if = ConfigDB().get(self, "", "tb_if")
        self.event_export = DtpAnalysisImp("event_export", self, self.write_event)
        self._model = DtpJtagIrModel()
        self._one_bit_bypass: frozenset[int] | None = None

    def write(self, item: OcahJtagScanItem) -> None:
        """Track IR scans; predict the TDO of a DR scan under a known bypass-family instruction."""
        self._model.sync_power_on_reset(self.tb_if.sample("por_assert_count"))
        expected = DtpExpectedItem(compare=False, time_ns=item.end_time_ns)
        if item.is_ir:
            self._model.on_ir_scan(item)
        else:
            self._model.on_dr_scan(item)
            expected = self._predict_dr_scan(item) or expected
        self.expected_ap.write(expected)

    def write_event(self, item: OcahJtagEvent) -> None:
        self._model.sync_power_on_reset(self.tb_if.sample("por_assert_count"))
        self._model.on_event(item, tlr_rst_bypassed=self.tb_if.tlr_rst_bypassed())

    def _predict_dr_scan(self, item: OcahJtagScanItem) -> DtpExpectedItem | None:
        model = self._model
        width = item.bit_count
        if (
            not model.ir_known()
            or not model.ptap_select_clear()
            or width == 0
            or width > MAX_SCAN_BITS
        ):
            return None
        ir = model.ir()
        if ir in self._one_bit_bypass_opcodes():
            value = OcahJtagTapRefModel.predict_bypass_tdo(item.tdi_value, width)
        elif ir == int(DtpJtagInstr.INV_BYPASS):
            inverted = ~item.tdi_value & ((1 << (width - 1)) - 1)
            value = 0x1 | (inverted << 1)
        elif ir == int(DtpJtagInstr.ZERO_LENGTH_BYPASS):
            value = item.tdi_value
        else:
            return None
        mask = (1 << width) - 1
        return DtpExpectedItem(
            expected=value & mask,
            mask=mask,
            context=f"ir=0x{ir:02x} bits={width}",
            time_ns=item.end_time_ns,
        )

    def _one_bit_bypass_opcodes(self) -> frozenset[int]:
        """The one-bit bypass opcodes of the build, read once the first DR scan has run."""
        if self._one_bit_bypass is None:
            disabled = {
                ir
                for ir, enables in _BOUNDARY_SCAN_ENABLES.items()
                if not all(self.tb_if.sample(name) for name in enables)
            }
            self._one_bit_bypass = _ONE_BIT_BYPASS | disabled
        return self._one_bit_bypass
