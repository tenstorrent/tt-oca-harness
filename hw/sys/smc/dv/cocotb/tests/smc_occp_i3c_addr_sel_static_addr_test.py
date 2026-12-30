# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""With unprogrammed identifier slots the target answers at the ADDR_SEL strap fallback address.

``interfaces.adoc``, Address selection: a zero eFuse identifier slot makes the ROM form the
address ``{CHIPLET_TYPE[1:0], 1'b0, ADDR_SEL[3:0]}`` from the ``ADDR_SEL`` straps (strap pins
``CHIP_ID[3:0]``), for I2C and I3C slots alike. ``+occp_addr_sel=<n>`` pins the straps and
``+occp_i3c_strap_static_addr`` publishes that address to the controller, which assigns it with
SETDASA and runs the ``occp_sanity`` exchange there. The leaf is enrolled at three strap values
(0x9, 0xE, 0xA), which give strap bits 0, 1 and 2 three different columns; each run compares
the bus address, the target's I3C registers and its I2C ``ADDRESS0`` and ``MASK0`` with the
value of its own strap setting.

Not compared: an I2C transfer on the bus at the fallback address (the address and its mask are
read from ``TARGET_ID`` only; ``ADDRESS1``, ``MASK1`` and the target enable are not compared
or read), ADDR_SEL values
other than the enrolled ones, ``ADDR_SEL[3]`` at 0, and a chiplet type other than the 0 this
bench builds.
"""

from __future__ import annotations

import cocotb
from smc_dual_base_test import SmcDualHarness, dual_test
from smc_occp_addr_sel_checks import (
    check_i2c_target_ids,
    check_i3c_static_registers,
    check_strap_fallback_premises,
    pinned_addr_sel,
)
from smc_occp_i3c_bus_decoder import (
    CCC_SETDASA,
    Verdicts,
    read_target_device_addrs,
    start_decoder,
)
from smc_occp_rom_only_test import run_occp_rom_only

CASE = "smc_occp_i3c_addr_sel_static_addr_test"
REQUIRED_EVIDENCE = (
    "CHK-OCCP-SANITY",
    "CHK-ADDRSEL-STRAPS",
    "CHK-ADDRSEL-SLOTS-UNPROGRAMMED",
    "CHK-ADDRSEL-CHIPLET-TYPE",
    "CHK-ADDRSEL-I3C-STATIC-REG",
    "CHK-ADDRSEL-I3C-SETDASA-ACK",
    "CHK-ADDRSEL-I3C-DA",
    "CHK-ADDRSEL-I2C-TARGET-ID",
    "CHK-I3C-BUS-RECORD",
    "CHK-I3C-NO-ENTDAA",
)


@dual_test(REQUIRED_EVIDENCE)
async def smc_occp_i3c_addr_sel_static_addr_test(harness: SmcDualHarness) -> None:
    addr_sel = pinned_addr_sel(CASE)
    decoders = []

    async def watch_bus(_dut_csr, _bfm_csr) -> None:
        decoders.append(start_decoder(harness.dut))

    result = await run_occp_rom_only(harness, case=CASE, before_release=watch_bus)
    decoder = decoders[0]
    await decoder.finish()
    verdicts = Verdicts(CASE)

    i3c_addr, i2c_addr = await check_strap_fallback_premises(
        verdicts, harness, result.dut_csr, addr_sel
    )
    await check_i3c_static_registers(verdicts, result.dut_csr, i3c_addr)

    setdasa = decoder.with_ccc(CCC_SETDASA)
    verdicts.check(
        "CHK-ADDRSEL-I3C-SETDASA-ACK",
        any(rec.address == i3c_addr and rec.acked for rec in setdasa)
        and all(rec.address == i3c_addr for rec in setdasa)
        and harness.published_i3c_addr == i3c_addr,
        f"bus CCC 0x87 records: {[rec.describe() for rec in setdasa]}; published address "
        f"{harness.published_i3c_addr:#04x}; need an acknowledged one to the ADDR_SEL "
        f"{addr_sel:#x} fallback address {i3c_addr:#04x} and none to another address",
    )

    addrs = await read_target_device_addrs(result.dut_csr)
    valid = {ch: da for ch, (da, ok) in addrs.items() if ok}
    verdicts.check(
        "CHK-ADDRSEL-I3C-DA",
        len(valid) == 1 and next(iter(valid.values())) == i3c_addr,
        "target STBY_CR_DEVICE_ADDR: "
        + ", ".join(
            f"I3C{ch} DA={da:#04x} valid={int(ok)}" for ch, (da, ok) in sorted(addrs.items())
        )
        + f"; exactly one channel must hold a valid DA, equal to {i3c_addr:#04x}",
    )
    await check_i2c_target_ids(verdicts, result.dut_csr, i2c_addr)
    verdicts.check_no_entdaa(decoder)

    cocotb.log.info("%s bus CCCs: %s", CASE, decoder.summary())
    verdicts.raise_on_failure()
    cocotb.log.info("%s PASS (ADDR_SEL %#x, address %#04x)", CASE, addr_sel, i3c_addr)
