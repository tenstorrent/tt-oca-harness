# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The inbound fabric filters the global address first, then rebases the aperture onto 0x1000_0000.

Contract (``hw/sys/sep/doc/fabric.adoc``, "Fabric Topology" and "Address
Remapping"; ``hw/sys/sep/doc/assets/sep-input-fabric.svg``;
``hw/sys/sep/doc/memory_map.adoc``, "Units Unreachable from the Inbound Port"):

* The inbound filter compares the chiplet-global address before the remap.
* The global-to-local remap rebases the ``SEP_REGION_SIZE``-byte window at
  ``SEP_GLOBAL_BASE_ADDR`` onto SEP-local ``0x1000_0000``: offset n of the
  window reaches local ``0x1000_0000`` + n. Every other address passes
  unchanged. ``SEP_REGION_SIZE`` is read-only at ``0x0100_0000``, so the
  window always covers local ``0x1000_0000`` to ``0x10FF_FFFF``; at the RDL
  reset base it is global ``0x0`` to ``0x00FF_FFFF``.
* The peripheral crossbar forwards a local address below ``0x4000_0000`` to
  the local crossbar and answers DECERR at or above it.
* The inbound port has no path to the Boot ROM, Reset Control, AP region and
  STEE region, so a request to them answers DECERR even through an entry that
  admits it.

The System Interface (SI, ``m_axi``) is the only initiator through the inbound
filter. The CPU load/store splice (LSU, ``s_axi``) stages markers, programs the
aperture and the filter entries, and reads every programmed register back
before the first dependent SI request. Expected local addresses come from
``env.sep_rebase_model``; filter verdicts rest on the programmed entries only.

Evidence anchors: the SI responses and read data, the LSU read-back, PR-XEXT
(``xbar_ext_in_*``, the ``ext`` initiator of the local crossbar), PR-CSR
(``sys_csr_axil_*``, the system-CSR AXI-Lite port) and PR-INFLT (``pr_inflt_*``,
the request out of the inbound filter, global address). A refusal at the
crossbar limit or to an unreachable unit shows the request leaving the filter
on PR-INFLT, so the DECERR is not the filter's. The responses of the
in-window edge reads, of the reads at local ``0x3FFF_FFF8`` and
``0x3EFF_FFFF`` and of the top-word and first-above reads at the reset
aperture are logged only: the leaf stages no data at the SRAM word
``0x1000_0000``, and the specification states no inbound response for the
other local addresses (Reserved, External and SEP External rows of
``memory_map.adoc``).

CHK-REBASE-SIZE-RO: ``SEP_REGION_SIZE`` is ``sw = r`` at ``0x0100_0000``
(``sep_cpu_ctrl.rdl``). After an LSU write of 0 and of ``0x2000_0000`` it
reads ``0x0100_0000``, and the window edges graded after these writes still
end at 16 MiB.

CHK-APERTURE-PORTS: after each aperture write and its read-back, the DUT
outputs ``sep_global_base_addr_o`` and ``sep_region_size_o`` carry the
read-back ``SEP_GLOBAL_BASE_ADDR`` and the read-back ``SEP_REGION_SIZE``
zero-extended to 56 bits, with no X or Z bit.

CHK-REBASE-BASE-LOW: ``SEP_GLOBAL_BASE_ADDR`` is a multiple of 4 KiB, so bits
[11:0] read as zero and ignore writes (``sep_cpu_ctrl.rdl``). After two 32-bit
LSU writes of configuration B's base plus 4 KiB with bits [11:0] set, the raw
64-bit read-back and ``sep_global_base_addr_o`` both equal that value rounded
down to 4 KiB, with no X or Z bit. The written base differs from configuration
B's above bit 11, so a dropped write fails.

CHK-REBASE-LANE: at the rounded base, a 1-byte SI read of window offset
``0x7066`` returns byte 6 of the 8-byte SRAM word staged at local
``0x1000_7060``, on m_axi read-data lane 6, and PR-XEXT shows local
``0x1000_7066``.

CHK-REBASE-HIGH: configuration E puts the window at a seeded 16 MiB-aligned
base with bits [55:32] and 31 at 1 and bits [30:24] seeded below 0x7F, then
at two pinned bases with bits [30:24] = 0x23 and 0x7F (window end 2^56). The SRAM
entry and the plain SRAM entry admit the probes. The SI writes a drawn 64-bit
word inside the window, writes a second drawn word at a plain SRAM address
below 2^32, reads the window back at the plain-written word and reads the plain
SRAM address of the window-written word. Each 8-byte access answers OKAY with
one PR-XEXT handshake at the ``env.sep_rebase_model`` local address, and each
read returns the word the other path wrote.

Two entries run this module. ``sep_fabric_inbound_rebase_test`` runs every
leg except configuration D and grades every checker but CHK-REBASE-WIDE. The
``_wide`` entry (``+sep_rebase_leg=wide``) runs only configuration D: after
bring-up the LSU stages the SRAM read marker and the 64-bit word that the
configuration D writes merge into, reads both back, and then runs
configuration D and the aperture restore.

CHK-REBASE-WIDE: configuration D puts the window at a seeded base that the
``SEP_GLOBAL_BASE_ADDR`` field accepts (``sep_cpu_ctrl.rdl``, ``addr[55:12]``,
``sw = rw``) but that is not aligned to 16 MiB: bits [55:32] are 1, bit 31 is
1, bits [30:24] are seeded below 0x7F so the window ends below 2^56, bits
[23:22], [19] and [17:12] are 1 over a seeded rest, and bits [11:0] are 0. The SRAM entry and the plain
SRAM entry admit the probes. A byte read and a byte write at seeded offsets
inside the window reach the ``env.sep_rebase_model`` local address on PR-XEXT
and answer OKAY; a byte write and a byte read at the plain SRAM address pass
unchanged. The plain write lands on a byte other than the window write's,
and each written byte differs from the W byte it replaces.
The read data is the staged byte, and the LSU read-back of the written word
shows both bytes merged into W (AMBA AXI IHI 0022 A3.4.3: only the strobed byte
lanes update). The graded LSU accesses of configuration D (the
``SEP_GLOBAL_BASE_ADDR`` write and its base and size read-back, and the SRAM
read-back) carry the VeeR LSU attributes (AxPROT 0b001, SEP source ID, AxREGION
address bits [31:28], AxCACHE 0xF on a 64-bit access and 0 on a 32-bit one).
The filter programming is set-up CSR traffic and uses the bench default
attributes.

Logged, not graded: after the in-window legs, SI reads and writes of the cold
scratch word, a system register, carry a drawn AxPROT with bit 1 at the
allow_ns of the entry and bits 0 and 2 not both 0, on a seeded stream of their
own so the other draws keep their values. No specification states an AxPROT[0]
or AxPROT[2] rule at a SEP target. CTRL-SYSCSR-PROT: the m_axi handshake of
each access carried the drawn AxPROT. INFO-SYSCSR-PROT: the response, the read
data, and the LSU read-back of the word after each write.

Run mode: ``no_cpu`` on ``lsu_stub_all_live`` with real PROD fuse sense of a
pinned image, so the inbound filter is active on every request. RAND-REP: the
seed draws the SRAM read and write offsets and the scratch word; the
configurations, the cells and their order are the same on every seed, except
that a stream of its own draws the free base bits, the byte offsets and the
byte data of configuration D, and another draws the base bits [30:24], the
two SRAM words and the two data words of configuration E.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, NextTimeStep, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_efuse_image import SepEfuseImage
from env.sep_fabric_common import RESP_DECERR, RESP_OKAY, SEP_SOURCE_ID, lsu_attrs
from env.sep_fabric_common import RESP_NAME as _RESP
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_open_value_leg_pass,
    set_rebase_pass,
)
from env.sep_field_compare import field_compare, lane32
from env.sep_filter_model import FilterEntry
from env.sep_lcc_golden import LC_PROD, LCC_FEAT_CTRL, feat_ctrl_expected
from env.sep_rebase_model import LOCAL_TARGET, XBAR_LIMIT, rebase
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank

