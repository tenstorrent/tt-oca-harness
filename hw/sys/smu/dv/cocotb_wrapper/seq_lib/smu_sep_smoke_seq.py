# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Real-SEP firmware boot-readiness sequence inside the OSS SMU wrapper.

The smoke image reports its own verdict in SEP DCCM: after ``main`` returns,
``hw/sys/smu/dv/fw/common/sep_start.S`` stores TEST_MAGIC0 at 0xC005_FF00 and then
TEST_MAGIC_PASS or TEST_MAGIC_FAIL at 0xC005_FF04 (the values of
``hw/sys/sep/dv/fw/include/tb.h``). The store is local to the SEP and never reaches
the SMU AXI port, so the sequence reads the two words from the DCCM array the TB
loader fills (``tb_wrapper_top.sv``, ``SEP_BD_DCCM``) and checks each row's ECC.
"""

from __future__ import annotations

import os

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

# hw/sys/smu/dv/fw/common/sep_start.S:11 and :22-31; hw/sys/sep/dv/fw/include/tb.h:24-26.
VERDICT_ADDR = 0xC005_FF00
FW_MAGIC0 = 0xA5A5_5A5A
FW_MAGIC_PASS = 0xCAFE_BABE
FW_MAGIC_FAIL = 0xDEAD_BEEF
# DCCM geometry of tb_wrapper_top.sv (SEP ICCM/DCCM backdoor): 0xC004_0000, two banks,
# bank = offset[2], row = offset[16:3], each row {ecc[6:0], data[31:0]}.
DCCM_BASE = 0xC004_0000
DCCM_BYTES = 0x2_0000
DCCM_PATH = "u_dut.u_sep_ip_integration.u_sep_tcm_wrapper.gen_dccm"
VERDICT_POLL_CYCLES = 64
VERDICT_MAX_CYCLES = 200_000

# Hsiao SECDED masks of sep_tcm_ecc32() in tb_wrapper_top.sv (the EL2 TCM encoding).
_ECC_MASKS = (0x56AA_AD5B, 0x9B33_366D, 0xE3C3_C78E, 0x03FC_07F0, 0x03FF_F800, 0xFC00_0000)


def tcm_ecc32(data: int) -> int:
    """The 7 ECC bits the EL2 stores with a 32-bit TCM word."""
    synd = 0
    for bit, mask in enumerate(_ECC_MASKS):
        synd |= (bin(data & mask).count("1") & 1) << bit
    synd |= ((bin(data).count("1") + bin(synd).count("1")) & 1) << 6
    return synd


def dccm_word(dut, addr: int) -> int:
    """Data of the DCCM row holding ``addr``. A row that does not resolve, or whose ECC is
    not that of its data, raises."""
    off = addr - DCCM_BASE
    assert 0 <= off < DCCM_BYTES and off % 4 == 0, f"0x{addr:08x} is not a DCCM word"
    # One lookup of the array by its full name: only ram_core is public under Verilator,
    # the scopes above it need not be.
    ram_core = dut._id(
        f"{DCCM_PATH}.gen_bank[{(off >> 2) & 1}].gen_dccm_ram.u_ram.ram_core", extended=False
    )
    value = ram_core[(off >> 3) & 0x3FFF].value
    assert value.is_resolvable, f"DCCM 0x{addr:08x} row is unresolved ({value})"
    raw = int(value)
    data, ecc = raw & 0xFFFF_FFFF, raw >> 32
    assert ecc == tcm_ecc32(data), (
        f"DCCM 0x{addr:08x} holds data 0x{data:08x} with ECC 0x{ecc:02x}, "
        f"want ECC 0x{tcm_ecc32(data):02x}"
    )
    return data


def verdict_words(dut) -> tuple[int, int]:
    """The two firmware verdict words, TEST_MAGIC0 slot then verdict slot."""
    return dccm_word(dut, VERDICT_ADDR), dccm_word(dut, VERDICT_ADDR + 4)


class SmuSepSmokeSeq:
    """Collect reset, fetch-window, and TCM evidence until SEP boot readiness.

    The sequence finishes as soon as the scoreboard has every required
    boot-readiness evidence item (boot-ROM fetch, ICCM execution, DCCM
    stores, SMC arm); the retirement count and distinct-PC set come from
    the SEP CPU trace monitor. Console bytes on the external AXI path are
    sampled for information only.
    """

    #: Logged once the firmware verdict in DCCM reads TEST_MAGIC0 then TEST_MAGIC_PASS.
    EVIDENCE = ("SEP_FW_VERDICT_PASS_OK",)

    def __init__(self, test, scoreboard) -> None:
        self.test = test
        self.sb = scoreboard
        self.dut = cocotb.top
        self.log = test.logger
        test.declare_evidence(*self.EVIDENCE)

    async def _wait_fw_verdict(self) -> None:
        """Wait, bounded, for TEST_MAGIC0 then TEST_MAGIC_PASS; any other end fails."""
        words = (0, 0)
        for waited in range(0, VERDICT_MAX_CYCLES + 1, VERDICT_POLL_CYCLES):
            words = verdict_words(self.dut)
            if words == (FW_MAGIC0, FW_MAGIC_PASS):
                self.log.info(
                    "CHK-SEP-SMOKE-FW-VERDICT: PASS (DCCM 0x%08x=0x%08x 0x%08x=0x%08x, "
                    "%d cycles after boot readiness)",
                    VERDICT_ADDR,
                    words[0],
                    VERDICT_ADDR + 4,
                    words[1],
                    waited,
                )
                for token in self.EVIDENCE:
                    self.log.info("EVIDENCE: %s", token)
                return
            if words[1] == FW_MAGIC_FAIL:
                break
            await ClockCycles(self.dut.clk_smu_i, VERDICT_POLL_CYCLES)
        raise AssertionError(
            "SEP smoke firmware verdict is not PASS: "
            f"DCCM 0x{VERDICT_ADDR:08x}=0x{words[0]:08x} "
            f"0x{VERDICT_ADDR + 4:08x}=0x{words[1]:08x}, want 0x{FW_MAGIC0:08x} "
            f"0x{FW_MAGIC_PASS:08x} within {VERDICT_MAX_CYCLES} cycles of boot readiness"
        )

    def _hier_int(self, path: str, default: int = -1) -> int:
        """Best-effort XMR read for bring-up diagnosis (missing → default)."""
        node = self.dut
        try:
            for part in path.split("."):
                node = getattr(node, part)
            return self.test.read_int(node, path, allow_xz=True)
        except Exception:
            return default

    def _probe_str(self, signal) -> str:
        value = signal.value
        if hasattr(value, "is_resolvable") and not value.is_resolvable:
            return f"X({value})"
        return str(int(value))

    def _log_sep_run_gate(self, tag: str) -> None:
        self.log.info(
            "SEP run-gate %s: cla=%s halt=%s dbg_mode=%s "
            "mpc_reset_run=%s mpc_dbg_run=%s cpu_run=%s boot_rom_reqs=%s "
            "cpu_rst_n=%s dbg_rstb=%s sep_rst_n=%s cpu_clk_cnt=%s "
            "at_release_valid=%s mpc_at_release=%s mpc_xz_at_release=%s "
            "cla_at_release=%s",
            tag,
            self._probe_str(self.dut.sep_cla_custom_o),
            self._probe_str(self.dut.sep_halt_status_o),
            self._probe_str(self.dut.sep_debug_mode_o),
            self._probe_str(self.dut.sep_mpc_reset_run_o),
            self._probe_str(self.dut.sep_mpc_debug_run_o),
            self._probe_str(self.dut.sep_cpu_run_req_o),
            self._probe_str(self.dut.sep_boot_rom_req_count_o),
            self._probe_str(self.dut.sep_cpu_rst_ni_o),
            self._probe_str(self.dut.sep_dbg_rstb_o),
            self._probe_str(self.dut.sep_mod_rst_ni_o),
            self._probe_str(self.dut.sep_cpu_clk_count_o),
            self._probe_str(self.dut.sep_rungate_at_release_valid_o),
            self._probe_str(self.dut.sep_mpc_reset_run_at_release_o),
            self._probe_str(self.dut.sep_mpc_xz_at_release_o),
            self._probe_str(self.dut.sep_cla_at_release_o),
        )

    async def run(self) -> None:
        max_cycles = int(os.environ.get("SMU_SEP_BOOT_MAX_CYCLES", "3000000"), 0)
        heartbeat = max(1, max_cycles // 30)
        self.log.info("=" * 70)
        self.log.info("TEST: SMC-assisted real SEP boot readiness in the OSS wrapper")
        self.log.info("=" * 70)

        assert self.test.pre_release_sep_reset == 0, (
            "real-SEP profile must assert SEP reset during cold reset: "
            f"expected=0 observed={self.test.pre_release_sep_reset}"
        )
        assert self.test.pre_release_sep_fuse == 0, (
            "real-SEP profile must start with fuse-done inactive: "
            f"expected=0 observed={self.test.pre_release_sep_fuse}"
        )
        self.sb.sample_status(
            reset_n=self.test.pre_release_sep_reset,
            fuse_done=self.test.pre_release_sep_fuse,
        )
        # Captured by the test 1 ns into the run, after the TB's time-zero image load and
        # long before bring_up releases the SEP: neither verdict word may already hold a
        # value the run is about to look for, so the loaded image cannot satisfy the check.
        fresh = self.test.verdict_before_release
        assert fresh is not None, "verdict words were not captured before SEP reset release"
        assert fresh[0] != FW_MAGIC0 and fresh[1] not in (FW_MAGIC_PASS, FW_MAGIC_FAIL), (
            "SEP verdict words already set before the SEP left reset: "
            f"DCCM 0x{VERDICT_ADDR:08x}=0x{fresh[0]:08x} 0x{VERDICT_ADDR + 4:08x}=0x{fresh[1]:08x}"
        )
        self.log.info(
            "CHK-SEP-SMOKE-FW-VERDICT-FRESH: PASS (before reset release DCCM 0x%08x=0x%08x "
            "0x%08x=0x%08x)",
            VERDICT_ADDR,
            fresh[0],
            VERDICT_ADDR + 4,
            fresh[1],
        )

        for cycle in range(max_cycles):
            await RisingEdge(self.dut.clk_smu_i)
            # SEP EL2 trace/PC stay X until the CPU leaves reset; treat as 0.
            sep_reset = self.test.read_int(self.dut.sep_reset_n_o, "sep_reset_n_o", allow_xz=True)
            sep_fuse = self.test.read_int(
                self.dut.sep_fuse_sense_done_o, "sep_fuse_sense_done_o", allow_xz=True
            )
            pc = self.test.read_int(self.dut.sep_pc_o, "sep_pc_o", allow_xz=True)
            self.sb.sample_status(reset_n=sep_reset, fuse_done=sep_fuse)
            self.sb.sample_arm(self.test.read_int(self.dut.smc_test_pass_o, "smc_test_pass_o"))
            self.sb.sample_windows(
                boot_rom_seen=self.test.read_int(
                    self.dut.sep_boot_rom_fetch_seen_o,
                    "sep_boot_rom_fetch_seen_o",
                    allow_xz=True,
                ),
                iccm_seen=self.test.read_int(
                    self.dut.sep_iccm_fetch_seen_o,
                    "sep_iccm_fetch_seen_o",
                    allow_xz=True,
                ),
            )
            self.sb.sample_dccm(
                self.test.read_int(
                    self.dut.sep_dccm_write_count_o,
                    "sep_dccm_write_count_o",
                    allow_xz=True,
                )
            )

            if self.test.read_int(self.dut.fw_char_valid_o, "fw_char_valid_o", allow_xz=True):
                char = self.test.read_int(self.dut.fw_char_o, "fw_char_o", allow_xz=True)
                self.sb.sample_char(char)

            if self.sb.boot_ready():
                first_pc = self.test.read_int(self.dut.sep_first_pc_o, "sep_first_pc_o")
                self.log.info(
                    "SEP boot-readiness complete cycle=%d pc=0x%08x first_pc=0x%08x "
                    "traces=%d distinct_pcs=%d dccm_writes=%d console_bytes=%d",
                    cycle,
                    pc,
                    first_pc,
                    self.sb.trace_count,
                    len(self.sb.pcs),
                    self.sb.max_dccm_writes,
                    len(self.sb.console),
                )
                await self._wait_fw_verdict()
                return

            if cycle and cycle % heartbeat == 0:
                smc_rom_reads = self.test.read_int(
                    self.dut.smc_rom_read_count_o, "smc_rom_read_count_o"
                )
                smc_pass = self.test.read_int(self.dut.smc_test_pass_o, "smc_test_pass_o")
                axi_writes = self.test.read_int(
                    self.dut.smu_axi_out_write_count_o, "smu_axi_out_write_count_o"
                )
                dccm_writes = self.test.read_int(
                    self.dut.sep_dccm_write_count_o, "sep_dccm_write_count_o"
                )
                self.log.info(
                    "SEP boot heartbeat cycle=%d reset=%d fuse=%d pc=0x%08x "
                    "traces=%d distinct_pcs=%d boot_rom=%s iccm=%s "
                    "dccm_writes=%d console_bytes=%d "
                    "smc_rom_reads=%d smc_arm_done=%d axi_out_writes=%d",
                    cycle,
                    sep_reset,
                    sep_fuse,
                    pc,
                    self.sb.trace_count,
                    len(self.sb.pcs),
                    self.sb.boot_rom_seen,
                    self.sb.iccm_seen,
                    dccm_writes,
                    len(self.sb.console),
                    smc_rom_reads,
                    smc_pass,
                    axi_writes,
                )
                self._log_sep_run_gate(f"heartbeat@{cycle}")
            # The SEP runs on its default run gate, independent of the SMC
            # arm image; once that image has reported, a SEP out of reset that
            # retires nothing for 100k cycles is diagnosed rather than timed out.
            if sep_reset and self.sb.smc_arm_seen and self.sb.trace_count == 0:
                self._post_arm_idle = getattr(self, "_post_arm_idle", 0) + 1
                if self._post_arm_idle == 1:
                    self._log_sep_run_gate("arm_seen")
                if self._post_arm_idle >= 100_000:
                    self._log_sep_run_gate("post_arm_timeout")
                    raise AssertionError(
                        "SEP retired no instructions within 100000 cycles after "
                        f"SMC arm: reset={sep_reset} fuse={sep_fuse} pc=0x{pc:08x}"
                    )
            else:
                self._post_arm_idle = 0
        observed_pcs = ", ".join(f"0x{pc:08x}" for pc in sorted(self.sb.pcs))
        raise AssertionError(
            f"SEP boot-readiness timeout after {max_cycles} cycles: "
            f"traces={self.sb.trace_count} distinct_pcs={len(self.sb.pcs)} "
            f"boot_rom={self.sb.boot_rom_seen} iccm={self.sb.iccm_seen} "
            f"smc_arm={self.sb.smc_arm_seen} dccm_writes={self.sb.max_dccm_writes} "
            f"pcs=[{observed_pcs}]"
        )
