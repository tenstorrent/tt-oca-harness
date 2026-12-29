# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Register metadata accessor over the generated SystemRDL Python header.

Wraps ``hw/sys/sep/regs/gen/py/sep_reg.py`` so tests take offsets, resets and field
masks from the RDL instead of hardcoded literals. Per register it returns:

* ``offset`` / ``addr`` -- from ``<BLOCK>_<REG>_REG_OFFSET`` / ``_REG_ADDR``
* ``reset``  -- assembled from the field resets of the register's RDL type
* ``mask()``     -- software-usable field bits; RDL ``reserved`` fields excluded
* ``mask_all()`` -- every bit through the top field, reserved included: the storage mask

Every value is read from the field records of the shared ``ocah_regwalk`` model,
so non-contiguous fields are correct and an instance that reuses an RDL type needs
no name table. The two masks differ where a ``sw=rw`` field is named ``reserved``
(``TIMEOUT_COUNT``, ``TIMEOUT_ENABLE``); a write/readback check wants ``mask_all()``.

Usage:
    from sep_reg_meta import SEP_CPU_CTRL as CPU_CTRL
    CPU_CTRL.addr("EXT_TRNG_SRC_SEL")   # 0x10A3_0190
    CPU_CTRL.reset("EXT_TRNG_SRC_SEL")  # 0x7
    CPU_CTRL.mask("EXT_TRNG_SRC_SEL")   # 0x7
