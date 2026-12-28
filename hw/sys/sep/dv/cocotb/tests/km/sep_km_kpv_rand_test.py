# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""KPV slot states, CTRL write rules, trailing words, neighbours, KPV scrambler resets, wipe and cipher.

no_cpu (``lsu_stub_all_live``) / ``+skip_fuse_sense`` / ``+km_rom_hex=km_rom_poke.parhex``.
The SRAM scrambler stays off. RAND-REP (slots, words, state order, values) and
RANDCFG (KPV scrambler key, lock timing, wipe hold width W).

Vehicle. The POKE KM image (``tests/km_fw/km_rom_poke.S``) runs the KM bus
operations that the host posts and reports what the DUT returned in KM SRAM
words 0 to 97 (``km_sram_probe_o``). The KM CPU does not see the AXI response,
so each reporting operation clears IRQ_STATUS.AXI_SLVERR and AXI_DECERR before
the access and reports them after it as ``slv`` and ``dec``. Every value that a
check compares is a POKE readback of the DUT, a host readback of
``SEP_STATUS``, a snapshot of the KM-KPV tap (``km_kpv_words_o``) or of the
KM-VALID tap (``km_engine_key_valid_o``).

Specification. ``hw/ip/key_manager/doc/architecture.adoc``, sections "Key and
Policy Vault (KPV)", "KPV Scrambling", "Wipe State" and "Reset Conditioning";
``hw/ip/key_manager/regs/gen/adoc/km_kpv.adoc``, sections "KEY_ENTRY[64].WORD[16]",
"CTRL[64]", "KPV_SCRAMBLER_CTRL"; ``hw/sys/sep/regs/gen/adoc/blocks/sep_cpu_ctrl.adoc``,
section "KM_WIPE_CTRL"; ``hw/ip/scrambler/doc/architecture.adoc``, section
"Data Scrambling Algorithm". Addresses and field masks come from the generated
RDL header (``sep_km_kpv_rand_model.py``).

