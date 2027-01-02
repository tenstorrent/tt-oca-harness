# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Writes queued on s_axi behind the write that sets a filter entry's ``locked``.

One leg locks one filter entry with a write whose W is held
``LOCK_WINDOW_W_DELAY_CYCLES`` clocks after its AW, and issues two more writes
to the same entry on the same AXI ID together with it, so their AWs are on the
``s_axi`` pins before the lock write's W. The three writes carry AWCACHE 0b0000
(Device Non-bufferable). Device writes with one ID to one subordinate stay in
issue order whatever their addresses, and each is observed by the next before
its response (Arm IHI 0022E, A4.3.2, A6.2, A6.4 and Table A6-1), so both queued
writes are subsequent to the lock write: each must complete SLVERR and leave
the entry unchanged
(``hw/ip/axi_filter/regs/filter_ctrl.rdl:79-84`` ``locked``;
``hw/ip/axi_filter/doc/index.adoc:155-162``).

The expected entry is the per-register model of
``seq_lib.sep_fabric_slot_csr_strobe_seq``, loaded with the values read before
the leg, with only the lock write applied. ``entry_enabled`` stays clear in
every write, so no traffic is filtered by the entry.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from ocah_axi_vip import AxiTimingProfile

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_fabric_slot_csr_strobe_seq import (
    SIZE_OF,
    Access,
    RegModel,
    SlotModel,
    build_slots,
    word_access,
    word_data,
)

# Clocks the lock write's W is held after its AW is valid on s_axi.
LOCK_WINDOW_W_DELAY_CYCLES = 20
# AXI ID of the lock write and the writes queued behind it. Non-zero, so they
# do not queue behind background ID-0 reads on s_axi.
LOCK_WINDOW_WR_ID = 1
# AWCACHE of the lock write and the writes queued behind it: Device
# Non-bufferable. AXI orders same-ID writes to different addresses for Device
# memory only (Arm IHI 0022E, Table A6-1).
LOCK_WINDOW_AWCACHE = 0b0000

# The issue leg's queued writes: group_id in the FILTER_CONFIG low word, over
# the register's reset value, and START_ADDR bits [47:32].
ISSUE_GROUP_ID = 8
ISSUE_START_ADDR_HI_DATA = 0x60D2

ISSUE_LEG = "issue"
WIDE_LEG = "wide"


@dataclass(frozen=True)
class EntryWrite:
    reg: RegModel
    acc: Access
    data: int

    @property
    def addr(self) -> int:
        return self.reg.addr + self.acc.offset

    def describe(self) -> str:
        return f"{self.reg.name}+{self.acc.offset}/{self.acc.nbytes}B"


@dataclass
class LockWindowLeg:
    """Stimulus and outcome of one leg."""

    slot: SlotModel
    kind: str
    lock_write: EntryWrite
    queued_writes: tuple[EntryWrite, ...]
    moves: tuple[bool, ...] = ()
    lock_resp: int = -1
    queued_resps: tuple[int, ...] = ()
    readback: dict[str, int | None] = field(default_factory=dict)
    expected: dict[str, int] = field(default_factory=dict)
    # s_axi pins: AW handshakes (cycle, addr) on LOCK_WINDOW_WR_ID, AWCACHE of
    # each of those handshakes, and the cycle of the lock write's W handshake.
    aw_handshakes: list[tuple[int, int]] = field(default_factory=list)
    aw_caches: list[int] = field(default_factory=list)
    lock_w_handshake: int | None = None

    @property
    def tag(self) -> str:
        return f"{self.slot.tag}/{self.kind}"

    def aw_handshake(self, write: EntryWrite) -> int | None:
        """Cycle of the first AW handshake with the address of ``write``."""
        return next((c for c, a in self.aw_handshakes if a == write.addr), None)

    @property
    def queued_in_lock_window(self) -> bool:
        """The lock write's AW is the first AW handshake, and each queued write's
        AW handshakes after it and before the lock write's W handshake. Every AW
        carries ``LOCK_WINDOW_AWCACHE``."""
        lock_aw = self.aw_handshake(self.lock_write)
        if lock_aw is None or self.lock_w_handshake is None:
            return False
        if self.aw_handshakes[0][1] != self.lock_write.addr:
            return False
        if any(c != LOCK_WINDOW_AWCACHE for c in self.aw_caches):
            return False
        queued = [self.aw_handshake(q) for q in self.queued_writes]
        return all(c is not None and lock_aw < c < self.lock_w_handshake for c in queued)


def _queued_write_moves(slot: SlotModel, write: EntryWrite) -> bool:
    """Whether ``write``, taken alone, would change the entry's model."""
    saved = {name: reg.value for name, reg in slot.regs.items()}
    write.reg.apply_write(write.acc.offset, write.acc.nbytes, write.data)
    slot.settle()
    moved = any(reg.value != saved[name] for name, reg in slot.regs.items())
    for name, reg in slot.regs.items():
        reg.value = saved[name]
    return moved


