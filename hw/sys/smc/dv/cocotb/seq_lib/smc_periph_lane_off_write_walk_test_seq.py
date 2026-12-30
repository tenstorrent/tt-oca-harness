# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Writes with a control bit's byte lane off, over every instance of seven register blocks.

``smc_regblock_byte_lane_write_sweep_test`` drives lane-off writes on one to three registers of one
instance of each of these blocks. This walk drives them on every instance of the GPIO interface,
I2C controller, I2C wrapper, UART, log engine, telemetry receiver and eFuse interface blocks, on
the registers that hold a single-bit plain read-write control.

Read-write registers of these blocks that are left out:

* no single-bit control, only counts, thresholds, addresses or data: I2C HOST_FIFO_CONFIG,
  TARGET_FIFO_CONFIG, TIMING0 to TIMING4, TARGET_ID and HOST_TIMEOUT_CTRL; UART ECR and SCR; log
  engine LOG_REGION_SIZE, LOG_REGION_ADDR and LOG_WRITE_ADDR; EFUSE_PROGRAM_ADDR and
  EFUSE_READ_ADDR. SCR, LOG_REGION_SIZE and EFUSE_READ_ADDR serve as witnesses;
* GPIO DATA_CTRL: its bits drive the pads and enable interrupts;
* EFUSE_PROGRAM_CTRL: its bits arm a fuse program.

The UART wrapper CTRL (UART_EN) is the only register of its block, so it has no witness. The sweep
named above drives DATA_CTRL, EFUSE_PROGRAM_CTRL, EFUSE_PROGRAM_ADDR and that CTRL on one instance.

A lane-off write has WSTRB 0x0, except on the eFuse block: the AXI-Lite to APB bridge in front of
it answers a write with WSTRB 0x0 itself, so nothing reaches the registers. There the write enables
lane 0 only, and the enable bits of the three targets are in lane 3.

No document gives the effect of a partial write on these blocks: hw/sys/smc/doc/memmap.adoc lists
the generated blocks its byte-lane rule covers and none of these is among them, and the I2C
document (hw/ip/i2c/doc/memmap.adoc) asks for all four strobes. The response to each lane-off write
and the word the target then reads are therefore logged as ``OBS-LANE-OFF-<block>`` and not
compared. What is compared rests on the register descriptions alone:

* the target reads back each full-width write over its plain read-write fields: the set word, the
  clear word and the restored word. A lane-off write that broke the block's later writes or reads
  shows there;
* a witness, another read-write register of the same block, reads its loaded word after each
  lane-off write to the target and again after the restore, since the write is addressed to the
  target.

Each target gets a lane-off write that carries its set word while it holds the set word, and
another while it holds the clear word. The witness word differs from the set word and from 0, the
clear word, in a writable bit, so either word would show in the witness if it reached it.

On the targets whose reset word is 0 the restored word equals the clear word, so the last read
there shows nothing the clear read did not.

Fields the walk leaves at 0 in every write to a target, and why:

* ACCESS_FILTER requirements: with both at AxPROT 0, the AxPROT of every access here, an enabled
  filter still admits the walk.
* I2C CTRL.ENABLEHOST and ENABLETARGET, and I2C_CTRL.I2C_EN and I2C_CONTROLLER_MODE_EN: no
  controller starts on a bus the bench does not pull up.
* INTR_TEST write-only bits, SMBUS_CTRL.SMBALERT, telemetry CTRL.BUFFER_POP and
  EFUSE_READ_CTRL.efuse_read_go: a 1 raises an event or starts a read.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb

from .smc_addr_map import CLOCK_GATE_CONTROL, I2C_CG_EN, TELEMETRY_CG_EN, UART_CG_EN, smc_addr
from .smc_csr_seq_utils import RESP_NAME, SmcCsrSeq
from .smc_rdl_regmap import RdlReg, rdl_register

