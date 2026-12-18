# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""KM-side mailbox registers, words, error responses, flush and the KM CPU interrupt route.

no_cpu (``lsu_stub_all_live``) / ``+skip_fuse_sense`` /
``+km_rom_hex=km_rom_mbox_km.param.parhex``.

Vehicle. The IMG-MBOX-KM image (``tests/km_fw/km_rom_mbox_km.S``) runs a fixed
script of phases as a legal master of the KM side of the mailbox and writes
what the DUT returned to KM SRAM words 0 to 97 (``km_sram_probe_o``,
KM-RESULT). It takes every drawn value from the parameter block that
``dv_sim_prestage.py`` stages at KM ROM word 0xF00
(``env/sep_km_img_param.py``, ``MboxPlan``); this test calls the same
``plan(item, seed)`` for its golden and checks that the staged file and the
image echo of the block match it. The host side of the mailbox is the SEP
LSU master (HOST-MBX). The image advances when it sees the host action of a
phase on the KM side of the mailbox: an inbound fill level, a free outbound
slot, flushed_by_sep, or a sync word (one ``SYNC_WORD`` written to an empty
inbound FIFO, which the image reads and checks; it is a handshake, not
stimulus). A FIFO model written from the register text gives the expected
depth, flags and word order.

Specification. ``hw/ip/key_manager/doc/architecture.adoc``, sections "Reset
Conditioning", "Mailbox Transport", "Key Manager CPU Interrupt Processing";
``hw/ip/key_manager/regs/gen/adoc/km_mailbox_km.adoc``, sections "Key Manager
Mailbox KM Side", "KM_READ_DATA", "KM_STATUS", "KM_IRQ_STATUS",
"KM_IRQ_ENABLE", "KM_CTRL", "KM_WRITE_SEPARATOR";
``hw/ip/key_manager/regs/gen/adoc/km_mailbox_sep.adoc``, sections
"SEP_READ_DATA", "SEP_STATUS", "SEP_IRQ_STATUS", "SEP_IRQ_ENABLE", "SEP_CTRL".
Field masks and reset values come from the generated RDL headers
(``sep_km_mailbox_km_side_rand_model.py``).

