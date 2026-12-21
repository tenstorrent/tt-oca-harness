# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ESRC read-only registers, the TRNG-reset restore, the MODULE_ENABLE lock and INTR_STATUS.

Contract (``hw/ip/entropy_source/regs/gen/adoc/entropy_source.adoc``, golden lines cited
per check; ``hw/ip/entropy_source/doc/architecture.adoc:217-228``, Reset):
  * A write of the complement of the value read to a read-only ESRC register leaves its
    field bits unchanged (access R, for example ``COMPONENT_ID``, :91-95) and answers
    OKAY or SLVERR. DECERR fails: the write is single-beat to an RDL-mapped
    register, decode codes apply only where no register backs the address
    (``hw/sys/sep/doc/memory_map.adoc:71-74``), and the crypto demux answers
    DECERR only to AxLEN != 0 (``hw/sys/sep/doc/crypto.adoc:178-181``).
  * A TRNG reset is a full-IP reset: every unlocked read-write field outside ``CTRL``
    reads its RDL reset value after it (architecture.adoc:221-224).
  * The same reset returns the read-write status and alert latches to their RDL reset
    values: "all entropy-source CSRs and ``FIPS_LOCK`` return to reset values"
    (architecture.adoc:224).
  * Once ``FIPS_LOCK.LOCK`` is set (:752), a write of ``CTRL.MODULE_ENABLE`` = 0 is
    ignored (:112): ``MAIN_SM_STATUS.IDLE`` (:412) reads 0 and ``FIFO_STATUS.LEVEL``
    (:235) rises after a drain. Without the lock the same write stops the module.
  * With the eight defined ``INTR_ENABLE`` bits set, the eight ``INTR_STATUS`` bits equal
    the ``INTR_TEST`` mask, are independent of each other and clear on write-one; a
    write to ``INTR_TEST`` leaves ``INTR_ENABLE`` unchanged (:128-148, :152-172,
    :176-196).
  * PIC source 16 (bit 15 of ``sep_internal_interrupts``, ``hw/sys/sep/doc/interrupts.adoc``
    :22-24, :109-111) carries the entropy source interrupt, the OR over the eight causes of
    ``INTR_STATUS`` AND ``INTR_ENABLE`` (``hw/ip/entropy_source/regs/entropy_source.rdl``
    :173-208): with every enable set it rises
    from 0 when ``INTR_TEST`` sets every defined bit, ``PERSISTENT_FAILURE`` included, and
    falls to 0 when a write of one clears every bit (entropy_source.rdl:108-166, :212-262).
    For any enable mask it reads 1 exactly when ``INTR_TEST & INTR_ENABLE`` has a defined
    bit set (each ``INTR_ENABLE`` field "Enables the <cause> interrupt", :173-208).
  * An ``INTR_STATUS`` bit set by ``INTR_TEST`` latches whatever its ``INTR_ENABLE`` bit:
    the status fields are ``level intr; woclr`` with no enable or mask property
    (entropy_source.rdl:110-165).
  * An ``rst_ni`` pulse resets the register block and the FIFOs (architecture.adoc:217-219):
    the first reads after it give the RDL reset values of ``FIFO_STATUS.LEVEL`` (:286),
    ``INTR_STATUS`` (:108-166), every ``GENERATOR_k_HEALTH_STATUS`` (:426-556) and ``CTRL``
    (:34-76).

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense of a TEST_DEV image with
``SIP_DIS`` = ``SYS_DIS`` = 0, ``+esrc_noise_force``.
``SW_RESET_N`` baseline 0x20: the TRNG is released, the Key Manager and every engine
are held. The noise model drives ``balanced`` on all 12 lanes from before the first
TRNG reset release to the end of the leaf.

Register lists come from the generated register export and the RDL text at run time:
the read-only leg takes every register whose fields are all read-only, except the
FIFO data ports; the restore leg takes every stored read-write field (no RDL write or
read side effect such as ``woclr``, and not written by hardware alone) whose RDL text
lacks "FIPS_LOCK.LOCK prevents software changes", outside ``CTRL``.
``HEALTH_TEST_CTRL.ENABLE`` lacks the phrase and is walked as unlocked
(``INFO-LOCK-LIST``). The read-write status and alert latches that hardware sets
(``INTR_STATUS``, ``*_HEALTH_STATUS``, ``MAIN_SM_STATUS.ALERT``/``ERR``) are not
stored configuration and are not in the restore set; ``CHK-ESRC-VOLATILE`` grades
them at the first read after the reset, before startup testing can latch a new
failure.

Randomization (``SepSeededRng`` from the run seed, drawn before the first stimulus):
the ``balanced`` masks and permutation, the order of the read-only leg and of the
restore leg, the restore value v1 of each field (it differs from the reset value;
``HT_WATERMARK_NUM`` takes 1 to 4, ``NOISE_OBS_CTRL.LANE_SEL`` takes 1 to 11), the
order of the two ``MODULE_ENABLE`` trials, the enable mask E and the test mask T (each
with a 0 and a 1 over the eight defined bits; T holds ``FIFO_OVERFLOW`` and
``FIFO_UNDERFLOW`` and one more bit), the bit i of the one-bit control (a set bit of T)
and the clear subset C (holds bits 8 and 12, a proper subset of T).

