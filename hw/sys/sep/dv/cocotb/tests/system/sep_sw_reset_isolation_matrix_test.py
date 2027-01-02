# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SW_RESET_N subsets, its reserved bits, and the isolation sequence of every domain.

What the test proves.

Leg A. A ``SW_RESET_N`` field at 0 resets exactly its domain and a field at 1
releases it, for any subset, order and spacing of writes, and the engine state
of the other domains stays intact. Bits 63:7 have no field, so a write to them
changes no field and resets no domain; their read value is logged only.

Leg B. For each domain a ``SW_RESET_N`` assert first isolates the paths of the
table of paths isolated before each software reset. Accepted host transactions
drain. Host accesses first presented after the request rises complete with
SLVERR, and a 4-byte read returns ``0x1501A7ED``. The reset asserts only after
every path of the domain reports isolated, and a write of 1 releases reset and
isolation together. The Key Manager mailbox, the eFuse wrapper host port, the lifecycle
controller, the entropy pool and the external TRNG window have no isolate stage
and answer as in the memory map while a domain is isolated.

Leg C (``+sep_swiso_km_key_beat`` only). For each of the five destinations of
the Key Manager key path, a key-share write that the destination's key path
accepted before its isolate request rose gets its response before the
destination reset asserts, and the response is OKAY (key_manager.rdl:212-213:
only an unmapped offset inside a window answers SLVERR). Before the
destinations, the Key Manager CPU loads from and stores to an address that no
row of the Key Manager CPU memory map holds. Each access answers DECERR, which
the CPU does not see: it sets ``IRQ_STATUS.AXI_DECERR`` and not
``AXI_SLVERR``. The next access, a read of the KMCSR ``VERSION`` register,
returns its reset value with neither bit set.

Sources: ``hw/sys/sep/doc/reset_controller.adoc`` (Software Reset Register,
Isolation and Reset Sequencing, the table of paths isolated before each
software reset, Resetting the TRNG); ``hw/sys/sep/doc/crypto.adoc`` (the key
paths drain before the Key Manager or the destination enters software reset);
``hw/sys/sep/doc/clk_rst.adoc`` (Reset
Architecture); ``hw/sys/sep/regs/gen/adoc/blocks/sep_reset_ctrl.adoc``
(``SW_RESET_N``, bits 63:7 with Access "-"); ``hw/sys/sep/regs/sep.rdl:95`` and
``hw/sys/sep/regs/include/sep_memory_map.rdl:35-36`` (external TRNG window);
``hw/ip/key_manager/regs/key_manager.rdl:210,232`` (every other address answers
DECERR); ``hw/ip/key_manager/doc/index.adoc:63`` and
``hw/ip/key_manager/doc/architecture.adoc:625-626`` (an error sets
``AXI_SLVERR`` or ``AXI_DECERR`` in ``IRQ_STATUS``); ``km_csr.rdl``
(``IRQ_STATUS.AXI_DECERR`` sticky, write 1 to clear; ``VERSION`` reset);
``hw/sys/smc/doc/dfd.adoc`` (External and SEP Lanes: the isolation sequencer states on
the SEP debug bus).

Stimulus. All accesses go out on the CPU-LSU master (``s_axi``). Leg A walks a
drawn partition of the six engine domains (at least one step with two or more
domains) in a drawn order, with one write per step or one write per domain at
a drawn spacing, drawn reserved bits and a drawn write shape. When no step
writes three or more domains with TRNG among them one at a time, one more
such step follows (TRNG and two drawn engines). The walk comes after a
reserved-only leg that writes bits 63:7 in the 64-bit, high-half and low-half
shapes. A subset write uses the 64-bit lane or the low half, because a
high-half write carries no field bit. Leg B releases the Key Manager with the boot write of the open Key
Manager tests and runs single-victim passes of OTBN, AES, HMAC, KMAC and Adams
Bridge, two victim pairs (one releases the first victim first, the other the
second), a Key Manager pass and a TRNG pass with the Key Manager held. In a
pass the leaf puts host transactions in flight on the path of the victim; the
TRNG pass puts them on EDN, and has at least one read. For OTBN and AES the
first host transaction, and for TRNG the first host read, is placed from
measured latencies (``CAL-DRAIN``) so that the host isolate stage accepts it
one clock before the isolate request rises, and the master holds RREADY low
until the request rises. In the TRNG pass the hold lasts until the ESRC and
CSRNG host stages, which have nothing in flight, also report isolated (at most
``TRNG_HOLD`` clocks after the request rises), so the EDN stage completes last
(reset_controller.adoc, Resetting the TRNG: the reset waits for all three host
paths). When the isolate request of D reads 1, the leaf issues one more 4-byte
read and one more 4-byte write of the probe of D (for TRNG the ESRC probe), so
the stage first sees them after the rise. The TRNG pass always carries at
least one host read; a TRNG pass with no host traffic is not run.
Leg C runs after leg B with the POKE Key Manager image. The image first runs
one list: a load from and a store of a drawn word to ``KM_UNMAPPED_ADDR``
(address bits 31:29 and 27:17 set), the same at ``KM_UNMAPPED_ALIAS`` (that
address with the low bits of KMCSR ``VERSION``), and a load of KMCSR
``VERSION``. Each reporting
op clears ``AXI_SLVERR`` and ``AXI_DECERR`` before its access. For each destination,
in an order drawn from its own seeded stream, the image stores the drawn
non-zero words of KEY_SHARE0 and KEY_SHARE1 (the generated
``<engine>_wrapper_key`` addresses; no KEY_CTRL write) after a host sync
word. The leaf measures the beat period at the slave side of the
destination's key-path isolate stage and issues the ``SW_RESET_N`` write so
that the isolate request rises one clock after a drawn beat is accepted, plus
an attempt offset from (0, +1, -1, +2, -2, +3, -3, +4). It releases the
destination and waits for the list to finish. At most eight attempts run per
destination; the first that anchors is graded.

Probes. Approved: ``ip_rst_n[6:1]`` (``*_gated_rst_n_probe_o``). Observation
taps: ``ip_rst_n[0]`` (``km_gated_rst_n_probe_o``) and the 14-bit isolate
request and isolate-complete vectors (``crypto_isolate_req_probe_o``,
``crypto_isolated_probe_o``), read in the bench index of
``env/sep_reset_taps.py``, and the slave-side handshakes of the 14 isolate
stages (``iso_slv_{aw,ar,b,r}_hs_probe_o``, ``iso_slv_{b,r}resp_probe_o``,
``iso_slv_{ar,aw}_valid_probe_o``). The DUT port ``ext_debug_bus_o`` carries the
sequencer state of each domain on its lane 14. The handshakes of ``s_axi`` and its AWVALID and
AWID are sampled on the same clock as the taps. Leg C also samples the Key Manager key-path AW channel
(``km_key_aw_{valid,ready}_o``, KM-BUS) and reads the POKE results through
``km_sram_probe_o`` (KM-RESULT).

Checkers (log shape ``CHK-<ID> PASS|FAIL: ...``):
  CHK-SUBSET        each leg A step with two or more domains: the domains of S
                    read their RDL default after the release, every other
                    probe and unrelated register keeps its armed value.
                    Single-domain steps log ``CTRL-SUBSET``. The leaf fails
                    without ``CTRL-SUBSET-SPACED``: a step of one write per
                    domain over three or more domains with TRNG.
  CHK-SUBSET-COVER  the partition drops every one of the six taps at least once.
  CHK-SWRST-RSVD    after each write with bits 63:7 set a response arrives and
                    the 64-bit readback answers OKAY with bits 6:0 equal to the
                    written fields. The bits 63:32 write carries the complement
                    of the fields on its unstrobed lanes (bits 6:0).
                    For the earlier writes of a one-write-per-domain step, every
                    field of bits 6:0 is graded on its isolate request and
                    engine reset taps: each tap moves once per write that
                    changes its field and never otherwise. Each write goes
                    out the drawn spacing after the isolate request of the
                    domain before moves, and at that clock the requests of
                    the later domains read their old level.
  CHK-SWRST-HOLD    before the pipelined leg, with the Key Manager field at 1
                    and every domain field at 0, a word store of all ones to
                    bits 63:32, with the complement of the fields on its
                    unstrobed lanes (bits 6:0),
                    leaves the 64-bit readback of bits 6:0 unchanged. Then a
                    halfword store of all ones to bits 31:16, which strobes no
                    byte of bits 6:0, leaves them unchanged too (one more
                    CHK-SWRST-HOLD line, store=half); its response is logged
                    (INFO-SWRST-HALF).
                    Both bits 63:32 stores log ``CTRL-SWRST-FILL``: on the s_axi
                    pins, one W beat with WSTRB 0xF0, the fill on bits 6:0 and
                    the store data on bits 63:32. The other stores with
                    reserved bits and the halfword store log
                    ``CTRL-SWRST-PINS``: their AW address and size, W beats,
                    strobes and strobed data.
  CHK-SWRST-WORD    after the RDL reset value is written back, a 4-byte
                    LSU-shaped read of ``SW_RESET_N`` (AxCACHE 0, AxPROT 0b001,
                    AxLEN 0) answers OKAY with bits 6:0 equal to the written
                    fields. Control ``CTRL-SWRST-WORD-BUS``: the s_axi AR
                    handshake of that read carries exactly that shape; any
                    other shape stops the leaf.
  CHK-SWRST-PIPE-RD pipelined leg, last: every read of the three phases below
                    answers one OKAY R with the ID of its AR, and bits 6:0 of
                    its data equal the fields held before the phase (the RDL
                    reset value) or a value written in the same phase (AXI
                    orders no read against a write: IHI 0022E A6,
                    "Transaction Ordering").
  CHK-SWRST-PIPE-WR pipelined leg: every write answers one OKAY B with the ID of
                    its AW, and a 64-bit read after each phase returns the
                    fields of the last write. Only the last write of a phase
                    changes the Key Manager field; every write before it
                    carries the held value, so a DUT that loses the last write
                    or holds an earlier one fails. The readback cannot show
                    the loss of a write before the last. The writes of one
                    phase share one AWID, so they land in order (IHI 0022E A6,
                    "Transaction Ordering"). A write of the held value then
                    answers OKAY and reads back before the next phase. Phase 1 holds RREADY low while twelve
                    8-byte reads and then four 4-byte writes go out; phase 2
                    holds BREADY low while twelve writes go out; phase 3 holds
                    BREADY low while twelve writes and then eight reads go
                    out. Control ``CTRL-SWRST-PIPE-P<n>``: in each phase the
                    held response channel stalled with a response valid and
                    the request channel named in the line waited with VALID
                    high and READY low on ``s_axi``.
                    ``+sep_neg_swrst_pipe=wr`` gives the last write of phase 2
                    the held value, as a DUT that loses it would leave
                    (CHK-SWRST-PIPE-WR fails on the readback); ``+sep_neg_swrst_pipe=rd`` makes one phase-3
                    read a 4-byte read of bits 63:32, which hold no field
                    (CHK-SWRST-PIPE-RD fails).
  CHK-SWRST-SCOPE   ``ip_rst_n[6:1]`` are stable on every cycle of the
                    reserved-only leg and the unrelated registers keep their
                    value. Control: the first subset step moves a tap.
  CHK-ISO-RESP      in the isolated window every 32-bit lane that an isolated
                    read covers carries ``0x1501A7ED`` (the covered bytes for a
                    1- or 2-byte read) with SLVERR; every 64-bit port (CSRNG,
                    EDN, Adams Bridge) gets a read of its high lane on every
                    seed. For OTBN, AES, KMAC and Adams Bridge every write of
                    the size sweep also completes SLVERR (HMAC and TRNG log
                    their read and write counts as ``INFO-ISO-RESP``; their
                    writes are graded by CHK-ISO-WR-SLVERR). The written value
                    is absent after the release.
  CHK-ISO-WR-SLVERR HMAC, TRNG: every write of the isolated window completes
                    SLVERR while ``ip_rst_n[D]`` is still low. The writes
                    are one of each size (1, 2, 4 and 8 bytes) to the probe of
                    D and, for TRNG, one 4-byte write to each of the CSRNG and
                    EDN probes; a window without one of them fails.
  CHK-ISO-REL       the ``ip_rst_n[D]`` rise and the fall of every
                    isolate-complete bit of D, counted from the first rise of
                    that bit in the pass, follow the release write of D,
                    inside the wait bound. The first read of D's probe, issued when the
                    release write's response returns with no wait on the
                    taps, answers OKAY with its RDL default, and so does
                    the read after the release. No order or cycle bound
                    between the two edges is graded.
  CHK-ISO-NEVER     each never-isolated port answers as in the memory map in
                    the isolated window: the external TRNG window, the eFuse
                    wrapper port and the lifecycle controller in every pass,
                    the Key Manager mailbox in every pass but TRNG, and the
                    entropy pool in the TRNG pass. OKAY, and DECERR for the external
                    TRNG window, which has no TRNG connected
                    (``hw/sys/sep/doc/memory_map.adoc:91-93``).
  CHK-ISO-PAIR      in each pair pass each victim's tap falls at or after the
                    cycle its host isolate-complete bits are high,
                    and its tap rises and each of its isolate-complete bits
                    falls only after its own write of 1. The first read of each
                    victim's probe after its release write's response
                    answers OKAY with its RDL default. In both pair passes
                    the second release write waits until the first victim's
                    tap has risen. In the first pair pass it then goes out
                    after the drawn gap; in the second pair pass it also
                    waits for the first write's response, and the second
                    victim's tap still reads 0 at that point.
  CHK-ISO-ORDER     OTBN, AES, Key Manager: the tap falls at or after the cycle
                    all isolate-complete bits of D are high (HMAC, KMAC, Adams
                    Bridge and TRNG log ``CTRL-ISO-ORDER``).
  CHK-ISO-DRAIN     OTBN, AES, TRNG: at the slave side of the host isolate
                    stage of D (for TRNG the EDN host stage) a transaction
                    is open when the isolate request rises,
                    and every transaction the stage accepted before the
                    request has its response there before ``ip_rst_n[D]``
                    falls (the others log ``INFO-ISO-DRAIN``). The ``s_axi``
                    arrival of the same responses is logged as
                    ``INFO-ISO-DRAIN-SAXI``, and each host transaction as
                    ``INFO-HOST-TXN``. Control ``CTRL-ISO-TRNG-EDN-LAST``: in
                    the TRNG pass at least one ``clk_i`` sample of the
                    isolate-complete taps reads ESRC 1, CSRNG 1 and EDN 0
                    while the held EDN read has no response at the master
                    and the slave side of the EDN host stage has more AR
                    than R handshakes (reset_controller.adoc:208-211,
                    Resetting the TRNG: the TRNG reset waits until all three
                    host paths report isolated).
  CHK-ISO-DRAIN-RESP OTBN, AES, TRNG: at the slave side of the host isolate stage
                    of D, each transaction before the isolated window is
                    PRE (stage handshake before the isolate request rise),
                    POST (a transaction whose own first AR or AW valid at
                    the stage is after the rise) or AMBIGUOUS (first presented at or before the
                    rise, stage handshake at or after it). The normal
                    response is OKAY, and for a read its data under the
                    probe mask is the armed value of the probe of D, which
                    every host write to it writes. TRNG is graded per stage,
                    each against its own request and isolate-complete rise:
                    the EDN stage carries the pass traffic and must have a
                    PRE transaction, the ESRC stage carries the read and the
                    write issued after the rise and must have a POST
                    transaction; every other term holds on both. A PRE transaction
                    gets the normal response. A POST transaction gets
                    SLVERR, with ``0x1501A7ED`` for a read; a write is
                    graded on its B code, since the same address answers
                    OKAY before the rise. An AMBIGUOUS transaction gets one
                    whole answer (SLVERR with ``0x1501A7ED`` for a read, or
                    the normal response), and a normal response comes at
                    the stage before the host isolate-complete bit of D
                    rises and before ``ip_rst_n[D]`` falls. Per channel,
                    in order of first presentation (stage AR or AW valid),
                    every
                    transaction after one that got the isolate answer
                    gets the isolate answer too. The
                    AMBIGUOUS transactions are also logged with both clocks
                    as ``INFO-ISO-DRAIN-WINDOW``. A pass with no PRE or no
                    POST transaction fails; the read and the write issued
                    after the request reads 1 reach POST on every seed.
                    Stage response codes come from the slave-side tap; read
                    data from the host read. The other domains log
                    ``INFO-ISO-DRAIN-RESP``.
  CHK-ISO-DRAIN-POST HMAC, KMAC, Adams Bridge: the POST and order terms
                    of CHK-ISO-DRAIN-RESP, which hold on every host path. A
                    POST write counts only after a write to the probe of D
                    answered OKAY before a rise in the leaf, since the write is
                    graded on its B code alone. A pass with no counted POST
                    transaction logs
                    ``INFO-ISO-DRAIN-POST``; reach depends on the seed, and
                    ``INFO-ISO-DRAIN-POST-REACH`` counts the graded passes
                    per domain at the end of the leaf.
  CHK-ISO-ACK-AFTER-DRAIN OTBN, AES, TRNG: the host isolate-complete bit of
                    D (for TRNG the EDN bit) rises on a later clock than the
                    last slave-side response of
                    the transactions the stage accepted before the request
                    (the others log ``INFO-ISO-ACK-AFTER-DRAIN``). The ``s_axi``
                    arrival stays logged only.
  CHK-ISO-PATHS     the isolate requests that rise from the baseline equal the
                    table set of the victims written.
  CHK-ISO-DBG-STATE leg B, one line per domain: the 2-bit sequencer state of the
                    domain on ``ext_debug_bus_o`` lane 14 (0 reset, 1 drain, 2 run),
                    read on every ``clk_i`` edge. The first sample after bring-up is
                    the RDL default of the ``SW_RESET_N`` field. In each pass that
                    resets the domain the state steps 2, 1, 0, 2: to 1 after its
                    assert write, to 0 by the start of the isolated window, and back
                    to 2 after its release write. In every other pass it holds 2, or 0
                    for the held Key Manager. The first Key Manager release steps
                    0, 2. X, Z and the value 3 fail. Lane bits 15:14 are logged only
                    (``INFO-ISO-DBG-LANE``).
  CHK-ISO-KEY-DRAIN leg C, every destination: every key-share write that the
                    slave side of the destination's key-path isolate stage
                    accepted before the isolate request rose has its B there
                    on a clock before ``ip_rst_n[D]`` falls, and each of those
                    B codes is OKAY (key_manager.rdl:212-213: SLVERR only for
                    an unmapped offset inside a window). The isolate-complete
                    rise is logged only. Control
                    ``CTRL-KEY-BEAT-INFLIGHT``: on the graded attempt at least
                    one of those writes has no B yet when the request rises;
                    a destination with no such attempt fails the leaf. A
                    Key Manager AW that is valid and not ready at the rise is
                    logged only (``INFO-KEY-BEAT-ATTEMPT``).
  CHK-KM-UNMAPPED-DECERR leg C: the load and the store at ``KM_UNMAPPED_ADDR``
                    and at ``KM_UNMAPPED_ALIAS`` each set
                    ``IRQ_STATUS.AXI_DECERR`` and not ``AXI_SLVERR``. The low
                    17 bits of ``KM_UNMAPPED_ALIAS`` select KMCSR ``VERSION``,
                    so a crossbar that drops the high bits answers OKAY there.
                    The loaded words are logged only
                    (``INFO-KM-UNMAPPED-RDATA``). Control
                    ``CTRL-KM-UNMAPPED-REACH``: the list completes with five
                    results, both addresses are outside every Key Manager CPU
                    map row, the low bits of ``KM_UNMAPPED_ALIAS`` fall in the
                    map row of ``VERSION``, and ``IRQ_STATUS`` reads neither
                    bit after the clear before each of the five accesses.
  CHK-KM-UNMAPPED-RECOVER leg C: the ``VERSION`` load after the stores
                    returns the ``VERSION`` reset value and sets neither bit.

