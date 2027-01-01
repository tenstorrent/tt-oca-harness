# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Concurrent and back-to-back AXI-Lite accesses on the SEP system CSR register blocks.

Each register block behind ``sep_system_csr`` (``filter_ctrl_reg``,
``alias_remap_reg``, ``output_remap_reg``, ``sep_cpu_ctrl_reg``) is a PeakRDL
AXI-Lite slave. It holds one AR, one AW and one W in input registers,
dispatches one access per cycle and keeps up to two accesses in flight. A
master with a store and a load outstanding together, or with two stores back
to back, presents a block a second request while the first is still held.
This sequence drives those shapes on every block and grades the register
contract only:

* every response is OKAY;
* a concurrent read of a register that no access in flight writes returns the
  last value written to it;
* a concurrent read of the register that the write in flight writes returns the
  value before that write or the value of that write;
* after the traffic, a serial read of each written register returns the last
  value written to it, compared under its RDL R/W mask;
* ``restore`` writes the RDL reset to a register that holds another value, and
  the register then reads its RDL reset.

Shapes per block. Every access is single beat, AxSIZE 2 (4 bytes), AxCACHE 0,
ID 0, and BREADY and RREADY are never held low.

* pair a: a lone write to register A, then a write to A and a read of
  register B issued together;
* pair b: a lone read of A, then a write to A and a read of B issued together;
* back-to-back: a write to A and a write to B issued together, so the second
  AW is presented before the first B response.

Pairs a and b run four times per block, with AR held 0, 1, 2 and 3 cycles
after AW and W (``AR_OFFSETS``, a fixed sweep, not drawn). The offset is the
distance at the master port from the first AWVALID and WVALID cycle to the
first ARVALID cycle.

On ``s_axi`` the CPU LSU holds a second access to an 8-byte word while one is
outstanding to it, so A and B are registers in different 8-byte words there.
A block that is one 8-byte word (each AP and STEE output-remap region) runs on
``m_axi`` instead, through an inbound filter window, with A, B and the read on
the same word. No text orders that read against the write in flight, so which of
the two legal values it returned is logged as INFO-CSR-CONC-RD and not graded.

CTRL-CSR-CONC-OVERLAP is a reach control at the master port. For each pair the
AR handshake comes before the B handshake and the AW handshake comes before
the R handshake; for back-to-back writes the second AW handshake comes before
the first B handshake. A master that serializes the accesses fails it. ARVALID
of each pair rises exactly the pair's offset after AWVALID and after WVALID;
another distance fails.

Values come from ``SepSeededRng`` inside each register's R/W mask, and each
write differs from the value the register holds. The write of each pair differs
from the last write of a separately read B, and the first back-to-back write
from the second, in a bit that the compare of B covers, so B fails if it takes
or returns the data of the other write. A serial read, a write and a
serial readback of B and of A come first, so the held value is known and the
concurrent reads of B are graded against a write that landed. The lone write
before pair a, and the first back-to-back write on a one-word block, are
overwritten before a readback, so no readback grades their loss.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import AxiTimingProfile
from sep_reg_meta import (
    INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0,
    SEP_CPU_CTRL,
    RegBlock,
)

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_fabric_csr_bank_seq import (
    ALIAS_BASE,
    ALIAS_END,
    ALIAS_END_MASK,
    ALIAS_REGIONS,
    ALIAS_START,
    ALIAS_START_MASK,
    ALIAS_STRIDE,
    AP_BASE,
    FILTER_END_ADDR,
    FILTER_START_ADDR,
    FILTER_STRIDE,
    INFILT_BASE,
    INFILT_ENTRIES,
    OUTFILT_BASE,
    OUTFILT_ENTRIES,
    REMAP_ATTRS,
    REMAP_OFFSET_LO_MASK,
    REMAP_REGIONS,
    REMAP_STRIDE,
    STEE_BASE,
)

RESP_OKAY = 0
M32 = 0xFFFF_FFFF
AR_OFFSETS = (0, 1, 2, 3)
# Bounds each access of a pair so a stalled block fails with its name instead
# of hanging the leaf. A healthy system CSR access retires in well under this.
ACCESS_TIMEOUT_NS = 20_000
AX_ATTRS = {"cache": 0}
AX_ID = 0
LSU = "s_axi"
EXT = "m_axi"

