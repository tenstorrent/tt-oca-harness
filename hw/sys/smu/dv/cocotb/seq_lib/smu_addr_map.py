# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Load SMC CSR addresses from the generated PeakRDL C header (authoritative map)."""

from __future__ import annotations

import itertools
import json
import re
from functools import lru_cache
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[6]
_SMC_ADDR_H = _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "smc_addr.h"
_WINDOWS_JSON = _REPO_ROOT / "hw" / "common" / "regs" / "gen" / "windows.json"
_FILTER_CTRL_H = _REPO_ROOT / "hw" / "ip" / "axi_filter" / "regs" / "gen" / "c" / "filter_ctrl.h"
_CPU_CTRL_H = _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "cpu_ctrl.h"
_CHIP_CONFIG_H = (
    _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "chip_config.h"
)
_SYSTEM_TIMER_OCTS_H = (
    _REPO_ROOT / "hw" / "ip" / "system_timer_octs" / "regs" / "gen" / "c" / "system_timer_octs.h"
)
_WDT_H = _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "wdt.h"
_RESET_UNIT_H = _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "reset_unit.h"
_AXIL_MAILBOX_H = (
    _REPO_ROOT / "hw" / "ip" / "axi_lite_mailbox_unit" / "regs" / "gen" / "c" / "axil_mailbox.h"
)
_SMC_CLA_H = _REPO_ROOT / "hw" / "ip" / "dfd" / "regs" / "gen" / "c" / "smc_cla.h"
_DFX_CTRL_STATUS_H = (
    _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "dfx_ctrl_status.h"
)

_DEFINE_RE = re.compile(r"^\s*#define\s+(SMC_TOP_\w+)\s+(0x[0-9A-Fa-f]+|\d+)\s*$")
_ANY_DEFINE_RE = re.compile(r"^\s*#define\s+(\w+)\s+(0x[0-9A-Fa-f]+|\d+)\s*$")
# Indexed: #define NAME(idx) (0xBASE + (idx * 0xSTRIDE))
_INDEXED_RE = re.compile(
    r"^\s*#define\s+(SMC_TOP_\w+_BASE_ADDR)\(\w+\)\s+"
    r"\(0x([0-9A-Fa-f]+)\s+\+\s+\(\w+\s+\*\s+0x([0-9A-Fa-f]+)\)\s*\)\s*$"
)
_BM_RE = re.compile(r"^\s*#define\s+(FILTER_CTRL__FILTER_CONFIG__\w+_bm)\s+(0x[0-9A-Fa-f]+)\s*$")
_BP_RE = re.compile(r"^\s*#define\s+(FILTER_CTRL__FILTER_CONFIG__\w+_bp)\s+(\d+)\s*$")
_RESET_RE = re.compile(
    r"^\s*#define\s+(FILTER_CTRL__FILTER_CONFIG__\w+_reset)\s+(0x[0-9A-Fa-f]+|\d+)\s*$"
)


@lru_cache(maxsize=1)
def _smc_addr_table() -> dict[str, int]:
    text = _SMC_ADDR_H.read_text(encoding="utf-8")
    out: dict[str, int] = {}
    for line in text.splitlines():
        m = _DEFINE_RE.match(line)
        if m:
            out[m.group(1)] = int(m.group(2), 0)
    if not out:
        raise RuntimeError(f"no SMC_TOP_* defines parsed from {_SMC_ADDR_H}")
    return out


@lru_cache(maxsize=1)
def _smc_indexed_table() -> dict[str, tuple[int, int]]:
    """Return {BASE_ADDR_macro: (base, stride)} from smc_addr.h."""
    text = _SMC_ADDR_H.read_text(encoding="utf-8")
    out: dict[str, tuple[int, int]] = {}
    for line in text.splitlines():
        m = _INDEXED_RE.match(line)
        if m:
            out[m.group(1)] = (int(m.group(2), 16), int(m.group(3), 16))
    if not out:
        raise RuntimeError(f"no indexed SMC_TOP_* macros parsed from {_SMC_ADDR_H}")
    return out