Environment choices (logged): the TRNG RREADY hold after the request
(``TRNG_HOLD`` clocks) and the bound of every wait. The specification says reset
and isolation are released together and states no order or cycle bound between
the two edges, so CHK-ISO-REL and
CHK-ISO-PAIR grade no bound on the skew and each sample logs its signed skew as
``INFO-ISO-REL-SKEW``.

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense``, with the Key
Manager ROM image the open Key Manager tests stage (``km_rom``,
``+km_rom_hex=km_rom.parhex``). Four seeds, Verilator and VCS. The
``_km_poke`` entry boots the POKE image (``+km_rom_hex=km_rom_poke.parhex``)
and adds ``+sep_swiso_km_key_beat``, which runs leg C.
"""

from __future__ import annotations

import contextlib
import importlib.util
from dataclasses import dataclass, field
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import (
    FallingEdge,
    NextTimeStep,
    ReadOnly,
    RisingEdge,
    SimTimeoutError,
    with_timeout,
)
from env.sep_axi_agent import SepAxiOp
from env.sep_axi_chan_mon import SepAxiChanMon, SepAxiReadyHold
from env.sep_decode_resp import sep_map_rows
from env.sep_fabric_common import SEP_SOURCE_ID, lsu_attrs
from env.sep_fabric_tap import AXPROT_LSU
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_field_compare import field_compare
from env.sep_reset_taps import (
    IP_RST_PORTS,
    ISO_BENCH,
    ISO_WIDTH,
    SepResetTaps,
    iso_name,
)
from env.sep_seeded_rng import SepSeededRng
from env.sep_w_lane_fill import SepWLaneFill
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from sep_reg_meta import AES, HMAC, KMAC, OTBN, SEP_RESET_CTRL, register_fields, sym, word_reset
from seq_lib.sep_abr_bus_seq import AbrBusWatch
from seq_lib.sep_abr_keygen_seq import ABR_INTR
from seq_lib.sep_abr_mlkem_seq import MLKEM_STATUS as ABR_MLKEM_STATUS
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, take_handshake
from seq_lib.sep_axi_held_pipe_seq import PipeAccess, held_burst
from seq_lib.sep_km_mailbox_seq import KM_MBOX_BASE, KM_MBOX_STATUS
from seq_lib.sep_reset_mid_transfer_seq import (
    PROBES,
    ResetProbe,
    SepResetProbeDriver,
    other_value,
)
from seq_lib.sep_scratch_reset_seq import SCRATCH_COLD_0, SCRATCH_WARM_0
from seq_lib.sep_sram_inbound_burst_seq import capture_ax
from seq_lib.sep_sw_reset_seq import SEP_RESET_CTRL_SW_RESET_N, SW_RESET_N_BIT

TEST = "sep_sw_reset_isolation_matrix_test"
RESP_OKAY, RESP_SLVERR, RESP_DECERR = 0, 2, 3
RESP_NAME = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR", -1: "NONE"}
# reset_controller.adoc, Isolation and Reset Sequencing, step 2.
ISO_DATA = 0x1501_A7ED

DOMS = ("otbn", "aes", "hmac", "kmac", "trng", "abr")
IPRST = {"km": SW_RESET_N_BIT["km"], **{d: SW_RESET_N_BIT[d] for d in DOMS}}
SW = SEP_RESET_CTRL_SW_RESET_N
SW_FIELDS = SEP_RESET_CTRL.mask32("SW_RESET_N")  # bits 6:0
SW_DEFAULT = SEP_RESET_CTRL.reset32("SW_RESET_N")
KM_BIT = 1 << IPRST["km"]

# Bench isolate index (env/sep_reset_taps.py) of the paths each domain isolates:
# the table of paths isolated before each software reset.
X = {name: i for i, name in enumerate(ISO_BENCH)}
HOST = {
    "otbn": ("host_otbn",),
    "aes": ("host_aes",),
    "hmac": ("host_hmac",),
    "kmac": ("host_kmac",),
    "abr": ("host_abr",),
    "trng": ("trng_entropy_source", "trng_csrng", "trng_edn"),
    "km": (),
}
KEYP = {
    "otbn": ("km_otbn",),
    "aes": ("km_aes",),
    "hmac": ("km_hmac",),
    "kmac": ("km_kmac",),
    "abr": ("km_abr",),
    "trng": (),
    "km": ("km_otbn", "km_aes", "km_hmac", "km_kmac", "km_abr", "km_efuse"),
}


# hw/sys/smc/doc/dfd.adoc, External and SEP Lanes: SEP debug bus lane k is bits
# [16k+15:16k] and shows on SMC lane 32+k. SMC lane 46 carries the isolation sequencer
# states, 2 bits per domain in SW_RESET_N order.
DBG_LANE = 46 - 32
DBG_LANE_W = 16
DBG_RESET, DBG_DRAIN, DBG_RUN = 0, 1, 2


def _mask(names) -> int:
    return sum(1 << X[n] for n in names)


TABLE = {d: _mask(HOST[d] + KEYP[d]) for d in (*DOMS, "km")}
HOST_MASK = {d: _mask(HOST[d]) for d in (*DOMS, "km")}
# The host_abr stage is the one full AXI4 isolate stage; iso_abr_host_id_probe_o
# carries its AW, AR, B and R ID, ID_STAGE_W bits each (sep_tb_signal_list.svh).
ID_STAGE = X["host_abr"]
ID_STAGE_W = 6
KM_SET = TABLE["km"]  # bench indices 8 to 13
# Isolate request paths that follow one SW_RESET_N field alone (the key paths of a
# domain follow its own field and the Key Manager field both).
FIELD_REQ = {**{d: HOST[d] for d in DOMS}, "km": ("km_efuse",)}
KM_KEY_HKA = _mask(("km_hmac", "km_kmac", "km_abr"))

# Key-share window of each leg C destination, from the generated Key Manager
# register header: the KEY_SHARE0 words followed by the KEY_SHARE1 words.
_KM_GEN_PY = Path(__file__).resolve().parents[6] / "ip" / "key_manager" / "regs" / "gen" / "py"


def _load_km_gen(stem: str):
    spec = importlib.util.spec_from_file_location(f"swiso_{stem}", _KM_GEN_PY / f"{stem}.py")
    if spec is None or spec.loader is None:
        raise FileNotFoundError(_KM_GEN_PY / f"{stem}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_KM_REG = _load_km_gen("key_manager_reg")
_KM_MAP = _load_km_gen("key_manager_memory_map")
_KEY_SHARE_PREFIX = {
    "otbn": "OTBN_WRAPPER_KEY_KEY_SHARE",
    "aes": "AES_WRAPPER_KEY_KEY_SHARE",
    "hmac": "HMAC_WRAPPER_KEY_KEY_SHARE",
    "kmac": "KMAC_WRAPPER_KEY_KEY_SHARE",
    "abr": "ABR_WRAPPER_KEY_MLDSA_SEED_KEY_SHARE",
}


def _key_window(prefix: str) -> tuple[int, int]:
    """``(first address, words)`` of KEY_SHARE0 then KEY_SHARE1; raises unless contiguous."""
    addrs = []
    for s in (0, 1):
        i = 0
        while hasattr(_KM_REG, f"{prefix}{s}_{i}__REG_ADDR"):
            addrs.append(int(getattr(_KM_REG, f"{prefix}{s}_{i}__REG_ADDR")))
            i += 1
    if not addrs or addrs != [addrs[0] + 4 * k for k in range(len(addrs))] or len(addrs) % 2:
        raise AssertionError(f"{prefix}0/1: share words are not one contiguous even run")
    return addrs[0], len(addrs)


KEY_WIN = {d: _key_window(p) for d, p in _KEY_SHARE_PREFIX.items()}
# Leg C: offset of the isolate request rise from one clock after the accept of
# the drawn beat, in attempt order.
KEY_BEAT_DELTAS = (0, 1, -1, 2, -2, 3, -3, 4)
KEY_BEAT_SALT = 0x4B42_4541
# Leg C: the Key Manager CPU address with bits 31:29 and 27:17 set, and the same
# address with the low bits of KMCSR VERSION, so a crossbar that drops the high
# address bits lands on a live register.
KM_UNMAPPED_ADDR = 0xEFFE_0000
KM_UNMAPPED_ALIAS = KM_UNMAPPED_ADDR | int(_KM_REG.KMCSR_VERSION_REG_ADDR)
KM_UNMAPPED_SALT = 0x4B55_4E4D

_BY_NAME = {p.name: p for p in PROBES}


def _probe_at(name: str, addr: int) -> ResetProbe:
    width, fields = register_fields(addr)
    mask = sum(((1 << f.width) - 1) << f.lsb for f in fields) & 0xFFFF_FFFF
    return ResetProbe(name, addr, word_reset(addr) & 0xFFFF_FFFF, mask)


ESRC_PROBE = _probe_at("esrc", sym("ENTROPY_SOURCE_INTR_ENABLE_REG_ADDR"))
MBOX_PROBE = _probe_at("mbox_in0_wirqt", sym("AXIL_MAILBOX_INBOUND_MAILBOX_0_WIRQT_REG_ADDR"))
# WIRQT stores a value below MailboxDepth and reduces a larger one to
# MailboxDepth - 1 (hw/ip/axi_lite_mailbox_unit/regs/gen/adoc/axil_mailbox.adoc,
# WIRQT); a mailbox FIFO holds eight entries (hw/sys/sep/doc/mailbox.adoc), so the
# armed values stay in 1..7.
MBOX_DRAW_MASK = 0x7
# Leg A engine probe of each domain (TRNG: CSRNG INTR_ENABLE).
PROBE = {d: _BY_NAME["csrng" if d == "trng" else d] for d in DOMS}
# Leg B probes of each domain: TRNG arms one register each in ESRC, CSRNG and EDN.
PROBES_B = {d: (PROBE[d],) for d in DOMS}
PROBES_B["trng"] = (ESRC_PROBE, _BY_NAME["csrng"], _BY_NAME["edn"])
# Leg B host-traffic probe of each domain: TRNG puts its host transactions on EDN.
HOST_PROBE = {d: PROBES_B[d][0] for d in DOMS}
HOST_PROBE["trng"] = PROBES_B["trng"][2]
# Passes whose first host read or write is placed at the host isolate stage, with
# RREADY held low until the isolate request rises.
PLACED = ("otbn", "aes", "trng")
# The TRNG host stages that have no host transaction in flight in the TRNG pass.
TRNG_SIBS = _mask(("trng_entropy_source", "trng_csrng"))
EDN_MASK = _mask(("trng_edn",))
ESRC_MASK = _mask(("trng_entropy_source",))
# Host isolate stages that CHK-ISO-DRAIN grades: for TRNG the EDN stage, which
# alone carries host traffic before the rise.
DRAIN_MASK = {**HOST_MASK, "trng": EDN_MASK}
# Probe of the read and the write issued after the request reads 1: for TRNG the
# ESRC probe, so the ESRC stage carries the POST transactions.
POST_PROBE = {**HOST_PROBE, "trng": PROBES_B["trng"][0]}
SCRATCH = (
    _probe_at("scratch_cold0", SCRATCH_COLD_0),
    _probe_at("scratch_warm0", SCRATCH_WARM_0),
)
UNRELATED = (_BY_NAME["spi"], _BY_NAME["dma"], MBOX_PROBE, *SCRATCH)
ALL_PROBES = (*{p.name: p for d in DOMS for p in PROBES_B[d]}.values(), *UNRELATED)

# Decoded registers of each domain for the isolated-window reads.
WINDOW_REGS = {
    "otbn": (OTBN.addr("STATUS"), OTBN.addr("LOAD_CHECKSUM"), OTBN.addr("ERR_BITS")),
    "aes": (AES.addr("STATUS"), AES.addr("CTRL_AUX_SHADOWED"), AES.addr("CTRL_AUX_REGWEN")),
    "hmac": (HMAC.addr("CFG"), HMAC.addr("INTR_ENABLE"), HMAC.addr("STATUS")),
    "kmac": (KMAC.addr("STATUS"), KMAC.addr("ENTROPY_PERIOD"), KMAC.addr("CFG_REGWEN")),
    "abr": (ABR_INTR, _BY_NAME["abr"].addr),
    "trng": tuple(p.addr for p in PROBES_B["trng"]),
}

# Never-isolated ports: name -> (address, expected response). With no external
# TRNG connected the TRNG window is terminated with a DECERR slave
# (hw/sys/sep/doc/memory_map.adoc:91-93).
NEVER = {
    "ext_trng": (sym("TRNG_REG_MAP_BASE_ADDR"), RESP_DECERR),
    "km_mbox": (KM_MBOX_BASE + KM_MBOX_STATUS, RESP_OKAY),
    "efuse": (
        sym("SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_INTERFACE_CTRL_STATUS_REG_ADDR"),
        RESP_OKAY,
    ),
    "lifecycle": (sym("SEP_LIFECYCLE_CTRL_FEAT_CTRL_REG_ADDR"), RESP_OKAY),
    "pool": (sym("ENTROPY_POOL_STATUS_REG_ADDR"), RESP_OKAY),
}

# Environment choices, clk_i cycles.
AR_SHAPE_FIELDS = ("addr", "len", "size", "prot", "cache")
REL_SETTLE = 6  # clocks after the last release edge before a pass is graded


def _released_after(aw, rise, falls: dict[str, int | None]) -> bool:
    """The ip_rst_n rise and every isolate-complete fall follow the release write.

    reset_controller.adoc: firmware writes 1 and reset and isolation are released
    together. No order or cycle bound between the two edges is graded.
    """
    clks = [rise, *falls.values()]
    return bool(falls) and None not in (aw, *clks) and min(clks) > aw


def _fall_txt(falls: dict[str, int | None]) -> str:
    return ",".join(f"{name}@{clk}" for name, clk in falls.items())


TAP_BOUND = 4_000
DRAIN_BOUND = 4_000
TRNG_HOLD = 64  # RREADY hold of the TRNG pass after its isolate request reads 1
KM_BOUND = 20_000
KEY_BEAT_AW_BOUND = 4_000  # sync word posted to the second key-path AW handshake
KEY_BEAT_LIST_BOUND = 200_000  # POKE list to SYNC or DONE
N_VALUES = 4
HOST_IDS = (1, 2, 3, 4)
SW_ID = 0
# Pipelined SW_RESET_N leg: phase name, held response channel, then per group
# ("r" reads | "w" writes, count), and the request channel whose wait the control grades.
PIPE_PHASES = (
    ("P1", "r", (("r", 12), ("w", 4)), "ar"),
    ("P2", "b", (("w", 12),), "aw"),
    ("P3", "b", (("w", 12), ("r", 8)), "aw"),
)
PIPE_IDS = 8
NEG_PIPE = "sep_neg_swrst_pipe"
# The read and the write issued after the isolate request of D reads 1.
POST_RD_ID, POST_WR_ID = 5, 6
TXN_IDS = (*HOST_IDS, POST_RD_ID, POST_WR_ID)

SIZES = (1, 2, 4, 8)
_SIZE_CODE = {1: 0, 2: 1, 4: 2, 8: 3}


# Reserved bits start above the last SW_RESET_N field.
RSVD_LSB = SW_FIELDS.bit_length()
RSVD_W64 = 64 - RSVD_LSB
RSVD_W32 = 32 - RSVD_LSB
# A 4-byte store to bits 63:32 strobes the high half of the 64-bit s_axi beat.
HI32_WSTRB = 0xF0


def _rsvd_w64(rng) -> int:
    v = 0
    while v == 0:
        v = rng.getrandbits(RSVD_W64)
    return v


def _rsvd_w32(rng) -> int:
    v = 0
    while v == 0:
        v = rng.getrandbits(RSVD_W32)
    return v


@dataclass
class StepDraw:
    idx: int
    doms: tuple[str, ...]
    style: str  # "one" or "per"
    spacing: int
    shapes: list[str] = field(default_factory=list)  # per write: "w64" or "lo32"
    rsvd: list[int] = field(default_factory=list)  # per write: reserved bits

    @property
    def spaced_trng(self) -> bool:
        """One write per domain over three or more domains, TRNG among them."""
        return self.style == "per" and len(self.doms) >= 3 and "trng" in self.doms

    @property
    def gap(self) -> str:
        return str(self.spacing) if self.style == "per" else "n/a"


@dataclass
class PassDraw:
    name: str
    victims: tuple[str, ...]
    order: str  # "fwd" or "rev" for a pair, "single" otherwise
    gap: int
    n_txn: int
    ops: list[str]
    delay: int
    reads: list[tuple[int, int]]  # (size, addr)
    writes: list[tuple[int, int, int]]  # (size, addr, data)
    hold: int
    never: list[str]  # every never-isolated port that applies to the pass, in read order
    # The second release write also waits for the first write's response, with no gap.
    rel_held: bool = False


class Plan:
    """Every draw of the leaf, in the order of the contract, logged as DRAW lines."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.lines: list[str] = []
        # Leg A: partition, order, style, spacing, reserved bits, shapes.
        while True:
            doms = list(DOMS)
            rng.shuffle(doms)
            k = rng.randrange(1, len(DOMS))  # 1..5 subsets, so one has |S| >= 2
            cuts = sorted(rng.sample(range(1, len(DOMS)), k - 1))
            parts, prev = [], 0
            for c in [*cuts, len(DOMS)]:
                parts.append(tuple(doms[prev:c]))
                prev = c
            if any(len(p) >= 2 for p in parts):
                break
        rng.shuffle(parts)
        self.steps: list[StepDraw] = []
        for i, s in enumerate(parts):
            style = rng.choice(("one", "per")) if len(s) >= 2 else "one"
            self.steps.append(StepDraw(i, s, style, rng.randrange(0, 9)))
        multi = [st for st in self.steps if len(st.doms) >= 2]
        if not any(st.style == "one" for st in multi):
            multi[0].style = "one"
        if not any(st.spaced_trng for st in self.steps):
            doms = ["trng", *rng.sample([d for d in DOMS if d != "trng"], 2)]
            rng.shuffle(doms)
            self.steps.append(StepDraw(len(parts), tuple(doms), "per", rng.randrange(0, 9)))
        for st in self.steps:
            n_writes = 2 * (1 if st.style == "one" else len(st.doms))
            for _ in range(n_writes):
                shape = rng.choice(("w64", "lo32"))
                st.shapes.append(shape)
                st.rsvd.append(_rsvd_w64(rng) if shape == "w64" else _rsvd_w32(rng))
            self.lines.append(
                f"DRAW legA step={st.idx} S={','.join(st.doms)} style={st.style} "
                f"spacing={st.gap} shapes={','.join(st.shapes)} "
                f"rsvd={','.join(hex(r) for r in st.rsvd)}"
            )
        self.rsvd_leg = {"w64": _rsvd_w64(rng), "hi32": 0, "lo32": _rsvd_w32(rng)}
        while self.rsvd_leg["hi32"] == 0:
            self.rsvd_leg["hi32"] = rng.getrandbits(32)
        self.lines.append(
            "DRAW legA rsvd_only " + " ".join(f"{k}=0x{v:x}" for k, v in self.rsvd_leg.items())
        )
        # Leg B: per-domain pass draws, then the pairs.
        self.passes: dict[str, PassDraw] = {}
        for d in DOMS:
            if d == "trng":
                continue
            self.passes[d] = self._pass_draw(rng, d, (d,), "single", 0)
        engines = ("otbn", "aes", "hmac", "kmac", "abr")
        first_fwd = rng.choice((True, False))
        for i in range(2):
            a, b = rng.sample(list(engines), 2)
            order = "fwd" if (i == 0) == first_fwd else "rev"
            gap = rng.randrange(0, 9)
            self.passes[f"pair{i}"] = self._pass_draw(rng, f"pair{i}", (a, b), order, gap)
        self.passes["pair1"].rel_held = True
        self.lines.append("DRAW legB pass=pair1 release=held")
        self.km_hold = rng.randrange(1, 201)
        self.lines.append(f"DRAW legB km hold={self.km_hold}")
        self.passes["trng"] = self._pass_draw(rng, "trng", ("trng",), "single", 0)
        # Armed values: non-default, each different from the one before it.
        self.values: dict[str, list[int]] = {}
        for p in ALL_PROBES:
            vals: list[int] = []
            draw_mask = MBOX_DRAW_MASK if p is MBOX_PROBE else p.mask
            for _ in range(N_VALUES):
                vals.append(other_value(rng, draw_mask, (p.reset, *vals[-1:])))
            self.values[p.name] = vals
            self.lines.append(
                f"DRAW armed {p.name} @0x{p.addr:08x} = "
                + ",".join(f"0x{x:08x}" for x in vals)
                + f" (RDL reset 0x{p.reset:08x})"
            )

    def _pass_draw(self, rng, name, victims, order, gap) -> PassDraw:
        d = victims[0]
        n_txn = rng.randrange(1 if d in ("otbn", "aes") else 0, 5)
        ops = [rng.choice(("rd", "wr")) for _ in range(n_txn)]
        if d == "trng" and not ops:
            ops, n_txn = ["rd"], 1
        if d in PLACED and "rd" not in ops:
            ops[0] = "rd"
        delay = rng.randrange(0, 7)
        sizes = list(SIZES)
        rng.shuffle(sizes)
        reads = []
        for i, s in enumerate(sizes):
            if d == "trng":
                addr = WINDOW_REGS[d][i % len(WINDOW_REGS[d])]
            else:
                addr = rng.choice(WINDOW_REGS[d])
            reads.append((s, addr & ~(s - 1)))
        if d == "trng":
            # One 4-byte read in each of ESRC, CSRNG and EDN.
            reads += [(4, a) for a in WINDOW_REGS[d] if (4, a) not in reads]
        probe = PROBES_B[d][0]
        writes = []
        rest = [s for s in SIZES if s != 4]
        rng.shuffle(rest)
        for s in (4, *rest):
            # A shadowed register takes a value only from two equal writes.
            if not (writes and probe.shadowed):
                strobed = probe.mask & ((1 << min(8 * s, 32)) - 1)
                val = other_value(rng, strobed, (probe.reset,))
            addr = probe.addr & ~(s - 1)
            lane = (probe.addr - addr) * 8
            writes.append((s, addr, (val << lane) & ((1 << (8 * s)) - 1)))
        # TRNG: one 4-byte write to each of the CSRNG and EDN probes too.
        writes += [(4, p.addr, other_value(rng, p.mask, (p.reset,))) for p in PROBES_B[d][1:]]
        hold = rng.randrange(1, 201)
        ports = ["ext_trng", "efuse", "lifecycle"] + (["pool"] if d == "trng" else ["km_mbox"])
        rng.shuffle(ports)
        pd = PassDraw(name, victims, order, gap, n_txn, ops, delay, reads, writes, hold, ports)
        self.lines.append(
            f"DRAW legB pass={name} victims={','.join(victims)} order={order} gap={gap} "
            f"txn={n_txn}:{','.join(ops)} delay={delay} "
            f"reads={','.join(f'{s}@0x{a:08x}' for s, a in reads)} "
            f"writes={','.join(f'{s}@0x{a:08x}=0x{v:x}' for s, a, v in writes)} "
            f"hold={hold} never={','.join(ports)}"
        )
        return pd