# filter_ctrl.rdl start_addr/end_addr: hardware writes rounded values back
# into both fields only when start and end land in the same granule, and the
# largest granule is 4 KB. The words driven here are 4 KB aligned, and the top
# bit of the low word is 0 in every START value and 1 in every END value, so
# the two never share a granule and each reads back as written.
_FILTER_GRANULE = 0x1000
_FILTER_ADDR_MASK = INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0.mask32("START_ADDR") & ~(
    _FILTER_GRANULE - 1
)
_FILTER_SPLIT_BIT = 1 << (_FILTER_ADDR_MASK.bit_length() - 1)
_FILTER_WORD_MASK = _FILTER_ADDR_MASK & ~_FILTER_SPLIT_BIT
_OUTPUT_REMAP_ATTRS_RESET_LO = RegBlock("OUTPUT_REMAP").reset32("REGION_REGION_ATTRS")


@dataclass(frozen=True)
class CsrReg:
    """One 32-bit register word: its address, the R/W bits driven, and fixed bits."""

    name: str
    addr: int
    mask: int
    fixed: int = 0
    reset: int = 0

    @property
    def cmp_mask(self) -> int:
        return (self.mask | self.fixed) & M32

    def draw(self, rng: SepSeededRng, held: int | None) -> int:
        """A value inside ``mask`` (plus ``fixed``) that differs from ``held``."""
        value = (rng.getrandbits(32) & self.mask) | self.fixed
        if held is not None and (value & self.mask) == (held & self.mask):
            value ^= self.mask
        return value


@dataclass(frozen=True)
class CsrBlock:
    """One register block: the bus it is driven on and the registers used."""

    label: str
    bus: str
    wr_a: CsrReg
    wr_b: CsrReg
    rd: CsrReg

    @property
    def separate_read(self) -> bool:
        return self.rd.addr != self.wr_a.addr


def _filter_block(bank: str, base: int, idx: int) -> CsrBlock:
    entry = base + idx * FILTER_STRIDE
    start = CsrReg("START_ADDR_lo", entry + FILTER_START_ADDR, _FILTER_WORD_MASK)
    end = CsrReg("END_ADDR_lo", entry + FILTER_END_ADDR, _FILTER_WORD_MASK, fixed=_FILTER_SPLIT_BIT)
    return CsrBlock(f"{bank}[{idx}]", LSU, start, end, end)


def fabric_lsu_blocks() -> list[CsrBlock]:
    """Alias-remap regions and both filter banks: two 8-byte words each, on ``s_axi``."""
    blocks = []
    for idx in range(ALIAS_REGIONS):
        region = ALIAS_BASE + idx * ALIAS_STRIDE
        start = CsrReg("REGION_START_lo", region + ALIAS_START, ALIAS_START_MASK)
        end = CsrReg("REGION_END_lo", region + ALIAS_END, ALIAS_END_MASK)
        blocks.append(CsrBlock(f"alias[{idx}]", LSU, start, end, end))
    blocks += [_filter_block("outfilt", OUTFILT_BASE, i) for i in range(OUTFILT_ENTRIES)]
    blocks += [_filter_block("infilt", INFILT_BASE, i) for i in range(INFILT_ENTRIES)]
    return blocks


def fabric_ext_blocks() -> list[CsrBlock]:
    """AP and STEE output-remap regions: one 8-byte word each, on ``m_axi``."""
    blocks = []
    for bank, base in (("ap", AP_BASE), ("stee", STEE_BASE)):
        for idx in range(REMAP_REGIONS):
            attrs = CsrReg(
                "REGION_ATTRS_lo",
                base + idx * REMAP_STRIDE + REMAP_ATTRS,
                REMAP_OFFSET_LO_MASK,
                reset=_OUTPUT_REMAP_ATTRS_RESET_LO,
            )
            blocks.append(CsrBlock(f"{bank}[{idx}]", EXT, attrs, attrs, attrs))
    return blocks


def ext_window(blocks: list[CsrBlock]) -> tuple[int, int]:
    """The inclusive address range ``m_axi`` needs for ``blocks``."""
    addrs = [blk.wr_a.addr for blk in blocks]
    return min(addrs), max(addrs) + 3