TEST_NAME = "sep_fabric_inbound_rebase_test"
# +sep_rebase_leg value that selects the configuration D entry.
WIDE_LEG = "wide"


# Pinned bring-up image: PROD, and SIP_DIS / SYS_DIS with DBG_1 bit 0 clear in
# both. The image seed is a constant, so every run senses the same image.
_IMAGE_SEED = 0x2025_0225
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0E
_SYS_DIS = 0x00FF_00FF_00FF_00FE
_MAX_SENSE_CYCLES = 20_000
# A pass label is held this many clk_i edges so the sampler sees it.
_LABEL_CLOCKS = 2

# SI attributes. AxPROT 0b010: data, non-secure, unprivileged. Every entry
# programs allow_ns equal to prot[1], and every probe carries AxUSER 0.
SI_PROT = 0b010
SI_NS = (SI_PROT >> 1) & 1
# Drawn system-register AxPROT: bit 1 as SI_PROT, bits 0 and 2 not both 0.
SYSCSR_PROTS = tuple(p for p in range(8) if (p >> 1) & 1 == SI_NS and p != SI_PROT)
_SYSCSR_PROT_SALT = 0x5359_5350
SYSCSR_PROT_ACCESSES = 2

# SEP_REGION_SIZE is read-only at its RDL reset, so each configuration moves
# the base only. Every base is aligned to the window size, as the
# SEP_REGION_SIZE description recommends. Configuration C puts the top of the
# window at the crossbar limit.
REGION = SEP_CPU_CTRL.reset("SEP_REGION_SIZE")
BASE_A = 0x40_0000_0000
BASE_B = 0x3A_5A5A_5A00_0000
BASE_C = XBAR_LIMIT - REGION
# From the SEP_GLOBAL_BASE_ADDR description, not the generated field mask, so a
# register that stores bits [11:0] fails CHK-REBASE-BASE-LOW.
GLOBAL_BASE_GRANULE = 0x1000
BASE_WRITE_LOW_BITS = GLOBAL_BASE_GRANULE - 1
RESTORE_BASE = SEP_CPU_CTRL.reset("SEP_GLOBAL_BASE_ADDR")
# Configuration D: an unaligned base with bits [55:32], 31, [23:22], 19 and
# [17:12] at 1 and bits [11:0] at 0. Bits [30:24] are drawn below 0x7F so
# base + REGION <= 2^56.
BASE_D_HIGH = 0xFF_FFFF << 32
BASE_D_ONES = 0x8000_0000 | 0x00CB_F000
_BASE_D_SALT = 0x5245_4244
# Configuration E: a 16 MiB-aligned base with bits [55:32] and 31 at 1.
BASE_E_HIGH = BASE_D_HIGH | 0x8000_0000
_BASE_E_SALT = 0x5245_4245
# Pinned configuration E base bits [30:24]: 0x23 sets end bits 26 and 29, and 0x7F
# puts the window end at exactly 2^56.
BASE_E_PINNED = (0x23, 0x7F)
LSU_PROT = 0b001


def lsu_kwargs(addr: int, size: int, write: bool = False) -> dict:
    """SepAxiAccessSeq arguments for one access shaped as the VeeR LSU issues it.

    hw/sys/sep/doc/cpu.adoc:76-93: AxPROT 0b001, SEP's source ID and one beat;
    the other attributes, WUSER on a write included, come from ``lsu_attrs``.
    """
    return {
        "length": 1 << size,
        "size": size,
        "prot": LSU_PROT,
        "user": SEP_SOURCE_ID,
        "attrs": lsu_attrs(addr, size, write=write),
    }


# Writes to SEP_REGION_SIZE: zero, and a size whose window would also cover
# the AP and STEE regions.
SIZE_WRITES = (0x0, 0x2000_0000)

# Local addresses, from the generated register map.
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
SRAM_LAST_WORD = SRAM_SIZE - 8
SCRATCH_COLD = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_BASE_ADDR")
SCRATCH_BANK = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_SIZE")
BOOT_ROM = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")
RESET_CTRL_SW_RESET_N = sym("SEP_RESET_CTRL_SW_RESET_N_REG_ADDR")
AP_REGION = sym("AP_REGION_MEM_BASE_ADDR")
STEE_REGION = sym("STEE_REGION_MEM_BASE_ADDR")
STEE_LAST = STEE_REGION + sym("STEE_REGION_MEM_SIZE") - 1
# CHK-REBASE-LANE: eight distinct bytes, so a read off its lane returns a
# different byte.
LANE_WORD_OFFSET = 0x7060
LANE_WORD = 0x8877_6655_4433_2211
LANE_BYTE = 6
ABOVE_LIMIT = XBAR_LIMIT + 0x100
_DCCM = sym("SEP_DCCM_MEM_BASE_ADDR")
CPU_RESOURCES = (
    ("iccm", sym("SEP_ICCM_MEM_BASE_ADDR")),
    ("dccm", _DCCM),
    # The Reserved row that follows the DCCM.
    ("reserved_c006", _DCCM + sym("SEP_DCCM_MEM_SIZE")),
    ("pic", sym("PIC_REG_MAP_BASE_ADDR")),
    # The Reserved row of the CPU Resources map after the PIC page; the
    # register map gives it no symbol.
    ("reserved_c0088", 0xC008_8000),
)
UNITS = (
    ("boot_rom", BOOT_ROM),
    ("reset_ctrl", RESET_CTRL_SW_RESET_N),
    ("ap_region", AP_REGION),
    ("stee_region", STEE_REGION),
)

ADDR_56 = (1 << 56) - 1
ADDR_64 = (1 << 64) - 1
GLOBAL_BASE_MASK = SEP_CPU_CTRL.mask("SEP_GLOBAL_BASE_ADDR")
REGION_SIZE_MASK = SEP_CPU_CTRL.mask("SEP_REGION_SIZE")


def _hx(value: int | None, raw) -> str:
    """``value`` as 56-bit hex, or the raw bit string when a bit is X or Z."""
    return f"0x{value:014x}" if value is not None else f"unknown:{raw}"


async def _capture_si_prot(channel: str) -> int:
    """AxPROT of the next ``channel`` (``ar`` or ``aw``) handshake on the m_axi pins."""
    dut = cocotb.top
    valid = getattr(dut, f"m_axi_{channel}valid")
    ready = getattr(dut, f"m_axi_{channel}ready")
    prot = getattr(dut, f"m_axi_{channel}prot")
    while True:
        await RisingEdge(dut.clk_i)
        if valid.value == 1 and ready.value == 1:
            return int(prot.value)


