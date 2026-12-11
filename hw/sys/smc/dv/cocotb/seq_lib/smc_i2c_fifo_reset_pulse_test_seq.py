# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The four I2C FIFO resets, pulsed against a measured fill level.

`smc_i2c_config_regblock_sweep_test` cycles the I2C configuration registers but
cannot express `FIFO_CTRL`: `i2c.rdl` makes all four of its fields `sw = w` with
`singlepulse`, so the generated contract pins no written value to read back and
the half-register cycle has nothing to drive.

This leaf pulses each one and checks it against the DUT rather than a readback,
on all three instances, with the block idle -- `CTRL.ENABLEHOST` and
`CTRL.ENABLETARGET` are left at their reset, so no engine drains what the
sequence puts in.

**Two of the four FIFOs can be filled from software, and those carry the strong
claim.** `i2c.rdl` maps `FMTRST` to the Controller TX FIFO and `TXRST` to the
Target TX FIFO, and both of those FIFOs have a software write port -- `FDATA`
and `TXDATA`. The push is not gated on either engine enable, so the sequence
fills each one, reads the level out of `HOST_FIFO_STATUS.FMTLVL` and
`TARGET_FIFO_STATUS.TXLVL`, pulses the reset and requires that level to have
gone to empty. The two fills are deliberately different depths, so a status
register that reported the other FIFO's level would fail the compare before any
reset was pulsed.

**The other two FIFOs are filled only by traffic on the wire.** `RXRST` resets
the Controller RX FIFO and `ACQRST` the Target RX FIFO: the controller receiving
from a remote target, or a remote controller writing to this block as a target.
Neither is reachable from the CSR port alone, and the leaves that drive the bus
own the protocol agent. Each is pulsed while the two software-fillable FIFOs
hold known, different levels, and **neither level may move**: a reset decode
that is not one-hot reaches the format or the target transmit FIFO and fails
the compare after the pulse. Whether either reset empties the FIFO it names is
not shown here; the SMC_VPLAN card for this test states the same limit.

The same one-hot check runs on the two resets that do carry the strong claim:
`FMTRST` must leave the target transmit level untouched, and `TXRST` must leave
the one byte the controller FIFO holds by then, so each reset is shown to reach
its own FIFO and no other.

