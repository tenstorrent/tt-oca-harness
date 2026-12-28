# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Register accesses outstanding together with a read of an external register.

Six SMC register blocks carry an external register: an access to it is handed
to logic outside the generated block, which supplies the data and the
acknowledge. When accesses to ordinary registers of the block are outstanding
around it, the external read still has to return its own data, and so do they.

Each block here takes one outstanding group that opens with a read of its
external register and follows it at once with a read and a write of the block's
probe register: the one `smc_cpuif_handshake_test` uses, and on the reset unit
`SS_CONFIG`, the external register itself. A second external read and a second probe read close the group. A monitor
on SEP_IN requires the first external read, the probe read and the probe write
all accepted before the group's first response. Every access has to be answered
with the response its own register gives, every read with the data given below
for its register, and the probe still holds its value.

A probe read and an external read answered with each other's data show only if
the two values differ. On four blocks the probe resets to 0 and so does the
external register, so there the probe is first written with a non-zero value,
read back, and restored after the group:

* `HOST_FIFO_CONFIG` (I2C) takes `RX_THRESH` only. `RX_THRESH` is asserted while
  the RX FIFO level is greater than the setting, and an empty FIFO is not above
  any; `FMT_THRESH` stays 0, since a non-zero setting would assert its interrupt;
* `TIMER_PRESET_LO` (system timer) is committed only by a write of
  `TIMER_PRESET_HI`, which is not written, and `STATUS.RUNNING` has read 0;
* `SCR` (UART) "holds user data";
* `SS_CONFIG` (reset unit) drives `ss_config_o`, so the output moves with each
  write. Its use is integration-specific, and nothing on this bench acts on it.

On five blocks the two values then differ. The reset unit's external register is
its own probe, so there only the data is checked, not which read it answers. The
two external reads of a group expect the same data, as do the two probe reads,
so a swap within either pair does not show.

The generated block can also stall requests behind an external access that is
acknowledged late. The logic behind each of these registers acknowledges in the
cycle of the request, so no request is held back and that stall is not claimed.

The external read is chosen so that it leaves no state behind:

* `AVS_READBACK` (AVSBus) on an empty readback FIFO "returns 0 with an error
  response" and raises `READBACK_UNDERFLOW_INT` (`architecture.adoc`), so both
  external reads have to be the two error responses of the group. The response
  code rests on two documents together: that error response, and "Decode Response
  Codes" in the TRM's `memory_map.adoc`, where SLVERR is "The component that owns
  the address refuses the access". The flag is read set afterwards, cleared, and
  read clear again;
* `RDATA` (I2C) pops the controller RX FIFO. `HOST_FIFO_STATUS.RXLVL` has to
  read 0 first, and nothing has been received since reset, so `RDATA` has to
  read its reset value in `i2c.rdl`, 0. `HOST_FIFO_STATUS` reads the same after;
* `RESET_CTRL` (CPU_CTRL) holds the core resets and is only ever read here; it
  has to read its reset value;
* `CREDIT_EXPIRED` (system timer) clears on a write, so it is only read.
  `system_timer_octs.rdl`: "If PRIMARY, this field is always 0", so it has to
  read 0, after `STATUS.MODE` has read 0, PRIMARY;
* `RBR` (UART) pops the receiver on a read, but the receiver is empty at idle,
  so the read returns zero and `LSR.DR` stays clear;
* `SS_CONFIG` (reset unit) is plain read-write, so it is its own probe and its
  write carries back the value it held. Its external reads have to return that
  value too.

