# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Hold rule of the acknowledge of a point-to-point cross-trigger lane.

The DTP builds each internal lane from a ``cross_trigger_port_core``; in point-to-point mode its
``ct_ack_out`` is ``ctm_dst_ack_o`` and its ``ct_req_in`` is ``ctm_dst_req_i``
(``hw/ip/cross_trigger/cross_trigger_network/doc/architecture.adoc``, "Internal CTP Signal
Remapping"). The receiver asserts ``ct_ack_out`` when the synchronized request asserts and
de-asserts it only when that request de-asserts, and an idle receiver gives no acknowledge without
a request (``hw/ip/cross_trigger/cross_trigger_port/doc/architecture.adoc``, "Handshake State
Machines", the receiver transitions). So after a change of the request the acknowledge changes
once, to the level of the request, and without a change of the request it does not change.
"""

from __future__ import annotations


def ack_hold_errors(
    trace: list[int], mask: int, want: int, *, request_moved: bool
) -> list[tuple[int, str]]:
    """Samples, counted from 1, at which the ``mask`` bits of ``trace`` break the hold rule.

    ``trace`` is sampled on every clock while the request is stable at the level ``want``.
    ``request_moved`` tells whether the request changed right before the first sample. If it did,
    the bits may first differ from ``want``, for as long as the trace lasts, but must reach it and
    must then hold it; no latency is assumed. If it did not, they equal ``want`` on every sample. A
    trace that never reads ``want`` is an error at its last sample.
    """
    settled = not request_moved
    errors = []
    for number, value in enumerate(trace, start=1):
        if value & mask == want:
            settled = True
        elif settled:
            errors.append((number, f"{value:#04x}"))
    if not settled:
        errors.append((len(trace), f"never reads {want:#04x}"))
    return errors
