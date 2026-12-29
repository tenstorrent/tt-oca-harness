# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""KM SRAM scrambler: key and address dependence, the one-to-one row map, the lock, resets, key 0 and all-ones.

no_cpu / lsu_stub_all_live / +skip_fuse_sense / +km_rom_hex=km_rom_scr.param.parhex.
Seeded (``SepSeededRng`` in ``env/sep_km_img_param.py``): every draw is logged as
``DRAW``.

The KM CPU runs IMG-SCR (``tests/km_fw/km_rom_scr.S``). The prestage step stages a
copy of the committed image with the parameter block of the leaf seed at KM ROM
word 0xF00 (``HK-IMG-PARAM``), and the image load preloads it at t=0. The leaf
rebuilds the same staged text from the seed and requires the file to match, so
the golden and the image come from one function of the seed. The image reports
every value through the KM mailbox; the host reads each message through the SEP
side of the mailbox (``HOST-MBX``), and every golden is a plan value, a register
value of ``km_csr.adoc`` or an inequality of the scrambler description. There is
no cipher model.

Specification: ``hw/ip/scrambler/doc/architecture.adoc`` ("Data Scrambling
Algorithm", "Address Tweaking", "Address Scrambling", "Integration in the Key
Manager"); ``hw/ip/key_manager/doc/architecture.adoc`` ("Key Manager Control
and Status Registers (KMCSR)", "ROM Warm-Persistent SRAM Region", "Mailbox
Transport"); ``hw/ip/key_manager/doc/firmware.adoc`` ("Memory Scrambler
Provisioning": the SRAM scrambler key and enable/lock state survive warm reset);
``hw/ip/key_manager/regs/gen/adoc/km_csr.adoc`` ("SCRAMBLER_KEY",
"SCRAMBLER_CTRL").

Checks:
  CHK-SSCR-KEY      the kept write of P at a1 under kB carries other data than the
                    kept write of P at a1 under kA; SCRAMBLER_KEY holds kB at the
                    reads under kB and kA again at the second kA reads (``KM-CSR``);
                    the 8 words read under kA after the key returns to kA equal the
                    plaintexts
  CHK-SSCR-STORED   the two kept writes of P at a1 and a2 under kA carry different data
  CHK-SSCR-ALIAS    64 distinct words at 64 distinct addresses read back under kA
  CHK-SSCR-LOCK     after the lock with the enable at 1: SCRAMBLER_KEY reads 0, a key
                    write, an enable write and a write of 0 to the lock are ignored,
                    SCRAMBLER_CTRL reads 0x3 and the 16 reads equal the plaintexts
  CHK-SSCR-RST      a warm reset keeps 0x3 and the 8 words; a cold reset reads 0x0
                    and a kB write reads back
  CHK-SSCR-LOCK0    the lock written with the enable at 0 makes the next two
                    stores scrambled writes: both count, and one word stored at
                    two addresses reaches the SRAM port as two different words
  CHK-SSCR-ROWS     the 64 stores are 64 accepted SRAM writes that change at most
                    64 rows of the array
  CHK-SSCR-EN0      after the cold reset, with ``SCRAMBLER_CTRL.enable`` at its
                    reset value 0, the 8 drawn non-zero words are stored at the 8
                    addresses: the array word at the same word index holds each
                    word in its data bits (``KM-SRAM`` tap, peeked once the read
                    message is in the FIFO), each of the 8 reads returns it, and
                    ``KM-COUNT`` shows exactly the 8 accepted SRAM writes: "Enable
                    SRAM scrambling. When 0, data
                    passes through unmodified."
                    (``hw/ip/key_manager/regs/km_csr.rdl:581``); "When
                    ``scrambler_en_i`` is deasserted, addresses and data pass
                    through unmodified."
                    (``hw/ip/scrambler/doc/architecture.adoc:251``)
  CHK-SSCR-WEAK     after a further cold reset, with SCRAMBLER_CTRL = 0x1: under
                    SCRAMBLER_KEY 0x00000000 each of the 8 reads at addrs8
                    returns the epoch word stored there under the same key
                    (``data_ep[0..7]``), and under 0xFFFFFFFF each returns
                    ``data_ep[8..15]``; 16 of 16. The store and the read use
                    the same key, so this grades the round trip under these
                    keys, not the stored form. SCRAMBLER_KEY is a 32-bit
                    ``sw = rw`` field with no reserved value
                    (``hw/ip/key_manager/regs/km_csr.rdl:557-567``), so both
                    keys are legal (``hw/ip/scrambler/doc/architecture.adoc:132``)
  CHK-SSCR-RT-KB    the same round trip under kB: each of the 8 reads returns
                    ``data_ep[16..23]``; 8 of 8
  CHK-SSCR-SUBWORD  with SCRAMBLER_CTRL at 0x3 (enable 1, lock 1), a byte store
                    of 0x03 to byte 1, a halfword store of 0 to bytes 2-3 and
                    a byte store of 0 to byte 0 each leave SCRAMBLER_CTRL at
                    0x3: ENABLE "Locked when
                    LOCK=1", LOCK "cannot be modified until reset"
                    (``hw/ip/key_manager/regs/km_csr.rdl:581,590``), RSVD
                    ``sw = r``. The KM CPU drives the stored byte or halfword on
                    every lane, so lane 0 carries 0x03 and then 0 with its
                    strobe off; every outcome AXI allows for a sub-word store
                    (IHI 0022 Issue H.c, B1.1, "Write strobes") leaves 0x3.
                    Three faults fail this check: RSVD that takes the strobed
                    byte 1 (0x03 in bits [9:8]), a halfword store written as a
                    whole word with the lock ignored, and a lock that does not
                    hold for a partial write of byte 0 (0 in ENABLE and LOCK
                    for the last two). Lane 0 of the byte-1 store carries the
                    held value, so a write of that lane changes nothing.
                    ``+sep_neg_sscr_subword`` posts phase 1 with
                    PHASE_NEG_LOCK: the image writes LOCK as 0 and does the
                    halfword store first, so SCRAMBLER_CTRL reads 0x1 (strobes
                    used, or an error) or 0x0 (whole word written) after it,
                    never 0x3, and this check fails

Anchors: the scrambled-write monitor at the SRAM macro port and the array word at
its kept rows (``KM-SRAM-MON``), the count of accepted SRAM writes
(``KM-COUNT``), the read-only array tap in stored form (``KM-SRAM``), the
frames of the KM mailbox read through ``HOST-MBX`` with an OKAY response, the
SCRAMBLER_KEY value and its write count (``KM-CSR``), the completed KM CPU
stores to the SCRAMBLER_CTRL and SCRAMBLER_KEY addresses (``KM-FETCH``), and the
address, strobes and W data of each of these stores in the write capture of the
KM AXI adapter (``km_axi_wr_addr_o``, ``km_axi_wr_strb_o``, ``km_axi_wr_data_o``).

Controls (a missing one fails the leaf): the first kA reads, the array word at
each kept row, SCRAMBLER_KEY read before the lock, SCRAMBLER_CTRL 0x0 after the
enable is cleared before the lock, the kB write before the lock that changes the
stored word and the key write after the lock that reaches SCRAMBLER_KEY
(``key_wr_reached``) as one store that carries kB (``CTRL-SSCR-LOCK-KEYWR``), each
of the two SCRAMBLER_CTRL writes after the lock (enable 0, then lock 0) seen as
exactly one completed KM CPU store to the SCRAMBLER_CTRL address on ``KM-FETCH``
between the message before it and the message after it, with W data 0x2 (enable
0, lock 1) and then 0x1 (enable 1, lock 0) (``CTRL-SSCR-LOCKED-CTRL-WR``),
SCRAMBLER_CTRL 0x3 before the three sub-word stores and exactly those three
stores on ``KM-FETCH`` with the strobes of byte 1, of bytes 2-3 and of byte 0
and the W data 0x03, 0 and 0 on the strobed lanes, bits [1:0] of the halfword
store not 0x3 (``CTRL-SSCR-SUBWORD-PRE``), the lock write of the enable-0 leg
seen as exactly one SCRAMBLER_CTRL store with W data 0x2
(``CTRL-SSCR-LOCK0-WR``), the SCRAMBLER_KEY write count at each kept slot (slots 0
and 1 under one key, slot 2 one key write later, slot 3 two), the store before
the lock that does not count, the tap word at the kept rows, the empty mailbox
before the warm reset, SCRAMBLER_CTRL with the enable at 0 before the enable-0
stores, and the 64 stores of the 64-store run each seen as one rise of the
scrambled-write count, with SCRAMBLER_KEY (``KM-CSR``) reading kA at the ready
and at the done message (``CTRL-SSCR-SBOX-STORES``). For each key epoch of
the last boot (``CTRL-SSCR-EPOCH``), with kA in SCRAMBLER_KEY at the ready
message, so the write of key 0 changes the register: the scrambled-write count (``KM-SRAM-MON``)
and the accepted SRAM write count (``KM-COUNT``) each rise by 8 between the
previous message and the epoch message, SCRAMBLER_KEY (``KM-CSR``) holds the
epoch key at the epoch message, and the message reports SCRAMBLER_CTRL = 0x1 and
the SCRAMBLER_KEY readback = the epoch key.

Coverage: once CHK-SSCR-ROWS, CHK-SSCR-ALIAS and CTRL-SSCR-SBOX-STORES pass,
each of those 64 stores samples ``sep_km_sram_sbox_in_cg`` with model-side
values: the plaintext word index and ``W ^ Rkey`` from the plan word and the
round key of the scrambler description (``ip.scr_round_key``) under kA, the key
the DUT held at the ready and done messages. The plan makes 16 of the stores take
every data-lane and address-lane value on every seed.

Logged only: the 8 reads under kB (``INFO-SSCR-KB``), whether each kept data word
differs from its plaintext (``INFO-SSCR-STORED``), and SCRAMBLER_CTRL after a lock
written with the enable at 0 (``ctrl_rd_logged``). ``INFO-SSCR-ROWS`` logs the
number of changed rows that ``CHK-SSCR-ROWS`` grades.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import NamedTuple

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge, Timer
from env import sep_km_img_param as ip
from env.sep_chk_log import SepChkLog, word_digest
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_km_sbox_in
from env.sep_km_poke import KM_SRAM_BASE, _km_addr_define
from sep_base_test import sep_base_test
from sep_reg_meta import CHeaderRegBlock, ip_c_header
from seq_lib.sep_km_mailbox_seq import (
    KM_STATUS_INBOUND_EMPTY,
    KM_STATUS_OUTBOUND_DEPTH_LSB,
    KM_STATUS_OUTBOUND_DEPTH_MASK,
    KM_STATUS_OUTBOUND_EMPTY,
    KM_STATUS_OUTBOUND_SEPARATOR,
    RESP_OKAY,
    SepKmMailbox,
)
from seq_lib.sep_sw_reset_seq import SW_RESET_N_BIT, SW_RESET_N_RESET_DEFAULT, SepSwReset

TEST = ip.T_SCR
IMAGE = "km_rom_scr"
TEMPLATE = Path(__file__).resolve().parents[1] / f"{IMAGE}.parhex"
STAGED_NAME = f"{IMAGE}.param.parhex"

WORD = 0xFFFF_FFFF
SRAM_WORDS = 8192
KEPT_SLOTS = 4

# --- generated fields (RDL) -----------------------------------------------------
_KM_CSR = CHeaderRegBlock("KM_CSR", ip_c_header("key_manager").with_name("km_csr.h"))
_KM_MBX = CHeaderRegBlock("KM_MAILBOX_KM", ip_c_header("key_manager").with_name("km_mailbox_km.h"))
_SCR = _KM_CSR.fields("SCRAMBLER_CTRL_REG")
SCR_ENABLE = _SCR["ENABLE"]["bm"]
SCR_LOCK = _SCR["LOCK"]["bm"]
SCR_CTRL_RESET = _KM_CSR.reset("SCRAMBLER_CTRL_REG")
SCR_CTRL_FIELDS = SCR_ENABLE | SCR_LOCK
CTRL_LOCKED = SCR_ENABLE | SCR_LOCK
_MBX_ST = _KM_MBX.fields("STATUS_REG")
# SCRAMBLER_CTRL and SCRAMBLER_KEY as the KM CPU addresses them (KM-FETCH store decode).
SCR_CTRL_ADDR = _km_addr_define("KEY_MANAGER_KMCSR_SCRAMBLER_CTRL_BASE_ADDR")
SCR_KEY_ADDR = _km_addr_define("KEY_MANAGER_KMCSR_SCRAMBLER_KEY_BASE_ADDR")
WORD_STRB = 0xF
# KM CPU strobes of the three sub-word stores of the image after the lock: a
# byte store to byte 1, a halfword store to bytes 2-3, then a byte store to
# byte 0.
SUBWORD_STRB = (
    0x1 << ((SCR_CTRL_ADDR + 1) & 3),
    0x3 << ((SCR_CTRL_ADDR + 2) & 3),
    0x1 << (SCR_CTRL_ADDR & 3),
)
# W data on the strobed lanes of these stores: 0x03 on byte 1, 0 on bytes 2-3,
# 0 on byte 0.
SUBWORD_LANES = (CTRL_LOCKED << 8, 0, 0)

# --- image layout (km_rom_scr.S; checked against the image signature) -----------
SIG_ADDR = 0x40
SIG_MAGIC = 0x5343_5231  # "SCR1"
LAYOUT_VERSION = 4
PHASE_MAGIC = 0x5048_0000
# Phase-word flag (km_rom_scr.S): boot 1 writes LOCK as 0 in the two
# SCRAMBLER_CTRL writes that set it, so SCRAMBLER_CTRL stays unlocked.
PHASE_NEG_LOCK = 0x8000
# Negative control: +sep_neg_sscr_subword posts phase 1 with PHASE_NEG_LOCK, so
# the sub-word stores reach an unlocked SCRAMBLER_CTRL (0x1), halfword first, and
# CHK-SSCR-SUBWORD must FAIL.
NEG_SUBWORD = "sep_neg_sscr_subword"
MSG_READY = 0x5245_4459
MSG_ONE = 0x4F4E_4531
MSG_DONE = 0x444F_4E45
ERR_PARAM = 0xEEEE_0001
ERR_PHASE = 0xEEEE_0002

_GROUP_BOUND = 400_000  # clocks for one message to reach the outbound FIFO
_POLL_CYCLES = 32  # clocks between SEP_STATUS polls
_CAPTURE_BOUND = 400_000  # clocks for the fourth scrambled write
_WARM_HOLD = 32  # clocks with the KM bit of SW_RESET_N low
# Clocks from the ready message to the done snapshot: two message waits with
# their status polls and two array snapshots.
_WATCH_BOUND = 4 * _GROUP_BOUND


def _h(v: int | None) -> str:
    return "X" if v is None else f"0x{v:08x}"


def _lanes(strb: int) -> int:
    """Data-bit mask of the byte lanes that ``strb`` selects."""
    return sum(0xFF << (8 * i) for i in range(4) if (strb >> i) & 1)


def signature_expect() -> tuple[int, ...]:
    """The signature words of IMG-SCR from the plan module and the RDL headers."""
    p = ip.ScrPlan
    return (
        SIG_MAGIC,
        LAYOUT_VERSION,
        ip.PARAM_BASE_WORD * 4,
        p.OFF_KA,
        p.OFF_KB,
        p.OFF_ADDRS8,
        p.OFF_DATA8,
        p.OFF_ORDER8,
        p.OFF_ADDRS64,
        p.OFF_DATA64,
        p.OFF_ADDRS_LOCK,
        p.OFF_DATA_LOCK,
        p.OFF_DATA_EP,
        p.PAYLOAD_WORDS,
        SCR_ENABLE,
        SCR_LOCK,
        _MBX_ST["OUTBOUND_DEPTH"]["bp"],
        _MBX_ST["OUTBOUND_DEPTH"]["bw"],
        _MBX_ST["INBOUND_EMPTY"]["bm"],
        PHASE_MAGIC,
        PHASE_NEG_LOCK,
        MSG_READY,
        MSG_ONE,
        MSG_DONE,
        ERR_PARAM,
        ERR_PHASE,
    )


def check_plan(p: ip.ScrPlan) -> None:
    """Raise if the plan breaks a rule that the checks rely on (a generator bug)."""
    faults = []
    if not p.ka or not p.kb:
        faults.append("a key is 0")
    if not all(((p.ka ^ p.kb) >> (8 * i)) & 0xFF for i in range(4)):
        faults.append("kA and kB share a byte")
    if p.data8[0] != p.data8[1] or p.addrs8[0] == p.addrs8[1]:
        faults.append("the equal-plaintext pair is not two addresses with one word")
    if p.addrs8[1] != p.addrs8[0] + 4:
        faults.append("addrs8[0..1] is not an adjacent pair")
    if (p.addrs8[2] % ip.SRAM_REGION_BYTES) != (p.addrs8[3] % ip.SRAM_REGION_BYTES) or (
        p.addrs8[2] // ip.SRAM_REGION_BYTES == p.addrs8[3] // ip.SRAM_REGION_BYTES
    ):
        faults.append("addrs8[2..3] is not one offset in two regions")
    if sorted(p.order8) != list(range(8)):
        faults.append("order8 is not a permutation")
    allw = p.addrs8 + p.addrs64 + p.addrs_lock
    if len(set(allw)) != len(allw):
        faults.append("the address sets overlap")
    if any(a % 4 or not ip.SRAM_DRAW_LO <= a <= ip.SRAM_DRAW_HI for a in allw):
        faults.append("an address is outside the draw window")
    if len(set(p.data64)) != 64 or 0 in p.data64:
        faults.append("the 64 words are not distinct and non-zero")
    if 0 in p.data8 or 0 in p.data_lock:
        faults.append("a drawn word is 0")
    if len(set(p.data_ep)) != 24 or 0 in p.data_ep:
        faults.append("the 24 epoch words are not distinct and non-zero")
    if set(p.data_ep) & set(p.data8 + p.data64 + p.data_lock):
        faults.append("an epoch word is also a word of another phase")
    if faults:
        raise AssertionError(f"{TEST}: plan rule broken: {'; '.join(faults)}")


def read_parhex(path: Path) -> dict[int, int]:
    """ROM byte address -> 32-bit word of a KM ROM ``.parhex`` image."""
    words: dict[int, int] = {}
    addr = 0
    for raw in path.read_text(encoding="ascii").splitlines():
        tok = raw.strip()
        if not tok or tok.startswith("//"):
            continue
        if tok.startswith("@"):
            addr = int(tok[1:], 16)
            continue
        words[4 * addr] = int(tok, 16) & WORD
        addr += 1
    return words


class _TransportError(AssertionError):
    pass


class _Store(NamedTuple):
    """One completed KM CPU store: its strobes and the W data of the same write."""

    strb: int
    data: int | None  # None: the write capture is unknown or shows another write


class _CsrStoreWatch:
    """Completed KM CPU stores to SCRAMBLER_CTRL and SCRAMBLER_KEY, with their W data.

    Samples every clock after ``ReadOnly``. A store is a clock with
    ``km_mem_valid_o``, ``km_mem_ready_o`` and a non-zero ``km_mem_wstrb_o``
    (KM-FETCH). The write capture of the KM AXI adapter (``km_axi_wr_addr_o``,
    ``km_axi_wr_strb_o``, ``km_axi_wr_data_o``) registers at that handshake, so
    it is read one clock later; the data is kept only when the captured word
    address and strobes are those of the store. ``ctrl`` and ``key`` hold the
    stores at ``SCR_CTRL_ADDR`` and ``SCR_KEY_ADDR`` in order. ``xz`` counts
    clocks where VALID or READY, or the strobe or address of a handshake, is
    not 0 or 1.
    """

    def __init__(self, test: sep_base_test) -> None:
        self.test = test
        self.ctrl: list[_Store] = []
        self.key: list[_Store] = []
        self.xz = 0
        self._on = False

    def start(self) -> None:
        self._on = True
        cocotb.start_soon(self._run())

    def stop(self) -> None:
        self._on = False

    def _captured(self, addr: int, strb: int) -> int | None:
        top = cocotb.top
        rd = self.test.rd
        try:
            got = (rd(top.km_axi_wr_addr_o) & ~0x3, rd(top.km_axi_wr_strb_o))
            data = rd(top.km_axi_wr_data_o)
        except AssertionError:
            return None
        return data if got == (addr, strb) else None

    async def _run(self) -> None:
        top = cocotb.top
        rd = self.test.rd
        stores = {SCR_CTRL_ADDR: self.ctrl, SCR_KEY_ADDR: self.key}
        last: tuple[int, int] | None = None
        while self._on:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if last is not None:
                stores[last[0]].append(_Store(last[1], self._captured(*last)))
                last = None
            try:
                hs = rd(top.km_mem_valid_o) & rd(top.km_mem_ready_o)
                strb = rd(top.km_mem_wstrb_o) if hs else 0
                addr = rd(top.km_mem_addr_o) & ~0x3 if strb else 0
            except AssertionError:
                self.xz += 1
                continue
            if strb and addr in stores:
                last = (addr, strb)


@pyuvm.test()
class sep_km_sram_scrambler_key_rand_test(sep_base_test):
    """SRAM scrambler key and address dependence, row map, lock and reset domains."""

    required_evidence = (
        "CHK-SSCR-KEY",
        "CHK-SSCR-STORED",
        "CHK-SSCR-ALIAS",
        "CHK-SSCR-LOCK",
        "CHK-SSCR-RST",
        "CHK-SSCR-LOCK0",
        "CHK-SSCR-ROWS",
        "CHK-SSCR-EN0",
        "CHK-SSCR-WEAK",
        "CHK-SSCR-RT-KB",
        "CHK-SSCR-SUBWORD",
    )

    # ------------------------------------------------------------------ main

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        self.chk = SepChkLog(self, TEST, seed)
        self.dut = cocotb.top
        self.plan: ip.ScrPlan = ip.plan(TEST, seed)  # type: ignore[assignment]
        check_plan(self.plan)
        self._log_draws()
        self._check_image(seed)

        # Step 1-2: bring-up, KM release, phase 1.
        await self.bring_up_no_cpu()
        self.mbox = SepKmMailbox(self)
        self.swrst = SepSwReset(self)
        await self._wait_sep_reset_n()
        await self.swrst.release("km")
        self.cap: dict | None = None
        self._cap_on = True
        capture = cocotb.start_soon(self._capture_kept())
        open_graded_window(TEST, self.logger)
        await self._post_phase(1)
        await self._boot1(capture)
        close_graded_window(self.logger)

        await self._boot2()
        await self._boot3()
        await self._boot4()
        await self._boot5()

        if not (self.swrst.value >> SW_RESET_N_BIT["km"]) & 1:
            await self.swrst.release("km")
        close_graded_window(self.logger)
        self.chk.finish()

    # ------------------------------------------------------------ set-up

    def _log_draws(self) -> None:
        p = self.plan
        lg = self.logger.info
        lg("DRAW ka_sha=%s kb_sha=%s", word_digest([p.ka]), word_digest([p.kb]))
        lg("DRAW addrs8=%s", [hex(a) for a in p.addrs8])
        lg("DRAW data8=%s", [_h(d) for d in p.data8])
        lg("DRAW order8=%s", p.order8)
        lg("DRAW addrs64=%s", [hex(a) for a in p.addrs64])
        lg("DRAW data64=%s", [_h(d) for d in p.data64])
        lg(
            "DRAW addrs_lock=%s data_lock=%s",
            [hex(a) for a in p.addrs_lock],
            [_h(d) for d in p.data_lock],
        )
        lg("DRAW data_ep=%s", [_h(d) for d in p.data_ep])

    def _check_image(self, seed: int) -> None:
        """The staged image is the template with the block of this seed (HK-IMG-PARAM)."""
        arg = cocotb.plusargs.get("km_rom_hex")
        if not isinstance(arg, str) or Path(arg).name != STAGED_NAME:
            raise AssertionError(
                f"{TEST}: +km_rom_hex={arg!r}; the leaf boots the staged {STAGED_NAME}"
            )
        staged = Path(arg) if Path(arg).is_absolute() else Path.cwd() / arg
        if not staged.is_file():
            raise AssertionError(f"{TEST}: no staged image {staged}; the prestage step did not run")
        want = ip.staged_text(TEMPLATE, TEST, seed)
        got = staged.read_text(encoding="ascii")
        if got != want:
            raise AssertionError(
                f"{TEST}: {staged} is not the template with the block of seed {seed} "
                f"(sha256 {ip.identity(got)}, expected {ip.identity(want)})"
            )
        words = read_parhex(staged)
        expect = signature_expect()
        sig = tuple(words.get(SIG_ADDR + 4 * i, 0) for i in range(len(expect)))
        if sig != expect:
            raise AssertionError(
                f"{TEST}: IMG-SCR signature {[hex(w) for w in sig]} does not match the "
                f"host layout {[hex(w) for w in expect]}; rebuild the image"
            )
        block = ip.block_words(TEST, seed)
        base = ip.PARAM_BASE_WORD * 4
        if [words.get(base + 4 * i) for i in range(len(block))] != block:
            raise AssertionError(f"{TEST}: the staged block differs from the plan block")
        tmpl = TEMPLATE.read_text(encoding="ascii")
        self.logger.info(
            "INFO-KM-IMG-PARAM item=%s seed=%d template=%s template_sha256=%s staged=%s "
            "staged_sha256=%s block_words=%d",
            TEST,
            seed,
            TEMPLATE.name,
            hashlib.sha256(tmpl.encode("ascii")).hexdigest(),
            staged,
            ip.identity(got),
            len(block),
        )

    # ------------------------------------------------------------ plumbing

    async def _wait_sep_reset_n(self) -> None:
        for _ in range(20_000):
            await RisingEdge(self.dut.clk_i)
            if self.rd(self.dut.dbg_sep_reset_n_o, allow_unknown=True):
                return
        raise AssertionError("dbg_sep_reset_n_o did not read 1 within 20000 clocks")

    async def _post_phase(self, n: int) -> None:
        word = PHASE_MAGIC | n
        if n == 1 and NEG_SUBWORD in cocotb.plusargs:
            word |= PHASE_NEG_LOCK
            self.chk.info(
                "NEG-CONTROL",
                plusarg=NEG_SUBWORD,
                chk="CHK-SSCR-SUBWORD",
                stimulus="phase 1 writes LOCK as 0, SCRAMBLER_CTRL stays unlocked; "
                "the halfword store comes first",
            )
        await self.mbox.post_raw_words([word])
        self.logger.info("STEP phase word %d posted", n)

    async def _status(self) -> int:
        return await self.mbox.read_status()

    @staticmethod
    def _depth(st: int) -> int:
        return (st >> KM_STATUS_OUTBOUND_DEPTH_LSB) & KM_STATUS_OUTBOUND_DEPTH_MASK

    async def _wait_group(self, n: int, tag: str) -> None:
        """Wait until the outbound FIFO holds the n words of message ``tag``."""
        depth = 0
        for _ in range(0, _GROUP_BOUND, _POLL_CYCLES):
            depth = self._depth(await self._status())
            if depth >= n:
                break
            await ClockCycles(self.dut.clk_i, _POLL_CYCLES)
        else:
            raise _TransportError(
                f"message {tag}: {depth} of {n} words within {_GROUP_BOUND} clocks"
            )
        if depth != n:
            raise _TransportError(f"message {tag}: outbound depth {depth}, expected {n}")

    async def _read_group(self, n: int, tag: str) -> list[int]:
        """Read the n words of message ``tag``; the separator is on the last word only."""
        words = []
        for i in range(n):
            resp, data = await self.mbox.read_data_raw()
            if resp != RESP_OKAY:
                raise _TransportError(f"message {tag}: word {i} read resp={resp}")
            st = await self._status()
            sep = (st >> KM_STATUS_OUTBOUND_SEPARATOR) & 1
            if sep != (1 if i == n - 1 else 0):
                raise _TransportError(f"message {tag}: word {i} separator={sep}")
            words.append(data & WORD)
        return words

    async def _recv(
        self, n: int, tag: str, need: str, before=None, key_at: tuple[int, ...] = ()
    ) -> list[int]:
        """One message of n words; ``before`` runs once it is in the FIFO, before the read.

        A transport failure fails the checker ``need`` and stops the leaf. The
        ``MSG`` line prints the words at ``key_at`` (scrambler key reads) as a
        ``word_digest`` digest only.
        """
        try:
            await self._wait_group(n, tag)
            if before is not None:
                await before()
            words = await self._read_group(n, tag)
        except _TransportError as exc:
            self.chk.ok(need, False, transport=tag, reason=str(exc))
            raise
        self.logger.info(
            "MSG %s %s",
            tag,
            [f"key_sha={word_digest([w])}" if i in key_at else _h(w) for i, w in enumerate(words)],
        )
        return words

    def _count_ok(self, got: list[int], want: list[int]) -> int:
        return sum(1 for g, w in zip(got, want, strict=True) if g == w)

    async def _capture_kept(self) -> None:
        """KM-SRAM-MON at the clock its count first reads 4 (the fourth scrambled write).

        The kept rows and data stay in the monitor; the array word at each kept row
        is taken in the same clock, before the next write can land. At each rise of
        the scrambled-write count the count of SCRAMBLER_KEY writes is kept per slot.
        """
        dut = self.dut
        n = len(dut.km_sram_scr_wr_addr_o) // KEPT_SLOTS
        self.slot_key_wr: list[int | None] = [None] * KEPT_SLOTS
        for _ in range(_CAPTURE_BOUND):
            if not self._cap_on:
                return
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            try:
                cnt = self.rd_known(dut.km_sram_scr_wr_count_o)
                kw = self.rd_known(dut.km_csr_scrambler_key_wr_count_o)
            except AssertionError:
                continue
            for i in range(min(cnt, KEPT_SLOTS)):
                if self.slot_key_wr[i] is None:
                    self.slot_key_wr[i] = kw
            if cnt < KEPT_SLOTS:
                continue
            rows = self.rd_known(dut.km_sram_scr_wr_addr_o)
            data = self.rd_known(dut.km_sram_scr_wr_data_o)
            cells = self.rd_known(dut.km_sram_scr_wr_cell_o)
            self.cap = {
                "count": cnt,
                "rows": [(rows >> (n * i)) & ((1 << n) - 1) for i in range(KEPT_SLOTS)],
                "data": [(data >> (32 * i)) & WORD for i in range(KEPT_SLOTS)],
                "cells": [(cells >> (32 * i)) & WORD for i in range(KEPT_SLOTS)],
            }
            return

    async def _watch_stores(self, seen: dict) -> None:
        """Each change of the scrambled-write count (KM-SRAM-MON) as (before, after).

        Runs until ``_watch_on`` is cleared or for ``_WATCH_BOUND`` clocks; a
        clock with an unknown count is counted in ``seen["unknown"]``.
        """
        dut = self.dut
        prev = None
        for _ in range(_WATCH_BOUND):
            if not self._watch_on:
                seen["stopped"] = True
                return
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            try:
                cnt = self.rd_known(dut.km_sram_scr_wr_count_o)
            except AssertionError:
                seen["unknown"] += 1
                continue
            if prev is not None and cnt != prev:
                seen["steps"].append((prev, cnt))
            prev = cnt

    async def _sample_sbox_in(self) -> None:
        """One ``sep_km_sram_sbox_in_cg`` sample per store of the 64-store run."""
        p = self.plan
        clk = self.dut.clk_i
        written = 0
        for a, w in zip(p.addrs64, p.data64, strict=True):
            idx = (a - KM_SRAM_BASE) // 4
            await RisingEdge(clk)
            written += set_km_sbox_in(idx << 32 | (w ^ ip.scr_round_key(idx, p.ka)))
            await RisingEdge(clk)
            set_km_sbox_in(None)
        self.logger.info("FCOV-KM-SBOX-IN stores=%d written=%d", len(p.addrs64), written)

    async def _snapshot(self) -> list[int | None]:
        """The 8192 words of the KM-SRAM tap in stored form {parity, data}."""
        return await self._peek(range(SRAM_WORDS))

    async def _peek(self, rows) -> list[int | None]:
        """The KM-SRAM tap words at ``rows`` in stored form {parity, data}; None if unknown."""
        dut = self.dut
        out: list[int | None] = []
        for i in rows:
            dut.km_sram_peek_addr_i.value = i
            await Timer(1, units="ns")
            try:
                out.append(self.rd_known(dut.km_sram_peek_o))
            except AssertionError:
                out.append(None)
        dut.km_sram_peek_addr_i.value = 0
        return out

    # ------------------------------------------------------------ boot 1

    async def _boot1(self, capture) -> None:
        p = self.plan
        d8 = p.data8

        key_tap: dict = {}

        def tap_key(name: str):
            async def fn() -> None:
                key_tap[name] = self.rd_known(self.dut.km_csr_scrambler_key_o)

            return fn

        g_ka = await self._recv(8, "ka", "SSCR-KEY")
        g_kb = await self._recv(8, "kb", "SSCR-KEY", before=tap_key("kb"))
        g_ka2 = await self._recv(8, "ka-again", "SSCR-KEY", before=tap_key("ka2"))
        self._cap_on = False
        await capture
        g_en0 = await self._recv(9, "enable0", "SSCR-LOCK")

        rows_state: dict = {}
        seen: dict = {"steps": [], "unknown": 0, "stopped": False}
        self._watch_on = True
        watch = cocotb.start_soon(self._watch_stores(seen))

        async def at_ready() -> None:
            rows_state["s1"] = await self._snapshot()
            rows_state["w1"] = self.rd_known(self.dut.km_sram_write_count_o)
            rows_state["sw1"] = self.rd_known(self.dut.km_sram_scr_wr_count_o)
            rows_state["live"] = self.rd_known(self.dut.km_sram_scr_wr_cell_o)
            rows_state["key1"] = self.rd_known(self.dut.km_csr_scrambler_key_o)

        async def at_done() -> None:
            rows_state["s2"] = await self._snapshot()
            rows_state["w2"] = self.rd_known(self.dut.km_sram_write_count_o)
            rows_state["sw2"] = self.rd_known(self.dut.km_sram_scr_wr_count_o)
            rows_state["key2"] = self.rd_known(self.dut.km_csr_scrambler_key_o)
            self._watch_on = False

        ready = await self._recv(1, "ready", "SSCR-ROWS", before=at_ready)
        done = await self._recv(1, "done", "SSCR-ROWS", before=at_done)
        await watch
        g64: list[int] = []
        for k in range(4):
            g64 += await self._recv(16, f"words64-{k}", "SSCR-ALIAS")
        key_wr: dict = {}
        ctrl_wr: dict = {}
        key_st: dict = {}
        ctrl_watch = _CsrStoreWatch(self)
        ctrl_watch.start()

        def count_key_wr(name: str):
            async def fn() -> None:
                key_wr[name] = self.rd_known(self.dut.km_csr_scrambler_key_wr_count_o)
                key_st[name] = len(ctrl_watch.key)

            return fn

        def count_ctrl_wr(name: str):
            async def fn() -> None:
                ctrl_wr[name] = len(ctrl_watch.ctrl)

            return fn

        g_key_unlocked = await self._recv(1, "key-unlocked", "SSCR-LOCK", key_at=(0,))
        g_locked = await self._recv(
            2, "locked", "SSCR-LOCK", key_at=(1,), before=count_key_wr("locked")
        )

        async def at_kb_locked() -> None:
            await count_key_wr("kb_locked")()
            await count_ctrl_wr("kb_locked")()

        g_kb_locked = await self._recv(8, "kb-locked", "SSCR-LOCK", before=at_kb_locked)
        key_wr_reached = key_wr["kb_locked"] - key_wr["locked"]
        key_stores = ctrl_watch.key[key_st["locked"] : key_st["kb_locked"]]
        g_en0_locked = await self._recv(
            9, "enable0-locked", "SSCR-LOCK", before=count_ctrl_wr("enable0_locked")
        )
        g_lock0_locked = await self._recv(
            9, "lock0-locked", "SSCR-LOCK", before=count_ctrl_wr("lock0_locked")
        )
        g_sub = await self._recv(
            3, "subword-locked", "SSCR-SUBWORD", before=count_ctrl_wr("subword_locked")
        )
        ctrl_watch.stop()
        # The image drains each message before its next store, so exactly one
        # SCRAMBLER_CTRL store lies between two message hooks.
        en0_stores = ctrl_watch.ctrl[ctrl_wr["kb_locked"] : ctrl_wr["enable0_locked"]]
        lock0_stores = ctrl_watch.ctrl[ctrl_wr["enable0_locked"] : ctrl_wr["lock0_locked"]]
        self.chk.ctrl(
            "SSCR-LOCKED-CTRL-WR",
            en0_stores == [_Store(WORD_STRB, SCR_LOCK)]
            and lock0_stores == [_Store(WORD_STRB, SCR_ENABLE)]
            and ctrl_watch.xz == 0,
            addr=_h(SCR_CTRL_ADDR),
            enable0_stores=len(en0_stores),
            lock0_stores=len(lock0_stores),
            expect=1,
            enable0_data=[_h(w.data) for w in en0_stores],
            expect_enable0_data=_h(SCR_LOCK),
            lock0_data=[_h(w.data) for w in lock0_stores],
            expect_lock0_data=_h(SCR_ENABLE),
            strb=[f"0x{w.strb:x}" for w in en0_stores + lock0_stores],
            xz_clocks=ctrl_watch.xz,
        )
        self._subword_check(g_lock0_locked[0], g_sub, ctrl_watch, ctrl_wr)

        # CHK-SSCR-KEY and CHK-SSCR-STORED: the kept writes.
        cap = self.cap
        ka_ok = self._count_ok(g_ka, d8)
        self.chk.ctrl("SSCR-KEY-KA", ka_ok == 8, ka_ok=ka_ok, open_owner="sep_km_mem_smoke_test")
        if cap is None or cap["count"] != KEPT_SLOTS:
            self.chk.ok(
                "SSCR-KEY",
                False,
                reason="no clock with exactly 4 scrambled writes",
                count=None if cap is None else cap["count"],
            )
            self.chk.ok("SSCR-STORED", False, reason="kept writes not captured")
            self._lock_checks(
                None,
                key_wr_reached,
                key_stores,
                g_en0,
                g_key_unlocked,
                g_locked,
                g_kb_locked,
                g_en0_locked,
                g_lock0_locked,
            )
        else:
            data = cap["data"]
            key_pair_ne = data[0] != data[2]
            ka_again_ok = self._count_ok(g_ka2, d8)
            kb_landed = key_tap["kb"] == p.kb
            ka_restored = key_tap["ka2"] == p.ka
            self.chk.ok(
                "SSCR-KEY",
                key_pair_ne and ka_again_ok == 8 and kb_landed and ka_restored,
                ka_ok=f"{ka_ok}(control)",
                key_pair_ne=key_pair_ne,
                ka_again_ok=ka_again_ok,
                kb_landed=int(kb_landed),
                ka_restored=int(ka_restored),
            )
            self.chk.info("SSCR-KB", kb_eq=self._count_ok(g_kb, d8))
            self._stored_checks(cap)
            self._lock_checks(
                key_pair_ne,
                key_wr_reached,
                key_stores,
                g_en0,
                g_key_unlocked,
                g_locked,
                g_kb_locked,
                g_en0_locked,
                g_lock0_locked,
            )

        # CHK-SSCR-ALIAS.
        readback_ok = self._count_ok(g64, p.data64)
        alias_ok = self.chk.ok("SSCR-ALIAS", readback_ok == 64, logical=64, readback_ok=readback_ok)

        # CHK-SSCR-ROWS.
        rows_ok = self._rows_check(rows_state, ready, done)

        # The 64-store run as seen at the scrambled-write count, one +1 per store,
        # with SCRAMBLER_KEY at kA at the ready and done messages.
        sw1, sw2 = rows_state["sw1"], rows_state["sw2"]
        key1, key2 = rows_state["key1"], rows_state["key2"]
        steps = [(a, b) for a, b in seen["steps"] if sw1 <= a and b <= sw2]
        n_run = len(p.addrs64)
        stores_ok = self.chk.ctrl(
            "SSCR-SBOX-STORES",
            len(steps) == n_run
            and all(b - a == 1 for a, b in steps)
            and seen["stopped"]
            and seen["unknown"] == 0
            and key1 == p.ka
            and key2 == p.ka,
            stores=len(steps),
            expect=n_run,
            steps_not_one=sum(1 for a, b in steps if b - a != 1),
            unknown_clocks=seen["unknown"],
            watch_stopped=seen["stopped"],
            key_ready_sha=word_digest([key1]),
            key_done_sha=word_digest([key2]),
            exp_key_sha=word_digest([p.ka]),
        )
        if alias_ok and rows_ok and stores_ok:
            await self._sample_sbox_in()

        # The mailbox is empty before the warm reset.
        st = await self._status()
        empty = bool((st >> KM_STATUS_OUTBOUND_EMPTY) & 1) and bool(
            (st >> KM_STATUS_INBOUND_EMPTY) & 1
        )
        self.chk.ctrl("SSCR-MBOX-EMPTY", empty, status=_h(st))

    def _stored_checks(self, cap: dict) -> None:
        p = self.plan
        rows, data, cells = cap["rows"], cap["data"], cap["cells"]
        # The array word at a kept row equals the data of the last kept write to it.
        want = []
        for i in range(KEPT_SLOTS):
            last = max(j for j in range(KEPT_SLOTS) if rows[j] == rows[i])
            want.append(data[last])
        array_eq = sum(1 for c, w in zip(cells, want, strict=True) if c == w)
        self.chk.ctrl(
            "SSCR-STORED-ARRAY",
            array_eq == KEPT_SLOTS,
            array_eq=array_eq,
            rows=[hex(r) for r in rows],
            open_owner="sep_km_mem_smoke_test",
        )
        kw = self.slot_key_wr
        slot_key_ok = None not in kw and [k - kw[0] for k in kw] == [0, 0, 1, 2]
        self.chk.ctrl(
            "SSCR-SLOT-KEY",
            slot_key_ok,
            key_wr_counts=kw,
            expect_rel=[0, 0, 1, 2],
        )
        same_p_pair_ne = data[0] != data[1]
        self.chk.ok(
            "SSCR-STORED",
            same_p_pair_ne,
            array_eq=f"{array_eq}(control)",
            same_p_pair_ne=same_p_pair_ne,
        )
        plain = [p.data8[0], p.data8[1], p.data8[0], p.data8[p.order8[0]]]
        self.chk.info(
            "SSCR-STORED",
            stored_ne=sum(1 for d, q in zip(data, plain, strict=True) if d != q),
        )

    def _en0_check(self, cold_ctrl: int, reads: list[int], en0: dict) -> None:
        """CHK-SSCR-EN0: the 8 stores and reads with the enable at 0 against the array."""
        d8 = self.plan.data8
        array = [None if w is None else w & WORD for w in en0["peek"]]
        writes = en0["w1"] - en0["w0"]
        self.chk.ctrl(
            "SSCR-EN0-OFF",
            not cold_ctrl & SCR_ENABLE and all(d8),
            ctrl=_h(cold_ctrl),
            words_nonzero=int(all(d8)),
        )
        array_eq = sum(1 for a, d in zip(array, d8, strict=True) if a == d)
        reads_eq = sum(1 for r, d in zip(reads, d8, strict=True) if r == d)
        self.chk.ok(
            "SSCR-EN0",
            array_eq == len(d8) and reads_eq == len(d8) and writes == len(d8),
            contract="key_manager/regs/km_csr.rdl:581,scrambler/doc/architecture.adoc:251",
            array_eq_written=f"{array_eq}/{len(d8)}",
            reads_eq_written=f"{reads_eq}/{len(d8)}",
            reads=[_h(r) for r in reads],
            array=[_h(a) for a in array],
            sram_writes=writes,
            expect_writes=len(d8),
        )

    def _subword_check(self, pre: int, g_sub: list[int], watch, ctrl_wr: dict) -> None:
        """CHK-SSCR-SUBWORD: sub-word stores with the lock set leave SCRAMBLER_CTRL at 0x3.

        ``km_csr.rdl:581`` (ENABLE "Locked when LOCK=1") and ``:590`` (LOCK
        "cannot be modified until reset", write-once 0 to 1) fix both fields;
        RSVD is ``sw = r`` with reset 0 (``:597-603``). AXI lets a slave merge
        the strobed lanes, write the whole bus word or answer an error (IHI
        0022 Issue H.c, B1.1, "Write strobes"); each outcome leaves 0x3, so
        the store response is not graded. The control needs the lock set
        before the stores and exactly the three stores, with the byte-1
        strobe, the bytes 2-3 strobe and then the byte-0 strobe, on KM-FETCH,
        and the strobed lanes of their W data: 0x03, 0 and 0. Bits [1:0] of
        the halfword store must differ from 0x3, or a write of the whole bus
        word would not show. The other unstrobed lanes are printed, not graded.
        """
        stores = watch.ctrl[ctrl_wr["lock0_locked"] : ctrl_wr["subword_locked"]]
        strbs = [w.strb for w in stores]
        data = [w.data for w in stores]
        lanes_ok = [
            d is not None and d & _lanes(m) == v
            for d, m, v in zip(data, SUBWORD_STRB, SUBWORD_LANES, strict=False)
        ] == [True] * 3
        half23_low_ne = lanes_ok and data[1] & SCR_CTRL_FIELDS != CTRL_LOCKED
        self.chk.ctrl(
            "SSCR-SUBWORD-PRE",
            pre == CTRL_LOCKED
            and tuple(strbs) == SUBWORD_STRB
            and lanes_ok
            and half23_low_ne
            and watch.xz == 0,
            ctrl_before=_h(pre),
            strb=[f"0x{v:x}" for v in strbs],
            expect_strb=[f"0x{v:x}" for v in SUBWORD_STRB],
            data=[_h(v) for v in data],
            expect_lanes=[_h(v) for v in SUBWORD_LANES],
            lanes_ok=lanes_ok,
            half23_low_ne=half23_low_ne,
            xz_clocks=watch.xz,
        )
        want = [CTRL_LOCKED, CTRL_LOCKED, CTRL_LOCKED]
        by_strb = {w.strb: w.data for w in stores}
        byte1, half23, byte0 = (_h(by_strb.get(m)) for m in SUBWORD_STRB)
        self.chk.ok(
            "SSCR-SUBWORD",
            g_sub == want,
            byte1_data=byte1,
            half23_data=half23,
            byte0_data=byte0,
            ctrl_after_byte1=_h(g_sub[0]),
            ctrl_after_half23=_h(g_sub[1]),
            ctrl_after_byte0=_h(g_sub[2]),
            golden=[_h(v) for v in want],
        )

    def _lock_checks(
        self,
        key_pair_ne,
        key_wr_reached,
        key_stores: list[_Store],
        g_en0,
        g_key_unlocked,
        g_locked,
        g_kb_locked,
        g_en0_locked,
        g_lock0_locked,
    ) -> None:
        p = self.plan
        d8 = p.data8
        key_rd_unlocked_ok = g_key_unlocked[0] == p.ka
        self.chk.ctrl("SSCR-LOCK-KEYRD", key_rd_unlocked_ok, key_match=key_rd_unlocked_ok)
        en0_ctrl = g_en0[0]
        self.chk.ctrl("SSCR-LOCK-EN0", en0_ctrl == 0, en0_ctrl=_h(en0_ctrl))
        self.chk.ctrl(
            "SSCR-LOCK-KEYWR",
            bool(key_pair_ne) and key_wr_reached >= 1 and key_stores == [_Store(WORD_STRB, p.kb)],
            key_pair_ne=key_pair_ne,
            key_wr_reached=key_wr_reached,
            key_stores=len(key_stores),
            key_strb=[f"0x{w.strb:x}" for w in key_stores],
            key_data_sha=["X" if w.data is None else word_digest([w.data]) for w in key_stores],
            exp_kb_sha=word_digest([p.kb]),
        )
        ctrl_rds = [g_locked[0], g_en0_locked[0], g_lock0_locked[0]]
        key_rd_locked = g_locked[1]
        kb_ok = self._count_ok(g_kb_locked, d8)
        en_ok = self._count_ok(g_en0_locked[1:], d8)
        l0_ok = self._count_ok(g_lock0_locked[1:], d8)
        key_write_ignored = kb_ok == 8
        enable_write_ignored = g_en0_locked[0] == CTRL_LOCKED and en_ok == 8
        lock_write0_kept = g_lock0_locked[0] == CTRL_LOCKED and l0_ok == 8
        all_ctrl = all(v == CTRL_LOCKED for v in ctrl_rds)
        self.locked_ctrl = g_locked[0]
        self.chk.ok(
            "SSCR-LOCK",
            key_rd_locked == 0
            and key_write_ignored
            and enable_write_ignored
            and lock_write0_kept
            and all_ctrl,
            key_rd_unlocked_ok=f"{int(key_rd_unlocked_ok)}(control)",
            en0_ctrl=f"{_h(en0_ctrl)}(control)",
            key_rd_locked_zero=key_rd_locked == 0,
            key_write_ignored=key_write_ignored,
            enable_write_ignored=enable_write_ignored,
            lock_write0_kept=lock_write0_kept,
            ctrl_rd=[_h(v) for v in ctrl_rds],
            reads_ok=en_ok + l0_ok,
            kb_reads_ok=kb_ok,
            rsvd_mask=_h(WORD & ~SCR_CTRL_FIELDS),
        )

    def _rows_check(self, st: dict, ready: list[int], done: list[int]) -> bool:
        cap = self.cap
        s1, s2 = st["s1"], st["s2"]
        unknown = sum(1 for a, b in zip(s1, s2, strict=True) if a is None or b is None)
        # The tap reads the live array: at the first snapshot it shows the word that
        # the monitor reads at each kept row (no SRAM write lies between the two).
        if cap is not None:
            live = [(st["live"] >> (32 * i)) & WORD for i in range(KEPT_SLOTS)]
            tap = [None if s1[r] is None else s1[r] & WORD for r in cap["rows"]]
            self.chk.ctrl(
                "SSCR-ROWS-TAP",
                tap == live,
                tap=[_h(v) for v in tap],
                live=[_h(v) for v in live],
            )
        else:
            self.chk.ctrl("SSCR-ROWS-TAP", False, reason="kept rows not captured")
        changed = sum(1 for a, b in zip(s1, s2, strict=True) if a != b)
        writes = st["w2"] - st["w1"]
        scr_writes = st["sw2"] - st["sw1"]
        ok = self.chk.ok(
            "SSCR-ROWS",
            ready == [MSG_READY]
            and done == [MSG_DONE]
            and unknown == 0
            and writes == 64
            and scr_writes == 64
            and changed <= 64,
            logical=64,
            changed_rows_max=64,
            sram_writes=writes,
            scr_writes=scr_writes,
            unknown_rows=unknown,
            ready=_h(ready[0]),
            done=_h(done[0]),
        )
        self.chk.info("SSCR-ROWS", changed_rows=changed, chk="CHK-SSCR-ROWS")
        return ok

    # ------------------------------------------------------------ boots 2-4

    async def _boot2(self) -> None:
        """Warm reset with the lock set, then the 8 words under kA with no key write."""
        await self.mbox.flush()
        await self.swrst.park("km")
        await ClockCycles(self.dut.clk_i, _WARM_HOLD)
        await self.swrst.release("km")
        open_graded_window(TEST, self.logger)
        await self._post_phase(2)
        g = await self._recv(9, "warm", "SSCR-RST")
        close_graded_window(self.logger)
        self.warm = g

    async def _cold_release(self, phase: int) -> None:
        r = await self.pulse_rst_ni()
        self.logger.info("LOG cold reset release_clks=%d", r["release_clks"])
        self.swrst.value = SW_RESET_N_RESET_DEFAULT
        if (SW_RESET_N_RESET_DEFAULT >> SW_RESET_N_BIT["km"]) & 1:
            raise AssertionError(
                f"SW_RESET_N reset value {_h(SW_RESET_N_RESET_DEFAULT)} releases the KM"
            )
        await self.swrst.release("km")
        open_graded_window(TEST, self.logger)
        await self._post_phase(phase)

    async def _boot3(self) -> None:
        """Cold reset: SCRAMBLER_CTRL reads its reset value and a kB write lands."""
        p = self.plan
        await self._cold_release(3)
        en0: dict = {}

        async def before_en0_stores() -> None:
            en0["w0"] = self.rd_known(self.dut.km_sram_write_count_o)

        async def at_en0() -> None:
            en0["peek"] = await self._peek((a - KM_SRAM_BASE) // 4 for a in p.addrs8)
            en0["w1"] = self.rd_known(self.dut.km_sram_write_count_o)

        g = await self._recv(2, "cold", "SSCR-RST", key_at=(1,), before=before_en0_stores)
        g_en0 = await self._recv(8, "cold-enable0", "SSCR-EN0", before=at_en0)
        close_graded_window(self.logger)
        self._en0_check(g[0], g_en0, en0)
        warm_ctrl = self.warm[0]
        warm_reads_ok = self._count_ok(self.warm[1:], p.data8)
        cold_ctrl, cold_key = g
        self.chk.ctrl(
            "SSCR-RST-PRE",
            getattr(self, "locked_ctrl", None) == CTRL_LOCKED and p.kb != 0,
            pre_ctrl=_h(getattr(self, "locked_ctrl", None)),
            kb_nonzero=p.kb != 0,
        )
        self.chk.ok(
            "SSCR-RST",
            warm_ctrl == CTRL_LOCKED
            and warm_reads_ok == 8
            and cold_ctrl == SCR_CTRL_RESET
            and cold_key == p.kb,
            warm_ctrl=_h(warm_ctrl),
            warm_reads_ok=warm_reads_ok,
            cold_ctrl=_h(cold_ctrl),
            cold_key_write_lands=cold_key == p.kb,
        )

    async def _boot4(self) -> None:
        """Lock written with the enable at 0: the next two stores are scrambled writes."""
        await self._cold_release(4)
        kept: list[int] = []
        cnt: dict[str, int] = {}
        wr: dict[str, int] = {}
        ctrl_wr: dict[str, int] = {}
        watch = _CsrStoreWatch(self)

        def sample(name: str):
            async def fn() -> None:
                cnt[name] = self.rd_known(self.dut.km_sram_scr_wr_count_o)
                wr[name] = self.rd_known(self.dut.km_sram_write_count_o)
                ctrl_wr[name] = len(watch.ctrl)

            return fn

        r0 = await self._recv(1, "lock0-ready", "SSCR-LOCK0", before=sample("c0"))
        watch.start()
        r1 = await self._recv(1, "lock0-one", "SSCR-LOCK0", before=sample("c1"))

        async def at_done() -> None:
            await sample("c2")()
            data = self.rd_known(self.dut.km_sram_scr_wr_data_o)
            kept.extend((data >> (32 * i)) & WORD for i in range(2))

        g = await self._recv(2, "lock0-done", "SSCR-LOCK0", before=at_done)
        watch.stop()
        close_graded_window(self.logger)
        d10 = cnt["c1"] - cnt["c0"]
        d21 = cnt["c2"] - cnt["c1"]
        w10 = wr["c1"] - wr["c0"]
        w21 = wr["c2"] - wr["c1"]
        frames = r0 == [MSG_READY] and r1 == [MSG_ONE] and g[1] == MSG_DONE
        self.chk.ctrl(
            "SSCR-LOCK0-OFF", d10 == 0 and w10 == 1 and frames, c1_minus_c0=d10, writes_c0_c1=w10
        )
        # The image waits for the read of the "one" message before its lock write.
        lock_stores = watch.ctrl[ctrl_wr["c1"] : ctrl_wr["c2"]]
        self.chk.ctrl(
            "SSCR-LOCK0-WR",
            lock_stores == [_Store(WORD_STRB, SCR_LOCK)] and watch.xz == 0,
            addr=_h(SCR_CTRL_ADDR),
            stores=len(lock_stores),
            expect=1,
            strb=[f"0x{w.strb:x}" for w in lock_stores],
            data=[_h(w.data) for w in lock_stores],
            expect_data=_h(SCR_LOCK),
            xz_clocks=watch.xz,
        )
        self.chk.ok(
            "SSCR-LOCK0",
            d21 == 2 and w21 == 2 and kept[0] != kept[1] and frames,
            c1_minus_c0=f"{d10}(control)",
            c2_minus_c1=d21,
            writes_c1_c2=w21,
            expect_writes=2,
            stored=[_h(v) for v in kept],
            stored_differ=kept[0] != kept[1],
            ctrl_rd_logged=_h(g[0]),
            frames_ok=frames,
        )

    async def _boot5(self) -> None:
        """Cold reset, enable 1 / lock 0, then a round trip under each of three keys."""
        p = self.plan
        await self._cold_release(5)
        cnt: dict[str, int] = {}
        wr: dict[str, int] = {}
        key: dict[str, int] = {}

        def sample(name: str):
            async def fn() -> None:
                cnt[name] = self.rd_known(self.dut.km_sram_scr_wr_count_o)
                wr[name] = self.rd_known(self.dut.km_sram_write_count_o)
                key[name] = self.rd_known(self.dut.km_csr_scrambler_key_o)

            return fn

        epochs = (
            ("ep-zero", 0, "SSCR-WEAK"),
            ("ep-ones", WORD, "SSCR-WEAK"),
            ("ep-kb", p.kb, "SSCR-RT-KB"),
        )
        ready = await self._recv(1, "ep-ready", "SSCR-WEAK", before=sample("ep-ready"))
        msgs = []
        for tag, k, need in epochs:
            key_at = (1,) if k == p.kb else ()
            msgs.append(await self._recv(10, tag, need, key_at=key_at, before=sample(tag)))
        close_graded_window(self.logger)

        def show(v: int, k: int) -> str:
            return f"sha={word_digest([v])}" if k == p.kb else _h(v)

        prev = "ep-ready"
        scr_d, wr_d, key_ok, ctrl_rd, key_rd = [], [], [], [], []
        for (tag, k, _), g in zip(epochs, msgs, strict=True):
            scr_d.append(cnt[tag] - cnt[prev])
            wr_d.append(wr[tag] - wr[prev])
            key_ok.append(key[tag] == k and g[1] == k)
            ctrl_rd.append(g[0])
            key_rd.append(show(g[1], k))
            prev = tag
        self.chk.ctrl(
            "SSCR-EPOCH",
            ready == [MSG_READY]
            and key["ep-ready"] == p.ka
            and scr_d == [8, 8, 8]
            and wr_d == [8, 8, 8]
            and all(key_ok)
            and ctrl_rd == [SCR_ENABLE] * 3,
            key_before_sha=word_digest([key["ep-ready"]]),
            exp_key_before_sha=word_digest([p.ka]),
            epochs=[t for t, _, _ in epochs],
            scr_writes=scr_d,
            sram_writes=wr_d,
            expect_writes=8,
            key_tap=[show(key[t], k) for t, k, _ in epochs],
            key_rd=key_rd,
            exp_key=[show(k, k) for _, k, _ in epochs],
            key_ok=[int(v) for v in key_ok],
            ctrl_rd=[_h(v) for v in ctrl_rd],
            exp_ctrl=_h(SCR_ENABLE),
            ready=_h(ready[0]),
        )
        reads = [g[2:] for g in msgs]
        want = [p.data_ep[8 * e : 8 * e + 8] for e in range(len(epochs))]
        eq = [self._count_ok(r, w) for r, w in zip(reads, want, strict=True)]
        self.chk.ok(
            "SSCR-WEAK",
            eq[0] + eq[1] == 16,
            contract="key_manager/regs/km_csr.rdl:557-567,scrambler/doc/architecture.adoc:132",
            eq=f"{eq[0] + eq[1]}/16",
            key0_reads=[_h(v) for v in reads[0]],
            key0_exp=[_h(v) for v in want[0]],
            ones_reads=[_h(v) for v in reads[1]],
            ones_exp=[_h(v) for v in want[1]],
        )
        self.chk.ok(
            "SSCR-RT-KB",
            eq[2] == 8,
            eq=f"{eq[2]}/8",
            kb_reads=[_h(v) for v in reads[2]],
            kb_exp=[_h(v) for v in want[2]],
        )
