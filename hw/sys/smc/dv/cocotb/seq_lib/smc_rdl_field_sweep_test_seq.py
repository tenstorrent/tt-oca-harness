# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
# DV-TESTCASE-CONTRACT: SMC_COV_B4_009 ANCHOR: smc_rdl_field_sweep_test
# DV-TESTCASE-CONTRACT-REVISION: 1 RECORD-SHA256: 9843278d346aa785a345c4b6004a82cec7c2f7903d43ba2e131be90be0c68200
# DV-TESTCASE-CONTRACT-SOURCE: hw/sys/smc/dv/docs/SMC_VPLAN.adoc section 193 `smc_rdl_field_sweep_test` ENV: cocotb
"""RDL-contract sweep of the software-owned SMC CSR blocks over SEP_IN AXI.

Every address, reset value, field position and software-access type below comes
from the generated register map through :mod:`seq_lib.smc_rdl_regmap`, which
takes every field record from ``smc_reg.py`` (the shared ``ocah_regwalk``
model), rebuilds the register paths from the same header, and holds each path
to the ``smc_reg.py`` symbol it was rebuilt from. Nothing here is a
hand-transcribed address, mask
or reset word.

Each swept register is driven through one cycle and put back:

* read at reset -- bits no field of the register occupies must read 0, and every
  field whose RDL reset survives until software writes it must carry that reset;
* write each half of the register with its software-writable bits set, and read
  the whole register back after each half. The halves go out as separate
  narrower accesses, so the byte lanes over the other half are deasserted and
  each readback also proves the untouched half kept its value;
* write each half with the low pattern (0, or the RDL reset where a 0 is a
  hardware event) and read back again;
* restore the RDL reset and read it back.

A register with no field the contract makes software-writable with a pinned
readback gets the reset read alone. A register array gets that cycle on element
0 and then a phased pass over every element: all elements are given a signature
derived from their own index, all are read back while the signatures are
co-resident, and only then are they restored -- so an array folded onto one
physical register fails rather than returning the value just written through
the same address.

Fields the contract does not pin are never written by the generic cycle
(``RdlField.plain_rw``): hardware-driven, self-clearing, ``oneToSet`` and
read-side-effect fields have no written-value expectation. The CPU_CTRL ones
that carry a contract of their own are driven by ``_special_registers``.

Every remaining register of the swept blocks is left alone for a stated
reason. Where the RDL field contract is the reason (no field software can write
with a pinned readback: ``sw = r``, ``onwrite = woset``), the shared
``ocah_regwalk.write_reason`` gives it and ``_RDL_REFUSED`` says where each such
register is graded. ``_EXCLUDED`` names the registers that do hold plain storage
and what driving each would do here. ``_assert_partition`` accounts for every
register of those blocks through ``ocah_regwalk.ExclusionSet`` and fails on one
with no reason, on a hand entry the RDL already covers, and on a stale entry,
so a regenerated map cannot add or move one silently.

After the generic cycle, the special registers and the straps, the strobe legs
drive the CHIP_CONFIG and NDM_RESET registers of the miscellaneous wrapper with
all-ones and single-lane writes, and ISOLATE_REQ_SMC_REG with a write whose
WSTRB enables no lane:

* CHIP_CONFIG (chip_config.adoc, every register `R`): each register reads its
  pre-write value after an all-ones write and after each of the four single-lane
  writes; VERSION_LO / VERSION_HI also read their documented 0x000100A0 /
  0x00000000. CHIPLET_TYPE and LC_STATE are logged against their documented resets.
* NDMRESET_PROCESS (ndm_reset.adoc, `RW` 31:0): stores all ones and 0, and a
  0xA5 written in lane b alone changes only byte b.
* NDMRESET_REQUEST / NDMRESET_CLUSTER_COUNT (`R`): unchanged by an all-ones
  write and by 0xFF in each single lane.
* ISOLATE_REQ_SMC_REG: the zero-strobe write must answer within the driver's
  bound. reset_unit.rdl says it leaves the field unchanged, but the field is 0 here
  and a written 1 clears it, so it reads 0 either way: the value is logged.

memmap.adoc, Generated Register Blocks, says "A write to a read-only register, or to
the read-only fields of a register, answers `OKAY` and has no effect on those bits". So
OKAY is required of every write to a read-only CHIP_CONFIG or NDM_RESET register, and of
every half-register write whose strobed half holds read-only fields and no other field
(`_RO_HALF_REGS`). The sentence does not settle a write that also acts on writable
fields, with or without read-only ones beside them. For that write the section gives the
effect, which is compared, and no response, which is logged; the response to a write of a
half that no field occupies is logged with it. The zero-strobe write above has neither
compared. No document gives the response to a write at the adopter strap registers; it is
logged too.
"""

from __future__ import annotations

from collections import Counter

import cocotb
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp
from ocah_regwalk import ExclusionSet, Partition, RegInst, reg_masks, write_reason

from .smc_addr_map import smc_addr
from .smc_csr_seq_utils import RESP_NAME, SmcCsrSeq
from .smc_rdl_regmap import RdlReg, rdl_array, rdl_inst, rdl_register, rdl_registers_under

# Blocks this sequence owns. Every register instance under these prefixes has to
# be accounted for by _SWEPT, _SPECIAL, _STROBE_LEGS, _RDL_REFUSED or _EXCLUDED.
_BLOCKS: tuple[str, ...] = (
    "smc_misc_wrap/chip_config",
    "smc_misc_wrap/scratch_cold",
    "smc_misc_wrap/scratch_cold_warm",
    "smc_misc_wrap/ndm_reset",
    "dfx_ctrl",
    "smc_base_config",
    "smc_reset_unit",
    "smc_cpu_ctrl",
)

