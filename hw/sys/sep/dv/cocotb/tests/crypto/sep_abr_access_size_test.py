# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ABR accesses of every size, offset and strobe pattern follow the adams_bridge.adoc rules.

no_cpu / +skip_fuse_sense. s_axi, one access at a time through the SEP AXI
sequencer, so the SEP scoreboard grades every response as well.

``hw/sys/sep/doc/adams_bridge.adoc`` ``[[abr-access-size]]`` states the rules:

* A 32-bit access reads or writes one register.
* A 64-bit access at an 8-byte-aligned address is carried out as two 32-bit
  accesses to the two registers it covers, low address first. A 64-bit access
  whose address has bit 2 set reaches only the upper register.
* Each word of a write is taken by its own strobe. A word whose strobe is empty
  is not written, so a 64-bit write that strobes one word writes that word
  alone, with OKAY. A word whose strobe is partial is not written, and the
  access is answered with SLVERR; in a 64-bit write the other word is still
  written when its strobe is full.
* A narrow read is performed as a read of the whole register that contains it.
  Only the bytes it names are returned; the other byte lanes read as zero.

``abr_top`` ties the register block's byte enables high and the ABR AHB slave
interface (``abr_ahb_slv_sif``) zero-extends a narrow write, so a partial write
that got through would overwrite the rest of the register. Every refused write
therefore targets a register primed with a value that has a set bit in every
byte it holds, and writes the complement: a write that lands on any byte
changes the readback. ``CTRL-ABR-SIZE-WSTRB`` samples WSTRB at the ``s_axi`` W
handshake of every write of the size, unpopulated-offset, in-extent hole and
``MLDSA_NAME0`` legs and requires one beat with the strobe the leg names.
``CTRL-ABR-SIZE-WDATA`` samples WDATA at the same handshake and requires the
issued bytes on the strobed lanes, byte i on lane (address mod 8) + i, so a write
that must not land carries the complement on the bus.
``CTRL-ABR-SIZE-AX`` samples AxSIZE and AxADDR at the ``s_axi`` AR or AW handshake of
every read and write of these legs and requires the issued values.

Narrow reads, and 64-bit reads at addr[2]=1, are graded on the whole 64-bit R
beat that ``AbrBusWatch`` records on the ``s_axi`` pins as well as through the
VIP result, so a byte lane outside the access that is not zero fails.

Reads are graded on the identity words. Their values are not given by the RDL
or any SEP document, so ``CHK-ABR-ID-REF`` first reads each word alone at
AxSIZE=2 and every later read is compared against that capture.
``CHK-ABR-SIZE-RD32`` also grades a 32-bit read against a golden the read does
not supply: the two event counters ``error_internal_intr_count_r`` and
``notif_cmd_done_intr_count_r`` (``sw = rw``, ``integration/rdl/sep/abr_reg.rdl``
lines 624-654) are written at AxSIZE=2 with two distinct seeded values, and each
32-bit read must return the value of its own register, so a read of the wrong
register or a dead read path fails. Only that check releases the ``rd32`` cell. Writes use the
``global_intr_en_r`` / ``error_intr_en_r`` pair, the one 8-byte granule with a
read-write register in each half, and the 32-bit ``error_internal_intr_count_r``
counter, whose upper neighbour owns no register. Every register written here is
restored to the value it held on entry.

``[[abr-aperture-decode]]`` states how the ABR aperture decodes past the
register map: the map ends 4 bytes past the last register ``abr_reg.rdl``
places, and the ABR wrapper refuses every access past that end. The SEP
memory map (``hw/sys/sep/regs/gen/py/sep_memory_map.py``, read through
``env/sep_decode_resp.py``) states the response for a word access there, and
``CHK-ABR-UNPOP-RD`` / ``-WR`` grade against it. ``CHK-ABR-UNPOP-PARTIAL``
requires a partial-word write there to be refused with the map's write code;
where the map answers a word write OKAY the write reaches ABR, and a partial
strobe is refused with SLVERR (``[[abr-access-size]]``). The probes are the
directed end words, the high-bit mirrors of the graded registers that fall past
the end, and seeded dead words. Every live register is primed with a nonzero
value first, and each dead word is written with all ones and then with zero, so a
read that aliases returns data and a write that aliases moves a readback.

Inside the extent, ``[[abr-aperture-decode]]`` states that a malformed register
address returns no bus error. ``CHK-ABR-INMAP-HOLE`` reads and writes, at
AxSIZE=2, the counter's upper neighbour and one seeded word that no generated
ABR register address or memory window owns. The response codes and the read
data are the SEP memory map's "Hole in Extent" cell of the ABR row. A write
there must leave every graded register unchanged.

``CHK-ABR-AHB-HRESP`` grades the AHB-lite bus into ``abr_top`` on every access
of the leaf: "ABR never drives ``hresp`` to error" (``adams_bridge.adoc``
lines 104-105), so the bench count of clocks with ``hresp`` not 0 (high,
X or Z; ``abr_ahb_err_count_o``) does not move across any access, the refused ones
included, and holds at the end of the leaf the value it had after the bring-up, so
a clock between two accesses counts too. Control ``CTRL-ABR-AHB-TAP``: each
full-word access with an OKAY response at a word that an ABR register or memory
window owns raises the bench transfer count (``abr_ahb_xfer_count_o``) by at least 1, so the tap
watches a live bus. ``INFO-ABR-AHB-RESP`` logs the transfer count
and the wait clocks (``abr_ahb_wait_count_o``) that an access added, for each access
except those of the read-then-write leg (``INFO-ABR-WRSTALL``) and the pipelined
accesses past the extent: no text states the wait states of an ABR access.

``CHK-ABR-SIZE-XFER`` grades that transfer count on each access issued alone that
gets its expected response, against the 32-bit accesses the text states for it
(``_ahb_transfers``): 1 for a 32-bit access, a hole word included, 2 for a 64-bit access at an
8-byte-aligned address, 1 for a 64-bit access at addr[2]=1, 1 for a 64-bit
write that strobes one word, 1 for a narrow read ("performed as a read of the
whole register"), and 0 past the extent, where the wrapper answers itself. A
wrapper that also reads the lower register at addr[2]=1 and drops the data fails
here. The count does not show the size of a transfer. On VCS the assertion
``TransferAligned_A`` of the wrapper's AXI4-Lite to AHB converter
(``hw/common/axi/axi_lite_to_ahb.sv``) fails the leaf if a read transfer is not a
32-bit transfer at a word-aligned address (``adams_bridge.adoc:65``, ``:78``). Not in
this check:

  * a write inside the extent with a partial word: the text states that the word
    is not written and the SLVERR, and no transfer count. CHK-ABR-SIZE-WR-PARTIAL
    and CHK-ABR-SIZE-WR64-MIXED grade the response and the readback;
  * the outstanding accesses past the extent: CHK-ABR-ERRSLV-PIPE-RD / -WR
    require 0 transfers;
  * the overlapped pairs: CTRL-ABR-WRSTALL-PAIR requires 2 transfers per pair;
  * the WRAP bursts: CHK-ABR-WRAP-RD / -WR require 0 transfers;
  * the AWLOCK=1 write, whose landing no text states.

``CHK-ABR-NAME0-WRITE`` grades a write at offset 0x0 of the aperture, the
read-only ``MLDSA_NAME0`` (``abr_reg.rdl`` lines 36-44, ``sw = r``). The
offset lies inside the extent, so the wrapper forwards it to ABR
(``[[abr-aperture-decode]]``), and a 32-bit access writes one register
(``[[abr-access-size]]``) with no permission check and no ``hresp`` error. One
32-bit full-strobe write of the complement of the identity read just before it
must answer OKAY, and ``MLDSA_NAME0`` must then read back that identity. The
write runs after the graded window closes, so it credits no ``x_abr_access``
cell.

``CHK-ABR-ERRSLV-PIPE-RD`` / ``-WR`` hold several 64-bit accesses past the
register map outstanding at once: "Any number of reads and writes may be
outstanding on the aperture" (``adams_bridge.adoc`` lines 81-83), and the
wrapper "answers every access past [the extent] with SLVERR and read data
``0xBADCAB1E`` itself, whatever its size" (lines 87-88). Seeded reads go out
with RREADY held, seeded writes with W and then BREADY held. Each read must
answer the SEP memory map's past-extent read code with its read data in both
words (a 64-bit access is two 32-bit accesses, lines 68-69), each write the
map's write code. The AHB transfer count into ``abr_top`` must not move, since
the wrapper answers itself, and no graded register may move.
``CTRL-ABR-ERRSLV-PIPE`` proves on the ``s_axi`` pins that at least two reads
were accepted before the first R beat with R held, that at least one AW and no
W handshake happened while W was held, and that at least two writes were
outstanding (AW accepted, no B taken) at the end of the B hold, and that the AR and
AW handshakes carried the drawn IDs and addresses and the W beats the drawn data.

``CHK-ABR-SIDEBAND-WR`` writes ``error_internal_intr_count_r`` twice at
AxSIZE=2 from the SMN inbound master (``m_axi``, through an inbound filter
entry opened over the ABR aperture), with seeded AWUSER, WUSER, AWREGION,
AWQOS, AWPROT[2] and [0] (NS kept) and AWCACHE (modifiable kept), the second
write carrying the complement of every drawn bit. The CPU LSU issues only the
AxCACHE and AxREGION values ``cpu.adoc`` lines 123-127 list (AxCACHE by the
``mrac`` side-effect bit, AxREGION from the address), so the system side is the
master that can send these values. The inbound filter matches only NS and the
source ID (``hw/sys/sep/doc/fabric.adoc`` lines 256-257), the filters ignore
AxUSER[11:4] and WUSER carries no defined attribute
(``doc/integrator/src/smu-composition.adoc`` lines 237-240),
``[[abr-access-size]]`` states no attribute condition on a 32-bit write (line
67), and the register block applies no permission check (lines 90-91), so
each write answers OKAY and the register (``sw = rw``) reads back the value
written. ``CTRL-ABR-SIDEBAND-AW`` compares the AW and W fields
at the ``m_axi`` handshake with the draw. ``CHK-ABR-SIDEBAND-LOCK``: one
AWLOCK=1 write with no exclusive read before it answers OKAY (the port is an
AXI4 slave, line 53; AMBA AXI IHI 0022 Issue E A7.2.3 and A7.2.5 give the
response, A7.2.4 the exclusive-legal address); ``CTRL-ABR-SIDEBAND-LOCK-AW``
requires AWLOCK=1 at that write's ``m_axi`` AW handshake before the check.
``INFO-ABR-SIDEBAND-LOCK`` logs
whether that write updated the register. The wrapper path is AXI4-Lite to AHB
(lines 57-59), and AXI4-Lite has no exclusive access (IHI 0022 B1.1), but no
SEP document states whether the fabric before the wrapper has an exclusive
monitor, so the landing is not graded.

``CHK-ABR-WRSTALL-RD`` / ``-WR`` present a 32-bit write to ``MLKEM_MSG`` and to
``MLDSA_PUBKEY`` while a 32-bit read of ``MLDSA_PUBKEY`` is in flight on
``s_axi``, the write started 0 to 3 clocks after the read on every seed. Both
families sit inside the extent, so ABR takes the accesses one at a time
(``adams_bridge.adoc`` lines 81-83, 87), and a 32-bit access reads or writes
one register (line 67) with no bus error (lines 104-105, 112): each read and
each write answers OKAY. The read data and the written words are not graded:
both families are ``external mem`` in ``abr_reg.rdl``, and no SEP document or
RDL description states what a read of them returns outside a completed
ML-DSA or ML-KEM operation. ``CTRL-ABR-WRSTALL-PAIR`` proves on the ``s_axi``
pins that the write's AW was accepted before the read's R beat and that both
accesses were outstanding at once, and on the bench AHB counter that the pair
made two transfers into ``abr_top``. It also requires that over the four pairs
of each write target the clocks from the AR to the AW handshake take each of the
values 0, 1, 2 and 3 (any pair may give any of them), and that each AR and AW
handshake, of a pair or of an access issued alone, carried the drawn ID and
address. ``INFO-ABR-WRSTALL`` logs the
read data of each pair and its wait clocks against those of the same read and
write issued alone. No check grades these values. A related check,
CHK-ABR-CRW-READ of ``sep_abr_concurrent_rw_test``, grades the read data of
concurrent accesses on registers with known values.

``CHK-ABR-WRAP-RD`` / ``-WR`` send a 2-beat WRAP burst at AxSIZE=2 to the
``global_intr_en_r`` / ``error_intr_en_r`` granule from the SMN inbound master
(``m_axi``), the one master that may issue bursts (``hw/sys/sep/doc/fabric.adoc``
lines 38-39), through an inbound filter entry with ``allow_burst`` set (lines
265-267). ``CTRL-ABR-WRAP-ALLOW`` reads the entry's ``FILTER_CONFIG`` back and
requires ``allow_burst`` set before the bursts: a burst no entry admits gets
DECERR from the filter (``hw/ip/axi_filter/doc/index.adoc`` lines 63, 148-153).
``CTRL-ABR-WRAP-INFLT`` requires each burst and each single-beat access of the leg
once at the output of the filter (tap PR-INFLT).
The ``sep_crypto`` demux answers an access whose AxLEN is non-zero with DECERR
on every beat and no beat reaches an accelerator (``crypto.adoc`` lines
178-181, ``adams_bridge.adoc`` lines 105-110). The read must return two R beats,
each DECERR, RLAST on the second; the write one DECERR B. No AHB transfer may
reach ``abr_top`` across either burst, and the write, which carries the
complement of both registers, must leave both unchanged. A single-beat read of
``MLDSA_NAME0`` and a single-beat write of ``error_internal_intr_count_r`` on
``m_axi`` follow each burst and must answer OKAY with the identity and the value
written. ``CTRL-ABR-WRAP-AX`` compares AxBURST, AxLEN, AxSIZE, AxADDR and AxID at
each burst's ``m_axi`` handshake with the issued shape, and the W beat count of
the write and the data on the lanes of each beat, before the check that grades the burst, and requires AxBURST INCR
and AxLEN 0 on each single-beat access before the check that uses it. The register reads of this leg
use ``s_axi`` with the LSU attributes ``cpu.adoc`` states for a side-effect
region: AxPROT ``0b001`` (lines 86-95), AxCACHE ``0b0000`` and AxREGION
address[31:28] (lines 123-127), and ``SepSourceId`` in AxUSER (lines 48-49).
WUSER carries ``SepSourceId`` as bench shaping: it has no defined attribute
(``doc/integrator/src/smu-composition.adoc`` lines 237-240). ``CTRL-ABR-LSU-AX``
samples AxADDR, AxSIZE, AxUSER, AxPROT, AxCACHE and AxREGION at the ``s_axi``
handshake of each of these accesses, reads and writes, and requires the issued
values; ``CTRL-ABR-SIZE-WSTRB`` and ``-WDATA`` sample the W beat of each write.

``CHK-ABR-KV-FIELD-WR`` writes, at AxSIZE=2 on ``s_axi`` with the same LSU
attributes and the enable bit 0,
every bit of the entry field of ``kv_mldsa_seed_rd_ctrl``,
``kv_mlkem_seed_rd_ctrl`` and ``kv_mlkem_msg_rd_ctrl`` and of the entry and
destination-valid fields of ``kv_mlkem_sharedkey_wr_ctrl``, then zero, then the
entry value. Each write and each read-back answers OKAY: a 32-bit access inside
the extent reads or writes one register with no bus error (``adams_bridge.adoc``
lines 67, 104-105, 112). ``INFO-ABR-KV-FIELD`` logs each read-back: every field
has a software write enable input (``swwe``, ``integration/rdl/sep/kv_def.rdl``
lines 45 and 61), and no SEP
document states when it is set or what ``sep_abr_kv_shim`` does with the fields
while the enable bit is 0.

FCOV: the graded window of this test opens right before the first graded read
and closes after ``CHK-ABR-INMAP-HOLE``, or at the first failing check. Each
check that passes writes the ``x_abr_access`` cells it graded to the
``crypto_bus_pass`` label (``env/sep_fcov_gate.py``); the sampler samples a
cell only when its label bit rises inside the window.

RANDCFG: the data values, two dead word offsets and one in-extent hole come
from the run seed; every size, offset and strobe pattern is walked on every
seed. The pipelined addresses, IDs and write data and the sideband values also
come from the run seed; every seed sends both complementary sideband sets. The
read-then-write words, IDs and data come from the run seed; every seed walks
every start gap on both families. The WRAP start word, the ``m_axi`` IDs and
the count value written after the bursts come from the run seed; the KV field
values are fixed, every bit set and then cleared.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import Expected, expected_unbacked, sep_map_row
from env.sep_fabric_common import SEP_SOURCE_ID, lsu_attrs
from env.sep_fabric_tap import AXPROT_LSU, SepFabricTap
from env.sep_fcov_gate import (
    CRYPTO_BUS_PASS_ABR_ACCESS,
    close_graded_window,
    open_graded_window,
    set_crypto_bus_pass,
)
from env.sep_reg_meta import RegBlock, sep_reg, sym
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import abr_offsets, window
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from seq_lib.sep_abr_bus_seq import (
    ERROR_COUNT,
    ERROR_INTR_EN,
    GLOBAL_INTR_EN,
    IDENTITY_PAIRS,
    IDENTITY_WORDS,
    NOTIF_COUNT,
    NOTIF_INTR_EN,
    RESP_DECERR,
    RESP_NAME,
    RESP_OKAY,
    RESP_SLVERR,
    RW_WORDS,
    AbrAccess,
    AbrBusWatch,
    AbrWord,
    SepAbrBus,
    identity_bytes,
)
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, take_handshake
from seq_lib.sep_axi_held_pipe_seq import held_reads, held_writes, wait_until
from seq_lib.sep_fabric_csr_bank_seq import F_ALLOW_BURST
from seq_lib.sep_inbound_attr_seq import (
    BURST_INCR,
    CACHE_MODIFIABLE,
    PROT_NS,
    exclusive_legal,
    legal_cache,
)
from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter, SepInboundFilterCfg
from seq_lib.sep_sram_burst_type_seq import BURST_WRAP
from seq_lib.sep_sram_inbound_burst_seq import capture_ax, capture_r_beats, capture_wuser

BUS = "s_axi"
TEST = "sep_abr_access_size_test"

# Value of each x_abr_access bin (sep_crypto_bus_access_cg in
# cov/sv/sep_fcov.sv). Cell v passes on bit CRYPTO_BUS_PASS_ABR_ACCESS + v of
# the crypto_bus_pass label.
X_ABR_ACCESS: dict[str, int] = {
    "rd32": 0,
    "wr32": 1,
    "rd64_aligned": 2,
    "rd64_bit2": 3,
    "rd_narrow_b": 4,
    "rd_narrow_h": 5,
    "wr64_full": 6,
    "wr64_one_word": 7,
    "wr_partial_slverr": 8,
    "wr64_mixed": 9,
    "past_extent_rd": 10,
    "past_extent_wr": 11,
    "past_extent_partial_wr": 12,
    "inmap_hole_rd": 13,
    "inmap_hole_wr": 14,
}

# Clock edges the pass label is held, so the sampler sees each bit rise while
# the graded window is open.
LABEL_HOLD_CYCLES = 2

# Bound, in system clocks, on the watch recording the R beat of a read that
# has already returned.
BEAT_WAIT_CYCLES = 4

# Partial-word strobes within one 32-bit word as (byte offset, byte count,
# AxSIZE). The VIP derives WSTRB from address and length: bytes 0..3 alone,
# the two halfwords, and the two three-byte runs.
PARTIAL_RUNS: tuple[tuple[int, int, int], ...] = (
    (0, 1, 0),
    (1, 1, 0),
    (2, 1, 0),
    (3, 1, 0),
    (0, 2, 1),
    (2, 2, 1),
    (0, 3, 2),
    (1, 3, 2),
)

# Pipelined accesses past the map end, per direction.
PIPE_DEPTH = 3
# The sideband leg drives the SMN inbound master: its AW/W attributes are
# whatever the system sends, while the CPU LSU issues only the AxCACHE and
# AxREGION values cpu.adoc:123-127 lists.
EXT = "m_axi"
# AxCACHE bits the sideband leg draws. Bit 1 (modifiable) stays set: AMBA AXI
# IHI 0022 Issue E A4.4 reserves every encoding with bit 1 clear and bit 3 or 2
# set.
CACHE_DRAWN = 0b1111 & ~CACHE_MODIFIABLE
# AxPROT bits the sideband leg draws: [0] privileged and [2] instruction. [1]
# (NS) stays 1, the polarity the inbound filter entry matches.
PROT_DRAWN = 0b101
# AW fields CTRL-ABR-SIDEBAND-AW compares at the m_axi handshake.
SIDEBAND_AW = ("user", "region", "qos", "prot", "cache", "lock")
# LSU attributes CTRL-ABR-LSU-AX compares at the s_axi handshake.
LSU_AX = ("user", "prot", "cache", "region")
# Clocks between issuing the read and the write of one CHK-ABR-WRSTALL pair.
WRSTALL_GAPS = (0, 1, 2, 3)
# Memory windows of the CHK-ABR-WRSTALL pairs: the read target and the two
# written families.
PUBKEY = "ABR_MLDSA_PUBKEY_MEM"
MLKEM_MSG = "ABR_MLKEM_MSG_MEM"
WRSTALL_FAMILIES = (MLKEM_MSG, PUBKEY)
# Beats of the CHK-ABR-WRAP bursts, each AxSIZE=2: AXI4 IHI 0022 A3.4.1 allows
# a WRAP of 2 beats, and 2 x 4 bytes is the global_intr_en_r / error_intr_en_r
# granule.
WRAP_BEATS = 2
# CHK-ABR-KV-FIELD-WR: each key-vault control register, its enable field, and
# the fields the leg sets, every bit of each, with the enable bit left 0.
_ABR = RegBlock("ABR")
KV_FIELDS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("KV_MLDSA_SEED_RD_CTRL", "read_en", ("read_entry",)),
    ("KV_MLKEM_SEED_RD_CTRL", "read_en", ("read_entry",)),
    ("KV_MLKEM_MSG_RD_CTRL", "read_en", ("read_entry",)),
    (
        "KV_MLKEM_SHAREDKEY_WR_CTRL",
        "write_en",
        (
            "write_entry",
            "hmac_key_dest_valid",
            "hmac_block_dest_valid",
            "mldsa_seed_dest_valid",
            "ecc_pkey_dest_valid",
            "ecc_seed_dest_valid",
            "aes_key_dest_valid",
            "mlkem_seed_dest_valid",
            "mlkem_msg_dest_valid",
            "dma_data_dest_valid",
        ),
    ),
)


