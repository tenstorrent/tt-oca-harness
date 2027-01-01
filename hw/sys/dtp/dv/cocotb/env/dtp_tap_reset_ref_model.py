# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""tap_reset reference model: the TAP resets under the test-mode reset bypass.

With ``JTAG_TEST_RST_BYPASS_ENABLE`` at 1 and ``test_en_i`` at 1, TRST AND the
power-on reset drives both ``rst_n`` and ``chrst_n``, with no flop
(DTP clock and reset section). The TAP state and the TMP persistence have no
effect on them. Without the bypass both also depend on the TAP state, which
the ``DtpTapResetMonitor`` samples do not carry, so the model publishes an
item with no contract.

``DTP_TAP_RESET_REF_MODEL_NEGATIVE`` inverts the predicted ``rst_n``, so the
run must fail. No comparison, no reporting. The SV-UVM twin is
``dtp_tap_reset_ref_model``.
"""

from __future__ import annotations

from ocah_lib import OcahKnobs, OcahRefModel

from .dtp_expected_item import DtpExpectedItem
from .dtp_tap_reset_item import DtpTapResetItem

__all__ = ["TAP_RESET_CHRST_N_BIT", "TAP_RESET_RST_N_BIT", "DtpTapResetRefModel"]

NEGATIVE_KNOB = "DTP_TAP_RESET_REF_MODEL_NEGATIVE"

# Bit positions of the two resets in the compared value.
TAP_RESET_RST_N_BIT = 0
TAP_RESET_CHRST_N_BIT = 1
TAP_RESET_MASK = (1 << TAP_RESET_RST_N_BIT) | (1 << TAP_RESET_CHRST_N_BIT)


class DtpTapResetRefModel(OcahRefModel):
    """Reset samples in, one prediction of the two TAP resets per sample out."""

    def build_phase(self) -> None:
        super().build_phase()
        self.negative = OcahKnobs.is_set(NEGATIVE_KNOB)
        if self.negative:
            self.logger.warning(
                "NEGATIVE VALIDATION: every predicted rst_n is inverted (%s)", NEGATIVE_KNOB
            )

    def write(self, item: DtpTapResetItem) -> None:
        """Predict both resets of the sample from its inputs."""
        if not item.tlr_rst_bypassed:
            self.expected_ap.write(DtpExpectedItem(compare=False, time_ns=item.time_ns))
            return
        released = item.trst_n == 1 and item.pwr_on_rst_n == 1
        expected = TAP_RESET_MASK if released else 0
        if self.negative:
            expected ^= 1 << TAP_RESET_RST_N_BIT
        self.expected_ap.write(
            DtpExpectedItem(
                expected=expected,
                mask=TAP_RESET_MASK,
                context=(
                    f"{{chrst_n, rst_n}} at {item.time_ns} ns "
                    f"trst_n={item.trst_n} pwr_on_rst_n={item.pwr_on_rst_n}"
                ),
                time_ns=item.time_ns,
            )
        )
