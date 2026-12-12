# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Lifecycle state matrix: does the LCC decode eFuse content, or just pass it?

smu_sep_lcc_flow_test proves the firmware-driven demote reaches every consumer,
but it runs in one lifecycle state, so it cannot tell a real decode from a wire.
This anchor runs the same firmware against different eFuse images and checks the
posture changes the way sep_lifecycle_ctrl.sv says it should for each state.

Each entry supplies a shadow-register preload whose LC_STATE word differs, plus
what that state is expected to do. The eFuse image is the one LCC input firmware
cannot drive -- it is sampled before the CPU runs -- so it has to come from the
testbench side; everything downstream of it is still driven by the firmware.

The expected ``feat_ctrl_o`` comes from the per-LC-state feature control
profile (``hw/sys/sep/doc/lifecycle_controller.adoc``), one row per state,
evaluated for the SIP_DIS and SYS_DIS vectors of the preload image: DBG_1 is
bits [23:0], DBG_2 bits [47:24] and the function group bits [63:48]. Two
64-bit words are compared in full, the undemoted row once the lifecycle state
has settled and before the firmware sets a demote, and the row with both
demotes set after the firmware has parked. For blank disable vectors PROD
starts with both debug groups closed and opens them, PROD_END keeps them
closed, TEST_DEV and RMA_SiP hold the same open word before and after, and
RMA_CHIPLET is all-ones in both samples. Debug follows from the same bits, so
PROD_END is also where dbg_disable is expected to assert.

The lifecycle state under test is read out of the +sep_shadow_reg_preload
image itself (seq_lib/smu_lifecycle_table.py, the spec-cited table), and the
lc_state word and debug posture the SMC and DTP must see are derived from that
state, not from the value the bench deposited. The testlist entry still states
its contract as plusargs, and each one is reconciled against the derivation so
an entry that contradicts the specification fails before the run starts:
  +lcc_expect_lc_state=<hex>       lc_state as the SMC receives it; must equal
                                   the table's word for the image's state
  +lcc_expect_demote_effective=0|1 post-run feat_ctrl[31:0] closed or open;
                                   must equal what the table's demoted row
                                   gives for the image
  +lcc_expect_dbg_disabled=0|1     whether the DTP-facing dbg_disable asserts;
                                   must equal the table's demoted posture
