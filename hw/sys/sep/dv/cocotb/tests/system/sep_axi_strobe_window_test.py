# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Narrow-write byte masking; OTBN memory-window accesses logged.

no_cpu, real fuse sense of a TEST_DEV image with SIP_DIS = SYS_DIS = 0, whose
lifecycle profile enables ENTROPY_DBG, so the entropy-source FIFOs capture and
pop (hw/sys/sep/doc/lifecycle_controller.adoc, DBG_1 bit 4). Every AxSIZE at every legal lane offset runs on
every seed; the seed varies the staged data, never whether a case is covered.

CHK-STROBE: a write narrower than the bus beat must change only its own byte
lanes. The word is primed with a known value first and the expected result is
computed from the AXI lane rule, so a stage that widens the strobe, drops it,
or writes the whole beat fails the compare rather than looking normal.

CTRL-STROBE-AW: s_axi presented every narrow write at its drawn AWADDR and
AWSIZE, with WSTRB on the addressed byte lanes only; the line reports the
count and fails the leaf unless it equals the number of narrow writes.

INFO-OTBN-MEM-BUSY-ACCESS: the memory windows are OTBN IMEM and DMEM. The
no_cpu run does not bring EDN up, so OTBN stays in its post-reset internal wipe
(STATUS BUSY_SEC_WIPE_INT). The OTBN register text states that a busy OTBN
reads 0 and ignores the write; each window write and readback is logged, not
graded, under the OTBN wipe-state memory access exception
(docs/test_contracts/smoke_uvm.adoc).
CTRL-OTBN-MEM-PRECOND fails the leaf unless STATUS reads BUSY_SEC_WIPE_INT
before the windows, so a configuration that leaves the wipe is noticed.

FCOV: the owner window of this leaf (``sep_axi_decode_cg.cp_strobe_merge``)
is open for one narrow write and its read-back at a time. It opens after the
prime word read back as written and closes after the CHK-STROBE compare of
that write, so the prime write and prime read are outside it. The sampler
compares the read-back with the prime read-back merged with the driven write
under its strobes, the same compare as CHK-STROBE, so it samples only a merge
that CHK-STROBE passes. After the first CHK-STROBE FAIL no window opens again.
The memory-window probes run with the window closed.

