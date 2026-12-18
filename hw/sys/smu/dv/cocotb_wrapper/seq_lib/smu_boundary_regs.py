# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Register-map and JTAG-chain constants for the wrapper boundary leaves.

The generated headers these leaves read are per-IP, and the STAP chain order
below is the SEP=1 wrapper's.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from seq_lib.smu_addr_map import c_header_u32
from seq_lib.smu_jtag_helpers import PTAP_3DCR_WIDTH, STAP_3DCR_WIDTH, stap_3dcr_payload

_REPO_ROOT = Path(__file__).resolve().parents[6]
_SMC_ADDR_H = _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "smc_addr.h"
_SMC_BASE_CONFIG_H = (
    _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "smc_base_config.h"
)
_DFX_CTRL_STATUS_H = (
    _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "dfx_ctrl_status.h"
)
_NDM_RESET_H = _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "ndm_reset.h"
_CPU_CTRL_H = _REPO_ROOT / "hw" / "sys" / "smc" / "regs" / "gen" / "c" / "blocks" / "cpu_ctrl.h"
_TELEMETRY_RECEIVER_H = (
    _REPO_ROOT / "hw" / "ip" / "telemetry_receiver" / "regs" / "gen" / "c" / "telemetry_receiver.h"
)
_GPIO_INTF_H = _REPO_ROOT / "hw" / "ip" / "gpio" / "regs" / "gen" / "c" / "gpio_intf.h"
_I2C_H = _REPO_ROOT / "hw" / "ip" / "i2c" / "regs" / "gen" / "c" / "i2c.h"
_OCA_I3C_WRAP_H = (
    _REPO_ROOT / "hw" / "ip" / "i3ccore_wrap" / "regs" / "gen" / "c" / "oca_i3c_wrap.h"
)
_UART_MAIN_C = _REPO_ROOT / "hw" / "ip" / "uart" / "uart_16550" / "regs" / "gen" / "c"
_UART_MAIN_RDL = _REPO_ROOT / "hw" / "ip" / "uart" / "uart_16550" / "regs" / "uart_16550_main.rdl"
_CROSS_TRIGGER_C = (
    _REPO_ROOT / "hw" / "ip" / "cross_trigger" / "cross_trigger_port" / "regs" / "gen" / "c",
    _REPO_ROOT / "hw" / "ip" / "cross_trigger" / "cross_trigger_matrix" / "regs" / "gen" / "c",
)
_CROSS_TRIGGER_NETWORK_ADDR_H = (
    _REPO_ROOT
    / "hw"
    / "ip"
    / "cross_trigger"
    / "cross_trigger_network"
    / "regs"
    / "gen"
    / "c"
    / "cross_trigger_network_addr.h"
)

_HEX_DEFINE_RE = re.compile(r"^#define\s+(\w+)\s+(0x[0-9A-Fa-f]+)\s*$", re.M)
# One-index: #define NAME(i) (0xBASE + (i * 0xSTRIDE) )
_INDEXED1_RE = re.compile(
    r"^\s*#define\s+(\w+_BASE_ADDR)\(\w+\)\s+"
    r"\(0x([0-9A-Fa-f]+)\s+\+\s+\(\w+\s+\*\s+0x([0-9A-Fa-f]+)\)\s*\)\s*$"
)
# One IIR.INTERRUPT_ID description line: * `0x1` - Transmitter Holding Register Empty Interrupt (priority 4)
_IIR_ID_RE = re.compile(r"`(0x[0-9A-Fa-f]+)`\s*-\s*(.+?)\s+Interrupt\b")
# Two-index: #define NAME(i, j) (0xBASE + (i * 0xS1) + (j * 0xS2))
_INDEXED2_RE = re.compile(
    r"^\s*#define\s+(SMC_TOP_\w+_BASE_ADDR)\(\w+,\s*\w+\)\s+"
    r"\(0x([0-9A-Fa-f]+)\s+\+\s+\(\w+\s+\*\s+0x([0-9A-Fa-f]+)\)"
    r"\s+\+\s+\(\w+\s+\*\s+0x([0-9A-Fa-f]+)\)\s*\)\s*$"
)


# One outbound mailbox instance: #define SMC_TOP_SMC_MAILBOX_OUTBOUND_MAILBOX_<n>_BASE_ADDR
_MBX_INSTANCE_RE = re.compile(
    r"^\s*#define\s+SMC_TOP_SMC_MAILBOX_OUTBOUND_MAILBOX_(\d+)_BASE_ADDR\s"
)


@lru_cache(maxsize=1)
def smc_outbound_mailbox_count() -> int:
    """Number of outbound mailbox instances ``smc_addr.h`` enumerates."""
    found = set()
    for line in _SMC_ADDR_H.read_text(encoding="utf-8").splitlines():
        m = _MBX_INSTANCE_RE.match(line)
        if m:
            found.add(int(m.group(1)))
    if sorted(found) != list(range(len(found))) or not found:
        raise RuntimeError(
            f"outbound mailbox instances are not a contiguous 0..N-1 set in {_SMC_ADDR_H}: "
            f"{sorted(found)}"
        )
    return len(found)


