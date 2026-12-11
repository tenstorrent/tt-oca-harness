# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""CPU-LSU register accesses with AXI attributes, exclusive pairs, bursts, held responses, and the
alias base walk.

RAND-REP, no_cpu on ``lsu_stub_all_live`` with ``+skip_fuse_sense``. Master:
the CPU-LSU master on ``s_axi``. Targets: ``SW_RESET_N`` of the reset
controller and one drawn ``scratch_cold`` word of the system peripherals
(``hw/sys/sep/regs/sep.rdl``, ``sep_reset_ctrl`` and ``sep_scratch_wrap``).

Contract:

* A single-beat register write and read carry their AXI attributes without a
  change in meaning: AxQOS, AxREGION, AxCACHE, AxPROT[2] and AxUSER[11:4] are
  attributes, and a register region answers a single-beat access
  (``hw/sys/sep/doc/memory_map.adoc``, Single-Beat Register Access). The write
  answers OKAY and the read answers OKAY with the written value, under the
  register field mask (``sep_reset_ctrl.rdl`` ``SW_RESET_N``, sw=rw;
  ``sep_scratch.rdl`` ``SCRATCH``, sw=rw).
* An exclusive read (ARLOCK = 1) and an exclusive write (AWLOCK = 1) with the
  same ID and no other access between them, to a register target without
  exclusive support, both answer OKAY and the write lands (AMBA AXI protocol
  specification (IHI 0022), A7.2 exclusive accesses: a slave without exclusive
  support answers OKAY and performs the write). No SEP document states
  exclusive support at a register target, so an EXOKAY answer fails the check.
* With BREADY or RREADY held low on ``s_axi``, nine single-beat accesses on
  three IDs to one target each complete after the release with their own
  response, and every write lands (IHI 0022, A3.2.1: a source holds VALID
  until READY; ``memory_map.adoc``, Single-Beat Register Access). The targets are a word block of SRAM and one plain-storage register
  of the Secure DMA, the watchdog, the crypto block (HMAC), the SPI host, the
  reset controller (its RDL reset value), a scratch word and the eFuse shim
  (its RDL reset value).
* ``SEP_LOCAL_BASE_ADDR`` stores each legal value written to it
  (``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl``, sw=rw, legal
  values 0xD000_0000 to 0xFFFF_FFFF).

Checkers:
  CHK-CSRATTR-SINGLE  per target, two passes with complementary attributes
                      (pass B carries AxQOS, AxREGION, AxCACHE and
                      AxUSER[11:4] of pass A inverted): the write answers OKAY,
                      the read answers OKAY and returns the written value under
                      the field mask. The reset controller passes also set
                      AxPROT[2]. The reset controller value is the RDL reset
                      value of ``SW_RESET_N``, so the write leaves every engine
                      reset as it was.
  CHK-CSRATTR-EXCL    per target, the exclusive read returns the stored value
                      with OKAY, the exclusive write answers OKAY, and a normal
                      read then returns the value of the exclusive write.
  CHK-CSRATTR-HOLD    per target, under a held BREADY: nine writes answer OKAY;
                      under a held RREADY: nine reads answer OKAY with the
                      written value (the SRAM words each hold their own value),
                      under the field mask. The Secure DMA, watchdog, crypto and
                      SPI host registers are then written back to their RDL
                      reset value and read back.
  CHK-CSRATTR-BASE    for each legal base value of a walk, the write of
                      ``SEP_LOCAL_BASE_ADDR`` answers OKAY and the read returns
                      the value; the reset value 0xD000_0000 is written back and
                      read back after each value. The walk sets each base bit 0
                      to 27 alone over 0xD000_0000, then 0xE000_0000 and
                      0xF000_0000; bits 30 and 31 are 1 in every legal value.
