# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""One read-interface or program request on one OTP bit, with its sticky status.

The sequence records what a lock check grades and leaves the verdict to the caller:

* ``pre_req_err``: ``efuse_req_error`` after a write-one clear before the go. A refused
  request graded on a flag that was already set cannot pass, so the caller requires 0.
* ``addr_rb``: the bit address that the address register reads back before the go. A
  mismatch raises before the go, so no request goes to another bit.
* ``done``, ``status``: ``read_done`` / ``read_status`` or ``program_done`` /
  ``program_status`` of the poll read that ends the poll. The poll ends only on done
  1 and raises at its bound, so ``done`` is 1 and the bound carries the done claim.
* ``pre_done``: the done bit read just before the go.
* ``busy_seen``: a poll read after the go saw done 0 or the busy bit 1.
* ``fresh``: done and status come from this go, not from the previous request.
  The done bit clears only when a go is accepted and a refused request leaves it
  set (``efuse_interface_ctrl.rdl``, ``read_done`` / ``program_done``), so a lost
  go exits the poll on the previous done. ``fresh`` is 1 when ``pre_done`` is 0,
  when ``busy_seen`` is 1, or when ``efuse_req_error`` went from cleared to set
  (the refusal of this go). Otherwise it is 0, and a caller that grades ``status``
  as the result of this request requires ``fresh`` 1.
* ``req_err``: ``efuse_req_error`` after done.
* ``data``: ``EFUSE_READ_INTERFACE_READ_DATA`` read while the read is still enabled
  (read requests only).
* ``clr_req_err``: ``efuse_req_error`` read back after the write-one clear that follows
  a set flag, or None when the flag was clear.

With ``wr``, a coroutine ``wr(addr, data)``, the address write and the go write use it, for
a request from another initiator. Every other access, the readback of the address included,
stays on the frontdoor.

A refused request completes at once with done 1 and status 1, and sets the sticky
``efuse_req_error`` (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl``, fields
``efuse_req_error``, ``efuse_program_go``, ``efuse_read_go``;
``hw/ip/efuse/doc/architecture.adoc``, Hardware vs. Software Locks). The enable is
cleared after done and before any later request, because a program enable left set
starves the read on the shared command channel. A poll that does not see done within
``poll_bound`` reads raises and names the request.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from env.sep_axi_agent import SepAxiItem, SepAxiOp
from pyuvm import uvm_sequence
from sep_reg_meta import EFUSE_INTERFACE_CTRL

_ST = "EFUSE_INTERFACE_CTRL_STATUS"
_STATUS_ADDR = EFUSE_INTERFACE_CTRL.addr(_ST)
_REQ_ERR = EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_req_error")
_REQ_ERR_CLEAR = EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_req_error_clear")

# kind -> (address register, control register, go | enable, done, status, busy,
#          data register)
_REGS = {
    "read": (
        "EFUSE_READ_ADDR",
        "EFUSE_READ_CTRL",
        ("efuse_read_go", "read_enable"),
        "read_done",
        "read_status",
        "read_busy",
        "EFUSE_READ_INTERFACE_READ_DATA",
    ),
    "program": (
        "EFUSE_PROGRAM_ADDR",
        "EFUSE_PROGRAM_CTRL",
        ("efuse_program_go", "program_enable", "efuse_data"),
        "program_done",
        "program_status",
        "program_busy",
        None,
    ),
}


