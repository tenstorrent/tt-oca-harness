# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Secure DMA CSRs, address modes, widths and error legs meet their contracts on SRAM copies.

OCAH provenance: ``reg_rw``, ``reg_reset``, ``cfg_regwen``, ``range_regwen``,
``addr_fixed``, ``addr_wrap``, ``addr_combo``, ``mem_copy`` and ``err_opcode``
check DMA CSRs, locks, address modes, widths, copies and opcode errors.

The test boots the VeeR EL2 core and runs the dma_basic firmware. The firmware drives the
Secure DMA over the CPU LSU and checks the DMA CSR and copy-datapath contracts on bare sep
(SRAM->SRAM transfers).

Distinct from the other DMA tests (sep_dma_hash_test: inline SHA-256, SRAM->DCCM and IRQ;
sep_dma_cpu_contention_test: mid-flight BUSY and dual master; sep_spi_ot_dma_rx_test: lsio
handshake): this test adds the CSR/REGWEN breadth, the FIXED/INCR/WRAP mode matrix, the
1B/2B/4B width sweep, the opcode/address/ASID/size error legs, the host-path integrity and
fabric-error legs, and an SRAM->ICCM->SRAM round trip.

SepDmaBasicCfg is the single source of truth for src/dst offsets, copy length
and fill seed. Discrete mode/width cells stay walked every invocation; the
continuous knobs come from the run seed (patched into the firmware param block).

Firmware-self-checking: the firmware returns its error count and fw/startup/crt0.s emits
the PASS (0xCAFEBABE) / FAIL (0xDEADBEEF) magic on the 0x8000_0000 mailbox, which
the boot scoreboard gates on. The firmware self-checks (each with a positive PASS
line in the console log): CHK-RESET (the named fields of every configuration register,
with the address high words, the ASID register, the enabled range and the interrupt
source tables, at their documented reset values), CHK-CFG-REGWEN (HW busy-lock:
while BUSY, SRC_ADDR_LO reads outside 0xDEADBEEF to 0xDEADBEEF plus the transfer
length, the written value and its hardware advance, and the PASS line prints the
readback, since hardware also writes SRC_ADDR_LO), CHK-RANGE-REGWEN
(an unconfigured range raises range_valid_error alone, an inverted range
base_limit_error alone, each with STATUS.done 0 and STATUS.error 0 after its W1C; then
the RANGE_REGWEN lock, after which a BASE write leaves BASE, LIMIT and RANGE_VALID at the locked
range), CHK-COPY-MODE (FIXED/INCR/WRAP
expected images + neighbor), CHK-CHUNK-DONE (the two-chunk WRAP copy raises
STATUS.chunk_done after its non-final chunk, its write-one-to-clear reads back 0
before the next GO, and the final chunk raises STATUS.done with STATUS.chunk_done 0,
``doc/programmer/src/sep-programming.adoc:782-783``),
CHK-WIDTH (1B/2B/4B), CHK-DONE-RW1C, CHK-ERR-OPCODE
(opcode_error, CONTROL.OPCODE read back as written, recovery),
CHK-ERR-ADDR (four misaligned descriptors, each
raising the ERROR_CODE bit of its misaligned side and no non-address bit, with
TRANSFER_WIDTH read back as written, STATUS.done 0 and STATUS.error 0 after the W1C,
then a recovery copy; the other address bit is logged as INFO-ERR-ADDR-OTHER), CHK-HOSTINTG
(DMA-issued command under dma_host_intg_inject_i -> exclusive host_path_err
+ aggregator [41], CLEAR, recovery copy), CHK-HOSTFABRIC (past-extent dest,
non-OKAY response -> exclusive host_path_err with the pin low, CLEAR, recovery),
CHK-ERR-ASID (unencoded
ASID on each side, ADDR_SPACE_ID read back as written), CHK-ERR-SIZE (unencoded width),
CHK-ICCM (SRAM->ICCM->SRAM round trip, the source overwritten before the return leg). The
scoreboard also checks the banner + ICCM execution. Every ERROR_CODE compare grades the
named fields. CHK-RESET grades the named fields of each register.

