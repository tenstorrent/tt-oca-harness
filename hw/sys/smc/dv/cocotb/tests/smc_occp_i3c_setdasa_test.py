# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""OCCP over I3C at the target's eFuse static address, assigned with SETDASA.

The testbench programs one static address into the target's I3C eFuse slots 0, 1 and 3 and
publishes it in controller scratch 4 byte 2; the controller firmware assigns it with SETDASA
instead of ENTDAA and runs the occp_sanity exchange against it. The leaf grades the exchange
as smc_occp_sanity_test does, then the address from the target and the bus.
"""

from __future__ import annotations

import cocotb
from smc_dual_base_test import SmcDualHarness, dual_test
from smc_occp_i3c_bus_decoder import (
    CCC_SETDASA,
    Verdicts,
    read_efuse_i3c_slots,
    read_target_device_addrs,
    require_i3c_static_addr,
    start_decoder,
)
from smc_occp_rom_only_test import run_occp_rom_only

CASE = "smc_occp_i3c_setdasa_test"
REQUIRED_EVIDENCE = (
    "CHK-OCCP-SANITY",
    "CHK-I3C-SA-RANGE",
    "CHK-I3C-SA-SLOTS",
    "CHK-I3C-DA-ONE-VALID",
    "CHK-I3C-DA-EQ-SA",
    "CHK-I3C-SETDASA-SEEN",
    "CHK-I3C-BUS-RECORD",
    "CHK-I3C-NO-ENTDAA",
)


@dual_test(REQUIRED_EVIDENCE)
async def smc_occp_i3c_setdasa_test(harness: SmcDualHarness) -> None:
    decoders = []

    async def watch_bus(_dut_csr, _bfm_csr) -> None:
        decoders.append(start_decoder(harness.dut))

    result = await run_occp_rom_only(harness, case=CASE, before_release=watch_bus)
    decoder = decoders[0]
    await decoder.finish()
    static_addr = require_i3c_static_addr(harness, CASE)
    verdicts = Verdicts(CASE)

    verdicts.check_static_addr_range(static_addr)

    slots = await read_efuse_i3c_slots(result.dut_csr)
    verdicts.check(
        "CHK-I3C-SA-SLOTS",
        len(set(slots.values())) == 1 and all(v == static_addr for v in slots.values()),
        "target eFuse I2C_I3C_ID "
        + ", ".join(f"slot{s}={v:#x}" for s, v in sorted(slots.items()))
        + f"; programmed static address {static_addr:#04x}",
    )

    addrs = await read_target_device_addrs(result.dut_csr)
    valid = {ch: da for ch, (da, ok) in addrs.items() if ok}
    listing = ", ".join(
        f"I3C{ch} DA={da:#04x} valid={int(ok)}" for ch, (da, ok) in sorted(addrs.items())
    )
    verdicts.check(
        "CHK-I3C-DA-ONE-VALID",
        len(valid) == 1,
        f"target STBY_CR_DEVICE_ADDR: {listing}; exactly one channel must hold a valid DA",
    )
    efuse_addr = next(iter(slots.values())) & 0x7F
    verdicts.check(
        "CHK-I3C-DA-EQ-SA",
        len(valid) == 1 and next(iter(valid.values())) == static_addr == efuse_addr,
        f"valid target DA {sorted(valid.values())} against stimulus address "
        f"{static_addr:#04x} and eFuse slot readback {efuse_addr:#04x}",
    )

    setdasa = decoder.with_ccc(CCC_SETDASA)
    verdicts.check(
        "CHK-I3C-SETDASA-SEEN",
        any(rec.address == static_addr and rec.acked for rec in setdasa),
        f"bus CCC 0x87 records: {[rec.describe() for rec in setdasa]}; need one to "
        f"{static_addr:#04x} that the target ACKs",
    )
    verdicts.check_no_entdaa(decoder)

    cocotb.log.info("%s bus CCCs: %s", CASE, decoder.summary())
    verdicts.raise_on_failure()
    cocotb.log.info("%s PASS", CASE)
