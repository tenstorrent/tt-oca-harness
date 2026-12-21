# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Each inbound-filter entry admits only the traffic its rule allows; all other traffic is DECERR.

With the SEP inbound filter active (feat_ctrl.sep_debug=0, real PROD fuse), the
CPU-LSU master programs inbound FILTER_CONFIG allow-entries and the external SMN
master (m_axi, the only path through u_inbound_filter) proves per-entry rule
enforcement: an allowed address -> OKAY + exact CSR value; any other address ->
DECERR, never the value staged there (block-by-default); read_allowed and
write_allowed gate the matched read/write. The external master drives the
SEP-local address directly; u_inbound_global_to_local_addr_remap passes addresses
outside the global window unchanged.

Walks entries 0 and 7 x two address windows x {rw, read-only, write-only} at
src_id=0 (match-all), plus entry 0 / window 0 x {rw, r, w} at src_id=5 with a
matching AXI user and one src-mismatch cell. SepInboundFilterMatrixCfg is the
single source of truth. CHK-CELL reads each programmed entry back through the
CPU-LSU (FILTER_CONFIG under FILTER_RW_MASK, START_ADDR and END_ADDR under the
RDL storage mask at the granule write-back of ``hw/ip/axi_filter/doc/index.adoc``) and, on entry 7,
requires entry 0 still disabled, so the OKAY/DECERR split is tied to the
programmed entry and src_id. Stays at sep_debug=0 the whole time and proves
the per-entry allow-by-rule vs block-by-default policy, not the global
sep_debug skip gate (sep_lcc_uvm_inbound_filter_gating_test).

CTRL-FILTER-ACTIVE (bench precondition at bring-up): the FEAT_CTRL readback
equals ``feat_ctrl_expected`` for the PROD image, with SEC_DIS from
``lcc_security_disable_probe_o``, and SEP_DBG reads 0, so the inbound filter
is active. A mismatch fails the leaf before any check runs.

CHK-OWNERSHIP grades the CPU-vs-external asymmetry at the CSRs that
reposition the inbound remap or program a filter: inbound CFG, outbound
CFG[0], alias/AP/STEE remap bases, SEP_GLOBAL_BASE_ADDR, and
SEP_REGION_SIZE. CPU-LSU reads each register; the external master
completes DECERR on read and write; the denied write does not land.
SEP_REGION_SIZE is read-only (``sep_cpu_ctrl.rdl``, ``sw = r``), so it reads
its RDL reset value before and after the write.
This checks that the external master can neither read nor write the filter
and remap CSRs while they stay outside every allow window.
Firmware must not allow-list them; HW does not hard-block that SW hole,
so this test never opens one. SEP_GLOBAL_BASE_ADDR and SEP_REGION_SIZE
share the window-0 (SEP_SW_DEBUG) 4 KB page, so they also prove the
live window is START/END, not the page.

CHK-BURST-DENY / CHK-BURST-ALLOW and CHK-BURST-WRITE-DENY /
CHK-BURST-WRITE-ALLOW walk FILTER_CONFIG.allow_burst (bit 24) on both
traffic_filter instances (AR and AW). Every other access is a single
beat (AxLEN=0), so ``pass_burst = cfg_burst_en | (tx_len == 0)`` is
otherwise always true. Each deny cell is anti-vacuous: a single-beat
access of the same scratch window is OKAY, then a 2-beat INCR is DECERR
(and a denied write does not land). Each allow cell programs a window
that already spans two 4 KB pages so axi_filter_wrap.sv's same-page
widen does not fire; the checker asserts the programmed range.
CHK-BURST-TO-SINGLE watches the system-CSR AXI-Lite AR/AW after
``u_system_csr_a2l_1``: a denied AxLEN=1 produces zero Lite handshakes
(filter before the converter); an allowed AxLEN=1 produces two Lite
singles (fabric.adoc: axi_to_axi_lite splits bursts into individual
transactions). The scratch window is a register region, which takes single
beats only; later beats of a burst may be answered with errors
(``hw/sys/sep/doc/memory_map.adoc``, "Single-Beat Register Access"). So an
allowed burst is graded as not DECERR (the filter passed it), with the first
beat's data (read) or landed value (write) and the Lite split; its response
code is logged as OBS-BURST-REG-RESP and not graded.
CTRL-BURST-LITE-LIVE: the single-beat access of each deny cell
reaches the Lite port as one single at its address, so the watch is live
when the denied burst shows none. WRAP/FIXED/AxLEN>1 are
not walked. The denied 2-beat read also grades its R beats on the m_axi
pins: an error response still returns every beat of the burst with RLAST
on the last beat only, each beat with RID equal to the ARID (Arm IHI 0022
Issue L, AMBA AXI Protocol Specification, A3.1.2, A3.2.2 and A5.1.1; the
fabric is AXI4, ``hw/sys/sep/doc/fabric.adoc:20-23``), and the filter answers
DECERR on RRESP
(``hw/ip/axi_filter/doc/index.adoc``, "Blocked Transactions"). The ARID is
drawn from 1 to 62 (ARID 63 is the pre-sense read), so an RID that drops
to 0 fails.
CHK-SI-PRESENSE-READ runs last: after an ``rst_ni`` pulse, one external
read of SRAM word 0 with ARID 63 is sent while fuse sensing runs. While
``sep_reset_n`` is low the port is isolated: the read waits at the port with
ARVALID high and ARREADY low, and proceeds after the release
(``hw/sys/sep/doc/fabric.adoc``; ``doc/integrator/src/smu-sep.adoc``). The
check needs ARVALID high with ARREADY low for that ID on at least one clock
with ``dbg_sep_reset_n_o`` 0, no AR handshake of it while the reset is low, its
AR handshake with ``dbg_sep_reset_n_o`` 1, and then exactly one R beat with
RID 63, RLAST 1 and DECERR within 256 clocks of that handshake, since after
the release the filter answers every request with DECERR until firmware enables
an entry and the ``rst_ni`` pulse left none enabled. CTRL-SI-POSTRELEASE-READ
sends the same read with ARID 62 after the release window: it must get its R
beat, RID 62 and RLAST 1, within 256 clocks of its AR handshake, and DECERR.
So the window of the check is at least the time the released port takes to
answer that read.
CHK-PAGE-WIDEN / CHK-PAGE-BOUND / CHK-CONFIG-LOCK cover the same-page
allow_burst=1 window on entry 15. An 8-byte window inside the
dual-scratch page (0x1080_2000) is rewritten by axi_filter_wrap.sv to the
whole page, and traffic_filter.sv then compares only addr[ADDR_WIDTH-1:12].
CHK-PAGE-WIDEN proves the 4 KB page grant on the bus
(hw/ip/axi_filter/doc/index.adoc: START down, END up):
an external access to an address inside the granted page but outside the
programmed START..END is OKAY for read and write, with the exact staged
value.
CHK-PAGE-BOUND is the security contract: memory_map.adoc packs distinct
blocks of this aperture at the same 4 KB pitch (DMA CSR 0x1080_0000, WDT
0x1080_1000, dual scratch banks 0x1080_2000), so a page-crossing grant would
hand access to a neighbouring block. The boundary at 0x1080_2000 is proven
from both sides: a WDT register one page below is DECERR under the
scratch-page grant, then the WDT page becomes the granted one, which answers
that WDT probe and turns the scratch register DECERR. That second grant is an
8-byte allow_burst=1 window too, so its START/END read back as the WDT page
and a WDT register outside the 8 bytes answers OKAY: the scratch DECERR is
then the page edge of a widened grant. Each probe is therefore
proven reachable, so neither DECERR can be an address-decode hole.
CHK-CONFIG-LOCK sets FILTER_CONFIG.locked (bit 63) and proves allow_burst
cannot move. The lock is write-once, and every later write to the entry's
FILTER_CONFIG completes SLVERR (filter_ctrl.rdl locked;
hw/ip/axi_filter/doc/index.adoc "Locking a Filter Entry"), so both refused
writes must answer SLVERR. Each refused write is graded against a read of
the same register just before it: the low word reads back unchanged, and
locked stays 1. A 2-beat INCR
inside the widened page still passes the filter (not DECERR, first-beat data
equal to the staged value, OBS-BURST-REG-RESP logs the response) as two Lite
singles. A single beat
would not do: START/END already hold the page, so a single beat inside it passes
with allow_burst 0 or 1. The response codes are logged at once and graded after
the 2-beat INCR, so the burst is checked whatever code the writes answered. The
lock is sticky until reset, so this cell runs last on entry 15.

CHK-FILT-RSVD-READ: through an entry whose window runs from the last SRAM
granule to the first Reserved row base of SEP Local, an external read of that
base answers the response the memory-map RDL states for the row: ``ocah_gap_resp``
is ``OCAH_SEP_DECERR`` (DECERR, 0xBADCAB1E) in
``hw/sys/sep/regs/include/sep_memory_map.rdl``, read through
``env.sep_decode_resp.expected_unbacked`` (the response is the inbound-port
answer, ``hw/sys/sep/doc/memory_map.adoc:69-72``).
CTRL-FILT-RSVD-ALLOW reads a staged SRAM word through the same entry first and
needs that word back, so the DECERR is not a filter denial.

