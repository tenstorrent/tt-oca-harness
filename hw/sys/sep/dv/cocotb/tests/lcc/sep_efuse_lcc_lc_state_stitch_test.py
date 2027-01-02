# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The sensed eFuse lc_state reaches the lifecycle controller and decodes to the golden FEAT_CTRL.

Walks the lifecycle state up the monotonic OTP W1S chain TEST_DEV -> PROD ->
RMA_SIP_1 -> RMA_CHIP_1 and, at each step, proves the eFuse-sensed lc_state is
stitched into the lifecycle controller and decoded into the right feature-control
vector:

  * the LC_STATE shadow register reads back the differential-encoded state, and
  * FEAT_CTRL reads back exactly ``feat_ctrl_expected(...)`` from the LCC golden
    model (the spec-derived decode of lc_state x SIP_DIS x SYS_DIS).

After the initial preload, state advances are driven through EFUSE_PROGRAM_CTRL
and a resense. The RMA_SIP/RMA_CHIPLET steps first perform the matching token
operation so the LC_STATE token gates authorize the OTP bit program. SIP_DIS
and SYS_DIS are pinned to distinct non-zero vectors so the decoded FEAT_CTRL
differs per state and the golden check cannot pass vacuously.

Each observed lc_state is also checked for a legal encoding and, from the second
state read on, for a legal transition from the state observed before it (the same
state is legal after a re-sense with no program). The walk tries no refused
transition: sep_lcc_lc_state_transition_matrix_test grades set-only bits and the
terminal INVALID state.

After the initial TEST_DEV sense (TEST_EN strap = 0) the test raises the
frontdoor ``test_en_strap_i``, re-senses, and proves the latched
``secure_tm_o`` follows the strap while ``FEAT_CTRL`` stays on the same
golden (SECURE_TM does not qualify feature control). The same legs also
score ``dbg_disable.dft_secure`` against Case 3 of the DTP gating ladder
(hw/sys/sep/dv/docs/SEP_VPLAN.adoc, "Debug-disable gating ladder"): the strap
is not a term, so the bit must not follow ``secure_tm``. The last leg repeats the
check in RMA_CHIPLET at strap 1, where Case 3 is open and the bit must be 0.
With the strap high in TEST_DEV, the test writes two program starts of the next
LC_STATE bit. Both writes land (``program_enable`` and ``efuse_data`` read 0 before
each start and 1 after it), no fuse command reaches ``efuse_shim_command_req_o``
(CHK-STM-PROG-BLOCK-STATUS, ``hw/ip/efuse/doc/architecture.adoc:455-457``) and the bit
stays 0 (CHK-SECURE-TM-PROG-BLOCK). The first start is refused: it goes from
``program_done`` = 0 and ``program_status`` = 0 to ``program_busy`` = 0,
``program_done`` = 1 and ``program_status`` = 1 (``efuse_interface_ctrl.rdl:76``). After
the second start the three fields hold the values from before it, so they do not show
whether that start was refused again or ignored (``:90``). The strap is then lowered,
and each program at strap 0 shows its PROGRAM command at the same port
(CTRL-STM-PROG-TAP), so the count of 0 is not a dead tap; the rest of
the walk runs at ``secure_tm=0`` so LC_STATE programming is not blocked by
``efuse_guard``. The strap rises again after the release check.

``lc_sigint_err`` has no legal OTP stimulus -- sense regenerates ``{~raw, raw}``.
The test injects a broken pair at the LCC decoder input through the tb_top
``lc_sigint_inject_i`` port after the walk. Observation is the DUT
``sep_ras_o.lc_sigint_err`` probe plus an AXI ``FEAT_CTRL`` readback of 0 (fail-closed).
After the inject falls the decoder input is a complementary pair again, so
``lc_sigint_err`` falls to 0 within a bound of clocks (the line logs
``release_clks``), and then ``FEAT_CTRL`` and ``lcc_feat_ctrl_probe_o`` both equal
the profile decode of the last state with the image's ``SIP_DIS`` and ``SYS_DIS``
(CHK-LC-SIGINT-RELEASE, ``hw/sys/sep/doc/lifecycle_controller.adoc:42-43``).

