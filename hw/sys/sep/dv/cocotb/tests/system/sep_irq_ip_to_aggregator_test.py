# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Each covered IP interrupt sets only its own aggregator bit, and bridge faults set [40]/[42].

OCAH provenance: ``sep_irq_ip_to_aggregator_test`` and
``sep_irq_ip_to_aggregator_test_seq`` check each IP interrupt's aggregator-bit
mapping.

no_cpu: with the CPU held off, the host injects each covered IP interrupt via its real
INTR_TEST register and proves it propagates to the mapped bit of the
sep_internal_interrupts aggregate vector that feeds the VeeR PIC -- exercising the IP
`intr_o` -> aggregator wiring (sep.sv, `sep_internal_interrupts` aggregation block),
not merely that the IP raised its own status bit. HMAC error is Event-type (W1C). DMA done /
chunk / error are Status-type (INTR_TEST=0 deasserts). HMAC/KMAC fifo_empty
Status bits are idle-true and are not walked.

The aggregate vector has no frontdoor CSR mirror and the PIC is on the CPU bus
(unreachable with the CPU held off), so the test observes it through the tb_top
`sep_internal_interrupts_probe_o` observation-only XMR mirror. The IP-local INTR_STATE
RW1C contract is checked frontdoor over AXI.

Per source (CSRNG bits 23..26, EDN bits 27..28, HMAC error bit 19, DMA done /
chunk / error bits 8..10), the 3-phase check:
  CHK-BASE  clear INTR_TEST + W1C INTR_STATE -> aggregate bit reads 0
            (non-vacuity: a stuck-high aggregate bit fails here).
  CHK-SET   INTR_ENABLE + INTR_TEST -> aggregate bit reads 1 and INTR_STATE bit 1
            (proves INTR_TEST -> intr_o -> sep_internal_interrupts[idx]); a
            stuck-low / mis-wired aggregate bit fails here.
  CHK-ISO   while this source is asserted, the other mapped bits stay 0
            (one-hot aggregation -- catches an OR-network smear).
  CHK-CLR   Event: INTR_TEST=0 alone leaves the aggregate bit at 1 for
            _STICKY_HOLD clocks AND INTR_STATE bit 1 (the state is sticky); then
            W1C INTR_STATE -> aggregate bit returns 0 AND INTR_STATE bit 0.
            Status: INTR_TEST=0 -> the same two zeros (INTR_STATE is read-only).
            The slowest Status release must land inside _STICKY_HOLD, so the
            hold is long enough for a level-following state to drop in it.

Then one through-adapter SLVERR on the Secure DMA register hole and one on
each HMAC / KMAC / OTBN CSR gap:
  CHK-BUSERR-BASE   both STATUS words and aggregator [40]/[42] read 0
  CHK-BUSERR-DMA    DMA hole read is SLVERR; exclusive reg_path_err; [40]=1
  CHK-BUSERR-PERIPH each hole read is SLVERR; exclusive hmac / kmac / otbn; [42]=1
  CHK-BUSERR-CLR    each matching CLEAR write returns STATUS and the aggregator bit to 0
  CHK-BUSERR-DMA-WR a write to the DMA hole is BRESP SLVERR; exclusive
                    reg_path_err; [40]=1, then cleared (CHK-BUSERR-DMA-WR-CLR)

Then the Past Extent note spans (hw/sys/sep/regs/gen/adoc/memory_map.adoc,
rows DMA :42, watchdog :43, AES :49, EDN :52, CSRNG :53, SPI host :75; notes
:88-92 and :95). Up to the offset a note states, the unit answers SLVERR with
read data 0xFFFFFFFF and latches the flag the note names: PIC source 41
(DMA_BUS_ERR_STATUS.reg_path_err, vector bit 40) for the DMA, the
PERIPH_BUS_ERR_STATUS bit of the block (vector bit 42) for the watchdog, AES,
EDN, CSRNG and SPI host. Past that offset the row's Past Extent
cell applies as stated, SLVERR 0xBADCAB1E, and no note latches anything. The
spans, the codes and the flags come from the generated map
(env/sep_decode_resp.expected_unbacked). Per row, the first and the last word
of the note span and the first and the last word of the page past it, each
read and written once:
  CHK-BUSERR-NOTE     a note-span access answers the map's code (and read data
                      for a read); both STATUS words hold exactly the named
                      flag; its vector bit is 1 and the other two of bits 40 to
                      42 are 0; on the bench tap sep_ras_probe_o the
                      dma_reg_bus_err and periph_bus_err bits hold exactly the
                      named latch (hw/sys/sep/doc/port_table.adoc:130, row
                      sep_ras_o: periph_bus_err indexed by periph_bus_err_e).
                      A span whose note names no flag is graded as CHK-BUSERR-PAST.
  CHK-BUSERR-NOTE-CLR the CLEAR write of that flag returns both STATUS words,
                      vector bits 40 to 42 and those tap bits to 0
  CHK-BUSERR-PAST     an access past the note span answers the map's code and
                      read data, and both STATUS words, vector bits 40 to 42
                      and those tap bits stay 0
A DUT that does not latch CSRNG, EDN or SPI, latches the wrong bit, latches past the
note's offset, or answers the span with the wrong data fails here. The leg runs
twice: with the graded FCOV window closed, then open, so a sep_ras_cg bin of
this owner samples only an access that already passed once.

This leaf does not start a DMA transfer, so it does not prove host_path_err /
bit 41.
Lockstep punch-through has no frontdoor.

INTR_TEST sets INTR_STATE regardless of IP functional state, so no entropy bring-
up is needed: +skip_fuse_sense, no_cpu.

Crypto interrupt-line leg (RANDCFG, after the body above). Ten sources: HMAC done and
error, KMAC done and error, the four CSRNG sources and the two EDN sources; vector bit
N-1 carries PIC source N (hw/sys/sep/doc/interrupts.adoc:23, :125-169). Each line is
INTR_STATE AND INTR_ENABLE, INTR_TEST sets a state bit, and the state bits clear on a
write of one (the INTR_* rows of
vendor/lowRISC/opentitan/overlay/regs/<ip>/regs/gen/adoc/<ip>.adoc). Every trial starts
with a block reset (SW_RESET_N bit 3 for HMAC, 4 for KMAC, 5 for CSRNG and EDN) and reads
INTR_STATE and INTR_ENABLE as 0. The seed draws the block order, the source order, the
order of the cells after the cell (1, 1), the masks and the flip order.
  CHK-INTR-BITWALK  each (state, enable) cell: the line equals state AND enable, no other
                    line of the block moves, INTR_STATE and INTR_ENABLE read the cell, a
                    low line is one that rose in the cell (1, 1) of the same run, and a
                    write-one clear drops state and line
  CHK-INTR-FLIP     with the state set, the line follows each enable toggle both ways
  CHK-INTR-LINE     INTR_ENABLE reads back E, after INTR_TEST of mask T INTR_STATE
                    reads T, and each line equals state AND enable over a hold of 4
                    times t_rise
  CHK-INTR-CLEAR    a write-one clear of mask C leaves T AND NOT C and the lines follow
The leg grades only the cells the body above and the simultaneous fan-in test do not
walk; the other cells run as controls (CTRL-INTR-OPEN). t_rise is the clocks from the
INTR_TEST write response of the cell (1, 1) to the line high, logged per source.

Entropy-source interrupt-line leg (after each crypto run). The ESRC has one PIC source,
16, on vector bit 15 (hw/sys/sep/doc/interrupts.adoc:23, :109-111). INTR_ENABLE enables
each of the eight INTR_STATUS sources (hw/ip/entropy_source/regs/gen/adoc/entropy_source.adoc:18,
:157-172), the status bits are level interrupts cleared by a write of one
(hw/ip/entropy_source/regs/entropy_source.rdl:108-163) and INTR_TEST pulses a source
(entropy_source.adoc:181-196). So the line is the OR of INTR_STATUS AND INTR_ENABLE.
A level status bit sets again while its hardware cause holds, so before the
first case the leg stops the hardware causes (CTRL.MODULE_ENABLE 0,
HEALTH_TEST_CTRL.ENABLE 0, HEALTH_TEST_STATUS cleared) and requires INTR_STATUS
to stay 0 (CTRL-ESRC-QUIET, a set-up error otherwise); it restores both control
registers after the leg. Every case starts from INTR_ENABLE 0 and a write-one
clear of every status bit (CTRL-ESRC-CLEAN). Every run walks all eight bits; the seed draws the bit order, the
disabled-only masks, the probe bit and the pair.
  CHK-ESRC-LINE         one bit enabled and pulsed: the line rises and holds, and
                        INTR_STATUS and INTR_ENABLE read that bit only
  CHK-ESRC-CLEAR        the write-one clear of the last set bit: the line falls and holds
                        low, and INTR_STATUS reads 0
  CHK-ESRC-DISABLED     status T with enable E, T AND E = 0, both non-zero: the line stays
                        low; then enabling one bit of T raises it (the bit is live)
  CHK-ESRC-PAIR         two bits enabled and pulsed: the line is high, INTR_STATUS reads both
  CHK-ESRC-ONE-CLEARED  the clear of one of the two: the line does not fall, and
                        INTR_STATUS reads the other bit only