ABR_BASE = window("ABR").base
ABR_WINDOW_SIZE = window("ABR").size
# End of the register map abr_reg.rdl places: 4 bytes past its highest register.
ABR_MAP_END = max(abr_offsets().values()) + 4
if ABR_MAP_END != sep_map_row(ABR_BASE).extent:
    raise RuntimeError(
        f"abr_reg.rdl map ends at +0x{ABR_MAP_END:x}; the SEP memory map's ABR extent is "
        f"0x{sep_map_row(ABR_BASE).extent:x}"
    )
# A decode that drops this offset bit folds the window above 0xC000 onto the
# populated map, so a graded register at or above 0x8000 can have a mirror past
# the end.
_MIRROR_BIT = 0x4000


def _dead_words() -> tuple[int, ...]:
    """Directed unpopulated word addresses past the map end, every seed."""
    ends = (ABR_MAP_END, ABR_MAP_END + 4, ABR_WINDOW_SIZE - 4)
    graded = [w.addr - ABR_BASE for w in (*RW_WORDS, *IDENTITY_WORDS)]
    mirrors = sorted(
        {
            off | _MIRROR_BIT
            for off in graded
            if ABR_MAP_END <= (off | _MIRROR_BIT) < ABR_WINDOW_SIZE
        }
    )
    return tuple(ABR_BASE + off for off in (*ends, *mirrors))


DEAD_WORDS = _dead_words()
# Partial-word strobes past the map end: a byte, a halfword and a three-byte run.
DEAD_PARTIAL: tuple[tuple[int, int, int], ...] = ((0, 1, 0), (2, 2, 1), (1, 3, 2))


def _owned_words() -> frozenset[int]:
    """Every word that a generated ABR register address or memory window names."""
    names = vars(sep_reg)
    owned = {sym(n) for n in names if n.startswith("ABR_") and n.endswith("_REG_ADDR")}
    for n in names:
        if n.startswith("ABR_") and n.endswith("_MEM_BASE_ADDR"):
            base = sym(n)
            owned.update(range(base, base + sym(n.removesuffix("BASE_ADDR") + "SIZE"), 4))
    return frozenset(owned)


# Words inside the register map extent that no register or memory owns.
OWNED_WORDS = _owned_words()
INMAP_HOLES: tuple[int, ...] = tuple(
    a for a in range(ABR_BASE, ABR_BASE + ABR_MAP_END, 4) if a not in OWNED_WORDS
)
# The upper neighbour of the 32-bit counter (graded every seed) and the words
# the seed draws one hole from.
INMAP_COUNTER_HOLE = ERROR_COUNT.addr + 4
INMAP_DRAW: tuple[int, ...] = tuple(a for a in INMAP_HOLES if a != INMAP_COUNTER_HOLE)
MLDSA_NAME0 = IDENTITY_WORDS[0]


def _strobe(addr: int, nbytes: int) -> int:
    """WSTRB on the 64-bit bus for ``nbytes`` at ``addr``."""
    return ((1 << nbytes) - 1) << (addr & 7)


# Classes of CHK-ABR-SIZE-XFER. Every seed walks each one.
XFER_CLASSES = (
    "32-bit",
    "64-bit aligned",
    "64-bit read at addr[2]=1",
    "64-bit write of one word",
    "narrow read",
    "past the extent",
)


def _ahb_transfers(acc: AbrAccess) -> tuple[str, int] | None:
    """The CHK-ABR-SIZE-XFER class of ``acc`` and its 32-bit accesses into ABR.

    adams_bridge.adoc:67 (32-bit), :87 (a hole word is forwarded to ABR too),
    :68-70 (64-bit), :71-73 (one strobed word), :78 (narrow read), :87-88 (the
    wrapper answers past the extent itself). None for a write inside the extent
    with a partial word, whose transfer count no text states.
    """
    if acc.addr >= ABR_BASE + ABR_MAP_END:
        return "past the extent", 0
    if acc.nbytes == 8:
        return "64-bit aligned", 2
    if acc.nbytes == 4:
        if acc.size == 2:
            return "32-bit", 1
        return ("64-bit read at addr[2]=1" if acc.op == "rd" else "64-bit write of one word"), 1
    return ("narrow read", 1) if acc.op == "rd" else None


def _in_lanes(addr: int, value: int) -> int:
    """The 64-bit R beat that carries ``value`` at ``addr`` and zero on every other lane."""
    return value << (8 * (addr & 7))


def _wrap_beats(addr: int) -> tuple[int, ...]:
    """Word address of each beat of a WRAP_BEATS-beat AxSIZE=2 WRAP burst at ``addr``."""
    span = 4 * WRAP_BEATS
    base = addr & ~(span - 1)
    return tuple(base + (addr - base + 4 * i) % span for i in range(WRAP_BEATS))


def _kv_set(reg: str, fields: tuple[str, ...]) -> int:
    """Every bit of ``fields`` of the ABR register ``reg``."""
    mask = 0
    for name in fields:
        mask |= _ABR.field_mask(reg, name)
    return mask


def _unbacked(addr: int, op: str) -> Expected:
    """The SEP memory map's response for a word ``op`` ("r" | "w") on the word at ``addr``."""
    return expected_unbacked(addr & ~0x3, op)


def _partial_resp(addr: int) -> int:
    """The response to a partial-word write at ``addr``.

    Where the map answers a word write OKAY, the write reaches ABR and the
    partial strobe is refused with SLVERR ([[abr-access-size]]). Elsewhere the
    access is refused before ABR with the map's write code.
    """
    code = _unbacked(addr, "w").resp
    return RESP_SLVERR if code == RESP_OKAY else code


def _beat_txt(beat: int | None) -> str:
    if beat is None:
        return "no single R beat recorded"
    if beat < 0:
        return "R beat X/Z"
    return f"R beat 0x{beat:016x}"