Controls (not counted):
  CTRL-CSRATTR-ATTR   the AW, W and AR handshakes on ``s_axi`` of each attribute
                      access carry the drawn AxQOS, AxREGION, AxCACHE, AxPROT
                      and AxUSER (and WUSER).
  CTRL-CSRATTR-LOCK   the AR and AW handshakes of each exclusive pair carry
                      ARLOCK = 1 and AWLOCK = 1.
  CTRL-CSRATTR-HOLD   during each hold no B (or R) handshake occurs on
                      ``s_axi``, VALID waits with READY low for at least half
                      the hold window, and after the release each of the three
                      IDs has three handshakes.
  CTRL-CSRATTR-BURST  each burst returns its own responses: one B beat with the
                      ID of a write, and for a read as many R beats as the burst
                      has, with that ID and RLAST on the last beat only.
Logged, not graded:
  OBS-CSRATTR-BURST   the response codes of 1-byte INCR bursts of 129 to 256
                      beats and of 16-beat WRAP bursts to unused offsets of each
                      target window. Register regions support single-beat
                      transactions only, and the later beats of a burst to a
                      register region may be answered with errors or reach other
                      registers (``memory_map.adoc``, Single-Beat Register
                      Access), so no response is stated. The burst offsets hold
                      no register: the reset controller window holds only
                      ``SW_RESET_N`` at offset 0, and the scratch registers end at
                      offset 0xF8.
  OBS-CSRATTR-QOS-USER  the drawn attribute values; no SEP document states a use
                      of AxQOS, AxREGION, AxCACHE or AxUSER[11:4] at these
                      targets.

The watchdog clock runs at 8 core clocks per period, so the queued watchdog
accesses finish inside the hold bounds; the hold is a stimulus window bounded
at HOLD_BOUND clocks. Every access has a bounded completion wait, so a target that never answers a
burst fails the leaf. The walk restores the reset base before the next value, and
the leaf ends with the reset base.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge, with_timeout
from env.sep_axi_chan_mon import SepAxiChanMon, SepAxiReadyHold
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL, SEP_RESET_CTRL, RegBlock, sym

TEST = "sep_fabric_csr_attr_walk_test"

SCRATCH = RegBlock("SEP_SCRATCH_WRAP_SCRATCH_COLD")
N_SCRATCH = 8
RST_ADDR = SEP_RESET_CTRL.addr("SW_RESET_N")
RST_VALUE = SEP_RESET_CTRL.reset32("SW_RESET_N")
RST_MASK = SEP_RESET_CTRL.mask32("SW_RESET_N")
BASE_ADDR = SEP_CPU_CTRL.addr("SEP_LOCAL_BASE_ADDR")
BASE_RESET = SEP_CPU_CTRL.reset("SEP_LOCAL_BASE_ADDR")
BASE_MASK = SEP_CPU_CTRL.mask("SEP_LOCAL_BASE_ADDR")
# The walk: each bit 0 to 27 alone over the reset value, then the other two
# legal values of bits 31:28 (sep_cpu_ctrl.rdl: legal 0xD000_0000-0xFFFF_FFFF).
BASE_WALK = tuple(BASE_RESET | (1 << k) for k in range(28)) + (0xE000_0000, 0xF000_0000)

# Unused offsets of each 4 KiB window for the bursts: 1-byte beats, so a 256-beat
# INCR burst at 0xF00 ends at 0xFFF and stays inside the window and its 4 KiB page.
BURST_OFFSET = 0xF00
WRAP_OFFSET = 0xF40
WRAP_BEATS = 16
INCR_BEATS = (129, 256)

INCR, WRAP = 1, 2
OKAY, EXOKAY = 0, 1
RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
PROT_RST = 0b110  # AxPROT[2] set; bit 1 (NS) as the LSU default
ACCESS_NS = 200_000
FOLLOW_BOUND = 4_000
LOCK_ID = 5

