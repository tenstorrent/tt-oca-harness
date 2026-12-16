# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shadowed-register update errors, the AES AUX lock and reset, and malformed crypto alerts.

Contract:
  * Two different writes to AES CTRL_SHADOWED set
    STATUS.ALERT_RECOV_CTRL_UPDATE_ERR and a recoverable alert, leave
    ALERT_FATAL_FAULT at 0, and the unit restarts when the register is written
    again (``vendor/lowRISC/opentitan/upstream/hw/ip/aes/data/aes.hjson``,
    CTRL_SHADOWED and ``recov_ctrl_update_err``). An equal pair commits and
    raises no alert.
  * AES CTRL_AUX_SHADOWED: "This register is shadowed, meaning two subsequent
    write operations are required to change its content. If the two write
    operations try to set a different value, a recoverable alert is triggered
    (See Status Register)." (``vendor/lowRISC/opentitan/upstream/hw/ip/aes/data/aes.hjson:825-826``).
    The AES recoverable alert channel is ORed into the Crypto alert source
    (``hw/sys/sep/doc/crypto.adoc:123-128``, routing table row AES ``:142``,
    ``:152-153``).
  * AES CTRL_GCM_SHADOWED: "If the two write operations try to set a different
    value, a recoverable alert is triggered (See Status Register)."
    (``vendor/lowRISC/opentitan/upstream/hw/ip/aes/data/aes.hjson:1024``,
    ``recov_ctrl_update_err`` ``:1032``). An equal pair commits and raises no
    alert. The register takes a value only while the unit is idle (``:1021-1022``);
    a read clears its phase tracking (``:1025``). The pairs follow a GCM_INIT run
    with a key and an IV, after which GCM_RESTORE, GCM_AAD, GCM_TEXT and GCM_TAG
    are the legal next phases (``:1049-1053``;
    ``vendor/lowRISC/opentitan/upstream/hw/ip/aes/doc/programmers_guide.md:151-159``).
  * Every AES STATUS read that shows ALERT_RECOV_CTRL_UPDATE_ERR shows
    ALERT_FATAL_FAULT 0: the update error is the recoverable alert
    (``aes.hjson:233-235``), it is not one of the fatal fault causes
    (``aes.hjson:1001-1011``), and life-cycle escalation is tied to its inactive
    state (``hw/sys/sep/doc/aes.adoc:37-38``).
  * CTRL_AUX_REGWEN is RW0C: once cleared it blocks CTRL_AUX_SHADOWED writes,
    and a write of 1 does not set it again
    (``vendor/lowRISC/opentitan/overlay/regs/aes/regs/gen/adoc/aes.adoc``).
  * An AES reset clears the update error; the AES core uses ``rst_ni`` for
    both reset domains (``hw/sys/sep/doc/aes.adoc``, OCAH Modifications).
  * A malformed encoding on the alert pair of a crypto alert receiver raises
    its integrity fail, and the Crypto alert source (PIC source 33, vector bit
    32) is the OR of every receiver pulse and integrity fail
    (``hw/sys/sep/doc/crypto.adoc``, OpenTitan Alert Termination;
    ``hw/sys/sep/doc/interrupts.adoc``).

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense``,
``+esrc_noise_force``, VCS only (the AES reset leg reads state after reset
and requires every bit to be known). AES and KMAC run; HMAC and OTBN are
released for the malformed alert leg; ABR and the Key Manager stay in reset.
The malformed pair uses the crypto alert sender inject of ``tb/tb_top.sv``
(``crypto_alert_inject_i``, ``crypto_alert_inject_idx_i``,
``crypto_alert_inject_val_i``).

Randomization (``SepSeededRng`` from the run seed, drawn before the first
stimulus): the AES values A and B (legal, different in one drawn field), the
AUX pair order (the values differ in KEY_TOUCH_FORCES_RESEED only), the KMAC
values (different in one drawn endianness bit), the KMAC threshold pair, the
gap of each pair (0 to 64 clocks), the KMAC message, the AES data, the order
of the six blocks of the malformed alert leg, the receiver of each block, the
wire value of each malformed pair and the ALERT_TEST bit of each block; then the
GCM values A_GCM and B_GCM (a GCM_INIT next phase and a NUM_VALID_BYTES of 1 to
16, different in one drawn field), the gap of each GCM pair and the 96-bit GCM IV.

Checkers:
  CHK-SHADOW-ERR       AES mismatched pair: status bit set, bit 32 pulses,
                       ALERT_FATAL_FAULT 0.
  CHK-SHADOW-CTRL      AES equal pair: no pulse over 4 x c_err clocks, the
                       register reads A and STATUS.ALERT_RECOV_CTRL_UPDATE_ERR
                       reads its reset value 0 (``aes.hjson:992-995``). Control:
                       the mismatched pair pulsed.
  CHK-SHADOW-RESTART   after R written twice the next AES block equals its golden.
                       Control: CTRL-SHADOW-RECOV-RB, CTRL_SHADOWED reads R
                       after the pair (``aes.hjson:633``). R differs from the
                       value read before the pair (logged as ``held_before``):
                       its PRNG_RESEED_RATE is PER_64 when that value equals
                       the PER_8K word.
  CHK-GCM-SHADOW-ERR   AES GCM mismatched pair after GCM_INIT: no bit 32 rise up
                       to the second write, the first rise within 4 x c_err
                       clocks of it, ALERT_FATAL_FAULT 0. Control:
                       CTRL-GCM-INIT, CTRL_SHADOWED.MODE reads AES_GCM after the
                       GCM_INIT set-up of the leg.
  CHK-GCM-SHADOW-STATUS AES GCM mismatched pair: STATUS.ALERT_RECOV_CTRL_UPDATE_ERR
                       reads 0 before the pair and 1 after it (``aes.hjson:1024``
                       "(See Status Register)", ``:1032`` ``recov_ctrl_update_err``,
                       ``:992-996``).
  CHK-GCM-SHADOW-WRITE AES GCM equal pair of A_GCM: no bit 32 rise over 4 x c_err
                       clocks, PHASE and NUM_VALID_BYTES read A_GCM and the
                       update error reads 0. Controls: CTRL-GCM-INIT as above;
                       CTRL-GCM-SHADOW-PRE, the read before the pair gives the
                       RDL reset value (GCM_INIT, 16), which differs from A_GCM.
  CHK-SHADOW-FATAL-QUIET every AES STATUS read inside an FCOV window that shows
                       the update error shows ALERT_FATAL_FAULT 0 (graded at the
                       bus, at the read). Control: CTRL-SHADOW-FATAL-QUIET, the
                       mismatched CTRL_SHADOWED pair of the AES pass and of the
                       AES reset leg each give at least one such read.
  CHK-AUX-SHADOW-ERR   AES AUX mismatched pair: no bit 32 rise up to the second
                       write, the first rise within 4 x c_err clocks of it.
                       Control:
                       CTRL-AUX-SHADOW-EQ, the equal pair gives no pulse.
  CHK-AUX-SHADOW-STATUS AES AUX mismatched pair: STATUS.ALERT_RECOV_CTRL_UPDATE_ERR
                       reads 0 before the pair and 1 after it. CTRL_AUX_SHADOWED
                       points its recoverable alert at the Status Register
                       (``aes.hjson:826``) and names ``recov_ctrl_update_err``
                       as its update-error alert (``:833``); the update-error
                       field of STATUS is that bit (``:992-996``).
  CHK-AUX-SHADOW-WRITE AES AUX equal pair of A_AUX: the register reads A_AUX and
                       the update error reads 0. Control: CTRL-AUX-SHADOW-PRE, the read before the pair
                       gives the reset value 0x1 (``aes.adoc:131``), which
                       differs from A_AUX.
  CHK-AUX-REGWEN       REGWEN reads 0 after a 0 write, a new AUX pair does not
                       land, a 1 write leaves REGWEN at 0. Control: the same
                       AUX write lands before the lock.
  CHK-AUX-RESET        after an AES reset the update error reads 0 with no X,
                       CTRL_AUX_SHADOWED reads its reset value
                       (``aes.adoc:126``, ``aes.adoc:131``) and two new AUX
                       pairs land: A_AUX, which differs from the reset value,
                       then B_AUX. Control: before the reset
                       the AUX register differs from its reset value and the
                       update error reads 1.
  CHK-ALERT-MALFORMED  per block: bit 32 stays 0 over a quiet window before and
                       rises during the malformed pair on a clock 2 to
                       4 x c - 1 (inclusive) after the mark. The level after
                       the release and its quiet window are logged
                       (INFO-ALERT-MALFORMED-POST): no text states them.
                       c: the ALERT_TEST delay of the block in the same trial.
                       The mark is the last clock sampled before the inject:
                       the leaf drives the inject on clock 1 and the pair is
                       forced at the falling edge after it, so clock 2 is the
                       first clock that can show the rise. The FCOV sampler
                       counts the same clocks from the same mark and fills
                       ``x_alert_source`` only inside the same window
                       (``alert_rise_bound`` = 4 x c).
