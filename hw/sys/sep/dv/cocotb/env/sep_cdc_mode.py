# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Latency allowance of a synchronizer when its random delay is armed.

``+cdc_instrumentation_enabled=1`` arms the delay model in the synchronizer cells: on an
input change, a bit can keep its old value for one more destination cycle
(``doc/integrator/src/defines.adoc``). The run mode ``no_cpu_cdc`` sets it.
"""

from __future__ import annotations

import cocotb


def cdc_extra_cycles() -> int:
    """Most extra destination cycles that one synchronizer can add in this run: 0 or 1."""
    return int(int(cocotb.plusargs.get("cdc_instrumentation_enabled", 0)) != 0)
