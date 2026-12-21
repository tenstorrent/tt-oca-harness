# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""After a failed SPI bring-up the ROM zeroes SEP SRAM and brings the transport up again before the backup attempt.

rom.adoc, Primary / Secondary Strap Handling:

    [SEP-ROM-STRAP-020] SPI controller initialization failure in `BOOT_MODE_SPI` shall not be
    immediately fatal: the failure is recorded and the manifest retry loop skips the primary slot
    attempt (falling through to the backup-slot logic, which re-initializes the transport,
    <<sec:retry>>). Boot fails only when no slot yields a valid manifest+payload.

rom.adoc, Retry and Backup Bank:

    [SEP-ROM-RETRY-020] When SPI controller initialization failed (SEP-ROM-STRAP-020), the
    first-ordered slot shall be skipped and the transport re-initialized for the fallback attempt.

    [SEP-ROM-RETRY-040] Between attempts the ROM shall return to a clean state: the staged SRAM
    region is zeroed (no partially validated bytes survive into the next attempt) and the flash
    transport is re-initialized against the backup bank (XIP: backup configuration TLV;
    OpenTitan: controller re-bring-up).

    The zeroing is one secure DMA zero fill over all of SEP SRAM, followed by a read-back of its
    first, middle and last words.

    fig:retry_backup_sm: from the start state "spi_status != 0 (skip first slot)" to the state
    "cleanup: zero staged SRAM, boot_flash_reinit()", then "attempt slot B".

The OpenTitan controller bring-up programs SPI host CONFIGOPTS, CSID and CONTROL; their addresses
come from the generated register map that hw/sys/sep/doc/spi.adoc's Detailed Register Map
documents.

The stimulus and every CTRL and CHK line are those of `sep_rom_spi_init_fail_skip_test`, with its
DV shortcuts: the READY hold on spi_host_ready_hold_i and the parity-keeping patch of the bring-up
poll bound. This leaf adds two more. Once the hold is in effect, the first held STATUS read has
been seen and the SRAM reset zeroing is done, it writes a distinct non-zero value with valid ECC to
every SEP SRAM word through VPI and reads it back. From then on it reads the whole array through
VPI at each chip-select assertion, before the frame's first SCK edge. Its observer keeps every
store and resolves store addresses from the retirement trace by constant propagation.