FCOV (owner window of this leaf): each graded cell of ``sep_aes_fault_cg``,
``cp_aux_regwen`` and ``x_alert_source`` is held at its DUT event and samples
only when the leaf writes its ``aes_shadow_pass`` bit, after the check of that
instance passed and before the window closes (``env/sep_fcov_gate.py``,
``set_aes_shadow_pass``). A FAIL closes the window first, which drops the held
cells. ``cp_fatal_quiet`` samples at the graded STATUS read itself: its sample
condition is the per-read compare of CHK-SHADOW-FATAL-QUIET.

``INFO-AES-SEC-PARAMS`` logs the AES build parameters SecMasking and
SecAllowForcingMasks at leaf start (``aes_sec_params_o``): ``aes.hjson`` gives
only the OpenTitan defaults and no SEP text states the build values.

``INFO-SHADOW-MIS-RB`` logs the CTRL_SHADOWED read after the mismatched AES pair, with
A, B, the reset value and the drawn field; ``INFO-SHADOW-RECOV-STATUS`` logs STATUS,
ALERT_RECOV_CTRL_UPDATE_ERR and ALERT_FATAL_FAULT after the recovery pair R, R and
again after the recovery block: no text states the value held after a mismatched
pair, or that the rewrite clears the update error (``aes.hjson`` CTRL_SHADOWED,
STATUS).

``INFO-SHADOW-GCM`` logs ``STATUS.IDLE`` after the mismatched GCM pair, and the
reserved bits of CTRL_GCM_SHADOWED after the equal pair: no text states either
value. Every KMAC result
(``CFG_SHADOWED`` and ``ENTROPY_REFRESH_THRESHOLD_SHADOWED``) is logged as
``INFO-SHADOW-KMAC`` and not graded: no KMAC text defines the update-error write
sequence of those registers; one equal CFG_SHADOWED pair with a read between
the writes is logged as ``INFO-SHADOW-KMAC-RDGAP`` for the same reason; the
ALERT_TEST write of each block is the timing reference ``INFO-ALERT-REF``.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge
from env.sep_aes_golden import aes_encrypt_words
from env.sep_bit_watch import BitWatchTimeout, SepBitWatch
from env.sep_chk_log import SepChkLog
from env.sep_crypto_kat_rows import AES_KEY_ROWS, SP800_38A_PT_BLOCK1
from env.sep_fcov_gate import (
    AES_SHADOW_PASS_ALERT,
    AES_SHADOW_PASS_AUX_MATCHED,
    AES_SHADOW_PASS_AUX_MISMATCHED,
    AES_SHADOW_PASS_AUX_REGWEN,
    AES_SHADOW_PASS_GCM_MATCHED,
    AES_SHADOW_PASS_GCM_MISMATCHED,
    AES_SHADOW_PASS_RECOVERY,
    AES_SHADOW_PASS_RESET_RESTORE,
    AES_SHADOW_PASS_SP_MATCHED,
    AES_SHADOW_PASS_SP_MISMATCHED,
    close_graded_window,
    open_graded_window,
    set_aes_shadow_pass,
    set_alert_rise_bound,
)
from env.sep_kmac_golden import kmac_family_words
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import ot_rdl_named_codes
from env.sep_trial_wait import TrialTimeout, wait_until
from sep_base_test import sep_base_test
from sep_monitor_life import MonitorLife
from sep_reg_meta import AES, KMAC, RegBlock, sep_addr_define
from seq_lib.sep_aes_seq import (
    AES_CTRL_SHADOWED,
    AES_DATA_IN,
    AES_DATA_OUT,
    AES_KEY_LEN_256,
    AES_KEYLEN_CTRL,
    AES_MODE_CTRL,
    AES_MODE_ECB,
    AES_OP_DEC,
    AES_OP_ENC,
    AES_PRS_RATE_PER_64,
    AES_STATUS,
    AES_TRIGGER,
    AES_TRIGGER_DATA_OUT_CLEAR,
    SepAes,
    aes_hjson_enum,
    build_aes_ctrl,
)
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_kmac_seq import (
    KMAC_CFG_SHADOWED,
    KMAC_MODE,
    KMAC_STATUS,
    KMAC_STATUS_IDLE,
    KMAC_STRENGTH,
    SepKmac,
    SepKmacCfg,
    build_kmac_cfg,
)

TEST = "sep_crypto_shadow_update_err_rand_test"

# Published 256-bit test constants (env/sep_crypto_kat_rows.py). The seed picks a row,
# never the bytes.
KEY_ROWS = AES_KEY_ROWS[256]
AES_PT = SP800_38A_PT_BLOCK1

VEC_ALERT_BIT = 32  # source 33, Crypto alert (hw/sys/sep/doc/interrupts.adoc)
# clk_i edges the aes_shadow_pass bits stay high: the edge that registers the
# write plus one on which the sampler sees the rise.
PASS_HOLD_CYCLES = 2


def _alert_test_bits(block: str) -> int:
    """Number of ALERT_TEST bits of ``block`` in the generated register map (one
    bit per alert, from bit 0)."""
    return bin(RegBlock(block).mask("ALERT_TEST")).count("1")


# Receiver index range of each block (hw/sys/sep/doc/crypto.adoc, alert routing table),
# the ALERT_TEST register of each block and its bit count.
BLOCKS = {
    "hmac": ((0,), "SEP_TOP_HMAC_ALERT_TEST_BASE_ADDR", _alert_test_bits("HMAC")),
    "otbn": ((1, 2), "SEP_TOP_OTBN_ALERT_TEST_BASE_ADDR", _alert_test_bits("OTBN")),
    "aes": ((3, 4), "SEP_TOP_AES_ALERT_TEST_BASE_ADDR", _alert_test_bits("AES")),
    "kmac": ((5, 6), "SEP_TOP_KMAC_ALERT_TEST_BASE_ADDR", _alert_test_bits("KMAC")),
    "csrng": ((7, 8), "SEP_TOP_CSRNG_ALERT_TEST_BASE_ADDR", _alert_test_bits("CSRNG")),
    "edn": ((9, 10), "SEP_TOP_EDN_ALERT_TEST_BASE_ADDR", _alert_test_bits("EDN")),
}

AES_ST_IDLE = AES.field_mask("STATUS", "idle")
AES_ST_OV = AES.field_mask("STATUS", "output_valid")
AES_ST_ERR = AES.field_mask("STATUS", "alert_recov_ctrl_update_err")
AES_ST_FATAL = AES.field_mask("STATUS", "alert_fatal_fault")
AES_CTRL_MASK = AES.mask32("CTRL_SHADOWED")
AES_CTRL_RESET = AES.reset32("CTRL_SHADOWED")
AES_AUX = AES.addr("CTRL_AUX_SHADOWED")
AES_AUX_MASK = AES.mask32("CTRL_AUX_SHADOWED")
AES_AUX_KTFR = AES.field_mask("CTRL_AUX_SHADOWED", "key_touch_forces_reseed")
AES_AUX_RESET = AES.reset32("CTRL_AUX_SHADOWED")
AES_REGWEN = AES.addr("CTRL_AUX_REGWEN")
AES_REGWEN_MASK = AES.field_mask("CTRL_AUX_REGWEN", "ctrl_aux_regwen")
AES_ST_FIELDS = AES.mask32("STATUS")
A_AUX = 0  # KEY_TOUCH_FORCES_RESEED = 0, FORCE_MASKS = 0 (differs from the reset value 0x1)
B_AUX = AES_AUX_KTFR  # KEY_TOUCH_FORCES_RESEED = 1, FORCE_MASKS = 0

# CTRL_SHADOWED.MODE AES_GCM and the CTRL_GCM_SHADOWED.PHASE codes other than
# GCM_INIT: the enum lists of vendor/lowRISC/opentitan/upstream/hw/ip/aes/data/aes.hjson.
# Each code must be one-hot in its RDL field width, so a parse of the wrong field
# fails at import. GCM_INIT: the CTRL_GCM_SHADOWED.PHASE text of
# vendor/lowRISC/opentitan/overlay/regs/aes/regs/aes.rdl.
AES_MODE_GCM = aes_hjson_enum("CTRL_SHADOWED", "MODE")["AES_GCM"]
_GCM_PHASE = aes_hjson_enum("CTRL_GCM_SHADOWED", "PHASE")
GCM_INIT = ot_rdl_named_codes("aes", "CTRL_GCM_SHADOWED")["GCM_INIT"]
# The legal next phases after GCM_INIT (aes.hjson:1053).
GCM_NEXT = tuple(_GCM_PHASE[n] for n in ("GCM_RESTORE", "GCM_AAD", "GCM_TEXT", "GCM_TAG"))
for _reg, _fld, _code in [("CTRL_SHADOWED", "mode", AES_MODE_GCM)] + [
    ("CTRL_GCM_SHADOWED", "phase", c) for c in (GCM_INIT, *GCM_NEXT)
]:
    if _code >= 1 << AES.field_width(_reg, _fld) or bin(_code).count("1") != 1:
        raise ValueError(f"AES {_reg}.{_fld} code 0b{_code:b} is not one-hot")