Each crypto and ESRC run executes twice with the same plan: first with the graded FCOV
window closed, then with the window open around each graded case. A bin of this owner
samples only in the second run, so the same case has already passed its checks once. A
FAIL closes the window, and no window opens after a FAIL.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import BitWatchTimeout, SepBitWatch
from env.sep_chk_log import SepChkLog
from env.sep_decode_resp import expected_unbacked
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_ras_map import PERIPH_BUS_ERR_BLOCKS, check_tap_width, ras_bit
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import pic
from sep_base_test import sep_base_test
from sep_reg_meta import CSRNG, EDN, ENTROPY_SOURCE, HMAC, KMAC, SEP_CPU_CTRL, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_irq_aggregator_seq import (
    DMA_CLEAR_ADDR,
    DMA_CLR_BIT,
    DMA_REG_PATH_BIT,
    DMA_STATUS_ADDR,
    IRQ_DMA_HOST_PATH,
    IRQ_DMA_REG_PATH,
    IRQ_PERIPH_OR,
    IRQ_TABLE,
    PERIPH_CLEAR_ADDR,
    PERIPH_STATUS_ADDR,
    IrqSrc,
    NoteSpan,
    SepIrqIp,
    agg_from_pic,
    dma_reg_unmapped_addr,
    note_flag,
    note_spans,
    periph_holes,
)
from seq_lib.sep_irq_fanin_seq import FANIN_SOURCES
from seq_lib.sep_sw_reset_seq import SW_RESET_N_RESET_DEFAULT, SepSwReset


def _baseline_x_field() -> str:
    """The X state of the baseline read: "0" on a 4-state simulator, where a read with an X
    or Z bit raises in the AXI master; "n/a" on Verilator, which is 2-state and checks nothing.
    """
    return "n/a" if "verilator" in str(getattr(cocotb, "SIM_NAME", "") or "").lower() else "0"


# Note-span leg: the flags the generated map names, the bus-error bits of the
# sep_ras_probe_o tap, and the data written to each probed word.
NOTE_FLAGS = frozenset(("dma_reg", "aes", "csrng", "edn", "wdt", "spi"))
RAS_FLAG_BIT = {
    "dma_reg": ras_bit("dma_reg_bus_err"),
    **{n: ras_bit("periph_bus_err", k) for k, n in enumerate(PERIPH_BUS_ERR_BLOCKS)},
}
RAS_BUSERR_MASK = sum(1 << b for b in RAS_FLAG_BIT.values())
NOTE_WDATA = 0xA5A5_1234
AGG_BUSERR = (IRQ_DMA_REG_PATH, IRQ_DMA_HOST_PATH, IRQ_PERIPH_OR)
AGG_BUSERR_MASK = sum(1 << b for b in AGG_BUSERR)


# Clocks an Event source must keep its aggregate bit at 1 after INTR_TEST=0
# and before the W1C. Every Status source in this bench must drop inside it.
_STICKY_HOLD = 32


# Crypto interrupt-line leg. The ten driven sources of HMAC, KMAC, CSRNG and EDN; vector bit
# = PIC source - 1 (hw/sys/sep/doc/interrupts.adoc:23, rows :125-169). The fifo_empty bits of
# HMAC and KMAC are not driven: every mask holds 0 there.
_KMAC_ERR = IrqSrc(
    "kmac_err",
    "KMAC",
    KMAC.field_lsb("INTR_STATE", "kmac_err"),
    agg_from_pic(pic("KMAC error")),
)
_BY_NAME = {s.name: s for s in (*FANIN_SOURCES, *IRQ_TABLE, _KMAC_ERR)}
LEG_BLOCKS: dict[str, tuple[IrqSrc, ...]] = {
    "hmac": (_BY_NAME["hmac_done"], _BY_NAME["hmac_err"]),
    "kmac": (_BY_NAME["kmac_done"], _KMAC_ERR),
    "csrng": tuple(s for s in IRQ_TABLE if s.ip == "CSRNG"),
    "edn": tuple(s for s in IRQ_TABLE if s.ip == "EDN"),
}
# Block reset: the SW_RESET_N bit of the block (TRNG for CSRNG and EDN), the gated-reset
# probe of the domain and its active level.
LEG_RESET = {
    "hmac": ("hmac", "hmac_gated_rst_n_probe_o", 0),
    "kmac": ("kmac", "kmac_gated_rst_n_probe_o", 0),
    "csrng": ("trng", "trng_reset_active_probe_o", 1),
    "edn": ("trng", "trng_reset_active_probe_o", 1),
}
LEG_BASELINE = SW_RESET_N_RESET_DEFAULT
_IP_BLOCK = {"hmac": HMAC, "kmac": KMAC, "csrng": CSRNG, "edn": EDN}
# Cells graded here. The other cells are controls: the cell (1, 1) and the write-one clear
# with the enable set of every source but kmac_err, and the cell (0, 0) of the seven
# sources of IRQ_TABLE, belong to the open owners.
_NEW_SOURCES = ("hmac_done", "kmac_done", "kmac_err")

# Entropy-source interrupt line. INTR_STATUS, INTR_ENABLE and INTR_TEST have one field
# layout (hw/ip/entropy_source/regs/gen/adoc/entropy_source.adoc:133-148, :157-172, :181-196);
# source k is the k-th field by bit position.
TEST = "sep_irq_ip_to_aggregator_test"
_ESRC_F = ENTROPY_SOURCE.fields("INTR_STATUS")
ESRC_FIELDS = tuple(sorted(_ESRC_F, key=lambda f: _ESRC_F[f]["bp"]))
ESRC_ST_BITS = tuple(_ESRC_F[f]["bp"] for f in ESRC_FIELDS)
ESRC_EN_BITS = tuple(ENTROPY_SOURCE.fields("INTR_ENABLE")[f]["bp"] for f in ESRC_FIELDS)
ESRC_TS_BITS = tuple(ENTROPY_SOURCE.fields("INTR_TEST")[f]["bp"] for f in ESRC_FIELDS)
ESRC_ST_DEF = ENTROPY_SOURCE.mask("INTR_STATUS")
ESRC_EN_DEF = ENTROPY_SOURCE.mask("INTR_ENABLE")
ESRC_STATUS = sym("ENTROPY_SOURCE_INTR_STATUS_REG_ADDR")
ESRC_ENABLE = sym("ENTROPY_SOURCE_INTR_ENABLE_REG_ADDR")
ESRC_TEST = sym("ENTROPY_SOURCE_INTR_TEST_REG_ADDR")
ESRC_LINE = agg_from_pic(pic("Entropy source IRQ"))
# The hardware sources the ESRC leg stops before its first case: CTRL.MODULE_ENABLE
# ("clearing this field holds the main state machine idle"), HEALTH_TEST_CTRL.ENABLE
# ("disabling a test clears its state") and the latched HEALTH_TEST_STATUS (write
# one to clear) (hw/ip/entropy_source/regs/entropy_source.rdl:45, :314, :352-358).
# The INTR_STATUS bits are level interrupts (:113, "level intr"), so a bit
# whose hardware cause holds sets again after its write-one clear.
ESRC_CTRL = sym("ENTROPY_SOURCE_CTRL_REG_ADDR")
ESRC_HT_CTRL = sym("ENTROPY_SOURCE_HEALTH_TEST_CTRL_REG_ADDR")
ESRC_HT_STATUS = sym("ENTROPY_SOURCE_HEALTH_TEST_STATUS_REG_ADDR")
ESRC_MODULE_ENABLE = ENTROPY_SOURCE.fields("CTRL")["MODULE_ENABLE"]["bm"]
ESRC_HT_ENABLE = ENTROPY_SOURCE.fields("HEALTH_TEST_CTRL")["ENABLE"]["bm"]
ESRC_HT_STATUS_MASK = ENTROPY_SOURCE.fields("HEALTH_TEST_STATUS")["HEALTH_STATUS"]["bm"]
ESRC_N = len(ESRC_FIELDS)


def esrc_reg(bits: tuple[int, ...], idx_mask: int) -> int:
    """Map a mask over the ESRC source index to register bits."""
    return sum(1 << b for i, b in enumerate(bits) if (idx_mask >> i) & 1)


def cell_graded(src: str, state: int, enable: int) -> bool:
    if (state, enable) in ((0, 1), (1, 0)):
        return True
    if (state, enable) == (0, 0):
        return src in _NEW_SOURCES
    return src == "kmac_err"


def w1c_graded(src: str, enable: int) -> bool:
    return enable == 0 or src == "kmac_err"


def _reg_mask(srcs: tuple[IrqSrc, ...], idx_mask: int) -> int:
    """Map a mask over the driven-bit index of a block to INTR_* register bits."""
    return sum(1 << s.test_bit for i, s in enumerate(srcs) if (idx_mask >> i) & 1)


