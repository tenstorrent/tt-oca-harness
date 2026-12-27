# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The eFuse guard judging a read and a program by the field they target.

`efuse_guard.sv` sits between the eFuse read and program interfaces and the
bank, and looks up the field a request targets to apply that field's
hardware locks: `hw/ip/efuse/doc/architecture.adoc` gives every shadow field a
read lock and a write lock in `LOCKS`, and a locked access is answered rather
than executed. `smc_efuse_lock_guard_test` drives the locks on the shadow
register path; every other leaf that uses the read or program interface
targets bit 0, which lies in `LOCKS` itself, a field hardware never applies
locks to, so none of them exercises the guard's field lookup.

This leaf targets SPARE fields, whose locks the default image leaves clear
(the sequence checks), and sets their locks through the `HARNESS_LOCKS` CSR, which is
write-1-to-set:

* **An unlocked read.** The default image leaves every SPARE word at zero, so a
  read of one cannot tell a disclosed word from a withheld one. One bit of
  SPARE[0] is therefore first set by an unlocked program, and a read of the
  word through the read interface must then complete without error and return
  the asset word with that bit set.
* **A read-locked read.** With SPARE[0]'s read lock set, the same read must
  complete with `READ_STATUS` set and `EFUSE_REQ_ERROR` raised, and must not
  return the word.
* **A write-locked program.** With SPARE[1]'s write lock set, a program of a
  bit the asset holds at 0 must complete with `PROGRAM_STATUS` set and
  `EFUSE_REQ_ERROR` raised. The command never reaches the bank: a read of the
  word afterwards must still return the asset's value.
* **A program verifies its bit.** Every program ends with the SHIM's verify
  read of the programmed word (`efuse_interface_shim.sv`). The leaf does not
  trust the command: a read of the word through the read interface must show
  the bit burnt, and a second program of the same bit, whose verify read finds
  it already set, must complete without error. The mismatch side of the verify
  read, `PROGRAM_STATUS` set when the bank keeps the bit clear, is
  `smc_efuse_otp_burn_shadow_test` (`CHK-EFUSE-OTP-PROGRAM-FAIL`).
* **A program whose write answers PSLVERR.** The reference SHIM sets the
  program `status` when the write or its read-back answers PSLVERR, or when the
  bit did not stick (`architecture.adoc`). A third program of the SPARE[2] bit,
  already set, with the bank's write-phase response forced to PSLVERR
  (`tb_efuse_write_pslverr_inject`), must complete with `PROGRAM_STATUS` set: its
  verify read finds the bit set, so only the write error can report the failure.

* **Requests while `EFUSE_REQ_ERROR` is set.** The error "must be cleared by
  writing 1" (`efuse_interface_ctrl.rdl`); before it is, a read and a
  program of SPARE_TAIL[0] must both be refused, and the program must not burn.
* **Timeouts configured but not reached.** A program with the program
  timeout enabled at its reset length, and another with the timeout disabled
  and its length 0, must both complete; a program with no data bit
  must fail; and a read with the read timeout disabled at length 0 must return
  exactly the two bits programmed.

* **Every request is shown to land.** The done bit "cleared when the next ... go is
  accepted; a refused request leaves it set and updates" the status
  (`efuse_interface_ctrl.rdl`), so a done bit read as 1 may belong to the request
  before. `_request` therefore watches the done output from before the GO write: an
  accepted request has to clear it, and a refused one has to move the status bit or
  `EFUSE_REQ_ERROR` from 0 to 1. The refused requests are ordered so that one of the two
  reads 0 before each of them.

