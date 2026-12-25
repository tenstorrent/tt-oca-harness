# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Partial-lane read determinism on the 64-bit CPU-LSU bus.

Run mode: no_cpu with +skip_fuse_sense. A read narrower than the bus beat only obligates
the responder to drive the addressed byte lanes. A 32-bit CSR endpoint
leaves RDATA[63:32] undriven, a narrow-ARSIZE beat leaves every non-addressed
lane undriven. Yet the value the VIP hands the test must be a pure function
of the addressed lanes. Complements ``sep_axi_strobe_window_test`` (write-side
lane masking): here the WRITE is trusted and the READ extraction is on trial.

Every read is compared against an independent golden AND repeated after a
disturbing read of an unrelated value, so a result that depends on undriven
lanes or leftover channel state fails as a mismatch rather than passing by
coincidence.

`[RANDCFG]`: ``SepAxiPartialLaneReadCfg`` owns stimulus + goldens. Required
cells run on every seed; the seed varies order, addresses, and data only.

  CHK-CSR-LANE   : SEP_SW_DEBUG (64-bit register, one field [31:0]) write ->
                   two 4-byte readbacks with a checked disturbing read of a
                   non-zero register this leaf does not write (graded against
                   its RDL reset) between them; both exact, both identical. All-zeros and all-ones always run.
  CHK-SRAM-SLICE : all 36 contiguous (offset, length) byte-run reads of a
                   primed random 64-bit SRAM word; each read twice around a
                   checked complement-word disturb; exact slice golden.
  CHK-ARSIZE     : all 14 aligned narrow-ARSIZE cells (AxSIZE 0/1/2 at every
                   legal lane offset) on the same word; exact slice golden
                   and identical on re-read around a checked disturb.
  CHK-RANDCFG    : walked cell counts held against the 8-byte-beat floors
                   (36 slices, 14 ARSIZE cells); seed and resolved knobs logged.

Crypto narrow-read leg. The host path to HMAC and KMAC is AXI4 from the SEP
fabric, narrowed to 32-bit AXI and converted to AXI4-Lite
(hw/sys/sep/doc/crypto.adoc:85-91, hmac.adoc:25-26, kmac.adoc:25 with
aes.adoc:29), so a narrow read returns the addressed bytes of the register
(IHI 0022 A3.4.3), and "A narrow read inside a register returns OKAY"
(hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:410-415,
PERIPH_BUS_ERR_STATUS description). Each access
carries the LSU attributes cpu.adoc states: AxPROT 0b001 (cpu.adoc:86-95),
AxCACHE 0b0000, the LSU value for a side-effect region (cpu.adoc:123-125; crt0
marks the crypto region side-effect), AxREGION address[31:28]
(cpu.adoc:125-126), and ``SEP_SOURCE_ID`` in AxUSER (cpu.adoc:48-49). WUSER
carries ``SEP_SOURCE_ID`` as bench shaping: it has no defined attribute
(doc/integrator/src/smu-composition.adoc:213-215). Each read is one beat at its
exact address and size, as the LSU issues it to a side-effect region.

  CHK-CRYPTO-NARROW-RD : an HMAC ``CFG`` byte read at +1 returns bits [15:8]
                   of the RDL reset on the bits that have one (``digest_size``,
                   ``key_length``; ``hmac_en`` and ``sha_en`` have no reset and
                   are not graded). KMAC ``PREFIX_0`` (sw=rw, one 32-bit field)
                   holds a seeded word with four distinct non-zero bytes; a byte
                   read at +1, a halfword read at +2 and a byte read at +3 each
                   return the addressed bytes of it. Every narrow read answers
                   OKAY and is followed by an aligned 4-byte read that answers
                   OKAY and returns the whole graded word. ``PREFIX_0`` is then
                   written back to its RDL reset and reads back that value.
  CTRL-CRYPTO-NARROW-RD-AR : s_axi presented each narrow read at the drawn
                   address and AxSIZE.
  CTRL-CRYPTO-NARROW-BUSERR-PRE : the KMAC bit of ``PERIPH_BUS_ERR_STATUS``
                   reads 0 before the partial write, so a set bit after it
                   comes from that write.
  CTRL-CRYPTO-NARROW-BUSERR-AW : s_axi presented the partial write, a byte
                   write at ``PREFIX_0`` +1, at that address and AxSIZE 0, so
                   its strobe misses three bytes the register owns.
  CTRL-CRYPTO-NARROW-BUSERR-SET : the KMAC bit of ``PERIPH_BUS_ERR_STATUS``
                   is set after the partial write, so the clear below has a
                   latched bit to clear: the bit latches on "a partial write: a
                   byte strobe that misses a byte the register owns"
                   (sep_cpu_ctrl.rdl:410-413). The line logs the write response.
  CHK-CRYPTO-NARROW-BUSERR-CLEAR : after a write of
                   ``PERIPH_BUS_ERR_CLEAR.kmac``, the KMAC bit of
                   ``PERIPH_BUS_ERR_STATUS`` reads 0: the bit "is held until the
                   matching PERIPH_BUS_ERR_CLEAR bit is written"
                   (sep_cpu_ctrl.rdl:410-415; crypto.adoc:156-159).
  INFO-KMAC-MSGFIFO-RD : one 4-byte read of the KMAC MSG_FIFO window
                   (``KMAC_MSG_FIFO_MEM_BASE_ADDR``) after the clear. kmac.rdl
                   declares the window and the OpenTitan register text calls it
                   write-only; no text states the response or data of a read,
                   or whether it latches the KMAC bit. The line logs the
                   response, the data and ``PERIPH_BUS_ERR_STATUS`` after the
                   read; a write of ``PERIPH_BUS_ERR_CLEAR.kmac`` follows.