# Registers driven through the generic cycle, by RDL hierarchy path. A path with no
# index is a register array and is expanded over every element.
#
# CLOCK_GATE_CONTROL is last: its ones leg enables the activity clock gates of
# the DMA, mailbox, filter, remap, output-fabric, zeroer, I3C, AVS, I2C, UART
# and telemetry blocks at once, so it runs after every other register has been
# read back.
_SWEPT: tuple[str, ...] = (
    "smc_misc_wrap/scratch_cold/SCRATCH",
    "smc_misc_wrap/scratch_cold_warm/SCRATCH",
    "dfx_ctrl/STATUS_SMU",
    "dfx_ctrl/DEBUG_CTRL",
    "dfx_ctrl/DEBUG_BUS_MUX",
    "smc_reset_unit/ISOLATE_REQ_PINEN_REG",
    "smc_reset_unit/SYNC_REG",
    "smc_cpu_ctrl/RESET_VECTOR",
    "smc_cpu_ctrl/CORE_RESET_PULSE_COUNT",
    "smc_cpu_ctrl/RESET_TIMEOUT",
    "smc_cpu_ctrl/WDT_TIMEOUT",
    "smc_cpu_ctrl/TEST_CTRL",
    "smc_cpu_ctrl/SCRATCH",
    "smc_cpu_ctrl/WB_PC_CORE0",
    "smc_cpu_ctrl/WB_PC_CORE1",
    "smc_cpu_ctrl/WB_PC_CORE2",
    "smc_cpu_ctrl/WB_PC_CORE3",
    "smc_cpu_ctrl/SMC_ATTRIBUTES",
    "smc_cpu_ctrl/DUMMY_ROM_0",
    "smc_cpu_ctrl/DUMMY_ROM_1",
    "smc_cpu_ctrl/DUMMY_ROM_2",
    "smc_cpu_ctrl/DUMMY_ROM_3",
    "smc_cpu_ctrl/DUMMY_ROM_NULL",
    "smc_base_config/HANG_DET_SYS_AXI_CTRL",
    "smc_base_config/HANG_DET_SYS_AXI_TIMEOUT_THRESHOLD",
    "smc_base_config/HANG_DET_SEP_AXI_CTRL",
    "smc_base_config/HANG_DET_SEP_AXI_TIMEOUT_THRESHOLD",
    "smc_base_config/HANG_DET_DATA_ACCEL_CTRL",
    "smc_base_config/HANG_DET_DATA_ACCEL_TIMEOUT_THRESHOLD",
    "smc_base_config/CLOCK_GATE_CONTROL",
)

# Registers whose RDL contract is not "the write lands and the read returns it",
# driven by _special_registers with the contract each one declares.
_SPECIAL: tuple[str, ...] = (
    "smc_cpu_ctrl/WDT_TIMEOUT_RESET",
    "smc_cpu_ctrl/MUTEX",
    "smc_cpu_ctrl/SEMA",
    "smc_cpu_ctrl/REFERENCE_COUNTER",
)

# Registers driven only by the strobe legs (_chip_config_legs, _ndm_legs and
# _isolate_zero_strobe).
_STROBE_LEGS: tuple[str, ...] = (
    "smc_misc_wrap/chip_config/VERSION_LO",
    "smc_misc_wrap/chip_config/VERSION_HI",
    "smc_misc_wrap/chip_config/CHIPLET_TYPE",
    "smc_misc_wrap/chip_config/LC_STATE",
    "smc_misc_wrap/ndm_reset/NDMRESET_REQUEST",
    "smc_misc_wrap/ndm_reset/NDMRESET_PROCESS",
    "smc_misc_wrap/ndm_reset/NDMRESET_CLUSTER_COUNT",
    "smc_reset_unit/ISOLATE_REQ_SMC_REG",
)

# Registers of the swept blocks the RDL field contract itself keeps out of a
# write/readback cycle: no field is software-writable with a pinned readback.
# The decision is ``_rdl_refusal`` (the shared ``ocah_regwalk.write_reason``),
# not this table; the table records where each one is graded, and
# ``_assert_partition`` fails when the two disagree.
_RDL_REFUSED: dict[str, str] = {
    "smc_base_config/LOCAL_BASE": "read back by smc_dual_base_addressing_test",
    "smc_base_config/REGION_SIZE": "the ignored write is graded by smc_clk_ratio_base_config_test",
    "smc_reset_unit/SS_CONFIG_LOCK": (
        "only a cold reset clears it, so a restore leg could not put it back"
    ),
    "smc_reset_unit/SS_RESET_COMPLETE": "driven by smc_ss_reset_complete_test",
    "smc_reset_unit/SS_COLD_RESET_LOCK": (
        "only a cold reset clears it, so a restore leg could not put it back"
    ),
    "smc_reset_unit/ISOLATE_REQ_VIS": "pin visibility; driven by smc_flr_sanity_test",
    "smc_reset_unit/ISOLATE_REQ_ACK_CAPTURE": (
        "hardware writes it when the isolation sequence asserts the cool reset"
    ),
    "smc_cpu_ctrl/RESET_VECTOR_LOCK": (
        "only a primary reset clears it, and once set it freezes RESET_VECTOR; "
        "driven by smc_cpu_reset_vector_strap_test"
    ),
}

# Registers of the swept blocks that hold plain software-writable storage and
# that this sequence still leaves alone, with what driving each one here would
# do. The RDL does not state these reasons.
_EXCLUDED: dict[str, str] = {
    "smc_base_config/GLOBAL_BASE": (
        "base of the outbound aperture every SEP_IN request above the local "
        "window is routed through"
    ),
    "smc_cpu_ctrl/RESET_CTRL": (
        "per-core and uncore reset levels plus the four core reset-pulse starts"
    ),
    "smc_reset_unit/SS_CONFIG": "driven by smc_reset_unit_sanity_test",
    "smc_reset_unit/SS_COLD_RESET_N": "driven by smc_reset_unit_sanity_test",
    "smc_reset_unit/SS_WARM_RESET_N": "subsystem warm resets, asserted by writing 0",
    "smc_reset_unit/SS_CONFIG_HOLD": "driven by smc_reset_unit_sanity_test",
    "smc_reset_unit/SS_SRAM_HOLD": "driven by smc_reset_unit_sanity_test",
    "smc_reset_unit/SS_CRITICAL_HOLD": "driven by smc_reset_unit_sanity_test",
    "smc_reset_unit/SS_DEBUG_HOLD": "driven by smc_reset_unit_sanity_test",
    "smc_reset_unit/SS_FORCE_TO_REF_CLK": "driven by smc_reset_unit_sanity_test",
    "smc_reset_unit/ISOLATE_REQ_REG": "driven by smc_reset_unit_sanity_test",
    "smc_reset_unit/ISOLATE_REQ_SMCEN_REG": "driven by smc_reset_unit_sanity_test",
    "smc_reset_unit/ISOLATE_REQ_FLR_COUNTER_VALUE": "driven by smc_flr_sanity_test",
    "smc_reset_unit/ISOLATE_REQ_FLR_RESET_COUNTER_VALUE": "driven by smc_flr_sanity_test",
}