AES_GCM = AES.addr("CTRL_GCM_SHADOWED")
AES_CTRL_MODE = AES.field_mask("CTRL_SHADOWED", "mode")
AES_CTRL_MODE_LSB = AES.field_lsb("CTRL_SHADOWED", "mode")
GCM_PHASE_LSB = AES.field_lsb("CTRL_GCM_SHADOWED", "phase")
GCM_NVB_LSB = AES.field_lsb("CTRL_GCM_SHADOWED", "num_valid_bytes")
GCM_FIELDS = AES.field_mask("CTRL_GCM_SHADOWED", "phase") | AES.field_mask(
    "CTRL_GCM_SHADOWED", "num_valid_bytes"
)
GCM_RESET = AES.reset32("CTRL_GCM_SHADOWED") & GCM_FIELDS
# NUM_VALID_BYTES of one block: 1 to 16, 0 is invalid (aes.hjson:1108-1111).
GCM_BLOCK_BYTES = 16


def _gcm_word(phase: int, num_valid_bytes: int) -> int:
    return (phase << GCM_PHASE_LSB) | (num_valid_bytes << GCM_NVB_LSB)


GCM_INIT_WORD = _gcm_word(GCM_INIT, GCM_BLOCK_BYTES)

KMAC_ST_ERR = KMAC.field_mask("STATUS", "alert_recov_ctrl_update_err")
KMAC_ST_FATAL = KMAC.field_mask("STATUS", "alert_fatal_fault")
KMAC_THR = KMAC.addr("ENTROPY_REFRESH_THRESHOLD_SHADOWED")
KMAC_ENDIAN = {
    "msg_endianness": KMAC.field_mask("CFG_SHADOWED", "msg_endianness"),
    "state_endianness": KMAC.field_mask("CFG_SHADOWED", "state_endianness"),
}
# R of KMAC: SHA3-256, kmac_en = 0, sideload = 0, entropy_mode = EDN,
# entropy_ready = 1, both endianness bits 0.
KMAC_R = build_kmac_cfg(mode=KMAC_MODE["sha3"], kstrength=KMAC_STRENGTH[256], kmac_en=False)

WAIT_LIMIT = 20_000  # outer limit of a wait with no clean time (logged as bound=)
ALERT_REF_BOUND = 2_000  # outer limit of the ALERT_TEST reference wait (logged)
WINDOW_FACTOR = 4  # 4 x c_err and 4 x c (test parameter)
# First clock after the mark that can show the malformed-alert rise: the leaf drives
# the inject on clock 1 and tb_top forces the pair at the falling edge after it.
ALERT_RISE_CLK_MIN = 2


def _le_words(data: bytes) -> list[int]:
    return [int.from_bytes(data[i : i + 4], "little") for i in range(0, len(data), 4)]


def _aes_word(key_bits: int, mode: str, op: str) -> int:
    return build_aes_ctrl(
        sideload=False,
        operation=AES_OP_ENC if op == "enc" else AES_OP_DEC,
        mode=AES_MODE_CTRL[mode],
        key_len=AES_KEYLEN_CTRL[key_bits],
    )


@dataclass(frozen=True)
class Plan:
    seed: int
    a: int
    b: int
    a_desc: str
    aux_first: int
    kmac_bit: str
    thr: tuple[int, int]
    gaps: dict[str, int]
    kmac_msg: tuple[int, ...]
    key_row: int
    block_order: tuple[str, ...]
    receiver: dict[str, int]
    wire: dict[str, int]
    test_bit: dict[str, int]
    gcm_a: int
    gcm_b: int
    gcm_desc: str
    gcm_gaps: tuple[int, int]
    gcm_iv: tuple[int, ...]

    @property
    def aux_pair(self) -> tuple[int, int]:
        return (self.aux_first, B_AUX if self.aux_first == A_AUX else A_AUX)

    @property
    def key(self) -> list[int]:
        return _le_words(KEY_ROWS[self.key_row][1])

    def describe(self) -> str:
        return (
            f"aes_a=0x{self.a:04x} aes_b=0x{self.b:04x} ({self.a_desc}) "
            f"aux_pair=0x{self.aux_pair[0]:x},0x{self.aux_pair[1]:x} kmac_bit={self.kmac_bit} "
            f"thr=0x{self.thr[0]:03x},0x{self.thr[1]:03x} "
            f"gaps={','.join(f'{k}:{v}' for k, v in self.gaps.items())} "
            f"key_row={KEY_ROWS[self.key_row][0]} "
            f"blocks={','.join(f'{b}/rx{self.receiver[b]}/v{self.wire[b]}/t{self.test_bit[b]}' for b in self.block_order)} "
            f"gcm_a=0x{self.gcm_a:03x} gcm_b=0x{self.gcm_b:03x} ({self.gcm_desc}) "
            f"gcm_gaps={self.gcm_gaps[0]},{self.gcm_gaps[1]}"
        )


GAP_KEYS = ("aes_mis", "aes_eq", "aux_mis", "kmac_mis", "kmac_eq", "thr_mis", "reset_leg")