def _selftest() -> None:
    strobes = {_strobe(off, n) for off, n, _size in PARTIAL_RUNS}
    assert strobes == {0x1, 0x2, 0x4, 0x8, 0x3, 0xC, 0x7, 0xE}, strobes
    assert _strobe(ERROR_INTR_EN.addr, 4) == 0xF0
    assert _strobe(GLOBAL_INTR_EN.addr, 7) == 0x7F
    assert _strobe(GLOBAL_INTR_EN.addr + 2, 6) == 0xFC
    assert _in_lanes(0x1094_000D, 0xA5) == 0x0000_A500_0000_0000
    assert all(ABR_BASE + ABR_MAP_END <= a < ABR_BASE + ABR_WINDOW_SIZE for a in DEAD_WORDS)
    assert len(DEAD_WORDS) == len(set(DEAD_WORDS)) and len(DEAD_WORDS) > 3
    assert all(_unbacked(a, "r").column == "Past Extent" for a in DEAD_WORDS)
    assert INMAP_COUNTER_HOLE in INMAP_HOLES and INMAP_DRAW
    assert all(_unbacked(a, "r").column == "Hole in Extent" for a in INMAP_HOLES)
    assert not {w.addr for w in (*RW_WORDS, *IDENTITY_WORDS)} & set(INMAP_HOLES)
    assert MLDSA_NAME0.name == "MLDSA_NAME0" and MLDSA_NAME0.addr == ABR_BASE
    assert GLOBAL_INTR_EN.addr % 8 == 0 and ERROR_INTR_EN.addr == GLOBAL_INTR_EN.addr + 4
    assert _wrap_beats(ERROR_INTR_EN.addr) == (ERROR_INTR_EN.addr, GLOBAL_INTR_EN.addr)
    assert _wrap_beats(GLOBAL_INTR_EN.addr) == (GLOBAL_INTR_EN.addr, ERROR_INTR_EN.addr)
    for reg, enable, fields in KV_FIELDS:
        mask = _kv_set(reg, fields)
        assert mask and not mask & _ABR.field_mask(reg, enable), reg


_selftest()