* CHK-REINIT (STRAP-020 "which re-initializes the transport"; RETRY-020 "and the transport
  re-initialized for the fallback attempt"; RETRY-040 "OpenTitan: controller re-bring-up"; the
  cleanup state's "boot_flash_reinit()"): at least one store to each of CONFIGOPTS, CSID and
  CONTROL after the last bring-up STATUS read and before the chip-select assertion of the first
  read frame in the backup slot window. The line fails when there is no such frame. The transfer
  that reads that frame also writes CONTROL before its chip-select assertion, so CONFIGOPTS and
  CSID carry the line; INFO-REINIT-PCS records the PCs of the first four counted stores to each
  register.
* CHK-SKIP-CLEAR (RETRY-040 "the staged SRAM region is zeroed"; the text after it "over all of SEP
  SRAM"; the cleanup state's "zero staged SRAM"): every word reads 0 in the sample taken at the chip-select assertion
  of that frame. The line fails when the poison did not take in every word or was not written
  before the release, the sample does not precede the frame's first SCK edge, or there is no such
  frame. It records the first held STATUS read the poison follows.
* INFO-CS-SAMPLES: each sample's chip-select assertion, first SCK edge, deassertion and count of
  non-zero words.

Not graded: the zeroing's read-back and its `SRAM_RETRY_CLR_FAIL` exit, which no stimulus reaches
on this edge; a failed re-initialization and its `ROM_ERR_SPI_INIT_FAILED` exit; that the zero
fill is one secure DMA transfer; the values the re-initialization writes; "the failure is
recorded"; the rotate_update set case; the XIP transport and its backup configuration TLV.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.handle import Immediate
from cocotb.triggers import ClockCycles, Edge, FallingEdge, First, RisingEdge
from cocotb.utils import get_sim_time
from env import sep_mem_backdoor as mem
from env import sep_spi_slot_evidence as ev
from env.sep_chk_log import SepChkLog
from env.sep_esrc_noise import esrc_noise_task
from env.sep_rom_observer import SepRomObserver
from env.sep_rv32_trace_decode import is_store
from ocah_spi_vip import OcahSpiFlash
from rom_fw.sep_rom_observe_base import ROM_BASE, RUN_PULSE_CYCLES
from rom_fw.sep_rom_spi_init_fail_skip_test import (
    _CS,
    _FLASH_IMAGE,
    _HOLD,
    _POLL_CYCLES,
    _RD,
    _ps,
    _status_reads,
    _times_at,
    sep_rom_spi_init_fail_skip_test,
)
from sep_reg_meta import SPI_CONTROLLER

_REINIT_REGS = {SPI_CONTROLLER.addr(n): n for n in ("CONFIGOPTS", "CSID", "CONTROL")}
_MAX_REPORT = 8


def _now() -> int:
    return int(get_sim_time("ps"))


def _poison(idx: int) -> int:
    """Non-zero fill unique to word idx: the top byte is 0xA5 in every word."""
    return ((0xA5A5_0000 | (idx & 0xFFFF)) << 32) | (0x5A5A_0000 | ((~idx) & 0xFFFF))


@dataclass
class _Sample:
    cs_ps: int
    nonzero: int
    first_nonzero: list[str]
    sck_ps: int | None = None
    end_ps: int | None = None


@pyuvm.test()
class sep_rom_spi_init_fail_cleanup_test(sep_rom_spi_init_fail_skip_test):
    """Skip-edge cleanup: SEP SRAM zeroed and transport re-initialized before the backup attempt."""

    required_evidence = sep_rom_spi_init_fail_skip_test.required_evidence + (
        "CHK-REINIT",
        "CHK-SKIP-CLEAR",
    )

    def _first_held_read(self, obs: SepRomObserver) -> int | None:
        t_raise = next(iter(_times_at(obs.watched[_HOLD], 1)), None)
        if t_raise is None:
            return None
        return next((t for t, _ in _status_reads(obs.watched[_RD]) if t > t_raise), None)

    async def _poison_then_sample(self, obs: SepRomObserver) -> None:
        dut = cocotb.top
        while (t_read := self._first_held_read(obs)) is None:
            await ClockCycles(dut.clk_i, _POLL_CYCLES)
        sram = mem.sram_array()
        await mem.wait_sram_init_done()
        for i in range(mem.SRAM_WORDS):
            sram[i].value = Immediate(mem.sram_ecc_word(_poison(i)))
        self.poison_ps, self.held_read_ps = _now(), t_read
        self.poisoned = sum(
            int(sram[i].value) & mem.SRAM_DATA_MASK == _poison(i) for i in range(mem.SRAM_WORDS)
        )
        cs, sck = dut.spi_cs_n_o, dut.spi_sck_o
        while True:
            await FallingEdge(cs)
            nonzero = []
            for i in range(mem.SRAM_WORDS):
                if v := int(sram[i].value) & mem.SRAM_DATA_MASK:
                    nonzero.append(f"{i}:0x{v:016x}")
            sample = _Sample(_now(), len(nonzero), nonzero[:_MAX_REPORT])
            self.samples.append(sample)
            await First(Edge(sck), RisingEdge(cs))
            if str(cs.value) != "1":
                sample.sck_ps = _now()
                await RisingEdge(cs)
            sample.end_ps = _now()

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
        self.poison_ps = self.held_read_ps = None
        self.poisoned = 0
        self.samples: list[_Sample] = []
        flash = OcahSpiFlash(
            dut.spi_cs_n_o,
            dut.spi_sck_o,
            mosi=dut.spi_mosi_o,
            miso=dut.spi_miso_i,
            name="sep_rom_boot_flash",
        )
        flash.preload(image)
        await flash.start()
        self.obs = obs = SepRomObserver(self, keep=is_store, watch=(_CS, _HOLD, _RD)).start()
        stim = cocotb.start_soon(self.stimulus(obs))
        sampler = cocotb.start_soon(self._poison_then_sample(obs))
        try:
            await self.bring_up_cpu_boot(ROM_BASE >> 1, run_pulse_cycles=RUN_PULSE_CYCLES)
            reached = await obs.run_until(self.done, self.max_run_cycles)
        finally:
            stim.cancel()
            sampler.cancel()
            self._set_pin(dut, _HOLD, 0)
            t_end = _now()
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
        super()._grade(obs, txns, t_end)
        chk = self.chk
        t_read, t_frame = self.last_bringup_read_ps, self.first_backup_frame_ps

        stores = [
            r
            for r in obs.retires
            if not (r.exc or r.interrupt)
            and None not in (t_read, t_frame)
            and t_read < r.t_ps < t_frame
        ]
        hits = {
            name: [r for r in stores if r.mem_addr == addr] for addr, name in _REINIT_REGS.items()
        }
        writes = {
            name: [
                f"0x{r.mem_data:08x}@{r.t_ps}" if r.mem_data is not None else f"?@{r.t_ps}"
                for r in rs
            ]
            for name, rs in hits.items()
        }
        chk.ok(
            "REINIT",
            None not in (t_read, t_frame) and all(writes.values()),
            last_bringup_read_ps=_ps(t_read),
            first_backup_frame_ps=_ps(t_frame),
            addresses=[f"{n}=0x{a:08x}" for a, n in _REINIT_REGS.items()],
            configopts=writes["CONFIGOPTS"][:4],
            csid=writes["CSID"][:4],
            control=writes["CONTROL"][:4],
            stores_in_window=len(stores),
            unresolved_stores=sum(r.mem_addr is None for r in stores),
        )
        chk.info(
            "REINIT-PCS",
            chk="CHK-REINIT",
            **{name.lower(): [f"0x{r.pc:08x}" for r in rs][:4] for name, rs in hits.items()},
        )

        hold = obs.watched[_HOLD]
        t_raise = next(iter(_times_at(hold, 1)), None)
        t_release = next(
            (t for t in _times_at(hold, 0) if t_raise is not None and t > t_raise), None
        )
        at_frame = [s for s in self.samples if t_frame is not None and s.cs_ps <= t_frame]
        sample = at_frame[-1] if at_frame else None
        same_frame = sample is not None and (sample.end_ps is None or t_frame < sample.end_ps)
        chk.ok(
            "SKIP-CLEAR",
            self.poisoned == mem.SRAM_WORDS
            and None not in (self.held_read_ps, self.poison_ps, t_release)
            and self.held_read_ps < self.poison_ps < t_release
            and same_frame
            and sample.sck_ps is not None
            and sample.cs_ps < sample.sck_ps
            and sample.nonzero == 0,
            words=mem.SRAM_WORDS,
            poisoned=self.poisoned,
            first_held_read_ps=_ps(self.held_read_ps),
            poison_ps=_ps(self.poison_ps),
            release_ps=_ps(t_release),
            first_backup_frame_ps=_ps(t_frame),
            sample_ps=_ps(sample.cs_ps if sample else None),
            first_sck_ps=_ps(sample.sck_ps if sample else None),
            same_frame=same_frame,
            nonzero_words=sample.nonzero if sample else -1,
            first_nonzero=sample.first_nonzero if sample else [],
        )
        chk.info(
            "CS-SAMPLES",
            chk="CHK-SKIP-CLEAR",
            samples=[
                f"{s.cs_ps}/{_ps(s.sck_ps)}/{_ps(s.end_ps)}/{s.nonzero}" for s in self.samples
            ][:16],
        )