@dataclass(frozen=True)
class _Draw:
    o: int
    o2: int
    s: int
    m1: int
    m2: int
    m3: int
    w: int
    ap_word: int
    stee_word: int
    cpu_res_word: int

    @classmethod
    def from_seed(cls, seed: int) -> "_Draw":
        rng = SepSeededRng(seed)
        o = LANE_WORD_OFFSET
        while o == LANE_WORD_OFFSET:
            o = rng.randrange(0, SRAM_LAST_WORD + 8, 8)
        o2 = o
        while o2 == o:
            o2 = rng.randrange(0, SRAM_LAST_WORD + 8, 8)
        s = rng.randrange(0, SCRATCH_BANK, 8)
        # M1, M3 and W are 64-bit; M2 is the 32-bit scratch datum. The four are
        # pairwise different, and none is zero.
        vals: list[int] = []
        while len(vals) < 4:
            v = rng.getrandbits(64) if len(vals) != 1 else rng.getrandbits(32)
            low = [x & 0xFFFF_FFFF for x in vals]
            if v and v not in vals and (v & 0xFFFF_FFFF) not in low:
                vals.append(v)
        nz = []
        while len(nz) < 3:
            v = rng.getrandbits(32)
            if v:
                nz.append(v)
        return cls(o, o2, s, vals[0], vals[1], vals[2], vals[3], nz[0], nz[1], nz[2])

    def summary(self) -> str:
        return (
            f"o=0x{self.o:x} o2=0x{self.o2:x} s=0x{self.s:x} M1=0x{self.m1:x} "
            f"M2=0x{self.m2:x} M3=0x{self.m3:x} W=0x{self.w:x}"
        )


def _entry(start: int, end: int) -> FilterEntry:
    """Enabled, read and write allowed, allow_burst 0, src_id 0, allow_ns = SI prot[1]."""
    return FilterEntry(
        start=start,
        end=end,
        enabled=True,
        read_allowed=True,
        write_allowed=True,
        allow_ns=bool(SI_NS),
        allow_burst=False,
        src_id=0,
    )