Checkers:
  CHK-ESRC-RO       field bits after the complement write equal the first read and
                    the write answers OKAY or SLVERR, per written register. Control: at least one register and
                    ``COMPONENT_ID`` are written.
  CHK-ESRC-RESTORE  each restore field reads its RDL reset value after the TRNG reset;
                    VCS: no readback bit of a field is X. Control: the walked restore
                    fields are exactly the 12 the contract names (``CONTRACT_RESTORE``)
                    and each reads its written v1 before the reset.
  CHK-ESRC-VOLATILE every read-write status and alert latch (``INTR_STATUS``, the
                    thirteen ``*_HEALTH_STATUS`` fields, ``MAIN_SM_STATUS.ALERT`` and
                    ``ERR``) reads its RDL reset value at its first read after the TRNG
                    reset (architecture.adoc:224). Control: an ``INTR_TEST`` write of
                    the eight defined bits before the reset, and every ``INTR_STATUS``
                    bit reads 1 before the reset. The health and alert latches read 0
                    before the reset too, so only the eight ``INTR_STATUS`` bits are
                    graded from a set value. The walked volatile fields must be
                    exactly the 23 the contract names (``CONTRACT_VOLATILE``).
  CHK-LOCK-MEN      locked trial: ``IDLE`` = 0 and ``LEVEL`` > 0 within 2 t_ref after a
                    drain and the write of 0, which answers OKAY or SLVERR. Control: the unlocked trial of the same
                    seed reads ``IDLE`` = 1 and an empty FIFO for 2 t_ref after
                    ``SHA256_STATUS.BUSY`` (:209) reads 0 and a drain.
  CHK-ESRC-INTR     zero corner status 0; all-ones status = all defined bits; drawn T
                    status = T; after the clear of C status = T & ~C; ``INTR_ENABLE``
                    reads as written (all ones, E, ~E) before and after each clear.
                    Control: the one-bit control reads exactly bit i.
  CHK-INTR-ALL-ONES PIC source 16 reads 0 in the all-ones corner before the ``INTR_TEST``
                    write, 1 after it, and 0 after the write-one clear of every bit. The
                    1 read is the live control of both 0 reads.
  CHK-STATUS-E      with the drawn enable mask E and test mask T, then with ~E and
                    every defined bit tested, then with the one-bit mask I tested and
                    every enable set except I, ``INTR_STATUS`` equals the test mask.
                    Control: CTRL-STATUS-E, some tested bit has its enable clear (true
                    in the second and third runs by construction).
  CHK-PIC16-MASK    in the same three runs PIC source 16 reads
                    ``int(bool(T & E & defined))``: 0 or 1 by seed in the first run, 1 in
                    the second, 0 in the third. CHK-INTR-ALL-ONES reads the same line at
                    0 and 1.
  CHK-ESRC-COLD-RESET after an ``rst_ni`` pulse, the first reads give ``LEVEL`` = 0,
                    ``INTR_STATUS`` = 0, the twelve ``GENERATOR_k_HEALTH_STATUS`` = 0 and
                    ``CTRL`` = its RDL reset value, with no X bit (VCS). Control:
                    CTRL-ESRC-COLD-RESET before the pulse reads ``CTRL`` with
                    ``AUTOTUNE_ENABLE`` = 1, ``LEVEL`` > 0 and every defined
                    ``INTR_STATUS`` bit set by ``INTR_TEST``, and after the graded reads
                    ``MAIN_SM_STATUS.BOOT_PHASE_DONE`` = 0, so no entropy output can have
                    been written and drained between the release and the ``LEVEL`` read
                    (entropy_source.rdl:655). The generator status bytes read 0 before
                    the pulse too, so they are graded at their reset value only. The
                    pattern driver keeps the ``balanced`` lanes through the pulse.
t_ref is the clocks from the end of a drain to the 24th word of the entropy stream
(``esrc_compress_vld_o``); with whitening on a digest gives 8 stream words
(architecture.adoc:143), so 24 words span two whole digest periods.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import SepBitWatch
from env.sep_chk_log import SepChkLog
from env.sep_esrc_pattern_noise import Balanced, SepEsrcPatternNoise, balanced_lanes, describe
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_seeded_rng import SepSeededRng
from env.sep_trial_wait import TrialTimeout, poll_until, wait_until
from sep_base_test import sep_base_test
from sep_reg_meta import ENTROPY_SOURCE, reg_sw_readonly, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_esrc_alert_seq import IRQ_AGG_IDX
from seq_lib.sep_esrc_clean_start_seq import (
    LATENCY_FACTOR,
    SepEsrcCleanStart,
    SepEsrcLeafSetup,
)

TEST = "sep_esrc_csr_rw_walk_rand_test"

BASELINE_PARK = ("otbn", "aes", "hmac", "kmac", "abr")
RDL = Path(__file__).resolve().parents[7] / "hw/ip/entropy_source/regs/entropy_source.rdl"
LOCK_PHRASE = "FIPS_LOCK.LOCK prevents software changes"

# Excluded from both legs (contract step 2): the FIFO data ports, the trigger and the
# lock register. NOISE_OBS_CTRL.FLUSH is a pulse field, so it is not read-write.
DATA_PORTS = frozenset({"FIFO_RDATA", "BIW_OBS_RDATA", "NOISE_OBS_RDATA"})
NOT_WALKED = DATA_PORTS | {"INTR_TEST", "FIPS_LOCK", "CTRL"}
# The restore fields the contract names (Test Procedure step 1), by RDL register and field
# name (``hw/ip/entropy_source/regs/entropy_source.rdl``: INTR_ENABLE :168-210,
# HEALTH_TEST_CTRL :309, HEALTH_TEST_WINDOW_SIZE :325, HT_WATERMARK_NUM :799,
# NOISE_OBS_CTRL :1028). The run-time walk must give exactly this set.
CONTRACT_RESTORE = frozenset(
    {
        ("INTR_ENABLE", "HEALTH_TEST_FAILED"),
        ("INTR_ENABLE", "FIFO_ERROR"),
        ("INTR_ENABLE", "FIFO_OVERFLOW"),
        ("INTR_ENABLE", "FIFO_UNDERFLOW"),
        ("INTR_ENABLE", "PERSISTENT_FAILURE"),
        ("INTR_ENABLE", "AUTOTUNE_FAIL"),
        ("INTR_ENABLE", "BIW_OBS_OVERFLOW"),
        ("INTR_ENABLE", "NOISE_OBS_OVERFLOW"),
        ("HEALTH_TEST_CTRL", "ENABLE"),
        ("HEALTH_TEST_WINDOW_SIZE", "SIZE"),
        ("HT_WATERMARK_NUM", "WATERMARK_NUM"),
        ("NOISE_OBS_CTRL", "LANE_SEL"),
    }
)
# The 23 volatile fields the contract names (Checker Table, CHK-ESRC-VOLATILE). The
# run-time walk must give exactly this set.
CONTRACT_VOLATILE = frozenset(
    {("INTR_STATUS", f) for r, f in CONTRACT_RESTORE if r == "INTR_ENABLE"}
    | {("HEALTH_TEST_STATUS", "HEALTH_STATUS")}
    | {(f"GENERATOR_{k}_HEALTH_STATUS", "STATUS") for k in range(12)}
    | {("MAIN_SM_STATUS", "ALERT"), ("MAIN_SM_STATUS", "ERR")}
)
# Restore-value draws with a stated legal range (contract, Randomization).
V1_RANGE = {
    ("HT_WATERMARK_NUM", "WATERMARK_NUM"): (1, 5),
    ("NOISE_OBS_CTRL", "LANE_SEL"): (1, 12),
}

