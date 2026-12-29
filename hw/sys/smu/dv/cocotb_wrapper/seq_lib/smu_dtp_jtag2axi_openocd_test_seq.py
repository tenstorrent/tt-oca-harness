# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""OpenOCD on the three JTAG2AXI bridges of the SMU, through the emulation runner.

``hw/sys/smu/dv/tools/smu_jtag2axi_openocd.py`` runs as it runs on an emulation build, with
the bench's ``remote_bitbang`` server on the primary TAP pins as its adapter. One OpenOCD
process runs for each bridge. The lifecycle state of ``+sep_shadow_reg_preload`` selects what
the runner must expect:

* TEST_DEV: the fabric bridge is enabled and the eFuse JTAG policy is unrestricted. The runner
  writes and reads SMC memory and a register at each access size, loads and verifies a seeded
  image, and writes a spare word of each OTP shadow map.
* PROD_END: the fabric bridge is disabled and the policy is restricted. The runner expects
  bus errors.

The bench does not take the runner's word for the result. It counts the AW and AR handshakes
on the DTP -> SMC debug port against the runner's plan, reads the image back through the
external AXI port, and reads the SMC spare word from the shadow registers.

The scenario is serial and waits for each response: the chip has one primary TAP, one OpenOCD
process drives it, and a bridge carries one access at a time.

The OpenOCD executable comes from ``DTP_OPENOCD``, else from ``PATH``.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import cocotb
from dtp_remote_bitbang import DtpRemoteBitbangServer
from ocah_axi_vip import RESP_OKAY

from seq_lib.smu_addr_map import smc_addr, smc_indexed_addr
from seq_lib.smu_axi_helpers import axi_read32_resp_bounded, make_smu_axi_master
from seq_lib.smu_filter_helpers import (
    await_smn_resp,
    program_inbound0_window,
    program_smc_aperture_local_alias,
)
from seq_lib.smu_jtag_helpers import DTP_DEFAULT_IDCODE, make_smu_jtag_tap, shadow_map_word32
from seq_lib.smu_lifecycle_table import (
    DebugPosture,
    lc_raw_from_shadow_preload,
    lc_state_name,
    posture,
)
from seq_lib.smu_otp_bridges_under_dbg_disable_seq import (
    SEP_EFUSE_LC_STATE,
    SMC_PUBLIC_IDENTITY,
    SmuOtpBridgesUnderDbgDisableSeq,
    smc_public_identity_word_from_preload,
)
from seq_lib.smu_tb_pins import smc_primary_reset

RUNNER = Path(__file__).resolve().parents[2] / "tools" / "smu_jtag2axi_openocd.py"
OPENOCD_ENV = "DTP_OPENOCD"
OPENOCD = os.environ.get(OPENOCD_ENV) or shutil.which("openocd")
BRIDGES = ("smc_axi", "smc_otp", "sep_otp")

SPM_BASE = smc_addr("SMC_TOP_SPM_MEMORY_BASE_ADDR")
SPM_SIZE = smc_addr("SMC_TOP_SPM_MEMORY_SIZE")
SMC_EFUSE_MAP_BASE = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_BASE_ADDR")
SMC_EFUSE_SPARE = smc_indexed_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR", 1)

#: The eFuse JTAG policy is unrestricted in these states only
#: (hw/ip/efuse/doc/architecture.adoc, "eFuse lifecycle-based JTAG permissions").
UNRESTRICTED_STATES = ("TEST_DEV", "RMA_CHIPLET", "RMA_CHIP_1")

#: The runner writes its access-size matrix below the image, one 8-byte beat for each size.
MATRIX_BYTES = 32
#: Keeps the image apart from the data that the runner draws from the same seed.
IMAGE_SEED_SALT = 0x0C_D235
IMAGE_MIN_BYTES = 65
IMAGE_MAX_BYTES = 128
WORD_BYTES = 4

#: Wall-clock bounds, in seconds. Simulation time stands still while the bench waits.
ACCEPT_TIMEOUT_S = 60
IDLE_TIMEOUT_S = 300
EXIT_TIMEOUT_S = 60


