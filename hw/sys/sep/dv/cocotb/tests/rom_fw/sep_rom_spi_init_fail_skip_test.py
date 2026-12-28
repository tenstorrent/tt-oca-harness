# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A failed SPI controller bring-up on an SPI boot is not fatal: the primary slot is skipped and the backup boots.

rom.adoc, Primary / Secondary Strap Handling:

    [SEP-ROM-STRAP-020] SPI controller initialization failure in `BOOT_MODE_SPI` shall not be
    immediately fatal: the failure is recorded and the manifest retry loop skips the primary slot
    attempt (falling through to the backup-slot logic, which re-initializes the transport,
    <<sec:retry>>). Boot fails only when no slot yields a valid manifest+payload.

    tbl:boot_modes: `primary_chiplet` 1, `boot_recovery` 0: `BOOT_MODE_SPI` (1), "SPI NOR flash;
    SPI controller initialized (<<sec:spi>>); bank retry available."

    fig:boot_mode_branch: `BOOT_MODE_SPI`, "boot_flash_init() (failure is non-fatal: primary slot
    is skipped)"

rom.adoc, Retry and Backup Bank:

    [SEP-ROM-RETRY-010] ... with the strap clear, primary (`0x1000`) then backup (`0x41000`)

    [SEP-ROM-RETRY-020] When SPI controller initialization failed (SEP-ROM-STRAP-020), the
    first-ordered slot shall be skipped and the transport re-initialized for the fallback attempt.

    fig:retry_backup_sm: "spi_status != 0 (skip first slot)" from the start state, then
    "attempt slot B", then "full chain passes" to "one-shot stages: demotion, fuse locks,
    measurement, hand-off".

rom.adoc, which says where each word and read lies:

    tbl:flash_layout and the slot windows: the backup manifest is at `0x41000`; "The ROM's
    readable window for a slot runs from its manifest to the end of that slot." SEP-ROM-SPI-020:
    "the flash range must lie entirely within the primary or backup slot window".

    tbl:stage_trace, in emission order: [S20] `DMA_INIT_CHECK` (DEBUG); [S21] `BOOT_MODE`
    (DEBUG); `PRIMARY_CHIPLET` / `SECONDARY_CHIPLET` / `BOOT_RECOVERY`; `ROTATE_UPDATE` →
    `INFO_EXT`; `SPI_INIT_CHECK` (DEBUG), failure column "SPI bring-up failure recorded
    (`ROM_ERR_SPI_INIT_FAILED` class), slot skipped"; SMC coordination `SMC_COORD_CHECK` (DEBUG);
    [S23] `MANIFEST_LOAD_START` (per attempt).

    tbl:status_types: `ERROR` `0x0F` "Fatal; last word before the ROM parks."

    [SEP-ROM-STAT-010] ... degrade gracefully on an invalid ring (report
    `STATUS_REPORTING_INVALID` on the scratch channel; ...)

    tbl:status_channels, verdict scratch `cold_scratch[0]`: "`0xDEADBEEF` FAIL from
    `rom_err_fail()` or a trap handler; after hand-off, whatever BL1 writes (`0xACAFACA1` PASS or
    `0xDEADBEEF` FAIL in DV)."

    Bounded waits: "The remaining waits are bounded too and fail through their callers' error
    paths: the OpenTitan SPI host polls, ..."

Status words are STATUS_ENCODE(type, 1 = BL0, code), codes from the registry
include/status_values.h (SEP-ROM-STAT-030). The SPI boot uses the unsigned image and the flash
model of `sep_rom_spi_retry_exhaust_test`; rotate_update is clear, so the first-ordered slot is
the primary. Each flash frame is matched to the chip-select assertion of the same index.

DV shortcuts, both from the [S20] DMA_INIT_CHECK word, which follows the [S17] ROM self-hash,
to the SMC_COORD_CHECK word, which follows the [S21] bring-up:

* tb input spi_host_ready_hold_i makes every software read of SPI host STATUS return READY 0,
  so the [S21] bring-up poll expires.
* the ROM bit-flip hook shortens that poll's bound with a parity-keeping flip: the
  upper-immediate load of the bound in the OpenTitan driver's bring-up becomes 0. The shipped
  word is restored before the release, so every later instruction is the shipped ROM's. The
  shipped bound is not executed.

