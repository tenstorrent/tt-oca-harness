# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Entropy from ESRC reaches the KM through DRBG, CSRNG and EDN; each graded stage matches its golden.

Proves the real entropy datapath produces genbits that the Key Manager actually
consumes, with no force on the DRBG/EDN -- only the permitted ESRC raw-noise force
(+esrc_noise_force) that makes the ring oscillators alive under Verilator. Bring-up
uses the order of the reusable sep_esrc_bringup_seq API: select internal DRBG,
configure ESRC (generators off), enable CSRNG, stage EDN commands, start the
generators, wait for a seed, then enable EDN last.

The KM only pulls from the EDN->KM stream when its own PicoRV32 requests entropy
(km_drbg_sampler asserts TREADY on a CPU DATA read or an enabled prefetch -- never
autonomously). After the TRNG reset and reinitialization sequence completes, this
test releases the KM CPU and runs a tiny KM ROM image (km_rom_entropy.parhex,
loaded via +km_rom_hex in crypto.toml) that disables the sampler read-timeout and
issues a single blocking DRBG DATA read -- making the KM genuinely consume one
genbits word (a real tvalid && tready handshake) and store it to KM SRAM word0.

This is a positive-evidence alive smoke (no vacuous pass): the force is proven to
have taken (lane-0 DUT noise_i tracks the driven bit), a seed is accumulated, the
CSRNG CTR_DRBG produces genbits, the KM consumes a word (post-mux tvalid && tready
handshake) and lands it in KM SRAM, and CSRNG/EDN err_code + recov_alert are zero.
CHK-KM-SRAM grades the stored value in both modes: KM SRAM word0 equals the first
word the KM took on the EDN->KM AXIS endpoint (the DRBG-sampler DATA read returns
the stream word, hw/ip/key_manager/doc/architecture.adoc), and km_rom_entropy.S
stores that word to SRAM word0. A FAIL closes the window as the other checks do.
On top of the alive checks, the CHK1..CHK5 golden-vs-probe scoreboard
(sep_drbg_scoreboard + sep_entropy_golden) runs bit-exact and strict: decorrelator
SR -> BIW+SHA whitener -> 384b seed -> CTR_DRBG genbits -> EDN/KM beats. The SHA
whitener, seed, genbits and endpoint beats are graded against a golden. The
decorrelator-to-BIW lane mix has no golden: CHK2 starts from the DUT BIW words, and
the lane map is logged only (OBS-ESRC-BIW-LANE-MAP). Each stage golden starts from
the DUT output of the stage before, observed on its probe: CHK3
packs 12 DUT conditioned words (the conditioner output tap) into the seed, CHK4
runs CTR_DRBG from the DUT seed at the CSRNG seed handshake, and CHK5 compares
the endpoint beats with the DUT genbits. CHK2_sha grades each DUT conditioned
word against the SHA-256 (FIPS 180-4) of each 16 words the whitener took, read
on the whitener input tap (architecture.adoc:143), and CHK2_compress grades each
FIFO_RDATA word against the DUT conditioned word of the same index
(architecture.adoc:149, :151). In the default mode CHK2 BIW-obs also grades the
FIFO words against DUT BIW words: BIW_OBS_CTRL.RAW_ENABLE is set before the boot
phase ends, and after the run the leaf pops the BIW observe FIFO through
BIW_OBS_RDATA. The FIFO captures from the end of the boot phase and discards
incoming words while full, so with LEVEL=64 and BIW_OBS_OVERFLOW set
(CTRL-E2E-BIW-OBS-FULL) it holds the first 64 post-boot BIW words, the SHA-256
whitener input (architecture.adoc:40-43, :143). The scoreboard hashes each block
of 16 consecutive words the whitener took from them and grades the digest words
against the FIFO_RDATA words. INFO-CHK2-PAST-BIW counts the FIFO words after the
last BIW-observed block, which CHK2_sha and CHK2_compress grade. The model's BIW
lane-to-input map, which architecture.adoc:116 does not state, is logged as
OBS-ESRC-BIW-LANE-MAP (open specification question); no graded check uses it.
CHK5_pool
scores mux endpoint [2] (AXIS2 == pool native EDN beats). This smoke does not
drain the entropy-pool aperture (0x1095_0000); sep_entropy_pool_aperture_test
owns it.

Compressor bypass flow (default entry only). After the first flow passes, a
second entropy bring-up pulses the TRNG reset, which returns the ESRC registers
and FIPS_LOCK to reset (hw/ip/entropy_source/doc/architecture.adoc). Its CTRL
write, before the lock, sets BYPASS_ENTROPY_COMPRESSOR = 1,
SHA256_WHITENING_ENABLE = 0 and DOWNSAMPLE_RATE = N, N drawn from the seed.
The golden then packs the twelve lane bytes of every (N+1)th gated decorrelator
output from the TRNG reset into three words, with no BIW or SHA stage
(entropy_source.rdl CTRL; architecture.adoc output select). A fresh strict
scoreboard grades CHK1, CHK2_sha (the DUT conditioned words against that
packing), CHK2_compress (the FIFO words against the DUT conditioned words), CHK3
the DUT seed against those words, CHK4 the genbits and CHK5 the pool beats, and
CHK-E2E-SCOREBOARD passes only when that report is clean. CTRL-E2E-BYPASS-CFG reads CTRL back after the
lock and needs the three fields at the written values. Before that bring-up the
KM is held in software reset (SW_RESET_N KM bit 0), as hw/sys/sep/doc/trng.adoc
requires before a TRNG reset; CTRL-E2E-KM-PARK reads the bit as 1 before and 0 after. The KM
endpoint is not scored in this flow.

Closed read path (+esrc_fifo_closed). hw/ip/entropy_source/doc/architecture.adoc:
``FIFO_CTRL.ENABLE`` gates only the FIFO write, so the DRBG seed stream continues
whatever its value, and ``FIPS_LOCK`` covers the field. This mode writes ENABLE=0
in the ESRC configuration, before any word reaches the FIFO and before the lock.
The FIFO stays empty, so the conditioned words come from the FIFO input tap.
CHK2_sha grades them as in the default mode. The FIFO transport has no words to
grade: INFO-CHK2-FIFO-TRANSPORT records that CHK2_compress is not run, and
CHK3/CHK4 grade the seed and genbits as in the default mode. Two
more checks grade the read path while words reach the DRBG seed port:

