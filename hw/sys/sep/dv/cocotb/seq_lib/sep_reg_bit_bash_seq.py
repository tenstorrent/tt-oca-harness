# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""CSR reset / RW / RO / reserved sweep for sep_reg_bit_bash_rand_test.

Walks the generated SystemRDL export in env/sep_reg_meta.py. Not a RAL model.
SepRegBitBashCfg is the single source of truth for which registers get a reset
check, which take a write bash, and the seed-selected walk order.

Exclusions are data: one reason string per entry. A silent skip is a bug.
``iter_register_walk`` takes one row per register instance of the shared
register model and counts what it cannot bind (``nometa``) instead of
dropping it without a tally. The sweep walks its ``words``: one row per 32-bit
word, so the upper words of a 64-bit or 256-bit register are reset-compared,
bashed and touched under their own masks at their own addresses.
Inbound-filter START/END stay in the write sweep under the full export
mask. ``axi_filter_wrap`` rewrites a same-beat window only
(``START[2:0]->0``, ``END[2:0]->1``; END reset ``0x7``). Solo bash keeps
the peer at reset, so the checker compares readback to that wrap model
rather than stripping ``[2:0]`` from the mask.

Full complement bash stays on no-side-effect blocks. The masked storage
touch is wider: every register the safety gate admits gets a seed-derived
``x`` inside the software-usable mask, a ``(readback & mask) == (x & mask)``
compare, and a restore to reset. The gate is
``touch_reason(info) is None and side_effect_reason(info) is None``.
``touch_reason`` alone is NOT a gate: it consults reset_reason, the mask,
name suffixes and the touch deny tables, and never the write-side
side-effect tables, so on its own it admits the outbound-filter,
alias-remap and fabric-remap banks whose write redirects or drops a live
beat. ``TOUCH_BLOCKS`` is the anti-vacuity list of IPs that must each
still contribute at least one touch.
"""

from __future__ import annotations

import contextlib
from collections import defaultdict
from dataclasses import replace

from env.sep_axi_agent import SepAxiOp
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import AXI_BUS_BYTES
from ocah_regwalk import FieldSpec, RegInst
from ocah_regwalk import reset_reason as rdl_reset_reason
from ocah_regwalk import write_reason as rdl_write_reason
from sep_reg_meta import (
    INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0,
    KM_MAILBOX_SEP,
    RegAccess,
    RegInfo,
    iter_register_walk,
    reg_hw_updating,
)

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq

# (block, name) -> reason. name None = every register in the block.
# kind is consulted by the cfg, not stored here: RESET_EXCLUDE vs WRITE_EXCLUDE.
# The shared ``ocah_regwalk.reset_reason`` arms run first; these tables hold what
# those arms do not decide, and ``SepRegBitBashCfg`` raises on a row whose every
# register the arms already refuse, or on a row that matches no register. The
# shared arm for a read side effect (an ``onread`` field) refuses the sixteen
# mailbox ``ERROR_FLAGS`` (``rclr``) and the three entropy_source ``*_RDATA``
# ports (``ruser``). The mailbox ``READ_DATA`` ports are not its work: the
# AXIL mailbox ones are ``sw = r`` with no declared reset, and
# ``KM_MAILBOX_SEP`` ``SEP_READ_DATA`` is the hand ``READ_DATA`` row below.
# An all-volatile register is not refused by
# the shared arms (its reset value is what a read returns until hardware moves
# it), so a row here names each one hardware moves before the walk reads it.
RESET_EXCLUDE: dict[tuple[str, str | None], str] = {
    ("PIC", None): "CPU-internal PIC, not on the CPU-LSU splice",
    ("SEP_EXTERNAL_EFUSE_SHIM_CTRL", None): "adopter extension window",
    (
        "SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL",
        None,
    ): "OTP-trigger; a program/read hangs the command mux",
    ("SEP_EFUSE_WRAP_EFUSE_MMR", None): "OTP-trigger",
    ("SEP_EFUSE_WRAP_SEP_EFUSE_MAP", None): "hw-driven shadow under +skip_fuse_sense",
    ("SEP_LIFECYCLE_CTRL", None): "hw-driven feat_ctrl / demote",
    ("SEP_CPU_CTRL", "REFERENCE_COUNTER"): "hw-driven free-running counter",
    ("SEP_CPU_CTRL", "SEP_TEST_CTRL"): "hw-driven straps",
    ("SEP_CPU_CTRL", "SEP_FUSE_SENSE_STATUS"): "hw-driven fuse-sense status",
    ("SEP_CPU_CTRL", "SMC_FUSE_SENSE_STATUS"): "hw-driven fuse-sense status",
    ("WDT_TIMER", "WKUP_COUNT_HI"): "hw-driven timer",
    ("WDT_TIMER", "WKUP_COUNT_LO"): "hw-driven timer",
    ("WDT_TIMER", "WDOG_COUNT"): "hw-driven timer",
}


# ENTROPY_SOURCE registers hardware may change while the noise source runs: a
# reset compare on one measures elapsed time, not the DUT's reset value. The set
# is `sw = r` minus proven constants, derived in sep_reg_meta.reg_hw_updating so
# the dead-space store compare uses the SAME source and the two cannot drift
# apart. HT_WATERMARK_NUM is `sw = rw` (a mode selector) and stays in the walk.
# Resolved on first use so importing this module does not need the JSON on disk.
def esrc_reset_skip() -> frozenset[str]:
    """ENTROPY_SOURCE registers whose read value is not the POR value (cached)."""
    cached = getattr(esrc_reset_skip, "_cache", None)
    if cached is None:
        cached = esrc_reset_skip._cache = reg_hw_updating("entropy_source")
    return cached


# Name suffixes excluded from reset and write. Each carries a reason.
RESET_EXCLUDE_SUFFIX: dict[str, str] = {
    "STATUS": "hw-driven",
    "READ_DATA": "FIFO",
}

# Blocks the aggressive complement/all-ones bash may not enter, block-wide.
# A blanket: the reason names what the block as a whole holds, so a plain
# storage register inside one is still a legal masked touch. touch_reason
# refines these per register, which is how the storage touch reaches AES,
# HMAC, KMAC, OTBN, SECURE_DMA, SPI_CONTROLLER, WDT_TIMER and the mailboxes.
WRITE_EXCLUDE: dict[tuple[str, str | None], str] = {
    ("SECURE_DMA", None): "trigger",
    ("WDT_TIMER", None): "trigger",
    ("SEP_RESET_CTRL", None): "trigger",
    ("OTBN", None): "needs-init",
    ("AES", None): "key / trigger",
    ("HMAC", None): "key / FIFO",
    ("KMAC", None): "key / FIFO",
    ("KM_MAILBOX_SEP", None): "FIFO / trigger",
    ("AXIL_MAILBOX", None): "FIFO",
    ("SPI_CONTROLLER", None): "trigger",
}

# Registers whose write has a side effect beyond its own storage (it moves
# the LSU, changes the fabric window, re-selects the entropy source or fires a
# key wipe), or whose storage another test grades. No write path may touch one,
# so write_reason and the masked storage touch both gate on this table through
# side_effect_reason. What the RDL field contract states (read-only,
# write-one-to-set) is refused before these rows by contract_write_reason;
# dead_side_effect_rows keeps such a row out.
SIDE_EFFECT_EXCLUDE: dict[tuple[str, str | None], str] = {
    ("SEP_CPU_CTRL", "CLOCK_GATE_CTRL"): "storage graded by sep_address_map_test",
    ("SEP_CPU_CTRL", "SEP_GLOBAL_BASE_ADDR"): "side-effect: fabric remap",
    ("SEP_CPU_CTRL", "SEP_LOCAL_BASE_ADDR"): "side-effect: fabric remap",
    ("SEP_CPU_CTRL", "SMU_GLOBAL_BASE_ADDR"): "side-effect: fabric remap",
    ("SEP_CPU_CTRL", "SMU_REGION_SIZE"): "side-effect: fabric remap",
    ("SEP_CPU_CTRL", "EXT_TRNG_SRC_SEL"): "side-effect: entropy mux",
    ("SEP_CPU_CTRL", "KM_WIPE_CTRL"): "trigger",
    ("SEP_CPU_CTRL", "SEP_SW_DEBUG"): "storage graded by sep_address_map_test",
}

# Write bash stays on blocks whose restore cannot redirect the LSU.
# Inbound START/END stay in the sweep; inbound_addr_expected() models the wrap.
WRITE_SAFE_PREFIXES = (
    "SEP_SCRATCH_WRAP_SCRATCH_COLD",
    "SEP_SCRATCH_WRAP_SCRATCH_WARM",
    "SEP_CPU_CTRL",
    "INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_",
)

# Anti-vacuity list, not the touch set: the touch set is every register the
# gate admits. Each of these IPs sits outside WRITE_SAFE_PREFIXES, so its only
# write coverage is the masked touch. If the export or a deny table stops
# admitting any register in one of them, the cfg raises instead of quietly
# shipping a narrower sweep.
#
# A SHADOWED candidate takes the dual write touch_write issues, so it is a
# valid storage touch; the shadowed control registers stay denied because
# their value has side effects. An INTR_ENABLE row is evidence of block decode
# and storage, not of the engine.
TOUCH_BLOCKS: tuple[str, ...] = (
    "AES",
    "HMAC",
    "KMAC",
    "OTBN",
    "SECURE_DMA",
    "SPI_CONTROLLER",
    "WDT_TIMER",
    "AXIL_MAILBOX_INBOUND_MAILBOX_0",
    "AXIL_MAILBOX_OUTBOUND_MAILBOX_0",
)

# Not usable as a plain storage RW touch, for a reason the RDL field contract
# does not state (key material, a trigger, an engine that updates the value, a
# multi-field encoding that rejects a random mask-legal value). What the
# contract does state is refused before these rows by contract_write_reason:
# a read-only, write-only, W1C / W0C / woset, read-clear or singlepulse field
# under the written mask. dead_touch_rows keeps a row that the contract
# already answers out of these tables.
_TOUCH_DENY_SUBSTR: dict[str, str] = {
    "KEY": "key material",
    "IV_": "key material",
    "WIPE": "trigger",
    "LOAD_CHECKSUM": "hw-produced result",
    "INSN_CNT": "engine-updated",
    # Labels follow the access vocabulary of sep_reg_meta (read-write, read-only, ...).
    "ERR_BITS": "hw-updated status (read-write, volatile)",
    "CTRL_SHADOWED": "shadowed control",
    "CFG_SHADOWED": "shadowed control",
    "CTRL_GCM": "multi-field encoding",
    "CONTROL": "trigger",
    "WDOG_CTRL": "arms the watchdog",
    "WKUP_CTRL": "arms the wakeup timer",
    "SW_RESET": "trigger",
    "CLEAR_INTR": "selects the interrupt-clear writes of a handshake transfer",
}

# Exact names: enable-ish and multi-field CSRs the RDL declares as plain rw
# storage but that do not behave as such under a random ``x``.
_TOUCH_DENY_NAME: dict[str, str] = {
    # HT_WATERMARK_NUM.WATERMARK_NUM carries `encode = WATERMARK_TEST`:
    # "Unsupported values are sanitized to REPCNT_HI", so a legal encoding lands
    # and any other reads back 0.
    "HT_WATERMARK_NUM": "enumerated selector; an unsupported value sanitizes",
    # EDN and CSRNG CTRL enable the block; otbn.hjson CTRL: "Writes are ignored
    # if OTBN is not idle".
    "CTRL": "enables the block, or accepts a write only while the block is idle",
    "CFG": "multi-field encoding",
    "RANGE_VALID": "arms the range",
    # axil_mailbox.rdl WIRQT / RIRQT: a value of MailboxDepth or more "gets
    # reduced to MailboxDepth - 1", so most mask-legal values do not read back.
    "RIRQT": "clamped to FIFO depth",
    "WIRQT": "clamped to FIFO depth",
    # ABR key-vault read controls (kv_def.rdl `kv_read_ctrl_reg`, `swwe` on
    # every field). `read_en` is `hwclr` and "initiates copying of data from the
    # key vault". Hardware decides when a write lands, so a written value has no
    # stated readback, and a set `read_en` starts an operation under the rest
    # of the sweep. KV_MLKEM_SHAREDKEY_WR_CTRL is refused as key material above.
    "KV_MLDSA_SEED_RD_CTRL": "starts a key-vault read; hw-gated write enable",
    "KV_MLKEM_SEED_RD_CTRL": "starts a key-vault read; hw-gated write enable",
    "KV_MLKEM_MSG_RD_CTRL": "starts a key-vault read; hw-gated write enable",
}

# Remap / outbound-filter writes are reset-checked only: an unprogrammed
# alias region still rewrites a live beat, and an outbound-filter window
# programmed under a random value drops live beats. No write path may enter
# these banks, the masked storage touch included.
SIDE_EFFECT_EXCLUDE_PREFIXES: dict[str, str] = {
    "SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_": "side-effect: alias remap rewrites LSU",
    "SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_": "side-effect: outbound remap",
    "SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP_": "side-effect: outbound remap",
    "OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_": "side-effect: outbound filter drop",
}

# Blanket bash exclusion, refined per register by touch_reason: the mailbox
# data ports are a FIFO, but IRQEN in the same block is plain storage.
WRITE_EXCLUDE_PREFIXES: dict[str, str] = {
    "AXIL_MAILBOX_": "FIFO",
}

# Beat granule. hw/ip/axi_filter/doc/index.adoc (Address Range Granule): with
# allow_burst = 0 the granule is the data bus width and address bits [2:0] are
# ignored, so the mask is one less than the bus width in bytes.
_GRANULE = AXI_BUS_BYTES - 1
_INBOUND_ADDR = frozenset({"START_ADDR", "END_ADDR"})
# Peer at reset during solo bash (each bash restores before the next reg), taken
# from the generated export rather than transcribed: the value for START_ADDR is
# the peer END_ADDR's reset, and vice versa.
_INBOUND_PEER_RESET = {
    "START_ADDR": INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.reset("END_ADDR"),
    "END_ADDR": INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.reset("START_ADDR"),
}


def write_mask(info: RegInfo) -> int:
    """Software-usable bits a complement write must move.

    ``KM_MAILBOX_SEP.SEP_CTRL`` carries FLUSH inside the software-usable mask:
    the field is write-1 and hardware clears it when the flush completes, so it
    never reads back what a random ``x`` wrote. The two response bits beside it
    are plain storage, so only the pulse bit leaves the mask.
    """
    mask = info.mask
    if info.block == "KM_MAILBOX_SEP" and info.name == "SEP_CTRL":
        mask &= ~(KM_MAILBOX_SEP.field_mask("SEP_CTRL", "flush") >> (32 * info.word))
    return mask & 0xFFFF_FFFF


def inbound_addr_expected(name: str, written: int) -> int:
    """Readback after a solo START/END write with the peer at reset.

    ``allow_burst`` reset is 0, so the granule is 8 bytes
    (``hw/ip/axi_filter/doc/index.adoc``, ``filter_ctrl.rdl``):
    when START and END share a beat, START[2:0] clears and END[2:0] sets;
    otherwise the write lands. The 4 KB granule is CHK-PAGE-WIDEN.
    """
    written &= 0xFFFF_FFFF
    peer = _INBOUND_PEER_RESET[name]
    if (written >> 3) != (peer >> 3):
        return written
    if name == "START_ADDR":
        return written & ~_GRANULE
    return (written & ~_GRANULE) | _GRANULE


def _is_inbound_addr(info: RegInfo) -> bool:
    """START/END low word, the word the same-beat wrap rewrites.

    An upper-word write moves the address out of the peer's beat or back into
    it, and the wrap rewrites only bits [2:0], so an upper word reads back what
    was written.
    """
    return (
        info.block.startswith("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_")
        and info.name in _INBOUND_ADDR
        and info.word == 0
    )


def touch_reason(info: RegInfo) -> str | None:
    """Why this register does not behave as plain storage, or None if it does.

    Mirrors reset_reason/write_reason: every exclusion carries a reason the
    cfg tallies, so the summary accounts for every inventory register.
    Export symbols the register model cannot bind are counted by
    ``iter_register_walk`` (``nometa``), not here.

    Not a complete gate on its own. It answers "is the storage plain?", not
    "is a write safe?", so a caller must also clear side_effect_reason before
    it writes. Alone it admits the outbound-filter, alias-remap and
    fabric-remap banks.
    """
    why = reset_reason(info)
    if why is not None:
        return why
    why = contract_write_reason(info)
    if why is not None:
        return why
    # A hand-built row carries no model instance, so the two arms the contract
    # would have answered are repeated on the row's own access shape and mask.
    # Software cannot write a read-only register, so the touch would write
    # nothing and then compare the readback against the value it meant to
    # write. The reset arms above do not cover this one: a read-only register
    # that DOES declare a reset (abr_reg.rdl MLDSA_VERIFY_RES, `sw = r` with
    # `resetsignal`) is a real reset-compare row and a bogus touch row.
    if info.access.access == frozenset({"read-only"}):
        return "sw=r; a write does not reach storage"
    if info.mask == 0:
        return "no software-usable field"
    why = _suffix_reason(info.name)
    if why is not None:
        return why
    row = _touch_row(info.name)
    return None if row is None else row[1]


def _touch_row(name: str) -> tuple[str, str] | None:
    """The hand touch-deny row that decides ``name``: (row label, reason), or None."""
    why = _TOUCH_DENY_NAME.get(name)
    if why is not None:
        return name, why
    for frag, reason in _TOUCH_DENY_SUBSTR.items():
        if frag in name:
            return f"*{frag}*", reason
    return None


def dead_touch_rows(inventory: tuple[RegInfo, ...]) -> list[str]:
    """Hand touch-deny rows that decide no register of the inventory.

    A register reaches the hand rows only after the reset arms and the RDL
    write arms (``contract_write_reason``) let it through. A row that decides
    none is either a name the register model does not carry or one the field
    contract already refuses, so it states nothing. ``SepRegBitBashCfg``
    raises on a non-empty answer.
    """
    rows = [*_TOUCH_DENY_NAME]
    rows += [f"*{frag}*" for frag in _TOUCH_DENY_SUBSTR]
    seen: set[str] = set()
    for info in inventory:
        if (
            reset_reason(info) is not None
            or contract_write_reason(info) is not None
            or _suffix_reason(info.name) is not None
        ):
            continue
        row = _touch_row(info.name)
        if row is not None:
            seen.add(row[0])
    return sorted(row for row in rows if row not in seen)


def dead_side_effect_rows(inventory: tuple[RegInfo, ...]) -> list[str]:
    """``SIDE_EFFECT_EXCLUDE`` rows that decide no register of the inventory.

    ``write_reason`` and the storage touch both ask the reset arms and the RDL
    write arms before this table. A row that decides none names no register of
    the model, or only registers that those arms or a more specific row refuse.
    ``SepRegBitBashCfg`` raises on a non-empty answer.
    """
    seen: set[tuple[str, str | None]] = set()
    for info in inventory:
        if reset_reason(info) is not None or contract_write_reason(info) is not None:
            continue
        for key in ((info.block, info.name), (info.block, None)):
            if key in SIDE_EFFECT_EXCLUDE:
                seen.add(key)
                break
    return sorted(
        f"{block}.{name or '*'}" for block, name in SIDE_EFFECT_EXCLUDE if (block, name) not in seen
    )


# Registers no write path may reach, whatever table or arm refuses them. Only
# an RDL field property (``woset`` / ``wzc`` / ``woclr``, read-only,
# singlepulse, read-clear) keeps each one out of a write, and a write would
# set a lock, move the fabric window, clear a status or fire a trigger, so the
# names are pinned here: ``SepRegBitBashCfg`` and the order sweep raise when one
# is admitted to the write bash or the storage touch, and when a pattern matches
# no register.
MUST_REFUSE_NAME: dict[str, str] = {
    "FIPS_LOCK": "sticky lock; setting it freezes the block for the rest of the run",
    "SEP_NMI_VEC_LOCK": "write-one-to-set lock",
    "EXT_TRNG_SRC_SEL_LOCK": "write-one-to-set lock",
    "SEP_REGION_SIZE": "read-only size of the fabric window",
    "WKUP_CAUSE": "write-zero-to-clear status",
    "NOISE_OBS_CTRL": "write-only singlepulse flush inside the mask",
    "INTR_STATE": "W1C status",
    "IRQS": "W1C status",
    "ERROR_FLAGS": "read-clear status",
    "INTR_BLOCK_RF_ERROR_INTERNAL_INTR_R": "W1C status",
    "INTR_BLOCK_RF_NOTIF_INTERNAL_INTR_R": "W1C status",
    "INTR_BLOCK_RF_ERROR_INTR_TRIG_R": "write-one-to-set singlepulse trigger",
    "INTR_BLOCK_RF_NOTIF_INTR_TRIG_R": "write-one-to-set singlepulse trigger",
}
MUST_REFUSE_SUBSTR: dict[str, str] = {
    "REGWEN": "sticky lock",
}
MUST_REFUSE_SUFFIX: dict[str, str] = {
    "_STS": "hw-driven status",
}


def _must_refuse_row(name: str) -> str | None:
    if name in MUST_REFUSE_NAME:
        return name
    for frag in MUST_REFUSE_SUBSTR:
        if frag in name:
            return f"*{frag}*"
    for suffix in MUST_REFUSE_SUFFIX:
        if name.endswith(suffix):
            return f"*{suffix}"
    return None


def must_refuse_violations(inventory: tuple[RegInfo, ...]) -> list[str]:
    """What breaks the must-refuse list: an admitted register, or a pattern with no register.

    A register is admitted when ``write_reason`` lets it into the write bash or
    the touch gate (``touch_reason`` and ``side_effect_reason``) lets it into
    the storage touch.
    """
    rows = [*MUST_REFUSE_NAME]
    rows += [f"*{frag}*" for frag in MUST_REFUSE_SUBSTR]
    rows += [f"*{suffix}" for suffix in MUST_REFUSE_SUFFIX]
    seen: set[str] = set()
    out: list[str] = []
    for info in inventory:
        row = _must_refuse_row(info.name)
        if row is None:
            continue
        seen.add(row)
        if write_reason(info) is None:
            out.append(f"{info.block}.{info.label} admitted to the write bash")
        if touch_reason(info) is None and side_effect_reason(info) is None:
            out.append(f"{info.block}.{info.label} admitted to the storage touch")
    out += [f"{row} matches no register" for row in rows if row not in seen]
    return sorted(out)


def contract_write_reason(info: RegInfo) -> str | None:
    """Why the RDL field contract says a write of the walked mask does not read back.

    The shared ``ocah_regwalk.write_reason`` on the model instance the row was
    read from, over the mask the walk writes (``write_mask``, placed at the
    row's word): no writable
    field, or a read-only, write-modified, read-modified or singlepulse field
    under the mask. Its volatile arm is off. The RDL marks a field volatile
    whenever hardware can also write it, and that covers both a status bit and
    a programmed address the walk does prove (the inbound-filter START/END,
    the SECURE_DMA addresses), so hardware-owned storage stays named in the
    hand tables. A hand-built row carries no instance and gets None.
    """
    if info.inst is None:
        return None
    return rdl_write_reason(info.inst, write_mask(info) << (32 * info.word), volatile=False)


def touch_write_value(before: int, mask: int, rng: SepSeededRng) -> int:
    """Seed-derived ``x`` in the software field; differs from ``before & mask``."""
    field = rng.getrandbits(32) & mask
    cur = before & mask
    if mask != 0 and field == cur:
        field ^= mask & -mask
    return (before & ~mask & 0xFFFF_FFFF) | field


def _lookup(table: dict[tuple[str, str | None], str], block: str, name: str) -> str | None:
    return table.get((block, name)) or table.get((block, None))


def _suffix_reason(name: str) -> str | None:
    for suffix, reason in RESET_EXCLUDE_SUFFIX.items():
        if name == suffix or name.endswith("_" + suffix):
            return reason
    if "KEY" in name.split("_"):
        return "key"
    return None


_NO_RESET_WORD = "no field with an RDL reset; the default is a placeholder"
# The register description gives an upper word with no field no read value
# (Access "-" on bits 63:32 of the scratch and CPU control registers).
_NO_FIELD_WORD = "upper word with no field; no stated read value"


def reset_reason(info: RegInfo) -> str | None:
    """Why a reset read-compare on this register proves nothing, or None.

    The RDL arms come first and are the shared ``ocah_regwalk.reset_reason`` on
    the model instance the row was read from: a register software cannot read
    returns no storage; a read-only register with no declared reset is driven
    by hardware; a register whose every storage bit lacks a constant reset has
    only placeholder zeros to compare against. The shared arm judges the whole
    register, so the same test runs again on the 32-bit word the row compares:
    a wider register whose walked word holds only such bits is skipped too. A
    word with only some such bits stays a row, and ``check_reset`` masks those bits out
    (``reset_compare_mask``). A hand-built row carries no instance and is plain
    storage as far as the RDL arms go.

    The hand tables follow, for what the field contract does not state.
    """
    if info.inst is not None:
        why = rdl_reset_reason(info.inst)
        if why is not None:
            return why
    if info.unreset and (info.mask_all & ~info.unreset) == 0:
        return _NO_RESET_WORD
    if info.word > 0 and info.mask_all == 0:
        return _NO_FIELD_WORD
    hit = _lookup(RESET_EXCLUDE, info.block, info.name) or _suffix_reason(info.name)
    if hit is not None:
        return hit
    if info.block == "ENTROPY_SOURCE" and info.name in esrc_reset_skip():
        return "hw-owned; read value is not the POR value"
    return None


def _reset_row_hits(inventory: tuple[RegInfo, ...]) -> dict[str, list[bool]]:
    """Per hand reset row: for each register it decides, whether the shared arms refuse it."""
    hits: dict[str, list[bool]] = {f"{b}.{n or '*'}": [] for b, n in RESET_EXCLUDE}
    hits.update({f"*_{suffix}": [] for suffix in RESET_EXCLUDE_SUFFIX})
    for info in inventory:
        refused = info.inst is not None and rdl_reset_reason(info.inst) is not None
        for key in ((info.block, info.name), (info.block, None)):
            if key in RESET_EXCLUDE:
                hits[f"{key[0]}.{key[1] or '*'}"].append(refused)
                break
        else:
            for suffix in RESET_EXCLUDE_SUFFIX:
                if info.name == suffix or info.name.endswith("_" + suffix):
                    hits[f"*_{suffix}"].append(refused)
                    break
    return hits


def redundant_reset_rows(inventory: tuple[RegInfo, ...]) -> list[str]:
    """Hand reset rows whose every register the shared RDL arms already refuse.

    Such a row names nothing the field contract does not state, so it is dead
    weight that hides which exclusions are still hand-judged. A row that
    matches no register is reported by ``dead_reset_rows``. ``SepRegBitBashCfg``
    raises on a non-empty answer.
    """
    hits = _reset_row_hits(inventory)
    return sorted(row for row, seen in hits.items() if seen and all(seen))


def dead_reset_rows(inventory: tuple[RegInfo, ...]) -> list[str]:
    """Hand reset rows that decide no register of the inventory.

    A row whose block or suffix the register model does not carry excludes
    nothing, and it would start to exclude a register the moment one with that
    name appears. ``SepRegBitBashCfg`` raises on a non-empty answer.
    """
    hits = _reset_row_hits(inventory)
    return sorted(row for row, seen in hits.items() if not seen)


def _access_bits(info: RegInfo, sw: str) -> int:
    """Bits of the row's word in a field with software access ``sw``.

    A hand-built row carries no instance and has none.
    """
    if info.inst is None:
        return 0
    bits = 0
    for field in info.inst.fields:
        if field.sw == sw:
            bits |= field.mask
    return (bits >> (32 * info.word)) & 0xFFFF_FFFF


def readonly_bits(info: RegInfo) -> int:
    """Bits of the row's word in a field that software can only read (sw=r)."""
    return _access_bits(info, "r")


def writeonly_bits(info: RegInfo) -> int:
    """Bits of the row's word in a field that software can only write (sw=w).

    No source states what such a bit reads, so no reset compare grades it.
    """
    return _access_bits(info, "w")


def graded_bits(info: RegInfo) -> int:
    """Bits of the row's word that the write checks grade.

    Every bit of word 0; ``reset_compare_mask`` leaves out the word-0 bits
    that no field holds (``nofield_bits``), whose reset value no source
    states. In an upper word, only the bits a field holds: the register
    description gives the bits of an upper word that no field holds no read
    value (Access "-"). A hand-built row with no model instance uses its
    storage mask.
    """
    if info.word == 0:
        return 0xFFFF_FFFF
    if info.inst is None:
        return info.mask_all
    return _field_bits(info)


def _field_bits(info: RegInfo) -> int:
    """Bits of the row's word that a field of the model instance holds."""
    bits = 0
    for field in info.inst.fields:
        bits |= field.mask
    return (bits >> (32 * info.word)) & 0xFFFF_FFFF


def nofield_bits(info: RegInfo) -> int:
    """Word-0 bits of a model row that no field holds.

    No source states their reset value, so ``reset_compare_mask`` leaves them
    out and ``check_reset`` logs their value as ``INFO-RESET-NOFIELD``. They
    stay in ``graded_bits``: in a row of the write or storage-touch walk, CHK-RO
    or CHK-BLOCK-TOUCH grades them as unchanged by a write. A hand-built row carries no instance and has none.
    """
    if info.word != 0 or info.inst is None:
        return 0
    return ~_field_bits(info) & 0xFFFF_FFFF


def restore_value(info: RegInfo, before: int) -> int:
    """Expected word after the reset value is written back.

    The reset value, with the value read before the first write on the word-0
    bits that no field holds: no source states a reset value for those.
    """
    nofield = nofield_bits(info)
    return (info.reset & ~nofield) | (before & nofield)


def reset_compare_mask(info: RegInfo) -> int:
    """Bits a reset read-compare grades: ``graded_bits`` minus unreset-field bits,
    write-only-field bits and word-0 bits no field holds.

    Reserved fields stay in the compare (they read 0). Fields with no RDL reset
    leave it, because ``info.reset`` holds a generator placeholder for them.
    """
    ungraded = info.unreset | writeonly_bits(info) | nofield_bits(info)
    return graded_bits(info) & ~ungraded & 0xFFFF_FFFF


# Entropy-source sample-clock registers. Software changes a lane's clock source
# or divide only while that generator is disabled (hw/ip/entropy_source/doc/
# architecture.adoc, Noise Generation), so every write to one runs inside a
# RING_OSC_ENABLE = 0 window that SepRegBitBash.gen_off opens and restores.
GEN_OFF_BLOCK = "ENTROPY_SOURCE"
GEN_ENABLE_NAME = "RING_OSC_ENABLE"


def needs_gen_off(info: RegInfo) -> bool:
    """True for a register whose write the generators must be disabled for."""
    if info.block != GEN_OFF_BLOCK:
        return False
    return info.name == "RING_OSC_CTRL" or (
        info.name.startswith("GENERATOR_") and info.name.endswith("_SAMPLE_CLK_CONFIG")
    )


def side_effect_reason(info: RegInfo) -> str | None:
    """Why no write path may touch this register, or None if a write is safe.

    The side-effect half of write_reason, shared with the masked storage touch
    so the two gates cannot drift apart. Covers the registers whose write
    reaches past their own storage -- fabric and alias remap, outbound filter,
    the entropy mux. FILTER_CONFIG carries a read-only field in the same word,
    so a full-mask compare on it measures the generator, not the DUT.
    """
    if info.name == "FILTER_CONFIG":
        return "read-only field in word"
    hit = _lookup(SIDE_EFFECT_EXCLUDE, info.block, info.name)
    if hit is not None:
        return hit
    for prefix, reason in SIDE_EFFECT_EXCLUDE_PREFIXES.items():
        if info.block.startswith(prefix):
            return reason
    return None


def write_reason(info: RegInfo) -> str | None:
    if reset_reason(info) is not None:
        return reset_reason(info)
    why = contract_write_reason(info)
    if why is not None:
        return why
    if info.mask == 0:
        return "no software-usable field"
    hit = side_effect_reason(info)
    if hit is not None:
        return hit
    hit = _lookup(WRITE_EXCLUDE, info.block, info.name)
    if hit is not None:
        return hit
    for prefix, reason in WRITE_EXCLUDE_PREFIXES.items():
        if info.block.startswith(prefix):
            return reason
    if not any(info.block == p or info.block.startswith(p) for p in WRITE_SAFE_PREFIXES):
        return "not a no-side-effect block"
    return None


class SepRegBitBashCfg:
    """Seeded walk of the generated register export.

    Discrete cells every seed: every reset-eligible register word, every
    bash-safe register word, then every register word the masked storage touch
    admits.
    The seed shuffles block order, picks the touch values, and picks whether
    the complement write or the all-ones write runs first. It does not change
    which cells run, so coverage is the same at every seed.
    """

    def __init__(self, seed: int) -> None:
        self.seed = seed
        rng = SepSeededRng(seed)
        walk = iter_register_walk()
        inventory = list(walk.words)
        if not inventory:
            raise RuntimeError("generated register export is empty")
        self.export = walk.export
        self.inventory = walk.inventory
        self.nometa = walk.nometa
        self.words = len(walk.words)
        gen_enable = [
            i for i in inventory if i.block == GEN_OFF_BLOCK and i.name == GEN_ENABLE_NAME
        ]
        if len(gen_enable) != 1:
            raise RuntimeError(f"{GEN_OFF_BLOCK}.{GEN_ENABLE_NAME}: {len(gen_enable)} in export")
        self.gen_enable = gen_enable[0]
        redundant = redundant_reset_rows(walk.words)
        if redundant:
            raise RuntimeError(
                "hand reset exclusions the RDL field contract already covers: "
                + ", ".join(redundant)
            )

        dead = dead_reset_rows(walk.words)
        if dead:
            raise RuntimeError("hand reset exclusions that match no register: " + ", ".join(dead))
        dead = dead_touch_rows(walk.words)
        if dead:
            raise RuntimeError(
                "hand touch exclusions that decide no register (not in the register "
                "model, or already refused by the RDL field contract): " + ", ".join(dead)
            )

        dead = dead_side_effect_rows(walk.words)
        if dead:
            raise RuntimeError(
                "side-effect exclusions that decide no register (not in the register "
                "model, or already refused by a reset arm, the RDL field contract or a "
                "more specific row): " + ", ".join(dead)
            )

        broken = must_refuse_violations(walk.words)
        if broken:
            raise RuntimeError("must-refuse list: " + "; ".join(broken))

        reset_by_block: dict[str, list[RegInfo]] = defaultdict(list)
        write_by_block: dict[str, list[RegInfo]] = defaultdict(list)
        self.reset_skipped: dict[str, int] = defaultdict(int)
        self.write_skipped: dict[str, int] = defaultdict(int)
        for info in inventory:
            why_r = reset_reason(info)
            if why_r is None:
                reset_by_block[info.block].append(info)
            else:
                self.reset_skipped[why_r] += 1
            why_w = write_reason(info)
            if why_w is None:
                write_by_block[info.block].append(info)
            else:
                self.write_skipped[why_w] += 1

        self.reset_blocks = list(reset_by_block)
        rng_order = SepSeededRng(seed ^ 0xA5A5)
        # Shuffle a copy; do not consume the same stream as ones_first.
        for i in range(len(self.reset_blocks) - 1, 0, -1):
            j = rng_order.randrange(0, i + 1)
            self.reset_blocks[i], self.reset_blocks[j] = (
                self.reset_blocks[j],
                self.reset_blocks[i],
            )
        self.write_blocks = [b for b in self.reset_blocks if b in write_by_block]
        self.ones_first = bool(rng.getrandbits(1))
        self.reset_regs = [info for b in self.reset_blocks for info in reset_by_block[b]]
        self.write_regs = [info for b in self.write_blocks for info in write_by_block[b]]
        if not self.reset_regs:
            raise RuntimeError("reset sweep is empty after exclusions")
        if not self.write_regs:
            raise RuntimeError("write sweep is empty after exclusions")
        inbound_words = [0, 0]
        for info in self.write_regs:
            if (
                info.block.startswith("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_")
                and info.name in _INBOUND_ADDR
            ):
                inbound_words[info.word] += 1
        if inbound_words != [32, 32]:
            raise RuntimeError(
                f"inbound START/END write sweep is {inbound_words} (low, upper word), "
                "expected 32 each (16 entries x START/END)"
            )

        # Masked storage touch: every register that is plain storage AND whose
        # write has no side effect. touch_reason alone would admit the
        # outbound-filter, alias-remap and fabric-remap banks, so the two
        # halves are ANDed and the side-effect half is the shared predicate,
        # not a second copy of the tables.
        by_block: dict[str, list[RegInfo]] = defaultdict(list)
        self.touch_skipped: dict[str, int] = defaultdict(int)
        for info in inventory:
            why_t = touch_reason(info) or side_effect_reason(info)
            if why_t is None:
                by_block[info.block].append(info)
            else:
                self.touch_skipped[why_t] += 1
        for block in TOUCH_BLOCKS:
            if not by_block.get(block):
                raise RuntimeError(f"TOUCH_BLOCKS {block}: no RW storage candidate in export")
        rng_touch = SepSeededRng(seed ^ 0xC0FFEE)
        touch: list[tuple[RegInfo, int]] = []
        # touch_reason defers to reset_reason first, so every admitted block is
        # also a reset block: the seed-shuffled reset order carries the touch.
        touch_blocks = [b for b in self.reset_blocks if b in by_block]
        for block in touch_blocks:
            for info in by_block[block]:
                # Value uses reset as the pre-touch image (bring-up leaves POR).
                # Draw over the compared mask, so the value always moves a bit
                # the readback grades; bits outside it stay at reset.
                x = touch_write_value(info.reset, write_mask(info), rng_touch)
                touch.append((info, x))
        self.touch_blocks = touch_blocks
        self.touch_regs = tuple(touch)
        if not self.touch_regs:
            raise RuntimeError("storage touch sweep is empty after exclusions")
        admitted = sum(len(regs) for regs in by_block.values())
        if len(self.touch_regs) != admitted:
            raise RuntimeError(
                f"storage touch sweep is {len(self.touch_regs)} of {admitted} "
                "admitted registers; the block order dropped some"
            )

    def summary(self) -> str:
        skip_r = " ".join(f"{k}={v}" for k, v in sorted(self.reset_skipped.items()))
        skip_w = " ".join(f"{k}={v}" for k, v in sorted(self.write_skipped.items()))
        skip_t = " ".join(f"{k}={v}" for k, v in sorted(self.touch_skipped.items()))
        per_block: dict[str, int] = defaultdict(int)
        for info, _x in self.touch_regs:
            per_block[info.block] += 1
        touches = ",".join(f"{b}={per_block[b]}" for b in self.touch_blocks)
        return (
            f"seed={self.seed} ones_first={int(self.ones_first)} "
            f"export={self.export} inventory={self.inventory} nometa={self.nometa} "
            f"words={self.words} "
            f"reset={len(self.reset_regs)}/{len(self.reset_blocks)}blocks "
            f"write={len(self.write_regs)}/{len(self.write_blocks)}blocks "
            f"touch={len(self.touch_regs)}/{len(self.touch_blocks)}blocks"
            f"[{touches}] "
            f"reset_skip=[{skip_r}] write_skip=[{skip_w}] "
            f"touch_skip=[{skip_t}]"
        )


class SepRegBitBash:
    """Frontdoor AXI sweep driven by SepRegBitBashCfg."""

    def __init__(self, test, gen_enable: RegInfo) -> None:
        self.test = test
        self.gen_enable = gen_enable
        self.gen_off_windows = 0
        self.log = test.logger
        self.reset_ok = 0
        # Reset rows compared with unreset-field bits masked out; a subset of
        # reset_ok, reported so the PASS line does not claim a full-word match.
        self.reset_masked = 0
        self.write_ok = 0
        self.lands_ok = 0
        self.touch_ok = 0
        # Touches that also wrote word-0 bits no field holds.
        self.touch_nofield = 0
        # Touches that also wrote bits of a field software can only read.
        self.touch_readonly = 0
        # Falsifiable-only tallies, reported separately from the register
        # count. ro_ok counts registers with out-of-mask bits that are not
        # reserved, the only bits CHK-RO grades; reserved_ok counts registers
        # with reserved bits, the only bits CHK-RESERVED grades. A register
        # with neither gives that check nothing to catch. Counting those into
        # the PASS line would advertise evidence the sweep never produced.
        self.ro_ok = 0
        self.reserved_ok = 0
        # Inbound START/END prove the same-beat wrap model plus mask[31:3];
        # bits [2:0] are pinned by that model compare, not by the move, so
        # they are not full-mask CHK-WRITE-LANDS evidence.
        self.lands_upper_ok = 0
        # Inbound START/END writes that the same-beat wrap changed on readback.
        self.rounded_ok = 0
        # All-ones writes that read back every software-usable bit set.
        self.lands_ones_ok = 0
        # Registers cleared before the all-ones write because they already
        # read the all-ones result.
        self.ones_cleared = 0

    async def _rd(self, addr: int, *, name: str) -> tuple[int, int]:
        seq = SepAxiAccessSeq(
            f"bash_rd_{name}",
            op=SepAxiOp.READ,
            addr=addr,
            length=4,
            size=2,
        )
        await self.test.start_seq(seq)
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF

    async def _wr(self, addr: int, data: int, *, name: str) -> int:
        seq = SepAxiAccessSeq(
            f"bash_wr_{name}",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=data,
            length=4,
            size=2,
        )
        await self.test.start_seq(seq)
        return seq.resp_code

    @contextlib.asynccontextmanager
    async def gen_off(self, info: RegInfo):
        """Hold every generator disabled around a write to ``info`` if it needs it.

        Writes ``RING_OSC_ENABLE`` = 0 before and its reset value after
        (``needs_gen_off``); any other register passes straight through.
        """
        if not needs_gen_off(info):
            yield
            return
        en = self.gen_enable
        wr = await self._wr(en.addr, 0, name=f"gen_off_{info.name}")
        assert wr == 0, f"CTRL-MISSING GEN-OFF: {en.block}.{en.name} disable write resp={wr}"
        rd, off = await self._rd(en.addr, name=f"gen_off_{info.name}")
        assert rd == 0 and off & en.mask == 0, (
            f"CTRL-MISSING GEN-OFF: {info.name}: {en.name} read 0x{off:08x} resp={rd} "
            f"after the disable, expected 0 under mask 0x{en.mask:08x}"
        )
        try:
            yield
        finally:
            wr = await self._wr(en.addr, en.reset, name=f"gen_on_{info.name}")
            assert wr == 0, f"CTRL-MISSING GEN-OFF: {en.block}.{en.name} enable restore resp={wr}"
            rd, on = await self._rd(en.addr, name=f"gen_on_{info.name}")
            assert rd == 0 and on & en.mask == en.reset & en.mask, (
                f"CTRL-MISSING GEN-OFF: {info.name}: {en.name} read 0x{on:08x} resp={rd} "
                f"after the restore, expected 0x{en.reset & en.mask:08x} under mask "
                f"0x{en.mask:08x}"
            )
        self.gen_off_windows += 1
        self.log.info(
            "CTRL-GEN-OFF PASS: %s ring_osc_enable=0x%08x restored=0x%08x",
            info.name,
            off,
            on,
        )

    async def check_reset(self, info: RegInfo) -> str | None:
        resp, got = await self._rd(info.addr, name=f"{info.block}_{info.label}")
        if resp != 0:
            return (
                f"CHK-RESET FAIL: {info.block}.{info.label} @0x{info.addr:08x} "
                f"resp={resp}, expected OKAY"
            )
        keep = reset_compare_mask(info)
        if (got & keep) != (info.reset & keep):
            return (
                f"CHK-RESET FAIL: {info.block}.{info.label} @0x{info.addr:08x} "
                f"read 0x{got:08x} != reset 0x{info.reset:08x} under mask 0x{keep:08x}"
            )
        self.reset_ok += 1
        nofield = nofield_bits(info)
        if keep != 0xFFFF_FFFF:
            self.reset_masked += 1
            self.log.info(
                "INFO-RESET-MASKED %s.%s @0x%08x read 0x%08x, reset 0x%08x under "
                "mask 0x%08x (unreset-field bits 0x%08x, write-only-field bits "
                "0x%08x and bits with no field 0x%08x not graded) chk=CHK-RESET",
                info.block,
                info.label,
                info.addr,
                got,
                info.reset,
                keep,
                info.unreset,
                writeonly_bits(info),
                (~graded_bits(info) | nofield) & 0xFFFF_FFFF,
            )
        if nofield:
            self.log.info(
                "INFO-RESET-NOFIELD %s.%s bits=0x%08x value=0x%08x",
                info.block,
                info.label,
                nofield,
                got & nofield,
            )
        return None

    async def bash_write(self, info: RegInfo, *, ones_first: bool) -> None:
        tag = f"{info.block}_{info.label}"
        resp, before = await self._rd(info.addr, name=tag)
        assert resp == 0, (
            f"CHK-WRITE FAIL: {info.block}.{info.label} @0x{info.addr:08x} resp={resp} before write"
        )
        inbound = _is_inbound_addr(info)
        mask = write_mask(info)
        # CHK-RESERVED grades the reserved bits and CHK-RO the other out-of-mask
        # bits, so each fails on its own fault. A register with no
        # software-usable field (mask 0) has no reserved compare: its RDL
        # `reserved` field is sw=rw storage (TIMEOUT_COUNT_*) and reads back
        # what was written. A register whose write mask drops a field has none
        # either.
        graded = graded_bits(info)
        rsvd = info.reserved & graded if mask != 0 and mask == info.mask else 0
        ro = ~(mask | rsvd) & graded

        def check_reserved(after: int, step: str) -> None:
            assert after & rsvd == 0, (
                f"CHK-RESERVED FAIL: {info.block}.{info.label} reserved "
                f"0x{rsvd:08x} read 0x{after & rsvd:08x} after {step}"
            )

        async def do_complement(entry: int) -> int:
            pat = (~entry) & 0xFFFF_FFFF
            wr = await self._wr(info.addr, pat, name=f"{tag}_comp")
            assert wr == 0, f"CHK-WRITE FAIL: {info.block}.{info.label} complement write resp={wr}"
            rd, after = await self._rd(info.addr, name=f"{tag}_comp")
            assert rd == 0, f"CHK-WRITE FAIL: {info.block}.{info.label} complement read resp={rd}"
            if inbound:
                expected = inbound_addr_expected(info.name, pat)
                assert after == expected, (
                    f"CHK-WRITE FAIL: {info.block}.{info.label} wrote "
                    f"0x{pat:08x} read 0x{after:08x}, expected 0x{expected:08x} "
                    f"(same-beat wrap vs peer reset)"
                )
                # The pattern is the complement of the entry value, so a
                # readback equal to the wrap model has moved every bit of
                # mask[31:3]; the compare above is the whole check.
                self.lands_upper_ok += 1
                return after
            moved = (entry ^ after) & 0xFFFF_FFFF
            check_reserved(after, "complement")
            if rsvd:
                self.reserved_ok += 1
            leaked = moved & ro
            assert leaked == 0, (
                f"CHK-RO FAIL: {info.block}.{info.label} bits outside mask "
                f"0x{mask:08x} and reserved 0x{rsvd:08x} moved 0x{leaked:08x} "
                f"(before 0x{entry:08x} after 0x{after:08x})"
            )
            if ro:
                self.ro_ok += 1
            if mask != 0:
                landed = moved & mask
                assert landed == mask, (
                    f"CHK-WRITE-LANDS FAIL: {info.block}.{info.label} mask "
                    f"0x{mask:08x} moved 0x{landed:08x} "
                    f"(before 0x{entry:08x} after 0x{after:08x})"
                )
                self.lands_ok += 1
            return after

        async def clear_before_ones(entry: int) -> int:
            """Clear the writable bits when they already read as the all-ones result.

            Otherwise a dropped all-ones write leaves the readback it grades.
            """
            if inbound:
                if entry != inbound_addr_expected(info.name, 0xFFFF_FFFF):
                    return entry
                expected = inbound_addr_expected(info.name, 0)
                pat = 0
            else:
                if mask == 0 or entry & mask != mask:
                    return entry
                pat = entry & ~mask & 0xFFFF_FFFF
            wr = await self._wr(info.addr, pat, name=f"{tag}_clear")
            assert wr == 0, (
                f"CHK-WRITE FAIL: {info.block}.{info.label} pre-ones clear write resp={wr}"
            )
            rd, got = await self._rd(info.addr, name=f"{tag}_clear")
            assert rd == 0, (
                f"CHK-WRITE FAIL: {info.block}.{info.label} pre-ones clear read resp={rd}"
            )
            if inbound:
                assert got == expected, (
                    f"CHK-WRITE FAIL: {info.block}.{info.label} pre-ones clear read "
                    f"0x{got:08x}, expected 0x{expected:08x}"
                )
            else:
                assert got & mask == 0, (
                    f"CHK-WRITE-LANDS FAIL: {info.block}.{info.label} pre-ones clear read "
                    f"0x{got:08x} mask 0x{mask:08x}"
                )
            self.ones_cleared += 1
            return got

        async def do_ones(entry: int) -> int:
            pat = 0xFFFF_FFFF
            entry = await clear_before_ones(entry)
            wr = await self._wr(info.addr, pat, name=f"{tag}_ones")
            assert wr == 0, f"CHK-WRITE FAIL: {info.block}.{info.label} all-ones write resp={wr}"
            rd, after = await self._rd(info.addr, name=f"{tag}_ones")
            assert rd == 0, f"CHK-WRITE FAIL: {info.block}.{info.label} all-ones read resp={rd}"
            if inbound:
                expected = inbound_addr_expected(info.name, pat)
                assert after == expected, (
                    f"CHK-WRITE FAIL: {info.block}.{info.label} all-ones read "
                    f"0x{after:08x}, expected 0x{expected:08x}"
                )
                return after
            check_reserved(after, "all-ones")
            leaked = (entry ^ after) & ro
            assert leaked == 0, (
                f"CHK-RO FAIL: {info.block}.{info.label} all-ones moved outside mask "
                f"and reserved 0x{leaked:08x}"
            )
            if mask != 0:
                assert after & mask == mask, (
                    f"CHK-WRITE-LANDS FAIL: {info.block}.{info.label} all-ones read "
                    f"0x{after:08x} mask 0x{mask:08x}"
                )
                self.lands_ones_ok += 1
            return after

        async def do_round() -> None:
            """Write the peer's beat with every granule bit opposite to its wrap value.

            The rounded value is the reset value, so an all-ones write goes first:
            a dropped rounding write then reads back all ones.
            """
            round_pat = _GRANULE if info.name == "START_ADDR" else 0
            for pat in (0xFFFF_FFFF, round_pat):
                expected = inbound_addr_expected(info.name, pat)
                wr = await self._wr(info.addr, pat, name=f"{tag}_round")
                assert wr == 0, (
                    f"CHK-WRITE FAIL: {info.block}.{info.label} rounding write resp={wr}"
                )
                rd, after = await self._rd(info.addr, name=f"{tag}_round")
                assert rd == 0, f"CHK-WRITE FAIL: {info.block}.{info.label} rounding read resp={rd}"
                assert after == expected, (
                    f"CHK-WRITE FAIL: {info.block}.{info.label} rounding wrote "
                    f"0x{pat:08x} read 0x{after:08x}, expected 0x{expected:08x}"
                )
            self.rounded_ok += 1

        if ones_first:
            mid = await do_ones(before)
            await do_complement(mid)
        else:
            mid = await do_complement(before)
            await do_ones(mid)

        wr = await self._wr(info.addr, info.reset, name=f"{tag}_restore")
        assert wr == 0, f"CHK-WRITE FAIL: {info.block}.{info.label} restore write resp={wr}"
        rd, got = await self._rd(info.addr, name=f"{tag}_restore")
        assert rd == 0, f"CHK-WRITE FAIL: {info.block}.{info.label} restore read resp={rd}"
        want = restore_value(info, before)
        assert got & graded == want & graded, (
            f"CHK-WRITE FAIL: {info.block}.{info.label} restore read 0x{got:08x} "
            f"!= 0x{want:08x} (reset 0x{info.reset:08x}) under mask 0x{graded:08x}"
        )
        self.write_ok += 1
        if inbound:
            await do_round()

    async def touch_write(self, info: RegInfo, x: int) -> tuple[int, int]:
        """RW storage proof: write ``x``, check ``(read & mask) == (x & mask)``.

        The word-0 bits that no field holds, and the bits of a field that
        software can only read, are written with the complement of their value
        before the write, so a register that stores one moves it.

        Returns the value written and the readback the compare graded, before
        the restore.

        Inbound-filter START/END compare against the same-beat wrap model
        instead of ``x``: the peer is at reset here (each touch restores before
        the next), so ``inbound_addr_expected`` is the readback contract. A
        raw ``x`` compare would fail on the RTL widen of bits [2:0].
        """
        tag = f"touch_{info.block}_{info.label}"
        mask = write_mask(info)
        shadowed = "SHADOWED" in info.name
        x &= 0xFFFF_FFFF
        resp, before = await self._rd(info.addr, name=tag)
        assert resp == 0, (
            f"CHK-BLOCK-TOUCH FAIL: {info.block}.{info.label} @0x{info.addr:08x} "
            f"resp={resp} before write"
        )
        nofield, readonly = nofield_bits(info), readonly_bits(info)
        flip = nofield | readonly
        x = (x & ~flip) | (~before & flip)
        wr = await self._wr(info.addr, x, name=f"{tag}_wr")
        assert wr == 0, f"CHK-BLOCK-TOUCH FAIL: {info.block}.{info.label} write resp={wr}"
        if shadowed:
            wr = await self._wr(info.addr, x, name=f"{tag}_wr2")
            assert wr == 0, (
                f"CHK-BLOCK-TOUCH FAIL: {info.block}.{info.label} shadow commit resp={wr}"
            )
        rd, after = await self._rd(info.addr, name=f"{tag}_rd")
        assert rd == 0, f"CHK-BLOCK-TOUCH FAIL: {info.block}.{info.label} read resp={rd}"
        want = inbound_addr_expected(info.name, x) if _is_inbound_addr(info) else x
        assert (after & mask) == (want & mask), (
            f"CHK-BLOCK-TOUCH FAIL: {info.block}.{info.label} "
            f"(read 0x{after:08x} & mask 0x{mask:08x})=0x{after & mask:08x} "
            f"!= (expected 0x{want:08x} & mask)=0x{want & mask:08x} "
            f"(wrote 0x{x:08x})"
        )
        graded = graded_bits(info)
        leaked = (before ^ after) & ~mask & graded
        assert leaked == 0, (
            f"CHK-BLOCK-TOUCH FAIL: {info.block}.{info.label} bits outside mask moved 0x{leaked:08x}"
        )
        wr = await self._wr(info.addr, info.reset, name=f"{tag}_restore")
        assert wr == 0, f"CHK-BLOCK-TOUCH FAIL: {info.block}.{info.label} restore resp={wr}"
        if shadowed:
            wr = await self._wr(info.addr, info.reset, name=f"{tag}_restore2")
            assert wr == 0, (
                f"CHK-BLOCK-TOUCH FAIL: {info.block}.{info.label} shadow restore resp={wr}"
            )
        rd, got = await self._rd(info.addr, name=f"{tag}_restore")
        assert rd == 0, f"CHK-BLOCK-TOUCH FAIL: {info.block}.{info.label} restore read resp={rd}"
        want = restore_value(info, before)
        assert got & graded == want & graded, (
            f"CHK-BLOCK-TOUCH FAIL: {info.block}.{info.label} restore read "
            f"0x{got:08x} != 0x{want:08x} (reset 0x{info.reset:08x}) under mask 0x{graded:08x}"
        )
        self.touch_ok += 1
        self.touch_nofield += nofield != 0
        self.touch_readonly += readonly != 0
        return x, after


def _selftest() -> None:
    start = RegInfo(
        block="INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_",
        name="START_ADDR",
        addr=0,
        reset=0,
        mask=0xFFFF_FFFF,
        mask_all=0xFFFF_FFFF,
    )
    end = RegInfo(
        block="INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_",
        name="END_ADDR",
        addr=0,
        reset=7,
        mask=0xFFFF_FFFF,
        mask_all=0xFFFF_FFFF,
    )
    scratch = RegInfo(
        block="SEP_SCRATCH_WRAP_SCRATCH_COLD",
        name="SCRATCH_0_",
        addr=0,
        reset=0,
        mask=0xFFFF_FFFF,
        mask_all=0xFFFF_FFFF,
    )
    assert write_mask(start) == 0xFFFF_FFFF
    assert write_mask(end) == 0xFFFF_FFFF
    assert write_mask(scratch) == 0xFFFF_FFFF
    assert inbound_addr_expected("START_ADDR", 0xFFFF_FFFF) == 0xFFFF_FFFF
    assert inbound_addr_expected("START_ADDR", 0x5) == 0x0
    assert inbound_addr_expected("END_ADDR", 0xFFFF_FFF8) == 0xFFFF_FFF8
    assert inbound_addr_expected("END_ADDR", 0x0) == 0x7
    # touch_reason admits the outbound-filter bank; the side-effect half is
    # what keeps a write off it. Both halves must be consulted.
    outbound = RegInfo(
        block="OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_",
        name="START_ADDR",
        addr=0,
        reset=0,
        mask=0xFFFF_FFFF,
        mask_all=0xFFFF_FFFF,
    )
    filter_cfg = RegInfo(
        block="INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_",
        name="FILTER_CONFIG",
        addr=0,
        reset=0,
        mask=0xFFFF_FFFF,
        mask_all=0xFFFF_FFFF,
    )
    assert touch_reason(outbound) is None
    assert side_effect_reason(outbound) == "side-effect: outbound filter drop"
    assert side_effect_reason(filter_cfg) == "read-only field in word"
    assert side_effect_reason(scratch) is None
    assert side_effect_reason(start) is None
    assert write_reason(scratch) is None
    assert write_reason(outbound) == "side-effect: outbound filter drop"

    # The RDL arms. Every RegInfo above is hand-built with no model instance,
    # so without these the arms are never taken here and a change to them shows
    # up only in a simulation. Each probe carries the instance a walked row
    # carries, with one 32-bit field of the given software access and reset.
    def probe(block: str, name: str, sw: str, por: int | None, **row) -> RegInfo:
        spec = FieldSpec("F", 0, 31, sw, "r", "", "", False, False, por)
        inst = RegInst(block, name, f"{block}_{name}", name, 0, 0, 32, None, (spec,))
        access = {"r": "read-only", "w": "write-only", "rw": "read-write"}[sw]
        return RegInfo(
            block=block,
            name=name,
            addr=0,
            access=RegAccess(frozenset({access}), por is not None),
            inst=inst,
            **row,
        )

    def shaped(sw: str, por: int | None) -> RegInfo:
        return probe(
            "ABR", "SHAPE_PROBE", sw, por, reset=0xF, mask=0xFFFF_FFFF, mask_all=0xFFFF_FFFF
        )

    write_only = shaped("w", 0xF)
    hw_driven = shaped("r", None)
    read_only = shaped("r", 0xF)
    assert reset_reason(write_only) == "sw=w; a read does not return storage"
    assert reset_reason(hw_driven) == "sw=r with no declared reset; hardware drives the value"
    # Read-only WITH a reset stays a reset row, and only the touch refuses it.
    assert reset_reason(read_only) is None

    # Unreset fields. A word made only of fields with no RDL reset is skipped;
    # a word with some is a reset row compared under a mask that drops those
    # bits and the bits no field holds.
    def unreset_probe(unreset: int, mask_all: int) -> RegInfo:
        row = {"reset": 0x4100, "mask": mask_all, "mask_all": mask_all, "unreset": unreset}
        if unreset == mask_all:
            return probe("HMAC", "UNRESET_PROBE", "rw", None, **row)
        fields = (
            FieldSpec("LO", 0, 1, "rw", "r", "", "", False, False, None),
            FieldSpec("HI", 8, 23, "rw", "r", "", "", False, False, 0x41),
        )
        inst = RegInst("HMAC", "UNRESET_PROBE", "HMAC_UNRESET_PROBE", "P", 0, 0, 32, None, fields)
        return RegInfo(block="HMAC", name="UNRESET_PROBE", addr=0, inst=inst, **row)

    all_unreset = unreset_probe(0xFFFF_FFFF, 0xFFFF_FFFF)
    part_unreset = unreset_probe(0x3, 0xFF_FF03)
    assert reset_reason(all_unreset) == "no field with an RDL reset; the default is a placeholder"
    assert reset_reason(part_unreset) is None
    # A 64-bit register whose low word, the one a row compares, has no reset
    # field while its high word does: the shared arm keeps the register, and the
    # word arm still skips the row.
    wide = RegInst(
        "HMAC",
        "WIDE_PROBE",
        "HMAC_WIDE_PROBE",
        "P",
        0,
        0,
        64,
        None,
        (
            FieldSpec("LO", 0, 31, "rw", "r", "", "", False, False, None),
            FieldSpec("HI", 32, 63, "rw", "r", "", "", False, False, 0x41),
        ),
    )
    assert rdl_reset_reason(wide) is None
    wide_row = RegInfo(
        block="HMAC",
        name="WIDE_PROBE",
        addr=0,
        reset=0,
        mask=0xFFFF_FFFF,
        mask_all=0xFFFF_FFFF,
        unreset=0xFFFF_FFFF,
        inst=wide,
    )
    assert reset_reason(wide_row) == _NO_RESET_WORD
    # An upper-word row is judged on its own word: the RDL write arms see the
    # word's mask placed at that word, so a write-one-to-set bit in the upper
    # word refuses that row and leaves the plain low word in the bash.
    locked = RegInst(
        "INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_",
        "LOCK_PROBE",
        "LOCK_PROBE",
        "P",
        0,
        0,
        64,
        None,
        (
            FieldSpec("LO", 0, 31, "rw", "r", "", "", False, False, 0),
            FieldSpec("LOCKED", 63, 63, "rw", "r", "woset", "", False, False, 0),
        ),
    )

    def word_row(inst: RegInst, word: int, mask: int, **row) -> RegInfo:
        return RegInfo(
            block=inst.block,
            name=inst.name,
            addr=4 * word,
            reset=0,
            mask=mask,
            mask_all=mask,
            inst=inst,
            word=word,
            **row,
        )

    assert contract_write_reason(word_row(locked, 0, 0xFFFF_FFFF)) is None
    assert contract_write_reason(word_row(locked, 1, 0x8000_0000)) == (
        "woset field inside the mask; a write does not land as written"
    )
    # The same-beat wrap rewrites only the low word of START/END.
    assert _is_inbound_addr(start)
    start_upper = RegInfo(
        block=start.block,
        name="START_ADDR",
        addr=4,
        reset=0,
        mask=0xFF_FFFF,
        mask_all=0xFF_FFFF,
        word=1,
    )
    assert not _is_inbound_addr(start_upper)
    empty_upper = RegInfo(
        block="SEP_SCRATCH_WRAP_SCRATCH_COLD",
        name="SCRATCH_0_",
        addr=4,
        reset=0,
        mask=0,
        mask_all=0,
        word=1,
    )
    assert reset_reason(empty_upper) == _NO_FIELD_WORD
    assert write_reason(empty_upper) == _NO_FIELD_WORD
    assert start_upper.label == "START_ADDR[w1]"
    # A hand row the RDL arm already covers is reported; one it does not is kept.
    assert redundant_reset_rows(
        (probe("WDT_TIMER", "WDOG_COUNT", "w", 0, reset=0, mask=0, mask_all=0),)
    ) == ["WDT_TIMER.WDOG_COUNT"]
    assert (
        redundant_reset_rows(
            (probe("WDT_TIMER", "WDOG_COUNT", "rw", 0, reset=0, mask=1, mask_all=1),)
        )
        == []
    )
    # A row that decides no register is reported; the same row with a register
    # to decide is not.
    assert "WDT_TIMER.WDOG_COUNT" in dead_reset_rows(())
    wdog = probe("WDT_TIMER", "WDOG_COUNT", "rw", 0, reset=0, mask=1, mask_all=1)
    assert "WDT_TIMER.WDOG_COUNT" not in dead_reset_rows((wdog,))
    assert "CTRL" in dead_touch_rows(())
    aes_ctrl = probe("AES", "CTRL", "rw", 0, reset=0, mask=1, mask_all=1)
    assert "CTRL" not in dead_touch_rows((aes_ctrl,))
    # A row the RDL write arms already refuse decides nothing, so it is dead.
    ro_ctrl = probe("AES", "CTRL", "r", 0, reset=0, mask=1, mask_all=1)
    assert "CTRL" in dead_touch_rows((ro_ctrl,))

    # The same two cases for a side-effect row.
    assert "SEP_CPU_CTRL.SEP_SW_DEBUG" in dead_side_effect_rows(())
    sw_debug = probe("SEP_CPU_CTRL", "SEP_SW_DEBUG", "rw", 0, reset=0, mask=1, mask_all=1)
    assert "SEP_CPU_CTRL.SEP_SW_DEBUG" not in dead_side_effect_rows((sw_debug,))
    ro_debug = probe("SEP_CPU_CTRL", "SEP_SW_DEBUG", "r", 0, reset=0, mask=1, mask_all=1)
    assert "SEP_CPU_CTRL.SEP_SW_DEBUG" in dead_side_effect_rows((ro_debug,))
    # A row for a register that only a reset arm refuses is dead too, and a
    # block-wide row is live as long as one register has no row of its own.
    SIDE_EFFECT_EXCLUDE[("SEP_CPU_CTRL", "REFERENCE_COUNTER")] = "probe"
    SIDE_EFFECT_EXCLUDE[("SEP_CPU_CTRL", None)] = "probe"
    try:
        counter = probe("SEP_CPU_CTRL", "REFERENCE_COUNTER", "rw", 0, reset=0, mask=1, mask_all=1)
        other = probe("SEP_CPU_CTRL", "PKA_CTRL", "rw", 0, reset=0, mask=1, mask_all=1)
        assert contract_write_reason(counter) is None
        assert "SEP_CPU_CTRL.REFERENCE_COUNTER" in dead_side_effect_rows((counter,))
        assert "SEP_CPU_CTRL.*" in dead_side_effect_rows((sw_debug,))
        assert "SEP_CPU_CTRL.*" not in dead_side_effect_rows((sw_debug, other))
    finally:
        del SIDE_EFFECT_EXCLUDE[("SEP_CPU_CTRL", "REFERENCE_COUNTER")]
        del SIDE_EFFECT_EXCLUDE[("SEP_CPU_CTRL", None)]

    # The RDL write arms that refuse the locks and the clear-on-write status
    # registers: a write-one-to-set bit and a write-zero-to-clear field under
    # the mask.
    def modified(name: str, onwrite: str, msb: int) -> RegInfo:
        spec = FieldSpec("F", 0, msb, "rw", "r", onwrite, "", False, False, 0)
        inst = RegInst(
            "ENTROPY_SOURCE", name, f"ENTROPY_SOURCE_{name}", name, 0, 0, 32, None, (spec,)
        )
        mask = (1 << (msb + 1)) - 1
        return RegInfo(
            block="ENTROPY_SOURCE", name=name, addr=0, reset=0, mask=mask, mask_all=mask, inst=inst
        )

    lock = modified("FIPS_LOCK", "woset", 0)
    regwen = modified("REGWEN", "wzc", 3)
    assert contract_write_reason(lock) == (
        "woset field inside the mask; a write does not land as written"
    )
    assert contract_write_reason(regwen) == (
        "wzc field inside the mask; a write does not land as written"
    )
    assert touch_reason(lock) == contract_write_reason(lock)
    assert write_reason(regwen) == contract_write_reason(regwen)
    # The must-refuse list reports a named register a gate admits, and a
    # pattern with no register.
    plain_lock = probe("ENTROPY_SOURCE", "FIPS_LOCK", "rw", 0, reset=0, mask=1, mask_all=1)
    broken = must_refuse_violations((plain_lock,))
    assert "ENTROPY_SOURCE.FIPS_LOCK admitted to the storage touch" in broken
    assert "*REGWEN* matches no register" in broken
    # Inside a write-bash block a plain-rw lock shape is reported by both arms.
    bash_lock = probe("SEP_CPU_CTRL", "FOO_REGWEN", "rw", 0, reset=0, mask=1, mask_all=1)
    broken = must_refuse_violations((bash_lock,))
    assert "SEP_CPU_CTRL.FOO_REGWEN admitted to the write bash" in broken
    assert "SEP_CPU_CTRL.FOO_REGWEN admitted to the storage touch" in broken
    assert must_refuse_violations((lock,)) == [
        row for row in must_refuse_violations(()) if not row.startswith("FIPS_LOCK ")
    ]
    assert reset_compare_mask(part_unreset) == 0x00FF_FF00
    assert reset_compare_mask(scratch) == 0xFFFF_FFFF
    # An upper word grades only the bits a field holds: alias-remap
    # REGION_ATTRS word 1 has cacheable [59:56] and valid [63], so bits 28-30
    # (60-62) are left out.
    attrs = RegInst(
        "SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0_",
        "REGION_REGION_ATTRS",
        "ATTRS_PROBE",
        "P",
        0,
        0,
        64,
        None,
        (
            FieldSpec("offset", 12, 55, "rw", "r", "", "", False, False, 0),
            FieldSpec("cacheable", 56, 59, "rw", "r", "", "", False, False, 0),
            FieldSpec("valid", 63, 63, "rw", "r", "", "", False, False, 0),
        ),
    )
    assert reset_compare_mask(word_row(attrs, 1, 0x8FFF_FFFF)) == 0x8FFF_FFFF
    # Word 0 bits 0-11 hold no field: out of the reset compare, still graded
    # for a write.
    assert reset_compare_mask(word_row(attrs, 0, 0xFFFF_F000)) == 0xFFFF_F000
    assert nofield_bits(word_row(attrs, 0, 0xFFFF_F000)) == 0x0000_0FFF
    assert graded_bits(word_row(attrs, 0, 0xFFFF_F000)) == 0xFFFF_FFFF
    # A write-only field leaves the reset compare.
    trigger = replace(
        attrs,
        fields=(
            FieldSpec("enable", 0, 0, "rw", "r", "", "", False, False, 0),
            FieldSpec("flush", 1, 1, "w", "r", "", "", True, False, 0),
        ),
    )
    assert reset_compare_mask(word_row(trigger, 0, 0x3)) == 0x0000_0001
    assert nofield_bits(word_row(attrs, 1, 0x8FFF_FFFF)) == 0
    assert touch_reason(read_only) == "sw=r; a write does not reach storage"
    assert touch_reason(scratch) is None

    rng = SepSeededRng(1)
    v = touch_write_value(0x11, 0xF, rng)
    assert (v & ~0xF) == (0x11 & ~0xF)
    assert (v & 0xF) != (0x11 & 0xF)


_selftest()