# 64-bit isolated host ports (memory_map.adoc windows); a read covers the high lane
# when it reaches address bit 2 = 1 of the 8-byte word.
def _aperture(base: int) -> tuple[int, int]:
    """``(base, aperture size)`` of the generated memory-map row that starts at ``base``."""
    for row in sep_map_rows():
        if row.base == base:
            return base, row.end - row.base + 1
    raise KeyError(f"no sep-components memory-map row starts at 0x{base:08x}")


WIDE_PORTS = {
    "csrng": _aperture(sym("CSRNG_REG_MAP_BASE_ADDR")),
    "edn": _aperture(sym("EDN_REG_MAP_BASE_ADDR")),
    "abr": _aperture(sym("ABR_REG_MAP_BASE_ADDR")),
}
_ISO_BYTES = ISO_DATA.to_bytes(4, "little")


def iso_lanes(size: int, addr: int, rdata: int, resp: int) -> list[tuple]:
    """``(size, lane address, got, expected, ok)`` for every 32-bit lane a read covers.

    The expected bytes of a lane are those of 0x1501A7ED at the same byte offsets
    (reset_controller.adoc, Isolation and Reset Sequencing, step 2), and the read
    answers SLVERR.
    """
    raw = rdata.to_bytes(size, "little")
    out = []
    for lane in range(addr & ~3, addr + size, 4):
        lo, hi = max(addr, lane), min(addr + size, lane + 4)
        got = int.from_bytes(raw[lo - addr : hi - addr], "little")
        exp = int.from_bytes(_ISO_BYTES[lo - lane : hi - lane], "little")
        out.append((size, lane, got, exp, got == exp and resp == RESP_SLVERR))
    return out


def high_lane_ports(reads) -> dict[str, bool]:
    """For each 64-bit port a pass reads, whether one read covers its high lane."""
    out: dict[str, bool] = {}
    for size, addr in reads:
        for name, (base, span) in WIDE_PORTS.items():
            if base <= addr < base + span:
                out[name] = out.get(name, False) or ((addr + size - 1) & 4) != 0
    return out


def pairing(st: dict) -> str:
    """``id`` when every stage handshake carries an AXI ID, else ``position``."""
    return "position" if any(None in st[f"{ch}id"] for ch in IsoSlvLog.CH) else "id"


def stage_responses(st: dict, req: str, n: int) -> tuple[list, list]:
    """Response clock and code at the stage for each of the first ``n`` ``req`` handshakes.

    ``req`` is ``"aw"`` or ``"ar"``. An AXI-Lite stage answers in order per
    channel, so the k-th response closes the k-th request. A full AXI4 stage
    answers in order per ID only, so a response closes the oldest open request
    of its ID. None marks a request with no response.
    """
    rsp = "b" if req == "aw" else "r"
    clks, codes = st[rsp], st[f"{rsp}resp"]
    req_ids, rsp_ids = st[f"{req}id"][:n], st[f"{rsp}id"]
    if None in req_ids or None in rsp_ids:
        return (
            [clks[k] if k < len(clks) else None for k in range(n)],
            [codes[k] if k < len(codes) else "none" for k in range(n)],
        )
    out_c: list = [None] * n
    out_r: list = ["none"] * n
    taken = [False] * n
    for c, code, axi_id in zip(clks, codes, rsp_ids):
        k = next((k for k in range(n) if not taken[k] and req_ids[k] == axi_id), None)
        if k is not None:
            taken[k] = True
            out_c[k], out_r[k] = c, code
    return out_c, out_r


class IsoSlvLog:
    """Per-clock record of the isolate-stage slave-side taps, in the bench index.

    Reads ``iso_slv_{aw,ar,b,r}_hs_probe_o`` and the response codes on every rising
    edge of ``clk_i`` in the read-only phase and drives nothing. A handshake is one
    clock with valid and ready high, so every high clock is recorded. On the same
    edges it records the clocks on which ``iso_slv_ar_valid_probe_o`` or
    ``iso_slv_aw_valid_probe_o`` is high and the clocks and AWID on which
    ``s_axi_awvalid`` is high. For the one full AXI4 stage, ``host_abr``, each
    handshake also carries its AXI ID from ``iso_abr_host_id_probe_o``. ``clk`` counts
    the sampled edges from ``start``. While ``km_on`` is set it also records, per
    clock, the Key Manager key-path ports whose AW is valid and not ready
    (``km_key_aw_{valid,ready}_o``, port i = bench stage 8 + i).
    """

    CH = ("aw", "ar", "b", "r")

    def __init__(self, dut) -> None:
        self.dut = dut
        self.clk = 0
        self.ev: list[tuple[int, str, int, int, int | None]] = []  # (clk, ch, stage, resp, id)
        self.arv: list[tuple[int, int]] = []  # (clk, stages with AR valid high)
        self.awsv: list[tuple[int, int]] = []  # (clk, stages with AW valid high)
        self.awv: list[tuple[int, int]] = []  # (clk, s_axi AWID) while AWVALID is high
        self.km_on = False
        self.km_wait: dict[int, int] = {}  # clk -> ports with AW valid and not ready
        self._task = None

    async def _run(self) -> None:
        d = self.dut
        sig = {ch: getattr(d, f"iso_slv_{ch}_hs_probe_o") for ch in self.CH}
        resp = {"b": d.iso_slv_bresp_probe_o, "r": d.iso_slv_rresp_probe_o}
        id_lsb = {ch: ID_STAGE_W * i for i, ch in enumerate(self.CH)}
        while True:
            await RisingEdge(d.clk_i)
            await ReadOnly()
            self.clk += 1
            arv, awsv = d.iso_slv_ar_valid_probe_o.value, d.iso_slv_aw_valid_probe_o.value
            awv = d.s_axi_awvalid.value
            if not (arv.is_resolvable and awsv.is_resolvable and awv.is_resolvable):
                raise AssertionError(
                    "iso_slv_ar_valid_probe_o/iso_slv_aw_valid_probe_o/s_axi_awvalid "
                    f"is X/Z at clock {self.clk}"
                )
            if int(arv):
                self.arv.append((self.clk, int(arv)))
            if int(awsv):
                self.awsv.append((self.clk, int(awsv)))
            if int(awv):
                awid = d.s_axi_awid.value
                self.awv.append((self.clk, int(awid) if awid.is_resolvable else -1))
            for ch in self.CH:
                v = sig[ch].value
                if not v.is_resolvable:
                    raise AssertionError(f"iso_slv_{ch}_hs_probe_o is X/Z at clock {self.clk}")
                v = int(v)
                if not v:
                    continue
                codes = -1
                if ch in resp and resp[ch].value.is_resolvable:
                    codes = int(resp[ch].value)
                for x in range(ISO_WIDTH):
                    if (v >> x) & 1:
                        code = (codes >> (2 * x)) & 3 if codes >= 0 else -1
                        axi_id = None
                        if x == ID_STAGE:
                            bits = str(d.iso_abr_host_id_probe_o.value)
                            field = bits[
                                len(bits) - id_lsb[ch] - ID_STAGE_W : len(bits) - id_lsb[ch]
                            ]
                            if not set(field) <= {"0", "1"}:
                                raise AssertionError(
                                    f"iso_abr_host_id_probe_o {ch} ID field is {field} on a "
                                    f"{ch} handshake at clock {self.clk}"
                                )
                            axi_id = int(field, 2)
                        self.ev.append((self.clk, ch, x, code, axi_id))
            if self.km_on:
                kv, kr = d.km_key_aw_valid_o.value, d.km_key_aw_ready_o.value
                if not (kv.is_resolvable and kr.is_resolvable):
                    raise AssertionError(f"km_key_aw_valid_o/ready_o is X/Z at clock {self.clk}")
                waiting = int(kv) & ~int(kr)
                if waiting:
                    self.km_wait[self.clk] = waiting

    def start(self) -> "IsoSlvLog":
        self._task = cocotb.start_soon(self._run())
        return self

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def since(self, start: int, stages: int, off: int) -> dict[str, list]:
        """Handshake clocks (tap clock) of ``stages`` after ``start``, per channel.

        ``<ch>id`` holds the AXI ID of each handshake (None on an AXI-Lite stage).
        """
        out: dict[str, list] = {k: [] for ch in self.CH for k in (ch, f"{ch}id")}
        out["bresp"], out["rresp"] = [], []
        for c, ch, x, code, axi_id in self.ev:
            tc = c - off
            if tc <= start or not (stages >> x) & 1:
                continue
            out[ch].append(tc)
            out[f"{ch}id"].append(axi_id)
            if ch in ("b", "r"):
                out[f"{ch}resp"].append(RESP_NAME.get(code, code))
        return out

    def valid_clks(self, ch: str, start: int, stages: int, off: int) -> set[int]:
        """Tap clocks after ``start`` on which the ``ch`` valid of one of ``stages`` is high."""
        rec = self.arv if ch == "ar" else self.awsv
        return {c - off for c, v in rec if c - off > start and v & stages}

    def aw_first(self, start: int, off: int) -> dict[int, int]:
        """First tap clock after ``start`` with ``s_axi_awvalid`` high, per AWID."""
        out: dict[int, int] = {}
        for c, awid in self.awv:
            if c - off > start:
                out.setdefault(awid, c - off)
        return out

    def km_aw_waiting(self, tap_clk: int, port: int, off: int) -> bool:
        """Key-path port ``port`` had AW valid and not ready on tap clock ``tap_clk``."""
        return bool((self.km_wait.get(tap_clk + off, 0) >> port) & 1)


