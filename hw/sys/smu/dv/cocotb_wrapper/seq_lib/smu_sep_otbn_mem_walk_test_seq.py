# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""OTBN instruction and data memory walk through the memory ports the SMU routes, SEP=1 wrapper.

The OTBN memories are outside the SEP like the Adams Bridge ones: their ports leave the SEP as
``sep_crypto_pka_{imem,dmem}_sram_req_o`` / ``_rsp_i`` and cross ``sep_dtp_wrap`` and ``smu`` to
the macros of ``sep_ip_integration``. Each stored word has 39 bits, all scrambled: 32 data bits and
seven check bits. Most single wrong port bits change the 32-bit word that comes back. "What the walk
cannot tell" below lists the others.

Bring-up, the aperture, the ``ext_in`` transport and the port tap are those of
``smu_sep_abr_mem_kat_test``. No SEP firmware runs.

The register text (``otbn.rdl``, STATUS) gives the encodings, IDLE as 0, and the reset value, the
internal secure wipe. That the wipe needs random numbers is in the OTBN theory of operation
(OpenTitan). The leaf therefore brings the entropy stack up to EDN first, with the register values
and the order of the SEP bench's driver
(``hw/sys/sep/dv/fw/drivers/sep_entropy.h``). Two steps of that driver are omitted: the TRNG reset
pulse in SW_RESET_N, and the first write after it, the reset value to CLOCK_GATE_CTRL.
``+esrc_noise_force`` drives the raw noise the ring oscillators do not produce in simulation. That
part is stimulus and its random numbers are not graded. An entropy boot phase that does not end
fails CHK-OTBNMEM-IDLE, because OTBN cannot become idle without it.

S1  SETUP: the aperture, the egress filter, the SW_RESET_N read and the scratch-SRAM zeroing wait
    of the parent.
S2  WALK: the entropy stack; OTBN STATUS is BUSY_SEC_WIPE_INT before EDN is enabled and IDLE after
    it (CHK-OTBNMEM-IDLE); seeded random words written over the first part of IMEM and of DMEM,
    both read back after both are written, each word equal to the one written (CHK-OTBNMEM-IMEM,
    CHK-OTBNMEM-DMEM); new random words written over the same part of DMEM from the last one to the
    first, and read back (CHK-OTBNMEM-DESCENDING); STATUS still IDLE.
S3  GUARD-OTBNMEM-PORTS, OBS-OTBNMEM-TOGGLE, CHK-OTBNMEM-TIMEOUT-PATHS, CHK-OTBNMEM-NONVAC, as in
    the parent.

What the walk cannot tell. Each memory has one address port for reads and writes, so two swapped
address wires move a word and find it again. The rest of this list comes from a replay of the
recorded port accesses with one bit stuck, and from reading the design. No fault run proves it. The
check bits, [38:32] of each word, are not graded in the write data, the read data and the write
mask: OTBN reports no memory error for a bus read, and the bridge to AXI passes on only the 32 data
bits and the error flag. A stuck address bit is seen only when two walked words then share a row.
That holds for every IMEM address bit and for DMEM address bits 0 to 7. The address scrambling gives
DMEM bits 8 and 9 no such pair in the half of DMEM that the bus reaches, so a stuck one is not seen.
The write mask of IMEM is all ones for every legal write, so a mask bit stuck at 1 changes nothing.
An enable stuck at 1 adds reads. It was not tried, and nothing is claimed about the words read; the
port guard reports it only when the fault is on the SEP side of the point where the bench samples
the port.

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_sep_otbn_mem_walk_test --target compile_smu_chiplet
"""

from __future__ import annotations

from collections import Counter

import cocotb

from seq_lib.esrc_noise import SmuEsrcNoiseDriver
from seq_lib.smu_addr_map import c_header_u32
from seq_lib.smu_sep_abr_mem_kat_test_seq import smu_sep_abr_mem_kat_test_seq
from seq_lib.smu_sep_reset_inflight_test_seq import _REPO, _SEP_ADDR_H, _a

_ESRC_H = _REPO / "hw/ip/entropy_source/regs/gen/c/entropy_source.h"
_OT_REGS = _REPO / "vendor/lowRISC/opentitan/overlay/regs"
_CSRNG_H = _OT_REGS / "csrng/regs/gen/c/csrng.h"
_EDN_H = _OT_REGS / "edn/regs/gen/c/edn.h"


def _esrc(symbol: str) -> int:
    return c_header_u32(_ESRC_H, f"ENTROPY_SOURCE__{symbol}")


def _mubi(header, prefix: str, **fields: bool) -> int:
    """A control word of MuBi4 fields: TRUE or FALSE at each field's bit position."""
    codes = {
        level: c_header_u32(_SEP_ADDR_H, f"MULTIBITBOOL4__{name}")
        for level, name in ((True, "TRUE"), (False, "FALSE"))
    }
    return sum(
        codes[level] << c_header_u32(header, f"{prefix}__{field}_bp")
        for field, level in fields.items()
    )


