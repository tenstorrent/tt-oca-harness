# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Per-IP JTAG reset overrides, their priority, and the ``sep_reset_n`` override.

What the test proves. For OTBN, AES, HMAC, KMAC, TRNG and Adams Bridge the
per-IP JTAG override pair forces the domain reset (value 0) or forces it
released (value 1), whatever ``SW_RESET_N`` holds, and does not run the
isolation sequence. The domain returns when the override releases. With
``rst_ni`` high, the override that forces ``sep_reset_n`` low resets every
``sep_reset_n``-domain block and every sequenced engine domain, and leaves the
blocks outside that domain intact (``sep_fuse_sense_done_o``, ``aon_rst_n``, the
life cycle controller and the aon_timer registers).

``sep_reset_n`` targets graded: the SPI host, the DMA, the engine probes, the
Key Manager cold domain (``KM_MAILBOX_SEP.SEP_IRQ_ENABLE``, the SEP-facing
mailbox side), the ``sep_cpu_ctrl`` registers (``SEP_NMI_VEC``), the
reset-controller register ``SW_RESET_N`` and the SRAM and boot ROM interfaces
(their ``rst_ni`` taps).
Targets graded outside that domain: the life cycle controller (``DEMOTE_2``), on
``rst_ni``, and the aon_timer registers (``WDOG_BARK_THOLD`` with the timer
disabled), on the watchdog reset, which only ``rst_ni`` and ``wdt_rst_ni``
assert (``hw/sys/sep/doc/clk_rst.adoc``, Reset Architecture). Three
``rst_ni``-only blocks have no graded target: the crossbar has no register and
no tap that holds state; the watchdog register path holds no state that a read
on an idle bus can show; and the TRNG reset that the override asserts clears
the entropy pool (``hw/sys/sep/doc/crypto.adoc``, ``trng_entropy_clear_o``), so
the pool cannot keep a value across the override.

Sources: ``hw/sys/sep/doc/reset_controller.adoc`` (SEP Reset Controller,
Isolation and Reset Sequencing); ``hw/sys/sep/doc/clk_rst.adoc`` (Reset
Architecture); ``hw/ip/jtag/jtag_ptap/doc/architecture.adoc`` (IC_RESET
Support: port n at TDR bits 2n+1 ``reset_enable``, active low, and 2n+2
``reset_control``); ``doc/integrator/src/smu-composition.adoc`` (SEP slice,
TDI to TDO order).

Stimulus. Every override is shifted through the IC_RESET TDR driver
(``env/sep_ic_reset_tdr.py``) in two Update-DRs, the values and then the
enables, and removed in two, the enables and then the values, because a word that
moves both of a port can pulse its reset (``hw/sys/dtp/doc/clk_rst.adoc``, IC_RESET
Overrides). Pass 1 applies the walking-one and
walking-zero enable vectors E, each with V all 0 and V all 1, and 8 drawn
(E, V) pairs with every software bit at 1. Pass 2 applies the same pairs with
``SW_RESET_N`` = 0x00. A pulse leg drives ``wdt_rst_ni_i`` under two overrides,
a priority leg releases the software bit and the override in both orders on
OTBN, AES, HMAC and KMAC, and a ``sep_reset_n`` leg forces the SEP reset low
with ``rst_ni`` high. One more ``sep_reset_n`` override runs with one drawn
engine bit of ``SW_RESET_N`` at 0, so the reset of that register shows. An
``rst_ni`` pulse is the control of the
``sep_fuse_sense_done_o`` and ``aon_rst_n`` checks. A last TRST leg pulses the
PTAP TRST of the IC_RESET TDR after fuse sense, first with the override idle
(logged only), then with the ``sep_reset_n`` override applied (graded).

Probes. Approved: ``ip_rst_n[6:1]`` (``*_gated_rst_n_probe_o``),
``dbg_sep_reset_n_o``, ``sep_cpu_reset_n_o``, ``sep_fuse_sense_done_o``.
Observation taps: the isolate-complete vector ``crypto_isolated_probe_o`` (the
host-path bits of every domain, read through ``env/sep_reset_taps.py``),
``aon_rst_n_probe_o``, ``jtag_sep_reset_n_ovrd_probe_o`` (the ``sep_reset_n``
override select on the SEP input port), and ``pr_sram_memif_rst_n_o`` /
``pr_rom_memif_rst_n_o`` (the ``rst_ni`` inputs of the SRAM and boot ROM
memory interfaces). Engine probe registers:
``seq_lib/sep_reset_mid_transfer_seq.PROBES`` (OTBN ``LOAD_CHECKSUM``, AES
``CTRL_AUX_SHADOWED``, HMAC ``INTR_ENABLE``, KMAC ``ENTROPY_PERIOD``, CSRNG
``INTR_ENABLE`` for TRNG, Adams Bridge ``notif_cmd_done_intr_count_r``) and SPI
``CONFIGOPTS``, DMA ``SRC_ADDR_LO``. Override-leg registers:
``KM_MAILBOX_SEP.SEP_IRQ_ENABLE``, ``SEP_CPU_CTRL.SEP_NMI_VEC`` (its lock stays
clear), ``SEP_LIFECYCLE_CTRL.DEMOTE_2`` (one 64-bit
access; ``rsvd`` is ``woset``, so each event sets one more drawn bit of
``[63:2]``) and ``WDT_TIMER.WDOG_BARK_THOLD``. Every expected register value is
its RDL reset value or the value the leaf wrote and read back. Each arm of an
engine, SPI or DMA probe logs ``CTRL-OVR-ARM`` with the armed value, the
read-back and the RDL reset; a read-back that differs from the armed value, or
an armed value equal to the reset, fails the leaf.