# Signature for element i of a register array: a fixed marker, the index, and
# the index again inverted, so element i cannot be satisfied by element j's
# value and a zeroed or tied-off element cannot be satisfied at all.
_ARRAY_SIGNATURE_MARKER = 0x5EED_0000


def _array_signature(index: int) -> int:
    return _ARRAY_SIGNATURE_MARKER | (0x100 * index) | (index ^ 0xA5)


# cpu_ctrl.rdl SEMA.sema: "Writing to this register will inc/dec the semaphore
# value. The written value is treated as a signed number using 2s compliment."
_SEMA_STEP = 1

# cpu_ctrl.rdl MUTEX.mutex, reset 1: "Reads will attempt to acquire mutex, 1 on
# success. If the mutex is already acquired, the read will return 0. To release
# the mutex, write any value to the register."
_MUTEX_FREE = 1
_MUTEX_HELD = 0

# doc/trm/src/clock_domains.adoc (Reference Counter),
# CPU_CTRL.REFERENCE_COUNTER: a free-running counter on the always-on reference
# clock, "advancing continuously from reset". cpu_ctrl.rdl makes the field `sw =
# rw; hw = rw`, so software both reads it and loads it, and the counter resumes
# from the loaded value.
_REF_COUNTER_SETTLE = 64

# The straps block belongs to the open integration, not to smc.sv; the SMC map
# places it in the mandatory region of the adopter external window, and
# straps.rdl makes both `sw = r; hw = w`. What they hold is whatever the
# integration latched from the bonded pads at cold reset, so the value is read
# once and held against the write, not predicted.
_STRAPS_BLOCK = "smc_external/mandatory/straps"
_STRAPS_REGS = ("STRAPS_LO", "STRAPS_HI")
_STRAPS_WRITE_PATTERN = 0xFFFF_FFFF

# Swept registers with a half that holds read-only fields and no other field
# (cpu_ctrl.rdl: `core_resets_done`, and the live status fields of
# RESET_TIMEOUT). The cycle writes that half three times: ones, low, restore.
_RO_HALF_REGS = ("smc_cpu_ctrl/CORE_RESET_PULSE_COUNT", "smc_cpu_ctrl/RESET_TIMEOUT")
_RO_HALF_WRITES = 3

# A software load of REFERENCE_COUNTER crosses into the reference-clock domain
# and the count returns through the synchroniser, so the readback that first
# shows the loaded value is some accesses after the write. The contract is
# write-then-poll; a counter that never shows the load within this many
# readbacks fails.
_REF_COUNTER_LOAD_POLLS = 16

# VERSION_LO / VERSION_HI are `R` and read their RDL reset; the documented
# resets of CHIPLET_TYPE / LC_STATE are logged only.
_VERSION_REGS = ("VERSION_LO", "VERSION_HI")
_CHIPCFG_RESET_DOC = {"CHIPLET_TYPE": 0x0, "LC_STATE": 0xF}

_LANES = 4
_LANE_ONES = 0xFF
_NDM_LANE_BYTE = 0xA5
_ZERO_STROBE_WDATA = 0x0000_0001

# Ordered fence of CHK-NONVAC.
_FENCE_TERMS = (
    "EXISTING-SWEEP",
    "CHIPCFG-ALLONES",
    "CHIPCFG-LANES",
    "NDM-ALLONES",
    "NDM-LANES",
    "NDM-RO",
    "ISO-ZERO-STROBE",
)


def _straps_base() -> int:
    return smc_addr("SMC_TOP_SMC_EXTERNAL_MANDATORY_STRAPS_BASE_ADDR")


def _rdl_refusal(inst: RegInst) -> str | None:
    """The RDL reason a write/readback cycle proves nothing on ``inst``, or None.

    None wherever the register holds a plain read-write field: the generic cycle
    writes only those bits (``RdlReg.rw_mask``). With none, the shared
    ``write_reason`` names the first field shape that keeps the written value
    from coming back. ``require_reset=False`` because this sweep does prove
    write/readback on storage that declares no reset.
    """
    if reg_masks(inst).plain_rw:
        return None
    return write_reason(inst, require_reset=False)


