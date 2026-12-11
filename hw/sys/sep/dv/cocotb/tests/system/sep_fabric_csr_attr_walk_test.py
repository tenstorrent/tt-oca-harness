# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""CPU-LSU register accesses with the attributes the VeeR LSU issues, on two LSU
IDs, and the alias base walk.

RAND-REP, no_cpu on ``lsu_stub_all_live`` with ``+skip_fuse_sense``. Master:
the CPU-LSU master on ``s_axi``. Every access has the shape the VeeR EL2 LSU
issues under the boot firmware's region setup (``env/sep_fabric_common.py``
``lsu_kw``): one 4-byte beat, INCR, AxLOCK 0, AxQOS 0, AxPROT 0b001
(``hw/sys/sep/doc/cpu.adoc``, AxPROT table), AxREGION address bits 31:28,
AxUSER and WUSER the SEP source ID, AxCACHE 0, BREADY and RREADY never held.
Every target is in region 1, which ``fw/startup/crt0.s`` marks side-effect, so
the LSU issues no 8-byte or cacheable access there.

Contract:

* A single-beat register write and read answer OKAY, and the read returns the
  written value under the register field mask
  (``hw/sys/sep/doc/memory_map.adoc``, Single-Beat Register Access;
  ``sep_reset_ctrl.rdl`` ``SW_RESET_N``, sw=rw; ``sep_scratch.rdl``
  ``SCRATCH``, sw=rw).
* A single-beat write and read on each of two IDs answer OKAY with their own
  ID, and the read returns the value written on the same ID (AMBA AXI (IHI 0022)
  A5.2: a response carries the ID of its request). The LSU AXI ID is the index
  of its 4-entry bus buffer (``lsu_axi_awid`` and ``lsu_axi_arid`` in
  ``vendor/chipsalliance/Cores-VeeR-EL2/upstream/design/lsu/el2_lsu_bus_buffer.sv``),
  so the two IDs are an ID from 0 to 3 and that ID with bits 1:0 inverted.
  The targets are a word of SRAM and one plain-storage register of the Secure
  DMA, the watchdog, the crypto block (HMAC), the SPI host, the reset controller
  (its RDL reset value), a scratch word and the eFuse shim (its RDL reset value).
* A write and a read on each of the same two IDs at the extension port window
  each answer with their own ID (IHI 0022 A5.2). The response code and the read
  data are adopter-defined (``hw/sys/sep/doc/memory_map.adoc``, External
  Window Reference Model), so they are logged only.
* A 4-byte write of bits 31:0 of ``SEP_LOCAL_BASE_ADDR`` stores each legal value
  (``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl``, sw=rw, legal
  values 0xD000_0000 to 0xFFFF_FFFF; ``hw/sys/sep/doc/cpu.adoc``: firmware
  moves the window by writing the register, and the remaps use bits 31:0).
* With the base at 0xE000_0000 and at 0xF000_0000, the attribute write and read
  of ``SW_RESET_N`` are repeated with AxREGION 0xE and 0xF: the CPU reaches the
  register at base + (``SW_RESET_N`` - 0x1000_0000), the alias remap rewrites
  only the address (``hw/ip/axi_window_remap/rtl/axi_window_remap.sv``), and
  the LSU splice drives the remapped request.
* A read 8 bytes past ``SW_RESET_N`` and a write of ``SW_RESET_N`` issued
  together on the two IDs both complete: the read answers as the memory map
  states for an access past the last register of the reset controller
  (``env/sep_decode_resp.py`` ``expected_unbacked``, from
  ``hw/sys/sep/regs/include/sep_memory_map.rdl``), the write answers OKAY, and
  ``SW_RESET_N`` then reads its RDL reset value. The two addresses lie in
  different 8-byte blocks: the LSU does not issue an access while one to the
  same 8-byte block waits for its response
  (``vendor/chipsalliance/Cores-VeeR-EL2/upstream/design/lsu/el2_lsu_bus_buffer.sv``,
  ``bus_addr_match_pending``).