* CHK-FIFO-CLOSED: across the post-lock window, at least one ``FIFO_STATUS``
  sample gets an OKAY response, every OKAY sample reads LEVEL=0 and WPTR at its
  reset, and the FIFO_RDATA pops set
  ``INTR_STATUS.FIFO_UNDERFLOW``, which is then cleared by W1C. No text states
  the response of the ``FIFO_STATUS`` read, so INFO-FIFO-CLOSED-RESP logs it for
  each sample. A non-OKAY sample carries no LEVEL or WPTR evidence and fails the
  leaf through the s_axi scoreboard. The data an
  empty-FIFO pop returns is undefined (entropy_source.rdl) and is not graded.
  The window stays open until a full seed of words (SEED_WORDS) has crossed the
  seed port after the lock and the DRBG has packed a new seed.
* CHK-FIFO-ENABLE-LOCKED: under the lock a write of ENABLE=1 and
  ENTROPY_CHURN_ENABLE=1 completes with a B response on the bus, both fields
  read back at the value stored before the lock, and LEVEL is still 0 after
  more seed-port words cross. The response code of that write and the reserved
  bits of the readback are logged as INFO-FIFO-ENABLE-LOCKED-RESP and are not
  graded.
* CHK-SEED-PACK-COUNT: the seed packer collects twelve words into each 384-bit
  CSRNG seed (hw/sys/sep/doc/trng.adoc). A seed push is a rise of the DRBG
  seed-queue valid, or a seed handshake followed by the valid still high on the
  next clock. A word is accepted on a clock with the conditioner valid and the
  packer ready. Ingress has no backpressure and the producer must not supply
  words faster than the packer takes them (hw/ip/drbg/doc/architecture.adoc,
  Entropy ingress and Seed Assembly), so a word offered while the packer is not
  ready is outside the stated contract: it is not counted and is logged in
  INFO-SEED-PACK-DROP. Every window from one push
  to the clock before the next push is graded: it holds exactly 12 accepted words,
  so no push comes before the 12th accepted word. A clock without the conditioner
  valid counts no word. The check also needs at least one graded window and no X
  or Z on a sampled port. The window from the tap start to the first push is not
  bounded by two pushes and is not graded. INFO-SEED-PACK-DROP logs the accepted
  and dropped words of each closed window, and a summary with the graded window
  count and the dropped-word total.

FCOV owner window: the leaf opens its window before the entropy bring-up and
closes it at the end. The sampler holds each conditioner-to-seed and read-path
event of the window as pending, and samples it only on the rise of the pass
label ``esrc_e2e_pass``, which the leaf writes after every check of the run,
the strict scoreboard report included, passed. A FAIL closes the window first,
so no pending event of a failing run samples.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, NextTimeStep, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiItem, SepAxiOp
from env.sep_decode_resp import RESP_CODE
from env.sep_entropy_golden import SEED_WORDS
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_esrc_e2e_pass
from env.sep_seeded_rng import SepSeededRng
from models.entropy_conditioning_model import BIW_OUT_SHIFTS, BIW_TRIPLES
from pyuvm import uvm_sequence
from sep_base_test import sep_base_test
from sep_reg_meta import CSRNG, EDN, ENTROPY_SOURCE, sym
from seq_lib.sep_esrc_bringup_seq import (
    ESRC_FIFO_CTRL,
    ESRC_FIFO_RDATA,
    ESRC_FIFO_STATUS,
    SepEntropyCfg,
    SepEsrcFifoReadPathSeq,
    SepEsrcRegSeq,
)
from seq_lib.sep_km_mem_smoke_seq import sep_km_release_seq
from seq_lib.sep_sw_reset_seq import SW_RESET_N_BIT, SepSwReset