def _assert_partition() -> Partition:
    """Every register of the swept blocks is driven, or left alone for a reason.

    The registers no leg drives are accounted through the shared
    ``ExclusionSet``: each needs the RDL reason of ``_rdl_refusal`` or a hand
    entry of ``_EXCLUDED``, and ``account`` raises on one with neither. A hand
    entry for a register the RDL already refuses, an RDL-refused register
    ``_RDL_REFUSED`` does not list (or the reverse), a driven register that is
    also named as left alone, and a name the generated map no longer has all
    fail here.
    """
    regs = tuple(reg for block in _BLOCKS for reg in rdl_registers_under(block))
    in_map = {reg.base_path for reg in regs}
    driven = set(_SWEPT) | set(_SPECIAL) | set(_STROBE_LEGS)
    named = set(_EXCLUDED) | set(_RDL_REFUSED)
    stale = sorted((driven | named) - in_map)
    assert not stale, "named registers that the generated map no longer has: " + ", ".join(stale)
    both = sorted(driven & named) + sorted(set(_EXCLUDED) & set(_RDL_REFUSED))
    assert not both, "registers named in two lists of this sequence: " + ", ".join(both)

    rest = tuple(reg for reg in regs if reg.base_path not in driven)
    insts = {reg.path: rdl_inst(reg.path) for reg in rest}
    refused = {reg.base_path for reg in rest if _rdl_refusal(insts[reg.path]) is not None}
    redundant = sorted(refused & set(_EXCLUDED))
    assert not redundant, (
        "hand exclusions the RDL field contract already covers (move them to _RDL_REFUSED): "
        + ", ".join(redundant)
    )
    assert refused == set(_RDL_REFUSED), (
        "_RDL_REFUSED does not match the registers the RDL keeps out of a write/readback "
        f"cycle: missing {sorted(refused - set(_RDL_REFUSED))}, "
        f"not refused by the RDL {sorted(set(_RDL_REFUSED) - refused)}"
    )
    hand = ExclusionSet(
        named={
            (insts[reg.path].block, insts[reg.path].name): _EXCLUDED[reg.base_path]
            for reg in rest
            if reg.base_path in _EXCLUDED
        }
    )
    try:
        return hand.account(insts.values(), _rdl_refusal, admitted=(), strict=True)
    except LookupError as exc:
        raise AssertionError(
            "the generated register map carries registers of the swept blocks that this "
            f"sequence neither drives nor names a reason to leave alone: {exc}"
        ) from exc