Functional coverage: the window of this leaf holds only the graded bursts
and the refused FILTER_CONFIG writes with their read-backs. A
``cp_lite_split`` cell samples only after the check of its burst passed
(``lite_split_pass``); ``cp_locked_write`` samples at the read-back when it
equals the read before the SLVERR write, the read pair that
CHK-CONFIG-LOCK grades.

Run mode: no_cpu with the external SMN master and real PROD fuse sense
(sep_debug=0, so the filter is active). RAND-REP: entry x window x R/W-allow x
src-id class; the seed sets the window values.
"""

from __future__ import annotations

import contextlib

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, NextTimeStep, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import expected_unbacked
from env.sep_fabric_common import resp_name
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_lite_split_pass
from env.sep_lcc_golden import LC_PROD, feat_ctrl_expected, lc_state_name
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL, register_fields, sym
from seq_lib import sep_row_response_seq as rr
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_fabric_csr_bank_seq import (
    F_ALLOW_BURST,
    F_SRC_ID_LSB,
    F_SRC_ID_WIDTH,
    FILTER_RW_MASK,
)
from seq_lib.sep_inbound_filter_rule_seq import (
    AXI_BURST_INCR,
    BURST_BYTES,
    FILTER_LOCKED_HI_BIT,
    GRANULE_BYTES,
    PAGE_SHIFT,
    PAGE_SIZE,
    RESP_DECERR,
    RESP_OKAY,
    RESP_SLVERR,
    WIDEN_ADJ_BELOW,
    SepInboundFilter,
    SepInboundFilterCfg,
    SepInboundFilterMatrixCfg,
    ext_burst_read_seq,
    ext_burst_write_seq,
    ext_read_seq,
    ext_write_seq,
)
from seq_lib.sep_lcc_inbound_filter_gating_seq import SepLccFeatCtrlCheckSeq

_TEST = "sep_fabric_inbound_filter_rule_matrix_test"
# Separate stream for the denied-burst ARID, so the matrix draws keep their seed mapping.
_BURST_ID_SALT = 0x4255_5253
_M_AXI_ID_MAX = 62
# Separate stream for the CTRL-FILT-RSVD-ALLOW staged word.
_RSVD_CTRL_SALT = 0x5253_5644
# ARID of the read sent before fuse sensing ends; no other read of this leaf uses it,
# so its R beat is the only one with that ID.
_PRESENSE_ARID = 63
# ARID of the control read after the release; the denied-burst ARIDs are done by then.
_POSTRELEASE_ARID = 62
# clk_i cycles the pre-sense read is watched after sep_reset_n releases, and the
# bound on the control read's AR-to-R latency.
_PRESENSE_WAIT = 256
# clk_i cycles rst_ni is held low before the pre-sense read.
_PRESENSE_RST_HOLD = 20
_MAX_SENSE_CYCLES = 20_000
# Clocks the leaf keeps its coverage window open after a graded step, so the
# sampler sees a pass label rise while the window is still open.
_LABEL_HOLD_CLOCKS = 2
# Distinct non-zero disable vectors so the decoded FEAT_CTRL is non-vacuous.
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0F
_SYS_DIS = 0x00FF_00FF_00FF_00FF
# Read-only ownership target (sw = r): it reads its RDL reset value at every access.
_REGION_SIZE = SEP_CPU_CTRL.addr("SEP_REGION_SIZE")
_REGION_SIZE_RESET = SEP_CPU_CTRL.reset("SEP_REGION_SIZE") & 0xFFFF_FFFF
_SRC_ID_FIELD = (1 << F_SRC_ID_WIDTH) - 1


def _storage_mask(addr: int) -> int:
    """Bits 0 through the top field of the register at ``addr`` (RDL metadata).

    The fields plus any gap between them; a gap bit is reserved and reads 0.
    """
    return (1 << max(one.lsb + one.width for one in register_fields(addr)[1])) - 1


def _granule_readback(start: int, end: int) -> tuple[int, int]:
    """START_ADDR / END_ADDR read-back after programming ``start..end`` with allow_burst=0.

    ``hw/ip/axi_filter/doc/index.adoc`` (Address Range Granule): with START and
    END in one granule, hardware writes START rounded down and END rounded up
    back into the registers; otherwise both read back as programmed.
    """
    g = GRANULE_BYTES
    if start // g == end // g:
        return start & ~(g - 1), end | (g - 1)
    return start, end


@pyuvm.test()
class sep_fabric_inbound_filter_rule_matrix_test(sep_base_test):
    """External traffic gets OKAY only where an entry's rule allows it, and DECERR elsewhere."""

    def _grade(self, name: str, ok: bool, detail: str) -> None:
        """Log one PASS or FAIL line; a FAIL closes the coverage window, then raises.

        ``name`` is ``<PREFIX>-<NAME>`` optionally followed by a leg tag; the tag
        goes after the verdict as ``leg=<tag>``.
        """
        name, _, leg = name.partition(" ")
        if leg:
            detail = f"leg={leg.replace(' ', '_')} {detail}"
        if ok:
            self.logger.info("%s PASS: %s", name, detail)
            return
        self.logger.error("%s FAIL: %s", name, detail)
        close_graded_window(self.logger)
        set_lite_split_pass(False, self.logger)
        raise AssertionError(f"{name} FAIL: {detail}")

    def _require(self, name: str, ok: bool, detail: str) -> None:
        """Raise ``<name> FAIL: <detail>`` through ``_grade`` when ``ok`` is false."""
        if not ok:
            self._grade(name, False, detail)

    @contextlib.asynccontextmanager
    async def _graded_window(self):
        """Open the coverage window of this leaf around one graded DUT step.

        The window holds only the graded access and its checks: programming,
        staging and entry reads stay outside. The ``cp_lite_split`` label is 0
        when the window opens; the body writes it 1 only after the check of its
        burst passed. A FAIL closes the window at once. After a passing body
        the window stays open ``_LABEL_HOLD_CLOCKS`` clocks, so the sampler sees
        the label rise inside it, then the label returns to 0 and the window
        closes.
        """
        set_lite_split_pass(False, self.logger)
        open_graded_window(_TEST, self.logger)
        try:
            yield
        except BaseException:
            # A failure may resume from ReadOnly, where no value can be written.
            await NextTimeStep()
            close_graded_window(self.logger)
            set_lite_split_pass(False, self.logger)
            raise
        await ClockCycles(cocotb.top.clk_i, _LABEL_HOLD_CLOCKS)
        set_lite_split_pass(False, self.logger)
        close_graded_window(self.logger)

    async def _ext_read(self, addr: int, *, user: int = 0) -> tuple[int, int]:
        seq = ext_read_seq(addr, user=user)
        await self.start_ext_seq(seq)
        return seq.resp_code, (seq.rdata & 0xFFFF_FFFF)

    async def _assert_ext_deny_read(
        self, addr: int, *, chk: str, user: int = 0, tag: str = "deny", staged: int | None = None
    ) -> int:
        """Require DECERR and, when the live value is known, that it is not returned.

        ``hw/ip/axi_filter/doc/index.adoc`` (Blocked Transactions) steers a
        blocked access to an error subordinate and names DECERR, not the read
        data. So the data conjunct is the absence of the protected value: an
        access that reached the target would hand back ``staged``, which the
        allow leg proves readable.
        """
        resp, data = await self._ext_read(addr, user=user)
        self.logger.info(
            "INFO-FILT-DENY-RDATA addr=0x%08x user=0x%x resp=%d rdata=0x%08x chk=%s",
            addr,
            user,
            resp,
            data,
            chk,
        )
        self._require(
            chk, resp == RESP_DECERR, f"{tag}: ext read 0x{addr:08x} resp={resp}, expected DECERR"
        )
        if staged is not None:
            self._require(
                chk,
                data != staged & 0xFFFF_FFFF,
                f"{tag}: denied ext read 0x{addr:08x} returned the live value "
                f"0x{data:08x}; the blocked access reached the target",
            )
        return data

    async def _ext_write(self, addr: int, data: int, *, user: int = 0) -> int:
        seq = ext_write_seq(addr, data, user=user)
        await self.start_ext_seq(seq)
        return seq.resp_code

    async def _ext_burst_read(
        self, addr: int, *, expect_error: bool = False, axi_id: int = 0
    ) -> tuple[int, int]:
        if axi_id:
            seq = SepAxiAccessSeq(
                "infilt_ext_burst_rd_id",
                op=SepAxiOp.READ,
                addr=addr,
                length=BURST_BYTES,
                size=2,
                burst=AXI_BURST_INCR,
                expect_error=expect_error,
                axi_id=axi_id,
            )
        else:
            seq = ext_burst_read_seq(addr, expect_error=expect_error)
        await self.start_ext_seq(seq)
        return seq.resp_code, (seq.rdata & 0xFFFF_FFFF)

    async def _ext_burst_write(self, addr: int, data: int, *, expect_error: bool = False) -> int:
        seq = ext_burst_write_seq(addr, data, expect_error=expect_error)
        await self.start_ext_seq(seq)
        return seq.resp_code

    async def _ext_read_watch(self, addr: int) -> tuple[int, int, list[int]]:
        task, addrs = self.watch_sys_csr_lite(write=False)
        try:
            resp, data = await self._ext_read(addr)
        finally:
            task.kill()
        return resp, data, list(addrs)

    async def _ext_write_watch(self, addr: int, data: int) -> tuple[int, list[int]]:
        task, addrs = self.watch_sys_csr_lite(write=True)
        try:
            resp = await self._ext_write(addr, data)
        finally:
            task.kill()
        return resp, list(addrs)

    async def _ext_burst_read_watch(
        self, addr: int, *, expect_error: bool = False, axi_id: int = 0
    ) -> tuple[int, int, list[int]]:
        task, addrs = self.watch_sys_csr_lite(write=False)
        try:
            resp, data = await self._ext_burst_read(addr, expect_error=expect_error, axi_id=axi_id)
        finally:
            task.kill()
        return resp, data, list(addrs)

    async def _ext_burst_write_watch(
        self, addr: int, data: int, *, expect_error: bool = False
    ) -> tuple[int, list[int]]:
        task, addrs = self.watch_sys_csr_lite(write=True)
        try:
            resp = await self._ext_burst_write(addr, data, expect_error=expect_error)
        finally:
            task.kill()
        return resp, list(addrs)

    def _expect_lite_split(self, addrs: list[int], *, start: int, nbeats: int, tag: str) -> None:
        """AxLEN=N-1 INCR of 4-byte beats becomes N AXI-Lite singles.

        Golden: ``hw/sys/sep/doc/fabric.adoc:21-22`` (the ``axi_to_axi_lite``
        bridge splits bursts into individual transactions): one Lite single per
        beat, at the beat address; a burst the filter refuses reaches none.
        """
        expected = [start + i * 4 for i in range(nbeats)]
        self._grade(
            tag,
            addrs == expected,
            f"Lite singles {[hex(a) for a in addrs]}, expected {[hex(a) for a in expected]}",
        )

    def _release_lite_split(self) -> None:
        """Write the ``cp_lite_split`` pass label after the burst check passed."""
        set_lite_split_pass(True, self.logger)

    def _log_burst_reg_resp(self, leg: str, addr: int, resp: int) -> None:
        """Log the response of an allowed 2-beat INCR to a register region; not graded.

        Register regions take single beats only, and later beats of a burst may be
        answered with errors (``hw/sys/sep/doc/memory_map.adoc``, "Single-Beat
        Register Access"), so no response code other than the filter's DECERR is
        specified for these bursts.
        """
        self.logger.info(
            "OBS-BURST-REG-RESP: leg=%s addr=0x%08x resp=%s", leg, addr, resp_name(resp)
        )

    async def _check_burst_dimension(self, mcfg: SepInboundFilterMatrixCfg) -> None:
        """Walk allow_burst deny then allow on the scratch window.

        Runs after the single-beat matrix and before ownership.
        CHK-CONFIG-LOCK is sticky, so the lock cell runs last on entry 15.
        """
        burst_addr, burst_val, burst_end = mcfg.burst_window()
        await self.filt.stage_target(burst_addr, burst_val)

        await self.filt.disable_all()
        burst_cfg = SepInboundFilterCfg(entry=0, allow_addr=burst_addr, allow_value=burst_val)
        await self.filt.program_rule(
            burst_cfg, read_allowed=True, write_allowed=True, allow_burst=False
        )

        resp, data, lite_sb = await self._ext_read_watch(burst_addr)
        assert resp == RESP_OKAY, (
            f"CHK-BURST-DENY: single-beat read of 0x{burst_addr:08x} "
            f"resp={resp}, expected OKAY (anti-vacuous)"
        )
        assert data == burst_val, (
            f"CHK-BURST-DENY: single-beat rdata 0x{data:08x} != staged 0x{burst_val:08x}"
        )
        self._expect_lite_split(
            lite_sb, start=burst_addr, nbeats=1, tag="CTRL-BURST-LITE-LIVE single-beat AR"
        )
        arid = SepSeededRng(mcfg.seed ^ _BURST_ID_SALT).randrange(1, _M_AXI_ID_MAX + 1)
        mon = self.env.ext_axi_monitor
        async with self._graded_window():
            mon.start_beat_capture()
            resp, data, lite_ar = await self._ext_burst_read_watch(
                burst_addr, expect_error=True, axi_id=arid
            )
            mon.take_beat_capture()
            beats = list(mon.last_beat_detail)
            assert resp == RESP_DECERR, (
                f"CHK-BURST-DENY FAIL: allow_burst=0 2-beat INCR read of "
                f"0x{burst_addr:08x} resp={resp}, expected DECERR"
            )
            want = [(RESP_DECERR, arid, 0), (RESP_DECERR, arid, 1)]
            assert beats == want, (
                f"CHK-BURST-DENY FAIL: allow_burst=0 2-beat INCR read of 0x{burst_addr:08x} "
                f"arid={arid} R beats (rresp, rid, rlast)={beats}, expected {want}"
            )
            assert data != burst_val, (
                f"CHK-BURST-DENY FAIL: denied burst returned the staged value "
                f"0x{data:08x}; the blocked burst reached the target"
            )
            self._expect_lite_split(
                lite_ar, start=burst_addr, nbeats=0, tag="CHK-BURST-TO-SINGLE deny AR"
            )
            self._release_lite_split()
        self.logger.info(
            "CHK-BURST-DENY PASS: allow_burst=0 single-beat OKAY rdata=0x%08x as Lite AR %s; "
            "2-beat INCR DECERR at 0x%08x, rdata=0x%08x, Lite AR %s, arid=%d "
            "R beats (rresp, rid, rlast)=%s",
            burst_val,
            [hex(a) for a in lite_sb],
            burst_addr,
            data,
            [hex(a) for a in lite_ar],
            arid,
            beats,
        )

        await self.filt.disable_all()
        await self.filt.program_rule(
            burst_cfg, read_allowed=True, write_allowed=True, allow_burst=True, end_addr=burst_end
        )
        start_rb = await self.filt.read_cpu(burst_cfg.start_addr_reg)
        end_rb = await self.filt.read_cpu(burst_cfg.end_addr_reg)
        assert start_rb == burst_addr, (
            f"CHK-BURST-ALLOW: START_ADDR 0x{start_rb:08x} != programmed 0x{burst_addr:08x}"
        )
        assert end_rb == burst_end, (
            f"CHK-BURST-ALLOW: END_ADDR 0x{end_rb:08x} != programmed "
            f"0x{burst_end:08x} (page-widen must not fire)"
        )
        assert (burst_addr >> 12) != (burst_end >> 12), (
            f"CHK-BURST-ALLOW: window 0x{burst_addr:08x}..0x{burst_end:08x} shares a 4 KB page"
        )
        cfg_rb = await self.filt.read_cpu(burst_cfg.cfg_addr)
        expected_cfg = burst_cfg.config_word(
            read_allowed=True, write_allowed=True, allow_burst=True
        )
        assert (cfg_rb & FILTER_RW_MASK) == (expected_cfg & FILTER_RW_MASK), (
            f"CHK-BURST-ALLOW: FILTER_CONFIG rw 0x{cfg_rb & FILTER_RW_MASK:08x} "
            f"!= 0x{expected_cfg & FILTER_RW_MASK:08x}"
        )
        async with self._graded_window():
            resp, data, lite_ar = await self._ext_burst_read_watch(burst_addr)
            self._log_burst_reg_resp("read", burst_addr, resp)
            assert resp != RESP_DECERR, (
                f"CHK-BURST-ALLOW FAIL: allow_burst=1 2-beat INCR read of "
                f"0x{burst_addr:08x} resp={resp_name(resp)}; the filter refused the burst"
            )
            assert data == burst_val, (
                f"CHK-BURST-ALLOW FAIL: burst first-beat rdata 0x{data:08x} "
                f"!= staged 0x{burst_val:08x}"
            )
            self._expect_lite_split(
                lite_ar, start=burst_addr, nbeats=2, tag="CHK-BURST-TO-SINGLE allow AR"
            )
            self._release_lite_split()
        self.logger.info(
            "CHK-BURST-ALLOW PASS: allow_burst=1 START=0x%08x END=0x%08x "
            "(two pages); 2-beat INCR not DECERR (resp=%s), first-beat rdata=0x%08x",
            start_rb,
            end_rb,
            resp_name(resp),
            data,
        )
        self.logger.info(
            "CHK-BURST-TO-SINGLE PASS: AxLEN=1 read -> %d Lite AR %s (denied burst -> 0 Lite AR)",
            len(lite_ar),
            [hex(a) for a in lite_ar],
        )

        poke_sb = burst_val ^ 0x00FF_FF00
        poke_burst = burst_val ^ 0xFFFF_0000
        if poke_sb == burst_val:
            poke_sb ^= 1
        if poke_burst == burst_val:
            poke_burst ^= 1

        await self.filt.disable_all()
        await self.filt.stage_target(burst_addr, burst_val)
        await self.filt.program_rule(
            burst_cfg, read_allowed=True, write_allowed=True, allow_burst=False
        )
        resp, lite_sb = await self._ext_write_watch(burst_addr, poke_sb)
        assert resp == RESP_OKAY, (
            f"CHK-BURST-WRITE-DENY: single-beat write of 0x{burst_addr:08x} "
            f"resp={resp}, expected OKAY (anti-vacuous)"
        )
        landed = await self.filt.read_cpu(burst_addr)
        assert landed == poke_sb, (
            f"CHK-BURST-WRITE-DENY: single-beat write did not land "
            f"(0x{landed:08x} != 0x{poke_sb:08x})"
        )
        self._expect_lite_split(
            lite_sb, start=burst_addr, nbeats=1, tag="CTRL-BURST-LITE-LIVE single-beat AW"
        )
        await self.filt.stage_target(burst_addr, burst_val)
        async with self._graded_window():
            resp, lite_aw = await self._ext_burst_write_watch(
                burst_addr, poke_burst, expect_error=True
            )
            assert resp == RESP_DECERR, (
                f"CHK-BURST-WRITE-DENY FAIL: allow_burst=0 2-beat INCR write of "
                f"0x{burst_addr:08x} resp={resp}, expected DECERR"
            )
            self._expect_lite_split(
                lite_aw, start=burst_addr, nbeats=0, tag="CHK-BURST-TO-SINGLE deny AW"
            )
            after = await self.filt.read_cpu(burst_addr)
            assert after == burst_val, (
                f"CHK-BURST-WRITE-DENY FAIL: denied burst write landed "
                f"(0x{after:08x} != staged 0x{burst_val:08x})"
            )
            self._release_lite_split()
        self.logger.info(
            "CHK-BURST-WRITE-DENY PASS: allow_burst=0 single-beat write OKAY "
            "and landed as Lite AW %s; 2-beat INCR DECERR, Lite AW %s, and did not "
            "land at 0x%08x (reads 0x%08x)",
            [hex(a) for a in lite_sb],
            [hex(a) for a in lite_aw],
            burst_addr,
            after,
        )

        await self.filt.disable_all()
        await self.filt.program_rule(
            burst_cfg, read_allowed=True, write_allowed=True, allow_burst=True, end_addr=burst_end
        )
        start_rb = await self.filt.read_cpu(burst_cfg.start_addr_reg)
        end_rb = await self.filt.read_cpu(burst_cfg.end_addr_reg)
        assert start_rb == burst_addr, (
            f"CHK-BURST-WRITE-ALLOW: START_ADDR 0x{start_rb:08x} != programmed 0x{burst_addr:08x}"
        )
        assert end_rb == burst_end, (
            f"CHK-BURST-WRITE-ALLOW: END_ADDR 0x{end_rb:08x} != programmed "
            f"0x{burst_end:08x} (page-widen must not fire)"
        )
        async with self._graded_window():
            resp, lite_aw = await self._ext_burst_write_watch(burst_addr, poke_burst)
            self._log_burst_reg_resp("write", burst_addr, resp)
            assert resp != RESP_DECERR, (
                f"CHK-BURST-WRITE-ALLOW FAIL: allow_burst=1 2-beat INCR write of "
                f"0x{burst_addr:08x} resp={resp_name(resp)}; the filter refused the burst"
            )
            landed = await self.filt.read_cpu(burst_addr)
            assert landed == poke_burst, (
                f"CHK-BURST-WRITE-ALLOW FAIL: burst first beat did not land "
                f"(0x{landed:08x} != 0x{poke_burst:08x})"
            )
            self._expect_lite_split(
                lite_aw, start=burst_addr, nbeats=2, tag="CHK-BURST-TO-SINGLE allow AW"
            )
            self._release_lite_split()
        await self.filt.stage_target(burst_addr, burst_val)
        self.logger.info(
            "CHK-BURST-WRITE-ALLOW PASS: allow_burst=1 START=0x%08x END=0x%08x "
            "(two pages); 2-beat INCR write not DECERR (resp=%s), first beat landed 0x%08x",
            start_rb,
            end_rb,
            resp_name(resp),
            poke_burst,
        )
        self.logger.info(
            "CHK-BURST-TO-SINGLE PASS: AxLEN=1 write -> %d Lite AW %s (denied burst -> 0 Lite AW)",
            len(lite_aw),
            [hex(a) for a in lite_aw],
        )
        self.logger.info(
            "CTRL-BURST-WALK PASS: allow_burst deny + allow walked on AR and AW "
            "of the scratch window"
        )

    async def _check_page_widen(self, mcfg: SepInboundFilterMatrixCfg) -> None:
        """Measure the same-page allow_burst=1 widen and its bounds, then lock it.

        Runs LAST: FILTER_CONFIG.locked is sticky until reset, so once this cell
        locks its entry no later step may reprogram or disable that entry.
        """
        wcfg = mcfg.widen
        cell = SepInboundFilterCfg(
            entry=wcfg.entry, allow_addr=wcfg.window_addr, allow_value=wcfg.values[0]
        )

        async def restage() -> None:
            for addr, val in wcfg.staged:
                await self.filt.stage_target(addr, val)

        async def program_widen() -> None:
            await self.filt.program_rule(
                cell,
                read_allowed=True,
                write_allowed=True,
                allow_burst=True,
                end_addr=wcfg.window_end,
                expect_page_widen=True,
            )

        await restage()
        await self.filt.disable_all()
        await program_widen()

        start_rb = await self.filt.read_cpu(cell.start_addr_reg)
        end_rb = await self.filt.read_cpu(cell.end_addr_reg)
        assert start_rb == wcfg.page_base, (
            f"CHK-PAGE-WIDEN FAIL: START_ADDR 0x{start_rb:08x} != page base "
            f"0x{wcfg.page_base:08x} (programmed 0x{wcfg.window_addr:08x})"
        )
        assert end_rb == wcfg.page_end, (
            f"CHK-PAGE-WIDEN FAIL: END_ADDR 0x{end_rb:08x} != page end "
            f"0x{wcfg.page_end:08x} (programmed 0x{wcfg.window_end:08x})"
        )
        granted = end_rb - start_rb + 1
        assert granted == PAGE_SIZE, (
            f"CHK-PAGE-WIDEN FAIL: granted extent {granted} B != one 4 KB page"
        )

        resp, data = await self._ext_read(wcfg.window_addr)
        assert resp == RESP_OKAY, (
            f"CHK-PAGE-WIDEN FAIL: read inside the programmed window "
            f"0x{wcfg.window_addr:08x} resp={resp}, expected OKAY (positive control)"
        )
        assert data == wcfg.values[0], (
            f"CHK-PAGE-WIDEN FAIL: in-window rdata 0x{data:08x} != staged 0x{wcfg.values[0]:08x}"
        )

        # The widen, observed: an address in the same page but outside the
        # programmed START..END is granted for read AND write.
        for addr, val in wcfg.staged[1:]:
            assert not (wcfg.window_addr <= addr <= wcfg.window_end), (
                f"CHK-PAGE-WIDEN: probe 0x{addr:08x} is inside the programmed "
                f"window 0x{wcfg.window_addr:08x}..0x{wcfg.window_end:08x}"
            )
            resp, data = await self._ext_read(addr)
            assert resp == RESP_OKAY, (
                f"CHK-PAGE-WIDEN FAIL: 0x{addr:08x} is outside the programmed "
                f"window but inside its 4 KB page, resp={resp}, expected OKAY "
                f"(the widen must grant the whole page)"
            )
            assert data == val, (
                f"CHK-PAGE-WIDEN FAIL: rdata 0x{data:08x} != staged 0x{val:08x} at 0x{addr:08x}"
            )
            poke = val ^ 0xFFFF_0000
            resp = await self._ext_write(addr, poke)
            assert resp == RESP_OKAY, (
                f"CHK-PAGE-WIDEN FAIL: write of 0x{addr:08x} (widened grant) "
                f"resp={resp}, expected OKAY"
            )
            landed = await self.filt.read_cpu(addr)
            assert landed == poke, (
                f"CHK-PAGE-WIDEN FAIL: widened-grant write did not land "
                f"(0x{landed:08x} != 0x{poke:08x})"
            )
        await restage()

        probes = [wcfg.window_addr] + wcfg.in_page_addrs
        self.logger.info(
            "CHK-PAGE-WIDEN PASS: programmed 0x%08x..0x%08x (%d B) -> HW readback "
            "0x%08x..0x%08x, measured granted extent %d B (one 4 KB page); probes "
            "OKAY at %s, of which %s lie outside the programmed range",
            wcfg.window_addr,
            wcfg.window_end,
            GRANULE_BYTES,
            start_rb,
            end_rb,
            granted,
            [hex(a) for a in probes],
            [hex(a) for a in wcfg.in_page_addrs],
        )

        # The grant must stop at the page edge. The boundary at 0x1080_2000 is
        # proven from both sides so neither probe rests on an unproven decode: the
        # WDT register one page below is denied while the scratch page is granted,
        # then the WDT page becomes the granted one -- which answers the WDT probe
        # and denies the scratch register that was OKAY a moment ago.
        adj = wcfg.adj_addr
        rev = wcfg.in_page_addrs[0]
        assert (adj >> 12) + 1 == (wcfg.page_base >> 12), (
            f"CHK-PAGE-BOUND: 0x{adj:08x} is not the page below 0x{wcfg.page_base:08x}"
        )
        await self._assert_ext_deny_read(
            adj,
            chk="CHK-PAGE-BOUND",
            tag=(f"0x{adj:08x} is in the page below the granted 0x{start_rb:08x}..0x{end_rb:08x}"),
        )
        await self.filt.disable_all()
        adj_cell = SepInboundFilterCfg(entry=wcfg.entry, allow_addr=adj, allow_value=0)
        await self.filt.program_rule(
            adj_cell,
            read_allowed=True,
            write_allowed=False,
            allow_burst=True,
            end_addr=adj + GRANULE_BYTES - 1,
            expect_page_widen=True,
        )
        resp, _ = await self._ext_read(adj)
        assert resp == RESP_OKAY, (
            f"CHK-PAGE-BOUND: 0x{adj:08x} resp={resp} with its own page granted, "
            f"expected OKAY (so the DECERR above is the filter, not a decode hole)"
        )
        # The WDT page is granted, not only the programmed granule: START/END
        # read back as that page, and a WDT register outside the programmed
        # granule answers OKAY. Without this, the scratch DECERR below holds
        # whether or not the WDT grant widened.
        adj_page_base = adj & ~(PAGE_SIZE - 1)
        adj_page_end = adj_page_base + PAGE_SIZE - 1
        adj_start_rb = await self.filt.read_cpu(adj_cell.start_addr_reg)
        adj_end_rb = await self.filt.read_cpu(adj_cell.end_addr_reg)
        assert (adj_start_rb, adj_end_rb) == (adj_page_base, adj_page_end), (
            f"CHK-PAGE-BOUND FAIL: WDT-page grant START/END read back "
            f"0x{adj_start_rb:08x}..0x{adj_end_rb:08x}, expected the page "
            f"0x{adj_page_base:08x}..0x{adj_page_end:08x}"
        )
        adj_lo = adj & ~(GRANULE_BYTES - 1)
        adj_hi = (adj + GRANULE_BYTES - 1) | (GRANULE_BYTES - 1)
        adj_out = next(a for a in WIDEN_ADJ_BELOW if not adj_lo <= a <= adj_hi)
        resp, _ = await self._ext_read(adj_out)
        assert resp == RESP_OKAY, (
            f"CHK-PAGE-BOUND FAIL: 0x{adj_out:08x} is in the granted WDT page but "
            f"outside the programmed 0x{adj:08x}..0x{adj + GRANULE_BYTES - 1:08x}, "
            f"resp={resp}, expected OKAY (the grant must widen to the page)"
        )
        self.logger.info(
            "CHK-PAGE-BOUND PASS: WDT-page grant programmed 0x%08x..0x%08x reads "
            "back 0x%08x..0x%08x; 0x%08x outside the programmed range answers OKAY",
            adj,
            adj + GRANULE_BYTES - 1,
            adj_start_rb,
            adj_end_rb,
            adj_out,
        )
        await self._assert_ext_deny_read(
            rev,
            chk="CHK-PAGE-BOUND",
            staged=dict(wcfg.staged)[rev],
            tag=(f"0x{rev:08x} is in the page above the granted WDT page 0x{adj & ~0xFFF:08x}"),
        )
        self.logger.info(
            "CHK-PAGE-BOUND PASS: grant 0x%08x..0x%08x denies 0x%08x one page "
            "below; with 0x%08x's own page granted it answers OKAY and 0x%08x one "
            "page above turns DECERR -- the 4 KB grant stops at both page edges",
            start_rb,
            end_rb,
            adj,
            adj,
            rev,
        )

        await self.filt.disable_all()
        await restage()
        await program_widen()
        cfg_lo = await self.filt.read_cpu(cell.cfg_addr)
        assert cfg_lo & F_ALLOW_BURST, (
            f"CHK-CONFIG-LOCK FAIL: allow_burst not set before the lock "
            f"(FILTER_CONFIG lo 0x{cfg_lo:08x})"
        )
        await self.filt.lock_entry(wcfg.entry)
        hi = await self.filt.read_cpu(cell.cfg_addr + 4)
        assert (hi >> FILTER_LOCKED_HI_BIT) & 1, (
            f"CHK-CONFIG-LOCK FAIL: locked did not set (hi 0x{hi:08x})"
        )
        # Each refused write is graded against a read of the same register just
        # before it: "reads still return the locked configuration"
        # (hw/ip/axi_filter/doc/index.adoc:151-156). The read stays outside the
        # coverage window; the window holds the write and its read-back.
        lock_bit = 1 << FILTER_LOCKED_HI_BIT
        lo_addr = cell.cfg_addr
        hi_addr = cell.cfg_addr + 4
        pre_lo = await self.filt.read_cpu(lo_addr)
        assert pre_lo == cfg_lo, (
            f"CHK-CONFIG-LOCK FAIL: FILTER_CONFIG lo moved when locked was set "
            f"(0x{pre_lo:08x} != 0x{cfg_lo:08x})"
        )
        lo_wr = cfg_lo & ~F_ALLOW_BURST & 0xFFFF_FFFF
        async with self._graded_window():
            resp_lo = await self.filt.write_tolerant(lo_addr, lo_wr)
            after = await self.filt.read_cpu(lo_addr)
            self._grade(
                "CHK-CONFIG-LOCK lo",
                lo_wr != pre_lo and after == pre_lo,
                f"entry {wcfg.entry} FILTER_CONFIG lo before 0x{pre_lo:08x}, write "
                f"0x{lo_wr:08x} (allow_burst 0) resp={resp_lo}, read-back 0x{after:08x} "
                f"(allow_burst={bool(after & F_ALLOW_BURST)}); expected the read-back "
                f"to equal the value before",
            )
        pre_hi = await self.filt.read_cpu(hi_addr)
        assert pre_hi & lock_bit, (
            f"CHK-CONFIG-LOCK FAIL: locked is not set before the hi write (hi 0x{pre_hi:08x})"
        )
        hi_wr = 0
        async with self._graded_window():
            resp_hi = await self.filt.write_tolerant(hi_addr, hi_wr)
            hi_after = await self.filt.read_cpu(hi_addr)
            self._grade(
                "CHK-CONFIG-LOCK hi",
                (hi_wr & lock_bit) != (pre_hi & lock_bit)
                and (hi_after & lock_bit) == (pre_hi & lock_bit),
                f"entry {wcfg.entry} FILTER_CONFIG hi before 0x{pre_hi:08x} (locked=1), "
                f"write 0x{hi_wr:08x} (locked=0) resp={resp_hi}, read-back "
                f"0x{hi_after:08x} (locked={(hi_after >> FILTER_LOCKED_HI_BIT) & 1}); "
                f"expected locked to stay 1",
            )
        self.logger.info(
            "INFO-CONFIG-LOCK entry %d locked FILTER_CONFIG writes: lo resp=%d, hi resp=%d "
            "(spec SLVERR=%d)",
            wcfg.entry,
            resp_lo,
            resp_hi,
            RESP_SLVERR,
        )
        # The frozen bit still drives the hardware, not just the CSR readback.
        # START/END already hold the widened page, so a single beat inside it is
        # granted whether allow_burst is 0 or 1. The probe is a 2-beat INCR: the
        # filter passes it only while it still sees allow_burst=1, and a pass
        # reaches the target as two Lite singles.
        probe_addr, probe_val = wcfg.staged[1]
        probe_resp, data, lite_ar = await self._ext_burst_read_watch(probe_addr)
        self._log_burst_reg_resp("lock", probe_addr, probe_resp)
        assert probe_resp != RESP_DECERR and data == probe_val, (
            f"CHK-CONFIG-LOCK FAIL: 2-beat INCR read of 0x{probe_addr:08x} under the "
            f"lock resp={resp_name(probe_resp)} first-beat rdata=0x{data:08x} "
            f"(staged 0x{probe_val:08x}); expected not DECERR and the staged value. "
            "A refused burst means the lock froze only the CSR readback of allow_burst"
        )
        self._expect_lite_split(lite_ar, start=probe_addr, nbeats=2, tag="CHK-CONFIG-LOCK burst AR")
        self.logger.info(
            "INFO-CONFIG-LOCK entry %d 2-beat INCR at 0x%08x under the lock: resp=%d "
            "rdata=0x%08x, Lite AR %s",
            wcfg.entry,
            probe_addr,
            probe_resp,
            data,
            [hex(a) for a in lite_ar],
        )
        assert (resp_lo, resp_hi) == (RESP_SLVERR, RESP_SLVERR), (
            f"CHK-CONFIG-LOCK FAIL: writes to locked FILTER_CONFIG answered lo resp={resp_lo}, "
            f"hi resp={resp_hi}; a write to a locked entry goes to the AXI-Lite error subordinate "
            f"and completes SLVERR ({RESP_SLVERR})"
        )
        self.logger.info(
            "CHK-CONFIG-LOCK PASS: entry %d locked -- clearing allow_burst (resp=%d, SLVERR) "
            "leaves FILTER_CONFIG lo 0x%08x (allow_burst=%d), clearing locked "
            "(resp=%d, SLVERR) leaves the bit set, and a 2-beat INCR at 0x%08x still "
            "passes the filter (resp=%s, not DECERR) with first-beat rdata=0x%08x "
            "as Lite AR %s",
            wcfg.entry,
            resp_lo,
            after,
            bool(after & F_ALLOW_BURST),
            resp_hi,
            probe_addr,
            resp_name(probe_resp),
            data,
            [hex(a) for a in lite_ar],
        )

    def _presense_si_read_start(self):
        """Send one SI read of SRAM word 0 before fuse sensing ends; watch its handshakes.

        The watch records, per ARID, the clock and ``dbg_sep_reset_n_o`` of the
        first AR handshake, every R beat as (clock, RID, RRESP, RLAST), and in
        ``held`` the clocks on which the ARID 63 read waits with ARVALID high and
        ARREADY low while ``dbg_sep_reset_n_o`` is 0.
        """
        dut = cocotb.top
        addr = sym("SEP_SRAM_MEM_BASE_ADDR")
        rec: dict = {"stop": False, "clk": 0, "ar": {}, "r": [], "held": 0}

        async def _watch() -> None:
            while not rec["stop"]:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                rec["clk"] += 1
                if self.rd(dut.m_axi_arvalid) == 1 and self.rd(dut.m_axi_arready) == 0:
                    if (
                        int(dut.m_axi_arid.value) == _PRESENSE_ARID
                        and self.rd(dut.dbg_sep_reset_n_o) == 0
                    ):
                        rec["held"] += 1
                if self.rd(dut.m_axi_arvalid) == 1 and self.rd(dut.m_axi_arready) == 1:
                    arid = int(dut.m_axi_arid.value)
                    if arid in (_PRESENSE_ARID, _POSTRELEASE_ARID) and arid not in rec["ar"]:
                        rec["ar"][arid] = (
                            rec["clk"],
                            self.rd(dut.dbg_sep_reset_n_o),
                        )
                if self.rd(dut.m_axi_rvalid) == 1 and self.rd(dut.m_axi_rready) == 1:
                    rid = int(dut.m_axi_rid.value)
                    if rid in (_PRESENSE_ARID, _POSTRELEASE_ARID):
                        rec["r"].append(
                            (
                                rec["clk"],
                                rid,
                                int(dut.m_axi_rresp.value),
                                int(dut.m_axi_rlast.value),
                            )
                        )

        watch = cocotb.start_soon(_watch())
        vip = self.env.ext_axi_agent.driver.axi
        read = cocotb.start_soon(
            vip.read_bytes_result(
                addr, 4, size=2, id=_PRESENSE_ARID, check_response=False, allow_timeout=True
            )
        )
        return addr, rec, watch, read

    async def _presense_si_read_after_pulse(self) -> None:
        """Pulse ``rst_ni`` and send the pre-sense SI read while fuse sensing runs.

        Runs after every graded step: the FCOV System Interface tracker pairs a
        completion with the one read outstanding, so a read left unanswered
        must not overlap graded reads.
        """
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        dut.rst_ni.value = 0
        await ClockCycles(dut.clk_i, _PRESENSE_RST_HOLD)
        await ReadOnly()
        self._require_sense_restart()
        await RisingEdge(dut.clk_i)
        dut.rst_ni.value = 1
        await ClockCycles(dut.clk_i, 2)
        pre_sense = self._presense_si_read_start()
        await self.wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        await self._presense_si_read_log(*pre_sense)

    async def _presense_si_read_log(self, addr: int, rec: dict, watch, read) -> None:
        """CHK-SI-PRESENSE-READ and its control CTRL-SI-POSTRELEASE-READ.

        ``hw/sys/sep/doc/fabric.adoc``: while ``sep_reset_n`` is low the port is
        isolated and a read waits at it; after the release the read proceeds
        and the filter answers DECERR until firmware enables an entry.

        The control read runs outside every coverage window, after the ARID 63
        read has completed. The System Interface tracker samples a read
        completion only with one read outstanding (``si_rd_done`` in
        ``cov/sv/sep_fcov.sv``), so the control completion is never paired
        with the ARID 63 read.
        """
        dut = cocotb.top
        for _ in range(_MAX_SENSE_CYCLES):
            if self.rd(dut.dbg_sep_reset_n_o, allow_unknown=True):
                break
            await RisingEdge(dut.clk_i)
        else:
            raise AssertionError(
                f"CTRL-MISSING PRESENSE-RELEASE: sep_reset_n stayed low {_MAX_SENSE_CYCLES} "
                "clocks after fuse sense ended"
            )
        release_clk = rec["clk"]
        await ClockCycles(dut.clk_i, _PRESENSE_WAIT)
        window_end_clk = rec["clk"]
        vip = self.env.ext_axi_agent.driver.axi
        ctrl = await vip.read_bytes_result(
            addr, 4, size=2, id=_POSTRELEASE_ARID, check_response=False, allow_timeout=True
        )
        await ClockCycles(dut.clk_i, 2)
        rec["stop"] = True
        await watch
        self.env.ext_axi_monitor.forget_pending_reads(_PRESENSE_ARID)
        pre_ar = rec["ar"].get(_PRESENSE_ARID)
        pre_r = [b for b in rec["r"] if b[1] == _PRESENSE_ARID]
        ctl_ar = rec["ar"].get(_POSTRELEASE_ARID)
        ctl_r = [b for b in rec["r"] if b[1] == _POSTRELEASE_ARID]
        ctl_lat = ctl_r[0][0] - ctl_ar[0] if ctl_ar and ctl_r else None
        ctl_ok = (
            ctl_ar is not None
            and ctl_ar[0] > window_end_clk
            and ctl_ar[1] == 1
            and len(ctl_r) == 1
            and ctl_r[0][2:] == (RESP_DECERR, 1)
            and ctl_lat is not None
            and 0 < ctl_lat <= _PRESENSE_WAIT
        )
        self._grade(
            "CTRL-SI-POSTRELEASE-READ",
            ctl_ok,
            f"addr=0x{addr:08x} arid={_POSTRELEASE_ARID} ar_clk={ctl_ar[0] if ctl_ar else 'na'} "
            f"sep_reset_n_at_accept={ctl_ar[1] if ctl_ar else 'na'} "
            f"window_end_clk={window_end_clk} r_beats={len(ctl_r)} "
            f"rresp={ctl_r[0][2] if ctl_r else 'na'} rlast={ctl_r[0][3] if ctl_r else 'na'} "
            f"vip_resp={ctrl.resp} latency_clk={ctl_lat if ctl_lat is not None else 'na'} "
            f"expect_rresp={RESP_DECERR} expect_latency<={_PRESENSE_WAIT}",
        )
        pre_lat = pre_r[0][0] - pre_ar[0] if pre_ar and len(pre_r) == 1 else None
        pre_ok = (
            pre_ar is not None
            and pre_ar[1] == 1
            and rec["held"] > 0
            and len(pre_r) == 1
            and pre_r[0][2:] == (RESP_DECERR, 1)
            and pre_lat is not None
            and 0 < pre_lat <= _PRESENSE_WAIT
            and pre_r[0][0] <= window_end_clk
            and read.done()
        )
        self._grade(
            "CHK-SI-PRESENSE-READ",
            pre_ok,
            f"addr=0x{addr:08x} arid={_PRESENSE_ARID} accepted={'y' if pre_ar else 'n'} "
            f"ar_clk={pre_ar[0] if pre_ar else 'na'} "
            f"sep_reset_n_at_accept={pre_ar[1] if pre_ar else 'na'} release_clk={release_clk} "
            f"watch_end_clk={rec['clk']} held_clk={rec['held']} r_beats={len(pre_r)} "
            f"r={' '.join(f'{c}:{rr_}/{last}' for c, _, rr_, last in pre_r) or '-'} "
            f"latency_clk={pre_lat if pre_lat is not None else 'na'} "
            f"vip_done={int(read.done())} expect=held_in_reset,accepted_after_release,"
            f"one_decerr_r_within_{_PRESENSE_WAIT}",
        )

    async def _reserved_si_read(self, seed: int) -> None:
        """CHK-FILT-RSVD-READ: one SI read of a Reserved row through an allow entry over it.

        The expected code and read data are the response the memory-map RDL
        states for the row (``ocah_gap_resp`` = ``OCAH_SEP_DECERR`` in
        ``hw/sys/sep/regs/include/sep_memory_map.rdl``), from
        ``expected_unbacked``; it is the answer at the inbound AXI port
        (``hw/sys/sep/doc/memory_map.adoc:69-72``).
        A filter denial gives the same code and data, so CTRL-FILT-RSVD-ALLOW
        first reads the last SRAM word through the same entry, whose window
        runs from that word to the Reserved base: the staged value shows the entry
        admits the read (the response code is logged in the same line).
        CTRL-FILT-RSVD-PASSED then requires the Reserved read itself to show one
        AR at the local crossbar's ext initiator, which is past the filter.
        """
        addr = rr.RESERVED_BASES[0]
        exp = expected_unbacked(addr, "r")
        ctrl = sym("SEP_SRAM_MEM_BASE_ADDR") + sym("SEP_SRAM_MEM_SIZE") - GRANULE_BYTES
        staged = SepSeededRng(seed ^ _RSVD_CTRL_SALT).getrandbits(32)
        await self.filt.disable_all()
        await self.filt.stage_target(ctrl, staged)
        cell = SepInboundFilterCfg(entry=0, allow_addr=ctrl, allow_value=staged)
        await self.filt.program_rule(cell, read_allowed=True, write_allowed=False, end_addr=addr)
        resp, data = await self._ext_read(ctrl)
        self._grade(
            "CTRL-FILT-RSVD-ALLOW",
            data == staged,
            f"entry=0 window=0x{ctrl:08x}..0x{addr:08x} addr=0x{ctrl:08x} resp={resp} "
            f"rdata=0x{data:08x} expect=0x{staged:08x}",
        )
        task, ars = self.watch_xbar_ext_in(write=False)
        try:
            resp, data = await self._ext_read(addr)
        finally:
            task.kill()
        passed = [a for a in ars if (a & ~(GRANULE_BYTES - 1)) == addr]
        self._grade(
            "CTRL-FILT-RSVD-PASSED",
            len(passed) == 1,
            f"addr=0x{addr:08x} ar_past_filter={len(passed)} ars="
            f"[{' '.join(f'0x{a:08x}' for a in ars)}] expect=1",
        )
        self._grade(
            "CHK-FILT-RSVD-READ",
            (resp, data) == (exp.resp, exp.rdata),
            f"row={exp.row} column={exp.column.replace(' ', '_')} addr=0x{addr:08x} "
            f"resp={resp} rdata=0x{data:08x} expect={exp.resp}/0x{exp.rdata:08x}",
        )
        await self.filt.disable_all()

    async def _read_back_cell(
        self, cell: SepInboundFilterCfg, *, read_ok: bool, write_ok: bool
    ) -> tuple[str, int]:
        """Read the programmed entry back through the CPU-LSU frontdoor.

        FILTER_CONFIG low word of ``cell.entry`` must equal the programmed word
        under ``FILTER_RW_MASK`` (every bit but the read-only data_bus_width, so
        a reserved bit must read the 0 programmed there). START_ADDR and
        END_ADDR (both words) must equal their granule read-back under the RDL
        storage mask (fields and reserved gap bits). On a
        cell of an entry other than 0, entry 0's FILTER_CONFIG low word must
        still read the 0 that ``disable_all`` wrote, so a write that aliased onto
        entry 0 fails. Raises CHK-CELL FAIL on a mismatch; returns the read-back
        detail for the CHK-CELL line and the read-back src_id.
        """
        want_cfg = cell.config_word(read_allowed=read_ok, write_allowed=write_ok) & FILTER_RW_MASK
        cfg_rb = await self.filt.read_cpu(cell.cfg_addr)
        want_start, want_end = _granule_readback(cell.allow_addr, cell.allow_addr)
        got: list[tuple[str, int, int]] = [("cfg", cfg_rb & FILTER_RW_MASK, want_cfg)]
        for name, reg, want in (
            ("start", cell.start_addr_reg, want_start),
            ("end", cell.end_addr_reg, want_end),
        ):
            mask = _storage_mask(reg)
            lo = await self.filt.read_cpu(reg)
            hi = await self.filt.read_cpu(reg + 4)
            got.append((f"{name}_lo", lo & mask & 0xFFFF_FFFF, want & mask & 0xFFFF_FFFF))
            got.append((f"{name}_hi", hi & (mask >> 32), (want >> 32) & (mask >> 32)))
        if cell.entry != 0:
            e0 = SepInboundFilterCfg(entry=0)
            e0_rb = await self.filt.read_cpu(e0.cfg_addr)
            got.append(("e0_cfg", e0_rb & FILTER_RW_MASK, 0))
        detail = " ".join(f"{n}=0x{g:08x}/0x{w:08x}" for n, g, w in got)
        detail = f"rb(got/expect) {detail}"
        if any(g != w for _n, g, w in got):
            self._grade("CHK-CELL", False, f"entry={cell.entry} {detail}")
        return detail, (cfg_rb >> F_SRC_ID_LSB) & _SRC_ID_FIELD

    async def _src_mismatch_premise(
        self, cell: SepInboundFilterCfg, addr: int, val: int, read_ok: bool, write_ok: bool
    ) -> None:
        """CTRL-SRC-ID-CFG: the mismatch cell's entry is programmed and live.

        A disabled or mis-programmed entry also answers DECERR, so the deny
        proves the source-ID mismatch only once the FILTER_CONFIG read-back
        equals the programmed word and a read with ``user`` equal to the
        programmed ``src_id`` returns the staged value through the same entry.
        CHK-SRC-ID and this control read the source ID as AxUSER[3:0] (stand-in
        record ``sep-standin-src-id-carrier`` in ``hw/sys/sep/dv/docs/SEP_TB_ARCH.adoc``).
        """
        expected = cell.config_word(read_allowed=read_ok, write_allowed=write_ok)
        cfg_rb = await self.filt.read_cpu(cell.cfg_addr)
        resp, data = await self._ext_read(addr, user=cell.src_id)
        self._grade(
            "CTRL-SRC-ID-CFG",
            (cfg_rb & FILTER_RW_MASK) == (expected & FILTER_RW_MASK) and data == val,
            f"entry={cell.entry} cfg_rw=0x{cfg_rb & FILTER_RW_MASK:08x} "
            f"expect=0x{expected & FILTER_RW_MASK:08x} src_id=0x{cell.src_id:x} "
            f"addr=0x{addr:08x} user=0x{cell.src_id:x} resp={resp} rdata=0x{data:08x} "
            f"expect_rdata=0x{val:08x}",
        )

    async def _bring_up_prod_filter_active(self) -> None:
        """Real-sense a PROD image -> sep_debug=0 (inbound filter active)."""
        image = self.select_efuse_image(
            lc_raw=LC_PROD, fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS}
        )
        # select_efuse_image pins lc_raw to LC_PROD, so the DUT-side evidence that
        # PROD took effect is the FEAT_CTRL read below, value-checked against
        # feat_ctrl_expected.
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        # sec_dis is the one FEAT_CTRL golden input the DUT exposes
        # (lcc_security_disable_probe_o); the lifecycle and DIS inputs are the
        # values written into the fuse image above.
        sec_dis = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        feat = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, sec_dis=sec_dis)
        ctl = SepLccFeatCtrlCheckSeq(feat)
        await self.start_seq(ctl)
        state = lc_state_name(image.lc_raw())
        if ctl.feat_ctrl != feat or ctl.sep_debug != 0:
            msg = (
                f"CTRL-FILTER-ACTIVE FAIL: feat_ctrl=0x{ctl.feat_ctrl:016x} golden=0x{feat:016x} "
                f"sep_debug={ctl.sep_debug} sec_dis={sec_dis} lc={state}"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-FILTER-ACTIVE PASS: feat_ctrl=0x%016x golden=0x%016x sep_debug=0 sec_dis=%d lc=%s",
            ctl.feat_ctrl,
            feat,
            sec_dis,
            state,
        )

    async def run_scenario(self) -> None:
        mcfg = SepInboundFilterMatrixCfg.from_seed(self.random_seed())
        self.logger.info("INFO-CFG inbound-filter matrix: %s", mcfg.summary())

        await self._bring_up_prod_filter_active()
        self.filt = SepInboundFilter(self)

        for addr, val in mcfg.windows:
            await self.filt.stage_target(addr, val)
            staged = await self.filt.read_cpu(addr)
            assert staged == val, f"staged target 0x{addr:08x}=0x{staged:08x} != 0x{val:08x}"

        first = True
        deny_rule_logged = False
        src_match_logged = False
        src_mismatch_logged = False
        walked = 0
        for (
            entry,
            widx,
            mode,
            addr,
            val,
            read_ok,
            write_ok,
            src_class,
            cfg_src_id,
            axi_user,
            expect_hit,
        ) in mcfg.cells():
            walked += 1
            await self.filt.disable_all()
            cell = SepInboundFilterCfg(entry=entry, allow_addr=addr, allow_value=val)
            cell.src_id = cfg_src_id
            await self.filt.program_rule(cell, read_allowed=read_ok, write_allowed=write_ok)
            rb_detail, rb_src_id = await self._read_back_cell(
                cell, read_ok=read_ok, write_ok=write_ok
            )

            if not expect_hit:
                await self._src_mismatch_premise(cell, addr, val, read_ok, write_ok)
                await self._assert_ext_deny_read(
                    addr,
                    chk="CHK-SRC-ID",
                    user=axi_user,
                    staged=val,
                    tag=f"cell entry={entry} w{widx} {mode} {src_class}: src mismatch read",
                )
                resp = await self._ext_write(addr, 0x5555_AAAA, user=axi_user)
                self._require(
                    "CHK-SRC-ID",
                    resp == RESP_DECERR,
                    f"cell entry={entry} w{widx} {mode} {src_class}: "
                    f"src mismatch write resp={resp}, expected DECERR",
                )
                if not src_mismatch_logged:
                    self.logger.info(
                        "CHK-SRC-ID PASS: cfg_src_id=0x%x rb_src_id=0x%x user=0x%x -> DECERR "
                        "(mismatch; allow bits do not apply)",
                        cfg_src_id,
                        rb_src_id,
                        axi_user,
                    )
                    src_mismatch_logged = True
            else:
                if read_ok:
                    resp, data = await self._ext_read(addr, user=axi_user)
                    self._require(
                        "CHK-ALLOW-RULE",
                        resp == RESP_OKAY and data == val,
                        f"cell entry={entry} w{widx} {mode} {src_class}: allowed ext read "
                        f"0x{addr:08x} resp={resp} rdata=0x{data:08x}, expected "
                        f"{RESP_OKAY} and staged 0x{val:08x}",
                    )
                    if first:
                        self.logger.info(
                            "CHK-ALLOW-RULE PASS: allowed ext read 0x%08x -> OKAY, "
                            "rdata=0x%08x == staged 0x%08x",
                            addr,
                            data,
                            val,
                        )
                else:
                    data = await self._assert_ext_deny_read(
                        addr,
                        chk="CHK-READ-ALLOWED",
                        user=axi_user,
                        staged=val,
                        tag=f"cell entry={entry} w{widx} {mode} {src_class}: read_allowed=0",
                    )
                    if not deny_rule_logged:
                        self.logger.info(
                            "CHK-READ-ALLOWED PASS: read_allowed=0 ext read 0x%08x -> DECERR, "
                            "rdata=0x%08x != staged 0x%08x",
                            addr,
                            data,
                            val,
                        )
                        deny_rule_logged = True

                if write_ok:
                    poke = val ^ 0xFFFF_0000
                    resp = await self._ext_write(addr, poke, user=axi_user)
                    landed = await self.filt.read_cpu(addr)
                    self._require(
                        "CHK-CELL",
                        resp == RESP_OKAY and landed == poke,
                        f"cell entry={entry} w{widx} {mode} {src_class}: allowed ext write "
                        f"0x{addr:08x} resp={resp}, CPU read-back 0x{landed:08x}, expected "
                        f"{RESP_OKAY} and 0x{poke:08x}",
                    )
                    await self.filt.stage_target(addr, val)
                else:
                    blocked = val ^ 0x5555_AAAA
                    resp = await self._ext_write(addr, blocked, user=axi_user)
                    kept = await self.filt.read_cpu(addr)
                    self._require(
                        "CHK-WRITE-ALLOWED",
                        resp == RESP_DECERR and kept == val,
                        f"cell entry={entry} w{widx} {mode} {src_class}: "
                        f"write_allowed=0 ext write of 0x{blocked:08x} to 0x{addr:08x} "
                        f"resp={resp}, CPU read-back 0x{kept:08x}; expected DECERR and the "
                        f"staged 0x{val:08x}",
                    )
                if src_class == "match" and not src_match_logged:
                    self.logger.info(
                        "CHK-SRC-ID PASS: cfg_src_id=0x%x rb_src_id=0x%x user=0x%x matched "
                        "(exact source-ID, r/w allow bits still apply)",
                        cfg_src_id,
                        rb_src_id,
                        axi_user,
                    )
                    src_match_logged = True

            data = await self._assert_ext_deny_read(
                mcfg.blocked_addr,
                chk="CHK-BLOCK-DEFAULT",
                user=axi_user,
                tag=(
                    f"cell entry={entry} w{widx} {mode} {src_class}: "
                    f"blocked 0x{mcfg.blocked_addr:08x}"
                ),
            )
            if first:
                self.logger.info(
                    "CHK-BLOCK-DEFAULT PASS: ext read 0x%08x -> DECERR, "
                    "rdata=0x%08x (block-by-default)",
                    mcfg.blocked_addr,
                    data,
                )
            if expect_hit and mode == "r":
                self.logger.info(
                    "CHK-WRITE-ALLOWED PASS: write_allowed gates the matched ext write "
                    "(DECERR, CPU read-back 0x%08x == staged 0x%08x) entry=%d window=%d src=%s",
                    kept,
                    val,
                    entry,
                    widx,
                    src_class,
                )
                self.logger.info(
                    "CHK-READ-ALLOWED PASS: read_allowed gates the matched ext read "
                    "(OKAY) entry=%d window=%d src=%s",
                    entry,
                    widx,
                    src_class,
                )
            if expect_hit and mode == "w":
                self.logger.info(
                    "CHK-READ-ALLOWED PASS: read_allowed gates the matched ext read "
                    "(DECERR) entry=%d window=%d src=%s",
                    entry,
                    widx,
                    src_class,
                )
                self.logger.info(
                    "CHK-WRITE-ALLOWED PASS: write_allowed gates the matched ext write "
                    "(OKAY) entry=%d window=%d src=%s",
                    entry,
                    widx,
                    src_class,
                )
            self.logger.info(
                "CHK-CELL PASS: entry=%d window=%d mode=%s src=%s addr=0x%08x %s",
                entry,
                widx,
                mode,
                src_class,
                addr,
                rb_detail,
            )
            first = False

        assert walked == mcfg.n_cells(), (
            f"CTRL-RAND-REP FAIL: walked {walked} cells, n_cells()={mcfg.n_cells()}"
        )
        self.logger.info(
            "CTRL-RAND-REP PASS: walked all %d discrete cells "
            "(entries %s x %d windows x rw/r/w match-all + "
            "entry0/window0 x rw/r/w match + 1 mismatch)",
            walked,
            list(mcfg.entries),
            len(mcfg.windows),
        )

        await self._check_burst_dimension(mcfg)
        await self._reserved_si_read(mcfg.seed)

        # Restore entry 0 / window A / rw for the ownership checks.
        await self.filt.disable_all()
        win0_addr, win0_val = mcfg.windows[0]
        self.fcfg = SepInboundFilterCfg(entry=0, allow_addr=win0_addr, allow_value=win0_val)
        await self.filt.program_rule(self.fcfg, read_allowed=True, write_allowed=True)

        win_start = await self.filt.read_cpu(self.fcfg.start_addr_reg)
        win_end = await self.filt.read_cpu(self.fcfg.end_addr_reg)
        expected_cfg = self.fcfg.config_word(read_allowed=True, write_allowed=True)
        names = []
        for name, addr in mcfg.ownership_targets(self.fcfg.cfg_addr):
            assert not (win_start <= addr <= win_end), (
                f"CHK-OWNERSHIP FAIL: {name} 0x{addr:08x} sits inside the live "
                f"allow window 0x{win_start:08x}..0x{win_end:08x}"
            )
            before = await self.filt.read_cpu(addr)
            if name == "inbound-cfg":
                assert (before & FILTER_RW_MASK) == (expected_cfg & FILTER_RW_MASK), (
                    f"CPU-LSU should read the programmed filter cfg "
                    f"0x{addr:08x}=0x{before:08x} "
                    f"(rw 0x{before & FILTER_RW_MASK:08x} != "
                    f"0x{expected_cfg & FILTER_RW_MASK:08x})"
                )
            await self._assert_ext_deny_read(
                addr,
                chk="CHK-OWNERSHIP",
                staged=before,
                tag=(
                    f"external read of {name} 0x{addr:08x} "
                    f"(outside allow 0x{win_start:08x}..0x{win_end:08x})"
                ),
            )
            resp = await self._ext_write(addr, 0xFFFF_FFFF)
            assert resp == RESP_DECERR, (
                f"CHK-OWNERSHIP FAIL: external write of {name} 0x{addr:08x} "
                f"resp={resp}, expected DECERR (outside allow "
                f"0x{win_start:08x}..0x{win_end:08x})"
            )
            after = await self.filt.read_cpu(addr)
            if name == "inbound-cfg":
                assert (after & FILTER_RW_MASK) == (expected_cfg & FILTER_RW_MASK), (
                    f"filter cfg corrupted by denied ext write: 0x{after:08x}"
                )
            elif addr == _REGION_SIZE:
                assert before == after == _REGION_SIZE_RESET, (
                    f"CHK-OWNERSHIP FAIL: read-only {name} 0x{addr:08x} reads "
                    f"0x{before:08x} before and 0x{after:08x} after the denied "
                    f"ext write, expected RDL reset 0x{_REGION_SIZE_RESET:08x}"
                )
            else:
                assert after == before, (
                    f"CHK-OWNERSHIP FAIL: {name} 0x{addr:08x} corrupted by "
                    f"denied ext write: 0x{after:08x} != 0x{before:08x}"
                )
            same_page = (addr >> PAGE_SHIFT) == (win0_addr >> PAGE_SHIFT)
            self.logger.info(
                "CHK-OWNERSHIP PASS: %s 0x%08x outside allow "
                "0x%08x..0x%08x -- CPU-LSU reads 0x%08x, external R+W DECERR, "
                "%s%s",
                name,
                addr,
                win_start,
                win_end,
                before,
                (
                    f"read-only, reads RDL reset 0x{after:08x}"
                    if addr == _REGION_SIZE
                    else "value intact"
                ),
                ", same 4 KB page as window 0" if same_page else "",
            )
            names.append(name)
        self.logger.info(
            "CHK-OWNERSHIP PASS: %d CSRs outside every allow window (%s)",
            len(names),
            ", ".join(names),
        )

        self.logger.info(
            "CTRL-NONVAC PASS: allow + block both observed with filter active (sep_debug=0)"
        )

        await self._check_page_widen(mcfg)
        await self._presense_si_read_after_pulse()
