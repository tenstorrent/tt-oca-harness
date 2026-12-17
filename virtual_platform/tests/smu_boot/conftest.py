# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMU boot scenarios: opt-in, so vp-test (sep-vp only) never runs them.

``make smu-test-boot`` builds the boot images and sets ``SEPVP_SMU_BOOT=1``. The SEP and SMC
Boot ROMs and the BL1s are built beforehand; a scenario whose inputs are missing fails with
the command that builds them.
"""

import os
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import pytest
import yaml
from sepvp import paths
from sepvp.smu_harness import SmuBootConfig, SmuVpHarness
from sepvp.smu_judges import (
    RECORD_KIND_FAILURE,
    RECORD_KIND_STAGED,
    SmcImage,
    header_defines,
    judge_smu_boot,
    read_addresses,
    slot2_failed_after_release,
    slot2_staged,
)

# Every state transition of a boot that parks hart 0 on request, in posting order.
BOOT_STATUSES = (
    "STARTED",
    "WARM_HANDLER_ARMED",
    "HANDOFF_OK",
    "SECURE_STATE_OK",
    "ZONES_OK",
    "IMAGE_LOCATED",
    "SMC_PARK_REQUESTED",
    "SMC_PARKED",
    "STAGED_VERIFIED",
    "MEASURED",
    "SECURE_STATE_RECHECKED",
    "FILTER_OPEN",
    "RELEASED",
    "CHALLENGE_SENT",
    "CONFIRMED",
    "REHASH_OK",
    "VECTOR_RESTORED",
    "DONE",
)
SMC_BL1_CONSOLE = ("SMC BL1", "SMC BL1 done")
SEP_BL1_INCLUDE = paths.OCAH_ROOT / "hw/sys/sep/bl1/include"
SMU_BL1_DIR = paths.OCAH_ROOT / "hw/sys/smu/bl1"
IMAGE_DIR = SMU_BL1_DIR / "build/debug/images"
SMC_ROM = paths.OCAH_ROOT / "hw/sys/smc/bootrom/prod/build/debug/bin/prod_rom.bin"
SMC_BL1_TYPE = b"OCAHSMC BLSTAGE1"
# SEP BL1 posts its status under this firmware ID.
BL1_FW_ID = 0x02
BUILD_HINT = {
    paths.BOOTCODE_ELF: "make -C hw/sys/sep/bootrom/prod toolchain-images",
    SMC_ROM: "make -C hw/sys/smc/bootrom/prod BUILD_TYPE=debug ENABLE_RELEASE_PRINTS=1 "
    "toolchain-images",
}
IMAGES_HINT = "make -C hw/sys/smu/bl1 toolchain-images images"


def pytest_collection_modifyitems(config, items):
    run = os.environ.get("SEPVP_SMU_BOOT") == "1"
    skip = pytest.mark.skip(reason="SMU boot scenarios run under `make smu-test-boot`")
    for item in items:
        if "smu_boot" in str(item.fspath):
            item.add_marker(pytest.mark.smu_boot)
            if not run:
                item.add_marker(skip)


def _bl1_defines(header: str, prefix: str) -> dict[str, int]:
    """A SEP BL1 header's ``<prefix>*`` values, keyed without the prefix."""
    names = header_defines(SEP_BL1_INCLUDE / header, prefix)
    return {name[len(prefix) :]: value for name, value in names.items()}


def _require(path: Path, hint: str) -> Path:
    if not path.is_file():
        pytest.fail(f"{path} is missing; build it with `{hint}`")
    return path


