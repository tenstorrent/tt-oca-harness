# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""IC_RESET overrides under the debug levels that one lifecycle image closes.

Spec: doc/integrator/src/smu-composition.adoc ("Lifecycle gate of the overrides" and the port
tables of the SMC, SEP and external slices), hw/sys/sep/doc/lifecycle_controller.adoc ("DTP
access cases", "DTP path feature gates") and doc/programmer/src/dtp-programming.adoc ("IC_RESET
Overrides", "Gated Ports").

The eFuse shadow image named by ``+sep_shadow_reg_preload`` sets the levels. Its LC_STATE, SIP_DIS
and SYS_DIS words give the expected level of ``stap_smc`` (Case 2) and ``stap_sep`` (Case 3). An
override acts only while its level is open:

* ``stap_smc``: the 64 subsystem overrides of the SMC slice, and the external slice with the
  ``JTAG_IC_RESET_EXT_GATE`` value of ``smu_pkg::DefaultCfg``.
* ``stap_sep``: each port of the SEP slice.
* no level: the SMC cool and cold overrides.

S1, posture: the feature-control word and the two levels equal those of the image, with the SMC
primary reset released. Each level is also closed during a primary reset, so the later steps say
nothing about the image without this one.
S2, gated ports: two directed patterns, then seeded ones, over the subsystem, external and SEP
ports. After each, the slices at the DTP outputs, the subsystem reset outputs, the SEP main reset
and the IC_RESET readback are compared. No software writes the SMC reset unit, so a subsystem reset
with no acting override keeps the reset value of its register.
S3, ungated ports: the cool and then the cold override each assert the SMC primary reset.

The fuse and warm overrides stay off: ``smu_ic_reset_smc_multi_domain_test`` grades their gate.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

from seq_lib.smu_addr_map import c_header_u32
from seq_lib.smu_jtag_helpers import (
    SMU_IC_RESET_DEFAULT,
    SMU_IC_RESET_EXT_PORT,
    SMU_IC_RESET_NUM_PORTS,
    SMU_IC_RESET_NUM_SEP_PORTS,
    SMU_IC_RESET_SMC_COLD_PORT,
    SMU_IC_RESET_SMC_COOL_PORT,
    SMU_IC_RESET_SMC_FUSE_PORT,
    SMU_IC_RESET_SMC_SS_COLD0_PORT,
    SMU_IC_RESET_SMC_SS_WARM0_PORT,
    ic_reset_slices,
    make_smu_jtag_tap,
    pack_ic_reset_ports,
    read_ic_reset_tdr,
)
from seq_lib.smu_lc_disable_vector_matrix_test_seq import (
    SIP_DIS_ADDR,
    SYS_DIS_ADDR,
    case_open,
    preload_words,
    profile_word,
    vector64,
)
from seq_lib.smu_lifecycle_table import lc_raw_from_shadow_preload, lc_state_name

_RESET_UNIT_H = Path(__file__).resolve().parents[6] / "hw/sys/smc/regs/gen/c/blocks/reset_unit.h"
SS_COLD_RESET_VALUE = c_header_u32(
    _RESET_UNIT_H, "RESET_UNIT__SS_COLD_RESET_N__RESET_N_N0_SCAN_reset"
)
SS_WARM_RESET_VALUE = c_header_u32(
    _RESET_UNIT_H, "RESET_UNIT__SS_WARM_RESET_N__RESET_N_N0_SCAN_reset"
)

# lifecycle_controller.adoc, "DTP path feature gates": the access case of each level.
STAP_SMC_CASE = 2
STAP_SEP_CASE = 3

CHK_POSTURE = "CHK-ICGATE-POSTURE"
CHK_SS = "CHK-ICGATE-SS"
CHK_EXT = "CHK-ICGATE-EXT"
CHK_SEP = "CHK-ICGATE-SEP"
CHK_READBACK = "CHK-ICGATE-READBACK"
CHK_UNGATED = "CHK-ICGATE-UNGATED"

SS_COUNT = 32
SS_MASK = (1 << SS_COUNT) - 1

# A port mask has one bit per IC_RESET port, at the port index.
ALL_PORTS = (1 << SMU_IC_RESET_NUM_PORTS) - 1
SS_PORTS = (SS_MASK << SMU_IC_RESET_SMC_SS_COLD0_PORT) | (SS_MASK << SMU_IC_RESET_SMC_SS_WARM0_PORT)
EXT_PORTS = 1 << SMU_IC_RESET_EXT_PORT
SEP_LSB_PORT = SMU_IC_RESET_EXT_PORT + 1
SEP_PORTS = ((1 << SMU_IC_RESET_NUM_SEP_PORTS) - 1) << SEP_LSB_PORT
GATED_PORTS = SS_PORTS | EXT_PORTS | SEP_PORTS

RANDOM_PATTERNS = 4

# An override reaches each compared pin with no clock edge. The settle is a bench margin.
SETTLE_CYCLES = 16
# No document gives the latency from an override to the primary reset. This bound is the one that
# smu_boot_stall_vs_ic_reset_priority_test uses for the same path.
RESET_ASSERT_BOUND_CYCLES = 256
RESET_RELEASE_BOUND_CYCLES = 60_000
SENSE_DONE_BOUND_CYCLES = 60_000


@dataclass(frozen=True)
class Pattern:
    """One IC_RESET image: the ports with an override requested, and each reset_control bit."""

    name: str
    requested: int
    control: int

    def word(self, *, is_staged: bool = False) -> int:
        """The TDR image. A staged image carries the control bits with each override off."""
        requested = 0 if is_staged else self.requested
        ports = range(SMU_IC_RESET_NUM_PORTS)
        return pack_ic_reset_ports(
            port_enable={port: 1 - ((requested >> port) & 1) for port in ports},
            port_control={port: (self.control >> port) & 1 for port in ports},
        )


def smc_half(port_mask: int) -> int:
    """The SMC slice bits of a port mask: bit 0 is the fuse port."""
    return port_mask >> SMU_IC_RESET_SMC_FUSE_PORT


def sep_half(port_mask: int) -> int:
    """The SEP slice bits of a port mask: bit 0 is the port nearest the external slice."""
    return (port_mask & SEP_PORTS) >> SEP_LSB_PORT


def ss_bits(port_mask: int, first_port: int) -> int:
    """The 32 subsystem bits of a port mask that start at ``first_port``."""
    return (port_mask >> first_port) & SS_MASK


def mux(functional: int, acting: int, control: int) -> int:
    """Each reset bit: its control where an override acts, its functional value elsewhere."""
    return (functional & ~acting) | (control & acting)


def as_hex(*fields: int) -> tuple[str, ...]:
    """The fields of one compare in hexadecimal, so a log line shows the bits."""
    return tuple(f"0x{field:x}" for field in fields)


class smu_ic_reset_gate_test_seq:
    """The IC_RESET override gate with the levels of one lifecycle image."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.sb = test.env.scoreboard
        self.jtag = make_smu_jtag_tap(self.dut, test.cfg.jtag_period_ns)
        self.log = test.logger

        preload = str(cocotb.plusargs.get("sep_shadow_reg_preload", ""))
        assert preload, "+sep_shadow_reg_preload is required: it names the lifecycle image"
        self.image = Path(preload).name
        words = preload_words(preload)
        self.feature_word = profile_word(
            lc_state_name(lc_raw_from_shadow_preload(preload)),
            vector64(words, SIP_DIS_ADDR),
            vector64(words, SYS_DIS_ADDR),
        )
        self.is_stap_smc_closed = not case_open(self.feature_word, STAP_SMC_CASE)
        self.is_stap_sep_closed = not case_open(self.feature_word, STAP_SEP_CASE)
        assert self.is_stap_sep_closed, f"{self.image} closes no level that gates an override"

        self.open_ports = 0 if self.is_stap_smc_closed else SS_PORTS | EXT_PORTS

    def _read_pin(self, name: str) -> int:
        return self.test.read_int(getattr(self.dut, name), name)

    def _expect(self, check_id: str, what: str, observed: tuple, expected: tuple) -> None:
        self.sb.expect_eq(f"{check_id} {what}", observed, expected, evidence=check_id)

    async def _poll_pin(self, name: str, level: int, bound_cycles: int) -> int:
        """Wait until a pin reads ``level`` or the bound ends. Return the clk_smu_i cycles used."""
        for cycle in range(bound_cycles):
            if self._read_pin(name) == level:
                return cycle
            await RisingEdge(self.dut.clk_smu_i)
        return bound_cycles

    async def _wait_pin(self, name: str, level: int, bound_cycles: int) -> None:
        """Wait until a pin reads ``level``. Fail at the bound."""
        await self._poll_pin(name, level, bound_cycles)
        if self._read_pin(name) != level:
            raise AssertionError(
                f"TIMEOUT {name}: not {level} after {bound_cycles} clk_smu_i cycles"
            )

    async def _write(self, word: int) -> None:
        await self.jtag.write("IC_RESET", word)
        await ClockCycles(self.dut.clk_smu_i, SETTLE_CYCLES)

    async def _apply(self, pattern: Pattern) -> None:
        """Write the control bits first and the override requests in a second scan."""
        await self._write(pattern.word(is_staged=True))
        await self._write(pattern.word())

    async def _release(self, pattern: Pattern) -> None:
        await self._write(pattern.word(is_staged=True))

    async def _check_posture(self, where: str) -> None:
        await self._wait_pin("rst_primary_smc_clk_n_o", 1, RESET_RELEASE_BOUND_CYCLES)
        await self._wait_pin("sep_fuse_sense_done_o", 1, SENSE_DONE_BOUND_CYCLES)
        await ClockCycles(self.dut.clk_smu_i, SETTLE_CYCLES)
        self._expect(
            CHK_POSTURE,
            f"{where}: (primary reset, feature word, stap_smc, stap_sep) of {self.image}",
            as_hex(
                self._read_pin("rst_primary_smc_clk_n_o"),
                self._read_pin("lcc_feat_ctrl_o"),
                self._read_pin("lcc_dbg_disable_stap_smc_o"),
                self._read_pin("lcc_dbg_disable_stap_sep_o"),
            ),
            as_hex(
                1,
                self.feature_word,
                int(self.is_stap_smc_closed),
                int(self.is_stap_sep_closed),
            ),
        )

    async def _check_readback(self, pattern: Pattern) -> None:
        word = pattern.word()
        readback = await read_ic_reset_tdr(self.jtag, self.dut, word, pattern.name, self.log)
        self._expect(
            CHK_READBACK, f"{pattern.name}: IC_RESET readback", as_hex(readback), as_hex(word)
        )

    async def _check_gated_pattern(self, pattern: Pattern) -> None:
        await self._apply(pattern)
        acting = pattern.requested & self.open_ports
        control = pattern.control
        smc_ovrd, smc_val, sep_ovrd, sep_val = ic_reset_slices(self.dut)
        self.log.info(
            "%s: requested=0x%x control=0x%x acting=0x%x",
            pattern.name,
            pattern.requested,
            control,
            acting,
        )
        self._expect(
            CHK_SS,
            f"{pattern.name}: SMC slice (ovrd, val) and subsystem (cold, warm) resets",
            as_hex(
                smc_ovrd,
                smc_val,
                self._read_pin("tb_ss_cold_reset_n"),
                self._read_pin("tb_ss_warm_reset_n"),
            ),
            as_hex(
                smc_half(acting),
                smc_half(control),
                mux(
                    SS_COLD_RESET_VALUE,
                    ss_bits(acting, SMU_IC_RESET_SMC_SS_COLD0_PORT),
                    ss_bits(control, SMU_IC_RESET_SMC_SS_COLD0_PORT),
                ),
                mux(
                    SS_WARM_RESET_VALUE,
                    ss_bits(acting, SMU_IC_RESET_SMC_SS_WARM0_PORT),
                    ss_bits(control, SMU_IC_RESET_SMC_SS_WARM0_PORT),
                ),
            ),
        )
        self._expect(
            CHK_EXT,
            f"{pattern.name}: external slice (ovrd, val)",
            (
                self._read_pin("jtag_ic_reset_ext_ovrd"),
                self._read_pin("jtag_ic_reset_ext_ctrl_n"),
            ),
            (int(bool(acting & EXT_PORTS)), int(bool(control & EXT_PORTS))),
        )
        self._expect(
            CHK_SEP,
            f"{pattern.name}: SEP slice (ovrd, val) and SEP main reset",
            as_hex(sep_ovrd, sep_val, self._read_pin("sep_reset_n_o")),
            as_hex(sep_half(acting), sep_half(control), 1),
        )
        await self._check_readback(pattern)
        await self._release(pattern)

    async def _check_ungated_port(self, name: str, port: int) -> None:
        port_mask = 1 << port
        pattern = Pattern(name, requested=port_mask, control=ALL_PORTS & ~port_mask)
        await self._apply(pattern)
        cycles = await self._poll_pin("rst_primary_smc_clk_n_o", 0, RESET_ASSERT_BOUND_CYCLES)
        self.log.info(
            "%s: waited %d of at most %d clk_smu_i cycles for the SMC primary reset",
            name,
            cycles,
            RESET_ASSERT_BOUND_CYCLES,
        )
        smc_ovrd, smc_val, _, _ = ic_reset_slices(self.dut)
        self._expect(
            CHK_UNGATED,
            f"{name}: SMC slice (ovrd, val) and SMC primary reset",
            as_hex(smc_ovrd, smc_val, self._read_pin("rst_primary_smc_clk_n_o")),
            as_hex(smc_half(port_mask), smc_half(pattern.control), 0),
        )
        await self._check_readback(pattern)
        await self._release(pattern)
        await self._write(SMU_IC_RESET_DEFAULT)
        await self._check_posture(f"after {name}")

    def _patterns(self) -> list[Pattern]:
        """The two directed patterns, then the seeded ones. Other ports keep reset values."""
        other_control = ALL_PORTS & ~GATED_PORTS
        patterns = [
            Pattern("all_requested_control_0", GATED_PORTS, other_control),
            Pattern("all_requested_control_1", GATED_PORTS, ALL_PORTS),
        ]
        rng = random.Random(self.test.random_seed())
        for index in range(RANDOM_PATTERNS):
            requested = rng.getrandbits(SMU_IC_RESET_NUM_PORTS) & GATED_PORTS
            control = rng.getrandbits(SMU_IC_RESET_NUM_PORTS) & GATED_PORTS
            patterns.append(Pattern(f"seeded_{index}", requested, control | other_control))
        return patterns

    async def run(self) -> None:
        self.log.info(
            "image=%s seed=%d stap_smc closed=%s stap_sep closed=%s",
            self.image,
            self.test.random_seed(),
            self.is_stap_smc_closed,
            self.is_stap_sep_closed,
        )
        await self.test.cfg.reset_done.wait()
        await self.jtag.reset_tap()

        self.log.info("STEP S1: posture of the image")
        await self._check_posture("before the overrides")

        self.log.info("STEP S2: subsystem, external and SEP overrides")
        for pattern in self._patterns():
            await self._check_gated_pattern(pattern)
        await self._write(SMU_IC_RESET_DEFAULT)
        await self._check_posture("after the gated ports")

        self.log.info("STEP S3: cool and cold overrides")
        await self._check_ungated_port("cool", SMU_IC_RESET_SMC_COOL_PORT)
        await self._check_ungated_port("cold", SMU_IC_RESET_SMC_COLD_PORT)
