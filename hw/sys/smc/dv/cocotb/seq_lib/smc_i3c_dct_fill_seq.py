# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Fill Device Characteristic Table entries on every I3C instance and read them back.

`DCT_structure.rdl` makes every DCT field read-only to software; the controller
writes one entry per target it assigns a dynamic address to. This sequence puts
fourteen pin-level targets on the bus of each of the six instances
(`smc_i3c_target_model.py`), queues one ENTDAA command per instance, the last
before the first ENTDAA ends, and compares every entry written with what the
target that won that round sent and holds.

**Address order.** One command with `DEV_COUNT` 14 assigns from consecutive DAT
entries: the target of round N takes the address of entry `DEV_INDEX` + N - 1.
`DEV_INDEX` is 0, 1 and 2 on two instances each. All sixteen DAT entries of an
instance hold different addresses, the entries outside the command included, so a
round that reads the entry of another round, or that counts from entry 0 instead
of `DEV_INDEX`, gives an address the compare refuses.

**Index.** `DCT_SECTION_OFFSET.TABLE_INDEX` ("Index to DCT used during ENTDAA")
is checked to read 0 first, so the assignments belong in entries 0 to 13. No
document states where a second command continues, so each instance runs one.

**Expected values.** `index.adoc` of the wrapper states the layout: `PID_HI`
holds PID[47:16], `PID_LO` PID[15:0], and `DYNAMIC_ADDRESS` the address in bits
7:1 with its odd parity in bit 0. The Provisional ID, BCR and DCR come from the
target's own record and the address is the one the target accepted from the bus.
The open-drain arbitration lets the lowest identity win each round, so the
targets take the DAT entries in ascending order of their identity.

**Values.** Every instance has its own targets, and no identity and no dynamic
address is used twice across the six, so an entry read from another instance's
table, or from another index, does not match. The targets of an instance come in
pairs with complementary PID, BCR and DCR, and the addresses in complementary
pairs, so each declared bit of the entry, the parity bit included, is 0 in one
entry and 1 in another (asserted when the plan is built).

**Bench contention guard.** The bench forms the bus level of I3C1 to I3C5 as the
AND of the controller's and the targets' pulls, which stands for the pad only
while the controller does not drive it high against a target. The sequence stops
when that happens with SCL high, and requires samples on which a target pulled.
This guards the bus model; it grades no documented property of the controller.