@lru_cache(maxsize=1)
def _filter_ctrl_field_table() -> dict[str, dict[str, int]]:
    """Parse filter_ctrl.h into {FIELD: {bm, bp, reset}}."""
    text = _FILTER_CTRL_H.read_text(encoding="utf-8")
    out: dict[str, dict[str, int]] = {}
    for line in text.splitlines():
        for kind, rx in (
            ("bm", _BM_RE),
            ("bp", _BP_RE),
            ("reset", _RESET_RE),
        ):
            m = rx.match(line)
            if not m:
                continue
            full = m.group(1)
            # FILTER_CTRL__FILTER_CONFIG__ALLOW_NS_bm → ALLOW_NS
            core = full.removeprefix("FILTER_CTRL__FILTER_CONFIG__")
            field, _, _suffix = core.rpartition("_")
            out.setdefault(field, {})[kind] = int(m.group(2), 0)
    if not out:
        raise RuntimeError(f"no FILTER_CTRL fields parsed from {_FILTER_CTRL_H}")
    return out


def filter_ctrl_bm(symbol: str) -> int:
    """Return a ``FILTER_CTRL__FILTER_CONFIG__*_bm`` mask from ``filter_ctrl.h``."""
    if not symbol.endswith("_bm"):
        raise KeyError(f"expected *_bm symbol, got {symbol}")
    field = symbol.removeprefix("FILTER_CTRL__FILTER_CONFIG__").removesuffix("_bm")
    table = _filter_ctrl_field_table()
    try:
        return table[field]["bm"]
    except KeyError as exc:
        raise KeyError(f"{symbol} not in {_FILTER_CTRL_H}") from exc


def filter_ctrl_field_encode(field: str, value: int) -> int:
    """Encode ``value`` into a FILTER_CONFIG field using header bp/bm."""
    table = _filter_ctrl_field_table()
    try:
        meta = table[field]
        bp, bm = meta["bp"], meta["bm"]
    except KeyError as exc:
        raise KeyError(f"FILTER_CONFIG.{field} not in {_FILTER_CTRL_H}") from exc
    enc = (int(value) << bp) & bm
    return enc


def filter_ctrl_field_reset_encode(field: str) -> int:
    """Encode the PeakRDL reset value for ``field`` at its bit position."""
    table = _filter_ctrl_field_table()
    try:
        meta = table[field]
    except KeyError as exc:
        raise KeyError(f"FILTER_CONFIG.{field} not in {_FILTER_CTRL_H}") from exc
    return filter_ctrl_field_encode(field, meta["reset"])


@lru_cache(maxsize=1)
def _smc_window_table() -> dict[str, int]:
    windows = json.loads(_WINDOWS_JSON.read_text())["windows"]
    return {path: int(unit["size"], 16) for path, unit in windows.items()}


def smc_window_size(unit: str) -> int:
    """Byte size of the window the generated ``windows.json`` gives ``smc_top.<unit>``."""
    try:
        return _smc_window_table()[f"smc_top.{unit}"]
    except KeyError as exc:
        raise KeyError(f"smc_top.{unit} not in {_WINDOWS_JSON}") from exc


def smc_addr(symbol: str) -> int:
    """Return address for a ``SMC_TOP_*`` symbol from ``smc_addr.h``."""
    table = _smc_addr_table()
    try:
        return table[symbol]
    except KeyError as exc:
        raise KeyError(f"{symbol} not in {_SMC_ADDR_H}") from exc


@lru_cache(maxsize=8)
def _c_header_u32_table(path: Path) -> dict[str, int]:
    text = path.read_text(encoding="utf-8")
    out: dict[str, int] = {}
    for line in text.splitlines():
        m = _ANY_DEFINE_RE.match(line)
        if m:
            out[m.group(1)] = int(m.group(2), 0)
    if not out:
        raise RuntimeError(f"no #define constants parsed from {path}")
    return out


