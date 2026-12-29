# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Byte-strobe, access-size and lock sweep over every fabric remap and filter slot.

Every slot of the five System-block fabric banks -- 16 local-master alias-remap
regions, 16 AP and 16 STEE output-remap regions, 32 outbound and 16 inbound
filter entries -- is its own register block behind its own AXI-Lite port, so a
strobe, lock or back-pressure rule has to hold at each slot, not at one.

The expected value of every register comes from a per-register model built
from the generated register header (``sep_reg_meta.register_fields``): each field's
access, reset and write-once-set flag. Bits outside every field are reserved and
read 0. Nothing is taken from the RTL.

The write rule is the AMBA AXI write-strobe rule (IHI 0022, "Write strobes"):
a byte lane whose WSTRB bit is 0 carries no data, whatever the master drives on
it. The master here drives seeded fill data on every inactive lane, as a CPU
store that replicates its byte across the bus does, so a register that ignored
the strobe would take the fill and fail the readback. The TB counts the fill at
both ends of the fabric: on the ``s_axi`` pins and at the AXI-Lite W port of
each slot register block (``fabric_slot_w_*`` in ``tb/tb_top.sv``), so the
sweep shows the fill reaches the block that applies WSTRB, on every slot. The
fill always sets the write-once-set ``FILTER_CONFIG.locked`` bit and the
alias-remap ``REGION_ATTRS.valid`` bit when their lane is inactive: a block that
ignored the strobe there would lock the entry or arm the remap.

``START_ADDR`` and ``END_ADDR`` of a filter entry are ``hw = rw``. The model
applies the write-back that ``filter_ctrl.rdl`` describes: when both land in
the same granule (4 KB with ``allow_burst`` set, 2^``data_bus_width`` bytes
without), they read back as start rounded down and end rounded up to it.

While ``FILTER_CONFIG.locked`` is set, a write to the entry's
``FILTER_CONFIG``, ``START_ADDR`` or ``END_ADDR`` leaves the entry unchanged
and completes SLVERR (``hw/ip/axi_filter/regs/filter_ctrl.rdl:79-84``
``locked``; ``hw/ip/axi_filter/doc/index.adoc:155-162``: the write is steered
to an AXI-Lite error subordinate). Every refused write's response
code is graded, and the register is read whole before the write and on exactly
the written byte lanes after it.

The unused word of a filter entry's 32-byte slot, after ``END_ADDR``, is
written once before the lock and once after it, on a drawn 32-bit half, with
a read before the write and after it. Unlocked, every access
answers the filter row's Hole in Extent cell of the generated map
(``hw/sys/sep/regs/gen/adoc/memory_map.adoc:70-71``: OKAY, read data 0x0), so
the write is discarded. Locked, the write answers SLVERR
(``hw/ip/axi_filter/doc/index.adoc:158-162``: "every write to that entry's
32-byte slot, including the unused word after ``END_ADDR``") and the reads
still answer the cell. Every register of the entry then reads its model value.

The collision sweep makes each slot register block hold a request it cannot
issue yet. The block takes one read and one write at a time and, when both are
pending on the same clock edge, issues the direction it did not issue last.
Per slot, a primer access sets the last direction, a read for the read-stall
case and a write for the write-stall case. Then a 32-bit write of one
register's low word and a 32-bit read of its high word go out with the read
issued a swept number of clocks after the write (a negative offset issues the
write later). The offset steps 0, +1, -1, ... up to +/-12 and stops once the
TB flag for that slot (``fabric_slot_ar_stall_seen_o`` or
``fabric_slot_w_stall_seen_o``, ``tb/tb_top.sv``) shows that its ARREADY or
WREADY was low. Every pair is graded like the pipeline pair: both answer OKAY,
the read returns the model value of the half the write does not strobe, and
the register then reads its model value whole.

The lock race runs on the SMN-inbound master (``m_axi``), through two inbound
entries that admit the filter registers. Per entry other than the two
admitting entries, a write to ``END_ADDR`` that changes the entry lands while
the entry is unlocked. Then a write that
sets ``locked`` and, on the same AXI ID, a write of the ``FILTER_CONFIG`` low
word and a write that would move ``START_ADDR`` are issued together, with the
lock write's W held until both later AWs have been accepted. The writes carry
AWCACHE 0b0000 (Device), and Device writes with one ID to one subordinate keep
their issue order whatever their addresses (Arm IHI 0022E, A4.3.2, A6.2, A6.4
and Table A6-1), so both are subsequent to the lock write: each completes
SLVERR and leaves the entry unchanged
(``hw/ip/axi_filter/regs/filter_ctrl.rdl:80-84``).

FCOV: when the caller names its owner in ``graded_owner``, the owner window is
open for one refused ``START_ADDR`` or ``END_ADDR`` write, or one refused write
of the unused word, and the reads after it at a time
(``sep_filter_match_cg.cp_locked_range_write``). It opens after the read before
the write matched. The sampler holds the cell of
a SLVERR write whose read-back equals the read before the write on the
written lanes; the pass label ``slot_lock_pass`` releases it only after the
read-back and the whole read of every register of the entry matched the
model. The window closes at the first mismatch, which drops the held cell,
and no window opens again.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, with_timeout
from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import RESP_CODE, expected_unbacked
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_slot_lock_pass
from env.sep_filter_model import FilterEntry
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import AxiTimingProfile
from sep_reg_meta import FieldMeta, indexed_block_count, register_fields, sym

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_fabric_filter_bank_seq import config_word

RESP_OKAY = RESP_CODE["OKAY"]
RESP_SLVERR = RESP_CODE["SLVERR"]
RESP_DECERR = RESP_CODE["DECERR"]

# AXI IDs of the overlapped write/read pair. Non-zero, so the pair does not
# queue behind background ID-0 reads on s_axi.
PIPE_WR_ID = 1
PIPE_RD_ID = 2

# Salt of the stream that draws the collision-sweep registers, data and fill.
COLLIDE_SALT = 0x5107_C011
# Clock offsets of the read after the write in a collision pair, in try order:
# 0, +1, -1, +2, -2, ... A negative offset issues the write later.
COLLIDE_OFFSETS = tuple(sorted(range(-12, 13), key=lambda d: (abs(d), -d)))
# Per-slot sticky ready-low flags of the slot register blocks (tb/tb_top.sv),
# keyed by the stalled direction.
COLLIDE_PROBES = {"ar": "fabric_slot_ar_stall_seen_o", "w": "fabric_slot_w_stall_seen_o"}
# Bound on one collision pair's two responses, in ns.
COLLIDE_BOUND_NS = 20_000

SLOT_PROBES = ("fabric_slot_w_beats_o", "fabric_slot_w_fill_beats_o", "fabric_slot_w_fill_seen_o")
RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR", -1: "none"}

# AxSIZE per transfer length in bytes; every access is naturally aligned.
SIZE_OF = {1: 0, 2: 1, 4: 2, 8: 3}

# hw/ip/axi_filter/regs/filter_ctrl.rdl:71 allow_burst: "4KB when it is 1".
FILTER_BURST_GRANULE_LOG2 = 12

# (bank tag, generated block prefix, registers of one slot). The register
# names are the RDL instance names in the generated header.
BANKS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "alias",
        "SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP",
        ("REGION_REGION_START", "REGION_REGION_END", "REGION_REGION_ATTRS"),
    ),
    ("ap", "SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP", ("REGION_REGION_ATTRS",)),
    ("stee", "SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP", ("REGION_REGION_ATTRS",)),
    (
        "outfilt",
        "OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL",
        ("FILTER_CONFIG", "START_ADDR", "END_ADDR"),
    ),
    ("infilt", "INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL", ("FILTER_CONFIG", "START_ADDR", "END_ADDR")),
)
FILTER_BANKS = ("outfilt", "infilt")
# Filter range registers: one refused write to each per locked entry is
# forced, and these writes are the ones the owner window covers.
RANGE_REGS = ("START_ADDR", "END_ADDR")

