# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Write responses of the SMC map's past-extent, gap and split-burst addresses over SEP_IN.

Spec sources: memmap.adoc "Address Space Organization" (a write burst to a register unit is
split into single-beat writes; its response is the last beat's when that beat answers SLVERR
or DECERR, else SLVERR when an earlier beat answered an error, else OKAY), the generated
memory_map.adoc component rows (ocah_past_extent_resp and ocah_hole_resp of every unit) and
smc_memory_map.rdl ocah_gap_resp.

CHK-BURST-MERGE-RESP grades the merged response of two-beat INCR writes whose beat answers
are declared: the last beat past the last register of smc_cpu_ctrl and of smc_reset_unit (each
the generated row's past-extent code, answered by the block that owns the page), and a burst
inside scratch_cold. The beat answers are the per-beat RRESP of the same burst read and must equal
the declared codes. A WRAP burst whose first beat is the word past the last register of a unit
and whose last beat is that register is recorded (OBS-MERGE-WRAP) with its
single-beat codes, merged BRESP and whether the register took the burst's word, and is not
graded: memmap.adoc routes a burst by its start address and answers DECERR for every beat of
a burst that starts between unit apertures, and whether the word past a unit's last register
counts as between apertures is open with the document owner. The OBS-BRESP table
compares the read and write codes of every declared past-extent, hole and gap address the port
reaches at the reset REGION_SIZE with the declared codes (CHK-OBS-BRESP-TABLE), and the
OBS-BURST table records every other two-beat case beside the declared codes.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import (
    _COMPONENT_ROWS,
    LOCAL_BASE_RESET,
    REGION_SIZE_RESET,
    cpu_ctrl_u32,
    generated_aperture_at,
    generated_decoded_extent,
    generated_past_extent_resp,
    generated_unit_at,
    generated_window,
    smc_addr,
    smc_indexed_addr,
)
from .smc_axi_illegal_encoding_inject_test_seq import split_bresp
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_memmap_access_rules_test_seq import block_registers, low_half_last_unit
from .smc_reg_island_boundary_sweep_test_seq import REG_FIELDS
from .smc_sep_in_resp_sampler import SepInRespSampler

_RESP_NAMES = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
_RESP_CODES = {v: k for k, v in _RESP_NAMES.items()}
WRITE_PATTERN = 0xA5A55A5A
WRITE_PATTERN64 = 0x5A5A_A5A5_A5A5_5A5A
FUSE_WAIT_BOUND_SMC_CYCLES = 200_000
AXI_TIMEOUT_NS = 50_000
BURST_INCR = 1
BURST_WRAP = 2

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
    "CHK-OBS-BURST-TABLE",
    "CHK-BURST-MERGE-RESP",
    "CHK-BURST-LIVE-UNCHANGED",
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
_FORWARDED_PAST = tuple(
    row["key"].rsplit(":", 1)[-1]
    for row in _COMPONENT_ROWS
    if row["past_response"] is not None
    and row["past_response"]["bresp"] not in ("SLVERR", "DECERR")
)
assert _FORWARDED_PAST == ("dtp_ctrl_reg",), f"rows without an SMC past response: {_FORWARDED_PAST}"


def _xbar(unit: str) -> str:
    if unit in _INTERNAL_XBAR:
        return "internal"
    if unit in _PERIPH_XBAR:
        return "periph"
    return "local"


_GATED_NOTE = "region_gated_at_reset"


def _declares_decerr(addr: int) -> bool:
    """Whether the generated memory map gives DECERR to any undecoded word at ``addr``'s place.

    True between unit apertures (the fabric answers) and inside a unit whose past-extent or
    hole rows state DECERR.
    """
    off = addr - LOCAL_BASE_RESET
    if generated_aperture_at(off) is None:
        return True
    for row in _COMPONENT_ROWS:
        if row["base"] <= addr <= row["end"]:
            resps = [resp for _kind, resp in row["hole_responses"]]
            if row["past_response"] is not None:
                resps.append(row["past_response"])
            return any("DECERR" in (r["rresp"], r["bresp"]) for r in resps)
    return False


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
        # A `Forwarded` row is passed on undecoded and answered outside the SMC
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
    """Write every declared past-extent and gap address over SEP_IN and record the responses."""

    def __init__(self, name: str = "smc_bresp_evidence_test_seq") -> None:
        super().__init__(name)
        self.chk_seen: set[str] = set()
        self.fuse_state = "not waited"
        self.obs_bresp = 0
        self.cmp_bresp = 0
        self.obs_burst = 0
        self.bresp_tally: Counter = Counter()
        self.live_results: list[str] = []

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

    async def _wr(
        self, label: str, addr: int, width: int, data: int, beats: int = 1, burst: int = BURST_INCR
    ) -> int:
        item = SmcSysAxiItem(f"wr_{label}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = width // 8
        item.beats = beats
        item.burst = burst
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

    async def _burst(
        self,
        case: str,
        label: str,
        xbar: str,
        width: int,
        beat0: int,
        beat1: int,
        kinds: tuple[str | None, str | None],
        note: str = "-",
    ) -> None:
        """Two-beat INCR write from ``beat0`` (``beat0 + width/8`` is ``beat1``).

        ``kinds`` names each beat's word. ``None`` is a live register: the beat rewrites what it
        read, so the register keeps its value. ``"P"`` is scratch or decodes to no register: the
        beat writes the pattern and a scratch word is restored afterwards. ``"W"`` is a write-only
        push register: the beat writes the pattern and the word is neither read nor restored,
        since every write to it pushes one entry.
        """
        nbytes = width // 8
        assert beat1 == beat0 + nbytes, f"{label}: beats 0x{beat0:x}/0x{beat1:x} not adjacent"
        # A live register (kind None or "W") never answers DECERR; a word that decodes to no
        # register may, where the generated memory map states DECERR for its place.
        self.env.axi_monitor.expected_decerr_addrs.update(
            addr
            for addr, kind in zip((beat0, beat1), kinds)
            if kind == "P" and _declares_decerr(addr)
        )
        pattern = WRITE_PATTERN64 if width == 64 else WRITE_PATTERN
        mask = (1 << width) - 1
        before = []
        beat_words = []
        for i, (addr, kind) in enumerate(zip((beat0, beat1), kinds)):
            if kind == "W":
                before.append(None)
                beat_words.append(pattern)
                continue
            _, value = await self._rd(f"{label}_pre{i}", addr, width)
            before.append(value)
            beat_words.append(value if kind is None else pattern)
        singles = []
        for i, (addr, data) in enumerate(zip((beat0, beat1), beat_words)):
            singles.append(await self._wr(f"{label}_single{i}", addr, width, data))
        payload = (beat_words[0] & mask) | ((beat_words[1] & mask) << width)
        # The monitor keys a B beat on its AW address: a burst whose second beat may answer
        # DECERR carries that code at beat 0's address, for the burst only.
        allowed = self.env.axi_monitor.expected_decerr_addrs
        burst_only = beat1 in allowed and beat0 not in allowed
        if burst_only:
            allowed.add(beat0)
        bresp = await self._wr(f"{label}_burst", beat0, width, payload, beats=2)
        if burst_only:
            allowed.discard(beat0)
        self.obs_burst += 1
        cocotb.log.info(
            "OBS-BURST case=%s addr=0x%08x len=2 bresp=%s width=%d beat0=0x%08x:%s "
            "beat1=0x%08x:%s label=%s xbar=%s note=%s",
            case,
            beat0,
            _rname(bresp),
            width,
            beat0,
            _rname(singles[0]),
            beat1,
            _rname(singles[1]),
            label,
            xbar,
            note,
        )
        for i, (addr, kind, orig) in enumerate(zip((beat0, beat1), kinds, before)):
            if kind is None:
                _, after = await self._rd(f"{label}_post{i}", addr, width)
                assert after == orig, (
                    f"{label} beat{i} live word 0x{addr:08x}: 0x{after:x} after the burst, "
                    f"was 0x{orig:x}"
                )
                self.live_results.append(f"{label}:0x{addr:08x}=0x{orig:x} unchanged")
            elif kind == "P" and singles[i] == _RESP_CODES["OKAY"]:
                await self._wr(f"{label}_restore{i}", addr, width, orig)
                _, after = await self._rd(f"{label}_restored{i}", addr, width)
                assert after == orig, (
                    f"{label} beat{i} scratch 0x{addr:08x}: 0x{after:x} after restore, "
                    f"want 0x{orig:x}"
                )
                self.live_results.append(f"{label}:0x{addr:08x} restored 0x{orig:x}")

    async def _rd_beats(self, label: str, addr: int, width: int, beats: int) -> list[int]:
        """Per-beat RRESP of an INCR read burst, from the port's R handshakes."""
        sampler = SepInRespSampler(cocotb.top)
        try:
            item = SmcSysAxiItem(f"rd_{label}")
            item.op = SmcSysAxiOp.READ
            item.addr = addr
            item.length = width // 8
            item.beats = beats
            item.burst = BURST_INCR
            item.allow_error = True
            await self.start_item(item)
            await self.finish_item(item)
            self.accesses += 1
            await RisingEdge(cocotb.top.clk_smc_i)
            await RisingEdge(cocotb.top.clk_smc_i)
        finally:
            sampler.stop()
        r, _, _, _ = sampler.take()
        assert sampler.unresolved == 0 and len(r) == beats, (
            f"{label} @ 0x{addr:08x}: {len(r)} R beats sampled for {beats}, "
            f"{sampler.unresolved} unresolved edges"
        )
        codes = [resp for resp, _, _ in r]
        assert None not in codes, f"{label} @ 0x{addr:08x}: RRESP X in {codes}"
        return codes

    async def _merge_rule(self) -> None:
        base = LOCAL_BASE_RESET
        cpu_last = smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_DUMMY_ROM_NULL_BASE_ADDR", 3)
        # The last register of smc_reset_unit is the last word of the decoded extent the
        # generated memory map gives it: ISOLATE_REQ_ACK_CAPTURE (sw=r), the high half of the
        # 64-bit word whose low half is ISOLATE_REQ_FLR_RESET_COUNTER_VALUE. The case is a
        # 64-bit burst from that word: beat 0 lands in the writable low half and leaves the
        # sw=r high half held, beat 1 is the word past the extent. The writable bits come from
        # the generated field table.
        ru_first, _ru_end = generated_window("smc_reset_unit")
        ru_last = base + ru_first + generated_decoded_extent("smc_reset_unit") - 4
        assert ru_last % 8 == 4, f"0x{ru_last:08x}: the reset unit's last register is a low half"
        ru_word = ru_last - 4

        def _sw_bits(addr: int) -> int:
            assert addr in REG_FIELDS, f"0x{addr:08x}: no register in smc_reset_unit's last word"
            return sum(
                ((1 << (msb - lsb + 1)) - 1) << lsb
                for _name, lsb, msb, sw, *_rest in REG_FIELDS[addr]
                if "w" in sw
            )

        ru_bm = _sw_bits(ru_word) | (_sw_bits(ru_last) << 32)
        assert ru_bm and not ru_bm >> 32, f"0x{ru_word:08x}: writable bits 0x{ru_bm:x}"
        scratch_2 = smc_indexed_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR", 2)
        assert cpu_last + 8 == base + 0x3_92C0
        assert scratch_2 == base + 0xD008
        rows = []
        okay = _RESP_CODES["OKAY"]
        # Declared beat answers: a live register OKAY; the beat past the last register of
        # smc_cpu_ctrl SLVERR (memmap.adoc, Generated Register Blocks); the word past the
        # decoded extent of smc_reset_unit the generated row's past_response, answered by
        # the block, which owns its whole page.
        ru_past = _RESP_CODES[generated_past_extent_resp("smc_reset_unit")[1]]
        assert ru_past == _RESP_CODES[generated_past_extent_resp("smc_reset_unit")[0]]
        wrap_unit = low_half_last_unit()
        wrap_last = max(block_registers(wrap_unit))
        assert wrap_last % 8 == 0, f"{wrap_unit}: 0x{wrap_last:08x} is not a low half"
        wrap_past = _RESP_CODES[generated_past_extent_resp(wrap_unit)[1]]
        wrap_bm = sum(
            ((1 << (msb - lsb + 1)) - 1) << lsb
            for _name, lsb, msb, sw, *_rest in REG_FIELDS[wrap_last]
            if "w" in sw
        )
        assert wrap_bm, f"{wrap_unit}: 0x{wrap_last:08x} has no software-writable bit"
        slverr = _RESP_CODES["SLVERR"]
        # Every beat writes the complement of the word read before the burst, so every bit of
        # the payload differs from the value held there, the bits outside the writable field
        # (a sw=r half of a 64-bit word) included. A beat the block answers OKAY is shown
        # landed by reading the complement back in its writable bits and the held value in
        # the others; the word is then restored and the restore read back.
        full64 = (1 << 64) - 1
        full32 = (1 << 32) - 1
        null_bm = cpu_ctrl_u32("CPU_CTRL__DUMMY_ROM_NULL__DUMMY_ROM_NULL_bm")
        # (label, start, width, burst, per-beat field masks, declared beat answers, evidence,
        # graded). The WRAP case starts at the word past the decoded extent of a unit whose
        # last register is the low half of a 64-bit word, so the two 32-bit beats share one
        # wrap window and the second beat lands on that register (the unit comes from the
        # generated map; smc_reset_unit's last register is a high half):
        # memmap.adoc routes a burst by its start address and answers DECERR for every beat of
        # a burst that starts between unit apertures, and whether that word counts as between
        # apertures is open with the document owner, so the case is recorded, not graded.
        cases = (
            (
                "MERGE_cpu_ctrl_last_incr",
                cpu_last,
                64,
                BURST_INCR,
                (null_bm, full64),
                (okay, slverr),
                "read",
                True,
            ),
            (
                "MERGE_reset_unit_last_incr",
                ru_word,
                64,
                BURST_INCR,
                (ru_bm, full64),
                (okay, ru_past),
                "read",
                True,
            ),
            (
                f"MERGE_{wrap_unit}_past_wrap",
                wrap_last + 4,
                32,
                BURST_WRAP,
                (full32, wrap_bm),
                (wrap_past, okay),
                "single",
                False,
            ),
            (
                "MERGE_scratch_cold_incr",
                scratch_2,
                32,
                BURST_INCR,
                (full32, full32),
                (okay, okay),
                "read",
                True,
            ),
        )
        for label, start, width, burst, fields, declared, evidence, graded in cases:
            nbytes = width // 8
            addrs = (start, start - nbytes) if burst == BURST_WRAP else (start, start + nbytes)
            self.env.axi_monitor.expected_decerr_addrs.update(
                a for a, code in zip(addrs, declared) if code == _RESP_CODES["DECERR"]
            )
            mask = (1 << width) - 1
            before = [await self._rd(f"{label}_pre{i}", a, width) for i, a in enumerate(addrs)]
            words = [~orig & mask for _, orig in before]
            # What an OKAY beat leaves in its word: the complement in the writable bits, the
            # value held before the burst in the others (a sw=r half of a 64-bit word).
            kept = [
                (word & field) | (orig & ~field & mask)
                for field, word, (_, orig) in zip(fields, words, before)
            ]
            for field, (_, orig), code in zip(fields, before, declared):
                assert code != okay or field & mask, f"{label}: an OKAY beat has no writable bit"
            if evidence == "read":
                codes = await self._rd_beats(label, start, width, 2)
            else:
                codes = [
                    await self._wr(f"{label}_single{i}", a, width, w)
                    for i, (a, w) in enumerate(zip(addrs, words))
                ]
                # The single-beat writes stored the complements. Put the held words back before
                # the burst, so a complement read after it can only have come from the burst's
                # own beat.
                for i, (a, (_, orig), code) in enumerate(zip(addrs, before, codes)):
                    if code != okay:
                        continue
                    await self._wr(f"{label}_unseed{i}", a, width, orig)
                    _, held = await self._rd(f"{label}_unseeded{i}", a, width)
                    assert held == orig, (
                        f"{label} 0x{a:08x}: 0x{held:x} after the held word was put back "
                        f"before the burst, want 0x{orig:x}"
                    )
            if graded:
                assert tuple(codes) == declared, (
                    f"CHK-BURST-MERGE-RESP FAIL: {label} beats from 0x{start:08x} answer "
                    f"{[_rname(c) for c in codes]} ({evidence}), declared "
                    f"{[_rname(c) for c in declared]}"
                )
            want = split_bresp(codes)
            payload = (words[0] & mask) | ((words[1] & mask) << width)
            got = await self._wr(f"{label}_burst", start, width, payload, beats=2, burst=burst)
            if graded:
                assert got == want, (
                    f"CHK-BURST-MERGE-RESP FAIL: {label} two-beat INCR write from "
                    f"0x{start:08x} answers {_rname(got)}; the beats answer "
                    f"{[_rname(c) for c in codes]} so the stated rule gives {_rname(want)}"
                )
            landed = []
            for i, (a, word, want_word, code, (_, orig)) in enumerate(
                zip(addrs, words, kept, codes, before)
            ):
                if code != okay:
                    continue
                _, after = await self._rd(f"{label}_post{i}", a, width)
                if graded:
                    assert after == want_word, (
                        f"CHK-BURST-MERGE-RESP FAIL: {label} beat {i} at 0x{a:08x} answered "
                        f"OKAY but reads 0x{after:x} after the burst, want 0x{want_word:x} "
                        "(the complement in the writable bits, the rest held)"
                    )
                landed.append(
                    f"0x{a:08x}=0x{after:x}"
                    if after == want_word
                    else f"0x{a:08x} not written (reads 0x{after:x})"
                )
                await self._wr(f"{label}_restore{i}", a, width, orig)
                _, restored = await self._rd(f"{label}_restored{i}", a, width)
                assert restored == orig, (
                    f"{label} 0x{a:08x}: 0x{restored:x} after restore, was 0x{orig:x}"
                )
                self.live_results.append(f"{label}:0x{a:08x} restored 0x{orig:x}")
            row = (
                f"{label}: beats {[_rname(c) for c in codes]} ({evidence}) -> {_rname(got)}, "
                f"the stated rule over the beats gives {_rname(want)}, landed "
                f"{' '.join(landed) or 'none'}"
            )
            if graded:
                rows.append(row)
            else:
                cocotb.log.info(
                    "OBS-MERGE-WRAP: %s (observation, never compared; declared beats %s; the "
                    "start word is past the decoded extent of its unit, and whether "
                    "memmap.adoc's every-beat DECERR rule for a burst starting between unit "
                    "apertures or its split rule applies there is open with the document owner)",
                    row,
                    [_rname(c) for c in declared],
                )
        assert len(rows) == 3, f"{len(rows)} graded merge cases"
        self._log_chk(
            "CHK-BURST-MERGE-RESP",
            f"{len(rows)} two-beat INCR writes whose merged BRESP equals the stated rule over "
            f"the beat answers: {'; '.join(rows)}",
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

        base = LOCAL_BASE_RESET
        scratch_cold_7 = smc_indexed_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR", 7)
        scratch_cold_6 = smc_indexed_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR", 6)
        scratch_warm_0 = smc_indexed_addr(
            "SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_WARM_SCRATCH_BASE_ADDR", 0
        )
        assert scratch_cold_7 == base + 0xD01C and scratch_cold_6 == base + 0xD018
        assert scratch_warm_0 == base + 0xD080
        gpio_last = smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_ACCESS_FILTER_BASE_ADDR", 66)
        assert gpio_last == base + 0x3428
        outfilt_last = (
            smc_indexed_addr("SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_BASE_ADDR", 15)
            + smc_addr("SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_STRIDE")
            - 8
        )
        assert outfilt_last == base + 0x1_61F8
        cpu_last = smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_DUMMY_ROM_NULL_BASE_ADDR", 3)
        assert cpu_last == base + 0x3_92B8
        alias_0 = smc_indexed_addr(
            "SMC_TOP_SMC_ALIAS_REMAP_WRAP_ALIAS_REMAP_REGION_REGION_START_BASE_ADDR", 0
        )
        assert alias_0 == base + 0x1_2000
        gpio_0 = smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_DATA_CTRL_BASE_ADDR", 0)
        assert gpio_0 == base + 0x3000
        mb_wd = smc_addr("SMC_TOP_SMC_MAILBOX_OUTBOUND_MAILBOX_0_WRITE_DATA_BASE_ADDR")
        assert mb_wd == base + 0x1_8000
        # The page after the misc wrapper's, which no unit owns.
        misc_gap = _row("smc_misc_wrap")["end"] + 1
        assert generated_aperture_at(misc_gap - base) is None
        assert generated_aperture_at(misc_gap - base - 8) == _row("smc_misc_wrap")["label"]
        # The word below each case b unit lies in the page of the unit named in the label.
        for unit, first in (
            ("zeroer_ctrl", alias_0),
            ("smc_reset_unit", gpio_0),
            ("dfx_ctrl", mb_wd),
        ):
            assert generated_aperture_at(first - base - 8) == _row(unit)["label"], unit
            assert generated_unit_at(first - base - 8) is None, unit

        # case a: beat0 is the last decoded word of a unit or sub-block, beat1 lies past it.
        # case b: beat0 lies in a gap, beat1 is the first decoded word of the next unit or
        # sub-block. Every pair runs with 64-bit beats and again with 32-bit beats, so the data-
        # width converter of the 32-bit paths and the burst splitter are told apart.
        # (case, label, xbar, beat1 address, beat0 kind, beat1 kind, note); the kinds are those
        # of _burst.
        cases = (
            ("a", "A1_gpio_intf_past", "periph", gpio_last + 8, None, "P", "-"),
            (
                "a",
                "A2_misc_scratch_cold_gap1",
                "periph/misc_wrap",
                scratch_cold_6 + 8,
                "P",
                "P",
                "-",
            ),
            ("a", "A3_outbound_filter_past", "internal", outfilt_last + 8, None, "P", "-"),
            ("a", "A4_cpu_ctrl_past", "local/cluster", cpu_last + 8, None, "P", "-"),
            (
                "b",
                "B1_misc_gap1_scratch_cold_warm",
                "periph/misc_wrap",
                scratch_warm_0,
                "P",
                "P",
                "-",
            ),
            ("b", "B2_zeroer_top_alias_remap", "internal", alias_0, "P", None, "-"),
            ("b", "B3_reset_unit_top_gpio_intf", "periph", gpio_0, "P", None, "-"),
            (
                "b",
                "B4_dfx_top_mailbox_write_data",
                "internal",
                mb_wd,
                "P",
                "W",
                "each_beat1_write_pushes_one_mailbox_entry",
            ),
            (
                "b",
                "C1_misc_top_gap_past_misc",
                "local",
                misc_gap,
                "P",
                "P",
                "beat1_in_a_page_no_unit_owns",
            ),
            (
                "b",
                "C2_gap_FFF8_base_config",
                "local",
                smc_addr("SMC_TOP_SMC_BASE_CONFIG_BASE_ADDR"),
                "P",
                None,
                "beats_straddle_a_local_xbar_rule_boundary",
            ),
        )
        for width in (64, 32):
            for case, label, xbar, beat1, d0, d1, note in cases:
                await self._burst(
                    case, label, xbar, width, beat1 - width // 8, beat1, (d0, d1), note=note
                )
        assert self.obs_burst == 2 * len(cases), (
            f"CHK-OBS-BURST-TABLE FAIL: {self.obs_burst} OBS-BURST lines for {len(cases)} cases "
            f"at two widths"
        )
        self._log_chk(
            "CHK-OBS-BURST-TABLE",
            f"{self.obs_burst} OBS-BURST lines recorded, one per case and width: two-beat INCR "
            f"writes over SEP_IN whose beats fall on either side of a decoded extent; merged BRESP "
            f"recorded beside the single-beat codes",
        )
        await self._merge_rule()
        self._log_chk(
            "CHK-BURST-LIVE-UNCHANGED",
            f"{len(self.live_results)} live or scratch words read back after the bursts: "
            + "; ".join(self.live_results),
        )
        self._log_chk(
            "CHK-TIMEOUT-PATHS",
            f"wait_fuse_sense_done sub-waits tb_fuse_sense_done, tb_fuse_reset_n, "
            f"tb_rst_warm_smc_clk_n each bounded {FUSE_WAIT_BOUND_SMC_CYCLES} clk_smc_i rises, "
            f"last observed {self.fuse_state}; {self.accesses} AXI accesses each bounded by the "
            f"driver timeout {AXI_TIMEOUT_NS} ns (allow_timeout False), all answered; no other "
            f"wait",
        )