Checkers:
  CHK-CSRATTR-SINGLE  per target (reset controller and scratch, then the reset
                      controller with AxREGION 0xE and 0xF), the write
                      answers OKAY, the read answers OKAY and returns the
                      written value under the field mask. The reset controller
                      value is the RDL reset value of ``SW_RESET_N``, so the
                      write leaves every engine reset as it was.
  CHK-CSRATTR-ID      per target, the write and the read on each of the two IDs
                      answer OKAY and the read returns the value written on that
                      ID under the field mask. The Secure DMA, watchdog, crypto
                      and SPI host registers are then written back to their RDL
                      reset value and read back.
  CHK-CSRATTR-ID-ECHO at the first extension port word above the eFuse shim
                      window, the B and R handshakes on ``s_axi`` carry the first
                      ID and then the second ID, once each.
  CHK-CSRATTR-BASE    for each legal base value of a walk, the write of
                      ``SEP_LOCAL_BASE_ADDR`` bits 31:0 answers OKAY and the
                      read of bits 31:0 returns the value; the reset value
                      0xD000_0000 is written back and read back after each
                      value. The walk sets each base bit 0
                      to 27 alone over 0xD000_0000, then 0xE000_0000 and
                      0xF000_0000; bits 30 and 31 are 1 in every legal value.
  CHK-CSRATTR-INFLIGHT the read past ``SW_RESET_N`` answers the memory map
                      response code and read data, the write of ``SW_RESET_N``
                      answers OKAY, and the follow-up read of ``SW_RESET_N``
                      answers OKAY with its RDL reset value under the field mask.
Logged, not graded:
  OBS-CSRATTR-EXT-RESP  the response codes and read data of the extension port
                        accesses.
Controls (not counted):
  CTRL-CSRATTR-ATTR   the AW, W and AR handshakes on ``s_axi`` of each attribute
                      access carry the LSU AxLEN, AxBURST, AxLOCK, AxCACHE,
                      AxREGION, AxQOS, AxPROT, AxUSER and WUSER.
  CTRL-CSRATTR-ID     per target, the B and R handshakes on ``s_axi`` carry each
                      of the two IDs once, so ID bits 1:0 are each 0 on one and 1
                      on the other.
  CTRL-CSRATTR-INFLIGHT the AW and AR handshakes on ``s_axi`` of the issued pair
                      both come before its first B or R handshake.

The watchdog clock runs at 8 core clocks per period. Every access has a bounded
completion wait. The walk restores the reset base before the next value, and
the leaf ends with the reset base.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge, with_timeout
from env.sep_axi_chan_mon import SepAxiChanMon
from env.sep_decode_resp import expected_unbacked
from env.sep_fabric_common import SEP_SOURCE_ID, lsu_attrs, lsu_kw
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
BASE_RESET = SEP_CPU_CTRL.reset32("SEP_LOCAL_BASE_ADDR")
BASE_MASK = SEP_CPU_CTRL.mask32("SEP_LOCAL_BASE_ADDR")
# The walk: each bit 0 to 27 alone over the reset value, then the other two
# legal values of bits 31:28 (sep_cpu_ctrl.rdl: legal 0xD000_0000-0xFFFF_FFFF).
ALIAS_BASES = (0xE000_0000, 0xF000_0000)
BASE_WALK = tuple(BASE_RESET | (1 << k) for k in range(28)) + ALIAS_BASES
# The first address past SW_RESET_N, in the next 8-byte block.
RST_PAST = RST_ADDR + 8

OKAY = 0
RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR"}
LSU_PROT = 0b001
ACCESS_NS = 200_000
FOLLOW_BOUND = 4_000

SRAM_WORDS = sym("SEP_SRAM_MEM_BASE_ADDR") + sym("SEP_SRAM_MEM_SIZE") - 0x1000
ID_REGS = (
    ("dma_csr", RegBlock("SECURE_DMA"), "SRC_ADDR_LO"),
    ("wdt", RegBlock("WDT_TIMER"), "WDOG_BARK_THOLD"),
    ("crypto", RegBlock("HMAC"), "INTR_ENABLE"),
    ("io", RegBlock("SPI_CONTROLLER"), "CSID"),
)
SHIM = RegBlock("SEP_EXTERNAL_EFUSE_SHIM_CTRL")
SHIM_REG = "EFUSE_BANK_INIT_TIME"
WDT_CLK_RATIO = 8
# The first word of the extension port window above the eFuse shim window.
EXT_WORD = sym("SEP_EXTERNAL_REG_MAP_BASE_ADDR") + sym("SEP_EXTERNAL_EFUSE_SHIM_CTRL_REG_MAP_SIZE")


