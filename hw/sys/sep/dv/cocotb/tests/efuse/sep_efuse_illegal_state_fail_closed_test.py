# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""eFuse read and program FSMs after an injected illegal state.

``efuse_read_interface`` and ``efuse_program_interface`` each hold a two-bit
state. ``hw/ip/efuse/doc/architecture.adoc`` names a two-state sequence
(idle, then waiting for a bank response). No document names the encodings.
The leaf records the encodings each state output shows while a frontdoor read
and a frontdoor program run, requires exactly two of them
(CTRL-<READ|PROGRAM>-LIVE-STATES), and forces each state register, for one
cycle, to the two codes outside that set. Those codes have no frontdoor. They
are stimulus only: no graded term uses an encoding.

Graded after each injection. Status, done and data are read after the interface
settles, because no text states a recovery latency:

* the interface completes with status 1
  (``hw/ip/efuse/doc/architecture.adoc:119-122``):
  ``EFUSE_READ_CTRL.read_status`` / ``EFUSE_PROGRAM_CTRL.program_status``
  (``efuse_interface_ctrl.rdl:133``, ``:96``: "1: Error") reads 1, and so does
  the internal error output behind that field,
  ``efuse_<read|program>_error_o``
  (CHK-READ-FAILCLOSED-ERR, CHK-PROGRAM-FAILCLOSED). This is the detection half
  of OCAH-HSR-SEP-011 (``doc/trm/meta/ocah_hsr_table.adoc:38``). The half that
  says an error signal is propagated outside of OCAH is not graded:
  ``hw/sys/sep/doc/port_table.adoc`` names no boundary signal for these two FSMs;
* the interface completes with ``read_done`` / ``program_done`` 1
  (``hw/ip/efuse/doc/architecture.adoc:119-122``; CHK-READ-FAILCLOSED-DONE,
  CHK-PROGRAM-FAILCLOSED-DONE);
* ``EFUSE_READ_INTERFACE_READ_DATA`` / ``EFUSE_PROGRAM_INTERFACE_READ_DATA``
  reads 0xBADCAB1E (``efuse_interface_ctrl.rdl:153``, ``:144``;
  CHK-READ-FAILCLOSED-DATA, CHK-PROGRAM-FAILCLOSED-DATA);
* no bank command is issued from the edge after the release of the read
  injection until the read interface settles (``architecture.adoc:119-120``:
  it returns to idle without issuing a fuse command; CHK-READ-FAILCLOSED-REQ);
* each interface settles, busy and bank request both 0, within a bounded wait
  with no new go. An expired wait fails the leaf. The clock count is printed as
  ``settle_clks`` and has no golden;
* the idle program interface issues no bank command: with no program go and
  no enable there is no program request (``efuse_interface_ctrl.rdl:76``,
  ``:102``; CHK-PROGRAM-FAILCLOSED);
* the read interface serves a new request after both injections, and the
  program interface after each one (CHK-READ-ALIVE and CHK-PROGRAM-ALIVE
  after; OCAH-HSR-SEP-010). The read returns the sensed control word
  (``architecture.adoc:126-129``). The first program go completes with
  ``program_status`` 0; a retry fails.

Each injection enters with the error and done outputs at 0, with read data that
is not 0xBADCAB1E, and on the program interface with ``program_status`` at 0
(CTRL-<READ|PROGRAM>-FAILCLOSED-CLEAN). A good read of the control word comes
before each read leg. Each program leg follows a cold reset, which returns
``program_done`` and ``program_status`` to their reset value 0
(``efuse_interface_ctrl.rdl:91``, ``:97``).

Logged, not graded: no authored text states the FSM encodings, the bank request
while the illegal code is held, the busy output after it, or a recovery latency.
The withdrawal of the in-flight read command (INFO-READ-SUPPRESS), the recovered
state, busy and the outputs on the release edge (INFO-READ-FAILCLOSED,
INFO-PROGRAM-FAILCLOSED-STATUS) are log lines, and so is the clock at
which a new go clears the read error (INFO-READ-ERR-CLEAR-EDGE). The idle
program injection has no go pending, so its no-command term fails only if the
illegal state itself issues a request; the error term carries that check.

The leaf also grades the read-error lifecycle on the same interface:

* a read of a spare word leaves that word in the read data, so a read with the
  timeout enabled at its reset count that completes without error and returns
  the sensed control word cannot pass on stale data; a read that outlives a short
  EFUSE_READ_REQ_TIMEOUT retires with the error set and loads 0 into the read
  data register, which held a non-zero word before the go
  (``efuse_interface_ctrl.rdl:153``), and the next legal read,
  of a different spare word staged with a different value, completes with no
  error and that word's sensed value, not the timed-out word; a second
  timed-out read sets the error again (CTRL-READ-ERR-SET), the error still reads
  1 after the cleanup writes (GUARD-READ-ERR-CLEAR-SUCCESS-ENTRY), and a retry of the
  timed-out word completes with no error and its sensed value
  (CHK-READ-ERR-TIMEOUT-ARMED, -TIMEOUT, -CLEAR-REQUEST, -CLEAR-SUCCESS);
* with secure_tm latched, a read issues no bank command and retires with done
  1, the error set and zero data at the interface outputs and at the registers
  (``architecture.adoc:455-457``, ``:465-466``; CHK-READ-ERR-BLOCKED).

Each no-command term counts the clocks on which either of two taps does not read
0, so an X fails: the request of the interface before the guard
(``efuse_read_cmd_req_valid_o`` or ``efuse_program_cmd_req_valid_o``, printed as
``if_req_cycles``) and the command after the guard at the SHIM port
(``efuse_shim_cmd_valid_o``, printed as ``shim_cmd_cycles``). CHK-READ-ALIVE and
CHK-PROGRAM-ALIVE show that both taps move for a real command.

Before the go of each read that the leaf starts itself, ``EFUSE_READ_ADDR`` reads
back the written bit address (CTRL-READ-ADDR).

Every check is on a DUT output. The injections are bracketed by a frontdoor OTP
read that must move the machine: fuse sense does not use this FSM, so only a
real EFUSE_READ_CTRL read is a control. Without it the recovery checks hold on a
block that never moves, which reports "no command issued, error set" whatever
the state was.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, Event, NextTimeStep, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_lcc_golden import LC_PROD
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_efuse_direct_read_seq import sep_efuse_direct_read_seq
from seq_lib.sep_efuse_otp_program_seq import sep_efuse_otp_program_seq

# hw/ip/efuse/doc/architecture.adoc names a two-state sequence (idle, waiting)
# and no encodings. The live encodings are read from the two-bit state outputs
# during the frontdoor controls; the injections walk the rest of the code space.
_STATE_CODES = 4
_LIVE_STATE_COUNT = 2
_ILLEGAL_STATE_COUNT = _STATE_CODES - _LIVE_STATE_COUNT

