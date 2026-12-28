# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A warm reset clears only SCRATCH_WARM, and a cold reset clears both scratch banks.

OCAH provenance: ``sep_clock_uvm_warm_reset_vs_cold_reset_test`` checks the
warm- and cold-reset scratch-bank partition.

The test proves the SEP System-block dual scratch banks honor their reset domains, as
``hw/sys/sep/doc/cpu.adoc`` "Scratch-bank reset behavior" (:162-169) and the CPU reset row of
``hw/sys/sep/doc/clk_rst.adoc`` (:59-60) state them:

  * SCRATCH_WARM (0x1080_2080) is in the WARM domain: a warm reset (``wdt_rst_ni_i`` low)
    clears it.
  * SCRATCH_COLD (0x1080_2000) is in the COLD domain: only a cold reset (``rst_ni``) clears it.

Both the warm reset and the cold-reset re-init are covered, and the cold bank is read both over
the CPU-LSU AXI path and through the ``scratch_cold_probe_o`` tap.

Checks (exact values, so a stuck or X register fails):
  CHK-NONVAC      : pre-reset writes to SCRATCH_WARM[0]/SCRATCH_COLD[0] read back (probe too).
  CHK-WARM-RST    : a wdt_rst_ni_i low pulse drives sep_cpu_reset_n 1->0->1.
  CHK-BANK-ALIAS  : a distinct pattern in every register of both banks reads back at its own
                    index, so no index or bank aliases (probe word-by-word).
  CHK-WARM-CLEAR  : after the warm reset, SCRATCH_WARM[0] == reset default.
  CHK-WARM-RETAIN : after the warm reset, SCRATCH_COLD[0] keeps its pattern (probe too).
  CHK-WARM-BANK   : the warm reset clears every warm register and keeps every cold one.
  CHK-WARM-RECOVER: both banks accept a new pattern after the warm reset.
  CHK-COLD-ARM    : both banks hold distinct patterns just before the cold reset, so
                    CHK-COLD-BANK cannot pass on state the warm reset left.
  CHK-COLD-REINIT : after a cold reset (rst_ni resense), both banks == reset default (probe too).
  CHK-COLD-BANK   : the cold reset clears every register of both banks.

Access during the warm reset, once as a read and once as a write of SCRATCH_WARM[0] from the
SMN-inbound external master through an inbound-filter entry the CPU-LSU programs. The golden is
hw/sys/sep/doc/clk_rst.adoc: while the watchdog reset holds the warm scratch registers in reset,
an access to them completes with SLVERR and read data 0. The access starts _SETTLE clocks after
wdt_rst_ni_i asserts, outside the first clk_i cycles that clk_rst.adoc exempts.
  CTRL-WARM-RST-PATH-RD/WR    : with the bank out of reset, the external write and read answer
                                OKAY and both masters see the written values.
  CTRL-WARM-RST-HELD-RD/WR    : with wdt_rst_ni_i low, the bank's reset reads 0.
  CHK-WARM-RST-SLVERR-RD      : the external read completes before its VIP timeout with SLVERR
                                and read data 0.
  CHK-WARM-RST-SLVERR-WR      : the external write completes before its VIP timeout with SLVERR.
  CHK-WARM-RST-NOSTORE-WR     : after wdt_rst_ni_i releases, scratch_warm0_probe_o and a CPU-LSU
                                read show the reset default, so the refused write stored nothing.
  CHK-WARM-RST-RELEASE-RD/WR  : after the release, with no cold reset, an external write and read
                                of SCRATCH_WARM[0] answer OKAY with the written value on the bus
                                and on scratch_warm0_probe_o, and so do a CPU-LSU write and read.

