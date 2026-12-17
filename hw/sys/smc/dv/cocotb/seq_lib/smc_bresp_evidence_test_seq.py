# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Read and write responses of the SMC map's past-extent, hole and gap addresses over SEP_IN.

Spec sources: the generated memory_map.adoc component rows (ocah_past_extent_resp and
ocah_hole_resp of every unit), smc_memory_map.rdl ocah_gap_resp, and memmap.adoc "Single-Beat
Register Access" (register regions support single-beat transactions only), so every access is
one beat.

The OBS-BRESP table compares the read and write codes of every declared past-extent, hole and
gap address the port reaches at the reset REGION_SIZE with the declared codes, and the word a
refused 32-bit read returns with the declared word (CHK-OBS-BRESP-TABLE). The addresses of rows
above the reset REGION_SIZE are recorded beside their declaration and not compared.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import (
    _COMPONENT_ROWS,
    LOCAL_BASE_RESET,
    REGION_SIZE_RESET,
    generated_aperture_at,
    smc_addr,
    smc_indexed_addr,
)
from .smc_csr_seq_utils import SmcCsrSeq

_RESP_NAMES = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
_RESP_CODES = {v: k for k, v in _RESP_NAMES.items()}
WRITE_PATTERN = 0xA5A55A5A
WRITE_PATTERN64 = 0x5A5A_A5A5_A5A5_5A5A
FUSE_WAIT_BOUND_SMC_CYCLES = 200_000
AXI_TIMEOUT_NS = 50_000

_INTERNAL_XBAR = {
    "smc_base_config",
    "smc_alias_remap_wrap",
    "smc_mmode_remap_wrap",
    "smc_xvisor_remap_wrap",
    "smc_inbound_filter_ctrl_wrap",
    "smc_outbound_filter_ctrl_wrap",
    "smc_mailbox",
    "dfx_ctrl",
    "zeroer_ctrl",
}
_PERIPH_XBAR = {
    "smc_reset_unit",
    "smc_misc_wrap",
    "gpio_intf_wrap",
    "smc_avsbus_controller",
    "smc_i2c_wrap",
    "smc_uart_wrap",
    "smc_efuse_wrap",
    "smc_telemetry_receiver_wrap",
    "smc_system_timer_octs",
    "dtp_ctrl_reg",
    "smc_pwm",
    "oca_i3c_wrap",
    "smc_external",
}


def _unit_gaps() -> tuple[tuple[str, int, int, str], ...]:
    """First and last 8-byte word of every address range between unit apertures.

    Offsets are from LOCAL_BASE. A range counts when the inbound port reaches it at the
    reset REGION_SIZE and the generated memory map reserves it for no unit.
    """
    reach_end = LOCAL_BASE_RESET + REGION_SIZE_RESET
    rows = sorted(_COMPONENT_ROWS, key=lambda row: row["base"])
    gaps = []
    for below, above in zip(rows, rows[1:] + [{"base": reach_end}]):
        first = (below["end"] + 8) & ~0x7
        last = min(above["base"], reach_end) - 8
        if below["end"] >= reach_end or first > last:
            continue
        first -= LOCAL_BASE_RESET
        last -= LOCAL_BASE_RESET
        assert generated_aperture_at(first) is None and generated_aperture_at(last) is None
        gaps.append((f"gap_{first:X}", first, last, "local"))
    return tuple(gaps)


_UNIT_GAPS = _unit_gaps()
assert len(_UNIT_GAPS) >= 4, f"only {len(_UNIT_GAPS)} ranges between unit apertures"


def _off(symbol: str, idx: int | None = None) -> int:
    addr = smc_addr(symbol) if idx is None else smc_indexed_addr(symbol, idx)
    return addr - LOCAL_BASE_RESET


