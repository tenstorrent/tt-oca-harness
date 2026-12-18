# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

"""Signature posture on sep-vp: the device's ``REQUIRED_ALGS`` demand under secure boot.

``REQUIRED_ALGS.chiplet_algs`` names the signature cohort the device demands of the ROOT
key: bit 0 classical, bit 1 PQC. The ROM reads it only when secure boot is in effect,
and a manifest that lacks a demanded class is refused with
``SIGNATURE_COHORT_REQUIRED``. Secure boot is in effect on PROD with ``SECURE_BOOT_DIS``
clear, and on any part whose manifest sets the secure-boot flag; every signed image here
sets it, and the unsigned image does not.

The matrix crosses ``chiplet_algs`` 0..3 with the classical, PQC-only, hybrid and
unsigned images on three fuse postures: PROD, TEST_DEV, and PROD with
``SECURE_BOOT_DIS``. Each preload is written per case and staged as the complete fuse
image, because the model has no parameter for ``REQUIRED_ALGS`` or for lock bits above
31. The reserved-bit and read-lock halts use the DV configs of the same names.

Every case first asserts the ROM's own ``LC=`` line, so a preload the model did not
apply fails here rather than passing for another reason.
"""

import re

import dv_env
import pytest
from sepvp import paths
from sepvp.harness import SEP_STATUS_ERROR_RE
from shared import spawn_primary

pytestmark = pytest.mark.bootcode

TIMEOUT = 180

mm = dv_env.load("sep_manifest_mutate")

CONFIGS = paths.OCAH_ROOT / "hw/sys/sep/dv/tb/efuse_preloads/efuse_configurations"
RSVD = CONFIGS / "sep_efuse_lc_prod_required_algs_rsvd.toml"
LOCKED = CONFIGS / "sep_efuse_lc_prod_required_algs_locked.toml"
SBOOT_DIS_PQC = CONFIGS / "sep_efuse_lc_prod_sboot_dis_required_algs_pqc.toml"

COHORT_ERR = mm.boot_err("OCA_FAIL_SIGNATURE_COHORT_REQUIRED")
UNSIGNED_ERR = mm.boot_err("OCA_FAIL_SIGNATURE_CLASS_CONTROL")
BACKUP_SRC = f"MANIFEST_SRC=0x{mm.BACKUP_MANIFEST_OFFSET:08x}"
POSTURE_HALT = int(
    re.search(
        r"ROM_ERR_SIGNATURE_POSTURE = (0x[0-9A-Fa-f]+)u",
        (paths.BOOTCODE_DIR / "include" / "errors.h").read_text(),
    ).group(1),
    16,
)

CLASSICAL = 0x1
PQC = 0x2
# (image key, the classes its signatures carry; None for the unsigned image)
IMAGES = {
    "classical": ("signed", CLASSICAL),
    "pqc": ("mldsa87", PQC),
    "hybrid": ("hybrid", CLASSICAL | PQC),
    "unsigned": ("unsigned", None),
}
# (LC byte, LC name the ROM prints, SECURE_BOOT_DIS, secure boot in effect by the fuses)
POSTURES = {
    "prod": (0xE1, "PROD", 0, True),
    "test_dev": (0xF0, "TEST_DEV", 0, False),
    "prod_sboot_dis": (0xE1, "PROD", 1, False),
}


def _preload(tmp_path, posture, algs):
    """A preload with the posture's lifecycle and SECURE_BOOT_DIS, and ``algs`` demanded."""
    lc, _name, sboot_dis, _enforced = POSTURES[posture]
    path = tmp_path / f"{posture}_algs{algs}.toml"
    path.write_text(
        "[LC_STATE]\n"
        "  [LC_STATE.fields.lc_state]\n"
        f"  value = {lc:#x}\n"
        "[SBOOT_DIS]\n"
        "  [SBOOT_DIS.fields.disable_secure_boot]\n"
        f"  value = {sboot_dis}\n"
        "[REQUIRED_ALGS]\n"
        "  [REQUIRED_ALGS.fields.chiplet_algs]\n"
        f"  value = {algs:#x}\n"
    )
    return path


def _expect_boots(t, algs, enforced):
    """The primary validates and hands off; the demand is read only under secure boot."""
    errors = [SEP_STATUS_ERROR_RE, "MANIFEST_BACKUP"]
    if enforced:
        t.expect(f"REQUIRED_ALGS_ROOT=0x{algs:08x}", error_patterns=errors, timeout=TIMEOUT)
        t.expect_status("SEP_MSG_MANIFEST_VALIDATED", type="INFO", timeout=TIMEOUT)
    else:
        errors += ["REQUIRED_ALGS_ROOT=", "MLDSA_VERIFY_OK", "RSA_EXEC"]
        t.expect_status("SEP_MSG_MANIFEST_VALIDATED", type="INFO", timeout=TIMEOUT)
        t.expect("SBOOT_OFF", error_patterns=errors, timeout=TIMEOUT)
    t.expect_status("SEP_MSG_STARTING_BL1", type="INFO", timeout=TIMEOUT)