def c_header_u32(path: Path, symbol: str) -> int:
    """Return an integer ``#define`` from a PeakRDL-generated C header."""
    table = _c_header_u32_table(path)
    try:
        return table[symbol]
    except KeyError as exc:
        raise KeyError(f"{symbol} not in {path}") from exc


def cpu_ctrl_bm(symbol: str) -> int:
    """Return a ``CPU_CTRL__*_bm`` mask from ``cpu_ctrl.h``."""
    return c_header_u32(_CPU_CTRL_H, symbol)


def system_timer_octs_bm(symbol: str) -> int:
    """Return a ``SYSTEM_TIMER_OCTS__*_bm`` mask from ``system_timer_octs.h``."""
    return c_header_u32(_SYSTEM_TIMER_OCTS_H, symbol)


def system_timer_octs_reg_reset(reg: str) -> int:
    """Return the reset word of an OCTS register from every field ``system_timer_octs.h`` lists.

    Each ``SYSTEM_TIMER_OCTS__<reg>__<field>_reset`` value is shifted by its ``_bp``, so a field
    the RDL adds later is part of the expected word without a change here.
    """
    table = _c_header_u32_table(_SYSTEM_TIMER_OCTS_H)
    prefix = f"SYSTEM_TIMER_OCTS__{reg}__"
    fields = sorted(
        name[len(prefix) : -len("_reset")]
        for name in table
        if name.startswith(prefix) and name.endswith("_reset")
    )
    if not fields:
        raise KeyError(f"no {prefix}*_reset fields in {_SYSTEM_TIMER_OCTS_H}")
    return sum(table[f"{prefix}{f}_reset"] << table[f"{prefix}{f}_bp"] for f in fields)


def wdt_bm(symbol: str) -> int:
    """Return a ``WDT__*_bm`` mask from ``wdt.h``."""
    return c_header_u32(_WDT_H, symbol)


def wdt_u32(symbol: str) -> int:
    """Return a ``WDT__*`` integer ``#define`` from ``wdt.h``."""
    return c_header_u32(_WDT_H, symbol)


def reset_unit_u32(symbol: str) -> int:
    """Return a ``RESET_UNIT__*`` integer ``#define`` from ``reset_unit.h``."""
    return c_header_u32(_RESET_UNIT_H, symbol)


def mailbox_u32(symbol: str) -> int:
    """Return an ``AXIL_MAILBOX__*`` integer ``#define`` from ``axil_mailbox.h``."""
    return c_header_u32(_AXIL_MAILBOX_H, symbol)


def cla_u32(symbol: str) -> int:
    """Return a ``DFD_CLA__*`` integer ``#define`` from ``smc_cla.h``."""
    return c_header_u32(_SMC_CLA_H, symbol)


def dfx_ctrl_status_u32(symbol: str) -> int:
    """Return a ``DFX_CTRL_STATUS__*`` integer ``#define`` from ``dfx_ctrl_status.h``."""
    return c_header_u32(_DFX_CTRL_STATUS_H, symbol)


# Any address define: #define NAME_BASE_ADDR[(idx_a, idx_b)] (0xBASE[ + (idx_a * 0xSTRIDE)...])
_ANY_BASE_RE = re.compile(
    r"^\s*#define\s+(SMC_TOP_\w+)_BASE_ADDR(?:\(([\w\s,]+)\))?\s+"
    r"\(?\s*(0x[0-9A-Fa-f]+)((?:\s*\+\s*\(\w+\s*\*\s*0x[0-9A-Fa-f]+\))*)\s*\)?\s*$"
)
_STRIDE_TERM_RE = re.compile(r"\((\w+)\s*\*\s*(0x[0-9A-Fa-f]+)\)")


