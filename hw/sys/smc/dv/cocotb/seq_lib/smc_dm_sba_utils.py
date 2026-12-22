# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""System bus access through the CPU Debug Module, as a register access path for sequences.

The Debug Module's system bus engine is an initiator inside the CPU cluster, so it reaches the
cluster units (PLIC, CLINT, bus error units) that lie above the 16 MiB local window and
therefore answer DECERR on the inbound AXI ports (memmap.adoc, Address Space Organization).
Accesses follow RISC-V External Debug Support 0.13.2 sections 3.12.21 to 3.12.26: `sbcs`
selects the width and clears `sberror`, a write of `sbdata0` starts a write, a write of
`sbaddress0` with `sbreadonaddr` starts a read.

Every read is made with `sbautoincrement` set, and after a read that answered OKAY `sbaddress0` is
read back: it has to hold the address past the access. cpu.adoc (Debug): "A system bus access
requested while the uncore reset is applied is not started and is not replayed after the release.
No DMI register reports it: `sbcs` reads `sbbusy` 0 and `sberror` 0, as after a completed access,
`sbaddress0` does not advance under `sbautoincrement`, and a write leaves its target unchanged."
Without the check such a read would return whatever `sbdata0` held, which after a write is the word
just written, so a read-back would match its own write.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles

from .smc_addr_map import smc_addr
from .smc_cpu_vip_utils import (
    CPU_CTRL_RESET_CTRL,
    CPU_RESET_CTRL_DEBUG_RELEASE,
    cpu_ctrl_u32,
)
from .smc_jtag_protocol_vip import SmcJtagTap

DMI_SBCS = 0x38
DMI_SBADDRESS0 = 0x39
DMI_SBADDRESS1 = 0x3A
DMI_SBDATA0 = 0x3C
DMI_SBDATA1 = 0x3D

SBCS_BUSYERROR = 1 << 22
SBCS_BUSY = 1 << 21
SBCS_READONADDR = 1 << 20
SBCS_ACCESS_SHIFT = 17
SBCS_AUTOINCREMENT = 1 << 16
SBCS_ERROR_SHIFT = 12
SBCS_ERROR_MASK = 0x7
SBCS_ERROR_CLEAR = SBCS_ERROR_MASK << SBCS_ERROR_SHIFT

SBACCESS_32 = 2
SBACCESS_64 = 3
SBBUSY_BOUND = 16
DEBUG_RELEASE_CYCLES = 64

# Waits of `SmcDmSba.open` and of every DMI operation, for a sequence's bounded-wait record. The
# Debug Module polls and the DMI busy retries are enforced in seq_lib/smc_jtag_protocol_vip.py.
OPEN_WAITS = (
    f"debug_release={DEBUG_RELEASE_CYCLES}cyc(fixed) dmactive_poll=16dmi-reads "
    "dmstatus_poll=16dmi-reads dmi_busy=4retries-per-operation,each-access-reissued-once"
    "(enforced-by=seq_lib/smc_jtag_protocol_vip.py)"
)

_DEBUG_RESET_N = cpu_ctrl_u32("CPU_CTRL__RESET_CTRL__DEBUG_RESET_N_N0_SCAN_bm")
_UNCORE_RESET_N = cpu_ctrl_u32("CPU_CTRL__RESET_CTRL__UNCORE_RESET_N_N0_SCAN_bm")
_RESET_APPLIED = cpu_ctrl_u32("CPU_CTRL__RESET_TIMEOUT__RESET_APPLIED_bm")
_RESET_TIMEOUT = smc_addr("SMC_TOP_SMC_CPU_CTRL_RESET_TIMEOUT_BASE_ADDR")
_ACCESS_BY_LENGTH = {4: SBACCESS_32, 8: SBACCESS_64}


