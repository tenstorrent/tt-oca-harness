# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A private write queued on I3C0 and I3C1 with no target to answer it.

An I3C controller with `HC_CONTROL.BUS_ENABLE` set but no command queued never
drives its bus. This leaf brings I3C0 and I3C1 up as the active controller --
the PIO queues running (`PIO_CONTROL.ENABLE`, `RS`), the bus enabled in PIO
mode and `PRESENT_STATE.AC_CURRENT_OWN` read back set -- programs DAT entry 0
with address 0x50 and queues one Immediate Data Transfer of one byte to that
entry. The buffer layout and bus timing stay at their reset values.

The command descriptor the `HCI_PORTS` command queue port takes is the HCI
one, carried here as the sequence's own field table (`CMD_ATTR`, `TID`,
`DEV_INDEX`, `DTT`, `WROC`, `TOC`).

Nothing on the single build answers that address, so the header is not
acknowledged. The response descriptor's `ERR_STATUS` reports an address NACK
as 0x5 and its `TID` echoes the command's. On I3C0 the bench also sees the
pad: the controller has to drive SDA low at least once during the transfer.

The I3C0 leg also samples the wrapper's pad-enable gates on every peripheral
clock. `hw/ip/i3ccore_wrap/doc/index.adoc` states that the wrapper turns the
core's bus levels into open-drain pad enables: SCL is driven only low (`scl_o`
tied low, `scl_oe_o` the inverse of the core's SCL level) and SDA is driven in
both directions while push-pull mode is selected (`sda_oe_o` is `sel_od_pp_o`
OR the inverse of `sda_o`). The SCL output enable must never be seen with the
SCL output level high while the controller pulls SCL low at least once, and
the SDA output enable must equal that OR on every sample.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

from .smc_addr_map import smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_i3c_to_fabric_test_seq import (
    I3C_HC_CONTROL_ENABLED,
    I3C_HC_CONTROL_RESET,
    _i3c_multifield_reg_from_rdl,
)


def _field(reg_name: str, field_name: str) -> int:
    return _i3c_multifield_reg_from_rdl(reg_name)[2][field_name]


RESP_READY = _field("PIO_INTR_STATUS", "RESP_READY_STAT")
RESP_READY_STAT_EN = _field("PIO_INTR_STATUS_ENABLE", "RESP_READY_STAT_EN")
PIO_RUN = _field("PIO_CONTROL", "ENABLE") | _field("PIO_CONTROL", "RS")
ACTIVE_CONTROLLER = _field("PRESENT_STATE", "AC_CURRENT_OWN")
#: HCI command descriptor, DWORD0: CMD_ATTR[2:0], TID[6:3], DEV_INDEX[20:16],
#: DTT[25:23] (immediate byte count), WROC[30], TOC[31]; DWORD1 carries the
#: immediate data bytes.
CMD_ATTR_IMMEDIATE = 0x1
CMD_TID_SHIFT = 3
CMD_DEV_INDEX_SHIFT = 16
CMD_DTT_SHIFT = 23
CMD_WROC = 1 << 30
CMD_TOC = 1 << 31
#: HCI response descriptor: ERR_STATUS[31:28], TID[27:24]; 0x5 is an address NACK.
RESP_ERR_SHIFT = 28
RESP_TID_SHIFT = 24
ERR_NACK = 0x5
#: HCI_PORTS word offsets of the command and response queue ports.
COMMAND_QUEUE_PORT = 0x0
RESPONSE_QUEUE_PORT = 0x4
#: The DAT entry the write addresses. Its low word is the HCI one
#: (`i3c_hci_pkg::i3c_dat_entry_t`): STATIC_ADDRESS[6:0], DYNAMIC_ADDRESS[22:16]
#: with its odd-parity bit at [23].
DAT_ENTRY = 0
TARGET_ADDR = 0x50
DATA_BYTE = 0xA5
DAT_ENTRY_LO = TARGET_ADDR | (TARGET_ADDR << 16) | (((bin(TARGET_ADDR).count("1") + 1) & 1) << 23)
POLL_LIMIT = 400
POLL_CYCLES = 50


