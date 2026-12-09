# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SYS_IN inbound0 page-edge: both edge pages OKAY, outside mapped CSRs DECERR. SEP=1, no Force.

With ALLOW_BURST set the filter compares page indices and ignores addr[11:0]. The edge window
is programmed with unaligned bounds: START at VERSION_LO and END at the lowest register of the END
page. SCRATCH_COLD, below VERSION_LO in the START page, and the highest register of the END page,
above the END bound, read OKAY: a byte-exact compare of either bound would refuse them. These
reads do not single out the 4 KiB granule. With the current map they sit 0x100 below START and
0x48 above END, and the END page holds no register farther out, so together with the DECERR one
page either side any aligned power-of-two granule from 512 B (START) or 128 B (END) up to one
page gives the same responses. The START edge is probed by re-programming the window to start
one page above the VERSION_LO page: VERSION_LO then reads DECERR while the highest register of
the END page, inside the re-programmed window, reads OKAY.

The window and the probes come from the register instances of the generated SMC map
(smc_addr.h). The window starts at the VERSION_LO page and ends at the first page above it that
holds at least two registers and whose next page holds one too. The BELOW probe is the lowest
register in the page right below START and the ABOVE probe the lowest register in the page right
above END. Both probes are first read OKAY under a wider window that covers their pages, the live
control, and then read DECERR under the edge window.