FUSE_BOUND = 200_000
#: WSTRB of the lane-off writes; the module docstring says why eFuse has a lane on.
LANE_OFF_WSTRB = {"EFUSE": 0x1}

BLOCKS = ("GPIO", "I2C", "I2C-CTRL", "UART", "LOG-ENGINE", "TELEMETRY", "EFUSE")
CHK_ORDER = (*(f"CHK-LANE-OFF-{block}" for block in BLOCKS), "CHK-LANE-OFF-RESTORE")

#: Instances per block, from the generated header.
GPIO_NUM = smc_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_NUM")
I2C_NUM = smc_addr("SMC_TOP_SMC_I2C_WRAP_I2C_NUM")
UART_NUM = smc_addr("SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_NUM")
TELEMETRY_NUM = smc_addr("SMC_TOP_SMC_TELEMETRY_RECEIVER_WRAP_TELEMETRY_RECEIVER_NUM")

#: Two saves, five full-width writes with their reads (witness load, set, clear, restore, witness
#: restore), two lane-off writes with a target and a witness read each, and a last witness read.
ACCESSES_PER_TARGET = 2 + 5 * 2 + 2 * 3 + 1


@dataclass(frozen=True)
class Target:
    block: str
    reg: RdlReg
    set_word: int
    witness: RdlReg
    witness_word: int


def _mask(reg: RdlReg, *names: str) -> int:
    fields = {field.name: field for field in reg.fields}
    return sum(fields[name].mask for name in names)


def _target(block: str, path: str, fields: tuple[str, ...], witness: str, value: int) -> Target:
    """A target whose set word fills `fields`; `value` goes to the witness.

    A field that is not plain read-write is written and left out of every compare.
    """
    reg, other = rdl_register(path), rdl_register(witness)
    assert reg.width_bytes == other.width_bytes == 4, f"{path}: not a 32-bit pair"
    by_name = {field.name: field for field in reg.fields}
    word = 0
    for name in fields:
        word |= by_name[name].mask
    assert value & ~other.rw_mask == 0, f"{witness}: {value:#x} is outside its read-write fields"
    # Either word written to the target must change the witness if it reached it.
    for data in (word, 0):
        assert (data ^ value) & other.rw_mask, f"{path}: {data:#x} equals its witness word"
    return Target(block, reg, word, other, value)


def _all_plain(path: str) -> tuple[str, ...]:
    return tuple(field.name for field in rdl_register(path).fields if field.plain_rw)