def _reg(symbol: str) -> int:
    return _a(f"SEP_TOP_{symbol}_BASE_ADDR")


SAMPLE_CLK = _esrc("RING_OSC_ENABLE__SAMPLE_CLK_ENABLE_bm")
# sep_entropy.h, sep_entropy_program_after_reset() then sep_entropy_start_generators(): the
# sources, health tests and whitening on, sampling divided by 64, the CSRNG command words staged.
ENTROPY_CONFIG = (
    (_reg("SEP_CPU_CTRL_EXT_TRNG_SRC_SEL"), 0),
    (_reg("ENTROPY_SOURCE_RING_OSC_ENABLE"), SAMPLE_CLK),
    (
        _reg("ENTROPY_SOURCE_DECORRELATOR_CTRL"),
        63 << _esrc("DECORRELATOR_CTRL__SAMPLE_CLK_DIV_bp"),
    ),
    (_reg("ENTROPY_SOURCE_FIFO_CTRL"), _esrc("FIFO_CTRL__ENABLE_bm")),
    (
        _reg("ENTROPY_SOURCE_HEALTH_TEST_CTRL"),
        _esrc("HEALTH_TEST_CTRL__ENABLE_bm") | 50 << _esrc("HEALTH_TEST_CTRL__REPETITION_LIMIT_bp"),
    ),
    (
        _reg("ENTROPY_SOURCE_CTRL"),
        _esrc("CTRL__MODULE_ENABLE_bm") | _esrc("CTRL__SHA256_WHITENING_ENABLE_bm"),
    ),
    (
        _reg("CSRNG_CTRL"),
        _mubi(
            _CSRNG_H,
            "CSRNG__CTRL",
            ENABLE=True,
            SW_APP_ENABLE=True,
            READ_INT_STATE=True,
            FIPS_FORCE_ENABLE=False,
        ),
    ),
    (_reg("EDN_BOOT_INS_CMD"), 0x0000_0901),
    (_reg("EDN_RESEED_CMD"), 0x0000_0902),
    (_reg("EDN_GENERATE_CMD"), 0x0002_0903),
    (_reg("EDN_MAX_NUM_REQS_BETWEEN_RESEEDS"), 8),
    (_reg("ENTROPY_SOURCE_RING_OSC_ENABLE"), SAMPLE_CLK | _esrc("RING_OSC_ENABLE__ENABLE_bm")),
)
# sep_entropy_enable_edn(): the source is locked, then EDN is enabled last.
ENTROPY_ENABLE = (
    (_reg("ENTROPY_SOURCE_FIPS_LOCK"), _esrc("FIPS_LOCK__LOCK_bm")),
    (
        _reg("EDN_CTRL"),
        _mubi(
            _EDN_H,
            "EDN__CTRL",
            EDN_ENABLE=True,
            BOOT_REQ_MODE=True,
            AUTO_REQ_MODE=True,
            CMD_FIFO_RST=False,
        ),
    ),
)
MAIN_SM = _reg("ENTROPY_SOURCE_MAIN_SM_STATUS")
BOOT_DONE = _esrc("MAIN_SM_STATUS__BOOT_PHASE_DONE_bm")
SM_DEAD = _esrc("MAIN_SM_STATUS__ALERT_bm") | _esrc("MAIN_SM_STATUS__ERR_bm")

OTBN_STATUS = _reg("OTBN_STATUS")
# otbn.rdl, STATUS: IDLE is 0x00, BUSY_SEC_WIPE_INT 0x04, LOCKED 0xFF.
STATUS_IDLE = 0x00
STATUS_WIPE = 0x04
STATUS_LOCKED = 0xFF
# Words walked: half of IMEM and half of the bus-visible DMEM (256 rows of eight words). 2048 words
# of IMEM give each of its scrambled address bits two rows that differ only in that bit.
WALK = (("IMEM", _reg("OTBN_IMEM"), 2048), ("DMEM", _reg("OTBN_DMEM"), 2048))
# Bench reach bounds in clk_smu_i, not specification times.
BOOT_BOUND = 500_000
IDLE_BOUND = 50_000