def cpu_ctrl_block() -> CsrBlock:
    """``sep_cpu_ctrl_reg``: SEP_SW_DEBUG and TIMEOUT_COUNT_DMA, different 8-byte words."""
    dbg = CsrReg(
        "SEP_SW_DEBUG",
        SEP_CPU_CTRL.addr("SEP_SW_DEBUG"),
        SEP_CPU_CTRL.mask32("SEP_SW_DEBUG"),
        reset=SEP_CPU_CTRL.reset32("SEP_SW_DEBUG"),
    )
    # The only field of TIMEOUT_COUNT_DMA is named `reserved` in the RDL, which
    # mask32() drops; mask32_all() keeps it (sw=rw storage).
    cnt = CsrReg(
        "TIMEOUT_COUNT_DMA",
        SEP_CPU_CTRL.addr("TIMEOUT_COUNT_DMA"),
        SEP_CPU_CTRL.mask32_all("TIMEOUT_COUNT_DMA"),
        reset=SEP_CPU_CTRL.reset32("TIMEOUT_COUNT_DMA"),
    )
    return CsrBlock("cpu_ctrl", LSU, dbg, cnt, cnt)


def _hi(sig) -> bool:
    try:
        return int(sig.value) == 1
    except ValueError:
        return False


class _PortHandshakes:
    """First VALID and handshake cycles of each channel at one AXI master port."""

    _CHANNELS = (
        ("aw", "awvalid", "awready"),
        ("w", "wvalid", "wready"),
        ("ar", "arvalid", "arready"),
        ("b", "bvalid", "bready"),
        ("r", "rvalid", "rready"),
    )

    def __init__(self, prefix: str) -> None:
        top = cocotb.top
        self._sig = {
            ch: (getattr(top, f"{prefix}_{v}"), getattr(top, f"{prefix}_{r}"))
            for ch, v, r in self._CHANNELS
        }
        self.hs: dict[str, list[int]] = {ch: [] for ch, _, _ in self._CHANNELS}
        self.first_valid: dict[str, int] = {}
        self._cycle = 0
        self._task = cocotb.start_soon(self._run())

    async def _run(self) -> None:
        while True:
            await RisingEdge(cocotb.top.clk_i)
            self._cycle += 1
            for ch, (valid, ready) in self._sig.items():
                if _hi(valid):
                    self.first_valid.setdefault(ch, self._cycle)
                    if _hi(ready):
                        self.hs[ch].append(self._cycle)

    def stop(self) -> None:
        self._task.kill()

    def first(self, ch: str, n: int = 0) -> int | None:
        seen = self.hs[ch]
        return seen[n] if len(seen) > n else None


