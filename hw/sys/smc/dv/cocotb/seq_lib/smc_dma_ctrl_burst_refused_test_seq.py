# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""INCR bursts to the DMA control page are refused on every beat; single beats still reach the DMA.

Specs hw/sys/smc/doc/dma.adoc ("The registers accept single-beat accesses only"; "Every
burst, and every access past ``0x14F``, goes to the error subordinate") and the generated
memory map row ``dma_ctrl`` (``regs/gen/py/smc_memory_map.py``): past its registers the block
answers SLVERR with read data 0xBADCAB1E, and "a burst answers SLVERR with read data
0xBADCAB1E on every beat, including a burst inside the registers".

The DMA control block owns a 4 KiB page. The sequence holds distinct patterns in
``DST_ADDRESS_LO``, ``SRC_ADDRESS_LO`` and ``LENGTH_LO`` with single-beat writes, which is the
live control: the same addresses accept a single beat. It then drives INCR bursts from SEP_IN

* a write burst over the pattern registers, full-width and narrow beats,
* a read burst over the pattern registers, full-width and narrow beats,
* a write and a read burst that start past the registers, inside the page,

and grades every beat from a passive sampler of the SEP_IN handshakes: one B per write burst
with SLVERR, one R per requested beat with SLVERR and 0xBADCAB1E on every 32-bit lane, RLAST on
the final beat only. After each write burst the registers are read back with single beats and
must still hold the resident patterns, so a burst that reached the DMA fails the exact
compare, and a read burst that reached the DMA returns a resident pattern instead of the
error subordinate's word. A last single-beat write and readback shows the port still serves
the DMA after the refused bursts.

``NEXT_ID_0`` is never read: reading it launches a transfer.
"""

from __future__ import annotations

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import (
    DMA_CTRL_BASE,
    DMA_CTRL_DST_ADDRESS_HI,
    DMA_CTRL_DST_ADDRESS_LO,
    DMA_CTRL_LENGTH_LO,
    DMA_CTRL_SRC_ADDRESS_HI,
    DMA_CTRL_SRC_ADDRESS_LO,
    LOCAL_BASE_RESET,
    _component_row,
    generated_decoded_extent,
    generated_past_extent_resp,
    generated_window,
    smc_addr,
)
from .smc_axi_fabric_burst_type_islands_test_seq import SmcPortHandshakeSampler
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_decode_probe_utils import AXI_RESP_SLVERR

PORT = "SEP_IN"
INCR = 1
BEAT = 8
WORD = 4
PAGE = 0x1000

# --- generated memory map, dma_ctrl row -----------------------------------------------------
_ROW = _component_row("dma_ctrl")
DMA_MAP_SIZE = smc_addr("SMC_TOP_DMA_CTRL_SIZE")
assert generated_decoded_extent("dma_ctrl") == DMA_MAP_SIZE
assert generated_window("dma_ctrl") == (
    DMA_CTRL_BASE - LOCAL_BASE_RESET,
    DMA_CTRL_BASE - LOCAL_BASE_RESET + PAGE - 1,
), "dma_ctrl does not own one 4 KiB page in the generated memory map"
# The response and the read data of a refused access come from the map, not from the DUT.
assert generated_past_extent_resp("dma_ctrl") == ("SLVERR", "SLVERR")
REFUSED_WORD = _ROW["past_response"]["rdata"]
assert REFUSED_WORD == 0xBADC_AB1E
assert "burst" in _ROW["past_note"] and "single-beat" in _ROW["past_note"], (
    "the generated memory map does not state the burst refusal of the DMA control page"
)
REFUSED_BEAT = (REFUSED_WORD << 32) | REFUSED_WORD

# --- registers the bursts cover -------------------------------------------------------------
# Three 32-bit registers that hold what is written and reset to 0. The bursts start at
# DST_ADDRESS_LO, an 8-byte boundary, so full-width beats are aligned.
assert DMA_CTRL_DST_ADDRESS_LO % BEAT == 0
assert DMA_CTRL_DST_ADDRESS_HI == DMA_CTRL_DST_ADDRESS_LO + WORD
assert DMA_CTRL_SRC_ADDRESS_LO == DMA_CTRL_DST_ADDRESS_LO + 2 * WORD
assert DMA_CTRL_SRC_ADDRESS_HI == DMA_CTRL_DST_ADDRESS_LO + 3 * WORD
assert DMA_CTRL_LENGTH_LO == DMA_CTRL_DST_ADDRESS_LO + 4 * WORD
assert DMA_CTRL_LENGTH_LO + WORD <= DMA_CTRL_BASE + DMA_MAP_SIZE
RESIDENT = (
    ("DST_ADDRESS_LO", DMA_CTRL_DST_ADDRESS_LO, 0xA5A5_5A5A),
    ("SRC_ADDRESS_LO", DMA_CTRL_SRC_ADDRESS_LO, 0x3C3C_C3C3),
    ("LENGTH_LO", DMA_CTRL_LENGTH_LO, 0x0F0F_F0F0),
)
# Every 32-bit lane of a burst write carries a word that is neither a resident pattern, nor
# 0, nor the refused-read word, so a lane that landed anywhere shows in the readback.
_BURST_WORDS = (0x1111_EEEE, 0x2222_DDDD, 0x3333_CCCC, 0x4444_BBBB, 0x5555_AAAA, 0x6666_9999)
_FORBIDDEN = {pattern for _name, _addr, pattern in RESIDENT} | {0, REFUSED_WORD}
assert not _FORBIDDEN & set(_BURST_WORDS)
AFTER_PATTERN = 0x7E57_C0DE
assert AFTER_PATTERN not in _FORBIDDEN and AFTER_PATTERN not in _BURST_WORDS

# First 8-byte word past the registers, and a word deep in the page.
PAST_FIRST = DMA_CTRL_BASE + DMA_MAP_SIZE
PAST_DEEP = DMA_CTRL_BASE + PAGE // 2
assert PAST_FIRST % BEAT == 0 and PAST_FIRST < PAST_DEEP < DMA_CTRL_BASE + PAGE

# (label, first address, beats, bytes per beat)
INSIDE_BURSTS = (
    ("INSIDE_FULL_2", DMA_CTRL_DST_ADDRESS_LO, 2, BEAT),
    ("INSIDE_NARROW_5", DMA_CTRL_DST_ADDRESS_LO, 5, WORD),
    ("INSIDE_NARROW_2_SRC", DMA_CTRL_SRC_ADDRESS_LO, 2, WORD),
)
PAST_BURSTS = (
    ("PAST_FIRST_FULL_2", PAST_FIRST, 2, BEAT),
    ("PAST_DEEP_FULL_4", PAST_DEEP, 4, BEAT),
)
# The narrow five-beat burst covers every resident register, LENGTH_LO included.
assert DMA_CTRL_DST_ADDRESS_LO + 5 * WORD == DMA_CTRL_LENGTH_LO + WORD

EXPECTED_WRITE_BURSTS = len(INSIDE_BURSTS) + len(PAST_BURSTS)
EXPECTED_READ_BURSTS = len(INSIDE_BURSTS) + len(PAST_BURSTS)
EXPECTED_READ_BEATS = sum(beats for _l, _a, beats, _s in INSIDE_BURSTS + PAST_BURSTS)
# The upper halves of the two address registers lie in the footprint of the bursts and hold 0.
UNTOUCHED = (
    ("DST_ADDRESS_HI", DMA_CTRL_DST_ADDRESS_HI),
    ("SRC_ADDRESS_HI", DMA_CTRL_SRC_ADDRESS_HI),
)
# Exact-value readbacks: the reset values, then the resident patterns and the two upper halves
# after the live control and after each write burst, the single beat after the bursts and the
# restored values.
EXPECTED_VALUE_CHECKS = (
    len(RESIDENT)
    + (len(RESIDENT) + len(UNTOUCHED)) * (1 + EXPECTED_WRITE_BURSTS)
    + 1
    + len(RESIDENT)
)


def _burst_wdata(beats: int, size: int) -> int:
    """Little-endian burst payload whose 32-bit lanes cycle through ``_BURST_WORDS``."""
    data = 0
    for lane in range(beats * size // WORD):
        data |= _BURST_WORDS[lane % len(_BURST_WORDS)] << (32 * lane)
    return data


class smc_dma_ctrl_burst_refused_test_seq(SmcCsrSeq):
    """INCR bursts at the DMA control page, graded per beat, with single-beat live controls."""

    def __init__(self, name: str = "smc_dma_ctrl_burst_refused_test_seq") -> None:
        super().__init__(name)
        self.sampler: SmcPortHandshakeSampler | None = None
        self.write_bursts = 0
        self.read_bursts = 0
        self.read_beats = 0
        self.value_checks_measured = 0

    async def _resident_readback(self, tag: str) -> None:
        for name, addr, pattern in RESIDENT:
            await self.csr_read(f"{tag}_{name}", addr, expected=pattern)
        for name, addr in UNTOUCHED:
            await self.csr_read(f"{tag}_{name}", addr, expected=0)

    async def _burst(self, label: str, addr: int, beats: int, size: int, *, write: bool) -> dict:
        """Issue one INCR burst that must be refused; return its SEP_IN handshakes."""
        sampler = self.sampler
        assert sampler is not None
        assert beats > 1, f"bench-side: {label} is not a burst"
        assert (addr & (PAGE - 1)) + beats * size <= PAGE, f"bench-side: {label} crosses the page"
        # Drop the handshakes of the single-beat accesses that ran since the last burst.
        sampler.take(PORT)
        item = SmcSysAxiItem(f"{'wr' if write else 'rd'}_{label}")
        item.op = SmcSysAxiOp.WRITE if write else SmcSysAxiOp.READ
        item.addr = addr
        item.length = size
        item.beats = beats
        item.burst = INCR
        item.wdata = _burst_wdata(beats, size) if write else 0
        item.allow_error = True
        item.expect_error = True
        item.expected_resp = AXI_RESP_SLVERR
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        hs = sampler.take(PORT)
        chan = "aw" if write else "ar"
        assert len(hs[chan]) == 1, f"{label}: {len(hs[chan])} {chan.upper()} handshakes, want 1"
        phase = hs[chan][0]
        assert (phase.addr, phase.length, phase.burst) == (addr, beats - 1, INCR), (
            f"bench-side: {label} {chan.upper()} addr/len/burst "
            f"{phase.addr}/{phase.length}/{phase.burst}, want 0x{addr:x}/{beats - 1}/{INCR}"
        )
        return hs

    async def _write_burst(self, label: str, addr: int, beats: int, size: int) -> None:
        hs = await self._burst(label, addr, beats, size, write=True)
        assert len(hs["w"]) == beats and hs["w"][-1].last == 1, (
            f"bench-side: {label} presented {len(hs['w'])} W beats, want {beats} ending in WLAST"
        )
        assert len(hs["b"]) == 1 and not hs["r"], (
            f"{label} @ 0x{addr:08x}: {len(hs['b'])} B and {len(hs['r'])} R handshakes for one "
            f"write burst"
        )
        resp = hs["b"][0].resp
        assert resp == AXI_RESP_SLVERR, (
            f"{label} @ 0x{addr:08x}: a {beats}-beat write burst answered BRESP={resp}, the "
            f"generated memory map states SLVERR for every burst to the DMA control page"
        )
        await self._resident_readback(f"AFTER_{label}")
        self.write_bursts += 1

    async def _read_burst(self, label: str, addr: int, beats: int, size: int) -> None:
        hs = await self._burst(label, addr, beats, size, write=False)
        got = hs["r"]
        assert len(got) == beats and not hs["b"], (
            f"{label} @ 0x{addr:08x}: {len(got)} R beats for a {beats}-beat read burst"
        )
        for i, beat in enumerate(got):
            beat_addr = addr + i * size
            assert beat.resp == AXI_RESP_SLVERR, (
                f"{label} beat {i} @ 0x{beat_addr:08x}: RRESP={beat.resp}, the generated memory "
                f"map states SLVERR on every beat"
            )
            assert beat.data is not None, f"{label} beat {i}: RDATA is X"
            if size == BEAT:
                lanes, want = beat.data, REFUSED_BEAT
            else:
                lanes = (beat.data >> (8 * (beat_addr % BEAT))) & 0xFFFF_FFFF
                want = REFUSED_WORD
            assert lanes == want, (
                f"{label} beat {i} @ 0x{beat_addr:08x}: RDATA 0x{lanes:x}, the generated memory "
                f"map states 0x{REFUSED_WORD:08x} on every beat"
            )
            assert beat.last == int(i == beats - 1), (
                f"{label} beat {i}: RLAST={beat.last} on beat {i + 1} of {beats}"
            )
            self.read_beats += 1
        self.read_bursts += 1

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        sb = self.env.scoreboard
        value_checks_before = sb.sys_axi_value_checks_seen
        self.sampler = SmcPortHandshakeSampler(cocotb.top)
        sampler_task = cocotb.start_soon(self.sampler.run())

        # Live control: single beats reach the DMA at the addresses the bursts cover.
        for name, addr, pattern in RESIDENT:
            await self.csr_read(f"RESET_{name}", addr, expected=0)
            await self.csr_write(f"SEED_{name}", addr, pattern)
        await self._resident_readback("LIVE")
        self.sampler.take(PORT)
        cocotb.log.info(
            "CHK-DMA-CTRL-BURST-LIVE: single-beat writes of %s were accepted and read back "
            "exactly, so the bursts below address registers a single beat reaches",
            ", ".join(f"{name}=0x{pattern:08x}" for name, _addr, pattern in RESIDENT),
        )

        for label, addr, beats, size in INSIDE_BURSTS:
            await self._write_burst(f"WR_{label}", addr, beats, size)
        cocotb.log.info(
            "CHK-DMA-CTRL-BURST-WRITE: %d INCR write bursts over the registers (%s) each "
            "answered one BRESP SLVERR, and after each one DST_ADDRESS_LO, SRC_ADDRESS_LO and "
            "LENGTH_LO read back their resident patterns exactly",
            len(INSIDE_BURSTS),
            ", ".join(f"{beats}x{size}B @0x{addr:08x}" for _l, addr, beats, size in INSIDE_BURSTS),
        )

        beats_before = self.read_beats
        for label, addr, beats, size in INSIDE_BURSTS:
            await self._read_burst(f"RD_{label}", addr, beats, size)
        cocotb.log.info(
            "CHK-DMA-CTRL-BURST-READ: %d INCR read bursts over the registers (%s) answered "
            "SLVERR with 0x%08x on every one of %d beats, RLAST on the final beat only, while "
            "the registers held other patterns",
            len(INSIDE_BURSTS),
            ", ".join(f"{beats}x{size}B @0x{addr:08x}" for _l, addr, beats, size in INSIDE_BURSTS),
            REFUSED_WORD,
            self.read_beats - beats_before,
        )

        beats_before = self.read_beats
        for label, addr, beats, size in PAST_BURSTS:
            await self._write_burst(f"WR_{label}", addr, beats, size)
            await self._read_burst(f"RD_{label}", addr, beats, size)
        cocotb.log.info(
            "CHK-DMA-CTRL-BURST-PAST: bursts starting past the registers inside the page (%s) "
            "answered BRESP SLVERR to the write and SLVERR with 0x%08x on every one of %d read "
            "beats; the resident patterns read back exactly after each write burst",
            ", ".join(f"{beats}x{size}B @0x{addr:08x}" for _l, addr, beats, size in PAST_BURSTS),
            REFUSED_WORD,
            self.read_beats - beats_before,
        )

        # The port still serves the DMA: a single beat is accepted after the refused bursts.
        await self.csr_write("AFTER_DST_ADDRESS_LO", DMA_CTRL_DST_ADDRESS_LO, AFTER_PATTERN)
        await self.csr_read(
            "AFTER_DST_ADDRESS_LO_RB", DMA_CTRL_DST_ADDRESS_LO, expected=AFTER_PATTERN
        )
        for name, addr, _pattern in RESIDENT:
            await self.csr_write(f"RESTORE_{name}", addr, 0)
            await self.csr_read(f"RESTORE_{name}_RB", addr, expected=0)
        cocotb.log.info(
            "CHK-DMA-CTRL-BURST-AFTER: after %d refused write bursts and %d refused read "
            "bursts a single-beat write of 0x%08x to DST_ADDRESS_LO was accepted and read back "
            "exactly, and the three registers were restored to 0",
            self.write_bursts,
            self.read_bursts,
            AFTER_PATTERN,
        )

        self.sampler.stop = True
        await sampler_task
        assert not self.sampler.unresolved, (
            f"{self.sampler.unresolved_count} X samples on handshake lines, first "
            f"{self.sampler.unresolved}"
        )
        assert self.write_bursts == EXPECTED_WRITE_BURSTS, (
            f"{self.write_bursts} write bursts graded, want {EXPECTED_WRITE_BURSTS}"
        )
        assert self.read_bursts == EXPECTED_READ_BURSTS, (
            f"{self.read_bursts} read bursts graded, want {EXPECTED_READ_BURSTS}"
        )
        assert self.read_beats == EXPECTED_READ_BEATS, (
            f"{self.read_beats} read beats graded, want {EXPECTED_READ_BEATS}"
        )
        self.value_checks_measured = sb.sys_axi_value_checks_seen - value_checks_before
        assert self.value_checks_measured == EXPECTED_VALUE_CHECKS, (
            f"scoreboard booked {self.value_checks_measured} exact-value compares, want "
            f"{EXPECTED_VALUE_CHECKS}"
        )
        cocotb.log.info(
            "CHK-DMA-CTRL-BURST-FLOOR: %d write bursts, %d read bursts and %d read beats "
            "graded, %d scoreboard exact-value compares (want %d), %d accesses",
            self.write_bursts,
            self.read_bursts,
            self.read_beats,
            self.value_checks_measured,
            EXPECTED_VALUE_CHECKS,
            self.accesses,
        )
