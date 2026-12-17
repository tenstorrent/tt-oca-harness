# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

import hashlib

import pytest
from sepvp.judges import JudgeError
from sepvp.run_result import RunResult, StopReason
from sepvp.smu_judges import (
    RECORD_KIND_FAILURE,
    SmcImage,
    bl1_report,
    bl1_statuses,
    header_defines,
    judge_smu_boot,
    pcr_extend,
    read_addresses,
    slot2_failed_after_release,
    slot2_staged,
    smc_console,
    smc_record,
)

pytestmark = pytest.mark.hostonly

IMAGE = SmcImage(b"OCAHSMC BLSTAGE1", 0xC0080000, 0, bytes(range(256)) * 4)
PCR2 = slot2_staged(IMAGE)

RUN = f"""
[SEP_STATUS] - BL0 INFO     0x0043 SEP_MSG_STARTING_BL1
[SEP_STATUS] - BL1 INFO     0x0101 SEP_BL1_STARTED
[SIM_OUT] - SEP BL1
[SEP_STATUS] - BL1 INFO     0x0120 SEP_BL1_CPU_CTRL_ACCESS
[SMC_VCONSOLE] === SMC Production ROM v1.0 ===
[SEP_STATUS] - BL1 INFO     0x010C SEP_BL1_RELEASED
[SMC_VCONSOLE] SMC BL1
[SMC_VCONSOLE] SMC BL1 done
[SEP_STATUS] - BL1 INFO     0x011F SEP_BL1_DONE
[SIM_OUT] - BL1_ERROR=0x00000000
[SIM_OUT] - BL1_RESET_CTRL=0x0000010F
[SIM_OUT] - BL1_PCR0={"ab" * 32}
[SIM_OUT] - BL1_BL0_PCR0={"AB" * 32}
[SIM_OUT] - BL1_PCR2={PCR2.hex()}

[VP] SIMULATION OF THE TEST PASSED
"""


def _result(output=RUN, verdict="PASSED"):
    return RunResult(
        output=output,
        stop_reason=StopReason.FIRMWARE_VERDICT,
        duration=0.1,
        exit_code=None,
        signal=None,
        firmware_verdict=verdict,
        timed_out=False,
        harness_terminated=True,
    )


def test_bl1_statuses_are_named_and_ordered_without_rom_entries():
    assert bl1_statuses(RUN) == ["STARTED", "CPU_CTRL_ACCESS", "RELEASED", "DONE"]


def test_smc_console_and_report_are_read_from_their_channels():
    assert smc_console(RUN) == ["=== SMC Production ROM v1.0 ===", "SMC BL1", "SMC BL1 done"]
    report = bl1_report(RUN)
    assert report["BL1_RESET_CTRL"] == "0x0000010f"
    assert report["BL1_PCR0"] == report["BL1_BL0_PCR0"]


def test_slot2_follows_the_record_and_extend_construction():
    record = smc_record(IMAGE, 1)
    assert len(record) == 76
    assert record[0x24:0x28] == (1).to_bytes(4, "little")
    assert record[0x28:0x48] == hashlib.sha256(IMAGE.data).digest()
    assert PCR2 == hashlib.sha256(bytes(32) + hashlib.sha256(record).digest()).digest()
    failure = smc_record(IMAGE, RECORD_KIND_FAILURE, 0x0190)
    assert failure[0x28:0x48] == bytes(32)
    assert failure[0x48:] == (0x0190).to_bytes(4, "little")
    assert slot2_failed_after_release(IMAGE, 0x0190) == pcr_extend(PCR2, failure)


def test_judge_accepts_the_run_it_describes():
    judge_smu_boot(
        _result(),
        verdict="PASSED",
        expect_status=["STARTED", "RELEASED", "DONE"],
        forbid_status=["ERR_PARK"],
        expect_smc=["SMC BL1", "SMC BL1 done"],
        smc_counts={"SMC BL1": 1},
        report={"BL1_ERROR": 0, "BL1_RESET_CTRL": 0x10F, "BL1_PCR2": PCR2},
        same_in_report=[("BL1_PCR0", "BL1_BL0_PCR0")],
    )


@pytest.mark.parametrize(
    "kw,message",
    [
        ({"expect_status": ["RELEASED", "STARTED"]}, "not found in order"),
        ({"forbid_status": ["CPU_CTRL_ACCESS"]}, "forbidden SEP BL1 status"),
        ({"expect_smc": ["SMC BL1 done", "SMC BL1"]}, "SMC console line"),
        ({"smc_counts": {"SMC BL1": 2}}, "appeared 1 time"),
        ({"report": {"BL1_RESET_CTRL": 0x10E}}, "BL1_RESET_CTRL=0x0000010f"),
        ({"report": {"BL1_PCR2": bytes(32)}}, "BL1_PCR2="),
        ({"report": {"BL1_DETAIL": 1}}, "no BL1_DETAIL"),
        ({"same_in_report": [("BL1_PCR0", "BL1_PCR2")]}, "differs"),
    ],
)
def test_judge_rejects_each_disagreement(kw, message):
    with pytest.raises(JudgeError, match=message):
        judge_smu_boot(_result(), verdict="PASSED", **kw)


def test_judge_rejects_the_wrong_verdict():
    with pytest.raises(JudgeError, match="FAILED"):
        judge_smu_boot(_result(verdict="FAILED"), verdict="PASSED")
    with pytest.raises(JudgeError, match="PASSED, expected FAILED"):
        judge_smu_boot(_result(), verdict="FAILED")


def test_judge_rejects_a_run_without_bl1_status():
    with pytest.raises(JudgeError, match="no status"):
        judge_smu_boot(_result("[VP] SIMULATION OF THE TEST PASSED\n"), verdict="PASSED")


def test_header_and_address_files_parse(tmp_path):
    header = tmp_path / "h.h"
    header.write_text(
        "#define SEP_BL1_STARTED 0x0101\n#define BL1_DETAIL_X 0x2u // c\n"
        "#define SEP_BL1_TEST_PASS_CODE 0xACAFACA1\n#define OTHER 3\n"
    )
    assert header_defines(header, "SEP_BL1_") == {
        "SEP_BL1_STARTED": 0x101,
        "SEP_BL1_TEST_PASS_CODE": 0xACAFACA1,
    }
    assert header_defines(header, "BL1_DETAIL_") == {"BL1_DETAIL_X": 2}
    addrs = tmp_path / "a.txt"
    addrs.write_text("SEP_RING 0x4015f7f4\nSMC_SRAM 0x40060000\n")
    assert read_addresses(addrs) == {"SEP_RING": 0x4015F7F4, "SMC_SRAM": 0x40060000}
