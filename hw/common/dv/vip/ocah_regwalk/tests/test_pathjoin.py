# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The address join of a path-keyed register list onto the model, and the SMC paths.

The fixture header gives the cases of the join. The committed SMC header gives
the real register space: ``hw/sys/smc/dv/cocotb/seq_lib/smc_rdl_regmap.py``
rebuilds every SMC register path from that header alone, and the pins on it are
here because nothing else states what the rebuild needs from the header.
"""

import dataclasses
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
    RegModel,
    Window,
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


class SmcHeaderPaths(unittest.TestCase):
    """The SMC register paths rebuilt from the committed SMC header alone.

    The rebuild rests on seven habits of ``tools/regs/rdlpyhdr.py`` that no
    contract states: it emits registers in the order the RDL declares them; it
    emits one window symbol per addrmap and regfile instance; the base and size
    of a window hold the addresses of the registers under it; ``_REG_TYPE`` of
    an anonymous register type carries the instance name in the RDL's case; a
    named register type is upper-cased like the instance; an array element is
    ``NAME_<n>_`` and names are joined by ``_``; a register inside a memory
    array has no symbol. The counts and the spelled paths below fail when one
    of them changes.
    """

    # One path for each entry of the two spelling tables: the header gives the
    # symbol in upper case only, so the case on the left is pinned here.
    SPELLED = {
        ("file", "oca_i3c_wrap", "I3CBASE"): "oca_i3c_wrap/i3c_csr[1]/I3CBase/HCI_VERSION",
        ("file", "oca_i3c_wrap", "PIOCONTROL"): "oca_i3c_wrap/i3c_csr[1]/PIOControl/COMMAND_PORT",
        ("file", "oca_i3c_wrap", "I3C_EC"): "oca_i3c_wrap/i3c_csr[1]/I3C_EC/TTI/EXTCAP_HEADER",
        (
            "file",
            "oca_i3c_wrap",
            "SECFWRECOVERYIF",
        ): "oca_i3c_wrap/i3c_csr[1]/I3C_EC/SecFwRecoveryIf/EXTCAP_HEADER",
        (
            "file",
            "oca_i3c_wrap",
            "STDBYCTRLMODE",
        ): "oca_i3c_wrap/i3c_csr[1]/I3C_EC/StdbyCtrlMode/EXTCAP_HEADER",
        ("file", "oca_i3c_wrap", "TTI"): "oca_i3c_wrap/i3c_csr[1]/I3C_EC/TTI/EXTCAP_HEADER",
        (
            "file",
            "oca_i3c_wrap",
            "SOCMGMTIF",
        ): "oca_i3c_wrap/i3c_csr[1]/I3C_EC/SoCMgmtIf/EXTCAP_HEADER",
        ("file", "oca_i3c_wrap", "CTRLCFG"): "oca_i3c_wrap/i3c_csr[1]/I3C_EC/CtrlCfg/EXTCAP_HEADER",
        (
            "file",
            "smc_alias_remap_wrap",
            "REGION",
        ): "smc_alias_remap_wrap/alias_remap[1]/REGION/region_start",
        (
            "file",
            "smc_mmode_remap_wrap",
            "REGION",
        ): "smc_mmode_remap_wrap/output_remap[1]/REGION/region_attrs",
        (
            "file",
            "smc_xvisor_remap_wrap",
            "REGION",
        ): "smc_xvisor_remap_wrap/output_remap[1]/REGION/region_attrs",
        (
            "reg",
            "smc_alias_remap_wrap",
            "REGION_START",
        ): "smc_alias_remap_wrap/alias_remap[1]/REGION/region_start",
        (
            "reg",
            "smc_alias_remap_wrap",
            "REGION_END",
        ): "smc_alias_remap_wrap/alias_remap[1]/REGION/region_end",
        (
            "reg",
            "smc_alias_remap_wrap",
            "REGION_ATTRS",
        ): "smc_alias_remap_wrap/alias_remap[1]/REGION/region_attrs",
        (
            "reg",
            "smc_mmode_remap_wrap",
            "REGION_ATTRS",
        ): "smc_mmode_remap_wrap/output_remap[1]/REGION/region_attrs",
        (
            "reg",
            "smc_xvisor_remap_wrap",
            "REGION_ATTRS",
        ): "smc_xvisor_remap_wrap/output_remap[1]/REGION/region_attrs",
    }

    # Arrayed blocks by declaration path, with the number of elements.
    ARRAYED = {
        "gpio_intf_wrap/gpio_intf": 67,
        "smc_i2c_wrap/i2c": 3,
        "smc_uart_wrap/uart_log_engine_wrap": 4,
        "smc_telemetry_receiver_wrap/telemetry_receiver": 3,
        "smc_alias_remap_wrap/alias_remap": 8,
        "smc_mmode_remap_wrap/output_remap": 8,
        "smc_xvisor_remap_wrap/output_remap": 8,
        "smc_inbound_filter_ctrl_wrap/filter_ctrl": 16,
        "smc_outbound_filter_ctrl_wrap/filter_ctrl": 16,
        "oca_i3c_wrap/i3c_csr": 6,
        "smc_cla/cla": 1,
        "smc_cla/dst": 1,
    }

    @classmethod
    def setUpClass(cls):
        cls.regmap = smc_regmap()
        cls.header = cls.regmap._smc_reg_module()
        cls.model = load_model(cls.header)
        cls.rows = cls.regmap._header_paths()
        cls.regs = cls.regmap._registers()
        cls.declared = [name for name in vars(cls.header) if name.endswith("_REG_ADDR")]

    def is_alias(self, row):
        return not hasattr(self.header, self.regmap._symbol(list(row.parts)))

    def test_every_register_has_one_path_and_every_path_one_register(self):
        self.assertEqual(len(self.rows), 3645)
        self.assertEqual(len(self.model.registers), 3250)
        self.assertEqual(list(self.regs), [row.path for row in self.rows])
        self.assertEqual(len(self.regs), 3645)
        indexed = [row for row in self.rows if not self.is_alias(row)]
        self.assertEqual(len(indexed), 3250)
        self.assertEqual({row.inst.symbol for row in indexed}, set(self.model._symbol))

    def test_a_path_names_the_symbol_it_came_from_or_is_an_unindexed_alias(self):
        alias = 0
        for row in self.rows:
            reg = self.regs[row.path]
            self.assertEqual(reg.addr, row.inst.addr, row.path)
            self.assertEqual(reg.width_bytes * 8, row.inst.width, row.path)
            if reg.symbol == row.inst.symbol + "_REG_ADDR":
                self.assertEqual(getattr(self.header, reg.symbol), reg.addr, row.path)
                continue
            # The declaration of an arrayed block: the header has no such symbol,
            # and the address is element 0's.
            alias += 1
            self.assertFalse(hasattr(self.header, reg.symbol), row.path)
            self.assertIn("_0__", row.inst.symbol, row.path)
            with self.assertRaises(AssertionError):
                self.regmap.rdl_register(row.path)
            self.assertEqual(self.regmap.rdl_contract(row.path), reg)
        self.assertEqual(alias, 395)

    def test_order_is_the_order_the_header_declares(self):
        indexed = [row for row in self.rows if not self.is_alias(row)]
        self.assertEqual([row.inst.symbol + "_REG_ADDR" for row in indexed], self.declared)
        keys = list(self.regs)
        self.assertEqual(keys[0], "smc_cluster_wdt_wrap/core0_wdt/CTRL")
        self.assertEqual(keys[-1], "smc_cluster_core3_beu/LOCAL_ENABLE")
        # Declaration order is not address order: the write port of a shared
        # address is declared first and sorts second by symbol.
        tx = keys.index("oca_i3c_wrap/i3c_csr[0]/PIOControl/TX_DATA_PORT")
        self.assertEqual(keys[tx + 1], "oca_i3c_wrap/i3c_csr[0]/PIOControl/RX_DATA_PORT")
        by_addr = sorted(indexed, key=lambda row: (row.inst.addr, row.inst.symbol))
        self.assertEqual(sum(a is not b for a, b in zip(indexed, by_addr)), 12)

    def test_arrayed_blocks_list_the_declaration_before_the_elements(self):
        keys = list(self.regs)
        found = {}
        for row in self.rows:
            for level, part in enumerate(row.parts[:-1]):
                if part.endswith("]"):
                    name, index = part[:-1].split("[")
                    block = "/".join(row.parts[:level] + (name,))
                    found[block] = max(found.get(block, 0), int(index) + 1)
        self.assertEqual(found, self.ARRAYED)
        for block, count in self.ARRAYED.items():
            symbol = block.replace("/", "_").upper()
            # No window stands for the declaration; one stands for each element.
            self.assertNotIn(symbol, self.model._window, block)
            self.assertEqual(self.model.array_count(symbol), count, block)
            declared = [key for key in keys if key.startswith(block + "/")]
            first = [key for key in keys if key.startswith(block + "[0]/")]
            self.assertTrue(declared, block)
            self.assertEqual([key.replace(block + "[0]/", block + "/") for key in first], declared)
            self.assertEqual(keys.index(declared[-1]) + 1, keys.index(first[0]), block)
            for path in declared:
                self.assertEqual(
                    self.regs[path].addr, self.regs[path.replace(block, block + "[0]", 1)].addr
                )
        self.assertEqual(sum(w.kind == "addrmap" for w in self.model.windows), 269)
        self.assertEqual(sum(w.kind == "regfile" for w in self.model.windows), 72)

    def test_register_arrays(self):
        elements = [row for row in self.rows if row.index is not None and not self.is_alias(row)]
        self.assertEqual(len(elements), 765)
        self.assertEqual(len({row.path.rsplit("[", 1)[0] for row in elements}), 41)
        scratch = self.regmap.rdl_array("smc_cpu_ctrl/SCRATCH")
        self.assertEqual([reg.index for reg in scratch], list(range(len(scratch))))
        self.assertEqual(
            len(scratch), self.model.array_count("SMC_CPU_CTRL_SCRATCH"), "smc_cpu_ctrl/SCRATCH"
        )

    def test_names_keep_the_case_the_rdl_spells(self):
        for path, symbol in (
            ("smc_cla/cla[0]/CDbgClaCtrlStatus", "SMC_CLA_CLA_0__CDBGCLACTRLSTATUS"),
            ("smc_cla/cla/CDbgClaCtrlStatus", "SMC_CLA_CLA_0__CDBGCLACTRLSTATUS"),
            ("smc_cpu_ctrl/SCRATCH[3]", "SMC_CPU_CTRL_SCRATCH_3_"),
            ("smc_i2c_wrap/i2c[2]/INTR_STATE", "SMC_I2C_WRAP_I2C_2__INTR_STATE"),
            (
                "smc_uart_wrap/uart_log_engine_wrap/log_engine/LOG_REGION_SIZE",
                "SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_0__LOG_ENGINE_LOG_REGION_SIZE",
            ),
            (
                "oca_i3c_wrap/i3c_csr[5]/I3C_EC/SecFwRecoveryIf/EXTCAP_HEADER",
                "OCA_I3C_WRAP_I3C_CSR_5__I3C_EC_SECFWRECOVERYIF_EXTCAP_HEADER",
            ),
            (
                "smc_alias_remap_wrap/alias_remap[7]/REGION/region_start",
                "SMC_ALIAS_REMAP_WRAP_ALIAS_REMAP_7__REGION_REGION_START",
            ),
        ):
            self.assertEqual(self.regmap.rdl_inst(path).symbol, symbol, path)
        mixed = [
            row
            for row in self.rows
            if not self.is_alias(row) and row.parts[-1] != row.parts[-1].upper()
        ]
        self.assertEqual(len(mixed), 177)
        cla = [reg.path.rsplit("/", 1)[1] for reg in self.regmap.rdl_registers_under("smc_cla")]
        for name in ("ScratchLo", "ScratchHi", "Trdstramdata", "CDbgAnyChangeHi"):
            self.assertIn(name, cla)

    def test_a_path_in_another_case_or_of_no_register_is_refused(self):
        for path in (
            "smc_cla/cla/cdbgclactrlstatus",
            "SMC_CLA/cla/CDbgClaCtrlStatus",
            "smc_cpu_ctrl/scratch[3]",
            "oca_i3c_wrap/i3c_csr/i3cbase/HCI_VERSION",
            "smc_cpu_ctrl/SCRATCH[99]",
            "no_such_block/REG",
        ):
            for lookup in (
                self.regmap.rdl_contract,
                self.regmap.rdl_register,
                self.regmap.rdl_inst,
            ):
                with self.assertRaises(KeyError, msg=path):
                    lookup(path)
        with self.assertRaises(AssertionError):
            self.regmap.rdl_registers_under("smc_cla/CLA")

    def test_every_spelling_entry_is_used_and_carries_what_the_header_cannot(self):
        used = set()
        for row in self.rows:
            unit = row.parts[0]
            names = [part.split("[")[0] for part in row.parts]
            for name in names[1:-1]:
                if name.upper() in self.regmap._FILE_SPELLING.get(unit, {}):
                    self.assertEqual(self.regmap._FILE_SPELLING[unit][name.upper()], name)
                    used.add((unit, "file", name.upper()))
            if names[-1].upper() in self.regmap._REG_SPELLING.get(unit, {}):
                self.assertEqual(self.regmap._REG_SPELLING[unit][names[-1].upper()], names[-1])
                used.add((unit, "reg", names[-1].upper()))
        listed = {
            (unit, kind, name)
            for kind, table in (
                ("file", self.regmap._FILE_SPELLING),
                ("reg", self.regmap._REG_SPELLING),
            )
            for unit, names in table.items()
            for name in names
        }
        self.assertEqual(used, listed)
        # Without the tables the same registers rebuild, 976 of them in another case.
        tables = (self.regmap._FILE_SPELLING, self.regmap._REG_SPELLING)
        saved = [dict(table) for table in tables]
        try:
            for table in tables:
                table.clear()
            self.regmap._header_paths.cache_clear()
            bare = self.regmap._header_paths()
        finally:
            for table, old in zip(tables, saved):
                table.update(old)
            self.regmap._header_paths.cache_clear()
        self.assertEqual([row.inst.symbol for row in bare], [row.inst.symbol for row in self.rows])
        differ = [
            new.path
            for new, old in zip(bare, self.rows)
            if new.path != old.path and not self.is_alias(old)
        ]
        self.assertEqual(len(differ), 976)
        self.assertEqual(
            {path.split("/", 1)[0] for path in differ}, set(self.regmap._FILE_SPELLING)
        )

    def test_a_spelling_entry_no_register_uses_raises(self):
        # One planted entry in each table, on an existing unit, with a name no register has.
        tables = (
            ("_FILE_SPELLING", self.regmap._FILE_SPELLING, "smc_alias_remap_wrap", "NO_FILE"),
            ("_REG_SPELLING", self.regmap._REG_SPELLING, "smc_alias_remap_wrap", "NO_REG"),
        )
        for name, table, unit, base in tables:
            saved = table[unit]
            table[unit] = {**saved, base: base.lower()}
            self.regmap._header_paths.cache_clear()
            try:
                with self.assertRaises(RuntimeError) as caught:
                    self.regmap._header_paths()
            finally:
                table[unit] = saved
                self.regmap._header_paths.cache_clear()
            self.assertEqual(self.regmap._header_paths(), self.rows)
            message = str(caught.exception)
            self.assertIn("1 register path(s) cannot be rebuilt", message)
            self.assertIn(
                f"{name}[{unit!r}][{base!r}]: no register of the header uses this entry", message
            )

    def test_every_spelling_entry_has_a_spelled_path(self):
        listed = {
            (kind, unit, name)
            for kind, table in (
                ("file", self.regmap._FILE_SPELLING),
                ("reg", self.regmap._REG_SPELLING),
            )
            for unit, names in table.items()
            for name in names
        }
        self.assertEqual(set(self.SPELLED), listed)
        self.assertEqual(len(listed), 16)
        for (kind, unit, name), path in self.SPELLED.items():
            parts = [part.split("[")[0] for part in path.split("/")]
            self.assertEqual(parts[0], unit, path)
            spelled = parts[-1] if kind == "reg" else next(p for p in parts if p.upper() == name)
            self.assertEqual(spelled.upper(), name, path)
            self.assertIn(path, self.regs, path)
            # The unindexed path of the same block is spelled the same way.
            self.assertIn(path.replace("[1]", "", 1), self.regs, path)
            other = path.replace(spelled, spelled.swapcase())
            self.assertNotIn(other, self.regs, other)

    def test_the_address_places_the_cut_where_two_window_names_prefix_a_symbol(self):
        # "UART" and "UART_LOG_ENGINE_CTRL" both prefix the symbol of the first
        # path; only the second window holds the register address. The same for
        # "PWM" / "PWM_CTRL" and "SCRATCH_COLD" / "SCRATCH_COLD_WARM".
        for path, symbol in (
            (
                "smc_uart_wrap/uart_log_engine_wrap[2]/uart_log_engine_ctrl/CTRL",
                "SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_2__UART_LOG_ENGINE_CTRL_CTRL",
            ),
            (
                "smc_uart_wrap/uart_log_engine_wrap/uart_log_engine_ctrl/CTRL",
                "SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_0__UART_LOG_ENGINE_CTRL_CTRL",
            ),
            ("smc_pwm/pwm_ctrl/CTRL", "SMC_PWM_PWM_CTRL_CTRL"),
            (
                "smc_misc_wrap/scratch_cold_warm/SCRATCH[7]",
                "SMC_MISC_WRAP_SCRATCH_COLD_WARM_SCRATCH_7_",
            ),
        ):
            self.assertEqual(self.regmap.rdl_inst(path).symbol, symbol, path)
        for path in (
            "smc_uart_wrap/uart_log_engine_wrap[2]/uart/log_engine_ctrl/CTRL",
            "smc_pwm/pwm/ctrl/CTRL",
            "smc_misc_wrap/scratch_cold/warm/SCRATCH[7]",
        ):
            self.assertNotIn(path, self.regs, path)
        # A cut by name alone gets exactly these wrong.
        real = self.regmap._cut
        self.regmap._cut = lambda inst, windows: real(
            inst, [(name, 0, 1 << 64) for name, _, _ in windows]
        )
        self.regmap._header_paths.cache_clear()
        try:
            by_name = [row.path for row in self.regmap._header_paths()]
        finally:
            self.regmap._cut = real
            self.regmap._header_paths.cache_clear()
        wrong = [old.path for old, new in zip(self.rows, by_name) if old.path != new]
        self.assertEqual(len(wrong), 14)
        self.assertEqual(
            {path.split("/")[0] for path in wrong},
            {"smc_uart_wrap", "smc_pwm", "smc_misc_wrap"},
        )

    def test_shared_addresses_are_the_i3c_data_ports(self):
        shared = [row for row in self.rows if len(self.model.at(row.inst.addr)) > 1]
        self.assertEqual(len(shared), 14)
        for row in shared:
            leaf = row.parts[-1]
            self.assertIn(leaf, ("TX_DATA_PORT", "RX_DATA_PORT"), row.path)
            self.assertTrue(row.inst.symbol.endswith("_PIOCONTROL_" + leaf), row.path)

    def test_field_records_are_the_model_fields(self):
        fields = 0
        for row in self.rows:
            reg = self.regs[row.path]
            self.assertEqual(len(reg.fields), len(row.inst.fields), row.path)
            for got, spec in zip(reg.fields, row.inst.fields):
                fields += 1
                self.assertEqual(got.spec, spec, row.path)
                self.assertEqual(
                    (got.name, got.offset, got.width, got.reset, got.volatile),
                    (spec.name, spec.lsb, spec.width, spec.reset, spec.volatile),
                    row.path,
                )
                self.assertEqual(got.plain_rw, is_plain_rw(spec), f"{row.path}.{got.name}")
                self.assertEqual(got.static, has_static_reset(spec), f"{row.path}.{got.name}")
        self.assertEqual(fields, 9561)

    def test_a_symbol_the_path_does_not_give_back_raises(self):
        # A window that cuts a register name in two gives a path whose symbol is
        # not the register's: "A/B_C" and "A_B/C" are different symbols only at an
        # index, so plant an indexed name.
        real = self.regmap._cut

        def wrong(inst, windows):
            files, leaf = real(inst, windows)
            if inst.symbol == "SMC_CPU_CTRL_SCRATCH_3_":
                return files, "SCRATCH_4_"
            return files, leaf

        self.regmap._cut = wrong
        self.regmap._header_paths.cache_clear()
        try:
            with self.assertRaises(RuntimeError) as caught:
                self.regmap._header_paths()
        finally:
            self.regmap._cut = real
            self.regmap._header_paths.cache_clear()
        self.assertIn("SMC_CPU_CTRL_SCRATCH_3__REG_ADDR", str(caught.exception))

    def rebuilt_from(self, header, model=None):
        """The error ``_header_paths`` raises on a planted header and model."""
        real = self.regmap._smc_reg_module, self.regmap._model
        self.regmap._smc_reg_module = lambda: header
        if model is not None:
            self.regmap._model = lambda: model
        self.regmap._header_paths.cache_clear()
        try:
            with self.assertRaises(RuntimeError) as caught:
                self.regmap._header_paths()
        finally:
            self.regmap._smc_reg_module, self.regmap._model = real
            self.regmap._header_paths.cache_clear()
        self.assertEqual(self.regmap._header_paths(), self.rows)
        return str(caught.exception)

    def test_a_register_without_a_path_raises(self):
        # The model has a register the list of ``*_REG_ADDR`` names does not.
        header = types.ModuleType("smc_reg")
        for name, value in vars(self.header).items():
            if name != "SMC_CPU_CTRL_SCRATCH_3__REG_ADDR":
                setattr(header, name, value)
        message = self.rebuilt_from(header)
        self.assertIn("1 register path(s) cannot be rebuilt", message)
        self.assertIn("3250 registers in the header, 3249 of them have a path", message)

    def test_two_registers_at_one_path_raise(self):
        # A block "telemetry_receiver" with a register CTRL beside the arrayed
        # block "telemetry_receiver[0..2]": its path is the unindexed path of
        # element 0's CTRL. The planted block is put past the end of the wrapper,
        # which is widened to hold it, so the elements keep their cut.
        unit = "SMC_TELEMETRY_RECEIVER_WRAP"
        wrap = self.model._window[unit]
        ctrl = self.model.by_symbol(unit + "_TELEMETRY_RECEIVER_0__CTRL")
        base, size = wrap.end, 0x100
        block = unit + "_TELEMETRY_RECEIVER"
        planted = dataclasses.replace(ctrl, symbol=block + "_CTRL", addr=base)
        windows = tuple(w for w in self.model.windows if w is not wrap) + (
            Window(unit, wrap.base, wrap.size + size, wrap.kind),
            Window(block, base, size, "addrmap"),
        )
        model = RegModel(self.model.name, windows, self.model.registers + (planted,), {})
        header = types.ModuleType("smc_reg")
        for name, value in vars(self.header).items():
            setattr(header, name, value)
        setattr(header, planted.symbol + "_REG_ADDR", base)
        message = self.rebuilt_from(header, model)
        self.assertIn("1 register path(s) cannot be rebuilt", message)
        self.assertIn(
            "smc_telemetry_receiver_wrap/telemetry_receiver/CTRL: "
            "two registers of the header rebuild to this path",
            message,
        )


if __name__ == "__main__":
    unittest.main()
