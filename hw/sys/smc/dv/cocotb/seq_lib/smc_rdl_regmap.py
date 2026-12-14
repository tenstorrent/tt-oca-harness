# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Register and field metadata of the SMC register space, by RDL hierarchy path.

Two generated views of the same ``smc.rdl`` sources are read, each for what
only it carries:

* ``hw/sys/smc/regs/gen/py/smc_reg.py``, through the shared ``ocah_regwalk``
  model, gives every field property: position, width, software access, the
  write and read side effects, ``volatile`` and the constant reset. This is
  the one representation the SMC and SEP register walks share.
* ``hw/sys/smc/regs/gen/ipxact/smc.xml`` gives the names: the hierarchy path
  of every register with the case the RDL spells it in, the order the RDL
  declares them in, and the unindexed path of a register inside an arrayed
  block. The Python header upper-cases every instance name and has no symbol
  for the declaration of an arrayed block, so those cannot be read from it.
  No field element of the IP-XACT is read.

The two are joined by address (``ocah_regwalk.join_paths``), and the join is
total: an IP-XACT register with no model register at its address, a model
register no path reaches, or a width that differs raises before a sequence
sees any register. ``RdlField`` keeps the IP-XACT vocabulary for ``access``,
``modified_write`` and ``read_action`` (``read-write``, ``oneToClear``,
``clear``), translated from the RDL properties of the model field.

Every address this module hands out through :func:`rdl_register` is also
compared against the matching ``*_REG_ADDR`` symbol in ``smc_reg.py`` (the map
the other SMC CSR sequences address through), by the symbol name rebuilt from
the path, so a path and the symbol a test would use for it cannot drift apart.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from dataclasses import field as dc_field
from functools import lru_cache

from ocah_regwalk import (
    FieldSpec,
    PathEntry,
    RegInst,
    has_static_reset,
    ipxact_access,
    ipxact_modified_write,
    ipxact_read_action,
    is_plain_rw,
    join_paths,
    load_model,
)

from .smc_addr_map import _REPO

_IPXACT = _REPO / "hw" / "sys" / "smc" / "regs" / "gen" / "ipxact" / "smc.xml"
_SMC_REG_PY = _REPO / "hw" / "sys" / "smc" / "regs" / "gen" / "py"
_NS = {"i": "http://www.accellera.org/XMLSchema/IPXACT/1685-2014"}

# IP-XACT numbers are SystemVerilog-style literals ('h1000) or plain integers.
_VERILOG_HEX = re.compile(r"^'h([0-9A-Fa-f_]+)$")
# A path component "name[i]" is instance i of a register or a register file.
_INDEXED = re.compile(r"^(.+)\[(\d+)\]$")


def _num(text: str) -> int:
    text = text.strip()
    match = _VERILOG_HEX.match(text)
    return int(match.group(1).replace("_", ""), 16) if match else int(text, 0)


