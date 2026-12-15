# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Graded-pin inventory of ``sep_test_en_pin_reach_test``.

Bench configuration, not a behaviour golden. Each entry is the hierarchy path
of one test pin below ``u_dut`` and its pin class. Selection rule (the
SEP-owned boundary): the clock-gater test input that OCAH RTL drives from
``test_en_i``. ``GRADED_PINS`` holds the ``test_en_i`` input of every
clock-gater instance that OCAH RTL instantiates, and of the clock gater of a
vendor IP instance whose test enable OCAH RTL drives from ``test_en_i`` (the
Secure DMA ``dma_clk_gate``). ``GRADED_MUBI4_PINS`` holds the multi-bit
``scanmode_i`` input of that vendor IP instance (``hw/sys/sep/rtl/sep_dma_wrap.sv``
drives the Secure DMA ``scanmode_i``). Other pins inside vendor IP or a
third-party library, including the VeeR core inside ``sep_cpu``, are not entries;
``sep_cpu`` instantiates no SEP-owned clock gater, so every entry is present
on the full-CPU and the CPU-stub build.
The inventory changes only by a reviewed edit; the record of the scope is
``hw/sys/sep/dv/docs/SEP_TB_ARCH.adoc``
(``sep-standin-test-en-inventory``). The leaf grades every entry: an entry
that the hierarchy walk does not find, or finds with another class, fails
CTRL-PIN-WALK by name. A ``GRADED_MUBI4_PINS`` entry is looked up by its
path, not by the walk; a path that does not resolve also fails CTRL-PIN-WALK. The inventory sets the scope of the "every such input"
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
    ("u_dut.u_sep.u_sep_dma_wrap.u_secure_dma.dma_clk_gate.test_en_i", "clock_gater"),
)

# Hierarchy paths of multi-bit (prim_mubi_pkg mubi4) test-mode inputs.
GRADED_MUBI4_PINS: tuple[str, ...] = ("u_dut.u_sep.u_sep_dma_wrap.u_secure_dma.scanmode_i",)
