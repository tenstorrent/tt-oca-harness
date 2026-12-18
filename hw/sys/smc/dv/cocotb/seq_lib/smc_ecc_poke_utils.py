# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The stored-word poke of `smc_cpu_mem_dv`, driven from cocotb.

The bound model XORs a two-bit mask into a word of a CPU memory macro on a
rising `tb_cpu_ecc_poke_en`. The poke is stimulus: it changes what the macro
holds and nothing else. What the CPU's ECC or parity logic does with the word
is read from the DUT by the caller.

Negative controls: `+smc_ecc_control=<name>[,<name>...]` names steps a run is to
spoil. `SKIP_<phase>` drops the poke of that phase; a sequence may define other
names. A run with a control can never pass: `ecc_controls_must_have_failed`
fails it by name when the spoiled checker did not.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

# `ecc_poke_target_i` codes of hw/sys/smc/dv/models/smc_cpu_mem_dv.sv.
POKE_SCRATCH = 0
POKE_DCACHE_DATA = 1
POKE_DCACHE_TAG = 2
POKE_ICACHE_DATA = 3
POKE_ICACHE_TAG = 4
POKE_ROM = 5
# All-ones selectors: every bank of the target, every word of the bank.
POKE_ALL_BANKS = 0x3F
POKE_ALL_ENTRIES = 0xFFFF_FFFF

# Every control name a sequence defines. A name outside this set is a typing
# error that would leave the run unspoiled, so it stops the run.
ECC_CONTROLS = frozenset(
    {
        "SKIP_SCRATCH_ONE_BIT",
        "SKIP_SCRATCH_TWO_BITS",
        "SKIP_ICACHE_DATA",
        "SKIP_ICACHE_TAG",
        "SKIP_ROM",
        "PLANT_DED_ICACHE",
        "PLANT_DED_ROM",
        "SKIP_DCACHE_DATA_SEC",
        "SKIP_DCACHE_TAG_SEC",
        "SKIP_DCACHE_TAG_DED",
        "SKIP_DCACHE_DATA_DED",
        "EXTRA_DCACHE_CORE",
        "PLANT_DED_DCACHE_SEC",
        "SKIP_DCACHE_CLEAN_SEC",
        "STORE_DCACHE_CLEAN_SEC",
    }
)
_used_controls: list[str] = []


def _asked_controls() -> list[str]:
    asked = [n for n in str(cocotb.plusargs.get("smc_ecc_control", "")).split(",") if n]
    unknown = sorted(set(asked) - ECC_CONTROLS)
    if unknown:
        raise ValueError(
            f"+smc_ecc_control names {unknown} are not negative controls of any sequence "
            f"(known: {sorted(ECC_CONTROLS)})"
        )
    return asked


def ecc_control(name: str) -> bool:
    """True when the run asked for negative control `name`; the use is recorded."""
    assert name in ECC_CONTROLS, f"{name} is not listed in ECC_CONTROLS"
    if name not in _asked_controls():
        return False
    if name not in _used_controls:
        _used_controls.append(name)
    cocotb.log.warning("NEGATIVE CONTROL %s is active: this run must fail", name)
    return True


def ecc_controls_must_have_failed() -> None:
    """Last statement of a sequence body: a control that left the run alive is a failure."""
    assert not _used_controls, (
        f"negative control(s) {_used_controls} were applied and no checker failed"
    )


def ecc_poke_idle() -> None:
    """Park every poke pin, so a later poke starts from a defined rising edge.

    Every sequence calls this first, so an unknown control name stops the run here.
    """
    _asked_controls()
    dut = cocotb.top
    dut.tb_cpu_ecc_poke_en.value = 0
    dut.tb_cpu_ecc_poke_entry.value = 0
    dut.tb_cpu_ecc_poke_mask.value = 0
    dut.tb_cpu_ecc_poke_target.value = POKE_SCRATCH
    dut.tb_cpu_ecc_poke_bank.value = 0
    dut.tb_cpu_ecc_poke_bit.value = 0


async def ecc_codeword_bits(target: int) -> int:
    """Codeword width of `target`, from the bound model (chipyard_4core_mem_pkg types)."""
    dut = cocotb.top
    dut.tb_cpu_ecc_poke_target.value = target
    await ClockCycles(dut.clk_smc_i, 2)
    width = int(dut.tb_cpu_ecc_poke_codeword_bits.value)
    assert width > 1, f"poke target {target}: codeword width {width} from the bound model"
    return width


async def ecc_poke(
    mask: int,
    *,
    target: int = POKE_SCRATCH,
    bank: int = 0,
    entry: int = 0,
    bit: int = 0,
    phase: str | None = None,
) -> None:
    """XOR `mask` into bits [bit+1:bit] of one word (or every word) of `target`."""
    assert 0 <= mask <= 0b11, f"poke mask 0x{mask:x} is wider than two bits"
    if phase is not None and f"SKIP_{phase}" in ECC_CONTROLS and ecc_control(f"SKIP_{phase}"):
        return
    # The model compiles only the scratch bank 0 single-word poke under
    # Verilator; any other selection would be dropped there without a trace.
    legacy = target == POKE_SCRATCH and bank == 0 and bit == 0 and entry != POKE_ALL_ENTRIES
    if not legacy and "verilator" in (getattr(cocotb, "SIM_NAME", "") or "").lower():
        raise RuntimeError(
            f"stored-word poke target {target} bank {bank} entry 0x{entry:x} bit {bit} is not "
            f"compiled into smc_cpu_mem_dv under Verilator (only scratch bank 0, one word, "
            f"bit 0 is); run this leaf on VCS"
        )
    dut = cocotb.top
    clk = dut.clk_smc_i
    dut.tb_cpu_ecc_poke_target.value = target
    dut.tb_cpu_ecc_poke_bank.value = bank
    dut.tb_cpu_ecc_poke_entry.value = entry
    dut.tb_cpu_ecc_poke_bit.value = bit
    dut.tb_cpu_ecc_poke_mask.value = mask
    await RisingEdge(clk)
    dut.tb_cpu_ecc_poke_en.value = 1
    await ClockCycles(clk, 2)
    dut.tb_cpu_ecc_poke_en.value = 0
    await ClockCycles(clk, 2)