TEST = "sep_esrc_e2e_smoke_test"
CLOSED_PLUSARG = "esrc_fifo_closed"
FIFO_ENABLE_BIT = ENTROPY_SOURCE.fields("FIFO_CTRL")["ENABLE"]["bm"]
FIFO_CHURN_BIT = ENTROPY_SOURCE.fields("FIFO_CTRL")["ENTROPY_CHURN_ENABLE"]["bm"]
# The named FIFO_CTRL fields. Both are locked by FIPS_LOCK.LOCK
# (hw/ip/entropy_source/regs/entropy_source.rdl:269, :275).
FIFO_CTRL_FIELDS = FIFO_ENABLE_BIT | FIFO_CHURN_BIT
FIFO_WPTR_RESET = ENTROPY_SOURCE.fields("FIFO_STATUS")["WPTR"]["reset"]
INTR_FIFO_UNDERFLOW = ENTROPY_SOURCE.fields("INTR_STATUS")["FIFO_UNDERFLOW"]["bm"]
INTR_FIFO_OVERFLOW = ENTROPY_SOURCE.fields("INTR_STATUS")["FIFO_OVERFLOW"]["bm"]
INTR_BIW_OBS_OVERFLOW = ENTROPY_SOURCE.fields("INTR_STATUS")["BIW_OBS_OVERFLOW"]["bm"]
BIW_OBS_LEVEL = ENTROPY_SOURCE.fields("BIW_OBS_STATUS")["LEVEL"]
# BIW observe FIFO depth: the observe FIFOs use the same FIFO as the 64-entry
# output FIFO (hw/ip/entropy_source/doc/architecture.adoc:147, :190-192).
BIW_OBS_DEPTH = 64
# AxSIZE of the BIW observe reads: one 32-bit beat. entropy_source sits on a
# 32-bit AXI-Lite port, so a 64-bit read of BIW_OBS_STATUS (8-byte aligned) also
# reads BIW_OBS_RDATA, 4 bytes above it, and pops one word.
BIW_OBS_AXSIZE = 2
# FIFO_RDATA pops per read-path sample, and the gap between samples.
READ_PATH_POPS = 2
READ_PATH_GAP = 40
# Bound on the cycles the closed checks wait for seed-port words.
SEED_WORD_TIMEOUT = 60_000
# CSRNG software port. The instantiate word is the RDL reset value of EDN
# BOOT_INS_CMD (0x901: acmd instantiate, clen 0, flag0 false), so CSRNG takes its
# seed from the entropy source (csrng.adoc CMD_REQ).
CSRNG_CMD_REQ = sym("CSRNG_CMD_REQ_REG_ADDR")
CSRNG_SW_CMD_STS = sym("CSRNG_SW_CMD_STS_REG_ADDR")
CS_STS_RDY = CSRNG.fields("SW_CMD_STS")["CMD_RDY"]["bm"]
CS_STS_ACK = CSRNG.fields("SW_CMD_STS")["CMD_ACK"]["bm"]
CS_STS_STS = CSRNG.fields("SW_CMD_STS")["CMD_STS"]
# CMD_STS code SUCCESS
# (vendor/lowRISC/opentitan/upstream/hw/ip/csrng/doc/registers.md:256-271).
STS_SUCCESS = 0
SW_INSTANTIATE = EDN.reset("BOOT_INS_CMD")
# SW_CMD_STS polls (one bus read each) before the software command gives up.
SW_CMD_POLLS = 400
# DOWNSAMPLE_RATE range of the compressor bypass flow (DV choice). From 5 up, three
# bypass words per N + 1 gated strobes are no more than the whitened words of the
# first flow (eight per sixteen samples), the rate the concurrent FIFO drain holds.
BYPASS_RATE_MIN = 5
BYPASS_RATE_MAX = 15
CTRL_FIELDS = ENTROPY_SOURCE.fields("CTRL")
BYPASS_CTRL_FIELDS = ("BYPASS_ENTROPY_COMPRESSOR", "SHA256_WHITENING_ENABLE", "DOWNSAMPLE_RATE")
# Clocks the compressor bypass flow waits for its first entropy-pool beat.
POOL_BEAT_TIMEOUT = 60_000


class _FifoReadPathRespSeq(SepEsrcFifoReadPathSeq):
    """SepEsrcFifoReadPathSeq that also keeps ``status_resp``, the AXI response
    code of the FIFO_STATUS read."""

    def __init__(self, name: str = "esrc_fifo_read_path", *, reads: int = 2) -> None:
        super().__init__(name, reads=reads)
        self.status_resp = -1
        self.rdata_returned = 0

    async def _read(self, addr: int) -> SepAxiItem:
        item = SepAxiItem(f"esrc_rd_0x{addr:08x}")
        item.op = SepAxiOp.READ
        item.addr = addr
        item.length = 4
        await self.start_item(item)
        await self.finish_item(item)
        return item

    async def body(self) -> None:
        meta = ENTROPY_SOURCE.fields("FIFO_STATUS")
        item = await self._read(ESRC_FIFO_STATUS)
        self.status_resp = item.resp_code
        self.level = (item.rdata & meta["LEVEL"]["bm"]) >> meta["LEVEL"]["bp"]
        self.wptr = (item.rdata & meta["WPTR"]["bm"]) >> meta["WPTR"]["bp"]
        for _ in range(self.reads):
            await self._read(ESRC_FIFO_RDATA)
            self.rdata_returned += 1


def _known_bit(sig) -> int | None:
    """The bit value of a 1-bit port, or None for X or Z."""
    value = sig.value
    bits = str(getattr(value, "binstr", value)).strip()
    return int(bits) if bits in ("0", "1") else None


class _SeedPortTap:
    """Count the words ESRC offers on the DRBG seed port and the seeds they make.

    The seed port is ``entropy_stream_vld_o`` / ``entropy_stream_data_o``, the
    same strobe that drives the FIFO push. ``assembled`` counts rising edges of
    the DRBG seed-queue valid: the queue holds one seed, so each rise is a new
    384-bit seed packed from seed-port words. ``accepted`` counts rising edges
    of the CSRNG seed handshake, the event CHK3 scores.

    Per seed-push window (CHK-SEED-PACK-COUNT): a clock with the conditioner
    valid counts as accepted when the packer is ready and as dropped otherwise.
    ``windows`` holds each closed window as ``(index, accepted, dropped)``;
    window 1 opens when the tap starts, a push closes the open window and the
    push clock opens the next. ``xz`` counts clocks with an X or Z on a port the
    window rule reads.
    """

    def __init__(self, dut) -> None:
        self.dut = dut
        self.words = 0
        self.assembled = 0
        self.accepted = 0
        self.windows: list[tuple[int, int, int]] = []
        self.xz = 0
        self._win = [1, 0, 0]
        self._task = cocotb.start_soon(self._run())

    async def _run(self) -> None:
        dut = self.dut
        prev_valid = 0
        prev_hs = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            vld = _known_bit(dut.esrc_compress_vld_o)
            ready = _known_bit(dut.drbg_seed_word_ready_o) if vld else 0
            raw_valid = _known_bit(dut.drbg_seed_valid_o)
            raw_ack = _known_bit(dut.drbg_es_ack_o) if raw_valid else 0
            if None in (vld, ready, raw_valid, raw_ack):
                self.xz += 1
            if vld:
                self.words += 1
            valid = raw_valid or 0
            hs = valid and (raw_ack or 0)
            if valid and not prev_valid:
                self.assembled += 1
            if hs and not prev_hs:
                self.accepted += 1
            if valid and (not prev_valid or prev_hs):
                self.windows.append(tuple(self._win))
                self._win = [self._win[0] + 1, 0, 0]
            if vld:
                self._win[1 if ready else 2] += 1
            prev_valid = valid
            prev_hs = hs

    async def wait_flow(self, words: int, assembled: int, what: str) -> None:
        """Wait until the word and assembled-seed counts reach the targets."""
        for _ in range(SEED_WORD_TIMEOUT):
            if self.words >= words and self.assembled >= assembled:
                return
            await RisingEdge(self.dut.clk_i)
        raise AssertionError(
            f"{what} FAIL: {self.words}/{words} seed-port words and "
            f"{self.assembled}/{assembled} assembled seeds after {SEED_WORD_TIMEOUT} "
            "cycles; the window would be idle"
        )