`uart_16550_main_wo` is left out: its only external register is `THR`, which
transmits whatever is written to it, so there is no access to it that leaves
the block as it was.
"""

from __future__ import annotations

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiGroupItem, SmcSysAxiItem, SmcSysAxiOp

from .smc_avsbus_interrupt_sources_test_seq import (
    CLEAR_READBACK_UNDERFLOW_BM,
    READBACK_UNDERFLOW_BM,
)
from .smc_cpuif_handshake_instances_test_seq import SepInMonitor
from .smc_cpuif_handshake_test_seq import _PROBES, accepted_before_response
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_log_engine_utils import LSR_DR, uart_reg
from .smc_rdl_regmap import rdl_contract

# (block, external register path, what its read must return). `_RESET` is the
# register's reset value in the RDL, `_HELD` the value the block's probe held, and
# `_ERROR` a read of 0 with SLVERR.
_ZERO = "zero"
_RESET = "reset"
_HELD = "held"
_ERROR = "error"
# AXI response codes.
_OKAY = 0
_SLVERR = 2
_EXTERNAL: tuple[tuple[str, str, str], ...] = (
    ("avsbus_controller", "smc_avsbus_controller/AVS_READBACK", _ERROR),
    ("i2c", "smc_i2c_wrap/i2c/RDATA", _RESET),
    ("cpu_ctrl", "smc_cpu_ctrl/RESET_CTRL", _RESET),
    ("system_timer_octs", "smc_system_timer_octs/CREDIT_EXPIRED", _ZERO),
    ("uart_16550_main", "smc_uart_wrap/uart_log_engine_wrap/uart/RBR", _ZERO),
    ("reset_unit", "smc_reset_unit/SS_CONFIG", _HELD),
)
# Non-zero values for the probes that reset to the value their external register reads.
_PATTERN = {
    "i2c": 0x0000_02A5,
    "system_timer_octs": 0x5AC3_1E87,
    "uart_16550_main": 0xA5,
    "reset_unit": 0x1248_C3A5,
}
_TIMER_STATUS = "smc_system_timer_octs/STATUS"
_I2C_FIFO_STATUS = "smc_i2c_wrap/i2c/HOST_FIFO_STATUS"
_AVS_INTERRUPT = "smc_avsbus_controller/AVS_INTERRUPT"
_AVS_INTERRUPT_CLEAR = "smc_avsbus_controller/AVS_INTERRUPT_CLEAR"


def _field_mask(path: str, name: str) -> int:
    return next(f.mask for f in rdl_contract(path).fields if f.name == name)


def _item(
    label: str,
    op: SmcSysAxiOp,
    addr: int,
    width: int,
    *,
    wdata: int = 0,
    expected: int | None = None,
) -> SmcSysAxiItem:
    item = SmcSysAxiItem(f"{op.value}_{label}")
    item.op = op
    item.addr = addr
    item.length = width
    item.wdata = wdata
    item.expected = expected
    return item


class smc_cpuif_external_stall_test_seq(SmcCsrSeq):
    """Overlap a read of each block's external register with accesses to its probe."""

    def __init__(self, name: str = "smc_cpuif_external_stall_test_seq") -> None:
        super().__init__(name)
        self.blocks = 0
        self.mon: SepInMonitor | None = None
        self.least_overlap = {"ar": 5, "aw": 5}

    async def _block(self, block: str, ext_path: str, expect: str, probe_path: str) -> None:
        ext = rdl_contract(ext_path)
        probe = rdl_contract(probe_path)
        ext_error = expect == _ERROR
        width = probe.width_bytes
        pattern = _PATTERN.get(block)
        original = None
        if pattern is not None:
            assert pattern & ~probe.rw_mask == 0, (
                f"{block}: 0x{pattern:x} reaches bits of {probe_path} that are not read-write"
            )
            original = await self.csr_read(f"{block}_PROBE_ORIGINAL", probe.addr, length=width)
            await self.csr_write(f"{block}_PROBE_PATTERN", probe.addr, pattern, length=width)
        held = await self.csr_read(
            f"{block}_PROBE_HELD", probe.addr, length=width, expected=pattern
        )
        assert pattern is None or held == pattern, (
            f"{block}: the probe was written 0x{pattern:x} and reads 0x{held:x}"
        )
        if expect == _RESET:
            ext_expected = ext.reset_word & ((1 << (ext.width_bytes * 8)) - 1)
        elif expect == _HELD:
            assert ext.addr == probe.addr, f"{block}: {ext_path} is not the block's probe"
            ext_expected = held
        else:
            ext_expected = 0
        assert expect == _HELD or ext_expected != held, (
            f"{block}: the probe and the external register both hold 0x{held:x}, so a swap of "
            f"their data would not show"
        )
        members = [
            _item(
                f"{block}_ext0", SmcSysAxiOp.READ, ext.addr, ext.width_bytes, expected=ext_expected
            ),
            _item(
                f"{block}_probe_rd", SmcSysAxiOp.READ, probe.addr, probe.width_bytes, expected=held
            ),
            _item(
                f"{block}_probe_wr", SmcSysAxiOp.WRITE, probe.addr, probe.width_bytes, wdata=held
            ),
            _item(
                f"{block}_ext1", SmcSysAxiOp.READ, ext.addr, ext.width_bytes, expected=ext_expected
            ),
            _item(
                f"{block}_probe_rd2", SmcSysAxiOp.READ, probe.addr, probe.width_bytes, expected=held
            ),
        ]
        externals = (members[0], members[3])
        for member in externals:
            member.expect_error = member.allow_error = ext_error
        assert self.mon is not None
        mark = self.mon.mark()
        group = SmcSysAxiGroupItem(f"{block}_external_stall", members)
        await self.start_item(group)
        await self.finish_item(group)
        self.accesses += len(members)

        # The external read and the probe read are the first two AR, the probe write
        # the only AW.
        evs = self.mon.since(mark)
        for req, floor in (("ar", 2), ("aw", 1)):
            got = accepted_before_response(evs, req, ("r", "b"))
            assert got >= floor, (
                f"{block}: {got} {req.upper()} accepted at SEP_IN before the group's first "
                f"response, at least {floor} required; the external read was answered "
                f"before the probe accesses were outstanding with it"
            )
            self.least_overlap[req] = min(self.least_overlap[req], got)

        for member in members:
            want = _SLVERR if ext_error and member in externals else _OKAY
            # `resp_ok` also reads True for an error that `allow_error` tolerates.
            assert member.resp_code == want, (
                f"{block}: {member.get_name()} was answered with response "
                f"{member.resp_code}, {want} ({'SLVERR' if want else 'OKAY'}) was expected"
            )
            if member.op is SmcSysAxiOp.READ:
                got = member.rdata & ((1 << (member.length * 8)) - 1)
                assert got == member.expected, (
                    f"{block}: {member.get_name()} returned 0x{got:x}, 0x{member.expected:x} "
                    f"was expected"
                )

        after = await self.csr_read(
            f"{block}_PROBE_AFTER", probe.addr, length=probe.width_bytes, expected=held
        )
        assert after == held, (
            f"{block}: the probe read 0x{held:x} before the group and 0x{after:x} "
            f"after it; its write carried back the value it held"
        )
        if original is not None:
            await self.csr_write(f"{block}_PROBE_RESTORE", probe.addr, original, length=width)
            back = await self.csr_read(
                f"{block}_PROBE_RESTORED", probe.addr, length=width, expected=original
            )
            assert back == original, (
                f"{block}: the probe was restored to 0x{original:x} and reads 0x{back:x}"
            )
        self.blocks += 1

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        probes = dict(_PROBES) | {"reset_unit": "smc_reset_unit/SS_CONFIG"}
        assert all(block in probes for block, _p, _e in _EXTERNAL), (
            "a block in the external-register set has no probe"
        )
        fifo_status = rdl_contract(_I2C_FIFO_STATUS)
        interrupt = rdl_contract(_AVS_INTERRUPT)
        fifo_before = await self.csr_read("I2C_FIFO_BEFORE", fifo_status.addr)
        assert fifo_before & _field_mask(_I2C_FIFO_STATUS, "RXLVL") == 0, (
            f"HOST_FIFO_STATUS reads 0x{fifo_before:x} with RXLVL not 0; RDATA is graded as the "
            f"read of an empty controller RX FIFO"
        )
        flags = await self.csr_read("AVS_INTERRUPT_BEFORE", interrupt.addr)
        assert not flags & READBACK_UNDERFLOW_BM, (
            f"AVS_INTERRUPT reads 0x{flags:x} with READBACK_UNDERFLOW_INT set before any "
            f"read of AVS_READBACK"
        )
        timer_status = rdl_contract(_TIMER_STATUS)
        status = await self.csr_read("TIMER_STATUS_MODE", timer_status.addr)
        assert status & _field_mask(_TIMER_STATUS, "RUNNING") == 0, (
            f"system timer STATUS reads 0x{status:x} with RUNNING set; TIMER_PRESET_LO is written "
            f"only while the timer is stopped"
        )
        assert status & _field_mask(_TIMER_STATUS, "MODE") == 0, (
            f"system timer STATUS reads 0x{status:x} with MODE = SECONDARY; CREDIT_EXPIRED is "
            f"defined to read 0 only on a PRIMARY timer"
        )

        self.mon = SepInMonitor(cocotb.top)
        monitor = cocotb.start_soon(self.mon.run())
        try:
            for block, ext_path, expect in _EXTERNAL:
                await self._block(block, ext_path, expect, probes[block])
        finally:
            monitor.cancel()

        await self.csr_read("I2C_FIFO_AFTER", fifo_status.addr, expected=fifo_before)
        flags = await self.csr_read("AVS_INTERRUPT_AFTER", interrupt.addr)
        assert flags & READBACK_UNDERFLOW_BM, (
            f"AVS_INTERRUPT reads 0x{flags:x} without READBACK_UNDERFLOW_INT after two reads "
            f"of AVS_READBACK with its FIFO empty"
        )
        await self.csr_write(
            "AVS_INTERRUPT_CLEAR",
            rdl_contract(_AVS_INTERRUPT_CLEAR).addr,
            CLEAR_READBACK_UNDERFLOW_BM,
        )
        flags = await self.csr_read("AVS_INTERRUPT_CLEARED", interrupt.addr)
        assert not flags & READBACK_UNDERFLOW_BM, (
            f"AVS_INTERRUPT reads 0x{flags:x} with READBACK_UNDERFLOW_INT still set after "
            f"CLEAR_READBACK_UNDERFLOW_INT was written 1"
        )

        # The UART reads popped nothing: the receiver was empty and still is.
        lsr = await self.csr_read("UART_LSR_AFTER_STALL", uart_reg(0, "LSR"))
        assert lsr & LSR_DR == 0, (
            f"LSR reads 0x{lsr:x} with DR set after RBR was read at idle; the receiver was "
            f"empty, so the reads could not have left data behind"
        )

        assert self.blocks == len(_EXTERNAL), f"{self.blocks} of {len(_EXTERNAL)} blocks driven"
        sb = getattr(getattr(self, "env", None), "scoreboard", None)
        assert sb is not None, "no scoreboard on this sequence's env"

        cocotb.log.info(
            "CHK-CPUIF-EXTERNAL-STALL: on %d register blocks a read of the external "
            "register was followed at once by a read and a write of the block's probe; at "
            "SEP_IN at least %d AR and %d AW of every group were accepted before its first "
            "response; every access was answered, the two empty AVS_READBACK reads with 0 "
            "and SLVERR and all others OKAY; RDATA and RESET_CTRL read their reset value, "
            "CREDIT_EXPIRED of the PRIMARY timer and RBR read 0, and SS_CONFIG and every "
            "probe read returned the value the block held, which the probe held afterwards; the "
            "probes of %d blocks held a non-zero value written before the group, and on every "
            "block but the reset unit the probe's value differed from the external register's",
            self.blocks,
            self.least_overlap["ar"],
            self.least_overlap["aw"],
            len(_PATTERN),
        )
