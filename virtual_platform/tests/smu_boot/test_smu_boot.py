# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMU first-stage boot from SMC SRAM: the boots that complete.

The VP has no probe on the SMC hart PCs; the RTL scenarios grade where the harts stop.
"""

from sepvp.smu_judges import bl1_statuses

LIFECYCLE_WARNINGS = {"WARN_NOT_SECURE", "WARN_LIFECYCLE"}


def test_smc_sram_secure_boot(smu):
    result = smu.run("smc_sram_secure_boot")
    smu.judge_completed(result, forbid_status=LIFECYCLE_WARNINGS)


def test_smc_sram_non_secure(smu):
    image = "smu_bl1_non_secure_image"
    result = smu.run("smc_sram_non_secure", image=image, lifecycle="test_dev")
    smu.judge_completed(result, image=image)
    statuses = bl1_statuses(result.output)
    assert LIFECYCLE_WARNINGS <= set(statuses), statuses


def test_smc_sram_staged_copy_corrupted(smu):
    """SEP BL1 stages SMC BL1 from its own authenticated copy, so corrupting the copy BL0
    verified in SMC SRAM changes neither the boot nor the slot-2 measurement."""
    original = int.from_bytes(smu.smc_image().data[:4], "little")
    result = smu.run(
        "smc_sram_staged_copy_corrupted",
        sep_knobs=[smu.poke("STARTED", smu.staged_smc_bl1(), original ^ 0xFFFFFFFF)],
    )
    smu.judge_completed(result)
