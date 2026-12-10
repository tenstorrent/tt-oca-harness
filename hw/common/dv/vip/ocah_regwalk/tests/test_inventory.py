# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The model over the committed SMC and SEP headers, against the headers and the SEP walk.

The SEP walk in ``hw/sys/sep/dv/cocotb/env/sep_reg_meta.py`` takes its inventory,
resets and masks from the model, which binds an instance to its type through
``_REG_TYPE``. The walk is held here to the two exports of the same header it does
not read: the ctypes bitfield structs and the ``_REG_DEFAULT`` symbols.
"""

import importlib.util
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[6]
sys.path.insert(0, str(REPO / "hw" / "common" / "dv" / "vip"))
sys.path.insert(0, str(REPO / "hw" / "sys" / "sep" / "dv" / "cocotb" / "env"))

from ocah_regwalk import load_model, reg_masks, reset_reason  # noqa: E402

SMC = REPO / "hw" / "sys" / "smc" / "regs" / "gen" / "py" / "smc_reg.py"
SEP = REPO / "hw" / "sys" / "sep" / "regs" / "gen" / "py" / "sep_reg.py"
WORD = 0xFFFF_FFFF


def header(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class HeaderAgreement(unittest.TestCase):
    """Facts the model must reproduce from the header it was read from."""

    def check(self, path: Path):
        module = header(path)
        model = load_model(module)
        ns = vars(module)
        addr_symbols = [n for n in ns if n.endswith("_REG_ADDR")]
        self.assertEqual(len(model.registers), len(addr_symbols))
        self.assertEqual(len(model.blocks), sum(n.endswith("_REG_MAP_BASE_ADDR") for n in ns))
        self.assertEqual(len(model.types), sum(n.endswith("_REG_FIELDS") for n in ns))
        for reg in model.registers:
            self.assertEqual(reg.addr, ns[reg.symbol + "_REG_ADDR"])
            self.assertEqual(reg.offset, ns[reg.symbol + "_REG_OFFSET"])
            self.assertTrue(model.block(reg.block).contains(reg.addr), reg.symbol)
            holders = [w for w in model.windows if w.contains(reg.addr)]
            self.assertIn(reg.addr - reg.offset, [w.base for w in holders], reg.symbol)
            default = ns.get(reg.type_name + "_REG_DEFAULT")
            if default is None:
                self.assertGreater(reg.width, 64, reg.symbol)
            else:
                self.assertEqual(reg.reset, default, reg.symbol)
            self.assertLessEqual(reg_masks(reg).storage.bit_length(), reg.width, reg.symbol)
        return model

    def test_smc(self):
        model = self.check(SMC)
        self.assertEqual(model.top.name, "SMC_TOP")
        ports = model.at(model.by_symbol("OCA_I3C_WRAP_I3C_CSR_0__PIOCONTROL_TX_DATA_PORT").addr)
        self.assertEqual(len(ports), 2)
        with self.assertRaises(LookupError):
            model.by_addr(ports[0].addr)
        self.assertEqual(model.array_count("OCA_I3C_WRAP_I3C_CSR"), 6)
        scratch = model.by_symbol("SMC_MISC_WRAP_SCRATCH_COLD_WARM_SCRATCH_0_")
        self.assertEqual(
            (scratch.block, scratch.name, scratch.index),
            ("SMC_MISC_WRAP_SCRATCH_COLD_WARM", "SCRATCH_0_", 0),
        )

    def test_sep(self):
        model = self.check(SEP)
        self.assertEqual(model.top.name, "SEP_TOP")
        self.assertEqual(model.array_count("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL"), 16)
        self.assertEqual(model.array_count("OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL"), 32)
        attrs = model.by_symbol(
            "SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_3__REGION_REGION_ATTRS"
        )
        self.assertEqual(
            (attrs.block, attrs.name, attrs.index),
            ("SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_3_", "REGION_REGION_ATTRS", None),
        )
        self.assertEqual(attrs.field("valid").lsb, 63)
        self.assertEqual(model.block("KM_MAILBOX_SEP").size, 0x1C)


class SepWalkInventory(unittest.TestCase):
    """The walk sep_reg_meta.py builds from the model, against the header's other exports.

    The walk takes every row from the field records. The same header also emits
    a ctypes bitfield struct and a ``_REG_DEFAULT`` per register type, generated
    on their own path, so they are the second source these tests hold the walk to.
    """

    @classmethod
    def setUpClass(cls):
        import sep_reg_meta

        cls.meta = sep_reg_meta
        cls.walk = sep_reg_meta.iter_register_walk()
        cls.model = load_model(SEP)
        cls.by_addr = {reg.addr: reg for reg in cls.model.registers}
        cls.ns = vars(sep_reg_meta.sep_reg)

    def test_counts(self):
        """Every instance of the header is in the inventory; nothing is dropped."""
        walk = self.walk
        self.assertEqual((walk.export, walk.inventory, walk.nometa), (2128, 2128, 0))
        self.assertEqual(len(self.model.registers), walk.export)
        self.assertEqual(len(self.by_addr), walk.export)
        self.assertEqual({info.addr for info in walk.regs}, set(self.by_addr))

    def test_masks_agree_with_the_ctypes_structs(self):
        """Storage and software-usable masks equal the ones the bitfield struct gives.

        The struct lists the fields from bit 0 up and fills every gap below the
        highest field with an ``rsvd_N`` member, so its storage mask is every bit
        up to that field and its usable mask leaves out the reserved names. The
        header emits no struct for a register wider than 64 bits.
        """
        reserved = self.meta._RESERVED_FIELD_RE
        differ = []
        without = []
        for info in self.walk.regs:
            reg = self.by_addr[info.addr]
            struct = self.ns.get(reg.type_name + "_reg_t")
            if struct is None:
                without.append(reg)
                continue
            storage = usable = 0
            lsb = 0
            for name, _ctype, width in struct._fields_:
                bits = ((1 << width) - 1) << lsb
                storage |= bits
                if not reserved.match(name):
                    usable |= bits
                lsb += width
            got = (info.mask_all, info.mask)
            want = (storage & WORD, usable & WORD)
            if got != want:
                differ.append((f"{info.block}.{info.name}", got, want))
        self.assertEqual(differ, [])
        self.assertEqual(len(without), 30)
        self.assertTrue(all(reg.width > 64 for reg in without))

    def test_usable_masks_agree_with_the_shared_reserved_rule(self):
        """The walk's usable mask equals ``reg_masks`` except where the reserved rules differ.

        The ctypes comparison above applies the walk's own reserved-name rule to
        both sides, so it cannot catch a field that rule misses. ``reg_masks``
        applies ``RESERVED_NAME``, which also matches a numbered name such as
        ENTROPY_SOURCE.CTRL ``RSVD0`` (bit 0) that the walk keeps software-usable.
        """
        differ = []
        for info in self.walk.regs:
            want = reg_masks(self.by_addr[info.addr]).sw_usable & WORD
            if info.mask != want:
                differ.append((f"{info.block}.{info.name}", info.mask, want))
        self.assertEqual([d[0] for d in differ], ["ENTROPY_SOURCE.CTRL"])
        _name, got, want = differ[0]
        self.assertEqual(got, want | 1)

    def test_resets_agree_with_reg_default(self):
        """The assembled field resets equal ``_REG_DEFAULT`` wherever the header emits one.

        The header emits none for a register wider than 64 bits; those 30 take
        their reset from the field records alone.
        """
        without = []
        for info in self.walk.regs:
            reg = self.by_addr[info.addr]
            default = self.ns.get(reg.type_name + "_REG_DEFAULT")
            if default is None:
                without.append(reg)
                continue
            self.assertEqual(info.reset, default & WORD, reg.symbol)
        self.assertEqual(len(without), 30)
        self.assertTrue(all(reg.width > 64 for reg in without))

    def test_access_shapes_match_the_reset_arms(self):
        """The access shapes the walk pins are the ones the shared reset arms give."""
        regs = [self.by_addr[info.addr] for info in self.walk.regs]
        hw_driven = sorted(
            f"{r.block}.{r.name}"
            for r in regs
            if reset_reason(r) == "sw=r with no declared reset; hardware drives the value"
        )
        expected = sorted(f"{i.block}.{i.name}" for i in self.walk.regs if i.access.hw_driven)
        self.assertEqual(hw_driven, expected)
        self.assertEqual(len(expected), 30)
        write_only = [r for r in regs if reset_reason(r) == "sw=w; a read does not return storage"]
        self.assertEqual(len(write_only), 556)
        self.assertEqual(len(write_only), sum(i.access.write_only for i in self.walk.regs))


if __name__ == "__main__":
    unittest.main()
