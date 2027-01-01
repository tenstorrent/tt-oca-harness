# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""OpenOCD ``remote_bitbang`` server on the DTP primary TAP pins.

OpenOCD's ``remote_bitbang`` adapter sends one ASCII character per pin operation over TCP:
``0`` to ``7`` write TCK, TMS and TDI, ``R`` reads TDO, ``r`` to ``u`` set TRST and SRST,
``B``/``b`` drive an LED and ``Q`` ends the session. Each write holds for half the bench's TCK
period, so OpenOCD's TCK runs at the bench's TCK period. The server reads the socket
blocking, so simulation time stands still while OpenOCD computes its next command.
"""

from __future__ import annotations

import logging
import socket
from dataclasses import dataclass
from typing import Any

from cocotb.triggers import Timer

__all__ = ["DtpRemoteBitbangError", "DtpRemoteBitbangServer", "DtpRemoteBitbangStats"]


class DtpRemoteBitbangError(RuntimeError):
    """OpenOCD sent a command the bench cannot drive, TDO has no value, or the session broke off."""


@dataclass
class DtpRemoteBitbangStats:
    """What one session drove: TCK rising edges, TDO reads and TRST assertions."""

    tck_cycles: int = 0
    tdo_reads: int = 0
    trst_asserts: int = 0
    quit: bool = False


class DtpRemoteBitbangServer:
    """Serves one OpenOCD ``remote_bitbang`` session on the ``ocah_jtag_if`` pins of ``bus``."""

    def __init__(self, bus: Any, *, tck_period_ns: int, log: logging.Logger) -> None:
        self.bus = bus
        self.log = log
        # TMS and TDI change a quarter period after a falling TCK edge and a quarter
        # period before a rising one, as the bench's JTAG master drives them, so no pin
        # changes in the timestep of a TCK edge.
        self._quarter_ps = tck_period_ns * 250
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self.port: int = self._listener.getsockname()[1]
        self._tck = 0
        self._tms = 1
        self._tdi = 0

    def adapter_config(self) -> str:
        """The OpenOCD configuration that connects its adapter to this server."""
        return (
            "adapter driver remote_bitbang\n"
            "remote_bitbang host 127.0.0.1\n"
            f"remote_bitbang port {self.port}\n"
        )

    def close(self) -> None:
        self._listener.close()

    async def serve(
        self, *, accept_timeout_s: float, idle_timeout_s: float
    ) -> DtpRemoteBitbangStats:
        """Accept one connection and drive its commands until ``Q`` or end of stream.

        ``idle_timeout_s`` bounds each wait for OpenOCD in wall time; the simulator does not
        advance while the server waits.
        """
        self._listener.settimeout(accept_timeout_s)
        try:
            conn, _ = self._listener.accept()
        except TimeoutError as exc:
            raise DtpRemoteBitbangError(
                f"no OpenOCD connection on port {self.port} within {accept_timeout_s} s"
            ) from exc
        stats = DtpRemoteBitbangStats()
        self._tck = int(self.bus.tck.value)
        self._tms = int(self.bus.tms.value)
        self._tdi = int(self.bus.tdi.value)
        with conn:
            conn.settimeout(idle_timeout_s)
            while not stats.quit:
                try:
                    chunk = conn.recv(4096)
                except TimeoutError as exc:
                    raise DtpRemoteBitbangError(
                        f"OpenOCD sent nothing for {idle_timeout_s} s"
                    ) from exc
                if not chunk:
                    break
                replies = bytearray()
                for command in chunk:
                    await self._execute(chr(command), stats, replies)
                    if stats.quit:
                        break
                if replies:
                    conn.sendall(bytes(replies))
        self.bus.tck.value = 0
        self.log.info(
            "remote_bitbang session ended: tck_cycles=%d tdo_reads=%d trst_asserts=%d quit=%s",
            stats.tck_cycles,
            stats.tdo_reads,
            stats.trst_asserts,
            stats.quit,
        )
        return stats

    async def _execute(
        self, command: str, stats: DtpRemoteBitbangStats, replies: bytearray
    ) -> None:
        if "0" <= command <= "7":
            bits = ord(command) - ord("0")
            await self._write(bits >> 2 & 1, bits >> 1 & 1, bits & 1, stats)
        elif command == "R":
            tdo = self.bus.tdo.value
            if not tdo.is_resolvable:
                raise DtpRemoteBitbangError(f"OpenOCD read TDO while it is {tdo}")
            replies.append(ord("1") if int(tdo) else ord("0"))
            stats.tdo_reads += 1
        elif "r" <= command <= "u":
            bits = ord(command) - ord("r")
            if bits & 1:
                raise DtpRemoteBitbangError("OpenOCD asserted SRST, which the bench does not drive")
            trst = bits >> 1 & 1
            self.bus.trst_n.value = 0 if trst else 1
            stats.trst_asserts += trst
        elif command == "Q":
            stats.quit = True
        elif command not in "Bb":
            raise DtpRemoteBitbangError(f"unsupported remote_bitbang command {command!r}")

    async def _write(self, tck: int, tms: int, tdi: int, stats: DtpRemoteBitbangStats) -> None:
        data_changes = (tms, tdi) != (self._tms, self._tdi)
        if tck and not self._tck:
            if data_changes:
                self._drive_data(tms, tdi)
                await Timer(self._quarter_ps, unit="ps")
            self.bus.tck.value = 1
            stats.tck_cycles += 1
            await Timer(self._quarter_ps * (1 if data_changes else 2), unit="ps")
        else:
            self.bus.tck.value = tck
            if data_changes:
                await Timer(self._quarter_ps, unit="ps")
                self._drive_data(tms, tdi)
                await Timer(self._quarter_ps, unit="ps")
            else:
                await Timer(self._quarter_ps * 2, unit="ps")
        self._tck = tck

    def _drive_data(self, tms: int, tdi: int) -> None:
        self.bus.tms.value = tms
        self.bus.tdi.value = tdi
        self._tms, self._tdi = tms, tdi
