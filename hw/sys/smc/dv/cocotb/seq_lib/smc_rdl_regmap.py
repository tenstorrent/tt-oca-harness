# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Register and field metadata of the SMC register space, by RDL hierarchy path.

One generated view of the ``smc.rdl`` sources is read:
``hw/sys/smc/regs/gen/py/smc_reg.py``, through the shared ``ocah_regwalk``
model. It is the one representation the SMC and SEP register walks share, and
it gives every field property: position, width, software access, the write and
read side effects, ``volatile`` and the constant reset.

The header names a register by a flat upper-case symbol, and the sequences
name it by its RDL hierarchy path (``smc_cla/cla/CDbgClaCtrlStatus``,
``smc_i2c_wrap/i2c/CTRL``, ``smc_cpu_ctrl/SCRATCH[3]``). The paths are rebuilt
from the header (:func:`_header_paths`):

* **Order.** The header emits its ``*_REG_ADDR`` symbols in the order the RDL
  declares the registers, so the rows keep the order of the module namespace.
* **Components.** A symbol is cut at the addrmap and regfile windows whose
  names prefix it and whose ranges hold its address, taking the shortest such
  window at each level. The name alone does not place the cut (``UART`` against
  ``UART_LOG_ENGINE_CTRL``); the address does.
* **Arrays.** ``NAME_<n>_`` is element ``n`` of a register array or of an
  arrayed block and becomes ``name[n]``. The registers of element 0 of an
  arrayed block are listed once more, before the elements and without the
  block index: that is the path of the declaration (``smc_i2c_wrap/i2c/CTRL``),
  which the header has no symbol for.
* **Case.** The header upper-cases instance names. A block or regfile name is
  lower-cased. A register name is read back from ``<INST>_REG_TYPE`` when the
  type name ends in it (an anonymous register type is named after its
  instance, with the case the RDL spells), and is the symbol's spelling
  otherwise. The names neither rule gives back are listed in
  ``_FILE_SPELLING`` and ``_REG_SPELLING``; the header can check that those
  entries exist, not how they are spelled. An entry of either table that no
  header register uses is reported with the other path problems: the table
  would otherwise keep a name the map does not have.

Every per-instance path is turned back into a symbol (:func:`_symbol`) and
must give the symbol it came from, every header register gets one per-instance
path, and no two rows share a path; otherwise the first register lookup raises
``RuntimeError``, so no sequence gets a register from a map with a problem.
The registers of element 0 of an arrayed block have two paths, the
per-instance one and the unindexed one; the unindexed path names a symbol the
header does not declare and is not part of that check. An arrayed block
inside an arrayed block is not rebuilt: the first register lookup raises on
it.

**What is not checked here.** The map has one source, so nothing at simulation
start compares it with a second export of the same RDL: a header that lost a
register, moved one or changed its width is taken as it is, and no CI job
compares the header with another export either. A sequence that names its
registers fails on the lookup when the header lost one. A sequence that
enumerates them from this map (:func:`rdl_registers_under`, :func:`rdl_array`,
:func:`rdl_contract_array`) sweeps the shorter list, and what notices is a
literal the map does not supply. The enumerating leaves hold one of three
kinds: the access floor of the test file (``min_csr_accesses``, which the
scoreboard compares with the accesses seen), an exact register or element
count in the sequence, or a list of register names. Five sequences also
carry a floor on the number of registers, printed as ``min=`` in the PASS
line; it fails before the access floor does and names the count. No floor
notices a register that moved: only the read and write on the bus do.
``RdlField`` keeps the IP-XACT vocabulary for ``access``, ``modified_write``
and ``read_action`` (``read-write``, ``oneToClear``, ``clear``), translated
from the RDL properties of the model field.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from dataclasses import field as dc_field
from functools import lru_cache

from ocah_regwalk import (
    FieldSpec,
    RegInst,
    RegModel,
    has_static_reset,
    ipxact_access,
    ipxact_modified_write,
    ipxact_read_action,
    is_plain_rw,
    load_model,
)

