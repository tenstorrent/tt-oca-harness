# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Reference model of the SEP inbound address path.

Written from ``hw/sys/sep/doc/fabric.adoc`` ("Fabric Topology", input
fabric; "Address Remapping") and ``hw/sys/sep/doc/assets/sep-input-fabric.svg``,
never from the RTL:

* The inbound filter compares the chiplet-global address first.
* The global-to-local remap then rebases the ``SEP_REGION_SIZE``-byte window
  at ``SEP_GLOBAL_BASE_ADDR`` onto SEP-local ``0x1000_0000``: offset n of the
  window reaches SEP-local ``0x1000_0000`` + n. Every other address passes
  unchanged.
* The peripheral crossbar forwards a local address below ``0x4000_0000`` to
  the local crossbar and answers DECERR at or above it.

The model states nothing about base or size values; the specification states
no legal values for them.
"""

from __future__ import annotations

from dataclasses import dataclass

from env.sep_filter_model import ADDR_MASK

# Offset n of the inbound window reaches this SEP-local address plus n
# (fabric.adoc, "Fabric Topology", input fabric, and "Address Remapping").
LOCAL_TARGET = 0x1000_0000

# The peripheral crossbar forwards a local address below this limit to the
# local crossbar and answers DECERR at or above it (fabric.adoc, "Fabric
# Topology", input fabric). The fabric tests and models take it from here.
XBAR_LIMIT = 0x4000_0000


@dataclass(frozen=True)
class Rebase:
    global_addr: int
    in_window: bool
    local: int

    @property
    def forwarded(self) -> bool:
        """The peripheral crossbar forwards the local address."""
        return self.local < XBAR_LIMIT


def rebase(global_addr: int, base: int, size: int) -> Rebase:
    """The local address of an inbound request."""
    a = global_addr & ADDR_MASK
    in_win = base <= a < base + size
    return Rebase(a, in_win, (LOCAL_TARGET + a - base) if in_win else a)


def _selftest() -> None:
    base, size = 0x40_0000_0000, 0x2000_0000
    r = rebase(base + 0x0000_0008, base, size)
    assert r.in_window and r.local == 0x1000_0008 and r.forwarded
    r = rebase(base + size - 1, base, size)
    assert r.in_window and r.local == 0x2FFF_FFFF and r.forwarded
    r = rebase(base + size, base, size)
    assert not r.in_window and r.local == base + size and not r.forwarded
    r = rebase(base - 1, base, size)
    assert not r.in_window and r.local == base - 1 and not r.forwarded
    r = rebase(0x1000_0000, base, size)
    assert not r.in_window and r.local == 0x1000_0000 and r.forwarded
    r = rebase(base + 0x2FFF_FFF8, base, 0x8000_0000)
    assert r.in_window and r.local == XBAR_LIMIT - 8 and r.forwarded
    r = rebase(base + 0x3000_0000, base, 0x8000_0000)
    assert r.in_window and r.local == XBAR_LIMIT and not r.forwarded
    # Base 0: the window covers the low global addresses.
    r = rebase(0x0000_0010, 0, 0x0100_0000)
    assert r.in_window and r.local == 0x1000_0010 and r.forwarded
    r = rebase(0x0100_0000, 0, 0x0100_0000)
    assert not r.in_window and r.local == 0x0100_0000 and r.forwarded


if __name__ == "__main__":
    _selftest()
    print("sep_rebase_model selftest: PASS")