# Response-ready hold: one plain-storage register per register target (the
# storage gate of sep_reg_bit_bash_seq admits each), and the top 4 KiB of SRAM.
SRAM_HOLD_BASE = sym("SEP_SRAM_MEM_BASE_ADDR") + sym("SEP_SRAM_MEM_SIZE") - 0x1000
HOLD_REGS = (
    ("dma_csr", RegBlock("SECURE_DMA"), "SRC_ADDR_LO"),
    ("wdt", RegBlock("WDT_TIMER"), "WDOG_BARK_THOLD"),
    ("crypto", RegBlock("HMAC"), "INTR_ENABLE"),
    ("io", RegBlock("SPI_CONTROLLER"), "CSID"),
)
SHIM = RegBlock("SEP_EXTERNAL_EFUSE_SHIM_CTRL")
SHIM_REG = "EFUSE_BANK_INIT_TIME"
# Three accesses on each of three IDs: no ID reaches the four transactions per
# ID that the crossbar accepts, so all nine can be outstanding at once.
HOLD_IDS_N = 3
HOLD_PER_ID = 3
HOLD_CLK = 256
HOLD_BOUND = 8_000
# The watchdog registers cross into the watchdog clock domain; at 8 core clocks
# per watchdog clock nine queued accesses finish inside the hold bounds.
WDT_CLK_RATIO = 8


