# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Secure DMA later-chunk start that is refused, for every opcode.

DIRECTED. The leaf programs the secure DMA over the CPU-LSU splice (no CPU) and
keeps every buffer in SEP SRAM. Each leg runs a complete transfer or its first
chunk. In every case but C-NEXT it then makes a later-chunk start (GO=1,
INITIAL_TRANSFER=0) that the engine refuses, in C-DONE, C-EQ and C-BELOW because
the bytes already moved reach TOTAL_DATA_SIZE:

* C-DONE: GO alone after DONE of a two-chunk transfer.
* C-EQ: after chunk 1, TOTAL_DATA_SIZE is written to the bytes moved, then GO
  alone.
* C-BELOW: like C-EQ, with TOTAL_DATA_SIZE 4 bytes below the bytes moved.
* C-ASID: after chunk 1, with bytes left, SRC_ASID is written to a reserved
  value, then GO alone. The start ends in ERROR_CODE.ASID_ERROR.
* C-WIDTH: after chunk 1, with bytes left, TRANSFER_WIDTH is written to the
  reserved value 3 or to a width that the next byte is not aligned to, then GO
  alone. The start ends in SIZE_ERROR or in both address errors.
* C-NEXT: no refused start; the second chunk directly follows chunk 1, at another
  TRANSFER_WIDTH.

``hw/sys/sep/doc/dma.adoc``, ``[[sep-dma-no-bytes-left]]``: whatever the
OPCODE, a start with no bytes left ends in ERROR_CODE.SIZE_ERROR without a read
of the source or a write of the destination; a hashing opcode passes no data to
the SHA engine, and STATUS.SHA2_DIGEST_VALID and the digest keep their values.
With HARDWARE_HANDSHAKE_ENABLE set, the error comes when the first trigger
arrives. A start refused for any configuration error captures no address, and
the next chunk continues at the next byte also at another TRANSFER_WIDTH.

Legs, in this order: zero fill at width 4, C-DONE; copy at widths 4, 2 and 1,
each C-DONE, C-EQ and C-BELOW; copy at width 4, C-EQ, with a fixed destination
and with a wrapping destination; copy at width 4, C-DONE, with
HARDWARE_HANDSHAKE_ENABLE=1 at the later start and the SPI trigger held high
(SPI CONTROL.TX_WATERMARK 1 with an empty TX FIFO, ``hw/sys/sep/doc/spi.adoc``,
DMA Trigger); the same with the trigger low at the GO write, raised ``HS_WAIT``
clocks later; SHA-256, SHA-384 and SHA-512 at width 4, each C-DONE and C-EQ;
copy and SHA-256 at width 4, C-ASID; four C-WIDTH copies: width 4, then 3
(refused), then 1; width 1, then 3 (refused), then 4; 6 bytes at width 1,
then 4 (refused, the next byte is at offset 6), then 2; and 7 bytes at width 1,
then 2 (refused, the next byte is at offset 7), then 1; copy at width 4, then 1,
C-NEXT.
After the later start of every leg but C-DONE, and after chunk 1 of C-NEXT,
TOTAL_DATA_SIZE is written back to the whole transfer, SRC_ASID to its valid value
and TRANSFER_WIDTH to the width of the second chunk, and GO is written alone, so
the second chunk completes the copy or the hash.

A later start that has neither ended (BUSY=0) nor raised ERROR ``END_BOUND``
clocks after its GO write is logged ``hung=1`` and fails its check; the leaf
then writes CONTROL.ABORT, reads STATUS until ABORTED, and runs a recovery
transfer of the same opcode with INITIAL_TRANSFER=1 so the later legs start
from an idle engine.

Probes: register and SRAM frontdoor over ``s_axi``; ``dma_axi_req_probe_o`` and
``dma_status_probe_o`` through ``env/sep_dma_tap.py`` (AR and AW address,
AxLEN, AxSIZE, and WSTRB of each write); ``spi_lsio_trigger_probe_o``. WDATA is
not on the probe, so the leaf writes sentinel words around each destination
and reads them back. No inject.

