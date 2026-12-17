# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Checks shared by the ADDR_SEL strap fallback address leaves of the dual-SMC top.

The expected addresses come from ``interfaces.adoc``, Address selection: with an eFuse
identifier slot at zero the ROM forms ``{CHIPLET_TYPE[1:0], 1'b0, ADDR_SEL[3:0]}``; an I2C
value outside 0x08 through 0x77 is replaced with 0x55. The observed side of every compare is
read from the target over its own AXI port or from the resolved bus; the expected side comes
from the strap value the testlist entry pins (``+occp_addr_sel``, ``harness.addr_sel``), which
are bench values.

``hw/ip/i2c/regs/i2c.rdl``, ``TARGET_ID``: the I2C target answers when the 7-bit address
matches ``ADDRESS0 & MASK0``. Read as a compare on the address bits that are set in ``MASK0``,
this makes 0x7F the only mask that matches one address. No document states the mask value the
ROM writes; the 0x7F is derived from that sentence and from "select the address of one die".
The target enable of the I2C instances is not read.
"""

from __future__ import annotations

import cocotb
from smc_occp_dual_defs import (
    STRAPS_LO_ADDR,
    addr_sel_from_straps_lo,
    occp_i2c_address,
    occp_i3c_fallback_address,
)
from smc_occp_i3c_bus_decoder import _DEVICE_ADDR, Verdicts
from smc_reg import (
    SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_0__REG_ADDR,
    SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_1__REG_ADDR,
    SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_3__REG_ADDR,
    SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_6__REG_ADDR,
    SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_7__REG_ADDR,
    SMC_I2C_WRAP_I2C_0__TARGET_ID_REG_ADDR,
    SMC_I2C_WRAP_I2C_1__TARGET_ID_REG_ADDR,
    SMC_MISC_WRAP_CHIP_CONFIG_CHIPLET_TYPE_REG_ADDR,
)

# The identifier slots the ROM reads: I3C controllers 0, 1, 3 and I2C controllers 0, 1.
_ID_SLOTS = {
    0: SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_0__REG_ADDR,
    1: SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_1__REG_ADDR,
    3: SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_3__REG_ADDR,
    6: SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_6__REG_ADDR,
    7: SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_7__REG_ADDR,
}
_I2C_TARGET_ID = {
    0: SMC_I2C_WRAP_I2C_0__TARGET_ID_REG_ADDR,
    1: SMC_I2C_WRAP_I2C_1__TARGET_ID_REG_ADDR,
}
# STBY_CR_DEVICE_ADDR: STATIC_ADDR is bits 6:0, STATIC_ADDR_VALID is bit 15.
_STATIC_ADDR_MASK = 0x7F
_STATIC_ADDR_VALID = 1 << 15
# TARGET_ID: ADDRESS0 is bits 6:0 and MASK0 bits 13:7. ADDRESS1 and MASK1 are not compared.
_ADDRESS0_MASK = 0x7F
_MASK0_SHIFT = 7
_MASK0_FULL = 0x7F
# MIPI I3C Basic reserves 0x00 through 0x07 for a target address.
_I3C_ADDR_MIN = 0x08
_I3C_ADDR_MAX = 0x7D


def pinned_addr_sel(case: str) -> int:
    value = cocotb.plusargs.get("occp_addr_sel")
    if value is None:
        raise AssertionError(f"{case} requires +occp_addr_sel=<n> in its testlist entry")
    return int(str(value), 0)


async def check_strap_fallback_premises(
    verdicts: Verdicts, harness, dut_csr, addr_sel: int
) -> tuple[int, int]:
    """Judge the stimulus the fallback rests on; return the expected (I3C, I2C) addresses."""
    straps_lo = await dut_csr.read("TARGET_STRAPS_LO", STRAPS_LO_ADDR)
    read_sel = addr_sel_from_straps_lo(straps_lo)
    verdicts.check(
        "CHK-ADDRSEL-STRAPS",
        read_sel == addr_sel == harness.addr_sel,
        f"target STRAPS_LO={straps_lo:#010x} gives ADDR_SEL {read_sel:#x} from bits 23, 15, "
        f"12, 11; +occp_addr_sel pins {addr_sel:#x} and the harness forced "
        f"{harness.addr_sel:#x}",
    )
    slots = {
        slot: await dut_csr.read(f"EFUSE_I2C_I3C_ID_{slot}", addr, length=8)
        for slot, addr in _ID_SLOTS.items()
    }
    verdicts.check(
        "CHK-ADDRSEL-SLOTS-UNPROGRAMMED",
        all(word == 0 for word in slots.values()),
        "target eFuse I2C_I3C_ID "
        + ", ".join(f"slot{s}={v:#x}" for s, v in sorted(slots.items()))
        + "; every slot the ROM reads must be 0 for the strap fallback to apply",
    )
    chiplet_type = await dut_csr.read(
        "TARGET_CHIPLET_TYPE", SMC_MISC_WRAP_CHIP_CONFIG_CHIPLET_TYPE_REG_ADDR
    )
    i3c_addr = occp_i3c_fallback_address(addr_sel, chiplet_type)
    i2c_addr = occp_i2c_address(addr_sel, chiplet_type)
    verdicts.check(
        "CHK-ADDRSEL-CHIPLET-TYPE",
        chiplet_type == 0 and _I3C_ADDR_MIN <= i3c_addr <= _I3C_ADDR_MAX and i2c_addr == i3c_addr,
        f"target CHIP_CONFIG.CHIPLET_TYPE={chiplet_type:#x} (this bench builds type 0, the "
        f"value the harness uses for the published address); fallback address "
        f"{{CHIPLET_TYPE[1:0], 0, ADDR_SEL}} = {i3c_addr:#04x}, I2C value {i2c_addr:#04x}; "
        f"the address must lie in {_I3C_ADDR_MIN:#04x}..{_I3C_ADDR_MAX:#04x}",
    )
    return i3c_addr, i2c_addr


async def check_i3c_static_registers(verdicts: Verdicts, dut_csr, i3c_addr: int) -> None:
    """The ROM programs the fallback address, valid, into every I3C target instance it starts."""
    words = {
        channel: await dut_csr.read(f"I3C{channel}_DEVICE_ADDR_STATIC", addr)
        for channel, addr in _DEVICE_ADDR.items()
    }
    verdicts.check(
        "CHK-ADDRSEL-I3C-STATIC-REG",
        all(
            word & _STATIC_ADDR_MASK == i3c_addr and word & _STATIC_ADDR_VALID
            for word in words.values()
        ),
        "target STBY_CR_DEVICE_ADDR "
        + ", ".join(f"I3C{ch}={word:#010x}" for ch, word in sorted(words.items()))
        + f"; STATIC_ADDR must be {i3c_addr:#04x} with STATIC_ADDR_VALID on all three",
    )


async def check_i2c_target_ids(verdicts: Verdicts, dut_csr, i2c_addr: int) -> None:
    """ADDRESS0 of I2C targets 0 and 1 is the fallback value, matched on all seven bits."""
    words = {
        channel: await dut_csr.read(f"I2C{channel}_TARGET_ID", addr)
        for channel, addr in _I2C_TARGET_ID.items()
    }
    verdicts.check(
        "CHK-ADDRSEL-I2C-TARGET-ID",
        all(
            word & _ADDRESS0_MASK == i2c_addr
            and (word >> _MASK0_SHIFT) & _MASK0_FULL == _MASK0_FULL
            for word in words.values()
        ),
        "target TARGET_ID "
        + ", ".join(f"I2C{ch}={word:#010x}" for ch, word in sorted(words.items()))
        + f"; ADDRESS0 must be {i2c_addr:#04x} and MASK0 {_MASK0_FULL:#04x} on both",
    )