CHK-RAS-DMA_HOST_INTG_ERR grades ``sep_ras_o.dma_host_intg_err`` on the bench tap
``sep_ras_probe_o`` against ``hw/sys/sep/doc/dma.adoc:72-74`` ("The register and host bridges
latch faults on ``dma_reg_bus_err_o`` and ``dma_host_intg_err_o``, cleared through
``DMA_BUS_ERR_CLEAR``") as four checks, each on its own line:
CHK-RAS-DMA_HOST_INTG_ERR-IDLE (0 on every clock from the CPU release to
``dma_host_intg_inject_i`` = 1), -RISE (a rise before the firmware prints
CHK-HOSTINTG-RELEASE), -SHAPE (no fall from the rise through the first DMA_BUS_ERR_CLEAR
clear pulse of the host-path latch, across the pin release) and -CLEAR (a fall within
``_PIC_POLL`` clocks of that pulse). Each logs PASS or FAIL; the leaf raises once after
all four are logged. INFO-RAS-DMA_HOST_INTG_ERR-DELAY logs the rise delay: not graded; no open
specification question. INFO-RAS-DMA_HOST_INTG_ERR-FALL logs the fall delay: graded by
CHK-RAS-DMA_HOST_INTG_ERR-CLEAR; no open specification question. The field in the past-extent
leg is logged only (INFO-RAS-DMA_HOST_INTG_ERR-FABRIC): no document states it.

CHK-HOSTFABRIC-BRESP requires the B of the DMA write to the first word past the DMA CSR
window, read on ``dma_axi_req_probe_o`` (``env/sep_dma_tap.py``), with a known code other
than OKAY. ``host_path_err`` has two causes, a non-OKAY fabric response and a command
integrity failure (``sep_cpu_ctrl.rdl:385-388``): this check and the low inject pin
(CTRL-HOSTFABRIC-ARM-PIN) show that the response is the cause in the CHK-HOSTFABRIC leg.
INFO-DMA-PAST-EXTENT-RESP logs which code it is. The choice of code is not
graded: the local crossbar has no path from the DMA to the DMA CSR port
(``sep_axi_connectivity.svg``) and no spec sentence states which refusal code such a
request gets. The line gives the first
B handshake after the first AW to that word, and every B up to the next AW outside the
past-extent words; BRESP X or Z logs as ``xz``, and no AW to that word or no B after
it by the firmware end logs ``not_seen``.

CHK-ERR-NOBEAT requires no AR, AW or W handshake on ``dma_axi_req_probe_o`` in each of
the ten commands that the engine refuses (``_REFUSED_CMDS``), from its CONTROL write to
the next one: the engine checks the configuration "before starting a transfer"
(``vendor/lowRISC/opentitan/upstream/hw/ip/dma/doc/programmers_guide.md:102``). A command
before ``dma_host_intg_inject_i`` rises is refused when STATUS.error rises in it, and
their count must be ten. Control: the recovery copy after the four CHK-ERR-ADDR cells has
at least one AR, AW and W and no STATUS.error rise. An X or Z handshake or STATUS bit
fails the leaf (``DMA-TAP-XZ FAIL``).

CHK-WIDTH-BEATS requires, in each of the three CHK-WIDTH copies, size / width AR, AW and
W handshakes on ``dma_axi_req_probe_o`` and as many strobed bytes in each W as the width:
TRANSFER_WIDTH "Denotes the width of each transaction that the DMA shall issue"
(``secure_dma.rdl:198``). A copy done at another width is byte-exact and fails here.

CTRL-DMA-REFUSED-WR requires both writes that the locks refuse on the PR-LSU-XBAR tap:
the SRC_ADDR_LO write of CHK-CFG-REGWEN after the CONTROL write and the STATUS and
CFG_REGWEN reads, and the RANGE_BASE write of CHK-RANGE-REGWEN after the RANGE_REGWEN
write and read, each with its B before the read that shows the refusal. The tap has no
write data, so the line does not state it.

CTRL-DMA-PREWRITE is a firmware line: each SRAM word that the firmware writes before a
copy (source fill, destination clear, source overwrite of the ICCM leg) reads back as
written before the DMA start that follows it. A word that does not read back fails the
check that owns the copy.

CHK-HOSTINTG-PIC requires sep_internal_interrupts[41] at a known 0 on every clock from
the rise of ``dma_host_intg_inject_i`` to the CONTROL write that starts the injected
copy, on the PR-LSU-XBAR tap, then at 1 before CHK-HOSTINTG-RELEASE, with bit 40 at 0.
CHK-HOSTINTG-EXCL requires sep_internal_interrupts[40], the register-path bit, at 0 on
every clock from the rise of bit 41 to CHK-HOSTINTG-HELD. CHK-HOSTINTG-CLR requires the
first 0 of bit 41 to come after the DMA_BUS_ERR_CLEAR write on the PR-LSU-XBAR tap.

CTRL-HOSTINTG-ARM-PIN requires ``dma_host_intg_inject_i`` = 1 on the clock of the
firmware control read of DMA_BUS_ERR_STATUS before GO and of the read after the
injected command, from the CPU reads of that register on the PR-LSU-XBAR tap
(``env/sep_fabric_tap.py``). CHK-HOSTINTG-STICKY requires sep_internal_interrupts[41]
to stay 1 from the pin release to the firmware CHK-HOSTINTG-HELD marker, which the
firmware prints after it reads DMA_BUS_ERR_STATUS = host_path_err and before it
writes DMA_BUS_ERR_CLEAR. CTRL-HOSTINTG-HELD-PIN requires that firmware held read,
the last CPU read of DMA_BUS_ERR_STATUS on the tap before CHK-HOSTINTG-HELD, to come
on a clock after the pin release with ``dma_host_intg_inject_i`` = 0, and at least
one graded clock of CHK-HOSTINTG-STICKY; otherwise it logs ``CTRL-MISSING
HOSTINTG-HELD-PIN`` and the leaf raises, because a held read before the pin release
does not show that the latch holds after the pin falls.

FCOV: the graded window of this leaf opens when the CPU is released and closes after
the host has parsed the console. ``cp_error_class_exclusive`` holds each cell at the
ERROR_CODE read of its error leg; the firmware check of that leg also grades
STATUS.done 0 and the W1C clear of STATUS.error after that read, so the leaf
releases a cell (``set_dma_basic_pass``) only when CHK-ERR-CLASS finds the PASS
line of the firmware check that owns the cell. CHK-ERR-OPCODE owns no cell, and the
firmware verdict grades it. A later copy shows that the engine
recovers: the CHK-COPY-MODE copies for the two CHK-RANGE-REGWEN legs, the copy after
the four cells in CHK-ERR-ADDR, the copy after both cells in CHK-ERR-ASID, and the
copy after the one cell in CHK-ERR-SIZE.

cpu / +skip_fuse_sense (no fuse data is read).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_bit_watch import BitMark, BitWatchTimeout, SepBitWatch
from env.sep_boot_scoreboard import SepBootScoreboard
from env.sep_dma_tap import DmaTapEvents, DmaTapMark, SepDmaTap
from env.sep_dtcm_param_patch import patch_param_block
from env.sep_fabric_tap import SepFabricTap, TapBeat, write_pairs
from env.sep_fcov_gate import (
    DMA_BASIC_PASS_ASID,
    DMA_BASIC_PASS_BASE_LIMIT,
    DMA_BASIC_PASS_DST,
    DMA_BASIC_PASS_RANGE_VALID,
    DMA_BASIC_PASS_SIZE,
    DMA_BASIC_PASS_SRC,
    close_graded_window,
    open_graded_window,
    set_dma_basic_pass,
)
from env.sep_ras_map import RasChkLines, check_tap_width, ras_bit
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import sym
from seq_lib.sep_irq_aggregator_seq import IRQ_DMA_HOST_PATH, IRQ_DMA_REG_PATH

_DV_ROOT = str(Path(__file__).resolve().parents[3])
_FW_DIR = os.path.join(_DV_ROOT, "fw", "build", "tests", "dma_basic_test")
_ITCM_HEX = os.path.join(_FW_DIR, "dma_basic_test.itcm.hex")
_DTCM_HEX = os.path.join(_FW_DIR, "dma_basic_test.dtcm.hex")

_ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
_SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
_MAX_RUN_CYCLES = 4_000_000
_NO_BOOT_CYCLES = 80_000
_PROGRESS_EVERY = 5_000
_BANNER = "SEP DMA basic test"

_PARAM_MAGIC = 0xDA0A11C0
_BUSY_LEN = 0x100
_PIC_POLL = 200_000
_DMA_PATH_BITS = (1 << IRQ_DMA_HOST_PATH) | (1 << IRQ_DMA_REG_PATH)
# DMA_BUS_ERR_STATUS is alone in its 8-byte word of the 64-bit LSU port.
_STATUS_WORD = sym("SEP_CPU_CTRL_DMA_BUS_ERR_STATUS_REG_ADDR") // 8
_CONTROL = sym("SECURE_DMA_CONTROL_REG_ADDR")
_CLEAR_WORD = sym("SEP_CPU_CTRL_DMA_BUS_ERR_CLEAR_REG_ADDR") // 8
# First word past the DMA CSR window: the destination of the CHK-HOSTFABRIC copy.
_DMA_CSR_BASE = sym("SECURE_DMA_REG_MAP_BASE_ADDR")
_PAST_EXTENT = _DMA_CSR_BASE + sym("SECURE_DMA_REG_MAP_SIZE")

# The DMA CSR accesses of the firmware around each write that a lock refuses, in order:
# (channel, register). The refused write is the last entry but one, and the last entry is
# the read that shows the refusal.
_REFUSED_WRITES = {
    "SRC_ADDR_LO": (
        ("aw", "CONTROL"),
        ("ar", "STATUS"),
        ("ar", "CFG_REGWEN"),
        ("aw", "SRC_ADDR_LO"),
        ("ar", "SRC_ADDR_LO"),
    ),
    "ENABLED_MEMORY_RANGE_BASE": (
        ("aw", "RANGE_REGWEN"),
        ("ar", "RANGE_REGWEN"),
        ("aw", "ENABLED_MEMORY_RANGE_BASE"),
        ("ar", "ENABLED_MEMORY_RANGE_BASE"),
    ),
}

# The commands of the firmware that the engine refuses, in order.
_REFUSED_CMDS = (
    "range_valid_0",
    "range_inverted",
    "opcode",
    "src_4b",
    "dst_4b",
    "src_2b",
    "dst_2b",
    "asid_src",
    "asid_dst",
    "width",
)

# The four firmware checks whose error classes the cp_error_class_exclusive cells hold,
# and those cells. A cell is released only after that PASS line is found.
_CLASS_CHECKS = (
    ("CHK-RANGE-REGWEN PASS:", (DMA_BASIC_PASS_RANGE_VALID, DMA_BASIC_PASS_BASE_LIMIT)),
    ("CHK-ERR-ADDR PASS:", (DMA_BASIC_PASS_SRC, DMA_BASIC_PASS_DST)),
    ("CHK-ERR-ASID PASS:", (DMA_BASIC_PASS_ASID,)),
    ("CHK-ERR-SIZE PASS:", (DMA_BASIC_PASS_SIZE,)),
)
_RAS = "RAS-DMA_HOST_INTG_ERR"
_RAS_HALVES = ("IDLE", "RISE", "SHAPE", "CLEAR")
# sep_cpu_ctrl_err_pulse_probe_o (tb/sep_tb_signal_list.svh): the low half holds the set
# term of each bridge-fault latch the probe taps, then DMA reg_path_err and host_path_err;
# the high half holds the clear pulse of the same latches. The probe has its own latch
# list, so host_path_err is the top bit of each half, not an offset from the block count.
_PULSE_HALF = 9
_PULSE_HOST_SET = _PULSE_HALF - 1
_PULSE_HOST_CLR = 2 * _PULSE_HALF - 1


def _find_sequence(
    accesses: list[TapBeat], pattern: tuple[tuple[str, str], ...]
) -> list[list[TapBeat]]:
    """Every run of consecutive ``accesses`` that matches ``pattern``."""
    want = [(ch, sym(f"SECURE_DMA_{reg}_REG_ADDR")) for ch, reg in pattern]
    n = len(want)
    return [
        accesses[i : i + n]
        for i in range(len(accesses) - n + 1)
        if [(a.ch, a.addr) for a in accesses[i : i + n]] == want
    ]


@dataclass(frozen=True)
class SepDmaBasicCfg:
    """Single source of truth for DMA basic-breadth continuous knobs.

    Discrete cells are walked every invocation: INCR/FIXED/WRAP at 4B, widths 1B/2B/4B at INCR.
    src/dst offsets, copy length and fill seed come from the run seed.
    """

    seed: int
    src_off: int
    dst_off: int
    nbytes: int
    fill_seed: int

    @classmethod
    def from_seed(cls, seed: int) -> "SepDmaBasicCfg":
        # The stimulus is a pure function of the seed, so a failing leaf replays
        # with `--stage sim --seed N`.
        rng = SepSeededRng(seed)
        nbytes = rng.choice((16, 32))
        src_off = rng.randrange(0, 0x10000, 16)
        dst_off = rng.randrange(0x20000, 0x30000, 16)
        fill = rng.getrandbits(32) or 0x1234567
        return cls(seed=seed, src_off=src_off, dst_off=dst_off, nbytes=nbytes, fill_seed=fill)

    def param_words(self) -> list[int]:
        return [_PARAM_MAGIC, self.src_off, self.dst_off, self.nbytes, self.fill_seed]


@pyuvm.test()
class sep_dma_basic_test(sep_base_test):
    """DMA CSR, copy-mode, width and error-leg checks pass; a host-path error reaches sep_internal_interrupts[41] (PIC source 42)."""

    build_env = False
    # The leaf's own graded records; the base-class records do not count.
    required_evidence = (
        "CHK-HOSTINTG-PIC",
        "CHK-HOSTINTG-EXCL",
        "CHK-HOSTINTG-STICKY",
        "CHK-HOSTINTG-CLR",
        "CHK-HOSTFABRIC-BRESP",
        "CHK-ERR-CLASS",
        "CHK-ERR-NOBEAT",
        "CHK-WIDTH-BEATS",
        "CHK-RAND-REP",
        *(f"CHK-{_RAS}-{half}" for half in _RAS_HALVES),
    )

    def build_phase(self) -> None:
        super().build_phase()
        self.sb = SepBootScoreboard("sb", self)
        self._ras_task = None
        self._ras_logged: set[str] = set()
        self._ras_chk = RasChkLines(self.logger, self.random_seed())
        self._status_reads: list[tuple[int, int | None]] = []
        self._dma_tap: SepDmaTap | None = None
        # DMA tap marks: one at each CONTROL write, one at the rise of the inject pin.
        self._go_marks: list[DmaTapMark] = []
        self._inject_mark: DmaTapMark | None = None

    def _stage_dtcm(self) -> str:
        cfg = SepDmaBasicCfg.from_seed(self.random_seed())
        # The source and destination windows must not overlap, or a copy would
        # read bytes it has already written and the golden compare would pass on
        # a DMA that did nothing. The ranges the config draws from are disjoint;
        # this fails if either is widened into the other.
        src_hi = cfg.src_off + _BUSY_LEN
        dst_hi = cfg.dst_off + _BUSY_LEN
        assert src_hi <= cfg.dst_off or dst_hi <= cfg.src_off, (
            f"DMA windows overlap: src 0x{cfg.src_off:x}..0x{src_hi:x} "
            f"dst 0x{cfg.dst_off:x}..0x{dst_hi:x}"
        )
        patched = os.path.join(os.getcwd(), "sep_dtcm_dma.hex")
        patch_param_block(_DTCM_HEX, patched, _PARAM_MAGIC, cfg.param_words())
        self.logger.info(
            "DMA basic RANDCFG seed=%d src_off=0x%x dst_off=0x%x nbytes=%d fill=0x%08x",
            cfg.seed,
            cfg.src_off,
            cfg.dst_off,
            cfg.nbytes,
            cfg.fill_seed,
        )
        self._dma_cfg = cfg
        return patched

    def _host_path_level(self, clocks: int) -> int:
        """Bit 41 now; CHK-HOSTINTG-EXCL fails when bit 40 is not 0 on this clock."""
        # rd() raises on X/Z, so an unknown register-path bit cannot read as 0.
        vec = self.rd(cocotb.top.sep_internal_interrupts_probe_o, mask=_DMA_PATH_BITS)
        if (vec >> IRQ_DMA_REG_PATH) & 1:
            line = (
                f"CHK-HOSTINTG-EXCL FAIL: sep_internal_interrupts[40]=1, not 0, {clocks} clocks "
                f"after the rise of bit 41 (vec=0x{vec:x})"
            )
            self.logger.error(line)
            raise AssertionError(line)
        return (vec >> IRQ_DMA_HOST_PATH) & 1

    async def _drive_host_intg_inject(self) -> None:
        """Drive ``dma_host_intg_inject_i`` for the integrity copy.

        Pin high from CHK-HOSTINTG-ARM until CHK-HOSTINTG-RELEASE.
        Aggregator bit 41 must rise while the pin is high and after the CONTROL
        write that starts the copy, be 1 from the pin release to CHK-HOSTINTG-HELD, and fall
        after the CLEAR write. Bit 40 must be 0
        on every clock from that rise to CHK-HOSTINTG-HELD.
        """
        dut = cocotb.top
        for _ in range(_MAX_RUN_CYCLES):
            text = self.sb.console_text()
            if "CHK-HOSTINTG-ARM" in text:
                break
            if self.sb.fw_done:
                raise AssertionError("firmware finished without printing CHK-HOSTINTG-ARM")
            await RisingEdge(dut.clk_i)
        else:
            raise AssertionError("firmware never printed CHK-HOSTINTG-ARM")

        dut.dma_host_intg_inject_i.value = 1
        self._inject_mark = self._dma_tap.mark()
        self.logger.info("STEP host-intg: dma_host_intg_inject_i=1")

        # Bit 41 asserts only on a DMA-issued a_valid. RELEASE with the bit
        # still low means the injected command did not set host_path_err.
        for _ in range(_MAX_RUN_CYCLES):
            await RisingEdge(dut.clk_i)
            # Both bits must be known 0/1: rd() raises on X/Z, so an unknown
            # register-path bit cannot read as "stays clear".
            vec = self.rd(dut.sep_internal_interrupts_probe_o, mask=_DMA_PATH_BITS)
            if (vec >> IRQ_DMA_HOST_PATH) & 1:
                reg_bit = (vec >> IRQ_DMA_REG_PATH) & 1
                assert reg_bit == 0, (
                    f"CHK-HOSTINTG-PIC FAIL: register-path [40] is {reg_bit}, not 0, on "
                    f"host-path inject (vec=0x{vec:x})"
                )
                rise_ps, rise_vec = get_sim_time("ps"), vec
                break
            if self.sb.fw_done or "CHK-HOSTINTG-RELEASE" in self.sb.console_text():
                raise AssertionError(
                    "CHK-HOSTINTG-PIC FAIL: sep_internal_interrupts[41] stayed 0 through the "
                    "injected DMA command"
                )
        else:
            raise AssertionError(
                "CHK-HOSTINTG-PIC FAIL: sep_internal_interrupts[41] stayed 0 after host-path inject"
            )

        # Clocks with bit 40 graded 0; the first is the clock of the rise.
        excl_clocks = 1
        for _ in range(_MAX_RUN_CYCLES):
            if "CHK-HOSTINTG-RELEASE" in self.sb.console_text():
                break
            if self.sb.fw_done:
                raise AssertionError("firmware finished without printing CHK-HOSTINTG-RELEASE")
            await RisingEdge(dut.clk_i)
            self._host_path_level(excl_clocks)
            excl_clocks += 1
        else:
            raise AssertionError("firmware never printed CHK-HOSTINTG-RELEASE")

        # The last two DMA_BUS_ERR_STATUS reads before CHK-HOSTINTG-RELEASE are the
        # control read before GO and the read after the injected command. The
        # control read proves the pin alone does not set the latch only if the pin
        # is high at that read.
        release_ps = get_sim_time("ps")
        reads = [r for r in self._status_reads if r[0] <= release_ps]
        ctrl, after = ([(None, None)] * 2 + reads)[-2:]
        arm_ok = ctrl[1] == 1 and after[1] == 1
        arm_line = (
            f"CTRL-HOSTINTG-ARM-PIN {'PASS' if arm_ok else 'FAIL'}: "
            f"seed={self.random_seed()} status_reads={len(reads)} "
            f"control_read_ps={ctrl[0]} pin_at_control_read={ctrl[1]} "
            f"after_cmd_read_ps={after[0]} pin_at_after_cmd_read={after[1]}"
        )
        if not arm_ok:
            self.logger.error(arm_line)
            raise AssertionError(arm_line)
        self.logger.info(arm_line)
        # The first CONTROL write after the control read is the GO of the injected copy.
        # The rise poll reads every clock from the pin rise, so its first 1 after that
        # write shows bit 41 at a known 0 up to it.
        go_ps = next(
            (
                b.t_ps
                for b in self._lsu_tap.beats
                if b.ch == "aw" and b.t_ps > ctrl[0] and b.addr == _CONTROL
            ),
            None,
        )
        pic_ok = go_ps is not None and rise_ps > go_ps
        pic_line = (
            f"CHK-HOSTINTG-PIC {'PASS' if pic_ok else 'FAIL'}: sep_internal_interrupts[41]=1 "
            f"exclusive (vec=0x{rise_vec:x}) rise_ps={rise_ps} go_write_ps={go_ps} "
            "exp=rise_after_go_write"
        )
        if not pic_ok:
            self.logger.error(pic_line)
            raise AssertionError(pic_line)
        self.logger.info(pic_line)
        dut.dma_host_intg_inject_i.value = 0
        drop_ps = get_sim_time("ps")
        self.logger.info("STEP host-intg: dma_host_intg_inject_i=0")

        # The latch is sticky until DMA_BUS_ERR_CLEAR (hw/sys/sep/doc/dma.adoc:72-74):
        # bit 41 holds 1 after the pin falls, through the firmware STATUS read that
        # precedes the CLEAR write (CHK-HOSTINTG-HELD).
        held_clocks = 0
        for _ in range(_MAX_RUN_CYCLES):
            await RisingEdge(dut.clk_i)
            bit = self._host_path_level(excl_clocks)
            excl_clocks += 1
            if "CHK-HOSTINTG-HELD" in self.sb.console_text():
                break
            if bit != 1:
                raise AssertionError(
                    f"CHK-HOSTINTG-STICKY FAIL: sep_internal_interrupts[41]={bit} "
                    f"{held_clocks} clocks after the pin release, before CHK-HOSTINTG-HELD"
                )
            held_clocks += 1
            if self.sb.fw_done:
                raise AssertionError("firmware finished without printing CHK-HOSTINTG-HELD")
        else:
            raise AssertionError("firmware never printed CHK-HOSTINTG-HELD")
        # The last DMA_BUS_ERR_STATUS read before CHK-HOSTINTG-HELD is the firmware
        # held read. It shows the latch holds after the pin falls only if it comes
        # on a later clock than the pin release, with the pin low.
        held_ps = get_sim_time("ps")
        to_held = [r for r in self._status_reads if r[0] <= held_ps]
        held_read = to_held[-1] if to_held else (None, None)
        after_drop = sum(1 for r in to_held if r[0] > drop_ps)
        held_ok = (
            held_read[0] is not None
            and held_read[0] > drop_ps
            and held_read[1] == 0
            and held_clocks > 0
        )
        held_fields = (
            f"seed={self.random_seed()} pin_release_ps={drop_ps} held_read_ps={held_read[0]} "
            f"pin_at_held_read={held_read[1]} reads_after_release={after_drop} "
            f"held_clocks={held_clocks}"
        )
        if not held_ok:
            held_line = f"CTRL-MISSING HOSTINTG-HELD-PIN: {held_fields}"
            self.logger.error(held_line)
            raise AssertionError(held_line)
        self.logger.info("CTRL-HOSTINTG-HELD-PIN PASS: %s", held_fields)
        self.logger.info(
            "CHK-HOSTINTG-STICKY PASS: sep_internal_interrupts[41]=1 on %d clocks from the "
            "pin release to CHK-HOSTINTG-HELD",
            held_clocks,
        )
        self.logger.info(
            "CHK-HOSTINTG-EXCL PASS: sep_internal_interrupts[40]=0 on %d clocks from the rise "
            "of bit 41 to CHK-HOSTINTG-HELD",
            excl_clocks,
        )

        # rd() raises on X/Z, so only a known 0 counts as a cleared bit.
        bit = None
        for _ in range(_PIC_POLL):
            await RisingEdge(dut.clk_i)
            bit = (
                self.rd(dut.sep_internal_interrupts_probe_o, mask=1 << IRQ_DMA_HOST_PATH)
                >> IRQ_DMA_HOST_PATH
            )
            if bit == 0:
                break
        else:
            raise AssertionError(
                f"CHK-HOSTINTG-CLR FAIL: sep_internal_interrupts[41] not a resolved 0 after "
                f"DMA_BUS_ERR_CLEAR (last value {bit!r})"
            )
        fall_ps = get_sim_time("ps")
        clear_ps = next(
            (
                b.t_ps
                for b in self._lsu_tap.beats
                if b.ch == "aw" and b.t_ps > drop_ps and (b.addr or 0) // 8 == _CLEAR_WORD
            ),
            None,
        )
        clr_ok = clear_ps is not None and fall_ps > clear_ps
        clr_line = (
            f"CHK-HOSTINTG-CLR {'PASS' if clr_ok else 'FAIL'}: sep_internal_interrupts[41] "
            f"resolved 0 after DMA_BUS_ERR_CLEAR fall_ps={fall_ps} clear_write_ps={clear_ps} "
            "exp=fall_after_clear_write"
        )
        if not clr_ok:
            self.logger.error(clr_line)
            raise AssertionError(clr_line)
        self.logger.info(clr_line)

    async def _check_host_fabric_pin(self) -> None:
        """Require the integrity inject pin low at the past-extent arm."""
        dut = cocotb.top
        for _ in range(_MAX_RUN_CYCLES):
            if "CHK-HOSTFABRIC-ARM" in self.sb.console_text():
                pin = self.rd_known(dut.dma_host_intg_inject_i)
                assert pin == 0, (
                    f"CTRL-MISSING HOSTFABRIC-ARM-PIN: dma_host_intg_inject_i={pin}, expected 0"
                )
                self.logger.info(
                    "CTRL-HOSTFABRIC-ARM-PIN PASS: dma_host_intg_inject_i=0 at firmware "
                    "CHK-HOSTFABRIC-ARM"
                )
                return
            if self.sb.fw_done:
                raise AssertionError("firmware finished without printing CHK-HOSTFABRIC-ARM")
            await RisingEdge(dut.clk_i)
        raise AssertionError("firmware never printed CHK-HOSTFABRIC-ARM")

    async def _sample_status_reads(self, tap: SepFabricTap) -> None:
        """Record the inject pin level on the edge of each CPU read of DMA_BUS_ERR_STATUS,
        and a DMA tap mark at each CONTROL write."""
        dut = cocotb.top
        pin_at: dict[int, int] = {}
        seen = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            pin_at[get_sim_time("ps")] = self.rd_known(dut.dma_host_intg_inject_i)
            for beat in tap.beats[seen:]:
                addr = beat.fields.get("addr")
                if beat.ch == "ar" and addr is not None and addr // 8 == _STATUS_WORD:
                    self._status_reads.append((beat.t_ps, pin_at.get(beat.t_ps)))
                if beat.ch == "aw" and addr == _CONTROL:
                    self._go_marks.append(self._dma_tap.mark())
            seen = len(tap.beats)
            if len(pin_at) > 4:
                del pin_at[next(iter(pin_at))]

    def _ras_start(self) -> None:
        """Start the CHK-RAS-DMA_HOST_INTG_ERR watchers and grader at the CPU release."""
        dut = cocotb.top
        check_tap_width(dut.sep_ras_probe_o)
        # Both watchers start on the same clock, so their clock counts name the same edges.
        self._ras = SepBitWatch(
            dut.sep_ras_probe_o, {"host_intg": ras_bit("dma_host_intg_err")}, name="sep_ras_o"
        ).start()
        self._pulse = SepBitWatch(
            dut.sep_cpu_ctrl_err_pulse_probe_o, {"set": _PULSE_HOST_SET, "clr": _PULSE_HOST_CLR}
        ).start()
        self._ras_task = cocotb.start_soon(self._check_ras_host_intg(self._ras.mark()))
        self._lsu_tap = SepFabricTap("PR-LSU-XBAR").start()
        self._status_task = cocotb.start_soon(self._sample_status_reads(self._lsu_tap))
        self._dma_tap = SepDmaTap().start()
        self._dma_mark = self._dma_tap.mark()

    def _ras_verdict(self, half: str, ok: bool, **fields) -> None:
        self._ras_logged.add(half)
        self._ras_chk.ok(f"{_RAS}-{half}", ok, **fields)

    async def _wait_console(self, needle: str) -> None:
        dut = cocotb.top
        for _ in range(_MAX_RUN_CYCLES):
            if needle in self.sb.console_text():
                return
            if self.sb.fw_done:
                raise AssertionError(f"firmware finished without printing {needle}")
            await RisingEdge(dut.clk_i)
        raise AssertionError(f"firmware never printed {needle}")

    async def _grade_ras_host_intg(self, m0: BitMark) -> None:
        dut = cocotb.top
        ras, pulse = self._ras, self._pulse
        for _ in range(_MAX_RUN_CYCLES):
            await RisingEdge(dut.clk_i)
            if self.rd_known(dut.dma_host_intg_inject_i):
                break
            if self.sb.fw_done:
                raise AssertionError("firmware finished before dma_host_intg_inject_i rose")
        else:
            raise AssertionError("dma_host_intg_inject_i never rose")
        m1, mp = ras.mark(), pulse.mark()
        high = ras.high_clocks_since(m0)
        self._ras_verdict("IDLE", high == 0, high_clocks=high, inject_clk=m1.clk, exp=0)

        await self._wait_console("CHK-HOSTINTG-RELEASE")
        rises = ras.rise_clks_since(m1)
        self._ras_verdict(
            "RISE", bool(rises), rises=len(rises), inject_clk=m1.clk, release_clk=ras.clk, exp=">=1"
        )
        if rises:
            sets = pulse.rise_clks_since(mp, "set")
            self._ras_chk.info(
                f"{_RAS}-DELAY",
                rise_clk=rises[0],
                after_inject=rises[0] - m1.clk,
                after_set_term=rises[0] - sets[0] if sets else "n/a",
            )

        clr = await pulse.wait_rise(mp, _PIC_POLL, "clr")
        rise = rises[0] if rises else None
        held_falls = [f for f in ras.fall_clks_since(m1) if f <= clr]
        self._ras_verdict(
            "SHAPE",
            rise is not None and rise <= clr and not held_falls,
            rise_clk=rise,
            clear_pulse_clk=clr,
            falls_to_pulse=held_falls,
            exp="rise_before_pulse_no_fall",
        )

        try:
            await ras.wait_level(0, _PIC_POLL, "host_intg")
        except BitWatchTimeout:
            pass
        after = [f for f in ras.fall_clks_since(m1) if f > clr]
        self._ras_verdict(
            "CLEAR",
            bool(after) and after[0] - clr <= _PIC_POLL,
            clear_pulse_clk=clr,
            fall_clk=after[0] if after else None,
            bound=_PIC_POLL,
        )
        if after:
            self._ras_chk.info(
                f"{_RAS}-FALL", after_clear_pulse=after[0] - clr, chk=f"CHK-{_RAS}-CLEAR"
            )

    async def _check_ras_host_intg(self, m0: BitMark) -> None:
        """Grade the four CHK-RAS-DMA_HOST_INTG_ERR halves, then log the fabric-leg field."""
        try:
            await self._grade_ras_host_intg(m0)
        except AssertionError as exc:
            for half in _RAS_HALVES:
                if half not in self._ras_logged:
                    self._ras_verdict(half, False, not_reached=str(exc))
            return
        # The host-path latch also sets on a non-OKAY fabric response; the cited spec text
        # names only the integrity fault, so this leg is logged and not graded.
        await self._wait_console("CHK-HOSTFABRIC-ARM")
        mf = self._ras.mark()
        dut = cocotb.top
        for _ in range(_MAX_RUN_CYCLES):
            if self.sb.fw_done:
                break
            await RisingEdge(dut.clk_i)
        self._ras_chk.info(
            f"{_RAS}-FABRIC",
            span="CHK-HOSTFABRIC-ARM_to_fw_end",
            rises=self._ras.rises_since(mf),
            falls=len(self._ras.fall_clks_since(mf)),
            level=self._ras.level(),
        )
        await self._ras.stop()
        await self._pulse.stop()

    def _check_refused_writes(self) -> None:
        """CTRL-DMA-REFUSED-WR: each write that a lock refuses reached the DMA CSR port."""
        accesses = [
            b
            for b in self._lsu_tap.beats
            if b.ch in ("aw", "ar")
            and b.addr is not None
            and _DMA_CSR_BASE <= b.addr < _PAST_EXTENT
        ]
        resp = {aw.seq: b for aw, b in write_pairs(self._lsu_tap)}
        shown, bad = [], []
        for reg, pattern in _REFUSED_WRITES.items():
            hits = _find_sequence(accesses, pattern)
            if len(hits) != 1:
                bad.append(f"{reg}: {len(hits)} matches of the access sequence, expected 1")
                continue
            aw, ar = hits[0][-2:]
            b = resp[aw.seq]
            if b is None or b.seq > ar.seq:
                bad.append(f"{reg}: no B before the readback, aw_ps={aw.t_ps} ar_ps={ar.t_ps}")
                continue
            shown.append(
                f"{reg} aw=0x{aw.addr:08x} aw_ps={aw.t_ps} b_ps={b.t_ps} "
                f"bresp={'xz' if b.resp is None else b.resp} readback_ps={ar.t_ps}"
            )
        if bad:
            line = "CTRL-MISSING DMA-REFUSED-WR: " + "; ".join(bad + shown)
            self.logger.error(line)
            raise AssertionError(line)
        self.logger.info("CTRL-DMA-REFUSED-WR PASS: %s", "; ".join(shown))

    async def _check_past_extent_resp(self) -> None:
        """Log INFO-DMA-PAST-EXTENT-RESP, then grade CHK-HOSTFABRIC-BRESP."""
        why = "no DMA write to the address by the firmware end"
        bresp, b_all = "not_seen", []
        tap = self._dma_tap
        if tap is None:
            why = "the CPU was not released"
        else:
            await tap.stop()
            if tap.clk > self._dma_mark.clk:
                ev = tap.since(self._dma_mark)
                hi = _PAST_EXTENT + self._dma_cfg.nbytes
                first = next((a for a in ev.aw if a.addr == _PAST_EXTENT), None)
                if first is not None:
                    end = next(
                        (
                            a.clk
                            for a in ev.aw
                            if a.clk > first.clk and not (_PAST_EXTENT <= (a.addr or 0) < hi)
                        ),
                        None,
                    )
                    b_all = [
                        "xz" if b.resp is None else b.resp
                        for b in ev.b
                        if b.clk >= first.clk and (end is None or b.clk < end)
                    ]
                    bresp = str(b_all[0]) if b_all else "not_seen"
                    why = "" if b_all else "no B handshake after the AW"
        self.logger.info(
            "INFO-DMA-PAST-EXTENT-RESP bresp=%s addr=0x%08x b_all=%s%s: which code is not "
            "graded, the local crossbar has no path from the DMA to the DMA CSR port and no "
            "spec sentence states which refusal code such a request gets; CHK-HOSTFABRIC-BRESP "
            "grades that it is not OKAY",
            bresp,
            _PAST_EXTENT,
            b_all,
            f" ({why})" if why else "",
        )
        ok = bool(b_all) and b_all[0] not in ("xz", 0)
        line = (
            f"CHK-HOSTFABRIC-BRESP {'PASS' if ok else 'FAIL'}: seed={self.random_seed()} "
            f"addr=0x{_PAST_EXTENT:08x} bresp={bresp} exp=known_and_not_OKAY"
            f"{f' ({why})' if why else ''}"
        )
        if not ok:
            self.logger.error(line)
            raise AssertionError(line)
        self.logger.info(line)

    def _check_refused_no_beat(self) -> None:
        """CHK-ERR-NOBEAT: no DMA AR, AW or W handshake in any refused command."""
        marks = [m for m in self._go_marks if m.clk < self._inject_mark.clk]
        cmds = [
            self._dma_tap.between(m0, m1) for m0, m1 in zip(marks, marks[1:] + [self._inject_mark])
        ]
        beats = [(len(c.ar), len(c.aw), len(c.w)) for c in cmds]
        refused = [i for i, c in enumerate(cmds) if c.rises("error")]
        cells = [f"{name}={beats[i]}" for name, i in zip(_REFUSED_CMDS, refused)]
        # The command after the last CHK-ERR-ADDR cell is the recovery copy.
        live_at = refused[6] + 1 if len(refused) == len(_REFUSED_CMDS) else None
        live = beats[live_at] if live_at is not None else (0, 0, 0)
        ok = (
            live_at not in (None, *refused)
            and all(live)
            and not any(any(beats[i]) for i in refused)
        )
        line = (
            f"CHK-ERR-NOBEAT {'PASS' if ok else 'FAIL'}: seed={self.random_seed()} "
            f"commands={len(cmds)} refused={len(refused)} exp={len(_REFUSED_CMDS)} "
            f"(AR, AW, W) {' '.join(cells)} exp=(0, 0, 0) recovery_copy={live} exp=all_nonzero"
        )
        if not ok:
            self.logger.error(line)
            raise AssertionError(line)
        self.logger.info(line)
        # The firmware runs the three width copies, the done_rw1c copy, then the opcode refusal.
        self._check_width_beats(cmds[refused[2] - 4 : refused[2] - 1])

    def _check_width_beats(self, copies: list[DmaTapEvents]) -> None:
        """CHK-WIDTH-BEATS: each width copy issues transactions of its width."""
        nbytes = self._dma_cfg.nbytes
        got = [(len(c.ar), len(c.aw), [b.strb and b.strb.bit_count() for b in c.w]) for c in copies]
        want = [(nbytes // w, nbytes // w, [w] * (nbytes // w)) for w in (1, 2, 4)]
        line = (
            f"CHK-WIDTH-BEATS {'PASS' if got == want else 'FAIL'}: seed={self.random_seed()} "
            f"nbytes={nbytes} (AR, AW, bytes strobed per W) at 1B, 2B, 4B: {got} exp={want}"
        )
        if got != want:
            self.logger.error(line)
            raise AssertionError(line)
        self.logger.info(line)

    def _class_release_mask(self, console: str) -> int:
        """CHK-ERR-CLASS: each firmware check that owns a coverpoint cell printed its PASS line."""
        lines = console.splitlines()
        mask = 0
        for needle, cells in _CLASS_CHECKS:
            if not any(ln.startswith(needle) for ln in lines):
                raise AssertionError(
                    f"CHK-ERR-CLASS FAIL: firmware console has no {needle!r} line, so its "
                    "error legs did not pass"
                )
            for cell in cells:
                mask |= 1 << cell
        self.logger.info(
            "CHK-ERR-CLASS PASS: firmware reported %s; release mask=0x%02x",
            ", ".join(needle.split()[0] for needle, _ in _CLASS_CHECKS),
            mask,
        )
        return mask

    def _parse_console(self) -> int:
        """Grade the firmware console after the run; returns the cell release mask."""
        cfg = self._dma_cfg
        needle = (
            f"SCENARIO src=0x{_SRAM_BASE + cfg.src_off:08x} "
            f"dst=0x{_SRAM_BASE + cfg.dst_off:08x} "
            f"nbytes=0x{cfg.nbytes:08x} "
            f"fill=0x{cfg.fill_seed:08x}"
        )
        console = self.sb.console_text()
        if needle not in console:
            raise AssertionError(
                "firmware did not consume the patched DMA cfg "
                f"(missing {needle!r} in console; patch was inert or the image is stale)"
            )
        mask = self._class_release_mask(console)
        if "CHK-HOSTINTG PASS:" not in console:
            raise AssertionError(
                "firmware console missing CHK-HOSTINTG PASS "
                "(host-path integrity contract was not proven)"
            )
        if "CHK-HOSTFABRIC PASS:" not in console:
            raise AssertionError(
                "firmware console missing CHK-HOSTFABRIC PASS "
                "(host-path fabric non-OKAY contract was not proven)"
            )
        # The two checkers that actually walk the modes and the widths. Logging
        # CHK-RAND-REP without them would put a PASS record in the kept log on a
        # run where the walk failed -- poll_boot returns normally on a firmware
        # FAIL, and the scoreboard verdict lands later.
        for needle, what in (
            ("CHK-COPY-MODE PASS:", "the INCR/FIXED/WRAP walk"),
            ("CHK-CHUNK-DONE PASS:", "the STATUS.chunk_done grade of the two-chunk copy"),
            ("CHK-WIDTH PASS:", "the 1B/2B/4B width walk"),
            ("CHK-ERR-ASID PASS:", "the unencoded-ASID error legs"),
            ("CHK-ERR-SIZE PASS:", "the unencoded-width error leg"),
            ("CHK-ICCM PASS:", "the SRAM->ICCM->SRAM round trip"),
        ):
            if needle not in console:
                raise AssertionError(
                    f"firmware console missing {needle} ({what} did not pass), so "
                    "CHK-RAND-REP has nothing to report"
                )
        return mask

    async def _release_cells(self, mask: int) -> None:
        """Release the held cp_error_class_exclusive cells of the passed checks."""
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        set_dma_basic_pass(mask, self.logger)
        await ClockCycles(dut.clk_i, 2)
        set_dma_basic_pass(0, self.logger)
        await RisingEdge(dut.clk_i)

    async def run_scenario(self) -> None:
        # Override the boot scoreboard's expected banner here (after its own
        # build_phase, which resets it to the hello_world default).
        self.sb.expected_line = _BANNER
        dtcm = self._stage_dtcm()

        async def _open_window() -> None:
            # The CPU is released; every error leg the firmware runs from here
            # is graded stimulus of this leaf.
            set_dma_basic_pass(0, self.logger)
            open_graded_window("sep_dma_basic_test", self.logger)
            self._ras_start()

        try:
            inj = cocotb.start_soon(self._drive_host_intg_inject())
            fabric = cocotb.start_soon(self._check_host_fabric_pin())
            await self.boot_firmware(
                self.sb,
                _ITCM_HEX,
                dtcm,
                rst_vec=_ICCM_BASE >> 1,
                max_run_cycles=_MAX_RUN_CYCLES,
                no_boot_cycles=_NO_BOOT_CYCLES,
                progress_every=_PROGRESS_EVERY,
                after_bring_up_hook=_open_window,
            )
            if self._ras_task is None:
                for half in _RAS_HALVES:
                    self._ras_verdict(half, False, not_reached="the CPU was not released")
            else:
                await self._ras_task
            await inj
            await fabric
            if self._ras_task is not None:
                self._status_task.cancel()
                await self._lsu_tap.stop()
                self._check_refused_writes()
            await self._check_past_extent_resp()
            self._check_refused_no_beat()
            mask = self._parse_console()
            if self._ras_chk.fails:
                raise AssertionError(
                    f"{len(self._ras_chk.fails)} RAS check(s) failed: "
                    + "; ".join(self._ras_chk.fails)
                )
        except BaseException:
            close_graded_window(self.logger)
            raise
        await self._release_cells(mask)
        close_graded_window(self.logger)
        cfg = self._dma_cfg
        self.logger.info(
            "CHK-RAND-REP PASS: walked INCR/FIXED/WRAP at 4B, widths 1B/2B/4B at INCR; "
            "seed=%d nbytes=%d",
            cfg.seed,
            cfg.nbytes,
        )
