# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The address join of a path-keyed register list onto the model.

The fixture header gives the small cases; the committed SMC header and IP-XACT
export give the real one, through ``hw/sys/smc/dv/cocotb/seq_lib/smc_rdl_regmap.py``.
"""

import importlib.util
import sys
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[6]
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import fixture_reg  # noqa: E402
from ocah_regwalk import (  # noqa: E402
    FieldSpec,
    PathEntry,
    PathJoinError,
    has_static_reset,
    ipxact_access,
    ipxact_modified_write,
    ipxact_read_action,
    is_plain_rw,
    join_paths,
    load_model,
)

# Every fixture register by an RDL-style path: mixed case, an arrayed block with
# its unindexed declaration, a register array.
FIXTURE_PATHS = (
    PathEntry("ctrl/Mode", 0x1000, 32),
    PathEntry("ctrl/Id", 0x1004, 32),
    PathEntry("ctrl/Trig", 0x1008, 32),
    PathEntry("ctrl/Irq", 0x100C, 32),
    PathEntry("ctrl/Lock", 0x1010, 32),
    PathEntry("ctrl/Flags", 0x1014, 32),
    PathEntry("ctrl/Seed", 0x1018, 32),
    PathEntry("ctrl/Dma[0]", 0x1020, 32),
    PathEntry("ctrl/Dma[1]", 0x1024, 32),
    PathEntry("ctrl/Status", 0x1028, 32),
    PathEntry("wide/Key", 0x2000, 256),
    PathEntry("wide/Cfg", 0x2020, 64),
    PathEntry("bank/region/attrs", 0x3000, 64),
    PathEntry("bank[0]/region/attrs", 0x3000, 64),
    PathEntry("bank[1]/region/attrs", 0x3020, 64),
    PathEntry("Version", 0x3FF0, 32),
)


def shared_port_model():
    """A write port and a read port at one address, plus a plain register."""
    module = types.ModuleType("ports_reg")
    vars(module).update(
        TOP_REG_MAP_BASE_ADDR=0x100,
        TOP_REG_MAP_SIZE=0x10,
        TOP_PIO_TX_DATA_PORT_REG_OFFSET=0x0,
        TOP_PIO_TX_DATA_PORT_REG_ADDR=0x100,
        TOP_PIO_TX_DATA_PORT_REG_TYPE="TX",
        TOP_PIO_RX_DATA_PORT_REG_OFFSET=0x0,
        TOP_PIO_RX_DATA_PORT_REG_ADDR=0x100,
        TOP_PIO_RX_DATA_PORT_REG_TYPE="RX",
        TOP_FIFO_3__REG_OFFSET=0x4,
        TOP_FIFO_3__REG_ADDR=0x104,
        TOP_FIFO_3__REG_TYPE="RX",
        TOP_XFIFO_3__REG_OFFSET=0x4,
        TOP_XFIFO_3__REG_ADDR=0x104,
        TOP_XFIFO_3__REG_TYPE="TX",
        TX_REG_WIDTH=32,
        TX_REG_FIELDS=(("data", 0, 31, "w", "r", "", "", False, False, None),),
        RX_REG_WIDTH=32,
        RX_REG_FIELDS=(("data", 0, 31, "r", "w", "", "", False, True, None),),
    )
    return load_model(module)


class FixtureJoin(unittest.TestCase):
    def setUp(self):
        self.model = load_model(fixture_reg)

    def problems(self, entries, **named):
        with self.assertRaises(PathJoinError) as caught:
            join_paths(self.model, entries, **named)
        return caught.exception.problems

    def test_every_path_and_every_register_joins(self):
        joined = join_paths(self.model, FIXTURE_PATHS)
        self.assertEqual(list(joined), [e.path for e in FIXTURE_PATHS])
        self.assertEqual(joined["ctrl/Mode"].symbol, "CTRL_MODE")
        self.assertEqual(joined["ctrl/Dma[1]"].symbol, "CTRL_DMA_1_")
        self.assertEqual(joined["wide/Key"].width, 256)
        # The declaration of an arrayed block and its element 0 are one register.
        self.assertIs(joined["bank/region/attrs"], joined["bank[0]/region/attrs"])
        self.assertEqual(
            {r.symbol for r in joined.values()}, {r.symbol for r in self.model.registers}
        )

    def test_path_with_no_model_register_raises(self):
        extra = FIXTURE_PATHS + (PathEntry("ctrl/Ghost", 0x102C, 32),)
        self.assertEqual(self.problems(extra), ("ctrl/Ghost: no model register at 0x0000102c",))

    def test_model_register_with_no_path_raises(self):
        short = tuple(e for e in FIXTURE_PATHS if e.path != "ctrl/Seed")
        self.assertEqual(self.problems(short), ("CTRL_SEED at 0x00001018: no path reaches it",))

    def test_width_mismatch_raises_and_leaves_the_register_unreached(self):
        wrong = tuple(
            PathEntry(e.path, e.addr, 32) if e.path == "wide/Cfg" else e for e in FIXTURE_PATHS
        )
        self.assertEqual(
            self.problems(wrong),
            (
                "wide/Cfg: 32 bits wide, model WIDE_CFG is 64",
                "WIDE_CFG at 0x00002020: no path reaches it",
            ),
        )

    def test_a_path_listed_twice_raises(self):
        twice = FIXTURE_PATHS + (FIXTURE_PATHS[0],)
        self.assertEqual(self.problems(twice), ("ctrl/Mode: listed twice",))

    def test_every_problem_is_reported_at_once(self):
        broken = tuple(e for e in FIXTURE_PATHS if e.path not in ("ctrl/Seed", "Version"))
        broken += (PathEntry("ctrl/Ghost", 0x102C, 32),)
        self.assertEqual(len(self.problems(broken)), 3)

    def test_named_exceptions_admit_exactly_what_they_name(self):
        short = tuple(e for e in FIXTURE_PATHS if e.path != "ctrl/Seed")
        extra = short + (PathEntry("ctrl/Ghost", 0x102C, 32),)
        joined = join_paths(
            self.model,
            extra,
            unpathed={"CTRL_SEED": "no path in the export"},
            unmodelled={"ctrl/Ghost": "not in the header"},
        )
        self.assertNotIn("ctrl/Ghost", joined)
        self.assertEqual(len(joined), len(short))

    def test_a_stale_named_exception_raises(self):
        self.assertEqual(
            self.problems(FIXTURE_PATHS, unpathed={"CTRL_SEED": "stale"}),
            ("CTRL_SEED: named as unpathed, but a path reaches it",),
        )
        self.assertEqual(
            self.problems(FIXTURE_PATHS, unpathed={"CTRL_NOPE": "stale"}),
            ("CTRL_NOPE: named as unpathed, but not a model register",),
        )
        self.assertEqual(
            self.problems(FIXTURE_PATHS, unmodelled={"ctrl/Ghost": "stale"}),
            ("ctrl/Ghost: named as unmodelled, but not a listed path",),
        )
        self.assertEqual(
            self.problems(FIXTURE_PATHS, unmodelled={"ctrl/Mode": "stale"}),
            ("ctrl/Mode: named as unmodelled, but the model holds ['CTRL_MODE'] at 0x00001000",),
        )


class SharedAddress(unittest.TestCase):
    def setUp(self):
        self.model = shared_port_model()

    def test_last_component_selects_the_port(self):
        joined = join_paths(
            self.model,
            (
                PathEntry("pio/TX_DATA_PORT", 0x100, 32),
                PathEntry("pio/RX_DATA_PORT", 0x100, 32),
                PathEntry("Fifo[3]", 0x104, 32),
                PathEntry("xfifo[3]", 0x104, 32),
            ),
        )
        self.assertEqual(joined["pio/TX_DATA_PORT"].symbol, "TOP_PIO_TX_DATA_PORT")
        self.assertEqual(joined["pio/RX_DATA_PORT"].symbol, "TOP_PIO_RX_DATA_PORT")
        # FIFO_3_ also ends XFIFO_3_; the separator in front keeps them apart.
        self.assertEqual(joined["Fifo[3]"].symbol, "TOP_FIFO_3_")
        self.assertEqual(joined["xfifo[3]"].symbol, "TOP_XFIFO_3_")

    def problems(self, leaf):
        with self.assertRaises(PathJoinError) as caught:
            join_paths(
                self.model,
                (
                    PathEntry(f"pio/{leaf}", 0x100, 32),
                    PathEntry("pio/RX_DATA_PORT", 0x100, 32),
                    PathEntry("Fifo[3]", 0x104, 32),
                    PathEntry("xfifo[3]", 0x104, 32),
                ),
            )
        return caught.exception.problems

    def test_a_component_that_selects_neither_port_raises(self):
        first, second = self.problems("CTRL")
        self.assertIn("2 model registers at 0x00000100", first)
        self.assertIn("0 of them end in _CTRL", first)
        self.assertEqual(second, "TOP_PIO_TX_DATA_PORT at 0x00000100: no path reaches it")

    def test_a_component_that_selects_both_ports_raises(self):
        first, second = self.problems("DATA_PORT")
        self.assertIn("2 of them end in _DATA_PORT", first)
        self.assertEqual(second, "TOP_PIO_TX_DATA_PORT at 0x00000100: no path reaches it")


class IpxactVocabulary(unittest.TestCase):
    @staticmethod
    def spec(sw="rw", onwrite="", onread=""):
        return FieldSpec("f", 0, 0, sw, "r", onwrite, onread, False, False, 0)

    def test_access(self):
        want = {
            "r": "read-only",
            "w": "write-only",
            "rw": "read-write",
            "rw1": "read-writeOnce",
            "w1": "writeOnce",
        }
        for sw, access in want.items():
            self.assertEqual(ipxact_access(self.spec(sw=sw)), access)
        with self.assertRaises(ValueError):
            ipxact_access(self.spec(sw="na"))

    def test_modified_write(self):
        want = {
            "": None,
            "woclr": "oneToClear",
            "woset": "oneToSet",
            "wot": "oneToToggle",
            "wzc": "zeroToClear",
            "wzs": "zeroToSet",
            "wzt": "zeroToToggle",
            "wclr": "clear",
            "wset": "set",
            "wuser": "modify",
        }
        for onwrite, value in want.items():
            self.assertEqual(ipxact_modified_write(self.spec(onwrite=onwrite)), value)
        with self.assertRaises(ValueError):
            ipxact_modified_write(self.spec(onwrite="wfoo"))

    def test_read_action(self):
        want = {"": None, "rclr": "clear", "rset": "set", "ruser": "modify"}
        for onread, value in want.items():
            self.assertEqual(ipxact_read_action(self.spec(onread=onread)), value)
        with self.assertRaises(ValueError):
            ipxact_read_action(self.spec(onread="rfoo"))

    def test_every_fixture_field_translates_or_is_na(self):
        for reg in load_model(fixture_reg).registers:
            for field in reg.fields:
                if field.sw == "na":
                    continue
                ipxact_access(field)
                ipxact_modified_write(field)
                ipxact_read_action(field)


def smc_regmap():
    """``smc_rdl_regmap`` without the rest of the SMC sequence library."""
    seq_lib = REPO / "hw" / "sys" / "smc" / "dv" / "cocotb" / "seq_lib"
    package = types.ModuleType("seq_lib")
    package.__path__ = [str(seq_lib)]
    addr_map = types.ModuleType("seq_lib.smc_addr_map")
    addr_map._REPO = REPO
    spec = importlib.util.spec_from_file_location(
        "seq_lib.smc_rdl_regmap", seq_lib / "smc_rdl_regmap.py"
    )
    module = importlib.util.module_from_spec(spec)
    stubs = {"seq_lib": package, "seq_lib.smc_addr_map": addr_map, spec.name: module}
    saved = {name: sys.modules.get(name) for name in stubs}
    sys.modules.update(stubs)
    try:
        spec.loader.exec_module(module)
    finally:
        for name, old in saved.items():
            if old is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old
    return module


class SmcJoin(unittest.TestCase):
    """The committed SMC IP-XACT paths against the committed SMC header."""

    @classmethod
    def setUpClass(cls):
        cls.regmap = smc_regmap()
        cls.model = load_model(cls.regmap._smc_reg_module())
        cls.rows = cls.regmap._ipxact_paths()
        cls.entries = tuple(PathEntry(path, addr, 8 * size) for path, _, addr, size, _ in cls.rows)
        cls.joined = join_paths(cls.model, cls.entries)
        cls.regs = cls.regmap._registers()

    def test_every_path_and_every_register_joins(self):
        self.assertEqual(len(self.rows), 3645)
        self.assertEqual(len(self.model.registers), 3250)
        self.assertEqual(list(self.regs), [path for path, *_ in self.rows])
        self.assertEqual({r.symbol for r in self.joined.values()}, set(self.model._symbol))

    def test_a_path_names_the_symbol_it_joins_or_is_an_unindexed_alias(self):
        alias = 0
        for path, reg in self.regs.items():
            inst = self.joined[path]
            self.assertEqual(reg.addr, inst.addr, path)
            if reg.symbol == inst.symbol + "_REG_ADDR":
                continue
            # The declaration of an arrayed block: the header has no such symbol,
            # and the address is element 0's.
            alias += 1
            self.assertFalse(hasattr(self.regmap._smc_reg_module(), reg.symbol), path)
            self.assertIn("_0__", inst.symbol, path)
        self.assertEqual(alias, 395)

    def test_shared_addresses_are_the_i3c_data_ports(self):
        shared = [e.path for e in self.entries if len(self.model.at(e.addr)) > 1]
        self.assertEqual(len(shared), 14)
        for path in shared:
            leaf = path.rsplit("/", 1)[-1]
            self.assertIn(leaf, ("TX_DATA_PORT", "RX_DATA_PORT"), path)
            self.assertTrue(self.joined[path].symbol.endswith("_PIOCONTROL_" + leaf), path)

    def test_field_records_are_the_model_fields(self):
        fields = 0
        for path, reg in self.regs.items():
            inst = self.joined[path]
            self.assertEqual(len(reg.fields), len(inst.fields), path)
            for got, spec in zip(reg.fields, inst.fields):
                fields += 1
                self.assertEqual(got.spec, spec, path)
                self.assertEqual(
                    (got.name, got.offset, got.width, got.reset, got.volatile),
                    (spec.name, spec.lsb, spec.width, spec.reset, spec.volatile),
                    path,
                )
                self.assertEqual(got.plain_rw, is_plain_rw(spec), f"{path}.{got.name}")
                # static is wider than the shared has_static_reset by the
                # write-only fields with a constant reset, and by nothing else.
                if got.static != has_static_reset(spec):
                    self.assertEqual((got.static, spec.sw), (True, "w"), f"{path}.{got.name}")
        self.assertEqual(fields, 9559)

    def test_a_dropped_path_or_a_moved_address_raises(self):
        with self.assertRaises(PathJoinError) as caught:
            join_paths(self.model, self.entries[1:])
        self.assertEqual(len(caught.exception.problems), 1)
        first = self.entries[0]
        moved = (PathEntry(first.path, first.addr + 0x4000_0000, first.width),) + self.entries[1:]
        with self.assertRaises(PathJoinError) as caught:
            join_paths(self.model, moved)
        self.assertEqual(len(caught.exception.problems), 2)


if __name__ == "__main__":
    unittest.main()