def _port(addr: int, width: int, mem: str) -> tuple[tuple[str, int], ...]:
    """sep_crypto_pkg::sep_crypto_pka_*_sram_req_t, the type the SEP and SMU port tables give for
    the port, most significant field first. The order only locates a passive probe."""
    return (
        ("clk", 1),
        (f"{mem}.enable", 1),
        (f"{mem}.write", 1),
        (f"{mem}.addr", addr),
        (f"{mem}.wdata", width),
        (f"{mem}.wmask", width),
    )


class smu_sep_otbn_mem_walk_test_seq(smu_sep_abr_mem_kat_test_seq):
    """Random words written to and read from the OTBN memories over ``ext_in``."""

    TAG = "OTBNMEM"
    PORTS = (
        ("sep_crypto_pka_imem_sram_req_o", _port(12, 39, "imem")),
        ("sep_crypto_pka_imem_sram_rsp_i", (("imem.rdata", 39),)),
        ("sep_crypto_pka_dmem_sram_req_o", _port(10, 312, "dmem")),
        ("sep_crypto_pka_dmem_sram_rsp_i", (("dmem.rdata", 312),)),
    )
    ENABLES = (".enable", ".write")
    FENCE = ("SETUP", "WALK")
    S2_SITES = Counter(status=3)
    # One per memory, and the second DMEM pass.
    WORD_CHECKERS = len(WALK) + 1

    async def _idle(self, what: str, bound: int) -> int:
        return await self._poll(
            "IDLE",
            what,
            OTBN_STATUS,
            lambda value: value == STATUS_IDLE,
            lambda value: value == STATUS_LOCKED,
            bound,
        )

    async def _main(self) -> None:
        assert cocotb.plusargs.get("esrc_noise_force") is not None, "+esrc_noise_force is required"
        self._enter("WALK", "S2", "entropy stack, OTBN idle, memory write and read back")
        self._log(f"SEED: RANDOM_SEED={self.seed} (the words written)")
        self.leg = "IDLE"
        SmuEsrcNoiseDriver(self.dut).start()
        for addr, value in ENTROPY_CONFIG:
            await self._word(addr, value)
        boot = await self._poll(
            "IDLE",
            "entropy_boot_phase",
            MAIN_SM,
            lambda value: bool(value & BOOT_DONE),
            lambda value: bool(value & SM_DEAD),
            BOOT_BOUND,
        )
        # OpenTitan, OTBN theory of operation: after reset STATUS is BUSY_SEC_WIPE_INT, and the wipe
        # needs randomness. EDN is still disabled here, so the wipe cannot have ended.
        before = await self._word(OTBN_STATUS)
        if before != STATUS_WIPE:
            self._fail("IDLE", f"STATUS 0x{before:02x} before EDN is enabled, expected 0x04")
        for addr, value in ENTROPY_ENABLE:
            await self._word(addr, value)
        wipe = await self._idle("after_reset", IDLE_BOUND)
        self._log(f"OBSERVATION S2 entropy boot phase {boot}, OTBN idle {wipe} clk_smu_i later")
        words = {name: [self.rng.getrandbits(32) for _ in range(n)] for name, _, n in WALK}
        for name, base, _ in WALK:
            self.leg = name
            await self._write_words(base, words[name])
        for name, base, _ in WALK:
            self.leg = name
            await self._answer(name, [(f"{name} window", base, words[name])])
        # A DMEM row holds eight words. A mask bit that is stuck at 1 damages its word at each write
        # of another word of the row, and the write of the word itself repairs it, so the last word
        # needs the opposite order. An IMEM row holds one word and has no such case.
        name, base, count = WALK[1]
        self.leg = "DESCENDING"
        again = [self.rng.getrandbits(32) for _ in range(count)]
        await self._write_words(base, again, True)
        await self._answer(self.leg, [(f"{name} window, written downwards", base, again)])
        self.leg = "IDLE"
        await self._idle("after_walk", IDLE_BOUND)
        status = await self._word(OTBN_STATUS)
        self._verdict(
            "CHK-OTBNMEM-IDLE",
            f"CHK-OTBNMEM-IDLE: OTBN STATUS 0x{before:02x} before EDN is enabled, IDLE before the "
            f"walk, 0x{status:02x} after it",
            (before, status),
            (STATUS_WIPE, STATUS_IDLE),
        )
        self.steps["S2"] = True