"""

from __future__ import annotations

import importlib.util
import re
import sys
from dataclasses import dataclass
from dataclasses import field as dc_field
from functools import lru_cache
from pathlib import Path

# The generated header is not a package and is not on `python_paths`, so resolve it
# repo-relatively. This keeps the module self-contained: it works both inside a sim
# (where `cocotb/env` is on the path) and standalone, e.g. for the self-test below
# via `python3 cocotb/env/sep_reg_meta.py`.
_GEN_PY = Path(__file__).resolve().parents[3] / "regs" / "gen" / "py"
if _GEN_PY.is_dir() and str(_GEN_PY) not in sys.path:
    sys.path.insert(0, str(_GEN_PY))

# The shared register model lives with the common VIPs. A sim has that directory on
# `python_paths`; the standalone self-test does not.
_VIP = Path(__file__).resolve().parents[5] / "common" / "dv" / "vip"
if _VIP.is_dir() and str(_VIP) not in sys.path:
    sys.path.insert(0, str(_VIP))

import sep_reg  # noqa: E402  (path bootstrap must precede the import)
from ocah_regwalk import load_model  # noqa: E402

# The field contract of every register (software access, write and read side
# effects, volatility, and whether the RDL declared a reset at all) is read from
# the same generated header through the shared `ocah_regwalk` model, the one
# representation the SMC and SEP register walks have in common. Nothing here
# parses a second export of the RDL.

# RDL reserved-field names as emitted by the generator: `rsvd`, `rsvd_<n>`,
# `reserved`, `reserved_<n>`. Anchored so real fields that merely contain the
# word (`test_reserved`) are NOT excluded. The generated ctypes struct spells a
# field name in lower case and the field record keeps the RDL spelling, so the
# match ignores case.
_RESERVED_FIELD_RE = re.compile(r"^(?:rsvd|reserved)(?:_\d+)?$", re.IGNORECASE)


@lru_cache(maxsize=1)
def _model():
    """The shared register model of the generated SEP header (built once)."""
    return load_model(sep_reg)


def _storage_mask(fields) -> int:
    """Every bit from bit 0 through the top field of a register.

    That is the declared fields plus the gaps between and below them. A gap bit
    is reserved: no field holds it, software cannot use it, and no source states
    its read value. It stays in the storage mask so a caller that subtracts the
    software-usable mask from it (``RegInfo.reserved``) grades the gap bits as
    well as the fields the RDL names ``reserved``.
    """
    return (1 << (max(one.msb for one in fields) + 1)) - 1


def _usable_mask(fields) -> int:
    """Union of the field bits that are not named ``reserved``."""
    bits = 0
    for one in fields:
        if not _RESERVED_FIELD_RE.match(one.name):
            bits |= one.mask
    return bits


def _unreset_mask(fields) -> int:
    """Bits held by fields with no RDL reset."""
    bits = 0
    for one in fields:
        if one.reset is None:
            bits |= one.mask
    return bits


def _reset_value(fields) -> int:
    """Field resets assembled into a register value; 0 for a field with none."""
    value = 0
    for one in fields:
        value |= ((one.reset or 0) << one.lsb) & one.mask
    return value


class RegBlock:
    """Metadata view of one generated register block (e.g. ``SEP_CPU_CTRL``).

    Every value comes from the instance record of the shared register model:
    the instance carries its own address and its RDL type, and the type carries
    the fields, so an instance that reuses a type (``WDT_TIMER.WKUP_CTRL``,
    ``SEP_SCRATCH_COLD.SCRATCH_0_``, every ``TIMEOUT_COUNT_*``) needs no name
    table to find its reset value and masks.
    """

    def __init__(self, block: str) -> None:
        self.block = block

    def _inst(self, name: str):
        """The register instance ``<block>_<name>``; addresses come only from here."""
        symbol = f"{self.block}_{name}"
        try:
            return _model().by_symbol(symbol)
        except KeyError as exc:
            raise KeyError(
                f"{symbol} not found in the generated register header; regenerate "
                "hw/sys/sep/regs/gen/py/sep_reg.py or check the register name"
            ) from exc

    def _fields(self, name: str) -> tuple:
        """The field records behind ``<block>_<name>``.

        ``<block>_<name>`` names an instance, whose RDL type gives the fields, or
        names an RDL type directly: a caller that only wants the shape of a
        register may spell it by type (``SEP_ENTROPY_POOL`` + ``STATUS``), where
        the instance sits under a block of another name. A type that several
        instances of the block share (``SEP_EFUSE_WRAP_EFUSE_MMR`` + ``TOKEN_MATCH``)
        is named in the header by the RDL name of the block, which is the tail of
        the instance path, so ``_shared_type`` finds it among the types the
        instances of the block carry. The register name is always matched whole.
        """
        symbol = f"{self.block}_{name}"
        model = _model()
        try:
            fields = model.by_symbol(symbol).fields
        except KeyError:
            type_name = symbol if symbol in model.types else self._shared_type(name)
            if type_name is None:
                raise KeyError(
                    f"{symbol} is neither a register nor a register type in the generated "
                    "register header; regenerate hw/sys/sep/regs/gen/py/sep_reg.py or check "
                    "the register name"
                ) from None
            fields = model.types[type_name][1]
        if not fields:
            raise KeyError(f"{symbol} declares no field in the generated register header")
        return fields

    def _shared_type(self, name: str) -> str | None:
        """The one RDL type ``<tail of the block path>_<name>`` an instance of the block has."""
        prefix = f"{self.block}_"
        found = {
            reg.type_name
            for reg in _model().registers
            if reg.symbol.startswith(prefix)
            and reg.type_name.endswith(f"_{name}")
            and self.block.endswith(reg.type_name[: -len(name) - 1])
        }
        return found.pop() if len(found) == 1 else None

    def _field(self, name: str, field_name: str):
        """One field of a register, by the name the generated header gives it.

        The ctypes struct of the header spells field names in lower case and the
        field record keeps the RDL spelling, so the name is matched exactly first
        and then without regard to case. A gap between fields is not a field.
        """
        fields = self._fields(name)
        exact = [one for one in fields if one.name == field_name]
        if len(exact) == 1:
            return exact[0]
        folded = [one for one in fields if one.name.casefold() == field_name.casefold()]
        if len(folded) == 1:
            return folded[0]
        raise KeyError(
            f"{self.block}.{name}.{field_name} not found; known fields: "
            f"{sorted(one.name for one in fields)}"
        )

    def offset(self, name: str) -> int:
        return self._inst(name).offset

    def addr(self, name: str) -> int:
        return self._inst(name).addr

    def reset_raw(self, name: str) -> int:
        """The field resets assembled into a register value, which holds 0 for
        every bit of a field with no RDL reset. Pair it with ``unreset_mask``; it
        is not a reset value for those bits."""
        return _reset_value(self._fields(name))

    def unreset_mask(self, name: str) -> int:
        """Bits of the register held by fields with no RDL reset (all its words)."""
        return _unreset_mask(self._fields(name))

    def reset(self, name: str) -> int:
        """The reset value. Raises when a field of the register has no RDL reset:
        the 0 there is a placeholder (``reset_raw``, ``field_reset``)."""
        unreset = self.unreset_mask(name)
        if unreset:
            raise ValueError(
                f"{self.block}.{name} has bits with no RDL reset (mask 0x{unreset:x}); "
                "use field_reset() for a reset field or reset_raw() with unreset_mask()"
            )
        return self.reset_raw(name)

    def field_reset(self, name: str, field_name: str) -> int:
        """Reset value of one field. Raises when the field has no RDL reset."""
        one = self._field(name, field_name)
        if one.reset is None:
            raise ValueError(f"{self.block}.{name}.{field_name} has no RDL reset")
        return one.reset

    def mask(self, name: str) -> int:
        """Union of the register's IMPLEMENTED field bits.

        RDL reserved fields are excluded: OR-ing them in claims bits software
        cannot use. SEP_NMI_VEC is the worked example: its bit 0 is `rsvd`, so the
        implemented mask is 0xFFFF_FFFE, not 0xFFFF_FFFF. A register that is
        reserved end to end (TIMEOUT_COUNT -- a lone 1-bit `reserved`) then
        correctly masks to 0, which callers must treat as "nothing to prove"
        rather than as a passing check.

        Matched by exact name, not substring: `test_reserved` is a real, software-visible field.
        """
        return _usable_mask(self._fields(name))

    def field_mask(self, name: str, field_name: str) -> int:
        """Bit mask for one named field."""
        return self._field(name, field_name).mask

    def field_lsb(self, name: str, field_name: str) -> int:
        """Least-significant bit of one named field."""
        return self._field(name, field_name).lsb

    def field_width(self, name: str, field_name: str) -> int:
        """Width in bits of one named field."""
        return self._field(name, field_name).width

    def mask_all(self, name: str) -> int:
        """Every bit through the top field, reserved included: the storage mask.

        Use it to ask "did the write reach storage"; mask() answers "what may software
        use". They differ where a `sw=rw` field is named `reserved` (TIMEOUT_COUNT)
        and where a gap separates two fields (``_storage_mask``).
        """
        return _storage_mask(self._fields(name))

    def mask32_all(self, name: str) -> int:
        """Storage mask truncated to the low 32 bits (the DV access width)."""
        return self.mask_all(name) & 0xFFFF_FFFF

    def reset32(self, name: str) -> int:
        """Reset value truncated to the low 32 bits (the DV access width).

        Raises when a field bit of the low word has no RDL reset."""
        unreset = self.unreset_mask(name) & 0xFFFF_FFFF
        if unreset:
            raise ValueError(
                f"{self.block}.{name} low word has bits with no RDL reset (mask 0x{unreset:x})"
            )
        return self.reset_raw(name) & 0xFFFF_FFFF

    def mask32(self, name: str) -> int:
        """Implemented-field mask truncated to the low 32 bits."""
        return self.mask(name) & 0xFFFF_FFFF


class CHeaderRegBlock:
    """Bit positions and reset values from a generated C register header.

    Entropy-source sequences use the C export's
    ``<BLOCK>__<REG>__<FIELD>_{bm,bp,bw,reset}`` defines. Parse those so field
    values stay source-derived instead of being re-encoded as magic numbers.
    Generic register access classification uses ``*_REG_FIELD_ACCESS`` from the
    generated Python header instead.

    The important primitive is :meth:`value`: build a register value from named
    fields, defaulting every unnamed field to ITS RESET. That is what keeps a
    control write from silently clearing a field the writer forgot about — e.g.
    ``entropy_source.CTRL.MODULE_ENABLE`` resets to 1, so a hand-built
    "just set the whitening bit" literal disables the whole entropy source.
    """

    _SUFFIXES = ("bm", "bp", "bw", "reset")

    def __init__(self, block: str, header: Path) -> None:
        self.block = block
        self.header = header
        self._fields: dict[str, dict[str, dict[str, int]]] = {}
        self._parse()

    def _parse(self) -> None:
        prefix = f"{self.block}__"
        for line in self.header.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) < 3 or parts[0] != "#define" or not parts[1].startswith(prefix):
                continue
            name, raw = parts[1], parts[2]
            body = name[len(prefix) :]
            for suffix in self._SUFFIXES:
                if not body.endswith("_" + suffix):
                    continue
                key = body[: -(len(suffix) + 1)]
                reg, _, field = key.partition("__")
                if not field:
                    break
                try:
                    value = int(raw, 0)
                except ValueError:
                    break
                self._fields.setdefault(reg, {}).setdefault(field, {})[suffix] = value
                break

    def fields(self, reg: str) -> dict[str, dict[str, int]]:
        try:
            return self._fields[reg]
        except KeyError as exc:
            raise KeyError(
                f"{self.block}__{reg}__* not found in {self.header}; regenerate the "
                f"register headers or check the register name"
            ) from exc

    def mask(self, reg: str) -> int:
        """Union of the register's implemented field bits."""
        return sum(meta.get("bm", 0) for meta in self.fields(reg).values())

    def reset(self, reg: str) -> int:
        """Register reset value assembled from its per-field resets.

        Raises when a field has no ``_reset`` define: it has no RDL reset, so
        there is no reset value to state for it."""
        known = self.fields(reg)
        unreset = sorted(name for name, meta in known.items() if "reset" not in meta)
        if unreset:
            raise ValueError(f"{self.block}.{reg} field(s) {unreset} have no RDL reset")
        total = 0
        for meta in known.values():
            total |= (meta["reset"] << meta.get("bp", 0)) & meta.get("bm", 0)
        return total

    def value(self, reg: str, **overrides: int) -> int:
        """Build a register value: named fields as given, the rest at their reset.

        A field with no RDL reset has no default here, so the caller names it."""
        known = self.fields(reg)
        unknown = set(overrides) - set(known)
        if unknown:
            raise KeyError(
                f"unknown field(s) {sorted(unknown)} for {self.block}.{reg}; known: {sorted(known)}"
            )
        unnamed = sorted(n for n, m in known.items() if "reset" not in m and n not in overrides)
        if unnamed:
            raise ValueError(
                f"{self.block}.{reg} field(s) {unnamed} have no RDL reset; name a value for each"
            )
        total = 0
        for name, meta in known.items():
            raw = overrides.get(name, meta.get("reset"))
            total |= (raw << meta.get("bp", 0)) & meta.get("bm", 0)
        return total


