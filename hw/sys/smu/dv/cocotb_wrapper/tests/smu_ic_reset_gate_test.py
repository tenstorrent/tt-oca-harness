# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_ic_reset_gate_test - IC_RESET overrides under the debug levels of one lifecycle image.

Spec: doc/integrator/src/smu-composition.adoc, "Lifecycle gate of the overrides".

Two testlist entries name this module. Each supplies its image as ``+sep_shadow_reg_preload``:
smu_ic_reset_gate_chiplet_dbg_test closes ``stap_smc`` and ``stap_sep``, and
smu_ic_reset_gate_sep_dbg_test closes ``stap_sep`` only. The second image shows that the
subsystem and external overrides follow ``stap_smc`` and not ``stap_sep``.

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_ic_reset_gate_chiplet_dbg_test --target compile_smu_chiplet
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_ic_reset_gate_test_seq import smu_ic_reset_gate_test_seq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_ic_reset_gate_test(smu_base_test):
    """Each IC_RESET override acts only while its debug level is open."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        await smu_ic_reset_gate_test_seq(self).run()
