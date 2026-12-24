# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Byte-lane, half-word and lane-strobed writes to the register blocks whose cpuif is 32 bits wide.

Two of the twelve blocks have a document that gives the effect of a partial
write: the reset unit (`hw/sys/smc/doc/memmap.adoc`, Generated Register Blocks)
and the AVSBus controller (`hw/ip/avsbus_controller/doc/memmap.adoc`: "a
partial write updates only the addressed byte lanes"). Their legs compare every
write below. For the other ten no document does, and the I2C, eFuse and UART
documents ask for 32-bit accesses. Their legs compare the full-width writes:
the preload, the complement of every plain bit, and the restore. The partial
writes still go out, and the readback of each is logged as `OBS-LANE-<block>`
and not compared.

Only the system timer has a document that gives the response to a partial write:
`hw/ip/system_timer_octs/doc/interface.adoc`, "Every access to a register in the
map completes with OKAY". Its partial writes must answer OKAY. In the other
eleven blocks, the reset unit and the AVSBus controller included, the response is
logged under the same token.

Each leg takes one register of a narrow-cpuif block, reads a neighbour register
and the target's saved word, writes a preload that sets the target's writable
fields, then complements the plain read-write bits of one lane at a time through
1-byte writes at every lane, of two lanes through 2-byte writes at offsets 0 and
2, and of three lanes through four 4-byte writes that each leave one lane
unstrobed while every lane of the beat carries the complemented bits. After
every compared write a target with plain read-write fields must read the
expected image: the lanes the write enabled carry the complement, every other
lane the value it held, so a dropped write, a write on the wrong lane, a
zero-filled lane and a strobe the block ignored each read back as a mismatch.
The cpuif of the block sees, for every plain field, a write with that field's
lane off while its storage holds a one, and a write whose unstrobed lane carries
the opposite of the storage. A full-width restore must read back the saved word
over the plain fields. In every block the neighbour must read what it read
before the leg after each partial write and again after the restore. It is read
after each one because a later write can put back the value that an earlier one
changed. In the ten blocks it is also compared once before the first partial
write, so a full-width write that moves it is told apart from a partial one. A
target with no plain field (write-only clears) must read the same word after
every write that it read before the leg, outside the field a write-only register
is declared to drive; that compare alone cannot see a dropped or misplaced
write. Two write-only targets are graded on their effect after every full-width
write instead: `IIR.FIFOS_ENABLED` must follow `FCR.FIFO_ENABLE`, and the log
engine `INTR_TEST` bits must set `INTR_STATUS` when written 1 (the status is
cleared after every read). The UART's read-only LSR and MSR take one full-width
write each, with every declared bit inverted from the word just read. It must
leave the declared bits as they were; its response is logged, since no document
gives it.

The target of each block is a register whose preload has no effect on the bench
while the SMC is idle:

* reset unit `ISOLATE_REQ_FLR_COUNTER_VALUE`: the FLR sequencer reads it only
  during an FLR; no hold, lock or reset control register is written.
* GPIO interface 5 `DATA_CTRL`: pad 5 has no bench pull, probe or LSIO tie;
  `interrupt_enable` and `lsio_select` stay 0 through every write.
* AVSBus `AVS_CFG_1` divider fields with `FORCE_SLAVE_RESYNC_OPERATION` 0
  through every write, and
  `AVS_INTERRUPT_CLEAR` with every clear bit set while no AVSBus interrupt is
  pending.
* I2C control `I2C_CTRL[0]` enables (the I2C0 pads carry the bench pull-ups and
  no transaction is issued), I2C0 `INTR_TEST` read-write bits (restored to 0)
  and `FIFO_CTRL` FIFO resets on empty FIFOs.
* eFuse `EFUSE_PROGRAM_ADDR` (all four lanes of `efuse_addr`) and
  `EFUSE_PROGRAM_CTRL` `efuse_data`, with `efuse_program_go` and
  `program_enable` 0 through every write: a program request while
  `program_enable` is clear issues no command, and no request is written.
  Then the clear bits of `EFUSE_INTERFACE_CTRL_STATUS` with no error pending.
* UART0 `SCR`, `LCR` with `DLAB` and `SET_BREAK` 0 through every write, `FCR`
  with `FIFO_ENABLE` toggled by the lane-0 writes on empty FIFOs (written back
  to 0), and the wrapper `CTRL.UART_EN` restored to 0.
* log engine `INTR_TEST` with `INTR_ENABLE` 0, whose `INTR_STATUS` bits are
  read and cleared after every write.
* telemetry receiver 1 `CTRL` threshold and flush bits, and `INTR_TEST`.
* system timer `TIMER_PRESET_LO`, which the timer loads only on a start.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import cocotb
from cocotb.utils import get_sim_time

from .smc_addr_map import CLOCK_GATE_CONTROL, TELEMETRY_CG_EN, UART_CG_EN
from .smc_csr_seq_utils import RESP_NAME, SmcCsrSeq
from .smc_log_engine_utils import (
    FCR_FIFO_ENABLE,
    FCR_OFFSET,
    FCR_RCVR_TRIGGER_SHIFT,
    IIR_FIFOS_ENABLED,
    IIR_FIFOS_SHIFT,
    uart_base,
)
from .smc_rdl_regmap import RdlReg, rdl_register
from .smc_regblock_subword_strobe_sweep_test_seq import FUSE_BOUND

LANES = (0, 1, 2, 3)
HALVES = (0, 2)
STROBES = (0xE, 0xD, 0xB, 0x7)
# Writes of one leg: the preload, one per lane, half-word and strobe, the restore.
PARTIALS_PER_LEG = len(LANES) + len(HALVES) + len(STROBES)
WRITES_PER_LEG = 1 + PARTIALS_PER_LEG + 1
# Accesses of one leg: two reads before the writes, a readback per write, and a neighbour read
# after each partial write and after the restore.
LEG_ACCESSES = 2 + 2 * WRITES_PER_LEG + PARTIALS_PER_LEG + 1
# Blocks whose documents give the effect of a partial write. A leg of any other
# block takes one more full-width write, the complement of its plain bits, and one
# more neighbour read, between the full-width and the partial writes.
PARTIAL_DOCUMENTED = ("RESET-UNIT", "AVSBUS")
# Blocks whose documents give the response to a partial write.
RESPONSE_DOCUMENTED = ("TIMER",)
# An observed level field is read after every write; an observed pulse field is
# read, cleared and read again after every write.
LEVEL_ACCESSES = 1
PULSE_ACCESSES = 3
# LSR and MSR: the settling read, the reference read, the write and the read after it.
UART_RO_ACCESSES = 2 * 4
CG_ACCESSES = 5

_UART = "smc_uart_wrap/uart_log_engine_wrap[0]/uart"
_LOG = "smc_uart_wrap/uart_log_engine_wrap[0]/log_engine"
_I2C0 = "smc_i2c_wrap/i2c[0]"
_TEL1 = "smc_telemetry_receiver_wrap/telemetry_receiver[1]"
_EFUSE = "smc_efuse_wrap/efuse_interface_ctrl"
_AVS = "smc_avsbus_controller"
_GPIO5 = "gpio_intf_wrap/gpio_intf[5]"


@dataclass(frozen=True)
class Observe:
    """A register field driven by the `drive` bits of the target's writes.

    A level field follows the target's lane image: it reads `on` over `mask`
    while the image holds `drive` and `off` while it does not. A pulse field is
    set by a write that strobes a lane carrying `drive`: it reads `on` after
    such a write, `off` after any other, and is cleared with `clear` after
    every read.
    """

    label: str
    addr: int
    mask: int
    drive: int
    on: int
    off: int
    pulse: bool = False
    clear: int = 0


@dataclass(frozen=True)
class Leg:
    block: str
    label: str
    addr: int
    plain_mask: int
    flip_mask: int
    preload: int
    neighbour: int
    restore: int | None
    observe: Observe | None = None


def _word(reg: RdlReg, **values: int) -> int:
    """The register word with each named field at its value and every other bit 0."""
    fields = {f.name: f for f in reg.fields}
    word = 0
    for name, value in values.items():
        field = fields[name]
        assert value & ~((1 << field.width) - 1) == 0, f"{reg.path}.{name}: {value:#x} too wide"
        word |= value << field.offset
    return word


def _mask(reg: RdlReg, *names: str) -> int:
    fields = {f.name: f for f in reg.fields}
    return sum(fields[name].mask for name in names)


def _leg(
    block: str,
    label: str,
    path: str,
    preload: dict[str, int],
    neighbour: str,
    hold: tuple[str, ...] = (),
    restore: int | None = None,
) -> Leg:
    reg = rdl_register(path)
    assert reg.width_bytes == 4, f"{path} is {reg.width_bytes} bytes wide, the legs take 4"
    held = _mask(reg, *hold)
    word = _word(reg, **preload)
    assert word & held == 0, f"{path}: preload {word:#x} sets a held field {held:#x}"
    return Leg(
        block,
        label,
        reg.addr,
        reg.rw_mask,
        reg.rw_mask & ~held,
        word,
        rdl_register(neighbour).addr,
        restore,
    )


def build_legs() -> tuple[Leg, ...]:
    iir = rdl_register(f"{_UART}/IIR")
    fcr = uart_base(0) + FCR_OFFSET
    assert fcr == iir.addr, f"FCR {fcr:#x} is not the write-only alias of IIR {iir.addr:#x}"
    log_status = rdl_register(f"{_LOG}/INTR_STATUS")
    log_test = rdl_register(f"{_LOG}/INTR_TEST")
    log_bits = _word(log_test, LOG_FETCH_ERR=1, LOG_WRITE_ERR=1)
    log_set = _word(log_status, LOG_FETCH_ERR=1, LOG_WRITE_ERR=1)
    return (
        _leg(
            "RESET-UNIT",
            "FLR_COUNT",
            "smc_reset_unit/ISOLATE_REQ_FLR_COUNTER_VALUE",
            {"isolate_req_flr_counter_value": 0x0403_0201},
            "smc_reset_unit/ISOLATE_REQ_FLR_RESET_COUNTER_VALUE",
        ),
        _leg(
            "GPIO",
            "GPIO5_DATA_CTRL",
            f"{_GPIO5}/DATA_CTRL",
            {
                "core2pad": 1,
                "enable_rx_tx": 3,
                "interface_enable": 1,
                "lsio_disable": 1,
                "interrupt_type": 2,
            },
            f"{_GPIO5}/DATA_CTRL_ENABLE",
            hold=("interrupt_enable", "lsio_select"),
        ),
        _leg(
            "AVSBUS",
            "AVS_CFG_1",
            f"{_AVS}/AVS_CFG_1",
            {
                "STOP_AVS_CLOCK_ON_IDLE": 1,
                "CLK_DIVIDER_VALUE": 0x5A,
                "CLK_DIVIDER_DUTY_CYCLE_NUMERATOR": 0xA5,
            },
            f"{_AVS}/AVS_CFG_0",
        ),
        _leg(
            "AVSBUS",
            "AVS_INTR_CLEAR",
            f"{_AVS}/AVS_INTERRUPT_CLEAR",
            {
                "CLEAR_AVS_SLAVE_ISSUED_INTERRUPT": 1,
                "CLEAR_CMD_FIFO_FULL_INT": 1,
                "CLEAR_READBACK_FIFO_FULL_INT": 1,
                "CLEAR_READBACK_HAS_DATA_INT": 1,
                "CLEAR_SLAVE_UNRESPONSIVE_INT": 1,
                "CLEAR_MAX_RETRIES_ATTEMPTED_INT": 1,
                "CLEAR_CMD_FIFO_OVERFLOW_INT": 1,
                "CLEAR_READBACK_UNDERFLOW_INT": 1,
                "CLEAR_READBACK_OVERFLOW_INT": 1,
            },
            f"{_AVS}/AVS_INTERRUPT",
            restore=0,
        ),
        _leg(
            "I2C-CTRL",
            "I2C_CTRL0",
            "smc_i2c_wrap/i2c_ctrl_regs/I2C_CTRL[0]",
            {"I2C_EN": 1, "I2C_CONTROLLER_MODE_EN": 1, "SMBUS_EN": 1},
            "smc_i2c_wrap/i2c_ctrl_regs/I2C_CTRL[1]",
        ),
        _leg(
            "I2C",
            "I2C0_INTR_TEST",
            f"{_I2C0}/INTR_TEST",
            {
                "FMT_THRESHOLD": 1,
                "RX_THRESHOLD": 1,
                "ACQ_THRESHOLD": 1,
                "CONTROLLER_HALT": 1,
                "TX_STRETCH": 1,
                "TX_THRESHOLD": 1,
                "ACQ_STRETCH": 1,
            },
            f"{_I2C0}/INTR_ENABLE",
        ),
        _leg(
            "I2C",
            "I2C0_FIFO_CTRL",
            f"{_I2C0}/FIFO_CTRL",
            {"RXRST": 1, "FMTRST": 1, "ACQRST": 1, "TXRST": 1},
            f"{_I2C0}/CTRL",
            restore=0,
        ),
        _leg(
            "EFUSE-CTRL",
            "EFUSE_PROGRAM_ADDR",
            f"{_EFUSE}/EFUSE_PROGRAM_ADDR",
            {"efuse_addr": 0x5A5A},
            f"{_EFUSE}/EFUSE_READ_ADDR",
        ),
        _leg(
            "EFUSE-CTRL",
            "EFUSE_PROGRAM_CTRL",
            f"{_EFUSE}/EFUSE_PROGRAM_CTRL",
            {"efuse_data": 1},
            f"{_EFUSE}/EFUSE_READ_CTRL",
            hold=("program_enable", "efuse_program_go"),
        ),
        _leg(
            "EFUSE-CTRL",
            "EFUSE_CTRL_STATUS",
            f"{_EFUSE}/EFUSE_INTERFACE_CTRL_STATUS",
            {
                "efuse_req_error_clear": 1,
                "efuse_program_addr_error_clear": 1,
                "efuse_read_addr_error_clear": 1,
            },
            f"{_EFUSE}/EFUSE_READ_REQ_TIMEOUT",
            restore=0,
        ),
        _leg("UART", "UART0_SCR", f"{_UART}/SCR", {"SCR": 0xA5}, f"{_UART}/MCR"),
        _leg(
            "UART",
            "UART0_LCR",
            f"{_UART}/LCR",
            {"WLS": 3, "STB": 1, "PEN": 1, "EPS": 1},
            f"{_UART}/SCR",
            hold=("DLAB", "SET_BREAK"),
        ),
        Leg(
            "UART-WO",
            "UART0_FCR",
            fcr,
            0,
            FCR_FIFO_ENABLE,
            FCR_FIFO_ENABLE | (3 << FCR_RCVR_TRIGGER_SHIFT),
            rdl_register(f"{_UART}/MCR").addr,
            0,
            observe=Observe(
                "UART0_IIR_FIFOS",
                iir.addr,
                IIR_FIFOS_ENABLED,
                FCR_FIFO_ENABLE,
                3 << IIR_FIFOS_SHIFT,
                0,
            ),
        ),
        _leg(
            "UART-CTRL",
            "UART0_EN",
            "smc_uart_wrap/uart_log_engine_wrap[0]/uart_log_engine_ctrl/CTRL",
            {"UART_EN": 1},
            f"{_LOG}/CTRL",
        ),
        replace(
            _leg(
                "LOG-ENGINE",
                "LOG0_INTR_TEST",
                f"{_LOG}/INTR_TEST",
                {"LOG_FETCH_ERR": 1, "LOG_WRITE_ERR": 1},
                f"{_LOG}/INTR_ENABLE",
                restore=0,
            ),
            observe=Observe(
                "LOG0_INTR_STATUS",
                log_status.addr,
                log_set,
                log_bits,
                log_set,
                0,
                pulse=True,
                clear=log_set,
            ),
        ),
        _leg(
            "TELEMETRY",
            "TEL1_CTRL",
            f"{_TEL1}/CTRL",
            {"TELEMETRY_RX_FLUSH": 1, "TELEMETRY_TX_FLUSH": 1, "BUFFER_THRESHOLD": 0xABC},
            f"{_TEL1}/INTR_ENABLE",
        ),
        _leg(
            "TELEMETRY",
            "TEL1_INTR_TEST",
            f"{_TEL1}/INTR_TEST",
            {"BUFFER_THRESHOLD": 1},
            f"{_TEL1}/INTR_ENABLE",
        ),
        _leg(
            "TIMER",
            "TIMER_PRESET_LO",
            "smc_system_timer_octs/TIMER_PRESET_LO",
            {"PRESET_LO": 0x8421_C3A5},
            "smc_system_timer_octs/TIMER_PRESET_HI",
        ),
    )


BLOCKS = (
    "RESET-UNIT",
    "GPIO",
    "AVSBUS",
    "I2C-CTRL",
    "I2C",
    "EFUSE-CTRL",
    "UART",
    "UART-WO",
    "UART-CTRL",
    "LOG-ENGINE",
    "TELEMETRY",
    "TIMER",
)
TERMS = ("SETUP", *BLOCKS, "RESTORE")
CHECKERS = tuple(sorted(f"CHK-LANE-{b}" for b in BLOCKS)) + ("CHK-LANE-RESTORE", "CHK-NONVAC")


def leg_accesses(leg: Leg) -> int:
    extra = 0 if leg.block in PARTIAL_DOCUMENTED else 1
    per_write = 0
    if leg.observe is not None:
        per_write = PULSE_ACCESSES if leg.observe.pulse else LEVEL_ACCESSES
    return LEG_ACCESSES + 3 * extra + (WRITES_PER_LEG + extra) * per_write


def planned_accesses(legs: tuple[Leg, ...]) -> int:
    return CG_ACCESSES + sum(leg_accesses(leg) for leg in legs) + UART_RO_ACCESSES


def _lane_mask(lane: int, width: int = 1) -> int:
    return ((1 << (8 * width)) - 1) << (8 * lane)


def _strobe_mask(wstrb: int) -> int:
    return sum(_lane_mask(lane) for lane in LANES if (wstrb >> lane) & 1)


class smc_regblock_byte_lane_write_sweep_test_seq(SmcCsrSeq):
    """Full-width and lane-off writes to one register of every narrow-cpuif register block."""

    def __init__(self, name: str = "smc_regblock_byte_lane_write_sweep_test_seq") -> None:
        super().__init__(name)
        self.chk_seen: list[str] = []
        self.legs: tuple[Leg, ...] = ()
        self.restores_ok = 0
        self.neighbours_ok = 0
        self._stamps: list[tuple[str, int, int]] = []
        self._results: dict[str, list[str]] = {}
        self._observed: dict[str, list[str]] = {}

    def _mark(self, term: str, count: int) -> None:
        assert count > 0, f"fence term {term} did nothing"
        self._stamps.append((term, count, int(get_sim_time("ns"))))

    def _chk(self, chk_id: str, text: str) -> None:
        cocotb.log.info("%s: %s", chk_id, text)
        self.chk_seen.append(chk_id)

    async def _compare(self, leg: Leg, label: str, image: int, saved: int, delivered: int) -> int:
        """Read the target and its observed field after one write.

        `image` is the target's expected lane image after the write and
        `delivered` the bits the write carried on the lanes it enabled.
        """
        got = await self.csr_read(f"{leg.label}_{label}_RB", leg.addr)
        if leg.plain_mask:
            assert (got ^ image) & leg.plain_mask == 0, (
                f"{leg.label} at {leg.addr:#x} after {label}: read {got:#x}, expected "
                f"{image:#x} over the plain read-write fields {leg.plain_mask:#x}"
            )
        else:
            obs = leg.observe
            follows = obs.mask if obs is not None and obs.addr == leg.addr else 0
            assert (got ^ saved) & ~follows == 0, (
                f"{leg.label} at {leg.addr:#x} after {label}: read {got:#x}, the register "
                f"read {saved:#x} before the leg and has no plain read-write field"
            )
        obs = leg.observe
        if obs is not None:
            driven = (delivered if obs.pulse else image) & obs.drive
            assert driven in (0, obs.drive), f"{obs.label} {label}: partial drive {driven:#x}"
            want = obs.on if driven else obs.off
            seen = await self.csr_read(f"{obs.label}_{label}", obs.addr)
            assert seen & obs.mask == want, (
                f"{obs.label} at {obs.addr:#x} after {leg.label} {label}: read {seen:#x}, "
                f"expected {want:#x} over {obs.mask:#x} (the write "
                f"{'delivered' if driven else 'did not deliver'} {obs.drive:#x})"
            )
            if obs.pulse:
                await self.csr_write(f"{obs.label}_{label}_CLR", obs.addr, obs.clear)
                cleared = await self.csr_read(f"{obs.label}_{label}_CLR_RB", obs.addr)
                assert cleared & obs.mask == obs.off, (
                    f"{obs.label} at {obs.addr:#x} still reads {cleared:#x} after the clear"
                )
        return got

    async def _neighbour_held(self, leg: Leg, nb: int, label: str, after: str) -> None:
        got = await self.csr_read(f"{leg.label}_{label}", leg.neighbour)
        assert got == nb, (
            f"{leg.label}: neighbour {leg.neighbour:#x} read {nb:#x} before the leg and "
            f"{got:#x} after {after}"
        )

    async def _partial_response(
        self,
        leg: Leg,
        nb: int,
        label: str,
        offset: int,
        data: int,
        length: int,
        wstrb: int | None = None,
    ) -> str:
        """Issue one partial write and require the neighbour still reads `nb`.

        Return the response, compared where a document gives it.
        """
        name = f"{leg.label}_{label}"
        resp = await self.csr_write_observed(name, leg.addr + offset, data, length, wstrb)
        assert resp == 0 or leg.block not in RESPONSE_DOCUMENTED, (
            f"{name} at {leg.addr + offset:#x}: a partial write answered {RESP_NAME[resp]}; "
            f"the document of this block has every access in the map answer OKAY"
        )
        await self._neighbour_held(leg, nb, f"{label}_NB", f"partial write {label}")
        return RESP_NAME[resp]

    async def _partial(
        self,
        leg: Leg,
        nb: int,
        label: str,
        offset: int,
        data: int,
        length: int,
        wstrb: int | None = None,
    ) -> None:
        """One partial write whose lanes no document gives: log its response and the readback."""
        name = f"{leg.label}_{label}"
        resp = await self._partial_response(leg, nb, label, offset, data, length, wstrb)
        text = f"{name}: {resp} read={await self.csr_read(f'{name}_RB', leg.addr):#x}"
        obs = leg.observe
        if obs is not None:
            text += f" {obs.label}={await self.csr_read(f'{obs.label}_{label}', obs.addr):#x}"
            if obs.pulse:
                await self.csr_write(f"{obs.label}_{label}_CLR", obs.addr, obs.clear)
                await self.csr_read(f"{obs.label}_{label}_CLR_RB", obs.addr)
        self._observed.setdefault(leg.block, []).append(text)

    async def _run_full_width_leg(self, leg: Leg) -> None:
        nb = await self.csr_read(f"{leg.label}_NB_PRE", leg.neighbour)
        saved = await self.csr_read(f"{leg.label}_SAVE", leg.addr)
        words = (("PRELOAD", leg.preload), ("COMPLEMENT", leg.preload ^ leg.flip_mask))
        reads: list[str] = []
        for label, word in words:
            await self.csr_write(f"{leg.label}_{label}", leg.addr, word)
            reads.append(f"{label}={await self._compare(leg, label, word, saved, word):#x}")
        await self._neighbour_held(leg, nb, "NB_FULL", "the full-width writes")
        for lane in LANES:
            byte = (leg.preload >> (8 * lane)) & 0xFF
            await self._partial(leg, nb, f"L{lane}", lane, byte, 1)
        for off in HALVES:
            half = (words[1][1] >> (8 * off)) & 0xFFFF
            await self._partial(leg, nb, f"H{off}", off, half, 2)
        for i, wstrb in enumerate(STROBES):
            await self._partial(leg, nb, f"S{wstrb:X}", 0, words[i % 2][1], 4, wstrb)
        restore = saved if leg.restore is None else leg.restore
        await self.csr_write(f"{leg.label}_RESTORE", leg.addr, restore)
        back = await self._compare(leg, "RESTORE", restore, saved, restore)
        self.restores_ok += 1
        await self._neighbour_held(leg, nb, "NB_POST", "the restore")
        self.neighbours_ok += 1
        self._results.setdefault(leg.block, []).append(
            f"{leg.label} saved={saved:#x} plain={leg.plain_mask:#x} flip={leg.flip_mask:#x} "
            f"[{' '.join(reads)}] restore={back:#x}"
            + (f" observed={leg.observe.label} per write" if leg.observe else "")
        )

    async def _run_leg(self, leg: Leg) -> None:
        nb = await self.csr_read(f"{leg.label}_NB_PRE", leg.neighbour)
        saved = await self.csr_read(f"{leg.label}_SAVE", leg.addr)
        image = leg.preload
        await self.csr_write(f"{leg.label}_PRELOAD", leg.addr, image)
        await self._compare(leg, "PRELOAD", image, saved, image)
        reads: list[str] = []
        resps: list[str] = []
        for lane in LANES:
            image ^= leg.flip_mask & _lane_mask(lane)
            byte = (image >> (8 * lane)) & 0xFF
            resps.append(await self._partial_response(leg, nb, f"L{lane}", lane, byte, 1))
            got = await self._compare(leg, f"L{lane}", image, saved, image & _lane_mask(lane))
            reads.append(f"L{lane}={got:#x}")
        for off in HALVES:
            image ^= leg.flip_mask & _lane_mask(off, 2)
            half = (image >> (8 * off)) & 0xFFFF
            resps.append(await self._partial_response(leg, nb, f"H{off}", off, half, 2))
            got = await self._compare(leg, f"H{off}", image, saved, image & _lane_mask(off, 2))
            reads.append(f"H{off}={got:#x}")
        for wstrb in STROBES:
            data = image ^ leg.flip_mask
            image ^= leg.flip_mask & _strobe_mask(wstrb)
            resps.append(await self._partial_response(leg, nb, f"S{wstrb:X}", 0, data, 4, wstrb))
            got = await self._compare(leg, f"S{wstrb:X}", image, saved, data & _strobe_mask(wstrb))
            reads.append(f"S{wstrb:X}={got:#x}")
        restore = saved if leg.restore is None else leg.restore
        await self.csr_write(f"{leg.label}_RESTORE", leg.addr, restore)
        back = await self._compare(leg, "RESTORE", restore, saved, restore)
        self.restores_ok += 1
        await self._neighbour_held(leg, nb, "NB_POST", "the restore")
        self.neighbours_ok += 1
        self._observed.setdefault(leg.block, []).append(f"{leg.label}: {' '.join(resps)}")
        self._results.setdefault(leg.block, []).append(
            f"{leg.label} saved={saved:#x} preload={leg.preload:#x} "
            f"plain={leg.plain_mask:#x} flip={leg.flip_mask:#x} [{' '.join(reads)}] "
            f"restore={back:#x}"
            + (f" observed={leg.observe.label} per write" if leg.observe else "")
        )

    async def _uart_ro_writes(self) -> None:
        regs = tuple(rdl_register(f"{_UART}/{r}") for r in ("LSR", "MSR"))
        held: list[str] = []
        for r in regs:
            # A read clears the LSR error bits and the MSR delta bits, so the
            # second read is the reference. The line is idle and no modem input
            # moves, so nothing sets them again.
            name = f"UART0_{r.path.rsplit('/', 1)[-1]}"
            await self.csr_read(f"{name}_SETTLE", r.addr)
            word = await self.csr_read(f"{name}_PRE", r.addr)
            before = word & r.declared_mask
            data = before ^ r.declared_mask
            resp = await self.csr_write_observed(f"{name}_WR", r.addr, data)
            word_after = await self.csr_read(f"{name}_POST", r.addr)
            after = word_after & r.declared_mask
            reserved = (word | word_after) & ~r.declared_mask
            masked = f"mask {r.declared_mask:#x}, reserved bits read {reserved:#x}, not compared"
            assert after == before, (
                f"{name} read {before:#x} before and {after:#x} after a write of {data:#x}; "
                f"the register is read-only ({masked})"
            )
            held.append(f"{name}={before:#x} over a write of {data:#x} ({masked})")
            self._observed.setdefault("UART", []).append(f"{name}_WR: {RESP_NAME[resp]}")
        self._results.setdefault("UART", []).append("read-only: " + ", ".join(held))

    async def body(self) -> None:
        await self.wait_fuse_sense_done(FUSE_BOUND)
        self.legs = build_legs()
        cg_saved = await self.csr_read("CG_SAVE", CLOCK_GATE_CONTROL, length=8)
        cg = cg_saved & ~(UART_CG_EN | TELEMETRY_CG_EN)
        await self.csr_write("CG_UNGATE", CLOCK_GATE_CONTROL, cg, length=8)
        cg_rb = await self.csr_read("CG_UNGATE_RB", CLOCK_GATE_CONTROL, length=8)
        assert cg_rb == cg, f"CLOCK_GATE_CONTROL wrote {cg:#x}, read {cg_rb:#x}"
        self._mark("SETUP", 3)

        for block in BLOCKS:
            legs = [leg for leg in self.legs if leg.block == block]
            documented = block in PARTIAL_DOCUMENTED
            for leg in legs:
                await (self._run_leg(leg) if documented else self._run_full_width_leg(leg))
            if block == "UART":
                await self._uart_ro_writes()
            self._mark(block, sum(leg_accesses(leg) for leg in legs))
            if documented:
                graded = "every lane, half-word and lane-strobed write graded (lane image over"
                logged = "responses to the partial writes"
            else:
                graded = "the full-width preload, complement and restore graded (the word over"
                logged = "responses and lanes"
            if block in RESPONSE_DOCUMENTED:
                graded = f"every partial write answered OKAY, {graded}"
                logged = "lanes"
            cocotb.log.info(
                "OBS-LANE-%s: %s not compared: %s", block, logged, "; ".join(self._observed[block])
            )
            self._chk(
                f"CHK-LANE-{block}",
                f"{len(legs)} leg(s), {graded} the plain fields, the unchanged word otherwise, "
                f"the observed field per write); " + "; ".join(self._results[block]),
            )

        await self.csr_write("CG_RESTORE", CLOCK_GATE_CONTROL, cg_saved, length=8)
        cg_back = await self.csr_read("CG_RESTORE_RB", CLOCK_GATE_CONTROL, length=8)
        assert cg_back == cg_saved, (
            f"CLOCK_GATE_CONTROL restore wrote {cg_saved:#x}, read {cg_back:#x}"
        )
        self._mark("RESTORE", 2)
        self._chk(
            "CHK-LANE-RESTORE",
            f"{self.restores_ok}/{len(self.legs)} targets restored and read back, "
            f"{self.neighbours_ok}/{len(self.legs)} neighbours unchanged after every "
            f"partial write and the restore, "
            f"CLOCK_GATE_CONTROL back at {cg_saved:#x}",
        )
        assert tuple(t for t, _c, _s in self._stamps) == TERMS, f"fence {self._stamps}"
        times = [s for _t, _c, s in self._stamps]
        assert all(b > a for a, b in zip(times, times[1:])), f"stamps not increasing {times}"
        assert sorted(self.chk_seen) == sorted(CHECKERS[:-1]), f"checker set {self.chk_seen}"
        self._chk(
            "CHK-NONVAC",
            " < ".join(TERMS)
            + "; terms "
            + ", ".join(f"{t}(n={c})@{s}ns" for t, c, s in self._stamps)
            + f"; SEP_IN accesses {self.accesses}",
        )
