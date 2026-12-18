# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ESRC FIFO access follows ENTROPY_DBG: refused in undemoted PROD, open after DEMOTE_1.

Contract:
  * SEP drives the entropy source FIFO access enable from ``ENTROPY_DBG``, bit 4 of
    the DBG_1 group (``hw/sys/sep/doc/trng.adoc``, sep-entropy-fifo-access;
    ``hw/sys/sep/doc/lifecycle_controller.adoc``, feature-control-vector-definition).
    Undemoted PROD disables DBG_1; ``DEMOTE_1`` relaxes it to ``~(SIP_DIS | SYS_DIS)``
    (lifecycle_controller.adoc, feature-control-table).
  * While access is disabled, a read of ``FIFO_RDATA``, ``BIW_OBS_RDATA`` or
    ``NOISE_OBS_RDATA`` returns zero and does not pop, none of the three FIFOs
    captures, no overflow is reported, and the seed stream towards the DRBG is not
    gated (``hw/ip/entropy_source/doc/architecture.adoc``, entropy-source-fifo-access).

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense of a PROD image with
``SIP_DIS`` = ``SYS_DIS`` = 0, ``+esrc_noise_force``. The entropy bring-up sets the three
capture enables to 1 and puts noise lane 0 on the external sample clock before
``FIPS_LOCK`` locks them, and takes the conditioned words from the stream tap, since
``ENTROPY_DBG`` is 0 in undemoted PROD. This test grades no DRBG scoreboard check.

Checkers:
  CHK-ESRC-GATE-FEAT     FEAT_CTRL equals the lifecycle golden in each leg, with
                         ENTROPY_DBG 0 before and 1 after DEMOTE_1.
  CHK-ESRC-GATE-SEED     with access disabled, CSRNG produces genbits from the
                         entropy source.
  CHK-ESRC-GATE-CAPTURE  with access disabled and every capture enable read back 1,
                         the three FIFO_STATUS words read their reset value after
                         HOLD_CLKS clocks of running entropy, and INTR_STATUS holds no
                         overflow bit. CHK-ESRC-GATE-OPEN shows that each FIFO captures
                         within HOLD_CLKS clocks once access is enabled.
  CHK-ESRC-GATE-READ     with access disabled, every read of each RDATA register
                         returns 0, each FIFO_STATUS is unchanged, and
                         INTR_STATUS.FIFO_UNDERFLOW stays 0. The FIFOs are empty here,
                         so no read can return a held word, and the observe FIFOs have no
                         underflow status: this grades the main FIFO pop gate, because a
                         read that pops the empty main FIFO sets FIFO_UNDERFLOW. Zero read data over a held word and the
                         observe FIFO pop gates are graded by the entropy source bench
                         (``entropy_source_integrated_test``).
  CHK-ESRC-GATE-OPEN     after DEMOTE_1, each FIFO captures (LEVEL > 0) within HOLD_CLKS
                         clocks of the DEMOTE_1 write, and a read of its RDATA register
                         advances RPTR by one; the main and BIW words read are not 0.
  Control: SEC_DIS reads 0, so FEAT_CTRL is not forced open (CTRL-ESRC-GATE-SEC-DIS).
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time
from env.sep_lcc_golden import LC_PROD, feat_ctrl_expected
from sep_base_test import sep_base_test
from sep_reg_meta import ENTROPY_SOURCE, RegBlock, sym
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_esrc_bringup_seq import SepEntropyCfg
from seq_lib.sep_lcc_inbound_filter_gating_seq import SepLccDemoteSeq, SepLccFeatCtrlCheckSeq