def _subblock_points() -> tuple[tuple[str, str, str, int, int], ...]:
    """(unit, hole row, point, offset32, offset64) inside wrapper pages, from ``smc_addr.h``.

    A point past a sub-block's registers and inside its window takes the wrapper's
    ``past sub-block registers`` row; a point in no sub-block's window takes its
    ``between sub-blocks`` row.
    """
    past = "past sub-block registers"
    points = []

    def span(unit: str, kind: str, name: str, first: int, end: int) -> None:
        points.append((unit, kind, f"{name}_FIRST", (first + 3) & ~0x3, (first + 7) & ~0x7))
        points.append((unit, kind, f"{name}_LAST", end - 4, end - 8))

    misc = "SMC_TOP_SMC_MISC_WRAP_"
    subs = ("SCRATCH_COLD", "SCRATCH_COLD_WARM", "CHIP_CONFIG", "NDM_RESET")
    for sub, nxt in zip(subs, subs[1:]):
        first = _off(f"{misc}{sub}_BASE_ADDR") + smc_addr(f"{misc}{sub}_SIZE")
        span("smc_misc_wrap", past, f"PAST_{sub}", first, _off(f"{misc}{nxt}_BASE_ADDR"))
    i2c = "SMC_TOP_SMC_I2C_WRAP_"
    i2c_num = smc_addr(f"{i2c}I2C_NUM")
    stride = smc_addr(f"{i2c}I2C_STRIDE")
    for idx in (0, i2c_num - 1):
        base = _off(f"{i2c}I2C_BASE_ADDR", idx)
        span(
            "smc_i2c_wrap", past, f"PAST_I2C{idx}", base + smc_addr(f"{i2c}I2C_SIZE"), base + stride
        )
    span(
        "smc_i2c_wrap",
        "between sub-blocks",
        "GAP_I2C_CTRL",
        _off(f"{i2c}I2C_BASE_ADDR", 0) + smc_addr(f"{i2c}I2C_TOTAL_SIZE"),
        _off(f"{i2c}I2C_CTRL_REGS_BASE_ADDR"),
    )
    uart = "SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_"
    uart_stride = smc_addr(f"{uart}STRIDE")
    w0 = _off(f"{uart}BASE_ADDR", 0)
    ctrl_end = _off(f"{uart}UART_LOG_ENGINE_CTRL_BASE_ADDR", 0) + smc_addr(
        f"{uart}UART_LOG_ENGINE_CTRL_SIZE"
    )
    span("smc_uart_wrap", past, "W0_PAST_CTRL", ctrl_end, _off(f"{uart}UART_BASE_ADDR", 0))
    span(
        "smc_uart_wrap",
        past,
        "W0_PAST_UART",
        _off(f"{uart}UART_BASE_ADDR", 0) + smc_addr(f"{uart}UART_SIZE"),
        _off(f"{uart}LOG_ENGINE_BASE_ADDR", 0),
    )
    span(
        "smc_uart_wrap",
        past,
        "W0_PAST_LOG_ENGINE",
        _off(f"{uart}LOG_ENGINE_BASE_ADDR", 0) + smc_addr(f"{uart}LOG_ENGINE_SIZE"),
        w0 + uart_stride,
    )
    last = smc_addr(f"{uart}NUM") - 1
    top = _off(f"{uart}BASE_ADDR", last) + uart_stride
    points.append(("smc_uart_wrap", past, f"W{last}_TOP", top - 4, top - 8))
    mbox = "SMC_TOP_SMC_MAILBOX_"
    span(
        "smc_mailbox",
        past,
        "PAST_OUT0",
        _off(f"{mbox}OUTBOUND_MAILBOX_0_BASE_ADDR") + smc_addr(f"{mbox}OUTBOUND_MAILBOX_0_SIZE"),
        _off(f"{mbox}INBOUND_MAILBOX_0_BASE_ADDR"),
    )
    for unit, _kind, point, off32, off64 in points:
        for off in (off32, off64):
            assert generated_aperture_at(off) == _row(unit)["label"], (
                f"{unit} {point}: offset {off:#x} lies outside the unit's aperture"
            )
    return tuple(points)


_CHECKERS = (
    "CHK-OBS-BRESP-TABLE",
    "CHK-TIMEOUT-PATHS",
)


def _rname(code) -> str:
    return _RESP_NAMES.get(code, str(code))


def _rdl_gap_resp() -> dict:
    """``ocah_gap_resp`` of the SMC memory-map annotations as the generated map's response dict shape."""
    text = (
        Path(__file__).resolve().parents[3] / "regs" / "include" / "smc_memory_map.rdl"
    ).read_text()
    for name, value in re.findall(r"^`define (\w+) (.+)$", text, re.M):
        text = text.replace(f"`{name}", value)
    m = re.search(
        r"ocah_gap_resp\s*=\s*ocah_resp'\{rresp:\s*ocah_resp_e::(\w+),\s*"
        r"rdata:\s*(0x[0-9A-Fa-f]+),\s*bresp:\s*ocah_resp_e::(\w+)\}",
        text,
    )
    assert m, "ocah_gap_resp not found in smc_memory_map.rdl"
    return {"rresp": m.group(1), "rdata": int(m.group(2), 16), "bresp": m.group(3)}


def _row(unit: str) -> dict:
    for row in _COMPONENT_ROWS:
        if row["key"].rsplit(":", 1)[-1] == unit:
            return row
    raise KeyError(unit)


def _hole(unit: str, kind: str) -> dict:
    for name, resp in _row(unit)["hole_responses"]:
        if name == kind:
            return resp
    raise KeyError(f"{unit}: no '{kind}' hole row")