Checkers (log shape ``CHK-<ID> PASS|FAIL seed=<n> leg=<leg> ...``; every leg is
graded, and the leaf fails at the end when one or more checks fail). Each
requires, for the later start: STATUS.ERROR=1, STATUS.DONE=0, ERROR_CODE equal
to the error of the leg alone (SIZE_ERROR; C-ASID: ASID_ERROR; C-WIDTH at a width
the next byte is not aligned to: both address errors; ``secure_dma.rdl``:
SRC_ADDR_LO and DST_ADDR_LO "Must be aligned to the transfer width", with one
ERROR_CODE bit per address; TRANSFER_WIDTH 3 is a SIZE_ERROR and an invalid ASID
an ASID_ERROR), no AR and no AW on the tap from
the GO write to the end of the window (``TAIL`` clocks after the ERROR read), and
the destination with its guard words equal to their image before the GO.
  CHK-DMA-NBL-COPY  the copy legs but C-NEXT.
  CHK-DMA-NBL-HASH  the SHA-2 legs; also SHA2_DIGEST_VALID and every used
                    SHA2_DIGEST word equal to their values before the GO.
  CHK-DMA-NBL-COPY-CONT  each copy leg but C-DONE, after the later
                    start (C-NEXT: after chunk 1): the continuation with
                    the whole TOTAL_DATA_SIZE reads one beat per transfer
                    width from the end of the first chunk to TOTAL_DATA_SIZE
                    (AxADDR[31:2] of each beat)
                    and writes, on AxADDR[31:2] and on the bytes that WSTRB
                    selects, where the DST_CONFIG mode puts
                    the second chunk (WRAP 0: where the first chunk ended, at
                    every beat with INCREMENT 0; WRAP 1: at DST_ADDR,
                    ``dma.hjson`` SRC_CONFIG and DST_CONFIG; the refused start
                    captures no address, ``dma.adoc``,
                    ``[[sep-dma-no-bytes-left]]``), ends with DONE=1, ERROR=0
                    and ERROR_CODE=0, and leaves the destination and its guards
                    equal to the image of both chunks written in that mode.
  CHK-DMA-NBL-HASH-CONT  each C-EQ and C-ASID hash leg: as CHK-DMA-NBL-COPY-CONT, with
                    SHA2_DIGEST_VALID=1 and every SHA2_DIGEST word equal to the
                    ``hashlib`` digest of the whole message, so a word passed to
                    the SHA engine by the refused start changes the digest
                    (``dma.adoc``, ``[[sep-dma-start-capture]]``: the OPCODE of
                    the first start holds for the later chunks).
  CHK-DMA-NBL-HS    the handshake leg with the trigger high; also the trigger
                    reads 1 at the GO write.
  CHK-DMA-NBL-HS-WAIT  the handshake leg with the trigger low at the GO write:
                    for ``HS_WAIT`` clocks after the GO write, STATUS.ERROR,
                    STATUS.DONE and ERROR_CODE read 0, the tap shows no AR, no
                    AW and no ERROR rise, and the trigger stays 0; after the
                    trigger rises, the checks of CHK-DMA-NBL-COPY.
  CHK-DMA-NBL-ZERO  the zero-fill leg.

Controls (``CTRL ... PASS``, else ``CTRL-MISSING``, which fails the leaf): the
transfer before the later start ends as programmed (DONE with every write and
the expected image, or CHUNK_DONE after chunk 1 with its writes; a C-DONE hash
also with the ``hashlib`` digest and SHA2_DIGEST_VALID=1), TOTAL_DATA_SIZE reads
back the value written, STATUS reads BUSY=0 before the GO, and a C-DONE hash still
shows the ``hashlib`` digest and SHA2_DIGEST_VALID=1 after the STATUS clear, just
before the GO.

Run mode: no_cpu, target ``lsu_stub_all_live``, ``+skip_fuse_sense``; Verilator
and VCS. The stimulus does not depend on the seed.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_bit_watch import BitWatchTimeout, SepBitWatch
from env.sep_dma_model import BUS_BYTES
from env.sep_dma_tap import DmaTapEvents, SepDmaTap
from env.sep_fcov_gate import close_graded_window
from sep_base_test import sep_base_test
from sep_reg_meta import SPI_CONTROLLER, sym
from seq_lib.sep_dma_ops import (
    _D,
    CONTROL,
    DST_ADDR_HI,
    DST_ADDR_LO,
    ERROR_CODE,
    ERROR_CODE_MASK,
    HANDSHAKE_INTR_ENABLE,
    INTR_ENABLE,
    OP_COPY,
    OP_SHA256,
    OP_SHA384,
    OP_SHA512,
    OP_ZERO,
    SRC_ADDR_HI,
    SRC_ADDR_LO,
    TOTAL_DATA_SIZE,
    TRANSFER_WIDTH,
    DmaStatus,
    SepDmaOps,
    SepMemWords,
    control_word,
    dma_asid_codes,
    dma_width_codes,
    transfer_width_word,
)
from seq_lib.sep_spi_host_csr_seq import CONTROL as SPI_CONTROL

TEST = "sep_dma_no_bytes_left_start_test"

SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
SRAM_LIMIT = SRAM_BASE + SRAM_SIZE - 1
ASID = dma_asid_codes()["OT_ADDR"]
# TRANSFER_WIDTH encoding -> bytes per beat.
_WIDTH_CODES = dma_width_codes()
WIDTH = {_WIDTH_CODES["ONE_BYTE"]: 1, _WIDTH_CODES["TWO_BYTE"]: 2, _WIDTH_CODES["FOUR_BYTE"]: 4}
# OPCODE -> (name, hashlib constructor, digest words).
HASHES = {
    OP_SHA256: ("SHA256", hashlib.sha256, 8),
    OP_SHA384: ("SHA384", hashlib.sha384, 12),
    OP_SHA512: ("SHA512", hashlib.sha512, 16),
}
FIPS_MSG = b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"

ASID_RESERVED = 0x0  # not a value of the ADDR_SPACE_ID enum
WIDTH_RESERVED = 3  # not a value of the TRANSFER_WIDTH enum
SIZE_ERR = _D.field_mask("ERROR_CODE", "size_error")
ASID_ERR = _D.field_mask("ERROR_CODE", "asid_error")
ADDR_ERRS = _D.field_mask("ERROR_CODE", "src_addr_error") | _D.field_mask(
    "ERROR_CODE", "dst_addr_error"
)
HS_RESET = _D.reset32("HANDSHAKE_INTR_ENABLE")
HS_TRIGGER0 = 1 << _D.field_lsb("HANDSHAKE_INTR_ENABLE", "mask")
SPI_TX_WM = SPI_CONTROLLER.field_mask("CONTROL", "tx_watermark")
SPI_TX_WM_LSB = SPI_CONTROLLER.field_lsb("CONTROL", "tx_watermark")

COPY_TOTAL = 16  # bytes of a copy or zero-fill leg, in two chunks
HASH_TOTAL = 32  # bytes of a hash leg, in two chunks
BELOW = 4  # C-BELOW: TOTAL_DATA_SIZE this many bytes below the bytes moved
END_BOUND = 20_000  # clocks from the later GO write before a start counts as hung
POLL = 400  # STATUS reads per bounded wait
TRIGGER_BOUND = 200  # clocks for the SPI trigger to rise
HS_WAIT = 500  # clocks a handshake start waits with the trigger low before it is raised
TAIL = 50  # clocks after the end before the tap window closes
GUARD = 16  # sentinel bytes on each side of a destination
SENT = 0xA5C3_5A3C  # sentinel word
LEG_STRIDE = 0x200
LEG_BASE = SRAM_BASE + 0x1000
RECOVERY_BASE = SRAM_BASE + 0x8000


@dataclass(frozen=True)
class Leg:
    name: str
    opcode: int
    width_enc: int
    case: str  # C-DONE, C-EQ, C-BELOW, C-ASID, C-WIDTH or C-NEXT
    dst_inc: bool = True
    dst_wrap: bool = False
    hs: bool = False
    hs_wait: bool = False  # trigger low at the GO write, raised HS_WAIT clocks later
    refused_enc: int = WIDTH_RESERVED  # C-WIDTH: TRANSFER_WIDTH of the refused start
    cont_enc: int | None = None  # TRANSFER_WIDTH of the second chunk, if not width_enc
    copy_total: int = COPY_TOTAL

    @property
    def is_hash(self) -> bool:
        return self.opcode in HASHES

    @property
    def total(self) -> int:
        return HASH_TOTAL if self.is_hash else self.copy_total

    @property
    def error_code(self) -> int:
        if self.case == "C-WIDTH" and self.refused_enc != WIDTH_RESERVED:
            return ADDR_ERRS
        return ASID_ERR if self.case == "C-ASID" else SIZE_ERR

    def chunk_enc(self, index: int) -> int:
        """TRANSFER_WIDTH encoding of chunk ``index``."""
        return self.cont_enc if index and self.cont_enc is not None else self.width_enc

    @property
    def check(self) -> str:
        if self.hs_wait:
            return "CHK-DMA-NBL-HS-WAIT"
        if self.hs:
            return "CHK-DMA-NBL-HS"
        if self.is_hash:
            return "CHK-DMA-NBL-HASH"
        return "CHK-DMA-NBL-ZERO" if self.opcode == OP_ZERO else "CHK-DMA-NBL-COPY"