def _lsu(addr: int, *, write: bool = False, region: int | None = None) -> dict:
    """``lsu_kw`` of one access; ``region`` replaces AxREGION when the LSU reached
    ``addr`` through the local alias window."""
    kw = lsu_kw(addr, LSU_PROT, write=write)
    if region is not None:
        kw["region"] = region
    return kw


class _Cfg:
    """Every drawn value of the leaf, from one seeded stream."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.scratch_idx = rng.randrange(0, N_SCRATCH)
        self.scratch_addr = SCRATCH.addr(f"SCRATCH_{self.scratch_idx}_")
        self.scratch_mask = SCRATCH.mask32(f"SCRATCH_{self.scratch_idx}_")
        self.scratch_data = rng.getrandbits(32) & self.scratch_mask
        self.attr_id = rng.randrange(0, 4)
        first_id = rng.randrange(0, 4)
        self.id_pair = (first_id, first_id ^ 0b11)
        self.sram = tuple(rng.getrandbits(32) for _ in self.id_pair)
        self.id_scratch = tuple(rng.getrandbits(32) & self.scratch_mask for _ in self.id_pair)
        self.ext = tuple(rng.getrandbits(32) for _ in self.id_pair)
        self.id_values = {
            name: tuple(rng.randrange(1, block.mask32(reg) + 1) for _ in self.id_pair)
            for name, block, reg in ID_REGS
        }

    def draw_line(self) -> str:
        return (
            f"seed={self.seed} scratch=SCRATCH_{self.scratch_idx}_@0x{self.scratch_addr:08x} "
            f"scratch_data=0x{self.scratch_data:08x} "
            f"attr_id={self.attr_id} id_pair={self.id_pair} id_values="
            + ",".join(f"{k}:{tuple(f'0x{v:08x}' for v in vs)}" for k, vs in self.id_values.items())
        )

    def id_targets(self) -> list[tuple]:
        """(name, addresses, mask, values, reset or None) per target of the ID leg,
        one address and value per ID of ``id_pair``.

        A target with a reset value gets it written back after the leg."""
        out = [("sram", (SRAM_WORDS, SRAM_WORDS + 8), 0xFFFF_FFFF, self.sram, None)]
        for name, block, reg in ID_REGS:
            a = block.addr(reg)
            out.append((name, (a, a), block.mask32(reg), self.id_values[name], block.reset32(reg)))
        out.append(("reset_ctrl", (RST_ADDR,) * 2, RST_MASK, (RST_VALUE,) * 2, None))
        out.append(("scratch", (self.scratch_addr,) * 2, self.scratch_mask, self.id_scratch, None))
        shim = SHIM.reset32(SHIM_REG)
        out.append(
            ("efuse_shim", (SHIM.addr(SHIM_REG),) * 2, SHIM.mask32(SHIM_REG), (shim,) * 2, None)
        )
        return out


@pyuvm.test()
class sep_fabric_csr_attr_walk_test(sep_base_test):
    """LSU-shaped register accesses, two LSU IDs, and the alias base walk."""

    required_evidence = (
        "CHK-CSRATTR-SINGLE",
        "CHK-CSRATTR-ID",
        "CHK-CSRATTR-ID-ECHO",
        "CHK-CSRATTR-BASE",
        "CHK-CSRATTR-INFLIGHT",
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

    def _init_write(self, addr: int, value: int, axi_id: int, region: int | None = None):
        return self._axi().init_write(
            address=addr,
            data=value.to_bytes(4, "little"),
            awid=axi_id,
            **_lsu(addr, write=True, region=region),
        )

    def _init_read(self, addr: int, axi_id: int, region: int | None = None):
        return self._axi().init_read(
            address=addr, length=4, arid=axi_id, **_lsu(addr, region=region)
        )

    @staticmethod
    def _rdata(raw) -> int:
        return int.from_bytes(bytes(getattr(raw, "data", b"") or b"")[:4], "little")

    async def _write(self, addr: int, value: int, axi_id: int, region: int | None = None) -> int:
        raw = await self._wait(
            self._init_write(addr, value, axi_id, region), f"write @0x{addr:08x}"
        )
        return worst_resp(getattr(raw, "resp", None))

    async def _read(self, addr: int, axi_id: int, region: int | None = None) -> tuple[int, int]:
        raw = await self._wait(self._init_read(addr, axi_id, region), f"read @0x{addr:08x}")
        return worst_resp(getattr(raw, "resp", None)), self._rdata(raw)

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
    async def _attr_pass(self, name, addr, mask, value, axi_id, region=None) -> list[str]:
        fails: list[str] = []
        aw: dict = {}
        ar: dict = {}
        watch = cocotb.start_soon(self._ax_seen("aw", addr, aw))
        wwatch = cocotb.start_soon(self._w_seen(aw))
        bresp = await self._write(addr, value, axi_id, region)
        await watch
        await wwatch
        watch = cocotb.start_soon(self._ax_seen("ar", addr, ar))
        rresp, got = await self._read(addr, axi_id, region)
        await watch
        exp = {**lsu_attrs(addr), "prot": LSU_PROT, "user": SEP_SOURCE_ID, "len": 0}
        if region is not None:
            exp["region"] = region
        ctrl_ok = (
            all(s.get(f) == v for s in (aw, ar) for f, v in exp.items())
            and aw.get("wuser") == SEP_SOURCE_ID
        )
        ctrl = (
            f"seed={self.plan.seed} target={name} @0x{addr:08x} id={axi_id} "
            f"aw={aw} ar={ar} expect={exp},wuser={SEP_SOURCE_ID:#x}"
        )
        if not ctrl_ok:
            msg = f"CTRL-MISSING CSRATTR-ATTR: {ctrl}"
            self.logger.error(msg)
            fails.append(msg)
        else:
            self.logger.info("CTRL-CSRATTR-ATTR seen: %s", ctrl)
        got &= mask
        line = (
            f"seed={self.plan.seed} target={name} @0x{addr:08x} id={axi_id} "
            f"bresp={RESP_NAME.get(bresp, bresp)} "
            f"rresp={RESP_NAME.get(rresp, rresp)} wdata=0x{value:08x} rdata=0x{got:08x} "
            f"mask=0x{mask:08x} expect=OKAY,OKAY,rdata==wdata"
        )
        if bresp == OKAY and rresp == OKAY and got == (value & mask):
            self.logger.info("CHK-CSRATTR-SINGLE PASS: %s", line)
            self.n_checks += 1
        else:
            msg = f"CHK-CSRATTR-SINGLE FAIL: {line}"
            self.logger.error(msg)
            fails.append(msg)
        return fails

    # ---- two LSU IDs ---------------------------------------------------------
    async def _id_leg(self, name, addrs, mask, values) -> list[str]:
        """Per ID of ``id_pair``, write its value and read it back on that ID."""
        ids = self.plan.id_pair
        mark = self.mon_s.mark()
        rows = []
        ok = True
        for a, v, i in zip(addrs, values, ids):
            bresp = await self._write(a, v, i)
            rresp, got = await self._read(a, i)
            got &= mask
            ok = ok and bresp == OKAY and rresp == OKAY and got == (v & mask)
            rows.append(
                f"[id={i} @0x{a:08x} bresp={RESP_NAME.get(bresp, bresp)} "
                f"rresp={RESP_NAME.get(rresp, rresp)} rdata=0x{got:08x} expect=0x{v & mask:08x}]"
            )
        await ClockCycles(cocotb.top.clk_i, 2)
        fails: list[str] = []
        tag = f"seed={self.plan.seed} target={name} ids={ids}"
        seen = {ch: [b.axi_id for b in self.mon_s.since(mark, ch)] for ch in ("b", "r")}
        ctrl = f"{tag} b_ids={seen['b']} r_ids={seen['r']} expect={list(ids)} each"
        if all(seen[ch] == list(ids) for ch in ("b", "r")):
            self.logger.info("CTRL-CSRATTR-ID seen: %s", ctrl)
        else:
            fails.append(f"CTRL-MISSING CSRATTR-ID: {ctrl}")
            self.logger.error(fails[-1])
        line = f"{tag} mask=0x{mask:08x} " + " ".join(rows)
        if ok:
            self.logger.info("CHK-CSRATTR-ID PASS: %s", line)
            self.n_checks += 1
        else:
            fails.append(f"CHK-CSRATTR-ID FAIL: {line}")
            self.logger.error(fails[-1])
        return fails

    async def _may_decerr(self, access):
        """Run one single-beat access with one ``s_axi`` monitor DECERR credit armed,
        and hand back the credit if the response did not use it."""
        mon = self.env.axi_monitor
        seen = mon.expected_decerr_seen
        mon.arm_expected_decerr(1)
        try:
            return await access
        finally:
            mon.release_expected_decerr(1 - (mon.expected_decerr_seen - seen))

    async def _id_echo(self) -> list[str]:
        """Per ID of ``id_pair``, a write and a read at ``EXT_WORD`` on that ID; the
        B and R beats on ``s_axi`` carry the ID, and the codes and data are logged.

        The response code is adopter-defined, so each access arms one DECERR credit
        on the ``s_axi`` monitor."""
        ids = self.plan.id_pair
        mark = self.mon_s.mark()
        rows = []
        for v, i in zip(self.plan.ext, ids):
            bresp = await self._may_decerr(self._write(EXT_WORD, v, i))
            rresp, got = await self._may_decerr(self._read(EXT_WORD, i))
            rows.append(
                f"[id={i} wdata=0x{v:08x} bresp={RESP_NAME.get(bresp, bresp)} "
                f"rresp={RESP_NAME.get(rresp, rresp)} rdata=0x{got:08x}]"
            )
        await ClockCycles(cocotb.top.clk_i, 2)
        tag = f"seed={self.plan.seed} target=sep_external @0x{EXT_WORD:08x} ids={ids}"
        self.logger.info("OBS-CSRATTR-EXT-RESP: %s %s", tag, " ".join(rows))
        seen = {ch: [b.axi_id for b in self.mon_s.since(mark, ch)] for ch in ("b", "r")}
        line = f"{tag} b_ids={seen['b']} r_ids={seen['r']} expect={list(ids)} each"
        if all(seen[ch] == list(ids) for ch in ("b", "r")):
            self.logger.info("CHK-CSRATTR-ID-ECHO PASS: %s", line)
            self.n_checks += 1
            return []
        msg = f"CHK-CSRATTR-ID-ECHO FAIL: {line}"
        self.logger.error(msg)
        return [msg]

    async def _restore(self, name, addr, mask, reset) -> list[str]:
        bresp = await self._write(addr, reset, 0)
        rresp, got = await self._read(addr, 0)
        line = (
            f"seed={self.plan.seed} target={name} @0x{addr:08x} restore bresp="
            f"{RESP_NAME.get(bresp, bresp)} rresp={RESP_NAME.get(rresp, rresp)} "
            f"rdata=0x{got & mask:08x} expect=0x{reset & mask:08x}"
        )
        if bresp == OKAY and rresp == OKAY and (got & mask) == (reset & mask):
            self.logger.info("CHK-CSRATTR-ID PASS: %s", line)
            self.n_checks += 1
            return []
        msg = f"CHK-CSRATTR-ID FAIL: {line}"
        self.logger.error(msg)
        return [msg]

    # ---- alias base walk ------------------------------------------------------
    async def _base_set(self, value: int) -> tuple[int, int, int, int]:
        wr = await self._write(BASE_ADDR, value, 0)
        rr, got = await self._read(BASE_ADDR, 0)
        return value, wr, rr, got & BASE_MASK

    async def _base_walk(self) -> list[str]:
        """CHK-CSRATTR-BASE per walk value; at an alias base, the reset controller
        attribute pass with that base's AxREGION before the reset base returns."""
        fails: list[str] = []
        for value in BASE_WALK:
            out = [await self._base_set(value)]
            if value in ALIAS_BASES:
                fails += await self._attr_pass(
                    f"reset_ctrl@base=0x{value:08x}",
                    RST_ADDR,
                    RST_MASK,
                    RST_VALUE,
                    self.plan.attr_id,
                    region=value >> 28,
                )
            out.append(await self._base_set(BASE_RESET))
            line = f"seed={self.plan.seed} " + " ".join(
                f"[write=0x{v:08x} bresp={RESP_NAME.get(w, w)} rresp={RESP_NAME.get(r, r)} "
                f"readback=0x{g:08x}]"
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

    async def _inflight(self) -> list[str]:
        """A read past ``SW_RESET_N`` on the first ID and a write of ``SW_RESET_N`` on
        the second, issued together, then a read of ``SW_RESET_N``."""
        rid, wid = self.plan.id_pair
        exp = expected_unbacked(RST_PAST, "r")
        mark = self.mon_s.mark()
        rev = self._init_read(RST_PAST, rid)
        wev = self._init_write(RST_ADDR, RST_VALUE, wid)
        rraw = await self._wait(rev, f"read @0x{RST_PAST:08x}")
        wraw = await self._wait(wev, f"write @0x{RST_ADDR:08x}")
        await ClockCycles(cocotb.top.clk_i, 2)
        fails: list[str] = []
        clk = {ch: [b.clk for b in self.mon_s.since(mark, ch)] for ch in ("aw", "ar", "b", "r")}
        resp_first = min(clk["b"] + clk["r"], default=None)
        ctrl = (
            f"seed={self.plan.seed} aw_clk={clk['aw']} ar_clk={clk['ar']} "
            f"b_clk={clk['b']} r_clk={clk['r']}"
        )
        if (
            len(clk["aw"]) == 1
            and len(clk["ar"]) == 1
            and resp_first is not None
            and max(clk["aw"][0], clk["ar"][0]) < resp_first
        ):
            self.logger.info("CTRL-CSRATTR-INFLIGHT seen: %s", ctrl)
        else:
            fails.append(f"CTRL-MISSING CSRATTR-INFLIGHT: {ctrl}")
            self.logger.error(fails[-1])
        rresp, rdata = worst_resp(getattr(rraw, "resp", None)), self._rdata(rraw)
        bresp = worst_resp(getattr(wraw, "resp", None))
        rresp2, got = await self._read(RST_ADDR, rid)
        got &= RST_MASK
        line = (
            f"seed={self.plan.seed} past=0x{RST_PAST:08x} id={rid} "
            f"rresp={RESP_NAME.get(rresp, rresp)} rdata=0x{rdata:08x} "
            f"expect={RESP_NAME[exp.resp]},0x{exp.rdata:08x} ({exp.row}, {exp.column}); "
            f"SW_RESET_N=0x{RST_ADDR:08x} id={wid} bresp={RESP_NAME.get(bresp, bresp)}; "
            f"readback rresp={RESP_NAME.get(rresp2, rresp2)} rdata=0x{got:08x} "
            f"expect=0x{RST_VALUE & RST_MASK:08x}"
        )
        if (
            rresp == exp.resp
            and rdata == exp.rdata
            and bresp == OKAY
            and rresp2 == OKAY
            and got == (RST_VALUE & RST_MASK)
        ):
            self.logger.info("CHK-CSRATTR-INFLIGHT PASS: %s", line)
            self.n_checks += 1
        else:
            fails.append(f"CHK-CSRATTR-INFLIGHT FAIL: {line}")
            self.logger.error(fails[-1])
        return fails

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        self.plan = _Cfg(seed)
        self.logger.info("DRAW %s", self.plan.draw_line())
        self.logger.info("ENV bounds: access=%d ns follow=%d clk", ACCESS_NS, FOLLOW_BOUND)
        self.n_checks = 0
        self.cfg.wdt_clk_period_ns = WDT_CLK_RATIO * self.cfg.sys_clk_period_ns
        self.logger.info(
            "INFO-WDT-CLK clk_wdt=%s ns (%dx core)", self.cfg.wdt_clk_period_ns, WDT_CLK_RATIO
        )
        await self.bring_up_no_cpu()
        self.mon_s = SepAxiChanMon("s_axi").start()
        await ClockCycles(cocotb.top.clk_i, 2)

        p = self.plan
        fails: list[str] = []
        fails += await self._attr_pass("reset_ctrl", RST_ADDR, RST_MASK, RST_VALUE, p.attr_id)
        fails += await self._attr_pass(
            "scratch", p.scratch_addr, p.scratch_mask, p.scratch_data, p.attr_id
        )
        for name, addrs, mask, values, reset in p.id_targets():
            fails += await self._id_leg(name, addrs, mask, values)
            if reset is not None:
                fails += await self._restore(name, addrs[0], mask, reset)
        fails += await self._id_echo()
        fails += await self._inflight()
        fails += await self._base_walk()
        await self.mon_s.stop()
        if fails:
            raise AssertionError(" | ".join(fails))
        self.result_pass(TEST, seed, self.n_checks)
