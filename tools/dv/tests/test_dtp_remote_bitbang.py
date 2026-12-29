# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Unit tests for how the DTP bench's remote_bitbang server answers a read of TDO.

A two-state simulator cannot show an unknown TDO, so a stand-in for the pin gives it here.

Run from the repository root:

    uv run --locked --group dv python -m unittest discover tools/dv/tests
"""

from __future__ import annotations

import asyncio
import logging
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

try:
    from cocotb.types import Logic
except ImportError as error:
    raise unittest.SkipTest("needs the dv dependency group") from error

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "hw/sys/dtp/dv/cocotb/env"))

from dtp_remote_bitbang import (  # noqa: E402
    DtpRemoteBitbangError,
    DtpRemoteBitbangServer,
    DtpRemoteBitbangStats,
)


class TdoReadTest(unittest.TestCase):
    """The reply to the ``R`` command for each value of the pin."""

    def read_tdo(self, level: str) -> bytes:
        bus = SimpleNamespace(tdo=SimpleNamespace(value=Logic(level)))
        server = DtpRemoteBitbangServer(bus, tck_period_ns=40, log=logging.getLogger(__name__))
        self.addCleanup(server.close)
        replies = bytearray()
        asyncio.run(server._execute("R", DtpRemoteBitbangStats(), replies))
        return bytes(replies)

    def test_known_level_is_returned(self) -> None:
        self.assertEqual(self.read_tdo("0"), b"0")
        self.assertEqual(self.read_tdo("1"), b"1")

    def test_unknown_level_is_an_error(self) -> None:
        for level in ("X", "Z"):
            with self.subTest(level=level), self.assertRaises(DtpRemoteBitbangError):
                self.read_tdo(level)


if __name__ == "__main__":
    unittest.main()