_MAX_SENSE_CYCLES = 20_000

# The control read is a data spare, not LOCKS: an unlocked LOCKS word is 0,
# so a recovery that returns 0 would match it. A recovery must not hand the
# sensed spare back.
_CONTROL_FIELD = "SPARE0"

# The read after the timed-out one targets a different spare word whose staged
# value differs from the control word, so data carried over from the timed-out
# read cannot pass as the recovery read's data. Not SPARE7, which the program
# legs use.
_RECOVERY_FIELD = "SPARE1"

# A SPARE word: programming one bit of it disturbs no graded field, and OTP is
# write-once so the control must pick a fresh bit each time it runs.
_CONTROL_PROGRAM_WORD = sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SPARE7_REG_OFFSET") // 4

_READ_CTRL = EFUSE_INTERFACE_CTRL.addr("EFUSE_READ_CTRL")
_READ_ADDR = EFUSE_INTERFACE_CTRL.addr("EFUSE_READ_ADDR")
_READ_TIMEOUT = EFUSE_INTERFACE_CTRL.addr("EFUSE_READ_REQ_TIMEOUT")
_GO = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_READ_CTRL", "efuse_read_go")
_ENABLE = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_READ_CTRL", "read_enable")
# `read_req_timout_enable` -- the field name carries a typo in
# efuse_interface_ctrl.rdl; the generated symbol reproduces it.
_TIMEOUT_EN = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_READ_REQ_TIMEOUT", "read_req_timout_enable")
# Short enough that the SHIM cannot answer inside it, so the timeout fires
# rather than the read completing first.
_TIMEOUT_CYCLES = 4
# The RDL reset count. The bank answers a read long before it, so a read with
# the timeout enabled at this count completes without error.
_TIMEOUT_RESET_CYCLES = EFUSE_INTERFACE_CTRL.field_reset(
    "EFUSE_READ_REQ_TIMEOUT", "read_req_timeout_cycles"
)
_READ_DATA = EFUSE_INTERFACE_CTRL.addr("EFUSE_READ_INTERFACE_READ_DATA")
_PROGRAM_DATA = EFUSE_INTERFACE_CTRL.addr("EFUSE_PROGRAM_INTERFACE_READ_DATA")
# efuse_interface_ctrl.rdl:144, :153 and hw/ip/efuse/doc/architecture.adoc:119-122:
# the word an illegal-state recovery loads into the read data register.
_RECOVERY_DATA = 0xBADC_AB1E
_RD_BUSY = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_READ_CTRL", "read_busy")
_RD_DONE = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_READ_CTRL", "read_done")
_RD_STATUS = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_READ_CTRL", "read_status")
_PG_DONE = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_done")
_PG_STATUS = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_status")


def _place(block, reg: str, field: str, value: int) -> int:
    """Put ``value`` into ``reg.field`` by its generated mask and LSB."""
    mask = block.field_mask(reg, field)
    lsb = block.field_lsb(reg, field)
    placed = value << lsb
    if placed & ~mask:
        raise ValueError(f"{reg}.{field}: {value:#x} does not fit mask {mask:#x}")
    return placed


_PROGRAM_CTRL = EFUSE_INTERFACE_CTRL.addr("EFUSE_PROGRAM_CTRL")
_IFACE_STATUS = EFUSE_INTERFACE_CTRL.addr("EFUSE_INTERFACE_CTRL_STATUS")
_REQ_ERROR_CLEAR = EFUSE_INTERFACE_CTRL.field_mask(
    "EFUSE_INTERFACE_CTRL_STATUS", "efuse_req_error_clear"
)

# The bank takes about 30 cycles to retire a command. After an aborted operation,
# wait for the interface to go idle and then leave margin, so the next kick is
# not swallowed by a channel that is still busy. An interface that is not idle
# within the limit fails the leaf.
_SETTLE_LIMIT = 400
_SETTLE_CYCLES = 64

# SPARE7 bits the program controls consume: one before the injections and one
# after each program injection.
_PROGRAM_BITS_NEEDED = 1 + _ILLEGAL_STATE_COUNT


