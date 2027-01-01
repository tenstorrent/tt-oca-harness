# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Seeded probes of every SMC component-map row's past-extent span, gap and outside cells.

Spec sources: memmap.adoc Address Space Organization; the generated component map
(regs/gen/adoc/memory_map.adoc, regs/gen/py/smc_memory_map.py) Past Extent column;
smc.rdl ocah_gap_resp; smc_base_config.rdl REGION_SIZE, LOCAL_BASE, GLOBAL_BASE,
CLOCK_GATE_CONTROL; filter_ctrl.rdl reset words.

Every seed walks the four access sizes on both inbound ports at every row, gap and outside
class; the seed draws the offset, the read/write order and the walk order. A walked cell is a
probed one, not always a compared one: past the extent of a row inside the window only the 4-byte
answers are compared, and the 1-, 2- and 8-byte answers are printed.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from ._one_shot import _OneShot
from .smc_addr_map import (
    _COMPONENT_ROWS,
    AVS_CG_EN,
    CLOCK_GATE_CONTROL,
    CLOCK_GATE_CONTROL_RESET,
    GLOBAL_BASE_RESET,
    I2C_CG_EN,
    I3C_CG_EN,
    LOCAL_BASE_RESET,
    REGION_SIZE_RESET,
    TELEMETRY_CG_EN,
    UART_CG_EN,
    smc_addr,
)
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_gap_decode_response_test_seq import GAP_RESP
from .smc_output_fabric_vip_utils import (
    INBOUND0_END,
    INBOUND0_FILTER_CONFIG,
    INBOUND0_START,
    PASS_ALL_CONFIG,
)

_SMC_REG_PY = Path(__file__).resolve().parents[3] / "regs" / "gen" / "py"
if str(_SMC_REG_PY) not in sys.path:
    sys.path.insert(0, str(_SMC_REG_PY))

from smc_reg import (  # noqa: E402
    FILTER_CTRL_END_ADDR_REG_DEFAULT,
    FILTER_CTRL_FILTER_CONFIG_REG_DEFAULT,
    FILTER_CTRL_START_ADDR_REG_DEFAULT,
)

AXI_RESP_OKAY = 0
AXI_RESP_SLVERR = 2
AXI_RESP_DECERR = 3
_RESP_NAMES = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR", None: "none"}
_RESP_CODES = {"SLVERR": AXI_RESP_SLVERR, "DECERR": AXI_RESP_DECERR}
WRITE_PATTERN = 0x5AA5_A55A_A5A5_5A5A
PASS_ALL_END = 0x00FF_FFFF_FFFF_FFFF
FUSE_WAIT_BOUND_SMC_CYCLES = 200_000
SIZES = (1, 2, 4, 8)
PORTS = ("SEP", "SYS")
ORDERS = ("RW", "WR")
# The cells walked at every row, gap and outside class.
SIZE_PORTS = tuple((size, port) for size in SIZES for port in PORTS)
OUTSIDE_CLASSES = 8

GLOBAL_BASE_REG = smc_addr("SMC_TOP_SMC_BASE_CONFIG_GLOBAL_BASE_BASE_ADDR")
LOCAL_BASE_REG = smc_addr("SMC_TOP_SMC_BASE_CONFIG_LOCAL_BASE_BASE_ADDR")
REGION_SIZE_REG = smc_addr("SMC_TOP_SMC_BASE_CONFIG_REGION_SIZE_BASE_ADDR")
MMODE_OFFSET = smc_addr("SMC_TOP_MMODE_REGION_BASE_ADDR") - LOCAL_BASE_RESET
XVISOR_OFFSET = smc_addr("SMC_TOP_XVISOR_REGION_BASE_ADDR") - LOCAL_BASE_RESET
REMAP_END_OFFSET = XVISOR_OFFSET + smc_addr("SMC_TOP_XVISOR_REGION_SIZE")
# The clock-gate enables of the windows memmap.adoc says answer SLVERR while gated.
GATED_WINDOW_ENABLES = (
    ("I2C", I2C_CG_EN),
    ("UART", UART_CG_EN),
    ("I3C", I3C_CG_EN),
    ("AVS", AVS_CG_EN),
    ("TELEMETRY", TELEMETRY_CG_EN),
)

