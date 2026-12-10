# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

"""
Independent I3C bus partner for the controller DUT.

`cocotbext_i3c.I3CTarget` decodes SETDASA but waits out SETNEWDA like any other
CCC it does not implement. This subclass adds SETNEWDA and exposes the assigned
dynamic address, which the controller needs before any private transfer.

Read data comes from the model's memory buffer and the read terminates after the
last queued byte, so queueing fewer bytes than the controller requests produces a
genuine short read with no register-level arming.
"""

from cocotb.triggers import Timer

from .cocotbext_i3c_compat import I3cHeader, I3cState, I3CTarget

CCC_SETNEWDA = 0x88


class VipI3cTarget(I3CTarget):
    """I3C target model that accepts SETDASA / SETNEWDA over the bus."""

    def __init__(self, *, static_addr=None, **kwargs):
        super().__init__(address=static_addr, **kwargs)
        self.static_addr = static_addr
        self.dynamic_addr = None
        self._pending_ccc = None

    @property
    def address(self):
        return self._address

    @address.setter
    def address(self, value):
        # The base class rewrites `address` when it decodes SETDASA; every write
        # after __init__ is a dynamic address assignment.
        self._address = value
        self.dynamic_addr = value

    async def recv_ccc(self):
        ccc, next_state = await super().recv_ccc()
        if next_state == I3cState.CCC_DATA and ccc == CCC_SETNEWDA:
            self._pending_ccc = ccc
        return ccc, next_state

    async def wait_header(self):
        await super().wait_header()
        if self.header == I3cHeader.NON_APPLICABLE:
            # The SETNEWDA was directed at some other device.
            self._pending_ccc = None

    async def handle_write(self):
        if self._pending_ccc is None:
            return await super().handle_write()

        ccc, self._pending_ccc = self._pending_ccc, None
        payload = []
        next_state = None
        while not next_state:
            self.state = I3cState.DATA_WR
            data, next_state = await self.recv_byte(is_data=True, ack=False, check_for_stop=True)
            if next_state != I3cState.STOP:
                payload.append(data & 0xFF)
        self.state = next_state

        if payload:
            self.address = payload[0] >> 1
            self.log.info(
                "TARGET:::CCC 0x%02X assigned dynamic address 0x%02X", ccc, self.dynamic_addr
            )
        else:
            self.log.warning("TARGET:::CCC 0x%02X carried no data byte", ccc)

        return next_state

    async def wait_dynamic_addr(self, timeout_ns=100_000, interval_ns=200):
        """Bounded wait for an address-assignment CCC to take effect.

        The controller's response descriptor can land before the model has finished
        decoding the directed data phase that carries the address.
        """
        for _ in range(int(timeout_ns // interval_ns)):
            if self.dynamic_addr is not None:
                return self.dynamic_addr
            await Timer(interval_ns, "ns")
        return None

    def load_read_data(self, data):
        """Queue the bytes the next private read returns, discarding any leftovers.

        The read ends after the last queued byte, so a queue shorter than the
        controller's requested length is what creates a short read.
        """
        self._mem.clear()
        if data:
            self._mem.write(list(data), len(data))

    def received_data(self):
        """Bytes captured from private writes, consuming them from the buffer."""
        count = self._mem.len
        return bytes(self._mem.read(count)) if count > 0 else b""