@lru_cache(maxsize=1)
def smc_register_addrs() -> dict[str, int]:
    """Return {name: address} for every register instance in ``smc_addr.h``.

    The generated header gives every block (addrmap, regfile, array of blocks) a ``*_SIZE``
    define beside its ``*_BASE_ADDR``; a register has no ``*_SIZE``. A register array, and a
    register inside an array of blocks, has a ``*_BASE_ADDR(idx, ...)`` macro with one stride
    term per index; each index runs over the ``*_NUM`` of the define that introduced it as its
    own last index. Every element is returned, named ``SYMBOL[i, ...]``.
    """
    text = _SMC_ADDR_H.read_text(encoding="utf-8")
    table = _smc_addr_table()
    parsed: list[tuple[str, list[str], int, list[int]]] = []
    for line in text.splitlines():
        m = _ANY_BASE_RE.match(line)
        if not m:
            continue
        idx_names = [n.strip() for n in m.group(2).split(",")] if m.group(2) else []
        terms = _STRIDE_TERM_RE.findall(m.group(4))
        if [name for name, _ in terms] != idx_names:
            raise RuntimeError(f"unexpected index terms in {_SMC_ADDR_H}: {line.strip()}")
        parsed.append(
            (m.group(1), idx_names, int(m.group(3), 16), [int(st, 16) for _, st in terms])
        )
    # Count of each index, keyed by (stem that introduced it, index name).
    counts: dict[tuple[str, str], int] = {}
    for stem, idx_names, _, _ in parsed:
        if idx_names:
            num = table.get(f"{stem}_NUM")
            if num is None:
                raise RuntimeError(f"{stem}_NUM missing from {_SMC_ADDR_H}")
            counts[(stem, idx_names[-1])] = num
    out: dict[str, int] = {}
    for stem, idx_names, base, strides in parsed:
        if f"{stem}_SIZE" in table:
            continue
        ranges = []
        for name in idx_names:
            owners = [
                s for (s, n) in counts if n == name and (stem == s or stem.startswith(s + "_"))
            ]
            if not owners:
                raise RuntimeError(f"no *_NUM introduces index {name} of {stem}")
            ranges.append(range(counts[(max(owners, key=len), name)]))
        for combo in itertools.product(*ranges):
            addr = base + sum(i * st for i, st in zip(combo, strides))
            label = f"{stem}_BASE_ADDR" + (f"[{', '.join(map(str, combo))}]" if combo else "")
            out[label] = addr
    if not out:
        raise RuntimeError(f"no registers parsed from {_SMC_ADDR_H}")
    return out


def smc_indexed_addr(symbol: str, idx: int = 0) -> int:
    """Return ``BASE + idx*STRIDE`` for an indexed ``SMC_TOP_*_BASE_ADDR`` macro."""
    table = _smc_indexed_table()
    try:
        base, stride = table[symbol]
    except KeyError as exc:
        raise KeyError(f"{symbol} not an indexed macro in {_SMC_ADDR_H}") from exc
    return base + int(idx) * stride


def smc_indexed_stride(symbol: str) -> int:
    """Return stride for an indexed ``SMC_TOP_*_BASE_ADDR`` macro."""
    table = _smc_indexed_table()
    try:
        return table[symbol][1]
    except KeyError as exc:
        raise KeyError(f"{symbol} not an indexed macro in {_SMC_ADDR_H}") from exc


# Canonical smoke probe: CHIP_CONFIG.VERSION_LO
SMC_CHIP_CONFIG_VERSION_LO = smc_addr("SMC_TOP_SMC_MISC_WRAP_CHIP_CONFIG_VERSION_LO_BASE_ADDR")
SMC_CHIP_CONFIG_VERSION_LO_RESET = c_header_u32(
    _CHIP_CONFIG_H, "CHIP_CONFIG__VERSION_LO__VERSION_LO_reset"
)
SMC_CHIP_CONFIG_VERSION_HI_RESET = c_header_u32(
    _CHIP_CONFIG_H, "CHIP_CONFIG__VERSION_HI__VERSION_HI_reset"
)
SMC_CHIP_CONFIG_CHIPLET_TYPE = smc_addr("SMC_TOP_SMC_MISC_WRAP_CHIP_CONFIG_CHIPLET_TYPE_BASE_ADDR")


