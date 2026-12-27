# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Seeded DMA copy geometry and burst shaping through the SYS_OUT responder.

Specs hw/sys/smc/doc/dma.adoc, vendor idma overlay dma_ctrl.rdl,
doc/programmer/src/smc-programming.adoc (DMA Engine).

Sources and destinations sit in the SYS_OUT responder memory and are preloaded and read back
through its backdoor. Each seed launches one copy per row-width class, row-count class and pair of
start-offset classes, in a drawn order and with the values drawn inside the classes. Every AR and
AW handshake of the exported SYS_OUT probes is recorded per clk_smc_i rise with the length, size
and type from u_output_axi_if. One command runs at a time. Every burst recorded from its launch to
its checks has to be an INCR burst that touches only the 64-bit words that hold a byte of the rows
it copies, and a burst recorded at any other time fails. The zero-length command is held to the
rows of the geometry it reuses: no document says whether a command that moves no data may issue a
burst, so one inside those rows is logged, not failed.

The four cores are out of reset and their boot ROM image is all zeros (dv/README.md, no
+smc_rom_image). No document says that such a core stays off SYS_OUT, so the leaf does not rely on
it: a core burst that touches a word outside the rows of the running command, or one while no
command runs, fails the leaf.
"""

from __future__ import annotations

import copy
import itertools
import random

import cocotb
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import (
    _DMA_CTRL_H,
    DMA_CONFIG_DECOUPLE_AW,
    DMA_CONFIG_DECOUPLE_RW,
    DMA_CONFIG_ENABLED_ND,
    DMA_CTRL_CONFIG,
    DMA_CTRL_DONE_0,
    DMA_CTRL_DST_ADDRESS_HI,
    DMA_CTRL_DST_ADDRESS_LO,
    DMA_CTRL_DST_STRIDE_HI,
    DMA_CTRL_DST_STRIDE_LO,
    DMA_CTRL_LENGTH_HI,
    DMA_CTRL_LENGTH_LO,
    DMA_CTRL_NEXT_ID_0,
    DMA_CTRL_NUM_REPETITIONS_HI,
    DMA_CTRL_NUM_REPETITIONS_LO,
    DMA_CTRL_SRC_ADDRESS_HI,
    DMA_CTRL_SRC_ADDRESS_LO,
    DMA_CTRL_SRC_STRIDE_HI,
    DMA_CTRL_SRC_STRIDE_LO,
    DMA_CTRL_STATUS_0,
    INBOUND0_END,
    INBOUND0_FILTER_CONFIG,
    INBOUND0_START,
    OUTBOUND0_END,
    OUTBOUND0_FILTER_CONFIG,
    OUTBOUND0_START,
    _field_mask,
)
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_output_fabric_vip_utils import PASS_ALL_CONFIG

# Row-width, row-count and start-offset classes as (lowest, highest) value: the buckets of
# smc_dma_geometry_cg inside the drawn range. A row width of 1 and of one word (8) are classes of
# their own, and so are one row, two rows and the highest row count.
LENGTH_CLASSES = ((1, 1), (2, 7), (8, 8), (9, 255), (256, 2048))
REPS_CLASSES = ((1, 1), (2, 2), (3, 15), (16, 16))
OFFSET_CLASSES = ((0, 0), (1, 7))
# One copy per cell: (row width class, row count class, source offset class, destination class).
CELLS = tuple(
    itertools.product(
        range(len(LENGTH_CLASSES)),
        range(len(REPS_CLASSES)),
        range(len(OFFSET_CLASSES)),
        range(len(OFFSET_CLASSES)),
    )
)
# (SRC_REDUCE_LEN, DST_REDUCE_LEN, DECOUPLE_AW), each used by the same number of copies.
SHAPES = tuple(itertools.product((0, 1), repeat=3))
N_TRANSFERS = len(CELLS)
N_LAUNCHES = N_TRANSFERS + 2
WINDOW = 0x0200_0000
REGION = WINDOW + 0x10_0000
CASE_SPAN = 0x2_0000
DST_OFFSET = 0x1_0000
STRIDE_EXTRA_MAX = 256
WORD = 8
LLEN_MAX = 7
GUARD = 16
SENTINEL = 0xEE
ADDR_LIMIT = 1 << 40
KIB2 = 2048
MAX_BEATS = 256
POLL_LIMIT = 3000
DRAW_TRIES = 64
POLL_CYCLES = 50
# dma.adoc, DMA_MST_MAX_TXNS: the backend's limit of transactions in flight.
MAX_TXNS = 32
# Clocks a write that outlives its retirement gets before the last compare and before the last look
# at the recorded bursts: one per data beat of the most writes in flight at the longest burst.
DRAIN_CYCLES = MAX_TXNS * MAX_BEATS
FUSE_SENSE_BOUND = 200_000
ID_MASK = 0xFFFF_FFFF
ID_CYCLE = 0xFFFF_FFFE

SRC_REDUCE = _field_mask(_DMA_CTRL_H, "DMA_CTRL__CONFIG__SRC_REDUCE_LEN_bm")
DST_REDUCE = _field_mask(_DMA_CTRL_H, "DMA_CTRL__CONFIG__DST_REDUCE_LEN_bm")
SRC_LLEN_BP = _field_mask(_DMA_CTRL_H, "DMA_CTRL__CONFIG__SRC_MAX_LLEN_bp")
DST_LLEN_BP = _field_mask(_DMA_CTRL_H, "DMA_CTRL__CONFIG__DST_MAX_LLEN_bp")
SRC_LLEN_BM = _field_mask(_DMA_CTRL_H, "DMA_CTRL__CONFIG__SRC_MAX_LLEN_bm")
DST_LLEN_BM = _field_mask(_DMA_CTRL_H, "DMA_CTRL__CONFIG__DST_MAX_LLEN_bm")

STEPS = ("S1", "S2", "S3", "S4", "S5", "S6")
CHECKS = (
    ("S3", "CHK-DXM-DONE-ID"),
    ("S3", "CHK-DXM-BURST-BOUND"),
    ("S5", "CHK-DXM-ZERO-LENGTH-DONE"),
    ("S6", "CHK-DXM-BYTE-EXACT"),
    ("S6", "CHK-DXM-ND-CLEAR"),
    ("S6", "CHK-DXM-ZERO-LENGTH"),
    ("S6", "CHK-DXM-BURST-OWNER"),
)

_TB_SIGNALS = (
    "tb_output_axi_arvalid",
    "tb_output_axi_arready",
    "tb_output_axi_araddr",
    "tb_output_axi_awvalid",
    "tb_output_axi_awready",
    "tb_output_axi_awaddr",
    "tb_output_axi_resp_hold",
    "tb_dma_busy",
    "tb_fcov_gate",
)
_IF_SIGNALS = ("arlen", "arsize", "arburst", "awlen", "awsize", "awburst")
BURST_INCR = 1

# (address, beats, bytes per beat, AxBURST)
Burst = tuple[int, int, int, int]


def _pattern(tag: int, row: int, col: int) -> int:
    """Byte `col` of source row `row` in the slot with pattern `tag`.

    The sum runs modulo 255 with factors that share no divisor with 255, and the result skips the
    sentinel. A copied byte therefore differs from an uncopied one, and at one byte position any
    two rows of a slot and any two tags below 255 hold different values, as two neighbouring tags
    do at adjacent positions. With tag factor 172 the last byte of a copy also differs from the
    first byte of the next tag for each row width up to 24 bytes and row count up to 16; `_draw`
    keeps wider copies apart.
    """
    value = (172 * tag + 37 * row + 13 * col) % 255
    return value + 1 if value >= SENTINEL else value


def _row_bytes(tag: int, row: int, length: int) -> bytes:
    return bytes(_pattern(tag, row, col) for col in range(length))


def _touched(burst: Burst) -> tuple[int, int]:
    """The first and the last byte address the beats of an INCR burst reach."""
    addr, beats, bpb, _ = burst
    return addr, (addr & ~(bpb - 1)) + beats * bpb - 1


def _row_words(start: int, stride: int, rows: int, length: int) -> set[int]:
    """The 64-bit word indices that hold at least one byte of the rows."""
    return {
        word
        for row in range(rows)
        for word in range(
            (start + row * stride) // WORD, (start + row * stride + length - 1) // WORD + 1
        )
    }


def _show(bursts: list[Burst]) -> str:
    return (
        ", ".join(f"0x{addr:x} ({beats} beats of {bpb} bytes)" for addr, beats, bpb, _ in bursts)
        or "none"
    )


def _class_of(classes: tuple[tuple[int, int], ...], value: int) -> int:
    return next(i for i, (low, high) in enumerate(classes) if low <= value <= high)


def _next_id(done: int) -> int:
    nxt = (done + 1) & ID_MASK
    return nxt if nxt else 1


def _retired(done: int, retirements: int) -> int:
    """DONE_0 after `retirements` more retirements from a reading of `done`: the counter cycles
    through 2^32 - 2 counts, never reads 0 and reads 1 from the cycle after 0xFFFF_FFFF."""
    return (done - 1 + retirements) % ID_CYCLE + 1


class _Sampler:
    """Records every SYS_OUT AR and AW handshake with its length, size and type."""

    def __init__(self, dut) -> None:
        self.dut = dut
        self.ar: list[Burst] = []
        self.aw: list[Burst] = []

    @staticmethod
    def _bit(sig, name: str) -> int:
        value = sig.value
        assert value.is_resolvable, f"{name} is X/Z ({value})"
        return int(value)

    async def run(self) -> None:
        dut = self.dut
        ifc = dut.u_output_axi_if
        while True:
            await RisingEdge(dut.clk_smc_i)
            await ReadOnly()
            for ch, store in (("ar", self.ar), ("aw", self.aw)):
                valid = self._bit(getattr(dut, f"tb_output_axi_{ch}valid"), f"{ch}valid")
                ready = self._bit(getattr(dut, f"tb_output_axi_{ch}ready"), f"{ch}ready")
                if valid and ready:
                    addr = self._bit(getattr(dut, f"tb_output_axi_{ch}addr"), f"{ch}addr")
                    beats = self._bit(getattr(ifc, f"{ch}len"), f"u_output_axi_if.{ch}len") + 1
                    size = self._bit(getattr(ifc, f"{ch}size"), f"u_output_axi_if.{ch}size")
                    kind = self._bit(getattr(ifc, f"{ch}burst"), f"u_output_axi_if.{ch}burst")
                    store.append((addr, beats, 1 << size, kind))


class _Xfer:
    """One drawn transfer: geometry, CONFIG and what the run recorded."""

    def __init__(
        self,
        idx: int,
        rng: random.Random,
        cell: tuple[int, int, int, int],
        shape: tuple[int, int, int],
    ) -> None:
        length_cls, reps_cls, src_cls, dst_cls = cell
        self.idx = idx
        self.name = f"T{idx}"
        self.length = rng.randint(*LENGTH_CLASSES[length_cls])
        self.reps = rng.randint(*REPS_CLASSES[reps_cls])
        self.src_stride = self.length + rng.randint(0, STRIDE_EXTRA_MAX)
        self.dst_stride = self.length + rng.randint(0, STRIDE_EXTRA_MAX)
        self.src_off = rng.randint(*OFFSET_CLASSES[src_cls])
        self.dst_off = rng.randint(*OFFSET_CLASSES[dst_cls])
        self.src_reduce, self.dst_reduce, self.decouple_aw = shape
        self.src_llen = rng.randint(0, LLEN_MAX)
        self.dst_llen = rng.randint(0, LLEN_MAX)
        base = REGION + idx * CASE_SPAN
        self.src = base + self.src_off
        self.dst = base + DST_OFFSET + self.dst_off
        self.compares = 0
        self.id = -1
        self.done_before = -1
        self.done_after = -1
        self.status = -1
        self.polls = 0
        self.done_reads: list[int] = []
        self.ar: list[Burst] = []
        self.aw: list[Burst] = []

    @property
    def config(self) -> int:
        value = DMA_CONFIG_ENABLED_ND
        value |= DMA_CONFIG_DECOUPLE_AW if self.decouple_aw else 0
        value |= SRC_REDUCE if self.src_reduce else 0
        value |= DST_REDUCE if self.dst_reduce else 0
        value |= (self.src_llen << SRC_LLEN_BP) & SRC_LLEN_BM
        value |= (self.dst_llen << DST_LLEN_BP) & DST_LLEN_BM
        return value

    def programmed_cell(self) -> tuple[int, int, int, int]:
        """The cell of the values programmed for the launch."""
        return (
            _class_of(LENGTH_CLASSES, self.length),
            _class_of(REPS_CLASSES, self.reps),
            _class_of(OFFSET_CLASSES, self.src % WORD),
            _class_of(OFFSET_CLASSES, self.dst % WORD),
        )

    def clone(self, name: str, base: int) -> _Xfer:
        """The same drawn geometry and CONFIG at another base."""
        other = copy.copy(self)
        other.name = name
        other.src = base + self.src_off
        other.dst = base + DST_OFFSET + self.dst_off
        other.ar, other.aw = [], []
        other.compares = 0
        return other

    def last_byte(self) -> int:
        """The pattern value of the last byte of the last source row."""
        return _pattern(self.idx, self.reps - 1, self.length - 1)

    def guarded_span(self, stride: int) -> int:
        """The span with the place of one more row at its stride, and the guard after it."""
        return self.reps * stride + self.length + GUARD

    def src_rows(self) -> list[int]:
        return [self.src + n * self.src_stride for n in range(self.reps)]

    def dst_rows(self) -> list[int]:
        return [self.dst + n * self.dst_stride for n in range(self.reps)]

    def binding(self, side: str) -> bool:
        """True when the reduce bit of `side` ("src" or "dst") is set and a row of that side
        crosses a 2^(MAX_LLEN+3)-byte block boundary that is not a 2 KiB boundary, so the
        reduced bound splits the row where the 2 KiB bound alone would not."""
        reduce, llen = (
            (self.src_reduce, self.src_llen) if side == "src" else (self.dst_reduce, self.dst_llen)
        )
        if not reduce:
            return False
        block = 1 << (llen + 3)
        for a in self.src_rows() if side == "src" else self.dst_rows():
            last = a + self.length - 1
            for b in range((a // block + 1) * block, last + 1, block):
                if b % KIB2:
                    return True
        return False

    def check_filters(self) -> None:
        assert self.config & DMA_CONFIG_ENABLED_ND, f"{self.name}: ENABLED_ND clear"
        assert not self.config & DMA_CONFIG_DECOUPLE_RW, f"{self.name}: DECOUPLE_RW set"
        assert self.src_stride >= self.length and self.dst_stride >= self.length, (
            f"{self.name}: stride below the row width {self.length}"
        )
        base = self.src - self.src_off
        src_end = self.src + self.guarded_span(self.src_stride)
        dst_end = self.dst + self.guarded_span(self.dst_stride)
        assert src_end <= self.dst - GUARD, f"{self.name}: source and destination spans overlap"
        assert dst_end <= base + CASE_SPAN - GUARD, f"{self.name}: past the end of its slot"
        assert dst_end < ADDR_LIMIT, f"{self.name}: address too high"

    def cells(self) -> str:
        return (
            f"{self.name}(len={self.length} reps={self.reps} sstride={self.src_stride} "
            f"dstride={self.dst_stride} soff={self.src_off} doff={self.dst_off} "
            f"aw={self.decouple_aw} sred={self.src_reduce} sllen={self.src_llen} "
            f"dred={self.dst_reduce} dllen={self.dst_llen})"
        )


class smc_dma_transfer_matrix_rand_test_seq(SmcCsrSeq):
    """One seeded copy per geometry cell, an ENABLED_ND-0 single-row launch and a zero-length
    launch."""

    def __init__(
        self,
        name: str = "smc_dma_transfer_matrix_rand_test_seq",
        *,
        seed: int,
    ) -> None:
        super().__init__(name)
        self.steps: list[tuple[str, int]] = []
        self.chk_steps: list[tuple[str, str]] = []
        self.chk_ids: list[str] = []
        self.sampler: _Sampler | None = None
        self.seed = seed
        self.rng = random.Random(self.seed)
        self.xfers: list[_Xfer] = []
        self.nd_src = -1
        self.zero_src = -1
        self.zero_leg: _Xfer | None = None
        # The ENABLED_ND-0 and the zero-length launch: transfer, pattern tag, rows copied, label.
        self.legs: list[tuple[_Xfer, int, int, str]] = []
        # Checker lines printed after the compares behind the final drain.
        self.late_lines: list[tuple[str, str]] = []
        self.last_done = 0
        self.launches = 0
        self.timeout_paths: list[str] = []
        self.binding: dict[str, list[str]] = {"AR": [], "AW": []}
        # Per collected launch: its name and the (first, end) indices of its AR and AW bursts.
        self.owned: list[tuple[str, tuple[int, int], tuple[int, int]]] = []

    # -- plumbing ---------------------------------------------------------

    def _mark(self, step: str) -> None:
        self.steps.append((step, int(get_sim_time("ps"))))

    def _chk(self, step: str, chk_id: str, text: str) -> None:
        assert self.steps and self.steps[-1][0] == step, f"{chk_id} printed before {step} ended"
        self.chk_steps.append((step, chk_id))
        self.chk_ids.append(chk_id)
        cocotb.log.info("%s: %s", chk_id, text)

    @property
    def _responder(self):
        responder = self.cfg.sys_out_mem
        assert responder is not None, "SYS_OUT responder not bound"
        return responder

    @property
    def _s(self) -> _Sampler:
        assert self.sampler is not None, "sampler not started"
        return self.sampler

    async def _pass_all(self) -> None:
        for name, addr, value in (
            ("IN_START", INBOUND0_START, 0),
            ("IN_END", INBOUND0_END, 0x00FF_FFFF_FFFF_FFFF),
            ("IN_CFG", INBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG),
            ("OUT_START", OUTBOUND0_START, 0),
            ("OUT_END", OUTBOUND0_END, 0x00FF_FFFF_FFFF_FFFF),
            ("OUT_CFG", OUTBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG),
        ):
            await self.csr_write(f"PASS_{name}", addr, value, length=8)

    def _draw(self) -> None:
        for attempt in range(1, DRAW_TRIES + 1):
            cells = self.rng.sample(CELLS, N_TRANSFERS)
            shapes = list(SHAPES) * (N_TRANSFERS // len(SHAPES))
            self.rng.shuffle(shapes)
            self.xfers = [
                _Xfer(i, self.rng, cell, shape)
                for i, (cell, shape) in enumerate(zip(cells, shapes, strict=True))
            ]
            binding = all(any(x.binding(side) for x in self.xfers) for side in ("src", "dst"))
            # A byte left over from one copy has to show at the start of the next.
            apart = all(
                x.last_byte() != _pattern(nxt.idx, 0, 0)
                for x, nxt in itertools.pairwise(self.xfers)
            )
            if binding and apart:
                break
        else:
            raise AssertionError(
                f"no draw of {DRAW_TRIES} held a binding reduce-set row per side and copies whose "
                f"last byte differs from the first byte of the next copy"
            )
        for x in self.xfers:
            x.check_filters()
        multi_row = [i for i, x in enumerate(self.xfers) if x.reps >= 2]
        assert multi_row, f"no copy of two or more rows: {[x.cells() for x in self.xfers]}"
        last = self.xfers[-1].last_byte()
        self.nd_src = self.rng.choice(
            [i for i in multi_row if _pattern(N_TRANSFERS + i, 0, 0) != last]
        )
        self.zero_src = self.rng.choice(multi_row)
        cocotb.log.info(
            "RAND-SEED: %d; RAND-DRAW (attempt %d): %s; ENABLED_ND-0 launch on the geometry "
            "and CONFIG of T%d; zero-length launch on the geometry and CONFIG of T%d",
            self.seed,
            attempt,
            " ".join(x.cells() for x in self.xfers),
            self.nd_src,
            self.zero_src,
        )

    def _seed_rows(self, x: _Xfer, tag: int) -> None:
        """The source rows and one row past them, and the sentinel over the destination window."""
        for row in range(x.reps + 1):
            self._responder.write(x.src + row * x.src_stride, _row_bytes(tag, row, x.length))
        window = GUARD + x.guarded_span(x.dst_stride)
        self._responder.write(x.dst - GUARD, bytes([SENTINEL]) * window)

    def _golden(self, x: _Xfer, tag: int, rows: int) -> bytes:
        """The destination window with its first `rows` rows copied and sentinel elsewhere. It
        reaches past the place of the row after the last, so an extra row changes it."""
        image = bytearray([SENTINEL]) * (GUARD + x.guarded_span(x.dst_stride))
        for row in range(rows):
            off = GUARD + row * x.dst_stride
            image[off : off + x.length] = _row_bytes(tag, row, x.length)
        return bytes(image)

    def _compare(self, x: _Xfer, tag: int, rows: int, label: str) -> None:
        want = self._golden(x, tag, rows)
        got = bytes(self._responder.read(x.dst - GUARD, len(want)))
        if got != want:
            idx = next(i for i, (a, b) in enumerate(zip(got, want)) if a != b)
            raise AssertionError(
                f"{label} {x.cells()}: destination byte 0x{x.dst - GUARD + idx:x} is "
                f"0x{got[idx]:02x}, want 0x{want[idx]:02x}"
            )
        for row, addr in enumerate(x.src_rows()):
            src = bytes(self._responder.read(addr, x.length))
            assert src == _row_bytes(tag, row, x.length), (
                f"{label} {x.cells()}: source row at 0x{addr:x} changed"
            )
        x.compares += 1

    async def _program(self, x: _Xfer, config: int, length: int) -> None:
        for reg, value in (
            (DMA_CTRL_CONFIG, config),
            (DMA_CTRL_DST_ADDRESS_LO, x.dst & 0xFFFF_FFFF),
            (DMA_CTRL_DST_ADDRESS_HI, x.dst >> 32),
            (DMA_CTRL_SRC_ADDRESS_LO, x.src & 0xFFFF_FFFF),
            (DMA_CTRL_SRC_ADDRESS_HI, x.src >> 32),
            (DMA_CTRL_LENGTH_LO, length),
            (DMA_CTRL_LENGTH_HI, 0),
            (DMA_CTRL_DST_STRIDE_LO, x.dst_stride),
            (DMA_CTRL_DST_STRIDE_HI, 0),
            (DMA_CTRL_SRC_STRIDE_LO, x.src_stride),
            (DMA_CTRL_SRC_STRIDE_HI, 0),
            (DMA_CTRL_NUM_REPETITIONS_LO, x.reps),
            (DMA_CTRL_NUM_REPETITIONS_HI, 0),
        ):
            await self.csr_write(f"{x.name}_0x{reg & 0xFFF:03x}", reg, value)

    async def _launch(self, x: _Xfer) -> int:
        """One NEXT_ID_0 read launches the programmed command; returns its response code."""
        x.done_before = self.last_done
        item = SmcSysAxiItem(f"rd_{x.name}_NEXT_ID")
        item.op = SmcSysAxiOp.READ
        item.addr = DMA_CTRL_NEXT_ID_0
        item.length = 4
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        self.launches += 1
        x.id = item.rdata
        return item.resp_code

    async def _await_done(self, x: _Xfer) -> None:
        done = -1
        for poll in range(1, POLL_LIMIT + 1):
            done = await self.csr_read(f"{x.name}_DONE", DMA_CTRL_DONE_0)
            if done == x.id:
                x.polls = poll
                x.done_after = done
                self.last_done = done
                x.status = await self.csr_read(f"{x.name}_STATUS", DMA_CTRL_STATUS_0)
                return
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        status = await self.csr_read(f"{x.name}_STATUS_TMO", DMA_CTRL_STATUS_0)
        raise AssertionError(
            f"{x.name}: DONE_0 reads {done}, not the returned id {x.id}, after {POLL_LIMIT} "
            f"polls of {POLL_CYCLES} clk_smc_i cycles (STATUS_0 0x{status:x}, "
            f"DONE_0 before the launch {x.done_before}); {x.cells()}"
        )

    async def _await_settle(self, x: _Xfer, want: int) -> None:
        """Polls DONE_0 until two reads POLL_CYCLES apart both return `want` with tb_dma_busy low
        after each; fails when POLL_LIMIT reads pass first. A single matching read is not enough:
        DONE_0 is sampled inside the AXI read and tb_dma_busy after it, so a retirement landing
        between the two samples would pass a value that is still moving. The DONE_0 values are
        kept for the caller's compare."""
        idle = False
        stable = 0
        for poll in range(1, POLL_LIMIT + 1):
            done = await self.csr_read(f"{x.name}_DONE", DMA_CTRL_DONE_0)
            x.done_reads.append(done)
            x.polls = poll
            busy = cocotb.top.tb_dma_busy.value
            idle = busy.is_resolvable and int(busy) == 0
            stable = stable + 1 if done == want and idle else 0
            if stable == 2:
                break
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        else:
            raise AssertionError(
                f"CHK-DXM-ZERO-LENGTH-DONE FAIL: {x.name}: DONE_0 did not read {want} on two "
                f"reads in a row with tb_dma_busy low after each within {POLL_LIMIT} reads "
                f"{POLL_CYCLES} clk_smc_i cycles apart: "
                f"idle={idle}, DONE_0 before the launch {x.done_before}, drawn reps {x.reps}, "
                f"last reads {x.done_reads[-3:]}; {x.cells()}"
            )
        x.done_after = x.done_reads[-1]
        self.last_done = x.done_after
        x.status = await self.csr_read(f"{x.name}_STATUS", DMA_CTRL_STATUS_0)

    def _check_id(self, x: _Xfer, label: str, done_compared: bool = True) -> None:
        want = _next_id(x.done_before)
        assert x.id != 0, f"{label}: NEXT_ID_0 returned 0"
        assert x.id == want, (
            f"{label}: NEXT_ID_0 returned {x.id}, DONE_0 before the launch {x.done_before} "
            f"gives {want}"
        )
        if done_compared:
            assert x.done_after == x.id, f"{label}: DONE_0 {x.done_after}, returned id {x.id}"

    def _collect(self, x: _Xfer, ar0: int, aw0: int, rows: int) -> None:
        """Takes every burst recorded since the launch of `x`; one that touches a word without a
        byte of its first `rows` rows fails, so a burst in the gap between two rows does too.
        Whole words are allowed because every DMA beat is 8 bytes wide and 8-byte aligned
        (dma.adoc, Linear and Two-Dimensional Copies); a burst of another beat width fails. That
        chapter also states that the DMA requests incrementing bursts, so another type fails."""
        s = self._s
        x.ar, x.aw = s.ar[ar0:], s.aw[aw0:]
        self.owned.append((x.name, (ar0, len(s.ar)), (aw0, len(s.aw))))
        for kind, bursts, start, stride in (
            ("AR", x.ar, x.src, x.src_stride),
            ("AW", x.aw, x.dst, x.dst_stride),
        ):
            words = _row_words(start, stride, rows, x.length)
            for burst in bursts:
                addr, beats, bpb, axburst = burst
                assert axburst == BURST_INCR, (
                    f"CHK-DXM-BURST-BOUND FAIL: {x.name}: {kind} burst 0x{addr:x} of {beats} "
                    f"beats has AxBURST {axburst}, not {BURST_INCR} (INCR); {x.cells()}"
                )
                first, last = _touched(burst)
                stray = [w for w in range(first // WORD, last // WORD + 1) if w not in words]
                assert bpb == WORD and not stray, (
                    f"CHK-DXM-BURST-BOUND FAIL: {x.name}: {kind} burst 0x{addr:x} of {beats} "
                    f"beats of {bpb} bytes is not made of {WORD}-byte beats inside the {rows} "
                    f"rows from 0x{start:x} at stride {stride} (words outside the rows: "
                    f"{', '.join(f'0x{w * WORD:x}' for w in stray[:4]) or 'none'}); {x.cells()}"
                )

    def _check_owned(self) -> tuple[int, int]:
        """Fails on a burst that no collected launch owns; returns the AR and AW counts."""
        s = self._s
        for kind, bursts, spans in (
            ("AR", s.ar, [(name, ar) for name, ar, _ in self.owned]),
            ("AW", s.aw, [(name, aw) for name, _, aw in self.owned]),
        ):
            after, end = "the start of the sampler", 0
            for name, (first, last) in [*spans, ("the end", (len(bursts), len(bursts)))]:
                assert first == end, (
                    f"CHK-DXM-BURST-OWNER FAIL: {kind} bursts {_show(bursts[end:first])} from the "
                    f"DMA or a CPU core recorded between {after} and {name}, with no command "
                    f"running"
                )
                after, end = f"the checks of {name}", last
        return len(s.ar), len(s.aw)

    @staticmethod
    def _bound(x: _Xfer, kind: str, bursts: list[Burst], reduce: int, llen: int) -> str:
        assert bursts, f"{x.name}: no {kind} burst observed for {x.cells()}"
        beats_max, block = (1 << llen, 1 << (llen + 3)) if reduce else (MAX_BEATS, KIB2)
        longest = 0
        for burst in bursts:
            beats = burst[1]
            first, last = _touched(burst)
            assert beats <= beats_max, (
                f"{x.name}: {kind} burst 0x{burst[0]:x} has {beats} beats, limit {beats_max} "
                f"(reduce {reduce}, MAX_LLEN {llen}); {x.cells()}"
            )
            assert first // block == last // block, (
                f"{x.name}: {kind} burst 0x{first:x}..0x{last:x} crosses a {block}-byte boundary "
                f"(reduce {reduce}, MAX_LLEN {llen}); {x.cells()}"
            )
            longest = max(longest, beats)
        return f"{kind} {len(bursts)} longest {longest}/{beats_max} block {block}"

    # -- steps ------------------------------------------------------------

    async def _s1(self) -> None:
        dut = cocotb.top
        for name in _TB_SIGNALS:
            assert hasattr(dut, name), f"tb_top has no {name}"
        for name in _IF_SIGNALS:
            assert hasattr(dut.u_output_axi_if, name), f"u_output_axi_if has no {name}"
        await self.wait_fuse_sense_done(FUSE_SENSE_BOUND)
        dut.tb_output_axi_resp_hold.value = 0
        await self._pass_all()
        self.sampler = _Sampler(dut)
        cocotb.start_soon(self.sampler.run())
        self.last_done = await self.csr_read("DONE_BASE", DMA_CTRL_DONE_0)
        cocotb.log.info("DONE_0 baseline %d before the first launch", self.last_done)
        self._draw()
        # smc_dma_geometry_cg samples the launches of S2 to S5 only.
        dut.tb_fcov_gate.value = 1
        await ClockCycles(dut.clk_smc_i, 2)
        self._mark("S1")

    async def _s2(self) -> None:
        s = self._s
        for x in self.xfers:
            self._seed_rows(x, x.idx)
            await self._program(x, x.config, x.length)
            ar0, aw0 = len(s.ar), len(s.aw)
            await self._launch(x)
            await self._await_done(x)
            await ClockCycles(cocotb.top.clk_smc_i, 1)
            busy = cocotb.top.tb_dma_busy.value
            assert busy.is_resolvable and int(busy) == 0, (
                f"{x.name}: tb_dma_busy {busy} after DONE_0 reached {x.id}"
            )
            self._check_id(x, x.name)
            self._compare(x, x.idx, x.reps, x.name)
            self._collect(x, ar0, aw0, x.reps)
            cocotb.log.info(
                "%s retired: id %d DONE_0 %d->%d in %d polls, STATUS_0 0x%x (printed), AR %d AW %d",
                x.cells(),
                x.id,
                x.done_before,
                x.done_after,
                x.polls,
                x.status,
                len(x.ar),
                len(x.aw),
            )
        self._mark("S2")

    async def _s3(self) -> list[tuple[str, str]]:
        await ClockCycles(cocotb.top.clk_smc_i, DRAIN_CYCLES)
        for x in self.xfers:
            self._compare(x, x.idx, x.reps, f"{x.name} after the last copy")
        bounds = []
        for x in self.xfers:
            ar = self._bound(x, "AR", x.ar, x.src_reduce, x.src_llen)
            aw = self._bound(x, "AW", x.aw, x.dst_reduce, x.dst_llen)
            bounds.append(f"{x.name}: {ar}; {aw}")
        self.binding = {
            "AR": [f"{x.name}({len(x.ar)} AR)" for x in self.xfers if x.binding("src") and x.ar],
            "AW": [f"{x.name}({len(x.aw)} AW)" for x in self.xfers if x.binding("dst") and x.aw],
        }
        self._check_owned()
        self._mark("S3")
        drawn = " ".join(x.cells() for x in self.xfers)
        ids = ", ".join(f"{x.name} {x.done_before}->{x.id} ({x.polls} polls)" for x in self.xfers)
        sentinel = sum(GUARD + x.guarded_span(x.dst_stride) - x.reps * x.length for x in self.xfers)
        self.late_lines.append(
            (
                "CHK-DXM-BYTE-EXACT",
                f"all {N_TRANSFERS} destination spans equal the golden image byte for byte right "
                f"after each retirement, again {DRAIN_CYCLES} clk_smc_i cycles after the last copy "
                f"and again {DRAIN_CYCLES} clk_smc_i cycles after the last command, {sentinel} "
                f"sentinel bytes between and around the rows and at the place of one more row "
                f"unchanged, every source row unchanged; drawn={drawn}",
            )
        )
        return [
            (
                "CHK-DXM-DONE-ID",
                f"each of the {N_TRANSFERS} single NEXT_ID_0 reads returned DONE_0 + 1 (zero "
                f"skipped) and DONE_0 reached that id within {POLL_LIMIT} polls: {ids}; "
                f"drawn={drawn}",
            ),
            (
                "CHK-DXM-BURST-BOUND",
                f"every AR and AW burst recorded from the launch of a transfer to its checks "
                f"is INCR and touches only words of the source or destination rows of that "
                f"transfer, no burst was recorded "
                f"outside those windows, and each stays inside its bound (reduce set: "
                f"at most 2^MAX_LLEN beats inside a 2^(MAX_LLEN+3)-byte block; reduce clear: at "
                f"most {MAX_BEATS} beats inside a 2 KiB block): {'; '.join(bounds)}; binding "
                f"reduce-set transfers, a row crossing a 2^(MAX_LLEN+3)-byte block boundary "
                f"that is not a 2 KiB boundary: read side {self.binding['AR']}, write side "
                f"{self.binding['AW']}; drawn={drawn}",
            ),
        ]

    async def _reuse_leg(self, label: str, src: _Xfer, config: int, length: int) -> str:
        """Launches the geometry of `src` at a fresh base with `config` and `length`."""
        slot = N_TRANSFERS + (1 if label == "ND_CLEAR" else 2)
        x = src.clone(label, REGION + slot * CASE_SPAN)
        x.check_filters()
        # Past the tags of the drawn copies and apart from the other leg, so no two slots hold the
        # same pattern.
        tag = N_TRANSFERS * (1 if label == "ND_CLEAR" else 2) + src.idx
        self._seed_rows(x, tag)
        await self._program(x, config, length)
        reps_rb = -1
        if label == "ZERO_LENGTH":
            # The N the compare expects is the count in the register the DMA reads, so the
            # register has to hold the value this leg drew before the launch.
            reps_rb = await self.csr_read(f"{x.name}_REPS", DMA_CTRL_NUM_REPETITIONS_LO)
            assert reps_rb == x.reps, (
                f"CHK-DXM-ZERO-LENGTH-DONE FAIL: {x.name}: NUM_REPETITIONS_LO reads {reps_rb} "
                f"before the LENGTH 0 launch, not the drawn {x.reps} (ND leg reps "
                f"{self.xfers[self.nd_src].reps}); {src.cells()}"
            )
        ar0, aw0 = len(self._s.ar), len(self._s.aw)
        resp = await self._launch(x)
        if label == "ZERO_LENGTH":
            want = _retired(x.done_before, x.reps)
            await self._await_settle(x, want)
            self._check_id(x, label, done_compared=False)
            self._compare(x, tag, 0, label)
            self._collect(x, ar0, aw0, x.reps)
            cocotb.log.info(
                "OBS-DXM-ZERO-LENGTH-BURST: bursts from the LENGTH 0 launch to its checks, inside "
                "the drawn rows, not graded: AR %s; AW %s",
                _show(x.ar),
                _show(x.aw),
            )
            cocotb.log.info(
                "ZERO_LENGTH DONE_0: returned id %d, DONE_0 before the launch %d, after %d "
                "(delta %d), want %d, reads %s, drawn reps %d",
                x.id,
                x.done_before,
                x.done_after,
                x.done_after - x.done_before,
                want,
                x.done_reads,
                x.reps,
            )
            assert x.done_after == want, (
                f"CHK-DXM-ZERO-LENGTH-DONE FAIL: DONE_0 {x.done_after} after the LENGTH 0 launch "
                f"with NUM_REPETITIONS {x.reps}, want {want} (DONE_0 before the launch "
                f"{x.done_before} plus one retirement per repetition; returned id {x.id}, delta "
                f"{x.done_after - x.done_before}); {src.cells()}"
            )
            self.zero_leg = x
            self.legs.append((x, tag, 0, label))
            return (
                f"launch read returned the non-zero id {x.id} = DONE_0 before the launch "
                f"{x.done_before} plus one, all {GUARD + x.guarded_span(x.dst_stride)} destination "
                f"bytes kept the sentinel and the source rows are unchanged, right after the "
                f"command and again {DRAIN_CYCLES} clk_smc_i cycles later, and none of the "
                f"{len(x.ar)} AR and {len(x.aw)} AW bursts recorded touches a word outside the "
                f"drawn rows, after {x.polls} "
                f"DONE_0 reads that ended with two reads of {want} with tb_dma_busy low after "
                f"each; NUM_REPETITIONS_LO read back {reps_rb} before the launch; "
                f"launch read response {resp}, STATUS_0 0x{x.status:x}; CONFIG 0x{config:x} "
                f"LENGTH {length}; drawn={src.cells()}"
            )
        await self._await_done(x)
        self._check_id(x, label)
        self._compare(x, tag, 1, label)
        self._collect(x, ar0, aw0, 1)
        self.legs.append((x, tag, 1, label))
        return (
            f"launch read returned id {x.id} (DONE_0 before {x.done_before}), DONE_0 reached it "
            f"in {x.polls} polls (one retirement), the first {x.length}-byte destination row "
            f"equals the first source row and the other {x.reps - 1} rows and every gap of the "
            f"{GUARD + x.guarded_span(x.dst_stride)}-byte destination span kept the sentinel, the "
            f"source rows are unchanged, right after the command and again after the last command "
            f"plus {DRAIN_CYCLES} clk_smc_i cycles, and the {len(x.ar)} AR and {len(x.aw)} AW "
            f"bursts lie in the first source and destination row; NUM_REPETITIONS {x.reps}; "
            f"printed: launch read response {resp}, STATUS_0 0x{x.status:x}; CONFIG 0x{config:x} "
            f"LENGTH {length}; "
            f"drawn={src.cells()}"
        )

    async def _s4(self) -> list[tuple[str, str]]:
        src = self.xfers[self.nd_src]
        text = await self._reuse_leg(
            "ND_CLEAR", src, src.config & ~DMA_CONFIG_ENABLED_ND, src.length
        )
        self._mark("S4")
        self.late_lines.append(("CHK-DXM-ND-CLEAR", f"ENABLED_ND 0 copies one row: {text}"))
        return []

    async def _s5(self) -> list[tuple[str, str]]:
        src = self.xfers[self.zero_src]
        text = await self._reuse_leg("ZERO_LENGTH", src, src.config, 0)
        x = self.zero_leg
        assert x is not None, "zero-length leg did not run"
        self._mark("S5")
        self.late_lines.append(("CHK-DXM-ZERO-LENGTH", f"LENGTH 0 with ENABLED_ND set: {text}"))
        return [
            (
                "CHK-DXM-ZERO-LENGTH-DONE",
                f"DONE_0 {x.done_after} after the LENGTH 0 launch with NUM_REPETITIONS {x.reps} "
                f"= DONE_0 before the launch {x.done_before} plus one retirement per repetition "
                f"(counter cycle 2^32 - 2, never 0), the returned id {x.id} being DONE_0 before "
                f"plus one; DONE_0 reads {x.done_reads}; drawn={src.cells()}",
            ),
        ]

    async def body(self) -> None:
        try:
            await self._s1()
            await self._s2()
            for step, fn in (("S3", self._s3), ("S4", self._s4), ("S5", self._s5)):
                for chk, text in await fn():
                    self._chk(step, chk, text)
        finally:
            cocotb.top.tb_fcov_gate.value = 0
        assert self.launches == N_LAUNCHES, f"{self.launches} launches, want {N_LAUNCHES}"
        await ClockCycles(cocotb.top.clk_smc_i, DRAIN_CYCLES)
        # A write whose address was taken inside the window of a launch can land after the earlier
        # compares, so every destination is read again.
        for x in self.xfers:
            self._compare(x, x.idx, x.reps, f"{x.name} after the last command")
        for x, tag, rows, label in self.legs:
            self._compare(x, tag, rows, f"{label} after the last command")
        n_ar, n_aw = self._check_owned()
        assert len(self.owned) == N_LAUNCHES, f"{len(self.owned)} launches collected"
        self._mark("S6")
        for chk, text in self.late_lines:
            self._chk("S6", chk, text)
        self._chk(
            "S6",
            "CHK-DXM-BURST-OWNER",
            f"each of the {n_ar} AR and {n_aw} AW bursts recorded at SYS_OUT from before the first "
            f"launch to {DRAIN_CYCLES} clk_smc_i cycles after the last command belongs to one of "
            f"the {N_LAUNCHES} launches and passed the row check of that launch",
        )
        period = self.cfg.smc_clk_period_ns
        self.timeout_paths = [
            f"fuse sense <= {FUSE_SENSE_BOUND} clk_smc_i rises",
            f"SEP_IN driver guard {self.cfg.axi_timeout_ns} ns per access ({self.accesses})",
            f"DONE_0 poll <= {POLL_LIMIT} reads {POLL_CYCLES} clk_smc_i cycles apart per launch "
            f"({N_LAUNCHES - 1} launches, clk_smc_i {period} ns), the zero-length launch's "
            f"DONE_0 settle poll <= {POLL_LIMIT} reads, failing unless two reads in a row "
            f"return its pre-launch value plus NUM_REPETITIONS with tb_dma_busy low after each",
        ]
        cocotb.log.info(
            "CHK-TIMEOUT-PATHS: %d bounded waits: %s; expiry raises AssertionError",
            len(self.timeout_paths),
            "; ".join(self.timeout_paths),
        )
        self._nonvac()

    def _nonvac(self) -> None:
        assert [s for s, _ in self.steps] == list(STEPS), f"step order {self.steps}"
        stamps = [ps for _, ps in self.steps]
        assert all(b > a for a, b in zip(stamps, stamps[1:])), f"stamps not increasing {stamps}"
        assert self.chk_steps == list(CHECKS), f"checker lines {self.chk_steps}"
        rows = [x.name for x in self.xfers if x.reps >= 2]
        assert rows, f"no copy of two or more rows: {[x.cells() for x in self.xfers]}"
        # Only a copy that passed the compare after its retirement, the one after the last copy and
        # the one after the last command counts for its cell.
        graded = [x for x in self.xfers if x.compares == 3]
        compared = {x.programmed_cell() for x in graded}
        missing = sorted(set(CELLS) - compared)
        assert not missing, f"geometry cells without a compared copy: {missing}"
        shapes = {(x.src_reduce, x.dst_reduce, x.decouple_aw) for x in graded}
        assert shapes == set(SHAPES), f"burst-shaping cells compared: {sorted(shapes)}"
        legs = [(label, x.compares) for x, _, _, label in self.legs]
        assert legs == [("ND_CLEAR", 2), ("ZERO_LENGTH", 2)], f"compares of the legs: {legs}"
        ar, aw = self.binding["AR"], self.binding["AW"]
        assert ar and aw, f"binding reduce-set bursts: AR {ar}, AW {aw}"
        cocotb.log.info(
            "CHK-NONVAC: ordered fence S1 < ... < S6, checker lines in step order each after "
            "its own step, %d launches, %d of %d drawn copies of two or more rows (%s), each "
            "row at its stride; %d of %d geometry cells (row width x row count x source offset x "
            "destination offset) and %d of %d burst-shaping cells copied and compared three times, "
            "the ENABLED_ND-0 and the zero-length destination compared twice; "
            "binding reduce-set transfers with bursts observed: AR %d (%s), AW %d (%s); checker "
            "lines %s; stamps %s",
            self.launches,
            len(rows),
            N_TRANSFERS,
            ",".join(rows),
            len(compared),
            len(CELLS),
            len(shapes),
            len(SHAPES),
            len(ar),
            ",".join(ar),
            len(aw),
            ",".join(aw),
            ",".join(self.chk_ids),
            ",".join(f"{s}={ps}" for s, ps in self.steps),
        )
