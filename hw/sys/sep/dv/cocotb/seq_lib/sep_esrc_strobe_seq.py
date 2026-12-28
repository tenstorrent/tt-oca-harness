# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Entropy-source register writes with byte stores, single-pulse and read-only registers.

The entropy-source register block takes AXI4-Lite write strobes
(``hw/sys/sep/doc/fabric.adoc``, SEP interconnect: "Write strobes remain
available on AXI4-Lite"), so a byte or halfword store changes only the fields
in its own byte lanes (IHI 0022 A3.4.3). Every byte or halfword store here has an
LSU shape: one beat, AxSIZE 0 or 1, WSTRB on the addressed lanes only, and the
LSU attributes of ``lsu_attrs``. The raw stores of the unstrobed-lane leg do not
(below).

The expected value of each field comes from its RDL access in the shared
register model (``register_fields``): a read-write field takes the strobed
bytes and keeps the others, a ``woset`` field only sets on a strobed 1, and a
read-only, write-only, volatile or ``woclr`` field is not compared. The
register is first written with a full word and read back; that read-back is
the old value of the byte store. Where the drawn byte equals the prime on the
compared bits of its lane, the lowest of those bits is flipped, so a lost store
changes the read-back. Every byte store carries ones on the byte lanes
its WSTRB leaves low, as a CPU store does: VeeR EL2 shifts the whole source
register onto the bus without masking it
(``vendor/chipsalliance/Cores-VeeR-EL2/upstream/design/lsu/el2_lsu_bus_buffer.sv``:439).
Those lanes are not written (IHI 0022 A3.4.3), so the expected value ignores
them. CTRL-ESRC-JUNK-LANES samples the W beat on ``s_axi`` and requires the ones
on every unstrobed lane of every byte store. CTRL-ESRC-STORE-SHAPE samples the
AW beat of every byte store on ``s_axi`` and requires the store address and
AWSIZE 0 (1 for a halfword); it logs the count of each AWSIZE it saw.
CTRL-ESRC-STORE-WSTRB samples the same W beat and requires WSTRB to strobe
exactly the addressed byte lanes, so every store, a keep-only store included,
is shown on the bus with the lanes it claims. A byte store whose lane holds no
graded bit (the lane-1 stores to FIFO_CTRL, BIW_OBS_CTRL and NOISE_OBS_CTRL) is
graded only on the fields it must keep. Each one is followed by a sentinel byte
store to lane 0 of the same register that flips its lowest graded bit, which
must read back flipped with the other graded bits kept
(CTRL-ESRC-KEEP-SENTINEL): a byte store into that register is shown to land.
FIPS_LOCK.LOCK stays 0 until the last step of the leg: the lock makes every
compared field ignore writes (``entropy_source.rdl`` ``swwel``), so a lock read as 1 before the leg is a bench-state failure. A byte
store of 0x01 to lane 0 of FIPS_LOCK, with ones on the other lanes, is the last
byte store of the leg and must read LOCK back as 1 (CTRL-ESRC-FIPS-LOCK-SET; LOCK
``woset``, "Write one to set the configuration lock"). It is the sentinel of the
lane-1 store of CHK-ESRC-FIPS-LOCK-HOLD: a byte store into FIPS_LOCK lands, and
LOCK takes a strobed write of one.
Only hardware reset clears the lock; after it only the FIPS_LOCK cell of the
unstrobed-lane leg writes the block, and FIPS_LOCK has no write lock.

The entropy-source host path narrows each beat in its 64-to-32-bit downsizer
(``u_esrc_axi_to_axi_lite.u_axi_dw_converter`` in
``hw/sys/sep/rtl/sep_crypto_axi_interconnect.sv``),
which copies only the bytes inside the AxSIZE window of the beat and drives the
other lanes to 0 (``vendor/pulp-platform/axi/upstream/src/axi_dw_downsizer.sv``).
The ones on the unstrobed lanes of a byte store therefore never reach the
register block. CHK-ESRC-STROBE, CHK-ESRC-FIPS-LOCK-HOLD, CHK-ESRC-INTR-TEST-LANE
and CHK-ESRC-W1C-LANE grade this end-to-end contract: the fill of a byte store on
the other lanes never reaches the register.
They do not grade what the register block does with data on a strobe-0 lane;
CHK-ESRC-UNSTROBED-LANE grades that on full-width beats (below).

INTR_TEST is single-pulse write-only: a 1 pulses the interrupt source, which
latches the matching INTR_STATUS bit ("Write one to pulse ...",
``entropy_source.rdl`` INTR_TEST; INTR_STATUS "Reports latched interrupt
status; write one to clear a bit"). The test bits of one byte lane go out in a
byte store, so the INTR_STATUS bits of that lane must set and the bits of the
other lanes must stay 0. The status bits are then all set by one full-word
INTR_TEST write and cleared one lane at a time by byte stores to INTR_STATUS:
after each store the bits of the cleared lanes read 0 and the bits of the other
lanes still read 1 (CHK-ESRC-W1C-LANE; INTR_STATUS ``woclr``, the ones on the
unstrobed lanes clear nothing). That phase runs with CTRL.MODULE_ENABLE and
FIFO_CTRL.ENABLE at 0, so no entropy-path event sets a status bit while it
runs ("Clearing this field holds the main state machine idle"; FIFO_CTRL
ENABLE "Enables FIFO writes").

MAIN_SM_STATUS.ALERT (``woclr``, lane 1) is set before its lane store: the leg
stops the noise driver, holds the raw noise at 0, and arms a short failing-window
trip (ALERT_THRESHOLD, HEALTH_TEST_WINDOW_SIZE and HEALTH_TEST_CTRL as
``seq_lib/sep_esrc_alert_seq.py`` sets them). Constant noise fails the
repetition test in each window, and the threshold count of failing windows
latches ALERT (``hw/ip/entropy_source/doc/architecture.adoc``, Persistent
Failure and AlertHang). CTRL.MODULE_ENABLE is then cleared, which leaves
AlertHang and keeps the sticky ALERT, so hardware does not set it again. A byte
store of 0xFF to lane 0, with ones on lane 1, must leave ALERT and ERR as they
read before it (CHK-ESRC-W1C-LANE; CTRL-ESRC-SM-ALERT-SET requires ALERT set
before the store). A lane-1 byte store of one to ALERT and ERR, with ones on the
other lanes, must then read ALERT 0 (CTRL-ESRC-SM-ALERT-W1C; "Write one or
reset the block to clear"). It is the sentinel of the lane-0 store: a byte
store into MAIN_SM_STATUS lands, and the lane-0 store is graded only after that
control: a bit that ignored every write would keep its value under any store. Clearing CTRL.MODULE_ENABLE "holds
the main state machine idle" (``entropy_source.rdl`` CTRL), so no new entry into
the alert path sets ALERT between the clear and its read. Every register the trip
programs then returns to its reset value. CTRL.MODULE_ENABLE stays 0 at the end
of the leg.

FIFO_RDATA and BIW_OBS_RDATA are read-only (``sw = r``); a read of either pops
one word ("Returns and removes the next BIW observe FIFO word"). A full-word
write to FIFO_RDATA must not move FIFO_STATUS.RPTR, and a full-word write to
BIW_OBS_RDATA must not move BIW_OBS_STATUS.RPTR. A read of each after its write
must move its RPTR by one, so the pointer is shown to observe a pop. RPTR is
graded rather than LEVEL: the noise keeps filling both FIFOs, so LEVEL moves
between the two reads, and RPTR moves only on a pop. The leg drives the raw
noise (``+esrc_noise_force``), sets BIW_OBS_CTRL.RAW_ENABLE, and waits, bounded,
for each LEVEL above 0 before its write, so the checks grade on every seed; a
FIFO that stays empty fails the leaf. The entropy source runs from reset
(CTRL.MODULE_ENABLE resets to 1) on the idle noise input, which is constant
until the driver starts, so its boot window fails the repetition count test.
The leg starts the driver, then pulses SW_RESET_N.trng_sw_rst_n, so the boot
window that the FIFO waits on sees only driven noise. Each write to a read-only
register must reach the entropy-source block: its B response is not DECERR,
which answers an address no slave decodes (IHI 0022, BRESP encoding), and a
write that ends without a response fails too (CTRL-ESRC-RO-WRITE-REACH). A write
that never reaches the block would also leave RPTR in place. No specification
line states whether that response is OKAY or SLVERR, so it is logged only, as is
the response of a read of INTR_TEST.

DEBUG_CTRL takes every SELECT_SIGNAL value from 255 down to 0, each with
SELECT_FREQ_DIV set to the value modulo 8, and each write reads back as written
(read-write fields in ``entropy_source.rdl``). The walk goes down from the
all-ones value, so every write changes a graded bit, each SELECT_SIGNAL bit is
cleared at least once, and the value 0 is written over a nonzero value. The selected and divided monitor signal has
no observer: ``hw/sys/sep/rtl/sep_trng.sv`` leaves ``signal_monitor_o`` open,
so only the register readback is graded.

The read-write pairs put a write to DEBUG_CTRL and a read of ALERT_THRESHOLD
(another 8-byte block) in flight together, issued 0 to RW_SKEW_MAX clocks
apart in either order. CTRL-ESRC-RW-OVERLAP requires every pair to have, on the
``s_axi`` pins, a clock in which the DEBUG_CTRL write (AW accepted) and the
ALERT_THRESHOLD read (AR accepted) are both unanswered (no B, no last R beat);
the line logs the AW, AR, B and R handshake clocks of each pair. Each pair writes a value
that differs on a compared bit from the DEBUG_CTRL value before it (the reset
value after the select walk, then the previous pair's value): where the draw
equals it, the lowest compared bit is flipped, so a lost write changes the
read-back. Each access is one
LSU-shape beat on its own ID. The register block takes one request per clock,
so a read and a write that reach it together are serialised. The write must read back as written and the read
must return the ALERT_THRESHOLD reset value, which nothing in this test
writes before the pairs (read-write fields in ``entropy_source.rdl``).

Unstrobed-lane leg. After the MAIN_SM_STATUS store and before the FIPS_LOCK
lane-0 store, each cell is one aligned AxSIZE 2 beat on ``s_axi``
(``env/sep_ext_raw_write.py``) with ones on every register byte lane whose
WSTRB bit is 0. These raw stores do not carry the LSU attributes: AxPROT is
0b010, AxCACHE 0b0011, and AxREGION, AxUSER and WUSER are 0. The AxSIZE window
covers the whole register, so the downsizer passes those ones to the register block. WSTRB is 1 only on the lowest register
lane that holds no writable field bit, with data 0 there (``strobe_lane``, from
the RDL access of each field); a register with a writable bit in every lane
takes WSTRB 0. No specification line states how this register block uses
WSTRB: ``fabric.adoc`` (SEP interconnect) leaves the permitted writes to the
register definition, and ``entropy_source.rdl`` has no strobe rule. IHI 0022
B1.1 lets an AXI4-Lite subordinate use the strobes, ignore them and write the
full word, or answer an error, so each expected value holds under every one of
those outcomes:

* read-write cells (INTR_ENABLE, FIFO_CTRL, BIW_OBS_CTRL, NOISE_OBS_CTRL, CTRL)
  hold every read-write bit at 1, so the full word written equals the held value;
* INTR_STATUS with every bit latched reads every bit set (held) or, after an
  OKAY store, every bit clear (full word, ``woclr``);
* INTR_TEST with INTR_STATUS clear leaves INTR_STATUS clear (held) or, after an
  OKAY store, sets exactly the INTR_TEST bits (full word, "Write one to pulse");
* MAIN_SM_STATUS with ALERT latched by the failing-window trip reads the held
  word or, after an OKAY store, the held word with ALERT clear (full word,
  ``woclr``); any other bit change fails.

An SLVERR store leaves the held value only. Each cell is graded on its own
outcome set. The leg does not grade whether the register block uses the
strobes: it grades only that each end value is one IHI 0022 B1.1 allows. Each
store must answer OKAY or SLVERR: DECERR answers an address no slave decodes. After
the INTR_STATUS and MAIN_SM_STATUS cells a strobed write of one clears the
latched bits. NOISE_OBS_CTRL.FLUSH (single pulse) gets data 1 on a strobe-0
lane, and its effect is not graded: the leg does not fill the raw-noise FIFO.
FIPS_LOCK gets data 1 on a strobe-0 lane after the lane-0 store has set LOCK;
a set ``woset`` bit reads 1 under every outcome, so that cell is logged only.

Negative controls change the stimulus so that a correct DUT fails the named
check; each one is off unless its plusarg is given:
``+sep_neg_esrc_strobe`` sends the first byte store of CHK-ESRC-STROBE to
another lane that holds compared bits, with those bits inverted;
``+sep_neg_esrc_fips_lock_hold`` sends the CHK-ESRC-FIPS-LOCK-HOLD store to
lane 0 as 0x01; ``+sep_neg_esrc_intr_test_lane`` makes the lane-0 INTR_TEST
store of CHK-ESRC-INTR-TEST-LANE a full-word write of every INTR_TEST bit;
``+sep_neg_esrc_w1c_lane`` makes the lane-0 INTR_STATUS clear of
CHK-ESRC-W1C-LANE a full-word write of one to every bit; ``+sep_neg_esrc_unstrobed`` puts WSTRB on register lane 0 of
the INTR_ENABLE cell with data 0 there, so the strobed lane clears held bits.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_ext_raw_write import SepExtRawWrite
from env.sep_fabric_common import RESP_DECERR, RESP_NAME, RESP_OKAY, RESP_SLVERR, lsu_kw
from env.sep_fabric_tap import AXPROT_LSU
from env.sep_seeded_rng import SepSeededRng
from sep_reg_meta import ENTROPY_SOURCE, register_fields, sym, word_reset

from seq_lib.sep_esrc_alert_seq import TRIP_THRESHOLD, TRIP_WINDOW
from seq_lib.sep_esrc_bringup_seq import (
    DECOR_CTRL_DIV8,
    RING_OSC_ALL_ON,
    SW_RESET_N,
    TRNG_SW_RST_N_MASK,
)

# Seed salt: the draws of this leg do not shift the other streams of the test.
ESRC_STROBE_SALT = 0x4553_5243
# Bound on the wait for the first main-FIFO word and for the ALERT latch: status
# polls spaced by FIFO_POLL_CYCLES clk_i edges. A FIFO still empty, or an ALERT
# still 0, after it fails the leaf. At the reset DECORRELATOR_CTRL.SAMPLE_CLK_DIV
# (63) and HEALTH_TEST_WINDOW_SIZE (2048) the boot window takes 2048 * 64 = 131072
# clk_i cycles, inside the bound.
FIFO_POLL_CYCLES = 512
FIFO_POLL_LIMIT = 400
# Read-write pairs: issue skews 0..RW_SKEW_MAX clocks in either order, RW_PAIRS of
# each, on IDs RW_RD_ID and RW_WR_ID; a pair still open, or a handshake of it not
# seen on the s_axi pins, after RW_DRAIN clocks fails.
RW_SKEW_MAX = 3
RW_PAIRS = 2
RW_RD_ID = 1
RW_WR_ID = 2
RW_DRAIN = 2000
# Data on the byte lanes a store's WSTRB leaves low.
JUNK = (1 << 64) - 1
# The failing-window trip of the MAIN_SM_STATUS store: (register, value) pairs.
ALERT_TRIP = (
    ("ALERT_THRESHOLD", TRIP_THRESHOLD),
    ("HEALTH_TEST_WINDOW_SIZE", TRIP_WINDOW),
    (
        "HEALTH_TEST_CTRL",
        ENTROPY_SOURCE.value("HEALTH_TEST_CTRL", ENABLE=0x7, REPETITION_LIMIT=5),
    ),
    ("DECORRELATOR_CTRL", DECOR_CTRL_DIV8),
    ("RING_OSC_ENABLE", RING_OSC_ALL_ON),
)
# Byte stored to lane 0 of MAIN_SM_STATUS; JUNK puts ones on the ALERT lane.
MAIN_SM_LANE0_DATA = 0xFF
# Unstrobed-lane leg: data on every register byte lane whose WSTRB bit is 0, the
# s_axi beat width, and the bound on the B response of a raw store in clk_i cycles.
UNSTROBED_FILL = 0xFFFF_FFFF
BEAT_BYTES = 8
UNSTROBED_TIMEOUT_CYCLES = 2000
# Read-write cells of the unstrobed-lane leg, in order; CTRL comes last because
# its held value sets CTRL.MODULE_ENABLE.
UNSTROBED_RW = ("INTR_ENABLE", "FIFO_CTRL", "BIW_OBS_CTRL", "NOISE_OBS_CTRL", "CTRL")
NEG_STROBE = "sep_neg_esrc_strobe"
NEG_FIPS_LOCK_HOLD = "sep_neg_esrc_fips_lock_hold"
NEG_UNSTROBED = "sep_neg_esrc_unstrobed"
NEG_INTR_TEST_LANE = "sep_neg_esrc_intr_test_lane"
NEG_W1C_LANE = "sep_neg_esrc_w1c_lane"


def esrc_addr(reg: str) -> int:
    return sym(f"ENTROPY_SOURCE_{reg}_REG_ADDR")


def field_mask(reg: str, name: str) -> int:
    _w, fields = register_fields(esrc_addr(reg))
    return next(f.mask for f in fields if f.name == name)


def graded_mask(addr: int) -> int:
    """Bits whose value after a write the RDL fixes: plain read-write and woset fields."""
    _w, fields = register_fields(addr)
    mask = 0
    for f in fields:
        if f.access == "read-write" and not f.volatile and f.write_modifier in (None, "oneToSet"):
            mask |= f.mask
    return mask


def expected_after_store(addr: int, old: int, data: int, lane: int, nbytes: int) -> int:
    """Register value after a store of ``nbytes`` at byte ``lane``, from the RDL access."""
    lanes = ((1 << (8 * nbytes)) - 1) << (8 * lane)
    wdata = (data << (8 * lane)) & lanes
    _w, fields = register_fields(addr)
    new = old
    for f in fields:
        if f.access != "read-write" or f.volatile:
            continue
        hit = f.mask & lanes
        if f.write_modifier is None:
            new = (new & ~hit) | (wdata & hit)
        elif f.write_modifier == "oneToSet":
            new |= wdata & hit
    return new & 0xFFFF_FFFF


async def _capture_w() -> tuple[int, int]:
    """WDATA and WSTRB of the next W handshake on s_axi."""
    dut = cocotb.top
    while True:
        await RisingEdge(dut.clk_i)
        if dut.s_axi_wvalid.value == 1 and dut.s_axi_wready.value == 1:
            return int(dut.s_axi_wdata.value), int(dut.s_axi_wstrb.value)


class _RwPairPins:
    """s_axi handshake clocks of one read-write pair, counted from its start: AW and
    B with ID RW_WR_ID, AR and the last R beat with ID RW_RD_ID."""

    def __init__(self) -> None:
        top = cocotb.top
        self._chans = (
            ("aw", top.s_axi_awvalid, top.s_axi_awready, top.s_axi_awid, RW_WR_ID, None),
            ("ar", top.s_axi_arvalid, top.s_axi_arready, top.s_axi_arid, RW_RD_ID, None),
            ("b", top.s_axi_bvalid, top.s_axi_bready, top.s_axi_bid, RW_WR_ID, None),
            ("r", top.s_axi_rvalid, top.s_axi_rready, top.s_axi_rid, RW_RD_ID, top.s_axi_rlast),
        )
        self.clk: dict[str, int] = {}
        self._task = cocotb.start_soon(self._run())

    async def _run(self) -> None:
        n = 0
        while True:
            await RisingEdge(cocotb.top.clk_i)
            n += 1
            for ch, valid, ready, ident, want, last in self._chans:
                if ch in self.clk or _pin(valid) != 1 or _pin(ready) != 1:
                    continue
                if _pin(ident) == want and (last is None or _pin(last) == 1):
                    self.clk[ch] = n

    def complete(self) -> bool:
        return len(self.clk) == len(self._chans)

    def stop(self) -> None:
        self._task.kill()

    def overlap(self) -> bool:
        """A clock after both requests are accepted and before either is answered."""
        c = self.clk
        return self.complete() and max(c["aw"], c["ar"]) < min(c["b"], c["r"])

    def text(self) -> str:
        return ",".join(f"{ch}={self.clk.get(ch)}" for ch, *_ in self._chans)


def _pin(sig) -> int | None:
    try:
        return int(sig.value)
    except ValueError:
        return None


async def _capture_aw() -> tuple[int, int]:
    """AWADDR and AWSIZE of the next AW handshake on s_axi."""
    dut = cocotb.top
    while True:
        await RisingEdge(dut.clk_i)
        if dut.s_axi_awvalid.value == 1 and dut.s_axi_awready.value == 1:
            return int(dut.s_axi_awaddr.value), int(dut.s_axi_awsize.value)


def strobe_lane(reg: str) -> int | None:
    """Lowest byte lane of ``reg`` that holds no writable field bit; None when every
    lane holds one."""
    _w, fields = register_fields(esrc_addr(reg))
    writable = sum(f.mask for f in fields if f.access != "read-only")
    return next((lane for lane in range(4) if not writable >> (8 * lane) & 0xFF), None)


def raw_beat(addr: int, lane: int | None) -> tuple[int, int]:
    """(WDATA, WSTRB) of a full-width beat at ``addr``: WSTRB on register ``lane``
    only (0 when ``lane`` is None), data 0 on that lane, UNSTROBED_FILL on the other
    register lanes."""
    off = addr % BEAT_BYTES
    if lane is None:
        return UNSTROBED_FILL << (8 * off), 0
    word = UNSTROBED_FILL & ~(0xFF << (8 * lane))
    return word << (8 * off), 1 << (off + lane)


def _unstrobed(strb: int, lanes: int = 8) -> int:
    return sum(0xFF << (8 * i) for i in range(lanes) if not strb >> i & 1)


class _JunkLanes:
    """Within the block, every W beat of ``drv`` carries JUNK on its unstrobed lanes."""

    def __init__(self, drv) -> None:
        self.src = drv.channels["w_delay"]
        self.lanes = len(self.src.bus.wstrb)

    def __enter__(self):
        send = self.src.send

        async def junk_send(w):
            w.wdata = int(w.wdata) | (JUNK & _unstrobed(int(w.wstrb), self.lanes))
            await send(w)

        self.src.send = junk_send
        return self

    def __exit__(self, *exc) -> None:
        del self.src.send


@dataclass(frozen=True)
class EsrcStore:
    """A full-word prime, then a store of ``nbytes`` at byte ``lane``."""

    reg: str
    prime: int
    lane: int
    nbytes: int
    data: int


# Registers whose byte stores this leg walks, with the fields each prime sets to
# 1. A store to one lane leaves the fields of every other lane in place, so a
# register with fields in several lanes takes a store in each lane.
_MERGE_TARGETS: tuple[tuple[str, tuple[str, ...], tuple[int, ...]], ...] = (
    (
        "CTRL",
        (
            "MODULE_ENABLE",
            "AUTOTUNE_ENABLE",
            "BYPASS_ENTROPY_COMPRESSOR",
            "SHA256_WHITENING_ENABLE",
        ),
        (2,),
    ),
    (
        "INTR_ENABLE",
        (
            "HEALTH_TEST_FAILED",
            "FIFO_ERROR",
            "FIFO_OVERFLOW",
            "FIFO_UNDERFLOW",
            "PERSISTENT_FAILURE",
            "AUTOTUNE_FAIL",
            "BIW_OBS_OVERFLOW",
            "NOISE_OBS_OVERFLOW",
        ),
        (0, 1, 2, 3),
    ),
    ("FIFO_CTRL", ("ENABLE", "ENTROPY_CHURN_ENABLE"), (1,)),
    ("BIW_OBS_CTRL", ("RAW_ENABLE",), (1,)),
    ("NOISE_OBS_CTRL", ("RAW_ENABLE", "LANE_SEL"), (1,)),
)

# Full-word value walk: one named field bit at a time is written to 1 and back to
# its reset value, and both read-backs are compared.
_WALK_BITS: tuple[tuple[str, str, tuple[int, ...]], ...] = (
    (
        "RING_OSC_TUNE",
        "SAMPLE_CLK_DETUNE",
        tuple(range(field_mask("RING_OSC_TUNE", "SAMPLE_CLK_DETUNE").bit_count())),
    ),
    ("HEALTH_TEST_WINDOW_SIZE", "SIZE", (13,)),
)


def _keep_only(s: EsrcStore) -> bool:
    """The store's lanes hold no graded bit, so only the kept fields are graded."""
    lanes = ((1 << (8 * s.nbytes)) - 1) << (8 * s.lane)
    return not graded_mask(esrc_addr(s.reg)) & lanes


def differ(value: int, prior: int, graded: int) -> int:
    """``value`` with its lowest graded bit flipped when its graded bits equal
    ``prior``'s, so a lost write changes the read-back."""
    if graded and not (value ^ prior) & graded:
        value ^= graded & -graded
    return value


def differ_on_lane(data: int, prime: int, graded: int, lane: int) -> int:
    """``differ`` for a byte stored to ``lane`` over the prime."""
    lane_graded = graded & (0xFF << (8 * lane))
    return differ(data << (8 * lane), prime, lane_graded) >> (8 * lane)


class SepEsrcStrobeCfg:
    """The seeded byte stores of the leg: one per (register, prime, lane)."""

    def __init__(self, seed: int) -> None:
        self.seed = seed
        rng = SepSeededRng(seed ^ ESRC_STROBE_SALT)
        stores: list[EsrcStore] = []
        for reg, names, lanes in _MERGE_TARGETS:
            ones = sum(field_mask(reg, n) for n in names)
            reset = word_reset(esrc_addr(reg))
            graded = graded_mask(esrc_addr(reg))
            for prime in ((reset & ~ones) | ones, reset & ~ones):
                for lane in lanes:
                    data = differ_on_lane(rng.getrandbits(8), prime, graded, lane)
                    stores.append(EsrcStore(reg, prime, lane, 1, data))
        self.stores = tuple(stores)
        self.fips_lock_byte = rng.getrandbits(8)
        dbg = graded_mask(esrc_addr("DEBUG_CTRL"))
        prior = word_reset(esrc_addr("DEBUG_CTRL"))
        pairs: list[tuple[int, int]] = []
        for skew in range(-RW_SKEW_MAX, RW_SKEW_MAX + 1):
            for _ in range(RW_PAIRS):
                prior = differ(rng.getrandbits(32) & dbg, prior, dbg)
                pairs.append((skew, prior))
        self.rw_pairs = tuple(pairs)

    def summary(self) -> str:
        regs = sorted({s.reg for s in self.stores})
        return f"seed={self.seed} stores={len(self.stores)} regs={','.join(regs)}"


class SepEsrcStrobe:
    """Drives the entropy-source byte-store leg; ``fails`` collects every FAIL line."""

    def __init__(self, test, cfg: SepEsrcStrobeCfg) -> None:
        self.test = test
        self.cfg = cfg
        self.log = test.logger
        self.fails: list[str] = []
        self.merge_ok = 0
        self.junk_stores = 0
        self.junk_seen = 0
        self.shape_seen = 0
        self.shape_bad = ""
        self.strb_seen = 0
        self.strb_bad = ""
        self.sentinels = 0
        self.sentinel_bad: list[str] = []
        self.aw_sizes: dict[int, int] = {}
        self.rw_overlaps = 0
        self.rw_clocks: list[str] = []
        self.raw: SepExtRawWrite | None = None
        self.unstrobed_cells = 0
        self.neg_unstrobed = NEG_UNSTROBED in cocotb.plusargs

    def _fail(self, line: str) -> None:
        self.fails.append(line)
        self.log.error(line)

    async def _restart_trng(self) -> None:
        """Reset the TRNG once the noise driver runs, so its boot window starts on driven noise."""
        saved = await self._rd(SW_RESET_N)
        await self._wr(SW_RESET_N, saved & ~TRNG_SW_RST_N_MASK)
        await self._wr(SW_RESET_N, saved)
        got = await self._rd(SW_RESET_N)
        if not saved & TRNG_SW_RST_N_MASK or got != saved:
            raise AssertionError(
                f"CTRL-MISSING ESRC-TRNG-RESTART: SW_RESET_N 0x{saved:08x} -> 0x{got:08x}"
            )
        self.log.info("CTRL-ESRC-TRNG-RESTART seen: SW_RESET_N=0x%08x after the trng pulse", got)

    async def _rd(self, addr: int) -> int:
        seq = await self.test._lsu(SepAxiOp.READ, addr, 4)
        if not seq.resp_ok:
            raise AssertionError(f"ESRC read @0x{addr:08x} resp={seq.resp_code} not OKAY")
        return seq.rdata & 0xFFFF_FFFF

    async def _wr(self, addr: int, data: int, nbytes: int = 4, **kw):
        if nbytes < 4:
            return await self._junk_store(addr, data, nbytes)
        seq = await self.test._lsu(SepAxiOp.WRITE, addr, nbytes, data, **kw)
        if not kw and not seq.resp_ok:
            raise AssertionError(f"ESRC write @0x{addr:08x} resp={seq.resp_code} not OKAY")
        return seq

    async def _junk_store(self, addr: int, data: int, nbytes: int):
        """A byte or halfword store with JUNK on the other lanes of its W beat."""
        cap = cocotb.start_soon(_capture_w())
        cap_aw = cocotb.start_soon(_capture_aw())
        with _JunkLanes(self.test.env.axi_agent.driver.axi.driver):
            seq = await self.test._lsu(SepAxiOp.WRITE, addr, nbytes, data)
        if not seq.resp_ok:
            raise AssertionError(f"ESRC write @0x{addr:08x} resp={seq.resp_code} not OKAY")
        self.junk_stores += 1
        want_strb = ((1 << nbytes) - 1) << (addr & 0x7)
        if cap.done():
            wdata, wstrb = cap.result()
            unst = _unstrobed(wstrb)
            if wstrb and unst and wdata & unst == JUNK & unst:
                self.junk_seen += 1
            if wstrb == want_strb:
                self.strb_seen += 1
            elif not self.strb_bad:
                self.strb_bad = (
                    f"first miss WSTRB 0x{wstrb:02x}, want 0x{want_strb:02x} for the store"
                    f" at 0x{addr:08x}"
                )
        else:
            cap.cancel()
            self.strb_bad = self.strb_bad or f"no W handshake for the store at 0x{addr:08x}"
        want_size = nbytes.bit_length() - 1
        if cap_aw.done():
            awaddr, awsize = cap_aw.result()
            self.aw_sizes[awsize] = self.aw_sizes.get(awsize, 0) + 1
            if awaddr == addr and awsize == want_size:
                self.shape_seen += 1
            elif not self.shape_bad:
                self.shape_bad = (
                    f"first miss AWADDR 0x{awaddr:08x} AWSIZE {awsize},"
                    f" want 0x{addr:08x} AWSIZE {want_size}"
                )
        else:
            cap_aw.cancel()
            self.shape_bad = self.shape_bad or f"no AW handshake for the store at 0x{addr:08x}"
        return seq

    def _ctrl_lines(self) -> None:
        """The stimulus controls of the leg; each missing one is logged, then the leg fails."""
        missing: list[str] = []
        n = self.junk_stores
        sizes = ",".join(f"{k}:{v}" for k, v in sorted(self.aw_sizes.items()))
        if self.shape_seen != n or not n:
            missing.append(
                f"CTRL-MISSING ESRC-STORE-SHAPE: {self.shape_seen} of {n} byte stores had"
                f" the store address and AWSIZE log2(bytes) on s_axi; AWSIZE:count {sizes};"
                f" {self.shape_bad}"
            )
        else:
            self.log.info(
                "CTRL-ESRC-STORE-SHAPE seen: %d of %d byte stores had the store address and"
                " AWSIZE log2(bytes) on s_axi; AWSIZE:count %s",
                self.shape_seen,
                n,
                sizes,
            )
        if self.strb_seen != n or not n:
            missing.append(
                f"CTRL-MISSING ESRC-STORE-WSTRB: {self.strb_seen} of {n} byte stores strobed"
                f" exactly the addressed lanes on s_axi; {self.strb_bad}"
            )
        else:
            self.log.info(
                "CTRL-ESRC-STORE-WSTRB seen: %d of %d byte stores strobed exactly the addressed"
                " lanes on s_axi",
                self.strb_seen,
                n,
            )
        want_sent = sum(1 for s in self.cfg.stores if _keep_only(s))
        if self.sentinel_bad or self.sentinels != want_sent or not want_sent:
            missing.append(
                f"CTRL-MISSING ESRC-KEEP-SENTINEL: {self.sentinels} of {want_sent} lane-0"
                f" sentinel stores flipped their bit; {'; '.join(self.sentinel_bad[:4])}"
            )
        else:
            self.log.info(
                "CTRL-ESRC-KEEP-SENTINEL seen: %d of %d lane-0 sentinel stores after a keep-only"
                " store flipped their bit and kept the others",
                self.sentinels,
                want_sent,
            )
        if self.junk_seen != n or not n:
            missing.append(
                f"CTRL-MISSING ESRC-JUNK-LANES: {self.junk_seen} of {n} byte"
                " stores showed ones on every unstrobed s_axi lane"
            )
        else:
            self.log.info(
                "CTRL-ESRC-JUNK-LANES seen: %d of %d byte stores carried ones on every"
                " unstrobed s_axi lane",
                self.junk_seen,
                n,
            )
        pairs = len(self.cfg.rw_pairs)
        clocks = " ".join(self.rw_clocks)
        if self.rw_overlaps != pairs:
            missing.append(
                f"CTRL-MISSING ESRC-RW-OVERLAP: {self.rw_overlaps} of {pairs} pairs had the"
                f" write and the read both accepted and unanswered on s_axi; skew:clocks {clocks}"
            )
        else:
            self.log.info(
                "CTRL-ESRC-RW-OVERLAP seen: %d of %d pairs had the write and the read both"
                " accepted and unanswered on s_axi; skew:clocks %s",
                self.rw_overlaps,
                pairs,
                clocks,
            )
        for line in missing:
            self.log.error(line)
        if missing:
            raise AssertionError(missing[0])

    async def run(self) -> None:
        lock_addr = esrc_addr("FIPS_LOCK")
        lock = await self._rd(lock_addr)
        if lock & field_mask("FIPS_LOCK", "LOCK"):
            raise AssertionError(
                f"CTRL-MISSING ESRC-STROBE-UNLOCKED: FIPS_LOCK=0x{lock:08x} before the leg"
            )
        self.log.info("CTRL-ESRC-STROBE-UNLOCKED seen: FIPS_LOCK=0x%08x", lock)

        noise = self.test.start_esrc_noise_driver(seed_base=self.cfg.seed)
        try:
            await self._restart_trng()
            await self._ro_write()
            await self._merge()
            await self._fips_lock_store()
            await self._intr_test()
            await self._value_walk()
            await self._debug_select_walk()
            await self._rw_pairs()
            for reg, _names, _lanes in _MERGE_TARGETS:
                await self._wr(esrc_addr(reg), word_reset(esrc_addr(reg)))
        finally:
            await noise.stop()
        await self._main_sm_keep()
        await self._unstrobed_lane()
        await self._fips_lock_set()
        await self._fips_lock_unstrobed()
        self._ctrl_lines()
        if self.fails:
            raise AssertionError(f"ESRC strobe leg: {len(self.fails)} failure(s): {self.fails[0]}")

    async def _merge(self) -> None:
        neg = NEG_STROBE in cocotb.plusargs
        for s in self.cfg.stores:
            addr = esrc_addr(s.reg)
            mask = graded_mask(addr)
            await self._wr(addr, s.prime)
            old = await self._rd(addr)
            if (old ^ s.prime) & mask:
                self._fail(
                    f"CHK-ESRC-STROBE FAIL: {s.reg} prime 0x{s.prime:08x} read back 0x{old:08x}"
                    f" mask 0x{mask:08x}"
                )
                continue
            if neg:
                neg = False
                await self._neg_strobe_store(s, addr, old, mask)
            else:
                await self._wr(addr + s.lane, s.data, s.nbytes)
            got = await self._rd(addr)
            want = expected_after_store(addr, old, s.data, s.lane, s.nbytes)
            if (got ^ want) & mask:
                self._fail(
                    f"CHK-ESRC-STROBE FAIL: {s.reg} old 0x{old:08x} store 0x{s.data:02x}@lane{s.lane}"
                    f" read 0x{got:08x} want 0x{want:08x} mask 0x{mask:08x}"
                )
                continue
            self.merge_ok += 1
            self.log.info(
                "CHK-ESRC-STROBE PASS: %s old=0x%08x store=0x%02x@lane%d read=0x%08x mask=0x%08x",
                s.reg,
                old,
                s.data,
                s.lane,
                got,
                mask,
            )
            if _keep_only(s):
                await self._keep_sentinel(s.reg, addr, got, mask)
        if self.merge_ok != len(self.cfg.stores):
            self._fail(
                f"CHK-ESRC-STROBE FAIL: {self.merge_ok} of {len(self.cfg.stores)} byte stores matched"
            )
        else:
            self.log.info(
                "CHK-ESRC-STROBE PASS: %d byte store(s) kept every field outside their lane",
                self.merge_ok,
            )

    async def _neg_strobe_store(self, s: EsrcStore, addr: int, old: int, mask: int) -> None:
        """Negative control of CHK-ESRC-STROBE: the store goes to the lowest other lane
        with compared bits, with those bits inverted, so the compare fails."""
        lane = next(n for n in range(4) if n != s.lane and mask >> (8 * n) & 0xFF)
        data = (~old >> (8 * lane)) & 0xFF
        self.log.info(
            "INFO-NEG-CONTROL seed=%d plusarg=%s chk=CHK-ESRC-STROBE: %s store 0x%02x goes to"
            " lane %d instead of lane %d",
            self.cfg.seed,
            NEG_STROBE,
            s.reg,
            data,
            lane,
            s.lane,
        )
        await self._wr(addr + lane, data, s.nbytes)

    async def _keep_sentinel(self, reg: str, addr: int, cur: int, mask: int) -> None:
        """A lane-0 byte store that flips the lowest graded bit of lane 0 of ``reg``."""
        data = differ_on_lane(cur & 0xFF, cur, mask, 0)
        await self._wr(addr, data, 1)
        got = await self._rd(addr)
        want = expected_after_store(addr, cur, data, 0, 1)
        if (got ^ want) & mask or not (got ^ cur) & mask & 0xFF:
            self.sentinel_bad.append(
                f"{reg} 0x{cur:08x} store 0x{data:02x}@lane0 read 0x{got:08x} want 0x{want:08x}"
            )
            return
        self.sentinels += 1
        self.log.info(
            "CTRL-ESRC-KEEP-SENTINEL: %s 0x%08x store 0x%02x@lane0 read 0x%08x",
            reg,
            cur,
            data,
            got,
        )

    async def _fips_lock_store(self) -> None:
        """A byte store to lane 1 of FIPS_LOCK leaves LOCK (bit 0, woset) at 0."""
        addr = esrc_addr("FIPS_LOCK")
        if NEG_FIPS_LOCK_HOLD in cocotb.plusargs:
            self.log.info(
                "INFO-NEG-CONTROL seed=%d plusarg=%s chk=CHK-ESRC-FIPS-LOCK-HOLD: the store"
                " goes to lane 0 as 0x01",
                self.cfg.seed,
                NEG_FIPS_LOCK_HOLD,
            )
            await self._wr(addr, 0x01, 1)
        else:
            await self._wr(addr + 1, self.cfg.fips_lock_byte, 1)
        got = await self._rd(addr)
        if got & field_mask("FIPS_LOCK", "LOCK"):
            self._fail(f"CHK-ESRC-FIPS-LOCK-HOLD FAIL: FIPS_LOCK=0x{got:08x} after a lane-1 store")
        else:
            self.log.info(
                "CHK-ESRC-FIPS-LOCK-HOLD PASS: FIPS_LOCK=0x%08x after store 0x%02x@lane1",
                got,
                self.cfg.fips_lock_byte,
            )

    async def _fips_lock_set(self) -> None:
        """A byte store of 0x01 to lane 0 of FIPS_LOCK sets LOCK."""
        addr = esrc_addr("FIPS_LOCK")
        await self._wr(addr, 0x01, 1)
        got = await self._rd(addr)
        if not got & field_mask("FIPS_LOCK", "LOCK"):
            raise AssertionError(
                f"CTRL-MISSING ESRC-FIPS-LOCK-SET: FIPS_LOCK=0x{got:08x} after store 0x01@lane0,"
                " expected LOCK 1"
            )
        self.log.info("CTRL-ESRC-FIPS-LOCK-SET seen: FIPS_LOCK=0x%08x after store 0x01@lane0", got)

    async def _intr_test(self) -> None:
        """Byte store of one lane's INTR_TEST bits sets that lane's INTR_STATUS bits only."""
        ctrl, fifo_ctrl = esrc_addr("CTRL"), esrc_addr("FIFO_CTRL")
        status, test = esrc_addr("INTR_STATUS"), esrc_addr("INTR_TEST")
        await self._wr(ctrl, word_reset(ctrl) & ~field_mask("CTRL", "MODULE_ENABLE"))
        await self._wr(fifo_ctrl, word_reset(fifo_ctrl) & ~field_mask("FIFO_CTRL", "ENABLE"))
        _w, fields = register_fields(test)
        all_bits = sum(f.mask for f in fields)
        rd = await self.test._lsu(SepAxiOp.READ, test, 4, allow_ungraded_read_resp=True)
        self.log.info(
            "INFO-ESRC-INTR-TEST-READ: resp=%d rdata=0x%08x", rd.resp_code, rd.rdata & 0xFFFF_FFFF
        )
        for lane in range(4):
            lane_bits = all_bits & (0xFF << (8 * lane))
            await self._wr(status, all_bits)
            pre = await self._rd(status)
            if pre & all_bits:
                raise AssertionError(
                    f"CTRL-MISSING ESRC-INTR-TEST-PRE: INTR_STATUS=0x{pre:08x} after the clear,"
                    f" lane {lane}"
                )
            self.log.info("CTRL-ESRC-INTR-TEST-PRE seen: INTR_STATUS=0x%08x lane %d", pre, lane)
            if lane == 0 and NEG_INTR_TEST_LANE in cocotb.plusargs:
                self._neg_full_word(NEG_INTR_TEST_LANE, "CHK-ESRC-INTR-TEST-LANE", "INTR_TEST")
                await self._wr(test, all_bits)
            else:
                await self._wr(test + lane, lane_bits >> (8 * lane), 1)
            got = await self._rd(status)
            if (got & all_bits) != lane_bits:
                self._fail(
                    f"CHK-ESRC-INTR-TEST-LANE FAIL: lane {lane} INTR_STATUS=0x{got:08x}"
                    f" want 0x{lane_bits:08x}"
                )
                continue
            self.log.info("CHK-ESRC-INTR-TEST-LANE PASS: lane %d INTR_STATUS=0x%08x", lane, got)
            await self._wr(status, lane_bits)
            clr = await self._rd(status)
            if clr & all_bits:
                self._fail(f"CHK-ESRC-INTR-STATUS-CLEAR FAIL: lane {lane} INTR_STATUS=0x{clr:08x}")
            else:
                self.log.info(
                    "CHK-ESRC-INTR-STATUS-CLEAR PASS: lane %d INTR_STATUS 0x%08x -> 0x%08x",
                    lane,
                    got,
                    clr,
                )
        await self._w1c_lanes(status, test, all_bits)
        await self._wr(ctrl, word_reset(ctrl))
        await self._wr(fifo_ctrl, word_reset(fifo_ctrl))

    async def _w1c_lanes(self, status: int, test: int, all_bits: int) -> None:
        """INTR_STATUS cleared lane by lane."""
        await self._wr(test, all_bits)
        got = await self._rd(status)
        if got & all_bits != all_bits:
            raise AssertionError(
                f"CTRL-MISSING ESRC-W1C-SET: INTR_STATUS=0x{got:08x} after INTR_TEST"
                f" 0x{all_bits:08x}"
            )
        self.log.info("CTRL-ESRC-W1C-SET seen: INTR_STATUS=0x%08x", got)
        cleared = 0
        for lane in range(4):
            lane_bits = all_bits & (0xFF << (8 * lane))
            if not lane_bits:
                continue
            cleared |= lane_bits
            if lane == 0 and NEG_W1C_LANE in cocotb.plusargs:
                self._neg_full_word(NEG_W1C_LANE, "CHK-ESRC-W1C-LANE", "INTR_STATUS")
                await self._wr(status, all_bits)
            else:
                await self._wr(status + lane, lane_bits >> (8 * lane), 1)
            got = await self._rd(status)
            want = all_bits & ~cleared
            if got & all_bits != want:
                self._fail(
                    f"CHK-ESRC-W1C-LANE FAIL: INTR_STATUS lane {lane} clear read 0x{got:08x}"
                    f" want 0x{want:08x}"
                )
            else:
                self.log.info(
                    "CHK-ESRC-W1C-LANE PASS: INTR_STATUS lane %d clear read 0x%08x", lane, got
                )

    def _neg_full_word(self, plusarg: str, chk: str, reg: str) -> None:
        self.log.info(
            "INFO-NEG-CONTROL seed=%d plusarg=%s chk=%s: the lane-0 %s store is a full-word"
            " write of every bit",
            self.cfg.seed,
            plusarg,
            chk,
            reg,
        )

    def _sm_masks(self) -> tuple[int, int, int]:
        """(CTRL with MODULE_ENABLE 0, MAIN_SM_STATUS.ALERT, ALERT | ERR)."""
        ctrl_off = word_reset(esrc_addr("CTRL")) & ~field_mask("CTRL", "MODULE_ENABLE")
        alert = field_mask("MAIN_SM_STATUS", "ALERT")
        return ctrl_off, alert, alert | field_mask("MAIN_SM_STATUS", "ERR")

    async def _latch_alert(self, tag: str) -> tuple[int, int]:
        """Latch MAIN_SM_STATUS.ALERT with the failing-window trip on constant noise,
        then clear CTRL.MODULE_ENABLE; return (MAIN_SM_STATUS, polls). A missing
        ALERT raises ``CTRL-MISSING <tag>``."""
        ctrl, sm = esrc_addr("CTRL"), esrc_addr("MAIN_SM_STATUS")
        ctrl_off, alert, _keep = self._sm_masks()
        cocotb.top.esrc_noise_ext_i.value = 0
        await self._wr(ctrl, ctrl_off)
        for reg, value in ALERT_TRIP:
            await self._wr(esrc_addr(reg), value)
        await self._wr(ctrl, word_reset(ctrl))
        st = await self._rd(sm)
        polls = 0
        while not st & alert:
            polls += 1
            if polls > FIFO_POLL_LIMIT:
                raise AssertionError(
                    f"CTRL-MISSING {tag}: MAIN_SM_STATUS=0x{st:08x} after"
                    f" {FIFO_POLL_LIMIT * FIFO_POLL_CYCLES} clk_i cycles of constant noise"
                )
            await ClockCycles(cocotb.top.clk_i, FIFO_POLL_CYCLES)
            st = await self._rd(sm)
        await self._wr(ctrl, ctrl_off)
        before = await self._rd(sm)
        if not before & alert:
            raise AssertionError(
                f"CTRL-MISSING {tag}: MAIN_SM_STATUS=0x{before:08x} after"
                " CTRL.MODULE_ENABLE=0, expected ALERT set"
            )
        return before, polls

    async def _release_alert(self) -> int:
        """Write one to ALERT and ERR with a lane-1 byte store and return the
        MAIN_SM_STATUS read after it; clear INTR_STATUS and return every trip
        register to its reset value."""
        sm = esrc_addr("MAIN_SM_STATUS")
        _ctrl_off, _alert, keep = self._sm_masks()
        await self._wr(sm + 1, keep >> 8, 1)
        cleared = await self._rd(sm)
        _w, intr = register_fields(esrc_addr("INTR_STATUS"))
        await self._wr(esrc_addr("INTR_STATUS"), sum(f.mask for f in intr))
        for reg, _value in ALERT_TRIP:
            await self._wr(esrc_addr(reg), word_reset(esrc_addr(reg)))
        return cleared

    async def _main_sm_keep(self) -> None:
        """With ALERT latched, a lane-0 store to MAIN_SM_STATUS keeps ALERT and ERR."""
        sm = esrc_addr("MAIN_SM_STATUS")
        _ctrl_off, alert, keep = self._sm_masks()
        before, polls = await self._latch_alert("ESRC-SM-ALERT-SET")
        self.log.info(
            "CTRL-ESRC-SM-ALERT-SET seen: MAIN_SM_STATUS=0x%08x after %d poll(s) and"
            " CTRL.MODULE_ENABLE=0",
            before,
            polls,
        )
        await self._wr(sm, MAIN_SM_LANE0_DATA, 1)
        after = await self._rd(sm)
        cleared = await self._release_alert()
        if cleared & alert:
            raise AssertionError(
                f"CTRL-MISSING ESRC-SM-ALERT-W1C: MAIN_SM_STATUS 0x{before:08x} -> 0x{cleared:08x}"
                f" after store 0x{keep >> 8:02x}@lane1, expected ALERT 0"
            )
        self.log.info(
            "CTRL-ESRC-SM-ALERT-W1C seen: MAIN_SM_STATUS 0x%08x -> 0x%08x after store 0x%02x@lane1",
            before,
            cleared,
            keep >> 8,
        )
        if (before ^ after) & keep:
            self._fail(
                f"CHK-ESRC-W1C-LANE FAIL: MAIN_SM_STATUS 0x{before:08x} -> 0x{after:08x}"
                f" after store 0x{MAIN_SM_LANE0_DATA:02x}@lane0, ALERT/ERR not kept"
            )
        else:
            self.log.info(
                "CHK-ESRC-W1C-LANE PASS: MAIN_SM_STATUS ALERT/ERR 0x%08x -> 0x%08x after"
                " store 0x%02x@lane0",
                before & keep,
                after & keep,
                MAIN_SM_LANE0_DATA,
            )

    async def _raw_store(self, reg: str, lane: int | None) -> int:
        """One aligned AxSIZE 2 beat at ``reg`` (``raw_beat``); grades the s_axi pins and
        the response, and returns BRESP."""
        addr = esrc_addr(reg)
        wdata, wstrb = raw_beat(addr, lane)
        res = await self.raw.write(addr, wdata, wstrb)
        reg_lanes = 0xFFFF_FFFF << (8 * (addr % BEAT_BYTES))
        w = res.w[0] if len(res.w) == 1 else None
        if (
            res.aw != [(addr, 2)]
            or w is None
            or w[0] != wstrb
            or w[1] is None
            or w[1] & reg_lanes != wdata
            or w[2] != 1
        ):
            raise AssertionError(
                f"CTRL-MISSING ESRC-UNSTROBED-PINS: {reg} s_axi AW {res.aw}, W {res.w}; expected"
                f" AW (0x{addr:08x}, 2) and one W beat WSTRB=0x{wstrb:02x}"
                f" WDATA=0x{wdata:016x} on the register lanes, WLAST=1"
            )
        self.log.info(
            "CTRL-ESRC-UNSTROBED-PINS seen: %s AWADDR=0x%08x AWSIZE=2 WSTRB=0x%02x"
            " WDATA=0x%016x WLAST=1 resp=%d (%s)",
            reg,
            addr,
            wstrb,
            w[1],
            res.resp,
            RESP_NAME.get(res.resp, str(res.resp)),
        )
        if res.resp not in (RESP_OKAY, RESP_SLVERR):
            line = (
                f"CHK-ESRC-UNSTROBED-LANE FAIL: {reg} raw store resp={res.resp}, expected OKAY"
                " or SLVERR"
            )
            self._fail(line)
            raise AssertionError(line)
        return res.resp

    async def _unstrobed_cell(
        self, reg: str, read_reg: str, held: int, full: int, mask: int
    ) -> None:
        """``read_reg`` reads ``held`` on ``mask``; after a raw store to ``reg`` it reads
        ``held``, or ``full`` after an OKAY store whose strobes the block ignored."""
        rd_addr = esrc_addr(read_reg)
        pre = await self._rd(rd_addr)
        if (pre ^ held) & mask:
            raise AssertionError(
                f"CTRL-MISSING ESRC-UNSTROBED-PRE: {read_reg}=0x{pre:08x} before the {reg}"
                f" store, expected 0x{held:08x} on 0x{mask:08x}"
            )
        self.log.info(
            "CTRL-ESRC-UNSTROBED-PRE seen: %s=0x%08x before the %s store", read_reg, pre, reg
        )
        lane = strobe_lane(reg)
        if self.neg_unstrobed and reg == UNSTROBED_RW[0]:
            self.neg_unstrobed = False
            lane = 0
            self.log.info(
                "INFO-NEG-CONTROL seed=%d plusarg=%s chk=CHK-ESRC-UNSTROBED-LANE: the %s store"
                " has WSTRB on register lane 0 with data 0x00 there",
                self.cfg.seed,
                NEG_UNSTROBED,
                reg,
            )
        resp = await self._raw_store(reg, lane)
        got = await self._rd(rd_addr)
        tells = full != held
        allowed = [("held", held)]
        if resp == RESP_OKAY and tells:
            allowed.append(("full word", full))
        match = next((name for name, v in allowed if not (got ^ v) & mask), None)
        text = ",".join(f"0x{v:08x}" for _n, v in allowed)
        if match is None:
            self._fail(
                f"CHK-ESRC-UNSTROBED-LANE FAIL: {reg} fill on the strobe-0 lanes (resp={resp})"
                f" leaves {read_reg}=0x{got:08x}, allowed {text} on 0x{mask:08x}: with the"
                " strobes used, ignored (full word written) or an SLVERR the register ends"
                " at one of these"
            )
            return
        outcome = "held (SLVERR)" if resp == RESP_SLVERR else match
        self.unstrobed_cells += 1
        self.log.info(
            "CHK-ESRC-UNSTROBED-LANE cell PASS: %s resp=%d %s=0x%08x allowed=%s mask=0x%08x"
            " outcome=%s",
            reg,
            resp,
            read_reg,
            got,
            text,
            mask,
            outcome,
        )

    async def _w1c_all(self, reg: str, bits: int) -> None:
        """Write one to ``bits`` of ``reg``; they read 0 after it (write one to clear)."""
        addr = esrc_addr(reg)
        await self._wr(addr, bits)
        got = await self._rd(addr)
        if got & bits:
            self._fail(
                f"CHK-ESRC-UNSTROBED-LANE FAIL: {reg}=0x{got:08x} after a write of one to"
                f" 0x{bits:08x}"
            )
        else:
            self.log.info(
                "CHK-ESRC-UNSTROBED-LANE cell PASS: %s=0x%08x after a write of one to 0x%08x",
                reg,
                got,
                bits,
            )

    async def _unstrobed_lane(self) -> None:
        """Full-width beats with ones on the strobe-0 lanes; the module docstring states
        the contract."""
        self.raw = SepExtRawWrite(
            self.test.env.axi_agent,
            cocotb.top,
            cocotb.top.clk_i,
            "s_axi",
            timeout_ns=int(UNSTROBED_TIMEOUT_CYCLES * self.test.cfg.sys_clk_period_ns),
        )
        ctrl_off, alert, keep = self._sm_masks()
        fifo_ctrl = esrc_addr("FIFO_CTRL")
        _w, fields = register_fields(esrc_addr("INTR_TEST"))
        intr = sum(f.mask for f in fields)
        # CTRL.MODULE_ENABLE and FIFO_CTRL.ENABLE at 0: no entropy-path event sets an
        # INTR_STATUS bit while the interrupt cells run.
        await self._wr(esrc_addr("CTRL"), ctrl_off)
        await self._wr(fifo_ctrl, word_reset(fifo_ctrl) & ~field_mask("FIFO_CTRL", "ENABLE"))
        await self._wr(esrc_addr("INTR_STATUS"), intr)

        await self._wr(esrc_addr("INTR_TEST"), intr)
        await self._unstrobed_cell("INTR_STATUS", "INTR_STATUS", intr, 0, intr)
        await self._w1c_all("INTR_STATUS", intr)
        await self._unstrobed_cell("INTR_TEST", "INTR_STATUS", 0, intr, intr)
        await self._w1c_all("INTR_STATUS", intr)

        for reg in UNSTROBED_RW:
            addr = esrc_addr(reg)
            held = graded_mask(addr)
            await self._wr(addr, held)
            await self._unstrobed_cell(reg, reg, held, held, held)
            await self._wr(addr, ctrl_off if reg == "CTRL" else word_reset(addr))
        self.log.info(
            "INFO-ESRC-UNSTROBED-FLUSH: NOISE_OBS_CTRL.FLUSH (write-only, single pulse) got"
            " data 1 on a strobe-0 lane; the discard it would start is not graded: the leg"
            " does not fill the raw-noise FIFO"
        )
        await self._wr(esrc_addr("INTR_STATUS"), intr)
        await self._wr(esrc_addr("MAIN_SM_STATUS"), keep)

        before, polls = await self._latch_alert("ESRC-UNSTROBED-PRE")
        self.log.info(
            "INFO-ESRC-UNSTROBED-ALERT: MAIN_SM_STATUS=0x%08x after %d poll(s) of the"
            " failing-window trip and CTRL.MODULE_ENABLE=0",
            before,
            polls,
        )
        await self._unstrobed_cell(
            "MAIN_SM_STATUS", "MAIN_SM_STATUS", before, before & ~alert, 0xFFFF_FFFF
        )
        cleared = await self._release_alert()
        if cleared & keep:
            self._fail(
                f"CHK-ESRC-UNSTROBED-LANE FAIL: MAIN_SM_STATUS=0x{cleared:08x} after a write"
                f" of one to 0x{keep:08x}"
            )
        else:
            self.log.info(
                "CHK-ESRC-UNSTROBED-LANE cell PASS: MAIN_SM_STATUS=0x%08x after a write of one"
                " to 0x%08x",
                cleared,
                keep,
            )
        self.log.info(
            "INFO-ESRC-UNSTROBED-ERR: MAIN_SM_STATUS.ERR=%d before the store, data 1 on a"
            " strobe-0 lane; a write-one-to-clear bit at 0 reads 0 in every outcome, and no"
            " frontdoor path in this leaf latches ERR",
            int(bool(before & field_mask("MAIN_SM_STATUS", "ERR"))),
        )
        await self._wr(fifo_ctrl, word_reset(fifo_ctrl))
        self._unstrobed_summary()

    def _unstrobed_summary(self) -> None:
        cells = 2 + len(UNSTROBED_RW) + 1
        if self.unstrobed_cells != cells:
            self._fail(
                f"CHK-ESRC-UNSTROBED-LANE FAIL: {self.unstrobed_cells} of {cells} raw-store"
                " cells ended at an allowed value"
            )
        else:
            self.log.info(
                "CHK-ESRC-UNSTROBED-LANE PASS: %d raw s_axi stores (INTR_STATUS, INTR_TEST,"
                " %s, MAIN_SM_STATUS) with ones on every strobe-0 register lane each ended at"
                " a value IHI 0022 B1.1 allows: read-write cells at the held value, INTR_STATUS"
                " and MAIN_SM_STATUS.ALERT held or cleared, INTR_STATUS after INTR_TEST clear"
                " or set on every pulsed bit; whether the block uses the strobes is not graded",
                self.unstrobed_cells,
                ", ".join(UNSTROBED_RW),
            )

    async def _fips_lock_unstrobed(self) -> None:
        """FIPS_LOCK raw store after the lock; logged, not graded."""
        addr = esrc_addr("FIPS_LOCK")
        resp = await self._raw_store("FIPS_LOCK", strobe_lane("FIPS_LOCK"))
        got = await self._rd(addr)
        self.log.info(
            "INFO-ESRC-UNSTROBED-FIPS-LOCK: FIPS_LOCK=0x%08x after a raw store with data 1 on"
            " the strobe-0 LOCK lane (resp=%d); LOCK was set before it, and a set woset bit"
            " reads 1 in every outcome",
            got,
            resp,
        )

    def _ro_reach(self, reg: str, seq) -> None:
        """CTRL-ESRC-RO-WRITE-REACH: the write to ``reg`` was answered, and not with DECERR."""
        resp = seq.resp_code
        name = RESP_NAME.get(resp, str(resp))
        if resp < 0 or resp == RESP_DECERR:
            raise AssertionError(
                f"CTRL-MISSING ESRC-RO-WRITE-REACH: {reg} write resp={resp} ({name}),"
                " expected a response other than DECERR"
            )
        self.log.info("CTRL-ESRC-RO-WRITE-REACH seen: %s write resp=%d (%s)", reg, resp, name)

    async def _ro_access(self, addr: int):
        """The full-word write to a read-only FIFO register."""
        return await self._wr(addr, 0xFFFF_FFFF, allow_unverified_write_resp=True)

    async def _ro_write(self) -> None:
        """A write to FIFO_RDATA does not pop; a read after it does."""
        st_addr = esrc_addr("FIFO_STATUS")
        level_m, rptr_m = field_mask("FIFO_STATUS", "LEVEL"), field_mask("FIFO_STATUS", "RPTR")
        before = await self._rd(st_addr)
        polls = 0
        while not before & level_m:
            polls += 1
            if polls > FIFO_POLL_LIMIT:
                raise AssertionError(
                    f"CTRL-MISSING ESRC-FIFO-FILL: FIFO_STATUS=0x{before:08x} after"
                    f" {FIFO_POLL_LIMIT * FIFO_POLL_CYCLES} clk_i cycles of driven noise"
                )
            await ClockCycles(cocotb.top.clk_i, FIFO_POLL_CYCLES)
            before = await self._rd(st_addr)
        self.log.info(
            "CTRL-ESRC-FIFO-FILL seen: FIFO_STATUS=0x%08x after %d poll(s)", before, polls
        )
        wr = await self._ro_access(esrc_addr("FIFO_RDATA"))
        after = await self._rd(st_addr)
        await self._rd(esrc_addr("FIFO_RDATA"))
        popped = await self._rd(st_addr)
        self.log.info(
            "INFO-ESRC-RO-WRITE: FIFO_RDATA resp=%d FIFO_STATUS before=0x%08x after=0x%08x"
            " after_read=0x%08x",
            wr.resp_code,
            before,
            after,
            popped,
        )
        lsb = (rptr_m & -rptr_m).bit_length() - 1
        step = ((popped & rptr_m) - (after & rptr_m)) >> lsb & (rptr_m >> lsb)
        if step != 1:
            raise AssertionError(
                f"CTRL-MISSING ESRC-FIFO-POP: FIFO_STATUS 0x{after:08x} -> 0x{popped:08x}"
                " after a FIFO_RDATA read"
            )
        self.log.info("CTRL-ESRC-FIFO-POP seen: RPTR moved by 1 on a FIFO_RDATA read")
        self._ro_reach("FIFO_RDATA", wr)
        if (before ^ after) & rptr_m:
            self._fail(
                f"CHK-ESRC-RO-NO-POP FAIL: FIFO_STATUS 0x{before:08x} -> 0x{after:08x}"
                " after a FIFO_RDATA write"
            )
        else:
            self.log.info(
                "CHK-ESRC-RO-NO-POP PASS: RPTR unchanged by a FIFO_RDATA write (0x%08x -> 0x%08x)",
                before,
                after,
            )
        await self._biw_ro_write()

    async def _biw_ro_write(self) -> None:
        """A write to BIW_OBS_RDATA does not pop; a read after it does."""
        ctl, obs = esrc_addr("BIW_OBS_CTRL"), esrc_addr("BIW_OBS_STATUS")
        level_m = field_mask("BIW_OBS_STATUS", "LEVEL")
        rptr_m = field_mask("BIW_OBS_STATUS", "RPTR")
        await self._wr(ctl, word_reset(ctl) | field_mask("BIW_OBS_CTRL", "RAW_ENABLE"))
        ob0 = await self._rd(obs)
        polls = 0
        while not ob0 & level_m:
            polls += 1
            if polls > FIFO_POLL_LIMIT:
                raise AssertionError(
                    f"CTRL-MISSING ESRC-BIW-FILL: BIW_OBS_STATUS=0x{ob0:08x} after"
                    f" {FIFO_POLL_LIMIT * FIFO_POLL_CYCLES} clk_i cycles of driven noise"
                )
            await ClockCycles(cocotb.top.clk_i, FIFO_POLL_CYCLES)
            ob0 = await self._rd(obs)
        self.log.info("CTRL-ESRC-BIW-FILL seen: BIW_OBS_STATUS=0x%08x after %d poll(s)", ob0, polls)
        bw = await self._ro_access(esrc_addr("BIW_OBS_RDATA"))
        ob1 = await self._rd(obs)
        await self._rd(esrc_addr("BIW_OBS_RDATA"))
        ob2 = await self._rd(obs)
        await self._wr(ctl, word_reset(ctl))
        self.log.info(
            "INFO-ESRC-RO-WRITE: BIW_OBS_RDATA resp=%d BIW_OBS_STATUS 0x%08x -> 0x%08x"
            " after_read=0x%08x",
            bw.resp_code,
            ob0,
            ob1,
            ob2,
        )
        lsb = (rptr_m & -rptr_m).bit_length() - 1
        step = ((ob2 & rptr_m) - (ob1 & rptr_m)) >> lsb & (rptr_m >> lsb)
        if step != 1:
            raise AssertionError(
                f"CTRL-MISSING ESRC-BIW-POP: BIW_OBS_STATUS 0x{ob1:08x} -> 0x{ob2:08x}"
                " after a BIW_OBS_RDATA read"
            )
        self.log.info("CTRL-ESRC-BIW-POP seen: RPTR moved by 1 on a BIW_OBS_RDATA read")
        self._ro_reach("BIW_OBS_RDATA", bw)
        if (ob0 ^ ob1) & rptr_m:
            self._fail(
                f"CHK-ESRC-RO-NO-POP FAIL: BIW_OBS_STATUS 0x{ob0:08x} -> 0x{ob1:08x}"
                " after a BIW_OBS_RDATA write"
            )
        else:
            self.log.info(
                "CHK-ESRC-RO-NO-POP PASS: RPTR unchanged by a BIW_OBS_RDATA write"
                " (0x%08x -> 0x%08x)",
                ob0,
                ob1,
            )

    async def _debug_select_walk(self) -> None:
        addr = esrc_addr("DEBUG_CTRL")
        sel_m, div_m = (
            field_mask("DEBUG_CTRL", "SELECT_SIGNAL"),
            field_mask("DEBUG_CTRL", "SELECT_FREQ_DIV"),
        )
        sel_lsb = (sel_m & -sel_m).bit_length() - 1
        div_lsb = (div_m & -div_m).bit_length() - 1
        mask = graded_mask(addr)
        count = (sel_m >> sel_lsb) + 1
        div_count = (div_m >> div_lsb) + 1
        ok = 0
        for sel in range(count - 1, -1, -1):
            want = (sel << sel_lsb) | ((sel % div_count) << div_lsb)
            await self._wr(addr, want)
            got = await self._rd(addr)
            if (got ^ want) & mask:
                self._fail(
                    f"CHK-ESRC-DEBUG-SELECT-WALK FAIL: DEBUG_CTRL wrote 0x{want:08x} read 0x{got:08x}"
                )
            else:
                ok += 1
        await self._wr(addr, word_reset(addr))
        if ok == count:
            self.log.info(
                "CHK-ESRC-DEBUG-SELECT-WALK PASS: %d SELECT_SIGNAL values, SELECT_FREQ_DIV 0..%d,"
                " read back as written; each value follows a different value",
                ok,
                div_count - 1,
            )

    async def _value_walk(self) -> None:
        for reg, name, bits in _WALK_BITS:
            addr = esrc_addr(reg)
            reset = word_reset(addr)
            lsb = (field_mask(reg, name) & -field_mask(reg, name)).bit_length() - 1
            mask = graded_mask(addr)
            for want in (w for b in bits for w in (reset | 1 << (lsb + b), reset)):
                await self._wr(addr, want)
                got = await self._rd(addr)
                if (got ^ want) & mask:
                    self._fail(
                        f"CHK-ESRC-VALUE-WALK FAIL: {reg} wrote 0x{want:08x} read 0x{got:08x}"
                    )
                else:
                    self.log.info(
                        "CHK-ESRC-VALUE-WALK PASS: %s.%s wrote 0x%08x read 0x%08x",
                        reg,
                        name,
                        want,
                        got,
                    )

    async def _rw_pair(self, drv, skew: int, value: int) -> tuple[bool, int, int, int]:
        """One read-write pair; returns (overlap on the s_axi pins, read resp, read data,
        write resp)."""
        rd_addr, wr_addr = esrc_addr("ALERT_THRESHOLD"), esrc_addr("DEBUG_CTRL")

        def rd():
            return drv.init_read(rd_addr, 4, arid=RW_RD_ID, **lsu_kw(rd_addr, AXPROT_LSU))

        def wr():
            kw = lsu_kw(wr_addr, AXPROT_LSU, write=True)
            return drv.init_write(wr_addr, value, awid=RW_WR_ID, **kw)

        first, second = (wr, rd) if skew >= 0 else (rd, wr)
        pins = _RwPairPins()
        ev_a = first()
        if abs(skew):
            await ClockCycles(cocotb.top.clk_i, abs(skew))
        ev_b = second()
        ev_w, ev_r = (ev_a, ev_b) if skew >= 0 else (ev_b, ev_a)
        for _ in range(RW_DRAIN):
            if ev_w.is_set() and ev_r.is_set() and pins.complete():
                break
            await RisingEdge(cocotb.top.clk_i)
        pins.stop()
        self.rw_clocks.append(f"{skew}:{pins.text()}")
        if not (ev_w.is_set() and ev_r.is_set()):
            raise AssertionError(
                f"ESRC read-write pair skew {skew}: not complete after {RW_DRAIN} clocks"
            )
        rdata = int.from_bytes(bytes(ev_r.data.data), "little") & 0xFFFF_FFFF
        return pins.overlap(), int(ev_r.data.resp), rdata, int(ev_w.data.resp)

    async def _rw_pairs(self) -> None:
        drv = self.test.env.axi_agent.driver.axi.driver
        wr_addr, rd_addr = esrc_addr("DEBUG_CTRL"), esrc_addr("ALERT_THRESHOLD")
        wr_mask, rd_mask = graded_mask(wr_addr), graded_mask(rd_addr)
        rd_want = word_reset(rd_addr)
        ok = 0
        for skew, value in self.cfg.rw_pairs:
            overlap, r_resp, rdata, w_resp = await self._rw_pair(drv, skew, value)
            self.rw_overlaps += overlap
            got = await self._rd(wr_addr)
            want = value
            if r_resp or w_resp or (got ^ want) & wr_mask or (rdata ^ rd_want) & rd_mask:
                self._fail(
                    f"CHK-ESRC-RW-PAIR FAIL: skew {skew} wrote DEBUG_CTRL 0x{want:08x}"
                    f" (bresp {w_resp}) read back 0x{got:08x}; ALERT_THRESHOLD read"
                    f" 0x{rdata:08x} (rresp {r_resp}) want 0x{rd_want:08x}"
                )
            else:
                ok += 1
        await self._wr(wr_addr, word_reset(wr_addr))
        if ok == len(self.cfg.rw_pairs):
            self.log.info(
                "CHK-ESRC-RW-PAIR PASS: %d read-write pairs, skews -%d..%d; every write read"
                " back as written and every ALERT_THRESHOLD read returned 0x%08x OKAY",
                ok,
                RW_SKEW_MAX,
                RW_SKEW_MAX,
                rd_want,
            )


def _selftest() -> None:
    """Every byte store to a lane with graded bits differs there from its prime, and
    every read-write pair value differs from the DEBUG_CTRL value before it."""
    dbg_addr = esrc_addr("DEBUG_CTRL")
    dbg = graded_mask(dbg_addr)
    for seed in range(8):
        cfg = SepEsrcStrobeCfg(seed)
        for s in cfg.stores:
            lane_graded = graded_mask(esrc_addr(s.reg)) & (0xFF << (8 * s.lane))
            assert not lane_graded or ((s.data << (8 * s.lane)) ^ s.prime) & lane_graded, (
                f"{s.reg} lane {s.lane}: store 0x{s.data:02x} equals prime 0x{s.prime:08x}"
                f" on graded bits 0x{lane_graded:08x}"
            )
        prior = word_reset(dbg_addr)
        for skew, value in cfg.rw_pairs:
            assert (value ^ prior) & dbg, (
                f"seed {seed} skew {skew}: DEBUG_CTRL 0x{value:08x} equals the prior"
                f" 0x{prior:08x} on graded bits 0x{dbg:08x}"
            )
            prior = value


_selftest()