def smc_base_config_u32(symbol: str) -> int:
    """Return an ``SMC_BASE_CONFIG__*`` integer ``#define``."""
    return c_header_u32(_SMC_BASE_CONFIG_H, symbol)


def dfx_ctrl_status_u32(symbol: str) -> int:
    """Return a ``DFX_CTRL_STATUS__*`` integer ``#define``."""
    return c_header_u32(_DFX_CTRL_STATUS_H, symbol)


def ndm_reset_u32(symbol: str) -> int:
    """Return an ``NDM_RESET__*`` integer ``#define``."""
    return c_header_u32(_NDM_RESET_H, symbol)


def cpu_ctrl_u32(symbol: str) -> int:
    """Return a ``CPU_CTRL__*`` integer ``#define``."""
    return c_header_u32(_CPU_CTRL_H, symbol)


def telemetry_receiver_u32(symbol: str) -> int:
    """Return a ``TELEMETRY_RECEIVER__*`` integer ``#define``."""
    return c_header_u32(_TELEMETRY_RECEIVER_H, symbol)


def gpio_intf_u32(symbol: str) -> int:
    """Return a ``GPIO_INTF__*`` integer ``#define``."""
    return c_header_u32(_GPIO_INTF_H, symbol)


def i2c_u32(symbol: str) -> int:
    """Return an ``I2C__*`` integer ``#define``."""
    return c_header_u32(_I2C_H, symbol)


@lru_cache(maxsize=8)
def oca_i3c_wrap_bm(reg_field: str) -> int:
    """Return the ``<REG>__<FIELD>_bm`` mask of the I3C core's PIO registers.

    The generated names carry the register block's parameter string, so the
    define is found by its suffix, which must match exactly one of them.
    """
    suffix = f"__{reg_field}_bm"
    text = _OCA_I3C_WRAP_H.read_text(encoding="utf-8")
    found = [int(value, 0) for name, value in _HEX_DEFINE_RE.findall(text) if name.endswith(suffix)]
    if len(found) != 1:
        raise KeyError(f"{len(found)} defines end in {suffix} in {_OCA_I3C_WRAP_H}, expected one")
    return found[0]


def uart_main_u32(symbol: str) -> int:
    """Return a ``UART_16550_MAIN*`` integer ``#define`` from its two headers."""
    for name in ("uart_16550_main.h", "uart_16550_main_addr.h"):
        try:
            return c_header_u32(_UART_MAIN_C / name, symbol)
        except KeyError:
            continue
    raise KeyError(f"{symbol} not in {_UART_MAIN_C}")


@lru_cache(maxsize=1)
def _uart_iir_interrupt_ids() -> dict[str, int]:
    """Map every source the IIR.INTERRUPT_ID field description names to its code."""
    text = _UART_MAIN_RDL.read_text(encoding="utf-8")
    m = re.search(r'desc\s*=\s*"Interrupt ID:(.*?)"\s*;\s*\}\s*INTERRUPT_ID\[', text, re.S)
    if m is None:
        raise RuntimeError(f"no IIR.INTERRUPT_ID description in {_UART_MAIN_RDL}")
    out = {name: int(code, 0) for code, name in _IIR_ID_RE.findall(m.group(1))}
    if not out:
        raise RuntimeError(f"no interrupt codes parsed from IIR.INTERRUPT_ID in {_UART_MAIN_RDL}")
    return out


def uart_iir_interrupt_id(source: str) -> int:
    """Return the ``IIR.INTERRUPT_ID`` code ``uart_16550_main.rdl`` assigns to ``source``."""
    table = _uart_iir_interrupt_ids()
    try:
        return table[source]
    except KeyError as exc:
        raise KeyError(f"{source!r} not an IIR.INTERRUPT_ID source in {_UART_MAIN_RDL}") from exc


def cross_trigger_u32(symbol: str) -> int:
    """Return a cross-trigger port or matrix ``#define`` from its headers."""
    paths = [
        _CROSS_TRIGGER_C[0] / "cross_trigger_port.h",
        _CROSS_TRIGGER_C[0] / "cross_trigger_port_addr.h",
        _CROSS_TRIGGER_C[1] / "cross_trigger_matrix.h",
        _CROSS_TRIGGER_C[1] / "cross_trigger_matrix_addr.h",
    ]
    for path in paths:
        try:
            return c_header_u32(path, symbol)
        except KeyError:
            continue
    raise KeyError(f"{symbol} not in any of {[str(p) for p in paths]}")


def cross_trigger_network_u32(symbol: str) -> int:
    """Return a ``CROSS_TRIGGER_NETWORK_*`` integer ``#define``."""
    return c_header_u32(_CROSS_TRIGGER_NETWORK_ADDR_H, symbol)


