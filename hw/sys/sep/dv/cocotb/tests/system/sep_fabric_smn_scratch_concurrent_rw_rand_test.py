# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMN inbound reads and writes in flight together at the two scratch register banks.

RANDCFG. The CPU is held and the SMN inbound master (m_axi) is the only master
in the graded traffic. Four write streams and four read streams run together.
Each stream is a closed loop of single 4-byte accesses with its own AXI ID, a
drawn gap of 0 to 3 clocks before each access, and a drawn bank (cold or warm)
per access. The first access of a stream has no gap and a fixed bank, so both
banks get a write and a read at once.

Data model. Write stream k and read stream k share two words in each bank. A
stream never takes the word that its partner has open, and the other word of
the pair is then free, so no stream waits for its partner. A read therefore
never overlaps a write of its word and has one legal value: the last value
written there. Every written value is random, not zero and used once, so a read
after a lost or misplaced write fails. A write stream prefers a word that was
read since its last write, and a read stream one that was not, so most writes
are read back before the next write of the word; the rest are counted
(unread_writes). AxCACHE is 0 (Device Non-bufferable), so the B
response comes from the register (IHI 0022 Issue E, A4.4).

Before the streams, every word is read at its reset value, written and read
back. After them, every word is read again.

Checkers:
  CHK-SMN-SCRATCH-DONE     every access gets its response. No specification
                           states a latency, so the limit is a bench limit; an
                           expiry ends the leaf and prints every open access
                           with its age.
  CHK-SMN-SCRATCH-RESP     every response is OKAY (memory_map.adoc,
                           "Units Unreachable from the Inbound Port": the
                           inbound port serves the scratch register page).
  CHK-SMN-SCRATCH-DATA     every read returns the last value written to its
                           word, or the reset value before the first write
                           (sep_scratch.rdl: sw=rw, reset 0).
  CTRL-SMN-SCRATCH-REACH   each stream accessed every word of its pairs.
  CTRL-SMN-SCRATCH-OVERLAP the m_axi pins show clocks with four writes and
                           four reads open, and clocks with a write and a read
                           open in each bank.

no_cpu / +skip_fuse_sense: the scratch banks hold no fuse content.
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, Combine, SimTimeoutError, with_timeout
from env.sep_chk_log import SepChkLog
from env.sep_filter_model import FilterEntry
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock
from seq_lib.sep_all_master_traffic_seq import SMN, Values
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank
from seq_lib.sep_outbound_contention_seq import PinWatch

BANKS = tuple(RegBlock(f"SEP_SCRATCH_WRAP_SCRATCH_{bank}") for bank in ("COLD", "WARM"))
WARM_BASE = BANKS[1].addr("SCRATCH_0_")
PAIRS = 4  # one write stream and one read stream each
WORDS = 2 * PAIRS  # per bank
ACCESSES = 5000  # per stream
MAX_GAP_CLKS = 3
# At most eight accesses are open and no other master uses the banks, so this
# leaves 500 clocks for each open access even when they are served in turn.
RESPONSE_CLKS = 4000
FAIL_LINES = 8  # FAIL lines printed per check before the total


@dataclass(eq=False)
class Word:
    addr: int
    value: int  # the last value written, or the reset value
    held: bool = False  # an access to the word is open
    unread: bool = False  # written since its last read


class NoResponse(Exception):
    """The access on this AXI ID passed ``RESPONSE_CLKS``."""