@dataclass(frozen=True)
class MaskTrial:
    kind: str
    enable: int
    test: int
    clear: int
    flips: tuple[int, ...]
    """Register bits of the state bits left after the clear, in the drawn flip order."""


@dataclass(frozen=True)
class LegPlan:
    seed: int
    blocks: tuple[str, ...]
    sources: dict[str, tuple[str, ...]]
    cells: dict[str, tuple[tuple[int, int], ...]]
    trials: dict[str, tuple[MaskTrial, ...]]
    # ESRC line leg, over the source index: the order of the single-bit cases, the
    # disabled-only status and enable masks, the probe source, and the pair (first
    # cleared first).
    esrc_order: tuple[int, ...]
    esrc_dis_test: int
    esrc_dis_enable: int
    esrc_probe: int
    esrc_pair: tuple[int, int]

    def summary(self) -> str:
        parts = [f"blocks={','.join(self.blocks)}"]
        for b in self.blocks:
            parts.append(f"{b}.src={','.join(self.sources[b])}")
            for t in self.trials[b]:
                parts.append(f"{b}.{t.kind}=E0x{t.enable:x}/T0x{t.test:x}/C0x{t.clear:x}")
        cells = " ".join(f"{n}:" + ",".join(f"{s}{e}" for s, e in c) for n, c in self.cells.items())
        esrc = (
            f"esrc.order={','.join(str(k) for k in self.esrc_order)} "
            f"esrc.dis=T0x{self.esrc_dis_test:02x}/E0x{self.esrc_dis_enable:02x}"
            f"/probe{self.esrc_probe} esrc.pair={self.esrc_pair[0]},{self.esrc_pair[1]}"
        )
        return " ".join(parts) + " cells=" + cells + " " + esrc


def _draw_mixed(rng: SepSeededRng, n: int) -> int:
    """A mask over n driven bits with at least one 0 and one 1."""
    full = (1 << n) - 1
    while True:
        v = rng.getrandbits(n)
        if v not in (0, full):
            return v


def _draw_clear(rng: SepSeededRng, n: int, test: int) -> int:
    """C != 0, and C shares a set bit with T when T has one."""
    while True:
        c = rng.getrandbits(n)
        if c and (test == 0 or c & test):
            return c


def draw_leg_plan(seed: int) -> LegPlan:
    """The plan of the leg, a pure function of the seed. Fixed draw order."""
    rng = SepSeededRng(seed)
    blocks = list(LEG_BLOCKS)
    rng.shuffle(blocks)
    sources: dict[str, tuple[str, ...]] = {}
    cells: dict[str, tuple[tuple[int, int], ...]] = {}
    trials: dict[str, tuple[MaskTrial, ...]] = {}
    for b in blocks:
        names = [s.name for s in LEG_BLOCKS[b]]
        rng.shuffle(names)
        sources[b] = tuple(names)
        for name in names:
            rest = [(0, 0), (0, 1), (1, 0)]
            rng.shuffle(rest)
            cells[name] = ((1, 1), *rest)
    for b in blocks:
        srcs = LEG_BLOCKS[b]
        n = len(srcs)
        full = (1 << n) - 1
        pairs = [
            ("drawn0", _draw_mixed(rng, n), _draw_mixed(rng, n)),
            ("drawn1", _draw_mixed(rng, n), _draw_mixed(rng, n)),
        ]
        bit = rng.randrange(n)
        others = [i for i in range(n) if i != bit]
        e_more = sum(1 << i for i in others if rng.getrandbits(1))
        t_more = sum(1 << i for i in others if not (e_more >> i) & 1 and rng.getrandbits(1))
        corners = [
            ("ones_ones", full, full),
            ("ones_zero", full, 0),
            ("zero_ones", 0, full),
            ("zero_zero", 0, 0),
            ("one_common", (1 << bit) | e_more, (1 << bit) | t_more),
        ]
        order = pairs + corners
        rng.shuffle(order)
        out = []
        for kind, e, t in order:
            c = _draw_clear(rng, n, t)
            left = [i for i in range(n) if (t & ~c) >> i & 1]
            rng.shuffle(left)
            out.append(
                MaskTrial(
                    kind,
                    _reg_mask(srcs, e),
                    _reg_mask(srcs, t),
                    _reg_mask(srcs, c),
                    tuple(srcs[i].test_bit for i in left),
                )
            )
        trials[b] = tuple(out)
    # ESRC draws, after every draw above.
    esrc_order = list(range(ESRC_N))
    rng.shuffle(esrc_order)
    dis_test = _draw_mixed(rng, ESRC_N)
    while True:
        dis_enable = rng.getrandbits(ESRC_N) & ~dis_test
        if dis_enable:
            break
    probe = rng.choice([i for i in range(ESRC_N) if (dis_test >> i) & 1])
    pair = rng.sample(range(ESRC_N), 2)
    return LegPlan(
        seed,
        tuple(blocks),
        sources,
        cells,
        trials,
        tuple(esrc_order),
        dis_test,
        dis_enable,
        probe,
        (pair[0], pair[1]),
    )


