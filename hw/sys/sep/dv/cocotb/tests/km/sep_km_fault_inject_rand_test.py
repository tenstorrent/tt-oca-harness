# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""KM fatal faults: the fatal handler, the first-source rule, parity and key CRC.

no_cpu (``lsu_stub_all_live``) / real fuse sense / ``+esrc_noise_force``. One
module, two ``rom_main`` builds. The ``+km_rom_hex`` plusarg preloads the build,
so the legs follow the image that runs:

* HOST (``+km_rom_hex=rom_main.rom.parhex``, the bench build, wipe predicate
  off): the clean boot, the real-wipe point, the DRBG stall point and the
  key-path point.
* HOST-UNREC (``+km_rom_hex=rom_main_unrec.rom.parhex``, ``KM_BOOT_WIPE=0
  KM_UNREC_WIPE=1``): every leg except the DRBG stall and the key-path points,
  with the hooks HK-IRQSET, HK-CPUIRQ, HK-PAR and HK-KPV.
* HOST walk (HOST image plus ``+km_host_walk=<k>``, k = 1 to 3): the clean
  boot, then a fixed list of fatal points (WALK_IRQSET, WALK_CPU, WALK_PARITY)
  in place of the HOST points. The ROM dispatches and reports a fatal source the same
  way in both builds; only the sideload and SRAM shreds depend on the wipe
  predicate (``firmware.adoc``, "Error Recovery"). A walk point therefore
  grades the report and not the shreds: an HK-IRQSET point has no keys and
  grades CHK-FATAL-SET and CHK-STATUS-HELD; a CPU-line point grades
  CHK-CPU-TRAP; a parity point grades CHK-PARITY, CHK-PARITY-VAC and its twin's
  CHK-PARITY-CLEAN. A walk takes no value from
  the seed: its clean boot runs to WALK_CLEAN_N reads, and it logs no DRAW
  line.

The testbench LSU master is the SEP host. It reaches the KM only through
``km_mailbox_sep`` and writes ``SEP_CPU_CTRL.KM_WIPE_CTRL``,
``SEP_CPU_CTRL.EXT_TRNG_SRC_SEL`` and ``SW_RESET_N`` (legal host writes); the
DRBG stall point drives the external KM stream (``env/sep_ext_trng_stream.py``). The
frame model and every golden come from ``hw/ip/key_manager/doc/firmware.adoc``
("Error Recovery", "Interrupt Priority", the fault-code tables, "Key
Management", "Command Message Reference"), ``architecture.adoc`` ("Parameters",
"DRBG Sampler", "ROM and SRAM Error Detection", "Parity Error Protection"),
``km_csr.adoc`` (IRQ_STATUS) and the independent goldens
``env/sep_aes_golden.py`` and ``env/sep_hmac_golden.py``; never from the RTL.
The draws, the source table and the frame model are in
``sep_km_fault_inject_rand_plan.py``.

Witnesses. HMAC: keyed HMAC-SHA256 of a fixed message with a fixed software key
in the KEY registers; ``key`` when the digest equals the golden of the delivered
key, ``nokey`` when it equals the golden of the software key. AES: ECB-256 with
``sideload`` = 1 in automatic mode; ``key`` when the output equals the golden of
the delivered key, ``none`` when no OUTPUT_VALID comes within ``aes_w_clk``
(8 x the first AES read of the leaf). After the wipe the sideload KEY_VALID is
0, and an automatic-mode AES starts only with a valid sideload key
(``vendor/lowRISC/opentitan/upstream/hw/ip/aes/doc/theory_of_operation.md``,
"System Key-Manager Interface"), so the post-wipe AES result is graded
``none``, with the control CTRL-AES-NOKEY-INPUT (every STATUS sample of that read shows
INPUT_READY = 0). A non-key AES result where a key is expected, and an HMAC
digest that matches neither golden, are miss diagnostics of the witness checks
(``INFO-AES-OTHER``, ``INFO-HMAC-DIGEST``).

Probes and taps: ``HOST-MBX``, ``PIC-IRQ`` bit 30, ``KM-COUNT``, ``ENGINE-OUT``,
``KM-ENTROPY``, ``KM-ISO``, and the read-only taps ``KM-VALID``, ``KM-KPV``,
``KM-CSR``, ``KM-BUS`` and ``KM-OUTFIFO``. Each hook injection is proven by its
readback (``km_irqset_fired_o``, ``km_cpuirq_fired_o``, ``km_par_fired_o`` with
``km_par_rstrb_o`` and ``km_kpv_flip_count_o``) before its check is graded.

