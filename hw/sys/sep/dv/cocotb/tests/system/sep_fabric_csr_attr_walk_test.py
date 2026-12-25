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
The targets are in regions 1 and 2, and the alias passes use regions 0xE and
0xF. ``fw/startup/crt0.s`` marks all four regions side-effect, so the LSU
issues no 8-byte or cacheable access there.

Contract:

* A single-beat register write and read answer OKAY, and the read returns the
  written value under the register field mask
  (``hw/sys/sep/doc/memory_map.adoc``, Single-Beat Register Access;
  ``sep_reset_ctrl.rdl`` ``SW_RESET_N``, sw=rw; ``sep_scratch.rdl``
  ``SCRATCH``, sw=rw).
* A single-beat write and read on each of two IDs answer OKAY with their own
  ID, and the read returns the value written on the same ID (AMBA AXI (IHI 0022
  Issue E) A5.2: a response carries the ID of its request). The LSU master
  carries 3-bit IDs (``hw/sys/sep/doc/cpu.adoc``, CPU bus masters), so the two IDs are an ID
  from 0 to 7 and that ID with bits 2:0 inverted.
  The targets are a word of SRAM and one plain-storage register of the Secure
  DMA, the watchdog, the crypto block (HMAC), the SPI host, the reset controller,
  a scratch word and the eFuse shim. Every register value differs from the
  register's RDL reset value, so a dropped write fails the read. The second ID's
  value also differs from the first ID's, so a dropped second-ID write fails
  too. The SRAM words have no RDL reset; each ID has its own word, and the two
  written values are non-zero and differ.
* A write and a read on each of the same two IDs at the extension port window
  each answer with their own ID (IHI 0022 Issue E, A5.2), and each request
  leaves on the extension port with its address: the ``sep_external`` target
  sends every address of the external window above the eFuse shim window out of
  SEP on that port (``hw/sys/sep/doc/fabric.adoc:172-175``). The response code and
  the read data are adopter-defined (``hw/sys/sep/doc/memory_map.adoc``, External
  Window Reference Model), so they are logged only.
* A 4-byte write of bits 31:0 of ``SEP_LOCAL_BASE_ADDR`` stores each legal value
  rounded down to 4 KiB (``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl``,
  sw=rw, legal values 0xD000_0000 to 0xFFFF_FFFF, bits [11:0] read as zero and
  ignore writes; ``hw/sys/sep/doc/cpu.adoc``: firmware
  moves the window by writing the register, and the remaps use bits 31:0).
* With the base at 0xE000_0000 and at 0xF000_0000, the attribute write and read
  of ``SW_RESET_N`` are repeated with AxREGION 0xE and 0xF: the CPU reaches the
  register at base + (``SW_RESET_N`` - 0x1000_0000), AxREGION carries bits
  31:28 of the address the core issued, before the alias remap
  (``hw/sys/sep/doc/cpu.adoc:126-127``), and the LSU splice drives the
  remapped request.
* A read 8 bytes past ``SW_RESET_N`` and a write of ``SW_RESET_N`` issued
  together on the two IDs both complete: the read answers as the memory map
  states for an access past the last register of the reset controller
  (``env/sep_decode_resp.py`` ``expected_unbacked``, from
  ``hw/sys/sep/regs/include/sep_memory_map.rdl``), the write answers OKAY, and
  ``SW_RESET_N`` then reads the written value. The two addresses lie in
  different 8-byte blocks: the LSU does not issue an access while one to the
  same 8-byte block waits for its response
  (``vendor/chipsalliance/Cores-VeeR-EL2/upstream/design/lsu/el2_lsu_bus_buffer.sv``,
  ``bus_addr_match_pending``).
* After a 2-byte write at ``SW_RESET_N`` + 2 (AxSIZE 1, the strobes of bytes 2
  and 3, a ``sh`` of the LSU), a 4-byte write of ``SW_RESET_N`` answers OKAY and
  stores its value: the register is RW (``sep_reset_ctrl.rdl`` ``SW_RESET_N``),
  so the read returns the written value under the field mask. The value clears
  one drawn engine reset bit (OTBN, AES, HMAC, KMAC or Adams Bridge); the KM and
  TRNG bits keep their reset values. The RDL reset value is then written back.