LEGS: tuple[Leg, ...] = (
    Leg("ZERO-W4-C-DONE", OP_ZERO, 2, "C-DONE"),
    *(
        Leg(f"COPY-W{WIDTH[enc]}-{case}", OP_COPY, enc, case)
        for enc in (2, 1, 0)
        for case in ("C-DONE", "C-EQ", "C-BELOW")
    ),
    Leg("COPY-W4-C-EQ-FIXED", OP_COPY, 2, "C-EQ", dst_inc=False),
    Leg("COPY-W4-C-EQ-WRAP", OP_COPY, 2, "C-EQ", dst_wrap=True),
    Leg("COPY-W4-C-DONE-HS", OP_COPY, 2, "C-DONE", hs=True),
    Leg("COPY-W4-C-DONE-HS-WAIT", OP_COPY, 2, "C-DONE", hs=True, hs_wait=True),
    *(
        Leg(f"{HASHES[op][0]}-W4-{case}", op, 2, case)
        for op in (OP_SHA256, OP_SHA384, OP_SHA512)
        for case in ("C-DONE", "C-EQ")
    ),
    Leg("COPY-W4-C-ASID", OP_COPY, 2, "C-ASID"),
    Leg("SHA256-W4-C-ASID", OP_SHA256, 2, "C-ASID"),
    Leg("COPY-W4-C-WIDTH-W1", OP_COPY, 2, "C-WIDTH", cont_enc=0),
    # Fails if the refused start captures its width: the reserved value 3 makes the next step 0.
    Leg("COPY-W1-C-WIDTH-W4", OP_COPY, 0, "C-WIDTH", cont_enc=2),
    Leg("COPY-W1-C-WIDTH-W2", OP_COPY, 0, "C-WIDTH", refused_enc=2, cont_enc=1, copy_total=12),
    Leg("COPY-W1-C-WIDTH-W1", OP_COPY, 0, "C-WIDTH", refused_enc=1, copy_total=14),
    Leg("COPY-W4-C-NEXT-W1", OP_COPY, 2, "C-NEXT", cont_enc=0),
)
CHECKS = (
    "CHK-DMA-NBL-COPY",
    "CHK-DMA-NBL-COPY-CONT",
    "CHK-DMA-NBL-HASH",
    "CHK-DMA-NBL-HASH-CONT",
    "CHK-DMA-NBL-HS",
    "CHK-DMA-NBL-HS-WAIT",
    "CHK-DMA-NBL-ZERO",
)
REFUSED_LEGS = sum(1 for leg in LEGS if leg.case != "C-NEXT")
CONT_LEGS = sum(1 for leg in LEGS if leg.case != "C-DONE")


def src_bytes(n: int) -> bytes:
    """Source pattern: byte k is 0x60 + k, no byte equal to a sentinel byte."""
    return bytes((0x60 + k) & 0xFF for k in range(n))


def to_words(raw: bytes) -> list[int]:
    return [int.from_bytes(raw[i : i + 4], "little") for i in range(0, len(raw), 4)]


