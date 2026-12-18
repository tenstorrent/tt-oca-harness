# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared bench helpers for the GPIO pad shim IP-level cocotb tests.

The bench drives ``gpio_shim_tb_top``: three ``gpio_shim`` instances, one per
parameter set (``VARIANTS``), on one clock, one primary reset and one cold
reset. Every stimulus input is shared, so a single step is graded on all
three instances; each instance has its own outputs and its own AXI4-Lite
register port, driven through the shared AXI VIP's AXI4-Lite master
(``OcahAxiLiteMasterAgent``, consumed through ``agent.sequence`` only).

Graded expected values are computed here from the GPIO documents and the
RDL, never sampled from the DUT and never derived from the RTL's logic. The
documents name the sources of the electrical settings without naming the
ports that carry them, so one thing does come from the module's port list
and the ``gpio_model_ctrl_t`` member list: which pin is which source and
which setting (``PORT BINDING`` below).

* ``expected_electrical`` is the ownership order of "Pad Settings and
  Secondary Function" (doc/architecture.adoc): hardware LSIO request,
  ``CONTROL.config_enable``, software-forced LSIO, then the parameter
  defaults, with cold reset forcing the defaults ("Reset and Strap Capture")
  and ``reg_lsio_disable_i`` gating both LSIO requests. A member whose value
  in a state no document states is ``None`` there: it is not graded.

  PORT BINDING. The section lists the LSIO request as a source of "drive
  strength, pull settings and input conditioning" and says that in register
  mode CONTROL supplies ``drive_strength``, ``pull_enable_n0_scan``,
  ``pull_select`` and ``schmitt_select``. It names no port. The bench binds,
  by name from the port and member lists: the LSIO source's drive strength
  and pull settings to ``ext_drive_strength_i``, ``ext_pull_en_i`` and
  ``ext_pull_sel_i``; the selected settings to the ``gpio_ctrl_o`` members
  ``gpio_drive_strength``, ``gpio_pull_en``, ``gpio_pull_sel``; and the
  input conditioning that CONTROL supplies to ``gpio_glitch_filter_enable``,
  carrying ``schmitt_select`` unchanged.
* ``expected_datapath`` is the secondary-function mux of the same section
  and of "Operation": the ``*_ovrd_i`` plane replaces the primary plane
  while ``CONTROL.hw2_ovrd = 1`` and ``force_primary_i = 0``, the pad input
  returns on ``pad2core_ovrd_o`` only then, and ``pad2core_o`` carries it in
  either case.

Register addresses, field layouts and the reset value come from the
generated RDL headers. The CONTROL address is its place in the ``gpio_wrap``
map, which is how the shim's own decode sees it.

Four behaviours are implemented by the shim and stated by no GPIO document:
the pad drive strength while no source owns the controls, the glitch-filter
enable outside register mode, the level of ``gpio_sps``, and the answer to an
access above the ``gpio_ctrl`` slot. The bench drives the stimulus and
records what it sees through ``GpioShimTb.observe``. An observation is
logged with the tag ``OBSERVED (not graded)``, is not compared with anything
and is not counted as a check.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

import cocotb
import gpio_ctrl_reg as CTRL
import gpio_wrap_reg as WRAP
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Timer
from ocah_axi_vip import OcahAxiLiteMasterAgent

CLK_PERIOD_NS = 10
# Settling time for the shim's combinational outputs, well inside one clock.
SETTLE_NS = 1

CONTROL_ADDR = WRAP.GPIO_CTRL_CONTROL_REG_ADDR
CTRL_SLOT_END = WRAP.GPIO_CTRL_REG_MAP_BASE_ADDR + WRAP.GPIO_CTRL_REG_MAP_SIZE


def control_field(name: str) -> tuple[int, int, int | None]:
    """(lsb, msb, reset) of a CONTROL field, from the generated RDL header."""
    for field, lsb, msb, *_access, reset in CTRL.GPIO_CTRL_CONTROL_REG_FIELDS:
        if field == name:
            return lsb, msb, reset
    raise KeyError(name)


# Reset value of the CONTROL.drive_strength field (RDL). It is a register
# value, used to build CONTROL words and to keep the stimulus drive strengths
# apart from it; it is not graded as a pad value.
CONTROL_DRIVE_STRENGTH_RESET = control_field("drive_strength")[2]


