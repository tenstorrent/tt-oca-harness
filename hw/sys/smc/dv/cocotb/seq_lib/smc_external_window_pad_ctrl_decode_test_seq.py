# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""External-window control apertures route to the adopter AXI-Lite port.

The SMC map places control blocks in the supplementary region of the adopter
external window and 67 per-pad control blocks at a fixed stride in the
mandatory region. Their addresses come from the generated SMC map
(``smc_addr.h``).

The adopter implementation of these blocks is out of this repository, so
nothing behind the window is specified here and nothing behind it is credited.
What the SMC side owns, and what is proven here, is the decode into the window:
every access must drive ``smc_external_req_o`` (sampled as
``tb_axil_external_active`` on every ``clk_smc_i`` edge while the access is in
flight) and complete with DECERR rather than wedging or being answered by some
other block. ``memmap.adoc`` (AXI-Lite External Window) gives that response:
the reference integration "terminates unclaimed accesses in the window with a
DECERR response". It gives no read data for it, so the data of each read is
logged and not compared. The per-pad stride is taken from the header and
checked against the spec's 0x20 before the first and last instance are probed.
"""

from __future__ import annotations

import cocotb

from .smc_addr_map import external_gpio_ctrl_addr, external_gpio_ctrl_indices, smc_addr
from .smc_decode_probe_utils import AXI_RESP_DECERR, SmcDecodeProbeSeq

# memmap.adoc: "Per-Pad GPIO Control | BASE + ... + (N x 0x20) | 67 instances".
SPEC_PER_PAD_STRIDE = 0x20
SPEC_PER_PAD_INSTANCES = 67

_CONTROL_BLOCKS = (
    ("controller-wrap-decode", "CONTROLLER_WRAP"),
    ("gpio-extra-intf-decode", "GPIO_EXTRA_INTF"),
    ("gpio-extra-ctrl-decode", "GPIO_EXTRA_CTRL"),
)

EXPECTED_ACCESSES = len(_CONTROL_BLOCKS) + 4


def _ext(block: str) -> int:
    return smc_addr(f"SMC_TOP_SMC_EXTERNAL_SUPPLEMENTARY_{block}_BASE_ADDR")


class smc_external_window_pad_ctrl_decode_test_seq(SmcDecodeProbeSeq):
    """Route three supplementary control blocks and per-pad instances 0, 1 and 66."""

    def __init__(self, name: str = "smc_external_window_pad_ctrl_decode_test_seq") -> None:
        super().__init__(name)
        self.hits: dict[str, int] = {}
        self.write_resp: int | None = None
        self.refused_rdata: dict[str, int] = {}

    async def _probe(self, cell: str, label: str, addr: int) -> None:
        rdata, hits = await self.read_external_routed(label, addr, decerr=True)
        self.refused_rdata[label] = rdata
        self.hits[label] = hits
        self.close_cell(
            cell,
            f"0x{addr:08x} was presented on smc_external_req_o as a read request for {hits} "
            f"clk_smc_i cycle(s) and was answered DECERR",
        )

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        idxs = external_gpio_ctrl_indices()
        # The SEP_IN monitor flags any DECERR it was not told to expect. Every
        # address this leaf touches is answered by the adopter window's
        # terminator, so all of them are intended error-slave probes.
        self.env.axi_monitor.expected_decerr_addrs.update(
            {_ext(symbol) for _cell, symbol in _CONTROL_BLOCKS}
            | {external_gpio_ctrl_addr(i) for i in (idxs[0], idxs[1], idxs[-1])}
        )
        for cell, symbol in _CONTROL_BLOCKS:
            await self._probe(cell, symbol, _ext(symbol))

        assert len(idxs) == SPEC_PER_PAD_INSTANCES and idxs == tuple(
            range(SPEC_PER_PAD_INSTANCES)
        ), (
            f"generated map declares per-pad control instances {idxs[:3]}..{idxs[-1]} "
            f"({len(idxs)}), spec declares {SPEC_PER_PAD_INSTANCES}"
        )
        stride = external_gpio_ctrl_addr(1) - external_gpio_ctrl_addr(0)
        assert stride == SPEC_PER_PAD_STRIDE, (
            f"generated per-pad control stride 0x{stride:x} differs from the spec's "
            f"0x{SPEC_PER_PAD_STRIDE:x}"
        )
        last = idxs[-1]
        assert external_gpio_ctrl_addr(last) == external_gpio_ctrl_addr(0) + last * stride
        # One cell per probed address: the first and last per-pad instances are
        # the same two measurements as the first and last per-pad block, so a
        # second name on either would inflate the printed cell count.
        await self._probe("per-pad-instance-0", "GPIO_CTRL_0_CONTROL", external_gpio_ctrl_addr(0))
        await self._probe("per-pad-stride-0x20", "GPIO_CTRL_1_CONTROL", external_gpio_ctrl_addr(1))
        await self._probe(
            f"per-pad-instance-{last}", f"GPIO_CTRL_{last}_CONTROL", external_gpio_ctrl_addr(last)
        )

        # The write channel of the same terminator: a write into the first
        # per-pad block must reach the port as a write request for that address
        # and be answered DECERR, like the reads.
        pad0 = external_gpio_ctrl_addr(0)
        self.write_resp, wr_hits = await self.write_external_routed(
            "GPIO_CTRL_0_CONTROL_WR", pad0, 0xFFFF_FFFF
        )
        assert self.write_resp == AXI_RESP_DECERR, (
            f"GPIO_CTRL_0_CONTROL_WR @ 0x{pad0:08x}: resp={self.write_resp}, expected DECERR "
            f"for an access nothing in the window claims"
        )
        self.hits["GPIO_CTRL_0_CONTROL_WR"] = wr_hits

        self.assert_all_reachable(EXPECTED_ACCESSES, "EXTERNAL_WINDOW_PAD_CTRL_DECODE")
        self.report_cells("CHK-EXTWIN-PAD-CTRL")
        cocotb.log.info(
            "CHK-EXTERNAL-WINDOW-PAD-CTRL-DECODE: %d control-block and %d per-pad addresses each "
            "reached the adopter external AXI-Lite port as a request carrying that address "
            "(request cycles %s) and completed DECERR, the reference integration's answer for "
            "an unclaimed access in the window; per-pad stride 0x%x, %d instances; a write to "
            "per-pad block 0 reached the port as a write request for that address and was "
            "answered DECERR",
            len(_CONTROL_BLOCKS),
            3,
            sorted(self.hits.values()),
            stride,
            len(idxs),
        )
        cocotb.log.info(
            "OBS-EXTWIN-REFUSED-RDATA: read data returned with DECERR, not compared: %s",
            ", ".join(f"{label}=0x{word:08x}" for label, word in self.refused_rdata.items()),
        )
