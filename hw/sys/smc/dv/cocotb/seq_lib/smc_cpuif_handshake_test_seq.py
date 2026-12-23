# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every PeakRDL register block's AXI-Lite front end, pipelined and skewed.

Each SMC register block is fronted by the same generated AXI-Lite interface. It
keeps up to two transactions in flight, alternates reads and writes, captures AW
and W in separate registers, and holds a response until BREADY or RREADY. Serial
traffic never reaches these three parts of that interface:

* **Several requests outstanding at once.** The in-flight counter increments on
  an accept and decrements on an acknowledge, and serial traffic never has a
  request waiting as the previous one's response goes out. Each block here takes
  an outstanding group of interleaved reads and writes. At SEP_IN at least two
  reads and two writes of the group have to be accepted before the first
  response of their direction. The accept and the acknowledge inside the block
  are not observed.
* **Write data ahead of its address.** `AxiTimingProfile` with `aw_delay` set
  presents W before AW at SEP_IN; `cpu_ctrl` and `zeroer_ctrl` also take the
  opposite skew, AW ahead of W. Every demux in front of a block routes W only
  after it has forwarded that write's AW, so no block registers W alone, and on
  `cpu_ctrl` and `zeroer_ctrl` AW and W arrive together under either skew.
* **A read arriving on a held write.** The front end dispatches a waiting read
  ahead of a waiting write when the last access was a write, so a read that
  reaches the block in the cycle it registers AW and W holds that write for one
  cycle. If the next write's AW is already behind it, AWREADY is seen low. Each
  block takes a pair of writes and a read with the read's arrival swept over
  twelve offsets, and a single write and a read over the same offsets, which
  lines a read accept up with a write's acknowledge. The hold never lasts a
  second cycle, so the next AW has to arrive within one cycle of the previous
  W; behind two or more demux stages, and behind the one-write, one-read
  converter in front of `cpu_ctrl` and `zeroer_ctrl`, it arrives later.
* **Mixed groups against a held response.** Eight writes and a read against a
  held BREADY, and eight reads and a write against a held RREADY, have the
  opposite access issued together with the held group. At SEP_IN a response of
  the held direction has to be seen waiting on the low ready. The opposite
  access has to be answered; whether that comes before the held direction is
  released is not graded, since AXI does not order the two.
* **A response held against a low ready.** `b_ready_delay` and `r_ready_delay`
  hold BREADY and RREADY low on SEP_IN, but the interconnect in front of each
  block buffers responses and keeps the block's own ready high until that
  buffer is full. So each block takes sixteen writes and then sixteen reads
  outstanding against a hold of 128 clocks from the start of the group. At SEP_IN
  a response has to be seen waiting on the low ready, with at least three
  requests of its direction, its own included, accepted before the first
  response is taken. Behind `smc_misc_wrap` and behind the
  straps window the path buffers more than that and the block's ready is never
  seen to drop; those blocks still take the traffic and are still held to the
  same checks, but that row is not claimed for them.

Every access targets one **probe register** per block, and every write carries
back the value that register just read. A probe is chosen so that neither
direction has a side effect: plain read-write fields, where a write of the
value already held changes nothing, or read-only fields, which a write does not
reach. The sequence checks that from the generated contract before it issues
anything -- no field of a probe may carry a read action, a modified-write
action or write-only access -- so a regenerated map cannot turn a probe into a
trigger unnoticed.

The claim for each block is the one a pipelined, skewed, backpressured manager
is owed: every read in every group returns the value the block held, every
write is answered, and the register holds that value at the end. A front end
that leaves an access unanswered, returns another word or changes the register
fails. All accesses to a probe carry the one value it holds, so a write that is
answered but never reaches the register, or two reads answered in each other's
place, looks the same as the right behavior and is not claimed here;
`smc_cpuif_handshake_instances_test` writes distinct values on the families whose
registers allow it. The shapes are measured at SEP_IN, so a group
that reached the port serially, unskewed or against a high ready fails.

Three blocks need their own handling, and the card records each:

* `straps` sits in the mandatory region of the adopter external window,
  and `straps.rdl` makes it `sw = r`, so it is a read-only probe reached by
  address.
* `uart_16550_dl` shares its address window with the main UART registers and
  is only decoded while `LCR.DLAB` is set, so its leg sets DLAB, probes `DLL`,
  and restores `LCR`.
* `uart_16550_main_wo` has no read side of its own -- reads at its addresses
  are the main block's `RBR` and `IIR` -- so it takes writes only, of `FCR = 0`,
  which at reset changes nothing; `IIR.FIFOS_ENABLED` is read afterwards to show
  the FIFOs were never turned on. Its read-side accept rows are not reachable
  from this port and are not claimed.