Checkers:
  CHK-CSRATTR-SINGLE  per target (reset controller and scratch, then the reset
                      controller with AxREGION 0xE and 0xF), the write
                      answers OKAY, the read answers OKAY and returns the
                      written value under the field mask. The reset controller
                      value is the RDL reset value of ``SW_RESET_N`` with one
                      drawn engine reset field cleared; the restore write and
                      read of the RDL reset value then answer OKAY and return
                      it.
  CHK-CSRATTR-ID      per target, the write and the read on each of the two IDs
                      answer OKAY and the read returns the value written on that
                      ID under the field mask. The reset controller values
                      clear one drawn engine reset field each (a different field
                      per ID); the eFuse shim values are drawn, differ from the
                      RDL reset value and from each other. The Secure DMA,
                      watchdog, crypto, SPI host, reset controller and eFuse
                      shim registers are then written back to their RDL reset
                      value and read back.
  CHK-CSRATTR-ID-ECHO at the first extension port word above the eFuse shim
                      window, the B and R handshakes on ``s_axi`` carry the first
                      ID and then the second ID, once each.
                      CTRL-CSRATTR-EXT-REACH shows that the accesses reach the
                      port.
  CHK-CSRATTR-BASE    for each legal base value of a walk, the write of
                      ``SEP_LOCAL_BASE_ADDR`` bits 31:0 answers OKAY and the
                      read of bits 31:0 returns the value on the RDL field
                      bits [31:12], with bits [11:0] at 0; the reset value
                      0xD000_0000 is written back and read back after each
                      value. The walk sets each base bit 12
                      to 27 alone over 0xD000_0000, each bit 0 to 11 over
                      0xD000_1000, then 0xE000_0000 and 0xF000_0000; bits 30
                      and 31 are 1 in every legal value.
  CHK-CSRATTR-RST-ALIGNED after the 2-byte write at ``SW_RESET_N`` + 2, per
                      engine reset field (OTBN, AES, HMAC, KMAC, Adams
                      Bridge) the aligned 4-byte write of the RDL reset value
                      with that field cleared answers OKAY, the read answers
                      OKAY and returns it under the field mask, and it differs
                      from the value read after the 2-byte write; the restore
                      write and read of the RDL reset value answer OKAY and
                      return it.
  CHK-CSRATTR-INFLIGHT the read past ``SW_RESET_N`` answers the memory map
                      response code and read data, the write of ``SW_RESET_N``
                      (the RDL reset value with one drawn engine reset field
                      cleared) answers OKAY, the follow-up read of
                      ``SW_RESET_N`` answers OKAY with the written value under
                      the field mask, and the restore write and read of the RDL
                      reset value answer OKAY and return it.
  CHK-CSRATTR-RST-HALF  a 2-byte write at ``SW_RESET_N`` + 2 (strobes 0b1100)
                      changes no reset field: the next read answers OKAY with the
                      value held before, the RDL reset value, under the field mask.
                      Every field is in byte 0 (``sep_reset_ctrl.rdl:14-24``), and a
                      byte lane with strobe 0 carries no data (IHI 0022 Issue E,
                      "Write strobes").
  CHK-CSRATTR-END     after the walk, a read of ``SEP_LOCAL_BASE_ADDR`` through
                      the CPU-LSU agent sequence answers OKAY and returns the
                      RDL reset value 0xD000_0000; the shared scoreboard judges
                      the value and rejects no access.
Logged, not graded:
  INFO-CSRATTR-EXT-RESP  the response codes and read data of the extension port
                        accesses.
  INFO-CSRATTR-RST-HALF  the response code of the 2-byte write at
                        ``SW_RESET_N`` + 2; no text states the response of a
                        partial write to the reset controller.