# Salt of the stream that draws the forced range writes. A separate stream
# keeps the sweep draws of a seed where they are.
FORCED_RANGE_SALT = 0x5107_7A5E

# Salt of the stream that draws the unused-word half and data of each entry.
SLOT_HOLE_SALT = 0x5107_0018

# Salt of the stream that draws the lock-race entries, writes and W holds.
LOCK_RACE_SALT = 0x5107_10C4
# One AXI ID for the lock write and the write after it on the SMN-inbound
# master, so the second write is ordered after the lock write.
RACE_ID = 1
# AxPROT of every SMN-inbound access: non-secure data access. The admitting
# inbound entries set allow_ns.
RACE_PROT = 0b010
# AWCACHE of every SMN-inbound write of the lock race: Device Non-bufferable.
# AXI orders same-ID writes to different addresses for Device memory only
# (Arm IHI 0022E, Table A6-1).
RACE_AWCACHE = 0b0000
# Cycles the lock write's W is held after its AW is presented.
RACE_W_HOLD = (8, 24)

# clk_i edges the owner window stays open after a passing read-back, so the
# close never falls in the clock of the read-back beat that the sampler counts.
WINDOW_HOLD_CYCLES = 2

# Fields the sweep never sets through an active lane, and always sets through
# an inactive one. An alias region with `valid` set rewrites the CPU-LSU
# traffic this test runs on; `locked` is permanent and has its own phase.
GUARDED: dict[tuple[str, str], str] = {
    ("alias", "REGION_REGION_ATTRS"): "valid",
    ("outfilt", "FILTER_CONFIG"): "locked",
    ("infilt", "FILTER_CONFIG"): "locked",
}


def lane_bits(offset: int, nbytes: int) -> int:
    """Bit mask of byte lanes [offset, offset + nbytes) of a 64-bit word."""
    return ((1 << (8 * nbytes)) - 1) << (8 * offset)


@dataclass
class RegModel:
    bank: str
    slot: int
    name: str
    addr: int
    width: int
    fields: tuple[FieldMeta, ...]
    value: int = 0
    rw_mask: int = 0
    set_mask: int = 0
    guard_mask: int = 0

    def __post_init__(self) -> None:
        for f in self.fields:
            if f.access != "read-write":
                continue
            if f.one_to_set:
                self.set_mask |= f.mask
            else:
                self.rw_mask |= f.mask
        guard = GUARDED.get((self.bank, self.name))
        if guard is not None:
            self.guard_mask = self.field(guard).mask
        self.value = self.reset

    @property
    def reset(self) -> int:
        value = 0
        for f in self.fields:
            if f.reset is None:
                raise ValueError(f"{self.tag} field {f.name} declares no reset")
            value |= (f.reset << f.lsb) & f.mask
        return value

    @property
    def writable(self) -> int:
        return self.rw_mask | self.set_mask

    @property
    def tag(self) -> str:
        return f"{self.bank}[{self.slot}].{self.name}"

    def field(self, name: str) -> FieldMeta:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(f"{self.tag} has no field {name}")

    def field_value(self, name: str) -> int:
        f = self.field(name)
        return (self.value & f.mask) >> f.lsb

    def apply_write(self, offset: int, nbytes: int, data: int) -> None:
        """The AXI strobe rule over the RDL field access."""
        en = lane_bits(offset, nbytes)
        d = (data << (8 * offset)) & en
        self.value = (self.value & ~(en & self.rw_mask)) | (d & self.rw_mask)
        self.value |= d & self.set_mask

    def expect(self, offset: int, nbytes: int) -> int:
        return (self.value >> (8 * offset)) & ((1 << (8 * nbytes)) - 1)


@dataclass
class SlotModel:
    bank: str
    index: int
    regs: dict[str, RegModel]
    locked: bool = False
    lock_resp: Counter = field(default_factory=Counter)

    @property
    def tag(self) -> str:
        return f"{self.bank}[{self.index}]"

    @property
    def is_filter(self) -> bool:
        return self.bank in FILTER_BANKS

    def settle(self) -> None:
        """Apply the filter START/END granule write-back (filter_ctrl.rdl)."""
        if not self.is_filter:
            return
        cfg = self.regs["FILTER_CONFIG"]
        start = self.regs["START_ADDR"]
        end = self.regs["END_ADDR"]
        if cfg.field_value("allow_burst"):
            g = FILTER_BURST_GRANULE_LOG2
        else:
            g = cfg.field_value("data_bus_width")
        sf = start.field("start_addr")
        ef = end.field("end_addr")
        s = (start.value & sf.mask) >> sf.lsb
        e = (end.value & ef.mask) >> ef.lsb
        if s >> g == e >> g:
            low = (1 << g) - 1
            start.value = (start.value & ~sf.mask) | (((s & ~low) << sf.lsb) & sf.mask)
            end.value = (end.value & ~ef.mask) | (((e | low) << ef.lsb) & ef.mask)


def build_slots() -> list[SlotModel]:
    """Every slot of every bank; counts and addresses from the register export."""
    slots: list[SlotModel] = []
    for bank, prefix, names in BANKS:
        for idx in range(indexed_block_count(prefix)):
            regs = {}
            for name in names:
                addr = sym(f"{prefix}_{idx}__{name}_REG_ADDR")
                width, fields = register_fields(addr)
                regs[name] = RegModel(bank, idx, name, addr, width, fields)
            slots.append(SlotModel(bank, idx, regs))
    return slots