# The rows and gaps the walk visits are counted from the generated component map at setup,
# so a unit added, resized or removed there moves the walk with it. A row whose Past Extent
# column forwards the access to another subsystem or leaves it to the adopter states no SMC
# response; the walk leaves it out. The rows beyond BASE + REGION_SIZE are named, since the
# inbound window, not the row, answers them.
PAST_ROWS_ANSWERED_ELSEWHERE = ("dtp_ctrl_reg", "smc_external")
PAST_ROWS_BEYOND = (
    "smc_cluster_plic",
    "smc_cluster_clint",
    "smc_cluster_core0_beu",
    "smc_cluster_core1_beu",
    "smc_cluster_core2_beu",
    "smc_cluster_core3_beu",
)
# The one gap beyond the window is the space after the Xvisor region.
GAPS_BEYOND = 1

# Step 2, the draw, takes no simulation time and is not stamped.
_STEPS = ("S1", "S3", "S4", "S5", "S6")
_CHECKERS = (
    ("CHK-MRR-GATE-CLEAR", "S1"),
    ("CHK-MRR-PAST-EXTENT", "S3"),
    ("CHK-MRR-GAP", "S4"),
    ("CHK-MRR-OUTSIDE-WINDOWS", "S5"),
)


def _unit(row: dict) -> str:
    return row["key"].rsplit(":", 1)[-1]


class _Cell:
    """One probe point of the walk: a read and a write of ``size`` bytes at ``addr``."""

    def __init__(self, kind, name, addr, size, port, order, inside, compare_data):
        self.want_rresp = AXI_RESP_DECERR
        self.want_bresp = AXI_RESP_DECERR
        self.kind = kind
        self.name = name
        self.unit = name.rsplit(".", 1)[0]
        self.addr = addr
        self.size = size
        self.port = port
        self.order = order
        self.inside = inside
        self.compare_data = compare_data
        self.rresp: int | None = None
        self.rdata = 0
        self.bresp: int | None = None

    def drawn(self) -> str:
        return f"{self.name}@0x{self.addr:x}/{self.size}B/{self.port}/{self.order}"


