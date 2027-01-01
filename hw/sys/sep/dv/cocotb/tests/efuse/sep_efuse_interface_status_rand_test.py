# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Read and program interface status flags, empty program, accepted twins, no program before sense done.

A read go with ``read_enable`` clear sets ``read_status``. A read or program address
of 8192 or more sets its own address-error flag (and ``read_status`` for a read), and
the flag clears by write-one; such a request is not issued. A request that a lock
blocks sets ``efuse_req_error`` and neither address-error flag. ``program_enable``
keeps a read from reaching the bank. No bank bit changes from reset release until
sense completes; before sense done the lifecycle filter refuses every JTAG access
outside the token block. A program with data 0 programs nothing and sets no flag. A program go
with ``program_enable`` 0 sends no program command and programs nothing. Each refused
request ends with done 1 and status 1 after the window W, and a refused request made while
done is 1 leaves done 1 and sets status. A cold reset clears the three error flags with
no clear write.

Sources: ``hw/ip/efuse/regs/gen/adoc/efuse_interface_ctrl.adoc``
(``EFUSE_INTERFACE_CTRL_STATUS``, ``EFUSE_PROGRAM_CTRL``, ``EFUSE_READ_CTRL``; field
``efuse_data``, ``efuse_program_go`` and ``efuse_read_go``: a refused request issues no
command and completes at once with done 1 and status 1; ``program_done`` and
``read_done``: cleared when the next go is accepted, left set by a refused request);
``hw/ip/efuse/doc/architecture.adoc``
(section Command-path ownership; ``:406-408``, the SEP JTAG restriction);
``hw/sys/sep/doc/lifecycle_controller.adoc:92-93`` (the ``LC_STATE`` shadow holds the
INVALID encoding 4'b1111 before sensing completes);
``hw/sys/sep/doc/otp_fuse_controller.adoc`` (``:158-168``: in every ``LC_STATE`` except
TEST_DEV and RMA_CHIPLET JTAG reaches only the token block, and every other JTAG access
completes with SLVERR and read data ``0xBADCAB1E``; opening
section: the command multiplexer gives automatic sensing priority until it completes;
section Fuse Fields: 256 words of 32 bits, so 8192 bits); ``hw/ip/efuse/doc/interface.adoc``
(total storage capacity).

Image: prestaged from ``plan(test, seed)`` of ``env/sep_efuse_plan.py``: TEST_DEV, a
burned write-lock slot and a burned read-lock slot, filter-legal pair. The plan also
draws the case order, the out-of-range addresses and every program and read bit.

"Run a program" / "run a read" is a write of the address register, then one control
write with enable and go, a wait of the full window W (``_W_MULT`` x the sense time
measured at the first sense, no early exit), then reads of
``EFUSE_INTERFACE_CTRL_STATUS``, ``EFUSE_READ_CTRL`` and ``EFUSE_PROGRAM_CTRL``; both
busy bits must read 0.

Checkers:
  CHK-IF-STATUS    the error flags and ``read_status`` of each refusal case, of the
                   data-0 program and of the program go with ``program_enable`` 0
                   equal the case golden; from all three flags set, the clear bits
                   written one at a time in a fixed order each clear their flag and
                   no flag still set (``case=clear_isolation``). Each out-of-range
                   program also ends with ``program_done`` 1
                   and ``program_status`` 1, and each out-of-range read with
                   ``read_done`` 1 (``efuse_interface_ctrl.rdl``: an out-of-range
                   address is an error, done reports completion, status 1 is an
                   error).
  CHK-IF-REFUSED-DONE  each refused request (read go with ``read_enable`` 0,
                   lock-blocked read, write-locked program, data-0 program, program
                   go with ``program_enable`` 0) ends with done 1, status 1 and both
                   busy bits 0 (``efuse_read_go``, ``efuse_program_go``,
                   ``efuse_data``: the request completes at once with done 1 and
                   status 1). The read go with ``read_enable`` 0 sends no read command
                   (``efuse_read_go``: a refused request issues no command). The
                   read go with ``read_enable`` 0, the data-0 program and the program
                   go with ``program_enable`` 0 run once more after their accepted
                   twin, which left done 1 and status 0: the repeat must end with
                   done 1 and status 1 and send no read or program command
                   (``read_done``, ``program_done``: a refused request leaves it set
                   and updates the status). The program twin left the bit at 1, so the
                   bank diff of a repeated program is logged and not graded.
  CTRL-IF-PRE-GO-DONE  before each out-of-range go and each first refused go of
                   CHK-IF-REFUSED-DONE a cold reset puts ``program_done``,
                   ``program_status``, ``read_done`` and ``read_status`` at their
                   reset value 0 with no flag set, so the done and status of the go
                   are its own.
  CTRL-EFUSE-ADDR-RB  before every frontdoor go the address register reads back
                   the address that the test wrote; another value ends the leaf with
                   ``CHK-EFUSE-ADDR-RB FAIL``.
  CTRL-IF-GO-LANDED  after the both-enables go (refused or held) and
                   each refused go (data 0 and ``program_enable`` 0, first and
                   repeated) the software-owned fields of the written control
                   register read back as written, so a go that did not land fails.
                   ``read_enable`` is already 1 from the case frame read before
                   the both-enables go, so that line also requires
                   {``read_done``, ``read_status``} to read 0b10 before the go and
                   not 0b10 after it: an accepted go clears ``read_done``, a refused
                   go sets ``read_status``
                   (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:115``, ``:127``).
  CHK-IF-CMD       the data-0 program leaves the bank unchanged; the program of a 0 bit
                   of the write-locked field leaves the bank unchanged
                   (``efuse_program_go``: a request on a locked bit is refused;
                   ``hw/sys/sep/doc/otp_fuse_controller.adoc``: a write-lock blocks
                   fuse programming); no read command at
                   ``efuse_shim_command_req_o`` for the lock-blocked read (go to end of
                   W) and the both-enables read (go to the cold reset assertion); the
                   accepted read twin of each shows its read command. The program go
                   with ``program_enable`` 0 (data 1, an unlocked in-range 0 bit) sends
                   no program command at ``efuse_shim_cmd_*_o``, leaves the bank
                   unchanged and ends with ``program_busy`` 0
                   (``program_enable``: enables the program request).
  CHK-IF-OOB-CMD   each out-of-range read and program passes 0 commands to
                   ``efuse_shim_command_req_o`` from the status read after the
                   pre-go sense to the flag check before the clear, and changes
                   no bit at ``otp_bank_probe_o`` from the case frame to that
                   flag check
                   (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl``,
                   ``EFUSE_PROGRAM_ADDR`` and ``EFUSE_READ_ADDR``: a start at or
                   beyond the implemented size is not issued). One address has an
                   in-range bit address in the lower half of ``efuse_addr`` and a
                   non-zero upper half.
  CHK-IF-CTRL      every case starts with clean flags (case frame), and each refusal
                   case has an accepted twin that completes (program twins change the
                   bank by exactly their bit at ``otp_bank_probe_o``). The
                   out-of-range program case ends with one in-range program of a
                   zero bit, in an unlocked spare field, that no other case uses. The
                   program go with ``program_enable`` 0 has the same go with the
                   enable set as its twin.
  CHK-IF-READ-LIFE  every accepted read twin, sampled on each ``clk_i`` at
                   ``efuse_read_busy_o`` and ``efuse_read_done_o`` from before the go
                   to the end of W: busy is 1 in exactly one run,
                   ``efuse_shim_resp_valid_o`` is 1 on exactly one clock, inside that
                   run (one strobe per word, ``hw/ip/efuse/doc/interface.adoc``,
                   Fuse Command Protocol), done is 0 on every clock strictly inside it
                   (at least one), and done is 1 on the first clock after it (``read_busy``: the read is in
                   progress; ``read_done``: the read has completed, cleared when the
                   next ``efuse_read_go`` is accepted). Done is 1 before each twin go,
                   from the case frame read or a refused read. The first and last busy
                   clock are not graded for done.
  CTRL-IF-RESET-FLAGS-SET  after the case loop, an out-of-range program, an
                   out-of-range read and a write-locked program set
                   ``efuse_program_addr_error``, ``efuse_read_addr_error`` and
                   ``efuse_req_error``; all three read 1 before the cold reset.
  CHK-IF-RESET-FLAGS  after that cold reset and sense done, with no clear write, the
                   three flags read their reset value 0; then a program of a zero bit
                   in an unlocked spare field, that no other case programs, lands
                   (``CHK-IF-CTRL case=reset_flags``).
  CHK-IF-CLEAR-ISO  after the flag reset, for each write-one clear bit in a drawn order:
                   the three flags set again (``CTRL-IF-CLEAR-ISO-SET``), then that
                   bit alone written: the cleared flag reads 0 and both other flags
                   read 1. A clear bit that clears another flag fails.
  CHK-IF-PRESENSE-LC-DENY  the pre-sense case: from the reset release to the
                   sense-done rise, the OTP JTAG writes of ``EFUSE_PROGRAM_ADDR`` and
                   of ``EFUSE_PROGRAM_CTRL`` (enable, data 1, go) answer SLVERR with
                   ``sep_fuse_sense_done_o`` 0 at the go, no program command appears at
                   ``efuse_shim_cmd_*_o`` and no bank bit changes; after sense done the
                   software-owned fields of both registers read their RDL reset value
                   at a frontdoor read, which the written values are not, so a write
                   that the filter let through fails; and the post-sense frontdoor
                   twin lands with its command. ``CHK-HOOK FAIL`` when
                   ``t_go + t_land`` is not shorter than ``t_sense``. The core is held
                   in reset until sensing completes
                   (``hw/sys/sep/doc/reset_controller.adoc``), so the writes run on the
                   OTP JTAG port, and before sensing the ``LC_STATE`` shadow holds
                   INVALID, so the lifecycle filter refuses them
                   (``otp_fuse_controller.adoc:158-168``).
  CHK-IF-PRESENSE-JTAG-LC-DENY  each JTAG leg: from the reset release to the
                   sense-done rise, a JTAG read of a shadow-map word answers SLVERR
                   with read data ``0xBADCAB1E``, the JTAG writes of
                   ``EFUSE_PROGRAM_ADDR`` and ``EFUSE_PROGRAM_CTRL`` (go) answer
                   SLVERR, no program command appears and no bank bit changes; sense
                   done reads 0 when each JTAG access completes; after sense done the
                   software-owned fields of both registers read their RDL reset value
                   at a frontdoor read. The same line carries the positive probes:
                   after the rise the same JTAG read is OKAY and returns the staged
                   word, the sensed shadow word equals it, and the JTAG program twin
                   (``CTRL-IF-PRESENSE-JTAG-TWIN``) landed. ``CHK-HOOK FAIL ...
                   check=IF-PRESENSE-JTAG-LC-DENY`` when a JTAG access completes after
                   the rise. Golden: ``otp_fuse_controller.adoc:158-168``,
                   ``lifecycle_controller.adoc:92-93`` and
                   ``architecture.adoc:406-408``. The map read alone cannot tell the
                   filter from the MAP-window sense gate (``otp_fuse_controller.adoc:109``),
                   which also answers SLVERR; the SLVERR of the
                   two writes and the reset-value readback can.
  CTRL-IF-PRESENSE-TOKEN-PATH  in the pre-sense case and in each JTAG leg, right after
                   the JTAG go, a JTAG read of ``RMA_SIP_TOKEN_MATCH``, in the token
                   block, answers OKAY with ``sep_fuse_sense_done_o`` 0, so the JTAG
                   port is live and the refusal is the allow-list of the filter, not a
                   port that refuses every access before sense done.
  INFO-IF-PRESENSE-SENSE-GATE  in the pre-sense case and in each JTAG leg: before
                   sense done the sense gate of the MAP window
                   (``otp_fuse_controller.adoc:107-109``) and the command multiplexer
                   that gives sensing priority over a program
                   (``otp_fuse_controller.adoc:53-55``) are behind the lifecycle filter
                   for JTAG, and the core is held in reset, so no initiator of this leaf
                   reaches them before sense done. The line grades nothing.

The JTAG case runs right after the pre-sense case. Its first leg is graded with
the FCOV owner window closed; only when that leg passed does a second leg run with
the window open from before the ``rst_ni`` fall to its own grade, and it is graded
the same way.

FCOV owner window (``env/sep_fcov_gate.py``): the first FAIL or missing control
closes it, and it stays closed for the rest of the run. Every sample of the leaf
(``sep_efuse_if_status_cg`` and ``x_jtag_presense``) is held with the tag of its
graded step (``set_ef_hold_tag``) and samples only when the leaf writes that tag
to the pass label (``set_ef_hold_pass``) after every check of the step passed. An
event outside a graded step is dropped.

Log-only: the flags of the pre-sense and both-enables cases
(``INFO-IF-STATUS-FLAGS``; CHK-IF-PRESENSE-LC-DENY grades the refusal of the pre-sense
go and CHK-IF-CMD the withheld read of the both-enables case), the data of the
lock-blocked read, the field and prior bit value of the in-range program after the
out-of-range programs (``INFO-IF-OOR-PROG-TWIN``, which also prints the flags,
``program_done``, ``program_status`` and bank diff that CHK-IF-CTRL grades), and,
after the lock-program case, a read held by ``program_enable`` with
``program_enable`` cleared first: the READ commands at
``efuse_shim_command_req_o`` while held and after the clear, ``read_done`` and the
flags (``INFO-IF-ENABLE-CLEAR-ORDER``); ``read_done`` on the first and last busy clock of each
accepted read twin and the clocks with busy and done both 1
(``INFO-IF-READ-DONE-CLEAR``). The both-enables case clears
``read_enable`` before ``program_enable``, so the held read there cannot reach
the bank before its cold reset.
The bench record ``INFO-EFUSE-SHIM-DBG`` logs ``efuse_debug_bus_o``
sampled on every ``clk_i`` from the first case frame to the end of the leaf: the OR of
the write and read counter-error bits [12] and [4], the write and read FSM states
[11:8] and [3:0] seen, and the OR of the other bits. No legal stimulus makes a
counter error, so the line shows only that the bits stay 0 under these reads and
programs; it cannot show that a counter error sets them.
"""

from __future__ import annotations

from typing import Any

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, NextTimeStep, ReadOnly, RisingEdge
from env.sep_chk_log import SepChkLog
from env.sep_efuse_bank_watch import (
    PROGRAM_COMMANDS,
    SepEfuseBank,
    SepEfuseBankWatch,
    SepShimCmdMonitor,
    bank_diff,
    diff_is_exactly,
    diff_log,
    is_command_edge,
)
from env.sep_efuse_plan import (
    CH_SIP,
    FIELD_NAMES,
    LOCK_SLOT_FIELD,
    MATCH_ADDR,
    PROGRAM_ADDR_ADDR,
    PROGRAM_CTRL_ADDR,
    READ_ADDR_ADDR,
    READ_CTRL_ADDR,
    SPARE_FIELDS,
    STATUS_ADDR,
    T_IF_STATUS,
    bit_address,
    field_n_words,
    field_word,
    plan,
    program_addr_word,
    program_ctrl_word,
    read_addr_word,
    read_ctrl_word,
    require_addr_readback,
    shadow_addr,
    zero_bits,
)
from env.sep_efuse_test_lib import (
    M32,
    SepEfuseFd,
    clocks_to_sense,
    rst_pulse,
    set_shadow_golden,
    shadow_word,
)
from env.sep_fabric_common import RESP_NAME, RESP_OKAY, RESP_SLVERR
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_ef_hold_pass,
    set_ef_hold_tag,
)
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import EFUSE_ERR_SLV_RDATA
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL

TEST = T_IF_STATUS

_IC = EFUSE_INTERFACE_CTRL
_ST = "EFUSE_INTERFACE_CTRL_STATUS"
_M_RE = _IC.field_mask(_ST, "efuse_req_error")
_M_PAE = _IC.field_mask(_ST, "efuse_program_addr_error")
_M_RAE = _IC.field_mask(_ST, "efuse_read_addr_error")
_M_CLR_RE = _IC.field_mask(_ST, "efuse_req_error_clear")
_M_CLR_PAE = _IC.field_mask(_ST, "efuse_program_addr_error_clear")
_M_CLR_RAE = _IC.field_mask(_ST, "efuse_read_addr_error_clear")
_M_RS = _IC.field_mask("EFUSE_READ_CTRL", "read_status")
_M_RD_BUSY = _IC.field_mask("EFUSE_READ_CTRL", "read_busy")
_M_RD_DONE = _IC.field_mask("EFUSE_READ_CTRL", "read_done")
_M_PG_BUSY = _IC.field_mask("EFUSE_PROGRAM_CTRL", "program_busy")
_M_PG_DONE = _IC.field_mask("EFUSE_PROGRAM_CTRL", "program_done")
_M_PG_STATUS = _IC.field_mask("EFUSE_PROGRAM_CTRL", "program_status")
# Software-owned (sw=rw, hw=r) fields of each control register: they read back as written.
_M_LANDED = {
    "EFUSE_PROGRAM_CTRL": _IC.field_mask("EFUSE_PROGRAM_CTRL", "efuse_data")
    | _IC.field_mask("EFUSE_PROGRAM_CTRL", "program_enable"),
    "EFUSE_READ_CTRL": _IC.field_mask("EFUSE_READ_CTRL", "read_enable"),
    "EFUSE_PROGRAM_ADDR": _IC.mask32("EFUSE_PROGRAM_ADDR"),
    "EFUSE_READ_ADDR": _IC.mask32("EFUSE_READ_ADDR"),
}
# Token-block register of CTRL-IF-PRESENSE-TOKEN-PATH.
_TOKEN_PATH_ADDR = MATCH_ADDR[CH_SIP]
_BIT_8191 = 8191  # last bit of the 8192-bit OTP (256 words of 32 bits)

# Test parameters (the contract leaves them to the test).
_W_MULT = 2  # W = _W_MULT x sense time
_SENSE_BOUND_MULT = 4  # bound of a sense wait, in sense times
_FIRST_SENSE_BOUND = 20_000
_BOTH_WAIT = 2048  # clocks after the both-enables go (over the 1024-clock sampler window)
_CLEAR_SETTLE = 16  # clocks after a status clear write before the next write
_RST_HOLD = 20
_FCOV_SETTLE = 4  # clocks after the sense-done rise before the post-sense JTAG read
_PASS_HOLD = 2  # clocks the step tag stays on the pass label
# efuse_debug_bus_o: {3'b0, write counter err, write FSM, 3'b0, read counter err, read FSM}.
_DBG_WR_ERR = 1 << 12
_DBG_RD_ERR = 1 << 4
_DBG_OTHER = 0xE0E0
# The in-range program after the out-of-range ones draws its bit from a separate
# stream, so the plan draws keep their seed mapping.
_OOR_TWIN_SALT = 0x4F4F_5254
# The clear order of the clear-isolation step draws from its own stream too.
_CLEAR_ISO_SALT = 0x434C_5249


def _b(v: int, m: int) -> int:
    return int(bool(v & m))


@pyuvm.test()
class sep_efuse_interface_status_rand_test(sep_base_test):
    """Interface status per refusal case, accepted twins, empty program, pre-sense program."""

    required_evidence = (
        "CHK-IF-STATUS",
        "CHK-IF-CMD",
        "CHK-IF-OOB-CMD",
        "CHK-IF-CTRL",
        "CHK-IF-PRESENSE-LC-DENY",
        "CHK-IF-PRESENSE-JTAG-LC-DENY",
        "CHK-IF-READ-LIFE",
        "CHK-IF-RESET-FLAGS",
        "CHK-IF-CLEAR-ISO",
        "CHK-IF-REFUSED-DONE",
    )

    # -- grading and the owner window ----------------------------------------

    def _grade(self, name: str, cond: bool, **fields: Any) -> bool:
        """Grade one check; a FAIL closes the owner window first, for the rest of the run."""
        cond = bool(cond)
        if not cond:
            close_graded_window(self.logger)
            self._fcov_dead = True
        return self.chk.ok(name, cond, **fields)

    def _ctrl(self, name: str, cond: bool, **fields: Any) -> bool:
        """Log one control; a missing control closes the owner window like a FAIL."""
        cond = bool(cond)
        if not cond:
            close_graded_window(self.logger)
            self._fcov_dead = True
        return self.chk.ctrl(name, cond, **fields)

    def _open_window(self) -> None:
        """Open the owner window, unless a check or control of this run has failed."""
        if self._fcov_dead:
            self.logger.info("FCOV-GATE stays closed after a FAIL")
            return
        open_graded_window(TEST, self.logger)

    def _step(self) -> int:
        """Start a graded step: every later sample carries a new hold tag."""
        self._tag += 1
        set_ef_hold_tag(self._tag, self.logger)
        return self._tag

    async def _pass(self, tag: int, ok: bool) -> None:
        """End step ``tag``; its held samples sample only when ``ok`` and no FAIL so far."""
        set_ef_hold_tag(0, self.logger)
        if not ok or self._fcov_dead:
            return
        set_ef_hold_pass(tag, self.logger)
        await ClockCycles(cocotb.top.clk_i, _PASS_HOLD)
        set_ef_hold_pass(0, self.logger)

    # -- frontdoor ----------------------------------------------------------

    async def _rd(self, addr: int) -> int:
        return await self.fd.rd(addr)

    async def _wr(self, addr: int, data: int) -> None:
        await self.fd.wr(addr, data)

    async def _flags(self) -> dict[str, int]:
        """Status, read-control and program-control bits after a case."""
        st = await self._rd(STATUS_ADDR)
        rc = await self._rd(READ_CTRL_ADDR)
        pg = await self._rd(PROGRAM_CTRL_ADDR)
        return {
            "rs": _b(rc, _M_RS),
            "rae": _b(st, _M_RAE),
            "pae": _b(st, _M_PAE),
            "re": _b(st, _M_RE),
            "rd_busy": _b(rc, _M_RD_BUSY),
            "rd_done": _b(rc, _M_RD_DONE),
            "pg_busy": _b(pg, _M_PG_BUSY),
            "pg_done": _b(pg, _M_PG_DONE),
            "pg_status": _b(pg, _M_PG_STATUS),
        }

    @staticmethod
    def _s4(f: dict[str, int]) -> str:
        """{read_status, efuse_read_addr_error, efuse_program_addr_error, efuse_req_error}."""
        return f"0b{f['rs']}{f['rae']}{f['pae']}{f['re']}"

    @staticmethod
    def _idle(f: dict[str, int]) -> bool:
        return f["rd_busy"] == 0 and f["pg_busy"] == 0

    def _addr_seen(self, reg: str, wrote: int, got: int) -> None:
        """CTRL-EFUSE-ADDR-RB: the address register holds the address of the next go."""
        self._ctrl(
            "EFUSE-ADDR-RB",
            got == wrote,
            reg=reg,
            wrote=f"0x{wrote:08x}",
            readback=f"0x{got:08x}",
        )

    async def _set_program_addr(self, bit_addr: int) -> None:
        """Write EFUSE_PROGRAM_ADDR and require the readback to equal it before a go."""
        addr = program_addr_word(bit_addr)
        await self._wr(PROGRAM_ADDR_ADDR, addr)
        got = await require_addr_readback(self._rd, PROGRAM_ADDR_ADDR, addr)
        self._addr_seen("EFUSE_PROGRAM_ADDR", addr, got)

    async def _set_read_addr(self, bit_addr: int) -> None:
        """Write EFUSE_READ_ADDR and require the readback to equal it before a go."""
        addr = read_addr_word(bit_addr)
        await self._wr(READ_ADDR_ADDR, addr)
        got = await require_addr_readback(self._rd, READ_ADDR_ADDR, addr)
        self._addr_seen("EFUSE_READ_ADDR", addr, got)

    async def _run_program(
        self, bit_addr: int, *, data: int = 1, enable: int = 1
    ) -> dict[str, int]:
        await self._set_program_addr(bit_addr)
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=data, enable=enable))
        await ClockCycles(cocotb.top.clk_i, self.w)
        return await self._flags()

    async def _run_read(self, bit_addr: int, *, enable: int = 1) -> dict[str, int]:
        await self._set_read_addr(bit_addr)
        await self._wr(READ_CTRL_ADDR, read_ctrl_word(enable=enable))
        await ClockCycles(cocotb.top.clk_i, self.w)
        return await self._flags()

    async def _clear(self, mask: int) -> dict[str, int]:
        await self._wr(STATUS_ADDR, mask)
        await ClockCycles(cocotb.top.clk_i, _CLEAR_SETTLE)
        return await self._flags()

    def _landed(
        self, case: str, reg: str, wrote: int, got: int, *, seen: bool = True, **fields: Any
    ) -> bool:
        """CTRL-IF-GO-LANDED: the software-owned fields of a go read back as written.

        ``seen`` adds a condition the go must change; ``fields`` log its values.
        """
        m = _M_LANDED[reg]
        return self._ctrl(
            "IF-GO-LANDED",
            (got & m) == (wrote & m) and seen,
            case=case,
            reg=reg,
            wrote=f"0x{wrote & m:08x}",
            readback=f"0x{got & m:08x}",
            **fields,
        )

    async def _presense_unchanged(self, addr_word: int, go: int) -> tuple[bool, dict[str, str]]:
        """Post-sense frontdoor readback of the two registers a refused pre-sense JTAG go wrote.

        True when the software-owned fields of ``EFUSE_PROGRAM_ADDR`` and
        ``EFUSE_PROGRAM_CTRL`` read their RDL reset value and the written values
        differ from it there, so a write that landed fails.
        """
        ok = True
        fields: dict[str, str] = {}
        for reg, addr, wrote in (
            ("EFUSE_PROGRAM_ADDR", PROGRAM_ADDR_ADDR, addr_word),
            ("EFUSE_PROGRAM_CTRL", PROGRAM_CTRL_ADDR, go),
        ):
            m = _M_LANDED[reg]
            reset = _IC.reset32(reg) & m
            got = await self._rd(addr) & m
            ok = ok and got == reset and (wrote & m) != reset
            tag = "pa" if reg == "EFUSE_PROGRAM_ADDR" else "pc"
            fields[f"{tag}_wrote"] = f"0x{wrote & m:08x}"
            fields[f"{tag}_got"] = f"0x{got:08x}"
            fields[f"{tag}_reset"] = f"0x{reset:08x}"
        return ok, fields

    async def _token_path(self, case: str) -> bool:
        """CTRL-IF-PRESENSE-TOKEN-PATH: a pre-sense JTAG read of a token-block register is OKAY."""
        resp, data = await self.jtag_axil_op(write=False, addr=_TOKEN_PATH_ADDR)
        sense = self.rd(cocotb.top.sep_fuse_sense_done_o)
        return self._ctrl(
            "IF-PRESENSE-TOKEN-PATH",
            resp == RESP_OKAY and sense == 0,
            case=case,
            reg="RMA_SIP_TOKEN_MATCH",
            addr=f"0x{_TOKEN_PATH_ADDR:08x}",
            resp=RESP_NAME.get(resp, resp),
            data=f"0x{data & M32:08x}",
            sense_done_at_resp=sense,
        )

    def _sense_gate_obs(self, case: str) -> None:
        self.chk.info(
            "IF-PRESENSE-SENSE-GATE",
            case=case,
            note="before sense done the MAP-window sense gate and the command multiplexer "
            "are behind the lifecycle filter for JTAG and no initiator of this leaf reaches them",
            graded=0,
        )

    # -- reset and sense ----------------------------------------------------

    async def _rst_pulse(self) -> int:
        """Cold reset with no sense wait; returns the shim-monitor clock at the fall."""
        await RisingEdge(cocotb.top.clk_i)
        c_fall = self.cmds.clk
        await rst_pulse(self, hold=_RST_HOLD)
        return c_fall

    def _golden_from_bank(self) -> None:
        """Post-sense shadow golden of the base test: the bank as it stands now.

        Programs of earlier cases stay in the bank, and the pre-sense case does not
        say whether its held program runs after sense, so the next sense loads the
        current bank content.
        """
        set_shadow_golden(self, self.p.image, words=self.bank.read())

    async def _cold_reset(self) -> None:
        self._golden_from_bank()
        await self.pulse_rst_ni(max_sense_cycles=self.sense_bound)

    # -- case frame ---------------------------------------------------------

    async def _clean_ctrl(self) -> None:
        """Both control registers 0 and every error flag cleared."""
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        await self._wr(READ_CTRL_ADDR, 0)
        await self._wr(STATUS_ADDR, _M_CLR_RE | _M_CLR_PAE | _M_CLR_RAE)
        await ClockCycles(cocotb.top.clk_i, _CLEAR_SETTLE)

    async def _frame(self, case: str) -> tuple[int, ...]:
        """Procedure step 4: clean flags, one accepted read, bank snapshot."""
        close_graded_window(self.logger)
        await self._clean_ctrl()
        addr = self.reads["frame"]["addr"]
        mark = self.cmds.mark()
        f = await self._run_read(addr)
        n_reads = len(self.cmds.reads_since(mark, address=addr))
        clean = self._s4(f) == "0b0000" and f["rd_done"] == 1 and self._idle(f) and n_reads == 1
        self._grade(
            "IF-CTRL",
            clean,
            case=f"frame.{case}",
            read_cmds=n_reads,
            flags=self._s4(f),
            landed="na",
            read_done=f["rd_done"],
            busy=f"{f['rd_busy']}{f['pg_busy']}",
        )
        snap = self.bank.read()
        self._open_window()
        return snap

    def _twin_program(self, case: str, f: dict[str, int], diff: list, addr: int) -> bool:
        landed = diff_is_exactly(diff, addr)
        ok = (
            f["pg_done"] == 1
            and self._idle(f)
            and self._s4(f) == "0b0000"
            and f["pg_status"] == 0
            and landed
        )
        self._grade(
            "IF-CTRL",
            ok,
            case=case,
            accepted=1,
            flags=self._s4(f),
            landed=int(landed),
            read_done="na",
            bit_addr=addr,
            pg_done=f["pg_done"],
            pg_status=f["pg_status"],
            diff=diff_log(diff),
        )
        return ok

    def _twin_read(self, case: str, f: dict[str, int], addr: int, read_cmds: int) -> bool:
        """Accepted read: one READ at ``addr`` on the shim tap, read_done=1, idle, flags 0.

        read_done stays 1 from the frame read, so the shim command count is the
        evidence that this go made a new read.
        """
        ok = read_cmds == 1 and f["rd_done"] == 1 and self._idle(f) and self._s4(f) == "0b0000"
        self._grade(
            "IF-CTRL",
            ok,
            case=case,
            accepted=1,
            flags=self._s4(f),
            landed="na",
            read_done=f["rd_done"],
            read_cmds=read_cmds,
            bit_addr=addr,
        )
        return ok

    async def _accepted_read(self, case: str, bit_addr: int) -> tuple[int, bool]:
        """Run an enabled read and grade it as the accepted twin; returns (READ count, pass).

        The read also gets the per-clock busy/done grade (``CHK-IF-READ-LIFE``).
        """
        mark = self.cmds.mark()
        st: dict[str, Any] = {"on": True, "samples": []}
        task = cocotb.start_soon(self._read_life_watch(st))
        f = await self._run_read(bit_addr)
        st["on"] = False
        await task
        n = len(self.cmds.reads_since(mark, address=bit_addr))
        ok_twin = self._twin_read(case, f, bit_addr, n)
        ok_life = self._read_life(case, bit_addr, st["samples"])
        return n, ok_twin and ok_life

    async def _read_life_watch(self, st: dict[str, Any]) -> None:
        """Sample read busy, read done and the shim response valid on every ``clk_i``."""
        dut = cocotb.top
        while st["on"]:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            st["samples"].append(
                (
                    self.rd(dut.efuse_read_busy_o),
                    self.rd(dut.efuse_read_done_o),
                    self.rd(dut.efuse_shim_resp_valid_o),
                )
            )
        await NextTimeStep()

    def _read_life(self, case: str, addr: int, samples: list[tuple[int, int, int]]) -> bool:
        """CHK-IF-READ-LIFE: one busy run that holds the one shim response, done 0 strictly
        inside it (at least one clock), done 1 on the clock after it."""
        runs: list[tuple[int, int]] = []
        for i, (busy, _done, _resp) in enumerate(samples):
            if busy and (i == 0 or not samples[i - 1][0]):
                runs.append((i, i))
            elif busy:
                runs[-1] = (runs[-1][0], i)
        busy_clocks = sum(b for b, _d, _r in samples)
        # Strobes may come on consecutive clocks, so each clock with valid 1 is a response.
        resps = [i for i, s in enumerate(samples) if s[2]]
        inside_clocks = 0
        resp_in_busy = 0
        done_inside: Any = "na"
        done_after: Any = "none"
        first: Any = "na"
        last: Any = "na"
        if runs:
            s, e = runs[0]
            inside = samples[s + 1 : e]
            inside_clocks = len(inside)
            done_inside = sum(d for _b, d, _r in inside)
            resp_in_busy = sum(s <= i <= e for i in resps)
            if e + 1 < len(samples):
                done_after = samples[e + 1][1]
            first, last = samples[s][1], samples[e][1]
        ok = self._grade(
            "IF-READ-LIFE",
            len(runs) == 1
            and len(resps) == 1
            and resp_in_busy == 1
            and inside_clocks >= 1
            and done_inside == 0
            and done_after == 1,
            case=case,
            bit_addr=addr,
            clocks=len(samples),
            busy_clocks=busy_clocks,
            busy_runs=len(runs),
            resps=len(resps),
            resp_in_busy=resp_in_busy,
            inside_clocks=inside_clocks,
            done_inside=done_inside,
            done_after_run=done_after,
        )
        self.chk.info(
            "IF-READ-DONE-CLEAR",
            case=case,
            bit_addr=addr,
            done_first_busy=first,
            done_last_busy=last,
            overlap_clocks=sum(1 for b, d, _r in samples if b and d),
            busy_clocks=busy_clocks,
            graded=0,
        )
        return ok

    async def _pre_go_done(self, case: str, addr: int) -> dict[str, int]:
        """Cold reset after the case frame; CTRL-IF-PRE-GO-DONE on the reset values.

        ``program_done``, ``program_status``, ``read_done`` and ``read_status`` reset to
        0 (``efuse_interface_ctrl.rdl``), so a done or status of 1 after the next go is
        that go's own.
        """
        await self._cold_reset()
        f = await self._flags()
        self._ctrl(
            "IF-PRE-GO-DONE",
            f["pg_done"] == 0
            and f["pg_status"] == 0
            and f["rd_done"] == 0
            and self._s4(f) == "0b0000"
            and self._idle(f),
            case=case,
            addr=addr,
            pg_done=f["pg_done"],
            pg_status=f["pg_status"],
            rd_done=f["rd_done"],
            flags=self._s4(f),
            busy=f"{f['rd_busy']}{f['pg_busy']}",
        )
        return f

    def _status(
        self,
        case: str,
        addr: int,
        f: dict[str, int],
        exp: str,
        cleared: Any,
        ok_clear: bool,
        *,
        extra_ok: bool = True,
        **extra: Any,
    ) -> bool:
        """CHK-IF-STATUS; ``extra_ok`` and ``extra`` add case-specific terms and fields."""
        return self._grade(
            "IF-STATUS",
            self._s4(f) == exp and self._idle(f) and ok_clear and extra_ok,
            case=case,
            addr=addr,
            status=self._s4(f),
            exp=exp,
            cleared=cleared,
            busy=f"{f['rd_busy']}{f['pg_busy']}",
            **extra,
        )

    def _refused_done(
        self,
        case: str,
        addr: int,
        f: dict[str, int],
        pre: dict[str, int],
        kind: str,
        *,
        extra_ok: bool = True,
        **extra: Any,
    ) -> bool:
        """CHK-IF-REFUSED-DONE: a refused ``kind`` go ends with done 1, status 1, idle."""
        done, status = ("pg_done", "pg_status") if kind == "program" else ("rd_done", "rs")
        return self._grade(
            "IF-REFUSED-DONE",
            f[done] == 1 and f[status] == 1 and self._idle(f) and extra_ok,
            case=case,
            kind=kind,
            addr=addr,
            before=f"{pre[done]}{pre[status]}",
            done=f[done],
            status=f[status],
            busy=f"{f['rd_busy']}{f['pg_busy']}",
            **extra,
        )

    async def _refused_again(
        self, case: str, bit: int, twin: dict[str, int], kind: str, **go: int
    ) -> bool:
        """Repeat a refused ``kind`` go after its accepted twin left done 1 and status 0.

        CTRL-IF-GO-LANDED reads the registers of a repeated program back.
        """
        program = kind == "program"
        snap = self.bank.read()
        mark = self.cmds.mark()
        f = await (self._run_program if program else self._run_read)(bit, **go)
        diff = self.bank.diff_since(snap)
        n_cmds = len((self.cmds.programs_since if program else self.cmds.reads_since)(mark))
        landed = True
        if program:
            for reg, addr, wrote in (
                ("EFUSE_PROGRAM_CTRL", PROGRAM_CTRL_ADDR, program_ctrl_word(**{"data": 1, **go})),
                ("EFUSE_PROGRAM_ADDR", PROGRAM_ADDR_ADDR, program_addr_word(bit)),
            ):
                got = await self._rd(addr)
                landed = self._landed(f"{case}.after_done", reg, wrote, got) and landed
        ok = self._refused_done(
            f"{case}.after_done",
            bit,
            f,
            twin,
            kind,
            extra_ok=n_cmds == 0 and (program or not diff),
            **{f"{kind}_cmds": n_cmds},
            otp_diff="none" if not diff else diff_log(diff),
        )
        return ok and landed

    # -- cases --------------------------------------------------------------

    async def _case_presense(self) -> None:
        """Program go before sense done, then the post-sense twin."""
        dut = cocotb.top
        bit = self.progs["pre_sense"]["addr"]
        self._golden_from_bank()
        self._open_window()
        tag = self._step()
        await RisingEdge(dut.clk_i)
        dut.rst_ni.value = 0
        await ClockCycles(dut.clk_i, _RST_HOLD)
        task, win = self._start_presense_monitor(self.bank.read())
        dut.rst_ni.value = 1
        # First accesses after the release: the address, then one write with enable,
        # data 1 and go. The core is held in reset until sensing completes, so they run
        # on the OTP JTAG port, the master that exists then.
        addr_word = program_addr_word(bit)
        a_resp, _ = await self.jtag_axil_op(write=True, addr=PROGRAM_ADDR_ADDR, wdata=addr_word)
        go = program_ctrl_word(data=1)
        go_resp, _ = await self.jtag_axil_op(write=True, addr=PROGRAM_CTRL_ADDR, wdata=go)
        sense_at_go = self.rd(dut.sep_fuse_sense_done_o)
        t_go = win["n"]
        token_ok = await self._token_path("pre_sense")
        await task
        t_sense = win["t_sense"]
        await ClockCycles(dut.clk_i, self.w)
        unchanged, rb = await self._presense_unchanged(addr_word, go)
        self._sense_gate_obs("pre_sense")
        f = await self._flags()
        self.chk.info(
            "IF-STATUS-FLAGS",
            case="pre_sense",
            addr=bit,
            go_resp=RESP_NAME.get(go_resp, go_resp),
            chk="CHK-IF-PRESENSE-LC-DENY",
            status=self._s4(f),
            pg_done=f["pg_done"],
            pg_busy=f["pg_busy"],
            graded=0,
        )
        # Cold reset again so that no held request carries over; then the twin.
        await self._cold_reset()
        twin = self.progs["pre_sense_twin"]["addr"]
        snap = self.bank.read()
        watch = SepEfuseBankWatch(dut).start(reference=snap)
        m_cmd = self.cmds.mark()
        await self._set_program_addr(twin)
        m0 = watch.mark()
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        m1 = watch.mark()
        await ClockCycles(dut.clk_i, self.w)
        f2 = await self._flags()
        first = watch.first_change_since(m0)
        await watch.stop()
        t_land = None if first is None else first[0] - m1.clk
        diff = self.bank.diff_since(snap)
        ctl_cmd = len(self.cmds.programs_since(m_cmd, address=twin))
        twin_ok = self._twin_program("pre_sense_twin", f2, diff, twin)
        pre_diff = win["changed"]
        ok = self._grade(
            "IF-PRESENSE-LC-DENY",
            t_sense is not None
            and a_resp == RESP_SLVERR
            and go_resp == RESP_SLVERR
            and sense_at_go == 0
            and not pre_diff
            and not win["progs"]
            and unchanged
            and twin_ok
            and ctl_cmd == 1,
            addr_resp=RESP_NAME.get(a_resp, a_resp),
            go_resp=RESP_NAME.get(go_resp, go_resp),
            sense_done_at_go=sense_at_go,
            otp_diff_at_sense_done="none" if not pre_diff else diff_log(pre_diff[0][1]),
            ctl_diff=diff_log(diff),
            t_go=t_go,
            t_land="none" if t_land is None else t_land,
            t_sense="none" if t_sense is None else t_sense,
            prog_cmds_presense=len(win["progs"]),
            ctl_cmd=ctl_cmd,
            bit_addr=bit,
            **rb,
        )
        hook = t_land is not None and t_sense is not None and t_go + t_land < t_sense
        fields = {
            "check": "IF-PRESENSE-LC-DENY",
            "t_go": t_go,
            "t_land": t_land if t_land is not None else "none",
            "t_sense": t_sense if t_sense is not None else "none",
        }
        if hook:
            self._ctrl("HOOK", True, **fields)
        else:
            self._grade("HOOK", False, **fields)
        await self._pass(tag, ok and hook and token_ok)

    def _start_presense_monitor(self, ref: Any) -> tuple[Any, dict[str, Any]]:
        """Start the per-clock monitor of a pre-sense window; ``rst_ni`` is low.

        From the next clock (the caller releases ``rst_ni`` right after) to the
        first clock with ``sep_fuse_sense_done_o`` at 1, or ``sense_bound``
        clocks: ``n`` counts the clocks, ``changed`` holds the bank diffs against
        ``ref`` (first 8), ``progs`` every program command at
        ``efuse_shim_cmd_*_o``, and ``t_sense`` the clock of the rise (None
        when the bound expired).
        """
        dut = cocotb.top
        win: dict[str, Any] = {"n": 0, "changed": [], "progs": [], "t_sense": None}
        bound = self.sense_bound

        async def _window() -> None:
            prev = None
            while win["n"] < bound:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                win["n"] += 1
                words = self.bank.read()
                if words != ref and len(win["changed"]) < 8:
                    win["changed"].append((win["n"], bank_diff(ref, words)))
                valid = self.rd(dut.efuse_shim_cmd_valid_o)
                cur = (
                    (
                        1,
                        self.rd(dut.efuse_shim_cmd_command_o),
                        self.rd(dut.efuse_shim_cmd_address_o),
                        self.rd(dut.efuse_shim_cmd_len_o),
                    )
                    if valid
                    else (0, 0, 0, 0)
                )
                if is_command_edge(prev, cur) and cur[1] in PROGRAM_COMMANDS:
                    win["progs"].append((win["n"], cur[2]))
                prev = cur
                if self.rd(dut.sep_fuse_sense_done_o, allow_unknown=True):
                    win["t_sense"] = win["n"]
                    return

        return cocotb.start_soon(_window()), win

    # -- JTAG before sense done ----------------------------------------------

    def _jtag_draws(self) -> None:
        """Draws of the JTAG pre-sense case, appended to the plan stream after ``plan()``.

        Three program bits, pairwise different and 0 in the staged image, in spare
        fields that no lock slot of this image burns and that no other case
        programs (the out-of-range twin field included): the bit of the graded leg,
        the bit of the window leg and the bit of the program twin. When the locks and the
        other cases leave no such field, the three bits come from the spare fields without
        a lock, at bits that no other case programs or reads.

        One shadow word whose staged value is not 0, in a field that is not read-locked, not
        write-locked, not ``LC_STATE`` and that no case programs, so the shadow holds the
        staged word at every sense.
        """
        p = self.p
        d = p.draw
        n0 = len(p.draws)
        locked = {
            LOCK_SLOT_FIELD[p.leg["write_lock_slot"]],
            LOCK_SLOT_FIELD[p.leg["read_lock_slot"]],
        }
        used = {r["field"] for r in self.progs.values()} | {self.oor_twin["field"]}
        free = [f for f in SPARE_FIELDS if f not in locked and f not in used]
        bits = [(f, w, b) for f in free for (w, b) in zero_bits(p.image, f)]
        if len(bits) < 3:
            # The locks and the other cases took every spare field. A program changes only its
            # own bit, so a bit that no other case uses is as good as a free field.
            taken = {r["addr"] for r in (*self.progs.values(), *self.reads.values())}
            taken.add(self.oor_twin["addr"])
            bits = [
                (f, w, b)
                for f in SPARE_FIELDS
                if f not in locked
                for (w, b) in zero_bits(p.image, f)
                if bit_address(f, w, b) not in taken
            ]
        picks = d.sample("jtag_presense.program_bits", bits, 3)
        self.jtag_bits = {
            role: bit_address(f, w, b)
            for role, (f, w, b) in zip(("graded", "window", "twin"), picks)
        }
        busy = locked | used | {f for f, _w, _b in picks} | {"LC_STATE"}
        cands = [
            (f, w)
            for f in FIELD_NAMES
            if f not in busy
            for w in range(field_n_words(f))
            if p.image.words[field_word(f) + w] != 0
        ]
        f, w = d.choice("jtag_presense.read_word", cands)
        idx = field_word(f) + w
        self.jtag_rd = {
            "field": f,
            "word": w,
            "idx": idx,
            "addr": shadow_addr(f, w),
            "staged": int(p.image.words[idx]),
        }
        for k, v in list(p.draws.items())[n0:]:
            self.logger.info("INFO-DRAW seed=%d name=%s value=%s", self.seed, k, v)

    async def _jtag_program_twin(self) -> bool:
        """Post-sense JTAG program of the twin bit: the JTAG program path works.

        One JTAG write of ``EFUSE_PROGRAM_ADDR`` and one of ``EFUSE_PROGRAM_CTRL``
        (enable, data 1, go),
        a wait of W, then the frontdoor flags. The control passes on an OKAY
        write response, exactly one program command (at the twin address), a
        bank diff of exactly the twin bit, program done, both busy bits 0, no
        error flag and ``program_status`` 0. The owner window is closed.
        """
        dut = cocotb.top
        bit = self.jtag_bits["twin"]
        await self._clean_ctrl()
        snap = self.bank.read()
        mark = self.cmds.mark()
        a_resp, _ = await self.jtag_axil_op(
            write=True, addr=PROGRAM_ADDR_ADDR, wdata=program_addr_word(bit)
        )
        resp, _ = await self.jtag_axil_op(
            write=True, addr=PROGRAM_CTRL_ADDR, wdata=program_ctrl_word(data=1)
        )
        await ClockCycles(dut.clk_i, self.w)
        f = await self._flags()
        diff = self.bank.diff_since(snap)
        n_at = len(self.cmds.programs_since(mark, address=bit))
        n_all = len(self.cmds.programs_since(mark))
        landed = diff_is_exactly(diff, bit)
        ok = (
            resp == RESP_OKAY
            and a_resp == RESP_OKAY
            and n_at == 1
            and n_all == 1
            and landed
            and f["pg_done"] == 1
            and self._idle(f)
            and self._s4(f) == "0b0000"
            and f["pg_status"] == 0
        )
        return self._ctrl(
            "IF-PRESENSE-JTAG-TWIN",
            ok,
            bit_addr=bit,
            addr_resp=RESP_NAME.get(a_resp, a_resp),
            wr_resp=RESP_NAME.get(resp, resp),
            prog_cmds_at_bit=n_at,
            prog_cmds=n_all,
            landed=int(landed),
            diff=diff_log(diff),
            flags=self._s4(f),
            pg_done=f["pg_done"],
            pg_status=f["pg_status"],
            busy=f"{f['rd_busy']}{f['pg_busy']}",
        )

    async def _jtag_presense_leg(self, leg: str, prog_bit: int, twin_ok: bool) -> bool:
        """One JTAG leg: ``rst_ni`` pulse, JTAG map read and program go, sense-done rise.

        ``leg`` is ``graded`` (owner window closed) or ``window`` (owner window
        open from before the ``rst_ni`` fall to the grade of the leg; its samples
        are held and sample only when the grade passed). After the rise the same
        JTAG read runs again and the
        sensed shadow word is read; then a wait of W lets a held go finish before
        the next reset. Returns the CHK-IF-PRESENSE-JTAG-LC-DENY result.
        """
        dut = cocotb.top
        rd = self.jtag_rd
        staged = rd["staged"]
        self._golden_from_bank()
        tag = 0
        if leg == "window":
            self._open_window()
            tag = self._step()
        await RisingEdge(dut.clk_i)
        dut.rst_ni.value = 0
        await ClockCycles(dut.clk_i, _RST_HOLD)
        task, win = self._start_presense_monitor(self.bank.read())
        dut.rst_ni.value = 1
        r_resp, r_data = await self.jtag_axil_op(write=False, addr=rd["addr"])
        r_data &= M32
        t_rd = None if task.done() else win["n"]
        s_rd = self.rd(dut.sep_fuse_sense_done_o)
        addr_word = program_addr_word(prog_bit)
        a_resp, _ = await self.jtag_axil_op(write=True, addr=PROGRAM_ADDR_ADDR, wdata=addr_word)
        go = program_ctrl_word(data=1)
        w_resp, _ = await self.jtag_axil_op(write=True, addr=PROGRAM_CTRL_ADDR, wdata=go)
        t_wr = None if task.done() else win["n"]
        s_wr = self.rd(dut.sep_fuse_sense_done_o)
        token_ok = await self._token_path(f"pre_sense_jtag.{leg}")
        if not task.done():
            await task
        t_sense = win["t_sense"]
        await ClockCycles(dut.clk_i, _FCOV_SETTLE)
        p_resp, p_data = await self.jtag_axil_op(write=False, addr=rd["addr"])
        p_data &= M32
        probe = shadow_word(self, rd["idx"])
        await ClockCycles(dut.clk_i, self.w)
        unchanged, rb = await self._presense_unchanged(addr_word, go)
        self._sense_gate_obs(f"pre_sense_jtag.{leg}")
        pre_diff = win["changed"]
        refused = (
            r_resp == RESP_SLVERR
            and r_data == EFUSE_ERR_SLV_RDATA
            and a_resp == RESP_SLVERR
            and w_resp == RESP_SLVERR
        )
        pre_sense_ok = (
            t_sense is not None
            and s_rd == 0
            and s_wr == 0
            and refused
            and not pre_diff
            and not win["progs"]
            and unchanged
        )
        probes = p_resp == RESP_OKAY and p_data == staged and probe == staged and staged != 0
        ok = self._grade(
            "IF-PRESENSE-JTAG-LC-DENY",
            pre_sense_ok and probes and twin_ok,
            leg=leg,
            addr=f"0x{rd['addr']:08x}",
            staged=f"0x{staged:08x}",
            sense_done_at_rd=s_rd,
            sense_done_at_wr=s_wr,
            map_resp=RESP_NAME.get(r_resp, r_resp),
            map_data=f"0x{r_data:08x}",
            exp_map_data=f"0x{EFUSE_ERR_SLV_RDATA:08x}",
            addr_resp=RESP_NAME.get(a_resp, a_resp),
            prog_resp=RESP_NAME.get(w_resp, w_resp),
            prog_bit=prog_bit,
            prog_cmds_presense=len(win["progs"]),
            otp_diff_at_sense_done="none" if not pre_diff else diff_log(pre_diff[0][1]),
            t_rd="after_rise" if t_rd is None else t_rd,
            t_wr="after_rise" if t_wr is None else t_wr,
            t_sense="none" if t_sense is None else t_sense,
            post_map_resp=RESP_NAME.get(p_resp, p_resp),
            post_map_data=f"0x{p_data:08x}",
            post_probe=f"0x{probe:08x}",
            prog_twin=int(twin_ok),
            prog_twin_bit=self.jtag_bits["twin"],
            **rb,
        )
        hook = (
            t_rd is not None
            and t_wr is not None
            and t_sense is not None
            and t_rd < t_sense
            and t_wr < t_sense
        )
        fields = {
            "check": "IF-PRESENSE-JTAG-LC-DENY",
            "leg": leg,
            "t_rd": "after_rise" if t_rd is None else t_rd,
            "t_wr": "after_rise" if t_wr is None else t_wr,
            "t_sense": "none" if t_sense is None else t_sense,
        }
        if hook:
            self._ctrl("HOOK", True, **fields)
        else:
            self._grade("HOOK", False, **fields)
        if leg == "window":
            await self._pass(tag, ok and hook and token_ok)
            close_graded_window(self.logger)
        return ok and hook and token_ok

    async def _case_presense_jtag(self) -> None:
        """JTAG map read and JTAG program go before sense done, with their post-sense twins.

        The program twin and the graded leg run with the owner window closed. The
        window leg runs only when the graded leg passed, so the
        ``x_jtag_presense`` samples come from a run whose check already passed.
        A cold reset at the end drops a held go.
        """
        close_graded_window(self.logger)
        twin_ok = await self._jtag_program_twin()
        if await self._jtag_presense_leg("graded", self.jtag_bits["graded"], twin_ok):
            await self._jtag_presense_leg("window", self.jtag_bits["window"], twin_ok)
        else:
            self.chk.info("IF-PRESENSE-JTAG-WINDOW-SKIP", reason="graded_leg_failed")
        await self._cold_reset()

    async def _case_read_go_no_enable(self) -> None:
        """Read go with read_enable 0 sets read_status only, before and after its accepted twin."""
        bit = self.reads["read_go_no_enable"]["addr"]
        snap = await self._frame("read_go_no_enable")
        pre = await self._pre_go_done("read_go_no_enable", bit)
        tag = self._step()
        mark = self.cmds.mark()
        f = await self._run_read(bit, enable=0)
        n_reads = len(self.cmds.reads_since(mark))
        diff = self.bank.diff_since(snap)
        ok = self._status("read_go_no_enable", bit, f, "0b1000", "na", True)
        ok_done = self._refused_done(
            "read_go_no_enable",
            bit,
            f,
            pre,
            "read",
            extra_ok=n_reads == 0 and not diff,
            read_cmds=n_reads,
            otp_diff="none" if not diff else diff_log(diff),
        )
        ok = ok_done and ok
        await self._pass(tag, ok)
        tag = self._step()
        _n, ok = await self._accepted_read("read_go_no_enable", bit)
        if ok:
            twin = await self._flags()
            ok = await self._refused_again("read_go_no_enable", bit, twin, "read", enable=0)
        await self._pass(tag, ok)

    def _oob_cmd(self, case: str, addr: int, snap: Any, m_cmd: Any) -> bool:
        """An out-of-range command is not issued: no command past the guard, no bank change."""
        n = len(self.cmds.commands_since(m_cmd))
        diff = self.bank.diff_since(snap)
        return self._grade(
            "IF-OOB-CMD",
            n == 0 and not diff,
            case=case,
            addr=addr,
            post_guard_cmds=n,
            otp_diff="none" if not diff else diff_log(diff),
        )

    async def _case_oor_read(self) -> None:
        """Accepted read of bit 8191, then reads at the four out-of-range addresses."""
        await self._frame("oor_read")
        tag = self._step()
        _n, ok = await self._accepted_read("oor_read", _BIT_8191)
        await self._pass(tag, ok)
        for a in self.oor:
            snap = await self._frame("oor_read")
            pre = await self._pre_go_done("oor_read", a)
            tag = self._step()
            m_cmd = self.cmds.mark()
            f = await self._run_read(a)
            ok_cmd = self._oob_cmd("read_oob", a, snap, m_cmd)
            fc = await self._clear(_M_CLR_RAE)
            ok_clear = fc["rae"] == 0 and fc["pae"] == f["pae"] and fc["re"] == f["re"]
            ok = self._status(
                "oor_read",
                a,
                f,
                "0b1100",
                int(ok_clear),
                ok_clear,
                extra_ok=f["rd_done"] == 1,
                rd_done_before=pre["rd_done"],
                rd_done=f["rd_done"],
            )
            ok = ok and ok_cmd
            await self._pass(tag, ok)

    async def _case_oor_program(self) -> None:
        """Programs at the four out-of-range addresses."""
        for a in self.oor:
            snap = await self._frame("oor_program")
            pre = await self._pre_go_done("oor_program", a)
            tag = self._step()
            m_cmd = self.cmds.mark()
            f = await self._run_program(a)
            ok_cmd = self._oob_cmd("prog_oob", a, snap, m_cmd)
            fc = await self._clear(_M_CLR_PAE)
            ok_clear = fc["pae"] == 0 and fc["rae"] == f["rae"] and fc["re"] == f["re"]
            ok = self._status(
                "oor_program",
                a,
                f,
                "0b0010",
                int(ok_clear),
                ok_clear,
                extra_ok=f["pg_done"] == 1 and f["pg_status"] == 1,
                pg_before=f"{pre['pg_done']}{pre['pg_status']}",
                pg_done=f["pg_done"],
                pg_status=f["pg_status"],
            )
            ok = ok and ok_cmd
            await self._pass(tag, ok)
        twin = self.oor_twin["addr"]
        snap = await self._frame("oor_program")
        tag = self._step()
        pre_bit = (snap[twin >> 5] >> (twin & 31)) & 1
        f = await self._run_program(twin)
        diff = self.bank.diff_since(snap)
        self.chk.info(
            "IF-OOR-PROG-TWIN",
            field=self.oor_twin["field"],
            addr=twin,
            pre_bit=pre_bit,
            chk="CHK-IF-CTRL",
            status=self._s4(f),
            pg_done=f["pg_done"],
            pg_status=f["pg_status"],
            otp_diff="none" if not diff else diff_log(diff),
        )
        ok = self._twin_program("oor_program", f, diff, twin)
        await self._pass(tag, ok and pre_bit == 0)

    async def _case_lock_program(self) -> None:
        """Program on the write-locked field, then the unlocked twin."""
        bit = self.lock_prog["addr"]
        snap = await self._frame("lock_program")
        pre = await self._pre_go_done("lock_program", bit)
        tag = self._step()
        pre_bit = (snap[bit >> 5] >> (bit & 31)) & 1
        f = await self._run_program(bit)
        ok_done = self._refused_done("lock_program", bit, f, pre, "program")
        diff = self.bank.diff_since(snap)
        ok_cmd = self._grade(
            "IF-CMD",
            pre_bit == 0 and not diff,
            case="prog_wlocked",
            addr=bit,
            pre_bit=pre_bit,
            otp_diff="none" if not diff else diff_log(diff),
        )
        fc = await self._clear(_M_CLR_RE)
        ok_clear = self._s4(fc) == "0b0000"
        ok = self._status("lock_program", bit, f, "0b0001", int(ok_clear), ok_clear)
        await self._pass(tag, ok and ok_cmd and ok_done)
        twin = self.progs["lock_twin"]["addr"]
        tag = self._step()
        snap = self.bank.read()
        f = await self._run_program(twin)
        ok = self._twin_program("lock_program", f, self.bank.diff_since(snap), twin)
        await self._pass(tag, ok)
        await self._enable_clear_order()

    async def _enable_clear_order(self) -> None:
        """A read held by ``program_enable``, then ``program_enable`` cleared first.

        Logged, not graded: the READ commands at the shim tap while the read is
        held and after ``program_enable`` drops with ``read_enable`` still set.
        """
        await self._clean_ctrl()
        bit = self.reads["frame"]["addr"]
        mark = self.cmds.mark()
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=0, enable=1, go=0))
        await self._set_read_addr(bit)
        await self._wr(READ_CTRL_ADDR, read_ctrl_word(enable=1))
        await ClockCycles(cocotb.top.clk_i, self.w)
        held = len(self.cmds.reads_since(mark, address=bit))
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        await ClockCycles(cocotb.top.clk_i, self.w)
        total = len(self.cmds.reads_since(mark, address=bit))
        f = await self._flags()
        await self._wr(READ_CTRL_ADDR, 0)
        self.chk.info(
            "IF-ENABLE-CLEAR-ORDER",
            first="program_enable",
            second="read_enable",
            addr=bit,
            read_cmds_held=held,
            read_cmds_after_clear=total - held,
            read_done=f["rd_done"],
            status=self._s4(f),
            busy=f"{f['rd_busy']}{f['pg_busy']}",
            graded=0,
        )

    async def _case_lock_read(self) -> None:
        """Read on the read-locked field, then the unlocked twin."""
        bit = self.lock_read["addr"]
        snap = await self._frame("lock_read")
        pre = await self._pre_go_done("lock_read", bit)
        tag = self._step()
        mark = self.cmds.mark()
        f = await self._run_read(bit)
        n_reads = len(self.cmds.reads_since(mark))
        diff = self.bank.diff_since(snap)
        ok_done = self._refused_done(
            "lock_read",
            bit,
            f,
            pre,
            "read",
            extra_ok=not diff,
            otp_diff="none" if not diff else diff_log(diff),
        )
        # The clear of efuse_req_error must keep read_status.
        fc = await self._clear(_M_CLR_RE)
        ok_clear = fc["re"] == 0 and fc["rs"] == f["rs"] and fc["rae"] == 0 and fc["pae"] == 0
        ok_st = self._status(
            "lock_read",
            bit,
            f,
            "0b1001",
            int(ok_clear),
            ok_clear,
            status_after_clear=self._s4(fc),
        )
        twin = self.reads["lock_read_twin"]["addr"]
        ctl, ok_twin = await self._accepted_read("lock_read", twin)
        ok_cmd = self._grade(
            "IF-CMD",
            n_reads == 0 and ctl == 1,
            case="read_rlocked",
            read_cmds=n_reads,
            ctl_twin_cmd=ctl,
            addr=bit,
            twin_addr=twin,
        )
        await self._pass(tag, ok_st and ok_twin and ok_cmd and ok_done)

    async def _case_both_enables(self) -> None:
        """Read go with program_enable set; no read command until the cold reset."""
        dut = cocotb.top
        bit = self.reads["both_enables"]["addr"]
        await self._frame("both_enables")
        tag = self._step()
        mark = self.cmds.mark()
        pg_go = program_ctrl_word(data=0, enable=1, go=0)
        rd_go = read_ctrl_word(enable=1)
        await self._wr(PROGRAM_CTRL_ADDR, pg_go)
        await self._set_read_addr(bit)
        rc_pre = await self._rd(READ_CTRL_ADDR)
        await self._wr(READ_CTRL_ADDR, rd_go)
        await ClockCycles(dut.clk_i, _BOTH_WAIT)
        st = await self._rd(STATUS_ADDR)
        rc = await self._rd(READ_CTRL_ADDR)
        pg = await self._rd(PROGRAM_CTRL_ADDR)
        pre_ds = f"0b{_b(rc_pre, _M_RD_DONE)}{_b(rc_pre, _M_RS)}"
        post_ds = f"0b{_b(rc, _M_RD_DONE)}{_b(rc, _M_RS)}"
        landed = self._landed(
            "both_enables",
            "EFUSE_READ_CTRL",
            rd_go,
            rc,
            seen=pre_ds == "0b10" and post_ds != "0b10",
            done_status_before=pre_ds,
            done_status_after=post_ds,
        )
        landed = self._landed("both_enables", "EFUSE_PROGRAM_CTRL", pg_go, pg) and landed
        self.chk.info(
            "IF-STATUS-FLAGS",
            case="both_enables",
            addr=bit,
            status=f"0x{st:08x}",
            read_ctrl=f"0x{rc:08x}",
            graded=0,
        )
        # The contract does not order the two enable-clear writes. read_enable goes
        # first, so that dropping program_enable cannot hand the held read to the bank
        # before the reset.
        await self._wr(READ_CTRL_ADDR, 0)
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        self._golden_from_bank()
        c_fall = await self._rst_pulse()
        n = await clocks_to_sense(self, self.sense_bound, started=True)
        await ClockCycles(dut.clk_i, 20)
        if n is None:
            raise AssertionError(f"sense did not complete within {self.sense_bound} clocks")
        self._check_efuse_shadow_after_sense()
        # "a read issued while program_enable is set does not reach the bank"
        # (hw/ip/efuse/doc/architecture.adoc, Command-path ownership).
        n_reads = len([c for c in self.cmds.reads_since(mark) if c.clk <= c_fall + 1])
        await self._frame("both_enables")
        ctl, ok_twin = await self._accepted_read("both_enables", bit)
        ok = self._grade(
            "IF-CMD",
            n_reads == 0 and ctl == 1,
            case="both_enables",
            read_cmds=n_reads,
            ctl_twin_cmd=ctl,
            addr=bit,
        )
        await self._pass(tag, ok and ok_twin and landed)

    async def _case_data0(self) -> None:
        """Program with data 0 changes no bank bit; then the data-1 twin."""
        bit = self.progs["data0"]["addr"]
        snap = await self._frame("data0")
        pre = await self._pre_go_done("data0", bit)
        tag = self._step()
        go = program_ctrl_word(data=0)
        f = await self._run_program(bit, data=0)
        landed = self._landed("data0", "EFUSE_PROGRAM_CTRL", go, await self._rd(PROGRAM_CTRL_ADDR))
        landed = landed and self._landed(
            "data0", "EFUSE_PROGRAM_ADDR", program_addr_word(bit), await self._rd(PROGRAM_ADDR_ADDR)
        )
        diff = self.bank.diff_since(snap)
        ok_done = self._refused_done("data0", bit, f, pre, "program")
        ok_st = self._status("data0", bit, f, "0b0000", "na", True)
        ok = self._grade(
            "IF-CMD",
            not diff and self._idle(f),
            case="prog_data0",
            otp_diff="none" if not diff else diff_log(diff),
            addr=bit,
            busy=f"{f['rd_busy']}{f['pg_busy']}",
        )
        await self._pass(tag, ok and ok_st and landed and ok_done)
        tag = self._step()
        snap = self.bank.read()
        f = await self._run_program(bit, data=1)
        ok = self._twin_program("data0", f, self.bank.diff_since(snap), bit)
        if ok:
            ok = await self._refused_again("data0", bit, f, "program", data=0)
        await self._pass(tag, ok)

    async def _case_prog_go_no_enable(self) -> None:
        """Program go with ``program_enable`` 0 sends no command; then the enabled twin.

        The case frame clears ``efuse_req_error`` before the go, so the enable the go
        carries is the only thing that differs from its twin.
        """
        bit = self.progs["prog_go_no_enable"]["addr"]
        snap = await self._frame("prog_go_no_enable")
        pre = await self._pre_go_done("prog_go_no_enable", bit)
        tag = self._step()
        go = program_ctrl_word(data=1, enable=0)
        mark = self.cmds.mark()
        f = await self._run_program(bit, enable=0)
        landed = self._landed(
            "prog_go_no_enable", "EFUSE_PROGRAM_CTRL", go, await self._rd(PROGRAM_CTRL_ADDR)
        )
        diff = self.bank.diff_since(snap)
        n_prog = len(self.cmds.programs_since(mark))
        ok_done = self._refused_done("prog_go_no_enable", bit, f, pre, "program")
        ok_st = self._status("prog_go_no_enable", bit, f, "0b0000", "na", True)
        ok = self._grade(
            "IF-CMD",
            n_prog == 0 and not diff and f["pg_busy"] == 0,
            case="prog_go_no_enable",
            program_cmds=n_prog,
            otp_diff="none" if not diff else diff_log(diff),
            addr=bit,
            pg_busy=f["pg_busy"],
        )
        await self._pass(tag, ok and ok_st and landed and ok_done)
        tag = self._step()
        snap = self.bank.read()
        f = await self._run_program(bit)
        ok = self._twin_program("prog_go_no_enable", f, self.bank.diff_since(snap), bit)
        if ok:
            ok = await self._refused_again("prog_go_no_enable", bit, f, "program", enable=0)
        await self._pass(tag, ok)

    async def _status_clear_isolation(self) -> None:
        """CHK-IF-STATUS ``case=clear_isolation``: from all three flags set, each clear
        bit in turn clears its own flag and leaves the flags still set at 1."""
        f = await self._raise_three_flags()
        armed = f["re"] == 1 and f["pae"] == 1 and f["rae"] == 1 and f["idle"] == 1
        c1 = await self._clear(_M_CLR_RAE)
        c2 = await self._clear(_M_CLR_PAE)
        c3 = await self._clear(_M_CLR_RE)
        self._grade(
            "IF-STATUS",
            armed
            and (c1["rae"], c1["pae"], c1["re"]) == (0, 1, 1)
            and (c2["rae"], c2["pae"], c2["re"]) == (0, 0, 1)
            and (c3["rae"], c3["pae"], c3["re"]) == (0, 0, 0),
            case="clear_isolation",
            set=self._s4(f),
            idle=f["idle"],
            after_rae_clear=self._s4(c1),
            after_pae_clear=self._s4(c2),
            after_re_clear=self._s4(c3),
            exp="0bx111,0bx011,0bx001,0bx000",
        )

    async def _reset_flags(self) -> None:
        """The three error flags set, a cold reset with no clear write, then a program.

        The owner window stays closed: the step adds no ``cp_case`` sample.
        """
        dut = cocotb.top
        close_graded_window(self.logger)
        await self._status_clear_isolation()
        before = await self._set_three_flags("IF-RESET-FLAGS-SET")
        await self._cold_reset()
        sense = self.rd(dut.sep_fuse_sense_done_o)
        after = await self._flags()
        self._grade(
            "IF-RESET-FLAGS",
            after["re"] == 0 and after["pae"] == 0 and after["rae"] == 0 and sense == 1,
            status_before=self._s4(before),
            status_after=self._s4(after),
            sense_done=sense,
        )
        bit = self.progs["reset_flags"]["addr"]
        snap = self.bank.read()
        f = await self._run_program(bit)
        self._twin_program("reset_flags", f, self.bank.diff_since(snap), bit)

    async def _raise_three_flags(self) -> dict[str, int]:
        """Set the three error flags with no clear write and return the flags.

        The out-of-range program and read run before the write-locked program,
        because ``efuse_req_error`` masks both enables. ``idle`` is 1 when both busy
        bits read 0 after each of the three requests.
        """
        await self._clean_ctrl()
        oob = self.oor[0]
        ends = [await self._run_program(oob)]
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        ends.append(await self._run_read(oob))
        await self._wr(READ_CTRL_ADDR, 0)
        ends.append(await self._run_program(self.lock_prog["addr"]))
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        return {**await self._flags(), "idle": int(all(self._idle(e) for e in ends))}

    async def _set_three_flags(self, ctrl: str) -> dict[str, int]:
        """Set the three error flags; ``ctrl`` requires all three at 1 and each request idle."""
        f = await self._raise_three_flags()
        self._ctrl(
            ctrl,
            f["re"] == 1 and f["pae"] == 1 and f["rae"] == 1 and f["idle"] == 1,
            oob_addr=self.oor[0],
            lock_addr=self.lock_prog["addr"],
            status_before=self._s4(f),
            idle=f["idle"],
        )
        return f

    async def _clear_isolation(self) -> None:
        """Each clear bit, in a drawn order, with both other error flags set.

        Each write-one clear bit clears only its own flag (``efuse_interface_ctrl.rdl``:
        each flag clears by its own clear bit). The three flags are set before every
        clear: the cleared flag reads 0 and both other flags read 1.
        ``read_status`` is logged and not graded.
        """
        close_graded_window(self.logger)
        order = ["re", "pae", "rae"]
        SepSeededRng(self.seed ^ _CLEAR_ISO_SALT).shuffle(order)
        self.logger.info("INFO-DRAW seed=%d clear_iso_order=%s", self.seed, ",".join(order))
        masks = {"re": _M_CLR_RE, "pae": _M_CLR_PAE, "rae": _M_CLR_RAE}
        for flag in order:
            prev = await self._set_three_flags("IF-CLEAR-ISO-SET")
            f = await self._clear(masks[flag])
            exp = {k: int(k != flag) for k in masks}
            self._grade(
                "IF-CLEAR-ISO",
                all(f[k] == v for k, v in exp.items()),
                cleared=flag,
                status_before=self._s4(prev),
                status=self._s4(f),
                exp_flags=f"{exp['rae']}{exp['pae']}{exp['re']}",
                rs_before=prev["rs"],
                rs=f["rs"],
            )
        await self._clean_ctrl()

    # -- leaf ---------------------------------------------------------------

    def _oor_twin_bit(self, p: Any) -> dict[str, Any]:
        """A zero bit of an unlocked spare field that no plan program or read uses."""
        locked = {
            LOCK_SLOT_FIELD[p.leg["write_lock_slot"]],
            LOCK_SLOT_FIELD[p.leg["read_lock_slot"]],
        }
        used = {r["addr"] for r in (*self.progs.values(), *self.reads.values())}
        used |= {self.lock_prog["addr"], self.lock_read["addr"]}
        cands = [
            (f, w, b)
            for f in SPARE_FIELDS
            if f not in locked
            for w, b in zero_bits(p.image, f)
            if bit_address(f, w, b) not in used
        ]
        if not cands:
            raise AssertionError(f"SETUP FAIL seed={self.seed} reason=no_oor_twin_bit")
        f, w, b = SepSeededRng(self.seed ^ _OOR_TWIN_SALT).choice(cands)
        rec = {"field": f, "word": w, "bit": b, "addr": bit_address(f, w, b)}
        self.logger.info(
            "INFO-DRAW seed=%d oor_program_twin field=%s word=%d bit=%d addr=%d",
            self.seed,
            f,
            w,
            b,
            rec["addr"],
        )
        return rec

    async def run_scenario(self) -> None:
        dut = cocotb.top
        self.seed = seed = self.random_seed()
        self.p = p = plan(TEST, seed)
        for line in p.log_lines():
            self.logger.info("%s", line)
        self.chk = SepChkLog(self, TEST, seed)
        self._fcov_dead = False
        self._tag = 0
        self.fd = SepEfuseFd(self)
        if p.setup_fail:
            raise AssertionError(f"SETUP FAIL seed={seed} reason={p.setup_fail}")
        self.progs = p.leg["programs"]
        self.reads = p.leg["reads"]
        self.lock_prog = p.leg["lock_program"]
        self.lock_read = p.leg["lock_read"]
        self.oor = list(p.leg["oor_addresses"])
        self.oor_twin = self._oor_twin_bit(p)
        self._jtag_draws()
        close_graded_window(self.logger)
        set_ef_hold_tag(0, self.logger)
        set_ef_hold_pass(0, self.logger)

        # Steps 2-3: staged image, strap 0, reset release; measure the sense time.
        self.write_efuse_image(p.image)
        timer = cocotb.start_soon(clocks_to_sense(self, _FIRST_SENSE_BOUND, started=False))
        await self.bring_up_no_cpu(max_cycles=_FIRST_SENSE_BOUND)
        t_sense = await timer
        if t_sense is None:
            raise AssertionError("sense time not measured")
        await ClockCycles(dut.clk_i, 1)
        self.w = _W_MULT * t_sense
        self.sense_bound = max(_FIRST_SENSE_BOUND, _SENSE_BOUND_MULT * t_sense)
        self.suppress_host_axi_transaction_info()
        self.logger.info(
            "INFO-IF-STATUS PARAM seed=%d t_sense=%d w=%d w_mult=%d sense_bound=%d both_wait=%d",
            seed,
            t_sense,
            self.w,
            _W_MULT,
            self.sense_bound,
            _BOTH_WAIT,
        )
        self.bank = SepEfuseBank(dut)
        self.cmds = SepShimCmdMonitor(dut).start()
        dbg = {"on": True, "clocks": 0, "unknown": 0, "or": 0, "wr": set(), "rd": set()}
        dbg_task = cocotb.start_soon(self._debug_bus_watch(dbg))
        await ClockCycles(dut.clk_i, 2)

        cases = {
            "pre_sense": self._case_presense,
            "read_go_no_enable": self._case_read_go_no_enable,
            "oor_read": self._case_oor_read,
            "oor_program": self._case_oor_program,
            "lock_program": self._case_lock_program,
            "lock_read": self._case_lock_read,
            "both_enables": self._case_both_enables,
            "data0": self._case_data0,
            "prog_go_no_enable": self._case_prog_go_no_enable,
        }
        for name in p.leg["case_order"]:
            self.logger.info("INFO-IF-STATUS CASE seed=%d case=%s", seed, name)
            await cases[name]()
            if name == "pre_sense":
                self.logger.info("INFO-IF-STATUS CASE seed=%d case=pre_sense_jtag", seed)
                await self._case_presense_jtag()
        self.logger.info("INFO-IF-STATUS CASE seed=%d case=reset_flags", seed)
        await self._reset_flags()
        self.logger.info("INFO-IF-STATUS CASE seed=%d case=clear_isolation", seed)
        await self._clear_isolation()
        close_graded_window(self.logger)
        await self.cmds.stop()
        dbg["on"] = False
        await dbg_task
        self.chk.info(
            "EFUSE-SHIM-DBG",
            clocks=dbg["clocks"],
            unknown=dbg["unknown"],
            wr_cnt_err=_b(dbg["or"], _DBG_WR_ERR),
            rd_cnt_err=_b(dbg["or"], _DBG_RD_ERR),
            wr_states=sorted(dbg["wr"]),
            rd_states=sorted(dbg["rd"]),
            other_bits=f"0x{dbg['or'] & _DBG_OTHER:04x}",
        )
        self.chk.finish()

    async def _debug_bus_watch(self, st: dict[str, Any]) -> None:
        """Sample ``efuse_debug_bus_o`` on every ``clk_i`` while ``st["on"]``."""
        dut = cocotb.top
        while st["on"]:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            st["clocks"] += 1
            v = dut.efuse_debug_bus_o.value
            if not v.is_resolvable:
                st["unknown"] += 1
                continue
            v = int(v)
            st["or"] |= v
            st["wr"].add((v >> 8) & 0xF)
            st["rd"].add(v & 0xF)
        await NextTimeStep()