class IsoDbgLog:
    """Per-clock record of the isolation sequencer states on ``ext_debug_bus_o``.

    Reads the port on every rising edge of ``clk_i`` in the read-only phase and drives
    nothing. ``chg[k]`` holds ``(clk, value)`` at the first sample and at each change of
    the 2-bit field ``k`` of the lane, with None for a value that has an X or Z bit. Only
    this lane is decoded, so an unknown bit elsewhere on the bus has no effect.
    """

    def __init__(self, dut) -> None:
        self.dut = dut
        self.clk = 0
        self.chg: list[list[tuple[int, int | None]]] = [[] for _ in range(DBG_LANE_W // 2)]
        self._task = None

    async def _run(self) -> None:
        d = self.dut
        prev = None
        while True:
            await RisingEdge(d.clk_i)
            await ReadOnly()
            self.clk += 1
            bits = str(d.ext_debug_bus_o.value)
            top = len(bits) - DBG_LANE * DBG_LANE_W
            lane = bits[top - DBG_LANE_W : top]
            if lane == prev:
                continue
            prev = lane
            for k, rec in enumerate(self.chg):
                pair = lane[DBG_LANE_W - 2 * k - 2 : DBG_LANE_W - 2 * k]
                val = int(pair, 2) if set(pair) <= {"0", "1"} else None
                if not rec or rec[-1][1] != val:
                    rec.append((self.clk, val))

    def start(self) -> "IsoDbgLog":
        self._task = cocotb.start_soon(self._run())
        return self

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def states(self, k: int, start: int, off: int) -> list[tuple[int, int | None]]:
        """Field ``k`` at tap clock ``start`` and each change after it, in tap clocks."""
        rec = [(c - off, v) for c, v in self.chg[k]]
        held = [v for c, v in rec if c <= start]
        return [(start, held[-1] if held else None)] + [(c, v) for c, v in rec if c > start]


class PassView:
    """Queries over the shared tap and channel watchers from one mark, in tap clocks.

    ``SepResetTaps`` records every edge of the isolate vectors and of
    ``ip_rst_n``; ``SepAxiChanMon`` records every ``s_axi`` handshake. Both run
    for the whole leaf. ``off`` is the constant difference between the channel
    monitor clock and the tap clock, measured once in the read-only phase.
    """

    def __init__(self, taps: SepResetTaps, chan: SepAxiChanMon, off: int) -> None:
        self.taps = taps
        self.chan = chan
        self.off = off
        self.m = taps.mark()
        self.cm = chan.mark()

    @property
    def cyc(self) -> int:
        return self.taps.iso_req.clk

    def beats(self, ch: str, ids=None) -> list[tuple[int, int, int | None]]:
        """``(tap clock, id, resp)`` of every ``ch`` handshake after the mark."""
        return [
            (b.clk - self.off, b.axi_id, b.resp)
            for b in self.chan.since(self.cm, ch)
            if ids is None or b.axi_id in ids
        ]

    def _bits(self, mask: int) -> list[int]:
        return [x for x in range(ISO_WIDTH) if (mask >> x) & 1]

    def _first_rise(self, w, mask: int, after: int) -> int | None:
        """Clock at which every bit of ``mask`` has risen after ``after`` (None if one never did)."""
        out = []
        for x in self._bits(mask):
            r = [c for c in w.rise_clks_since(self.m[w.name], iso_name(x)) if c > after]
            if not r:
                return None
            out.append(r[0])
        return max(out) if out else None

    def _first_fall(self, w, mask: int, after: int) -> int | None:
        out = []
        for x in self._bits(mask):
            f = [c for c in w.fall_clks_since(self.m[w.name], iso_name(x)) if c > after]
            if not f:
                return None
            out.append(f[0])
        return max(out) if out else None

    def req_rise(self, mask: int, after: int = 0) -> int | None:
        return self._first_rise(self.taps.iso_req, mask, after)

    def ack_rise(self, mask: int, after: int = 0) -> int | None:
        return self._first_rise(self.taps.iso_ack, mask, after)

    def req_fall(self, mask: int, after: int) -> int | None:
        return self._first_fall(self.taps.iso_req, mask, after)

    def ack_falls(self, mask: int, after: int) -> dict[str, int | None]:
        """Per bit of ``mask``, the first isolate-complete fall after that bit's own
        first rise after ``after`` (None if the bit never rose or never fell)."""
        w = self.taps.iso_ack
        out: dict[str, int | None] = {}
        for x in self._bits(mask):
            name = iso_name(x)
            up = next((c for c in w.rise_clks_since(self.m[w.name], name) if c > after), None)
            down = w.fall_clks_since(self.m[w.name], name) if up is not None else []
            out[name] = next((c for c in down if c > up), None)
        return out

    def req_rose(self) -> int:
        """Bits of the isolate request vector that rose after the mark."""
        w = self.taps.iso_req
        return sum(
            1 << x for x in range(ISO_WIDTH) if w.rises_since(self.m["iso_req"], iso_name(x))
        )

    def ip_fall(self, i: int) -> int | None:
        w = self.taps.ip_rst[i]
        f = w.fall_clks_since(self.m[f"ip_rst_{i}"])
        return f[0] if f else None

    def ip_edge(self, i: int, level: int) -> int | None:
        """Clock of the first ``ip_rst_n[i]`` edge to ``level`` after the mark."""
        w, m = self.taps.ip_rst[i], self.m[f"ip_rst_{i}"]
        c = w.rise_clks_since(m) if level else w.fall_clks_since(m)
        return c[0] if c else None

    def ip_rise_after(self, i: int, c: int) -> int | None:
        w = self.taps.ip_rst[i]
        r = [x for x in w.rise_clks_since(self.m[f"ip_rst_{i}"]) if x > c]
        return r[0] if r else None


@pyuvm.test()
class sep_sw_reset_isolation_matrix_test(sep_base_test):
    """SW_RESET_N subsets, reserved bits, and the isolation sequence of every domain."""

    required_evidence = (
        "CHK-SUBSET",
        "CHK-SUBSET-COVER",
        "CHK-SWRST-RSVD",
        "CHK-SWRST-SCOPE",
        "CHK-ISO-RESP",
        "CHK-ISO-REL",
        "CHK-ISO-NEVER",
        "CHK-ISO-PAIR",
        "CHK-ISO-ORDER",
        "CHK-ISO-DRAIN",
        "CHK-ISO-DRAIN-RESP",
        "CHK-ISO-PATHS",
        "CHK-ISO-DBG-STATE",
        "CHK-ISO-ACK-AFTER-DRAIN",
        "CHK-ISO-WR-SLVERR",
        "CHK-SWRST-HOLD",
        "CHK-SWRST-WORD",
        "CHK-SWRST-PIPE-RD",
        "CHK-SWRST-PIPE-WR",
    )
    min_evidence = len(required_evidence)

    # ---- log helpers --------------------------------------------------------
    def _chk(self, chk: str, ok: bool, values: str) -> None:
        line = f"{chk} {'PASS' if ok else 'FAIL'}: {values}"
        if not ok:
            self.logger.error(line)
            raise AssertionError(line)
        self.logger.info(line)
        self.k += 1

    def _chk_late(self, chk: str, ok: bool, values: str) -> None:
        """A checker whose FAIL ends the leaf after the remaining checks have run."""
        line = f"{chk} {'PASS' if ok else 'FAIL'}: {values}"
        if not ok:
            self.logger.error(line)
            self.late_fail.append(line)
            return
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
        if not ok:
            self.logger.error("%s FAIL (control not met): %s", ctl, values)
            raise AssertionError(f"{ctl} control not met: {values}")
        self.logger.info("%s: %s", ctl, values)

    def _ar_shape_ctl(
        self,
        ctl: str,
        reads: list[tuple[int, int, dict | None]],
        attrs: dict | None = None,
        what: str = "",
    ) -> None:
        """Each read reached the s_axi pins as one beat of its own size at its address,
        with the ``attrs`` fields it was issued with."""
        parts, ok = [], True
        for size, addr, pins in reads:
            want = {"addr": addr, "size": _SIZE_CODE[size], "len": 0, **(attrs or {})}
            got = None if pins is None else {k: pins[k] for k in want}
            ok = ok and got == want
            parts.append(
                f"{size}B@0x{addr:08x}:pins="
                + ("none" if got is None else ",".join(f"{k}=0x{v:x}" for k, v in got.items()))
                + "/exp="
                + ",".join(f"{k}=0x{v:x}" for k, v in want.items())
            )
        self._ctl(ctl, ok, f"{what}reads={len(reads)} " + " ".join(parts))

    async def _cycles(self, n: int) -> None:
        for _ in range(n):
            await RisingEdge(cocotb.top.clk_i)

    # ---- register access ----------------------------------------------------
    async def _acc(self, op: SepAxiOp, addr: int, size: int, data: int = 0) -> SepAxiAccessSeq:
        """One access of ``size`` bytes whose response the leaf grades itself."""
        seq = SepAxiAccessSeq(
            f"swiso_{op.value}_0x{addr:08x}_{size}",
            op=op,
            addr=addr,
            wdata=data,
            length=size,
            size=_SIZE_CODE[size],
            allow_unverified_write_resp=op is SepAxiOp.WRITE,
            allow_ungraded_read_resp=op is SepAxiOp.READ,
        )
        await self.start_seq(seq)
        if seq.timed_out:
            raise AssertionError(f"{op.value} @0x{addr:08x} size={size} got no response")
        return seq

    async def _lsu_acc(self, op: SepAxiOp, addr: int, size: int, data: int = 0) -> SepAxiAccessSeq:
        """One access shaped as the VeeR LSU issues it (``lsu_attrs``, AxPROT 0b001)."""
        code = _SIZE_CODE[size]
        seq = SepAxiAccessSeq(
            f"swiso_lsu_{op.value}_0x{addr:08x}_{size}",
            op=op,
            addr=addr,
            wdata=data,
            length=size,
            size=code,
            prot=AXPROT_LSU,
            user=SEP_SOURCE_ID,
            attrs=lsu_attrs(addr, code, write=op is SepAxiOp.WRITE),
            allow_unverified_write_resp=op is SepAxiOp.WRITE,
        )
        await self.start_seq(seq)
        if seq.timed_out:
            raise AssertionError(f"{op.value} @0x{addr:08x} size={size} got no response")
        return seq

    async def _watch_w_beats(self, beats: list) -> None:
        """Record (WSTRB, WDATA bits 6:0, WDATA) of every s_axi W handshake.

        Bits 6:0 are read known-only, so an unknown bit there raises.
        """
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if dut.s_axi_wvalid.value == 1 and dut.s_axi_wready.value == 1:
                beats.append(
                    (
                        self.rd(dut.s_axi_wstrb),
                        self.rd(dut.s_axi_wdata, SW_FIELDS),
                        self.rd(dut.s_axi_wdata, allow_unknown=True),
                    )
                )

    @contextlib.asynccontextmanager
    async def _store_pins(
        self, what: str, stores: list[tuple[int, int, int]], ctl: str = "CTRL-SWRST-PINS"
    ):
        """Control ``ctl``: the ``(addr, size, data)`` stores issued in the block are the
        only writes on the s_axi pins, in order, each as one beat with its own address,
        size, strobes and data."""
        beats: list = []
        aws: list = []
        watch = [
            cocotb.start_soon(self._watch_w_beats(beats)),
            cocotb.start_soon(self._watch_ax("aw", aws)),
        ]
        try:
            yield
        finally:
            for t in watch:
                t.kill()
        aw_got = [(a["addr"], 1 << a["size"], a["len"]) for a in aws]
        aw_want = [(addr, size, 0) for addr, size, _ in stores]
        want, got = [], []
        for addr, size, data in stores:
            lane = addr & 7
            want.append((((1 << size) - 1) << lane, data << (8 * lane)))
        for strb, _, data in beats:
            mask = sum(0xFF << (8 * i) for i in range(8) if (strb >> i) & 1)
            got.append((strb, data & mask))
        self._ctl(
            ctl,
            got == want and aw_got == aw_want,
            f"{what} aw(addr,bytes,len)=["
            + ", ".join(f"(0x{a:08x}, {s}, {n})" for a, s, n in aw_got)
            + f"] aw_ok={int(aw_got == aw_want)} beats(wstrb,strobed_wdata)=["
            + ", ".join(f"(0x{s:02x}, 0x{d:x})" for s, d in got)
            + "] issued=["
            + ", ".join(f"(0x{s:02x}, 0x{d:x})" for s, d in want)
            + "]",
        )

    async def _watch_ax(self, ch: str, out: list) -> None:
        """Record addr, len, size, prot and cache of every s_axi ``ch`` (ar, aw) handshake."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if (
                getattr(dut, f"s_axi_{ch}valid").value == 1
                and getattr(dut, f"s_axi_{ch}ready").value == 1
            ):
                out.append({f: self.rd(getattr(dut, f"s_axi_{ch}{f}")) for f in AR_SHAPE_FIELDS})

    async def _hi32_store(self, acc, data: int, fields: int, leg: str) -> SepAxiAccessSeq:
        """A 4-byte store of ``data`` to bits 63:32 of SW_RESET_N with the complement
        of ``fields`` on the unstrobed bits 6:0, through ``acc``.

        CTRL-SWRST-FILL grades on the s_axi pins that the store went out as one W
        beat with WSTRB 0xF0 and the fill on bits 6:0, so the caller's readback
        check grades a store whose unstrobed lanes carry field bits.
        """
        assert SW % 8 == 0, f"test bug: SW_RESET_N at 0x{SW:08x} is not 8-byte aligned"
        fill = ~fields & SW_FIELDS
        beats: list = []
        lane_fill = SepWLaneFill(self.env.axi_agent)
        watch = cocotb.start_soon(self._watch_w_beats(beats))
        lane_fill.arm(fill)
        try:
            seq = await acc(SepAxiOp.WRITE, SW + 4, 4, data)
        finally:
            watch.kill()
            lane_fill.restore()
        ok = len(beats) == 1 and beats[0][:2] == (HI32_WSTRB, fill) and beats[0][2] >> 32 == data
        self._ctl(
            "CTRL-SWRST-FILL",
            ok,
            f"leg={leg} fields=0b{fields:07b} fill=0b{fill:07b} "
            f"beats=[{', '.join(f'(0x{b:02x}, 0x{d:x})' for b, _, d in beats)}] expected one beat "
            f"WSTRB=0x{HI32_WSTRB:02x} with bits 6:0 = fill and bits 63:32 = 0x{data:x}",
        )
        return seq

    async def _hold_leg(self) -> None:
        """CHK-SWRST-HOLD: a write of bits 63:32 alone leaves every field as it was.

        With the Key Manager field at 1 and every domain field at 0, a word store
        to bits 63:32 with every data bit 1 strobes no byte of bits 6:0, so the
        64-bit read-back shows the same fields. A halfword store to bits 31:16
        strobes no byte of bits 6:0 either, so the read-back after it shows the
        same fields (CHK-SWRST-HOLD, store=half); its response, which no
        document states, is logged (INFO-SWRST-HALF; CTRL-SWRST-HALF: it answers
        in the bounded wait). The leg writes the RDL reset value back and reads
        it with a 4-byte LSU-shaped read (CHK-SWRST-WORD).
        """
        held = 1 << IPRST["km"]
        await self._lsu_acc(SepAxiOp.WRITE, SW, 4, held)
        wr = await self._hi32_store(self._lsu_acc, 0xFFFF_FFFF, held, "hold")
        rd = await self._lsu_acc(SepAxiOp.READ, SW, 8)
        fields = int(rd.rdata) & SW_FIELDS
        self._chk(
            "CHK-SWRST-HOLD",
            rd.resp_code == RESP_OKAY and fields == held,
            f"held_fields=0b{held:07b} addr=0x{SW + 4:08x} size=4 data=0xffffffff "
            f"resp={RESP_NAME.get(wr.resp_code, wr.resp_code)} "
            f"readback_resp={RESP_NAME.get(rd.resp_code, rd.resp_code)} "
            f"readback_fields=0b{fields:07b}",
        )
        async with self._store_pins("hold store=half", [(SW + 2, 2, 0xFFFF)]):
            half = await self._lsu_acc(SepAxiOp.WRITE, SW + 2, 2, 0xFFFF)
        self.logger.info("CTRL-SWRST-HALF LOG: halfword store at 0x%08x answered", SW + 2)
        rd = await self._lsu_acc(SepAxiOp.READ, SW, 8)
        self.logger.info(
            "INFO-SWRST-HALF LOG: addr=0x%08x size=2 data=0xffff resp=%s readback_resp=%s "
            "readback=0x%016x held_fields=0b%s chk=CHK-SWRST-HOLD",
            SW + 2,
            RESP_NAME.get(half.resp_code, half.resp_code),
            RESP_NAME.get(rd.resp_code, rd.resp_code),
            int(rd.rdata),
            format(held, "07b"),
        )
        fields = int(rd.rdata) & SW_FIELDS
        self._chk(
            "CHK-SWRST-HOLD",
            rd.resp_code == RESP_OKAY and fields == held,
            f"store=half held_fields=0b{held:07b} addr=0x{SW + 2:08x} size=2 data=0xffff "
            f"readback_resp={RESP_NAME.get(rd.resp_code, rd.resp_code)} "
            f"readback_fields=0b{fields:07b}",
        )
        await self._lsu_acc(SepAxiOp.WRITE, SW, 4, SW_DEFAULT)
        self.sw = SW_DEFAULT & SW_FIELDS
        ar: list = []
        watch = cocotb.start_soon(self._watch_ax("ar", ar))
        try:
            rd = await self._lsu_acc(SepAxiOp.READ, SW, 4)
        finally:
            watch.kill()
        want = {
            "addr": SW,
            "len": 0,
            "size": 2,
            "prot": AXPROT_LSU,
            "cache": lsu_attrs(SW, 2)["cache"],
        }
        self._ctl(
            "CTRL-SWRST-WORD-BUS",
            ar == [want],
            f"s_axi_ar={ar} expected=[{want}]",
        )
        bus = ar[0]
        expect = self.sw
        fields = int(rd.rdata) & SW_FIELDS
        self._chk(
            "CHK-SWRST-WORD",
            rd.resp_code == RESP_OKAY and fields == expect,
            f"addr=0x{bus['addr']:08x} arsize={bus['size']} arlen={bus['len']} "
            f"arprot=0b{bus['prot']:03b} arcache=0x{bus['cache']:x} "
            f"resp={RESP_NAME.get(rd.resp_code, rd.resp_code)} "
            f"readback_fields=0b{fields:07b} expect_fields=0b{expect:07b}",
        )

    def _pipe_vals(self, n: int) -> list[int]:
        """Writes of one group: the held value, then one write that inverts the Key Manager
        field, so only the last write of the group leaves the graded value."""
        return [self.sw] * (n - 1) + [self.sw ^ KM_BIT]

    def _pipe_group(self, phase: str, kind: str, n: int, neg: str | None) -> list[PipeAccess]:
        if kind == "w":
            vals = self._pipe_vals(n)
            if neg == "wr" and phase == "P2":
                vals[-1] = vals[-2]
            awid = int(phase[1:])
            return [PipeAccess(SW, awid, 2, v.to_bytes(4, "little")) for v in vals]
        accs = [PipeAccess(SW, i % PIPE_IDS, 3, nbytes=8) for i in range(n)]
        if neg == "rd" and phase == "P3":
            accs[n // 2] = PipeAccess(SW + 4, accs[n // 2].axi_id, 2, nbytes=4)
        return accs

    async def _pipe_leg(self) -> None:
        """SW_RESET_N reads and writes pipelined on s_axi with a response channel held.

        Golden: sep_reset_ctrl.rdl:10-27 (fields 6:0, sw=rw) and
        reset_controller.adoc:94-110; one response per request with the ID of
        the request (IHI 0022E A3.2.1, A5.3). The writes of a phase share one
        AWID, so they land in order (IHI 0022E A6, "Transaction Ordering"), and
        only the last one changes a field (``_pipe_vals``); the readback after
        the phase equals the last write, and a write of the held value then restores it before
        the next phase. AXI orders no read against a write on the other
        channel (IHI 0022E A6, "Transaction Ordering"), so a read of a phase
        with writes may return the held value or any value written in that
        phase.
        """
        neg = cocotb.plusargs.get(NEG_PIPE)
        if neg is not None:
            if neg not in ("wr", "rd"):
                raise ValueError(f"+{NEG_PIPE}={neg}: expected wr or rd")
            self.logger.info(
                "INFO-NEG-CONTROL: +%s=%s; CHK-SWRST-PIPE-%s must fail", NEG_PIPE, neg, neg.upper()
            )
        drv = self.axi.driver
        watch = AbrBusWatch(("s_axi",))
        rec = watch.rec["s_axi"]
        watch.start()
        n_rd = n_wr = 0
        try:
            for phase, hold, shape, req in PIPE_PHASES:
                groups = [self._pipe_group(phase, k, n, neg) for k, n in shape]
                wr_vals = [self._pipe_vals(n) for k, n in shape if k == "w"]
                want = wr_vals[-1][-1] if wr_vals else self.sw
                legal = {self.sw} | {v for g in wr_vals for v in g}
                ar0, aw0, r0, b0 = len(rec.ar), len(rec.aw), len(rec.r), len(rec.b)
                rst0, bst0 = rec.r_stall_cycles, rec.b_stall_cycles
                held = await held_burst(drv, rec, "s_axi", groups, hold=hold)
                await self._cycles(2)
                accs = [a for g in groups for a in g]
                rd = [(a, ev) for a, ev in zip(accs, held.evs, strict=True) if a.data is None]
                wr = [(a, ev) for a, ev in zip(accs, held.evs, strict=True) if a.data is not None]
                stall = (rec.r_stall_cycles - rst0) if hold == "r" else (rec.b_stall_cycles - bst0)
                wait = {"ar": held.ar_wait, "aw": held.aw_wait}[req]
                ctrl = (
                    f"phase={phase} hold={hold.upper()}READY reads={len(rd)} writes={len(wr)} "
                    f"{hold}_stall_cycles={stall} {req}_wait_cycles={wait} "
                    f"aw_wait={held.aw_wait} ar_wait={held.ar_wait} w_wait={held.w_wait}"
                )
                if stall == 0 or wait == 0:
                    raise AssertionError(
                        f"CTRL-MISSING SWRST-PIPE-{phase}: {ctrl} (want a held response stalled "
                        f"with VALID high and a {req.upper()} wait on s_axi)"
                    )
                self.logger.info("CTRL-SWRST-PIPE-%s PASS: %s", phase, ctrl)

                rd_bad = []
                for a, ev in rd:
                    if not ev.is_set():
                        rd_bad.append(f"(addr=0x{a.addr:08x} id={a.axi_id} no response)")
                        continue
                    resp = worst_resp(getattr(ev.data, "resp", None))
                    data = int.from_bytes(bytes(ev.data.data[: a.nbytes]), "little")
                    if resp != RESP_OKAY or (data & SW_FIELDS) not in legal:
                        rd_bad.append(
                            f"(addr=0x{a.addr:08x} resp={RESP_NAME.get(resp, resp)} data=0x{data:x})"
                        )
                rids = sorted(r[1] for r in rec.r[r0:])
                arids = sorted(r[1] for r in rec.ar[ar0:])
                ok = not rd_bad and rids == arids == sorted(a.axi_id for a, _ in rd)
                if rd:
                    self._chk(
                        "CHK-SWRST-PIPE-RD",
                        ok and all(r[2] == RESP_OKAY for r in rec.r[r0:]),
                        f"phase={phase} reads={len(rd)} rid={rids} arid={arids} "
                        f"expect_fields={'|'.join(f'0b{v:07b}' for v in sorted(legal))} "
                        f"bad=[{' '.join(rd_bad)}]",
                    )
                    n_rd += len(rd)
                if wr:
                    resps = [
                        worst_resp(getattr(ev.data, "resp", None)) if ev.is_set() else -1
                        for _, ev in wr
                    ]
                    bids = sorted(b[1] for b in rec.b[b0:])
                    awids = sorted(a[1] for a in rec.aw[aw0:])
                    rb = await self._sw_read64()
                    restore = await self._acc(SepAxiOp.WRITE, SW, 4, self.sw)
                    rb2 = await self._sw_read64()
                    self._chk(
                        "CHK-SWRST-PIPE-WR",
                        all(r == RESP_OKAY for r in resps)
                        and bids == awids == sorted(a.axi_id for a, _ in wr)
                        and all(b[2] == RESP_OKAY for b in rec.b[b0:])
                        and (rb & SW_FIELDS) == want
                        and restore.resp_code == RESP_OKAY
                        and (rb2 & SW_FIELDS) == self.sw,
                        f"phase={phase} writes={len(wr)} resp={[RESP_NAME.get(r, r) for r in resps]} "
                        f"bid={bids} awid={awids} held_fields=0b{self.sw:07b} "
                        f"readback=0x{rb:016x} expect_fields=0b{want:07b} "
                        f"restore_resp={RESP_NAME.get(restore.resp_code, restore.resp_code)} "
                        f"restore_readback=0x{rb2:016x} expect_fields=0b{self.sw:07b}",
                    )
                    n_wr += len(wr)
        finally:
            watch.stop()
        self.logger.info(
            "INFO-SWRST-PIPE: %d reads and %d writes graded over %d phases",
            n_rd,
            n_wr,
            len(PIPE_PHASES),
        )

    async def _sw_read64(self) -> int:
        seq = await self._acc(SepAxiOp.READ, SW, 8)
        if seq.resp_code != RESP_OKAY:
            raise AssertionError(f"SW_RESET_N 64-bit read resp={RESP_NAME[seq.resp_code]}")
        return int(seq.rdata)

    async def _arm(self, p: ResetProbe, idx: int = 0) -> None:
        val = self.plan.values[p.name][idx % N_VALUES]
        await self.pd.write(p, val)
        got = await self.pd.read(p)
        fc = field_compare(got, val, p.mask)
        self._ctl(
            "CTRL-ARM",
            fc.ok and (val & p.mask) != (p.reset & p.mask),
            f"probe={p.name} wrote=0x{val:08x} read=0x{got:08x} mask=0x{p.mask:08x} "
            f"rdl_reset=0x{p.reset:08x} {fc.fields()}",
        )
        self.armed[p.name] = val

    async def _read(self, p: ResetProbe) -> tuple[int, int]:
        seq = await self._acc(SepAxiOp.READ, p.addr, 4)
        return seq.resp_code, int(seq.rdata) & 0xFFFF_FFFF

    async def _expect(self, p: ResetProbe, want: int) -> tuple[bool, str]:
        resp, got = await self._read(p)
        fc = field_compare(got, want, p.mask)
        return resp == RESP_OKAY and fc.ok, f"{p.name} resp={RESP_NAME[resp]} {fc.fields()}"

    def _ip(self, i: int) -> int:
        return self.rd_known(getattr(cocotb.top, IP_RST_PORTS[i]))

    def _obs_skew(self, dom: str, name: str, rise, falls: dict[str, int | None]) -> None:
        """Signed release skew of one CHK-ISO-REL or CHK-ISO-PAIR sample.

        The specification says reset and isolation are released together and
        states neither the sign nor the bound of the skew.
        """
        clks = list(falls.values())
        known = bool(clks) and None not in (rise, *clks)
        first, last = (min(clks), max(clks)) if known else ("na", "na")
        self.logger.info(
            "INFO-ISO-REL-SKEW: dom=%s pass=%s rst_rise=%s ack_fall_first=%s ack_fall_last=%s "
            "ack_fall_last-rst_rise=%s chk=%s",
            dom,
            name,
            rise,
            first,
            last,
            last - rise if known else "na",
            "CHK-ISO-REL" if name == dom else "CHK-ISO-PAIR",
        )

    async def _resp(self, ev, what: str) -> None:
        """Wait for the response event of ``what`` for at most ``DRAIN_BOUND`` clocks."""
        if ev.is_set():
            return
        try:
            await with_timeout(ev.wait(), DRAIN_BOUND * self.cfg.sys_clk_period_ns, "ns")
        except SimTimeoutError:
            raise AssertionError(f"{what}: no response within {DRAIN_BOUND} clocks") from None

    async def _wait_ip(self, i: int, level: int, what: str) -> None:
        try:
            await self.taps.ip_rst[i].wait_level(level, TAP_BOUND)
        except AssertionError as exc:
            raise AssertionError(f"{what}: ip_rst_n[{i}] {exc}") from exc

    # ---- scenario -----------------------------------------------------------
    async def run_scenario(self) -> None:
        self.seed = self.random_seed()
        self.k = 0
        self.plan = Plan(self.seed)
        self.key_beat = "sep_swiso_km_key_beat" in cocotb.plusargs
        if self.key_beat:
            self.required_evidence = type(self).required_evidence + (
                "CHK-ISO-KEY-DRAIN",
                "CHK-KM-UNMAPPED-DECERR",
                "CHK-KM-UNMAPPED-RECOVER",
            )
        self.logger.info("SEED %s seed=%d", TEST, self.seed)
        for line in self.plan.lines:
            self.logger.info(line)
        self.logger.info(
            "ENV tap_bound=%d drain_bound=%d trng_hold=%d km_bound=%d "
            "key_beat_aw_bound=%d key_beat_list_bound=%d (clk_i cycles) leg_c=%d",
            TAP_BOUND,
            DRAIN_BOUND,
            TRNG_HOLD,
            KM_BOUND,
            KEY_BEAT_AW_BOUND,
            KEY_BEAT_LIST_BOUND,
            int(self.key_beat),
        )
        await self.bring_up_no_cpu()
        dut = cocotb.top
        self.taps = SepResetTaps(dut).start()
        self.chan = SepAxiChanMon("s_axi", dut).start()
        self.isolog = IsoSlvLog(dut).start()
        self.dbglog = IsoDbgLog(dut).start()
        # domain -> one (ok, text) per leg B phase, for CHK-ISO-DBG-STATE
        self.dbg_seen: dict[str, list[tuple[bool, str]]] = {v: [] for v in IPRST}
        self.taps.log_map(self.logger)
        self.late_fail: list[str] = []
        self.post_reach: dict[str, int] = {"hmac": 0, "kmac": 0, "abr": 0}
        self.wr_okay: set[str] = set()  # domains whose probe write answered OKAY
        self.rel_held_low: dict[str, int] = {}  # held pair: second tap at first rise
        # pass -> victim -> first probe read after its release write's response
        self.rel_first: dict[str, dict[str, tuple[bool, str]]] = {}
        self.pd = SepResetProbeDriver(self)
        self.axi = self.env.axi_agent.driver.axi
        self.hold = SepAxiReadyHold(self, "s_axi")
        self.armed: dict[str, int] = {}
        try:
            sw0 = await self._sw_read64()
            self._ctl(
                "CTRL-SWRST-FIRST",
                (sw0 & SW_FIELDS) == SW_DEFAULT,
                f"SW_RESET_N=0x{sw0:016x} fields=0x{sw0 & SW_FIELDS:02x}",
            )
            self.sw = sw0 & SW_FIELDS
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            self.off = self.chan.clk - self.taps.iso_req.clk
            self.iso_off = self.isolog.clk - self.taps.iso_req.clk
            self.dbg_off = self.dbglog.clk - self.taps.iso_req.clk
            self.logger.info(
                "INFO-CLOCKS: chan_mon_clk=%d tap_clk=%d offset=%d iso_stage_offset=%d",
                self.chan.clk,
                self.taps.iso_req.clk,
                self.off,
                self.iso_off,
            )
            await FallingEdge(dut.clk_i)
            await self._leg_a()
            await self._leg_b()
            if self.key_beat:
                await self._leg_key_beat()
            await self._hold_leg()
            await self._pipe_leg()
        finally:
            self.hold.release_all()
            await self._gate(False)
            await self.taps.stop()
            await self.chan.stop()
            await self.isolog.stop()
            await self.dbglog.stop()
        self.logger.info(
            "INFO-ISO-DRAIN-POST-REACH: graded passes per domain %s",
            " ".join(f"{k}={v}" for k, v in self.post_reach.items()),
        )
        if self.late_fail:
            raise AssertionError("; ".join(self.late_fail))
        self.result_pass(TEST, self.seed, self.k)

    # ---- leg A --------------------------------------------------------------
    async def _leg_a(self) -> None:
        for d in DOMS:
            await self._arm(PROBE[d])
        for p in UNRELATED:
            await self._arm(p)
        await self._gate(True)
        scope = await self._rsvd_leg()
        falls: dict[str, int] = {d: 0 for d in DOMS}
        self.spaced: list[str] = []
        for st in self.plan.steps:
            if len(st.doms) == 1:
                await self._gate(False)
            m = self.taps.mark()
            await self._subset_step(st)
            for d in DOMS:
                falls[d] += len(self.taps.ip_rst[IPRST[d]].fall_clks_since(m[f"ip_rst_{IPRST[d]}"]))
            if scope is not None:
                moved = [
                    (
                        d,
                        self.taps.ip_rst[IPRST[d]].fall_clks_since(m[f"ip_rst_{IPRST[d]}"]),
                        self.taps.ip_rst[IPRST[d]].rise_clks_since(m[f"ip_rst_{IPRST[d]}"]),
                    )
                    for d in st.doms
                ]
                d0, fl, rs = moved[0]
                self._chk(
                    "CHK-SWRST-SCOPE",
                    scope["ok"] and bool(fl) and bool(rs),
                    f"taps stable 0b{scope['taps']:06b} over {scope['cycles']} cycles "
                    f"(edges={scope['edges']}) unrelated_regs_unchanged="
                    f"{scope['kept']}/{scope['n']} control tap moved dom={d0} "
                    f"fall={fl[0] if fl else -1} rise={rs[0] if rs else -1}",
                )
                scope = None
            await self._gate(True)
        self._ctl(
            "CTRL-SUBSET-SPACED",
            len(self.spaced) >= 2,
            "one write per domain over three or more domains with TRNG, asserted and released: "
            + "; ".join(self.spaced),
        )
        self._chk(
            "CHK-SUBSET-COVER",
            all(falls[d] >= 1 for d in DOMS),
            f"all six domains asserted at least once steps={len(self.plan.steps)} "
            + " ".join(f"{d}_falls={falls[d]}" for d in DOMS),
        )

    async def _rsvd_leg(self) -> dict:
        """Step 3: bits 63:7 in the three shapes; nothing moves."""
        before = await self._sw_read64()
        fields = before & SW_FIELDS
        m = self.taps.mark()
        n_writes = n_resp = 0
        for shape in ("w64", "hi32", "lo32"):
            rs = self.plan.rsvd_leg[shape]
            if shape == "w64":
                word = (rs << RSVD_LSB) | fields
                async with self._store_pins("rsvd shape=w64", [(SW, 8, word)]):
                    seq = await self._acc(SepAxiOp.WRITE, SW, 8, word)
                hi = rs
            elif shape == "hi32":
                seq = await self._hi32_store(self._acc, rs, fields, "rsvd")
                hi = rs << RSVD_W32
            else:
                word = (rs << RSVD_LSB) | fields
                async with self._store_pins("rsvd shape=lo32", [(SW, 4, word)]):
                    seq = await self._acc(SepAxiOp.WRITE, SW, 4, word)
                hi = rs
            n_writes += 1
            n_resp += seq.resp_code >= 0
            rb = await self._sw_read64()
            self._chk(
                "CHK-SWRST-RSVD",
                (rb & SW_FIELDS) == fields,
                f"leg=rsvd shape={shape} writes={n_writes} responses={n_resp} "
                f"(resp={RESP_NAME[seq.resp_code]}) "
                f"hi=0x{hi:x} written_fields=0b{fields:07b} readback_fields=0b{rb & SW_FIELDS:07b} "
                f"readback_resp=OKAY",
            )
        await RisingEdge(cocotb.top.clk_i)
        cycles = self.taps.ip_rst[1].clk - m["ip_rst_1"].clk
        edges = sum(
            self.taps.ip_rst[IPRST[d]].rises_since(m[f"ip_rst_{IPRST[d]}"])
            + len(self.taps.ip_rst[IPRST[d]].fall_clks_since(m[f"ip_rst_{IPRST[d]}"]))
            for d in DOMS
        )
        taps = sum(self._ip(IPRST[d]) << i for i, d in enumerate(DOMS))
        kept = 0
        regs = (*(PROBE[d] for d in DOMS), *UNRELATED)
        for p in regs:
            ok, _ = await self._expect(p, self.armed[p.name])
            kept += int(ok)
        return {
            "ok": edges == 0 and kept == len(regs) and taps == 0b111111,
            "taps": taps,
            "cycles": cycles,
            "edges": edges,
            "kept": kept,
            "n": len(regs),
        }

    def _sw_word(self, shape: str, rsvd: int) -> tuple[int, int, int]:
        """(address, size, data) of a field write in ``shape`` with reserved bits."""
        if shape == "w64":
            return SW, 8, (rsvd << RSVD_LSB) | self.sw
        return SW, 4, ((rsvd << RSVD_LSB) | self.sw) & 0xFFFF_FFFF

    async def _issue_writes(
        self, words: list[tuple[int, int, int]], doms: tuple[str, ...], level: int, spacing: int
    ) -> tuple[list, list[str]]:
        """Issue the writes of a step. In a one-write-per-domain step, write ``k + 1``
        goes out the drawn spacing after the isolate request paths of write ``k``
        read their new level.

        At that clock the request paths of the fields of the later writes must
        still read their old level ``level``; each one that does not is returned
        as ``<dom>:<path>``.
        """
        w = self.taps.iso_req
        evs, moved = [], []
        for k, (addr, size, data) in enumerate(words):
            if k:
                for x in FIELD_REQ[doms[k - 1]]:
                    try:
                        await w.wait_level(1 - level, TAP_BOUND, bit=iso_name(X[x]))
                    except AssertionError as exc:
                        raise AssertionError(f"leg A write {k - 1} ({doms[k - 1]}): {exc}") from exc
                moved += [
                    f"{f}:{x}"
                    for f in doms[k:]
                    for x in FIELD_REQ[f]
                    if w.level(iso_name(X[x])) != level
                ]
                await self._cycles(spacing)
            evs.append(
                self.axi.init_write(
                    address=addr,
                    data=data.to_bytes(size, "little"),
                    size=_SIZE_CODE[size],
                    awid=SW_ID,
                )
            )
        for k, ev in enumerate(evs):
            await self._resp(ev, f"leg A write {k}")
        return evs, moved

    async def _grade_write_fields(
        self, view: PassView, before: int, seq: list[int], doms: tuple[str, ...], level: int
    ) -> tuple[bool, str]:
        """Grade bits 6:0 of every write of a step on the isolate and reset taps.

        ``seq[k]`` is the field value written by write ``k``; ``before`` is the
        value before the first write. Every field ``F`` (Key Manager and the six
        domains) has isolate request paths that follow ``F`` alone
        (``FIELD_REQ``) and the engine reset ``ip_rst_n[F]``. Each of those taps
        moves once for every write that changes ``F`` and never otherwise, so
        a field that a write does not target, a reserved bit that sets a field
        for one write, or a dropped write, changes an edge count. With the
        order check of the caller (each edge after its own write's AW handshake,
        each isolate request edge before that of the next write) the state of every field after
        every write equals the written value.
        """
        for d in doms:
            for x in FIELD_REQ[d]:
                await self.taps.iso_req.wait_level(1 - level, TAP_BOUND, bit=iso_name(X[x]))
            await self._wait_ip(IPRST[d], level, f"field grade {d}")
        ok = True
        parts = []
        for f in ("km", *DOMS):
            i = IPRST[f]
            prev, want = before, 0
            for v in seq:
                want += ((prev ^ v) >> i) & 1
                prev = v
            w = self.taps.iso_req
            req_n = [
                w.rises_since(view.m["iso_req"], iso_name(X[x]))
                + len(w.fall_clks_since(view.m["iso_req"], iso_name(X[x])))
                for x in FIELD_REQ[f]
            ]
            ipw = self.taps.ip_rst[i]
            ip_n = ipw.rises_since(view.m[f"ip_rst_{i}"]) + len(
                ipw.fall_clks_since(view.m[f"ip_rst_{i}"])
            )
            ok &= all(n == want for n in req_n) and ip_n == want
            parts.append(f"{f}:{want}/{'+'.join(map(str, req_n))}/{ip_n}")
        written = ",".join(f"0b{v & SW_FIELDS:07b}" for v in seq)
        return ok, (
            f" per_write_fields={written} field_edges(want/req/ip_rst)={';'.join(parts)}"
            f" field_grade={int(ok)}"
        )

    async def _subset_step(self, st: StepDraw) -> None:
        wi = 0
        for phase, level in (("assert", 0), ("release", 1)):
            words = []
            fields_seq = []
            sw_before = self.sw
            group = [st.doms] if st.style == "one" else [(d,) for d in st.doms]
            for g in group:
                for d in g:
                    if level:
                        self.sw |= 1 << IPRST[d]
                    else:
                        self.sw &= ~(1 << IPRST[d])
                words.append(self._sw_word(st.shapes[wi], st.rsvd[wi]))
                fields_seq.append(self.sw)
                wi += 1
            await RisingEdge(cocotb.top.clk_i)
            view = PassView(self.taps, self.chan, self.off)
            async with self._store_pins(f"subset step={st.idx} phase={phase}", words):
                evs, moved = await self._issue_writes(words, st.doms, level, st.spacing)
            effect_ok, effect = not moved, ""
            if st.style == "per":
                # One write per domain: each write goes out the drawn spacing after
                # the isolate request of the domain before it moves, and at that clock
                # the requests of the later domains still read their old level. Each
                # write's field shows on the isolate request of its own domain (it
                # rises on an assert and falls on a release) after that write's AW
                # handshake and before the edge of the next domain, and the reset
                # tap of the domain moves after that AW handshake too, so no write
                # changes a field it does not carry and none is dropped.
                for d in st.doms:
                    await self._wait_ip(IPRST[d], level, f"step {st.idx} {phase} {d}")
                aws = view.beats("aw", (SW_ID,))
                edges = []
                for k, d in enumerate(st.doms):
                    if level:
                        e = view.req_fall(HOST_MASK[d], view.m["iso_req"].clk)
                    else:
                        e = view.req_rise(HOST_MASK[d], view.m["iso_req"].clk)
                    aw_k = aws[k][0] if k < len(aws) else None
                    r = view.ip_edge(IPRST[d], level)
                    edges.append((d, aw_k, e, r))
                for k, (d, aw_k, e, r) in enumerate(edges):
                    after_own = None not in (aw_k, e, r) and min(e, r) > aw_k
                    before_next = k + 1 == len(edges) or (
                        e is not None and edges[k + 1][2] is not None and e < edges[k + 1][2]
                    )
                    effect_ok &= after_own and before_next
                effect = f" later_moved_at_gate=[{','.join(moved)}] write_effects=" + ",".join(
                    f"{d}:aw={aw_k}->req_{'fall' if level else 'rise'}={e}->rst={r}"
                    for d, aw_k, e, r in edges
                )
                fields_ok, fields_log = await self._grade_write_fields(
                    view, sw_before, fields_seq, st.doms, level
                )
                effect_ok &= fields_ok
                effect += fields_log
                gaps = [
                    edges[k + 1][1] - edges[k][2]
                    for k in range(len(edges) - 1)
                    if None not in (edges[k + 1][1], edges[k][2])
                ]
                if st.spaced_trng and len(gaps) == len(edges) - 1 and min(gaps) > 0:
                    self.spaced.append(
                        f"step={st.idx} phase={phase} spacing={st.spacing} "
                        f"aw={','.join(f'{d}:{aw}' for d, aw, _, _ in edges)} "
                        f"clocks_from_request_edge_to_next_aw={gaps}"
                    )
            codes = [
                int(max(ev.data.resp))
                if isinstance(ev.data.resp, (list, tuple))
                else int(ev.data.resp)
                for ev in evs
            ]
            rb = await self._sw_read64()
            his = ",".join(f"0x{(w[2] >> RSVD_LSB):x}" for w in words)
            self._chk(
                "CHK-SWRST-RSVD",
                (rb & SW_FIELDS) == self.sw and effect_ok,
                f"leg=subset step={st.idx} phase={phase} n={len(words)} writes "
                f"responses={len(codes)} ({','.join(RESP_NAME.get(c, str(c)) for c in codes)}) "
                f"hi={his} written_fields=0b{self.sw:07b} readback_fields=0b{rb & SW_FIELDS:07b}"
                f"{effect}",
            )
            for d in st.doms:
                await self._wait_ip(IPRST[d], level, f"step {st.idx} {phase} {d}")
                for x in FIELD_REQ[d]:
                    await self.taps.iso_req.wait_level(1 - level, TAP_BOUND, bit=iso_name(X[x]))
        # Probes and unrelated registers.
        n_reset = n_kept = 0
        bad = []
        for d in DOMS:
            p = PROBE[d]
            want = p.reset if d in st.doms else self.armed[p.name]
            ok, desc = await self._expect(p, want)
            if d in st.doms:
                n_reset += int(ok)
            else:
                n_kept += int(ok)
            if not ok:
                bad.append(desc)
        for p in UNRELATED:
            ok, desc = await self._expect(p, self.armed[p.name])
            n_kept += int(ok)
            if not ok:
                bad.append(desc)
        n_other = len(DOMS) - len(st.doms) + len(UNRELATED)
        s_bits = sum(1 << IPRST[d] for d in st.doms)
        vals = (
            f"step={st.idx} S=0b{s_bits:07b} probes_reset={n_reset}/{len(st.doms)} "
            f"others_retained={n_kept}/{n_other} style={st.style} spacing={st.gap}"
            + (f" mismatch={bad}" if bad else "")
        )
        ok = n_reset == len(st.doms) and n_kept == n_other
        if len(st.doms) >= 2:
            self._chk("CHK-SUBSET", ok, vals)
        else:
            self._ctl("CTRL-SUBSET", ok, vals)
        for d in st.doms:
            await self._arm(PROBE[d], 1)

    # ---- leg B --------------------------------------------------------------
    async def _leg_b(self) -> None:
        from seq_lib.sep_km_mem_smoke_seq import SW_RESET_N_RELEASE_KM, sep_km_release_seq

        for d in DOMS:
            for p in PROBES_B[d]:
                if p.name not in self.armed:
                    await self._arm(p)
        view = PassView(self.taps, self.chan, self.off)
        await self.start_seq(sep_km_release_seq("km_release"))
        self.sw = SW_RESET_N_RELEASE_KM & SW_FIELDS
        await self._wait_ip(IPRST["km"], 1, "Key Manager release")
        await self._wait_ack(KM_KEY_HKA, 0, "Key Manager key paths after release")
        self._dbg_phase("km_release", view, {"km": (None, None, view.beats("aw")[0][0])})
        await self._calibrate_drain_placement()
        for name in ("otbn", "aes", "hmac", "kmac", "abr", "pair0", "pair1"):
            await self._pass(self.plan.passes[name])
        await self._km_pass()
        # TRNG baseline: the Key Manager held.
        await self._sw_write_seq(self.sw & ~KM_BIT)
        await self._wait_ack(KM_KEY_HKA, 1, "Key Manager key paths after the hold")
        await self._wait_ip(IPRST["km"], 0, "Key Manager hold")
        await self._pass(self.plan.passes["trng"], baseline=KM_SET)
        await self._sw_write_seq(self.sw | KM_BIT)
        await self._wait_ip(IPRST["km"], 1, "Key Manager release after TRNG")
        self._grade_dbg_state()

    def _dbg_phase(
        self,
        phase: str,
        view: PassView,
        moves: dict[str, tuple[int | None, int | None, int | None]],
        held: tuple[str, ...] = (),
    ) -> None:
        """Record the debug-bus state steps of every domain from the mark of ``view`` to now.

        ``moves`` gives, per domain written in the phase, the tap clocks of its assert write,
        of the latest clock at which the state may still reach 0, and of its release write.
        A domain with no assert write starts in reset. ``held`` names the domains in reset for
        the whole phase; every other domain runs.
        """
        start = view.m["iso_req"].clk
        for dom, k in IPRST.items():
            seen = self.dbglog.states(k, start, self.dbg_off)
            vals = [v for _, v in seen]
            if dom not in moves:
                want = [DBG_RESET if dom in held else DBG_RUN]
                ok = vals == want
                text = f"{phase}:steady"
            else:
                aw, low_by, rel_aw = moves[dom]
                want = [DBG_RUN, DBG_DRAIN, DBG_RESET, DBG_RUN]
                if aw is None:
                    want = want[2:]
                ok = vals == want and rel_aw is not None and seen[-1][0] > rel_aw
                if ok and aw is not None:
                    ok = seen[1][0] > aw and seen[2][0] <= low_by
                text = f"{phase}:assert_aw={aw}/window={low_by}/release_aw={rel_aw}"
            steps = ",".join(f"{'X' if v is None else v}@{c}" for c, v in seen[:8])
            text += f"/states={steps}/want={','.join(map(str, want))}"
            self.dbg_seen[dom].append((ok, text))

    def _grade_dbg_state(self) -> None:
        """CHK-ISO-DBG-STATE: one line per domain over every phase of leg B."""
        n_phases = len(self.plan.passes) + 2  # the Key Manager release and its pass
        for dom, k in IPRST.items():
            want0 = DBG_RUN if (SW_DEFAULT >> k) & 1 else DBG_RESET
            first = self.dbglog.chg[k][0][1] if self.dbglog.chg[k] else None
            recs = self.dbg_seen[dom]
            bad = [text for ok, text in recs if not ok]
            moved = [text for ok, text in recs if ok and ":steady" not in text]
            steady = sum(ok for ok, text in recs if ":steady" in text)
            self._chk_late(
                "CHK-ISO-DBG-STATE",
                first == want0 and not bad and bool(moved) and len(recs) == n_phases,
                f"dom={dom} ext_debug_bus_o[{DBG_LANE * DBG_LANE_W + 2 * k + 1}:"
                f"{DBG_LANE * DBG_LANE_W + 2 * k}] first={first} want_first={want0} "
                f"phases={len(recs)}/{n_phases} steady_ok={steady} bad={len(bad)} "
                + "; ".join((bad or moved)[:3]),
            )
        self.logger.info(
            "INFO-ISO-DBG-LANE: lane %d bits 15:14 values seen %s",
            DBG_LANE,
            sorted({str(v) for _, v in self.dbglog.chg[-1]}),
        )

    async def _calibrate_drain_placement(self) -> None:
        """Latencies that place a host transaction at the isolate stage of OTBN, AES and EDN.

        ``lat_req``: clocks from the issue of a ``SW_RESET_N`` write to the rise of
        the host isolate request it causes (measured on HMAC, released again).
        ``lat_stage[(d, op)]``: clocks from the issue of a host read or write of the
        host probe of D to its handshake at the slave side of D's host isolate stage
        (for TRNG the EDN stage). Placement values only, never expected values.
        """
        dut = cocotb.top
        await self._gate(False)
        await FallingEdge(dut.clk_i)
        m = self.taps.mark()
        c0 = self.taps.iso_req.clk
        ev = self._sw_issue(self.sw & ~(1 << IPRST["hmac"]))
        rise = await self.taps.iso_req.wait_rise(
            m["iso_req"], TAP_BOUND, bit=iso_name(X["host_hmac"])
        )
        self.lat_req = rise - c0
        await self._resp(ev, "drain calibration SW_RESET_N write")
        await self._wait_ip(IPRST["hmac"], 0, "drain calibration")
        await self._sw_write_seq(self.sw)
        await self._wait_ip(IPRST["hmac"], 1, "drain calibration release")
        await self._arm(PROBE["hmac"], 2)
        self.lat_stage: dict[tuple[str, str], int] = {}
        for d in PLACED:
            probe = HOST_PROBE[d]
            for op in ("rd", "wr"):
                await FallingEdge(dut.clk_i)
                start = self.taps.iso_req.clk
                c0 = start
                if op == "rd":
                    ev = self.axi.init_read(address=probe.addr, length=4, size=2, arid=HOST_IDS[0])
                else:
                    ev = self.axi.init_write(
                        address=probe.addr,
                        data=self.armed[probe.name].to_bytes(4, "little"),
                        size=2,
                        awid=HOST_IDS[0],
                    )
                await self._resp(ev, f"drain calibration {d} {op}")
                await self._cycles(4)
                ch = "ar" if op == "rd" else "aw"
                hs = self.isolog.since(start, HOST_MASK[d], self.iso_off)[ch]
                if not hs:
                    raise AssertionError(f"drain calibration: no {ch} handshake at the {d} stage")
                self.lat_stage[(d, op)] = hs[0] - c0
        self.logger.info(
            "INFO-CAL-DRAIN: issue_to_iso_req=%d issue_to_stage=%s",
            self.lat_req,
            ",".join(f"{d}/{op}:{v}" for (d, op), v in self.lat_stage.items()),
        )
        await self._gate(True)

    async def _sw_write_seq(self, value: int) -> None:
        seq = await self._acc(SepAxiOp.WRITE, SW, 4, value)
        if seq.resp_code != RESP_OKAY:
            raise AssertionError(f"SW_RESET_N write 0x{value:02x} resp={RESP_NAME[seq.resp_code]}")
        self.sw = value & SW_FIELDS

    async def _wait_ack(self, mask: int, level: int, what: str) -> None:
        for _ in range(KM_BOUND):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            v = self.taps.iso_ack_now()
            if v is not None and ((v & mask) == (mask if level else 0)):
                await FallingEdge(cocotb.top.clk_i)
                return
        raise AssertionError(f"{what}: isolate-complete bits 0x{mask:04x} did not read {level}")

    def _sw_issue(self, value: int):
        return self.axi.init_write(
            address=SW, data=(value & 0xFFFF_FFFF).to_bytes(4, "little"), size=2, awid=SW_ID
        )

    async def _pass(self, pd: PassDraw, baseline: int = 0) -> None:
        dut = cocotb.top
        victims = pd.victims
        d = victims[0]
        # Step 6: arm and read back the probes of the victims (path live).
        for v in victims:
            for p in PROBES_B[v]:
                await self._arm(p, 2)
        req0 = self.taps.iso_req_now()
        self._ctl(
            "CTRL-ISO-BASELINE",
            req0 == baseline,
            f"pass={pd.name} iso_req=0x{req0 or 0:04x} baseline=0x{baseline:04x}",
        )
        await RisingEdge(dut.clk_i)
        view = PassView(self.taps, self.chan, self.off)
        hold_r = d in PLACED
        if hold_r:
            self.hold.hold("r")
        # Step 7: host transactions and the SW_RESET_N write(s). For OTBN and AES the
        # first host transaction, and for TRNG the first host read, is placed from
        # the calibration so that the isolate stage accepts it one clock before the
        # isolate request rises, and the SW_RESET_N write goes out first; the other
        # domains take the drawn delay after their transactions.
        host_evs = []
        probe = HOST_PROBE[d]

        def issue_host() -> None:
            for i, op in enumerate(pd.ops):
                tid = HOST_IDS[i]
                if op == "rd":
                    ev = self.axi.init_read(address=probe.addr, length=4, size=2, arid=tid)
                else:
                    ev = self.axi.init_write(
                        address=probe.addr,
                        data=self.armed[probe.name].to_bytes(4, "little"),
                        size=2,
                        awid=tid,
                    )
                host_evs.append((op, tid, ev))

        v1 = self.sw & ~(1 << IPRST[d])
        v2 = v1 & ~(1 << IPRST[victims[1]]) if len(victims) == 2 else v1
        sw_evs: list = []
        # Falling-edge offsets of the actions, relative to the first SW_RESET_N write.
        t_host = -pd.delay
        if hold_r:
            # The AR channel carries no other host transaction ahead of the first read.
            place_op = "rd" if d == "trng" else pd.ops[0]
            t_host = self.lat_req - 1 - self.lat_stage[(d, place_op)]
            self.logger.info(
                "INFO-DRAIN-PLACE: pass=%s first_op=%s host_issue_after_write=%d (drawn delay %d "
                "not used)",
                pd.name,
                place_op,
                t_host,
                pd.delay,
            )
        # At an equal offset the SW_RESET_N write goes first, so a host write cannot
        # queue ahead of it on the AW channel.
        actions = [(0, "sw1"), (t_host, "host")]
        if len(victims) == 2:
            actions.append((pd.gap, "sw2"))
        base = min(t for t, _ in actions)
        await FallingEdge(dut.clk_i)
        for t in range(max(t for t, _ in actions) - base + 1):
            for at, what in actions:
                if at - base != t:
                    continue
                if what == "host":
                    issue_host()
                elif what == "sw1":
                    sw_evs.insert(0, self._sw_issue(v1))
                else:
                    sw_evs.append(self._sw_issue(v2))
            await FallingEdge(dut.clk_i)
        self.sw = v2
        if hold_r:
            await self._hold_until_iso_req(pd, view, host_evs)
            self.hold.release("r")
            await FallingEdge(dut.clk_i)
            # One read and one write of the POST probe of D, issued after the
            # isolate request of D reads 1: the stage first sees them after the
            # rise, so each gets the isolate answer (CHK-ISO-DRAIN-RESP, POST).
            post_probe = POST_PROBE[d]
            ev = self.axi.init_read(address=post_probe.addr, length=4, size=2, arid=POST_RD_ID)
            host_evs.append(("rd", POST_RD_ID, ev))
            # A shadowed register takes a value only from two equal writes, so this
            # write and the window writes carry the same value.
            post_val = pd.writes[0][2] if post_probe.shadowed else self.armed[post_probe.name]
            ev = self.axi.init_write(
                address=post_probe.addr,
                data=post_val.to_bytes(4, "little"),
                size=2,
                awid=POST_WR_ID,
            )
            host_evs.append(("wr", POST_WR_ID, ev))
        # Step 8: every accepted transaction completes; the resets assert.
        for op, tid, ev in host_evs:
            for _ in range(DRAIN_BOUND):
                if ev.is_set():
                    break
                await RisingEdge(dut.clk_i)
            else:
                raise AssertionError(f"pass={pd.name}: host {op} id={tid} never completed")
        for ev in sw_evs:
            await self._resp(ev, f"pass={pd.name} SW_RESET_N assert write")
        for v in victims:
            await self._wait_ip(IPRST[v], 0, f"pass={pd.name} {v} reset")
        fall = {v: view.ip_fall(IPRST[v]) for v in victims}
        # Step 9: the isolated window.
        win_start = view.cyc
        win = await self._window(pd)
        win["start_cyc"] = win_start
        win_end = view.cyc
        # Step 10: hold from the end of the window, release in the order of the pass,
        # wait for the rise.
        while view.cyc < win_end + pd.hold:
            await RisingEdge(dut.clk_i)
        rel_order = list(victims) if pd.order != "rev" else list(reversed(victims))
        rel_evs = []
        rel_marks = []
        # The i-th release write is the i-th ID-0 AW handshake after this count, so
        # each victim is graded against its own write.
        rel_base = len(view.beats("aw", (SW_ID,)))
        # The second release goes out only after the tap of the first victim reads 1,
        # so a tap that rises on the write of the other victim rises before its own
        # write. A held pair also waits for the first write's response and grades
        # the second victim's tap at that clock (its field is still 0); the other
        # pair waits ``pd.gap`` clocks more and logs that tap.
        other_at_rise = None
        for i, v in enumerate(rel_order):
            if i:
                first = rel_order[0]
                if pd.rel_held:
                    await self._resp(rel_evs[0], f"pass={pd.name} {first} release write")
                await self._wait_ip(IPRST[first], 1, f"pass={pd.name} {first} release")
                other_at_rise = self._ip(IPRST[v])
                if pd.rel_held:
                    self.rel_held_low[pd.name] = other_at_rise
                else:
                    await self._cycles(pd.gap)
            self.sw |= 1 << IPRST[v]
            rel_marks.append((v, rel_base + i))
            rel_evs.append(self._sw_issue(self.sw))
        for v, ev in zip(rel_order, rel_evs):
            await self._resp(ev, f"pass={pd.name} {v} release write")
        # The first access to each victim is read after the release write responses,
        # and its ip_rst_n is already high when that read returns. Only the first read
        # has no wait on the reset or isolate taps before it, as firmware uses an engine
        # after the write. In a pair pass the second victim's read follows the first
        # read, and in a held pair the first victim's reset is waited high before the
        # second release write.
        first = {}
        for v in rel_order:
            ok, desc = await self._expect(PROBES_B[v][0], PROBES_B[v][0].reset)
            rst_hi = self._ip(IPRST[v])
            first[v] = (ok and rst_hi == 1, f"{desc} ip_rst_n_at_return={rst_hi}")
        self.rel_first[pd.name] = first
        for v in victims:
            await self._wait_ip(IPRST[v], 1, f"pass={pd.name} {v} release")
        set_all = 0
        for v in victims:
            set_all |= TABLE[v]
        await self._wait_ack(set_all & ~baseline, 0, f"pass={pd.name} isolate-complete release")
        await self._cycles(REL_SETTLE)
        await self._grade_pass(pd, view, host_evs, fall, rel_marks, win, baseline, other_at_rise)

    async def _hold_until_iso_req(self, pd: PassDraw, view: PassView, host_evs) -> None:
        """Keep RREADY low until the isolate request of every host stage of D reads 1.

        For TRNG the hold lasts until the ESRC and CSRNG host stages also report
        isolated, or ``TRNG_HOLD`` clocks after the request reads 1. Every TRNG
        host transaction targets EDN, so the held first read keeps the EDN stage
        from completing its drain while the other two complete.
        CTRL-ISO-TRNG-EDN-LAST: at least one ``clk_i`` sample, at ReadOnly, of the
        isolate-complete taps reads ESRC 1, CSRNG 1 and EDN 0 while the held read
        has no response at the master and the slave side of the EDN host isolate
        stage has more AR than R handshakes since the pass began.
        """
        dut = cocotb.top
        d = pd.victims[0]
        held = next((tid, ev) for op, tid, ev in host_evs if op == "rd") if d == "trng" else None
        hits: list[tuple[int, int]] = []  # (tap clock, EDN stage reads open)
        pattern = 0
        req_clk = None
        for _ in range(DRAIN_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if req_clk is None and all(
                self.taps.iso_req.level(iso_name(x)) for x in view._bits(HOST_MASK[d])
            ):
                req_clk = view.cyc
            if held is None:
                if req_clk is not None:
                    return
                continue
            ack = self.taps.iso_ack_now()
            if ack is not None and ack & HOST_MASK[d] == TRNG_SIBS:
                pattern += 1
                st = self.isolog.since(view.m["iso_req"].clk, EDN_MASK, self.iso_off)
                stage_open = len(st["ar"]) - len(st["r"])
                if not held[1].is_set() and stage_open > 0:
                    hits.append((view.cyc, stage_open))
            sibs_done = ack is not None and ack & TRNG_SIBS == TRNG_SIBS
            if req_clk is not None and (sibs_done or view.cyc - req_clk >= TRNG_HOLD):
                break
        else:
            raise AssertionError(
                f"pass={pd.name}: isolate request of {d} did not read 1 within "
                f"{DRAIN_BOUND} clocks of the SW_RESET_N write"
            )
        first = hits[0] if hits else (None, None)
        self._ctl(
            "CTRL-ISO-TRNG-EDN-LAST",
            bool(hits),
            f"pass={pd.name} held_rd_id={held[0]} samples={len(hits)} pattern_samples={pattern} "
            f"first_cycle={first[0]} edn_stage_open={first[1]} "
            "expected=trng_entropy_source:1,trng_csrng:1,trng_edn:0,master_open,edn_stage_open>0",
        )

    async def _window(self, pd: PassDraw) -> dict:
        res = {"rd4": [], "slverr": 0, "n": 0, "other": [], "writes": 0, "lanes": [], "wr": []}
        ar_pins = []
        for size, addr in pd.reads:
            ar_task = cocotb.start_soon(capture_ax("ar", "s_axi"))
            seq = await self._acc(SepAxiOp.READ, addr, size)
            ar_pins.append((size, addr, take_handshake(ar_task)))
            res["n"] += 1
            res["slverr"] += int(seq.resp_code == RESP_SLVERR)
            res["lanes"] += iso_lanes(size, addr, int(seq.rdata), seq.resp_code)
            if size == 4:
                res["rd4"].append((addr, int(seq.rdata) & 0xFFFF_FFFF, seq.resp_code))
            else:
                res["other"].append(
                    f"{size}B@0x{addr:08x}={int(seq.rdata):#x}/{RESP_NAME[seq.resp_code]}"
                )
        self._ar_shape_ctl("CTRL-ISO-READ-AR", ar_pins, what=f"pass={pd.name} ")
        for size, addr, data in pd.writes:
            async with self._store_pins(
                f"pass={pd.name}", [(addr, size, data)], "CTRL-ISO-WRITE-PINS"
            ):
                seq = await self._acc(SepAxiOp.WRITE, addr, size, data)
            res["n"] += 1
            res["writes"] += 1
            res["slverr"] += int(seq.resp_code == RESP_SLVERR)
            res["wr"].append((size, addr, data, seq.resp_code))
        if pd.victims[0] == "abr":
            # The open owners grade the SLVERR answer of an MLKEM_STATUS read in the
            # isolated window; this leaf logs it.
            seq = await self._acc(SepAxiOp.READ, ABR_MLKEM_STATUS, 4)
            self.logger.info(
                "INFO-ISO-RESP: dom=abr reg=MLKEM_STATUS resp=%s rdata=0x%08x",
                RESP_NAME[seq.resp_code],
                int(seq.rdata) & 0xFFFF_FFFF,
            )
        # A sibling outside the victims, and every never-isolated port of the pass.
        sib = next(s for s in DOMS if s not in pd.victims and s != "trng")
        ok, desc = await self._expect(PROBE[sib], self.armed[PROBE[sib].name])
        self._ctl("CTRL-ISO-SIBLING", ok, f"pass={pd.name} sibling={sib} {desc}")
        res["sibling_ok"] = ok
        res["never"] = [await self._never_read(port) for port in pd.never]
        res["still_low"] = all(self._ip(IPRST[v]) == 0 for v in pd.victims)
        return res

    def _resp_group(self, view, pd, group, acc, fall, win, first_write, graded) -> dict:
        """PRE, AMBIGUOUS and POST buckets of the host isolate stages of one group.

        ``group`` is (label, stage mask, probe, host transactions of the group);
        the rise, the isolate-complete rise and the stage taps are those of the
        group's stages (reset_controller.adoc, Isolation and Reset Sequencing,
        steps 2 and 3).
        """
        # Each stage transaction is PRE (stage handshake before the request rise),
        # POST (a transaction whose own first AR or AW valid at the stage is after
        # the rise) or AMBIGUOUS (first presented at or before the rise, stage
        # handshake at or after it). PRE gets the normal response; POST always gets
        # the isolate answer. AMBIGUOUS gets either the whole isolate answer or the
        # normal response, and the normal response comes at the stage before the
        # isolate-complete rise of the group and before ip_rst_n[D] falls. Per
        # channel, once a transaction gets the isolate answer, every later-presented
        # one does too. Only the group's host transactions reach its stages before
        # the isolated window; the k-th stage read (write) is the k-th host read
        # (write) in s_axi AR (AW) handshake order. The normal response is OKAY, and
        # for a read the group's probe holds its armed value under the probe mask:
        # the pass arms it, and every host write of the group writes that value.
        label, mask, probe, host_evs = group
        d, name = pd.victims[0], pd.name
        stage = "" if label is None else f" stage={label}"
        reqrise = view.req_rise(mask)
        st = self.isolog.since(view.m["iso_req"].clk, mask, self.iso_off)
        slverr = RESP_NAME[RESP_SLVERR]
        okay = RESP_NAME[RESP_OKAY]
        rd_exp = self.armed[probe.name] & probe.mask
        mark = view.m["iso_req"].clk
        host_rd = sorted(
            ((acc[tid], ev) for op, tid, ev in host_evs if op == "rd" and tid in acc),
            key=lambda x: x[0],
        )
        host_wr = sorted((acc[tid], tid) for op, tid, _ in host_evs if op == "wr" and tid in acc)
        rdata = [int.from_bytes(bytes(ev.data)[:4], "little") for _, ev in host_rd]
        aw_first = self.isolog.aw_first(mark, self.iso_off)
        wr_first = [aw_first.get(tid) for _, tid in host_wr]
        valid = {ch: self.isolog.valid_clks(ch, mark, mask, self.iso_off) for ch in ("ar", "aw")}
        host_ack = view.ack_rise(mask, first_write - 1)
        n_rd = sum(1 for op, *_ in host_evs if op == "rd")
        n_wr = len(host_evs) - n_rd
        stg_r = [c for c in st["ar"] if c < win["start_cyc"]]
        stg_w = [c for c in st["aw"] if c < win["start_cyc"]]
        mapped = (
            len(stg_r) == len(host_rd) == n_rd
            and len(stg_w) == len(host_wr) == n_wr
            and None not in wr_first
        )

        # Valid can stay high across back-to-back transactions: one is first
        # presented after the previous stage handshake on its channel.
        def first_valid(hs: list[int], ch: str) -> list[int]:
            out, prev = [], mark
            for c in hs:
                f = c
                while f - 1 > prev and f - 1 in valid[ch]:
                    f -= 1
                out.append(f)
                prev = c
            return out

        # (first presented, stage handshake, stage response clock, cell text,
        #  isolate answer, normal response) per stage transaction.
        txns = []
        stage_only_post = 0
        r_clk, r_code = stage_responses(st, "ar", len(stg_r))
        b_clk, b_code = stage_responses(st, "aw", len(stg_w))
        for k, (c, f) in enumerate(zip(stg_r, first_valid(stg_r, "ar"))):
            code, rsp = r_code[k], r_clk[k]
            data = rdata[k] if k < len(rdata) else None
            txt = f"rd:valid={f}:hs={c}:resp_cycle={rsp}:{code}:" + (
                "none" if data is None else f"0x{data:08x}"
            )
            iso = code == slverr and data == ISO_DATA
            normal = code == okay and data is not None and (data & probe.mask) == rd_exp
            txns.append((f, c, rsp, txt, iso, normal))
        for k, (c, f) in enumerate(zip(stg_w, first_valid(stg_w, "aw"))):
            sf = wr_first[k] if k < len(wr_first) else None
            code, rsp = b_code[k], b_clk[k]
            txt = f"wr:valid={f}:saxi_valid={sf}:hs={c}:resp_cycle={rsp}:{code}"
            stage_only_post += sf is not None and sf <= reqrise < f
            txns.append((f, c, rsp, txt, code == slverr, code == okay))
        txns.sort(key=lambda t: t[1])
        pre, amb, post, bad = [], [], [], []
        for f, c, rsp, txt, iso, normal in txns:
            if txt.startswith("wr:") and normal and f <= reqrise:
                self.wr_okay.add(d)
            if c < reqrise:
                pre.append(txt)
                ok = normal or not graded
            elif f > reqrise:
                post.append(txt)
                ok = iso
            else:
                amb.append(txt)
                drained = (
                    rsp is not None and host_ack is not None and rsp < host_ack and rsp < fall[d]
                )
                ok = not graded or iso or (normal and drained)
            if not ok:
                bad.append(txt)
        # Order of first presentation at the stage.
        for ch in ("rd:", "wr:"):
            seq = sorted((t for t in txns if t[3].startswith(ch)), key=lambda t: (t[0], t[1]))
            first_iso = None
            for _, _, _, txt, iso, _ in seq:
                if first_iso is None:
                    first_iso = txt if iso else None
                elif not iso:
                    bad.append(f"order:{txt}:after:{first_iso}")
        cells = (
            [f"pre:{t}" for t in pre]
            + [f"ambiguous:{t}" for t in amb]
            + [f"post:{t}" for t in post]
        )
        self.logger.info(
            "INFO-ISO-DRAIN-WINDOW: dom=%s pass=%s%s iso_req_cycle=%s host_ack_rise_cycle=%s "
            "rst_assert_cycle=%s count=%d cells=[%s]",
            d,
            name,
            stage,
            reqrise,
            host_ack,
            fall[d],
            len(amb),
            ",".join(amb),
        )
        vals = (
            f"dom={d} pass={name}{stage} iso_req_cycle={reqrise} host_ack_rise_cycle={host_ack} "
            f"rst_assert_cycle={fall[d]} window_start_cycle={win['start_cyc']} "
            f"host_rd={n_rd} host_wr={n_wr} stage_rd={len(stg_r)} stage_wr={len(stg_w)} "
            f"mapped={int(mapped)} pre_count={len(pre)} ambiguous_count={len(amb)} "
            f"post_count={len(post)} wr_post_saxi_before_rise={stage_only_post} cells=[{','.join(cells)}] "
            f"mismatched=[{','.join(bad)}] graded_terms={'all' if graded else 'post,order'} "
            f"wr_graded_on=bresp pairing={pairing(st)} "
            f"rd_exp=0x{rd_exp:08x} rd_mask=0x{probe.mask:08x} "
            f"exp=pre:OKAY+rd_exp,"
            f"ambiguous:SLVERR+0x{ISO_DATA:08X}|OKAY+rd_exp_before_ack_and_rst,"
            f"post:SLVERR+0x{ISO_DATA:08X},"
            "order:isolate_answer_on_every_later_txn_per_channel"
        )
        return {"pre": pre, "amb": amb, "post": post, "bad": bad, "mapped": mapped, "vals": vals}

    async def _never_read(self, port: str) -> tuple[str, int, int, int]:
        addr, exp_resp = NEVER[port]
        mon = self.env.axi_monitor
        if exp_resp == RESP_DECERR:
            mon.arm_expected_decerr(1)
        seq = await self._acc(SepAxiOp.READ, addr, 4)
        if exp_resp == RESP_DECERR and seq.resp_code != RESP_DECERR:
            mon.release_expected_decerr(1)
        return (port, seq.resp_code, int(seq.rdata) & 0xFFFF_FFFF, exp_resp)

    async def _grade_pass(
        self, pd, view: PassView, host_evs, fall, rel_marks, win, baseline, other_at_rise=None
    ) -> None:
        d = pd.victims[0]
        name = pd.name
        sw_aw = view.beats("aw", (SW_ID,))
        first_write = sw_aw[0][0]
        # CHK-ISO-PATHS: requests that rise over the pass, from the baseline.
        rose = view.req_rose() & ~baseline
        want = 0
        for v in pd.victims:
            want |= TABLE[v]
        want &= ~baseline
        self._chk(
            "CHK-ISO-PATHS",
            rose == want,
            f"dom={'+'.join(pd.victims)} isolated={self._names(rose)} expected={self._names(want)} "
            f"others_low={int(rose & ~want == 0)} baseline=0x{baseline:04x}",
        )
        # CHK-ISO-DRAIN / INFO-ISO-DRAIN, from the isolate-stage taps; the s_axi view is logged only.
        reqrise = view.req_rise(DRAIN_MASK[d])
        acc: dict[int, int] = {}
        for c, i, _ in view.beats("ar", TXN_IDS) + view.beats("aw", TXN_IDS):
            acc.setdefault(i, c)
        done: dict[int, tuple[int, int]] = {}
        for c, i, r in view.beats("r", TXN_IDS) + view.beats("b", TXN_IDS):
            done.setdefault(i, (c, r))
        graded = d in PLACED
        for op, tid, _ in host_evs:
            c, r = done.get(tid, (None, None))
            self.logger.info(
                "INFO-HOST-TXN: pass=%s op=%s id=%d accept_cycle=%s resp_cycle=%s resp=%s",
                name,
                op,
                tid,
                acc.get(tid),
                c,
                RESP_NAME.get(r, r),
            )
        # s_axi view of the same transactions, for information only.
        self.logger.info(
            "INFO-ISO-DRAIN-SAXI: dom=%s pass=%s accepted=%d resp_cycles=%s iso_req_cycle=%s "
            "rst_assert_cycle=%s",
            d,
            name,
            len(acc),
            ",".join(f"{i}:{done[i][0]}" for i in sorted(done)),
            reqrise,
            fall[d],
        )
        # CHK-ISO-DRAIN at the isolate stages of D (slave side): every transaction a
        # stage accepted before the isolate request rose has its response there
        # before ip_rst_n[D] falls. stage_responses closes each accepted
        # transaction with its own response.
        st = self.isolog.since(view.m["iso_req"].clk, DRAIN_MASK[d], self.iso_off)
        acc_r = [c for c in st["ar"] if c < reqrise]
        acc_w = [c for c in st["aw"] if c < reqrise]
        pair_r = [p for p in zip(*stage_responses(st, "ar", len(acc_r))) if p[0] is not None]
        pair_w = [p for p in zip(*stage_responses(st, "aw", len(acc_w))) if p[0] is not None]
        rsp_r, rsp_w = [c for c, _ in pair_r], [c for c, _ in pair_w]
        open_r = sum(1 for c in rsp_r if c >= reqrise) + len(acc_r) - len(rsp_r)
        open_w = sum(1 for c in rsp_w if c >= reqrise) + len(acc_w) - len(rsp_w)
        late = [c for c in rsp_r + rsp_w if c >= fall[d]]
        missing = len(acc_r) - len(rsp_r) + len(acc_w) - len(rsp_w)
        accepted = len(acc_r) + len(acc_w)
        completed = accepted - missing - len(late)
        inflight = open_r + open_w
        vals = (
            f"dom={d} pass={name} accepted={accepted} completed={completed} "
            f"inflight_at_iso_req={inflight} iso_req_cycle={reqrise} rst_assert_cycle={fall[d]} "
            f"stage_accept_cycles=r:{acc_r},w:{acc_w} stage_resp_cycles=r:{rsp_r},w:{rsp_w} "
            f"stage_resp_codes=r:{[r for _, r in pair_r]},w:{[r for _, r in pair_w]} "
            f"pairing={pairing(st)}"
        )
        if graded:
            if inflight == 0:
                self.logger.error(
                    "CHK-ISO-DRAIN FAIL (precondition, no transaction in flight): %s", vals
                )
                raise AssertionError(f"CHK-ISO-DRAIN precondition: {vals}")
            self._chk("CHK-ISO-DRAIN", completed == accepted, vals)
        else:
            self.logger.info("INFO-ISO-DRAIN: %s", vals)
        # CHK-ISO-DRAIN-RESP / INFO-ISO-DRAIN-RESP, per host stage group of D. TRNG
        # grades the EDN stage (the pass traffic, PRE on every seed) and the ESRC
        # stage (the read and write issued after the rise, POST on every seed).
        if d == "trng":
            post_ids = (POST_RD_ID, POST_WR_ID)
            groups = [
                ("edn", EDN_MASK, HOST_PROBE[d], [t for t in host_evs if t[1] not in post_ids]),
                ("esrc", ESRC_MASK, POST_PROBE[d], [t for t in host_evs if t[1] in post_ids]),
            ]
        else:
            groups = [(None, HOST_MASK[d], HOST_PROBE[d], host_evs)]
        res = [self._resp_group(view, pd, g, acc, fall, win, first_write, graded) for g in groups]
        mapped = all(r["mapped"] for r in res)
        bad = [b for r in res for b in r["bad"]]
        post = [t for r in res for t in r["post"]]
        vals = "; ".join(r["vals"] for r in res)
        if graded:
            self._chk(
                "CHK-ISO-DRAIN-RESP",
                mapped and len(res[0]["pre"]) >= 1 and len(res[-1]["post"]) >= 1 and not bad,
                vals,
            )
        else:
            self.logger.info("INFO-ISO-DRAIN-RESP: %s", vals)
            # CHK-ISO-DRAIN-POST: the POST and order terms, which hold on every
            # host path, on the domains whose PRE and AMBIGUOUS terms are logged.
            # A POST write is graded on its B code alone, so it counts only once a
            # write to the probe of D has answered OKAY before a rise in this leaf.
            counted = [t for t in post if t.startswith("rd:") or d in self.wr_okay]
            vals += f" wr_okay_seen={int(d in self.wr_okay)} post_counted={len(counted)}"
            if counted:
                self._chk("CHK-ISO-DRAIN-POST", mapped and not bad, vals)
                self.post_reach[d] += 1
            elif bad:
                self._chk("CHK-ISO-DRAIN-POST", False, vals)
            else:
                self.logger.info("INFO-ISO-DRAIN-POST: not reached: %s", vals)
        # CHK-ISO-ORDER / CTRL-ISO-ORDER (single-victim passes).
        ack_hi = {v: view.ack_rise(TABLE[v] & ~baseline, first_write - 1) for v in pd.victims}
        host_hi = {v: view.ack_rise(DRAIN_MASK[v], first_write - 1) for v in pd.victims}
        # CHK-ISO-ACK-AFTER-DRAIN / INFO-ISO-ACK-AFTER-DRAIN: the host isolate stage
        # of D reports isolated only after the last response of the transactions it
        # accepted before the request rose (reset_controller.adoc, Isolation and
        # Reset Sequencing, step 3). Both clocks are tap clocks; a handshake at tap
        # clock k completes at the edge that ends k, so the rise must be later.
        last_rsp = max(rsp_r + rsp_w) if rsp_r or rsp_w else None
        h = host_hi[d]
        vals = (
            f"dom={d} pass={name} host_ack_rise_cycle={h} last_stage_resp_cycle={last_rsp} "
            f"accepted={accepted} responses={len(rsp_r) + len(rsp_w)} "
            f"ack-last={(h - last_rsp) if h is not None and last_rsp is not None else 'na'}"
        )
        if graded:
            self._chk(
                "CHK-ISO-ACK-AFTER-DRAIN",
                h is not None
                and last_rsp is not None
                and len(rsp_r) + len(rsp_w) == accepted
                and h > last_rsp,
                vals,
            )
        else:
            self.logger.info("INFO-ISO-ACK-AFTER-DRAIN: %s", vals)
        if len(pd.victims) == 1:
            a, r = ack_hi[d], fall[d]
            ok = a is not None and r is not None and r >= a
            vals = f"dom={d} ack_cycle={a} rst_assert_cycle={r} r-a={(r - a) if ok else 'na'}"
            if d in ("otbn", "aes"):
                self._chk("CHK-ISO-ORDER", ok, vals)
            else:
                self._ctl("CTRL-ISO-ORDER", ok, vals)
        # Release timing of every victim.
        rel = {}
        aw_all = view.beats("aw", (SW_ID,))
        for v, aw_idx in rel_marks:
            aw_c = aw_all[aw_idx][0] if aw_idx < len(aw_all) else None
            rise = view.ip_rise_after(IPRST[v], fall[v])
            falls = view.ack_falls(TABLE[v] & ~baseline, first_write - 1)
            rel[v] = (aw_c, rise, falls)
        self._dbg_phase(
            pd.name,
            view,
            {
                v: (sw_aw[i][0] if i < len(sw_aw) else None, win["start_cyc"], rel[v][0])
                for i, v in enumerate(pd.victims)
            },
            held=("km",) if baseline else (),
        )
        # Post-release probe reads (control: the path answers again).
        post_ok: dict[str, list[tuple[bool, str]]] = {}
        for v in pd.victims:
            for p in PROBES_B[v]:
                post_ok.setdefault(v, []).append(await self._expect(p, p.reset))
        for v in pd.victims:
            self._obs_skew(v, pd.name, rel[v][1], rel[v][2])
        if len(pd.victims) == 1:
            aw_c, rise, falls = rel[d]
            probe_ok = all(ok for ok, _ in post_ok[d])
            first_ok, first_desc = self.rel_first[pd.name][d]
            self._chk(
                "CHK-ISO-REL",
                _released_after(aw_c, rise, falls) and first_ok and probe_ok,
                f"dom={d} release_aw={aw_c} rst_rise={rise} ack_falls={_fall_txt(falls)} "
                f"first_access_ok={int(first_ok)} ({first_desc}) "
                f"probe_default={int(probe_ok)} {'; '.join(desc for _, desc in post_ok[d])}",
            )
        else:
            both_iso = all(
                host_hi[v] is not None and fall[v] is not None and fall[v] >= host_hi[v]
                for v in pd.victims
            )
            both_rel = all(_released_after(*rel[v]) for v in pd.victims)
            probe_ok = all(ok for v in pd.victims for ok, _ in post_ok[v])
            first = self.rel_first[pd.name]
            first_ok = all(first[v][0] for v in pd.victims)
            held_low = self.rel_held_low.get(pd.name)
            held_ok = not pd.rel_held or held_low == 0
            self.logger.info(
                "INFO-ISO-PAIR-ORDER: victims=%s falls=%s rises=%s",
                ",".join(pd.victims),
                ",".join(str(fall[v]) for v in pd.victims),
                ",".join(str(rel[v][1]) for v in pd.victims),
            )
            self._chk(
                "CHK-ISO-PAIR",
                both_iso and both_rel and first_ok and held_ok and probe_ok and win["sibling_ok"],
                f"victims={','.join(pd.victims)} both_isolated={int(both_iso)} "
                f"both_released={int(both_rel)} other_tap_at_first_rise={other_at_rise} "
                f"write_order={pd.order} "
                + (
                    f"release=held second_low_at_first_rise={held_low} "
                    if pd.rel_held
                    else f"gap={pd.gap} "
                )
                + " ".join(
                    f"{v}:host_iso={host_hi[v]},fall={fall[v]},rel_aw={rel[v][0]},"
                    f"rise={rel[v][1]},ack_falls={_fall_txt(rel[v][2])}"
                    for v in pd.victims
                )
                + f" first_access_ok={int(first_ok)} ("
                + "; ".join(first[v][1] for v in pd.victims)
                + f") probes_default={int(probe_ok)} "
                f"sibling_retained={int(win['sibling_ok'])}",
            )
        # CHK-ISO-RESP / INFO-ISO-RESP.
        # Every 32-bit lane every isolated read covers carries 0x1501A7ED (the bytes
        # of the lane a 1- or 2-byte read covers carry the matching bytes).
        lanes = win["lanes"]
        bad = [ln for ln in lanes if not ln[4]]
        hi_cov = high_lane_ports(pd.reads) if d in ("trng", "abr") else {}
        hi_ok = all(hi_cov.values()) if hi_cov else True
        rd4_ok = bool(win["rd4"]) and not bad and hi_ok
        graded = d in ("otbn", "aes", "kmac", "abr")
        written_absent = all(ok for ok, _ in post_ok[d])
        if not graded:
            self.logger.info(
                "INFO-ISO-RESP: dom=%s reads=%d writes=%d slverr=%d",
                d,
                win["n"] - win["writes"],
                win["writes"],
                win["slverr"],
            )
        # The window writes of D cover the four sizes and every probe of D.
        wr = win["wr"]
        wr_sizes = sorted({s for s, *_ in wr})
        wr_probes = sum(any(a <= p.addr < a + s for s, a, *_ in wr) for p in PROBES_B[d])
        wr_reach = wr_sizes == list(SIZES) and wr_probes == len(PROBES_B[d])
        reach_txt = (
            f"wr_sizes={'/'.join(map(str, wr_sizes))} wr_probes={wr_probes}/{len(PROBES_B[d])}"
        )
        ok = rd4_ok and written_absent and win["still_low"]
        if graded:
            ok = ok and win["slverr"] == win["n"] and wr_reach
        self._chk_late(
            "CHK-ISO-RESP",
            ok,
            f"dom={d} pass={name} rd4={len(win['rd4'])} rd4_data="
            + ",".join(f"0x{data:08x}/{RESP_NAME[r]}@0x{a:08x}" for a, data, r in win["rd4"])
            + f" lanes_ok={len(lanes) - len(bad)}/{len(lanes)}"
            + (
                " bad_lanes="
                + ",".join(f"{sz}B@0x{la:08x}:got=0x{g:x}/exp=0x{e:x}" for sz, la, g, e, _ in bad)
                if bad
                else ""
            )
            + (
                " high_lane_reads=" + ",".join(f"{k}:{int(v)}" for k, v in hi_cov.items())
                if hi_cov
                else ""
            )
            + f" graded_slverr={win['slverr'] if graded else 0}"
            f"{('/' + str(win['n'])) if graded else ''} "
            f"{reach_txt} other_size_data=[{';'.join(win['other'])}] "
            f"written_absent={int(written_absent)} in_window={int(win['still_low'])}",
        )
        if d in ("hmac", "trng"):
            # Every window write answers SLVERR (reset_controller.adoc, Isolation and
            # Reset Sequencing, step 2).
            n_slverr = sum(1 for *_, r in wr if r == RESP_SLVERR)
            self._chk_late(
                "CHK-ISO-WR-SLVERR",
                wr_reach and n_slverr == len(wr) and win["still_low"],
                f"dom={d} pass={name} writes={len(wr)} slverr={n_slverr}/{len(wr)} {reach_txt} wr="
                + ",".join(f"{s}B@0x{a:08x}=0x{v:x}/{RESP_NAME[r]}" for s, a, v, r in wr)
                + f" in_window={int(win['still_low'])}",
            )
        for port, resp, data, exp_resp in win["never"]:
            isolated_answer = resp == RESP_SLVERR and data == ISO_DATA
            self._chk(
                "CHK-ISO-NEVER",
                resp == exp_resp and not isolated_answer and win["still_low"],
                f"dom={d} port={port} resp={RESP_NAME[resp]} exp={RESP_NAME[exp_resp]} "
                f"rdata=0x{data:08x} not_isolated_answer={int(not isolated_answer)}",
            )
        if len(pd.victims) == 1:
            kept = 0
            others = [s for s in DOMS if s != d]
            for s in others:
                ok, _ = await self._expect(PROBE[s], self.armed[PROBE[s].name])
                kept += int(ok)
            self._ctl(
                "CTRL-INDEP", kept == len(others), f"dom={d} others_retained={kept}/{len(others)}"
            )
        for v in pd.victims:
            for p in PROBES_B[v]:
                await self._arm(p, 3)

    @staticmethod
    def _names(mask: int) -> str:
        return "{" + ",".join(f"x{x}" for x in range(ISO_WIDTH) if (mask >> x) & 1) + "}"

    async def _km_pass(self) -> None:
        dut = cocotb.top
        req0 = self.taps.iso_req_now()
        self._ctl(
            "CTRL-ISO-BASELINE", req0 == 0, f"pass=km iso_req=0x{req0 or 0:04x} baseline=0x0000"
        )
        await RisingEdge(dut.clk_i)
        view = PassView(self.taps, self.chan, self.off)
        ev = self._sw_issue(self.sw & ~KM_BIT)
        await self._resp(ev, "km pass assert write")
        self.sw &= ~KM_BIT
        await self._wait_ip(IPRST["km"], 0, "km pass reset")
        low_by = view.cyc
        fall = view.ip_fall(IPRST["km"])
        while view.cyc < fall + self.plan.km_hold:
            await RisingEdge(dut.clk_i)
        aw_idx = len(view.beats("aw", (SW_ID,)))
        ev = self._sw_issue(self.sw | KM_BIT)
        await self._resp(ev, "km pass release write")
        self.sw |= KM_BIT
        await self._wait_ip(IPRST["km"], 1, "km pass release")
        await self._wait_ack(KM_SET, 0, "km pass isolate-complete release")
        await self._cycles(REL_SETTLE)
        aw = view.beats("aw", (SW_ID,))
        first_write = aw[0][0]
        rose = view.req_rose()
        self._chk(
            "CHK-ISO-PATHS",
            rose == KM_SET,
            f"dom=km isolated={self._names(rose)} expected={self._names(KM_SET)} "
            f"others_low={int(rose & ~KM_SET == 0)} baseline=0x0000",
        )
        a = view.ack_rise(KM_SET, first_write - 1)
        ok = a is not None and fall is not None and fall >= a
        self._chk(
            "CHK-ISO-ORDER",
            ok,
            f"dom=km ack_cycle={a} rst_assert_cycle={fall} r-a={(fall - a) if ok else 'na'}",
        )
        rise = view.ip_rise_after(IPRST["km"], fall)
        falls = view.ack_falls(KM_SET, first_write - 1)
        rel_aw = aw[aw_idx][0] if aw_idx < len(aw) else None
        self._dbg_phase("km", view, {"km": (first_write, low_by, rel_aw)})
        self._obs_skew("km", "km", rise, falls)
        self._chk(
            "CHK-ISO-REL",
            _released_after(rel_aw, rise, falls) and a is not None,
            f"dom=km release_aw={rel_aw} rst_rise={rise} ack_falls={_fall_txt(falls)} "
            f"control_ack_rise_cycle={a} before rst_assert_cycle={fall} release_aw={rel_aw}",
        )

    # ---- leg C --------------------------------------------------------------
    async def _leg_key_beat(self) -> None:
        """Leg C: a key-share write in flight on each destination key path at its reset."""
        from env import sep_km_poke as kp
        from seq_lib.sep_km_poke_seq import SepKmPoke

        await self._gate(False)
        rng = SepSeededRng(self.seed ^ KEY_BEAT_SALT)
        order = list(KEY_WIN)
        rng.shuffle(order)
        self.logger.info(
            "DRAW legC order=%s windows=%s deltas=%s",
            ",".join(order),
            ",".join(f"{d}:0x{a:08x}+{n}w" for d, (a, n) in KEY_WIN.items()),
            ",".join(map(str, KEY_BEAT_DELTAS)),
        )
        await self._wait_ack(KM_SET, 0, "Key Manager key paths before leg C")
        sw = await self._sw_read64()
        need = KM_BIT | sum(1 << IPRST[d] for d in order)
        self._ctl(
            "CTRL-KEY-BEAT-SETUP",
            (sw & SW_FIELDS) == self.sw and (sw & need) == need,
            f"SW_RESET_N fields=0b{sw & SW_FIELDS:07b} tracked=0b{self.sw:07b} "
            f"released_needed=0b{need:07b}",
        )
        poke = SepKmPoke(self)
        waited = await poke.wait_boot()
        self.logger.info("INFO-KEY-BEAT-BOOT: POKE start marker after %d cycles", waited)
        await self._leg_km_unmapped(poke, kp)
        self.isolog.km_on = True
        graded = 0
        for d in order:
            hit = None
            tried = []
            for k, delta in enumerate(KEY_BEAT_DELTAS):
                res = await self._key_beat_attempt(poke, kp, rng, d, k, delta)
                tried.append(res["brief"])
                if res["anchor"]:
                    hit = res
                    break
            if hit is None:
                self._ctl(
                    "CTRL-KEY-BEAT-INFLIGHT",
                    False,
                    f"premise false dest={d} attempts={len(tried)}: no attempt had a key-share "
                    f"write accepted before the isolate request rose and open at the rise; "
                    + "; ".join(tried),
                )
                return
            self._ctl("CTRL-KEY-BEAT-INFLIGHT", True, hit["vals"])
            acc, rsp, fall = hit["acc"], hit["rsp"], hit["fall"]
            before = sum(1 for c in rsp if c < fall)
            # A key-share word is a mapped offset of its window, so each drained write
            # answers OKAY (key_manager.rdl:212-213: SLVERR only for an unmapped
            # offset inside a window).
            okay = sum(1 for c in hit["codes"] if c == "OKAY")
            self._chk(
                "CHK-ISO-KEY-DRAIN",
                len(rsp) == len(acc) and before == len(acc) and okay == len(acc),
                hit["vals"]
                + f" responses_before_rst={before}/{len(acc)} okay={okay}/{len(acc)} "
                + hit["logged"],
            )
            graded += 1
        self.logger.info("INFO-KEY-BEAT-COUNT: destinations=%d graded=%d", len(order), graded)

    async def _leg_km_unmapped(self, poke, kp) -> None:
        """Leg C: Key Manager CPU loads and stores at addresses no KM map row holds."""
        addrs = (KM_UNMAPPED_ADDR, KM_UNMAPPED_ALIAS)
        rows = _KM_MAP.VIEWS["km-cpu"]["rows"]

        def holders(a: int) -> list[str]:
            return [r["label"] for r in rows if r["base"] <= a <= r["end"]]

        wdata = SepSeededRng(self.seed ^ KM_UNMAPPED_SALT).getrandbits(32)
        ver_addr = int(_KM_REG.KMCSR_VERSION_REG_ADDR)
        ver_want = int(_KM_REG.KM_CSR_VERSION_REG_REG_DEFAULT)
        # The register the low 17 bits of each address select in the KM CPU map.
        low = {a: holders(a & 0x1_FFFF) for a in addrs}
        self.logger.info(
            "DRAW legC unmapped addrs=%s wdata=0x%08x version_addr=0x%08x low_bits_hit=%s",
            ",".join(f"0x{a:08x}" for a in addrs),
            wdata,
            ver_addr,
            ",".join(f"0x{a & 0x1_FFFF:05x}:{low[a] or 'none'}" for a in addrs),
        )
        ops = [op for a in addrs for op in (kp.rd(a), kp.wr(a, wdata))] + [kp.rd(ver_addr)]
        res = await poke.run(ops, timeout_cycles=KEY_BEAT_LIST_BOUND)
        names = [f"{n}@0x{a:08x}" for a in addrs for n in ("ld", "st")] + ["version"]
        flags = [r.flags[0] if r.flags_known else None for r in res]
        vals = " ".join(
            f"{n}:pre_slv={f.pre_slv},pre_dec={f.pre_dec},slv={f.slv},dec={f.dec}"
            if f is not None
            else f"{n}:flags_unknown"
            for n, f in zip(names, flags)
        )
        owner = {a: holders(a) for a in addrs}
        self._ctl(
            "CTRL-KM-UNMAPPED-REACH",
            len(res) == len(names)
            and not any(owner.values())
            and low[KM_UNMAPPED_ALIAS] == holders(ver_addr) != []
            and all(f is not None and f.clean for f in flags),
            " ".join(f"addr=0x{a:08x} map_rows_holding={owner[a] or 'none'}" for a in addrs)
            + f" alias_low_bits=0x{KM_UNMAPPED_ALIAS & 0x1_FFFF:05x}:{low[KM_UNMAPPED_ALIAS]}"
            f" (KMCSR VERSION 0x{ver_addr:05x}) results={len(res)} {vals}",
        )
        *acc, ver = flags
        self._chk(
            "CHK-KM-UNMAPPED-DECERR",
            all(f.dec == 1 and f.slv == 0 for f in acc),
            f"addrs={','.join(f'0x{a:08x}' for a in addrs)} wdata=0x{wdata:08x} {vals}; "
            "expected dec=1 slv=0 on every ld and st",
        )
        for k, a in enumerate(addrs):
            self.logger.info(
                "INFO-KM-UNMAPPED-RDATA: load of 0x%08x returned 0x%08x", a, res[2 * k].value
            )
        self._chk(
            "CHK-KM-UNMAPPED-RECOVER",
            res[-1].value == ver_want and ver.dec == 0 and ver.slv == 0,
            f"version 0x{ver_addr:08x}=0x{res[-1].value:08x} expected 0x{ver_want:08x} "
            f"slv={ver.slv} dec={ver.dec} expected 0 and 0",
        )

    async def _key_beat_attempt(self, poke, kp, rng, d: str, k: int, delta: int) -> dict:
        """One leg C attempt on destination ``d``: burst, mid-burst reset, release, record."""
        dut = cocotb.top
        x = X[KEYP[d][0]]
        port = x - X["km_otbn"]
        bit = 1 << x
        bitd = 1 << IPRST[d]
        base, n = KEY_WIN[d]
        words: list[int] = []
        while len(words) < n:
            w = rng.getrandbits(32)
            if w:
                words.append(w)
        j0 = rng.randrange(2, n - 1)
        sync_word = rng.getrandbits(32)
        self.logger.info(
            "DRAW legC dest=%s attempt=%d delta=%d beat_j=%d sync=0x%08x words=%s",
            d,
            k,
            delta,
            j0,
            sync_word,
            ",".join(f"0x{w:08x}" for w in words),
        )
        req0 = self.taps.iso_req_now()
        self._ctl(
            "CTRL-ISO-BASELINE",
            req0 == 0,
            f"pass=key_beat dest={d} attempt={k} iso_req=0x{req0 or 0:04x} baseline=0x0000",
        )
        handle = await poke.post([kp.sync(), kp.wrblk(base, words)])
        await poke.wait(handle, (kp.ST_SYNC,), timeout_cycles=KEY_BEAT_LIST_BOUND)
        await RisingEdge(dut.clk_i)
        view = PassView(self.taps, self.chan, self.off)
        start = view.m["iso_req"].clk
        await poke.mbox.post_raw_words([sync_word])
        # Beat period from the first two accepted key-share writes at the stage.
        aws: list[int] = []
        for _ in range(KEY_BEAT_AW_BOUND):
            await FallingEdge(dut.clk_i)
            aws = self.isolog.since(start, bit, self.iso_off)["aw"]
            if len(aws) >= 2:
                break
        else:
            raise AssertionError(
                f"leg C dest={d} attempt={k}: {len(aws)} AW handshakes at stage x{x} within "
                f"{KEY_BEAT_AW_BOUND} clocks of the sync word"
            )
        period = aws[1] - aws[0]
        now = self.taps.iso_req.clk
        j = issue = issued = None
        for jj in range(j0, n - 1):
            c = aws[0] + (jj - 1) * period + 1 + delta - self.lat_req
            if c >= now:
                j, issue = jj, c
                break
        if issue is not None:
            while self.taps.iso_req.clk < issue:
                await FallingEdge(dut.clk_i)
            issued = self.taps.iso_req.clk
            ev = self._sw_issue(self.sw & ~bitd)
            await self._resp(ev, f"leg C dest={d} attempt={k} assert write")
            self.sw &= ~bitd
            await self._wait_ip(IPRST[d], 0, f"leg C dest={d} attempt={k} reset")
            await self._sw_write_seq(self.sw | bitd)
            await self._wait_ip(IPRST[d], 1, f"leg C dest={d} attempt={k} release")
            await self._wait_ack(TABLE[d], 0, f"leg C dest={d} attempt={k} isolate release")
        await poke.wait(handle, (kp.ST_DONE,), timeout_cycles=KEY_BEAT_LIST_BOUND)
        res = poke.results(handle)
        if res[0].value != sync_word:
            raise AssertionError(
                f"leg C dest={d} attempt={k}: POKE sync slot 0x{res[0].value:08x}, "
                f"posted 0x{sync_word:08x}"
            )
        await self._cycles(4)
        r = view.req_rise(bit) if issued is not None else None
        fall = view.ip_fall(IPRST[d]) if issued is not None else None
        st = self.isolog.since(start, bit, self.iso_off)
        acc = [c for c in st["aw"] if r is not None and c < r]
        rsp = st["b"][: len(acc)]
        open_at = 0
        if r is not None:
            open_at = sum(1 for c in rsp if c >= r) + len(acc) - len(rsp)
        km_wait = r is not None and self.isolog.km_aw_waiting(r, port, self.iso_off)
        ack = view.ack_rise(bit, r - 1) if r is not None else None
        anchor = r is not None and fall is not None and open_at >= 1
        vals = (
            f"dest={d} stage=x{x} attempt={k} delta={delta} beat_j={j} period={period} "
            f"lat_req={self.lat_req} issue_cycle={issued} iso_req_cycle={r} "
            f"rst_assert_cycle={fall} accepted_before_req={len(acc)} open_at_req={open_at} "
            f"stage_aw_cycles={acc} stage_b_cycles={rsp}"
        )
        logged = (
            f"b_codes={st['bresp'][: len(acc)]} iso_ack_rise_cycle={ack} "
            f"rst-ack={(fall - ack) if fall is not None and ack is not None else 'na'}"
        )
        self.logger.info(
            "INFO-KEY-BEAT-ATTEMPT: %s anchor=%d km_aw_valid_not_ready_at_req=%d "
            "stage_aw_at_or_after_req=%d stage_aw_total=%d burst_slv=%d burst_dec=%d %s",
            vals,
            int(anchor),
            int(km_wait),
            sum(1 for c in st["aw"] if r is not None and c >= r),
            len(st["aw"]),
            res[1].slv,
            res[1].dec,
            logged,
        )
        brief = f"a{k}:delta={delta},j={j},req={r},open={open_at},aw={len(st['aw'])}"
        return {
            "anchor": anchor,
            "vals": vals,
            "logged": logged,
            "acc": acc,
            "rsp": rsp,
            "codes": st["bresp"][: len(acc)],
            "fall": fall,
            "brief": brief,
        }
