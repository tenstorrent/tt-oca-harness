# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Graded-pin inventory of ``sep_test_en_pin_reach_test``.

Bench configuration, not a behaviour golden. Each entry is the hierarchy path
of one test pin below ``u_dut`` and its pin class. Selection rule (the
SEP-owned boundary): the ``test_en_i`` input of every clock-gater instance that
OCAH RTL instantiates. Pins inside vendor IP or a third-party library,
including the VeeR core inside ``sep_cpu``, are not entries; ``sep_cpu``
instantiates no SEP-owned clock gater, so every entry is present on the
full-CPU and the CPU-stub build.
The inventory changes only by a reviewed edit; the record of the scope is
``hw/sys/sep/dv/docs/SEP_TB_ARCH.adoc``
(``sep-standin-test-en-inventory``). The leaf grades every entry: an entry
that the hierarchy walk does not find, or finds with another class, fails
CTRL-PIN-WALK by name. The inventory sets the scope of the "every such input"
reading of ``hw/sys/sep/doc/port_table.adoc`` (``test_en_i``); the expected
value of each pin comes from that sentence, not from this file.
"""

from __future__ import annotations

# (hierarchy path, pin class)
GRADED_PINS: tuple[tuple[str, str], ...] = (
    (
        "u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_health_test_clk_gate.test_en_i",
        "clock_gater",
    ),
)