def sym(name: str) -> int:
    """Absolute address of a symbol in the generated top-level SEP register map.

    For call sites that want a block base or a single register address by its
    generated name, e.g. ``sym("AES_REG_MAP_BASE_ADDR")``. Raises rather than
    returning a wrong value if the register flow changes the name of or drops the
    symbol, so a map change surfaces as an import-time error instead of a silently
    stale constant.

    NOT every hex literal in the DV is an address -- SHA round constants, KAT key
    vectors and CSR bitmasks must stay literal. Only use this where the value is
    genuinely an address in the SEP memory map.
    """
    try:
        return int(getattr(sep_reg, name))
    except AttributeError as exc:
        raise KeyError(
            f"{name} not found in the generated register header "
            f"({_GEN_PY}/sep_reg.py); regenerate it or check the symbol name"
        ) from exc


def ip_c_header(ip: str) -> Path:
    """Path to hw/ip/<ip>/regs/gen/c/<ip>.h (the generated C register header)."""
    return _HW_ROOT / "ip" / ip / "regs" / "gen" / "c" / f"{ip}.h"


def ot_c_header(ip: str) -> Path:
    """Path to the OpenTitan overlay C header for ``ip`` (CSRNG, EDN, AES, …)."""
    return (
        _REPO_ROOT
        / "vendor"
        / "lowRISC"
        / "opentitan"
        / "overlay"
        / "regs"
        / ip
        / "regs"
        / "gen"
        / "c"
        / f"{ip}.h"
    )


_HW_ROOT = Path(__file__).resolve().parents[5]
_REPO_ROOT = Path(__file__).resolve().parents[6]


# RDL software access, in the words the access-shaped exclusions were written in.
_SW_ACCESS = {
    "r": "read-only",
    "w": "write-only",
    "rw": "read-write",
    "rw1": "read-writeOnce",
    "w1": "writeOnce",
}

# RDL `onwrite`, in the same vocabulary.
_WRITE_MODIFIER = {
    "woclr": "oneToClear",
    "woset": "oneToSet",
    "wot": "oneToToggle",
    "wzc": "zeroToClear",
    "wzs": "zeroToSet",
    "wzt": "zeroToToggle",
    "wclr": "clear",
    "wset": "set",
    "wuser": "modify",
}


@dataclass(frozen=True)
class RegAccess:
    """What the RDL says software may do with a register, and its reset."""

    # Every distinct field access in the register: `read-only`, `write-only`,
    # `read-write`. A register mixing them is neither pure shape and is left to
    # the caller.
    access: frozenset[str]
    # Whether any field declares a reset value. A register with none has no
    # declared POR value: the generated `_REG_DEFAULT` is the RDL field default
    # (0 when the field omits one), and hardware drives the pins.
    declared_reset: bool

    @property
    def write_only(self) -> bool:
        return self.access == frozenset({"write-only"})

    @property
    def hw_driven(self) -> bool:
        """Read-only to software with no declared reset, so hardware owns it."""
        return self.access == frozenset({"read-only"}) and not self.declared_reset


@dataclass(frozen=True)
class FieldMeta:
    """One RDL field of a register, as the generated header declares it."""

    name: str
    lsb: int
    width: int
    # Software access: `read-write`, `read-only` or `write-only`.
    access: str
    # RDL reset value, or None when the field declares none.
    reset: int | None
    # RDL `onwrite = woset`: a written 1 sets the bit and a written 0 leaves it.
    one_to_set: bool
    # The write side effect (`oneToSet`, `oneToClear`, ...), or None when the
    # field has none and takes the written value.
    write_modifier: str | None = None
    # RDL `volatile`: hardware may change the value while the design runs.
    volatile: bool = False
    # Whether a read has a side effect (RDL `onread`).
    read_action: bool = False

    @property
    def mask(self) -> int:
        return ((1 << self.width) - 1) << self.lsb


@lru_cache(maxsize=1)
def _reg_fields() -> dict[int, tuple[int, tuple[FieldMeta, ...]]]:
    """Absolute address -> ``(width_bits, fields)``, from the shared register model.

    Keyed by address: an element of a register array is one instance at its own
    address, and the address is what every caller already holds.
    """
    out: dict[int, tuple[int, tuple[FieldMeta, ...]]] = {}
    for reg in _model().registers:
        if reg.addr in out:
            raise RuntimeError(
                f"two registers at 0x{reg.addr:08x} ({reg.symbol}); an address-keyed "
                "lookup would return the fields of only one of them"
            )
        metas = []
        for one in reg.fields:
            if one.sw not in _SW_ACCESS:
                raise RuntimeError(f"{reg.symbol}.{one.name}: unknown sw access {one.sw!r}")
            if one.onwrite and one.onwrite not in _WRITE_MODIFIER:
                raise RuntimeError(f"{reg.symbol}.{one.name}: unknown onwrite {one.onwrite!r}")
            modifier = _WRITE_MODIFIER[one.onwrite] if one.onwrite else None
            metas.append(
                FieldMeta(
                    name=one.name,
                    lsb=one.lsb,
                    width=one.width,
                    access=_SW_ACCESS[one.sw],
                    reset=one.reset,
                    one_to_set=modifier == "oneToSet",
                    write_modifier=modifier,
                    volatile=one.volatile,
                    read_action=bool(one.onread),
                )
            )
        out[reg.addr] = (reg.width, tuple(metas))
    if not out:
        raise RuntimeError(
            f"{sep_reg.__name__} yielded no registers; the header schema changed and "
            "every access-shaped exclusion would silently exclude nothing"
        )
    return out


def iter_register_fields():
    """Yield ``(address, width_bits, fields)`` for every register, by address.

    An array yields one tuple per element, at its absolute address.
    """
    for addr, (width, fields) in sorted(_reg_fields().items()):
        yield addr, width, fields


def _reg_access() -> dict[int, RegAccess]:
    """Absolute address -> access shape."""
    return {
        addr: RegAccess(
            frozenset(one.access for one in fields),
            any(one.reset is not None for one in fields),
        )
        for addr, _width, fields in iter_register_fields()
    }


