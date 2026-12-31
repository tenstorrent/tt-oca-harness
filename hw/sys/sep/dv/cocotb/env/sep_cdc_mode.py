# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Latency allowance of a synchronizer when its random delay is armed.

``+cdc_instrumentation_enabled=1`` arms the delay model in the synchronizer cells: on an
input change, a bit can keep its old value for one more destination cycle
(``doc/integrator/src/defines.adoc``). The run mode ``no_cpu_cdc`` sets it.
"""

from __future__ import annotations

import cocotb

_PLUSARG = "cdc_instrumentation_enabled"


def cdc_extra_cycles() -> int:
    """Most extra destination cycles that one synchronizer can add in this run: 0 or 1.

    The bound holds for a synchronizer input of which one bit changes, through
    ``prim_flop_2sync``, ``prim_sync3`` or ``prim_sync4``.

    Raises on a plusarg value other than ``0`` or ``1``, and on the plusarg with no value.
    """
    value = cocotb.plusargs.get(_PLUSARG, "0")
    if value not in ("0", "1"):
        raise ValueError(f"+{_PLUSARG}: got {value!r}, need +{_PLUSARG}=0 or +{_PLUSARG}=1")
    return int(value)