def _reg(name: str, inst: int) -> int:
    return smc_indexed_addr(f"SMC_TOP_OCA_I3C_WRAP_I3C_CSR_{name}_BASE_ADDR", inst)


def _dat(inst: int, word: int) -> int:
    """Address of 32-bit ``word`` of DAT entry ``DAT_ENTRY`` on instance ``inst``."""
    return _reg("DAT", inst) + 8 * DAT_ENTRY + 4 * word


def _immediate_write(dev_index: int, tid: int, data: int) -> tuple[int, int]:
    """HCI Immediate Data Transfer of one byte to the target DAT entry ``dev_index`` names."""
    dword0 = (
        CMD_ATTR_IMMEDIATE
        | (tid << CMD_TID_SHIFT)
        | (dev_index << CMD_DEV_INDEX_SHIFT)
        | (1 << CMD_DTT_SHIFT)
        | CMD_WROC
        | CMD_TOC
    )
    return dword0, data & 0xFF


class smc_i3c_private_write_test_seq(SmcCsrSeq):
    """Queue one private write on I3C0 and I3C1 and read back its response."""

    def __init__(self, name: str = "smc_i3c_private_write_test_seq") -> None:
        super().__init__(name)
        self.responses: dict[int, int] = {}
        self.sda_low_cycles = 0
        self.scl_low_cycles = 0
        self.scl_high_drive_cycles = 0
        self.sda_gate_mismatches = 0
        self.pp_cycles = 0
        self.samples = 0

    @staticmethod
    def _bit(handle) -> int:
        value = handle.value
        assert value.is_resolvable, f"{handle._name} is not resolvable: {value}"
        return int(value)

    async def _sample_pads(self, stop: list[bool]) -> None:
        dut = cocotb.top
        while not stop[0]:
            await RisingEdge(dut.clk_periph_i)
            self.samples += 1
            self.sda_low_cycles += self._bit(dut.tb_i3c0_sda_dut_low)
            self.scl_low_cycles += self._bit(dut.tb_i3c0_scl_dut_low)
            self.scl_high_drive_cycles += self._bit(dut.tb_i3c0_scl_drive_high)
            pp = self._bit(dut.tb_i3c0_sda_pp_sel)
            self.pp_cycles += pp
            if self._bit(dut.tb_i3c0_sda_oe) != (pp | (1 - self._bit(dut.tb_i3c0_sda_out))):
                self.sda_gate_mismatches += 1

    async def _leg(self, inst: int) -> int:
        label = f"I3C{inst}"
        await self.csr_read(f"{label}_HC", _reg("HC_CONTROL", inst), expected=I3C_HC_CONTROL_RESET)
        pio_ctrl = await self.csr_read(f"{label}_PIO_CTRL_IDLE", _reg("PIO_CONTROL", inst))
        await self.csr_write(
            f"{label}_PIO_SE", _reg("PIO_INTR_STATUS_ENABLE", inst), RESP_READY_STAT_EN
        )
        await self.csr_write(f"{label}_PIO_RUN", _reg("PIO_CONTROL", inst), PIO_RUN)
        await self.csr_write(f"{label}_BUS_EN", _reg("HC_CONTROL", inst), I3C_HC_CONTROL_ENABLED)
        present = 0
        for _ in range(POLL_LIMIT):
            present = await self.csr_read(f"{label}_PRESENT", _reg("PRESENT_STATE", inst))
            if present & ACTIVE_CONTROLLER:
                break
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        assert present & ACTIVE_CONTROLLER, (
            f"{label}: PRESENT_STATE=0x{present:08x}; the controller did not take the bus after "
            f"HC_CONTROL.BUS_ENABLE was set"
        )
        await self.csr_write(f"{label}_DAT0_LO", _dat(inst, 0), DAT_ENTRY_LO)
        await self.csr_write(f"{label}_DAT0_HI", _dat(inst, 1), 0)
        await self.csr_read(f"{label}_DAT0_LO_RB", _dat(inst, 0), expected=DAT_ENTRY_LO)

        tid = inst + 1
        dword0, dword1 = _immediate_write(DAT_ENTRY, tid, DATA_BYTE)
        command_port = _reg("HCI_PORTS", inst) + COMMAND_QUEUE_PORT
        await self.csr_write(f"{label}_CMD0", command_port, dword0)
        await self.csr_write(f"{label}_CMD1", command_port, dword1)
        status = 0
        for _ in range(POLL_LIMIT):
            status = await self.csr_read(f"{label}_PIO_INTR", _reg("PIO_INTR_STATUS", inst))
            if status & RESP_READY:
                break
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        assert status & RESP_READY, (
            f"{label}: PIO_INTR_STATUS=0x{status:08x}; no response to a queued private write"
        )
        resp = await self.csr_read(f"{label}_RESP", _reg("HCI_PORTS", inst) + RESPONSE_QUEUE_PORT)
        err, resp_tid = (resp >> RESP_ERR_SHIFT) & 0xF, (resp >> RESP_TID_SHIFT) & 0xF
        assert (err, resp_tid) == (ERR_NACK, tid), (
            f"{label}: response 0x{resp:08x} carries error status 0x{err:x} and TID {resp_tid}; "
            f"a write to an unanswered address reports NACK (0x{ERR_NACK:x}) with TID {tid}"
        )
        await self.csr_write(f"{label}_DAT0_LO_CLR", _dat(inst, 0), 0)
        await self.csr_read(f"{label}_DAT0_LO_CLR_RB", _dat(inst, 0), expected=0)
        await self.csr_write(f"{label}_BUS_OFF", _reg("HC_CONTROL", inst), I3C_HC_CONTROL_RESET)
        await self.csr_write(f"{label}_PIO_RESTORE", _reg("PIO_CONTROL", inst), pio_ctrl)
        await self.csr_write(f"{label}_PIO_SE_OFF", _reg("PIO_INTR_STATUS_ENABLE", inst), 0)
        return resp

    async def body(self) -> None:
        stop = [False]
        sampler = cocotb.start_soon(self._sample_pads(stop))
        self.responses[0] = await self._leg(0)
        stop[0] = True
        await sampler
        self.responses[1] = await self._leg(1)
        cocotb.log.info(
            "CHK-I3C-PRIVATE-WRITE: a one-byte immediate private write to unanswered address "
            "0x%02x (DAT entry 0), "
            "queued on I3C0 and I3C1 as the active controller, came back as NACK with its own "
            "TID on both (responses 0x%08x, 0x%08x); the I3C0 controller drove SDA low on %d "
            "peripheral clocks",
            TARGET_ADDR,
            self.responses[0],
            self.responses[1],
            self.sda_low_cycles,
        )
        assert self.sda_low_cycles > 0, (
            "I3C0 answered a queued private write without its controller ever driving SDA low"
        )
        assert self.scl_low_cycles > 0, (
            "I3C0 answered a queued private write without its controller ever driving SCL low"
        )
        assert self.scl_high_drive_cycles == 0, (
            f"I3C0 asserted its SCL output enable with the SCL output level high on "
            f"{self.scl_high_drive_cycles} of {self.samples} peripheral clocks; the wrapper ties "
            f"scl_o low and drives SCL only low"
        )
        assert self.sda_gate_mismatches == 0, (
            f"I3C0's SDA output enable differed from (push-pull select OR NOT sda_o) on "
            f"{self.sda_gate_mismatches} of {self.samples} peripheral clocks"
        )
        cocotb.log.info(
            "CHK-I3C-SCL-OD-ONLY: over %d peripheral clocks of the I3C0 private write the "
            "controller pulled SCL low on %d and SDA low on %d, the SCL output enable was never "
            "asserted with the SCL output level high (%d samples), and the SDA output enable "
            "equalled push-pull-select OR NOT sda_o on every sample (push-pull selected on %d "
            "samples)",
            self.samples,
            self.scl_low_cycles,
            self.sda_low_cycles,
            self.scl_high_drive_cycles,
            self.pp_cycles,
        )