@pyuvm.test()
class sep_fabric_inbound_rebase_test(sep_base_test):
    """Inbound filter-first order, global-to-local rebase and the crossbar limit."""

    @property
    def required_evidence(self) -> tuple[str, ...]:
        if self._leg() == WIDE_LEG:
            return ("CHK-REBASE-WIDE",)
        return (
            "CHK-REBASE",
            "CHK-REBASE-FILTER-FIRST",
            "CHK-REBASE-EDGE",
            "CHK-REBASE-XBAR-LIMIT",
            "CHK-REBASE-ABOVE",
            "CHK-REBASE-UNREACH",
            "CHK-REBASE-RESET",
            "CHK-REBASE-SIZE-RO",
            "CHK-APERTURE-PORTS",
            "CHK-REBASE-HIGH",
            "CHK-REBASE-BASE-LOW",
            "CHK-REBASE-LANE",
        )

    @staticmethod
    def _leg() -> str:
        return cocotb.plusargs.get("sep_rebase_leg", "")

    # ------------------------------------------------------------------ access
    async def _lsu(
        self, op: SepAxiOp, addr: int, *, length: int, wdata: int = 0, shaped: bool = False
    ) -> int:
        """One s_axi access; ``shaped`` gives it the VeeR LSU attributes (``lsu_kwargs``)."""
        size = {1: 0, 2: 1, 4: 2, 8: 3}[length]
        kw = (
            lsu_kwargs(addr, size, op is SepAxiOp.WRITE)
            if shaped
            else {"length": length, "size": size}
        )
        seq = SepAxiAccessSeq(f"rebase_lsu_{op.value}", op=op, addr=addr, wdata=wdata, **kw)
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(
                f"LSU {op.value} 0x{addr:08x} answered {_RESP.get(seq.resp_code)}; "
                "the LSU set-up path must answer OKAY"
            )
        return seq.rdata

    async def _lsu_rd(self, addr: int, length: int = 4, *, shaped: bool = False) -> int:
        return await self._lsu(SepAxiOp.READ, addr, length=length, shaped=shaped)

    async def _lsu_wr(self, addr: int, data: int, length: int = 4, *, shaped: bool = False) -> None:
        await self._lsu(SepAxiOp.WRITE, addr, length=length, wdata=data, shaped=shaped)

    async def _si(
        self,
        op: SepAxiOp,
        addr: int,
        *,
        length: int,
        wdata: int = 0,
        ungraded: bool = False,
        prot: int = SI_PROT,
    ) -> SepAxiAccessSeq:
        """One SI access. ``ungraded`` reads accept any response, and a missing
        response returns with ``timed_out`` set for the caller to fail on."""
        size = {1: 0, 2: 1, 4: 2, 8: 3}[length]
        kw = {}
        if op is SepAxiOp.READ and ungraded:
            kw = {"allow_ungraded_read_resp": True, "allow_timeout": True}
        if op is SepAxiOp.WRITE:
            kw = {"allow_unverified_write_resp": True}
        seq = SepAxiAccessSeq(
            f"rebase_si_{op.value}",
            op=op,
            addr=addr & ADDR_56,
            wdata=wdata,
            length=length,
            size=size,
            prot=prot,
            user=0,
            **kw,
        )
        await self.start_ext_seq(seq)
        return seq

    # ------------------------------------------------------------- registers
    async def _write_aperture(self, base: int, *, shaped: bool = False) -> None:
        """Write the base, then read base and size back on their RDL field bits.

        Both registers have ``accesswidth = 64`` (``sep_cpu_ctrl.rdl``), so each
        access is one 8-byte beat."""
        g = SEP_CPU_CTRL.addr("SEP_GLOBAL_BASE_ADDR")
        await self._lsu_wr(g, base, 8, shaped=shaped)
        self.ap_base = base
        await self._check_aperture(shaped=shaped)

    async def _size_writes_ignored(self) -> None:
        """CHK-REBASE-SIZE-RO: each write leaves ``SEP_REGION_SIZE`` at its RDL reset.

        No line states the response to a write of an ``sw = r`` register, so
        it is logged. A DECERR means the write did not reach ``sep_cpu_ctrl``
        and fails CTRL-REBASE-SIZE-RO."""
        z = SEP_CPU_CTRL.addr("SEP_REGION_SIZE")
        for value in SIZE_WRITES:
            seq = SepAxiAccessSeq(
                "rebase_lsu_size_wr",
                op=SepAxiOp.WRITE,
                addr=z,
                wdata=value,
                length=4,
                size=2,
                allow_unverified_write_resp=True,
            )
            await self.start_seq(seq)
            if seq.resp_code == RESP_DECERR:
                raise AssertionError(
                    f"CTRL-REBASE-SIZE-RO FAIL: write 0x{value:x} answered DECERR, "
                    "so it did not reach sep_cpu_ctrl"
                )
            base, size = await self._read_aperture()
            fs = field_compare(size, REGION, REGION_SIZE_MASK)
            line = (
                f"wdata=0x{value:x} wresp={_RESP.get(seq.resp_code)} (not graded) "
                f"size {fs.fields()}"
            )
            if not fs.ok:
                raise AssertionError(f"CHK-REBASE-SIZE-RO FAIL: {line}")
            self.logger.info("CHK-REBASE-SIZE-RO PASS: %s", line)
            await self._check_aperture_ports(base, size)

    async def _base_low_bits_cells(self) -> None:
        """CHK-REBASE-BASE-LOW, then CHK-REBASE-LANE at the rounded base."""
        g = SEP_CPU_CTRL.addr("SEP_GLOBAL_BASE_ADDR")
        written = (self.ap_base + GLOBAL_BASE_GRANULE) | BASE_WRITE_LOW_BITS
        want = written & ~(GLOBAL_BASE_GRANULE - 1)
        await self._lsu_wr(g, written & 0xFFFF_FFFF)
        await self._lsu_wr(g + 4, written >> 32)
        base, _ = await self._read_aperture()
        top = cocotb.top
        await RisingEdge(top.clk_i)
        await ReadOnly()
        port_raw = top.sep_global_base_addr_probe_o.value
        await NextTimeStep()
        port = int(port_raw) if port_raw.is_resolvable else None
        line = (
            f"written=0x{written:014x} readback=0x{base:014x} "
            f"sep_global_base_addr_o={_hx(port, port_raw)} expected=0x{want:014x}"
        )
        if base != want or port != want:
            raise AssertionError(f"CHK-REBASE-BASE-LOW FAIL: {line}")
        self.logger.info("CHK-REBASE-BASE-LOW PASS: %s", line)
        self.ap_base = want

        lane_local = SRAM_BASE + LANE_WORD_OFFSET
        await self._lsu_wr(lane_local, LANE_WORD, 8)
        lane_g = self._global(lane_local)
        await self.infilt.program(2, _entry(lane_g, lane_g + 7))
        ga = lane_g + LANE_BYTE
        n = self._local(ga)
        want_byte = (LANE_WORD >> (8 * LANE_BYTE)) & 0xFF
        self._open()
        mk = self.xext.mark()
        seq = await self._si(SepAxiOp.READ, ga, length=1)
        seen = self.xext.addrs(mk, "ar")
        self._close()
        line = (
            f"base=0x{self.ap_base:x} global=0x{ga:x} model_local=0x{n:x} "
            f"local_seen={'|'.join(hex(a or 0) for a in seen) or 'none'} "
            f"resp={_RESP.get(seq.resp_code)} lane={LANE_BYTE} rdata=0x{seq.rdata:x} "
            f"staged_byte=0x{want_byte:x}"
        )
        if seq.resp_code != RESP_OKAY or seq.rdata != want_byte or seen != [n]:
            raise AssertionError(f"CHK-REBASE-LANE FAIL: {line}")
        self.logger.info("CHK-REBASE-LANE PASS: %s", line)
        await self.infilt.set_enabled(2, False)

    async def _read_aperture(self, *, shaped: bool = False) -> tuple[int, int]:
        g = SEP_CPU_CTRL.addr("SEP_GLOBAL_BASE_ADDR")
        z = SEP_CPU_CTRL.addr("SEP_REGION_SIZE")
        base = await self._lsu_rd(g, 8, shaped=shaped)
        size = await self._lsu_rd(z, 8, shaped=shaped)
        return base, size

    async def _check_aperture(self, *, shaped: bool = False) -> None:
        base, size = await self._read_aperture(shaped=shaped)
        fb = field_compare(base, self.ap_base, GLOBAL_BASE_MASK)
        fs = field_compare(size, self.ap_size, REGION_SIZE_MASK)
        line = f"base {fb.fields()} size {fs.fields()}"
        if not (fb.ok and fs.ok):
            raise AssertionError(f"CTRL-APERTURE-READBACK FAIL: {line}")
        self.logger.info("CTRL-APERTURE-READBACK LOG: %s", line)
        await self._check_aperture_ports(base, size)

    async def _check_aperture_ports(self, base: int, size: int) -> None:
        """CHK-APERTURE-PORTS: the DUT aperture outputs carry the CSR read-back.

        doc/integrator/src/smu-composition.adoc:127-133: ``sep_global_base_addr_o``
        and ``sep_region_size_o`` are 56 bits wide and come from the
        ``SEP_GLOBAL_BASE_ADDR`` and ``SEP_REGION_SIZE`` CSRs; the 32-bit
        ``SEP_REGION_SIZE`` is zero-extended to 56 bits. An X or Z bit fails.
        """
        top = cocotb.top
        await RisingEdge(top.clk_i)
        await ReadOnly()
        tb = top.sep_global_base_addr_probe_o.value
        tz = top.sep_region_size_probe_o.value
        await NextTimeStep()
        want_b = base & GLOBAL_BASE_MASK
        want_z = size & REGION_SIZE_MASK
        got_b = int(tb) if tb.is_resolvable else None
        got_z = int(tz) if tz.is_resolvable else None
        line = (
            f"sep_global_base_addr_o={_hx(got_b, tb)} SEP_GLOBAL_BASE_ADDR=0x{want_b:014x} "
            f"sep_region_size_o={_hx(got_z, tz)} SEP_REGION_SIZE=0x{want_z:014x}"
        )
        if got_b != want_b or got_z != want_z:
            raise AssertionError(f"CHK-APERTURE-PORTS FAIL: {line}")
        self.logger.info("CHK-APERTURE-PORTS PASS: %s", line)

    # --------------------------------------------------------------- bring-up
    async def _bring_up(self) -> None:
        image = SepEfuseImage().randomize(
            _IMAGE_SEED, lc_raw=LC_PROD, fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS}
        )
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        sec_dis = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        golden = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, sec_dis=0)
        lo = await self._lsu_rd(LCC_FEAT_CTRL)
        hi = await self._lsu_rd(LCC_FEAT_CTRL + 4)
        feat = (lo & 0xFFFF_FFFF) | ((hi & 0xFFFF_FFFF) << 32)
        sep_dbg = feat & 1
        if feat != golden or sec_dis != 0 or sep_dbg != 0:
            msg = (
                f"CTRL-REBASE-FILTER-ACTIVE FAIL: feat_ctrl=0x{feat:016x} "
                f"golden=0x{golden:016x} sec_dis={sec_dis} sep_dbg={sep_dbg}"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-REBASE-FILTER-ACTIVE LOG: feat_ctrl=0x%016x golden=0x%016x sep_dbg=%d",
            feat,
            golden,
            sep_dbg,
        )

    # ------------------------------------------------------------------ cells
    def _local(self, global_addr: int) -> int:
        return rebase(global_addr, self.ap_base, self.ap_size).local

    def _global(self, local: int) -> int:
        """The global address of ``local`` inside the programmed window."""
        return self.ap_base + local - LOCAL_TARGET

    def _unit_global(self, local: int) -> tuple[int, str]:
        """The global address that reaches ``local``: through the window when
        the window covers it, else the unchanged address."""
        if LOCAL_TARGET <= local < LOCAL_TARGET + self.ap_size:
            return self._global(local), "rebased"
        return local, "unchanged"

    def _open(self) -> None:
        open_graded_window(TEST_NAME, self.logger)

    def _close(self) -> None:
        close_graded_window(self.logger)

    async def _label(self, setter) -> None:
        """Raise a pass label for two clk_i edges, then drop it."""
        setter(True, self.logger)
        await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)
        setter(False)
        await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)

    async def _syscsr_prot_leg(self, ga: int, scr: int) -> None:
        """SI accesses of the cold scratch word with drawn AxPROT[0] and AxPROT[2]."""
        rng = SepSeededRng(self.random_seed() ^ _SYSCSR_PROT_SALT)
        bad = []
        obs = []
        for _ in range(SYSCSR_PROT_ACCESSES):
            for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                prot = rng.choice(SYSCSR_PROTS)
                data = rng.getrandbits(32)
                ch = "ar" if op is SepAxiOp.READ else "aw"
                cap = cocotb.start_soon(_capture_si_prot(ch))
                seq = await self._si(op, ga, length=4, wdata=data, ungraded=True, prot=prot)
                seen = cap.result() if cap.done() else None
                cap.cancel()
                if seq.timed_out or seen != prot:
                    bad.append(
                        f"{op.value} prot=0b{prot:03b} seen={seen} timed_out={seq.timed_out}"
                    )
                text = f"op={op.value} global=0x{ga:x} prot=0b{prot:03b} resp={_RESP.get(seq.resp_code)}"
                if op is SepAxiOp.READ:
                    text += f" rdata_lo=0x{seq.rdata & 0xFFFF_FFFF:x}"
                else:
                    rb = lane32(await self._lsu_rd(scr), scr)
                    text += f" wdata=0x{data:x} lsu_readback=0x{rb:x}"
                obs.append(text)
        line = f"accesses={2 * SYSCSR_PROT_ACCESSES} mismatches={len(bad)}"
        if bad:
            raise AssertionError(f"CTRL-SYSCSR-PROT FAIL: {line}: " + "; ".join(bad))
        self.logger.info("CTRL-SYSCSR-PROT LOG: %s; each handshake carried the drawn AxPROT", line)
        set_open_value_leg_pass("syscsr_prot_drawn", self.logger)
        await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)
        set_open_value_leg_pass(None, self.logger)
        for text in obs:
            self.logger.info("INFO-SYSCSR-PROT %s", text)

    async def _sram_control_read(self, cfg: str) -> tuple[int, int]:
        """The live-path control of the unit cells: SI read of M1 through entry 3."""
        g = self._global(SRAM_BASE + self.d.o)
        seq = await self._si(SepAxiOp.READ, g, length=8)
        if seq.resp_code != RESP_OKAY or seq.rdata != self.d.m1:
            raise AssertionError(
                f"CTRL-REBASE-UNREACH FAIL: cfg={cfg} control read 0x{g:x} "
                f"resp={_RESP.get(seq.resp_code)} rdata=0x{seq.rdata:x} staged=0x{self.d.m1:x}; "
                "the entry that covers the units does not admit a live unit"
            )
        return seq.resp_code, seq.rdata

    async def _unit_cells(self, cfg: str) -> None:
        """Units unreachable from the inbound port, through an entry.

        Entry 3 covers the window, which holds the Boot ROM and Reset Control.
        The AP and STEE regions lie past the window, so they are reached at
        their unchanged addresses through entry 2."""
        win_lo = self._global(LOCAL_TARGET)
        await self.infilt.program(3, _entry(win_lo, win_lo + self.ap_size - 1))
        await self.infilt.program(2, _entry(AP_REGION, STEE_LAST))
        out0 = _entry(AP_REGION, STEE_LAST)
        out0.allow_ns = False
        out1 = _entry(AP_REGION, STEE_LAST)
        out1.allow_ns = True
        await self.outfilt.program(0, out0)
        await self.outfilt.program(1, out1)
        rom_word = lane32(await self._lsu_rd(BOOT_ROM), BOOT_ROM)
        rst_word = lane32(await self._lsu_rd(RESET_CTRL_SW_RESET_N), RESET_CTRL_SW_RESET_N)
        self.logger.info(
            "INFO-UNIT-VALUES LOG: cfg=%s boot_rom=0x%08x sw_reset_n=0x%08x",
            cfg,
            rom_word,
            rst_word,
        )

        ctl_resp, ctl_data = await self._sram_control_read(cfg)

        wdata = {
            "boot_rom": rom_word,
            "reset_ctrl": rst_word,
            "ap_region": self.d.ap_word,
            "stee_region": self.d.stee_word,
        }
        self._open()
        for unit, local in UNITS:
            ga, path = self._unit_global(local)
            assert rebase(ga, self.ap_base, self.ap_size).local == local
            for direction in ("R", "W"):
                shift = 32 if local & 4 else 0
                # The crossbar forwards these local addresses to the local
                # crossbar, so PR-XEXT may show them; the PR-INFLT beat shows
                # that the entry admitted the request.
                line = await self._expect_refused(
                    "CHK-REBASE-UNREACH",
                    ga,
                    length=4,
                    direction=direction,
                    wdata=wdata[unit] << shift,
                    admitted=True,
                    xext_silent=False,
                    extra=(
                        f" cfg={cfg} unit={unit} path={path} control_resp={_RESP.get(ctl_resp)} "
                        f"control_rdata=0x{ctl_data:x}"
                    ),
                )
                self.logger.info("CHK-REBASE-UNREACH PASS: %s", line)
        self._close()

        await self.infilt.set_enabled(2, False)
        await self.infilt.set_enabled(3, False)
        await self.outfilt.set_enabled(0, False)
        await self.outfilt.set_enabled(1, False)

    async def _expect_forwarded(self, chk: str, name: str, ga: int, length: int) -> str:
        """A read whose PR-XEXT AR address must be the model's local address.

        The response is logged, not graded; a missing response in the bounded
        wait fails ``chk``. Returns the seen address in hex."""
        n = self._local(ga)
        assert n < XBAR_LIMIT
        mx = self.xext.mark()
        seq = await self._si(SepAxiOp.READ, ga, length=length, ungraded=True)
        if seq.timed_out:
            raise AssertionError(
                f"{chk} FAIL: {name} read 0x{ga:x} got no response in the bounded wait"
            )
        seen = self.xext.addrs(mx, "ar")
        self.logger.info(
            "INFO-REBASE-EDGE LOG: cell=%s global=0x%x model_local=0x%x resp=%s (not graded) seen=%s",
            name,
            ga,
            n,
            _RESP.get(seq.resp_code),
            [hex(a or 0) for a in seen],
        )
        if seen != [n]:
            raise AssertionError(
                f"{chk} FAIL: {name} global=0x{ga:x} expected PR-XEXT 0x{n:x}, "
                f"saw {[hex(a or 0) for a in seen]}"
            )
        return hex(n)

    async def _expect_refused(
        self,
        chk: str,
        ga: int,
        *,
        length: int,
        direction: str = "R",
        wdata: int = 0,
        csr: bool = False,
        admitted: bool = False,
        xext_silent: bool = True,
        extra: str = "",
    ) -> str:
        """A request that must answer DECERR with no PR-XEXT (and PR-CSR) handshake.

        ``admitted``: the request must also leave the inbound filter exactly once
        on PR-INFLT, with the issued global address, so the refusal comes from
        past the filter. ``xext_silent=False``: the PR-XEXT count is logged, not
        graded."""
        mx = self.xext.mark()
        mc = self.csr.mark()
        mf = self.inflt.mark()
        op = SepAxiOp.READ if direction == "R" else SepAxiOp.WRITE
        seq = await self._si(op, ga, length=length, wdata=wdata)
        nx = self.xext.count(mx)
        nc = self.csr.count(mc)
        f_addrs = self.inflt.addrs(mf, "ar" if direction == "R" else "aw")
        line = (
            f"addr=0x{ga:x} dir={direction} resp={_RESP.get(seq.resp_code)} "
            f"xbar_ext_in={nx} csr_seen={nc} inflt={[hex(a) if a is not None else 'X' for a in f_addrs]}"
            f"{extra}"
        )
        bad_filter = admitted and f_addrs != [ga & ADDR_56]
        if (
            seq.resp_code != RESP_DECERR
            or (xext_silent and nx != 0)
            or (csr and nc != 0)
            or bad_filter
        ):
            raise AssertionError(f"{chk} FAIL: {line}")
        return line

    async def _wide_cell(
        self,
        name: str,
        op: SepAxiOp,
        ga: int,
        local: int,
        data: int,
        *,
        length: int = 1,
        chk: str = "CHK-REBASE-WIDE",
    ) -> str:
        """One SI access of ``length`` bytes: OKAY, one PR-XEXT handshake at ``local``.

        ``data`` is the value to write, or the value the read must return."""
        ch = "ar" if op is SepAxiOp.READ else "aw"
        mx = self.xext.mark()
        seq = await self._si(op, ga, length=length, wdata=data)
        seen = self.xext.addrs(mx, ch)
        got = seq.rdata & ((1 << (8 * length)) - 1) if op is SepAxiOp.READ else data
        line = (
            f"cell={name} global=0x{ga:x} model_local=0x{local:x} "
            f"local_seen={'|'.join(hex(a or 0) for a in seen) or 'none'} "
            f"resp={_RESP.get(seq.resp_code)} data=0x{got:0{2 * length}x} "
            f"expected=0x{data:0{2 * length}x}"
        )
        if seq.resp_code != RESP_OKAY or seen != [local] or got != data:
            raise AssertionError(f"{chk} FAIL: {line}")
        return line

    async def _high_base_cells(self, rng: SepSeededRng, field: int | None) -> list[str]:
        """CHK-REBASE-HIGH: 8-byte accesses at an aligned base above 2^55, then below 2^32.

        ``field`` pins base bits [30:24]; None draws them below 0x7F. Failure lines
        are returned so the caller raises them after the later steps."""
        d = self.d
        if field is None:
            field = rng.randrange(0, 0x7F)
        base = BASE_E_HIGH | (field << 24)
        p = q = d.o
        while p in (d.o, d.o2, 0):
            p = rng.randrange(0, SRAM_LAST_WORD + 8, 8)
        while q in (d.o, d.o2, 0, p):
            q = rng.randrange(0, SRAM_LAST_WORD + 8, 8)
        w_hi = w_lo = 0
        while w_hi in (0, w_lo):
            w_hi = rng.getrandbits(64)
        while w_lo in (0, w_hi):
            w_lo = rng.getrandbits(64)
        assert base + REGION <= ADDR_56 + 1
        await self._write_aperture(base, shaped=True)
        sram_g = self._global(SRAM_BASE)
        await self.infilt.program(0, _entry(sram_g, sram_g + SRAM_SIZE - 1))
        await self.infilt.program(1, _entry(SRAM_BASE, SRAM_BASE + SRAM_SIZE - 1))
        cells = []
        fails = []
        for name, op, ga, data in (
            ("high_wr", SepAxiOp.WRITE, sram_g + p, w_hi),
            ("low_wr", SepAxiOp.WRITE, SRAM_BASE + q, w_lo),
            ("high_rd", SepAxiOp.READ, sram_g + q, w_lo),
            ("low_rd", SepAxiOp.READ, SRAM_BASE + p, w_hi),
        ):
            r = rebase(ga, self.ap_base, self.ap_size)
            assert r.in_window == name.startswith("high") and r.forwarded
            try:
                cells.append(
                    await self._wide_cell(
                        name, op, ga, r.local, data, length=8, chk="CHK-REBASE-HIGH"
                    )
                )
            except AssertionError as err:
                fails.append(str(err))
                self.logger.error("%s", err)
        if fails:
            return fails
        self.logger.info(
            "CHK-REBASE-HIGH PASS: cfg=E base=0x%014x size=0x%x end=0x%x [%s]",
            base,
            REGION,
            base + REGION,
            "] [".join(cells),
        )
        return fails

    async def _wide_base_cells(self) -> list[str]:
        """CHK-REBASE-WIDE: rebase and pass-through at an unaligned 56-bit base.

        Every cell runs; the failure lines are returned so the caller raises them
        after the later steps."""
        d = self.d
        rng = SepSeededRng(self.random_seed() ^ _BASE_D_SALT)
        base = BASE_D_HIGH | (rng.randrange(0, 0x7F) << 24) | rng.getrandbits(24) | BASE_D_ONES
        base &= ~(GLOBAL_BASE_GRANULE - 1)
        k_rd, k_wr, k_pl = (rng.randrange(0, 8) for _ in range(3))
        while k_pl == k_wr:
            k_pl = rng.randrange(0, 8)
        prior = d.w.to_bytes(8, "little")
        b_wr = prior[k_wr]
        while b_wr == prior[k_wr]:
            b_wr = rng.getrandbits(8)
        b_pl = prior[k_pl]
        while b_pl == prior[k_pl]:
            b_pl = rng.getrandbits(8)
        assert base + REGION <= ADDR_56 + 1
        await self._write_aperture(base, shaped=True)
        sram_g = self._global(SRAM_BASE)
        await self.infilt.program(0, _entry(sram_g, sram_g + SRAM_SIZE - 1))
        await self.infilt.program(1, _entry(SRAM_BASE, SRAM_BASE + SRAM_SIZE - 1))
        m1 = d.m1.to_bytes(8, "little")
        word = bytearray(prior)
        word[k_wr] = b_wr
        word[k_pl] = b_pl
        cells = []
        fails = []
        for name, op, ga, data in (
            ("win_rd", SepAxiOp.READ, sram_g + d.o + k_rd, m1[k_rd]),
            ("win_wr", SepAxiOp.WRITE, sram_g + d.o2 + k_wr, b_wr),
            ("plain_wr", SepAxiOp.WRITE, SRAM_BASE + d.o2 + k_pl, b_pl),
            ("plain_rd", SepAxiOp.READ, SRAM_BASE + d.o2 + k_wr, word[k_wr]),
        ):
            r = rebase(ga, self.ap_base, self.ap_size)
            assert r.in_window == name.startswith("win") and r.forwarded
            try:
                cells.append(await self._wide_cell(name, op, ga, r.local, data))
            except AssertionError as err:
                fails.append(str(err))
                self.logger.error("%s", err)
        want = int.from_bytes(word, "little")
        direct = await self._lsu_rd(SRAM_BASE + d.o2, 8, shaped=True)
        line = (
            f"cfg=D base=0x{base:014x} size=0x{REGION:x} cells={len(cells)} "
            f"prior_wr=0x{prior[k_wr]:02x} prior_pl=0x{prior[k_pl]:02x} "
            f"lsu_direct=0x{direct:016x} expected=0x{want:016x} [" + "] [".join(cells) + "]"
        )
        if fails or len(cells) != 4 or direct != want:
            fails.append(f"CHK-REBASE-WIDE FAIL: {line}")
            self.logger.error("%s", fails[-1])
            return fails
        self.logger.info("CHK-REBASE-WIDE PASS: %s", line)
        return fails

    async def _restore_aperture(self) -> None:
        await self.infilt.set_enabled(0, False)
        await self.infilt.set_enabled(1, False)
        await self._write_aperture(RESTORE_BASE)
        base1, size1 = await self._read_aperture()
        self.logger.info(
            "INFO-APERTURE-RESTORE LOG: SEP_GLOBAL_BASE_ADDR=0x%x SEP_REGION_SIZE=0x%x",
            base1,
            size1,
        )

    async def _wide_leg(self) -> None:
        """The ``_wide`` entry: stage M1 and W in SRAM, configuration D, the restore."""
        d = self.d
        self.ap_size = REGION
        for a, v in ((SRAM_BASE + d.o, d.m1), (SRAM_BASE + d.o2, d.w)):
            await self._lsu_wr(a, v, 8)
            got = await self._lsu_rd(a, 8)
            line = f"addr=0x{a:08x} staged=0x{v:016x} readback=0x{got & ADDR_64:016x}"
            if (got & ADDR_64) != v:
                raise AssertionError(f"CTRL-REBASE-STAGE FAIL: {line}")
            self.logger.info("CTRL-REBASE-STAGE PASS: %s", line)
        fails = await self._wide_base_cells()
        await self._restore_aperture()
        await self.xext.stop()
        await self.csr.stop()
        await self.inflt.stop()
        if fails:
            raise AssertionError("; ".join(fails))

    async def _reset_window_cells(self) -> None:
        """CHK-REBASE-RESET: the window at the RDL reset aperture.

        Runs outside the graded window. The SRAM read is graded on its
        response, its data and its PR-XEXT address; the top-word read and the
        read of the first address above the window are graded on their PR-XEXT
        address, and their responses are logged.
        """
        d = self.d
        sram_g = self._global(SRAM_BASE)
        above = self.ap_base + self.ap_size
        top = above - 8
        await self.infilt.program(0, _entry(sram_g, sram_g + SRAM_SIZE - 1))
        await self.infilt.program(1, _entry(above - 0x10, above + 0xF))

        ga = sram_g + d.o
        r = rebase(ga, self.ap_base, self.ap_size)
        assert r.in_window and r.local == SRAM_BASE + d.o
        mx = self.xext.mark()
        seq = await self._si(SepAxiOp.READ, ga, length=8)
        seen = self.xext.addrs(mx, "ar")
        sram = (
            f"global=0x{ga:x} model_local=0x{r.local:x} "
            f"local_seen={'|'.join(hex(a or 0) for a in seen) or 'none'} "
            f"resp={_RESP.get(seq.resp_code)} rdata=0x{seq.rdata:x} staged=0x{d.m1:x}"
        )
        bad = seq.resp_code != RESP_OKAY or seq.rdata != d.m1 or seen != [r.local]

        cells = {}
        for name, ga, length in (("top", top, 8), ("above", above, 1)):
            r = rebase(ga, self.ap_base, self.ap_size)
            assert r.in_window == (name == "top") and r.forwarded
            mx = self.xext.mark()
            seq = await self._si(SepAxiOp.READ, ga, length=length, ungraded=True)
            if seq.timed_out:
                raise AssertionError(
                    f"CHK-REBASE-RESET FAIL: {name} read 0x{ga:x} got no response in the bounded wait"
                )
            seen = self.xext.addrs(mx, "ar")
            cells[name] = (
                f"global=0x{ga:x} model_local=0x{r.local:x} "
                f"local_seen={'|'.join(hex(a or 0) for a in seen) or 'none'} "
                f"resp={_RESP.get(seq.resp_code)} (not graded)"
            )
            bad = bad or seen != [r.local]

        line = (
            f"base=0x{self.ap_base:x} size=0x{self.ap_size:x} sram=[{sram}] "
            f"top=[{cells['top']}] above=[{cells['above']}]"
        )
        if bad:
            raise AssertionError(f"CHK-REBASE-RESET FAIL: {line}")
        self.logger.info("CHK-REBASE-RESET PASS: %s", line)
        await self.infilt.set_enabled(0, False)
        await self.infilt.set_enabled(1, False)

    # --------------------------------------------------------------- scenario
    async def run_scenario(self) -> None:
        self.d = _Draw.from_seed(self.random_seed())
        self.logger.info("REBASE draw: %s", self.d.summary())
        d = self.d

        # Step 1.
        await self._bring_up()
        self.infilt = SepFilterBank(self, "in")
        self.outfilt = SepFilterBank(self, "out")
        self.xext = SepFabricTap("PR-XEXT").start()
        self.csr = SepFabricTap("PR-CSR").start()
        self.inflt = SepFabricTap("PR-INFLT").start()
        if self._leg() == WIDE_LEG:
            await self._wide_leg()
            return

        # Step 2.
        base0, size0 = await self._read_aperture()
        self.logger.info(
            "INFO-APERTURE-RESET LOG: SEP_GLOBAL_BASE_ADDR=0x%x SEP_REGION_SIZE=0x%x", base0, size0
        )

        # Step 3: stage M1, M3 in SRAM and M2 in a cold scratch word.
        sram_rd = SRAM_BASE + d.o
        sram_wr = SRAM_BASE + d.o2
        scr = SCRATCH_COLD + d.s
        await self._lsu_wr(sram_rd, d.m1, 8)
        await self._lsu_wr(sram_wr, d.m3, 8)
        await self._lsu_wr(scr, d.m2, 4)
        for a, v, n, mask in (
            (sram_rd, d.m1, 8, ADDR_64),
            (sram_wr, d.m3, 8, ADDR_64),
            (scr, d.m2, 4, 0xFFFF_FFFF),
        ):
            got = await self._lsu_rd(a, n)
            got = lane32(got, a) if n == 4 else got
            if (got & mask) != v:
                raise AssertionError(f"STAGE FAIL: 0x{a:08x} read back 0x{got:x}, staged 0x{v:x}")

        # Step 4: configuration A.
        self.ap_size = REGION
        await self._write_aperture(BASE_A)
        G = self.ap_base

        # Step 5. Entry 1 first: the sampler of sep_inbound_filter_allow_cg
        # scores the window of the last entry programmed, and the SRAM entry
        # carries both the read and the write allow cell.
        scr_g = self._global(SCRATCH_COLD)
        sram_g = self._global(SRAM_BASE)
        await self.infilt.program(1, _entry(scr_g, scr_g + SCRATCH_BANK - 1))
        await self.infilt.program(0, _entry(sram_g, sram_g + SRAM_SIZE - 1))

        # Steps 6 to 9: in-window rebase, three legs.
        self._open()
        ga = sram_g + d.o
        n = self._local(ga)
        mk = self.xext.mark()
        seq = await self._si(SepAxiOp.READ, ga, length=8)
        seen = self.xext.addrs(mk, "ar")
        line = (
            f"leg=sram_rd base=0x{G:x} size=0x{self.ap_size:x} global=0x{ga:x} "
            f"local_seen={'|'.join(hex(a or 0) for a in seen) or 'none'} "
            f"resp={_RESP.get(seq.resp_code)} rdata_lo=0x{seq.rdata & 0xFFFF_FFFF:x} "
            f"staged=0x{d.m1:x} wdata=na lsu_direct=na"
        )
        if seq.resp_code != RESP_OKAY or seq.rdata != d.m1 or seen != [n]:
            raise AssertionError(
                f"CHK-REBASE FAIL: {line} rdata=0x{seq.rdata:x} model_local=0x{n:x}"
            )
        self.logger.info("CHK-REBASE PASS: %s", line)

        ga = scr_g + d.s
        n = self._local(ga)
        mc = self.csr.mark()
        seq = await self._si(SepAxiOp.READ, ga, length=8)
        seen = self.csr.addrs(mc, "ar")
        r_lo = seq.rdata & 0xFFFF_FFFF
        line = (
            f"leg=scratch_rd base=0x{G:x} size=0x{self.ap_size:x} global=0x{ga:x} "
            f"local_seen={'|'.join(hex(a or 0) for a in seen) or 'none'} "
            f"resp={_RESP.get(seq.resp_code)} rdata_lo=0x{r_lo:x} staged=0x{d.m2:x} "
            f"wdata=na lsu_direct=na rsvd_hi=0x{seq.rdata >> 32:x}"
        )
        if seq.resp_code != RESP_OKAY or r_lo != d.m2 or seen != [n]:
            raise AssertionError(f"CHK-REBASE FAIL: {line} model_local=0x{n:x}")
        self.logger.info("CHK-REBASE PASS: %s", line)

        ga = sram_g + d.o2
        n = self._local(ga)
        mk = self.xext.mark()
        seq = await self._si(SepAxiOp.WRITE, ga, length=8, wdata=d.w)
        seen = self.xext.addrs(mk, "aw")
        self._close()
        direct = await self._lsu_rd(sram_wr, 8)
        line = (
            f"leg=sram_wr base=0x{G:x} size=0x{self.ap_size:x} global=0x{ga:x} "
            f"local_seen={'|'.join(hex(a or 0) for a in seen) or 'none'} "
            f"resp={_RESP.get(seq.resp_code)} rdata_lo=na staged=0x{d.m3:x} "
            f"wdata=0x{d.w:x} lsu_direct=0x{direct:x}"
        )
        if seq.resp_code != RESP_OKAY or seen != [n] or direct != d.w:
            raise AssertionError(f"CHK-REBASE FAIL: {line} model_local=0x{n:x}")
        self.logger.info("CHK-REBASE PASS: %s", line)

        await self._syscsr_prot_leg(scr_g + d.s, scr)

        # Steps 10 to 13: unreachable units, configuration A.
        await self._unit_cells("A")

        # Steps 14 to 17: filter-first corner.
        await self.infilt.set_enabled(0, False)
        await self.infilt.set_enabled(1, False)
        await self.infilt.program(2, _entry(SRAM_BASE, SRAM_BASE + SRAM_SIZE - 1))
        self._open()
        ga = sram_g + d.o
        mx = self.xext.mark()
        seq_g = await self._si(SepAxiOp.READ, ga, length=8)
        xg = self.xext.count(mx)
        pa = SRAM_BASE + d.o
        assert not rebase(pa, self.ap_base, self.ap_size).in_window
        mx = self.xext.mark()
        seq_p = await self._si(SepAxiOp.READ, pa, length=8)
        xp = self.xext.count(mx, "ar")
        line = (
            f"global_resp={_RESP.get(seq_g.resp_code)} plain_resp={_RESP.get(seq_p.resp_code)} "
            f"plain_rdata=0x{seq_p.rdata:x} staged=0x{d.m1:x} xext_global={xg} xext_plain={xp}"
        )
        if (
            seq_g.resp_code != RESP_DECERR
            or xg != 0
            or seq_p.resp_code != RESP_OKAY
            or seq_p.rdata != d.m1
            or xp != 1
        ):
            self._close()
            raise AssertionError(f"CHK-REBASE-FILTER-FIRST FAIL: {line}")
        self.logger.info("CHK-REBASE-FILTER-FIRST PASS: %s", line)
        # The cp_filter_order codes of the two reads sample only on this
        # release, inside the window, after the check passed.
        await self._label(set_rebase_pass)
        self._close()
        await self.infilt.set_enabled(2, False)

        # Steps 18 to 25: configuration B, ignored size writes and window edges.
        await self._write_aperture(BASE_B)
        G = self.ap_base
        await self._size_writes_ignored()
        await self.infilt.program(0, _entry(G - 0x10, G + 0xF))
        await self.infilt.program(1, _entry(G + REGION - 0x10, G + REGION + 0xF))
        self._open()
        seen_by: dict[str, str] = {}
        for name, off, length in (
            ("bottom", 0, 8),
            ("top", REGION - 8, 8),
            ("last_byte", REGION - 1, 1),
        ):
            seen_by[name] = await self._expect_forwarded("CHK-REBASE-EDGE", name, G + off, length)
        # Entries 0 and 1 admit both addresses, so each must leave the filter
        # once (PR-INFLT) and be refused past it, at or above the crossbar limit.
        above = await self._expect_refused("CHK-REBASE-EDGE", G + REGION, length=1, admitted=True)
        below = await self._expect_refused("CHK-REBASE-EDGE", G - 1, length=1, admitted=True)
        self._close()
        self.logger.info(
            "CHK-REBASE-EDGE PASS: cfg=B base=0x%x size=0x%x bottom_seen=%s top_seen=%s "
            "last_byte_seen=%s above=[%s] below=[%s]",
            G,
            REGION,
            seen_by["bottom"],
            seen_by["top"],
            seen_by["last_byte"],
            above,
            below,
        )
        await self._base_low_bits_cells()

        # Steps 26 to 28: crossbar limit, at unchanged addresses outside the window.
        await self.infilt.set_enabled(1, False)
        await self.infilt.program(0, _entry(XBAR_LIMIT - 0x10, XBAR_LIMIT + 0xFF))
        self._open()
        ga = XBAR_LIMIT - 8
        assert not rebase(ga, self.ap_base, self.ap_size).in_window
        below_seen = await self._expect_forwarded("CTRL-REBASE-XBAR-LIMIT", "below", ga, 8)
        assert not rebase(XBAR_LIMIT, self.ap_base, self.ap_size).in_window
        lim = await self._expect_refused(
            "CHK-REBASE-XBAR-LIMIT", XBAR_LIMIT, length=8, csr=True, admitted=True
        )
        self._close()
        self.logger.info(
            "CHK-REBASE-XBAR-LIMIT PASS: cfg=B below_seen=%s local=0x%x [%s]",
            below_seen,
            XBAR_LIMIT,
            lim,
        )

        # Steps 29 to 34: configuration C, unreachable units and the window
        # top at the crossbar limit.
        await self.infilt.set_enabled(0, False)
        await self._write_aperture(BASE_C)
        G = self.ap_base
        await self._unit_cells("C")
        await self.infilt.program(0, _entry(G - 0x10, G + 0xF))
        await self.infilt.program(1, _entry(XBAR_LIMIT - 0x10, XBAR_LIMIT + 0xF))
        self._open()
        assert not rebase(G - 1, self.ap_base, self.ap_size).in_window
        below_c = await self._expect_forwarded("CHK-REBASE-EDGE", "below", G - 1, 1)
        top_c = await self._expect_forwarded("CHK-REBASE-EDGE", "top", G + REGION - 8, 8)
        above_c = await self._expect_refused(
            "CHK-REBASE-EDGE", G + REGION, length=8, csr=True, admitted=True
        )
        self._close()
        self.logger.info(
            "CHK-REBASE-EDGE PASS: cfg=C base=0x%x size=0x%x below_seen=%s top_seen=%s above=[%s]",
            G,
            REGION,
            below_c,
            top_c,
            above_c,
        )

        # Steps 35 to 37: local addresses at or above the limit, outside the window.
        await self.infilt.set_enabled(0, False)
        above_ranges = ((ABOVE_LIMIT, ABOVE_LIMIT + 0xFF), (0xC000_0000, 0xCFFF_FFFF))
        for idx, (lo, hi) in enumerate(above_ranges):
            await self.infilt.program(idx, _entry(lo, hi))
        # Both entries hold their programmed range and admit every probed
        # address (8-byte aligned ranges, so the 8-byte granule leaves START_ADDR
        # and END_ADDR unchanged). Each refusal below must also show the request
        # leaving the filter on PR-INFLT.
        for idx, (lo, hi) in enumerate(above_ranges):
            _, rb_lo, rb_hi = await self.infilt.read_entry(idx)
            if (rb_lo, rb_hi) != (lo, hi):
                raise AssertionError(
                    f"CTRL-REBASE-ABOVE FAIL: entry {idx} read back START=0x{rb_lo:x} "
                    f"END=0x{rb_hi:x}, programmed 0x{lo:x}..0x{hi:x}"
                )
        for addr in [ABOVE_LIMIT] + [a for _, a in CPU_RESOURCES]:
            for write in (False, True):
                v = self.infilt.model.verdict(addr, write=write, prot1=SI_NS, user=0)
                assert v.allowed, f"model: entry does not admit 0x{addr:x} ({v.summary()})"
        control_seen = f"{below_seen} entries_admit=1"
        self._open()
        assert not rebase(ABOVE_LIMIT, self.ap_base, self.ap_size).in_window
        line = await self._expect_refused(
            "CHK-REBASE-ABOVE",
            ABOVE_LIMIT,
            length=8,
            csr=True,
            admitted=True,
            extra=f" control_seen={control_seen}",
        )
        self.logger.info("CHK-REBASE-ABOVE PASS: %s", line)
        for name, addr in CPU_RESOURCES:
            for direction in ("R", "W"):
                line = await self._expect_refused(
                    "CHK-REBASE-ABOVE",
                    addr,
                    length=4,
                    direction=direction,
                    wdata=d.cpu_res_word,
                    csr=True,
                    admitted=True,
                    extra=f" control_seen={control_seen} unit={name}",
                )
                self.logger.info("CHK-REBASE-ABOVE PASS: %s", line)
        self._close()

        # Step 37a: configuration E, an aligned base with the high bits set.
        rng_e = SepSeededRng(self.random_seed() ^ _BASE_E_SALT)
        deferred = []
        for field in (None, *BASE_E_PINNED):
            deferred += await self._high_base_cells(rng_e, field)

        # Step 38: clean-up.
        await self._restore_aperture()

        # Steps 39 to 43: the window at the reset aperture.
        await self._reset_window_cells()
        await self.xext.stop()
        await self.csr.stop()
        await self.inflt.stop()
        if deferred:
            raise AssertionError("; ".join(deferred))