@lru_cache(maxsize=1)
def _cross_trigger_network_indexed_table() -> dict[str, tuple[int, int]]:
    text = _CROSS_TRIGGER_NETWORK_ADDR_H.read_text(encoding="utf-8")
    out: dict[str, tuple[int, int]] = {}
    for line in text.splitlines():
        m = _INDEXED1_RE.match(line)
        if m:
            out[m.group(1)] = (int(m.group(2), 16), int(m.group(3), 16))
    if not out:
        raise RuntimeError(f"no one-index macros parsed from {_CROSS_TRIGGER_NETWORK_ADDR_H}")
    return out


def cross_trigger_network_indexed_addr(symbol: str, idx: int = 0) -> int:
    """Return ``BASE + idx*STRIDE`` for a one-index ``CROSS_TRIGGER_NETWORK_*`` macro."""
    table = _cross_trigger_network_indexed_table()
    try:
        base, stride = table[symbol]
    except KeyError as exc:
        raise KeyError(
            f"{symbol} not a one-index macro in {_CROSS_TRIGGER_NETWORK_ADDR_H}"
        ) from exc
    return base + int(idx) * stride


@lru_cache(maxsize=1)
def _smc_indexed2_table() -> dict[str, tuple[int, int, int]]:
    text = _SMC_ADDR_H.read_text(encoding="utf-8")
    out: dict[str, tuple[int, int, int]] = {}
    for line in text.splitlines():
        m = _INDEXED2_RE.match(line)
        if m:
            out[m.group(1)] = (int(m.group(2), 16), int(m.group(3), 16), int(m.group(4), 16))
    if not out:
        raise RuntimeError(f"no two-index SMC_TOP_* macros parsed from {_SMC_ADDR_H}")
    return out


def smc_indexed2_addr(symbol: str, outer: int = 0, inner: int = 0) -> int:
    """Return ``BASE + outer*S1 + inner*S2`` for a two-index ``SMC_TOP_*`` macro."""
    table = _smc_indexed2_table()
    try:
        base, s_outer, s_inner = table[symbol]
    except KeyError as exc:
        raise KeyError(f"{symbol} not a two-index macro in {_SMC_ADDR_H}") from exc
    return base + int(outer) * s_outer + int(inner) * s_inner


# STAP secondary scan path, TDI first: I/O STAP, SMC debug STAP, SEP debug
# STAP, extra STAPs (hw/sys/dtp/doc/jtag.adoc "STAP Secondary Scan Path";
# Integrator Guide smu.adoc "STAP Scan Chain Topology"). The SMU parameter
# table there sets JTAG_STAP_IO_ENABLE=1, JTAG_SMC_DBG_ENABLE=1 and
# JTAG_NUM_EXTRA_STAPS=1, and SEP=1 enables the SEP debug STAP.
SMU_SEP_STAP_ORDER = ("io", "smc", "sep", "extra0")


def stap_sib_pattern(name: str, enabled: int = 1, order: tuple[str, ...] = ()) -> int:
    """SIB open/close bit for ``name`` in the given chain order."""
    chain = order or SMU_SEP_STAP_ORDER
    return (enabled & 0x1) << (len(chain) - 1 - chain.index(name))


def stap_3dcr_scan_word(
    name: str,
    *,
    config_hold: int,
    stap_sel: int,
    tms_hold: int,
    sib_en: int = 0,
    order: tuple[str, ...] = (),
) -> tuple[int, int]:
    """The STAP chain segment of a TAP_3DCR scan while only ``name``'s SIB is open.

    The chain carries one SIB flop per STAP in chain order, TDI-nearest first,
    and an open SIB splices its STAP's 3-bit 3DCR (tms_hold, stap_sel,
    config_hold) TDI-side of that SIB (IEEE 1838 serial configuration; the DTP
    scan reference model's ``chain_layout``). ``sib_en`` is the value the
    target SIB latches at Update-DR: 0 closes it again.
    """
    chain = order or SMU_SEP_STAP_ORDER
    payload = stap_3dcr_payload(config_hold=config_hold, stap_sel=stap_sel, tms_hold=tms_hold)
    value = 0
    width = 0
    for stap in chain:
        if stap == name:
            value = (value << STAP_3DCR_WIDTH) | payload
            width += STAP_3DCR_WIDTH
            value = (value << 1) | (sib_en & 0x1)
        else:
            value <<= 1
        width += 1
    return value, width


def ptap_prefixed(
    stap_word: int, stap_width: int, *, config_hold: int = 1, select: int = 1
) -> tuple[int, int]:
    """Prefix the PTAP 3DCR bits so a TAP_3DCR DR shift keeps stap_select."""
    ptap = (config_hold & 0x1) | ((select & 0x1) << 1)
    return (ptap << stap_width) | (stap_word & ((1 << stap_width) - 1)), (
        PTAP_3DCR_WIDTH + stap_width
    )