class _EsrcWriteSeq(uvm_sequence):
    """One single-beat entropy_source register write that keeps its B response.

    ``resp_list`` holds the B response codes the bus returned (empty when no
    write was issued); ``timed_out`` is True when the B never came.
    """

    def __init__(self, name: str, *, addr: int, wdata: int) -> None:
        super().__init__(name)
        self.addr = addr
        self.wdata = wdata
        self.timed_out = False
        self.resp_list: tuple[int, ...] = ()

    async def body(self) -> None:
        item = SepAxiItem(f"{self.get_name()}_wr")
        item.op = SepAxiOp.WRITE
        item.addr = self.addr
        item.length = 4
        item.wdata = self.wdata
        item.allow_unverified_write_resp = True
        await self.start_item(item)
        await self.finish_item(item)
        self.timed_out = item.timed_out
        self.resp_list = tuple(item.resp_list)


class _CsrngSwInstantiateSeq(uvm_sequence):
    """One CSRNG software-port instantiate: wait CMD_RDY, write CMD_REQ, wait CMD_ACK.

    ``ready`` and ``acked`` say whether each poll saw its bit within
    ``SW_CMD_POLLS`` reads; ``sts`` is the last ``SW_CMD_STS`` value.
    """

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.ready = False
        self.acked = False
        self.sts = -1

    async def _rd(self, addr: int) -> int:
        item = SepAxiItem(f"{self.get_name()}_rd")
        item.op = SepAxiOp.READ
        item.addr = addr
        item.length = 4
        await self.start_item(item)
        await self.finish_item(item)
        return item.rdata

    async def _poll(self, mask: int) -> bool:
        for _ in range(SW_CMD_POLLS):
            self.sts = await self._rd(CSRNG_SW_CMD_STS)
            if self.sts & mask:
                return True
        return False

    async def body(self) -> None:
        self.ready = await self._poll(CS_STS_RDY)
        if not self.ready:
            return
        item = SepAxiItem(f"{self.get_name()}_wr")
        item.op = SepAxiOp.WRITE
        item.addr = CSRNG_CMD_REQ
        item.length = 4
        item.wdata = SW_INSTANTIATE
        await self.start_item(item)
        await self.finish_item(item)
        self.acked = await self._poll(CS_STS_ACK)