System CSR narrow-read leg. The warm scratch bank and the AP and STEE output
remap banks are 64-bit register blocks behind an AXI4-Lite port of the SEP
AXI4 fabric (hw/sys/sep/doc/fabric.adoc:20-25: the axi_to_axi_lite bridge
serves register regions with single beats), so a narrow read returns the
addressed bytes of the register (IHI 0022 A3.4.3).

  CHK-SYSCSR-NARROW-RD : warm scratch ``SCRATCH_0_`` holds a seeded word with
                   four distinct non-zero bytes; a byte read at +1, a halfword
                   read at +2 and a byte read at +3 each return the addressed
                   bytes of it. Each AP and STEE output remap copy holds a seeded
                   ``REGION_ATTRS`` low word inside the ``offset`` field mask
                   (output_remap.rdl), and a byte read at +3 returns bits
                   [31:24] of it under that mask. Every access answers OKAY,
                   every narrow read is followed by an aligned 4-byte read that
                   returns the whole word, and each register is written back to
                   its RDL reset and reads back that value.
  CTRL-SYSCSR-NARROW-RD-AR : s_axi presented each narrow read of this leg at
                   the drawn address and AxSIZE.

FCOV: ``sep_cpu_ctrl_reg_cg.cp_sw_debug`` samples only in the owner window of
this leaf. The window opens after the whole CHK-CSR-LANE walk has passed, holds
one all-ones write of SEP_SW_DEBUG and one 4-byte read graded on the spot, and
closes after that grade (or on its FAIL). Before the window the leaf writes 0
and reads it back exact, so a dropped window write fails. Every other access
runs outside it.
The window write and read are single beats of AxSIZE 2 (4 bytes, all four
strobes on the write), the access the bin describes.
"""

from __future__ import annotations

import cocotb
import pyuvm
from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import RESP_CODE
from env.sep_fabric_common import SEP_SOURCE_ID, lsu_attrs
from env.sep_fabric_tap import AXPROT_LSU
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import HMAC, KMAC, SEP_CPU_CTRL, RegBlock, indexed_block_count, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_addr_handshake, take_handshake
from seq_lib.sep_axi_partial_lane_read_seq import (
    ARSIZE_CELL_FLOOR,
    LOCAL_BASE_ADDR_ADDR,
    LOCAL_BASE_ADDR_EXP,
    SLICE_CELL_FLOOR,
    SW_DEBUG_ADDR,
    SepAxiPartialLaneRead,
    SepAxiPartialLaneReadCfg,
)
from seq_lib.sep_fabric_csr_bank_seq import (
    AP_BASE,
    REMAP_ATTRS,
    REMAP_OFFSET_LO_MASK,
    REMAP_STRIDE,
    STEE_BASE,
)

TEST = "sep_axi_partial_lane_read_test"
# AxSIZE of the window write and read: 4 bytes per beat.
_WINDOW_AXSIZE = 2

# Pattern of the windowed write, and the value the register holds before it.
# The leaf writes and reads back _WINDOW_PRE outside the window, so a dropped
# window write reads _WINDOW_PRE and fails the window grade on every seed.
_WINDOW_PATTERN = 0xFFFF_FFFF
_WINDOW_PRE = 0x0000_0000

RESP_OKAY = RESP_CODE["OKAY"]
RESP_DECERR = RESP_CODE["DECERR"]
# Seed salt of the crypto narrow-read leg: its draw does not shift the
# SepAxiPartialLaneReadCfg stream.
_CRYPTO_NARROW_SALT = 0x4E41_5252

_HMAC_CFG = HMAC.addr("CFG")
_HMAC_CFG_GRADED = HMAC.mask("CFG") & ~HMAC.unreset_mask("CFG")
_HMAC_CFG_RESET = HMAC.reset_raw("CFG") & _HMAC_CFG_GRADED
_KMAC_PREFIX_0 = KMAC.addr("PREFIX_0_")
_KMAC_PREFIX_0_RESET = KMAC.reset32("PREFIX_0_")
_KMAC_PREFIX_0_MASK = KMAC.mask32("PREFIX_0_")
_KMAC_MSG_FIFO = sym("KMAC_MSG_FIFO_MEM_BASE_ADDR")
# Byte offset of the partial write inside PREFIX_0: a 1-byte strobe misses the
# other three bytes of its one 32-bit field.
_KMAC_PARTIAL_OFF = 1
_PERIPH_ERR_STATUS = SEP_CPU_CTRL.addr("PERIPH_BUS_ERR_STATUS")
_PERIPH_ERR_CLEAR = SEP_CPU_CTRL.addr("PERIPH_BUS_ERR_CLEAR")
_PERIPH_ERR_KMAC = SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_STATUS", "kmac")
_PERIPH_CLEAR_KMAC = SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_CLEAR", "kmac")

# Seed salt of the system CSR narrow-read leg.
_SYSCSR_NARROW_SALT = 0x5359_4E52
_SCRATCH_WARM = RegBlock("SEP_SCRATCH_WRAP_SCRATCH_WARM")
_SCRATCH_WARM_0 = _SCRATCH_WARM.addr("SCRATCH_0_")
_SCRATCH_WARM_0_RESET = _SCRATCH_WARM.reset32("SCRATCH_0_")
_SCRATCH_WARM_0_MASK = _SCRATCH_WARM.mask32("SCRATCH_0_")
_REMAP_ATTRS_RESET_LO = RegBlock("OUTPUT_REMAP").reset32("REGION_REGION_ATTRS")
_REMAP_COPIES = indexed_block_count("SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP")
# Bits [31:24] of REGION_ATTRS hold offset field bits, so the +3 byte read is graded.
if (REMAP_OFFSET_LO_MASK >> 24) & 0xFF == 0:
    raise ImportError("REGION_ATTRS.offset holds no bit in [31:24]; the +3 read grades nothing")
_SCRATCH_NARROW = ((1, 0), (2, 1), (3, 0))
_REMAP_NARROW = ((3, 0),)

# (byte offset, AxSIZE) of each narrow read. HMAC CFG holds no field above
# bit 14, so only +1 has graded bits; KMAC PREFIX_0 is graded at every offset.
_HMAC_NARROW = ((1, 0),)
_KMAC_NARROW = ((1, 0), (2, 1), (3, 0))


@pyuvm.test()
class sep_axi_partial_lane_read_test(sep_base_test):
    """Narrow-read lane extraction: exact goldens, repeatable around disturbs."""

    async def run_scenario(self) -> None:
        self.cfg_lane = SepAxiPartialLaneReadCfg(self.random_seed())
        self.logger.info("partial-lane config: %s", self.cfg_lane.summary())
        n_slice = len(self.cfg_lane.slice_specs)
        n_arsize = len(self.cfg_lane.arsize_specs)
        assert n_slice == SLICE_CELL_FLOOR, (
            f"CHK-RANDCFG FAIL: walked {n_slice} byte-run slices, want {SLICE_CELL_FLOOR}"
        )
        assert n_arsize == ARSIZE_CELL_FLOOR, (
            f"CHK-RANDCFG FAIL: walked {n_arsize} ARSIZE cells, want {ARSIZE_CELL_FLOOR}"
        )
        assert self.cfg_lane.csr_patterns[:2] == [0x0000_0000, 0xFFFF_FFFF], (
            "CHK-RANDCFG FAIL: all-zeros and all-ones CSR patterns not first"
        )
        self.logger.info(
            "CHK-RANDCFG PASS: seed=%d word=0x%016x @0x%08x slices=%d arsize=%d csr_patterns=%d",
            self.cfg_lane.seed,
            self.cfg_lane.word,
            self.cfg_lane.sram_addr,
            n_slice,
            n_arsize,
            len(self.cfg_lane.csr_patterns),
        )
        await self.bring_up_no_cpu()
        self.lane = SepAxiPartialLaneRead(self)
        await self._chk_csr_lane()
        await self._chk_csr_lane_window()
        await self._chk_sram_slice()
        await self._chk_arsize()
        await self._chk_crypto_narrow()
        await self._chk_syscsr_narrow()
        self.logger.info(
            "partial-lane read PASS: CSR repeats, %d byte-run slices, and %d "
            "narrow-ARSIZE cells all exact and repeatable",
            n_slice,
            n_arsize,
        )

    async def _disturb_csr(self) -> None:
        """Checked disturbing read between repeats: a non-zero register this leaf
        does not write, graded against its RDL reset."""
        got = await self.lane.read(LOCAL_BASE_ADDR_ADDR, 4)
        assert got == LOCAL_BASE_ADDR_EXP, (
            f"disturb read LOCAL_BASE_ADDR 0x{got:08x} != 0x{LOCAL_BASE_ADDR_EXP:08x}"
        )

    async def _disturb_sram(self) -> None:
        """Checked disturbing read between repeats (complement neighbor word)."""
        cfg = self.cfg_lane
        got = await self.lane.read(cfg.disturb_addr, 8)
        assert got == cfg.disturb_word, (
            f"disturb read @0x{cfg.disturb_addr:08x} 0x{got:016x} != 0x{cfg.disturb_word:016x}"
        )

    async def _chk_csr_lane(self) -> None:
        """4-byte reads of SEP_SW_DEBUG, a 64-bit register whose only field is [31:0]."""
        for pattern in self.cfg_lane.csr_patterns:
            await self._sw_debug_write(pattern)
            first = await self.lane.read(SW_DEBUG_ADDR, 4)
            await self._disturb_csr()
            second = await self.lane.read(SW_DEBUG_ADDR, 4)
            assert first == pattern, f"CHK-CSR-LANE 0x{pattern:08x}: first read 0x{first:08x}"
            assert second == first, (
                f"CHK-CSR-LANE 0x{pattern:08x}: repeat 0x{second:08x} != "
                f"first 0x{first:08x} (read depends on leftover bus state)"
            )
        self.logger.info(
            "CHK-CSR-LANE PASS: %d patterns [%s] read back exact and repeatable "
            "through the half-driven CSR beat @0x%08x",
            len(self.cfg_lane.csr_patterns),
            ", ".join(f"0x{p:08x}" for p in self.cfg_lane.csr_patterns),
            SW_DEBUG_ADDR,
        )

    async def _sw_debug_write(self, pattern: int) -> None:
        """4-byte write of ``pattern`` to SEP_SW_DEBUG (all four strobes)."""
        await self.lane.write(SW_DEBUG_ADDR, pattern, 4)

    async def _held(self, channel: str, access, addr: int, size: int, ctrl: str):
        """Run ``access`` with its s_axi ``channel`` handshake held against ``addr``
        and ``size``; return the access result and the presented handshake."""
        task = cocotb.start_soon(capture_addr_handshake(channel))
        result = await access
        hs = take_handshake(task)
        if hs is None or hs["addr"] != addr or hs["size"] != size:
            raise AssertionError(
                f"CTRL-MISSING {ctrl}: expected addr=0x{addr:08x} size={size}, presented {hs}"
            )
        return result, hs

    async def _window_write(self, pattern: int) -> None:
        """One AxSIZE-2 write of ``pattern`` to SEP_SW_DEBUG (all four strobes)."""
        seq = SepAxiAccessSeq(
            "lane_wr_window",
            op=SepAxiOp.WRITE,
            addr=SW_DEBUG_ADDR,
            wdata=pattern,
            length=4,
            size=_WINDOW_AXSIZE,
        )
        _, aw = await self._held(
            "aw", self.start_seq(seq), SW_DEBUG_ADDR, _WINDOW_AXSIZE, "CSR-LANE-AW"
        )
        self.logger.info(
            "CTRL-CSR-LANE-AW PASS: window write AW addr=0x%08x size=%d",
            aw["addr"],
            aw["size"],
        )
        if not seq.resp_ok:
            raise AssertionError(f"CHK-CSR-LANE FAIL: window write @0x{SW_DEBUG_ADDR:08x} not OKAY")

    async def _chk_csr_lane_window(self) -> None:
        """One write + exact 4-byte read inside the owner window, after CHK-CSR-LANE passed.

        Before the window the register is written with ``_WINDOW_PRE`` and read
        back exact, so the window read can equal ``_WINDOW_PATTERN`` only if the
        window write landed.
        """
        await self._sw_debug_write(_WINDOW_PRE)
        pre = await self.lane.read(SW_DEBUG_ADDR, 4)
        if pre != _WINDOW_PRE:
            raise AssertionError(
                f"CHK-CSR-LANE FAIL: pre-window read 0x{pre:08x} != written 0x{_WINDOW_PRE:08x}"
            )
        self.logger.info(
            "CHK-CSR-LANE PASS: pre-window read 0x%08x == written 0x%08x @0x%08x",
            pre,
            _WINDOW_PRE,
            SW_DEBUG_ADDR,
        )
        open_graded_window(TEST, self.logger)
        try:
            await self._window_write(_WINDOW_PATTERN)
            got, ar = await self._held(
                "ar",
                self.lane.read(SW_DEBUG_ADDR, 4, size=_WINDOW_AXSIZE),
                SW_DEBUG_ADDR,
                _WINDOW_AXSIZE,
                "ARSIZE-AR",
            )
            self.logger.info(
                "CTRL-ARSIZE-AR PASS: window read AR addr=0x%08x size=%d",
                ar["addr"],
                ar["size"],
            )
        except BaseException:
            close_graded_window(self.logger)
            raise
        if got != _WINDOW_PATTERN:
            close_graded_window(self.logger)
            raise AssertionError(
                f"CHK-CSR-LANE FAIL: window read 0x{got:08x} != written 0x{_WINDOW_PATTERN:08x}"
            )
        close_graded_window(self.logger)
        self.logger.info(
            "CHK-CSR-LANE PASS: window read 0x%08x == written 0x%08x @0x%08x axsize=%d",
            got,
            _WINDOW_PATTERN,
            SW_DEBUG_ADDR,
            _WINDOW_AXSIZE,
        )

    async def _chk_sram_slice(self) -> None:
        """Every contiguous byte-run slice of a primed word reads back exactly."""
        cfg = self.cfg_lane
        await self.lane.write(cfg.sram_addr, cfg.word, 8)
        await self.lane.write(cfg.disturb_addr, cfg.disturb_word, 8)
        for offset, length in cfg.slice_specs:
            exp = cfg.slice_golden(offset, length)
            first = await self.lane.read(cfg.sram_addr + offset, length)
            await self._disturb_sram()
            second = await self.lane.read(cfg.sram_addr + offset, length)
            assert first == exp, (
                f"CHK-SRAM-SLICE off {offset} len {length}: 0x{first:x} != "
                f"golden 0x{exp:x} (word 0x{cfg.word:016x})"
            )
            assert second == first, (
                f"CHK-SRAM-SLICE off {offset} len {length}: repeat 0x{second:x} "
                f"!= first 0x{first:x} (read depends on leftover bus state)"
            )
        self.logger.info(
            "CHK-SRAM-SLICE PASS: all %d byte-run slices of 0x%016x @0x%08x "
            "exact and repeatable around complement-word disturbs",
            len(cfg.slice_specs),
            cfg.word,
            cfg.sram_addr,
        )

    async def _chk_arsize(self) -> None:
        """Narrow-ARSIZE beats: only the addressed lanes are driven at all."""
        cfg = self.cfg_lane
        for size, offset in cfg.arsize_specs:
            length = 1 << size
            exp = cfg.slice_golden(offset, length)
            addr = cfg.sram_addr + offset
            first, _ = await self._held(
                "ar", self.lane.read(addr, length, size=size), addr, size, "ARSIZE-AR"
            )
            await self._disturb_sram()
            second, _ = await self._held(
                "ar", self.lane.read(addr, length, size=size), addr, size, "ARSIZE-AR"
            )
            assert first == exp, (
                f"CHK-ARSIZE size {size} off {offset}: 0x{first:x} != golden "
                f"0x{exp:x} (word 0x{cfg.word:016x})"
            )
            assert second == first, (
                f"CHK-ARSIZE size {size} off {offset}: repeat 0x{second:x} "
                f"!= first 0x{first:x} (read depends on leftover bus state)"
            )
        self.logger.info(
            "CTRL-ARSIZE-AR PASS: every read of the %d cells presented its drawn "
            "address and AxSIZE at the s_axi AR handshake",
            len(cfg.arsize_specs),
        )
        self.logger.info(
            "CHK-ARSIZE PASS: all %d aligned AxSIZE-0/1/2 cells extracted the "
            "addressed lanes exactly and repeatably @0x%08x",
            len(cfg.arsize_specs),
            cfg.sram_addr,
        )

    async def _lsu(
        self,
        op: SepAxiOp,
        addr: int,
        length: int,
        size: int,
        wdata: int = 0,
        *,
        ungraded: bool = False,
    ) -> SepAxiAccessSeq:
        """One single-beat s_axi access with the LSU AxPROT and AxUSER, and the
        AxREGION and side-effect AxCACHE of ``lsu_attrs``."""
        attrs = lsu_attrs(addr, size, write=op is SepAxiOp.WRITE)
        seq = SepAxiAccessSeq(
            f"crypto_narrow_{op.value}_0x{addr:08x}_l{length}",
            op=op,
            addr=addr,
            wdata=wdata,
            length=length,
            size=size,
            user=SEP_SOURCE_ID,
            prot=AXPROT_LSU,
            attrs=attrs,
            allow_ungraded_read_resp=ungraded and op is SepAxiOp.READ,
            allow_unverified_write_resp=ungraded and op is SepAxiOp.WRITE,
        )
        await self.start_seq(seq)
        return seq

    async def _presented_read(
        self, addr: int, length: int, size: int, ctrl: str = "CRYPTO-NARROW-RD-AR"
    ) -> SepAxiAccessSeq:
        """A read whose s_axi AR handshake is held against ``addr`` and ``size``."""
        task = cocotb.start_soon(capture_addr_handshake("ar"))
        seq = await self._lsu(SepAxiOp.READ, addr, length, size)
        ar = take_handshake(task)
        if ar is None or ar["addr"] != addr or ar["size"] != size:
            raise AssertionError(
                f"CTRL-MISSING {ctrl}: drawn addr=0x{addr:08x} size={size}, presented {ar}"
            )
        return seq

    async def _crypto_word(
        self, name: str, addr: int, exp: int, graded: int, tag: str = "CHK-CRYPTO-NARROW-RD"
    ) -> None:
        """Aligned 4-byte read of a register: OKAY and exact on the graded bits."""
        seq = await self._lsu(SepAxiOp.READ, addr, 4, 2)
        got = seq.rdata & graded
        if seq.resp_code != RESP_OKAY or got != exp & graded:
            raise AssertionError(
                f"{tag} FAIL: {name} aligned read @0x{addr:08x} "
                f"resp={seq.resp_code} data=0x{seq.rdata:08x} graded=0x{graded:08x}, "
                f"expected resp={RESP_OKAY} data=0x{exp & graded:08x}"
            )

    async def _crypto_write(
        self, name: str, addr: int, value: int, tag: str = "CHK-CRYPTO-NARROW-RD"
    ) -> None:
        seq = await self._lsu(SepAxiOp.WRITE, addr, 4, 2, wdata=value)
        if seq.resp_code != RESP_OKAY:
            raise AssertionError(
                f"{tag} FAIL: {name} write of 0x{value:08x} @0x{addr:08x} "
                f"resp={seq.resp_code}, expected {RESP_OKAY}"
            )

    async def _periph_err_status(self) -> int:
        seq = await self._lsu(SepAxiOp.READ, _PERIPH_ERR_STATUS, 4, 2)
        if not seq.resp_ok:
            raise AssertionError(f"PERIPH_BUS_ERR_STATUS read resp={seq.resp_code} not OKAY")
        return seq.rdata

    async def _kmac_buserr_clear(self) -> None:
        clr = await self._lsu(SepAxiOp.WRITE, _PERIPH_ERR_CLEAR, 4, 2, wdata=_PERIPH_CLEAR_KMAC)
        if not clr.resp_ok:
            raise AssertionError(f"PERIPH_BUS_ERR_CLEAR write resp={clr.resp_code} not OKAY")

    async def _kmac_partial_write(self) -> tuple[int, SepAxiAccessSeq]:
        """One byte write inside ``PREFIX_0``, whose strobe misses three bytes the
        register owns; returns ``PERIPH_BUS_ERR_STATUS`` after it and the write.

        The AW handshake is held against the drawn address and AxSIZE 0
        (CTRL-CRYPTO-NARROW-BUSERR-AW), so the write reached s_axi as a partial write.
        """
        addr = _KMAC_PREFIX_0 + _KMAC_PARTIAL_OFF
        mon = self.env.axi_monitor
        mon.arm_expected_decerr(1)
        task = cocotb.start_soon(capture_addr_handshake("aw"))
        part = await self._lsu(SepAxiOp.WRITE, addr, 1, 0, wdata=0, ungraded=True)
        aw = take_handshake(task)
        if part.resp_code != RESP_DECERR:
            mon.release_expected_decerr(1)
        if aw is None or aw["addr"] != addr or aw["size"] != 0:
            raise AssertionError(
                f"CTRL-MISSING CRYPTO-NARROW-BUSERR-AW: drawn addr=0x{addr:08x} size=0, "
                f"presented {aw}"
            )
        self.logger.info(
            "CTRL-CRYPTO-NARROW-BUSERR-AW seen: KMAC.PREFIX_0 byte write presented at "
            "0x%08x AxSIZE 0",
            addr,
        )
        return await self._periph_err_status(), part

    async def _obs_kmac_msgfifo_read(self) -> None:
        """INFO-KMAC-MSGFIFO-RD: one 4-byte read of the MSG_FIFO window, logged only,
        then PERIPH_BUS_ERR_CLEAR.kmac so the leg ends with the bit clear."""
        mon = self.env.axi_monitor
        mon.arm_expected_decerr(1)
        fifo = await self._lsu(SepAxiOp.READ, _KMAC_MSG_FIFO, 4, 2, ungraded=True)
        if fifo.resp_code != RESP_DECERR:
            mon.release_expected_decerr(1)
        status = await self._periph_err_status()
        self.logger.info(
            "INFO-KMAC-MSGFIFO-RD: addr=0x%08x resp=%d data=0x%08x periph_bus_err_status=0x%08x "
            "(no SEP or KMAC text states the response of a MSG_FIFO read or whether it "
            "latches the kmac bit)",
            _KMAC_MSG_FIFO,
            fifo.resp_code,
            fifo.rdata,
            status,
        )
        await self._kmac_buserr_clear()

    async def _chk_crypto_narrow(self) -> None:
        """HMAC and KMAC narrow reads at odd lanes; the module docstring states the contract."""
        rng = SepSeededRng(self.cfg_lane.seed ^ _CRYPTO_NARROW_SALT)
        lanes: list[int] = []
        while len(lanes) < 4:
            b = rng.randrange(1, 256)
            if b not in lanes:
                lanes.append(b)
        prefix = int.from_bytes(bytes(lanes), "little")
        self.logger.info("INFO-CRYPTO-NARROW-PLAN: kmac_prefix_0=0x%08x", prefix)

        await self._crypto_write("KMAC.PREFIX_0", _KMAC_PREFIX_0, prefix)
        targets = (
            ("HMAC.CFG", _HMAC_CFG, _HMAC_CFG_RESET, _HMAC_CFG_GRADED, _HMAC_NARROW),
            ("KMAC.PREFIX_0", _KMAC_PREFIX_0, prefix, _KMAC_PREFIX_0_MASK, _KMAC_NARROW),
        )
        rows: list[str] = []
        for name, addr, word, graded, narrow in targets:
            await self._crypto_word(name, addr, word, graded)
            for off, size in narrow:
                nbytes = 1 << size
                lane_mask = (1 << (8 * nbytes)) - 1
                exp = (word >> (8 * off)) & lane_mask
                lane_graded = (graded >> (8 * off)) & lane_mask
                seq = await self._presented_read(addr + off, nbytes, size)
                got = seq.rdata & lane_graded
                if seq.resp_code != RESP_OKAY or got != exp & lane_graded:
                    raise AssertionError(
                        f"CHK-CRYPTO-NARROW-RD FAIL: {name}+{off} {nbytes}B @0x{addr + off:08x} "
                        f"resp={seq.resp_code} data=0x{seq.rdata:x} graded=0x{lane_graded:x}, "
                        f"expected resp={RESP_OKAY} data=0x{exp & lane_graded:x}"
                    )
                rows.append(f"{name}+{off}/{nbytes}B=0x{got:0{2 * nbytes}x}")
                await self._crypto_word(name, addr, word, graded)

        pre = await self._periph_err_status()
        if pre & _PERIPH_ERR_KMAC:
            raise AssertionError(
                f"CTRL-MISSING CRYPTO-NARROW-BUSERR-PRE: PERIPH_BUS_ERR_STATUS=0x{pre:08x} "
                "before the partial write, expected kmac bit 0"
            )
        self.logger.info(
            "CTRL-CRYPTO-NARROW-BUSERR-PRE seen: PERIPH_BUS_ERR_STATUS=0x%08x before the "
            "partial write",
            pre,
        )
        self.logger.info(
            "CTRL-CRYPTO-NARROW-RD-AR seen: %d narrow reads presented at the drawn address "
            "and AxSIZE",
            len(rows),
        )
        status, part = await self._kmac_partial_write()
        if not status & _PERIPH_ERR_KMAC:
            raise AssertionError(
                f"CTRL-MISSING CRYPTO-NARROW-BUSERR-SET: PERIPH_BUS_ERR_STATUS=0x{status:08x} "
                f"after the partial write resp={part.resp_code}, expected kmac bit set"
            )
        self.logger.info(
            "CTRL-CRYPTO-NARROW-BUSERR-SET seen: PERIPH_BUS_ERR_STATUS=0x%08x after the "
            "partial write resp=%d",
            status,
            part.resp_code,
        )
        await self._kmac_buserr_clear()
        cleared = await self._periph_err_status()
        if cleared & _PERIPH_ERR_KMAC:
            raise AssertionError(
                f"CHK-CRYPTO-NARROW-BUSERR-CLEAR FAIL: PERIPH_BUS_ERR_STATUS=0x{cleared:08x} "
                f"after PERIPH_BUS_ERR_CLEAR.kmac (before 0x{status:08x}), expected kmac bit 0"
            )
        self.logger.info(
            "CHK-CRYPTO-NARROW-BUSERR-CLEAR PASS: PERIPH_BUS_ERR_STATUS 0x%08x -> 0x%08x "
            "after PERIPH_BUS_ERR_CLEAR.kmac",
            status,
            cleared,
        )
        await self._obs_kmac_msgfifo_read()

        await self._crypto_write("KMAC.PREFIX_0", _KMAC_PREFIX_0, _KMAC_PREFIX_0_RESET)
        await self._crypto_word(
            "KMAC.PREFIX_0", _KMAC_PREFIX_0, _KMAC_PREFIX_0_RESET, _KMAC_PREFIX_0_MASK
        )
        self.logger.info(
            "CHK-CRYPTO-NARROW-RD PASS: %d narrow reads OKAY with the addressed bytes [%s]; "
            "each aligned read after them returned the whole word; KMAC.PREFIX_0 "
            "restored to 0x%08x",
            len(rows),
            ", ".join(rows),
            _KMAC_PREFIX_0_RESET,
        )

    async def _chk_syscsr_narrow(self) -> None:
        """Warm scratch and output remap narrow reads; the module docstring states the contract."""
        tag = "CHK-SYSCSR-NARROW-RD"
        rng = SepSeededRng(self.cfg_lane.seed ^ _SYSCSR_NARROW_SALT)
        lanes: list[int] = []
        while len(lanes) < 4:
            b = rng.randrange(1, 256)
            if b not in lanes:
                lanes.append(b)
        scratch = int.from_bytes(bytes(lanes), "little") & _SCRATCH_WARM_0_MASK
        targets = [
            (
                "SCRATCH_WARM.SCRATCH_0",
                _SCRATCH_WARM_0,
                scratch,
                _SCRATCH_WARM_0_MASK,
                _SCRATCH_WARM_0_RESET,
                _SCRATCH_NARROW,
            )
        ]
        lane3 = (REMAP_OFFSET_LO_MASK >> 24) & 0xFF
        reset3 = (_REMAP_ATTRS_RESET_LO >> 24) & 0xFF
        for bank, base in (("AP", AP_BASE), ("STEE", STEE_BASE)):
            for i in range(_REMAP_COPIES):
                while True:
                    word = rng.getrandbits(32) & REMAP_OFFSET_LO_MASK
                    if (word >> 24) & lane3 not in (0, reset3 & lane3):
                        break
                targets.append(
                    (
                        f"{bank}_REMAP[{i}].REGION_ATTRS",
                        base + i * REMAP_STRIDE + REMAP_ATTRS,
                        word,
                        REMAP_OFFSET_LO_MASK,
                        _REMAP_ATTRS_RESET_LO,
                        _REMAP_NARROW,
                    )
                )
        self.logger.info(
            "INFO-SYSCSR-NARROW-PLAN: scratch_warm_0=0x%08x remap_copies=%d per bank",
            scratch,
            _REMAP_COPIES,
        )
        rows: list[str] = []
        for name, addr, word, graded, reset, narrow in targets:
            await self._crypto_write(name, addr, word, tag)
            await self._crypto_word(name, addr, word, graded, tag)
            for off, size in narrow:
                nbytes = 1 << size
                lane_mask = (1 << (8 * nbytes)) - 1
                exp = (word >> (8 * off)) & lane_mask
                lane_graded = (graded >> (8 * off)) & lane_mask
                seq = await self._presented_read(addr + off, nbytes, size, "SYSCSR-NARROW-RD-AR")
                got = seq.rdata & lane_graded
                if seq.resp_code != RESP_OKAY or got != exp & lane_graded:
                    raise AssertionError(
                        f"{tag} FAIL: {name}+{off} {nbytes}B @0x{addr + off:08x} "
                        f"resp={seq.resp_code} data=0x{seq.rdata:x} graded=0x{lane_graded:x}, "
                        f"expected resp={RESP_OKAY} data=0x{exp & lane_graded:x}"
                    )
                rows.append(f"{name}+{off}/{nbytes}B=0x{got:0{2 * nbytes}x}")
                await self._crypto_word(name, addr, word, graded, tag)
            await self._crypto_write(name, addr, reset, tag)
            await self._crypto_word(name, addr, reset, graded, tag)
        assert len(rows) == len(_SCRATCH_NARROW) + 2 * _REMAP_COPIES * len(_REMAP_NARROW), (
            f"{tag} FAIL: graded {len(rows)} narrow reads"
        )
        self.logger.info(
            "CTRL-SYSCSR-NARROW-RD-AR seen: %d narrow reads presented at the drawn address "
            "and AxSIZE",
            len(rows),
        )
        self.logger.info(
            "%s PASS: %d narrow reads OKAY with the addressed bytes [%s]; each aligned read "
            "after them returned the whole word; every register restored to its RDL reset",
            tag,
            len(rows),
            ", ".join(rows),
        )