def draw_plan(seed: int) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access."""
    rng = SepSeededRng(seed)
    sizes, modes, ops = (128, 192, 256), ("ecb", "cbc", "ctr"), ("enc", "dec")
    cell = {"key_len": rng.choice(sizes), "mode": rng.choice(modes), "operation": rng.choice(ops)}
    field = rng.choice(("key_len", "mode", "operation"))
    pool = {"key_len": sizes, "mode": modes, "operation": ops}[field]
    other = dict(cell)
    other[field] = rng.choice([v for v in pool if v != cell[field]])
    a = _aes_word(cell["key_len"], cell["mode"], cell["operation"])
    b = _aes_word(other["key_len"], other["mode"], other["operation"])
    a_desc = f"field={field} a={cell[field]} b={other[field]}"
    aux_first = rng.choice((A_AUX, B_AUX))
    kmac_bit = rng.choice(tuple(KMAC_ENDIAN))
    t1 = rng.getrandbits(10)
    t2 = rng.getrandbits(10)
    while t2 == t1:
        t2 = rng.getrandbits(10)
    gaps = {k: rng.randrange(0, 65) for k in GAP_KEYS}
    kmac_msg = tuple(rng.getrandbits(32) for _ in range(8))
    key_row = rng.randrange(len(KEY_ROWS))
    order = list(BLOCKS)
    rng.shuffle(order)
    receiver = {b: rng.choice(BLOCKS[b][0]) for b in BLOCKS}
    wire = {b: rng.choice((0, 1)) for b in BLOCKS}
    test_bit = {b: rng.randrange(BLOCKS[b][2]) for b in BLOCKS}
    # GCM draws, after every earlier draw.
    g_phase = rng.choice(GCM_NEXT)
    g_nvb = rng.randrange(1, GCM_BLOCK_BYTES + 1)
    g_field = rng.choice(("phase", "num_valid_bytes"))
    if g_field == "phase":
        b_phase, b_nvb = rng.choice([p for p in GCM_NEXT if p != g_phase]), g_nvb
    else:
        b_phase = g_phase
        b_nvb = rng.choice([n for n in range(1, GCM_BLOCK_BYTES + 1) if n != g_nvb])
    gcm_gaps = (rng.randrange(0, 65), rng.randrange(0, 65))
    gcm_iv = tuple(rng.getrandbits(32) for _ in range(3))
    gcm_desc = f"field={g_field} phase={g_phase},{b_phase} nvb={g_nvb},{b_nvb}"
    return Plan(
        seed, a, b, a_desc, aux_first, kmac_bit, (t1, t2), gaps, kmac_msg, key_row,
        tuple(order), receiver, wire, test_bit,
        _gcm_word(g_phase, g_nvb), _gcm_word(b_phase, b_nvb), gcm_desc, gcm_gaps, gcm_iv,
    )  # fmt: skip


def _bitstr(sig) -> str:
    """The per-bit string of a signal, MSB first (cocotb 1.x ``binstr``, 2.x ``str``)."""
    value = sig.value
    bits = getattr(value, "binstr", None)
    return (bits if bits is not None else str(value)).strip()


def _known_int(sig) -> int | None:
    bits = _bitstr(sig)
    return int(bits, 2) if bits and all(c in "01" for c in bits) else None


class _ReadXTap:
    """Watches the read data of 32-bit reads at the graded addresses on ``s_axi``.

    The AXI master converts each R beat to an integer and raises on an X/Z bit,
    which ends the leaf before any check line. The tap samples the bus at the
    falling clock edge, half a clock before the master takes the beat, and calls
    ``on_x(reg, addr, lanes)`` for an accepted beat of a graded read whose
    accessed byte lanes carry X/Z, and ``on_read(reg, addr, lanes)`` for every
    accepted beat of a graded read. ARs pair with R beats by ID, in order.
    """

    def __init__(
        self, dut, graded: dict[int, str], on_x=None, on_read=None, name: str = "READ-X-TAP"
    ) -> None:
        names = ("arvalid", "arready", "araddr", "arid", "rvalid", "rready", "rdata", "rid")
        self.sig = {n: getattr(dut, f"s_axi_{n}") for n in names}
        self.graded = graded
        self.on_x = on_x
        self.on_read = on_read
        self.clk = 0
        self.beats = 0
        self.unknown = 0
        self._pending: dict[int, list[int | None]] = {}
        self.life = MonitorLife(f"{name} s_axi", lambda: self.clk)

    def start(self) -> "_ReadXTap":
        self.life.start(self._run())
        return self

    async def stop(self) -> None:
        await self.life.stop()

    async def _run(self) -> None:
        sig = self.sig
        clk = cocotb.top.clk_i
        while True:
            await FallingEdge(clk)
            self.clk += 1
            if _known_int(sig["arvalid"]) == 1 and _known_int(sig["arready"]) == 1:
                rid = _known_int(sig["arid"])
                self._pending.setdefault(rid, []).append(_known_int(sig["araddr"]))
            if _known_int(sig["rvalid"]) == 1 and _known_int(sig["rready"]) == 1:
                queue = self._pending.get(_known_int(sig["rid"]))
                if not queue:
                    continue
                addr = queue.pop(0)
                if addr not in self.graded:
                    continue
                self.beats += 1
                bits = _bitstr(sig["rdata"])
                lo = (addr % max(1, len(bits) // 8)) * 8
                lanes = bits[len(bits) - lo - 32 : len(bits) - lo]
                if any(c not in "01" for c in lanes):
                    self.unknown += 1
                    if self.on_x is not None:
                        self.on_x(self.graded[addr], addr, lanes)
                if self.on_read is not None:
                    self.on_read(self.graded[addr], addr, lanes)


@pyuvm.test()
class sep_crypto_shadow_update_err_rand_test(sep_base_test):
    """Shadow update errors, AUX lock and reset, and malformed alert pairs reach bit 32."""

    _aux_wr_okay = 0

    required_evidence = (
        "CHK-SHADOW-ERR",
        "CHK-SHADOW-CTRL",
        "CHK-SHADOW-RESTART",
        "CHK-GCM-SHADOW-ERR",
        "CHK-GCM-SHADOW-WRITE",
        "CHK-GCM-SHADOW-STATUS",
        "CHK-SHADOW-FATAL-QUIET",
        "CHK-AUX-SHADOW-ERR",
        "CHK-AUX-SHADOW-STATUS",
        "CHK-AUX-SHADOW-WRITE",
        "CHK-AUX-REGWEN",
        "CHK-AUX-RESET",
        "CHK-ALERT-MALFORMED",
    )

    async def run_scenario(self) -> None:
        dut = cocotb.top
        await self.bring_up_no_cpu(park=("otbn", "hmac", "kmac", "abr"))
        await self.bring_up_entropy(strict=True, score_km=False)
        self.start_fifo_drain()
        assert await self.wait_genbits(), "CSRNG CTR_DRBG never produced genbits"
        await self.swrst.release("kmac")
        self.logger.info("INFO-BASELINE sw_reset_n=0x%02x", self.swrst.value)

        seed = self.random_seed()
        plan = draw_plan(seed)
        self.logger.info("INFO-PLAN seed=%d %s", seed, plan.describe())
        self.plan = plan
        self.chk = SepChkLog(self, TEST, seed)
        sec = self.rd(dut.aes_sec_params_o)
        self.chk.info("AES-SEC-PARAMS", sec_masking=sec & 1, sec_allow_forcing_masks=(sec >> 1) & 1)
        self.aes = SepAes(self)
        self.kmac = SepKmac(self)
        self.bus = SepAxiRegDriver(self)
        self.vec = SepBitWatch(
            dut.sep_internal_interrupts_probe_o, {"alert": VEC_ALERT_BIT}, name="vec32"
        ).start()
        # Owner window state and the STATUS reads graded by CHK-SHADOW-FATAL-QUIET.
        self._win = False
        self._fq_leg = "none"
        self._fq_reads: dict[str, int] = {}
        self._fq_bad = 0
        self._fq_first_bad = "none"
        fq_tap = _ReadXTap(
            dut, {AES_STATUS: "STATUS"}, on_read=self._on_status_read, name="FATAL-QUIET-TAP"
        ).start()

        c_err = await self._aes_pass()
        await self._kmac_pass(c_err)
        await self._aux_lock_leg()
        await self._aes_reset_leg()
        await self._malformed_leg()
        self._close()
        await fq_tap.stop()
        self._fatal_quiet_verdict()

        await self.stop_fifo_drain()
        assert self.drbg_sb.report()
        self.chk.finish()

    # --- helpers --------------------------------------------------------------------
    def _open(self) -> bool:
        """Open the owner window, unless a check or control of this run already failed."""
        if self.chk.failures or self._fq_bad:
            self.logger.info("FCOV-GATE stays closed: the run has a graded failure")
            return False
        self._win = True
        return open_graded_window(TEST, self.logger)

    def _close(self) -> None:
        self._win = False
        close_graded_window(self.logger)

    def _grade(self, name: str, cond: bool, **fields) -> bool:
        """One graded check. A FAIL closes the owner window before it is recorded."""
        if not cond:
            self._close()
        return self.chk.ok(name, cond, **fields)

    def _control(self, name: str, cond: bool, **fields) -> bool:
        """One control. A missing control closes the owner window before it is recorded."""
        if not cond:
            self._close()
        return self.chk.ctrl(name, cond, **fields)

    async def _passed(self, *bits: int) -> None:
        """Write the ``aes_shadow_pass`` bits of the cells a check just graded.

        Called only after that check (and its controls) passed, while the owner
        window is open: the held cells sample on the rise, then the label returns
        to 0 before the window closes (never in the cycle of the rise).
        """
        if not self._win:
            return
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        set_aes_shadow_pass(sum(1 << b for b in bits), self.logger)
        await ClockCycles(clk, PASS_HOLD_CYCLES)
        set_aes_shadow_pass(0, self.logger)
        await RisingEdge(clk)

    def _on_status_read(self, reg: str, addr: int, lanes: str) -> None:
        """CHK-SHADOW-FATAL-QUIET at the bus: one accepted AES STATUS beat.

        Inside the owner window, a known read with the update error must show
        ALERT_FATAL_FAULT 0. The first read that does not closes the window at
        once, before any later read can be sampled.
        """
        if not self._win or any(c not in "01" for c in lanes):
            return
        value = int(lanes, 2)
        if not value & AES_ST_ERR:
            return
        self._fq_reads[self._fq_leg] = self._fq_reads.get(self._fq_leg, 0) + 1
        if value & AES_ST_FATAL:
            self._fq_bad += 1
            if self._fq_bad == 1:
                self._fq_first_bad = f"{self._fq_leg}:0x{value:08x}"
            self._close()

    def _fatal_quiet_verdict(self) -> None:
        reads = self._fq_reads
        legs = {
            "ctrl_leg_err_reads": reads.get("ctrl", 0),
            "reset_leg_err_reads": reads.get("reset", 0),
        }
        probe = all(n >= 1 for n in legs.values())
        total = sum(reads.values())
        self._control("SHADOW-FATAL-QUIET", probe, err_reads=total, **legs)
        self._grade(
            "SHADOW-FATAL-QUIET",
            self._fq_bad == 0 and probe,
            err_reads=total,
            fatal_reads=self._fq_bad,
            first_fatal=self._fq_first_bad,
            per_leg=",".join(f"{k}:{v}" for k, v in sorted(reads.items())) or "none",
            **legs,
        )

    async def _pulse(self, eng: str) -> None:
        """Reset bit 0 then 1 and the gated-reset probe; a timeout raises."""
        dut = cocotb.top
        probe = getattr(dut, f"{eng}_gated_rst_n_probe_o")
        await self.swrst.park(eng)
        for _ in range(WAIT_LIMIT):
            if self.rd(probe) == 0:
                break
            await RisingEdge(dut.clk_i)
        else:
            raise AssertionError(f"{eng} gated reset never asserted after SW_RESET_N park")
        await self.swrst.release(eng)
        for _ in range(WAIT_LIMIT):
            if self.rd(probe) == 1:
                return
            await RisingEdge(dut.clk_i)
        raise AssertionError(f"{eng} gated reset never released")

    async def _poll(self, drv, addr: int, mask: int, want: int, bound: int, what: str) -> int:
        samples = await wait_until(
            lambda: drv._rd(addr), lambda: self.vec.clk, mask, want, bound, what
        )
        return samples[-1][1]

    async def _pair(self, drv, addr: int, first: int, second: int, gap: int):
        """Two writes with ``gap`` clocks between, no read between. Returns the two marks."""
        m1 = self.vec.mark()
        await drv._wr(addr, first)
        if gap:
            await ClockCycles(cocotb.top.clk_i, gap)
        m2 = self.vec.mark()
        await drv._wr(addr, second)
        return m1, m2

    async def _until(self, mark, clocks: int) -> None:
        """Wait until ``clocks`` clocks after ``mark`` have been sampled."""
        while self.vec.clk < mark.clk + clocks:
            await RisingEdge(cocotb.top.clk_i)

    def _first_rise(self, mark) -> int | None:
        rises = self.vec.rise_clks_since(mark, "alert")
        return rises[0] - mark.clk if rises else None

    async def _aes_idle(self, what: str) -> None:
        await self._poll(self.aes, AES_STATUS, AES_ST_IDLE, AES_ST_IDLE, WAIT_LIMIT, what)

    async def _aes_reset(self) -> None:
        await self._pulse("aes")
        await self._aes_idle("aes_idle_after_reset")

    async def _mismatch_readback(self) -> int:
        """INFO-SHADOW-MIS-RB: CTRL_SHADOWED after the mismatched pair (A then B).

        aes.hjson CTRL_SHADOWED states the alert and that a read clears the phase
        tracking, not which value the register holds after a mismatched pair.
        Returns the read.
        """
        plan = self.plan
        rb = await self.aes._rd(AES_CTRL_SHADOWED)
        self.chk.info(
            "SHADOW-MIS-RB",
            raw=f"0x{rb:08x}",
            readback=f"0x{rb & AES_CTRL_MASK:x}",
            a=f"0x{plan.a & AES_CTRL_MASK:x}",
            b=f"0x{plan.b & AES_CTRL_MASK:x}",
            reset=f"0x{AES_CTRL_RESET & AES_CTRL_MASK:x}",
            field=plan.a_desc.split()[0].removeprefix("field="),
        )
        return rb

    async def _recovery_status(self, point: str) -> None:
        """INFO-SHADOW-RECOV-STATUS: STATUS during the recovery that follows a mismatch.

        aes.hjson STATUS.ALERT_RECOV_CTRL_UPDATE_ERR says the unit "needs to be
        restarted by re-writing" the register, not whether that rewrite clears the bit.
        """
        st = await self.aes._rd(AES_STATUS)
        self.chk.info(
            "SHADOW-RECOV-STATUS",
            point=point,
            status=f"0x{st:08x}",
            alert_recov_ctrl_update_err=int(bool(st & AES_ST_ERR)),
            alert_fatal_fault=int(bool(st & AES_ST_FATAL)),
        )

    # --- AES pass -------------------------------------------------------------------
    async def _aes_pass(self) -> int:
        plan = self.plan
        await self._aes_reset()
        self._fq_leg = "ctrl"
        self._open()
        status_err = 0
        fatal = -1
        c_err: int | None = None
        reason = ""
        m1 = None
        held = -1
        try:
            m1, m2 = await self._pair(
                self.aes, AES_CTRL_SHADOWED, plan.a, plan.b, plan.gaps["aes_mis"]
            )
            await self._poll(self.aes, AES_STATUS, AES_ST_ERR, AES_ST_ERR, WAIT_LIMIT, "update_err")
            status_err = 1
            try:
                rise = await self.vec.wait_rise(m2, WAIT_LIMIT, "alert")
                c_err = max(1, rise - m2.clk)
            except BitWatchTimeout:
                reason = f"no_alert_rise bound={WAIT_LIMIT}"
            fatal = int(bool(await self.aes._rd(AES_STATUS) & AES_ST_FATAL))
            held = await self._mismatch_readback()
        except TrialTimeout as exc:
            reason = f"timeout:{exc.what} bound={exc.bound}"
        cycles = self.vec.high_clocks_since(m1, "alert") if m1 is not None else 0
        fields = {
            "reg": "aes_ctrl",
            "a": f"0x{plan.a:x}",
            "b": f"0x{plan.b:x}",
            "status_err": status_err,
            "alert_cycles": cycles,
            "fatal": fatal,
            "c_err": c_err,
        }
        if reason:
            fields["reason"] = reason
        if self._grade(
            "SHADOW-ERR", not reason and status_err == 1 and cycles > 0 and fatal == 0, **fields
        ):
            await self._passed(AES_SHADOW_PASS_SP_MISMATCHED)

        # Recovery: R written twice, then one block.
        key = plan.key
        golden = aes_encrypt_words("ecb", key, _le_words(AES_PT))
        # R differs from the value held before the pair, so a pair that does not land
        # fails CTRL-SHADOW-RECOV-RB. R uses PRNG_RESEED_RATE PER_8K, or PER_64 when the
        # held value equals that word; both are legal values, and the field sets the
        # reseed rate of the masking PRNG only (aes.hjson:768-799), so the golden block
        # does not change with it.
        r_cfg = dict(
            sideload=False, operation=AES_OP_ENC, mode=AES_MODE_ECB, key_len=AES_KEY_LEN_256
        )
        r = build_aes_ctrl(**r_cfg)
        if (held ^ r) & AES_CTRL_MASK == 0:
            r = build_aes_ctrl(**r_cfg, reseed_rate=AES_PRS_RATE_PER_64)
        ct = None
        reason = ""
        rr = -1
        try:
            await self.aes._wr(AES_CTRL_SHADOWED, r)
            await self.aes._wr(AES_CTRL_SHADOWED, r)
            rr = await self.aes._rd(AES_CTRL_SHADOWED)
            await self._recovery_status("after_ctrl_rewrite")
            await self.aes.write_key(key)
            await self._aes_idle("idle_after_key")
            await self.aes._wr(AES_TRIGGER, AES_TRIGGER_DATA_OUT_CLEAR)
            await self._aes_idle("idle_after_clear")
            for i, w in enumerate(_le_words(AES_PT)):
                await self.aes._wr(AES_DATA_IN[i], w)
            await self._poll(self.aes, AES_STATUS, AES_ST_OV, AES_ST_OV, WAIT_LIMIT, "output_valid")
            ct = [await self.aes._rd(AES_DATA_OUT[i]) for i in range(4)]
            await self._recovery_status("after_block")
        except TrialTimeout as exc:
            reason = f"timeout:{exc.what} bound={exc.bound}"
        # Two equal writes change the content of CTRL_SHADOWED while the unit is idle
        # (aes.hjson:631-633); the mismatch read before the pair clears the phase
        # tracking (:635), so the first R is the first write of the pair.
        rr_ok = self._control(
            "SHADOW-RECOV-RB",
            rr >= 0 and (rr & AES_CTRL_MASK) == (r & AES_CTRL_MASK),
            readback=f"0x{rr & AES_CTRL_MASK:x}" if rr >= 0 else "none",
            written=f"0x{r & AES_CTRL_MASK:x}",
            held_before=f"0x{held & AES_CTRL_MASK:x}" if held >= 0 else "none",
        )
        fields = {"reg": "aes_ctrl", "op==golden": int(ct == golden)}
        if reason:
            fields["reason"] = reason
        if self._grade("SHADOW-RESTART", ct == golden, **fields) and rr_ok:
            await self._passed(AES_SHADOW_PASS_RECOVERY)
        self._close()

        # Equal pair (A, A).
        await self._aes_reset()
        self._open()
        base = c_err or 1
        window = WINDOW_FACTOR * base
        cycles = -1
        rb = -1
        status_err = -1
        try:
            m1, m2 = await self._pair(
                self.aes, AES_CTRL_SHADOWED, plan.a, plan.a, plan.gaps["aes_eq"]
            )
            await self._until(m2, window)
            cycles = self.vec.high_clocks_since(m1, "alert")
            st = await self.aes._rd(AES_STATUS)
            status_err = int(bool(st & AES_ST_ERR))
            rb = await self.aes._rd(AES_CTRL_SHADOWED)
        except TrialTimeout:
            cycles = -1
        ctrl_ok = self._control("SHADOW-CTRL", c_err is not None and c_err > 0, ctrl_c_err=c_err)
        rb_ok = rb >= 0 and (rb & AES_CTRL_MASK) == (plan.a & AES_CTRL_MASK)
        # An equal pair after an AES reset is no update error, so the status bit
        # keeps its reset value 0 (aes.hjson ALERT_RECOV_CTRL_UPDATE_ERR resval 0).
        eq_ok = self._grade(
            "SHADOW-CTRL",
            cycles == 0 and rb_ok and status_err == 0,
            reg="aes_ctrl",
            a=f"0x{plan.a:x}",
            alert_cycles=cycles,
            status_err=status_err,
            readback=f"0x{rb & AES_CTRL_MASK:x}" if rb >= 0 else "none",
            rsvd=f"0x{rb & ~AES_CTRL_MASK & 0xFFFF_FFFF:x}" if rb >= 0 else "none",
            window_clk=window,
            ctrl_c_err=c_err,
        )
        if ctrl_ok and eq_ok:
            await self._passed(AES_SHADOW_PASS_SP_MATCHED)
        self._close()

        # AUX pairs: the equal pair first (its no-alert result is the control of the
        # mismatched pair), then the mismatched pair. Each pair is graded inside its
        # own window. The equal pair writes A_AUX, which differs from the reset
        # value, so a pair that does not land reads the reset value; that read runs
        # with the window closed.
        aux1, aux2 = plan.aux_pair
        await self._aes_reset()
        self._fq_leg = "aux"
        aux_pre = await self.aes._rd(AES_AUX) & AES_AUX_MASK
        reset_aux = AES_AUX_RESET & AES_AUX_MASK
        pre_ok = self._control(
            "AUX-SHADOW-PRE",
            aux_pre == reset_aux and reset_aux != A_AUX,
            ctrl_aux_pre=f"0x{aux_pre:x}",
            reset=f"0x{reset_aux:x}",
        )
        self._open()
        m1, m2 = await self._pair(self.aes, AES_AUX, A_AUX, A_AUX, 0)
        await self._until(m2, window)
        eq_cycles = self.vec.high_clocks_since(m1, "alert")
        st = await self.aes._rd(AES_STATUS)
        aux_rb = await self.aes._rd(AES_AUX) & AES_AUX_MASK
        aux_status_err = int(bool(st & AES_ST_ERR))
        eq_ok = self._control("AUX-SHADOW-EQ", eq_cycles == 0, ctrl_eq_alert_cycles=eq_cycles)
        if self._grade(
            "AUX-SHADOW-WRITE",
            aux_rb == A_AUX and aux_status_err == 0,
            reg="aes_aux",
            value=f"0x{A_AUX:x}",
            readback=f"0x{aux_rb:x}",
            status_err=aux_status_err,
            ctrl_aux_pre=f"0x{aux_pre:x}",
            ctrl_eq_alert_cycles=eq_cycles,
        ) and (pre_ok and eq_ok):
            await self._passed(AES_SHADOW_PASS_AUX_MATCHED)
        self._close()
        await self._aes_reset()
        aux_pre_err = int(bool(await self.aes._rd(AES_STATUS) & AES_ST_ERR))
        self._open()
        m1, m2 = await self._pair(self.aes, AES_AUX, aux1, aux2, plan.gaps["aux_mis"])
        await self._until(m2, window)
        rises = self.vec.rise_clks_since(m1, "alert")
        aux_early = sum(1 for r in rises if r <= m2.clk)
        aux_rise = next((r - m2.clk for r in rises if r > m2.clk), None)
        mis_cycles = self.vec.high_clocks_since(m1, "alert")
        st = await self.aes._rd(AES_STATUS)
        aux_err = int(bool(st & AES_ST_ERR))
        aux_status_ok = self._grade(
            "AUX-SHADOW-STATUS",
            aux_pre_err == 0 and aux_err == 1,
            reg="aes_aux",
            first=f"0x{aux1:x}",
            second=f"0x{aux2:x}",
            status_err_pre=aux_pre_err,
            status_err=aux_err,
            expected_status_err=1,
            status=f"0x{st:08x}",
        )
        if (
            self._grade(
                "AUX-SHADOW-ERR",
                aux_early == 0 and aux_rise is not None and aux_rise <= window,
                reg="aes_aux",
                first=f"0x{aux1:x}",
                second=f"0x{aux2:x}",
                early_rises=aux_early,
                rise_clk=aux_rise,
                alert_cycles=mis_cycles,
                window_clk=window,
                ctrl_eq_alert_cycles=eq_cycles,
            )
            and eq_ok
            and aux_status_ok
        ):
            await self._passed(AES_SHADOW_PASS_AUX_MISMATCHED)
        self._close()
        await self._gcm_legs(base)
        return base

    # --- AES GCM pairs -------------------------------------------------------------------
    async def _gcm_legs(self, base: int) -> None:
        """The mismatched GCM pair, then the equal pair, each in its own window.

        ``x_shadow_pair_gcm`` holds each pair at its DUT event (the bit 32 rise,
        or the readback) and samples it only when the leaf writes its
        ``aes_shadow_pass`` bit after the check of that pair passed.
        """
        self._fq_leg = "gcm"
        await self._gcm_mismatched(base)
        await self._gcm_matched(base)

    async def _gcm_init(self, pair: str) -> tuple[int, bool]:
        """AES reset, then GCM_INIT with a key and an IV.

        Returns a CTRL_GCM_SHADOWED read and the result of ``CTRL-GCM-INIT``: a
        CTRL_SHADOWED read whose MODE field is AES_GCM, so a lost mode write is
        visible.

        GCM mode, GCM_INIT, the key and the IV (IV_3 = 0) start the two
        encryptions of GCM_INIT; once the unit is idle again, GCM_RESTORE,
        GCM_AAD, GCM_TEXT and GCM_TAG are legal next phases (aes.hjson:1049-1053,
        programmers_guide.md:151-159). The read clears the phase tracking of the
        register (aes.hjson:1025), so the next write is the first of a pair. Runs
        with the owner window closed.
        """
        await self._aes_reset()
        ctrl = build_aes_ctrl(
            sideload=False, operation=AES_OP_ENC, mode=AES_MODE_GCM, key_len=AES_KEY_LEN_256
        )
        for addr, value in ((AES_CTRL_SHADOWED, ctrl), (AES_GCM, GCM_INIT_WORD)):
            await self.aes._wr(addr, value)
            await self.aes._wr(addr, value)
        await self.aes.write_key(self.plan.key)
        await self._aes_idle("gcm_idle_after_key")
        await self.aes.write_iv([*self.plan.gcm_iv, 0])
        await self._aes_idle("gcm_idle_after_iv")
        ctrl_rb = await self.aes._rd(AES_CTRL_SHADOWED)
        mode = (ctrl_rb & AES_CTRL_MODE) >> AES_CTRL_MODE_LSB
        mode_ok = self._control(
            "GCM-INIT",
            mode == AES_MODE_GCM,
            pair=pair,
            mode=f"0b{mode:b}",
            exp_mode=f"0b{AES_MODE_GCM:b}",
        )
        return await self.aes._rd(AES_GCM), mode_ok

    async def _gcm_mismatched(self, base: int) -> None:
        plan = self.plan
        window = WINDOW_FACTOR * base
        reason = ""
        early = cycles = fatal = status_err = pre_err = idle = -1
        rise_clk = None
        mode_ok = False
        try:
            _, mode_ok = await self._gcm_init("mismatched")
            pre_err = int(bool(await self.aes._rd(AES_STATUS) & AES_ST_ERR))
            self._open()
            m1, m2 = await self._pair(self.aes, AES_GCM, plan.gcm_a, plan.gcm_b, plan.gcm_gaps[0])
            await self._until(m2, window)
            rises = self.vec.rise_clks_since(m1, "alert")
            early = sum(1 for r in rises if r <= m2.clk)
            rise_clk = next((r - m2.clk for r in rises if r > m2.clk), None)
            cycles = self.vec.high_clocks_since(m1, "alert")
            st = await self.aes._rd(AES_STATUS)
            fatal = int(bool(st & AES_ST_FATAL))
            status_err = int(bool(st & AES_ST_ERR))
            idle = int(bool(st & AES_ST_IDLE))
        except TrialTimeout as exc:
            reason = f"timeout:{exc.what} bound={exc.bound}"
        self.chk.info("SHADOW-GCM", pair="mismatched", idle=idle)
        status_ok = self._grade(
            "GCM-SHADOW-STATUS",
            not reason and pre_err == 0 and status_err == 1,
            reg="aes_gcm",
            a=f"0x{plan.gcm_a:x}",
            b=f"0x{plan.gcm_b:x}",
            status_err_pre=pre_err,
            status_err=status_err,
            expected_status_err=1,
            **({"reason": reason} if reason else {}),
        )
        fields = {
            "reg": "aes_gcm",
            "a": f"0x{plan.gcm_a:x}",
            "b": f"0x{plan.gcm_b:x}",
            "draw": plan.gcm_desc,
            "early_rises": early,
            "rise_clk": rise_clk,
            "alert_cycles": cycles,
            "window_clk": window,
            "fatal": fatal,
            "c_err": base,
        }
        if reason:
            fields["reason"] = reason
        ok = not reason and early == 0 and rise_clk is not None and rise_clk <= window
        if self._grade("GCM-SHADOW-ERR", ok and mode_ok and fatal == 0, **fields) and status_ok:
            await self._passed(AES_SHADOW_PASS_GCM_MISMATCHED)
        self._close()

    async def _gcm_matched(self, base: int) -> None:
        plan = self.plan
        window = WINDOW_FACTOR * base
        a = plan.gcm_a & GCM_FIELDS
        reason = ""
        pre = rb = cycles = status_err = -1
        mode_ok = False
        try:
            pre, mode_ok = await self._gcm_init("equal")
        except TrialTimeout as exc:
            reason = f"timeout:{exc.what} bound={exc.bound}"
        pre_f = pre & GCM_FIELDS if pre >= 0 else -1
        ctrl_pre = f"0x{pre_f:x}" if pre >= 0 else "none"
        # The pair writes A_GCM, which differs from the value before it, so a pair
        # that does not land reads that value.
        if not self._control(
            "GCM-SHADOW-PRE",
            not reason and mode_ok and pre_f == GCM_RESET and GCM_RESET != a,
            ctrl_pre=ctrl_pre,
            reset=f"0x{GCM_RESET:x}",
            a=f"0x{a:x}",
        ):
            self._grade(
                "GCM-SHADOW-WRITE", False, reg="aes_gcm", ctrl_pre=ctrl_pre, reason=reason or "pre"
            )
            return
        self._open()
        try:
            m1, m2 = await self._pair(self.aes, AES_GCM, plan.gcm_a, plan.gcm_a, plan.gcm_gaps[1])
            await self._until(m2, window)
            cycles = self.vec.high_clocks_since(m1, "alert")
            rb = await self.aes._rd(AES_GCM)
            st = await self.aes._rd(AES_STATUS)
            status_err = int(bool(st & AES_ST_ERR))
            self.chk.info("SHADOW-GCM", pair="equal", rsvd=f"0x{rb & ~GCM_FIELDS & 0xFFFF_FFFF:x}")
        except TrialTimeout as exc:
            reason = f"timeout:{exc.what} bound={exc.bound}"
        fields = {
            "reg": "aes_gcm",
            "a": f"0x{a:x}",
            "alert_cycles": cycles,
            "readback": f"0x{rb & GCM_FIELDS:x}" if rb >= 0 else "none",
            "status_err": status_err,
            "window_clk": window,
            "ctrl_pre": ctrl_pre,
            "ctrl_c_err": base,
        }
        if reason:
            fields["reason"] = reason
        if self._grade(
            "GCM-SHADOW-WRITE",
            not reason and cycles == 0 and rb >= 0 and (rb & GCM_FIELDS) == a and status_err == 0,
            **fields,
        ):
            await self._passed(AES_SHADOW_PASS_GCM_MATCHED)
        self._close()

    # --- KMAC pass (logged only) ------------------------------------------------------
    async def _kmac_idle(self) -> None:
        await self._poll(
            self.kmac, KMAC_STATUS, KMAC_STATUS_IDLE, KMAC_STATUS_IDLE, WAIT_LIMIT, "sha3_idle"
        )

    async def _kmac_pair_obs(
        self, reg: str, addr: int, first: int, second: int, gap: int, c_err: int
    ) -> None:
        pair = "equal" if first == second else "mismatched"
        try:
            await self._pulse("kmac")
            await self._kmac_idle()
            m1, m2 = await self._pair(self.kmac, addr, first, second, gap)
            await self._until(m2, WINDOW_FACTOR * c_err)
            st = await self.kmac._rd(KMAC_STATUS)
            rb = await self.kmac._rd(addr) if pair == "equal" else None
            self.chk.info(
                "SHADOW-KMAC",
                reg=reg,
                pair=pair,
                status_err=int(bool(st & KMAC_ST_ERR)),
                fatal=int(bool(st & KMAC_ST_FATAL)),
                alert_cycles=self.vec.high_clocks_since(m1, "alert"),
                c_err=self._first_rise(m2),
                readback="na" if rb is None else f"0x{rb:x}",
            )
        except TrialTimeout as exc:
            self.chk.info(
                "SHADOW-KMAC", reg=reg, pair=pair, reason=f"timeout:{exc.what}", bound=exc.bound
            )

    async def _kmac_pass(self, c_err: int) -> None:
        plan = self.plan
        a = KMAC_R
        b = KMAC_R | KMAC_ENDIAN[plan.kmac_bit]
        await self._kmac_pair_obs("kmac_cfg", KMAC_CFG_SHADOWED, a, b, plan.gaps["kmac_mis"], c_err)
        # Recovery: R twice (written by the driver) and one SHA3-256 hash.
        cfg = SepKmacCfg(mode="sha3", sec=256, msg_words=list(plan.kmac_msg), outlen_bytes=32)
        assert cfg.cfg_word() == KMAC_R, "the KMAC recovery word is not R"
        try:
            digest = await self.kmac.run_family(cfg, tag="shadow-recovery")
            self.chk.info(
                "SHADOW-KMAC",
                reg="kmac_cfg",
                step="recovery",
                **{"digest==golden": int(digest == kmac_family_words(**cfg.golden_kwargs()))},
            )
        except AssertionError as exc:
            # Only a bounded wait of the helper ends here. A helper check of the
            # DUT (the kmac_done write-one clear) is not caught and fails the leaf.
            if "timeout" not in str(exc):
                raise
            self.chk.info("SHADOW-KMAC", reg="kmac_cfg", step="recovery", reason=str(exc)[:80])
        await self._kmac_pair_obs("kmac_cfg", KMAC_CFG_SHADOWED, a, a, plan.gaps["kmac_eq"], c_err)
        t1, t2 = plan.thr
        await self._kmac_pair_obs("kmac_thr", KMAC_THR, t1, t2, plan.gaps["thr_mis"], c_err)
        await self._kmac_pair_obs("kmac_thr", KMAC_THR, t1, t1, 0, c_err)
        await self._kmac_rdgap_obs(a, c_err)

    async def _kmac_rdgap_obs(self, value: int, c_err: int) -> None:
        """One equal CFG_SHADOWED pair with a CFG_SHADOWED read between the writes.

        No text states whether a read between the two writes of a shadowed pair
        restarts the pair, so the stored value and the error bit are logged as
        INFO-SHADOW-KMAC-RDGAP.
        """
        try:
            await self._pulse("kmac")
            await self._kmac_idle()
            await self.kmac._wr(KMAC_CFG_SHADOWED, value)
            mid = await self.kmac._rd(KMAC_CFG_SHADOWED)
            m2 = self.vec.mark()
            await self.kmac._wr(KMAC_CFG_SHADOWED, value)
            await self._until(m2, WINDOW_FACTOR * c_err)
            st = await self.kmac._rd(KMAC_STATUS)
            stored = await self.kmac._rd(KMAC_CFG_SHADOWED)
            self.chk.info(
                "SHADOW-KMAC-RDGAP",
                written=f"0x{value:x}",
                read_between=f"0x{mid:x}",
                stored=f"0x{stored:x}",
                err=int(bool(st & KMAC_ST_ERR)),
                fatal=int(bool(st & KMAC_ST_FATAL)),
                c_err=self._first_rise(m2),
            )
        except TrialTimeout as exc:
            self.chk.info("SHADOW-KMAC-RDGAP", reason=f"timeout:{exc.what}", bound=exc.bound)

    # --- AUX lock and AES reset --------------------------------------------------------
    async def _aux_write(self, value: int) -> int:
        for _ in range(2):
            await self.aes._wr(AES_AUX, value)
            self._aux_wr_okay += 1
        return await self.aes._rd(AES_AUX) & AES_AUX_MASK

    async def _aux_lock_leg(self) -> None:
        await self._aes_reset()
        self._fq_leg = "lock"
        self._open()
        pre = await self._aux_write(A_AUX)
        await self.aes._wr(AES_REGWEN, 0)
        r0 = await self.aes._rd(AES_REGWEN) & AES_REGWEN_MASK
        okay0 = self._aux_wr_okay
        after = await self._aux_write(B_AUX)
        locked_aux_wr_okay = self._aux_wr_okay - okay0
        regwen1_wr_okay = 0
        await self.aes._wr(AES_REGWEN, AES_REGWEN_MASK)
        regwen1_wr_okay += 1
        r1 = await self.aes._rd(AES_REGWEN) & AES_REGWEN_MASK
        ctrl_ok = self._control("AUX-REGWEN", pre == A_AUX, ctrl_pre_lock_lands=int(pre == A_AUX))
        if (
            self._grade(
                "AUX-REGWEN",
                r0 == 0
                and after == pre
                and r1 == 0
                and locked_aux_wr_okay == 2
                and regwen1_wr_okay == 1,
                regwen_after0=r0,
                aux_before=f"0x{pre:x}",
                aux_after=f"0x{after:x}",
                regwen_after1=r1,
                locked_aux_wr_okay=locked_aux_wr_okay,
                regwen1_wr_okay=regwen1_wr_okay,
                ctrl_pre_lock_lands=int(pre == A_AUX),
            )
            and ctrl_ok
        ):
            await self._passed(AES_SHADOW_PASS_AUX_REGWEN)

    async def _aes_reset_leg(self) -> None:
        plan = self.plan
        err_pre = 0
        self._fq_leg = "reset"
        try:
            await self._pair(self.aes, AES_CTRL_SHADOWED, plan.a, plan.b, plan.gaps["reset_leg"])
            await self._poll(self.aes, AES_STATUS, AES_ST_ERR, AES_ST_ERR, WAIT_LIMIT, "update_err")
            err_pre = 1
        except TrialTimeout:
            err_pre = 0
        aux_pre = await self.aes._rd(AES_AUX) & AES_AUX_MASK

        # Every STATUS and CTRL_AUX_SHADOWED read from the reset to the last AUX pair
        # is graded for X/Z. An X/Z read is a CHK-AUX-RESET FAIL at the bus, before
        # the AXI master raises on the same beat.
        def _on_x(reg: str, addr: int, lanes: str) -> None:
            self._grade(
                "AUX-RESET", False, x_free=0, reg=reg, addr=f"0x{addr:08x}", rdata_bits=lanes
            )

        tap = _ReadXTap(cocotb.top, {AES_STATUS: "STATUS", AES_AUX: "CTRL_AUX_SHADOWED"}, _on_x)
        tap.start()
        # The reset is the graded stimulus: the window stays open across it.
        await self._aes_reset()
        aux = await self.aes._rd(AES_AUX)
        st = await self.aes._rd(AES_STATUS)
        status_err = int(bool(st & AES_ST_ERR))
        # CTRL_AUX_SHADOWED resets to the RDL value (aes.adoc CTRL_AUX_SHADOWED:
        # FORCE_MASKS 0x0, KEY_TOUCH_FORCES_RESEED 0x1).
        aux_reset = aux & AES_AUX_MASK == AES_AUX_RESET & AES_AUX_MASK
        self.chk.info("AUX-RESET", status_rsvd=f"0x{st & ~AES_ST_FIELDS & 0xFFFF_FFFF:x}")
        # A_AUX differs from the reset value and B_AUX from A_AUX, so each pair,
        # the first one after the reset included, changes the register.
        after_a = await self._aux_write(A_AUX)
        after_b = await self._aux_write(B_AUX)
        await tap.stop()
        # Positive evidence that the tap saw the graded reads: at least one idle poll
        # read, the two reads above and the two AUX readbacks.
        x_free = int(tap.unknown == 0)
        tap_ok = self._control("AUX-RESET-TAP", tap.beats >= 5, graded_read_beats=tap.beats)
        ctrl_ok = aux_pre != (AES_AUX_RESET & AES_AUX_MASK) and err_pre == 1
        ctrl_ok = self._control(
            "AUX-RESET", ctrl_ok, ctrl_aux_pre_reset=f"0x{aux_pre:x}", ctrl_err_pre_reset=err_pre
        )
        lands = after_a == A_AUX and after_b == B_AUX
        if self._grade(
            "AUX-RESET",
            status_err == 0 and x_free == 1 and lands and aux_reset,
            ctrl_aux_pre_reset=f"0x{aux_pre:x}",
            aux=f"0x{aux & AES_AUX_MASK:x}",
            aux_reset=f"0x{AES_AUX_RESET & AES_AUX_MASK:x}",
            ctrl_err_pre_reset=err_pre,
            status_err=status_err,
            x_free=x_free,
            graded_read_beats=tap.beats,
            aux_after_a=f"0x{after_a:x}",
            aux_after_b=f"0x{after_b:x}",
            write_pairs_land=int(lands),
        ) and (tap_ok and ctrl_ok):
            await self._passed(AES_SHADOW_PASS_RESET_RESTORE)
        self._close()
        self._fq_leg = "none"

    # --- malformed alert leg -----------------------------------------------------------
    def _bit32(self) -> int:
        return (
            self.rd(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << VEC_ALERT_BIT)
            >> VEC_ALERT_BIT
        ) & 1

    async def _malformed_leg(self) -> None:
        dut = cocotb.top
        plan = self.plan
        await self.swrst.release("hmac", "otbn")
        for eng in ("hmac", "otbn"):
            probe = getattr(dut, f"{eng}_gated_rst_n_probe_o")
            for _ in range(WAIT_LIMIT):
                if self.rd(probe) == 1:
                    break
                await RisingEdge(dut.clk_i)
            else:
                raise AssertionError(f"{eng} gated reset never released")
        await ClockCycles(dut.clk_i, 16)
        for blk in plan.block_order:
            rx, test_reg, _ = BLOCKS[blk]
            idx, val, bit = plan.receiver[blk], plan.wire[blk], plan.test_bit[blk]
            # Timing reference: one ALERT_TEST event of the block (not graded here).
            self._close()
            m = self.vec.mark()
            await self.bus._wr(sep_addr_define(test_reg), 1 << bit)
            try:
                c = max(1, await self.vec.wait_rise(m, ALERT_REF_BOUND, "alert") - m.clk)
                await self.vec.wait_level(0, ALERT_REF_BOUND, "alert")
            except BitWatchTimeout:
                self._control(
                    "ALERT-REF", False, block=blk, alert_test_bit=bit, bound=ALERT_REF_BOUND
                )
                self._grade("ALERT-MALFORMED", False, block=blk, index=idx, reason="no_reference")
                continue
            self.chk.info("ALERT-REF", block=blk, clk=c, alert_test_bit=bit)
            # Quiet window before the inject: bit 32 stays 0 for WINDOW_FACTOR x c clocks
            # with no stimulus, so a rise in the inject window comes from the inject.
            mq = self.vec.mark()
            await ClockCycles(dut.clk_i, WINDOW_FACTOR * c)
            quiet_pre = self.vec.high_clocks_since(mq, "alert")
            pre = self._bit32()

            self._open()
            rise_bound = WINDOW_FACTOR * c
            rise_max = rise_bound - 1
            # The mark is the last clock the watcher sampled; this clock is clock 1 after it.
            m2 = self.vec.mark()
            # The FCOV sampler counts from the same mark and takes the same inclusive
            # window ALERT_RISE_CLK_MIN to rise_bound - 1 (sep_fcov_gate.set_alert_rise_bound).
            set_alert_rise_bound(rise_bound)
            dut.crypto_alert_inject_idx_i.value = idx
            dut.crypto_alert_inject_val_i.value = val
            dut.crypto_alert_inject_i.value = 1
            raise_clk = None
            try:
                raise_clk = await self.vec.wait_rise(m2, rise_bound, "alert") - m2.clk
            except BitWatchTimeout:
                raise_clk = None
            set_alert_rise_bound(0)
            dut.crypto_alert_inject_i.value = 0
            await ClockCycles(dut.clk_i, WINDOW_FACTOR * c)
            post = self._bit32()
            # Quiet window after the release, logged with the level.
            mp = self.vec.mark()
            await ClockCycles(dut.clk_i, WINDOW_FACTOR * c)
            quiet_post = self.vec.high_clocks_since(mp, "alert")
            # The rise counts only on a clock ALERT_RISE_CLK_MIN to rise_max after the mark.
            raised = int(raise_clk is not None and ALERT_RISE_CLK_MIN <= raise_clk <= rise_max)
            # No text states that bit 32 drops once the pair is legal again, so the
            # level after the release is logged, not graded.
            self.chk.info(
                "ALERT-MALFORMED-POST",
                block=blk,
                post=post,
                quiet_post_high_clk=quiet_post,
                quiet_clk=WINDOW_FACTOR * c,
            )
            if self._grade(
                "ALERT-MALFORMED",
                pre == 0 and quiet_pre == 0 and raised == 1,
                block=blk,
                index=idx,
                wire=val,
                pre=pre,
                quiet_pre_high_clk=quiet_pre,
                raised=raised,
                quiet_clk=WINDOW_FACTOR * c,
                raise_clk=raise_clk,
                expect_raise_clk_min=ALERT_RISE_CLK_MIN,
                expect_raise_clk_max=rise_max,
                ref_clk=c,
            ):
                await self._passed(AES_SHADOW_PASS_ALERT + list(BLOCKS).index(blk))
            self._close()
        dut.crypto_alert_inject_idx_i.value = 0
        dut.crypto_alert_inject_val_i.value = 0
