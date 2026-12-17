# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Join a path-keyed register list onto the model by address.

The generated Python header upper-cases every instance name and has no symbol
for the declaration of an arrayed block, so it cannot name a register the way
the RDL hierarchy does (``smc_cla/CDbgAnyChangeHi``, ``wrap/i2c/CTRL``). A walk
that takes such paths, and their order, from a path-keyed export (IP-XACT) and
every field property from the model joins the two with ``join_paths``: the
address is the key, so no caller rebuilds a symbol name from a path. The SMC
walks do not use the join: ``smc_rdl_regmap.py`` rebuilds its paths from the
header.

The join is total in both directions. A path with no model register at its
address, a model register no path reaches, a width that differs, and an address
two registers share where the path does not pick one, are all reported
together in one ``PathJoinError``; nothing is skipped. The only way past is an
entry in ``unpathed`` or ``unmodelled``, each a name with a reason.

``ipxact_access``, ``ipxact_modified_write`` and ``ipxact_read_action`` express
a model field in the IP-XACT (IEEE 1685-2014) vocabulary, for a walk whose
tests and messages were written against that export.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .regmodel import FieldSpec, RegInst, RegModel

_INDEXED = re.compile(r"^(.+)\[(\d+)\]$")

# RDL ``sw`` in IP-XACT ``access`` terms. ``na`` has no IP-XACT access value.
_ACCESS = {
    "r": "read-only",
    "w": "write-only",
    "rw": "read-write",
    "rw1": "read-writeOnce",
    "w1": "writeOnce",
}
# RDL ``onwrite`` in IP-XACT ``modifiedWriteValue`` terms.
_MODIFIED_WRITE = {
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
# RDL ``onread`` in IP-XACT ``readAction`` terms.
_READ_ACTION = {"rclr": "clear", "rset": "set", "ruser": "modify"}


class PathJoinError(LookupError):
    """The path list and the model do not describe the same registers."""

    def __init__(self, model: str, problems: list[str]) -> None:
        self.problems = tuple(problems)
        shown = "\n  ".join(problems[:20])
        more = f"\n  ... and {len(problems) - 20} more" if len(problems) > 20 else ""
        super().__init__(
            f"{model}: {len(problems)} register(s) do not join by address:\n  {shown}{more}"
        )


@dataclass(frozen=True)
class PathEntry:
    """One register instance as a path-keyed export names it.

    ``path`` is the hierarchy with ``/`` between components and ``name[i]`` for
    an array element; ``addr`` is the address of the base word; ``width`` is
    the register width in bits.
    """

    path: str
    addr: int
    width: int


def _tail(path: str) -> str:
    """The end of the header symbol a path's last component must give.

    ``PIOControl/TX_DATA_PORT`` ends its symbol in ``_TX_DATA_PORT`` and
    ``SCRATCH[3]`` in ``_SCRATCH_3_``; the components before the last are not
    rebuilt, because the address already selected the candidates.
    """
    leaf = path.rsplit("/", 1)[-1]
    match = _INDEXED.fullmatch(leaf)
    return f"_{match.group(1).upper()}_{match.group(2)}_" if match else f"_{leaf.upper()}"


def join_paths(
    model: RegModel,
    entries: Iterable[PathEntry],
    *,
    unpathed: Mapping[str, str] | None = None,
    unmodelled: Mapping[str, str] | None = None,
) -> dict[str, RegInst]:
    """Map every entry's path to the model register at its address.

    Several paths may reach one register (the declaration of an arrayed block
    and its element 0 are the same address). Where two registers share an
    address (a write port and a read port), the last path component selects the
    one whose symbol ends in it; a path that selects none or both is a problem.

    ``unpathed`` names model symbols no path is expected to reach, and
    ``unmodelled`` names paths the model is expected not to hold, each with the
    reason. An entry of either that turns out not to be needed is a problem
    too, so a stale exception cannot stay behind.
    """
    unpathed = dict(unpathed or {})
    unmodelled = dict(unmodelled or {})
    joined: dict[str, RegInst] = {}
    reached: set[str] = set()
    problems: list[str] = []

    for entry in entries:
        if entry.path in joined:
            problems.append(f"{entry.path}: listed twice")
            continue
        found = model.at(entry.addr)
        if not found:
            if entry.path in unmodelled:
                unmodelled.pop(entry.path)
            else:
                problems.append(f"{entry.path}: no model register at {entry.addr:#010x}")
            continue
        if unmodelled.pop(entry.path, None) is not None:
            problems.append(
                f"{entry.path}: named as unmodelled, but the model holds "
                f"{[r.symbol for r in found]} at {entry.addr:#010x}"
            )
        if len(found) > 1:
            tail = _tail(entry.path)
            picked = [r for r in found if r.symbol.endswith(tail)]
            if len(picked) != 1:
                problems.append(
                    f"{entry.path}: {len(found)} model registers at {entry.addr:#010x} "
                    f"({[r.symbol for r in found]}) and {len(picked)} of them end in {tail}"
                )
                continue
            reg = picked[0]
        else:
            reg = found[0]
        if reg.width != entry.width:
            problems.append(
                f"{entry.path}: {entry.width} bits wide, model {reg.symbol} is {reg.width}"
            )
            continue
        joined[entry.path] = reg
        reached.add(reg.symbol)

    for reg in model.registers:
        if reg.symbol in reached:
            if unpathed.pop(reg.symbol, None) is not None:
                problems.append(f"{reg.symbol}: named as unpathed, but a path reaches it")
            continue
        if reg.symbol in unpathed:
            unpathed.pop(reg.symbol)
        else:
            problems.append(f"{reg.symbol} at {reg.addr:#010x}: no path reaches it")
    problems += [f"{symbol}: named as unpathed, but not a model register" for symbol in unpathed]
    problems += [f"{path}: named as unmodelled, but not a listed path" for path in unmodelled]

    if problems:
        raise PathJoinError(model.name, problems)
    return joined


def ipxact_access(field: FieldSpec) -> str:
    """The IP-XACT ``access`` of a field; raises for ``sw = na`` or an unknown value."""
    try:
        return _ACCESS[field.sw]
    except KeyError as exc:
        raise ValueError(f"field {field.name}: sw={field.sw!r} has no IP-XACT access") from exc


def ipxact_modified_write(field: FieldSpec) -> str | None:
    """The IP-XACT ``modifiedWriteValue`` of a field, or None without ``onwrite``."""
    if not field.onwrite:
        return None
    try:
        return _MODIFIED_WRITE[field.onwrite]
    except KeyError as exc:
        raise ValueError(f"field {field.name}: unknown onwrite {field.onwrite!r}") from exc


def ipxact_read_action(field: FieldSpec) -> str | None:
    """The IP-XACT ``readAction`` of a field, or None without ``onread``."""
    if not field.onread:
        return None
    try:
        return _READ_ACTION[field.onread]
    except KeyError as exc:
        raise ValueError(f"field {field.name}: unknown onread {field.onread!r}") from exc