PARK = ("otbn", "aes", "hmac", "kmac", "abr")
# FEAT_CTRL has the SIP_DIS / SYS_DIS layout.
ENTROPY_DBG = RegBlock("SEP_EFUSE_WRAP_SEP_EFUSE_MAP").field_mask("SIP_DIS", "entropy_dbg")
# Clocks of running entropy over which a closed FIFO must not capture. CHK-ESRC-GATE-OPEN
# requires every FIFO to reach a non-zero LEVEL within the same bound once access is
# enabled, so the closed window is long enough to show a capture.
HOLD_CLKS = 4096
READS = 2
FIFOS = ("FIFO", "BIW_OBS", "NOISE_OBS")
STATUS = {name: sym(f"ENTROPY_SOURCE_{name}_STATUS_REG_ADDR") for name in FIFOS}
RDATA = {name: sym(f"ENTROPY_SOURCE_{name}_RDATA_REG_ADDR") for name in FIFOS}
CAPTURE = {
    "FIFO": (sym("ENTROPY_SOURCE_FIFO_CTRL_REG_ADDR"), "FIFO_CTRL", "ENABLE"),
    "BIW_OBS": (sym("ENTROPY_SOURCE_BIW_OBS_CTRL_REG_ADDR"), "BIW_OBS_CTRL", "RAW_ENABLE"),
    "NOISE_OBS": (sym("ENTROPY_SOURCE_NOISE_OBS_CTRL_REG_ADDR"), "NOISE_OBS_CTRL", "RAW_ENABLE"),
}
INTR_STATUS = sym("ENTROPY_SOURCE_INTR_STATUS_REG_ADDR")
INTR = ENTROPY_SOURCE.fields("INTR_STATUS")
OVERFLOWS = (
    INTR["FIFO_OVERFLOW"]["bm"] | INTR["BIW_OBS_OVERFLOW"]["bm"] | INTR["NOISE_OBS_OVERFLOW"]["bm"]
)
UNDERFLOW = INTR["FIFO_UNDERFLOW"]["bm"]
# NOISE_OBS_CTRL.LANE_SEL resets to lane 0, which takes the external sample clock.
LANE0_EXT_CLK = ENTROPY_SOURCE.fields("RING_OSC_CTRL")["SAMPLE_CLK_SELECT"]["reset"] & ~1


def _rptr_wrap(name: str) -> int:
    meta = ENTROPY_SOURCE.fields(f"{name}_STATUS")["RPTR"]
    return (meta["bm"] >> meta["bp"]) + 1


def _get(value: int, reg: str, field: str) -> int:
    meta = ENTROPY_SOURCE.fields(reg)[field]
    return (value & meta["bm"]) >> meta["bp"]


def _status_reset(name: str) -> int:
    return ENTROPY_SOURCE.reset(f"{name}_STATUS")


class _EsrcRegs(SepAxiRegDriver):
    _DRIVER_TAG = "ESRC"