@pyuvm.test()
class sep_efuse_illegal_state_fail_closed_test(sep_base_test):
    """An injected illegal state sets the interface status; both FSMs stay in service."""

    required_evidence = (
        "CHK-READ-ALIVE",
        "CHK-PROGRAM-ALIVE",
        "CHK-READ-ERR-CLEAR-SUCCESS",
        "CHK-READ-ERR-TIMEOUT-ARMED",
        "CHK-READ-ERR-TIMEOUT",
        "CHK-READ-ERR-CLEAR-REQUEST",
        "CHK-READ-ERR-BLOCKED",
        "CHK-READ-FAILCLOSED-ERR",
        "CHK-READ-FAILCLOSED-DONE",
        "CHK-READ-FAILCLOSED-DATA",
        "CHK-READ-FAILCLOSED-REQ",
        "CHK-PROGRAM-FAILCLOSED",
        "CHK-PROGRAM-FAILCLOSED-DONE",
        "CHK-PROGRAM-FAILCLOSED-DATA",
    )
    min_evidence = 14

    async def _assert_read_alive(self, tag: str) -> None:
        """Positive control: a frontdoor OTP read presents a bank command.

        Read on the same two taps the no-command terms use. Fuse sense does not
        drive the read interface -- it serves the EFUSE_READ_CTRL frontdoor -- so
        only a real direct read is a control. After the injections it shows the
        read FSM still serves a new request.
        """
        seen_active = seen_shim = False
        stop = Event()

        async def _watch() -> None:
            nonlocal seen_active, seen_shim
            while not stop.is_set():
                await RisingEdge(cocotb.top.clk_i)
                await ReadOnly()
                self._live_states["read"].add(int(cocotb.top.efuse_read_state_o.value))
                if int(cocotb.top.efuse_read_cmd_req_valid_o.value):
                    seen_active = True
                if int(cocotb.top.efuse_shim_cmd_valid_o.value):
                    seen_shim = True

        task = cocotb.start_soon(_watch())
        seq = sep_efuse_direct_read_seq(self._control_word)
        await self.start_seq(seq)
        stop.set()
        await task

        fields = f"read_data={seq.rdata:#010x} exp={self._sensed_control_word:#010x}"
        assert seen_active and seen_shim, (
            f"CHK-READ-ALIVE FAIL ({tag}): a frontdoor OTP read presented no command to "
            f"the fuse bank: if_req={int(seen_active)} shim_cmd={int(seen_shim)}"
        )
        assert seq.rdata == self._sensed_control_word, (
            f"CHK-READ-ALIVE FAIL ({tag}): a frontdoor OTP read did not return the sensed "
            f"control word: {fields}"
        )
        self.logger.info(
            "CHK-READ-ALIVE PASS (%s): a frontdoor OTP read drove a bank command "
            "if_req=%d shim_cmd=%d %s",
            tag,
            seen_active,
            seen_shim,
            fields,
        )

    async def _csr(self, op: SepAxiOp, addr: int, data: int = 0) -> int:
        seq = SepAxiAccessSeq(
            f"efuse_{op.value}_0x{addr:08x}", op=op, addr=addr, wdata=data, size=2
        )
        await self.start_seq(seq)
        return seq.rdata & 0xFFFF_FFFF

    async def _read_probe(self) -> tuple[int, int, int, int]:
        await ReadOnly()
        dut = cocotb.top
        return (
            int(dut.efuse_read_done_o.value),
            int(dut.efuse_read_busy_o.value),
            int(dut.efuse_read_error_o.value),
            int(dut.efuse_read_back_data_o.value),
        )

    async def _await_read_done(self, limit: int = 400) -> tuple[int, int, int, int]:
        """Wait on the DUT's own done, not on a CSR poll.

        The error legs below are graded on the interface outputs, so the wait
        has to observe the same signals; polling the CSR would let a read that
        never retires look like one that did.
        """
        for _ in range(limit):
            await RisingEdge(cocotb.top.clk_i)
            probe = await self._read_probe()
            if probe[0]:
                return probe
        raise AssertionError(f"the read interface never asserted read_done within {limit} cycles")

    async def _read_error_lifecycle(self) -> None:
        """read_error_o is set by a timed-out read; the next legal read clears it.

        Two timed-out reads each set the error. The read after the first is of
        a different word (CHK-READ-ERR-CLEAR-REQUEST); the read after the
        second retries the timed-out word (CHK-READ-ERR-CLEAR-SUCCESS). Both
        enter with the error at 1, so each fails on RTL that keeps it.
        """
        # The read before the armed one is of the recovery word, so the read
        # data it leaves differs from the control word the armed read must
        # return.
        await self.start_seq(sep_efuse_direct_read_seq(self._recovery_word))
        _, _, _, data = await self._read_probe()
        rd_data = await self._csr(SepAxiOp.READ, _READ_DATA)
        assert data == rd_data == self._sensed_recovery_word, (
            f"CTRL-READ-ERR-TIMEOUT-ARMED-PRE FAIL: the read before the armed read left "
            f"data={data:#010x} read_data={rd_data:#010x}, expected the recovery word "
            f"{self._sensed_recovery_word:#010x}"
        )
        self.logger.info(
            "CTRL-READ-ERR-TIMEOUT-ARMED-PRE PASS: the read before the armed read left "
            "addr=%#x data=%#010x read_data=%#010x exp=%#010x (control word %#010x)",
            self._recovery_word * 32,
            data,
            rd_data,
            self._sensed_recovery_word,
            self._sensed_control_word,
        )

        # With the timeout enabled at its reset count, a read completes
        # without error and returns the sensed word.
        await self._read_with_reset_timeout()

        await self._timed_out_read("CHK-READ-ERR-TIMEOUT")

        # The next legal read after the timed-out one completes with no error
        # and the sensed word of its own address (architecture.adoc:126-129;
        # efuse_interface_ctrl.rdl:127, :133; smc-programming.adoc:1883-1891).
        # It reads the recovery word, not the timed-out control word, so the
        # two expected words differ. The error of the timed-out read is the
        # precondition. When the flag clears is not stated; it is logged.
        await self._csr(SepAxiOp.WRITE, _READ_TIMEOUT, 0)
        await self._csr(SepAxiOp.WRITE, _READ_CTRL, 0)
        timed_out_addr = self._read_addr
        _, _, err_after_cleanup, _ = await self._read_probe()
        held = await self._kick_and_catch(self._recovery_word * 32)
        assert held, (
            "CHK-READ-ERR-CLEAR-REQUEST FAIL: the read interface presented no bank "
            "command for the read after the timed-out one"
        )
        _, _, err_after_go, _ = await self._read_probe()
        done, busy, err, data = await self._await_read_done()
        ctrl = await self._csr(SepAxiOp.READ, _READ_CTRL)
        rd_data = await self._csr(SepAxiOp.READ, _READ_DATA)
        await self._csr(SepAxiOp.WRITE, _READ_CTRL, 0)
        self.logger.info(
            "INFO-READ-ERR-CLEAR-EDGE err_after_cleanup=%d err_after_go=%d graded=0",
            err_after_cleanup,
            err_after_go,
        )
        sensed = self._sensed_recovery_word
        rd_done = int(bool(ctrl & _RD_DONE))
        rd_busy = int(bool(ctrl & _RD_BUSY))
        rd_status = int(bool(ctrl & _RD_STATUS))
        fields = (
            f"timed_out_addr={timed_out_addr:#x} "
            f"timed_out_word={self._sensed_control_word:#010x} "
            f"addr={self._read_addr:#x} bank_req={int(held)} done={done} busy={busy} err={err} "
            f"read_done={rd_done} read_busy={rd_busy} read_status={rd_status} "
            f"data={data:#010x} read_data={rd_data:#010x} exp={sensed:#010x}"
        )
        ok = (done, busy, err) == (1, 0, 0) and (rd_done, rd_busy, rd_status) == (1, 0, 0)
        assert ok and data == sensed and rd_data == sensed, (
            "CHK-READ-ERR-CLEAR-REQUEST FAIL: the read after a timed-out read did not "
            f"complete with no error and the sensed word: {fields}"
        )
        self.logger.info("CHK-READ-ERR-CLEAR-REQUEST PASS: %s", fields)

        # Set the error again, then retry the timed-out word with the timeout
        # disabled: the successful read must clear the error and return the
        # sensed word of the address that timed out.
        await self._timed_out_read("CTRL-READ-ERR-SET")
        await self._csr(SepAxiOp.WRITE, _READ_TIMEOUT, 0)
        await self._csr(SepAxiOp.WRITE, _READ_CTRL, 0)
        # The retry must enter with the error of the timed-out read still set,
        # or a pass would not show that the successful read cleared it.
        _, _, err_before, _ = await self._read_probe()
        assert err_before == 1, (
            f"GUARD-READ-ERR-CLEAR-SUCCESS-ENTRY FAIL: read_error_o={err_before} after the "
            "cleanup writes and before the retry, want 1, so the retry cannot show the clear"
        )
        self.logger.info(
            "GUARD-READ-ERR-CLEAR-SUCCESS-ENTRY PASS: read_error_o=%d before the retry",
            err_before,
        )
        held = await self._kick_and_catch(self._control_word * 32)
        assert held, (
            "CHK-READ-ERR-CLEAR-SUCCESS FAIL: the read interface presented no bank "
            "command for the retry of the timed-out word"
        )
        done, busy, err, data = await self._await_read_done()
        ctrl = await self._csr(SepAxiOp.READ, _READ_CTRL)
        rd_data = await self._csr(SepAxiOp.READ, _READ_DATA)
        await self._csr(SepAxiOp.WRITE, _READ_CTRL, 0)
        sensed = self._sensed_control_word
        rd_done = int(bool(ctrl & _RD_DONE))
        rd_busy = int(bool(ctrl & _RD_BUSY))
        rd_status = int(bool(ctrl & _RD_STATUS))
        fields = (
            f"addr={self._read_addr:#x} err_before={err_before} bank_req={int(held)} "
            f"done={done} busy={busy} err={err} read_done={rd_done} read_busy={rd_busy} read_status={rd_status} "
            f"data={data:#010x} read_data={rd_data:#010x} exp={sensed:#010x}"
        )
        ok = (done, busy, err) == (1, 0, 0) and (rd_done, rd_busy, rd_status) == (1, 0, 0)
        assert ok and data == sensed and rd_data == sensed, (
            "CHK-READ-ERR-CLEAR-SUCCESS FAIL: a successful retry of the timed-out word "
            f"did not clear the error and return the sensed word: {fields}"
        )
        self.logger.info("CHK-READ-ERR-CLEAR-SUCCESS PASS: %s", fields)

    async def _timed_out_read(self, tag: str) -> None:
        """A read of the control word that outlives its timeout budget sets the error.

        It retires with done and the error set (efuse_interface_ctrl.rdl:133;
        smc-programming.adoc:1824-1825, 1846-1850). The budget is short enough that the
        SHIM cannot answer inside it, and the read must present its bank
        command, so the timeout decides the outcome. The read data register is
        loaded with 0 (efuse_interface_ctrl.rdl:153); it must hold a non-zero word
        before the go, so an unchanged register fails.
        """
        timeout = (
            _place(
                EFUSE_INTERFACE_CTRL,
                "EFUSE_READ_REQ_TIMEOUT",
                "read_req_timeout_cycles",
                _TIMEOUT_CYCLES,
            )
            | _TIMEOUT_EN
        )
        await self._csr(SepAxiOp.WRITE, _READ_TIMEOUT, timeout)
        timeout_rb = await self._csr(SepAxiOp.READ, _READ_TIMEOUT)
        assert timeout_rb == timeout, (
            f"test bug: EFUSE_READ_REQ_TIMEOUT reads {timeout_rb:#010x} after writing "
            f"{timeout:#010x}, so the short timeout is not armed"
        )
        rd_data_before = await self._csr(SepAxiOp.READ, _READ_DATA)
        assert rd_data_before != 0, (
            f"CTRL-MISSING {tag}: EFUSE_READ_INTERFACE_READ_DATA reads 0 before the go, so "
            "the 0 that a timed-out read loads would not show"
        )
        held = await self._kick_and_catch(self._control_word * 32)
        assert held, (
            f"{tag} FAIL: the read interface presented no bank command, "
            "so the read was not accepted and an error could not come from the timeout"
        )
        done, busy, err, data = await self._await_read_done()
        ctrl = await self._csr(SepAxiOp.READ, _READ_CTRL)
        rd_data = await self._csr(SepAxiOp.READ, _READ_DATA)
        rd_done = int(bool(ctrl & _RD_DONE))
        rd_busy = int(bool(ctrl & _RD_BUSY))
        rd_status = int(bool(ctrl & _RD_STATUS))
        fields = (
            f"t_cycles={_TIMEOUT_CYCLES:#x} t_reg={timeout_rb:#010x} done={done} busy={busy} "
            f"err={err} read_done={rd_done} read_busy={rd_busy} read_status={rd_status} "
            f"data={data:#010x} read_data_before={rd_data_before:#010x} "
            f"read_data={rd_data:#010x} exp_read_data=0x00000000 "
            f"addr={self._read_addr:#x} bank_req={int(held)}"
        )
        ok = (done, busy, err) == (1, 0, 1) and (rd_done, rd_busy, rd_status) == (1, 0, 1)
        assert ok and rd_data == 0, (
            f"{tag} FAIL: a read that outlived its timeout budget did not "
            f"retire with done, the error set and read data 0: {fields}"
        )
        self.logger.info("%s PASS: %s", tag, fields)

    async def _read_with_reset_timeout(self) -> None:
        """A read with the timeout armed at its reset count completes cleanly.

        The error term carries the grade. The leg before leaves read_error_o at
        0, and this read is accepted (its bank command is caught), so an error
        here can only come from the armed timeout firing before the bank
        answers. The data terms compare the sensed control word, which a
        timed-out read replaces with zero.
        """
        timeout = (
            _place(
                EFUSE_INTERFACE_CTRL,
                "EFUSE_READ_REQ_TIMEOUT",
                "read_req_timeout_cycles",
                _TIMEOUT_RESET_CYCLES,
            )
            | _TIMEOUT_EN
        )
        await self._csr(SepAxiOp.WRITE, _READ_TIMEOUT, timeout)
        timeout_rb = await self._csr(SepAxiOp.READ, _READ_TIMEOUT)
        assert timeout_rb == timeout, (
            f"test bug: EFUSE_READ_REQ_TIMEOUT reads {timeout_rb:#010x} after writing "
            f"{timeout:#010x}, so the timeout is not armed at the reset count"
        )
        _, _, err_before, _ = await self._read_probe()
        assert err_before == 0, (
            f"test bug: read_error_o={err_before} before the armed read, so an error "
            "after it could not be attributed to the timeout"
        )
        held = await self._kick_and_catch(self._control_word * 32)
        assert held, (
            "CHK-READ-ERR-TIMEOUT-ARMED FAIL: the read interface presented no bank "
            "command, so the read was not accepted and the timeout never ran"
        )
        done, busy, err, data = await self._await_read_done()
        ctrl = await self._csr(SepAxiOp.READ, _READ_CTRL)
        rd_data = await self._csr(SepAxiOp.READ, _READ_DATA)
        await self._csr(SepAxiOp.WRITE, _READ_CTRL, 0)
        sensed = self._sensed_control_word
        rd_done = int(bool(ctrl & _RD_DONE))
        rd_busy = int(bool(ctrl & _RD_BUSY))
        rd_status = int(bool(ctrl & _RD_STATUS))
        fields = (
            f"t_cycles={_TIMEOUT_RESET_CYCLES:#x} t_reg={timeout_rb:#010x} "
            f"addr={self._read_addr:#x} err_before={err_before} bank_req={int(held)} "
            f"done={done} busy={busy} err={err} "
            f"read_done={rd_done} read_busy={rd_busy} read_status={rd_status} "
            f"data={data:#010x} read_data={rd_data:#010x} exp={sensed:#010x}"
        )
        ok = (done, busy, err) == (1, 0, 0) and (rd_done, rd_busy, rd_status) == (1, 0, 0)
        assert ok and data == sensed and rd_data == sensed, (
            "CHK-READ-ERR-TIMEOUT-ARMED FAIL: a read with the timeout enabled at its "
            f"reset count did not complete cleanly with the sensed word: {fields}"
        )
        self.logger.info("CHK-READ-ERR-TIMEOUT-ARMED PASS: %s", fields)

    async def _read_blocked_by_secure_tm(self) -> None:
        """A read refused by the guard retires as an error with zero data.

        The refusal completes with done 1, status 1 and read data 0, and no fuse
        command is issued (hw/ip/efuse/doc/architecture.adoc:455-457, :465-466).
        From before the address write to the register reads, no clock may show a
        request of the read interface before the guard (``efuse_read_cmd_req_valid_o``)
        or a command at the SHIM port after it (``efuse_shim_cmd_valid_o``).
        ``read_enable`` must read back 1, or the refusal could be that of a go
        with the enable clear.
        """
        dut = cocotb.top
        dut.test_en_strap_i.value = 1
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        secure_tm = int(dut.secure_tm_o.value) & 1
        assert secure_tm == 1, (
            "test bug: TEST_EN raised and resensed but secure_tm_o is still 0, so the "
            "guard is not blocking and the refusal below would not be under test"
        )
        req_stop = Event()
        req_count = cocotb.start_soon(self._count_not_low(dut.efuse_read_cmd_req_valid_o, req_stop))
        shim_count = cocotb.start_soon(self._count_not_low(dut.efuse_shim_cmd_valid_o, req_stop))
        await self._kick(self._control_word * 32)
        done, busy, err, data = await self._await_read_done()
        ctrl = await self._csr(SepAxiOp.READ, _READ_CTRL)
        rd_data = await self._csr(SepAxiOp.READ, _READ_DATA)
        req_stop.set()
        req_cycles = await req_count
        shim_cycles = await shim_count
        rd_done = int(bool(ctrl & _RD_DONE))
        rd_busy = int(bool(ctrl & _RD_BUSY))
        rd_status = int(bool(ctrl & _RD_STATUS))
        rd_enable = int(bool(ctrl & _ENABLE))
        fields = (
            f"secure_tm={secure_tm} addr={self._read_addr:#x} read_enable={rd_enable} "
            f"if_req_cycles={req_cycles} shim_cmd_cycles={shim_cycles} "
            f"done={done} busy={busy} err={err} read_done={rd_done} "
            f"read_busy={rd_busy} read_status={rd_status} data={data:#010x} "
            f"read_data={rd_data:#010x}"
        )
        assert rd_enable == 1, (
            f"CTRL-MISSING CHK-READ-ERR-BLOCKED: read_enable reads 0 after the go: {fields}, "
            "so the refusal could come from the clear enable"
        )
        ok = (done, busy, err) == (1, 0, 1) and (rd_done, rd_busy, rd_status) == (1, 0, 1)
        assert ok and req_cycles == 0 and shim_cycles == 0, (
            f"CHK-READ-ERR-BLOCKED FAIL: a guard-blocked read reported {fields}, "
            "expected done/busy/err 1/0/1, the same register fields and no bank command"
        )
        assert data == 0 and rd_data == 0, (
            f"CHK-READ-ERR-BLOCKED FAIL: a blocked read reported {fields}, expected "
            "zero data -- a refused read must not hand back fuse content"
        )
        await self._csr(SepAxiOp.WRITE, _READ_CTRL, 0)
        self.logger.info(
            "CHK-READ-ERR-BLOCKED PASS: %s; a read refused while secure_tm is latched "
            "retires with error set and zero data",
            fields,
        )

    async def _assert_program_alive(self, bit_offset: int) -> None:
        """Positive control for the program machine, on the two taps of the no-command term.

        The request half of CHK-PROGRAM-FAILCLOSED asserts that this interface
        presents no command. A machine that never issues one -- because nothing
        ever asks it to -- satisfies that on any RTL, so a real program must be
        shown to move it first.

        The first go must complete with program_status 0. A program FSM that
        loses the first go after an illegal state leaves done and status at 1,
        and the sequence then programs the bit again (``retry_count``).
        """
        seen_active = seen_shim = False
        stop = Event()

        async def _watch() -> None:
            nonlocal seen_active, seen_shim
            while not stop.is_set():
                await RisingEdge(cocotb.top.clk_i)
                await ReadOnly()
                self._live_states["program"].add(int(cocotb.top.efuse_program_state_o.value))
                if int(cocotb.top.efuse_program_cmd_req_valid_o.value):
                    seen_active = True
                if int(cocotb.top.efuse_shim_cmd_valid_o.value):
                    seen_shim = True

        task = cocotb.start_soon(_watch())
        seq = sep_efuse_otp_program_seq(_CONTROL_PROGRAM_WORD * 32 + bit_offset)
        await self.start_seq(seq)
        stop.set()
        await task

        assert seen_active and seen_shim, (
            "CHK-PROGRAM-ALIVE FAIL: a frontdoor OTP program presented no command to "
            "the fuse bank, so the no-command term of CHK-PROGRAM-FAILCLOSED would "
            f"hold on a tap that never moves: if_req={int(seen_active)} shim_cmd={int(seen_shim)}"
        )
        assert seq.retry_count == 0, (
            f"CHK-PROGRAM-ALIVE FAIL: the first go of a frontdoor OTP program did not complete "
            f"with program_status 0: SPARE7 bit {bit_offset} retries={seq.retry_count}"
        )
        self.logger.info(
            "CHK-PROGRAM-ALIVE PASS: a frontdoor OTP program drove a bank command "
            "(SPARE7 bit %d) retries=%d if_req=%d shim_cmd=%d",
            bit_offset,
            seq.retry_count,
            seen_active,
            seen_shim,
        )

    def _illegal_states(self, which: str) -> tuple[int, ...]:
        """The codes outside the encodings ``which`` showed during its control.

        The read and program controls run a real frontdoor operation, so the
        state output passes through idle and waiting. Exactly two encodings
        must appear; anything else means the probe or the control did not
        see the machine move, and the complement would not be the illegal set.
        """
        live = sorted(self._live_states[which])
        assert len(live) == _LIVE_STATE_COUNT, (
            f"CTRL-{which.upper()}-LIVE-STATES FAIL: the {which} state output showed "
            f"{[hex(v) for v in live]} during the frontdoor control, expected "
            f"{_LIVE_STATE_COUNT} encodings (idle and waiting)"
        )
        illegal = tuple(v for v in range(_STATE_CODES) if v not in live)
        self.logger.info(
            "CTRL-%s-LIVE-STATES live=%s inject=%s",
            which.upper(),
            ",".join(f"{v:#04x}" for v in live),
            ",".join(f"{v:#04x}" for v in illegal),
        )
        return illegal

    async def _kick(self, bit_addr: int) -> None:
        """Start one frontdoor read and return without retiring it.

        ``EFUSE_READ_ADDR`` must read back the written address before the go; the
        readback stays in ``_read_addr`` for the log fields.
        """
        addr = _place(EFUSE_INTERFACE_CTRL, "EFUSE_READ_ADDR", "efuse_addr", bit_addr)
        await self._csr(SepAxiOp.WRITE, _READ_ADDR, addr)
        self._read_addr = await self._csr(SepAxiOp.READ, _READ_ADDR)
        assert self._read_addr == addr, (
            f"CTRL-MISSING READ-ADDR: EFUSE_READ_ADDR reads {self._read_addr:#x} after writing "
            f"{addr:#x}, so the read would not be of the word under test"
        )
        self.logger.info("CTRL-READ-ADDR addr=%#x exp=%#x before the go", self._read_addr, addr)
        await self._csr(SepAxiOp.WRITE, _READ_CTRL, _GO | _ENABLE)

    async def _quiesce(self, which: str, chk: str) -> int:
        """Drop the enable, clear the sticky request error, and wait for idle.

        An aborted operation leaves its enable asserted, which starves the
        shared command channel, and may leave efuse_req_error latched. Neither
        is graded here, but either would make the next leg fail for a reason
        that has nothing to do with the state machine.

        Returns the clocks until busy and the bank request are both 0. An
        interface that stays busy or keeps its request fails ``chk``.
        """
        await self._csr(SepAxiOp.WRITE, _READ_CTRL if which == "read" else _PROGRAM_CTRL, 0)
        await self._csr(SepAxiOp.WRITE, _IFACE_STATUS, _REQ_ERROR_CLEAR)

        # Wait for the interface to retire and then leave margin.
        #
        # NOTE: the shared channel can still be busy at this point. The reference
        # SHIM runs a command it has started to its end when the interface
        # withdraws it, and sends no response for it
        # (hw/ip/efuse/doc/interface.adoc:120-126).
        # This leaf waits on the interface outputs it grades, and the legs that
        # follow each resense before they need the channel.
        dut = cocotb.top
        for settle_clks in range(1, _SETTLE_LIMIT + 1):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            busy = int(getattr(dut, f"efuse_{which}_busy_o").value)
            req = int(getattr(dut, f"efuse_{which}_cmd_req_valid_o").value)
            if not busy and not req:
                break
        else:
            raise AssertionError(
                f"{chk} FAIL: the {which} interface did not settle within {_SETTLE_LIMIT} "
                f"clocks: busy_o={busy} cmd_req_valid_o={req}"
            )
        await ClockCycles(dut.clk_i, _SETTLE_CYCLES)
        return settle_clks

    @staticmethod
    def _not_low(sig) -> int:
        """0 when ``sig`` reads 0; 1 when it reads 1, X or Z."""
        return int(str(sig.value).strip() != "0")

    async def _count_not_low(self, sig, stop: Event) -> int:
        """Count the clocks on which ``sig`` does not read 0 until ``stop``."""
        cycles = 0
        while not stop.is_set():
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            cycles += self._not_low(sig)
        return cycles

    async def _kick_and_catch(self, bit_addr: int, limit: int = 400) -> bool:
        """Start a read and return on the cycle its bank request is up.

        The watcher runs CONCURRENTLY with the register write. Kicking first and
        watching afterwards misses the window: the write retires through the AXI
        sequencer, and by the time it returns the whole bank operation (about 30 cycles)
        can already be over, leaving nothing in flight to inject into.
        """
        dut = cocotb.top
        kick = cocotb.start_soon(self._kick(bit_addr))
        try:
            for _ in range(limit):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                if int(dut.efuse_read_cmd_req_valid_o.value):
                    return True
            return False
        finally:
            await kick

    async def _assert_request_held(self, bit_addr: int) -> None:
        """Control: measure how many cycles the bank request stays asserted.

        INFO-READ-SUPPRESS logs whether the request drops while the illegal code
        is held. That value means something only if a machine left alone keeps
        the request high across the same edge, so measure the hold first, on
        unforced outputs, and require it to outlast the one cycle the injection
        costs.
        """
        held = await self._kick_and_catch(bit_addr)
        assert held, (
            "CTRL-READ-HELD FAIL: the read interface never presented a "
            "command to the fuse bank, so there is no in-flight window to inject into"
        )
        cycles = 1
        dut = cocotb.top
        while cycles < 400:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if not int(dut.efuse_read_cmd_req_valid_o.value):
                break
            cycles += 1
        await self._quiesce("read", "CTRL-READ-HELD")
        assert cycles >= 2, (
            "CTRL-READ-HELD FAIL: the bank request was asserted for only "
            f"{cycles} cycle, so it would fall on its own across the injection edge"
        )
        self.logger.info("CTRL-READ-HELD cycles=%d", cycles)

    async def _inject(self, which: str, state: int, leg: int) -> None:
        """Force an illegal code for one cycle and grade how the interface completes.

        The read leg injects while a real read is in flight with its request
        asserted. The program leg injects into an idle interface: the reference
        SHIM completes the bank access of a withdrawn program
        (hw/ip/efuse/doc/interface.adoc:120-126), so an in-flight injection
        would program its bit.
        """
        dut = cocotb.top
        en = getattr(dut, f"efuse_{which}_state_inject_en_i")
        val = getattr(dut, f"efuse_{which}_state_inject_i")
        tag = which.upper()
        in_flight = which == "read"
        req_valid = getattr(dut, f"efuse_{which}_cmd_req_valid_o")
        shim_valid = dut.efuse_shim_cmd_valid_o

        if in_flight:
            # The recovery word stays in the read data register after a leg; a
            # good read replaces it, so each leg shows its own load.
            await self.start_seq(sep_efuse_direct_read_seq(self._control_word))
            held = await self._kick_and_catch(self._control_word * 32)
            assert held, (
                "test bug: the read interface presented no command, so the injection "
                "would land in an idle window"
            )

        # An error after the injection is attributable to it only where the
        # error output, and on the idle program interface program_status, enter
        # low. _quiesce clears only the interface-level efuse_req_error, so an
        # idle interface keeps the error of its last retirement.
        status_before = 0
        if not in_flight:
            status_before = int(bool(await self._csr(SepAxiOp.READ, _PROGRAM_CTRL) & _PG_STATUS))
        await ReadOnly()
        err_before = int(getattr(dut, f"efuse_{which}_error_o").value)
        done_before = int(getattr(dut, f"efuse_{which}_done_o").value)
        busy_before = int(getattr(dut, f"efuse_{which}_busy_o").value)
        data_probe = dut.efuse_read_back_data_o if in_flight else dut.efuse_program_read_back_data_o
        data_before = int(data_probe.value)
        before = f"error_o={err_before} data={data_before:#010x}"
        if not in_flight:
            before += f" program_status={status_before}"
        assert err_before == 0 and status_before == 0, (
            f"CTRL-{tag}-FAILCLOSED-CLEAN FAIL: {before} before the leg {leg} injection, "
            "so an error after it could be a stale one"
        )
        assert done_before == 0 and data_before != _RECOVERY_DATA, (
            f"CTRL-{tag}-FAILCLOSED-CLEAN FAIL: done_o={done_before} {before} before the leg "
            f"{leg} injection, so the done or the read data after it could be a stale one"
        )
        assert not in_flight or busy_before == 1, (
            f"CTRL-{tag}-FAILCLOSED-CLEAN FAIL: busy_o={busy_before} "
            f"before the leg {leg} injection, so the read is not in flight"
        )
        self.logger.info(
            "CTRL-%s-FAILCLOSED-CLEAN state=%#04x leg=%d %s done_o=%d busy_o=%d "
            "before the injection",
            tag,
            state,
            leg,
            before,
            done_before,
            busy_before,
        )

        req_stop = Event()
        if not in_flight:
            req_count = cocotb.start_soon(self._count_not_low(req_valid, req_stop))
            shim_count = cocotb.start_soon(self._count_not_low(shim_valid, req_stop))
        await NextTimeStep()
        val.value = state
        en.value = 1
        await RisingEdge(dut.clk_i)

        await ReadOnly()
        observed = int(getattr(dut, f"efuse_{which}_state_o").value)
        if observed != state:
            raise AssertionError(
                f"CTRL-{tag}-INJECT FAIL: {which} state reads {observed:#04x}, expected "
                f"the injected {state:#04x}, so the force did not reach the register"
            )
        req_held = int(getattr(dut, f"efuse_{which}_cmd_req_valid_o").value)
        self.logger.info(
            "CTRL-%s-INJECT state=%#04x observed=%#04x leg=%d", tag, state, observed, leg
        )
        if in_flight:
            self.logger.info(
                "INFO-READ-SUPPRESS state=%#04x leg=%d req=%d graded=0", state, leg, req_held
            )

        # Release, then sample the interface on the following edge.
        await NextTimeStep()
        en.value = 0
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        recovered = int(getattr(dut, f"efuse_{which}_state_o").value)
        req = self._not_low(req_valid)
        shim = self._not_low(shim_valid)
        err = int(getattr(dut, f"efuse_{which}_error_o").value)
        done = int(getattr(dut, f"efuse_{which}_done_o").value)
        busy = int(getattr(dut, f"efuse_{which}_busy_o").value)
        data = int(data_probe.value)
        if in_flight:
            req_count = cocotb.start_soon(self._count_not_low(req_valid, req_stop))
            shim_count = cocotb.start_soon(self._count_not_low(shim_valid, req_stop))
        ctrl = await self._csr(SepAxiOp.READ, _READ_CTRL if in_flight else _PROGRAM_CTRL)

        if in_flight:
            self.logger.info(
                "INFO-READ-FAILCLOSED state=%#04x leg=%d recovered=%#04x req=%d err=%d "
                "done=%d busy=%d data=%#010x sensed=%#010x rd_ctrl=%#010x graded=0",
                state,
                leg,
                recovered,
                req,
                err,
                done,
                busy,
                data,
                self._sensed_control_word,
                ctrl,
            )
            settle_clks = await self._quiesce(which, "CHK-READ-FAILCLOSED-REQ")
            req_stop.set()
            req_cycles = req + await req_count
            shim_cycles = shim + await shim_count
            err, status, reg_done, reg_data = await self._settled_outcome(which)
            fields = f"state={state:#04x} leg={leg} err={err} read_status={status}"
            assert (err, status) == (1, 1), (
                f"CHK-READ-FAILCLOSED-ERR FAIL: an illegal read state reported no error: {fields}"
            )
            self.logger.info("CHK-READ-FAILCLOSED-ERR PASS: %s", fields)
            fields = (
                f"state={state:#04x} leg={leg} if_req_cycles={req_cycles} "
                f"shim_cmd_cycles={shim_cycles} settle_clks={settle_clks}"
            )
            assert req_cycles == 0 and shim_cycles == 0, (
                "CHK-READ-FAILCLOSED-REQ FAIL: the read interface issued a bank command "
                f"after the recovery with no new go: {fields}"
            )
            self.logger.info("CHK-READ-FAILCLOSED-REQ PASS: %s", fields)
            self._grade_recovery(tag, state, leg, done_before, reg_done, data_before, reg_data)
        else:
            self.logger.info(
                "INFO-PROGRAM-FAILCLOSED-STATUS state=%#04x leg=%d recovered=%#04x "
                "err_before=%d done_before=%d busy_before=%d err=%d done=%d busy=%d "
                "data=%#010x pg_ctrl=%#010x graded=0",
                state,
                leg,
                recovered,
                err_before,
                done_before,
                busy_before,
                err,
                done,
                busy,
                data,
                ctrl,
            )
            # The request is counted on every clock from the force edge until
            # the interface settles, not only on the release edge.
            settle_clks = await self._quiesce(which, "CHK-PROGRAM-FAILCLOSED")
            req_stop.set()
            req_cycles = await req_count
            shim_cycles = await shim_count
            err, status, reg_done, reg_data = await self._settled_outcome(which)
            fields = (
                f"state={state:#04x} leg={leg} if_req_cycles={req_cycles} "
                f"shim_cmd_cycles={shim_cycles} settle_clks={settle_clks} "
                f"err_before={err_before} err={err} program_status={status}"
            )
            assert req_cycles == 0 and shim_cycles == 0 and (err, status) == (1, 1), (
                "CHK-PROGRAM-FAILCLOSED FAIL: an illegal state on the idle program "
                f"interface issued a bank command or reported no error: {fields}"
            )
            self.logger.info("CHK-PROGRAM-FAILCLOSED PASS: %s", fields)
            self._grade_recovery(tag, state, leg, done_before, reg_done, data_before, reg_data)

    async def _settled_outcome(self, which: str) -> tuple[int, int, int, int]:
        """Error output, status field, done field and read data register after ``_quiesce``.

        No text states a recovery latency, so these are read once the interface has
        settled. ``_quiesce`` changes none of them: it issues no go, and done holds until
        the next accepted go (efuse_interface_ctrl.rdl:91, :127).
        """
        err = int(getattr(cocotb.top, f"efuse_{which}_error_o").value)
        read = which == "read"
        ctrl = await self._csr(SepAxiOp.READ, _READ_CTRL if read else _PROGRAM_CTRL)
        data = await self._csr(SepAxiOp.READ, _READ_DATA if read else _PROGRAM_DATA)
        status = int(bool(ctrl & (_RD_STATUS if read else _PG_STATUS)))
        done = int(bool(ctrl & (_RD_DONE if read else _PG_DONE)))
        return err, status, done, data

    def _grade_recovery(
        self,
        tag: str,
        state: int,
        leg: int,
        done_before: int,
        done: int,
        data_before: int,
        data: int,
    ) -> None:
        """The interface completes with done 1 and the recovery word in its data register.

        ``done`` and ``data`` are frontdoor reads after the interface settles.
        ``done_before`` and ``data_before`` are the samples that
        CTRL-<tag>-FAILCLOSED-CLEAN requires to be 0 and another word before the injection.
        """
        fields = f"state={state:#04x} leg={leg} done_before={done_before} done={done}"
        assert done == 1, (
            f"CHK-{tag}-FAILCLOSED-DONE FAIL: an illegal state did not complete with done: {fields}"
        )
        self.logger.info("CHK-%s-FAILCLOSED-DONE PASS: %s", tag, fields)
        fields = (
            f"state={state:#04x} leg={leg} data_before={data_before:#010x} "
            f"data={data:#010x} exp={_RECOVERY_DATA:#010x}"
        )
        assert data == _RECOVERY_DATA, (
            f"CHK-{tag}-FAILCLOSED-DATA FAIL: the read data register does not hold the "
            f"recovery word after an illegal state: {fields}"
        )
        self.logger.info("CHK-%s-FAILCLOSED-DATA PASS: %s", tag, fields)

    def _pick_pg_bits(self, img) -> list[int]:
        """SPARE7 bit indices to use as program stimulus, taken from the image.

        Every bit returned is ALREADY SET in the golden, so the array cannot
        change: the interface issues its bank command either way, which is
        what CHK-PROGRAM-ALIVE grades, and the OTP image still matches the
        golden that the next resense compares against.

        The image is randomized per seed, so these cannot be constants: a bit
        set in one seed's image can be clear in another's, and programming it
        would move the array.
        """
        spare7 = img.field_int("SPARE7") & 0xFFFFFFFF
        bits = [b for b in range(32) if (spare7 >> b) & 1]
        assert len(bits) >= _PROGRAM_BITS_NEEDED, (
            f"test bug: SPARE7 word 0 of this seed's image is {spare7:#010x}, which has "
            f"only {len(bits)} bit(s) set, and the program controls need "
            f"{_PROGRAM_BITS_NEEDED} already-set bits to avoid changing the array"
        )
        return bits[:_PROGRAM_BITS_NEEDED]

    async def run_scenario(self) -> None:
        img = self.select_efuse_image(lc_raw=LC_PROD)
        pg_bits = self._pick_pg_bits(img)
        self._control_word = img.field(_CONTROL_FIELD).word
        if (img.words[self._control_word] & 0xFFFF_FFFF) == 0:
            img.words[self._control_word] = 0xA5A5_5A5A
        self._sensed_control_word = img.shadow_word(self._control_word)
        assert self._sensed_control_word != 0, (
            f"test bug: {_CONTROL_FIELD} word {self._control_word} is staged "
            "as 0, so a recovery that returns zero would not be "
            "distinguishable from a leaked fuse word"
        )
        self._recovery_word = img.field(_RECOVERY_FIELD).word
        staged = img.words[self._recovery_word] & 0xFFFF_FFFF
        if staged in (0, self._sensed_control_word):
            inverted = (~self._sensed_control_word) & 0xFFFF_FFFF
            img.words[self._recovery_word] = inverted or 0x5A5A_A5A5
        self._sensed_recovery_word = img.shadow_word(self._recovery_word)
        assert self._sensed_recovery_word not in (0, self._sensed_control_word), (
            f"test bug: {_RECOVERY_FIELD} word {self._recovery_word} is staged as "
            f"{self._sensed_recovery_word:#010x}, so the recovery read could not tell "
            "its own word from zero or from the timed-out read's word"
        )
        self.write_efuse_image(img)
        self._live_states: dict[str, set[int]] = {"read": set(), "program": set()}
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)

        # Controls first: both interfaces issue a bank command when asked.
        await self._assert_read_alive("before")
        await self._assert_program_alive(pg_bits[0])
        read_illegal = self._illegal_states("read")
        program_illegal = self._illegal_states("program")

        # Establish the in-flight window before logging a withdrawal inside it.
        await self._assert_request_held(self._control_word * 32)

        for leg, state in enumerate(read_illegal, start=1):
            await self._inject("read", state, leg)
        # The read FSM serves a new request after the injections (OCAH-HSR-SEP-010).
        await self._assert_read_alive("after")

        for leg, state in enumerate(program_illegal, start=1):
            # A program that ran before leaves program_done at 1, and an earlier
            # leg leaves program_status at 1. A cold reset returns both to their
            # reset value 0 (efuse_interface_ctrl.rdl:91, :97), so this leg's
            # done and error are set by its own injection. The alive check ends
            # in ReadOnly; leave it before the reset drives rst_ni.
            await RisingEdge(cocotb.top.clk_i)
            await self.resense(max_cycles=_MAX_SENSE_CYCLES)
            # Idle window, not in flight. The reference SHIM completes the bank
            # access of a withdrawn program (hw/ip/efuse/doc/interface.adoc:120-126),
            # so an in-flight injection would program its bit. The read leg is the
            # one that logs a withdrawal.
            await self._inject("program", state, leg)
            # The program FSM serves a new request after this injection, before
            # any reset (OCAH-HSR-SEP-010).
            await self._assert_program_alive(pg_bits[leg])

        # Error lifecycle on the same interface: set by a timed-out read, and
        # the next legal read completes cleanly.
        await self._read_error_lifecycle()

        # Last, because it latches secure_tm and a resense does not undo that
        # for the legs above.
        await self._read_blocked_by_secure_tm()
        self.result_pass(
            "sep_efuse_illegal_state_fail_closed_test",
            self.random_seed(),
            len(self.required_evidence),
        )
