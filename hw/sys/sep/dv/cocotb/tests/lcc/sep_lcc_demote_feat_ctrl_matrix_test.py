# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""FEAT_CTRL and the inbound filter follow the golden for fifteen LC x DEMOTE_1/2 x DIS cells.

RAND-REP. The test walks TEST_DEV and PROD at DIS=0 through the
(0,0)/(1,0)/(0,1)/(1,1) demote cells, then three PROD compose cells with both
demotes set, which close ``sep_debug`` alone (Case 3 closes, Case 2 stays open),
then ``sep_fuse_dbg`` alone and ``sep_fuse_dbg`` with ``smc_fuse_dbg`` (both cases
stay open), then the four demote cells at PROD with a seed-extended pinned DIS
pair. ``feat_ctrl`` is checked against the spec-derived golden. ``CTRL-LCC-CELLS`` counts the distinct
cells whose graded compares all passed and fails a leaf that did not grade these
fifteen cells. ``CTRL-LCC-SEC-DIS`` requires SEC_DIS 0 before each cell: with it
set, ``feat_ctrl`` is all ones in every cell. One live inbound filter probe per
cell follows ``sep_debug`` (DECERR when 0, OKAY when 1); that rule is the
specification contract recorded in ``seq_lib/sep_lcc_inbound_filter_gating_seq.py``
(``lifecycle_controller.adoc``, ``fabric.adoc`` sep-traffic-filter-decode,
``hw/ip/axi_filter/doc/index.adoc`` axi-traffic-filter-blocked).

``CHK-DBG-DISABLE`` reads each ``dbg_disable_<name>_o`` field by name: a field is
1 exactly when the access case of its path does not hold for the same FEAT_CTRL
(polarity: ``doc/integrator/src/smu-sep.adoc``, ``dbg_disable_o``, 1 = path
disabled; paths: ``hw/sys/dtp/doc/jtag.adoc``, Debug Disable; cases:
``lifecycle_controller.adoc``, Debug and Test Port Path Gating).

``CHK-CSRNG-LC-DBG-EN`` reads the CSRNG ``lc_hw_debug_en_i`` input at the DRBG
instance (``csrng_lc_hw_debug_en_o``): it is ``On`` when Case 3 is open for the
FEAT_CTRL golden of the cell and ``Off`` when it is closed; any other value, X
included, fails (``lifecycle_controller.adoc``, Debug and Test Port Path Gating).

``CHK-FUSE-DFT-DIS`` requires a fuse DFT port to read 0 (path open) when Case 3 AND
SEP_FUSE_DBG (``sep_fuse_dft_disable_o``) or Case 2 AND SMC_FUSE_DBG
(``smc_fuse_dft_disable_o``) holds for the FEAT_CTRL of the cell, and 1 (path
disabled) otherwise (composition: ``lifecycle_controller.adoc``, DTP path feature
gates; level: ``doc/integrator/src/smu-sep.adoc:322-325``, "1 (disabled)"). The
walk reaches both levels (TEST_DEV with DIS 0 is open, PROD undemoted with DIS 0
is closed); ``CTRL-FUSE-DFT-CLASSES`` fails a leaf that does not. The two ports have
different goldens in the ``sep_debug`` cell (Case 3 closed, Case 2 open) and in the
``sep_fuse_dbg`` cell, so a port with the case or the fuse bit of the other port fails.

``sep_efuse_lcc_lc_state_stitch_test`` covers the end-to-end LC -> FEAT_CTRL
path. This test covers the demote cells of TEST_DEV at DIS=0 and of PROD at DIS=0
and at the pinned DIS pair; ``sep_lcc_feat_ctrl_state_matrix_rand_test`` (pin
``test_dev_b``) grades TEST_DEV with non-zero DIS vectors.
Real fuse sense. DEMOTE is write-once-set; resense returns the CSRs to 0.
After the walks, one seed-selected group is locked: a later demote
write is ignored until rst_ni. That blocked write also sets one ``rsvd`` marker
bit (write-one-to-set with no write enable, ``sep_lifecycle_ctrl.rdl``
DEMOTE_1/2), drawn with ``SepSeededRng``. ``CTRL-DEMOTE-LOCK-SET`` requires the
lock write to read back ``demote`` 0 and ``lock`` 1; ``CTRL-DEMOTE-LOCK-WR-REACH``
requires the marker bit in the readback of the blocked write, so the write is
proven to reach the register; ``CHK-DEMOTE-LOCK`` requires ``demote`` 0 and
``lock`` 1 in that readback. ``INFO-LCC-WR-RESP`` logs its response, which no document states.

