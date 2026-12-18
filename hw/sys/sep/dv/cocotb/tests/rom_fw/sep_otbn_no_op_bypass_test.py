# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An OTBN that never executed must not report a verified signature.

The OTBN RSA application uses one DMEM buffer (``inout``, DMEM ``0x600``) for both the
signature and the modexp result. If OTBN never runs, ``verify_pkcs1_v15()`` compares the
signature against itself, and ``STATUS`` (IDLE) and ``ERR_BITS`` (0) cannot show it. The
test writes the literal PKCS#1 v1.5 block (``forge_pkcs1_signature()``) into both slots and
``+sep_otbn_cmd_drop`` holds ``reg2hw.cmd.qe`` low, so OTBN ignores every command.

The ROM must refuse the image (SEP-ROM-SB-120): ``otbn_execute()`` requires
``INTR_STATE.done`` after ``CMD``, so the ROM prints ``OTBN_NOT_STARTED`` then
``RSA_EXEC_FAIL``. ``RSA_VERIFY_OK`` is forbidden. The second refusal layer,
``RSA_INOUT_UNCHANGED`` (``rsa_verify.c``), is not reached and is not forbidden. The
signature is outside the signed region, so the manifest hash still matches.

A command that never landed is an OTBN fault, not a bad signature, and the backup is
verified by the same engine, so the ROM halts on the first slot: ERROR
``SEP_MSG_CRYPTO_HW_FAULT``, INFO_EXT ``ROM_ENGINE_OTBN``, INFO_EXT ``OTBN_ERR_NOT_STARTED``,
then ``ROM_ERR_CRYPTO_HW_FAULT_OTBN`` with ``fw_pass == 0`` in cold_scratch[0]. It must not
report the slot as refused or read the backup. Both slots are still forged, so a ROM that
fell over to the backup would also end in FAIL; the status words and the absent
``MANIFEST_BACKUP`` tell the two apart.

With ``+sep_otbn_genuine_signature`` the image keeps its real signatures. The dropped
command must still end in the same OTBN fault halt, so the halt follows from the engine
and not from the forged block.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import RisingEdge
from env import sep_manifest_mutate as mm
from env import sep_oca_console as oc
from env.sep_efuse_image import LC_TEST_DEV, SepEfuseImage
from env.sep_esrc_noise import esrc_noise_task
from env.sep_rom_console import log_scratch_cold, rom_console_task
from env.sep_verdict import decode_verdict
from rom_fw.sep_mldsa87_boot_base import c_value, msg, status_word
from sep_base_test import sep_base_test
from sep_reg_meta import sym

_SEP_ROOT = str(Path(__file__).resolve().parents[4])
_FW_DIR = os.path.join(_SEP_ROOT, "bootrom", "prod", "build")
_SECURE_FLASH_IMAGE = os.path.join(_SEP_ROOT, "bootrom", "prod", "build", "oca_secure_boot.bin")
_ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")

# Must appear: the ROM reached the verifier, and the verifier refused because
# the block never started.
_RSA_EXEC = "RSA_EXEC"
_OTBN_NOT_STARTED = "OTBN_NOT_STARTED"
_RSA_EXEC_FAIL = "RSA_EXEC_FAIL"

# Must NOT appear: the signature was accepted. This single marker is the bypass.
_RSA_VERIFY_OK = "RSA_VERIFY_OK"
# Must NOT appear: the ROM went on to trust the manifest or hand off to BL1.
_DOWNSTREAM_MARKERS = ("MANIFEST_OK", "BL1_COPIED", "PRE_JUMP", "BL1_JUMP=")
# Must NOT appear: secure boot was skipped, so the verifier under test was never
# the thing deciding this boot.
_SBOOT_OFF = "SBOOT_OFF"
# Must NOT appear: the fault was treated as a refused slot and the backup was tried.
_FAILOVER_MARKERS = (
    "MANIFEST_ERR=",
    "MANIFEST_BACKUP",
    f"MANIFEST_SRC=0x{mm.BACKUP_MANIFEST_OFFSET:08x}",
)