@lru_cache(maxsize=1)
def _unreset_words() -> dict[int, int]:
    """32-bit word address -> bits of that word held by fields with no RDL reset.

    The generated ``_REG_DEFAULT`` reads 0 for a field with no reset
    (``tools/regs/common/regcollect.py``), so it cannot answer this; the field
    record carries ``None`` for exactly those fields.
    """
    out: dict[int, int] = {}
    for addr, width, fields in iter_register_fields():
        bits = 0
        for one in fields:
            if one.reset is None:
                bits |= one.mask
        for word in range(max(width // 32, 1)):
            out[addr + 4 * word] = (bits >> (32 * word)) & 0xFFFF_FFFF
    return out


def word_unreset_mask(addr: int) -> int:
    """Bits of the 32-bit word at ``addr`` held by fields with no RDL reset value.

    Those bits have no defined value before their first write, and the generated
    ``_REG_DEFAULT`` holds a 0 placeholder for them, so a reset compare must leave
    them out. Raises ``KeyError`` for an address the header gives no register.
    """
    words = _unreset_words()
    if addr not in words:
        raise KeyError(f"0x{addr:08x} is not a register word in {sep_reg.__name__}")
    return words[addr]


def word_has_unreset_field(addr: int) -> bool:
    """Whether a field in the 32-bit word at ``addr`` has no RDL reset value.

    Such a word has no defined value before its first write, so a read before
    that write grades nothing and reads X on a 4-state simulator. Raises
    ``KeyError`` for an address the header gives no register.
    """
    return word_unreset_mask(addr) != 0


@lru_cache(maxsize=1)
def _reset_words() -> dict[int, int]:
    """32-bit word address -> reset value assembled from the field resets.

    Covers registers wider than 32 bits word by word, which the generated
    ``_REG_DEFAULT`` symbols do not (a 256-bit field has none). A field with no
    reset contributes 0; ``word_reset`` refuses such a word.
    """
    out: dict[int, int] = {}
    for addr, width, fields in iter_register_fields():
        value = 0
        for one in fields:
            if one.reset is not None:
                value |= (one.reset << one.lsb) & one.mask
        for word in range(max(width // 32, 1)):
            out[addr + 4 * word] = (value >> (32 * word)) & 0xFFFF_FFFF
    return out


def register_fields(addr: int) -> tuple[int, tuple[FieldMeta, ...]]:
    """``(width_bits, fields)`` of the register at absolute ``addr``.

    Bits outside every field are reserved. Raises ``KeyError`` for an address
    the header gives no register.
    """
    regs = _reg_fields()
    if addr not in regs:
        raise KeyError(f"0x{addr:08x} is not a register in {sep_reg.__name__}")
    return regs[addr]


def word_reset(addr: int) -> int:
    """RDL reset value of the 32-bit word at ``addr``.

    Raises ``KeyError`` for an address the header gives no register, and
    ``ValueError`` for a word with a field that has no RDL reset.
    """
    if word_has_unreset_field(addr):
        raise ValueError(f"0x{addr:08x} holds a field with no RDL reset value")
    return _reset_words()[addr]


# The shape of ordinary read-write storage, and the default for a hand-built
# RegInfo: the self-tests and the wrap models name registers that are exactly
# that. Frozen and hashable, so it needs no default_factory.
_STORAGE_ACCESS = RegAccess(frozenset({"read-write"}), True)


@dataclass(frozen=True)
class RegInfo:
    """One generated register: address plus the two masks and the reset value."""

    block: str
    name: str
    addr: int
    reset: int
    mask: int
    mask_all: int
    # Access shape from the field contract; see _STORAGE_ACCESS for the default.
    access: RegAccess = _STORAGE_ACCESS
    # Bits held by fields with no RDL reset (word_unreset_mask). ``reset`` is a
    # 0 placeholder on these bits, not a POR value.
    unreset: int = 0
    # The shared-model register instance this row was read from
    # (``ocah_regwalk.RegInst``), so a walk asks the shared ``reset_reason`` /
    # ``write_reason`` about the same record. None on a hand-built row.
    inst: object | None = dc_field(default=None, compare=False, repr=False)
    # Which 32-bit word of the register this row is: ``addr``, ``reset`` and the
    # masks are that word's. Word 0 is the register's own address.
    word: int = 0

    @property
    def label(self) -> str:
        """``name``, with the word index for a word above word 0."""
        return self.name if self.word == 0 else f"{self.name}[w{self.word}]"

    @property
    def reserved(self) -> int:
        """Bits inside storage but outside the software-usable field mask."""
        return (self.mask_all & ~self.mask) & 0xFFFF_FFFF


def block_names() -> list[str]:
    """Every ``<BLOCK>_REG_MAP_BASE_ADDR`` in the generated SEP header.

    Longest name first so a later prefix match cannot steal a nested block
    (``AXIL_MAILBOX`` vs ``AXIL_MAILBOX_OUTBOUND_MAILBOX_0``).
    """
    names = [
        n[: -len("_REG_MAP_BASE_ADDR")] for n in vars(sep_reg) if n.endswith("_REG_MAP_BASE_ADDR")
    ]
    names.sort(key=len, reverse=True)
    return names


def indexed_block_count(prefix: str) -> int:
    """How many ``<prefix>_<n>_`` blocks the generated header declares.

    The filter banks are ``filter_ctrl_wrap`` instances in ``hw/sys/sep/regs/sep.rdl``,
    with ``NUM_ENTRIES`` 32 outbound and 16 inbound. The entry count
    comes from the register export, not from a sequence, so every sweep reaches
    the tail entries.

    Indices must be contiguous from zero. A gap means the header and the RDL
    disagree, and a sweep built on the count would silently skip the hole.
    """
    found = set()
    marker = "_REG_MAP_BASE_ADDR"
    for name in vars(sep_reg):
        if not name.endswith(marker):
            continue
        stem = name[: -len(marker)]
        if not stem.startswith(prefix + "_"):
            continue
        tail = stem[len(prefix) + 1 :]
        if tail.endswith("_"):
            tail = tail[:-1]
        if tail.isdigit():
            found.add(int(tail))
    if not found:
        raise KeyError(
            f"no {prefix}_<n> blocks in the generated register header "
            f"({_GEN_PY}/sep_reg.py); check the prefix or regenerate"
        )
    if found != set(range(len(found))):
        missing = sorted(set(range(max(found) + 1)) - found)
        raise KeyError(
            f"{prefix} block indices are not contiguous from 0: "
            f"{len(found)} found, missing {missing}"
        )
    return len(found)


def block_size(block: str) -> int:
    """Allocated byte size of ``block`` from ``<BLOCK>_REG_MAP_SIZE``."""
    key = f"{block}_REG_MAP_SIZE"
    try:
        return int(getattr(sep_reg, key))
    except AttributeError as exc:
        raise KeyError(
            f"{key} not found in the generated register header "
            f"({_GEN_PY}/sep_reg.py); regenerate it or check the block name"
        ) from exc


_SEP_ADDR_H = _GEN_PY.parent / "c" / "sep_addr.h"


def sep_addr_define(name: str) -> int:
    """Integer value of ``#define <name>`` in the generated ``sep_addr.h``.

    The C address header carries the RDL array geometry (``_NUM``, ``_STRIDE``,
    ``_TOTAL_SIZE``) that the Python export does not.
    """
    for line in _SEP_ADDR_H.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "#define" and parts[1] == name:
            return int(parts[2], 0)
    raise KeyError(f"{name} not found in {_SEP_ADDR_H}; regenerate it or check the symbol name")


def _load_py_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise FileNotFoundError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ip_reg_path(ip: str) -> Path:
    """Generated Python register header for an OpenTitan or OCAH IP."""
    if ip == "entropy_source":
        return _HW_ROOT / "ip" / "entropy_source" / "regs" / "gen" / "py" / "entropy_source_reg.py"
    return (
        _REPO_ROOT
        / "vendor"
        / "lowRISC"
        / "opentitan"
        / "overlay"
        / "regs"
        / ip
        / "regs"
        / "gen"
        / "py"
        / f"{ip}_reg.py"
    )


def _ip_reg_module(ip: str):
    """Load and cache one generated leaf-IP register header."""
    cache = getattr(_ip_reg_module, "_cache", None)
    if cache is None:
        cache = _ip_reg_module._cache = {}
    if ip not in cache:
        cache[ip] = _load_py_module(_ip_reg_path(ip), f"{ip}_reg")
    return cache[ip]


def ot_reg_map_size(ip: str) -> int:
    """Allocated byte size of an OpenTitan / IP block not in the SEP header."""
    path = _ip_reg_path(ip)
    module = _ip_reg_module(ip)
    key = f"{ip.upper()}_REG_MAP_SIZE"
    try:
        return int(getattr(module, key))
    except AttributeError as exc:
        raise KeyError(f"{key} not found in {path}") from exc


def ot_reg_offsets(ip: str) -> list[tuple[str, int]]:
    """``(name, offset)`` for every ``_REG_OFFSET`` in an OT / IP header."""
    module = _ip_reg_module(ip)
    out: list[tuple[str, int]] = []
    for name, val in vars(module).items():
        if name.endswith("_REG_OFFSET"):
            out.append((name[: -len("_REG_OFFSET")], int(val)))
    out.sort(key=lambda item: item[1])
    return out


def _reg_field_access(block: str) -> dict[str, tuple]:
    """Per-register field access emitted by the generated Python header."""
    module = _ip_reg_module(block)
    prefix = block.upper() + "_"
    metadata: dict[str, tuple] = {}
    missing: list[str] = []
    for name, _offset in ot_reg_offsets(block):
        symbol = f"{prefix}{name}_REG_FIELD_ACCESS"
        fields = getattr(module, symbol, None)
        if fields is None:
            missing.append(symbol)
        else:
            metadata[name] = tuple(fields)
    if missing:
        raise RuntimeError(
            f"{_ip_reg_path(block)} lacks generated field-access metadata for "
            f"{len(missing)} register(s): {missing[:5]}; regenerate the Python "
            "register headers"
        )
    return metadata


def reg_sw_readonly(block: str) -> frozenset[str]:
    """Registers of ``block`` that software can read but never write.

    A register qualifies when every generated field declares ``sw = "r"``.
    Access semantics come from the same generated Python header as addresses
    and reset values, so an RDL edit updates all metadata in one regen.
    """
    names = {
        name
        for name, fields in _reg_field_access(block).items()
        if fields and all(sw == "r" for _field, sw, _onwrite, _onread, _pulse in fields)
    }
    if not names:
        raise RuntimeError(
            f"no software-read-only registers found in the {block!r} Python header; "
            f"the export schema changed and a caller filtering on this would "
            f"silently filter nothing"
        )
    return frozenset(names)


@dataclass(frozen=True)
class RegisterWalk:
    """``_REG_OFFSET`` symbols versus the sweepable inventory."""

    regs: tuple[RegInfo, ...]
    export: int
    # One row per 32-bit word of every register in ``regs``: word 0 is the
    # register's own row, and a register wider than 32 bits adds one row per
    # upper word at ``addr + 4 * word``.
    words: tuple[RegInfo, ...] = ()
    # Dropped OFFSET symbols, split by cause so a change of cause is visible
    # rather than absorbed into one figure. All three are real code paths.
    no_default: int = 0  # always 0: the walk refuses a register with no field record
    unknown_block: int = 0  # an OFFSET symbol the register model holds no instance for
    duplicate: int = 0  # a (block, register) pair already walked

    @property
    def nometa(self) -> int:
        """Every OFFSET symbol not in the inventory, whatever the cause."""
        return self.no_default + self.unknown_block + self.duplicate

    @property
    def inventory(self) -> int:
        return len(self.regs)


def iter_register_walk() -> RegisterWalk:
    """Walk every register instance of the shared model: address, reset, masks.

    ``export`` is the count of generated ``_REG_OFFSET`` symbols, taken from the
    header itself so the model is checked against it. ``inventory`` is
    ``export - nometa``. A silent drop is a bug, so every dropped symbol is
    counted under the reason it was dropped for:

    * ``unknown_block`` -- an OFFSET symbol the model holds no instance for.
      The two symbol sets are compared by name, so a missing instance cannot
      cancel against an extra one.
    * ``duplicate``     -- the ``(block, register)`` pair was already walked: a
      generator that emits an instance twice lands here.

    The causes are counted apart; ``nometa`` sums them. Two shapes are refused
    with ``RuntimeError`` and never counted: a model instance with no OFFSET
    symbol, and a register with no field record, which has no source-derived
    reset, mask or access to walk (``no_default`` therefore stays 0). An
    instance takes its reset and masks from its own RDL type, which the
    instance record names, so an instance that reuses a type is walked like any
    other.
    """
    model = _model()
    access = _reg_access()
    suffix = "_REG_OFFSET"
    exported = {name[: -len(suffix)] for name in vars(sep_reg) if name.endswith(suffix)}
    modelled = {reg.symbol for reg in model.registers}
    export = len(exported)
    no_offset = sorted(modelled - exported)
    if no_offset:
        raise RuntimeError(
            f"{len(no_offset)} register model instance(s) have no _REG_OFFSET symbol in the "
            f"generated header: {no_offset[:8]}"
        )
    no_instance = sorted(exported - modelled)
    found: list[RegInfo] = []
    words: list[RegInfo] = []
    seen: set[tuple[str, str]] = set()
    no_default = duplicate = 0
    for reg in model.registers:
        if (reg.block, reg.name) in seen:
            duplicate += 1
            continue
        seen.add((reg.block, reg.name))
        if not reg.fields:
            raise RuntimeError(
                f"{reg.symbol} has no field record in the generated register header, so the "
                "walk has no reset, mask or access for it"
            )
        usable = _usable_mask(reg.fields)
        storage = _storage_mask(reg.fields)
        for word in range(reg.words):
            shift = 32 * word
            addr = reg.addr + 4 * word
            words.append(
                RegInfo(
                    reg.block,
                    reg.name,
                    addr,
                    (reg.reset >> shift) & 0xFFFF_FFFF,
                    (usable >> shift) & 0xFFFF_FFFF,
                    (storage >> shift) & 0xFFFF_FFFF,
                    access[reg.addr],
                    word_unreset_mask(addr),
                    reg,
                    word,
                )
            )
        found.append(words[-reg.words])
    unknown_block = len(no_instance)
    found.sort(key=lambda info: (info.addr, info.block, info.name))
    words.sort(key=lambda info: (info.addr, info.block, info.name))
    return RegisterWalk(tuple(found), export, tuple(words), no_default, unknown_block, duplicate)


# Registers hardware owns but never changes after reset. `sw = r` means hardware
# drives the value, so by default its value at an arbitrary read time is not the
# POR value; these are the exceptions, opted back in by name so a reset compare
# on them stays real coverage. Keyed by block.
_CONSTANT_RO: dict[str, frozenset[str]] = {
    # entropy_source.rdl COMPONENT_ID: hardwired identity, reset 0x0100_0001.
    "entropy_source": frozenset({"COMPONENT_ID"}),
}


def reg_hw_updating(block: str) -> frozenset[str]:
    """Registers whose value hardware may change while the design runs.

    ``sw = r`` minus the constants in ``_CONSTANT_RO``. Two different checks need
    this same set and must not drift apart:

    * a reset compare on one measures elapsed time, not the DUT's reset value;
    * a dead-space store compare on one measures the same drift and reports it
      as an aliased write.

    A ``sw = r`` register not named in ``_CONSTANT_RO`` is treated as
    hardware-updating.
    """
    readonly = reg_sw_readonly(block)
    constant = _CONSTANT_RO.get(block, frozenset())
    unknown = constant - readonly
    if unknown:
        raise RuntimeError(
            f"_CONSTANT_RO[{block!r}] names absent from the export: "
            f"{sorted(unknown)}; the export has no read-only register by that name"
        )
    return readonly - constant


def reg_write_destructive(block: str) -> frozenset[str]:
    """Registers a sampled value cannot be written back to.

    Covers both write-one-to-clear and write-one-to-set fields. On a `woclr`
    field every bit that read as 1 is CLEARED by the write-back, so the restore
    destroys the state it claims to put back. On a `woset` field the write-back
    is simply ignored for a sampled 0 and re-asserts for a sampled 1, so the
    register is not restored either -- entropy_source FIPS_LOCK.LOCK is the one
    instance. Anything that snapshots and restores must skip both.

    The generated metadata normalizes RDL shorthand such as ``woclr`` and
    ``woset`` into the ``onwrite`` element at tuple index 2.
    """
    return frozenset(
        name
        for name, fields in _reg_field_access(block).items()
        if any(onwrite in ("woclr", "woset") for _field, _sw, onwrite, _onread, _pulse in fields)
    )


def iter_registers() -> list[RegInfo]:
    """Sweepable generated registers (those with offset, address, and reset)."""
    return list(iter_register_walk().regs)


def iter_addrs() -> list[tuple[str, str, int]]:
    """Every generated ``(block, name, addr)``, whether or not it is sweepable.

    Used when a watch list needs the allocated addresses (dead-space
    no-alias) even if the register has no field to grade.
    """
    found: list[tuple[str, str, int]] = []
    seen: set[tuple[str, str]] = set()
    for reg in _model().registers:
        if (reg.block, reg.name) in seen:
            continue
        seen.add((reg.block, reg.name))
        found.append((reg.block, reg.name, reg.addr))
    found.sort(key=lambda item: (item[2], item[0], item[1]))
    return found


SEP_CPU_CTRL = RegBlock("SEP_CPU_CTRL")
ENTROPY_SOURCE = CHeaderRegBlock("ENTROPY_SOURCE", ip_c_header("entropy_source"))
SEP_RESET_CTRL = RegBlock("SEP_RESET_CTRL")
OTBN = RegBlock("OTBN")
HMAC = RegBlock("HMAC")
KMAC = RegBlock("KMAC")
AES = RegBlock("AES")
WDT_TIMER = RegBlock("WDT_TIMER")
SPI_CONTROLLER = RegBlock("SPI_CONTROLLER")
CSRNG = CHeaderRegBlock("CSRNG", ot_c_header("csrng"))
EDN = CHeaderRegBlock("EDN", ot_c_header("edn"))
EFUSE_INTERFACE_CTRL = RegBlock("SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL")
EFUSE_MMR = RegBlock("SEP_EFUSE_WRAP_EFUSE_MMR")
AXIL_MAILBOX_OUTBOUND_0 = RegBlock("AXIL_MAILBOX_OUTBOUND_MAILBOX_0")
SEP_LIFECYCLE_CTRL = RegBlock("SEP_LIFECYCLE_CTRL")
KM_MAILBOX_SEP = RegBlock("KM_MAILBOX_SEP")
INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0 = RegBlock("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_")
SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0 = RegBlock(
    "SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0_"
)
SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0 = RegBlock(
    "SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_0_"
)


def _selftest() -> int:
    """Assert the accessor against values read directly out of sep_cpu_ctrl.rdl.

    Tripwires: they fail when the generated header stops matching the RDL or the
    generator changes its naming, which would otherwise silently weaken every
    source-derived checker built on this module.
    """
    cpu = SEP_CPU_CTRL
    checks = [
        # (register, offset, reset, mask)
        ("CLOCK_GATE_CTRL", 0x008, 0x0, 0x1),  # pka_cg_enable[0:0], placeholder
        ("PKA_CTRL", 0x020, 0x0, 0x7),  # 3 x 1-bit placeholder fields
        # reserved[0:0] placeholder: real sw=rw storage, but NOT a software-usable
        # field, so the implemented mask is 0. Storage is pinned separately below.
        ("TIMEOUT_ENABLE", 0x068, 0x0, 0x0),
        ("SEP_GLOBAL_BASE_ADDR", 0x0C0, 0x0, 0xFFFF_F000),
        ("SEP_LOCAL_BASE_ADDR", 0x0C8, 0xD000_0000, 0xFFFF_F000),
        ("SEP_REGION_SIZE", 0x0D0, 0x0100_0000, 0xFFFF_FFFF),
        ("SEP_NMI_VEC", 0x180, 0xC000_0100, 0xFFFF_FFFE),  # bit 0 is rsvd
        ("EXT_TRNG_SRC_SEL", 0x190, 0x7, 0x7),  # sel[2:0] = 0x7
        ("EXT_TRNG_SRC_SEL_LOCK", 0x198, 0x0, 0x1),  # distinct type, must NOT alias to _SEL
        ("SEP_VERSION_ID", 0x1000, 0xDEAD_BEEF, 0xFFFF_FFFF),
    ]
    failures = []
    for name, offset, reset, mask in checks:
        got = (cpu.offset(name), cpu.reset32(name), cpu.mask32(name))
        want = (offset, reset, mask)
        if got != want:
            failures.append(
                f"{name}: got {tuple(hex(v) for v in got)} want {tuple(hex(v) for v in want)}"
            )

    # Every TIMEOUT_COUNT_* instance must resolve its own offset but share the
    # shape of its RDL type, which the instance record names. Both masks are pinned, and the pair is what
    # makes this a tripwire for the reserved-field exclusion itself: the lone field
    # is declared `sw=rw; hw=r` but named
    # `reserved` (sep_cpu_ctrl.rdl, reg TIMEOUT_COUNT), so it is real STORAGE
    # (mask_all 0x1) that is NOT software-usable (mask 0x0). If the generator
    # changes the field name, or the exclusion regex stops matching it, these
    # disagree and fail.
    # The instances are taken by their shared type, and their count is pinned so
    # a type rename cannot empty the loop.
    timeout_counts = [
        reg.name for reg in _model().registers if reg.type_name == "SEP_CPU_CTRL_TIMEOUT_COUNT"
    ]
    if len(timeout_counts) != 8:
        failures.append(f"TIMEOUT_COUNT instances {len(timeout_counts)} != 8: {timeout_counts}")
    for name in timeout_counts:
        if cpu.mask32(name) != 0x0:
            failures.append(f"{name}: implemented mask {hex(cpu.mask32(name))} != 0x0")
        if cpu.mask32_all(name) != 0x1:
            failures.append(f"{name}: storage mask {hex(cpu.mask32_all(name))} != 0x1")
        if cpu.reset32(name) != 0x0:
            failures.append(f"{name}: reset {hex(cpu.reset32(name))} != 0x0")

    # Same pairing for the two named placeholders and for the one register whose
    # implemented/storage masks differ by exactly the reserved bit.
    if cpu.mask32_all("TIMEOUT_ENABLE") != 0x1:
        failures.append(
            f"TIMEOUT_ENABLE: storage mask {hex(cpu.mask32_all('TIMEOUT_ENABLE'))} != 0x1"
        )
    if cpu.mask32_all("SEP_NMI_VEC") != 0xFFFF_FFFF:
        failures.append(
            f"SEP_NMI_VEC: storage mask {hex(cpu.mask32_all('SEP_NMI_VEC'))} != 0xffffffff"
        )
    if cpu.offset("TIMEOUT_COUNT_DMA") == cpu.offset("TIMEOUT_COUNT_SYS_IN"):
        failures.append("TIMEOUT_COUNT_* instances collapsed to one offset")

    # Fabric-walk blocks the sequence value-checks.
    block_checks = [
        (SEP_RESET_CTRL, "SW_RESET_N", 0x1080_3000, 0x0000_007E),
        (OTBN, "INTR_STATE", 0x1090_0000, 0x0),
        (HMAC, "INTR_STATE", 0x1091_1000, 0x0),
        (KMAC, "INTR_STATE", 0x1091_3000, 0x0),
        (AES, "CTRL_SHADOWED", 0x1091_0074, 0x0000_11FD),
        (WDT_TIMER, "WKUP_CTRL", 0x1080_1004, 0x0),
        (SPI_CONTROLLER, "CONTROL", 0x10B0_0010, 0x0000_007F),
        (EFUSE_INTERFACE_CTRL, "EFUSE_PROGRAM_CTRL", 0x1093_0004, 0x0),
        (AXIL_MAILBOX_OUTBOUND_0, "WRITE_DATA", 0x10A0_0000, 0x0),
        (SEP_LIFECYCLE_CTRL, "FEAT_CTRL", 0x1091_8000, 0x0),
    ]
    for block, name, addr, reset in block_checks:
        got = (block.addr(name), block.reset32(name))
        if got != (addr, reset):
            failures.append(
                f"{block.block}.{name}: got {tuple(hex(v) for v in got)} "
                f"want {(hex(addr), hex(reset))}"
            )

    # Exercise the generic field-mask accessor across the complete reset map;
    # this catches a shifted field as well as a broken single-field probe.
    sw_reset_field_masks = {
        "km_sw_rst_n": 0x01,
        "otbn_sw_rst_n": 0x02,
        "aes_sw_rst_n": 0x04,
        "hmac_sw_rst_n": 0x08,
        "kmac_sw_rst_n": 0x10,
        "trng_sw_rst_n": 0x20,
        "abr_sw_rst_n": 0x40,
    }
    for field, expected in sw_reset_field_masks.items():
        got = SEP_RESET_CTRL.field_mask("SW_RESET_N", field)
        if got != expected:
            failures.append(f"SW_RESET_N.{field} mask {hex(got)} != {hex(expected)}")

    # An unknown register must raise, never silently return a wrong value.
    try:
        cpu.reset("NO_SUCH_REGISTER")
    except KeyError:
        pass
    else:
        failures.append("unknown register did not raise KeyError")

    walk = iter_register_walk()
    regs = list(walk.regs)
    # Every instance with a field record is sweepable: an instance takes its
    # reset and masks from its own RDL type. The walk must still count a drop.
    if walk.export != walk.inventory + walk.nometa:
        failures.append(
            f"iter_register_walk identity failed: export={walk.export} "
            f"inventory={walk.inventory} nometa={walk.nometa}"
        )
    if (walk.export, walk.inventory, walk.nometa) != (2131, 2131, 0):
        failures.append(
            f"iter_register_walk counts {walk.export}/{walk.inventory}/{walk.nometa} != 2131/2131/0"
        )
    if walk.inventory < 100:
        failures.append(f"iter_registers returned {walk.inventory} entries; expected 100+")
    esrc_ro = reg_sw_readonly("entropy_source")
    if len(esrc_ro) != 21:
        failures.append(f"entropy_source sw-readonly count {len(esrc_ro)} != 21")
    if "HT_WATERMARK" not in esrc_ro or "HT_WATERMARK_NUM" in esrc_ro:
        failures.append(f"entropy_source sw-readonly set is wrong: {sorted(esrc_ro)}")
    by_key = {(info.block, info.name): info for info in regs}
    nmi = by_key.get(("SEP_CPU_CTRL", "SEP_NMI_VEC"))
    if nmi is None or nmi.addr != 0x10A3_0180 or nmi.reset != 0xC000_0100:
        failures.append(f"iter_registers missed SEP_NMI_VEC: {nmi}")
    scratch = by_key.get(("SEP_SCRATCH_WRAP_SCRATCH_COLD", "SCRATCH_0_"))
    if scratch is None or scratch.addr != 0x1080_2000 or scratch.reset != 0:
        failures.append(f"iter_registers missed scratch[0]: {scratch}")
    filt = by_key.get(("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_", "FILTER_CONFIG"))
    if filt is None or (filt.reset & 0xFFFF) != 0x3000:
        failures.append(f"iter_registers missed inbound filter config: {filt}")
    # Every 32-bit word of every register is a row: the walk's 64-bit and
    # 256-bit registers add their upper words, each at its own address with
    # that word's reset and masks.
    if len(walk.words) != sum(info.inst.words for info in regs) or len(walk.words) != 2781:
        failures.append(f"iter_register_walk words {len(walk.words)} != 2781")
    word_key = {(info.block, info.name, info.word): info for info in walk.words}
    attrs = word_key.get(
        ("SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0_", "REGION_REGION_ATTRS", 1)
    )
    base = by_key.get(
        ("SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0_", "REGION_REGION_ATTRS")
    )
    if (
        attrs is None
        or base is None
        or attrs.addr != base.addr + 4
        or attrs.mask != 0x8FFF_FFFF
        or attrs.mask_all != 0xFFFF_FFFF
        or attrs.label != "REGION_REGION_ATTRS[w1]"
    ):
        failures.append(f"alias-remap REGION_ATTRS upper word row is wrong: {attrs}")
    if INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.field_mask("FILTER_CONFIG", "read_allowed") != 0x1:
        failures.append("inbound filter read_allowed mask is not bit 0")
    if AXIL_MAILBOX_OUTBOUND_0.field_mask("STATUS", "empty") != 0x1:
        failures.append("mailbox STATUS.empty mask is not bit 0")
    if AXIL_MAILBOX_OUTBOUND_0.field_mask("ERROR_FLAGS", "read_error") != 0x1:
        failures.append("mailbox ERROR_FLAGS.read_error mask is not bit 0")
    if (
        SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_0.field_lsb(
            "REGION_REGION_ATTRS", "valid"
        )
        != 63
    ):
        failures.append("alias-remap REGION_ATTRS.valid is not bit 63")
    if block_size("KM_MAILBOX_SEP") != 0x1C:
        failures.append(f"KM_MAILBOX_SEP size {hex(block_size('KM_MAILBOX_SEP'))} != 0x1c")
    if ot_reg_map_size("csrng") != 0x60:
        failures.append(f"csrng size {hex(ot_reg_map_size('csrng'))} != 0x60")
    if ot_reg_map_size("edn") != 0x48:
        failures.append(f"edn size {hex(ot_reg_map_size('edn'))} != 0x48")
    if ot_reg_map_size("entropy_source") != 0x17C:
        failures.append(f"entropy_source size {hex(ot_reg_map_size('entropy_source'))} != 0x17c")

    # Pin the access shapes, not just the OFFSET join. The join counts stay
    # green if the header changes how it spells `sw` or a missing reset: a
    # wrong access reads as read-write and a missing reset makes every read-only
    # look hardware-driven, so a sweep filtering on either one silently
    # filters the wrong set. Without these four the next generator change can
    # walk those rows back into a reset compare against a DEFAULT the RDL never
    # declared, or drop the read-only rows that carry a real one.
    shapes = iter_register_walk().regs
    hw_driven = sorted(f"{i.block}.{i.name}" for i in shapes if i.access.hw_driven)
    expect_hw_driven = [
        "ABR.MLDSA_NAME_0_",
        "ABR.MLDSA_NAME_1_",
        "ABR.MLDSA_VERSION_0_",
        "ABR.MLDSA_VERSION_1_",
        "ABR.MLKEM_NAME_0_",
        "ABR.MLKEM_NAME_1_",
        "ABR.MLKEM_VERSION_0_",
        "ABR.MLKEM_VERSION_1_",
        "AXIL_MAILBOX_INBOUND_MAILBOX_0.READ_DATA",
        "AXIL_MAILBOX_INBOUND_MAILBOX_1.READ_DATA",
        "AXIL_MAILBOX_INBOUND_MAILBOX_2.READ_DATA",
        "AXIL_MAILBOX_INBOUND_MAILBOX_3.READ_DATA",
        "AXIL_MAILBOX_INBOUND_MAILBOX_4.READ_DATA",
        "AXIL_MAILBOX_INBOUND_MAILBOX_5.READ_DATA",
        "AXIL_MAILBOX_INBOUND_MAILBOX_6.READ_DATA",
        "AXIL_MAILBOX_INBOUND_MAILBOX_7.READ_DATA",
        "AXIL_MAILBOX_OUTBOUND_MAILBOX_0.READ_DATA",
        "AXIL_MAILBOX_OUTBOUND_MAILBOX_1.READ_DATA",
        "AXIL_MAILBOX_OUTBOUND_MAILBOX_2.READ_DATA",
        "AXIL_MAILBOX_OUTBOUND_MAILBOX_3.READ_DATA",
        "AXIL_MAILBOX_OUTBOUND_MAILBOX_4.READ_DATA",
        "AXIL_MAILBOX_OUTBOUND_MAILBOX_5.READ_DATA",
        "AXIL_MAILBOX_OUTBOUND_MAILBOX_6.READ_DATA",
        "AXIL_MAILBOX_OUTBOUND_MAILBOX_7.READ_DATA",
        "CSRNG.GENBITS",
        "CSRNG.GENBITS_VLD",
        "CSRNG.INT_STATE_VAL",
        "ENTROPY_POOL.DATA",
        "ENTROPY_POOL.IRQ_CAUSE",
        "ENTROPY_POOL.STATUS",
    ]
    if hw_driven != expect_hw_driven:
        extra = sorted(set(hw_driven) - set(expect_hw_driven))
        absent = sorted(set(expect_hw_driven) - set(hw_driven))
        failures.append(
            f"hardware-driven registers: {len(hw_driven)} found, "
            f"{len(expect_hw_driven)} expected; {len(extra)} unexpected "
            f"{extra[:5]}, {len(absent)} absent {absent[:5]}; the field resets "
            "moved and a reset sweep would skip or admit the wrong rows"
        )
    write_only = [i for i in shapes if i.access.write_only]
    if len(write_only) != 556:
        failures.append(f"write-only registers {len(write_only)} != 556")
    nonzero_wo = sorted(f"{i.block}.{i.name}" for i in write_only if i.reset != 0)
    if nonzero_wo != ["ABR.MLDSA_MSG_STROBE", "AES.TRIGGER"]:
        failures.append(f"write-only registers with a non-zero DEFAULT {nonzero_wo}")
    # Read-only WITH a declared reset is the shape that must stay in the reset
    # sweep. These two are the witnesses at either end: a CPU identity register
    # and one of the sixteen ABR verify-result words.
    readable = {f"{i.block}.{i.name}": i.access for i in shapes}
    for name in ("SEP_CPU_CTRL.SEP_VERSION_ID", "ABR.MLDSA_VERIFY_RES_0_"):
        shape = readable.get(name)
        if shape is None or shape.access != frozenset({"read-only"}) or not shape.declared_reset:
            failures.append(f"{name} is no longer read-only with a declared reset: {shape}")

    # Unreset-field masks, read off the field records. HMAC CFG
    # leaves hmac_en/sha_en without a reset and resets its other fields;
    # DIGEST_0 is one 32-bit field with none. A reset sweep masks the first and
    # skips the second, so a generator change that moves either fails here.
    unreset = {f"{i.block}.{i.name}": i.unreset for i in shapes}
    for name, want in (
        ("HMAC.CFG", 0x3),
        ("HMAC.DIGEST_0_", 0xFFFF_FFFF),
        ("SEP_CPU_CTRL.SEP_VERSION_ID", 0x0),
    ):
        if unreset.get(name) != want:
            failures.append(f"{name} unreset mask {unreset.get(name)} != 0x{want:x}")

    if failures:
        for line in failures:
            print(f"FAIL {line}")
        return 1
    total = len(checks) + len(timeout_counts) + len(block_checks) + len(sw_reset_field_masks)
    print(
        f"sep_reg_meta: {total} register(s) match the generated RDL header; "
        f"export={walk.export} inventory={walk.inventory} nometa={walk.nometa}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(_selftest())
