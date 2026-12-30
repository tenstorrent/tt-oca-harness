# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A 64-bit CSR read on each crypto host path returns the data its spec defines.

`hw/sys/sep/doc/crypto.adoc` (integration-layer paragraph) states that one
64-bit AXI slave port from the SEP system fabric is decoded to the accelerators,
and that the host paths to OTBN, HMAC, AES, KMAC, ESRC, CSRNG and EDN are
converted to AXI4-Lite "with data-width conversion where required by the
endpoint". This test walks every host path the spec names. The shared register
driver issues 32-bit beats (`SepAxiRegDriver._AXI_SIZE = 2`), so this test
issues its 64-bit beats directly.

Two contracts apply, one per kind of path:

* CSRNG and EDN. `hw/ip/drbg/doc/architecture.adoc` ("Bus Protocol
  Adaptation") defines their 64-bit AXI4-Lite port: the lane adapter narrows a
  64-bit access to one 32-bit lane, selected by address bit [2], and a read
  with address bit [2] = 0 returns bits [63:32] as zero. A 64-bit read at an
  8-byte aligned address therefore returns the whole beat
  ``{32'h0, register}`` (CHK-WIDE-LANE). The register in the other lane of the
  granule reads non-zero (CTRL-WIDE-LANE-NEIGHBOUR), so a lane adapter that
  leaks it into bits [63:32] fails the compare.
* OTBN, HMAC, AES, KMAC and ESRC. Where the path narrows to 32 bits, a 64-bit
  access to a register pair is two 32-bit accesses (`hw/sys/sep/doc/crypto.adoc`),
  so the data-width conversion must return both words: a 64-bit read equals the
  two 32-bit reads of the same words (CHK-WIDE-SPLIT).

The graded 64-bit reads use `AxSIZE=3`; the sideband, held AES and held TRNG
legs also use `AxSIZE=2`. No burst is involved and none is possible:
`hw/sys/sep/doc/crypto.adoc` section "Single-Beat Access Only" states that any
crypto access with a non-zero `AxLEN` is answered DECERR and reaches no
accelerator. A single 64-bit beat is legal.

Golden. The 64-bit read is compared against the two 32-bit reads of the same
two words, taken from the DUT's own single-beat path -- the path the rest of
the suite already exercises -- so the comparison is wide-vs-single-beat and
never a re-computation. Each word is read twice first, and both passes must
agree: a pair that changes between them fails CHK-WIDE-NONVAC, because its
path would otherwise go uncompared. Every chosen pair is stable in this run:
six change only on a software write or an operation software starts, and
OTBN `STATUS` holds `BUSY_SEC_WIPE_INT` because the internal secure wipe after
reset needs randomness (OTBN theory of operation, "Secure Wipe"): this leaf
writes no register before the sideband leg, and EDN stays disabled until the
wide and sideband legs are done.

Addresses come from the generated register map by symbol. The 64-bit read legs
touch one 8-byte aligned register pair of each block, and the concurrent read leg
eight pairs of the entropy source (``OUTSTANDING_REGS``): an address past a
block's populated extent is refused by design, and a refusal on this master is a
monitor failure, so these legs do not go looking for one.

Every graded 64-bit read also grades the address handshake the testbench
master presented (AxADDR, AxLEN 0, AxSIZE 3), so the compare is made on the
transfer the contract names and not on a narrower one.

Coverage window. The owner window opens right before the 64-bit read of one
aperture and closes after the CHK line of that aperture passes, or on its FAIL.
The sampled condition of ``cp_wide_split`` and ``cp_wide_lane`` is the same
compare as the check: a single outstanding OKAY AxSIZE 3 read at an 8-byte
aligned address whose beat equals the last two OKAY 32-bit reads of its words
(``{high, low}``, or ``{32'h0, low}`` with a non-zero low word at CSRNG and EDN).
The 32-bit golden reads, the outstanding phase and the slot spread run with the
window closed.

Frontdoor only: ordinary AXI through the SEP fabric, no force, no backdoor.

Outstanding reads. A read issued after the previous one retired is answered
by a host path that is otherwise idle, so serial traffic exercises one path
however much of it there is. Concurrency is the only shape under which a
64-bit read can be answered with a DIFFERENT read's data, which is the
failure this phase grades. AXI permits it: several outstanding reads with
different ids, each answered with its own data (IHI 0022 A5.3).

The ids are distinct on purpose. AXI requires same-id read responses in
order (IHI 0022 A5.3), so a slave may hold a new read whose id matches an
in-flight one behind that one; equal ids would serialise the traffic and undo
the concurrency.

The depth is DV-owned (`CRYPTO_CONCURRENT_READS`), not read from the RTL: the
claim is data integrity under concurrency, which holds at any depth. The
concurrency itself is measured on the `s_axi` port: each phase records the AR
handshakes accepted before the first R handshake and requires them to be all of
its reads, each with its ARID, ARADDR, AxLEN 0 and AxSIZE 3, so a path that
accepts one read at a time fails the phase.

Sideband leg (after every graded read phase). The SMN inbound master
(``m_axi``) writes and reads one read-write register of the HMAC, KMAC and AES
host paths through an inbound filter entry opened over them, each access with
seeded AxUSER, AxREGION, AxQOS, AxPROT[2] and [0] and AxCACHE (and WUSER on a
write); the second access of each direction carries the complement of every
drawn bit (``seq_lib/sep_ext_sideband_seq.py``). The inbound port forwards
these addresses to the SEP local crossbar (``hw/sys/sep/doc/memory_map.adoc``
lines 114-115), the filter matches only NS and the source ID
(``hw/sys/sep/doc/fabric.adoc`` lines 256-257), the filters ignore AxUSER[11:4]
and WUSER carries no defined attribute
(``doc/integrator/src/smu-composition.adoc``, the reserved AxUSER and WUSER
paragraph after the source ID table), and the crypto
region refuses only a non-zero AxLEN (``hw/sys/sep/doc/crypto.adoc`` lines
178-181). So every access answers OKAY and the register reads back the value
written: HMAC and KMAC ``INTR_ENABLE`` are ``sw = rw``
(``vendor/lowRISC/opentitan/overlay/regs/hmac/regs/hmac.rdl`` lines 36-52,
``.../kmac/regs/kmac.rdl`` lines 37-53). AES ``CTRL_AUX_SHADOWED`` is shadowed
(``.../aes/regs/aes.rdl`` lines 111-127): "two subsequent write operations are
required to change its content"
(``vendor/lowRISC/opentitan/upstream/hw/ip/aes/data/aes.hjson`` lines 825-826),
so the two complementary writes carry the same value, flipping
``KEY_TOUCH_FORCES_RESEED``, and the readback shows both landed;
``CTRL_AUX_REGWEN`` resets to 1 (``aes.rdl`` lines 128-136). Both AES writes
carry 0, so ``m_axi`` first reads the register once with each read set and must
get the non-zero entry value: a path that answers zeros or drops the writes
fails one of the two pairs of reads. The two HMAC and the two KMAC values are
all non-zero. Every register is written back to its entry value from ``s_axi``
afterwards. RANDCFG: the sideband sets and the HMAC/KMAC values come from the
run seed.

Held-response legs (after the sideband leg). ``s_axi`` sends several 32-bit
accesses to one aperture at once with W, then BREADY, and on reads RREADY,
held (``seq_lib/sep_axi_held_pipe_seq.py``), so the responder of that
aperture and the buffers in front of it fill.

* AES, past the register map. The SEP memory map answers a write past the
  AES extent, beyond the near span its note gives (offset 0x100 on), SLVERR
  (``hw/sys/sep/regs/include/sep_memory_map.rdl`` lines 26-27, through
  ``env/sep_decode_resp.py``): the wrapper of a vendored block answers the
  part of the page the block does not decode, and SLVERR means the owner
  refuses the access (``doc/trm/src/memory_map.adoc`` lines 87-88 and
  101-105). So AES ``CTRL_SHADOWED``, ``CTRL_AUX_SHADOWED``, ``STATUS``,
  ``IV_0``..``IV_3`` and ``CTRL_AUX_REGWEN`` read the same before and after.
  One landed write moves ``IV_n`` (``sw = rw``) and one with bit 0 clear moves
  ``CTRL_AUX_REGWEN`` (``aes.rdl`` lines 39-46, 128-136). AES ignores IV
  writes while it is not idle (``aes.hjson`` line 546), and after reset it
  stays busy until its PRNG reseed from EDN completes (``TRIGGER.PRNG_RESEED``
  resets to 1, ``aes.rdl`` line 159; ``aes.hjson`` lines 877-879). So the leaf
  brings up the entropy stack first and waits for ``STATUS.IDLE``
  (GUARD-AES-IDLE). Before
  each leg ``s_axi`` writes seeded odd values to ``IV_0``..``IV_3`` and
  reads them back (CTRL-AES-IV-PRIME), and the entry values are written back
  after both legs. In each leg one of the three writes covers a word that lies
  a seeded multiple of 0x100 above ``IV_n`` or ``CTRL_AUX_REGWEN``, so a write
  that also lands at its offset modulo 0x100 moves a graded register. The leg
  runs once with 32-bit writes from
  ``s_axi`` and once with 64-bit writes at 8-byte aligned addresses from
  ``m_axi``. ``s_axi`` stands for the RV32 CPU load/store unit, which issues
  no 64-bit store, so the 64-bit writes use the SMN inbound port, through an
  inbound filter window from ``IV_1`` to the end of the past-extent range. A
  64-bit write covers two past-extent words, each of which the map answers
  SLVERR, so its one write response is SLVERR. The AES host path converts a
  64-bit write to two 32-bit writes (``hw/sys/sep/doc/crypto.adoc``,
  data-width conversion), so the 64-bit writes put two write addresses at the
  AES map ahead of their data; the slave side of the AES host isolate stage,
  after the converter, shows them (``iso_slv_aw_hs_probe_o[1]``). Before the
  held 64-bit writes, one 64-bit ``m_axi`` write to the 8-byte aligned
  ``sw = rw`` pair ``IV_1``/``IV_2`` (``aes.rdl`` lines 39-46) with seeded
  odd halves that differ from each other and from the primed values must
  answer OKAY and read back both halves from ``s_axi`` (CTRL-AES-WIDE-WR64), so
  the converter takes a 64-bit write to the AES map on the path the SLVERR
  legs use.
* TRNG window. SEP forwards the whole window to ``ext_trng_axil``
  (``hw/sys/sep/doc/memory_map.adoc`` lines 87-93). The DUT is the reference
  integration with no TRNG fitted, which answers DECERR, 0xBADCAB1E / DECERR
  (``sep_memory_map.rdl`` lines 35-36, the note read from the generated map);
  a single-beat access returns that code verbatim through the AXI4-Lite
  conversion (``doc/integrator/src/smu-sep.adoc`` lines 224-233). An adopter
  TRNG answers its own codes, so these checks hold for the reference
  integration only.

RANDCFG: the AES and TRNG word offsets, the write data and the AES data come
from the run seed.

Checkers:
  CHK-WIDE-SPLIT   the 64-bit read equals the two 32-bit reads, at OTBN, HMAC,
                   AES, KMAC and ESRC
  CHK-WIDE-LANE    the 64-bit read returns the whole beat {32'h0, register at
                   its address}, at CSRNG and EDN
  CTRL-WIDE-LANE-NEIGHBOUR  the register in the other lane of the granule reads
                   non-zero, so a leak into bits [63:32] is visible
  CHK-WIDE-NONVAC  every aperture in the table read the same twice, was
                   compared and held a non-zero golden
  CHK-WIDE-OUTSTANDING  eight concurrent 64-bit reads at the entropy source,
                   distinct ids and distinct addresses, all eight ARs accepted
                   before the first R, each returning its own data, and the
                   eight goldens all distinct -- the shape that catches one
                   slot answering with another's
  CHK-WIDE-SLOTS   concurrent 64-bit reads at every aperture, distinct ids,
                   all ARs accepted before the first R, each returning the
                   whole-beat golden of that aperture's contract -- the same
                   integrity claim as CHK-WIDE-OUTSTANDING, carried to every
                   host path in the table rather than only the entropy source
  CTRL-WIDE-SIDEBAND  the m_axi pins carried the drawn AW/W/AR fields and the
                   address, AxLEN 0 and AxSIZE 2 of the issued access at each
                   handshake
  CHK-WIDE-SIDEBAND-WR  each sideband write answers OKAY and the register then
                   reads the value written
  CHK-WIDE-SIDEBAND-RD  each sideband read answers OKAY, and the two AES reads
                   before the AES writes return the non-zero entry value
  CTRL-AES-ERRSLV-PIPE  on s_axi: an AW and no W while W was held, and at
                   least two writes without B at the end of the B hold, with
                   B stalled; the AW handshakes carry the issued AWID, AWADDR,
                   AWLEN 0 and AWSIZE 2, each write once and no other, in
                   issue order, and the W handshakes carry the issued data and
                   strobes with WLAST 1, in issue order
  GUARD-AES-IDLE   AES STATUS.IDLE reads 1, after the entropy stack is up and
                   before the held-write legs
  CTRL-AES-IV-PRIME  IV_0..IV_3 read back the seeded odd values written
                   before each held-write leg
  CHK-AES-ERRSLV-PIPE-WR  each held write past the AES map answers the map's
                   past-extent write code (SLVERR), and AES CTRL_SHADOWED,
                   CTRL_AUX_SHADOWED, STATUS, IV_0..IV_3 and CTRL_AUX_REGWEN
                   read the same before and after
  CTRL-AES-ERRSLV-SEED  CTRL_AUX_REGWEN reads its reset value 1 before the
                   held writes, bit 0 of every data word of those writes
                   is 0, so one stray write clears it, and at least one held
                   write covers a word a multiple of 0x100 above IV_n or
                   CTRL_AUX_REGWEN (also -SEED64 for the 64-bit phase)
  CTRL-AES-WIDE-WR64  one 64-bit m_axi write (AW len 0, size 3) to AES
                   IV_1/IV_2 answers OKAY and both words read back the
                   written halves, before the 64-bit held writes
  CTRL-AES-ERRSLV-PIPE-64  CTRL-AES-ERRSLV-PIPE for the 64-bit held writes
                   (AWSIZE 3), on the m_axi pins, and at least two AW handshakes
                   at the slave side of the AES host isolate stage while W was
                   held
  CHK-AES-ERRSLV-PIPE-WR64  CHK-AES-ERRSLV-PIPE-WR for 64-bit held writes, each
                   covering two past-extent words
  CTRL-TRNG-PIPE   on s_axi: at least two reads accepted before the first R
                   with R stalled, the write counts of CTRL-AES-ERRSLV-PIPE,
                   AR and AW handshakes that carry the issued ID, address,
                   length 0 and size 2, in issue order, and the W handshakes of
                   CTRL-AES-ERRSLV-PIPE; at the TRNG port (tap PR-TRNG): the
                   AR and AW handshakes carry the issued window offsets, each
                   once and no other, so the DECERR comes from the port and
                   not from a decode ahead of it
  CHK-TRNG-PIPE-RD each held TRNG read answers DECERR with 0xBADCAB1E
  CHK-TRNG-PIPE-WR each held TRNG write answers DECERR; the bus monitor saw
                   one DECERR beat per TRNG access
"""

from __future__ import annotations

import re
from collections import Counter

import cocotb
import pyuvm
from cocotb.triggers import ReadOnly, RisingEdge, with_timeout
from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import RESP_CODE, expected_unbacked, sep_map_row
from env.sep_fabric_tap import start_taps, stop_taps
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import CRYPTO_CONCURRENT_READS
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from sep_reg_meta import AES, HMAC, KMAC, sym
from seq_lib.sep_abr_bus_seq import AbrBusWatch, BusRecord, SepAbrBus
from seq_lib.sep_aes_seq import SepAes
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_addr_handshake, take_handshake
from seq_lib.sep_axi_held_pipe_seq import HeldWrites, held_reads, held_writes
from seq_lib.sep_ext_sideband_seq import open_ext_window, sideband_access, sideband_pair
from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter
from seq_lib.sep_sram_inbound_burst_seq import capture_ax

SIZE_4B = 2
SIZE_8B = 3

# AXI read-response encoding (IHI 0022 A3.4.4).
RESP_OKAY = 0

# One entry per crypto host path named in hw/sys/sep/doc/crypto.adoc (integration layer)
# (OTBN, HMAC, AES, KMAC, ESRC, CSRNG, EDN), in that order. Each names an 8-byte
# aligned pair of 32-bit registers whose generated reset values are NOT both
# zero.
#
# The register choice is the point. A pair that reads zero compares 0 against 0,
# which a path that dropped the data entirely would also satisfy. Every pair
# below has a non-zero 64-bit value, and the lane-select paths have a non-zero
# low word (CHK-WIDE-NONVAC). KMAC and ESRC additionally have two distinct non-zero halves, so the
# representative floor can detect zeroing, duplication and swapping. Pairs with
# one zero or equal halves still grade exact re-beating on their own path, but
# do not claim every mutation class locally.
APERTURES = (
    ("otbn", "OTBN_STATUS_REG_ADDR"),
    ("hmac", "HMAC_CFG_REG_ADDR"),
    ("aes", "AES_CTRL_AUX_SHADOWED_REG_ADDR"),
    ("kmac", "KMAC_CFG_REGWEN_REG_ADDR"),
    ("esrc", "ENTROPY_SOURCE_COMPONENT_ID_REG_ADDR"),
    ("csrng", "CSRNG_INT_STATE_READ_ENABLE_REG_ADDR"),
    ("edn", "EDN_BOOT_INS_CMD_REG_ADDR"),
)

# The paths whose 64-bit port selects one 32-bit lane by address bit [2]
# (hw/ip/drbg/doc/architecture.adoc, "Bus Protocol Adaptation"). An 8-byte
# aligned 64-bit read carries the register at that address in bits [31:0] and
# zero in bits [63:32].
LANE_SELECT = frozenset({"csrng", "edn"})
WORD_MASK = 0xFFFF_FFFF
BEAT_MASK = 0xFFFF_FFFF_FFFF_FFFF

# At least this many apertures must have two non-zero and distinct halves, which
# makes zero/duplicate/swap mutations observable.
MIN_FULL_SENSITIVE_APERTURES = 2

# Concurrent-outstanding phase. Serial reads are answered by an otherwise idle
# host path, so they exercise one path however many are issued; only reads held
# in flight together can be answered with each other's data. The ids are
# distinct because a slave may legitimately order same-id reads behind one
# another, which would serialise the traffic and undo the concurrency.
#
# Eight-byte aligned entropy-source pairs, each with a different non-zero
# reset value in the generated map. Different values are what makes a
# cross-wired read visible: if the path returned another read's data the
# compare fails, where eight identical goldens would hide it.
OUTSTANDING_REGS = (
    "ENTROPY_SOURCE_COMPONENT_ID_REG_ADDR",
    "ENTROPY_SOURCE_FIFO_CTRL_REG_ADDR",
    "ENTROPY_SOURCE_HEALTH_TEST_CTRL_REG_ADDR",
    "ENTROPY_SOURCE_RING_OSC_ENABLE_REG_ADDR",
    "ENTROPY_SOURCE_DECORRELATOR_CTRL_REG_ADDR",
    "ENTROPY_SOURCE_GENERATOR_2_SAMPLE_CLK_CONFIG_REG_ADDR",
    "ENTROPY_SOURCE_GENERATOR_4_SAMPLE_CLK_CONFIG_REG_ADDR",
    "ENTROPY_SOURCE_ALERT_THRESHOLD_REG_ADDR",
)

# How many reads are held in flight. DV-owned (sep_spec_tables): the graded
# claim is that concurrent reads each return their own data, which holds at
# any depth, so no hardware slot count enters it.
OUTSTANDING_DEPTH = CRYPTO_CONCURRENT_READS

# A response must arrive within this window. Eight 64-bit reads on a 32-bit
# register bus settle in far fewer cycles; the cap stops a lost response
# spending the run timeout in one wait.
OUTSTANDING_TIMEOUT_NS = 20_000

# Sideband leg: one read-write register per host path, and the field of a
# shadowed register the leg flips.
SIDEBAND_REGS = (
    ("hmac", HMAC, "INTR_ENABLE"),
    ("kmac", KMAC, "INTR_ENABLE"),
    ("aes", AES, "CTRL_AUX_SHADOWED"),
)
AES_AUX_FIELD = "KEY_TOUCH_FORCES_RESEED"

# Held-response legs: how many accesses each phase holds outstanding. DV-owned;
# the graded claim is the response code of every access, which holds at any
# depth.
AES_PIPE_DEPTH = 3
TRNG_PIPE_DEPTH = 8
# One landed write moves IV_0..IV_3 (sw = rw,
# vendor/lowRISC/opentitan/overlay/regs/aes/regs/aes.rdl:39-46). CTRL_AUX_REGWEN
# is rw0c with reset 1 and no hardware access (aes.hjson CTRL_AUX_REGWEN,
# aes.rdl:128-136), so one write with bit 0 clear changes it whether or not AES
# is idle; the leg clears bit 0 of every held-write data word. The two shadowed
# registers need two writes and STATUS is read-only.
AES_IV = tuple(f"AES_IV_{i}__REG_ADDR" for i in range(4))
AES_LOCK = "AES_CTRL_AUX_REGWEN_REG_ADDR"
AES_LOCK_RESET = sym("AES_CTRL_AUX_REGWEN_REG_DEFAULT") & WORD_MASK
AES_SNAPSHOT = (
    "AES_CTRL_SHADOWED_REG_ADDR",
    "AES_CTRL_AUX_SHADOWED_REG_ADDR",
    "AES_STATUS_REG_ADDR",
    *AES_IV,
    AES_LOCK,
)
# Low word of the 8-byte aligned sw = rw pair IV_1/IV_2 (aes.rdl:39-46) that the
# 64-bit m_axi control write lands on.
AES_WIDE_PAIR = AES_IV[1]
# Registers one stray write with bit 0 clear always moves: the IV words hold odd
# values and CTRL_AUX_REGWEN its reset 1.
AES_ALIAS_TARGETS = (*AES_IV, AES_LOCK)
# Bit of iso_slv_aw_hs_probe_o for the AES host isolate stage.
ISO_AES_HOST = 1
BUS = "s_axi"
EXT_BUS = "m_axi"
# The reference-integration answer in the TRNG row note of the generated map
# (sep_memory_map.rdl:36).
TRNG_REF_NOTE = re.compile(r"the reference integration answers (\w+), (0x[0-9A-Fa-f]+) / (\w+)\.")


async def _ars_before_r() -> list[tuple[int, int, int, int]]:
    """(ARID, ARADDR, ARLEN, ARSIZE) of each AR handshake on ``s_axi`` before its first R.

    Sampled in ReadOnly after each clock edge. An AR on the same edge as the
    first R is not recorded, so the list holds only reads accepted while no
    response had yet been returned.
    """
    dut = cocotb.top
    arvalid, arready, rvalid, rready = (
        getattr(dut, f"s_axi_{s}") for s in ("arvalid", "arready", "rvalid", "rready")
    )
    fields = [getattr(dut, f"s_axi_{s}") for s in ("arid", "araddr", "arlen", "arsize")]
    accepted: list[tuple[int, int, int, int]] = []
    while True:
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        if rvalid.value == 1 and rready.value == 1:
            return accepted
        if arvalid.value == 1 and arready.value == 1:
            arid, addr, length, size = (int(f.value) for f in fields)
            accepted.append((arid, addr, length, size))


def _issued_ars(addrs: list[int]) -> list[tuple[int, int, int, int]]:
    """The AR of each issued 64-bit single-beat read, with its index as ARID."""
    return [(i, a, 0, SIZE_8B) for i, a in enumerate(addrs)]


class _AxPins:
    """The fields of each AR, AW and W handshake on ``bus`` until ``stop()``.

    (ID, ADDR, LEN, SIZE) on AR and AW, and (DATA, STRB, LAST) on W, with the
    data bytes that STRB leaves out read as 0. Sampled in ReadOnly after each
    clock edge. A field that holds X or Z is recorded as None.
    """

    FIELDS = {
        "ar": ("id", "addr", "len", "size"),
        "aw": ("id", "addr", "len", "size"),
        "w": ("data", "strb", "last"),
    }

    def __init__(self, bus: str) -> None:
        dut = cocotb.top
        self.seen: dict[str, list[tuple[int | None, ...]]] = {ch: [] for ch in self.FIELDS}
        self._sigs = {
            ch: [getattr(dut, f"{bus}_{ch}{s}") for s in ("valid", "ready", *fields)]
            for ch, fields in self.FIELDS.items()
        }
        self._task = cocotb.start_soon(self._run())

    def stop(self) -> None:
        self._task.cancel()

    async def _run(self) -> None:
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            for ch, (valid, ready, *fields) in self._sigs.items():
                if valid.value == 1 and ready.value == 1:
                    beat = [int(f.value) if f.value.is_resolvable else None for f in fields]
                    if ch == "w" and None not in beat[:2]:
                        beat[0] &= sum(0xFF << 8 * k for k in range(8) if beat[1] >> k & 1)
                    self.seen[ch].append(tuple(beat))


def _pins_txt(ch: str, beats: list[tuple[int | None, ...]]) -> str:
    """One ``id<n>:<addr>/len<n>/size<n>`` or ``<data>/strb<s>/last<n>`` item per handshake."""
    form, specs = (
        ("{}/strb{}/last{}", ("#018x", "#04x", "d"))
        if ch == "w"
        else ("id{}:{}/len{}/size{}", ("d", "#010x", "d", "d"))
    )
    return ",".join(
        form.format(*("X" if v is None else format(v, s) for v, s in zip(beat, specs, strict=True)))
        for beat in beats
    )


class _AesAwAhead:
    """AW handshakes at the AES host isolate stage before the first ``m_axi`` W handshake.

    The slave side of that stage is after the 64-to-32-bit converter, so the
    count is the write addresses the AES path holds ahead of their data.
    Sampled in ReadOnly after each clock edge. A sample that is not 0 or 1 is
    recorded and ``stop()`` raises.
    """

    def __init__(self) -> None:
        self.count = 0
        self._unknown: str | None = None
        self._task = cocotb.start_soon(self._run())

    def stop(self) -> int:
        self._task.cancel()
        if self._unknown is not None:
            raise AssertionError(f"CTRL-MISSING AES-ERRSLV-PIPE-64: {self._unknown}")
        return self.count

    async def _run(self) -> None:
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            wvalid, wready = str(dut.m_axi_wvalid.value), str(dut.m_axi_wready.value)
            aw = str(dut.iso_slv_aw_hs_probe_o.value)[-1 - ISO_AES_HOST]
            if any(b not in ("0", "1") for b in (wvalid, wready, aw)):
                self._unknown = (
                    f"m_axi WVALID={wvalid} WREADY={wready}, AES host stage AW handshake={aw}; "
                    "an unresolved sample cannot be counted"
                )
                return
            if wvalid == "1" and wready == "1":
                return
            self.count += aw == "1"


@pyuvm.test()
class sep_crypto_csr_wide_access_test(sep_base_test):
    """64-bit CSR reads across every crypto host path the spec names."""

    required_evidence = (
        "CHK-WIDE-SIDEBAND-WR",
        "CHK-WIDE-SIDEBAND-RD",
        "CHK-AES-ERRSLV-PIPE-WR",
        "CHK-AES-ERRSLV-PIPE-WR64",
        "CHK-TRNG-PIPE-RD",
        "CHK-TRNG-PIPE-WR",
    )

    async def run_scenario(self) -> None:
        await self.bring_up_no_cpu()
        self.compared: dict[str, int] = {}
        self.nonzero: list[str] = []
        self.full_sensitive: list[str] = []
        self.slots_spread: list[str] = []

        for name, symbol in APERTURES:
            await self._check_aperture(name, sym(symbol))

        await self._check_outstanding()

        # The same integrity claim at every other aperture, so concurrency is
        # graded on each host path rather than only at the entropy source. One
        # address per aperture -- the one the phase above already proved
        # readable -- because concurrency is a property of the reads in
        # flight, not of which address they target, and probing further
        # registers risks a refusal that this master's monitor treats as a
        # failure.
        for name, symbol in APERTURES:
            await self._spread_slots(name, sym(symbol))

        total = len(APERTURES)
        assert len(self.compared) == total, (
            f"CHK-WIDE-NONVAC FAIL: {len(self.compared)} of {total} apertures "
            f"compared ({', '.join(self.compared) or 'none'})"
        )
        zero = [name for name, _symbol in APERTURES if name not in self.nonzero]
        assert not zero, (
            f"CHK-WIDE-NONVAC FAIL: the golden reads zero at {', '.join(zero)}; the RDL "
            "reset value of every pair in the table is non-zero, and a compare of zero "
            "against zero passes even if the path returned nothing"
        )
        assert len(self.full_sensitive) >= MIN_FULL_SENSITIVE_APERTURES, (
            "CHK-WIDE-NONVAC FAIL: only "
            f"{len(self.full_sensitive)} aperture(s) had distinct non-zero halves "
            f"({', '.join(self.full_sensitive) or 'none'}), below the floor of "
            f"{MIN_FULL_SENSITIVE_APERTURES}; zeroing, duplicating or swapping a "
            "half would not be observable across the required representative set"
        )
        assert len(self.slots_spread) == total, (
            f"CHK-WIDE-NONVAC FAIL: the slot spread ran at "
            f"{len(self.slots_spread)} aperture(s), not all {total}, so the "
            "concurrency is ungraded at the rest"
        )
        self.logger.info(
            "CHK-WIDE-NONVAC PASS: %d of %d apertures compared a 64-bit read "
            "against its single-beat golden, %d of them against a non-zero value; "
            "%d with distinct non-zero halves",
            len(self.compared),
            total,
            len(self.nonzero),
            len(self.full_sensitive),
        )

        rng = SepSeededRng(self.random_seed())
        await self._sideband_leg(rng)
        await self._aes_errslv_pipe(rng)
        await self._trng_pipe(rng)

    async def _check_outstanding(self) -> None:
        """Eight concurrent 64-bit reads, distinct ids, distinct addresses.

        Serial reads are answered by an otherwise idle host path, so this is
        the only shape that can show one read being answered with another
        read's data.
        """
        addrs = [sym(n) for n in OUTSTANDING_REGS]
        golden = [await self._rd(a, SIZE_4B) & WORD_MASK for a in addrs]
        golden_hi = [await self._rd(a + 4, SIZE_4B) & WORD_MASK for a in addrs]
        want = [(h << 32) | lo for lo, h in zip(golden, golden_hi)]

        distinct = len(set(want))
        assert distinct == len(addrs), (
            f"CHK-WIDE-OUTSTANDING FAIL: the {len(addrs)} pairs read {distinct} distinct "
            f"value(s) ({' '.join(f'0x{v:016x}' for v in want)}); their RDL reset values "
            "all differ, and two equal goldens hide a slot returning another slot's data"
        )

        # Non-blocking: every AR is presented before any R is consumed, so
        # all eight reads are in flight together. Awaiting each read in turn would retire
        # it before the next is issued, leaving nothing concurrent.
        axi = self.env.axi_agent.driver.axi
        inflight = cocotb.start_soon(_ars_before_r())
        events = [
            axi.init_read(address=a, length=8, size=SIZE_8B, arid=i) for i, a in enumerate(addrs)
        ]

        for i, (ev, addr, exp) in enumerate(zip(events, addrs, want)):
            await with_timeout(ev.wait(), OUTSTANDING_TIMEOUT_NS, "ns")
            # worst_resp, not int(resp or 0): an unreadable response must not
            # coerce to OKAY and let the check pass on a measurement that was
            # never taken. It returns RESP_TIMEOUT when nothing is readable.
            code = worst_resp(getattr(ev.data, "resp", None))
            assert code == RESP_OKAY, (
                f"CHK-WIDE-OUTSTANDING FAIL: outstanding read id={i} "
                f"@0x{addr:08x} returned resp={code}, expected OKAY"
            )
            raw = getattr(ev.data, "data", None)
            got = (
                int.from_bytes(bytes(raw), "little")
                if isinstance(raw, (bytes, bytearray))
                else int(raw)
            ) & BEAT_MASK
            assert got == exp, (
                f"CHK-WIDE-OUTSTANDING FAIL: outstanding read id={i} "
                f"@0x{addr:08x} returned 0x{got:016x}, but the same words read "
                f"32 bits at a time are 0x{exp:016x}. With eight reads in flight "
                "the path returned data that is not this transaction's."
            )
        accepted = take_handshake(inflight) or []
        issued = _issued_ars(addrs)
        assert sorted(accepted) == issued, (
            f"CHK-WIDE-OUTSTANDING FAIL: before the first R, s_axi accepted the ARs "
            f"{self._ars_txt(accepted)}, not the {len(issued)} issued reads "
            f"{self._ars_txt(issued)}"
        )

        self.logger.info(
            "CHK-WIDE-OUTSTANDING PASS: %d concurrent 64-bit reads (%d ARs accepted "
            "before the first R, arlen=%s arsize=%s), distinct ids, each returned its "
            "own data (%d distinct values across the set)",
            len(addrs),
            len(accepted),
            sorted({ar[2] for ar in accepted}),
            sorted({ar[3] for ar in accepted}),
            distinct,
        )

    async def _spread_slots(self, name: str, addr: int) -> None:
        """Hold several 64-bit reads of one address in flight, distinct ids.

        Integrity under concurrency, carried to every host path in the table:
        each read must return the whole-beat golden of that path's contract
        (both words, or ``{32'h0, low}`` at CSRNG and EDN), so an aperture answering a
        concurrent read with zeros fails. A cross-wire between
        concurrent reads is not visible here, because every id reads the same
        word -- the entropy-source phase owns that case with distinct addresses.
        """
        lo = await self._rd(addr, SIZE_4B) & WORD_MASK
        hi = await self._rd(addr + 4, SIZE_4B) & WORD_MASK
        lane = name in LANE_SELECT
        want = lo if lane else (hi << 32) | lo

        axi = self.env.axi_agent.driver.axi
        inflight = cocotb.start_soon(_ars_before_r())
        events = [
            axi.init_read(address=addr, length=8, size=SIZE_8B, arid=i)
            for i in range(OUTSTANDING_DEPTH)
        ]
        for i, ev in enumerate(events):
            await with_timeout(ev.wait(), OUTSTANDING_TIMEOUT_NS, "ns")
            # worst_resp, not int(resp or 0): an unreadable response must not
            # coerce to OKAY and let the check pass on a measurement that was
            # never taken. It returns RESP_TIMEOUT when nothing is readable.
            code = worst_resp(getattr(ev.data, "resp", None))
            assert code == RESP_OKAY, (
                f"CHK-WIDE-SLOTS FAIL [{name}]: outstanding read id={i} "
                f"@0x{addr:08x} returned resp={code}, expected OKAY"
            )
            raw = getattr(ev.data, "data", None)
            got = (
                int.from_bytes(bytes(raw), "little")
                if isinstance(raw, (bytes, bytearray))
                else int(raw)
            ) & BEAT_MASK
            assert got == want, (
                f"CHK-WIDE-SLOTS FAIL [{name}]: outstanding read id={i} "
                f"@0x{addr:08x} returned 0x{got:016x}, expected 0x{want:016x} "
                f"from the single-beat golden (low=0x{lo:08x} high=0x{hi:08x})"
            )
        accepted = take_handshake(inflight) or []
        issued = _issued_ars([addr] * OUTSTANDING_DEPTH)
        assert sorted(accepted) == issued, (
            f"CHK-WIDE-SLOTS FAIL [{name}]: before the first R, s_axi accepted the ARs "
            f"{self._ars_txt(accepted)}, not the {len(issued)} issued reads "
            f"{self._ars_txt(issued)}"
        )
        self.slots_spread.append(name)
        self.logger.info(
            "CHK-WIDE-SLOTS PASS [%s]: %d concurrent 64-bit reads (%d ARs accepted "
            "before the first R, arlen=%s arsize=%s), distinct ids, each returned the "
            "whole beat 0x%016x (low=0x%08x high=0x%08x)",
            name,
            OUTSTANDING_DEPTH,
            len(accepted),
            sorted({ar[2] for ar in accepted}),
            sorted({ar[3] for ar in accepted}),
            want,
            lo,
            hi,
        )

    async def _rd(self, addr: int, size: int) -> int:
        seq = SepAxiAccessSeq("wide_rd", op=SepAxiOp.READ, addr=addr, length=1 << size, size=size)
        await self.start_seq(seq)
        assert seq.resp_ok, (
            f"read @0x{addr:08x} size={size} returned resp={seq.resp_code}, expected OKAY"
        )
        return seq.rdata

    async def _wr(self, addr: int, data: int) -> None:
        seq = SepAxiAccessSeq("wide_wr", op=SepAxiOp.WRITE, addr=addr, wdata=data, size=SIZE_4B)
        await self.start_seq(seq)
        assert seq.resp_ok, f"write @0x{addr:08x} returned resp={seq.resp_code}, expected OKAY"

    async def _rd_wide(
        self, addr: int, length: int = 8, size: int = SIZE_8B
    ) -> tuple[int, int, dict[str, int] | None]:
        """One read the caller grades: (RRESP, whole beat, presented AR or None)."""
        ar = cocotb.start_soon(capture_addr_handshake("ar"))
        seq = SepAxiAccessSeq(
            "wide_rd",
            op=SepAxiOp.READ,
            addr=addr,
            length=length,
            size=size,
            allow_ungraded_read_resp=True,
        )
        await self.start_seq(seq)
        return seq.resp_code, seq.rdata & BEAT_MASK, take_handshake(ar)

    def _grade(self, ok: bool, msg: str) -> None:
        """Close the owner window first, then fail the leaf."""
        if not ok:
            close_graded_window(self.logger)
            raise AssertionError(msg)

    @staticmethod
    def _ar_ok(ar: dict[str, int] | None, base: int) -> bool:
        return ar is not None and ar["addr"] == base and ar["len"] == 0 and ar["size"] == SIZE_8B

    @staticmethod
    def _ars_txt(ars: list[tuple[int, int, int, int]]) -> str:
        return "[" + " ".join(f"id{i}:0x{a:08x}/len{n}/size{s}" for i, a, n, s in ars) + "]"

    @staticmethod
    def _ar_txt(ar: dict[str, int] | None) -> str:
        if ar is None:
            return "AR not seen"
        return f"AR addr=0x{ar['addr']:08x} len={ar['len']} size={ar['size']}"

    async def _check_aperture(self, name: str, base: int) -> None:
        lo_a = await self._rd(base, SIZE_4B) & WORD_MASK
        hi_a = await self._rd(base + 4, SIZE_4B) & WORD_MASK
        lo_b = await self._rd(base, SIZE_4B) & WORD_MASK
        hi_b = await self._rd(base + 4, SIZE_4B) & WORD_MASK

        assert lo_a == lo_b and hi_a == hi_b, (
            f"CHK-WIDE-NONVAC FAIL [{name}] @0x{base:08x}: the words changed between "
            f"two single-beat reads (low 0x{lo_a:08x}->0x{lo_b:08x}, high "
            f"0x{hi_a:08x}->0x{hi_b:08x}), so this path has no stable comparand "
            "and would go uncompared"
        )

        lane = name in LANE_SELECT
        if lane:
            self._check_neighbour(name, base, lo_b, hi_b)

        open_graded_window(type(self).__name__, self.logger)
        try:
            code, wide, ar = await self._rd_wide(base)
            if lane:
                self._check_lane(name, base, code, wide, ar, lo_b, hi_b)
            else:
                self._check_split(name, base, code, wide, ar, lo_b, hi_b)
            # The window spans the clock edge of the sampled R handshake.
            await RisingEdge(cocotb.top.clk_i)
        finally:
            close_graded_window(self.logger)

    def _check_split(
        self,
        name: str,
        base: int,
        code: int,
        wide: int,
        ar: dict[str, int] | None,
        lo_b: int,
        hi_b: int,
    ) -> None:
        """CHK-WIDE-SPLIT: the 64-bit read equals the two 32-bit reads of its words."""
        golden = (hi_b << 32) | lo_b
        self._grade(
            code == RESP_OKAY and self._ar_ok(ar, base) and wide == golden,
            f"CHK-WIDE-SPLIT FAIL [{name}] @0x{base:08x}: the 64-bit read returned "
            f"resp={code} 0x{wide:016x} ({self._ar_txt(ar)}), but the same two words "
            f"read 32 bits at a time are 0x{golden:016x} (low=0x{lo_b:08x} "
            f"high=0x{hi_b:08x}); expected OKAY and AR len=0 size={SIZE_8B}. The host "
            "path changed the data of a 64-bit read.",
        )
        self.compared[name] = 2
        if golden:
            self.nonzero.append(name)
        if lo_b and hi_b and lo_b != hi_b:
            self.full_sensitive.append(name)
        self.logger.info(
            "CHK-WIDE-SPLIT PASS [%s]: 64-bit read resp=%d 0x%016x (%s) matches its two "
            "32-bit reads (low=0x%08x high=0x%08x full-sensitive=%d)",
            name,
            code,
            wide,
            self._ar_txt(ar),
            lo_b,
            hi_b,
            int(bool(lo_b and hi_b and lo_b != hi_b)),
        )

    def _check_neighbour(self, name: str, base: int, lo: int, hi: int) -> None:
        """CTRL-WIDE-LANE-NEIGHBOUR: both lanes of the granule read non-zero."""
        assert lo and hi, (
            f"CTRL-WIDE-LANE-NEIGHBOUR FAIL [{name}] @0x{base:08x}: the 32-bit reads "
            f"are low=0x{lo:08x} high=0x{hi:08x}; with a zero word, a lane adapter "
            "that returned nothing or leaked the other lane would compare equal"
        )
        self.logger.info(
            "CTRL-WIDE-LANE-NEIGHBOUR PASS [%s] @0x%08x: low=0x%08x, other lane "
            "high=0x%08x non-zero",
            name,
            base,
            lo,
            hi,
        )

    def _check_lane(
        self,
        name: str,
        base: int,
        code: int,
        wide: int,
        ar: dict[str, int] | None,
        lo: int,
        hi: int,
    ) -> None:
        """CHK-WIDE-LANE: the lane adapter returns the whole beat {32'h0, register}."""
        want = lo
        self._grade(
            code == RESP_OKAY and self._ar_ok(ar, base) and wide == want,
            f"CHK-WIDE-LANE FAIL [{name}] @0x{base:08x}: the 64-bit read returned "
            f"resp={code} 0x{wide:016x} ({self._ar_txt(ar)}); bits [63:32]="
            f"0x{wide >> 32:08x} bits [31:0]=0x{wide & WORD_MASK:08x}. Expected OKAY, "
            f"AR len=0 size={SIZE_8B} and the whole beat 0x{want:016x}: the 32-bit "
            f"register 0x{lo:08x} in bits [31:0] and zero in bits [63:32], where the "
            f"other lane holds 0x{hi:08x}.",
        )
        self.compared[name] = 1
        self.nonzero.append(name)
        self.logger.info(
            "CHK-WIDE-LANE PASS [%s]: 64-bit read resp=%d 0x%016x (%s) is the whole "
            "beat {32'h0, 0x%08x}; bits [63:32]=0x%08x while the other lane holds "
            "0x%08x",
            name,
            code,
            wide,
            self._ar_txt(ar),
            lo,
            wide >> 32,
            hi,
        )

    async def _sideband_leg(self, rng: SepSeededRng) -> None:
        """Seeded AW/W/AR sideband from m_axi into HMAC, KMAC and AES."""
        sets = {
            n: (sideband_pair(rng, write=True), sideband_pair(rng, write=False))
            for n, _b, _r in SIDEBAND_REGS
        }
        addrs = [blk.addr(reg) for _n, blk, reg in SIDEBAND_REGS]
        entry = {a: await self._rd(a, SIZE_4B) & WORD_MASK for a in addrs}
        plan: list[tuple[str, int, list[int]]] = []
        for (name, blk, reg), addr in zip(SIDEBAND_REGS, addrs, strict=True):
            if blk is AES:
                value = entry[addr] ^ blk.field_mask(reg, AES_AUX_FIELD)
                plan.append((name, addr, [value, value]))
                continue
            # Neither value is zero, the data of a path that answers zeros.
            mask = blk.mask(reg)
            v_a = 0
            while v_a in (0, mask, entry[addr] & mask):
                v_a = rng.getrandbits(32) & mask
            keep = entry[addr] & ~mask
            plan.append((name, addr, [keep | v_a, keep | (~v_a & mask)]))
        self.logger.info(
            "sideband leg: %s",
            " | ".join(
                f"{n} 0x{a:08x} entry=0x{entry[a]:08x} wdata={[hex(v) for v in vs]} "
                f"aw={sets[n][0]} ar={sets[n][1]}"
                for n, a, vs in plan
            ),
        )

        await open_ext_window(self, min(addrs), max(addrs) + 3, write=True)
        lines: list[str] = []
        entry_reads: list = []
        n_rd = 0
        try:
            for name, addr, values in plan:
                wr_sets, rd_sets = sets[name]
                writes: list = []
                reads: list = []
                if values[0] == values[1]:
                    # The update writes 0, so reads of the non-zero entry value come first.
                    for sb in rd_sets:
                        rd = await self._sideband_one("rd", addr, sb)
                        if rd.rdata != entry[addr] or not entry[addr]:
                            raise AssertionError(
                                f"CHK-WIDE-SIDEBAND-RD FAIL: {name} {rd.describe()} before the "
                                f"writes, expected the entry value 0x{entry[addr]:08x}, non-zero"
                            )
                        entry_reads.append(rd)
                    # Shadowed: both writes form one update, then both reads.
                    for sb, value in zip(wr_sets, values, strict=True):
                        writes.append(await self._sideband_one("wr", addr, sb, value))
                    for sb in rd_sets:
                        reads.append(await self._sideband_one("rd", addr, sb))
                else:
                    for wsb, rsb, value in zip(wr_sets, rd_sets, values, strict=True):
                        writes.append(await self._sideband_one("wr", addr, wsb, value))
                        reads.append(await self._sideband_one("rd", addr, rsb))
                for wr, rd, want in zip(writes, reads, values, strict=True):
                    if rd.rdata != want:
                        raise AssertionError(
                            f"CHK-WIDE-SIDEBAND-WR FAIL: {name} {wr.describe()}; then "
                            f"{rd.describe()}, expected 0x{want:08x}"
                        )
                n_rd += len(reads)
                lines.append(f"{name} " + " ; ".join(a.describe() for a in (*writes, *reads)))
        finally:
            await SepInboundFilter(self).disable_all()

        for name, addr, values in plan:
            await self._wr(addr, entry[addr])
            if values[0] == values[1]:
                await self._wr(addr, entry[addr])
            got = await self._rd(addr, SIZE_4B) & WORD_MASK
            assert got == entry[addr], (
                f"{name} 0x{addr:08x} restore read 0x{got:08x}, expected 0x{entry[addr]:08x}"
            )

        n_wr = 2 * len(plan)
        n_rd += len(entry_reads)
        self.logger.info(
            "CTRL-WIDE-SIDEBAND seen: %d writes and %d reads carried the issued address, "
            "length 0, size 2 and the drawn fields at the m_axi handshake",
            n_wr,
            n_rd,
        )
        self.logger.info(
            "CHK-WIDE-SIDEBAND-WR PASS: %d writes with complementary sideband sets answered "
            "OKAY and each register read back the value written: %s",
            n_wr,
            " | ".join(lines),
        )
        self.logger.info(
            "CHK-WIDE-SIDEBAND-RD PASS: %d reads with complementary sideband sets answered OKAY; "
            "before the AES writes %d of them returned the non-zero entry value: %s",
            n_rd,
            len(entry_reads),
            " ; ".join(a.describe() for a in entry_reads),
        )

    async def _sideband_one(self, op: str, addr: int, sb: dict[str, int], wdata: int = 0):
        """One m_axi access; CTRL-WIDE-SIDEBAND and its response check."""
        acc = await sideband_access(self, op, addr, sb, wdata=wdata)
        miss = acc.missing()
        if miss is not None:
            raise AssertionError(f"CTRL-MISSING WIDE-SIDEBAND: {miss}")
        if acc.resp != RESP_OKAY:
            tag = "CHK-WIDE-SIDEBAND-WR" if op == "wr" else "CHK-WIDE-SIDEBAND-RD"
            raise AssertionError(
                f"{tag} FAIL: {acc.describe()}, expected OKAY (crypto.adoc:178-181 refuses only "
                "a non-zero AxLEN; the filter matches only NS and the source ID)"
            )
        return acc

    async def _held(
        self,
        tag: str,
        reads: list[tuple[int, int]],
        writes: list[tuple[int, int, int]],
        wsize: int = SIZE_4B,
        bus: str = BUS,
    ) -> tuple[BusRecord, list, HeldWrites, str]:
        """32-bit ``reads`` with R held, then ``wsize`` ``writes`` with W and B held, on ``bus``.

        The AR, AW and W handshakes on the pins must be the issued accesses, each
        once and no other, in issue order; else CTRL-MISSING ``tag``. The last
        item returned is their text for the CTRL line.
        """
        drv = SepAbrBus(self).driver(bus)
        watch = AbrBusWatch((bus,))
        rec = watch.rec[bus]
        pins = _AxPins(bus)
        watch.start()
        try:
            rd_evs = await held_reads(drv, rec, reads, length=4, size=SIZE_4B) if reads else []
            wr = await held_writes(
                drv,
                rec,
                bus,
                [(a, i, d.to_bytes(1 << wsize, "little")) for a, i, d in writes],
                size=wsize,
            )
        finally:
            watch.stop()
            pins.stop()
        strb = (1 << (1 << wsize)) - 1
        issued = {
            "ar": [(i, a, 0, SIZE_4B) for a, i in reads],
            "aw": [(i, a, 0, wsize) for a, i, _d in writes],
            "w": [(d << 8 * (a % 8), strb << a % 8, 1) for a, _i, d in writes],
        }
        for ch, want in issued.items():
            got = pins.seen[ch]
            if got != want:
                raise AssertionError(
                    f"CTRL-MISSING {tag}: {bus} {ch} handshakes [{_pins_txt(ch, got)}], "
                    f"issued [{_pins_txt(ch, want)}]"
                )
        pins_txt = " ".join(
            f"{bus}_{ch}=[{_pins_txt(ch, got)}]" for ch, got in pins.seen.items() if got
        )
        return rec, rd_evs, wr, pins_txt

    @staticmethod
    def _held_ctrl(
        tag: str, rec: BusRecord, wr: HeldWrites, *, reads: bool, aw_ahead: int | None = None
    ) -> str:
        """CTRL-<tag>: the holds kept requests outstanding with the responses stalled.

        ``aw_ahead`` is the AES host stage count of ``_AesAwAhead``, required to
        reach two when given.
        """
        ctrl = (
            f"ar_before_first_r={rec.ar_before_first_r} r_stall_clocks={rec.r_stall_cycles} "
            f"max_rd_outstanding={rec.max_rd_outstanding} aw_in_w_hold={wr.aw_in_w_hold} "
            f"w_in_w_hold={wr.w_in_w_hold} max_wr_outstanding={rec.max_wr_outstanding} "
            f"wr_in_b_hold={wr.wr_in_b_hold} b_stall_clocks={rec.b_stall_cycles}"
        )
        if aw_ahead is not None:
            ctrl += f" aes_host_aw_in_w_hold={aw_ahead}"
        rd_ok = not reads or (rec.ar_before_first_r >= 2 and rec.r_stall_cycles > 0)
        wr_ok = (
            wr.aw_in_w_hold >= 1
            and wr.w_in_w_hold == 0
            and wr.wr_in_b_hold >= 2
            and rec.b_stall_cycles > 0
            and (aw_ahead is None or aw_ahead >= 2)
        )
        if not (rd_ok and wr_ok):
            raise AssertionError(
                f"CTRL-MISSING {tag}: {ctrl}; expected "
                + ("at least two reads accepted before the first R with R held, " if reads else "")
                + "at least one AW and no W handshake while W was held, and at least two "
                "writes outstanding at the end of the B hold with B stalled"
                + (
                    ""
                    if aw_ahead is None
                    else ", and at least two AW handshakes at the AES host stage while W was held"
                )
            )
        return ctrl

    @staticmethod
    def _resp(ev) -> int:
        return worst_resp(getattr(ev.data, "resp", None)) if ev.is_set() else -1

    async def _aes_errslv_pipe(self, rng: SepSeededRng) -> None:
        """Held 32-bit, then 64-bit, writes past the AES register map."""
        row = sep_map_row(sym("AES_REG_MAP_BASE_ADDR"))
        snap = [sym(n) for n in AES_SNAPSHOT]
        iv_addrs = [sym(n) for n in AES_IV]
        await self.bring_up_entropy(strict=True, score_km=False, score_sinks={"aes": "observe"})
        try:
            await SepAes(self).wait_idle("errslv-entry")
        except AssertionError as e:
            raise AssertionError(f"GUARD-AES-IDLE FAIL: {e}") from e
        self.logger.info("GUARD-AES-IDLE seen: STATUS.IDLE=1")
        iv_entry = [await self._rd(a, SIZE_4B) & WORD_MASK for a in iv_addrs]
        for wsize, tag, bus in ((SIZE_4B, "", BUS), (SIZE_8B, "64", EXT_BUS)):
            step = 1 << wsize
            first = -(-row.past_from // step) * step
            slots = (row.end + 1 - first) // step
            bit0 = sum(1 << (32 * k) for k in range(step // 4))
            # A write that also lands at its offset modulo the AES extent moves
            # a graded register only from an address above one, so one of the
            # writes covers such a word.
            span = row.past_from - row.base
            graded = {sym(n) - row.base: n for n in AES_ALIAS_TARGETS}
            aliased = rng.randrange(AES_PIPE_DEPTH)
            alias = (
                row.base
                + rng.choice(list(graded))
                + span * rng.randrange(1, (row.end + 1 - row.base) // span)
            )
            writes = [
                (
                    alias // step * step if i == aliased else first + step * rng.randrange(slots),
                    i,
                    rng.getrandbits(8 * step) & ~bit0,
                )
                for i in range(AES_PIPE_DEPTH)
            ]
            targets = [
                f"{graded[(w - row.base) % span]}@0x{w:08x}/id{i}"
                for a, i, _d in writes
                for w in range(a, a + step, 4)
                if w >= row.past_from and (w - row.base) % span in graded
            ]
            exp = [
                [expected_unbacked(w, "w") for w in range(a, a + step, 4)] for a, _i, _d in writes
            ]
            # Seeded values read back prove the writes landed. AES takes them
            # only when idle, which GUARD-AES-IDLE established
            # (vendor/lowRISC/opentitan/overlay/regs/aes/regs/aes.rdl:39-46,
            # vendor/lowRISC/opentitan/upstream/hw/ip/aes/data/aes.hjson:546).
            iv = [rng.getrandbits(32) | 1 for _ in iv_addrs]
            for a, v in zip(iv_addrs, iv, strict=True):
                await self._wr(a, v)
            data_words = [
                (d >> (32 * k)) & WORD_MASK for _a, _i, d in writes for k in range(step // 4)
            ]
            before = [await self._rd(a, SIZE_4B) & WORD_MASK for a in snap]
            lock_got = before[AES_SNAPSHOT.index(AES_LOCK)]
            seed_line = (
                f"CTRL_AUX_REGWEN=0x{lock_got:08x}/0x{AES_LOCK_RESET:08x} "
                f"data_bit0={sorted({w & 1 for w in data_words})} "
                f"alias_targets={','.join(targets) or 'none'}"
            )
            if (
                not targets
                or lock_got != AES_LOCK_RESET
                or AES_LOCK_RESET & 1 == 0
                or any(w & 1 for w in data_words)
            ):
                self.logger.error("CTRL-MISSING AES-ERRSLV-SEED%s: %s", tag, seed_line)
                raise AssertionError(f"CTRL-MISSING AES-ERRSLV-SEED{tag}: {seed_line}")
            self.logger.info("CTRL-AES-ERRSLV-SEED%s seen: read/reset %s", tag, seed_line)
            iv_at = AES_SNAPSHOT.index(AES_IV[0])
            iv_got = before[iv_at : iv_at + len(AES_IV)]
            if iv_got != iv:
                raise AssertionError(
                    "CTRL-MISSING AES-IV-PRIME: IV_0..IV_3 read "
                    + " ".join(f"0x{v:08x}" for v in iv_got)
                    + ", wrote "
                    + " ".join(f"0x{v:08x}" for v in iv)
                )
            self.logger.info(
                "CTRL-AES-IV-PRIME seen: IV_0..IV_3 hold %s before the held writes",
                " ".join(f"0x{v:08x}" for v in iv),
            )
            self.logger.info(
                "AES held %d-bit writes from %s: %s",
                8 * step,
                bus,
                " ".join(f"0x{a:08x}/id{i}/0x{d:0{2 * step}x}" for a, i, d in writes),
            )
            if bus == EXT_BUS:
                await open_ext_window(self, sym(AES_WIDE_PAIR), row.end, write=True)
            ctrl_tag = "AES-ERRSLV-PIPE" + (f"-{tag}" if tag else "")
            aw_ahead = None
            try:
                if bus == EXT_BUS:
                    await self._aes_wide_write_ctrl(rng, before)
                    ahead = _AesAwAhead()
                rec, _rd, wr, pins_txt = await self._held(ctrl_tag, [], writes, wsize, bus)
                if bus == EXT_BUS:
                    aw_ahead = ahead.stop()
            finally:
                if bus == EXT_BUS:
                    await SepInboundFilter(self).disable_all()
            ctrl = self._held_ctrl(ctrl_tag, rec, wr, reads=False, aw_ahead=aw_ahead)
            self.logger.info("CTRL-%s seen: %s %s", ctrl_tag, ctrl, pins_txt)

            after = [await self._rd(a, SIZE_4B) & WORD_MASK for a in snap]
            fails = [
                f"write 0x{a:08x} id={i}: resp={self._resp(ev)}, the map states "
                + ", ".join(f"{e.cell} ({e.column})" for e in es)
                for (a, i, _d), es, ev in zip(writes, exp, wr.evs, strict=True)
                if any(e.column != "Past Extent" or self._resp(ev) != e.resp for e in es)
            ]
            fails += [
                f"{n} 0x{b:08x} -> 0x{x:08x}"
                for n, b, x in zip(AES_SNAPSHOT, before, after, strict=True)
                if b != x
            ]
            if fails:
                raise AssertionError(f"CHK-AES-ERRSLV-PIPE-WR{tag} FAIL: " + "; ".join(fails))
            self.logger.info(
                "CHK-AES-ERRSLV-PIPE-WR%s PASS: %d %d-bit writes from %s past the AES map, at least two "
                "outstanding with W then B held, each answered %s (Past Extent); CTRL_SHADOWED, "
                "CTRL_AUX_SHADOWED, STATUS, IV_0..IV_3 and CTRL_AUX_REGWEN unchanged (%s)",
                tag,
                len(writes),
                8 * step,
                bus,
                exp[0][0].cell,
                " ".join(f"0x{v:08x}" for v in after),
            )
        for a, v in zip(iv_addrs, iv_entry, strict=True):
            await self._wr(a, v)

    async def _aes_wide_write_ctrl(self, rng: SepSeededRng, before: list[int]) -> None:
        """CTRL-AES-WIDE-WR64: one 64-bit m_axi write lands on AES IV_1/IV_2.

        Each half differs from the other and from the value the pair holds, so
        a dropped, refused, swapped or half-landed write shows in the readback.
        ``before`` takes the new pair values, so the held writes that follow are
        graded against them.
        """
        lo_at = AES_SNAPSHOT.index(AES_WIDE_PAIR)
        held = before[lo_at : lo_at + 2]
        halves: list[int] = []
        while len(halves) < 2:
            v = rng.getrandbits(32) | 1
            if v not in held and v not in halves:
                halves.append(v)
        lo, hi = halves
        addr = sym(AES_WIDE_PAIR)
        aw_task = cocotb.start_soon(capture_ax("aw", EXT_BUS))
        seq = SepAxiAccessSeq(
            "aes_wide_wr",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=(hi << 32) | lo,
            length=8,
            size=SIZE_8B,
            allow_unverified_write_resp=True,
        )
        await self.start_ext_seq(seq)
        aw = take_handshake(aw_task)
        got = [await self._rd(addr + 4 * i, SIZE_4B) & WORD_MASK for i in range(2)]
        aw_txt = (
            "AW not seen"
            if aw is None
            else f"AW addr=0x{aw['addr']:08x} len={aw['len']} size={aw['size']}"
        )
        ok = (
            seq.resp_code == RESP_OKAY
            and aw is not None
            and (aw["addr"], aw["len"], aw["size"]) == (addr, 0, SIZE_8B)
            and got == [lo, hi]
        )
        if not ok:
            raise AssertionError(
                f"CTRL-MISSING AES-WIDE-WR64: {EXT_BUS} write 0x{addr:08x} "
                f"<- 0x{hi:08x}_{lo:08x} answered resp={seq.resp_code} ({aw_txt}); "
                f"IV_1/IV_2 read 0x{got[0]:08x} 0x{got[1]:08x}, expected OKAY, AW len=0 "
                f"size={SIZE_8B} and readback 0x{lo:08x} 0x{hi:08x} (aes.rdl:39-46)"
            )
        before[lo_at : lo_at + 2] = got
        self.logger.info(
            "CTRL-AES-WIDE-WR64 seen: %s write 0x%08x <- 0x%08x_%08x answered OKAY (%s); "
            "IV_1=0x%08x IV_2=0x%08x read back from %s, primed 0x%08x 0x%08x",
            EXT_BUS,
            addr,
            hi,
            lo,
            aw_txt,
            got[0],
            got[1],
            BUS,
            held[0],
            held[1],
        )

    async def _trng_pipe(self, rng: SepSeededRng) -> None:
        """Held 32-bit reads and writes in the TRNG window."""
        row = sep_map_row(sym("TRNG_REG_MAP_BASE_ADDR"))
        note = TRNG_REF_NOTE.search(row.hole.text if row.hole else "")
        if note is None:
            raise ValueError(f"TRNG row gives no reference-integration answer: {row.hole}")
        want_r, want_data, want_b = RESP_CODE[note[1]], int(note[2], 16), RESP_CODE[note[3]]
        words = (row.end + 1 - row.base) // 4
        reads = [(row.base + 4 * rng.randrange(words), i) for i in range(TRNG_PIPE_DEPTH)]
        writes = [
            (row.base + 4 * rng.randrange(words), i, rng.getrandbits(32))
            for i in range(TRNG_PIPE_DEPTH)
        ]
        self.logger.info(
            "TRNG held reads: %s | writes: %s",
            " ".join(f"0x{a:08x}/id{i}" for a, i in reads),
            " ".join(f"0x{a:08x}/id{i}/0x{d:08x}" for a, i, d in writes),
        )
        mon = self.env.axi_monitor
        n_err = len(reads) + len(writes)
        seen0 = mon.expected_decerr_seen
        mon.arm_expected_decerr(n_err)
        taps = start_taps("PR-TRNG")
        port = taps["PR-TRNG"]
        mark = port.mark()
        try:
            rec, rd_evs, wr, pins_txt = await self._held("TRNG-PIPE", reads, writes)
        finally:
            seen = mon.expected_decerr_seen - seen0
            mon.release_expected_decerr(n_err - seen)
            await stop_taps(taps)
        ctrl = self._held_ctrl("TRNG-PIPE", rec, wr, reads=True)
        # An error slave ahead of the port answers the same code and data, so the
        # port handshakes show where the accesses went. The offsets compare as a
        # multiset: the IDs differ, so no text orders them at the port.
        off = row.end - row.base
        for ch, issued in (("ar", [a for a, _i in reads]), ("aw", [a for a, _i, _d in writes])):
            got = [None if a is None else a & off for a in port.addrs(mark, ch)]
            want = [a & off for a in issued]
            txt = ",".join("X" if o is None else f"0x{o:03x}" for o in got)
            if Counter(got) != Counter(want):
                raise AssertionError(
                    f"CTRL-MISSING TRNG-PIPE: TRNG port {ch} offsets [{txt}], issued "
                    f"[{','.join(f'0x{o:03x}' for o in want)}]"
                )
            ctrl += f" port_{ch}={len(got)} port_{ch}_offsets={txt}"
        self.logger.info("CTRL-TRNG-PIPE seen: %s %s", ctrl, pins_txt)

        fails = []
        for (addr, aid), ev in zip(reads, rd_evs, strict=True):
            data = int.from_bytes(bytes(ev.data.data), "little") if ev.is_set() else None
            if self._resp(ev) != want_r or data != want_data:
                fails.append(f"read 0x{addr:08x} id={aid}: resp={self._resp(ev)} data={data}")
        if fails:
            raise AssertionError(
                f"CHK-TRNG-PIPE-RD FAIL: {'; '.join(fails)}; the reference integration "
                f"answers resp={want_r} 0x{want_data:08x} (sep_memory_map.rdl:36)"
            )
        self.logger.info(
            "CHK-TRNG-PIPE-RD PASS: %d reads in the TRNG window, at least two outstanding with "
            "R held, each answered %s with 0x%08x",
            len(reads),
            note[1],
            want_data,
        )

        fails = [
            f"write 0x{a:08x} id={i}: resp={self._resp(ev)}"
            for (a, i, _d), ev in zip(writes, wr.evs, strict=True)
            if self._resp(ev) != want_b
        ]
        if seen != n_err:
            fails.append(f"the bus monitor saw {seen} DECERR beats, expected {n_err}")
        if fails:
            raise AssertionError(
                f"CHK-TRNG-PIPE-WR FAIL: {'; '.join(fails)}; the reference integration "
                f"answers resp={want_b} (sep_memory_map.rdl:36)"
            )
        self.logger.info(
            "CHK-TRNG-PIPE-WR PASS: %d writes in the TRNG window, at least two outstanding "
            "with W then B held, each answered %s; the bus monitor saw %d DECERR beats",
            len(writes),
            note[3],
            seen,
        )
