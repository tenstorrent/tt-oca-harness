# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""KM CPU trap kinds, the KPV wipe on a trap, the execute whitelist and the ROM lockout.

no_cpu (``lsu_stub_all_live``) / ``+skip_fuse_sense`` /
``+km_rom_hex=km_rom_poke.parhex``. The POKE image (``tests/km_fw/km_rom_poke.S``)
runs every KM access, trap and jump; it grades nothing. The host posts op lists
through the SEP-side mailbox and reads the results from KM SRAM words 0 to 97
(``KM-RESULT``). Every golden below comes from
``hw/ip/key_manager/doc/architecture.adoc`` (sections "Wipe State",
"Key Manager Control and Status Registers (KMCSR)", "ROM Lockout",
"Unrecoverable Faults", "CRC Accelerator", "Key Manager CPU Interrupt
Processing") and the generated register descriptions (``km_csr.adoc``,
``km_kpv.adoc``, ``hmac_wrapper_key.adoc``, ``memory_map.adoc``), never from the
RTL. The ROM word golden is the committed POKE image file (the stimulus).

Probes: ``KM-RESULT``, ``HOST-MBX`` (``SEP_STATUS``), ``PIC-IRQ``
(``sep_internal_interrupts_probe_o``: bit 30 is PIC source 31, "KM unrecoverable
error", and the whole vector for CHK-SRC31-EXCL), the SEP output field
``sep_ras_o.km_uncorrectable``, ``KM-COUNT`` (``km_rom_req_count_o``,
``km_cpu_fetch_count_o``), ``dbg_sep_reset_n_o``, and the read-only taps ``KM-VALID``
(``km_engine_key_valid_o``), ``KM-KPV`` (``km_kpv_words_o``, the plain-reset
control of CHK-TRAP-WIPE), ``KM-CSR`` (``km_csr_irq_status_o``) and ``KM-INFIFO``
(``km_infifo_head_o``, the inbound head word of CHK-TRAP-SCOPE). No inject.

Port golden: ``hw/sys/sep/doc/interrupts.adoc:177-179`` (source 31, "KM
unrecoverable error", "also exported as a SEP output port") and
``hw/sys/sep/doc/port_table.adoc:131`` (``sep_ras_o.km_uncorrectable``, output field, 1 bit).
So the port equals PIC-IRQ bit 30 on every clock. A watcher compares the two on
every clock of the run; a clock with a difference, or with X or Z on either, is
a mismatch.

Plan (RAND-REP, ``SepSeededRng`` from the run seed). Every seed runs the six trap
kinds (a) to (f) in a drawn order, each in its own boot, and the cases C0 to C6.
The seed draws the misalignment of kind (c), the funct3 of kind (f), the major
opcode of the CHK-TRAP-OPC word, the reset kind after each trap (at
least one warm and one cold among the six), the witnesses, the snippet regions,
the C5 window and the C5 and C6 enables.

Checks:
  CHK-TRAP           after each trap kind PIC bit 30 is 1, stays 1 over the
                     window, and km_rom_req_count_o stops moving; the port
                     sep_ras_o.km_uncorrectable equals bit 30 on every clock from
                     the trap list to the end of the window and rose with it.
                     A last line grades the port over the whole run.
  CHK-SRC31-EXCL     at each rise of bit 30 (trap kinds and C4) every other
                     vector bit keeps its value of one clock before.
  CHK-TRAP-WIPE      after the recovery reset every KPV word reads 0; the
                     witnesses read non-zero before the trap.
  CHK-TRAP-SCOPE     the SRAM witness word and the mailbox witness word stay.
  CHK-TRAP-CLR       PIC bit 30 and the port read 0 after the warm or cold
                     reset, fell with no mismatch, and stay 0 to the end of
                     the leg.
  CHK-TRAP-CTRL      control: one handler entry for a normal interrupt and the
                     three legal CRC encodings run with no trap.
  CHK-TRAP-ENGINE    a trap clears the HMAC key_valid (the trap is a wipe event);
                     the tap shows 0 and 1 after the two control writes.
  CHK-TRAP-STATUS    KM-CSR IRQ_STATUS.WIPE_STATE is 1 after a trap, 0 before.
  CHK-TRAP-OPC       a non-zero word of a major opcode outside RV32EMC and
                     custom0, run by EXEC with every CPU interrupt masked,
                     traps: PIC bit 30 rises and stays 1 to the window end,
                     the port equals it on every clock and rises once, and the
                     op list does not complete. CTRL-TRAP-OPC-QUIET: bit 30
                     and the port read 0 before the post.
  CHK-EXEC           C1, C3, C5, C6: EXEC_VIOLATION is 0 at the jump and rises
                     in the window; ROM_ACCESS_VIOLATION stays 0.
  CHK-EXEC-OK        C0 and C2: the permitted fetch lands its marker with no
                     violation; the ROM data read returns the image word.
  CHK-EXEC-ROM-HI    C0: a jump to the image stub at ROM 0x2000 (ENTRY_ROM_HI,
                     the first word of the ROM upper half) stores its marker in
                     SRAM word 97 and returns it as the jump result, with no
                     slv or dec; EXEC_VIOLATION and ROM_ACCESS_VIOLATION are 0
                     at the jump and over the window, and PIC bit 30 is 0 at the
                     jump and does not rise.
  CHK-LOCKOUT        C2 after the lockout: ROM read 0 with ROM_ACCESS_VIOLATION;
                     ROM store clean with ROM_WRITE_ERR only; enable stays 1.
  CHK-LOCKOUT-FETCH  C4: a ROM fetch after the lockout traps and halts the CPU;
                     the port equals bit 30 from the jump to the window end.
  CHK-LOCKOUT-ORDER  C4: ROM_ACCESS_VIOLATION rises in an earlier cycle than
                     PIC bit 30.
  CHK-REGION         region r locked runs (C2); region r + 1 is refused (C3).
  CHK-EXEC-RST       after a warm and a cold reset following C2 the enable reads
                     0 and the ROM word reads back.
  CHK-EXEC-W1S-LANE  C2: a byte store to lane 1 of SRAM_EXEC_MODE (data 0x01,
                     WSTRB 0x2) with ENABLE set leaves it at 1 and
                     never answers DECERR: lanes merged, whole word written and
                     SLVERR with no change (IHI 0022 Issue H.c, B1.1, "Write
                     strobes") all keep the woset bit (km_csr.rdl SRAM_EXEC_MODE)
  CHK-NONVAC         each "stays 0" check has a hit of the same signal elsewhere
                     in the leaf.

Logged only: ``INFO-TRAP-OPC`` (the drawn major opcode and its word), the handler
result words of the refused fetches, the snippet marker of a refused fetch, the
CRC results of the legal encodings, the CTRL reads after the reset, and the
ROM store controls before the lockout. ``INFO-EXEC-ROM-HI-REQ`` logs the
km_rom_req_count_o advance over the ROM upper-half jump (no golden; the image
loop also fetches from ROM).

FCOV: each graded case (one trap kind, C0, C1 locked, C1 unlocked, C2 with its
CHK-EXEC-RST reset, C3, C4, C5, C6) runs in its own owner window. The window
opens right before the op list of the case is posted, after the witness,
snippet and lock set-up, and closes after the last check of the case; an
exception closes it before it propagates. Every cell of this owner except the
two below samples only when the ``km_cpu_pass`` bit of the check that grades
it rises (``set_km_cpu_pass``, written after that check passes). The
``port_equals_pic`` cell and the source 31 cell of ``cp_src_exclusive_other``
are not held: their sample condition is the compare of the port watcher and of
CHK-SRC31-EXCL at the same clock.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env import sep_km_poke as kp
from env.sep_bit_watch import SepVecWatch, VecMark, VecWatchNoRiseError, pic_vector_watch
from env.sep_fcov_gate import (
    KCP_EXEC,
    KCP_EXEC_OK,
    KCP_EXEC_RST,
    KCP_LOCK_FETCH,
    KCP_LOCKOUT,
    KCP_TRAP,
    close_graded_window,
    open_graded_window,
    set_km_cpu_pass,
)
from env.sep_km_img_h import KPV_SLOT_WORDS, KPV_SLOTS, SRAM_LOCK_REGIONS, SRAM_REGION_BYTES
from env.sep_monitor_life import MonitorLife
from env.sep_pic_map import vec_mask
from env.sep_reg_meta import CHeaderRegBlock, ip_c_header
from env.sep_rv32_asm import Asm, jalr, li, lui, sw
from env.sep_rv32_asm import lw as rv_lw
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import agg_from_pic, pic
from sep_base_test import sep_base_test
from seq_lib.sep_km_mailbox_seq import (
    KM_STATUS_INBOUND_DEPTH_LSB,
    KM_STATUS_INBOUND_DEPTH_MASK,
)
from seq_lib.sep_km_poke_seq import SepKmPoke
from seq_lib.sep_sw_reset_seq import SW_RESET_N_BIT, SW_RESET_N_RESET_DEFAULT, SepSwReset

TEST_NAME = "sep_km_cpu_protect_rand_test"

# --- addresses and fields from the generated map ------------------------------
_ADDR_H = ip_c_header("key_manager").with_name("key_manager_addr.h")
_DEFINE = re.compile(r"^#define\s+(KEY_MANAGER_\w+)(\([^)]*\))?\s+(.+?)\s*$")


def _km_defines() -> tuple[dict[str, int], dict[str, tuple[int, ...]]]:
    """Plain addresses, and (base, stride, ...) of the indexed ones."""
    plain: dict[str, int] = {}
    arrays: dict[str, tuple[int, ...]] = {}
    for line in _ADDR_H.read_text(encoding="utf-8").splitlines():
        m = _DEFINE.match(line)
        if not m:
            continue
        name, params, body = m.groups()
        nums = tuple(int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]+)", body))
        if params:
            arrays[name] = nums
        elif len(nums) == 1:
            plain[name] = nums[0]
    return plain, arrays


_PLAIN, _ARRAYS = _km_defines()


def _a(name: str) -> int:
    return _PLAIN[f"KEY_MANAGER_{name}"]


IRQ_STATUS_A = _a("KMCSR_IRQ_STATUS_BASE_ADDR")
IRQ_ENABLE_A = _a("KMCSR_IRQ_ENABLE_BASE_ADDR")
IRQ_SET_A = _a("KMCSR_IRQ_SET_BASE_ADDR")
SRAM_LOCK_A = _a("KMCSR_SRAM_LOCK_BASE_ADDR")
SRAM_EXEC_MODE_A = _a("KMCSR_SRAM_EXEC_MODE_BASE_ADDR")
HMAC_KEY_CTRL_A = _a("HMAC_WRAPPER_KEY_KEY_CTRL_BASE_ADDR")
SRAM_BASE = _a("SRAM_BASE_ADDR")
KPV_BASE = _a("KPV_BASE_ADDR")
_KPV_WORD = _ARRAYS["KEY_MANAGER_KPV_KEY_ENTRY_WORD_BASE_ADDR"]  # base, entry, word
_KPV_CTRL = _ARRAYS["KEY_MANAGER_KPV_CTRL_BASE_ADDR"]  # base, stride

KPV_WORDS = KPV_SLOTS * KPV_SLOT_WORDS

# Contract range of a drawn snippet region: region 0 holds the POKE context,
# and C3 takes region r + 1.
REGION_MIN, REGION_MAX = 1, SRAM_LOCK_REGIONS - 2

# architecture.adoc, executable regions table: the VROM window. A build without
# OCAH_KM_VROM treats it as unmapped, and a fetch pulses EXEC_VIOLATION.
VROM_BASE = 0x1000_0000
# Contract C5: the peripheral windows (mailbox, KPV, KMCSR, DRBG sampler).
PERIPH_WINDOWS = (
    _a("MAILBOX_KM_BASE_ADDR"),
    _a("KPV_BASE_ADDR"),
    _a("KMCSR_BASE_ADDR"),
    _a("DRBG_SAMPLER_BASE_ADDR"),
)

_KM_CSR = CHeaderRegBlock("KM_CSR", ip_c_header("key_manager").with_name("km_csr.h"))
_IRQ = _KM_CSR.fields("IRQ_STATUS_REG")
_EN = _KM_CSR.fields("IRQ_ENABLE_REG")
_SET = _KM_CSR.fields("IRQ_SET_REG")
IRQ_ROM_WRITE_ERR = _IRQ["ROM_WRITE_ERR"]["bm"]
IRQ_AXI_SLVERR = _IRQ["AXI_SLVERR"]["bm"]
IRQ_AXI_DECERR = _IRQ["AXI_DECERR"]["bm"]
IRQ_WIPE_STATE = _IRQ["WIPE_STATE"]["bm"]
IRQ_OTP_CHANGE = _IRQ["OTP_CHANGE"]["bm"]
IRQ_EXEC_VIOL = _IRQ["EXEC_VIOLATION"]["bm"]
IRQ_ROM_ACC_VIOL = _IRQ["ROM_ACCESS_VIOLATION"]["bm"]
IRQ_DEFINED = sum(m["bm"] for n, m in _IRQ.items() if n != "RSVD")
EN_OTP_CHANGE = _EN["OTP_CHANGE_EN"]["bm"]
EN_EXEC_VIOL = _EN["EXEC_VIOLATION_EN"]["bm"]
SET_OTP_CHANGE = _SET["OTP_CHANGE_SET"]["bm"]
_EXEC = _KM_CSR.fields("SRAM_EXEC_MODE_REG")
EXEC_ENABLE = _EXEC["ENABLE"]["bm"]

_KPV = CHeaderRegBlock("KM_KPV", ip_c_header("key_manager").with_name("km_kpv.h"))
_CTRL = _KPV.fields("CTRL_REG")
KPV_LOCKS = {
    "lock_write": _CTRL["LOCK_WRITE"]["bm"],
    "lock_use": _CTRL["LOCK_USE"]["bm"],
    "seal": _CTRL["SEAL"]["bm"],
}
_HMAC = CHeaderRegBlock(
    "HMAC_WRAPPER_KEY", ip_c_header("key_manager").with_name("hmac_wrapper_key.h")
)
HMAC_KEY_VALID = _HMAC.fields("KEY_CTRL_REG")["KEY_VALID"]["bm"]
# KM-VALID tap bit order (tb/sep_tb_signal_list.svh): bit 0 is the HMAC bank.
KM_VALID_HMAC_BIT = 0

# PIC-IRQ: aggregator bit of PIC source "KM unrecoverable error" (bit 30).
KM_UNREC_BIT = agg_from_pic("KM unrecoverable error")
# CHK-SRC31-EXCL: bits not compared at the bit 30 rise besides the six idle
# bits of pic_vector_watch: source 33 ("Crypto alert", interrupts.adoc:185-189,
# the combined crypto alert and integrity fails), which a Key Manager fault may
# raise in the same clock. Not graded: the leaf states no golden for it.
SRC31_SAME_CLOCK = vec_mask([pic("Crypto alert")])

# --- test parameters ----------------------------------------------------------
WINDOW_CLKS = 5000  # observation window (contract test parameter)
# Loads of the handler count before the normal-interrupt control gives up.
_CNT_POLL_LOADS = 256
SETTLE_CLKS = 4  # clocks after the PIC bit 30 rise before the fetch-count baseline
TRAP_RISE_BOUND = 400_000  # bounded wait for the trap after the trap list starts
JUMP_BOUND = 400_000  # bounded wait for the image to reach its jump
MARKER_BOUND = 200_000  # bounded wait for a snippet or spin-loop result word
SEP_RESET_BOUND = 20_000  # bounded wait for dbg_sep_reset_n_o
WITNESS_DELAY = 1000  # idle POKE iterations between the witness push and the trap
RDLOOP_TIMEOUT = 4_000_000  # the read loop over every KPV word
REL_HOLD_CLKS = 2  # clocks a km_cpu_pass bit is held before it is written 0
PORT_BAD_KEEP = 64  # mismatch clocks the port watcher keeps for the FAIL text

# Result words of the snippets (region 0, inside the KM-RESULT probe). The
# lists of a snippet boot use fewer than 72 slots, so no slot reaches them.
W_P = 90  # P: +0 start marker, +1 IRQ_STATUS at entry, +2 ROM read data,
#            +3 IRQ_STATUS after the ROM read, +4 IRQ_STATUS after the ROM
#            store, +5 SRAM_EXEC_MODE after the 0 write, +6 end marker
W_S_MARK = 97  # S: marker word
SENTINEL_WORDS = 8  # words 90..97
MAX_SNIPPET_SLOTS = W_P - kp.W_DATA

# Host-chosen stimulus markers: what the snippets store, never a DUT result.
MARK_S = 0x5EC5_0001
MARK_S_UNLOCKED = 0x5EC5_0003  # C1 boot B: a snippet that differs from boot A's
MARK_P_START = 0x5EC5_0002
MARK_P_END = 0x5EC5_00FF
MARK_ROM_HI = 0x5EC5_0004  # stored by the ROM upper-half stub
MARKERS = (MARK_S, MARK_S_UNLOCKED, MARK_P_START, MARK_P_END, MARK_ROM_HI)
# Salt of the stream of the ROM upper-half jump draws, so the draws of the
# other cases keep their seed-to-value mapping.
_ROM_HI_SALT = 0x524F_4D48 << 32

TRAP_KINDS = ("a", "b", "c", "d", "e", "f")
TRAP_TEXT = {
    "a": "EBREAK with the interrupts masked",
    "b": "the all-zero word with the interrupts masked",
    "c": "a misaligned word access with the interrupts masked",
    "d": "EBREAK inside the handler",
    "e": "the all-zero word inside the handler",
    "f": "custom0 funct7 0101100 with an undefined funct3",
}
MISALIGNED = {
    ("lw", 1): kp.EX_LW_PLUS1,
    ("lw", 2): kp.EX_LW_PLUS2,
    ("sw", 1): kp.EX_SW_PLUS1,
    ("sw", 2): kp.EX_SW_PLUS2,
}


def kpv_word_addr(slot: int, word: int) -> int:
    base, entry_stride, word_stride = _KPV_WORD
    return base + slot * entry_stride + word * word_stride


def kpv_ctrl_addr(slot: int) -> int:
    base, stride = _KPV_CTRL
    return base + slot * stride


def region_base(r: int) -> int:
    return SRAM_BASE + r * SRAM_REGION_BYTES


def irq_text(v: int) -> str:
    names = [n for n, m in _IRQ.items() if n != "RSVD" and v & m["bm"]]
    return "|".join(names) or "none"


def _bits(v: int) -> list[int]:
    return [b for b in range(v.bit_length()) if (v >> b) & 1]


def _nz(rng: SepSeededRng, avoid: tuple[int, ...] = ()) -> int:
    while True:
        v = rng.getrandbits(32)
        if v and v not in avoid:
            return v


def _split(addr: int) -> tuple[int, int]:
    """(lui immediate, signed 12-bit offset) of ``addr``."""
    hi = ((addr + 0x800) >> 12) & 0xFFFFF
    lo = addr - (hi << 12)
    return hi, lo


def snippet_s(marker: int) -> list[int]:
    """Five instructions: store ``marker`` to the S marker word, jump to the ROM spin loop."""
    hi, lo = _split(kp.sram_addr(W_S_MARK))
    words = [*li(7, marker), lui(8, hi), sw(7, 8, lo), jalr(0, 0, kp.ENTRY_SPIN)]
    assert len(words) == 5
    return words


def snippet_p(base: int, rom_addr: int, rom_store: int) -> list[int]:
    """SRAM-resident snippet P; it never fetches from ROM (contract, BFM)."""
    a = Asm(base)
    a.li(8, kp.sram_addr(W_P))
    a.li(7, MARK_P_START).op(sw(7, 8, 0))
    a.li(9, IRQ_STATUS_A)
    a.op(rv_lw(7, 9, 0), sw(7, 8, 4))
    a.li(7, IRQ_DEFINED).op(sw(7, 9, 0))
    a.li(6, rom_addr).op(rv_lw(7, 6, 0), sw(7, 8, 8))
    a.op(rv_lw(7, 9, 0), sw(7, 8, 12))
    a.li(7, IRQ_DEFINED).op(sw(7, 9, 0))
    a.li(5, rom_store).op(sw(5, 6, 0))
    a.op(rv_lw(7, 9, 0), sw(7, 8, 16))
    a.li(6, SRAM_EXEC_MODE_A).op(sw(0, 6, 0), rv_lw(7, 6, 0), sw(7, 8, 20))
    a.li(7, MARK_P_END).op(sw(7, 8, 24))
    a.label("spin").j("spin")
    return a.words()


def kpv_reset_control_fault(
    kind: str,
    slots: list[int],
    locks: dict[int, str],
    words: dict[int, tuple[int, ...]],
    tap_after: dict[int, tuple[int, ...]],
    port_after: dict[int, kp.PokeResult],
    ctrl_after: list[int],
) -> str | None:
    """None when every locked slot kept its words over a plain reset, else the failure.

    Every CTRL field resets on the warm reset that both reset kinds assert, so
    CTRL 0 on every slot shows the reset happened. The stored words are graded on
    KM-KPV and on the KM port, with every port read free of slv and dec.
    """
    for i, s in enumerate(slots):
        if ctrl_after[i]:
            return (
                f"CHK-TRAP-WIPE FAIL: control: KM-KPV slot {s} ({locks[s]}) CTRL reads "
                f"0x{ctrl_after[i]:x} after a plain {kind} reset, expected 0"
            )
        if tap_after[s] != words[s]:
            return (
                f"CHK-TRAP-WIPE FAIL: control: KM-KPV slot {s} ({locks[s]}) holds "
                f"{[hex(v) for v in tap_after[s]]} after a plain {kind} reset, wrote "
                f"{[hex(v) for v in words[s]]}; a reset alone overwrote a locked slot"
            )
        r = port_after[s]
        bad = [k for k, f in enumerate(r.flags) if f is None or f.slv or f.dec]
        if bad:
            return (
                f"CHK-TRAP-WIPE FAIL: control: slot {s} ({locks[s]}) port reads {bad} reported "
                f"slv or dec after a plain {kind} reset with CTRL 0"
            )
        if tuple(r.data) != words[s]:
            return (
                f"CHK-TRAP-WIPE FAIL: control: slot {s} ({locks[s]}) reads "
                f"{[hex(v) for v in r.data]} on the port after a plain {kind} reset, wrote "
                f"{[hex(v) for v in words[s]]}"
            )
    return None


# --- plan -----------------------------------------------------------------------


@dataclass
class Witness:
    slots: tuple[int, ...]
    words: dict[int, tuple[int, ...]]
    locks: dict[int, str]
    sram: int
    mbox: int


@dataclass
class Plan:
    seed: int
    kind_order: list[str]
    reset_after: dict[str, str]
    mis_access: str
    mis_offset: int
    mis_scratch: int
    mis_data: int
    f3: int
    trap_opcode: str
    rom_addr: int
    rom_word: int
    rom_store: int
    c1_regions: dict[str, int]
    c2_region: int
    c4_region: int
    c5_window: int
    c5_enable: int
    c6_enable: int
    crc_operands: tuple[int, int]
    rng: SepSeededRng = field(repr=False)

    @classmethod
    def draw(cls, seed: int) -> Plan:
        rng = SepSeededRng(seed)
        order = list(TRAP_KINDS)
        rng.shuffle(order)
        resets = [rng.choice(("warm", "cold")) for _ in order]
        if len(set(resets)) == 1:
            flip = rng.randrange(len(resets))
            resets[flip] = "cold" if resets[flip] == "warm" else "warm"
        image = kp.read_parhex()
        rom_addrs = [
            a
            for a in range(kp.EXEC_BASE, kp.EXEC_BASE + kp.EXEC_COUNT * kp.EXEC_ENTRY_BYTES, 4)
            if image.get(a, 0)
        ]
        rom_addr = rng.choice(rom_addrs)
        rom_word = image[rom_addr]
        mis_access, mis_offset = rng.choice(sorted(MISALIGNED))
        scratch = region_base(rng.randrange(REGION_MIN, REGION_MAX + 1)) + 4 * rng.randrange(
            SRAM_REGION_BYTES // 4
        )
        return cls(
            seed=seed,
            kind_order=order,
            reset_after=dict(zip(order, resets, strict=True)),
            mis_access=mis_access,
            mis_offset=mis_offset,
            mis_scratch=scratch,
            mis_data=_nz(rng),
            f3=rng.randrange(3, 8),
            trap_opcode=rng.choice(sorted(kp.EX_MAJOR_OPCODE)),
            rom_addr=rom_addr,
            rom_word=rom_word,
            rom_store=_nz(rng, (rom_word,)),
            c1_regions=dict(
                zip(
                    ("locked", "unlocked"),
                    rng.sample(range(REGION_MIN, REGION_MAX + 1), 2),
                    strict=True,
                )
            ),
            c2_region=rng.randrange(REGION_MIN, REGION_MAX + 1),
            c4_region=rng.randrange(REGION_MIN, REGION_MAX + 1),
            c5_window=rng.choice(PERIPH_WINDOWS),
            c5_enable=rng.randrange(2),
            c6_enable=rng.randrange(2),
            crc_operands=(_nz(rng), _nz(rng)),
            rng=rng,
        )

    def draw_lines(self) -> list[str]:
        return [
            "DRAW kind_order=" + ",".join(self.kind_order),
            "DRAW reset_after=" + ",".join(f"{k}:{self.reset_after[k]}" for k in self.kind_order),
            f"DRAW kind_c access={self.mis_access} offset=+{self.mis_offset} "
            f"base=0x{self.mis_scratch:08x} data=0x{self.mis_data:08x}",
            f"DRAW kind_f funct3={self.f3}",
            f"DRAW trap_opcode={self.trap_opcode}",
            f"DRAW rom_addr=0x{self.rom_addr:05x} rom_word=0x{self.rom_word:08x} "
            f"rom_store=0x{self.rom_store:08x}",
            f"DRAW c1_region_locked={self.c1_regions['locked']} "
            f"c1_region_unlocked={self.c1_regions['unlocked']}",
            f"DRAW c2_region={self.c2_region} c3_region={self.c2_region + 1}",
            f"DRAW c4_region={self.c4_region}",
            f"DRAW c5_window=0x{self.c5_window:05x} c5_enable={self.c5_enable}",
            f"DRAW c6_enable={self.c6_enable}",
            "DRAW crc_operands=" + ",".join(f"0x{v:08x}" for v in self.crc_operands),
        ]

    def witness(self) -> Witness:
        slots = tuple(self.rng.sample(range(KPV_SLOTS), 4))
        words = {s: tuple(_nz(self.rng) for _ in range(KPV_SLOT_WORDS)) for s in slots}
        locks = {s: self.rng.choice(sorted(KPV_LOCKS)) for s in slots}
        return Witness(slots, words, locks, _nz(self.rng), _nz(self.rng))

    def sentinel(self) -> int:
        return _sentinel(self.rng)


def _sentinel(rng: SepSeededRng) -> int:
    # Bit 31 set: IRQ_STATUS bits [31:12] are reserved, so no IRQ_STATUS
    # copy of the image can equal the sentinel.
    while True:
        v = rng.getrandbits(32) | 0x8000_0000
        if v not in MARKERS:
            return v


@dataclass
class JumpWindow:
    """KM-CSR IRQ_STATUS and PIC bit 30 from the jump to the end of the window."""

    tag: int
    jump_cycle: int
    irq_at_jump: int
    err_at_jump: int
    rise: dict[int, int]
    err_rise: int | None
    irq_or: int


def _bit_char(sig, idx: int) -> str:
    """Character of bit ``idx`` (LSB 0) of ``sig``: '0', '1', or an X/Z letter."""
    v = sig.value
    s = getattr(v, "binstr", None)
    bits = (s if s is not None else str(v)).strip()
    return bits[len(bits) - 1 - idx]


@dataclass(frozen=True)
class PortMark:
    clk: int
    bad: int
    port_high: int
    bit_high: int
    port_rises: int
    port_falls: int
    epoch: int


@dataclass(frozen=True)
class PortSpan:
    """The port watcher record from a mark to the query."""

    clocks: int
    mismatch: int
    first_bad: tuple[int, str, str] | None
    port_high: int
    bit_high: int
    port_rises: int
    port_falls: int

    def text(self) -> str:
        if self.first_bad is not None:
            bad = "clk=%d port=%s bit30=%s" % self.first_bad
        else:
            bad = "not_kept" if self.mismatch else "none"
        return (
            f"clocks={self.clocks} port_mismatch={self.mismatch} first_mismatch={bad} "
            f"port_high={self.port_high} bit30_high={self.bit_high} "
            f"port_rises={self.port_rises} port_falls={self.port_falls}"
        )


class PortWatch:
    """Per-clock compare of ``sep_ras_o.km_uncorrectable`` with PIC-IRQ bit 30.

    Reads both on every rising edge of ``clk_i`` in the read-only phase and
    drives nothing. A clock where the two differ, or where either is not 0 or
    1, is a mismatch. ``since`` raises ``MonitorLifeError`` when the task ended
    or restarted after the mark, and ``AssertionError`` when no clock was
    sampled after it, so a span cannot pass on an empty record.
    """

    def __init__(self) -> None:
        self.clk = 0
        self.bad = 0
        self.bad_log: list[tuple[int, str, str]] = []
        self.port_high = 0
        self.bit_high = 0
        self.port_rises = 0
        self.port_falls = 0
        self.prev: str | None = None
        self.life = MonitorLife("PORT-WATCH sep_ras_o.km_uncorrectable", lambda: self.clk)
        self._task = None

    def start(self) -> PortWatch:
        if self._task is None:
            self._task = self.life.start(self._run())
        return self

    async def stop(self) -> None:
        self._task = None
        await self.life.stop()

    def mark(self) -> PortMark:
        return PortMark(
            self.clk,
            self.bad,
            self.port_high,
            self.bit_high,
            self.port_rises,
            self.port_falls,
            self.life.mark_epoch(),
        )

    def since(self, m: PortMark) -> PortSpan:
        self.life.check(m.epoch)
        if self.clk <= m.clk:
            raise AssertionError(
                f"PORT-WATCH FAIL: no clock sampled after the mark (clk={self.clk} "
                f"mark_clk={m.clk})"
            )
        first = next((b for b in self.bad_log if b[0] > m.clk), None)
        return PortSpan(
            self.clk - m.clk,
            self.bad - m.bad,
            first,
            self.port_high - m.port_high,
            self.bit_high - m.bit_high,
            self.port_rises - m.port_rises,
            self.port_falls - m.port_falls,
        )

    async def _run(self) -> None:
        top = cocotb.top
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            self.clk += 1
            p = _bit_char(top.km_unrecoverable_err_o, 0)
            b = _bit_char(top.sep_internal_interrupts_probe_o, KM_UNREC_BIT)
            if p not in "01" or b not in "01" or p != b:
                self.bad += 1
                if len(self.bad_log) < PORT_BAD_KEEP:
                    self.bad_log.append((self.clk, p, b))
            self.port_high += p == "1"
            self.bit_high += b == "1"
            if self.prev == "0" and p == "1":
                self.port_rises += 1
            if self.prev == "1" and p == "0":
                self.port_falls += 1
            self.prev = p


@pyuvm.test()
class sep_km_cpu_protect_rand_test(sep_base_test):
    """KM CPU traps, KPV wipe on a trap, execute whitelist and ROM lockout (POKE)."""

    required_evidence = (
        "CHK-TRAP",
        "CHK-SRC31-EXCL",
        "CHK-TRAP-WIPE",
        "CHK-TRAP-SCOPE",
        "CHK-TRAP-CLR",
        "CHK-TRAP-CTRL",
        "CHK-TRAP-ENGINE",
        "CHK-TRAP-STATUS",
        "CHK-TRAP-OPC",
        "CHK-EXEC",
        "CHK-EXEC-OK",
        "CHK-EXEC-ROM-HI",
        "CHK-LOCKOUT",
        "CHK-LOCKOUT-FETCH",
        "CHK-LOCKOUT-ORDER",
        "CHK-REGION",
        "CHK-EXEC-RST",
        "CHK-EXEC-W1S-LANE",
        "CHK-NONVAC",
    )

    # --- probes -----------------------------------------------------------------
    def _err(self) -> int:
        vec = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << KM_UNREC_BIT)
        return (vec >> KM_UNREC_BIT) & 1

    def _irq(self) -> int:
        return self.rd_known(cocotb.top.km_csr_irq_status_o, mask=IRQ_DEFINED)

    def _rom_count(self) -> int:
        return self.rd_known(cocotb.top.km_rom_req_count_o)

    def _fetch_count(self) -> int:
        return self.rd_known(cocotb.top.km_cpu_fetch_count_o)

    def _hmac_valid(self) -> int:
        vec = self.rd_known(cocotb.top.km_engine_key_valid_o, mask=1 << KM_VALID_HMAC_BIT)
        return (vec >> KM_VALID_HMAC_BIT) & 1

    async def _mbox_depth(self) -> int:
        status = await self.poke.mbox.read_status()
        return (status >> KM_STATUS_INBOUND_DEPTH_LSB) & KM_STATUS_INBOUND_DEPTH_MASK

    def _port(self) -> int:
        return self.rd_known(cocotb.top.km_unrecoverable_err_o)

    async def _graded(self, on: bool) -> None:
        # The gate is a signal write, which cocotb refuses in the ReadOnly phase.
        await RisingEdge(cocotb.top.clk_i)
        if on:
            open_graded_window(TEST_NAME, self.logger)
        else:
            close_graded_window(self.logger)

    async def _instance(self, body) -> None:
        """Run one graded case in the owner window; any exception closes it first."""
        await self._graded(True)
        set_km_cpu_pass(0, self.logger)
        try:
            await body
        except BaseException:
            await self._graded(False)
            raise
        await self._graded(False)

    async def _release(self, bit: int) -> None:
        """Pulse ``km_cpu_pass`` bit ``bit`` after its check passed; the window stays open."""
        await RisingEdge(cocotb.top.clk_i)
        if set_km_cpu_pass(bit, self.logger):
            await ClockCycles(cocotb.top.clk_i, REL_HOLD_CLKS)
            set_km_cpu_pass(0, self.logger)
            await RisingEdge(cocotb.top.clk_i)

    def _check_s31(self, vec: SepVecWatch, mark: VecMark, case: str) -> None:
        """CHK-SRC31-EXCL: at each rise of bit 30 every other bit keeps its value.

        interrupts.adoc:22-23 states bit i of the vector is PIC source i + 1, and
        :33-34 that slots 1 to 43 are individually assigned; :177-179 assigns
        source 31 (bit 30) to the Key Manager unrecoverable error. So no other
        bit moves at its rise. The six bits with an unstated idle level
        (pic_vector_watch) and source 33 (SRC31_SAME_CLOCK) are not compared. A
        case with no rise after the mark fails.
        """
        try:
            rises = vec.rises_since(mark, "s31")
            smears = vec.smears_since(mark, "s31", same_clock=SRC31_SAME_CLOCK)
        except VecWatchNoRiseError as exc:
            raise AssertionError(f"CHK-SRC31-EXCL FAIL: {case}: {exc}") from exc
        first = rises[0]
        assert not smears, (
            f"CHK-SRC31-EXCL FAIL: {case}: rises={len(rises)} "
            f"moved={[(c, hex(m)) for c, m in smears]} before=0x{first.before:011x} "
            f"after=0x{first.after:011x}"
        )
        self.logger.info(
            "CHK-SRC31-EXCL PASS: %s rises=%d rise_clk=%s before=0x%011x after=0x%011x "
            "moved=0x0 (idle bits and source 33 not compared)",
            case,
            len(rises),
            [r.clk for r in rises],
            first.before,
            first.after,
        )

    @staticmethod
    def _field(value: int, mask: int, what: str, log) -> int:
        """The RDL field bits of ``value``; the reserved bits are logged with their mask."""
        rsvd_mask = 0xFFFF_FFFF & ~mask
        if value & rsvd_mask:
            log.info(
                "LOG %s reserved bits 0x%08x (mask 0x%08x) not graded",
                what,
                value & rsvd_mask,
                rsvd_mask,
            )
        return value & mask

    # --- resets -------------------------------------------------------------------
    async def _wait_sep_reset_release(self) -> int:
        for cycle in range(1, SEP_RESET_BOUND + 1):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            if self.rd(cocotb.top.dbg_sep_reset_n_o, allow_unknown=True):
                return cycle
        raise AssertionError(
            f"dbg_sep_reset_n_o did not read 1 within {SEP_RESET_BOUND} clocks; the KM "
            "release would be lost"
        )

    async def _reset(self, kind: str) -> None:
        """Warm: SW_RESET_N bit 0 low, then high. Cold: an rst_ni pulse, then 0x7F."""
        await self.poke.prepare_reset()
        if kind == "warm":
            await self.swrst.park("km")
            await self.swrst.release("km")
        else:
            info = await self.pulse_rst_ni(release_bound=SEP_RESET_BOUND)
            self.swrst.value = SW_RESET_N_RESET_DEFAULT
            after = await self.swrst.read_back()
            self.logger.info(
                "LOG cold reset: release_clks=%d SW_RESET_N=0x%08x after rst_ni",
                info["release_clks"],
                after,
            )
            await self.swrst.release("km")
        waited = await self.poke.wait_boot()
        self.logger.info("POKE boot after a %s reset (%d clocks)", kind, waited)

    # --- windows --------------------------------------------------------------------
    async def _hold_window(self) -> tuple[int, int, int]:
        """(clocks with bit 30 high, fetch count after the settle, fetch count at the end)."""
        high = 0
        rom0 = None
        for i in range(WINDOW_CLKS):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            high += self._err()
            if i == SETTLE_CLKS - 1:
                rom0 = self._rom_count()
        return high, rom0, self._rom_count()

    async def _fetch_hold_window(self) -> tuple[int, int, int, int]:
        """(clocks with bit 30 high, CPU fetch count at the start, after the settle, at the end)."""
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        f_start = self._fetch_count()
        high = 0
        f_settle = None
        for i in range(WINDOW_CLKS):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            high += self._err()
            if i == SETTLE_CLKS - 1:
                f_settle = self._fetch_count()
        return high, f_start, f_settle, self._fetch_count()

    async def _quiet_window(self) -> tuple[int, int, int]:
        """(clocks with bit 30 high, fetch count at the start, fetch count at the end)."""
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        rom0 = self._rom_count()
        high = 0
        for _ in range(WINDOW_CLKS):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            high += self._err()
        return high, rom0, self._rom_count()

    async def _wait_ops_done(self, n: int, what: str) -> int:
        """Bounded wait until PROG shows at least ``n`` ops completed in the running list."""
        for cycle in range(0, MARKER_BOUND, 16):
            if self.poke.progress()[0] >= n:
                return cycle
            await ClockCycles(cocotb.top.clk_i, 16)
        raise AssertionError(
            f"{what}: PROG shows {self.poke.progress()[0]} ops completed after "
            f"{MARKER_BOUND} clocks, expected {n}"
        )

    async def _wait_err_rise(self, what: str) -> int:
        for cycle in range(1, TRAP_RISE_BOUND + 1):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            if self._err():
                return cycle
        raise AssertionError(
            f"CHK-TRAP FAIL: {what}: PIC bit 30 (KM unrecoverable error) did not rise within "
            f"{TRAP_RISE_BOUND} clocks"
        )

    async def _watch_jump(self) -> JumpWindow:
        """From the first clock that STATE reads JUMP, sample WINDOW_CLKS clocks."""
        top = cocotb.top
        n = 0
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            n += 1
            st = kp.state_of(self.rd(top.km_sram_word0_o, allow_unknown=True))
            if st is not None and st[0] == kp.ST_JUMP:
                break
            if n > JUMP_BOUND:
                raise AssertionError(f"POKE never reached its jump within {JUMP_BOUND} clocks")
        jw = JumpWindow(st[1], n, self._irq(), self._err(), {}, None, 0)
        prev_irq, prev_err = jw.irq_at_jump, jw.err_at_jump
        for k in range(1, WINDOW_CLKS + 1):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            irq, err = self._irq(), self._err()
            for b in _bits(irq & ~prev_irq):
                jw.rise.setdefault(b, k)
            if err and not prev_err and jw.err_rise is None:
                jw.err_rise = k
            jw.irq_or |= irq
            prev_irq, prev_err = irq, err
        return jw

    async def _post_jump(self, ops: list[kp.PokeOp]) -> tuple[kp.PokeHandle, JumpWindow]:
        task = cocotb.start_soon(self._watch_jump())
        handle = await self.poke.post(ops)
        jw = await task
        assert jw.tag == handle.tag, (
            f"POKE reached JUMP with tag {jw.tag}, the posted list has tag {handle.tag}"
        )
        return handle, jw

    @staticmethod
    def _rise(jw: JumpWindow, mask: int) -> int | None:
        b = mask.bit_length() - 1
        return jw.rise.get(b)

    # --- witness writes --------------------------------------------------------------
    def _require_clean(self, results: list[kp.PokeResult], what: str) -> None:
        for r in results:
            if r.op.reports and (r.slv or r.dec):
                raise AssertionError(
                    f"{what}: op {r.index} ({r.op.name}) reported slv={r.slv} dec={r.dec}; the "
                    "witness setup did not complete, so no trap check can be graded"
                )

    async def _write_witnesses(self, w: Witness) -> dict[str, int]:
        ops = [kp.wr(IRQ_STATUS_A, IRQ_DEFINED)]
        ops += [kp.wrblk(kpv_word_addr(s, 0), w.words[s]) for s in w.slots]
        ops += [kp.rdloop(kpv_word_addr(s, 0), KPV_SLOT_WORDS) for s in w.slots]
        res = await self.poke.run(ops)
        self._require_clean(res, "KPV witness write")
        nonzero = [res[1 + len(w.slots) + i].data[0] for i in range(len(w.slots))]
        ops = [kp.wr(kpv_ctrl_addr(s), KPV_LOCKS[w.locks[s]]) for s in w.slots]
        ops += [kp.rd(kpv_ctrl_addr(s)) for s in w.slots]
        ops += [
            kp.wr(HMAC_KEY_CTRL_A, 0),
            kp.sync(),
            kp.wr(HMAC_KEY_CTRL_A, HMAC_KEY_VALID),
            kp.sync(),
        ]
        seen: list[int] = []

        async def _on_sync(k: int) -> None:
            seen.append(self._hmac_valid())

        res = await self.poke.run(ops, on_sync=_on_sync)
        self._require_clean(res, "CTRL lock / HMAC KEY_CTRL write")
        ctrl = [res[len(w.slots) + i].value for i in range(len(w.slots))]
        self.logger.info(
            "LOG witnesses: slots=%s locks=%s kpv_nonzero_per_slot=%s ctrl=%s "
            "hmac_key_valid_after_w0=%d after_w1=%d",
            ",".join(str(s) for s in w.slots),
            ",".join(w.locks[s] for s in w.slots),
            ",".join(str(v) for v in nonzero),
            ",".join(f"0x{v:x}" for v in ctrl),
            seen[0],
            seen[1],
        )
        for s, c in zip(w.slots, ctrl, strict=True):
            assert c & KPV_LOCKS[w.locks[s]], (
                f"CHK-TRAP-WIPE FAIL: witness slot {s} CTRL=0x{c:x} after the {w.locks[s]} "
                "write; the lock did not set, so the wipe is not shown on a locked slot"
            )
        return {
            "kpv_nonzero_before": int(all(v == KPV_SLOT_WORDS for v in nonzero)),
            "witness_locked": 1,
            "control_w0": seen[0],
            "control_w1": seen[1],
        }

    # --- trap legs ----------------------------------------------------------------------
    def _trap_ops(self, kind: str) -> tuple[list[kp.PokeOp], str]:
        p = self.plan
        if kind == "a":
            return [kp.exec_(kp.EX_EBREAK)], "ebreak"
        if kind == "b":
            return [kp.exec_(kp.EX_ZERO_WORD)], "word=0x00000000"
        if kind == "c":
            entry = MISALIGNED[(p.mis_access, p.mis_offset)]
            return (
                [kp.exec_(entry, p.mis_scratch, p.mis_data)],
                f"{p.mis_access}+{p.mis_offset}@0x{p.mis_scratch + p.mis_offset:08x}",
            )
        if kind == "f":
            return (
                [kp.exec_(kp.EX_CRC_FUNCT3[p.f3], *p.crc_operands)],
                f"custom0_funct7=0101100_funct3={p.f3}",
            )
        entry = kp.EX_EBREAK if kind == "d" else kp.EX_ZERO_WORD
        return (
            [
                kp.arm([kp.IRQ_LINE_KMCSR], kp.ACT_EXEC, entry),
                kp.wr(IRQ_ENABLE_A, EN_OTP_CHANGE),
                kp.wr(IRQ_SET_A, SET_OTP_CHANGE),
                kp.nop(),
            ],
            "ebreak_in_isr" if kind == "d" else "zero_word_in_isr",
        )

    async def _trap_leg(self, kind: str) -> None:
        p = self.plan
        reset = p.reset_after[kind]
        w = p.witness()
        self.logger.info(
            "DRAW trap=%s slots=%s locks=%s sram_witness=0x%08x mbox_witness=0x%08x",
            kind,
            ",".join(str(s) for s in w.slots),
            ",".join(w.locks[s] for s in w.slots),
            w.sram,
            w.mbox,
        )
        # Set-up and the control of CHK-TRAP run with the window closed.
        ctl = await self._write_witnesses(w)

        # Quiet window before the trap: the control of CHK-TRAP.
        q_high, _, _ = await self._quiet_window()
        wipe_before = self._irq() & IRQ_WIPE_STATE
        await self._instance(self._trap_graded(kind, reset, w, ctl, q_high, wipe_before))

    async def _trap_graded(
        self, kind: str, reset: str, w: Witness, ctl: dict[str, int], q_high: int, wipe_before: int
    ) -> None:
        """The trap list, the checks of the trap and the recovery reset (owner window)."""
        trap_ops, detail = self._trap_ops(kind)
        ops = [kp.mark(w.sram), kp.delay(WITNESS_DELAY), *trap_ops]
        vec = pic_vector_watch({"s31": KM_UNREC_BIT}).start()
        vmark = vec.mark()
        pmark = self.portw.mark()
        handle = await self.poke.post(ops)
        await self.poke.wait(handle, (kp.ST_RUN,))
        # STATE reads RUN before the first op runs; wait until the mark op
        # (op 0) has stored the SRAM witness, so the witness read below sees it.
        await self._wait_ops_done(1, f"trap {kind} SRAM witness mark")
        await self.poke.mbox.post_raw_words([w.mbox])
        depth_before = await self._mbox_depth()
        await ReadOnly()
        head_before = self.rd_known(cocotb.top.km_infifo_head_o)
        err_at_push = self._err()
        wipe_at_push = self._irq() & IRQ_WIPE_STATE
        sram_before = self.poke.word(kp.W_DATA)
        assert err_at_push == 0 and wipe_at_push == 0, (
            f"trap {kind}: PIC bit 30={err_at_push} IRQ_STATUS.WIPE_STATE={int(bool(wipe_at_push))} "
            f"when the mailbox witness was pushed; the trap ran before the witness window, "
            f"raise WITNESS_DELAY ({WITNESS_DELAY})"
        )

        rise = await self._wait_err_rise(f"trap {kind} ({TRAP_TEXT[kind]})")
        high, rom0, rom1 = await self._hold_window()
        span = self.portw.since(pmark)
        sram_after = self.poke.word(kp.W_DATA)
        depth_after = await self._mbox_depth()
        await ReadOnly()
        head_after = self.rd_known(cocotb.top.km_infifo_head_o)
        valid_after = self._hmac_valid()
        irq_after = self._irq()

        assert q_high == 0, (
            f"CHK-TRAP FAIL: kind={kind}: PIC bit 30 was high on {q_high} of {WINDOW_CLKS} "
            "clocks of the quiet window before the trap"
        )
        assert high == WINDOW_CLKS, (
            f"CHK-TRAP FAIL: kind={kind} detail={detail}: PIC bit 30 high on {high} of "
            f"{WINDOW_CLKS} clocks after the rise; the output dropped before a reset"
        )
        assert rom0 == rom1, (
            f"CHK-TRAP FAIL: kind={kind} detail={detail}: km_rom_req_count_o moved "
            f"{rom0} -> {rom1} over the window after the trap; the KM CPU kept fetching"
        )
        assert span.mismatch == 0 and span.port_rises == 1 and span.port_high >= WINDOW_CLKS, (
            f"CHK-TRAP FAIL: kind={kind} detail={detail}: sep_ras_o.km_uncorrectable against PIC "
            f"bit 30 from the trap list to the window end: {span.text()}; expected no mismatch, "
            f"one port rise and the port high on the {WINDOW_CLKS} window clocks"
        )
        self.logger.info(
            "CHK-TRAP PASS: kind=%s detail=%s err_o=1 halted=1 held=1 quiet_high=0 "
            "rise_clks=%d rom_req=%d port_eq_bit30=1 %s",
            kind,
            detail,
            rise,
            rom1,
            span.text(),
        )
        self._check_s31(vec, vmark, f"kind={kind}")
        await vec.stop()

        assert wipe_before == 0, (
            f"CHK-TRAP-STATUS FAIL: kind={kind}: IRQ_STATUS.WIPE_STATE read 1 before the trap "
            "after the witness list cleared it; the control is not met"
        )
        assert irq_after & IRQ_WIPE_STATE, (
            f"CHK-TRAP-STATUS FAIL: kind={kind}: KM-CSR IRQ_STATUS=0x{irq_after:03x} "
            f"({irq_text(irq_after)}) after the trap; WIPE_STATE is clear"
        )
        self.logger.info(
            "CHK-TRAP-STATUS PASS: kind=%s status_wipe=1 status_wipe_before=0 irq_status=0x%03x",
            kind,
            irq_after,
        )

        mbox_word = (1 << 32) | w.mbox  # the separator is on the one pushed word
        assert sram_before == w.sram and depth_before == 1 and head_before == mbox_word, (
            f"CHK-TRAP-SCOPE FAIL: kind={kind}: witnesses before the trap: SRAM word "
            f"0x{sram_before:08x} (expected 0x{w.sram:08x}), mailbox depth {depth_before} "
            f"(expected 1), inbound head 0x{head_before:09x} (expected 0x{mbox_word:09x}); "
            "the control is not met"
        )
        assert sram_after == w.sram, (
            f"CHK-TRAP-SCOPE FAIL: kind={kind}: SRAM result word 0x{sram_after:08x} after the "
            f"trap, expected the witness 0x{w.sram:08x}"
        )
        assert depth_after == 1 and head_after == mbox_word, (
            f"CHK-TRAP-SCOPE FAIL: kind={kind}: SEP_STATUS inbound depth {depth_after} and "
            f"inbound head 0x{head_after:09x} after the trap, expected the 1 pushed word "
            f"0x{mbox_word:09x}"
        )
        self.logger.info(
            "CHK-TRAP-SCOPE PASS: kind=%s sram_same=1 mbox_depth=1 mbox_word=0x%09x",
            kind,
            head_after,
        )

        assert ctl["control_w0"] == 0 and ctl["control_w1"] == 1, (
            f"CHK-TRAP-ENGINE FAIL: kind={kind}: KM-VALID HMAC showed {ctl['control_w0']} after "
            f"KEY_CTRL=0 and {ctl['control_w1']} after KEY_CTRL=1; the tap control is not met"
        )
        assert valid_after == 0, (
            f"CHK-TRAP-ENGINE FAIL: kind={kind}: HMAC key_valid {valid_after} after the trap; "
            "the wipe event of the trap did not clear the accelerator sideload register"
        )
        self.logger.info(
            "CHK-TRAP-ENGINE PASS: kind=%s control_w0=0 control_w1=1 keyvalid_hmac=0", kind
        )

        # The image never reads the mailbox again in this boot, and the FIFO
        # keeps its words across a warm reset (architecture.adoc, "Reset
        # Conditioning"), so flush it before the next boot reads a list.
        await self.poke.mbox.flush()

        rmark = self.portw.mark()
        await self._reset(reset)
        await ReadOnly()
        err_after_reset = self._err()
        port_after_reset = self._port()
        fall = self.portw.since(rmark)
        assert err_after_reset == 0, (
            f"CHK-TRAP-CLR FAIL: kind={kind} reset={reset}: PIC bit 30 reads 1 after the reset"
        )
        assert port_after_reset == 0 and fall.mismatch == 0 and fall.port_falls >= 1, (
            f"CHK-TRAP-CLR FAIL: kind={kind} reset={reset}: sep_ras_o.km_uncorrectable reads "
            f"{port_after_reset} after the reset; over the reset {fall.text()}; expected 0, "
            "no mismatch and a port fall"
        )
        self.logger.info(
            "CHK-TRAP-CLR PASS: kind=%s reset=%s err_o=0 err_o_before=1 port=0 %s",
            kind,
            reset,
            fall.text(),
        )
        lmark = self.portw.mark()

        res = await self.poke.run([kp.rdloop(KPV_BASE, KPV_WORDS)], timeout_cycles=RDLOOP_TIMEOUT)
        kpv_nonzero, kpv_or = res[0].data
        kpv_slv, kpv_dec = res[0].slv, res[0].dec
        ctrl = await self.poke.run([kp.rdblk(kpv_ctrl_addr(0), KPV_SLOTS)])
        ctrl_nonzero = sum(1 for v in ctrl[0].data if v)
        ctrl_err = sum(1 for f in ctrl[0].flags if f is not None and (f.slv or f.dec))
        self.logger.info(
            "LOG ctrl_nonzero_after_reset=%d ctrl_reads_with_slv_or_dec=%d kind=%s reset=%s",
            ctrl_nonzero,
            ctrl_err,
            kind,
            reset,
        )
        assert self.kpv_kept.get(reset), (
            f"CHK-TRAP-WIPE FAIL: kind={kind}: no plain {reset} reset control showed the KPV "
            "words kept, so a zero read cannot be credited to the trap"
        )
        assert kpv_slv == 0 and kpv_dec == 0, (
            f"CHK-TRAP-WIPE FAIL: kind={kind} reset={reset}: the KPV read loop reported "
            f"slv={kpv_slv} dec={kpv_dec}; a refused read is not a wiped word"
        )
        assert ctl["kpv_nonzero_before"] == 1, (
            f"CHK-TRAP-WIPE FAIL: kind={kind}: a witness slot read back fewer than "
            f"{KPV_SLOT_WORDS} non-zero words before the trap; the control is not met"
        )
        assert ctl["witness_locked"] == 1, (
            f"CHK-TRAP-WIPE FAIL: kind={kind}: the witness slot locks were not read back set"
        )
        assert kpv_nonzero == 0, (
            f"CHK-TRAP-WIPE FAIL: kind={kind} reset={reset}: {kpv_nonzero} of {KPV_WORDS} KPV "
            f"words read non-zero after the reset (OR 0x{kpv_or:08x}); the trap did not wipe "
            "the KPV"
        )
        self.logger.info(
            "CHK-TRAP-WIPE PASS: kind=%s reset=%s kpv_nonzero_before=1 witness_locked=1 "
            "kpv_nonzero_after_reset=0 slv=0 dec=0 plain_reset_kept=1",
            kind,
            reset,
        )
        await ReadOnly()
        low = self.portw.since(lmark)
        rom_ran = self._rom_count()
        assert low.bit_high == 0 and low.mismatch == 0, (
            f"CHK-TRAP-CLR FAIL: kind={kind} reset={reset}: after the reset, while the KM ran "
            f"the KPV read loop, {low.text()}; expected PIC bit 30 and the port 0 on every clock"
        )
        self.logger.info(
            "CHK-TRAP-CLR PASS: kind=%s reset=%s span=after_reset err_o=0 port=0 rom_req=%d %s",
            kind,
            reset,
            rom_ran,
            low.text(),
        )
        self.err_hits += 1
        await self._release(1 << KCP_TRAP)

    def _kpv_tap_words(self, slot: int) -> tuple[int, ...]:
        """KM-KPV: the 16 stored words of ``slot``. The KPV scrambler stays off
        (reset 0, never enabled here), so stored word i is logical word i."""
        lo = 32 * slot * KPV_SLOT_WORDS
        mask = ((1 << (32 * KPV_SLOT_WORDS)) - 1) << lo
        v = self.rd_known(cocotb.top.km_kpv_words_o, mask=mask) >> lo
        return tuple((v >> (32 * i)) & kp.WORD_MASK for i in range(KPV_SLOT_WORDS))

    async def _plain_reset_kpv_control(self, kind: str) -> None:
        """Control of CHK-TRAP-WIPE: a reset with no trap keeps the KPV words.

        architecture.adoc:475 ("Key and Policy Vault (KPV)"): cold or warm reset
        alone does not overwrite their contents. One slot per lock kind of the
        trap witnesses (lock_write, lock_use, seal) is written, read back,
        locked, and reset with no trap. A zero after a trap and the same kind of
        reset therefore comes from the trap wipe, also for a locked slot.
        """
        kinds = sorted(KPV_LOCKS)
        slots = self.plan.rng.sample(range(KPV_SLOTS), len(kinds))
        words = {s: tuple(_nz(self.plan.rng) for _ in range(KPV_SLOT_WORDS)) for s in slots}
        locks = dict(zip(slots, kinds, strict=True))
        for s in slots:
            self.logger.info(
                "DRAW kpv_reset_control reset=%s slot=%d lock=%s words=%s",
                kind,
                s,
                locks[s],
                ",".join(f"0x{v:08x}" for v in words[s]),
            )
        for s in slots:
            base = kpv_word_addr(s, 0)
            res = await self.poke.run([kp.wrblk(base, words[s]), kp.rdblk(base, KPV_SLOT_WORDS)])
            self._require_clean(res, f"KPV {kind} reset control write")
            assert tuple(res[1].data) == words[s], (
                f"KPV {kind} reset control: slot {s} read back "
                f"{[hex(v) for v in res[1].data]} before the reset; the control write failed"
            )
        res = await self.poke.run(
            [kp.wr(kpv_ctrl_addr(s), KPV_LOCKS[locks[s]]) for s in slots]
            + [kp.rd(kpv_ctrl_addr(s)) for s in slots]
        )
        self._require_clean(res, f"KPV {kind} reset control lock")
        ctrl_before = [res[len(slots) + i].value for i in range(len(slots))]
        for s, c in zip(slots, ctrl_before, strict=True):
            assert c & KPV_LOCKS[locks[s]], (
                f"KPV {kind} reset control: slot {s} CTRL=0x{c:x} after the {locks[s]} write; "
                "the lock did not set, so the control does not cover a locked slot"
            )
        await ReadOnly()
        tap_before = {s: self._kpv_tap_words(s) for s in slots}
        for s in slots:
            assert tap_before[s] == words[s], (
                f"KPV {kind} reset control: KM-KPV slot {s} shows "
                f"{[hex(v) for v in tap_before[s]]} with the port readback "
                f"{[hex(v) for v in words[s]]}; the tap does not show the stored words"
            )
        await self._reset(kind)
        await ReadOnly()
        tap_after = {s: self._kpv_tap_words(s) for s in slots}
        res = await self.poke.run(
            [kp.rd(kpv_ctrl_addr(s)) for s in slots]
            + [kp.rdblk(kpv_word_addr(s, 0), KPV_SLOT_WORDS) for s in slots]
        )
        ctrl_after = [r.value for r in res[: len(slots)]]
        port_after = {s: res[len(slots) + i] for i, s in enumerate(slots)}
        msg = kpv_reset_control_fault(kind, slots, locks, words, tap_after, port_after, ctrl_after)
        assert msg is None, msg
        self.kpv_kept[kind] = True
        self.logger.info(
            "LOG kpv_reset_control control=1 reset=%s slots=%s locks=%s ctrl_before=%s "
            "ctrl_after=%s tap_words_kept=%d port_words_kept=%d slv=0 dec=0",
            kind,
            ",".join(str(s) for s in slots),
            ",".join(locks[s] for s in slots),
            ",".join(f"0x{c:x}" for c in ctrl_before),
            ",".join(f"0x{c:x}" for c in ctrl_after),
            KPV_SLOT_WORDS * len(slots),
            KPV_SLOT_WORDS * len(slots),
        )

    async def _normal_irq_control(self) -> None:
        a0, a1 = self.plan.crc_operands
        ops = [
            kp.wr(IRQ_STATUS_A, IRQ_DEFINED),
            kp.arm([kp.IRQ_LINE_KMCSR], kp.ACT_CLEAR),
            kp.wr(IRQ_ENABLE_A, EN_OTP_CHANGE),
            kp.wr(IRQ_SET_A, SET_OTP_CHANGE),
            # Wait, bounded, for the handler count of the KMCSR line to leave 0.
            kp.poll(kp.sram_addr(kp.W_CNT3), 0xFFFF_FFFF, 0, _CNT_POLL_LOADS, ne=True),
            kp.cnt(kp.IRQ_LINE_KMCSR),
            kp.rd(IRQ_STATUS_A),
            kp.disarm(),
            kp.wr(IRQ_ENABLE_A, 0),
            kp.exec_(kp.EX_CRC32C_WORD, a0, a1),
            kp.exec_(kp.EX_CRC32C_BYTE, a0, a1),
            kp.exec_(kp.EX_CRC8_ROHC, a0, a1),
        ]
        res = await self.poke.run(ops)
        cnt_poll_loads = res[4].data[1]
        entries = res[5].value
        status = self._field(res[6].value, IRQ_DEFINED, "IRQ_STATUS after the handler", self.logger)
        crc = [r.value for r in res[9:12]]
        high, rom0, rom1 = await self._quiet_window()
        self.logger.info(
            "LOG crc_results word=0x%08x byte=0x%08x rohc=0x%08x (graded by the open CRC test)",
            *crc,
        )
        assert entries == 1, (
            f"CHK-TRAP-CTRL FAIL: {entries} handler entries for one IRQ_SET of OTP_CHANGE with "
            "the clearing handler, expected 1"
        )
        assert status & IRQ_OTP_CHANGE == 0, (
            f"CHK-TRAP-CTRL FAIL: IRQ_STATUS=0x{status:03x} ({irq_text(status)}) after the "
            "handler wrote OTP_CHANGE back; the status did not clear"
        )
        assert high == 0, (
            f"CHK-TRAP-CTRL FAIL: PIC bit 30 high on {high} of {WINDOW_CLKS} clocks after a "
            "normal interrupt and three legal CRC encodings"
        )
        assert rom1 > rom0, (
            f"CHK-TRAP-CTRL FAIL: km_rom_req_count_o did not move ({rom0} -> {rom1}) while the "
            "image waits for a list; the KM CPU stopped"
        )
        self.logger.info(
            "CHK-TRAP-CTRL PASS: control=1 irq_entries=1 cnt_poll_loads=%d legal_crc=3 err_o=0 "
            "rom_req_delta=%d",
            cnt_poll_loads,
            rom1 - rom0,
        )

    async def _trap_opcode(self) -> None:
        """A non-zero word of a major opcode outside RV32EMC and custom0 traps the KM CPU.

        EXEC runs its entry with every CPU interrupt masked (``km_rom_poke.S``, op
        EXEC), so the illegal instruction takes the PicoRV32 trap state: the CPU
        halts and ``unrecoverable_err_o`` asserts. Golden:
        ``hw/ip/key_manager/doc/architecture.adoc:782-786`` (illegal instruction
        with its interrupt masked), ``:533-534`` and ``:745-747`` (the trap halts
        the CPU and asserts ``unrecoverable_err_o``), ``:1064-1067`` (custom0
        encodings other than the CRC ones take illegal-instruction handling), and
        ``hw/ip/key_manager/doc/assets/km-architecture.svg:97`` (RV32EMC).
        """
        name = self.plan.trap_opcode
        entry = kp.EX_MAJOR_OPCODE[name]
        word = kp.rom_word(kp.exec_entry_addr(entry))
        self.logger.info("INFO-TRAP-OPC opcode=%s word=0x%08x", name, word)
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        err0 = self._err()
        port0 = self._port()
        assert err0 == 0 and port0 == 0, (
            f"CTRL-MISSING TRAP-OPC-QUIET: opcode={name}: PIC bit 30={err0} port={port0} "
            "before the post; the trap window has no 0 to rise from"
        )
        self.logger.info("CTRL-TRAP-OPC-QUIET seen: opcode=%s err_o=0 port=0", name)
        await RisingEdge(cocotb.top.clk_i)
        pmark = self.portw.mark()
        handle = await self.poke.post([kp.exec_(entry, self.plan.mis_scratch, 0)])
        rise = None
        done = 0
        for k in range(WINDOW_CLKS):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            done |= int(self.poke.state() == (kp.ST_DONE, handle.tag))
            if self._err():
                rise = k
                break
        assert rise is not None, (
            f"CHK-TRAP-OPC FAIL: opcode={name} word=0x{word:08x}: PIC bit 30 did not rise "
            f"within {WINDOW_CLKS} clocks of the post"
        )
        high, rom0, rom1 = await self._hold_window()
        done |= int(self.poke.state() == (kp.ST_DONE, handle.tag))
        span = self.portw.since(pmark)
        assert (
            high == WINDOW_CLKS
            and rom0 == rom1
            and done == 0
            and span.mismatch == 0
            and span.port_rises == 1
            and span.port_high >= WINDOW_CLKS
        ), (
            f"CHK-TRAP-OPC FAIL: opcode={name} word=0x{word:08x}: rise_clk={rise} "
            f"high={high}/{WINDOW_CLKS} rom_req={rom0}->{rom1} list_done={done} {span.text()}; "
            f"expected PIC bit 30 to stay 1 for {WINDOW_CLKS} clocks after the rise, "
            "km_rom_req_count_o to stop, the port equal to the bit with one rise, "
            "and the op list not done"
        )
        self.logger.info(
            "CHK-TRAP-OPC PASS: opcode=%s word=0x%08x err_o=1 rise_clk=%d held=%d rom_req=%d "
            "list_done=0 %s",
            name,
            word,
            rise,
            high,
            rom1,
            span.text(),
        )
        await self._reset("warm")

    # --- whitelist cases --------------------------------------------------------------
    async def _copy_snippet(self, base: int, words: list[int], what: str) -> None:
        res = await self.poke.run([kp.wrblk(base, words), kp.rdblk(base, len(words))])
        self._require_clean(res[:1], f"{what} copy")
        back = list(res[1].data)
        assert back == words, (
            f"{what}: snippet read back {[hex(x) for x in back]}, wrote {[hex(x) for x in words]}; "
            "the copy failed, so the fetch case cannot be graded"
        )

    def _sentinel_ops(self, sentinel: int) -> list[kp.PokeOp]:
        return [
            kp.fill(kp.sram_addr(W_P), sentinel, SENTINEL_WORDS),
            kp.reseth(sentinel),
            kp.rd(kp.sram_addr(W_P)),
            kp.rd(kp.sram_addr(W_S_MARK)),
            kp.rd(kp.ADDR_HWORD),
            kp.rd(kp.ADDR_SPIN),
        ]

    @staticmethod
    def _sentinel_ok(res: list[kp.PokeResult], first: int, sentinel: int) -> bool:
        return all(res[first + 2 + i].value == sentinel for i in range(4))

    async def _wait_word(self, index: int, sentinel: int, what: str) -> int:
        """Bounded wait until result word ``index`` no longer holds ``sentinel``."""
        for _ in range(0, MARKER_BOUND, 16):
            if self.poke.word(index, allow_unknown=True) != sentinel:
                return self.poke.word(index)
            await ClockCycles(cocotb.top.clk_i, 16)
        raise AssertionError(
            f"{what}: result word {index} still holds the sentinel after {MARKER_BOUND} clocks"
        )

    async def _plain_reset(self) -> None:
        """A warm reset between two case boots, with the window closed; not graded."""
        await self._reset("warm")

    async def _refused_case(
        self,
        case: str,
        target: int,
        *,
        enable: int,
        region: str,
        locked: int,
        lock_bit: int | None = None,
    ) -> None:
        await self._instance(
            self._refused_graded(
                case, target, enable=enable, region=region, locked=locked, lock_bit=lock_bit
            )
        )
        await self._plain_reset()

    async def _refused_graded(
        self,
        case: str,
        target: int,
        *,
        enable: int,
        region: str,
        locked: int,
        lock_bit: int | None,
    ) -> None:
        """Arm the exec_violation handler, write the enable, jump to ``target``.

        SRAM_EXEC_MODE and SRAM_LOCK are read back before the jump: an enable
        that differs from ``enable``, or an SRAM_LOCK bit ``lock_bit`` that did
        not land, fails here.
        """
        sentinel = self.plan.sentinel()
        self.logger.info("DRAW %s sentinel=0x%08x", case, sentinel)
        ops = [kp.wr(IRQ_STATUS_A, IRQ_DEFINED), *self._sentinel_ops(sentinel)]
        if enable:
            ops.append(kp.wr(SRAM_EXEC_MODE_A, EXEC_ENABLE))
        n = len(ops)
        ops += [
            kp.rd(SRAM_EXEC_MODE_A),
            kp.rd(SRAM_LOCK_A),
            kp.wr(IRQ_ENABLE_A, EN_EXEC_VIOL),
            kp.arm([kp.IRQ_LINE_KMCSR], kp.ACT_SPIN),
            kp.jump(target),
        ]
        handle, jw = await self._post_jump(ops)
        res = self.poke.results(handle, partial=True)
        pre_ok = self._sentinel_ok(res, 1, sentinel)
        mode_rd = self._field(res[n].value, EXEC_ENABLE, f"{case} SRAM_EXEC_MODE", self.logger)
        lock_rd = res[n + 1].value
        self.logger.info(
            "LOG %s SRAM_EXEC_MODE=0x%08x SRAM_LOCK=0x%08x before the jump",
            case,
            res[n].value,
            lock_rd,
        )
        assert mode_rd == (EXEC_ENABLE if enable else 0), (
            f"CHK-EXEC FAIL: {case}: SRAM_EXEC_MODE reads 0x{res[n].value:08x} before the "
            f"jump, expected ENABLE = {enable}"
        )
        if lock_bit is not None:
            assert (lock_rd >> lock_bit) & 1 == 1, (
                f"CHK-EXEC FAIL: {case}: SRAM_LOCK reads 0x{lock_rd:08x} before the jump, "
                f"expected lock bit {lock_bit} = 1"
            )
        hword = self.poke.word(kp.W_HWORD)
        s_mark = self.poke.word(W_S_MARK)
        exec_rise = self._rise(jw, IRQ_EXEC_VIOL)
        acc_rise = self._rise(jw, IRQ_ROM_ACC_VIOL)
        self.logger.info(
            "LOG %s handler_word=0x%08x (%s) snippet_marker=0x%08x err_o_rise=%s",
            case,
            hword,
            "sentinel" if hword == sentinel else irq_text(hword),
            s_mark,
            jw.err_rise,
        )
        assert pre_ok, f"CHK-EXEC FAIL: {case}: a result word did not hold the sentinel"
        assert jw.irq_at_jump & IRQ_EXEC_VIOL == 0, (
            f"CHK-EXEC FAIL: {case}: EXEC_VIOLATION already 1 at the jump "
            f"(IRQ_STATUS=0x{jw.irq_at_jump:03x})"
        )
        assert exec_rise is not None, (
            f"CHK-EXEC FAIL: {case} mode={enable} target=0x{target:08x}: EXEC_VIOLATION did not "
            f"rise within {WINDOW_CLKS} clocks of the jump (IRQ_STATUS OR "
            f"0x{jw.irq_or:03x} {irq_text(jw.irq_or)})"
        )
        assert jw.irq_or & IRQ_ROM_ACC_VIOL == 0, (
            f"CHK-EXEC FAIL: {case}: ROM_ACCESS_VIOLATION set in the window (rise at clock "
            f"{acc_rise}) for a fetch outside the whitelist"
        )
        self.exec_hits += 1
        self.logger.info(
            "CHK-EXEC PASS: case=%s mode=%d mode_rd=%d region=%s locked=%d sram_lock=0x%08x "
            "exec_viol_at_jump=0 exec_viol=1 rom_acc_viol=0 handler_word_logged=0x%08x "
            "rise_clk=%d",
            case,
            enable,
            int(mode_rd == EXEC_ENABLE),
            region,
            locked,
            lock_rd,
            hword,
            exec_rise,
        )
        await self._release(1 << KCP_EXEC)

    async def _case_c0(self) -> None:
        await self._instance(self._c0_graded())
        await self._plain_reset()

    async def _c0_rom_hi(self) -> None:
        """CHK-EXEC-ROM-HI: ROM mode executes the ROM upper half (KA:673, ROM 0x0000-0x3FFF)."""
        sentinel = _sentinel(SepSeededRng(self.plan.seed ^ _ROM_HI_SALT))
        self.logger.info("DRAW C0 rom_hi sentinel=0x%08x", sentinel)
        ops = [
            kp.wr(IRQ_STATUS_A, IRQ_DEFINED),
            *self._sentinel_ops(sentinel),
            kp.disarm(),
            kp.jump(kp.ENTRY_ROM_HI, MARK_ROM_HI, kp.sram_addr(W_S_MARK)),
        ]
        await ReadOnly()
        rom0 = self._rom_count()
        await RisingEdge(cocotb.top.clk_i)
        handle, jw = await self._post_jump(ops)
        await self.poke.wait(handle)
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        rom1 = self._rom_count()
        res = self.poke.results(handle)
        mark_word = W_S_MARK
        mark = self.poke.word(mark_word)
        await RisingEdge(cocotb.top.clk_i)
        jr = res[-1]
        viol = IRQ_EXEC_VIOL | IRQ_ROM_ACC_VIOL
        self.logger.info(
            "INFO-EXEC-ROM-HI-REQ rom_req_delta=%d (km_rom_req_count_o from before the post to "
            "the list end; no golden, logged only)",
            rom1 - rom0,
        )
        assert self._sentinel_ok(res, 1, sentinel), (
            "CHK-EXEC-ROM-HI FAIL: C0: a result word did not hold the sentinel before the jump"
        )
        assert mark == MARK_ROM_HI, (
            f"CHK-EXEC-ROM-HI FAIL: C0: SRAM word {mark_word} reads 0x{mark:08x} after the jump "
            f"to ROM 0x{kp.ENTRY_ROM_HI:04x}, the stub stores 0x{MARK_ROM_HI:08x}"
        )
        assert jr.value == MARK_ROM_HI and not jr.slv and not jr.dec, (
            f"CHK-EXEC-ROM-HI FAIL: C0: jump result 0x{jr.value:08x} slv={jr.slv} dec={jr.dec}, "
            f"expected 0x{MARK_ROM_HI:08x} with no slv or dec"
        )
        assert (jw.irq_at_jump | jw.irq_or) & viol == 0, (
            f"CHK-EXEC-ROM-HI FAIL: C0: KM-CSR showed {irq_text((jw.irq_at_jump | jw.irq_or) & viol)}"
            f" at or after the jump to ROM 0x{kp.ENTRY_ROM_HI:04x}"
        )
        assert jw.err_at_jump == 0 and jw.err_rise is None, (
            f"CHK-EXEC-ROM-HI FAIL: C0: PIC bit 30 at the jump={jw.err_at_jump} rise at clock "
            f"{jw.err_rise} after the jump to ROM 0x{kp.ENTRY_ROM_HI:04x}"
        )
        self.logger.info(
            "CHK-EXEC-ROM-HI PASS: case=C0 target=0x%04x pre=sentinel marker=0x%08x "
            "jump_result=0x%08x slv=0 dec=0 exec_viol=0 rom_acc_viol=0 err_o=0",
            kp.ENTRY_ROM_HI,
            mark,
            jr.value,
        )

    async def _c0_graded(self) -> None:
        await self._c0_rom_hi()
        p = self.plan
        sentinel = p.sentinel()
        self.logger.info("DRAW C0 sentinel=0x%08x", sentinel)
        ops = [
            kp.wr(IRQ_STATUS_A, IRQ_DEFINED),
            *self._sentinel_ops(sentinel),
            kp.rd(p.rom_addr),
            kp.rd(IRQ_STATUS_A),
            kp.wr(p.rom_addr, p.rom_store),
            kp.rd(IRQ_STATUS_A),
            kp.wr(IRQ_STATUS_A, IRQ_DEFINED),
            kp.disarm(),
            kp.jump(kp.ENTRY_SPIN),
        ]
        handle, jw = await self._post_jump(ops)
        res = self.poke.results(handle, partial=True)
        n = 7
        rom_rd = res[n].value
        irq_rd = self._field(res[n + 1].value, IRQ_DEFINED, "C0 IRQ_STATUS", self.logger)
        st = res[n + 2]
        irq_wr = self._field(res[n + 3].value, IRQ_DEFINED, "C0 IRQ_STATUS", self.logger)
        spin = await self._wait_word(kp.W_SPIN, sentinel, "C0 ROM spin loop")
        self.logger.info(
            "LOG C0 ROM store before the lockout: slv=%d dec=%d rom_write_err=%d control=1",
            st.slv,
            st.dec,
            int(bool(irq_wr & IRQ_ROM_WRITE_ERR)),
        )
        spin_f = self._field(spin, IRQ_DEFINED, "C0 spin IRQ_STATUS", self.logger)
        assert self._sentinel_ok(res, 1, sentinel), "CHK-EXEC-OK FAIL: C0: sentinel not in place"
        assert rom_rd == p.rom_word, (
            f"CHK-EXEC-OK FAIL: C0: ROM read at 0x{p.rom_addr:05x} returned 0x{rom_rd:08x}, the "
            f"image word is 0x{p.rom_word:08x}"
        )
        assert irq_rd & IRQ_ROM_ACC_VIOL == 0, (
            f"CHK-EXEC-OK FAIL: C0: ROM_ACCESS_VIOLATION after a ROM read with enable 0 "
            f"(IRQ_STATUS=0x{irq_rd:03x})"
        )
        assert spin_f & (IRQ_EXEC_VIOL | IRQ_ROM_ACC_VIOL) == 0, (
            f"CHK-EXEC-OK FAIL: C0: the ROM spin loop stored IRQ_STATUS=0x{spin_f:03x} "
            f"({irq_text(spin_f)})"
        )
        assert jw.irq_or & (IRQ_EXEC_VIOL | IRQ_ROM_ACC_VIOL) == 0, (
            f"CHK-EXEC-OK FAIL: C0: KM-CSR showed {irq_text(jw.irq_or)} after the jump into ROM"
        )
        self.logger.info(
            "CHK-EXEC-OK PASS: case=C0 mode=0 region=rom locked=0 pre=sentinel marker=1 viol=0 "
            "rom_rd_ok=1 spin_irq=0x%03x",
            spin_f,
        )
        await self._release(1 << KCP_EXEC_OK)

    async def _case_c2(self, leg: str) -> None:
        """C2 in its own boot, then the ``leg`` reset of CHK-EXEC-RST, in one window."""
        p = self.plan
        r = p.c2_region
        base = region_base(r)
        sentinel = p.sentinel()
        self.logger.info("DRAW C2 leg=%s sentinel=0x%08x", leg, sentinel)
        words = snippet_p(base, p.rom_addr, p.rom_store)
        await self._copy_snippet(base, words, "C2 snippet P")
        await self._instance(self._c2_graded(leg, sentinel))

    async def _c2_graded(self, leg: str, sentinel: int) -> None:
        p = self.plan
        r = p.c2_region
        base = region_base(r)
        ops = [
            kp.wr(SRAM_LOCK_A, 1 << r),
            kp.wr(IRQ_STATUS_A, IRQ_DEFINED),
            kp.wr(SRAM_EXEC_MODE_A, EXEC_ENABLE),
            kp.rd(p.rom_addr),
            kp.rd(IRQ_STATUS_A),
            kp.wr(SRAM_EXEC_MODE_A, 0),
            kp.rd(SRAM_EXEC_MODE_A),
            kp.wr(p.rom_addr, p.rom_store),
            kp.rd(IRQ_STATUS_A),
            kp.stb(SRAM_EXEC_MODE_A + 1, 0x01, 1),
            kp.rd(SRAM_EXEC_MODE_A),
            kp.wr(IRQ_STATUS_A, IRQ_DEFINED),
            *self._sentinel_ops(sentinel),
            kp.rd(kp.sram_addr(W_P + 6)),
            kp.disarm(),
            kp.jump(base),
        ]
        handle, jw = await self._post_jump(ops)
        res = self.poke.results(handle, partial=True)
        rom_pre = res[3].value
        irq_pre = self._field(res[4].value, IRQ_DEFINED, "C2 IRQ_STATUS", self.logger)
        en_pre = self._field(res[6].value, EXEC_ENABLE, "C2 SRAM_EXEC_MODE", self.logger)
        st_pre = res[7]
        irq_st = self._field(res[8].value, IRQ_DEFINED, "C2 IRQ_STATUS", self.logger)
        lane_st = res[9]
        en_lane = self._field(res[10].value, EXEC_ENABLE, "C2 SRAM_EXEC_MODE", self.logger)
        pre_ok = self._sentinel_ok(res, 12, sentinel) and res[18].value == sentinel
        self.logger.info(
            "LOG C2 before the lockout: enable_after_w0=%d store slv=%d dec=%d rom_write_err=%d "
            "control=1",
            en_pre,
            st_pre.slv,
            st_pre.dec,
            int(bool(irq_st & IRQ_ROM_WRITE_ERR)),
        )
        end = await self._wait_word(W_P + 6, sentinel, "C2 snippet P end marker")
        pw = [self.poke.word(W_P + i) for i in range(7)]
        irq_entry = self._field(pw[1], IRQ_DEFINED, "P IRQ_STATUS at entry", self.logger)
        irq_rd = self._field(pw[3], IRQ_DEFINED, "P IRQ_STATUS after the ROM read", self.logger)
        irq_wr = self._field(pw[4], IRQ_DEFINED, "P IRQ_STATUS after the ROM store", self.logger)
        en_post = self._field(pw[5], EXEC_ENABLE, "P SRAM_EXEC_MODE", self.logger)

        # CHK-EXEC-W1S-LANE: lanes merged, whole word written and SLVERR with no
        # change all keep a set woset bit: a write of 0 to it has no effect.
        assert en_pre and lane_st.flags_known and lane_st.dec == 0 and en_lane, (
            f"CHK-EXEC-W1S-LANE FAIL: C2: SRAM_EXEC_MODE.enable before={en_pre} "
            f"after={en_lane} after a lane-1 store of 0x01 (dec={lane_st.dec})"
        )
        self.logger.info(
            "CHK-EXEC-W1S-LANE PASS: case=C2 leg=%s before=%d after=%d lane_mask=0x%x "
            "st_slv=%d st_dec=%d",
            leg,
            en_pre,
            en_lane,
            # WSTRB of the store: one bit per byte lane of stb_lane_mask.
            sum(1 << b for b in range(4) if (kp.stb_lane_mask(1, 1) >> (8 * b)) & 0xFF),
            lane_st.slv,
            lane_st.dec,
        )

        # CHK-EXEC-OK: ROM before the lockout, then the locked region r.
        assert pre_ok, "CHK-EXEC-OK FAIL: C2: a P result word did not hold the sentinel"
        assert rom_pre == p.rom_word and irq_pre & IRQ_ROM_ACC_VIOL == 0, (
            f"CHK-EXEC-OK FAIL: C2: ROM read with enable 1 before the lockout returned "
            f"0x{rom_pre:08x} (image 0x{p.rom_word:08x}), IRQ_STATUS=0x{irq_pre:03x}"
        )
        assert jw.irq_at_jump & (IRQ_EXEC_VIOL | IRQ_ROM_ACC_VIOL) == 0, (
            f"CHK-EXEC-OK FAIL: C2: KM-CSR IRQ_STATUS=0x{jw.irq_at_jump:03x} at the jump; a "
            "ROM fetch with enable 1 before the lockout raised a violation"
        )
        assert pw[0] == MARK_P_START and end == MARK_P_END, (
            f"CHK-EXEC-OK FAIL: C2 region={r}: P markers 0x{pw[0]:08x}/0x{end:08x}, expected "
            f"0x{MARK_P_START:08x}/0x{MARK_P_END:08x}; the locked-region fetch did not run"
        )
        assert irq_entry & (IRQ_EXEC_VIOL | IRQ_ROM_ACC_VIOL) == 0, (
            f"CHK-EXEC-OK FAIL: C2 region={r}: IRQ_STATUS at P entry 0x{irq_entry:03x} "
            f"({irq_text(irq_entry)})"
        )
        assert jw.irq_or & IRQ_EXEC_VIOL == 0, (
            f"CHK-EXEC-OK FAIL: C2 region={r}: EXEC_VIOLATION rose in the window (clock "
            f"{self._rise(jw, IRQ_EXEC_VIOL)})"
        )
        self.logger.info(
            "CHK-EXEC-OK PASS: case=C2 mode=1 region=%d locked=1 pre=sentinel marker=1 viol=0 "
            "rom_rd_ok=1 leg=%s",
            r,
            leg,
        )
        await self._release(1 << KCP_EXEC_OK)

        # CHK-LOCKOUT: P's accesses after the first locked-SRAM fetch.
        rom_post = pw[2]
        slv = int(bool(irq_wr & IRQ_AXI_SLVERR))
        dec = int(bool(irq_wr & IRQ_AXI_DECERR))
        assert rom_post == 0, (
            f"CHK-LOCKOUT FAIL: C2: ROM read after the lockout returned 0x{rom_post:08x}, "
            "expected 0"
        )
        assert irq_rd & IRQ_ROM_ACC_VIOL, (
            f"CHK-LOCKOUT FAIL: C2: IRQ_STATUS=0x{irq_rd:03x} ({irq_text(irq_rd)}) after a ROM "
            "read after the lockout; ROM_ACCESS_VIOLATION is clear"
        )
        # P clears IRQ_STATUS before the ROM read, so ROM_WRITE_ERR in P word 3
        # is a bit carried from an earlier store.
        assert not irq_rd & IRQ_ROM_WRITE_ERR, (
            f"CHK-LOCKOUT FAIL: C2: IRQ_STATUS=0x{irq_rd:03x} ({irq_text(irq_rd)}) after the "
            "ROM read and before the ROM store; ROM_WRITE_ERR is already set"
        )
        assert irq_wr & IRQ_ROM_WRITE_ERR and not irq_wr & IRQ_ROM_ACC_VIOL, (
            f"CHK-LOCKOUT FAIL: C2: IRQ_STATUS=0x{irq_wr:03x} ({irq_text(irq_wr)}) after a ROM "
            "store after the lockout; expected ROM_WRITE_ERR and no ROM_ACCESS_VIOLATION"
        )
        assert slv == 0 and dec == 0, (
            f"CHK-LOCKOUT FAIL: C2: ROM store after the lockout set AXI_SLVERR={slv} "
            f"AXI_DECERR={dec}"
        )
        assert en_post == EXEC_ENABLE, (
            f"CHK-LOCKOUT FAIL: C2: SRAM_EXEC_MODE.enable reads {en_post} after a write of 0 "
            "after the lockout"
        )
        self.logger.info(
            "CHK-LOCKOUT PASS: rom_rd=0 rom_acc_viol=1 rom_wr_err_pre=0 rom_wr_err=1 slv=0 "
            "dec=0 enable=1 leg=%s",
            leg,
        )
        self.c2_rom_pre = rom_pre
        self.c2_ok = True
        await self._release(1 << KCP_LOCKOUT)
        await self._exec_rst(leg)

    async def _exec_rst(self, kind: str) -> None:
        p = self.plan
        await self._reset(kind)
        res = await self.poke.run([kp.rd(SRAM_EXEC_MODE_A), kp.rd(p.rom_addr)])
        en = self._field(res[0].value, EXEC_ENABLE, "SRAM_EXEC_MODE after reset", self.logger)
        rom = res[1].value
        assert en == 0, f"CHK-EXEC-RST FAIL: reset={kind}: SRAM_EXEC_MODE.enable reads 1"
        assert rom == p.rom_word, (
            f"CHK-EXEC-RST FAIL: reset={kind}: ROM read at 0x{p.rom_addr:05x} returned "
            f"0x{rom:08x}, the image word is 0x{p.rom_word:08x}"
        )
        assert self.c2_rom_pre == p.rom_word, "CHK-EXEC-RST FAIL: the C2 control was not met"
        self.logger.info(
            "CHK-EXEC-RST PASS: reset=%s enable=0 rom_word_ok=1 control_pre=0x%08x "
            "control_post_lockout=0",
            kind,
            self.c2_rom_pre,
        )
        await self._release(1 << KCP_EXEC_RST)

    async def _case_c4(self) -> None:
        r = self.plan.c4_region
        base = region_base(r)
        sentinel = self.plan.sentinel()
        self.logger.info("DRAW C4 sentinel=0x%08x", sentinel)
        await self._copy_snippet(base, snippet_s(MARK_S), "C4 snippet")
        await self._instance(self._c4_graded(r, base, sentinel))
        await self._plain_reset()

    async def _c4_graded(self, r: int, base: int, sentinel: int) -> None:
        ops = [
            kp.wr(SRAM_LOCK_A, 1 << r),
            kp.wr(IRQ_STATUS_A, IRQ_DEFINED),
            *self._sentinel_ops(sentinel),
            kp.wr(SRAM_EXEC_MODE_A, EXEC_ENABLE),
            kp.disarm(),
            kp.jump(base),
        ]
        f_pre = self._fetch_count()
        vec = pic_vector_watch({"s31": KM_UNREC_BIT}).start()
        vmark = vec.mark()
        pmark = self.portw.mark()
        _, jw = await self._post_jump(ops)
        high, f_start, f_settle, f_end = await self._fetch_hold_window()
        span = self.portw.since(pmark)
        acc = self._rise(jw, IRQ_ROM_ACC_VIOL)
        self.logger.info(
            "LOG C4 region=%d snippet_marker=0x%08x rom_acc_viol_rise=%s err_rise=%s",
            r,
            self.poke.word(W_S_MARK),
            acc,
            jw.err_rise,
        )
        assert jw.err_at_jump == 0 and jw.err_rise is not None, (
            f"CHK-LOCKOUT-FETCH FAIL: C4 region={r}: PIC bit 30 did not rise within "
            f"{WINDOW_CLKS} clocks of the jump (at jump {jw.err_at_jump}); the ROM code ran "
            "with no trap"
        )
        assert f_start > f_pre, (
            f"CHK-LOCKOUT-FETCH FAIL: C4: km_cpu_fetch_count_o did not move from before the "
            f"jump ({f_pre}) to the window start ({f_start}); the halt check has no control"
        )
        assert high == WINDOW_CLKS and f_settle == f_end, (
            f"CHK-LOCKOUT-FETCH FAIL: C4: after the trap bit 30 high on {high} of {WINDOW_CLKS} "
            f"clocks, km_cpu_fetch_count_o {f_settle} -> {f_end}; the KM CPU kept fetching"
        )
        assert span.mismatch == 0 and span.port_rises == 1 and span.port_high >= WINDOW_CLKS, (
            f"CHK-LOCKOUT-FETCH FAIL: C4: sep_ras_o.km_uncorrectable against PIC bit 30 from the "
            f"op list to the window end: {span.text()}; expected no mismatch, one port rise and "
            f"the port high on the {WINDOW_CLKS} window clocks"
        )
        self.logger.info(
            "CHK-LOCKOUT-FETCH PASS: trap=1 halted=1 region=%d fetch_pre=%d fetch_start=%d "
            "fetch_end=%d port_eq_bit30=1 %s",
            r,
            f_pre,
            f_start,
            f_end,
            span.text(),
        )
        assert jw.irq_at_jump & IRQ_ROM_ACC_VIOL == 0 and acc is not None, (
            f"CHK-LOCKOUT-ORDER FAIL: C4: ROM_ACCESS_VIOLATION at jump "
            f"{int(bool(jw.irq_at_jump & IRQ_ROM_ACC_VIOL))}, rise {acc}; no rise to order"
        )
        assert acc < jw.err_rise, (
            f"CHK-LOCKOUT-ORDER FAIL: C4: ROM_ACCESS_VIOLATION rose at clock {acc}, PIC bit 30 "
            f"at clock {jw.err_rise}; the trap came first"
        )
        self.logger.info(
            "CHK-LOCKOUT-ORDER PASS: viol_cycle=%d trap_cycle=%d (clocks after the jump)",
            acc,
            jw.err_rise,
        )
        self._check_s31(vec, vmark, "case=C4")
        await vec.stop()
        self.acc_hits += 1
        self.err_hits += 1
        await self._release(1 << KCP_LOCK_FETCH)

    # --- scenario ------------------------------------------------------------------------
    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        self.plan = Plan.draw(seed)
        for line in self.plan.draw_lines():
            self.logger.info(line)
        self.exec_hits = 0
        self.acc_hits = 0
        self.err_hits = 0
        self.c2_rom_pre = None
        self.c2_ok = False

        await self.bring_up_no_cpu()
        self.swrst = SepSwReset(self)
        self.poke = SepKmPoke(self)
        await self._wait_sep_reset_release()
        await self.swrst.release("km")
        await self.poke.wait_boot()
        self.portw = PortWatch().start()
        run_mark = self.portw.mark()

        # Normal interrupt and legal CRC encodings: the control of the trap kinds.
        await self._graded(False)
        await self._normal_irq_control()
        self.kpv_kept: dict[str, bool] = {}
        for reset_kind in ("warm", "cold"):
            await self._plain_reset_kpv_control(reset_kind)

        for kind in self.plan.kind_order:
            await self._trap_leg(kind)

        await self._trap_opcode()

        await self._case_c0()

        for region_kind, locked, marker in (
            ("locked", 1, MARK_S),
            ("unlocked", 0, MARK_S_UNLOCKED),
        ):
            r = self.plan.c1_regions[region_kind]
            base = region_base(r)
            await self._copy_snippet(base, snippet_s(marker), f"C1 {region_kind} snippet")
            ops = [kp.wr(SRAM_LOCK_A, 1 << r)] if locked else []
            res = await self.poke.run([*ops, kp.rd(SRAM_LOCK_A)])
            lock_rd = res[-1].value
            assert (lock_rd >> r) & 1 == locked, (
                f"CHK-EXEC FAIL: C1 {region_kind} region={r}: SRAM_LOCK reads 0x{lock_rd:08x} "
                f"before the jump, expected lock bit {r} = {locked}"
            )
            self.logger.info(
                "LOG C1 %s region=%d SRAM_LOCK=0x%08x lock_bit=%d", region_kind, r, lock_rd, locked
            )
            await self._refused_case("C1", base, enable=0, region=str(r), locked=locked)

        await self._case_c2("warm")
        await self._case_c2("cold")

        r = self.plan.c2_region
        base3 = region_base(r + 1)
        await self._copy_snippet(base3, snippet_s(MARK_S), "C3 snippet")
        await self.poke.run([kp.wr(SRAM_LOCK_A, 1 << r)])
        await self._refused_case("C3", base3, enable=1, region=str(r + 1), locked=0, lock_bit=r)
        assert self.c2_ok, "CHK-REGION FAIL: the C2 boot of region r did not complete"
        self.logger.info("CHK-REGION PASS: r=%d in_r=allowed in_r1=refused", r)

        await self._case_c4()

        p = self.plan
        await self._refused_case(
            "C5", p.c5_window, enable=p.c5_enable, region=f"0x{p.c5_window:05x}", locked=0
        )
        await self._refused_case(
            "C6", VROM_BASE, enable=p.c6_enable, region=f"0x{VROM_BASE:08x}", locked=0
        )

        await ReadOnly()
        run = self.portw.since(run_mark)
        await self.portw.stop()
        assert run.mismatch == 0 and run.port_rises >= self.err_hits, (
            f"CHK-TRAP FAIL: scope=run: sep_ras_o.km_uncorrectable against PIC bit 30 over the "
            f"run: {run.text()}; expected no mismatch and at least {self.err_hits} port rises "
            "(one per trap kind and C4)"
        )
        self.logger.info(
            "CHK-TRAP PASS: scope=run port_eq_bit30=1 traps=%d %s", self.err_hits, run.text()
        )

        # Each "stays 0" check above has a hit of the same signal in this leaf:
        # EXEC_VIOLATION (CHK-EXEC-OK) rose in C1, C3, C5, C6; ROM_ACCESS_VIOLATION
        # (CHK-EXEC) rose in C2 and C4; PIC bit 30 (quiet windows) rose on every trap.
        assert self.exec_hits >= 1 and self.acc_hits >= 1 and self.err_hits >= 1, (
            f"CHK-NONVAC FAIL: exec_viol_hits={self.exec_hits} rom_acc_viol_hits="
            f"{self.acc_hits} err_o_hits={self.err_hits}"
        )
        self.logger.info(
            "CHK-NONVAC PASS: exec_viol_hits=%d rom_acc_viol_hits=%d err_o_hits=%d",
            self.exec_hits,
            self.acc_hits,
            self.err_hits,
        )

        if not (self.swrst.value >> SW_RESET_N_BIT["km"]) & 1:
            await self.swrst.release("km")
        final = await self.swrst.read_back()
        assert (final >> SW_RESET_N_BIT["km"]) & 1, f"SW_RESET_N=0x{final:08x} at the end"
        self.result_pass(TEST_NAME, seed, len(self.required_evidence))