Locks set through `HARNESS_LOCKS` hold until reset, so SPARE[0] and SPARE[1] are left
locked; no other leaf in the run uses them.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import efuse_ifc_u32, smc_addr, smc_efuse_map_u32, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_efuse_read_program_timeout_test_seq import (
    PROG_DATA,
    PROG_DONE,
    PROG_EN,
    PROG_ERR,
    PROG_GO,
    PROG_TMO,
    PROGRAM_CTRL,
    READ_CTRL,
    READ_DATA,
    READ_DONE,
    READ_EN,
    READ_ERR,
    READ_GO,
    READ_TMO,
    REQ_ERR,
    REQ_ERR_CLR,
    STATUS,
    TMO_CYC_RST_P,
    TMO_CYC_RST_R,
    TMO_EN_P,
)
from .smc_efuse_vip_utils import EFUSE_MAP_BASE, efuse_preload_word_at

LOCKS = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_HARNESS_LOCKS_BASE_ADDR")
READ_FIELD = 0
PROGRAM_FIELD = 1
READ_WORD_ADDR = smc_indexed_addr(
    "SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR", READ_FIELD
)
PLAIN_FIELD = 2
QUIET_FIELD = "_TAIL[0]"
QUIET_WORD_ADDR = smc_indexed_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_TAIL_BASE_ADDR", 0)
PLAIN_WORD_ADDR = smc_indexed_addr(
    "SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR", PLAIN_FIELD
)
PROGRAM_WORD_ADDR = smc_indexed_addr(
    "SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR", PROGRAM_FIELD
)
READ_LOCK = smc_efuse_map_u32(f"SMC_EFUSE_MAP__HARNESS_LOCKS__SPARE{READ_FIELD}_READ_LOCK_bm")
WRITE_LOCK = smc_efuse_map_u32(f"SMC_EFUSE_MAP__HARNESS_LOCKS__SPARE{PROGRAM_FIELD}_WRITE_LOCK_bm")
ADDR_BM = efuse_ifc_u32("EFUSE_INTERFACE_CTRL__EFUSE_READ_ADDR__EFUSE_ADDR_bm")
PROGRAM_ADDR = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_PROGRAM_ADDR_BASE_ADDR")
READ_ADDR = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_READ_ADDR_BASE_ADDR")
_LOCKS_BYTES = 8
_POLL = 10_000


def _bit_addr(map_addr: int, bit: int = 0) -> int:
    """The eFuse bit address of `bit` in the word at SMC_EFUSE_MAP address `map_addr`."""
    return ((map_addr - EFUSE_MAP_BASE) * 8 + bit) & ADDR_BM