The SPI host register read tap spi_host_reg_rd_probe_o gives the data each STATUS read returned.

* CTRL-BOOT-MODE: between BOOT_MODE and SPI_INIT_CHECK, PRIMARY_CHIPLET, no SECONDARY_CHIPLET or
  BOOT_RECOVERY, and ROTATE_UPDATE followed by INFO_EXT 0.
* CTRL-HOLD: at least one STATUS read before SMC_COORD_CHECK, the first after the raise, and
  every one READY 0.
* CTRL-RELEASE: the release follows the last of those reads and precedes the first STATUS read
  after SMC_COORD_CHECK, which returns READY 1.
* CTRL-BOUND-PATCH: the patched ROM word reads back patched before the first bring-up read and
  shipped before the release.
* CHK-NOT-FATAL ("shall not be immediately fatal"; tbl:status_types `ERROR`; STAT-010): from
  SPI_INIT_CHECK to the hand-off mret, or the end of the run when there is none, no ERROR word on
  cold_scratch[1] other than STATUS_REPORTING_INVALID (0x0F010079), and no 0xDEADBEEF on
  cold_scratch[0].
* CHK-PRIMARY-SKIPPED ("the manifest retry loop skips the primary slot attempt"; RETRY-020 "the
  first-ordered slot shall be skipped"; RETRY-010; [S23] "(per attempt)"): no decoded flash frame
  that carries an address addresses a byte below 0x41000, and a chip-select assertion the leaf
  cannot decode fails the line; exactly one MANIFEST_LOAD_START word, after SMC_COORD_CHECK and
  before the first such frame.
* CHK-BACKUP-BOOT ("Boot fails only when no slot yields a valid manifest+payload";
  fig:retry_backup_sm "attempt slot B" to the hand-off; tbl:status_channels): a decoded frame at
  0x41000 before the hand-off mret, then 0xACAFACA1 on cold_scratch[0].
* OBS-BRINGUP-STATUS and OBS-BRINGUP-CONSOLE: the status words and console lines from
  SPI_INIT_CHECK to the release. OBS-ERROR-CODE: `bl0_state.error_code` at the hand-off mret,
  or the reason it is unreadable where the build does not expose the DCCM arrays to cocotb.
* INFO-ANCHORS: the last STATUS read before SMC_COORD_CHECK and the first read frame in the
  backup slot window, kept on the leaf as last_bringup_read_ps and first_backup_frame_ps.

Partial coverage. Not graded: the transport re-initialization and the zeroing of staged SEP SRAM
before the backup attempt (STRAP-020 "which re-initializes the transport", RETRY-020 "and the
transport re-initialized for the fallback attempt", the cleanup state of fig:retry_backup_sm).
"the failure is recorded": rom.adoc records only fatal codes in `bl0_state.error_code` and names
no channel for `ROM_ERR_SPI_INIT_FAILED`, so `bl0_state.error_code` is OBS. The rotate_update set
case: STRAP-020 and fig:boot_mode_branch skip "the primary slot" while RETRY-020 skips "the
first-ordered slot", the backup with the strap set. A run with no valid slot after the failure;
the value of the bring-up poll bound and the time to reach it; the XIP transport and the PIO
build.
"""

from __future__ import annotations

from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time
from env import sep_manifest_mutate as mm
from env import sep_spi_slot_evidence as ev
from env.sep_chk_log import SepChkLog
from env.sep_esrc_noise import esrc_noise_task
from env.sep_rom_image import rom_flip, rom_parity_keeping_mask, rom_word_with_parity
from env.sep_rom_observer import SepRomObserver
from env.sep_tcm_flip import DCCM_BASE, DCCM_BYTES
from ocah_spi_vip import IN_SCOPE_OPCODES, OcahSpiFlash, OcahSpiOpcode, command_format
from rom_fw.sep_rom_gate_ledger_base import RomImage, dccm_word
from rom_fw.sep_rom_observe_base import ROM_BASE, RUN_PULSE_CYCLES, sep_rom_observe_base
from sep_reg_meta import SPI_CONTROLLER

_FLASH_IMAGE = (
    Path(__file__).resolve().parents[4] / "bootrom" / "prod" / "build" / "oca_non_secure_boot.bin"
)
_VMEM_ARG = "sep_boot_rom_image"
# Stimulus reaction time; each trigger word leads its deadline by thousands of cycles.
_POLL_CYCLES = 8

_HOLD, _RD, _CS = "spi_host_ready_hold_i", "spi_host_reg_rd_probe_o", "spi_cs_n_o"
_STATUS = SPI_CONTROLLER.offset("STATUS")
_READY = SPI_CONTROLLER.field_mask("STATUS", "ready")

_BL0 = 1 << 16
_INFO, _ERROR, _DEBUG, _INFO_EXT = 0x01, 0x0F, 0x80, 0x81
_PRIMARY_CHIPLET = 0x0023
_SECONDARY_CHIPLET = 0x002A
_BOOT_RECOVERY = 0x002B
_STATUS_REPORTING_INVALID = 0x0079
_ROTATE_UPDATE = 0x0090
_DMA_INIT_CHECK = 0x0205
_SPI_INIT_CHECK = 0x0206
_BOOT_MODE = 0x020A
_SMC_COORD_CHECK = 0x020B
_MANIFEST_LOAD_START = 0x0212
_VERDICT_FAIL = 0xDEADBEEF
_VERDICT_PASS = 0xACAFACA1


def _word(kind: int, code: int) -> int:
    return (kind << 24) | _BL0 | code


_INVALID = _word(_ERROR, _STATUS_REPORTING_INVALID)

# OT_SPI_POLL_MAX of the OpenTitan driver; the bring-up loads it as lui rd, hi then addi rd, lo.
_POLL_MAX = 2_000_000
_POLL_HI = (_POLL_MAX + 0x800) >> 12
_LUI = 0x37
_LUI_RD_MASK = 0xFFFF_F07F
_BRINGUP_FN = "ot_apply_profile"

# Commands of the flash model that carry an address; every other in-scope command carries none.
_ADDR_OPS = frozenset(
    int(op)
    for op in OcahSpiOpcode
    if op == OcahSpiOpcode.SECTOR_ERASE or (command_format(op) and command_format(op).addr_lanes)
)
# Flash record reasons that leave the frame's address unknown.
_NO_ADDRESS = ("partial_address", "unknown_opcode", "open_at_stop")

# bl0_state sits at the top of DCCM; size and end_magic are its last two words (tbl:bl0_state).
_DCCM_END = DCCM_BASE + DCCM_BYTES
_ERROR_CODE_OFFSET = 32


def _ps(t: int | None) -> int:
    return -1 if t is None else int(t)


def _hex(v: int | None) -> str:
    return "none" if v is None else f"0x{v:08x}"


def _times_at(changes: list[tuple[int, int]], value: int) -> list[int]:
    """Times at which a watched signal takes value, from its change record."""
    return [t for t, v in changes if v == value]


def _status_reads(changes: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """(time, read data) of each STATUS read on the SPI host register read tap."""
    out = []
    for t, v in changes:
        if v & 1 and (v >> 1) & 0x3F == _STATUS:
            out.append((t, (v >> 7) & 0xFFFF_FFFF))
    return out


@pyuvm.test()
class sep_rom_spi_init_fail_skip_test(sep_rom_observe_base):
    """SPI boot whose [S21] SPI controller bring-up fails while READY reads 0; the backup boots."""

    max_run_cycles = 6_000_000
    required_evidence = ("CHK-NOT-FATAL", "CHK-PRIMARY-SKIPPED", "CHK-BACKUP-BOOT")

    def _bound_patch(self) -> None:
        """Locate the bring-up poll bound load in the loaded image and build its flip."""
        rom_hex = cocotb.plusargs.get(_VMEM_ARG)
        self.log_image_identity("boot_rom", rom_hex)
        img = RomImage(rom_hex)
        lo, hi = img.func(_BRINGUP_FN)
        want = (_POLL_HI << 12) | _LUI
        hits = [pc for pc in range(lo, hi, 4) if img.insn(pc) & _LUI_RD_MASK == want]
        self.patch_pc = hits[0] if len(hits) == 1 else None
        self.patch_reads: dict[str, tuple[int, int]] = {}
        if self.patch_pc is None:
            self.chk.ctrl(
                "BOUND-PATCH",
                False,
                fn=_BRINGUP_FN,
                fn_range=f"0x{lo:08x}..0x{hi:08x}",
                bound_loads=[f"0x{pc:08x}" for pc in hits],
            )
            return
        off = self.patch_pc - ROM_BASE
        self.patch_index = off // 8
        old = img.insn(self.patch_pc)
        self.patch_mask = rom_parity_keeping_mask((old & 0xFFFF_F000) << (32 * (off // 4 % 2)))
        self.image_word = rom_word_with_parity(img.words.get(self.patch_index, 0))
        self.chk.info(
            "BOUND-PATCH",
            pc=f"0x{self.patch_pc:08x}",
            fn=_BRINGUP_FN,
            old=f"0x{old:08x}",
            new=f"0x{old & 0xFFF:08x}",
            shipped_bound=_POLL_MAX,
            patched_bound=_POLL_MAX - (_POLL_HI << 12),
            word=self.patch_index,
            mask=f"0x{self.patch_mask:018x}",
        )

    def _rom_word(self) -> int:
        mem = cocotb.top.u_dut.u_sep_ip_integration.u_sep_boot_rom.mem
        return int(mem[self.patch_index].value)

    async def _flip_bound(self, label: str) -> None:
        await rom_flip(cocotb.top, self.patch_index, self.patch_mask)
        self.patch_reads[label] = (int(get_sim_time("ps")), self._rom_word())

    async def _wait_word(self, obs: SepRomObserver, word: int) -> None:
        seen = 0
        while word not in (w for _, w in obs.status[seen:]):
            seen = len(obs.status)
            await ClockCycles(cocotb.top.clk_i, _POLL_CYCLES)

    async def stimulus(self, obs: SepRomObserver) -> None:
        dut = cocotb.top
        await self._wait_word(obs, _word(_DEBUG, _DMA_INIT_CHECK))
        self.shipped_word = self._rom_word()
        await self._flip_bound("patched")
        self._set_pin(dut, _HOLD, 1)
        self.logger.info("%s=1 at cycle %d", _HOLD, obs.cycle)
        await self._wait_word(obs, _word(_DEBUG, _SMC_COORD_CHECK))
        await self._flip_bound("restored")
        self._set_pin(dut, _HOLD, 0)
        self.logger.info("%s=0 at cycle %d", _HOLD, obs.cycle)
        while not obs.pre_mret:
            await ClockCycles(dut.clk_i, _POLL_CYCLES)
        self.error_code = self._bl0_error_code()

    def _bl0_error_code(self) -> dict:
        try:
            size = dccm_word(_DCCM_END - 8)
        except (AttributeError, ValueError) as exc:
            return {"error_code": f"unreadable ({type(exc).__name__}: {exc})"}
        base = _DCCM_END - size if 0 < size < DCCM_BYTES and size % 4 == 0 else None
        return {
            "base": _hex(base),
            "start_magic": _hex(dccm_word(base) if base is not None else None),
            "end_magic": _hex(dccm_word(_DCCM_END - 4)),
            "error_code": _hex(dccm_word(base + _ERROR_CODE_OFFSET) if base is not None else None),
        }

    async def run_scenario(self) -> None:
        self.chk = SepChkLog(self, self.get_type_name(), self.random_seed())
        dut = cocotb.top
        self._bound_patch()
        if self.patch_pc is None:
            self.chk.finish()
            return
        cocotb.start_soon(esrc_noise_task(dut, logger=self.logger))
        self.write_efuse_image(self.build_efuse_image())
        self.log_image_identity("flash", str(_FLASH_IMAGE))
        image = _FLASH_IMAGE.read_bytes()
        self._image_len = len(image)
        self.shipped_word = None
        self.error_code: dict = {}
        flash = OcahSpiFlash(
            dut.spi_cs_n_o,
            dut.spi_sck_o,
            mosi=dut.spi_mosi_o,
            miso=dut.spi_miso_i,
            name="sep_rom_boot_flash",
        )
        flash.preload(image)
        await flash.start()
        self.obs = obs = SepRomObserver(
            self, keep=lambda _insn: False, tracker=False, watch=(_CS, _HOLD, _RD)
        ).start()
        stim = cocotb.start_soon(self.stimulus(obs))
        try:
            await self.bring_up_cpu_boot(ROM_BASE >> 1, run_pulse_cycles=RUN_PULSE_CYCLES)
            reached = await obs.run_until(self.done, self.max_run_cycles)
        finally:
            stim.cancel()
            self._set_pin(dut, _HOLD, 0)
            t_end = int(get_sim_time("ps"))
            await obs.stop()
            await flash.stop()
            txns = flash.get_transactions()
            self.logger.info(
                "flash transport: %s", ev.summarize(txns, self._image_len, limit=len(txns))
            )
        self.chk.ctrl("RUN-REACHED", reached, cycles=obs.cycle, retired=obs.retired)
        self._grade(obs, txns, t_end)
        self.chk.finish()

    def _grade(self, obs: SepRomObserver, txns: list, t_end: int) -> None:
        chk = self.chk
        status = obs.status
        t_dma = obs.status_t(_word(_DEBUG, _DMA_INIT_CHECK))
        t_bm = obs.status_t(_word(_DEBUG, _BOOT_MODE))
        t_si = obs.status_t(_word(_DEBUG, _SPI_INIT_CHECK))
        t_smc = obs.status_t(_word(_DEBUG, _SMC_COORD_CHECK))
        t_mret = obs.pre_mret[-1].t_ps if obs.pre_mret else None

        s21 = [
            w for t, w in status if None not in (t_bm, t_si) and t_bm < t < t_si and w != _INVALID
        ]
        rot = _word(_INFO, _ROTATE_UPDATE)
        rot_ext = s21[s21.index(rot) + 1] if rot in s21[:-1] else None
        other_mode = [
            f"0x{w:08x}" for w in s21 if w & 0xFFFF in (_SECONDARY_CHIPLET, _BOOT_RECOVERY)
        ]
        chk.ctrl(
            "BOOT-MODE",
            None not in (t_bm, t_si)
            and _word(_INFO, _PRIMARY_CHIPLET) in s21
            and not other_mode
            and rot_ext == _word(_INFO_EXT, 0),
            boot_mode_ps=_ps(t_bm),
            spi_init_check_ps=_ps(t_si),
            s21_words=[f"0x{w:08x}" for w in s21[:12]],
            other_mode_words=other_mode,
            rotate_update_ext=_hex(rot_ext),
        )

        hold = obs.watched[_HOLD]
        t_raise = next(iter(_times_at(hold, 1)), None)
        t_release = next(
            (t for t in _times_at(hold, 0) if t_raise is not None and t > t_raise), None
        )
        reads = _status_reads(obs.watched[_RD])
        bringup = [(t, d) for t, d in reads if t_smc is not None and t < t_smc]
        after = [(t, d) for t, d in reads if t_smc is not None and t > t_smc]
        ready_1 = [_ps(t) for t, d in bringup if d & _READY]
        chk.ctrl(
            "HOLD",
            bool(bringup) and t_raise is not None and bringup[0][0] > t_raise and not ready_1,
            raise_ps=_ps(t_raise),
            smc_coord_check_ps=_ps(t_smc),
            bringup_status_reads=len(bringup),
            first_read_ps=_ps(bringup[0][0] if bringup else None),
            last_read_ps=_ps(bringup[-1][0] if bringup else None),
            ready_1_reads=ready_1[:4],
            values_read=sorted({f"0x{d:08x}" for _, d in bringup})[:4],
        )
        first_after = after[0] if after else None
        chk.ctrl(
            "RELEASE",
            bool(bringup)
            and first_after is not None
            and t_release is not None
            and bringup[-1][0] < t_release < first_after[0]
            and bool(first_after[1] & _READY),
            last_bringup_read_ps=_ps(bringup[-1][0] if bringup else None),
            release_ps=_ps(t_release),
            first_read_after_ps=_ps(first_after[0] if first_after else None),
            first_read_after=_hex(first_after[1] if first_after else None),
        )
        patched = self.patch_reads.get("patched")
        restored = self.patch_reads.get("restored")
        shipped = self.shipped_word
        chk.ctrl(
            "BOUND-PATCH",
            shipped == self.image_word
            and patched is not None
            and patched[1] == shipped ^ self.patch_mask
            and bool(bringup)
            and patched[0] < bringup[0][0]
            and restored is not None
            and restored[1] == shipped
            and t_release is not None
            and restored[0] < t_release,
            dma_init_check_ps=_ps(t_dma),
            image_word=f"0x{self.image_word:018x}",
            shipped=f"0x{shipped:018x}" if shipped is not None else "none",
            patched=f"0x{patched[1]:018x}" if patched else "none",
            patched_ps=_ps(patched[0] if patched else None),
            first_bringup_read_ps=_ps(bringup[0][0] if bringup else None),
            restored=f"0x{restored[1]:018x}" if restored else "none",
            restored_ps=_ps(restored[0] if restored else None),
            release_ps=_ps(t_release),
        )

        t_win = t_mret if t_mret is not None else t_end
        errors = [
            f"0x{w:08x}@{t}"
            for t, w in status
            if t_si is not None and t_si <= t <= t_win and w >> 24 == _ERROR and w != _INVALID
        ]
        fails = [_ps(t) for t, v in obs.verdict if v == _VERDICT_FAIL and t <= t_win]
        chk.ok(
            "NOT-FATAL",
            t_si is not None and not errors and not fails,
            spi_init_check_ps=_ps(t_si),
            window_end_ps=_ps(t_win),
            mret_seen=t_mret is not None,
            error_words=errors[:4],
            fail_verdict_ps=fails[:4],
        )

        cs = obs.watched[_CS]
        cs_low = [t for (t, v), (_, prev) in zip(cs[1:], cs) if v == 0 and prev == 1]
        frames = list(zip(cs_low, txns))
        undecodable = [_ps(t) for t in cs_low[len(txns) :]] + [
            _ps(t)
            for t, x in frames
            if x["opcode"] not in IN_SCOPE_OPCODES or x["reason"] in _NO_ADDRESS
        ]
        unmatched = len(txns) - len(frames)
        addressed = [
            (t, x["addr"])
            for t, x in frames
            if x["opcode"] in _ADDR_OPS and x["reason"] not in _NO_ADDRESS
        ]
        refused = [f"0x{a:06x}@{t}" for t, a in addressed if a < mm.BACKUP_MANIFEST_OFFSET]
        starts = [t for t, w in status if w & 0x00FF_FFFF == _BL0 | _MANIFEST_LOAD_START]
        t_first = addressed[0][0] if addressed else None
        chk.ok(
            "PRIMARY-SKIPPED",
            bool(addressed)
            and not refused
            and not undecodable
            and not unmatched
            and len(starts) == 1
            and None not in (t_smc, t_first)
            and t_smc < starts[0] < t_first,
            cs_assertions=len(cs_low),
            flash_frames=len(txns),
            address_frames=len(addressed),
            refused=refused[:8],
            undecodable_ps=undecodable[:8],
            frames_without_assertion=unmatched,
            manifest_load_starts=[_ps(t) for t in starts],
            smc_coord_check_ps=_ps(t_smc),
            first_frame_ps=_ps(t_first),
            first_frame_addr=f"0x{addressed[0][1]:06x}" if addressed else "none",
        )

        at_backup = [t for t, a in addressed if a == mm.BACKUP_MANIFEST_OFFSET]
        verdict = obs.verdict[-1] if obs.verdict else (None, None)
        chk.ok(
            "BACKUP-BOOT",
            bool(at_backup)
            and t_mret is not None
            and at_backup[0] < t_mret
            and verdict[1] == _VERDICT_PASS
            and verdict[0] > t_mret,
            backup_frame_ps=_ps(at_backup[0] if at_backup else None),
            backup_frames=len(at_backup),
            mret_ps=_ps(t_mret),
            verdict=_hex(verdict[1]),
            verdict_ps=_ps(verdict[0]),
        )

        lo, hi = mm.slot_span(self._image_len, "backup")
        self.last_bringup_read_ps = bringup[-1][0] if bringup else None
        self.first_backup_frame_ps = next((t for t, a in addressed if lo <= a < hi), None)
        chk.info(
            "ANCHORS",
            last_bringup_read_ps=_ps(self.last_bringup_read_ps),
            first_backup_frame_ps=_ps(self.first_backup_frame_ps),
        )
        t_rel = t_release if t_release is not None else t_end
        chk.obs(
            "BRINGUP-STATUS",
            words=[f"0x{w:08x}" for t, w in status if t_si is not None and t_si <= t <= t_rel][:48],
        )
        chk.obs(
            "BRINGUP-CONSOLE",
            lines=[line for t, line in obs.console if t_si is not None and t_si <= t <= t_rel][:24],
        )
        chk.obs("ERROR-CODE", mret_ps=_ps(t_mret), **(self.error_code or {"error_code": "none"}))