def build_targets() -> tuple[Target, ...]:
    targets: list[Target] = []

    def add(block: str, base: str, name: str, witness: str, value: int, skip=(), also=()) -> None:
        path = f"{base}/{name}"
        fields = (*(f for f in _all_plain(path) if f not in skip), *also)
        targets.append(_target(block, path, fields, f"{base}/{witness}", value))

    for i in range(GPIO_NUM):
        base = f"gpio_intf_wrap/gpio_intf[{i}]"
        filt = rdl_register(f"{base}/ACCESS_FILTER").reset_word
        add("GPIO", base, "DATA_CTRL_ENABLE", "ACCESS_FILTER", filt)
        requirements = ("awprot_requirement", "arprot_requirement")
        enables = _mask(rdl_register(f"{base}/DATA_CTRL_ENABLE"), "use_reg_tx", "use_reg_rx")
        add("GPIO", base, "ACCESS_FILTER", "DATA_CTRL_ENABLE", enables, skip=requirements)
    for i in range(I2C_NUM):
        base = f"smc_i2c_wrap/i2c[{i}]"
        for name in (
            "CTRL",
            "INTR_ENABLE",
            "INTR_TEST",
            "OVRD",
            "SMBUS_CTRL",
            "TIMEOUT_CTRL",
            "TARGET_TIMEOUT_CTRL",
        ):
            skip = ("ENABLEHOST", "ENABLETARGET") if name == "CTRL" else ()
            add("I2C", base, name, "HOST_NACK_HANDLER_TIMEOUT", 0x2A5A_3C96, skip=skip)
        add("I2C", base, "HOST_NACK_HANDLER_TIMEOUT", "TIMEOUT_CTRL", 0x2A5A_3C96)
    for i in range(I2C_NUM):
        ctrl = "smc_i2c_wrap/i2c_ctrl_regs"
        other = f"I2C_CTRL[{(i + 1) % I2C_NUM}]"
        skip = ("I2C_EN", "I2C_CONTROLLER_MODE_EN")
        # The set word is SMBUS_EN alone. The pad direction routes nothing while I2C_EN is 0.
        direction = _mask(rdl_register(f"{ctrl}/{other}"), "I2C_CONTROLLER_MODE_EN")
        add("I2C-CTRL", ctrl, f"I2C_CTRL[{i}]", other, direction, skip=skip)
    for i in range(UART_NUM):
        base = f"smc_uart_wrap/uart_log_engine_wrap[{i}]/uart"
        # SCR keeps its offset while LCR.DLAB is set.
        for name in ("IER", "ITR", "MCR", "LCR"):
            add("UART", base, name, "SCR", 0xA4)
    for i in range(UART_NUM):
        base = f"smc_uart_wrap/uart_log_engine_wrap[{i}]/log_engine"
        add("LOG-ENGINE", base, "CTRL", "INTR_ENABLE", 0x10)
        # CTRL has one bit, too few for a witness.
        add("LOG-ENGINE", base, "INTR_ENABLE", "LOG_REGION_SIZE", 0xA_5A42)
    for i in range(TELEMETRY_NUM):
        base = f"smc_telemetry_receiver_wrap/telemetry_receiver[{i}]"
        add("TELEMETRY", base, "INTR_ENABLE", "CTRL", 0x5A_3000)
        add("TELEMETRY", base, "INTR_TEST", "INTR_ENABLE", 0x01)
        add("TELEMETRY", base, "CTRL", "INTR_ENABLE", 0x11, also=("TELEMETRY_TX_FLUSH",))
    base = "smc_efuse_wrap/efuse_interface_ctrl"
    for name in ("EFUSE_PROGRAM_REQ_TIMEOUT", "EFUSE_READ_REQ_TIMEOUT", "EFUSE_READ_CTRL"):
        add("EFUSE", base, name, "EFUSE_READ_ADDR", 0x0000_5A5A)
    return tuple(targets)


def _label(reg: RdlReg) -> str:
    return reg.path.split("/", 1)[1].replace("/", ".")