"""

from __future__ import annotations

import os
from collections import Counter

import cocotb
from cocotb.triggers import RisingEdge

from seq_lib.sep_fw_common import (
    addr_of,
    format_pc_profile,
    load_syms,
    sep_boot_order_from_hw,
)
from seq_lib.smu_lifecycle_table import (
    dis_vectors_from_shadow_preload,
    feat_ctrl_word,
    lc_raw_from_shadow_preload,
    lc_state_name,
    posture,
)

SEP_BOOT_ROM_BASE = 0x1004_0000
SEP_BOOT_ROM_END = 0x1005_0000
SEP_ICCM_BASE = 0xC000_0000
SEP_ICCM_END = 0xC004_0000

PASS_SYM = "sep_smu_lcc_flow_pass_loop"
FAIL_SYMS = {
    "feat_ctrl_readable": "sep_smu_lcc_flow_fail_readable_loop",
    "demote1_not_accepted": "sep_smu_lcc_flow_fail_demote1_loop",
    "demote2_not_accepted": "sep_smu_lcc_flow_fail_demote2_loop",
    "demote_locks_not_read_back": "sep_smu_lcc_flow_fail_lock_loop",
}

SETTLE_CYCLES = 2000
# lcc_demote_state_N_o is the DEMOTE_N.demote register bit behind a differential
# encoder (sep_lifecycle_ctrl port list; DEMOTE.demote is bit 0 in
# sep_lifecycle_ctrl.rdl). No specification sentence gives the 2-bit code of the
# pair (open question: #4348). The codes below are the implementation's
# (prim_diff_encode_multi packs {diff_n, diff_p}): 0b01 set, 0b10 clear; the two
# other codes are not a valid pair. The undemoted guard uses the clear code as a
# precondition of the documented feat_ctrl compare, not as a cited check.
DEMOTE_SET = 0b01
DEMOTE_CLEAR = 0b10


def _plusarg_int(name: str) -> int:
    raw = cocotb.plusargs.get(name)
    assert raw is not None, f"+{name} is required; the testlist entry must state it"
    return int(str(raw), 0)


class SmuSepLccStateMatrixSeq:
    """Check the LCC's per-state profile against the eFuse image it was given."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.log = test.logger

    def _rd(self, handle, name):
        """Trace-side sample; sep_pc_o is unqualified while sep_trace_valid_o is 0."""
        return self.test.read_int(handle, name, allow_xz=True)

    def _rd_boundary(self, handle, name):
        """Posture output: an X here fails, since 0 is a passing value for several states."""
        return self.test.read_int(handle, name, allow_xz=False)

    async def run(self) -> None:
        max_cycles = int(os.environ.get("SMU_SEP_FW_MAX_CYCLES", "300000"), 0)

        preload = cocotb.plusargs.get("sep_shadow_reg_preload")
        assert preload is not None, (
            "+sep_shadow_reg_preload is required: it names the lifecycle state under test"
        )
        state = lc_state_name(lc_raw_from_shadow_preload(str(preload)))
        # The firmware sets both demotes, so the posture the DTP must end in is
        # the demoted one for this state.
        want_posture = posture(state, demoted=True)
        want_lc = want_posture.lc_state
        want_dbg_dis = not want_posture.all_open
        declared_lc = _plusarg_int("lcc_expect_lc_state")
        assert declared_lc == want_lc, (
            f"+lcc_expect_lc_state=0x{declared_lc:02x} contradicts the {state} word "
            f"0x{want_lc:02x} the lifecycle table derives from the preload image"
        )
        declared_dbg_dis = bool(_plusarg_int("lcc_expect_dbg_disabled"))
        assert declared_dbg_dis == want_dbg_dis, (
            f"+lcc_expect_dbg_disabled={int(declared_dbg_dis)} contradicts the demoted "
            f"{state} posture the specification gives (all_open={want_posture.all_open})"
        )
        sip_dis, sys_dis = dis_vectors_from_shadow_preload(str(preload))
        want_before = feat_ctrl_word(state, demoted=False, sip_dis=sip_dis, sys_dis=sys_dis)
        want_after = feat_ctrl_word(state, demoted=True, sip_dis=sip_dis, sys_dis=sys_dis)
        want_demote_eff = (want_after & 0xFFFF_FFFF) != 0
        declared_demote_eff = bool(_plusarg_int("lcc_expect_demote_effective"))
        assert declared_demote_eff == want_demote_eff, (
            f"+lcc_expect_demote_effective={int(declared_demote_eff)} contradicts the demoted "
            f"{state} feature-control word 0x{want_after:016x} the table gives for the image"
        )

        sym_path = str(cocotb.plusargs.get("sep_sym", "sep_smu_lcc_flow.tcm.sym"))
        syms = load_syms(sym_path)
        assert syms, f"no usable symbol table at {sym_path}"
        pass_pc = addr_of(syms, PASS_SYM)
        fail_pcs = {addr_of(syms, s): label for label, s in FAIL_SYMS.items()}

        self.log.info("=" * 70)
        self.log.info("TEST: SEP lifecycle state matrix -- eFuse image vs LCC profile")
        self.log.info("=" * 70)
        self.log.info(
            "contract for this eFuse image (%s from %s): lc_state=0x%02x "
            "demote_effective=%s dbg_disabled=%s",
            state,
            preload,
            want_lc,
            want_demote_eff,
            want_dbg_dis,
        )

        # Undemoted sample: taken once the SMC sees the lifecycle word of the
        # image, with neither demote set at the boundary.
        for _ in range(SETTLE_CYCLES):
            if self._rd(self.dut.smc_lc_state_in_o, "smc_lc_state_in_o") == want_lc:
                break
            await RisingEdge(self.dut.clk_smu_i)
        lc_state_before = self._rd_boundary(self.dut.smc_lc_state_in_o, "smc_lc_state_in_o")
        feat_ctrl_before = self._rd_boundary(self.dut.lcc_feat_ctrl_o, "lcc_feat_ctrl_o")
        demote1_before = self._rd_boundary(self.dut.lcc_demote_state_1_o, "lcc_demote_state_1_o")
        demote2_before = self._rd_boundary(self.dut.lcc_demote_state_2_o, "lcc_demote_state_2_o")
        baseline_open = (feat_ctrl_before & 0xFFFF_FFFF) != 0
        self.log.info(
            "feat_ctrl before any demote: 0x%016x (low32 %s), lc_state=0x%02x "
            "demote1=%s demote2=%s; the %s row without demotes gives 0x%016x",
            feat_ctrl_before,
            "open" if baseline_open else "closed",
            lc_state_before,
            format(demote1_before, "#04b"),
            format(demote2_before, "#04b"),
            state,
            want_before,
        )

        verdict = None
        _, boot_rom_seen, iccm_seen = sep_boot_order_from_hw(self.dut, self._rd)
        traces = 0
        pc_hist: Counter[int] = Counter()

        for _ in range(max_cycles):
            await RisingEdge(self.dut.clk_smu_i)
            if self._rd(self.dut.sep_trace_valid_o, "sep_trace_valid_o"):
                pc = self._rd(self.dut.sep_pc_o, "sep_pc_o") & 0xFFFF_FFFF
                traces += 1
                pc_hist[pc] += 1
                boot_rom_seen |= SEP_BOOT_ROM_BASE <= pc < SEP_BOOT_ROM_END
                iccm_seen |= SEP_ICCM_BASE <= pc < SEP_ICCM_END
                if verdict is None:
                    if pc == pass_pc:
                        verdict = ("pass", None)
                    elif pc in fail_pcs:
                        verdict = ("fail", fail_pcs[pc])
            if verdict is not None:
                break

        for _ in range(SETTLE_CYCLES):
            await RisingEdge(self.dut.clk_smu_i)

        lc_state = self._rd_boundary(self.dut.smc_lc_state_in_o, "smc_lc_state_in_o")
        feat_ctrl = self._rd_boundary(self.dut.lcc_feat_ctrl_o, "lcc_feat_ctrl_o")
        dbg_disable = self._rd_boundary(self.dut.lcc_dbg_disable_o, "lcc_dbg_disable_o")
        demote1 = self._rd_boundary(self.dut.lcc_demote_state_1_o, "lcc_demote_state_1_o")
        demote2 = self._rd_boundary(self.dut.lcc_demote_state_2_o, "lcc_demote_state_2_o")

        post_open = (feat_ctrl & 0xFFFF_FFFF) != 0
        dbg_disabled = dbg_disable != 0

        for line in format_pc_profile(syms, pc_hist, traces):
            self.log.info("%s", line)
        self.log.info(
            "observed: lc_state=0x%02x feat_ctrl 0x%016x->0x%016x (low32 %s->%s) "
            "dbg_disable=0x%04x demote1=%s demote2=%s",
            lc_state,
            feat_ctrl_before,
            feat_ctrl,
            "open" if baseline_open else "closed",
            "open" if post_open else "closed",
            dbg_disable,
            format(demote1, "#04b"),
            format(demote2, "#04b"),
        )

        errors: list[str] = []
        if verdict is None:
            errors.append(
                f"firmware reached no terminal loop within {max_cycles} cycles (traces={traces})"
            )
        elif verdict[0] == "fail":
            errors.append(f"firmware parked in the {verdict[1]} fail loop")
        if not boot_rom_seen:
            errors.append("SEP never fetched from the boot-ROM window")
        if not iccm_seen:
            errors.append("SEP never executed in the ICCM range")

        if lc_state != want_lc:
            errors.append(
                f"SMC received lc_state 0x{lc_state:02x}, expected 0x{want_lc:02x} "
                "-- the eFuse image did not reach the SMC as this state"
            )
        # The firmware always sets both demotes, so the register side is
        # state-independent; only the effect may differ.
        if demote1 != DEMOTE_SET or demote2 != DEMOTE_SET:
            errors.append(
                f"demote not asserted at the SMU boundary "
                f"(demote1={demote1:#04b} demote2={demote2:#04b})"
            )
        if lc_state_before != want_lc:
            errors.append(
                f"SMC lc_state was 0x{lc_state_before:02x}, not 0x{want_lc:02x}, "
                f"{SETTLE_CYCLES} cycles into the run, so no undemoted sample was taken "
                "in this state"
            )
        if (demote1_before, demote2_before) != (DEMOTE_CLEAR, DEMOTE_CLEAR):
            errors.append(
                f"a demote did not read the clear code {DEMOTE_CLEAR:#04b} at the undemoted sample "
                f"(demote1={demote1_before:#04b} demote2={demote2_before:#04b})"
            )
        if feat_ctrl_before != want_before:
            errors.append(
                f"feat_ctrl before any demote is 0x{feat_ctrl_before:016x}, the {state} "
                f"row without demotes gives 0x{want_before:016x}"
            )
        if feat_ctrl != want_after:
            errors.append(
                f"feat_ctrl with both demotes set is 0x{feat_ctrl:016x}, the {state} "
                f"row with both demotes gives 0x{want_after:016x}"
            )
        if dbg_disabled != want_dbg_dis:
            errors.append(
                f"dbg_disable is 0x{dbg_disable:04x}, expected "
                f"{'asserted' if want_dbg_dis else 'clear'} for this state"
            )

        assert not errors, "SEP LCC state matrix: " + "; ".join(errors)

        self.log.info(
            "CHK-SEP-LCC-STATE-DECODE: PASS (eFuse image %s -> SMC lc_state 0x%02x, the "
            "word the lifecycle table gives for that state)",
            state,
            lc_state,
        )
        self.log.info(
            "CHK-SEP-LCC-STATE-PROFILE: PASS (feat_ctrl 0x%016x before any demote and "
            "0x%016x with both demotes set equal the %s rows of the feature control "
            "profile for SIP_DIS 0x%016x and SYS_DIS 0x%016x; dbg_disable 0x%04x; both "
            "demotes asserted at the boundary)",
            feat_ctrl_before,
            feat_ctrl,
            state,
            sip_dis,
            sys_dis,
            dbg_disable,
        )
        for token in ("SEP_LCC_STATE_DECODE_OK", "SEP_LCC_STATE_PROFILE_OK"):
            self.log.info("EVIDENCE: %s", token)
            self.log.info("EVIDENCE:%s", token)
            self.log.info("EVIDENCE:CHK-%s", token)
            self.log.info("EVIDENCE: CHK-%s", token)