class SmcDmSba:
    """Debug Module system bus reads and writes for the sequence ``seq`` (an ``SmcCsrSeq``)."""

    def __init__(self, seq, name: str) -> None:
        self._seq = seq
        self._tap = SmcJtagTap(name=name)
        self._abits = 7
        self._idle = 5
        self.accesses = 0
        self.max_polls = 0
        self.last = "none"

    async def open(self) -> None:
        """Release the Debug Module reset over the inbound port, bring the TAP up and clear
        `sbaddress1`, which every access then leaves at 0.

        `RESET_CTRL` is left with the Debug Module released. The system bus engine is reset
        with the cluster uncore, so the uncore reset has to be released and no reset applied
        (cpu.adoc, Debug) before an access counts.
        """
        await self._seq.csr_write(
            "CPU_CTRL_DEBUG_RESET_RELEASE",
            CPU_CTRL_RESET_CTRL,
            CPU_RESET_CTRL_DEBUG_RELEASE,
            length=8,
        )
        await ClockCycles(cocotb.top.clk_smc_i, DEBUG_RELEASE_CYCLES)
        reset_ctrl = await self._seq.csr_read(
            "CPU_CTRL_RESET_CTRL_RB", CPU_CTRL_RESET_CTRL, length=8
        )
        assert reset_ctrl & _DEBUG_RESET_N, (
            f"debug_reset_n not set in RESET_CTRL (got 0x{reset_ctrl:X})"
        )
        assert reset_ctrl & _UNCORE_RESET_N, (
            f"uncore_reset_n not set in RESET_CTRL (got 0x{reset_ctrl:X}); the system bus engine "
            f"is held in reset"
        )
        reset_timeout = await self._seq.csr_read(
            "CPU_CTRL_RESET_TIMEOUT_RB", _RESET_TIMEOUT, length=8
        )
        assert not reset_timeout & _RESET_APPLIED, (
            f"RESET_TIMEOUT.reset_applied set (got 0x{reset_timeout:X}); a system bus access "
            f"requested now is not started"
        )
        self._tap.init_signals()
        await self._tap.reset_tap()
        await self._tap.read_idcode(check=True)
        await self._tap.read_dmstatus()
        dtmcs = await self._tap.read_dtmcs()
        self._abits = ((dtmcs >> 4) & 0x3F) or 7
        self._idle = max((dtmcs >> 12) & 0x7, 5)
        await self._dmi_write(DMI_SBADDRESS1, 0)

    async def dmi_write(self, addr: int, data: int) -> None:
        """Write a Debug Module register over DMI."""
        await self._dmi_write(addr, data)

    async def _dmi_read(self, addr: int) -> int:
        return await self._tap.dmi_read(addr, abits=self._abits, idle=self._idle)

    async def _dmi_write(self, addr: int, data: int) -> None:
        await self._tap.dmi_write(addr, data, abits=self._abits, idle=self._idle)

    async def _wait_idle(self, label: str) -> int:
        """Read `sbcs` until `sbbusy` is 0 and return `sberror`; raise after SBBUSY_BOUND reads."""
        sbcs = 0
        for n in range(1, SBBUSY_BOUND + 1):
            sbcs = await self._dmi_read(DMI_SBCS)
            if not sbcs & SBCS_BUSY:
                assert not sbcs & SBCS_BUSYERROR, f"{label}: sbbusyerror set, sbcs=0x{sbcs:08X}"
                self.max_polls = max(self.max_polls, n)
                return (sbcs >> SBCS_ERROR_SHIFT) & SBCS_ERROR_MASK
        raise AssertionError(
            f"{label}: sbbusy still set after {SBBUSY_BOUND} sbcs reads; last sbcs=0x{sbcs:08X}; "
            f"last system bus access {self.last}"
        )

    async def try_write(self, label: str, addr: int, data: int, length: int = 4) -> int:
        """Write ``length`` bytes at ``addr``; return `sberror` (0 when the bus answered OKAY)."""
        access = _ACCESS_BY_LENGTH[length]
        assert addr >> 32 == 0, f"{label}: address 0x{addr:x} above 4 GiB (sbaddress1 is held at 0)"
        await self._dmi_write(DMI_SBCS, (access << SBCS_ACCESS_SHIFT) | SBCS_ERROR_CLEAR)
        await self._dmi_write(DMI_SBADDRESS0, addr)
        if length == 8:
            await self._dmi_write(DMI_SBDATA1, (data >> 32) & 0xFFFF_FFFF)
        await self._dmi_write(DMI_SBDATA0, data & 0xFFFF_FFFF)
        error = await self._wait_idle(label)
        self.accesses += 1
        self.last = f"{label}@0x{addr:08x} wdata=0x{data:x} sberror={error}"
        return error

    async def try_read(self, label: str, addr: int, length: int = 4) -> tuple[int, int]:
        """Read ``length`` bytes at ``addr``; return ``(value, sberror)``."""
        access = _ACCESS_BY_LENGTH[length]
        assert addr >> 32 == 0, f"{label}: address 0x{addr:x} above 4 GiB (sbaddress1 is held at 0)"
        assert addr + length < 1 << 32, (
            f"{label}: a read at 0x{addr:x} would carry sbautoincrement into sbaddress1"
        )
        await self._dmi_write(
            DMI_SBCS,
            SBCS_READONADDR | SBCS_AUTOINCREMENT | (access << SBCS_ACCESS_SHIFT) | SBCS_ERROR_CLEAR,
        )
        await self._dmi_write(DMI_SBADDRESS0, addr)
        error = await self._wait_idle(label)
        value = await self._dmi_read(DMI_SBDATA0)
        if length == 8:
            value |= (await self._dmi_read(DMI_SBDATA1)) << 32
        self.accesses += 1
        self.last = f"{label}@0x{addr:08x} rdata=0x{value:x} sberror={error}"
        if error == 0:
            after = await self._dmi_read(DMI_SBADDRESS0)
            assert after == addr + length, (
                f"{label}: system bus read at 0x{addr:08x} answered sberror 0 but sbaddress0 "
                f"reads 0x{after:08x}, not 0x{addr + length:08x}: the read was not started and "
                f"0x{value:x} is what sbdata0 already held"
            )
        return value, error

    async def write(self, label: str, addr: int, data: int, length: int = 4) -> None:
        error = await self.try_write(label, addr, data, length)
        assert error == 0, f"system bus write not OKAY: {self.last}"

    async def read(self, label: str, addr: int, length: int = 4) -> int:
        value, error = await self.try_read(label, addr, length)
        assert error == 0, f"system bus read not OKAY: {self.last}"
        return value