def _expect_refused(t, per_slot, code):
    """Both slots refused with ``code``, then the terminal ERROR naming it."""
    errors = [SEP_STATUS_ERROR_RE, "MANIFEST_OK", "BL1_JUMP="]
    for _slot in ("primary", "backup"):
        for marker in per_slot:
            t.expect(marker, error_patterns=errors, timeout=TIMEOUT)
        t.expect(rf"MANIFEST_ERR=0x{code:08x}", error_patterns=errors, timeout=TIMEOUT)
    t.expect_status(mm.rom_status_name_for_result(code), type="ERROR", timeout=TIMEOUT)


def _case_ids():
    return [(posture, algs, image) for posture in POSTURES for algs in range(4) for image in IMAGES]


@pytest.mark.parametrize(
    "posture,algs,image",
    _case_ids(),
    ids=[f"{p}-algs{a}-{i}" for p, a, i in _case_ids()],
)
def test_required_algs_matrix(vp, bootcode_elf, oca_images, tmp_path, posture, algs, image):
    """A signed manifest boots only if it carries every demanded class; unsigned boots
    only when secure boot is not in effect, whatever the demand."""
    key, classes = IMAGES[image]
    _lc, lc_name, _sboot_dis, fuse_enforced = POSTURES[posture]
    enforced = fuse_enforced or classes is not None
    t = spawn_primary(
        vp,
        bootcode_elf,
        oca_images[key],
        _preload(tmp_path, posture, algs),
        f"oca_posture_{posture}_algs{algs}_{image}",
        TIMEOUT,
    )
    t.expect(rf"LC={lc_name}\b", timeout=TIMEOUT)
    if classes is None and enforced:
        _expect_refused(t, (), UNSIGNED_ERR)
    elif classes is not None and algs & ~classes:
        _expect_refused(t, (f"REQUIRED_ALGS_ROOT=0x{algs:08x}",), COHORT_ERR)
    else:
        _expect_boots(t, algs, enforced)
    t.close()


@pytest.mark.parametrize("posture", ["test_dev", "prod_sboot_dis"])
def test_manifest_cohort_demand_ignored_without_secure_boot(
    vp, bootcode_elf, oca_images, tmp_path, posture
):
    """An unsigned manifest that demands both classes itself boots when secure boot is not
    in effect: its posture fields are not read."""
    buf = bytearray(oca_images["unsigned"].read_bytes())
    for slot in ("primary", "backup"):
        mm.set_field_int(buf, slot, "signature_cohort_enforce", CLASSICAL | PQC)
    image = tmp_path / "unsigned_cohort_demand.bin"
    image.write_bytes(bytes(buf))
    t = spawn_primary(
        vp,
        bootcode_elf,
        image,
        _preload(tmp_path, posture, PQC),
        f"oca_posture_manifest_demand_{posture}",
        TIMEOUT,
    )
    t.expect(rf"LC={POSTURES[posture][1]}\b", timeout=TIMEOUT)
    _expect_boots(t, PQC, enforced=False)
    t.close()


def test_pqc_demand_without_secure_boot(vp, bootcode_elf, oca_images):
    """PQC demanded with secure boot not in effect: the unsigned manifest boots, and a
    classical-only manifest that sets the secure-boot flag is refused."""
    t = spawn_primary(
        vp, bootcode_elf, oca_images["unsigned"], SBOOT_DIS_PQC, "oca_posture_s4_unsigned", TIMEOUT
    )
    t.expect(r"LC=PROD\b", timeout=TIMEOUT)
    _expect_boots(t, PQC, enforced=False)
    t.close()

    t = spawn_primary(
        vp, bootcode_elf, oca_images["signed"], SBOOT_DIS_PQC, "oca_posture_s4_classical", TIMEOUT
    )
    t.expect(r"LC=PROD\b", timeout=TIMEOUT)
    _expect_refused(t, (f"REQUIRED_ALGS_ROOT=0x{PQC:08x}",), COHORT_ERR)
    t.close()


@pytest.mark.parametrize(
    "otp,raw", [(RSVD, 0x4), (LOCKED, 45)], ids=["reserved_bit", "read_locked"]
)
def test_unreadable_demand_halts(vp, bootcode_elf, oca_images, otp, raw):
    """A reserved cohort bit or a read-locked REQUIRED_ALGS halts on the first slot:
    the demand is unknown, and no other slot can resolve it."""
    t = spawn_primary(
        vp, bootcode_elf, oca_images["signed"], otp, f"oca_posture_halt_{otp.stem}", TIMEOUT
    )
    t.expect(r"LC=PROD\b", timeout=TIMEOUT)
    errors = ["MANIFEST_BACKUP", BACKUP_SRC, "MANIFEST_ERR=", "MANIFEST_OK"]
    t.expect_status("SEP_MSG_SIGNATURE_POSTURE_INVALID", type="ERROR", timeout=TIMEOUT)
    t.expect(rf"\bINFO_EXT\s+0x{raw:04x}\b", error_patterns=errors, timeout=TIMEOUT)
    t.expect(rf"\bERROR\s+0x{POSTURE_HALT:04x}\b", error_patterns=errors, timeout=TIMEOUT)
    t.close()