FCOV owner window (``env/sep_fcov_gate.py``): it opens after the eFuse image is
staged and before the first sense, and closes after the last state check of the
walk, before the broken-pair inject. Inside it every fuse-sense completion
(test_mode.adoc:29) is graded by the next state check (``secure_tm_o`` equals the
strap, ``SEC_DIS`` 0), and the TEST_DEV to PROD step (lifecycle_controller.adoc:119,
PROD 4'b0001) is graded by CHK-GOLDEN and CHK-LC-INPUT on the resensed
``LC_STATE`` read. The first FAIL closes the window before it propagates. The
forced decoder input and the resense after it are outside the window.
"""

from __future__ import annotations

import hashlib

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_axi_agent import SepAxiItem, SepAxiOp
from env.sep_efuse_bank_watch import SepShimCmdMonitor
from env.sep_efuse_field_map import spec_secret_regs
from env.sep_efuse_image import LC_WORD_IDX, SepEfuseImage
from env.sep_efuse_plan import feat_ctrl_profile
from env.sep_efuse_test_lib import SepEfuseFd, wait_bit
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_stitch_state_pass,
)
from env.sep_lcc_golden import (
    CHIPLET_DBG_BIT,
    LC_PROD,
    LC_RMA_CHIP_1,
    LC_RMA_SIP_1,
    LC_TEST_DEV,
    SEP_DBG_BIT,
    SIP_DBG_BIT,
    dbg_disable_expected,
    dbg_disable_sample,
    is_legal_lc,
    is_valid_lc_transition,
    lc_state_name,
)
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL, EFUSE_MMR, sym
from seq_lib.sep_efuse_rma_token_seq import (
    EOP_RMA_CHIPLET,
    EOP_RMA_SIP,
    TOKEN_MATCH,
)
from seq_lib.sep_lcc_stitch_check_seq import sep_lcc_stitch_check_seq

TEST = "sep_efuse_lcc_lc_state_stitch_test"

_MAX_SENSE_CYCLES = 20_000
# Clocks from the inject fall to lc_sigint_err at 0 (a bound: no text states a
# latency). A timeout fails CHK-LC-SIGINT-RELEASE.
_SIGINT_BOUND = 200

# otp_fuse_controller.adoc names the Key Manager secret fields that the stitch
# grades for disconnect; spec_secret_regs() returns them. (The SECURE_TM program
# block list, LOCK / LC_STATE / SIP_DIS / SYS_DIS, is a different set.)
_SECRET_FIELDS = spec_secret_regs()

# Monotonic lifecycle chain exercised.
_LC_CHAIN = (LC_TEST_DEV, LC_PROD, LC_RMA_SIP_1, LC_RMA_CHIP_1)

# Distinct, non-zero disable vectors so each decoded FEAT_CTRL is a different,
# non-trivial value (guards every golden check against a vacuous pass).
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0F
_SYS_DIS = 0x00FF_00FF_00FF_00FF

# Block bases from the generated map.
_EFUSE_PROGRAM_CTRL = EFUSE_INTERFACE_CTRL.addr("EFUSE_PROGRAM_CTRL")
_EFUSE_PROGRAM_ADDR = EFUSE_INTERFACE_CTRL.addr("EFUSE_PROGRAM_ADDR")
_PG_ADDR = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_ADDR", "efuse_addr")
_PG_DATA = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "efuse_data")
_PG_GO = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "efuse_program_go")
_PG_ENABLE = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_enable")
_PG_BUSY = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_busy")
_PG_DONE = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_done")
_PG_STATUS = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_status")
_RMA_SIP_TOKEN_I = sym("SEP_EFUSE_WRAP_EFUSE_MMR_RMA_SIP_TOKEN_I_0__REG_ADDR")
_RMA_CHIPLET_TOKEN_I = sym("SEP_EFUSE_WRAP_EFUSE_MMR_RMA_CHIPLET_TOKEN_I_0__REG_ADDR")
_TOKEN_EOP = sym("SEP_EFUSE_WRAP_EFUSE_MMR_TOKEN_EOP_REG_ADDR")
_RMA_SIP_TOKEN_MATCH = sym("SEP_EFUSE_WRAP_EFUSE_MMR_RMA_SIP_TOKEN_MATCH_REG_ADDR")
_RMA_CHIPLET_TOKEN_MATCH = sym("SEP_EFUSE_WRAP_EFUSE_MMR_RMA_CHIPLET_TOKEN_MATCH_REG_ADDR")
# The match code is stated in hw/ip/efuse/regs/efuse_mmr.rdl:58 and
# hw/sys/sep/doc/token_processing.adoc:120. The generated export has no symbol for
# it, so take the shared DV-owned constant. The field mask comes from the export.
_TOKEN_MATCH_STATUS = EFUSE_MMR.field_mask("TOKEN_MATCH", "token_match_status")

_RMA_SIP_TOKEN_DIGEST = sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_RMA_SIP_TOKEN_DIGEST_REG_ADDR")
_RMA_CHIPLET_TOKEN_DIGEST = sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_RMA_CHIPLET_TOKEN_DIGEST_REG_ADDR")
# otp_fuse_controller.adoc: LC_STATE starts at bit 96. efuse_guard gates program addresses BASE+1
# (RMA_SIP token) and BASE+2 (RMA_CHIPLET token) on a token match.
# LC_WORD_IDX * 32 so the program address tracks the generated LC_STATE word.
_LC_STATE_BIT_BASE = LC_WORD_IDX * 32

_TOKEN_RMA_SIP = 0
_TOKEN_RMA_CHIPLET = 1
_TOKEN_VALUE = {
    _TOKEN_RMA_SIP: int("111122223333444455556666777788889999aaaabbbbccccddddeeeeffff0001", 16),
    _TOKEN_RMA_CHIPLET: int("22223333444455556666777788889999aaaabbbbccccddddeeeeffff00011111", 16),
}


class _lcc_otp_program_seq(pyuvm.uvm_sequence):
    """Frontdoor OTP bit program sequence for the LCC LC_STATE walk."""

    def __init__(
        self,
        bit_addr: int,
        *,
        token_kind: int | None = None,
        max_attempts: int = 10,
        name: str = "lcc_otp_program_seq",
    ) -> None:
        super().__init__(name)
        self.bit_addr = bit_addr
        self.token_kind = token_kind
        self.max_attempts = max_attempts
        # Number of attempts that completed with an error (each forces one retry).
        self.retry_count = 0
        # PROGRAM_CTRL word at the completion of each attempt, in attempt order.
        # An attempt that does not complete adds no entry.
        self.attempt_status: list[int] = []
        self.attempt_pre: list[int] = []
        # EFUSE_PROGRAM_ADDR read back after the last address write.
        self.addr_readback: int | None = None
        self.addr_written: int | None = None

    async def _access(
        self,
        op: SepAxiOp,
        addr: int,
        *,
        data: int = 0,
        expected: int | None = None,
        label: str = "axi",
    ) -> int:
        item = SepAxiItem(f"{label}_0x{addr:08x}")
        item.op = op
        item.addr = addr
        item.length = 4
        item.wdata = data
        item.expected = expected
        await self.start_item(item)
        await self.finish_item(item)
        return item.rdata

    async def _write(self, addr: int, data: int, label: str) -> None:
        await self._access(SepAxiOp.WRITE, addr, data=data, label=label)

    async def _read(self, addr: int, label: str) -> int:
        return await self._access(SepAxiOp.READ, addr, label=label)

    async def _write_u256_le(self, base: int, value: int, label: str) -> None:
        for i in range(8):
            await self._write(base + 4 * i, (value >> (32 * i)) & 0xFFFF_FFFF, label)

    @staticmethod
    def _token_digest(token: int) -> int:
        digest = hashlib.sha256(token.to_bytes(32, "big")).digest()
        return int.from_bytes(digest, "big")

    async def _match_token(self) -> None:
        assert self.token_kind is not None
        token = _TOKEN_VALUE[self.token_kind]
        if self.token_kind == _TOKEN_RMA_SIP:
            digest_base = _RMA_SIP_TOKEN_DIGEST
            token_base = _RMA_SIP_TOKEN_I
            eop_value = EOP_RMA_SIP
            match_addr = _RMA_SIP_TOKEN_MATCH
            token_name = "RMA_SIP"
        else:
            digest_base = _RMA_CHIPLET_TOKEN_DIGEST
            token_base = _RMA_CHIPLET_TOKEN_I
            eop_value = EOP_RMA_CHIPLET
            match_addr = _RMA_CHIPLET_TOKEN_MATCH
            token_name = "RMA_CHIPLET"

        await self._write_u256_le(digest_base, self._token_digest(token), "token_digest")
        await self._write_u256_le(token_base, token, "token_input")
        await self._write(_TOKEN_EOP, eop_value, "token_eop")

        for _ in range(200):
            await ClockCycles(cocotb.top.clk_i, 1)
            result = await self._read(match_addr, "token_match") & _TOKEN_MATCH_STATUS
            if result == TOKEN_MATCH:
                cocotb.log.info("[lcc] %s token matched", token_name)
                return
        raise AssertionError(f"{token_name} token did not match")

    async def body(self) -> None:
        if self.token_kind is not None:
            await self._match_token()

        # Field masks from the generated export, like the register address above,
        # so a field move in the RDL moves the programming word with it.
        addr = self.bit_addr & _PG_ADDR
        wdata = _PG_DATA | _PG_GO | _PG_ENABLE
        saw_retry = False
        for attempt in range(1, self.max_attempts + 1):
            await self._write(_EFUSE_PROGRAM_ADDR, addr, "program_addr")
            self.addr_written = addr
            self.addr_readback = await self._read(_EFUSE_PROGRAM_ADDR, "program_addr_rb")
            if self.addr_readback != addr:
                raise AssertionError(
                    f"CHK-EFUSE-ADDR-RB FAIL: EFUSE_PROGRAM_ADDR read "
                    f"0x{self.addr_readback:08x} after write 0x{addr:08x} "
                    f"(OTP bit {self.bit_addr})"
                )
            self.attempt_pre.append(await self._read(_EFUSE_PROGRAM_CTRL, "program_status_pre"))
            await self._write(_EFUSE_PROGRAM_CTRL, wdata, "program_ctrl")

            for _ in range(200):
                await ClockCycles(cocotb.top.clk_i, 1)
                status = await self._read(_EFUSE_PROGRAM_CTRL, "program_status")
                if not (status & _PG_DONE):
                    continue
                self.attempt_status.append(status)

                await self._write(_EFUSE_PROGRAM_CTRL, 0, "program_ctrl_clear")
                if (status & _PG_STATUS) == 0:
                    if saw_retry:
                        cocotb.log.info(
                            "CHK-OTP-RETRY PASS: OTP bit[%d] programmed after retry",
                            self.bit_addr,
                        )
                    cocotb.log.info("[lcc] OTP bit[%d] programmed via frontdoor", self.bit_addr)
                    return

                if attempt == self.max_attempts:
                    raise AssertionError(
                        f"OTP program bit {self.bit_addr} failed after "
                        f"{self.max_attempts} attempts: status=0x{status:08x}"
                    )

                saw_retry = True
                self.retry_count += 1
                cocotb.log.info(
                    "[lcc] OTP bit[%d] program failed on attempt %d; retrying",
                    self.bit_addr,
                    attempt,
                )
                break
            else:
                raise AssertionError(
                    f"OTP program bit {self.bit_addr} did not complete on attempt {attempt}"
                )


@pyuvm.test()
class sep_efuse_lcc_lc_state_stitch_test(sep_base_test):
    """At each lifecycle step, LC_STATE and FEAT_CTRL read back the golden decode."""

    async def _sense_initial_state(self, image: SepEfuseImage, raw: int) -> None:
        image.set_lc_state(raw)
        self.write_efuse_image(image)
        # The first fuse-sense completion is a graded strap sample: the window
        # opens before the release that starts it.
        open_graded_window(TEST, self.logger)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)

    async def _program_state_and_resense(self, image: SepEfuseImage, raw: int) -> None:
        bit_addr = {
            LC_PROD: _LC_STATE_BIT_BASE + 0,
            LC_RMA_SIP_1: _LC_STATE_BIT_BASE + 1,
            LC_RMA_CHIP_1: _LC_STATE_BIT_BASE + 2,
        }[raw]
        token_kind = {
            LC_PROD: None,
            LC_RMA_SIP_1: _TOKEN_RMA_SIP,
            LC_RMA_CHIP_1: _TOKEN_RMA_CHIPLET,
        }[raw]
        shim = SepShimCmdMonitor().start()
        shim_mark = shim.mark()
        seq = _lcc_otp_program_seq(bit_addr, token_kind=token_kind)
        await self.start_seq(seq)
        programs = len(shim.programs_since(shim_mark, address=bit_addr))
        attempts = len(seq.attempt_status)
        await shim.stop()
        assert programs >= 1 and programs == attempts, (
            f"CTRL-STM-PROG-TAP FAIL: OTP bit[{bit_addr}] at strap 0: {programs} PROGRAM "
            f"command(s) at efuse_shim_command_req_o for {attempts} attempt(s); a start with "
            "no command was refused, not failed by the injection"
        )
        self.logger.info(
            "CTRL-STM-PROG-TAP PASS: OTP bit[%d] programmed at strap 0 with %d PROGRAM "
            "command(s) at efuse_shim_command_req_o for %d attempt(s)",
            bit_addr,
            programs,
            attempts,
        )
        self._total_program_retries += seq.retry_count
        if raw == LC_PROD:
            assert self._secure_tm_prog_blocked, (
                "test bug: PROD program ran without a strap-up block attempt"
            )
        image.set_lc_state(raw)
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)

    def _check_dbg_disable(self, feat_ctrl: int, *, secure_tm: int, tag: str) -> None:
        """dbg_disable against the DTP ladder for this same FEAT_CTRL.

        ``dft_secure`` is Case 3 (SIP_DBG & CHIPLET_DBG & SEP_DBG), inverted.
        The TEST_EN strap is not a term: the same FEAT_CTRL must produce the
        same bit at both polarities. A formula of ``!secure_tm`` fails here
        whenever Case 3 and the strap disagree.
        """
        got = dbg_disable_sample(cocotb.top)
        want = dbg_disable_expected(feat_ctrl)
        for name, exp in want.items():
            assert got[name] == exp, (
                f"CHK-DFT-SECURE FAIL: {tag}: dbg_disable.{name}={got[name]} expected {exp} for "
                f"FEAT_CTRL=0x{feat_ctrl:016x} secure_tm={secure_tm} "
                f"(sep_dbg={(feat_ctrl >> SEP_DBG_BIT) & 1} "
                f"chiplet_dbg={(feat_ctrl >> CHIPLET_DBG_BIT) & 1} "
                f"sip_dbg={(feat_ctrl >> SIP_DBG_BIT) & 1})"
            )
        self.logger.info(
            "CHK-DFT-SECURE PASS: %s dft_secure=%d (Case 3, independent of "
            "secure_tm=%d; sep_dbg=%d chiplet_dbg=%d sip_dbg=%d)",
            tag,
            got["dft_secure"],
            secure_tm,
            (feat_ctrl >> SEP_DBG_BIT) & 1,
            (feat_ctrl >> CHIPLET_DBG_BIT) & 1,
            (feat_ctrl >> SIP_DBG_BIT) & 1,
        )

    def _sensed_secret(self, image: SepEfuseImage, name: str) -> int:
        """Read one KM-secret field out of the sensed shadow array by backdoor.

        ``rd`` raises on an X or Z bit of the probe, so an unknown output cannot
        pass the zero compare of the strap-high half.
        """
        sensed = self.rd(cocotb.top.efuse_shadow_probe_o)
        fld = image.field(name)
        val = 0
        for i in range(fld.n_words):
            word = (sensed >> (32 * (fld.word + i))) & 0xFFFF_FFFF
            val |= word << (32 * i)
        return val

    async def _check_state(
        self,
        image: SepEfuseImage,
        raw: int,
        *,
        secure_tm: int,
        sigint_err: int = 0,
        prev_raw: int | None,
    ) -> int:
        """Value-check LC shadow + FEAT_CTRL; return the DUT-observed LC code.

        A call without the inject writes the stitch pass label 0 first and 1
        only after every check of the call passed, so the FCOV samples held
        since the last label (the fuse-sense completion strap sample and the
        TEST_DEV to PROD step) count only for a passing state check.
        """
        if not sigint_err:
            set_stitch_state_pass(False, self.logger)
        tm_chk = "CHK-SECURE-TM-ON" if secure_tm else "CHK-SECURE-TM-OFF"
        observed_sec_dis = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        observed_tm = int(cocotb.top.secure_tm_o.value) & 0x1
        observed_sigint = int(cocotb.top.lcc_sigint_err_probe_o.value) & 0x1
        strap = int(cocotb.top.test_en_strap_i.value) & 0x1
        state_chk = "CHK-SIGINT" if sigint_err else tm_chk
        assert observed_sec_dis == 0, (
            f"{state_chk} FAIL: sec_dis={observed_sec_dis} but this walk presents no "
            f"SEC_DISABLE token (LC=0x{raw:x})"
        )
        assert observed_tm == secure_tm, (
            f"{tm_chk} FAIL: secure_tm_o={observed_tm} after TEST_EN strap={secure_tm} "
            f"(test_en_strap_i={strap}, LC=0x{raw:x})"
        )
        assert observed_sigint == sigint_err, (
            f"{'CHK-SIGINT' if sigint_err else 'CHK-LC-INPUT'} FAIL: "
            f"lc_sigint_err={observed_sigint} expected {sigint_err} at LC=0x{raw:x}"
        )
        seq = sep_lcc_stitch_check_seq(
            image,
            secure_tm=secure_tm,
            sec_dis=0,
            sigint_err=sigint_err,
        )
        mark = self.sb_mark()
        await self.start_seq(seq)
        tag = f"{lc_state_name(raw)} tm={secure_tm} sigint={sigint_err}"
        self.assert_sb_judged(mark, f"CHK-GOLDEN {tag}")
        assert seq.observed_feat is not None, "sequence did not publish AXI FEAT_CTRL"
        feat = seq.observed_feat
        if not sigint_err:
            self._feat_by_state[raw] = feat

        if raw == LC_TEST_DEV and not sigint_err:
            self._test_dev_feat_by_tm[secure_tm] = feat
        if not sigint_err:
            # test_mode.adoc:29: the fuse-sense completion samples the strap.
            self.logger.info(
                "%s PASS: %s secure_tm_o=%d test_en_strap_i=%d sec_dis=%d, "
                "FEAT_CTRL=0x%016x (golden of %s; SECURE_TM does not qualify feat_ctrl)",
                tm_chk,
                lc_state_name(raw),
                observed_tm,
                strap,
                observed_sec_dis,
                feat,
                lc_state_name(raw),
            )
        self._check_dbg_disable(
            feat,
            secure_tm=secure_tm,
            tag=f"{lc_state_name(raw)} tm={secure_tm} sigint={sigint_err}",
        )
        if sigint_err:
            assert feat == 0, (
                f"CHK-SIGINT FAIL: sigint fail-closed expects AXI FEAT_CTRL=0, got 0x{feat:016x} "
                f"(lcc_sigint_err_probe_o={observed_sigint} sec_dis={observed_sec_dis})"
            )
            self.logger.info(
                "CHK-SIGINT PASS: inject took: lcc_sigint_err_probe_o=%d, "
                "AXI FEAT_CTRL=0x%016x (fail-closed)",
                observed_sigint,
                feat,
            )

        if sigint_err:
            return prev_raw if prev_raw is not None else raw

        observed = seq.observed_lc_raw
        assert observed is not None, "sequence did not publish an observed LC code"
        assert is_legal_lc(observed), (
            f"CHK-LC-INPUT FAIL: DUT returned an illegal LC code 0x{observed:x} "
            f"(programmed {lc_state_name(raw)})"
        )
        transition = "n/a (first state)"
        if prev_raw is not None:
            assert is_valid_lc_transition(prev_raw, observed), (
                f"CHK-LC-INPUT FAIL: illegal LC transition {lc_state_name(prev_raw)} -> "
                f"{lc_state_name(observed)} (as observed on the DUT)"
            )
            transition = f"{lc_state_name(prev_raw)} -> {lc_state_name(observed)} legal"
        self.logger.info(
            "CHK-LC-INPUT PASS: %s observed LC code 0x%x reached the "
            "controller (legal encoding, transition %s)",
            lc_state_name(observed),
            observed,
            transition,
        )
        self.logger.info(
            "CHK-GOLDEN PASS: %s FEAT_CTRL=0x%016x matches the golden decode",
            lc_state_name(raw),
            feat,
        )
        # Every check of this state passed: raise the pass label and hold it
        # for two clk_i edges so the sampler sees the rise inside the window.
        set_stitch_state_pass(True, self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        return observed

    async def _walk_chain(self, image: SepEfuseImage) -> int | None:
        """Walk _LC_CHAIN inside the FCOV window; return the last observed LC code."""
        prev_raw: int | None = None
        for i, raw in enumerate(_LC_CHAIN):
            assert is_legal_lc(raw), f"test bug: illegal LC code 0x{raw:x}"
            if i == 0:
                await self._sense_initial_state(image, raw)
                prev_raw = await self._check_state(
                    image,
                    raw,
                    secure_tm=0,
                    prev_raw=prev_raw,
                )
                # CHK-SECRET-BLANK, first half: with the strap low every
                # KM-secret field must be present in the sensed shadow.
                # Captured BEFORE the strap goes up so the disconnect below is
                # a transition on one image rather than an observation that
                # could also be satisfied by a DUT that never sensed them.
                open_secrets: dict[str, int] = {}
                for name in _SECRET_FIELDS:
                    staged = image.field_int(name)
                    assert staged != 0, (
                        f"test bug: staged {name} is zero, so the disconnect "
                        f"check below would pass on a DUT that ignores secure_tm"
                    )
                    sensed = self._sensed_secret(image, name)
                    assert sensed == staged, (
                        f"CHK-SECRET-BLANK FAIL: {name} at secure_tm=0 sensed 0x{sensed:x} != staged 0x{staged:x}"
                    )
                    open_secrets[name] = sensed

                # Latch TEST_EN on the next sense-done. resense pulses rst_ni
                # (clears the latch flop) then re-samples the strap.
                cocotb.top.test_en_strap_i.value = 1
                await self.resense(max_cycles=_MAX_SENSE_CYCLES)
                prev_raw = await self._check_state(
                    image,
                    raw,
                    secure_tm=1,
                    prev_raw=prev_raw,
                )
                # Second half: the same image, every KM-secret field, strap high.
                # The four fields read as zero downstream while SECURE_TM is 1
                # (hw/sys/sep/doc/otp_fuse_controller.adoc:24-25), and the eFuse
                # controller masks the secret shadow outputs to zero
                # (hw/sys/sep/doc/test_mode.adoc:62-63).
                for name in _SECRET_FIELDS:
                    blanked = self._sensed_secret(image, name)
                    assert blanked == 0, (
                        f"CHK-SECRET-BLANK FAIL: {name} reads 0x{blanked:x} while secure_tm=1, "
                        f"expected 0 (staged secret 0x{open_secrets[name]:x})"
                    )
                    self.logger.info(
                        "CHK-SECRET-BLANK PASS: %s sensed 0x%x (staged) at secure_tm=0 and "
                        "0x%x at secure_tm=1 (expected 0)",
                        name,
                        open_secrets[name],
                        blanked,
                    )

                # CHK-SECURE-TM-PROG-BLOCK: while secure_tm is set, LC_STATE updates
                # from SEP are blocked (hw/sys/sep/doc/lifecycle_controller.adoc,
                # "secure_tm and the Secure Scan Chain"). Two program starts must
                # not set the bit, and after the strap drops and the bank is sensed again
                # the LC_STATE shadow still equals the image without the bit.
                # CHK-STM-PROG-BLOCK-STATUS: a blocked program start completes with
                # an error without issuing a command (hw/ip/efuse/doc/architecture.adoc,
                # Fuse Command Blocking). The one-shot injection is armed here, and a
                # program that it fails reads the same program_done, program_status and
                # bank bit as a refusal, so the command count at
                # efuse_shim_command_req_o tells the two apart. Both starts stay in one
                # reset epoch: each reset arms the injection again.
                shim = SepShimCmdMonitor().start()
                shim_mark = shim.mark()
                blocked = _lcc_otp_program_seq(_LC_STATE_BIT_BASE + 0, max_attempts=2)
                try:
                    await self.start_seq(blocked)
                except AssertionError as exc:
                    # A refusal counts only at the address this leg set.
                    if blocked.addr_readback != blocked.addr_written:
                        raise
                    cmds = shim.commands_since(shim_mark)
                    await shim.stop()
                    done_err = _PG_DONE | _PG_STATUS
                    start_rw = _PG_ENABLE | _PG_DATA
                    graded = _PG_BUSY | done_err | start_rw
                    pre = [st & graded for st in blocked.attempt_pre]
                    ends = [st & graded for st in blocked.attempt_status]
                    statuses = ",".join(f"0x{st:08x}" for st in blocked.attempt_status)
                    pres = ",".join(f"0x{st:08x}" for st in blocked.attempt_pre)
                    # The first start runs from the cleared state after the re-sense, so
                    # it shows its own completion. The second runs with program_done set
                    # by the first; a refused go leaves it set and sets program_status
                    # (efuse_interface_ctrl.rdl:76, :90), so no register or port value
                    # tells a second refusal from a start that the controller ignores.
                    # program_enable and efuse_data are software-owned (:69, :102): 0
                    # before a start and 1 after it show that the start write landed.
                    if pre != [0, done_err] or ends != [done_err | start_rw] * 2 or cmds:
                        issued = ",".join(f"{c.name}@0x{c.address:x}" for c in cmds)
                        raise AssertionError(
                            "CHK-STM-PROG-BLOCK-STATUS FAIL: each start must read "
                            "program_enable=0 efuse_data=0 before it and program_enable=1 "
                            "efuse_data=1 program_busy=0 program_done=1 program_status=1 after "
                            "it, the first from program_done=0 program_status=0 and the second "
                            "from program_done=1 program_status=1, with no fuse command at "
                            f"efuse_shim_command_req_o; pre=[{pres}] status=[{statuses}] "
                            f"fuse_cmds={len(cmds)} [{issued}] ({exc})"
                        )
                    self.logger.info(
                        "CHK-STM-PROG-BLOCK-STATUS PASS: both start writes landed "
                        "(program_enable and efuse_data 0 before and 1 after each) and "
                        "fuse_cmds=%d at efuse_shim_command_req_o; the first start was refused, "
                        "from program_done=0 program_status=0 to program_busy=0 program_done=1 "
                        "program_status=1; after the second start they read program_busy=0 "
                        "program_done=1 program_status=1, as before it, so this does not show "
                        "whether the second start was refused again or ignored; "
                        "pre=[%s] status=[%s]",
                        len(cmds),
                        pres,
                        statuses,
                    )
                    self._secure_tm_prog_blocked = True
                    start_writes = len(blocked.attempt_status)
                else:
                    raise AssertionError(
                        f"CHK-SECURE-TM-PROG-BLOCK FAIL: OTP bit[{_LC_STATE_BIT_BASE}] programmed "
                        f"while secure_tm=1; "
                        f"efuse_guard must block every fuse command under the strap"
                    )

                # Drop the strap before the walk resumes. LC_STATE carries
                # SECURE_TM_LOCK and the guard blanks the command interface outright,
                # so programming and secure_tm cannot both hold -- the strap phase is
                # scoped to the DFT-column and secret-disconnect checks
                # above. The same bit programs for real in the next iteration, which
                # is what makes the refusal above a gate rather than a dead path.
                cocotb.top.test_en_strap_i.value = 0
                await self.resense(max_cycles=_MAX_SENSE_CYCLES)
                prev_raw = await self._check_state(
                    image,
                    raw,
                    secure_tm=0,
                    prev_raw=prev_raw,
                )
                # resense compared the whole sensed shadow with the image, which does
                # not hold the blocked bit, so a written bit fails there.
                self.logger.info(
                    "CHK-SECURE-TM-PROG-BLOCK PASS: OTP bit[%d] (EFUSE_PROGRAM_ADDR read "
                    "back before the go) not programmed by %d program start write(s) under "
                    "secure_tm=1; the post-sense shadow equals the image without it "
                    "(expected LC=0x%x)",
                    blocked.addr_readback,
                    start_writes,
                    raw,
                )
            else:
                await self._program_state_and_resense(image, raw)
                prev_raw = await self._check_state(
                    image,
                    raw,
                    secure_tm=0,
                    prev_raw=prev_raw,
                )
        return prev_raw

    async def run_scenario(self) -> None:
        # Pinned disable vectors + seeded-random data; LC_STATE set per step.
        image = SepEfuseImage().randomize(
            self.random_seed(),
            lc_raw=LC_TEST_DEV,
            fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS},
        )
        # Count of injected OTP-program failures the program sequences had to
        # retry past. The testlist arms deterministic failure injection
        # (+sep_efuse_prog_fail_count), so a zero count means the retry path was
        # never exercised -- asserted at the end so the retry check is non-vacuous.
        self._total_program_retries = 0
        self._secure_tm_prog_blocked = False
        self._feat_by_state: dict[int, int] = {}
        self._test_dev_feat_by_tm: dict[int, int] = {}
        try:
            prev_raw = await self._walk_chain(image)
        except BaseException:
            # The first FAIL closes the window before it propagates.
            close_graded_window(self.logger)
            raise
        close_graded_window(self.logger)
        set_stitch_state_pass(False, self.logger)

        # Broken-pair inject: no legal OTP image can present one. Force the
        # LCC decoder input, prove fail-closed, then release and restore.
        last_raw = _LC_CHAIN[-1]
        # secure_tm=0 here: the TEST_EN strap is dropped after the first state so the
        # walk can program LC_STATE at all. _check_state asserts the observed strap,
        # so these must match the DUT rather than the earlier phase.
        cocotb.top.lc_sigint_inject_i.value = 1
        await ClockCycles(cocotb.top.clk_i, 2)
        await self._check_state(
            image,
            last_raw,
            secure_tm=0,
            sigint_err=1,
            prev_raw=prev_raw,
        )
        cocotb.top.lc_sigint_inject_i.value = 0
        released = await wait_bit(self, "lcc_sigint_err_probe_o", 0, _SIGINT_BOUND)
        # wait_bit returns in the read-only phase; leave it before the AXI read.
        await RisingEdge(cocotb.top.clk_i)
        feat = await SepEfuseFd(self).feat_ctrl()
        sigint_v = cocotb.top.lcc_sigint_err_probe_o.value
        sigint = str(sigint_v)
        probe_v = cocotb.top.lcc_feat_ctrl_probe_o.value
        probe = f"0x{int(probe_v):016x}" if probe_v.is_resolvable else str(probe_v)
        golden = feat_ctrl_profile(
            last_raw, image.field_int("SIP_DIS"), image.field_int("SYS_DIS")
        ).value
        release_clks = "none" if released is None else released
        # The decoder input is a complementary pair again, so no integrity error
        # holds and the decode follows the state (lifecycle_controller.adoc:42-43).
        if (
            released is None
            or not sigint_v.is_resolvable
            or int(sigint_v) != 0
            or not probe_v.is_resolvable
            or int(probe_v) != golden
            or feat != golden
        ):
            raise AssertionError(
                f"CHK-LC-SIGINT-RELEASE FAIL: lc_state={lc_state_name(last_raw)} "
                f"release_clks={release_clks} (bound {_SIGINT_BOUND}) after the inject fell: "
                f"lcc_sigint_err_probe_o={sigint} (expected 0), FEAT_CTRL=0x{feat:016x} "
                f"lcc_feat_ctrl_probe_o={probe} (expected profile 0x{golden:016x})"
            )
        self.logger.info(
            "CHK-LC-SIGINT-RELEASE PASS: lc_state=%s release_clks=%s bound=%d "
            "lcc_sigint_err_probe_o=%s FEAT_CTRL=0x%016x lcc_feat_ctrl_probe_o=%s "
            "(profile 0x%016x)",
            lc_state_name(last_raw),
            release_clks,
            _SIGINT_BOUND,
            sigint,
            feat,
            probe,
            golden,
        )

        # RMA_CHIPLET opens Case 3, so a strap term in dft_secure shows here: the
        # bit must read 0 at secure_tm=1. TEST_DEV above has Case 3 closed.
        cocotb.top.test_en_strap_i.value = 1
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._check_state(image, last_raw, secure_tm=1, prev_raw=prev_raw)

        assert self._total_program_retries >= 1, (
            "CHK-OTP-RETRY FAIL: OTP-program retry path never exercised: no program failures were "
            "injected/retried across the LC walk (expected deterministic "
            "injection via +sep_efuse_prog_fail_count). The CHK-OTP-RETRY check "
            "would pass vacuously."
        )

        feats = [self._feat_by_state[r] for r in _LC_CHAIN]
        assert len(set(feats)) == len(_LC_CHAIN), (
            f"CHK-NONVAC FAIL: pinned overrides did not produce distinct FEAT_CTRL words: {feats}"
        )
        self.logger.info(
            "CHK-NONVAC PASS: four FEAT_CTRL words are mutually distinct (%s)",
            ", ".join(f"{lc_state_name(r)}=0x{self._feat_by_state[r]:016x}" for r in _LC_CHAIN),
        )
        assert set(self._test_dev_feat_by_tm) == {0, 1}, (
            "CHK-SECURE-TM FAIL: TEST_DEV FEAT_CTRL was not observed at both secure_tm "
            f"values (seen {sorted(self._test_dev_feat_by_tm)})"
        )
        feat_tm0 = self._test_dev_feat_by_tm[0]
        feat_tm1 = self._test_dev_feat_by_tm[1]
        assert feat_tm0 == feat_tm1, (
            f"CHK-SECURE-TM FAIL: TEST_DEV FEAT_CTRL 0x{feat_tm0:016x} at secure_tm=0 "
            f"!= 0x{feat_tm1:016x} at secure_tm=1"
        )
        self.logger.info(
            "CHK-SECURE-TM PASS: TEST_DEV FEAT_CTRL 0x%016x identical at secure_tm=0 and 1",
            feat_tm0,
        )
        self.logger.info(
            "LCC stitch: walked %d states (%s); FEAT_CTRL matched golden at each; "
            "secure_tm off/on and lc_sigint inject proven; "
            "OTP-program retry path exercised %d time(s)",
            len(_LC_CHAIN),
            " -> ".join(lc_state_name(r) for r in _LC_CHAIN),
            self._total_program_retries,
        )