**Second pass.** `memmap.adoc` states that window slot 16 + n aliases entry n,
and `oca_i3c_wrap.rdl` that DCT writes are dropped. After the first pass all
four words of entry 0 are written on every instance, and the entries are read
again through the aliasing slots and compared with the same expected values.
"""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import ClockCycles

from .smc_addr_map import smc_addr, smc_indexed_addr
from .smc_i3c_entdaa_multi_target_test_seq import (
    DCT_ENTRY_BYTES,
    DCT_FIELDS,
    ERR_SUCCESS,
    SmcI3cHostSeq,
    dct_addr,
    entdaa_command,
    expected_dct,
    response_fields,
)
from .smc_i3c_target_model import (
    BROADCAST_ADDR,
    CCC_ENTDAA,
    I3cTarget,
    OpenDrainPads,
    SmcI3cPadTargetModel,
    SmcI3cTargetModel,
)
from .smc_pad_table import pad_index

NUM_I3C = smc_addr("SMC_TOP_OCA_I3C_WRAP_I3C_CSR_DCT_NUM")
#: Even: the targets come in complementary pairs. DEV_COUNT[29:26] of the HCI
#: Address Assignment command holds at most 15.
TARGETS_PER_INSTANCE = 14
#: Entries of a DAT, all of them programmed (memmap.adoc).
DAT_ENTRIES = 16
#: DEV_INDEX of the ENTDAA of each instance: its targets take DAT entries from here on.
DEV_INDEX = tuple(inst % (DAT_ENTRIES - TARGETS_PER_INSTANCE + 1) for inst in range(NUM_I3C))
#: Window slot that aliases entry 0 (memmap.adoc).
ALIAS_SLOT = 16
#: DCT_SECTION_OFFSET.TABLE_INDEX is bits 23:19 (oca_i3c_wrap.adoc).
TABLE_INDEX_SHIFT = 19
TABLE_INDEX_MASK = 0x1F
#: Addresses a target can be given: 0x08 to 0x77 without the ones the I3C
#: specification keeps free because they are one bit away from 7'h7E.
ASSIGNABLE = tuple(a for a in range(0x08, 0x78) if a not in (0x3E, 0x5E, 0x6E, 0x76))
#: Written to the read-only entry 0, one word each.
DROPPED_WORDS = (0xA5C3_1E7B, 0x5A3C_E184, 0xFFFF_FFFF, 0x0F1E_2D3C)
#: Constant of the generator that spreads the identities; not the run's seed.
PLAN_CONSTANT = 0x1C3
#: Bound of the wait for the six assignments, in steps of WAIT_STEP core clocks.
WAIT_STEPS = 1000
WAIT_STEP = 200


def _entry_bits(target: I3cTarget, addr: int) -> int:
    """The declared fields of one DCT entry packed at their RDL positions."""
    want = expected_dct(target, addr)
    return sum(want[name] << lsb for name, (_msb, lsb) in DCT_FIELDS.items())


DCT_DECLARED_MASK = sum(((1 << (msb - lsb + 1)) - 1) << lsb for msb, lsb in DCT_FIELDS.values())


def build_plan() -> list[tuple[list[I3cTarget], list[int]]]:
    """Per instance: its targets in the order they win, and the address of each DAT entry."""
    rng = random.Random(PLAN_CONSTANT)
    pairs = [(a, a ^ 0x7F) for a in ASSIGNABLE if a < a ^ 0x7F and a ^ 0x7F in ASSIGNABLE]
    rng.shuffle(pairs)
    plan = []
    for inst in range(NUM_I3C):
        identities: list[int] = []
        addrs: list[int] = []
        for _ in range(TARGETS_PER_INSTANCE // 2):
            identity = rng.getrandbits(64)
            identities += [identity, identity ^ ((1 << 64) - 1)]
            addrs += pairs.pop()
        identities.sort()
        rng.shuffle(addrs)
        targets = [
            I3cTarget(
                name=f"i{inst}t{n}",
                pid=identity >> 16,
                bcr=(identity >> 8) & 0xFF,
                dcr=identity & 0xFF,
            )
            for n, identity in enumerate(identities)
        ]
        assert _both_values(targets, addrs), f"I3C{inst}: an entry bit never changes value"
        plan.append((targets, addrs))
    every_id = [t.daa_id for targets, _addrs in plan for t in targets]
    every_addr = [a for _targets, addrs in plan for a in addrs]
    assert len(set(every_id)) == len(every_id) == NUM_I3C * TARGETS_PER_INSTANCE
    assert len(set(every_addr)) == len(every_addr) == NUM_I3C * TARGETS_PER_INSTANCE
    return plan


def dat_tables(plan: list[tuple[list[I3cTarget], list[int]]]) -> list[list[int]]:
    """Per instance the addresses of all DAT entries: the plan's from DEV_INDEX on.

    The entries the command does not name hold addresses no target may be given.
    """
    used = {a for _targets, addrs in plan for a in addrs}
    spare = [a for a in ASSIGNABLE if a not in used]
    tables = []
    for first, (_targets, addrs) in zip(DEV_INDEX, plan):
        below = [spare.pop() for _ in range(first)]
        above = [spare.pop() for _ in range(DAT_ENTRIES - first - len(addrs))]
        tables.append(below + addrs + above)
    every = [a for table in tables for a in table]
    assert len(set(every)) == len(every) == NUM_I3C * DAT_ENTRIES
    return tables


def _both_values(targets: list[I3cTarget], addrs: list[int]) -> bool:
    """True when every declared entry bit is 1 in some entry and 0 in another."""
    ones, zeros = 0, 0
    for target, addr in zip(targets, addrs):
        bits = _entry_bits(target, addr)
        ones |= bits
        zeros |= ~bits
    return ones == DCT_DECLARED_MASK and zeros & DCT_DECLARED_MASK == DCT_DECLARED_MASK


class smc_i3c_dct_fill_seq(SmcI3cHostSeq):
    """Assign fourteen targets on every I3C instance and grade the DCT entries they fill."""

    def __init__(self, name: str = "smc_i3c_dct_fill_seq") -> None:
        super().__init__(name)
        self.plan = build_plan()
        self.dat = dat_tables(self.plan)
        pads = OpenDrainPads()
        self.models: list[SmcI3cTargetModel] = [
            SmcI3cTargetModel(targets)
            if inst == 0
            else SmcI3cPadTargetModel(targets, inst, pad_index(f"I3C[{inst}] SDA"), pads)
            for inst, (targets, _addrs) in enumerate(self.plan)
        ]
        self.assigned = 0
        self.entries_checked = 0
        self.alias_entries_checked = 0

    async def _wait_all_stopped(self) -> None:
        for _ in range(WAIT_STEPS):
            self._check_no_contention()
            if all(model.stops for model in self.models):
                return
            await ClockCycles(cocotb.top.clk_smc_i, WAIT_STEP)
        raise AssertionError(
            f"no STOP on the buses of instances "
            f"{[i for i, m in enumerate(self.models) if not m.stops]} within "
            f"{WAIT_STEPS * WAIT_STEP} core clocks of the ENTDAA commands; assignments so far per "
            f"instance {[len(m.daa_rounds) for m in self.models]}"
        )

    def _check_no_contention(self) -> None:
        for model in self.models:
            if isinstance(model, SmcI3cPadTargetModel):
                assert model.high_against_pull == 0, (
                    f"bench contention guard: I3C{model.inst} drove SDA pad {model.sda_pad} high "
                    f"on {model.high_against_pull} of {model.pull_samples} samples with SCL high "
                    f"while a target pulled it low, so the bus level of the bench is not the pad's"
                )

    def _pull_samples(self) -> dict[str, int]:
        """The samples the contention guard judged, per instance; none may be zero."""
        samples = {
            f"I3C{model.inst}": model.pull_samples
            for model in self.models
            if isinstance(model, SmcI3cPadTargetModel)
        }
        assert len(samples) == NUM_I3C - 1 and all(samples.values()), (
            f"bench contention guard: samples with a target pulling SDA low and SCL high per "
            f"instance {samples}; the guard judged nothing on an instance with none"
        )
        return samples

    def _check_assignment(self, inst: int, resp: int) -> None:
        targets, addrs = self.plan[inst]
        model = self.models[inst]
        fields = response_fields(resp)
        assert fields == (ERR_SUCCESS, inst + 1, 0), (
            f"I3C{inst}: ENTDAA response 0x{resp:08x} carries error status 0x{fields[0]:x}, TID "
            f"{fields[1]} and data length {fields[2]}; {len(targets)} targets answered a "
            f"dev_count of {len(targets)}, so it succeeds with TID {inst + 1} and no device left"
        )
        want = [(target.name, addr, True) for target, addr in zip(targets, addrs)]
        assert model.daa_rounds == want, (
            f"I3C{inst}: assignment rounds {model.daa_rounds}; the lowest identity wins each "
            f"round and takes the next DAT entry from DEV_INDEX {DEV_INDEX[inst]} on, so they are "
            f"{want}"
        )
        assert model.cccs == [CCC_ENTDAA], (
            f"I3C{inst}: broadcast CCCs {[hex(c) for c in model.cccs]}; one ENTDAA was queued"
        )
        answered = [
            len(h.acked_by) for h in model.headers if (h.addr, h.rnw) == (BROADCAST_ADDR, 1)
        ]
        assert answered == list(range(len(targets), -1, -1)), (
            f"I3C{inst}: targets answering each 7'h7E read header: {answered}; each round takes "
            f"one target out and the last header is unanswered"
        )
        assert model.controller_low_in_id == 0, (
            f"I3C{inst}: the controller pulled SDA low on {model.controller_low_in_id} of the ID "
            f"bits its targets sent"
        )
        self.assigned += len(model.daa_rounds)

    async def _check_entry(self, inst: int, entry: int, slot: int) -> None:
        target = self.plan[inst][0][entry]
        assert target.dynamic_addr is not None, f"target {target.name} holds no address"
        want = expected_dct(target, target.dynamic_addr)
        got = await self.read_dct(inst, slot)
        assert got == want, (
            f"I3C{inst} DCT slot {slot} (entry {entry}, 0x{dct_addr(inst, slot, 0):08x}) reads "
            f"{ {k: hex(v) for k, v in got.items()} }; the target that won round {entry} on that "
            f"bus, '{target.name}', sent PID 0x{target.pid:012x}, BCR 0x{target.bcr:02x}, DCR "
            f"0x{target.dcr:02x} and holds 0x{target.dynamic_addr:02x}, so it holds "
            f"{ {k: hex(v) for k, v in want.items()} }"
        )

    async def body(self) -> None:
        instances = range(NUM_I3C)
        for inst in instances:
            section = await self.csr_read(
                f"I3C{inst}_DCT_SECTION",
                smc_indexed_addr(
                    "SMC_TOP_OCA_I3C_WRAP_I3C_CSR_I3CBASE_DCT_SECTION_OFFSET_BASE_ADDR", inst
                ),
            )
            index = (section >> TABLE_INDEX_SHIFT) & TABLE_INDEX_MASK
            assert index == 0, (
                f"I3C{inst}: DCT_SECTION_OFFSET reads 0x{section:08x}, TABLE_INDEX {index}; its "
                f"reset value is 0 and nothing wrote it"
            )
            await self.bring_up(inst)
            for entry, addr in enumerate(self.dat[inst]):
                await self.set_dynamic_address(inst, entry, addr)
        for model in self.models:
            model.start()
        for inst in instances:
            command = entdaa_command(DEV_INDEX[inst], TARGETS_PER_INSTANCE, inst + 1)
            await self.queue(inst, "ENTDAA", command)
        ended = [inst for inst, model in enumerate(self.models) if model.stops]
        assert not ended, (
            f"the ENTDAA of instances {ended} ended before the last of the {NUM_I3C} commands was "
            f"queued, so the assignments did not all run together"
        )
        await self._wait_all_stopped()
        for inst in instances:
            self._check_assignment(inst, await self.response(inst, "ENTDAA"))
        for model in self.models:
            await model.stop()
        self._check_no_contention()
        pull_samples = self._pull_samples()
        assert self.assigned == NUM_I3C * TARGETS_PER_INSTANCE, (
            f"{self.assigned} targets were assigned an address, expected "
            f"{NUM_I3C * TARGETS_PER_INSTANCE}"
        )

        for entry in range(TARGETS_PER_INSTANCE):
            for inst in instances:
                await self._check_entry(inst, entry, entry)
                self.entries_checked += 1
        cocotb.log.info(
            "CHK-I3C-DCT-CONTENT: ENTDAA with dev_count %d and DEV_INDEX %s ran on all %d I3C "
            "instances and %d "
            "targets took the address of their DAT entry; each of the %d DCT entries read back "
            "(entries 0 to %d of every instance) holds the PID, BCR and DCR the winner of that "
            "round sent and the address it accepted with its odd parity; bench contention guard: "
            "no SDA pad was driven high on the samples with SCL high and a target pulling, %s",
            TARGETS_PER_INSTANCE,
            DEV_INDEX,
            NUM_I3C,
            self.assigned,
            self.entries_checked,
            TARGETS_PER_INSTANCE - 1,
            pull_samples,
        )

        for inst in instances:
            for word, data in enumerate(DROPPED_WORDS):
                await self.csr_write(f"I3C{inst}_DCT0_W{word}_WR", dct_addr(inst, 0, word), data)
        for entry in range(TARGETS_PER_INSTANCE):
            for inst in instances:
                await self._check_entry(inst, entry, ALIAS_SLOT + entry)
                self.alias_entries_checked += 1
        cocotb.log.info(
            "CHK-I3C-DCT-ALIAS-CONTENT: after a write to all %d words of DCT entry 0 on every "
            "instance, window slots %d to %d of all %d instances read the content of entries 0 "
            "to %d (%d entries compared), so the slots alias and the writes were dropped",
            DCT_ENTRY_BYTES // 4,
            ALIAS_SLOT,
            ALIAS_SLOT + TARGETS_PER_INSTANCE - 1,
            NUM_I3C,
            TARGETS_PER_INSTANCE - 1,
            self.alias_entries_checked,
        )
        for inst in instances:
            await self.restore(inst, DAT_ENTRIES)