AES sub-word store leg. After the CHK-STROBE verdict, with the owner window
closed and outside the CHK-STROBE lane model, one halfword store goes to AES
``IV_0`` + 2 (AxSIZE 1) and one aligned 4-byte store to ``IV_0`` follows. Both
carry the LSU attributes: AxPROT 0b001 (hw/sys/sep/doc/cpu.adoc:86-95),
AxCACHE 0b0000, the LSU value for a side-effect region (cpu.adoc:123-125; crt0
marks the crypto region side-effect), AxREGION address[31:28] (cpu.adoc:125-126),
``SEP_SOURCE_ID`` in AxUSER (cpu.adoc:48-49) and in WUSER, which the LSU ties to
the same value (hw/sys/sep/rtl/sep_cpu.sv:551). The AES host path converts AXI strobes
into TL-UL byte masks, and the register definition decides which writes it
permits (fabric.adoc:24-27, aes.adoc:29). A strobe that misses a byte the
register owns is a partial write: the access receives SLVERR and the block's
``PERIPH_BUS_ERR_STATUS`` bit latches until the matching
``PERIPH_BUS_ERR_CLEAR`` bit is written
(hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:410-415). ``IV_0`` is one
32-bit field (aes.rdl), so the halfword store at +2 is a partial write.

  CTRL-AES-SUBWORD-AW : s_axi presented each store at its drawn address and
                   AxSIZE, with WSTRB on the addressed byte lanes only.
  CTRL-AES-SUBWORD-BUSERR-PRE : the AES bit of ``PERIPH_BUS_ERR_STATUS`` reads
                   0 before the halfword store, so a set bit after it comes
                   from that store.
  CTRL-AES-SUBWORD-BUSERR-SET : the AES bit of ``PERIPH_BUS_ERR_STATUS`` is
                   set after the halfword store, so the clear below has a
                   latched bit to clear (sep_cpu_ctrl.rdl:410-415).
  CHK-AES-SUBWORD-STORE : the halfword store answers SLVERR
                   (sep_cpu_ctrl.rdl:410-415: "The faulting access also
                   received SLVERR synchronously"). The CTRL and CHK lines are
                   both logged before either fails the leaf.
  CHK-AES-SUBWORD-ALIGNED-AFTER : the aligned 4-byte store to ``IV_0`` answers
                   OKAY: a full-word write of a sw=rw register is permitted.
  INFO-AES-SUBWORD-IV : ``IV_0`` and AES ``STATUS`` read after the two stores.
                   Not graded: ``IV_0`` takes a write only while AES is idle
                   (OpenTitan AES registers text, IV), and this leaf does not
                   establish idle.
  CTRL-AES-SUBWORD-BUSERR-HELD : the AES bit of ``PERIPH_BUS_ERR_STATUS``,
                   read just before the clear, is still set, so the clear
                   meets a latched bit.
  CHK-AES-SUBWORD-BUSERR-CLEAR : after a write of ``PERIPH_BUS_ERR_CLEAR.aes``,
                   the AES bit of ``PERIPH_BUS_ERR_STATUS`` reads 0
                   (sep_cpu_ctrl.rdl:410-415; crypto.adoc:156-159). The line
                   reports the HELD read and the read after the clear.

Entropy-source byte-store leg (``seq_lib/sep_esrc_strobe_seq.py`` states the
contract), after the AES leg, with the owner window closed:

  CTRL-ESRC-STROBE-UNLOCKED : FIPS_LOCK.LOCK reads 0 before the leg.
  CTRL-ESRC-TRNG-RESTART : SW_RESET_N.trng_sw_rst_n is pulsed after the noise
                   driver starts, so the boot window sees driven noise only.
  CTRL-ESRC-JUNK-LANES : every byte store showed ones on every unstrobed s_axi
                   lane of its W beat.
  CTRL-ESRC-STORE-SHAPE : every byte store showed the store address and AWSIZE
                   0 on its s_axi AW beat; the line logs each AWSIZE seen.
  CTRL-ESRC-STORE-WSTRB : every byte store's s_axi W beat strobes exactly the
                   addressed byte lanes.
  CTRL-ESRC-KEEP-SENTINEL : each byte store to a lane with no graded bit
                   (lane 1 of FIFO_CTRL, BIW_OBS_CTRL, NOISE_OBS_CTRL) is
                   followed by a lane-0 byte store to the same register that
                   flips its lowest graded bit and reads back flipped.
  CHK-ESRC-STROBE : a byte store to an entropy-source register keeps every
                   compared field outside its lane and writes the field bits
                   inside it, at a prime with the walked fields at 1 and at 0.
                   End to end only: the host-path downsizer drops the ones on
                   the other lanes before the register block, so the fill of a
                   byte store never reaches the register.
  CHK-ESRC-FIPS-LOCK-HOLD : a byte store to lane 1 of FIPS_LOCK, with a one on
                   the LOCK lane, leaves LOCK 0. End to end only, as for
                   CHK-ESRC-STROBE.
  CTRL-ESRC-INTR-TEST-PRE : INTR_STATUS reads 0 after its clear, per lane.
  CHK-ESRC-INTR-TEST-LANE : a byte store of one lane's INTR_TEST bits sets
                   that lane's INTR_STATUS bits and no other. End to end only,
                   as for CHK-ESRC-STROBE.
  CHK-ESRC-INTR-STATUS-CLEAR : a write of one to those bits clears them.
  CTRL-ESRC-W1C-SET : INTR_STATUS reads every bit set after a full-word
                   INTR_TEST write.
  CHK-ESRC-W1C-LANE : byte stores to INTR_STATUS clear only their own lane's
                   bits, and with ALERT latched a lane-0 store of 0xFF to
                   MAIN_SM_STATUS, with ones on lane 1, leaves ALERT and ERR.
                   End to end only, as for CHK-ESRC-STROBE.
  CTRL-ESRC-SM-ALERT-SET : MAIN_SM_STATUS.ALERT reads 1 after the
                   failing-window trip and CTRL.MODULE_ENABLE=0, before the
                   lane-0 store.
  CTRL-ESRC-SM-ALERT-W1C : MAIN_SM_STATUS.ALERT reads 0 after a lane-1 byte
                   store of one, with CTRL.MODULE_ENABLE at 0; the
                   MAIN_SM_STATUS lane-0 grade of CHK-ESRC-W1C-LANE follows it.
  CTRL-ESRC-FIPS-LOCK-SET : the last byte store of the leg, 0x01 to lane 0
                   of FIPS_LOCK, reads LOCK back as 1.
  CTRL-ESRC-UNSTROBED-PRE : each register of the unstrobed-lane leg reads its
                   held value before its raw store.
  CTRL-ESRC-UNSTROBED-PINS : each raw store showed one AW at the register with
                   AWSIZE 2 and one W beat with the planned WSTRB, ones on
                   every strobe-0 register lane, and WLAST 1 on s_axi.
  CHK-ESRC-UNSTROBED-LANE : the register block's own handling of data on a
                   strobe-0 lane. A full-width beat with ones on every strobe-0
                   register lane leaves INTR_ENABLE, FIFO_CTRL, BIW_OBS_CTRL,
                   NOISE_OBS_CTRL and CTRL at the held value, and INTR_STATUS,
                   INTR_STATUS after INTR_TEST, and MAIN_SM_STATUS.ALERT at the
                   held value or the full-word value, as IHI 0022 B1.1 allows;
                   each cell is graded on its own outcome set, and whether the
                   block uses the strobes is not graded. A strobed write of one
                   then clears the latched bits. One cell PASS line per cell.
  INFO-ESRC-UNSTROBED-FLUSH, INFO-ESRC-UNSTROBED-ERR,
  INFO-ESRC-UNSTROBED-FIPS-LOCK : cells with data 1 on a strobe-0 lane whose
                   end value is the same in every outcome or is not observed.
  CTRL-ESRC-FIFO-FILL : FIFO_STATUS.LEVEL is above 0, under driven noise,
                   within the poll bound.
  CTRL-ESRC-FIFO-POP : a FIFO_RDATA read moves FIFO_STATUS.RPTR by one.
  CTRL-ESRC-BIW-FILL : BIW_OBS_STATUS.LEVEL is above 0 within the poll bound.
  CTRL-ESRC-BIW-POP : a BIW_OBS_RDATA read moves BIW_OBS_STATUS.RPTR by one.
  CTRL-ESRC-RO-WRITE-REACH : the FIFO_RDATA write and the BIW_OBS_RDATA write
                   each end with a B response other than DECERR.
  CHK-ESRC-RO-NO-POP : a FIFO_RDATA write and a BIW_OBS_RDATA write each leave
                   their RPTR in place.
  CHK-ESRC-VALUE-WALK : each walked field bit, set alone, reads back as written,
                   and so does the reset value after it.
  CHK-ESRC-DEBUG-SELECT-WALK : DEBUG_CTRL reads back every SELECT_SIGNAL value
                   0..255 and SELECT_FREQ_DIV 0..7 as written.
  CTRL-ESRC-RW-OVERLAP : every read-write pair has, on the s_axi pins, a clock
                   in which the DEBUG_CTRL write (AW accepted) and the
                   ALERT_THRESHOLD read (AR accepted) are both unanswered.
  CHK-ESRC-RW-PAIR : with a DEBUG_CTRL write and an ALERT_THRESHOLD read in
                   flight together, the write reads back as written and the
                   read returns the ALERT_THRESHOLD reset value, both OKAY.
                   Each written value differs on a compared bit from the
                   DEBUG_CTRL value before it.
  INFO-ESRC-INTR-TEST-READ, INFO-ESRC-RO-WRITE : responses with no
                   specification line (OKAY or SLVERR for the read-only
                   writes), logged only.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import RESP_CODE
from env.sep_fabric_common import SEP_SOURCE_ID, lsu_attrs
from env.sep_fabric_tap import AXPROT_LSU
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import AES, SEP_CPU_CTRL
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_addr_handshake, take_handshake
from seq_lib.sep_axi_strobe_window_seq import (
    BEAT_BYTES,
    SIZE_BYTES,
    SepAxiStrobeWindow,
    SepAxiStrobeWindowCfg,
    capture_wstrb,
)
from seq_lib.sep_esrc_strobe_seq import SepEsrcStrobe, SepEsrcStrobeCfg

TEST = "sep_axi_strobe_window_test"

# clk_i edges the window stays open after a passing compare, so the close
# never falls in the clock of the read-back beat that the sampler counts.
WINDOW_HOLD_CYCLES = 2

RESP_OKAY = RESP_CODE["OKAY"]
RESP_DECERR = RESP_CODE["DECERR"]
RESP_SLVERR = RESP_CODE["SLVERR"]
# Seed salt of the AES sub-word leg: its draw does not shift the
# SepAxiStrobeWindowCfg stream.
_AES_SUBWORD_SALT = 0x4145_5332

_AES_IV_0 = AES.addr("IV_0_")
_AES_STATUS = AES.addr("STATUS")
# (byte offset in IV_0, bytes) of the sub-word store, then of the aligned store.
_SUBWORD_STORE = (2, 2)
_ALIGNED_STORE = (0, 4)
_PERIPH_ERR_STATUS = SEP_CPU_CTRL.addr("PERIPH_BUS_ERR_STATUS")
_PERIPH_ERR_CLEAR = SEP_CPU_CTRL.addr("PERIPH_BUS_ERR_CLEAR")
_PERIPH_ERR_AES = SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_STATUS", "aes")
_PERIPH_CLEAR_AES = SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_CLEAR", "aes")
_AXSIZE = {1: 0, 2: 1, 4: 2}


@pyuvm.test()
class sep_axi_strobe_window_test(sep_base_test):
    """Byte-lane masking on narrow writes; OTBN window accesses logged, not graded."""

    required_evidence = (
        "CHK-ESRC-STROBE",
        "CHK-ESRC-FIPS-LOCK-HOLD",
        "CHK-ESRC-INTR-TEST-LANE",
        "CHK-ESRC-INTR-STATUS-CLEAR",
        "CHK-ESRC-W1C-LANE",
        "CHK-ESRC-RO-NO-POP",
        "CHK-ESRC-VALUE-WALK",
        "CHK-ESRC-DEBUG-SELECT-WALK",
        "CHK-ESRC-RW-PAIR",
        "CHK-ESRC-UNSTROBED-LANE",
    )

    async def run_scenario(self) -> None:
        cfg = SepAxiStrobeWindowCfg(self.random_seed())
        self.logger.info("strobe/window config: %s", cfg.summary())
        self.write_esrc_fifo_access_image()
        await self.bring_up_no_cpu()
        sw = SepAxiStrobeWindow(self)

        fails: list[str] = []
        try:
            for w in cfg.writes:
                miss = await sw.stage(w)
                if miss is None:
                    if not fails:
                        open_graded_window(TEST, self.logger)
                    miss = await sw.narrow(w)
                if miss is None:
                    await ClockCycles(cocotb.top.clk_i, WINDOW_HOLD_CYCLES)
                    close_graded_window(self.logger)
                    self.logger.info(
                        "CHK-STROBE PASS: 0x%08x %dB at byte %d masked correctly",
                        w.addr,
                        SIZE_BYTES[w.size],
                        w.byte_off,
                    )
                else:
                    close_graded_window(self.logger)
                    fails.append(miss)
                    self.logger.error("CHK-STROBE FAIL: %s", miss)
        finally:
            close_graded_window(self.logger)

        await sw.check_otbn_busy()
        for p in cfg.windows:
            await sw.observe_window(p)

        if fails:
            raise AssertionError(
                f"CHK-STROBE FAIL: {len(fails)} failure(s); "
                f"{sw.narrow_ok}/{len(cfg.writes)} narrow writes masked correctly"
            )

        if sw.aw_seen != len(cfg.writes):
            raise AssertionError(
                f"CTRL-MISSING STROBE-AW: {sw.aw_seen} of {len(cfg.writes)} narrow writes "
                "presented at the drawn address, AxSIZE and byte lanes"
            )
        self.logger.info(
            "CTRL-STROBE-AW seen: %d of %d narrow writes presented on s_axi at the drawn "
            "AWADDR and AWSIZE with WSTRB on the addressed byte lanes only",
            sw.aw_seen,
            len(cfg.writes),
        )

        # Positive evidence: every narrow write ran and was compared.
        assert sw.narrow_ok == len(cfg.writes), (
            f"CHK-STROBE FAIL: {sw.narrow_ok} of {len(cfg.writes)} narrow writes produced a compare"
        )
        self.logger.info(
            "CHK-STROBE PASS: %d narrow write(s) changed only their own byte "
            "lanes (sizes 1B/2B/4B at every legal offset)",
            sw.narrow_ok,
        )

        await self._aes_subword(cfg.seed)

        esrc_cfg = SepEsrcStrobeCfg(cfg.seed)
        self.logger.info("ESRC strobe config: %s", esrc_cfg.summary())
        await SepEsrcStrobe(self, esrc_cfg).run()

        # Config report, not a checker: the size axis is the SIZE_BYTES loop, and
        # the module selftest pins its shape at import.
        self.logger.info(
            "strobe config: %d narrow write(s) over %d window(s), sizes %s, seed %d",
            len(cfg.writes),
            len(cfg.windows),
            sorted({SIZE_BYTES[w.size] for w in cfg.writes}),
            cfg.seed,
        )

    async def _lsu(
        self, op: SepAxiOp, addr: int, length: int, wdata: int = 0, **kw
    ) -> SepAxiAccessSeq:
        """One single-beat s_axi access with the LSU AxPROT, AxUSER, AxREGION, WUSER and
        side-effect AxCACHE of ``lsu_attrs``."""
        attrs = lsu_attrs(addr, _AXSIZE[length], write=op is SepAxiOp.WRITE)
        seq = SepAxiAccessSeq(
            f"lsu_{op.value}_0x{addr:08x}_l{length}",
            op=op,
            addr=addr,
            wdata=wdata,
            length=length,
            size=_AXSIZE[length],
            user=SEP_SOURCE_ID,
            prot=AXPROT_LSU,
            attrs=attrs,
            **kw,
        )
        await self.start_seq(seq)
        return seq

    async def _csr_read(self, addr: int) -> int:
        seq = await self._lsu(SepAxiOp.READ, addr, 4)
        if not seq.resp_ok:
            raise AssertionError(f"read @0x{addr:08x} resp={seq.resp_code} not OKAY")
        return seq.rdata

    async def _presented_store(self, off: int, nbytes: int, data: int, **kw) -> SepAxiAccessSeq:
        """A store to IV_0 + ``off``; its AW and W are held against the drawn access."""
        addr = _AES_IV_0 + off
        aw_task = cocotb.start_soon(capture_addr_handshake("aw"))
        w_task = cocotb.start_soon(capture_wstrb())
        seq = await self._lsu(SepAxiOp.WRITE, addr, nbytes, data, **kw)
        aw = take_handshake(aw_task)
        strb = take_handshake(w_task)
        want_strb = ((1 << nbytes) - 1) << (addr % BEAT_BYTES)
        if aw is None or aw["addr"] != addr or aw["size"] != _AXSIZE[nbytes] or strb != want_strb:
            raise AssertionError(
                f"CTRL-MISSING AES-SUBWORD-AW: drawn addr=0x{addr:08x} size={_AXSIZE[nbytes]} "
                f"wstrb=0x{want_strb:02x}, presented aw={aw} wstrb={strb}"
            )
        return seq

    async def _aes_subword(self, seed: int) -> None:
        """AES IV_0 sub-word store, then an aligned store; the module docstring states
        the contract."""
        rng = SepSeededRng(seed ^ _AES_SUBWORD_SALT)
        sub_off, sub_bytes = _SUBWORD_STORE
        al_off, al_bytes = _ALIGNED_STORE
        sub_data = rng.getrandbits(8 * sub_bytes)
        al_data = rng.getrandbits(8 * al_bytes)
        self.logger.info(
            "INFO-AES-SUBWORD-PLAN: subword=0x%x@IV_0+%d aligned=0x%08x@IV_0+%d",
            sub_data,
            sub_off,
            al_data,
            al_off,
        )
        pre = await self._csr_read(_PERIPH_ERR_STATUS)
        if pre & _PERIPH_ERR_AES:
            raise AssertionError(
                f"CTRL-MISSING AES-SUBWORD-BUSERR-PRE: PERIPH_BUS_ERR_STATUS=0x{pre:08x} "
                "before the subword store, expected aes bit 0"
            )
        self.logger.info(
            "CTRL-AES-SUBWORD-BUSERR-PRE seen: PERIPH_BUS_ERR_STATUS=0x%08x before the "
            "subword store",
            pre,
        )
        mon = self.env.axi_monitor
        mon.arm_expected_decerr(1)
        sub = await self._presented_store(
            sub_off, sub_bytes, sub_data, allow_unverified_write_resp=True
        )
        if sub.resp_code != RESP_DECERR:
            mon.release_expected_decerr(1)
        after_sub = await self._csr_read(_PERIPH_ERR_STATUS)
        latched = bool(after_sub & _PERIPH_ERR_AES)
        refused = sub.resp_code == RESP_SLVERR
        if latched:
            self.logger.info(
                "CTRL-AES-SUBWORD-BUSERR-SET seen: PERIPH_BUS_ERR_STATUS=0x%08x after the "
                "subword store",
                after_sub,
            )
        else:
            self.logger.error(
                "CTRL-MISSING AES-SUBWORD-BUSERR-SET: PERIPH_BUS_ERR_STATUS=0x%08x after the "
                "subword store, expected aes bit set",
                after_sub,
            )
        if refused:
            self.logger.info(
                "CHK-AES-SUBWORD-STORE PASS: %dB store @0x%08x resp=%d",
                sub_bytes,
                _AES_IV_0 + sub_off,
                sub.resp_code,
            )
        else:
            self.logger.error(
                "CHK-AES-SUBWORD-STORE FAIL: %dB store @0x%08x resp=%d, expected %d",
                sub_bytes,
                _AES_IV_0 + sub_off,
                sub.resp_code,
                RESP_SLVERR,
            )
        if not (latched and refused):
            raise AssertionError(
                f"AES subword store @0x{_AES_IV_0 + sub_off:08x}: resp={sub.resp_code} "
                f"PERIPH_BUS_ERR_STATUS=0x{after_sub:08x}; see the CTRL and CHK lines above"
            )

        al = await self._presented_store(
            al_off, al_bytes, al_data, allow_unverified_write_resp=True
        )
        self.logger.info(
            "CTRL-AES-SUBWORD-AW seen: subword addr=0x%08x and aligned addr=0x%08x "
            "presented at the drawn AxSIZE and byte lanes",
            _AES_IV_0 + sub_off,
            _AES_IV_0 + al_off,
        )
        if al.resp_code != RESP_OKAY:
            raise AssertionError(
                f"CHK-AES-SUBWORD-ALIGNED-AFTER FAIL: {al_bytes}B store of 0x{al_data:08x} "
                f"@0x{_AES_IV_0 + al_off:08x} resp={al.resp_code}, expected {RESP_OKAY}"
            )
        self.logger.info(
            "CHK-AES-SUBWORD-ALIGNED-AFTER PASS: %dB store @0x%08x resp=%d after the "
            "subword store resp=%d",
            al_bytes,
            _AES_IV_0 + al_off,
            al.resp_code,
            sub.resp_code,
        )
        iv = await self._csr_read(_AES_IV_0)
        status = await self._csr_read(_AES_STATUS)
        self.logger.info(
            "INFO-AES-SUBWORD-IV: iv_0=0x%08x status=0x%08x written=0x%08x",
            iv,
            status,
            al_data,
        )

        held = await self._csr_read(_PERIPH_ERR_STATUS)
        if not held & _PERIPH_ERR_AES:
            raise AssertionError(
                f"CTRL-MISSING AES-SUBWORD-BUSERR-HELD: PERIPH_BUS_ERR_STATUS=0x{held:08x} "
                "before PERIPH_BUS_ERR_CLEAR.aes, expected aes bit set"
            )
        self.logger.info(
            "CTRL-AES-SUBWORD-BUSERR-HELD seen: PERIPH_BUS_ERR_STATUS=0x%08x before the clear",
            held,
        )
        clr = await self._lsu(SepAxiOp.WRITE, _PERIPH_ERR_CLEAR, 4, _PERIPH_CLEAR_AES)
        if not clr.resp_ok:
            raise AssertionError(f"PERIPH_BUS_ERR_CLEAR write resp={clr.resp_code} not OKAY")
        cleared = await self._csr_read(_PERIPH_ERR_STATUS)
        if cleared & _PERIPH_ERR_AES:
            raise AssertionError(
                f"CHK-AES-SUBWORD-BUSERR-CLEAR FAIL: PERIPH_BUS_ERR_STATUS=0x{cleared:08x} "
                f"after PERIPH_BUS_ERR_CLEAR.aes (before 0x{held:08x}), expected aes bit 0"
            )
        self.logger.info(
            "CHK-AES-SUBWORD-BUSERR-CLEAR PASS: PERIPH_BUS_ERR_STATUS 0x%08x -> 0x%08x "
            "after PERIPH_BUS_ERR_CLEAR.aes",
            held,
            cleared,
        )