class SepFabricFilterLockWindow:
    """Runs lock-window legs on the CPU-LSU master (s_axi)."""

    def __init__(self, test) -> None:
        self.test = test
        self._master = test.env.axi_agent.driver.axi
        self._slots = {(s.bank, s.index): s for s in build_slots() if s.is_filter}

    async def _read_whole(self, reg: RegModel) -> int | None:
        seq = SepAxiAccessSeq(
            f"lock_window_rd_{reg.bank}{reg.slot}",
            op=SepAxiOp.READ,
            addr=reg.addr,
            length=8,
            size=SIZE_OF[8],
        )
        await self.test.start_seq(seq)
        return seq.rdata if seq.resp_ok else None

    def _writes(self, slot: SlotModel, kind: str) -> tuple[EntryWrite, tuple[EntryWrite, ...]]:
        cfg, start, end = (slot.regs[n] for n in ("FILTER_CONFIG", "START_ADDR", "END_ADDR"))
        if kind == ISSUE_LEG:
            lock, grp = cfg.field("locked"), cfg.field("group_id")
            lock_acc, grp_acc = word_access(lock), word_access(grp)
            config = (cfg.reset & ~grp.mask) | (ISSUE_GROUP_ID << grp.lsb)
            return EntryWrite(cfg, lock_acc, word_data(lock.mask, lock_acc)), (
                EntryWrite(cfg, grp_acc, word_data(config, grp_acc)),
                EntryWrite(start, Access(4, 2), ISSUE_START_ADDR_HI_DATA),
            )
        start_mask = start.field("start_addr").mask
        end_mask = end.field("end_addr").mask
        return EntryWrite(cfg, Access(0, 8), cfg.value | cfg.field("locked").mask), (
            EntryWrite(start, Access(0, 8), ~start.value & start_mask),
            EntryWrite(end, Access(0, 8), ~end.value & end_mask),
        )

    def _write(self, write: EntryWrite):
        return self._master.write_bytes_result(
            write.addr,
            (write.data & ((1 << (8 * write.acc.nbytes)) - 1)).to_bytes(write.acc.nbytes, "little"),
            size=SIZE_OF[write.acc.nbytes],
            id=LOCK_WINDOW_WR_ID,
            attrs={"cache": LOCK_WINDOW_AWCACHE},
            check_response=False,
        )

    async def _watch_pins(self, leg: LockWindowLeg) -> None:
        dut = cocotb.top
        cycle = 0
        lock_aw_seen = False
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            cycle += 1
            if (
                dut.s_axi_awvalid.value == 1
                and dut.s_axi_awready.value == 1
                and int(dut.s_axi_awid.value) == LOCK_WINDOW_WR_ID
            ):
                addr = int(dut.s_axi_awaddr.value)
                lock_aw_seen |= addr == leg.lock_write.addr
                leg.aw_handshakes.append((cycle, addr))
                leg.aw_caches.append(int(dut.s_axi_awcache.value))
            if (
                lock_aw_seen
                and leg.lock_w_handshake is None
                and dut.s_axi_wvalid.value == 1
                and dut.s_axi_wready.value == 1
            ):
                leg.lock_w_handshake = cycle

    async def run_leg(self, bank: str, entry: int, kind: str) -> LockWindowLeg:
        """Lock ``bank`` entry ``entry`` with two writes queued behind the lock write."""
        slot = self._slots[(bank, entry)]
        for reg in slot.regs.values():
            value = await self._read_whole(reg)
            if value is None:
                raise AssertionError(f"{reg.tag}: the read before the leg did not answer OKAY")
            reg.value = value
        cfg = slot.regs["FILTER_CONFIG"]
        busy = [f for f in ("locked", "entry_enabled") if cfg.field_value(f)]
        if busy:
            raise AssertionError(
                f"{cfg.tag} reads 0x{cfg.value:016x} with {busy} set before the leg; "
                "the leg needs an unlocked, disabled entry"
            )

        lock_write, queued_writes = self._writes(slot, kind)
        leg = LockWindowLeg(slot, kind, lock_write, queued_writes)
        lock_write.reg.apply_write(lock_write.acc.offset, lock_write.acc.nbytes, lock_write.data)
        slot.settle()
        leg.moves = tuple(_queued_write_moves(slot, q) for q in queued_writes)
        leg.expected = {name: reg.value for name, reg in slot.regs.items()}

        drv = self._master.driver
        drv.set_timing(AxiTimingProfile(w_delay=LOCK_WINDOW_W_DELAY_CYCLES))
        watch = cocotb.start_soon(self._watch_pins(leg))
        try:
            writes = [cocotb.start_soon(self._write(w)) for w in (lock_write, *queued_writes)]
            results = [await w for w in writes]
        finally:
            watch.kill()
            drv.set_timing(AxiTimingProfile())
        leg.lock_resp = results[0].resp
        leg.queued_resps = tuple(r.resp for r in results[1:])
        for name, reg in slot.regs.items():
            leg.readback[name] = await self._read_whole(reg)
        return leg