Pipelined warm-bank traffic, last. Three back-to-back writes to SCRATCH_WARM[1..3] (AWID 1..3)
and one read of SCRATCH_WARM[4] (ARID 4) go out on the CPU-LSU master together, the read a fixed
number of clocks after the first write (before it for a negative skew). A calibration burst of
the three writes alone measures S, the clocks from its first AW handshake to its last B handshake
on s_axi, and the skew steps by one clock from -(S + 4) to S + 4, so the read meets every point of
the write burst on its way through the system CSR fabric. Nothing is held. The golden is the RDL
(sep_scratch.rdl:13-17, data[31:0] sw=rw: a register holds the last value written) and the AXI
response rules (IHI 0022E A3.2.1, A5.3: one response per request, carrying its request's ID).
  CHK-SCRATCH-WARM-PIPE-WR  : in every burst each write answers one OKAY B with its own BID, and
                              each written register then reads back the value of that burst.
  CHK-SCRATCH-WARM-PIPE-RD  : in every burst the read answers one OKAY R with RID 4 and the value
                              written to SCRATCH_WARM[4] before the sweep.
  CTRL-SCRATCH-WARM-PIPE    : the AR handshake fell at every clock offset from -S to S from the
                              first AW handshake of its burst, and at least one read was
                              outstanding on s_axi together with a write.
``+sep_neg_scratch_pipe=wr`` writes the complement of the second value in the skew-0 burst
(CHK-SCRATCH-WARM-PIPE-WR fails on the readback); ``+sep_neg_scratch_pipe=rd`` sends the skew-0 read
to SCRATCH_WARM[5], which holds a different value (CHK-SCRATCH-WARM-PIPE-RD fails).

Write split by a warm reset, last. The SMN-inbound external master holds W while the AW of a
write to SCRATCH_WARM[0] (the largest AWID) reaches the warm bank. A wdt_rst_ni_i low pulse
resets the bank, and W is released after the reset release, so the bank takes a W with no AW.
hw/sys/sep/doc/clk_rst.adoc: an access in progress when the reset asserts can receive no
response, and System CSR accesses then stall until a cold reset. So the B is not graded.
  CTRL-SCRATCH-WARM-WLOST   : one AW handshake at the warm bank port while W is held, the bank
                              reset low then high, then one W handshake at the bank port with no
                              AW handshake there since the reset.
  INFO-SCRATCH-WARM-WLOST-B : whether the B returned within _WLOST_B_CYCLES clocks, its response,
                              and scratch_warm0_probe_o after the W.
  CTRL-SCRATCH-WARM-WLOST-COLDRST : the cold reset reached the DUT: on the last clock of the
                              rst_ni hold dbg_sep_reset_n_o reads 0. The reset helper fails the
                              leaf with its own message if sep_fuse_sense_done_o is not 0 there,
                              or if the SEP reset release, fuse sense or SRAM zeroing does not
                              follow within its bounds.
  CHK-SCRATCH-WARM-WLOST-RECOVER : after a cold reset (rst_ni), a CPU-LSU write of SCRATCH_WARM[0]
                              and of SCRATCH_COLD[0] answer OKAY, and both registers read back the
                              written values over the CPU-LSU master and on the probes
                              (clk_rst.adoc; sep_scratch.rdl:13-17).
``+sep_neg_scratch_wlost`` reads back the warm register after a write of the complement of its
value (CHK-SCRATCH-WARM-WLOST-RECOVER fails on the readback). ``+sep_neg_scratch_wlost_noreset``
skips the cold reset, so the recovery accesses meet the stall and CHK-SCRATCH-WARM-WLOST-RECOVER
fails with each access that timed out named by its missing B or R handshake.

Cold-domain isolation is shown by CHK-WARM-CLEAR / CHK-WARM-RETAIN: dbg_sep_reset_n_o has no
fan-out from wdt_rst_ni_i, so a check that it stays 1 could not fail.

no_cpu / +skip_fuse_sense: the banks are reached over the CPU-LSU AXI splice and the reset
stimulus is the wdt_rst_ni_i / rst_ni primary inputs; no OTP data is read.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from seq_lib.sep_abr_bus_seq import AbrBusWatch, BusRecord
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_axi_held_pipe_seq import (
    PIPE_HOLD_CYCLES,
    PIPE_ISSUE_CYCLES,
    PipeAccess,
    skewed_burst,
    wait_until,
)
from seq_lib.sep_inbound_filter_rule_seq import (
    RESP_OKAY,
    RESP_SLVERR,
    SepInboundFilter,
    SepInboundFilterCfg,
)
from seq_lib.sep_scratch_reset_seq import (
    COLD_PATTERN,
    COLD_PATTERN2,
    COLD_PATTERNS,
    SCRATCH_COLD_0,
    SCRATCH_COLD_ADDRS,
    SCRATCH_N,
    SCRATCH_RESET_DEFAULT,
    SCRATCH_STRIDE,
    SCRATCH_WARM_0,
    SCRATCH_WARM_ADDRS,
    WARM_PATTERN,
    WARM_PATTERN2,
    WARM_PATTERNS,
    SepScratchReset,
)

# Cycles to let the async reset settle after a wdt_rst_ni / rst_ni edge.
_SETTLE = 20
# VIP timeout of each reset-window and post-release access; a timeout fails the
# check that issued the access.
_ACCESS_NS = 20_000
_EXT_PATTERN = 0x3C3C_C3C3
# Data of the external write issued while the bank is held in reset.
_HELD_PATTERN = 0x5EED_A11E
# Pipelined warm-bank leg: written registers and their AWIDs, the read register and its ARID.
_PIPE_WR_REGS = (1, 2, 3)
_PIPE_WR_IDS = (1, 2, 3)
_PIPE_RD_REG = 4
_PIPE_RD_ID = 4
_PIPE_DECOY_REG = 5
_PIPE_RD_PATTERN = 0x4EAD_0404
_PIPE_DECOY_PATTERN = 0x4EAD_0505
# Clocks the skew sweep extends past the measured burst span on each side.
_PIPE_MARGIN = 4
# Largest calibration span the sweep accepts. The sweep runs 2 * (S + margin) + 1
# bursts of about 2.5 * S clocks each, about 5 * S^2 clocks: S = 40 is about 8k
# clocks (10 us), which keeps the leg near 16 s of Verilator wall time.
_PIPE_SPAN_MAX = 40
_NEG_PIPE = "sep_neg_scratch_pipe"
# Write split by a warm reset: its data, the clocks the B may take, the recovery values.
_WLOST_PATTERN = 0x10CA_57A1
_WLOST_B_CYCLES = 2_000
_WLOST_RECOVER_WARM = 0x5CAA_7E01
_WLOST_RECOVER_COLD = 0x5CAA_7E02
_NEG_WLOST = "sep_neg_scratch_wlost"
_NEG_WLOST_NORESET = "sep_neg_scratch_wlost_noreset"


def _pipe_pattern(burst: int, k: int) -> int:
    """Value of write ``k`` in burst ``burst``; it differs from every other burst's."""
    return 0x9A00_0000 | ((burst & 0xFFF) << 8) | (0x10 * (k + 1))


@pyuvm.test()
class sep_warm_cold_reset_scratch_test(sep_base_test):
    """Warm reset clears the warm scratch bank; the cold bank survives until a
    cold reset clears both."""

    def _scratch_cold_probe(self, idx: int) -> int:
        """Slice cold-bank word ``idx`` (32b) out of the 256b scratch_cold_probe_o.

        Only the slice being read is required to be known: CHK-COLD-REINIT and
        CHK-COLD-BANK expect zero there, so an X in it must raise. The other
        seven words may legitimately be X and are not demanded.
        """
        probe = self.rd_known(cocotb.top.scratch_cold_probe_o, 0xFFFF_FFFF << (32 * idx))
        return (probe >> (32 * idx)) & 0xFFFF_FFFF

    async def _check_reset_obs(self, sig, name: str, expected: int) -> None:
        """Assert a reset observable equals an exact value.

        ``rd`` raises on an X/Z bit, so neither ``== 0`` nor ``== 1`` can hold
        for an observable nothing drives.
        """
        val = self.rd(sig)
        if val != expected:
            raise AssertionError(f"{name}: expected {expected}, got {val}")
        self.logger.info("PASS: %s == %d", name, expected)

    async def _open_warm_window(self) -> None:
        """Program inbound filter entry 0 to admit reads and writes of the warm bank."""
        end = SCRATCH_WARM_ADDRS[-1] + SCRATCH_STRIDE - 1
        await SepInboundFilter(self).program_rule(
            SepInboundFilterCfg(entry=0, allow_addr=SCRATCH_WARM_0),
            read_allowed=True,
            write_allowed=True,
            end_addr=end,
        )

    async def _ext(self, op: SepAxiOp, addr: int, wdata: int = 0) -> SepAxiAccessSeq:
        """One 32-bit access on the SMN-inbound external master."""
        seq = SepAxiAccessSeq(
            f"warm_rst_ext_{op.name.lower()}",
            op=op,
            addr=addr,
            wdata=wdata,
            length=4,
            size=2,
            allow_unverified_write_resp=op is SepAxiOp.WRITE,
        )
        await self.start_ext_seq(seq)
        return seq

    async def _ext_path_check(self, tag: str) -> None:
        """The external master reaches the warm bank: a write and a read answer OKAY
        and the CPU-LSU read and the external read return the written values."""
        wr = await self._ext(SepAxiOp.WRITE, SCRATCH_WARM_0, _EXT_PATTERN)
        lsu = await self.scr.read(SCRATCH_WARM_0)
        await self.scr.write(SCRATCH_WARM_0, WARM_PATTERN)
        rd = await self._ext(SepAxiOp.READ, SCRATCH_WARM_0)
        rdata = rd.rdata & 0xFFFF_FFFF
        line = (
            f"ext_wr_resp={wr.resp_code} lsu_rd=0x{lsu:08x} ext_rd_resp={rd.resp_code} "
            f"ext_rd=0x{rdata:08x}"
        )
        assert (
            wr.resp_code == RESP_OKAY
            and lsu == _EXT_PATTERN
            and rd.resp_code == RESP_OKAY
            and rdata == WARM_PATTERN
        ), f"{tag} FAIL: {line} (want OKAY, 0x{_EXT_PATTERN:08x}, OKAY, 0x{WARM_PATTERN:08x})"
        self.logger.info("%s PASS: %s", tag, line)

    async def _access(self, axi, addr: int, wdata: int | None = None):
        """One bounded 32-bit read (``wdata`` None) or write on VIP master ``axi``;
        the result reports a timeout instead of raising."""
        kw = {"size": 2, "check_response": False, "timeout_ns": _ACCESS_NS, "allow_timeout": True}
        if wdata is None:
            return await axi.read_bytes_result(addr, 4, **kw)
        return await axi.write_bytes_result(addr, wdata.to_bytes(4, "little"), **kw)

    async def _reset_window_leg(self, *, write: bool) -> None:
        """One external access to warm SCRATCH[0] while wdt_rst_ni_i holds the bank in
        reset, graded against clk_rst.adoc, then the path after the release."""
        dut = cocotb.top
        kind = "WR" if write else "RD"
        ext = self.env.ext_axi_agent.driver.axi
        lsu = self.env.axi_agent.driver.axi
        await self._open_warm_window()
        await self._ext_path_check(f"CTRL-WARM-RST-PATH-{kind}")

        dut.wdt_rst_ni_i.value = 0
        await ClockCycles(dut.clk_i, _SETTLE)
        arst_n = self.rd(dut.scratch_warm_arst_n_o)
        assert arst_n == 0, (
            f"CTRL-WARM-RST-HELD-{kind} FAIL: scratch_warm_arst_n={arst_n} (want the bank in reset)"
        )
        self.logger.info("CTRL-WARM-RST-HELD-%s PASS: warm bank reset low", kind)

        # --- CHK-WARM-RST-SLVERR: clk_rst.adoc, an access during the reset completes
        # with SLVERR and read data 0 ---
        r = await self._access(ext, SCRATCH_WARM_0, _HELD_PATTERN if write else None)
        line = f"timed_out={r.timed_out} resp={r.resp}"
        ok = not r.timed_out and r.resp == RESP_SLVERR
        want = f"no timeout within {_ACCESS_NS} ns, SLVERR={RESP_SLVERR}"
        if not write:
            rdata = r.data & 0xFFFF_FFFF
            line += f" rdata=0x{rdata:08x}"
            ok = ok and rdata == 0
            want += ", read data 0x00000000"
        assert ok, f"CHK-WARM-RST-SLVERR-{kind} FAIL: {line} (want {want})"
        self.logger.info("CHK-WARM-RST-SLVERR-%s PASS: %s (want %s)", kind, line, want)

        dut.wdt_rst_ni_i.value = 1
        await ClockCycles(dut.clk_i, _SETTLE)

        # --- CHK-WARM-RST-NOSTORE-WR: the refused write stored nothing ---
        if write:
            probe = self.rd(dut.scratch_warm0_probe_o)
            rd = await self._access(lsu, SCRATCH_WARM_0)
            rdata = rd.data & 0xFFFF_FFFF
            line = (
                f"probe=0x{probe:08x} lsu_rd_timed_out={rd.timed_out} lsu_rd_resp={rd.resp} "
                f"lsu_rd=0x{rdata:08x} refused_wdata=0x{_HELD_PATTERN:08x}"
            )
            assert (
                probe == SCRATCH_RESET_DEFAULT
                and not rd.timed_out
                and rd.resp == RESP_OKAY
                and rdata == SCRATCH_RESET_DEFAULT
            ), (
                f"CHK-WARM-RST-NOSTORE-WR FAIL: {line} (want reset default "
                f"0x{SCRATCH_RESET_DEFAULT:08x} on the probe and an OKAY CPU-LSU read)"
            )
            self.logger.info("CHK-WARM-RST-NOSTORE-WR PASS: %s", line)

        # --- CHK-WARM-RST-RELEASE: the path works after the release, no cold reset ---
        ext_wr = await self._access(ext, SCRATCH_WARM_0, _EXT_PATTERN)
        ext_probe = self.rd(dut.scratch_warm0_probe_o)
        ext_rd = await self._access(ext, SCRATCH_WARM_0)
        lsu_wr = await self._access(lsu, SCRATCH_WARM_0, WARM_PATTERN)
        lsu_probe = self.rd(dut.scratch_warm0_probe_o)
        lsu_rd = await self._access(lsu, SCRATCH_WARM_0)
        acc = (ext_wr, ext_rd, lsu_wr, lsu_rd)
        ext_rdata = ext_rd.data & 0xFFFF_FFFF
        lsu_rdata = lsu_rd.data & 0xFFFF_FFFF
        line = (
            f"timed_out={[a.timed_out for a in acc]} resp={[a.resp for a in acc]} "
            f"ext_probe=0x{ext_probe:08x} ext_rd=0x{ext_rdata:08x} "
            f"lsu_probe=0x{lsu_probe:08x} lsu_rd=0x{lsu_rdata:08x}"
        )
        assert (
            all(not a.timed_out and a.resp == RESP_OKAY for a in acc)
            and ext_probe == _EXT_PATTERN
            and ext_rdata == _EXT_PATTERN
            and lsu_probe == WARM_PATTERN
            and lsu_rdata == WARM_PATTERN
        ), (
            f"CHK-WARM-RST-RELEASE-{kind} FAIL: {line} (want four OKAY accesses, "
            f"0x{_EXT_PATTERN:08x} on the external master and its probe, "
            f"0x{WARM_PATTERN:08x} on the CPU-LSU master and its probe)"
        )
        self.logger.info("CHK-WARM-RST-RELEASE-%s PASS: %s", kind, line)

    async def _pipe_burst(
        self, drv, rec: BusRecord, burst: int, skew: int | None, neg: str | None
    ) -> tuple[int, int, int, bool]:
        """One burst of the pipelined leg, graded; ``skew`` None issues the writes alone.

        Returns (first AW clock, last B clock, read clock or -1, read outstanding with a write).
        """
        clk = cocotb.top.clk_i
        pats = [_pipe_pattern(burst, k) for k in range(len(_PIPE_WR_REGS))]
        wdata = list(pats)
        rd_reg = _PIPE_RD_REG
        if skew == 0 and neg == "wr":
            wdata[1] ^= 0xFFFF_FFFF
        if skew == 0 and neg == "rd":
            rd_reg = _PIPE_DECOY_REG
        writes = [
            PipeAccess(SCRATCH_WARM_ADDRS[r], i, 2, v.to_bytes(4, "little"))
            for r, i, v in zip(_PIPE_WR_REGS, _PIPE_WR_IDS, wdata, strict=True)
        ]
        reads = (
            []
            if skew is None
            else [PipeAccess(SCRATCH_WARM_ADDRS[rd_reg], _PIPE_RD_ID, 2, nbytes=4)]
        )
        aw0, ar0, b0, r0 = len(rec.aw), len(rec.ar), len(rec.b), len(rec.r)
        wevs, revs = await skewed_burst(drv, writes, reads, skew or 0)
        await ClockCycles(clk, 2)
        aws, ars, bs, rs = rec.aw[aw0:], rec.ar[ar0:], rec.b[b0:], rec.r[r0:]

        resp = [worst_resp(getattr(ev.data, "resp", None)) if ev.is_set() else -1 for ev in wevs]
        rb_evs = (
            await skewed_burst(drv, [], [PipeAccess(a.addr, 0, 2, nbytes=4) for a in writes], 0)
        )[1]
        rb = [
            int.from_bytes(bytes(ev.data.data[:4]), "little") if ev.is_set() else -1
            for ev in rb_evs
        ]
        rb_resp = [
            worst_resp(getattr(ev.data, "resp", None)) if ev.is_set() else -1 for ev in rb_evs
        ]
        line = (
            f"burst={burst} skew={skew} resp={resp} bid={[b[1] for b in bs]} "
            f"bresp={[b[2] for b in bs]} readback={[hex(v) for v in rb]} rb_resp={rb_resp} "
            f"expect={[hex(v) for v in pats]}"
        )
        ok = (
            all(r == RESP_OKAY for r in resp)
            and sorted(b[1] for b in bs) == sorted(_PIPE_WR_IDS)
            and all(b[2] == RESP_OKAY for b in bs)
            and rb == pats
            and all(r == RESP_OKAY for r in rb_resp)
        )
        assert ok, (
            f"CHK-SCRATCH-WARM-PIPE-WR FAIL: {line} (want one OKAY B per write with BIDs "
            f"{list(_PIPE_WR_IDS)} and each register reading back its value, sep_scratch.rdl:13-17)"
        )
        first_aw, last_b = aws[0][0], bs[-1][0]
        if skew is None:
            self.logger.info("INFO-SCRATCH-WARM-PIPE calibration: %s", line)
            return first_aw, last_b, -1, False

        rev = revs[0]
        rresp = worst_resp(getattr(rev.data, "resp", None)) if rev.is_set() else -1
        rdata = int.from_bytes(bytes(rev.data.data[:4]), "little") if rev.is_set() else -1
        rline = (
            f"burst={burst} skew={skew} resp={rresp} rid={[r[1] for r in rs]} "
            f"rdata=0x{rdata & 0xFFFF_FFFF:08x} expect=0x{_PIPE_RD_PATTERN:08x}"
        )
        assert (
            rresp == RESP_OKAY
            and [r[1] for r in rs] == [_PIPE_RD_ID]
            and rs[0][2] == RESP_OKAY
            and rdata == _PIPE_RD_PATTERN
        ), (
            f"CHK-SCRATCH-WARM-PIPE-RD FAIL: {rline} (want one OKAY R with RID {_PIPE_RD_ID} "
            "and the value SCRATCH_WARM[4] holds, sep_scratch.rdl:13-17)"
        )
        ar_clk, r_clk = ars[0][0], rs[0][0]
        overlap = ar_clk <= last_b and r_clk >= first_aw
        self.logger.info(
            "INFO-SCRATCH-WARM-PIPE %s | %s | ar_minus_first_aw=%d overlap=%d",
            line,
            rline,
            ar_clk - first_aw,
            int(overlap),
        )
        return first_aw, last_b, ar_clk, overlap

    async def _warm_pipe_leg(self) -> None:
        """Writes and a read of the warm bank outstanding together at every clock skew."""
        neg = cocotb.plusargs.get(_NEG_PIPE)
        if neg is not None:
            if neg not in ("wr", "rd"):
                raise ValueError(f"+{_NEG_PIPE}={neg}: expected wr or rd")
            self.logger.info(
                "INFO-NEG-CONTROL: +%s=%s changes the skew-0 burst; CHK-SCRATCH-WARM-PIPE-%s "
                "must fail",
                _NEG_PIPE,
                neg,
                neg.upper(),
            )
        await self.scr.write(SCRATCH_WARM_ADDRS[_PIPE_RD_REG], _PIPE_RD_PATTERN)
        await self.scr.write(SCRATCH_WARM_ADDRS[_PIPE_DECOY_REG], _PIPE_DECOY_PATTERN)
        drv = self.env.axi_agent.driver.axi.driver
        watch = AbrBusWatch(("s_axi",))
        rec = watch.rec["s_axi"]
        watch.start()
        deltas: set[int] = set()
        overlaps = 0
        try:
            first_aw, last_b, _, _ = await self._pipe_burst(drv, rec, 0, None, neg)
            span = last_b - first_aw
            if span > _PIPE_SPAN_MAX:
                raise AssertionError(
                    f"CTRL-MISSING SCRATCH-WARM-PIPE: calibration span={span} clocks exceeds "
                    f"the sweep bound {_PIPE_SPAN_MAX} (first AW at {first_aw}, last B at "
                    f"{last_b} on s_axi)"
                )
            skews = range(-(span + _PIPE_MARGIN), span + _PIPE_MARGIN + 1)
            for burst, skew in enumerate(skews, start=1):
                first_aw, _, ar_clk, overlap = await self._pipe_burst(drv, rec, burst, skew, neg)
                deltas.add(ar_clk - first_aw)
                overlaps += int(overlap)
        finally:
            watch.stop()
        missing = sorted(set(range(-span, span + 1)) - deltas)
        ctrl = (
            f"span={span} skews={skews.start}..{skews.stop - 1} bursts={len(skews)} "
            f"ar_offsets={min(deltas)}..{max(deltas)} missing={missing} overlapping={overlaps}"
        )
        if missing or overlaps == 0:
            raise AssertionError(
                f"CTRL-MISSING SCRATCH-WARM-PIPE: {ctrl} (want an AR handshake at every offset "
                "from -span to span of the first AW, and a read outstanding with a write)"
            )
        self.logger.info("CTRL-SCRATCH-WARM-PIPE PASS: %s", ctrl)
        self.logger.info(
            "CHK-SCRATCH-WARM-PIPE-WR PASS: %d bursts of %d writes, each write one OKAY B with its "
            "own BID and each register read back the value of its burst",
            len(skews) + 1,
            len(_PIPE_WR_REGS),
        )
        self.logger.info(
            "CHK-SCRATCH-WARM-PIPE-RD PASS: %d reads of SCRATCH_WARM[%d], each one OKAY R with "
            "RID %d and 0x%08x",
            len(skews),
            _PIPE_RD_REG,
            _PIPE_RD_ID,
            _PIPE_RD_PATTERN,
        )

    async def _warm_bank_watch(self, log: dict) -> None:
        """Record AW and W handshakes and reset edges at the warm bank port.

        ``log`` gets (cycle) lists ``aw``, ``w``, ``rst_low``, ``rst_high`` and the
        current ``cycle``. Sampled in ReadOnly after each clock edge.
        """
        dut = cocotb.top
        prev = 1
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            log["cycle"] += 1
            c = log["cycle"]
            aw = self.rd(dut.scratch_warm_axil_awvalid_o) & self.rd(dut.scratch_warm_axil_awready_o)
            w = self.rd(dut.scratch_warm_axil_wvalid_o) & self.rd(dut.scratch_warm_axil_wready_o)
            if aw:
                log["aw"].append(c)
            if w:
                log["w"].append(c)
            arst = self.rd(dut.scratch_warm_arst_n_o)
            if arst != prev:
                log["rst_high" if arst else "rst_low"].append(c)
            prev = arst

    async def _warm_wlost_leg(self) -> None:
        """A warm reset between the AW and the W of a write to the warm bank, then the
        cold reset that clk_rst.adoc requires."""
        dut = cocotb.top
        neg = _NEG_WLOST in cocotb.plusargs
        noreset = _NEG_WLOST_NORESET in cocotb.plusargs
        if neg and noreset:
            raise ValueError(f"+{_NEG_WLOST} and +{_NEG_WLOST_NORESET} are separate controls")
        if neg or noreset:
            self.logger.info(
                "INFO-NEG-CONTROL: +%s %s; CHK-SCRATCH-WARM-WLOST-RECOVER must fail",
                _NEG_WLOST if neg else _NEG_WLOST_NORESET,
                "writes the complement of the recovery value"
                if neg
                else "skips the cold reset before the recovery accesses",
            )
        await self._open_warm_window()
        drv = self.env.ext_axi_agent.driver.axi.driver
        w_hold = drv.channels["w_delay"]
        awid = (1 << len(dut.m_axi_awid)) - 1
        log: dict = {"cycle": 0, "aw": [], "w": [], "rst_low": [], "rst_high": []}
        watch = cocotb.start_soon(self._warm_bank_watch(log))
        try:
            w_hold.pause = True
            ev = drv.init_write(
                SCRATCH_WARM_0, _WLOST_PATTERN.to_bytes(4, "little"), awid=awid, size=2
            )
            if not await wait_until(lambda: len(log["aw"]) >= 1, PIPE_ISSUE_CYCLES):
                raise AssertionError(
                    "CTRL-MISSING SCRATCH-WARM-WLOST: no AW handshake at the warm bank port "
                    f"within {PIPE_ISSUE_CYCLES} clocks of the external write with W held"
                )
            await ClockCycles(dut.clk_i, PIPE_HOLD_CYCLES)
            aw_held, w_held = len(log["aw"]), len(log["w"])
            dut.wdt_rst_ni_i.value = 0
            await ClockCycles(dut.clk_i, _SETTLE)
            dut.wdt_rst_ni_i.value = 1
            await ClockCycles(dut.clk_i, _SETTLE)
            rel = log["cycle"]
            w_hold.pause = False
            if not await wait_until(lambda: len(log["w"]) >= 1, PIPE_ISSUE_CYCLES):
                raise AssertionError(
                    "CTRL-MISSING SCRATCH-WARM-WLOST: no W handshake at the warm bank port "
                    f"within {PIPE_ISSUE_CYCLES} clocks of the W release"
                )
            await ClockCycles(dut.clk_i, PIPE_HOLD_CYCLES)
            b_back = await wait_until(ev.is_set, _WLOST_B_CYCLES)
        finally:
            w_hold.pause = False
            watch.cancel()
        ctrl = (
            f"awid={awid} aw_while_w_held={aw_held} w_while_w_held={w_held} "
            f"bank_rst_low={log['rst_low']} bank_rst_high={log['rst_high']} "
            f"w_release_cycle={rel} bank_aw={log['aw']} bank_w={log['w']}"
        )
        low, high = log["rst_low"], log["rst_high"]
        aimed = (
            aw_held == 1
            and w_held == 0
            and len(low) == 1
            and len(high) == 1
            and log["aw"][0] < low[0] < high[0] <= rel
            and len(log["w"]) == 1
            and log["w"][0] > rel
            and len(log["aw"]) == 1
        )
        if not aimed:
            raise AssertionError(
                f"CTRL-MISSING SCRATCH-WARM-WLOST: {ctrl} (want one AW at the warm bank while "
                "W was held, the bank reset low then high, then one W there with no new AW)"
            )
        self.logger.info("CTRL-SCRATCH-WARM-WLOST PASS: %s", ctrl)
        bresp = worst_resp(getattr(ev.data, "resp", None)) if b_back else -1
        self.logger.info(
            "INFO-SCRATCH-WARM-WLOST-B b_returned=%d resp=%d within=%d probe=0x%08x "
            "(clk_rst.adoc: an access in progress when the reset asserts can receive no "
            "response, and System CSR accesses then stall until a cold reset)",
            int(b_back),
            bresp,
            _WLOST_B_CYCLES,
            self.rd(dut.scratch_warm0_probe_o, allow_unknown=True),
        )

        if not noreset:
            rst = await self.pulse_rst_ni()
            coldrst = (
                f"sep_reset_n_at_hold_end={rst['sep_reset_n_at_hold_end']} "
                f"release_clks={rst['release_clks']}"
            )
            if rst["sep_reset_n_at_hold_end"] != 0:
                raise AssertionError(
                    f"CTRL-MISSING SCRATCH-WARM-WLOST-COLDRST: {coldrst} (want sep_reset_n 0 on "
                    "the last clock of the rst_ni hold)"
                )
            self.logger.info("CTRL-SCRATCH-WARM-WLOST-COLDRST PASS: %s", coldrst)
        lsu = self.env.axi_agent.driver.axi
        warm_wr = _WLOST_RECOVER_WARM ^ (0xFFFF_FFFF if neg else 0)
        acc = [
            await self._access(lsu, SCRATCH_WARM_0, warm_wr),
            await self._access(lsu, SCRATCH_COLD_0, _WLOST_RECOVER_COLD),
            await self._access(lsu, SCRATCH_WARM_0),
            await self._access(lsu, SCRATCH_COLD_0),
        ]
        warm_rd = acc[2].data & 0xFFFF_FFFF
        cold_rd = acc[3].data & 0xFFFF_FFFF
        warm_probe = self.rd(dut.scratch_warm0_probe_o)
        cold_probe = self._scratch_cold_probe(0)
        names = (
            "B of the SCRATCH_WARM[0] write",
            "B of the SCRATCH_COLD[0] write",
            "R of the SCRATCH_WARM[0] read",
            "R of the SCRATCH_COLD[0] read",
        )
        missing = [n for n, a in zip(names, acc, strict=True) if a.timed_out]
        line = (
            f"timed_out={[a.timed_out for a in acc]} missing={missing} "
            f"resp={[a.resp for a in acc]} warm_rd=0x{warm_rd:08x} warm_probe=0x{warm_probe:08x} "
            f"cold_rd=0x{cold_rd:08x} cold_probe=0x{cold_probe:08x}"
        )
        assert (
            all(not a.timed_out and a.resp == RESP_OKAY for a in acc)
            and warm_rd == warm_probe == _WLOST_RECOVER_WARM
            and cold_rd == cold_probe == _WLOST_RECOVER_COLD
        ), (
            f"CHK-SCRATCH-WARM-WLOST-RECOVER FAIL: {line} (want four OKAY CPU-LSU accesses after "
            f"the cold reset, 0x{_WLOST_RECOVER_WARM:08x} in SCRATCH_WARM[0] and "
            f"0x{_WLOST_RECOVER_COLD:08x} in SCRATCH_COLD[0], clk_rst.adoc, sep_scratch.rdl:13-17)"
        )
        self.logger.info("CHK-SCRATCH-WARM-WLOST-RECOVER PASS: %s", line)

    async def run_scenario(self) -> None:
        dut = cocotb.top
        await self.bring_up_no_cpu()
        self.scr = SepScratchReset(self)

        # --- CHK-NONVAC: writes land + banks AXI-live ---
        await self.scr.write(SCRATCH_WARM_0, WARM_PATTERN)
        await self.scr.write(SCRATCH_COLD_0, COLD_PATTERN)
        warm_rb = await self.scr.read(SCRATCH_WARM_0)
        cold_rb = await self.scr.read(SCRATCH_COLD_0)
        assert warm_rb == WARM_PATTERN, (
            f"CHK-NONVAC warm write/readback 0x{warm_rb:08x} != 0x{WARM_PATTERN:08x}"
        )
        assert cold_rb == COLD_PATTERN, (
            f"CHK-NONVAC cold write/readback 0x{cold_rb:08x} != 0x{COLD_PATTERN:08x}"
        )
        probe0 = self._scratch_cold_probe(0)
        assert probe0 == COLD_PATTERN, (
            f"CHK-NONVAC cold probe 0x{probe0:08x} != 0x{COLD_PATTERN:08x}"
        )
        self.logger.info(
            "CHK-NONVAC PASS: SCRATCH_WARM[0]=0x%08x SCRATCH_COLD[0]=0x%08x (probe agrees)",
            warm_rb,
            cold_rb,
        )

        # --- CHK-BANK-ALIAS: every index of both banks stores independently ---
        # One index cannot prove the address decode: a bank whose registers alias, or
        # whose warm and cold instances share storage, still passes an index-0 check.
        await self.scr.write_bank(SCRATCH_WARM_ADDRS, WARM_PATTERNS)
        await self.scr.write_bank(SCRATCH_COLD_ADDRS, COLD_PATTERNS)
        warm_bank = await self.scr.read_bank(SCRATCH_WARM_ADDRS)
        cold_bank = await self.scr.read_bank(SCRATCH_COLD_ADDRS)
        for idx in range(SCRATCH_N):
            assert warm_bank[idx] == WARM_PATTERNS[idx], (
                f"CHK-BANK-ALIAS SCRATCH_WARM[{idx}]=0x{warm_bank[idx]:08x} != "
                f"0x{WARM_PATTERNS[idx]:08x}"
            )
            assert cold_bank[idx] == COLD_PATTERNS[idx], (
                f"CHK-BANK-ALIAS SCRATCH_COLD[{idx}]=0x{cold_bank[idx]:08x} != "
                f"0x{COLD_PATTERNS[idx]:08x}"
            )
            probe_i = self._scratch_cold_probe(idx)
            assert probe_i == COLD_PATTERNS[idx], (
                f"CHK-BANK-ALIAS cold probe[{idx}]=0x{probe_i:08x} != 0x{COLD_PATTERNS[idx]:08x}"
            )
        self.logger.info(
            "CHK-BANK-ALIAS PASS: all %d warm and %d cold scratch registers hold their own "
            "pattern (probe agrees word-by-word) -- no index or bank aliasing",
            SCRATCH_N,
            SCRATCH_N,
        )

        # --- CHK-WARM-RST: wdt_rst_ni pulse drives sep_cpu_reset_n 1->0->1 ---
        await self._check_reset_obs(
            dut.sep_cpu_reset_n_o, "CHK-WARM-RST baseline sep_cpu_reset_n", 1
        )
        dut.wdt_rst_ni_i.value = 0
        await ClockCycles(dut.clk_i, _SETTLE)
        await self._check_reset_obs(
            dut.sep_cpu_reset_n_o, "CHK-WARM-RST asserted sep_cpu_reset_n", 0
        )
        dut.wdt_rst_ni_i.value = 1
        await ClockCycles(dut.clk_i, _SETTLE)
        await self._check_reset_obs(
            dut.sep_cpu_reset_n_o, "CHK-WARM-RST released sep_cpu_reset_n", 1
        )
        self.logger.info("CHK-WARM-RST PASS: warm reset asserted and released sep_cpu_reset_n")

        # --- CHK-WARM-CLEAR: warm bank cleared by the warm reset ---
        warm_post = await self.scr.read(SCRATCH_WARM_0)
        assert warm_post == SCRATCH_RESET_DEFAULT, (
            f"CHK-WARM-CLEAR SCRATCH_WARM[0]=0x{warm_post:08x} != reset default "
            f"0x{SCRATCH_RESET_DEFAULT:08x}"
        )
        self.logger.info("CHK-WARM-CLEAR PASS: SCRATCH_WARM[0] cleared to 0x%08x", warm_post)

        # --- CHK-WARM-RETAIN: cold bank survives the warm reset ---
        cold_post = await self.scr.read(SCRATCH_COLD_0)
        assert cold_post == COLD_PATTERN, (
            f"CHK-WARM-RETAIN SCRATCH_COLD[0]=0x{cold_post:08x} != 0x{COLD_PATTERN:08x}"
        )
        probe_post = self._scratch_cold_probe(0)
        assert probe_post == COLD_PATTERN, (
            f"CHK-WARM-RETAIN cold probe 0x{probe_post:08x} != 0x{COLD_PATTERN:08x}"
        )
        self.logger.info(
            "CHK-WARM-RETAIN PASS: SCRATCH_COLD[0] retained 0x%08x (probe agrees)", cold_post
        )

        # --- CHK-WARM-BANK: the domain split holds for every index, not just 0 ---
        warm_bank_post = await self.scr.read_bank(SCRATCH_WARM_ADDRS)
        cold_bank_post = await self.scr.read_bank(SCRATCH_COLD_ADDRS)
        for idx in range(SCRATCH_N):
            assert warm_bank_post[idx] == SCRATCH_RESET_DEFAULT, (
                f"CHK-WARM-BANK SCRATCH_WARM[{idx}]=0x{warm_bank_post[idx]:08x} not cleared "
                f"by the warm reset"
            )
            assert cold_bank_post[idx] == COLD_PATTERNS[idx], (
                f"CHK-WARM-BANK SCRATCH_COLD[{idx}]=0x{cold_bank_post[idx]:08x} != "
                f"0x{COLD_PATTERNS[idx]:08x} (cold register lost its value to a warm reset)"
            )
            probe_i = self._scratch_cold_probe(idx)
            assert probe_i == COLD_PATTERNS[idx], (
                f"CHK-WARM-BANK cold probe[{idx}]=0x{probe_i:08x} != 0x{COLD_PATTERNS[idx]:08x}"
            )
        self.logger.info(
            "CHK-WARM-BANK PASS: the warm reset cleared all %d warm registers and left all "
            "%d cold registers at their patterns (probe agrees)",
            SCRATCH_N,
            SCRATCH_N,
        )

        # --- CHK-WARM-RECOVER: both banks writable again post-warm-reset ---
        await self.scr.write(SCRATCH_WARM_0, WARM_PATTERN2)
        await self.scr.write(SCRATCH_COLD_0, COLD_PATTERN2)
        warm_rec = await self.scr.read(SCRATCH_WARM_0)
        cold_rec = await self.scr.read(SCRATCH_COLD_0)
        assert warm_rec == WARM_PATTERN2, (
            f"CHK-WARM-RECOVER SCRATCH_WARM[0]=0x{warm_rec:08x} != 0x{WARM_PATTERN2:08x}"
        )
        assert cold_rec == COLD_PATTERN2, (
            f"CHK-WARM-RECOVER SCRATCH_COLD[0]=0x{cold_rec:08x} != 0x{COLD_PATTERN2:08x}"
        )
        self.logger.info(
            "CHK-WARM-RECOVER PASS: warm SCRATCH_WARM[0] re-written 0x%08x, cold "
            "SCRATCH_COLD[0] re-written 0x%08x after the warm reset",
            warm_rec,
            cold_rec,
        )

        # --- CHK-COLD-REINIT: a cold reset clears BOTH banks ---
        # State going in: SCRATCH_COLD[0]=COLD_PATTERN2, SCRATCH_WARM[0]=WARM_PATTERN2.
        # resense() pulses rst_ni low->high and re-gates fuse-sense; the clocks keep
        # running and the cocotb-driven idle defaults persist across the pulse. Both
        # banks' arst_n asserts on cold reset (cold: rst_ni; warm: rst_warm_ni,
        # which already includes rst_ni), so both must return to the reset default.
        # Re-arm BOTH banks first. The warm reset above cleared warm[1..7] and only
        # warm[0] was rewritten, so without this the cold-reset assertion on those
        # seven is satisfied by state the warm reset already produced and cannot
        # detect a cold reset that misses the warm bank.
        await self.scr.write_bank(SCRATCH_WARM_ADDRS, WARM_PATTERNS)
        await self.scr.write_bank(SCRATCH_COLD_ADDRS, COLD_PATTERNS)
        rearm_warm = await self.scr.read_bank(SCRATCH_WARM_ADDRS)
        rearm_cold = await self.scr.read_bank(SCRATCH_COLD_ADDRS)
        assert rearm_warm == list(WARM_PATTERNS) and rearm_cold == list(COLD_PATTERNS), (
            "CHK-COLD-ARM FAIL: both banks must hold their patterns before the cold "
            f"reset, got warm={[hex(v) for v in rearm_warm]} "
            f"cold={[hex(v) for v in rearm_cold]}"
        )
        self.logger.info(
            "CHK-COLD-ARM PASS: %d warm + %d cold registers armed before the cold "
            "reset, warm[0]=0x%08x warm[%d]=0x%08x cold[0]=0x%08x cold[%d]=0x%08x",
            SCRATCH_N,
            SCRATCH_N,
            rearm_warm[0],
            SCRATCH_N - 1,
            rearm_warm[SCRATCH_N - 1],
            rearm_cold[0],
            SCRATCH_N - 1,
            rearm_cold[SCRATCH_N - 1],
        )
        await self.scr.write(SCRATCH_WARM_0, WARM_PATTERN2)

        await self.resense()
        cold_cold = await self.scr.read(SCRATCH_COLD_0)
        warm_cold = await self.scr.read(SCRATCH_WARM_0)
        assert cold_cold == SCRATCH_RESET_DEFAULT, (
            f"CHK-COLD-REINIT SCRATCH_COLD[0]=0x{cold_cold:08x} != reset default"
        )
        assert warm_cold == SCRATCH_RESET_DEFAULT, (
            f"CHK-COLD-REINIT SCRATCH_WARM[0]=0x{warm_cold:08x} != reset default"
        )
        probe_cold = self._scratch_cold_probe(0)
        assert probe_cold == SCRATCH_RESET_DEFAULT, (
            f"CHK-COLD-REINIT cold probe 0x{probe_cold:08x} != reset default"
        )
        self.logger.info(
            "CHK-COLD-REINIT PASS: both scratch banks reset to 0x%08x", SCRATCH_RESET_DEFAULT
        )

        # --- CHK-COLD-BANK: the cold reset clears every register of both banks ---
        warm_bank_cold = await self.scr.read_bank(SCRATCH_WARM_ADDRS)
        cold_bank_cold = await self.scr.read_bank(SCRATCH_COLD_ADDRS)
        for idx in range(SCRATCH_N):
            assert cold_bank_cold[idx] == SCRATCH_RESET_DEFAULT, (
                f"CHK-COLD-BANK SCRATCH_COLD[{idx}]=0x{cold_bank_cold[idx]:08x} not cleared "
                f"by the cold reset"
            )
            assert warm_bank_cold[idx] == SCRATCH_RESET_DEFAULT, (
                f"CHK-COLD-BANK SCRATCH_WARM[{idx}]=0x{warm_bank_cold[idx]:08x} not cleared "
                f"by the cold reset"
            )
            probe_i = self._scratch_cold_probe(idx)
            assert probe_i == SCRATCH_RESET_DEFAULT, (
                f"CHK-COLD-BANK cold probe[{idx}]=0x{probe_i:08x} != reset default"
            )
        self.logger.info(
            "CHK-COLD-BANK PASS: the cold reset cleared all %d registers of both banks "
            "(probe agrees)",
            2 * SCRATCH_N,
        )

        # --- Access during the warm reset: SLVERR per clk_rst.adoc, then the path ---
        await self._reset_window_leg(write=False)
        await self._reset_window_leg(write=True)

        # --- Pipelined warm-bank traffic at every clock skew ---
        await self._warm_pipe_leg()

        # --- A warm reset between the AW and the W of a warm-bank write, last ---
        await self._warm_wlost_leg()

        self.logger.info(
            "warm/cold reset scratch PASS: warm/cold reset scratch-bank domain partition verified "
            "(nonvac / bank-alias / warm-rst / warm-clear / warm-retain / warm-bank / "
            "warm-recover / cold-reinit / cold-bank / warm-rst-slverr / warm-rst-nostore / "
            "warm-rst-release / warm-pipe / warm-wlost)"
        )