from .smc_addr_map import _REPO

_SMC_REG_PY = _REPO / "hw" / "sys" / "smc" / "regs" / "gen" / "py"
_HEADER = _SMC_REG_PY / "smc_reg.py"

# A path component "name[i]" is instance i of a register or a register file.
_INDEXED = re.compile(r"^(.+)\[(\d+)\]$")
# A header name "NAME_<i>_" is the same instance, as the symbol spells it.
_ELEMENT = re.compile(r"^(.+?)_(\d+)_$")

# RDL spelling of the block and regfile instances that are not lower case, by
# the unit (first path component) they are under and the header's spelling.
_I3C_FILES = {
    "I3CBASE": "I3CBase",
    "PIOCONTROL": "PIOControl",
    "I3C_EC": "I3C_EC",
    "SECFWRECOVERYIF": "SecFwRecoveryIf",
    "STDBYCTRLMODE": "StdbyCtrlMode",
    "TTI": "TTI",
    "SOCMGMTIF": "SoCMgmtIf",
    "CTRLCFG": "CtrlCfg",
}
_FILE_SPELLING: dict[str, dict[str, str]] = {
    "oca_i3c_wrap": _I3C_FILES,
    "smc_alias_remap_wrap": {"REGION": "REGION"},
    "smc_mmode_remap_wrap": {"REGION": "REGION"},
    "smc_xvisor_remap_wrap": {"REGION": "REGION"},
}
# RDL spelling of the registers whose type is named, so that ``_REG_TYPE`` does
# not carry the instance name, and which the RDL does not spell in upper case.
_REG_SPELLING: dict[str, dict[str, str]] = {
    "smc_alias_remap_wrap": {
        "REGION_START": "region_start",
        "REGION_END": "region_end",
        "REGION_ATTRS": "region_attrs",
    },
    "smc_mmode_remap_wrap": {"REGION_ATTRS": "region_attrs"},
    "smc_xvisor_remap_wrap": {"REGION_ATTRS": "region_attrs"},
}


def _symbol(parts: list[str]) -> str:
    """``smc_reg.py`` name for one hierarchy path.

    A register-file instance is ``{file}_{index}__`` and a register-array element
    is ``{reg}_{index}__``. The ``__`` is the separator PeakRDL emits before the
    next component, so the following name is concatenated rather than joined
    with another underscore.
    """
    stem = ""
    for part in parts:
        match = _INDEXED.fullmatch(part)
        token = f"{match.group(1).upper()}_{match.group(2)}__" if match else part.upper()
        if not stem:
            stem = token
        elif stem.endswith("__"):
            stem += token
        else:
            stem = f"{stem}_{token}"
    return f"{stem}REG_ADDR" if stem.endswith("__") else f"{stem}_REG_ADDR"


@dataclass(frozen=True)
class RdlField:
    """One RDL field of one register, in IP-XACT vocabulary.

    Every value comes from the ``ocah_regwalk`` model field ``spec``
    (:func:`_field_of`). A record built by hand carries no ``spec``.
    """

    name: str
    offset: int
    width: int
    reset: int | None
    access: str
    volatile: bool
    modified_write: str | None
    read_action: str | None
    spec: FieldSpec | None = dc_field(default=None, repr=False, compare=False)

    @property
    def mask(self) -> int:
        return ((1 << self.width) - 1) << self.offset

    @property
    def plain_rw(self) -> bool:
        """Software-writable with a readback the register contract pins exactly.

        ``read-write`` alone is not enough: ``volatile`` means hardware also
        drives the field (``hw = w`` / ``hw = rw``, a self-clearing
        ``singlepulse``, or a field with a software-access side effect), and a
        ``modifiedWriteValue`` / ``readAction`` means the written value is not
        what lands in the storage. For any of those the written value is not the
        value the next read must return, so a generic write/readback sweep has
        no expectation to compare against and must leave the field alone.

        The decision is ``ocah_regwalk.is_plain_rw`` on the model field, the
        classifier the SEP walks use; it also refuses ``singlepulse`` by name.
        """
        if self.spec is not None:
            return is_plain_rw(self.spec)
        return (
            self.access == "read-write"
            and not self.volatile
            and self.modified_write is None
            and self.read_action is None
        )

    @property
    def static(self) -> bool:
        """Readable, with a reset value that survives until software writes the field.

        The decision is ``ocah_regwalk.has_static_reset`` on the model field, the
        rule the SEP walks use. A write-only field is not static: the RDL gives
        it a reset for its storage and states no value for a read of it, so a
        sweep has nothing to hold a read of those bits to.
        """
        if self.spec is not None:
            return has_static_reset(self.spec)
        return self.access != "write-only" and not self.volatile and self.reset is not None


