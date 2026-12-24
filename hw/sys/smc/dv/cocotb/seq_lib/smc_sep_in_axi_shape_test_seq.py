# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP_IN transfer shape: narrow sizes, byte strobes, and burst types.

``port_table.adoc`` declares ``sep_axi_in_req_i`` as a 64-bit AXI4 input, and
``smc_local_xbar.sv`` converts it to the 32-bit local AXI-Lite fabric through
``axi_dw_converter -> axi_to_axi_lite``. That path is under test; the
expectations below come from AXI4 strobe and burst arithmetic and from the SMC
memory map (``memmap.adoc``, Single-Beat Register Access): "A burst to a register
region can answer `SLVERR` and leave the registers unchanged, or its beats can
reach the registers one at a time", which of the two depending on the unit and
the burst. A burst to the scratch registers is held to that pair of outcomes and
the one the design took is reported; bursts to the scratchpad RAM are supported
and have to complete:

* AxSIZE below the bus width is a narrow transfer, and the byte strobes the
  master derives from the address select the lanes. A 1-byte write must leave
  the other three bytes of the addressed word alone and a 2-byte write must
  leave the other half alone, so the readback word is the merge of the three
  writes rather than any one of them.
* A 2-beat INCR burst to the scratch registers that answers OKAY has landed its
  beats in two consecutive registers, and a 2-beat burst read that answers OKAY
  returns both in the same order.
* FIXED and WRAP multi-beat bursts to the scratch registers, at every beat size:
  after SLVERR the registers, read back before any further write, still hold
  their earlier values, so a path that errored the response but still wrote is
  caught; after OKAY they hold what the beats give when applied one at a time,
  so a burst answered OKAY and then dropped is caught. Any other response fails.
* A 16-beat INCR burst of full-width beats into the SPM: every beat must land
  at its own address and a 16-beat read must return them in order, so a
  splitter that drops, repeats or reorders beats past the first few is caught.

