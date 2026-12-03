# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DMA and zeroer register windows: aliasing, boundary, holes, neighbours, REGION_SIZE.

Specs hw/sys/smc/doc/{memmap,dma,zeroer}.adoc, vendor idma overlay dma_ctrl.rdl, zeroer_ctrl.rdl.

Each window is its own 4 KiB page. Hole and past-extent responses and read data are compared
with the generated memory map, per window; the word on either side of each page is compared
with the response the map gives the neighbouring unit; the effect of writes to read-only
registers is measured and printed, not asserted.
"""

from __future__ import annotations

import cocotb
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import (
    _ALIAS_REMAP_H,
    _CPU_CTRL_H,
    DMA_CG_EN,
    LOCAL_BASE_RESET,
    REGION_SIZE_RESET,
    ZEROER_CG_EN,
    _component_row,
    generated_aperture_at,
    generated_decoded_extent,
    generated_past_extent_resp,
    generated_window,
    reg_reset_word,
    smc_addr,
    smc_indexed_addr,
)
from .smc_base_test_seq import wait_fuse_sense_done
from .smc_bresp_evidence_test_seq import _rdl_gap_resp
from .smc_csr_seq_utils import SmcCsrSeq

AXI_RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
AXI_RESP_OKAY = 0
AXI_RESP_DECERR = 3
AXI_RESP_CODE = {name: code for code, name in AXI_RESP_NAME.items()}
_DMA_ROW = _component_row("dma_ctrl")
_ZEROER_ROW = _component_row("zeroer_ctrl")
# Read data of an access past each window's registers, as its generated row states it.
DMA_PAST_RDATA = _DMA_ROW["past_response"]["rdata"]
ZEROER_PAST_RDATA = _ZEROER_ROW["past_response"]["rdata"]
# Read data of an address the inbound port does not reach (``ocah_gap_resp``).
GAP_RDATA = _rdl_gap_resp()["rdata"]

CLOCK_GATE_CONTROL = smc_addr("SMC_TOP_SMC_BASE_CONFIG_CLOCK_GATE_CONTROL_BASE_ADDR")
REGION_SIZE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_REGION_SIZE_BASE_ADDR")
DMA_BASE = smc_addr("SMC_TOP_DMA_CTRL_BASE_ADDR")
ZEROER_BASE = smc_addr("SMC_TOP_ZEROER_CTRL_BASE_ADDR")
DMA_CONFIG = smc_addr("SMC_TOP_DMA_CTRL_CONFIG_BASE_ADDR")
DMA_STATUS_0 = smc_addr("SMC_TOP_DMA_CTRL_STATUS_0_BASE_ADDR")
DMA_NEXT_ID_0 = smc_addr("SMC_TOP_DMA_CTRL_NEXT_ID_0_BASE_ADDR")
DMA_DONE_0 = smc_addr("SMC_TOP_DMA_CTRL_DONE_0_BASE_ADDR")
DMA_DST_LO = smc_addr("SMC_TOP_DMA_CTRL_DST_ADDRESS_LO_BASE_ADDR")
DMA_REPS_HI = smc_addr("SMC_TOP_DMA_CTRL_NUM_REPETITIONS_HI_BASE_ADDR")
ZER_DEST = smc_addr("SMC_TOP_ZEROER_CTRL_DEST_ADDR_BASE_ADDR")
ZER_SIZE = smc_addr("SMC_TOP_ZEROER_CTRL_SIZE_BASE_ADDR")
ZER_CTRL_STATUS = smc_addr("SMC_TOP_ZEROER_CTRL_CTRL_STATUS_BASE_ADDR")

DMA_APERTURE_END = LOCAL_BASE_RESET + generated_window("dma_ctrl")[1]
ZEROER_APERTURE_END = LOCAL_BASE_RESET + generated_window("zeroer_ctrl")[1]
assert LOCAL_BASE_RESET + generated_window("dma_ctrl")[0] == DMA_BASE
assert LOCAL_BASE_RESET + generated_window("zeroer_ctrl")[0] == ZEROER_BASE
DMA_APERTURE_LAST_WORD = DMA_APERTURE_END - 3
_PAGE = 0x1000
assert DMA_APERTURE_END + 1 - DMA_BASE == _PAGE and DMA_BASE % _PAGE == 0, "DMA page"
assert ZEROER_APERTURE_END + 1 - ZEROER_BASE == _PAGE and ZEROER_BASE % _PAGE == 0, "zeroer page"

# The word on either side of each page belongs to another unit of the generated map: the
# mailbox wrapper below the DMA page and CPU control above it, base configuration below the
# zeroer page and the alias remap wrapper above it.
BELOW_DMA = DMA_BASE - 4
ABOVE_DMA = DMA_APERTURE_END + 1
BELOW_ZEROER = ZEROER_BASE - 4
ABOVE_ZEROER = ZEROER_APERTURE_END + 1
_MAILBOX_ROW = _component_row("smc_mailbox")
_BASE_CFG_ROW = _component_row("smc_base_config")
for _addr, _row in (
    (BELOW_DMA, _MAILBOX_ROW),
    (ABOVE_DMA, _component_row("smc_cpu_ctrl")),
    (BELOW_ZEROER, _BASE_CFG_ROW),
    (ABOVE_ZEROER, _component_row("smc_alias_remap_wrap")),
):
    assert generated_aperture_at(_addr - LOCAL_BASE_RESET) == _row["label"], (
        f"0x{_addr:08x} is not in the aperture of {_row['label']}"
    )
# BELOW_DMA lies past the registers of the last mailbox sub-block, where the mailbox row's
# hole response applies; a read or a write there reaches no mailbox FIFO.
assert BELOW_DMA > smc_addr("SMC_TOP_SMC_MAILBOX_INBOUND_MAILBOX_31_CTRL_BASE_ADDR")
((_MBX_HOLE_NAME, _MBX_HOLE),) = _MAILBOX_ROW["hole_responses"]
assert _MBX_HOLE_NAME == "past sub-block registers"
BELOW_DMA_RRESP = AXI_RESP_CODE[_MBX_HOLE["rresp"]]
BELOW_DMA_RDATA = _MBX_HOLE["rdata"]
BELOW_DMA_BRESP = AXI_RESP_CODE[_MBX_HOLE["bresp"]]
# ABOVE_DMA is RESET_VECTOR_0 of CPU control and ABOVE_ZEROER is REGION_START of alias remap
# region 0; this leaf writes neither, so each reads its RDL reset word.
assert ABOVE_DMA == smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_RESET_VECTOR_BASE_ADDR", 0)
assert ABOVE_ZEROER == smc_addr("SMC_TOP_SMC_ALIAS_REMAP_WRAP_BASE_ADDR")
ABOVE_DMA_RDATA = reg_reset_word(_CPU_CTRL_H, "CPU_CTRL", "RESET_VECTOR")
ABOVE_ZEROER_RDATA = reg_reset_word(_ALIAS_REMAP_H, "ALIAS_REMAP", "REMAP_REGION__REGION_START")
# BELOW_ZEROER is the last word of the base configuration page, past its registers.
assert BELOW_ZEROER >= _BASE_CFG_ROW["base"] + _BASE_CFG_ROW["occupied_size"]
BELOW_ZEROER_RRESP, BELOW_ZEROER_BRESP = (
    AXI_RESP_CODE[name] for name in generated_past_extent_resp("smc_base_config")
)
BELOW_ZEROER_RDATA = _BASE_CFG_ROW["past_response"]["rdata"]

# memmap.adoc (Address Space Organization): an inbound access at or above BASE + REGION_SIZE
# answers DECERR. This size puts the DMA page beyond the limit and leaves the zeroer page
# below it.
REDUCED_REGION_SIZE = 0x2_0000
assert ZEROER_APERTURE_END < LOCAL_BASE_RESET + REDUCED_REGION_SIZE <= DMA_BASE

(_DMA_HOLE_ROW,) = (resp for _, resp in _DMA_ROW["hole_responses"])
DMA_HOLE_RRESP = AXI_RESP_CODE[_DMA_HOLE_ROW["rresp"]]
DMA_HOLE_RDATA = _DMA_HOLE_ROW["rdata"]
DMA_HOLE_BRESP = AXI_RESP_CODE[_DMA_HOLE_ROW["bresp"]]
DMA_PAST_RRESP, DMA_PAST_BRESP = (
    AXI_RESP_CODE[name] for name in generated_past_extent_resp("dma_ctrl")
)
ZEROER_PAST_RRESP, ZEROER_PAST_BRESP = (
    AXI_RESP_CODE[name] for name in generated_past_extent_resp("zeroer_ctrl")
)

DMA_HOLES = [DMA_BASE + 0x44] + [DMA_BASE + 0x4C + 8 * n for n in range(16)]
DMA_PAST = list(range(DMA_BASE + generated_decoded_extent("dma_ctrl"), DMA_APERTURE_END + 1, 4))
ZEROER_PAST = list(
    range(ZEROER_BASE + generated_decoded_extent("zeroer_ctrl"), ZEROER_APERTURE_END + 1, 8)
)

STEP_ORDER = ("S1", "S2", "S3", "S4", "S5", "S6", "S7")
CHK_ORDER = (
    ("S2", "CHK-ACCEL-WIN-NO-ALIAS"),
    ("S3", "CHK-ACCEL-WIN-FIRST-LAST"),
    ("S4", "CHK-ACCEL-WIN-HOLES"),
    ("S5", "CHK-ACCEL-WIN-NEIGHBOURS"),
    ("S6", "CHK-ACCEL-WIN-REGION-SIZE"),
    ("S7", "CHK-ACCEL-WIN-RO-WRITES"),
)


def _runs(rows: list[tuple[int, int, int]]) -> str:
    """Compress (addr, resp, data) rows into runs of equal (resp, data)."""
    out: list[str] = []
    start = prev = None
    key = None
    for addr, resp, data in rows + [(-1, -1, -1)]:
        if (resp, data) != key:
            if key is not None:
                name = AXI_RESP_NAME.get(key[0], str(key[0]))
                out.append(f"0x{start:08x}-0x{prev:08x}={name}/0x{key[1]:x}")
            start, key = addr, (resp, data)
        prev = addr
    return ",".join(out)


class smc_accel_window_decode_test_seq(SmcCsrSeq):
    """Decode of the DMA and zeroer windows against their neighbours."""

    def __init__(self, name: str = "smc_accel_window_decode_test_seq") -> None:
        super().__init__(name)
        self.steps: list[tuple[str, int]] = []
        self.chk_steps: list[tuple[str, str]] = []
        self.saved: dict[str, int] = {}
        self.patterns: tuple[int, int] = (0, 0)

    def _mark(self, step: str) -> None:
        self.steps.append((step, int(get_sim_time("ps"))))

    def _chk(self, step: str, chk_id: str, text: str) -> None:
        assert self.steps and self.steps[-1][0] == step, f"{chk_id} printed before {step} ended"
        self.chk_steps.append((step, chk_id))
        cocotb.log.info("%s: %s", chk_id, text)

    def _expect_decerr_at(self, addrs) -> None:
        self.env.axi_monitor.expected_decerr_addrs.update(addrs)

    async def _read_any(self, label: str, addr: int, length: int) -> tuple[int, int]:
        item = SmcSysAxiItem(f"rd_{label}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = length
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert not item.timed_out and item.resp_code is not None, f"{label} @ 0x{addr:08x} hung"
        assert isinstance(item.rdata, int), f"{label} @ 0x{addr:08x}: unresolved read data"
        return item.resp_code, item.rdata

    async def _write_any(self, label: str, addr: int, data: int, length: int) -> int:
        item = SmcSysAxiItem(f"wr_{label}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = length
        item.wdata = data
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert not item.timed_out and item.resp_code is not None, f"{label} @ 0x{addr:08x} hung"
        return item.resp_code

    async def _read_err(self, label: str, addr: int, resp: int, length: int = 4) -> int:
        """Read ``addr`` requiring exactly the error code ``resp``; return the read data."""
        assert resp != AXI_RESP_OKAY, f"{label}: _read_err called for OKAY"
        item = SmcSysAxiItem(f"rd_{label}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = length
        item.allow_error = True
        item.expect_error = True
        item.expected_resp = resp
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code == resp, (
            f"{label} @ 0x{addr:08x}: expected {AXI_RESP_NAME[resp]}, got resp={item.resp_code} "
            f"rdata=0x{item.rdata:x}"
        )
        return item.rdata

    async def _write_err(
        self, label: str, addr: int, data: int, resp: int, length: int = 4
    ) -> None:
        """Write ``addr`` requiring exactly the error code ``resp``."""
        assert resp != AXI_RESP_OKAY, f"{label}: _write_err called for OKAY"
        got = await self.csr_write_expect_error(label, addr, data, length=length, resp=resp)
        assert got == resp, f"{label} @ 0x{addr:08x}: resp={got}, expected {AXI_RESP_NAME[resp]}"

    async def _s1(self) -> str:
        await wait_fuse_sense_done()
        cg = await self.csr_read("CLOCK_GATE_CONTROL_RD", CLOCK_GATE_CONTROL, length=8)
        await self.csr_write(
            "ACCEL_CG_EN_CLEAR", CLOCK_GATE_CONTROL, cg & ~(DMA_CG_EN | ZEROER_CG_EN), length=8
        )
        cg_rb = await self.csr_read("CLOCK_GATE_CONTROL_RB", CLOCK_GATE_CONTROL, length=8)
        assert cg_rb & (DMA_CG_EN | ZEROER_CG_EN) == 0, f"CLOCK_GATE_CONTROL=0x{cg_rb:x}"
        region = await self.csr_read("REGION_SIZE_RD", REGION_SIZE, length=8)
        assert region == REGION_SIZE_RESET, (
            f"REGION_SIZE reads 0x{region:x}, default 0x{REGION_SIZE_RESET:x}"
        )
        self.saved = {
            "REGION_SIZE": region,
            "DMA_CONFIG": await self.csr_read("DMA_CONFIG_RD", DMA_CONFIG),
            "DMA_REPS_HI": await self.csr_read("DMA_REPS_HI_RD", DMA_REPS_HI),
            "DMA_DST_LO": await self.csr_read("DMA_DST_LO_RD", DMA_DST_LO),
            "ZER_DEST": await self.csr_read("ZER_DEST_RD", ZER_DEST, length=8),
            "ZER_SIZE": await self.csr_read("ZER_SIZE_RD", ZER_SIZE, length=8),
        }
        assert self.saved["ZER_SIZE"] == 0, f"zeroer SIZE reads 0x{self.saved['ZER_SIZE']:x}"
        self._mark("S1")
        return f"dma_cg_en and zeroer_cg_en clear (CLOCK_GATE_CONTROL=0x{cg_rb:x})"

    async def _s2(self) -> str:
        rounds = (
            ("DMA_FIRST", 0x1357_9BDF, 0xFEDC_BA98_7654_3210),
            ("ZEROER_FIRST", 0x2468_ACE1, 0x0123_4567_89AB_CDEF),
        )
        seen = []
        for order, dma_pat, zer_pat in rounds:
            if order == "DMA_FIRST":
                await self.csr_write(f"{order}_DMA_WR", DMA_DST_LO, dma_pat)
                await self.csr_write(f"{order}_ZER_WR", ZER_DEST, zer_pat, length=8)
            else:
                await self.csr_write(f"{order}_ZER_WR", ZER_DEST, zer_pat, length=8)
                await self.csr_write(f"{order}_DMA_WR", DMA_DST_LO, dma_pat)
            dma = await self.csr_read(f"{order}_DMA_RD", DMA_DST_LO)
            zer = await self.csr_read(f"{order}_ZER_RD", ZER_DEST, length=8)
            assert dma == dma_pat, f"{order}: DST_ADDRESS_LO 0x{dma:x}, wrote 0x{dma_pat:x}"
            assert zer == zer_pat, f"{order}: DEST_ADDR 0x{zer:x}, wrote 0x{zer_pat:x}"
            seen.append(f"{order}:DST_ADDRESS_LO=0x{dma:08x},DEST_ADDR=0x{zer:016x}")
        self.patterns = (rounds[1][1], rounds[1][2])
        self._mark("S2")
        return "each window read back its own pattern in both write orders; " + "; ".join(seen)

    async def _s3(self) -> str:
        dma_pat, zer_pat = self.patterns
        await self.csr_write("DMA_CONFIG_WR", DMA_CONFIG, 0x5A5)
        await self.csr_write("DMA_REPS_HI_WR", DMA_REPS_HI, 0x0012_3456)
        first_dma = await self.csr_read("DMA_FIRST_RD", DMA_CONFIG, expected=0x5A5)
        last_dma = await self.csr_read("DMA_LAST_RD", DMA_REPS_HI, expected=0x0012_3456)
        first_zer = await self.csr_read("ZER_FIRST_RD", ZER_DEST, expected=zer_pat, length=8)
        last_zer = await self.csr_read("ZER_LAST_RD", ZER_CTRL_STATUS, expected=0, length=8)
        dma_dst = await self.csr_read("DMA_DST_LO_RD", DMA_DST_LO, expected=dma_pat)
        if DMA_PAST_RRESP == AXI_RESP_DECERR:
            self._expect_decerr_at([DMA_APERTURE_LAST_WORD])
        past = await self._read_err("DMA_LAST_WORD", DMA_APERTURE_LAST_WORD, DMA_PAST_RRESP)
        zer_base = await self.csr_read("ZER_BASE_RD", ZEROER_BASE, expected=zer_pat, length=8)
        assert past == DMA_PAST_RDATA, (
            f"DMA page last word reads 0x{past:x}, not 0x{DMA_PAST_RDATA:x}"
        )
        await self.csr_write("DMA_CONFIG_RESTORE", DMA_CONFIG, self.saved["DMA_CONFIG"])
        await self.csr_write("DMA_REPS_HI_RESTORE", DMA_REPS_HI, self.saved["DMA_REPS_HI"])
        await self.csr_write("DMA_DST_LO_RESTORE", DMA_DST_LO, self.saved["DMA_DST_LO"])
        await self.csr_write("ZER_DEST_RESTORE", ZER_DEST, self.saved["ZER_DEST"], length=8)
        self._mark("S3")
        return (
            f"DMA first CONFIG=0x{first_dma:x} and last NUM_REPETITIONS_HI=0x{last_dma:x} and "
            f"zeroer first DEST_ADDR=0x{first_zer:x} and last CTRL_STATUS=0x{last_zer:x} "
            f"answered OKAY with their own content; DST_ADDRESS_LO=0x{dma_dst:x}; "
            f"last word of the DMA page (0x{DMA_APERTURE_LAST_WORD:08x}) answered "
            f"{AXI_RESP_NAME[DMA_PAST_RRESP]}/0x{past:x}; "
            f"zeroer page base 0x{ZEROER_BASE:08x} read DEST_ADDR 0x{zer_base:x}"
        )

    async def _sweep(
        self, addrs: list[int], length: int, rresp: int, rdata: int, bresp: int
    ) -> tuple[list, list]:
        reads, writes = [], []
        for addr in addrs:
            resp, data = await self._read_any(f"HOLE_RD_{addr:08x}", addr, length)
            assert resp == rresp, f"hole read @ 0x{addr:08x}: resp={resp}, expected {rresp}"
            assert data & 0xFFFF_FFFF == rdata, (
                f"hole read @ 0x{addr:08x}: data 0x{data:x}, expected 0x{rdata:x}"
            )
            reads.append((addr, resp, data))
        for addr in addrs:
            resp = await self._write_any(f"HOLE_WR_{addr:08x}", addr, 0, length)
            assert resp == bresp, f"hole write @ 0x{addr:08x}: resp={resp}, expected {bresp}"
            writes.append((addr, resp, 0))
        return reads, writes

    async def _s4(self) -> str:
        zer_past = (ZEROER_PAST_RRESP, ZEROER_PAST_RDATA, ZEROER_PAST_BRESP)
        parts = []
        for window, addrs, length, rresp, rdata, bresp in (
            ("DMA in-extent hole", DMA_HOLES, 4, DMA_HOLE_RRESP, DMA_HOLE_RDATA, DMA_HOLE_BRESP),
            ("DMA past-extent", DMA_PAST, 4, DMA_PAST_RRESP, DMA_PAST_RDATA, DMA_PAST_BRESP),
            ("ZEROER past-extent", ZEROER_PAST, 8, *zer_past),
        ):
            # The monitor takes the addresses only for a DECERR: it fails on an unlisted one.
            if AXI_RESP_DECERR in (rresp, bresp):
                self._expect_decerr_at(addrs)
            reads, writes = await self._sweep(addrs, length, rresp, rdata, bresp)
            parts.append(
                f"{window} {len(addrs)} words reads[{_runs(reads)}] "
                f"writes[{_runs([(a, r, 0) for a, r, _ in writes])}]"
            )
        self._mark("S4")
        return (
            "every hole and past-extent access answered as the generated map gives; "
            + "; ".join(parts)
        )

    async def _neighbour(
        self, label: str, addr: int, length: int, rresp: int, rdata: int, bresp: int | None
    ) -> str:
        """Read (and, for an error word, write) one word of a neighbouring unit."""
        if AXI_RESP_DECERR in (rresp, bresp):
            self._expect_decerr_at([addr])
        if rresp == AXI_RESP_OKAY:
            data = await self.csr_read(f"{label}_RD", addr, expected=rdata, length=length)
        else:
            data = await self._read_err(f"{label}_RD", addr, rresp, length=length)
            assert data == rdata, f"{label} @ 0x{addr:08x}: data 0x{data:x}, expected 0x{rdata:x}"
        text = f"read 0x{addr:08x} {AXI_RESP_NAME[rresp]}/0x{data:x}"
        if bresp is not None:
            await self._write_err(f"{label}_WR", addr, 0, bresp, length=length)
            text += f", write {AXI_RESP_NAME[bresp]}"
        return text

    async def _s5(self) -> str:
        # The live neighbour registers are read only; the two past-register words are also
        # written, a write there having no register to land in.
        parts = [
            "mailbox word below the DMA page: "
            + await self._neighbour(
                "BELOW_DMA", BELOW_DMA, 4, BELOW_DMA_RRESP, BELOW_DMA_RDATA, BELOW_DMA_BRESP
            ),
            "CPU control RESET_VECTOR_0 above the DMA page: "
            + await self._neighbour(
                "ABOVE_DMA", ABOVE_DMA, 8, AXI_RESP_OKAY, ABOVE_DMA_RDATA, None
            ),
            "base configuration word below the zeroer page: "
            + await self._neighbour(
                "BELOW_ZEROER",
                BELOW_ZEROER,
                4,
                BELOW_ZEROER_RRESP,
                BELOW_ZEROER_RDATA,
                BELOW_ZEROER_BRESP,
            ),
            "alias remap REGION_START above the zeroer page: "
            + await self._neighbour(
                "ABOVE_ZEROER", ABOVE_ZEROER, 8, AXI_RESP_OKAY, ABOVE_ZEROER_RDATA, None
            ),
        ]
        self._mark("S5")
        return "each neighbouring word answered as the generated map gives its unit; " + "; ".join(
            parts
        )

    async def _s6(self) -> str:
        dma_pat, zer_pat, zer_in = 0x0BAD_F00D, 0x5555_AAAA_3333_CCCC, 0x1122_3344_5566_7788
        await self.csr_write("PRE_DMA_WR", DMA_DST_LO, dma_pat)
        await self.csr_write("PRE_ZER_WR", ZER_DEST, zer_pat, length=8)
        self._expect_decerr_at([DMA_DST_LO])
        await self.csr_write("REGION_SIZE_REDUCE", REGION_SIZE, REDUCED_REGION_SIZE, length=8)
        try:
            await self.csr_read(
                "REGION_SIZE_REDUCED_RB", REGION_SIZE, expected=REDUCED_REGION_SIZE, length=8
            )
            dma_red = await self._read_err("REDUCED_DMA_RD", DMA_DST_LO, AXI_RESP_DECERR)
            assert dma_red & 0xFFFF_FFFF == GAP_RDATA, (
                f"REDUCED_DMA_RD @ 0x{DMA_DST_LO:08x}: the refused read returned 0x{dma_red:x}, "
                f"an address beyond REGION_SIZE reads 0x{GAP_RDATA:08x} (the register holds "
                f"0x{dma_pat:x})"
            )
            await self._write_err("REDUCED_DMA_WR", DMA_DST_LO, 0xDEAD_0001, AXI_RESP_DECERR)
            zer_red = await self.csr_read("REDUCED_ZER_RD", ZER_DEST, expected=zer_pat, length=8)
            await self.csr_write("REDUCED_ZER_WR", ZER_DEST, zer_in, length=8)
            zer_rb = await self.csr_read("REDUCED_ZER_RB", ZER_DEST, expected=zer_in, length=8)
        finally:
            await self.csr_write(
                "REGION_SIZE_RESTORE", REGION_SIZE, self.saved["REGION_SIZE"], length=8
            )
        await self.csr_read(
            "REGION_SIZE_RESTORED_RB", REGION_SIZE, expected=self.saved["REGION_SIZE"], length=8
        )
        self.env.axi_monitor.expected_decerr_addrs.discard(DMA_DST_LO)
        dma = await self.csr_read("RESTORED_DMA_RD", DMA_DST_LO, expected=dma_pat)
        zer = await self.csr_read("RESTORED_ZER_RD", ZER_DEST, expected=zer_in, length=8)
        await self.csr_write("DMA_DST_LO_RESTORE", DMA_DST_LO, self.saved["DMA_DST_LO"])
        await self.csr_write("ZER_DEST_RESTORE", ZER_DEST, self.saved["ZER_DEST"], length=8)
        self._mark("S6")
        return (
            f"REGION_SIZE 0x{self.saved['REGION_SIZE']:x} reduced to 0x{REDUCED_REGION_SIZE:x}: "
            f"DMA page beyond the limit, read DECERR/0x{dma_red:x} (the gap word, compared) and write "
            f"DECERR; zeroer page below the limit, read OKAY/0x{zer_red:x}, write OKAY, read "
            f"back 0x{zer_rb:x}; restored to 0x{self.saved['REGION_SIZE']:x}: DMA OKAY/0x{dma:x} "
            f"(the pattern written before the reduction, the write during it did not land), "
            f"zeroer OKAY/0x{zer:x} (the pattern written during the reduction)"
        )

    async def _s7(self) -> str:
        probes = (
            ("DMA_STATUS_0", DMA_STATUS_0, 0xFFFF_FFFF, 4),
            ("DMA_DONE_0", DMA_DONE_0, 0xFFFF_FFFF, 4),
            ("ZER_CTRL_STATUS_BIT", ZER_CTRL_STATUS, 1 << 32, 8),
        )
        out = []
        status_before = await self.csr_read("STATUS_0_BEFORE", DMA_STATUS_0)
        done_before = await self.csr_read("DONE_0_BEFORE", DMA_DONE_0)
        zer_before = await self.csr_read("ZER_CS_BEFORE", ZER_CTRL_STATUS, length=8)
        before = {DMA_STATUS_0: status_before, DMA_DONE_0: done_before, ZER_CTRL_STATUS: zer_before}
        resps = {}
        resps[DMA_STATUS_0] = await self._write_any("STATUS_0_WR", DMA_STATUS_0, 0xFFFF_FFFF, 4)
        resps[DMA_NEXT_ID_0] = await self._write_any("NEXT_ID_0_WR", DMA_NEXT_ID_0, 1, 4)
        resps[DMA_DONE_0] = await self._write_any("DONE_0_WR", DMA_DONE_0, 0xFFFF_FFFF, 4)
        resps[ZER_CTRL_STATUS] = await self._write_any("ZER_CS_WR", ZER_CTRL_STATUS, 1 << 32, 8)
        after = {
            DMA_STATUS_0: await self.csr_read("STATUS_0_AFTER", DMA_STATUS_0),
            DMA_DONE_0: await self.csr_read("DONE_0_AFTER", DMA_DONE_0),
            ZER_CTRL_STATUS: await self.csr_read("ZER_CS_AFTER", ZER_CTRL_STATUS, length=8),
        }
        for name, addr, _data, _len in probes:
            out.append(
                f"{name} 0x{addr:08x} write {AXI_RESP_NAME.get(resps[addr])} "
                f"before=0x{before[addr]:x} after=0x{after[addr]:x}"
            )
        out.append(
            f"NEXT_ID_0 0x{DMA_NEXT_ID_0:08x} write {AXI_RESP_NAME.get(resps[DMA_NEXT_ID_0])} "
            f"(never read; DONE_0 0x{done_before:x}->0x{after[DMA_DONE_0]:x})"
        )
        self._mark("S7")
        return "all writes completed (response and effect not specified, measured); " + (
            "; ".join(out)
        )

    async def body(self) -> None:
        await self._s1()
        self._chk("S2", "CHK-ACCEL-WIN-NO-ALIAS", await self._s2())
        self._chk("S3", "CHK-ACCEL-WIN-FIRST-LAST", await self._s3())
        self._chk("S4", "CHK-ACCEL-WIN-HOLES", await self._s4())
        self._chk("S5", "CHK-ACCEL-WIN-NEIGHBOURS", await self._s5())
        self._chk("S6", "CHK-ACCEL-WIN-REGION-SIZE", await self._s6())
        self._chk("S7", "CHK-ACCEL-WIN-RO-WRITES", await self._s7())
        self._nonvac()

    def _nonvac(self) -> None:
        assert tuple(s for s, _ in self.steps) == STEP_ORDER, f"step order {self.steps}"
        stamps = [ps for _, ps in self.steps]
        assert all(b > a for a, b in zip(stamps, stamps[1:])), f"stamps not increasing {stamps}"
        assert tuple(self.chk_steps) == CHK_ORDER, f"checker lines {self.chk_steps}"
        cocotb.log.info(
            "CHK-NONVAC: ordered fence checker lines in step order, every step stamp later "
            "than the previous one, each line printed after its own compare; checker lines %s; "
            "stamps %s",
            ",".join(c for _, c in self.chk_steps),
            ",".join(f"{s}={ps}" for s, ps in self.steps),
        )