`FIFO_CTRL` is write-only, so its readback cannot show that a field self-clears.
The release of `FMTRST` and `TXRST` is shown by effect: right after each pulse,
before any other write to `FIFO_CTRL`, one byte is pushed into that reset's FIFO
and its level must read 1. A later `FIFO_CTRL` write carries 0 in the field and
would clear a reset that had stayed asserted, so the push comes first. The
release of `RXRST` and `ACQRST` is not observable from the CSR port.
"""

from __future__ import annotations

import cocotb

from .smc_csr_seq_utils import SmcCsrSeq
from .smc_regblock_field_sweep_utils import RegInstance, reg_instances

_I2C = "SMC_TOP_SMC_I2C_WRAP_I2C_"


def _spec(register: str) -> tuple[str, str, str, str]:
    return (
        f"smc_i2c_wrap/i2c/{register}",
        f"{_I2C}{register}_BASE_ADDR",
        f"{_I2C}{register}_NUM",
        f"SMC_I2C_WRAP_I2C_{{index}}__{register}_REG_ADDR",
    )


_REGS = ("FIFO_CTRL", "FDATA", "TXDATA", "HOST_FIFO_STATUS", "TARGET_FIFO_STATUS")

# Bytes pushed into each software-fillable FIFO. The two depths differ so a
# status word that reported the other FIFO's level fails before a reset is
# pulsed, and the values are spread across the byte.
_FMT_FILL = (0xA5, 0x5A, 0x3C)
_TX_FILL = (0x11, 0x22, 0x44, 0x88, 0xF0)

# SEP_IN accesses one instance needs: the two baseline status reads, the eight
# fills, the two status reads that measure them, four pulses with both status
# registers read after each, the release proof after the FMTRST pulse and after
# the TXRST pulse (one push and the two status reads that measure it, each), and
# the two pulses with their status reads that empty the FIFOs again.
_ACCESSES_PER_INSTANCE = 2 + len(_FMT_FILL) + len(_TX_FILL) + 2 + 4 * 3 + 2 * 3 + 2 * 3


def _field_mask(inst: RegInstance, name: str) -> tuple[int, int]:
    for field in inst.reg.fields:
        if field.name == name:
            return field.mask, field.offset
    raise AssertionError(f"{inst.label}: the generated map declares no field named {name}")


class smc_i2c_fifo_reset_pulse_test_seq(SmcCsrSeq):
    """Pulse each I2C FIFO reset against a measured fill level."""

    def __init__(self, name: str = "smc_i2c_fifo_reset_pulse_test_seq") -> None:
        super().__init__(name)
        self.instances = 0
        self.emptied = 0
        self.undisturbed = 0
        self.released = 0

    # -- primitives ------------------------------------------------------

    async def _levels(self, host: RegInstance, target: RegInstance, label: str) -> dict[str, int]:
        out: dict[str, int] = {}
        for inst, names in ((host, ("FMTLVL", "RXLVL")), (target, ("TXLVL", "ACQLVL"))):
            word = await self.csr_read(f"{inst.label}:{label}", inst.addr)
            for name in names:
                mask, offset = _field_mask(inst, name)
                out[name] = (word & mask) >> offset
        return out

    async def _pulse(self, ctrl: RegInstance, field: str, index: int) -> None:
        mask, _offset = _field_mask(ctrl, field)
        await self.csr_write(f"I2C{index}:FIFO_CTRL:{field}", ctrl.addr, mask)

    def _require(self, got: dict[str, int], want: dict[str, int], index: int, what: str) -> None:
        for name, value in want.items():
            assert got[name] == value, (
                f"I2C instance {index} [{what}]: {name} reads {got[name]}, {value} was "
                f"expected; levels read {got}"
            )

    # -- body ------------------------------------------------------------

    async def body(self) -> None:
        await self.wait_fuse_sense_done()

        groups = {name: reg_instances(*_spec(name)) for name in _REGS}
        count = len(groups[_REGS[0]])
        assert count and all(len(group) == count for group in groups.values()), (
            "the generated map declares a different instance count for the I2C FIFO registers"
        )
        assert len(_FMT_FILL) != len(_TX_FILL), (
            "the two fills are the same depth, so a status word reporting the other FIFO's "
            "level would pass every compare below"
        )

        for index in range(count):
            ctrl = groups["FIFO_CTRL"][index]
            fdata = groups["FDATA"][index]
            txdata = groups["TXDATA"][index]
            host = groups["HOST_FIFO_STATUS"][index]
            target = groups["TARGET_FIFO_STATUS"][index]
            empty = {"FMTLVL": 0, "RXLVL": 0, "TXLVL": 0, "ACQLVL": 0}

            # The block is idle and every FIFO starts empty, so each level below
            # is one this sequence put there.
            self._require(await self._levels(host, target, "idle"), empty, index, "idle")

            fbyte, _offset = _field_mask(fdata, "FBYTE")
            for byte in _FMT_FILL:
                await self.csr_write(f"I2C{index}:FDATA:{byte:02x}", fdata.addr, byte & fbyte)
            data, _offset = _field_mask(txdata, "DATA")
            for byte in _TX_FILL:
                await self.csr_write(f"I2C{index}:TXDATA:{byte:02x}", txdata.addr, byte & data)

            filled = {
                "FMTLVL": len(_FMT_FILL),
                "RXLVL": 0,
                "TXLVL": len(_TX_FILL),
                "ACQLVL": 0,
            }
            self._require(await self._levels(host, target, "filled"), filled, index, "filled")

            # The two resets whose FIFOs software cannot fill: each must leave
            # both measured levels exactly where they are.
            for field in ("RXRST", "ACQRST"):
                await self._pulse(ctrl, field, index)
                self._require(
                    await self._levels(host, target, f"after_{field}"), filled, index, field
                )
                self.undisturbed += 1

            # FMTRST empties the controller transmit FIFO and leaves the target
            # transmit FIFO where it is.
            await self._pulse(ctrl, "FMTRST", index)
            after_fmt = dict(filled, FMTLVL=0)
            self._require(
                await self._levels(host, target, "after_FMTRST"), after_fmt, index, "FMTRST"
            )
            self.emptied += 1

            # FIFO_CTRL is write-only, so a read of it returns 0 whether or not a
            # field self-clears. The release of FMTRST is shown by its effect: a
            # FIFO whose reset stayed asserted takes no byte. The push comes before
            # any other FIFO_CTRL write, because that write carries 0 in FMTRST and
            # would clear a reset that had stayed asserted.
            await self.csr_write(f"I2C{index}:FDATA:after_FMTRST", fdata.addr, _FMT_FILL[0] & fbyte)
            fmt_one = dict(after_fmt, FMTLVL=1)
            self._require(
                await self._levels(host, target, "push_after_FMTRST"),
                fmt_one,
                index,
                "one byte pushed after the FMTRST pulse",
            )
            self.released += 1

            # TXRST empties the target transmit FIFO and leaves the byte the
            # controller FIFO now holds, so this pulse is shown to reach only its
            # own.
            await self._pulse(ctrl, "TXRST", index)
            after_tx = dict(fmt_one, TXLVL=0)
            self._require(await self._levels(host, target, "after_TXRST"), after_tx, index, "TXRST")
            self.emptied += 1

            # The release of TXRST, shown the same way and again before any other
            # FIFO_CTRL write.
            await self.csr_write(f"I2C{index}:TXDATA:after_TXRST", txdata.addr, _TX_FILL[0] & data)
            self._require(
                await self._levels(host, target, "push_after_TXRST"),
                dict(after_tx, TXLVL=1),
                index,
                "one byte pushed after the TXRST pulse",
            )
            self.released += 1

            # Leave the instance as it was found.
            await self._pulse(ctrl, "FMTRST", index)
            self._require(
                await self._levels(host, target, "restore_FMTRST"),
                dict(empty, TXLVL=1),
                index,
                "FMTRST restore",
            )
            await self._pulse(ctrl, "TXRST", index)
            self._require(
                await self._levels(host, target, "restore_TXRST"), empty, index, "TXRST restore"
            )
            self.instances += 1

        assert self.instances == count, f"{self.instances} of {count} I2C instances pulsed"
        assert self.emptied == 2 * count and self.undisturbed == 2 * count, (
            f"{self.emptied} FIFOs emptied and {self.undisturbed} left undisturbed over "
            f"{count} instances; each instance does two of each"
        )
        assert self.released == 2 * count, (
            f"{self.released} resets shown released over {count} instances; each instance shows two"
        )
        floor = count * _ACCESSES_PER_INSTANCE
        assert self.accesses >= floor, (
            f"the sequence issued {self.accesses} SEP_IN accesses; pulsing four resets on "
            f"{count} instances cannot have issued fewer than {floor}"
        )
        sb = getattr(getattr(self, "env", None), "scoreboard", None)
        assert sb is not None, (
            "no scoreboard on this sequence's env, so the CSR traffic cannot be "
            "corroborated independently of the sequence's own counter"
        )
        assert sb.sys_axi_checks_seen >= self.accesses, (
            f"the scoreboard checked only {sb.sys_axi_checks_seen} SEP_IN AXI item(s) but "
            f"this sequence issued {self.accesses}, so the traffic never reached it"
        )

        cocotb.log.info(
            "CHK-I2C-FIFO-RST-EMPTIES: on %d I2C instances FMTRST and TXRST each emptied "
            "the FIFO i2c.rdl names for it, from a level of %d and %d bytes that the "
            "sequence had put there through FDATA and TXDATA and measured in "
            "HOST_FIFO_STATUS and TARGET_FIFO_STATUS first; %d resets observed",
            self.instances,
            len(_FMT_FILL),
            len(_TX_FILL),
            self.emptied,
        )
        cocotb.log.info(
            "CHK-I2C-FIFO-RST-ONE-HOT: on %d I2C instances each of the four resets reached "
            "its own FIFO and no other -- RXRST and ACQRST left both measured levels "
            "exactly where they were, FMTRST left the target transmit level untouched "
            "while clearing the controller one, and TXRST cleared the target level and "
            "left the one byte the controller FIFO held; one byte pushed right after the "
            "FMTRST pulse and one right after the TXRST pulse, each before any other "
            "FIFO_CTRL write, raised FMTLVL and TXLVL to 1, so neither reset stayed "
            "asserted (%d releases observed); the release of RXRST and ACQRST is not observable from the "
            "CSR port",
            self.instances,
            self.released,
        )