SCRATCH_COLD_0/1 are the targets of the narrow accesses and of every burst but
one; the two-beat WRAP of eight-byte beats covers SCRATCH_COLD_0..3. All four are
plain read/write storage with no side effects. They are read back after every
burst and restored to zero before the sequence ends.
"""

from __future__ import annotations

import os
import random

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import smc_addr, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq

SCRATCH_COLD_0 = smc_indexed_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR", 0)
SCRATCH_COLD_1 = smc_indexed_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR", 1)
# The registers the largest burst reaches: two beats of eight bytes.
SCRATCH_SPAN = tuple(
    smc_indexed_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR", i) for i in range(4)
)
SCRATCH_SPAN_BYTES = 4 * len(SCRATCH_SPAN)

BURST_FIXED = 0
BURST_INCR = 1
BURST_WRAP = 2

# Word written first, then partially overwritten by the narrow accesses.
WORD_SEED = 0x1111_1111
NARROW_BYTE = 0xAB
NARROW_HALF = 0xBEEF
WORD_AFTER_BYTE = 0x1111_11AB
WORD_AFTER_HALF = 0xBEEF_11AB

# Two beats of the INCR burst; the second must land in SCRATCH_COLD_1.
BURST_BEAT0 = 0x5A5A_0001
BURST_BEAT1 = 0x5A5A_0002
# Payload of the FIXED / WRAP bursts of register-width beats.
OTHER_BEAT0 = 0xDEAD_0001
OTHER_BEAT1 = 0xDEAD_0002
# Payload of the FIXED burst of full-width beats.
WIDE_BEAT0 = 0xFACE_0001_FACE_0002
WIDE_BEAT1 = 0xFACE_0003_FACE_0004
# FIXED and WRAP bursts of two beats at the byte, half-word and double-word
# sizes the 2-beat bursts above leave out. SCRATCH_COLD_0 is 16-byte aligned,
# so every WRAP here is aligned to its total size as AXI requires.
OTHER_SIZE_SHAPES = (
    ("fixed_byte_burst", 1, BURST_FIXED),
    ("wrap_byte_burst", 1, BURST_WRAP),
    ("fixed_half_burst", 2, BURST_FIXED),
    ("wrap_half_burst", 2, BURST_WRAP),
    ("wrap_dword_burst", 8, BURST_WRAP),
)


def _other_size_payload(length: int) -> int:
    beat = int.from_bytes(bytes([0xD0 + i for i in range(length)]), "little")
    return (beat << (8 * length)) | beat


# Sixteen full-width beats into the SPM, above the window other hosted
# sequences use and below the top of the memory.
LONG_BURST_BEATS = 16
LONG_BURST_BYTES = 8
LONG_BURST_BASE = smc_addr("SMC_TOP_SPM_MEMORY_BASE_ADDR") + 0x3_0000


def long_beat(index: int) -> int:
    return (0x10B0_0000_0000_0000 | (index << 32)) ^ (0x0000_0000_C0DE_0000 | index)


LONG_BURST_PAYLOAD = sum(long_beat(i) << (64 * i) for i in range(LONG_BURST_BEATS))
# Last page of the unmapped gap below mmode_region, which the fabric error
# slave answers with DECERR on the write channel as on the read channel the
# error-depth test proves.
UNIMPLEMENTED_ADDR = smc_addr("SMC_TOP_MMODE_REGION_BASE_ADDR") - 0x1000
AXI_RESP_OKAY = 0
AXI_RESP_SLVERR = 2
AXI_RESP_DECERR = 3
RESP_NAME = {AXI_RESP_OKAY: "OKAY", AXI_RESP_SLVERR: "SLVERR"}

# Seed-drawn shapes after the pinned legs: INCR of one or two beats on the two
# scratch registers, INCR of three to sixteen beats into an SPM page, and FIXED
# or WRAP bursts on the scratch pair, each at a drawn AxSIZE and aligned
# offset, plus one zero-strobe beat. One shape of each kind is drawn first and
# the remaining two kinds are drawn freely, so every seed carries every kind.
# A byte model of SCRATCH_COLD_0..3 gives the exact read-back after every shape.
DRAWN_SHAPES = 6
SCRATCH_PAIR_BYTES = 8
# Accesses of one scratch burst: the write and the readback of every word.
SCRATCH_SHAPE_ACCESSES = 1 + len(SCRATCH_SPAN)
# Byte lanes of the 64-bit SEP_IN write data bus: the lane the manager drives a beat in.
SEP_IN_BYTE_LANES = 8
SPM_DRAW_PAGE = smc_addr("SMC_TOP_SPM_MEMORY_BASE_ADDR") + 0x3_1000
SPM_PAGE_BYTES = 0x1000
SHAPE_KINDS = ("incr_scratch", "incr_spm", "fixed", "wrap")
BURST_NAME = {BURST_FIXED: "FIXED", BURST_INCR: "INCR", BURST_WRAP: "WRAP"}


def _model_burst(
    model: bytearray, burst: int, size: int, beats: int, offset: int, payload: int
) -> None:
    """Apply an accepted burst of `payload` (beat 0 in the low bytes) to `model`.

    An INCR burst fills consecutive addresses, a FIXED burst repeats one address and a WRAP
    burst fills its aligned window from the offset and wraps (AMBA AXI, burst addressing).

    The cocotbext manager places beat k's data and strobes in the lanes of offset + k * size,
    as for INCR, whatever the burst type (`AxiMasterWrite._process_write`), so a correct
    subordinate stores a beat only when the lane of the address the burst type gives that beat
    is the lane the manager drove; the other beats carry a zero strobe at that address.
    """
    if burst == BURST_INCR:
        model[offset : offset + beats * size] = payload.to_bytes(beats * size, "little")
        return
    window = beats * size
    base = offset - offset % window
    for beat in range(beats):
        data = (payload >> (8 * size * beat)) & ((1 << (8 * size)) - 1)
        at = offset if burst == BURST_FIXED else base + (offset - base + beat * size) % window
        if at % SEP_IN_BYTE_LANES != (offset + beat * size) % SEP_IN_BYTE_LANES:
            continue
        model[at : at + size] = data.to_bytes(size, "little")
    assert len(model) == SCRATCH_SPAN_BYTES, "a beat landed outside the modelled registers"


def draw_shapes(rng: random.Random) -> list[tuple[str, int, int, int, int, int]]:
    """(kind, AxSIZE, beats, byte offset, burst type, payload) per drawn shape."""
    plan = []
    kinds = list(SHAPE_KINDS)
    kinds += [rng.choice(SHAPE_KINDS) for _ in range(DRAWN_SHAPES - len(SHAPE_KINDS))]
    for kind in kinds:
        if kind == "incr_scratch":
            size = rng.choice((1, 2, 4))
            beats = rng.choice((1, 2))
            offset = rng.randrange(0, SCRATCH_PAIR_BYTES - beats * size + 1, size)
            burst = BURST_INCR
        elif kind == "incr_spm":
            size = rng.choice((1, 2, 4, 8))
            beats = rng.randint(3, 16)
            offset = rng.randrange(0, SPM_PAGE_BYTES - beats * size + 1, size)
            burst = BURST_INCR
        elif kind == "fixed":
            size = rng.choice((1, 2, 4))
            beats = rng.randint(2, 8)
            offset = rng.randrange(0, SCRATCH_PAIR_BYTES - size + 1, size)
            burst = BURST_FIXED
        else:
            size = rng.choice((1, 2, 4))
            beats = rng.choice([b for b in (2, 4, 8) if b * size <= SCRATCH_PAIR_BYTES])
            offset = rng.randrange(0, SCRATCH_PAIR_BYTES - size + 1, size)
            burst = BURST_WRAP
        plan.append((kind, size, beats, offset, burst, rng.getrandbits(8 * size * beats)))
    assert {kind for kind, *_rest in plan} == set(SHAPE_KINDS), plan
    return plan


def drawn_accesses(plan) -> int:
    shapes = sum(4 if kind == "incr_spm" else SCRATCH_SHAPE_ACCESSES for kind, *_rest in plan)
    return shapes + SCRATCH_SHAPE_ACCESSES


# Accesses this sequence issues over SEP_IN, before the OTHER_SIZE_SHAPES legs,
# which add SCRATCH_SHAPE_ACCESSES each whatever their response, and before the
# drawn shapes: 8 narrow accesses, 3 clears, 4 bursts with 4 readbacks each, the
# burst read, 4 SPM accesses, the unmapped write and 4 restores.
BASE_ACCESSES = 41
PINNED_ACCESSES = BASE_ACCESSES + SCRATCH_SHAPE_ACCESSES * len(OTHER_SIZE_SHAPES)
# Scoreboard value compares the pinned legs must book: twenty-four reads outside
# OTHER_SIZE_SHAPES carry an expectation, as do the four readbacks of each of its
# shapes. The 2-beat burst read is compared by the sequence itself.
MIN_VALUE_CHECKS = 24 + len(SCRATCH_SPAN) * len(OTHER_SIZE_SHAPES)


class smc_sep_in_axi_shape_test_seq(SmcCsrSeq):
    """Narrow sizes, byte strobes, and INCR, FIXED and WRAP bursts."""

    def __init__(self, name: str = "smc_sep_in_axi_shape_test_seq") -> None:
        super().__init__(name)
        self.seed = int(os.environ.get("RANDOM_SEED", "1"), 0)
        self.value_checks: int | None = None
        self.burst_outcomes: dict[str, str] = {}
        self.drawn_lines: dict[str, list[str]] = {k: [] for k in SHAPE_KINDS}
        self.zero_strobe_line = ""

    async def _axi(
        self,
        label: str,
        op: SmcSysAxiOp,
        addr: int,
        *,
        length: int = 4,
        beats: int = 1,
        burst: int = BURST_INCR,
        wdata: int = 0,
        expected: int | None = None,
        expect_error: bool = False,
        allow_error: bool = False,
    ) -> SmcSysAxiItem:
        item = SmcSysAxiItem(f"{op.value}_{label}")
        item.op = op
        item.addr = addr
        item.length = length
        item.beats = beats
        item.burst = burst
        item.wdata = wdata
        item.expected = expected
        if expect_error or allow_error:
            item.allow_error = True
        if expect_error:
            item.expect_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        return item

    async def _scratch_words(self, label: str, model: bytearray) -> None:
        """Read the scratch words back against the byte model (exact compares)."""
        for i, addr in enumerate(SCRATCH_SPAN):
            word = int.from_bytes(model[4 * i : 4 * i + 4], "little")
            await self._axi(f"{label}_rb{i}", SmcSysAxiOp.READ, addr, expected=word)

    async def _register_burst(
        self,
        label: str,
        model: bytearray,
        payload: int,
        *,
        size: int,
        beats: int,
        burst: int,
        offset: int = 0,
    ) -> str:
        """Write a burst to the scratch registers and hold it to the two documented outcomes."""
        item = await self._axi(
            label,
            SmcSysAxiOp.WRITE,
            SCRATCH_COLD_0 + offset,
            length=size,
            beats=beats,
            burst=burst,
            wdata=payload,
            allow_error=True,
        )
        assert item.resp_code in RESP_NAME, (
            f"{label}: {BURST_NAME[burst]} burst of {beats} {size}-byte beats at "
            f"0x{SCRATCH_COLD_0 + offset:08x} answered resp={item.resp_code}; memmap.adoc gives "
            f"SLVERR with the registers unchanged, or the beats landing one at a time"
        )
        if item.resp_code == AXI_RESP_OKAY:
            _model_burst(model, burst, size, beats, offset, payload)
        await self._scratch_words(label, model)
        return RESP_NAME[item.resp_code] + (
            ", beats landed" if item.resp_code == AXI_RESP_OKAY else ", registers unchanged"
        )

    async def _drawn_shape(self, n: int, shape, model: bytearray) -> None:
        kind, size, beats, offset, burst, payload = shape
        label = f"drawn{n}_{kind}"
        head = f"#{n} {BURST_NAME[burst]} size={size} beats={beats} +0x{offset:x}"
        if kind == "incr_scratch" and beats == 1:
            await self._axi(
                label, SmcSysAxiOp.WRITE, SCRATCH_COLD_0 + offset, length=size, wdata=payload
            )
            model[offset : offset + size] = payload.to_bytes(size, "little")
            await self._scratch_words(label, model)
            self.drawn_lines[kind].append(f"{head} OKAY, registers read back from the model")
        elif kind == "incr_spm":
            base = SPM_DRAW_PAGE + offset
            await self._axi(label, SmcSysAxiOp.WRITE, base, length=size, beats=beats, wdata=payload)
            beat_mask = (1 << (8 * size)) - 1
            await self._axi(
                f"{label}_beat0", SmcSysAxiOp.READ, base, length=size, expected=payload & beat_mask
            )
            await self._axi(
                f"{label}_beat_last",
                SmcSysAxiOp.READ,
                base + (beats - 1) * size,
                length=size,
                expected=(payload >> (8 * size * (beats - 1))) & beat_mask,
            )
            await self._axi(
                f"{label}_rd", SmcSysAxiOp.READ, base, length=size, beats=beats, expected=payload
            )
            self.drawn_lines[kind].append(
                f"{head} at 0x{base:08x} OKAY, first and last beat and the whole burst read back"
            )
        else:
            outcome = await self._register_burst(
                label, model, payload, size=size, beats=beats, burst=burst, offset=offset
            )
            self.drawn_lines[kind].append(f"{head} {outcome}")

    async def _zero_strobe(self, size: int, offset: int, data: int, model: bytearray) -> None:
        item = SmcSysAxiItem("write_drawn_zero_strobe")
        item.op = SmcSysAxiOp.WRITE
        item.addr = SCRATCH_COLD_0 + offset
        item.length = size
        item.wdata = data
        item.wstrb = 0
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert not item.timed_out and item.resp_code is not None, "zero-strobe beat: no response"
        await self._scratch_words("zero_strobe", model)
        self.zero_strobe_line = (
            f"zero-strobe beat size={size} +0x{offset:x} wdata=0x{data:x} BRESP={item.resp_code} "
            f"(reported), registers unchanged"
        )

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        rng = random.Random(self.seed)
        plan = draw_shapes(rng)
        zs_size = rng.choice((1, 2, 4))
        zs_offset = rng.randrange(0, SCRATCH_PAIR_BYTES - zs_size + 1, zs_size)
        zs_data = rng.getrandbits(8 * zs_size)
        drawn = (
            f"seed {self.seed} shapes "
            + " ".join(
                f"{k}/{BURST_NAME[b]}/size{sz}/beats{bt}/+0x{o:x}" for k, sz, bt, o, b, _p in plan
            )
            + f" zero_strobe size{zs_size}/+0x{zs_offset:x}"
        )
        cocotb.log.info("RAND-SEED: %d; RAND-DRAW: %s", self.seed, drawn)
        expected_accesses = PINNED_ACCESSES + drawn_accesses(plan)

        await self._axi("seed", SmcSysAxiOp.WRITE, SCRATCH_COLD_0, wdata=WORD_SEED)
        await self._axi("seed_rb", SmcSysAxiOp.READ, SCRATCH_COLD_0, expected=WORD_SEED)

        # AxSIZE=0: one byte into lane 0, the upper three bytes untouched.
        await self._axi("byte", SmcSysAxiOp.WRITE, SCRATCH_COLD_0, length=1, wdata=NARROW_BYTE)
        await self._axi("after_byte", SmcSysAxiOp.READ, SCRATCH_COLD_0, expected=WORD_AFTER_BYTE)
        # AxSIZE=1: two bytes into lanes 2 and 3, the lower half untouched.
        await self._axi("half", SmcSysAxiOp.WRITE, SCRATCH_COLD_0 + 2, length=2, wdata=NARROW_HALF)
        await self._axi("after_half", SmcSysAxiOp.READ, SCRATCH_COLD_0, expected=WORD_AFTER_HALF)
        # Narrow reads return the addressed lanes of the same word.
        await self._axi("byte_rd", SmcSysAxiOp.READ, SCRATCH_COLD_0, length=1, expected=NARROW_BYTE)
        await self._axi(
            "half_rd", SmcSysAxiOp.READ, SCRATCH_COLD_0 + 2, length=2, expected=NARROW_HALF
        )

        # Bursts to the scratch registers, each read back before anything else
        # writes them. `model` follows what the registers hold from here on.
        for i, addr in enumerate(SCRATCH_SPAN[1:], start=1):
            await self._axi(f"clear{i}", SmcSysAxiOp.WRITE, addr, wdata=0)
        model = bytearray(WORD_AFTER_HALF.to_bytes(SCRATCH_SPAN_BYTES, "little"))
        burst_payload = (BURST_BEAT1 << 32) | BURST_BEAT0
        incr = await self._register_burst(
            "incr_burst", model, burst_payload, size=4, beats=2, burst=BURST_INCR
        )
        held = int.from_bytes(model[:SCRATCH_PAIR_BYTES], "little")
        burst_rd = await self._axi(
            "incr_burst_rd", SmcSysAxiOp.READ, SCRATCH_COLD_0, beats=2, allow_error=True
        )
        assert burst_rd.resp_code in RESP_NAME, (
            f"AxLEN=1 INCR read of the scratch pair answered resp={burst_rd.resp_code}; "
            f"memmap.adoc gives SLVERR or the beats one at a time"
        )
        if burst_rd.resp_code == AXI_RESP_OKAY:
            assert burst_rd.rdata == held, (
                f"AxLEN=1 INCR read of the scratch pair returned 0x{burst_rd.rdata:016x}, the "
                f"registers hold 0x{held:016x}"
            )
        incr_rd = f"{RESP_NAME[burst_rd.resp_code]} 0x{burst_rd.rdata:x}"

        other_payload = (OTHER_BEAT1 << 32) | OTHER_BEAT0
        for label, burst in (("fixed_burst", BURST_FIXED), ("wrap_burst", BURST_WRAP)):
            self.burst_outcomes[label] = await self._register_burst(
                label, model, other_payload, size=4, beats=2, burst=burst
            )
        self.burst_outcomes["fixed_wide_burst"] = await self._register_burst(
            "fixed_wide_burst",
            model,
            (WIDE_BEAT1 << 64) | WIDE_BEAT0,
            size=8,
            beats=2,
            burst=BURST_FIXED,
        )
        for label, length, burst in OTHER_SIZE_SHAPES:
            self.burst_outcomes[label] = await self._register_burst(
                label, model, _other_size_payload(length), size=length, beats=2, burst=burst
            )

        # AxLEN=15 INCR of full-width beats into the SPM, read back beat by
        # beat at both ends and as one burst.
        await self._axi(
            "long_burst",
            SmcSysAxiOp.WRITE,
            LONG_BURST_BASE,
            length=LONG_BURST_BYTES,
            beats=LONG_BURST_BEATS,
            wdata=LONG_BURST_PAYLOAD,
        )
        await self._axi(
            "long_beat0", SmcSysAxiOp.READ, LONG_BURST_BASE, length=8, expected=long_beat(0)
        )
        await self._axi(
            "long_beat_last",
            SmcSysAxiOp.READ,
            LONG_BURST_BASE + (LONG_BURST_BEATS - 1) * LONG_BURST_BYTES,
            length=8,
            expected=long_beat(LONG_BURST_BEATS - 1),
        )
        await self._axi(
            "long_burst_rd",
            SmcSysAxiOp.READ,
            LONG_BURST_BASE,
            length=LONG_BURST_BYTES,
            beats=LONG_BURST_BEATS,
            expected=LONG_BURST_PAYLOAD,
        )

        # The drawn shapes on the scratch pair and the SPM page, then the
        # zero-strobe beat.
        for n, shape in enumerate(plan):
            await self._drawn_shape(n, shape, model)
        await self._zero_strobe(zs_size, zs_offset, zs_data, model)

        # The write channel of a region with no block behind it.
        monitor = getattr(getattr(self, "env", None), "axi_monitor", None)
        if monitor is not None:
            monitor.expected_decerr_addrs.add(UNIMPLEMENTED_ADDR)
        dead_wr = await self._axi(
            "unimplemented_wr",
            SmcSysAxiOp.WRITE,
            UNIMPLEMENTED_ADDR,
            wdata=0xDEAD_0000,
            allow_error=True,
        )
        assert dead_wr.resp_code == AXI_RESP_DECERR, (
            f"SEP_IN write to unimplemented 0x{UNIMPLEMENTED_ADDR:08x} answered "
            f"resp={dead_wr.resp_code}, expected DECERR"
        )

        for i, addr in enumerate(SCRATCH_SPAN):
            await self._axi(f"restore{i}", SmcSysAxiOp.WRITE, addr, wdata=0)

        self.assert_all_reachable(expected_accesses, "SEP_IN transfer shape")
        self.value_checks = self.env.scoreboard.sys_axi_value_checks_seen

        cocotb.log.info(
            "CHK-SEP-IN-NARROW-STROBES: SCRATCH_COLD_0 0x%08x -> AxSIZE=0 byte 0x%02x -> "
            "0x%08x -> AxSIZE=1 half 0x%04x at +2 -> 0x%08x; narrow reads returned "
            "0x%02x and 0x%04x; drawn %s; drawn=%s",
            WORD_SEED,
            NARROW_BYTE,
            WORD_AFTER_BYTE,
            NARROW_HALF,
            WORD_AFTER_HALF,
            NARROW_BYTE,
            NARROW_HALF,
            self.zero_strobe_line,
            drawn,
        )
        cocotb.log.info(
            "CHK-SEP-IN-BURST-INCR: AxLEN=1 INCR write of 0x%016x to the scratch pair answered "
            "%s and the pair read back 0x%016x; the AxLEN=1 INCR read answered %s; drawn INCR "
            "on the scratch pair: %s; drawn=%s",
            burst_payload,
            incr,
            held,
            incr_rd,
            "; ".join(self.drawn_lines["incr_scratch"]) or "none drawn",
            drawn,
        )
        cocotb.log.info(
            "CHK-SEP-IN-BURST-FIXED-WRAP: each FIXED and WRAP burst to the scratch registers "
            "answered SLVERR with the registers unchanged or OKAY with its beats landed one at a time: "
            "%s; drawn FIXED/WRAP shapes: %s; drawn=%s",
            ", ".join(f"{k}={v}" for k, v in self.burst_outcomes.items()),
            "; ".join(self.drawn_lines["fixed"] + self.drawn_lines["wrap"]) or "none drawn",
            drawn,
        )
        cocotb.log.info(
            "CHK-SEP-IN-DECERR-WRITE: SEP_IN write to the unmapped page 0x%08x answered DECERR",
            UNIMPLEMENTED_ADDR,
        )
        cocotb.log.info(
            "CHK-SEP-IN-BURST-LONG: AxLEN=%d INCR write of %d-byte beats at 0x%08x read back "
            "beat 0 = 0x%016x and beat %d = 0x%016x, and the AxLEN=%d read returned every beat "
            "in order; drawn INCR bursts into the SPM page: %s; drawn=%s",
            LONG_BURST_BEATS - 1,
            LONG_BURST_BYTES,
            LONG_BURST_BASE,
            long_beat(0),
            LONG_BURST_BEATS - 1,
            long_beat(LONG_BURST_BEATS - 1),
            LONG_BURST_BEATS - 1,
            "; ".join(self.drawn_lines["incr_spm"]) or "none drawn",
            drawn,
        )
