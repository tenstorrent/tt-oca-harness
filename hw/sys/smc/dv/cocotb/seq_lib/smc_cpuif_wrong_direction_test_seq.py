# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Register blocks accessed in the direction their contract does not define.

Each SMC register block decodes an address together with a direction. For a
read-only register the decode term is the address *and* a read; for a
write-only one it is the address *and* a write.

This leaf drives the other half of each term -- a write at a read-only
register, a read at a write-only one -- and reads the few registers nothing
else reads. A write at a read-only register takes no effect, which is what its
RDL access class says. Its response is compared only where a document gives it:

* ``memmap.adoc`` (Generated Register Blocks) lists `smc_misc_wrap`,
  `smc_reset_unit` and `dfx_ctrl` and says such a write "answers `OKAY` and has
  no effect on those bits";
* the system timer's ``interface.adoc`` says "Every access to a register in the
  map completes with OKAY in either mode, including a write that has no effect".

No document gives it for the other blocks, and none gives the response or the
data of a read of a write-only register, so those are logged. What is graded:

* where a read-only register holds still at idle and reading it has no side
  effect, it must read the same value before and after a write of the
  complement of that value, so a write that reached any field would show in
  every bit;
* every read of a write-only register must complete, and one at a register that
  writes a FIFO (`FDATA`, `TXDATA`, `AVS_CMD`) must leave that FIFO reading
  empty. The AVSBus engine runs from reset and can take a command out of its FIFO
  before the level is read, so after the read of `AVS_CMD` `AVS_NORMAL_STATUS`
  must also show the bus idle or in a slave resync: a command it took would still
  be on the bus;
* the registers no other leaf reads must return their RDL reset at idle;
* around each block's accesses the block's probe register -- the same plain or
  read-only register `smc_cpuif_handshake_test` uses -- must read the same
  value, so no wrong-direction access changed something writable.

Some registers need care, and the card records each choice:

* `RDATA`, `ACQDATA` (I2C) and `AVS_READBACK` pop a FIFO when read, so they are
  written but not read back; the FIFO level registers of the same block are
  read either side instead and must not move. The first level read must be that
  of an empty FIFO: the RDL reset of `AVS_FIFOS_STATUS` (`avsbus_controller.rdl`:
  occupied 0, vacant 8) and `TARGET_FIFO_STATUS`, and 0 in `HOST_FIFO_STATUS`,
  which declares no reset and counts "from 0" (`i2c.rdl`). The compare then shows
  a write that added an entry and not one that popped.
* `TIMER_COUNT_LO` and `TIMER_COUNT_HI` are live halves of a count that only goes
  up, so equality before and after would not mean anything. The write flips the
  top bit of the word read before it, and the word read after it must have moved
  up by less than 2^24, or not at all: nothing here starts the timer, so the count
  can stand at 0. 2^24 is a bench bound; no document gives it. A write that
  lands only in bits 30:0, or that clears a count already at 0, is not seen.
* `LSR` and `MSR` clear their error bits and deltas on any read, so each is read
  once to settle those before the baseline the write is held against.
* `TARGET_NACK_COUNT` clears when read. At idle it holds zero, so the read that
  reaches its decode clears nothing, and it must read zero.
* `TARGET_ACK_CTRL` takes a write of zero at idle: its `NBYTES` write enable is
  held off by hardware and a zero on the write-only `NACK` is no NACK. The
  write carries nothing the register could take, so it is driven and read
  around but not counted among the writes shown to take no effect.