Checks (HOST-UNREC unless marked):
  CHK-PRE-KEYVALID   (both) at each fatal point with keys, km_engine_key_valid_o
                     equals the transfer mask V before the fault
                     (``firmware.adoc:504-506,1813``).
  CHK-FATAL-WIPE     a KM_WIPE_CTRL write gives exactly one fault frame
                     0xFFFFFFFF and PIC bit 30 rises (HOST: control=1).
                     CHK-FATAL-WIPE, CHK-FLUSH-FIRST, CHK-FATAL-SET,
                     CHK-DRBG-STALL and CHK-KEYPATH-FATAL count the frames at
                     the rise and the frames of the trap window after it
                     (late_frames, 0 expected), so a second frame that comes
                     late fails too.
  CHK-FLUSH-FIRST    (both) the r unread responses are flushed: one frame after
                     the rise, no stale RESP_CMD.
  CHK-SRAM-SHRED     the SRAM write count rises by 8192 or more by the rise.
  CHK-SHRED-WITNESS  (control) the HMAC witness shows no key and the AES gives
                     no output within aes_w_clk after the report.
  CHK-NOSHRED-HOST   (HOST) with the ROM wipe off, the hardware wipe still clears
                     the HMAC witness key, and KM-VALID reads 0 for that bank in the
                     clock of the bit-30 rise, before the wipe pulse of the trap.
  CHK-NOSHRED-HOST-AES (HOST) and the AES gives no output within aes_w_clk, with
                     the same KM-VALID sample for the AES bank.
  CHK-SHRED-FIRST-HOST (HOST) no bank key_valid and no shared key at the first
                     fault word of the real-wipe point (the wipe pulse).
  CHK-SK-AFTER-BOOT  (both) after a wipe, CMD_ABR_SK_TRANSFER of the pending
                     shared key returns failure with no argument.
  CHK-SK-READY-FRAME (both) RESP_ABR_SHARED_KEY_READY carries no payload.
  CHK-SK-READY-ORDER (HOST) at each encapsulation with the shared key written
                     back to the KM: the outbound FIFO is empty before the
                     ENCAPS command; after VALID the next frame is
                     RESP_ABR_SHARED_KEY_READY at the next response sequence
                     number, and the shared-key KEY_VALID (``KM-SK``) reads 1
                     when it is read (``firmware.adoc``, "0x56 -
                     RESP_ABR_SHARED_KEY_READY" and "Main Event Loop"). In a
                     HOST-UNREC leaf that frame is a precondition.
  CHK-WIPE-STATUS    (both) IRQ_STATUS.WIPE_STATE reads 1 after the trap of the
                     real-wipe point (control: 0 before the KM_WIPE_CTRL write).
  CHK-TRAP-HELD      (both) bit 30 stays high and a CMD_STAT gets no answer.
                     (control CTRL-TRAP-STAT-QUEUED: at every trap window the
                     inbound depth rises with the posted CMD_STAT frame.)
  CHK-RESTORE        (both, control) a warm reset restores CMD_STAT and bit 30 = 0.
  CHK-PARITY-CLEAN   (both, control) a clean run and each no-flip twin raise no
                     fault, and every CMD_STAT of the run gets a well-formed
                     RESP_CMD in sequence with KM_RC_SUCCESS (answered = stats).
  CHK-FATAL-SET      HK-IRQSET sets report the code of the first source, the
                     forced {drbg_err, axi_slverr} set included (-8).
  CHK-SHRED-FIRST    no bank key_valid and no shared key at the first fault word
                     (real-wipe point: control).
  CHK-STATUS-HELD    the IRQ_STATUS bits of the set, WIPE_STATE excluded, stay
                     set after the trap.
  CHK-KPV-TRAP       (control) the KPV words and CTRL read 0 after the trap.
  CHK-PARITY         a parity flip sets the memory's parity bit and reports -2 or -3.
                     The outbound FIFO is read once here and at CHK-CPU-TRAP,
                     and a KM warm reset follows a short time later. A second
                     frame queued between the two stays in the FIFO through the
                     reset. The host polls the FIFO from the reset release,
                     before the ROM flushes the mailbox late in its boot, so
                     the frame fails the next boot, where RESP_KM_READY must be
                     the first frame. These two points do not grade a frame
                     that would come after the reset starts: CHK-FATAL-SET
                     (late_frames) and CHK-MAINCTX-FATAL grade the common
                     fatal path for a later frame.
  CHK-PARITY-VAC     a flip that the CPU did not check is redrawn, at most 8 times.
  CHK-KEYCRC         a corrupt key word gives 0xFE key_slot_crc, then failure.
  CHK-KEYCRC-OUTSIDE-NOWRITE  the faulted transfer to an engine outside the
                     policy writes no key bank and leaves km_engine_key_valid_o
                     unchanged (``firmware.adoc:500,979``).
  CHK-CRC-FIRST      the CRC fault precedes the policy refusal.
  CHK-NOFLUSH        the key fault keeps the sequence counters.
  CHK-GATE-AFTER     the fault repeats after CMD_RECOV_ACK; a sibling is gated,
                     then its transfer takes AES key_valid from 0 to 1.
  CHK-KEYCRC-CLASS   after the drawn flip, a flip on the first and then on the last
                     used word of key A each give 0xFE key_slot_crc, then failure
                     with no argument, RECOVERABLE_ERR set (CMD_STAT recov_fault
                     1) and no bank write; CMD_RECOV_ACK clears it (control:
                     recov_fault 0 before each transfer).
  CHK-RESIDUE        a flip past the key end raises no fault, and HK-KPV counts no
                     read of that word (control: the HK-KPV count of the key-A
                     flip is above 0).
  CHK-CPU-TRAP       CPU lines 1 and 2 report -9 and -10 and rank above KMCSR.
                     HOST walk 2 pulses both lines with WIPE_STATE (-9), then
                     line 2 with WIPE_STATE (-10).
                     The next boot fails on a second frame queued before its
                     warm reset (CHK-PARITY gives the limit).
                     (control CTRL-CPU-TRAP-CSR-SET: the KMCSR source of the
                     shared clock latched its IRQ_STATUS bit; for WIPE_STATE,
                     which the CPU trap sets itself, km_irqset_fired_o reads 1.)
  CHK-MAINCTX-FATAL  a bad image CRC sends one 0xFFFFFFF2 frame and holds bit 30.
  CHK-DRBG-STALL     (HOST) a stopped KM entropy stream reports -8; key 0 of
                     the plan sits in its banks (CTRL-DRBG-STALL-KEYED).
  CHK-DRBG-STALL-KEYS (HOST) with the ROM wipe off, KM-VALID at the bit-30
                     rise equals the vector after the key-0 transfer.
  CHK-KEYPATH-FATAL  (HOST) a key write to a reset HMAC is fatal with -7.
  CHK-XFER-STOP      (HOST) the transfer writes no AES bank after the HMAC fault.

Logged only: the SRAM write count of the HOST fatal
path, the KPV and KM-VALID samples at the first fault word, the IRQ_STATUS bits
outside the graded set, and INFO-PARITY-VACUOUS parity draws. In the whole leaf the
CHK-MAINCTX-FATAL point runs after every other fatal point. The regression runs
the HOST-UNREC entry as fourteen shards (SHARD_POINTS_UNREC).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_aes_golden import aes256_ecb_encrypt_words
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog
from env.sep_efuse_image import LC_PROD
from env.sep_ext_trng_stream import SepExtTrngStream
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_hmac_golden import hmac_sha256_words
from env.sep_reg_meta import SEP_CPU_CTRL
from env.sep_shard import sep_shard
from env.sep_spec_tables import agg_from_pic
from km import sep_km_fault_inject_rand_plan as pl
from sep_base_test import sep_base_test
from seq_lib.sep_abr_mlkem_seq import (
    KEM_CMD_ENCAPS,
    KEM_CMD_KEYGEN,
    KEM_CTRL_ZEROIZE,
    KEM_EK_WORDS,
    KEM_ST_ERROR,
    KEM_ST_READY,
    KEM_ST_VALID,
    KV_READ_EN,
    KV_WRITE_EN,
    MLKEM_CTRL,
    MLKEM_ENCAPS_KEY,
    MLKEM_KV_MSG_RD_CTRL,
    MLKEM_KV_SK_WR_CTRL,
    MLKEM_SEED_D,
    MLKEM_SEED_Z,
    MLKEM_STATUS,
    SepAbrMlkem,
)
from seq_lib.sep_aes_seq import (
    AES_STATUS,
    AES_STATUS_INPUT_READY,
    AES_STATUS_OUTPUT_VALID,
    SepAes,
)
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_hmac_seq import SepHmac
from seq_lib.sep_km_mailbox_seq import (
    KM_CMD_ABR_SK_TRANSFER,
    KM_CMD_ENGINE_SHRED,
    KM_CMD_KEY_GENERATE,
    KM_CMD_KEY_LOAD,
    KM_CMD_KEY_TRANSFER,
    KM_CMD_RECOV_ACK,
    KM_CMD_SRAM_LOAD_EXEC,
    KM_CMD_STAT,
    KM_MBOX_DEPTH,
    KM_RC_CMD_NOSEQ,
    KM_RC_FAILURE,
    KM_RC_SUCCESS,
    KM_RESP_ABR_SHARED_KEY_READY,
    KM_RESP_CMD,
    KM_RESP_KM_READY,
    KM_RESP_RECOVERABLE_FAULT,
    KM_RESP_UNRECOVERABLE_FAULT,
    KM_STATUS_INBOUND_DEPTH_LSB,
    KM_STATUS_INBOUND_DEPTH_MASK,
    KM_STATUS_OUTBOUND_DEPTH_LSB,
    KM_STATUS_OUTBOUND_DEPTH_MASK,
    KM_STATUS_OUTBOUND_EMPTY,
    KM_STATUS_OUTBOUND_SEPARATOR,
    RESP_OKAY,
    SepKmMailbox,
    crc8_rohc,
    crc32c,
)
from seq_lib.sep_kmac_seq import SepKmac
from seq_lib.sep_otbn_seq import SepOtbn
from seq_lib.sep_sw_reset_seq import SW_RESET_N_BIT, SepSwReset

TEST = "sep_km_fault_inject_rand_test"
ENTRY_UNREC = TEST + "_unrec"
KM_UNREC_BIT = agg_from_pic("KM unrecoverable error")  # PIC vector bit 30

# The +km_rom_hex image of each entry (the HOST-UNREC build is the
# [c_build] profile km_rom_main_unrec, SEP_TB_ARCH.adoc).
IMAGE_HOST = "rom_main.rom.parhex"
IMAGE_UNREC = "rom_main_unrec.rom.parhex"

EVIDENCE_HOST = (
    "CHK-FATAL-WIPE",
    "CHK-FLUSH-FIRST",
    "CHK-PRE-KEYVALID",
    "CHK-NOSHRED-HOST",
    "CHK-NOSHRED-HOST-AES",
    "CHK-SHRED-FIRST-HOST",
    "CHK-SK-AFTER-BOOT",
    "CHK-SK-READY-FRAME",
    "CHK-SK-READY-ORDER",
    "CHK-WIPE-STATUS",
    "CHK-TRAP-HELD",
    "CHK-RESTORE",
    "CHK-PARITY-CLEAN",
    "CHK-DRBG-STALL",
    "CHK-DRBG-STALL-KEYS",
    "CHK-KEYPATH-FATAL",
    "CHK-XFER-STOP",
)
EVIDENCE_UNREC = (
    "CHK-FATAL-WIPE",
    "CHK-FLUSH-FIRST",
    "CHK-SRAM-SHRED",
    "CHK-SHRED-WITNESS",
    "CHK-TRAP-HELD",
    "CHK-RESTORE",
    "CHK-PARITY-CLEAN",
    "CHK-FATAL-SET",
    "CHK-SHRED-FIRST",
    "CHK-SK-AFTER-BOOT",
    "CHK-SK-READY-FRAME",
    "CHK-WIPE-STATUS",
    "CHK-STATUS-HELD",
    "CHK-KPV-TRAP",
    "CHK-PARITY",
    "CHK-PARITY-VAC",
    "CHK-KEYCRC",
    "CHK-KEYCRC-OUTSIDE-NOWRITE",
    "CHK-CRC-FIRST",
    "CHK-NOFLUSH",
    "CHK-GATE-AFTER",
    "CHK-KEYCRC-CLASS",
    "CHK-RESIDUE",
    "CHK-CPU-TRAP",
    "CHK-PRE-KEYVALID",
    "CHK-MAINCTX-FATAL",
)
# Shards of the HOST-UNREC entry (env/sep_shard.py). Each fatal point of this
# build shreds the SRAM (about 2,000,000 clocks), so the regression runs the
# points in parallel: every shard boots and runs the clean boot, then the point
# or points that SHARD_POINTS_UNREC names for it, in leaf order. The points are
# independent: each one starts from its own boot, and only the real-wipe point
# reads the AES timing reference, which the first AES read of the shard
# measures.
SHARD_POINTS_UNREC = {
    1: ("real_wipe", "keycrc"),
    2: ("single0",),
    3: ("single1",),
    4: ("single2",),
    5: ("multi0",),
    6: ("multi1",),
    7: ("multi2",),
    8: ("parity0",),
    9: ("parity1",),
    10: ("parity2",),
    11: ("cpu0",),
    12: ("cpu1",),
    13: ("cpu2",),
    14: ("mainctx",),
}
# The checks that each kind of point grades; a point name is its kind plus an index.
POINT_EVIDENCE_UNREC = {
    "real_wipe": (
        "CHK-FATAL-WIPE",
        "CHK-FLUSH-FIRST",
        "CHK-SRAM-SHRED",
        "CHK-SHRED-WITNESS",
        "CHK-TRAP-HELD",
        "CHK-SHRED-FIRST",
        "CHK-SK-AFTER-BOOT",
        "CHK-SK-READY-FRAME",
        "CHK-WIPE-STATUS",
        "CHK-PRE-KEYVALID",
        "CHK-RESTORE",
    ),
    "single": (
        "CHK-FATAL-SET",
        "CHK-STATUS-HELD",
        "CHK-SHRED-FIRST",
        "CHK-SK-AFTER-BOOT",
        "CHK-SK-READY-FRAME",
        "CHK-KPV-TRAP",
        "CHK-PRE-KEYVALID",
        "CHK-RESTORE",
    ),
    "multi": (
        "CHK-FATAL-SET",
        "CHK-STATUS-HELD",
        "CHK-SHRED-FIRST",
        "CHK-SK-AFTER-BOOT",
        "CHK-SK-READY-FRAME",
        "CHK-KPV-TRAP",
        "CHK-PRE-KEYVALID",
        "CHK-RESTORE",
    ),
    "parity": ("CHK-PARITY", "CHK-PARITY-VAC", "CHK-PARITY-CLEAN", "CHK-RESTORE"),
    "keycrc": (
        "CHK-KEYCRC",
        "CHK-KEYCRC-OUTSIDE-NOWRITE",
        "CHK-CRC-FIRST",
        "CHK-NOFLUSH",
        "CHK-GATE-AFTER",
        "CHK-KEYCRC-CLASS",
        "CHK-RESIDUE",
        "CHK-RESTORE",
    ),
    "cpu": ("CHK-CPU-TRAP", "CHK-RESTORE"),
    "mainctx": ("CHK-MAINCTX-FATAL", "CHK-RESTORE"),
}


def _shard_evidence(points: tuple[str, ...], clean_boot: bool) -> tuple[str, ...]:
    """The CHK IDs a shard grades: those of its points, and the clean boot's if it owns it."""
    out: list[str] = ["CHK-PARITY-CLEAN"] if clean_boot else []
    for name in points:
        for check in POINT_EVIDENCE_UNREC[name.rstrip("0123456789")]:
            if check not in out:
                out.append(check)
    return tuple(out)


# Shard 1 owns the clean-boot CHK-PARITY-CLEAN; every shard still runs the clean boot.
SHARD_EVIDENCE_UNREC = {
    k: _shard_evidence(points, clean_boot=k == 1) for k, points in SHARD_POINTS_UNREC.items()
}

# HOST walk entries (+km_host_walk=<k>). An HK-IRQSET set lists its winner
# first, then the lower-ranked sources ("Interrupt Priority" order). Walk 1
# runs five single sources and the wipe_state winner with a lower source; walk
# 2 runs eight further sets, each a winner with one or two lower sources, and
# two CPU-line points with wipe_state; walk 3 runs six parity cells (memory,
# lane, first read index N).
WALK_IRQSET = {
    1: (
        ("sram_write_lock",),
        ("drbg_err",),
        ("otp_sigint",),
        ("exec",),
        ("rom_access",),
        ("wipe_state", "rom_parity"),
    ),
    2: (
        ("rom_parity", "sram_parity"),
        ("sram_parity", "rom_write"),
        ("rom_write", "sram_write_lock"),
        ("sram_write_lock", "axi_decerr"),
        ("axi_decerr", "drbg_err", "axi_slverr"),
        ("axi_slverr", "otp_sigint"),
        ("otp_sigint", "exec"),
        ("exec", "rom_access"),
    ),
}
# CPU-line points: (first line in the order, KMCSR source, HK-CPUIRQ line mask).
WALK_CPU = {2: ((1, "wipe_state", 0b11), (2, "wipe_state", 0b10))}
WALK_PARITY = {
    3: (
        (pl.MEM_ROM, 1, 2),
        (pl.MEM_ROM, 3, 3),
        (pl.MEM_SRAM, 0, 1),
        (pl.MEM_SRAM, 1, 2),
        (pl.MEM_SRAM, 2, 3),
        (pl.MEM_SRAM, 3, 4),
    ),
}
# Read count of the clean boot of a walk: the largest N of WALK_PARITY, so a
# walk takes no value from the seed.
WALK_CLEAN_N = max(n for pts in WALK_PARITY.values() for _m, _l, n in pts)
EVIDENCE_WALK = {
    1: ("CHK-PARITY-CLEAN", "CHK-FATAL-SET", "CHK-STATUS-HELD", "CHK-RESTORE"),
    2: (
        "CHK-PARITY-CLEAN",
        "CHK-FATAL-SET",
        "CHK-STATUS-HELD",
        "CHK-CPU-TRAP",
        "CHK-RESTORE",
    ),
    3: ("CHK-PARITY-CLEAN", "CHK-PARITY", "CHK-PARITY-VAC", "CHK-RESTORE"),
}

# Bounded waits. Each expiry fails the leaf with a named message, or fails the
# check of the step with timeout=1.
SEP_RESET_BOUND = 20_000  # clocks for dbg_sep_reset_n_o after the fuse sense
KM_HELD_BOUND = 1_000  # clocks for the KM warm reset to assert after a park
POLL = 20  # clocks between two mailbox status polls
FRAME_POLLS = 20_000  # polls for one response frame
READY_POLLS = 20_000  # polls for RESP_KM_READY after a release
INBOUND_POLLS = 20_000  # polls for inbound FIFO space while posting
RISE_BOUND = 4_000_000  # clocks from an injection to the PIC bit 30 rise
# Clocks from the main-context trailer to the PIC bit 30 rise. One fatal path
# with the SRAM wipe raises bit 30 after about 2.2M clocks (the engine-key shred
# and one SRAM shred).
MAIN_RISE_BOUND = 3_000_000
MAIN_TAIL = 100_000  # last clocks of the wait over which the SRAM write count is logged
KEM_POLLS = 20_000
KEM_GAP = 200
QUIET_FACTOR = 10  # w_clk = 10 x ctrl_stat_clk
TRAP_SAMPLES = 20
SETTLE_STABLE = 4  # equal outbound depth reads before the quiet window
SETTLE_POLLS = 400
MAIN_HOLD_FACTOR = 8  # main-context window = 8 x the clocks from the trailer to the rise
MAIN_WINDOW_MAX = 100_000  # upper bound of the main-context window, in clocks
PAR_REDRAWS = 8
PAR_REDRAW_STRIDE = 37  # a redraw steps past a run of reads that skip the flipped lane
PAR_STATS = 64  # CMD_STAT frames that drive reads after an HK-PAR arm
STAT_POLLS = 2_000  # polls for one CMD_STAT answer during the parity traffic
CLEAN_STATS = 128  # CMD_STAT frames of a clean run
TVALID_WINDOW = 4_000  # clocks of the KM-ENTROPY control window
ISO_BOUND = 20_000  # clocks for hmac_km_isolated_probe_o to read 1
W_FACTOR = 8  # AES window = 8 x the duration of the first AES output of the leaf
AES_FIRST_BOUND = 80_000
AES_POLL_GAP = 20
DRBG_REQ_WORDS = 128  # CMD_KEY_GENERATE size of the DRBG stall point
EXT_KM = 0  # external TRNG stream index of the KM path
# EXT_TRNG_SRC_SEL bit of the KM stream: sel bit N selects stream N (sep_cpu_ctrl.rdl).
EXT_KM_SEL_BIT = SEP_CPU_CTRL.field_lsb("EXT_TRNG_SRC_SEL", "sel") + EXT_KM
EXT_DRAIN_BOUND = 20_000  # clocks for the last offered external beat to transfer

# Fixed witness stimulus. The second message differs from the first, so a
# stale digest cannot match the golden of the run after the report.
AES_PT = (0x03020100, 0x07060504, 0x0B0A0908, 0x0F0E0D0C)
HMAC_MSG = (0x61626364, 0x65666768, 0x696A6B6C, 0x6D6E6F70, 0x71727374, 0x75767778)
HMAC_MSG2 = (0x4D534732, 0x0A0B0C0D, 0x1E2F3A4B, 0x5C6D7E8F, 0x90A1B2C3, 0xD4E5F607)
WITNESS_WORDS = 8

# Directed ML-KEM seed of the register KEYGEN (test vectors, no zero word).
_KEM_D = (
    0x0BADC0DE,
    0x13572468,
    0xA5A5A5A5,
    0xFEEDFACE,
    0x2468ACE0,
    0x5A5A0F0F,
    0x97531ECA,
    0x600DF00D,
)
_KEM_Z = (
    0x1234ABCD,
    0x0F0F0F0F,
    0xC0FFEE00,
    0x5EED5EED,
    0x7E57CA5E,
    0x31415926,
    0x4B1D2C3E,
    0x8BADF00D,
)

AES_MASK = 1 << pl.AES
HMAC_AES_MASK = (1 << pl.HMAC) | (1 << pl.AES)
MSG_MASK = 1 << pl.MSG
PORT_AES, PORT_HMAC = 1, 2  # KM-BUS port index (bench isolate stage 8 + i)
N_PORTS = 5
KEYGEN_DEST = AES_MASK  # DEST_VALID 0x04 of the DRBG stall request


def _signed8(v: int) -> int:
    v &= 0xFF
    return v - 256 if v >= 128 else v


def _hx(v: int | None) -> str:
    return "none" if v is None else f"0x{v & 0xFFFF_FFFF:08x}"


def _h2(v: int) -> str:
    return f"0x{v:02x}"


def _bitstr(sig) -> str:
    """The per-bit string of a signal, MSB first, in cocotb 1.x and 2.x."""
    v = sig.value
    if isinstance(v, int):
        return format(int(v), f"0{len(sig)}b")
    s = getattr(v, "binstr", None)
    if s is None:
        s = str(v)
    return s.strip()


def _word_counts(bits: str, n: int, width: int) -> tuple[int, int]:
    """(non-zero, unknown) counts of the n words of ``width`` bits of ``bits``."""
    nz = unk = 0
    top = len(bits)
    for i in range(n):
        chunk = bits[top - width * (i + 1) : top - width * i]
        if any(c not in "01" for c in chunk):
            unk += 1
        elif "1" in chunk:
            nz += 1
    return nz, unk


class _Frame:
    """One response frame read from SEP_READ_DATA.

    ``bad`` is set when the words stop before the separator, the length does
    not match the header or a CRC does not match (firmware.adoc, frame format).
    """

    def __init__(self, words: list[int], bad: bool = False) -> None:
        self.words = words
        hdr = words[0]
        self.seq = hdr & 0xFF
        self.resp_id = (hdr >> 8) & 0xFF
        self.payload_len = (hdr >> 16) & 0xFF
        self.payload = words[1 : 1 + self.payload_len]
        self.bad = bad

    @property
    def fault_word(self) -> int | None:
        """The payload word of a one-word fault frame."""
        if self.bad or self.payload_len != 1 or len(self.payload) != 1:
            return None
        return self.payload[0]

    def is_fault(self, resp_id: int, code: int) -> bool:
        return self.resp_id == resp_id and self.fault_word == pl.fault_word(code)

    def resp_cmd(self, cmd_id: int, cmd_seq: int) -> tuple[int | None, int | None]:
        """(code, argument or None) of a RESP_CMD echo of this command; (None, None) otherwise."""
        p = self.payload
        if not self.bad and self.resp_id == KM_RESP_CMD and any(w >> 8 for w in p[:3]):
            raise AssertionError(
                f"RESP_CMD payload words 0 to 2: bits [31:8] must read 0 {self.text()}"
            )
        if (
            self.bad
            or self.resp_id != KM_RESP_CMD
            or len(p) < 3
            or (p[0] & 0xFF) != (cmd_seq & 0xFF)
            or (p[1] & 0xFF) != (cmd_id & 0xFF)
        ):
            return None, None
        return _signed8(p[2]), (p[3] if len(p) >= 4 else None)

    def text(self) -> str:
        return "[" + ",".join(_hx(w) for w in self.words) + ("]!" if self.bad else "]")


def _ids(frames: list[_Frame]) -> str:
    return ",".join(_h2(f.resp_id) for f in frames) or "-"


class _ExtFeed:
    """External source of the KM stream for the DRBG stall point.

    Until a beat transfers with the KM out of reset it holds one beat, because
    the ROM waits for TVALID before its first DATA read. After that it offers a
    beat only in a clock in which the KM sink shows TREADY with no beat
    pending, so a beat that it offers is always taken by a request of the
    sampler, and the stream stops with no beat waiting (AXI-Stream: TVALID
    stays high until the handshake). The words are a fixed Weyl sequence.
    """

    def __init__(self, ext: SepExtTrngStream, released) -> None:
        self.ext = ext
        self.released = released
        self.offered = 0
        self._on = False

    def _offer(self) -> None:
        self.offered += 1
        self.ext.send(EXT_KM, [(0x9E37_79B9 * self.offered) & 0xFFFF_FFFF])

    def start(self) -> None:
        self._on = True
        self._offer()
        cocotb.start_soon(self._run())

    async def stop(self) -> int:
        """Offer no more beats; wait for the last offered beat to transfer.
        Returns the number of beats offered."""
        self._on = False
        await self.ext.wait_sent(EXT_KM, bound=EXT_DRAIN_BOUND)
        return self.offered

    async def _run(self) -> None:
        top = cocotb.top
        eager = True
        held_released = False  # a beat was held in a clock with the KM released
        while self._on:
            await FallingEdge(top.clk_i)
            await ReadOnly()
            if not self._on:
                break
            pending = self.ext.pending(EXT_KM)
            if eager:
                if pending and self.released():
                    held_released = True
                if pending:
                    continue
                if not held_released:
                    self._offer()
                    continue
                eager = False
            if not pending and (int(top.ext_trng_tready_o.value) >> EXT_KM) & 1:
                self._offer()


class _FatalWatch:
    """Per-clock record of one fatal point.

    PIC bit 30: the rise clock, the SRAM write count and the KM-VALID sample
    at the rise, and the low and high clocks after it. Bit 30 and the wipe
    pulse both follow the CPU trap without a register, and the pulse clears
    the keys on the next clock edge (``architecture.adoc``, "Wipe State"), so
    the KM-VALID sample of the rise clock is the vector before the trap wipe. KM-OUTFIFO: the first clock in which the outbound
    FIFO holds a word after it read empty, with the KM-VALID and KM-KPV sample
    of that clock. ``km_cpuirq_pending_o``: the OR of every sample.
    """

    def __init__(self, test: sep_base_test) -> None:
        top = cocotb.top
        self.test = test
        self.clk = top.clk_i
        self.cyc = 0
        self.rise: int | None = None
        self.wr_at_rise: int | None = None
        self.kv_at_rise: int | None = None
        self.kv_rise_unknown = 0
        self.low_after_rise = 0
        self.high_after_rise = 0
        self.seen_zero = False
        self.first: dict | None = None
        self.pend_seen = 0
        self._on = False

    def start(self) -> None:
        self._on = True
        cocotb.start_soon(self._run())

    def stop(self) -> None:
        self._on = False

    async def _run(self) -> None:
        t = self.test
        top = cocotb.top
        while True:
            await RisingEdge(self.clk)
            await ReadOnly()
            if not self._on:
                return
            self.cyc += 1
            b = t._b30()
            depth = t.rd_known(top.km_outfifo_depth_o)
            if depth == 0:
                self.seen_zero = True
            elif self.seen_zero and self.first is None:
                words_nz, words_unk = _word_counts(_bitstr(top.km_kpv_words_o), pl.KPV_WORDS, 32)
                ctrl_nz, ctrl_unk = _word_counts(_bitstr(top.km_kpv_ctrl_o), pl.SLOTS, 4)
                self.first = {
                    "cyc": self.cyc,
                    "keyvalid": t.rd(top.km_engine_key_valid_o, allow_unknown=True),
                    "kv_unknown": int(_bitstr(top.km_engine_key_valid_o).strip("01") != ""),
                    "shared": t.rd(top.km_abr_sk_valid_o, allow_unknown=True),
                    "sk_unknown": int(_bitstr(top.km_abr_sk_valid_o).strip("01") != ""),
                    "kpv_words_nonzero": words_nz,
                    "kpv_words_unknown": words_unk,
                    "kpv_ctrl_nonzero": ctrl_nz + ctrl_unk,
                }
            self.pend_seen |= t.rd(top.km_cpuirq_pending_o, allow_unknown=True)
            if self.rise is None:
                if b:
                    self.rise = self.cyc
                    self.wr_at_rise = t.rd_known(top.km_sram_write_count_o)
                    self.kv_at_rise = t.rd(top.km_engine_key_valid_o, allow_unknown=True)
                    self.kv_rise_unknown = int(_bitstr(top.km_engine_key_valid_o).strip("01") != "")
            elif b:
                self.high_after_rise += 1
            else:
                self.low_after_rise += 1


class _KeyBus:
    """KM-BUS: per key-path port, the AW requests (valid rises) and handshakes."""

    def __init__(self, test: sep_base_test) -> None:
        top = cocotb.top
        self.test = test
        self.clk = top.clk_i
        self.valid = top.km_key_aw_valid_o
        self.ready = top.km_key_aw_ready_o
        self.req = [0] * N_PORTS
        self.hs = [0] * N_PORTS
        self.unknown = 0
        self._on = False

    def start(self) -> None:
        self.req = [0] * N_PORTS
        self.hs = [0] * N_PORTS
        self.unknown = 0
        self._on = True
        cocotb.start_soon(self._run())

    async def stop(self) -> None:
        self._on = False
        await ClockCycles(self.clk, 2)

    @property
    def writes(self) -> int:
        return sum(self.hs)

    async def _run(self) -> None:
        prev = 0
        while True:
            await RisingEdge(self.clk)
            await ReadOnly()
            if not self._on:
                return
            vbits = _bitstr(self.valid)
            rbits = _bitstr(self.ready)
            if any(c not in "01" for c in vbits) or any(
                c not in "01" for c, v in zip(rbits, vbits, strict=True) if v != "0"
            ):
                # An unknown request cannot count as "no write": it fails closed.
                self.unknown += 1
                continue
            v = int(vbits, 2)
            r = int("".join("1" if c == "1" else "0" for c in rbits), 2)
            for p in range(N_PORTS):
                if (v >> p) & 1 and not (prev >> p) & 1:
                    self.req[p] += 1
                if (v >> p) & 1 and (r >> p) & 1:
                    self.hs[p] += 1
            prev = v


@dataclass
class _Pre:
    """The pre-state of a fatal point with keys (steps 3 and 4)."""

    keyvalid: int
    shared: int
    kpv_words_nonzero: int
    stat_clk: int
    stat_ok: bool
    hmac: str | None = None
    aes: str | None = None
    w_clk: int = 0
    quiet_high: int = 0
    wr_start: int = 0
    wr_end: int = 0
    depth: int = 0


@dataclass
class _Trap:
    """What the host sees after a fatal point."""

    rose: bool
    frames: list[_Frame] = field(default_factory=list)
    samples_high: int = 0
    stat_answered: int = 0
    window_frames: list[_Frame] = field(default_factory=list)


@pyuvm.test()
class sep_km_fault_inject_rand_test(sep_base_test):
    """KM fatal handler, first-source rule, parity, key CRC and stall faults."""

    required_evidence: tuple[str, ...] = ()

    # ================================================================ scenario
    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("INFO-SEED seed=%d", seed)
        self.unrec = self._entry() == "unrec"
        walk = self._walk()
        entry = ENTRY_UNREC if self.unrec else TEST
        self.required_evidence = EVIDENCE_UNREC if self.unrec else EVIDENCE_HOST
        if walk is not None:
            entry = f"{TEST}_host_walk{walk}"
            self.required_evidence = EVIDENCE_WALK[walk]
        shard = sep_shard(self, SHARD_EVIDENCE_UNREC) if self.unrec else None
        self.chk = SepChkLog(self, entry, seed)
        self.plan = pl.draw_plan(seed)
        pl.check_plan(self.plan)
        walk_points = self._walk_points(walk) if walk is not None else []
        if walk is None:
            for line in pl.draw_lines(self.plan):
                self.logger.info("INFO-%s", line)
        self.logger.info("INFO-ROM-BUILD km_boot_wipe=0 km_unrec_wipe=%d", int(self.unrec))
        self.logger.info(
            "INFO-ENTRY entry=%s legs selected by +km_rom_hex (%s)",
            "HOST-UNREC" if self.unrec else "HOST",
            IMAGE_UNREC if self.unrec else IMAGE_HOST,
        )
        if walk is not None:
            self.logger.info(
                "INFO-WALK walk=%d clean_n=%d fixed points in place of the HOST points: %s",
                walk,
                WALK_CLEAN_N,
                ",".join(name for name, _ in walk_points),
            )

        self.period_ps = self._whole_ps(self.cfg.sys_clk_period_ns, "clk_i period")
        self.aes_first_clk: int | None = None
        self.aes_w_clk: int | None = None
        self.ek: list[int] | None = None
        self.sk_pending = False
        self.sk_valid_pending = 0
        self.fresh = False
        self.resp_next = 0
        self.w_ref = 0

        await self._bring_up()
        clean_n = self.plan.max_parity_n if walk is None else WALK_CLEAN_N
        await self._clean_run(clean_n, None, "clean_boot")  # step 2
        if self.unrec:
            for name, point in self._unrec_points():
                if shard is None or name in SHARD_POINTS_UNREC[shard]:
                    await point()
        elif walk is not None:
            for _name, point in walk_points:
                await point()
        else:
            await self._real_wipe_point()  # steps 3 to 9
            await self._drbg_stall_point()  # step 21
            await self._keypath_point()  # step 22
        await self._fresh("end of leaf")  # step 23: km_sw_rst_n ends high
        await self._graded(False)
        await self.stop_fifo_drain()
        self.chk.finish()

    def _unrec_points(self) -> list[tuple[str, Callable[[], Awaitable[None]]]]:
        """The HOST-UNREC points in leaf order, named as in SHARD_POINTS_UNREC."""
        p = self.plan
        points: list[tuple[str, Callable[[], Awaitable[None]]]] = [
            ("real_wipe", self._real_wipe_point)  # steps 3 to 9
        ]
        # Steps 10, 11 and 12.
        points += [
            (f"single{i}", partial(self._irqset_point, (n,))) for i, n in enumerate(p.singles)
        ]
        points += [(f"multi{i}", partial(self._irqset_point, ns)) for i, ns in enumerate(p.multis)]
        points += [(f"parity{i}", partial(self._parity_point, *c)) for i, c in enumerate(p.parity)]
        points.append(("keycrc", self._keycrc_leg))  # steps 13 to 18
        points += [
            ("cpu0", partial(self._cpu_point, 2, None)),  # step 19
            ("cpu1", partial(self._cpu_point, 1, None)),
            ("cpu2", partial(self._cpu_point, 2, p.cpu_src)),
        ]
        points.append(("mainctx", self._mainctx_point))  # step 20, after every other fatal point
        names = [name for name, _ in points]
        mapped = [name for group in SHARD_POINTS_UNREC.values() for name in group]
        if sorted(mapped) != sorted(names):
            raise AssertionError(f"shard map {sorted(mapped)} is not the point list {names}")
        return points

    def _entry(self) -> str:
        arg = cocotb.plusargs.get("km_rom_hex")
        name = Path(arg).name if isinstance(arg, str) else None
        if name == IMAGE_UNREC:
            return "unrec"
        if name == IMAGE_HOST:
            return "host"
        raise AssertionError(
            f"{TEST}: +km_rom_hex={arg!r}; the entry needs {IMAGE_HOST} (HOST) or "
            f"{IMAGE_UNREC} (HOST-UNREC)"
        )

    def _walk(self) -> int | None:
        """The ``+km_host_walk`` entry, or None. A walk runs on the HOST image only."""
        raw = cocotb.plusargs.get("km_host_walk")
        if raw is None:
            return None
        try:
            walk = int(raw) if isinstance(raw, str) else None
        except ValueError:
            walk = None
        if walk not in EVIDENCE_WALK or self.unrec:
            raise AssertionError(
                f"+km_host_walk={raw!r}: the walks are {sorted(EVIDENCE_WALK)}, on {IMAGE_HOST} only"
            )
        return walk

    def _walk_points(self, walk: int) -> list[tuple[str, Callable[[], Awaitable[None]]]]:
        """The fixed points of a HOST walk, named as in the INFO-WALK line."""
        if walk in WALK_PARITY:
            return [
                (f"parity_{pl.MEM_NAME[m]}{lane}", partial(self._parity_point, m, lane, n))
                for m, lane, n in WALK_PARITY[walk]
            ]
        for names in WALK_IRQSET[walk]:
            if pl.first_source(names) != names[0]:
                raise AssertionError(f"walk set {names}: {names[0]} is not its first source")
        points = [
            ("irqset_" + "+".join(names), partial(self._irqset_point, names, walk=True))
            for names in WALK_IRQSET[walk]
        ]
        points += [
            (f"cpu_lines{mask:02b}+{src}", partial(self._cpu_point, line, src, mask))
            for line, src, mask in WALK_CPU.get(walk, ())
        ]
        return points

    async def _bring_up(self) -> None:
        """Step 1: PROD image, real sense, entropy, engines idle, KM release."""
        image = self.select_efuse_image(lc_raw=LC_PROD)
        self.write_efuse_image(image)
        await self.bring_up_no_cpu(park=("otbn", "aes", "hmac", "kmac"))
        if getattr(self, "swrst", None) is None:
            self.swrst = SepSwReset(self)
        self.suppress_host_axi_transaction_info()
        self.km = SepKmMailbox(self)
        self.aes = SepAes(self)
        self.hmac = SepHmac(self)
        self.kem = SepAbrMlkem(self)
        self.bus = _KeyBus(self)
        await self.bring_up_entropy(strict=True, score_km="observe")
        assert await self.wait_genbits(), "CSRNG CTR_DRBG never produced genbits"
        self.start_fifo_drain(log_batches=False)
        # A key write to an engine held in its SW_RESET_N reset ends in SLVERR,
        # which the KM reports as fatal, so every engine is out of reset first.
        await self.swrst.release("aes", "hmac", "kmac", "otbn")
        await self.aes.wait_idle("post-release")
        await self.hmac.wait_idle("post-release")
        await SepKmac(self).wait_idle("post-release")
        await SepOtbn(self).wait_idle("post-release")
        held = [
            n
            for n in SW_RESET_N_BIT
            if n != "km" and not (self.swrst.value >> SW_RESET_N_BIT[n]) & 1
        ]
        assert not held, f"precondition: engines held in SW_RESET_N reset: {held}"
        await self._wait_sep_reset_release()
        await self.swrst.release("km")
        await self._wait_ready("cold reset")
        await self._graded(True)

    # ================================================================ probes
    def _cyc(self) -> int:
        return int(get_sim_time("ps")) // self.period_ps

    def _b30(self) -> int:
        vec = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << KM_UNREC_BIT)
        return (vec >> KM_UNREC_BIT) & 1

    def _kv(self) -> int:
        return self.rd_known(cocotb.top.km_engine_key_valid_o)

    def _sk(self) -> int:
        return self.rd_known(cocotb.top.km_abr_sk_valid_o)

    def _wr_count(self) -> int:
        return self.rd_known(cocotb.top.km_sram_write_count_o)

    def _reads(self) -> tuple[int, int]:
        """(ROM reads, SRAM reads) since the bench reset (KM-COUNT)."""
        top = cocotb.top
        rom = self.rd_known(top.km_rom_req_count_o)
        sram = self.rd_known(top.km_sram_req_count_o) - self.rd_known(top.km_sram_write_count_o)
        return rom, sram

    def _csr_status(self) -> int:
        # An X bit fails the leaf: a graded 0 must be a driven 0.
        return self.rd_known(cocotb.top.km_csr_irq_status_o)

    def _kpv(self) -> tuple[int, int, int]:
        """KM-KPV: (non-zero words, unknown words, non-zero or unknown CTRL)."""
        top = cocotb.top
        nz, unk = _word_counts(_bitstr(top.km_kpv_words_o), pl.KPV_WORDS, 32)
        cnz, cunk = _word_counts(_bitstr(top.km_kpv_ctrl_o), pl.SLOTS, 4)
        return nz, unk, cnz + cunk

    def _ctrl_slots(self) -> list[int]:
        v = self.rd_known(cocotb.top.km_kpv_ctrl_o)
        return [(v >> (4 * s)) & 0xF for s in range(pl.SLOTS)]

    async def _graded(self, on: bool) -> None:
        # The gate is a signal write, which cocotb refuses in the ReadOnly phase.
        await RisingEdge(cocotb.top.clk_i)
        if on:
            open_graded_window(TEST, self.logger)
        else:
            close_graded_window(self.logger)

    # ================================================================ transport
    async def _status(self) -> int:
        return await self.km.read_status()

    async def _in_depth(self) -> int:
        return (await self._status() >> KM_STATUS_INBOUND_DEPTH_LSB) & KM_STATUS_INBOUND_DEPTH_MASK

    async def _out_depth(self) -> int:
        return (
            await self._status() >> KM_STATUS_OUTBOUND_DEPTH_LSB
        ) & KM_STATUS_OUTBOUND_DEPTH_MASK

    async def _post(self, words: list[int]) -> None:
        """Write ``words`` to SEP_WRITE_DATA, the separator on the last word.

        The writer waits for space in the 16-word inbound FIFO, so a frame or an
        image longer than the FIFO never overflows it.
        """
        i = 0
        while i < len(words):
            for _ in range(INBOUND_POLLS):
                depth = await self._in_depth()
                if depth < KM_MBOX_DEPTH:
                    break
                await ClockCycles(cocotb.top.clk_i, POLL)
            else:
                raise AssertionError(
                    f"the inbound FIFO stayed full for {INBOUND_POLLS} polls at word {i} "
                    f"of {len(words)}"
                )
            for _ in range(KM_MBOX_DEPTH - depth):
                if i == len(words) - 1:
                    await self.km.post_raw_words([words[i]])
                else:
                    resp = await self.km.write_data_raw(words[i])
                    if resp != RESP_OKAY:
                        raise AssertionError(f"SEP_WRITE_DATA write {i} answered resp={resp}")
                i += 1
                if i == len(words):
                    break

    async def _send(self, cmd_id: int, payload: list[int], *, seq: int | None = None) -> int:
        """Post one well-formed command frame. A given ``seq`` leaves the host counter."""
        use = self.km.seq_num if seq is None else seq & 0xFF
        await self._post(self.km.build_frame(cmd_id, use, payload))
        if seq is None:
            self.km.seq_num = (self.km.seq_num + 1) & 0xFF
        return use

    async def _read_word(self, polls: int) -> int | None:
        for _ in range(polls):
            if not (await self._status() & (1 << KM_STATUS_OUTBOUND_EMPTY)):
                resp, data = await self.km.read_data_raw()
                if resp != RESP_OKAY:
                    raise AssertionError(f"SEP_READ_DATA read answered resp={resp}")
                return data
            await ClockCycles(cocotb.top.clk_i, POLL)
        return None

    async def _read_frame(self, polls: int = FRAME_POLLS) -> _Frame | None:
        """One response frame, or None if no word arrives within ``polls`` polls."""
        first = await self._read_word(polls)
        if first is None:
            return None
        words = [first]
        while not (await self._status() & (1 << KM_STATUS_OUTBOUND_SEPARATOR)):
            if len(words) >= 32:
                return _Frame(words, bad=True)
            w = await self._read_word(FRAME_POLLS)
            if w is None:
                return _Frame(words, bad=True)
            words.append(w)
        fr = _Frame(words)
        exp_crc = crc8_rohc(bytes([fr.seq, fr.resp_id, fr.payload_len]))
        exp_len = 1 + fr.payload_len + (1 if fr.payload_len else 0)
        bad = ((first >> 24) & 0xFF) != exp_crc or len(words) != exp_len
        if not bad and fr.payload_len:
            body = b"".join(w.to_bytes(4, "little") for w in fr.payload)
            bad = words[-1] != crc32c(body)
        fr.bad = bad
        return fr

    async def _drain(self) -> list[_Frame]:
        """Every frame in the outbound FIFO now."""
        out: list[_Frame] = []
        while not (await self._status() & (1 << KM_STATUS_OUTBOUND_EMPTY)):
            fr = await self._read_frame(1)
            if fr is None:
                break
            out.append(fr)
            if len(out) > 32:
                raise AssertionError("more than 32 frames in the outbound FIFO")
        return out

    async def _cmd_frames(
        self, cmd_id: int, payload: list[int], *, seq: int | None = None, track: bool = True
    ) -> tuple[int, list[_Frame]]:
        """Send one command; return its sequence and the frames up to its RESP_CMD.

        RESP_ABR_SHARED_KEY_READY frames are logged and skipped. With ``track``
        the response sequence numbers must follow the frames read since the
        boot (firmware.adoc, "Command Message Reference").
        """
        sent = await self._send(cmd_id, payload, seq=seq)
        frames: list[_Frame] = []
        while True:
            fr = await self._read_frame(FRAME_POLLS)
            if fr is None:
                raise AssertionError(
                    f"no response frame to command 0x{cmd_id:02x} seq {sent} within "
                    f"{FRAME_POLLS} polls (frames so far {_ids(frames)})"
                )
            if fr.bad:
                raise AssertionError(f"malformed response frame {fr.text()}")
            if track and fr.seq != self.resp_next:
                raise AssertionError(
                    f"response sequence {fr.seq}, expected {self.resp_next} ({fr.text()})"
                )
            self.resp_next = (fr.seq + 1) & 0xFF
            if fr.resp_id == KM_RESP_ABR_SHARED_KEY_READY:
                self._sk_ready_frame(fr, f"cmd_{_h2(cmd_id)}")
                continue
            frames.append(fr)
            code, _arg = fr.resp_cmd(cmd_id, sent)
            if code is not None:
                return sent, frames
            if len(frames) >= 4:
                raise AssertionError(
                    f"command 0x{cmd_id:02x}: no RESP_CMD echo in {[f.text() for f in frames]}"
                )

    def _sk_ready_frame(self, fr: _Frame, after: str) -> None:
        """CHK-SK-READY-FRAME: RESP_ABR_SHARED_KEY_READY has no payload.

        firmware.adoc, "0x56 - RESP_ABR_SHARED_KEY_READY": "This message has no
        payload."
        """
        self.chk.ok(
            "SK-READY-FRAME",
            fr.payload_len == 0 and len(fr.words) == 1,
            after=after,
            payload_len=fr.payload_len,
            words=len(fr.words),
            frame=fr.text(),
            sk_valid=self._sk(),
        )

    async def _cmd(self, cmd_id: int, payload: list[int]) -> tuple[int, int | None, _Frame]:
        """One command whose only frame is its RESP_CMD; (code, argument, frame)."""
        sent, frames = await self._cmd_frames(cmd_id, payload)
        if len(frames) != 1:
            raise AssertionError(
                f"command 0x{cmd_id:02x}: frames {[f.text() for f in frames]} before its RESP_CMD"
            )
        code, arg = frames[0].resp_cmd(cmd_id, sent)
        return code, arg, frames[0]

    async def _load(self, words, dest: int) -> int:
        code, arg, _ = await self._cmd(KM_CMD_KEY_LOAD, [len(words) - 1, dest, *words])
        if code != KM_RC_SUCCESS or arg is None or not arg & 0xFF:
            raise AssertionError(
                f"precondition: CMD_KEY_LOAD of {len(words)} words dest={_h2(dest)} "
                f"code={code} arg={_hx(arg)}"
            )
        return arg & 0xFF

    async def _transfer_pre(self, handle: int, dest: int) -> None:
        code, arg, _ = await self._cmd(KM_CMD_KEY_TRANSFER, [handle, dest])
        if code != KM_RC_SUCCESS or arg is None or (arg & 0xFFFF) != (handle | (dest << 8)):
            raise AssertionError(
                f"precondition: CMD_KEY_TRANSFER handle={_h2(handle)} dest={_h2(dest)} "
                f"code={code} arg={_hx(arg)}"
            )

    # ================================================================ resets
    async def _wait_sep_reset_release(self) -> None:
        for _ in range(SEP_RESET_BOUND):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            if self.rd(cocotb.top.dbg_sep_reset_n_o, allow_unknown=True):
                return
        raise AssertionError(
            f"dbg_sep_reset_n_o did not read 1 within {SEP_RESET_BOUND} clocks; the KM "
            "release would be lost"
        )

    async def _wait_ready(self, after: str) -> _Frame:
        fr = await self._read_frame(READY_POLLS)
        if fr is None:
            raise AssertionError(
                f"KM never announced RESP_KM_READY after {after} within {READY_POLLS} polls. "
                f"{self.km._km_boot_evidence()}"
            )
        if fr.bad or fr.resp_id != KM_RESP_KM_READY or fr.seq != 0:
            raise AssertionError(f"after {after}: expected RESP_KM_READY seq 0, got {fr.text()}")
        self.resp_next = 1
        self.fresh = True
        return fr

    async def _boot(self, after: str, *, restore: bool = True, parked=None) -> _Frame:
        """Warm reset: SW_RESET_N bit 0 low, then high, the other bits at 1."""
        await self._graded(False)
        others = [n for n in SW_RESET_N_BIT if n != "km"]
        held = [n for n in others if not (self.swrst.value >> SW_RESET_N_BIT[n]) & 1]
        assert not held, f"precondition: SW_RESET_N holds {held} at a KM warm reset"
        await self.swrst.park("km")
        if parked is not None:
            await parked()
        await self.swrst.release("km")
        self.km.reset_host_seq()
        ready = await self._wait_ready(after)
        if self.sk_pending:
            await self._sk_flush(after)
        await self._graded(True)
        if restore:
            await self._restore(after)
        return ready

    async def _fresh(self, why: str) -> None:
        """A warm boot unless the KM booted since the last point."""
        if not self.fresh:
            await self._boot(why)
        self.fresh = False

    async def _sk_flush(self, after: str) -> None:
        """CHK-SK-AFTER-BOOT: the fatal point wiped the pending ABR shared key.

        Every point that leaves a shared key pending ends in a wipe event, whose
        pulse clears the ML-KEM shared key and its KEY_VALID (architecture.adoc,
        "Wipe State"); CMD_ABR_SK_TRANSFER then returns failure with no return
        argument (firmware.adoc, "CMD_ABR_SK_TRANSFER").
        """
        sk_valid = self._sk()
        code, arg, _ = await self._cmd(KM_CMD_ABR_SK_TRANSFER, [MSG_MASK])
        self.chk.ok(
            "SK-AFTER-BOOT",
            self.sk_valid_pending == 1 and sk_valid == 0 and code == KM_RC_FAILURE and arg is None,
            after=after,
            control_sk_valid_pending=self.sk_valid_pending,
            sk_valid=sk_valid,
            code=code,
            arg=_hx(arg),
        )
        self.sk_pending = False

    async def _restore(self, after: str) -> None:
        """CHK-RESTORE (control): CMD_STAT succeeds with status 0 and bit 30 reads 0."""
        code, arg, _ = await self._cmd(KM_CMD_STAT, [])
        b = self._b30()
        ok = code == KM_RC_SUCCESS and arg is not None and (arg & 1) == 0 and b == 0
        self.chk.ok("RESTORE", ok, control=1, after=after, stat=_hx(arg), err_o=b)

    # ================================================================ witnesses
    async def _aes_reset(self) -> None:
        await self.swrst.park("aes")
        await self.swrst.release("aes")
        await self.aes.wait_idle("post-witness-reset")

    async def _aes_read(self, key, step: str, expect_key: bool = True) -> str:
        """AES witness: ``key``, ``none`` or ``other``. Resets the AES after a non-key result.

        With ``expect_key`` False the wipe has cleared the sideload KEY_VALID, so
        the result is ``none``: no OUTPUT_VALID within ``aes_w_clk``. Its control
        CTRL-AES-NOKEY-INPUT requires every STATUS sample after the DATA_IN
        writes to read INPUT_READY = 0: the block landed and was not loaded.
        """
        golden = aes256_ecb_encrypt_words(list(key[:WITNESS_WORDS]), list(AES_PT))
        await self.aes.configure_ecb_enc_256(sideload=True)
        await self.aes.trigger_prng_reseed()
        await self.aes.start_block_no_wait(list(AES_PT))
        t0 = self._cyc()
        first = self.aes_first_clk is None
        dur = None
        samples = in_ready = 0
        while True:
            st = await self.aes._rd(AES_STATUS)
            samples += 1
            in_ready += bool(st & (1 << AES_STATUS_INPUT_READY))
            el = self._cyc() - t0
            if st & (1 << AES_STATUS_OUTPUT_VALID):
                dur = el
                break
            if first and el > AES_FIRST_BOUND:
                raise AssertionError(
                    f"AES witness ({step}): the first AES read of the leaf gave no output "
                    f"within {AES_FIRST_BOUND} clocks"
                )
            if not first and el > self.aes_w_clk:
                break
            await ClockCycles(cocotb.top.clk_i, AES_POLL_GAP)
        out = await self.aes.read_data_out() if dur is not None else None
        if first:
            self.aes_first_clk = dur
            self.aes_w_clk = W_FACTOR * dur
            self.logger.info(
                "INFO-AES-REF aes_first_clk=%d aes_w_clk=%d step=%s", dur, self.aes_w_clk, step
            )
        if out is None:
            state = "none"
        else:
            state = "key" if out == golden else "other"
        output = "none" if out is None else "0x" + "".join(f"{w:08x}" for w in out)
        if not expect_key:
            self.chk.ctrl(
                "AES-NOKEY-INPUT",
                samples > 0 and in_ready == 0,
                step=step,
                samples=samples,
                input_ready_samples=in_ready,
            )
        elif state != "key":
            self.chk.info(
                "AES-OTHER",
                step=step,
                output=output,
                aes_w_clk=self.aes_w_clk,
                graded_by="CHK-SHRED-WITNESS" if self.unrec else "CHK-NOSHRED-HOST-AES",
            )
        if state != "key":
            await self._aes_reset()
        return state

    async def _hmac_read(self, key, msg) -> str:
        """HMAC witness: ``key``, ``nokey`` or ``other``."""
        await self.hmac.write_key(list(pl.HMAC_SW_KEY))
        await self.hmac.configure_keyed_256()
        digest = await self.hmac.run_keyed_mac(list(msg))
        g_sw = hmac_sha256_words(list(pl.HMAC_SW_KEY), list(msg), key_word_rev=False, key_be=True)
        g_key = hmac_sha256_words(list(key[:WITNESS_WORDS]), list(msg))
        if g_key == g_sw:
            raise AssertionError("test construction error: key golden equals the SW-key golden")
        if digest == g_key:
            return "key"
        if digest == g_sw:
            return "nokey"
        self.chk.info(
            "HMAC-DIGEST",
            digest=[_hx(w) for w in digest],
            graded_by="CHK-SHRED-WITNESS" if self.unrec else "CHK-NOSHRED-HOST",
        )
        return "other"

    # ================================================================ ML-KEM
    async def _kem_wait(self, mask: int, expect: int, what: str) -> int:
        for _ in range(KEM_POLLS):
            st = await self.kem.rd32(MLKEM_STATUS)
            if st & KEM_ST_ERROR:
                raise AssertionError(f"precondition: {what}: ML-KEM STATUS.ERROR (0x{st:08x})")
            if (st & mask) == expect:
                return st
            await ClockCycles(cocotb.top.clk_i, KEM_GAP)
        raise AssertionError(f"precondition: {what}: ML-KEM STATUS never 0x{expect:x}")

    async def _kem_keygen(self) -> list[int]:
        """Register KEYGEN of the directed seed; returns the encapsulation key."""
        await self._kem_wait(KEM_ST_READY, KEM_ST_READY, "keygen READY")
        await self.kem.write_words(MLKEM_SEED_D, list(_KEM_D))
        await self.kem.write_words(MLKEM_SEED_Z, list(_KEM_Z))
        await self.kem.wr32(MLKEM_CTRL, KEM_CMD_KEYGEN)
        await self._kem_wait(KEM_ST_VALID, KEM_ST_VALID, "keygen VALID")
        ek = await self.kem.read_words(MLKEM_ENCAPS_KEY, KEM_EK_WORDS)
        if not any(ek):
            raise AssertionError("precondition: the ML-KEM encapsulation key reads all zero")
        await self.kem.wr32(MLKEM_CTRL, KEM_CTRL_ZEROIZE)
        await self._kem_wait(KEM_ST_VALID, 0, "zeroize VALID clear")
        return ek

    async def _kem_encaps_pending(self, ek: list[int]) -> None:
        """ENCAPS with the message from the KM message bank and the shared key
        written back to the KM; then read RESP_ABR_SHARED_KEY_READY.

        The VALID of an earlier operation is cleared first, so the VALID wait
        below belongs to this encapsulation. The HOST entry grades the frame
        order (CHK-SK-READY-ORDER); the HOST-UNREC entry takes the frame as a
        precondition.
        """
        if await self.kem.rd32(MLKEM_STATUS) & KEM_ST_VALID:
            await self.kem.wr32(MLKEM_CTRL, KEM_CTRL_ZEROIZE)
            await self._kem_wait(KEM_ST_VALID, 0, "zeroize VALID clear")
        await self._kem_wait(KEM_ST_READY, KEM_ST_READY, "encaps READY")
        await self.kem.wr32(MLKEM_KV_MSG_RD_CTRL, KV_READ_EN)
        await self.kem.wr32(MLKEM_KV_SK_WR_CTRL, KV_WRITE_EN)
        await self.kem.write_words(MLKEM_ENCAPS_KEY, list(ek))
        if not self.unrec:
            empty_pre = (await self._status() >> KM_STATUS_OUTBOUND_EMPTY) & 1
        await self.kem.wr32(MLKEM_CTRL, KEM_CMD_ENCAPS)
        await self._kem_wait(KEM_ST_VALID, KEM_ST_VALID, "encaps VALID")
        fr = await self._read_frame(FRAME_POLLS)
        if not self.unrec:
            self._sk_ready_order(fr, empty_pre)
        if fr is None or fr.bad or fr.resp_id != KM_RESP_ABR_SHARED_KEY_READY:
            raise AssertionError(
                "precondition: no RESP_ABR_SHARED_KEY_READY after the encapsulation "
                f"({'none' if fr is None else fr.text()})"
            )
        if fr.seq != self.resp_next:
            raise AssertionError(f"response sequence {fr.seq}, expected {self.resp_next}")
        self.resp_next = (fr.seq + 1) & 0xFF
        self.sk_pending = True
        self.sk_valid_pending = self._sk()
        self._sk_ready_frame(fr, "encaps")

    def _sk_ready_order(self, fr: _Frame | None, empty_pre: int) -> None:
        """CHK-SK-READY-ORDER: the encapsulation is followed by the notification.

        firmware.adoc, "0x56 - RESP_ABR_SHARED_KEY_READY": the KM emits it from
        its main loop after the shared-key interrupt fires; "Main Event Loop":
        the loop samples the pending-notify flag and sends the message. With
        the outbound FIFO empty before the ENCAPS command, the next frame is
        that message at the next response sequence number.
        """
        sk = self._sk()
        ok = (
            empty_pre == 1
            and fr is not None
            and not fr.bad
            and fr.resp_id == KM_RESP_ABR_SHARED_KEY_READY
            and fr.seq == self.resp_next
            and sk == 1
        )
        self.chk.ok(
            "SK-READY-ORDER",
            ok,
            contract=(
                "key_manager/doc/firmware.adoc:940-942(0x56_RESP_ABR_SHARED_KEY_READY),"
                ":1958-1961(Main_Event_Loop)"
            ),
            outbound_empty_pre=empty_pre,
            exp_outbound_empty_pre=1,
            resp_id="none" if fr is None else _h2(fr.resp_id),
            exp_resp_id=_h2(KM_RESP_ABR_SHARED_KEY_READY),
            seq="none" if fr is None else fr.seq,
            exp_seq=self.resp_next,
            bad="none" if fr is None else int(fr.bad),
            sk_valid=sk,
            exp_sk_valid=1,
        )

    # ================================================================ fatal plumbing
    async def _wipe_write(self, value: int) -> None:
        mask = SEP_CPU_CTRL.field_mask("KM_WIPE_CTRL", "wipe_state")
        await self._cpu_ctrl_wr("KM_WIPE_CTRL", mask if value else 0)

    async def _cpu_ctrl_wr(self, reg: str, value: int) -> None:
        addr = SEP_CPU_CTRL.addr(reg)
        seq = SepAxiAccessSeq(f"wr_{reg}", op=SepAxiOp.WRITE, addr=addr, wdata=value, size=2)
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"{reg} write @0x{addr:08x} not OKAY")

    async def _cpu_ctrl_rd(self, reg: str) -> int:
        addr = SEP_CPU_CTRL.addr(reg)
        seq = SepAxiAccessSeq(f"rd_{reg}", op=SepAxiOp.READ, addr=addr, size=2)
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"{reg} read @0x{addr:08x} not OKAY")
        return seq.rdata & 0xFFFF_FFFF

    async def _wait_rise(self, watch: _FatalWatch, what: str, bound: int = RISE_BOUND) -> bool:
        for _ in range(bound // 64):
            if watch.rise is not None:
                return True
            await ClockCycles(cocotb.top.clk_i, 64)
        if watch.rise is None:
            self.logger.error(
                "%s: PIC bit 30 did not rise within %d clocks of the injection", what, bound
            )
            return False
        return True

    async def _trap_window(self, w_clk: int, point: str) -> tuple[int, int, list[_Frame]]:
        """Send CMD_STAT, then sample bit 30 20 times over ``w_clk`` clocks and
        read every frame that arrives. Returns (high samples, RESP_CMD frames, frames).

        Control: the halted core does not read the inbound FIFO, and the posted
        frame raises the inbound depth. A CMD_STAT without an answer is then a
        held core and not a lost post.
        """
        frame_words = len(self.km.build_frame(KM_CMD_STAT, self.km.seq_num, []))
        before = await self._in_depth()
        await self._send(KM_CMD_STAT, [])
        after = await self._in_depth()
        self.chk.ctrl(
            "TRAP-STAT-QUEUED",
            after > before,
            point=point,
            in_depth_before=before,
            in_depth_after=after,
            frame_words=frame_words,
        )
        step = max(1, w_clk // TRAP_SAMPLES)
        high = 0
        frames: list[_Frame] = []
        for _ in range(TRAP_SAMPLES):
            await ClockCycles(cocotb.top.clk_i, step)
            await ReadOnly()
            high += self._b30()
            await RisingEdge(cocotb.top.clk_i)
            frames += await self._drain()
        answered = sum(1 for f in frames if f.resp_id == KM_RESP_CMD)
        return high, answered, frames

    async def _settle(self, stat_clk: int) -> None:
        """Wait until the outbound depth stops changing (the KM queued its responses)."""
        prev, stable = -1, 0
        for _ in range(SETTLE_POLLS):
            d = await self._out_depth()
            stable = stable + 1 if d == prev else 0
            if stable >= SETTLE_STABLE:
                return
            prev = d
            await ClockCycles(cocotb.top.clk_i, max(64, stat_clk // 2))
        self.logger.info("INFO-SETTLE outbound depth did not settle; the quiet control decides")

    # ================================================================ precondition
    async def _precondition(self, witness: bool, point: str) -> _Pre:
        """Steps 3 and 4: keys in V, a pending shared key, r unread responses, quiet."""
        p = self.plan
        for key in p.transfer_order():
            handle = await self._load(key.words, key.dest)
            await self._transfer_pre(handle, key.dest)
        if self.ek is None:
            self.ek = await self._kem_keygen()
        await self._kem_encaps_pending(self.ek)
        hmac = aes = None
        if witness:
            hmac = await self._hmac_read(p.keys[0].words, HMAC_MSG)
            aes = await self._aes_read(p.keys[0].words, "pre_wipe")
        t0 = self._cyc()
        code, _, _ = await self._cmd(KM_CMD_STAT, [])
        stat_clk = self._cyc() - t0
        for _ in range(p.r):
            await self._send(KM_CMD_STAT, [])
        pre = _Pre(
            keyvalid=self._kv(),
            shared=self._sk(),
            kpv_words_nonzero=self._kpv()[0],
            stat_clk=stat_clk,
            stat_ok=code == KM_RC_SUCCESS,
            hmac=hmac,
            aes=aes,
        )
        # firmware.adoc:504-506,1813: a successful transfer sets key_valid of each
        # returned engine; only a shred or a wipe clears it, and neither runs before
        # this sample. The bit order of km_engine_key_valid_o is the request mask.
        self.chk.ok(
            "PRE-KEYVALID",
            pre.keyvalid == p.v,
            keyvalid=_h2(pre.keyvalid),
            v=_h2(p.v),
        )
        graded_by = "CHK-SHRED-FIRST" if self.unrec else "CHK-SHRED-FIRST-HOST"
        if point != "real_wipe":
            graded_by += ",CHK-KPV-TRAP"
        self.logger.info(
            "INFO-PRE-STATE shared=%d kpv_words_nonzero=%d ctrl_stat_clk=%d r=%d graded_by=%s",
            pre.shared,
            pre.kpv_words_nonzero,
            stat_clk,
            p.r,
            graded_by,
        )
        # Step 4: the quiet window, w_clk = 10 x ctrl_stat_clk of this point.
        await self._settle(stat_clk)
        pre.w_clk = QUIET_FACTOR * stat_clk
        self.w_ref = pre.w_clk
        pre.wr_start = self._wr_count()
        for _ in range(pre.w_clk):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            pre.quiet_high += self._b30()
        await RisingEdge(cocotb.top.clk_i)
        pre.wr_end = self._wr_count()
        pre.depth = await self._out_depth()
        state = {"out_depth": pre.depth, "sram_writes": f"{pre.wr_start}->{pre.wr_end}"}
        graded = {}
        if point == "real_wipe":
            graded_by = ["CHK-FATAL-WIPE", "CHK-TRAP-HELD", "CHK-FLUSH-FIRST"]
            graded["out_depth"] = state.pop("out_depth")
            if self.unrec:
                graded_by.append("CHK-SRAM-SHRED")
                graded["sram_writes"] = state.pop("sram_writes")
        else:
            graded_by = ["CHK-FATAL-SET"]
        self.chk.info(
            "QUIET-WINDOW",
            point=point,
            w_clk=pre.w_clk,
            ctrl_stat_clk=stat_clk,
            pic30_high=pre.quiet_high,
            **graded,
            graded_by=graded_by,
        )
        if state:
            self.chk.info("QUIET-WINDOW-STATE", point=point, **state)
        return pre

    def _shred_first(self, pre: _Pre, watch: _FatalWatch, point: str) -> None:
        f = watch.first
        kv_at = None if f is None else f["keyvalid"]
        sk_at = None if f is None else f["shared"]
        fields = dict(
            point=point,
            keyvalid_before=_h2(pre.keyvalid),
            shared_before=pre.shared,
            keyvalid_at_report="none" if kv_at is None else _h2(kv_at),
            shared_zero=int(sk_at == 0),
            kv_unknown="none" if f is None else f["kv_unknown"],
            kpv_words_nonzero_logged="none" if f is None else f["kpv_words_nonzero"],
            kpv_ctrl_nonzero_logged="none" if f is None else f["kpv_ctrl_nonzero"],
        )
        # Control: the pre-state record holds keys and a pending shared key,
        # so a clear sample at the fault word is a change.
        ok = (
            pre.keyvalid != 0
            and pre.shared == 1
            and f is not None
            and kv_at == 0
            and not f["kv_unknown"]
            and not f["sk_unknown"]
            and sk_at == 0
        )
        if self.unrec:
            # The real-wipe point is a control: its wipe pulse clears the keys
            # in hardware before the report (architecture.adoc, "Wipe State").
            if point == "real_wipe":
                fields["control"] = 1
            self.chk.ok("SHRED-FIRST", ok, **fields)
        else:
            # With the ROM wipe off, the wipe pulse alone clears every bank
            # key_valid and the shared key (architecture.adoc, "Wipe State").
            self.chk.ok("SHRED-FIRST-HOST", ok, km_unrec_wipe=0, **fields)

    # ================================================================ step 2 and twins
    async def _clean_run(self, n: int, mem: int | None, label: str) -> None:
        """CHK-PARITY-CLEAN: CMD_STAT traffic to ``n`` reads with no fault, each answered.

        The run follows the first CMD_STAT of the boot. ``mem`` None runs both
        memories to ``n`` reads; otherwise the memory of a parity point.
        """
        if label == "clean_boot":
            code, arg, _ = await self._cmd(KM_CMD_STAT, [])
            if code != KM_RC_SUCCESS or arg is None or arg & 1:
                raise AssertionError(f"clean boot: CMD_STAT code={code} arg={_hx(arg)}")
        rom0, sram0 = self._reads()
        faults = 0
        stats = 0
        answered = 0
        rom_d = sram_d = 0
        while stats < CLEAN_STATS:
            rom1, sram1 = self._reads()
            rom_d, sram_d = rom1 - rom0, sram1 - sram0
            need = (rom_d < n or sram_d < n) if mem is None else ((rom_d, sram_d)[mem] < n)
            if not need:
                break
            sent = await self._send(KM_CMD_STAT, [])
            stats += 1
            got = False
            for _ in range(4):
                fr = await self._read_frame(FRAME_POLLS)
                if fr is None:
                    break
                in_seq = fr.seq == self.resp_next
                self.resp_next = (fr.seq + 1) & 0xFF
                if fr.resp_id in (KM_RESP_RECOVERABLE_FAULT, KM_RESP_UNRECOVERABLE_FAULT):
                    faults += 1
                    continue
                code = fr.resp_cmd(KM_CMD_STAT, sent)[0]
                if code is not None:
                    got = True
                    answered += in_seq and code == KM_RC_SUCCESS
                    break
            if not got:
                break
        rom1, sram1 = self._reads()
        rom_d, sram_d = rom1 - rom0, sram1 - sram0
        b = self._b30()
        reached = (rom_d >= n and sram_d >= n) if mem is None else ((rom_d, sram_d)[mem] >= n)
        self.chk.ok(
            "PARITY-CLEAN",
            reached and b == 0 and faults == 0 and answered == stats,
            run=label,
            reads=n,
            mem="both" if mem is None else pl.MEM_NAME[mem],
            rom_reads=rom_d,
            sram_reads=sram_d,
            stats=stats,
            answered=answered,
            err_o=b,
            frames=faults,
        )

    # ================================================================ steps 3 to 9
    async def _real_wipe_point(self) -> None:
        p = self.plan
        self.fresh = False
        pre = await self._precondition(witness=True, point="real_wipe")
        status_before = self._csr_status()
        wr_base = self._wr_count()  # step 5
        depth_before = pre.depth
        watch = _FatalWatch(self)
        watch.start()
        await self._wipe_write(1)
        await ClockCycles(cocotb.top.clk_i, p.wipe_w)
        await self._wipe_write(0)
        rose = await self._wait_rise(watch, "real wipe")  # step 6
        frames = await self._drain()
        high, answered, wframes = await self._trap_window(pre.w_clk, "real_wipe")
        delta = None if watch.wr_at_rise is None else watch.wr_at_rise - wr_base  # step 7
        hmac_after = await self._hmac_read(p.keys[0].words, HMAC_MSG2)
        aes_after = await self._aes_read(p.keys[0].words, "post_wipe", expect_key=False)
        status = self._csr_status()  # step 8
        watch.stop()
        b_end = self._b30()

        one = len(frames) == 1 and not frames[0].bad
        code = frames[0].fault_word if one else None
        is_wipe = one and frames[0].is_fault(KM_RESP_UNRECOVERABLE_FAULT, pl.CODE["wipe_state"])
        fault_frames = sum(1 for f in frames if f.resp_id == KM_RESP_UNRECOVERABLE_FAULT)
        if self.unrec:
            self.chk.ok(
                "FATAL-WIPE",
                pre.quiet_high == 0 and rose and is_wipe and not wframes,
                code=_hx(code),
                frames=len(frames),
                late_frames=len(wframes),
                err_o=int(rose),
                control_quiet=pre.quiet_high,
                frame_ids=_ids(frames),
            )
        else:
            # The code on the wipe-off build is graded by the open wipe test; the
            # line shows that the point reached the fatal state.
            self.chk.ok(
                "FATAL-WIPE",
                pre.quiet_high == 0 and rose and one and fault_frames == 1 and not wframes,
                control=1,
                code=_hx(code),
                frames=len(frames),
                late_frames=len(wframes),
                err_o=int(rose),
            )
        stale = sum(1 for f in frames if f.resp_id == KM_RESP_CMD)
        # Control: r responses sat unread in the outbound FIFO before the write.
        self.chk.ok(
            "FLUSH-FIRST",
            depth_before > 0 and len(frames) == 1 and not wframes and stale == 0 and rose,
            out_depth_before=depth_before,
            out_frames_after=len(frames),
            late_frames=len(wframes),
            stale_resp=stale,
            r=p.r,
        )
        self.chk.ok(
            "TRAP-HELD",
            pre.quiet_high == 0
            and pre.stat_ok
            and rose
            and high == TRAP_SAMPLES
            and watch.low_after_rise == 0
            and answered == 0,
            control_quiet=pre.quiet_high,
            control_stat="answered" if pre.stat_ok else "none",
            ctrl_stat_clk=pre.stat_clk,
            w_clk=pre.w_clk,
            err_o=int(rose),
            samples=TRAP_SAMPLES,
            high=high,
            low_after_rise=watch.low_after_rise,
            stat_answered=answered,
            window_frames=_ids(wframes),
        )
        if self.unrec:
            # Control: the quiet window measures the writes of the running ROM
            # with no fault (stack and variables). The shred must add one SRAM
            # of writes over that rate held for every clock to the rise:
            # delta >= 8192 + quiet_writes * rise_clk / w_clk (integer form).
            quiet = pre.wr_end - pre.wr_start
            rise_clk = watch.rise
            self.chk.ok(
                "SRAM-SHRED",
                rose
                and delta is not None
                and rise_clk is not None
                and delta * pre.w_clk >= pl.SRAM_WORDS * pre.w_clk + quiet * rise_clk,
                writes_delta="none" if delta is None else delta,
                min=pl.SRAM_WORDS,
                full_extent_logged=pl.SRAM_FULL_EXTENT,
                control_quiet_writes=quiet,
                w_clk=pre.w_clk,
                rise_clk="none" if rise_clk is None else rise_clk,
                idle_bound="none" if rise_clk is None else -(-quiet * rise_clk // pre.w_clk),
            )
            # Control: the wipe pulse of the KM_WIPE_CTRL edge clears the
            # sideload keys in hardware (architecture.adoc, "Wipe State"), so
            # this point cannot tell the ROM shred apart. CHK-SHRED-FIRST at
            # the HK-IRQSET points grades the ROM shred. With KEY_VALID 0 an
            # automatic-mode AES does not start (OT aes theory_of_operation.md,
            # "System Key-Manager Interface"), so it gives no output within
            # aes_w_clk. The CPU trap makes a second wipe pulse before the
            # witness, so the line shows only that no key is left after the trap.
            self.chk.ok(
                "SHRED-WITNESS",
                pre.hmac == "key"
                and pre.aes == "key"
                and hmac_after == "nokey"
                and aes_after == "none",
                hmac_before="golden" if pre.hmac == "key" else pre.hmac,
                hmac_after=hmac_after,
                aes_before="golden" if pre.aes == "key" else pre.aes,
                aes_after=aes_after,
                aes_w_clk=self.aes_w_clk,
                control=1,
            )
        else:
            assert HMAC_MSG2 != HMAC_MSG
            # The trap makes a second wipe pulse (architecture.adoc, "Wipe
            # State": the rising edge of wipe_state_i | cpu_trap), and the
            # witnesses run after it. KM-VALID in the clock of the bit-30 rise
            # is the vector before that pulse, so a 0 there is the clear of the
            # KM_WIPE_CTRL edge.
            kv_rise = watch.kv_at_rise
            kv_known = kv_rise is not None and not watch.kv_rise_unknown
            kv_fields = dict(
                keyvalid_before=_h2(pre.keyvalid),
                keyvalid_at_rise="none" if kv_rise is None else _h2(kv_rise),
                kv_unknown=watch.kv_rise_unknown,
            )
            self.chk.ok(
                "NOSHRED-HOST",
                pre.hmac == "key"
                and rose
                and fault_frames >= 1
                and hmac_after == "nokey"
                and (pre.keyvalid >> pl.HMAC) & 1 == 1
                and kv_known
                and (kv_rise >> pl.HMAC) & 1 == 0,
                km_unrec_wipe=0,
                hmac_before="golden" if pre.hmac == "key" else pre.hmac,
                hmac_after=hmac_after,
                msg_changed=1,
                **kv_fields,
            )
            self.chk.info("NOSHRED-WRITES", writes_delta="none" if delta is None else delta)
            # The wipe pulse clears both shares and KEY_VALID of the AES
            # sideload block (architecture.adoc, "Wipe State"), and an
            # automatic-mode AES starts only with a valid sideload key (OT aes
            # theory_of_operation.md, "System Key-Manager Interface"): no output
            # within aes_w_clk.
            self.chk.ok(
                "NOSHRED-HOST-AES",
                pre.aes == "key"
                and rose
                and aes_after == "none"
                and (pre.keyvalid >> pl.AES) & 1 == 1
                and kv_known
                and (kv_rise >> pl.AES) & 1 == 0,
                km_unrec_wipe=0,
                aes_before="golden" if pre.aes == "key" else pre.aes,
                aes_after=aes_after,
                aes_w_clk=self.aes_w_clk,
                **kv_fields,
            )
        self._shred_first(pre, watch, "real_wipe")
        # The wipe event (wipe_state_i | cpu_trap, architecture.adoc:513) sets the
        # sticky IRQ_STATUS.WIPE_STATE (km_csr.rdl IRQ_STATUS), and the fatal
        # handler leaves it set (firmware.adoc, "Interrupt Priority"). The sample
        # follows the trap, so it does not tell the wipe-input edge from the trap;
        # the fault code -1 (CHK-FATAL-WIPE) ties the fault to the wipe input.
        wipe_bit = 1 << pl.IRQ_BIT["wipe_state"]
        self.chk.ok(
            "WIPE-STATUS",
            rose and not status_before & wipe_bit and bool(status & wipe_bit),
            control_wipe_state_before=int(bool(status_before & wipe_bit)),
            wipe_state=int(bool(status & wipe_bit)),
            status=f"0x{status:03x}",
            err_o=int(rose),
        )
        self.chk.info("REAL-WIPE", W=p.wipe_w)
        self.chk.info(
            "REAL-WIPE-STATUS",
            W=p.wipe_w,
            err_o_end=b_end,
            rise_cyc=watch.rise,
            irq_status_other=f"0x{status & ~wipe_bit:03x}",
        )
        await self._boot("real wipe")  # step 9

    # ================================================================ steps 10 and 11
    async def _walk_pre(self, point: str) -> _Pre:
        """The pre-state of a walk point: no keys, one CMD_STAT, bit 30 before the injection.

        The CMD_STAT time sets the trap window of the point as in step 4, and
        bit 30 read 0 is the quiet control of CHK-FATAL-SET.
        """
        t0 = self._cyc()
        code, arg, _ = await self._cmd(KM_CMD_STAT, [])
        stat_clk = self._cyc() - t0
        if code != KM_RC_SUCCESS or arg is None or arg & 1:
            raise AssertionError(f"precondition: {point}: CMD_STAT code={code} arg={_hx(arg)}")
        pre = _Pre(
            keyvalid=self._kv(),
            shared=self._sk(),
            kpv_words_nonzero=self._kpv()[0],
            stat_clk=stat_clk,
            stat_ok=True,
        )
        pre.w_clk = QUIET_FACTOR * stat_clk
        pre.quiet_high = self._b30()
        self.chk.info(
            "WALK-PRE",
            point=point,
            ctrl_stat_clk=stat_clk,
            w_clk=pre.w_clk,
            pic30_high=pre.quiet_high,
            graded_by="CHK-FATAL-SET",
        )
        return pre

    async def _irqset_point(self, names: tuple[str, ...], walk: bool = False) -> None:
        """One HK-IRQSET point. A walk point has no keys and grades only the report:
        CHK-FATAL-SET and CHK-STATUS-HELD (``firmware.adoc``, "Interrupt Priority").
        """
        top = cocotb.top
        await self._fresh(f"before {'+'.join(names)}")
        mask = pl.set_mask(names)
        point = "irqset_" + "+".join(names)
        if walk:
            pre = await self._walk_pre(point)
        else:
            pre = await self._precondition(witness=False, point=point)
        watch = _FatalWatch(self)
        watch.start()
        await RisingEdge(top.clk_i)
        top.km_irqset_mask_i.value = mask
        top.km_irqset_arm_i.value = 1
        rose = await self._wait_rise(watch, f"HK-IRQSET {names}")
        fired = self.rd(top.km_irqset_fired_o)
        frames = await self._drain()
        high, answered, wframes = await self._trap_window(pre.w_clk, point)
        status = self._csr_status()
        # "Interrupt Priority": only sources with status and enable set rank.
        enable = self.rd_known(top.km_csr_irq_enable_o) & mask
        words_nz, words_unk, ctrl_nz = self._kpv()
        watch.stop()
        await RisingEdge(top.clk_i)
        top.km_irqset_arm_i.value = 0
        top.km_irqset_mask_i.value = 0

        exp = pl.expected_code(names)
        first = pl.first_source(names)
        one = len(frames) == 1
        code = frames[0].fault_word if one else None
        control_err = int(rose and high == TRAP_SAMPLES and answered == 0)
        fields = dict(
            set=f"0x{mask:03x}",
            names="+".join(names),
            order_first=first,
            code=_hx(code),
            frames=len(frames),
            late_frames=len(wframes),
            control_err_o=control_err,
            fired=fired,
            enable=f"0x{enable:03x}",
        )
        if walk:
            fields["control_quiet"] = pre.quiet_high
            fields["contract"] = (
                "key_manager/doc/firmware.adoc:1503-1527(Interrupt_Priority),"
                ":1015-1034(unrecoverable_codes)"
            )
        ok = (
            fired == 1
            and enable == mask
            and pre.quiet_high == 0
            and one
            and not wframes
            and frames[0].is_fault(KM_RESP_UNRECOVERABLE_FAULT, exp)
            and control_err == 1
        )
        self.chk.ok("FATAL-SET", ok, expected=_hx(pl.fault_word(exp)), **fields)
        # The CPU trap sets WIPE_STATE itself (architecture.adoc, "Wipe
        # State"), so that bit cannot show a ROM that clears it.
        held = mask & ~(1 << pl.IRQ_BIT["wipe_state"])
        held_fields = dict(point="irqset", set=f"0x{held:03x}", status=f"0x{status:03x}")
        if walk:
            held_fields["contract"] = (
                "key_manager/doc/firmware.adoc:1532-1533(fatal_handlers_leave_status),"
                "key_manager/regs/km_csr.rdl:125-127(IRQ_STATUS_sticky)"
            )
        self.chk.ok(
            "STATUS-HELD",
            fired == 1 and rose and held != 0 and (status & held) == held,
            **held_fields,
        )
        if walk:
            await self._boot("+".join(names))
            return
        self._shred_first(pre, watch, point)
        # Control: the vault holds keys before the injection.
        self.chk.ok(
            "KPV-TRAP",
            rose
            and pre.kpv_words_nonzero > 0
            and words_nz == 0
            and words_unk == 0
            and ctrl_nz == 0,
            control=1,
            set=f"0x{mask:03x}",
            words_nonzero_before=pre.kpv_words_nonzero,
            words_nonzero=words_nz + words_unk,
            ctrl_nonzero=ctrl_nz,
        )
        await self._boot("+".join(names))

    # ================================================================ step 12
    async def _par_traffic(self, lane: int) -> tuple[bool, bool]:
        """CMD_STAT frames until HK-PAR fires; (fired, flipped lane checked by the KM)."""
        top = cocotb.top
        for _ in range(PAR_STATS):
            sent = await self._send(KM_CMD_STAT, [])
            for _ in range(STAT_POLLS):
                await ClockCycles(top.clk_i, POLL)
                if self.rd(top.km_par_fired_o):
                    rstrb = self.rd(top.km_par_rstrb_o, allow_unknown=True)
                    if (rstrb >> lane) & 1:
                        return True, True
                    await self._finish_stat(sent)
                    return True, False
                if not (await self._status() & (1 << KM_STATUS_OUTBOUND_EMPTY)):
                    await self._finish_stat(sent)
                    break
            else:
                raise AssertionError(f"parity traffic: no answer to CMD_STAT seq {sent}")
        return False, False

    async def _finish_stat(self, sent: int) -> None:
        fr = await self._read_frame(FRAME_POLLS)
        if fr is None or fr.resp_cmd(KM_CMD_STAT, sent)[0] != KM_RC_SUCCESS:
            raise AssertionError(
                f"parity traffic: CMD_STAT seq {sent} got {'none' if fr is None else fr.text()}"
            )
        self.resp_next = (fr.seq + 1) & 0xFF

    async def _parity_point(self, mem: int, lane: int, n0: int) -> None:
        top = cocotb.top
        await self._fresh(f"before parity {pl.MEM_NAME[mem]} lane {lane}")
        watch = _FatalWatch(self)
        watch.start()
        consumed = fired = False
        n = n0
        redraws = 0
        for redraws in range(PAR_REDRAWS + 1):
            n = 1 + (n0 - 1 + redraws * PAR_REDRAW_STRIDE) % pl.PAR_N_MAX
            await RisingEdge(top.clk_i)
            top.km_par_mem_i.value = mem
            top.km_par_lane_i.value = lane
            top.km_par_n_i.value = n
            top.km_par_arm_i.value = 1
            fired, consumed = await self._par_traffic(lane)
            if consumed:
                break
            self.logger.info(
                "INFO-PARITY-VACUOUS mem=%s lane=%d n=%d fired=%d rstrb=0x%x seed=%d "
                "graded_by=CHK-PARITY-VAC",
                pl.MEM_NAME[mem],
                lane,
                n,
                int(fired),
                self.rd(top.km_par_rstrb_o, allow_unknown=True),
                self.plan.seed,
            )
            await RisingEdge(top.clk_i)
            top.km_par_arm_i.value = 0
        self.chk.ok(
            "PARITY-VAC",
            consumed,
            mem=pl.MEM_NAME[mem],
            lane=lane,
            n_drawn=n0,
            n_final=n,
            redraws=redraws,
        )
        status = 0
        frames: list[_Frame] = []
        rose = False
        resp_count = self.rd(top.km_par_resp_count_o, allow_unknown=True)
        if consumed:
            rose = await self._wait_rise(watch, f"parity {pl.MEM_NAME[mem]}")
            frames = await self._drain()
            status = self._csr_status()
            src = pl.MEM_SOURCE[mem]
            other = pl.MEM_SOURCE[1 - mem]
            par_bit = (status >> pl.IRQ_BIT[src]) & 1
            other_bit = (status >> pl.IRQ_BIT[other]) & 1
            code = frames[0].fault_word if len(frames) == 1 else None
            self.chk.ok(
                "PARITY",
                rose
                and par_bit == 1
                and other_bit == 0
                and len(frames) == 1
                and frames[0].is_fault(KM_RESP_UNRECOVERABLE_FAULT, pl.CODE[src]),
                mem=pl.MEM_NAME[mem],
                lane=lane,
                n=n,
                par_bit=par_bit,
                other_par_bit=other_bit,
                status_logged=f"0x{status:03x}",
                code=_hx(code),
                err_o=int(rose),
                frames=_ids(frames),
            )
        watch.stop()
        await RisingEdge(top.clk_i)
        top.km_par_arm_i.value = 0
        top.km_par_n_i.value = 0
        # The no-flip twin runs to the same read count with HK-PAR idle.
        await self._boot(f"parity {pl.MEM_NAME[mem]} lane {lane}")
        self.fresh = False
        await self._clean_run(max(n, resp_count), mem, f"twin_{pl.MEM_NAME[mem]}{lane}")
        await self._boot(f"parity twin {pl.MEM_NAME[mem]} lane {lane}")

    # ================================================================ steps 13 to 18
    async def _set_kpv_flip(self, en: int, index: int = 0, bit: int = 0) -> None:
        top = cocotb.top
        await RisingEdge(top.clk_i)
        if en:
            if not 0 <= index < pl.KPV_WORDS:
                raise AssertionError(f"HK-KPV index {index} outside the KPV")
            top.km_kpv_flip_index_i.value = index
            top.km_kpv_flip_bit_i.value = bit
        top.km_kpv_flip_en_i.value = en
        await ClockCycles(top.clk_i, 2)

    def _run_of(self, before: list[int], after: list[int], words: int, what: str) -> list[int]:
        run = [s for s in range(pl.SLOTS) if before[s] != after[s]]
        want = pl.slots_of(words)
        if not run or run != list(range(run[0], run[0] + want)):
            raise AssertionError(
                f"precondition: the CTRL change of the load of {what} ({words} words) is "
                f"slots {run}, not {want} consecutive slots"
            )
        return run

    async def _recov_fault(self) -> int | None:
        """CMD_STAT recov_fault (bit 0 of the argument, ``firmware.adoc:208``), None on a failure."""
        code, arg, _ = await self._cmd(KM_CMD_STAT, [])
        return None if code != KM_RC_SUCCESS or arg is None else arg & 1

    async def _keycrc_class_legs(self, ha: int, s_a: int, size: int, bit: int) -> None:
        """CHK-KEYCRC-CLASS: HK-KPV on the first, then on the last used word of key A.

        Each transfer of A to AES gives RESP_RECOVERABLE_FAULT key_slot_crc
        first and RESP_CMD failure with no argument (``firmware.adoc:979``,
        :1105-1108), sets RECOVERABLE_ERR (:1921-1922, read as CMD_STAT
        recov_fault) and writes no key bank. CMD_RECOV_ACK clears it (:1116).
        Control: recov_fault reads 0 before each transfer, so the fault is the
        CRC check of that transfer and not the gate. Disabling HK-KPV between the
        legs restarts its read count.
        """
        top = cocotb.top
        recov_pre = await self._recov_fault()
        for word in (0, size - 1):
            await self._set_kpv_flip(0)
            await self._set_kpv_flip(1, s_a * pl.SLOT_WORDS + word, bit)
            kv_pre = self._kv()
            self.bus.start()
            sent, frames = await self._cmd_frames(KM_CMD_KEY_TRANSFER, [ha, AES_MASK], track=False)
            await self.bus.stop()
            flips = self.rd(top.km_kpv_flip_count_o, allow_unknown=True)
            kv = self._kv()
            recov = await self._recov_fault()
            ack, _a, _ = await self._cmd(KM_CMD_RECOV_ACK, [])
            recov_ack = await self._recov_fault()
            fault_first = len(frames) == 2 and frames[0].is_fault(
                KM_RESP_RECOVERABLE_FAULT, pl.CODE_KEY_SLOT_CRC
            )
            reply = frames[-1].resp_cmd(KM_CMD_KEY_TRANSFER, sent)
            self.chk.ok(
                "KEYCRC-CLASS",
                recov_pre == 0
                and flips > 0
                and fault_first
                and reply == (KM_RC_FAILURE, None)
                and recov == 1
                and self.bus.writes == 0
                and self.bus.unknown == 0
                and kv == kv_pre
                and ack == KM_RC_SUCCESS
                and recov_ack == 0,
                contract=(
                    "key_manager/doc/firmware.adoc:979(key_slot_crc),:1105-1108(fault_first),"
                    ":1921-1922(RECOVERABLE_ERR),:1116(RECOV_ACK_clears)"
                ),
                word_class="first" if word == 0 else "last",
                word=word,
                size=size,
                bit=bit,
                control_recov_before="none" if recov_pre is None else recov_pre,
                flips=flips,
                frames=_ids(frames),
                first_word=_hx(frames[0].fault_word),
                code="none" if reply[0] is None else reply[0],
                arg=_hx(reply[1]),
                recov_fault="none" if recov is None else recov,
                bus_bank_writes=self.bus.writes,
                bus_unknown=self.bus.unknown,
                kv=_h2(kv),
                kv_before=_h2(kv_pre),
                ack=ack,
                recov_after_ack="none" if recov_ack is None else recov_ack,
            )
            recov_pre = recov_ack
        await self._set_kpv_flip(0)

    async def _keycrc_leg(self) -> None:
        p = self.plan
        top = cocotb.top
        await self._fresh("key CRC leg")
        # Step 13.
        hb = await self._load(p.key_b, AES_MASK)
        c0 = self._ctrl_slots()
        ha = await self._load(p.key_a, p.dest_a)
        c1 = self._ctrl_slots()
        run_a = self._run_of(c0, c1, len(p.key_a), "key A")
        s_a = run_a[0]
        self.bus.start()
        code_c, arg_c, _ = await self._cmd(KM_CMD_KEY_TRANSFER, [ha, AES_MASK])
        await self.bus.stop()
        ctrl_aes_writes = self.bus.hs[PORT_AES]
        ctrl_xfer_ok = code_c == KM_RC_SUCCESS
        code_s, _arg_s, _ = await self._cmd(KM_CMD_ENGINE_SHRED, [AES_MASK])
        if code_s != KM_RC_SUCCESS:
            raise AssertionError(f"precondition: CMD_ENGINE_SHRED AES code={code_s}")
        assert p.outside_a & ~p.dest_a, "the outside destination is in the policy of key A"
        sent, pol = await self._cmd_frames(KM_CMD_KEY_TRANSFER, [ha, p.outside_a])
        control_first = pol[0].resp_id
        pol_code, pol_arg = pol[-1].resp_cmd(KM_CMD_KEY_TRANSFER, sent)
        pol_ok = len(pol) == 1 and pol_code == KM_RC_FAILURE and pol_arg is None
        self.logger.info(
            "INFO-KEY-A run=%d-%d handle=%s control xfer code=%d arg=%s aes_writes=%d "
            "policy code=%s arg=%s graded_by=CHK-KEYCRC,CHK-CRC-FIRST",
            run_a[0],
            run_a[-1],
            _h2(ha),
            code_c,
            _hx(arg_c),
            ctrl_aes_writes,
            pol_code,
            _hx(pol_arg),
        )

        # Step 14: HK-KPV on the logical index of a used word of key A.
        index = s_a * pl.SLOT_WORDS + p.flip_word
        await self._set_kpv_flip(1, index, p.flip_bit)
        ctrl_a = [self._ctrl_slots()[s] for s in run_a]
        kv13 = self._kv()
        resp_expected = self.resp_next
        self.bus.start()
        sent14, f14 = await self._cmd_frames(KM_CMD_KEY_TRANSFER, [ha, p.outside_a], track=False)
        await self.bus.stop()
        flips14 = self.rd(top.km_kpv_flip_count_o, allow_unknown=True)
        bus14 = self.bus.writes
        bus14_unknown = self.bus.unknown
        kv14 = self._kv()
        ctrl14 = [self._ctrl_slots()[s] for s in run_a]
        # firmware.adoc:979 (key_slot_crc: the triggering operation is aborted) and
        # :500 (a disallowed engine: no requested key transfer takes place).
        self.chk.ok(
            "KEYCRC-OUTSIDE-NOWRITE",
            flips14 > 0 and bus14 == 0 and bus14_unknown == 0 and kv14 == kv13,
            frames=[f.text() for f in f14],
            flips=flips14,
            bus_bank_writes=bus14,
            bus_unknown=bus14_unknown,
            kv=_h2(kv14),
            kv_before=_h2(kv13),
            recov_err=self.rd(top.km_csr_recov_err_o, allow_unknown=True),
        )
        fa = f14[0]
        fb = f14[1] if len(f14) > 1 else None
        first_ok = fa.is_fault(KM_RESP_RECOVERABLE_FAULT, pl.CODE_KEY_SLOT_CRC)
        b_code, b_arg = (None, None) if fb is None else fb.resp_cmd(KM_CMD_KEY_TRANSFER, sent14)

        # Step 15.
        code15, arg15, _ = await self._cmd(KM_CMD_STAT, [])
        next_cmd_ok = code15 == KM_RC_SUCCESS and arg15 is not None and (arg15 & 1) == 1
        expected_next = self.km.seq_num
        assert expected_next != 0, "the sequence-0 frame equals the expected sequence"
        sent0, f0 = await self._cmd_frames(KM_CMD_STAT, [], seq=0)
        seq0_code, seq0_arg = f0[-1].resp_cmd(KM_CMD_STAT, sent0)

        # Step 16.
        ack1, _a, _ = await self._cmd(KM_CMD_RECOV_ACK, [])
        self.bus.start()
        sent16, f16 = await self._cmd_frames(KM_CMD_KEY_TRANSFER, [ha, AES_MASK], track=False)
        await self.bus.stop()
        bus16 = self.bus.writes
        bus16_unknown = self.bus.unknown
        flips16 = self.rd(top.km_kpv_flip_count_o, allow_unknown=True)
        ctrl16 = [self._ctrl_slots()[s] for s in run_a]
        kv16 = self._kv()
        a16 = (
            len(f16) == 2
            and f16[0].is_fault(KM_RESP_RECOVERABLE_FAULT, pl.CODE_KEY_SLOT_CRC)
            and f16[1].resp_cmd(KM_CMD_KEY_TRANSFER, sent16) == (KM_RC_FAILURE, None)
        )

        # Step 17.
        g_sent, g_frames = await self._cmd_frames(KM_CMD_KEY_TRANSFER, [hb, AES_MASK])
        g_code, g_arg = g_frames[-1].resp_cmd(KM_CMD_KEY_TRANSFER, g_sent)
        g_one = len(g_frames) == 1
        ack2, _a2, _ = await self._cmd(KM_CMD_RECOV_ACK, [])
        kv_b = self._kv()
        b_ok, b_ok_arg, _ = await self._cmd(KM_CMD_KEY_TRANSFER, [hb, AES_MASK])
        kv17 = self._kv()
        await self._keycrc_class_legs(ha, s_a, len(p.key_a), p.flip_bit)

        # Step 18: residue word of key C.
        c2 = self._ctrl_slots()
        hc = await self._load(p.key_c, AES_MASK)
        c3 = self._ctrl_slots()
        await self._set_kpv_flip(0)
        run_c = self._run_of(c2, c3, len(p.key_c), "key C")
        flip_index = run_c[-1] * pl.SLOT_WORDS + p.residue_j
        assert p.residue_j >= len(p.key_c) % pl.SLOT_WORDS, "the residue flip is a key word"
        await self._set_kpv_flip(1, flip_index, p.residue_bit)
        sent18, f18 = await self._cmd_frames(KM_CMD_KEY_TRANSFER, [hc, AES_MASK])
        flips18 = self.rd_known(top.km_kpv_flip_count_o)
        await self._set_kpv_flip(0)
        r_code, r_arg = f18[-1].resp_cmd(KM_CMD_KEY_TRANSFER, sent18)

        # Grades.
        ctrl_same = ctrl14 == ctrl_a and ctrl16 == ctrl_a
        self.chk.ok(
            "KEYCRC",
            flips14 > 0
            and ctrl_xfer_ok
            and ctrl_aes_writes > 0
            and len(f14) == 2
            and first_ok
            and b_code == KM_RC_FAILURE
            and b_arg is None
            and next_cmd_ok
            and ctrl_same
            and a16
            and bus16 == 0
            and bus16_unknown == 0,
            size=len(p.key_a),
            word=p.flip_word,
            word_class=p.word_class,
            bit=p.flip_bit,
            index=index,
            first=_h2(fa.resp_id),
            code=_signed8(fa.fault_word) if fa.fault_word is not None else "none",
            second_code="none" if b_code is None else b_code,
            arg="none" if b_arg is None else _hx(b_arg),
            stat=_hx(arg15),
            ctrl_same=int(ctrl_same),
            bus_bank_writes=bus16,
            bus_unknown=bus16_unknown,
            control_bus_aes_writes=ctrl_aes_writes,
            flips=flips14,
            flips_after_ack=flips16,
            kv_after=_h2(kv16),
        )
        self.chk.ok(
            "CRC-FIRST",
            flips14 > 0 and first_ok and pol_ok and control_first == KM_RESP_CMD,
            policy_dest=_h2(p.outside_a),
            first=_h2(fa.resp_id),
            control_first=_h2(control_first),
            control_code="none" if pol_code is None else pol_code,
        )
        seq_a = fa.seq
        seq_b = None if fb is None else fb.seq
        self.chk.ok(
            "NOFLUSH",
            flips14 > 0
            and seq_a == resp_expected
            and seq_b == ((seq_a + 1) & 0xFF)
            and next_cmd_ok
            and seq0_code == KM_RC_CMD_NOSEQ
            and seq0_arg == expected_next,
            resp_seq_a=seq_a,
            resp_seq_b="none" if seq_b is None else seq_b,
            resp_seq_expected=resp_expected,
            next_cmd_ok=int(next_cmd_ok),
            seq0_code="none" if seq0_code is None else seq0_code,
            seq0_arg="none" if seq0_arg is None else seq0_arg,
            next_expected=expected_next,
        )
        self.chk.ok(
            "GATE-AFTER",
            flips16 > flips14
            and a16
            and g_one
            and g_code == KM_RC_FAILURE
            and g_arg is None
            and ack1 == KM_RC_SUCCESS
            and ack2 == KM_RC_SUCCESS
            and b_ok == KM_RC_SUCCESS
            and (kv_b & AES_MASK) == 0
            and (kv17 & AES_MASK) == AES_MASK,
            b_gated="none" if g_code is None else g_code,
            b_gated_arg=_hx(g_arg),
            b_gated_frames=_ids(g_frames),
            ack=ack2,
            b_ok=b_ok,
            b_ok_arg=_hx(b_ok_arg),
            a_again="fault" if a16 else "none",
            flips=flips14,
            flips_after_ack=flips16,
            aes_key_valid_before=(kv_b >> pl.AES) & 1,
            aes_key_valid=(kv17 >> pl.AES) & 1,
        )
        self.chk.ok(
            "RESIDUE",
            len(f18) == 1 and r_code == KM_RC_SUCCESS and flips18 == 0 and flips14 > 0,
            size=len(p.key_c),
            flip_index=flip_index,
            j=p.residue_j,
            bit=p.residue_bit,
            code="none" if r_code is None else r_code,
            frames=_ids(f18),
            residue_flips=flips18,
            control_flips=flips14,
        )
        await self._boot("key CRC leg")

    # ================================================================ step 19
    async def _cpu_point(self, line: int, csr_src: str | None, lines: int | None = None) -> None:
        """One HK-CPUIRQ point. ``line`` is the first pulsed line in the
        "Interrupt Priority" order; ``lines`` is the pulse mask (default: ``line`` alone).
        """
        top = cocotb.top
        await self._fresh(f"before CPU line {line}")
        b0 = self._b30()
        lines = pl.CPU_LINE_MASK[line] if lines is None else lines
        watch = _FatalWatch(self)
        watch.start()
        await RisingEdge(top.clk_i)
        status_before = self._csr_status()
        top.km_cpuirq_lines_i.value = lines
        csr_bit = 0
        if csr_src is not None:
            csr_bit = pl.set_mask((csr_src,))
            top.km_irqset_mask_i.value = csr_bit
            top.km_irqset_arm_i.value = 1
        top.km_cpuirq_arm_i.value = 1
        # "Interrupt Priority": a KMCSR source is eligible only with its status
        # and its enable set, so the shared-clock point needs both.
        csr_en = self.rd_known(top.km_csr_irq_enable_o) & csr_bit
        rose = await self._wait_rise(watch, f"HK-CPUIRQ line {line}")
        fired = self.rd(top.km_cpuirq_fired_o)
        csr_fired = self.rd(top.km_irqset_fired_o) if csr_src else 1
        csr_st = self._csr_status() & csr_bit
        frames = await self._drain()
        await ClockCycles(top.clk_i, 16)
        await ReadOnly()
        b1 = self._b30()
        status = self._csr_status()
        await RisingEdge(top.clk_i)
        watch.stop()
        top.km_cpuirq_arm_i.value = 0
        top.km_cpuirq_lines_i.value = 0
        top.km_irqset_arm_i.value = 0
        top.km_irqset_mask_i.value = 0
        exp = pl.CPU_LINE_CODE[line]
        one = len(frames) == 1
        code = frames[0].fault_word if one else None
        # Control: the core took the pulsed line.
        self.chk.ctrl(
            "CPU-TRAP-TAKEN",
            fired == 1 and (watch.pend_seen & lines) == lines,
            line=line,
            fired=fired,
            pending_seen=f"0x{watch.pend_seen:x}",
        )
        if csr_src is not None:
            # Control: the KMCSR source of the shared clock latched its sticky
            # IRQ_STATUS bit. The CPU trap sets WIPE_STATE itself
            # (architecture.adoc, "Wipe State"), so that bit cannot show it.
            src_bit = pl.set_mask((csr_src,)) & ~(1 << pl.IRQ_BIT["wipe_state"])
            if src_bit:
                self.chk.ctrl(
                    "CPU-TRAP-CSR-SET",
                    csr_fired == 1 and not (status_before & src_bit) and (status & src_bit) != 0,
                    with_csr=csr_src,
                    bit=f"0x{src_bit:03x}",
                    status_before=f"0x{status_before:03x}",
                    status=f"0x{status:03x}",
                )
            else:
                self.chk.ctrl(
                    "CPU-TRAP-CSR-SET",
                    csr_fired == 1,
                    with_csr=csr_src,
                    csr_fired=csr_fired,
                    anchor="km_irqset_fired_o",
                )
        self.chk.ok(
            "CPU-TRAP",
            b0 == 0
            and fired == 1
            and csr_fired == 1
            and csr_st == csr_bit
            and csr_en == csr_bit
            and rose
            and b1 == 1
            and one
            and frames[0].is_fault(KM_RESP_UNRECOVERABLE_FAULT, exp),
            line=line,
            with_csr="none" if csr_src is None else csr_src,
            csr_status=int(csr_st != 0) if csr_src else "none",
            csr_enable=int(csr_en != 0) if csr_src else "none",
            csr_fired=csr_fired if csr_src else "none",
            code=_hx(code),
            expected=_hx(pl.fault_word(exp)),
            frames=len(frames),
            err_o=int(rose and b1 == 1),
            fired=fired,
        )
        await self._boot(f"CPU line {line}")

    # ================================================================ step 20
    async def _mainctx_point(self) -> None:
        p = self.plan
        await self._fresh("before the main-context point")
        b0 = self._b30()
        n = len(p.main_image)
        code, arg, _ = await self._cmd(KM_CMD_SRAM_LOAD_EXEC, [n])
        confirm = code == KM_RC_SUCCESS
        frame, orig, flipped = p.main_stream()
        assert flipped != orig, "the flipped stream word equals the original word"
        self.logger.info(
            "INFO-MAIN-STREAM n=%d w=%d bit=%d original=%s flipped=%s confirm=%d "
            "graded_by=CHK-MAINCTX-FATAL",
            n,
            p.main_w,
            p.main_bit,
            _hx(orig),
            _hx(flipped),
            code,
        )
        watch = _FatalWatch(self)
        watch.start()
        await self._post(frame)
        trailer = watch.cyc
        wr_tail_base: int | None = None
        for i in range(MAIN_RISE_BOUND // 64):
            if watch.rise is not None:
                break
            if i == (MAIN_RISE_BOUND - MAIN_TAIL) // 64:
                wr_tail_base = self._wr_count()
            await ClockCycles(cocotb.top.clk_i, 64)
        rose = watch.rise is not None
        depth_at_bound: int | None = None
        wr_tail: int | None = None
        if not rose:
            # At the bound: the outbound depth (a report waiting) and the SRAM
            # writes over the last MAIN_TAIL clocks (a shred still running).
            depth_at_bound = self.rd_known(cocotb.top.km_outfifo_depth_o)
            if wr_tail_base is not None:
                wr_tail = (self._wr_count() - wr_tail_base) & 0xFFFF_FFFF
            self.logger.error(
                "main-context fatal: PIC bit 30 did not rise within %d clocks of the trailer "
                "(outbound depth %d, %s SRAM writes in the last %d clocks)",
                MAIN_RISE_BOUND,
                depth_at_bound,
                wr_tail,
                MAIN_TAIL,
            )
        frames: list[_Frame] = []
        window = 0
        if rose:
            window = min(MAIN_HOLD_FACTOR * max(1, watch.rise - trailer), MAIN_WINDOW_MAX)
            end = watch.rise + window
            while watch.cyc < end:
                await ClockCycles(cocotb.top.clk_i, 64)
                frames += await self._drain()
        frames += await self._drain()
        watch.stop()
        held = rose and watch.low_after_rise == 0 and watch.high_after_rise > 0
        m11 = sum(1 for f in frames if f.fault_word == pl.fault_word(pl.CODE_EBREAK))
        one = len(frames) == 1
        self.chk.ok(
            "MAINCTX-FATAL",
            b0 == 0
            and confirm
            and rose
            and one
            and frames[0].is_fault(KM_RESP_UNRECOVERABLE_FAULT, pl.CODE_FW_CRC)
            and m11 == 0
            and held,
            n=n,
            pos="trailer" if p.main_w == n else p.main_w,
            bit=p.main_bit,
            frames=len(frames),
            code=_hx(frames[0].fault_word if one else None),
            code_m11=m11,
            err_o=int(rose),
            held=int(held),
            control_quiet=b0,
            confirm=code,
            confirm_arg=_hx(arg),
            rise_clk=watch.rise - trailer if rose else None,
            window_clk=window,
            low_in_window=watch.low_after_rise,
            frame_list=[f.text() for f in frames] or "-",
            depth_at_bound="-" if depth_at_bound is None else depth_at_bound,
            wr_tail="-" if wr_tail is None else wr_tail,
        )
        await self._boot("main-context point")

    async def _km_held(self, what: str) -> None:
        """Wait (bounded) until the KM CPU warm reset reads asserted (KM-AXIV)."""
        top = cocotb.top
        for i in range(KM_HELD_BOUND):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if self.rd_known(top.km_cpu_rst_n_o) == 0:
                self.chk.ctrl("KM-HELD", True, step=what, clocks=i + 1)
                return
        raise AssertionError(
            f"{what}: the KM warm reset did not assert within {KM_HELD_BOUND} clocks"
        )

    # ================================================================ step 21 (HOST)
    async def _drbg_stall_stop(self):
        """Select the external input for the KM stream with the KM held, feed the
        boot, load and transfer key 0 of the plan, and stop the stream with no
        beat waiting. Returns the coroutine function that restores the internal
        source while the KM is held, the key handle, and the KM-VALID samples
        before and after the transfer.

        A key write draws DRBG words (``firmware.adoc``, "Crypto Engine
        Drivers"), so the transfer runs while the bench still feeds the stream
        and no reset follows it before the fault."""
        top = cocotb.top
        sel = await self._cpu_ctrl_rd("EXT_TRNG_SRC_SEL")
        stop = sel | (1 << EXT_KM_SEL_BIT)  # the KM stream takes the external input
        ext = SepExtTrngStream(top, logger=self.logger).start(streams=(EXT_KM,))
        feed = _ExtFeed(ext, lambda: self.rd_known(top.km_cpu_rst_n_o))

        async def switch() -> None:
            # The sampler is in the KM warm-reset domain, so the source changes
            # while the KM is held (architecture.adoc, "Errors and reset").
            await self._km_held("the DRBG stall source switch")
            await self._cpu_ctrl_wr("EXT_TRNG_SRC_SEL", stop)
            feed.start()

        await self._boot("the DRBG stall source switch", parked=switch)
        self.fresh = False
        key = self.plan.keys[0]
        handle = await self._load(key.words, key.dest)
        kv_pre = self._kv()
        await self._transfer_pre(handle, key.dest)
        kv = self._kv()
        self.chk.info("DRBG-STALL-KEY", dest=_h2(key.dest))
        offered = await feed.stop()
        self.chk.info(
            "DRBG-STALL-STOP",
            control="EXT_TRNG_SRC_SEL.sel_bit0",
            sel_before=_hx(sel),
            sel_stop=_hx(stop),
            ext_beats=offered,
            ext_pending=ext.pending(EXT_KM),
        )

        async def restore() -> None:
            await self._km_held("the DRBG stall source restore")
            await self._cpu_ctrl_wr("EXT_TRNG_SRC_SEL", sel)
            await ext.stop()

        return restore, handle, kv_pre, kv

    async def _drbg_stall_point(self) -> None:
        top = cocotb.top
        restore, handle, kv_pre, kv_xfer = await self._drbg_stall_stop()
        drbg_bit = 1 << pl.IRQ_BIT["drbg_err"]
        seen = 0
        for _ in range(TVALID_WINDOW):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            seen |= self.rd_known(top.km_entropy_tvalid_o)
        irq = self._csr_status()
        b = self._b30()
        self.chk.ctrl(
            "DRBG-STALL-QUIET",
            seen == 0 and not irq & drbg_bit and b == 0,
            tvalid_seen=seen,
            irq_status=_hx(irq),
            drbg_err=int(bool(irq & drbg_bit)),
            err_o=b,
        )
        await RisingEdge(top.clk_i)
        # Control: the engine keys of key 0's destination are valid when the
        # fault starts, so the point can show the keys that stay with the wipe
        # predicate off.
        dest = self.plan.keys[0].dest
        kv = self._kv()
        self.chk.ctrl(
            "DRBG-STALL-KEYED",
            kv & dest == dest,
            dest=_h2(dest),
            handle=_h2(handle),
            keyvalid_before=_h2(kv),
            keyvalid_pre=_h2(kv_pre),
            keyvalid_xfer=_h2(kv_xfer),
        )
        watch = _FatalWatch(self)
        watch.start()
        await self._send(KM_CMD_KEY_GENERATE, [DRBG_REQ_WORDS - 1, KEYGEN_DEST])
        rose = await self._wait_rise(watch, "DRBG stall")
        # Control: AXI_SLVERR is pending and enabled with DRBG_ERR, so the
        # reported code shows that drbg_err ranks above axi_slverr.
        both = drbg_bit | (1 << pl.IRQ_BIT["axi_slverr"])
        irq_fault = self._csr_status()
        irq_en = self.rd_known(top.km_csr_irq_enable_o)
        self.chk.ctrl(
            "DRBG-STALL-BOTH",
            rose and irq_fault & both == both and irq_en & both == both,
            irq_status=_hx(irq_fault),
            irq_enable=_hx(irq_en),
            required=_hx(both),
            err_o=int(rose),
        )
        frames = await self._drain()
        high, answered, wframes = await self._trap_window(self.w_ref, "drbg_stall")
        watch.stop()
        one = len(frames) == 1
        code = frames[0].fault_word if one else None
        self.chk.ok(
            "DRBG-STALL",
            seen == 0
            and not irq & drbg_bit
            and rose
            and one
            and not wframes
            and frames[0].is_fault(KM_RESP_UNRECOVERABLE_FAULT, pl.CODE["drbg_err"])
            and high == TRAP_SAMPLES,
            req_words=DRBG_REQ_WORDS,
            tvalid_seen=seen,
            drbg_err_before=int(bool(irq & drbg_bit)),
            code=_hx(code),
            frames=len(frames),
            late_frames=len(wframes),
            err_o=int(rose),
            samples_high=high,
            stat_answered_logged=answered,
        )
        # With the rom_unrec_wipe_enabled() predicate off, the ROM fatal path
        # does not shred the sideload banks; the report and the trap are
        # outside that gate (firmware.adoc, "Error Recovery", lines 1131-1133).
        # The trap wipe clears the keys one edge after the bit-30 rise
        # (architecture.adoc, "Wipe State", lines 513-515 and 533-534), so the
        # rise sample holds the vector of the key transfer.
        kv_rise = watch.kv_at_rise
        self.chk.ok(
            "DRBG-STALL-KEYS",
            not self.unrec
            and rose
            and kv_rise is not None
            and not watch.kv_rise_unknown
            and kv_rise == kv_xfer,
            km_unrec_wipe=int(self.unrec),
            keyvalid_xfer=_h2(kv_xfer),
            keyvalid_at_rise="none" if kv_rise is None else _h2(kv_rise),
            kv_unknown=watch.kv_rise_unknown,
            rise_cyc="none" if watch.rise is None else watch.rise,
        )
        await self._boot("DRBG stall", parked=restore)

    # ================================================================ step 22 (HOST)
    async def _keypath_point(self) -> None:
        top = cocotb.top
        await self._fresh("before the key-path point")
        handle = await self._load(self.plan.keys[0].words, HMAC_AES_MASK)
        await self.swrst.park("hmac")
        iso = 0
        for _ in range(ISO_BOUND):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            iso = self.rd(top.hmac_km_isolated_probe_o, allow_unknown=True)
            if iso:
                break
        await RisingEdge(top.clk_i)
        if not iso:
            self.logger.error("hmac_km_isolated_probe_o did not read 1 within %d clocks", ISO_BOUND)
        b0 = self._b30()
        watch = _FatalWatch(self)
        watch.start()
        self.bus.start()
        await self._send(KM_CMD_KEY_TRANSFER, [handle, HMAC_AES_MASK])
        rose = await self._wait_rise(watch, "key path")
        await self.bus.stop()
        frames = await self._drain()
        high, answered, wframes = await self._trap_window(self.w_ref, "keypath")
        watch.stop()
        one = len(frames) == 1
        code = frames[0].fault_word if one else None
        # An isolated path answers SLVERR (reset_controller.adoc, "Isolation
        # and Reset Sequencing"), which the ROM reports as axi_slverr -7.
        expected = pl.fault_word(pl.CODE["axi_slverr"])
        self.chk.ok(
            "KEYPATH-FATAL",
            iso == 1
            and b0 == 0
            and rose
            and one
            and not wframes
            and frames[0].resp_id == KM_RESP_UNRECOVERABLE_FAULT
            and code == expected
            and high == TRAP_SAMPLES,
            iso=iso,
            frames=len(frames),
            late_frames=len(wframes),
            expected=_hx(expected),
            code=_hx(code),
            err_o=int(rose),
            samples_high=high,
            control_quiet=b0,
            frame_ids=_ids(frames),
        )
        hmac_req = self.bus.req[PORT_HMAC]
        aes_writes = self.bus.req[PORT_AES]  # every AES key write starts with a request
        # Control: the tap sees the request on the HMAC port, so the transfer started.
        self.chk.ctrl("XFER-STOP-HMAC-REQ", hmac_req > 0, hmac_req=hmac_req)
        self.chk.ok(
            "XFER-STOP",
            rose and hmac_req > 0 and aes_writes == 0 and self.bus.unknown == 0,
            hmac_req=hmac_req,
            aes_writes=aes_writes,
            bus_unknown=self.bus.unknown,
            answered_logged=answered,
        )
        await self.swrst.release("hmac")
        await self.hmac.wait_idle("post-keypath")
        await self._boot("key path")