Controls (not counted):
  CTRL-CSRATTR-ATTR   the AW, W and AR handshakes on ``s_axi`` of the first write
                      and the first read of each CHK-CSRATTR-SINGLE pass carry
                      the LSU AxLEN, AxBURST, AxSIZE, AxLOCK, AxCACHE, AxREGION,
                      AxQOS, AxPROT, AxUSER and WUSER, and the drawn AxID.
  CTRL-CSRATTR-ID     per target, the B and R handshakes on ``s_axi`` carry each
                      of the two IDs once, so ID bits 2:0 are each 0 on one and 1
                      on the other.
  CTRL-CSRATTR-EXT-REACH the AW and the AR handshakes on the extension port (tap
                      PR-EXT) during the extension port accesses each carry the
                      issued address twice, once per ID, and no other address.
  CTRL-CSRATTR-RST-HALF the AW handshake on ``s_axi`` of the 2-byte write
                      carries ``SW_RESET_N`` + 2, AxSIZE 1 and the LSU AxLEN,
                      AxBURST, AxLOCK, AxCACHE, AxREGION, AxQOS, AxPROT, AxID
                      and AxUSER, its W handshake WUSER and the strobes
                      0b1100 in the 32-bit lane, and the AW handshakes of the
                      aligned writes follow it.
  CTRL-CSRATTR-INFLIGHT the AW and AR handshakes on ``s_axi`` of the issued pair
                      both come before its first B or R handshake, one AW with
                      the second ID and one AR with the first ID.

The watchdog clock runs at 8 core clocks per period. Every access has a bounded
completion wait. The walk restores the reset base before the next value, and
the leaf ends with the reset base.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge, with_timeout
from env.sep_axi_agent import SepAxiOp
from env.sep_axi_chan_mon import SepAxiChanMon
from env.sep_decode_resp import expected_unbacked
from env.sep_fabric_common import SEP_SOURCE_ID, lsu_attrs, lsu_kw
from env.sep_fabric_tap import SepFabricTap
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL, SEP_RESET_CTRL, RegBlock, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq

TEST = "sep_fabric_csr_attr_walk_test"

SCRATCH = RegBlock("SEP_SCRATCH_WRAP_SCRATCH_COLD")
N_SCRATCH = 8
RST_ADDR = SEP_RESET_CTRL.addr("SW_RESET_N")
RST_VALUE = SEP_RESET_CTRL.reset32("SW_RESET_N")
RST_MASK = SEP_RESET_CTRL.mask32("SW_RESET_N")
BASE_ADDR = SEP_CPU_CTRL.addr("SEP_LOCAL_BASE_ADDR")
BASE_RESET = SEP_CPU_CTRL.reset32("SEP_LOCAL_BASE_ADDR")
BASE_MASK = SEP_CPU_CTRL.mask32("SEP_LOCAL_BASE_ADDR")
# The walk: each bit 12 to 27 alone over the reset value, each bit 0 to 11 over
# the reset value with bit 12 set so the held value differs from the reset value,
# then the other two legal values of bits 31:28 (sep_cpu_ctrl.rdl: legal
# 0xD000_0000-0xFFFF_FFFF, a multiple of 4 KiB).
ALIAS_BASES = (0xE000_0000, 0xF000_0000)
BASE_WALK = (
    tuple(BASE_RESET | (1 << 12) | (1 << k) for k in range(12))
    + tuple(BASE_RESET | (1 << k) for k in range(12, 28))
    + ALIAS_BASES
)
# The first address past SW_RESET_N, in the next 8-byte block.
RST_PAST = RST_ADDR + 8
# The 2-byte write of the half-word leg: bytes 2 and 3 of SW_RESET_N, all
# Reserved (sep_reset_ctrl.rdl: fields in bits 6:0).
RST_HALF = RST_ADDR + 2
RST_HALF_STRB = 0b1100
# Engine reset bits the half-word leg clears one at a time: OTBN, AES, HMAC, KMAC
# and Adams Bridge. KM (bit 0) stays held and the TRNG (bit 5) released.
RST_WALK_FIELDS = (
    "otbn_sw_rst_n",
    "aes_sw_rst_n",
    "hmac_sw_rst_n",
    "kmac_sw_rst_n",
    "abr_sw_rst_n",
)
# Separates the half-word leg draws from the _Cfg stream of the same seed.
_RST_HALF_SALT = 0x5253_5448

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