class smc_rdl_field_sweep_test_seq(SmcCsrSeq):
    """Drive every software-owned field of the swept CSR blocks and restore it."""

    def __init__(self, name: str = "smc_rdl_field_sweep_test_seq") -> None:
        super().__init__(name)
        self.registers_swept = 0
        self.write_groups = 0
        self.value_checks = 0
        self.fence: list[tuple[str, int, int]] = []
        self.waits: list[tuple[str, int, bool, bool, str]] = []
        self.strobe_compares = 0
        # Responses to the partial writes whose response no document gives.
        self.partial_resps: Counter[str] = Counter()
        # Half-register writes that answered OKAY on read-only fields alone, per register.
        self.ro_half_writes: Counter[str] = Counter()
        self.zero_strobe_wait: tuple[str, int, bool, bool, str] | None = None

    # -- checking --------------------------------------------------------

    @staticmethod
    def _word_mask(reg: RdlReg) -> int:
        return (1 << (reg.width_bytes * 8)) - 1

    async def _read_check(self, reg: RdlReg, label: str, model: int) -> int:
        value = await self.csr_read(f"{reg.path}:{label}", reg.addr, length=reg.width_bytes)
        value &= self._word_mask(reg)

        unimplemented = value & ~reg.declared_mask & self._word_mask(reg)
        assert unimplemented == 0, (
            f"{reg.path} @ 0x{reg.addr:08x} [{label}]: read "
            f"0x{value:0{reg.width_bytes * 2}x}, which drives 0x{unimplemented:x} in bits "
            f"no field of the register occupies (declared 0x{reg.declared_mask:x})"
        )

        got_rw = value & reg.rw_mask
        want_rw = model & reg.rw_mask
        assert got_rw == want_rw, (
            f"{reg.path} @ 0x{reg.addr:08x} [{label}]: software-writable bits read "
            f"0x{got_rw:x}, the register contract says 0x{want_rw:x}"
        )

        pinned_ro = reg.static_mask & ~reg.rw_mask
        assert value & pinned_ro == reg.reset_word & pinned_ro, (
            f"{reg.path} @ 0x{reg.addr:08x} [{label}]: bits software cannot write read "
            f"0x{value & pinned_ro:x}, their RDL reset is 0x{reg.reset_word & pinned_ro:x}"
        )
        self.value_checks += 1
        return value

    # -- generic cycle ---------------------------------------------------

    async def _partial_write(self, name: str, addr: int, data: int, length: int) -> None:
        """Write part of a writable register; count the response, which no document gives."""
        self.partial_resps[RESP_NAME[await self.csr_write_observed(name, addr, data, length)]] += 1

    async def _half_write(self, reg: RdlReg, tag: str, offset: int, data: int, width: int) -> None:
        """Write one half; require OKAY where the half holds read-only fields only."""
        name = f"{reg.path}:{tag}@{offset}"
        gmask = ((1 << (width * 8)) - 1) << (offset * 8)
        strobed = [field.access for field in reg.fields if field.mask & gmask]
        if not strobed or any(access != "read-only" for access in strobed):
            await self._partial_write(name, reg.addr + offset, data, width)
            return
        resp = await self.csr_write_observed(name, reg.addr + offset, data, width)
        assert resp == 0, (
            f"{name} @ 0x{reg.addr + offset:08x}: a write whose strobed bytes hold read-only "
            f"fields only answered {RESP_NAME[resp]}; a write to the read-only fields of a "
            f"register answers OKAY (memmap.adoc, Generated Register Blocks)"
        )
        self.ro_half_writes[reg.path] += 1

    async def _granule_cycle(self, reg: RdlReg, low_value: int) -> None:
        """Half-register writes with the other half's byte lanes deasserted."""
        half = reg.width_bytes // 2
        granules = ((0, half), (half, half))
        model = reg.reset_word
        await self._read_check(reg, "reset", model)

        for pattern, tag in ((reg.rw_mask, "ones"), (low_value, "low")):
            for offset, width in granules:
                gmask = ((1 << (width * 8)) - 1) << (offset * 8)
                touched = reg.rw_mask & gmask
                await self._half_write(reg, tag, offset, (pattern & gmask) >> (offset * 8), width)
                model = (model & ~touched) | (pattern & touched)
                self.write_groups += 1
                await self._read_check(reg, f"{tag}@{offset}", model)

        for offset, width in granules:
            gmask = ((1 << (width * 8)) - 1) << (offset * 8)
            await self._half_write(
                reg, "restore", offset, (reg.reset_word & gmask) >> (offset * 8), width
            )
        await self._read_check(reg, "restore", reg.reset_word)

    async def _array_pass(self, regs: tuple[RdlReg, ...]) -> None:
        """Co-resident signature pass over every element of a register array."""
        for index, reg in enumerate(regs):
            await self.csr_write(
                f"{reg.path}:signature",
                reg.addr,
                _array_signature(index) & reg.rw_mask,
                length=reg.width_bytes,
            )
            self.write_groups += 1
        for index, reg in enumerate(regs):
            signature = _array_signature(index) & reg.rw_mask
            await self._read_check(reg, "signature", (reg.reset_word & ~reg.rw_mask) | signature)
        for reg in regs:
            await self.csr_write(
                f"{reg.path}:restore", reg.addr, reg.reset_word, length=reg.width_bytes
            )
        for reg in regs:
            await self._read_check(reg, "restore", reg.reset_word)

    async def _sweep(self) -> None:
        for path in _SWEPT:
            try:
                regs: tuple[RdlReg, ...] = (rdl_register(path),)
            except KeyError:
                regs = rdl_array(path)
            head = regs[0]
            if head.rw_mask == 0:
                # Read-only register: the reset read is the whole cycle, so it
                # has to be able to fail on its own.
                assert head.declared_mask != self._word_mask(head) or head.static_mask, (
                    f"{path} has no software-writable field and no bit whose value the "
                    f"RDL pins, so a reset read of it could not fail"
                )
                for reg in regs:
                    await self._read_check(reg, "reset", reg.reset_word)
                    self.registers_swept += 1
                continue
            await self._granule_cycle(head, 0)
            self.registers_swept += 1
            if len(regs) > 1:
                await self._array_pass(regs)
                self.registers_swept += len(regs) - 1

    # -- registers with a contract of their own --------------------------

    async def _wdt_timeout_reset(self) -> None:
        reg = rdl_register("smc_cpu_ctrl/WDT_TIMEOUT_RESET")
        pulse_bits = 0
        for field in reg.fields:
            pulse_bits |= field.mask
        await self.csr_write(
            "WDT_TIMEOUT_RESET:pulse", reg.addr, pulse_bits, length=reg.width_bytes
        )
        self.write_groups += 1
        after = await self.csr_read("WDT_TIMEOUT_RESET:after", reg.addr, length=reg.width_bytes)
        assert after & pulse_bits == 0, (
            f"WDT_TIMEOUT_RESET @ 0x{reg.addr:08x}: wrote 0x{pulse_bits:x} into fields the RDL "
            f"marks singlepulse, which are visible to hardware for one clock and clear "
            f"themselves, but the readback still carries 0x{after & pulse_bits:x}"
        )
        self.value_checks += 1
        half = reg.width_bytes // 2
        await self._partial_write("WDT_TIMEOUT_RESET:upper", reg.addr + half, 0, half)
        self.write_groups += 1
        after = await self.csr_read("WDT_TIMEOUT_RESET:upper_rb", reg.addr, length=reg.width_bytes)
        assert after & pulse_bits == 0, (
            f"WDT_TIMEOUT_RESET @ 0x{reg.addr:08x}: reads 0x{after & pulse_bits:x} after a "
            f"write whose byte lanes over those fields were deasserted"
        )
        self.value_checks += 1

    async def _mutex(self) -> None:
        for reg in rdl_array("smc_cpu_ctrl/MUTEX"):
            first = await self.csr_read(f"{reg.path}:acquire", reg.addr, length=reg.width_bytes)
            assert first & 1 == _MUTEX_FREE, (
                f"{reg.path} @ 0x{reg.addr:08x}: the acquiring read returned {first & 1}; the "
                f"RDL reset is the free mutex, so it must return {_MUTEX_FREE}"
            )
            held = await self.csr_read(f"{reg.path}:held", reg.addr, length=reg.width_bytes)
            assert held & 1 == _MUTEX_HELD, (
                f"{reg.path} @ 0x{reg.addr:08x}: a second read while the mutex was held "
                f"returned {held & 1}, not {_MUTEX_HELD}, so it was handed out twice"
            )
            await self.csr_write(f"{reg.path}:release", reg.addr, 0, length=reg.width_bytes)
            self.write_groups += 1
            freed = await self.csr_read(f"{reg.path}:reacquire", reg.addr, length=reg.width_bytes)
            assert freed & 1 == _MUTEX_FREE, (
                f"{reg.path} @ 0x{reg.addr:08x}: a write released the mutex but the next read "
                f"returned {freed & 1}, not {_MUTEX_FREE}"
            )
            self.value_checks += 3

    async def _semaphore(self) -> None:
        for reg in rdl_array("smc_cpu_ctrl/SEMA"):
            width = max(field.offset + field.width for field in reg.fields)
            modulus = 1 << width
            start = await self.csr_read(f"{reg.path}:start", reg.addr, length=reg.width_bytes)
            start &= modulus - 1
            assert start == reg.reset_word, (
                f"{reg.path} @ 0x{reg.addr:08x}: reads 0x{start:x} before any increment, its "
                f"RDL reset is 0x{reg.reset_word:x}"
            )
            await self.csr_write(f"{reg.path}:inc", reg.addr, _SEMA_STEP, length=reg.width_bytes)
            self.write_groups += 1
            up = await self.csr_read(f"{reg.path}:inc_rb", reg.addr, length=reg.width_bytes)
            assert up & (modulus - 1) == (start + _SEMA_STEP) % modulus, (
                f"{reg.path} @ 0x{reg.addr:08x}: a write of +{_SEMA_STEP} moved the semaphore "
                f"from 0x{start:x} to 0x{up & (modulus - 1):x}"
            )
            await self.csr_write(
                f"{reg.path}:dec", reg.addr, (-_SEMA_STEP) % modulus, length=reg.width_bytes
            )
            self.write_groups += 1
            down = await self.csr_read(f"{reg.path}:dec_rb", reg.addr, length=reg.width_bytes)
            assert down & (modulus - 1) == start, (
                f"{reg.path} @ 0x{reg.addr:08x}: a write of -{_SEMA_STEP} left the semaphore at "
                f"0x{down & (modulus - 1):x}, not back at 0x{start:x}"
            )
            self.value_checks += 3

    async def _reference_counter(self) -> None:
        reg = rdl_register("smc_cpu_ctrl/REFERENCE_COUNTER")
        running = await self.csr_read("REFERENCE_COUNTER:running", reg.addr, length=reg.width_bytes)
        assert running > reg.reset_word, (
            f"REFERENCE_COUNTER @ 0x{reg.addr:08x}: reads 0x{running:x}, still at or below its "
            f"reset 0x{reg.reset_word:x} well past reset release, so it is not advancing"
        )
        await self.csr_write("REFERENCE_COUNTER:load", reg.addr, 0, length=reg.width_bytes)
        self.write_groups += 1
        loaded = running
        for _ in range(_REF_COUNTER_LOAD_POLLS):
            loaded = await self.csr_read(
                "REFERENCE_COUNTER:loaded", reg.addr, length=reg.width_bytes
            )
            if loaded < running:
                break
        assert loaded < running, (
            f"REFERENCE_COUNTER @ 0x{reg.addr:08x}: `sw = rw`, but {_REF_COUNTER_LOAD_POLLS} "
            f"readbacks after a software write of 0 it still reads 0x{loaded:x} against "
            f"0x{running:x} before the write, so the write did not load the counter"
        )
        await ClockCycles(cocotb.top.clk_smc_i, _REF_COUNTER_SETTLE)
        resumed = await self.csr_read("REFERENCE_COUNTER:resumed", reg.addr, length=reg.width_bytes)
        assert resumed > loaded, (
            f"REFERENCE_COUNTER @ 0x{reg.addr:08x}: 0x{loaded:x} right after the write and "
            f"0x{resumed:x} {_REF_COUNTER_SETTLE} clk_smc_i cycles later; the counter stopped "
            f"instead of resuming from the loaded value"
        )
        self.value_checks += 3

    # -- adopter straps window -------------------------------------------

    async def _straps_window(self) -> None:
        base = _straps_base()
        captured: dict[str, int] = {}
        resps: list[str] = []
        for label in _STRAPS_REGS:
            reg = rdl_register(f"{_STRAPS_BLOCK}/{label}")
            addr = reg.addr
            declared = reg.declared_mask
            value = await self.csr_read(f"{label}:capture", addr)
            captured[label] = value
            outside = value & ~declared & 0xFFFF_FFFF
            assert outside == 0, (
                f"{label} @ 0x{addr:08x}: reads 0x{value:08x}, which drives 0x{outside:x} "
                f"outside the 0x{declared:08x} its RDL field occupies"
            )
            resp = await self.csr_write_observed(f"{label}:write", addr, _STRAPS_WRITE_PATTERN)
            resps.append(RESP_NAME[resp])
            self.write_groups += 1
            after = await self.csr_read(f"{label}:after_write", addr)
            assert after == value, (
                f"{label} @ 0x{addr:08x}: straps.rdl makes it `sw = r`, but a software write of "
                f"0x{_STRAPS_WRITE_PATTERN:08x} changed the readback from 0x{value:08x} to "
                f"0x{after:08x}"
            )
            self.value_checks += 2
        cocotb.log.info(
            "CHK-RDL-STRAPS-RO: both adopter strap capture registers at 0x%08x read with "
            "every undeclared bit 0 (STRAPS_LO=0x%08x STRAPS_HI=0x%08x), and a software "
            "write of 0x%08x left both unchanged, which is the `sw = r` contract of "
            "straps.rdl; the writes answered %s, not compared",
            base,
            captured["STRAPS_LO"],
            captured["STRAPS_HI"],
            _STRAPS_WRITE_PATTERN,
            ", ".join(resps),
        )

    # -- strobe legs -----------------------------------------------------

    def _mark(self, term: str, count: int) -> None:
        assert count > 0, f"fence term {term} recorded with a zero count"
        self.fence.append((term, count, int(get_sim_time("ps"))))

    async def _access(
        self,
        name: str,
        addr: int,
        data: int | None = None,
        wstrb: int | None = None,
        allow_error: bool = False,
    ) -> SmcSysAxiItem:
        """One SEP_IN access whose bound and outcome are recorded in `waits`.

        `allow_error` hands a non-OKAY response back to the caller, which
        compares or logs it; a missing response always fails, since
        `allow_timeout` stays False.
        """
        item = SmcSysAxiItem(f"{'rd' if data is None else 'wr'}_{name}")
        item.op = SmcSysAxiOp.READ if data is None else SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = 4
        if data is not None:
            item.wdata = data
            item.wstrb = wstrb
        item.allow_error = allow_error
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        bound = item.timeout_ns or self.cfg.axi_timeout_ns
        last = f"resp={item.resp_code}" + ("" if data is not None else f" rdata=0x{item.rdata:x}")
        self.waits.append((name, bound, item.allow_timeout, item.timed_out, last))
        cocotb.log.info(
            "wait %s: bound %d ns, allow_timeout=%s, timed_out=%s, last state %s",
            name,
            bound,
            item.allow_timeout,
            item.timed_out,
            last,
        )
        assert not item.timed_out and item.resp_ok, (
            f"{name} @ 0x{addr:08x}: no accepted response within {bound} ns "
            f"(allow_timeout={item.allow_timeout} timed_out={item.timed_out} "
            f"resp_code={item.resp_code})"
        )
        assert item.resp_code is not None, (
            f"{name} @ 0x{addr:08x}: the response code did not resolve to 0/1 (X/Z)"
        )
        if data is None:
            assert isinstance(item.rdata, int), f"{name}: readback unresolved {item.rdata!r}"
        return item

    async def _read(self, name: str, addr: int) -> int:
        return (await self._access(name, addr)).rdata

    async def _ro_write_unchanged(
        self, reg: RdlReg, tag: str, data: int, wstrb: int, pre: int
    ) -> None:
        """Write a read-only register; require OKAY and that it still reads `pre`."""
        name = reg.path.rsplit("/", 1)[-1]
        item = await self._access(f"{name}:{tag}", reg.addr, data, wstrb=wstrb, allow_error=True)
        assert item.resp_code == 0, (
            f"{reg.path} @ 0x{reg.addr:08x}: a write of 0x{data:08x} with WSTRB 0x{wstrb:x} "
            f"answered {RESP_NAME[item.resp_code]}; a write to a read-only register answers "
            f"OKAY (memmap.adoc, Generated Register Blocks)"
        )
        self.write_groups += 1
        after = await self._read(f"{name}:{tag}_rb", reg.addr)
        assert after == pre, (
            f"{reg.path} @ 0x{reg.addr:08x}: read-only, but after writing 0x{data:08x} with "
            f"WSTRB 0x{wstrb:x} it reads 0x{after:08x} against 0x{pre:08x} before the write"
        )
        self.value_checks += 1
        self.strobe_compares += 1

    async def _chip_config_legs(self) -> None:
        regs = [
            rdl_register(f"smc_misc_wrap/chip_config/{n}")
            for n in ("VERSION_LO", "VERSION_HI", "CHIPLET_TYPE", "LC_STATE")
        ]
        pre: dict[str, int] = {}
        start = self.strobe_compares
        reset: dict[str, int] = {}
        for reg in regs:
            name = reg.path.rsplit("/", 1)[-1]
            reset[name] = reg.reset_word
            pre[name] = await self._read(f"{name}:pre", reg.addr)
            await self._ro_write_unchanged(reg, "ones", 0xFFFF_FFFF, 0xF, pre[name])
        for name in _VERSION_REGS:
            assert pre[name] == reset[name], (
                f"chip_config/{name}: reads 0x{pre[name]:08x}, its RDL reset is 0x{reset[name]:08x}"
            )
            self.value_checks += 1
            self.strobe_compares += 1
        self._mark("CHIPCFG-ALLONES", self.strobe_compares - start)
        cocotb.log.info(
            "CHK-RDL-CHIPCFG-ALLONES: VERSION_LO=0x%08X VERSION_HI=0x%X CHIPLET_TYPE=pre(0x%X) "
            "LC_STATE=pre(0x%X) after 0xFFFFFFFF WSTRB 0xF; CHIPLET_TYPE doc reset 0x%X, LC_STATE "
            "doc reset 0x%X (logged); each write answered OKAY",
            pre["VERSION_LO"],
            pre["VERSION_HI"],
            pre["CHIPLET_TYPE"],
            pre["LC_STATE"],
            _CHIPCFG_RESET_DOC["CHIPLET_TYPE"],
            _CHIPCFG_RESET_DOC["LC_STATE"],
        )

        start = self.strobe_compares
        for reg in regs:
            name = reg.path.rsplit("/", 1)[-1]
            for b in range(_LANES):
                await self._ro_write_unchanged(
                    reg, f"lane{b}", _LANE_ONES << (8 * b), 1 << b, pre[name]
                )
        lanes = self.strobe_compares - start
        assert lanes == len(regs) * _LANES, f"{lanes} single-lane compares ran"
        self._mark("CHIPCFG-LANES", lanes)
        cocotb.log.info(
            "CHK-RDL-CHIPCFG-LANES: %d/%d single-lane writes answered OKAY, readback == pre-write",
            lanes,
            len(regs) * _LANES,
        )

    async def _ndm_legs(self) -> None:
        proc = rdl_register("smc_misc_wrap/ndm_reset/NDMRESET_PROCESS")
        start = self.strobe_compares
        before = await self._read("NDMRESET_PROCESS:pre", proc.addr)
        seen: list[int] = []
        for word in (0xFFFF_FFFF, 0x0000_0000):
            await self._access(f"NDMRESET_PROCESS:0x{word:08x}", proc.addr, word, wstrb=0xF)
            self.write_groups += 1
            rb = await self._read(f"NDMRESET_PROCESS:0x{word:08x}_rb", proc.addr)
            assert rb == word, (
                f"NDMRESET_PROCESS @ 0x{proc.addr:08x}: `RW` 31:0, wrote 0x{word:08x} and read "
                f"back 0x{rb:08x}"
            )
            seen.append(rb)
            self.value_checks += 1
            self.strobe_compares += 1
        self._mark("NDM-ALLONES", self.strobe_compares - start)
        cocotb.log.info(
            "CHK-RDL-NDM-ALLONES: PROCESS=0x%08X then 0x%08X (pre-write 0x%08X)",
            seen[0],
            seen[1],
            before,
        )

        start = self.strobe_compares
        model = 0
        seen = []
        for b in range(_LANES):
            data = _NDM_LANE_BYTE << (8 * b)
            item = await self._access(
                f"NDMRESET_PROCESS:lane{b}", proc.addr, data, wstrb=1 << b, allow_error=True
            )
            self.partial_resps[RESP_NAME[item.resp_code]] += 1
            self.write_groups += 1
            model |= data
            rb = await self._read(f"NDMRESET_PROCESS:lane{b}_rb", proc.addr)
            assert rb == model, (
                f"NDMRESET_PROCESS @ 0x{proc.addr:08x}: after 0x{data:08x} with WSTRB "
                f"0x{1 << b:x} it reads 0x{rb:08x}, expected 0x{model:08x}"
            )
            seen.append(rb)
            self.value_checks += 1
            self.strobe_compares += 1
        await self._access("NDMRESET_PROCESS:restore", proc.addr, 0, wstrb=0xF)
        self.write_groups += 1
        restored = await self._read("NDMRESET_PROCESS:restore_rb", proc.addr)
        assert restored == 0, (
            f"NDMRESET_PROCESS @ 0x{proc.addr:08x}: reads 0x{restored:08x} after the restore of 0"
        )
        self.value_checks += 1
        self.strobe_compares += 1
        self._mark("NDM-LANES", self.strobe_compares - start)
        cocotb.log.info(
            "CHK-RDL-NDM-LANES: %s then 0x%X",
            " ".join(f"0x{v:08X}" for v in seen),
            restored,
        )

        start = self.strobe_compares
        unchanged: dict[str, int] = {}
        for name in ("NDMRESET_REQUEST", "NDMRESET_CLUSTER_COUNT"):
            reg = rdl_register(f"smc_misc_wrap/ndm_reset/{name}")
            pre = await self._read(f"{name}:pre", reg.addr)
            writes = [("ones", 0xFFFF_FFFF, 0xF)] + [
                (f"lane{b}", _LANE_ONES << (8 * b), 1 << b) for b in range(_LANES)
            ]
            unchanged[name] = 0
            for tag, data, wstrb in writes:
                await self._ro_write_unchanged(reg, tag, data, wstrb, pre)
                unchanged[name] += 1
            cocotb.log.info("%s pre-write value 0x%08x", name, pre)
        self._mark("NDM-RO", self.strobe_compares - start)
        cocotb.log.info(
            "CHK-RDL-NDM-RO: REQUEST %d/5 unchanged, CLUSTER_COUNT %d/5 unchanged; each write "
            "answered OKAY",
            unchanged["NDMRESET_REQUEST"],
            unchanged["NDMRESET_CLUSTER_COUNT"],
        )

    async def _isolate_zero_strobe(self) -> None:
        reg = rdl_register("smc_reset_unit/ISOLATE_REQ_SMC_REG")
        pre = await self._read("ISOLATE_REQ_SMC_REG:pre", reg.addr)
        item = await self._access(
            "ISOLATE_REQ_SMC_REG:zero_strobe",
            reg.addr,
            _ZERO_STROBE_WDATA,
            wstrb=0,
            allow_error=True,
        )
        self.zero_strobe_wait = self.waits[-1]
        post = await self._read("ISOLATE_REQ_SMC_REG:post", reg.addr)
        self._mark("ISO-ZERO-STROBE", 1)
        cocotb.log.info(
            "CHK-RDL-ISO-ZERO-STROBE: wstrb=0 B received, BRESP=%s, ISOLATE_REQ_SMC_REG "
            "pre=0x%X post=0x%X (observed only)",
            RESP_NAME[item.resp_code],
            pre,
            post,
        )

    def _nonvac(self) -> str:
        terms = tuple(t for t, _, _ in self.fence)
        assert terms == _FENCE_TERMS, f"fence terms {terms}, expected {_FENCE_TERMS}"
        stamps = [ps for _, _, ps in self.fence]
        assert all(b > a for a, b in zip(stamps, stamps[1:])), f"fence stamps not rising {stamps}"
        assert all(n > 0 for _, n, _ in self.fence), f"zero-count fence term {self.fence}"
        return " ".join(f"{t}(n={n}@{ps}ps)" for t, n, ps in self.fence)

    # -- body ------------------------------------------------------------

    async def body(self) -> None:
        cocotb.log.info("register partition of the swept blocks: %s", _assert_partition().summary())
        await self.wait_fuse_sense_done()

        await self._sweep()
        cocotb.log.info(
            "CHK-RDL-SWEEP-CYCLE: %d register instances read their RDL reset, took the pattern "
            "their software-access type allows through half-register writes and a co-resident "
            "array pass, and were restored to that reset; %d value compares so far",
            self.registers_swept,
            self.value_checks,
        )

        assert dict(self.ro_half_writes) == dict.fromkeys(_RO_HALF_REGS, _RO_HALF_WRITES), (
            f"half-register writes to read-only fields alone: {dict(self.ro_half_writes)}, "
            f"expected {_RO_HALF_WRITES} at each of {_RO_HALF_REGS}"
        )
        cocotb.log.info(
            "CHK-RDL-RO-HALF: %d half-register writes whose strobed bytes hold read-only fields "
            "only answered OKAY: %s",
            self.ro_half_writes.total(),
            ", ".join(f"{path} x{n}" for path, n in sorted(self.ro_half_writes.items())),
        )

        await self._wdt_timeout_reset()
        await self._mutex()
        await self._semaphore()
        await self._reference_counter()
        cocotb.log.info(
            "CHK-RDL-SWEEP-SPECIAL: WDT_TIMEOUT_RESET read 0 in its singlepulse fields after a "
            "write of 1 to each (0 is also their reset value; the pulse is not observed), and "
            "the mutex, semaphore and free-running counter registers of CPU_CTRL each met the "
            "contract their RDL declares instead of a plain write/readback; %d value compares "
            "in total",
            self.value_checks,
        )

        await self._straps_window()

        assert self.registers_swept == len(_swept_instances()), (
            f"the sweep drove {self.registers_swept} register instances, the swept list "
            f"declares {len(_swept_instances())}"
        )
        self._mark("EXISTING-SWEEP", self.value_checks)

        await self._chip_config_legs()
        await self._ndm_legs()
        await self._isolate_zero_strobe()

        cocotb.log.info(
            "OBS-RDL-PARTIAL-WRITE-RESPONSE: not compared: %d other writes that strobe part of "
            "a writable register answered %s",
            sum(self.partial_resps.values()),
            ", ".join(f"{name}={n}" for name, n in sorted(self.partial_resps.items())),
        )

        assert self.zero_strobe_wait is not None, "the zero-strobe write did not run"
        expired = [w for w in self.waits if w[3]]
        assert not expired, f"bounded waits expired: {expired}"
        cocotb.log.info(
            "CHK-TIMEOUT-PATHS: %d bounded waits, bound/last-state per wait, %d expired; "
            "bounds %s ns, allow_timeout %s; zero-strobe B: bound %d ns last %s; "
            "an expiry raises in the driver with the address and bound",
            len(self.waits),
            len(expired),
            sorted({w[1] for w in self.waits}),
            sorted({w[2] for w in self.waits}),
            self.zero_strobe_wait[1],
            self.zero_strobe_wait[4],
        )
        cocotb.log.info(
            "CHK-NONVAC: %s",
            " < ".join(_FENCE_TERMS) + "; " + self._nonvac(),
        )


def _swept_instances() -> tuple[str, ...]:
    """Every register instance the swept list expands to."""
    out: list[str] = []
    for path in _SWEPT:
        try:
            out.append(rdl_register(path).path)
        except KeyError:
            out.extend(reg.path for reg in rdl_array(path))
    return tuple(out)
