# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMU first-stage boot from SMC SRAM: one scenario per SEP BL1 decision.

SMC SRAM writes made while SEP BL1 has the status ring suspended are not visible on the VP,
which has no memory peek; the ring scenarios grade the warning, the boot and the measurement.
The SMC's LC_STATE is read-only on the bus, as in RTL, so no scenario here corrupts it; the
host tests cover that input of the secure-state check.
"""

import pytest
from sepvp.smu_judges import bl1_statuses

# The raw lifecycle value the PROD fuse preload senses; the SEP Boot ROM prints it as LC_STATE.
PROD_LC_STATE = 0x1
OTHER_LC_STATE = PROD_LC_STATE ^ 0x3
FILTER_LOCKED_HI = 1 << 31
# The ROM's ring header: head, tail, num_entries.
RING_HEAD = 0x0
RING_NUM_ENTRIES = 0x8
RING_OVERSIZED = 0x10000
RING_HEAD_MOVED = 0x100


def secure_state_corruption(smu, field):
    """(address, data) of one write that makes ``field`` disagree with the PROD boot."""
    a = smu.addr
    secure_boot = 1 << a["BL0_SECURE_BOOT_SHIFT"]
    sboot_dis = 1 << a["BL0_SBOOT_DIS_SHIFT"]
    return {
        "SECURE_BOOT": (a["BL0_SECURE_WORD"], 0),
        "SBOOT_DIS": (a["BL0_SECURE_WORD"], secure_boot | sboot_dis),
        "LC_STATE": (a["BL0_LC_STATE"], OTHER_LC_STATE),
    }[field]


@pytest.mark.parametrize("at", ["STARTED", "MEASURED"])
@pytest.mark.parametrize("field", ["SECURE_BOOT", "SBOOT_DIS", "LC_STATE"])
def test_secure_state_mismatch(smu, field, at):
    addr, data = secure_state_corruption(smu, field)
    result = smu.run(
        f"secure_state_{field.lower()}_at_{at.lower()}", sep_knobs=[smu.poke(at, addr, data)]
    )
    smu.judge_failed(result, "ERR_SECURE_STATE_MISMATCH", detail=smu.detail[field], before=[at])


def test_park_dma_busy(smu):
    result = smu.run("park_dma_busy", smc_knobs=[("bool", "dut.dma.hold_busy", True)])
    smu.judge_failed(result, "ERR_PARK", detail=smu.detail["PARK_DMA_BUSY"])


def test_park_uncore_in_reset(smu):
    a = smu.addr
    poke = smu.poke(
        "IMAGE_LOCATED", a["SMC_RESET_CTRL"], a["RESET_CTRL_IDLE"] & ~a["RESET_CTRL_UNCORE_BIT"]
    )
    result = smu.run("park_uncore_in_reset", sep_knobs=[poke])
    smu.judge_failed(
        result, "ERR_PARK", detail=smu.detail["PARK_RESET_CTRL"], before=["IMAGE_LOCATED"]
    )


def test_park_already_parked(smu):
    """The SMC Boot ROM parked itself: SEP BL1 does not ask, and resets hart 0 only to
    release it."""
    result = smu.run(
        "park_already_parked", smc_knobs=[("bool", "dut.cluster.inject_park_with_manifest", True)]
    )
    statuses = ["SMC_ALREADY_PARKED" if s == "SMC_PARK_REQUESTED" else s for s in smu.boot_statuses]
    smu.judge_completed(
        result, statuses=statuses, forbid_status=["SMC_PARK_REQUESTED"], smc_counts={"SMC BL1": 1}
    )


def test_park_on_request(smu):
    result = smu.run("park_on_request")
    smu.judge_completed(result, forbid_status=["SMC_ALREADY_PARKED", "WARN_PARK_FORCED"])


def test_park_forced(smu):
    image = "smu_bl1_park_short_image"
    result = smu.run(
        "park_forced", image=image, smc_knobs=[("bool", "dut.cluster.drop_park_request", True)]
    )
    statuses = list(smu.boot_statuses)
    statuses.insert(statuses.index("SMC_PARKED"), "WARN_PARK_FORCED")
    smu.judge_completed(result, image=image, statuses=statuses)


def test_filter_entry_prelocked(smu):
    poke = smu.poke("STARTED", smu.addr["FILTER_ENTRY_CONFIG_HI"], FILTER_LOCKED_HI)
    result = smu.run("filter_entry_prelocked", sep_knobs=[poke])
    smu.judge_failed(result, "ERR_FILTER", detail=smu.detail["FILTER_LOCKED"])


@pytest.mark.parametrize(
    "image,error",
    [
        ("smu_bl1_silent_image", "ERR_CONFIRM_TIMEOUT"),
        ("smu_bl1_bad_tag_image", "ERR_CONFIRM_BAD"),
        ("smu_bl1_wrong_challenge_image", "ERR_CONFIRM_BAD"),
        ("smu_bl1_self_modify_image", "ERR_REHASH"),
    ],
)
def test_post_release_failure(smu, image, error):
    result = smu.run(image.removesuffix("_image"), image=image)
    smu.judge_failed(
        result, error, released=True, before=["RELEASED", "CHALLENGE_SENT"], image=image
    )


def test_release_reset_ctrl_not_idle(smu):
    """A hart 1 reset after the park fails the release before the vector write."""
    a = smu.addr
    poke = smu.poke("FILTER_OPEN", a["SMC_RESET_CTRL"], a["RESET_CTRL_IDLE"] & ~(1 << 1))
    result = smu.run("release_reset_ctrl_not_idle", sep_knobs=[poke])
    smu.judge_failed(
        result, "ERR_RELEASE", detail=smu.detail["RELEASE_RESET_CTRL"], before=["FILTER_OPEN"]
    )


@pytest.mark.parametrize(
    "at, hold", [("IMAGE_LOCATED", "RESET_CTRL_IDLE"), ("SMC_PARKED", "RESET_CTRL_HOLD_CORE0")]
)
def test_warm_reset_before_release(smu, at, hold):
    """Hart 0 is held only once the park has quiesced it."""
    result = smu.run(f"warm_reset_at_{at.lower()}", sep_knobs=[smu.warm_reset(at)])
    smu.judge_failed(
        result,
        "ERR_WARM_RESET",
        detail=smu.status[at],
        before=[at],
        reset_ctrl=smu.addr[hold],
    )


def test_warm_reset_after_release(smu):
    result = smu.run("warm_reset_after_release", sep_knobs=[smu.warm_reset("RELEASED")])
    smu.judge_failed(
        result,
        "ERR_WARM_RESET",
        detail=smu.status["RELEASED"],
        released=True,
        before=["RELEASED"],
        image=None,
    )


def judge_ring_refused(smu, result):
    """The boot and its measurement are unaffected; only the warning shows."""
    smu.judge_completed(result)
    assert "WARN_STATUS_RING" in bl1_statuses(result.output)


def test_status_ring_outside_region(smu):
    a = smu.addr
    outside = a["IMAGE_WINDOW_START"] - a["SMC_SRAM_LOCAL"]
    result = smu.run(
        "status_ring_outside_region",
        sep_knobs=[smu.poke("STARTED", a["SMC_SCRATCH_STATUS_BUFFER"], outside)],
    )
    judge_ring_refused(smu, result)


def test_status_ring_oversized(smu):
    a = smu.addr
    poke = smu.poke("STARTED", a["SEP_RING"] + RING_NUM_ENTRIES, RING_OVERSIZED)
    result = smu.run("status_ring_oversized", sep_knobs=[poke])
    judge_ring_refused(smu, result)


def test_boot_completes_with_ring_head_moved_while_suspended(smu):
    """The boot completes. The VP cannot read SMC SRAM back, so that SEP BL1 keeps its own write
    index is graded by the host test ``local_head`` in ``hw/sys/smu/bl1/test/test_ring.c``."""
    result = smu.run(
        "status_ring_head_moved",
        sep_knobs=[smu.poke("SMC_PARKED", smu.addr["SEP_RING"] + RING_HEAD, RING_HEAD_MOVED)],
    )
    smu.judge_completed(result, forbid_status=["WARN_STATUS_RING"])