@dataclass(frozen=True)
class RdlReg:
    """One register instance (one array element for a register array)."""

    path: str
    symbol: str
    addr: int
    width_bytes: int
    index: int | None
    fields: tuple[RdlField, ...]

    @property
    def base_path(self) -> str:
        """Path without the array index, i.e. the register the RDL declares."""
        return self.path.split("[", 1)[0]

    @property
    def declared_mask(self) -> int:
        """Bits some field occupies. Everything else is unimplemented."""
        mask = 0
        for field in self.fields:
            mask |= field.mask
        return mask

    @property
    def reset_word(self) -> int:
        word = 0
        for field in self.fields:
            if field.reset is not None:
                word |= (field.reset << field.offset) & field.mask
        return word

    @property
    def rw_mask(self) -> int:
        mask = 0
        for field in self.fields:
            if field.plain_rw:
                mask |= field.mask
        return mask

    @property
    def static_mask(self) -> int:
        mask = 0
        for field in self.fields:
            if field.static:
                mask |= field.mask
        return mask


def _field_of(spec: FieldSpec) -> RdlField:
    return RdlField(
        name=spec.name,
        offset=spec.lsb,
        width=spec.width,
        reset=spec.reset,
        access=ipxact_access(spec),
        volatile=spec.volatile,
        modified_write=ipxact_modified_write(spec),
        read_action=ipxact_read_action(spec),
        spec=spec,
    )


@lru_cache(maxsize=1)
def _smc_reg_module():
    if str(_SMC_REG_PY) not in sys.path:
        sys.path.insert(0, str(_SMC_REG_PY))
    import smc_reg

    return smc_reg


@lru_cache(maxsize=1)
def _model() -> RegModel:
    return load_model(_smc_reg_module())


@dataclass(frozen=True)
class _Row:
    """One hierarchy path and the header register behind it."""

    path: str
    parts: tuple[str, ...]
    inst: RegInst
    index: int | None


def _split(token: str) -> tuple[str, int | None]:
    match = _ELEMENT.fullmatch(token)
    return (match.group(1), int(match.group(2))) if match else (token, None)


def _indexed(name: str, index: int | None) -> str:
    return name if index is None else f"{name}[{index}]"


def _cut(inst: RegInst, windows: list[tuple[str, int, int]]) -> tuple[list[str], str]:
    """Cut a register symbol into its block and regfile names and its own name.

    Level by level, the next component is the shortest window that is longer
    than what is already cut, whose name prefixes the symbol and whose range
    holds the register address.
    """
    cut = ""
    files: list[str] = []
    while True:
        held = [
            name
            for name, base, end in windows
            if len(name) > len(cut)
            and name.startswith(cut)
            and inst.symbol.startswith(name + "_")
            and base <= inst.addr < end
        ]
        if not held:
            return files, inst.symbol[len(cut) :]
        window = min(held, key=len)
        files.append(window[len(cut) :])
        cut = window + "_"