@pyuvm.test()
class sep_esrc_e2e_smoke_test(sep_base_test):
    """The KM consumes a genbits word and stores it, and the CHK1..CHK5 scoreboard passes."""

    async def run_scenario(self) -> None:
        closed = CLOSED_PLUSARG in cocotb.plusargs
        if closed:
            cfg = SepEntropyCfg(fifo_enable=0, chk2_source="backdoor")
            self.required_evidence = (
                "CHK-ALERTS-ZERO",
                "CHK-E2E-SCOREBOARD",
                "CHK-FIFO-CLOSED",
                "CHK-FIFO-ENABLE-LOCKED",
                "CHK-KM-SRAM",
                "CHK-SEED-PACK-COUNT",
                "CHK-SEED-SW",
                "CHK-SEED-SW-STS",
            )
        else:
            cfg = SepEntropyCfg(biw_obs_enable=1)
            self.required_evidence = (
                "CHK-ALERTS-ZERO",
                "CHK-E2E-SCOREBOARD",
                "CHK-KM-SRAM",
                "CHK-SEED-SW-STS",
            )
        self.logger.info(
            "entropy cfg: fifo_enable=%d fifo_ctrl=0x%08x chk2_source=%s",
            cfg.fifo_enable,
            cfg.fifo_ctrl,
            cfg.chk2_source,
        )

        self.write_esrc_fifo_access_image()
        await self.bring_up_no_cpu()
        tap = _SeedPortTap(cocotb.top) if closed else None

        set_esrc_e2e_pass(False, self.logger)
        open_graded_window(TEST, self.logger)
        try:
            await self._graded_run(cfg, closed, tap)
        except BaseException:
            # A failure may resume from ReadOnly, where no value can be written.
            await NextTimeStep()
            self._close_window()
            raise
        await self._release_pass_label()

    # --- FCOV window -----------------------------------------------------------
    def _close_window(self) -> None:
        set_esrc_e2e_pass(False, self.logger)
        close_graded_window(self.logger)

    async def _grade(self, ok: bool, text: str) -> None:
        """Raise on a failed check; the window closes before the next clock edge.

        A check can follow a wait that resumed in ReadOnly, where no value can be
        written, so a FAIL logs first, then moves to the next time step and closes
        the window there. No clock edge lies between, so nothing pending samples.
        """
        if ok:
            return
        self.logger.error("%s", text)
        await NextTimeStep()
        self._close_window()
        raise AssertionError(text)

    async def _grade_scoreboard_report(self, flow: str = "") -> None:
        """CHK-E2E-SCOREBOARD: a raise of the strict report is graded as this record's FAIL."""
        try:
            clean, detail = self.drbg_sb.report(), ""
        except AssertionError as e:
            clean, detail = False, f" ({e})"
        await self._grade(
            clean,
            "CHK-E2E-SCOREBOARD FAIL: sep_drbg_scoreboard CHK1..CHK5 report has a failure"
            f"{flow}{detail}",
        )

    async def _release_pass_label(self) -> None:
        """Every check passed: pulse ``esrc_e2e_pass`` inside the window, then close it.

        The sampler takes the pending events on the rise of the label, two
        clock edges before the label drops and three before the window closes.
        """
        set_esrc_e2e_pass(True, self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_esrc_e2e_pass(False, self.logger)
        await ClockCycles(cocotb.top.clk_i, 1)
        close_graded_window(self.logger)

    async def _graded_run(self, cfg: SepEntropyCfg, closed: bool, tap) -> None:
        # Shared entropy bring-up: starts the strict CHK1..CHK5 scoreboard (report()
        # fails on any stage mismatch; CHK2_compress reads the AXI frontdoor
        # FIFO_RDATA, and is not run in the closed mode), drives the ESRC
        # noise, and runs the sep_esrc_bringup_seq config order through EDN-enable.
        # CHK5_pool golden: the entropy FIFO already pulls mux endpoint [2] from
        # reset, so this smoke also proves AXIS2==pool native routing. This smoke
        # does not drain the entropy-pool aperture (0x1095_0000).
        await self.bring_up_entropy(cfg, strict=True, score_sinks={"pool": "golden"})
        self.logger.info(
            "OBS-ESRC-BIW-LANE-MAP lane_triples=%s out_shifts=%s: a BIW lane-to-input map "
            "that no graded check uses; architecture.adoc:116 does not state it",
            list(BIW_TRIPLES),
            list(BIW_OUT_SHIFTS),
        )

        # Release the KM only after the initial TRNG reset/reinitialization. Its
        # blocking DRBG DATA read then consumes one word from the live stream.
        # The KM firmware reads once, so its handshake is a single event: the
        # watchers start before the release, and no later step of the leaf can
        # make them miss it.
        genbits_seen = cocotb.start_soon(self.wait_genbits())
        km_hs_seen = cocotb.start_soon(self.wait_km_entropy_handshake())
        await self.start_seq(sep_km_release_seq("km_release"))

        # Default mode: concurrent FIFO_RDATA drain so the FIFO never overflows
        # during the long genbits/KM phase (forked after the last bring-up write so
        # it owns the AXI sequencer during the signal-probe waits). Closed mode:
        # sample the read path over the same phase instead.
        if closed:
            window = await self._open_read_path_window(tap)
        else:
            self.start_fifo_drain()

        await self._grade(await genbits_seen, "CSRNG CTR_DRBG never produced genbits")
        self.logger.info("CSRNG genbits produced")

        await self._grade(
            await km_hs_seen,
            "KM never consumed an entropy word (km_entropy tvalid && tready)",
        )
        self.logger.info("KM consumed a genbits word (post-mux handshake)")

        await self._grade(
            await self.wait_km_consumed_word(),
            "KM consumed a word but never stored it to KM SRAM word0",
        )
        self.logger.info("KM landed the consumed entropy word in SRAM word0")
        try:
            self.check_km_sram_word_matches_consumed()
        except AssertionError as e:
            text = str(e)
            if "FAIL" not in text:
                text = f"CHK-KM-SRAM FAIL: {text}"
            await self._grade(False, text)

        await self.check_entropy_alerts_zero()
        self.logger.info("ESRC->DRBG->CSRNG->EDN->KM alive; KM consumed entropy; alerts clean")

        if closed:
            await self._close_read_path_window(tap, window)
            await self._check_fifo_enable_locked(cfg, tap)
            await self._check_seed_pack_count(tap)
        else:
            await self._sw_instantiate_seed()
            await self.stop_fifo_drain()
            self.drbg_sb.grade_biw_obs(await self._drain_biw_obs())
        await self._grade_scoreboard_report()
        self.logger.info(
            "CHK-E2E-SCOREBOARD PASS: strict CHK1..CHK5 entropy scoreboard report clean"
        )
        if not closed:
            await self._bypass_flow()

    # --- compressor bypass flow -------------------------------------------------
    async def _bypass_flow(self) -> None:
        """Bring the chain up again with the compressor bypassed and DOWNSAMPLE_RATE N.

        The bring-up builds a new strict scoreboard whose golden takes every gated
        decorrelator sample from the TRNG reset. The FIFO drain starts as soon as
        the bring-up returns, so no bypass word is discarded while the FIFO is full.
        The KM is held in software reset before the TRNG reset of the bring-up
        (hw/sys/sep/doc/trng.adoc, TRNG reset: keep the KM idle; its sampler is not
        scrubbed by the TRNG reset).
        """
        rate = SepSeededRng(self.random_seed()).randrange(BYPASS_RATE_MIN, BYPASS_RATE_MAX + 1)
        cfg = SepEntropyCfg(sha_whitening=False, compressor_bypass=True, downsample_rate=rate)
        await self.drbg_sb.stop()
        resets = SepSwReset(self)
        resets.value = await resets.read_back()
        km_bit = SW_RESET_N_BIT["km"]
        before = resets.value
        await resets.park("km")
        parked = await resets.read_back()
        km_held = (before >> km_bit) & 1 and not (parked >> km_bit) & 1
        await self._grade(
            km_held,
            f"CTRL-E2E-KM-PARK FAIL: SW_RESET_N before=0x{before:08x} "
            f"after=0x{parked:08x}: KM not released before or not held after",
        )
        self.logger.info(
            "CTRL-E2E-KM-PARK: SW_RESET_N before=0x%08x after=0x%08x KM held", before, parked
        )
        await self.bring_up_entropy(
            cfg, strict=True, score_km=False, score_sinks={"pool": "golden"}
        )
        ctrl = SepEsrcRegSeq("esrc_ctrl_bypass", reg="CTRL")
        await self.start_seq(ctrl)
        self.start_fifo_drain()

        def _fields(value: int) -> dict[str, int]:
            return {
                f: (value & CTRL_FIELDS[f]["bm"]) >> CTRL_FIELDS[f]["bp"]
                for f in BYPASS_CTRL_FIELDS
            }

        want = _fields(cfg.esrc_ctrl_whiten)
        got = _fields(ctrl.rdata)
        text = " ".join(f"{f}={got[f]}/{want[f]}" for f in BYPASS_CTRL_FIELDS)
        await self._grade(
            got == want, f"CTRL-E2E-BYPASS-CFG FAIL: CTRL=0x{ctrl.rdata:08x} read/written {text}"
        )
        self.logger.info("CTRL-E2E-BYPASS-CFG: CTRL=0x%08x read/written %s", ctrl.rdata, text)

        await self._grade(
            await self.wait_genbits(),
            "CSRNG never produced genbits with the compressor bypassed",
        )
        await self._grade(
            await self._wait_pool_beat(),
            "no entropy-pool beat with the compressor bypassed",
        )
        await self.stop_fifo_drain()
        await self._grade_scoreboard_report(" with the compressor bypassed")
        self.logger.info(
            "CHK-E2E-SCOREBOARD PASS: strict CHK1..CHK5 entropy scoreboard report clean "
            "with the compressor bypassed, DOWNSAMPLE_RATE=%d",
            rate,
        )

    async def _wait_pool_beat(self) -> bool:
        """Wait until the scoreboard records one pool beat (bounded)."""
        for _ in range(POOL_BEAT_TIMEOUT):
            if self.drbg_sb.results["CHK5_pool"].dut_items:
                return True
            await RisingEdge(cocotb.top.clk_i)
        return False

    # --- second CSRNG seed ----------------------------------------------------
    async def _sw_instantiate_seed(self) -> None:
        """CHK-SEED-SW: a CSRNG software-port instantiate takes a second entropy-source seed.

        The EDN instantiate of the bring-up is the first CSRNG seed handshake of
        the window; CHK3 of the strict report grades its 384 bits. The software
        instantiate (0x901, flag0 false) makes CSRNG request one more seed
        (csrng.adoc CMD_REQ). The check needs CMD_ACK, one more CHK3 handshake,
        and each 32-bit word of that seed equal to a DUT conditioned word (the
        conditioner output tap) that no earlier seed took: the CSRNG seed comes only from the
        conditioner (entropy_source architecture.adoc:149). Which of those words
        the seed packer takes once an earlier seed is packed is stated nowhere,
        so the seed bits are logged as INFO-SEED-SW-BITS, next to the next packed
        seed of the golden, and their position is not graded.
        CHK-SEED-SW-STS: the acknowledged instantiate reports CMD_STS SUCCESS (0).
        It is the first command on the software instance, so none of the error
        codes applies (SW_CMD_STS.CMD_STS,
        vendor/lowRISC/opentitan/upstream/hw/ip/csrng/doc/registers.md:256-271).
        """
        before = self.drbg_sb.results["CHK3_seed"].dut_items
        self.drbg_sb.set_graded_items(CHK3_seed=before)
        seq = _CsrngSwInstantiateSeq("csrng_sw_instantiate")
        await self.start_seq(seq)
        after = self.drbg_sb.results["CHK3_seed"].dut_items
        observed = self.drbg_sb.observed["CHK3_seed"]
        pool = set(self.drbg_sb.chain.unconsumed_seed_words())
        for _idx, exp, _act in observed:
            if exp is not None:
                pool.update((exp >> (32 * k)) & 0xFFFFFFFF for k in range(SEED_WORDS))
        foreign = [
            (idx, k, (act >> (32 * k)) & 0xFFFFFFFF)
            for idx, _exp, act in observed
            for k in range(SEED_WORDS)
            if (act >> (32 * k)) & 0xFFFFFFFF not in pool
        ]
        await self._grade(
            seq.ready and seq.acked and after > before and observed and not foreign,
            f"CHK-SEED-SW FAIL: CSRNG software instantiate 0x{SW_INSTANTIATE:03x}: "
            f"cmd_rdy={int(seq.ready)} cmd_ack={int(seq.acked)} "
            f"SW_CMD_STS=0x{seq.sts:08x}; CHK3 seed handshakes {before} -> {after}; "
            f"seed words not from the conditioner (seed, word, value): "
            f"{[(i, k, f'0x{w:08x}') for i, k, w in foreign]}",
        )
        sts = (seq.sts & CS_STS_STS["bm"]) >> CS_STS_STS["bp"]
        self.logger.info(
            "CHK-SEED-SW PASS: CSRNG software instantiate 0x%03x acknowledged; CHK3 seed "
            "handshakes %d -> %d; all %d words of seed %d are conditioner words no earlier "
            "seed took (%d candidates)",
            SW_INSTANTIATE,
            before,
            after,
            SEED_WORDS * len(observed),
            before,
            len(pool),
        )
        for idx, exp, act in self.drbg_sb.observed["CHK3_seed"]:
            self.logger.info(
                "INFO-SEED-SW-BITS: seed %d act=0x%096x next_golden=%s (position not graded) "
                "chk=CHK-SEED-SW",
                idx,
                act,
                "none" if exp is None else f"0x{exp:096x}",
            )
        await self._grade(
            seq.acked and sts == STS_SUCCESS,
            f"CHK-SEED-SW-STS FAIL: CSRNG software instantiate 0x{SW_INSTANTIATE:03x}: "
            f"cmd_ack={int(seq.acked)} CMD_STS={sts}, expected {STS_SUCCESS} (SUCCESS)",
        )
        self.logger.info(
            "CHK-SEED-SW-STS PASS: CSRNG software instantiate 0x%03x acknowledged with "
            "CMD_STS %d (SUCCESS)",
            SW_INSTANTIATE,
            sts,
        )

    # --- BIW observe FIFO ----------------------------------------------------
    async def _drain_biw_obs(self) -> list[int]:
        """Pop the BIW observe FIFO through BIW_OBS_RDATA; return the words in pop order.

        RAW_ENABLE is set before the boot phase ends and nothing pops the FIFO
        before this call: the BIW_OBS_STATUS and BIW_OBS_RDATA reads are 32-bit
        beats (BIW_OBS_AXSIZE), so only a BIW_OBS_RDATA read pops. The FIFO
        captures from the end of the boot phase and discards incoming words
        while full (entropy_source.rdl BIW_OBS_CTRL, INTR_STATUS.BIW_OBS_OVERFLOW).
        A full FIFO with the overflow bit set therefore holds the first
        BIW_OBS_DEPTH post-boot BIW words, the words the SHA-256 whitener takes
        as its input (architecture.adoc:40-43, :143).
        """
        status = SepEsrcRegSeq("esrc_biw_obs_status", reg="BIW_OBS_STATUS", size=BIW_OBS_AXSIZE)
        await self.start_seq(status)
        intr = SepEsrcRegSeq("esrc_biw_obs_intr", reg="INTR_STATUS")
        await self.start_seq(intr)
        level = (status.rdata & BIW_OBS_LEVEL["bm"]) >> BIW_OBS_LEVEL["bp"]
        overflow = int(bool(intr.rdata & INTR_BIW_OBS_OVERFLOW))
        await self._grade(
            level == BIW_OBS_DEPTH and overflow == 1,
            f"CTRL-MISSING CTRL-E2E-BIW-OBS-FULL: BIW_OBS_STATUS.LEVEL={level} "
            f"BIW_OBS_OVERFLOW={overflow}; expected LEVEL={BIW_OBS_DEPTH} and overflow 1",
        )
        words = []
        for i in range(level):
            pop = SepEsrcRegSeq(f"esrc_biw_obs_pop{i}", reg="BIW_OBS_RDATA", size=BIW_OBS_AXSIZE)
            await self.start_seq(pop)
            words.append(pop.rdata & 0xFFFFFFFF)
        self.logger.info(
            "CTRL-E2E-BIW-OBS-FULL PASS: BIW_OBS_STATUS.LEVEL=%d BIW_OBS_OVERFLOW=1; "
            "%d BIW words popped for the CHK2 golden",
            level,
            len(words),
        )
        return words

    # --- closed read path ----------------------------------------------------
    async def _open_read_path_window(self, tap: _SeedPortTap) -> dict:
        """Start sampling FIFO_STATUS and FIFO_RDATA; the lock is already set."""
        intr = SepEsrcRegSeq("esrc_intr_pre", reg="INTR_STATUS")
        await self.start_seq(intr)
        # The test pops FIFO_RDATA nowhere before this point, so both FIFO
        # status bits must still be at reset: no pop of an empty FIFO, no push
        # dropped while full.
        await self._grade(
            intr.rdata & (INTR_FIFO_UNDERFLOW | INTR_FIFO_OVERFLOW) == 0,
            f"CHK-FIFO-CLOSED FAIL: INTR_STATUS=0x{intr.rdata:08x} has a FIFO status bit "
            "set before the first FIFO_RDATA pop",
        )
        window = {
            "words0": tap.words,
            "assembled0": tap.assembled,
            "accepted0": tap.accepted,
            "samples": [],
            "pops": 0,
            "stop": False,
        }

        async def _sample() -> None:
            while not window["stop"]:
                seq = _FifoReadPathRespSeq("esrc_fifo_read_path", reads=READ_PATH_POPS)
                await self.start_seq(seq)
                window["samples"].append((seq.level, seq.wptr, seq.status_resp))
                window["pops"] += seq.rdata_returned
                await ClockCycles(cocotb.top.clk_i, READ_PATH_GAP)

        window["task"] = cocotb.start_soon(_sample())
        return window

    async def _close_read_path_window(self, tap: _SeedPortTap, window: dict) -> None:
        """Keep the window open for a full seed of words and one new seed, then grade it."""
        await tap.wait_flow(
            window["words0"] + SEED_WORDS, window["assembled0"] + 1, "CHK-FIFO-CLOSED"
        )
        window["stop"] = True
        await window["task"]
        words = tap.words - window["words0"]
        assembled = tap.assembled - window["assembled0"]
        accepted = tap.accepted - window["accepted0"]
        samples = window["samples"]
        # No text states the response of this read on the CPU-LSU path, and a
        # non-OKAY read carries no LEVEL or WPTR, so only OKAY samples are graded.
        okay = []
        for idx, (level, wptr, resp) in enumerate(samples):
            graded = resp == RESP_CODE["OKAY"]
            self.logger.info(
                "INFO-FIFO-CLOSED-RESP sample=%d resp=%d LEVEL=%d WPTR=%d graded=%s",
                idx,
                resp,
                level,
                wptr,
                "CHK-FIFO-CLOSED" if graded else "none",
            )
            if graded:
                okay.append((idx, level, wptr))
        await self._grade(
            bool(okay),
            f"CHK-FIFO-CLOSED FAIL: {len(okay)} of {len(samples)} FIFO_STATUS samples got an "
            "OKAY response; the read path was never sampled",
        )
        for idx, level, wptr in okay:
            await self._grade(
                level == 0 and wptr == FIFO_WPTR_RESET,
                f"CHK-FIFO-CLOSED FAIL: sample {idx} read FIFO_STATUS LEVEL={level} "
                f"WPTR={wptr} with FIFO_CTRL.ENABLE=0 (expected LEVEL=0 WPTR={FIFO_WPTR_RESET})",
            )
        resps = sorted({resp for _, _, resp in samples})
        pops = window["pops"]

        # The pops reached the FIFO: each one found it empty and latched
        # FIFO_UNDERFLOW. No push was dropped, so FIFO_OVERFLOW stays clear.
        intr = SepEsrcRegSeq("esrc_intr_post", reg="INTR_STATUS")
        await self.start_seq(intr)
        await self._grade(
            bool(intr.rdata & INTR_FIFO_UNDERFLOW) and not intr.rdata & INTR_FIFO_OVERFLOW,
            f"CHK-FIFO-CLOSED FAIL: INTR_STATUS=0x{intr.rdata:08x} after {pops} returned "
            "FIFO_RDATA pops of an empty FIFO; expected FIFO_UNDERFLOW=1 FIFO_OVERFLOW=0",
        )
        clr = SepEsrcRegSeq("esrc_intr_clr", reg="INTR_STATUS", wdata=INTR_FIFO_UNDERFLOW)
        await self.start_seq(clr)
        await self._grade(
            not clr.rdata & INTR_FIFO_UNDERFLOW,
            f"CHK-FIFO-CLOSED FAIL: INTR_STATUS=0x{clr.rdata:08x} after a W1C of FIFO_UNDERFLOW",
        )
        self.logger.info(
            "CHK-FIFO-CLOSED PASS: FIFO_CTRL.ENABLE=0 under FIPS_LOCK; %d of %d FIFO_STATUS "
            "samples read OKAY and LEVEL=0 WPTR=%d (responses %s) while %d seed-port "
            "words crossed and the DRBG assembled "
            "%d seed(s) and CSRNG accepted %d (bring-up to here: %d words, %d assembled, "
            "%d accepted); %d returned FIFO_RDATA pops set "
            "FIFO_UNDERFLOW (0x%08x), W1C cleared it (0x%08x)",
            len(okay),
            len(samples),
            FIFO_WPTR_RESET,
            resps,
            words,
            assembled,
            accepted,
            tap.words,
            tap.assembled,
            tap.accepted,
            pops,
            intr.rdata,
            clr.rdata,
        )

    async def _check_seed_pack_count(self, tap: _SeedPortTap) -> None:
        """CHK-SEED-PACK-COUNT over the push-to-push windows; INFO-SEED-PACK-DROP per window."""
        windows = list(tap.windows)
        xz = tap.xz
        for k, acc, drop in windows:
            self.logger.info(
                "INFO-SEED-PACK-DROP window=%d accepted=%d dropped=%d%s",
                k,
                acc,
                drop,
                " chk=CHK-SEED-PACK-COUNT" if k > 1 else "",
            )
        graded = [(k, acc) for k, acc, _ in windows if k > 1]
        dropped = sum(drop for _, _, drop in windows)
        self.logger.info(
            "INFO-SEED-PACK-DROP graded=%d dropped=%d chk=CHK-SEED-PACK-COUNT", len(graded), dropped
        )
        bad = [f"{k}:{acc}" for k, acc in graded if acc != SEED_WORDS]
        listing = ",".join(f"{k}:{acc}" for k, acc in graded)
        line = f"graded={len(graded)} xz={xz} words_per_seed={SEED_WORDS} windows=[{listing}]"
        await self._grade(
            bool(graded) and not bad and xz == 0,
            f"CHK-SEED-PACK-COUNT FAIL: {line} mismatched={bad}",
        )
        self.logger.info("CHK-SEED-PACK-COUNT PASS: %s", line)

    async def _check_fifo_enable_locked(self, cfg: SepEntropyCfg, tap: _SeedPortTap) -> None:
        """Under the lock, a write of both FIFO_CTRL fields is refused and the FIFO stays empty.

        Golden: the named fields keep the value the configuration stored
        before the lock (entropy_source.rdl:269, :275 "FIPS_LOCK.LOCK prevents
        software changes"). The B response of the write is the positive probe
        that the write reached the DUT; its code is logged, not graded.
        """
        stored = cfg.fifo_ctrl & FIFO_CTRL_FIELDS
        pre = SepEsrcRegSeq("esrc_fifo_ctrl_pre", reg="FIFO_CTRL")
        await self.start_seq(pre)
        poke = ENTROPY_SOURCE.value("FIFO_CTRL", ENABLE=1, ENTROPY_CHURN_ENABLE=1)
        wr = _EsrcWriteSeq("esrc_fifo_ctrl_poke", addr=ESRC_FIFO_CTRL, wdata=poke)
        await self.start_seq(wr)
        post = SepEsrcRegSeq("esrc_fifo_ctrl_post", reg="FIFO_CTRL")
        await self.start_seq(post)
        b_seen = not wr.timed_out and len(wr.resp_list) == 1
        await self._grade(
            b_seen,
            f"CHK-FIFO-ENABLE-LOCKED FAIL: no B response for the write of 0x{poke:08x} to "
            f"FIFO_CTRL (timed_out={wr.timed_out} resp_list={list(wr.resp_list)})",
        )
        await self._grade(
            (pre.rdata & FIFO_CTRL_FIELDS) == stored and (post.rdata & FIFO_CTRL_FIELDS) == stored,
            f"CHK-FIFO-ENABLE-LOCKED FAIL: FIFO_CTRL fields read 0x{pre.rdata & FIFO_CTRL_FIELDS:08x} "
            f"before and 0x{post.rdata & FIFO_CTRL_FIELDS:08x} after a write of 0x{poke:08x} "
            f"under FIPS_LOCK; expected 0x{stored:08x} both times",
        )
        self.logger.info(
            "INFO-FIFO-ENABLE-LOCKED-RESP: B response %d for the locked FIFO_CTRL write; "
            "reserved bits read 0x%08x (not graded) chk=CHK-FIFO-ENABLE-LOCKED",
            wr.resp_list[0],
            post.rdata & ~FIFO_CTRL_FIELDS & 0xFFFFFFFF,
        )
        # The DRBG seed queue holds one seed until CSRNG takes it, so a seed
        # queued after the refused write needs a CSRNG seed request: the
        # software instantiate takes the queued seed, and the leaf waits for the
        # next one.
        words0 = tap.words
        assembled0 = tap.assembled
        await self._sw_instantiate_seed()
        await tap.wait_flow(words0 + SEED_WORDS, assembled0 + 1, "CHK-FIFO-ENABLE-LOCKED")
        probe = SepEsrcFifoReadPathSeq("esrc_fifo_status_post_poke", reads=0)
        await self.start_seq(probe)
        await self._grade(
            probe.level == 0 and probe.wptr == FIFO_WPTR_RESET,
            f"CHK-FIFO-ENABLE-LOCKED FAIL: FIFO_STATUS LEVEL={probe.level} WPTR={probe.wptr} "
            f"after {tap.words - words0} seed-port words and {tap.assembled - assembled0} "
            "queued seed(s) following the refused write",
        )
        self.logger.info(
            "CHK-FIFO-ENABLE-LOCKED PASS: a write of 0x%08x to FIFO_CTRL under FIPS_LOCK got "
            "B response %d, the fields read 0x%08x before and 0x%08x after (stored 0x%08x), "
            "and LEVEL=0 WPTR=%d after %d more seed-port words and %d more queued seed(s)",
            poke,
            wr.resp_list[0],
            pre.rdata & FIFO_CTRL_FIELDS,
            post.rdata & FIFO_CTRL_FIELDS,
            stored,
            probe.wptr,
            tap.words - words0,
            tap.assembled - assembled0,
        )