def overlap_clocks(pins: PinWatch) -> tuple[int, int]:
    """Clocks with all streams' accesses open, and with a write and a read open in each bank.

    An access is open from its first VALID clock to its response handshake,
    both included. The responses of an AXI ID answer its requests in order.
    """
    steps: Counter[tuple[int, int, int]] = Counter()  # (clock, channel, bank) -> change
    channels = ((pins.aw, pins.aw_stalls, pins.b), (pins.ar, pins.ar_stalls, pins.r))
    for ch, (accepted, stalled, answered) in enumerate(channels):
        banks: dict[int, deque[int]] = {}  # AXI ID -> banks of its accepted requests
        for clk, axid, addr in accepted:
            bank = int(addr >= WARM_BASE)
            steps[clk, ch, bank] += 1
            banks.setdefault(axid, deque()).append(bank)
        for clk, _, addr in stalled:
            bank = int(addr >= WARM_BASE)
            steps[clk, ch, bank] += 1
            steps[clk + 1, ch, bank] -= 1
        for clk, axid, *_ in answered:
            steps[clk + 1, ch, banks[axid].popleft()] -= 1
    full = both_banks = 0
    is_open: Counter[tuple[int, int]] = Counter()
    for clk in range(pins.cycles + 1):
        for ch in range(2):
            for bank in range(2):
                is_open[ch, bank] += steps[clk, ch, bank]
        full += all(is_open[ch, 0] + is_open[ch, 1] == PAIRS for ch in range(2))
        both_banks += min(is_open.values()) > 0
    return full, both_banks