class SepAbrAccessSizeCfg:
    """RANDCFG: the data values each write uses. Coverage is fixed."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        # A value with a set bit in every byte, so a write that lands on any
        # byte of the register moves it.
        self.count_prime = 0
        while any(((self.count_prime >> (8 * i)) & 0xFF) in (0x00, 0xFF) for i in range(4)):
            self.count_prime = rng.getrandbits(32)
        self.count_words = [rng.getrandbits(32) for _ in range(4)]
        self.upper_junk = rng.getrandbits(32) | 1
        # Two seeded dead words past the map end, distinct from the directed set.
        self.dead_rand: list[int] = []
        while len(self.dead_rand) < 2:
            addr = ABR_BASE + (rng.randrange(ABR_MAP_END, ABR_WINDOW_SIZE) & ~0x3)
            if addr not in DEAD_WORDS and addr not in self.dead_rand:
                self.dead_rand.append(addr)
        # One seeded in-extent word that no register or memory owns.
        self.inmap_hole: int = rng.choice(INMAP_DRAW)
        # CHK-ABR-SIZE-RD32: two distinct non-zero values for the two counters.
        self.rd32_words: list[int] = []
        while len(self.rd32_words) < 2:
            w = rng.getrandbits(32)
            if w and w not in self.rd32_words:
                self.rd32_words.append(w)
        # CHK-ABR-ERRSLV-PIPE: 8-byte-aligned words past the map end, an ID
        # each, and the write data.
        top: Any = cocotb.top

        def width(name: str, bus: str = BUS) -> int:
            return len(getattr(top, f"{bus}_{name}"))

        first = -(-ABR_MAP_END // 8) * 8
        slots = (ABR_WINDOW_SIZE - first) // 8

        def past_end() -> int:
            return ABR_BASE + first + 8 * rng.randrange(slots)

        self.pipe_rd = [(past_end(), rng.randrange(1 << width("arid"))) for _ in range(PIPE_DEPTH)]
        self.pipe_wr = [
            (past_end(), rng.randrange(1 << width("awid")), rng.getrandbits(64))
            for _ in range(PIPE_DEPTH)
        ]
        # CHK-ABR-SIDEBAND-WR: set A drawn, set B the complement of every drawn
        # bit, so each bit is 1 in one of the two writes and 0 in the other.
        fields = {n: width(f"aw{n}", EXT) for n in ("user", "region", "qos")}
        fields["wuser"] = width("wuser", EXT)
        set_a = {n: rng.getrandbits(w) for n, w in fields.items()}
        set_b = {n: ~v & ((1 << fields[n]) - 1) for n, v in set_a.items()}
        prot_a = rng.getrandbits(3) & PROT_DRAWN
        cache_a = legal_cache(rng, modifiable=True)
        set_a.update(prot=PROT_NS | prot_a, cache=cache_a, lock=0)
        set_b.update(
            prot=PROT_NS | (~prot_a & PROT_DRAWN),
            cache=CACHE_MODIFIABLE | (~cache_a & CACHE_DRAWN),
            lock=0,
        )
        self.sideband = (set_a, set_b)
        # Three write values: each differs from the value the counter holds
        # before it (count_prime first), so every write that lands moves it.
        self.sb_data: list[int] = []
        prev = self.count_prime
        while len(self.sb_data) < 3:
            w = rng.getrandbits(32)
            if w != prev:
                self.sb_data.append(w)
                prev = w
        # CHK-ABR-WRSTALL: per family and start gap, a read word, a write
        # word, an ID each and the write data.

        def mem_word(name: str) -> int:
            return sym(f"{name}_BASE_ADDR") + 4 * rng.randrange(sym(f"{name}_SIZE") // 4)

        id_r, id_w = width("arid"), width("awid")
        self.wrstall = [
            (
                fam,
                gap,
                (mem_word(PUBKEY), rng.randrange(1 << id_r)),
                (mem_word(fam), rng.randrange(1 << id_w), rng.getrandbits(32)),
            )
            for fam in WRSTALL_FAMILIES
            for gap in WRSTALL_GAPS
        ]
        # CHK-ABR-WRAP-RD / -WR: the start word of both bursts, the m_axi read
        # and write IDs, and the value of the single-beat count write after the
        # write burst, which differs from every value the counter held before.
        self.wrap_start: int = rng.choice((GLOBAL_INTR_EN.addr, ERROR_INTR_EN.addr))
        self.wrap_ids = (
            rng.randrange(1 << width("arid", EXT)),
            rng.randrange(1 << width("awid", EXT)),
        )
        self.wrap_count = self.count_prime
        while self.wrap_count in (self.count_prime, *self.sb_data):
            self.wrap_count = rng.getrandbits(32)

    def summary(self) -> str:
        return (
            f"seed={self.seed} count_prime=0x{self.count_prime:08x} "
            f"count_words={[hex(w) for w in self.count_words]} "
            f"dead_rand={[hex(a) for a in self.dead_rand]} "
            f"inmap_hole=0x{self.inmap_hole:08x} "
            f"rd32_words={[hex(w) for w in self.rd32_words]} "
            f"pipe_rd={[(hex(a), i) for a, i in self.pipe_rd]} "
            f"pipe_wr={[(hex(a), i, hex(d)) for a, i, d in self.pipe_wr]} "
            f"sideband={[{k: hex(v) for k, v in s.items()} for s in self.sideband]} "
            f"sb_data={[hex(w) for w in self.sb_data]} "
            f"wrstall={[(f, g, hex(r[0]), r[1], hex(w[0]), w[1], hex(w[2])) for f, g, r, w in self.wrstall]} "
            f"wrap_start=0x{self.wrap_start:08x} wrap_ids={self.wrap_ids} "
            f"wrap_count=0x{self.wrap_count:08x}"
        )


async def _capture_w(bus: str = BUS, bursts: int = 1) -> list[tuple[str, str]]:
    """(WSTRB, WDATA) on a DUT port at each W handshake, up to the WLAST beat of ``bursts`` bursts.

    Bit strings, so a bit that is X or Z stays visible.
    """
    dut = cocotb.top
    valid, ready, strb, data, last = (
        getattr(dut, f"{bus}_w{f}") for f in ("valid", "ready", "strb", "data", "last")
    )
    beats: list[tuple[str, str]] = []
    while True:
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        if valid.value == 1 and ready.value == 1:
            beats.append((str(strb.value), str(data.value)))
            if last.value != 0:
                bursts -= 1
                if not bursts:
                    return beats


def _access_lanes(wdata: str, addr: int, nbytes: int) -> str:
    """The bits of the ``nbytes`` byte lanes from lane ``addr`` mod 8 of a 64-bit WDATA string."""
    hi = len(wdata) - 8 * (addr % 8)
    return wdata[hi - 8 * nbytes : hi]


@pyuvm.test()
class sep_abr_access_size_test(sep_base_test):
    """ABR 64-bit, narrow and partial-strobe accesses follow [[abr-access-size]]."""

    required_evidence = (
        "CHK-ABR-ID-REF",
        "CHK-ABR-SIZE-RD32",
        "CHK-ABR-SIZE-RD64",
        "CHK-ABR-SIZE-RD64-UNALIGNED",
        "CHK-ABR-SIZE-RD-NARROW",
        "CHK-ABR-SIZE-WR32",
        "CHK-ABR-SIZE-WR64-FULL",
        "CHK-ABR-SIZE-WR64-LO",
        "CHK-ABR-SIZE-WR64-HI",
        "CHK-ABR-SIZE-WR32-HI",
        "CHK-ABR-SIZE-WR-PARTIAL",
        "CHK-ABR-SIZE-WR64-MIXED",
        "CHK-ABR-SIZE-RD-NARROW-RW",
        "CHK-ABR-UNPOP-RD",
        "CHK-ABR-UNPOP-WR",
        "CHK-ABR-UNPOP-PARTIAL",
        "CHK-ABR-INMAP-HOLE",
        "CHK-ABR-SIZE-RESTORE",
        "CHK-ABR-NAME0-WRITE",
        "CHK-ABR-ERRSLV-PIPE-RD",
        "CHK-ABR-ERRSLV-PIPE-WR",
        "CHK-ABR-SIDEBAND-WR",
        "CHK-ABR-SIDEBAND-LOCK",
        "CHK-ABR-WRSTALL-RD",
        "CHK-ABR-WRSTALL-WR",
        "CHK-ABR-WRAP-RD",
        "CHK-ABR-WRAP-WR",
        "CHK-ABR-KV-FIELD-WR",
        "CHK-ABR-AHB-HRESP",
        "CHK-ABR-SIZE-XFER",
    )

    async def _name0_write(self) -> None:
        # --- CHK-ABR-NAME0-WRITE ----------------------------------------------
        reg = MLDSA_NAME0
        before = await self._rd(reg.addr)
        assert before.resp == RESP_OKAY and before.data == reg.value, (
            f"CHK-ABR-NAME0-WRITE FAIL: identity read of {reg.name} at 0x{reg.addr:08x} "
            f"returned {before.resp_name} 0x{before.data:08x}, expected OKAY with the "
            f"captured 0x{reg.value:08x}"
        )
        data = ~before.data & 0xFFFF_FFFF
        wr = await self._wr(reg.addr, data)
        after = await self._rd(reg.addr)
        line = (
            f"resp={wr.resp_name} before=0x{before.data:08x} wdata=0x{data:08x} "
            f"after={after.resp_name} 0x{after.data:08x}"
        )
        assert wr.resp == RESP_OKAY and after.resp == RESP_OKAY and after.data == before.data, (
            f"CHK-ABR-NAME0-WRITE FAIL: 32-bit full-strobe write at offset 0x0 ({reg.name}, "
            f"0x{reg.addr:08x}): {line}; expected B OKAY and the identity unchanged"
        )
        self.logger.info(
            "CHK-ABR-NAME0-WRITE PASS: a 32-bit full-strobe write at offset 0x0 reaches the "
            "read-only %s, answers OKAY and leaves its value unchanged: %s",
            reg.name,
            line,
        )

    async def _passed(self, *cells: str) -> None:
        """Write the x_abr_access cells a passed check graded to crypto_bus_pass.

        Called only after the PASS line of that check. One clk_i edge first,
        so the sampler has marked the cell of the last graded access as seen.
        The bits are then held for LABEL_HOLD_CYCLES clk_i edges, so each one
        rises while the graded window is open, and go back to 0 for the next
        check.
        """
        mask = 0
        for name in cells:
            mask |= 1 << (CRYPTO_BUS_PASS_ABR_ACCESS + X_ABR_ACCESS[name])
        await RisingEdge(self.clk)
        set_crypto_bus_pass(mask, self.logger)
        await ClockCycles(self.clk, LABEL_HOLD_CYCLES)
        set_crypto_bus_pass(0, self.logger)
        await RisingEdge(self.clk)

    def _ahb_counts(self) -> tuple[int, int, int]:
        """The bench AHB counters into ``abr_top``: transfers, wait clocks, error clocks."""
        top: Any = cocotb.top
        return (
            self.rd(top.abr_ahb_xfer_count_o),
            self.rd(top.abr_ahb_wait_count_o),
            self.rd(top.abr_ahb_err_count_o),
        )

    async def _one(
        self,
        acc: AbrAccess,
        expect: int,
        *,
        issue: Callable[[], Awaitable[AbrAccess]] | None = None,
        tap: bool = True,
    ) -> AbrAccess:
        """Issue ``acc``, tolerating exactly one monitor DECERR when ``expect`` is DECERR.

        ``issue`` performs the access when given; ``SepAbrBus.one`` otherwise.
        Grades CHK-ABR-AHB-HRESP on the access, CTRL-ABR-AHB-TAP and
        CHK-ABR-SIZE-XFER when ``tap`` is set, and logs INFO-ABR-AHB-RESP.
        """
        mon = self.env.axi_monitor
        if expect == RESP_DECERR:
            mon.arm_expected_decerr(1)
        x0, w0, e0 = self._ahb_counts()
        if issue is None:
            acc = await self.abr.one(acc, refused=expect != RESP_OKAY)
        else:
            acc = await issue()
        if expect == RESP_DECERR and acc.resp != RESP_DECERR:
            mon.release_expected_decerr(1)
        x1, w1, e1 = self._ahb_counts()
        what = f"addr=0x{acc.addr:08x} {acc.op} bytes={acc.nbytes} size={acc.size}"
        self.logger.info(
            "INFO-ABR-AHB-RESP %s resp=%s xfer_delta=%d wait_clocks=%d",
            what,
            acc.resp_name,
            x1 - x0,
            w1 - w0,
        )
        if e1 != e0:
            raise AssertionError(
                f"CHK-ABR-AHB-HRESP FAIL: {what} hresp_err_clocks={e1 - e0} "
                f"transfers={x1 - x0}, expected 0 (ABR never drives hresp to error)"
            )
        self._ahb_accesses += 1
        if (
            tap
            and acc.resp == RESP_OKAY
            and acc.nbytes in (4, 8)
            and acc.addr % 4 == 0
            and acc.addr in OWNED_WORDS
        ):
            if x1 - x0 < 1:
                raise AssertionError(
                    f"CTRL-MISSING ABR-AHB-TAP: {what} xfer_delta={x1 - x0}, "
                    "expected >= 1 for a full-word access"
                )
            self._ahb_live += 1
        # An unexpected response is the caller's check to fail.
        if tap and acc.resp == expect:
            self._grade_xfers(acc, x1 - x0)
        return acc

    def _grade_xfers(self, acc: AbrAccess, seen: int) -> None:
        """CHK-ABR-SIZE-XFER: ``acc`` made the stated number of AHB transfers into ``abr_top``."""
        stated = _ahb_transfers(acc)
        if stated is None:
            return
        name, want = stated
        if seen != want:
            raise AssertionError(
                f"CHK-ABR-SIZE-XFER FAIL: {name}: {acc.describe()} made {seen} AHB transfers "
                f"into abr_top, expected {want}"
            )
        self._xfers[name, seen] += 1

    async def _rd(
        self, addr: int, nbytes: int = 4, size: int = 2, *, expect: int = RESP_OKAY
    ) -> AbrAccess:
        ax = cocotb.start_soon(capture_ax("ar", BUS))
        acc = await self._one(AbrAccess(BUS, "rd", addr, nbytes, size), expect)
        self._check_axsize(ax, "ar", size, acc)
        self.logger.info("INFO-ABR-SIZE %s", acc.describe())
        return acc

    async def _wr(
        self, addr: int, data: int, nbytes: int = 4, size: int = 2, *, expect: int = RESP_OKAY
    ) -> AbrAccess:
        ax = cocotb.start_soon(capture_ax("aw", BUS))
        w_task = cocotb.start_soon(_capture_w())
        acc = await self._one(AbrAccess(BUS, "wr", addr, nbytes, size, wdata=data), expect)
        self._check_axsize(ax, "aw", size, acc)
        self._check_w(w_task, acc)
        self.logger.info("INFO-ABR-SIZE %s", acc.describe())
        return acc

    def _check_axsize(self, task, channel: str, size: int, acc: AbrAccess) -> None:
        """CTRL-ABR-SIZE-AX: the DUT port carried the issued ``size`` and address."""
        hs = take_handshake(task) or {}
        line = (
            f"{channel} {acc.describe()} issued_size={size} port_size={hs.get('size')} "
            f"port_addr=0x{hs.get('addr', 0):08x}"
        )
        if (hs.get("size"), hs.get("addr")) != (size, acc.addr):
            raise AssertionError(
                f"CTRL-MISSING ABR-SIZE-AX: {line}, expected the issued AxSIZE and address at "
                f"the s_axi {channel} handshake"
            )
        self.logger.info("CTRL-ABR-SIZE-AX seen: %s", line)

    def _check_w(self, task, acc: AbrAccess) -> None:
        """CTRL-ABR-SIZE-WSTRB and -WDATA: one W beat with the strobe of the access and its bytes."""
        want = f"{_strobe(acc.addr, acc.nbytes):08b}"
        beats = take_handshake(task) or []
        seen = [strb for strb, _ in beats]
        line = f"{acc.describe()} wstrb={want} port_wstrb={seen}"
        if seen != [want]:
            raise AssertionError(
                f"CTRL-MISSING ABR-SIZE-WSTRB: {line}, expected one s_axi W beat with wstrb={want}"
            )
        self.logger.info("CTRL-ABR-SIZE-WSTRB seen: %s", line)
        bits = 8 * acc.nbytes
        issued = f"{acc.wdata & ((1 << bits) - 1):0{bits}b}"
        port = _access_lanes(beats[0][1], acc.addr, acc.nbytes)
        line = f"{acc.describe()} first_lane={acc.addr % 8} issued={issued} port={port}"
        if port != issued:
            raise AssertionError(
                f"CTRL-MISSING ABR-SIZE-WDATA: {line}, expected the issued bytes on the "
                "strobed lanes of s_axi WDATA"
            )
        self.logger.info("CTRL-ABR-SIZE-WDATA seen: %s", line)

    def _check_lsu_ax(self, task, channel: str, acc: AbrAccess, sb: dict[str, int]) -> None:
        """CTRL-ABR-LSU-AX: the ``s_axi`` handshake carried the LSU attributes of ``sb``."""
        want = {"addr": acc.addr, "size": acc.size, **{f: sb[f] for f in LSU_AX}}
        hs = take_handshake(task)
        seen = None if hs is None else {f: hs[f] for f in want}

        def text(v: dict[str, int] | None) -> str:
            return "none" if v is None else ",".join(f"{k}=0x{x:x}" for k, x in v.items())

        line = f"{acc.op} {channel} port[{text(seen)}] issued[{text(want)}]"
        if seen != want:
            raise AssertionError(f"CTRL-MISSING ABR-LSU-AX: {line}")
        self.logger.info("CTRL-ABR-LSU-AX seen: %s", line)

    async def _rd_beat(
        self, addr: int, nbytes: int, size: int, *, expect: int = RESP_OKAY
    ) -> tuple[AbrAccess, int | None]:
        """A read, and the whole 64-bit R beat the ``s_axi`` pins carried for it."""
        rec = self.watch.rec[BUS]
        seen = len(rec.r)
        acc = await self._rd(addr, nbytes=nbytes, size=size, expect=expect)
        # The test can resume on the R handshake edge before the watch has
        # recorded that edge.
        for _ in range(BEAT_WAIT_CYCLES):
            if len(rec.r) > seen:
                break
            await RisingEdge(self.clk)
        beats = rec.r[seen:]
        return acc, beats[0][3] if len(beats) == 1 else None

    async def _word(self, reg: AbrWord, *, chk: str) -> int:
        acc = await self._rd(reg.addr)
        assert acc.resp == RESP_OKAY, (
            f"{chk} FAIL: readback of {reg.name} returned {acc.resp_name}, expected OKAY"
        )
        data: int = acc.data
        return data

    async def _set(self, reg: AbrWord, value: int, *, chk: str) -> None:
        """Write one register at full width and require it to read back; ``chk``
        names the checker a mismatch fails."""
        acc = await self._wr(reg.addr, value)
        got = await self._word(reg, chk=chk)
        assert acc.resp == RESP_OKAY and got == value & reg.mask, (
            f"{chk} FAIL: {reg.name}: 32-bit write of 0x{value:08x} answered {acc.resp_name} and read "
            f"back 0x{got:08x}, expected 0x{value & reg.mask:08x}"
        )

    async def run_scenario(self) -> None:
        cfg = SepAbrAccessSizeCfg(self.random_seed())
        self.logger.info("abr access size: %s", cfg.summary())
        await self.bring_up_no_cpu()
        err_start = self._ahb_counts()[2]
        self._ahb_accesses = 0
        self._ahb_live = 0
        self._xfers: Counter[tuple[str, int]] = Counter()
        self.abr = SepAbrBus(self)
        await self.abr.capture_identity(BUS, lambda acc: self._one(acc, RESP_OKAY))
        top: Any = cocotb.top
        self.clk = top.clk_i
        self.watch = AbrBusWatch((BUS,))
        self.watch.start()
        primes: dict[int, int] = {}

        try:
            entry = {
                reg.addr: await self._word(reg, chk="CHK-ABR-SIZE-RESTORE") for reg in RW_WORDS
            }
            self.logger.info(
                "INFO-ABR-SIZE entry values: %s",
                " ".join(f"{r.name}=0x{entry[r.addr]:08x}" for r in RW_WORDS),
            )

            # Graded window: from the first graded read to the end of
            # CHK-ABR-INMAP-HOLE. A failing check raises, and the finally
            # below closes the window before any later clock edge.
            open_graded_window(TEST, self.logger)
            await self._reads(cfg)
            await self._full_word_writes(cfg)
            await self._wide_writes(cfg)
            await self._partial_writes(cfg)
            await self._narrow_rw_reads(cfg)
            primes = await self._unpopulated(cfg)
            await self._inmap_holes(cfg, primes)
        finally:
            close_graded_window(self.logger)
            self.watch.stop()

        await self._name0_write()
        await self._errslv_pipelined(cfg, primes)
        await self._sideband_writes(cfg)
        await self._wrstall_pairs(cfg)
        await self._wrap_bursts(cfg)
        await self._kv_fields()

        # --- CHK-ABR-SIZE-RESTORE ---------------------------------------------
        for reg in RW_WORDS:
            await self._set(reg, entry[reg.addr], chk="CHK-ABR-SIZE-RESTORE")
        self.logger.info(
            "CHK-ABR-SIZE-RESTORE PASS: %d registers read back their entry values",
            len(RW_WORDS),
        )

        # --- CHK-ABR-AHB-HRESP ------------------------------------------------
        if not self._ahb_live:
            raise AssertionError(
                f"CTRL-MISSING ABR-AHB-TAP: no full-word access raised the transfer count "
                f"over {self._ahb_accesses} accesses"
            )
        self.logger.info(
            "CTRL-ABR-AHB-TAP seen: %d full-word accesses each raised the transfer count",
            self._ahb_live,
        )
        # --- CHK-ABR-SIZE-XFER ------------------------------------------------
        missing = [c for c in XFER_CLASSES if c not in {name for name, _ in self._xfers}]
        if missing:
            raise AssertionError(f"CTRL-MISSING ABR-SIZE-XFER: no access graded for {missing}")
        self.logger.info(
            "CHK-ABR-SIZE-XFER PASS: AHB transfers into abr_top per access: %s",
            "; ".join(f"{name}: {seen} on {n} accesses" for (name, seen), n in self._xfers.items()),
        )
        # The count from right after the bring-up, so a clock between two
        # accesses is graded as well as the clocks of each access.
        err_end = self._ahb_counts()[2]
        line = f"accesses={self._ahb_accesses} hresp_err_count start={err_start} end={err_end}"
        if err_end != err_start:
            raise AssertionError(
                f"CHK-ABR-AHB-HRESP FAIL: {line}, expected end equal to start (ABR never drives "
                "hresp to error)"
            )
        self.logger.info("CHK-ABR-AHB-HRESP PASS: %s", line)

    async def _reads(self, cfg: SepAbrAccessSizeCfg) -> None:
        # --- CHK-ABR-SIZE-RD32 ------------------------------------------------
        for w in IDENTITY_WORDS:
            acc = await self._rd(w.addr)
            assert acc.resp == RESP_OKAY and acc.data == w.value, (
                f"CHK-ABR-SIZE-RD32 FAIL: {w.name} returned {acc.resp_name} "
                f"0x{acc.data:08x}, expected 0x{w.value:08x}"
            )
        # The golden of the counter reads is the value written, not a read: each
        # counter holds its own seeded value, and the two values differ.
        counters = (ERROR_COUNT, NOTIF_COUNT)
        for reg, value in zip(counters, cfg.rd32_words, strict=True):
            acc = await self._wr(reg.addr, value)
            assert acc.resp == RESP_OKAY, (
                f"CHK-ABR-SIZE-RD32 FAIL: 32-bit write of 0x{value:08x} to {reg.name} "
                f"answered {acc.resp_name}"
            )
        got: list[int] = []
        for reg, value in zip(counters, cfg.rd32_words, strict=True):
            acc = await self._rd(reg.addr)
            got.append(acc.data)
            assert acc.resp == RESP_OKAY and acc.data == value & reg.mask, (
                f"CHK-ABR-SIZE-RD32 FAIL: 32-bit read of {reg.name} returned "
                f"{acc.resp_name} 0x{acc.data:08x}, expected the written 0x{value & reg.mask:08x}"
            )
        self.logger.info(
            "CHK-ABR-SIZE-RD32 PASS: %d identity words each read their captured value at "
            "AxSIZE=2; %s read 0x%08x and %s read 0x%08x at AxSIZE=2, the values written to "
            "them",
            len(IDENTITY_WORDS),
            ERROR_COUNT.name,
            got[0],
            NOTIF_COUNT.name,
            got[1],
        )
        await self._passed("rd32")

        # --- CHK-ABR-SIZE-RD64 ------------------------------------------------
        pairs = list(IDENTITY_PAIRS)
        for lo, hi in pairs:
            acc = await self._rd(lo.addr, nbytes=8, size=3)
            want = (hi.value << 32) | lo.value
            assert acc.resp == RESP_OKAY and acc.data == want, (
                f"CHK-ABR-SIZE-RD64 FAIL: 64-bit read at {lo.name} returned "
                f"{acc.resp_name} 0x{acc.data:016x}, expected {{{hi.name},{lo.name}}} "
                f"= 0x{want:016x}"
            )
        self.logger.info(
            "CHK-ABR-SIZE-RD64 PASS: %d 64-bit reads each returned {high word, low word} "
            "of the two registers they cover",
            len(pairs),
        )
        await self._passed("rd64_aligned")

        # --- CHK-ABR-SIZE-RD64-UNALIGNED --------------------------------------
        # AxSIZE=3 at an address with addr[2]=1: the transfer covers one
        # register, the upper half of the granule.
        for _lo, hi in pairs:
            acc, beat = await self._rd_beat(hi.addr, nbytes=4, size=3)
            want_beat = _in_lanes(hi.addr, hi.value)
            assert acc.resp == RESP_OKAY and acc.data == hi.value and beat == want_beat, (
                f"CHK-ABR-SIZE-RD64-UNALIGNED FAIL: AxSIZE=3 read at {hi.name} "
                f"(0x{hi.addr:08x}) returned {acc.resp_name} 0x{acc.data:08x} in "
                f"{_beat_txt(beat)}, expected 0x{hi.value:08x} in R beat 0x{want_beat:016x}"
            )
        self.logger.info(
            "CHK-ABR-SIZE-RD64-UNALIGNED PASS: %d AxSIZE=3 reads starting at the upper "
            "word returned that word, with the lower four byte lanes of the R beat zero",
            len(pairs),
        )
        await self._passed("rd64_bit2")

        # --- CHK-ABR-SIZE-RD-NARROW -------------------------------------------
        cells = 0
        for lo, _hi in pairs[:2]:
            for size, nbytes in ((0, 1), (1, 2)):
                for off in range(0, 8, nbytes):
                    addr = lo.addr + off
                    acc, beat = await self._rd_beat(addr, nbytes, size)
                    want = identity_bytes(addr, nbytes)
                    want_beat = _in_lanes(addr, want)
                    assert acc.resp == RESP_OKAY and acc.data == want and beat == want_beat, (
                        f"CHK-ABR-SIZE-RD-NARROW FAIL: {nbytes}-byte read at 0x{addr:08x} "
                        f"returned {acc.resp_name} 0x{acc.data:0{2 * nbytes}x} in "
                        f"{_beat_txt(beat)}, expected 0x{want:0{2 * nbytes}x} in R beat "
                        f"0x{want_beat:016x}"
                    )
                    cells += 1
        self.logger.info(
            "CHK-ABR-SIZE-RD-NARROW PASS: %d byte and halfword reads over the ML-DSA "
            "NAME and VERSION granules each returned the addressed bytes, with every other "
            "byte lane of the R beat zero",
            cells,
        )
        await self._passed("rd_narrow_b", "rd_narrow_h")

    async def _full_word_writes(self, cfg: SepAbrAccessSizeCfg) -> None:
        # --- CHK-ABR-SIZE-WR32 ------------------------------------------------
        # Each register walked to its all-ones mask and back to zero, so a
        # register that stores nothing cannot pass.
        for reg in (GLOBAL_INTR_EN, ERROR_INTR_EN):
            await self._set(reg, reg.mask, chk="CHK-ABR-SIZE-WR32")
            await self._set(reg, 0, chk="CHK-ABR-SIZE-WR32")
        for word in cfg.count_words:
            await self._set(ERROR_COUNT, word, chk="CHK-ABR-SIZE-WR32")
        self.logger.info(
            "CHK-ABR-SIZE-WR32 PASS: 32-bit writes land on %s, %s and %s",
            GLOBAL_INTR_EN.name,
            ERROR_INTR_EN.name,
            ERROR_COUNT.name,
        )
        await self._passed("wr32")

    async def _pair(self, *, chk: str) -> tuple[int, int]:
        acc = await self._rd(GLOBAL_INTR_EN.addr, nbytes=8, size=3)
        assert acc.resp == RESP_OKAY, (
            f"{chk} FAIL: 64-bit read of the pair returned {acc.resp_name}, expected OKAY"
        )
        return acc.data & 0xFFFF_FFFF, acc.data >> 32

    async def _wide_writes(self, cfg: SepAbrAccessSizeCfg) -> None:
        lo_reg, hi_reg = GLOBAL_INTR_EN, ERROR_INTR_EN
        base = lo_reg.addr

        # --- CHK-ABR-SIZE-WR64-FULL -------------------------------------------
        await self._set(lo_reg, 0, chk="CHK-ABR-SIZE-WR64-FULL")
        await self._set(hi_reg, 0, chk="CHK-ABR-SIZE-WR64-FULL")
        acc = await self._wr(base, (hi_reg.mask << 32) | lo_reg.mask, nbytes=8, size=3)
        lo = await self._word(lo_reg, chk="CHK-ABR-SIZE-WR64-FULL")
        hi = await self._word(hi_reg, chk="CHK-ABR-SIZE-WR64-FULL")
        pair = await self._pair(chk="CHK-ABR-SIZE-WR64-FULL")
        assert acc.resp == RESP_OKAY and (lo, hi) == (lo_reg.mask, hi_reg.mask) == pair, (
            f"CHK-ABR-SIZE-WR64-FULL FAIL: 64-bit write of {{0x{hi_reg.mask:x},"
            f"0x{lo_reg.mask:x}}} at 0x{base:08x} answered {acc.resp_name}; words read "
            f"back lo=0x{lo:08x} hi=0x{hi:08x}, 64-bit read {pair}"
        )
        # The counter's upper neighbour owns no register: its half of the beat
        # is discarded and it reads zero, while the low half lands whole.
        acc = await self._wr(
            ERROR_COUNT.addr, (cfg.upper_junk << 32) | cfg.count_prime, nbytes=8, size=3
        )
        cnt = await self._word(ERROR_COUNT, chk="CHK-ABR-SIZE-WR64-FULL")
        wide = await self._rd(ERROR_COUNT.addr, nbytes=8, size=3)
        assert acc.resp == wide.resp == RESP_OKAY and cnt == cfg.count_prime and wide.data == cnt, (
            f"CHK-ABR-SIZE-WR64-FULL FAIL: 64-bit write of 0x{cfg.count_prime:08x} to "
            f"{ERROR_COUNT.name} answered {acc.resp_name}; counter reads 0x{cnt:08x}, "
            f"64-bit read {wide.resp_name} 0x{wide.data:016x}, expected OKAY on both"
        )
        self.logger.info(
            "CHK-ABR-SIZE-WR64-FULL PASS: a full-strobe 64-bit write lands both words of "
            "the %s/%s pair, and all 32 bits of the low word on %s",
            lo_reg.name,
            hi_reg.name,
            ERROR_COUNT.name,
        )
        await self._passed("wr64_full", "rd64_aligned")

        # --- CHK-ABR-SIZE-WR64-LO ---------------------------------------------
        # AxSIZE=3, WSTRB=0x0F: the upper word's half of the split beat has no
        # byte enabled and must complete without touching that register.
        acc = await self._wr(base, 0, nbytes=4, size=3)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR64-LO")
        assert acc.resp == RESP_OKAY and pair == (0, hi_reg.mask), (
            f"CHK-ABR-SIZE-WR64-LO FAIL: AxSIZE=3 WSTRB=0x0F write of 0 answered "
            f"{acc.resp_name}; pair reads lo=0x{pair[0]:x} hi=0x{pair[1]:x}, expected "
            f"lo=0 hi=0x{hi_reg.mask:x}"
        )
        self.logger.info(
            "CHK-ABR-SIZE-WR64-LO PASS: AxSIZE=3 WSTRB=0x0F wrote %s alone, OKAY, %s unchanged",
            lo_reg.name,
            hi_reg.name,
        )
        await self._passed("wr64_one_word", "rd64_aligned")

        # --- CHK-ABR-SIZE-WR64-HI ---------------------------------------------
        await self._set(lo_reg, lo_reg.mask, chk="CHK-ABR-SIZE-WR64-HI")
        acc = await self._wr(hi_reg.addr, 0, nbytes=4, size=3)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR64-HI")
        assert acc.resp == RESP_OKAY and pair == (lo_reg.mask, 0), (
            f"CHK-ABR-SIZE-WR64-HI FAIL: AxSIZE=3 WSTRB=0xF0 write of 0 at "
            f"0x{hi_reg.addr:08x} answered {acc.resp_name}; pair reads lo=0x{pair[0]:x} "
            f"hi=0x{pair[1]:x}, expected lo=0x{lo_reg.mask:x} hi=0"
        )
        self.logger.info(
            "CHK-ABR-SIZE-WR64-HI PASS: AxSIZE=3 WSTRB=0xF0 wrote %s alone, OKAY, %s unchanged",
            hi_reg.name,
            lo_reg.name,
        )
        await self._passed("rd64_aligned")

        # --- CHK-ABR-SIZE-WR32-HI ---------------------------------------------
        acc = await self._wr(hi_reg.addr, hi_reg.mask, nbytes=4, size=2)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR32-HI")
        assert acc.resp == RESP_OKAY and pair == (lo_reg.mask, hi_reg.mask), (
            f"CHK-ABR-SIZE-WR32-HI FAIL: AxSIZE=2 WSTRB=0xF0 write at 0x{hi_reg.addr:08x} "
            f"answered {acc.resp_name}; pair reads lo=0x{pair[0]:x} hi=0x{pair[1]:x}"
        )
        clear = await self._wr(hi_reg.addr, 0, nbytes=4, size=2)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR32-HI")
        assert clear.resp == RESP_OKAY and pair == (lo_reg.mask, 0), (
            f"CHK-ABR-SIZE-WR32-HI FAIL: clearing {hi_reg.name} answered {clear.resp_name}, "
            f"expected OKAY, and left pair {pair}, expected ({lo_reg.mask}, 0)"
        )
        self.logger.info(
            "CHK-ABR-SIZE-WR32-HI PASS: AxSIZE=2 writes at addr[2]=1 (WSTRB=0xF0) set and "
            "cleared %s, OKAY, %s unchanged",
            hi_reg.name,
            lo_reg.name,
        )
        await self._passed("wr32", "rd64_aligned")

    async def _partial_writes(self, cfg: SepAbrAccessSizeCfg) -> None:
        # --- CHK-ABR-SIZE-WR-PARTIAL ------------------------------------------
        # (register, primed value, data written): the complement of the prime
        # on every byte, so a partial write that reached the register moves it.
        targets = (
            (GLOBAL_INTR_EN, GLOBAL_INTR_EN.mask, 0),
            (ERROR_INTR_EN, ERROR_INTR_EN.mask, 0),
            (ERROR_COUNT, cfg.count_prime, ~cfg.count_prime & 0xFFFF_FFFF),
        )
        cells = 0
        for reg, prime, data in targets:
            await self._set(reg, prime, chk="CHK-ABR-SIZE-WR-PARTIAL")
            for off, nbytes, size in PARTIAL_RUNS:
                addr = reg.addr + off
                chunk = (data >> (8 * off)) & ((1 << (8 * nbytes)) - 1)
                acc = await self._wr(addr, chunk, nbytes=nbytes, size=size, expect=RESP_SLVERR)
                got = await self._word(reg, chk="CHK-ABR-SIZE-WR-PARTIAL")
                assert acc.resp == RESP_SLVERR and got == prime, (
                    f"CHK-ABR-SIZE-WR-PARTIAL FAIL: {nbytes}-byte write at 0x{addr:08x} "
                    f"(WSTRB=0x{_strobe(addr, nbytes):02x}) answered {acc.resp_name}, "
                    f"expected SLVERR; {reg.name} reads 0x{got:08x}, primed 0x{prime:08x}"
                )
                cells += 1
        self.logger.info(
            "CHK-ABR-SIZE-WR-PARTIAL PASS: %d partial-word writes (8 strobe patterns on "
            "each of %d registers, both halves of the granule) answered SLVERR and left "
            "the register unchanged",
            cells,
            len(targets),
        )
        await self._passed("wr_partial_slverr")

        # --- CHK-ABR-SIZE-WR64-MIXED ------------------------------------------
        # A 64-bit beat whose strobe covers one word whole and the other in
        # part: two 32-bit accesses, low first. The whole word lands, the
        # partial one is refused, and the one response is the error.
        lo_reg, hi_reg = GLOBAL_INTR_EN, ERROR_INTR_EN
        await self._set(lo_reg, 0, chk="CHK-ABR-SIZE-WR64-MIXED")
        await self._set(hi_reg, hi_reg.mask, chk="CHK-ABR-SIZE-WR64-MIXED")
        acc = await self._wr(lo_reg.addr, lo_reg.mask, nbytes=7, size=3, expect=RESP_SLVERR)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR64-MIXED")
        assert acc.resp == RESP_SLVERR and pair == (lo_reg.mask, hi_reg.mask), (
            f"CHK-ABR-SIZE-WR64-MIXED FAIL: WSTRB=0x7F write answered {acc.resp_name}, "
            f"expected SLVERR; pair reads lo=0x{pair[0]:x} hi=0x{pair[1]:x}, expected "
            f"lo=0x{lo_reg.mask:x} (whole word written) hi=0x{hi_reg.mask:x} (refused)"
        )
        await self._set(lo_reg, lo_reg.mask, chk="CHK-ABR-SIZE-WR64-MIXED")
        acc = await self._wr(lo_reg.addr + 2, 0, nbytes=6, size=3, expect=RESP_SLVERR)
        pair = await self._pair(chk="CHK-ABR-SIZE-WR64-MIXED")
        assert acc.resp == RESP_SLVERR and pair == (lo_reg.mask, 0), (
            f"CHK-ABR-SIZE-WR64-MIXED FAIL: WSTRB=0xFC write answered {acc.resp_name}, "
            f"expected SLVERR; pair reads lo=0x{pair[0]:x} hi=0x{pair[1]:x}, expected "
            f"lo=0x{lo_reg.mask:x} (refused) hi=0 (whole word written)"
        )
        self.logger.info(
            "CHK-ABR-SIZE-WR64-MIXED PASS: WSTRB=0x7F and 0xFC each wrote the whole word "
            "they cover, left the partial word unchanged, and answered SLVERR"
        )
        await self._passed("wr64_mixed", "rd64_aligned")

    async def _narrow_rw_reads(self, cfg: SepAbrAccessSizeCfg) -> None:
        # --- CHK-ABR-SIZE-RD-NARROW-RW ----------------------------------------
        await self._set(ERROR_COUNT, cfg.count_prime, chk="CHK-ABR-SIZE-RD-NARROW-RW")
        cells = 0
        for size, nbytes in ((0, 1), (1, 2)):
            for off in range(0, 4, nbytes):
                addr = ERROR_COUNT.addr + off
                acc, beat = await self._rd_beat(addr, nbytes, size)
                want = (cfg.count_prime >> (8 * off)) & ((1 << (8 * nbytes)) - 1)
                want_beat = _in_lanes(addr, want)
                assert acc.resp == RESP_OKAY and acc.data == want and beat == want_beat, (
                    f"CHK-ABR-SIZE-RD-NARROW-RW FAIL: {nbytes}-byte read at +{off} of "
                    f"{ERROR_COUNT.name} returned {acc.resp_name} 0x{acc.data:x} in "
                    f"{_beat_txt(beat)}, expected 0x{want:x} in R beat 0x{want_beat:016x}"
                )
                cells += 1
        self.logger.info(
            "CHK-ABR-SIZE-RD-NARROW-RW PASS: %d byte and halfword reads of %s = 0x%08x "
            "returned the addressed bytes, with every other byte lane of the R beat zero",
            cells,
            ERROR_COUNT.name,
            cfg.count_prime,
        )
        await self._passed("rd_narrow_b", "rd_narrow_h")

    async def _live_image(self, primes: dict[int, int], *, chk: str) -> list[str]:
        """Every graded register against its primed or captured value."""
        moved = []
        for reg in RW_WORDS:
            got = await self._word(reg, chk=chk)
            if got != primes[reg.addr]:
                moved.append(f"{reg.name} 0x{primes[reg.addr]:08x}->0x{got:08x}")
        for w in IDENTITY_WORDS:
            got = await self._word(w, chk=chk)
            if got != w.value:
                moved.append(f"{w.name} 0x{w.value:08x}->0x{got:08x}")
        return moved

    async def _unpopulated(self, cfg: SepAbrAccessSizeCfg) -> dict[int, int]:
        """Unpopulated offsets past the register map, per [[abr-aperture-decode]]."""
        dead = (*DEAD_WORDS, *cfg.dead_rand)
        # Prime every read-write register with a value that has a set bit in
        # every byte it holds, so an aliased read returns data and an aliased
        # write that lands on any byte moves it. The _set readbacks are the
        # live control: the same registers accept a word write here.
        primes = {
            GLOBAL_INTR_EN.addr: GLOBAL_INTR_EN.mask,
            ERROR_INTR_EN.addr: ERROR_INTR_EN.mask,
            NOTIF_INTR_EN.addr: NOTIF_INTR_EN.mask,
            ERROR_COUNT.addr: cfg.count_prime,
            NOTIF_COUNT.addr: ~cfg.count_prime & 0xFFFF_FFFF,
        }
        for reg in RW_WORDS:
            await self._set(reg, primes[reg.addr], chk="CHK-ABR-UNPOP-RD")
        self.logger.info(
            "INFO-ABR-UNPOP live control: %d read-write registers primed and read back; "
            "probing %d dead words past +0x%x (%s)",
            len(RW_WORDS),
            len(dead),
            ABR_MAP_END,
            " ".join(f"0x{a:08x}" for a in dead),
        )

        # --- CHK-ABR-UNPOP-RD -------------------------------------------------
        stated: set[str] = set()
        for addr in dead:
            exp = _unbacked(addr, "r")
            stated.add(exp.cell)
            refused = exp.resp != RESP_OKAY
            acc, beat = await self._rd_beat(addr, 4, 2, expect=exp.resp)
            # The map states every lane of an OKAY beat (zero) but only the
            # addressed word of a refused one.
            assert acc.resp == exp.resp and acc.data == exp.rdata and (refused or beat == 0), (
                f"CHK-ABR-UNPOP-RD FAIL: 32-bit read at unpopulated 0x{addr:08x} returned "
                f"{acc.resp_name} 0x{acc.data:08x} in {_beat_txt(beat)}; the SEP memory map "
                f"states {exp.cell} ({exp.row}, {exp.column})"
            )
        self.logger.info(
            "CHK-ABR-UNPOP-RD PASS: %d 32-bit reads past the register map answered as the "
            "SEP memory map states (%s), while every read-write register held a nonzero value",
            len(dead),
            "; ".join(sorted(stated)),
        )
        await self._passed("past_extent_rd")

        # --- CHK-ABR-UNPOP-WR -------------------------------------------------
        for addr in dead:
            exp_wr, exp_rd = _unbacked(addr, "w"), _unbacked(addr, "r")
            # All ones moves a counter primed with no 0xFF byte; zero moves an
            # enable register primed with its whole mask.
            acc = await self._wr(addr, 0xFFFF_FFFF, expect=exp_wr.resp)
            back = await self._rd(addr, expect=exp_rd.resp)
            zero = await self._wr(addr, 0, expect=exp_wr.resp)
            moved = await self._live_image(primes, chk="CHK-ABR-UNPOP-WR")
            assert (
                acc.resp == exp_wr.resp
                and back.resp == exp_rd.resp
                and back.data == exp_rd.rdata
                and zero.resp == exp_wr.resp
            ), (
                f"CHK-ABR-UNPOP-WR FAIL: word writes of 0xffffffff and 0x0 at unpopulated "
                f"0x{addr:08x} answered {acc.resp_name} and {zero.resp_name}, and the word "
                f"reads back {back.resp_name} 0x{back.data:08x}; the SEP memory map states "
                f"{exp_wr.cell} ({exp_wr.row}, {exp_wr.column})"
            )
            assert not moved, (
                f"CHK-ABR-UNPOP-WR FAIL: word writes at unpopulated 0x{addr:08x} moved "
                f"live register(s): {', '.join(moved)}"
            )
        self.logger.info(
            "CHK-ABR-UNPOP-WR PASS: all-ones and zero word writes at %d words past the register "
            "map answered and read back as the SEP memory map states, and left all %d read-write and %d identity "
            "registers unchanged",
            len(dead),
            len(RW_WORDS),
            len(IDENTITY_WORDS),
        )
        await self._passed("past_extent_wr", "past_extent_rd")

        # --- CHK-ABR-UNPOP-PARTIAL --------------------------------------------
        fails: list[str] = []
        codes: set[int] = set()
        cells = 0
        for base in (ABR_BASE + ABR_MAP_END, ABR_BASE + ABR_WINDOW_SIZE - 4):
            for off, nbytes, size in DEAD_PARTIAL:
                addr = base + off
                want = _partial_resp(addr)
                codes.add(want)
                acc = await self._wr(
                    addr, (1 << (8 * nbytes)) - 1, nbytes=nbytes, size=size, expect=want
                )
                moved = await self._live_image(primes, chk="CHK-ABR-UNPOP-PARTIAL")
                cells += 1
                self.logger.info(
                    "INFO-ABR-UNPOP-PARTIAL %d-byte write at 0x%08x WSTRB=0x%02x -> %s",
                    nbytes,
                    addr,
                    _strobe(addr, nbytes),
                    acc.resp_name,
                )
                if acc.resp != want:
                    fails.append(
                        f"{nbytes}-byte write at 0x{addr:08x} "
                        f"(WSTRB=0x{_strobe(addr, nbytes):02x}) answered {acc.resp_name}, "
                        f"expected {RESP_NAME.get(want, str(want))}"
                    )
                if moved:
                    fails.append(f"{nbytes}-byte write at 0x{addr:08x} moved {', '.join(moved)}")
        assert not fails, (
            "CHK-ABR-UNPOP-PARTIAL FAIL: adams_bridge.adoc [[abr-aperture-decode]] refuses a "
            "partial-word write past the register map: " + "; ".join(fails)
        )
        self.logger.info(
            "CHK-ABR-UNPOP-PARTIAL PASS: %d partial-word writes past the register map "
            "were refused with %s and left every graded register unchanged",
            cells,
            "/".join(sorted(RESP_NAME.get(c, str(c)) for c in codes)),
        )
        await self._passed("past_extent_partial_wr")
        return primes

    async def _inmap_holes(self, cfg: SepAbrAccessSizeCfg, primes: dict[int, int]) -> None:
        """In-extent words that no register or memory owns, per [[abr-aperture-decode]]."""
        # --- CHK-ABR-INMAP-HOLE -----------------------------------------------
        # hw/sys/sep/doc/adams_bridge.adoc:112-113: a malformed ABR register
        # address inside the extent returns no bus error. The response codes
        # and the read data (0x0) are the default hole response of the SEP
        # register description, hw/sys/sep/regs/include/sep_memory_map.rdl:11,16
        # (ocah_hole_resp, which the abr lines :38-39 do not override), read through
        # env/sep_decode_resp.py. Each word is read, written with all ones and read
        # back (no storage at the word), written with zero (an aliased write
        # clears bits of a primed register), and every graded
        # register is read against its primed or captured value. Positive
        # probe: one AW handshake at the word on the s_axi pins per write.
        rec = self.watch.rec[BUS]
        lines: list[str] = []
        for addr in (INMAP_COUNTER_HOLE, cfg.inmap_hole):
            exp_rd, exp_wr = _unbacked(addr, "r"), _unbacked(addr, "w")
            want_beat = _in_lanes(addr, exp_rd.rdata)
            rd, beat = await self._rd_beat(addr, 4, 2, expect=exp_rd.resp)
            aw_mark = len(rec.aw)
            wr_ones = await self._wr(addr, 0xFFFF_FFFF, expect=exp_wr.resp)
            back = await self._rd(addr, expect=exp_rd.resp)
            wr_zero = await self._wr(addr, 0, expect=exp_wr.resp)
            aw_hits = sum(1 for _cyc, _id, a in rec.aw[aw_mark:] if a == addr)
            moved = await self._live_image(primes, chk="CHK-ABR-INMAP-HOLE")
            line = (
                f"0x{addr:08x}: rd {rd.resp_name} 0x{rd.data:08x} {_beat_txt(beat)}; "
                f"wr 0xffffffff {wr_ones.resp_name}; readback {back.resp_name} "
                f"0x{back.data:08x}; wr 0x0 {wr_zero.resp_name}; aw_seen={aw_hits}; "
                f"moved={moved or 'none'}"
            )
            assert (
                rd.resp == exp_rd.resp
                and rd.data == exp_rd.rdata
                and beat == want_beat
                and wr_ones.resp == exp_wr.resp
                and back.resp == exp_rd.resp
                and back.data == exp_rd.rdata
                and wr_zero.resp == exp_wr.resp
                and aw_hits == 2
                and not moved
            ), (
                f"CHK-ABR-INMAP-HOLE FAIL: {line}; the SEP memory map states {exp_rd.cell} "
                f"(sep_memory_map.rdl:11,16, {exp_rd.row}, {exp_rd.column}), R beat "
                f"0x{want_beat:016x}, two AW handshakes, no graded register moved"
            )
            lines.append(line)
        self.logger.info(
            "CHK-ABR-INMAP-HOLE PASS: AxSIZE=2 accesses at %d in-extent words no register "
            "or memory owns answered as the SEP memory map states (%s, sep_memory_map.rdl:11,16) "
            "and moved no graded register: %s",
            len(lines),
            _unbacked(INMAP_COUNTER_HOLE, "r").cell,
            " | ".join(lines),
        )
        await self._passed("inmap_hole_rd", "inmap_hole_wr")

    async def _errslv_pipelined(self, cfg: SepAbrAccessSizeCfg, primes: dict[int, int]) -> None:
        """64-bit reads and writes past the map end, several outstanding at once.

        ``seq_lib/sep_axi_held_pipe_seq.py`` issues them: RREADY is held while
        the reads go out; W, then BREADY, is held while the writes go out.
        """
        drv = self.abr.driver(BUS)
        watch = AbrBusWatch((BUS,))
        rec = watch.rec[BUS]
        x0, _w0, e0 = self._ahb_counts()
        watch.start()
        try:
            rd_evs = await held_reads(drv, rec, cfg.pipe_rd, length=8, size=3)
            x1, _w1, e1 = self._ahb_counts()
            w_task = cocotb.start_soon(_capture_w(bursts=len(cfg.pipe_wr)))
            held = await held_writes(
                drv,
                rec,
                BUS,
                [(addr, aid, data.to_bytes(8, "little")) for addr, aid, data in cfg.pipe_wr],
                size=3,
            )
            wr_evs = held.evs
            x2, _w2, e2 = self._ahb_counts()
        finally:
            watch.stop()
        self._ahb_accesses += len(rd_evs) + len(wr_evs)
        if e2 != e0:
            raise AssertionError(
                f"CHK-ABR-AHB-HRESP FAIL: pipelined accesses past the map end raised "
                f"hresp_err_clocks={e2 - e0}, expected 0 (ABR never drives hresp to error)"
            )

        # --- CTRL-ABR-ERRSLV-PIPE ---------------------------------------------
        ctrl = (
            f"ar_before_first_r={rec.ar_before_first_r} r_stall_clocks={rec.r_stall_cycles} "
            f"max_rd_outstanding={rec.max_rd_outstanding} max_outstanding={rec.max_outstanding} "
            f"aw_in_w_hold={held.aw_in_w_hold} w_in_w_hold={held.w_in_w_hold} "
            f"max_wr_outstanding={rec.max_wr_outstanding} wr_in_b_hold={held.wr_in_b_hold} "
            f"b_stall_clocks={rec.b_stall_cycles}"
        )
        w_beats = [data for _strb, data in take_handshake(w_task) or []]
        for what, seen, issued in (
            ("AR (id, addr)", [r[1:] for r in rec.ar], [(i, a) for a, i in cfg.pipe_rd]),
            ("AW (id, addr)", [r[1:] for r in rec.aw], [(i, a) for a, i, _d in cfg.pipe_wr]),
            ("WDATA", w_beats, [f"{d:064b}" for _a, _i, d in cfg.pipe_wr]),
        ):
            if seen != issued:
                raise AssertionError(
                    f"CTRL-MISSING ABR-ERRSLV-PIPE: s_axi {what} {seen}, expected {issued}"
                )
        if not (
            rec.ar_before_first_r >= 2
            and rec.r_stall_cycles > 0
            and held.aw_in_w_hold >= 1
            and held.w_in_w_hold == 0
            and held.wr_in_b_hold >= 2
            and rec.b_stall_cycles > 0
        ):
            raise AssertionError(
                f"CTRL-MISSING ABR-ERRSLV-PIPE: {ctrl}; expected at least two reads accepted "
                "before the first R beat with R held, at least one AW and no W handshake "
                "while W was held, and at least two writes outstanding at the end of the B hold "
                "with B stalled"
            )
        self.logger.info(
            "CTRL-ABR-ERRSLV-PIPE seen: %s; %d AR and %d AW handshakes carried the drawn IDs and "
            "addresses, %d W beats the drawn data",
            ctrl,
            len(rec.ar),
            len(rec.aw),
            len(w_beats),
        )

        # --- CHK-ABR-ERRSLV-PIPE-RD -------------------------------------------
        # adams_bridge.adoc:87-88 and the SEP memory map's past-extent cell
        # (sep_memory_map.rdl:38, through env/sep_decode_resp.py) give the code
        # and the word data; :68-69 make a 64-bit read two word reads.
        fails: list[str] = []
        for (addr, aid), ev in zip(cfg.pipe_rd, rd_evs, strict=True):
            exp = _unbacked(addr, "r")
            if not ev.is_set():
                fails.append(f"read 0x{addr:08x} id={aid}: no response")
                continue
            resp = worst_resp(ev.data.resp)
            data = int.from_bytes(bytes(ev.data.data), "little")
            want = (exp.rdata << 32) | exp.rdata
            if exp.column != "Past Extent" or resp != exp.resp or data != want:
                fails.append(
                    f"read 0x{addr:08x} id={aid}: {RESP_NAME.get(resp, str(resp))} "
                    f"0x{data:016x}, the map states {exp.cell} ({exp.column}), "
                    f"data 0x{want:016x}"
                )
        if x1 != x0:
            fails.append(f"abr_top AHB transfers moved by {x1 - x0}, expected 0")
        if fails:
            raise AssertionError("CHK-ABR-ERRSLV-PIPE-RD FAIL: " + "; ".join(fails))
        self.logger.info(
            "CHK-ABR-ERRSLV-PIPE-RD PASS: %d 64-bit reads past the map end, at least two "
            "outstanding with R held, each answered %s with 0x%08x in both words and no "
            "AHB transfer into abr_top",
            len(rd_evs),
            _unbacked(cfg.pipe_rd[0][0], "r").cell,
            _unbacked(cfg.pipe_rd[0][0], "r").rdata,
        )

        # --- CHK-ABR-ERRSLV-PIPE-WR -------------------------------------------
        moved = await self._live_image(primes, chk="CHK-ABR-ERRSLV-PIPE-WR")
        fails = []
        for (addr, aid, _data), ev in zip(cfg.pipe_wr, wr_evs, strict=True):
            exp = _unbacked(addr, "w")
            if not ev.is_set():
                fails.append(f"write 0x{addr:08x} id={aid}: no response")
                continue
            resp = worst_resp(ev.data.resp)
            if exp.column != "Past Extent" or resp != exp.resp:
                fails.append(
                    f"write 0x{addr:08x} id={aid}: {RESP_NAME.get(resp, str(resp))}, the map "
                    f"states {exp.cell} ({exp.column})"
                )
        if x2 != x1:
            fails.append(f"abr_top AHB transfers moved by {x2 - x1}, expected 0")
        if moved:
            fails.append(f"moved {', '.join(moved)}")
        if fails:
            raise AssertionError("CHK-ABR-ERRSLV-PIPE-WR FAIL: " + "; ".join(fails))
        self.logger.info(
            "CHK-ABR-ERRSLV-PIPE-WR PASS: %d 64-bit writes past the map end, at least two "
            "outstanding with W then B held, each answered %s, no AHB transfer into abr_top, "
            "no graded register moved",
            len(wr_evs),
            _unbacked(cfg.pipe_wr[0][0], "w").cell,
        )

    async def _sideband_writes(self, cfg: SepAbrAccessSizeCfg) -> None:
        """AW/W sideband from the SMN inbound master, through an inbound filter entry."""
        await self.abr.open_m_axi_window(write=True)
        try:
            await self._sideband_legs(cfg)
        finally:
            await SepInboundFilter(self).disable_all()

    async def _sideband_legs(self, cfg: SepAbrAccessSizeCfg) -> None:
        # --- CHK-ABR-SIDEBAND-WR ----------------------------------------------
        # The inbound filter matches only NS and the source ID
        # (hw/sys/sep/doc/fabric.adoc:255-257), the filters ignore AxUSER[11:4]
        # and WUSER carries no defined attribute
        # (doc/integrator/src/smu-composition.adoc:237-240).
        # adams_bridge.adoc:67 (a 32-bit access writes one register) and
        # :90-91 (no permission check) state no attribute condition; the
        # counter is sw = rw over 32 bits (abr_reg.rdl intr_count_t, lines
        # 624-654), so it reads back the value written.
        reg = ERROR_COUNT
        lines: list[str] = []
        for sb, data in zip(cfg.sideband, cfg.sb_data[:2], strict=True):
            aw_task = cocotb.start_soon(capture_ax("aw", EXT))
            w_task = cocotb.start_soon(capture_wuser(EXT))
            acc = await self._access(AbrAccess(EXT, "wr", reg.addr, wdata=data), sb=sb)
            aw, wuser = take_handshake(aw_task), take_handshake(w_task)
            seen = None if aw is None else {f: aw[f] for f in SIDEBAND_AW}
            want = {f: sb[f] for f in SIDEBAND_AW}
            if seen != want or wuser != [sb["wuser"]]:
                raise AssertionError(
                    f"CTRL-MISSING ABR-SIDEBAND-AW: aw={seen} wuser={wuser}, drawn {want} "
                    f"wuser=0x{sb['wuser']:x}"
                )
            got = await self._word(reg, chk="CHK-ABR-SIDEBAND-WR")
            line = (
                f"{' '.join(f'{k}=0x{v:x}' for k, v in sb.items())} wdata=0x{data:08x} "
                f"resp={acc.resp_name} readback=0x{got:08x}"
            )
            if acc.resp != RESP_OKAY or got != data & reg.mask:
                raise AssertionError(
                    f"CHK-ABR-SIDEBAND-WR FAIL: 32-bit write to {reg.name}: {line}; expected "
                    f"OKAY and readback 0x{data & reg.mask:08x}"
                )
            lines.append(line)
        self.logger.info(
            "CTRL-ABR-SIDEBAND-AW seen: %d writes carried the drawn AW and W fields at the "
            "%s handshake",
            len(lines),
            EXT,
        )
        self.logger.info(
            "CHK-ABR-SIDEBAND-WR PASS: %d 32-bit writes on %s to %s with complementary "
            "sideband sets each answered OKAY and read back the value written: %s",
            len(lines),
            EXT,
            reg.name,
            " | ".join(lines),
        )

        # --- CHK-ABR-SIDEBAND-LOCK / INFO-ABR-SIDEBAND-LOCK --------------------
        # adams_bridge.adoc:53 makes the port an AXI4 slave. AMBA AXI IHI 0022
        # Issue E: an exclusive write with no matching exclusive read answers
        # OKAY, from a slave with an exclusive monitor (A7.2.3) and from one
        # without (A7.2.5); the word is exclusive-legal (A7.2.4). The wrapper path is AXI4-Lite
        # to AHB (adams_bridge.adoc:57-59) and AXI4-Lite has no exclusive access (IHI 0022
        # B1.1). Whether the write updates the register depends on an exclusive monitor in
        # the fabric before the wrapper, which no SEP document states, so the landing is INFO.
        data = cfg.sb_data[2]
        if not exclusive_legal(reg.addr, 4, 1):
            raise AssertionError(f"AWLOCK leg: 0x{reg.addr:08x} is not an exclusive-legal word")
        aw_task = cocotb.start_soon(capture_ax("aw", EXT))
        acc = await self._access(
            AbrAccess(EXT, "wr", reg.addr, wdata=data), sb={"lock": 1}, tap=False
        )
        aw = take_handshake(aw_task)
        # --- CTRL-ABR-SIDEBAND-LOCK-AW ----------------------------------------
        seen_lock = None if aw is None else aw["lock"]
        if seen_lock != 1:
            raise AssertionError(
                f"CTRL-MISSING ABR-SIDEBAND-LOCK-AW: AWLOCK={seen_lock} at the {EXT} AW "
                f"handshake of the write to 0x{reg.addr:08x}, expected 1"
            )
        self.logger.info(
            "CTRL-ABR-SIDEBAND-LOCK-AW seen: AWLOCK=1 at the %s AW handshake of the write to "
            "0x%08x",
            EXT,
            reg.addr,
        )
        got = await self._word(reg, chk="CHK-ABR-SIDEBAND-LOCK")
        if acc.resp != RESP_OKAY:
            raise AssertionError(
                f"CHK-ABR-SIDEBAND-LOCK FAIL: AWLOCK=1 32-bit write of 0x{data:08x} to "
                f"{reg.name} with no exclusive read before it answered {acc.resp_name}, "
                "expected OKAY"
            )
        self.logger.info(
            "CHK-ABR-SIDEBAND-LOCK PASS: AWLOCK=1 32-bit write to %s with no exclusive read "
            "before it answered OKAY",
            reg.name,
        )
        self.logger.info(
            "INFO-ABR-SIDEBAND-LOCK: after the AWLOCK=1 write of 0x%08x, %s reads 0x%08x (%s)",
            data,
            reg.name,
            got,
            "written" if got == data else "not written",
        )

    async def _wrstall_pairs(self, cfg: SepAbrAccessSizeCfg) -> None:
        """A 32-bit write to an external family while a MLDSA_PUBKEY read is in flight.

        The accesses go straight to the VIP master so that they overlap; the
        SEP sequencer awaits each access. Each read and each write is first
        issued alone, for the wait-clock reference of INFO-ABR-WRSTALL.
        """
        lone: dict[tuple[int, str], int] = {}

        async def alone(acc: AbrAccess) -> int:
            ax = cocotb.start_soon(capture_ax("ar" if acc.op == "rd" else "aw", BUS))
            x0, w0, e0 = self._ahb_counts()
            await self.abr.run(acc)
            x1, w1, e1 = self._ahb_counts()
            hs = take_handshake(ax) or {}
            if (hs.get("id"), hs.get("addr")) != (acc.axi_id, acc.addr):
                raise AssertionError(
                    f"CTRL-MISSING ABR-WRSTALL-PAIR: {acc.describe()} issued alone: s_axi "
                    f"handshake {hs}, expected id={acc.axi_id} addr=0x{acc.addr:08x}"
                )
            self._grade_wrstall(acc, e1 - e0)
            self._grade_xfers(acc, x1 - x0)
            return w1 - w0

        for _fam, _gap, (raddr, rid), (waddr, wid, data) in cfg.wrstall:
            lone[(raddr, "rd")] = await alone(AbrAccess(BUS, "rd", raddr, axi_id=rid))
            lone[(waddr, "wr")] = await alone(AbrAccess(BUS, "wr", waddr, axi_id=wid, wdata=data))

        pairs: list[str] = []
        offsets: dict[str, set[int]] = {fam: set() for fam in WRSTALL_FAMILIES}
        for fam, gap, (raddr, rid), (waddr, wid, data) in cfg.wrstall:
            rd = AbrAccess(BUS, "rd", raddr, axi_id=rid)
            wr = AbrAccess(BUS, "wr", waddr, axi_id=wid, wdata=data)
            watch = AbrBusWatch((BUS,))
            rec = watch.rec[BUS]
            x0, w0, e0 = self._ahb_counts()
            watch.start()
            try:
                rd_task = cocotb.start_soon(self.abr.run(rd))
                if gap:
                    await ClockCycles(self.clk, gap)
                wr_task = cocotb.start_soon(self.abr.run(wr))
                await rd_task
                await wr_task
                await ClockCycles(self.clk, BEAT_WAIT_CYCLES)
            finally:
                watch.stop()
            x1, w1, e1 = self._ahb_counts()
            self._grade_wrstall(rd, e1 - e0)
            self._grade_wrstall(wr, 0)

            # --- CTRL-ABR-WRSTALL-PAIR ----------------------------------------
            ar_at = rec.ar[0][0] if rec.ar else None
            aw_at = rec.aw[0][0] if rec.aw else None
            r_at = rec.r[0][0] if rec.r else None
            ids = ([r[1:] for r in rec.ar], [r[1:] for r in rec.aw])
            ctrl = (
                f"{fam} gap={gap} ar_cycle={ar_at} aw_cycle={aw_at} first_r_cycle={r_at} "
                f"ar(id,addr)={ids[0]} aw(id,addr)={ids[1]} "
                f"max_outstanding={rec.max_outstanding} xfer_delta={x1 - x0}"
            )
            if (
                ar_at is None
                or aw_at is None
                or r_at is None
                or aw_at >= r_at
                or rec.max_outstanding < 2
                or x1 - x0 != 2
                or ids != ([(rid, raddr)], [(wid, waddr)])
            ):
                raise AssertionError(
                    f"CTRL-MISSING ABR-WRSTALL-PAIR: {ctrl}; expected the write's AW accepted "
                    "before the read's R beat, at least two accesses outstanding at once, "
                    "two AHB transfers into abr_top and the drawn IDs and addresses"
                )
            offsets[fam].add(aw_at - ar_at)
            added = (w1 - w0) - lone[(raddr, "rd")] - lone[(waddr, "wr")]
            pairs.append(
                f"{ctrl} rd=0x{raddr:08x} data=0x{rd.data:08x} wr=0x{waddr:08x} "
                f"wait_clocks={w1 - w0} lone_rd={lone[(raddr, 'rd')]} "
                f"lone_wr={lone[(waddr, 'wr')]} added={added}"
            )

        n = len(cfg.wrstall)
        gaps = " ".join(f"{fam}={sorted(seen)}" for fam, seen in offsets.items())
        if any(seen != set(WRSTALL_GAPS) for seen in offsets.values()):
            raise AssertionError(
                f"CTRL-MISSING ABR-WRSTALL-PAIR: AR to AW handshake clocks {gaps}, expected "
                f"{list(WRSTALL_GAPS)} for each write target"
            )
        self.logger.info(
            "CTRL-ABR-WRSTALL-PAIR seen: %d pairs, each write's AW accepted on s_axi before "
            "the read's R beat, at least two accesses outstanding at once, each pair two AHB "
            "transfers into abr_top, each AR and AW with the drawn ID and address, AR to AW "
            "handshake clocks %s",
            n,
            gaps,
        )
        self.logger.info(
            "CHK-ABR-WRSTALL-RD PASS: %d 32-bit reads of MLDSA_PUBKEY, alone and with a write "
            "in flight, answered OKAY with no hresp error",
            2 * n,
        )
        self.logger.info(
            "CHK-ABR-WRSTALL-WR PASS: %d 32-bit writes to MLKEM_MSG and MLDSA_PUBKEY, alone "
            "and with a read in flight (AW accepted %s clocks after the AR), answered OKAY with "
            "no hresp error",
            2 * n,
            sorted(set().union(*offsets.values())),
        )
        self.logger.info("INFO-ABR-WRSTALL: %s", " | ".join(pairs))

    def _grade_wrstall(self, acc: AbrAccess, err_clocks: int) -> None:
        """CHK-ABR-WRSTALL-RD / -WR on one access, and CHK-ABR-AHB-HRESP on its window.

        adams_bridge.adoc lines 67, 81-83 and 87: an in-extent 32-bit access
        reaches ABR and reads or writes one register; lines 104-105 and 112:
        no bus error inside the extent.
        """
        self._ahb_accesses += 1
        tag = "CHK-ABR-WRSTALL-RD" if acc.op == "rd" else "CHK-ABR-WRSTALL-WR"
        if acc.resp != RESP_OKAY:
            raise AssertionError(
                f"{tag} FAIL: {acc.describe()}, expected OKAY (a 32-bit access inside the "
                "ABR extent reads or writes one register with no bus error)"
            )
        if err_clocks:
            raise AssertionError(
                f"CHK-ABR-AHB-HRESP FAIL: {acc.describe()} hresp_err_clocks={err_clocks}, "
                "expected 0 (ABR never drives hresp to error)"
            )

    async def _access(
        self,
        acc: AbrAccess,
        *,
        burst: int | None = None,
        sb: dict[str, int] | None = None,
        tap: bool = True,
    ) -> AbrAccess:
        """One access through the SEP sequencer of ``acc.bus``; ``burst`` None keeps INCR.

        On s_axi it carries, and CTRL-ABR-LSU-AX checks at the handshake, the
        LSU attributes cpu.adoc states for a side-effect
        region (``lsu_attrs``): AxPROT 0b001 (cpu.adoc:86-95), AxCACHE 0b0000 and
        AxREGION = address[31:28] (:123-127), and SepSourceId in AxUSER (:48-49).
        WUSER carries SepSourceId as bench shaping: it has no defined attribute
        (doc/integrator/src/smu-composition.adoc:237-240). On m_axi it carries
        the AxUSER, AxPROT, AxLOCK, AxCACHE, AxQOS, AxREGION and WUSER of ``sb``;
        an absent key keeps the VIP default, and the caller grades the access.
        ``tap=False`` skips CTRL-ABR-AHB-TAP and CHK-ABR-SIZE-XFER, for an access
        whose landing no source states.
        """
        lsu = acc.bus == BUS
        if lsu:
            sb = {
                "user": SEP_SOURCE_ID,
                "prot": AXPROT_LSU,
                **lsu_attrs(acc.addr, acc.size, write=acc.op == "wr"),
            }
        sb = sb or {}

        async def issue() -> AbrAccess:
            seq = SepAxiAccessSeq(
                f"abr_{acc.bus}_{acc.op}",
                op=SepAxiOp.READ if acc.op == "rd" else SepAxiOp.WRITE,
                addr=acc.addr,
                wdata=acc.wdata,
                length=acc.nbytes,
                size=acc.size,
                burst=burst,
                axi_id=acc.axi_id,
                user=sb.get("user", 0),
                prot=sb.get("prot"),
                attrs={k: sb[k] for k in ("lock", "cache", "qos", "region", "wuser") if k in sb},
            )
            await (self.start_seq if lsu else self.start_ext_seq)(seq)
            acc.resp = seq.resp_code
            acc.timed_out = seq.timed_out
            if acc.op == "rd":
                acc.data = seq.rdata
            return acc

        channel = "ar" if acc.op == "rd" else "aw"
        ax = cocotb.start_soon(capture_ax(channel, BUS)) if lsu else None
        w_task = cocotb.start_soon(_capture_w()) if lsu and acc.op == "wr" else None
        acc = await self._one(acc, RESP_OKAY, issue=issue, tap=tap)
        if lsu:
            self._check_lsu_ax(ax, channel, acc, sb)
        if w_task is not None:
            self._check_w(w_task, acc)
        self.logger.info("INFO-ABR-SIZE %s burst=%s sideband=%s", acc.describe(), burst, sb)
        return acc

    async def _lsu_word(self, reg: AbrWord) -> int:
        """A 32-bit LSU read of ``reg`` that must answer OKAY."""
        acc = await self._access(AbrAccess(BUS, "rd", reg.addr))
        assert acc.resp == RESP_OKAY, (
            f"CHK-ABR-WRAP-WR FAIL: 32-bit LSU read of {reg.name} answered {acc.resp_name}, "
            "expected OKAY"
        )
        data: int = acc.data
        return data

    async def _wrap_bursts(self, cfg: SepAbrAccessSizeCfg) -> None:
        """WRAP bursts from the SMN inbound master, through an entry that admits bursts."""
        filt = SepInboundFilter(self)
        await filt.disable_all()
        abr = window("ABR")
        rule = SepInboundFilterCfg(entry=0, allow_addr=abr.base)
        await filt.program_rule(
            rule,
            read_allowed=True,
            write_allowed=True,
            allow_burst=True,
            end_addr=abr.end,
        )
        try:
            # --- CTRL-ABR-WRAP-ALLOW ------------------------------------------
            # A burst no entry admits answers DECERR from the filter
            # (hw/ip/axi_filter/doc/index.adoc:63, 148-153), the same code the
            # WRAP checks grade, so the entry must hold allow_burst=1.
            cfg_word = await filt.read_cpu(rule.cfg_addr)
            if not cfg_word & F_ALLOW_BURST:
                raise AssertionError(
                    f"CTRL-MISSING ABR-WRAP-ALLOW: entry {rule.entry} FILTER_CONFIG "
                    f"0x{cfg_word:08x} at 0x{rule.cfg_addr:08x}, expected allow_burst "
                    f"(0x{F_ALLOW_BURST:08x}) set"
                )
            self.logger.info(
                "CTRL-ABR-WRAP-ALLOW seen: entry %d FILTER_CONFIG 0x%08x has allow_burst set",
                rule.entry,
                cfg_word,
            )
            inflt = SepFabricTap("PR-INFLT").start()
            mark = inflt.mark()
            await self._wrap_legs(cfg)
            f_ar, f_aw = inflt.addrs(mark, "ar"), inflt.addrs(mark, "aw")
            await inflt.stop()
            want_ar, want_aw = (
                [cfg.wrap_start, MLDSA_NAME0.addr],
                [cfg.wrap_start, ERROR_COUNT.addr],
            )
            line = f"pr_inflt ar={f_ar} aw={f_aw} want ar={want_ar} aw={want_aw}"
            if f_ar != want_ar or f_aw != want_aw:
                raise AssertionError(f"CTRL-MISSING ABR-WRAP-INFLT: {line}")
            self.logger.info("CTRL-ABR-WRAP-INFLT seen: %s", line)
        finally:
            await filt.disable_all()

    async def _wrap_legs(self, cfg: SepAbrAccessSizeCfg) -> None:
        # crypto.adoc:178-181 and adams_bridge.adoc:105-110: the demux answers
        # an access whose AxLEN is non-zero with DECERR on every beat, and no
        # beat reaches an accelerator. fabric.adoc:38-39 lets only the System
        # Interface (m_axi) issue bursts; :265-267 make the entry admit them.
        regs = {r.addr: r for r in (GLOBAL_INTR_EN, ERROR_INTR_EN)}
        beats = _wrap_beats(cfg.wrap_start)
        rid, wid = cfg.wrap_ids
        nbytes = 4 * WRAP_BEATS

        async def handshake(task: Any) -> Any:
            await wait_until(task.done, BEAT_WAIT_CYCLES)
            return take_handshake(task)

        def shape(addr: int, axi_id: int, burst: int, beats_n: int) -> dict[str, int]:
            return {"addr": addr, "id": axi_id, "burst": burst, "len": beats_n - 1, "size": 2}

        def presented(hs: dict[str, int] | None, want: dict[str, int]) -> dict[str, int] | None:
            return None if hs is None else {k: hs[k] for k in want}

        def ctrl_burst(
            what: str, hs: dict[str, int] | None, extra: str = "", ok: bool = True
        ) -> None:
            """CTRL-ABR-WRAP-AX on one burst, before the check that grades it."""
            want = shape(cfg.wrap_start, rid if what == "read" else wid, BURST_WRAP, WRAP_BEATS)
            seen = f"{what} burst: {presented(hs, want)}{extra}"
            if presented(hs, want) != want or not ok:
                raise AssertionError(
                    f"CTRL-MISSING ABR-WRAP-AX: {seen}; expected {want}"
                    + (f" and {WRAP_BEATS} W beats" if extra else "")
                )
            self.logger.info("CTRL-ABR-WRAP-AX seen: %s %s", EXT, seen)

        def ctrl_plain(what: str, hs: dict[str, int] | None, want: dict[str, int]) -> None:
            """CTRL-ABR-WRAP-AX on one single-beat access, before the check that uses it."""
            seen = f"plain {what}: {presented(hs, want)}"
            if presented(hs, want) != want:
                raise AssertionError(f"CTRL-MISSING ABR-WRAP-AX: {seen}; expected {want}")
            self.logger.info(
                "CTRL-ABR-WRAP-AX seen: %s %s (AxBURST INCR %d, AxLEN 0)", EXT, seen, BURST_INCR
            )

        # --- CHK-ABR-WRAP-RD --------------------------------------------------
        name0 = MLDSA_NAME0
        ar_task = cocotb.start_soon(capture_ax("ar", EXT))
        r_task = cocotb.start_soon(capture_r_beats(rid, EXT))
        x0 = self._ahb_counts()[0]
        rd = await self._access(
            AbrAccess(EXT, "rd", cfg.wrap_start, nbytes, 2, axi_id=rid), burst=BURST_WRAP, tap=False
        )
        x1 = self._ahb_counts()[0]
        ar, r_beats = await handshake(ar_task), await handshake(r_task)
        ctrl_burst("read", ar)
        ar_task = cocotb.start_soon(capture_ax("ar", EXT))
        after_rd = await self._access(AbrAccess(EXT, "rd", name0.addr, axi_id=rid))
        ctrl_plain("read", await handshake(ar_task), shape(name0.addr, rid, BURST_INCR, 1))
        want = [(RESP_DECERR, int(i == WRAP_BEATS - 1)) for i in range(WRAP_BEATS)]
        line = (
            f"WRAP read 0x{cfg.wrap_start:08x} id={rid}: resp={rd.resp_name} "
            f"r_beats(resp,last)={r_beats} xfer_delta={x1 - x0}; then {name0.name}: "
            f"{after_rd.resp_name} 0x{after_rd.data:08x}"
        )
        if (
            rd.resp != RESP_DECERR
            or r_beats != want
            or x1 != x0
            or after_rd.resp != RESP_OKAY
            or after_rd.data != name0.value
        ):
            raise AssertionError(
                f"CHK-ABR-WRAP-RD FAIL: {line}; expected DECERR on each of {WRAP_BEATS} beats "
                f"with RLAST on the last, no AHB transfer into abr_top, then OKAY "
                f"0x{name0.value:08x}"
            )
        self.logger.info(
            "CHK-ABR-WRAP-RD PASS: a %d-beat WRAP read on %s answered DECERR on every beat, "
            "reached no accelerator, and the single-beat read after it returned the identity: %s",
            WRAP_BEATS,
            EXT,
            line,
        )

        # --- CHK-ABR-WRAP-WR --------------------------------------------------
        # The burst carries the complement of each register it covers, so a
        # beat that lands moves a read-back.
        before = {a: await self._lsu_word(regs[a]) for a in beats}
        wdata = 0
        for i, a in enumerate(beats):
            wdata |= (~before[a] & 0xFFFF_FFFF) << (32 * i)
        aw_task = cocotb.start_soon(capture_ax("aw", EXT))
        w_task = cocotb.start_soon(_capture_w(EXT))
        x0 = self._ahb_counts()[0]
        wr = await self._access(
            AbrAccess(EXT, "wr", cfg.wrap_start, nbytes, 2, axi_id=wid, wdata=wdata),
            burst=BURST_WRAP,
            tap=False,
        )
        x1 = self._ahb_counts()[0]
        aw, w_beats = await handshake(aw_task), await handshake(w_task)
        w_lanes = [_access_lanes(d, a, 4) for a, (_strb, d) in zip(beats, w_beats or [])]
        w_want = [f"{~before[a] & 0xFFFF_FFFF:032b}" for a in beats]
        ctrl_burst(
            "write",
            aw,
            f" w_beats={len(w_beats or [])} wdata={w_lanes} (want {w_want})",
            len(w_beats or []) == WRAP_BEATS and w_lanes == w_want,
        )
        after = {a: await self._lsu_word(regs[a]) for a in beats}
        count = ERROR_COUNT
        aw_task = cocotb.start_soon(capture_ax("aw", EXT))
        after_wr = await self._access(
            AbrAccess(EXT, "wr", count.addr, axi_id=wid, wdata=cfg.wrap_count)
        )
        ctrl_plain("write", await handshake(aw_task), shape(count.addr, wid, BURST_INCR, 1))
        got = await self._lsu_word(count)
        line = (
            f"WRAP write 0x{cfg.wrap_start:08x} id={wid} wdata=0x{wdata:016x}: "
            f"resp={wr.resp_name} xfer_delta={x1 - x0} "
            + " ".join(f"{regs[a].name}=0x{before[a]:08x}->0x{after[a]:08x}" for a in beats)
            + f"; then {count.name} <- 0x{cfg.wrap_count:08x}: {after_wr.resp_name} "
            f"readback=0x{got:08x}"
        )
        if (
            wr.resp != RESP_DECERR
            or x1 != x0
            or after != before
            or after_wr.resp != RESP_OKAY
            or got != cfg.wrap_count
        ):
            raise AssertionError(
                f"CHK-ABR-WRAP-WR FAIL: {line}; expected DECERR, no AHB transfer into abr_top, "
                f"both registers unchanged, then OKAY and readback 0x{cfg.wrap_count:08x}"
            )
        self.logger.info(
            "CHK-ABR-WRAP-WR PASS: a %d-beat WRAP write on %s answered DECERR, reached no "
            "accelerator and moved no register, and the single-beat write after it landed: %s",
            WRAP_BEATS,
            EXT,
            line,
        )

    async def _kv_fields(self) -> None:
        # --- CHK-ABR-KV-FIELD-WR / INFO-ABR-KV-FIELD ---------------------------
        # adams_bridge.adoc:67, 104-105 and 112: a 32-bit access inside the
        # extent reads or writes one register with no bus error. Every field
        # has a software write enable input (swwe, integration/rdl/sep/kv_def.rdl:45,
        # 61), and no SEP
        # document states when it is set or what the shim does with the fields
        # while the enable bit is 0, so the read-back is INFO.
        obs: list[str] = []
        writes = 0
        for reg, _enable, fields in KV_FIELDS:
            addr = _ABR.addr(reg)
            entry = await self._access(AbrAccess(BUS, "rd", addr))
            steps = [_kv_set(reg, fields), 0]
            if entry.data:
                steps.append(entry.data)
            seen: list[str] = []
            for value in steps:
                wr = await self._access(AbrAccess(BUS, "wr", addr, wdata=value))
                back = await self._access(AbrAccess(BUS, "rd", addr))
                writes += 1
                if wr.resp != RESP_OKAY or back.resp != RESP_OKAY or entry.resp != RESP_OKAY:
                    raise AssertionError(
                        f"CHK-ABR-KV-FIELD-WR FAIL: {reg} 0x{addr:08x}: entry read "
                        f"{entry.resp_name}, 32-bit write of 0x{value:08x} answered "
                        f"{wr.resp_name}, read-back {back.resp_name}; expected OKAY"
                    )
                seen.append(f"0x{value:08x}->0x{back.data:08x}")
            obs.append(f"{reg} entry=0x{entry.data:08x} {' '.join(seen)}")
        self.logger.info(
            "CHK-ABR-KV-FIELD-WR PASS: %d 32-bit LSU-attribute writes to the key-vault control "
            "registers, each with its read-back, answered OKAY",
            writes,
        )
        self.logger.info("INFO-ABR-KV-FIELD: written->read-back %s", " | ".join(obs))
