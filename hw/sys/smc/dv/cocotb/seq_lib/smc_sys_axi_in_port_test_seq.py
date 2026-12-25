# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""sys_axi_in carries a read and a write to a local register once an inbound entry admits it.

``port_table.adoc`` declares ``sys_axi_in_req_i`` as the system AXI input
(56-bit address, 64-bit data, 6-bit ID, 12-bit user) into the input fabric,
and ``fabric.adoc`` (Inbound Filtering) makes the inbound filter the gate an
external transaction must pass. Inbound entry 0 is programmed over SEP_IN to
admit every address (the same pass-all recipe the output-fabric tests use),
then the SYS_IN port reads a register with a non-zero generated reset and
writes a scratch word that is read back over both ports, so the same storage
is shown reachable from the system port and from SEP_IN. The entry is restored
to its generated reset afterwards.

The write and read channels of the port are then driven together. The AXI
Traffic Filter specification (``hw/ip/axi_filter/doc/index.adoc``, Match, Then
Permit) decodes writes and reads independently, the AW and AR channels each
running the full decode against their own request and consulting
``write_allowed`` for AW and ``read_allowed`` for AR; ``fabric.adoc`` (Filtering
and Protection) blocks inbound traffic that matches no entry. Entry 0 is
programmed with both permission bits set, so a write and a read accepted on
``sys_axi_*`` in the same cycle must both complete OKAY. Four interleaved passes
go out as one outstanding group; the port watcher counts the cycles in which the
AW and AR handshakes complete together, every member must answer OKAY, SEP_IN
reads back the write targets and each read carries the value SEP_IN seeded, so a
filter that blocked one direction while the other was in flight, or crossed the
two decisions, fails on the response and on the data.