class smc_periph_lane_off_write_walk_test_seq(SmcCsrSeq):
    """Lane-off writes to the control registers of every peripheral instance."""

    def __init__(self, name: str = "smc_periph_lane_off_write_walk_test_seq") -> None:
        super().__init__(name)
        self.chk_seen: list[str] = []
        self.targets: tuple[Target, ...] = ()
        self._observed: dict[str, dict[str, list[str]]] = {}

    def _chk(self, chk_id: str, text: str) -> None:
        cocotb.log.info("%s: %s", chk_id, text)
        self.chk_seen.append(chk_id)

    async def _full_write(self, reg: RdlReg, step: str, word: int) -> None:
        """A write with all four lanes on, held to the plain read-write fields."""
        await self.csr_write(f"{_label(reg)}_{step}", reg.addr, word)
        got = await self.csr_read(f"{_label(reg)}_{step}_RB", reg.addr)
        assert (got ^ word) & reg.rw_mask == 0, (
            f"{reg.path} at {reg.addr:#x} after {step}: read {got:#x}, wrote {word:#x} with every "
            f"lane on; plain read-write fields {reg.rw_mask:#x}"
        )

    async def _witness(self, target: Target, after: str) -> None:
        reg = target.witness
        got = await self.csr_read(f"{_label(reg)}_{after}", reg.addr)
        assert (got ^ target.witness_word) & reg.rw_mask == 0, (
            f"witness {reg.path} at {reg.addr:#x}: read {got:#x} after {after} of "
            f"{target.reg.path}, holds {target.witness_word:#x}"
        )

    async def _lane_off(self, target: Target, step: str) -> str:
        reg = target.reg
        name = f"{_label(reg)}_{step}"
        wstrb = LANE_OFF_WSTRB.get(target.block, 0x0)
        resp = await self.csr_write_observed(name, reg.addr, target.set_word, wstrb=wstrb)
        after = await self.csr_read(f"{name}_RB", reg.addr) & reg.rw_mask
        await self._witness(target, step)
        return f"{RESP_NAME[resp]} read {after:#x}"

    async def _walk(self, target: Target) -> None:
        reg, start = target.reg, self.accesses
        witness_saved = await self.csr_read(f"{_label(target.witness)}_SAVE", target.witness.addr)
        await self._full_write(target.witness, "WITNESS_LOAD", target.witness_word)
        saved = await self.csr_read(f"{_label(reg)}_SAVE", reg.addr) & reg.rw_mask
        await self._full_write(reg, "SET", target.set_word)
        held = await self._lane_off(target, "LANE_OFF_SET")
        await self._full_write(reg, "CLEAR", 0)
        clear = await self._lane_off(target, "LANE_OFF_CLEAR")
        await self._full_write(reg, "RESTORE", saved)
        await self._witness(target, "RESTORE")
        witness_word = witness_saved & target.witness.rw_mask
        await self._full_write(target.witness, "WITNESS_RESTORE", witness_word)
        assert self.accesses - start == ACCESSES_PER_TARGET, f"{reg.path}: accesses changed"
        # Instances that answer alike share one line of the log.
        kind = f"{reg.path.rsplit('/', 1)[-1]} {target.set_word:#x}: set {held}, clear {clear}"
        self._observed.setdefault(target.block, {}).setdefault(kind, []).append(_label(reg))

    async def body(self) -> None:
        await self.wait_fuse_sense_done(FUSE_BOUND)
        self.targets = build_targets()
        gates = I2C_CG_EN | UART_CG_EN | TELEMETRY_CG_EN
        saved = await self.csr_read("CG_SAVE", CLOCK_GATE_CONTROL, length=8)
        await self.csr_write("CG_UNGATE", CLOCK_GATE_CONTROL, saved & ~gates, length=8)
        await self.csr_read("CG_UNGATE_RB", CLOCK_GATE_CONTROL, expected=saved & ~gates, length=8)

        for block in BLOCKS:
            targets = [target for target in self.targets if target.block == block]
            assert targets, f"{block}: no target"
            for target in targets:
                await self._walk(target)
            cocotb.log.info(
                "OBS-LANE-OFF-%s: response and word after a write with WSTRB 0x%x, not compared: %s",
                block,
                LANE_OFF_WSTRB.get(block, 0x0),
                "; ".join(
                    f"{kind} ({len(regs)}: {', '.join(regs)})"
                    for kind, regs in self._observed[block].items()
                ),
            )
            self._chk(
                f"CHK-LANE-OFF-{block}",
                f"{len(targets)} registers read back their set, clear and restored words written "
                f"with every lane on, and the witness of each held its word after both lane-off "
                f"writes and the restore",
            )

        await self.csr_write("CG_RESTORE", CLOCK_GATE_CONTROL, saved, length=8)
        await self.csr_read("CG_RESTORE_RB", CLOCK_GATE_CONTROL, expected=saved, length=8)
        for target in self.targets:
            if target.block == "GPIO":
                reg = target.reg
                await self.csr_read(f"{_label(reg)}_END", reg.addr, expected=reg.reset_word)
        self._chk(
            "CHK-LANE-OFF-RESTORE",
            f"after {len(self.targets)} targets every GPIO interface reads its reset words and "
            f"CLOCK_GATE_CONTROL reads {saved:#x}; {self.accesses} accesses",
        )
        assert tuple(self.chk_seen) == CHK_ORDER, f"checker lines {self.chk_seen} out of order"