FCOV: each cell runs once, inside the graded window. The sampler holds the
legal ``sep_dtp_gating_ladder_cg`` ``x_path_case`` and ``x_prod_demote_case3``
cells of the cell's FEAT_CTRL read as pending, and samples them only on the
rise of the pass label ``dem_pass``, which the leaf writes after every check
of that cell passed. The window closes after the cell, or on its first FAIL,
which drops the pending cells. Resense, OTP programming and demote writes stay
outside it.
"""

from __future__ import annotations

import copy

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_efuse_image import LC_WORD_IDX, SepEfuseImage
from env.sep_efuse_plan import shadow_addr
from env.sep_efuse_test_lib import SepEfuseFd
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_demote_pass
from env.sep_lcc_golden import (
    CHIPLET_DBG_BIT,
    DBG_DISABLE_FIELDS,
    DBG_DISABLE_UNCLAIMED,
    LC_PROD,
    LC_TEST_DEV,
    SEP_DBG_BIT,
    SEP_FUSE_DBG_BIT,
    SIP_DBG_BIT,
    SMC_FUSE_DBG_BIT,
    dbg_disable_expected,
    dbg_disable_sample,
    feat_ctrl_expected,
    fuse_dft_disable_expected,
    lc_hw_debug_en_expected,
    lc_state_name,
)
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_LIFECYCLE_CTRL
from seq_lib.sep_efuse_otp_program_seq import sep_efuse_otp_program_seq
from seq_lib.sep_lcc_demote_matrix_seq import SepLccDemoteMatrixCfg
from seq_lib.sep_lcc_inbound_filter_gating_seq import (
    DEMOTE_BIT,
    DEMOTE_LOCK_BIT,
    RESP_DECERR,
    SepExtAxiProbeSeq,
    SepLccDemoteSeq,
    SepLccFeatCtrlCheckSeq,
)
from seq_lib.sep_lcc_stitch_check_seq import LC_STATE_SHADOW

TEST = "sep_lcc_demote_feat_ctrl_matrix_test"
_MAX_SENSE_CYCLES = 20_000
_LC_STATE_BIT_BASE = LC_WORD_IDX * 32
# PROD (4'b0001) is TEST_DEV (4'b0000) plus bit 0 of the LC_STATE field
# (hw/sys/sep/doc/lifecycle_controller.adoc:366, :374).
_LC_PROD_BIT = _LC_STATE_BIT_BASE + LC_PROD.bit_length() - 1
# AMBA AXI RRESP OKAY (IHI 0022); no generated enum carries it.
RESP_OKAY = 0
DEMOTE_ADDR = {1: SEP_LIFECYCLE_CTRL.addr("DEMOTE_1"), 2: SEP_LIFECYCLE_CTRL.addr("DEMOTE_2")}
# rsvd bits a 32-bit DEMOTE write can carry as a marker.
_MARK_BITS = tuple(
    b for b in range(32) if (SEP_LIFECYCLE_CTRL.field_mask("DEMOTE_1", "rsvd") >> b) & 1
)
# Salt of the marker-bit stream; SepLccDemoteMatrixCfg draws nothing from it.
_MARK_SALT = 0x4D41_524B_4C4F_434B
_FUSE_DFT_PORTS = ("sep_fuse_dft_disable", "smc_fuse_dft_disable")


def _dbg_disable_word(bits: dict[str, int]) -> int:
    """Pack named dbg_disable bits into one word, DBG_DISABLE_FIELDS order MSB first."""
    n = len(DBG_DISABLE_FIELDS)
    word = 0
    for i, name in enumerate(DBG_DISABLE_FIELDS):
        if name in bits:
            word |= (bits[name] & 1) << (n - 1 - i)
    return word


@pyuvm.test()
class sep_lcc_demote_feat_ctrl_matrix_test(sep_base_test):
    """Every walked demote cell matches the feat_ctrl golden and gates one live filter probe."""

    required_evidence = ("CHK-CSRNG-LC-DBG-EN",)

    def _check_dbg_disable(self, feat_ctrl: int, tag: str) -> None:
        """dbg_disable against the DTP gating ladder, for this same FEAT_CTRL.

        The eleven debug-disable outputs are the consumer side of feature
        control: FEAT_CTRL says which debug scopes are open, dbg_disable is what
        the DTP, JTAG and SMU paths are actually gated on. The two OTP
        JTAG2AXIL bits are tied to zero, so they cannot distinguish a correct
        gating formula from a broken one. The walk checks the rest against
        the same FEAT_CTRL the cell above just checked, so the two are one
        consistent claim rather than two independent guesses. A field is 1
        (path disabled, ``smu-sep.adoc`` ``dbg_disable_o``) exactly when the
        case of its path does not hold.
        """
        sampled = dbg_disable_sample(cocotb.top)
        want = dbg_disable_expected(feat_ctrl)
        got = {name: sampled[name] for name in want}
        got_w = _dbg_disable_word(got)
        want_w = _dbg_disable_word(want)
        width = len(DBG_DISABLE_FIELDS)
        wrong = [name for name in want if got[name] != want[name]]
        assert got_w == want_w, (
            f"CHK-DBG-DISABLE FAIL: {tag} dbg_disable=0b{got_w:0{width}b} "
            f"!= golden 0b{want_w:0{width}b} (wrong: {', '.join(wrong)}) for "
            f"FEAT_CTRL=0x{feat_ctrl:016x} "
            f"(sep_dbg={(feat_ctrl >> SEP_DBG_BIT) & 1} "
            f"chiplet_dbg={(feat_ctrl >> CHIPLET_DBG_BIT) & 1} "
            f"sip_dbg={(feat_ctrl >> SIP_DBG_BIT) & 1})"
        )
        if DBG_DISABLE_UNCLAIMED:
            self.logger.info(
                "CHK-DBG-DISABLE PASS: %s dbg_disable=0b%s == golden, %d of %d bits "
                "(unclaimed: %s)",
                tag,
                format(got_w, f"0{width}b"),
                len(want),
                width,
                ", ".join(DBG_DISABLE_UNCLAIMED),
            )
        else:
            self.logger.info(
                "CHK-DBG-DISABLE PASS: %s dbg_disable=0b%s == golden, all %d bits",
                tag,
                format(got_w, f"0{width}b"),
                width,
            )

    def _check_csrng_dbg_en(self, feat: int, tag: str) -> None:
        """CHK-CSRNG-LC-DBG-EN: the CSRNG debug enable against Case 3 of the golden ``feat``."""
        got = str(cocotb.top.csrng_lc_hw_debug_en_o.value)
        want = lc_hw_debug_en_expected(feat)
        fields = f"{tag} csrng_lc_hw_debug_en=0b{got} golden=0b{want} feat=0x{feat:016x}"
        assert got == want, f"CHK-CSRNG-LC-DBG-EN FAIL: {fields}"
        self.logger.info("CHK-CSRNG-LC-DBG-EN PASS: %s", fields)

    def _check_fuse_dft_disable(self, feat_ctrl: int, tag: str) -> None:
        """DFT-inserted fuse-path disables for this same FEAT_CTRL.

        The ports have no CSR mirror. ``fuse_dft_disable_expected`` gives 0 (open)
        exactly when Case 3 AND sep_fuse_dbg (Case 2 AND smc_fuse_dbg) holds, and
        1 (disabled) otherwise.
        """
        got = {
            name: self.rd_known(getattr(cocotb.top, f"{name}_o")) & 1 for name in _FUSE_DFT_PORTS
        }
        want = fuse_dft_disable_expected(feat_ctrl)
        for name in _FUSE_DFT_PORTS:
            fields = (
                f"{tag} port={name} got={got[name]} exp={want[name]} "
                f"class={'closed' if want[name] else 'open'} "
                f"(sep_fuse_dbg={(feat_ctrl >> SEP_FUSE_DBG_BIT) & 1} "
                f"smc_fuse_dbg={(feat_ctrl >> SMC_FUSE_DBG_BIT) & 1} "
                f"sep_dbg={(feat_ctrl >> SEP_DBG_BIT) & 1} "
                f"chiplet_dbg={(feat_ctrl >> CHIPLET_DBG_BIT) & 1} "
                f"sip_dbg={(feat_ctrl >> SIP_DBG_BIT) & 1})"
            )
            assert got[name] == want[name], (
                f"CHK-FUSE-DFT-DIS FAIL: {fields} FEAT_CTRL=0x{feat_ctrl:016x}"
            )
            self._dft_levels[name].add(got[name])
            self.logger.info("CHK-FUSE-DFT-DIS PASS: %s", fields)

    async def _check_cell(
        self,
        image: SepEfuseImage,
        *,
        demote_1: int,
        demote_2: int,
        tag: str,
    ) -> None:
        # SEC_DIS forces FEAT_CTRL to all-ones, so feeding the probe into the
        # golden would make a stuck-at-1 probe agree with a stuck-at-1 DUT at
        # every cell in the matrix -- the whole walk would pass with the decode
        # bypassed. This test presents no SEC_DIS token, so the value is known
        # in advance: assert it and pass the literal.
        sec_dis = self.rd_known(cocotb.top.lcc_security_disable_probe_o) & 0x1
        assert sec_dis == 0, (
            f"CTRL-MISSING LCC-SEC-DIS: {tag}: SEC_DIS is asserted but this test never "
            "presents a token; with it set, FEAT_CTRL is all-ones regardless of LC state, "
            "the DIS vectors and both DEMOTE bits, so every cell below would be vacuous"
        )
        self.logger.info("CTRL-LCC-SEC-DIS: %s sec_dis=%d", tag, sec_dis)
        feat = feat_ctrl_expected(
            image.lc_raw(),
            image.field_int("SIP_DIS"),
            image.field_int("SYS_DIS"),
            demote_1=demote_1,
            demote_2=demote_2,
            sec_dis=0,
        )
        # The owned bins hold the cells of the FEAT_CTRL read as pending; the
        # pass label releases them only after every check of this cell passed.
        # A FAIL raises before the label, and the finally clause closes the
        # window, which drops the pending cells.
        set_demote_pass(False, self.logger)
        open_graded_window(TEST, self.logger)
        try:
            ctl, probe_resp = await self._graded_cell(feat, tag)
            set_demote_pass(True, self.logger)
            await ClockCycles(cocotb.top.clk_i, 2)
            set_demote_pass(False, self.logger)
        finally:
            close_graded_window(self.logger)
        self._graded_tags.add(tag)
        self.logger.info(
            "CHK-FEAT-CTRL PASS: %s FEAT_CTRL=0x%016x sep_debug=%d",
            tag,
            ctl.feat_ctrl,
            ctl.sep_debug,
        )
        self.logger.info(
            "CHK-LIVE-GATE PASS: %s ext %s (sep_debug=%d)",
            tag,
            {RESP_OKAY: "OKAY", RESP_DECERR: "DECERR"}[probe_resp],
            ctl.sep_debug,
        )

    async def _graded_cell(self, feat: int, tag: str) -> tuple[SepLccFeatCtrlCheckSeq, int]:
        """FEAT_CTRL read, live filter probe, dbg_disable, CSRNG debug enable, fuse-path disables.

        Returns the FEAT_CTRL read and the response code of the live probe.
        """
        ctl = SepLccFeatCtrlCheckSeq(feat)
        mark = self.sb_mark()
        await self.start_seq(ctl)
        assert ctl.feat_ctrl == feat, (
            f"CHK-FEAT-CTRL FAIL: {tag} FEAT_CTRL=0x{ctl.feat_ctrl:016x} != golden 0x{feat:016x}"
        )
        self.assert_sb_judged(mark, f"CHK-FEAT-CTRL {tag}")
        assert ctl.sep_debug == (feat & 1), (
            f"CHK-FEAT-CTRL FAIL: {tag} sep_debug={ctl.sep_debug} != FEAT_CTRL[0] of 0x{feat:016x}"
        )
        probe = SepExtAxiProbeSeq(LC_STATE_SHADOW)
        await self.start_ext_seq(probe)
        want = RESP_OKAY if ctl.sep_debug else RESP_DECERR
        assert probe.resp_code == want, (
            f"CHK-LIVE-GATE FAIL: {tag} ext probe resp={probe.resp_code}, expected {want} "
            f"(sep_debug={ctl.sep_debug})"
        )
        self._check_dbg_disable(ctl.feat_ctrl, tag)
        self._check_csrng_dbg_en(feat, tag)
        self._check_fuse_dft_disable(ctl.feat_ctrl, tag)
        return ctl, probe.resp_code

    async def _set_demote(self, group: int, tag: str) -> None:
        """Write ``demote`` to DEMOTE_<group>; CTRL-DEMOTE-RB requires the readback to show it.

        A cell whose golden is the same with and without the demote (TEST_DEV
        at DIS 0) is then still shown to run with the demote set.
        """
        seq = SepLccDemoteSeq(group=group)
        await self.start_seq(seq)
        line = f"{tag} group={group} demote={int(bool(seq.demote))} lock={int(seq.lock)}"
        if not seq.demote or seq.lock:
            self.logger.error("CTRL-DEMOTE-RB FAIL (control not met): %s", line)
            raise AssertionError(f"CTRL-DEMOTE-RB control not met: {line}")
        self.logger.info("CTRL-DEMOTE-RB: %s", line)

    async def _require_demotes_clear(self, tag: str) -> None:
        """CTRL-DEMOTE-CLEAR: DEMOTE_1 and DEMOTE_2 read ``demote`` 0 and ``lock`` 0.

        An undemoted cell after a resense then runs with both demotes clear,
        also where its golden equals the demoted golden (TEST_DEV at DIS 0).
        """
        fd = SepEfuseFd(self)
        got = {g: await fd.rd(DEMOTE_ADDR[g]) for g in (1, 2)}
        line = f"{tag} " + " ".join(f"demote_{g}=0x{v:08x}" for g, v in got.items())
        if any(v & (DEMOTE_BIT | DEMOTE_LOCK_BIT) for v in got.values()):
            self.logger.error("CTRL-DEMOTE-CLEAR FAIL (control not met): %s", line)
            raise AssertionError(f"CTRL-DEMOTE-CLEAR control not met: {line}")
        self.logger.info("CTRL-DEMOTE-CLEAR: %s", line)

    async def _walk_demotes(self, image: SepEfuseImage, *, dis_tag: str) -> None:
        lc = lc_state_name(image.lc_raw())
        await self._require_demotes_clear(f"{lc}/{dis_tag}/d00")
        await self._check_cell(image, demote_1=0, demote_2=0, tag=f"{lc}/{dis_tag}/d00")
        await self._set_demote(1, f"{lc}/{dis_tag}/d10")
        await self._check_cell(image, demote_1=1, demote_2=0, tag=f"{lc}/{dis_tag}/d10")
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._require_demotes_clear(f"{lc}/{dis_tag}/d00b")
        await self._check_cell(image, demote_1=0, demote_2=0, tag=f"{lc}/{dis_tag}/d00b")
        await self._set_demote(2, f"{lc}/{dis_tag}/d01")
        await self._check_cell(image, demote_1=0, demote_2=1, tag=f"{lc}/{dis_tag}/d01")
        await self._set_demote(1, f"{lc}/{dis_tag}/d11")
        await self._check_cell(image, demote_1=1, demote_2=1, tag=f"{lc}/{dis_tag}/d11")

    def _require_all_cells_graded(self, want: int) -> None:
        """CTRL-LCC-CELLS: ``want`` distinct cells passed every graded compare.

        ``d00b`` repeats the ``d00`` cell after the resense inside a walk, so it
        is not counted.
        """
        cells = sorted(t for t in self._graded_tags if not t.endswith("/d00b"))
        if len(cells) != want:
            line = f"LCC-CELLS: graded {len(cells)} of {want} demote cells: {', '.join(cells)}"
            self.logger.error("CTRL-MISSING %s", line)
            raise AssertionError(f"CTRL-MISSING {line}")
        self.logger.info(
            "CTRL-LCC-CELLS seen: graded %d/%d demote cells: %s",
            len(cells),
            want,
            ", ".join(cells),
        )

    async def _program_dis_bits(self, image: SepEfuseImage, sip_mask: int, sys_mask: int) -> None:
        """W1S each mask into the matching SIP_DIS / SYS_DIS word of this image."""
        for name, mask in (("SIP_DIS", sip_mask), ("SYS_DIS", sys_mask)):
            fld = SepEfuseImage.field(name)
            for word_i in range(fld.n_words):
                word = (mask >> (32 * word_i)) & 0xFFFF_FFFF
                cur = image.words[fld.word + word_i]
                new_bits = word & ~cur
                bit = 0
                while new_bits:
                    if new_bits & 1:
                        await self.start_seq(
                            sep_efuse_otp_program_seq(fld.word * 32 + word_i * 32 + bit)
                        )
                        image.words[fld.word + word_i] |= 1 << bit
                    new_bits >>= 1
                    bit += 1

    async def _close_sip_dis_shadow(self, image: SepEfuseImage, sip_dis: int) -> SepEfuseImage:
        """Set ``sip_dis`` in the SIP_DIS shadow register; return the image of that shadow.

        ``image`` stays the staged one: the next resense clears each bit that the
        OTP does not hold.
        """
        await SepEfuseFd(self).wr64(shadow_addr("SIP_DIS"), sip_dis)
        shadow = copy.deepcopy(image)
        shadow.set_int("SIP_DIS", image.field_int("SIP_DIS") | sip_dis)
        return shadow

    async def _check_lock(self, image: SepEfuseImage, *, group: int) -> None:
        """Lock DEMOTE_{group} at 0, reject a later set, then rst_ni releases it."""
        lc = lc_state_name(image.lc_raw())
        tag = f"{lc}/lock_g{group}"

        await self._set_demote(group, f"{tag}/unlocked")
        d1 = 1 if group == 1 else 0
        d2 = 1 if group == 2 else 0
        await self._check_cell(image, demote_1=d1, demote_2=d2, tag=f"{tag}/unlocked")

        await self.resense(max_cycles=_MAX_SENSE_CYCLES)

        locked = SepLccDemoteSeq(group=group, value=DEMOTE_LOCK_BIT)
        await self.start_seq(locked)
        lock_set = f"{tag} demote={int(locked.demote)} lock={int(locked.lock)}"
        assert locked.demote == 0 and locked.lock == 1, (
            f"CTRL-DEMOTE-LOCK-SET FAIL: {lock_set} (expected demote=0 lock=1)"
        )
        self.logger.info("CTRL-DEMOTE-LOCK-SET: %s", lock_set)

        mark = SepSeededRng(self.random_seed() ^ _MARK_SALT).choice(_MARK_BITS)
        fd = SepEfuseFd(self)
        wdata = DEMOTE_BIT | (1 << mark)
        resp = await fd.wr_graded_by_readback(DEMOTE_ADDR[group], wdata)
        self.logger.info(
            "INFO-LCC-WR-RESP reg=DEMOTE_%d op=set_demote wdata=0x%08x resp=%d",
            group,
            wdata,
            resp,
        )
        got = await fd.rd(DEMOTE_ADDR[group])
        demote, lock, marked = got & DEMOTE_BIT, int(bool(got & DEMOTE_LOCK_BIT)), (got >> mark) & 1
        lock_fields = (
            f"{tag} demote={int(bool(demote))} lock={lock} mark_bit={mark} mark={marked} "
            f"readback=0x{got:08x}"
        )
        assert marked == 1, (
            f"CTRL-DEMOTE-LOCK-WR-REACH FAIL: {lock_fields} (expected mark=1: the blocked "
            "write did not reach DEMOTE)"
        )
        self.logger.info("CTRL-DEMOTE-LOCK-WR-REACH: %s", lock_fields)
        assert demote == 0 and lock == 1, (
            f"CHK-DEMOTE-LOCK FAIL: {lock_fields} (expected demote=0 lock=1)"
        )
        await self._check_cell(image, demote_1=0, demote_2=0, tag=f"{tag}/held")
        self.logger.info(
            "CHK-DEMOTE-LOCK PASS: %s; feat_ctrl stayed undemoted",
            lock_fields,
        )

        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        released = SepLccDemoteSeq(group=group, value=DEMOTE_BIT)
        await self.start_seq(released)
        reset_fields = f"{tag} demote={int(released.demote)} lock={int(released.lock)}"
        assert released.demote == 1 and released.lock == 0, (
            f"CHK-DEMOTE-LOCK-RESET FAIL: {reset_fields} after rst_ni (expected demote=1 lock=0)"
        )
        await self._check_cell(image, demote_1=d1, demote_2=d2, tag=f"{tag}/released")
        self.logger.info(
            "CHK-DEMOTE-LOCK-RESET PASS: %s: rst_ni released the lock and a later demote "
            "write landed",
            reset_fields,
        )

    async def run_scenario(self) -> None:
        cfg = SepLccDemoteMatrixCfg(self.random_seed())
        # Tags of the cells whose graded compares all passed.
        self._graded_tags: set[str] = set()
        # Levels that the graded cells of each port read.
        self._dft_levels: dict[str, set[int]] = {name: set() for name in _FUSE_DFT_PORTS}
        self.logger.info("lcc demote matrix: %s", cfg.summary())

        sip0, sys0 = cfg.dis_zero
        # t=0 OTP load is staged by cocotb/dv_sim_prestage.py with DIS=0 / TEST_DEV.
        image = self.select_efuse_image(
            lc_raw=LC_TEST_DEV, fixed={"SIP_DIS": sip0, "SYS_DIS": sys0}
        )
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)

        await self._walk_demotes(image, dis_tag="dis0")

        await self.start_seq(sep_efuse_otp_program_seq(_LC_PROD_BIT))
        image.set_lc_state(LC_PROD)
        self.write_efuse_image(image)
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._walk_demotes(image, dis_tag="dis0")

        # The walk ends with both demotes set. Closing sep_debug closes Case 3
        # and leaves Case 2 and both fuse-dbg bits open.
        shadow = await self._close_sip_dis_shadow(image, cfg.dis_sep_dbg[0])
        await self._check_cell(shadow, demote_1=1, demote_2=1, tag="PROD/dis_sep_dbg/d11")

        # Close sep_fuse_dbg, then also smc_fuse_dbg, while Case 2 and Case 3
        # stay open (PROD + both demotes, sep_debug still 1). A golden that
        # ignored those bits would still pass every DIS=0 cell.
        await self._program_dis_bits(image, *cfg.dis_sep_fuse)
        self.write_efuse_image(image)
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._set_demote(2, "PROD/dis_sep_fuse/d11")
        await self._set_demote(1, "PROD/dis_sep_fuse/d11")
        await self._check_cell(image, demote_1=1, demote_2=1, tag="PROD/dis_sep_fuse/d11")
        shadow = await self._close_sip_dis_shadow(image, cfg.dis_fuse_dbg[0])
        await self._check_cell(shadow, demote_1=1, demote_2=1, tag="PROD/dis_fuse_dbg/d11")

        sip1, sys1 = cfg.dis_pinned
        # W1S the remaining pinned DIS bits (sep_fuse_dbg is already burned).
        await self._program_dis_bits(image, sip1, sys1)
        self.write_efuse_image(image)
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._walk_demotes(image, dis_tag="dis_pinned")

        # TEST_DEV cannot be restored (OTP W1S). The zero-DIS TEST_DEV walk
        # already ran; the compose cells and the pinned DIS walk are at PROD.
        self._require_all_cells_graded(cfg.n_cells())

        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._check_lock(image, group=cfg.lock_group)

        missing = [
            f"{name}:{'closed' if level else 'open'}"
            for name, levels in self._dft_levels.items()
            for level in (0, 1)
            if level not in levels
        ]
        assert not missing, (
            f"CTRL-MISSING FUSE-DFT-CLASSES: the walk graded no cell of {', '.join(missing)}"
        )
        self.logger.info(
            "CTRL-FUSE-DFT-CLASSES PASS: the walk graded an open and a closed cell of %s",
            ", ".join(_FUSE_DFT_PORTS),
        )