@lru_cache(maxsize=1)
def _header_paths() -> tuple[_Row, ...]:
    """Every register path of the header, in the order the RDL declares them.

    One row per register instance, and before the elements of an arrayed block
    one more row per register of element 0, without the block index. The module
    docstring gives the rules.
    """
    module = _smc_reg_module()
    model = _model()
    top = model.top.name
    windows = [(w.name, w.base, w.end) for w in model.windows if w.kind != "mem" and w.name != top]
    rows: list[_Row] = []
    aliases: list[_Row] = []
    elements: list[_Row] = []
    declaration: tuple[str, ...] | None = None
    problems: list[str] = []
    used_files: set[tuple[str, str]] = set()
    used_regs: set[tuple[str, str]] = set()

    for name in vars(module):
        if not name.endswith("_REG_ADDR"):
            continue
        inst = model.by_symbol(name[: -len("_REG_ADDR")])
        tokens, leaf = _cut(inst, windows)
        files = [_split(token) for token in tokens]
        unit = files[0][0].lower() if files else ""
        file_spelling = _FILE_SPELLING.get(unit, {})
        names = [file_spelling.get(base, base.lower()) for base, _ in files]
        used_files.update((unit, base) for base, _ in files if base in file_spelling)
        base, index = _split(leaf)
        if base in _REG_SPELLING.get(unit, {}):
            reg_name = _REG_SPELLING[unit][base]
            used_regs.add((unit, base))
        elif inst.type_name.upper().endswith("_" + base):
            reg_name = inst.type_name[-len(base) :]
        else:
            reg_name = base
        last = _indexed(reg_name, index)
        parts = tuple(_indexed(n, i) for n, (_, i) in zip(names, files)) + (last,)
        if _symbol(list(parts)) != name:
            problems.append(
                f"{name}: rebuilt as {'/'.join(parts)}, which names {_symbol(list(parts))}"
            )
            continue
        row = _Row("/".join(parts), parts, inst, index)

        arrayed = [level for level, (_, i) in enumerate(files) if i is not None]
        if len(arrayed) > 1:
            problems.append(f"{name}: an arrayed block inside an arrayed block is not supported")
            continue
        key = tuple(names[: arrayed[0] + 1]) if arrayed else None
        if key != declaration:
            rows += aliases + elements
            aliases, elements = [], []
            declaration = key
        if not arrayed:
            rows.append(row)
            continue
        if files[arrayed[0]][1] == 0:
            unindexed = tuple(names) + (last,)
            aliases.append(_Row("/".join(unindexed), unindexed, inst, index))
        elements.append(row)
    rows += aliases + elements

    for table, spelling, used in (
        ("_FILE_SPELLING", _FILE_SPELLING, used_files),
        ("_REG_SPELLING", _REG_SPELLING, used_regs),
    ):
        for unit, entries in spelling.items():
            for base in entries:
                if (unit, base) not in used:
                    problems.append(
                        f"{table}[{unit!r}][{base!r}]: no register of the header uses this entry"
                    )

    seen: set[str] = set()
    for row in rows:
        if row.path in seen:
            problems.append(f"{row.path}: two registers of the header rebuild to this path")
        seen.add(row.path)
    if len({row.inst.symbol for row in rows}) != len(model.registers):
        problems.append(
            f"{len(model.registers)} registers in the header, "
            f"{len({row.inst.symbol for row in rows})} of them have a path"
        )
    if problems:
        shown = "\n  ".join(problems[:20])
        raise RuntimeError(
            f"{_HEADER}: {len(problems)} register path(s) cannot be rebuilt:\n  {shown}"
        )
    return tuple(rows)


@lru_cache(maxsize=1)
def _joined() -> dict[str, RegInst]:
    """Every hierarchy path and the model register it names."""
    return {row.path: row.inst for row in _header_paths()}


def _unknown(path: str) -> str:
    return (
        f"{path} is not a register path of {_HEADER}. A path is spelled as the RDL "
        f"spells it. In smc_rdl_regmap.py, a block or regfile instance the RDL does not "
        f"spell in lower case needs an entry in _FILE_SPELLING, and a register instance "
        f"whose type is named (not anonymous) and which the RDL does not spell in upper "
        f"case needs an entry in _REG_SPELLING"
    )


