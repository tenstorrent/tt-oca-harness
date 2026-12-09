# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smu_composition_parameter_test.

Passive parameter and connection inspection of the elaborated wrapper: the
SEP security-disable token as it reaches the SEP eFuse controller,
the SEP OTP pipeline depths on the DTP, the SEP-to-SMC security_disable wire,
and the consumer-side parameters the SMU derives from its build configuration.

The token-carrying compares have two kinds of golden. A specification value:
`doc/integrator/src/smu.adoc` states the SMU default parameters, the DTP
counts the SMC reservation adds to them, the fixed SEP OTP depths and the
extra-STAP port sizing; the SMC port table states the external interrupt
count; the SEP security-disable document states the token width. Or a
plumbing compare: the same parameter read at the wrapper and at the instance
that consumes it, which a mis-wired parameter fails.

The bench binds CFG.SEP_SEC_DISABLE_TOKEN to the SHA-256 of the all-zero
32-byte token in place of the metal digest, and the token the SEP eFuse
controller carries is compared against that digest, computed here. The
packed layout of the build configuration struct is unspecified, so `CFG` is
compared only as a whole between the wrapper and `smu`; each parameter is
proven where an instance consumes it.

`smu_wrapper` replaces one member on the way: its SUPPLEMENTARY_FUSE_EXAMPLE
parameter is set unless the integrator clears it, and CFG.SMC_SUPPLEMENTARY_FUSE
then becomes the example map of `smc_supplementary_fuse_example_pkg`
(doc/integrator/src/smu-smc.adoc, Supplementary Fuse Region: "The reference
`smu_wrapper` and `smc_wrapper` enable the example"). The parameter is
compared with that documented default. The whole-value compare runs between
the configuration the wrapper passes, its `SmuCfg`, and `smu.CFG`; the
wrapper's own `CFG` has to equal `smu.CFG` outside one slice as wide as the
region type, and that slice has to be the region `u_smc` consumes. Both are
plumbing compares between two readings of the design. The compare against a
document value is the word count at the two consumers: "128 words in three
lock regions" (hw/ip/efuse/doc/architecture.adoc, Supplementary Fuse Region).
No document states where the example window starts, so its offset and address
are logged and not graded.
"""

from __future__ import annotations

import hashlib

import cocotb
from cocotb.triggers import ClockCycles

from seq_lib.smu_compose_helpers import (
    CTP_INT_CFG_BITS,
    DTP_NUM_CLK_STOP_REQ,
    DTP_NUM_INT_CT,
    JTAG_NUM_EXTRA_STAPS,
    NUM_INT_TO_SMC,
    SEP_OTP_PL_DEPTH,
    SEP_SEC_DISABLE_TOKEN_WIDTH,
    SMC_OTP_PL_DEPTH,
    XTRIG_NUM_CTP,
    XTRIG_NUM_INT_CT,
    XTRIG_SMC_INT_CT_LANES,
    GenerateScope,
    bit_width,
    hier,
    int_ct_p2p_mask,
    parse_plusarg_int,
    sample,
)
from seq_lib.smu_smc_efuse_shadow_map_readback_test_seq import SUPPLEMENTARY_WORDS
from seq_lib.smu_tb_pins import smu_scope

# The bench stands in for the metal SEP_SEC_DISABLE_TOKEN digest with the
# SHA-256 of the all-zero 32-byte token, so a frontdoor token can match.
BENCH_SEC_DISABLE_DIGEST = int.from_bytes(hashlib.sha256(bytes(32)).digest(), "big")
SEP_EFUSE_CTRL_PATH = "gen_sep.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller"
SMC_PERIPH_PATH = "u_smc.u_smc_peripherals"
SMC_EFUSE_CTRL_PATH = f"{SMC_PERIPH_PATH}.u_smc_efuse_wrapper.u_efuse_interface_controller"
SMC_XBAR_PATH = f"{SMC_PERIPH_PATH}.u_smc_periph_axi_lite_xbar"
# The example supplementary region the reference wrappers enable is 128 words
# (hw/ip/efuse/doc/architecture.adoc, Supplementary Fuse Region). smu-smc.adoc
# states that smu_wrapper enables it unless SUPPLEMENTARY_FUSE_EXAMPLE is 0;
# the literal 1 is this leaf's reading of "enable" for a one-bit parameter.
SUPPLEMENTARY_FUSE_EXAMPLE_DEFAULT = 1


def replaced_slice_offsets(
    outer: int, inner: int, total_bits: int, member: int, member_bits: int
) -> list[int]:
    """Bit offsets at which `inner` carries `member` and equals `outer` everywhere else."""
    mask = (1 << member_bits) - 1
    return [
        lo
        for lo in range(total_bits - member_bits + 1)
        if (inner >> lo) & mask == member and (outer ^ inner) & ~(mask << lo) == 0
    ]


class smu_composition_parameter_seq:
    """Parameter and wire plumbing into the composed subsystems."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.log = test.logger
        self.sb = test.env.scoreboard

    async def run(self) -> None:
        dut = self.dut
        sb = self.sb
        smu = smu_scope(dut)
        wrapper = hier(dut, "u_dut")
        expected_sep = parse_plusarg_int("expected_sep")
        xtrig_mode = parse_plusarg_int("xtrig_int_ct_mode")
        await self.test.cfg.reset_done.wait()
        await ClockCycles(dut.clk_smu_i, 8)

        sb.expect_eq(
            "sep_enabled_o build flag", sample(dut.sep_enabled_o, "sep_enabled_o"), expected_sep
        )

        # SMU-OTPAXI-SEP.S3: DTP SEP OTP depths are the fixed 2'h3.
        for leg in ("RD", "WR"):
            name = f"SEP_OTP_{leg}_PL_DEPTH"
            sb.expect_eq(
                f"u_dtp.{name} fixed depth",
                sample(hier(smu, f"u_dtp.{name}"), f"u_dtp.{name}"),
                SEP_OTP_PL_DEPTH,
                evidence="CHK-SMU-OTPAXI-SEP-S3",
            )

        # SMU-NOSEP.S4, plumbing: the configuration the wrapper passes is the
        # one smu elaborates, and the wrapper's own CFG differs from it in the
        # supplementary fuse region alone, and only when the wrapper replaces
        # that region with the example map.
        cfg_handle = hier(smu, "CFG")
        cfg_raw = sample(cfg_handle, "smu.CFG")
        cfg_bits = bit_width(cfg_handle, "smu.CFG")
        wrapper_cfg = sample(hier(wrapper, "CFG"), "smu_wrapper.CFG")
        example = sample(
            hier(wrapper, "SUPPLEMENTARY_FUSE_EXAMPLE"), "smu_wrapper.SUPPLEMENTARY_FUSE_EXAMPLE"
        )
        region_handle = hier(smu, "u_smc.SUPPLEMENTARY_FUSE")
        region = sample(region_handle, "u_smc.SUPPLEMENTARY_FUSE")
        region_bits = bit_width(region_handle, "u_smc.SUPPLEMENTARY_FUSE")
        sb.expect_eq(
            "smu_wrapper SUPPLEMENTARY_FUSE_EXAMPLE is the documented default",
            example,
            SUPPLEMENTARY_FUSE_EXAMPLE_DEFAULT,
            evidence="CHK-SMU-NOSEP-S4",
        )
        sb.expect_eq(
            "the configuration smu_wrapper passes, SmuCfg, reaches smu unchanged",
            sample(hier(wrapper, "SmuCfg"), "smu_wrapper.SmuCfg"),
            cfg_raw,
            evidence="CHK-SMU-NOSEP-S4",
        )
        # Plumbing between two readings of the design: it fails a wrapper that
        # changes CFG outside the region, or a region that does not reach
        # u_smc. It does not grade the region's value; the word count below does.
        offsets = replaced_slice_offsets(wrapper_cfg, cfg_raw, cfg_bits, region, region_bits)
        sb.expect_eq(
            "wrapper CFG reaches smu unchanged outside the supplementary fuse region, "
            "which is the region u_smc consumes: count of bit offsets that satisfy both",
            len(offsets),
            1,
            evidence="CHK-SMU-NOSEP-S4",
        )
        sb.expect_eq(
            "the SMC peripheral crossbar and eFuse controller hold the example supplementary "
            "region's word count",
            (
                sample(hier(smu, f"{SMC_XBAR_PATH}.SUPPLEMENTARY_FUSE_WORDS"), "xbar words"),
                sample(hier(smu, f"{SMC_EFUSE_CTRL_PATH}.SUPPLEMENTARY_FUSE_WORDS"), "eFuse words"),
            ),
            (SUPPLEMENTARY_WORDS, SUPPLEMENTARY_WORDS),
            evidence="CHK-SMU-NOSEP-S4",
        )
        self.log.info(
            "OBSERVATION SUPPLEMENTARY_FUSE_EXAMPLE=%d region width=%d value=0x%x at CFG bit "
            "offsets %s; wrapper CFG differs from smu.CFG in bits 0x%x; example window, not "
            "graded: crossbar offset 0x%x, eFuse controller address 0x%x",
            example,
            region_bits,
            region,
            offsets,
            wrapper_cfg ^ cfg_raw,
            sample(hier(smu, f"{SMC_XBAR_PATH}.SUPPLEMENTARY_FUSE_BASE"), "xbar base"),
            sample(
                hier(smu, f"{SMC_EFUSE_CTRL_PATH}.SUPPLEMENTARY_REG_MAP_BASE_ADDR"), "eFuse base"
            ),
        )
        self.log.info("OBSERVATION smu.CFG width=%d value=0x%x", cfg_bits, cfg_raw)

        # SMU-NOSEP.S4, consumers: each parameter read where it is consumed is
        # the specified default, plus the SMC reservation where the
        # specification adds one.
        sb.expect_eq(
            "smc_ext_interrupts_i is the SMC external interrupt count wide",
            bit_width(hier(smu, "smc_ext_interrupts_i"), "smc_ext_interrupts_i"),
            NUM_INT_TO_SMC,
            evidence="CHK-SMU-NOSEP-S4",
        )
        sb.expect_eq(
            "u_dtp.XTRIG_NUM_CTP is the default external CTP count",
            sample(hier(smu, "u_dtp.XTRIG_NUM_CTP"), "u_dtp.XTRIG_NUM_CTP"),
            XTRIG_NUM_CTP,
            evidence="CHK-SMU-NOSEP-S4",
        )
        sb.expect_eq(
            "u_dtp.XTRIG_NUM_INT_CT is the exposed count plus the SMC-reserved lanes",
            sample(hier(smu, "u_dtp.XTRIG_NUM_INT_CT"), "u_dtp.XTRIG_NUM_INT_CT"),
            DTP_NUM_INT_CT,
            evidence="CHK-SMU-NOSEP-S4",
        )
        sb.expect_eq(
            "u_dtp.XTRIG_NUM_CLK_STOP_REQ is the exposed count plus the SMC-reserved lane",
            sample(hier(smu, "u_dtp.XTRIG_NUM_CLK_STOP_REQ"), "u_dtp.XTRIG_NUM_CLK_STOP_REQ"),
            DTP_NUM_CLK_STOP_REQ,
            evidence="CHK-SMU-NOSEP-S4",
        )
        dtp_mode = hier(smu, "u_dtp.XTRIG_INT_CT_MODE")
        sb.expect_eq(
            "u_dtp.XTRIG_INT_CT_MODE holds one lane configuration per DTP internal CT",
            bit_width(dtp_mode, "u_dtp.XTRIG_INT_CT_MODE"),
            DTP_NUM_INT_CT * CTP_INT_CFG_BITS,
            evidence="CHK-SMU-NOSEP-S4",
        )
        sb.expect_eq(
            "u_dtp.XTRIG_INT_CT_MODE is the elaborated mode above wire-OR SMC-reserved lanes",
            int_ct_p2p_mask(sample(dtp_mode, "u_dtp.XTRIG_INT_CT_MODE"), DTP_NUM_INT_CT),
            (xtrig_mode & ((1 << XTRIG_NUM_INT_CT) - 1)) << XTRIG_SMC_INT_CT_LANES,
            evidence="CHK-SMU-NOSEP-S4",
        )
        for leg in ("RD", "WR"):
            name = f"SMC_OTP_{leg}_PL_DEPTH"
            sb.expect_eq(
                f"u_dtp.{name} is the default depth",
                sample(hier(smu, f"u_dtp.{name}"), f"u_dtp.{name}"),
                SMC_OTP_PL_DEPTH,
                evidence="CHK-SMU-NOSEP-S4",
            )
        sb.expect_eq(
            "extra STAP port count is the default JTAG_NUM_EXTRA_STAPS",
            bit_width(hier(smu, "jtag_stap_extra_host_tdi_i"), "jtag_stap_extra_host_tdi_i"),
            JTAG_NUM_EXTRA_STAPS,
            evidence="CHK-SMU-NOSEP-S4",
        )

        sec_dis = hier(smu, "sep_security_disable")
        smc_sec_dis = hier(smu, "u_smc.sep_security_disable_i")
        if expected_sep == 1:
            # SMU-SEC-TOKEN.S2: the token is 256 bits at the SEP eFuse
            # controller and is the digest the bench binds in CFG.
            sep_tok = hier(smu, f"{SEP_EFUSE_CTRL_PATH}.SEP_SEC_DISABLE_TOKEN")
            sb.expect_eq(
                "SEP eFuse controller token width",
                bit_width(sep_tok, "sep efuse SEP_SEC_DISABLE_TOKEN"),
                SEP_SEC_DISABLE_TOKEN_WIDTH,
                evidence="CHK-SMU-SEC-TOKEN-S2",
            )
            sb.expect_eq(
                "SEP eFuse controller token is the bench-bound digest of the all-zero token",
                sample(sep_tok, "sep efuse SEP_SEC_DISABLE_TOKEN"),
                BENCH_SEC_DISABLE_DIGEST,
                evidence="CHK-SMU-SEC-TOKEN-S2",
            )
            # SMU-LC-SECDIS.S1: the security_disable net, recorded while no token is written.
            sep_side = hier(smu, f"{SEP_EFUSE_CTRL_PATH}.security_disable_o")
            samples = set()
            for _ in range(16):
                await ClockCycles(dut.clk_smu_i, 1)
                wire = sample(sec_dis, "sep_security_disable")
                samples.add(
                    (
                        wire,
                        sample(smc_sec_dis, "u_smc.sep_security_disable_i"),
                        sample(sep_side, "sep efuse security_disable_o"),
                    )
                )
            self.log.info(
                "OBSERVATION security_disable samples with no token written (wire, smc, sep): %s",
                sorted(samples),
            )
        else:
            sb.expect_eq(
                "SEP=0 ties security_disable into SMC low",
                (
                    sample(sec_dis, "sep_security_disable"),
                    sample(smc_sec_dis, "u_smc.sep_security_disable_i"),
                ),
                (0, 0),
            )
            sb.expect_true(
                "SEP=0 build elaborates gen_no_sep, not gen_sep",
                GenerateScope(smu, "gen_no_sep").exists()
                and not GenerateScope(smu, "gen_sep").exists(),
            )