@dataclass(frozen=True)
class Variant:
    """One instance of the bench top and the parameters it is built with."""

    name: str
    input_by_default: int
    enable_pull: int
    use_pull_up: int


# Mirrors the three instances of tb/gpio_shim_tb_top.sv.
VARIANTS = (
    Variant("nopull", input_by_default=1, enable_pull=0, use_pull_up=0),
    Variant("pullup", input_by_default=0, enable_pull=1, use_pull_up=1),
    Variant("pulldn", input_by_default=1, enable_pull=1, use_pull_up=0),
)


@dataclass(frozen=True)
class Electrical:
    """The pad-model controls of one instance (the members of gpio_ctrl_o).

    As an expectation, a member that is ``None`` is not graded.
    """

    drive_strength: int | None
    pull_en: int | None
    pull_sel: int | None
    sps: int | None
    glitch_filter_enable: int | None

    def members(self) -> dict[str, int | None]:
        return dict(vars(self))


@dataclass(frozen=True)
class ExtControls:
    """The external (LSIO-side) electrical controls driven into the shim."""

    drive_strength: int
    pull_en: int
    pull_sel: int
    gf_disable: int


@dataclass(frozen=True)
class Datapath:
    """The pad data and enable outputs of one instance."""

    gpio_out: int
    gpio_out_en: int
    gpio_in_en: int
    pad2core: int
    pad2core_ovrd: int


@dataclass(frozen=True)
class Planes:
    """Primary and secondary-function plane inputs plus the pad input."""

    core2pad: int
    core2pad_en: int
    pad2core_en: int
    core2pad_ovrd: int
    core2pad_en_ovrd: int
    pad2core_en_ovrd: int
    gpio_in: int


def random_seed() -> int:
    """Runner-provided seed (run_dv.py --seed -> RANDOM_SEED); default 1."""
    return int(os.environ.get("RANDOM_SEED", "1"), 0)


def field_mask(*, sw: str) -> int:
    """Mask of the CONTROL fields with the given software access."""
    mask = 0
    for _name, lsb, msb, access, *_rest in CTRL.GPIO_CTRL_CONTROL_REG_FIELDS:
        if access == sw:
            mask |= ((1 << (msb - lsb + 1)) - 1) << lsb
    return mask


CONTROL_RW_MASK = field_mask(sw="rw")


def control_word(
    *,
    drive_strength: int = CONTROL_DRIVE_STRENGTH_RESET,
    pull_enable: int = 0,
    pull_select: int = 0,
    schmitt_select: int = 0,
    config_enable: int = 0,
    hw2_ovrd: int = 0,
) -> int:
    """A CONTROL write value built through the generated register struct."""
    reg = CTRL.GPIO_CTRL_CONTROL_reg_u()
    reg.val = 0
    reg.f.drive_strength = drive_strength
    reg.f.pull_enable_n0_scan = pull_enable
    reg.f.pull_select = pull_select
    reg.f.schmitt_select = schmitt_select
    reg.f.config_enable = config_enable
    reg.f.hw2_ovrd = hw2_ovrd
    return reg.val


def default_electrical(variant: Variant) -> Electrical:
    """The parameter defaults of an instance: the two pull parameters.

    No parameter and no document sets the drive strength or the input
    conditioning in this state, so those members are not graded.
    """
    return Electrical(
        drive_strength=None,
        pull_en=variant.enable_pull,
        pull_sel=variant.use_pull_up,
        sps=None,
        glitch_filter_enable=None,
    )