def _symbol(parts: list[str]) -> str:
    """``smc_reg.py`` name for one IP-XACT path.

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
def _ipxact_paths() -> tuple[tuple[str, tuple[str, ...], int, int, int | None], ...]:
    """Every register instance of the IP-XACT export, in its order.

    One row per instance: path, path components, address, width in bytes, and
    the array index of a register-array element. Only names, offsets, sizes and
    dimensions are read; the field elements are not.
    """
    root = ET.parse(_IPXACT).getroot()
    blocks = root.findall(".//i:memoryMap/i:addressBlock", _NS)
    if not blocks:
        raise RuntimeError(f"no ipxact:addressBlock in {_IPXACT}")
    # peakrdl-ipxact exports smc_top as one addressBlock while it has an array child,
    # and as one addressBlock per unit once it has none.
    top = root.find("i:name", _NS).text
    wrapped = len(blocks) == 1 and blocks[0].find("i:name", _NS).text == top

    out: dict[str, tuple[str, tuple[str, ...], int, int, int | None]] = {}

    def walk(node: ET.Element, prefix: list[str], base: int) -> None:
        for sub in node.findall("i:registerFile", _NS):
            name = sub.find("i:name", _NS).text
            offset = _num(sub.find("i:addressOffset", _NS).text)
            origin = base + offset
            # The path without an index stays element 0, so a lookup of the
            # declaration keeps resolving. A dim also emits name[i], whose
            # symbol matches the per-instance smc_reg.py name.
            walk(sub, prefix + [name], origin)
            dim = sub.find("i:dim", _NS)
            if dim is not None:
                span = sub.find("i:range", _NS)
                if span is None or not span.text:
                    raise RuntimeError(f"register file {name} has dim but no range")
                stride = _num(span.text)
                for i in range(int(dim.text)):
                    walk(sub, prefix + [f"{name}[{i}]"], origin + i * stride)
        for reg in node.findall("i:register", _NS):
            name = reg.find("i:name", _NS).text
            addr = base + _num(reg.find("i:addressOffset", _NS).text)
            width_bytes = _num(reg.find("i:size", _NS).text) // 8
            dim = reg.find("i:dim", _NS)
            if dim is None:
                parts = prefix + [name]
                path = "/".join(parts)
                out[path] = (path, tuple(parts), addr, width_bytes, None)
            else:
                for i in range(int(dim.text)):
                    parts = prefix + [f"{name}[{i}]"]
                    path = "/".join(parts)
                    out[path] = (path, tuple(parts), addr + i * width_bytes, width_bytes, i)

    for block in blocks:
        if block.findtext("i:usage", namespaces=_NS) == "memory":
            continue
        prefix = [] if wrapped else [block.find("i:name", _NS).text]
        walk(block, prefix, _num(block.find("i:baseAddress", _NS).text))
    return tuple(out.values())


@lru_cache(maxsize=1)
def _joined() -> dict[str, RegInst]:
    """Every IP-XACT path joined to the model register at its address."""
    model = load_model(_smc_reg_module())
    return join_paths(
        model, (PathEntry(path, addr, 8 * size) for path, _, addr, size, _ in _ipxact_paths())
    )


def rdl_inst(path: str) -> RegInst:
    """The shared-model register instance behind one IP-XACT path.

    A walk hands it to ``ocah_regwalk.reset_reason`` / ``write_reason`` /
    ``ExclusionSet``, so an exclusion is decided on the same record the SEP
    walks use.
    """
    try:
        return _joined()[path]
    except KeyError as exc:
        raise KeyError(f"{path} is not a register in {_IPXACT}") from exc


@lru_cache(maxsize=1)
def _registers() -> dict[str, RdlReg]:
    """Every IP-XACT path joined to its model register, in IP-XACT order.

    The join names no exception: every path has one model register at its
    address and every model register is reached. Where two registers share an
    address (the I3C PIO ``TX_DATA_PORT`` and ``RX_DATA_PORT`` of each
    controller, a write port and a read port), the last path component selects
    the model register whose symbol ends in it.
    """
    rows = _ipxact_paths()
    joined = _joined()
    fields: dict[str, tuple[RdlField, ...]] = {}
    out: dict[str, RdlReg] = {}
    for path, parts, addr, width_bytes, index in rows:
        inst = joined[path]
        if inst.type_name not in fields:
            fields[inst.type_name] = tuple(_field_of(spec) for spec in inst.fields)
        out[path] = RdlReg(
            path, _symbol(list(parts)), addr, width_bytes, index, fields[inst.type_name]
        )
    return out


def rdl_register(path: str) -> RdlReg:
    """Return one register's metadata, cross-checked against ``smc_reg.py``.

    ``path`` is the IP-XACT hierarchy with ``/`` between register-file names and
    an index in brackets for a register array, e.g. ``smc_cpu_ctrl/SCRATCH[3]``.
    """
    try:
        reg = _registers()[path]
    except KeyError as exc:
        raise KeyError(f"{path} is not a register in {_IPXACT}") from exc
    mapped = getattr(_smc_reg_module(), reg.symbol, None)
    assert mapped is not None, (
        f"{path}: the IP-XACT map places it at 0x{reg.addr:08x} but the generated "
        f"smc_reg.py declares no {reg.symbol}, so the two generated views of the "
        f"same RDL do not agree on this register"
    )
    assert mapped == reg.addr, (
        f"{path}: IP-XACT says 0x{reg.addr:08x}, smc_reg.{reg.symbol} says 0x{mapped:08x}"
    )
    return reg


def rdl_contract(path: str) -> RdlReg:
    """One register's metadata, without the ``smc_reg.py`` address cross-check.

    A register the RDL declares once and the address map instantiates more than
    once has no unindexed ``*_REG_ADDR`` symbol in ``smc_reg.py``. The caller
    takes the contract from here and cross-checks each instance's address
    against that map's per-instance symbol through :func:`smc_reg_addr`.
    """
    try:
        return _registers()[path]
    except KeyError as exc:
        raise KeyError(f"{path} is not a register in {_IPXACT}") from exc


def smc_reg_addr(symbol: str) -> int:
    """Return one register address from the generated ``smc_reg.py`` map."""
    value = getattr(_smc_reg_module(), symbol, None)
    assert value is not None, f"the generated smc_reg.py declares no {symbol}"
    return value


def rdl_array(path: str) -> tuple[RdlReg, ...]:
    """Every element of a register array, in index order."""
    regs = [reg for key, reg in _registers().items() if key.startswith(f"{path}[")]
    assert regs, f"{path} is not a register array in {_IPXACT}"
    return tuple(rdl_register(f"{path}[{i}]") for i in range(len(regs)))


def rdl_contract_array(path: str) -> tuple[RdlReg, ...]:
    """Every element of a register array, without the ``smc_reg.py`` cross-check.

    The counterpart of :func:`rdl_contract` for an array inside a register file
    the address map instantiates more than once.
    """
    regs = [key for key in _registers() if key.startswith(f"{path}[")]
    assert regs, f"{path} is not a register array in {_IPXACT}"
    return tuple(rdl_contract(f"{path}[{i}]") for i in range(len(regs)))


def rdl_registers_under(prefix: str) -> tuple[RdlReg, ...]:
    """Every register instance whose hierarchy starts at ``prefix``."""
    regs = tuple(
        reg for key, reg in _registers().items() if key == prefix or key.startswith(f"{prefix}/")
    )
    assert regs, f"{prefix} names no register in {_IPXACT}"
    return regs