Every DECERR leg takes one read after the window is programmed and grades that first response, so
a window that is not yet in force answers OKAY and fails the leg. The OKAY reads before a DECERR
leg do not show that the new window took effect: each of those addresses also reads OKAY under
the window programmed before it, and they are taken before the DECERR legs, so they rest on the
JTAG2AXI programming writes having completed. OKAY legs poll, so a slow window update is not
graded on them.
"""

from __future__ import annotations

import cocotb
from ocah_axi_vip import RESP_DECERR, RESP_OKAY
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import (
    SMC_CHIP_CONFIG_VERSION_LO,
    SMC_CHIP_CONFIG_VERSION_LO_RESET,
    smc_register_addrs,
)
from seq_lib.smu_axi_helpers import axi_read32_resp_bounded, make_smu_axi_master
from seq_lib.smu_filter_helpers import (
    SCRATCH_COLD_ADDR,
    await_smn_resp,
    page_align_window,
    program_inbound0_window,
    program_smc_aperture_local_alias,
)
from seq_lib.smu_jtag_helpers import DTP_DEFAULT_IDCODE, make_smu_jtag_tap
from seq_lib.smu_tb_pins import smc_primary_reset

VERSION_LO = SMC_CHIP_CONFIG_VERSION_LO
VERSION_LO_RESET = SMC_CHIP_CONFIG_VERSION_LO_RESET
# One filter page: the allow_burst granule page_align_window widens a single address to.
PAGE_BYTES = page_align_window(0, 0)[1] + 1
VERSION_LO_PAGE = VERSION_LO & ~(PAGE_BYTES - 1)


def edge_map() -> dict:
    """Pick the edge window and its probes from the register instances of smc_addr.h."""
    pages: dict[int, list[tuple[int, str]]] = {}
    for sym, addr in smc_register_addrs().items():
        pages.setdefault(addr & ~(PAGE_BYTES - 1), []).append((addr, sym))
    start_page = VERSION_LO_PAGE
    below_page = start_page - PAGE_BYTES
    if below_page not in pages:
        raise AssertionError(f"no register in the page 0x{below_page:08x} below VERSION_LO's page")
    end_page = min(
        p for p in pages if p > start_page and len(pages[p]) > 1 and p + PAGE_BYTES in pages
    )
    return {
        "below": min(pages[below_page]),
        "end_lo": min(pages[end_page]),
        "end_hi": max(pages[end_page]),
        "above": min(pages[end_page + PAGE_BYTES]),
        "pages_between": sorted(p for p in pages if start_page < p < end_page),
    }


class smu_sys_in_filter_window_edge_test_seq:
    """SMN OKAY on both edge pages of the window; DECERR one page either side of it."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.s1_ok = False
        self.s2_ok = False
        self.s3_ok = False
        self.s4_ok = False

    def _log(self, msg: str) -> None:
        cocotb.log.info(msg)

    def _sample_int(self, name: str) -> int:
        pin = getattr(self.dut, name, None)
        if pin is None:
            raise AssertionError(f"{name} unobservable on OSS tb_top")
        val = pin.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on {name}: {val}")
        return int(val)

    async def _first_resp(self, master, addr: int, label: str) -> tuple[int, int]:
        """One read of ``addr``; its response is the one graded."""
        data, resp = await axi_read32_resp_bounded(master, addr, label=label)
        return int(data) & 0xFFFF_FFFF, resp

    async def run(self) -> None:
        sb = self.test.env.scoreboard
        dut = self.dut
        emap = edge_map()
        below, below_sym = emap["below"]
        above, above_sym = emap["above"]
        end_lo, end_lo_sym = emap["end_lo"]
        end_hi, end_hi_sym = emap["end_hi"]
        page_bytes = PAGE_BYTES
        # Edge window bounds, unaligned at START; END is the END page's lowest register.
        win_start, win_end = VERSION_LO, end_lo
        page_lo, page_hi = page_align_window(win_start, win_end)
        # Re-programmed window: starts one page above the VERSION_LO page, same END bound.
        adj_start = VERSION_LO_PAGE + page_bytes
        adj_lo, adj_hi = page_align_window(adj_start, win_end)
        wide_lo, wide_hi = page_align_window(below, above)
        self._log(
            f"EDGE-MAP window=[0x{win_start:08x},0x{win_end:08x}] pages=[0x{page_lo:08x},"
            f"0x{page_hi:08x}] start-page reads SCRATCH_COLD=0x{SCRATCH_COLD_ADDR:08x} "
            f"VERSION_LO=0x{VERSION_LO:08x}; end-page read {end_hi_sym}=0x{end_hi:08x} "
            f"(END bound {end_lo_sym}=0x{end_lo:08x}); below={below_sym}=0x{below:08x} "
            f"above={above_sym}=0x{above:08x} wide=[0x{wide_lo:08x},0x{wide_hi:08x}] "
            f"adj=[0x{adj_start:08x},0x{win_end:08x}] "
            f"register pages strictly inside={[hex(p) for p in emap['pages_between']]}"
        )
        if below & ~(page_bytes - 1) != page_lo - page_bytes:
            raise AssertionError(
                f"below CSR 0x{below:08x} is not in the page right below "
                f"[0x{page_lo:08x},0x{page_hi:08x}]"
            )
        if above & ~(page_bytes - 1) != page_hi + 1:
            raise AssertionError(
                f"above CSR 0x{above:08x} is not in the page at page_hi+1 0x{page_hi + 1:08x} "
                f"for [0x{page_lo:08x},0x{page_hi:08x}]"
            )
        # Unaligned-bound reads: one below the START bound inside the START page and one above
        # the END bound inside the END page. A byte-exact bound would refuse them; they do not
        # tell a 4 KiB granule from a smaller aligned one that still covers them.
        if not (
            SCRATCH_COLD_ADDR & ~(page_bytes - 1) == page_lo
            and SCRATCH_COLD_ADDR < win_start
            and win_start & (page_bytes - 1)
        ):
            raise AssertionError(
                f"SCRATCH_COLD 0x{SCRATCH_COLD_ADDR:08x} is not below the unaligned START bound "
                f"0x{win_start:08x} inside the START page 0x{page_lo:08x}"
            )
        if not (end_hi & ~(page_bytes - 1) == page_hi + 1 - page_bytes and end_hi > win_end):
            raise AssertionError(
                f"END-page read 0x{end_hi:08x} is not above the END bound 0x{win_end:08x} "
                f"inside the END page of [0x{page_lo:08x},0x{page_hi:08x}]"
            )
        if adj_lo != VERSION_LO_PAGE + page_bytes or not adj_lo <= end_hi <= adj_hi:
            raise AssertionError(
                f"re-programmed window [0x{adj_lo:08x},0x{adj_hi:08x}] does not start one page "
                f"above the VERSION_LO page 0x{VERSION_LO_PAGE:08x} or does not hold 0x{end_hi:08x}"
            )

        jtag = make_smu_jtag_tap(dut, self.cfg.jtag_period_ns)
        await jtag.reset_tap()
        await jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await jtag.step_tms(0)
        # SEP=1 wrapper: route ext_in local addresses through the crossbar.
        await program_smc_aperture_local_alias(jtag, scoreboard=sb)

        idcode = await jtag.read_idcode()
        if idcode != DTP_DEFAULT_IDCODE:
            raise AssertionError(f"IDCODE want 0x{DTP_DEFAULT_IDCODE:x} got 0x{idcode:08x}")
        gate = self._sample_int("tb_smc_jtag2axi_security_disable") & 1
        if gate != 0:
            raise AssertionError(f"SMC J2A still gated after TCK sync: security_disable={gate}")
        self.s1_ok = True
        sb.expect_eq("CHK-FILTER-EDGE-GATE-OPEN", gate, 0, evidence="CHK-FILTER-EDGE-GATE-OPEN")

        master = await make_smu_axi_master(dut, dut.clk_smu_i, smc_primary_reset(dut))

        # Live control: under a window that covers both probe pages the probes answer OKAY, so
        # their DECERR under the edge window is the filter's refusal.
        await program_inbound0_window(jtag, below, above, scoreboard=sb, tag="EDGE_WIDE")
        _, resp_lo_ctl = await await_smn_resp(
            master,
            below,
            RESP_OKAY,
            clk=dut.clk_smu_i,
            label=f"CHK-FILTER-EDGE-BELOW-CTRL {below_sym} 0x{below:08x}",
        )
        _, resp_hi_ctl = await await_smn_resp(
            master,
            above,
            RESP_OKAY,
            clk=dut.clk_smu_i,
            label=f"CHK-FILTER-EDGE-ABOVE-CTRL {above_sym} 0x{above:08x}",
        )
        self._log(
            f"CHK-FILTER-EDGE-CTRL below=0x{below:08x} above=0x{above:08x} OKAY under "
            f"[0x{wide_lo:08x},0x{wide_hi:08x}]"
        )
        sb.expect_eq(
            "CHK-FILTER-EDGE-BELOW-CTRL",
            resp_lo_ctl,
            RESP_OKAY,
            evidence="CHK-FILTER-EDGE-BELOW-CTRL",
        )
        sb.expect_eq(
            "CHK-FILTER-EDGE-ABOVE-CTRL",
            resp_hi_ctl,
            RESP_OKAY,
            evidence="CHK-FILTER-EDGE-ABOVE-CTRL",
        )

        await program_inbound0_window(jtag, win_start, win_end, scoreboard=sb, tag="EDGE")

        data_v, resp_v = await await_smn_resp(
            master,
            VERSION_LO,
            RESP_OKAY,
            clk=dut.clk_smu_i,
            label="edge START page VERSION_LO OKAY",
        )
        if (int(data_v) & 0xFFFF_FFFF) != VERSION_LO_RESET:
            raise AssertionError(
                f"edge VERSION_LO data=0x{int(data_v) & 0xFFFF_FFFF:08x} "
                f"want 0x{VERSION_LO_RESET:08x}"
            )
        _, resp_s = await await_smn_resp(
            master,
            SCRATCH_COLD_ADDR,
            RESP_OKAY,
            clk=dut.clk_smu_i,
            label=f"CHK-FILTER-EDGE-SCRATCH below START 0x{win_start:08x}",
        )
        _, resp_e = await await_smn_resp(
            master,
            end_hi,
            RESP_OKAY,
            clk=dut.clk_smu_i,
            label=f"CHK-FILTER-EDGE-END-OKAY {end_hi_sym} 0x{end_hi:08x} above END 0x{win_end:08x}",
        )
        self.s2_ok = True
        self._log(
            f"AXI_FILTER_OKAY edge window=[0x{win_start:08x},0x{win_end:08x}]: "
            f"SCRATCH_COLD 0x{SCRATCH_COLD_ADDR:08x} below START and VERSION_LO OKAY, "
            f"0x{end_hi:08x} above END OKAY"
        )
        sb.expect_eq(
            "CHK-AXI-FILTER-OKAY edge VERSION_LO",
            resp_v,
            RESP_OKAY,
            evidence="AXI_FILTER_OKAY",
        )
        sb.expect_eq(
            "CHK-FILTER-EDGE-SCRATCH", resp_s, RESP_OKAY, evidence="CHK-FILTER-EDGE-SCRATCH"
        )
        sb.expect_eq(
            "CHK-FILTER-EDGE-END-OKAY", resp_e, RESP_OKAY, evidence="CHK-FILTER-EDGE-END-OKAY"
        )

        lo_word, resp_lo = await self._first_resp(master, below, f"edge below {below_sym}")
        hi_word, resp_hi = await self._first_resp(master, above, f"edge above {above_sym}")
        self.s3_ok = True
        self._log(
            f"CHK-FILTER-EDGE-OUT first read below=0x{below:08x} (-1 page) resp={resp_lo} "
            f"data=0x{lo_word:08x} above=0x{above:08x} (+1 page) resp={resp_hi} "
            f"data=0x{hi_word:08x}"
        )
        sb.expect_eq(
            "CHK-FILTER-EDGE-BELOW", resp_lo, RESP_DECERR, evidence="CHK-FILTER-EDGE-BELOW"
        )
        sb.expect_eq(
            "CHK-FILTER-EDGE-ABOVE", resp_hi, RESP_DECERR, evidence="CHK-FILTER-EDGE-ABOVE"
        )

        await program_inbound0_window(jtag, adj_start, win_end, scoreboard=sb, tag="EDGE_ADJ")
        _, resp_adj_ctl = await await_smn_resp(
            master,
            end_hi,
            RESP_OKAY,
            clk=dut.clk_smu_i,
            label=f"CHK-FILTER-EDGE-START-ADJ-CTRL {end_hi_sym} 0x{end_hi:08x}",
        )
        adj_word, resp_adj = await self._first_resp(
            master, VERSION_LO, f"edge one page below START 0x{adj_start:08x}"
        )
        self.s4_ok = True
        self._log(
            f"CHK-FILTER-EDGE-START-ADJ VERSION_LO 0x{VERSION_LO:08x} OKAY under "
            f"[0x{win_start:08x},0x{win_end:08x}] then first read resp={resp_adj} "
            f"data=0x{adj_word:08x} under [0x{adj_start:08x},0x{win_end:08x}] while "
            f"0x{end_hi:08x} reads OKAY"
        )
        sb.expect_eq(
            "CHK-FILTER-EDGE-START-ADJ-CTRL",
            resp_adj_ctl,
            RESP_OKAY,
            evidence="CHK-FILTER-EDGE-START-ADJ-CTRL",
        )
        sb.expect_eq(
            "CHK-FILTER-EDGE-START-ADJ", resp_adj, RESP_DECERR, evidence="CHK-FILTER-EDGE-START-ADJ"
        )