_SUBBLOCK_GAPS = _subblock_points()
# Rows whose past-extent response the SMC does not give: the probe table leaves them out.
_PAST_ANSWERED_ELSEWHERE = tuple(
    row["key"].rsplit(":", 1)[-1]
    for row in _COMPONENT_ROWS
    if row["past_response"] is not None
    and row["past_response"]["bresp"] not in ("SLVERR", "DECERR")
)
assert _PAST_ANSWERED_ELSEWHERE == ("dtp_ctrl_reg", "smc_external"), (
    f"rows without an SMC past response: {_PAST_ANSWERED_ELSEWHERE}"
)


def _xbar(unit: str) -> str:
    if unit in _INTERNAL_XBAR:
        return "internal"
    if unit in _PERIPH_XBAR:
        return "periph"
    return "local"


_GATED_NOTE = "region_gated_at_reset"


class _Probe:
    def __init__(self, unit, point, addr, width, resp, xbar, note=""):
        self.unit = unit
        self.point = point
        self.addr = addr
        self.width = width
        self.resp = resp
        self.xbar = xbar
        self.note = note or "-"


def build_probes() -> list[_Probe]:
    probes: list[_Probe] = []
    reach_end = LOCAL_BASE_RESET + REGION_SIZE_RESET
    for row in _COMPONENT_ROWS:
        unit = row["key"].rsplit(":", 1)[-1]
        xbar = _xbar(unit)
        note = _GATED_NOTE if row["base"] >= reach_end else ""
        past = row["past_response"]
        # A `Forwarded` or `Adopter-defined` row is answered outside the SMC
        # (doc/trm/src/memory_map.adoc, Decode Response Codes): it declares no SMC response.
        if past is not None and past["bresp"] in ("SLVERR", "DECERR"):
            first_past = row["base"] + row["occupied_size"]
            top = row["end"] & ~0x7
            probes.append(_Probe(unit, "PAST", first_past, 32, past, xbar, note))
            probes.append(_Probe(unit, "PAST", (first_past + 7) & ~0x7, 64, past, xbar, note))
            probes.append(_Probe(unit, "TOP", top, 32, past, xbar, note))
            probes.append(_Probe(unit, "TOP", top, 64, past, xbar, note))
        for kind, hole in row["hole_responses"]:
            if kind == "" and hole["bresp"] in ("SLVERR", "DECERR"):
                top = row["end"] & ~0x7
                probes.append(_Probe(unit, "HOLE_FIRST", row["base"], 32, hole, xbar, note))
                probes.append(_Probe(unit, "HOLE_FIRST", row["base"], 64, hole, xbar, note))
                probes.append(_Probe(unit, "HOLE_LAST", top, 32, hole, xbar, note))
                probes.append(_Probe(unit, "HOLE_LAST", top, 64, hole, xbar, note))
    for unit, kind, point, off32, off64 in _SUBBLOCK_GAPS:
        hole = _hole(unit, kind)
        probes.append(_Probe(unit, point, LOCAL_BASE_RESET + off32, 32, hole, _xbar(unit)))
        probes.append(_Probe(unit, point, LOCAL_BASE_RESET + off64, 64, hole, _xbar(unit)))
    gap = _rdl_gap_resp()
    for name, first, last, xbar in _UNIT_GAPS:
        for point, off in (("FIRST", first), ("LAST", last)):
            for width in (32, 64):
                probes.append(_Probe(name, point, LOCAL_BASE_RESET + off, width, gap, xbar))
    return probes