@pyuvm.test()
class sep_fabric_smn_scratch_concurrent_rw_rand_test(sep_base_test):
    """Concurrent SMN reads and writes of the scratch banks all complete with the right data."""

    required_evidence = ("CHK-SMN-SCRATCH-DONE", "CHK-SMN-SCRATCH-RESP", "CHK-SMN-SCRATCH-DATA")

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.chk = SepChkLog(self, self.get_type_name(), seed)
        self.rng = SepSeededRng(seed)
        self.values = Values(SepSeededRng(self.rng.getrandbits(64)))
        self.banks = [
            [Word(bank.addr(f"SCRATCH_{i}_"), bank.reset32(f"SCRATCH_{i}_")) for i in range(WORDS)]
            for bank in BANKS
        ]
        self.open: dict[int, tuple[int, str]] = {}  # AXI ID -> (start clock, description)
        self.done: Counter[str] = Counter()
        self.bad: Counter[str] = Counter()
        self.reached: set[tuple[bool, int]] = set()
        self.longest = 0
        self.overwritten = 0  # writes replaced before any read of them

        await self.bring_up_no_cpu()
        self.suppress_host_axi_transaction_info()
        self.axi = self.env.ext_axi_agent.driver.axi
        for part in (self.axi.driver.backend.read_if, self.axi.driver.backend.write_if):
            part.log.setLevel("WARNING")
        await self._open_filter()
        self.pins = PinWatch(SMN).start()
        try:
            await self._traffic()
        except NoResponse as exc:
            self._report_no_response(exc.args[0])
        self._report()

    async def _open_filter(self) -> None:
        entry = FilterEntry(
            start=self.banks[0][0].addr,
            end=self.banks[-1][-1].addr + 7,
            enabled=True,
            read_allowed=True,
            write_allowed=True,
            allow_ns=True,
        )
        await SepFilterBank(self, "in").program(0, entry)

    # ---- traffic -------------------------------------------------------
    async def _traffic(self) -> None:
        words = [word for bank in self.banks for word in bank]
        for word in words:
            await self._access(word, False, 0)
            await self._access(word, True, 0)
            await self._access(word, False, 0)
        streams = [(pair, wr) for wr in (True, False) for pair in range(PAIRS)]
        await Combine(
            *[
                cocotb.start_soon(
                    self._stream(pair, wr, axid, SepSeededRng(self.rng.getrandbits(64)))
                )
                for axid, (pair, wr) in enumerate(streams, start=1)
            ]
        )
        for word in words:
            await self._access(word, False, 0)

    async def _stream(self, pair: int, wr: bool, axid: int, rng: SepSeededRng) -> None:
        for n in range(ACCESSES):
            gap = rng.randrange(MAX_GAP_CLKS + 1)
            bank = rng.choice(self.banks)
            if n == 0:
                # The first accesses go out together, with a write and a read in each bank.
                gap, bank = 0, self.banks[pair % 2]
            if gap:
                await ClockCycles(cocotb.top.clk_i, gap)
            mine = bank[pair::PAIRS]
            free = [w for w in mine if not w.held]
            word = rng.choice([w for w in free if w.unread != wr] or free)
            word.held = True
            await self._access(word, wr, axid)
            word.held = False
            self.reached.add((wr, word.addr))

    async def _access(self, word: Word, wr: bool, axid: int) -> None:
        """One 4-byte access, with its response and read data graded."""
        op = "write" if wr else "read"
        kw = {
            "size": 2,
            "id": axid,
            "check_response": False,
            "timeout_ns": int(2 * RESPONSE_CLKS * self.cfg.sys_clk_period_ns),
            "attrs": {"cache": 0},
        }
        if wr:
            data = self.values.word()
            coro = self.axi.write_bytes_result(word.addr, data.to_bytes(4, "little"), **kw)
        else:
            coro = self.axi.read_bytes_result(word.addr, 4, **kw)
        start = self.pins.cycles
        self.open[axid] = (start, f"op={op} addr=0x{word.addr:08x} id={axid}")
        try:
            res = await with_timeout(coro, int(RESPONSE_CLKS * self.cfg.sys_clk_period_ns), "ns")
        except SimTimeoutError:
            raise NoResponse(axid) from None
        del self.open[axid]
        self.done[op] += 1
        self.longest = max(self.longest, self.pins.cycles - start)
        where = {"bus": SMN, "op": op, "addr": f"0x{word.addr:08x}", "id": axid}
        if res.resp != 0:
            self._fail("SMN-SCRATCH-RESP", **where, exp="OKAY", got=res.resp)
        elif wr:
            self.overwritten += word.unread
            word.value, word.unread = data, True
        else:
            word.unread = False
            got = int.from_bytes(res.data_bytes, "little")
            if got != word.value:
                exp = f"0x{word.value:08x}"
                self._fail("SMN-SCRATCH-DATA", **where, exp=exp, got=f"0x{got:08x}")

    # ---- verdict -------------------------------------------------------
    def _fail(self, name: str, **fields) -> None:
        self.bad[name] += 1
        if self.bad[name] <= FAIL_LINES:
            self.chk.ok(name, False, **fields)

    def _report_no_response(self, axid: int) -> None:
        start, what = self.open[axid]
        now = self.pins.cycles
        self.chk.ok(
            "SMN-SCRATCH-DONE",
            False,
            completed=self.done.total(),
            bus=SMN,
            access=what,
            exp="a_response",
            got="none",
            age=now - start,
            limit=RESPONSE_CLKS,
            open=[f"{text} age={now - clk}" for clk, text in self.open.values()],
        )
        self.chk.finish()

    def _report(self) -> None:
        words = len(BANKS) * WORDS
        issued = {"write": PAIRS * ACCESSES + words, "read": PAIRS * ACCESSES + 3 * words}
        self.chk.ok(
            "SMN-SCRATCH-DONE",
            self.done == issued,
            bus=SMN,
            writes=self.done["write"],
            reads=self.done["read"],
            exp_writes=issued["write"],
            exp_reads=issued["read"],
            longest_clks=self.longest,
            limit=RESPONSE_CLKS,
        )
        for name, fields in (
            ("SMN-SCRATCH-RESP", {"accesses": self.done.total()}),
            ("SMN-SCRATCH-DATA", {"reads": self.done["read"], "unread_writes": self.overwritten}),
        ):
            self.chk.ok(name, not self.bad[name], bus=SMN, **fields, failed=self.bad[name])
        self.chk.ctrl(
            "SMN-SCRATCH-REACH",
            len(self.reached) == 2 * words,
            stream_words=len(self.reached),
            exp=2 * words,
        )
        clocks, both_banks = (0, 0) if self.pins.xz else overlap_clocks(self.pins)
        self.chk.ctrl(
            "SMN-SCRATCH-OVERLAP",
            clocks > 0 and both_banks > 0 and not self.pins.xz,
            bus=SMN,
            writes=PAIRS,
            reads=PAIRS,
            clocks=clocks,
            both_banks_clocks=both_banks,
            xz=self.pins.xz[:1],
        )
        self.chk.finish()