@dataclass(frozen=True)
class Access:
    offset: int
    nbytes: int


def word_access(f: FieldMeta) -> Access:
    """The 32-bit word of a 64-bit register that holds field ``f``."""
    return Access(4 * (f.lsb // 32), 4)


def word_data(value: int, acc: Access) -> int:
    """The bytes of a 64-bit ``value`` on the lanes of ``acc``."""
    return (value >> (8 * acc.offset)) & ((1 << (8 * acc.nbytes)) - 1)


def random_access(rng: SepSeededRng) -> Access:
    nbytes = rng.choice((1, 2, 4, 8))
    return Access(rng.randrange(0, 8, nbytes), nbytes)


def covering_access(rng: SepSeededRng, acc: Access) -> Access:
    """A random aligned read that contains every byte lane of ``acc``."""
    shapes = []
    for nbytes in (1, 2, 4, 8):
        offset = acc.offset // nbytes * nbytes
        if offset + nbytes >= acc.offset + acc.nbytes:
            shapes.append(Access(offset, nbytes))
    return rng.choice(shapes)


class SepFabricSlotCsrStrobe:
    """Drives the sweep and grades every readback against the RDL model."""

    def __init__(self, test, seed: int) -> None:
        self.test = test
        self.log = test.logger
        self.rng = SepSeededRng(seed)
        self.forced_rng = SepSeededRng(seed ^ FORCED_RANGE_SALT)
        self.hole_rng = SepSeededRng(seed ^ SLOT_HOLE_SALT)
        self.race_rng = SepSeededRng(seed ^ LOCK_RACE_SALT)
        self.collide_rng = SepSeededRng(seed ^ COLLIDE_SALT)
        # Test name whose owner window covers the refused range writes; None
        # keeps the window closed.
        self.graded_owner: str | None = None
        self.slots = build_slots()
        self.regs = [r for s in self.slots for r in s.regs.values()]
        agent = test.env.axi_agent
        self._master = agent.driver.axi
        self._drv = self._master.driver
        self._w_channel = self._drv.channels["w_delay"]
        self._fill: int | None = None
        self.mismatches: list[str] = []
        self.stats: Counter = Counter()
        # Slot-port W probe before and after the strobe sweep (tb_top.sv).
        self.slot_probe_before: tuple[int, int, int] = (0, 0, 0)
        self.slot_probe_after: tuple[int, int, int] = (0, 0, 0)
        self.slot_probe_width = 0
        # Per-pair s_axi pin observations of the pipeline sweep.
        self.pipe_obs: list[dict] = []
        # Per-entry m_axi pin observations of the lock race.
        self.race_obs: list[dict] = []
        # Collision sweep: ready-low flags before it, and per slot and stalled
        # direction the offset that set the flag (None: none did) and the tries.
        self.collide_before: dict[str, int] = {}
        self.collide_obs: list[dict] = []

    # ------------------------------------------------------------------
    # Inactive-lane fill
    # ------------------------------------------------------------------
    def _arm_fill(self, fill: int) -> None:
        """Drive ``fill`` on every inactive lane of the next W beats.

        The backend zero-pads inactive lanes. The wrapper replaces those bytes
        on the beat object just before it is queued, and keeps WSTRB as is.
        """
        self._fill = fill
        if "send" in vars(self._w_channel):
            return
        original = self._w_channel.send

        async def send(beat, _orig=original):
            if self._fill is not None:
                strb = int(beat.wstrb)
                active = 0
                for lane in range(8):
                    if strb >> lane & 1:
                        active |= 0xFF << (8 * lane)
                beat.wdata = (int(beat.wdata) & active) | (self._fill & ~active)
            await _orig(beat)

        self._w_channel.send = send

    def _disarm_fill(self) -> None:
        self._fill = None

    def restore_w_channel(self) -> None:
        self._fill = None
        if "send" in vars(self._w_channel):
            del self._w_channel.send

    def _fill_for(
        self,
        reg: RegModel,
        acc: Access,
        rng: SepSeededRng | None = None,
        fill: int | None = None,
    ) -> tuple[int, bool]:
        """Inactive-lane fill (seeded unless ``fill`` is given), and whether it would move ``reg``.

        Guarded bits are always 1 on an inactive lane. The flag says the fill
        differs from the register on at least one writable inactive bit, so a
        block that ignored the strobe would read back changed.
        """
        en = lane_bits(acc.offset, acc.nbytes)
        if fill is None:
            fill = (rng or self.rng).getrandbits(64)
        fill |= reg.guard_mask & ~en
        moved = (fill ^ reg.value) & reg.rw_mask & ~en
        moved |= fill & ~reg.value & reg.set_mask & ~en
        return fill, bool(moved)

    # ------------------------------------------------------------------
    # Accesses
    # ------------------------------------------------------------------
    async def _read(self, reg: RegModel, acc: Access, chk: str) -> int | None:
        exp = reg.expect(acc.offset, acc.nbytes)
        seq = SepAxiAccessSeq(
            f"slot_rd_{reg.bank}{reg.slot}",
            op=SepAxiOp.READ,
            addr=reg.addr + acc.offset,
            length=acc.nbytes,
            size=SIZE_OF[acc.nbytes],
            expected=exp,
        )
        await self.test.start_seq(seq)
        got = seq.rdata & ((1 << (8 * acc.nbytes)) - 1)
        self.stats[f"{chk}_reads"] += 1
        if not seq.resp_ok:
            self.mismatches.append(
                f"{chk} {reg.tag} +{acc.offset}/{acc.nbytes}B read resp="
                f"{RESP_NAME.get(seq.resp_code, seq.resp_code)}"
            )
            return None
        if got != exp:
            self.mismatches.append(
                f"{chk} {reg.tag} +{acc.offset}/{acc.nbytes}B read 0x{got:0{2 * acc.nbytes}x}"
                f" != model 0x{exp:0{2 * acc.nbytes}x}"
            )
        return got

    async def _write(
        self,
        reg: RegModel,
        acc: Access,
        data: int,
        *,
        locked: bool,
        rng: SepSeededRng | None = None,
        fill: int | None = None,
    ) -> int:
        """One strobed write with inactive-lane fill; returns the response code."""
        fill, moved = self._fill_for(reg, acc, rng, fill)
        if not locked:
            self.stats["inactive_fill_writes"] += moved
        self._arm_fill(fill)
        try:
            seq = SepAxiAccessSeq(
                f"slot_wr_{reg.bank}{reg.slot}",
                op=SepAxiOp.WRITE,
                addr=reg.addr + acc.offset,
                wdata=data & ((1 << (8 * acc.nbytes)) - 1),
                length=acc.nbytes,
                size=SIZE_OF[acc.nbytes],
                allow_unverified_write_resp=locked,
            )
            await self.test.start_seq(seq)
        finally:
            self._disarm_fill()
        return seq.resp_code

    def _data_for(self, reg: RegModel, acc: Access) -> int:
        """Seeded data with the guarded field held at 0 on the active lanes."""
        data = self.rng.getrandbits(8 * acc.nbytes)
        return data & ~(reg.guard_mask >> (8 * acc.offset))

    # ------------------------------------------------------------------
    # Phases
    # ------------------------------------------------------------------
    async def reset_walk(self, chk: str = "CHK-SLOT-RESET") -> None:
        """Every register reads its RDL reset, whole and by word, graded under ``chk``."""
        order = list(self.regs)
        self.rng.shuffle(order)
        for reg in order:
            await self._read(reg, Access(0, 8), chk)
            await self._read(reg, Access(self.rng.choice((0, 4)), 4), chk)

    def reset_models(self) -> list[RegModel]:
        """Return every register model and lock to reset; the registers that held another value."""
        held = [reg for reg in self.regs if reg.value != reg.reset]
        for reg in self.regs:
            reg.value = reg.reset
        for slot in self.slots:
            slot.locked = False
        return held

    def _plan(self) -> list[Access]:
        """One full write, one write per byte lane, and two random-size writes."""
        lanes = [Access(lane, 1) for lane in range(8)]
        plan = [Access(0, 8), *lanes]
        for _ in range(2):
            nbytes = self.rng.choice((2, 4))
            plan.append(Access(self.rng.randrange(0, 8, nbytes), nbytes))
        self.rng.shuffle(plan)
        return plan

    async def _watch_w_lanes(self) -> None:
        """Count W handshakes on the TB port that carry data on an inactive lane.

        Sampled on the pins, so it shows the fill reached the bus rather than
        the beat object.
        """
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            if dut.s_axi_wvalid.value != 1 or dut.s_axi_wready.value != 1:
                continue
            strb = int(dut.s_axi_wstrb.value)
            inactive = 0
            for lane in range(8):
                if not strb >> lane & 1:
                    inactive |= 0xFF << (8 * lane)
            self.stats["w_beats"] += 1
            self.stats["w_beats_inactive_data"] += bool(int(dut.s_axi_wdata.value) & inactive)

    def _slot_probe(self) -> tuple[int, int, int]:
        """Read the slot-port W counters and the per-slot fill-seen vector."""
        vals = []
        for name in SLOT_PROBES:
            v = getattr(cocotb.top, name).value
            if not v.is_resolvable:
                raise AssertionError(f"CHK-SLOT-STROBE FAIL: {name} is unresolvable ({v})")
            vals.append(int(v))
        self.slot_probe_width = len(cocotb.top.fabric_slot_w_fill_seen_o.value)
        return vals[0], vals[1], vals[2]

    def slots_without_fill(self) -> list[str]:
        """Slots whose register-block W port saw no fill during the strobe sweep."""
        seen = self.slot_probe_after[2]
        return [s.tag for k, s in enumerate(self.slots) if not seen >> k & 1]

    async def strobe_sweep(self) -> None:
        """CHK-SLOT-STROBE: each write lands on exactly its enabled lanes."""
        self.slot_probe_before = self._slot_probe()
        watch = cocotb.start_soon(self._watch_w_lanes())
        try:
            await self._strobe_sweep()
        finally:
            watch.kill()
        await RisingEdge(cocotb.top.clk_i)
        self.slot_probe_after = self._slot_probe()

    async def _held_lanes(self, slot: SlotModel, reg: RegModel) -> None:
        """Set every writable bit but ``locked``, then write 0 to lane 2 with all-ones fill.

        The second write leaves lanes 0, 1 and 3 to 7 holding 1 while the W beat
        carries 1 on them, so a block that took an inactive lane, or cleared a
        held bit, reads back changed.
        """
        ones = (1 << 64) - 1
        for acc, data, fill in ((Access(0, 8), ones & ~reg.guard_mask, 0), (Access(2, 1), 0, ones)):
            resp = await self._write(reg, acc, data, locked=False, fill=fill)
            if resp != RESP_OKAY:
                self.mismatches.append(
                    f"CHK-SLOT-STROBE {reg.tag} held-lane +{acc.offset}/{acc.nbytes}B write "
                    f"resp={RESP_NAME.get(resp, resp)} on an unlocked slot"
                )
            reg.apply_write(acc.offset, acc.nbytes, data)
            slot.settle()
            self.stats["held_lane_writes"] += 1
            await self._read(reg, Access(0, 8), "CHK-SLOT-STROBE")

    async def _strobe_sweep(self) -> None:
        order = list(self.slots)
        self.rng.shuffle(order)
        for slot in order:
            regs = list(slot.regs.values())
            self.rng.shuffle(regs)
            for reg in regs:
                if slot.is_filter and reg.name == "FILTER_CONFIG":
                    await self._held_lanes(slot, reg)
                for acc in self._plan():
                    data = self._data_for(reg, acc)
                    before = reg.value
                    resp = await self._write(reg, acc, data, locked=False)
                    if resp != RESP_OKAY:
                        self.mismatches.append(
                            f"CHK-SLOT-STROBE {reg.tag} +{acc.offset}/{acc.nbytes}B write "
                            f"resp={RESP_NAME.get(resp, resp)} on an unlocked slot"
                        )
                    reg.apply_write(acc.offset, acc.nbytes, data)
                    slot.settle()
                    self.stats["strobe_writes"] += 1
                    self.stats["strobe_writes_moved"] += reg.value != before
                    await self._read(reg, covering_access(self.rng, acc), "CHK-SLOT-STROBE")
                await self._read(reg, Access(0, 8), "CHK-SLOT-STROBE")

    async def _watch_pair(self, obs: dict) -> None:
        """Sample the s_axi pins for one overlapped pair.

        Records the first cycle AWVALID (ID ``PIPE_WR_ID``) and WVALID are high,
        the cycles in which both the write and the read have been accepted
        (AW and AR handshakes done) and neither response has handshaked yet,
        and the cycles B or R waited with VALID high and READY low.
        """
        dut = cocotb.top
        cycle = 0
        aw_acc = ar_acc = b_done = r_done = False
        while True:
            await RisingEdge(dut.clk_i)
            cycle += 1
            if aw_acc and ar_acc and not b_done and not r_done:
                obs["overlap"] += 1
            awv = dut.s_axi_awvalid.value == 1
            if awv and int(dut.s_axi_awid.value) == PIPE_WR_ID:
                if obs["first_aw"] is None:
                    obs["first_aw"] = cycle
                aw_acc |= dut.s_axi_awready.value == 1
            if dut.s_axi_wvalid.value == 1 and obs["first_w"] is None:
                obs["first_w"] = cycle
            if dut.s_axi_arvalid.value == 1 and int(dut.s_axi_arid.value) == PIPE_RD_ID:
                ar_acc |= dut.s_axi_arready.value == 1
            if dut.s_axi_bvalid.value == 1 and int(dut.s_axi_bid.value) == PIPE_WR_ID:
                if dut.s_axi_bready.value == 1:
                    b_done = True
                else:
                    obs["b_wait"] += 1
            if dut.s_axi_rvalid.value == 1 and int(dut.s_axi_rid.value) == PIPE_RD_ID:
                if dut.s_axi_rready.value == 1:
                    r_done = True
                else:
                    obs["r_wait"] += 1

    async def _pair(self, slot: SlotModel, profile: AxiTimingProfile, kind: str) -> None:
        """A lo-word write and a hi-word read of one register, issued together.

        The read targets the half the write does not strobe, so its value is
        the same whichever order the DUT serves them in. The s_axi pins are
        graded for the overlap: both accepted and unanswered in one cycle; for
        ``hold`` both responses wait on READY; for ``w_first`` WVALID rises
        before AWVALID.
        """
        reg = self.rng.choice(list(slot.regs.values()))
        wacc, racc = Access(0, 4), Access(4, 4)
        data = self._data_for(reg, wacc)
        exp_rd = reg.expect(racc.offset, racc.nbytes)
        fill, moved = self._fill_for(reg, wacc)
        self.stats["inactive_fill_writes"] += moved
        self._arm_fill(fill)
        self._drv.set_timing(profile)
        obs = {
            "kind": kind,
            "overlap": 0,
            "first_aw": None,
            "first_w": None,
            "b_wait": 0,
            "r_wait": 0,
        }
        watch = cocotb.start_soon(self._watch_pair(obs))
        try:
            wr = cocotb.start_soon(
                self._master.write_bytes_result(
                    reg.addr,
                    data.to_bytes(4, "little"),
                    size=SIZE_OF[4],
                    id=PIPE_WR_ID,
                    check_response=False,
                )
            )
            rd = cocotb.start_soon(
                self._master.read_bytes_result(
                    reg.addr + racc.offset,
                    4,
                    size=SIZE_OF[4],
                    id=PIPE_RD_ID,
                    check_response=False,
                )
            )
            wres = await wr
            rres = await rd
        finally:
            watch.kill()
            self._drv.set_timing(AxiTimingProfile())
            self._disarm_fill()
        reg.apply_write(wacc.offset, wacc.nbytes, data)
        slot.settle()
        self.stats["pairs"] += 1
        self.pipe_obs.append(obs)
        where = f"CHK-SLOT-PIPE {reg.tag} [{kind}: {profile.summary()}]"
        if not obs["overlap"]:
            self.mismatches.append(
                f"{where} no cycle on s_axi with both the write and the read accepted "
                "and unanswered"
            )
        if kind == "hold" and not (obs["b_wait"] and obs["r_wait"]):
            self.mismatches.append(
                f"{where} B waited {obs['b_wait']} and R waited {obs['r_wait']} cycles on "
                "READY; the hold did not reach both response channels"
            )
        if kind == "w_first" and not (
            obs["first_w"] is not None
            and obs["first_aw"] is not None
            and obs["first_w"] < obs["first_aw"]
        ):
            self.mismatches.append(
                f"{where} WVALID first high at cycle {obs['first_w']}, AWVALID at "
                f"{obs['first_aw']}; W did not lead AW on s_axi"
            )
        got = int.from_bytes(rres.data_bytes, "little") if rres.data_bytes else rres.data
        if wres.resp != RESP_OKAY or rres.resp != RESP_OKAY:
            self.mismatches.append(
                f"CHK-SLOT-PIPE {reg.tag} [{profile.summary()}] write resp="
                f"{RESP_NAME.get(wres.resp, wres.resp)} read resp="
                f"{RESP_NAME.get(rres.resp, rres.resp)}"
            )
        elif got != exp_rd:
            self.mismatches.append(
                f"CHK-SLOT-PIPE {reg.tag} [{profile.summary()}] hi-word read 0x{got:08x}"
                f" != model 0x{exp_rd:08x}"
            )
        await self._read(reg, Access(0, 8), "CHK-SLOT-PIPE")

    def stall_seen(self, kind: str) -> int:
        """The per-slot ready-low flag vector of ``kind`` (``ar`` or ``w``)."""
        v = getattr(cocotb.top, COLLIDE_PROBES[kind]).value
        if not v.is_resolvable:
            raise AssertionError(
                f"CTRL-SLOT-COLLIDE FAIL: {COLLIDE_PROBES[kind]} is unresolvable ({v})"
            )
        return int(v)

    async def _collide(self, slot: SlotModel, kind: str, offset: int) -> None:
        """One primer access, then a lo-word write and a hi-word read ``offset`` clocks apart."""
        chk = "CHK-SLOT-COLLIDE"
        rng = self.collide_rng
        reg = rng.choice(list(slot.regs.values()))
        if kind == "ar":
            await self._read(reg, Access(0, 8), chk)
        else:
            resp = await self._write(reg, Access(0, 8), reg.value, locked=False, fill=0)
            if resp != RESP_OKAY:
                self.mismatches.append(
                    f"{chk} {reg.tag} primer write resp={RESP_NAME.get(resp, resp)} "
                    "on an unlocked slot"
                )
        wacc, racc = Access(0, 4), Access(4, 4)
        data = rng.getrandbits(32) & ~reg.guard_mask
        exp_rd = reg.expect(racc.offset, racc.nbytes)
        fill, moved = self._fill_for(reg, wacc, rng)
        self.stats["inactive_fill_writes"] += moved

        def write():
            return self._master.write_bytes_result(
                reg.addr,
                data.to_bytes(4, "little"),
                size=SIZE_OF[4],
                id=PIPE_WR_ID,
                check_response=False,
            )

        def read():
            return self._master.read_bytes_result(
                reg.addr + racc.offset, 4, size=SIZE_OF[4], id=PIPE_RD_ID, check_response=False
            )

        first, second = (write, read) if offset >= 0 else (read, write)
        self._arm_fill(fill)
        try:
            t1 = cocotb.start_soon(first())
            if offset:
                await ClockCycles(cocotb.top.clk_i, abs(offset))
            t2 = cocotb.start_soon(second())
            where = f"{chk} {reg.tag} [{kind} offset {offset}]"
            try:
                r1 = await with_timeout(t1, COLLIDE_BOUND_NS, "ns")
                r2 = await with_timeout(t2, COLLIDE_BOUND_NS, "ns")
            except Exception as exc:
                raise AssertionError(
                    f"{where}: the write or the read did not answer within {COLLIDE_BOUND_NS} ns"
                ) from exc
        finally:
            self._disarm_fill()
        wres, rres = (r1, r2) if offset >= 0 else (r2, r1)
        reg.apply_write(wacc.offset, wacc.nbytes, data)
        slot.settle()
        self.stats["collide_pairs"] += 1
        got = int.from_bytes(rres.data_bytes, "little") if rres.data_bytes else rres.data
        if wres.resp != RESP_OKAY or rres.resp != RESP_OKAY:
            self.mismatches.append(
                f"{where} write resp={RESP_NAME.get(wres.resp, wres.resp)} read resp="
                f"{RESP_NAME.get(rres.resp, rres.resp)}"
            )
        elif got != exp_rd:
            self.mismatches.append(f"{where} hi-word read 0x{got:08x} != model 0x{exp_rd:08x}")
        await self._read(reg, Access(0, 8), chk)

    async def collide_sweep(self, offsets: tuple[int, ...] = COLLIDE_OFFSETS) -> None:
        """CHK-SLOT-COLLIDE: per slot, a read and a write pending together at its register block.

        Per slot and stalled direction, steps through ``offsets`` until the
        slot's ready-low flag is set; records the offset in ``collide_obs``.
        """
        self.collide_before = {kind: self.stall_seen(kind) for kind in COLLIDE_PROBES}
        bit = {id(slot): k for k, slot in enumerate(self.slots)}
        order = list(self.slots)
        self.collide_rng.shuffle(order)
        for slot in order:
            k = bit[id(slot)]
            for kind in COLLIDE_PROBES:
                hit = None
                tries = 0
                for offset in offsets:
                    tries += 1
                    await self._collide(slot, kind, offset)
                    if self.stall_seen(kind) >> k & 1:
                        hit = offset
                        break
                self.collide_obs.append(
                    {"slot": slot.tag, "kind": kind, "offset": hit, "tries": tries}
                )

    async def pipeline_sweep(self) -> None:
        """CHK-SLOT-PIPE: a write and a read outstanding together at s_axi, per slot.

        One pair holds BREADY and RREADY for longer than a response takes to
        arrive (the hold counts from the request), so both responses wait;
        the other presents W ahead of AW with RREADY held. Overlap is graded
        on the s_axi pins only, not at the slot's own AXI-Lite port.
        """
        order = list(self.slots)
        self.rng.shuffle(order)
        for slot in order:
            await self._pair(
                slot,
                AxiTimingProfile(
                    b_ready_delay=self.rng.randrange(40, 72),
                    r_ready_delay=self.rng.randrange(40, 72),
                ),
                "hold",
            )
            await self._pair(
                slot,
                AxiTimingProfile(
                    aw_delay=self.rng.randrange(1, 5),
                    r_ready_delay=self.rng.randrange(16, 48),
                ),
                "w_first",
            )

    def _refused_access(
        self, slot: SlotModel, reg: RegModel, rng: SepSeededRng | None = None
    ) -> tuple[Access, int]:
        """An access and data that would move the entry if the write were taken.

        Checked on a copy of the slot model with the granule write-back
        applied, so a write the write-back would undo is never chosen.
        """
        rng = rng or self.rng
        for _ in range(256):
            acc = random_access(rng)
            data = rng.getrandbits(8 * acc.nbytes)
            saved = {name: r.value for name, r in slot.regs.items()}
            reg.apply_write(acc.offset, acc.nbytes, data)
            slot.settle()
            moved = any(r.value != saved[name] for name, r in slot.regs.items())
            for name, r in slot.regs.items():
                r.value = saved[name]
            if moved:
                return acc, data
        raise RuntimeError(f"{reg.tag}: no write found that would move the locked entry")

    async def _gate(self, open_window: bool, hold: int = 1) -> None:
        """Write the owner window after ``hold`` clk_i edges (never in ReadOnly).

        Opening writes the pass label 0 first, so a held sample of an earlier
        write never rides into this one.
        """
        await ClockCycles(cocotb.top.clk_i, hold)
        if open_window:
            set_slot_lock_pass(False, self.log)
            open_graded_window(self.graded_owner, self.log)
        else:
            close_graded_window(self.log)

    async def _release(self) -> None:
        """Raise the pass label for two clk_i edges, then close the window."""
        await ClockCycles(cocotb.top.clk_i, 1)
        set_slot_lock_pass(True, self.log)
        await ClockCycles(cocotb.top.clk_i, WINDOW_HOLD_CYCLES)
        set_slot_lock_pass(False, self.log)
        close_graded_window(self.log)

    async def _refused_write(
        self, slot: SlotModel, reg: RegModel, rng: SepSeededRng
    ) -> tuple[int, bool]:
        """One write to a locked entry that would move it if taken.

        Reads the register whole first (graded against the model), then
        writes, grades SLVERR, reads back exactly the written lanes, then
        reads every register of the entry whole (each graded against the
        model). Returns the response code and whether every check of this
        write passed. For a range register the owner window covers the write
        and every read after it while no mismatch is recorded; it closes at
        the first mismatch, and the pass label rises only after every check of
        this write passed.
        """
        acc, data = self._refused_access(slot, reg, rng)
        await self._read(reg, Access(0, 8), "CHK-SLOT-LOCK")
        n_bad = len(self.mismatches)
        gated = self.graded_owner is not None and reg.name in RANGE_REGS and not n_bad

        async def close_on_fail() -> bool:
            nonlocal gated
            if gated and len(self.mismatches) != n_bad:
                await self._gate(False)
                gated = False
            return gated

        if gated:
            await self._gate(True)
        code = await self._write(reg, acc, data, locked=True, rng=rng)
        self._grade_locked_resp(reg, code)
        await close_on_fail()
        await self._read(reg, acc, "CHK-SLOT-LOCK")
        await close_on_fail()
        for other in slot.regs.values():
            await self._read(other, Access(0, 8), "CHK-SLOT-LOCK")
            await close_on_fail()
        passed = len(self.mismatches) == n_bad
        if gated:
            await self._release()
        if passed:
            self.stats[f"locked_kept_{reg.name}"] += 1
        return code, passed

    async def lock_sweep(self, writes_per_entry: int = 4) -> None:
        """CHK-SLOT-LOCK: every filter entry locks, then ignores its writes.

        Per entry: ``writes_per_entry`` refused writes to seeded registers,
        then one refused write to ``START_ADDR`` and one to ``END_ADDR`` drawn
        from ``forced_rng``, so both range registers are refused on every
        entry whatever the seed draws.
        """
        order = [s for s in self.slots if s.is_filter]
        self.rng.shuffle(order)
        for slot in order:
            await self._slot_hole(slot)
            cfg = slot.regs["FILTER_CONFIG"]
            lock = cfg.field("locked")
            lane = lock.lsb // 8
            word = 4 * (lock.lsb // 32)
            acc = self.rng.choice((Access(lane, 1), Access(word, 4), Access(0, 8)))
            data = self._data_for(cfg, acc) | (lock.mask >> (8 * acc.offset))
            resp = await self._write(cfg, acc, data, locked=False)
            if resp != RESP_OKAY:
                self.mismatches.append(
                    f"CHK-SLOT-LOCK {cfg.tag} lock-setting write resp="
                    f"{RESP_NAME.get(resp, resp)}; the entry is unlocked before this write"
                )
            cfg.apply_write(acc.offset, acc.nbytes, data)
            slot.settle()
            got = await self._read(cfg, Access(0, 8), "CHK-SLOT-LOCK")
            slot.locked = got is not None and bool(got & lock.mask)
            for _ in range(writes_per_entry):
                reg = self.rng.choice(list(slot.regs.values()))
                code, _ = await self._refused_write(slot, reg, self.rng)
                slot.lock_resp[RESP_NAME.get(code, str(code))] += 1
                self.stats["locked_writes"] += 1
                await self._read(reg, random_access(self.rng), "CHK-SLOT-LOCK")
            for name in RANGE_REGS:
                code, passed = await self._refused_write(slot, slot.regs[name], self.forced_rng)
                slot.lock_resp[RESP_NAME.get(code, str(code))] += 1
                self.stats["locked_writes"] += 1
                self.stats[f"forced_kept_{name}"] += passed
            # Writing 0 to the lock bit leaves it set (onwrite = woset).
            code = await self._write(cfg, Access(lane, 1), 0, locked=True)
            self._grade_locked_resp(cfg, code)
            slot.lock_resp[RESP_NAME.get(code, str(code))] += 1
            self.stats["locked_clear_writes"] += 1
            for reg in slot.regs.values():
                await self._read(reg, Access(0, 8), "CHK-SLOT-LOCK")
            await self._slot_hole(slot)

    async def _slot_hole(self, slot: SlotModel) -> None:
        """CHK-SLOT-HOLE: read, write and read again a drawn half of the unused word.

        For a locked entry the owner window covers the write and the reads after
        it (``cp_locked_range_write[hole_slverr_kept]``), as for a refused range
        write.
        """
        end = slot.regs["END_ADDR"]
        addr = end.addr + end.width // 8 + 4 * self.hole_rng.randrange(2)
        data = self.hole_rng.getrandbits(32) | 1
        exp_r = expected_unbacked(addr, "r")
        want_w = RESP_SLVERR if slot.locked else expected_unbacked(addr, "w").resp
        state = "locked" if slot.locked else "unlocked"
        n_bad = len(self.mismatches)

        async def access(op: SepAxiOp, what: str) -> None:
            seq = SepAxiAccessSeq(
                f"slot_hole_{slot.bank}{slot.index}",
                op=op,
                addr=addr,
                wdata=data,
                length=4,
                size=SIZE_OF[4],
                allow_ungraded_read_resp=op is SepAxiOp.READ,
                allow_unverified_write_resp=op is SepAxiOp.WRITE,
            )
            await self.test.start_seq(seq)
            if op is SepAxiOp.WRITE:
                got, want = RESP_NAME.get(seq.resp_code, seq.resp_code), RESP_NAME[want_w]
            else:
                got = (
                    f"{RESP_NAME.get(seq.resp_code, seq.resp_code)}/0x{seq.rdata & 0xFFFF_FFFF:08x}"
                )
                want = f"{RESP_NAME[exp_r.resp]}/0x{exp_r.rdata:08x}"
            if got != want:
                self.mismatches.append(
                    f"CHK-SLOT-HOLE {slot.tag} {state} 0x{addr:08x} {what} {got}, expected {want}"
                )

        await access(SepAxiOp.READ, "read before the write")
        gated = slot.locked and self.graded_owner is not None and not self.mismatches
        if gated:
            await self._gate(True)
        await access(SepAxiOp.WRITE, f"write 0x{data:08x}")
        await access(SepAxiOp.READ, "read after the write")
        for reg in slot.regs.values():
            await self._read(reg, Access(0, 8), "CHK-SLOT-HOLE")
        if gated:
            if len(self.mismatches) == n_bad:
                await self._release()
            else:
                await self._gate(False)
        self.stats[f"hole_{state}"] += 1

    def _grade_locked_resp(self, reg: RegModel, code: int) -> None:
        """A write to a locked entry completes SLVERR (filter_ctrl.rdl ``locked``)."""
        if code != RESP_SLVERR:
            self.mismatches.append(
                f"CHK-SLOT-LOCK {reg.tag} write to a locked entry resp="
                f"{RESP_NAME.get(code, code)}, expected SLVERR"
            )

    async def final_walk(self) -> None:
        """CHK-SLOT-FINAL: every register still holds its own model value."""
        order = list(self.regs)
        self.rng.shuffle(order)
        for reg in order:
            await self._read(reg, Access(0, 8), "CHK-SLOT-FINAL")

    # ------------------------------------------------------------------
    # Lock race on the SMN-inbound master
    # ------------------------------------------------------------------
    def _ext_write(self, reg: RegModel, acc: Access, data: int):
        """One SMN-inbound (m_axi) write on ``RACE_ID``; awaitable, response not checked."""
        return self.test.env.ext_axi_agent.driver.axi.write_bytes_result(
            reg.addr + acc.offset,
            (data & ((1 << (8 * acc.nbytes)) - 1)).to_bytes(acc.nbytes, "little"),
            size=SIZE_OF[acc.nbytes],
            id=RACE_ID,
            prot=RACE_PROT,
            attrs={"cache": RACE_AWCACHE},
            check_response=False,
        )

    async def _admit(self, slot: SlotModel, lo: int, hi: int, chk: str) -> None:
        """Program an inbound entry that admits SMN-inbound reads and writes of [lo, hi]."""
        entry = FilterEntry(
            start=lo, end=hi, enabled=True, read_allowed=True, write_allowed=True, allow_ns=True
        )
        for name, data in (
            ("START_ADDR", lo),
            ("END_ADDR", hi),
            ("FILTER_CONFIG", config_word(entry)),
        ):
            reg = slot.regs[name]
            resp = await self._write(reg, Access(0, 8), data, locked=False)
            if resp != RESP_OKAY:
                self.mismatches.append(
                    f"{chk} {reg.tag} admitting write resp={RESP_NAME.get(resp, resp)} on an "
                    "unlocked entry"
                )
            reg.apply_write(0, 8, data)
            slot.settle()
            await self._read(reg, Access(0, 8), chk)

    async def _watch_race(self, obs: dict) -> None:
        """Record the m_axi handshakes: cycle, address and AWCACHE of each AW, cycle of each W."""
        dut = cocotb.top
        cycle = 0
        while True:
            await RisingEdge(dut.clk_i)
            cycle += 1
            if dut.m_axi_awvalid.value == 1 and dut.m_axi_awready.value == 1:
                obs["aw"].append((cycle, int(dut.m_axi_awaddr.value), int(dut.m_axi_awcache.value)))
            if dut.m_axi_wvalid.value == 1 and dut.m_axi_wready.value == 1:
                obs["w"].append(cycle)

    async def _before_lock(self, slot: SlotModel, chk: str) -> None:
        """A write that moves END_ADDR lands while the entry is unlocked."""
        end = slot.regs["END_ADDR"]
        acc, data = self._refused_access(slot, end, self.race_rng)
        res = await self._ext_write(end, acc, data)
        if res.resp != RESP_OKAY:
            self.mismatches.append(
                f"{chk} {end.tag} +{acc.offset}/{acc.nbytes}B write before the lock resp="
                f"{RESP_NAME.get(res.resp, res.resp)}, expected OKAY"
            )
        end.apply_write(acc.offset, acc.nbytes, data)
        slot.settle()
        self.stats["race_before"] += 1
        await self._read(end, Access(0, 8), chk)

    async def _race(self, slot: SlotModel, chk: str) -> None:
        """A lock write with W held, and two writes to the entry queued behind it.

        The lock write strobes only the ``FILTER_CONFIG`` word that holds
        ``locked``. Behind it, on the same ``RACE_ID``: a write of the other
        word that moves ``group_id`` (the ``locked`` lane is not strobed), then a
        write that would move ``START_ADDR``. The writes carry AWCACHE 0b0000
        (Device), and Device writes with one ID to one subordinate keep their
        issue order whatever their addresses (Arm IHI 0022E, A4.3.2, A6.2, A6.4
        and Table A6-1), so both are subsequent to the lock write. The m_axi pins must show both AWs
        accepted before the lock write's W. ``group_id`` has no effect on SEP
        (``hw/ip/axi_filter/regs/filter_ctrl.rdl:61-64``), so the admitting
        entries still admit.
        """
        cfg, start = slot.regs["FILTER_CONFIG"], slot.regs["START_ADDR"]
        lock = cfg.field("locked")
        lock_acc = word_access(lock)
        lock_data = word_data(cfg.value | lock.mask, lock_acc)
        grp = cfg.field("group_id")
        cur = cfg.field_value("group_id")
        new = (cur + 1 + self.race_rng.randrange((grp.mask >> grp.lsb) - 1)) & (grp.mask >> grp.lsb)
        cfg_acc = word_access(grp)
        cfg_data = word_data((cfg.value & ~grp.mask) | (new << grp.lsb), cfg_acc)
        if cfg_acc == lock_acc:
            raise AssertionError(f"{cfg.tag}: locked and group_id share one 32-bit word")
        acc, data = self._refused_access(slot, start, self.race_rng)
        queued = ((cfg, cfg_acc, cfg_data), (start, acc, data))
        hold = self.race_rng.randrange(RACE_W_HOLD[0], RACE_W_HOLD[1] + 1)
        drv = self.test.env.ext_axi_agent.driver.axi.driver
        obs: dict = {"aw": [], "w": [], "hold": hold}
        drv.set_timing(AxiTimingProfile(w_delay=hold))
        watch = cocotb.start_soon(self._watch_race(obs))
        try:
            lock_wr = cocotb.start_soon(self._ext_write(cfg, lock_acc, lock_data))
            tasks = [cocotb.start_soon(self._ext_write(*q)) for q in queued]
            lock_res = await lock_wr
            results = [await t for t in tasks]
        finally:
            watch.kill()
            drv.set_timing(AxiTimingProfile())
        where = f"{chk} {slot.tag} [W hold {hold}]"
        aw, w = obs["aw"], obs["w"]
        want_addr = [cfg.addr + lock_acc.offset] + [r.addr + a.offset for r, a, _ in queued]
        shape = (
            len(aw) >= 3
            and w
            and [x[1] for x in aw[:3]] == want_addr
            and all(x[2] == RACE_AWCACHE for x in aw[:3])
            and aw[2][0] < w[0]
        )
        if not shape:
            self.mismatches.append(
                f"{where} m_axi AW handshakes (cycle, addr, awcache) {aw[:3]}, first W at "
                f"{w[0] if w else None}; the lock write and the two writes after it were not "
                "all accepted with AWCACHE 0b0000 before the lock write's W"
            )
        else:
            obs["lead"] = w[0] - aw[2][0]
        if lock_res.resp != RESP_OKAY:
            self.mismatches.append(
                f"{where} lock write resp={RESP_NAME.get(lock_res.resp, lock_res.resp)}, "
                "expected OKAY on an unlocked entry"
            )
        cfg.apply_write(lock_acc.offset, lock_acc.nbytes, lock_data)
        slot.settle()
        slot.locked = True
        want = RESP_SLVERR
        for (reg, a, _), res in zip(queued, results):
            if res.resp != want:
                self.mismatches.append(
                    f"{where} {reg.tag} +{a.offset}/{a.nbytes}B write after the lock write "
                    f"resp={RESP_NAME.get(res.resp, res.resp)}, expected {RESP_NAME[want]}"
                )
        self.stats["race_pairs"] += 1
        self.race_obs.append(obs)
        for reg in slot.regs.values():
            await self._read(reg, Access(0, 8), chk)

    async def lock_race_sweep(self, chk: str = "CHK-SLOT-LOCKRACE") -> None:
        """Lock every filter entry on m_axi with writes to the entry queued behind the lock.

        Two drawn inbound entries admit the filter registers to m_axi; every
        other entry first takes a write that moves END_ADDR, then the race.
        The two admitting entries race last, each while the other admits.
        """
        regs = [r for s in self.slots if s.is_filter for r in s.regs.values()]
        lo = min(r.addr for r in regs)
        hi = max(r.addr + r.width // 8 for r in regs) - 1
        inbound = [s for s in self.slots if s.bank == "infilt"]
        self.race_rng.shuffle(inbound)
        admit = inbound[:2]
        for slot in admit:
            await self._admit(slot, lo, hi, chk)
        order = [s for s in self.slots if s.is_filter and s not in admit]
        self.race_rng.shuffle(order)
        for slot in order:
            await self._before_lock(slot, chk)
            await self._race(slot, chk)
        for slot in admit:
            await self._race(slot, chk)

    def lock_codes(self) -> Counter:
        total: Counter = Counter()
        for slot in self.slots:
            total.update(slot.lock_resp)
        return total
