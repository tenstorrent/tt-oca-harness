# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Image pins of ``sep_efuse_policy_lock_test``.

The t=0 image burns the write and read lock fuses of the six policy slots and of two
control slots that sense normally, ``ROM_CTL`` (slot 17) and ``SPARE0`` (slot 33). Each
policy field holds 1, so its bit 1 is free to program. ``SPARE1`` and its locks stay 0
for the firmware-set lock control. ``dv_sim_prestage.py`` stages the same pins.
"""

from __future__ import annotations

from sep_efuse_field_map import POLICY_LOCK_FIELDS
from sep_efuse_plan import SLOT_OF_FIELD, read_lock_bit, write_lock_bit

POLICY_FIELDS: tuple[str, ...] = tuple(n for n, _slot, _shadow in POLICY_LOCK_FIELDS)
# Policy fields whose write lock blocks programming but not shadow writes.
SHADOW_WRITABLE_LOCKED: frozenset[str] = frozenset(
    n for n, _slot, shadow in POLICY_LOCK_FIELDS if shadow
)
FUSE_LOCKED_CONTROLS: tuple[str, ...] = ("ROM_CTL", "SPARE0")
RUNTIME_CONTROL = "SPARE1"
LOCK_BITS = 96
_MASK64 = (1 << 64) - 1


def lock_vector(fields: tuple[str, ...] | list[str], *, write: bool, read: bool) -> int:
    """96-bit lock vector with the write and/or read lock of each field's slot."""
    v = 0
    for f in fields:
        s = SLOT_OF_FIELD[f]
        if write:
            v |= 1 << write_lock_bit(s)
        if read:
            v |= 1 << read_lock_bit(s)
    return v


FUSE_LOCKS = lock_vector((*POLICY_FIELDS, *FUSE_LOCKED_CONTROLS), write=True, read=True)


def image_pins() -> dict[str, int]:
    """Fields the t=0 image fixes; every other field is drawn from the seed."""
    pins = {"LOCKS": FUSE_LOCKS & _MASK64, "LOCKS_SPARE": FUSE_LOCKS >> 64, RUNTIME_CONTROL: 0}
    pins.update({f: 1 for f in POLICY_FIELDS})
    return pins


def _selftest() -> None:
    assert POLICY_FIELDS == (
        "PUBK_REVOKE",
        "REQUIRED_SIGNERS",
        "REQUIRED_ALGS",
        "SIGNATURE_REVOKE",
        "VERIFIER_REVOKE",
        "VERIFIER_VERSION",
    )
    assert SHADOW_WRITABLE_LOCKED == {"REQUIRED_SIGNERS", "REQUIRED_ALGS"}
    assert [SLOT_OF_FIELD[f] for f in FUSE_LOCKED_CONTROLS] == [17, 33]
    assert SLOT_OF_FIELD[RUNTIME_CONTROL] == 34
    assert bin(FUSE_LOCKS).count("1") == 2 * (len(POLICY_FIELDS) + len(FUSE_LOCKED_CONTROLS))
    assert FUSE_LOCKS >> LOCK_BITS == 0


_selftest()