class smc_efuse_guard_target_test_seq(SmcCsrSeq):
    """Read and program SPARE fields through the interfaces, unlocked and locked."""

    def __init__(self, name: str = "smc_efuse_guard_target_test_seq") -> None:
        super().__init__(name)
        self.landed: list[tuple[str, str]] = []

    async def _wait(self, addr: int, mask: int, label: str) -> int:
        value = 0
        for _ in range(_POLL):
            value = await self.csr_read(label, addr)
            if value & mask:
                return value
            await RisingEdge(cocotb.top.clk_smc_i)
        raise AssertionError(f"{label}: 0x{mask:x} never set (0x{value:08x})")

    async def _count_done_low(self, probe, count: list[int]) -> None:
        """Count the clk_smc_i edges on which the done output `probe` reads 0."""
        while True:
            await RisingEdge(cocotb.top.clk_smc_i)
            assert probe.value.is_resolvable, f"{probe._name} is X/Z"
            count[0] += int(probe.value) == 0

    async def _request(self, label: str, kind: str, cmd: int) -> int:
        """Issue a GO, wait for done, require the request to have landed; return the control word."""
        dut = cocotb.top
        ctrl_addr, done, err, probe = {
            "read": (READ_CTRL, READ_DONE, READ_ERR, dut.tb_efuse_read_done),
            "program": (PROGRAM_CTRL, PROG_DONE, PROG_ERR, dut.tb_efuse_program_done),
        }[kind]
        ctrl0 = await self.csr_read(f"{label}_CTRL_BEFORE", ctrl_addr)
        status0 = await self.csr_read(f"{label}_STATUS_BEFORE", STATUS)
        low = [0]
        watch = cocotb.start_soon(self._count_done_low(probe, low))
        try:
            await self.csr_write(f"{label}_GO", ctrl_addr, cmd)
            ctrl = await self._wait(ctrl_addr, done, f"{label}_DONE")
        finally:
            watch.cancel()
        status = await self.csr_read(f"{label}_STATUS_AFTER", STATUS)
        if low[0]:
            how = "accepted"
        elif ctrl & err and not ctrl0 & err:
            how = "refused_status_rose"
        elif status & REQ_ERR and not status0 & REQ_ERR:
            how = "refused_req_error_rose"
        else:
            raise AssertionError(
                f"{label}: no sign that this {kind} request was taken: done stayed 1 from before "
                f"the GO write, the control word went 0x{ctrl0:08x} -> 0x{ctrl:08x} and STATUS "
                f"0x{status0:08x} -> 0x{status:08x}"
            )
        self.landed.append((label, how))
        cocotb.log.info(
            "LANDED %s: %s (done low on %d clk_smc_i edges, control 0x%08x -> 0x%08x, STATUS "
            "0x%08x -> 0x%08x)",
            label,
            how,
            low[0],
            ctrl0,
            ctrl,
            status0,
            status,
        )
        return ctrl

    async def _read(self, label: str, bit_addr: int) -> tuple[int, int]:
        await self.csr_write(f"{label}_ADDR", READ_ADDR, bit_addr)
        ctrl = await self._request(label, "read", READ_GO | READ_EN)
        data = await self.csr_read(f"{label}_DATA", READ_DATA)
        await self.csr_write(f"{label}_IDLE", READ_CTRL, 0)
        return ctrl, data

    async def _clear_req_err(self, label: str) -> None:
        await self.csr_write(f"{label}_ERR_CLR", STATUS, REQ_ERR_CLR)
        await self.csr_write(f"{label}_ERR_CLR0", STATUS, 0)
        status = await self.csr_read(f"{label}_ERR_CLEARED", STATUS)
        assert not status & REQ_ERR, f"{label}: EFUSE_REQ_ERROR did not clear (0x{status:08x})"

    async def _set_lock(self, label: str, bit: int) -> None:
        item = SmcSysAxiItem(f"wr_{label}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = LOCKS
        item.length = _LOCKS_BYTES
        item.wdata = bit
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        got = await self.csr_read(f"{label}_RB", LOCKS)
        assert got & bit, f"{label}: LOCKS reads 0x{got:08x} without bit 0x{bit:x}"

    async def _tmo(self, label: str, addr: int, value: int) -> None:
        """Write a timeout register and require the written word in the read-back."""
        await self.csr_write(label, addr, value)
        got = await self.csr_read(f"{label}_RB", addr)
        assert got == value, (
            f"{label}: the timeout register reads 0x{got:08x} after 0x{value:08x} was written"
        )

    async def _program(self, label: str, bit_addr: int, data: int) -> int:
        await self.csr_write(f"{label}_ADDR", PROGRAM_ADDR, bit_addr)
        cmd = PROG_GO | PROG_EN | (PROG_DATA if data else 0)
        ctrl = await self._request(label, "program", cmd)
        await self.csr_write(f"{label}_IDLE", PROGRAM_CTRL, 0)
        return ctrl

    async def _read_blocked_while_error(self) -> None:
        """With EFUSE_REQ_ERROR still set, a read must be refused."""
        ctrl, _ = await self._read("ERR_HELD_READ", _bit_addr(QUIET_WORD_ADDR))
        assert ctrl & READ_ERR, (
            f"with EFUSE_REQ_ERROR set, a read with READ_ENABLE completed without READ_STATUS "
            f"(READ_CTRL=0x{ctrl:08x}); the error masks the enable until it is cleared"
        )

    async def _program_blocked_while_error(self) -> None:
        """With EFUSE_REQ_ERROR still set, a program must be refused."""
        word = efuse_preload_word_at(QUIET_WORD_ADDR)
        free = [b for b in range(32) if not (word >> b) & 1]
        ctrl = await self._program("ERR_HELD_PROGRAM", _bit_addr(QUIET_WORD_ADDR, free[-1]), 1)
        assert ctrl & PROG_ERR, (
            f"with EFUSE_REQ_ERROR set, a program with PROGRAM_ENABLE completed without "
            f"PROGRAM_STATUS (PROGRAM_CTRL=0x{ctrl:08x})"
        )

    async def _quiet_timeouts_and_empty_data(self) -> None:
        """Timeouts configured but not reached, and a program carrying no data."""
        word = efuse_preload_word_at(QUIET_WORD_ADDR)
        free = [b for b in range(32) if not (word >> b) & 1]
        assert len(free) >= 3, f"SPARE{QUIET_FIELD} word 0 has fewer than three clear bits"
        await self._tmo("TMO_P_ON", PROG_TMO, TMO_EN_P | TMO_CYC_RST_P)
        ctrl = await self._program("TMO_ON", _bit_addr(QUIET_WORD_ADDR, free[0]), 1)
        assert not ctrl & PROG_ERR, (
            f"a program with the program timeout enabled at its reset length failed "
            f"(PROGRAM_CTRL=0x{ctrl:08x}); the bank answers long before it"
        )
        await self._tmo("TMO_P_OFF_ZERO", PROG_TMO, 0)
        await self._tmo("TMO_R_OFF_ZERO", READ_TMO, 0)
        ctrl = await self._program("TMO_OFF", _bit_addr(QUIET_WORD_ADDR, free[1]), 1)
        assert not ctrl & PROG_ERR, (
            f"a program with the program timeout disabled and its length 0 failed "
            f"(PROGRAM_CTRL=0x{ctrl:08x}); a disabled timeout never fires"
        )
        ctrl = await self._program("NO_DATA", _bit_addr(QUIET_WORD_ADDR, free[2]), 0)
        assert ctrl & PROG_ERR, (
            f"a program carrying no data bit completed without PROGRAM_STATUS "
            f"(PROGRAM_CTRL=0x{ctrl:08x})"
        )
        ctrl, data = await self._read("TMO_READ", _bit_addr(QUIET_WORD_ADDR))
        want = word | (1 << free[0]) | (1 << free[1])
        await self.csr_write("TMO_P_RESTORE", PROG_TMO, TMO_CYC_RST_P)
        await self.csr_write("TMO_R_RESTORE", READ_TMO, TMO_CYC_RST_R)
        assert not ctrl & READ_ERR and data == want, (
            f"SPARE{QUIET_FIELD} reads 0x{data:08x} (READ_CTRL=0x{ctrl:08x}) with the read "
            f"timeout disabled at length 0; the two programmed bits make it 0x{want:08x}, and "
            f"neither the no-data program nor the one refused under EFUSE_REQ_ERROR may add a bit"
        )
        cocotb.log.info(
            "CHK-EFUSE-QUIET-TIMEOUTS: with EFUSE_REQ_ERROR set a read and a program were both "
            "refused; a program completed with the program timeout enabled at its "
            "reset length and another with it disabled at length 0; a program with no data bit "
            "failed; and a read with the read timeout disabled at length 0 returned 0x%08x, "
            "exactly the two programmed bits; every request of the leaf was seen to land: %s",
            want,
            ", ".join(f"{label}={how}" for label, how in self.landed),
        )

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        locks = await self.csr_read("LOCKS_ENTRY", LOCKS)
        assert not locks & (READ_LOCK | WRITE_LOCK), (
            f"LOCKS=0x{locks:08x}: a lock this leaf sets is already set"
        )
        await self._clear_req_err("ENTRY")

        read_bit = _bit_addr(READ_WORD_ADDR)
        asset_word = efuse_preload_word_at(READ_WORD_ADDR)
        free = [b for b in range(32) if not (asset_word >> b) & 1]
        assert free, f"SPARE[{READ_FIELD}] word 0 is all ones in the asset"
        ctrl = await self._program("MARK", _bit_addr(READ_WORD_ADDR, free[0]), 1)
        assert not ctrl & PROG_ERR, (
            f"an unlocked program of SPARE[{READ_FIELD}] bit {free[0]} failed "
            f"(PROGRAM_CTRL=0x{ctrl:08x})"
        )
        read_word = asset_word | (1 << free[0])
        ctrl, data = await self._read("OPEN", read_bit)
        status = await self.csr_read("OPEN_STATUS", STATUS)
        assert not ctrl & READ_ERR and not status & REQ_ERR and data == read_word, (
            f"unlocked read of SPARE[{READ_FIELD}]: READ_CTRL=0x{ctrl:08x} STATUS=0x"
            f"{status:08x} data=0x{data:08x}; the asset word with the bit just programmed is "
            f"0x{read_word:08x}"
        )

        await self._set_lock("READ_LOCK", READ_LOCK)
        ctrl, data = await self._read("LOCKED", read_bit)
        status = await self.csr_read("LOCKED_STATUS", STATUS)
        assert ctrl & READ_ERR and status & REQ_ERR, (
            f"read-locked read of SPARE[{READ_FIELD}]: READ_CTRL=0x{ctrl:08x} "
            f"STATUS=0x{status:08x}; READ_STATUS and EFUSE_REQ_ERROR must both set"
        )
        assert data != read_word, (
            f"read-locked read of SPARE[{READ_FIELD}] returned the word 0x{data:08x}"
        )
        # The last program completed without error, so a refusal shows as PROGRAM_STATUS rising.
        await self._program_blocked_while_error()
        await self._clear_req_err("LOCKED")
        cocotb.log.info(
            "CHK-EFUSE-GUARD-READ-TARGET: after an unlocked program of one bit, a "
            "read of SPARE[%d] through the read interface returned 0x%08x with no error; with "
            "its read lock set the same read set READ_STATUS and EFUSE_REQ_ERROR and returned "
            "0x%08x instead",
            READ_FIELD,
            read_word,
            data,
        )

        program_word = efuse_preload_word_at(PROGRAM_WORD_ADDR)
        zero_bits = [b for b in range(32) if not (program_word >> b) & 1]
        assert zero_bits, f"SPARE[{PROGRAM_FIELD}] word 0 is all ones in the asset"
        program_bit = _bit_addr(PROGRAM_WORD_ADDR, zero_bits[0])
        # Leaves READ_STATUS at 0, so the read refused below shows as READ_STATUS rising.
        ctrl, data = await self._read("BEFORE", _bit_addr(PROGRAM_WORD_ADDR))
        assert not ctrl & READ_ERR and data == program_word, (
            f"SPARE[{PROGRAM_FIELD}] reads 0x{data:08x} (READ_CTRL=0x{ctrl:08x}) before the "
            f"write-locked program; the asset holds 0x{program_word:08x}"
        )
        await self._set_lock("WRITE_LOCK", WRITE_LOCK)
        ctrl = await self._program("PROGRAM", program_bit, 1)
        status = await self.csr_read("PROGRAM_STATUS", STATUS)
        assert ctrl & PROG_ERR and status & REQ_ERR, (
            f"write-locked program of SPARE[{PROGRAM_FIELD}]: PROGRAM_CTRL=0x{ctrl:08x} "
            f"STATUS=0x{status:08x}; PROGRAM_STATUS and EFUSE_REQ_ERROR must both set"
        )
        await self._read_blocked_while_error()
        await self._clear_req_err("PROGRAM")
        ctrl, data = await self._read("AFTER", _bit_addr(PROGRAM_WORD_ADDR))
        assert not ctrl & READ_ERR and data == program_word, (
            f"after the refused program SPARE[{PROGRAM_FIELD}] reads 0x{data:08x} "
            f"(READ_CTRL=0x{ctrl:08x}); the asset holds 0x{program_word:08x}"
        )
        cocotb.log.info(
            "CHK-EFUSE-GUARD-PROGRAM-TARGET: with SPARE[%d]'s write lock set, a program "
            "of bit %d set PROGRAM_STATUS and EFUSE_REQ_ERROR, and the word still read "
            "0x%08x through the read interface afterwards",
            PROGRAM_FIELD,
            zero_bits[0],
            program_word,
        )

        plain_word = efuse_preload_word_at(PLAIN_WORD_ADDR)
        plain_free = [b for b in range(32) if not (plain_word >> b) & 1]
        assert plain_free, f"SPARE[{PLAIN_FIELD}] word 0 is all ones in the asset"
        plain_bit = _bit_addr(PLAIN_WORD_ADDR, plain_free[0])
        ctrl = await self._program("PLAIN", plain_bit, 1)
        assert not ctrl & PROG_ERR, (
            f"a program of SPARE[{PLAIN_FIELD}] bit {plain_free[0]} failed "
            f"(PROGRAM_CTRL=0x{ctrl:08x})"
        )
        want = plain_word | (1 << plain_free[0])
        ctrl, data = await self._read("PLAIN_READ", _bit_addr(PLAIN_WORD_ADDR))
        assert not ctrl & READ_ERR and data == want, (
            f"after the program SPARE[{PLAIN_FIELD}] reads 0x{data:08x} "
            f"(READ_CTRL=0x{ctrl:08x}); with the bit burnt it is 0x{want:08x}"
        )
        ctrl = await self._program("PLAIN_CHECK", plain_bit, 1)
        assert not ctrl & PROG_ERR, (
            f"a second program of the bit just burnt reported a verify mismatch "
            f"(PROGRAM_CTRL=0x{ctrl:08x}); its verify read must find the bit set"
        )
        cocotb.log.info(
            "CHK-EFUSE-PROGRAM-VERIFY: a program of SPARE[%d] bit %d completed without "
            "error, the read interface then returned 0x%08x with the bit set, and a second "
            "program of the same bit, whose verify read finds it already set, completed without error",
            PLAIN_FIELD,
            plain_free[0],
            want,
        )
        await self._write_pslverr(plain_bit, want)
        await self._quiet_timeouts_and_empty_data()

    async def _write_pslverr(self, bit_addr: int, word: int) -> None:
        """A program of a bit already set, with PSLVERR on the write phase, must fail."""
        dut = cocotb.top
        dut.tb_efuse_write_pslverr_inject.value = 1
        try:
            prog_ctrl = await self._program("WR_PSLVERR", bit_addr, 1)
        finally:
            dut.tb_efuse_write_pslverr_inject.value = 0
        assert prog_ctrl & PROG_ERR, (
            f"a program whose bank write answered PSLVERR completed without PROGRAM_STATUS "
            f"(PROGRAM_CTRL=0x{prog_ctrl:08x}); the bit already reads 1, so the verify read passes "
            f"and only the write error can report the failed program"
        )
        status = await self.csr_read("WR_PSLVERR_STATUS", STATUS)
        assert not status & REQ_ERR, (
            f"a program whose bank write answered PSLVERR raised EFUSE_REQ_ERROR "
            f"(STATUS=0x{status:08x}); only a lock refusal raises it"
        )
        ctrl, data = await self._read("WR_PSLVERR_READ", _bit_addr(PLAIN_WORD_ADDR))
        assert not ctrl & READ_ERR and data == word, (
            f"after the PSLVERR program SPARE[{PLAIN_FIELD}] reads 0x{data:08x} "
            f"(READ_CTRL=0x{ctrl:08x}); it held 0x{word:08x}"
        )
        cocotb.log.info(
            "CHK-EFUSE-PROGRAM-WRITE-PSLVERR: a program of SPARE[%d]'s already-set bit with the "
            "write phase answering PSLVERR completed with PROGRAM_STATUS set "
            "(PROGRAM_CTRL=0x%08x), and the word still read 0x%08x",
            PLAIN_FIELD,
            prog_ctrl,
            word,
        )