Checkers:
  CHK-KMBOX-RST    after reset KM_STATUS reads its RDL reset (0x5), KM_CTRL,
                   KM_IRQ_ENABLE and KM_WRITE_SEPARATOR read 0, and
                   KM_IRQ_STATUS[4:2] reads 0. KM_IRQ_STATUS[1:0] reads 0b11
                   with the 16 inbound words of the first inbound pass queued
                   and 0b10 after the image read them. The reset value of the
                   level bits is logged only.
  CHK-KMBOX-OUT    per outbound pass (N = 16, 1, 15, drawn): KM_STATUS shows
                   outbound_depth N, outbound_empty 0, outbound_full 1 only for
                   N = 16; KM_WRITE_SEPARATOR.set reads 1 after the arm and 0
                   after the write; SEP_STATUS shows the outbound FIFO empty
                   after the host read the N words. The word compare and
                   SEP_STATUS.outbound_separator are logged (control=1).
  CHK-KMBOX-IN     per inbound pass (M = 16, 1, 15, drawn): KM_STATUS shows
                   inbound_depth M, inbound_empty 0, inbound_full 1 only for
                   M = 16; inbound_separator reads 1 after the last word and 0
                   after every other word, and 0 after the extra word with no
                   separator. The word compare is logged (control=1).
  CHK-KMBOX-ERR    per error pass (inbound underflow and outbound overflow,
                   each with both response-bit values): the sticky bit sets in
                   KM_STATUS and KM_IRQ_STATUS; IRQ_STATUS.AXI_SLVERR reads 1
                   only with the response bit 0; the queue is unchanged
                   (inbound depth 0; outbound depth 16 and the host reads the 16
                   words written, then an empty FIFO); a write of 0 keeps the
                   KM_IRQ_STATUS bit, a write of 1 clears it; a write of 1
                   clears the KM_STATUS bit after a second event. Each clear is
                   graded only after a read of 1.
  CHK-KMBOX-COUPLING per error pass: the KM_STATUS sticky bit stays 1 after
                   the W1C of the KM_IRQ_STATUS bit of the same event; the two
                   are separate sticky fields
                   (``hw/ip/key_manager/regs/km_mailbox_km.rdl:158-204``,
                   ``:258-300``). Its control (CTRL-KMBOX-COUPLING-PRE) needs
                   the KM_STATUS bit read 1 before the IRQ clear and the
                   KM_IRQ_STATUS bit read 1, then 0 after its W1C.
  CHK-KMBOX-FLUSH  per flush cell (KM or SEP flush, FIFOs both empty, one
                   non-empty, both non-empty): KM flush: both FIFOs read empty
                   on both sides and KM_CTRL.flush reads 0; SEP flush: the
                   outbound FIFO reads empty on both sides and SEP_CTRL.flush
                   reads 0 (``sep_flush_cleared``); the inbound depth is logged
                   (control=1). The peer flushed-by-other
                   bit sets, a write of 0 keeps it and a write of 1 clears it.
  CHK-KMBOX-IRQ    per enable run (S and its complement): in every check cycle
                   the CPU IRQ 4 handler count rises exactly when the OR of
                   (KM_IRQ_STATUS bit AND KM_IRQ_ENABLE bit) of the model is
                   non-zero; KM_IRQ_STATUS[4:0] matches the model sources,
                   KM_IRQ_ENABLE reads the written value, IRQ_STATUS reads 0
                   and the CPU IRQ 3 count does not change.
  CHK-KMBOX-OVR-DRAIN after the host fills the inbound FIFO with 16 words and
                   writes two overflow words to it (one with each
                   SEP_CTRL.inbound_overflow_resp value), the image pops 16
                   words: they equal the 16 fill words in write order, neither
                   overflow word is among them, KM_STATUS shows inbound_depth
                   16 before the first pop and 15 down to 0 after each pop,
                   and inbound_empty 1 after the 16th pop
                   (``architecture.adoc``: "A write to a full FIFO drops the
                   incoming word without changing queued data").
  CHK-KMBOX-OVR-STS KM_STATUS.inbound_overflow reads 0 before the overruns, 1
                   after them and after each of the 16 pops, and 0 after a
                   write of 1 (``km_mailbox_km.rdl``: sticky, write 1 to clear).
  CHK-KMBOX-SEP-IRQ  the SEP-facing mailbox line of the interrupt aggregator
                   follows SEP_IRQ_STATUS AND SEP_IRQ_ENABLE (``km_mailbox_sep.rdl``
                   SEP_IRQ_ENABLE: "Enable interrupt to SEP when ..."). In outbound
                   pass 0 the line reads 0 with SEP_IRQ_ENABLE 0 while the outbound
                   FIFO holds the words, 1 with only outbound_read_data_avail_en
                   set, 0 once the host has drained the FIFO (the level bit,
                   "1 = data available, 0 = empty"), and 0 after the enable is
                   written back to 0. In the first KM flush cell, with only
                   flushed_by_km_en set, the line reads 0 before the flush, 1 after
                   it and after a write of 0 to SEP_IRQ_STATUS, and 0 after the
                   write of 1 to flushed_by_km.
  CHK-KMBOX-SEP-STICKY per error pass: the SEP_STATUS copy of the KM-side error
                   (inbound_underflow for a KM read of the empty inbound FIFO,
                   outbound_overflow for a KM write to the full outbound FIFO)
                   reads 1 after the access, whatever the response mode, stays 1
                   after a write of 0 and reads 0 after a write of 1
                   (``km_mailbox_sep.rdl`` SEP_STATUS: "Sticky, write 1 to clear").
  CHK-KMBOX-WSTRB  after a KM flush, four KM writes to KM_WRITE_DATA with only
                   some byte strobes set (sb at +0 and +3, sh at +2 and +0:
                   strobes 0x1, 0x8, 0xC, 0x3) each set KMCSR
                   IRQ_STATUS.AXI_SLVERR, which a write of 1 then clears, and
                   leave KM_STATUS equal to its read before them: no push and
                   no sticky (``km_mailbox_km.rdl`` KM_WRITE_DATA: "a write
                   with some strobes set pushes nothing and returns SLVERR").
                   Its controls: KM_STATUS before the writes shows the
                   outbound FIFO empty with no sticky (CTRL-KMBOX-WSTRB-PRE),
                   and a following full-word write sets no AXI_SLVERR and
                   raises outbound_depth to 1 (CTRL-KMBOX-WSTRB-PUSH).
  CHK-NONVAC       every control of the checks above was seen.

Controls (CTRL lines; a missing one fails the leaf): the level bits move at
the first FIFO event; the three bits read 0 and KM_CTRL reads the pass value
before each error pass; the KM mailbox port of the KM crossbar
(``km_cpu_axi_port_aw_hs_o``/``km_cpu_axi_port_w_hs_o`` bit 3) takes exactly
the image's mailbox stores of each error pass, 6 for underflow and 8 + DEPTH
for overflow, so the write of 0 to KM_IRQ_STATUS reached the mailbox
(CTRL-KMBOX-ERR-WRITES); the outbound FIFO is full before the overflow; the
peer bit reads 0 and the depths read the fill before each flush; KM_CTRL and
IRQ_STATUS read the interrupt-phase values; the line is low with no source
before each run, the outbound FIFO is full at its start, each source raises
the line in the run that enables it; an IRQ_SET of DRBG_ERR with its enable
raises CPU IRQ 3 and sets IRQ_STATUS.DRBG_ERR; before the overruns the
outbound FIFO is full and the inbound FIFO empty on the KM side
(CTRL-KMBOX-OVR-PRE), and SEP_STATUS shows the inbound FIFO full
(CTRL-KMBOX-OVR-FULL); each overrun write returns SLVERR with
inbound_overflow_resp 0 and OKAY with it 1, and SEP_CTRL reads the mode
written (CTRL-KMBOX-OVR-RESP); the first popped word is the first fill word
(CTRL-KMBOX-OVR-HEAD); KMCSR IRQ_STATUS shows no
AXI_DECERR at any publish of the image and no AXI_SLVERR outside the error
passes, so no counted KM readback had an error response; the SEP_IRQ_STATUS
flushed_by_km bit of the interrupt cell reads 1, 1, 0 (CTRL-KMBOX-SEP-IRQ-PEER);
the SEP_STATUS sticky bit reads 0 in a SEP_STATUS read just before the
synchronisation that releases each error pass (CTRL-KMBOX-SEP-STICKY-PRE).

Log only: the read data of the empty reads, the KM_IRQ_STATUS bit after the
KM_STATUS clear and the response of the second error access
(INFO-KMBOX-COUPLING; no read shows the IRQ bit set before the KM_STATUS
clear), the flush poll counts, the reset value of the
level bits, and the reserved bits of every KM-side readback with their mask.
Overrun phase: the fill digest and the two overflow words
(INFO-KMBOX-OVR-DRAW); SEP_STATUS and SEP_IRQ_STATUS inbound_overflow after the
overruns and after their W1C, and SEP_CTRL after its restore
(INFO-KMBOX-OVR-SEP); the outbound words the host drains against the model
(INFO-KMBOX-OVR-OUTDRAIN).

Open-value leg (logged, not graded; its control fails the leaf). Flush race,
after the flush cells: per attempt the image waits for a SYNC_WORD and a delay
d, runs d loop passes and writes one outbound word; the host writes
SEP_CTRL.flush as soon as SEP_STATUS shows both words left the inbound FIFO.
A host stream of the seed XOR a leg salt draws the first d and the host delay
of the search; later attempts move d (or, below d = 0, the host delay) by
bisection until the KM write lands inside the flush write, for at most
``_RACE_ATTEMPTS`` attempts. The KM write handshake clock is the first clock
the KM AXI-adapter write capture (``km_axi_wr_addr_o``) shows KM_WRITE_DATA in
the attempt; the flush window is the clocks from the start of the host
SEP_CTRL write to its response.
  CTRL-KMBOX-FLUSH-RACE  in one attempt the KM write handshake falls inside the
                   flush window and the image saw flushed_by_sep.
  INFO-KMBOX-FLUSH-RACE   per attempt: d, the host delay, the write clock, the
                   window, KM_STATUS right after the write and after the flush,
                   KM_IRQ_STATUS before and after the write of 1 to
                   flushed_by_sep, and the words the host drained from
                   SEP_READ_DATA. ``firmware.adoc:1112-1113`` states only that
                   a SEP flush resets the software buffers; no text states the
                   fate of a KM word written during the flush.

KM CPU ready mux (the bench counters ``km_{rom,sram,axi}_ready_{on,off}_target_count_o``,
read at the end of the leaf): ``CTRL-KM-READY-TAP`` requires each on-target
count to be non-zero (the image fetched from ROM, wrote KM SRAM and reached the
mailbox through the AXI adapter); ``INFO-KM-READY-OFFTGT`` logs the three
off-target counts. ``architecture.adoc`` does not state whether a memory source
may drive ready without a request for it.

Not sent: the SEP outbound underflow, a flush in the middle of a frame, a
second arm of the separator with no write between.
"""

from __future__ import annotations

from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from env import sep_km_img_param as kip
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog, word_digest
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_open_value_leg_pass
from env.sep_reg_meta import ip_c_header
from env.sep_seeded_rng import SepSeededRng
from km import sep_km_mailbox_km_side_rand_model as m
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_km_mailbox_seq import (
    KM_IRQ_EN_FLUSHED_BY_KM,
    KM_IRQ_EN_OUTBOUND_DATA_AVAIL,
    KM_MBOX_BASE,
    KM_MBOX_CTRL,
    KM_MBOX_IRQ_AGG,
    KM_MBOX_IRQ_ENABLE,
    KM_MBOX_IRQ_STATUS,
    KM_MBOX_READ_DATA,
    KM_MBOX_STATUS,
    KM_MBOX_WRITE_DATA,
    KM_MBOX_WRITE_SEPARATOR,
    RESP_OKAY,
    RESP_SLVERR,
)
from seq_lib.sep_sw_reset_seq import SepSwReset

TEST = m.TEST

# Bounds (clk_i cycles, or host reads).
_SEP_RESET_BOUND = 20_000
_BOOT_BOUND = 400_000
_PHASE_BOUND = 2_000_000
_POLL_CYCLES = 16
_SEP_FLUSH_POLL = 1_000

# Flush race: attempt bound, delay bounds, host-delay unit, leg salt.
_RACE_ATTEMPTS = 16
_RACE_D_MAX = 4_096
_RACE_HOST_UNIT = 4  # host clocks per step below d = 0
_RACE_SALT = 0x5243_4531
_LABEL_CLKS = 2
_MBOX_PORT = 1 << 3  # KM-AXIV bit of the KM mailbox port of the KM crossbar
# KM mailbox stores of one error pass of the image, from its release by the
# host sync to its PH_ERR publish. Underflow: KM_CTRL, KM_STATUS, KM_IRQ_STATUS,
# the write of 0 and the write of 1 to KM_IRQ_STATUS, KM_STATUS. Overflow: the
# same six plus the DEPTH-word fill and two KM_WRITE_DATA overflow words.
_ERR_MBOX_WRITES = {"udf": 6, "ovf": 8 + m.DEPTH}


def _km_addr(name: str) -> int:
    """A KM bus address from the generated KM address header."""
    for line in ip_c_header("key_manager").with_name("key_manager_addr.h").read_text().splitlines():
        parts = line.split()
        if parts[:2] == ["#define", name]:
            return int(parts[2], 0)
    raise KeyError(name)


_KM_WRITE_DATA_A = _km_addr("KEY_MANAGER_MAILBOX_KM_KM_WRITE_DATA_BASE_ADDR")

_REQUIRED = (
    "CHK-KMBOX-RST",
    "CHK-KMBOX-OUT",
    "CHK-KMBOX-IN",
    "CHK-KMBOX-ERR",
    "CHK-KMBOX-COUPLING",
    "CHK-KMBOX-FLUSH",
    "CHK-KMBOX-IRQ",
    "CHK-KMBOX-OVR-DRAIN",
    "CHK-KMBOX-OVR-STS",
    "CHK-KMBOX-SEP-IRQ",
    "CHK-KMBOX-SEP-STICKY",
    "CHK-KMBOX-WSTRB",
    "CHK-NONVAC",
)


def _h(v: int) -> str:
    return f"0x{v & m.WORD:08x}"


@pyuvm.test()
class sep_km_mailbox_km_side_rand_test(sep_base_test):
    """KM-side mailbox registers, words, error responses, flush and interrupt route."""

    required_evidence = _REQUIRED

    # --- bench access --------------------------------------------------------

    async def _sep_rd(self, off: int) -> int:
        seq = SepAxiAccessSeq("km_mbox_sep_rd", op=SepAxiOp.READ, addr=KM_MBOX_BASE + off, size=2)
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"SEP mailbox read @0x{KM_MBOX_BASE + off:08x} not OKAY")
        return seq.rdata & m.WORD

    async def _sep_wr(self, off: int, data: int) -> None:
        seq = SepAxiAccessSeq(
            "km_mbox_sep_wr", op=SepAxiOp.WRITE, addr=KM_MBOX_BASE + off, wdata=data, size=2
        )
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"SEP mailbox write @0x{KM_MBOX_BASE + off:08x} not OKAY")

    async def _sep_wr_resp(self, off: int, data: int, *, expect_error: bool) -> int:
        """A SEP mailbox write whose response is the evidence; returns the response code."""
        seq = SepAxiAccessSeq(
            "km_mbox_sep_wr_resp",
            op=SepAxiOp.WRITE,
            addr=KM_MBOX_BASE + off,
            wdata=data,
            size=2,
            expect_error=expect_error,
        )
        await self.start_seq(seq)
        return seq.resp_code

    async def _sync(self) -> None:
        self.mbox_wr_at_sync = dict(self.mbox_wr)
        await self._sep_wr(KM_MBOX_WRITE_DATA, m.SYNC_WORD)

    async def _count_mbox_writes(self) -> None:
        """Count the AW and W handshakes of the KM mailbox port, once per clock."""
        top = cocotb.top
        while True:
            await FallingEdge(top.clk_i)
            await ReadOnly()
            self.mbox_wr["aw"] += bool(self.rd(top.km_cpu_axi_port_aw_hs_o, _MBOX_PORT))
            self.mbox_wr["w"] += bool(self.rd(top.km_cpu_axi_port_w_hs_o, _MBOX_PORT))

    def _irq_agg(self) -> int:
        """The KM mailbox line of the SEP interrupt aggregator."""
        vec = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << KM_MBOX_IRQ_AGG)
        return (vec >> KM_MBOX_IRQ_AGG) & 1

    async def _agg_after(self, enable: int) -> int:
        """Write SEP_IRQ_ENABLE, read it back, return the aggregator line."""
        await self._sep_wr(KM_MBOX_IRQ_ENABLE, enable)
        if await self._sep_rd(KM_MBOX_IRQ_ENABLE) != enable:
            raise AssertionError(f"SEP_IRQ_ENABLE did not read back {_h(enable)}")
        return self._irq_agg()

    def _word(self, i: int, *, allow_unknown: bool = False) -> int:
        mask = m.WORD << (32 * i)
        v = self.rd(cocotb.top.km_sram_probe_o, mask, allow_unknown=allow_unknown)
        return (v >> (32 * i)) & m.WORD

    def _report(self, n: int) -> list[int]:
        """Report words R0..R(n-1); an unknown bit raises."""
        if n > m.N_R:
            raise ValueError(f"report of {n} words exceeds {m.N_R}")
        mask = ((1 << (32 * n)) - 1) << (32 * m.W_R)
        v = self.rd(cocotb.top.km_sram_probe_o, mask) >> (32 * m.W_R)
        return [(v >> (32 * i)) & m.WORD for i in range(n)]

    async def _wait(self, phases: tuple[int, ...], what: str, bound: int = _PHASE_BOUND) -> int:
        """Wait for the next publish of the image; it must be one of ``phases``."""
        want = (self.seq + 1) & 0xFF
        waited = 0
        last = None
        while waited <= bound:
            st = m.state_of(self._word(m.W_STATE, allow_unknown=True))
            last = st
            if st is not None:
                if st[1] == m.PH_ERROR:
                    raise AssertionError(
                        f"IMG-MBOX-KM stopped at {what}: {m.err_text(self._word(m.W_AUX))}"
                    )
                if st[0] == want:
                    if st[1] not in phases:
                        raise AssertionError(
                            f"IMG-MBOX-KM published {m.PHASE_NAMES.get(st[1], hex(st[1]))} "
                            f"while the host waited for {what}"
                        )
                    self.seq = want
                    self._bus(st[1])
                    return st[1]
            await ClockCycles(cocotb.top.clk_i, _POLL_CYCLES)
            waited += _POLL_CYCLES
        raise AssertionError(f"IMG-MBOX-KM did not reach {what} in {bound} clocks (state {last})")

    async def _wait_sep_reset_n(self) -> None:
        for _ in range(_SEP_RESET_BOUND):
            await RisingEdge(cocotb.top.clk_i)
            if self.rd(cocotb.top.dbg_sep_reset_n_o, allow_unknown=True):
                return
        raise AssertionError(f"dbg_sep_reset_n_o did not read 1 within {_SEP_RESET_BOUND} clocks")

    def _bus(self, phase: int) -> None:
        """KMCSR IRQ_STATUS at the publish: no error response on a legal access.

        AXI_DECERR is never expected. AXI_SLVERR is the graded response of the
        error passes and reads 0 at every other publish (the image clears it
        before the flush cells).
        """
        bus = self._word(m.W_BUS)
        allowed = m.CSR_SLVERR if phase == m.PH_ERR else 0
        self.bus_seen += 1
        if bus & (m.CSR_SLVERR | m.CSR_DECERR) & ~allowed:
            self.bus_bad.append(f"{m.PHASE_NAMES.get(phase, hex(phase))}:{_h(bus)}")

    def _rsvd(self, name: str, value: int, fields: int) -> None:
        self.rsvd[name] = (self.rsvd.get(name, (0, fields))[0] | (value & ~fields & m.WORD), fields)

    def _ctrl(self, name: str, seen: bool, **fields) -> bool:
        ok = self.chk.ctrl(name, seen, **fields)
        self.controls[name] = self.controls.get(name, True) and ok
        return ok

    # --- scenario ------------------------------------------------------------

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        self.plan = kip.plan(TEST, seed)
        self.hd = m.host_draws(SepSeededRng(seed ^ m.HOST_STREAM))
        self.od = m.ovr_draws(SepSeededRng(seed ^ m.OVR_STREAM))
        self._log_draws()
        self.chk = SepChkLog(self, TEST, seed)
        self.seq = 0
        self.rsvd: dict[str, tuple[int, int]] = {}
        self.controls: dict[str, bool] = {}
        self.mb = m.Mailbox()
        self.bus_seen = 0
        self.bus_bad: list[str] = []
        self.flushed_irq_done = False
        self.sticky_pre = 0
        self.mbox_wr = {"aw": 0, "w": 0}
        self.mbox_wr_at_sync = dict(self.mbox_wr)
        self._check_image(seed)

        # Step 1: no_cpu bring-up with fuse sense skipped, KM release.
        close_graded_window(self.logger)
        await self.bring_up_no_cpu()
        await self._wait_sep_reset_n()
        self.swrst = SepSwReset(self)
        await self.swrst.release("km")
        mbox_counter = cocotb.start_soon(self._count_mbox_writes())

        await self._step_reset()
        open_graded_window(TEST, self.logger)
        await self._step_out()
        await self._step_in()
        self._grade_reset()
        await self._step_ovr()
        await self._step_err()
        await self._step_flush()
        await self._step_race()
        await self._step_irq()
        mbox_counter.cancel()
        close_graded_window(self.logger)
        await self._step_end()
        self._ready_tap()
        self._grade_nonvac()
        self.chk.finish()

    def _log_draws(self) -> None:
        p = self.plan
        log = self.logger.info
        log("DRAW n=%d m=%d", p.n_drawn, p.m_drawn)
        log("DRAW err_first udf=%d ovf=%d", p.err_first[0], p.err_first[1])
        log("DRAW flush_order=%s flush_one km=%d sep=%d", p.flush_order, *p.flush_one_fifo)
        log("DRAW irq_enable_s=0x%02x src_order=%s", p.irq_enable_s, p.src_order)
        for k, words in enumerate(p.out_pass):
            log("DRAW out_pass%d=%s", k, [_h(w) for w in words])
        for k, words in enumerate(p.in_pass):
            log("DRAW in_pass%d=%s", k, [_h(w) for w in words])
        log("DRAW out_overflow=%s", [_h(w) for w in p.out_overflow])
        for c in range(len(p.out_flush)):
            log(
                "DRAW flush_cell%d out=%s in=%s",
                c,
                [_h(w) for w in p.out_flush[c]],
                [_h(w) for w in p.in_flush[c]],
            )
        for r, words in enumerate(p.out_irq):
            log("DRAW out_irq%d=%s", r, [_h(w) for w in words])
        log(
            "DRAW extra_in=%s irq_in=%s",
            [_h(w) for w in self.hd.extra],
            [_h(w) for w in self.hd.irq_in],
        )
        log(
            "DRAW ovr_fill=%s ovr_overflow=%s",
            [_h(w) for w in self.od.fill],
            [_h(w) for w in self.od.overflow],
        )

    def _check_image(self, seed: int) -> None:
        """The image layout matches the host, and the staged image holds this seed's block."""
        template = m.TEMPLATE.read_text(encoding="ascii")
        bad = m.check_image(template)
        if bad:
            raise AssertionError("IMG-MBOX-KM layout differs from the host: " + "; ".join(bad))
        want = kip.staged_text(m.TEMPLATE, TEST, seed)
        staged = Path.cwd() / m.STAGED_NAME
        if not staged.is_file():
            raise AssertionError(f"{staged} is missing: the prestage did not stage the block")
        got = staged.read_text(encoding="ascii")
        if got != want:
            raise AssertionError(f"{staged} does not hold the parameter block of seed {seed}")
        self.logger.info(
            "LOG KM-IMG-PARAM item=%s seed=%d template_sha256=%s staged_sha256=%s",
            TEST,
            seed,
            kip.identity(template),
            kip.identity(got),
        )

    # Step 2.
    async def _step_reset(self) -> None:
        await self._wait((m.PH_RST,), "the reset phase", _BOOT_BOUND)
        r = self._report(8)
        want = (m.check_word(TEST, self.random_seed()), self.plan.n_drawn, self.plan.m_drawn)
        if (r[5], r[6], r[7]) != want:
            raise AssertionError(
                f"IMG-MBOX-KM read block check={_h(r[5])} n={r[6]} m={r[7]}, plan has "
                f"check={_h(want[0])} n={want[1]} m={want[2]}"
            )
        self.rst = r[:5]
        self.chk.info("KMBOX-RST-LEVEL", level_logged=f"0x{r[4] & m.IRQ_LEVEL:x}")
        self._rsvd("KM_STATUS", r[0], m.ST_FIELDS)
        self._rsvd("KM_CTRL", r[1], m.CTRL_FIELDS)
        self._rsvd("KM_IRQ_ENABLE", r[2], m.EN_FIELDS)
        self._rsvd("KM_WRITE_SEPARATOR", r[3], m.WSEP_FIELDS)
        self._rsvd("KM_IRQ_STATUS", r[4], m.IRQ_FIELDS)
        await self._sync()

    def _grade_reset(self) -> None:
        st, ctrl, en, wsep, irq = self.rst
        push = self.lv_push & m.IRQ_LEVEL
        drain = self.lv_drain & m.IRQ_LEVEL
        self._ctrl("KMBOX-RST-LEVEL-MOVES", push != drain, push=f"0x{push:x}", drain=f"0x{drain:x}")
        ok = (
            (st & m.ST_FIELDS) == m.ST_RESET
            and (ctrl & m.CTRL_FIELDS) == m.CTRL_RESET
            and (en & m.EN_FIELDS) == m.EN_RESET
            and (wsep & m.WSEP_FIELDS) == m.WSEP_RESET
            and (irq & m.IRQ_STICKY) == 0
            and push == m.IRQ_LEVEL
            and drain == m.IRQ_SRC[1]
        )
        self.chk.ok(
            "KMBOX-RST",
            ok,
            km_status=_h(st & m.ST_FIELDS),
            want_status=_h(m.ST_RESET),
            km_ctrl=f"0x{ctrl & m.CTRL_FIELDS:x}",
            km_irq_enable=f"0x{en & m.EN_FIELDS:x}",
            km_write_separator=f"0x{wsep & m.WSEP_FIELDS:x}",
            sticky_irq=f"0x{irq & m.IRQ_STICKY:x}",
            level_logged=f"0x{irq & m.IRQ_LEVEL:x}",
            level_after_push=f"0x{push:x}",
            level_after_drain=f"0x{drain:x}",
        )

    # Step 3.
    async def _step_out(self) -> None:
        p = self.plan
        for k, n in enumerate((*m.OUT_COUNTS, p.n_drawn)):
            words = p.out_pass[k][:n]
            await self._wait((m.PH_OUT,), f"outbound pass {k}")
            r = self._report(5)
            if (r[0], r[1]) != (k, n):
                raise AssertionError(f"IMG-MBOX-KM outbound pass {r[0]} n={r[1]}, host {k} n={n}")
            for i, w in enumerate(words):
                self.mb.outb.push(w, sep=i == n - 1)
            if k == 0:
                avail = [self._irq_agg(), await self._agg_after(1 << KM_IRQ_EN_OUTBOUND_DATA_AVAIL)]
            got, seps = [], []
            for _ in range(n):
                got.append(await self._sep_rd(KM_MBOX_READ_DATA))
                seps.append(m.fld(await self._sep_rd(KM_MBOX_STATUS), m.S_OUT_SEP))
            final = await self._sep_rd(KM_MBOX_STATUS)
            if k == 0:
                avail += [self._irq_agg(), await self._agg_after(0)]
                self.chk.ok(
                    "KMBOX-SEP-IRQ",
                    avail == [0, 1, 0, 0],
                    source="outbound_read_data_avail",
                    words=n,
                    line_disabled=avail[0],
                    line_enabled=avail[1],
                    line_drained=avail[2],
                    line_after_disable=avail[3],
                )
            model = [self.mb.outb.pop() for _ in range(n)]
            equal = sum(1 for a, b in zip(got, model) if a == b)
            depth = m.fld(r[4], m.ST_OUT_DEPTH)
            full = m.fld(r[4], m.ST_OUT_FULL)
            empty = m.fld(r[4], m.ST_OUT_EMPTY)
            set_reads = [m.fld(r[2], m.WSEP_SET), m.fld(r[3], m.WSEP_SET)]
            empty_after = m.fld(final, m.S_OUT_EMPTY) == 1 and m.sep_depths(final)[0] == 0
            ok = (
                depth == n
                and empty == 0
                and full == int(n == m.DEPTH)
                and set_reads == [1, 0]
                and empty_after
            )
            self.chk.ok(
                "KMBOX-OUT",
                ok,
                n=n,
                words_equal=equal,
                words_control=1,
                depth=depth,
                full=full,
                empty=empty,
                set_reads=set_reads,
                empty_after=empty_after,
                control_sep_flag_last=seps[-1],
                control_sep_flags_before_last=sum(seps[:-1]),
            )
            self._rsvd("KM_WRITE_SEPARATOR", r[2] | r[3], m.WSEP_FIELDS)
            self._rsvd("KM_STATUS", r[4], m.ST_FIELDS)
            await self._sync()

    # Step 4.
    async def _step_in(self) -> None:
        p = self.plan
        for k, cnt in enumerate((*m.IN_COUNTS, p.m_drawn)):
            words = p.in_pass[k][:cnt]
            await self._wait((m.PH_IN_READY,), f"inbound pass {k} ready")
            for i, w in enumerate(words):
                if i == cnt - 1:
                    await self._sep_wr(KM_MBOX_WRITE_SEPARATOR, 1)
                await self._sep_wr(KM_MBOX_WRITE_DATA, w)
                self.mb.inb.push(w, sep=i == cnt - 1)
            await self._wait((m.PH_IN_MID,), f"inbound pass {k} words read")
            extra = self.hd.extra[k]
            await self._sep_wr(KM_MBOX_WRITE_DATA, extra)
            await self._wait((m.PH_IN,), f"inbound pass {k} extra word read")
            r = self._report(7 + 2 * cnt)
            if (r[0], r[1]) != (k, cnt):
                raise AssertionError(f"IMG-MBOX-KM inbound pass {r[0]} m={r[1]}, host {k} m={cnt}")
            data = [r[5 + 2 * i] for i in range(cnt)]
            sts = [r[6 + 2 * i] for i in range(cnt)]
            model = [self.mb.inb.pop() for _ in range(cnt)]
            self.mb.inb.push(extra)
            model_extra = self.mb.inb.pop()
            equal = sum(1 for a, b in zip(data, model) if a == b)
            seps = [m.fld(s, m.ST_IN_SEP) for s in sts]
            ext_data, ext_st = r[5 + 2 * cnt], r[6 + 2 * cnt]
            not_sticky = m.fld(ext_st, m.ST_IN_SEP) == 0
            depth = m.fld(r[2], m.ST_IN_DEPTH)
            full = m.fld(r[2], m.ST_IN_FULL)
            empty = m.fld(r[2], m.ST_IN_EMPTY)
            ok = (
                depth == cnt
                and empty == 0
                and full == int(cnt == m.DEPTH)
                and seps == [0] * (cnt - 1) + [1]
                and not_sticky
            )
            self.chk.ok(
                "KMBOX-IN",
                ok,
                m=cnt,
                words_equal=equal,
                words_control=1,
                extra_equal=ext_data == model_extra,
                depth=depth,
                full=full,
                empty=empty,
                inbound_sep=seps[-1],
                sep_before_last=sum(seps[:-1]),
                not_sticky=not_sticky,
            )
            for s in (r[2], *sts, ext_st):
                self._rsvd("KM_STATUS", s, m.ST_FIELDS)
            if k == 0:
                self.lv_push, self.lv_drain = r[3], r[4]
                self._rsvd("KM_IRQ_STATUS", r[3] | r[4], m.IRQ_FIELDS)
            await self._sync()

    # Step 5: inbound overrun, drained by the KM.
    async def _step_ovr(self) -> None:
        od = self.od
        self.chk.info(
            "KMBOX-OVR-DRAW",
            fill_digest=word_digest(od.fill),
            overflow_a=_h(od.overflow[0]),
            overflow_b=_h(od.overflow[1]),
        )
        await self._wait((m.PH_OVR_READY,), "the overrun phase")
        r0 = self._report(1)[0]
        for w in self.plan.out_overflow[: m.DEPTH]:
            self.mb.outb.push(w)
        self._ctrl(
            "KMBOX-OVR-PRE",
            m.fld(r0, m.ST_OUT_FULL) == 1
            and m.fld(r0, m.ST_IN_EMPTY) == 1
            and m.km_depths(r0) == (m.DEPTH, 0),
            km_status=_h(r0),
        )
        for w in od.fill:
            await self._sep_wr(KM_MBOX_WRITE_DATA, w)
            self.mb.inb.push(w)
        s_full = await self._sep_rd(KM_MBOX_STATUS)
        self._ctrl(
            "KMBOX-OVR-FULL",
            m.fld(s_full, m.S_IN_FULL) == 1 and m.sep_depths(s_full)[1] == m.DEPTH,
            sep_status=_h(s_full),
        )
        keep = await self._sep_rd(KM_MBOX_CTRL) & m.S_CTRL_FIELDS & ~m.S_CTRL_FLUSH
        markers = []
        mid: list[int] = []
        for mode, bit, word in (("slverr", 0, od.overflow[0]), ("okay", 1, od.overflow[1])):
            await self._sep_wr(
                KM_MBOX_CTRL, (keep & ~m.S_CTRL_IN_OVF_RESP) | (bit * m.S_CTRL_IN_OVF_RESP)
            )
            ctrl_rb = await self._sep_rd(KM_MBOX_CTRL)
            want = RESP_OKAY if bit else RESP_SLVERR
            resp = await self._sep_wr_resp(KM_MBOX_WRITE_DATA, word, expect_error=not bit)
            if self.mb.inb.push(word):
                raise AssertionError("FIFO model accepted a word into a full FIFO")
            self._ctrl(
                "KMBOX-OVR-RESP",
                resp == want and m.fld(ctrl_rb, m.S_CTRL_IN_OVF_RESP) == bit,
                mode=mode,
                resp=resp,
                want_resp=want,
                sep_ctrl=_h(ctrl_rb),
            )
            if bit:
                await self._sep_wr(KM_MBOX_CTRL, keep)
                ctrl_restored = await self._sep_rd(KM_MBOX_CTRL)
            # The marker read frees one outbound slot; the image pops nothing before it.
            markers.append((await self._sep_rd(KM_MBOX_READ_DATA), self.mb.outb.pop()))
            if not bit:
                await self._wait((m.PH_OVR_MID,), "the first overrun status")
                mid = self._report(4)[1:4]
                self.mb.outb.push(self.plan.out_overflow[0])
                self._ctrl(
                    "KMBOX-OVR-MID",
                    m.fld(mid[2], m.ST_OUT_FULL) == 1 and m.km_depths(mid[2]) == (m.DEPTH, m.DEPTH),
                    km_status=_h(mid[2]),
                )
        await self._wait((m.PH_OVR,), "the overrun drain")
        r = self._report(m.OVR_WORDS)
        pops = [r[5 + 2 * i] for i in range(m.DEPTH)]
        sts = [r[6 + 2 * i] for i in range(m.DEPTH)]
        model = [self.mb.inb.pop() for _ in range(m.DEPTH)]
        self._ctrl("KMBOX-OVR-HEAD", pops[0] == model[0], pop=_h(pops[0]), fill_word=_h(model[0]))
        depth_before = m.km_depths(r[4])[1]
        depths = [m.km_depths(s)[1] for s in sts]
        absent = [int(w not in pops) for w in od.overflow]
        empty_after = m.fld(sts[-1], m.ST_IN_EMPTY)
        mismatch = [i for i, (a, b) in enumerate(zip(pops, model)) if a != b]
        self.chk.ok(
            "KMBOX-OVR-DRAIN",
            pops == model
            and absent == [1, 1]
            and depth_before == m.DEPTH
            and depths == list(range(m.DEPTH - 1, -1, -1))
            and empty_after == 1,
            words_equal=m.DEPTH - len(mismatch),
            words=m.DEPTH,
            mismatch_at=mismatch,
            pop_digest=word_digest(pops),
            fill_digest=word_digest(model),
            overflow_absent=absent,
            depth_before=depth_before,
            depths=depths,
            empty_after=empty_after,
        )
        status = (r[0], *mid, r[4], *sts, r[37])
        ovf = [int(bool(s & m.ST_IN_OVF)) for s in status]
        through = ovf[5:-1]
        self.chk.ok(
            "KMBOX-OVR-STS",
            ovf[:5] == [0, 1, 0, 0, 1] and all(through) and ovf[-1] == 0,
            before=ovf[0],
            after_slverr=ovf[1],
            after_mid_w1c=ovf[2],
            after_refill=ovf[3],
            after_okay=ovf[4],
            set_through_pops=sum(through),
            pops=m.DEPTH,
            after_w1c=ovf[-1],
        )
        for s in status:
            self._rsvd("KM_STATUS", s, m.ST_FIELDS)

        s_st = await self._sep_rd(KM_MBOX_STATUS)
        s_irq = await self._sep_rd(KM_MBOX_IRQ_STATUS)
        await self._sep_wr(KM_MBOX_STATUS, m.S_IN_OVF)
        await self._sep_wr(KM_MBOX_IRQ_STATUS, m.S_IRQ_IN_OVF)
        s_st_clr = await self._sep_rd(KM_MBOX_STATUS)
        s_irq_clr = await self._sep_rd(KM_MBOX_IRQ_STATUS)
        self.chk.info(
            "KMBOX-OVR-SEP",
            status_ovf=m.fld(s_st, m.S_IN_OVF),
            irq_ovf=m.fld(s_irq, m.S_IRQ_IN_OVF),
            status_ovf_after_w1c=m.fld(s_st_clr, m.S_IN_OVF),
            irq_ovf_after_w1c=m.fld(s_irq_clr, m.S_IRQ_IN_OVF),
            sep_ctrl_restored=_h(ctrl_restored),
            sep_ctrl_kept=_h(keep),
        )
        got = [await self._sep_rd(KM_MBOX_READ_DATA) for _ in range(m.DEPTH - 1)]
        out_model = [self.mb.outb.pop() for _ in range(m.DEPTH - 1)]
        s_end = await self._sep_rd(KM_MBOX_STATUS)
        self.chk.info(
            "KMBOX-OVR-OUTDRAIN",
            marker_equal=all(a == b for a, b in markers),
            words_equal=sum(1 for a, b in zip(got, out_model) if a == b),
            words=m.DEPTH - 1,
            out_empty_after=m.fld(s_end, m.S_OUT_EMPTY),
        )
        self.sticky_pre = await self._sep_rd(KM_MBOX_STATUS)
        await self._sync()

    # Steps 6 to 8.
    async def _step_err(self) -> None:
        p = self.plan
        for idx in range(4):
            ovf = idx >= 2
            cond = "ovf" if ovf else "udf"
            first = p.err_first[1 if ovf else 0]
            resp = first if idx % 2 == 0 else 1 - first
            st_bit, irq_bit = (m.ST_OUT_OVF, m.IRQ_OUT_OVF) if ovf else (m.ST_IN_UDF, m.IRQ_IN_UDF)
            ctrl_val = resp * (m.CTRL_OVF_RESP if ovf else m.CTRL_UDF_RESP)
            await self._wait((m.PH_ERR,), f"error pass {idx}")
            r = self._report(19)
            if (r[0], r[1], r[2]) != (idx, int(ovf), resp):
                raise AssertionError(
                    f"IMG-MBOX-KM error pass {r[:3]}, host {[idx, int(ovf), resp]}"
                )
            aw = self.mbox_wr["aw"] - self.mbox_wr_at_sync["aw"]
            w = self.mbox_wr["w"] - self.mbox_wr_at_sync["w"]
            self._ctrl(
                "KMBOX-ERR-WRITES",
                aw == _ERR_MBOX_WRITES[cond] and w == _ERR_MBOX_WRITES[cond],
                condition=cond,
                resp=resp,
                writes=_ERR_MBOX_WRITES[cond],
                aw_hs=aw,
                w_hs=w,
            )
            self._ctrl(
                "KMBOX-ERR-PRE",
                not (r[4] & st_bit) and not (r[5] & irq_bit) and not (r[6] & m.CSR_SLVERR),
                condition=cond,
                resp=resp,
                km_status=_h(r[4]),
                km_irq_status=_h(r[5]),
                irq_status=_h(r[6]),
            )
            self._ctrl(
                "KMBOX-ERR-CTRL",
                (r[3] & m.CTRL_FIELDS) == ctrl_val,
                condition=cond,
                km_ctrl=_h(r[3]),
            )
            if ovf:
                self._ctrl(
                    "KMBOX-ERR-FULL",
                    m.fld(r[7], m.ST_OUT_FULL) == 1 and m.km_depths(r[7])[0] == m.DEPTH,
                    km_status=_h(r[7]),
                )
                for w in p.out_overflow[: m.DEPTH]:
                    self.mb.outb.push(w)
                for w in p.out_overflow[m.DEPTH :]:
                    if self.mb.outb.push(w):
                        raise AssertionError("FIFO model accepted a word into a full FIFO")
                s0 = await self._sep_rd(KM_MBOX_STATUS)
                got = [await self._sep_rd(KM_MBOX_READ_DATA) for _ in range(m.DEPTH)]
                s1 = await self._sep_rd(KM_MBOX_STATUS)
                model = [self.mb.outb.pop() for _ in range(m.DEPTH)]
                kept_words = sum(1 for a, b in zip(got, model) if a == b)
                queue_ok = (
                    m.km_depths(r[9])[0] == m.DEPTH
                    and m.sep_depths(s0)[0] == m.DEPTH
                    and kept_words == m.DEPTH
                    and m.fld(s1, m.S_OUT_EMPTY) == 1
                    and m.sep_depths(s1)[0] == 0
                )
                queue = kept_words
            else:
                if self.mb.inb.pop() is not None:
                    raise AssertionError("FIFO model holds an inbound word before the underflow")
                queue_ok = m.km_depths(r[9])[1] == 0 and m.fld(r[9], m.ST_IN_EMPTY) == 1
                queue = m.km_depths(r[9])[1]
                self.chk.info(
                    "KMBOX-UDF-DATA", resp=resp, first_read=_h(r[7]), second_read=_h(r[14])
                )
            sticky = [int(bool(r[9] & st_bit)), int(bool(r[10] & irq_bit))]
            slverr = int(bool(r[8] & m.CSR_SLVERR))
            pre_clear = [int(bool(r[11] & irq_bit)), int(bool(r[16] & st_bit))]
            zero_keeps = bool(r[10] & irq_bit) and bool(r[11] & irq_bit)
            w1c = bool(pre_clear[0]) and not (r[12] & irq_bit)
            st_clear = bool(pre_clear[1]) and not (r[17] & st_bit)
            ok = (
                sticky == [1, 1]
                and slverr == int(resp == 0)
                and queue_ok
                and zero_keeps
                and w1c
                and st_clear
            )
            self.chk.ok(
                "KMBOX-ERR",
                ok,
                condition=cond,
                resp=resp,
                sticky=sticky,
                slverr=slverr,
                queue_kept=queue,
                zero_keeps=zero_keeps,
                w1c_clears=w1c,
                km_status_clear=st_clear,
                pre_clear_reads=pre_clear,
            )
            st_before_irq_clear = int(bool(r[9] & st_bit))
            st_after_irq_clear = int(bool(r[13] & st_bit))
            self._ctrl(
                "KMBOX-COUPLING-PRE",
                bool(st_before_irq_clear) and w1c,
                condition=cond,
                km_status_before_irq_clear=st_before_irq_clear,
                irq_w1c_clears=w1c,
            )
            self.chk.ok(
                "KMBOX-COUPLING",
                st_before_irq_clear == 1 and w1c and st_after_irq_clear == 1,
                condition=cond,
                km_status_before_irq_clear=st_before_irq_clear,
                irq_w1c_clears=w1c,
                km_status_after_irq_clear=st_after_irq_clear,
            )
            self.chk.info(
                "KMBOX-COUPLING",
                condition=cond,
                km_irq_after_status_clear=int(bool(r[18] & irq_bit)),
                slverr_second=int(bool(r[15] & m.CSR_SLVERR)),
            )
            await self._sep_sticky(cond, m.S_OUT_OVF if ovf else m.S_IN_UDF, resp)
            for i in (4, 9, 13, 16, 17):
                self._rsvd("KM_STATUS", r[i], m.ST_FIELDS)
            for i in (5, 10, 11, 12, 18):
                self._rsvd("KM_IRQ_STATUS", r[i], m.IRQ_FIELDS)
            self._rsvd("KM_CTRL", r[3], m.CTRL_FIELDS)
            self.sticky_pre = await self._sep_rd(KM_MBOX_STATUS)
            await self._sync()

    async def _sep_sticky(self, cond: str, bit: int, resp: int) -> None:
        """SEP_STATUS copy of the KM-side error: set, kept by a write of 0, cleared by 1.

        ``km_mailbox_sep.rdl`` SEP_STATUS inbound_underflow / outbound_overflow:
        "Sticky, write 1 to clear". The KM-side read of the empty inbound FIFO or
        write to the full outbound FIFO is the only access that can set them.
        """
        reads = [await self._sep_rd(KM_MBOX_STATUS)]
        for wv in (0, bit):
            await self._sep_wr(KM_MBOX_STATUS, wv)
            reads.append(await self._sep_rd(KM_MBOX_STATUS))
        bits = [int(bool(v & bit)) for v in reads]
        pre = int(bool(self.sticky_pre & bit))
        self._ctrl("KMBOX-SEP-STICKY-PRE", pre == 0, condition=cond, before_access=pre)
        self.chk.ok(
            "KMBOX-SEP-STICKY",
            bits == [1, 1, 0],
            condition=cond,
            resp=resp,
            after_access=bits[0],
            after_write_0=bits[1],
            after_write_1=bits[2],
            sep_status=_h(reads[0]),
        )

    # Step 9.
    def _cell_fill(self, cell: int) -> tuple[int, int]:
        """(outbound filled, inbound filled) of a flush cell."""
        kind = m.CELL_FILL[cell]
        if kind == 0:
            return 0, 0
        if kind == 2:
            return 1, 1
        which = self.plan.flush_one_fifo[0 if m.CELL_INIT[cell] == "km" else 1]
        return (0, 1) if which else (1, 0)

    async def _step_flush(self) -> None:
        p = self.plan
        fill_names = {(0, 0): "empty", (1, 0): "out", (0, 1): "in", (1, 1): "both"}
        for pos in range(kip.MboxPlan.FLUSH_CELLS):
            cell = p.flush_order[pos]
            init = m.CELL_INIT[cell]
            out_fill, in_fill = self._cell_fill(cell)
            await self._wait((m.PH_FL_FILLED,), f"flush cell {cell} filled")
            if out_fill:
                for w in p.out_flush[cell]:
                    self.mb.outb.push(w)
            if init == "km":
                await self._sep_wr(KM_MBOX_IRQ_STATUS, m.S_FLUSHED_BY_KM)
                peer_pre = await self._sep_rd(KM_MBOX_IRQ_STATUS)
                irq_leg = not self.flushed_irq_done
                if irq_leg:
                    line = [await self._agg_after(1 << KM_IRQ_EN_FLUSHED_BY_KM)]
                if in_fill:
                    for w in p.in_flush[cell]:
                        await self._sep_wr(KM_MBOX_WRITE_DATA, w)
                        self.mb.inb.push(w)
                sep_pre = await self._sep_rd(KM_MBOX_STATUS)
                await self._sync()
                await self._wait((m.PH_FL_DONE,), f"flush cell {cell} done")
                r = self._report(13)
                self.mb.flush()
                sep_post = await self._sep_rd(KM_MBOX_STATUS)
                peer = []
                for wv in (None, 0, m.S_FLUSHED_BY_KM):
                    if wv is not None:
                        await self._sep_wr(KM_MBOX_IRQ_STATUS, wv)
                    peer.append(
                        int(bool(await self._sep_rd(KM_MBOX_IRQ_STATUS) & m.S_FLUSHED_BY_KM))
                    )
                    if irq_leg:
                        line.append(self._irq_agg())
                if irq_leg:
                    await self._agg_after(0)
                    self.flushed_irq_done = True
                    self._ctrl("KMBOX-SEP-IRQ-PEER", peer == [1, 1, 0], cell=cell, peer=peer)
                    self.chk.ok(
                        "KMBOX-SEP-IRQ",
                        line == [0, 1, 1, 0],
                        source="flushed_by_km",
                        cell=cell,
                        line_before_flush=line[0],
                        line_flushed=line[1],
                        line_after_write_0=line[2],
                        line_after_w1c=line[3],
                    )
                peer_pre_bit = int(bool(peer_pre & m.S_FLUSHED_BY_KM))
                polls = None
                sep_ctrl_last = None
            else:
                if in_fill:
                    for w in p.in_flush[cell]:
                        await self._sep_wr(KM_MBOX_WRITE_DATA, w)
                        self.mb.inb.push(w)
                await self._sync()
                await self._wait((m.PH_FL_PRE,), f"flush cell {cell} pre-flush status")
                sep_pre = await self._sep_rd(KM_MBOX_STATUS)
                keep = await self._sep_rd(KM_MBOX_CTRL)
                await self._sep_wr(KM_MBOX_CTRL, (keep & m.S_CTRL_FIELDS) | m.S_CTRL_FLUSH)
                polls = 0
                sep_ctrl_last = m.S_CTRL_FLUSH
                while polls < _SEP_FLUSH_POLL and sep_ctrl_last & m.S_CTRL_FLUSH:
                    sep_ctrl_last = await self._sep_rd(KM_MBOX_CTRL)
                    polls += 1
                sep_post = await self._sep_rd(KM_MBOX_STATUS)
                self.mb.flush()
                await self._sync()
                await self._wait((m.PH_FL_DONE,), f"flush cell {cell} done")
                r = self._report(13)
                peer = [int(bool(r[i] & m.IRQ_FLUSHED)) for i in (8, 9, 10)]
                peer_pre_bit = int(bool(r[2] & m.IRQ_FLUSHED))
            if (r[0], r[1]) != (pos, cell):
                raise AssertionError(f"IMG-MBOX-KM flush cell {r[:2]}, host {[pos, cell]}")
            km_pre = list(m.km_depths(r[3]))
            sep_pre_d = list(m.sep_depths(sep_pre))
            # The sync word sits behind the inbound fill words when the KM reads
            # KM_STATUS, and also when the host reads SEP_STATUS before a SEP flush.
            fill = kip.MboxPlan.FLUSH_FILL
            sep_in = (fill + int(init == "sep")) * in_fill
            self._ctrl(
                "KMBOX-FLUSH-PRE",
                peer_pre_bit == 0
                and km_pre == [fill * out_fill, (fill + 1) * in_fill]
                and sep_pre_d == [fill * out_fill, sep_in],
                init=init,
                cell=cell,
                peer_pre=peer_pre_bit,
                km_depths=km_pre,
                sep_depths=sep_pre_d,
            )
            km_post = list(m.km_depths(r[7]))
            sep_post_d = list(m.sep_depths(sep_post))
            zero_keeps = bool(peer[0]) and bool(peer[1])
            w1c = bool(peer[1]) and not peer[2]
            fields = {
                "init": init,
                "fill": fill_names[(out_fill, in_fill)],
                "peer_flag": peer[0],
                "zero_keeps": zero_keeps,
                "w1c_clears": w1c,
            }
            if init == "km":
                flush_bit = int(bool(r[5] & m.CTRL_FLUSH))
                ok = (
                    km_post == [0, 0]
                    and m.fld(r[7], m.ST_OUT_EMPTY) == 1
                    and m.fld(r[7], m.ST_IN_EMPTY) == 1
                    and sep_post_d == [0, 0]
                    and flush_bit == 0
                    and peer[0] == 1
                    and zero_keeps
                    and w1c
                )
                fields.update(km_depths=km_post, sep_depths=sep_post_d, km_flush_bit=flush_bit)
                self.chk.info("KMBOX-FLUSH-TIME", init=init, cell=cell, km_ctrl_polls=r[6])
            else:
                poll_ok = not (sep_ctrl_last & m.S_CTRL_FLUSH)
                ok = (
                    km_post[0] == 0
                    and m.fld(r[7], m.ST_OUT_EMPTY) == 1
                    and sep_post_d[0] == 0
                    and m.fld(sep_post, m.S_OUT_EMPTY) == 1
                    and poll_ok
                    and peer[0] == 1
                    and zero_keeps
                    and w1c
                )
                fields.update(
                    km_out_depth=km_post[0],
                    sep_out_depth=sep_post_d[0],
                    control_km_in_depth=km_post[1],
                    control_sep_in_depth=sep_post_d[1],
                    sep_flush_cleared=int(poll_ok),
                    flushed_seen=r[11],
                )
                self.chk.info("KMBOX-FLUSH-TIME", init=init, cell=cell, sep_ctrl_polls=polls)
            self.chk.ok("KMBOX-FLUSH", ok, **fields)
            for i in (3, 7):
                self._rsvd("KM_STATUS", r[i], m.ST_FIELDS)
            if init == "km":
                self._rsvd("KM_CTRL", r[4] | r[5] | r[12], m.CTRL_FIELDS)
            else:
                self._rsvd("KM_IRQ_STATUS", r[2] | r[8] | r[9] | r[10], m.IRQ_FIELDS)
            await self._sync()

    # Flush race.
    async def _race_clock(self) -> None:
        """Clock count, and the clock of each new KM_WRITE_DATA adapter write."""
        dut = cocotb.top
        prev = None
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            self.clk += 1
            wa = self.rd(dut.km_axi_wr_addr_o)
            if wa == _KM_WRITE_DATA_A and prev != _KM_WRITE_DATA_A and self.wr_clk is None:
                self.wr_clk = self.clk
            prev = wa

    async def _race_attempt(self, k: int, x: int) -> tuple[str, dict]:
        """One attempt at search point ``x``: d = x, or host delay -x units below 0."""
        d = max(x, 0)
        host_wait = max(-x, 0) * _RACE_HOST_UNIT
        await self._wait((m.PH_RACE_READY,), f"race attempt {k} ready")
        if self._report(1)[0] != k:
            raise AssertionError(f"IMG-MBOX-KM race attempt {self._report(1)[0]}, host {k}")
        self.wr_clk = None
        stale = self.rd(cocotb.top.km_axi_wr_addr_o) == _KM_WRITE_DATA_A
        await self._sep_wr(KM_MBOX_WRITE_DATA, m.SYNC_WORD)
        await self._sep_wr(KM_MBOX_WRITE_DATA, d)
        for _ in range(_SEP_FLUSH_POLL):
            if m.sep_depths(await self._sep_rd(KM_MBOX_STATUS))[1] == 0:
                break
        else:
            raise AssertionError(f"race attempt {k}: the inbound FIFO did not drain")
        if host_wait:
            await ClockCycles(cocotb.top.clk_i, host_wait)
        keep = await self._sep_rd(KM_MBOX_CTRL)
        a = self.clk
        await self._sep_wr(KM_MBOX_CTRL, (keep & m.S_CTRL_FIELDS) | m.S_CTRL_FLUSH)
        b = self.clk
        last = m.S_CTRL_FLUSH
        for _ in range(_SEP_FLUSH_POLL):
            last = await self._sep_rd(KM_MBOX_CTRL)
            if not last & m.S_CTRL_FLUSH:
                break
        if last & m.S_CTRL_FLUSH:
            raise AssertionError(f"SEP_CTRL.flush did not read 0 in {_SEP_FLUSH_POLL} reads")
        await self._wait((m.PH_RACE_DONE,), f"race attempt {k} done")
        r = self._report(7)
        if (r[0], r[1]) != (k, d):
            raise AssertionError(f"IMG-MBOX-KM race attempt {r[:2]}, host {[k, d]}")
        drained = []
        st = await self._sep_rd(KM_MBOX_STATUS)
        while not m.fld(st, m.S_OUT_EMPTY) and len(drained) < m.DEPTH:
            drained.append(_h(await self._sep_rd(KM_MBOX_READ_DATA)))
            st = await self._sep_rd(KM_MBOX_STATUS)
        wr = None if stale else self.wr_clk
        if wr is None:
            where = "unseen"
        elif wr < a:
            where = "before"
        elif wr > b:
            where = "after"
        else:
            where = "inside"
        rec = {
            "attempt": k,
            "d": d,
            "host_wait": host_wait,
            "wr_clk": -1 if wr is None else wr - a,
            "flush_win": [0, b - a],
            "where": where,
            "km_status_after_write": _h(r[2]),
            "flushed_seen": r[3],
            "km_status_after_flush": _h(r[4]),
            "km_irq_before_clear": _h(r[5]),
            "km_irq_after_clear": _h(r[6]),
            "drained": drained,
        }
        self.chk.info("KMBOX-FLUSH-RACE", **rec)
        self._rsvd("KM_STATUS", r[2] | r[4], m.ST_FIELDS)
        self._rsvd("KM_IRQ_STATUS", r[5] | r[6], m.IRQ_FIELDS)
        await self._sync()
        return where, rec

    # Step 10.
    async def _step_race(self) -> None:
        """Attempts until the KM write lands inside the flush write, bisecting on x."""
        rng = SepSeededRng(self.random_seed() ^ _RACE_SALT)
        x = rng.randrange(0, 8)
        step = rng.randrange(16, 64)
        lo = hi = None
        recs = []
        hit = False
        self.clk = 0
        self.wr_clk = None
        task = cocotb.start_soon(self._race_clock())
        for k in range(_RACE_ATTEMPTS):
            where, rec = await self._race_attempt(k, x)
            recs.append(rec)
            if where == "inside":
                hit = rec["flushed_seen"] == 1
                break
            if where == "unseen":
                break
            if where == "before":
                lo = x
            else:
                hi = x
            if lo is not None and hi is not None:
                if hi - lo <= 1:
                    break
                x = (lo + hi) // 2
            else:
                x = lo + step if hi is None else hi - step
                step *= 2
                if abs(x) > _RACE_D_MAX:
                    break
        await self._wait((m.PH_RACE_READY,), "the end of the race phase")
        await self._sep_wr(KM_MBOX_WRITE_DATA, m.RACE_END_WORD)
        await self._sep_wr(KM_MBOX_WRITE_DATA, 0)
        task.cancel()
        ok = self.chk.ctrl(
            "KMBOX-FLUSH-RACE",
            hit,
            attempts=len(recs),
            wr_clk=[rec["wr_clk"] for rec in recs],
            flush_win=[rec["flush_win"] for rec in recs],
        )
        if ok:
            set_open_value_leg_pass("km_mbox_flush_race", self.logger)
            await ClockCycles(cocotb.top.clk_i, _LABEL_CLKS)
            set_open_value_leg_pass(None, self.logger)

    def _ready_tap(self) -> None:
        """KM CPU ready-mux counters at the end of the leaf."""
        dut = cocotb.top
        on, off = {}, {}
        for src in ("rom", "sram", "axi"):
            on[f"{src}_on"] = self.rd(getattr(dut, f"km_{src}_ready_on_target_count_o"))
            off[f"{src}_off"] = self.rd(getattr(dut, f"km_{src}_ready_off_target_count_o"))
        self.chk.ctrl("KM-READY-TAP", all(on.values()), **on)
        self.chk.info("KM-READY-OFFTGT", **off)

    # Steps 11 to 15.
    async def _step_irq(self) -> None:
        p = self.plan
        await self._wait((m.PH_IRQ_START,), "the interrupt phase")
        r = self._report(4)
        both = m.CTRL_OVF_RESP | m.CTRL_UDF_RESP
        self._ctrl("KMBOX-IRQ-RESP", (r[0] & m.CTRL_FIELDS) == both, km_ctrl=_h(r[0]))
        self._ctrl(
            "KMBOX-IRQ-START",
            (r[2] & m.CSR_IRQ_FIELDS) == 0 and (r[3] & m.CSR_EN_FIELDS) == 0,
            irq_status_before=_h(r[1]),
            irq_status=_h(r[2]),
            irq_enable=_h(r[3]),
        )
        await self._sync()
        runs = []
        for run in range(2):
            en5 = p.irq_enable_s if run == 0 else (~p.irq_enable_s) & 0x1F
            needs = [s for s in [*p.src_order, 4] if s in (0, 1, 4)]
            while True:
                ph = await self._wait((m.PH_IRQ_NEED, m.PH_IRQ_RUN), f"interrupt run {run}")
                if ph == m.PH_IRQ_RUN:
                    break
                aux = self._word(m.W_AUX)
                want = needs.pop(0) if needs else None
                if (aux >> 8, aux & 0xFF) != (run, want):
                    raise AssertionError(
                        f"IMG-MBOX-KM asked for run {aux >> 8} source {aux & 0xFF}, host expects "
                        f"run {run} source {want}"
                    )
                await self._raise(run, want)
            if needs:
                raise AssertionError(f"interrupt run {run} ended before sources {needs}")
            r = self._report(m.IRQ_RUN_CYCLE_BASE + m.N_CYCLES * m.CYCLE_WORDS)
            if (r[0], r[1]) != (run, en5):
                raise AssertionError(f"IMG-MBOX-KM interrupt run {r[:2]}, host {[run, en5]}")
            runs.append((run, en5, r))
            await self._sync()
        await self._wait((m.PH_IRQ_CTL,), "the KMCSR route control")
        c = self._report(8)
        bit3_ok = bool(c[2] & m.CSR_DRBG) and c[4] == 1
        self._ctrl(
            "KMBOX-IRQ-BIT3",
            bit3_ok,
            irq_status=_h(c[2]),
            bit3_count=c[4],
            bit4_count=c[3],
        )
        self.logger.info(
            "LOG KMBOX-IRQ-CTL irq_status_after_clear=%s irq_enable=%s km_irq_enable=%s",
            _h(c[5]),
            _h(c[6]),
            _h(c[7]),
        )
        await self._sync()
        live = {}
        for run, en5, r in runs:
            self._grade_run(run, en5, r, bit3_ok, live)
        self._ctrl(
            "KMBOX-IRQ-LIVE",
            len(live) == 5 and all(live.values()),
            sources=[int(live.get(s, False)) for s in range(5)],
        )

    async def _raise(self, run: int, src: int) -> None:
        """The host action that raises source ``src`` of interrupt run ``run``."""
        if src == 0:
            await self._sep_wr(KM_MBOX_WRITE_DATA, self.hd.irq_in[run])
        elif src == 1:
            word = await self._sep_rd(KM_MBOX_READ_DATA)
            self.logger.info(
                "LOG KMBOX-IRQ run=%d src1_word=%s plan=%s",
                run,
                _h(word),
                _h(self.plan.out_irq[run][0]),
            )
        else:
            keep = await self._sep_rd(KM_MBOX_CTRL)
            await self._sep_wr(KM_MBOX_CTRL, (keep & m.S_CTRL_FIELDS) | m.S_CTRL_FLUSH)
            last = m.S_CTRL_FLUSH
            for _ in range(_SEP_FLUSH_POLL):
                last = await self._sep_rd(KM_MBOX_CTRL)
                if not last & m.S_CTRL_FLUSH:
                    break
            if last & m.S_CTRL_FLUSH:
                raise AssertionError(f"SEP_CTRL.flush did not read 0 in {_SEP_FLUSH_POLL} reads")
            await self._sync()

    def _grade_run(self, run: int, en5: int, r: list[int], bit3_ok: bool, live: dict) -> None:
        en = m.en_value(en5)
        steps = m.run_steps(self.plan.src_order)
        self._ctrl(
            "KMBOX-IRQ-FULL",
            m.fld(r[7], m.ST_OUT_FULL) == 1 and m.km_depths(r[7])[0] == m.DEPTH,
            run=run,
            km_status=_h(r[7]),
        )
        bad = []
        rise = drop = 0
        quiet = True
        bit3_const = True
        irq_status = 0
        for c, (kind, src, exp) in enumerate(steps):
            base = m.IRQ_RUN_CYCLE_BASE + c * m.CYCLE_WORDS
            kirq, ken, irqst, d4, d3 = r[base : base + m.CYCLE_WORDS]
            line = m.enabled(exp, en)
            irq_status |= irqst & m.CSR_IRQ_FIELDS
            if d3 != 0:
                bit3_const = False
            if not line and d4 != 0:
                quiet = False
            if kind == "raise" and (en & m.EN_SRC[src]) and d4 == 1:
                rise += 1
                live[src] = True
            elif kind == "raise" and (en & m.EN_SRC[src]):
                live.setdefault(src, False)
            if kind == "clear" and not line and d4 == 0:
                drop += 1
            match = (
                (kirq & m.IRQ_FIELDS) == exp
                and (ken & m.EN_FIELDS) == en
                and (irqst & m.CSR_IRQ_FIELDS) == 0
                and d4 == int(line)
                and d3 == 0
            )
            if c == 0:
                self._ctrl("KMBOX-IRQ-IDLE", exp == 0 and d4 == 0, run=run, km_irq=_h(kirq), d4=d4)
            if not match:
                bad.append(
                    f"{kind}{'' if src < 0 else m.SRC_NAMES[src]}:km_irq={_h(kirq)},"
                    f"want={_h(exp)},en={_h(ken)},irq={_h(irqst)},d4={d4},line={int(line)},d3={d3}"
                )
            self._rsvd("KM_IRQ_STATUS", kirq, m.IRQ_FIELDS)
            self._rsvd("KM_IRQ_ENABLE", ken, m.EN_FIELDS)
        self.chk.ok(
            "KMBOX-IRQ",
            not bad and bit3_ok,
            en=f"0x{en5:02x}",
            run="S" if run == 0 else "notS",
            cycles=len(steps),
            enabled_rise=rise,
            disabled_quiet=quiet,
            drop_after_clear=drop,
            irq_status=f"0x{irq_status:03x}",
            ctrl_irq_set_bit3=bit3_ok,
            bit3_const_during_mbox=bit3_const,
            mismatches=len(bad),
        )
        for line in bad:
            self.logger.info("LOG KMBOX-IRQ-MISMATCH run=%d %s", run, line)
        self.logger.info(
            "LOG KMBOX-IRQ run=%d km_status_after_clear=%s km_irq_after_clear=%s src0_word=%s "
            "src0_plan=%s src3_data=%s",
            run,
            _h(r[2]),
            _h(r[3]),
            _h(r[4]),
            _h(self.hd.irq_in[run]),
            _h(r[5]),
        )

    # Step 16.
    async def _step_end(self) -> None:
        await self._wait((m.PH_END,), "the end of the script")
        r = self._report(16)
        self._grade_wstrb(r)
        st = await self._sep_rd(KM_MBOX_STATUS)
        drained = 0
        while not m.fld(st, m.S_OUT_EMPTY) and drained < m.DEPTH:
            await self._sep_rd(KM_MBOX_READ_DATA)
            drained += 1
            st = await self._sep_rd(KM_MBOX_STATUS)
        self.logger.info(
            "LOG KMBOX-DRAIN km_status=%s sep_status=%s outbound_drained=%d inbound_left=%d",
            _h(r[0]),
            _h(st),
            drained,
            m.sep_depths(st)[1],
        )
        for name, (bits, fields) in sorted(self.rsvd.items()):
            self.logger.info(
                "LOG rsvd reg=%s bits=%s mask=%s", name, _h(bits), _h(~fields & m.WORD)
            )

    def _grade_wstrb(self, r: list[int]) -> None:
        pre = r[0]
        self._ctrl(
            "KMBOX-WSTRB-PRE",
            m.fld(pre, m.ST_OUT_EMPTY) == 1
            and m.fld(pre, m.ST_OUT_DEPTH) == 0
            and (pre & m.ST_STICKY) == 0,
            km_status=_h(pre),
        )
        legs = []
        for i, strb in enumerate((0x1, 0x8, 0xC, 0x3)):
            settle, st, cleared = r[1 + 3 * i : 4 + 3 * i]
            legs.append(
                (strb, bool(settle & m.CSR_SLVERR), st == pre, not (cleared & m.CSR_SLVERR))
            )
        self.chk.ok(
            "KMBOX-WSTRB",
            all(slv and same and clr for _, slv, same, clr in legs),
            legs=[
                f"strb=0x{s:x}:slverr={int(v)}:status_same={int(e)}:clr={int(c)}"
                for s, v, e, c in legs
            ],
            km_status=_h(pre),
        )
        settle, st, cleared = r[13:16]
        self._ctrl(
            "KMBOX-WSTRB-PUSH",
            not (settle & m.CSR_SLVERR)
            and m.fld(st, m.ST_OUT_DEPTH) == 1
            and not (cleared & m.CSR_SLVERR),
            irq_status=_h(settle),
            km_status=_h(st),
        )

    def _grade_nonvac(self) -> None:
        self._ctrl(
            "KMBOX-BUS-CLEAN",
            self.bus_seen > 0 and not self.bus_bad,
            publishes=self.bus_seen,
            bad=self.bus_bad,
        )
        self.chk.ok(
            "NONVAC",
            bool(self.controls) and all(self.controls.values()),
            controls=len(self.controls),
            missing=sorted(k for k, v in self.controls.items() if not v),
        )
