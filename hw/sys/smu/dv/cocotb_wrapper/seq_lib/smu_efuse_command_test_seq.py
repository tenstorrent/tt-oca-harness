# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP and SMC eFuse read and program commands from the SEP debug system bus.

Both subsystems carry an ``efuse_interface_ctrl`` block (``hw/ip/efuse`` register
description) whose EFUSE_READ_CTRL and EFUSE_PROGRAM_CTRL start one fuse-command
each on the subsystem's fuse-command port, which leaves the SMU for the eFuse
shim of the wrapper. The SEP block is on the SEP map; the SMC block is reached
through the SEP view of the SMC window. A command addresses the fuse bit
written to EFUSE_READ_ADDR or EFUSE_PROGRAM_ADDR before the go bit; an
address at or beyond the fuse array is rejected with the sticky address error
and never leaves as a command (``efuse_interface_ctrl.rdl``, EFUSE_READ_ADDR
and EFUSE_PROGRAM_ADDR: "at or beyond the implemented eFuse size is not
issued"). The SMC array is the ``smc_efuse_map`` size in bits plus the
32 x WORDS supplementary bits, 128 words in the reference wrappers; the SEP
array is the ``sep_efuse_map`` size in bits alone
(``hw/ip/efuse/doc/architecture.adoc``, "Supplementary Fuse Region": "The SEP
has no supplementary fuse region"; ``hw/sys/sep/doc/otp_fuse_controller.adoc``:
"The fuse map is exactly 8192 bits").

S0..S3 are ``smu_dtp_sep_dm_dmi_test``. Then, for the SEP and then the SMC:
S4: a read at bit address 0, and at the spare word with each address bit set
    in turn (addresses inside the array only), completes with ``read_done``
    and no ``read_status`` error. The spare word is the middle of the SEP
    array and the first word of SPARE[1] on the SMC: space no lock field in
    the shadow preloads covers.
S5: programs of bits of the fuse word at the spare word complete without
    error, and a read of that word returns every bit programmed; a program with
    ``efuse_data`` 0, which the description says is ignored, changes nothing.
    ``program_enable`` is cleared before the read: while it is set the controller
    gives the fuse-command port to the program interface
    (``efuse_interface_controller.sv``).
S6: a read and a program at the first address past the array complete with an error, set
    the sticky address errors, and the clear strobes clear them.
S7 (before S5): the bank model fails the first program after reset
    (``+*_efuse_prog_fail_count=1``); every program ends with the SHIM's verify
    read of the word, so a program of a fresh bit reports the error and the bit
    reads clear.
S8 (before S6): every bit of one more word is programmed; the word reads back
    all ones and the unprogrammed word after it all zeros.
"""

from __future__ import annotations

from seq_lib.smu_addr_map import c_header_u32, smc_addr, smc_indexed_addr
from seq_lib.smu_dtp_sep_dm_dmi_test_seq import smu_dtp_sep_dm_dmi_test_seq
from seq_lib.smu_sep_sba_fabric_sweep_test_seq import (
    _REPO_ROOT,
    _SEP_ADDR_H,
    _SMC_ADDR_H,
    smu_sep_sba_fabric_sweep_test_seq,
)

_EFUSE_C = _REPO_ROOT / "hw" / "ip" / "efuse" / "regs" / "gen" / "c"
_EFUSE_H = _EFUSE_C / "efuse_interface_ctrl.h"
_EFUSE_ADDR_H = _EFUSE_C / "efuse_interface_ctrl_addr.h"


def _f(name: str) -> int:
    return c_header_u32(_EFUSE_H, f"EFUSE_INTERFACE_CTRL__{name}")


def _off(name: str) -> int:
    return c_header_u32(_EFUSE_ADDR_H, f"EFUSE_INTERFACE_CTRL_{name}_BASE_ADDR")


STATUS = _off("EFUSE_INTERFACE_CTRL_STATUS")
PROGRAM_CTRL = _off("EFUSE_PROGRAM_CTRL")
PROGRAM_ADDR = _off("EFUSE_PROGRAM_ADDR")
READ_CTRL = _off("EFUSE_READ_CTRL")
READ_ADDR = _off("EFUSE_READ_ADDR")
READ_DATA = _off("EFUSE_READ_INTERFACE_READ_DATA")

READ_ENABLE = _f("EFUSE_READ_CTRL__READ_ENABLE_bm")
READ_GO = _f("EFUSE_READ_CTRL__EFUSE_READ_GO_bm")
READ_DONE = _f("EFUSE_READ_CTRL__READ_DONE_bm")
READ_ERROR = _f("EFUSE_READ_CTRL__READ_STATUS_bm")
PROGRAM_ENABLE = _f("EFUSE_PROGRAM_CTRL__PROGRAM_ENABLE_bm")
PROGRAM_GO = _f("EFUSE_PROGRAM_CTRL__EFUSE_PROGRAM_GO_bm")
PROGRAM_DATA = _f("EFUSE_PROGRAM_CTRL__EFUSE_DATA_bm")
PROGRAM_DONE = _f("EFUSE_PROGRAM_CTRL__PROGRAM_DONE_bm")
PROGRAM_ERROR = _f("EFUSE_PROGRAM_CTRL__PROGRAM_STATUS_bm")
READ_ADDR_ERROR = _f("EFUSE_INTERFACE_CTRL_STATUS__EFUSE_READ_ADDR_ERROR_bm")
PROGRAM_ADDR_ERROR = _f("EFUSE_INTERFACE_CTRL_STATUS__EFUSE_PROGRAM_ADDR_ERROR_bm")
READ_ADDR_ERROR_CLEAR = _f("EFUSE_INTERFACE_CTRL_STATUS__EFUSE_READ_ADDR_ERROR_CLEAR_bm")
PROGRAM_ADDR_ERROR_CLEAR = _f("EFUSE_INTERFACE_CTRL_STATUS__EFUSE_PROGRAM_ADDR_ERROR_CLEAR_bm")

#: Supplementary fuse words of the reference wrappers (the WORDS parameter of the
#: example supplementary region, hw/ip/efuse/doc/architecture.adoc: "128 words in
#: three lock regions"); the SMC fuse array is the map plus these words.
SUPPLEMENTARY_WORDS = 128
SEP_EFUSE_CTRL = c_header_u32(_SEP_ADDR_H, "SEP_TOP_SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_BASE_ADDR")
SEP_MAP_BITS = 8 * c_header_u32(_SEP_ADDR_H, "SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SIZE")
#: hw/ip/efuse/doc/architecture.adoc "Supplementary Fuse Region": "The SEP has no
#: supplementary fuse region", so the SEP array ends with its map and the first
#: address past it is SEP_MAP_BITS (8192, hw/sys/sep/doc/otp_fuse_controller.adoc).
SEP_FUSE_BITS = SEP_MAP_BITS
SMC_EFUSE_CTRL = c_header_u32(_SMC_ADDR_H, "SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_BASE_ADDR")
SMC_MAP_BITS = 8 * smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SIZE")
SMC_FUSE_BITS = SMC_MAP_BITS + 32 * SUPPLEMENTARY_WORDS
#: The spare fuse word each side programs: the middle of the SEP map, the first
#: word of SPARE[1] on the SMC (SPARE[0] is the lock-field target of other leaves).
SEP_SPARE_WORD = SEP_MAP_BITS // 2
SMC_SPARE_WORD = 8 * (
    smc_indexed_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR", 1)
    - smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_BASE_ADDR")
)

PROGRAM_BITS = (0, 7, 18, 31)
WORD_BITS = 32
COMMAND_POLLS = 64


class smu_efuse_command_test_seq(smu_sep_sba_fabric_sweep_test_seq):
    """eFuse read and program commands on both fuse-command ports."""

    def __init__(self, test) -> None:
        super().__init__(test)
        self.steps = {"sep": False, "smc": False}

    async def _rd(self, jtag, addr: int) -> int:
        err, value = await self._sb(jtag, addr, 2)
        if err:
            raise AssertionError(f"eFuse CSR read 0x{addr:08x}: sberror={err}")
        return value

    async def _command(self, jtag, ctrl: int, reg: int, value: int, done: int) -> int:
        await self._sb_ok(jtag, ctrl + reg, 2, value)
        status = 0
        for _ in range(COMMAND_POLLS):
            status = await self._rd(jtag, ctrl + reg)
            if status & done:
                return status
        raise AssertionError(
            f"eFuse command 0x{value:08x} at 0x{ctrl + reg:08x} never finished: "
            f"ctrl=0x{status:08x} status=0x{await self._rd(jtag, ctrl + STATUS):08x}"
        )

    async def _read(self, jtag, ctrl: int, bit: int) -> tuple[int, int]:
        await self._sb_ok(jtag, ctrl + READ_ADDR, 2, bit)
        status = await self._command(jtag, ctrl, READ_CTRL, READ_ENABLE | READ_GO, READ_DONE)
        return int(bool(status & READ_ERROR)), await self._rd(jtag, ctrl + READ_DATA)

    async def _program(self, jtag, ctrl: int, bit: int, *, data: int = 1):
        await self._sb_ok(jtag, ctrl + PROGRAM_ADDR, 2, bit)
        value = PROGRAM_ENABLE | PROGRAM_GO | (PROGRAM_DATA if data else 0)
        status = await self._command(jtag, ctrl, PROGRAM_CTRL, value, PROGRAM_DONE)
        return int(bool(status & PROGRAM_ERROR))

    async def _side(self, jtag, sb, name: str, ctrl: int, fuse_bits: int, word: int) -> None:
        # Every address bit set in turn on top of the unlocked spare word, inside
        # the array; the reads at 0 and there clear and set the spare word's bits.
        walk = [0] + [
            word | (1 << k)
            for k in range((fuse_bits - 1).bit_length())
            if (word | (1 << k)) < fuse_bits
        ]
        reads = {bit: (await self._read(jtag, ctrl, bit))[0] for bit in walk}
        self._log(f"CHK-EFUSE-CMD-READ {name} {reads}")
        sb.expect_eq(
            f"CHK-EFUSE-CMD-READ {name}",
            reads,
            {bit: 0 for bit in walk},
            evidence="CHK-EFUSE-CMD-READ",
        )

        # The bank model fails the first program after reset (the testlist's
        # +*_efuse_prog_fail_count=1): the bit stays clear, and the verify read
        # every program ends with reports it (efuse_bank_model.sv,
        # efuse_interface_shim.sv).
        failed_bit = word + WORD_BITS + 1
        fail_err = await self._program(jtag, ctrl, failed_bit)
        await self._sb_ok(jtag, ctrl + PROGRAM_CTRL, 2, 0)
        _, failed_word = await self._read(jtag, ctrl, failed_bit - 1)
        self._log(f"CHK-EFUSE-CMD-PROGRAM-FAIL {name} error={fail_err} word=0x{failed_word:08x}")
        sb.expect_eq(
            f"CHK-EFUSE-CMD-PROGRAM-FAIL {name}",
            (fail_err, failed_word),
            (1, 0),
            evidence="CHK-EFUSE-CMD-PROGRAM-FAIL",
        )

        _, before = await self._read(jtag, ctrl, word)
        programs = {bit: await self._program(jtag, ctrl, word + bit) for bit in PROGRAM_BITS}
        zero = await self._program(jtag, ctrl, word + 1, data=0)
        # A set program enable holds the fuse-command port for the program
        # interface, so it is cleared before the read.
        await self._sb_ok(jtag, ctrl + PROGRAM_CTRL, 2, 0)
        err, after = await self._read(jtag, ctrl, word)
        mask = sum(1 << bit for bit in PROGRAM_BITS)
        self._log(
            f"CHK-EFUSE-CMD-PROGRAM {name} before=0x{before:08x} programs={programs} "
            f"zero={zero} after=0x{after:08x}"
        )
        sb.expect_eq(
            f"CHK-EFUSE-CMD-PROGRAM {name}",
            (programs, err, after),
            ({bit: 0 for bit in PROGRAM_BITS}, 0, before | mask),
            evidence="CHK-EFUSE-CMD-PROGRAM",
        )

        # Every bit of one more word, so the read data carries each bit set
        # and, on the next read of an unprogrammed word, clear.
        ones = word + 2 * WORD_BITS
        ones_errs = [await self._program(jtag, ctrl, ones + bit) for bit in range(WORD_BITS)]
        await self._sb_ok(jtag, ctrl + PROGRAM_CTRL, 2, 0)
        _, ones_word = await self._read(jtag, ctrl, ones)
        _, zero_word = await self._read(jtag, ctrl, ones + WORD_BITS)
        self._log(
            f"CHK-EFUSE-CMD-WORD {name} errors={sum(ones_errs)} word=0x{ones_word:08x} "
            f"next=0x{zero_word:08x}"
        )
        sb.expect_eq(
            f"CHK-EFUSE-CMD-WORD {name}",
            (sum(ones_errs), ones_word, zero_word),
            (0, (1 << WORD_BITS) - 1, 0),
            evidence="CHK-EFUSE-CMD-WORD",
        )

        read_err, _ = await self._read(jtag, ctrl, fuse_bits)
        program_err = await self._program(jtag, ctrl, fuse_bits)
        await self._sb_ok(jtag, ctrl + PROGRAM_CTRL, 2, 0)
        sticky = await self._rd(jtag, ctrl + STATUS) & (READ_ADDR_ERROR | PROGRAM_ADDR_ERROR)
        await self._sb_ok(jtag, ctrl + STATUS, 2, READ_ADDR_ERROR_CLEAR | PROGRAM_ADDR_ERROR_CLEAR)
        cleared = await self._rd(jtag, ctrl + STATUS) & (READ_ADDR_ERROR | PROGRAM_ADDR_ERROR)
        self._log(
            f"CHK-EFUSE-CMD-OOB {name} bit={fuse_bits} read={read_err} program={program_err} "
            f"sticky=0x{sticky:x} cleared=0x{cleared:x}"
        )
        sb.expect_eq(
            f"CHK-EFUSE-CMD-OOB {name}",
            (read_err, program_err, sticky, cleared),
            (1, 1, READ_ADDR_ERROR | PROGRAM_ADDR_ERROR, 0),
            evidence="CHK-EFUSE-CMD-OOB",
        )
        self.steps[name] = True

    async def run(self) -> None:
        await smu_dtp_sep_dm_dmi_test_seq.run(self)
        sb = self.test.env.scoreboard
        jtag = self.jtag
        self.smc_base = int(self.dut.smc_global_base_o.value)
        await self._side(jtag, sb, "sep", SEP_EFUSE_CTRL, SEP_FUSE_BITS, SEP_SPARE_WORD)
        await self._side(
            jtag, sb, "smc", self._smc_view(SMC_EFUSE_CTRL), SMC_FUSE_BITS, SMC_SPARE_WORD
        )