def expected_electrical(
    variant: Variant,
    *,
    cold_reset: bool,
    ext_intf_sel: int,
    reg_lsio_sel: int,
    reg_lsio_disable: int,
    ext: ExtControls,
    control: int,
) -> tuple[str, Electrical]:
    """Owner of the electrical controls and the values the documents fix for it.

    The order and the sources are the documents'; the pins standing for each
    source and setting are the module docstring's PORT BINDING. An LSIO owner
    supplies drive strength and pull settings on the external control pins;
    how ``ext_gf_disable_i`` maps to the glitch-filter enable is not
    documented and is not graded. Register mode supplies all four CONTROL
    fields. ``gpio_sps`` is never graded.
    """
    reg = CTRL.GPIO_CTRL_CONTROL_reg_u()
    reg.val = control
    from_ext = Electrical(
        drive_strength=ext.drive_strength,
        pull_en=ext.pull_en,
        pull_sel=ext.pull_sel,
        sps=None,
        glitch_filter_enable=None,
    )
    from_reg = Electrical(
        drive_strength=reg.f.drive_strength,
        pull_en=reg.f.pull_enable_n0_scan,
        pull_sel=reg.f.pull_select,
        sps=None,
        glitch_filter_enable=reg.f.schmitt_select,
    )
    if cold_reset:
        return "cold-reset defaults", default_electrical(variant)
    if ext_intf_sel and not reg_lsio_disable:
        return "hardware LSIO", from_ext
    if reg.f.config_enable:
        return "CONTROL", from_reg
    if reg_lsio_sel and not reg_lsio_disable:
        return "software LSIO", from_ext
    return "defaults", default_electrical(variant)


def expected_datapath(planes: Planes, *, hw2_ovrd: int, force_primary: int) -> Datapath:
    """Pad data and enables for the given plane inputs and mux controls."""
    if hw2_ovrd and not force_primary:
        return Datapath(
            gpio_out=planes.core2pad_ovrd,
            gpio_out_en=planes.core2pad_en_ovrd,
            gpio_in_en=planes.pad2core_en_ovrd,
            pad2core=planes.gpio_in,
            pad2core_ovrd=planes.gpio_in,
        )
    return Datapath(
        gpio_out=planes.core2pad,
        gpio_out_en=planes.core2pad_en,
        gpio_in_en=planes.pad2core_en,
        pad2core=planes.gpio_in,
        pad2core_ovrd=0,
    )


