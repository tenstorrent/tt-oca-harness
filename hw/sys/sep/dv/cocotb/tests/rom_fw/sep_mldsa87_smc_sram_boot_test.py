# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Secondary chiplet: a PQC-only manifest in SMC SRAM boots after an ML-DSA-87 verify.

The testcase writes ``oca_mldsa87_boot.bin`` into SMC SRAM, so the manifest the SMC
publishes at 0x1000 is an OCA-PQC manifest enforcing the PQC class only (0x05) under ROM
PQC slot 8, with its payload at its payload_offset. With ``STRAPS_LO[25]`` clear and the
part in PROD, the ROM takes the secondary arm, makes its one manifest attempt, verifies
the ML-DSA-87 signature on Adams Bridge and hands off to BL1. It reports the same
SIGNATURE_VALIDATED and sig_classes 0x02 words as the SPI boot.
"""

from __future__ import annotations

import cocotb
import pyuvm
from env import sep_manifest_mutate as mm
from env import sep_oca_console as oc
from env.sep_efuse_image import LC_PROD, SepEfuseImage
from env.sep_esrc_noise import esrc_noise_task
from rom_fw.sep_mldsa87_boot_base import MLDSA87_IMAGE, PQC_ACCEPTED
from rom_fw.sep_secondary_chiplet_base import (
    ALL_FAILED,
    DEFAULT_MANIFEST_OFFSET,
    SMC_SRAM_BASE,
    sep_secondary_chiplet_base,
)

_PQC_MAGIC = b"OCAP"
_PQC_ONLY = mm.SECURE_BOOT_ENFORCED_BIT | mm.SECURE_BOOT_PQC_BIT
_ACCEPT_MARKERS = (
    "OCA_BODY=0x00009000",
    "PUBK_SEL=0x00000008",
    "PUBK_AUTHORIZED",
    "MLDSA_VERIFY_OK",
    "MANIFEST_OK",
    "PAYLOAD_OK",
    "BL1_COPIED",
    "BL1_JUMP=",
)
# Printed by BL1 after the handoff and by nothing in the ROM.
_BL1_MARKER = "FUSE_CHK"
_NOT_PQC = ("RSA_EXEC", "RSA_VERIFY_OK", "SBOOT_OFF")


def _is_subsequence(want: list[int], seq: list[int]) -> bool:
    it = iter(seq)
    return all(any(w == s for s in it) for w in want)


@pyuvm.test()
class sep_mldsa87_smc_sram_boot_test(sep_secondary_chiplet_base):
    """Secondary arm + a PQC-only manifest in SMC SRAM -> ML-DSA-87 verify -> BL1."""

    manifest_offset = DEFAULT_MANIFEST_OFFSET
    expect_boot = True
    # The ML-DSA-87 verify adds about 1.3M cycles to a classical secure boot.
    max_run_cycles = 12_000_000
    extra_required = _ACCEPT_MARKERS + (_BL1_MARKER,)
    extra_forbidden = ("MANIFEST_ERR=", ALL_FAILED, "MANIFEST_BOOT_FAIL=") + _NOT_PQC

    def build_efuse_image(self):
        image = SepEfuseImage().set_lc_state(LC_PROD)
        for field in ("SBOOT_DIS", "CHIPLET_PUBK_REVOKE", "BL1_VERSION", "SIP_DIS", "SYS_DIS"):
            assert image.field_int(field) == 0, f"eFuse {field} is not clean"
        return image

    def prepare_smc_mem(self) -> None:
        smc_mem = self.cfg.smc_mem
        assert smc_mem is not None, "the rom_boot target did not bind its SMC responder"
        self._image = MLDSA87_IMAGE.read_bytes()
        smc_mem.write(SMC_SRAM_BASE, self._image)

    def check_smc_image(self) -> None:
        assert "sep_smc_mem_hex" not in cocotb.plusargs, (
            "+sep_smc_mem_hex preloads a second SMC image; this testcase writes the only "
            "image the ROM may read"
        )
        got = bytearray(self.cfg.smc_mem.read(SMC_SRAM_BASE, len(self._image)))
        assert got == self._image, (
            f"SMC SRAM at 0x{SMC_SRAM_BASE:08x} does not hold {MLDSA87_IMAGE.name}"
        )
        magic = bytes(got[self.manifest_offset : self.manifest_offset + 4])
        assert magic == _PQC_MAGIC, (
            f"SMC SRAM offset 0x{self.manifest_offset:x} holds {magic!r}, not {_PQC_MAGIC!r}"
        )
        assert mm.slot_base("primary") == self.manifest_offset, (
            f"the image's primary manifest is at 0x{mm.slot_base('primary'):x}, not at the "
            f"published offset 0x{self.manifest_offset:x}"
        )
        control = mm.secure_boot_control(got, "primary")
        assert control == _PQC_ONLY, (
            f"primary secure_boot_control is 0x{control:02x}; this test needs a PQC-only manifest"
        )
        self.logger.info(
            "CHK-SMC-IMAGE: %s, 0x%x bytes at 0x%08x, published manifest %r, "
            "secure_boot_control 0x%02x",
            MLDSA87_IMAGE.name,
            len(got),
            SMC_SRAM_BASE,
            magic,
            control,
        )

    async def run_scenario(self) -> None:
        # +esrc_noise_force only routes the port; the entropy checks need a driver on it.
        cocotb.start_soon(esrc_noise_task(cocotb.top, logger=self.logger))
        await super().run_scenario()

    def check_outcome(self, console, status_seq, fw_done, fw_pass) -> None:
        attempts = oc.split_attempts(console)
        assert [a.src for a in attempts] == [SMC_SRAM_BASE + self.manifest_offset], (
            f"slot attempts read {[hex(a.src) for a in attempts]}, expected one at the "
            f"published address. Console: {console}"
        )
        oc.assert_attempt(
            attempts[0],
            error=None,
            stage="accepted",
            ordered=_ACCEPT_MARKERS + (_BL1_MARKER,),
            absent=_NOT_PQC,
        )
        assert fw_done and fw_pass, (
            f"firmware did not report PASS (done={fw_done}, pass={fw_pass}); the valid "
            f"PQC manifest must reach BL1. cold_scratch[1]: {[hex(v) for v in status_seq]}"
        )
        assert _is_subsequence(PQC_ACCEPTED, status_seq), (
            f"cold_scratch[1] does not contain {[hex(v) for v in PQC_ACCEPTED]} in order; "
            f"observed {[hex(v) for v in status_seq]}"
        )
        self.logger.info(
            "CHK-SECONDARY-PQC-BOOT PASS: one attempt at 0x%08x, MLDSA_VERIFY_OK, BL1 spoke, "
            "status %s",
            SMC_SRAM_BASE + self.manifest_offset,
            [hex(v) for v in PQC_ACCEPTED],
        )