@dataclass
class SmuBoot:
    """Inputs, constants and a runner shared by the SMU boot scenarios."""

    run_root: Path
    boot_statuses = BOOT_STATUSES

    @cached_property
    def status(self) -> dict[str, int]:
        """SEP BL1 status values, keyed without the ``SEP_BL1_`` prefix."""
        return _bl1_defines("sep_bl1_status.h", "SEP_BL1_")

    @cached_property
    def detail(self) -> dict[str, int]:
        return _bl1_defines("bl1_detail.h", "BL1_DETAIL_")

    @cached_property
    def addr(self) -> dict[str, int]:
        return read_addresses(_require(IMAGE_DIR / "scenario_addrs.txt", IMAGES_HINT))

    def image(self, name: str = "smu_bl1_image") -> Path:
        return _require(IMAGE_DIR / f"{name}.bin", IMAGES_HINT)

    def smc_image(self, name: str = "smu_bl1_image") -> SmcImage:
        """The SMC BL1 an image carries, read from the payload configuration it was packed
        from."""
        payload = yaml.safe_load((IMAGE_DIR / f"{name}.payload.yaml").read_text())
        entry = next(e for e in payload["payload_images"] if e["type"].encode() == SMC_BL1_TYPE)
        data = _require(SMU_BL1_DIR / entry["path"], IMAGES_HINT).read_bytes()
        return SmcImage(SMC_BL1_TYPE, entry["load_addr"], entry.get("entry_point", 0), data)

    def staged_smc_bl1(self, name: str = "smu_bl1_image", offset: int = 0x10000) -> int:
        """SEP-view address of the SMC BL1 payload inside the boot image staged in SMC SRAM."""
        image = self.image(name).read_bytes()
        smc = self.smc_image(name).data
        at = image.find(smc)
        assert at >= 0 and image.count(smc) == 1, "SMC BL1 is not in the image exactly once"
        return self.addr["SMC_SRAM"] + offset + at

    def _on_status(self, at_status: str) -> str:
        return f"0x{BL1_FW_ID:02x}:0x{self.status[at_status]:04x}"

    def poke(self, at_status: str, addr: int, data: int) -> tuple:
        """One SEP bus write when SEP BL1 posts ``at_status``."""
        on = self._on_status(at_status)
        return ("string", "och_sep_ss1.test.poke_on_status", f"{on},0x{addr:08x},0x{data:08x}")

    def warm_reset(self, at_status: str) -> tuple:
        return ("string", "och_sep_ss1.test.warm_reset_on_status", self._on_status(at_status))

    def judge_completed(
        self,
        result,
        *,
        image="smu_bl1_image",
        statuses=BOOT_STATUSES,
        forbid_status=(),
        smc_counts=None,
    ):
        """SEP BL1 reached DONE and SMC BL1 ran to completion. Slot 2 measures the staged SMC
        BL1, and slots 0 and 1 keep BL0's measurements."""
        errors = [name for name in self.status if name.startswith("ERR_")]
        judge_smu_boot(
            result,
            verdict="PASSED",
            expect_status=statuses,
            forbid_status=[*errors, *forbid_status],
            expect_smc=SMC_BL1_CONSOLE,
            smc_counts=smc_counts,
            report={
                "BL1_ERROR": 0,
                "BL1_RESET_CTRL": self.addr["RESET_CTRL_IDLE"],
                "BL1_RECORD_KIND": RECORD_KIND_STAGED,
                "BL1_PCR2": slot2_staged(self.smc_image(image)),
            },
            same_in_report=[("BL1_PCR0", "BL1_BL0_PCR0"), ("BL1_PCR1", "BL1_BL0_PCR1")],
        )

    def judge_failed(
        self,
        result,
        error,
        *,
        detail=None,
        released=False,
        before=(),
        image="smu_bl1_image",
        reset_ctrl=None,
    ):
        """SEP BL1 stopped with ``error`` after posting ``before`` in order. Unless
        ``released``, the SMC was never released. Once released, hart 0 is held in reset and
        slot 2 carries a failure record after the staged one; ``image`` names the boot image
        whose SMC BL1 was staged, or None when the exact slot-2 value is not graded.
        ``reset_ctrl`` is the RESET_CTRL value SEP BL1 last read, when graded."""
        value = self.status[error]
        report = {"BL1_ERROR": value}
        if detail is not None:
            report["BL1_DETAIL"] = detail
        if reset_ctrl is not None:
            report["BL1_RESET_CTRL"] = reset_ctrl
        expect = [*before, error]
        if not released:
            forbid = ["RELEASED"]
        else:
            forbid = ["DONE"]
            report["BL1_RESET_CTRL"] = self.addr["RESET_CTRL_HOLD_CORE0"]
            report["BL1_RECORD_KIND"] = RECORD_KIND_FAILURE
            if image is not None:
                report["BL1_PCR2"] = slot2_failed_after_release(self.smc_image(image), value)
        judge_smu_boot(
            result, verdict="FAILED", expect_status=expect, forbid_status=forbid, report=report
        )

    def run(self, name, *, image="smu_bl1_image", lifecycle="prod", smc_knobs=(), sep_knobs=()):
        smc_rom = _require(SMC_ROM, BUILD_HINT[SMC_ROM])
        sep_rom = _require(paths.BOOTCODE_ELF, BUILD_HINT[paths.BOOTCODE_ELF])
        config = SmuBootConfig(
            name=name,
            sep_rom_elf=sep_rom,
            smc_rom=smc_rom,
            lifecycle=lifecycle,
            boot_image=self.image(image),
            bl1_status_names=SEP_BL1_INCLUDE / "sep_bl1_status.h",
            smc_knobs=list(smc_knobs),
            sep_knobs=list(sep_knobs),
        )
        return SmuVpHarness(config, run_root=self.run_root).run_to_completion()


@pytest.fixture(scope="session")
def smu():
    return SmuBoot(run_root=paths.LOGS_DIR / "smu_boot")