class SmuDtpJtag2axiOpenocdSeq(SmuOtpBridgesUnderDbgDisableSeq):
    """One run of the emulation runner, judged at the SMU's own observables."""

    async def run(self) -> None:
        """Run the emulation runner once and check its result at the SMU."""
        sb = self.test.env.scoreboard
        if not OPENOCD:
            raise RuntimeError(f"no OpenOCD executable: set {OPENOCD_ENV} or put openocd on PATH")
        state = lc_state_name(
            lc_raw_from_shadow_preload(str(cocotb.plusargs["sep_shadow_reg_preload"]))
        )
        want = posture(state)
        is_restricted = state not in UNRESTRICTED_STATES
        await self._await_posture_settled()
        sb.expect_eq(
            f"(lc_state, smc_jtag2axi disable) carry the {state} posture",
            (self._rd("smc_lc_state_in_o"), self._rd("lcc_dbg_disable_smc_jtag2axi_o")),
            (want.lc_state, int(want.smc_jtag2axi_disabled)),
            evidence="CHK-J2A-OCD-POSTURE",
        )

        rng = random.Random(self.test.random_seed() ^ IMAGE_SEED_SALT)
        image = rng.randbytes(rng.randint(IMAGE_MIN_BYTES, IMAGE_MAX_BYTES))
        memory_base = SPM_BASE + rng.randrange(SPM_SIZE // 2, SPM_SIZE - 4096, 8)
        self.log.info(
            "OpenOCD run: state=%s memory_base=0x%08x image_bytes=%d",
            state,
            memory_base,
            len(image),
        )
        directory = Path.cwd() / "openocd"
        directory.mkdir(exist_ok=True)
        image_path = directory / "image.bin"
        image_path.write_bytes(image)
        options = ["--memory-base", f"0x{memory_base:x}", "--image", str(image_path)]
        options += self._lifecycle_options(want, is_restricted=is_restricted)

        spare_before = self._smc_spare_word()
        aw_before, ar_before = self._dbg_counts()
        returncode, results = await self._run_openocd(directory, options)
        aw_after, ar_after = self._dbg_counts()

        sessions = results["sessions"]
        sb.expect_eq(
            "(AW, AR) handshakes on the DTP -> SMC debug port equal the planned fabric accesses",
            (aw_after - aw_before, ar_after - ar_before),
            self._planned_fabric_accesses(sessions),
            evidence="CHK-J2A-OCD-PORT-COUNT",
        )
        sb.expect_eq(
            "the runner passes one session on every bridge: (exit status, sessions, failed checks)",
            (
                returncode,
                tuple(session["bridge"] for session in sessions),
                self._failed_checks(sessions),
            ),
            (0, BRIDGES, []),
            evidence="CHK-J2A-OCD-RUNNER",
        )
        self._check_spare_word(sessions, spare_before, is_restricted=is_restricted)
        if not want.smc_jtag2axi_disabled:
            await self._check_image(memory_base + MATRIX_BYTES, image)

    @staticmethod
    def _lifecycle_options(want: DebugPosture, *, is_restricted: bool) -> list[str]:
        """The runner options that state what the lifecycle posture permits."""
        options = []
        if want.smc_jtag2axi_disabled:
            options.append("--fabric-disabled")
        if is_restricted:
            options += ["--otp-policy", "restricted"]
        options += [
            "--expect",
            f"smc_otp:0x{SMC_PUBLIC_IDENTITY:x}=0x{smc_public_identity_word_from_preload():x}",
        ]
        if not is_restricted:
            options.append(f"sep_otp:0x{SEP_EFUSE_LC_STATE:x}=0x{want.lc_state:x}")
        return options

    @staticmethod
    def _failed_checks(sessions: list[dict[str, Any]]) -> list[tuple[str, str]]:
        """(bridge, check) of every check that failed in the runner's record."""
        failed = []
        for session in sessions:
            for check in session["checks"]:
                if not check["passed"]:
                    failed.append((session["bridge"], check["name"]))
        return failed

    def _check_spare_word(
        self, sessions: list[dict[str, Any]], spare_before: int, *, is_restricted: bool
    ) -> None:
        spare_written = self._spare_write_data(sessions)
        if spare_written == spare_before:
            raise AssertionError("the spare word pattern equals the word it must replace")
        self.test.env.scoreboard.expect_eq(
            "the SMC eFuse SPARE[1] shadow word holds the OpenOCD write only when the policy "
            "is unrestricted",
            self._smc_spare_word(),
            spare_before if is_restricted else spare_written,
            evidence="CHK-J2A-OCD-OTP-SHADOW",
        )

    async def _run_openocd(self, directory: Path, options: list[str]) -> tuple[int, dict[str, Any]]:
        """Serve one OpenOCD process for each bridge and return the runner's exit and record."""
        bus = SimpleNamespace(
            tck=self.dut.jtag_tck,
            tms=self.dut.jtag_tms,
            tdi=self.dut.jtag_tdi,
            tdo=self.dut.jtag_tdo,
            trst_n=self.dut.jtag_trst,
        )
        server = DtpRemoteBitbangServer(bus, tck_period_ns=self.cfg.jtag_period_ns, log=self.log)
        adapter = directory / "adapter.cfg"
        adapter.write_text(server.adapter_config())
        command = [
            sys.executable,
            str(RUNNER),
            *("--adapter-config", str(adapter)),
            *("--openocd", str(OPENOCD)),
            *("--output-dir", str(directory)),
            *("--idcode", f"0x{DTP_DEFAULT_IDCODE:x}"),
            *("--tck-khz", str(round(1_000_000 / self.cfg.jtag_period_ns))),
            *("--bridge", *BRIDGES),
            *("--seed", str(self.test.random_seed())),
            "--write-otp",
            *options,
        ]
        self.log.info("OPENOCD RUNNER %s", " ".join(command))
        runner_log = directory / "runner.log"
        with runner_log.open("w") as out:
            process = subprocess.Popen(command, stdout=out, stderr=subprocess.STDOUT)
            try:
                for _ in BRIDGES:
                    await server.serve(
                        accept_timeout_s=ACCEPT_TIMEOUT_S, idle_timeout_s=IDLE_TIMEOUT_S
                    )
                returncode = process.wait(timeout=EXIT_TIMEOUT_S)
            finally:
                server.close()
                process.kill()
                process.wait()
                for line in runner_log.read_text().splitlines():
                    self.log.info("RUNNER %s", line)
        return returncode, json.loads((directory / "results.json").read_text())

    @staticmethod
    def _planned_fabric_accesses(sessions: list[dict[str, Any]]) -> tuple[int, int]:
        """(writes, reads) that the runner planned on the fabric bridge and that must reach it."""
        writes = 0
        reads = 0
        for session in sessions:
            if session["bridge"] != "smc_axi":
                continue
            for step in session["steps"]:
                access = step["access"]
                if step["is_refused"]:
                    continue
                if "elements" in access:
                    count, is_read = len(access["elements"]), access["verify"]
                else:
                    count, is_read = 1, access["read"]
                if is_read:
                    reads += count
                else:
                    writes += count
        return writes, reads

    @staticmethod
    def _spare_write_data(sessions: list[dict[str, Any]]) -> int:
        """The word that the runner wrote to the SMC eFuse SPARE[1] shadow register."""
        for session in sessions:
            for step in session["steps"]:
                access = step["access"]
                if access["addr"] == SMC_EFUSE_SPARE and not access.get("read", True):
                    return access["data"]
        raise AssertionError(f"the runner planned no write of 0x{SMC_EFUSE_SPARE:08x}")

    def _smc_spare_word(self) -> int:
        word = shadow_map_word32(self.dut, SMC_EFUSE_SPARE - SMC_EFUSE_MAP_BASE)
        if word is None:
            raise AssertionError("smc_shadow_regs is not readable on this simulator")
        return word

    async def _check_image(self, addr: int, image: bytes) -> None:
        """Read the image back through the external AXI port, past the bridge that loaded it."""
        sb = self.test.env.scoreboard
        end = addr + len(image)
        jtag = make_smu_jtag_tap(self.dut, self.cfg.jtag_period_ns)
        await jtag.reset_tap()
        await program_smc_aperture_local_alias(jtag, scoreboard=sb)
        await program_inbound0_window(jtag, SPM_BASE, SPM_BASE + SPM_SIZE - 1, scoreboard=sb)
        master = await make_smu_axi_master(
            self.dut, self.dut.clk_smu_i, smc_primary_reset(self.dut)
        )
        await await_smn_resp(
            master, addr, RESP_OKAY, clk=self.dut.clk_smu_i, label="SPM through ext_in"
        )
        data = bytearray()
        for word_addr in range(addr, end, WORD_BYTES):
            word, resp = await axi_read32_resp_bounded(master, word_addr, label="image word")
            if resp != RESP_OKAY:
                raise AssertionError(f"ext_in read of 0x{word_addr:08x} got response {resp}")
            data += int(word).to_bytes(WORD_BYTES, "little")
        sb.expect_eq(
            f"SPM holds the {len(image)}-byte image at 0x{addr:08x}, read through ext_in",
            bytes(data[: len(image)]).hex(),
            image.hex(),
            evidence="CHK-J2A-OCD-IMAGE",
        )