def _rst_cleared(field: str) -> int:
    """The ``SW_RESET_N`` RDL reset value with engine reset ``field`` cleared."""
    return RST_VALUE & ~SEP_RESET_CTRL.field_mask("SW_RESET_N", field) & 0xFFFF_FFFF


def _draw_avoiding(rng: SepSeededRng, hi: int, avoid: tuple[int, ...]) -> int:
    """One value from 0 to ``hi`` that is none of the distinct values ``avoid``."""
    v = rng.randrange(0, hi + 1 - len(avoid))
    for a in sorted(avoid):
        if v >= a:
            v += 1
    return v


class _Cfg:
    """Every drawn value of the leaf, from one seeded stream."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.scratch_idx = rng.randrange(0, N_SCRATCH)
        self.scratch_addr = SCRATCH.addr(f"SCRATCH_{self.scratch_idx}_")
        self.scratch_mask = SCRATCH.mask32(f"SCRATCH_{self.scratch_idx}_")
        # SCRATCH resets to 0. The CHK-CSRATTR-SINGLE value and the two ID values
        # each differ from 0 and from the value written before them.
        assert self.scratch_mask == 0xFFFF_FFFF, "SCRATCH is not 32 plain RW bits"
        assert SCRATCH.reset32(f"SCRATCH_{self.scratch_idx}_") == 0, "SCRATCH reset is not 0"
        self.scratch_data = _draw_avoiding(rng, self.scratch_mask, (0,))
        self.attr_id = rng.randrange(0, 8)
        first_id = rng.randrange(0, 8)
        self.id_pair = (first_id, first_id ^ 0b111)
        v0 = _draw_avoiding(rng, 0xFFFF_FFFF, (0,))
        self.sram = (v0, _draw_avoiding(rng, 0xFFFF_FFFF, (0, v0)))
        v0 = _draw_avoiding(rng, self.scratch_mask, (0, self.scratch_data))
        self.id_scratch = (v0, _draw_avoiding(rng, self.scratch_mask, (0, v0)))
        self.ext = tuple(rng.getrandbits(32) for _ in self.id_pair)
        self.id_values = {}
        for name, block, reg in ID_REGS:
            mask = block.mask32(reg)
            v0 = rng.randrange(1, mask + 1)
            self.id_values[name] = (v0, _draw_avoiding(rng, mask, (0, v0)))
        self.rst_field = {k: rng.choice(RST_WALK_FIELDS) for k in ("single", 0xE, 0xF, "inflight")}
        first = rng.choice(RST_WALK_FIELDS)
        self.rst_id_fields = (first, rng.choice([f for f in RST_WALK_FIELDS if f != first]))
        shim_mask = SHIM.mask32(SHIM_REG)
        shim_reset = SHIM.reset32(SHIM_REG) & shim_mask
        v0 = _draw_avoiding(rng, shim_mask, (shim_reset,))
        self.shim_values = (v0, _draw_avoiding(rng, shim_mask, (shim_reset, v0)))

    def draw_line(self) -> str:
        return (
            f"seed={self.seed} scratch=SCRATCH_{self.scratch_idx}_@0x{self.scratch_addr:08x} "
            f"scratch_data=0x{self.scratch_data:08x} "
            f"attr_id={self.attr_id} id_pair={self.id_pair} id_values="
            + ",".join(f"{k}:{tuple(f'0x{v:08x}' for v in vs)}" for k, vs in self.id_values.items())
            + f" rst_field={self.rst_field} rst_id_fields={self.rst_id_fields} "
            f"shim_values={tuple(f'0x{v:08x}' for v in self.shim_values)}"
        )

    def id_targets(self) -> list[tuple]:
        """(name, addresses, mask, values, reset or None) per target of the ID leg,
        one address and value per ID of ``id_pair``.

        A target with a reset value gets it written back after the leg."""
        out = [("sram", (SRAM_WORDS, SRAM_WORDS + 8), 0xFFFF_FFFF, self.sram, None)]
        for name, block, reg in ID_REGS:
            a = block.addr(reg)
            out.append((name, (a, a), block.mask32(reg), self.id_values[name], block.reset32(reg)))
        rst = tuple(_rst_cleared(f) for f in self.rst_id_fields)
        out.append(("reset_ctrl", (RST_ADDR,) * 2, RST_MASK, rst, RST_VALUE))
        out.append(("scratch", (self.scratch_addr,) * 2, self.scratch_mask, self.id_scratch, None))
        out.append(
            (
                "efuse_shim",
                (SHIM.addr(SHIM_REG),) * 2,
                SHIM.mask32(SHIM_REG),
                self.shim_values,
                SHIM.reset32(SHIM_REG),
            )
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
        "CHK-CSRATTR-END",
        "CHK-CSRATTR-RST-ALIGNED",
        "CHK-CSRATTR-RST-HALF",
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

        # An X or Z on an attribute pin at the handshake raises.
        def attr(f: str):
            return self.rd(getattr(top, f"s_axi_{ch}{f}"))

        for _ in range(FOLLOW_BOUND):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if pin("valid") == 1 and pin("ready") == 1 and pin("addr") == addr:
                for f in (
                    "len",
                    "burst",
                    "lock",
                    "cache",
                    "prot",
                    "qos",
                    "region",
                    "user",
                    "size",
                    "id",
                ):
                    seen[f] = attr(f)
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
                seen["wuser"] = self.rd(top.s_axi_wuser)
                seen["wstrb"] = self.rd(top.s_axi_wstrb)
                return

    # ---- single-beat attribute passes -----------------------------------------
    async def _attr_pass(
        self, name, addr, mask, value, axi_id, region=None, restore=None
    ) -> list[str]:
        """One attribute write and read; with ``restore``, then a write and read of
        ``restore`` with the same attributes, graded on the same line."""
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
        exp = {
            **lsu_attrs(addr),
            "prot": LSU_PROT,
            "user": SEP_SOURCE_ID,
            "len": 0,
            "burst": 1,
            "size": 2,
            "id": axi_id,
        }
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
        ok = bresp == OKAY and rresp == OKAY and got == (value & mask)
        if restore is not None:
            rb = await self._write(addr, restore, axi_id, region)
            rr, back = await self._read(addr, axi_id, region)
            back &= mask
            ok = ok and rb == OKAY and rr == OKAY and back == (restore & mask)
            line += (
                f"; restore wdata=0x{restore:08x} bresp={RESP_NAME.get(rb, rb)} "
                f"rresp={RESP_NAME.get(rr, rr)} rdata=0x{back:08x} expect=OKAY,OKAY,rdata==wdata"
            )
        if ok:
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
        Each access must show its address on the extension port (PR-EXT): a decode
        error inside SEP would echo the same IDs.

        The response code is adopter-defined, so each access arms one DECERR credit
        on the ``s_axi`` monitor."""
        ids = self.plan.id_pair
        ext = SepFabricTap("PR-EXT").start()
        ext_mark = ext.mark()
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
        self.logger.info("INFO-CSRATTR-EXT-RESP: %s %s", tag, " ".join(rows))
        fails: list[str] = []
        port = {ch: ext.addrs(ext_mark, ch) for ch in ("aw", "ar")}
        await ext.stop()
        ctrl = tag + "".join(
            f" ext_{ch}=[{', '.join('X' if a is None else f'0x{a:08x}' for a in port[ch])}]"
            for ch in ("aw", "ar")
        )
        ctrl += f" expect=[{', '.join([f'0x{EXT_WORD:08x}'] * len(ids))}] each"
        if all(port[ch] == [EXT_WORD] * len(ids) for ch in ("aw", "ar")):
            self.logger.info("CTRL-CSRATTR-EXT-REACH seen: %s", ctrl)
        else:
            fails.append(f"CTRL-MISSING CSRATTR-EXT-REACH: {ctrl}")
            self.logger.error(fails[-1])
        seen = {ch: [b.axi_id for b in self.mon_s.since(mark, ch)] for ch in ("b", "r")}
        line = f"{tag} b_ids={seen['b']} r_ids={seen['r']} expect={list(ids)} each"
        if all(seen[ch] == list(ids) for ch in ("b", "r")):
            self.logger.info("CHK-CSRATTR-ID-ECHO PASS: %s", line)
            self.n_checks += 1
        else:
            fails.append(f"CHK-CSRATTR-ID-ECHO FAIL: {line}")
            self.logger.error(fails[-1])
        return fails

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
        return value, wr, rr, got & 0xFFFF_FFFF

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
                    _rst_cleared(self.plan.rst_field[value >> 28]),
                    self.plan.attr_id,
                    region=value >> 28,
                    restore=RST_VALUE,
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

    async def _end_base(self) -> list[str]:
        """CHK-CSRATTR-END: the reset base read through the agent sequence, so the
        shared scoreboard judges it."""
        mark = self.sb_mark()
        seq = SepAxiAccessSeq(
            "csrattr_end_base",
            op=SepAxiOp.READ,
            addr=BASE_ADDR,
            length=4,
            size=2,
            expected=BASE_RESET,
            user=SEP_SOURCE_ID,
            prot=LSU_PROT,
            attrs=lsu_attrs(BASE_ADDR),
        )
        await self.start_seq(seq)
        rdata = seq.rdata & 0xFFFFFFFF
        line = (
            f"seed={self.plan.seed} @0x{BASE_ADDR:08x} "
            f"rresp={RESP_NAME.get(seq.resp_code, seq.resp_code)} rdata=0x{rdata:08x} "
            f"expect=OKAY,0x{BASE_RESET:08x}"
        )
        try:
            self.assert_sb_judged(mark, "CHK-CSRATTR-END", expected=1)
        except AssertionError as exc:
            msg = f"{exc}: {line}"
            self.logger.error(msg)
            return [msg]
        if seq.resp_code != OKAY or rdata != BASE_RESET:
            msg = f"CHK-CSRATTR-END FAIL: {line}"
            self.logger.error(msg)
            return [msg]
        self.logger.info("CHK-CSRATTR-END PASS: %s scoreboard judged 1, rejected 0", line)
        self.n_checks += 1
        return []

    async def _inflight(self) -> list[str]:
        """A read past ``SW_RESET_N`` on the first ID and a write of ``SW_RESET_N`` on
        the second, issued together, then a read of ``SW_RESET_N``."""
        rid, wid = self.plan.id_pair
        exp = expected_unbacked(RST_PAST, "r")
        wval = _rst_cleared(self.plan.rst_field["inflight"])
        mark = self.mon_s.mark()
        rev = self._init_read(RST_PAST, rid)
        wev = self._init_write(RST_ADDR, wval, wid)
        rraw = await self._wait(rev, f"read @0x{RST_PAST:08x}")
        wraw = await self._wait(wev, f"write @0x{RST_ADDR:08x}")
        await ClockCycles(cocotb.top.clk_i, 2)
        fails: list[str] = []
        clk = {ch: [b.clk for b in self.mon_s.since(mark, ch)] for ch in ("aw", "ar", "b", "r")}
        req_ids = {ch: [b.axi_id for b in self.mon_s.since(mark, ch)] for ch in ("aw", "ar")}
        resp_first = min(clk["b"] + clk["r"], default=None)
        ctrl = (
            f"seed={self.plan.seed} aw_clk={clk['aw']} ar_clk={clk['ar']} "
            f"b_clk={clk['b']} r_clk={clk['r']} aw_id={req_ids['aw']} ar_id={req_ids['ar']} "
            f"expect=[{wid}],[{rid}]"
        )
        if (
            req_ids == {"aw": [wid], "ar": [rid]}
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
        rb = await self._write(RST_ADDR, RST_VALUE, wid)
        rr, back = await self._read(RST_ADDR, wid)
        back &= RST_MASK
        line = (
            f"seed={self.plan.seed} past=0x{RST_PAST:08x} id={rid} "
            f"rresp={RESP_NAME.get(rresp, rresp)} rdata=0x{rdata:08x} "
            f"expect={RESP_NAME[exp.resp]},0x{exp.rdata:08x} ({exp.row}, {exp.column}); "
            f"SW_RESET_N=0x{RST_ADDR:08x} id={wid} wdata=0x{wval:08x} "
            f"bresp={RESP_NAME.get(bresp, bresp)}; "
            f"readback rresp={RESP_NAME.get(rresp2, rresp2)} rdata=0x{got:08x} "
            f"expect=0x{wval & RST_MASK:08x}; restore bresp={RESP_NAME.get(rb, rb)} "
            f"rresp={RESP_NAME.get(rr, rr)} rdata=0x{back:08x} expect=0x{RST_VALUE & RST_MASK:08x}"
        )
        if (
            rresp == exp.resp
            and rdata == exp.rdata
            and bresp == OKAY
            and rresp2 == OKAY
            and got == (wval & RST_MASK)
            and rb == OKAY
            and rr == OKAY
            and back == (RST_VALUE & RST_MASK)
        ):
            self.logger.info("CHK-CSRATTR-INFLIGHT PASS: %s", line)
            self.n_checks += 1
        else:
            fails.append(f"CHK-CSRATTR-INFLIGHT FAIL: {line}")
            self.logger.error(fails[-1])
        return fails

    async def _rst_half_leg(self) -> list[str]:
        """A 2-byte write at ``SW_RESET_N`` + 2, then per engine reset field an
        aligned write of ``SW_RESET_N`` with that field cleared, and the restore of
        its RDL reset value."""
        rng = SepSeededRng(self.plan.seed ^ _RST_HALF_SALT)
        half = rng.getrandbits(16)
        # A half word equal to the reset value in the field bits would hide a
        # write that lands in byte 0.
        if not (half ^ RST_VALUE) & RST_MASK:
            half ^= 1
        self.logger.info("DRAW rst_half seed=%d half=0x%04x", self.plan.seed, half)
        fails: list[str] = []
        aw: dict = {}
        mark = self.mon_s.mark()
        watch = cocotb.start_soon(self._ax_seen("aw", RST_HALF, aw))
        wwatch = cocotb.start_soon(self._w_seen(aw))
        kw = lsu_attrs(RST_HALF, 1, write=True)
        raw = await self._may_decerr(
            self._wait(
                self._axi().init_write(
                    address=RST_HALF,
                    data=half.to_bytes(2, "little"),
                    awid=self.plan.attr_id,
                    size=1,
                    prot=LSU_PROT,
                    user=SEP_SOURCE_ID,
                    **kw,
                ),
                f"write @0x{RST_HALF:08x}",
            )
        )
        await watch
        await wwatch
        hresp = worst_resp(getattr(raw, "resp", None))
        rr_h, after_half = await self._read(RST_ADDR, self.plan.attr_id)
        self.logger.info(
            "INFO-CSRATTR-RST-HALF: seed=%d @0x%08x size=1 wdata=0x%04x bresp=%s",
            self.plan.seed,
            RST_HALF,
            half,
            RESP_NAME.get(hresp, hresp),
        )
        before = after_half & RST_MASK
        rows = []
        ok = True
        for field in RST_WALK_FIELDS:
            value = _rst_cleared(field)
            bresp = await self._write(RST_ADDR, value, self.plan.attr_id)
            rresp, got = await self._read(RST_ADDR, self.plan.attr_id)
            got &= RST_MASK
            ok &= bresp == OKAY and rresp == OKAY and got == (value & RST_MASK) and got != before
            rows.append(
                f"{field}:wdata=0x{value:08x},bresp={RESP_NAME.get(bresp, bresp)},"
                f"rresp={RESP_NAME.get(rresp, rresp)},rdata=0x{got:08x}"
            )
        aw_clk = [b.clk for b in self.mon_s.since(mark, "aw")]
        exp = {
            **{f: v for f, v in kw.items() if f != "wuser"},
            "prot": LSU_PROT,
            "user": SEP_SOURCE_ID,
            "len": 0,
            "burst": 1,
            "size": 1,
            "id": self.plan.attr_id,
        }
        strb = aw.get("wstrb")
        lane = None if strb is None else (strb >> (RST_ADDR % 8)) & 0xF
        lane_txt = "none" if lane is None else f"0b{lane:04b}"
        n_aw = 1 + len(RST_WALK_FIELDS)
        ctrl = (
            f"seed={self.plan.seed} half @0x{RST_HALF:08x} aw={aw} expect={exp},"
            f"wuser={SEP_SOURCE_ID:#x} wstrb_lane={lane_txt} "
            f"expect=0b1100; aw_clks={aw_clk} expect={n_aw} AW handshakes"
        )
        ctrl_ok = (
            all(aw.get(f) == v for f, v in exp.items())
            and aw.get("wuser") == SEP_SOURCE_ID
            and lane == RST_HALF_STRB
            and len(aw_clk) == n_aw
        )
        if ctrl_ok:
            self.logger.info("CTRL-CSRATTR-RST-HALF seen: %s", ctrl)
        else:
            fails.append(f"CTRL-MISSING CSRATTR-RST-HALF: {ctrl}")
            self.logger.error(fails[-1])
        half_line = (
            f"seed={self.plan.seed} @0x{RST_HALF:08x} wdata=0x{half:04x} strb={lane_txt} then "
            f"SW_RESET_N rresp={RESP_NAME.get(rr_h, rr_h)} rdata=0x{before:08x} "
            f"expect=OKAY,0x{RST_VALUE & RST_MASK:08x} mask=0x{RST_MASK:08x}"
        )
        if rr_h != OKAY or before != (RST_VALUE & RST_MASK):
            fails.append(f"CHK-CSRATTR-RST-HALF FAIL: {half_line}")
            self.logger.error(fails[-1])
        elif ctrl_ok:
            self.logger.info("CHK-CSRATTR-RST-HALF PASS: %s", half_line)
            self.n_checks += 1
        rb_resp = await self._write(RST_ADDR, RST_VALUE, self.plan.attr_id)
        rr_resp, back = await self._read(RST_ADDR, self.plan.attr_id)
        back &= RST_MASK
        line = (
            f"seed={self.plan.seed} SW_RESET_N=0x{RST_ADDR:08x} after_half=0x{before:08x} "
            f"{' '.join(rows)} expect=OKAY,OKAY,rdata==wdata!=after_half; "
            f"restore bresp={RESP_NAME.get(rb_resp, rb_resp)} "
            f"rresp={RESP_NAME.get(rr_resp, rr_resp)} rdata=0x{back:08x} "
            f"expect=0x{RST_VALUE & RST_MASK:08x} mask=0x{RST_MASK:08x}"
        )
        if ok and rb_resp == OKAY and rr_resp == OKAY and back == (RST_VALUE & RST_MASK):
            self.logger.info("CHK-CSRATTR-RST-ALIGNED PASS: %s", line)
            self.n_checks += 1
        else:
            fails.append(f"CHK-CSRATTR-RST-ALIGNED FAIL: {line}")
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
        fails += await self._attr_pass(
            "reset_ctrl",
            RST_ADDR,
            RST_MASK,
            _rst_cleared(p.rst_field["single"]),
            p.attr_id,
            restore=RST_VALUE,
        )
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
        fails += await self._end_base()
        fails += await self._rst_half_leg()
        await self.mon_s.stop()
        if fails:
            raise AssertionError(" | ".join(fails))
        self.result_pass(TEST, seed, self.n_checks)
