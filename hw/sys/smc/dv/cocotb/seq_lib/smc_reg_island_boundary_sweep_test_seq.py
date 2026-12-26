# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Boundary sweep of the 23 SMC register islands that declare a past-extent response.

Sources: smc.rdl (ocah_past_extent_resp), regs/gen/adoc/memory_map.adoc, regs/gen/py memory map.

Per island four words are probed over SEP_IN: the first word, the last decoded word, the first
past-extent word and the aperture-end word. Every address is derived from the generated memory
map and compared with the island table before the first probe. Past the decoded extent an island
answers the response its RDL declares (doc/trm/src/memory_map.adoc, Address Ownership): DECERR
with read data 0xBADCAB1E where a demux finds no window, SLVERR with read data 0 from a
generated register block that owns its whole page, SLVERR with read data 0xBADCAB1E from the
error responder of a vendored block's page (the DMA).
"""

from __future__ import annotations

import os
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import (
    CLOCK_GATE_CONTROL,
    CLOCK_GATE_CONTROL_RESET,
    GLOBAL_BASE_RESET,
    LOCAL_BASE_RESET,
    REGION_SIZE_RESET,
    _component_row,
    generated_decoded_extent,
    generated_past_extent_resp,
    generated_window,
    smc_addr,
)
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_decode_probe_utils import SmcDecodeProbeSeq

_SMC_REG_PY = Path(__file__).resolve().parents[3] / "regs" / "gen" / "py"
if str(_SMC_REG_PY) not in sys.path:
    sys.path.insert(0, str(_SMC_REG_PY))

import smc_reg  # noqa: E402

AXI_RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
OKAY, SLVERR, DECERR = 0, 2, 3
PAST_DATA = SmcCsrSeq.ERR_SLAVE_SIGNATURE
ISLAND_COUNT = 23
REGION_SIZE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_REGION_SIZE_BASE_ADDR")
LOCAL_BASE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_LOCAL_BASE_BASE_ADDR")
GLOBAL_BASE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_GLOBAL_BASE_BASE_ADDR")

STEP_ORDER = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S10")
CHK_STEP = (
    ("CHK-ISL-SETUP-GOLDENS", "S1"),
    ("CHK-ISL-FIRST-WORD-WRITE-OKAY", "S3"),
    ("CHK-ISL-LAST-DECODED-WORD-WRITE-OKAY", "S5"),
    ("CHK-ISL-PASTEXT-READ-RESP", "S6"),
    ("CHK-ISL-PASTEXT-WRITE-RESP", "S7"),
    ("CHK-ISL-PASTEXT-NOCHANGE", "S8"),
    ("CHK-ISL-TABLE", "S9"),
)
FENCE_TERMS = (
    "SETUP-GOLDENS < FIRST-WORD-WRITE-OKAY < LAST-DECODED-WORD-WRITE-OKAY < "
    "PASTEXT-READ-RESP < PASTEXT-WRITE-RESP < "
    "PASTEXT-NOCHANGE < TABLE"
)

RW = "rw"
HOLE = "hole"
# A decoded word with no software-writable bit (sw=r) that takes a write: OKAY, value held.
RO_HELD = "ro-held"


@dataclass(frozen=True)
class Island:
    """Island table row: offsets from BASE and the nature of the first and last word."""

    name: str
    unit: str
    first: int
    last: int
    past: int
    end: int
    first_nature: str
    last_nature: str
    write_resp: int
    past_data: int = PAST_DATA
    # Bytes at the end of the decoded extent that lie in the last sub-block's window but past
    # its registers: the sub-block answers them with its own past-extent response.
    window_tail: int = 0
    # Size of the island's own window when its sub-block does not run to the next sub-block's
    # base; the aperture-end word is then the last word of that window. 0 takes the generated
    # window end.
    window: int = 0


_D = DECERR
_S = SLVERR
# smc_efuse_wrap.rdl gives efuse_interface_ctrl a 1 KiB window; the 1 KiB between it and the
# shadow map belongs to no sub-block and answers the wrapper's between-sub-blocks response.
EFUSE_IF_WINDOW = 0x400
ISLANDS = (
    Island("C0_WDT", "smc_cluster_wdt_wrap.core0_wdt", 0x0, 0x20, 0x24, 0x3FC, RW, RW, _D),
    Island("C1_WDT", "smc_cluster_wdt_wrap.core1_wdt", 0x400, 0x420, 0x424, 0x7FC, RW, RW, _D),
    Island("C2_WDT", "smc_cluster_wdt_wrap.core2_wdt", 0x800, 0x820, 0x824, 0xBFC, RW, RW, _D),
    Island("C3_WDT", "smc_cluster_wdt_wrap.core3_wdt", 0xC00, 0xC20, 0xC24, 0xFFC, RW, RW, _D),
    Island("DFX", "dfx_ctrl", 0x17000, 0x17014, 0x17018, 0x17FFC, "ro(sw=r)", RW, _S, 0),
    Island("DMA", "dma_ctrl", 0x38000, 0x3814C, 0x38150, 0x38FFC, RW, RW, _S),
    Island(
        "ZEROER",
        "zeroer_ctrl",
        0x11000,
        0x11014,
        0x11018,
        0x11FFC,
        RW,
        "ro(rd_swacc/wr_swacc side effect)",
        _S,
        0,
    ),
    Island("CPUCTRL", "smc_cpu_ctrl", 0x39000, 0x392BC, 0x392C0, 0x39FFC, RW, RW, _S, 0),
    # RESET: the last decoded word is ISOLATE_REQ_ACK_CAPTURE (0xCC, sw=r), a capture of
    # isolate_req_ack_i that only the isolation sequence writes (reset_unit.rdl).
    Island(
        "RESET",
        "smc_reset_unit",
        0x2000,
        0x20CC,
        0x20D0,
        0x2FFC,
        HOLE,
        RO_HELD,
        _S,
        0,
    ),
    # MISC: ndm_reset's 0x10 window holds three registers (0x200-0x20B); 0x20C is past them and
    # answers SLVERR (misc_wrap.rdl), so the last decoded word is NDMRESET_CLUSTER_COUNT at 0x208.
    Island(
        "MISC", "smc_misc_wrap", 0xD000, 0xD208, 0xD210, 0xDFFC, RW, "ro(sw=r)", _D, window_tail=4
    ),
    # GPIO: the interrupt summary's 0x20 window at 0x800 holds its registers up to 0x81B; 0x81C is
    # past them and answers SLVERR (gpio_intr_summary.rdl), so the last decoded word is ACTIVE[2].
    Island(
        "GPIO",
        "gpio_intf_wrap",
        0x3000,
        0x3818,
        0x3820,
        0x3FFC,
        RW,
        "ro(sw=r)",
        _D,
        window_tail=4,
    ),
    Island(
        "AVS",
        "smc_avsbus_controller",
        0x4000,
        0x4058,
        0x405C,
        0x4FFC,
        "ro(sw=w AVS command trigger)",
        RW,
        _S,
        0,
    ),
    # I2C: i2c_ctrl_regs' 0x10 window at 0xE00 holds three registers (0xE00-0xE0B); 0xE0C is
    # past them and answers SLVERR (i2c_wrap.rdl), so the last decoded word is at 0xE08.
    Island(
        "I2C",
        "smc_i2c_wrap",
        0x5000,
        0x5E08,
        0x5E10,
        0x5FFC,
        "ro(not specified)",
        "ro(not specified)",
        _D,
        window_tail=4,
    ),
    Island(
        "EFUSE_MAP",
        "smc_efuse_wrap.smc_efuse_map",
        0x7800,
        0x78FC,
        0x7900,
        0x7FFC,
        "ro(woset lock bits)",
        RW,
        _S,
    ),
    Island(
        "EFUSE_IF",
        "smc_efuse_wrap.efuse_interface_ctrl",
        0x7000,
        0x7020,
        0x7024,
        0x73FC,
        "ro(sw=w singlepulse error-clear triggers)",
        RW,
        _S,
        0,
        window=EFUSE_IF_WINDOW,
    ),
    Island(
        "TELEM",
        "smc_telemetry_receiver_wrap",
        0x9000,
        0x92FC,
        0x9300,
        0x9FFC,
        "ro(not specified)",
        "ro(not specified)",
        _D,
    ),
    Island(
        "OCTS",
        "smc_system_timer_octs",
        0xA000,
        0xA020,
        0xA024,
        0xAFFC,
        "ro(singlepulse start trigger)",
        RW,
        _S,
        0,
    ),
    Island("BASECFG", "smc_base_config", 0x10000, 0x1004C, 0x10050, 0x10FFC, RW, RW, _S, 0),
    Island("ALIAS", "smc_alias_remap_wrap", 0x12000, 0x120FC, 0x12100, 0x12FFC, RW, HOLE, _D),
    Island("MREMAP_OUT", "smc_mmode_remap_wrap", 0x13000, 0x1303C, 0x13040, 0x13FFC, RW, RW, _D),
    Island("XREMAP_OUT", "smc_xvisor_remap_wrap", 0x14000, 0x1403C, 0x14040, 0x14FFC, RW, RW, _D),
    Island(
        "INFLT",
        "smc_inbound_filter_ctrl_wrap",
        0x15000,
        0x151FC,
        0x15200,
        0x15FFC,
        "ro(woset lock field)",
        HOLE,
        _D,
    ),
    Island(
        "OUTFLT",
        "smc_outbound_filter_ctrl_wrap",
        0x16000,
        0x161FC,
        0x16200,
        0x16FFC,
        "ro(woset lock field)",
        HOLE,
        _D,
    ),
)


def _writable(nature: str) -> bool:
    return nature in (RW, HOLE, RO_HELD)


# Per-register field tables of the generated register module (`regs/gen/py/
# smc_reg.py`, from the same RDL as the memory map): absolute address -> field
# rows of (name, lsb, msb, sw, hw, onwrite, onread, singlepulse, volatile, reset).
def _register_fields() -> dict[int, list[tuple]]:
    fields: dict[int, list[tuple]] = {}
    for name, addr in vars(smc_reg).items():
        if not name.endswith("_REG_ADDR") or not isinstance(addr, int):
            continue
        reg_type = getattr(smc_reg, name[: -len("_REG_ADDR")] + "_REG_TYPE", None)
        rows = getattr(smc_reg, f"{reg_type}_REG_FIELDS", None)
        if rows is not None:
            fields[addr] = list(rows)
    return fields


REG_FIELDS = _register_fields()
# Register types whose sw-writable fields are plain storage the pattern write may use.
PATTERN_TYPES = ("SCRATCH_SCRATCH",)
PROBE_SIZES = (1, 2, 4, 8)


def _no_read_side_effect(addr: int) -> bool:
    rows = REG_FIELDS.get(addr)
    return rows is not None and all("r" in row[3] and not row[6] for row in rows)


def interior_words(isl: Island) -> list[int]:
    """Island offsets strictly inside the decoded extent that a read does not disturb."""
    return [
        off
        for off in range(isl.first + 4, isl.last, 4)
        if _no_read_side_effect(LOCAL_BASE_RESET + off)
    ]


def pattern_mask(addr: int) -> int:
    """Mask of the sw-writable bits when the word takes a pattern write, else 0.

    A word qualifies when it is a scratch register type whose sw-writable fields
    the RDL gives hardware no write path to (`hw` r or na), with no `onwrite`
    and no `singlepulse`, so the written value reads back.
    """
    rows = REG_FIELDS.get(addr)
    if rows is None:
        return 0
    for name, value in vars(smc_reg).items():
        if value == addr and name.endswith("_REG_ADDR"):
            reg_type = getattr(smc_reg, name[: -len("_REG_ADDR")] + "_REG_TYPE", "")
            break
    else:
        return 0
    if reg_type not in PATTERN_TYPES:
        return 0
    mask = 0
    for _name, lsb, msb, sw, hw, onwrite, _onread, singlepulse, _vol, _reset in rows:
        if "w" not in sw:
            continue
        if hw not in ("r", "na") or onwrite or singlepulse:
            return 0
        mask |= ((1 << (msb - lsb + 1)) - 1) << lsb
    return mask


def draw_probes(rng: random.Random) -> dict[str, tuple[int, int]]:
    """Per island one (offset, AxSIZE): aligned to the size, no crossing, side-effect-free."""
    probes = {}
    for isl in ISLANDS:
        words = interior_words(isl)
        assert words, f"{isl.name} has no side-effect-free interior word"
        length = rng.choice(PROBE_SIZES)
        if length == 8:
            # Two side-effect-free words at or before the last decoded word: the
            # upper half may be the last word itself when a read does not disturb it.
            last_free = _no_read_side_effect(LOCAL_BASE_RESET + isl.last)
            pairs = [
                w
                for w in words
                if w % 8 == 0 and (w + 4 in words or (w + 4 == isl.last and last_free))
            ]
            if not pairs:
                length = 4
            else:
                words = pairs
        word = rng.choice(words)
        offset = word if length >= 4 else word + rng.randrange(0, 4, length)
        probes[isl.name] = (offset, length)
    return probes


def _name(resp: int | None) -> str:
    return AXI_RESP_NAME.get(resp, f"resp={resp}")


@dataclass
class Record:
    """Measured answers of one island, keyed by probe word."""

    reads: dict[str, tuple[int, int]] = field(default_factory=dict)
    writes: dict[str, int] = field(default_factory=dict)
    readbacks: dict[str, int] = field(default_factory=dict)
    accesses: int = 0


class smc_reg_island_boundary_sweep_test_seq(SmcDecodeProbeSeq):
    """First, last decoded, past-extent and aperture-end words of every past-extent island."""

    def __init__(self, name: str = "smc_reg_island_boundary_sweep_test_seq") -> None:
        super().__init__(name)
        self.seed = int(os.environ.get("RANDOM_SEED", "1"), 0)
        self.probes: dict[str, tuple[int, int]] = {}
        self.patterns: dict[str, int] = {}
        self.base = LOCAL_BASE_RESET
        self.addr: dict[str, dict[str, int]] = {}
        self.rec = {isl.name: Record() for isl in ISLANDS}
        self.setup_accesses = 0
        self.stamps: list[tuple[str, int]] = []
        self.events: list[tuple[str, str]] = []
        self.chk_accesses: dict[str, int] = {}
        self._mark_accesses = 0
        self.golden: dict[str, int] = {}

    # --- fence ----------------------------------------------------------
    async def _done(self, step: str) -> None:
        if self.stamps and int(get_sim_time("ps")) <= self.stamps[-1][1]:
            await RisingEdge(cocotb.top.clk_smc_i)
        self.stamps.append((step, int(get_sim_time("ps"))))
        self.events.append(("step", step))

    def _chk(self, chk_id: str, step: str, fmt: str, *args) -> None:
        assert self.stamps and self.stamps[-1][0] == step, f"{chk_id} printed before {step} ended"
        self.events.append(("chk", chk_id))
        self.chk_accesses[chk_id] = self.accesses - self._mark_accesses
        self._mark_accesses = self.accesses
        cocotb.log.info("%s: " + fmt, chk_id, *args)

    # --- probes ---------------------------------------------------------
    def _count(self, isl: Island) -> None:
        self.rec[isl.name].accesses += 1

    async def _read(self, isl: Island, word: str, key: str | None = None) -> tuple[int, int]:
        key = key or word
        addr = self.addr[isl.name][word]
        resp, data = await self.read_any(f"{isl.name}_{key}", addr)
        self._count(isl)
        assert resp is not None, f"{isl.name} {word} @ 0x{addr:08x}: no read response"
        assert isinstance(data, int), f"{isl.name} {word} @ 0x{addr:08x}: unresolved read data"
        self.rec[isl.name].reads[key] = (resp, data)
        return resp, data

    async def _read_past(self, isl: Island, word: str) -> int:
        """Read a past-extent word; it must answer the island's RDL response."""
        addr = self.addr[isl.name][word]
        resp, data = await self._read(isl, word)
        assert resp == isl.write_resp, (
            f"{isl.name} {word} @ 0x{addr:08x}: read answered {_name(resp)}, the RDL declares "
            f"{_name(isl.write_resp)}"
        )
        return data

    async def _write(self, isl: Island, word: str, data: int) -> int:
        addr = self.addr[isl.name][word]
        item = SmcSysAxiItem(f"wr_{isl.name}_{word}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = 4
        item.wdata = data
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        self._count(isl)
        assert not item.timed_out and item.resp_code is not None, (
            f"{isl.name} {word} @ 0x{addr:08x}: no write response"
        )
        self.rec[isl.name].writes[word] = item.resp_code
        return item.resp_code

    async def _pattern_cycle(self, isl: Island, word: str, step: str) -> None:
        """Write the drawn pattern to an eligible word, read it back, restore the value read."""
        resp, data = self.rec[isl.name].reads[word]
        addr = self.addr[isl.name][word]
        pattern = self.patterns[f"{isl.name}_{word}"] & pattern_mask(addr)
        bresp = await self._write(isl, word, pattern)
        assert bresp == OKAY, f"{step} {isl.name} {word} @ 0x{addr:08x}: pattern write {bresp}"
        rresp, back = await self._read(isl, word, f"{word}_pattern_rb")
        assert rresp == OKAY and back == pattern, (
            f"{step} {isl.name} {word} @ 0x{addr:08x}: read-back {_name(rresp)} 0x{back:08x} "
            f"after the pattern 0x{pattern:08x}"
        )
        bresp = await self._write(isl, word, data)
        assert bresp == OKAY, f"{step} {isl.name} {word} @ 0x{addr:08x}: restore write {bresp}"
        rresp, back = await self._read(isl, word, f"{word}_rb")
        self.rec[isl.name].readbacks[word] = back
        assert rresp == OKAY and back == data, (
            f"{step} {isl.name} {word} @ 0x{addr:08x}: restore read-back {_name(rresp)} "
            f"0x{back:08x}, value read 0x{data:08x}"
        )

    async def _identity_cycle(self, isl: Island, word: str, nature: str, step: str) -> None:
        resp, data = self.rec[isl.name].reads[word]
        if not _writable(nature):
            return
        if f"{isl.name}_{word}" in self.patterns:
            await self._pattern_cycle(isl, word, step)
            return
        if nature == RO_HELD:
            # sw=r: the decoded word answers the write OKAY and keeps the value read.
            rows = REG_FIELDS.get(LOCAL_BASE_RESET + getattr(isl, word))
            assert rows and all("w" not in r[3] for r in rows), (
                f"{isl.name} {word}: declared {RO_HELD} but the field table gives {rows}"
            )
            other = ~data & 0xFFFF_FFFF
            bresp = await self._write(isl, word, other)
            assert bresp == OKAY, (
                f"{step} {isl.name} {word} @ 0x{self.addr[isl.name][word]:08x}: write of "
                f"0x{other:08x} to the sw=r word answered {_name(bresp)}"
            )
            rresp, back = await self._read(isl, word, f"{word}_rb")
            self.rec[isl.name].readbacks[word] = back
            assert rresp == OKAY and back == data, (
                f"{step} {isl.name} {word} @ 0x{self.addr[isl.name][word]:08x}: sw=r word reads "
                f"{_name(rresp)} 0x{back:08x} after a write of 0x{other:08x}, held 0x{data:08x}"
            )
            return
        bresp = await self._write(isl, word, data)
        assert bresp == OKAY, (
            f"{step} {isl.name} {word} @ 0x{self.addr[isl.name][word]:08x}: identity write of "
            f"0x{data:08x} answered {_name(bresp)}"
        )
        rresp, back = await self._read(isl, word, f"{word}_rb")
        self.rec[isl.name].readbacks[word] = back
        assert rresp == OKAY and back == data, (
            f"{step} {isl.name} {word} @ 0x{self.addr[isl.name][word]:08x}: read-back "
            f"{_name(rresp)} 0x{back:08x} after writing 0x{data:08x}"
        )

    # --- steps ----------------------------------------------------------
    def _derive(self) -> None:
        """Build the 23-island probe table from the generated memory map and check it."""
        assert len(ISLANDS) == ISLAND_COUNT, f"{len(ISLANDS)} islands in the table"
        mismatches = []
        for isl in ISLANDS:
            first, window_end = generated_window(isl.unit)
            extent = generated_decoded_extent(isl.unit)
            rresp, bresp = generated_past_extent_resp(isl.unit)
            derived = {
                "first": first,
                "last": first + extent - 4 - isl.window_tail,
                "past": first + extent,
                "end": (first + isl.window - 4) if isl.window else (window_end & ~3),
            }
            assert isl.window <= window_end + 1 - first, f"{isl.name} window past its aperture"
            row_data = _component_row(isl.unit)["past_response"]["rdata"]
            if row_data != isl.past_data:
                mismatches.append(
                    f"{isl.name} past-extent read data: generated map 0x{row_data:x}, table "
                    f"0x{isl.past_data:x}"
                )
            listed = {"first": isl.first, "last": isl.last, "past": isl.past, "end": isl.end}
            for word, off in derived.items():
                if off != listed[word]:
                    mismatches.append(
                        f"{isl.name} {word}: generated map 0x{off:x}, table 0x{listed[word]:x}"
                    )
            if (rresp, bresp) != (_name(isl.write_resp), _name(isl.write_resp)):
                mismatches.append(
                    f"{isl.name} past-extent response: RDL {rresp}/{bresp}, table "
                    f"{_name(isl.write_resp)}/{_name(isl.write_resp)}"
                )
            self.addr[isl.name] = {w: LOCAL_BASE_RESET + o for w, o in derived.items()}
        assert not mismatches, "probe table differs from the generated map: " + "; ".join(
            mismatches
        )
        self.env.axi_monitor.expected_decerr_addrs.update(
            self.addr[i.name][w] for i in ISLANDS if i.write_resp == DECERR for w in ("past", "end")
        )
        assert all(i.write_resp in (SLVERR, DECERR) for i in ISLANDS), (
            "an island declares an OKAY past-extent response"
        )

    def _draw(self) -> None:
        rng = random.Random(self.seed)
        self.probes = draw_probes(rng)
        for isl in ISLANDS:
            for word, nature in (("first", isl.first_nature), ("last", isl.last_nature)):
                if nature == RW and pattern_mask(LOCAL_BASE_RESET + getattr(isl, word)):
                    self.patterns[f"{isl.name}_{word}"] = rng.getrandbits(32)
        cocotb.log.info(
            "RAND-SEED: %d; RAND-DRAW: interior probes %s; patterns %s",
            self.seed,
            " ".join(f"{n}:+0x{o:x}/{ln}" for n, (o, ln) in self.probes.items()),
            " ".join(f"{k}=0x{v:08x}" for k, v in self.patterns.items()) or "none eligible",
        )

    async def _probe(self, isl: Island) -> str:
        offset, length = self.probes[isl.name]
        addr = LOCAL_BASE_RESET + offset
        resp, data = await self.read_any(f"{isl.name}_interior", addr, length)
        self._count(isl)
        assert resp is not None, f"{isl.name} interior @ 0x{addr:08x}: no read response"
        if length == 4:
            assert resp == OKAY, f"S9 {isl.name} interior @ 0x{addr:08x} answered {_name(resp)}"
            graded = "OKAY compared, data printed"
        else:
            graded = "printed"
        self.rec[isl.name].reads["interior"] = (resp, data)
        return f"{isl.name}@0x{offset:x} len={length} {_name(resp)},0x{data:x} ({graded})"

    async def _s1(self) -> None:
        await self.wait_fuse_sense_done()
        self._draw()
        reads = (
            ("REGION_SIZE", REGION_SIZE, REGION_SIZE_RESET, 8),
            ("LOCAL_BASE", LOCAL_BASE, LOCAL_BASE_RESET & 0xFFFF_FFFF, 4),
            ("GLOBAL_BASE", GLOBAL_BASE, GLOBAL_BASE_RESET & 0xFFFF_FFFF, 4),
            ("CLOCK_GATE_CONTROL", CLOCK_GATE_CONTROL, CLOCK_GATE_CONTROL_RESET, 8),
        )
        for label, addr, reset, length in reads:
            resp, data = await self.read_any(f"S1_{label}", addr, length)
            self.setup_accesses += 1
            assert resp == OKAY, f"S1 {label} @ 0x{addr:08x} answered {_name(resp)}"
            assert data == reset, f"S1 {label} reads 0x{data:x}, generated reset 0x{reset:x}"
            self.golden[label] = data
        assert self.base == self.golden["LOCAL_BASE"], "LOCAL_BASE differs from the map base"
        self._derive()
        await self._done("S1")
        self._chk(
            "CHK-ISL-SETUP-GOLDENS",
            "S1",
            "REGION_SIZE 0x%x, LOCAL_BASE 0x%x, GLOBAL_BASE 0x%x and CLOCK_GATE_CONTROL 0x%x read "
            "OKAY, each equal to its generated RDL reset; %d islands tabulated, each with its "
            "RDL past-extent response",
            self.golden["REGION_SIZE"],
            self.golden["LOCAL_BASE"],
            self.golden["GLOBAL_BASE"],
            self.golden["CLOCK_GATE_CONTROL"],
            len(self.addr),
        )

    async def _decoded_reads(self, word: str, step: str, hole_nature) -> None:
        for isl in ISLANDS:
            resp, data = await self._read(isl, word)
            addr = self.addr[isl.name][word]
            assert resp == OKAY, f"{step} {isl.name} {word} @ 0x{addr:08x} answered {_name(resp)}"
            if hole_nature(isl) == HOLE:
                assert data == 0, f"{step} {isl.name} hole @ 0x{addr:08x} reads 0x{data:x}"

    def _decoded_values(self, word: str, nature) -> str:
        parts = []
        for isl in ISLANDS:
            rec = self.rec[isl.name]
            _resp, data = rec.reads[word]
            wr = rec.writes.get(word)
            written = (
                f"W={_name(wr)},rb=0x{rec.readbacks[word]:08x}" if wr is not None else "no-write"
            )
            parts.append(
                f"{isl.name}@0x{self.addr[isl.name][word] - self.base:x}={nature(isl)}:"
                f"OKAY,0x{data:08x},{written}"
            )
        return "; ".join(parts)

    async def _s2(self) -> None:
        await self._decoded_reads("first", "S2", lambda i: i.first_nature)
        await self._done("S2")

    async def _s3(self) -> None:
        for isl in ISLANDS:
            await self._identity_cycle(isl, "first", isl.first_nature, "S3")
        await self._done("S3")
        ro = [f"{i.name}={i.first_nature}" for i in ISLANDS if not _writable(i.first_nature)]
        written = sum(_writable(i.first_nature) for i in ISLANDS)
        patterned = [k for k in self.patterns if k.endswith("_first")]
        self._chk(
            "CHK-ISL-FIRST-WORD-WRITE-OKAY",
            "S3",
            "first word of %d islands answered OKAY (RESET hole OKAY,0x%x); %d rw or hole words "
            "took a write with BRESP OKAY: the drawn pattern at the %d eligible scratch word(s) "
            "(%s), read back masked to the sw-writable bits and restored to the value read, the "
            "identity write elsewhere, each reading back the value read; %d ro words not "
            "written (%s); values: %s; drawn=seed %d patterns %s",
            len(ISLANDS),
            self.rec["RESET"].reads["first"][1],
            written,
            len(patterned),
            ", ".join(f"{k}=0x{self.patterns[k]:08x}" for k in patterned) or "none",
            len(ro),
            ", ".join(ro),
            self._decoded_values("first", lambda i: i.first_nature),
            self.seed,
            " ".join(f"{k}=0x{v:08x}" for k, v in self.patterns.items()) or "none",
        )

    async def _s4(self) -> None:
        await self._decoded_reads("last", "S4", lambda i: i.last_nature)
        await self._done("S4")

    async def _s5(self) -> None:
        for isl in ISLANDS:
            await self._identity_cycle(isl, "last", isl.last_nature, "S5")
        await self._done("S5")
        ro = [f"{i.name}={i.last_nature}" for i in ISLANDS if not _writable(i.last_nature)]
        written = sum(_writable(i.last_nature) for i in ISLANDS)
        wdt = ", ".join(
            f"{i.name} CMP rb=0x{self.rec[i.name].readbacks['last']:08x}"
            for i in ISLANDS
            if i.name.endswith("_WDT")
        )
        self._chk(
            "CHK-ISL-LAST-DECODED-WORD-WRITE-OKAY",
            "S5",
            "last decoded word of %d islands answered OKAY (declared holes OKAY,0x0); %d rw, "
            "hole or sw=r words took a write with BRESP OKAY (rw and hole: the value read, read "
            "back; sw=r: its complement, the value read held); "
            "%d ro words not written (%s); watchdog state after the write "
            "(not specified, measured): %s; values: %s",
            len(ISLANDS),
            written,
            len(ro),
            ", ".join(ro),
            wdt,
            self._decoded_values("last", lambda i: i.last_nature),
        )

    async def _s6(self) -> None:
        for word in ("past", "end"):
            for isl in ISLANDS:
                data = await self._read_past(isl, word)
                assert data == isl.past_data, (
                    f"S6 {isl.name} {word} @ 0x{self.addr[isl.name][word]:08x} read 0x{data:x}, "
                    f"expected 0x{isl.past_data:x}"
                )
        await self._done("S6")
        self._chk(
            "CHK-ISL-PASTEXT-READ-RESP",
            "S6",
            "the first past-extent word and the aperture-end word of %d islands read the RDL's "
            "RRESP and rdata (%s), %d of %d words; past offsets %s; end offsets %s",
            len(ISLANDS),
            ",".join(f"{i.name}={_name(i.write_resp)}/0x{i.past_data:x}" for i in ISLANDS),
            2 * len(ISLANDS),
            2 * ISLAND_COUNT,
            ",".join(f"{i.name}=0x{self.addr[i.name]['past'] - self.base:x}" for i in ISLANDS),
            ",".join(f"{i.name}=0x{self.addr[i.name]['end'] - self.base:x}" for i in ISLANDS),
        )

    async def _s7(self) -> None:
        words = 0
        for isl in ISLANDS:
            for word in ("past", "end"):
                # The complement of the word read there, so a write that lands changes it.
                data = ~self.rec[isl.name].reads[word][1] & 0xFFFF_FFFF
                bresp = await self._write(isl, word, data)
                assert bresp == isl.write_resp, (
                    f"S7 {isl.name} {word} @ 0x{self.addr[isl.name][word]:08x}: write answered "
                    f"{_name(bresp)}, the RDL declares {_name(isl.write_resp)}"
                )
                words += 1
        await self._done("S7")
        self._chk(
            "CHK-ISL-PASTEXT-WRITE-RESP",
            "S7",
            "the first past-extent word and the aperture-end word of all %d islands answered "
            "the RDL's BRESP (%d SLVERR, %d DECERR islands), %d of %d words",
            len(ISLANDS),
            sum(i.write_resp == SLVERR for i in ISLANDS),
            sum(i.write_resp == DECERR for i in ISLANDS),
            words,
            2 * ISLAND_COUNT,
        )

    async def _s8(self) -> None:
        for word in ("past", "end"):
            for isl in ISLANDS:
                data = await self._read_past(isl, word)
                assert data == isl.past_data, (
                    f"S8 {isl.name} {word} @ 0x{self.addr[isl.name][word]:08x} re-reads 0x{data:x}"
                )
        rw = [i for i in ISLANDS if i.last_nature == RW]
        for isl in rw:
            before = self.rec[isl.name].reads["last"][1]
            resp, data = await self._read(isl, "last", "last_again")
            assert resp == OKAY and data == before, (
                f"S9 {isl.name} last @ 0x{self.addr[isl.name]['last']:08x} re-reads "
                f"{_name(resp)} 0x{data:08x}, earlier 0x{before:08x}"
            )
        await self._done("S8")
        self._chk(
            "CHK-ISL-PASTEXT-NOCHANGE",
            "S8",
            "after the %d refused-write probes every past-extent and aperture-end word still "
            "reads its RDL response and rdata (%d words) and %d rw last decoded words equal the "
            "value read before the writes; %d islands",
            sum(w in ("past", "end") for r in self.rec.values() for w in r.writes),
            2 * len(ISLANDS),
            len(rw),
            len(ISLANDS),
        )

    def _row(self, isl: Island, class_match: bool) -> str:
        rec = self.rec[isl.name]
        cells = []
        for word in ("first", "last", "past", "end"):
            resp, data = rec.reads[word]
            wr = rec.writes.get(word)
            cells.append(
                f"{word}@0x{self.addr[isl.name][word] - self.base:x} R={_name(resp)},"
                f"0x{data:08x} B={_name(wr) if wr is not None else '-'}"
            )
        return (
            f"{isl.name} [{' | '.join(cells)}] nature first={isl.first_nature} "
            f"last={isl.last_nature}; RDL write={_name(isl.write_resp)}; "
            f"{'match' if class_match else 'mismatch'}"
        )

    async def _s9(self) -> None:
        probe_lines = [await self._probe(isl) for isl in ISLANDS]
        await self._done("S9")
        rows, match, linked = [], 0, 0
        for isl in ISLANDS:
            rec = self.rec[isl.name]
            assert all(w in rec.reads for w in ("first", "last", "past", "end", "interior")), (
                f"S9 {isl.name} has an unmeasured probe word"
            )
            ok = all(rec.writes[w] == isl.write_resp for w in ("past", "end"))
            rows.append(self._row(isl, ok))
            match += ok
            linked += not ok
        assert len(rows) == ISLAND_COUNT and match + linked == len(rows), (
            f"S9 table has {len(rows)} rows, {match} match, {linked} mismatch"
        )
        self._chk(
            "CHK-ISL-TABLE",
            "S9",
            "%d rows, %d match, %d mismatch; %s; drawn interior probes (a 4-byte read compared "
            "on OKAY with its data printed, a 1-, 2- or 8-byte read printed): %s; drawn=seed %d "
            "probes %s",
            len(rows),
            match,
            linked,
            " || ".join(rows),
            "; ".join(probe_lines),
            self.seed,
            " ".join(f"{n}:+0x{o:x}/{ln}" for n, (o, ln) in self.probes.items()),
        )
        self.chk_accesses["CHK-ISL-TABLE"] = sum(r.accesses for r in self.rec.values())

    @property
    def access_floor(self) -> int:
        """Accesses the island table calls for, from the table and not from the run."""
        islands = len(ISLANDS)
        first = sum(_writable(i.first_nature) for i in ISLANDS)
        last = sum(_writable(i.last_nature) for i in ISLANDS)
        rw_last = sum(i.last_nature == RW for i in ISLANDS)
        setup, probe_reads, refused_writes, rereads = 4, 5 * islands, 2 * islands, 2 * islands
        patterned = 2 * len(self.patterns)
        return (
            setup
            + probe_reads
            + refused_writes
            + rereads
            + rw_last
            + 2 * (first + last)
            + patterned
        )

    def _fence(self) -> None:
        total = sum(r.accesses for r in self.rec.values())
        assert self.accesses == self.setup_accesses + total == self.access_floor, (
            f"{self.accesses} accesses, table holds {self.setup_accesses} setup + {total}, "
            f"floor {self.access_floor}"
        )
        printed = [c for k, c in self.events if k == "chk"]
        assert printed == [c for c, _s in CHK_STEP], f"checker lines printed {printed}"
        assert all(self.chk_accesses[c] > 0 for c in printed), f"zero access {self.chk_accesses}"
        assert [s for s, _t in self.stamps] == list(STEP_ORDER), f"steps {self.stamps}"
        times = [t for _s, t in self.stamps]
        assert all(b > a for a, b in zip(times, times[1:])), f"stamps not increasing: {times}"
        for index, (kind, ident) in enumerate(self.events):
            if kind == "chk":
                step = dict(CHK_STEP)[ident]
                assert ("step", step) in self.events[:index], f"{ident} before step {step}"

    async def body(self) -> None:
        await self._s1()
        await self._s2()
        await self._s3()
        await self._s4()
        await self._s5()
        await self._s6()
        await self._s7()
        await self._s8()
        await self._s9()
        await self._done("S10")
        self._fence()
        cocotb.log.info(
            "CHK-NONVAC: ordered fence %s; checker lines %s; access counts %s; %d accesses = "
            "%d setup + %d table; stamps %s ps",
            FENCE_TERMS,
            ", ".join(c for c, _s in CHK_STEP),
            ", ".join(f"{c}={n}" for c, n in self.chk_accesses.items()),
            self.accesses,
            self.setup_accesses,
            self.accesses - self.setup_accesses,
            ", ".join(f"{s}={t}" for s, t in self.stamps),
        )