Before entry 0 is programmed, SEP_IN reads the configuration word of all
sixteen inbound entries and each must have ``entry_enabled`` 0. The Programmer's
Guide (``doc/programmer/src/sep-smc-common.adoc``, "SEP & SMC AXI Filter
Instances") lists unmatched SMC inbound traffic as blocked with no bypass, and
the filter specification (Blocked Transactions) terminates a blocked
transaction with ``DECERR``, so a SYS_IN read issued in that state must answer
``DECERR``. The read back of the entries comes first because ``fabric.adoc``
leaves the default filter configuration to the chiplet type. No inbound port is
tied off in this bench (SEP_IN, SYS_IN and JTAG all carry agents), so this
bench produces no "unused port tied idle" evidence.

Before the filter is restored, SYS_IN writes each read-only register of inbound
mailbox 0 (``READ_DATA``, ``STATUS``, ``ERROR_FLAGS``, ``IRQP``; ``R`` in the
``axil_mailbox`` register map). The mailbox interface specification answers
such a write with ``SLVERR`` and ignores it, so each write must answer
``SLVERR`` and SEP_IN must read ``STATUS`` and ``IRQP`` unchanged afterwards.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiGroupItem, SmcSysAxiItem, SmcSysAxiOp
from ocah_axi_vip import AxiTimingProfile

from ._one_shot import _OneShot
from .smc_addr_map import smc_addr, smc_indexed_addr
from .smc_axi_port_watch import SmcAxiPortWatch
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_filter_lock_window_test_seq import ENTRY_ENABLED
from .smc_jtag_axi_shape_test_seq import (
    ARPROT_PRIV,
    AWPROT_PRIV,
    FILTER_LOCK,
    FILTER_RESET,
    GPIO0_FILTER,
    PROT_UNPRIV,
)
from .smc_mailbox_data_error_test_seq import (
    CLOCK_GATE_CONTROL,
    INBOUND_ERROR_FLAGS,
    INBOUND_READ_DATA,
    INBOUND_STATUS,
    MAILBOX_CG_EN,
)
from .smc_output_fabric_vip_utils import (
    INBOUND0_END,
    INBOUND0_FILTER_CONFIG,
    INBOUND0_START,
    PASS_ALL_CONFIG,
)

_SMC_REG_PY = Path(__file__).resolve().parents[3] / "regs" / "gen" / "py"
if str(_SMC_REG_PY) not in sys.path:
    sys.path.insert(0, str(_SMC_REG_PY))

from smc_reg import (  # noqa: E402
    CHIP_CONFIG_VERSION_LO_REG_DEFAULT,
    FILTER_CTRL_END_ADDR_REG_DEFAULT,
    FILTER_CTRL_FILTER_CONFIG_REG_DEFAULT,
    FILTER_CTRL_START_ADDR_REG_DEFAULT,
)


def scratch_cold(index: int) -> int:
    return smc_indexed_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR", index)


VERSION_LO = smc_addr("SMC_TOP_SMC_MISC_WRAP_CHIP_CONFIG_VERSION_LO_BASE_ADDR")
SCRATCH_COLD_0 = scratch_cold(0)
INBOUND_ENTRIES = smc_addr("SMC_TOP_SMC_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_FILTER_CONFIG_NUM")
INBOUND_PASS_ALL_END = 0x00FF_FFFF_FFFF_FFFF
SCRATCH_PATTERN = 0x5A5A_C0DE
AXI_RESP_DECERR = 3
# Multi-beat INCR bursts into the SPM, above the window other hosted
# sequences use; a 2-beat and a 16-beat burst of full-width beats.
BURST_BASE = smc_addr("SMC_TOP_SPM_MEMORY_BASE_ADDR") + 0x3_2000
BURST_BYTES = 8
SHORT_BURST_BEATS = 2
LONG_BURST_BEATS = 16


def burst_beat(index: int) -> int:
    return 0x5B5B_0000_0000_0000 | (index << 32) | (0xFFFF_FFFF ^ index)


def burst_payload(beats: int) -> int:
    return sum(burst_beat(i) << (64 * i) for i in range(beats))


# Last page of the unmapped gap below mmode_region, which the fabric error
# slave answers with DECERR (the error-depth test proves this over SEP_IN).
UNIMPLEMENTED_ADDR = smc_addr("SMC_TOP_MMODE_REGION_BASE_ADDR") - 0x1000
# Backpressure phase: three passes over the eight scratch registers in one
# outstanding write group and one outstanding read group, while the manager
# holds BREADY and RREADY low for this many cycles. Three passes are enough
# outstanding addresses for the fabric to hold AWREADY and ARREADY low.
BACKPRESSURE_COUNT = 8
BACKPRESSURE_PASSES = 3
READY_HOLD_CYCLES = 64
AXI_RESP_SLVERR = 2


INBOUND_IRQP = smc_addr("SMC_TOP_SMC_MAILBOX_INBOUND_MAILBOX_0_IRQP_BASE_ADDR")
# Read-only registers of inbound mailbox 0 that a write must leave untouched.
MAILBOX_RO_REGS = (
    ("READ_DATA", INBOUND_READ_DATA),
    ("STATUS", INBOUND_STATUS),
    ("ERROR_FLAGS", INBOUND_ERROR_FLAGS),
    ("IRQP", INBOUND_IRQP),
)
MAILBOX_RO_WDATA = 0xA5A5_A5A5_A5A5_A5A5
# Mailbox clock read, enable and readback, STATUS and IRQP before and after
# the writes, clock restore and readback.
SLVERR_RO_SEP_ACCESSES = 9
SLVERR_RO_FENCE = ("EXISTING-LEGS", "PRE-READ", "SYSIN-RO-WRITES", "POST-READ", "FILTER-RESTORE")


def backpressure_pattern(index: int, write_pass: int = BACKPRESSURE_PASSES - 1) -> int:
    return 0xBAC0_0000 | (write_pass << 16) | (index << 8) | (0xFF ^ index)


_RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR", None: "none"}

# Concurrent-direction phase: two registers written and two read per pass.
DUPLEX_WRITE_INDICES = (2, 3)
DUPLEX_READ_INDICES = (4, 5)
DUPLEX_PASSES = 4


def duplex_seed(index: int) -> int:
    """Word SEP_IN parks in a read source before the concurrent phase."""
    return 0x5EED_0000 | (index << 8) | index


def duplex_pattern(index: int, pass_index: int = DUPLEX_PASSES - 1) -> int:
    """Word the SYS_IN write of one pass carries into a write target."""
    return 0x0DD0_0000 | (pass_index << 16) | (index << 8) | (0xFF ^ index)


# SEP_IN accesses: one configuration read per inbound entry, 3 admit writes +
# config readback, scratch readback, scratch restore + readback, 2 duplex
# seeds, 2 duplex readbacks, 4 duplex restores,
# 3 restore writes + config readback, filter arm, two filter readbacks and
# its restore, mailbox clock read, enable and readback, restore and readback,
# 8 scratch restores after the backpressure groups, and the read-only mailbox
# leg.
EXPECTED_SEP_ACCESSES = INBOUND_ENTRIES + 36 + SLVERR_RO_SEP_ACCESSES
# SYS_IN accesses the scoreboard must have completed: pre-admit read,
# VERSION_LO read, scratch write, scratch read, the concurrent group, two
# burst writes with their two burst reads, the unimplemented-region read and
# write, the refused filter write and read, the empty-mailbox read, the
# backpressure groups, and the read-only mailbox writes.
EXPECTED_SYS_IN_ACCESSES = (
    4
    + DUPLEX_PASSES * (len(DUPLEX_WRITE_INDICES) + len(DUPLEX_READ_INDICES))
    + 9
    + 2 * BACKPRESSURE_PASSES * BACKPRESSURE_COUNT
    + len(MAILBOX_RO_REGS)
)


class _DuplexWatch:
    """Counts the cycles sys_axi_in accepted a write address and a read address at once.

    A cycle counts only when ``AWVALID``, ``AWREADY``, ``ARVALID`` and
    ``ARREADY`` of the port all sample 1; an unresolvable value does not count.
    """

    _HANDSHAKE = ("sys_axi_awvalid", "sys_axi_awready", "sys_axi_arvalid", "sys_axi_arready")

    def __init__(self, dut) -> None:
        self.dut = dut
        self.stop = False
        self.duplex_accepted = 0

    def _high(self, name: str) -> bool:
        value = getattr(self.dut, name).value
        return value.is_resolvable and int(value) == 1

    async def run(self) -> None:
        while not self.stop:
            await RisingEdge(self.dut.clk_smc_i)
            await ReadOnly()
            if all(self._high(name) for name in self._HANDSHAKE):
                self.duplex_accepted += 1


class smc_sys_axi_in_port_test_seq(SmcCsrSeq):
    """Admit through inbound entry 0, then read and write over sys_axi_in."""

    def __init__(self, name: str = "smc_sys_axi_in_port_test_seq") -> None:
        super().__init__(name)
        self.pre_admit_resp: int | None = None
        self.sys_read_word: int | None = None
        self.sys_scratch_word: int | None = None
        self.duplex_accepted: int | None = None
        self.unimplemented_resp: int | None = None
        self.unimplemented_write_resp: int | None = None
        self.denied_write_resp: int | None = None
        self.empty_mailbox_resp: int | None = None
        self.stalls: dict[str, int] | None = None
        self.ro_write_resps: dict[str, int | None] = {}
        self.fence: list[tuple[str, int, int]] = []

    def _stamp(self, term: str, count: int) -> None:
        self.fence.append((term, count, int(get_sim_time("ns"))))

    def _sys_in_done(self) -> int:
        return self.env.scoreboard.axi_accesses_by_bus.get("SYS_IN AXI", 0)

    async def _mailbox_ro_slverr(self) -> None:
        """SYS_IN writes to the read-only mailbox registers answer SLVERR and are ignored."""
        clock_gate = await self.csr_read("RO_CLOCK_GATE_CONTROL", CLOCK_GATE_CONTROL, length=8)
        await self.csr_write(
            "RO_CLOCK_GATE_CONTROL_ENABLE_MAILBOX",
            CLOCK_GATE_CONTROL,
            clock_gate | MAILBOX_CG_EN,
            length=8,
        )
        await self.csr_read(
            "RO_CLOCK_GATE_CONTROL_ENABLED",
            CLOCK_GATE_CONTROL,
            expected=clock_gate | MAILBOX_CG_EN,
            length=8,
        )

        start = self.accesses
        pre_status = await self.csr_read("RO_PRE_STATUS", INBOUND_STATUS, length=8)
        pre_irqp = await self.csr_read("RO_PRE_IRQP", INBOUND_IRQP, length=8)
        self._stamp("PRE-READ", self.accesses - start)

        start = self._sys_in_done()
        for name, addr in MAILBOX_RO_REGS:
            item = await self._sys_in(
                f"RO_WR_{name}",
                SmcSysAxiOp.WRITE,
                addr,
                wdata=MAILBOX_RO_WDATA,
                length=8,
                allow_error=True,
            )
            self.ro_write_resps[name] = item.resp_code
        self._stamp("SYSIN-RO-WRITES", self._sys_in_done() - start)
        wrong = {
            name: _RESP_NAME.get(resp, resp)
            for name, resp in self.ro_write_resps.items()
            if resp != AXI_RESP_SLVERR
        }
        assert not wrong, (
            f"sys_axi_in writes to read-only inbound mailbox 0 registers answered {wrong}, "
            f"expected SLVERR"
        )

        start = self.accesses
        post_status = await self.csr_read(
            "RO_POST_STATUS", INBOUND_STATUS, expected=pre_status, length=8
        )
        post_irqp = await self.csr_read("RO_POST_IRQP", INBOUND_IRQP, expected=pre_irqp, length=8)
        self._stamp("POST-READ", self.accesses - start)
        assert post_status == pre_status and post_irqp == pre_irqp, (
            f"ignored sys_axi_in writes changed inbound mailbox 0: STATUS 0x{pre_status:x} -> "
            f"0x{post_status:x}, IRQP 0x{pre_irqp:x} -> 0x{post_irqp:x}"
        )

        await self.csr_write(
            "RO_CLOCK_GATE_CONTROL_RESTORE", CLOCK_GATE_CONTROL, clock_gate, length=8
        )
        await self.csr_read(
            "RO_CLOCK_GATE_CONTROL_RESTORED", CLOCK_GATE_CONTROL, expected=clock_gate, length=8
        )
        cocotb.log.info(
            "CHK-SYS-AXI-IN-SLVERR-RO: READ_DATA/STATUS/ERROR_FLAGS/IRQP BRESP=SLVERR x%d "
            "(%s, wdata 0x%016x); STATUS 0x%x -> 0x%x, IRQP 0x%x -> 0x%x unchanged",
            len(self.ro_write_resps),
            ", ".join(
                f"{name}@0x{addr:08x}={_RESP_NAME.get(self.ro_write_resps[name])}"
                for name, addr in MAILBOX_RO_REGS
            ),
            MAILBOX_RO_WDATA,
            pre_status,
            post_status,
            pre_irqp,
            post_irqp,
        )

    def _nonvac(self) -> None:
        terms = [t for t, _c, _ns in self.fence]
        assert terms == list(SLVERR_RO_FENCE), f"fence terms {terms}, want {SLVERR_RO_FENCE}"
        zero = [t for t, c, _ns in self.fence if c <= 0]
        assert not zero, f"fence terms with zero count {zero}"
        times = [ns for _t, _c, ns in self.fence]
        assert all(b > a for a, b in zip(times, times[1:])), f"fence times not increasing {times}"
        cocotb.log.info(
            "CHK-NONVAC: EXISTING-LEGS < PRE-READ < SYSIN-RO-WRITES < POST-READ < "
            "FILTER-RESTORE (%d terms: %s)",
            len(self.fence),
            ", ".join(f"{t} count={c} t={ns}ns" for t, c, ns in self.fence),
        )

    async def _sys_in(
        self,
        label: str,
        op: SmcSysAxiOp,
        addr: int,
        *,
        wdata: int = 0,
        expected: int | None = None,
        allow_error: bool = False,
        length: int = 4,
        beats: int = 1,
        prot: int = PROT_UNPRIV,
    ) -> SmcSysAxiItem:
        item = SmcSysAxiItem(f"sys_in_{label}")
        item.op = op
        item.addr = addr
        item.length = length
        item.beats = beats
        item.wdata = wdata
        item.expected = expected
        item.allow_error = allow_error
        item.prot = prot
        await _OneShot(item, f"sys_in_{label}_os").start(self.env.sys_in_axi_agent.sequencer)
        return item

    def _duplex_member(
        self, label: str, op: SmcSysAxiOp, addr: int, *, wdata: int = 0, expected: int | None = None
    ) -> SmcSysAxiItem:
        item = SmcSysAxiItem(f"sys_in_{label}")
        item.op = op
        item.addr = addr
        item.length = 4
        item.wdata = wdata
        item.expected = expected
        return item

    async def _duplex_phase(self, watch: "_DuplexWatch") -> None:
        """Drive the SYS_IN write and read channels together through the filter."""
        for index in DUPLEX_READ_INDICES:
            await self.csr_write(f"DUPLEX_SEED_{index}", scratch_cold(index), duplex_seed(index))

        members: list[SmcSysAxiItem] = []
        for pass_index in range(DUPLEX_PASSES):
            for index in DUPLEX_WRITE_INDICES:
                members.append(
                    self._duplex_member(
                        f"DUPLEX_WR{index}_P{pass_index}",
                        SmcSysAxiOp.WRITE,
                        scratch_cold(index),
                        wdata=duplex_pattern(index, pass_index),
                    )
                )
            for index in DUPLEX_READ_INDICES:
                members.append(
                    self._duplex_member(
                        f"DUPLEX_RD{index}_P{pass_index}",
                        SmcSysAxiOp.READ,
                        scratch_cold(index),
                        expected=duplex_seed(index),
                    )
                )
        group = SmcSysAxiGroupItem("sys_in_duplex_group", members)
        await _OneShot(group, "sys_in_duplex_os").start(self.env.sys_in_axi_agent.sequencer)
        refused = {
            m.get_name(): _RESP_NAME.get(m.resp_code, m.resp_code)
            for m in members
            if m.resp_code != 0
        }
        assert not refused, (
            f"entry 0 permits both directions, but concurrent sys_axi_in accesses answered {refused}"
        )

        for index in DUPLEX_WRITE_INDICES:
            await self.csr_read(
                f"DUPLEX_WR{index}_RB", scratch_cold(index), expected=duplex_pattern(index)
            )
        for index in DUPLEX_WRITE_INDICES + DUPLEX_READ_INDICES:
            await self.csr_write(f"DUPLEX_RESTORE_{index}", scratch_cold(index), 0)

        self.duplex_accepted = watch.duplex_accepted
        assert self.duplex_accepted > 0, (
            "sys_axi_in never accepted a write address and a read address in the "
            "same cycle, so the two directions never reached the filter together"
        )

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        watch = _DuplexWatch(cocotb.top)
        watcher = cocotb.start_soon(watch.run())

        # With no inbound entry enabled nothing can match, and unmatched SMC
        # inbound traffic is blocked, which the initiator sees as DECERR.
        for entry in range(INBOUND_ENTRIES):
            config = await self.csr_read(
                f"INBOUND{entry}_CONFIG_IDLE",
                smc_indexed_addr(
                    "SMC_TOP_SMC_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_FILTER_CONFIG_BASE_ADDR",
                    entry,
                ),
                length=8,
            )
            assert not config & ENTRY_ENABLED, (
                f"inbound filter entry {entry} is enabled before the test programs it: 0x{config:x}"
            )
        pre = await self._sys_in(
            "PRE_ADMIT_VERSION_LO", SmcSysAxiOp.READ, VERSION_LO, allow_error=True
        )
        self.pre_admit_resp = pre.resp_code
        assert pre.resp_code == AXI_RESP_DECERR, (
            f"sys_axi_in read with no inbound entry enabled answered "
            f"{_RESP_NAME.get(pre.resp_code, pre.resp_code)}, expected DECERR"
        )

        await self.csr_write("INBOUND0_START_PASS_ALL", INBOUND0_START, 0, length=8)
        await self.csr_write("INBOUND0_END_PASS_ALL", INBOUND0_END, INBOUND_PASS_ALL_END, length=8)
        await self.csr_write(
            "INBOUND0_CONFIG_PASS_ALL", INBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG, length=8
        )
        await self.csr_read(
            "INBOUND0_CONFIG_PASS_ALL_RB",
            INBOUND0_FILTER_CONFIG,
            expected=PASS_ALL_CONFIG,
            length=8,
        )

        rd = await self._sys_in(
            "VERSION_LO", SmcSysAxiOp.READ, VERSION_LO, expected=CHIP_CONFIG_VERSION_LO_REG_DEFAULT
        )
        self.sys_read_word = rd.rdata & 0xFFFF_FFFF
        await self._sys_in("SCRATCH_WR", SmcSysAxiOp.WRITE, SCRATCH_COLD_0, wdata=SCRATCH_PATTERN)
        await self.csr_read("SCRATCH_COLD_0_VIA_SEP_IN", SCRATCH_COLD_0, expected=SCRATCH_PATTERN)
        rb = await self._sys_in(
            "SCRATCH_RD", SmcSysAxiOp.READ, SCRATCH_COLD_0, expected=SCRATCH_PATTERN
        )
        self.sys_scratch_word = rb.rdata & 0xFFFF_FFFF
        await self.csr_write("SCRATCH_COLD_0_RESTORE", SCRATCH_COLD_0, 0)
        await self.csr_read("SCRATCH_COLD_0_RESTORE_RB", SCRATCH_COLD_0, expected=0)

        # Multi-beat INCR bursts through the admitted port into the SPM, each
        # read back as one burst.
        for tag, beats in (("SHORT", SHORT_BURST_BEATS), ("LONG", LONG_BURST_BEATS)):
            base = BURST_BASE + (0x100 if tag == "LONG" else 0)
            await self._sys_in(
                f"BURST_{tag}_WR",
                SmcSysAxiOp.WRITE,
                base,
                length=BURST_BYTES,
                beats=beats,
                wdata=burst_payload(beats),
            )
            await self._sys_in(
                f"BURST_{tag}_RD",
                SmcSysAxiOp.READ,
                base,
                length=BURST_BYTES,
                beats=beats,
                expected=burst_payload(beats),
            )

        # A region with no block behind it: admitted by the pass-all entry,
        # answered by the fabric error slave.
        monitor = getattr(self.env, "axi_monitor", None)
        if monitor is not None:
            monitor.expected_decerr_addrs.add(UNIMPLEMENTED_ADDR)
        unimpl = await self._sys_in(
            "UNIMPLEMENTED_RD", SmcSysAxiOp.READ, UNIMPLEMENTED_ADDR, allow_error=True
        )
        self.unimplemented_resp = unimpl.resp_code
        assert unimpl.resp_code == AXI_RESP_DECERR, (
            f"sys_axi_in read of unimplemented 0x{UNIMPLEMENTED_ADDR:08x} answered "
            f"{_RESP_NAME.get(unimpl.resp_code, unimpl.resp_code)}, expected DECERR"
        )

        await self._duplex_phase(watch)
        watch.stop = True
        await RisingEdge(cocotb.top.clk_smc_i)
        await watcher

        # The write channel of the same region answers DECERR as the read did.
        dead_wr = await self._sys_in(
            "UNIMPLEMENTED_WR",
            SmcSysAxiOp.WRITE,
            UNIMPLEMENTED_ADDR,
            wdata=0xDEAD_0000,
            allow_error=True,
        )
        self.unimplemented_write_resp = dead_wr.resp_code
        assert dead_wr.resp_code == AXI_RESP_DECERR, (
            f"sys_axi_in write to unimplemented 0x{UNIMPLEMENTED_ADDR:08x} answered "
            f"{_RESP_NAME.get(dead_wr.resp_code, dead_wr.resp_code)}, expected DECERR"
        )

        # The GPIO access filter refuses an unprivileged sys_axi_in access the
        # way it refuses one from SEP_IN. hw/ip/gpio/doc/architecture.adoc
        # (Register Access Filtering): "A mismatch is sent to an error responder
        # and completes with DECERR". The write and the read are held to that
        # code, and the read to not carrying the armed register word, which only
        # the register returns; the responder's own word is not stated and is
        # logged. The armed filter is unchanged afterwards.
        if monitor is not None:
            monitor.expected_decerr_addrs.add(GPIO0_FILTER)
        await self.csr_write("GPIO0_FILTER_LOCK", GPIO0_FILTER, FILTER_LOCK, prot=AWPROT_PRIV)
        denied_wr = await self._sys_in(
            "FILTER_DENIED_WR",
            SmcSysAxiOp.WRITE,
            GPIO0_FILTER,
            wdata=FILTER_RESET,
            allow_error=True,
        )
        self.denied_write_resp = denied_wr.resp_code
        assert denied_wr.resp_code == AXI_RESP_DECERR, (
            f"unprivileged sys_axi_in write to the armed filter answered "
            f"{_RESP_NAME.get(denied_wr.resp_code, denied_wr.resp_code)}, expected DECERR"
        )
        denied_rd = await self._sys_in(
            "FILTER_DENIED_RD", SmcSysAxiOp.READ, GPIO0_FILTER, allow_error=True
        )
        assert denied_rd.resp_code == AXI_RESP_DECERR, (
            f"unprivileged sys_axi_in read of the armed filter answered "
            f"{_RESP_NAME.get(denied_rd.resp_code, denied_rd.resp_code)}, expected DECERR"
        )
        denied_word = denied_rd.rdata & 0xFFFF_FFFF
        assert denied_word != FILTER_LOCK, (
            f"refused sys_axi_in read returned the armed ACCESS_FILTER word 0x{denied_word:08x}"
        )
        cocotb.log.info(
            "OBS-SYS-AXI-IN-DENIED-RDATA: the refused filter read carried 0x%08x; no document "
            "gives the word, so it is not compared",
            denied_word,
        )
        await self.csr_read(
            "GPIO0_FILTER_STILL_LOCKED", GPIO0_FILTER, expected=FILTER_LOCK, prot=ARPROT_PRIV
        )
        await self.csr_write("GPIO0_FILTER_RESTORE", GPIO0_FILTER, FILTER_RESET, prot=AWPROT_PRIV)
        await self.csr_read("GPIO0_FILTER_RESTORED", GPIO0_FILTER, expected=FILTER_RESET)

        # A read of an empty mailbox is the register-level SLVERR the mailbox
        # error test proves over SEP_IN; here it is taken over sys_axi_in.
        clock_gate = await self.csr_read("CLOCK_GATE_CONTROL", CLOCK_GATE_CONTROL, length=8)
        await self.csr_write(
            "CLOCK_GATE_CONTROL_ENABLE_MAILBOX",
            CLOCK_GATE_CONTROL,
            clock_gate | MAILBOX_CG_EN,
            length=8,
        )
        await self.csr_read(
            "CLOCK_GATE_CONTROL_ENABLED",
            CLOCK_GATE_CONTROL,
            expected=clock_gate | MAILBOX_CG_EN,
            length=8,
        )
        empty = await self._sys_in(
            "MAILBOX_EMPTY_RD", SmcSysAxiOp.READ, INBOUND_READ_DATA, length=8, allow_error=True
        )
        self.empty_mailbox_resp = empty.resp_code
        assert empty.resp_code == AXI_RESP_SLVERR, (
            f"sys_axi_in read of the empty inbound mailbox answered "
            f"{_RESP_NAME.get(empty.resp_code, empty.resp_code)}, expected SLVERR"
        )
        await self.csr_write("CLOCK_GATE_CONTROL_RESTORE", CLOCK_GATE_CONTROL, clock_gate, length=8)
        await self.csr_read(
            "CLOCK_GATE_CONTROL_RESTORED", CLOCK_GATE_CONTROL, expected=clock_gate, length=8
        )

        # Outstanding writes, then outstanding reads, over the eight scratch
        # registers while the manager holds BREADY and RREADY low, so the port
        # carries stalls on its response channels and, as far as the fabric
        # queues fill, on its address channels. The read group starts after
        # the write group has drained: AXI orders nothing between the two
        # channels, so a read pipelined behind its write may return the old
        # word.
        port = SmcAxiPortWatch(cocotb.top, "sys_axi")
        port_task = cocotb.start_soon(port.run())
        hold = AxiTimingProfile(b_ready_delay=READY_HOLD_CYCLES, r_ready_delay=READY_HOLD_CYCLES)
        writes = [
            self._duplex_member(
                f"BACKPRESSURE_WR{index}_P{write_pass}",
                SmcSysAxiOp.WRITE,
                scratch_cold(index),
                wdata=backpressure_pattern(index, write_pass),
            )
            for write_pass in range(BACKPRESSURE_PASSES)
            for index in range(BACKPRESSURE_COUNT)
        ]
        reads = [
            self._duplex_member(
                f"BACKPRESSURE_RD{index}_P{read_pass}",
                SmcSysAxiOp.READ,
                scratch_cold(index),
                expected=backpressure_pattern(index),
            )
            for read_pass in range(BACKPRESSURE_PASSES)
            for index in range(BACKPRESSURE_COUNT)
        ]
        for name, members in (
            ("sys_in_backpressure_wr", writes),
            ("sys_in_backpressure_rd", reads),
        ):
            group = SmcSysAxiGroupItem(name, members, timing=hold)
            await _OneShot(group, f"{name}_os").start(self.env.sys_in_axi_agent.sequencer)
        port.stop = True
        await RisingEdge(cocotb.top.clk_smc_i)
        await port_task
        self.stalls = dict(port.stalls)
        assert self.stalls["b"] > 0 and self.stalls["r"] > 0, (
            f"the backpressure profile never stalled the response channels: {self.stalls}"
        )
        for index in range(BACKPRESSURE_COUNT):
            await self.csr_write(f"BACKPRESSURE_RESTORE_{index}", scratch_cold(index), 0)
        self._stamp("EXISTING-LEGS", self._sys_in_done())

        await self._mailbox_ro_slverr()

        restore_start = self.accesses
        await self.csr_write(
            "INBOUND0_CONFIG_RESTORE",
            INBOUND0_FILTER_CONFIG,
            FILTER_CTRL_FILTER_CONFIG_REG_DEFAULT,
            length=8,
        )
        await self.csr_write(
            "INBOUND0_START_RESTORE", INBOUND0_START, FILTER_CTRL_START_ADDR_REG_DEFAULT, length=8
        )
        await self.csr_write(
            "INBOUND0_END_RESTORE", INBOUND0_END, FILTER_CTRL_END_ADDR_REG_DEFAULT, length=8
        )
        await self.csr_read(
            "INBOUND0_CONFIG_RESTORE_RB",
            INBOUND0_FILTER_CONFIG,
            expected=FILTER_CTRL_FILTER_CONFIG_REG_DEFAULT,
            length=8,
        )
        self._stamp("FILTER-RESTORE", self.accesses - restore_start)

        assert self.accesses == EXPECTED_SEP_ACCESSES, (
            f"issued {self.accesses} SEP_IN accesses, expected {EXPECTED_SEP_ACCESSES}"
        )
        sys_in_done = self._sys_in_done()
        assert sys_in_done == EXPECTED_SYS_IN_ACCESSES, (
            f"scoreboard completed {sys_in_done} SYS_IN AXI accesses, expected {EXPECTED_SYS_IN_ACCESSES}"
        )
        cocotb.log.info(
            "CHK-SYS-AXI-IN-READ: after inbound entry 0 admitted [0, 0x%x], a sys_axi_in read of "
            "CHIP_CONFIG.VERSION_LO returned 0x%08x == generated reset 0x%x",
            INBOUND_PASS_ALL_END,
            self.sys_read_word,
            CHIP_CONFIG_VERSION_LO_REG_DEFAULT,
        )
        cocotb.log.info(
            "CHK-SYS-AXI-IN-WRITE: sys_axi_in wrote 0x%08x to SCRATCH_COLD_0; SEP_IN read it back "
            "and sys_axi_in read 0x%08x; %d SYS_IN and %d SEP_IN accesses completed",
            SCRATCH_PATTERN,
            self.sys_scratch_word,
            sys_in_done,
            self.accesses,
        )
        cocotb.log.info(
            "CHK-SYS-AXI-IN-DUPLEX: %d outstanding sys_axi_in accesses drove the write and read "
            "channels together; AW and AR handshakes completed in the same cycle %d time(s), every "
            "access answered OKAY, each read returned the word SEP_IN seeded and SCRATCH_COLD_%s "
            "held pass %d after the group",
            DUPLEX_PASSES * (len(DUPLEX_WRITE_INDICES) + len(DUPLEX_READ_INDICES)),
            self.duplex_accepted,
            "/".join(str(i) for i in DUPLEX_WRITE_INDICES),
            DUPLEX_PASSES - 1,
        )
        cocotb.log.info(
            "CHK-SYS-AXI-IN-NOT-CLOSED: unused-port-tied-idle -- every inbound port of this bench "
            "carries an agent, none is tied to zero"
        )
        cocotb.log.info(
            "CHK-SYS-AXI-IN-ERRORS: with entry_enabled 0 in all %d inbound entries a sys_axi_in "
            "read of 0x%08x answered %s; sys_axi_in write to the unmapped page "
            "0x%08x answered %s; with GPIO0 ACCESS_FILTER armed, the unprivileged sys_axi_in "
            "write was refused with %s and took no effect, the unprivileged read answered "
            "DECERR without the armed register word, and the read of the empty inbound mailbox "
            "answered %s",
            INBOUND_ENTRIES,
            VERSION_LO,
            _RESP_NAME.get(self.pre_admit_resp, str(self.pre_admit_resp)),
            UNIMPLEMENTED_ADDR,
            _RESP_NAME.get(self.unimplemented_write_resp, str(self.unimplemented_write_resp)),
            _RESP_NAME.get(self.denied_write_resp, str(self.denied_write_resp)),
            _RESP_NAME.get(self.empty_mailbox_resp, str(self.empty_mailbox_resp)),
        )
        cocotb.log.info(
            "CHK-SYS-AXI-IN-BACKPRESSURE: %d outstanding sys_axi_in accesses under a %d-cycle "
            "BREADY/RREADY hold stalled aw=%d ar=%d b=%d r=%d cycles; every read returned the "
            "word its last write carried",
            2 * BACKPRESSURE_PASSES * BACKPRESSURE_COUNT,
            READY_HOLD_CYCLES,
            self.stalls["aw"],
            self.stalls["ar"],
            self.stalls["b"],
            self.stalls["r"],
        )
        cocotb.log.info(
            "CHK-SYS-AXI-IN-BURST: AxLEN=%d and AxLEN=%d INCR bursts of %d-byte beats written "
            "over sys_axi_in at 0x%08x and 0x%08x each read back in order as one burst; a "
            "sys_axi_in read of the unmapped page 0x%08x answered %s",
            SHORT_BURST_BEATS - 1,
            LONG_BURST_BEATS - 1,
            BURST_BYTES,
            BURST_BASE,
            BURST_BASE + 0x100,
            UNIMPLEMENTED_ADDR,
            _RESP_NAME.get(self.unimplemented_resp, str(self.unimplemented_resp)),
        )
        self._nonvac()