class sep_efuse_lock_req_seq(uvm_sequence):
    """One ``read`` or ``program`` request on bit ``bit_addr``; records, never grades.

    A read request takes the word-aligned bit address of the word it reads.
    """

    def __init__(
        self,
        kind: str,
        bit_addr: int,
        *,
        poll_bound: int = 200,
        name: str = "lock_req",
        wr: Callable[[int, int], Awaitable[int]] | None = None,
    ) -> None:
        super().__init__(f"{name}_{kind}_{bit_addr}")
        if kind not in _REGS:
            raise ValueError(f"request kind {kind!r} is not read or program")
        self.kind = kind
        self.bit_addr = bit_addr
        self.poll_bound = poll_bound
        self.wr = wr
        self.pre_req_err: int | None = None
        self.addr_rb: int | None = None
        self.done: int | None = None
        self.pre_done: int | None = None
        self.busy_seen: int | None = None
        self.fresh: int | None = None
        self.status: int | None = None
        self.req_err: int | None = None
        self.data: int | None = None
        self.clr_req_err: int | None = None
        self.wr_resps: list[int] = []  # responses of the address and go writes through ``wr``

    async def _access(self, op: SepAxiOp, addr: int, data: int = 0) -> int:
        item = SepAxiItem(f"{self.kind}_0x{addr:08x}")
        item.op = op
        item.addr = addr
        item.length = 4
        item.size = 2
        item.wdata = data
        await self.start_item(item)
        await self.finish_item(item)
        return int(item.rdata or 0) & 0xFFFF_FFFF

    async def _request_write(self, addr: int, data: int) -> None:
        """Address or go write: through ``wr`` when given, else the frontdoor."""
        if self.wr is not None:
            self.wr_resps.append(await self.wr(addr, data))
        else:
            await self._access(SepAxiOp.WRITE, addr, data)

    async def _clear_req_err(self) -> int:
        await self._access(SepAxiOp.WRITE, _STATUS_ADDR, _REQ_ERR_CLEAR)
        return int(bool(await self._access(SepAxiOp.READ, _STATUS_ADDR) & _REQ_ERR))

    async def body(self) -> None:
        addr_reg, ctrl_reg, go_fields, done_f, status_f, busy_f, data_reg = _REGS[self.kind]
        ifc = EFUSE_INTERFACE_CTRL
        addr_addr, ctrl_addr = ifc.addr(addr_reg), ifc.addr(ctrl_reg)
        placed = self.bit_addr << ifc.field_lsb(addr_reg, "efuse_addr")
        if self.bit_addr < 0 or placed & ~ifc.field_mask(addr_reg, "efuse_addr"):
            raise ValueError(f"bit address {self.bit_addr:#x} does not fit {addr_reg}")
        self.pre_req_err = await self._clear_req_err()
        await self._request_write(addr_addr, placed)
        got = await self._access(SepAxiOp.READ, addr_addr)
        self.addr_rb = got >> ifc.field_lsb(addr_reg, "efuse_addr")
        if got != placed:
            raise AssertionError(
                f"CHK-EFUSE-ADDR-RB FAIL: {addr_reg} read 0x{got:08x} after write 0x{placed:08x}"
            )
        go = sum(ifc.field_mask(ctrl_reg, f) for f in go_fields)
        done_m, status_m = ifc.field_mask(ctrl_reg, done_f), ifc.field_mask(ctrl_reg, status_f)
        busy_m = ifc.field_mask(ctrl_reg, busy_f)
        self.pre_done = int(bool(await self._access(SepAxiOp.READ, ctrl_addr) & done_m))
        self.busy_seen = 0
        await self._request_write(ctrl_addr, go)
        for _ in range(self.poll_bound):
            ctrl = await self._access(SepAxiOp.READ, ctrl_addr)
            if ctrl & busy_m or not ctrl & done_m:
                self.busy_seen = 1
            if ctrl & done_m:
                break
        else:
            await self._access(SepAxiOp.WRITE, ctrl_addr, 0)
            raise AssertionError(
                f"{ctrl_reg} {done_f} never set within {self.poll_bound} reads "
                f"({self.kind} request at bit {self.bit_addr})"
            )
        self.done = int(bool(ctrl & done_m))
        self.status = int(bool(ctrl & status_m))
        if data_reg is not None:
            self.data = await self._access(SepAxiOp.READ, ifc.addr(data_reg))
        await self._access(SepAxiOp.WRITE, ctrl_addr, 0)
        self.req_err = int(bool(await self._access(SepAxiOp.READ, _STATUS_ADDR) & _REQ_ERR))
        if self.req_err:
            self.clr_req_err = await self._clear_req_err()
        refused_now = self.pre_req_err == 0 and self.req_err == 1
        self.fresh = int(self.pre_done == 0 or self.busy_seen == 1 or refused_now)