class GpioShimTb:
    """Clock, both resets, one AXI master per instance, and pin-level access."""

    INPUTS = (
        "core2pad",
        "core2pad_en",
        "pad2core_en",
        "core2pad_ovrd",
        "core2pad_en_ovrd",
        "pad2core_en_ovrd",
        "force_primary",
        "ext_intf_sel",
        "reg_lsio_sel",
        "reg_lsio_disable",
        "ext_drive_strength",
        "ext_pull_en",
        "ext_pull_sel",
        "ext_gf_disable",
        "gpio_in",
    )

    def __init__(self, dut, name: str = "gpio_shim_tb") -> None:
        self.dut = dut
        self.log = logging.getLogger(f"cocotb.tb.{name}")
        self.seqs = {}
        self.checks = 0
        self.observed: dict[str, set] = {}

    # ------------------------------------------------------------------
    # Bring-up and resets
    # ------------------------------------------------------------------

    async def start(self, *, pad: int = 0) -> None:
        """Park the inputs, start the clock and the AXI masters, run both resets."""
        dut = self.dut
        for name in self.INPUTS:
            getattr(dut, name).value = 0
        dut.gpio_in.value = pad
        dut.rst_primary_n.value = 0
        dut.rst_cold_n.value = 0
        cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, "ns").start())
        for variant in VARIANTS:
            agent = OcahAxiLiteMasterAgent.from_prefix(
                dut,
                f"{variant.name}_axil",
                dut.clk,
                dut.rst_primary_n,
                name=f"{variant.name}_axil_host",
                timeout_cycles=1000,
            )
            self.seqs[variant.name] = agent.sequence
            await agent.start()
        await ClockCycles(dut.clk, 10)
        dut.rst_cold_n.value = 1
        dut.rst_primary_n.value = 1
        await ClockCycles(dut.clk, 10)
        self.log.info("bring-up complete: pad held at %d through cold reset", pad)

    async def assert_cold_reset(self) -> None:
        self.dut.rst_cold_n.value = 0
        await Timer(SETTLE_NS, "ns")

    async def release_cold_reset(self) -> None:
        self.dut.rst_cold_n.value = 1
        await Timer(SETTLE_NS, "ns")

    async def pulse_primary_reset(self, cycles: int = 5) -> None:
        """Assert the primary reset alone; the cold reset is not touched."""
        dut = self.dut
        dut.rst_primary_n.value = 0
        await ClockCycles(dut.clk, cycles)
        dut.rst_primary_n.value = 1
        await ClockCycles(dut.clk, cycles)

    async def settle(self) -> None:
        await Timer(SETTLE_NS, "ns")

    # ------------------------------------------------------------------
    # Register access
    # ------------------------------------------------------------------

    async def write_control(self, variant: Variant, value: int) -> None:
        await self.seqs[variant.name].write(CONTROL_ADDR, value)

    async def write_control_all(self, value: int) -> None:
        for variant in VARIANTS:
            await self.write_control(variant, value)
        await ClockCycles(self.dut.clk, 2)

    async def read_control(self, variant: Variant) -> int:
        return await self.seqs[variant.name].read(CONTROL_ADDR)

    async def read_control_fields(self, variant: Variant):
        reg = CTRL.GPIO_CTRL_CONTROL_reg_u()
        reg.val = await self.read_control(variant)
        return reg

    # ------------------------------------------------------------------
    # Pin-level stimulus and observation
    # ------------------------------------------------------------------

    def drive_ext(self, ext: ExtControls) -> None:
        dut = self.dut
        dut.ext_drive_strength.value = ext.drive_strength
        dut.ext_pull_en.value = ext.pull_en
        dut.ext_pull_sel.value = ext.pull_sel
        dut.ext_gf_disable.value = ext.gf_disable

    def drive_planes(self, planes: Planes) -> None:
        dut = self.dut
        dut.core2pad.value = planes.core2pad
        dut.core2pad_en.value = planes.core2pad_en
        dut.pad2core_en.value = planes.pad2core_en
        dut.core2pad_ovrd.value = planes.core2pad_ovrd
        dut.core2pad_en_ovrd.value = planes.core2pad_en_ovrd
        dut.pad2core_en_ovrd.value = planes.pad2core_en_ovrd
        dut.gpio_in.value = planes.gpio_in

    def _pin(self, variant: Variant, name: str) -> int:
        return int(getattr(self.dut, f"{variant.name}_{name}").value)

    def electrical(self, variant: Variant) -> Electrical:
        return Electrical(
            drive_strength=self._pin(variant, "drive_strength"),
            pull_en=self._pin(variant, "pull_en"),
            pull_sel=self._pin(variant, "pull_sel"),
            sps=self._pin(variant, "sps"),
            glitch_filter_enable=self._pin(variant, "glitch_filter_enable"),
        )

    def datapath(self, variant: Variant) -> Datapath:
        return Datapath(
            gpio_out=self._pin(variant, "gpio_out"),
            gpio_out_en=self._pin(variant, "gpio_out_en"),
            gpio_in_en=self._pin(variant, "gpio_in_en"),
            pad2core=self._pin(variant, "pad2core"),
            pad2core_ovrd=self._pin(variant, "pad2core_ovrd"),
        )

    def captured_strap(self, variant: Variant) -> int:
        return self._pin(variant, "captured_strap")

    def check(self, got, want, what: str) -> None:
        """Compare and count; every graded comparison of a test goes through here."""
        assert got == want, f"{what}: got {got}, expected {want}"
        self.checks += 1

    def check_electrical(self, variant: Variant, want: Electrical, what: str) -> None:
        """Grade the members the documents fix; record the others as observations."""
        got = self.electrical(variant).members()
        graded = {name: value for name, value in want.members().items() if value is not None}
        assert graded, f"{what}: nothing to grade"
        self.check({name: got[name] for name in graded}, graded, what)
        for name, value in got.items():
            if name not in graded:
                self.observe(f"{what.split(' (')[0]}: {name}", value)

    def observe(self, what: str, value) -> None:
        """Record a value no document states. Never compared, never counted."""
        self.observed.setdefault(what, set()).add(value)

    def log_observations(self) -> None:
        for what in sorted(self.observed):
            values = ", ".join(str(v) for v in sorted(self.observed[what]))
            self.log.info("OBSERVED (not graded): %s = {%s}", what, values)


__all__ = [
    "CLK_PERIOD_NS",
    "CONTROL_ADDR",
    "CONTROL_DRIVE_STRENGTH_RESET",
    "CONTROL_RW_MASK",
    "CTRL",
    "CTRL_SLOT_END",
    "VARIANTS",
    "Datapath",
    "Electrical",
    "ExtControls",
    "GpioShimTb",
    "Planes",
    "Variant",
    "control_field",
    "control_word",
    "default_electrical",
    "expected_datapath",
    "expected_electrical",
    "random_seed",
]