class _Cfg:
    """Every drawn value of the leaf, from one seeded stream."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.scratch_idx = rng.randrange(0, N_SCRATCH)
        self.scratch_addr = SCRATCH.addr(f"SCRATCH_{self.scratch_idx}_")
        self.scratch_mask = SCRATCH.mask32(f"SCRATCH_{self.scratch_idx}_")
        qos = rng.randrange(1, 15)
        region = rng.randrange(2, 15)
        cache = 0b1100 | rng.randrange(0, 4)
        user = rng.randrange(1, 0xFF)
        attr_a = {"qos": qos, "region": region, "cache": cache, "user": (user << 4) | 0xF}
        attr_b = {
            "qos": qos ^ 0xF,
            "region": region ^ 0xF,
            "cache": cache ^ 0xF,
            "user": ((user ^ 0xFF) << 4) | 0xF,
        }
        self.attrs = (attr_a, attr_b)
        self.scratch_data = tuple(rng.getrandbits(32) & self.scratch_mask for _ in range(2))
        self.excl_data = rng.getrandbits(32) & self.scratch_mask
        self.ids = tuple(rng.randrange(0, 8) for _ in range(2))
        len_a = rng.randrange(INCR_BEATS[0], INCR_BEATS[1] + 1)
        len_b = (((len_a - 1) ^ 0x7F) & 0xFF) + 1
        self.burst_beats = (len_a, len_b)
        self.burst_ids = tuple(rng.randrange(0, 8) for _ in range(2))
        pool = list(range(8))
        self.hold_ids = tuple(pool.pop(rng.randrange(0, len(pool))) for _ in range(HOLD_IDS_N))
        n = HOLD_IDS_N * HOLD_PER_ID
        self.hold_sram = tuple(rng.getrandbits(32) for _ in range(n))
        self.hold_scratch = rng.getrandbits(32) & self.scratch_mask
        self.hold_values = {
            name: rng.randrange(1, block.mask32(reg) + 1) for name, block, reg in HOLD_REGS
        }

    def draw_line(self) -> str:
        a, b = self.attrs
        return (
            f"seed={self.seed} scratch=SCRATCH_{self.scratch_idx}_@0x{self.scratch_addr:08x} "
            f"attr_a=qos:{a['qos']:#x},region:{a['region']:#x},cache:{a['cache']:#x},"
            f"user:{a['user']:#05x} attr_b=qos:{b['qos']:#x},region:{b['region']:#x},"
            f"cache:{b['cache']:#x},user:{b['user']:#05x} ids={self.ids} "
            f"burst_beats={self.burst_beats} burst_ids={self.burst_ids} "
            f"hold_ids={self.hold_ids} hold_values="
            + ",".join(f"{k}:0x{v:08x}" for k, v in self.hold_values.items())
        )

    def hold_targets(self) -> list[tuple]:
        """(name, addresses, mask, values, reset or None) per target of the hold leg.

        A target with a reset value gets it written back after the leg."""
        n = HOLD_IDS_N * HOLD_PER_ID
        sram = tuple(SRAM_HOLD_BASE + 8 * k for k in range(n))
        out = [("sram", sram, 0xFFFF_FFFF, self.hold_sram, None)]
        for name, block, reg in HOLD_REGS:
            v = self.hold_values[name]
            out.append(
                (name, (block.addr(reg),) * n, block.mask32(reg), (v,) * n, block.reset32(reg))
            )
        out.append(("reset_ctrl", (RST_ADDR,) * n, RST_MASK, (RST_VALUE,) * n, None))
        out.append(
            ("scratch", (self.scratch_addr,) * n, self.scratch_mask, (self.hold_scratch,) * n, None)
        )
        shim = SHIM.reset32(SHIM_REG)
        out.append(
            ("efuse_shim", (SHIM.addr(SHIM_REG),) * n, SHIM.mask32(SHIM_REG), (shim,) * n, None)
        )
        return out


@pyuvm.test()
class sep_fabric_csr_attr_walk_test(sep_base_test):
    """Register accesses with attributes, exclusive pairs, bursts and the alias base walk."""

    required_evidence = (
        "CHK-CSRATTR-SINGLE",
        "CHK-CSRATTR-EXCL",
        "CHK-CSRATTR-HOLD",
        "CHK-CSRATTR-BASE",
    )

    # ---- access primitives ---------------------------------------------------
    def _axi(self):
        return self.env.axi_agent.driver.axi

    async def _wait(self, ev, what: str):
        try:
            await with_timeout(ev.wait(), ACCESS_NS, "ns")
        except Exception as exc:
            raise AssertionError(f"{what}: no completion within {ACCESS_NS} ns") from exc
        if ev.data is None:
            raise AssertionError(f"{what}: the master dropped the access")
        return ev.data

    async def _write(self, addr: int, value: int, size: int, axi_id: int, **kw) -> int:
        data = value.to_bytes(size, "little")
        ev = self._axi().init_write(
            address=addr, data=data, awid=axi_id, size=size.bit_length() - 1, **kw
        )
        raw = await self._wait(ev, f"write @0x{addr:08x}")
        return worst_resp(getattr(raw, "resp", None))

    async def _read(self, addr: int, size: int, axi_id: int, **kw) -> tuple[int, int]:
        ev = self._axi().init_read(
            address=addr, length=size, arid=axi_id, size=size.bit_length() - 1, **kw
        )
        raw = await self._wait(ev, f"read @0x{addr:08x}")
        data = bytes(getattr(raw, "data", b"") or b"")
        return worst_resp(getattr(raw, "resp", None)), int.from_bytes(data[:size], "little")

    async def _ax_seen(self, ch: str, addr: int, seen: dict) -> None:
        """Record the attributes of the first ``ch`` (aw or ar) handshake on ``s_axi``
        at ``addr``; bounded by FOLLOW_BOUND clocks, ``seen`` stays empty on a timeout."""
        top = cocotb.top

        def pin(f: str):
            return self.rd(getattr(top, f"s_axi_{ch}{f}"), allow_unknown=True)

        for _ in range(FOLLOW_BOUND):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if pin("valid") == 1 and pin("ready") == 1 and pin("addr") == addr:
                for f in ("len", "burst", "lock", "cache", "prot", "qos", "region", "user"):
                    seen[f] = pin(f)
                return

    async def _w_seen(self, seen: dict) -> None:
        """Record WUSER of the first W handshake on ``s_axi``; bounded by FOLLOW_BOUND."""
        top = cocotb.top
        for _ in range(FOLLOW_BOUND):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if (
                self.rd(top.s_axi_wvalid, allow_unknown=True) == 1
                and self.rd(top.s_axi_wready, allow_unknown=True) == 1
            ):
                seen["wuser"] = self.rd(top.s_axi_wuser, allow_unknown=True)
                return

    # ---- single-beat attribute passes -----------------------------------------
    async def _attr_pass(self, name, addr, mask, value, attr, prot, axi_id) -> list[str]:
        fails: list[str] = []
        kw = dict(attr)
        if prot is not None:
            kw["prot"] = prot
        aw: dict = {}
        ar: dict = {}
        watch = cocotb.start_soon(self._ax_seen("aw", addr, aw))
        wwatch = cocotb.start_soon(self._w_seen(aw))
        bresp = await self._write(addr, value, 4, axi_id, wuser=attr["user"], **kw)
        await watch
        await wwatch
        watch = cocotb.start_soon(self._ax_seen("ar", addr, ar))
        rresp, got = await self._read(addr, 4, axi_id, **kw)
        await watch
        ctrl_ok = (
            all(s.get(f) == attr[f] for s in (aw, ar) for f in ("qos", "region", "cache", "user"))
            and aw.get("wuser") == attr["user"]
        )
        if prot is not None:
            ctrl_ok = ctrl_ok and aw.get("prot") == prot and ar.get("prot") == prot
        ctrl = (
            f"seed={self.plan.seed} target={name} @0x{addr:08x} id={axi_id} aw={aw} ar={ar} "
            f"expect=qos:{attr['qos']:#x},region:{attr['region']:#x},cache:{attr['cache']:#x},"
            f"user:{attr['user']:#05x},prot:{prot}"
        )
        if not ctrl_ok:
            msg = f"CTRL-MISSING CSRATTR-ATTR: {ctrl}"
            self.logger.error(msg)
            fails.append(msg)
        else:
            self.logger.info("CTRL-CSRATTR-ATTR seen: %s", ctrl)
        self.logger.info(
            "OBS-CSRATTR-QOS-USER seed=%d target=%s qos=%#x region=%#x cache=%#x user=%#05x "
            "(no SEP document states a use of these attributes at this target)",
            self.plan.seed,
            name,
            attr["qos"],
            attr["region"],
            attr["cache"],
            attr["user"],
        )
        line = (
            f"seed={self.plan.seed} target={name} @0x{addr:08x} id={axi_id} "
            f"bresp={RESP_NAME.get(bresp, bresp)} rresp={RESP_NAME.get(rresp, rresp)} "
            f"wdata=0x{value:08x} rdata=0x{got & mask:08x} mask=0x{mask:08x} "
            "expect=OKAY,OKAY,rdata==wdata"
        )
        if bresp == OKAY and rresp == OKAY and (got & mask) == (value & mask):
            self.logger.info("CHK-CSRATTR-SINGLE PASS: %s", line)
            self.n_checks += 1
        else:
            msg = f"CHK-CSRATTR-SINGLE FAIL: {line}"
            self.logger.error(msg)
            fails.append(msg)
        return fails

    # ---- exclusive pair -------------------------------------------------------
    async def _excl_pair(self, name, addr, mask, pre, new) -> str | None:
        tag = f"seed={self.plan.seed} target={name} @0x{addr:08x} id={LOCK_ID}"
        if await self._write(addr, pre, 4, LOCK_ID) != OKAY:
            msg = f"CHK-CSRATTR-EXCL FAIL: {tag} the setup write of pre=0x{pre:08x} did not answer OKAY"
            self.logger.error(msg)
            return msg
        ar: dict = {}
        aw: dict = {}
        watch = cocotb.start_soon(self._ax_seen("ar", addr, ar))
        rresp, rdata = await self._read(addr, 4, LOCK_ID, lock=1)
        await watch
        watch = cocotb.start_soon(self._ax_seen("aw", addr, aw))
        bresp = await self._write(addr, new, 4, LOCK_ID, lock=1)
        await watch
        _, got = await self._read(addr, 4, LOCK_ID)
        ctrl = f"{tag} arlock={ar.get('lock')} awlock={aw.get('lock')}"
        if not (ar.get("lock") == 1 and aw.get("lock") == 1):
            msg = f"CTRL-MISSING CSRATTR-LOCK: {ctrl}"
            self.logger.error(msg)
            return msg
        self.logger.info("CTRL-CSRATTR-LOCK seen: %s", ctrl)
        line = (
            f"{tag} pre=0x{pre:08x} rdata=0x{rdata & mask:08x} rresp={RESP_NAME.get(rresp, rresp)} "
            f"wdata=0x{new:08x} bresp={RESP_NAME.get(bresp, bresp)} readback=0x{got & mask:08x} "
            "expect=rdata==pre,rresp=OKAY,bresp=OKAY,readback==wdata"
        )
        if (
            rresp == OKAY
            and bresp == OKAY
            and (rdata & mask) == (pre & mask)
            and (got & mask) == (new & mask)
        ):
            self.logger.info("CHK-CSRATTR-EXCL PASS: %s", line)
            self.n_checks += 1
            return None
        msg = f"CHK-CSRATTR-EXCL FAIL: {line}"
        self.logger.error(msg)
        return msg

    # ---- bursts (logged; reach is the control) --------------------------------
    async def _burst(self, name, base, op, burst, beats, axi_id) -> str | None:
        addr = base + (WRAP_OFFSET if burst == WRAP else BURST_OFFSET)
        mark = self.mon_s.mark()
        if op == "W":
            ev = self._axi().init_write(
                address=addr, data=bytes(beats), awid=axi_id, burst=burst, size=0
            )
        else:
            ev = self._axi().init_read(address=addr, length=beats, arid=axi_id, burst=burst, size=0)
        raw = await self._wait(ev, f"{name} {op} burst len={beats} @0x{addr:08x}")
        await ClockCycles(cocotb.top.clk_i, 2)
        tag = (
            f"seed={self.plan.seed} target={name} op={op} burst={'WRAP' if burst == WRAP else 'INCR'} "
            f"@0x{addr:08x} beats={beats} id={axi_id}"
        )
        if op == "W":
            bs = [b for b in self.mon_s.since(mark, "b") if b.axi_id == axi_id]
            codes = [b.resp for b in bs]
            ok = len(bs) == 1
            ctrl = f"{tag} b_beats={len(bs)} expect_b_beats=1"
        else:
            rs = [b for b in self.mon_s.since(mark, "r") if b.axi_id == axi_id]
            codes = [b.resp for b in rs]
            last = [i for i, b in enumerate(rs) if b.last == 1]
            ok = len(rs) == beats and last == [beats - 1]
            ctrl = f"{tag} r_beats={len(rs)} rlast_at={last} expect={beats},[{beats - 1}]"
        if not ok:
            msg = f"CTRL-MISSING CSRATTR-BURST: {ctrl}"
            self.logger.error(msg)
            return msg
        self.logger.info("CTRL-CSRATTR-BURST seen: %s", ctrl)
        hist = {RESP_NAME.get(c, c): codes.count(c) for c in sorted(set(codes), key=str)}
        self.logger.info(
            "OBS-CSRATTR-BURST %s resp=%s worst=%s",
            tag,
            hist,
            RESP_NAME.get(worst_resp(getattr(raw, "resp", None)), "?"),
        )
        return None

    # ---- response-ready hold --------------------------------------------------
    async def _hold(self, name, addrs, mask, values, ch: str) -> list[str]:
        """Hold ``ch`` READY low on ``s_axi`` while nine accesses to one target queue.

        ``b`` writes ``values``, ``r`` reads them. The hold lasts until the
        requests stop (all nine taken, or none for HOLD_CLK clocks), then HOLD_CLK
        clocks more; then every access completes."""
        p = self.plan
        ids = [p.hold_ids[k % HOLD_IDS_N] for k in range(len(addrs))]
        mark = self.mon_s.mark()
        wait0 = self.mon_s.waiting_clocks(ch)
        self.ready_hold.hold(ch)
        try:
            if ch == "b":
                evs = [
                    self._axi().init_write(address=a, data=v.to_bytes(4, "little"), awid=i, size=2)
                    for a, v, i in zip(addrs, values, ids)
                ]
            else:
                evs = [
                    self._axi().init_read(address=a, length=4, arid=i, size=2)
                    for a, i in zip(addrs, ids)
                ]
            await self.mon_s.wait_valid_waiting(ch, HOLD_BOUND)
            await self._until_quiet(mark, "aw" if ch == "b" else "ar", len(addrs))
            await ClockCycles(cocotb.top.clk_i, HOLD_CLK)
            taken = self.mon_s.count(mark, ch)
            held = self.mon_s.waiting_clocks(ch) - wait0
        finally:
            self.ready_hold.release(ch)
        raws = [await self._wait(ev, f"{name} {ch}-hold access {k}") for k, ev in enumerate(evs)]
        await ClockCycles(cocotb.top.clk_i, 2)
        beats = self.mon_s.since(mark, ch)
        per_id = {i: sum(1 for b in beats if b.axi_id == i) for i in p.hold_ids}
        tag = f"seed={p.seed} target={name} ch={ch} ids={p.hold_ids}"
        ctrl = (
            f"{tag} beats_in_hold={taken} waiting_clocks={held} per_id={per_id} "
            f"expect=0,>={HOLD_CLK // 2},{HOLD_PER_ID} each"
        )
        fails: list[str] = []
        if taken == 0 and held >= HOLD_CLK // 2 and all(n == HOLD_PER_ID for n in per_id.values()):
            self.logger.info("CTRL-CSRATTR-HOLD seen: %s", ctrl)
        else:
            fails.append(f"CTRL-MISSING CSRATTR-HOLD: {ctrl}")
            self.logger.error(fails[-1])
        codes = [worst_resp(getattr(r, "resp", None)) for r in raws]
        if ch == "r":
            got = [
                int.from_bytes(bytes(getattr(r, "data", b"") or b"")[:4], "little") & mask
                for r in raws
            ]
        else:
            got = [None] * len(raws)
        rows = []
        ok = True
        for a, v, c, g in zip(addrs, values, codes, got):
            ok = ok and c == OKAY and (g is None or g == (v & mask))
            rd = "" if g is None else f",rdata=0x{g:08x}"
            rows.append(f"[@0x{a:08x} resp={RESP_NAME.get(c, c)}{rd} expect=0x{v & mask:08x}]")
        line = f"{tag} mask=0x{mask:08x} " + " ".join(rows)
        if ok:
            self.logger.info("CHK-CSRATTR-HOLD PASS: %s", line)
            self.n_checks += 1
        else:
            fails.append(f"CHK-CSRATTR-HOLD FAIL: {line}")
            self.logger.error(fails[-1])
        return fails

    async def _until_quiet(self, mark, ch: str, n: int) -> None:
        """Return once ``n`` ``ch`` handshakes follow ``mark``, or none came for
        HOLD_CLK clocks; at most HOLD_BOUND clocks."""
        last, quiet = -1, 0
        for _ in range(HOLD_BOUND):
            k = self.mon_s.count(mark, ch)
            if k >= n:
                return
            quiet = quiet + 1 if k == last else 0
            last = k
            if quiet >= HOLD_CLK:
                return
            await RisingEdge(cocotb.top.clk_i)

    async def _restore(self, name, addr, mask, reset) -> list[str]:
        bresp = await self._write(addr, reset, 4, 0)
        rresp, got = await self._read(addr, 4, 0)
        line = (
            f"seed={self.plan.seed} target={name} @0x{addr:08x} restore bresp="
            f"{RESP_NAME.get(bresp, bresp)} rresp={RESP_NAME.get(rresp, rresp)} "
            f"rdata=0x{got & mask:08x} expect=0x{reset & mask:08x}"
        )
        if bresp == OKAY and rresp == OKAY and (got & mask) == (reset & mask):
            self.logger.info("CHK-CSRATTR-HOLD PASS: %s", line)
            self.n_checks += 1
            return []
        msg = f"CHK-CSRATTR-HOLD FAIL: {line}"
        self.logger.error(msg)
        return [msg]

    # ---- alias base walk ------------------------------------------------------
    async def _base_walk(self) -> list[str]:
        fails: list[str] = []
        for value in BASE_WALK:
            out = []
            for v in (value, BASE_RESET):
                wr = await self._write(BASE_ADDR, v, 8, 0)
                rr, got = await self._read(BASE_ADDR, 8, 0)
                out.append((v, wr, rr, got & BASE_MASK))
            line = f"seed={self.plan.seed} " + " ".join(
                f"[write=0x{v:016x} bresp={RESP_NAME.get(w, w)} rresp={RESP_NAME.get(r, r)} "
                f"readback=0x{g:016x}]"
                for v, w, r, g in out
            )
            if all(w == OKAY and r == OKAY and g == (v & BASE_MASK) for v, w, r, g in out):
                self.logger.info("CHK-CSRATTR-BASE PASS: %s", line)
                self.n_checks += 1
            else:
                msg = f"CHK-CSRATTR-BASE FAIL: {line}"
                self.logger.error(msg)
                fails.append(msg)
        return fails

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        self.plan = _Cfg(seed)
        self.logger.info("DRAW %s", self.plan.draw_line())
        self.logger.info(
            "ENV bounds: access=%d ns follow=%d clk hold=%d clk hold_bound=%d clk",
            ACCESS_NS,
            FOLLOW_BOUND,
            HOLD_CLK,
            HOLD_BOUND,
        )
        self.n_checks = 0
        self.cfg.wdt_clk_period_ns = WDT_CLK_RATIO * self.cfg.sys_clk_period_ns
        self.logger.info(
            "INFO-WDT-CLK clk_wdt=%s ns (%dx core)", self.cfg.wdt_clk_period_ns, WDT_CLK_RATIO
        )
        await self.bring_up_no_cpu()
        self.mon_s = SepAxiChanMon("s_axi").start()
        self.ready_hold = SepAxiReadyHold(self, "s_axi")
        await ClockCycles(cocotb.top.clk_i, 2)

        p = self.plan
        targets = (
            ("reset_ctrl", RST_ADDR, RST_MASK, PROT_RST),
            ("scratch", p.scratch_addr, p.scratch_mask, None),
        )
        fails: list[str] = []
        for name, addr, mask, prot in targets:
            for i, attr in enumerate(p.attrs):
                value = RST_VALUE if name == "reset_ctrl" else p.scratch_data[i]
                fails += await self._attr_pass(name, addr, mask, value, attr, prot, p.ids[i])
        for name, addr, mask, _prot in targets:
            if name == "reset_ctrl":
                msg = await self._excl_pair(name, addr, mask, RST_VALUE, RST_VALUE)
            else:
                msg = await self._excl_pair(name, addr, mask, p.scratch_data[1], p.excl_data)
            if msg:
                fails.append(msg)
        for name, addr, _mask, _prot in targets:
            base = addr & ~0xFFF
            for op in ("R", "W"):
                for beats, axi_id in zip(p.burst_beats, p.burst_ids):
                    msg = await self._burst(name, base, op, INCR, beats, axi_id)
                    if msg:
                        fails.append(msg)
                msg = await self._burst(name, base, op, WRAP, WRAP_BEATS, p.burst_ids[0])
                if msg:
                    fails.append(msg)
        # The reset controller holds its RDL reset value after the bursts, which
        # only addressed unused offsets.
        rresp, got = await self._read(RST_ADDR, 4, 0)
        line = (
            f"seed={seed} target=reset_ctrl @0x{RST_ADDR:08x} after_bursts rresp="
            f"{RESP_NAME.get(rresp, rresp)} rdata=0x{got & RST_MASK:08x} expect=0x{RST_VALUE:08x}"
        )
        if rresp == OKAY and (got & RST_MASK) == RST_VALUE:
            self.logger.info("CHK-CSRATTR-SINGLE PASS: %s", line)
            self.n_checks += 1
        else:
            fails.append(f"CHK-CSRATTR-SINGLE FAIL: {line}")
            self.logger.error(fails[-1])
        for name, addrs, mask, values, reset in p.hold_targets():
            for ch in ("b", "r"):
                fails += await self._hold(name, addrs, mask, values, ch)
            if reset is not None:
                fails += await self._restore(name, addrs[0], mask, reset)
        fails += await self._base_walk()
        await self.mon_s.stop()
        if fails:
            raise AssertionError(" | ".join(fails))
        self.result_pass(TEST, seed, self.n_checks)
