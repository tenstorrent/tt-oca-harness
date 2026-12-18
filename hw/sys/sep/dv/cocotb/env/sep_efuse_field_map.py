# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DV-owned eFuse field map.

Write-policy and ``SECURE_TM`` membership come from ``_FIELD_ROWS``
(``hw/sys/sep/doc/otp_fuse_controller.adoc`` fuse-field table). Widths and used
bits are transcribed from the same table, with two exceptions.
``REQUIRED_SIGNERS`` (32 bits, 2 used) and ``REQUIRED_ALGS`` (32 bits, 12 used)
come from the 0.5 RDL fields
(``hw/sys/sep/regs/blocks/sep_efuse_map/sep_efuse_map.rdl``): the table gives
the 1.0 map, and the RDL and this build implement the 0.5 map (the NOTE on the
0.5 map in the same chapter). For ``ROM_CTL`` ("32 (0 used)"), the
walk mask is its one reserved rw field, the 32 bits of storage that the writable
walk writes and reads back. Offsets come from the generated RDL
header. The set-only, lock, and writable
walks together cover every row except ``LC_STATE``. ``LOCK`` is walked
only when both RDL windows (``LOCKS`` and ``LOCKS_SPARE``) are written.
``REQUIRED_SIGNERS`` is writable and is not on the ``SecureTmLock``
list. ``POLICY_LOCK_FIELDS`` lists the six signing-policy fields, whose lock bits
sense as 0 and whose read locks have no effect.
"""

from __future__ import annotations

from dataclasses import dataclass

from sep_reg_meta import RegBlock

# Walk pins that are not write-policy. DIS word 0 carries sep_debug,
# chiplet_dbg, the fuse-dbg bits and sip_debug, so the walk stays on the
# Function group, DIS bits [63:48] in word 1. Assigned LOCK slots lock a
# field this sweep still writes, so those bits stay 0 until the lock walk.
# LC_STATE used bits are the lifecycle nibble; the LC W1S leaves own them.
_DIS_FUNCTION_GROUP = (0xFFFF << 48, 1)
# LOCKS_SPARE: slots 32-42 in [21:0], slots 43-47 unassigned in [31:22].
_LOCK_UNASSIGNED = RegBlock("SEP_EFUSE_WRAP_SEP_EFUSE_MAP").field_mask(
    "LOCKS_SPARE", "spare_lock_rsvd"
)
_LOCK_ASSIGNED = ~_LOCK_UNASSIGNED & 0xFFFF_FFFF
_SWEEP_EXCLUDE = frozenset({"LC_STATE", "LOCK"})


@dataclass(frozen=True)
class SpecField:
    """One DV-owned fuse-field row."""

    spec_name: str
    reg_name: str
    spec_index: int
    width_bits: int
    used_bits: int
    set_only: bool

    @property
    def used_mask(self) -> int:
        """Used bits over the whole field: the low ``used_bits`` bits."""
        return (1 << self.used_bits) - 1


# From hw/sys/sep/doc/otp_fuse_controller.adoc [[fuse-fields]].
# (spec_name, reg_name, index, width_bits, used_bits, set_only)
_FIELD_ROWS = (
    ("LOCK", "LOCKS", 0, 96, 96, True),
    ("LC_STATE", "LC_STATE", 1, 32, 4, True),
    ("SBOOT_DIS", "SBOOT_DIS", 2, 32, 1, False),
    ("TRANS_RMA_EN", "TRANSIENT_RMA_EN", 3, 32, 1, False),
    ("SIP_DIS", "SIP_DIS", 4, 64, 64, True),
    ("SYS_DIS", "SYS_DIS", 5, 64, 64, True),
    ("RMA_SIP_TOKEN_DIGEST", "RMA_SIP_TOKEN_DIGEST", 6, 256, 256, False),
    ("RMA_CHIPLET_TOKEN_DIGEST", "RMA_CHIPLET_TOKEN_DIGEST", 7, 256, 256, False),
    ("CLASS_KEY", "CLASS_KEY", 8, 256, 256, False),
    ("PUBK_REVOKE", "PUBK_REVOKE", 9, 32, 32, True),
    ("BL1_VERSION", "BL1_VERSION", 10, 256, 256, True),
    ("BL2_VERSION", "BL2_VERSION", 11, 256, 256, True),
    ("CHIPLET_UID", "CHIPLET_UID", 12, 256, 256, False),
    ("SIP_PUBK_HASH0", "SIP_PUBK_HASH0", 13, 256, 256, False),
    ("SIP_UID", "SIP_UID", 14, 256, 256, False),
    ("SYS_PUBK_HASH", "SYS_PUBK_HASH", 15, 256, 256, False),
    ("SYS_UID", "SYS_UID", 16, 256, 256, False),
    ("STATUS_RPT", "STATUS_RPT", 17, 32, 2, False),
    ("ROM_CTL", "ROM_CTL", 18, 32, 32, False),
    ("SYSCLK_FREQ_MHZ", "SYSCLK_FREQ_MHZ", 19, 32, 11, False),
    ("CHIPLET_PUBK_HASH0", "CHIPLET_PUBK_HASH0", 20, 256, 256, False),
    ("CHIPLET_PUBK_HASH1", "CHIPLET_PUBK_HASH1", 21, 256, 256, False),
    ("REQUIRED_SIGNERS", "REQUIRED_SIGNERS", 22, 64, 44, False),
    ("REQUIRED_ALGS", "REQUIRED_ALGS", 23, 64, 40, True),
    ("CHIPLET_PUBK_PQC_HASH0", "CHIPLET_PUBK_PQC_HASH0", 24, 256, 256, False),
    ("CHIPLET_PUBK_PQC_HASH1", "CHIPLET_PUBK_PQC_HASH1", 25, 256, 256, False),
    ("SIP_PUBK_PQC_HASH0", "SIP_PUBK_PQC_HASH0", 26, 256, 256, False),
    ("SYS_PUBK_PQC_HASH", "SYS_PUBK_PQC_HASH", 27, 256, 256, False),
    ("SIP_PUBK_HASH1", "SIP_PUBK_HASH1", 28, 256, 256, False),
    ("SIP_PUBK_PQC_HASH1", "SIP_PUBK_PQC_HASH1", 29, 256, 256, False),
    ("SEP_CHIPLET_ID", "SEP_CHIPLET_ID", 30, 256, 256, False),
    ("SEP_SIP_ID", "SEP_SIP_ID", 31, 256, 256, False),
    ("SEP_SYS_ID", "SEP_SYS_ID", 32, 256, 256, False),
    ("SIGNATURE_REVOKE", "SIGNATURE_REVOKE", 33, 64, 40, True),
    ("spare0", "SPARE0", 34, 256, 256, False),
    ("spare1", "SPARE1", 35, 256, 256, False),
    ("spare2", "SPARE2", 36, 256, 256, False),
    ("spare3", "SPARE3", 37, 256, 256, False),
    ("spare4", "SPARE4", 38, 256, 256, False),
    ("spare5", "SPARE5", 39, 256, 256, False),
    ("spare6", "SPARE6", 40, 256, 256, False),
    ("spare7", "SPARE7", 41, 192, 192, False),
    ("VERIFIER_REVOKE", "VERIFIER_REVOKE", 42, 128, 128, True),
    ("VERIFIER_VERSION", "VERIFIER_VERSION", 43, 64, 64, True),
)

# The six signing-policy fields of otp_fuse_controller.adoc (Shadow Register and JTAG
# Access Control): (reg_name, lock slot, shadow stays writable under the write lock).
# Their lock bits sense as 0 whatever the fuse holds, their read locks have no effect,
# and a firmware-set write lock blocks programming, and shadow writes unless marked.
POLICY_LOCK_FIELDS = (
    ("PUBK_REVOKE", 8, False),
    ("REQUIRED_SIGNERS", 21, True),
    ("REQUIRED_ALGS", 22, True),
    ("SIGNATURE_REVOKE", 32, False),
    ("VERIFIER_REVOKE", 41, False),
    ("VERIFIER_VERSION", 42, False),
)
POLICY_LOCK_MASK = sum(0b11 << (2 * slot) for _, slot, _ in POLICY_LOCK_FIELDS)
# Read-lock bits of the policy slots, which always read 0, over LOCKS then LOCKS_SPARE.
POLICY_READ_LOCK_MASK = sum(1 << (2 * slot + 1) for _, slot, _ in POLICY_LOCK_FIELDS)

NUM_FUSE_BITS = 8192
SECRET_REGS = ("CHIPLET_UID", "SIP_UID", "SYS_UID", "CLASS_KEY")
SECURE_TM_BLOCKED = ("LOCKS", "LOCKS_SPARE", "LC_STATE", "SIP_DIS", "SYS_DIS")


def spec_fields() -> tuple[SpecField, ...]:
    return tuple(SpecField(*row) for row in _FIELD_ROWS)


def spec_secure_tm_blocked() -> tuple[str, ...]:
    return SECURE_TM_BLOCKED


def spec_num_fuse_bits() -> int:
    return NUM_FUSE_BITS


def spec_secret_regs() -> tuple[str, ...]:
    return SECRET_REGS


def spec_set_only_walk() -> tuple[tuple[str, int, int | None], ...]:
    """Set-only rows other than ``LOCK`` and ``LC_STATE``: (name, used mask over the
    whole field, pinned word or ``None``). Word k of the walk uses bits [32k+31:32k].

    ``LOCK`` is ``spec_lock_walk``: both RDL windows, after the other rows.
    """
    out: list[tuple[str, int, int | None]] = []
    for field in spec_fields():
        if not field.set_only or field.spec_name in _SWEEP_EXCLUDE:
            continue
        if field.reg_name in ("SIP_DIS", "SYS_DIS"):
            mask, pin = _DIS_FUNCTION_GROUP
            out.append((field.reg_name, mask, pin))
        else:
            out.append((field.reg_name, field.used_mask, None))
    return tuple(out)


def spec_lock_walk() -> tuple[tuple[str, int, int, int, int], ...]:
    """``LOCK`` as both RDL windows.

    Each cell is ``(rdl_name, used_mask, word_idx, sensed_mask, set_mask)``.
    Assigned slots stay 0 at sense. ``LOCKS_SPARE`` stages ones only in the
    unassigned half; the assigned half is set from zero after the other
    rows finish. The policy read-lock bits are not walked.
    """
    w0, w1, spare = (~(POLICY_READ_LOCK_MASK >> (32 * i)) & 0xFFFF_FFFF for i in range(3))
    return (
        ("LOCKS", w0, 0, 0, w0),
        ("LOCKS", w1, 1, 0, w1),
        (
            "LOCKS_SPARE",
            spare,
            0,
            _LOCK_UNASSIGNED,
            _LOCK_ASSIGNED & spare,
        ),
    )


def spec_writable_shadow_walk() -> tuple[tuple[str, int], ...]:
    """Every ``otp_fuse_controller.adoc`` SW-writable ``true`` row (not set-only), with its
    used mask over the whole field."""
    return tuple((field.reg_name, field.used_mask) for field in spec_fields() if not field.set_only)


def spec_walked_rows() -> frozenset[str]:
    """Specification field names reached by the set-only, lock, or writable walk.

    ``LOCK`` is counted only when both ``LOCKS`` and ``LOCKS_SPARE`` are in
    the lock walk. A spare-only substitute does not count.
    """
    rdl_to_spec = {f.reg_name: f.spec_name for f in spec_fields()}
    names = {rdl_to_spec[n] for n, _, _ in spec_set_only_walk()}
    names.update(rdl_to_spec[n] for n, _ in spec_writable_shadow_walk())
    lock_rdl = {n for n, *_ in spec_lock_walk()}
    if {"LOCKS", "LOCKS_SPARE"} <= lock_rdl:
        names.add("LOCK")
    return frozenset(names)


def _selftest() -> None:
    fields = spec_fields()
    assert len(fields) == 44, f"DV-owned map has {len(fields)} rows, want 44"
    by_reg = {f.reg_name: f for f in fields}
    assert by_reg["REQUIRED_SIGNERS"].set_only is False
    assert "REQUIRED_SIGNERS" not in SECURE_TM_BLOCKED
    assert by_reg["REQUIRED_ALGS"].set_only is True
    assert by_reg["SYSCLK_FREQ_MHZ"].used_bits == 11
    assert "SEP_SPI_CTRL_FIELD_EN" not in by_reg
    assert spec_num_fuse_bits() == 8192
    assert spec_secret_regs() == SECRET_REGS
    walk = spec_set_only_walk()
    assert [n for n, _, _ in walk] == [
        "SIP_DIS",
        "SYS_DIS",
        "PUBK_REVOKE",
        "BL1_VERSION",
        "BL2_VERSION",
        "REQUIRED_ALGS",
        "SIGNATURE_REVOKE",
        "VERIFIER_REVOKE",
        "VERIFIER_VERSION",
    ]
    lock = spec_lock_walk()
    assert [n for n, *_ in lock] == ["LOCKS", "LOCKS", "LOCKS_SPARE"]
    assert {n for n, *_ in lock} == {"LOCKS", "LOCKS_SPARE"}
    assert lock[0][2] == 0 and lock[1][2] == 1
    assert lock[2][3] == _LOCK_UNASSIGNED
    assert [(c[1], c[4]) for c in lock] == [
        (~(1 << 17) & 0xFFFF_FFFF,) * 2,
        (~(0b101 << 11) & 0xFFFF_FFFF,) * 2,
        (~0x28_0002 & 0xFFFF_FFFF, _LOCK_ASSIGNED & ~0x28_0002),
    ]
    writable = spec_writable_shadow_walk()
    assert len(writable) == 33
    assert dict(writable)["REQUIRED_SIGNERS"] == (1 << 44) - 1
    assert dict(writable)["SYSCLK_FREQ_MHZ"] == 0x7FF
    assert dict(writable)["SPARE7"] == (1 << 192) - 1
    set_only = {n: m for n, m, _pin in walk}
    assert set_only["REQUIRED_ALGS"] == (1 << 40) - 1
    assert set_only["SIGNATURE_REVOKE"] == (1 << 40) - 1
    assert set_only["SIP_DIS"] == 0xFFFF << 48
    assert POLICY_LOCK_MASK == (0b11 << 16) | (0b1111 << 42) | (0b11 << 64) | (0b1111 << 82)
    assert spec_walked_rows() == {f.spec_name for f in fields} - {"LC_STATE"}


_selftest()
