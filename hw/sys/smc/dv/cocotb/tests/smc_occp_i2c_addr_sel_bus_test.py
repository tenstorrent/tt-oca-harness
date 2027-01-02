# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""On the I2C bus the target answers its strap fallback address and no other fallback address.

``interfaces.adoc``, Address selection: with an eFuse identifier slot at zero the ROM forms
the address ``{CHIPLET_TYPE[1:0], 1'b0, ADDR_SEL[3:0]}``, an I2C value outside 0x08 through
0x77 is replaced with 0x55, and the four ``ADDR_SEL`` straps (strap pins ``CHIP_ID[3:0]``)
"select the address of one die among identical dies". For chiplet type 0 the sixteen strap
values give nine addresses: 0x08 through 0x0F and 0x55.

``+occp_addr_sel=<n>`` pins the target's straps and ``+BOOT_I2C`` puts the controller on I2C.
The controller image ``occp_i2c_addr_probe`` sends, on one I2C channel of its choice:
a GetVersion to the fallback address of n, one write transfer to each of the eight other
fallback addresses, a GetVersion to the fallback address of n again, and a WriteData of its
verdict to target scratch 0.

Compared on the bus, from the resolved SCL and SDA of the dual top and the two pad output
enables behind SDA: an address byte to the fallback address of n is acknowledged with the
target pulling SDA before the first probe and again after the last one, and every address
byte to another fallback address ends with SDA high. A probe that is not acknowledged because
the target is off the bus, or because the bus is stuck, fails the acknowledge after the last
probe and the WriteData that follows it.

Bench premises: the dual top has no I2C VIP, so the only controller is the second SMC; the
"target pulls" side is the target's I2C SDA output enable where it enters the padring, not
the pad cell; the channel is the controller firmware's seeded choice and one run covers one
channel. Not compared: an address outside the nine fallback addresses, a 10-bit address,
a read transfer to another die's address.
"""

from __future__ import annotations

import cocotb
from smc_dual_base_test import SmcDualHarness, dual_test
from smc_occp_addr_sel_checks import (
    check_i2c_target_ids,
    check_strap_fallback_premises,
    pinned_addr_sel,
)
from smc_occp_dual_defs import (
    I2C_PROBE_SLOT_VALID,
    SCRATCH_I2C_PROBE_SLOTS,
    occp_i2c_address,
    occp_i2c_static_addresses,
)
from smc_occp_i2c_bus_decoder import start_i2c_decoder
from smc_occp_i3c_bus_decoder import Verdicts
from smc_occp_rom_only_test import run_occp_rom_only

CASE = "smc_occp_i2c_addr_sel_bus_test"
_SLOTS_PER_WORD = 4
REQUIRED_EVIDENCE = (
    "CHK-OCCP-SANITY",
    "CHK-ADDRSEL-STRAPS",
    "CHK-ADDRSEL-SLOTS-UNPROGRAMMED",
    "CHK-ADDRSEL-CHIPLET-TYPE",
    "CHK-ADDRSEL-I2C-TARGET-ID",
    "CHK-ADDRSEL-I2C-PROBES-PUBLISHED",
    "CHK-I2C-BUS-RECORD",
    "CHK-ADDRSEL-I2C-BUS-ACK",
    "CHK-ADDRSEL-I2C-BUS-NACK",
)


def probe_words(addresses: tuple[int, ...]) -> tuple[int, ...]:
    """Pack the probe addresses into the controller's probe scratch words."""
    assert len(addresses) <= _SLOTS_PER_WORD * len(SCRATCH_I2C_PROBE_SLOTS), addresses
    words = [0] * len(SCRATCH_I2C_PROBE_SLOTS)
    for slot, address in enumerate(addresses):
        words[slot // _SLOTS_PER_WORD] |= (I2C_PROBE_SLOT_VALID | address) << (
            8 * (slot % _SLOTS_PER_WORD)
        )
    return tuple(words)


def check_bus(verdicts: Verdicts, records: list, own_addr: int, probes: tuple[int, ...]) -> list:
    """Judge the address bytes of the run; return the channels that carried one."""
    channels = sorted({rec.channel for rec in records})
    probe_recs = [rec for rec in records if rec.address in probes]
    own_acks = [rec for rec in records if rec.address == own_addr and rec.target_acked]
    first_probe = min((rec.time_ns for rec in probe_recs), default=None)
    last_probe = max((rec.time_ns for rec in probe_recs), default=None)
    acked_before = [
        rec for rec in own_acks if first_probe is not None and rec.time_ns < first_probe
    ]
    acked_after = [rec for rec in own_acks if last_probe is not None and rec.time_ns > last_probe]
    verdicts.check(
        "CHK-ADDRSEL-I2C-BUS-ACK",
        len(channels) == 1 and bool(acked_before) and bool(acked_after),
        f"channels with an address byte: {channels} (need one); address bytes to "
        f"{own_addr:#04x} acknowledged with the target pulling SDA: {len(acked_before)} before "
        f"the first probe, {len(acked_after)} after the last probe (need one each); first "
        f"{acked_before[0].describe() if acked_before else 'none'}; last "
        f"{acked_after[-1].describe() if acked_after else 'none'}",
    )
    seen = {addr: [rec for rec in probe_recs if rec.address == addr] for addr in probes}
    strangers = [rec for rec in records if rec.address != own_addr and rec.address not in probes]
    verdicts.check(
        "CHK-ADDRSEL-I2C-BUS-NACK",
        all(recs and all(rec.nacked and not rec.read for rec in recs) for recs in seen.values())
        and not strangers,
        "probe address bytes on the bus: "
        + "; ".join(rec.describe() for rec in probe_recs)
        + f"; need at least one write address byte to each of {[f'{addr:#04x}' for addr in probes]}"
        ", each with SDA high at the ninth clock and the target pad released; address bytes "
        f"to any other address: {[rec.describe() for rec in strangers]} (need none)",
    )

    return channels


@dual_test(REQUIRED_EVIDENCE)
async def smc_occp_i2c_addr_sel_bus_test(harness: SmcDualHarness) -> None:
    addr_sel = pinned_addr_sel(CASE)
    if cocotb.plusargs.get("BOOT_I2C") is None:
        raise AssertionError(f"{CASE} requires +BOOT_I2C in its testlist entry")
    own_addr = occp_i2c_address(addr_sel)
    probes = tuple(addr for addr in occp_i2c_static_addresses() if addr != own_addr)
    words = probe_words(probes)
    decoders = []

    async def watch_bus(_dut_csr, _bfm_csr) -> None:
        decoders.append(start_i2c_decoder(harness.dut))

    verdicts = Verdicts(CASE)
    try:
        result = await run_occp_rom_only(
            harness,
            case=CASE,
            before_release=watch_bus,
            bfm_preload=tuple(zip(SCRATCH_I2C_PROBE_SLOTS, words)),
        )
    except AssertionError:
        # The exchange failed: log what the bus carried before the failure is raised.
        if decoders:
            await decoders[0].finish()
            verdicts.check_bus_record("CHK-I2C-BUS-RECORD", decoders[0])
            check_bus(verdicts, decoders[0].records, own_addr, probes)
            cocotb.log.info("%s bus address bytes: %s", CASE, decoders[0].summary())
        raise
    await decoders[0].finish()
    records = decoders[0].records

    _, i2c_addr = await check_strap_fallback_premises(verdicts, harness, result.dut_csr, addr_sel)
    await check_i2c_target_ids(verdicts, result.dut_csr, i2c_addr)

    read_back = [
        await result.bfm_csr.read(f"CTRL_I2C_PROBE_SLOTS_{index}", addr)
        for index, addr in enumerate(SCRATCH_I2C_PROBE_SLOTS)
    ]
    verdicts.check(
        "CHK-ADDRSEL-I2C-PROBES-PUBLISHED",
        harness.boot_i2c
        and own_addr == i2c_addr
        and own_addr not in probes
        and len(probes) == len(occp_i2c_static_addresses()) - 1
        and tuple(read_back) == words,
        f"controller boot interface {'I2C' if harness.boot_i2c else 'I3C'}; fallback address "
        f"of ADDR_SEL {addr_sel:#x} is {own_addr:#04x} (from the target's registers "
        f"{i2c_addr:#04x}); probe addresses {[f'{addr:#04x}' for addr in probes]}; controller "
        f"scratch 5 and 6 read {[f'{word:#010x}' for word in read_back]}, published "
        f"{[f'{word:#010x}' for word in words]}",
    )

    verdicts.check_bus_record("CHK-I2C-BUS-RECORD", decoders[0])
    channels = check_bus(verdicts, records, own_addr, probes)

    cocotb.log.info("%s bus address bytes: %s", CASE, decoders[0].summary())
    verdicts.raise_on_failure()
    cocotb.log.info(
        "%s PASS (ADDR_SEL %#x, address %#04x, I2C%d)", CASE, addr_sel, own_addr, channels[0]
    )