WINDOW = 2048
T_REF_WORDS = 24
IDLE_CAP = 4_000  # outer limit of the first IDLE poll (clocks)
DRAIN_CAP = 20_000  # outer limit of the first FIFO drain (clocks)
RESP_NAME = {0: "okay", 1: "exokay", 2: "slverr", 3: "decerr"}
RESP_ACCEPTED = (0, 2)  # okay, slverr


def _addr(reg: str) -> int:
    return sym(f"ENTROPY_SOURCE_{reg}_REG_ADDR")


def _fmeta(reg: str, field: str) -> dict[str, int]:
    return ENTROPY_SOURCE.fields(reg)[field]


def _fget(reg: str, field: str, value: int) -> int:
    m = _fmeta(reg, field)
    return (value & m["bm"]) >> m["bp"]


def _fmask(reg: str, field: str) -> int:
    return _fmeta(reg, field)["bm"]


# INTR_STATUS / INTR_ENABLE / INTR_TEST share one bit layout (entropy_source.adoc:128-196).
INTR_FIELDS = tuple(
    sorted(ENTROPY_SOURCE.fields("INTR_STATUS"), key=lambda f: _fmeta("INTR_STATUS", f)["bp"])
)
INTR_BITS = tuple(_fmeta("INTR_STATUS", f)["bp"] for f in INTR_FIELDS)
INTR_DEF = ENTROPY_SOURCE.mask("INTR_STATUS")
INTR_KEEP = (
    INTR_BITS.index(_fmeta("INTR_STATUS", "FIFO_OVERFLOW")["bp"]),
    INTR_BITS.index(_fmeta("INTR_STATUS", "FIFO_UNDERFLOW")["bp"]),
)
FULL8 = (1 << len(INTR_BITS)) - 1
GEN_STATUS = tuple(f"GENERATOR_{k}_HEALTH_STATUS" for k in range(12))


def intr_value(mask8: int) -> int:
    """Register value of an 8-bit index mask over the defined interrupt bits."""
    return sum(1 << INTR_BITS[j] for j in range(len(INTR_BITS)) if (mask8 >> j) & 1)


# RDL write and read side effects: a field with one of them is not a stored read-write
# field (contract step 1: not RW1C, RW1S, W1C or W1P).
SIDE_EFFECT = re.compile(r"\b(onwrite|onread|singlepulse|woclr|woset|rclr|rset)\b")


def _rdl_field_text() -> dict[tuple[str, str], tuple[str, str, bool, str]]:
    """(reg, field) -> (sw access, desc, has a side effect, hw access) from the RDL text."""
    text = RDL.read_text(encoding="utf-8")
    out: dict[tuple[str, str], tuple[str, str, bool, str]] = {}
    for reg in re.finditer(r"\breg\s+(\w+)\s*\{(.*?)\n\s*\}\s*;", text, re.S):
        for fld in re.finditer(r"field\s*\{(.*?)\}\s*(\w+)\s*\[", reg.group(2), re.S):
            body = fld.group(1)
            desc = re.search(r'desc\s*=\s*"(.*?)"\s*;', body, re.S)
            sw = re.search(r"\bsw\s*=\s*(\w+)", body)
            hw = re.search(r"\bhw\s*=\s*(\w+)", body)
            out[(reg.group(1), fld.group(2))] = (
                sw.group(1) if sw else "",
                desc.group(1) if desc else "",
                SIDE_EFFECT.search(body) is not None,
                hw.group(1) if hw else "",
            )
    if not out:
        raise RuntimeError(f"{RDL}: no field parsed")
    return out


@dataclass(frozen=True)
class RestoreField:
    reg: str
    field: str
    reset: int
    v1: int

    @property
    def name(self) -> str:
        return f"{self.reg}.{self.field}"


def register_lists() -> tuple[
    tuple[str, ...], tuple[tuple[str, str, int, int], ...], int, tuple[tuple[str, str], ...]
]:
    """(read-only registers, restore fields (reg, field, width, reset), locked-list size,
    volatile fields).

    A restore field is a stored read-write field: sw = rw, no RDL side effect, hardware
    does not write it alone (hw is not ``w``), outside the locked list and outside
    ``NOT_WALKED``. A volatile field is an sw = rw field outside ``NOT_WALKED`` that
    hardware updates or software clears by write-one (status and alert latches); the
    restore leg grades it against its RDL reset value after the TRNG reset
    (``CHK-ESRC-VOLATILE``).
    """
    ro = tuple(sorted(reg_sw_readonly("entropy_source") - DATA_PORTS))
    rdl = _rdl_field_text()
    locked = sum(1 for (_r, _f), (_sw, desc, _se, _hw) in rdl.items() if LOCK_PHRASE in desc)
    restore: list[tuple[str, str, int, int]] = []
    volatile: list[tuple[str, str]] = []
    for (reg, field), (sw, desc, side_effect, hw) in sorted(rdl.items()):
        if reg in NOT_WALKED or sw != "rw" or LOCK_PHRASE in desc:
            continue
        if side_effect or hw == "w":
            volatile.append((reg, field))
            continue
        m = _fmeta(reg, field)
        restore.append((reg, field, m["bw"], m["reset"]))
    return ro, tuple(restore), locked, tuple(volatile)