# The OTBN fault halt, in order, once ring-invalid words are dropped.
_FAULT_SEQUENCE = [
    status_word("ERROR", msg("CRYPTO_HW_FAULT")),
    status_word("INFO_EXT", c_value("errors.h", "ROM_ENGINE_OTBN")),
    status_word("INFO_EXT", c_value("otbn_driver.h", "OTBN_ERR_NOT_STARTED") & 0xFFFF),
    status_word("ERROR", c_value("errors.h", "ROM_ERR_CRYPTO_HW_FAULT_OTBN")),
]
_RING_INVALID = status_word("ERROR", msg("STATUS_REPORTING_INVALID"))
_SLOT_REFUSED = status_word("ERROR", msg("MANIFEST_LOAD_FAILED"))

# Two slots, each refused before any modexp runs, so no RSA arithmetic happens
# at all -- but the ROM self-hash, both manifest hashes and the payload hashing
# still do. Same budget as the other two-slot terminal testcases.
_MAX_RUN_CYCLES = 24_000_000
_PROGRESS_EVERY = 500_000
_QUIESCE_CYCLES = 20_000


@pyuvm.test()
class sep_otbn_no_op_bypass_test(sep_base_test):
    """Forge a PKCS#1 block, drop OTBN's command, require the boot to refuse it."""

    build_env = False
    rom_build_dir = _FW_DIR
    flash_image = _SECURE_FLASH_IMAGE

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        """Plant the self-verifying signature in both slots, unless the run keeps the real ones."""
        if cocotb.plusargs.get("sep_otbn_genuine_signature") is not None:
            self.logger.info("CHK-FORGERY SKIPPED: both slots keep their real signatures")
            return buf
        for slot in ("primary", "backup"):
            block = mm.forge_pkcs1_signature(buf, slot)
            base = mm.slot_base(slot)
            digest = bytes(mm.manifest_hash_field(buf, base)[:32])
            # Show the planted block is the structure the ROM checks for, not
            # merely "some bytes we changed". Without this the test could pass
            # against a ROM that rejects the image for an unrelated reason.
            # 19 B of DigestInfo and the 32 B digest trail the 0x00 separator,
            # so the separator is at [-52] and DigestInfo occupies [-51:-32].
            assert block[:2] == b"\x00\x01", f"{slot}: PKCS#1 header not planted"
            assert block[-32:] == digest, f"{slot}: block does not carry the manifest hash"
            assert block[-52] == 0x00, f"{slot}: missing the DigestInfo separator"
            assert block[-51:-32] == bytes.fromhex("3031300d060960864801650304020105000420"), (
                f"{slot}: DigestInfo is not the SHA-256 OID the ROM checks for"
            )
            assert all(b == 0xFF for b in block[2:-52]), f"{slot}: padding is not all 0xFF"
            self.logger.info(
                "CHK-FORGERY PASS: %s signature replaced with a %d B PKCS#1 v1.5 "
                "block over manifest_hash=%s...",
                slot,
                len(block),
                digest[:8].hex(),
            )
        return buf

    async def run_scenario(self) -> None:
        dut = cocotb.top
        from ocah_spi_vip import OcahSpiFlash

        # The signature path calls ENTROPY_PREREQ() before OTBN, so the ROM
        # brings the real ESRC -> CSRNG -> EDN chain up; the ring oscillators do
        # not self-oscillate in simulation and the health test would stop the
        # boot before the verifier this testcase is about.
        cocotb.start_soon(esrc_noise_task(dut, logger=self.logger))

        # Guard the stimulus. Without the plusarg OTBN executes normally, the
        # forged signature fails the real modexp, and the run would end terminal
        # for a completely different reason while still looking green.
        assert cocotb.plusargs.get("sep_otbn_cmd_drop") is not None, (
            "+sep_otbn_cmd_drop is not set: OTBN would execute, and this testcase "
            "would prove nothing about a command that never landed"
        )

        # TEST_DEV, built explicitly rather than through select_efuse_image():
        # no preload plusarg is passed, and the fallback there is a seeded random
        # image. Secure boot is in force regardless of lifecycle because the
        # packed manifest sets secure_boot_control, which is what lets this
        # testcase reach the verifier without a PROD preload.
        efuse_img = SepEfuseImage()
        efuse_img.set_lc_state(LC_TEST_DEV)
        self.write_efuse_image(efuse_img)

        console: list[str] = []
        cocotb.start_soon(rom_console_task(self.logger, sink=console))

        for src, dst in (
            (os.path.join(self.rom_build_dir, "boot_rom.itcm.hex"), "sep_itcm.hex"),
            (os.path.join(self.rom_build_dir, "boot_rom.dtcm.hex"), "sep_dtcm.hex"),
        ):
            if not os.path.isfile(src):
                raise FileNotFoundError(f"ROM image not found: {src}")
            shutil.copyfile(src, os.path.join(os.getcwd(), dst))

        async def _load_tcm() -> None:
            dut.tcm_load_i.value = 1
            await RisingEdge(dut.clk_i)
            await RisingEdge(dut.clk_i)
            dut.tcm_load_i.value = 0

        with open(self.flash_image, "rb") as fh:
            img = bytearray(fh.read())
        flash = OcahSpiFlash(
            dut.spi_cs_n_o,
            dut.spi_sck_o,
            mosi=dut.spi_mosi_o,
            miso=dut.spi_miso_i,
            name="sep_otbn_no_op_flash",
        )
        flash.preload(bytes(self.mutate_flash_image(img)))
        await flash.start()

        status_seq: list[int] = []
        last_status = None
        fw_done = False
        fw_pass = 0
        retired = 0
        last_log = 0
        post_status_moved = False
        post_console: list[str] = []
        try:
            await self.bring_up_cpu_boot(
                _ROM_BASE >> 1,
                pre_reset_hook=_load_tcm,
                run_pulse_cycles=40,
            )
            for cycle in range(_MAX_RUN_CYCLES):
                await RisingEdge(dut.clk_i)
                probe = self.rd(dut.scratch_cold_probe_o)
                status = (probe >> 32) & 0xFFFF_FFFF
                if status != last_status:
                    last_status = status
                    status_seq.append(status)
                if self.rd(dut.cpu_trace_valid_o):
                    retired += 1
                verdict = decode_verdict(probe)
                if verdict is not None:
                    fw_done = True
                    fw_pass = verdict[1]
                    self.logger.info(
                        "ROM signalled completion at cycle %d, pass=%d", cycle, fw_pass
                    )
                    break
                if cycle - last_log >= _PROGRESS_EVERY:
                    last_log = cycle
                    self.logger.info(
                        "otbn no-op poll cyc=%d status=0x%08x retired=%d lines=%d",
                        cycle,
                        status,
                        retired,
                        len(console),
                    )

            if fw_done:
                console_len_at_done = len(console)
                for _ in range(_QUIESCE_CYCLES):
                    await RisingEdge(dut.clk_i)
                    probe = self.rd(dut.scratch_cold_probe_o)
                    if ((probe >> 32) & 0xFFFF_FFFF) != last_status:
                        post_status_moved = True
                        break
                post_console = console[console_len_at_done:]
        finally:
            await flash.stop()
            log_scratch_cold(self.logger)

        status_hex = [hex(v) for v in status_seq]
        self.logger.info("cold_scratch[1] sequence: %s", status_hex)
        self.logger.info("ROM console: %s", console)

        assert retired, "core retired no instructions; the ROM never ran"

        # CHK-OTBN-REACHED: the ROM got as far as asking OTBN to run. Without
        # this the refusal below could be any earlier rejection, and the
        # verifier would be untested.
        assert any(_RSA_EXEC in line for line in console), (
            f"ROM never printed {_RSA_EXEC}: it never reached the modexp, so this "
            f"run says nothing about an OTBN that did not start. Console: {console}"
        )
        assert not any(_SBOOT_OFF in line for line in console), (
            f"ROM printed {_SBOOT_OFF}: secure boot was skipped, so the signature "
            f"was never going to be checked. Console: {console}"
        )
        self.logger.info("CHK-OTBN-REACHED PASS: %s emitted, secure boot in force", _RSA_EXEC)

        # CHK-OTBN-NOT-STARTED: the driver noticed the command never landed.
        # STATUS and ERR_BITS cannot show this; INTR_STATE.done is the only
        # signal that separates "finished" from "never ran".
        assert any(_OTBN_NOT_STARTED in line for line in console), (
            f"ROM never printed {_OTBN_NOT_STARTED}: otbn_execute() accepted a "
            f"command OTBN never ran. Console: {console}"
        )
        assert any(_RSA_EXEC_FAIL in line for line in console), (
            f"ROM never printed {_RSA_EXEC_FAIL}: the failed execution did not "
            f"propagate out of rsa_3072_verify(). Console: {console}"
        )
        self.logger.info("CHK-OTBN-NOT-STARTED PASS: %s then %s", _OTBN_NOT_STARTED, _RSA_EXEC_FAIL)

        # CHK-OTBN-NO-BYPASS: the whole point. A forged PKCS#1 block sat in the
        # shared inout buffer and the ROM did not report it as a verified
        # signature.
        assert not any(_RSA_VERIFY_OK in line for line in console), (
            f"ROM printed {_RSA_VERIFY_OK} with OTBN commands dropped: it verified "
            f"the attacker's own bytes against themselves. Console: {console}"
        )
        for marker in _DOWNSTREAM_MARKERS:
            assert not any(marker in line for line in console), (
                f"ROM printed {marker}: it trusted a manifest whose signature was "
                f"never checked. Console: {console}"
            )
        self.logger.info(
            "CHK-OTBN-NO-BYPASS PASS: no %s, none of %s",
            _RSA_VERIFY_OK,
            ", ".join(_DOWNSTREAM_MARKERS),
        )

        # CHK-OTBN-FAULT-HALT: the ROM halted on the OTBN fault in the first slot,
        # rather than refusing the slot and trying the backup.
        for marker in _FAILOVER_MARKERS:
            assert not any(marker in line for line in console), (
                f"ROM printed {marker}: it treated an OTBN that never ran as a bad "
                f"signature and went on. Console: {console}"
            )
        rsa_execs = oc.count(console, _RSA_EXEC)
        assert rsa_execs == 1, (
            f"{_RSA_EXEC} printed {rsa_execs} times, expected once for the primary. "
            f"Console: {console}"
        )
        words = [w for w in status_seq if w != _RING_INVALID]
        assert words[-len(_FAULT_SEQUENCE) :] == _FAULT_SEQUENCE, (
            f"cold_scratch[1] does not end in {[hex(w) for w in _FAULT_SEQUENCE]}; "
            f"observed {[hex(w) for w in words]}"
        )
        assert _SLOT_REFUSED not in words, (
            f"cold_scratch[1] carried MANIFEST_LOAD_FAILED; observed {[hex(w) for w in words]}"
        )
        self.logger.info(
            "CHK-OTBN-FAULT-HALT PASS: %s, no failover",
            [hex(w) for w in _FAULT_SEQUENCE],
        )

        # CHK-OTBN-TERMINAL: the halt is terminal, and the ROM stopped.
        assert fw_done, (
            f"ROM never signalled completion within {_MAX_RUN_CYCLES} cycles; "
            f"cold_scratch[1] observed {status_hex}"
        )
        assert not fw_pass, "ROM signalled PASS on an image whose signature was never verified"
        assert not post_status_moved, (
            "cold_scratch[1] moved on after the terminal verdict, so the ROM "
            "reported the failure and then continued"
        )
        assert not post_console, f"ROM kept printing after the verdict: {post_console}"
        self.logger.info(
            "CHK-OTBN-TERMINAL PASS: mailbox FAIL (fw_pass=0), quiet for %d cycles",
            _QUIESCE_CYCLES,
        )