class smc_map_row_response_matrix_test_seq(SmcCsrSeq):
    """Walk every size and port at every past-extent row, gap and outside class."""

    def __init__(self, name: str = "smc_map_row_response_matrix_test_seq", *, seed: int) -> None:
        super().__init__(name)
        self.seed = seed
        self.rng = random.Random(self.seed)
        self._stamps: list[tuple[str, int]] = []
        self._chk_marks: list[tuple[str, int]] = []
        self.fuse_state = "not waited"
        self.walk_accesses = 0
        self.expected_walk = 0
        # Per step the (row, gap or class; AxSIZE; port) cells the walk has probed.
        self.visited: dict[str, set[tuple[str, int, str]]] = {
            "ROW": set(),
            "GAP": set(),
            "OUT": set(),
        }
        self.row_cells: list[_Cell] = []
        self.gap_cells: list[_Cell] = []
        self.out_cells: list[_Cell] = []
        self.past_rows: list[dict] = []
        self.gaps: list[tuple[str, int, int, bool]] = []
        self.n_past_inside = 0
        self.region_size = REGION_SIZE_RESET

    # -- plumbing ---------------------------------------------------------

    def _mark(self, step: str) -> None:
        self._stamps.append((step, int(get_sim_time("ps"))))

    def _chk(self, chk_id: str, text: str) -> None:
        cocotb.log.info("%s: %s", chk_id, text)
        self._chk_marks.append((chk_id, int(get_sim_time("ps"))))

    def _sequencer(self, port: str):
        agent = {"SEP": self.env.sys_axi_agent, "SYS": self.env.sys_in_axi_agent}[port]
        return agent.sequencer

    async def _access(self, cell: _Cell, op: SmcSysAxiOp, compare_resp: bool) -> SmcSysAxiItem:
        item = SmcSysAxiItem(f"{cell.port.lower()}_{cell.name}_{op.name}")
        item.op = op
        item.addr = cell.addr
        item.length = cell.size
        item.wdata = WRITE_PATTERN & ((1 << (8 * cell.size)) - 1)
        item.expected = None
        item.allow_error = True
        if compare_resp:
            item.expect_error = True
            item.expected_resp = cell.want_rresp if op == SmcSysAxiOp.READ else cell.want_bresp
        await _OneShot(item, f"{cell.port.lower()}_{cell.name}_{op.name}_os").start(
            self._sequencer(cell.port)
        )
        self.accesses += 1
        self.walk_accesses += 1
        assert item.resp_code is not None, f"{cell.drawn()} {op.name}: no response recorded"
        return item

    async def _probe(self, cell: _Cell, compare_resp: bool) -> None:
        """Read and write ``cell`` in its drawn order; record both answers.

        A compared cell is held to the exact read and write codes its row states.
        """
        if not compare_resp or AXI_RESP_DECERR in (cell.want_rresp, cell.want_bresp):
            self.env.axi_monitor.expected_decerr_addrs.add(cell.addr)
        ops = (
            (SmcSysAxiOp.READ, SmcSysAxiOp.WRITE)
            if cell.order == "RW"
            else (SmcSysAxiOp.WRITE, SmcSysAxiOp.READ)
        )
        for op in ops:
            item = await self._access(cell, op, compare_resp)
            if op == SmcSysAxiOp.READ:
                cell.rresp = item.resp_code
                cell.rdata = item.rdata & ((1 << (8 * cell.size)) - 1)
            else:
                cell.bresp = item.resp_code
        if compare_resp:
            assert cell.rresp == cell.want_rresp, (
                f"{cell.drawn()}: rresp {_RESP_NAMES[cell.rresp]}, want "
                f"{_RESP_NAMES[cell.want_rresp]} (rdata 0x{cell.rdata:x}; drawn={cell.drawn()})"
            )
            assert cell.bresp == cell.want_bresp, (
                f"{cell.drawn()}: bresp {_RESP_NAMES[cell.bresp]}, want "
                f"{_RESP_NAMES[cell.want_bresp]} (drawn={cell.drawn()})"
            )

    def _compare_data(self, cell: _Cell, want: int) -> None:
        assert cell.rdata == want, (
            f"{cell.drawn()}: rdata 0x{cell.rdata:08x}, want 0x{want:08x} (drawn={cell.drawn()})"
        )

    def _draw_point(self, first: int, last: int, size: int) -> int:
        """An address aligned to ``size`` with the whole access inside [first, last]."""
        lo = (first + size - 1) // size
        hi = (last + 1 - size) // size
        assert lo <= hi, f"no {size}-byte point in 0x{first:x}..0x{last:x}"
        addr = size * self.rng.randint(lo, hi)
        assert addr % size == 0 and first <= addr and addr + size - 1 <= last
        return addr

    # -- table ------------------------------------------------------------

    def _build_tables(self) -> None:
        window_end = LOCAL_BASE_RESET + self.region_size
        rows = sorted(_COMPONENT_ROWS, key=lambda r: r["base"])
        stated = [r for r in rows if r["past_response"] is not None]
        elsewhere = tuple(
            _unit(r) for r in stated if r["past_response"]["rresp"] in ("FORWARD", "ADOPTER")
        )
        assert elsewhere == PAST_ROWS_ANSWERED_ELSEWHERE, (
            f"rows whose Past Extent the SMC does not answer: {elsewhere}"
        )
        self.past_rows = [r for r in stated if _unit(r) not in PAST_ROWS_ANSWERED_ELSEWHERE]
        beyond = [_unit(r) for r in self.past_rows if r["end"] >= window_end]
        assert tuple(beyond) == PAST_ROWS_BEYOND, f"rows beyond BASE + REGION_SIZE: {beyond}"
        inside = [r for r in self.past_rows if r["end"] < window_end]
        assert inside, "no past-extent row inside the window"
        self.n_past_inside = len(inside)
        cocotb.log.info(
            "INFO-MAP-ROWS: %d rows state an SMC Past Extent response (%d inside the window, "
            "%d beyond BASE + REGION_SIZE), from the generated component map",
            len(self.past_rows),
            len(inside),
            len(beyond),
        )
        for row in self.past_rows:
            past = row["past_response"]
            assert past["rresp"] in _RESP_CODES and past["bresp"] in _RESP_CODES, (
                f"{_unit(row)}: Past Extent {past['text']}"
            )
            if _unit(row) in PAST_ROWS_BEYOND:
                # Beyond BASE + REGION_SIZE the inbound window answers, whatever the row states.
                assert (past["rresp"], past["bresp"]) == ("DECERR", "DECERR"), (
                    f"{_unit(row)}: Past Extent {past['text']}"
                )
            assert row["base"] + row["occupied_size"] <= row["end"], f"{_unit(row)}: no span"
        gaps = []
        for prev, nxt in zip(rows, rows[1:]):
            if nxt["base"] > prev["end"] + 1:
                first, last = prev["end"] + 1, nxt["base"] - 1
                name = f"GAP_{_unit(prev)}_{_unit(nxt)}"
                gaps.append((name, first, last, last < window_end))
        n_in = sum(1 for g in gaps if g[3])
        assert n_in, "no gap between unit apertures inside the window"
        assert len(gaps) - n_in == GAPS_BEYOND, f"{len(gaps) - n_in} gaps beyond the window"
        cocotb.log.info(
            "INFO-MAP-GAPS: %d gaps between unit apertures inside the window, %d beyond, "
            "from the generated component map: %s",
            n_in,
            len(gaps) - n_in,
            " ".join(f"{g[0]}@0x{g[1]:x}-0x{g[2]:x}" for g in gaps),
        )
        assert all(g[1] >= window_end for g in gaps if not g[3]), "a gap straddles the window"
        beyond_gap = next(g for g in gaps if not g[3])
        assert beyond_gap[1] == LOCAL_BASE_RESET + REMAP_END_OFFSET, (
            f"gap beyond the window starts at 0x{beyond_gap[1]:x}, not after the Xvisor region"
        )
        self.gaps = gaps

    def _cell(self, kind, name, first, last, size, inside, port) -> _Cell:
        addr = self._draw_point(first, last, size)
        order = self.rng.choice(ORDERS)
        compare_data = inside and size == 4
        return _Cell(kind, name, addr, size, port, order, inside, compare_data)

    def _draw(self) -> str:
        for row in self.past_rows:
            first = row["base"] + row["occupied_size"]
            last = row["end"]
            unit = _unit(row)
            inside = unit not in PAST_ROWS_BEYOND
            for size, port in SIZE_PORTS:
                cell = self._cell("ROW", f"{unit}.{size}B", first, last, size, inside, port)
                cell.want_rresp = _RESP_CODES[row["past_response"]["rresp"]]
                cell.want_bresp = _RESP_CODES[row["past_response"]["bresp"]]
                self.row_cells.append(cell)
        for name, first, last, inside in self.gaps:
            for size, port in SIZE_PORTS:
                self.gap_cells.append(
                    self._cell("GAP", f"{name}.{size}B", first, last, size, inside, port)
                )
        classes = (
            ("BELOW_BOTH", 0, GLOBAL_BASE_RESET - 1),
            ("BETWEEN", GLOBAL_BASE_RESET + REMAP_END_OFFSET, LOCAL_BASE_RESET - 1),
            ("ABOVE_BOTH", LOCAL_BASE_RESET + 0x1000_0000, (1 << 32) - 1),
            ("ABOVE_4GIB", 1 << 32, (1 << 56) - 1),
        )
        pinned_classes = (
            ("REGION_END_LOCAL", LOCAL_BASE_RESET + self.region_size),
            ("REGION_END_GLOBAL", GLOBAL_BASE_RESET + self.region_size),
            ("XVISOR_LOCAL", LOCAL_BASE_RESET + XVISOR_OFFSET),
            ("XVISOR_GLOBAL", GLOBAL_BASE_RESET + XVISOR_OFFSET),
        )
        assert self.region_size == MMODE_OFFSET, (
            f"REGION_SIZE 0x{self.region_size:x} is not the M-mode region offset "
            f"0x{MMODE_OFFSET:x}, so BASE + REGION_SIZE is not its first word"
        )
        assert len(classes) + len(pinned_classes) == OUTSIDE_CLASSES
        for size, port in SIZE_PORTS:
            for name, first, last in classes:
                self.out_cells.append(
                    self._cell("OUT", f"{name}.{size}B", first, last, size, False, port)
                )
            for name, addr in pinned_classes:
                self.out_cells.append(
                    self._cell("OUT", f"{name}.{size}B", addr, addr + size - 1, size, False, port)
                )
        for cells in (self.row_cells, self.gap_cells, self.out_cells):
            self.rng.shuffle(cells)
        self.expected_walk = 2 * (len(self.row_cells) + len(self.gap_cells) + len(self.out_cells))
        table = "; ".join(c.drawn() for c in self.row_cells + self.gap_cells + self.out_cells)
        cocotb.log.info("RAND-SEED: %d; RAND-DRAW: %s", self.seed, table)
        return table

    # -- steps ------------------------------------------------------------

    async def _s1(self) -> str:
        await self.wait_fuse_sense_done(FUSE_WAIT_BOUND_SMC_CYCLES)
        dut = cocotb.top
        states = []
        for name in ("tb_fuse_sense_done", "tb_fuse_reset_n", "tb_rst_warm_smc_clk_n"):
            sig = getattr(dut, name)
            assert sig.value.is_resolvable, f"{name} is X/Z after the wait"
            states.append(f"{name}={int(sig.value)}")
        self.fuse_state = ",".join(states)
        bases = []
        for label, addr, want in (
            ("REGION_SIZE", REGION_SIZE_REG, REGION_SIZE_RESET),
            ("LOCAL_BASE", LOCAL_BASE_REG, LOCAL_BASE_RESET),
            ("GLOBAL_BASE", GLOBAL_BASE_REG, GLOBAL_BASE_RESET),
        ):
            got = await self.csr_read(label, addr, expected=want, length=8)
            assert got == want, f"{label} reads 0x{got:x}, reset 0x{want:x}"
            bases.append(f"{label}=0x{got:X}")
        self.region_size = REGION_SIZE_RESET
        cg = await self.csr_read("CLOCK_GATE_CONTROL", CLOCK_GATE_CONTROL)
        enables = []
        for name, mask in GATED_WINDOW_ENABLES:
            assert (cg & mask) == 0, (
                f"CLOCK_GATE_CONTROL 0x{cg:08x}: {name} enable set before the walk"
            )
            enables.append(f"{name}=0")
        # smc_map_row_response_cg counts only while inbound entry 0 has been written
        # since tb_fcov_gate rose: the pass-all writes below are inside the window,
        # the S6 restore is not.
        cocotb.top.tb_fcov_gate.value = 1
        cocotb.log.info("CTRL-FCOV-GATE: rise %d ps", get_sim_time("ps"))
        for label, addr, value in (
            ("START", INBOUND0_START, 0),
            ("END", INBOUND0_END, PASS_ALL_END),
            ("CONFIG", INBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG),
        ):
            await self.csr_write(f"INBOUND0_{label}_PASS_ALL", addr, value, length=8)
        for label, addr, value in (
            ("START", INBOUND0_START, 0),
            ("END", INBOUND0_END, PASS_ALL_END),
            ("CONFIG", INBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG),
        ):
            got = await self.csr_read(f"INBOUND0_{label}_RB", addr, expected=value, length=8)
            assert got == value, f"inbound entry 0 {label} reads 0x{got:x}, wrote 0x{value:x}"
        probe = SmcSysAxiItem("sys_ADMIT_PROBE")
        probe.op = SmcSysAxiOp.READ
        probe.addr = LOCAL_BASE_RESET
        probe.length = 4
        probe.allow_error = True
        await _OneShot(probe, "sys_ADMIT_PROBE_os").start(self._sequencer("SYS"))
        self.accesses += 1
        assert probe.resp_code == AXI_RESP_OKAY, (
            f"SYS_IN read of 0x{LOCAL_BASE_RESET:08x} with entry 0 pass-all answered "
            f"{_RESP_NAMES[probe.resp_code]}, want OKAY"
        )
        self.cg_text = (
            f"CLOCK_GATE_CONTROL=0x{cg:08X} (reset 0x{CLOCK_GATE_CONTROL_RESET:08X}): "
            f"{', '.join(enables)}, so no compared cell lies in a gated window; "
            f"{', '.join(bases)} at their reset words; inbound entry 0 pass-all read back and "
            f"a SYS_IN read of 0x{LOCAL_BASE_RESET:08X} answered OKAY; {self.fuse_state}"
        )
        self._build_tables()
        return self.cg_text

    def _visit(self, cell: _Cell) -> None:
        self.visited[cell.kind].add((cell.unit, cell.size, cell.port))

    def _require_walked(self, kind: str, units: list[str]) -> None:
        """Every one of ``units`` was probed at every size on both ports, and nothing else."""
        want = {(unit, size, port) for unit in units for size, port in SIZE_PORTS}
        got = self.visited[kind]
        assert got == want, (
            f"{kind} walk: not probed {sorted(want - got)}, unexpected {sorted(got - want)}"
        )

    async def _s3_rows(self) -> str:
        parts = []
        printed = []
        for cell in self.row_cells:
            row = next(r for r in self.past_rows if _unit(r) == cell.unit)
            if cell.inside and cell.size != 4:
                await self._probe(cell, compare_resp=False)
                printed.append(
                    f"{cell.drawn()} rresp={_RESP_NAMES[cell.rresp]} rdata=0x{cell.rdata:x} "
                    f"bresp={_RESP_NAMES[cell.bresp]}"
                )
            else:
                await self._probe(cell, compare_resp=True)
                want = f"{_RESP_NAMES[cell.want_rresp]}/{_RESP_NAMES[cell.want_bresp]}"
                if cell.compare_data:
                    self._compare_data(cell, row["past_response"]["rdata"])
                    parts.append(
                        f"{cell.drawn()} {_RESP_NAMES[cell.want_rresp]}/0x{cell.rdata:08X}/"
                        f"{_RESP_NAMES[cell.want_bresp]}"
                    )
                else:
                    parts.append(f"{cell.drawn()} {want} rdata=0x{cell.rdata:x} printed")
            self._visit(cell)
        self._require_walked("ROW", [_unit(r) for r in self.past_rows])
        return (
            f"{len(self.past_rows)} rows visited ({self.n_past_inside} inside the window, "
            f"{len(PAST_ROWS_BEYOND)} beyond BASE + REGION_SIZE), each with a point of "
            f"{', '.join(str(n) for n in SIZES)} bytes on SEP_IN and on SYS_IN; compared drawn="
            + "; ".join(parts)
            + "; printed, not compared drawn="
            + ("; ".join(printed) if printed else "none")
        )

    async def _s4_gaps(self) -> str:
        parts = []
        for cell in self.gap_cells:
            await self._probe(cell, compare_resp=True)
            if cell.compare_data:
                self._compare_data(cell, GAP_RESP[1])
                parts.append(f"{cell.drawn()} DECERR/0x{cell.rdata:08X}/DECERR")
            else:
                where = "inside" if cell.inside else "beyond"
                parts.append(
                    f"{cell.drawn()} DECERR/DECERR ({where}) rdata=0x{cell.rdata:x} printed"
                )
            self._visit(cell)
        self._require_walked("GAP", [g[0] for g in self.gaps])
        return (
            f"{len(self.gaps)} gaps visited, each with a point of every size on both ports; drawn="
            + "; ".join(parts)
        )

    async def _s5_outside(self) -> str:
        parts = []
        for cell in self.out_cells:
            await self._probe(cell, compare_resp=True)
            parts.append(f"{cell.drawn()} DECERR/DECERR rdata=0x{cell.rdata:x} printed")
            self._visit(cell)
        outside = {c.unit for c in self.out_cells}
        assert len(outside) == OUTSIDE_CLASSES, f"outside classes {sorted(outside)}"
        self._require_walked("OUT", sorted(outside))
        return (
            f"{OUTSIDE_CLASSES} outside classes on SEP_IN and SYS_IN at every size all DECERR; "
            "drawn=" + "; ".join(parts)
        )

    async def _s6_restore(self) -> None:
        for label, addr, want in (
            ("CONFIG", INBOUND0_FILTER_CONFIG, FILTER_CTRL_FILTER_CONFIG_REG_DEFAULT),
            ("END", INBOUND0_END, FILTER_CTRL_END_ADDR_REG_DEFAULT),
            ("START", INBOUND0_START, FILTER_CTRL_START_ADDR_REG_DEFAULT),
        ):
            await self.csr_write(f"INBOUND0_{label}_RESTORE", addr, want, length=8)
        for label, addr, want in (
            ("CONFIG", INBOUND0_FILTER_CONFIG, FILTER_CTRL_FILTER_CONFIG_REG_DEFAULT),
            ("END", INBOUND0_END, FILTER_CTRL_END_ADDR_REG_DEFAULT),
            ("START", INBOUND0_START, FILTER_CTRL_START_ADDR_REG_DEFAULT),
        ):
            got = await self.csr_read(f"INBOUND0_{label}_RESTORE_RB", addr, expected=want, length=8)
            assert got == want, f"inbound entry 0 {label} reads 0x{got:x}, reset 0x{want:x}"
        assert self.walk_accesses == self.expected_walk, (
            f"walk issued {self.walk_accesses} accesses, drawn table holds {self.expected_walk}"
        )

    async def body(self) -> None:
        try:
            text = await self._s1()
            self._mark("S1")
            self._chk("CHK-MRR-GATE-CLEAR", text)

            self._draw()

            text = await self._s3_rows()
            self._mark("S3")
            self._chk("CHK-MRR-PAST-EXTENT", text)

            text = await self._s4_gaps()
            self._mark("S4")
            self._chk("CHK-MRR-GAP", text)

            text = await self._s5_outside()
            self._mark("S5")
            self._chk("CHK-MRR-OUTSIDE-WINDOWS", text)
        finally:
            # A compare that fails inside a step leaves it with the exception; the
            # gate is written after the next clock edge.
            await RisingEdge(cocotb.top.clk_smc_i)
            cocotb.top.tb_fcov_gate.value = 0
            cocotb.log.info("CTRL-FCOV-GATE: fall %d ps", get_sim_time("ps"))

        await self._s6_restore()
        self._mark("S6")

    def log_timeout_paths(self) -> None:
        cocotb.log.info(
            "CHK-TIMEOUT-PATHS: wait_fuse_sense_done sub-waits tb_fuse_sense_done, "
            "tb_fuse_reset_n, tb_rst_warm_smc_clk_n each bounded %d clk_smc_i rises, last "
            "observed %s; %d AXI accesses each bounded by the driver timeout %d ns "
            "(allow_timeout False), all answered; no other wait",
            FUSE_WAIT_BOUND_SMC_CYCLES,
            self.fuse_state,
            self.accesses,
            self.cfg.axi_timeout_ns,
        )

    def nonvac_fence(self) -> None:
        ids = tuple(s for s, _ in self._stamps)
        assert ids == _STEPS, f"step ids {ids}, want {_STEPS}"
        times = [t for _, t in self._stamps]
        assert all(b > a for a, b in zip(times, times[1:])), f"step stamps not increasing: {times}"
        chk_ids = tuple(c for c, _ in self._chk_marks)
        assert chk_ids == tuple(c for c, _ in _CHECKERS), f"checker lines {chk_ids}"
        stamp_of = dict(self._stamps)
        for (chk_id, when), (_, step) in zip(self._chk_marks, _CHECKERS):
            assert when >= stamp_of[step], f"{chk_id} printed before its step {step} stamp"
        cells = len(SIZE_PORTS)
        assert len(self.visited["ROW"]) == cells * len(self.past_rows)
        assert len(self.visited["GAP"]) == cells * len(self.gaps)
        assert len(self.visited["OUT"]) == cells * OUTSIDE_CLASSES
        assert self.walk_accesses == self.expected_walk
        cocotb.log.info(
            "CHK-NONVAC: ordered fence SETUP<PAST_EXTENT<GAPS<OUTSIDE<RESTORE; checker "
            "lines %s; row cells %d, gap cells %d, outside cells %d visited (%d size and port cells "
            "each); walk accesses %d == %d; "
            "stamps %s",
            ",".join(chk_ids),
            len(self.visited["ROW"]),
            len(self.visited["GAP"]),
            len(self.visited["OUT"]),
            cells,
            self.walk_accesses,
            self.expected_walk,
            ",".join(f"{s}={t}" for s, t in self._stamps),
        )