Checkers (log shape ``CHK-<ID> PASS|FAIL: ...``):
  CHK-OVR-IP        each pass, pair and domain: after the settle the tap is 0
                    for E=1 V=0, 1 for E=1 V=1, and the software bit for E=0;
                    the tap reads that value after the settle and at the end
                    of the hold (hw/sys/sep/doc/reset_controller.adoc,
                    ``sep_crypto_gated_rst_no`` in SEP Reset Controller;
                    hw/ip/jtag/jtag_ptap/doc/architecture.adoc, table PTAP
                    IC_RESET fields).
                    Control ``CTRL-OVR-APPLIED``: the Capture-DR of the first
                    shift that removes a pair returns the word that pair applied, so
                    the cells whose expected tap equals the no-override value
                    (E=1 V=1 in pass 1, E=1 V=0 in pass 2) had the word in the
                    TDR update stage for the whole hold. Control
                    ``CTRL-OVR-CAPTURE-LIVE``, once per leaf: a word that differs
                    from the applied one in every bit is shifted with no
                    Capture-DR and no Update-DR before that readback, so a TDR
                    that does not load on Capture-DR returns the other word.
  CHK-OVR-HOLD      each pass, pair and domain whose override level equals its
                    software bit (E=0, or V equal to the bit), and the
                    software-first force of the priority leg: the tap has no edge
                    from before the first shift to the settle after the removal,
                    or after the force (hw/sys/dtp/doc/clk_rst.adoc, IC_RESET
                    Overrides: the multiplexer "holds its output while the select
                    alone moves"). Control ``CTRL-OVR-HOLD``, once per pass: each
                    cell whose level differs has two edges or more.
  CHK-OVR-SKIP-ISO  per domain: the host-path isolate-complete bits stay 0 over
                    every pass 1 override of the domain. Control: the software
                    assert of the same domain raises them.
  CHK-OVR-RETURN    pass 1: after the override is removed a domain held with
                    V=0 reads its probe at the RDL default, the others keep
                    their armed value.
  CHK-OVR-PULSE     the V=0 tap is low and the V=1 tap high on every cycle of a
                    ``wdt_rst_ni`` pulse; both move after the overrides go.
  CHK-OVR-PRIO      with the software bit and the override both active the tap
                    stays low until both are released, in either order. In the
                    software-first order the software bit is cleared before the
                    override is applied. In the override-first order the
                    override is applied while the software bit is 1, and
                    ``CTRL-OVR-PRIO-FORCE`` logs the tap fall it causes
                    (``CTRL-MISSING`` otherwise); then the software bit is
                    cleared, the override released (tap stays 0) and the
                    software bit set (tap rises). The software bit is set only
                    with the host-path isolate-complete bits of the domain high.
                    From the first release to the tap rise the tap rises once,
                    after the second release completes.
  CHK-OVR-AND       during the ``sep_reset_n`` override ``ip_rst_n[6:1]``,
                    ``pr_sram_memif_rst_n_o`` and ``pr_rom_memif_rst_n_o`` are
                    low on every cycle after the settle and ``aon_rst_n`` stays
                    high; the two memory-interface taps read 1 on the last
                    sample after the release.
  CHK-OVR-DOMAIN    after the ``sep_reset_n`` override SPI ``CONFIGOPTS``, DMA
                    ``SRC_ADDR_LO``, the engine probes,
                    ``KM_MAILBOX_SEP.SEP_IRQ_ENABLE`` and ``SEP_NMI_VEC`` read
                    their RDL default. After the override with one engine bit
                    of ``SW_RESET_N`` at 0, ``SW_RESET_N`` reads its RDL default
                    (hw/sys/sep/doc/clk_rst.adoc, Reset Architecture: the reset
                    feeds every ``sep_cpu_ctrl`` register and the
                    reset-controller registers).
  CHK-OVR-KEEP      after the ``sep_reset_n`` override ``DEMOTE_2`` and
                    ``WDOG_BARK_THOLD`` read the value armed before it.
  CHK-OVR-SENSE     ``sep_fuse_sense_done_o`` is high on every cycle of the
                    ``sep_reset_n`` override. Control: the ``rst_ni`` pulse drops it.
  CHK-OVR-TRST      after fuse sense, with the ``sep_reset_n`` override applied
                    (tap low), a TRST pulse of the IC_RESET TDR clears the TDR:
                    the override select at the SEP input goes from 1 to 0 inside
                    the window, the ``sep_reset_n`` tap is low at the TRST fall
                    and high at the end of the hold, and
                    ``sep_fuse_sense_done_o`` is high on every cycle from before
                    the TRST to the end of the hold. The IC_RESET TDR is outside
                    SEP; a TRST reaches SEP only through the override inputs.
                    TRST drives the PTAP to Test-Logic-Reset and clears every
                    TDR (``hw/sys/dtp/doc/clk_rst.adoc``, Reset Architecture);
                    the eFuse release is before the override
                    (``hw/sys/sep/doc/clk_rst.adoc``, Reset Architecture), so the
                    override and its release do not touch fuse sense. The idle
                    TDR leg logs ``INFO-OVR-TRST-IDLE`` only: there the TDR holds
                    its reset value and no SEP input changes.

Environment choices (logged): the settle of 4 ``clk_i`` cycles after each
Update-DR (the override passes a two-flop synchronizer), the 4 ``clk_i`` cycles
sampled before the TRST fall, the TRST hold of 64 ``clk_i`` cycles after the
TRST release, and the bounds of every wait. The hold
covers the eFuse release synchronizer and the two-flop ``sep_reset_n``
synchronizer behind the override (a few cycles each) with a wide margin, so a
TRST effect that reaches the tap through them lands inside the graded window.

Shards (``+sep_shard=<k>``, ``env/sep_shard.py``). Shard 1 runs every leg
above. Shards 2 and 3 run the key-path legs of
``tests/system/sep_ip_reset_override_keypath.py``; its docstring has the
specification, the aim and the INFO records. Without the plusarg the leaf runs
shard 1 only and requires only its checks: shards 2 and 3 need the KM ROM image
and skip fuse sense, which shard 1 does not, so they run only from their
testlist entries.

  CHK-KOV-NOISO     shards 2 and 3: over every Key Manager override pulse the
                    isolate request and isolate-complete bits of the Key Manager
                    stages stay 0, the Key Manager gated reset goes low, and no
                    sample is X. Negative control ``+sep_neg_kov_noiso`` asserts
                    the Key Manager software reset bit over one pulse.
  CHK-KOV-RESTART   shards 2 and 3: after each Key Manager override pulse the
                    KM ROM restarts and stores its boot word to KM SRAM word 0.
                    Negative control ``+sep_neg_kov_restart`` keeps the Key
                    Manager override applied (no TRST release).
  CHK-KOV-ENG-NOISO shard 2: over every engine override pulse the host-path and
                    Key Manager isolate bits of that engine stay 0. Negative
                    control ``+sep_neg_kov_eng_noiso`` asserts the engine
                    software reset bit over one pulse.

The negative controls are off by default and never in a testlist. Shards 2 and
3 also need the monitor-only KM-KEYREG tap (``km_keyreg_*_o``).

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense of the committed
default image (``+sep_efuse_preload``), ``+sep_edn_jtag_reset_waive``.
Shards 2 and 3 use ``+skip_fuse_sense`` and load the ``km_rom_iso`` KM ROM
(``+km_rom_hex=km_rom_iso.parhex``).
Verilator and VCS. Each regression runs one seed, which draws every value the
leaf logs on a ``DRAW`` line.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import FallingEdge, NextTimeStep, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import SepBitWatch
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_field_compare import field_compare
from env.sep_ic_reset_tdr import IC_RESET_IDLE, SepIcResetTdr, stage_word, tdr_word
from env.sep_reset_taps import SepResetTaps, iso_name
from env.sep_seeded_rng import SepSeededRng
from env.sep_shard import sep_shard
from sep_base_test import sep_base_test
from sep_reg_meta import (
    KM_MAILBOX_SEP,
    SEP_CPU_CTRL,
    SEP_LIFECYCLE_CTRL,
    SEP_RESET_CTRL,
    WDT_TIMER,
)
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_reset_mid_transfer_seq import (
    PROBES,
    ResetProbe,
    SepResetProbeDriver,
    other_value,
)
from seq_lib.sep_sw_reset_seq import SEP_RESET_CTRL_SW_RESET_N, SW_RESET_N_BIT
from seq_lib.sep_wdt_aon_seq import WDT_CDC_CLKS
from system.sep_ip_reset_override_keypath import SepKeyPathLegs

TEST = "sep_ip_reset_override_matrix_test"
SHARDS = {
    1: (
        "CHK-OVR-IP",
        "CHK-OVR-HOLD",
        "CHK-OVR-SKIP-ISO",
        "CHK-OVR-RETURN",
        "CHK-OVR-PULSE",
        "CHK-OVR-PRIO",
        "CHK-OVR-AND",
        "CHK-OVR-DOMAIN",
        "CHK-OVR-KEEP",
        "CHK-OVR-SENSE",
        "CHK-OVR-TRST",
    ),
    2: ("CHK-KOV-NOISO", "CHK-KOV-RESTART", "CHK-KOV-ENG-NOISO"),
    3: ("CHK-KOV-NOISO", "CHK-KOV-RESTART"),
}

# Engine domains in SW_RESET_N bit order; ip_rst_n index = SW_RESET_N bit.
DOMS = ("otbn", "aes", "hmac", "kmac", "trng", "abr")
IPRST = {d: SW_RESET_N_BIT[d] for d in DOMS}
TDR_PORT = {d: f"{d}_jtag_rst_n" for d in DOMS}
SEP_RESET_PORT = "sep_reset_n"
SEP_RESET_WORD = tdr_word(apply=(SEP_RESET_PORT,), hold=(SEP_RESET_PORT,))
# Host-path isolate stages of each domain (bench index of env/sep_reset_taps.py).
HOST_ISO = {"otbn": (0,), "aes": (1,), "hmac": (2,), "kmac": (3,), "abr": (4,), "trng": (5, 6, 7)}
_BY_NAME = {p.name: p for p in PROBES}
# Engine probe of each domain; TRNG uses the CSRNG register.
PROBE = {d: _BY_NAME["csrng" if d == "trng" else d] for d in DOMS}
SEPRST_REGS = (_BY_NAME["spi"], _BY_NAME["dma"])
PRIO_DOMS = ("otbn", "aes", "hmac", "kmac")

# Override-leg targets outside the engine domains. Their draws use a separate
# stream, so the Plan draws keep their seed mapping.
KM_IRQ_EN = ResetProbe(
    "km_sep_irq_enable",
    KM_MAILBOX_SEP.addr("SEP_IRQ_ENABLE"),
    KM_MAILBOX_SEP.reset32("SEP_IRQ_ENABLE"),
    KM_MAILBOX_SEP.mask32("SEP_IRQ_ENABLE"),
)
NMI_VEC = ResetProbe(
    "sep_nmi_vec",
    SEP_CPU_CTRL.addr("SEP_NMI_VEC"),
    SEP_CPU_CTRL.reset32("SEP_NMI_VEC"),
    SEP_CPU_CTRL.mask32("SEP_NMI_VEC"),
)
WDT_BARK = ResetProbe(
    "wdog_bark_thold",
    WDT_TIMER.addr("WDOG_BARK_THOLD"),
    WDT_TIMER.reset32("WDOG_BARK_THOLD"),
    WDT_TIMER.mask32("WDOG_BARK_THOLD"),
)
DEMOTE2_ADDR = SEP_LIFECYCLE_CTRL.addr("DEMOTE_2")
DEMOTE2_RSVD = SEP_LIFECYCLE_CTRL.field_mask("DEMOTE_2", "rsvd")
DEMOTE2_STORE = SEP_LIFECYCLE_CTRL.mask_all("DEMOTE_2")
DEMOTE2_RESET = SEP_LIFECYCLE_CTRL.reset("DEMOTE_2")
KEEP_SALT = 0x4B45_4550

SW_MASK = SEP_RESET_CTRL.mask32("SW_RESET_N")
SW_DEFAULT = SEP_RESET_CTRL.reset32("SW_RESET_N")
ENGINE_BITS = sum(1 << IPRST[d] for d in DOMS)

# Environment choices.
SETTLE = 4  # clk_i cycles after an Update-DR (two-flop synchronizer + margin)
TAP_BOUND = 2_000  # clk_i cycles for a tap to reach a level
ISO_BOUND = 2_000  # clk_i cycles for the isolate-complete bits of a domain
SEPRST_BOUND = 2_000  # clk_i cycles for sep_reset_n to read 1 after the override
RST_NI_HOLD = 16  # rst_ni control pulse, clk_i cycles (at least 8)
# Graded clk_i cycles after the TRST release: two synchronizer chains of a few
# cycles each (eFuse release, sep_reset_n) with a wide margin.
TRST_HOLD = 64
# Graded clk_i cycles before the TRST fall, with the override still applied.
PRE_TRST = 4
# aon_rst_n release after the last rst_ni or wdt_rst_ni release: 16 clk_wdt_i
# periods of 5000 ns, plus one, in clk_i cycles of 1.25 ns.
AON_BOUND = 17 * 4_000
N_RANDOM_PAIRS = 8
N_PROBE_VALUES = 4


@dataclass(frozen=True)
class Pair:
    idx: int
    kind: str
    e: int  # bit i = DOMS[i]
    v: int
    hold: int

    def en(self, d: str) -> int:
        return (self.e >> DOMS.index(d)) & 1

    def val(self, d: str) -> int:
        return (self.v >> DOMS.index(d)) & 1

    def word(self) -> int:
        apply = tuple(TDR_PORT[d] for d in DOMS if self.en(d))
        hold = tuple(TDR_PORT[d] for d in DOMS if self.en(d) and not self.val(d))
        return tdr_word(apply=apply, hold=hold)


class Plan:
    """Every draw of the leaf, in the order of the contract, logged as DRAW lines."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.lines: list[str] = []
        all1 = (1 << len(DOMS)) - 1
        ev: list[tuple[str, int, int]] = []
        for i in range(len(DOMS)):
            for v in (0, all1):
                ev.append(("walk1", 1 << i, v))
        for i in range(len(DOMS)):
            for v in (0, all1):
                ev.append(("walk0", all1 & ~(1 << i), v))
        for _ in range(N_RANDOM_PAIRS):
            ev.append(("rand", rng.getrandbits(len(DOMS)), rng.getrandbits(len(DOMS))))
        self.pairs: list[Pair] = []
        for n, (kind, e, v) in enumerate(ev):
            hold = rng.randrange(SETTLE, 65)
            self.pairs.append(Pair(n, kind, e, v, hold))
            self.lines.append(f"DRAW pair={n} kind={kind} E=0b{e:06b} V=0b{v:06b} hold={hold}")
        runs = [(d, o) for d in PRIO_DOMS for o in ("sw_first", "ovr_first")]
        rng.shuffle(runs)
        self.prio = [(d, o, rng.randrange(SETTLE, 65)) for d, o in runs]
        self.lines.append(
            "DRAW prio_order=" + ",".join(f"{d}:{o}:hold={h}" for d, o, h in self.prio)
        )
        self.seprst_width = rng.randrange(8, 65)
        self.lines.append(f"DRAW sep_reset_n_override_width={self.seprst_width}")
        self.events = rng.randrange(1, 4)
        self.lines.append(f"DRAW sep_reset_n_events={self.events}")
        # Armed values: an entry n differs from the RDL reset and from entry n-1, so
        # consecutive arms of one register write different values.
        self.values: dict[str, list[int]] = {}
        for p in PROBES:
            vals: list[int] = []
            for _ in range(N_PROBE_VALUES):
                # Non-default, and different from the value before it.
                vals.append(other_value(rng, p.mask, (p.reset, *vals[-1:])))
            self.values[p.name] = vals
            self.lines.append(
                f"DRAW armed {p.name} @0x{p.addr:08x} = "
                + ",".join(f"0x{x:08x}" for x in vals)
                + f" (RDL reset 0x{p.reset:08x})"
            )
        d0, d1 = rng.sample(list(DOMS), 2)
        self.pulse_d0, self.pulse_d1 = d0, d1
        self.wdt_width = rng.randrange(2, 33)
        self.lines.append(f"DRAW pulse_leg v0_dom={d0} v1_dom={d1} wdt_width={self.wdt_width}")
        self.trst_width = rng.randrange(8, 65)
        self.lines.append(f"DRAW trst_width={self.trst_width} clk_i cycles")
        krng = SepSeededRng(seed ^ KEEP_SALT)
        self.km_irq: list[int] = []
        self.bark: list[int] = []
        for _ in range(self.events):
            self.km_irq.append(
                other_value(krng, KM_IRQ_EN.mask, (KM_IRQ_EN.reset, *self.km_irq[-1:]))
            )
            self.bark.append(other_value(krng, WDT_BARK.mask, (WDT_BARK.reset, *self.bark[-1:])))
        rsvd_bits = [i for i in range(DEMOTE2_RSVD.bit_length()) if (DEMOTE2_RSVD >> i) & 1]
        self.demote_bits = krng.sample(rsvd_bits, self.events)
        self.lines.append(
            "DRAW keep_targets "
            + " ".join(
                f"event={ev}:{KM_IRQ_EN.name}=0x{self.km_irq[ev]:02x},"
                f"{WDT_BARK.name}=0x{self.bark[ev]:08x},demote_2_rsvd_bit={self.demote_bits[ev]}"
                for ev in range(self.events)
            )
        )
        self.nmi_vec: list[int] = []
        for _ in range(self.events):
            self.nmi_vec.append(
                other_value(krng, NMI_VEC.mask, (NMI_VEC.reset, *self.nmi_vec[-1:]))
            )
        self.lines.append(f"DRAW {NMI_VEC.name}=" + ",".join(f"0x{x:08x}" for x in self.nmi_vec))
        # A TRNG reset has a precondition on its host traffic; the other engines have none.
        self.swrst_dom = krng.choice([d for d in DOMS if d != "trng"])
        self.lines.append(f"DRAW swrst_event_dom={self.swrst_dom}")


@pyuvm.test()
class sep_ip_reset_override_matrix_test(sep_base_test):
    """Per-IP JTAG overrides force or release engine domains without isolation."""

    required_evidence = tuple(dict.fromkeys(c for group in SHARDS.values() for c in group))

    # ---- log helpers --------------------------------------------------------
    def _chk(self, chk: str, ok: bool, values: str) -> None:
        line = f"{chk} {'PASS' if ok else 'FAIL'}: {values}"
        if not ok:
            self.logger.error(line)
            raise AssertionError(line)
        self.logger.info(line)
        self.k += 1

    async def _gate(self, on: bool) -> None:
        """Write the graded-window gate outside the read-only phase of a clock."""
        await NextTimeStep()
        if on:
            open_graded_window(TEST, self.logger)
        else:
            close_graded_window(self.logger)

    def _ctl(self, ctl: str, ok: bool, values: str) -> None:
        line = f"{ctl}: {values}"
        if not ok:
            self.logger.error(f"{ctl} FAIL (control not met): {values}")
            raise AssertionError(f"{ctl} control not met: {values}")
        self.logger.info(line)

    # ---- pins and taps ------------------------------------------------------
    async def _cycles(self, n: int) -> None:
        for _ in range(n):
            await RisingEdge(cocotb.top.clk_i)

    def _ip(self) -> int:
        v = self.taps.ip_rst_n_now()
        if v is None:
            raise AssertionError("ip_rst_n taps are not 0/1")
        return v

    def _tap(self, d: str) -> int:
        return (self._ip() >> IPRST[d]) & 1

    async def _ip_ro(self) -> int:
        """``ip_rst_n[6:0]`` in the read-only phase of the next clock edge.

        Returns at the falling edge after the sample, so the caller may drive.
        """
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        v = self._ip()
        await FallingEdge(cocotb.top.clk_i)
        return v

    async def _wait_tap(self, d: str, level: int, what: str) -> int:
        try:
            return await self.taps.ip_rst[IPRST[d]].wait_level(level, TAP_BOUND)
        except AssertionError as exc:
            raise AssertionError(f"{what}: ip_rst_n[{IPRST[d]}] ({d}) {exc}") from exc

    async def _wait_host_iso(self, d: str, what: str) -> None:
        for x in HOST_ISO[d]:
            try:
                await self.taps.iso_ack.wait_level(1, ISO_BOUND, bit=iso_name(x))
            except AssertionError as exc:
                raise AssertionError(f"{what}: host isolate-complete of {d}: {exc}") from exc

    def _host_iso_now(self, d: str) -> int:
        return min(self.taps.iso_ack.level(iso_name(x)) or 0 for x in HOST_ISO[d])

    async def _shift(self, word: int, what: str) -> int:
        self.logger.info("TDR %s word=0x%05x", what, word)
        return await self.tdr.capture_shift_update(word)

    async def _apply(self, word: int, what: str) -> None:
        """Apply ``word``: the values in one Update-DR, the enables in the next."""
        stage = stage_word(word)
        self.logger.info("TDR %s stage=0x%05x word=0x%05x", what, stage, word)
        captured = await self.tdr.apply_staged(word)
        self._ctl(
            "CTRL-OVR-STAGED",
            captured == stage,
            f"{what} captured=0x{captured:05x} stage=0x{stage:05x}",
        )

    async def _remove(self, word: int, what: str) -> tuple[int, dict]:
        """Remove the applied ``word``: the enables in one Update-DR, the values in the next.

        Returns the word that the first scan captured, and the tap marks taken
        right after its Update-DR, which releases the overrides.
        """
        stage = stage_word(word)
        self.logger.info("TDR %s stage=0x%05x word=0x%05x", what, stage, IC_RESET_IDLE)
        captured = await self.tdr.release_enables(word)
        marks = self.taps.mark()
        if stage != IC_RESET_IDLE:
            held = await self.tdr.capture_shift_update(IC_RESET_IDLE)
            self._ctl(
                "CTRL-OVR-UNSTAGED",
                held == stage,
                f"{what} captured=0x{held:05x} stage=0x{stage:05x}",
            )
        return captured, marks

    def _edges(self, d: str, marks: dict) -> int:
        """Rises and falls of the ``ip_rst_n`` tap of ``d`` since ``marks``."""
        tap, key = self.taps.ip_rst[IPRST[d]], f"ip_rst_{IPRST[d]}"
        return tap.rises_since(marks[key]) + len(tap.fall_clks_since(marks[key]))

    # ---- register access ----------------------------------------------------
    async def _sw_write(self, value: int) -> None:
        seq = SepAxiAccessSeq(
            "sw_reset_n_wr", op=SepAxiOp.WRITE, addr=SEP_RESET_CTRL_SW_RESET_N, wdata=value
        )
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"SW_RESET_N write 0x{value:02x} not OKAY")
        self.sw = value
        self.logger.info("SW_RESET_N <- 0x%02x", value)

    async def _sw_read(self) -> int:
        seq = SepAxiAccessSeq("sw_reset_n_rd", op=SepAxiOp.READ, addr=SEP_RESET_CTRL_SW_RESET_N)
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError("SW_RESET_N read not OKAY")
        return int(seq.rdata) & 0xFFFF_FFFF

    async def _arm(self, d_or_probe, idx: int = 0) -> None:
        p = PROBE[d_or_probe] if isinstance(d_or_probe, str) else d_or_probe
        val = self.plan.values[p.name][idx % N_PROBE_VALUES]
        await self.pd.write(p, val)
        got = await self.pd.read(p)
        fc = field_compare(got, val, p.mask)
        line = f"probe={p.name} armed=0x{val:08x} read=0x{got:08x} RDL reset=0x{p.reset:08x}"
        if not fc.ok or (val & p.mask) == (p.reset & p.mask):
            raise AssertionError(f"CTRL-MISSING OVR-ARM: {line} {fc.fields()}")
        self.armed[p.name] = val
        self.logger.info("CTRL-OVR-ARM: %s", line)

    async def _read_probe(self, p):
        return await self.pd.read(p)

    async def _wdt_bark(self, value: int | None = None) -> int:
        """Write ``WDOG_BARK_THOLD`` (when ``value`` is given), then read it.

        An AON register access waits for the ``clk_wdt_i`` register CDC, so the
        bus timeout covers ``WDT_CDC_CLKS`` watchdog periods for this access.
        """
        saved = self.cfg.axi_timeout_ns
        self.cfg.axi_timeout_ns = max(saved, WDT_CDC_CLKS * self.cfg.wdt_clk_period_ns)
        try:
            if value is not None:
                await self.pd.write(WDT_BARK, value)
            return await self.pd.read(WDT_BARK)
        finally:
            self.cfg.axi_timeout_ns = saved

    async def _demote2(self, op: SepAxiOp, value: int = 0) -> int:
        """One 64-bit access to ``DEMOTE_2``; returns the storage bits of a read."""
        seq = SepAxiAccessSeq(
            f"demote_2_{op.value}",
            op=op,
            addr=DEMOTE2_ADDR,
            wdata=value,
            length=8,
            size=3,
        )
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"DEMOTE_2 {op.value} not OKAY (resp={seq.resp_code})")
        return int(seq.rdata) & DEMOTE2_STORE

    async def _arm_keep_targets(self, ev: int) -> None:
        """Arm the KM, CPU control, LCC and watchdog targets of event ``ev``; read them back."""
        km = self.plan.km_irq[ev]
        await self.pd.write(KM_IRQ_EN, km)
        got_km = await self.pd.read(KM_IRQ_EN)
        nmi = self.plan.nmi_vec[ev]
        await self.pd.write(NMI_VEC, nmi)
        got_nmi = await self.pd.read(NMI_VEC)
        bark = self.plan.bark[ev]
        got_bark = await self._wdt_bark(bark)
        self.demote2 |= 1 << self.plan.demote_bits[ev]
        await self._demote2(SepAxiOp.WRITE, 1 << self.plan.demote_bits[ev])
        got_dem = await self._demote2(SepAxiOp.READ)
        line = (
            f"event={ev} {KM_IRQ_EN.name}=0x{got_km:02x}(armed 0x{km:02x} reset "
            f"0x{KM_IRQ_EN.reset:02x}) {NMI_VEC.name}=0x{got_nmi:08x}(armed 0x{nmi:08x} reset "
            f"0x{NMI_VEC.reset:08x}) {WDT_BARK.name}=0x{got_bark:08x}(armed 0x{bark:08x} reset "
            f"0x{WDT_BARK.reset:08x}) DEMOTE_2=0x{got_dem:016x}(armed 0x{self.demote2:016x} "
            f"reset 0x{DEMOTE2_RESET:016x})"
        )
        if (
            not field_compare(got_km, km, KM_IRQ_EN.mask).ok
            or not field_compare(got_nmi, nmi, NMI_VEC.mask).ok
            or not field_compare(got_bark, bark, WDT_BARK.mask).ok
            or got_dem != self.demote2
            or self.demote2 == DEMOTE2_RESET
        ):
            raise AssertionError(f"CTRL-MISSING OVR-ARM: {line}")
        self.armed[KM_IRQ_EN.name] = km
        self.armed[WDT_BARK.name] = bark
        self.logger.info("CTRL-OVR-ARM: %s", line)

    # ---- scenario -----------------------------------------------------------
    async def run_scenario(self) -> None:
        self.seed = self.random_seed()
        self.k = 0
        self.plan = Plan(self.seed)
        self.logger.info("SEED %s seed=%d", TEST, self.seed)
        for line in self.plan.lines:
            self.logger.info(line)
        self.logger.info(
            "ENV settle=%d tap_bound=%d iso_bound=%d seprst_bound=%d rst_ni_hold=%d "
            "aon_bound=%d trst_hold=%d (clk_i cycles)",
            SETTLE,
            TAP_BOUND,
            ISO_BOUND,
            SEPRST_BOUND,
            RST_NI_HOLD,
            AON_BOUND,
            TRST_HOLD,
        )

        shard = sep_shard(self, SHARDS)
        if shard is None:
            self.required_evidence = SHARDS[1]
            self.logger.info(
                "INFO-SHARD none: runs shard 1 only; shards 2 and 3 need +sep_shard and their "
                "testlist arguments"
            )
        if shard in (2, 3):
            await self.bring_up_no_cpu()
            await self._keypath(shard)
            self.result_pass(TEST, self.seed, self.k)
            return

        # Step 1: real fuse sense of the staged image.
        self.write_efuse_image(self.select_efuse_image())
        await self.bring_up_no_cpu()
        dut = cocotb.top
        self.taps = SepResetTaps(dut).start()
        self.taps.log_map(self.logger)
        self.sense = SepBitWatch(dut.sep_fuse_sense_done_o, name="sep_fuse_sense_done_o").start()
        self.pd = SepResetProbeDriver(self)
        self.tdr = SepIcResetTdr(self.rd_known)
        self.armed: dict[str, int] = {}
        self.sense_ovr: list[tuple[int, int, int]] = []
        self.demote2 = DEMOTE2_RESET
        try:
            await self._cycles(2)
            for name in ("sep_reset_n", "sep_cpu_reset_n"):
                await self.taps.resets[name].wait_level(1, TAP_BOUND)
            sw0 = await self._sw_read()
            self._ctl(
                "CTRL-BOOT",
                (sw0 & SW_MASK) == SW_DEFAULT,
                f"SW_RESET_N=0x{sw0:02x} expect=0x{SW_DEFAULT:02x} reset_taps=1,1",
            )
            self.sw = sw0 & SW_MASK
            await self.tdr.reset_and_select()
            await self._shift(IC_RESET_IDLE, "idle")
            await self._cycles(SETTLE)

            # Step 2: arm the six engine probes.
            for d in DOMS:
                await self._arm(d)

            await self._gate(True)
            skip_iso = await self._pass(1)
            await self._gate(False)
            ctl_iso = await self._sw_assert_control()
            self._grade_skip_iso(skip_iso, ctl_iso)
            await self._pulse_leg()
            await self._priority_leg()
            await self._pass(2)
            await self._seprst_leg()
            await self._gate(False)
            await self._seprst_swrst_event()
            await self._rst_ni_control()
            await self._trst_leg()
        finally:
            await self._gate(False)
            await self.taps.stop()
            await self.sense.stop()
        self.result_pass(TEST, self.seed, self.k)

    async def _keypath(self, shard: int) -> None:
        """Key-path and mailbox legs (``tests/system/sep_ip_reset_override_keypath.py``)."""
        tdr = SepIcResetTdr(self.rd_known)
        await tdr.reset_and_select()
        await tdr.capture_shift_update(IC_RESET_IDLE)
        await self._cycles(SETTLE)
        await SepKeyPathLegs(self, tdr).run(shard)

    # ---- steps 3 and 7: the (E, V) passes -----------------------------------
    async def _pass(self, n: int) -> dict[str, list[int]]:
        """Pass 1 (software bits at 1) or pass 2 (SW_RESET_N = 0x00).

        Returns, for pass 1, per domain the [cycles, high cycles] of its
        host-path isolate-complete bits over every override of the domain.
        """
        skip_iso = {d: [0, 0] for d in DOMS}
        moving: list[int] = []  # edges of each cell whose expected level differs from its bit
        if n == 2:
            await self._sw_write(self.sw & ~ENGINE_BITS)
            for d in DOMS:
                await self._wait_tap(d, 0, "pass 2 SW_RESET_N=0x00")
        for pair in self.plan.pairs:
            sw_bits = {d: (self.sw >> IPRST[d]) & 1 for d in DOMS}
            marks = self.taps.mark()
            await self._apply(pair.word(), f"pass{n} pair={pair.idx} apply")
            await self._cycles(SETTLE)
            settled = await self._ip_ro()
            await self._cycles(pair.hold - SETTLE)
            held = await self._ip_ro()
            moved = {d: self._edges(d, marks) for d in DOMS}
            exps = {d: pair.val(d) if pair.en(d) else sw_bits[d] for d in DOMS}
            for d in DOMS:
                exp = exps[d]
                got_s = (settled >> IPRST[d]) & 1
                got_h = (held >> IPRST[d]) & 1
                ok = got_s == exp and got_h == exp
                v = pair.val(d) if pair.en(d) else "-"
                vals = (
                    f"pass={n} pair={pair.idx} dom={d} E={pair.en(d)} V={v} "
                    f"sw_bit={sw_bits[d]} ip_rst_n={got_s} held={got_h} expected={exp} "
                    f"edges_from_apply={moved[d]}"
                )
                self._chk("CHK-OVR-IP", ok, vals)
            decoy = None
            if n == 1 and pair.idx == 0:
                decoy = pair.word() ^ IC_RESET_IDLE
                await self.tdr.shift_only(decoy)
            captured, _ = await self._remove(pair.word(), f"pass{n} pair={pair.idx} remove")
            if decoy is not None:
                live = captured == pair.word()
                cause = (
                    ""
                    if live
                    else " (the shift-stage word means a dead Capture-DR; any other word means "
                    "a lost or wrong Update-DR)"
                )
                self._ctl(
                    "CTRL-OVR-CAPTURE-LIVE",
                    live,
                    f"shift_stage_before_capture=0x{decoy:05x} captured=0x{captured:05x} "
                    f"applied=0x{pair.word():05x}{cause}",
                )
            self._ctl(
                "CTRL-OVR-APPLIED",
                captured == pair.word(),
                f"pass={n} pair={pair.idx} captured=0x{captured:05x} applied=0x{pair.word():05x}",
            )
            await self._cycles(SETTLE)
            await ReadOnly()
            edges = {d: self._edges(d, marks) for d in DOMS}
            await RisingEdge(cocotb.top.clk_i)
            still = [d for d in DOMS if exps[d] == sw_bits[d]]
            moving += [edges[d] for d in DOMS if d not in still]
            if still:
                self._chk(
                    "CHK-OVR-HOLD",
                    not any(edges[d] for d in still),
                    f"pass={n} pair={pair.idx} E=0b{pair.e:06b} V=0b{pair.v:06b} ip_rst_n edges "
                    f"from the stage scan to {SETTLE} cycles after the removal: "
                    + ",".join(f"{d}={edges[d]}" for d in still)
                    + " expected 0 each (the override level equals the SW_RESET_N level)",
                )
            if n == 1:
                cyc = self.taps.iso_ack.clk - marks["iso_ack"].clk
                for d in DOMS:
                    if not pair.en(d):
                        continue
                    hi = max(
                        self.taps.iso_ack.high_clocks_since(marks["iso_ack"], iso_name(x))
                        for x in HOST_ISO[d]
                    )
                    skip_iso[d][0] += cyc
                    skip_iso[d][1] += hi
                    if hi:
                        self.logger.error(
                            "CHK-OVR-SKIP-ISO FAIL: dom=%s pair=%d host isolate-complete "
                            "high %d of %d cycles under the override with sw_bit=1",
                            d,
                            pair.idx,
                            hi,
                            cyc,
                        )
                        raise AssertionError(f"CHK-OVR-SKIP-ISO FAIL: dom={d} pair={pair.idx}")
                await self._pass1_return(pair)
        self._ctl(
            "CTRL-OVR-HOLD",
            bool(moving) and min(moving) >= 2,
            f"pass={n} cells whose override level differs from the SW_RESET_N level="
            f"{len(moving)} least edges per cell={min(moving, default=0)} (need 2 or more)",
        )
        if n == 2:
            await self._sw_write(self.sw | ENGINE_BITS)
            for d in DOMS:
                await self._wait_tap(d, 1, "pass 2 SW_RESET_N=0x7e")
            for d in DOMS:
                await self._arm(d)
        return skip_iso

    async def _pass1_return(self, pair: Pair) -> None:
        held0 = [d for d in DOMS if pair.en(d) and not pair.val(d)]
        for d in held0:
            await self._wait_tap(d, 1, f"pair={pair.idx} override removed")
        for d in DOMS:
            p = PROBE[d]
            got = await self._read_probe(p)
            if d in held0:
                exp, kind = p.reset, "default"
            else:
                exp, kind = self.armed[p.name], "retained"
            fc = field_compare(got, exp, p.mask)
            self._chk(
                "CHK-OVR-RETURN",
                fc.ok,
                f"pair={pair.idx} dom={d} probe={kind} reg={p.name} {fc.fields()}",
            )
        for d in held0:
            await self._arm(d)

    # ---- step 4: software-assert control ------------------------------------
    async def _sw_assert_control(self) -> dict[str, int]:
        """Step 4: a software assert of each domain raises its host-path bits."""
        cycles: dict[str, int] = {}
        for d in DOMS:
            m = self.taps.mark()
            await self._sw_write(self.sw & ~(1 << IPRST[d]))
            try:
                await self._wait_host_iso(d, f"control sw assert {d}")
            except AssertionError as exc:
                self._ctl("CTRL-SW-ASSERT", False, f"dom={d} host_iso_ack_rise=none ({exc})")
            rises = [
                self.taps.iso_ack.rise_clks_since(m["iso_ack"], iso_name(x)) for x in HOST_ISO[d]
            ]
            rise = max(r[0] for r in rises) - m["iso_ack"].clk if all(rises) else -1
            self._ctl(
                "CTRL-SW-ASSERT",
                rise >= 0,
                f"dom={d} host_iso_ack_rise_cycle={rise} (from the write issue)",
            )
            await self._wait_tap(d, 0, f"control sw assert {d}")
            await self._sw_write(self.sw | (1 << IPRST[d]))
            await self._wait_tap(d, 1, f"control sw release {d}")
            await self._arm(d)
            cycles[d] = rise
        return cycles

    def _grade_skip_iso(self, skip: dict[str, list[int]], ctl: dict[str, int]) -> None:
        for d in DOMS:
            n, hi = skip[d]
            self._chk(
                "CHK-OVR-SKIP-ISO",
                hi == 0 and n > 0,
                f"dom={d} sw_bit=1 iso_ack_max={1 if hi else 0} over {n} cycles "
                f"control_sw_assert_iso_ack_cycle={ctl[d]}",
            )

    # ---- step 5: pulse leg --------------------------------------------------
    async def _pulse_leg(self) -> None:
        d0, d1, w = self.plan.pulse_d0, self.plan.pulse_d1, self.plan.wdt_width
        dut = cocotb.top
        # Set-up write, window closed.
        await self._sw_write(self.sw & ~(1 << IPRST[d1]))
        await self._wait_tap(d1, 0, "pulse leg set-up")
        await self._gate(True)
        word = tdr_word(
            apply=(TDR_PORT[d0], TDR_PORT[d1]),
            hold=(TDR_PORT[d0],),
        )
        await self._apply(word, f"pulse leg v0={d0} v1={d1}")
        await self._cycles(SETTLE)
        v0_low = v1_high = cpu_low = 0
        await FallingEdge(dut.clk_i)
        dut.wdt_rst_ni_i.value = 0
        for _ in range(w):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            ip = self._ip()
            v0_low += 1 - ((ip >> IPRST[d0]) & 1)
            v1_high += (ip >> IPRST[d1]) & 1
            cpu_low += 1 - self.rd_known(dut.sep_cpu_reset_n_o)
        await FallingEdge(dut.clk_i)
        dut.wdt_rst_ni_i.value = 1
        await self.taps.resets["sep_cpu_reset_n"].wait_level(1, TAP_BOUND)
        await self._remove(word, "pulse leg remove")
        await self._wait_tap(d0, 1, "pulse leg v0 tap after removal")
        await self._cycles(SETTLE)
        await ReadOnly()
        d1_after = self._tap(d1)
        moved = int(d1_after == 0)
        self._chk(
            "CHK-OVR-PULSE",
            v0_low == w and v1_high == w and cpu_low == w and moved,
            f"pulse=WDT v0_dom={d0} v0_tap_low_cycles={v0_low}/{w} v1_dom={d1} v1_sw_bit=0 "
            f"v1_tap_high_cycles={v1_high}/{w} cpu_rst_low_on_wdt={int(cpu_low == w)} "
            f"moved_after_removal={moved}",
        )
        await RisingEdge(dut.clk_i)
        await self._sw_write(self.sw | (1 << IPRST[d1]))
        await self._wait_tap(d1, 1, "pulse leg v1 release")
        for d in (d0, d1):
            await self._arm(d)

    # ---- step 6: priority leg -----------------------------------------------
    async def _priority_leg(self) -> None:
        for d, order, hold in self.plan.prio:
            key = f"ip_rst_{IPRST[d]}"
            force = tdr_word(apply=(TDR_PORT[d],), hold=(TDR_PORT[d],))
            if order == "sw_first":
                await self._sw_write(self.sw & ~(1 << IPRST[d]))
                await self._wait_tap(d, 0, f"priority {d} assert")
                await self._wait_host_iso(d, f"priority {d} assert")
                m = self.taps.mark()
                await self._apply(force, f"priority {d} force")
                await self._cycles(SETTLE)
                await ReadOnly()
                edges = self._edges(d, m)
                await RisingEdge(cocotb.top.clk_i)
                self._chk(
                    "CHK-OVR-HOLD",
                    edges == 0,
                    f"priority dom={d} order={order} sw_bit=0 override=0: ip_rst_n edges from the "
                    f"stage scan to {SETTLE} cycles after the force={edges} expected 0",
                )
            else:
                await self._wait_tap(d, 1, f"priority {d} before the force")
                sw_bit = (self.sw >> IPRST[d]) & 1
                m = self.taps.mark()
                await self._apply(force, f"priority {d} force")
                await self._cycles(SETTLE)
                await ReadOnly()
                falls = len(self.taps.ip_rst[IPRST[d]].fall_clks_since(m[key]))
                tap = self._tap(d)
                self._ctl(
                    "CTRL-OVR-PRIO-FORCE",
                    sw_bit == 1 and falls > 0 and tap == 0,
                    f"dom={d} order={order} sw_bit={sw_bit} tap_falls_after_force={falls} "
                    f"tap={tap} over {SETTLE}",
                )
                await RisingEdge(cocotb.top.clk_i)
                await self._sw_write(self.sw & ~(1 << IPRST[d]))
                await self._wait_host_iso(d, f"priority {d} assert")
            await self._cycles(SETTLE)
            await ReadOnly()
            iso_before = self._host_iso_now(d)
            await RisingEdge(cocotb.top.clk_i)
            m = self.taps.mark()
            if order == "sw_first":
                await self._sw_write(self.sw | (1 << IPRST[d]))
            else:
                await self._remove(force, f"priority {d} release override")
            await self._cycles(SETTLE + hold)
            await ReadOnly()
            rose = self.taps.ip_rst[IPRST[d]].rises_since(m[key])
            high = self.taps.ip_rst[IPRST[d]].high_clocks_since(m[key])
            first_ok = rose == 0 and high == 0 and self._tap(d) == 0
            iso_at_second = self._host_iso_now(d)
            await RisingEdge(cocotb.top.clk_i)
            if order == "sw_first":
                _, m2 = await self._remove(force, f"priority {d} release override")
            else:
                # The software bit is written to 1 only with every host-path
                # isolate-complete bit of the domain high.
                iso_before = min(iso_before, iso_at_second)
                m2 = self.taps.mark()
                await self._sw_write(self.sw | (1 << IPRST[d]))
            await self._wait_tap(d, 1, f"priority {d} second release")
            # A drop and a second rise right after the first one are in the count.
            await self._cycles(SETTLE)
            rise_clks = self.taps.ip_rst[IPRST[d]].rise_clks_since(m[key])
            rises_all = len(rise_clks)
            rises_second = len(self.taps.ip_rst[IPRST[d]].rise_clks_since(m2[key]))
            gap_ok = rises_all == 1 and rises_second == 1
            p = PROBE[d]
            got = await self._read_probe(p)
            fc = field_compare(got, p.reset, p.mask)
            first = "sw_bit" if order == "sw_first" else "override"
            self._chk(
                "CHK-OVR-PRIO",
                iso_before == 1 and first_ok and gap_ok and fc.ok,
                f"dom={d} order={order} first_release={first} "
                f"iso_ack_high_before_sw_release={iso_before} "
                f"tap_after_first_release={0 if first_ok else 1} (rises={rose} "
                f"high_cycles={high} over {SETTLE + hold}) tap_after_second=1 "
                f"rises_from_first_release={rises_all} rises_after_second_release={rises_second} "
                f"second_release_clk={m2[key].clk} rise_clks={rise_clks} "
                f"probe_default: {fc.fields()}",
            )
            await self._arm(d)

    # ---- step 8: sep_reset_n override ---------------------------------------
    async def _seprst_leg(self) -> None:
        dut = cocotb.top
        # aon_rst_n leaves reset through a 16-stage synchronizer on clk_wdt_i, so it
        # reads 1 only some 16 watchdog periods after the last rst_ni or wdt_rst_ni
        # release, here the wdt_rst_ni pulse of the pulse leg. The leg starts once it
        # reads 1, so a fall during the override can show.
        aon = self.taps.resets["aon_rst_n"]
        start = aon.clk
        at = await aon.wait_level(1, AON_BOUND)
        self.logger.info(
            "CTRL-AON-UP: aon_rst_n=1 after %d tap clocks (bound %d)", at - start, AON_BOUND
        )
        for ev in range(self.plan.events):
            for p in SEPRST_REGS:
                await self._arm(p, ev + 1)
            for d in DOMS:
                await self._arm(d, ev + 1)
            await self._arm_keep_targets(ev)
            sw_before = await self._sw_read()
            if (sw_before & SW_MASK) != SW_DEFAULT:
                raise AssertionError(f"SW_RESET_N before the override reads 0x{sw_before:02x}")
            for p in (*SEPRST_REGS, *(PROBE[d] for d in DOMS)):
                got = await self._read_probe(p)
                fc = field_compare(got, self.armed[p.name], p.mask)
                if not fc.ok:
                    raise AssertionError(f"armed {p.name} before the override: {fc.fields()}")
            samples: list[tuple[int, int, int, int, int, int]] = []
            stop = [False]

            async def sampler() -> None:
                while not stop[0]:
                    await RisingEdge(dut.clk_i)
                    await ReadOnly()
                    samples.append(
                        (
                            self.rd_known(dut.dbg_sep_reset_n_o),
                            self._ip() & ENGINE_BITS,
                            self.rd_known(dut.sep_fuse_sense_done_o),
                            self.rd_known(dut.aon_rst_n_probe_o),
                            self.rd_known(dut.pr_sram_memif_rst_n_o),
                            self.rd_known(dut.pr_rom_memif_rst_n_o),
                        )
                    )

            await RisingEdge(dut.clk_i)
            task = cocotb.start_soon(sampler())
            await self._apply(
                SEP_RESET_WORD,
                f"sep_reset_n override event={ev}",
            )
            # Window marks are taken on falling edges, where every rising-edge sample
            # before them is already recorded, so the window holds exactly the drawn
            # width of samples on every simulator. It ends where the removal starts; the
            # first Update-DR of the removal releases the override.
            await FallingEdge(dut.clk_i)
            start = len(samples)
            await self._cycles(self.plan.seprst_width)
            await FallingEdge(dut.clk_i)
            removal = len(samples)
            await self._remove(SEP_RESET_WORD, f"sep_reset_n override remove event={ev}")
            await self.taps.resets["sep_reset_n"].wait_level(1, SEPRST_BOUND)
            await self._cycles(2)
            stop[0] = True
            await task
            win = samples[start + SETTLE : removal]
            if len(win) != self.plan.seprst_width - SETTLE:
                raise AssertionError(
                    f"sep_reset_n override window holds {len(win)} samples, drawn "
                    f"{self.plan.seprst_width} - settle {SETTLE}"
                )
            seprst_low = sum(1 for s in win if s[0] == 0)
            ip_high = sum(1 for s in win if s[1] != 0)
            aon_low = sum(1 for s in samples if s[3] == 0)
            taps_or = 0
            for smp in win:
                taps_or |= smp[1]
            sense_low = sum(1 for s in samples if s[2] == 0)
            sram_low = sum(1 for s in win if s[4] == 0)
            rom_low = sum(1 for s in win if s[5] == 0)
            mem_after = (samples[-1][4], samples[-1][5])
            self._chk(
                "CHK-OVR-AND",
                seprst_low == len(win)
                and ip_high == 0
                and aon_low == 0
                and sram_low == len(win)
                and rom_low == len(win)
                and mem_after == (1, 1),
                f"event={ev} width={self.plan.seprst_width} graded_cycles={len(win)} "
                f"sep_reset_n_low={seprst_low} ip_rst_n[6:1]=0b{taps_or >> 1:06b} "
                f"(OR over the graded cycles, cycles_with_a_high_tap={ip_high}) "
                f"aon_rst_n={int(aon_low == 0)} (low_cycles={aon_low} of {len(samples)}) "
                f"sram_memif_rst_n_low={sram_low} rom_memif_rst_n_low={rom_low} "
                f"sram,rom_memif_rst_n_after_release={mem_after[0]},{mem_after[1]} "
                f"SW_RESET_N_before=0x{sw_before & SW_MASK:02x}",
            )
            self.sense_ovr.append((ev, sense_low, len(samples)))
            for d in DOMS:
                await self._wait_tap(d, 1, f"sep_reset_n override event={ev} release")
            n_ok = 0
            regs = (*SEPRST_REGS, *(PROBE[d] for d in DOMS), KM_IRQ_EN, NMI_VEC)
            for p in regs:
                got = await self._read_probe(p)
                fc = field_compare(got, p.reset, p.mask)
                self.logger.info(
                    "INFO-OVR-DOMAIN event=%d reg=%s %s %s",
                    ev,
                    p.name,
                    fc.fields(),
                    "default" if fc.ok else "NOT-RESET",
                )
                n_ok += int(fc.ok)
            sw_after = await self._sw_read()
            self._ctl(
                "CTRL-OVR-SWRST",
                (sw_after & SW_MASK) == SW_DEFAULT,
                f"SW_RESET_N=0x{sw_after & SW_MASK:02x}",
            )
            self._chk(
                "CHK-OVR-DOMAIN",
                n_ok == len(regs),
                f"event={ev} sep_reset_n_domain_reset={n_ok}/{len(regs)}",
            )
            got_bark = await self._wdt_bark()
            got_dem = await self._demote2(SepAxiOp.READ)
            fc_bark = field_compare(got_bark, self.armed[WDT_BARK.name], WDT_BARK.mask)
            self._chk(
                "CHK-OVR-KEEP",
                fc_bark.ok and got_dem == self.demote2,
                f"event={ev} {WDT_BARK.name} {fc_bark.fields()} reset=0x{WDT_BARK.reset:08x} "
                f"DEMOTE_2=0x{got_dem:016x} armed=0x{self.demote2:016x} "
                f"reset=0x{DEMOTE2_RESET:016x}",
            )

    async def _seprst_swrst_event(self) -> None:
        """One ``sep_reset_n`` override with one engine bit of ``SW_RESET_N`` at 0."""
        d = self.plan.swrst_dom
        armed = SW_DEFAULT & ~(1 << IPRST[d])
        await self._sw_write(armed)
        await self._wait_tap(d, 0, "SW_RESET_N event set-up")
        before = await self._sw_read() & SW_MASK
        if before != armed:
            raise AssertionError(
                f"CTRL-MISSING OVR-ARM: SW_RESET_N=0x{before:02x} armed=0x{armed:02x}"
            )
        await self._apply(SEP_RESET_WORD, "sep_reset_n override event=swrst")
        await self.taps.resets["sep_reset_n"].wait_level(0, SEPRST_BOUND)
        await self._cycles(self.plan.seprst_width)
        await self._remove(SEP_RESET_WORD, "sep_reset_n override remove event=swrst")
        await self.taps.resets["sep_reset_n"].wait_level(1, SEPRST_BOUND)
        await self._cycles(SETTLE)
        after = await self._sw_read() & SW_MASK
        self._chk(
            "CHK-OVR-DOMAIN",
            after == SW_DEFAULT,
            f"event=swrst dom={d} SW_RESET_N before=0x{before:02x} after=0x{after:02x} "
            f"expected=0x{SW_DEFAULT:02x}",
        )
        self.sw = after
        await self._wait_tap(d, 1, "SW_RESET_N event release")
        await self._arm(d)

    # ---- step 10: PTAP TRST of the IC_RESET TDR ------------------------------
    async def _trst_window(self, what: str) -> tuple[list[tuple[int, int, int, int]], int, int]:
        """Sample PRE_TRST cycles, pulse TRST, and sample through the pulse and TRST_HOLD.

        Returns the samples (``dbg_sep_reset_n_o``, ``sep_fuse_sense_done_o``, TRST
        pin, ``sep_reset_n`` override select at the SEP input), the index of the
        first sample with TRST driven, and the index of the first sample after the
        release.
        """
        dut = cocotb.top
        samples: list[tuple[int, int, int, int]] = []
        stop = [False]

        async def sampler() -> None:
            while not stop[0]:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                samples.append(
                    (
                        self.rd_known(dut.dbg_sep_reset_n_o),
                        self.rd_known(dut.sep_fuse_sense_done_o),
                        self.rd_known(dut.jtag_ic_reset_trst_n_i),
                        self.rd_known(dut.jtag_sep_reset_n_ovrd_probe_o),
                    )
                )

        await FallingEdge(dut.clk_i)
        task = cocotb.start_soon(sampler())
        await self._cycles(PRE_TRST)
        await FallingEdge(dut.clk_i)
        start = len(samples)
        low_ps = int(round(self.plan.trst_width * self.cfg.sys_clk_period_ns * 1000))
        self.logger.info(
            "TRST %s width=%d clk_i cycles (%d ps)", what, self.plan.trst_width, low_ps
        )
        await self.tdr.trst_pulse(low_ps)
        await FallingEdge(dut.clk_i)
        released = len(samples)
        await self._cycles(TRST_HOLD)
        await FallingEdge(dut.clk_i)
        stop[0] = True
        await task
        # The sampler ends in ReadOnly; leave it before the caller drives a pin.
        await FallingEdge(dut.clk_i)
        trst_low = sum(1 for x in samples if x[2] == 0)
        hold = len(samples) - released
        if start != PRE_TRST or trst_low == 0 or hold < TRST_HOLD:
            raise AssertionError(
                f"TRST window {what}: pre_trst_samples={start} trst_low_cycles={trst_low} "
                f"hold_cycles={hold} (need {PRE_TRST}, >0 and >={TRST_HOLD}); the pulse "
                f"is not inside the sampled window"
            )
        return samples, start, released

    async def _trst_leg(self) -> None:
        """TRST after fuse sense: idle override logged, applied override graded."""
        dut = cocotb.top
        await self.sense.wait_level(1, TAP_BOUND)
        await self.taps.resets["sep_reset_n"].wait_level(1, TAP_BOUND)
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        pre = (
            self.rd_known(dut.sep_fuse_sense_done_o),
            self.rd_known(dut.dbg_sep_reset_n_o),
            self.rd_known(dut.jtag_sep_reset_n_ovrd_probe_o),
        )
        await FallingEdge(dut.clk_i)
        if pre != (1, 1, 0):
            raise AssertionError(
                f"TRST leg precondition: sep_fuse_sense_done_o={pre[0]} "
                f"dbg_sep_reset_n_o={pre[1]} sep_reset_n_ovrd={pre[2]}, expected 1, 1 "
                f"and 0 with the override idle"
            )
        # Idle TDR: the TDR holds its reset value, so TRST changes no SEP input.
        # Logged only.
        idle, _, _ = await self._trst_window("override idle")
        self.logger.info(
            "INFO-OVR-TRST-IDLE LOG: sep_reset_n_ovrd values=%s sep_fuse_sense_done_o_low=%d "
            "dbg_sep_reset_n_o_low=%d over %d cycles; the TDR holds its reset value, so "
            "no SEP input changes (not graded)",
            sorted({x[3] for x in idle}),
            sum(1 for x in idle if x[1] == 0),
            sum(1 for x in idle if x[0] == 0),
            len(idle),
        )

        # Graded: the TDR forces sep_reset_n low, then TRST clears the TDR, so the
        # override select at the SEP input falls and the override releases.
        tap = self.taps.resets["sep_reset_n"]
        await self._apply(SEP_RESET_WORD, "TRST sep_reset_n override")
        await tap.wait_level(0, TAP_BOUND)
        await self._cycles(TRST_HOLD)
        win, start, released = await self._trst_window("override applied")
        before, after = win[:start], win[start:]
        sense_low = sum(1 for x in win if x[1] == 0)
        trst_low = sum(1 for x in win if x[2] == 0)
        tap_low_at_start = int(all(x[0] == 0 for x in before) and after[0][0] == 0)
        tap_high_at_end = int(win[-1][0] == 1)
        ovrd_before = int(all(x[3] == 1 for x in before))
        fall = next((i for i, x in enumerate(after) if x[3] == 0), None)
        ovrd_fell = int(fall is not None and all(x[3] == 0 for x in after[fall:]))
        self._chk(
            "CHK-OVR-TRST",
            sense_low == 0
            and tap_low_at_start == 1
            and tap_high_at_end == 1
            and ovrd_before == 1
            and ovrd_fell == 1,
            f"override applied: sep_fuse_sense_done_o_low={sense_low} over {len(win)} "
            f"cycles (pre_trst={start} trst_low_cycles={trst_low} "
            f"hold_cycles={len(win) - released}) dbg_sep_reset_n_o low_at_trst={tap_low_at_start} "
            f"high_at_end={tap_high_at_end} sep_reset_n_ovrd 1_before_trst={ovrd_before} "
            f"fell_to_0={ovrd_fell} (trst_cycle={fall if fall is not None else -1})",
        )
        await tap.wait_level(1, SEPRST_BOUND)
        for d in DOMS:
            await self._wait_tap(d, 1, "TRST release")

    # ---- step 9: rst_ni control ---------------------------------------------
    async def _rst_ni_control(self) -> None:
        m_sense = self.sense.mark()
        m_aon = self.taps.resets["aon_rst_n"].mark()
        res = await self.pulse_rst_ni(hold_cycles=RST_NI_HOLD)
        await self.taps.resets["sep_cpu_reset_n"].wait_level(1, TAP_BOUND)
        cyc = self.sense.clk - m_sense.clk
        sense_low = cyc - self.sense.high_clocks_since(m_sense)
        acyc = self.taps.resets["aon_rst_n"].clk - m_aon.clk
        aon_low = acyc - self.taps.resets["aon_rst_n"].high_clocks_since(m_aon)
        self._ctl(
            "CTRL-RST-NI",
            sense_low > 0 and aon_low > 0,
            f"hold={RST_NI_HOLD} sep_fuse_sense_done_o_low_cycles={sense_low} "
            f"aon_rst_n_low_cycles={aon_low} release_clks={res['release_clks']}",
        )
        for ev, low, n in self.sense_ovr:
            self._chk(
                "CHK-OVR-SENSE",
                low == 0 and n > 0,
                f"event={ev} sep_fuse_sense_done_o high every cycle ({n - low}/{n}) "
                f"control_rst_ni_sense_done_low=1 control_rst_ni_aon_rst_n_low=1",
            )