@pyuvm.test()
class sep_irq_ip_to_aggregator_test(sep_base_test):
    """CSRNG/EDN/HMAC/DMA INTR_TEST and bridge faults set only their own aggregator bit."""

    # The crypto interrupt-line leg grades these; the body before it keeps its asserts.
    required_evidence = (
        "CHK-INTR-LINE",
        "CHK-INTR-CLEAR",
        "CHK-INTR-FLIP",
        "CHK-INTR-BITWALK",
        "CHK-ESRC-LINE",
        "CHK-ESRC-CLEAR",
        "CHK-ESRC-DISABLED",
        "CHK-ESRC-PAIR",
        "CHK-ESRC-ONE-CLEARED",
        "CHK-BUSERR-NOTE",
        "CHK-BUSERR-NOTE-CLR",
        "CHK-BUSERR-PAST",
    )

    async def _sample_agg_known(self, mask: int) -> int:
        """Sample the vector, requiring the bits in ``mask`` to be 0 or 1.

        One clock edge + ReadOnly per call. ``rd`` raises on an X/Z bit inside
        ``mask``, so ``bit == 0`` cannot hold for a bit nothing drives -- the
        risk on bit [41], a source this leaf never raises. Only the named bits
        are required to be known; the rest of the vector may legitimately be X.
        """
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        return self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask)

    async def _poll_agg(self, idx: int, expect: int, *, timeout: int = 200) -> tuple[bool, int]:
        sample = 0
        for _ in range(timeout):
            sample = await self._sample_agg_known(1 << idx)
            if ((sample >> idx) & 1) == expect:
                return True, sample
        return False, sample

    async def run_scenario(self) -> None:
        await self.bring_up_no_cpu()
        self.irq = SepIrqIp(self)
        status_release_max = 0

        for src in IRQ_TABLE:
            # CHK-BASE: drive to a known-clear state and prove the aggregate bit is
            # low (a stuck-high bit would fail here -> the SET check is non-vacuous).
            await self.irq.stop_inject(src)
            await self.irq.clear_state(src)
            base_ok, base_vec = await self._poll_agg(src.agg_idx, 0)
            assert base_ok, (
                f"{src.name}: sep_internal_interrupts[{src.agg_idx}] not low at baseline"
            )
            self.logger.info(
                "STEP %s: INTR_TEST + INTR_STATE pre-cleared; aggregate bit[%d] "
                "baseline-low confirmed (vec=0x%08x)",
                src.name,
                src.agg_idx,
                base_vec,
            )

            # CHK-SET: enable then inject via INTR_TEST; the mapped aggregate bit must
            # go high and the IP's own INTR_STATE bit must set.
            await self.irq.enable(src)
            await self.irq.inject(src)
            self.logger.info(
                "STEP %s: interrupt enabled and INTR_TEST bit %d injected",
                src.name,
                src.test_bit,
            )
            set_ok, _ = await self._poll_agg(src.agg_idx, 1)
            assert set_ok, (
                f"{src.name}: INTR_TEST did not propagate to sep_internal_interrupts[{src.agg_idx}]"
            )
            assert await self.irq.read_state_bit(src) == 1, (
                f"{src.name}: INTR_STATE bit not set after INTR_TEST"
            )

            # CHK-ISO: from a single fresh sample (injection still active), only this
            # source's bit is set among the mapped sources -- one-hot aggregation,
            # catching an OR-network smear.
            iso_mask = 0
            for mapped in IRQ_TABLE:
                iso_mask |= 1 << mapped.agg_idx
            iso = await self._sample_agg_known(iso_mask)
            assert (iso >> src.agg_idx) & 1, (
                f"{src.name}: aggregate bit[{src.agg_idx}] dropped before isolation check"
            )
            for other in IRQ_TABLE:
                if other.agg_idx == src.agg_idx:
                    continue
                assert ((iso >> other.agg_idx) & 1) == 0, (
                    f"{src.name} asserted but sep_internal_interrupts[{other.agg_idx}] "
                    f"({other.name}) is also set -- aggregator smear (vec=0x{iso:08x})"
                )

            # CHK-CLR: Event sources W1C INTR_STATE; Status sources drop INTR_TEST.
            await self.irq.stop_inject(src)
            if src.kind == "event":
                # The INTR_TEST release alone must not clear an Event source,
                # so the W1C below is what the clear checks credit.
                for cyc in range(_STICKY_HOLD):
                    if await self._agg_bit(src.agg_idx) != 1:
                        raise AssertionError(
                            f"CHK-AGG FAIL: {src.name} sep_internal_interrupts"
                            f"[{src.agg_idx}] dropped {cyc} clocks after INTR_TEST=0 "
                            "with no W1C; Event state is not sticky"
                        )
                sticky_state = await self.irq.read_state_bit(src)
                assert sticky_state == 1, (
                    f"CHK-AGG FAIL: {src.name} INTR_STATE bit={sticky_state} after "
                    "INTR_TEST=0 with no W1C; Event state is not sticky"
                )
                self.logger.info(
                    "STEP %s: INTR_TEST=0 -> aggregate bit[%d] held 1 for %d clocks, "
                    "INTR_STATE bit=%d before W1C",
                    src.name,
                    src.agg_idx,
                    _STICKY_HOLD,
                    sticky_state,
                )
                await self.irq.clear_state(src)
                clr_ok, _ = await self._poll_agg(src.agg_idx, 0)
            else:
                clr_ok = False
                for cyc in range(1, 201):
                    if await self._agg_bit(src.agg_idx) == 0:
                        clr_ok = True
                        status_release_max = max(status_release_max, cyc)
                        break
            clr_how = "W1C clear" if src.kind == "event" else "INTR_TEST release"
            assert clr_ok, (
                f"{src.name}: sep_internal_interrupts[{src.agg_idx}] stuck after {clr_how}"
            )
            assert await self.irq.read_state_bit(src) == 0, (
                f"{src.name}: INTR_STATE bit not cleared by {clr_how}"
            )
            self.logger.info(
                "%s PASS: INTR_TEST -> sep_internal_interrupts[%d] 0->1->0 + "
                "%s + isolation (vec=0x%08x)",
                src.name,
                src.agg_idx,
                "INTR_STATE RW1C" if src.kind == "event" else "Status-type INTR_TEST release",
                iso,
            )

        assert 0 < status_release_max < _STICKY_HOLD, (
            f"CHK-AGG FAIL: slowest Status INTR_TEST release took {status_release_max} "
            f"clocks; the Event sticky hold of {_STICKY_HOLD} clocks must exceed it"
        )
        self.logger.info(
            "CHK-AGG PASS: all %d HMAC/DMA/CSRNG/EDN IRQs propagate to the aggregator, "
            "one-hot, with Event W1C (sticky for %d clocks after INTR_TEST=0) / "
            "Status INTR_TEST release (slowest %d clocks)",
            len(IRQ_TABLE),
            _STICKY_HOLD,
            status_release_max,
        )
        await self._check_bus_err_paths()
        await self._note_span_leg()
        await self._crypto_line_leg()

    async def _agg_bit(self, idx: int) -> int:
        return (await self._sample_agg_known(1 << idx) >> idx) & 1

    async def _check_bus_err_paths(self) -> None:
        dma_hole = dma_reg_unmapped_addr()
        holes = periph_holes()

        dma_st = await self.irq.read32(DMA_STATUS_ADDR)
        periph_st = await self.irq.read32(PERIPH_STATUS_ADDR)
        assert dma_st == 0, f"DMA_BUS_ERR_STATUS=0x{dma_st:x} at baseline, expected 0"
        assert periph_st == 0, f"PERIPH_BUS_ERR_STATUS=0x{periph_st:x} at baseline, expected 0"
        assert await self._agg_bit(IRQ_DMA_REG_PATH) == 0, (
            "sep_internal_interrupts[40] high before a DMA register-path fault"
        )
        assert await self._agg_bit(IRQ_PERIPH_OR) == 0, (
            "sep_internal_interrupts[42] high before a peripheral bridge fault"
        )
        self.logger.info("CHK-BUSERR-BASE PASS: DMA/PERIPH STATUS=0; aggregator [40]/[42]=0")

        await self.irq.read_expect_slverr(dma_hole)
        dma_st = await self.irq.read32(DMA_STATUS_ADDR)
        periph_st = await self.irq.read32(PERIPH_STATUS_ADDR)
        assert dma_st == DMA_REG_PATH_BIT, (
            f"DMA_BUS_ERR_STATUS=0x{dma_st:x} after 0x{dma_hole:08x}, "
            f"expected exclusive reg_path_err=0x{DMA_REG_PATH_BIT:x}"
        )
        assert periph_st == 0, (
            f"PERIPH_BUS_ERR_STATUS=0x{periph_st:x} after the DMA hole, expected 0"
        )
        dma_ok, dma_vec = await self._poll_agg(IRQ_DMA_REG_PATH, 1)
        assert dma_ok, (
            f"sep_internal_interrupts[{IRQ_DMA_REG_PATH}] stayed 0 after "
            f"DMA register-path SLVERR (vec=0x{dma_vec:x})"
        )
        # Exclusivity, not liveness: a register-path fault must not raise the
        # host-path or peripheral-OR source. Re-sampled with the two bits
        # required to be known -- this leaf never drives [41] high (see the
        # module docstring), so an undriven or X bit would otherwise satisfy
        # "== 0" on any RTL.
        excl_mask = (1 << IRQ_DMA_HOST_PATH) | (1 << IRQ_PERIPH_OR)
        excl_vec = await self._sample_agg_known(excl_mask)
        assert ((excl_vec >> IRQ_DMA_HOST_PATH) & 1) == 0, (
            "host-path bit [41] set on a register-path fault"
        )
        assert ((excl_vec >> IRQ_PERIPH_OR) & 1) == 0, (
            "periph OR [42] set on a DMA register-path fault"
        )
        self.logger.info(
            "CHK-BUSERR-DMA PASS: 0x%08x SLVERR; STATUS=0x%x exclusive; [40]=1",
            dma_hole,
            dma_st,
        )

        # DMA_BUS_ERR_CLEAR is sw=w singlepulse and always reads 0, so its read
        # value is not a contract the DUT can fail. The clear is proven by the
        # STATUS bit and the aggregator bit going back to 0 below.
        await self.irq.write32(DMA_CLEAR_ADDR, DMA_CLR_BIT)
        dma_st = await self.irq.read32(DMA_STATUS_ADDR)
        assert dma_st == 0, f"DMA_BUS_ERR_STATUS=0x{dma_st:x} after CLEAR, expected 0"
        clr_ok, _ = await self._poll_agg(IRQ_DMA_REG_PATH, 0)
        assert clr_ok, "sep_internal_interrupts[40] stuck after DMA_BUS_ERR_CLEAR"
        self.logger.info("CHK-BUSERR-CLR PASS: DMA_BUS_ERR_CLEAR; STATUS=0; [40]=0")

        # The read leg above walks TL_GET_REQ/GET_ACK. A write to the same hole
        # walks the TL_PUT_REQ/PUT_ACK/AXI_B_RESP states of axi_lite_to_tlul.sv, a
        # separate FSM arm with its own opcode select, and raises the sticky
        # error from BRESP rather than RRESP.
        await self.irq.write_expect_slverr(dma_hole, 0xA5A5_1234)
        dma_st = await self.irq.read32(DMA_STATUS_ADDR)
        periph_st = await self.irq.read32(PERIPH_STATUS_ADDR)
        assert dma_st == DMA_REG_PATH_BIT, (
            f"DMA_BUS_ERR_STATUS=0x{dma_st:x} after a write to 0x{dma_hole:08x}, "
            f"expected exclusive reg_path_err=0x{DMA_REG_PATH_BIT:x}"
        )
        assert periph_st == 0, (
            f"PERIPH_BUS_ERR_STATUS=0x{periph_st:x} after the DMA write hole, expected 0"
        )
        wr_ok, wr_vec = await self._poll_agg(IRQ_DMA_REG_PATH, 1)
        assert wr_ok, (
            f"sep_internal_interrupts[{IRQ_DMA_REG_PATH}] stayed 0 after a DMA "
            f"register-path write SLVERR (vec=0x{wr_vec:x})"
        )
        excl_vec = await self._sample_agg_known(excl_mask)
        assert ((excl_vec >> IRQ_DMA_HOST_PATH) & 1) == 0, (
            "host-path bit [41] set on a register-path write fault"
        )
        assert ((excl_vec >> IRQ_PERIPH_OR) & 1) == 0, (
            "periph OR [42] set on a DMA register-path write fault"
        )
        self.logger.info(
            "CHK-BUSERR-DMA-WR PASS: write 0x%08x BRESP=SLVERR; STATUS=0x%x exclusive; [40]=1",
            dma_hole,
            dma_st,
        )

        await self.irq.write32(DMA_CLEAR_ADDR, DMA_CLR_BIT)
        dma_st = await self.irq.read32(DMA_STATUS_ADDR)
        assert dma_st == 0, (
            f"DMA_BUS_ERR_STATUS=0x{dma_st:x} after CLEAR of the write fault, expected 0"
        )
        clr_ok, _ = await self._poll_agg(IRQ_DMA_REG_PATH, 0)
        assert clr_ok, "sep_internal_interrupts[40] stuck after clearing the write fault"
        self.logger.info("CHK-BUSERR-DMA-WR-CLR PASS: STATUS=0; [40]=0")

        for hole in holes:
            await self.irq.read_expect_slverr(hole.addr)
            periph_st = await self.irq.read32(PERIPH_STATUS_ADDR)
            dma_st = await self.irq.read32(DMA_STATUS_ADDR)
            assert periph_st == hole.status_bit, (
                f"PERIPH_BUS_ERR_STATUS=0x{periph_st:x} after 0x{hole.addr:08x}, "
                f"expected exclusive {hole.name}=0x{hole.status_bit:x}"
            )
            assert dma_st == 0, (
                f"DMA_BUS_ERR_STATUS=0x{dma_st:x} after the {hole.name} hole, expected 0"
            )
            per_ok, per_vec = await self._poll_agg(IRQ_PERIPH_OR, 1)
            assert per_ok, (
                f"sep_internal_interrupts[{IRQ_PERIPH_OR}] stayed 0 after "
                f"{hole.name} adapter SLVERR (vec=0x{per_vec:x})"
            )
            excl = await self._sample_agg_known(1 << IRQ_DMA_REG_PATH)
            assert ((excl >> IRQ_DMA_REG_PATH) & 1) == 0, (
                f"DMA register-path [40] set on a {hole.name} bridge fault"
            )
            self.logger.info(
                "CHK-BUSERR-PERIPH PASS: %s 0x%08x SLVERR; STATUS=0x%x exclusive; [42]=1",
                hole.name,
                hole.addr,
                periph_st,
            )

            await self.irq.write32(PERIPH_CLEAR_ADDR, hole.clear_bit)
            periph_st = await self.irq.read32(PERIPH_STATUS_ADDR)
            assert periph_st == 0, (
                f"PERIPH_BUS_ERR_STATUS=0x{periph_st:x} after {hole.name} CLEAR, expected 0"
            )
            clr_ok, _ = await self._poll_agg(IRQ_PERIPH_OR, 0)
            assert clr_ok, (
                f"sep_internal_interrupts[42] stuck after PERIPH_BUS_ERR_CLEAR.{hole.name}"
            )
            self.logger.info(
                "CHK-BUSERR-CLR PASS: PERIPH_BUS_ERR_CLEAR.%s; STATUS=0; [42]=0",
                hole.name,
            )

    # ---- Past Extent note spans ----------------------------------------------------------
    async def _note_span_leg(self) -> None:
        """CHK-BUSERR-NOTE, CHK-BUSERR-NOTE-CLR and CHK-BUSERR-PAST (module docstring)."""
        check_tap_width(cocotb.top.sep_ras_probe_o)
        spans = note_spans()
        flags = {s.flag for s in spans} - {""}
        assert flags == NOTE_FLAGS, (
            f"CTRL-BUSERR-NOTE FAIL: the map's note flags are {sorted(flags)}, "
            f"the leg grades {sorted(NOTE_FLAGS)}"
        )
        for run in ("closed", "graded"):
            if run == "graded":
                open_graded_window(TEST, self.logger)
            try:
                for span in spans:
                    for addr in dict.fromkeys((span.first, span.past - 4, span.past, span.last)):
                        for op in ("r", "w"):
                            await self._note_probe(span, addr, op, run)
            finally:
                await RisingEdge(cocotb.top.clk_i)
                close_graded_window(self.logger)

    async def _note_probe(self, span: NoteSpan, addr: int, op: str, run: str) -> None:
        exp = expected_unbacked(addr, op)
        flag = note_flag(exp.latch)
        seq = SepAxiAccessSeq(
            f"note_{op}",
            op=SepAxiOp.READ if op == "r" else SepAxiOp.WRITE,
            addr=addr,
            wdata=NOTE_WDATA,
            size=2,
            allow_ungraded_read_resp=op == "r",
            allow_unverified_write_resp=op == "w",
        )
        await self.start_seq(seq)
        rdata = None if op == "w" else seq.rdata & 0xFFFF_FFFF
        if flag == "dma_reg":
            want = (DMA_REG_PATH_BIT, 0, IRQ_DMA_REG_PATH)
        elif flag:
            want = (0, SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_STATUS", flag), IRQ_PERIPH_OR)
        else:
            want = (0, 0, None)
        ras_want = 1 << RAS_FLAG_BIT[flag] if flag else 0
        chk = "CHK-BUSERR-NOTE" if flag else "CHK-BUSERR-PAST"
        got = await self._buserr_state(want[2])
        line = (
            f"run={run} unit={span.unit!r} addr=0x{addr:08x} op={op} column={exp.column} "
            f"resp={seq.resp_code} rdata={'na' if rdata is None else f'0x{rdata:08x}'} "
            f"expect={exp.resp}/{'na' if exp.rdata is None else f'0x{exp.rdata:08x}'} "
            f"flag={flag or 'none'} dma=0x{got[0]:x} periph=0x{got[1]:x} vec42_40={got[2]:03b} "
            f"ras=0x{got[3]:x} want=0x{want[0]:x}/0x{want[1]:x}/0x{ras_want:x}"
        )
        vec_want = 0 if want[2] is None else 1 << AGG_BUSERR.index(want[2])
        ok = (
            not seq.timed_out
            and seq.resp_code == exp.resp
            and rdata == exp.rdata
            and got == (want[0], want[1], vec_want, ras_want)
        )
        assert ok, f"{chk} FAIL: {line}"
        self.logger.info("%s PASS: %s", chk, line)
        if not flag:
            return
        if flag == "dma_reg":
            await self.irq.write32(DMA_CLEAR_ADDR, DMA_CLR_BIT)
        else:
            await self.irq.write32(
                PERIPH_CLEAR_ADDR, SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_CLEAR", flag)
            )
        got = await self._buserr_state(want[2], 0)
        line = (
            f"run={run} unit={span.unit!r} addr=0x{addr:08x} op={op} flag={flag} "
            f"dma=0x{got[0]:x} periph=0x{got[1]:x} vec42_40={got[2]:03b} ras=0x{got[3]:x}"
        )
        assert got == (0, 0, 0, 0), f"CHK-BUSERR-NOTE-CLR FAIL: {line}"
        self.logger.info("CHK-BUSERR-NOTE-CLR PASS: %s", line)

    async def _buserr_state(self, vec_idx: int | None, level: int = 1) -> tuple[int, int, int, int]:
        """(DMA_BUS_ERR_STATUS, PERIPH_BUS_ERR_STATUS, vector bits 40 to 42, tap bus-error bits).

        With ``vec_idx``, the vector bit is first polled to ``level``. Every
        sampled bit must be 0 or 1.
        """
        dma_st = await self.irq.read32(DMA_STATUS_ADDR)
        per_st = await self.irq.read32(PERIPH_STATUS_ADDR)
        if vec_idx is not None:
            await self._poll_agg(vec_idx, level)
        vec = await self._sample_agg_known(AGG_BUSERR_MASK)
        ras = self.rd_known(cocotb.top.sep_ras_probe_o, RAS_BUSERR_MASK) & RAS_BUSERR_MASK
        vec3 = sum(((vec >> b) & 1) << i for i, b in enumerate(AGG_BUSERR))
        return dma_st, per_st, vec3, ras

    # ---- Crypto interrupt-line leg -------------------------------------------------------
    # Outer limits of the clean-time measurements of the leg; never a contract.
    _LEG_RESET_BOUND = 2_000
    _LEG_OKAY_TRIES = 200
    _LEG_RISE_BOUND = 1_000

    async def _crypto_line_leg(self) -> None:
        """INTR_STATE AND INTR_ENABLE drives each crypto line; INTR_TEST sets; W1C clears.

        Spec: hw/sys/sep/doc/interrupts.adoc:23 (bit i is PIC source i+1) and :125-169;
        the INTR_STATE, INTR_ENABLE and INTR_TEST rows of
        vendor/lowRISC/opentitan/overlay/regs/{hmac,kmac,csrng,edn}/regs/gen/adoc/*.adoc.
        Every trial starts from a block reset. The leg and the ESRC leg run twice with the
        same plan: run "closed" never opens the graded FCOV window; run "graded" opens it
        at the first write of a trial and closes it before each block reset.
        """
        dut = cocotb.top
        seed = self.random_seed()
        plan = draw_leg_plan(seed)
        self.chk = SepChkLog(self, TEST, seed)
        self._graded_run = False
        self._run_tag = "closed"
        self.swrst = SepSwReset(self)
        self.swrst.value = LEG_BASELINE
        await self.swrst.release()
        readback = await self.swrst.read_back()
        self.chk.ctrl("INTR-BASELINE", readback == LEG_BASELINE, sw_reset_n=f"0x{readback:02x}")
        self.logger.info("PLAN seed=%d %s", seed, plan.summary())

        self.vec = SepBitWatch(
            dut.sep_internal_interrupts_probe_o,
            {s.name: s.agg_idx for blk in LEG_BLOCKS.values() for s in blk},
            name="sep_internal_interrupts",
        ).start()
        try:
            for graded in (False, True):
                self._graded_run = graded
                self._run_tag = "graded" if graded else "closed"
                self.logger.info("INFO-RUN %s", self._run_tag)
                await self._crypto_run(plan)
                await self._esrc_leg(plan)
        finally:
            close_graded_window(self.logger)
        self.swrst.value = LEG_BASELINE
        await self.swrst.release()
        await self.vec.stop()
        self.chk.finish()

    async def _crypto_run(self, plan: LegPlan) -> None:
        self.t_rise: dict[str, int | None] = {}
        for block in plan.blocks:
            for name in plan.sources[block]:
                for state, enable in plan.cells[name]:
                    await self._leg_cell(block, _BY_NAME[name], state, enable)
                self._grade(
                    "ctrl",
                    "INTR-CELL11",
                    self.t_rise.get(name) is not None,
                    block=block,
                    src=name,
                    t_rise=self.t_rise.get(name),
                )
        for block in plan.blocks:
            for trial in plan.trials[block]:
                await self._leg_mask_trial(block, trial)
        close_graded_window(self.logger)

    def _open(self) -> None:
        """Open the owner window in the graded run only, and never after a FAIL."""
        if self._graded_run and self.chk.failures == 0:
            open_graded_window(TEST, self.logger)

    def _grade(self, kind: str, name: str, cond: bool, **fields) -> bool:
        """Grade a check ("chk") or a control ("ctrl"); a FAIL closes the window first."""
        if not cond:
            close_graded_window(self.logger)
        fields["run"] = self._run_tag
        rec = self.chk.ok if kind == "chk" else self.chk.ctrl
        return rec(name, cond, **fields)

    @staticmethod
    def _leg_field_mask(block: str, reg: str) -> int:
        rb = _IP_BLOCK[block]
        return rb.mask32(reg) if hasattr(rb, "mask32") else rb.mask(reg)

    async def _leg_block_reset(self, block: str) -> tuple[int, int]:
        """Reset the domain of ``block``; return INTR_STATE and INTR_ENABLE after it."""
        close_graded_window(self.logger)
        dut = cocotb.top
        eng, probe, active = LEG_RESET[block]
        sig = getattr(dut, probe)
        await self.swrst.park(eng)
        for _ in range(self._LEG_RESET_BOUND):
            if self.rd(sig) == active:
                break
            await ClockCycles(dut.clk_i, 1)
        else:
            raise AssertionError(
                f"{probe} did not go active within {self._LEG_RESET_BOUND} clocks ({block})"
            )
        await self.swrst.release(eng)
        for _ in range(self._LEG_RESET_BOUND):
            if self.rd(sig) != active:
                break
            await ClockCycles(dut.clk_i, 1)
        else:
            raise AssertionError(
                f"{probe} did not release within {self._LEG_RESET_BOUND} clocks ({block})"
            )
        src0 = LEG_BLOCKS[block][0]
        for _ in range(self._LEG_OKAY_TRIES):
            seq = SepAxiAccessSeq(
                "irq_state_okay",
                op=SepAxiOp.READ,
                addr=src0.state_addr,
                size=2,
                allow_ungraded_read_resp=True,
            )
            await self.start_seq(seq)
            if seq.resp_ok:
                break
            await ClockCycles(dut.clk_i, 10)
        else:
            raise AssertionError(
                f"{block} INTR_STATE not OKAY within {self._LEG_OKAY_TRIES} reads after reset"
            )
        # A read with an X or Z bit raises in the AXI master (4-state simulators).
        state = await self.irq.read32(src0.state_addr)
        enable = await self.irq.read32(src0.enable_addr)
        return state, enable

    def _leg_base_ok(self, block: str, state: int, enable: int) -> bool:
        srcs = LEG_BLOCKS[block]
        drv = _reg_mask(srcs, (1 << len(srcs)) - 1)
        return (state & drv) == 0 and (enable & self._leg_field_mask(block, "INTR_ENABLE")) == 0

    def _leg_hold(self, *names: str) -> int:
        """t_rise of the sources (largest), at least 1 clock, logged with each check."""
        return max([1] + [self.t_rise.get(n) or 0 for n in names])

    async def _leg_settle(self, name: str, level: int, bound: int, hold: int):
        """Wait (bounded) for the line to read ``level``, then require it to hold."""
        m = self.vec.mark()
        try:
            await self.vec.wait_level(level, bound, name)
        except BitWatchTimeout:
            return False, "timeout"
        t = self.vec.clk - m.clk
        m2 = self.vec.mark()
        await ClockCycles(cocotb.top.clk_i, hold)
        stable = self.vec.rises_since(m2, name) == 0 and not self.vec.fall_clks_since(m2, name)
        return stable and self.vec.level(name) == level, t

    def _leg_still(self, mark, names) -> bool:
        """No edge on any of ``names`` since ``mark``."""
        return all(
            self.vec.rises_since(mark, n) == 0 and not self.vec.fall_clks_since(mark, n)
            for n in names
        )

    def _leg_vec(self, block: str) -> int:
        """The lines of the block at the last sample, in INTR_* register bit positions."""
        return sum((self.vec.level(s.name) or 0) << s.test_bit for s in LEG_BLOCKS[block])

    async def _leg_cell(self, block: str, src: IrqSrc, state: int, enable: int) -> None:
        dut = cocotb.top
        srcs = LEG_BLOCKS[block]
        drv = _reg_mask(srcs, (1 << len(srcs)) - 1)
        others = [s.name for s in srcs if s is not src]
        bit = 1 << src.test_bit
        st0, en0 = await self._leg_block_reset(block)
        base_ok = self._leg_base_ok(block, st0, en0)
        base_lv = {n: self.vec.level(n) for n in others}

        m0 = self.vec.mark()
        self._open()
        if enable:
            await self.irq.write32(src.enable_addr, bit)
        if state:
            await self.irq.write32(src.test_addr, bit)
        m1 = self.vec.mark()
        high_at_resp = self.vec.level(src.name)
        st = await self.irq.read32(src.state_addr)
        en = await self.irq.read32(src.enable_addr)
        expect = state & enable
        if (state, enable) == (1, 1):
            t_rise: int | None = 0
            if high_at_resp != 1:
                try:
                    t_rise = await self.vec.wait_rise(m1, self._LEG_RISE_BOUND, src.name) - m1.clk
                except BitWatchTimeout:
                    t_rise = None
            self.t_rise[src.name] = t_rise
            self.chk.info(
                "INTR-TRISE",
                src=src.name,
                t_rise="timeout" if t_rise is None else t_rise,
                bound=self._LEG_RISE_BOUND,
            )
        hold = 4 * self._leg_hold(src.name)
        await ClockCycles(dut.clk_i, hold)
        if expect:
            line_ok = (
                self.t_rise.get(src.name) is not None
                and self.vec.level(src.name) == 1
                and not self.vec.fall_clks_since(m1, src.name)
            )
        else:
            # Positive probe of a low line: the same line rose in the cell (1, 1) of this
            # run, which runs first for every source.
            line_ok = (
                self.vec.high_clocks_since(m0, src.name) == 0
                and self.t_rise.get(src.name) is not None
            )
        others_ok = self._leg_still(m0, others) and all(
            self.vec.level(n) == base_lv[n] for n in others
        )
        state_ok = (st & drv) == (bit if state else 0)
        enable_ok = (en & drv) == (bit if enable else 0)
        fields = dict(
            block=block,
            src=src.name,
            bit=src.test_bit,
            cell=f"{state}{enable}",
            state=f"0x{st & drv:x}",
            enable_rb=f"0x{en & drv:x}",
            vec=self.vec.level(src.name),
            live=int(self.t_rise.get(src.name) is not None),
            others_unchanged=int(others_ok),
            baseline_ok=int(base_ok),
            baseline_x=_baseline_x_field(),
            undriven=f"0x{st & ~drv:x}",
            hold=hold,
            w1c="n/a",
        )
        ok = base_ok and line_ok and others_ok and state_ok and enable_ok
        if cell_graded(src.name, state, enable):
            self._grade("chk", "INTR-BITWALK", ok, **fields)
        else:
            self._grade("ctrl", "INTR-OPEN", ok, **fields)
        if not state:
            return

        await self._leg_flip(block, src, bit if enable else 0)

        pre = await self.irq.read32(src.state_addr)
        self._grade(
            "ctrl", "INTR-W1C-PRE", bool(pre & bit), block=block, src=src.name, state=f"0x{pre:x}"
        )
        tr = self._leg_hold(src.name)
        await self.irq.write32(src.state_addr, bit)
        st2 = await self.irq.read32(src.state_addr)
        low_ok, t = await self._leg_settle(src.name, 0, 8 * tr, 4 * tr)
        others_ok = self._leg_still(m0, others) and all(
            self.vec.level(n) == base_lv[n] for n in others
        )
        ok = low_ok and others_ok and not (st2 & bit)
        fields.update(
            state=f"0x{st2 & drv:x}",
            enable_rb="n/a",
            vec=self.vec.level(src.name),
            others_unchanged=int(others_ok),
            w1c=enable,
            t_fall=t,
            bound=8 * tr,
            hold=4 * tr,
        )
        if w1c_graded(src.name, enable):
            self._grade("chk", "INTR-BITWALK", ok, **fields)
        else:
            self._grade("ctrl", "INTR-OPEN", ok, **fields)

    async def _leg_flip(self, block: str, src: IrqSrc, enable_reg: int) -> None:
        """Toggle the enable bit of ``src`` (state 1) and back; the line follows each write."""
        bit = 1 << src.test_bit
        tr = self._leg_hold(src.name)
        for new_reg in (enable_reg ^ bit, enable_reg):
            new_en = int(bool(new_reg & bit))
            m = self.vec.mark()
            await self.irq.write32(src.enable_addr, new_reg)
            ok, t = await self._leg_settle(src.name, new_en, 8 * tr, 4 * tr)
            self._grade(
                "chk",
                "INTR-FLIP",
                ok,
                block=block,
                src=src.name,
                bit=src.test_bit,
                enable=new_en,
                vec=self.vec.level(src.name),
                t=t,
                bound=8 * tr,
                hold=4 * tr,
            )
            if new_en:
                self._grade(
                    "ctrl",
                    "INTR-FLIP-RISE",
                    self.vec.rises_since(m, src.name) > 0,
                    block=block,
                    src=src.name,
                    bit=src.test_bit,
                )

    async def _leg_mask_trial(self, block: str, trial: MaskTrial) -> None:
        dut = cocotb.top
        srcs = LEG_BLOCKS[block]
        src0 = srcs[0]
        drv = _reg_mask(srcs, (1 << len(srcs)) - 1)
        st0, en0 = await self._leg_block_reset(block)
        self._grade(
            "ctrl",
            "INTR-RESET-CLEAN",
            self._leg_base_ok(block, st0, en0),
            block=block,
            trial=trial.kind,
            state=f"0x{st0:x}",
            enable=f"0x{en0:x}",
        )
        tr = self._leg_hold(*(s.name for s in srcs))
        m0 = self.vec.mark()
        self._open()
        await self.irq.write32(src0.enable_addr, trial.enable)
        en_rb = await self.irq.read32(src0.enable_addr) & drv
        await self.irq.write32(src0.test_addr, trial.test)
        st = await self.irq.read32(src0.state_addr) & drv
        expect = st & trial.enable
        rise_ok = True
        for s in srcs:
            if expect >> s.test_bit & 1:
                try:
                    await self.vec.wait_level(1, 8 * tr, s.name)
                except BitWatchTimeout:
                    rise_ok = False
        m2 = self.vec.mark()
        await ClockCycles(dut.clk_i, 4 * tr)
        bits_ok = all(
            (self.vec.level(s.name) == 1 and self._leg_still(m2, [s.name]))
            if expect >> s.test_bit & 1
            else self.vec.high_clocks_since(m0, s.name) == 0
            for s in srcs
        )
        vec = self._leg_vec(block)
        self._grade(
            "chk",
            "INTR-LINE",
            rise_ok and bits_ok and st == trial.test and en_rb == trial.enable & drv,
            block=block,
            trial=trial.kind,
            enable=f"0x{trial.enable:x}",
            enable_rb=f"0x{en_rb:x}",
            test=f"0x{trial.test:x}",
            state=f"0x{st:x}",
            vec=f"0x{vec:x}",
            expect=f"0x{expect:x}",
            bound=8 * tr,
            hold=4 * tr,
        )
        self._grade(
            "ctrl",
            "INTR-LINE-CAUSE",
            all(self.t_rise.get(s.name) is not None for s in srcs),
            block=block,
            trial=trial.kind,
        )

        # Write-one clear of C. The LINE read above shows the bits of C that are set.
        self._grade(
            "ctrl",
            "INTR-CLEAR-PRE",
            (st & trial.clear) == (trial.test & trial.clear),
            block=block,
            trial=trial.kind,
            clear=f"0x{trial.clear:x}",
            state=f"0x{st:x}",
        )
        mc = self.vec.mark()
        await self.irq.write32(src0.state_addr, trial.clear)
        st2 = await self.irq.read32(src0.state_addr) & drv
        expect2 = st2 & trial.enable
        fall_ok = True
        for s in srcs:
            if (expect >> s.test_bit & 1) and not (expect2 >> s.test_bit & 1):
                try:
                    await self.vec.wait_level(0, 8 * tr, s.name)
                except BitWatchTimeout:
                    fall_ok = False
        m3 = self.vec.mark()
        await ClockCycles(dut.clk_i, 4 * tr)
        bits_ok = all(
            self.vec.level(s.name) == (expect2 >> s.test_bit & 1)
            and self._leg_still(m3, [s.name])
            and self.vec.rises_since(mc, s.name) == 0
            for s in srcs
        )
        vec2 = self._leg_vec(block)
        self._grade(
            "chk",
            "INTR-CLEAR",
            fall_ok and bits_ok and st2 == (trial.test & ~trial.clear & drv),
            block=block,
            trial=trial.kind,
            clear=f"0x{trial.clear:x}",
            state=f"0x{st2:x}",
            expect=f"0x{trial.test & ~trial.clear & drv:x}",
            vec=f"0x{vec2:x}",
            bound=8 * tr,
            hold=4 * tr,
        )

        by_bit = {s.test_bit: s for s in srcs}
        for b in trial.flips:
            await self._leg_flip(block, by_bit[b], trial.enable)

    # ---- ESRC interrupt-line leg ---------------------------------------------------------
    async def _esrc_leg(self, plan: LegPlan) -> None:
        """INTR_STATUS AND INTR_ENABLE of the ESRC drives vector bit 15 (see the module doc)."""
        self.evec = SepBitWatch(
            cocotb.top.sep_internal_interrupts_probe_o,
            {"esrc": ESRC_LINE},
            name="sep_internal_interrupts_esrc",
        ).start()
        # Largest clean rise time of the single-bit cases of this run; bounds the later cases.
        self.esrc_t = 0
        saved = await self._esrc_quiet()
        try:
            for k in plan.esrc_order:
                await self._esrc_single(k)
            await self._esrc_disabled(plan)
            await self._esrc_pair(plan)
            await self._esrc_clean("end")
        finally:
            close_graded_window(self.logger)
        await self._esrc_restore(saved)
        await self.evec.stop()

    async def _esrc_quiet(self) -> tuple[int, int]:
        """Window closed: stop the ESRC hardware interrupt causes before the leg.

        The leg sets each status bit with INTR_TEST only. Clears CTRL.MODULE_ENABLE
        and HEALTH_TEST_CTRL.ENABLE, clears HEALTH_TEST_STATUS and every INTR_STATUS
        bit, then requires INTR_STATUS and HEALTH_TEST_STATUS to read 0 after
        ``_LEG_RISE_BOUND`` clocks (CTRL-ESRC-QUIET). A bit that a hardware cause
        sets again fails the leaf as a set-up error. Returns the CTRL and
        HEALTH_TEST_CTRL values to restore after the leg."""
        close_graded_window(self.logger)
        ctrl = await self.irq.read32(ESRC_CTRL)
        ht = await self.irq.read32(ESRC_HT_CTRL)
        await self.irq.write32(ESRC_ENABLE, 0)
        await self.irq.write32(ESRC_CTRL, ctrl & ~ESRC_MODULE_ENABLE & 0xFFFF_FFFF)
        await self.irq.write32(ESRC_HT_CTRL, ht & ~ESRC_HT_ENABLE & 0xFFFF_FFFF)
        await self.irq.write32(ESRC_HT_STATUS, ESRC_HT_STATUS_MASK)
        await self.irq.write32(ESRC_STATUS, ESRC_ST_DEF)
        await ClockCycles(cocotb.top.clk_i, self._LEG_RISE_BOUND)
        st = await self.irq.read32(ESRC_STATUS) & ESRC_ST_DEF
        hts = await self.irq.read32(ESRC_HT_STATUS) & ESRC_HT_STATUS_MASK
        ok = self._grade(
            "ctrl",
            "ESRC-QUIET",
            st == 0 and hts == 0,
            ctrl=f"0x{ctrl:08x}",
            ht_ctrl=f"0x{ht:08x}",
            status=f"0x{st:08x}",
            ht_status=f"0x{hts:08x}",
            wait=self._LEG_RISE_BOUND,
        )
        if not ok:
            raise AssertionError(
                f"ESRC set-up error: INTR_STATUS=0x{st:08x} HEALTH_TEST_STATUS=0x{hts:08x} "
                f"{self._LEG_RISE_BOUND} clocks after the hardware causes were stopped"
            )
        return ctrl, ht

    async def _esrc_restore(self, saved: tuple[int, int]) -> None:
        """Window closed: write back CTRL and HEALTH_TEST_CTRL as read before the leg."""
        close_graded_window(self.logger)
        ctrl, ht = saved
        await self.irq.write32(ESRC_HT_CTRL, ht)
        await self.irq.write32(ESRC_CTRL, ctrl)

    def _esrc_tr(self) -> int:
        return max(self.esrc_t, 1)

    async def _esrc_read(self, case: str) -> tuple[int, int]:
        """INTR_STATUS and INTR_ENABLE; the bits outside the defined fields are logged only."""
        st = await self.irq.read32(ESRC_STATUS)
        en = await self.irq.read32(ESRC_ENABLE)
        self.chk.info(
            "ESRC-RSVD",
            case=case,
            run=self._run_tag,
            status_rsvd=f"0x{st & ~ESRC_ST_DEF & 0xFFFF_FFFF:08x}",
            enable_rsvd=f"0x{en & ~ESRC_EN_DEF & 0xFFFF_FFFF:08x}",
        )
        return st & ESRC_ST_DEF, en & ESRC_EN_DEF

    async def _esrc_clean(self, case: str) -> None:
        """Window closed: INTR_ENABLE 0, then a write-one clear of every status bit."""
        close_graded_window(self.logger)
        await self.irq.write32(ESRC_ENABLE, 0)
        await self.irq.write32(ESRC_STATUS, ESRC_ST_DEF)
        st, en = await self._esrc_read(case)
        await ClockCycles(cocotb.top.clk_i, 4 * self._esrc_tr())
        self._grade(
            "ctrl",
            "ESRC-CLEAN",
            st == 0 and en == 0 and self.evec.level() == 0,
            case=case,
            status=f"0x{st:08x}",
            enable=f"0x{en:08x}",
            line=self.evec.level(),
        )

    async def _esrc_rise(self, m0, m1) -> int | None:
        """Clocks from the write response (``m1``) to the line high; 0 when it rose
        between ``m0`` and ``m1``; None when it does not rise within the bound."""
        if self.evec.rises_since(m0) and self.evec.level() == 1:
            return 0
        try:
            return await self.evec.wait_rise(m1, self._LEG_RISE_BOUND) - m1.clk
        except BitWatchTimeout:
            return None

    async def _esrc_single(self, k: int) -> None:
        name = ESRC_FIELDS[k]
        st_bit = 1 << ESRC_ST_BITS[k]
        en_bit = 1 << ESRC_EN_BITS[k]
        case = f"single_{name}"
        await self._esrc_clean(case)
        m0 = self.evec.mark()
        self._open()
        await self.irq.write32(ESRC_ENABLE, en_bit)
        await self.irq.write32(ESRC_TEST, 1 << ESRC_TS_BITS[k])
        m1 = self.evec.mark()
        t = await self._esrc_rise(m0, m1)
        hold = 4 * max(t or 0, 1)
        await ClockCycles(cocotb.top.clk_i, hold)
        st, en = await self._esrc_read(case)
        rises = self.evec.rises_since(m0)
        ok = (
            t is not None
            and rises == 1
            and not self.evec.fall_clks_since(m0)
            and self.evec.level() == 1
            and st == st_bit
            and en == en_bit
        )
        self._grade(
            "chk",
            "ESRC-LINE",
            ok,
            src=name,
            idx=k,
            status=f"0x{st:08x}",
            enable=f"0x{en:08x}",
            expect=f"0x{st_bit:08x}",
            line=self.evec.level(),
            rises=rises,
            t_rise="timeout" if t is None else t,
            bound=self._LEG_RISE_BOUND,
            hold=hold,
        )
        if t is not None:
            self.esrc_t = max(self.esrc_t, t)
        await self._esrc_clear_last(case, st_bit)

    async def _esrc_clear_last(self, case: str, st_bit: int) -> None:
        """Write-one clear of the one status bit left: the line falls and stays low."""
        tr = self._esrc_tr()
        mc = self.evec.mark()
        await self.irq.write32(ESRC_STATUS, st_bit)
        try:
            await self.evec.wait_level(0, 8 * tr)
            fell = True
        except BitWatchTimeout:
            fell = False
        mh = self.evec.mark()
        await ClockCycles(cocotb.top.clk_i, 4 * tr)
        st, _ = await self._esrc_read(case)
        ok = (
            fell
            and self.evec.level() == 0
            and self.evec.rises_since(mc) == 0
            and self.evec.high_clocks_since(mh) == 0
            and st == 0
        )
        self._grade(
            "chk",
            "ESRC-CLEAR",
            ok,
            case=case,
            cleared=f"0x{st_bit:08x}",
            status=f"0x{st:08x}",
            line=self.evec.level(),
            bound=8 * tr,
            hold=4 * tr,
        )

    async def _esrc_disabled(self, plan: LegPlan) -> None:
        tr = self._esrc_tr()
        st_t = esrc_reg(ESRC_ST_BITS, plan.esrc_dis_test)
        en_e = esrc_reg(ESRC_EN_BITS, plan.esrc_dis_enable)
        en_p = 1 << ESRC_EN_BITS[plan.esrc_probe]
        await self._esrc_clean("disabled")
        m0 = self.evec.mark()
        self._open()
        await self.irq.write32(ESRC_ENABLE, en_e)
        await self.irq.write32(ESRC_TEST, esrc_reg(ESRC_TS_BITS, plan.esrc_dis_test))
        await ClockCycles(cocotb.top.clk_i, 8 * tr)
        st, en = await self._esrc_read("disabled")
        high = self.evec.high_clocks_since(m0)
        # Positive probe: enabling one set status bit raises the line.
        mp = self.evec.mark()
        await self.irq.write32(ESRC_ENABLE, en_e | en_p)
        m1 = self.evec.mark()
        t_p = await self._esrc_rise(mp, m1)
        ok = high == 0 and st == st_t and en == en_e and t_p is not None
        self._grade(
            "chk",
            "ESRC-DISABLED",
            ok,
            status=f"0x{st:08x}",
            expect_status=f"0x{st_t:08x}",
            enable=f"0x{en:08x}",
            expect_enable=f"0x{en_e:08x}",
            line_high_clocks=high,
            quiet=8 * tr,
            probe=ESRC_FIELDS[plan.esrc_probe],
            probe_rise=int(t_p is not None),
            t_probe="timeout" if t_p is None else t_p,
            bound=self._LEG_RISE_BOUND,
        )

    async def _esrc_pair(self, plan: LegPlan) -> None:
        tr = self._esrc_tr()
        a, b = plan.esrc_pair
        st_a, st_b = 1 << ESRC_ST_BITS[a], 1 << ESRC_ST_BITS[b]
        en_ab = (1 << ESRC_EN_BITS[a]) | (1 << ESRC_EN_BITS[b])
        await self._esrc_clean("pair")
        m0 = self.evec.mark()
        self._open()
        await self.irq.write32(ESRC_ENABLE, en_ab)
        await self.irq.write32(ESRC_TEST, (1 << ESRC_TS_BITS[a]) | (1 << ESRC_TS_BITS[b]))
        m1 = self.evec.mark()
        t = await self._esrc_rise(m0, m1)
        await ClockCycles(cocotb.top.clk_i, 4 * tr)
        st, en = await self._esrc_read("pair")
        ok = (
            t is not None
            and self.evec.level() == 1
            and not self.evec.fall_clks_since(m0)
            and st == st_a | st_b
            and en == en_ab
        )
        self._grade(
            "chk",
            "ESRC-PAIR",
            ok,
            srcs=f"{ESRC_FIELDS[a]},{ESRC_FIELDS[b]}",
            status=f"0x{st:08x}",
            enable=f"0x{en:08x}",
            expect=f"0x{st_a | st_b:08x}",
            line=self.evec.level(),
            t_rise="timeout" if t is None else t,
            bound=self._LEG_RISE_BOUND,
            hold=4 * tr,
        )
        self.chk.info(
            "ESRC-CONTRIBUTOR",
            run=self._run_tag,
            line=self.evec.level(),
            intr_status=f"0x{st:08x}",
            chk="CHK-ESRC-PAIR",
        )
        # Clear one of the two: the line stays high, and the cleared bit drops (probe).
        mc = self.evec.mark()
        await self.irq.write32(ESRC_STATUS, st_a)
        await ClockCycles(cocotb.top.clk_i, 8 * tr)
        st, _ = await self._esrc_read("pair_one")
        ok = self.evec.level() == 1 and not self.evec.fall_clks_since(mc) and st == st_b
        self._grade(
            "chk",
            "ESRC-ONE-CLEARED",
            ok,
            cleared=ESRC_FIELDS[a],
            left=ESRC_FIELDS[b],
            status=f"0x{st:08x}",
            expect=f"0x{st_b:08x}",
            line=self.evec.level(),
            falls=len(self.evec.fall_clks_since(mc)),
            hold=8 * tr,
        )
        await self._esrc_clear_last("pair_last", st_b)