def chunk_writes(leg: Leg, index: int) -> list[int]:
    """Destination offsets of the beats of chunk ``index`` (``dma.hjson`` DST_CONFIG)."""
    w = WIDTH[leg.chunk_enc(index)]
    chunk = leg.total // 2
    start = 0 if leg.dst_wrap else index * chunk
    return [start + (k * w if leg.dst_inc else 0) for k in range(chunk // w)]


def golden_image(leg: Leg, data: bytes) -> list[int]:
    """Destination and guard words after both chunks, from the DST_CONFIG mode."""
    chunk = leg.total // 2
    img = bytearray(SENT.to_bytes(4, "little") * ((GUARD + leg.total + GUARD) // 4))
    for index in (0, 1):
        w = WIDTH[leg.chunk_enc(index)]
        for k, off in enumerate(chunk_writes(leg, index)):
            src = index * chunk + k * w
            img[GUARD + off : GUARD + off + w] = data[src : src + w]
    return to_words(bytes(img))


def golden_digest(opcode: int, msg: bytes) -> list[int]:
    """SHA2_DIGEST words of ``msg`` with DIGEST_SWAP=0 (big-endian read of each 4 bytes)."""
    _, fn, n = HASHES[opcode]
    d = fn(msg).digest()
    return [int.from_bytes(d[4 * i : 4 * i + 4], "big") for i in range(n)]


@pyuvm.test()
class sep_dma_no_bytes_left_start_test(sep_base_test):
    """Secure DMA later-chunk start that is refused: its error alone, no beat, addresses kept."""

    required_evidence = CHECKS

    # ---- log helpers ------------------------------------------------------
    def _check(self, chk: str, ok: bool, values: str) -> None:
        """Grade one check; a FAIL is recorded and the leaf fails at the end."""
        line = f"{chk} {'PASS' if ok else 'FAIL'} seed={self.seed} {values}"
        if ok:
            self.logger.info(line)
        else:
            self.logger.error(line)
            self.failed.append(chk)
        self.graded.append(chk)

    def _ctrl(self, what: str, ok: bool, values: str) -> None:
        if not ok:
            line = f"CTRL-MISSING {what} seed={self.seed} {values}"
            self.logger.error(line)
            raise AssertionError(line)
        self.logger.info("CTRL %s PASS seed=%d %s", what, self.seed, values)

    @staticmethod
    def _beats(ev: DmaTapEvents) -> str:
        ar = [f"0x{b.addr or 0:08x}/len={b.len}/size={b.size}" for b in ev.ar]
        aw = [f"0x{b.addr or 0:08x}/len={b.len}/size={b.size}" for b in ev.aw]
        strb = [f"0x{b.strb or 0:02x}" for b in ev.w]
        return f"ar=[{';'.join(ar)}] aw=[{';'.join(aw)}] wstrb=[{','.join(strb)}]"

    # ---- DMA helpers ------------------------------------------------------
    async def _wait(self, pred: Callable[[DmaStatus], bool], what: str) -> DmaStatus:
        return await self.ops.poll_status(pred, POLL, what)

    async def _ec(self) -> int:
        return await self.ops.rd(ERROR_CODE) & ERROR_CODE_MASK

    async def _idle(self) -> None:
        await self.ops.wr(CONTROL, 0)
        await self.ops.clean_state()
        await self._wait(lambda s: not s.busy, "BUSY=0")

    async def _wait_end(self, start_clk: int) -> tuple[DmaStatus, int]:
        """STATUS at the end of a start (BUSY=0, ERROR or ABORTED), or at END_BOUND clocks."""
        while True:
            st = await self.ops.read_status()
            if st.error or st.aborted or not st.busy:
                return st, 0
            if self.tap.clk - start_clk >= END_BOUND:
                return st, 1

    # ---- scenario ---------------------------------------------------------
    async def run_scenario(self) -> None:
        self.seed = self.random_seed()
        self.failed: list[str] = []
        self.graded: list[str] = []
        self.logger.info(
            "PLAN %s seed=%d legs=%s", TEST, self.seed, ",".join(leg.name for leg in LEGS)
        )
        await self.bring_up_no_cpu()
        self.suppress_host_axi_transaction_info()
        dut = cocotb.top
        self.tap = SepDmaTap(dut).start()
        self.trigger = SepBitWatch(dut.spi_lsio_trigger_probe_o, name="spi_lsio_trigger").start()
        self.ops = SepDmaOps(self)
        self.mem = SepMemWords(self)
        try:
            await self.ops.set_asid(ASID, ASID)
            await self.ops.wr(SRC_ADDR_HI, 0)
            await self.ops.wr(DST_ADDR_HI, 0)
            await self.ops.wr(INTR_ENABLE, 0)
            await self.ops.program_range(SRAM_BASE, SRAM_LIMIT, valid=True)
            await self.ops.clean_state()
            for i, leg in enumerate(LEGS):
                await self._leg(leg, LEG_BASE + LEG_STRIDE * i)
        finally:
            close_graded_window(self.logger)
            for w in (self.tap, self.trigger):
                await w.stop()
        expect = REFUSED_LEGS + CONT_LEGS
        if len(self.graded) != expect:
            self._ctrl("graded-count", False, f"graded={len(self.graded)} expect={expect}")
        fails = sorted(set(self.failed))
        line = f"RESULT {TEST} seed={self.seed} graded={len(self.graded)} failed={','.join(fails)}"
        if fails:
            self.logger.error(line)
            raise AssertionError(line)
        self.logger.info(line)

    # ---- one leg ----------------------------------------------------------
    async def _leg(self, leg: Leg, base: int) -> None:
        ops = self.ops
        w = WIDTH[leg.width_enc]
        total = leg.total
        chunk = total // 2
        src = base
        dst = base + LEG_STRIDE // 2
        lo = dst - GUARD
        nwords = (GUARD + total + GUARD) // 4
        data = src_bytes(total + GUARD)
        await self.mem.fill(src, to_words(data))
        await self.mem.fill(lo, [SENT] * nwords)
        await ops.program_transfer(
            src=src,
            dst=dst,
            total=total,
            chunk=chunk,
            width_enc=leg.width_enc,
            dst_inc=leg.dst_inc,
            dst_wrap=leg.dst_wrap,
        )

        # Control: the transfer before the later start.
        m = self.tap.mark()
        await ops.go(opcode=leg.opcode, initial=1)
        if leg.case == "C-DONE":
            res = await ops.run_to_done(total, stop_on=lambda s: bool(s.error or s.aborted))
            st = res.status
            ec = await self._ec()
            ev = self.tap.since(m)
            img = await self.mem.read(lo, nwords)
            body = bytes(total) if leg.opcode == OP_ZERO else data[:total]
            exp = [SENT] * (GUARD // 4) + to_words(body) + [SENT] * (GUARD // 4)
            ok = st.done and not st.error and ec == 0 and len(ev.aw) == total // w and img == exp
            extra = ""
            if leg.is_hash:
                digest = await ops.read_digest(HASHES[leg.opcode][2])
                gold = golden_digest(leg.opcode, data[:total])
                ok = ok and bool(st.digest_valid) and digest == gold
                extra = f" digest_ok={int(digest == gold)}"
            self._ctrl(
                f"{leg.name}.before",
                ok,
                f"{st.fmt()} error_code=0x{ec:x} writes={len(ev.aw)} expect={total // w} "
                f"image_ok={int(img == exp)} go_writes={res.go_writes}{extra}",
            )
        else:
            await self._wait(lambda s: bool(s.chunk_done or s.done or s.error), "CHUNK_DONE")
            st = await self._wait(lambda s: not s.busy, "BUSY=0 after chunk 1")
            ev = self.tap.since(m)
            self._ctrl(
                f"{leg.name}.chunk1",
                bool(st.chunk_done) and not st.done and not st.error and len(ev.aw) == chunk // w,
                f"{st.fmt()} writes={len(ev.aw)} expect={chunk // w}",
            )
            cut = {"C-EQ": chunk, "C-BELOW": chunk - BELOW}.get(leg.case, total)
            await ops.wr(TOTAL_DATA_SIZE, cut)
            total_rb = await ops.rd(TOTAL_DATA_SIZE)
            self._ctrl(
                f"{leg.name}.total",
                total_rb == cut,
                f"total_readback={total_rb} expect={cut} moved={chunk}",
            )

        if leg.case == "C-NEXT":
            await self._continue(leg, data, src, hung=0)
            await self._idle()
            return
        if leg.case == "C-ASID":
            await ops.set_asid(ASID_RESERVED, ASID)
        if leg.case == "C-WIDTH":
            await ops.wr(TRANSFER_WIDTH, transfer_width_word(leg.refused_enc))

        spi_ctrl = None
        if leg.hs:
            spi_ctrl = await ops.rd(SPI_CONTROL)
            if leg.hs_wait:
                await ops.wr(HANDSHAKE_INTR_ENABLE, HS_TRIGGER0)
                await ClockCycles(cocotb.top.clk_i, TRIGGER_BOUND)
                low = self.trigger.level()
                self._ctrl(
                    f"{leg.name}.trigger_low",
                    low == 0,
                    f"trigger={low} {TRIGGER_BOUND} clocks after the unmask "
                    f"spi_control=0x{spi_ctrl:08x}",
                )
            else:
                await self._raise_trigger(leg, spi_ctrl)

        await ops.clean_state()
        pre = await ops.read_status()
        self._ctrl(f"{leg.name}.idle", not pre.busy, pre.fmt())
        n_digest = HASHES[leg.opcode][2] if leg.is_hash else 0
        digest_before = await ops.read_digest(n_digest) if n_digest else []
        if leg.is_hash and leg.case == "C-DONE":
            held = digest_before == golden_digest(leg.opcode, data[:total])
            self._ctrl(
                f"{leg.name}.digest_held",
                bool(pre.digest_valid) and held,
                f"{pre.fmt()} digest_ok={int(held)}",
            )
        img_before = await self.mem.read(lo, nwords)

        # The later start: GO=1, INITIAL_TRANSFER=0, no other CONTROL field changed.
        m = self.tap.mark()
        start_clk = self.tap.clk
        trig = self.trigger.level()
        await ops.wr(CONTROL, control_word(opcode=leg.opcode, hs=int(leg.hs), initial=0, go=1))
        wait_ok = True
        wait_line = ""
        if leg.hs_wait:
            await ClockCycles(cocotb.top.clk_i, HS_WAIT)
            st_w = await ops.read_status()
            ec_w = await self._ec()
            ev_w = self.tap.since(m)
            low = self.trigger.level()
            wait_ok = (
                not st_w.error
                and not st_w.done
                and ec_w == 0
                and not ev_w.ar
                and not ev_w.aw
                and not ev_w.rises("error")
                and low == 0
            )
            wait_line = (
                f" wait_clocks={HS_WAIT} wait_{st_w.fmt()} wait_error_code=0x{ec_w:x}"
                f" wait_ar={len(ev_w.ar)} wait_aw={len(ev_w.aw)}"
                f" wait_error_rises={len(ev_w.rises('error'))} trigger_after_wait={low}"
            )
            rise_clk = await self._raise_trigger(leg, spi_ctrl)
            start_clk = self.tap.clk
            wait_line += f" trigger_rise_clk={rise_clk}"
        st, hung = await self._wait_end(start_clk)
        ec = await self._ec()
        if leg.hs_wait:
            wait_line += f" trigger_at_error={self.trigger.level()}"
        digest_after = await ops.read_digest(n_digest) if n_digest else []
        await ClockCycles(cocotb.top.clk_i, TAIL)
        ev = self.tap.since(m)

        abort = ""
        if hung:
            abort = await self._abort_and_recover(leg)
        img = await self.mem.read(lo, nwords)
        src_lo = await ops.rd(SRC_ADDR_LO)
        dst_lo = await ops.rd(DST_ADDR_LO)
        changed = [f"0x{lo + 4 * i:08x}" for i, (a, b) in enumerate(zip(img_before, img)) if a != b]
        ok = (
            not hung
            and bool(st.error)
            and not st.done
            and ec == leg.error_code
            and not ev.ar
            and not ev.aw
            and not changed
        )
        digest = ""
        if n_digest:
            ok = ok and st.digest_valid == pre.digest_valid and digest_after == digest_before
            digest = (
                f" digest_valid_before={pre.digest_valid} digest_valid_after={st.digest_valid}"
                f" digest_unchanged={int(digest_after == digest_before)}"
            )
        if leg.hs_wait:
            ok = ok and trig == 0 and wait_ok
        elif leg.hs:
            ok = ok and trig == 1
        self._check(
            leg.check,
            ok,
            f"leg={leg.name} opcode={leg.opcode} width={w} case={leg.case} "
            f"dst_inc={int(leg.dst_inc)} dst_wrap={int(leg.dst_wrap)} hs={int(leg.hs)} "
            f"trigger_at_go={trig} hung={hung} {st.fmt()} error_code=0x{ec:x} "
            f"expect_error_code=0x{leg.error_code:x} {self._beats(ev)} words_changed={changed} "
            f"src_addr_lo=0x{src_lo:08x} dst_addr_lo=0x{dst_lo:08x}{digest}{wait_line}{abort}",
        )
        if leg.case != "C-DONE":
            await self._continue(leg, data, src, hung)

        if spi_ctrl is not None:
            await ops.wr(HANDSHAKE_INTR_ENABLE, HS_RESET)
            await ops.wr(SPI_CONTROL, spi_ctrl)
        await self._idle()

    async def _raise_trigger(self, leg: Leg, spi_ctrl: int) -> int:
        """Hold the SPI trigger high: TX_WATERMARK 1 with an empty TX FIFO."""
        ops = self.ops
        await ops.wr(SPI_CONTROL, (spi_ctrl & ~SPI_TX_WM) | (1 << SPI_TX_WM_LSB))
        if not leg.hs_wait:
            await ops.wr(HANDSHAKE_INTR_ENABLE, HS_TRIGGER0)
        try:
            rise_clk = await self.trigger.wait_level(1, TRIGGER_BOUND)
        except BitWatchTimeout:
            self._ctrl(f"{leg.name}.trigger", False, f"no rise within {TRIGGER_BOUND} clocks")
        self._ctrl(f"{leg.name}.trigger", True, f"rise_clk={rise_clk}")
        return rise_clk

    async def _continue(self, leg: Leg, data: bytes, src: int, hung: int) -> None:
        """CHK-DMA-NBL-COPY-CONT / CHK-DMA-NBL-HASH-CONT: after the refused start, if any, the
        second chunk resumes where the first ended and completes the transfer."""
        ops = self.ops
        chk = "CHK-DMA-NBL-HASH-CONT" if leg.is_hash else "CHK-DMA-NBL-COPY-CONT"
        w = WIDTH[leg.chunk_enc(1)]
        total = leg.total
        chunk = total // 2
        dst = src + LEG_STRIDE // 2
        line = f"leg={leg.name} opcode={leg.opcode} width={w} case={leg.case} total={total}"
        if hung:
            self._check(chk, False, f"{line} skipped=refused_start_hung")
            return
        await ops.clean_state()
        await ops.set_asid(ASID, ASID)
        await ops.wr(TRANSFER_WIDTH, transfer_width_word(leg.chunk_enc(1)))
        await ops.wr(TOTAL_DATA_SIZE, total)
        total_rb = await ops.rd(TOTAL_DATA_SIZE)
        self._ctrl(f"{leg.name}.cont_total", total_rb == total, f"total_readback={total_rb}")
        m = self.tap.mark()
        await ops.go(opcode=leg.opcode, initial=0)
        try:
            res = await ops.run_to_done(chunk, max_go=1)
            st = res.status
        except AssertionError as exc:
            st = await ops.read_status()
            self._check(chk, False, f"{line} no_done ({exc}) {st.fmt()}")
            return
        ec = await self._ec()
        ev = self.tap.since(m)
        rd_off = [b.addr - src for b in ev.ar]
        wr_off = [b.addr - dst for b in ev.aw]
        # Graded on AxADDR[31:2]; AxADDR[1:0] of a narrow beat is logged only.
        exp_rd = [off & ~3 for off in range(chunk, total, w)]
        exp_wr = [off & ~3 for off in chunk_writes(leg, 1)]
        # The destination bytes that WSTRB selects in each beat.
        wr_bytes = [
            [a.addr - a.addr % BUS_BYTES + i - dst for i in range(BUS_BYTES) if b.strb >> i & 1]
            for a, b in zip(ev.aw, ev.w)
        ]
        exp_bytes = [list(range(off, off + w)) for off in chunk_writes(leg, 1)]
        img = await self.mem.read(dst - GUARD, (GUARD + total + GUARD) // 4)
        exp = golden_image(leg, data)
        ok = (
            bool(st.done)
            and not st.error
            and ec == 0
            and [off & ~3 for off in rd_off] == exp_rd
            and [off & ~3 for off in wr_off] == exp_wr
            and wr_bytes == exp_bytes
            and img == exp
        )
        extra = ""
        if leg.is_hash:
            digest = await ops.read_digest(HASHES[leg.opcode][2])
            gold = golden_digest(leg.opcode, data[:total])
            ok = ok and bool(st.digest_valid) and digest == gold
            extra = (
                f" digest_ok={int(digest == gold)} digest={','.join(f'0x{x:08x}' for x in digest)}"
            )
        self._check(
            chk,
            ok,
            f"{line} dst_inc={int(leg.dst_inc)} dst_wrap={int(leg.dst_wrap)} {st.fmt()} "
            f"error_code=0x{ec:x} read_offsets={rd_off} expect_read_offsets={exp_rd} "
            f"write_offsets={wr_off} expect_write_offsets={exp_wr} "
            f"write_bytes={wr_bytes} write_bytes_ok={int(wr_bytes == exp_bytes)} "
            f"image_ok={int(img == exp)}{extra}",
        )

    # ---- hung start: ABORT and a recovery transfer ------------------------
    async def _abort_and_recover(self, leg: Leg) -> str:
        ops = self.ops
        m = self.tap.mark()
        await ops.abort()
        abort_error = ""
        try:
            st = await self._wait(lambda s: bool(s.aborted), "ABORTED after ABORT")
            aborted = 1
        except AssertionError as exc:
            st = await ops.read_status()
            aborted = 0
            abort_error = f" abort_error=({exc})"
        await ClockCycles(cocotb.top.clk_i, TAIL)
        ev = self.tap.since(m)
        beats = len(ev.ar) + len(ev.aw)
        out = f" abort: aborted={aborted} {st.fmt()} beats_after_abort={beats}{abort_error}"
        await ops.wr(CONTROL, 0)
        await ops.clean_state()
        try:
            await self._wait(lambda s: not s.busy, "BUSY=0 after ABORT")
        except AssertionError as exc:
            idle = await ops.read_status()
            return out + f" recovered=0 reason=busy_after_abort {idle.fmt()} ({exc})"

        await ops.set_asid(ASID, ASID)
        msg = FIPS_MSG if leg.is_hash else src_bytes(COPY_TOTAL)
        size = len(msg)
        rsrc = RECOVERY_BASE
        rdst = RECOVERY_BASE + 0x100
        await self.mem.fill(rsrc, to_words(msg))
        await self.mem.fill(rdst, [SENT] * (size // 4))
        await ops.program_transfer(src=rsrc, dst=rdst, total=size, chunk=size, width_enc=2)
        await ops.go(opcode=leg.opcode, initial=1)
        try:
            res = await ops.run_to_done(size, stop_on=lambda s: bool(s.error or s.aborted))
        except AssertionError as exc:
            return out + f" recovered=0 reason=no_done ({exc})"
        rst = res.status
        ec = await self._ec()
        copied = await self.mem.read(rdst, size // 4)
        want = [0] * (size // 4) if leg.opcode == OP_ZERO else to_words(msg)
        ok = rst.done and not rst.error and ec == 0 and copied == want
        if leg.is_hash:
            digest = await ops.read_digest(HASHES[leg.opcode][2])
            ok = ok and bool(rst.digest_valid) and digest == golden_digest(leg.opcode, msg)
        await ops.clean_state()
        return out + f" recovered={int(ok)} recovery_{rst.fmt()} recovery_error_code=0x{ec:x}"