Three UART rows are not driven, because the UART's own address demux never
presents those accesses to the block the rows belong to. `uart_16550.sv`
routes every write at the THR and FCR addresses to the write-only block, so the
main block never sees a write at `RBR` or `IIR`, and it routes no read to the
write-only block at all, so that block never sees a read at `FCR`.
"""

from __future__ import annotations

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_cpuif_handshake_test_seq import _PROBES
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_rdl_regmap import rdl_contract
from .smc_regblock_field_sweep_utils import RESP_NAME

_WRITE_RO = "write_ro"
_READ_WO = "read_wo"
_READ = "read"
_WRITE_ZERO = "write_zero"

# Checks after the access: the register read the same before and after; the
# register is not read back because reading it changes state; the register is a
# live count, so it may move up a little.
_STABLE = "stable"
_SETTLE = "settle"
_NO_READ = "no_read"
_COUNT = "count"

_TELEMETRY = "smc_telemetry_receiver_wrap/telemetry_receiver"
_I2C = "smc_i2c_wrap/i2c"
_AVS = "smc_avsbus_controller"

# (block, register path, action, check). Grouped by block so the probe guard
# brackets every block's accesses.
_TARGETS: tuple[tuple[str, str, str, str], ...] = (
    ("telemetry_receiver", f"{_TELEMETRY}/STATUS", _WRITE_RO, _STABLE),
    ("telemetry_receiver", f"{_TELEMETRY}/TELEMETRY_PROBE_ID", _WRITE_RO, _STABLE),
    ("telemetry_receiver", f"{_TELEMETRY}/TELEMETRY_COUNTER_VLDS", _WRITE_RO, _STABLE),
    ("ndm_reset", "smc_misc_wrap/ndm_reset/NDMRESET_REQUEST", _WRITE_RO, _STABLE),
    ("chip_config", "smc_misc_wrap/chip_config/VERSION_LO", _WRITE_RO, _STABLE),
    ("chip_config", "smc_misc_wrap/chip_config/VERSION_HI", _WRITE_RO, _STABLE),
    ("chip_config", "smc_misc_wrap/chip_config/LC_STATE", _WRITE_RO, _STABLE),
    ("log_engine", "smc_uart_wrap/uart_log_engine_wrap/log_engine/INTR_TEST", _READ_WO, _STABLE),
    ("reset_unit", "smc_reset_unit/SS_RESET_COMPLETE", _WRITE_RO, _STABLE),
    ("reset_unit", "smc_reset_unit/ISOLATE_REQ_VIS", _WRITE_RO, _STABLE),
    ("system_timer_octs", "smc_system_timer_octs/STATUS", _WRITE_RO, _STABLE),
    ("system_timer_octs", "smc_system_timer_octs/TIMER_COUNT_LO", _WRITE_RO, _COUNT),
    ("system_timer_octs", "smc_system_timer_octs/TIMER_COUNT_HI", _WRITE_RO, _COUNT),
    ("avsbus_controller", f"{_AVS}/AVS_CMD", _READ_WO, _STABLE),
    ("avsbus_controller", f"{_AVS}/AVS_READBACK", _WRITE_RO, _NO_READ),
    ("avsbus_controller", f"{_AVS}/AVS_DEBUG_READBACK", _WRITE_RO, _STABLE),
    ("avsbus_controller", f"{_AVS}/AVS_LATEST_SLAVE_SUBFRAME", _WRITE_RO, _STABLE),
    ("avsbus_controller", f"{_AVS}/AVS_NORMAL_STATUS", _WRITE_RO, _STABLE),
    ("avsbus_controller", f"{_AVS}/AVS_SLAVE_STATUS", _WRITE_RO, _STABLE),
    ("avsbus_controller", f"{_AVS}/AVS_FIFOS_STATUS", _WRITE_RO, _STABLE),
    ("avsbus_controller", f"{_AVS}/AVS_INTERRUPT", _WRITE_RO, _STABLE),
    ("avsbus_controller", f"{_AVS}/AVS_INTERRUPT_CLEAR", _READ_WO, _STABLE),
    (
        "efuse_interface_ctrl",
        "smc_efuse_wrap/efuse_interface_ctrl/EFUSE_PROGRAM_INTERFACE_READ_DATA",
        _WRITE_RO,
        _STABLE,
    ),
    (
        "efuse_interface_ctrl",
        "smc_efuse_wrap/efuse_interface_ctrl/EFUSE_READ_INTERFACE_READ_DATA",
        _WRITE_RO,
        _STABLE,
    ),
    ("dfx_ctrl_status", "dfx_ctrl/STATUS_SMU", _WRITE_RO, _STABLE),
    ("i2c", f"{_I2C}/STATUS", _WRITE_RO, _STABLE),
    ("i2c", f"{_I2C}/RDATA", _WRITE_RO, _NO_READ),
    ("i2c", f"{_I2C}/FDATA", _READ_WO, _STABLE),
    ("i2c", f"{_I2C}/HOST_FIFO_STATUS", _WRITE_RO, _STABLE),
    ("i2c", f"{_I2C}/TARGET_FIFO_STATUS", _WRITE_RO, _STABLE),
    ("i2c", f"{_I2C}/VAL", _WRITE_RO, _STABLE),
    ("i2c", f"{_I2C}/ACQDATA", _WRITE_RO, _NO_READ),
    ("i2c", f"{_I2C}/TXDATA", _READ_WO, _STABLE),
    ("i2c", f"{_I2C}/ACQ_FIFO_NEXT_DATA", _WRITE_RO, _STABLE),
    ("i2c", f"{_I2C}/SMBUS_STATUS", _WRITE_RO, _STABLE),
    ("i2c", f"{_I2C}/TARGET_NACK_COUNT", _READ, _STABLE),
    ("i2c", f"{_I2C}/TARGET_ACK_CTRL", _WRITE_ZERO, _STABLE),
    ("i2c_ctrl", "smc_i2c_wrap/i2c_ctrl_regs/I2C_CTRL[2]", _READ, _STABLE),
    ("uart_16550_main", "smc_uart_wrap/uart_log_engine_wrap/uart/LSR", _WRITE_RO, _SETTLE),
    ("uart_16550_main", "smc_uart_wrap/uart_log_engine_wrap/uart/MSR", _WRITE_RO, _SETTLE),
)

# The blocks whose response to a write at a read-only register a document gives, OKAY
# in each case, with that document. The response of the others is logged.
_MEMMAP = "memmap.adoc (Generated Register Blocks)"
_OKAY_SOURCE = {
    "ndm_reset": _MEMMAP,
    "chip_config": _MEMMAP,
    "reset_unit": _MEMMAP,
    "dfx_ctrl_status": _MEMMAP,
    "system_timer_octs": "system_timer_octs interface.adoc",
}

# The FIFO level registers read either side of a write at a register whose read
# pops its FIFO, and of a read at one whose write pushes to it.
_LEVEL_REGS = {
    f"{_I2C}/RDATA": f"{_I2C}/HOST_FIFO_STATUS",
    f"{_I2C}/ACQDATA": f"{_I2C}/TARGET_FIFO_STATUS",
    f"{_AVS}/AVS_READBACK": f"{_AVS}/AVS_FIFOS_STATUS",
    f"{_I2C}/FDATA": f"{_I2C}/HOST_FIFO_STATUS",
    f"{_I2C}/TXDATA": f"{_I2C}/TARGET_FIFO_STATUS",
    f"{_AVS}/AVS_CMD": f"{_AVS}/AVS_FIFOS_STATUS",
}

# The `AVS_NORMAL_STATUS` bits of an AVSBus with no command on it
# (`avsbus_controller.rdl`): idle, or in the resync the engine issues by itself.
_AVS_QUIET = ("AVS_BUS_IS_IDLE", "AVS_SLAVE_IS_IN_RESYNC")

# Word written where the register itself is not read back because a read pops a
# FIFO. A register that is read back takes the complement of what it held, and a
# live count the word it held with the top bit flipped.
_WRITE_PATTERN = 0xFFFF_FFFF_FFFF_FFFF

# Most a 32-bit half of the live timer count may move up between the read before
# the write and the read after it: far above a few register accesses, far below
# the 2^31 a stored write would move it.
_COUNT_MOVE_MAX = 1 << 24


class smc_cpuif_wrong_direction_test_seq(SmcCsrSeq):
    """Write read-only registers, read write-only ones, and read the unread."""

    def __init__(self, name: str = "smc_cpuif_wrong_direction_test_seq") -> None:
        super().__init__(name)
        self.writes_ignored = 0
        self.level_writes = 0
        self.count_words: list[str] = []
        self.zero_writes = 0
        self.write_only_reads: list[str] = []
        self.level_reads = 0
        self.avs_state = ""
        self.okay_writes = 0
        self.logged_writes: list[str] = []
        self.plain_reads = 0
        self.blocks_guarded = 0

    async def _read(self, label: str, path: str) -> int:
        reg = rdl_contract(path)
        return await self.csr_read(label, reg.addr, length=reg.width_bytes)

    async def _observed(
        self, op: SmcSysAxiOp, label: str, addr: int, length: int, data: int = 0
    ) -> tuple[str, int]:
        """Access without the agent's own response check: the response name and read data.

        The access still has to complete.
        """
        item = SmcSysAxiItem(f"{'rd' if op is SmcSysAxiOp.READ else 'wr'}_{label}")
        item.op = op
        item.addr = addr
        item.length = length
        item.wdata = data
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None, f"{label} @ 0x{addr:08x}: no response"
        return RESP_NAME[item.resp_code], item.rdata

    async def _write_read_only(
        self, block: str, name: str, addr: int, data: int, length: int
    ) -> None:
        """Write at a read-only register; compare the response where a document gives it."""
        resp, _ = await self._observed(SmcSysAxiOp.WRITE, f"{block}_{name}_WR", addr, length, data)
        source = _OKAY_SOURCE.get(block)
        if source is None:
            self.logged_writes.append(f"{block}/{name} {resp}")
            return
        assert resp == "OKAY", (
            f"{block}: a write of 0x{data:x} at the read-only {name} @ 0x{addr:08x} answered "
            f"{resp}; {source} gives OKAY"
        )
        self.okay_writes += 1

    async def _empty_level(self, label: str, block: str, name: str, level: str) -> int:
        """Read a FIFO level register, which must read as an empty FIFO."""
        got = await self._read(label, level)
        # HOST_FIFO_STATUS declares no reset; the contract then gives 0, its empty level.
        empty = rdl_contract(level).reset_word
        assert got == empty, (
            f"{block}: the FIFO level register {level.split('/')[-1]} read 0x{got:x} at the "
            f"access to {name} ({label}); an empty FIFO reads 0x{empty:x}"
        )
        return got

    async def _avs_quiet(self, label: str, block: str, name: str) -> None:
        """Require the AVSBus idle or in a resync, so with no command on it."""
        path = f"{_AVS}/AVS_NORMAL_STATUS"
        quiet = {f.name: f.mask for f in rdl_contract(path).fields if f.name in _AVS_QUIET}
        assert len(quiet) == len(_AVS_QUIET), f"{path} declares {sorted(quiet)} of {_AVS_QUIET}"
        got = await self._read(label, path)
        self.avs_state = ", ".join(n for n, mask in quiet.items() if got & mask)
        assert self.avs_state, (
            f"{block}: AVS_NORMAL_STATUS read 0x{got:x} after the access to {name} ({label}), "
            f"with none of {', '.join(_AVS_QUIET)} set; a command is on the bus and nothing "
            f"wrote one"
        )

    async def _access(self, block: str, path: str, action: str, check: str) -> None:
        reg = rdl_contract(path)
        name = path.split("/")[-1]
        width = reg.width_bytes
        mask = (1 << (width * 8)) - 1

        if action == _READ_WO:
            assert all(f.access == "write-only" for f in reg.fields), (
                f"{block}: {name} is expected to be write-only in the contract"
            )
            level = _LEVEL_REGS.get(path)
            if level is not None:
                await self._empty_level(f"{block}_{name}_LEVEL_BEFORE", block, name, level)
            resp, got = await self._observed(
                SmcSysAxiOp.READ, f"{block}_{name}_RD_WO", reg.addr, width
            )
            if level is not None:
                await self._empty_level(f"{block}_{name}_LEVEL_AFTER", block, name, level)
                self.level_reads += 1
            if path == f"{_AVS}/AVS_CMD":
                # A command the engine already took is no longer in the FIFO level.
                await self._avs_quiet(f"{block}_{name}_BUS_AFTER", block, name)
            self.write_only_reads.append(f"{block}/{name} {resp} data=0x{got:x}")
            return

        if action == _READ:
            got = await self.csr_read(f"{block}_{name}_RD", reg.addr, length=width)
            want = reg.reset_word & mask
            assert got == want, (
                f"{block}: {name} read 0x{got:x} at idle; its RDL reset is 0x{want:x}"
            )
            self.plain_reads += 1
            return

        level = _LEVEL_REGS.get(path)
        before = None
        if check == _SETTLE:
            # uart_16550_main.rdl clears the MSR deltas and the LSR error bits on
            # any read of their register, so the first read settles them and the
            # second is the baseline the write is held against.
            await self.csr_read(f"{block}_{name}_SETTLE", reg.addr, length=width)
        if check in (_STABLE, _SETTLE, _COUNT):
            before = await self.csr_read(f"{block}_{name}_BEFORE", reg.addr, length=width)
        elif check == _NO_READ:
            assert level is not None, f"{block}: {name} has no level register to watch"
            before = await self._empty_level(f"{block}_{name}_LEVEL_BEFORE", block, name, level)

        if action == _WRITE_ZERO:
            data = 0
        elif check in (_STABLE, _SETTLE):
            data = ~before & mask
        elif check == _COUNT:
            data = before ^ (1 << (width * 8 - 1))
        else:
            data = _WRITE_PATTERN & mask
        if action == _WRITE_ZERO:
            # A whole-register write of a register with writable fields: an ordinary access.
            await self.csr_write(f"{block}_{name}_WR", reg.addr, data, length=width)
        else:
            await self._write_read_only(block, name, reg.addr, data, width)

        if check in (_STABLE, _SETTLE):
            after = await self.csr_read(f"{block}_{name}_AFTER", reg.addr, length=width)
            assert after == before, (
                f"{block}: {name} read 0x{before:x} before a write of 0x{data:x} and "
                f"0x{after:x} after it; the write reached no writable field, so the "
                f"register had to hold its value"
            )
        elif check == _NO_READ:
            after = await self._read(f"{block}_{name}_LEVEL_AFTER", level)
            assert after == before, (
                f"{block}: the FIFO level register read 0x{before:x} before a write at "
                f"{name} and 0x{after:x} after it; a write there reaches no writable "
                f"field, so the FIFO had to stay where it was"
            )
            self.level_writes += 1
        elif check == _COUNT:
            after = await self.csr_read(f"{block}_{name}_AFTER", reg.addr, length=width)
            moved = (after - before) & mask
            assert moved < _COUNT_MOVE_MAX, (
                f"{block}: {name} read 0x{before:x} before a write of 0x{data:x} and "
                f"0x{after:x} after it, 0x{moved:x} higher; the count goes up by the time "
                f"between the reads only, so the write changed it"
            )
            self.count_words.append(f"{name} 0x{before:08x} -> 0x{after:08x}")
        if action == _WRITE_ZERO:
            self.zero_writes += 1
        else:
            self.writes_ignored += 1

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        probes = dict(_PROBES)

        blocks: list[str] = []
        for block, *_rest in _TARGETS:
            if block not in blocks:
                blocks.append(block)
        assert all(block in probes for block in blocks), (
            f"these blocks have no probe to guard them: "
            f"{sorted(b for b in blocks if b not in probes)}"
        )

        for block in blocks:
            probe = probes[block]
            held = await self._read(f"{block}_PROBE_BEFORE", probe)
            for tgt_block, path, action, check in _TARGETS:
                if tgt_block == block:
                    await self._access(block, path, action, check)
            after = await self._read(f"{block}_PROBE_AFTER", probe)
            assert after == held, (
                f"{block}: the probe {probe.split('/')[-1]} read 0x{held:x} before the "
                f"block's wrong-direction accesses and 0x{after:x} after; one of them "
                f"reached a writable register"
            )
            self.blocks_guarded += 1

        total = (
            self.writes_ignored + self.zero_writes + len(self.write_only_reads) + self.plain_reads
        )
        assert total == len(_TARGETS), f"{total} of {len(_TARGETS)} accesses completed"
        assert self.okay_writes + len(self.logged_writes) == self.writes_ignored, (
            f"{self.okay_writes} compared and {len(self.logged_writes)} logged responses for "
            f"{self.writes_ignored} writes at read-only registers"
        )
        sb = getattr(getattr(self, "env", None), "scoreboard", None)
        assert sb is not None, "no scoreboard on this sequence's env"

        cocotb.log.info(
            "CHK-CPUIF-WRITE-READ-ONLY: %d writes at read-only registers across %d "
            "register blocks showed no effect -- each register that holds "
            "still at idle read the same before and after a write of the complement of what "
            "it held, and the live timer count halves moved up by less than 2^24, or not at all, "
            "across a write that flips their top bit (%s) -- and no block's probe register "
            "moved; the %d of them in blocks whose document gives the response answered OKAY; "
            "%d of the writes "
            "are at FIFO data registers a read would pop, where only the FIFO level is "
            "compared: it read as an empty FIFO first, so an added entry shows and a "
            "pop does not; the %d "
            "write of zero at TARGET_ACK_CTRL, which carries nothing its fields could take, is "
            "not among them",
            self.writes_ignored,
            self.blocks_guarded,
            ", ".join(self.count_words),
            self.okay_writes,
            self.level_writes,
            self.zero_writes,
        )
        cocotb.log.info(
            "CHK-CPUIF-UNREAD-RESET: %d registers no other leaf reads returned their RDL reset "
            "at idle",
            self.plain_reads,
        )
        cocotb.log.info(
            "CHK-CPUIF-READ-WRITE-ONLY: %d reads of write-only registers completed and no "
            "block's probe register moved; the FIFO level read empty before and after the %d "
            "reads at registers that write a FIFO, and after the read of AVS_CMD the AVSBus had "
            "no command on it (%s)",
            len(self.write_only_reads),
            self.level_reads,
            self.avs_state,
        )
        cocotb.log.info(
            "OBS-CPUIF-RESPONSE: no document gives the response of a write at a read-only "
            "register in these blocks, or the response and data of a read of a write-only "
            "register, so they are not compared: writes %s; reads %s",
            ", ".join(self.logged_writes),
            ", ".join(self.write_only_reads),
        )
