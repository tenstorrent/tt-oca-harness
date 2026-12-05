# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A warm reset clears only SCRATCH_WARM, and a cold reset clears both scratch banks.

OCAH provenance: ``sep_clock_uvm_warm_reset_vs_cold_reset_test`` checks the
warm- and cold-reset scratch-bank partition.

The test proves the SEP System-block dual scratch banks honor their reset domains:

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
SMN-inbound external master through an inbound-filter entry the CPU-LSU programs:
  CTRL-WARM-RST-PATH-RD/WR   : with the bank out of reset, the external write and read answer
                               OKAY and both masters see the written values.
  CTRL-WARM-RST-HELD-RD/WR   : with wdt_rst_ni_i low, the bank's reset reads 0.
  CTRL-WARM-RST-REACH-RD/WR  : the request is valid at the bank port while the bank's reset is
                               low, so the OBS line observes a real access.
  OBS-WARM-RST-RD/WR         : the request and write-data handshakes and the response at the
                               bank port, the master's result and the stored SCRATCH_WARM[0]
                               value, over a fixed window with the reset held and another after
                               it releases. No SEP document states the response to an access
                               during this reset, so no response value is graded; the leg then
                               requires the access to stay unanswered (CTRL-WARM-RST-PENDING),
                               so a DUT that answers it fails the leaf.
  CTRL-WARM-RST-RECOVER-ARM-RD : after the release, a CPU-LSU write of a non-default value
                               to warm SCRATCH[0] answers OKAY and scratch_warm0_probe_o shows
                               it stored, so the bank holds it at the cold reset.
  CHK-WARM-RST-RECOVER-RD    : after a cold reset, warm SCRATCH[0] reads its reset default on
                               the CPU-LSU master and, OKAY, on the external master.
  CTRL-WARM-RST-RECOVER-ARM-WR : after CTRL-WARM-RST-PENDING-WR, a CPU-LSU write of a
                               non-default value to warm SCRATCH[0] shows on
                               scratch_warm0_probe_o, so the bank holds it at the cold reset.
  OBS-WARM-RST-ARM-WR        : the response of that CPU-LSU write and whether the external
                               write completes after it; not graded.
  CHK-WARM-RST-RECOVER-WR    : after a cold reset, warm SCRATCH[0] reads its reset default on
                               scratch_warm0_probe_o and on the CPU-LSU master.
  CTRL-WARM-RST-PENDING-RD/WR : after both windows, no response has been seen at the bank
                               port and the external access is still outstanding; the read leg
                               checks it when the cold reset starts, the write leg before its
                               arm write.
  CHK-WARM-RST-PATH-RECOVER-WR : after a cold reset, an external write and read of warm
                               SCRATCH[0] answer OKAY with the written value on the bus and on
                               scratch_warm0_probe_o, and so do a CPU-LSU write and read.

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
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_inbound_filter_rule_seq import (
    RESP_OKAY,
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
# Clocks the reset-window leg watches the bank port with the warm reset held,
# and again after it releases.
_HELD_CLKS = 2_000
_RELEASED_CLKS = 2_000
# VIP timeout of the reset-window access; longer than both watch windows, so the
# cold reset that ends the leg abandons the access before the VIP gives up.
_ABANDON_NS = 1_000_000
# VIP timeout of the CPU-LSU write and read that arm the bank before the cold reset.
_ARM_NS = 20_000
_EXT_PATTERN = 0x3C3C_C3C3
# Data of the external write issued while the bank is held in reset.
_HELD_PATTERN = 0x5EED_A11E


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

    async def _reset_window_leg(self, *, write: bool) -> None:
        """One external access to warm SCRATCH[0] while wdt_rst_ni_i holds the bank
        in reset. No response value is graded: no SEP document states it."""
        dut = cocotb.top
        kind = "WR" if write else "RD"
        req_v, req_r, rsp_v = (
            ("awvalid", "awready", "bvalid") if write else ("arvalid", "arready", "rvalid")
        )
        port = {n: getattr(dut, f"scratch_warm_axil_{n}_o") for n in (req_v, req_r, rsp_v)}
        if write:
            port["wvalid"] = dut.scratch_warm_axil_wvalid_o
            port["wready"] = dut.scratch_warm_axil_wready_o
        await self._open_warm_window()
        await self._ext_path_check(f"CTRL-WARM-RST-PATH-{kind}")

        dut.wdt_rst_ni_i.value = 0
        await ClockCycles(dut.clk_i, _SETTLE)
        arst_n = self.rd(dut.scratch_warm_arst_n_o)
        assert arst_n == 0, (
            f"CTRL-WARM-RST-HELD-{kind} FAIL: scratch_warm_arst_n={arst_n} (want the bank in reset)"
        )
        self.logger.info("CTRL-WARM-RST-HELD-%s PASS: warm bank reset low", kind)

        log = {"held": [], "released": []}
        phase = {"now": "held", "clk": 0}

        async def _watch() -> None:
            while True:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                phase["clk"] += 1
                v = {n: self.rd(sig, allow_unknown=True) for n, sig in port.items()}
                v["arst_n"] = self.rd(dut.scratch_warm_arst_n_o, allow_unknown=True)
                v["clk"] = phase["clk"]
                log[phase["now"]].append(v)

        outcome: dict = {}
        vip = self.env.ext_axi_agent.driver.axi

        async def _op() -> None:
            try:
                if write:
                    r = await vip.write_bytes_result(
                        SCRATCH_WARM_0,
                        _HELD_PATTERN.to_bytes(4, "little"),
                        size=2,
                        check_response=False,
                        timeout_ns=_ABANDON_NS,
                        allow_timeout=True,
                    )
                else:
                    r = await vip.read_bytes_result(
                        SCRATCH_WARM_0,
                        4,
                        size=2,
                        check_response=False,
                        timeout_ns=_ABANDON_NS,
                        allow_timeout=True,
                    )
                outcome["result"] = (getattr(r, "resp", None), getattr(r, "timed_out", None))
            except Exception as exc:  # the cold reset flushes the access
                outcome["result"] = ("abandoned", type(exc).__name__)

        watch = cocotb.start_soon(_watch())
        task = cocotb.start_soon(_op())
        await ClockCycles(dut.clk_i, _HELD_CLKS)
        resp_held = outcome.get("result")
        probe_held = self.rd(dut.scratch_warm0_probe_o, allow_unknown=True)
        phase["now"] = "released"
        dut.wdt_rst_ni_i.value = 1
        await ClockCycles(dut.clk_i, _RELEASED_CLKS)
        resp_released = outcome.get("result")
        probe_released = self.rd(dut.scratch_warm0_probe_o, allow_unknown=True)
        watch.kill()

        def _first(rows, pred) -> str:
            hit = next((r["clk"] for r in rows if pred(r)), None)
            return "none" if hit is None else f"clk{hit}"

        held_rows, rel_rows = log["held"], log["released"]
        reach = _first(held_rows, lambda r: r[req_v] == 1 and r["arst_n"] == 0)
        line = (
            f"req_valid_in_reset={reach} "
            f"req_hs_held={_first(held_rows, lambda r: r[req_v] == 1 and r[req_r] == 1)}"
        )
        if write:
            line += (
                f" w_hs_held={_first(held_rows, lambda r: r['wvalid'] == 1 and r['wready'] == 1)}"
            )
        assert reach != "none", (
            f"CTRL-WARM-RST-REACH-{kind} FAIL: {line}; the request never reached the bank "
            "port while its reset was low, so the OBS line below observes nothing"
        )
        self.logger.info("CTRL-WARM-RST-REACH-%s PASS: %s", kind, line)
        self.logger.info(
            "OBS-WARM-RST-%s %s resp_valid_held=%s (of %d clocks) master_held=%s "
            "scratch0_held=0x%08x req_hs_released=%s resp_valid_released=%s (of %d clocks) "
            "master_released=%s scratch0_released=0x%08x",
            kind,
            line,
            _first(held_rows, lambda r: r[rsp_v] == 1),
            _HELD_CLKS,
            resp_held,
            probe_held,
            _first(rel_rows, lambda r: r[req_v] == 1 and r[req_r] == 1),
            _first(rel_rows, lambda r: r[rsp_v] == 1),
            _RELEASED_CLKS,
            resp_released,
            probe_released,
        )

        resp_seen = _first(held_rows + rel_rows, lambda r: r[rsp_v] == 1)

        def _check_pending() -> None:
            """CTRL-WARM-RST-PENDING: the access is still unanswered after both windows."""
            pend = (
                f"resp_valid_at_bank={resp_seen} master_done={task.done()} "
                f"master_result={outcome.get('result')}"
            )
            assert resp_seen == "none" and not task.done() and "result" not in outcome, (
                f"CTRL-WARM-RST-PENDING-{kind} FAIL: {pend} (want no response and the "
                "access still outstanding)"
            )
            self.logger.info("CTRL-WARM-RST-PENDING-%s PASS: %s", kind, pend)

        async def _cold_reset() -> None:
            await self.resense()
            if not task.done():
                task.kill()

        if write:
            _check_pending()
            wr = await self.env.axi_agent.driver.axi.write_bytes_result(
                SCRATCH_WARM_0,
                WARM_PATTERN2.to_bytes(4, "little"),
                size=2,
                check_response=False,
                timeout_ns=_ARM_NS,
                allow_timeout=True,
            )
            armed = self.rd(dut.scratch_warm0_probe_o, allow_unknown=True)
            line = f"wr_resp={wr.resp} wr_timed_out={wr.timed_out} probe=0x{armed:08x}"
            assert armed == WARM_PATTERN2, (
                f"CTRL-WARM-RST-RECOVER-ARM-WR FAIL: {line} (want 0x{WARM_PATTERN2:08x} "
                "stored in SCRATCH_WARM[0] before the cold reset)"
            )
            self.logger.info("CTRL-WARM-RST-RECOVER-ARM-WR PASS: %s", line)
            self.logger.info(
                "OBS-WARM-RST-ARM-WR lsu_wr_resp=%s lsu_wr_timed_out=%s ext_wr_done=%s "
                "ext_wr_result=%s",
                wr.resp,
                wr.timed_out,
                task.done(),
                outcome.get("result"),
            )
            await _cold_reset()
            cleared = self.rd(dut.scratch_warm0_probe_o)
            lsu = await self.scr.read(SCRATCH_WARM_0)
            line = f"probe=0x{cleared:08x} lsu_rd=0x{lsu:08x}"
            assert cleared == SCRATCH_RESET_DEFAULT and lsu == SCRATCH_RESET_DEFAULT, (
                f"CHK-WARM-RST-RECOVER-WR FAIL: {line} (want reset default "
                f"0x{SCRATCH_RESET_DEFAULT:08x} on the probe and the CPU-LSU master)"
            )
            self.logger.info("CHK-WARM-RST-RECOVER-WR PASS: %s", line)
            await self._open_warm_window()
            wr = await self._ext(SepAxiOp.WRITE, SCRATCH_WARM_0, _EXT_PATTERN)
            ext_probe = self.rd(dut.scratch_warm0_probe_o)
            rd = await self._ext(SepAxiOp.READ, SCRATCH_WARM_0)
            await self.scr.write(SCRATCH_WARM_0, WARM_PATTERN)
            lsu = await self.scr.read(SCRATCH_WARM_0)
            lsu_probe = self.rd(dut.scratch_warm0_probe_o)
            rdata = rd.rdata & 0xFFFF_FFFF
            line = (
                f"ext_wr_resp={wr.resp_code} probe=0x{ext_probe:08x} ext_rd_resp={rd.resp_code} "
                f"ext_rd=0x{rdata:08x} lsu_rd=0x{lsu:08x} lsu_probe=0x{lsu_probe:08x}"
            )
            assert (
                wr.resp_code == RESP_OKAY
                and ext_probe == _EXT_PATTERN
                and rd.resp_code == RESP_OKAY
                and rdata == _EXT_PATTERN
                and lsu == WARM_PATTERN
                and lsu_probe == WARM_PATTERN
            ), (
                f"CHK-WARM-RST-PATH-RECOVER-WR FAIL: {line} (want OKAY writes and reads "
                f"returning 0x{_EXT_PATTERN:08x} on the external master and "
                f"0x{WARM_PATTERN:08x} on the CPU-LSU master)"
            )
            self.logger.info("CHK-WARM-RST-PATH-RECOVER-WR PASS: %s", line)
            return

        # --- CTRL-WARM-RST-RECOVER-ARM-RD: a non-default value in the bank at the cold
        # reset, so the zero read after it shows the clear. The held reset cleared the
        # bank, so the CPU-LSU master writes it after the release; the unanswered read
        # holds the read path, so the stored value is confirmed on scratch_warm0_probe_o.
        wr = await self.env.axi_agent.driver.axi.write_bytes_result(
            SCRATCH_WARM_0,
            WARM_PATTERN2.to_bytes(4, "little"),
            size=2,
            check_response=False,
            timeout_ns=_ARM_NS,
            allow_timeout=True,
        )
        armed = self.rd(dut.scratch_warm0_probe_o, allow_unknown=True)
        line = f"wr_resp={wr.resp} wr_timed_out={wr.timed_out} probe=0x{armed:08x}"
        assert not wr.timed_out and wr.resp == RESP_OKAY and armed == WARM_PATTERN2, (
            f"CTRL-WARM-RST-RECOVER-ARM-RD FAIL: {line} (want OKAY and "
            f"0x{WARM_PATTERN2:08x} stored in SCRATCH_WARM[0] before the cold reset)"
        )
        self.logger.info("CTRL-WARM-RST-RECOVER-ARM-RD PASS: %s", line)

        _check_pending()
        await _cold_reset()
        self.env.ext_axi_monitor.forget_pending_reads(0)

        # --- CHK-WARM-RST-RECOVER-RD: the cold reset clears the bank and its path ---
        lsu = await self.scr.read(SCRATCH_WARM_0)
        await self._open_warm_window()
        rd = await self._ext(SepAxiOp.READ, SCRATCH_WARM_0)
        rdata = rd.rdata & 0xFFFF_FFFF
        line = f"lsu_rd=0x{lsu:08x} ext_rd_resp={rd.resp_code} ext_rd=0x{rdata:08x}"
        assert (
            lsu == SCRATCH_RESET_DEFAULT
            and rd.resp_code == RESP_OKAY
            and rdata == SCRATCH_RESET_DEFAULT
        ), (
            f"CHK-WARM-RST-RECOVER-RD FAIL: {line} (want reset default "
            f"0x{SCRATCH_RESET_DEFAULT:08x} on both masters, OKAY)"
        )
        self.logger.info("CHK-WARM-RST-RECOVER-RD PASS: %s", line)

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
            "CHK-COLD-BANK: both banks must hold their patterns before the cold "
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

        # --- Access during the warm reset: logged, then cleared by a cold reset ---
        await self._reset_window_leg(write=False)
        await self._reset_window_leg(write=True)

        self.logger.info(
            "warm/cold reset scratch PASS: warm/cold reset scratch-bank domain partition verified "
            "(nonvac / bank-alias / warm-rst / warm-clear / warm-retain / warm-bank / "
            "warm-recover / cold-reinit / cold-bank / warm-rst-recover / warm-rst-path-recover)"
        )
