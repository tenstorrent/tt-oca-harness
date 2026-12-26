# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC inbound responses for between-unit, past-extent and M-mode/Xvisor addresses. SEP=1, no Force.

Spec: hw/sys/smc/regs/smc.rdl (ocah_gap_resp, ocah_past_extent_resp, ocah_aperture_size),
hw/sys/smc/doc/memmap.adoc (Address Space Organization), doc/integrator/src/smu-smc.adoc and the
generated component map (hw/sys/smc/regs/gen/py/smc_memory_map.py), whose rows give the read
response, read data and write response of each past-extent cell.

REGION_SIZE is read-only and fixed at 16 MiB (smc_base_config.rdl REGION_SIZE: "An inbound access
at or above BASE + this size answers DECERR. The M-mode and Xvisor remap windows start at
BASE + 0x100_0000, just past the window"); the PLIC and CLINT bases of the generated map lie past it
too. Inbound entry 0 is opened up to 2^28 and read back (START, END and CONFIG) before any probe, so
the filter admits every probe and a DECERR can only come from the aperture. A positive control comes
first: an `ext_in` read of REGION_SIZE itself, inside the aperture, answers OKAY with 16 MiB and
moves the `smc_in` read count by exactly one, so the zero counts below are not a stuck counter.
`ext_in` reads at the PLIC and CLINT bases answer DECERR without a request at `smc_in` (the
crossbar's own response; smu/doc/index.adoc, "SMU aperture decode and routing", states its read data, 0xBADCAB1E in each
32-bit half, the same as the SMC's between-unit data, so only the smc_in count tells the two apart;
the data is logged here and graded on this port by smu_xbar_decerr_burst_response_test). A JTAG2AXI write
of 2^28 to REGION_SIZE is then ignored: the register reads back 16 MiB, `smc_region_size_o` holds
16 MiB, and the PLIC and CLINT reads still answer DECERR with no `smc_in` request.

The seed draws the word probed inside each ranged cell (two words of the between-unit gap beside
its pinned first word, and one word of each 8 MiB remap window) and whether each cell is read or
written first. Three pinned cells pin the aperture edge: the last word inside it
(BASE + 0xFF_FFFC, between unit apertures: DECERR/0xBADCAB1E and DECERR, with one smc_in read and
one smc_in write request, the counts being what shows the SMC answered, since the crossbar's own
DECERR also returns 0xBADCAB1E), the first word past it (BASE + 0x100_0000) and BASE + 0x200_0000,
past both remap windows and below the PLIC, where the generated map places nothing; the last two
answer DECERR with no smc_in read or write request.
"""

from __future__ import annotations

import importlib.util
import random
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles
from ocah_axi_vip import RESP_DECERR, RESP_OKAY, RESP_SLVERR, resp_name
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import (
    INBOUND0_END,
    INBOUND0_FILTER_CONFIG,
    INBOUND0_START,
    smc_addr,
)
from seq_lib.smu_axi_helpers import (
    AXI_TIMEOUT_NS,
    axi_read32_resp_bounded,
    axi_write32_resp_bounded,
    make_smu_axi_master,
)
from seq_lib.smu_boundary_regs import smc_base_config_u32
from seq_lib.smu_filter_helpers import (
    PASS_RW_CONFIG,
    SMC_APERTURE_GLOBAL_BASE_REG,
    SMC_APERTURE_LOCAL_BASE,
    SMC_APERTURE_REGION_SIZE_REG,
)
from seq_lib.smu_jtag_helpers import (
    DTP_DEFAULT_IDCODE,
    J2A_STATUS_SUCCESS,
    SMC_DBG_AXSIZE_4B,
    SMC_DBG_AXSIZE_8B,
    jtag2axi_single_read,
    jtag2axi_single_write,
    make_smu_jtag_tap,
    require_jtag_tdo_resolved,
)
from seq_lib.smu_tb_pins import smc_primary_reset

BASE = SMC_APERTURE_LOCAL_BASE
# smc_base_config.rdl REGION_SIZE: sw=r, "16MB (0x100_0000), fixed".
REGION_SIZE_RESET = smc_base_config_u32("SMC_BASE_CONFIG__REGION_SIZE__SIZE_reset")
assert REGION_SIZE_RESET == 0x100_0000, f"REGION_SIZE reset 0x{REGION_SIZE_RESET:x} is not 16 MiB"
BAR_START = BASE
GAP_RDATA = 0xBADCAB1E
# smc.rdl: the PLIC and CLINT lie past the fixed REGION_SIZE, so inbound initiators never reach
# them. 2^28 is the smallest power of two that reaches past the CLINT: it is the INBOUND0 window
# opened for every probe and the value of the REGION_SIZE write that must be ignored.
RESET_SIZE_UNITS = (
    ("plic", smc_addr("SMC_TOP_SMC_CLUSTER_PLIC_BASE_ADDR")),
    ("clint", smc_addr("SMC_TOP_SMC_CLUSTER_CLINT_BASE_ADDR")),
)
COVERING_REGION_SIZE = 1 << 28
BAR_END = BAR_START + COVERING_REGION_SIZE - 1
assert all(
    BASE + REGION_SIZE_RESET <= addr < BASE + COVERING_REGION_SIZE for _, addr in RESET_SIZE_UNITS
), "the PLIC and CLINT bases lie beyond the fixed REGION_SIZE and inside the INBOUND0 window"

_SMC_MEMORY_MAP_PY = (
    Path(__file__).resolve().parents[6] / "hw" / "sys" / "smc" / "regs" / "gen" / "py"
) / "smc_memory_map.py"


def _component_rows() -> dict[str, dict]:
    """Rows of the generated SMC component map, keyed by `smc_top` instance name."""
    spec = importlib.util.spec_from_file_location("smc_memory_map", _SMC_MEMORY_MAP_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rows = module.VIEWS["smc-components"]["rows"]
    return {row["key"].rsplit(":", 1)[-1]: row for row in rows}


_ROWS = _component_rows()
_RESP_CODES = {"OKAY": RESP_OKAY, "SLVERR": RESP_SLVERR, "DECERR": RESP_DECERR}

# The unmapped range between unit apertures that ends at smc_base_config: it starts past the
# last aperture the generated component map places below that unit.
_GAP_END = smc_addr("SMC_TOP_SMC_BASE_CONFIG_BASE_ADDR")
_GAP_START = max(row["end"] for row in _ROWS.values() if row["end"] < _GAP_END) + 1
assert _GAP_START % 4 == 0 and _GAP_END - _GAP_START >= 0x1000, (
    f"no between-unit page below smc_base_config: 0x{_GAP_START:08x}..0x{_GAP_END:08x}"
)
assert not any(row["base"] < _GAP_END and row["end"] >= _GAP_START for row in _ROWS.values()), (
    "a unit aperture overlaps the between-unit range"
)
# fabric.adoc "Fabric Topology": the 8 MiB M-mode window at 0x0100_0000 and the 8 MiB Xvisor
# window at 0x0180_0000 of the aperture.
MMODE_ADDR = BASE + 0x100_0000
XVISOR_ADDR = BASE + 0x180_0000
REMAP_WINDOW_BYTES = 0x80_0000
# The first word at or above BASE + REGION_SIZE; the M-mode window starts there.
PAST_APERTURE_ADDR = BASE + REGION_SIZE_RESET
assert PAST_APERTURE_ADDR <= MMODE_ADDR and XVISOR_ADDR + REMAP_WINDOW_BYTES <= BAR_END + 1, (
    "the remap windows lie past the fixed REGION_SIZE and inside the INBOUND0 window"
)
# Past both remap windows and below the PLIC, inside the INBOUND0 window; no unit is there.
PAST_WINDOWS_ADDR = BASE + 0x200_0000
assert (
    XVISOR_ADDR + REMAP_WINDOW_BYTES <= PAST_WINDOWS_ADDR < min(a for _, a in RESET_SIZE_UNITS)
), "BASE + 0x200_0000 lies past the remap windows and below the PLIC and CLINT"
assert PAST_WINDOWS_ADDR <= BAR_END, "BASE + 0x200_0000 lies inside the INBOUND0 window"
assert not any(row["base"] <= PAST_WINDOWS_ADDR <= row["end"] for row in _ROWS.values()), (
    "the generated component map places a unit at BASE + 0x200_0000"
)
# The last word inside the aperture: memmap.adoc routes a fixed 4 MiB to the external window
# (BASE + 0x040_0000 to BASE + 0x07F_FFFF) and no unit sits above it below BASE + 16 MiB, so this
# word lies between unit apertures and the SMC answers it.
EDGE_IN_ADDR = PAST_APERTURE_ADDR - 4
assert BASE + 0x080_0000 <= EDGE_IN_ADDR, "the edge word lies past the external window"
assert not any(row["base"] <= EDGE_IN_ADDR <= row["end"] for row in _ROWS.values()), (
    "the generated component map places a unit at BASE + 0xFF_FFFC"
)
DIRECTIONS = ("read_first", "write_first")


def _triple(resp: dict | None, what: str) -> tuple[int, int, int]:
    if resp is None:
        raise RuntimeError(f"{what}: the generated component map declares no response")
    return _RESP_CODES[resp["rresp"]], resp["rdata"], _RESP_CODES[resp["bresp"]]


def _past_unit(unit: str) -> tuple[str, int, tuple[int, int, int]]:
    """The first word past the decoded extent of a unit that is alone in its aperture."""
    row = _ROWS[unit]
    addr = row["base"] + row["occupied_size"]
    if addr % 4 or addr > row["end"]:
        raise RuntimeError(f"{unit}: no word past its decoded extent inside its aperture")
    return unit, addr, _triple(row["past_response"], f"{unit} past extent")


def _past_sub_block(
    name: str, unit: str, base_sym: str, size_sym: str
) -> tuple[str, int, tuple[int, int, int]]:
    """The first word past the registers of one sub-block of the wrapper unit ``unit``."""
    row = _ROWS[unit]
    addr = smc_addr(base_sym) + smc_addr(size_sym)
    if not row["base"] <= addr <= row["end"]:
        raise RuntimeError(f"{name}: 0x{addr:08x} outside the {unit} aperture")
    holes = dict(row["hole_responses"])
    return name, addr, _triple(holes.get("past sub-block registers"), f"{unit} sub-block")


# (cell, address, (rresp, rdata, bresp) the generated component map declares there)
PAST_EXTENT_CELLS = (
    _past_unit("smc_reset_unit"),
    _past_unit("smc_misc_wrap"),
    _past_unit("gpio_intf_wrap"),
    _past_unit("smc_base_config"),
    _past_unit("smc_alias_remap_wrap"),
    _past_unit("dfx_ctrl"),
    _past_sub_block(
        "smc_mailbox", "smc_mailbox", "SMC_TOP_SMC_MAILBOX_BASE_ADDR", "SMC_TOP_SMC_MAILBOX_SIZE"
    ),
    _past_unit("dma_ctrl"),
    _past_unit("zeroer_ctrl"),
    _past_unit("smc_cpu_ctrl"),
    _past_sub_block(
        "wdt",
        "smc_cluster_wdt_wrap",
        "SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_BASE_ADDR",
        "SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_SIZE",
    ),
)

assert all(BASE <= addr < PAST_APERTURE_ADDR for _, addr, _ in PAST_EXTENT_CELLS), (
    "every past-extent cell lies inside the fixed REGION_SIZE"
)
assert BASE <= _GAP_START and _GAP_END <= PAST_APERTURE_ADDR, (
    "the between-unit range lies inside the fixed REGION_SIZE"
)

J2A_POLL_LIMIT = 128
REGION_POLL_CYCLES = 64
SITES = ("j2a", "axi_rd", "axi_wr")


class smu_smc_unmapped_response_test_seq:
    """Probe unmapped SMC offsets from ext_in and prove the responses."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.done = False
        self.counts: dict[str, int] = {}
        self.last: dict[str, str] = {}
        self.expired: list[str] = []
        self.master = None
        self.jtag = None
        self.seed = test.random_seed()
        self.rng = random.Random(self.seed)
        self.gap_addrs: tuple[int, int, int] = (0, 0, 0)
        self.mmode_addr = 0
        self.xvisor_addr = 0
        self.direction: dict[str, str] = {}

    def _word_in(self, lo: int, hi: int) -> int:
        """A 4-byte-aligned word drawn inside [lo, hi)."""
        return lo + 4 * self.rng.randrange((hi - lo) // 4)

    def _draw(self) -> None:
        gaps = sorted(self.rng.sample(range(_GAP_START + 4, _GAP_END, 4), 2))
        self.gap_addrs = (_GAP_START, gaps[0], gaps[1])
        self.mmode_addr = self._word_in(MMODE_ADDR, MMODE_ADDR + REMAP_WINDOW_BYTES)
        self.xvisor_addr = self._word_in(XVISOR_ADDR, XVISOR_ADDR + REMAP_WINDOW_BYTES)
        names = ["gap0", "gap1", "gap2"]
        names += [name for name, _, _ in PAST_EXTENT_CELLS]
        names += ["edge_in", "edge_out", "past_windows", "mmode", "xvisor"]
        self.direction = {name: self.rng.choice(DIRECTIONS) for name in names}
        self._log(
            f"SEED: RANDOM_SEED={self.seed} fixed region_size=0x{REGION_SIZE_RESET:08x} "
            f"gap=[0x{self.gap_addrs[1]:08x},0x{self.gap_addrs[2]:08x}] "
            f"(pinned first word 0x{self.gap_addrs[0]:08x}) "
            f"mmode=0x{self.mmode_addr:08x} xvisor=0x{self.xvisor_addr:08x} "
            f"direction={self.direction}"
        )

    def _drawn(self, *names: str) -> str:
        order = ",".join(f"{n}:{self.direction[n]}" for n in names)
        return f"fixed region_size=0x{REGION_SIZE_RESET:08x} order={order}"

    def _log(self, msg: str) -> None:
        cocotb.log.info(msg)

    def _mark(self, step: str, text: str) -> None:
        self._log(f"STEP {step}: {text}")

    def _site(self, site: str, last: str) -> None:
        self.counts[site] = self.counts.get(site, 0) + 1
        self.last[site] = last

    def _expire(self, site: str, bound: str, exc: Exception) -> None:
        line = f"{site}: bound={bound} EXPIRED last={exc}"
        self.expired.append(site)
        self._log(f"TIMEOUT-PATH {line}")

    async def _axi_wr(self, addr: int, value: int, label: str) -> int:
        try:
            resp = await axi_write32_resp_bounded(self.master, addr, value, label=label)
        except AssertionError as exc:
            if "TIMEOUT" in str(exc):
                self._expire("axi_wr", f"{AXI_TIMEOUT_NS}ns", exc)
            raise
        self._site("axi_wr", f"bresp={resp_name(resp)} addr=0x{addr:08x}")
        return resp

    async def _axi_rd(self, addr: int, label: str) -> tuple[int, int]:
        try:
            data, resp = await axi_read32_resp_bounded(self.master, addr, label=label)
        except AssertionError as exc:
            if "TIMEOUT" in str(exc):
                self._expire("axi_rd", f"{AXI_TIMEOUT_NS}ns", exc)
            raise
        data = int(data) & 0xFFFF_FFFF
        self._site("axi_rd", f"rresp={resp_name(resp)} rdata=0x{data:08x} addr=0x{addr:08x}")
        return data, resp

    async def _j2a(
        self, write: bool, addr: int, data: int = 0, *, size: int = SMC_DBG_AXSIZE_8B, wstrb=0xFF
    ) -> tuple[int, int]:
        kind = "WR" if write else "RD"
        try:
            if write:
                status, rdata = await jtag2axi_single_write(
                    self.jtag,
                    addr,
                    data,
                    wstrb=wstrb,
                    size=size,
                    poll_limit=J2A_POLL_LIMIT,
                    require_complete=True,
                )
            else:
                status, rdata = await jtag2axi_single_read(
                    self.jtag,
                    addr,
                    size=size,
                    poll_limit=J2A_POLL_LIMIT,
                    require_complete=True,
                )
        except TimeoutError as exc:
            self._expire("j2a", f"{J2A_POLL_LIMIT} polls", exc)
            raise
        require_jtag_tdo_resolved(f"J2A {kind} @0x{addr:08x}")
        self._site("j2a", f"status={status}")
        return status, int(rdata)

    async def _j2a_wr32(self, addr: int, value: int) -> int:
        word = int(value) & 0xFFFF_FFFF
        packed, wstrb = (word << 32, 0xF0) if addr & 0x4 else (word, 0x0F)
        status, _ = await self._j2a(True, addr, packed, size=SMC_DBG_AXSIZE_4B, wstrb=wstrb)
        return status

    async def _j2a_rd32(self, addr: int) -> tuple[int, int]:
        status, raw = await self._j2a(False, addr, size=SMC_DBG_AXSIZE_4B)
        return status, ((raw >> 32) if addr & 0x4 else raw) & 0xFFFF_FFFF

    async def _region_size_pin_held(self, want: int) -> int:
        """Sample smc_region_size_o on REGION_POLL_CYCLES clk_smu_i edges; count the off samples."""
        pin = self.dut.smc_region_size_o
        off = 0
        last = "none"
        for _ in range(REGION_POLL_CYCLES):
            await ClockCycles(self.dut.clk_smu_i, 1)
            val = pin.value
            last = str(val)
            if not val.is_resolvable or int(val) != want:
                off += 1
        self._log(
            f"OBS region_size pin sampled={REGION_POLL_CYCLES} off={off} smc_region_size_o={last}"
        )
        return off

    def _smc_in_reads(self) -> int:
        val = self.dut.smc_xbar_in_ar_count_o.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on smc_xbar_in_ar_count_o: {val}")
        return int(val)

    def _smc_in_writes(self) -> int:
        val = self.dut.smc_xbar_in_aw_count_o.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on smc_xbar_in_aw_count_o: {val}")
        return int(val)

    async def _unit_reads(self, tag: str) -> tuple[dict, dict, int]:
        """Read the PLIC and CLINT bases from ext_in; return responses, data and smc_in reads."""
        resps = {}
        words = {}
        reads_before = self._smc_in_reads()
        for name, addr in RESET_SIZE_UNITS:
            resp, data = await self._read_cell(f"{name}.{tag}", addr)
            resps[name] = resp
            words[name] = data
        return resps, words, self._smc_in_reads() - reads_before

    async def _fixed_size_units(self, sb) -> None:
        """PLIC and CLINT from ext_in: DECERR past the fixed REGION_SIZE, before and after a widen."""
        st, size = await self._j2a_rd32(SMC_APERTURE_REGION_SIZE_REG)
        sb.expect_eq(
            "REGION_SIZE reads its reset value before the PLIC and CLINT probes",
            (st, size),
            (J2A_STATUS_SUCCESS, REGION_SIZE_RESET),
        )
        bar = {}
        for addr, data, name in (
            (INBOUND0_START, BAR_START, "BAR_START"),
            (INBOUND0_END, BAR_END, "BAR_END"),
            (INBOUND0_FILTER_CONFIG, PASS_RW_CONFIG, "BAR_CONFIG"),
        ):
            st, _ = await self._j2a(True, addr, data)
            sb.expect_eq(f"JTAG2AXI {name} write", st, J2A_STATUS_SUCCESS)
            st, rb = await self._j2a(False, addr)
            sb.expect_eq(f"JTAG2AXI {name} read", st, J2A_STATUS_SUCCESS)
            mask = 0xFFFF_FFFF if name == "BAR_CONFIG" else (1 << 56) - 1
            bar[name] = rb & mask
        self._log("CELL bar " + " ".join(f"{n}=0x{v:x}" for n, v in bar.items()))
        sb.expect_eq(
            "GUARD-UNMAP-INBOUND0 inbound entry 0 reads back the 2^28 window and its config "
            "before any probe",
            bar,
            {"BAR_START": BAR_START, "BAR_END": BAR_END, "BAR_CONFIG": PASS_RW_CONFIG},
        )
        # Positive control for the smc_in counter: an in-aperture read of REGION_SIZE itself.
        reads_before = self._smc_in_reads()
        ctl_resp, ctl_data = await self._read_cell(
            "control.region_size", SMC_APERTURE_REGION_SIZE_REG
        )
        ctl_smc_in = self._smc_in_reads() - reads_before
        beyond, beyond_data, beyond_smc_in = await self._unit_reads("fixed_size")
        st = await self._j2a_wr32(SMC_APERTURE_REGION_SIZE_REG, COVERING_REGION_SIZE)
        sb.expect_eq("JTAG2AXI WIDEN REGION_SIZE write", st, J2A_STATUS_SUCCESS)
        st, widen_rb = await self._j2a_rd32(SMC_APERTURE_REGION_SIZE_REG)
        sb.expect_eq("JTAG2AXI WIDEN REGION_SIZE read", st, J2A_STATUS_SUCCESS)
        pin_off = await self._region_size_pin_held(REGION_SIZE_RESET)
        self._log(
            f"CELL region_size.widen addr=0x{SMC_APERTURE_REGION_SIZE_REG:08x} "
            f"wrote=0x{COVERING_REGION_SIZE:08x} read=0x{widen_rb:08x} pin_off_samples={pin_off}"
        )
        after, _, after_smc_in = await self._unit_reads("after_widen")
        self._log(
            "OBS crossbar DECERR read data past the fixed REGION_SIZE: "
            + " ".join(f"{n}=0x{d:08x}" for n, d in beyond_data.items())
        )
        self._log(
            f"CHK-UNMAP-RESET-SIZE-PLIC-CLINT: control {resp_name(ctl_resp)}/0x{ctl_data:08x} "
            f"smc_in_reads={ctl_smc_in}; under REGION_SIZE 0x{REGION_SIZE_RESET:08x} "
            + " ".join(f"{n}={resp_name(r)}" for n, r in beyond.items())
            + f" smc_in_reads={beyond_smc_in}; REGION_SIZE write 0x{COVERING_REGION_SIZE:08x} "
            + f"reads back 0x{widen_rb:08x} pin_off_samples={pin_off}; then "
            + " ".join(f"{n}={resp_name(r)}" for n, r in after.items())
            + f" smc_in_reads={after_smc_in}"
        )
        decerr = {name: RESP_DECERR for name, _ in RESET_SIZE_UNITS}
        sb.expect_eq(
            "CHK-UNMAP-RESET-SIZE-PLIC-CLINT the control ext_in read "
            f"of REGION_SIZE answers OKAY/0x{REGION_SIZE_RESET:08x} with one smc_in request; ext_in "
            "reads at the PLIC and CLINT bases answer DECERR and reach no smc_in request under the "
            f"fixed REGION_SIZE; a REGION_SIZE write of 0x{COVERING_REGION_SIZE:08x} is ignored "
            f"(readback and smc_region_size_o stay 0x{REGION_SIZE_RESET:08x}) and the reads still "
            "answer DECERR with no smc_in request",
            (
                (ctl_resp, ctl_data, ctl_smc_in),
                beyond,
                beyond_smc_in,
                widen_rb,
                pin_off,
                after,
                after_smc_in,
            ),
            (
                (RESP_OKAY, REGION_SIZE_RESET, 1),
                decerr,
                0,
                REGION_SIZE_RESET,
                0,
                decerr,
                0,
            ),
            evidence="CHK-UNMAP-RESET-SIZE-PLIC-CLINT",
        )

    async def _read_cell(self, name: str, addr: int) -> tuple[int, int]:
        data, resp = await self._axi_rd(addr, f"{name} read")
        self._log(f"CELL {name}.read addr=0x{addr:08x} resp={resp_name(resp)} rdata=0x{data:08x}")
        return resp, data

    async def _write_cell(self, name: str, addr: int) -> int:
        resp = await self._axi_wr(addr, 0xA5A5_5A5A, f"{name} write")
        self._log(f"CELL {name}.write addr=0x{addr:08x} resp={resp_name(resp)}")
        return resp

    async def _probe_cell(self, name: str, addr: int) -> tuple[int, int, int]:
        """Read and write one cell in the drawn direction; return (rresp, rdata, bresp)."""
        if self.direction[name] == "write_first":
            bresp = await self._write_cell(name, addr)
            rresp, data = await self._read_cell(name, addr)
        else:
            rresp, data = await self._read_cell(name, addr)
            bresp = await self._write_cell(name, addr)
        return rresp, data, bresp

    async def run(self) -> None:
        sb = self.test.env.scoreboard
        dut = self.dut

        self._draw()
        self._mark("S1", "SETUP: bring-up, aperture, BAR window, vip")
        self.jtag = jtag = make_smu_jtag_tap(dut, self.cfg.jtag_period_ns)
        await jtag.reset_tap()
        await jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await jtag.step_tms(0)
        st, _ = await self._j2a(
            True,
            SMC_APERTURE_GLOBAL_BASE_REG,
            SMC_APERTURE_LOCAL_BASE,
            size=SMC_DBG_AXSIZE_4B,
            wstrb=0x0F,
        )
        sb.expect_eq("JTAG2AXI GLOBAL_BASE write", st, J2A_STATUS_SUCCESS)
        st, rb = await self._j2a(False, SMC_APERTURE_GLOBAL_BASE_REG, size=SMC_DBG_AXSIZE_4B)
        sb.expect_eq("JTAG2AXI GLOBAL_BASE read", st, J2A_STATUS_SUCCESS)
        sb.expect_eq(
            "SMC aperture GLOBAL_BASE=LOCAL_BASE", rb & 0xFFFF_FFFF, SMC_APERTURE_LOCAL_BASE
        )
        idcode = await jtag.read_idcode()
        if idcode != DTP_DEFAULT_IDCODE:
            raise AssertionError(f"IDCODE want 0x{DTP_DEFAULT_IDCODE:x} got 0x{idcode:08x}")
        gate = dut.tb_smc_jtag2axi_security_disable.value
        if not gate.is_resolvable or int(gate) & 1:
            raise AssertionError(f"SMC J2A gated: security_disable={gate}")
        self.master = await make_smu_axi_master(dut, dut.clk_smu_i, smc_primary_reset(dut))
        self._mark(
            "S1b", "PLIC and CLINT from ext_in past the fixed REGION_SIZE, before and after a widen"
        )
        await self._fixed_size_units(sb)

        self._mark("S2", "between-unit reads and writes")
        gap_obs = {}
        gap_exp = {}
        gap_names = []
        for i, addr in enumerate(self.gap_addrs):
            name = f"gap{i}"
            gap_names.append(name)
            resp, data, bresp = await self._probe_cell(name, addr)
            gap_obs[f"{name}.read"] = (resp, data)
            gap_exp[f"{name}.read"] = (RESP_DECERR, GAP_RDATA)
            gap_obs[f"{name}.write"] = bresp
            gap_exp[f"{name}.write"] = RESP_DECERR
        sb.expect_eq(
            "CHK-UNMAP-BETWEEN gap reads DECERR/0xBADCAB1E, gap writes DECERR "
            f"pinned first word 0x{self.gap_addrs[0]:08x} "
            f"drawn gap=[0x{self.gap_addrs[1]:08x},0x{self.gap_addrs[2]:08x}] "
            f"{self._drawn(*gap_names)}",
            gap_obs,
            gap_exp,
            evidence="CHK-UNMAP-BETWEEN",
        )

        self._mark("S3", "past-extent reads and writes")
        past_obs = {}
        past_exp = {}
        for name, addr, (want_rresp, want_rdata, want_bresp) in PAST_EXTENT_CELLS:
            resp, data, bresp = await self._probe_cell(name, addr)
            past_obs[f"{name}.read"] = (resp, data)
            past_exp[f"{name}.read"] = (want_rresp, want_rdata)
            past_obs[f"{name}.write"] = bresp
            past_exp[f"{name}.write"] = want_bresp
            self._log(
                f"CELL past-extent {name} addr=0x{addr:08x} declared "
                f"{resp_name(want_rresp)}/0x{want_rdata:08x}/{resp_name(want_bresp)}"
            )
        sb.expect_eq(
            "CHK-UNMAP-PAST-EXTENT reads and writes answer the generated map's response "
            f"{self._drawn(*(name for name, _, _ in PAST_EXTENT_CELLS))}",
            past_obs,
            past_exp,
            evidence="CHK-UNMAP-PAST-EXTENT",
        )

        self._mark(
            "S4", "aperture edge, M-mode and Xvisor windows and a word past both from ext_in"
        )
        win_obs = {}
        win_exp = {}
        for name, addr, want_rresp, want_bresp, want_reqs in (
            ("edge_in", EDGE_IN_ADDR, (RESP_DECERR, GAP_RDATA), RESP_DECERR, (1, 1)),
            ("edge_out", PAST_APERTURE_ADDR, RESP_DECERR, RESP_DECERR, (0, 0)),
            ("past_windows", PAST_WINDOWS_ADDR, RESP_DECERR, RESP_DECERR, (0, 0)),
            ("mmode", self.mmode_addr, RESP_DECERR, RESP_DECERR, (0, 0)),
            ("xvisor", self.xvisor_addr, RESP_DECERR, RESP_DECERR, (0, 0)),
        ):
            reads_before = self._smc_in_reads()
            writes_before = self._smc_in_writes()
            resp, data, bresp = await self._probe_cell(name, addr)
            reqs = (self._smc_in_reads() - reads_before, self._smc_in_writes() - writes_before)
            win_obs[f"{name}.read"] = (resp, data) if name == "edge_in" else resp
            win_obs[f"{name}.write"] = bresp
            win_obs[f"{name}.smc_in_ar_aw"] = reqs
            win_exp[f"{name}.read"] = want_rresp
            win_exp[f"{name}.write"] = want_bresp
            win_exp[f"{name}.smc_in_ar_aw"] = want_reqs
        sb.expect_eq(
            "CHK-UNMAP-MMODE-XVISOR the last word inside the aperture "
            f"(0x{EDGE_IN_ADDR:08x}) reaches smc_in with one read and one write request and "
            "answers DECERR/0xBADCAB1E and DECERR; the first word past it "
            f"(0x{PAST_APERTURE_ADDR:08x}), the M-mode and Xvisor windows and the unmapped word "
            f"0x{PAST_WINDOWS_ADDR:08x} answer DECERR to ext_in reads and writes with no smc_in "
            f"read or write request drawn mmode=0x{self.mmode_addr:08x} "
            f"xvisor=0x{self.xvisor_addr:08x} "
            f"{self._drawn('edge_in', 'edge_out', 'past_windows', 'mmode', 'xvisor')}",
            win_obs,
            win_exp,
            evidence="CHK-UNMAP-MMODE-XVISOR",
        )

        self._mark("S5", "clear INBOUND0")
        st, _ = await self._j2a(True, INBOUND0_FILTER_CONFIG, 0)
        sb.expect_eq("JTAG2AXI INBOUND0_CONFIG clear", st, J2A_STATUS_SUCCESS)

        self._mark("S6", "TIMEOUT: bounded waits and last state")
        bounds = {
            "j2a": f"{J2A_POLL_LIMIT} polls",
            "axi_rd": f"{AXI_TIMEOUT_NS}ns",
            "axi_wr": f"{AXI_TIMEOUT_NS}ns",
        }
        paths = []
        for site in SITES:
            if site not in self.last:
                raise AssertionError(f"bounded wait site {site} never ran")
            state = "EXPIRED" if site in self.expired else "ok"
            paths.append(
                f"{site}: bound={bounds[site]} {state} accesses={self.counts[site]} "
                f"last={self.last[site]}"
            )
        for line in paths:
            self._log(f"TIMEOUT-PATH {line}")
        self._log(
            f"CHK-TIMEOUT-PATHS: sites={len(paths)} expired={len(self.expired)} "
            f"j2a_accesses_counted_at_call_sites={self.counts['j2a']}"
        )
        sb.expect_eq(
            "expired TIMEOUT-PATH records", len(self.expired), 0, evidence="CHK_TIMEOUT_PATHS"
        )
        self.done = True
