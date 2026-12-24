# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Hold rule of the acknowledge of a point-to-point cross-trigger lane.

The DTP builds each internal lane from a ``cross_trigger_port_core``; in point-to-point mode its
``ct_ack_out`` is ``ctm_dst_ack_o`` and its ``ct_req_in`` is ``ctm_dst_req_i``
(``hw/ip/cross_trigger/cross_trigger_network/doc/architecture.adoc``, "Internal CTP Signal
Remapping"). The receiver asserts ``ct_ack_out`` when the synchronized request asserts and
de-asserts it only when that request de-asserts, and an idle receiver gives no acknowledge without
a request (``hw/ip/cross_trigger/cross_trigger_port/doc/architecture.adoc``, "Handshake State
Machines", the receiver transitions). So while the request is stable, the acknowledge changes at
most once, to the level of the request.
"""

from __future__ import annotations


def ack_changes_after_settle(trace: list[int], mask: int, want: int) -> list[tuple[int, str]]:
    """Samples, counted from 1, whose ``mask`` bits differ from ``want`` after they first equal it.

    ``trace`` is sampled on every clock while the request is stable. No latency is assumed; that
    ``want`` is reached at all is the caller's compare.
    """
    settled = False
    changed = []
    for number, value in enumerate(trace, start=1):
        if value & mask == want:
            settled = True
        elif settled:
            changed.append((number, f"{value:#04x}"))
    return changed
