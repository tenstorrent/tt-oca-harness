# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Accesses to the unmapped tail of three block pages.

The generated memory map gives the miscellaneous block, the GPIO interfaces and
the DMA controller a 4 KiB page each, and each a smaller decoded extent (the
row's occupied size). An address in the tail between the extent and the end of
the page reaches no register, and the page's owner answers it with the response
the RDL gives an access past the decoded extent (``ocah_past_extent_resp``, the
generated map's ``past_response``): the demux of the misc and GPIO wrappers
answers DECERR, the DMA page's error responder SLVERR, each with the read data
the row states.

For each page the leaf seeds a live register near the start of the block,
writes and reads the word halfway through the unmapped tail, and requires the
read and the write to answer the row's response and read data, the live
register to still hold its seed and the unmapped read not to return it.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import (
    GPIO_INTF_NUM,
    LOCAL_BASE_RESET,
    _component_row,
    generated_aperture_at,
    generated_decoded_extent,
    generated_unit_at,
    generated_window,
    smc_addr,
    smc_indexed_addr,
)
from .smc_csr_seq_utils import SmcCsrSeq

AXI_RESP_OKAY = 0
AXI_RESP_SLVERR = 2
AXI_RESP_DECERR = 3
_RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
_RESP_CODE = {name: code for code, name in _RESP_NAME.items()}
PAGE = 0x1000


@dataclass(frozen=True)
class Hole:
    """An unmapped word in a block page's tail and a live register below it."""

    name: str
    unit: str
    live_addr: int
    seed: int
    mapped_end: int
    aperture_end: int
    #: Bits of the live register software owns; status fields driven by
    #: hardware are left out of the compares.
    mask: int = 0xFFFF_FFFF

    @property
    def past(self) -> dict:
        """The generated row's response to an access past the decoded extent."""
        past = _component_row(self.unit)["past_response"]
        assert past is not None, f"{self.name}: {self.unit} declares no past-extent response"
        return past

    @property
    def rresp(self) -> int:
        return _RESP_CODE[self.past["rresp"]]

    @property
    def bresp(self) -> int:
        return _RESP_CODE[self.past["bresp"]]

    @property
    def rdata(self) -> int:
        return self.past["rdata"]

    @property
    def dead_addr(self) -> int:
        """The word halfway through ``[mapped_end, aperture_end)``."""
        return (self.mapped_end + (self.aperture_end - self.mapped_end) // 2) & ~0x3

    def check(self) -> None:
        assert self.live_addr < self.mapped_end <= self.dead_addr < self.aperture_end, (
            f"{self.name}: live 0x{self.live_addr:08x}, mapped end 0x{self.mapped_end:08x}, "
            f"dead 0x{self.dead_addr:08x}, aperture end 0x{self.aperture_end:08x} are out of "
            f"order; the probe definition is wrong, not the DUT"
        )
        assert generated_unit_at(self.dead_addr - LOCAL_BASE_RESET) is None, (
            f"{self.name}: 0x{self.dead_addr:08x} lies inside a unit's decoded extent in the "
            f"generated memory map; the probe definition is wrong, not the DUT"
        )
        first, last = generated_window(self.unit)
        assert (first % PAGE, last - first + 1) == (0, PAGE), (
            f"{self.name}: {self.unit} window 0x{first:x}-0x{last:x} is not one 4 KiB page"
        )
        owner = generated_aperture_at(self.dead_addr - LOCAL_BASE_RESET)
        assert owner == _component_row(self.unit)["label"], (
            f"{self.name}: 0x{self.dead_addr:08x} lies in the aperture of {owner}, not of "
            f"{self.unit}; the probe definition is wrong, not the DUT"
        )
        assert self.rresp in (AXI_RESP_SLVERR, AXI_RESP_DECERR), (
            f"{self.name}: the row gives a past-extent read {_RESP_NAME[self.rresp]}"
        )
        assert self.bresp in (AXI_RESP_SLVERR, AXI_RESP_DECERR), (
            f"{self.name}: the row gives a past-extent write {_RESP_NAME[self.bresp]}"
        )


def _aperture_end(unit: str) -> int:
    return LOCAL_BASE_RESET + generated_window(unit)[1] + 1


def _mapped_end(unit: str) -> int:
    return LOCAL_BASE_RESET + generated_window(unit)[0] + generated_decoded_extent(unit)


def _holes() -> tuple[Hole, ...]:
    misc_base = smc_addr("SMC_TOP_SMC_MISC_WRAP_BASE_ADDR")
    gpio_base = smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_BASE_ADDR", 0)
    dma_base = smc_addr("SMC_TOP_DMA_CTRL_BASE_ADDR")
    # The misc wrapper's decoded extent ends with its last sub-block's window, at or past the
    # last register the header's SIZE counts; the GPIO and DMA extents end with their registers.
    assert _mapped_end("smc_misc_wrap") >= misc_base + smc_addr("SMC_TOP_SMC_MISC_WRAP_SIZE")
    assert _mapped_end("gpio_intf_wrap") == gpio_base + smc_addr(
        "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_TOTAL_SIZE"
    )
    assert _mapped_end("dma_ctrl") == dma_base + smc_addr("SMC_TOP_DMA_CTRL_SIZE")
    return (
        Hole(
            "MISC",
            "smc_misc_wrap",
            smc_indexed_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR", 0),
            0x5A5A_5A5A,
            _mapped_end("smc_misc_wrap"),
            _aperture_end("smc_misc_wrap"),
        ),
        Hole(
            "GPIO",
            "gpio_intf_wrap",
            smc_indexed_addr(
                "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_DATA_CTRL_BASE_ADDR", GPIO_INTF_NUM - 1
            ),
            0x1,
            _mapped_end("gpio_intf_wrap"),
            _aperture_end("gpio_intf_wrap"),
            mask=0x1,
        ),
        Hole(
            "DATA_ACCEL",
            "dma_ctrl",
            smc_addr("SMC_TOP_DMA_CTRL_DST_ADDRESS_LO_BASE_ADDR"),
            0x5A5A_5A58,
            _mapped_end("dma_ctrl"),
            _aperture_end("dma_ctrl"),
        ),
    )


class smc_decode_hole_test_seq(SmcCsrSeq):
    """Write and read the unmapped tail of three block pages."""

    def __init__(self, name: str = "smc_decode_hole_test_seq") -> None:
        super().__init__(name)
        self.results: list[str] = []

    async def _xfer(self, label: str, op: SmcSysAxiOp, addr: int, data: int = 0) -> SmcSysAxiItem:
        item = SmcSysAxiItem(label)
        item.op = op
        item.addr = addr
        item.length = 4
        item.wdata = data
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        return item

    async def _okay(self, label: str, op: SmcSysAxiOp, addr: int, data: int = 0) -> int:
        item = await self._xfer(label, op, addr, data)
        assert item.resp_code == AXI_RESP_OKAY, (
            f"{label}: 0x{addr:08x} answered {_RESP_NAME.get(item.resp_code, item.resp_code)}; "
            f"it is a mapped register"
        )
        return item.rdata & 0xFFFF_FFFF

    async def _probe(self, hole: Hole) -> None:
        hole.check()
        label = hole.name
        original = await self._okay(f"{label}_LIVE_ORIG", SmcSysAxiOp.READ, hole.live_addr)
        await self._okay(f"{label}_SEED", SmcSysAxiOp.WRITE, hole.live_addr, hole.seed)
        seeded = await self._okay(f"{label}_SEED_RB", SmcSysAxiOp.READ, hole.live_addr)
        seeded &= hole.mask
        payload = ~hole.seed & 0xFFFF_FFFF
        assert seeded == hole.seed, (
            f"{label}: live register 0x{hole.live_addr:08x} reads 0x{seeded:08x} after a write "
            f"of 0x{hole.seed:08x}, so its later readback could not show a stray write"
        )
        dead_wr = await self._xfer(f"{label}_DEAD_WR", SmcSysAxiOp.WRITE, hole.dead_addr, payload)
        dead_rd = await self._xfer(f"{label}_DEAD_RD", SmcSysAxiOp.READ, hole.dead_addr)
        after = await self._okay(f"{label}_LIVE_AFTER", SmcSysAxiOp.READ, hole.live_addr)
        after &= hole.mask
        dead_data = dead_rd.rdata & 0xFFFF_FFFF
        assert (dead_rd.resp_code, dead_wr.resp_code) == (hole.rresp, hole.bresp), (
            f"{label}: unmapped 0x{hole.dead_addr:08x}, past the decoded extent ending "
            f"0x{hole.mapped_end:08x}, answered write "
            f"{_RESP_NAME.get(dead_wr.resp_code, dead_wr.resp_code)} and read "
            f"{_RESP_NAME.get(dead_rd.resp_code, dead_rd.resp_code)}; the generated map gives "
            f"write {_RESP_NAME[hole.bresp]} and read {_RESP_NAME[hole.rresp]} there"
        )
        assert dead_data == hole.rdata, (
            f"{label}: the read of unmapped 0x{hole.dead_addr:08x} returned 0x{dead_data:08x}; "
            f"the generated map gives 0x{hole.rdata:08x}"
        )
        assert after == seeded, (
            f"{label}: a write of 0x{payload:08x} to unmapped 0x{hole.dead_addr:08x} changed live "
            f"0x{hole.live_addr:08x} from 0x{seeded:08x} to 0x{after:08x}"
        )
        assert dead_data & hole.mask != seeded, (
            f"{label}: the error read of unmapped 0x{hole.dead_addr:08x} returned "
            f"0x{dead_data:08x}, live 0x{hole.live_addr:08x}'s seed; the error word "
            f"must not be the live register's value"
        )
        await self._okay(f"{label}_RESTORE", SmcSysAxiOp.WRITE, hole.live_addr, original)
        self.results.append(
            f"{label} dead=0x{hole.dead_addr:08x} "
            f"wr={_RESP_NAME.get(dead_wr.resp_code, dead_wr.resp_code)} "
            f"rd={_RESP_NAME.get(dead_rd.resp_code, dead_rd.resp_code)}/0x{dead_data:08x} "
            f"live=0x{hole.live_addr:08x} held 0x{after:08x}"
        )
        cocotb.log.info(
            "CHK-DECODE-HOLE-%s: an unmapped write and read at 0x%08x, past the decoded "
            "extent ending 0x%08x and inside the page ending 0x%08x, answered the generated "
            "map's response (write %s, read %s returning 0x%08x, not the seed) and left live "
            "0x%08x holding its seed 0x%08x",
            label,
            hole.dead_addr,
            hole.mapped_end,
            hole.aperture_end,
            _RESP_NAME.get(dead_wr.resp_code, dead_wr.resp_code),
            _RESP_NAME.get(dead_rd.resp_code, dead_rd.resp_code),
            dead_data,
            hole.live_addr,
            after,
        )

    async def body(self) -> None:
        holes = _holes()
        monitor = getattr(getattr(self, "env", None), "axi_monitor", None)
        if monitor is not None:
            monitor.expected_decerr_addrs.update(
                h.dead_addr for h in holes if AXI_RESP_DECERR in (h.rresp, h.bresp)
            )
        for hole in holes:
            await self._probe(hole)