class smc_bresp_evidence_test_seq(SmcCsrSeq):
    """Read and write every declared past-extent, hole and gap address over SEP_IN and grade the codes."""

    def __init__(self, name: str = "smc_bresp_evidence_test_seq") -> None:
        super().__init__(name)
        self.chk_seen: set[str] = set()
        self.fuse_state = "not waited"
        self.obs_bresp = 0
        self.cmp_bresp = 0
        self.bresp_tally: Counter = Counter()

    def _log_chk(self, chk_id: str, text: str) -> None:
        cocotb.log.info("%s: %s", chk_id, text)
        self.chk_seen.add(chk_id)

    async def _rd(self, label: str, addr: int, width: int) -> tuple[int, int]:
        item = SmcSysAxiItem(f"rd_{label}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = width // 8
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None, f"{label} @ 0x{addr:08x}: no rresp recorded"
        mask = (1 << width) - 1
        return item.resp_code, item.rdata & mask

    async def _wr(self, label: str, addr: int, width: int, data: int) -> int:
        item = SmcSysAxiItem(f"wr_{label}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = width // 8
        item.wdata = data
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None, f"{label} @ 0x{addr:08x}: no bresp recorded"
        return item.resp_code

    async def _probe(self, p: _Probe) -> None:
        # A row above the reset REGION_SIZE is not reached by the port: its probes are
        # recorded beside the row's declaration and not compared with it.
        compared = p.note != _GATED_NOTE
        if not compared or "DECERR" in (p.resp["rresp"], p.resp["bresp"]):
            self.env.axi_monitor.expected_decerr_addrs.add(p.addr)
        label = f"{p.unit}_{p.point}_{p.width}"
        rresp, rdata = await self._rd(label, p.addr, p.width)
        pattern = WRITE_PATTERN if p.width == 32 else WRITE_PATTERN64
        bresp = await self._wr(label, p.addr, p.width, pattern)
        if compared:
            want = (_RESP_CODES[p.resp["rresp"]], _RESP_CODES[p.resp["bresp"]])
            assert (rresp, bresp) == want, (
                f"CHK-OBS-BRESP-TABLE FAIL: {label} @ 0x{p.addr:08x} answers rresp "
                f"{_rname(rresp)} bresp {_rname(bresp)}, the generated memory map declares "
                f"rresp {p.resp['rresp']} bresp {p.resp['bresp']}"
            )
            # A 32-bit refused read carries the declared word; a 64-bit one is recorded.
            if p.width == 32 and want[0] != _RESP_CODES["OKAY"]:
                assert rdata == p.resp["rdata"], (
                    f"CHK-OBS-BRESP-TABLE FAIL: {label} @ 0x{p.addr:08x} refused read returns "
                    f"0x{rdata:08x}, the generated memory map declares 0x{p.resp['rdata']:08x}"
                )
            self.cmp_bresp += 1
        self.obs_bresp += 1
        self.bresp_tally[_rname(bresp)] += 1
        cocotb.log.info(
            "OBS-BRESP unit=%s addr=0x%08x declared=%s observed=%s rresp_observed=%s "
            "rdata=0x%0*x width=%d point=%s xbar=%s rresp_declared=%s rdata_declared=0x%08x "
            "note=%s",
            p.unit,
            p.addr,
            p.resp["bresp"],
            _rname(bresp),
            _rname(rresp),
            p.width // 4,
            rdata,
            p.width,
            p.point,
            p.xbar,
            p.resp["rresp"],
            p.resp["rdata"],
            p.note,
        )

    async def body(self) -> None:
        await self.wait_fuse_sense_done(FUSE_WAIT_BOUND_SMC_CYCLES)
        dut = cocotb.top
        states = []
        for name in ("tb_fuse_sense_done", "tb_fuse_reset_n", "tb_rst_warm_smc_clk_n"):
            sig = getattr(dut, name)
            assert sig.value.is_resolvable, f"{name} is X/Z after the wait"
            states.append(f"{name}={int(sig.value)}")
        self.fuse_state = ",".join(states)

        probes = build_probes()
        for p in probes:
            await self._probe(p)
        assert self.obs_bresp == len(probes), (
            f"CHK-OBS-BRESP-TABLE FAIL: {self.obs_bresp} OBS-BRESP lines for {len(probes)} probes"
        )
        reachable = sum(1 for p in probes if p.note != _GATED_NOTE)
        assert self.cmp_bresp == reachable and reachable > 0, (
            f"CHK-OBS-BRESP-TABLE FAIL: {self.cmp_bresp} probes compared, {reachable} lie below "
            f"the reset REGION_SIZE"
        )
        self._log_chk(
            "CHK-OBS-BRESP-TABLE",
            f"{self.obs_bresp} OBS-BRESP lines recorded, one per probe, over SEP_IN at LOCAL_BASE "
            f"0x{LOCAL_BASE_RESET:08X} (REGION_SIZE reset 0x{REGION_SIZE_RESET:X}); observed "
            f"bresp tally {dict(self.bresp_tally)}; {self.cmp_bresp} probes answered the read "
            f"and write codes the generated memory map declares, the 32-bit refused reads with "
            f"the declared word; {self.obs_bresp - self.cmp_bresp} probes of rows above the "
            f"reset REGION_SIZE are recorded only",
        )
        self._log_chk(
            "CHK-TIMEOUT-PATHS",
            f"wait_fuse_sense_done sub-waits tb_fuse_sense_done, tb_fuse_reset_n, "
            f"tb_rst_warm_smc_clk_n each bounded {FUSE_WAIT_BOUND_SMC_CYCLES} clk_smc_i rises, "
            f"last observed {self.fuse_state}; {self.accesses} AXI accesses each bounded by the "
            f"driver timeout {AXI_TIMEOUT_NS} ns (allow_timeout False), all answered; no other "
            f"wait",
        )