Checkers:
  CHK-KPV-ADDR     each cell of the address walk (words 0, 15 and a drawn word
                   of 12 drawn slots, and word 0 of each next slot) reads its own
                   value, CTRL of each drawn slot reads 0, and the sweep over all
                   64 slots reads back word 0 with CTRL 0. Control: the word of
                   the next slot holds another value.
  CHK-KPV-CTRLW    CTRL fields are write-one-to-set: a write of 0 sets nothing
                   on an erased slot and keeps a set lock, a write of F sets F
                   only (seal gives 0x9, an erase ends at 0), three more writes of
                   F keep the value, a second field G adds its bit. Controls:
                   CTRL reads 0 after the erase that starts each sequence;
                   CTRL-KPV-CTRLW-ERASE, the KM-KPV tap shows one rise of the
                   erase bit per erase write of the sequence (1, or 5 in the
                   erase cell), so an erase write that is lost fails.
  CHK-KPV-RSVD-WR  CTRL bits 31:4 ignore a write: on an erased slot a write of
                   bits 31:4 alone reads back 0, and a write of field F
                   (lock_write, then lock_use, each on its own slot) with bits
                   31:4 set reads back F alone (RDL ``rsvd_31_4`` sw = r,
                   reset 0). The slots are watched as in CHK-KPV-NEIGH.
  CHK-KPV-LOCKW-CTRL  lock_write does not block a CTRL write: on the lock_write
                   slot of CHK-KPV-RSVD-WR, which holds lock_write alone, a write
                   of lock_use completes with no SLVERR and CTRL reads back
                   lock_write | lock_use. Control: CTRL-KPV-LOCKW-CTRL-PRE, CTRL
                   reads lock_write alone before the write. The slot is watched
                   as in CHK-KPV-NEIGH.
  CHK-KPV-STATE    W: read returns the record, no SLVERR. R: write completes
                   with no SLVERR and lands (KM-KPV snapshot after the write). WR: write refused with SLVERR and the 16
                   stored words of the slot unchanged (KM-KPV snapshot before
                   and after the write), read 0 with SLVERR. Sealed: write
                   refused with SLVERR, read returns the record. Control: the
                   free-state write and read of the slot.
  CHK-KPV-ERASE    the erase of an R or a WR slot clears CTRL, the 16 reads
                   complete with no SLVERR and 16 new values read back.
  CHK-KPV-RETIRED  a sealed slot that is erased reads CTRL 0xB and refuses read
                   (0, SLVERR) and write (SLVERR, the 16 stored words of the slot
                   unchanged in the KM-KPV snapshots around the write), before
                   and after a second erase. Control: CTRL-KPV-RETIRED-ERASE,
                   the KM-KPV tap shows the erase bit rise once for the second
                   erase.
  CHK-KPV-RETIRED-REERASE  CTRL of the retired slot after the second erase
                   still reads RETIRED (lock_write, lock_use and seal set, erase
                   0): "Erasing a sealed slot is still permitted, and leaves it
                   *retired* ... repeating the erase changes nothing."
                   (``architecture.adoc:462-465``; CTRL bits ``:425-437``).
                   A write of 0 to that CTRL then completes with no SLVERR or
                   DECERR and CTRL still reads RETIRED: the lock and seal fields
                   are write-one-to-set, and the slot stays retired until the
                   next warm reset (``:424-437``, ``:462-465``). Control:
                   CTRL-KPV-RETIRED-LANDED, the KM-AXIV tap of crossbar port 0
                   (KPV) counts one AW and one W handshake per write of the
                   retired state (two refused key writes, the erase and the
                   write of 0), so a write of 0 that never reaches the KPV fails.
  CHK-KPV-RACE     erase and seal in back-to-back writes retire the slot when
                   the erase bit reads 1 right after the seal write. A try that
                   shows the erase bit at 0 is logged and not graded. Control:
                   erase, wait, seal gives 0x9.
  CHK-KPV-TRAIL    after an erase, a write of k words keeps words k to 15; with
                   lock_use set they read 0 with SLVERR. Controls: words 0 to
                   k - 1 read the written values; CTRL-KPV-TRAIL-ERASE, the
                   KM-KPV tap shows one rise of the erase bit for the erase
                   write of the step, so an erase write that is lost fails.
  CHK-KPV-NEIGH    no op of the CTRL-rule, state-walk, race and trailing-word
                   steps changes CTRL (port read) or any of the 16 stored words
                   (KM-KPV snapshot; the scrambler is off) of the slots next to
                   its slot, against the first snapshot that the same step takes
                   on that slot. Control: CTRL of the slot itself changes in each
                   sequence.
  CHK-KPV-NEIGH-PORT the KM-port read of word 0 of each watched neighbour, over
                   every snapshot that overlaps no erase, returns the stored
                   word of the same snapshot (KM-KPV, the scrambler is off) with
                   OKAY: "the KM port sees the logical (unscrambled) data on the
                   bus" (``architecture.adoc:483-485``); on a neighbour whose
                   CTRL read shows lock_use it returns 0 with SLVERR ("Key-data
                   reads return zero with SLVERR", ``architecture.adoc:428-429``).
                   ``lock_use_reads`` can be 0; CHK-KPV-STATE (state WR),
                   CHK-KPV-RETIRED, CHK-KPV-TRAIL and CTRL-KPV-STATE-R-READ show
                   the refusal on every seed. With the scrambler off the
                   port passes the word through (``km_kpv.rdl:183``). The graded reads must include one
                   whose stored word is non-zero. A
                   snapshot overlaps an erase
                   when the CTRL read of the slot or of a neighbour that the
                   snapshot takes before the word reads, or the KM-KPV CTRL tap
                   (``km_kpv_ctrl_o``) at its sync, shows an erase bit set on
                   any slot: "key-data accesses during an erase are not defined"
                   (``architecture.adoc:442-444``). The excluded snapshots are
                   counted in the line, and the graded count must be non-zero.
  CHK-KPV-CYCLE    each of the 52 slots outside the drawn set walks the CTRL
                   life cycle after the warm reset, and each of the 12 drawn
                   slots after the cipher step, from CTRL 0 after the wipe
                   (``phase=drawn``): start 0, lock_write and
                   lock_use set 0x3, a write of 0 keeps 0x3, an erase frees the
                   slot (0), a seal gives 0x9, a write of 0 keeps 0x9, and an
                   erase followed back to back by a write of 0 retires it (0xB);
                   every CTRL write completes with no SLVERR or DECERR
                   (``architecture.adoc:425-437``, "CTRL[64]"; ``:462-465``).
                   Control: CTRL-KPV-CYCLE-CHANGE, each slot reads 0x3, 0, 0x9
                   and 0xB in turn, so a CTRL that ignores writes fails.
                   Control: CTRL-KPV-CYCLE-WR, the KM-AXIV tap of crossbar port
                   0 (KPV) counts one AW and one W handshake per write of the
                   walks (the back-to-back write counts two), so a write that
                   never reaches the KPV fails.
  CHK-KPV-CTRL-SUBWORD  at the end of each walk, a byte store of 0x0F to CTRL
                   lane 1 of the retired slot, a bounded poll until the erase
                   bit reads 0, then a read: CTRL reads 0xB on all 64 slots and
                   the store never answers DECERR. AXI allows a merge of the
                   strobed lanes, a whole-word write or SLVERR with no change
                   (IHI 0022 Issue H.c, B1.1, "Write strobes"); each must give
                   0xB. Merged: lane 1 is RSVD (31:4, sw = r, ``km_kpv.rdl``).
                   Whole word: the W data the tb write capture
                   (``km_axi_wr_data_o``) observed for the store, written to the
                   woset fields, which are set already, and an erase on a
                   sealed slot leaves it retired (``architecture.adoc:431-435``;
                   "repeating the erase changes nothing", ``:462-465``). A store
                   whose W data was not observed fails. The line counts the
                   SLVERR answers and logs the observed W data. Control:
                   CTRL-KPV-SUBWORD-LAND (below).
  CHK-KPV-RESET    CTRL of the 12 drawn slots reads 0 after the power-up cold
                   reset, after a warm reset (SW_RESET_N bit 0) that follows
                   locked, sealed and retired slots, and after a cold reset
                   (rst_ni) that follows CTRL 0x1 on every drawn slot; CTRL of
                   the 52 CHK-KPV-CYCLE slots reads 0 after that cold reset,
                   which follows CTRL 0xB on each of them ("The lock/seal bits
                   clear on warm or cold reset", ``architecture.adoc:442``).
                   ``phase=drawn_retired``: after the drawn walk of
                   CHK-KPV-CYCLE, CTRL of each drawn slot reads 0xB, and 0 after
                   a warm reset (CTRL fields ``resetsignal = WARM_RST_N``,
                   ``reset = 1'b0``, ``km_kpv.rdl:81-141``); a write of
                   lock_write to one of the slots then reads back 0x1, so the
                   port takes writes and seal and lock_use are clear. Every
                   graded CTRL read answers OKAY (``rd_okay``), so a 0 that
                   comes with an error fails. Negative control
                   ``+sep_neg_kpv_warm=skip`` (scratch testlist only): no reset
                   between the two reads, so the check fails with CTRL 0xB,
                   ``rd_okay=1`` and ``relock`` 0xB.
  CTRL-KPV-ERASE-WARM-REACH  at the fall of the KM warm reset
                   (``km_gated_rst_n_probe_o``) of the erase-warm leg, the
                   KM-KPV CTRL tap shows at least one of the leg's 8 slots with
                   the erase bit set, so ``OBS-KPV-ERASE-WARM`` logs a reset
                   that lands during an erase.
  CHK-KPV-NOX      VCS only: no compared KPV read and no KM-KPV snapshot of a
                   graded step holds an X or Z bit; the snapshots of the
                   erase-warm leg are logged only. On Verilator
                   (two-state) the leaf logs ``INFO-BLOCKED CHK-KPV-NOX``.
  CHK-KPV-RSVD     the reserved bits of CTRL (31:4), KPV_SCRAMBLER_CTRL (31:2) and
                   IRQ_STATUS (31:12) read 0 in every read of them that a check
                   of the leaf grades, and in the last load of each erase poll of
                   the life-cycle walk (RDL ``rsvd`` R 0x0). CHK-KPV-SCR-SUBWORD
                   compares the last read of each store group in full. The other
                   poll loads and the IRQ_STATUS reads that the POKE image makes
                   for ``slv`` and ``dec`` are not graded for reserved bits.
  CHK-KPV-SCR-SUBWORD  a byte or halfword store to KPV_SCRAMBLER_CTRL leaves the
                   register unchanged and answers OKAY or SLVERR. Before the
                   scrambler step: stores to lanes 1 to 3 (RSVD 31:2, sw = r) whose
                   data has bits 1:0 at 0. After the ENABLE write and before the
                   LOCK write: a byte store of 0x01 to lane 1 over 0x1. After the lock: stores of 0 that cover lane 0 and a byte
                   store of 0x03 to lane 1 (``swwel``, "When LOCK=1, SW write does
                   not update"; LOCK ``woset``; ``km_kpv.rdl``). AXI allows a merge
                   of the strobed lanes or a whole-word write (IHI 0022 Issue H.c,
                   B1.1, "Write strobes"); the leaf derives the values each allows
                   from the field rules and, for the whole word, from the W data
                   the tb write capture (``km_axi_wr_data_o``) observed for the
                   store; a store whose W data was not observed fails.
                   INFO-KPV-SCR-SUBWORD logs each response. Control
                   CTRL-KPV-SCR-SUBWORD-STATE: ENABLE and LOCK
                   read 0 before the first set, ENABLE alone 1 before the second
                   and both 1 before the third.
  CTRL-KPV-SUBWORD-LAND  each POKE list that holds sub-word stores (CTRL and
                   KPV_SCRAMBLER_CTRL) shows, on the KM AXI-adapter write
                   capture (``km_axi_subword_wr_count_o``, ``km_axi_wr_addr_o``,
                   ``km_axi_wr_strb_o``), one sub-word write handshake per store,
                   in order, each at the word address of its target with the
                   strobes of its lanes, so a store that never reaches the bus
                   fails.
  CHK-KSCR-RST     a warm reset keeps the KPV scrambler enable, lock and key (the
                   24 cells still read D); a cold reset clears KPV_SCRAMBLER_CTRL.
                   Controls: the enable-0 twin cells and the enable-1 cells read D;
                   KPV_SCRAMBLER_KEY reads the written key before the enable and
                   lock writes.
  CHK-WIPE-KPV     a KM_WIPE_CTRL rising edge clears all 1024 KPV words, all 64
                   CTRL, the KPV scrambler key, enable and lock, sets
                   IRQ_STATUS.WIPE_STATE, and the KM CPU runs the next list.
                   Every read of the words, CTRL, the key and
                   KPV_SCRAMBLER_CTRL answers OKAY (``rd_okay``).
                   Control: the vault before the wipe is non-zero.
  CHK-WIPE-SCOPE   the wipe keeps the 8 SRAM words and the mailbox word
                   (SEP_STATUS depth 1) and clears KEY_CTRL.key_valid of all
                   eight accelerator sideload register blocks: the KM-VALID tap
                   reads 0x00 right after the wipe and after the read-back, and
                   each KEY_CTRL reads 0 with OKAY on the KM port. Control: each
                   witness is non-zero before the wipe (KM-VALID 0xFF, each KEY_CTRL reads
                   key_valid).
  CHK-WIPE-EDGE2   a held level and a write of 1 while high set no second
                   WIPE_STATE over 200 host clocks; a 0-then-1 edge sets it again.
                   Controls: the first rising edge sets it;
                   CTRL-WIPE-REWRITE-HIGH, the write of 1 while high answers OKAY
                   and KM_WIPE_CTRL.wipe_state reads 1 with OKAY just before and
                   just after it.
  CHK-KSCR-CIPHER  with the scrambler enabled, two writes of d1 and d2 to one
                   cell change exactly one stored word, and
                   ibox(iplayer(S1)) ^ ibox(iplayer(S2)) == d1 ^ d2 in 32 draws
                   that cover every nibble value in each of the 8 lanes.
  CHK-KSCR-CIPHER-K2  d1 of the last draw rewritten under a second key k2 stores
                   one word W2 with ibox(iplayer(W1)) ^ ibox(iplayer(W2)) == k ^ k2
                   (the tweak uses the logical index, so only the key differs).
  CHK-NONVAC       every control that ``_CONTROLS`` names was graded and seen.

Log only: INFO-BLOCKED CHK-KPV-ERASE-RET and ``INFO-KPV-ERASE-RET LOG`` (the
data words after the erase of a sealed slot: the erase fill is not stated; the
slot state is graded by CHK-KPV-RETIRED and CHK-KPV-RETIRED-REERASE),
``INFO-KPV-ERASE-FILL LOG``, ``INFO-KSCR-COLD LOG`` (KPV cells after a cold reset
are not stated), ``INFO-KPV-RACE-REDRAW`` and
``INFO-KPV-RACE``, and ``INFO-KPV-WIPE-ERR-O`` (PIC vector bit 30 at the wipe).
``OBS-KPV-ERASE-WARM``: a warm reset during a latched erase is not stated; the
line logs the slots with the erase bit set and the changed stored words at the
reset fall, and after release and boot the CTRL and the changed stored words of
each slot. CTRL after the boot is not graded: the erase bit clears when the
erase ends, so a CTRL of 0 does not show that the reset acted on it.

Log only, not stated: ``INFO-KPV-ACCESS``, a word read and write issued right
after an erase write, each with the erase bit of a CTRL read right after that
access, and a KPV_SCRAMBLER_KEY read after the lock; ``INFO-KPV-CYCLE-RACE``,
the number of CHK-KPV-CYCLE slots whose CTRL read right after the back-to-back
write of 0 still shows the erase bit.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from env import sep_km_poke as kp
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog, word_digest
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_reg_meta import SEP_CPU_CTRL
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import agg_from_pic
from km import sep_km_kpv_rand_model as m
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_km_mailbox_seq import KM_STATUS_INBOUND_DEPTH_LSB, KM_STATUS_INBOUND_DEPTH_MASK
from seq_lib.sep_km_poke_seq import SepKmPoke
from seq_lib.sep_sw_reset_seq import SW_RESET_N_BIT, SW_RESET_N_RESET_DEFAULT, SepSwReset

TEST = "sep_km_kpv_rand_test"

# Bounds and test parameters (clk_i cycles or KM loads).
_SEP_RESET_BOUND = 20_000
_ERASE_POLL = 4096
_LEVEL_HOLD_CLKS = 200
# The held-level poll makes _LEVEL_POLL_LOADS IRQ_STATUS loads. The window from
# the read after the second write of 1 to the sync after the poll must last at
# least _LEVEL_WINDOW_MULT x _LEVEL_HOLD_CLKS, so that the poll alone spans more than
# _LEVEL_HOLD_CLKS clocks after the report reads and the sync are taken off.
_LEVEL_POLL_LOADS = 512
_LEVEL_WINDOW_MULT = 4
_WIPE_WINDOW_DELAY = 4000
_WIPE_WINDOW_POLL = 16
_WIPE_WINDOW_BOUND = 400_000

_KM_WIPE_CTRL = SEP_CPU_CTRL.addr("KM_WIPE_CTRL")
_KM_WIPE_BIT = SEP_CPU_CTRL.field_mask("KM_WIPE_CTRL", "wipe_state")
_PIC_KM_UNREC = agg_from_pic("KM unrecoverable error")
_KM_BIT = 1 << SW_RESET_N_BIT["km"]
# Erase-warm leg: slots erased by one fill of CTRL.erase, and the bounded
# waits for the first erase bit after the post and for the KM reset fall.
_ERASE_WARM_N = 8
_ERASE_WARM_RISE_BOUND = 200_000
_ERASE_WARM_SALT = 0x4552_5357 << 32
_NEG_WARM = "sep_neg_kpv_warm"

# Sub-word KPV_SCRAMBLER_CTRL stores (byte offset, size, data). Before the
# lock: lanes 1 to 3, whose bits are RSVD (31:2, sw = r), with data whose bits
# 1:0 are 0, so a whole-word write of data repeated on every lane writes
# ENABLE = LOCK = 0 over a register that reads 0. With ENABLE = 1 and LOCK = 0:
# a lane-1 store whose repeated data writes ENABLE = 1 and a 0 to LOCK (woset).
# After the lock: stores of 0 (swwel, "When LOCK=1, SW write does not update")
# and a lane-1 store whose repeated data writes 1 to LOCK. The grade uses the
# W data the tb write capture observed.
_SCR_CTRL_SUBWORD = ((1, 1, 0xFC), (3, 1, 0xFC), (2, 2, 0xFCFC))
_SCR_CTRL_SUBWORD_ENABLED = ((1, 1, 0x01),)
_SCR_CTRL_SUBWORD_LOCKED = ((0, 1, 0x00), (0, 2, 0x0000), (2, 2, 0x0000), (1, 1, 0x03))

_STATE_BITS = {"W": m.LOCK_WRITE, "R": m.LOCK_USE, "WR": m.LOCK_WRITE | m.LOCK_USE}
# CTRL after a write of one field alone to an erased slot (km_kpv.adoc, "CTRL[64]").
_SET_ALONE = {m.LOCK_WRITE: m.LOCK_WRITE, m.LOCK_USE: m.LOCK_USE, m.ERASE: 0, m.SEAL: m.SEALED}

_REQUIRED = (
    "CHK-KPV-ADDR",
    "CHK-KPV-CTRLW",
    "CHK-KPV-RSVD-WR",
    "CHK-KPV-LOCKW-CTRL",
    "CHK-KPV-STATE",
    "CHK-KPV-ERASE",
    "CHK-KPV-RETIRED",
    "CHK-KPV-RETIRED-REERASE",
    "CHK-KPV-TRAIL",
    "CHK-KPV-NEIGH",
    "CHK-KPV-NEIGH-PORT",
    "CHK-KPV-CYCLE",
    "CHK-KPV-CTRL-SUBWORD",
    "CHK-KPV-SCR-SUBWORD",
    "CHK-KPV-RESET",
    "CHK-KPV-RSVD",
    "CHK-KSCR-RST",
    "CHK-WIPE-KPV",
    "CHK-WIPE-SCOPE",
    "CHK-WIPE-EDGE2",
    "CHK-KSCR-CIPHER",
    "CHK-KSCR-CIPHER-K2",
    "CHK-NONVAC",
)

# The controls that CHK-NONVAC requires.
_CONTROLS = (
    "ctrlw_start_zero",
    "state_free_twin",
    "trail_erase",
    "trail_written",
    "neigh_twin",
    "kscr_key_pre",
    "cycle_change",
    "cycle_change_drawn",
    "wipe_pre_vault",
    "wipe_pre_scope",
    "wipe_first_edge",
    "wipe_rewrite_high",
)

_KPV_READ_OPS = (kp.OP_RD, kp.OP_RDBLK, kp.OP_RDLOOP, kp.OP_POLL)
# Bus writes of one POKE op; a back-to-back write issues two.
_WRITES_PER_OP = {kp.OP_WR: 1, kp.OP_WR2: 2, kp.OP_STB: 1}
# KM-AXIV port bit of the KPV on the KM crossbar (SEP_TB_ARCH.adoc, KM-AXIV).
_KPV_PORT = 1 << 0

# Byte store (byte offset, size, data) to CTRL lane 1, whose bits are RSVD
# (31:4, sw = r). When the W data repeats it on every lane, lane 0 holds 0xF:
# a store that writes the whole word sets lock_write, lock_use, erase and seal
# (woset).
_CTRL_SUBWORD = (1, 1, 0x0F)


def _h(v: int | None) -> str:
    return "X" if v is None else f"0x{v:08x}"


def _hk(v: int) -> str:
    """A scrambler key value: ``_h`` when it is 0, else ``sha:<word_digest>``."""
    return f"sha:{word_digest(v)}" if v else _h(v)


# KM-KPV packs CTRL[s] at [w*s +: w], w the CTRL field width (SEP_TB_ARCH).
_CTRL_TAP_W = m.CTRL_FIELDS.bit_length()
_ERASE_TAP_ALL = sum(m.ERASE << (_CTRL_TAP_W * s) for s in range(m.N_SLOTS))


def _ctrl_after_store(before: int, off: int, size: int, data: int, bus: int | None) -> set[int]:
    """CTRL values AXI allows once a sub-word store to CTRL and its erase end.

    Lanes merged, or the observed W data ``bus`` written as a whole word
    (woset fields; an erase that completes on a sealed slot retires it, on an
    unsealed slot clears CTRL, ``architecture.adoc:431-435``), or SLVERR with
    no change. With no whole-word outcome (W data not observed, or without
    the store data on its strobed lanes) the set is empty, so the grade fails.
    """
    merged, whole = kp.stb_outcomes(before, m.ctrl_addr(0) + off, size, data, m.CTRL_FIELDS, bus)
    if whole is None:
        return set()
    out = {before}
    for v in (before | merged, before | whole):
        if v & m.ERASE:
            v = m.RETIRED if v & m.SEAL else 0
        out.add(v)
    return out


def _scr_after_store(before: int, off: int, size: int, data: int, bus: int | None) -> set[int]:
    """KPV_SCRAMBLER_CTRL values AXI allows after a sub-word store to it.

    Lanes merged or the observed W data ``bus`` written as a whole word, with
    the field rules of ``km_kpv.rdl`` (ENABLE ``swwel`` on LOCK; LOCK
    ``woset``), or SLVERR with no change. With no whole-word outcome (W data
    not observed, or without the store data on its strobed lanes) the set is
    empty, so the grade fails.
    """
    outcomes = kp.stb_outcomes(before, m.SCR_CTRL + off, size, data, m.SCR_FIELDS, bus)
    if outcomes[1] is None:
        return set()
    out = {before}
    for v in outcomes:
        en = before if before & m.SCR_LOCK else v
        out.add((en & m.SCR_ENABLE) | ((before | v) & m.SCR_LOCK))
    return out


def _erase_ops(slot: int) -> list[kp.PokeOp]:
    """Erase ``slot`` and poll (bounded) until the erase bit reads 0."""
    a = m.ctrl_addr(slot)
    return [kp.wr(a, m.ERASE), kp.poll(a, m.ERASE, 0, _ERASE_POLL)]


@dataclass
class _Watch:
    """Neighbour snapshots around every op on one slot."""

    slot: int
    snaps: list[tuple] = field(default_factory=list)
    own: list[int] = field(default_factory=list)
    port: list[tuple] = field(default_factory=list)
    erase_overlap: list[bool] = field(default_factory=list)
    ops: int = 0

    def snap_ops(self) -> list[kp.PokeOp]:
        """CTRL of the slot, CTRL and word 0 of each neighbour, then a sync op at
        which the host takes a KM-KPV snapshot of the neighbours' stored words."""
        ops = [kp.rd(m.ctrl_addr(self.slot))]
        for n in m.neighbours(self.slot):
            ops += [kp.rd(m.ctrl_addr(n)), kp.rd(m.word_addr(n, 0))]
        return [*ops, kp.sync()]


@pyuvm.test()
class sep_km_kpv_rand_test(sep_base_test):
    """KPV slot-state matrix, CTRL rules, neighbours, scrambler across resets, wipe and cipher."""

    required_evidence = _REQUIRED

    # --- transport ---------------------------------------------------------------

    def _check_result(self, r: kp.PokeResult) -> None:
        addr = r.op.words[1] if len(r.op.words) > 1 else None
        kpv_read = (
            r.op.code in _KPV_READ_OPS and addr is not None and m.KPV_BASE <= addr < m.KPV_DATA_END
        )
        if kpv_read:
            self.compared += 1
            if not r.known:
                self.x_words += 1
        elif not r.known:
            raise AssertionError(f"POKE op {r.index} ({r.op.name}) returned an unknown bit")

    async def _run(self, ops, **kw) -> list[kp.PokeResult]:
        kw.setdefault("on_sync", self._tap_sync)
        stores = [op for op in ops if op.code == kp.OP_STB]
        landed: list[tuple[int, int]] = []
        watch = cocotb.start_soon(self._watch_subword(landed)) if stores else None
        cnt0 = self.rd(cocotb.top.km_axi_subword_wr_count_o)
        res = await self.poke.run(ops, allow_unknown=True, **kw)
        if watch is not None:
            watch.cancel()
            delta = (self.rd(cocotb.top.km_axi_subword_wr_count_o) - cnt0) & m.WORD
            self._grade_subword_land(stores, landed, delta)
        for r in res:
            self._check_result(r)
        return res

    async def _watch_subword(self, landed: list[tuple[int, int]]) -> None:
        """Append (address, strobes) of each sub-word write handshake of the KM AXI adapter."""
        top = cocotb.top
        prev = self.rd(top.km_axi_subword_wr_count_o)
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            cur = self.rd(top.km_axi_subword_wr_count_o)
            if cur != prev:
                landed.append((self.rd(top.km_axi_wr_addr_o), self.rd(top.km_axi_wr_strb_o)))
                prev = cur

    def _grade_subword_land(
        self, stores: list[kp.PokeOp], landed: list[tuple[int, int]], delta: int
    ) -> None:
        """Each store of a POKE list is one sub-word write at its word address and lanes."""
        want = []
        for op in stores:
            addr, size = op.words[1], (op.words[0] >> 16) & 0xFFFF
            want.append((addr & ~3, ((1 << size) - 1) << (addr & 3)))
        bad = [
            f"{i}:{_h(w[0])}/0x{w[1]:x}->{_h(g[0])}/0x{g[1]:x}"
            for i, (w, g) in enumerate(zip(want, landed, strict=False))
            if w != g
        ]
        self.chk.ctrl(
            "KPV-SUBWORD-LAND",
            landed == want and delta == len(stores),
            stores=len(stores),
            count_delta=delta,
            landed=len(landed),
            first_addr=_h(want[0][0]),
            first_strb=f"0x{want[0][1]:x}",
            first_bad=",".join(bad[:4]) or "-",
        )

    async def _count_kpv_writes(self, n: dict[str, int]) -> None:
        """Count the AW and W handshakes of the KPV port of the KM crossbar, once per clock."""
        top = cocotb.top
        while True:
            await FallingEdge(top.clk_i)
            await ReadOnly()
            n["aw"] += self.rd(top.km_cpu_axi_port_aw_hs_o, _KPV_PORT)
            n["w"] += self.rd(top.km_cpu_axi_port_w_hs_o, _KPV_PORT)

    async def _count_landed(self, name: str, groups: list[list[kp.PokeOp]], run, **tag):
        """Await ``run`` while counting KPV-port write handshakes; every write of
        ``groups`` must reach the port (CTRL-<name>). ``tag`` goes on the line."""
        n_wr = sum(_WRITES_PER_OP.get(op.code, 0) for g in groups for op in g)
        hs = {"aw": 0, "w": 0}
        counter = cocotb.start_soon(self._count_kpv_writes(hs))
        try:
            out = await run
        finally:
            counter.cancel()
        self.chk.ctrl(
            name,
            hs["aw"] == n_wr and hs["w"] == n_wr,
            **tag,
            writes=n_wr,
            aw_hs=hs["aw"],
            w_hs=hs["w"],
        )
        return out

    async def _run_groups(self, groups: list[list[kp.PokeOp]]) -> list[list[kp.PokeResult]]:
        """Run op groups packed into as few lists as fit; a group never splits."""
        out: list[list[kp.PokeResult]] = []
        batch: list[list[kp.PokeOp]] = []
        words = slots = 0

        async def flush() -> None:
            if not batch:
                return
            res = await self._run([op for g in batch for op in g])
            i = 0
            for g in batch:
                out.append(res[i : i + len(g)])
                i += len(g)
            batch.clear()

        for g in groups:
            gw, gs = kp.list_words(g), kp.list_slots(g)
            if words + gw > kp.BUF_WORDS or slots + gs > kp.N_SLOTS:
                await flush()
                words = slots = 0
            batch.append(g)
            words += gw
            slots += gs
        await flush()
        return out

    @staticmethod
    def _erase_done(res: list[kp.PokeResult], slot: int) -> None:
        poll = res[-1]
        if poll.data[0] & m.ERASE:
            raise AssertionError(
                f"erase of slot {slot} did not end within {poll.data[1]} loads: "
                f"CTRL={_h(poll.data[0])} (bounded wait expired)"
            )

    @staticmethod
    def _rd_okay(res: list[kp.PokeResult]) -> bool:
        """Every reported slot of ``res`` answered with no SLVERR or DECERR.

        A refused read returns 0, so a check that expects 0 needs this as well.
        """
        return all(
            r.flags_known
            and all(f.clean and f.slv == 0 and f.dec == 0 for f in r.flags if f is not None)
            for r in res
        )

    def _ctrl(self, v: int) -> int:
        self.rsvd["CTRL"] |= v & ~m.CTRL_FIELDS & m.WORD
        return v & m.CTRL_FIELDS

    def _scr(self, v: int) -> int:
        self.rsvd["KPV_SCRAMBLER_CTRL"] |= v & ~m.SCR_FIELDS & m.WORD
        return v & m.SCR_FIELDS

    def _irq(self, v: int) -> int:
        self.rsvd["IRQ_STATUS"] |= v & ~m.IRQ_FIELDS & m.WORD
        return v & m.IRQ_WIPE

    def _draw(self, name: str, value) -> None:
        self.logger.info("INFO-DRAW %s=%s", name, value)

    async def _watched(self, w: _Watch, groups: list[list[kp.PokeOp]]) -> list[list[kp.PokeResult]]:
        """Run ``groups`` on slot ``w.slot`` with a neighbour snapshot before and after each."""
        seq: list[list[kp.PokeOp]] = []
        for g in groups:
            seq.append(w.snap_ops())
            seq.append(g)
        seq.append(w.snap_ops())
        # Index in self.taps of the snapshot taken at the sync op that ends each
        # neighbour read group (groups may hold syncs of their own).
        # self.group_taps[i] lists the snapshot indices of the syncs in groups[i].
        tap = len(self.taps)
        snap_tap: list[int] = []
        self.group_taps = []
        for k, g in enumerate(seq):
            own_taps = []
            for op in g:
                if op.code == kp.OP_SYNC:
                    if k % 2 == 0:
                        snap_tap.append(tap)
                    else:
                        own_taps.append(tap)
                    tap += 1
            if k % 2:
                self.group_taps.append(own_taps)
        res = await self._run_groups(seq)
        nbs = m.neighbours(w.slot)
        for k in range(0, len(res), 2):
            snap = res[k]
            stored = self.taps[snap_tap[k // 2]]
            w.own.append(self._ctrl(snap[0].value))
            # Graded: neighbour CTRL and the 16 stored words from KM-KPV (the
            # scrambler is off in steps 6 to 9, so slot n is tap words 16 n to
            # 16 n + 15), and the port read of word 0: the stored word with
            # OKAY, or 0 with SLVERR on a neighbour with lock_use set.
            w.snaps.append(
                tuple(
                    (
                        self._ctrl(snap[1 + 2 * j].value),
                        tuple(stored[n * m.N_WORDS : (n + 1) * m.N_WORDS]),
                    )
                    for j, n in enumerate(nbs)
                )
            )
            w.port.append(
                tuple(
                    (
                        snap[2 + 2 * j].value if snap[2 + 2 * j].known else None,
                        snap[2 + 2 * j].slv,
                        (0, 1)
                        if snap[1 + 2 * j].value & m.LOCK_USE
                        else (stored[n * m.N_WORDS], 0),
                    )
                    for j, n in enumerate(nbs)
                )
            )
            w.erase_overlap.append(
                bool(snap[0].value & m.ERASE)
                or any(snap[1 + 2 * j].value & m.ERASE for j in range(len(nbs)))
                or self.tap_erase[snap_tap[k // 2]]
            )
        w.ops += len(groups)
        if not any(x is w for x in self.watches):
            self.watches.append(w)
        return [res[k] for k in range(1, len(res), 2)]

    async def _tap_sync(self, _k: int) -> None:
        """At a sync op of a tapped write: keep a KM-KPV snapshot."""
        words, x = self._snapshot()
        self.x_snap_bits += x
        self.taps.append(words)
        ctrl = self.rd(cocotb.top.km_kpv_ctrl_o, allow_unknown=True)
        self.tap_erase.append(bool(ctrl & _ERASE_TAP_ALL))
        return None

    @staticmethod
    def _tapped_wr(addr: int, value: int) -> list[kp.PokeOp]:
        """A key write with a KM-KPV snapshot before and after it."""
        return [kp.sync(), kp.wr(addr, value), kp.sync()]

    def _tap_kept(self, first: int, slot: int) -> bool:
        """The 16 stored words of ``slot`` are the same in snapshots ``first`` and ``first + 1``.

        The scrambler is off in the state walk, so the stored words of slot s are
        the tap words s x 16 to s x 16 + 15.
        """
        lo, hi = slot * m.N_WORDS, (slot + 1) * m.N_WORDS
        return self.taps[first][lo:hi] == self.taps[first + 1][lo:hi]

    def _snapshot(self) -> tuple[list[int], int]:
        """KM-KPV tap: the 1024 stored words and the number of X or Z bits."""
        sig = cocotb.top.km_kpv_words_o
        value = sig.value
        x_bits = 0
        if not isinstance(value, int):
            bits = getattr(value, "binstr", None)
            if bits is None:
                bits = str(value)
            x_bits = sum(1 for c in bits if c not in "01")
        whole = self.rd(sig, allow_unknown=True)
        return [(whole >> (32 * i)) & m.WORD for i in range(m.N_KPV_WORDS)], x_bits

    async def _erase_rises(self, slot: int, groups_coro) -> tuple:
        """Run ``groups_coro`` and count the rises of CTRL[slot].erase on the KM-KPV tap.

        Each erase write that the slot takes sets the bit until the erase
        completes (``km_kpv.adoc``, "CTRL[64]": hardware self-clears the bit when
        the erase completes), so the count equals the number of erase writes.
        """
        bit = _CTRL_TAP_W * slot + m.ERASE.bit_length() - 1
        state = {"run": True, "rises": 0}

        async def watch() -> None:
            prev = 0
            while state["run"]:
                await RisingEdge(cocotb.top.clk_i)
                cur = (self.rd(cocotb.top.km_kpv_ctrl_o, allow_unknown=True) >> bit) & 1
                state["rises"] += cur and not prev
                prev = cur

        task = cocotb.start_soon(watch())
        res = await groups_coro
        await RisingEdge(cocotb.top.clk_i)
        state["run"] = False
        await task
        return res, state["rises"]

    async def _wipe_ctrl(self, value: int) -> int:
        """Write KM_WIPE_CTRL; returns the write response code."""
        seq = SepAxiAccessSeq(
            "km_wipe_ctrl", op=SepAxiOp.WRITE, addr=_KM_WIPE_CTRL, wdata=value, size=2
        )
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"KM_WIPE_CTRL write {_h(value)} not OKAY")
        return seq.resp_code

    async def _wipe_level(self) -> tuple[int, bool]:
        """Read KM_WIPE_CTRL: the wipe_state bit, and whether the read answered OKAY."""
        seq = SepAxiAccessSeq("km_wipe_level", op=SepAxiOp.READ, addr=_KM_WIPE_CTRL, size=2)
        await self.start_seq(seq)
        return seq.rdata & _KM_WIPE_BIT, seq.resp_ok

    @staticmethod
    def _key_valid_sets() -> list[kp.PokeOp]:
        """KEY_CTRL.key_valid = 1 in each of the eight sideload register blocks."""
        return [kp.wr(b.ctrl, b.valid) for b in m.KEY_BANKS]

    def _key_valid(self) -> int:
        """KM-VALID tap: bit i is KEY_CTRL.key_valid of ``m.KEY_BANKS[i]``."""
        return self.rd_known(cocotb.top.km_engine_key_valid_o, m.ALL_KEY_BANKS)

    async def _mbox_depth(self) -> int:
        st = await self.poke.mbox.read_status()
        return (st >> KM_STATUS_INBOUND_DEPTH_LSB) & KM_STATUS_INBOUND_DEPTH_MASK

    async def _wait_sep_reset_n(self) -> None:
        for _ in range(_SEP_RESET_BOUND):
            await RisingEdge(cocotb.top.clk_i)
            if self.rd(cocotb.top.dbg_sep_reset_n_o, allow_unknown=True):
                return
        raise AssertionError(f"dbg_sep_reset_n_o did not read 1 within {_SEP_RESET_BOUND} clocks")

    async def _count_clks(self) -> None:
        while self._clk_run:
            await RisingEdge(cocotb.top.clk_i)
            self._clk_count += 1

    def _gate(self, on: bool) -> None:
        if on:
            open_graded_window(TEST, self.logger)
        else:
            close_graded_window(self.logger)

    # --- scenario ----------------------------------------------------------------

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("INFO-SEED seed=%d", seed)
        self.seed = seed
        self.rng = SepSeededRng(seed)
        self.plan = m.draw_plan(self.rng)
        for name, value in self.plan.draws:
            self._draw(name, value)
        self.chk = SepChkLog(self, TEST, seed)
        self.vcs = "verilator" not in str(getattr(cocotb, "SIM_NAME", "") or "").lower()
        self.compared = 0
        self.x_words = 0
        self.x_snap_bits = 0
        self.rsvd = {"CTRL": 0, "KPV_SCRAMBLER_CTRL": 0, "IRQ_STATUS": 0}
        self.rsvd_mask = {
            "CTRL": ~m.CTRL_FIELDS & m.WORD,
            "KPV_SCRAMBLER_CTRL": ~m.SCR_FIELDS & m.WORD,
            "IRQ_STATUS": ~m.IRQ_FIELDS & m.WORD,
        }
        self.watches: list[_Watch] = []
        self.controls: dict[str, bool] = {}
        self.taps: list[list[int]] = []
        self.tap_erase: list[bool] = []

        # Step 1: cold reset, KM release, start marker.
        self._gate(False)
        await self.bring_up_no_cpu()
        await self._wait_sep_reset_n()
        self.swrst = SepSwReset(self)
        self.poke = SepKmPoke(self)
        await self.swrst.release("km")
        await self.poke.wait_boot()
        self._gate(True)

        await self._step_power_up()
        await self._step_define()
        await self._step_addr_walk_and_sweep()
        await self._step_ctrl_reserved()
        await self._step_lockw_ctrl()
        await self._step_ctrl_rules()
        await self._step_state_walk()
        await self._step_race()
        await self._step_trail()
        self._grade_neighbours()
        await self._step_scrambler()
        await self._step_warm()
        await self._step_cycle()
        await self._step_cold()
        await self._step_erase_warm()
        await self._step_wipe()
        await self._step_level_and_edge()
        await self._step_cipher()
        await self._step_cycle_drawn()
        await self._step_warm_retired()
        await self._step_end()
        self.chk.finish()

    # Step 2.
    async def _step_power_up(self) -> None:
        res = await self._run([kp.rd(m.ctrl_addr(s)) for s in self.plan.drawn])
        ctrl = [self._ctrl(r.value) for r in res]
        rd_okay = self._rd_okay(res)
        self.chk.ok(
            "KPV-RESET",
            all(c == 0 for c in ctrl) and rd_okay,
            kind="cold",
            point="power_up",
            slots=len(ctrl),
            set_before=0,
            ctrl=_h(max(ctrl)),
            rd_okay=rd_okay,
        )

    # Step 3.
    async def _step_define(self) -> None:
        slots = sorted({n for s in self.plan.drawn for n in (s, *m.neighbours(s))})
        res = await self._run_groups([_erase_ops(s) for s in slots])
        for s, r in zip(slots, res, strict=True):
            self._erase_done(r, s)
        self.chk.info("KPV-DEFINE", erased_slots=len(slots))

    # Steps 4 and 5.
    async def _step_addr_walk_and_sweep(self) -> None:
        p = self.plan
        cells = list(p.cells.items())
        groups = [[kp.wr(m.word_addr(s, w), v)] for (s, w), v in cells]
        groups += [[kp.rd(m.word_addr(s, w))] for (s, w), _ in cells]
        groups += [[kp.rd(m.ctrl_addr(s))] for s in p.drawn]
        res = await self._run_groups(groups)
        n = len(cells)
        reads = {cells[i][0]: res[n + i][0].value for i in range(n)}
        ctrl = [self._ctrl(res[2 * n + i][0].value) for i in range(len(p.drawn))]
        alias = sum(1 for (cell, v) in cells if reads[cell] != v)
        ctrl_bad = sum(1 for c in ctrl if c != 0)
        twin = all(reads[(s + 1, 0)] != reads[(s, 0)] for s in p.drawn if s + 1 < m.N_SLOTS)
        self.chk.ctrl("KPV-ADDR-NEXT", twin, pairs=sum(1 for s in p.drawn if s + 1 < m.N_SLOTS))

        sweep_groups = []
        for s in p.sweep_order:
            sweep_groups.append(
                [
                    *_erase_ops(s),
                    kp.wr(m.word_addr(s, 0), p.sweep_values[s]),
                    kp.rd(m.word_addr(s, 0)),
                    kp.rd(m.ctrl_addr(s)),
                ]
            )
        sres = await self._run_groups(sweep_groups)
        sweep_ok = 0
        for s, r in zip(p.sweep_order, sres, strict=True):
            self._erase_done(r[:2], s)
            if r[3].value == p.sweep_values[s] and self._ctrl(r[4].value) == 0:
                sweep_ok += 1
        self.chk.ok(
            "KPV-ADDR",
            alias == 0 and ctrl_bad == 0 and sweep_ok == m.N_SLOTS,
            cells=n,
            alias=alias,
            ctrl_nonzero=ctrl_bad,
            sweep_slots=len(p.sweep_order),
            sweep_ok=sweep_ok,
        )

    # Step 6, reserved bits. Runs on the CTRL-rule slots of lock_write and
    # lock_use before the CTRL-rule sequences, which start with an erase.
    async def _step_ctrl_reserved(self) -> None:
        p = self.plan
        rsvd = m.WORD & ~m.CTRL_FIELDS
        for f in (m.LOCK_WRITE, m.LOCK_USE):
            s = p.ctrlw_slots[f]
            a = m.ctrl_addr(s)
            groups = [
                _erase_ops(s),
                [kp.rd(a)],
                [kp.wr(a, rsvd)],
                [kp.rd(a)],
                [kp.wr(a, f | rsvd)],
                [kp.rd(a)],
            ]
            res = await self._count_landed(
                "KPV-RSVD-WR-LANDED",
                groups,
                self._watched(_Watch(s), groups),
                slot=s,
                field=m.FIELD_NAME[f],
            )
            self._erase_done(res[0], s)
            start, rd_rsvd, rd_f = (res[k][0].value for k in (1, 3, 5))
            for v in (start, rd_rsvd, rd_f):
                self._ctrl(v)
            exp_f = f
            wr = (res[2][0], res[4][0])
            self.chk.ok(
                "KPV-RSVD-WR",
                start == 0
                and rd_rsvd == 0
                and rd_f == exp_f
                and all(w.flags_known and w.slv == 0 and w.dec == 0 for w in wr),
                contract="key_manager/regs/km_kpv.rdl:144-149",
                slot=s,
                field=m.FIELD_NAME[f],
                start=_h(start),
                wr_rsvd=_h(rsvd),
                rd_rsvd=_h(rd_rsvd),
                wr_f=_h(f | rsvd),
                rd_f=_h(rd_f),
                exp_f=_h(exp_f),
                wr_slv=f"{wr[0].slv},{wr[1].slv}",
                wr_dec=f"{wr[0].dec},{wr[1].dec}",
            )

    # Step 6, a CTRL write on a write-locked slot. Runs on the lock_write slot
    # that _step_ctrl_reserved leaves holding lock_write alone; the erase that
    # starts its CTRL-rule sequence frees it, as no seal is set.
    async def _step_lockw_ctrl(self) -> None:
        s = self.plan.ctrlw_slots[m.LOCK_WRITE]
        a = m.ctrl_addr(s)
        wv = m.LOCK_USE
        res = await self._watched(_Watch(s), [[kp.rd(a)], [kp.wr(a, wv)], [kp.rd(a)]])
        pre, post = self._ctrl(res[0][0].value), self._ctrl(res[2][0].value)
        w = res[1][0]
        exp = m.LOCK_WRITE | m.LOCK_USE
        self.chk.ctrl("KPV-LOCKW-CTRL-PRE", pre == m.LOCK_WRITE, slot=s, pre=_h(pre))
        self.chk.ok(
            "KPV-LOCKW-CTRL",
            post == exp and w.flags_known and w.slv == 0 and w.dec == 0,
            contract="key_manager/doc/architecture.adoc:425-429,key_manager/regs/km_kpv.rdl:86-107",
            slot=s,
            pre=_h(pre),
            wr=_h(wv),
            wr_slv=w.slv,
            wr_dec=w.dec,
            rd=_h(post),
            exp=_h(exp),
        )

    # Step 6.
    async def _step_ctrl_rules(self) -> None:
        p = self.plan
        counts = {"write0_free": 0, "write0_keeps": 0, "set_only": 0, "triple_same": 0, "or_ok": 0}
        start_zero = True
        for f, s in p.ctrlw_slots.items():
            g = p.ctrlw_g[f]
            a = m.ctrl_addr(s)
            wf = [kp.wr(a, f)] + ([kp.poll(a, m.ERASE, 0, _ERASE_POLL)] if f == m.ERASE else [])
            lock = f != m.ERASE
            # The CTRL reads in order: start, after write 0, after F, [after write 0
            # for a lock field], after the second, third and fourth F, after G. The
            # last three F writes have only reads between them, so they are three identical
            # writes in a row.
            groups = [_erase_ops(s), [kp.rd(a)], [kp.wr(a, 0)], [kp.rd(a)], wf, [kp.rd(a)]]
            if lock:
                groups += [[kp.wr(a, 0)], [kp.rd(a)]]
            groups += [wf, [kp.rd(a)], wf, [kp.rd(a)], wf, [kp.rd(a)], [kp.wr(a, g)], [kp.rd(a)]]
            res, rises = await self._count_landed(
                "KPV-CTRLW-LANDED",
                groups,
                self._erase_rises(s, self._watched(_Watch(s), groups)),
                slot=s,
                field=m.FIELD_NAME[f],
            )
            self._erase_done(res[0], s)
            vals = []
            wr_n = wr_ok = 0
            for grp, r in zip(groups, res, strict=True):
                if grp is wf and f == m.ERASE:
                    self._erase_done(r, s)
                if grp[0].code == kp.OP_RD:
                    vals.append(self._ctrl(r[0].value))
                elif grp[0].code == kp.OP_WR:
                    wr_n += 1
                    wr_ok += r[0].flags_known and r[0].slv == 0 and r[0].dec == 0
            c_start, c_w0, c_set = vals[0], vals[1], vals[2]
            rest = vals[3:]
            c_keep = rest.pop(0) if lock else None
            c_r2, c_r3, c_r4, c_or = rest
            exp_set = _SET_ALONE[f]
            exp_or = _SET_ALONE[g] if f == m.ERASE else exp_set | _SET_ALONE[g]
            start_zero &= c_start == 0
            counts["write0_free"] += c_w0 == 0
            counts["set_only"] += c_set == exp_set
            if lock:
                counts["write0_keeps"] += c_keep == exp_set
            counts["triple_same"] += c_r2 == exp_set and c_r3 == exp_set and c_r4 == exp_set
            counts["or_ok"] += c_or == exp_or
            # The start erase, plus the four erase writes of an erase cell.
            erase_writes = 1 + (4 if f == m.ERASE else 0)
            self.chk.ctrl(
                "KPV-CTRLW-ERASE",
                rises == erase_writes and wr_ok == wr_n,
                slot=s,
                wr_ok=f"{wr_ok}/{wr_n}",
                field=m.FIELD_NAME[f],
                g=m.FIELD_NAME[g],
                erase_writes=erase_writes,
                erase_rises=rises,
                start=_h(c_start),
                w0=_h(c_w0),
                set=_h(c_set),
                keep="-" if c_keep is None else _h(c_keep),
                r2=_h(c_r2),
                r3=_h(c_r3),
                r4=_h(c_r4),
                orv=_h(c_or),
                exp_set=_h(exp_set),
                exp_or=_h(exp_or),
            )
        self.controls["ctrlw_start_zero"] = self.chk.ctrl("KPV-CTRLW-START", start_zero)
        self.chk.ok(
            "KPV-CTRLW",
            counts["write0_free"] == 4
            and counts["write0_keeps"] == 3
            and counts["set_only"] == 4
            and counts["triple_same"] == 4
            and counts["or_ok"] == 4,
            slots=list(p.ctrlw_slots.values()),
            **counts,
        )

    # Step 7.
    async def _step_state_walk(self) -> None:
        p = self.plan
        twin_ok = True
        for s in p.walk_slots:
            wk = p.walk_word[s]
            wa, ca = m.word_addr(s, wk), m.ctrl_addr(s)
            base = m.word_addr(s, 0)
            w = _Watch(s)

            vf = m.nz_word(self.rng)
            self._draw(f"walk_free_value_s{s}", _h(vf))
            fr = await self._watched(w, [[kp.wr(wa, vf)], [kp.rd(wa)]])
            free_twin = fr[0][0].slv == 0 and fr[1][0].value == vf and fr[1][0].slv == 0
            twin_ok &= free_twin
            self.chk.ctrl(
                "KPV-STATE-FREE",
                free_twin,
                slot=s,
                wr_slv=fr[0][0].slv,
                rd=_h(fr[1][0].value),
                rd_slv=fr[1][0].slv,
            )

            for st in p.walk_order[s]:
                rec = m.distinct_words(self.rng, m.N_WORDS)
                vne = m.nz_word(self.rng, (rec[wk],))
                self._draw(f"walk_{st}_s{s}", f"rec0={_h(rec[0])},wr={_h(vne)}")
                groups = [
                    [kp.wrblk(base, rec)],
                    [kp.wr(ca, _STATE_BITS[st])],
                    self._tapped_wr(wa, vne) if st in ("R", "WR") else [kp.wr(wa, vne)],
                    [kp.rd(wa)],
                    [kp.wr(ca, 0)],
                    _erase_ops(s),
                ]
                if st in ("R", "WR"):
                    new = [m.nz_word(self.rng, (rec[i],)) for i in range(m.N_WORDS)]
                    self._draw(f"walk_new_{st}_s{s}", _h(new[0]))
                    groups += [
                        [kp.rdblk(base, m.N_WORDS)],
                        [kp.rd(ca)],
                        [kp.wrblk(base, new)],
                        [kp.rdblk(base, m.N_WORDS)],
                    ]
                res = await self._watched(w, groups)
                self._erase_done(res[5], s)
                wr = res[2][1] if st in ("R", "WR") else res[2][0]
                wr_slv, rd, rd_slv = wr.slv, res[3][0].value, res[3][0].slv
                if st == "W":
                    graded = rd == rec[wk] and rd_slv == 0
                    self.chk.ctrl("KPV-STATE-W-WRITE", wr_slv == 1, slot=s, wr_slv=wr_slv)
                elif st == "R":
                    landed = self.taps[self.group_taps[2][0] + 1][s * m.N_WORDS + wk]
                    graded = wr_slv == 0 and landed == vne
                    self.chk.ctrl(
                        "KPV-STATE-R-READ",
                        rd == 0 and rd_slv == 1,
                        slot=s,
                        rd=_h(rd),
                        rd_slv=rd_slv,
                    )
                else:
                    first = self.group_taps[2][0]
                    kept = self._tap_kept(first, s)
                    # The tap slice of slot s holds the words just stored there,
                    # so the kept compare reads slot s and not another range.
                    lo, hi = s * m.N_WORDS, (s + 1) * m.N_WORDS
                    self.chk.ctrl(
                        "KPV-TAP-SLOT",
                        self.taps[first][lo:hi] == list(rec),
                        slot=s,
                        tap_w0=_h(self.taps[first][lo]),
                        stored_w0=_h(rec[0]),
                    )
                    graded = wr_slv == 1 and kept and rd == 0 and rd_slv == 1
                fields = {"wr_slv": wr_slv}
                if st == "R":
                    fields["wr_landed"] = int(landed == vne)
                if st == "WR":
                    fields["wr_dropped"] = kept
                self.chk.ok(
                    "KPV-STATE", graded, slot=s, state=st, **fields, rd=_h(rd), rd_slv=rd_slv
                )
                if st in ("R", "WR"):
                    after = res[6]
                    ctrl = self._ctrl(res[7][0].value)
                    slv_bits = [f.slv for f in after[0].flags]
                    rewrite = res[9][0].data
                    rewrite_ok = sum(1 for i in range(m.N_WORDS) if rewrite[i] == new[i])
                    same = sum(1 for i in range(m.N_WORDS) if after[0].data[i] == rec[i])
                    self.chk.ok(
                        "KPV-ERASE",
                        ctrl == 0 and not any(slv_bits) and rewrite_ok == m.N_WORDS,
                        slot=s,
                        state=st,
                        ctrl=f"0x{ctrl:x}",
                        rd_slv=int(any(slv_bits)),
                        rewrite_ok=rewrite_ok,
                    )
                    self.logger.info(
                        "INFO-KPV-ERASE-FILL LOG slot=%d state=%s words_same=%d", s, st, same
                    )

            # Sealed state, then the erase that retires the slot.
            rec = m.distinct_words(self.rng, m.N_WORDS)
            vne = m.nz_word(self.rng, (rec[wk],))
            self._draw(f"walk_sealed_s{s}", f"rec0={_h(rec[0])},wr={_h(vne)}")
            groups = [
                [kp.wrblk(base, rec)],
                [kp.wr(ca, m.SEAL)],
                [kp.rd(ca)],
                [kp.wr(wa, vne)],
                [kp.rd(wa)],
                [kp.wr(ca, 0)],
                _erase_ops(s),
                [kp.rd(ca)],
            ]
            res = await self._watched(w, groups)
            self._erase_done(res[6], s)
            sealed_ctrl = self._ctrl(res[2][0].value)
            self.chk.ctrl("KPV-STATE-SEAL", sealed_ctrl == m.SEALED, slot=s, ctrl=_h(sealed_ctrl))
            wr_slv, rd, rd_slv = res[3][0].slv, res[4][0].value, res[4][0].slv
            self.chk.ok(
                "KPV-STATE",
                wr_slv == 1 and rd == rec[wk] and rd_slv == 0,
                slot=s,
                state="sealed",
                wr_slv=wr_slv,
                rd=_h(rd),
                rd_slv=rd_slv,
            )
            retired_ctrl = self._ctrl(res[7][0].value)
            stored, xb = self._snapshot()
            self.x_snap_bits += xb
            words = stored[s * m.N_WORDS : (s + 1) * m.N_WORDS]
            self.chk.blocked("KPV-ERASE-RET", "erase_fill_not_stated")
            self.logger.info(
                "INFO-KPV-ERASE-RET LOG slot=%d state=sealed words_same=%d stored=%s",
                s,
                sum(1 for i in range(m.N_WORDS) if words[i] == rec[i]),
                [_h(v) for v in words],
            )

            # Retired state.
            vr = m.nz_word(self.rng)
            self._draw(f"walk_retired_value_s{s}", _h(vr))
            groups = [
                [kp.rd(wa)],
                self._tapped_wr(wa, vr),
                _erase_ops(s),
                [kp.rd(wa)],
                self._tapped_wr(wa, vr),
                [kp.rd(ca), kp.wr(ca, 0), kp.rd(ca)],
            ]
            res, rises = await self._count_landed(
                "KPV-RETIRED-LANDED",
                groups,
                self._erase_rises(s, self._watched(w, groups)),
                slot=s,
            )
            self._erase_done(res[2], s)
            self.chk.ctrl(
                "KPV-RETIRED-ERASE", rises == 1, slot=s, erase_writes=1, erase_rises=rises
            )
            r1, w1, r2, w2 = res[0][0], res[1][1], res[3][0], res[4][1]
            kept1 = self._tap_kept(self.group_taps[1][0], s)
            kept2 = self._tap_kept(self.group_taps[4][0], s)
            final = self._ctrl(res[5][0].value)
            wr0 = res[5][1]
            after_wr0 = self._ctrl(res[5][2].value)
            self.chk.ok(
                "KPV-RETIRED-REERASE",
                final == m.RETIRED and wr0.slv == 0 and wr0.dec == 0 and after_wr0 == m.RETIRED,
                contract="key_manager/doc/architecture.adoc:424-437,"
                "key_manager/doc/architecture.adoc:462-465",
                slot=s,
                ctrl=_h(final),
                wr0_slv=wr0.slv,
                wr0_dec=wr0.dec,
                ctrl_after_wr0=_h(after_wr0),
                expect=_h(m.RETIRED),
            )
            self.chk.ok(
                "KPV-RETIRED",
                retired_ctrl == m.RETIRED
                and r1.value == 0
                and r1.slv == 1
                and w1.slv == 1
                and kept1
                and r2.value == 0
                and r2.slv == 1
                and w2.slv == 1
                and kept2,
                slot=s,
                ctrl=f"0x{retired_ctrl:X}",
                rd=_h(r1.value),
                rd_slv=r1.slv,
                wr_dropped=kept1,
                wr_slv=w1.slv,
                after_reerase_rd=_h(r2.value),
                after_reerase_rd_slv=r2.slv,
                after_reerase_wr_dropped=kept2,
                after_reerase_wr_slv=w2.slv,
                ctrl_control=f"0x{final:X}",
            )
        self.controls["state_free_twin"] = self.chk.ctrl("KPV-STATE-TWIN", twin_ok)

    # Step 8.
    async def _step_race(self) -> None:
        p = self.plan
        tries = [p.race_slot, *p.race_extra[:4]]
        graded = None
        n = 0
        for s in tries:
            n += 1
            a = m.ctrl_addr(s)
            res = await self._watched(
                _Watch(s),
                [
                    [kp.wr2(a, m.ERASE, a, m.SEAL, readback=True)],
                    [kp.poll(a, m.ERASE, 0, _ERASE_POLL)],
                    [kp.rd(a)],
                ],
            )
            self._erase_done(res[1], s)
            after_seal = self._ctrl(res[0][0].value)
            final = self._ctrl(res[2][0].value)
            if after_seal & m.ERASE:
                graded = (s, after_seal, final)
                break
            self.logger.info(
                "INFO-KPV-RACE-REDRAW slot=%d case=finished ctrl_after_seal=%s ctrl_final=%s",
                s,
                _h(after_seal),
                _h(final),
            )
        self.logger.info("INFO-KPV-RACE graded=%d tries=%d", int(graded is not None), n)

        self._gate(False)
        cs = p.race_extra[4]
        a = m.ctrl_addr(cs)
        res = await self._watched(_Watch(cs), [_erase_ops(cs), [kp.wr(a, m.SEAL)], [kp.rd(a)]])
        self._erase_done(res[0], cs)
        control = self._ctrl(res[2][0].value)
        self._gate(True)
        self.chk.ctrl("KPV-RACE-SEQ", control == m.SEALED, slot=cs, ctrl=_h(control))
        if graded is not None:
            s, after_seal, final = graded
            self.chk.ok(
                "KPV-RACE",
                final == m.RETIRED,
                slot=s,
                erase_seen=1,
                tries=n,
                ctrl=f"0x{final:X}",
                control=f"0x{control:X}",
            )

    # Step 9.
    async def _step_trail(self) -> None:
        p = self.plan
        s, k = p.trail_slot, p.trail_k
        base = m.word_addr(s, 0)
        w = _Watch(s)
        groups = [_erase_ops(s), [kp.rdblk(base, m.N_WORDS)]]
        res, rises = await self._erase_rises(s, self._watched(w, groups))
        self._erase_done(res[0], s)
        self.controls["trail_erase"] = self.chk.ctrl(
            "KPV-TRAIL-ERASE", rises == 1, slot=s, erase_writes=1, erase_rises=rises
        )
        e = list(res[1][0].data)
        vals = [m.nz_word(self.rng, (e[i],)) for i in range(k)]
        self._draw("trail_values", [_h(v) for v in vals])
        res = await self._watched(
            w,
            [
                [kp.wrblk(base, vals)],
                [kp.rdblk(base, m.N_WORDS)],
                [kp.wr(m.ctrl_addr(s), m.LOCK_USE)],
                [kp.rdblk(m.word_addr(s, k), m.N_WORDS - k)],
            ],
        )
        after = res[1][0].data
        locked = res[3][0]
        written = sum(1 for i in range(k) if after[i] == vals[i])
        kept = sum(1 for i in range(k, m.N_WORDS) if after[i] == e[i])
        lz = all(v == 0 for v in locked.data) and all(
            f is not None and f.clean and f.slv == 1 for f in locked.flags
        )
        self.controls["trail_written"] = self.chk.ctrl(
            "KPV-TRAIL-WRITTEN", written == k, k=k, written=written
        )
        self.chk.ok(
            "KPV-TRAIL",
            written == k and kept == m.N_WORDS - k and lz,
            slot=s,
            k=k,
            written=f"{written}/{k}",
            kept=f"{kept}/{m.N_WORDS - k}",
            lock_use_zero=lz,
        )

    # Step 10.
    def _grade_neighbours(self) -> None:
        by_slot: dict[int, list[_Watch]] = {}
        for w in self.watches:
            by_slot.setdefault(w.slot, []).append(w)
        changes = 0
        port_bad = port_graded = port_locked = port_nonzero = port_excluded = 0
        ops = 0
        moved = True
        for slot, ws in by_slot.items():
            own = [o for w in ws for o in w.own]
            port = [
                rd for w in ws for pv, ov in zip(w.port, w.erase_overlap) if not ov for rd in pv
            ]
            port_excluded += sum(1 for w in ws for ov in w.erase_overlap if ov)
            port_graded += len(port)
            port_locked += sum(1 for _v, _slv, exp in port if exp == (0, 1))
            port_nonzero += sum(1 for _v, _slv, exp in port if exp[0] != 0)
            port_bad += sum(1 for v, slv, exp in port if (v, slv) != exp)
            ops += sum(w.ops for w in ws)
            changes += sum(sn != w.snaps[0] for w in ws for sn in w.snaps[1:])
            slot_moved = any(o != own[0] for o in own)
            moved &= slot_moved
            if not slot_moved:
                self.chk.info("KPV-NEIGH-OWN-CONSTANT", slot=slot, ctrl=_h(own[0]))
        self.controls["neigh_twin"] = self.chk.ctrl("KPV-NEIGH-TWIN", moved, slots=len(by_slot))
        self.chk.ok(
            "KPV-NEIGH-PORT",
            port_bad == 0 and port_nonzero > 0,
            contract="key_manager/doc/architecture.adoc:483-485,key_manager/regs/km_kpv.rdl:183",
            slots=len(by_slot),
            compared=port_graded,
            lock_use_reads=port_locked,
            nonzero_compared=port_nonzero,
            excluded_erase_overlap=port_excluded,
            port_word0_mismatch=port_bad,
        )
        self.chk.ok(
            "KPV-NEIGH", changes == 0, ops=ops, slots=len(by_slot), neighbor_changes=changes
        )

    async def _access_info(self, ops: list[kp.PokeOp]) -> list[kp.PokeResult]:
        """Logged-only accesses; their data stays out of the stored-word compare count."""
        return await self.poke.run(ops, allow_unknown=True)

    @staticmethod
    def _scr_subword_ops(cases) -> list[kp.PokeOp]:
        a = m.SCR_CTRL
        ops = [kp.rd(a, raw=True)]
        for off, size, data in cases:
            ops += [kp.stb(a + off, data, size), kp.rd(a, raw=True)]
        return ops

    def _scr_subword_grade(self, phase: str, cases, res: list[kp.PokeResult]) -> None:
        """Grade sub-word KPV_SCRAMBLER_CTRL stores; each read must be a value AXI allows.

        AXI lets a slave merge the strobed lanes or write the whole bus word,
        or an error (IHI 0022 Issue H.c, B1.1, "Write strobes").
        Each store's data makes every one of those outcomes equal to the
        value before it: before the ENABLE write, RSVD is sw = r and the whole
        word would write ENABLE = LOCK = 0 over 0; with ENABLE = 1, the whole
        word writes ENABLE = 1 and a 0 to the woset LOCK; after the lock, the
        RDL blocks the ENABLE write and LOCK stays set. The response is OKAY or
        SLVERR, never DECERR.
        """
        want = {
            "unlocked": 0,
            "enabled": m.SCR_ENABLE,
            "locked": m.SCR_ENABLE | m.SCR_LOCK,
        }[phase]
        before = res[0]
        held = self._scr(before.value) & (m.SCR_ENABLE | m.SCR_LOCK)
        self.chk.ctrl(
            "KPV-SCR-SUBWORD-STATE",
            before.known and held == want,
            phase=phase,
            before=_h(before.value),
        )
        prev = before
        for (off, size, data), st, after in zip(cases, res[1::2], res[2::2], strict=True):
            known = prev.known and after.known and st.flags_known
            slv, dec = (st.slv, st.dec) if known else (None, None)
            rsvd = prev.value & ~m.SCR_FIELDS
            bus = self.poke.bus_word(st)
            allowed = {
                rsvd | v for v in _scr_after_store(self._scr(prev.value), off, size, data, bus)
            }
            self.chk.ok(
                "KPV-SCR-SUBWORD",
                known and bus is not None and not dec and after.value in allowed,
                phase=phase,
                offset=off,
                size=size,
                data=_h(data),
                w_data=_h(bus),
                slverr=slv,
                decerr=dec,
                before=_h(prev.value),
                rdata=_h(after.value),
                allowed="|".join(_h(v) for v in sorted(allowed)),
            )
            self.chk.info("KPV-SCR-SUBWORD", phase=phase, offset=off, size=size, slverr=slv)
            prev = after

    async def _scr_ctrl_subword(self, locked: bool) -> None:
        """Sub-word KPV_SCRAMBLER_CTRL stores before the ENABLE write or after the lock."""
        cases = _SCR_CTRL_SUBWORD_LOCKED if locked else _SCR_CTRL_SUBWORD
        res = await self._run(self._scr_subword_ops(cases))
        self._scr_subword_grade("locked" if locked else "unlocked", cases, res)

    # Step 11.
    async def _step_scrambler(self) -> None:
        p = self.plan
        await self._scr_ctrl_subword(locked=False)
        # A word read and write issued right after the erase write of a slot
        # that this step erases again before use. The CTRL read after each
        # access shows whether the erase was still in flight when it completed.
        s0 = p.scr_slots[0]
        ca, wa = m.ctrl_addr(s0), m.word_addr(s0, 0)
        r = await self._access_info(
            [
                kp.wr(ca, m.ERASE),
                kp.rd(wa),
                kp.rd(ca),
                kp.wr(wa, m.WORD),
                kp.rd(ca),
                kp.poll(ca, m.ERASE, 0, _ERASE_POLL),
            ]
        )
        self._erase_done(r, s0)
        for case, x, c in (("erase_rd", r[1], r[2]), ("erase_wr", r[3], r[4])):
            self.chk.info(
                "KPV-ACCESS",
                case=case,
                slot=s0,
                rdata=_h(x.value) if x.known else "X",
                axi_slverr=x.slv,
                erase=int(bool(self._ctrl(c.value) & m.ERASE)) if c.known else "X",
            )
        cells = p.scr_cells
        d = p.scr_values
        groups = [_erase_ops(s) for s in p.scr_slots]
        groups += [[kp.wr(m.word_addr(s, w), v)] for (s, w), v in zip(cells, d, strict=True)]
        groups += [[kp.rd(m.word_addr(s, w))] for (s, w) in cells]
        groups += [_erase_ops(s) for s in p.scr_slots]
        groups += [[kp.wr(m.SCR_KEY, p.kk)], [kp.rd(m.SCR_KEY)], [kp.wr(m.SCR_CTRL, m.SCR_ENABLE)]]
        groups.append(self._scr_subword_ops(_SCR_CTRL_SUBWORD_ENABLED))
        if p.lock_before:
            groups.append([kp.wr(m.SCR_CTRL, m.SCR_ENABLE | m.SCR_LOCK)])
        groups += [[kp.wr(m.word_addr(s, w), v)] for (s, w), v in zip(cells, d, strict=True)]
        groups += [[kp.rd(m.word_addr(s, w))] for (s, w) in cells]
        if not p.lock_before:
            groups.append([kp.wr(m.SCR_CTRL, m.SCR_ENABLE | m.SCR_LOCK)])
        groups.append([kp.rd(m.SCR_CTRL)])
        groups += [[kp.rd(m.ctrl_addr(s))] for s in p.drawn]
        res = await self._run_groups(groups)
        ns, nc = len(p.scr_slots), len(cells)
        for i, s in enumerate(p.scr_slots):
            self._erase_done(res[i], s)
            self._erase_done(res[ns + 2 * nc + i], s)
        self._scr_subword_grade("enabled", _SCR_CTRL_SUBWORD_ENABLED, res[2 * ns + 2 * nc + 3])
        twin = res[ns + nc : ns + 2 * nc]
        self.twin_equal = sum(1 for r, v in zip(twin, d, strict=True) if r[0].value == v)
        key_pre = res[2 * ns + 2 * nc + 1][0]
        self.controls["kscr_key_pre"] = self.chk.ctrl(
            "KSCR-KEY-PRE",
            key_pre.known and key_pre.slv == 0 and key_pre.value == p.kk,
            key=_hk(key_pre.value) if key_pre.known else "X",
            rd_slv=key_pre.slv,
        )
        off = 2 * ns + 2 * nc + 4 + (1 if p.lock_before else 0) + nc
        logical = res[off : off + nc]
        self.logical_ok = sum(1 for r, v in zip(logical, d, strict=True) if r[0].value == v)
        self.scr_pre = self._scr(res[-1 - len(p.drawn)][0].value)
        self.warm_pre = [self._ctrl(r[0].value) for r in res[-len(p.drawn) :]]
        self.chk.info(
            "KSCR-PRE",
            twin_equal=self.twin_equal,
            logical_ok=self.logical_ok,
            scr_ctrl=_h(self.scr_pre),
            lock_timing="before" if p.lock_before else "after",
        )
        await self._scr_ctrl_subword(locked=True)
        key = (await self._access_info([kp.rd(m.SCR_KEY)]))[0]
        self.chk.info(
            "KPV-ACCESS",
            case="scr_key_locked",
            rdata=_hk(key.value) if key.known else "X",
            axi_slverr=key.slv,
            erase=0,
        )

    async def _warm_reset(self) -> None:
        """PARK reset of the KM (SW_RESET_N bit 0), then the start marker."""
        await self.poke.prepare_reset()
        # The inbound FIFO keeps its words across a warm reset and the POKE boot
        # does not flush it, so a leftover word would read as a list header.
        await self.poke.mbox.flush()
        await self.swrst.park("km")
        await self.swrst.release("km")
        await self.poke.wait_boot()

    # Step 12.
    async def _step_warm(self) -> None:
        p = self.plan
        await self._warm_reset()
        groups = [[kp.rd(m.ctrl_addr(s))] for s in p.drawn]
        groups.append([kp.rd(m.SCR_CTRL)])
        groups += [[kp.rd(m.word_addr(s, w))] for (s, w) in p.scr_cells]
        res = await self._run_groups(groups)
        nd = len(p.drawn)
        ctrl = [self._ctrl(r[0].value) for r in res[:nd]]
        self.scr_warm = self._scr(res[nd][0].value)
        self.cells_warm = sum(
            1 for r, v in zip(res[nd + 1 :], p.scr_values, strict=True) if r[0].value == v
        )
        stepped = {*p.ctrlw_slots.values(), *p.walk_slots, p.race_slot, p.trail_slot}
        set_before = sum(1 for c in self.warm_pre if c != 0)
        stepped_set = all(
            c != 0 for s, c in zip(p.drawn, self.warm_pre, strict=True) if s in stepped
        )
        self.chk.ctrl(
            "KPV-RESET-WARM-SET", stepped_set, stepped=len(stepped), set_before=set_before
        )
        rd_okay = self._rd_okay([r[0] for r in res[:nd]])
        self.chk.ok(
            "KPV-RESET",
            all(c == 0 for c in ctrl) and rd_okay,
            kind="warm",
            slots=nd,
            set_before=set_before,
            ctrl=_h(max(ctrl)),
            rd_okay=rd_okay,
        )
        groups = [[kp.wr(m.ctrl_addr(s), m.LOCK_WRITE)] for s in p.drawn]
        groups += [[kp.rd(m.ctrl_addr(s))] for s in p.drawn]
        res = await self._run_groups(groups)
        self.cold_pre = [self._ctrl(r[0].value) for r in res[nd:]]

    # Step 12b. Every slot outside the drawn set walks the CTRL life cycle and
    # ends retired; the cold reset of step 13 frees them.
    async def _step_cycle(self) -> None:
        drawn = set(self.plan.drawn)
        self.cycle_slots = [s for s in range(m.N_SLOTS) if s not in drawn]
        self.cycle_end = await self._ctrl_cycle(self.cycle_slots, "cycle_change")

    # Step 19b. The drawn slots walk the same CTRL life cycle. The wipe of step 15
    # cleared every CTRL and no later step writes one, so each drawn slot starts
    # free.
    async def _step_cycle_drawn(self) -> None:
        await self._ctrl_cycle(self.plan.drawn, "cycle_change_drawn", phase="drawn")

    # Step 19c. A warm reset frees the 12 retired drawn slots, and one of them
    # takes a new lock.
    async def _step_warm_retired(self) -> None:
        neg = str(cocotb.plusargs.get(_NEG_WARM, ""))
        if neg not in ("", "skip"):
            raise ValueError(f"+{_NEG_WARM}={neg}: want skip")
        reads = [kp.rd(m.ctrl_addr(s)) for s in self.plan.drawn]
        before = [self._ctrl(r.value) for r in await self._run(reads)]
        if neg:
            self.chk.info("NEG-CONTROL", plusarg=_NEG_WARM, control=neg)
        else:
            await self._warm_reset()
        res = await self._run(reads)
        ctrl = [self._ctrl(r.value) for r in res]
        a = m.ctrl_addr(self.plan.drawn[0])
        relock = await self._run([kp.wr(a, m.LOCK_WRITE), kp.rd(a)])
        relock_ctrl = self._ctrl(relock[1].value)
        rd_okay = self._rd_okay([*res, *relock])
        retired_before = sum(1 for c in before if c == m.RETIRED)
        self.chk.ok(
            "KPV-RESET",
            retired_before == len(reads)
            and all(r.known and r.value == 0 for r in res)
            and rd_okay
            and relock_ctrl == m.LOCK_WRITE,
            kind="warm",
            phase="drawn_retired",
            slots=len(reads),
            retired_before=retired_before,
            ctrl=_h(max(ctrl)),
            rd_okay=rd_okay,
            relock=_h(relock_ctrl),
        )

    async def _ctrl_cycle(self, slots: list[int], control: str, phase: str = "") -> list[int]:
        """Walk each free slot of ``slots`` through the CTRL life cycle to retired,
        then store a byte to CTRL lane 1 of the retired slot.

        Returns the CTRL each slot reads at the end of the walk, before the store.
        """
        both = m.LOCK_WRITE | m.LOCK_USE
        # CTRL after each write of the walk, in order.
        expect = (0, both, both, 0, m.SEALED, m.SEALED, m.RETIRED)
        off, size, data = _CTRL_SUBWORD
        want = m.RETIRED
        tag = {"phase": phase} if phase else {}
        groups = []
        for s in slots:
            a = m.ctrl_addr(s)
            groups.append(
                [
                    kp.rd(a),
                    kp.wr(a, both),
                    kp.rd(a),
                    kp.wr(a, 0),
                    kp.rd(a),
                    *_erase_ops(s),
                    kp.rd(a),
                    kp.wr(a, m.SEAL),
                    kp.rd(a),
                    kp.wr(a, 0),
                    kp.rd(a),
                    kp.wr2(a, m.ERASE, a, 0, readback=True),
                    kp.poll(a, m.ERASE, 0, _ERASE_POLL),
                    kp.rd(a),
                    kp.stb(a + off, data, size),
                    kp.poll(a, m.ERASE, 0, _ERASE_POLL),
                    kp.rd(a),
                ]
            )
        res = await self._count_landed(
            "KPV-CYCLE-WR", groups, self._run_groups(groups), slots=len(slots), **tag
        )
        ok = changed = race = 0
        sub_ok = sub_slv = 0
        buses: set[str] = set()
        bad = []
        sub_bad = []
        end = []
        n_walk = len(groups[0]) - 3 if groups else 0
        for s, grp, r in zip(slots, groups, res, strict=True):
            self._erase_done(r[5:7], s)
            self._erase_done(r[12:14], s)
            self._erase_done(r[n_walk : n_walk + 2], s)
            for op, x in zip(grp, r, strict=True):
                if op.code == kp.OP_POLL:
                    self._ctrl(x.value)
            pairs = list(zip(grp[:n_walk], r[:n_walk], strict=True))
            reads = [self._ctrl(x.value) for op, x in pairs if op.code == kp.OP_RD]
            writes = [x for op, x in pairs if op.code in (kp.OP_WR, kp.OP_WR2)]
            wr_ok = all(x.flags_known and x.slv == 0 and x.dec == 0 for x in writes)
            race += bool(self._ctrl(r[12].value) & m.ERASE)
            end.append(reads[-1])
            changed += [*reads[1:5], reads[6]] == [both, both, 0, m.SEALED, m.RETIRED]
            if tuple(reads) == expect and wr_ok:
                ok += 1
            elif len(bad) < 4:
                bad.append(f"{s}:{'/'.join(f'{v:x}' for v in reads)}:wr_ok={int(wr_ok)}")
            st, after = r[n_walk], r[-1]
            self._ctrl(after.value)
            sub_slv += bool(st.flags_known and st.slv)
            bus = self.poke.bus_word(st)
            buses.add(_h(bus))
            allowed = _ctrl_after_store(m.RETIRED, off, size, data, bus)
            if (
                bus is not None
                and allowed == {want}
                and st.flags_known
                and st.dec == 0
                and after.known
                and after.value == want
            ):
                sub_ok += 1
            elif len(sub_bad) < 4:
                rdata = _h(after.value) if after.known else "X"
                sub_bad.append(
                    f"{s}:w_data={_h(bus)}:allowed={'/'.join(_h(v) for v in sorted(allowed))}"
                    f":dec={st.dec if st.flags_known else 'X'}:rdata={rdata}"
                )
        n = len(slots)
        self.chk.info("KPV-CYCLE-RACE", slots=n, erase_seen=race, **tag)
        self.controls[control] = self.chk.ctrl(
            "KPV-CYCLE-CHANGE", changed == n, slots=n, changed=changed, **tag
        )
        self.chk.ok(
            "KPV-CYCLE",
            ok == n,
            slots=n,
            ok=ok,
            expect="/".join(f"{v:x}" for v in expect),
            first_bad=",".join(bad) or "-",
            **tag,
        )
        self.chk.ok(
            "KPV-CTRL-SUBWORD",
            sub_ok == n,
            slots=n,
            offset=off,
            size=size,
            data=_h(data),
            w_data="/".join(sorted(buses)),
            expect=_h(want),
            ok=sub_ok,
            slverr=sub_slv,
            first_bad=",".join(sub_bad) or "-",
            phase=phase or "outside",
        )
        return end

    # Step 13.
    async def _step_cold(self) -> None:
        p = self.plan
        await self.poke.prepare_reset()
        await self.pulse_rst_ni(release_bound=_SEP_RESET_BOUND)
        self.swrst.value = SW_RESET_N_RESET_DEFAULT
        swrst = await self.swrst.read_back()
        self.chk.info("KPV-COLD-SWRST", sw_reset_n_after_rst_ni=_h(swrst))
        await self.swrst.release("km")
        await self.poke.wait_boot()
        groups = [[kp.rd(m.ctrl_addr(s))] for s in p.drawn]
        groups.append([kp.rd(m.SCR_CTRL)])
        groups += [[kp.rd(m.word_addr(s, w))] for (s, w) in p.scr_cells]
        groups += [[kp.rd(m.ctrl_addr(s))] for s in self.cycle_slots]
        res = await self._run_groups(groups)
        nd = len(p.drawn)
        nc = len(self.cycle_slots)
        ctrl = [self._ctrl(r[0].value) for r in res[:nd]]
        cycle_ctrl = [self._ctrl(r[0].value) for r in res[len(res) - nc :]]
        cold_scr = self._scr(res[nd][0].value)
        cells_ne = sum(
            1
            for r, v in zip(res[nd + 1 : len(res) - nc], p.scr_values, strict=True)
            if r[0].value != v
        )
        set_before = sum(1 for c in self.cold_pre if c == m.LOCK_WRITE)
        retired_before = sum(1 for c in self.cycle_end if c == m.RETIRED)
        rd_okay = self._rd_okay([r[0] for r in (*res[:nd], *res[len(res) - nc :])])
        self.chk.ok(
            "KPV-RESET",
            set_before == nd
            and all(c == 0 for c in ctrl)
            and retired_before == nc
            and all(c == 0 for c in cycle_ctrl)
            and rd_okay,
            kind="cold",
            slots=nd,
            set_before=set_before,
            ctrl=_h(max(ctrl)),
            cycle_slots=nc,
            retired_before=retired_before,
            cycle_ctrl=_h(max(cycle_ctrl)),
            rd_okay=rd_okay,
        )
        self.chk.ctrl("KSCR-RST-TWIN", self.twin_equal == m.N_SCR_CELLS, twin_equal=self.twin_equal)
        self.chk.ctrl(
            "KSCR-RST-LOGICAL", self.logical_ok == m.N_SCR_CELLS, logical_ok=self.logical_ok
        )
        both = m.SCR_ENABLE | m.SCR_LOCK
        self.chk.ok(
            "KSCR-RST",
            self.scr_pre == both
            and self.scr_warm == both
            and self.cells_warm == m.N_SCR_CELLS
            and cold_scr == 0,
            e=1,
            twin_equal=self.twin_equal,
            logical_ok=self.logical_ok,
            pre_ctrl=f"0x{self.scr_pre:x}",
            warm_kept=self.scr_warm == both,
            cells_ok=self.cells_warm,
            cold_ctrl=f"0x{cold_scr:x}",
        )
        self.logger.info("INFO-KSCR-COLD LOG cells_ne=%d", cells_ne)

    def _erase_slots_set(self, slots: list[int]) -> int:
        """Bit i set when the KM-KPV CTRL tap shows the erase bit of ``slots[i]``."""
        ctrl = self.rd(cocotb.top.km_kpv_ctrl_o, allow_unknown=True)
        bit = m.ERASE.bit_length() - 1
        return sum(((ctrl >> (_CTRL_TAP_W * s + bit)) & 1) << i for i, s in enumerate(slots))

    @staticmethod
    def _changed(words: list[int], slots: list[int], prefill: dict[int, list[int]]) -> str:
        """Per slot, the number of stored words that differ from the prefill."""
        out = []
        for s in slots:
            got = words[s * m.N_WORDS : (s + 1) * m.N_WORDS]
            out.append(f"{s}:{sum(1 for g, w in zip(got, prefill[s], strict=True) if g != w)}")
        return ",".join(out)

    async def _wait_km_reset_fall(self) -> tuple[int, int, list[int]]:
        """Bounded wait for the KM warm reset fall; the erase set and words at that clock."""
        top = cocotb.top
        prev = 1
        for n in range(1, _SEP_RESET_BOUND + 1):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            cur = self.rd_known(top.km_gated_rst_n_probe_o)
            if prev and not cur:
                words, _x = self._snapshot()
                return n, self._erase_slots_set(self.erase_warm_slots), words
            prev = cur
        raise AssertionError(
            f"km_gated_rst_n_probe_o did not fall within {_SEP_RESET_BOUND} clocks of the park"
        )

    # Step 13b. A warm reset during a latched erase. The KPV scrambler is 0
    # after the cold reset, so tap words 16 s to 16 s + 15 are slot s.
    async def _step_erase_warm(self) -> None:
        rng = SepSeededRng(self.seed ^ _ERASE_WARM_SALT)
        q = rng.randrange(0, m.N_SLOTS - _ERASE_WARM_N + 1)
        slots = list(range(q, q + _ERASE_WARM_N))
        self.erase_warm_slots = slots
        prefill = {s: m.distinct_words(rng, m.N_WORDS) for s in slots}
        self._draw("erase_warm", f"q={q},n={_ERASE_WARM_N},prefill0={_h(prefill[q][0])}")
        res = await self._run_groups(
            [[kp.wrblk(m.word_addr(s, 0), prefill[s]), kp.rd(m.ctrl_addr(s))] for s in slots]
        )
        await ReadOnly()
        words, _x = self._snapshot()
        await RisingEdge(cocotb.top.clk_i)
        for s, r in zip(slots, res, strict=True):
            stored = words[s * m.N_WORDS : (s + 1) * m.N_WORDS]
            if r[0].slv or r[0].dec or self._ctrl(r[1].value) or stored != prefill[s]:
                raise AssertionError(
                    f"erase-warm setup: slot {s} wrblk slv={r[0].slv} dec={r[0].dec} "
                    f"CTRL={_h(r[1].value)} stored word 0={_h(stored[0])} prefill "
                    f"{_h(prefill[s][0])}; the prefill did not land on a free slot"
                )
        await self.poke.prepare_reset()
        await self.poke.mbox.flush()

        top = cocotb.top
        bit_q = _CTRL_TAP_W * q + m.ERASE.bit_length() - 1
        rise = cocotb.start_soon(self._wait_erase_rise(bit_q))
        await self.poke.post([kp.fill(m.ctrl_addr(q), m.ERASE, _ERASE_WARM_N)])
        rise_clk = await rise
        await RisingEdge(top.clk_i)
        fall = cocotb.start_soon(self._wait_km_reset_fall())
        await self.swrst.park("km")
        fall_clk, erase_set, fall_words = await fall
        await RisingEdge(top.clk_i)
        self.chk.ctrl(
            "KPV-ERASE-WARM-REACH",
            erase_set != 0,
            q=q,
            n=_ERASE_WARM_N,
            erase_set_at_fall=f"0x{erase_set:02x}",
            rise_clk=rise_clk,
            fall_clk=fall_clk,
        )
        await self.swrst.release("km")
        await self.poke.wait_boot()

        res = await self._run_groups([[kp.rd(m.ctrl_addr(s))] for s in slots])
        await ReadOnly()
        after_words, _x = self._snapshot()
        after_erase = self._erase_slots_set(slots)
        await RisingEdge(top.clk_i)
        ctrl = [self._ctrl(r[0].value) for r in res]
        self.chk.obs(
            "KPV-ERASE-WARM",
            q=q,
            n=_ERASE_WARM_N,
            erase_set_at_fall=f"0x{erase_set:02x}",
            changed_at_fall=self._changed(fall_words, slots, prefill),
            ctrl_after=",".join(_h(c) for c in ctrl),
            erase_set_after=f"0x{after_erase:02x}",
            changed_after=self._changed(after_words, slots, prefill),
        )

    async def _wait_erase_rise(self, bit: int) -> int:
        """Bounded wait for the first clock the KM-KPV CTRL tap shows ``bit`` set."""
        top = cocotb.top
        for n in range(1, _ERASE_WARM_RISE_BOUND + 1):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if (self.rd(top.km_kpv_ctrl_o, allow_unknown=True) >> bit) & 1:
                return n
        raise AssertionError(
            f"erase-warm: the KM-KPV erase bit {bit} did not rise within "
            f"{_ERASE_WARM_RISE_BOUND} clocks of the fill post"
        )

    # Steps 14, 15 and 16.
    async def _step_wipe(self) -> None:
        p = self.plan
        fs, ss, rs = p.wipe_slots
        va = m.distinct_words(self.rng, m.N_WORDS)
        vb = m.distinct_words(self.rng, m.N_WORDS)
        vc = m.distinct_words(self.rng, m.N_WORDS)
        self._draw("wipe_values", f"free0={_h(va[0])},sealed0={_h(vb[0])},retired0={_h(vc[0])}")
        setup = [
            kp.wr(m.SCR_KEY, p.kk2),
            kp.rd(m.SCR_KEY),
            kp.wr(m.SCR_CTRL, m.SCR_ENABLE | m.SCR_LOCK),
            kp.wrblk(m.word_addr(fs, 0), va),
            kp.wrblk(m.word_addr(ss, 0), vb),
            kp.wr(m.ctrl_addr(ss), m.SEAL),
            kp.wrblk(m.word_addr(rs, 0), vc),
            kp.wr(m.ctrl_addr(rs), m.SEAL),
            *_erase_ops(rs),
            *self._key_valid_sets(),
            *[kp.wr(a, v) for a, v in zip(p.sram_addrs, p.sram_values, strict=True)],
        ]
        sres = await self._run(setup)
        self._erase_done(sres[8:10], rs)
        key_pre = sres[1].value

        reads = [
            kp.rdblk(m.word_addr(fs, 0), m.N_WORDS),
            kp.rdblk(m.word_addr(ss, 0), m.N_WORDS),
            kp.rd(m.ctrl_addr(fs)),
            kp.rd(m.ctrl_addr(ss)),
            kp.rd(m.ctrl_addr(rs)),
            kp.rd(m.SCR_CTRL),
            *[kp.rd(b.ctrl) for b in m.KEY_BANKS],
            *[kp.rd(a) for a in p.sram_addrs],
            kp.rd(m.IRQ_STATUS),
            kp.rdloop(m.KPV_BASE, m.N_KPV_WORDS),
            kp.delay(_WIPE_WINDOW_DELAY),
        ]
        i_bank = 6
        i_sram = i_bank + m.N_KEY_BANKS
        i_irq = i_sram + m.N_SRAM_WORDS
        ha = await self.poke.post(reads)
        last = len(reads) - 1
        waited = 0
        while not (self.poke.state() == (kp.ST_RUN, ha.tag) and self.poke.progress()[0] == last):
            if waited > _WIPE_WINDOW_BOUND:
                raise AssertionError("POKE did not reach the delay op of the wipe pre-state list")
            await ClockCycles(cocotb.top.clk_i, _WIPE_WINDOW_POLL)
            waited += _WIPE_WINDOW_POLL
        pre = self.poke.results(ha, partial=True, allow_unknown=True)
        for r in pre:
            self._check_result(r)
        sram_pre = [pre[i_sram + i].value for i in range(m.N_SRAM_WORDS)]
        irq_pre = self._irq(pre[i_irq].value)
        loop_pre = pre[i_irq + 1]
        bank_pre = [pre[i_bank + i].value & b.fields for i, b in enumerate(m.KEY_BANKS)]
        bank_pre_ok = sum(1 for v, b in zip(bank_pre, m.KEY_BANKS, strict=True) if v == b.valid)

        # The pushed mailbox word is the header of the read-back list, so the image
        # takes it as its next list after the delay op ends.
        opsb = [
            kp.rdloop(m.KPV_BASE, m.N_KPV_WORDS),
            kp.rdblk(m.ctrl_addr(0), m.N_SLOTS),
            kp.rd(m.SCR_KEY),
            kp.rd(m.SCR_CTRL),
            kp.rd(m.IRQ_STATUS),
            *[kp.rd(a) for a in p.sram_addrs],
        ]
        hb = self.poke.reserve(opsb)
        depth0 = await self._mbox_depth()
        await self.poke.post_header(hb)
        depth_pre = await self._mbox_depth()

        kv_pre = self._key_valid()
        await self._wipe_ctrl(_KM_WIPE_BIT)
        await ClockCycles(cocotb.top.clk_i, p.wipe_hold)
        await self._wipe_ctrl(0)
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        vec = self.rd(cocotb.top.sep_internal_interrupts_probe_o, 1 << _PIC_KM_UNREC)
        await RisingEdge(cocotb.top.clk_i)
        self.chk.info("KPV-WIPE-ERR-O", err_o=(vec >> _PIC_KM_UNREC) & 1)
        kv_wipe = self._key_valid()
        depth_post = await self._mbox_depth()
        if not (self.poke.state() == (kp.ST_RUN, ha.tag) and self.poke.progress()[0] == last):
            raise AssertionError(
                "the delay op ended before the post-wipe SEP_STATUS read; raise _WIPE_WINDOW_DELAY"
            )

        await self.poke.post(hb.ops, handle=hb, header_sent=True)
        await self.poke.wait(hb)
        hb_state = self.poke.state()
        hb_ops_done = self.poke.progress()[0]
        post = self.poke.results(hb, allow_unknown=True)
        for r in post:
            self._check_result(r)
        # KEY_CTRL of the eight blocks on the KM port, then the KM-VALID tap.
        # No op between the wipe and these reads writes a KEY_CTRL.
        bank_ops = [kp.rd(b.ctrl) for b in m.KEY_BANKS]
        bres = await self._run(bank_ops)
        bank_post = [r.value & b.fields for r, b in zip(bres, m.KEY_BANKS, strict=True)]
        kv_post = self._key_valid()

        both = m.SCR_ENABLE | m.SCR_LOCK
        self._ctrl(pre[2].value)
        vault_pre = (
            key_pre == p.kk2
            and list(pre[0].data) == va
            and list(pre[1].data) == vb
            and self._ctrl(pre[3].value) == m.SEALED
            and self._ctrl(pre[4].value) == m.RETIRED
            and self._scr(pre[5].value) == both
            and loop_pre.data[0] >= 2 * m.N_WORDS
            and irq_pre == 0
        )
        self.controls["wipe_pre_vault"] = self.chk.ctrl(
            "WIPE-KPV-PRE",
            vault_pre,
            key=_hk(key_pre),
            sealed_ctrl=_h(self._ctrl(pre[3].value)),
            retired_ctrl=_h(self._ctrl(pre[4].value)),
            scr=_h(self._scr(pre[5].value)),
            words_nonzero=loop_pre.data[0],
            wipe_state_before=irq_pre,
        )
        scope_pre = (
            sram_pre == p.sram_values
            and bank_pre_ok == m.N_KEY_BANKS
            and kv_pre == m.ALL_KEY_BANKS
            and depth0 == 0
            and depth_pre == 1
        )
        self.controls["wipe_pre_scope"] = self.chk.ctrl(
            "WIPE-SCOPE-PRE",
            scope_pre,
            sram_same=sum(1 for a, b in zip(sram_pre, p.sram_values, strict=True) if a == b),
            mbox_depth_before_push=depth0,
            mbox_depth=depth_pre,
            keyvalid_tap=f"0x{kv_pre:02x}",
            key_ctrl_set=bank_pre_ok,
        )

        loop, ctrls = post[0], post[1]
        ctrl_nonzero = sum(1 for v in ctrls.data if self._ctrl(v) != 0)
        key = post[2].value
        scr = self._scr(post[3].value)
        status = self._irq(post[4].value) != 0
        sram_post = [post[5 + i].value for i in range(m.N_SRAM_WORDS)]
        # The word loop, the CTRL block, the key and KPV_SCRAMBLER_CTRL.
        rd_okay = self._rd_okay(post[:4])
        self.chk.ok(
            "WIPE-KPV",
            loop.data[0] == 0
            and loop.data[1] == 0
            and ctrl_nonzero == 0
            and key == 0
            and scr == 0
            and rd_okay
            and status
            and hb_state == (kp.ST_DONE, hb.tag)
            and hb_ops_done == len(opsb),
            words_nonzero=loop.data[0],
            words_or=_h(loop.data[1]),
            ctrl_nonzero=ctrl_nonzero,
            kpv_key=_hk(key),
            en=int(bool(scr & m.SCR_ENABLE)),
            lock=int(bool(scr & m.SCR_LOCK)),
            rd_okay=rd_okay,
            status=int(status),
            cpu_ops_done=f"{hb_ops_done}/{len(opsb)}",
            W=p.wipe_hold,
        )
        sram_same = sum(1 for a, b in zip(sram_post, p.sram_values, strict=True) if a == b)
        # architecture.adoc:515-517: the wipe pulse clears KEY_VALID of every
        # accelerator sideload register block.
        bank_set = [b.name for v, b in zip(bank_post, m.KEY_BANKS, strict=True) if v != 0]
        bank_okay = self._rd_okay(bres)
        self.chk.ok(
            "WIPE-SCOPE",
            sram_same == m.N_SRAM_WORDS
            and depth_post == 1
            and kv_wipe == 0
            and kv_post == 0
            and not bank_set
            and bank_okay,
            sram_same=sram_same,
            mbox_depth=depth_post,
            keyvalid_tap_wipe=f"0x{kv_wipe:02x}",
            keyvalid_tap_after=f"0x{kv_post:02x}",
            key_ctrl_set=bank_set or "none",
            rd_okay=bank_okay,
        )

    # Steps 17 and 18.
    async def _step_level_and_edge(self) -> None:
        irq = m.IRQ_STATUS
        marks: dict[str, int] = {}
        rewrite: dict = {}

        async def on_sync(k: int) -> None:
            if k == 0:
                await self._wipe_ctrl(_KM_WIPE_BIT)
            elif k == 1:
                await ClockCycles(cocotb.top.clk_i, _LEVEL_HOLD_CLKS)
            elif k == 2:
                rewrite["before"] = await self._wipe_level()
                rewrite["wr_resp"] = await self._wipe_ctrl(_KM_WIPE_BIT)
                rewrite["after"] = await self._wipe_level()
                marks["t0"] = self._clk_count
            else:
                marks["t1"] = self._clk_count
            return None

        ops = [
            kp.wr(irq, m.IRQ_WIPE),
            kp.rd(irq),
            kp.sync(),
            kp.rd(irq),
            kp.sync(),
            kp.wr(irq, m.IRQ_WIPE),
            kp.rd(irq),
            kp.sync(),
            kp.poll(irq, m.IRQ_WIPE, m.IRQ_WIPE, _LEVEL_POLL_LOADS),
            kp.sync(),
        ]
        self._clk_count = 0
        self._clk_run = True
        cocotb.start_soon(self._count_clks())
        res = await self._run(ops, on_sync=on_sync)
        self._clk_run = False
        window = marks["t1"] - marks["t0"]
        # A poll that stopped early saw WIPE_STATE set: that is a DUT verdict,
        # graded below. Only a poll that made every load must span the window.
        full_poll = res[8].data[1] == _LEVEL_POLL_LOADS
        if full_poll and window < _LEVEL_WINDOW_MULT * _LEVEL_HOLD_CLKS:
            raise AssertionError(
                f"the held-level read window lasted {window} clocks, below "
                f"{_LEVEL_WINDOW_MULT * _LEVEL_HOLD_CLKS}; raise _LEVEL_POLL_LOADS"
            )
        cleared = self._irq(res[1].value)
        first = self._irq(res[3].value)
        after_clear = self._irq(res[6].value)
        poll = res[8]
        held = (
            after_clear == 0 and self._irq(poll.data[0]) == 0 and poll.data[1] == _LEVEL_POLL_LOADS
        )
        self.controls["wipe_first_edge"] = self.chk.ctrl(
            "WIPE-EDGE1",
            cleared == 0 and first != 0,
            cleared=int(bool(cleared)),
            status=int(bool(first)),
        )

        level_before, before_okay = rewrite["before"]
        level_after, after_okay = rewrite["after"]
        self.controls["wipe_rewrite_high"] = self.chk.ctrl(
            "WIPE-REWRITE-HIGH",
            level_before == _KM_WIPE_BIT
            and level_after == _KM_WIPE_BIT
            and before_okay
            and after_okay
            and rewrite["wr_resp"] == 0,
            wr_resp=rewrite["wr_resp"],
            level_before=level_before,
            level_after=level_after,
            rd_okay=before_okay and after_okay,
        )

        async def edge(_k: int) -> None:
            await self._wipe_ctrl(0)
            await self._wipe_ctrl(_KM_WIPE_BIT)
            return None

        res2 = await self._run(
            [kp.wr(irq, m.IRQ_WIPE), kp.rd(irq), kp.sync(), kp.rd(irq)], on_sync=edge
        )
        before = self._irq(res2[1].value)
        again = self._irq(res2[3].value) != 0
        self.chk.ok(
            "WIPE-EDGE2",
            held and before == 0 and again,
            level_high_no_wipe=int(held),
            hold_clks=_LEVEL_HOLD_CLKS,
            window_clks=window,
            poll_loads=poll.data[1],
            status_again=int(again),
        )
        self._gate(False)
        await self._wipe_ctrl(0)
        self._gate(True)

    # Step 19.
    async def _step_cipher(self) -> None:
        p = self.plan
        base, xb = self._snapshot()
        self.x_snap_bits += xb
        self.chk.ctrl(
            "KSCR-CIPHER-BASE", all(v == 0 for v in base), words_nonzero=sum(1 for v in base if v)
        )
        await self._run([kp.wr(m.SCR_KEY, p.cipher_key), kp.wr(m.SCR_CTRL, m.SCR_ENABLE)])
        snaps: list[list[int]] = []

        async def snap(_k: int) -> None:
            words, x = self._snapshot()
            self.x_snap_bits += x
            snaps.append(words)
            return None

        per_list = 8
        for i in range(0, m.N_CIPHER, per_list):
            ops = []
            for (s, w), d1, d2 in p.cipher[i : i + per_list]:
                a = m.word_addr(s, w)
                ops += [kp.wr(a, d1), kp.sync(), kp.wr(a, d2), kp.sync()]
            await self._run(ops, on_sync=snap)
        diff_ok = 0
        one_word = 0
        for j, (cell, d1, d2) in enumerate(p.cipher):
            sa, sb = snaps[2 * j], snaps[2 * j + 1]
            changed = [i for i in range(m.N_KPV_WORDS) if sa[i] != sb[i]]
            if len(changed) == 1:
                one_word += 1
                pi = changed[0]
                if m.inverse_diff(sa[pi], sb[pi]) == d1 ^ d2:
                    diff_ok += 1
            else:
                self.chk.info("KSCR-CIPHER-DRAW", draw=j, cell=cell, changed_words=len(changed))
        lanes = {(ln, (d1 >> (4 * ln)) & 0xF) for _c, d1, _d2 in p.cipher for ln in range(8)}
        self.chk.ok(
            "KSCR-CIPHER",
            diff_ok == m.N_CIPHER and one_word == m.N_CIPHER and len(lanes) == 8 * 16,
            draws=m.N_CIPHER,
            lane_values=f"8x{len(lanes) // 8}",
            one_word=one_word,
            diff_ok=diff_ok,
        )

        # Under the second key the same cell and data store one word whose
        # inverse differs from the word under key k by k ^ k2: the tweak uses the
        # logical index, so only the key changes. Draw 32 gives d1 under key k.
        self._gate(False)
        (s, w), d1, _d2 = p.cipher[-1]
        sa, sb = snaps[-2], snaps[-1]
        idx_k = [i for i in range(m.N_KPV_WORDS) if sa[i] != sb[i]]
        await self._run(
            [kp.wr(m.SCR_KEY, p.cipher_key2), kp.wr(m.word_addr(s, w), d1), kp.sync()], on_sync=snap
        )
        under_k2 = snaps[-1]
        idx_k2 = [i for i in range(m.N_KPV_WORDS) if under_k2[i] != sb[i]]
        key_diff = p.cipher_key ^ p.cipher_key2
        got_diff = (
            m.inverse_diff(sa[idx_k[0]], under_k2[idx_k2[0]])
            if len(idx_k) == 1 and len(idx_k2) == 1
            else None
        )
        self.chk.ok(
            "KSCR-CIPHER-K2",
            got_diff == key_diff,
            cell=f"{s}.{w}",
            d1=_h(d1),
            idx_k=idx_k,
            word_k=[_h(sa[i]) for i in idx_k],
            idx_k2=idx_k2,
            word_k2=[_h(under_k2[i]) for i in idx_k2],
            inverse_diff="none" if got_diff is None else _hk(got_diff),
            golden=_hk(key_diff),
        )
        self._gate(True)

    # Step 20 and the end-of-leaf grades.
    async def _step_end(self) -> None:
        self._gate(False)
        swrst = await self.swrst.read_back()
        if not swrst & _KM_BIT:
            self.swrst.value = swrst
            await self.swrst.release("km")
        if self.vcs:
            self.chk.ok(
                "KPV-NOX",
                self.x_words == 0 and self.x_snap_bits == 0,
                compared_words=self.compared,
                x_words=self.x_words,
                snapshot_x_bits=self.x_snap_bits,
            )
        else:
            self.chk.blocked("KPV-NOX", f"verilator_two_state,compared_words={self.compared}")
        for reg, seen in self.rsvd.items():
            self.chk.ok(
                "KPV-RSVD", seen == 0, reg=reg, masked=_h(self.rsvd_mask[reg]), seen_or=_h(seen)
            )
        missing = [k for k in _CONTROLS if not self.controls.get(k)]
        self.chk.ok(
            "NONVAC",
            not missing,
            controls=sorted(k for k, v in self.controls.items() if v),
            missing=missing or "none",
        )