_UNIT_PAGE = 0x1000


def _smc_mapped_pages() -> set[int]:
    """Every 4 KiB page that a ``SMC_TOP_*`` address or aperture of smc_addr.h touches.

    The pages of a unit run from its base address over its decoded extent (the
    ``_SIZE`` of the same name); a base address with no extent is assumed to
    occupy one page.
    ``SMC_TOP_BASE_ADDR`` and ``SMC_TOP_SIZE`` span the whole map, not a unit,
    and are left out.
    """
    table = _smc_addr_table()
    pages: set[int] = set()
    for name, base in table.items():
        if not name.endswith("_BASE_ADDR") or name == "SMC_TOP_BASE_ADDR":
            continue
        size = table.get(name[: -len("_BASE_ADDR")] + "_SIZE", 1)
        pages.update(range(base & ~(_UNIT_PAGE - 1), base + max(size, 1), _UNIT_PAGE))
    for base, _stride in _smc_indexed_table().values():
        pages.add(base & ~(_UNIT_PAGE - 1))
    return pages


def smc_local_xbar_unmapped_gap() -> int:
    """Lowest 4 KiB page above the cluster watchdog page that no SMC unit claims.

    The SMC component address map gives each unit one 4 KiB page, and "An
    address between unit apertures reaches no unit" (``hw/sys/smc/doc/memmap.adoc``).
    The page returned (``0xC0008000``) sits between the eFuse page and the
    telemetry page and is touched by no base address or aperture of the
    generated map.
    """
    pages = _smc_mapped_pages()
    first = smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_BASE_ADDR")
    last = smc_addr("SMC_TOP_SMC_MISC_WRAP_BASE_ADDR")
    for gap in range(first + _UNIT_PAGE, last, _UNIT_PAGE):
        if gap not in pages:
            return gap
    raise RuntimeError(
        f"no unclaimed 4 KiB page between 0x{first:08x} and 0x{last:08x} in {_SMC_ADDR_H}"
    )


SMC_LOCAL_XBAR_UNMAPPED_GAP = smc_local_xbar_unmapped_gap()

# Inbound filter instance 0 (authoritative indexed map).
INBOUND_FILTER_CONFIG_SYM = (
    "SMC_TOP_SMC_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_FILTER_CONFIG_BASE_ADDR"
)
INBOUND_FILTER_START_SYM = "SMC_TOP_SMC_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_START_ADDR_BASE_ADDR"
INBOUND_FILTER_END_SYM = "SMC_TOP_SMC_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_END_ADDR_BASE_ADDR"
OUTBOUND_FILTER_CONFIG_SYM = (
    "SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_FILTER_CONFIG_BASE_ADDR"
)
OUTBOUND_FILTER_START_SYM = "SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_START_ADDR_BASE_ADDR"
OUTBOUND_FILTER_END_SYM = "SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_END_ADDR_BASE_ADDR"

INBOUND0_FILTER_CONFIG = smc_indexed_addr(INBOUND_FILTER_CONFIG_SYM, 0)
INBOUND0_START = smc_indexed_addr(INBOUND_FILTER_START_SYM, 0)
INBOUND0_END = smc_indexed_addr(INBOUND_FILTER_END_SYM, 0)
OUTBOUND0_FILTER_CONFIG = smc_indexed_addr(OUTBOUND_FILTER_CONFIG_SYM, 0)
OUTBOUND0_START = smc_indexed_addr(OUTBOUND_FILTER_START_SYM, 0)
OUTBOUND0_END = smc_indexed_addr(OUTBOUND_FILTER_END_SYM, 0)
INBOUND_FILTER_INST_STRIDE = smc_indexed_stride(INBOUND_FILTER_CONFIG_SYM)