def rdl_inst(path: str) -> RegInst:
    """The shared-model register instance behind one hierarchy path.

    A walk hands it to ``ocah_regwalk.reset_reason`` / ``write_reason`` /
    ``ExclusionSet``, so an exclusion is decided on the same record the SEP
    walks use.
    """
    try:
        return _joined()[path]
    except KeyError as exc:
        raise KeyError(_unknown(path)) from exc


@lru_cache(maxsize=1)
def _registers() -> dict[str, RdlReg]:
    """Every hierarchy path with its register record, in declaration order.

    The record of the unindexed path of an arrayed block carries the address,
    width and fields of element 0 and a ``symbol`` the header does not declare.
    """
    fields: dict[str, tuple[RdlField, ...]] = {}
    out: dict[str, RdlReg] = {}
    for row in _header_paths():
        inst = row.inst
        if inst.type_name not in fields:
            fields[inst.type_name] = tuple(_field_of(spec) for spec in inst.fields)
        out[row.path] = RdlReg(
            row.path,
            _symbol(list(row.parts)),
            inst.addr,
            inst.width // 8,
            row.index,
            fields[inst.type_name],
        )
    return out


def rdl_register(path: str) -> RdlReg:
    """Return one register's metadata, for a path the header has a symbol for.

    ``path`` is the RDL hierarchy with ``/`` between block and regfile names and
    an index in brackets for an array element, e.g. ``smc_cpu_ctrl/SCRATCH[3]``.
    The unindexed path of an arrayed block is refused here, because no
    ``*_REG_ADDR`` symbol stands for it; :func:`rdl_contract` takes it.
    """
    try:
        reg = _registers()[path]
    except KeyError as exc:
        raise KeyError(_unknown(path)) from exc
    assert hasattr(_smc_reg_module(), reg.symbol), (
        f"{path}: the path of a declaration at 0x{reg.addr:08x}; the generated "
        f"smc_reg.py declares no {reg.symbol}, only the per-instance symbols, so "
        f"address it through an indexed path or take the contract with rdl_contract"
    )
    return reg


def rdl_contract(path: str) -> RdlReg:
    """One register's metadata, also for the unindexed path of an arrayed block.

    A register the RDL declares once and the address map instantiates more than
    once has no unindexed ``*_REG_ADDR`` symbol in ``smc_reg.py``. The caller
    takes the contract from here and cross-checks each instance's address
    against that map's per-instance symbol through :func:`smc_reg_addr`.
    """
    try:
        return _registers()[path]
    except KeyError as exc:
        raise KeyError(_unknown(path)) from exc


def smc_reg_addr(symbol: str) -> int:
    """Return one register address from the generated ``smc_reg.py`` map."""
    value = getattr(_smc_reg_module(), symbol, None)
    assert value is not None, f"the generated smc_reg.py declares no {symbol}"
    return value


def rdl_array(path: str) -> tuple[RdlReg, ...]:
    """Every element of a register array, in index order."""
    regs = [reg for key, reg in _registers().items() if key.startswith(f"{path}[")]
    assert regs, f"{path} is not a register array in {_HEADER}"
    return tuple(rdl_register(f"{path}[{i}]") for i in range(len(regs)))


def rdl_contract_array(path: str) -> tuple[RdlReg, ...]:
    """Every element of a register array, also under the unindexed path of an arrayed block.

    The counterpart of :func:`rdl_contract` for an array inside a register file
    the address map instantiates more than once.
    """
    regs = [key for key in _registers() if key.startswith(f"{path}[")]
    assert regs, f"{path} is not a register array in {_HEADER}"
    return tuple(rdl_contract(f"{path}[{i}]") for i in range(len(regs)))


def rdl_registers_under(prefix: str) -> tuple[RdlReg, ...]:
    """Every register instance whose hierarchy starts at ``prefix``."""
    regs = tuple(
        reg for key, reg in _registers().items() if key == prefix or key.startswith(f"{prefix}/")
    )
    assert regs, f"{prefix} names no register in {_HEADER}"
    return regs
