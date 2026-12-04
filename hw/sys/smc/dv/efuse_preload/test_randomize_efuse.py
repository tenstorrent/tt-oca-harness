# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Self-tests for the --dft-ignore-error and --i3c-static-addr rewrites of randomize_efuse.py."""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SCRIPT = _HERE / "randomize_efuse.py"
_DEFAULT = _HERE / "configurations" / "default_efuse.toml"

DFT_IGNORE_ERROR = 1 << 15
# Every other assigned SMC_CONFIG bit, so a rewrite that touches more than bit 15 shows.
OTHER_BITS = 0x0000_7FFF | 0xFFFF_0000
# The I3C static-address draw range the dual-SMC SETDASA leaves rely on.
I3C_ADDR_MIN = 0x10
I3C_ADDR_MAX = 0x3D


def _with_smc_config(value: int) -> str:
    text = _DEFAULT.read_text()
    header = "[SMC_CONFIG.fields.smc_config]"
    head, tail = text.split(header, 1)
    tail = re.sub(r"value\s*=\s*\S+", f"value = {value:#x}", tail, count=1)
    return head + header + tail


class RandomizeEfuseDftIgnoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, base_value: int, *extra: str, seed: int = 7) -> tuple[dict, str]:
        base = self.tmp / "base.toml"
        base.write_text(_with_smc_config(base_value))
        out = self.tmp / "out.toml"
        result = subprocess.run(
            [sys.executable, str(_SCRIPT), str(base), "--output_file", str(out)]
            + ["--seed", str(seed), *extra],
            check=True,
            capture_output=True,
            text=True,
        )
        return tomllib.loads(out.read_text()), result.stdout

    @staticmethod
    def _smc_config(config: dict) -> int:
        return int(config["SMC_CONFIG"]["fields"]["smc_config"]["value"])

    def test_zero_clears_only_bit_15(self) -> None:
        base = OTHER_BITS | DFT_IGNORE_ERROR
        config, _ = self._run(base, "--dft-ignore-error", "0")
        value = self._smc_config(config)
        self.assertEqual(value & DFT_IGNORE_ERROR, 0)
        self.assertEqual(value & ~DFT_IGNORE_ERROR, base & ~DFT_IGNORE_ERROR)

    def test_one_sets_only_bit_15(self) -> None:
        base = OTHER_BITS & ~DFT_IGNORE_ERROR
        config, _ = self._run(base, "--dft-ignore-error", "1")
        value = self._smc_config(config)
        self.assertNotEqual(value & DFT_IGNORE_ERROR, 0)
        self.assertEqual(value & ~DFT_IGNORE_ERROR, base & ~DFT_IGNORE_ERROR)

    def test_absent_option_keeps_the_base_value(self) -> None:
        for base in (0, OTHER_BITS | DFT_IGNORE_ERROR):
            config, _ = self._run(base)
            self.assertEqual(self._smc_config(config), base)

    def test_seeded_fields_do_not_depend_on_the_option(self) -> None:
        plain, plain_out = self._run(0, "--i2c-ids")
        forced, forced_out = self._run(0, "--i2c-ids", "--dft-ignore-error", "1")
        for block, fld in (
            ("OCCP_TRANSPORT_TIMEOUT", "transport_timeout"),
            ("I2C_I3C_ID", "interface_id"),
        ):
            self.assertEqual(
                plain[block]["fields"][fld]["value"], forced[block]["fields"][fld]["value"]
            )
        self.assertIn("I2C_I3C_ID[6]=", plain_out)
        self.assertIn("SMC_CONFIG.dft_ignore_error=1", forced_out)

    @staticmethod
    def _slots(config: dict) -> dict[int, int]:
        packed = int(config["I2C_I3C_ID"]["fields"]["interface_id"]["value"])
        return {slot: (packed >> (64 * slot)) & ((1 << 64) - 1) for slot in range(8)}

    def test_i3c_static_addr_fills_slots_0_1_3_in_range(self) -> None:
        for seed in range(64):
            config, out = self._run(0, "--i3c-static-addr", seed=seed)
            slots = self._slots(config)
            addr = slots[0]
            self.assertTrue(I3C_ADDR_MIN <= addr <= I3C_ADDR_MAX, f"seed {seed}: {addr:#x}")
            self.assertEqual((slots[1], slots[3]), (addr, addr))
            self.assertEqual([slots[s] for s in (2, 4, 5, 6, 7)], [0] * 5)
            self.assertIn(f"I3C static address={addr:#04x}", out)
            # The stimulus parses I2C slots from I2C_I3C_ID[n]=; the I3C report must not match.
            self.assertEqual(re.findall(r"I2C_I3C_ID\[(\d)\]=", out), [])

    def test_i3c_option_keeps_the_earlier_draws(self) -> None:
        for seed in range(16):
            plain, _ = self._run(0, "--i2c-ids", seed=seed)
            both, out = self._run(0, "--i2c-ids", "--i3c-static-addr", seed=seed)
            self.assertEqual(
                plain["OCCP_TRANSPORT_TIMEOUT"]["fields"]["transport_timeout"]["value"],
                both["OCCP_TRANSPORT_TIMEOUT"]["fields"]["transport_timeout"]["value"],
            )
            plain_slots, both_slots = self._slots(plain), self._slots(both)
            self.assertEqual((plain_slots[6], plain_slots[7]), (both_slots[6], both_slots[7]))
            self.assertEqual(sorted(re.findall(r"I2C_I3C_ID\[(\d)\]=", out)), ["6", "7"])
            self.assertEqual(both_slots[0], both_slots[1])
            self.assertEqual(both_slots[0], both_slots[3])

    def test_values_other_than_zero_and_one_are_rejected(self) -> None:
        base = self.tmp / "base.toml"
        base.write_text(_DEFAULT.read_text())
        for bad in ("2", "-1"):
            result = subprocess.run(
                [sys.executable, str(_SCRIPT), str(base), "--output_file", str(self.tmp / "o")]
                + ["--seed", "1", "--dft-ignore-error", bad],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("invalid choice", result.stderr)


if __name__ == "__main__":
    unittest.main()