@dataclass(frozen=True)
class Plan:
    seed: int
    balanced: tuple[Balanced, ...]
    ro_order: tuple[str, ...]
    restore: tuple[RestoreField, ...]
    volatile: tuple[tuple[str, str], ...]
    trial_order: tuple[str, ...]
    e8: int
    t8: int
    i_bit: int
    c8: int
    locked_count: int

    def describe(self) -> str:
        return (
            f"ro_order={','.join(self.ro_order)} "
            f"restore={','.join(f'{f.name}=0x{f.v1:x}' for f in self.restore)} "
            f"trials={','.join(self.trial_order)} E=0x{intr_value(self.e8):08x} "
            f"T=0x{intr_value(self.t8):08x} i={INTR_BITS[self.i_bit]} "
            f"C=0x{intr_value(self.c8):08x} {describe(self.balanced)}"
        )


def _mixed8(rng: SepSeededRng) -> int:
    while True:
        v = rng.getrandbits(len(INTR_BITS))
        if v not in (0, FULL8):
            return v


def draw_plan(seed: int) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access."""
    rng = SepSeededRng(seed)
    balanced = tuple(balanced_lanes(rng))
    ro, restore_meta, locked, volatile = register_lists()
    ro_order = list(ro)
    rng.shuffle(ro_order)
    fields: list[RestoreField] = []
    for reg, field, width, reset in restore_meta:
        lo_hi = V1_RANGE.get((reg, field))
        while True:
            v1 = rng.randrange(*lo_hi) if lo_hi else rng.getrandbits(width)
            if v1 != reset:
                break
        fields.append(RestoreField(reg, field, reset, v1))
    rng.shuffle(fields)
    trials = ["locked", "unlocked"]
    rng.shuffle(trials)
    e8 = _mixed8(rng)
    keep = (1 << INTR_KEEP[0]) | (1 << INTR_KEEP[1])
    while True:
        t8 = _mixed8(rng)
        if t8 & keep == keep and (t8 & ~keep) != 0:
            break
    i_bit = rng.choice([j for j in range(len(INTR_BITS)) if (t8 >> j) & 1])
    others = t8 & ~keep
    while True:
        c8 = keep | (rng.getrandbits(len(INTR_BITS)) & others)
        if c8 != t8:
            break
    return Plan(
        seed,
        balanced,
        tuple(ro_order),
        tuple(fields),
        volatile,
        tuple(trials),
        e8,
        t8,
        i_bit,
        c8,
        locked,
    )


class _Esrc(SepAxiRegDriver):
    _DRIVER_TAG = "ESRC"


@pyuvm.test()
class sep_esrc_csr_rw_walk_rand_test(sep_base_test):
    """ESRC read-only writes, TRNG-reset restore, the MODULE_ENABLE lock, INTR_STATUS."""

    required_evidence = (
        "CHK-ESRC-RO",
        "CHK-ESRC-RESTORE",
        "CHK-ESRC-VOLATILE",
        "CHK-LOCK-MEN",
        "CHK-ESRC-INTR",
        "CHK-INTR-ALL-ONES",
        "CHK-STATUS-E",
        "CHK-PIC16-MASK",
        "CHK-ESRC-COLD-RESET",
    )

    async def run_scenario(self) -> None:
        dut = cocotb.top
        self.write_esrc_fifo_access_image()
        await self.bring_up_no_cpu(park=BASELINE_PARK)
        self.logger.info("BASELINE sw_reset_n=0x%02x", self.swrst.value)
        seed = self.random_seed()
        plan = draw_plan(seed)
        self.logger.info("PLAN seed=%d %s", seed, plan.describe())
        self.plan = plan
        self.chk = SepChkLog(self, TEST, seed)
        self.esrc = _Esrc(self)
        self.clk = SepBitWatch(dut.rst_ni, {"rst_ni": 0}, name="clk_count").start()
        self.stream = SepBitWatch(dut.esrc_compress_vld_o, name="esrc_compress_vld_o").start()
        self.four_state = "verilator" not in str(getattr(cocotb, "SIM_NAME", "") or "").lower()
        self.rbeats: list = []
        self._rmon = cocotb.start_soon(self._r_monitor()) if self.four_state else None
        self.t_idle: int | None = None
        self.t_drain: int | None = None
        self.p: int | None = None

        self.chk.info("LOCK-COUNT", locked_fields=plan.locked_count)
        self.chk.info("LOCK-LIST", field="HEALTH_TEST_CTRL.ENABLE", walked="unlocked")
        self.logger.info(
            "WALK ro=%s restore=%s",
            ",".join(sorted(plan.ro_order)),
            ",".join(sorted(f.name for f in plan.restore)),
        )

        # Noise runs from before the first TRNG reset release (the testers run from it).
        self.noise = SepEsrcPatternNoise(logger=self.logger)
        self.noise.start(plan.balanced)
        self.setup = SepEsrcLeafSetup(self, self.swrst, self.noise)

        await self._trng_reset()
        await self._quiet_state()
        await self._ro_leg()
        await self._intr_leg()
        await self._restore_leg()
        await self._enable_trials()
        await self._cold_reset_leg()

        close_graded_window(self.logger)
        if self._rmon is not None:
            self._rmon.kill()
        await self.stream.stop()
        await self.noise.stop()
        await self.clk.stop()
        self.chk.finish()

    # --- bus, probes and waits --------------------------------------------------
    def _now(self) -> int:
        return self.clk.clk

    async def _rd(self, reg: str) -> int:
        return await self.esrc._rd(_addr(reg))

    async def _wr(self, reg: str, value: int) -> None:
        await self.esrc._wr(_addr(reg), value)

    async def _r_monitor(self) -> None:
        """Every R beat of the CPU-LSU master as sampled (four-state X check)."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if dut.s_axi_rvalid.value == 1 and dut.s_axi_rready.value == 1:
                self.rbeats.append(dut.s_axi_rdata.value)

    async def _rd_x(self, reg: str) -> tuple[int, bool]:
        """Read ``reg``; on a four-state simulator also return whether its field bits are known."""
        n0 = len(self.rbeats)
        value = await self._rd(reg)
        if not self.four_state:
            return value, True
        await RisingEdge(cocotb.top.clk_i)
        if len(self.rbeats) <= n0:
            return value, False
        bits = self.rbeats[n0].binstr
        addr = _addr(reg)
        lane = bits[-64:][:32] if addr & 0x4 else bits[-32:]
        mask = ENTROPY_SOURCE.mask(reg)
        known = all(c in "01" for k, c in enumerate(reversed(lane)) if (mask >> k) & 1)
        return value, known

    async def _trng_reset(self) -> int:
        """TRNG bit 0 then 1 at baseline 0x20 (SepEsrcLeafSetup). Returns the mark."""
        return await self.setup.trng_reset()

    async def _poll(self, reg: str, mask: int, want: int, bound: int):
        return await poll_until(lambda: self._rd(reg), self._now, mask, want, bound)

    async def _idle(self, what: str) -> int:
        """Poll MAIN_SM_STATUS.IDLE = 1; returns the clocks; raises TrialTimeout."""
        bound = IDLE_CAP if self.t_idle is None else LATENCY_FACTOR * self.t_idle
        t0 = self._now()
        idle = _fmask("MAIN_SM_STATUS", "IDLE")
        await wait_until(lambda: self._rd("MAIN_SM_STATUS"), self._now, idle, idle, bound, what)
        t = max(1, self._now() - t0)
        if self.t_idle is None:
            self.t_idle = t
        self.logger.info("IDLE %s clk=%d clean=%d bound=%d", what, t, self.t_idle, bound)
        return t

    async def _level(self) -> int:
        return _fget("FIFO_STATUS", "LEVEL", await self._rd("FIFO_STATUS"))

    async def _drain(self, what: str) -> int:
        """Pop FIFO_RDATA until LEVEL reads 0. Returns the pops; raises TrialTimeout."""
        bound = DRAIN_CAP if self.t_drain is None else LATENCY_FACTOR * self.t_drain
        t0 = self._now()
        pops = 0
        while True:
            lvl = await self._level()
            if lvl == 0:
                break
            if self._now() - t0 > bound:
                raise TrialTimeout(f"drain:{what}", bound)
            for _ in range(lvl):
                await self._rd("FIFO_RDATA")
                pops += 1
        if self.t_drain is None:
            self.t_drain = max(1, self._now() - t0)
        return pops

    def _pic16(self) -> int:
        vec = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << IRQ_AGG_IDX)
        return (vec >> IRQ_AGG_IDX) & 1

    def _ctrl_word(self, module_enable: int) -> int:
        return ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=module_enable)

    # --- quiet state --------------------------------------------------------------
    async def _quiet_state(self) -> None:
        await self._wr("RING_OSC_ENABLE", ENTROPY_SOURCE.value("RING_OSC_ENABLE", ENABLE=0))
        await self._wr("CTRL", self._ctrl_word(0))
        try:
            await self._idle("quiet")
        except TrialTimeout as exc:
            raise AssertionError(f"{TEST}: quiet state IDLE not 1 bound={exc.bound}") from exc

    # --- read-only leg --------------------------------------------------------------
    async def _write_resp(self, reg: str, value: int) -> int:
        seq = SepAxiAccessSeq(
            "esrc_ro_wr",
            op=SepAxiOp.WRITE,
            addr=_addr(reg),
            wdata=value,
            length=4,
            size=2,
            allow_unverified_write_resp=True,
        )
        await self.start_seq(seq)
        return seq.resp_code

    async def _ro_leg(self) -> None:
        open_graded_window(TEST, self.logger)
        rows: list[dict] = []
        for reg in self.plan.ro_order:
            mask = ENTROPY_SOURCE.mask(reg)
            r1 = await self._rd(reg)
            r2 = await self._rd(reg)
            if (r1 ^ r2) & mask:
                self.chk.info("RO-DYNAMIC", reg=reg, read1=f"0x{r1:08x}", read2=f"0x{r2:08x}")
                continue
            wrote = ~r1 & 0xFFFF_FFFF
            resp = await self._write_resp(reg, wrote)
            r3 = await self._rd(reg)
            self.chk.info(
                "RO-RESP", reg=reg, resp=RESP_NAME.get(resp, str(resp)), chk="CHK-ESRC-RO"
            )
            if r3 & ~mask & 0xFFFF_FFFF:
                self.chk.info("RO-RSVD", reg=reg, rsvd=f"0x{r3 & ~mask & 0xFFFF_FFFF:08x}")
            rows.append(
                {
                    "reg": reg,
                    "wrote": wrote,
                    "first": r1,
                    "read": r3,
                    "mask": mask,
                    "unchanged": (r3 & mask) == (r1 & mask),
                    "resp": resp,
                }
            )
        close_graded_window(self.logger)
        written = len(rows)
        comp = any(r["reg"] == "COMPONENT_ID" for r in rows)
        self.chk.ctrl(
            "ESRC-RO", written >= 1 and comp, written_regs=written, component_id_written=comp
        )
        # The register text states no response code for the write, so OKAY and SLVERR
        # both pass. A single-beat write to a backed register gets no decode code
        # (hw/sys/sep/doc/memory_map.adoc:71-74); the crypto demux answers DECERR only
        # to AxLEN != 0 (hw/sys/sep/doc/crypto.adoc:178-181). An unchanged readback
        # after a DECERR proves nothing, so any code other than OKAY or SLVERR fails.
        for r in rows:
            resp_ok = r["resp"] in RESP_ACCEPTED
            self.chk.ok(
                "ESRC-RO",
                r["unchanged"] and resp_ok,
                reg=r["reg"],
                resp=RESP_NAME.get(r["resp"], str(r["resp"])),
                wrote=f"0x{r['wrote']:08x}",
                read=f"0x{r['read']:08x}",
                first=f"0x{r['first']:08x}",
                field_mask=f"0x{r['mask']:08x}",
                unchanged=r["unchanged"],
                written_regs=written,
            )

    # --- interrupt leg ------------------------------------------------------------------
    async def _status(self) -> int:
        return await self._rd("INTR_STATUS")

    async def _enable(self) -> int:
        return await self._rd("INTR_ENABLE")

    async def _w1c(self, value: int) -> int:
        await self._wr("INTR_STATUS", value)
        return await self._status()

    async def _intr_leg(self) -> None:
        plan = self.plan
        d = INTR_DEF
        rsvd: list[int] = []

        def f(v: int) -> int:
            rsvd.append(v & ~d & 0xFFFF_FFFF)
            return v & d

        # Clean-up before the corners.
        clean = f(await self._w1c(d))
        self.chk.ctrl("INTR-CLEAN", clean == 0, status=f"0x{clean:08x}")

        open_graded_window(TEST, self.logger)
        # Zero corner: quiet state, enable 0, test 0.
        await self._wr("INTR_ENABLE", 0)
        await self._wr("INTR_TEST", 0)
        zero_st = f(await self._status())
        zero_en = f(await self._enable())
        # All-ones corner.
        await self._wr("INTR_ENABLE", d)
        pic_pre = self._pic16()
        await self._wr("INTR_TEST", d)
        ones_st = f(await self._status())
        ones_en = f(await self._enable())
        pic_set = self._pic16()
        ones_after = f(await self._w1c(d))
        pic_clr = self._pic16()
        ones_en_after = f(await self._enable())
        close_graded_window(self.logger)
        self.chk.ok(
            "INTR-ALL-ONES",
            pic_pre == 0 and pic_set == 1 and pic_clr == 0,
            before_test=pic_pre,
            after_test=pic_set,
            after_w1c=pic_clr,
            all_ones_status=f"0x{ones_st:08x}",
            all_ones_after_w1c=f"0x{ones_after:x}",
        )

        # One-bit control (fills no bin).
        bit_i = 1 << INTR_BITS[plan.i_bit]
        await self._wr("INTR_ENABLE", d)
        await self._wr("INTR_TEST", bit_i)
        one_st = f(await self._status())
        one_en = f(await self._enable())
        one_after = f(await self._w1c(bit_i))
        self.chk.ctrl(
            "INTR-ONEBIT",
            one_st == bit_i and one_en == d and one_after == 0,
            bit=INTR_BITS[plan.i_bit],
            status=f"0x{one_st:08x}",
            enable_rb=f"0x{one_en:08x}",
            after_w1c=f"0x{one_after:08x}",
        )

        open_graded_window(TEST, self.logger)
        # Drawn enable mask: (E, T), then (~E, all ones), then the one-bit test mask
        # with only that bit's enable clear, where source 16 must stay low.
        e_val = intr_value(plan.e8)
        t_val = intr_value(plan.t8)
        e_runs = ((e_val, t_val), (d & ~e_val, d), (d & ~bit_i, bit_i))
        e_ok = True
        e_rb: list[int] = []
        pic16 = []
        disabled_set = 0
        for en, te in e_runs:
            await self._wr("INTR_ENABLE", en)
            await self._wr("INTR_TEST", te)
            st = f(await self._status())
            rb = f(await self._enable())
            pic = self._pic16()
            pic16.append(pic)
            disabled_set |= te & ~en & d
            self.chk.ok(
                "STATUS-E",
                st == te,
                enable=f"0x{en:08x}",
                test=f"0x{te:08x}",
                status=f"0x{st:08x}",
                disabled_set=f"0x{te & ~en & d:08x}",
            )
            expect_pic = int(bool(te & en & d))
            self.chk.ok(
                "PIC16-MASK",
                pic == expect_pic,
                enable=f"0x{en:08x}",
                test=f"0x{te:08x}",
                pic16=pic,
                expect_pic16=expect_pic,
            )
            after = f(await self._w1c(d))
            rb_after = f(await self._enable())
            e_rb.append(rb)
            e_ok = e_ok and rb == en and rb_after == en and after == 0
        self.chk.ctrl("STATUS-E", disabled_set != 0, disabled_set=f"0x{disabled_set:08x}")
        # Drawn test mask with all enables set, then the clear of the proper subset C.
        await self._wr("INTR_ENABLE", d)
        await self._wr("INTR_TEST", t_val)
        t_st = f(await self._status())
        t_en = f(await self._enable())
        c_val = intr_value(plan.c8)
        c_st = f(await self._w1c(c_val))
        c_en = f(await self._enable())
        final = f(await self._w1c(d))
        close_graded_window(self.logger)

        ok = (
            zero_st == 0
            and zero_en == 0
            and ones_st == d
            and ones_en == d
            and ones_after == 0
            and ones_en_after == d
            and e_ok
            and t_st == t_val
            and t_en == d
            and c_st == (t_val & ~c_val)
            and c_en == d
            and final == 0
        )
        self.chk.ok(
            "ESRC-INTR",
            ok,
            zero_corner_status=f"0x{zero_st:x}",
            zero_enable_rb=f"0x{zero_en:x}",
            all_ones_status=f"0x{ones_st:08x}",
            all_ones_enable_rb=f"0x{ones_en:08x}",
            all_ones_after_w1c=f"0x{ones_after:x}",
            test=f"0x{t_val:08x}",
            status=f"0x{t_st:08x}",
            enable_rb=f"0x{t_en:08x}",
            drawn_enable=f"0x{e_val:08x}",
            drawn_enable_rb=f"0x{e_rb[0]:08x}",
            compl_enable_rb=f"0x{e_rb[1]:08x}",
            clear=f"0x{c_val:08x}",
            after_w1c=f"0x{c_st:08x}",
            expect_after_w1c=f"0x{t_val & ~c_val:08x}",
            final_status=f"0x{final:x}",
            ctrl_single_bit=f"0x{one_st:08x}",
            pic16=pic16,
            rsvd=f"0x{max(rsvd) if rsvd else 0:x}",
        )

    # --- restore leg ----------------------------------------------------------------------
    async def _read_fields(self) -> tuple[dict[str, int], int]:
        """Each restore field as read; the count of field reads with an X bit (four-state)."""
        values: dict[str, int] = {}
        x_regs = 0
        for reg in sorted({f.reg for f in self.plan.restore}):
            v, known = await self._rd_x(reg)
            x_regs += 0 if known else 1
            for fld in self.plan.restore:
                if fld.reg == reg:
                    values[fld.name] = _fget(reg, fld.field, v)
        return values, x_regs

    async def _read_volatile(self) -> dict[str, int]:
        """Each volatile field as read, by ``reg.field``."""
        values: dict[str, int] = {}
        for reg in sorted({r for r, _f in self.plan.volatile}):
            v = await self._rd(reg)
            for r, fld in self.plan.volatile:
                if r == reg:
                    values[f"{reg}.{fld}"] = _fget(reg, fld, v)
        return values

    async def _restore_leg(self) -> None:
        plan = self.plan
        for fld in plan.restore:
            cur = await self._rd(fld.reg)
            m = _fmeta(fld.reg, fld.field)
            new = ((cur & ~m["bm"]) | ((fld.v1 << m["bp"]) & m["bm"])) & ENTROPY_SOURCE.mask(
                fld.reg
            )
            await self._wr(fld.reg, new)
        # Every INTR_STATUS latch set with its enable set (each INTR_ENABLE v1 is 1),
        # so the volatile grade sees eight latches leave 1. The read precedes the
        # window, so the sampler takes no INTR_STATUS cell from it.
        await self._wr("INTR_TEST", INTR_DEF)
        vol_pre = await self._read_volatile()
        # The arming read: the window stays open through the first read after the reset.
        open_graded_window(TEST, self.logger)
        pre, _ = await self._read_fields()
        pre_bad = [f.name for f in plan.restore if pre[f.name] != f.v1]
        await self._trng_reset()
        post, x_regs = await self._read_fields()
        close_graded_window(self.logger)
        vol_post = await self._read_volatile()
        self._grade_volatile(vol_pre, vol_post)
        post_bad = [
            f"{f.name}=0x{post[f.name]:x}/0x{f.reset:x}"
            for f in plan.restore
            if post[f.name] != f.reset
        ]
        walked = {(f.reg, f.field) for f in plan.restore}
        missing = sorted(f"{r}.{f}" for r, f in CONTRACT_RESTORE - walked)
        extra = sorted(f"{r}.{f}" for r, f in walked - CONTRACT_RESTORE)
        set_ok = not missing and not extra and len(plan.restore) == len(CONTRACT_RESTORE)
        self.chk.ctrl(
            "ESRC-RESTORE",
            not pre_bad and set_ok,
            fields=len(plan.restore),
            expected_fields=len(CONTRACT_RESTORE),
            missing=",".join(missing) or "none",
            extra=",".join(extra) or "none",
            pre_mismatch=",".join(pre_bad) or "none",
        )
        self.chk.ok(
            "ESRC-RESTORE",
            not post_bad and x_regs == 0 and set_ok,
            fields=len(plan.restore),
            expected_fields=len(CONTRACT_RESTORE),
            pre="v1",
            post="reset",
            mismatches=len(post_bad),
            field=",".join(post_bad) or "none",
            x_free=("1" if x_regs == 0 else "0") if self.four_state else "na",
        )
        # Back to the quiet state for the trials (each trial starts with its own reset).
        await self._quiet_state()

    def _grade_volatile(self, pre: dict[str, int], post: dict[str, int]) -> None:
        """CHK-ESRC-VOLATILE: every volatile field at its RDL reset value after the reset."""
        intr = [f"INTR_STATUS.{f}" for f in INTR_FIELDS]
        intr_unset = [n for n in intr if pre.get(n) != 1]
        self.chk.ctrl(
            "ESRC-VOLATILE",
            not intr_unset,
            intr_test=f"0x{INTR_DEF:08x}",
            intr_set_pre=len(intr) - len(intr_unset),
            intr_fields=len(intr),
            unset=",".join(intr_unset) or "none",
        )
        bad = []
        for r, fld in self.plan.volatile:
            name = f"{r}.{fld}"
            want = _fmeta(r, fld)["reset"]
            if post[name] != want:
                bad.append(f"{name}=0x{post[name]:x}/0x{want:x}")
        nonzero_pre = [f"{n}=0x{v:x}" for n, v in sorted(pre.items()) if v]
        walked = set(self.plan.volatile)
        missing = sorted(f"{r}.{f}" for r, f in CONTRACT_VOLATILE - walked)
        extra = sorted(f"{r}.{f}" for r, f in walked - CONTRACT_VOLATILE)
        self.chk.ok(
            "ESRC-VOLATILE",
            not bad and not missing and not extra,
            fields=len(self.plan.volatile),
            expected_fields=len(CONTRACT_VOLATILE),
            missing=",".join(missing) or "none",
            extra=",".join(extra) or "none",
            pre=",".join(nonzero_pre) or "none",
            post="reset",
            mismatches=len(bad),
            field=",".join(bad) or "none",
        )

    # --- MODULE_ENABLE trials -----------------------------------------------------------
    async def _start_trial(self) -> int:
        """Reset, clean start, BOOT_PHASE_DONE, drain, t_ref. Returns t_ref in clocks."""
        mark = await self._trng_reset()
        cs = SepEsrcCleanStart(self, self.noise, self.plan.balanced, window=WINDOW)
        await cs.run(release_mark=mark)
        self.p = await self.setup.measure_period(self.chk)
        await self.setup.wait_boot_done(self.esrc, WINDOW)
        await self._drain("t_ref")
        t0 = self._now()
        m = self.stream.mark()
        t_cap = 1024 * self.p
        # The level read takes clocks, so the watcher has a sample after the mark at
        # the first count.
        while True:
            if self._now() - t0 > t_cap:
                raise AssertionError(f"{TEST}: {T_REF_WORDS} stream words not seen bound={t_cap}")
            lvl = await self._level()
            for _ in range(lvl):
                await self._rd("FIFO_RDATA")
            if self.stream.high_clocks_since(m) >= T_REF_WORDS:
                break
        t_ref = max(1, self._now() - t0)
        self.logger.info("INFO-T-REF clk=%d words=%d bound=%d", t_ref, T_REF_WORDS, t_cap)
        return t_ref

    async def _enable_trials(self) -> None:
        res: dict[str, dict] = {}
        for trial in self.plan.trial_order:
            t_ref = await self._start_trial()
            if trial == "locked":
                res[trial] = await self._locked_trial(t_ref)
            else:
                res[trial] = await self._unlocked_trial(t_ref)
        lk, ul = res["locked"], res["unlocked"]
        self.chk.ctrl(
            "LOCK-MEN",
            ul["ok"],
            ctrl_idle_unlocked=ul.get("idle"),
            ctrl_busy_polled=ul.get("busy0"),
            ctrl_level_after_drain=ul.get("level_max"),
            t_ref=ul["t_ref"],
            reason=ul.get("reason", "none"),
        )
        self.chk.ok(
            "LOCK-MEN",
            lk["ok"],
            t_ref=lk["t_ref"],
            lock_rb=lk.get("lock_rb"),
            idle_locked=lk.get("idle"),
            level_after_drain=lk.get("level"),
            ctrl_wr_resp=lk.get("ctrl_wr_resp"),
            bound=2 * lk["t_ref"],
            ctrl_idle_unlocked=ul.get("idle"),
            ctrl_level_after_drain=ul.get("level_max"),
            reason=lk.get("reason", "none"),
        )

    async def _locked_trial(self, t_ref: int) -> dict:
        out: dict = {"t_ref": t_ref, "ok": False}
        try:
            await self._wr("FIPS_LOCK", ENTROPY_SOURCE.value("FIPS_LOCK", LOCK=1))
            out["lock_rb"] = _fget("FIPS_LOCK", "LOCK", await self._rd("FIPS_LOCK"))
            await self._drain("locked")
            open_graded_window(TEST, self.logger)
            # No text states the B code of a write the lock refuses, so OKAY and SLVERR
            # both pass. DECERR fails: a single-beat write to a backed register gets no
            # decode code (hw/sys/sep/doc/memory_map.adoc:71-74), and the crypto demux
            # answers DECERR only to AxLEN != 0 (hw/sys/sep/doc/crypto.adoc:178-181).
            out["ctrl_wr_resp"] = await self._write_resp("CTRL", self._ctrl_word(0))
            t0 = self._now()
            rose = False
            lvl = 0
            while self._now() - t0 <= 2 * t_ref:
                lvl = await self._level()
                if lvl > 0:
                    rose = True
                    break
            out["level"] = lvl
            out["idle"] = _fget("MAIN_SM_STATUS", "IDLE", await self._rd("MAIN_SM_STATUS"))
            close_graded_window(self.logger)
            if not rose:
                out["reason"] = f"timeout:level bound={2 * t_ref}"
            out["ok"] = (
                rose
                and out["idle"] == 0
                and out["lock_rb"] == 1
                and out["ctrl_wr_resp"] in RESP_ACCEPTED
            )
        except TrialTimeout as exc:
            close_graded_window(self.logger)
            out["reason"] = f"timeout:{exc.what} bound={exc.bound}"
        return out

    async def _unlocked_trial(self, t_ref: int) -> dict:
        out: dict = {"t_ref": t_ref, "ok": False}
        try:
            await self._drain("unlocked")
            await self._wr("CTRL", self._ctrl_word(0))
            await self._idle("unlocked")
            out["idle"] = 1
            busy = _fmask("SHA256_STATUS", "BUSY")
            await wait_until(
                lambda: self._rd("SHA256_STATUS"), self._now, busy, 0, 2 * t_ref, "busy0"
            )
            out["busy0"] = 1
            await self._drain("unlocked_hold")
            t0 = self._now()
            level_max = 0
            polls = 0
            while self._now() - t0 <= 2 * t_ref:
                level_max = max(level_max, await self._level())
                polls += 1
            out["level_max"] = level_max
            out["polls"] = polls
            out["ok"] = level_max == 0 and polls > 0
        except TrialTimeout as exc:
            out["reason"] = f"timeout:{exc.what} bound={exc.bound}"
        return out

    # --- cold reset leg -----------------------------------------------------------------
    async def _cold_reset_leg(self) -> None:
        """CHK-ESRC-COLD-RESET: the first reads after an ``rst_ni`` pulse give reset values."""
        d = INTR_DEF
        cm = ENTROPY_SOURCE.mask("CTRL")
        t_ref = await self._start_trial()
        ctrl_set = ENTROPY_SOURCE.value("CTRL", AUTOTUNE_ENABLE=1) & cm
        await self._wr("CTRL", ctrl_set)
        ctrl_pre = await self._rd("CTRL") & cm
        t0 = self._now()
        level_pre = 0
        while level_pre == 0 and self._now() - t0 <= 2 * t_ref:
            level_pre = await self._level()
        await self._wr("INTR_ENABLE", d)
        await self._wr("INTR_TEST", d)
        intr_pre = await self._status() & d
        gen_pre = [_fget(r, "STATUS", await self._rd(r)) for r in GEN_STATUS]

        await self.resense()
        reads: dict[str, int] = {}
        x_regs = []
        for reg in ("FIFO_STATUS", "INTR_STATUS", *GEN_STATUS, "CTRL"):
            reads[reg], known = await self._rd_x(reg)
            if not known:
                x_regs.append(reg)
        boot_done = _fget("MAIN_SM_STATUS", "BOOT_PHASE_DONE", await self._rd("MAIN_SM_STATUS"))

        self.chk.ctrl(
            "ESRC-COLD-RESET",
            ctrl_pre == ctrl_set and level_pre > 0 and intr_pre == d and boot_done == 0,
            ctrl_pre=f"0x{ctrl_pre:08x}",
            level_pre=level_pre,
            intr_status_pre=f"0x{intr_pre:08x}",
            gen_status_pre=gen_pre,
            boot_phase_done_after=boot_done,
            level_bound=2 * t_ref,
        )
        level = _fget("FIFO_STATUS", "LEVEL", reads["FIFO_STATUS"])
        intr = reads["INTR_STATUS"] & d
        ctrl = reads["CTRL"] & cm
        ctrl_rst = ENTROPY_SOURCE.value("CTRL") & cm
        gen = [_fget(r, "STATUS", reads[r]) for r in GEN_STATUS]
        gen_bad = [r for r, v in zip(GEN_STATUS, gen) if v != _fmeta(r, "STATUS")["reset"]]
        self.chk.ok(
            "ESRC-COLD-RESET",
            level == _fmeta("FIFO_STATUS", "LEVEL")["reset"]
            and intr == ENTROPY_SOURCE.value("INTR_STATUS") & d
            and not gen_bad
            and ctrl == ctrl_rst
            and not x_regs,
            level=level,
            intr_status=f"0x{intr:08x}",
            gen_status=gen,
            gen_mismatch=",".join(gen_bad) or "none",
            ctrl=f"0x{ctrl:08x}",
            ctrl_reset=f"0x{ctrl_rst:08x}",
            x_regs=",".join(x_regs) or "none",
        )