"""

from __future__ import annotations

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiGroupItem, SmcSysAxiItem, SmcSysAxiOp
from ocah_axi_vip import AxiTimingProfile

from .smc_addr_map import smc_addr
from .smc_axi_port_response_recorder import SmcRawRStallWatch
from .smc_cpuif_handshake_instances_test_seq import Ev, SepInMonitor
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_log_engine_utils import (
    DLL_OFFSET,
    FCR_OFFSET,
    IIR_FIFOS_ENABLED,
    LCR_DLAB,
    uart_base,
    uart_reg,
)
from .smc_rdl_regmap import rdl_contract

# One probe per block: the register every access in that block's legs targets.
# Each is a plain read-write or read-only register with no side effect in
# either direction; `_check_probe` holds that against the generated contract.
_PROBES: tuple[tuple[str, str], ...] = (
    ("chip_config", "smc_misc_wrap/chip_config/VERSION_LO"),
    ("ndm_reset", "smc_misc_wrap/ndm_reset/NDMRESET_CLUSTER_COUNT"),
    ("scratch", "smc_misc_wrap/scratch_cold/SCRATCH[0]"),
    ("gpio_intf", "gpio_intf_wrap/gpio_intf/ACCESS_FILTER"),
    ("avsbus_controller", "smc_avsbus_controller/AVS_CFG_0"),
    ("i2c", "smc_i2c_wrap/i2c/HOST_FIFO_CONFIG"),
    ("i2c_ctrl", "smc_i2c_wrap/i2c_ctrl_regs/I2C_CTRL[0]"),
    ("uart_log_engine_ctrl", "smc_uart_wrap/uart_log_engine_wrap/uart_log_engine_ctrl/CTRL"),
    ("uart_16550_main", "smc_uart_wrap/uart_log_engine_wrap/uart/SCR"),
    ("log_engine", "smc_uart_wrap/uart_log_engine_wrap/log_engine/LOG_REGION_SIZE"),
    ("telemetry_receiver", "smc_telemetry_receiver_wrap/telemetry_receiver/INTR_ENABLE"),
    ("system_timer_octs", "smc_system_timer_octs/TIMER_PRESET_LO"),
    ("dfx_ctrl_status", "dfx_ctrl/DEBUG_BUS_MUX"),
    ("smc_base_config", "smc_base_config/HANG_DET_SYS_AXI_TIMEOUT_THRESHOLD"),
    ("alias_remap", "smc_alias_remap_wrap/alias_remap/REGION/region_start"),
    ("output_remap", "smc_mmode_remap_wrap/output_remap/REGION/region_attrs"),
    ("filter_ctrl", "smc_outbound_filter_ctrl_wrap/filter_ctrl/START_ADDR"),
    ("zeroer_ctrl", "zeroer_ctrl/DEST_ADDR"),
    ("cpu_ctrl", "smc_cpu_ctrl/SCRATCH[15]"),
    ("reset_unit", "smc_reset_unit/SS_CONFIG"),
    ("efuse_interface_ctrl", "smc_efuse_wrap/efuse_interface_ctrl/EFUSE_READ_REQ_TIMEOUT"),
)

# The two blocks behind the AXI-to-AXI-Lite converter, which also take AW ahead of W.
_AW_FIRST_BLOCKS = frozenset({"cpu_ctrl", "zeroer_ctrl"})

# Cycles each profiled channel is held back. Enough for the front end to
# register the leading channel before the trailing one arrives, and for the
# response to sit on a low ready for several cycles. The ready hold runs from the
# start of the group, not from each response, so it has to outlast the path to the
# slowest block: a single access to the UART takes up to about 70 clocks.
_SKEW = 4
_READY_HOLD = 128
# Responses queued behind a held ready. The block keeps two in flight and the
# interconnect in front of it buffers more, so a shallow group is absorbed
# before the block's own ready ever drops; this is deep enough to fill both.
_BP_DEPTH = 16

# Read-arrival offsets swept against a pair of writes (and a single write). The
# block holds a write it has registered for one cycle when a read reaches it at
# the same time and the last access was a write; the next write's AW then finds
# AWREADY low. Which offset lines the read up with that cycle depends on the
# path in front of each block, so every block takes the whole range.
_INTERLEAVE_OFFSETS = range(12)
# Mixed groups against a held response: the opposite access is issued together
# with the held group.
_MIXED_DEPTH = 8

# Reads and writes in the outstanding group. Interleaved and more than two
# deep, so the front end has one waiting on each side as it acknowledges.
_GROUP_PAIRS = 3

# Requests of one direction that must be accepted at SEP_IN before that
# direction's first response: two in the pipelined group, and in the ready-hold
# groups three, one more than the two transactions a block keeps in flight. The
# count includes the request whose response is waiting.
_MIN_PIPELINED = 2
_MIN_ACCEPTED_IN_HOLD = 3


def accepted_before_response(evs: list[Ev], req: str, rsps: tuple[str, ...]) -> int:
    """How many `req` handshakes land before the first handshake of any of `rsps`."""
    answers = [e.cycle for e in evs if e.kind in rsps]
    assert answers, f"no {'/'.join(rsps)} handshake on SEP_IN in the group"
    return sum(1 for e in evs if e.kind == req and e.cycle < min(answers))


def _item(
    label: str,
    op: SmcSysAxiOp,
    addr: int,
    width: int,
    *,
    wdata: int = 0,
    expected: int | None = None,
) -> SmcSysAxiItem:
    item = SmcSysAxiItem(f"{op.value}_{label}")
    item.op = op
    item.addr = addr
    item.length = width
    item.wdata = wdata
    item.expected = expected
    return item


class smc_cpuif_handshake_test_seq(SmcCsrSeq):
    """Pipeline, skew and backpressure every register block's front end."""

    def __init__(self, name: str = "smc_cpuif_handshake_test_seq") -> None:
        super().__init__(name)
        self.blocks = 0
        self.groups = 0
        self.mon: SepInMonitor | None = None
        self.r_watch: SmcRawRStallWatch | None = None
        # The smallest value any block measured, per shape.
        self.least: dict[str, int] = {}

    # -- primitives ------------------------------------------------------

    @staticmethod
    def _check_probe(block: str, path: str) -> tuple[int, int]:
        # Instance 0 of every block. Several blocks are instantiated more than
        # once and have no unindexed address symbol, so the contract and the
        # instance-0 address both come from the declaration path; the sweeps that
        # drive these blocks already hold that instance against the indexed map.
        reg = rdl_contract(path)
        for field in reg.fields:
            assert not field.read_action, (
                f"{block}: the probe {path} has field {field.name} with read action "
                f"{field.read_action}, so reading it changes state"
            )
            assert not field.modified_write, (
                f"{block}: the probe {path} has field {field.name} with modified-write "
                f"{field.modified_write}, so writing back its value is not a no-op"
            )
            assert field.access != "write-only", (
                f"{block}: the probe {path} has write-only field {field.name}, which a "
                f"read cannot return"
            )
        return reg.addr, reg.width_bytes

    async def _group(self, name: str, items: list[SmcSysAxiItem], timing=None) -> list[Ev]:
        """Drive `items` outstanding together; return the SEP_IN records of the group."""
        assert self.mon is not None
        mark = self.mon.mark()
        group = SmcSysAxiGroupItem(name, items, timing=timing)
        await self.start_item(group)
        await self.finish_item(group)
        self.accesses += len(items)
        self.groups += 1
        return self.mon.since(mark)

    def _floor(self, name: str, shape: str, value: int, floor: int, what: str) -> None:
        assert value >= floor, f"{name}: {value} {what} at SEP_IN, at least {floor} required"
        self.least[shape] = min(value, self.least.get(shape, value))

    def _check_skew(self, name: str, evs: list[Ev], lead: str, trail: str) -> None:
        """`lead` VALID rose at least _SKEW clocks ahead of `trail` VALID."""
        first = {k: [e.cycle for e in evs if e.kind == f"{k}start"] for k in (lead, trail)}
        assert all(len(v) == 1 for v in first.values()), (
            f"{name}: SEP_IN VALID rises {first}, one of each expected"
        )
        self._floor(
            name,
            f"{lead}_first",
            first[trail][0] - first[lead][0],
            _SKEW,
            f"clocks from {lead.upper()}VALID to {trail.upper()}VALID",
        )

    async def _legs(self, block: str, addr: int, width: int, *, reads: bool = True) -> None:
        """The three shapes on one probe, every write carrying back what it held."""
        held = await self.csr_read(f"{block}_HELD", addr, length=width) if reads else 0

        def rd(tag: str) -> SmcSysAxiItem:
            return _item(f"{block}_{tag}", SmcSysAxiOp.READ, addr, width, expected=held)

        def wr(tag: str) -> SmcSysAxiItem:
            return _item(f"{block}_{tag}", SmcSysAxiOp.WRITE, addr, width, wdata=held)

        pipelined: list[SmcSysAxiItem] = []
        for index in range(_GROUP_PAIRS):
            if reads:
                pipelined.append(rd(f"pipe_rd{index}"))
            pipelined.append(wr(f"pipe_wr{index}"))
        evs = await self._group(f"{block}_pipelined", pipelined)
        for req, rsp in (("aw", "b"),) + ((("ar", "r"),) if reads else ()):
            self._floor(
                f"{block}_pipelined",
                f"pipe_{req}",
                accepted_before_response(evs, req, (rsp,)),
                _MIN_PIPELINED,
                f"{req.upper()} accepted before the first {rsp.upper()}",
            )

        name = f"{block}_w_first"
        evs = await self._group(name, [wr("w_first")], AxiTimingProfile(aw_delay=_SKEW))
        self._check_skew(name, evs, "w", "aw")
        if block in _AW_FIRST_BLOCKS:
            name = f"{block}_aw_first"
            evs = await self._group(name, [wr("aw_first")], AxiTimingProfile(w_delay=_SKEW))
            self._check_skew(name, evs, "aw", "w")

        name = f"{block}_bready_hold"
        evs = await self._group(
            name,
            [wr(f"bp_wr{index}") for index in range(_BP_DEPTH)],
            AxiTimingProfile(b_ready_delay=_READY_HOLD),
        )
        held_b = sum(1 for e in evs if e.kind == "bheld")
        self._floor(name, "b_held", held_b, 1, "clocks with BVALID high and BREADY low")
        self._floor(
            name,
            "b_accepted",
            accepted_before_response(evs, "aw", ("b",)),
            _MIN_ACCEPTED_IN_HOLD,
            "AW accepted before the first B",
        )
        if reads:
            assert self.r_watch is not None
            name = f"{block}_rready_hold"
            before = self.r_watch.stalls["r"]
            evs = await self._group(
                name,
                [rd(f"bp_rd{index}") for index in range(_BP_DEPTH)],
                AxiTimingProfile(r_ready_delay=_READY_HOLD),
            )
            self._floor(
                name,
                "r_held",
                self.r_watch.stalls["r"] - before,
                1,
                "clocks with an R beat waiting on RREADY",
            )
            self._floor(
                name,
                "r_accepted",
                accepted_before_response(evs, "ar", ("r",)),
                _MIN_ACCEPTED_IN_HOLD,
                "AR accepted before the first R",
            )

        if reads:
            for offset in _INTERLEAVE_OFFSETS:
                await self._group(
                    f"{block}_wwr{offset}",
                    [wr(f"il_wr{offset}a"), wr(f"il_wr{offset}b"), rd(f"il_rd{offset}")],
                    AxiTimingProfile(ar_delay=offset),
                )
                await self._group(
                    f"{block}_wr{offset}",
                    [wr(f"ack_wr{offset}"), rd(f"ack_rd{offset}")],
                    AxiTimingProfile(ar_delay=offset),
                )
            name = f"{block}_mixed_bready_hold"
            evs = await self._group(
                name,
                [wr(f"mx_wr{index}") for index in range(_MIXED_DEPTH)] + [rd("mx_rd")],
                AxiTimingProfile(b_ready_delay=_READY_HOLD),
            )
            held_b = sum(1 for e in evs if e.kind == "bheld")
            self._floor(name, "mix_b_held", held_b, 1, "clocks with BVALID high and BREADY low")
            name = f"{block}_mixed_rready_hold"
            before = self.r_watch.stalls["r"]
            await self._group(
                name,
                [rd(f"mx_rd{index}") for index in range(_MIXED_DEPTH)] + [wr("mx_wr")],
                AxiTimingProfile(r_ready_delay=_READY_HOLD),
            )
            self._floor(
                name,
                "mix_r_held",
                self.r_watch.stalls["r"] - before,
                1,
                "clocks with an R beat waiting on RREADY",
            )

        if reads:
            after = await self.csr_read(f"{block}_AFTER", addr, length=width, expected=held)
            assert after == held, (
                f"{block}: the probe read 0x{held:x} before its legs and 0x{after:x} after; "
                f"every write carried back the value it held, so nothing may have moved"
            )
        self.blocks += 1

    # -- the special blocks ----------------------------------------------

    async def _straps_legs(self) -> None:
        addr = smc_addr("SMC_TOP_SMC_EXTERNAL_MANDATORY_STRAPS_STRAPS_LO_BASE_ADDR")
        await self._legs("straps", addr, 4)

    async def _uart_dl_legs(self) -> None:
        lcr = uart_reg(0, "LCR")
        saved = await self.csr_read("UART_LCR_SAVED", lcr)
        await self.csr_write("UART_LCR_DLAB", lcr, saved | LCR_DLAB)
        # LCR.DLAB is sw=rw (uart_16550_main.rdl) and uart_16550_dl.rdl holds "the
        # registers accessible only when `LCR.DLAB = 1`": without the bit the legs
        # below run on RBR/THR at the same offset and compare the same way.
        await self.csr_read("UART_LCR_DLAB_RB", lcr, expected=saved | LCR_DLAB)
        await self._legs("uart_16550_dl", uart_base(0) + DLL_OFFSET, 4)
        await self.csr_write("UART_LCR_RESTORE", lcr, saved)
        await self.csr_read("UART_LCR_RESTORE_RB", lcr, expected=saved)

    async def _uart_main_wo_legs(self) -> None:
        # FCR = 0 is the reset of every FCR field, so each write changes nothing.
        await self._legs("uart_16550_main_wo", uart_base(0) + FCR_OFFSET, 4, reads=False)
        iir = await self.csr_read("UART_IIR_AFTER_WO", uart_reg(0, "IIR"))
        assert iir & IIR_FIFOS_ENABLED == 0, (
            f"IIR reads 0x{iir:x} with FIFOS_ENABLED set after writes of FCR = 0; every "
            f"one of them carried the reset value, so the FIFOs may not have turned on"
        )

    # -- body ------------------------------------------------------------

    async def body(self) -> None:
        await self.wait_fuse_sense_done()

        probes = [(block, *self._check_probe(block, path)) for block, path in _PROBES]
        assert len({addr for _b, addr, _w in probes}) == len(probes), (
            "two probes resolve to the same address"
        )

        self.mon = SepInMonitor(cocotb.top)
        self.r_watch = SmcRawRStallWatch(cocotb.top, "s_axi", "tb_sep_axi_r_raw_valid")
        watchers = [cocotb.start_soon(w.run()) for w in (self.mon, self.r_watch)]
        try:
            for block, addr, width in probes:
                await self._legs(block, addr, width)
            await self._straps_legs()
            await self._uart_dl_legs()
            await self._uart_main_wo_legs()
        finally:
            for task in watchers:
                task.cancel()

        expected_blocks = len(_PROBES) + 3
        assert self.blocks == expected_blocks, f"{self.blocks} of {expected_blocks} blocks driven"
        sb = getattr(getattr(self, "env", None), "scoreboard", None)
        assert sb is not None, "no scoreboard on this sequence's env"
        assert sb.sys_axi_checks_seen >= self.accesses, (
            f"the scoreboard checked only {sb.sys_axi_checks_seen} SEP_IN AXI item(s) but "
            f"this sequence issued {self.accesses}, so the traffic never reached it"
        )

        cocotb.log.info(
            "CHK-CPUIF-PIPELINED: %d register blocks each took an outstanding group on a "
            "side-effect-free probe, of interleaved reads and writes on every block with a "
            "read side and of writes on uart_16550_main_wo; at SEP_IN at least %d AR were "
            "accepted before the first R of every group with reads and at least %d AW before "
            "the first B of every group, and every read in every group returned the value the block held",
            self.blocks,
            self.least["pipe_ar"],
            self.least["pipe_aw"],
        )
        cocotb.log.info(
            "CHK-CPUIF-WRITE-SKEW: every block took a write with WVALID at SEP_IN at least "
            "%d clocks ahead of AWVALID, and cpu_ctrl and zeroer_ctrl also one with AWVALID "
            "at least %d clocks ahead of WVALID; each was answered, and the probe of every "
            "block with a read side read the same value before and after",
            self.least["w_first"],
            self.least["aw_first"],
        )
        cocotb.log.info(
            "CHK-CPUIF-READY-BACKPRESSURE: every block answered %d outstanding writes "
            "with BREADY held low and, where it has a read side, %d outstanding reads with "
            "RREADY held low, %d clocks from the start of the group; on every block a B "
            "waited at least %d clocks with at least %d AW accepted before the first B was "
            "taken, and on every block with a read side an R at least %d clocks with at least "
            "%d AR before the first R; in the mixed groups of those blocks a B waited "
            "at least %d clocks and an R at least %d; every read returned the held value, and "
            "the probe of every block with a read side read the same value before and after all "
            "three shapes",
            _BP_DEPTH,
            _BP_DEPTH,
            _READY_HOLD,
            self.least["b_held"],
            self.least["b_accepted"],
            self.least["r_held"],
            self.least["r_accepted"],
            self.least["mix_b_held"],
            self.least["mix_r_held"],
        )