class SepCsrConcRw:
    """Drives the concurrent and back-to-back shapes on each block and grades them."""

    def __init__(self, test, seed: int) -> None:
        self.test = test
        self.rng = SepSeededRng(seed)
        self.model: dict[int, int] = {}
        self.blocks = 0
        self.pairs = 0
        self.b2b = 0
        self.same_word_reads = 0

    # -- bus access ------------------------------------------------------------

    def _master(self, bus: str):
        """The VIP master sequence behind the agent of ``bus``.

        The SEP AXI driver completes one item before it takes the next, so two
        accesses are never in flight together through the sequencer. The VIP
        drives each channel from its own queue, so two coroutines on the master
        sequence do overlap.
        """
        env = self.test.env
        agent = env.axi_agent if bus == LSU else env.ext_axi_agent
        seq = getattr(getattr(agent, "driver", None), "axi", None)
        if seq is None or not hasattr(seq, "write_bytes_result"):
            raise RuntimeError(
                f"no VIP master sequence behind the {bus} agent; the concurrent CSR "
                f"accesses cannot overlap"
            )
        drv = getattr(seq, "driver", None)
        if drv is None or not hasattr(drv, "set_timing"):
            raise RuntimeError(f"no VIP master driver with set_timing() on {bus}")
        return seq, drv

    async def _serial(self, bus: str, label: str, op: str, reg: CsrReg, value: int = 0) -> int:
        seq = SepAxiAccessSeq(
            f"csr_conc_{op}",
            op=SepAxiOp.WRITE if op == "wr" else SepAxiOp.READ,
            addr=reg.addr,
            wdata=value & M32,
            length=4,
            size=2,
            axi_id=AX_ID,
            attrs=AX_ATTRS,
        )
        start = self.test.start_seq if bus == LSU else self.test.start_ext_seq
        await start(seq)
        if seq.resp_code != RESP_OKAY:
            raise AssertionError(
                f"CHK-CSR-CONC-RW FAIL: {label} serial {op} of {reg.name} @0x{reg.addr:08x} "
                f"on {bus} resp={seq.resp_code}, expected OKAY"
            )
        return seq.rdata & M32

    async def _write(self, blk: CsrBlock, reg: CsrReg) -> None:
        value = reg.draw(self.rng, self.model.get(reg.addr))
        await self._serial(blk.bus, blk.label, "wr", reg, value)
        self.model[reg.addr] = value

    async def _readback(self, blk: CsrBlock, reg: CsrReg, step: str) -> int:
        got = await self._serial(blk.bus, blk.label, "rd", reg)
        exp = self.model[reg.addr]
        m = reg.cmp_mask
        if got & m != exp & m:
            raise AssertionError(
                f"CHK-CSR-CONC-RW FAIL: {blk.label} {step}: serial readback of {reg.name} "
                f"@0x{reg.addr:08x} is 0x{got:08x}, last write 0x{exp:08x} (mask 0x{m:08x})"
            )
        return got

    async def _drain(self) -> None:
        # The completion events fire on the handshake edge; two more edges let
        # the port sampler record that edge before it stops.
        await ClockCycles(cocotb.top.clk_i, 2)

    # -- shapes ------------------------------------------------------------------

    async def _pair(self, blk: CsrBlock, kind: str, ar_offset: int) -> tuple[str, str]:
        a, rd = blk.wr_a, blk.rd
        held = self.model[a.addr]
        value = a.draw(self.rng, held)
        rd_exp = self.model[rd.addr] if blk.separate_read else None
        while rd_exp is not None and (value ^ rd_exp) & rd.cmp_mask == 0:
            value = a.draw(self.rng, held)
        mst, drv = self._master(blk.bus)
        tag = f"{blk.label} pair {kind} ar+{ar_offset}"
        ports = _PortHandshakes(blk.bus)
        # A non-zero ar_delay counts clock edges from this call. AWVALID and WVALID
        # rise on the first one, so ARVALID rises ar_delay - 1 cycles after them.
        drv.set_timing(AxiTimingProfile(ar_delay=ar_offset + 1 if ar_offset else 0))
        try:
            wr = cocotb.start_soon(
                mst.write_bytes_result(
                    a.addr,
                    value.to_bytes(4, "little"),
                    size=2,
                    id=AX_ID,
                    check_response=False,
                    timeout_ns=ACCESS_TIMEOUT_NS,
                    allow_timeout=True,
                    attrs=AX_ATTRS,
                )
            )
            rdt = cocotb.start_soon(
                mst.read_bytes_result(
                    rd.addr,
                    4,
                    size=2,
                    id=AX_ID,
                    check_response=False,
                    timeout_ns=ACCESS_TIMEOUT_NS,
                    allow_timeout=True,
                    attrs=AX_ATTRS,
                )
            )
            wres = await wr
            rres = await rdt
            await self._drain()
        finally:
            drv.set_timing(AxiTimingProfile())
            ports.stop()

        late = [n for n, res in (("write", wres), ("read", rres)) if res.timed_out]
        if late:
            raise AssertionError(
                f"CHK-CSR-CONC-RW FAIL: {tag}: {' and '.join(late)} did not complete "
                f"within {ACCESS_TIMEOUT_NS} ns"
            )
        if wres.resp != RESP_OKAY or rres.resp != RESP_OKAY:
            raise AssertionError(
                f"CHK-CSR-CONC-RW FAIL: {tag}: write {a.name} resp={wres.resp}, read "
                f"{rd.name} resp={rres.resp}, expected OKAY for both"
            )
        aw, ar, b, r = (ports.first(ch) for ch in ("aw", "ar", "b", "r"))
        if None in (aw, ar, b, r) or not (ar < b and aw < r):
            raise AssertionError(
                f"CTRL-CSR-CONC-OVERLAP FAIL: {tag}: master handshakes aw={aw} ar={ar} "
                f"b={b} r={r}; the write and the read were not outstanding together"
            )
        v_aw, v_w, v_ar = (ports.first_valid.get(ch) for ch in ("aw", "w", "ar"))
        valids = f"first VALID aw={v_aw} w={v_w} ar={v_ar}"
        if v_w != v_aw or v_ar - v_aw != ar_offset:
            raise AssertionError(
                f"CTRL-CSR-CONC-OVERLAP FAIL: {tag}: {valids}; ARVALID did not rise "
                f"{ar_offset} cycles after AWVALID and WVALID"
            )
        self.test.logger.info(
            "CTRL-CSR-CONC-OVERLAP PASS: %s aw=%d ar=%d b=%d r=%d (ar<b and aw<r) %s",
            tag,
            aw,
            ar,
            b,
            r,
            valids,
        )
        overlap = f"{kind}{ar_offset}:aw={aw},ar={ar},b={b},r={r}"
        self.model[a.addr] = value
        rdata = int.from_bytes(bytes(rres.data_bytes)[:4], "little")
        if rd_exp is None:
            m = rd.cmp_mask
            if rdata & m not in (held & m, value & m):
                raise AssertionError(
                    f"CHK-CSR-CONC-RW FAIL: {tag}: concurrent read of {rd.name} "
                    f"@0x{rd.addr:08x} returned 0x{rdata:08x}, neither the value before the "
                    f"write in flight 0x{held:08x} nor its value 0x{value:08x}"
                )
            self.same_word_reads += 1
            self.test.logger.info(
                "INFO-CSR-CONC-RD %s: read of %s returned 0x%08x, the value %s the write in "
                "flight (before 0x%08x, written 0x%08x)",
                tag,
                rd.name,
                rdata,
                "before" if rdata & m == held & m else "of",
                held,
                value,
            )
        elif rdata & rd.cmp_mask != rd_exp & rd.cmp_mask:
            raise AssertionError(
                f"CHK-CSR-CONC-RW FAIL: {tag}: concurrent read of {rd.name} @0x{rd.addr:08x} "
                f"returned 0x{rdata:08x}, last write 0x{rd_exp:08x} (no access in flight "
                f"writes it)"
            )
        else:
            self.test.logger.info(
                "CHK-CSR-CONC-RW PASS: %s: concurrent read of %s returned 0x%08x, last write "
                "0x%08x, write in flight 0x%08x (mask 0x%08x)",
                tag,
                rd.name,
                rdata,
                rd_exp,
                value,
                rd.cmp_mask,
            )
        await self._readback(blk, a, f"after pair {kind} ar+{ar_offset}")
        self.pairs += 1
        return f"{kind}{ar_offset}:{v_ar - v_aw}", overlap

    async def _back_to_back(self, blk: CsrBlock) -> str:
        a, b = blk.wr_a, blk.wr_b
        x1 = a.draw(self.rng, self.model[a.addr])
        x2 = b.draw(self.rng, x1 if b.addr == a.addr else self.model[b.addr])
        while (x1 ^ x2) & b.cmp_mask == 0:
            x1 = a.draw(self.rng, self.model[a.addr])
        mst, _drv = self._master(blk.bus)
        tag = f"{blk.label} back-to-back"
        ports = _PortHandshakes(blk.bus)
        try:
            tasks = [
                cocotb.start_soon(
                    mst.write_bytes_result(
                        reg.addr,
                        value.to_bytes(4, "little"),
                        size=2,
                        id=AX_ID,
                        check_response=False,
                        timeout_ns=ACCESS_TIMEOUT_NS,
                        allow_timeout=True,
                        attrs=AX_ATTRS,
                    )
                )
                for reg, value in ((a, x1), (b, x2))
            ]
            res = [await t for t in tasks]
            await self._drain()
        finally:
            ports.stop()
        if any(x.timed_out for x in res):
            raise AssertionError(
                f"CHK-CSR-CONC-RW FAIL: {tag}: a write did not complete within "
                f"{ACCESS_TIMEOUT_NS} ns"
            )
        if any(x.resp != RESP_OKAY for x in res):
            raise AssertionError(
                f"CHK-CSR-CONC-RW FAIL: {tag}: write resps {[x.resp for x in res]}, expected OKAY"
            )
        aw2, b1 = ports.first("aw", 1), ports.first("b")
        if aw2 is None or b1 is None or not aw2 < b1:
            raise AssertionError(
                f"CTRL-CSR-CONC-OVERLAP FAIL: {tag}: second AW handshake {aw2}, first B "
                f"handshake {b1}; the second write was not issued before the first response"
            )
        self.test.logger.info(
            "CTRL-CSR-CONC-OVERLAP PASS: %s aw2=%d b1=%d (second AW before first B)",
            tag,
            aw2,
            b1,
        )
        self.model[a.addr] = x1
        self.model[b.addr] = x2
        for reg in dict.fromkeys((a, b)):
            await self._readback(blk, reg, "after back-to-back writes")
        self.b2b += 1
        return f"b2b:aw2={aw2},b1={b1}"

    async def run_block(self, blk: CsrBlock) -> None:
        """Pairs a and b at each AR offset, then the back-to-back writes, on one block."""
        for reg in dict.fromkeys((blk.wr_b, blk.wr_a)):
            self.model[reg.addr] = await self._serial(blk.bus, blk.label, "rd", reg)
            await self._write(blk, reg)
            await self._readback(blk, reg, "setup")
        gaps = []
        overlaps = []
        for ar_offset in AR_OFFSETS:
            await self._write(blk, blk.wr_a)
            for kind in ("a", "b"):
                gap, overlap = await self._pair(blk, kind, ar_offset)
                gaps.append(gap)
                overlaps.append(overlap)
        overlaps.append(await self._back_to_back(blk))
        self.blocks += 1
        read = (
            f"concurrent reads of {blk.rd.name} returned its last write"
            if blk.separate_read
            else "same-word concurrent reads returned the value before or of the write in flight"
        )
        written = " ".join(
            f"{reg.name}=0x{self.model[reg.addr]:08x}"
            for reg in dict.fromkeys((blk.wr_a, blk.wr_b))
        )
        self.test.logger.info(
            "CHK-CSR-CONC-RW PASS: %s on %s: pairs a/b at ar offsets %s and back-to-back "
            "writes, every response OKAY, %s, serial readback equals the last write (%s); "
            "master AR-minus-AW VALID cycles %s",
            blk.label,
            blk.bus,
            ",".join(str(d) for d in AR_OFFSETS),
            read,
            written,
            " ".join(gaps),
        )
        self.test.logger.info(
            "CTRL-CSR-CONC-OVERLAP PASS: %s on %s: each pair had AR before B and AW before R, "
            "and the second back-to-back AW came before the first B (master handshake "
            "cycles %s)",
            blk.label,
            blk.bus,
            " ".join(overlaps),
        )

    async def restore(self, blocks: list[CsrBlock]) -> None:
        """Write each driven register back to its RDL reset on ``s_axi`` and read it.

        A register that already reads its reset value takes another value first,
        so a restore write that does not land fails.
        """
        for blk in blocks:
            for reg in dict.fromkeys((blk.wr_a, blk.wr_b)):
                m = reg.cmp_mask
                where = f"{blk.label} restore of {reg.name} @0x{reg.addr:08x}"
                pre = await self._serial(LSU, blk.label, "rd", reg)
                if pre & m == reg.reset & m:
                    await self._serial(LSU, blk.label, "wr", reg, reg.reset ^ reg.mask)
                    pre = await self._serial(LSU, blk.label, "rd", reg)
                    if pre & m == reg.reset & m:
                        raise AssertionError(
                            f"CHK-CSR-CONC-RW FAIL: {where}: still reads 0x{pre:08x}, its RDL "
                            f"reset, after a write of 0x{reg.reset ^ reg.mask:08x}"
                        )
                await self._serial(LSU, blk.label, "wr", reg, reg.reset)
                got = await self._serial(LSU, blk.label, "rd", reg)
                if got & m != reg.reset & m:
                    raise AssertionError(
                        f"CHK-CSR-CONC-RW FAIL: {where}: reads 0x{got:08x} after a write of its "
                        f"RDL reset 0x{reg.reset:08x} (before 0x{pre:08x})"
                    )
                self.test.logger.info(
                    "CHK-CSR-CONC-RW PASS: %s: 0x%08x -> 0x%08x (RDL reset)", where, pre, got
                )

    def summary(self, expected_blocks: int) -> None:
        """One count line; a run that graded fewer blocks than planned fails."""
        exp_pairs = expected_blocks * 2 * len(AR_OFFSETS)
        if (self.blocks, self.pairs, self.b2b) != (expected_blocks, exp_pairs, expected_blocks):
            raise AssertionError(
                f"CHK-CSR-CONC-RW FAIL: graded {self.blocks} blocks, {self.pairs} pairs, "
                f"{self.b2b} back-to-back pairs; planned {expected_blocks}, {exp_pairs}, "
                f"{expected_blocks}"
            )
        self.test.logger.info(
            "CHK-CSR-CONC-RW PASS: %d register blocks, %d concurrent write/read pairs "
            "(ar offsets %s) and %d back-to-back write pairs graded; %d same-word "
            "concurrent reads returned the value before or of the write in flight",
            self.blocks,
            self.pairs,
            ",".join(str(d) for d in AR_OFFSETS),
            self.b2b,
            self.same_word_reads,
        )
        self.test.logger.info(
            "CTRL-CSR-CONC-OVERLAP PASS: %d overlap gates held (%d concurrent pairs, "
            "%d back-to-back pairs)",
            self.pairs + self.b2b,
            self.pairs,
            self.b2b,
        )