@pyuvm.test()
class sep_esrc_fifo_access_gate_test(sep_base_test):
    """The three ESRC FIFOs refuse access in undemoted PROD and open after DEMOTE_1."""

    required_evidence = (
        "CHK-ESRC-GATE-FEAT",
        "CHK-ESRC-GATE-SEED",
        "CHK-ESRC-GATE-CAPTURE",
        "CHK-ESRC-GATE-READ",
        "CHK-ESRC-GATE-OPEN",
    )

    def _grade(self, chk: str, ok: bool, text: str) -> None:
        if not ok:
            self.logger.error("%s FAIL: %s", chk, text)
            raise AssertionError(f"{chk} FAIL: {text}")
        self.logger.info("%s PASS: %s", chk, text)

    async def _check_feat(self, demote_1: int) -> None:
        want = feat_ctrl_expected(
            self.image.lc_raw(),
            self.image.field_int("SIP_DIS"),
            self.image.field_int("SYS_DIS"),
            demote_1=demote_1,
        )
        seq = SepLccFeatCtrlCheckSeq(want)
        await self.start_seq(seq)
        got = seq.feat_ctrl
        self._grade(
            "CHK-ESRC-GATE-FEAT",
            got == want and bool(got & ENTROPY_DBG) == bool(demote_1),
            f"demote_1={demote_1} FEAT_CTRL=0x{got:016x} golden=0x{want:016x} "
            f"entropy_dbg={int(bool(got & ENTROPY_DBG))}",
        )

    async def run_scenario(self) -> None:
        self.image = self.select_efuse_image(lc_raw=LC_PROD, fixed={"SIP_DIS": 0, "SYS_DIS": 0})
        self.write_efuse_image(self.image)
        await self.bring_up_no_cpu(park=PARK)
        sec_dis = int(cocotb.top.lcc_security_disable_probe_o.value) & 1
        if sec_dis:
            raise AssertionError("CTRL-ESRC-GATE-SEC-DIS: SEC_DIS is set, FEAT_CTRL is forced open")
        self.logger.info("CTRL-ESRC-GATE-SEC-DIS: sec_dis=0")
        esrc = _EsrcRegs(self)

        await self._check_feat(demote_1=0)
        await self.bring_up_entropy(
            SepEntropyCfg(
                chk2_source="backdoor", obs_raw_enable=1, sample_clk_select=LANE0_EXT_CLK
            ),
            score_km=False,
        )
        self._grade(
            "CHK-ESRC-GATE-SEED",
            await self.wait_genbits(),
            "CSRNG produced genbits with ESRC FIFO access disabled",
        )

        enables = {
            name: _get(await esrc._rd(addr), reg, field)
            for name, (addr, reg, field) in CAPTURE.items()
        }
        await esrc._wr(INTR_STATUS, OVERFLOWS | UNDERFLOW)
        await ClockCycles(cocotb.top.clk_i, HOLD_CLKS)
        held = {name: await esrc._rd(STATUS[name]) for name in FIFOS}
        intr = await esrc._rd(INTR_STATUS)
        self._grade(
            "CHK-ESRC-GATE-CAPTURE",
            all(enables.values())
            and all(held[name] == _status_reset(name) for name in FIFOS)
            and intr & OVERFLOWS == 0,
            f"after {HOLD_CLKS} clocks enables={enables} "
            + " ".join(f"{name}_STATUS=0x{held[name]:08x}" for name in FIFOS)
            + f" INTR_STATUS=0x{intr:08x}",
        )

        words = {name: [await esrc._rd(RDATA[name]) for _ in range(READS)] for name in FIFOS}
        after = {name: await esrc._rd(STATUS[name]) for name in FIFOS}
        intr = await esrc._rd(INTR_STATUS)
        self._grade(
            "CHK-ESRC-GATE-READ",
            all(w == [0] * READS for w in words.values())
            and after == held
            and intr & UNDERFLOW == 0,
            " ".join(f"{name}_RDATA={[hex(w) for w in words[name]]}" for name in FIFOS)
            + f" status_unchanged={after == held} INTR_STATUS=0x{intr:08x}",
        )

        clk_ps = round(self.cfg.sys_clk_period_ns * 1000)
        t_open = int(get_sim_time("ps"))
        demote = SepLccDemoteSeq(group=1)
        await self.start_seq(demote)
        await self._check_feat(demote_1=1)
        first: dict[str, tuple[int, int]] = {}
        while len(first) < len(FIFOS) and (int(get_sim_time("ps")) - t_open) // clk_ps <= HOLD_CLKS:
            for name in FIFOS:
                if name not in first:
                    status = await esrc._rd(STATUS[name])
                    if _get(status, f"{name}_STATUS", "LEVEL"):
                        first[name] = (status, (int(get_sim_time("ps")) - t_open) // clk_ps)
        opened = []
        for name in FIFOS:
            if name in first:
                status, capture_clk = first[name]
            else:
                status, capture_clk = await esrc._rd(STATUS[name]), None
            word = await esrc._rd(RDATA[name])
            popped = await esrc._rd(STATUS[name])
            rptr = _get(status, f"{name}_STATUS", "RPTR")
            ok = (
                capture_clk is not None
                and capture_clk <= HOLD_CLKS
                and _get(status, f"{name}_STATUS", "LEVEL") > 0
                and _get(popped, f"{name}_STATUS", "RPTR") == (rptr + 1) % _rptr_wrap(name)
                and (name == "NOISE_OBS" or word != 0)
            )
            opened.append(ok)
            self.logger.info(
                "%s capture_clk=%s status=0x%08x word=0x%08x after_pop=0x%08x ok=%d",
                name,
                capture_clk,
                status,
                word,
                popped,
                ok,
            )
        self._grade(
            "CHK-ESRC-GATE-OPEN",
            all(opened),
            f"every FIFO captured within {HOLD_CLKS} clocks and popped one word with "
            "ENTROPY_DBG enabled",
        )
