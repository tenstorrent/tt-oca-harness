# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Intra-block dead-space decode: a wrap past a block's extent must be refused.

Run mode: no_cpu with +skip_fuse_sense, +sep_ext_trng_axil_responder and
+sep_trng_errslv_assert_waive.
RANDCFG: known wrap-offset anchors every seed, plus seed-selected dead offsets
inside each block window; the TRNG passthrough legs draw their addresses, data,
leg order, burst length and split-beat code pairs from the seed.
CTRL-DEADSPACE-RAND (bench control on the seeded probe plan, before bring-up):
every window holds its full quota of random probes, and every window gets at
least one read and one write probe from its anchors, random probes and cell
probes. The PASS line logs the random and anchor probe count and the read and
write count of each window; a short window, or a window without a read or
without a write, fails the leaf (CTRL-MISSING). Directed write anchors at the
first word past the AES and OTBN maps and at the first and last word of the
lifecycle dead span give those windows a write every seed.

A write or read between a block's allocated size and the window end must answer
the response the memory map states for that word, and no live register in that
block may change. Each write probe is issued with all ones and then all zeros,
and each issue is graded on its own, so a refused write that stores shows on a
read-write bit whatever that bit holds. INFO-DEADSPACE-PATTERN logs, per
window, the armed registers and how many of them hold all ones or all zeros on
their read-write bits (not graded). An armed register is a compared register
with a read-write bit, not shadowed (a ``_SHADOWED`` register changes only on
a second write), and not one the block ignores writes to in the state its
snapshot shows. CHK-DEADSPACE-REFUSE grades the response
exactly in every window except TRNG. Up to the end of the block's row the cell
is the block's Past Extent response
(``hw/sys/sep/regs/include/sep_memory_map.rdl``,
``<unit>->ocah_past_extent_resp``); past it, the cell of the Reserved row that
follows (OTBN, ABR, lifecycle). A read must answer the stated code with the
stated word, and a write the stated code. Where a Past Extent note states that
the block answers up to an offset with read data ``0xFFFFFFFF`` and latches a
bus-error flag (DMA, watchdog timer, AES, CSRNG, EDN, SPI controller), a word
in that span is graded against the note's code and word; the latched flag sits
outside every watched window and is not graded here. The values are read from the
generated ``regs/gen/py/sep_memory_map.py`` (built from ``sep.rdl``) through
``env/sep_decode_resp.py``. For ABR
(``adams_bridge.adoc``, "abr-aperture-decode") and the SPI controller
(``hw/sys/sep/doc/peripheral_subsystem.adoc:43-45``) the prose also states the
past-extent response, SLVERR with read data ``0xBADCAB1E``, and the window
build checks that the RDL agrees. Every probe uses the CPU-LSU splice
(``s_axi``).

INFO-DEADSPACE-CODE: the response code and read data of every TRNG-window
probe, with ``chk=CHK-TRNG-UNOWNED``. ``sep.rdl`` gives that window no
past-extent response; CHK-TRNG-UNOWNED grades the code and the read word of
each logged probe. A checker that only inspects the
response would pass the day the RTL starts answering DECERR while still writing
the register, so every probe reads back the window's live registers as well.
The past extent is the part of the aperture that no register backs (Decoded
Extent, generated memory map), so a probe that moves a live register has
aliased onto it.

Every probe in the set is asserted, the wrapping anchors included; the
contract is not carried by a probe that is logged or waived.

CHK-TRNG-UNOWNED covers the TRNG window, which SEP forwards whole to an
adopter endpoint. The reference integration connects no external TRNG, so no
offset owns a register and every access must be refused: never OKAY, never
the value of a neighbouring ESRC register, and no ESRC register moved.
``hw/sys/sep/doc/memory_map.adoc:91-93`` states the code for that case: the
window ends in a DECERR slave, so a single-beat read or write answers DECERR,
refuses the access and never aliases onto a live register. Each TRNG probe is
graded against that code, and each TRNG read against the read word
``0xBADCAB1E``. The TRNG note in ``hw/sys/sep/regs/include/sep_memory_map.rdl``
(``trng->ocah_hole_note``: "With no TRNG fitted, the reference integration
answers DECERR, 0xBADCAB1E / DECERR") states code and word, and the
``OCAH_SEP_DECERR`` define of the same file states the same DECERR response.
The leaf reads code and word from that note through the
generated ``regs/gen/py/sep_memory_map.py`` and checks that the code agrees with
``memory_map.adoc:91-93``.

CTRL-TRNG-ALIAS-ARMED (bench control, after the snapshot): a directed TRNG
write anchor sits at the offset of the ESRC read-write register
``HEALTH_TEST_WINDOW_SIZE``, which an access that drops address bit 12
reaches, and that register is armed in the TRNG window's change compare
(readable, not hardware-updating, with a read-write field) and writable:
the ESRC ``FIPS_LOCK.LOCK`` bit in the snapshot is 0, since a set lock makes
the register ignore software writes. A refused TRNG write that still stores
then moves it. A missing anchor, an unarmed register or a set or unread lock
fails the leaf (CTRL-MISSING).

Row cells (FCOV window). The probe walk and its checks above run with the FCOV
window closed. After they pass, the leaf issues one cell probe per block
window (a read of the first word past the extent, and a write there in the SPI
controller and TRNG windows) twice: first with the window closed, then once
more inside the graded window of this test. Each instance is graded at once
under CHK-DEADSPACE-REFUSE (code and read word the memory map states for that
word) or, in the TRNG window, CHK-TRNG-UNOWNED (the code and word of the
memory-map note), and under CHK-DEADSPACE-NO-ALIAS (no live register moved, no
TRNG-window read returned a live value); the window closes on the first FAIL.
The sampler holds the row cells of each probe in the window and samples them
only on the pass label ``row_pass`` (1), which the leaf writes after the
check of that probe passed; it drops them (2) before each probe and on a FAIL.
CTRL-TRNG-RSP-OFF: the bench TRNG responder is off for these probes.

CHK-DEADSPACE-BEAT and CHK-DEADSPACE-BURST grade bursts in the crypto region
only. ``memory_map.adoc`` ("Single-Beat Register Access") limits register
regions to single beats and lets the later beats of a burst to a register region
answer an error or alias onto other registers, so a burst into any other
register region is outside the specification and is not graded. The crypto
region is the exception: ``crypto.adoc`` ("Single-Beat Access Only") answers
every access whose AxLEN is non-zero with DECERR on every beat, and no beat
reaches an accelerator. For each block window in that region the test issues a
four-beat INCR read burst and a four-beat INCR write burst, across the extent
where the window allows it and at the window base otherwise. In AES and
entropy_src the words of the extent that such a write burst reaches cannot show
a store (read-only, or shadowed and so stored only on a second write), so the
write burst there starts at a read-write register: AES ``IV_0`` (the burst
covers ``IV_0`` to ``IV_3``) and entropy_src ``NOISE_OBS_CTRL`` (the burst
still crosses the extent). AES ignores writes to ``IV_0..3``,
``CTRL_SHADOWED`` and ``CTRL_GCM_SHADOWED`` while ``STATUS.IDLE`` is 0
(aes.hjson), and nothing in this test feeds the unit the entropy it needs to
go idle after reset. When the AES snapshot shows ``STATUS.IDLE`` = 0, those
registers do not count as armed, in CHK-WINDOW-LIVE or for the write burst.
The AES write burst then covers no armed register: it logs
INFO-DEADSPACE-BURST-UNARMED with the ``STATUS`` value and grades its BRESP
only, and its no-store compare is not graded.

CTRL-DEADSPACE-BURST-ARMED (bench control, before each write burst): the write
burst lies in the crypto region inside its window and within one 4 KiB page,
and at least one beat lands on an armed register whose snapshot value a stored
all-ones or all-zeros beat would change (a read-write bit, not
hardware-updating, not shadowed; in the TRNG window the ESRC register at the
same offset). The PASS line names each covered word per window; a window whose
write burst covers none fails the leaf (CTRL-MISSING), except the AES burst
while the AES snapshot shows the unit not idle (INFO-DEADSPACE-BURST-UNARMED).
In AES and entropy_src each covered register is also written with the
complement of the burst word on its read-write bits and read back before each
issue (the read-write bits must hold the written value), and the snapshot
value is written back after the change compare; a read-back that differs fails
the leaf. Each such write burst then logs a PASS line with the register count
and the burst word.

CHK-DEADSPACE-BEAT: the bus monitor's per-beat RRESP vector of every read
burst is DECERR on every beat, inside the extent as well as past it.

CHK-DEADSPACE-BURST: no read-burst beat returns the value of a live register
in the window snapshot, the write burst, issued with all ones and then all
zeros, answers DECERR each time, and no armed register moves. A burst that
times out fails. Each write burst logs its own PASS or FAIL line, and the
count of write bursts graded PASS must equal the count issued, two per
crypto-region window. At least one window must answer a single beat at a burst
address OKAY, which shows the refusal is the burst rule and not a dead address.

Crypto interconnect on m_axi. After the burst checks, with the bench TRNG
responder still off, the CPU-LSU master opens four inbound-filter allow
entries, over the crypto region, the watchdog timer, the secure DMA and the SPI
controller windows, and the SMN-inbound master (``m_axi``) issues the accesses
only it may issue: outstanding accesses with RREADY or BREADY held
(AMBA IHI 0022 A3.2.1), narrow transfers (A3.4.1) and a write whose W leads its
AW (A3.3). Seeded from a salted stream.

CTRL-CI-HELD (stimulus reach): in the CSRNG, EDN and watchdog timer miss pages
(from the end of the Past Extent note span to the window end) and in the TRNG
window, 48
writes and then 48 reads on rotating IDs are issued together while BREADY
or RREADY is held low. The first W is held a drawn number of clocks behind the
first AW, so write addresses reach the fabric before any write data; the lag
from the first AWVALID to the first WVALID on the pins is at least the drawn
one. At least four
requests are accepted, at least one is not (the request channel is
back-pressured), a response waits on the master and none is taken before the
release. In CSRNG and EDN the later requests alternate with writes and reads of
``INTR_ENABLE`` (read-write) on one ID. Each held write carries a drawn value
that differs under the read-write mask from the snapshot and from the write
before it; the snapshot value goes back after the reads.

CHK-CI-HELD: every held access completes after the release. A miss access
answers the code and read word of its memory-map cell (Past Extent of the CSRNG,
EDN or watchdog timer row, ``sep_memory_map.rdl``: SLVERR, ``0xBADCAB1E``); a
TRNG access the
DECERR and ``0xBADCAB1E`` of the TRNG note; an ``INTR_ENABLE`` access OKAY, and
its read the value of the last held write. No other live register of the window
moves, and ``INTR_ENABLE`` holds that last value.

CTRL-CI-WFIRST / CHK-CI-WFIRST: a write of the ESRC register
``HEALTH_TEST_WINDOW_SIZE`` with a drawn window size below the snapshot one
(``FIPS_LOCK.LOCK`` 0, so software writes land) presents WVALID at least the
drawn number of clocks before AWVALID on the pins, answers OKAY, and the register
reads back the drawn value. The snapshot value then goes back.

CHK-CI-NARROW-DEAD: byte (offsets 1 and 3) and halfword (offset 2) reads and
writes past the extent of AES, ABR, CSRNG, EDN, ESRC, the KM mailbox and the
lifecycle block (in CSRNG and EDN, in the miss page) are refused (a code other
than OKAY) and no live register moves. One more byte write per window goes to
offset 0 of a dead word whose low offset bits are those of an armed register
(AES ``CTRL_AUX_REGWEN``, ABR ``ERROR_INTR_EN_R``, ``INTR_ENABLE`` of CSRNG, EDN
and ESRC, KM mailbox ``SEP_IRQ_ENABLE``, lifecycle ``DEMOTE_1``) and carries the
held byte inverted, so a refused write that still stores its strobed lane shows.
Where the memory map gives the word SLVERR, the access answers SLVERR: a
register block alone in its page answers SLVERR to every address past its last
register, by itself when it is generated and through its wrapper when it is
vendored (``doc/trm/src/memory_map.adoc:101-105``).
CHK-CI-NARROW-TRNG: the same shapes in the TRNG window answer DECERR
(``memory_map.adoc:91-93``: single-beat reads and writes with no TRNG fitted).
The map cells state the answer to a 32-bit access only
(``doc/trm/src/memory_map.adoc:72-73``), so INFO-CI-NARROW-DEAD logs the code of
a narrow access to a DECERR word and the read lanes.
CHK-CI-NARROW-DEAD-DATA: a narrow read past the ABR extent that answers SLVERR,
or in the CSRNG or EDN miss page (offset 0x80 to the page end), returns the
addressed bytes of 0xBADCAB1E. The ABR wrapper
"answers every access past it with SLVERR and read data 0xBADCAB1E itself,
whatever its size or strobes" (``hw/sys/sep/doc/adams_bridge.adoc:87-88``). The
crypto interconnect passes CSRNG and EDN their 0x80 decoded bytes "and answers
the rest of the page with SLVERR and read data 0xBADCAB1E"
(``hw/sys/sep/doc/trng.adoc:246-248``), so these reads do not reach the DRBG lane
adapter, whose rejected read returns zero
(``hw/ip/drbg/doc/architecture.adoc:87``). All three CSRNG and all three EDN
reads are graded on every seed. The drawn ABR words can all lie in the Reserved
row above the ABR page; then the leaf logs graded=0 for ABR and no ABR PASS. In
the TRNG window CHK-CI-NARROW-TRNG grades the code, and
INFO-CI-NARROW-TRNG logs the read lanes, which no text states for a narrow
access.
CTRL-CI-NARROW-ISSUE: each of these requests, and each read of CHK-CI-NARROW-LIVE,
shows its byte address, its AxSIZE and AxLEN 0 on the AW or AR handshake of the
m_axi pins, and the inverted byte changes a read-write bit of the armed register
if it stores.

CHK-CI-NARROW-LIVE: byte (offsets 1 and 3) and halfword (offset 2) reads of a live
register of OTBN, AES, HMAC, KMAC and ABR answer OKAY ("A narrow read inside a
register returns OKAY", ``sep_cpu_ctrl.rdl:413-415``; ABR:
``adams_bridge.adoc:78-79``, ``:112-113``), and the ABR read returns the addressed
bytes of the register. INFO-CI-NARROW-LIVE logs the code and data of every such
read, and of the reads of CSRNG, EDN (graded by CHK-REFUSE-DUT-READ of
``sep_drbg_axil_adapter_refusal_test``), ESRC, the KM mailbox, lifecycle and the
HMAC message FIFO window.
CHK-CI-COMPLETE: every one of them completes.

CTRL-CI-WSTRB / CHK-CI-WSTRB-FULL / CHK-CI-WSTRB: both ports sit behind the DRBG
lane adapter, which forwards a write only with WSTRB ``0x0F`` or ``0xF0`` and
answers any other access with SLVERR and no downstream request
(``hw/ip/drbg/doc/architecture.adoc:74-87``). Before each write every
read-write bit of the CSRNG and EDN ``INTR_ENABLE`` is set from the LSU and read
back (CTRL-CI-WSTRB seen; lane 0 must hold a read-write bit, so a forwarded
write of 0 there is seen). A full-lane write of 0 (AxSIZE 2; ``INTR_ENABLE``
has address bit [2] set, so WSTRB ``0xF0``) answers OKAY and clears every
read-write bit (CHK-CI-WSTRB-FULL), so the port is shown to forward a write. A
byte write of 0 to each of lanes 0, 1, 2 and 3 and a halfword write of 0 to
lanes 2-3 each answer SLVERR and leave every read-write bit set, and the adapter's
AXI-Lite-32 request (``drbg_csrng_fwd_o``, ``drbg_edn_fwd_o``) stays low and known on
every cycle of the access (CHK-CI-WSTRB). The code and the read-back alone show a
forwarded write on lane 0 only: the register block itself refuses a write that misses
byte 0 (``sep_cpu_ctrl.rdl:411-414``). CTRL-CI-WSTRB also requires, for each write, its
address and AxSIZE at the m_axi AW handshake, its lane strobe at the m_axi W
handshake, and the AW and W handshakes at the adapter input
(``drbg_csrng_axil_chan_o``, ``drbg_edn_axil_chan_o``); after CHK-CI-WSTRB-FULL, the
full-lane write must have raised the forward probe.
INFO-CI-WSTRB logs the strobed lanes. The register then gets its snapshot value
back.

CHK-CI-ID: CPU-LSU accesses with the LSU's own attributes on every AxID 0 to 7
in a seeded order (the LSU master carries 3-bit IDs,
``hw/sys/sep/doc/cpu.adoc``), each a write and a read of a Reserved-row word
after OTBN (the crypto decode-error slave), of a word of the lifecycle dead
span, of a past-extent word of the lifecycle row whose low offset bits are those
of ``DEMOTE_1`` and of the KM mailbox ``SEP_IRQ_ENABLE`` (sw=rw, a drawn value).
The writes to the dead words carry all ones, since the lifecycle read-write bits
are write-1-to-set. Every response carries the issued ID (IHI 0022 A5.2), the
Reserved-row and lifecycle accesses answer the code and read word of their
memory-map cell, the KM write answers OKAY and the read returns the written
value under the field mask, and no lifecycle register moves. ``SEP_IRQ_ENABLE``
then gets its snapshot value back.

CHK-CI-ATTR: m_axi accesses in three steps of AxLOCK, AxCACHE, AxQOS, AxREGION
and AxPROT[2,0]: a drawn value, its inverse, then 0 (AxPROT[1] stays 1, which
inbound-filter entry 0 matches; AxCACHE is 0b111x and then 0b000x, legal per IHI
0022 A4.4). Each step writes a drawn value to the read-write ``INTR_ENABLE`` of
OTBN, HMAC, KMAC and ESRC and to the KM mailbox ``SEP_IRQ_ENABLE``, writes AES
``CTRL_AUX_SHADOWED`` twice with the same word (``KEY_TOUCH_FORCES_RESEED``
inverted; the register is shadowed and takes an equal pair, aes.hjson), writes 0
to the TRNG window base, and reads OTBN, HMAC and KM back and the TRNG base.
Every host target is an AXI4-Lite endpoint
(``hw/sys/sep/doc/crypto.adoc:86-90``,
``hw/ip/key_manager/doc/architecture.adoc:258``) and AXI4-Lite has no exclusive
access, so a register access answers OKAY, never EXOKAY, and each register write
lands, the AES pair as one (read back, OKAY, under the field mask); a TRNG
access answers DECERR and the read word ``0xBADCAB1E``. The registers then get
their snapshot values back.
CTRL-CI-ATTR-ISSUE: each of these requests shows its byte address, its AxSIZE,
AxLEN 0 and its step's AxLOCK, AxCACHE, AxQOS, AxREGION and AxPROT on the AW or AR
handshake of the m_axi pins.

CHK-CI-WIDE-NONMOD: a 64-bit single beat (AxSIZE 3, AxLEN 0) with AxCACHE 0,
which is not modifiable, reaches each 32-bit register block behind a 64-to-32
narrowing as two 32-bit accesses, one per register, and answers OKAY
(``hw/sys/sep/doc/crypto.adoc:88-91``, ``watchdog.adoc:19`` and
``dma.adoc:60-61``: each single-beat access is marked modifiable, so a 64-bit
access to a register pair is two 32-bit accesses; ``spi.adoc:54``: an 8-byte
access is split into two 4-byte accesses; ``adams_bridge.adoc:68-69`` and
``hw/ip/efuse/doc/architecture.adoc:32``: a 64-bit access is two 32-bit
accesses, low word first).
One read-write register pair per narrowing that m_axi reaches: KMAC
``PREFIX_1``/``PREFIX_2`` (crypto interconnect), ``EFUSE_PROGRAM_REQ_TIMEOUT``/
``EFUSE_PROGRAM_ADDR`` (eFuse wrapper), the Adams Bridge global and error
interrupt enables (ABR wrapper), ``WDOG_BARK_THOLD``/``WDOG_BITE_THOLD``
(watchdog), ``SRC_ADDR_LO``/``SRC_ADDR_HI`` (secure DMA) and ``CONFIGOPTS``/
``CSID`` (SPI host). Per pair, a write of two drawn words answers OKAY and the
CPU-LSU master then reads each word back in its own register under the
read-write mask; after the LSU writes two other drawn words, a read answers OKAY
with them in their halves; the load and the read run twice. Each drawn word
differs, under the read-write mask, from the value its register held and from the
other word of the pair, so each half is nonzero in at least one of the two reads,
and a dropped half (read as 0), a stale half or a swapped half fails. The pair is
restored.
CTRL-CI-WIDE-ISSUE: each of these requests shows its byte address, AxSIZE 3, AxLEN 0,
AxCACHE 0 and AxPROT 0b010 on the AW or AR handshake of the m_axi pins. CTRL-CI-WIDE-LSU:
every LSU read of the leg answers OKAY, the LSU loads read back, and each pair
admits two distinguishable drawn words; a miss fails the leaf (CTRL-MISSING).

TRNG window passthrough. Every check above runs with the reference DECERR slave
on the TRNG AXI-Lite port. After them the bench TRNG responder answers that port
(the SEP input ``ext_trng_axil_resp_i``, docs/SEP_TB_ARCH.adoc): the leaf sets
the code of each port B and R handshake before an access and raises
``ext_trng_axil_rsp_en_i`` once with the port idle; the responder then stays on
to the end of the leaf. ``doc/integrator/src/smu-sep.adoc`` (TRNG path) states
the reply contract and ``hw/sys/sep/doc/crypto.adoc`` ("Single-Beat Access
Only") the burst contract. The PR-TRNG and PR-TRNG-RSP taps show the port.

CTRL-TRNG-RSP-DRIVE (bench control): the responder is on with both handshake
counts at 0, and each reply beat on the port carries the code (and, for R, the
data) that the leaf set for that handshake. Every reply check below compares
the initiator code with the code seen at the port.

CHK-TRNG-REPLY: a single-beat (AxSIZE 2) read and a single-beat write, each
answered OKAY, SLVERR and DECERR at the port, reach the port as exactly one
AXI-Lite access with exactly one reply beat, and the initiator receives the
port code. SEP does not decode offsets inside the window
(``doc/integrator/src/smu-sep.adoc:219-221``), so the address of that port
access carries the issued window offset in its low 12 bits (the 4 KiB
aperture). Besides the drawn offsets, every run issues a read and a write at
the first word (offset 0x000), the last word (0xFFC) and one drawn interior
word, each code once per direction.

INFO-TRNG-PORT-ADDR (logged only): the port address bits above the window
offset of each single-beat access. The specification states forwarding, not
those bits.

CHK-TRNG-SPLIT-WR: a 64-bit single-beat write reaches the port as two AXI-Lite
writes. With the first answered SLVERR and the last OKAY, the initiator
receives SLVERR.

CHK-TRNG-BURST: a read burst and a write burst (AxLEN above 0) with the port set
to answer OKAY answer DECERR on every R beat and on the B, and no handshake of
any channel occurs on the port from the burst issue until the initiator issues
its next TRNG access, where the port record of the burst closes.

INFO-TRNG-SPLIT-PREC (logged only): the code the initiator receives for a 64-bit
write whose last fragment errs and for a 64-bit read whose two halves answer
different codes. The specification does not state that code.

Read data on the port. After the burst checks, two single-beat reads at drawn
word offsets, each answered OKAY at the port, carry drawn port words: the first
with bit 7 set, the second with bit 7 clear. CTRL-TRNG-RSP-DRIVE and
CHK-TRNG-REPLY grade both reads as above. CTRL-TRNG-RDATA-B7 (bench control):
the port R beat of the first read carries bit 7 at 1 and that of the second at
0; a read with no single port R beat, or another bit pattern, fails the leaf.
INFO-TRNG-RDATA (logged only): the port word and the initiator read data of each
of the two reads. ``doc/integrator/src/smu-sep.adoc`` (External TRNG) states
that SEP forwards every access and returns the response code of an errored
read verbatim, but no text states that the read data of an OKAY read reaches
the initiator unchanged, so the data is not graded.

FCOV window. The passthrough checks above run with the window closed. After
they pass, the leaf issues the read burst, the write burst, the split write and
the first-word, last-word and interior singles once more inside the graded
window of this test, in that order. It grades each single access (the split
write included) as it completes and each burst together with the access that
follows it (whose issue closes the burst port record), and closes the window on
the first FAIL.
The sampler holds the legal ``cp_trng_port_reply`` and ``cp_trng_forward``
sample of each repeated access and samples it only on the pass label
``row_pass`` (4), which the leaf writes after CTRL-TRNG-RSP-DRIVE and the
CHK-TRNG-REPLY, CHK-TRNG-SPLIT-WR or CHK-TRNG-BURST compare of that access
passed: those checks grade the W-beat count, the beats on the other channels,
X on the port reply and the code the responder drove, which the sampler does
not compare. The leaf drops held samples (2) before each access that does not
follow a burst and on a FAIL;
a rise to 4 samples no row cell, so the TRNG accesses fill no ``cp_row_cell``
bin. An illegal reply value samples at once.
"""

from __future__ import annotations

import re

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import RESP_CODE, expected_unbacked, sep_map_row
from env.sep_fabric_common import SEP_SOURCE_ID, lsu_attrs
from env.sep_fabric_tap import start_taps, stop_taps
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_row_pass
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import axi_lane_strobe
from sep_base_test import sep_base_test
from sep_reg_meta import AES, RegBlock, ot_reg_offsets, register_fields, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, take_handshake
from seq_lib.sep_drbg_adapter_port_seq import AW_VALID, W_VALID
from seq_lib.sep_drbg_adapter_refusal_seq import (
    DUT_LANES,
    FWD_WRITE,
    POST_RESP_CYCLES,
    FwdWatch,
    PortWatch,
    _capture_w,
)
from seq_lib.sep_fabric_deadspace_seq import (
    AES_STATUS_ADDR,
    BURST_BEATS,
    BURST_WRITE_START,
    CI_AW_LAG_RANGE,
    CI_HELD_FLOOR,
    CI_HELD_HOLD_RANGE,
    CI_HELD_REQUESTS,
    CI_ID_SPACE,
    CI_W_LEAD_RANGE,
    CRYPTO_HI,
    CRYPTO_LO,
    DEADSPACE_ANCHORS,
    RESP_DECERR,
    RESP_OKAY,
    TRNG_ALIAS_LOCK_OFFSET,
    TRNG_ALIAS_OFFSET,
    TRNG_ALIAS_REG,
    WRITE_PATTERNS,
    CiReq,
    DeadProbe,
    SepCryptoIcBus,
    SepDeadspace,
    SepDeadspaceCfg,
    alias_words,
    byte_store_bits,
    extent_step,
    in_crypto_region,
    lane,
    miss_lo,
    word_rw_mask,
)
from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter, SepInboundFilterCfg

RESP_SLVERR = 2
_RESP_NAME = {
    -1: "TIMEOUT",
    RESP_OKAY: "OKAY",
    1: "EXOKAY",
    RESP_SLVERR: "SLVERR",
    RESP_DECERR: "DECERR",
}

_TRNG_BASE = sym("TRNG_REG_MAP_BASE_ADDR")
# Size of the TRNG aperture (4 KiB, doc/integrator/src/smu-sep.adoc:219); the
# port address carries the window offset in these low bits.
_TRNG_SIZE = sym("TRNG_REG_MAP_SIZE")
_TRNG_OFF_MASK = _TRNG_SIZE - 1
# Response with no TRNG fitted: trng->ocah_hole_note of
# hw/sys/sep/regs/include/sep_memory_map.rdl ("DECERR, 0xBADCAB1E / DECERR"),
# read through the generated sep_memory_map.py.
_TRNG_NOTE_RE = re.compile(
    r"answers (OKAY|SLVERR|DECERR), 0x([0-9A-Fa-f]{8}) / (OKAY|SLVERR|DECERR)\."
)


def _trng_unowned_expect() -> tuple[dict[str, int], int]:
    hole = sep_map_row(_TRNG_BASE).hole
    m = _TRNG_NOTE_RE.search(hole.text if hole is not None else "")
    if m is None:
        raise RuntimeError(
            f"sep_memory_map.py: the TRNG row at 0x{_TRNG_BASE:08x} carries no no-TRNG "
            "response note"
        )
    return {"r": RESP_CODE[m[1]], "w": RESP_CODE[m[3]]}, int(m[2], 16)


# Code per channel and read word of an unowned TRNG-window offset with no
# external TRNG connected. hw/sys/sep/doc/memory_map.adoc:91-93 states the
# DECERR code in prose; the leaf checks that the note agrees.
TRNG_UNOWNED_RESP, TRNG_UNOWNED_RDATA = _trng_unowned_expect()
if TRNG_UNOWNED_RESP != {"r": RESP_DECERR, "w": RESP_DECERR}:
    raise RuntimeError(
        f"sep_memory_map.py TRNG note codes {TRNG_UNOWNED_RESP} disagree with the DECERR "
        "of hw/sys/sep/doc/memory_map.adoc:91-93"
    )
# Windows where the row-cell sampler also takes an LSU write cell (the SPI
# controller past extent and the TRNG window); elsewhere the cell is a read.
_CELL_WRITE_WINDOWS = ("spi_controller", "trng")


def _cell_items(cfg: SepDeadspaceCfg) -> list[DeadProbe]:
    """Cell probes: the first dead word of every window, read, and written in
    the _CELL_WRITE_WINDOWS."""
    items = []
    for win in cfg.windows.values():
        items.append(DeadProbe(win.name, win.dead_lo, "r", True))
        if win.name in _CELL_WRITE_WINDOWS:
            items.append(DeadProbe(win.name, win.dead_lo, "w", True))
    return items


TEST = "sep_fabric_deadspace_decode_test"
# Pass label u_sep_fcov.row_pass: 1 releases the held row cells of a cell probe
# whose check passed, 4 the held TRNG reply sample of a repeated TRNG access
# whose check passed, 2 drops every held sample. Each value is held this many
# clk_i edges.
ROW_PASS_RELEASE = 1
ROW_PASS_DROP = 2
ROW_PASS_RELEASE_TRNG = 4
_LABEL_CLOCKS = 2

# Codes the bench TRNG responder answers in the passthrough legs.
_TRNG_CODES = (RESP_OKAY, RESP_SLVERR, RESP_DECERR)
# Fragment codes of a split 64-bit access that smu-sep.adoc does not resolve:
# a write whose last fragment errs, and a read whose halves differ.
_SPLIT_PREC_WR = (
    (RESP_OKAY, RESP_SLVERR),
    (RESP_OKAY, RESP_DECERR),
    (RESP_SLVERR, RESP_DECERR),
    (RESP_DECERR, RESP_SLVERR),
)
_SPLIT_PREC_RD = tuple((a, b) for a in _TRNG_CODES for b in _TRNG_CODES if a != b)
# Handshake k of a channel answers entry k modulo 8 of the responder vectors.
_TRNG_SLOTS = 8
# Clocks after a single access completes before its port record is read. A beat
# that leaks later falls in the record of the next access. With the coverage
# window closed every access is followed by one whose check counts its port
# beats exactly; in the graded window every access but the last is, and the
# INFO-TRNG-SPLIT-PREC pair follows the last.
_TRNG_SETTLE_CYCLES = 32
# Clocks after the enable rises before the responder state is read.
_TRNG_EN_CYCLES = 4
# Separates the passthrough stream from the probe-set stream of the same seed.
_TRNG_RNG_SALT = 0x5452_4E47
# Separates the forwarded-offset stream from the two streams above.
_TRNG_FWD_SALT = 0x4657_4430
# Separates the crypto-interconnect stream from the streams above.
_CI_SALT = 0x4349_4C47
# Separate streams for the INTR_ENABLE values of the held leg and the W-first
# write value, so the draws above keep their values.
_CI_IE_SALT = 0x4349_4945
_CI_WF_SALT = 0x4349_5746
# AXI ID of the held INTR_ENABLE accesses: one ID keeps them in issue order.
_CI_WINDOW_ID = 0
# Windows whose held leg mixes window writes and reads (INTR_ENABLE, a plain
# read-write register) with miss-window accesses, keyed to the OT IP name.
_CI_INTR_ENABLE = {"csrng": "csrng", "edn": "edn"}
# Held leg: this many miss-window accesses lead before the window accesses
# start to alternate with them.
_CI_MISS_LEAD = 5
# Windows past whose extent the narrow transfers go (crypto legs with a dead
# span on their own leg).
_CI_NARROW_DEAD = ("aes", "abr", "csrng", "edn", "entropy_src", "km_mailbox", "lifecycle")
# Windows whose narrow read data past the extent is stated.
_CI_NARROW_DATA = ("abr", "csrng", "edn")
# Register that each window's directed byte write reaches when the decode drops
# the upper offset bits: byte 0 holds a bit that a stored inverted byte changes.
_CI_ALIAS_REG = {
    name: (RegBlock(blk).addr(reg), reg)
    for name, blk, reg in (
        ("aes", "AES", "CTRL_AUX_REGWEN"),
        ("abr", "ABR_INTR_BLOCK_RF", "ERROR_INTR_EN_R"),
        ("csrng", "CSRNG", "INTR_ENABLE"),
        ("edn", "EDN", "INTR_ENABLE"),
        ("entropy_src", "ENTROPY_SOURCE", "INTR_ENABLE"),
        ("km_mailbox", "KM_MAILBOX_SEP", "SEP_IRQ_ENABLE"),
        ("lifecycle", "SEP_LIFECYCLE_CTRL", "DEMOTE_1"),
    )
}
# The ABR row ends inside the power of two that holds its registers, so its dead
# word differs from the register in offset bit 14.
_CI_ALIAS_STEP = {"abr": 0x4000}
# Crypto legs that take a narrow read of a live register.
_CI_LIVE = ("otbn", "aes", "csrng", "edn", "entropy_src", "km_mailbox", "lifecycle", "abr")
_CI_LIVE_EXTRA = ("HMAC_REG_MAP_BASE_ADDR", "KMAC_REG_MAP_BASE_ADDR")
# Legs whose narrow live read has a stated code (sep_cpu_ctrl.rdl:413-415,
# adams_bridge.adoc:112-113).
_CI_LIVE_GRADED = ("otbn", "aes", "hmac", "kmac", "abr")
# (AxSIZE, byte offset in the word) of each narrow transfer.
_CI_NARROW_SHAPES = ((0, 1), (0, 3), (1, 2))
# (AxSIZE, byte offset) of each sub-word write.
_CI_WSTRB_SHAPES = ((0, 0), (0, 1), (0, 2), (0, 3), (1, 2))
_CI_ATTR_SALT = 0x4349_4154
# Separates the aliasing dead words from the other crypto-interconnect draws.
_CI_ALIAS_SALT = 0x4349_414C
_CI_WIDE_SALT = 0x4349_5744
# One 8-byte aligned pair of read-write registers behind each 64-to-32
# narrowing m_axi reaches: (label, address of the lower register).
_CI_WIDE_PAIRS = tuple(
    (label, RegBlock(blk).addr(reg))
    for label, blk, reg in (
        ("kmac", "KMAC", "PREFIX_1_"),
        ("efuse", "SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL", "EFUSE_PROGRAM_REQ_TIMEOUT"),
        ("abr", "ABR_INTR_BLOCK_RF", "GLOBAL_INTR_EN_R"),
        ("wdt", "WDT_TIMER", "WDOG_BARK_THOLD"),
        ("dma", "SECURE_DMA", "SRC_ADDR_LO"),
        ("spi", "SPI_CONTROLLER", "CONFIGOPTS"),
    )
)
# AxPROT of the wide accesses: bit 1 set, which inbound-filter entries 0 to 3 match.
_CI_WIDE_PROT = 0b010
# Read-write crypto-port registers of the ID and attribute accesses. Every
# field is sw=rw with no hardware write in the RDL, so a read returns the last
# written value under the mask.
_CI_RW = {
    name: (RegBlock(blk).addr(reg), RegBlock(blk).mask32(reg))
    for name, blk, reg in (
        ("otbn", "OTBN", "INTR_ENABLE"),
        ("hmac", "HMAC", "INTR_ENABLE"),
        ("kmac", "KMAC", "INTR_ENABLE"),
        ("esrc", "ENTROPY_SOURCE", "INTR_ENABLE"),
        ("km", "KM_MAILBOX_SEP", "SEP_IRQ_ENABLE"),
    )
}
# The AES attribute target, writable while CTRL_AUX_REGWEN is 1. The register is
# shadowed: two equal writes with no read between them change it (aes.hjson,
# CTRL_AUX_SHADOWED).
_CI_AES_AUX = (AES.addr("CTRL_AUX_SHADOWED"), AES.mask32("CTRL_AUX_SHADOWED"))
_CI_AES_AUX_BIT = 1 << AES.field_lsb("CTRL_AUX_SHADOWED", "KEY_TOUCH_FORCES_RESEED")
# The Reserved row between the OTBN window and AES: a word there reaches the
# crypto interconnect's decode-error slave.
_CI_HOLE = sym("OTBN_REG_MAP_BASE_ADDR") + sym("OTBN_REG_MAP_SIZE")
_CI_HOLE_WORDS = (sym("AES_REG_MAP_BASE_ADDR") - _CI_HOLE) // 4
# LSU AXI IDs: the LSU master carries 3-bit IDs (hw/sys/sep/doc/cpu.adoc),
# so every ID 0 to 7.
_CI_LSU_IDS = tuple(range(8))
# Writes and reads of the attribute accesses: each register target takes a
# write, and the starred ones a read of the value written.
_CI_ATTR_READS = ("otbn", "hmac", "km")
# Separates the read-data bit-7 stream from the other streams of this test.
_TRNG_B7_SALT = 0x5244_4237
# Port read-data bit that the two read-data reads set and then clear.
_TRNG_B7 = 1 << 7


def _h32(v) -> str:
    return "none" if v is None else f"0x{v:08x}"


# Markers of a SepDeadspace.probe() failure line that reports a moved register,
# a failed re-read of one, or a read word equal to a live register value.
_ALIAS_MARKS = ("changed live register", "re-read of armed register", " aliases 0x")


def _split_hits(hit: list[str]) -> tuple[list[str], list[str]]:
    """(refusal lines, no-alias lines) of one probe's failure lines."""
    alias = [line for line in hit if any(m in line for m in _ALIAS_MARKS)]
    return [line for line in hit if line not in alias], alias


def _rname(code) -> str:
    if code is None:
        return "X"
    return _RESP_NAME.get(code, str(code))


@pyuvm.test()
class sep_fabric_deadspace_decode_test(sep_base_test):
    """Refuse unpopulated offsets inside a block window; do not alias live CSRs."""

    async def run_scenario(self) -> None:
        cfg = SepDeadspaceCfg(self.random_seed())
        self.logger.info("deadspace config: %s", cfg.summary())
        self._trng_drive_idle()
        self._ctrl_deadspace_rand(cfg)
        await self.bring_up_no_cpu()
        dead = SepDeadspace(self)

        snaps = {}
        for win in cfg.windows.values():
            snaps[win.name] = await dead.snapshot(win)
            # Every watched register must answer both snapshot reads OKAY. One
            # that refuses or times out is left out of the change compare, so a
            # store that aliases onto it would go unseen.
            assert not dead.snapshot_unread, (
                f"CHK-WINDOW-LIVE FAIL: {win.name} {len(dead.snapshot_unread)} of "
                f"{len(win.watch)} watched register(s) refused or timed out on the "
                f"snapshot read: {'; '.join(dead.snapshot_unread)}"
            )
            assert snaps[win.name], (
                f"CHK-WINDOW-LIVE FAIL: {win.name} watch snapshot is empty; the no-alias "
                "checker cannot fail"
            )
            # Readable is what the read-alias compare uses. Armed is what the
            # per-probe change compare can fail on for a stored write: a
            # compared register with a software read-write field. A sw=r or
            # write-only register is compared too, but a store cannot show
            # there, so it does not count toward armed.
            snap = snaps[win.name]
            hw_updating = sum(1 for addr in snap if addr in win.hw_updating)
            compared = len(snap) - hw_updating
            armed = win.armed(snap)
            assert armed > 0, (
                f"CHK-WINDOW-LIVE FAIL: {win.name} has no register armed for the change "
                f"compare ({len(snap)} readable, {hw_updating} hardware-updating, "
                f"{compared} compared, none with a software read-write field); the "
                "no-store-alias check cannot fail there"
            )
            self.logger.info(
                "CHK-WINDOW-LIVE PASS: %s %d %s register(s) watched, %d refused or "
                "timed out, %d self-changing, %d readable, %d compared per probe (%d "
                "hardware-updating skipped), %d armed with a software read-write field",
                win.name,
                len(win.watch),
                f"neighbouring {win.watch_from}" if win.watch_from else "allocated",
                len(dead.snapshot_unread),
                dead.snapshot_volatile,
                len(snap),
                compared,
                hw_updating,
                armed,
            )
            ones, zeros = win.rw_pattern(snap)
            self.logger.info(
                "INFO-DEADSPACE-PATTERN: %s armed=%d rw_all_ones=%d rw_all_zeros=%d",
                win.name,
                armed,
                ones,
                zeros,
            )
        self._ctrl_trng_alias_armed(cfg, snaps["trng"])

        refused = 0
        accepted = 0
        # Probes that answered a code or read word other than the sep.rdl
        # response for the word (SepDeadspace.probe(), "answered code").
        wrong_code = 0
        fails: list[str] = []
        alias_fails: list[str] = []
        # (op, addr, resp, refused, rdata) of every probe of an adopter window.
        adopter_probes: list[tuple[str, int, int, bool, int | None]] = []
        for item in cfg.probes:
            win = cfg.windows[item.window]
            hit = await dead.probe(win, item, snaps[win.name])
            tag = "anchor" if item.anchor else "rand"
            if win.adopter:
                adopter_probes.append(
                    (item.op, item.addr, dead.last_resp, not hit, dead.last_rdata)
                )
                self.logger.info(
                    "INFO-TRNG-UNOWNED-RESP: %s %s 0x%08x resp=%s (%s)",
                    item.window,
                    item.op,
                    item.addr,
                    _RESP_NAME.get(dead.last_resp, str(dead.last_resp)),
                    tag,
                )
            refuse_hit, alias_hit = _split_hits(hit)
            for line in alias_hit:
                self.logger.error("CHK-DEADSPACE-NO-ALIAS FAIL [%s]: %s", tag, line)
            alias_fails.extend(alias_hit)
            if refuse_hit:
                fails.extend(refuse_hit)
                if any("resp=OKAY" in f for f in refuse_hit):
                    accepted += 1
                elif any("answered code" in f for f in refuse_hit):
                    wrong_code += 1
                for line in refuse_hit:
                    self.logger.error("CHK-DEADSPACE-REFUSE FAIL [%s]: %s", tag, line)
            else:
                refused += 1
                if item.op == "w":
                    resp_txt = " ".join(
                        f"resp={_RESP_NAME.get(r, str(r))}@wdata=0x{w:08x}"
                        for r, w in zip(dead.last_write_resps, WRITE_PATTERNS, strict=True)
                    )
                else:
                    resp_txt = f"resp={_RESP_NAME.get(dead.last_resp, str(dead.last_resp))}"
                self.logger.info(
                    "CHK-DEADSPACE-REFUSE PASS: %s %s 0x%08x %s rdata=%s expected=%s (%s)",
                    item.window,
                    item.op,
                    item.addr,
                    resp_txt,
                    "n/a" if dead.last_rdata is None else f"0x{dead.last_rdata:08x}",
                    dead.last_expected,
                    tag,
                )

        # Bursts are graded in the crypto region only; see the module docstring.
        burst_fails: list[str] = []
        beat_fails: list[str] = []
        burst_graded: list[str] = []
        controlled: list[str] = []
        unarmed: list[str] = []
        not_graded: list[str] = []
        # Write bursts that reached the bus, and those of them that the
        # per-burst CHK-DEADSPACE-BURST line graded PASS.
        wr_issued = 0
        wr_passed = 0
        for win in cfg.windows.values():
            if not in_crypto_region(win.base):
                not_graded.append(win.name)
                continue
            burst_graded.append(win.name)
            # Across the extent where a legal burst can reach it, so the burst
            # also carries beats past the extent; otherwise at the window base.
            # The first dead word must lie in the block's own row: a dead span
            # that starts at a Reserved row has no live word before it.
            crosses = (
                win.dead_lo % 0x1000 != 0
                and win.dead_lo > win.base + 8
                and sep_map_row(win.dead_lo).base == win.base
            )
            start = None if crosses else win.base
            start, _resps, timed_out, words, singles, beat_resps = await dead.burst_across_extent(
                win, start
            )
            for i, (word, (sresp, sdata)) in enumerate(zip(words, singles)):
                self.logger.info(
                    "deadspace burst-audit: %s beat%d 0x%08x %-9s burst=0x%08x "
                    "beat_resp=%s single=0x%08x(resp=%d)",
                    win.name,
                    i,
                    start + 4 * i,
                    "in-extent" if start + 4 * i < win.dead_lo else "past",
                    word,
                    beat_resps[i] if i < len(beat_resps) else "n/a",
                    sdata,
                    sresp,
                )
            if timed_out:
                burst_fails.append(f"{win.name} read burst at 0x{start:08x} timed out")
                continue
            if not beat_resps:
                beat_fails.append(
                    f"{win.name}: no per-beat RRESP vector for the read burst at 0x{start:08x}"
                )
            for i, r in enumerate(beat_resps):
                if r != RESP_DECERR:
                    beat_fails.append(
                        f"{win.name} beat{i} 0x{start + 4 * i:08x} answered "
                        f"{_RESP_NAME.get(r, str(r))} inside a read burst; the crypto "
                        f"demux answers every beat of a burst DECERR"
                    )
            for i, word in enumerate(words):
                for live_addr, live_val in snaps[win.name].items():
                    if word == live_val:
                        burst_fails.append(
                            f"{win.name} beat{i} 0x{start + 4 * i:08x} of the read burst "
                            f"returned 0x{word:08x}, the value of live register 0x{live_addr:08x}"
                        )
                        break
            if any(sresp == RESP_OKAY for sresp, _ in singles):
                controlled.append(win.name)
            wr_start = BURST_WRITE_START.get(win.name, start)
            arm = self._ctrl_burst_armed(cfg, win, wr_start, snaps[win.name])
            if arm is None:
                unarmed.append(win.name)
                arm = ()
            for word in WRITE_PATTERNS:
                bresp, wr_timed_out, moved, arm_fails = await dead.burst_write(
                    win, wr_start, snaps[win.name], word, arm
                )
                if arm_fails:
                    msg = (
                        f"CTRL-DEADSPACE-BURST-ARMED FAIL: CTRL-MISSING {win.name} write burst "
                        f"0x{wr_start:08x} wdata=0x{word:08x}: {'; '.join(arm_fails)}"
                    )
                    self.logger.error(msg)
                    raise AssertionError(msg)
                wr_issued += 1
                if arm:
                    self.logger.info(
                        "CTRL-DEADSPACE-BURST-ARMED PASS: %s arm read-back held on %d "
                        "register(s) wdata=0x%08x",
                        win.name,
                        len(arm),
                        word,
                    )
                line = (
                    f"{win.name} write burst 0x{wr_start:08x} wdata=0x{word:08x} "
                    f"BRESP={_RESP_NAME.get(bresp, str(bresp))} "
                    f"expected={_RESP_NAME[RESP_DECERR]} moved={len(moved)}"
                )
                if wr_timed_out or bresp != RESP_DECERR or moved:
                    self.logger.error("CHK-DEADSPACE-BURST FAIL: %s", line)
                else:
                    wr_passed += 1
                    self.logger.info("CHK-DEADSPACE-BURST PASS: %s", line)
                if wr_timed_out:
                    burst_fails.append(
                        f"{win.name} write burst at 0x{wr_start:08x} wdata=0x{word:08x} timed out"
                    )
                    break
                if bresp != RESP_DECERR:
                    burst_fails.append(
                        f"{win.name} write burst at 0x{wr_start:08x} wdata=0x{word:08x} answered "
                        f"{_RESP_NAME.get(bresp, str(bresp))}; the crypto demux answers DECERR"
                    )
                burst_fails.extend(moved)

        # Config report. An anchor whose window is absent from the map raises when
        # the config is built.
        self.logger.info(
            "deadspace config: %d probes including %d directed anchors, seed %d",
            len(cfg.probes),
            len(DEADSPACE_ANCHORS),
            cfg.seed,
        )
        # Adjudicate refuse and no-alias and log both verdicts before either
        # raises, then the burst contract.
        aliased = sum(1 for line in alias_fails if "changed live register" in line)
        if fails:
            self.logger.error(
                "CHK-DEADSPACE-REFUSE FAIL: %d fail line(s) on %d probes "
                "(%d accepted OKAY, %d wrong code or word, %d other)",
                len(fails),
                len(cfg.probes),
                accepted,
                wrong_code,
                len(fails) - accepted - wrong_code,
            )
        else:
            self.logger.info(
                "CHK-DEADSPACE-REFUSE PASS: all %d dead offsets answered the sep.rdl "
                "response for the word (TRNG: refused, code graded below)",
                len(cfg.probes),
            )
        if alias_fails:
            self.logger.error(
                "CHK-DEADSPACE-NO-ALIAS FAIL: %d fail line(s) on %d probes "
                "(%d moved a live register)",
                len(alias_fails),
                len(cfg.probes),
                aliased,
            )
        else:
            self.logger.info(
                "CHK-DEADSPACE-NO-ALIAS PASS: no compared register moved across any "
                "probe; no read in the TRNG window returned a live value; other "
                "windows graded on the stated word (CHK-DEADSPACE-REFUSE)"
            )
        if fails or alias_fails:
            raise AssertionError(
                ("CHK-DEADSPACE-REFUSE" if fails else "CHK-DEADSPACE-NO-ALIAS")
                + f" FAIL: {accepted} probe(s) accepted OKAY, {wrong_code} answered a code "
                f"or read word other than the sep.rdl one, {len(alias_fails)} no-alias "
                "line(s)"
            )

        # Refusal and no-alias of the TRNG probes are part of CHK-DEADSPACE-REFUSE
        # / -NO-ALIAS above, which already raised on any OKAY, timeout or alias.
        # This checker grades the code of each probe and the word of each read,
        # and requires a read and a write in the window.
        trng_rd = sorted({r for op, _a, r, ok, _d in adopter_probes if op == "r" and ok})
        trng_wr = sorted({r for op, _a, r, ok, _d in adopter_probes if op == "w" and ok})
        assert trng_rd and trng_wr, (
            f"CHK-TRNG-UNOWNED FAIL: need a refused read and a refused write in the "
            f"TRNG window, got {len(adopter_probes)} probe(s): {adopter_probes}"
        )
        trng_bad = [
            line
            for op, addr, r, _ok, rdata in adopter_probes
            if (line := self._trng_unowned_fail(op, addr, r, rdata))
        ]
        for line in trng_bad:
            self.logger.error("CHK-TRNG-UNOWNED FAIL: %s", line)
        assert not trng_bad, (
            f"CHK-TRNG-UNOWNED FAIL: {len(trng_bad)} of {len(adopter_probes)} TRNG-window "
            "probe(s) answered a code or read word other than the memory-map one"
        )
        self.logger.info(
            "CHK-TRNG-UNOWNED PASS: %d TRNG-window probes refused, none OKAY, no ESRC "
            "register aliased or moved; every read answered %s with rdata 0x%08x and every "
            "write %s, as the memory map states with no external TRNG connected",
            len(adopter_probes),
            "/".join(_RESP_NAME[r] for r in trng_rd),
            next(d for op, _a, _r, _ok, d in adopter_probes if op == "r"),
            "/".join(_RESP_NAME[r] for r in trng_wr),
        )

        # Row cells: one more graded instance of each cell the FCOV window counts.
        await self._cell_pass(cfg, dead, snaps)

        # Log both checkers' failures before either asserts, so a beat failure
        # cannot hide what the write burst did.
        for line in beat_fails:
            self.logger.error("CHK-DEADSPACE-BEAT FAIL: %s", line)
        for line in burst_fails:
            self.logger.error("CHK-DEADSPACE-BURST FAIL: %s", line)
        assert not beat_fails, (
            f"CHK-DEADSPACE-BEAT FAIL: {len(beat_fails)} read-burst beat(s) in the crypto "
            f"region did not answer DECERR"
        )
        assert burst_graded, (
            f"CHK-DEADSPACE-BEAT FAIL: no window lies in the crypto region "
            f"0x{CRYPTO_LO:08x}-0x{CRYPTO_HI - 1:08x}, so the burst rule has no evidence"
        )
        self.logger.info(
            "CHK-DEADSPACE-BEAT PASS: every beat of a read burst answered DECERR in %d "
            "crypto-region window(s) (%s)",
            len(burst_graded),
            ", ".join(burst_graded),
        )
        assert not burst_fails, (
            f"CHK-DEADSPACE-BURST FAIL: {len(burst_fails)} burst finding(s) in the crypto region"
        )
        assert controlled, (
            "CHK-DEADSPACE-BURST FAIL: no crypto-region window answered a single beat "
            "at a burst address OKAY, so a dead address would pass the burst checks"
        )
        wr_expected = len(WRITE_PATTERNS) * len(burst_graded)
        if not (wr_passed == wr_issued == wr_expected):
            msg = (
                f"CHK-DEADSPACE-BURST FAIL: {wr_passed} write burst(s) graded PASS, "
                f"{wr_issued} issued, {wr_expected} expected ({len(WRITE_PATTERNS)} per "
                f"crypto-region window)"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CHK-DEADSPACE-BURST PASS: in %d crypto-region window(s) no read-burst beat "
            "returned a live value, %d of %d write bursts issued answered DECERR and moved "
            "no armed register; a single beat at a burst address answered OKAY in %s. Write burst "
            "with no armed register, BRESP graded only (INFO-DEADSPACE-BURST-UNARMED): %s. "
            "Not graded, outside the crypto region (memory_map.adoc, Single-Beat Register "
            "Access): %s",
            len(burst_graded),
            wr_passed,
            wr_issued,
            ", ".join(controlled),
            ", ".join(unarmed) or "none",
            ", ".join(not_graded) or "none",
        )

        await self._crypto_ic_leg(cfg, dead, snaps)
        await self._trng_passthrough(cfg)

    def _ctrl_deadspace_rand(self, cfg: SepDeadspaceCfg) -> None:
        """CTRL-DEADSPACE-RAND: every window holds its full random-probe quota and
        gets at least one read and one write probe (walk and cell pass)."""
        if cfg.short_windows:
            short = " ".join(
                f"{n}={got}/{want}" for n, (got, want) in sorted(cfg.short_windows.items())
            )
            msg = f"CTRL-DEADSPACE-RAND FAIL: seed={cfg.seed} window(s) short of the random-probe quota: {short}"
            self.logger.error(msg)
            raise AssertionError(msg)
        rand: dict[str, int] = dict.fromkeys(cfg.windows, 0)
        anchor: dict[str, int] = dict.fromkeys(cfg.windows, 0)
        ops: dict[str, dict[str, int]] = {n: {"r": 0, "w": 0} for n in cfg.windows}
        for p in cfg.probes:
            (anchor if p.anchor else rand)[p.window] += 1
            ops[p.window][p.op] += 1
        for p in _cell_items(cfg):
            ops[p.window][p.op] += 1
        op_text = " ".join(f"{n}=r{ops[n]['r']}w{ops[n]['w']}" for n in sorted(ops))
        missing = [n for n in sorted(ops) if not (ops[n]["r"] and ops[n]["w"])]
        if missing:
            msg = (
                f"CTRL-DEADSPACE-RAND FAIL: seed={cfg.seed} CTRL-MISSING window(s) without "
                f"both a read and a write probe: {' '.join(missing)} ops=[{op_text}]"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-DEADSPACE-RAND PASS: seed=%d windows=%d random=[%s] anchors=[%s] ops=[%s]",
            cfg.seed,
            len(cfg.windows),
            " ".join(f"{n}={rand[n]}" for n in sorted(rand)),
            " ".join(f"{n}={anchor[n]}" for n in sorted(anchor)),
            op_text,
        )

    def _ctrl_burst_armed(
        self, cfg: SepDeadspaceCfg, win, start: int, snap: dict[int, int]
    ) -> tuple[int, ...] | None:
        """CTRL-DEADSPACE-BURST-ARMED: the write burst lies in the crypto region
        inside the window and at least one beat lands on an armed single-write
        read-write register. Returns the registers the burst arms first: the
        covered registers of a window with its own write-burst start.

        Returns None, with an INFO-DEADSPACE-BURST-UNARMED line, when no beat is
        armed only because the snapshot shows the unit not idle and the unit
        ignores writes to the burst's registers in that state: no stored beat
        can show there, so only the BRESP of that burst is graded."""
        end = start + 4 * BURST_BEATS - 1
        alias_base = cfg.windows[win.watch_from].base if win.adopter else None
        cover = win.burst_armed(start, snap, alias_base)
        place = (
            in_crypto_region(start)
            and in_crypto_region(end)
            and win.base <= start
            and end < win.window_end
            and start // 0x1000 == end // 0x1000
        )
        arm = tuple(reg for _b, reg, _n in cover) if win.name in BURST_WRITE_START else ()
        line = (
            f"{win.name} write burst 0x{start:08x}-0x{end:08x} in_crypto_region={int(place)} "
            f"covers {len(cover)} armed word(s) ["
            + " ".join(f"0x{b:08x}->{n or '?'}@0x{r:08x}" for b, r, n in cover)
            + f"] armed_before_burst={len(arm)}"
        )
        ignored = win.write_ignored(snap)
        beats = range(start, end + 1, 4)
        if place and not cover and any(b in ignored for b in beats):
            status = snap.get(AES_STATUS_ADDR)
            self.logger.info(
                "INFO-DEADSPACE-BURST-UNARMED: %s; STATUS=%s shows the unit not idle, and it "
                "ignores writes to %s (aes.hjson), so a stored beat cannot show and the "
                "write burst grades its BRESP only",
                line,
                "n/a" if status is None else f"0x{status:08x}",
                " ".join(f"0x{b:08x}" for b in beats if b in ignored),
            )
            return None
        if not (place and cover):
            msg = f"CTRL-DEADSPACE-BURST-ARMED FAIL: CTRL-MISSING {line}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-DEADSPACE-BURST-ARMED PASS: %s", line)
        return arm

    def _ctrl_trng_alias_armed(self, cfg: SepDeadspaceCfg, snap: dict[int, int]) -> None:
        """CTRL-TRNG-ALIAS-ARMED: a TRNG write anchor lands on the bit-12 alias of
        an ESRC register that the change compare can see a store on."""
        win = cfg.windows["trng"]
        addr = win.base + TRNG_ALIAS_OFFSET
        esrc = sym("ENTROPY_SOURCE_REG_MAP_BASE_ADDR")
        alias = esrc + TRNG_ALIAS_OFFSET
        anchor = DeadProbe("trng", addr, "w", True) in cfg.probes
        armed = alias in snap and alias not in win.hw_updating and alias in win.store_visible
        lock_addr = esrc + TRNG_ALIAS_LOCK_OFFSET
        lock_mask = next(f.mask for f in register_fields(lock_addr)[1] if f.name == "LOCK")
        lock = "unread" if lock_addr not in snap else int(bool(snap[lock_addr] & lock_mask))
        line = (
            f"trng w 0x{addr:08x} alias=esrc+0x{TRNG_ALIAS_OFFSET:03x} {TRNG_ALIAS_REG} "
            f"anchor={int(anchor)} armed={int(armed)} fips_lock={lock}"
        )
        if not (anchor and armed and lock == 0):
            msg = f"CTRL-TRNG-ALIAS-ARMED FAIL: CTRL-MISSING {line}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-TRNG-ALIAS-ARMED PASS: %s", line)

    @staticmethod
    def _trng_unowned_fail(op: str, addr: int, resp: int, rdata: int | None) -> str:
        """CHK-TRNG-UNOWNED compare of one probe; empty when it matches."""
        want = TRNG_UNOWNED_RESP[op]
        want_d = TRNG_UNOWNED_RDATA if op == "r" else None
        if resp == want and (want_d is None or rdata == want_d):
            return ""
        got_d = "" if op == "w" else (" rdata=X" if rdata is None else f" rdata=0x{rdata:08x}")
        exp_d = "" if want_d is None else f" rdata=0x{want_d:08x}"
        return (
            f"{op} 0x{addr:08x} answered {_rname(resp)}{got_d}, the memory map states "
            f"{_rname(want)}{exp_d} (hw/sys/sep/regs/include/sep_memory_map.rdl, "
            "trng->ocah_hole_note)"
        )

    def _grade(self, ok: bool, chk: str, line: str, graded: bool) -> None:
        """Log one check line; on FAIL close the FCOV window and drop the held
        samples first, then raise."""
        if ok:
            self.logger.info("%s PASS: %s", chk, line)
            return
        if graded:
            close_graded_window(self.logger)
            set_row_pass(ROW_PASS_DROP, self.logger)
        self.logger.error("%s FAIL: %s", chk, line)
        raise AssertionError(f"{chk} FAIL: {line}")

    def _grade_no_alias(
        self, tag: str, alias_hit: list[str], graded: bool, read_value: bool
    ) -> None:
        """CHK-DEADSPACE-NO-ALIAS of one cell probe; ``read_value`` when the
        read word was compared against the live registers."""
        self._grade(
            not alias_hit,
            "CHK-DEADSPACE-NO-ALIAS",
            f"{tag} no live register moved"
            + (" and the read returned no live value" if read_value else "")
            + ("; " + "; ".join(alias_hit) if alias_hit else ""),
            graded,
        )

    @staticmethod
    async def _label(value: int) -> None:
        """Write the pass label ``row_pass`` for two clk_i edges, then 0."""
        set_row_pass(value)
        await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)
        set_row_pass(0)
        await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)

    async def _cell_pass(self, cfg: SepDeadspaceCfg, dead: SepDeadspace, snaps: dict) -> None:
        """Cell probes: once with the FCOV window closed, then once inside it."""
        on = self.rd_known(cocotb.top.ext_trng_axil_rsp_on_o)
        self._grade(
            on == 0,
            "CTRL-TRNG-RSP-OFF",
            f"responder on={on} before the cell probes, expected 0 (no TRNG fitted)",
            False,
        )
        items = _cell_items(cfg)
        for graded in (False, True):
            if graded:
                open_graded_window(TEST, self.logger)
            for item in items:
                win = cfg.windows[item.window]
                if graded:
                    await self._label(ROW_PASS_DROP)
                hit, alias_hit = _split_hits(await dead.probe(win, item, snaps[win.name]))
                resp, rdata = dead.last_resp, dead.last_rdata
                tag = (
                    f"{item.window} {item.op} 0x{item.addr:08x} resp={_rname(resp)} rdata="
                    + ("n/a" if rdata is None else f"0x{rdata:08x}")
                    + f" ({'graded window' if graded else 'cell'})"
                )
                if win.adopter:
                    bad = self._trng_unowned_fail(item.op, item.addr, resp, rdata)
                    self._grade(
                        not hit and not bad,
                        "CHK-TRNG-UNOWNED",
                        f"{tag} expected {_rname(TRNG_UNOWNED_RESP[item.op])}"
                        + ("" if item.op == "w" else f" rdata=0x{TRNG_UNOWNED_RDATA:08x}")
                        + (f"; {bad}" if bad else "")
                        + ("; " + "; ".join(hit) if hit else ""),
                        graded,
                    )
                    self._grade_no_alias(tag, alias_hit, graded, item.op == "r")
                    if graded:
                        await self._label(ROW_PASS_RELEASE)
                    continue
                exp = expected_unbacked(item.addr, item.op)
                want_rdata = exp.rdata
                match = resp == exp.resp and (want_rdata is None or rdata == want_rdata)
                self._grade(
                    not hit and match,
                    "CHK-DEADSPACE-REFUSE",
                    f"{tag} expected {_rname(exp.resp)}"
                    + ("" if want_rdata is None else f" rdata=0x{want_rdata:08x}")
                    + f" ({exp.row} {exp.column})"
                    + ("; " + "; ".join(hit) if hit else ""),
                    graded,
                )
                self._grade_no_alias(tag, alias_hit, graded, False)
                if graded:
                    await self._label(ROW_PASS_RELEASE)
            if graded:
                close_graded_window(self.logger)
        self.logger.info(
            "CHK-DEADSPACE-REFUSE PASS: %d cell probe(s) in %d window(s) answered the "
            "memory-map response twice and moved no live register, the second time in the "
            "graded window",
            len(items),
            len(cfg.windows),
        )

    # ------------------------------------------------------------------
    # Crypto interconnect on the SMN-inbound master (m_axi).
    # ------------------------------------------------------------------
    async def _crypto_ic_leg(self, cfg: SepDeadspaceCfg, dead: SepDeadspace, snaps: dict) -> None:
        """Held, W-first, narrow and strobed accesses into the crypto region on m_axi."""
        on = self.rd_known(cocotb.top.ext_trng_axil_rsp_on_o)
        self._grade(
            on == 0,
            "CTRL-TRNG-RSP-OFF",
            f"responder on={on} before the m_axi crypto leg, expected 0 (no TRNG fitted)",
            False,
        )
        rng = SepSeededRng(cfg.seed ^ _CI_SALT)
        filt = SepInboundFilter(self)
        await filt.disable_all()
        lo, hi = CRYPTO_LO, cfg.windows["abr"].dead_hi - 1
        await filt.program_rule(
            SepInboundFilterCfg(entry=0, allow_addr=lo),
            read_allowed=True,
            write_allowed=True,
            end_addr=hi,
        )
        self.logger.info(
            "inbound filter entry 0 allows the crypto region 0x%08x..0x%08x r+w", lo, hi
        )
        wdt = cfg.windows["wdt_timer"]
        await filt.program_rule(
            SepInboundFilterCfg(entry=1, allow_addr=wdt.base),
            read_allowed=True,
            write_allowed=True,
            end_addr=wdt.dead_hi - 1,
        )
        self.logger.info(
            "inbound filter entry 1 allows the watchdog timer window 0x%08x..0x%08x r+w",
            wdt.base,
            wdt.dead_hi - 1,
        )
        for entry, name in ((2, "secure_dma"), (3, "spi_controller")):
            win = cfg.windows[name]
            await filt.program_rule(
                SepInboundFilterCfg(entry=entry, allow_addr=win.base),
                read_allowed=True,
                write_allowed=True,
                end_addr=win.dead_hi - 1,
            )
            self.logger.info(
                "inbound filter entry %d allows the %s window 0x%08x..0x%08x r+w",
                entry,
                name,
                win.base,
                win.dead_hi - 1,
            )
        bus = SepCryptoIcBus(self).start()
        try:
            await self._ci_held(bus, cfg, dead, snaps, rng)
            await self._ci_w_first(bus, cfg, dead, snaps, rng)
            await self._ci_narrow(bus, cfg, dead, snaps, rng)
            await self._ci_wstrb(bus, cfg, dead, snaps)
            await self._ci_lsu_id(cfg, dead, snaps)
            await self._ci_attr(bus, cfg)
            await self._ci_wide(bus, cfg, dead)
        finally:
            try:
                await bus.stop()
            finally:
                for entry in range(4):
                    await filt.disable_entry(entry)

    def _ci_window_expect(self, win, addr: int, op: str, size: int) -> tuple[int, int | None]:
        """Code and read data the memory map states for a dead-span access."""
        if win.adopter:
            return TRNG_UNOWNED_RESP[op], (
                None if op == "w" else lane(TRNG_UNOWNED_RDATA, addr, 1 << size)
            )
        exp = expected_unbacked(addr & ~3, op)
        data = None if op == "w" or exp.rdata is None else lane(exp.rdata, addr, 1 << size)
        return exp.resp, data

    def _ci_issue_ctl(self, ctl: str, what: str, results: list) -> None:
        """Each m_axi request reached the pins with its requested address, size and attributes."""
        fails = [f for r in results if (f := r.issue_fail())]
        for line in fails:
            self.logger.error("%s FAIL: CTRL-MISSING %s", ctl, line)
        if fails:
            raise AssertionError(f"{ctl} FAIL: {len(fails)} {what} request(s) off the pins")
        self.logger.info(
            "%s PASS: %s %d request(s) carried the requested address, size and attributes on "
            "the AW/AR handshake: %s",
            ctl,
            what,
            len(results),
            "; ".join(f"{r.req.fmt()} pins {r.issue_fmt()}" for r in results),
        )

    def _ci_raise(self, chk: str, fails: list[str], what: str) -> None:
        for line in fails:
            self.logger.error("%s FAIL: %s", chk, line)
        if fails:
            raise AssertionError(f"{chk} FAIL: {len(fails)} {what}")

    async def _ci_held(
        self, bus: SepCryptoIcBus, cfg: SepDeadspaceCfg, dead: SepDeadspace, snaps: dict, rng
    ) -> None:
        """CTRL-CI-HELD / CHK-CI-HELD: outstanding accesses with B or R held."""
        ie_rng = SepSeededRng(cfg.seed ^ _CI_IE_SALT)
        for name in ("csrng", "edn", "trng", "wdt_timer"):
            win = cfg.windows[name]
            words = rng.sample(range(miss_lo(win), win.dead_hi, 4), CI_HELD_REQUESTS)
            ie = None
            if name in _CI_INTR_ENABLE:
                ie = win.base + dict(ot_reg_offsets(_CI_INTR_ENABLE[name]))["INTR_ENABLE"]
                if ie not in snaps[name]:
                    msg = f"CTRL-CI-HELD FAIL: CTRL-MISSING {name} INTR_ENABLE 0x{ie:08x} not in the snapshot"
                    self.logger.error(msg)
                    raise AssertionError(msg)
            # Each held INTR_ENABLE write carries a drawn value that differs
            # under the read-write mask from the snapshot and from the write
            # before it; the writes share one ID, so the last one is what the
            # register holds and what the held reads return.
            slots = [k for k in range(CI_HELD_REQUESTS) if k >= _CI_MISS_LEAD and k % 2]
            ie_vals: dict[int, int] = {}
            if ie is not None:
                snap_ie = snaps[name][ie]
                mask = word_rw_mask(ie)
                prev = snap_ie & mask
                for k in slots:
                    v = prev
                    while v in (prev, snap_ie & mask):
                        v = ie_rng.getrandbits(32) & mask
                    ie_vals[k] = (snap_ie & ~mask) | v
                    prev = v
            for op in ("w", "r"):
                reqs = []
                for k, word in enumerate(words):
                    axi_id = k % CI_ID_SPACE
                    if k in ie_vals:
                        val = ie_vals[k]
                        reqs.append(
                            CiReq(
                                op,
                                ie,
                                2,
                                val,
                                _CI_WINDOW_ID,
                                RESP_OKAY,
                                ie_vals[slots[-1]] if op == "r" else None,
                                f"{name}-window",
                            )
                        )
                        continue
                    want, data = self._ci_window_expect(win, word, op, 2)
                    reqs.append(
                        CiReq(
                            op, word, 2, WRITE_PATTERNS[k % 2], axi_id, want, data, f"{name}-miss"
                        )
                    )
                hold = rng.randrange(*CI_HELD_HOLD_RANGE)
                w_lead = rng.randrange(*CI_W_LEAD_RANGE) if op == "w" else 0
                results, reach = await bus.held(reqs, hold, w_lead)
                w_lag = reach["w_lag"]
                w_txt = f"w_lead={w_lead} first_w_lag={w_lag} " if op == "w" else ""
                ctl = (
                    f"{name} op={op} n={reach['n']} hold={hold} {w_txt}"
                    f"accepted_before_release={reach['accepted']} floor={CI_HELD_FLOOR} "
                    f"resp_waiting_clocks={reach['waited']} resp_taken_during_hold={reach['early']} "
                    f"resp_presented={int(reach['reached'])}"
                )
                ok = (
                    reach["reached"]
                    and CI_HELD_FLOOR <= reach["accepted"] < reach["n"]
                    and reach["waited"] >= 1
                    and reach["early"] == 0
                    and (op == "r" or (w_lag is not None and w_lag >= w_lead))
                )
                if not ok:
                    msg = (
                        f"CTRL-CI-HELD FAIL: CTRL-MISSING {ctl}; the requests did not queue "
                        "behind a held ready with the request channel back-pressured, or the "
                        "first W did not lag the first AW by the drawn clocks"
                    )
                    self.logger.error(msg)
                    raise AssertionError(msg)
                self.logger.info("CTRL-CI-HELD PASS: %s", ctl)
                fails = [f for r in results if (f := r.fail())]
                # INTR_ENABLE is compared against the value the last held write
                # carried; every other watched register against its snapshot.
                expect = dict(snaps[name])
                if ie_vals:
                    expect[ie] = ie_vals[slots[-1]]
                fails += await dead.changed_registers(win, expect, f"m_axi held {op} {name}")
                self._ci_raise("CHK-CI-HELD", fails, f"{name} {op} finding(s)")
                codes = sorted({r.resp for r in results})
                self.logger.info(
                    "CHK-CI-HELD PASS: %s op=%s %d accesses (%d window) completed after the "
                    "release with codes %s; every miss access answered the memory-map code%s, "
                    "every window access OKAY%s, no live register moved",
                    name,
                    op,
                    len(results),
                    sum(1 for r in reqs if r.label.endswith("window")),
                    [_rname(c) for c in codes],
                    " and read word" if op == "r" else "",
                    " with the written value" if op == "r" else "",
                )
            if ie is not None:
                await dead._access(SepAxiOp.WRITE, ie, wdata=snaps[name][ie])

    async def _ci_w_first(
        self, bus: SepCryptoIcBus, cfg: SepDeadspaceCfg, dead: SepDeadspace, snaps: dict, rng
    ) -> None:
        """CTRL-CI-WFIRST / CHK-CI-WFIRST: an ESRC register write with W before AW.

        The register accepts software writes while ``FIPS_LOCK.LOCK`` is 0
        (``hw/ip/entropy_source/regs/entropy_source.rdl``), which
        CTRL-TRNG-ALIAS-ARMED requires of the snapshot. The write carries a
        drawn window size below the snapshot one, so the health tests see a
        shorter window, and the snapshot value goes back after the read-back.
        """
        esrc = sym("ENTROPY_SOURCE_REG_MAP_BASE_ADDR")
        addr = esrc + TRNG_ALIAS_OFFSET
        val = snaps["entropy_src"].get(addr)
        if val is None:
            msg = f"CTRL-CI-WFIRST FAIL: CTRL-MISSING {TRNG_ALIAS_REG} 0x{addr:08x} not in the snapshot"
            self.logger.error(msg)
            raise AssertionError(msg)
        lag = rng.randrange(*CI_AW_LAG_RANGE)
        mask = word_rw_mask(addr)
        size = val & mask
        wf_rng = SepSeededRng(cfg.seed ^ _CI_WF_SALT)
        new = wf_rng.randrange(max(1, size // 2), size) if size >= 2 else size + 1
        wdata = (val & ~mask) | new
        req = CiReq(
            "w", addr, 2, wdata, rng.randrange(CI_ID_SPACE), RESP_OKAY, None, "esrc-w-first"
        )
        res, w_clk, aw_clk = await bus.w_first(req, lag)
        ctl = f"{req.fmt()} aw_lag={lag} first_wvalid={w_clk} first_awvalid={aw_clk}"
        if w_clk is None or aw_clk is None or aw_clk - w_clk < lag:
            msg = (
                f"CTRL-CI-WFIRST FAIL: CTRL-MISSING {ctl}; the first W did not lead the "
                "first AW by the drawn clocks on the pins"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-CI-WFIRST PASS: %s", ctl)
        rresp, got, rto = await dead._access(SepAxiOp.READ, addr)
        await dead._access(SepAxiOp.WRITE, addr, wdata=val)
        want = wdata
        line = (
            f"{res.fmt()}; snapshot 0x{val:08x}; s_axi read-back resp="
            f"{_rname(-1 if rto else rresp)} value=0x{got:08x} expected OKAY and 0x{want:08x}"
        )
        self._grade(
            not res.timed_out
            and res.resp == RESP_OKAY
            and not rto
            and rresp == RESP_OKAY
            and got == want,
            "CHK-CI-WFIRST",
            line,
            False,
        )

    async def _ci_narrow(
        self, bus: SepCryptoIcBus, cfg: SepDeadspaceCfg, dead: SepDeadspace, snaps: dict, rng
    ) -> None:
        """CHK-CI-NARROW-DEAD, -DEAD-DATA, -TRNG and -LIVE."""
        alias_rng = SepSeededRng(cfg.seed ^ _CI_ALIAS_SALT)
        for name in _CI_NARROW_DEAD + ("trng",):
            win = cfg.windows[name]
            chk = "CHK-CI-NARROW-TRNG" if win.adopter else "CHK-CI-NARROW-DEAD"
            results = []
            cells = []
            for size, off in _CI_NARROW_SHAPES:
                word = 4 * rng.randrange(miss_lo(win) // 4, win.dead_hi // 4)
                for op in ("r", "w"):
                    cell, cell_data = self._ci_window_expect(win, word + off, op, size)
                    # The code is graded where a size-free sentence states it:
                    # the TRNG DECERR slave and SLVERR past a register block.
                    want = cell if win.adopter or cell == RESP_SLVERR else None
                    wdata = rng.getrandbits(8 << size)
                    req = CiReq(
                        op, word + off, size, wdata, rng.randrange(CI_ID_SPACE), want, None, name
                    )
                    results.append(await bus.issue(req))
                    cells.append((cell, cell_data))
            armed = ""
            if name in _CI_ALIAS_REG:
                req, armed = self._ci_alias_byte(win, snaps[name], alias_rng)
                results.append(await bus.issue(req))
                cells.append(self._ci_window_expect(win, req.addr, "w", 0))
            self._ci_issue_ctl("CTRL-CI-NARROW-ISSUE", name, results)
            for r, (cell, cell_data) in zip(results, cells, strict=True):
                lanes = "-" if cell_data is None else f"0x{cell_data:0{2 * r.req.nbytes}x}"
                if win.adopter:
                    tag, note = "INFO-CI-NARROW-TRNG", "chk=CHK-CI-NARROW-TRNG for the code"
                else:
                    tag, note = "INFO-CI-NARROW-DEAD", "chk=CHK-CI-NARROW-DEAD for the code"
                    if name in _CI_NARROW_DATA and r.req.op == "r" and cell == RESP_SLVERR:
                        note += ", chk=CHK-CI-NARROW-DEAD-DATA for the read data"
                self.logger.info(
                    "%s LOG: %s; 32-bit map cell %s, read word lanes %s; %s",
                    tag,
                    r.fmt(),
                    _rname(cell),
                    lanes,
                    note,
                )
            fails = [f for r in results if (f := r.fail())]
            fails += [
                f"{r.req.fmt()} answered OKAY; a narrow access past the extent must be refused"
                for r in results
                if not r.timed_out and r.resp == RESP_OKAY
            ]
            fails += await dead.changed_registers(win, snaps[name], f"m_axi narrow {name}")
            self._ci_raise(chk, fails, f"{name} narrow finding(s)")
            n_code = sum(1 for r in results if r.req.want_resp is not None)
            self.logger.info(
                "%s PASS: %s %d narrow accesses past the extent were refused (%d answered the "
                "stated code), no live register moved%s: %s",
                chk,
                name,
                len(results),
                n_code,
                f", {armed}" if armed else "",
                "; ".join(r.fmt() for r in results),
            )
            if name in _CI_NARROW_DATA:
                self._ci_narrow_data(name, results, cells)
        # Narrow reads of live registers and of the HMAC message FIFO window.
        # Every one must complete; the _CI_LIVE_GRADED blocks must answer OKAY.
        targets = [(n, cfg.windows[n].watch[0]) for n in _CI_LIVE]
        targets += [(s.split("_REG_MAP")[0].lower(), sym(s)) for s in _CI_LIVE_EXTRA]
        live = []
        for name, reg in targets:
            for size, off in _CI_NARROW_SHAPES:
                req = CiReq(
                    "r",
                    reg + off,
                    size,
                    axi_id=rng.randrange(CI_ID_SPACE),
                    want_resp=RESP_OKAY if name in _CI_LIVE_GRADED else None,
                    want_data=lane(snaps[name][reg], reg + off, 1 << size)
                    if name == "abr"
                    else None,
                    label=name,
                )
                live.append(await bus.issue(req))
        fifo = sym("HMAC_MSG_FIFO_MEM_BASE_ADDR")
        req = CiReq(
            "r",
            fifo + 4 * rng.randrange(sym("HMAC_MSG_FIFO_MEM_SIZE") // 4),
            2,
            axi_id=rng.randrange(CI_ID_SPACE),
            label="hmac-msg-fifo",
        )
        live.append(await bus.issue(req))
        self._ci_issue_ctl("CTRL-CI-NARROW-ISSUE", "live", live)
        for r in live:
            chk = {"csrng": "CHK-REFUSE-DUT-READ", "edn": "CHK-REFUSE-DUT-READ"}.get(r.req.label)
            if r.req.label in _CI_LIVE_GRADED:
                chk = "CHK-CI-NARROW-LIVE"
            self.logger.info("INFO-CI-NARROW-LIVE LOG: %s%s", r.fmt(), f" chk={chk}" if chk else "")
        stuck = [r.fmt() for r in live if r.timed_out]
        self._grade(
            not stuck,
            "CHK-CI-COMPLETE",
            f"{len(live)} narrow live-register and message-FIFO reads, {len(stuck)} without a "
            f"response: {'; '.join(stuck) or 'none'}",
            False,
        )
        rows = [r for r in live if r.req.label in _CI_LIVE_GRADED]
        bad = [f for r in rows if (f := r.fail())]
        n_want = len(_CI_LIVE_GRADED) * len(_CI_NARROW_SHAPES)
        self._grade(
            len(rows) == n_want and not bad,
            "CHK-CI-NARROW-LIVE",
            f"{len(rows)}/{n_want} narrow reads inside a register of {', '.join(_CI_LIVE_GRADED)} "
            f"expected OKAY, and from ABR the addressed register bytes; mismatches: "
            f"{'; '.join(bad) or 'none'}; {'; '.join(r.fmt() for r in rows)}",
            False,
        )

    def _ci_alias_byte(self, win, snap: dict[int, int], rng: SepSeededRng) -> tuple[CiReq, str]:
        """Byte write to lane 0 of a dead word that aliases ``_CI_ALIAS_REG``.

        The byte is the held one inverted, so a refused write that still stores
        its strobed lane moves the register. Returns the request and the
        register text of the log lines.
        """
        reg, reg_name = _CI_ALIAS_REG[win.name]
        held = snap.get(reg)
        bits = 0 if held is None or reg in win.hw_updating else byte_store_bits(reg, held)
        text = (
            f"lane-0 write aliases {reg_name} +0x{reg - win.base:x} held={_h32(held)} "
            f"store_bits=0x{bits:02x}"
        )
        if not bits:
            msg = f"CTRL-CI-NARROW-ISSUE FAIL: CTRL-MISSING {win.name} {text}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-CI-NARROW-ISSUE PASS: %s %s", win.name, text)
        words = alias_words(win, reg, _CI_ALIAS_STEP.get(win.name, extent_step(win)))
        addr = words[rng.randrange(len(words))]
        cell, _data = self._ci_window_expect(win, addr, "w", 0)
        want = cell if cell == RESP_SLVERR else None
        axi_id = rng.randrange(CI_ID_SPACE)
        return CiReq("w", addr, 0, ~held & 0xFF, axi_id, want, None, win.name), text

    def _ci_narrow_data(self, name: str, results: list, cells: list) -> None:
        """CHK-CI-NARROW-DEAD-DATA on the reads of window ``name`` with an SLVERR cell."""
        rows = [
            (r, want)
            for r, (cell, want) in zip(results, cells, strict=True)
            if r.req.op == "r" and cell == RESP_SLVERR
        ]
        if name != "abr":
            assert len(rows) == len(_CI_NARROW_SHAPES), (
                f"CTRL-MISSING CI-NARROW-DEAD-DATA: {name} graded {len(rows)} read(s), "
                f"expected {len(_CI_NARROW_SHAPES)}"
            )
        elif not rows:
            self.logger.info("INFO-CI-NARROW-DEAD: abr read data graded=0, no word in the ABR page")
            return
        text = [
            f"{r.fmt()} expected 0x{want:0{2 * r.req.nbytes}x} (0xBADCAB1E lanes)"
            for r, want in rows
        ]
        fails = [t for t, (r, want) in zip(text, rows, strict=True) if r.data != want]
        self._ci_raise("CHK-CI-NARROW-DEAD-DATA", fails, f"{name} narrow read(s) with wrong data")
        self.logger.info(
            "CHK-CI-NARROW-DEAD-DATA PASS: %s graded=%d %s", name, len(rows), "; ".join(text)
        )

    async def _ci_wstrb(
        self, bus: SepCryptoIcBus, cfg: SepDeadspaceCfg, dead: SepDeadspace, snaps: dict
    ) -> None:
        """CTRL-CI-WSTRB / CHK-CI-WSTRB-FULL / CHK-CI-WSTRB: the DRBG lane adapter
        forwards a full-lane write and refuses a sub-word write."""

        async def prime(name: str, addr: int, mask: int, shape: str) -> None:
            await dead._access(SepAxiOp.WRITE, addr, wdata=mask)
            presp, primed, pto = await dead._access(SepAxiOp.READ, addr)
            if pto or presp != RESP_OKAY or primed & mask != mask:
                msg = (
                    f"CTRL-CI-WSTRB FAIL: CTRL-MISSING {name} INTR_ENABLE wrote 0x{mask:08x}, "
                    f"read 0x{primed:08x} resp={presp} before {shape}"
                )
                self.logger.error(msg)
                raise AssertionError(msg)
            self.logger.info("CTRL-CI-WSTRB seen: %s primed 0x%08x before %s", name, primed, shape)

        async def watched_write(name: str, req: CiReq) -> tuple:
            """One write with the adapter probes sampled on each cycle of the access."""
            lane_probe = next(d for d in DUT_LANES if d.name == name)
            fwd = FwdWatch(lane_probe.fwd_signal).start()
            port = PortWatch(lane_probe.port_signal).start()
            w_task = cocotb.start_soon(_capture_w("m_axi"))
            res = await bus.issue(req)
            fwd = await fwd.stop()
            port = port.halt()
            wstrb = take_handshake(w_task)
            self._ci_issue_ctl("CTRL-CI-WSTRB", req.label, [res])
            want = axi_lane_strobe(req.addr, req.nbytes)
            line = (
                f"{req.fmt()} m_axi WSTRB={wstrb if wstrb is None else hex(wstrb)} "
                f"expected 0x{want:02x}; drbg_{name}_axil_chan_o {port.describe()}, expected AW "
                f"and W; drbg_{name}_fwd_o {fwd.describe()}"
            )
            # The watches sample POST_RESP_CYCLES after the response, so a larger count
            # shows samples during the access.
            if (
                wstrb != want
                or port.bits & (AW_VALID | W_VALID) != AW_VALID | W_VALID
                or port.unknown
                or min(fwd.cycles, port.cycles) <= POST_RESP_CYCLES
            ):
                msg = f"CTRL-CI-WSTRB FAIL: CTRL-MISSING {line}"
                self.logger.error(msg)
                raise AssertionError(msg)
            self.logger.info("CTRL-CI-WSTRB seen: %s", line)
            return res, fwd

        for name, ip in _CI_INTR_ENABLE.items():
            addr = cfg.windows[name].base + dict(ot_reg_offsets(ip))["INTR_ENABLE"]
            mask = word_rw_mask(addr)
            before = snaps[name][addr]
            if not mask & 0xFF:
                msg = f"CTRL-CI-WSTRB FAIL: CTRL-MISSING {name} INTR_ENABLE has no read-write bit in lane 0"
                self.logger.error(msg)
                raise AssertionError(msg)
            await prime(name, addr, mask, "the full-lane write")
            res, fwd = await watched_write(
                name, CiReq("w", addr, 2, 0, 0, None, None, f"{name}-intr-enable-full")
            )
            rresp, got, rto = await dead._access(SepAxiOp.READ, addr)
            self._grade(
                not res.timed_out
                and res.resp == RESP_OKAY
                and not rto
                and rresp == RESP_OKAY
                and got & mask == 0,
                "CHK-CI-WSTRB-FULL",
                f"{res.fmt()} requested WSTRB 0x{0xF0 if addr & 4 else 0x0F:02x} expected OKAY; "
                f"read-back 0x{got:08x} resp={rresp}: read-write bits 0x{got & mask:08x} "
                "expected 0x00000000",
                False,
            )
            live = (
                f"{name} full-lane write drbg_{name}_fwd_o {fwd.describe()}, "
                f"expected 0b{FWD_WRITE:02b}, 0 X/Z"
            )
            if fwd.bits != FWD_WRITE or fwd.unknown:
                msg = f"CTRL-CI-WSTRB FAIL: CTRL-MISSING {live}"
                self.logger.error(msg)
                raise AssertionError(msg)
            self.logger.info("CTRL-CI-WSTRB seen: %s", live)
            for size, off in _CI_WSTRB_SHAPES:
                await prime(name, addr, mask, f"size={size} off={off}")
                strobed = ((1 << (8 << size)) - 1) << (8 * off)
                res, fwd = await watched_write(
                    name, CiReq("w", addr + off, size, 0, 0, None, None, f"{name}-intr-enable")
                )
                rresp, got, rto = await dead._access(SepAxiOp.READ, addr)
                self.logger.info(
                    "INFO-CI-WSTRB LOG: %s strobed lanes read 0x%08x chk=CHK-CI-WSTRB",
                    res.fmt(),
                    got & strobed,
                )
                self._grade(
                    not res.timed_out
                    and res.resp == RESP_SLVERR
                    and not rto
                    and rresp == RESP_OKAY
                    and got & mask == mask
                    and fwd.bits == 0
                    and fwd.unknown == 0,
                    "CHK-CI-WSTRB",
                    f"{res.fmt()} expected SLVERR; drbg_{name}_fwd_o {fwd.describe()} "
                    f"expected 0b00, 0 X/Z; read-back 0x{got:08x} resp={rresp}: "
                    f"read-write bits 0x{got & mask:08x} expected 0x{mask:08x}",
                    False,
                )
            await dead._access(SepAxiOp.WRITE, addr, wdata=before)

    # ------------------------------------------------------------------
    # TRNG window passthrough (bench TRNG responder on the AXI-Lite port).
    # ------------------------------------------------------------------
    async def _ci_lsu(self, op: str, addr: int, wdata: int, axi_id: int, want: int) -> tuple:
        """One CPU-LSU-shaped access with AxID ``axi_id``; returns code, data, RID/BID."""
        is_rd = op == "r"
        mon = self.env.axi_monitor
        if want == RESP_DECERR:
            mon.arm_expected_decerr(1)
        seq = SepAxiAccessSeq(
            f"ci_id{axi_id}_{op}_0x{addr:08x}",
            op=SepAxiOp.READ if is_rd else SepAxiOp.WRITE,
            addr=addr,
            wdata=wdata,
            length=4,
            size=2,
            axi_id=axi_id,
            expect_error=want != RESP_OKAY,
            prot=0b001,
            user=SEP_SOURCE_ID,
            attrs=lsu_attrs(addr, 2, write=not is_rd),
        )
        await self.start_seq(seq)
        if want == RESP_DECERR and (seq.timed_out or seq.resp_code != RESP_DECERR):
            mon.release_expected_decerr(1)
        code = -1 if seq.timed_out else seq.resp_code
        return code, (seq.rdata & 0xFFFF_FFFF) if is_rd else None, seq.resp_id

    async def _ci_lsu_id(self, cfg: SepDeadspaceCfg, dead: SepDeadspace, snaps: dict) -> None:
        """CHK-CI-ID: LSU accesses on every 3-bit AxID, in a seeded order, to three crypto ports.

        A Reserved-row word after OTBN (the decode-error slave), a word of the
        lifecycle dead span, a past-extent word of the lifecycle row that aliases
        ``DEMOTE_1`` and the KM mailbox ``SEP_IRQ_ENABLE`` each take a write and
        a read per ID. The dead writes carry all ones, which sets a lifecycle
        write-1-to-set bit when a refused write still stores. Each answer
        carries the issued ID (IHI 0022 A5.2: RID and BID match the ARID and
        AWID of the transaction), the memory-map code and word of the cell, and
        for the KM mailbox OKAY with the value just written.
        """
        rng = SepSeededRng(cfg.seed ^ _CI_ATTR_SALT ^ 0x4944)
        ids = list(_CI_LSU_IDS)
        for k in range(len(ids) - 1, 0, -1):
            j = rng.randrange(k + 1)
            ids[k], ids[j] = ids[j], ids[k]
        life = cfg.windows["lifecycle"]
        hole = _CI_HOLE + 4 * rng.randrange(_CI_HOLE_WORDS)
        dword = 4 * rng.randrange(miss_lo(life) // 4, life.dead_hi // 4)
        words = alias_words(life, _CI_ALIAS_REG["lifecycle"][0], extent_step(life))
        alias = words[SepSeededRng(cfg.seed ^ _CI_ALIAS_SALT ^ 0x4944).randrange(len(words))]
        km, km_mask = _CI_RW["km"]
        code, km_snap, _rid = await self._ci_lsu("r", km, 0, 0, RESP_OKAY)
        if code != RESP_OKAY:
            self._ci_raise(
                "CHK-CI-ID", [f"km snapshot read resp={_rname(code)}"], "snapshot finding"
            )
        fails, lines = [], []
        prev = km_snap & km_mask
        for axi_id in ids:
            v = prev
            while v == prev:
                v = rng.getrandbits(32) & km_mask
            prev = v
            plan = []
            for name, addr in (("hole", hole), ("lifecycle", dword), ("lifecycle-alias", alias)):
                for op in ("w", "r"):
                    cell = expected_unbacked(addr, op)
                    plan.append((name, op, addr, cell.resp, cell.rdata, WRITE_PATTERNS[0]))
            plan += [("km", "w", km, RESP_OKAY, None, v), ("km", "r", km, RESP_OKAY, v, 0)]
            for name, op, addr, want, want_rd, wdata in plan:
                code, rd, rid = await self._ci_lsu(op, addr, wdata, axi_id, want)
                got = rd & km_mask if name == "km" and rd is not None else rd
                line = (
                    f"{name} {op} 0x{addr:08x} id={axi_id} resp_id={rid} resp={_rname(code)} "
                    f"expected {_rname(want)}"
                    + (
                        f" wdata={_h32(wdata)}"
                        if op == "w"
                        else f" rdata={_h32(rd)} expected {_h32(want_rd)}"
                    )
                )
                lines.append(line)
                if rid != axi_id or code != want or (op == "r" and got != want_rd):
                    fails.append(line)
        fails += await dead.changed_registers(life, snaps["lifecycle"], "LSU id lifecycle")
        await self._ci_lsu("w", km, km_snap, 0, RESP_OKAY)
        self._ci_raise("CHK-CI-ID", fails, "ID finding(s)")
        self.logger.info(
            "CHK-CI-ID PASS: %d LSU accesses on IDs %s answered on the issued ID with the "
            "memory-map cell or the written value, no lifecycle register moved: %s",
            len(lines),
            ids,
            "; ".join(lines),
        )

    async def _ci_attr(self, bus: SepCryptoIcBus, cfg: SepDeadspaceCfg) -> None:
        """CHK-CI-ATTR: m_axi accesses with drawn AxLOCK, AxCACHE, AxQOS, AxREGION, AxPROT.

        Every target behind the crypto interconnect is an AXI4-Lite endpoint
        (``hw/sys/sep/doc/crypto.adoc:86-90``; the KM mailbox SEP port,
        ``hw/ip/key_manager/doc/architecture.adoc:258``), and AXI4-Lite has no
        exclusive access (IHI 0022 B1.1), so an access with AxLOCK 1 answers
        OKAY, never EXOKAY, and a write lands (A7.2.5). The attributes carry no
        other meaning there. AxPROT[1] stays 1: inbound-filter entry 0 matches
        non-secure traffic only (``hw/ip/axi_filter/doc/index.adoc:57-60``).
        """
        rng = SepSeededRng(cfg.seed ^ _CI_ATTR_SALT)
        v = {
            "lock": rng.getrandbits(1),
            "qos": rng.getrandbits(4),
            "region": rng.getrandbits(4),
            # AxCACHE[3:2] needs AxCACHE[1] (IHI 0022 A4.4), so the drawn value
            # is 0b111x and its inverse 0b000x.
            "cache": 0b1110 | rng.getrandbits(1),
        }
        prot_v = 0b010 | (rng.getrandbits(1) << 2) | rng.getrandbits(1)
        steps = (
            (v, prot_v),
            ({k: (~x) & (1 if k == "lock" else 0xF) for k, x in v.items()}, prot_v ^ 0b101),
            ({k: 0 for k in v}, 0b010),
        )
        regs = {**_CI_RW, "aes": _CI_AES_AUX}
        snap = {}
        for name, (addr, _mask) in regs.items():
            r = await bus.issue(CiReq("r", addr, 2, label=f"{name}-snap"))
            if r.timed_out or r.resp != RESP_OKAY:
                self._ci_raise("CHK-CI-ATTR", [f"snapshot {r.fmt()}"], "snapshot finding(s)")
            snap[name] = r.data
        trng = cfg.windows["trng"]
        tw = trng.base
        t_wresp, _ = self._ci_window_expect(trng, tw, "w", 2)
        t_rresp, t_rdata = self._ci_window_expect(trng, tw, "r", 2)
        last = {n: snap[n] & m for n, (_a, m) in regs.items()}
        results, fails, landed = [], [], []
        for attrs, prot in steps:
            kw = {"prot": prot, "attrs": dict(attrs)}
            reqs = []
            for name, (addr, mask) in _CI_RW.items():
                w = last[name]
                while w == last[name]:
                    w = rng.getrandbits(32) & mask
                last[name] = w
                reqs.append(CiReq("w", addr, 2, w, 0, RESP_OKAY, label=name, **kw))
            last["aes"] ^= _CI_AES_AUX_BIT
            reqs += [
                CiReq("w", _CI_AES_AUX[0], 2, last["aes"], 0, RESP_OKAY, label=label, **kw)
                for label in ("aes-first", "aes")
            ]
            reqs.append(CiReq("w", tw, 2, 0, 0, t_wresp, label="trng", **kw))
            for name in _CI_ATTR_READS:
                addr, mask = _CI_RW[name]
                reqs.append(CiReq("r", addr, 2, 0, 0, RESP_OKAY, label=name, **kw))
            reqs.append(CiReq("r", tw, 2, 0, 0, t_rresp, t_rdata, label="trng", **kw))
            for req in reqs:
                res = await bus.issue(req)
                results.append(res)
                bad = res.fail()
                if not bad and req.op == "r" and req.label in _CI_RW:
                    mask = _CI_RW[req.label][1]
                    if res.data is None or res.data & mask != last[req.label]:
                        bad = (
                            f"{res.fmt()} expected 0x{last[req.label]:08x} under mask 0x{mask:08x}"
                        )
                if not bad and req.op == "w" and req.label in regs:
                    chk = await bus.issue(CiReq("r", req.addr, 2, label=f"{req.label}-landed"))
                    mask = regs[req.label][1]
                    landed.append(f"{req.label}={_h32(chk.data)}")
                    if (
                        chk.timed_out
                        or chk.resp != RESP_OKAY
                        or (chk.data or 0) & mask != req.wdata
                    ):
                        bad = f"{res.fmt()} did not land: readback {chk.fmt()}"
                if bad:
                    fails.append(bad)
        for name, addr in [(n, a) for n, (a, _m) in regs.items()] + [("aes", _CI_AES_AUX[0])]:
            await bus.issue(CiReq("w", addr, 2, snap[name], 0, label=f"{name}-restore"))
        self._ci_issue_ctl("CTRL-CI-ATTR-ISSUE", "attribute-step", results)
        self._ci_raise("CHK-CI-ATTR", fails, "attribute finding(s)")
        self.logger.info(
            "CHK-CI-ATTR PASS: %d m_axi accesses in three attribute steps (drawn, inverse, "
            "zero) answered OKAY (DECERR in TRNG), never EXOKAY, every register write landed "
            "(AES as an equal pair; read back %s) and every register read returned the last "
            "written value: %s",
            len(results),
            " ".join(landed),
            "; ".join(r.fmt() for r in results),
        )

    async def _ci_wide(self, bus: SepCryptoIcBus, cfg: SepDeadspaceCfg, dead: SepDeadspace) -> None:
        """CHK-CI-WIDE-NONMOD: a 64-bit AxCACHE 0 single beat is two 32-bit register accesses.

        Each register block behind a 64-to-32 narrowing takes a single beat
        wider than its registers as two 32-bit accesses, and marks it
        modifiable to do so (``hw/sys/sep/doc/crypto.adoc``,
        ``watchdog.adoc``, ``dma.adoc``, ``spi.adoc``,
        ``hw/ip/efuse/doc/architecture.adoc``). The CPU-LSU master is the
        independent path: it reads each word after the m_axi write and loads
        the words the m_axi read must return.
        """
        rng = SepSeededRng(cfg.seed ^ _CI_WIDE_SALT)
        kw = {"prot": _CI_WIDE_PROT, "attrs": {"cache": 0}}
        results = []
        n_reads = n_loads = 0

        async def lsu_read(addr: int, what: str) -> int:
            nonlocal n_reads
            resp, data, timed_out = await dead._access(SepAxiOp.READ, addr)
            if timed_out or resp != RESP_OKAY:
                msg = (
                    f"CTRL-CI-WIDE-LSU FAIL: CTRL-MISSING LSU {what} read 0x{addr:08x} "
                    f"resp={resp} timed_out={timed_out}"
                )
                self.logger.error(msg)
                raise AssertionError(msg)
            n_reads += 1
            return data

        for label, lo in _CI_WIDE_PAIRS:
            masks = (word_rw_mask(lo), word_rw_mask(lo + 4))
            held = [await lsu_read(lo + 4 * k, f"{label} held") for k in (0, 1)]
            words = self._ci_wide_words(rng, masks, held)
            res = await bus.issue(
                CiReq(
                    "w",
                    lo,
                    3,
                    (words[1] << 32) | words[0],
                    0,
                    RESP_OKAY,
                    None,
                    f"{label}-wide-w",
                    **kw,
                )
            )
            results.append(res)
            got = [await lsu_read(lo + 4 * k, f"{label} landed") for k in (0, 1)]
            landed = [g & m for g, m in zip(got, masks)]
            self._grade(
                not res.fail() and landed == list(words),
                "CHK-CI-WIDE-NONMOD",
                f"{res.fmt()} LSU read-back lo=0x{got[0]:08x} hi=0x{got[1]:08x} under masks "
                f"0x{masks[0]:08x}/0x{masks[1]:08x}, expected OKAY and lo=0x{words[0]:08x} "
                f"hi=0x{words[1]:08x}",
                False,
            )
            # Each register changes between the two reads, so each half is nonzero in
            # at least one of them, a one-bit register included.
            prev = words
            for _ in range(2):
                loaded = self._ci_wide_words(rng, masks, prev)
                for k in (0, 1):
                    await dead._access(SepAxiOp.WRITE, lo + 4 * k, wdata=loaded[k])
                check = [await lsu_read(lo + 4 * k, f"{label} loaded") & masks[k] for k in (0, 1)]
                if check != list(loaded):
                    msg = (
                        f"CTRL-CI-WIDE-LSU FAIL: CTRL-MISSING {label} LSU load read "
                        f"0x{check[0]:08x}/0x{check[1]:08x}, wrote 0x{loaded[0]:08x}/0x{loaded[1]:08x}"
                    )
                    self.logger.error(msg)
                    raise AssertionError(msg)
                n_loads += len(check)
                res = await bus.issue(
                    CiReq("r", lo, 3, 0, 0, RESP_OKAY, None, f"{label}-wide-r", **kw)
                )
                results.append(res)
                data = 0 if res.data is None else res.data
                halves = [data & masks[0], (data >> 32) & masks[1]]
                self._grade(
                    not res.fail() and halves == list(loaded),
                    "CHK-CI-WIDE-NONMOD",
                    f"{res.fmt()} halves under masks lo=0x{halves[0]:08x} hi=0x{halves[1]:08x}, "
                    f"expected OKAY and lo=0x{loaded[0]:08x} hi=0x{loaded[1]:08x} (LSU-loaded)",
                    False,
                )
                prev = loaded
            for k in (0, 1):
                await dead._access(SepAxiOp.WRITE, lo + 4 * k, wdata=held[k])
        self.logger.info(
            "CTRL-CI-WIDE-LSU PASS: %d register pair(s): %d LSU reads answered OKAY, %d LSU loads "
            "read back as written, every pair admitted two distinguishable drawn words",
            len(_CI_WIDE_PAIRS),
            n_reads,
            n_loads,
        )
        self._ci_issue_ctl("CTRL-CI-WIDE-ISSUE", "64-bit AxCACHE 0", results)

    @staticmethod
    def _ci_wide_words(rng: SepSeededRng, masks: tuple[int, int], prev) -> tuple[int, int]:
        """Two words under ``masks`` that each differ from ``prev`` and from the
        other word seen through the other register's mask."""
        for _ in range(1024):
            w = tuple(rng.getrandbits(32) & m for m in masks)
            if (
                w[0] != prev[0] & masks[0]
                and w[1] != prev[1] & masks[1]
                and w[0] != w[1] & masks[0]
                and w[1] != w[0] & masks[1]
            ):
                return w
        raise AssertionError(
            f"CTRL-CI-WIDE-LSU FAIL: CTRL-MISSING no distinguishable word pair under masks "
            f"0x{masks[0]:08x}/0x{masks[1]:08x}"
        )

    def _trng_drive_idle(self) -> None:
        """Drive every responder input to 0 (responder off, OKAY, data 0)."""
        top = cocotb.top
        top.ext_trng_axil_rsp_en_i.value = 0
        top.ext_trng_axil_rsp_bresp_i.value = 0
        top.ext_trng_axil_rsp_rresp_i.value = 0
        top.ext_trng_axil_rsp_rdata_i.value = 0
        # Burst records whose port window is still open: (record, tap marks).
        self._trng_open: list[tuple[dict, dict]] = []
        self._trng_b = [RESP_OKAY] * _TRNG_SLOTS
        self._trng_r = [RESP_OKAY] * _TRNG_SLOTS
        self._trng_d = [0] * _TRNG_SLOTS

    def _trng_load(
        self, op: SepAxiOp, codes: tuple[int, ...], words: tuple[int, ...] = ()
    ) -> tuple[int, list[int], list[int]]:
        """Set the codes of the next port handshakes of ``op``.

        Returns the first slot and the code and data sequence that the next
        eight handshakes of that channel answer.
        """
        top = cocotb.top
        if len(codes) > _TRNG_SLOTS:
            raise ValueError(f"{len(codes)} codes exceed the {_TRNG_SLOTS} responder slots")
        if op is SepAxiOp.WRITE:
            first = self.rd_known(top.ext_trng_axil_rsp_bcnt_o) % _TRNG_SLOTS
            for k, c in enumerate(codes):
                self._trng_b[(first + k) % _TRNG_SLOTS] = c
            top.ext_trng_axil_rsp_bresp_i.value = sum(
                c << (2 * k) for k, c in enumerate(self._trng_b)
            )
            seq_c = [self._trng_b[(first + k) % _TRNG_SLOTS] for k in range(_TRNG_SLOTS)]
            return first, seq_c, [0] * _TRNG_SLOTS
        first = self.rd_known(top.ext_trng_axil_rsp_rcnt_o) % _TRNG_SLOTS
        for k, c in enumerate(codes):
            slot = (first + k) % _TRNG_SLOTS
            self._trng_r[slot] = c
            self._trng_d[slot] = words[k] if k < len(words) else 0
        top.ext_trng_axil_rsp_rresp_i.value = sum(c << (2 * k) for k, c in enumerate(self._trng_r))
        top.ext_trng_axil_rsp_rdata_i.value = sum(w << (32 * k) for k, w in enumerate(self._trng_d))
        seq_c = [self._trng_r[(first + k) % _TRNG_SLOTS] for k in range(_TRNG_SLOTS)]
        seq_d = [self._trng_d[(first + k) % _TRNG_SLOTS] for k in range(_TRNG_SLOTS)]
        return first, seq_c, seq_d

    async def _trng_access(
        self,
        leg: str,
        op: SepAxiOp,
        addr: int,
        *,
        size: int,
        codes: tuple[int, ...],
        words: tuple[int, ...] = (),
        wdata: int = 0,
        beats: int = 1,
        lsu_shape: bool = False,
    ) -> dict:
        """One access to the TRNG window; returns the initiator and port record.

        ``lsu_shape`` gives a single-beat access the attributes of a CPU LSU access
        to an ``mrac`` side-effect region: AxPROT 0b001, SEP's source ID in AxUSER,
        AxCACHE 0 and AxREGION addr[31:28] (hw/sys/sep/doc/cpu.adoc:48-49, 78-91,
        123-127). AxQOS 0 and AxLOCK 0 are bench shaping (``lsu_attrs``).

        The port record of a burst stays open until the next access is issued,
        which closes it (``sealed``) before its own mark; the record of a
        single access closes ``_TRNG_SETTLE_CYCLES`` after it completes.
        """
        self._trng_seal()
        first, drive_c, drive_d = self._trng_load(op, codes, words)
        mon = self.env.axi_monitor
        marks = {n: t.mark() for n, t in self.trng_taps.items()}
        is_rd = op is SepAxiOp.READ
        # Every initiator response beat may be DECERR; credit each one and
        # hand back what the fabric did not use. The checks below grade the code.
        n_resp = beats if is_rd else 1
        mon.arm_expected_decerr(n_resp)
        if is_rd and beats > 1:
            mon.start_beat_capture()
        kw = {"allow_ungraded_read_resp": True} if is_rd else {"allow_unverified_write_resp": True}
        if lsu_shape:
            assert beats == 1 and size <= 2, (
                "an LSU side-effect access is one beat of 4 bytes or less"
            )
            kw.update(
                prot=0b001,
                user=SEP_SOURCE_ID,
                attrs=lsu_attrs(addr, size, write=not is_rd),
            )
        seq = SepAxiAccessSeq(
            f"trng_{leg}_0x{addr:08x}",
            op=op,
            addr=addr,
            wdata=wdata,
            length=(1 << size) * beats,
            size=size,
            **kw,
        )
        await self.start_seq(seq)
        beat_resps: list[int | None] | None = None
        if is_rd and beats > 1:
            captured = mon.take_beat_capture()
            usable = len(captured) == beats and all(r is not None for r in captured)
            beat_resps = list(captured) if usable else []
            used = (
                sum(1 for r in captured if r == RESP_DECERR)
                if usable
                else sum(1 for r in seq.resp_list if r == RESP_DECERR)
            )
        else:
            used = 1 if (not seq.timed_out and seq.resp_code == RESP_DECERR) else 0
        if n_resp > used:
            mon.release_expected_decerr(n_resp - used)
        if beats == 1:
            await ClockCycles(cocotb.top.clk_i, _TRNG_SETTLE_CYCLES)
        c = {
            "leg": leg,
            "op": op,
            "d": "r" if is_rd else "w",
            "addr": addr,
            "size": size,
            "beats": beats,
            "codes": codes,
            "first": first,
            "drive_c": drive_c,
            "drive_d": drive_d,
            "resp": -1 if seq.timed_out else seq.resp_code,
            "resp_list": list(seq.resp_list),
            "rdata": seq.rdata,
            "timed_out": seq.timed_out,
            "beat_resps": beat_resps,
            "sealed": beats == 1,
        }
        self._trng_fill(c, marks)
        if beats > 1:
            self._trng_open.append((c, marks))
        return c

    def _trng_fill(self, c: dict, marks: dict) -> None:
        """Set the port record of ``c``: every tap handshake since ``marks``."""
        req = self.trng_taps["PR-TRNG"].since(marks["PR-TRNG"])
        rsp = self.trng_taps["PR-TRNG-RSP"].since(marks["PR-TRNG-RSP"])
        is_rd = c["d"] == "r"
        c["req"] = req
        c["rsp"] = rsp
        c["addr_beats"] = [b for b in req if b.ch == ("ar" if is_rd else "aw")]
        c["w_beats"] = [b for b in req if b.ch == "w"]
        c["rep"] = [b for b in rsp if b.ch == ("r" if is_rd else "b")]

    def _trng_seal(self) -> None:
        """Close the port record of every open burst at the issue of the next access."""
        for c, marks in self._trng_open:
            self._trng_fill(c, marks)
            c["sealed"] = True
        self._trng_open = []

    @staticmethod
    def _trng_tag(c: dict) -> str:
        return (
            f"leg={c['leg']} op={c['d']} addr=0x{c['addr']:08x} size={c['size']} beats={c['beats']}"
        )

    @staticmethod
    def _trng_rdata(beat) -> str:
        data = beat.fields.get("data")
        return "X" if data is None else f"0x{data:08x}"

    @staticmethod
    def _trng_port_fmt(c: dict) -> str:
        return "; ".join(b.fmt() for b in c["req"] + c["rsp"]) or "none"

    def _trng_ctl(self, c: dict, fails: list[str]) -> None:
        """CTRL-TRNG-RSP-DRIVE: each port reply beat carries the code set for it."""
        for k, b in enumerate(c["rep"]):
            slot = (c["first"] + k) % _TRNG_SLOTS
            want_c = c["drive_c"][k % _TRNG_SLOTS]
            want_d = c["drive_d"][k % _TRNG_SLOTS] if c["d"] == "r" else None
            got_d = b.fields.get("data") if c["d"] == "r" else None
            self.logger.info(
                "CTRL-TRNG-RSP-DRIVE LOG: %s ch=%s k=%d slot=%d set=%s port=%s set_data=%s "
                "port_data=%s",
                self._trng_tag(c),
                b.ch,
                k,
                slot,
                _rname(want_c),
                _rname(b.resp),
                "na" if want_d is None else f"0x{want_d:08x}",
                "na" if want_d is None else ("X" if got_d is None else f"0x{got_d:08x}"),
            )
            if b.resp != want_c or (want_d is not None and got_d != want_d):
                fails.append(
                    f"{self._trng_tag(c)} port reply k={k} {b.fmt()}; the responder was set "
                    f"to resp={_rname(want_c)}"
                    + ("" if want_d is None else f" data=0x{want_d:08x}")
                )

    def _trng_raise(self, chk: str, fails: list[str], what: str) -> None:
        for line in fails:
            self.logger.error("%s FAIL: %s", chk, line)
        if fails:
            raise AssertionError(f"{chk} FAIL: {len(fails)} {what}")

    def _chk_reply(self, c: dict, port_codes: dict[str, set[int]]) -> list[str]:
        """CHK-TRNG-REPLY of one single-beat access; logs its PASS line."""
        tag = self._trng_tag(c)
        n_addr, n_w, n_rep = len(c["addr_beats"]), len(c["w_beats"]), len(c["rep"])
        want_w = 0 if c["d"] == "r" else 1
        own = ("ar", "r") if c["d"] == "r" else ("aw", "w", "b")
        other = [b for b in c["req"] + c["rsp"] if b.ch not in own]
        if c["timed_out"]:
            return [f"{tag} timed out; port: {self._trng_port_fmt(c)}"]
        if n_addr != 1 or n_w != want_w or n_rep != 1 or other:
            return [
                f"{tag} port addr_beats={n_addr} w_beats={n_w} reply_beats={n_rep} "
                f"other_beats={len(other)}, expected 1/{want_w}/1/0: {self._trng_port_fmt(c)}"
            ]
        rep = c["rep"][0]
        if rep.resp is None:
            return [f"{tag} port reply carries X/Z: {rep.fmt()}"]
        port_addr = c["addr_beats"][0].addr
        self.logger.info(
            "INFO-TRNG-PORT-ADDR: %s port address bits above the window offset=%s",
            tag,
            "X" if port_addr is None else f"0x{port_addr & ~_TRNG_OFF_MASK:08x}",
        )
        want_off = c["addr"] & _TRNG_OFF_MASK
        port_off = None if port_addr is None else port_addr & _TRNG_OFF_MASK
        if port_off != want_off:
            return [
                f"{tag} port offset="
                + ("X" if port_off is None else f"0x{port_off:03x}")
                + f" issued offset=0x{want_off:03x}; smu-sep.adoc: SEP forwards every access "
                "and does not decode offsets inside the window"
            ]
        port_codes[c["d"]].add(rep.resp)
        if c["resp"] != rep.resp:
            return [
                f"{tag} driven={_rname(c['codes'][0])} port={_rname(rep.resp)} "
                f"init={_rname(c['resp'])}; smu-sep.adoc, port_table.adoc: the "
                "initiator receives the endpoint code"
            ]
        self.logger.info(
            "CHK-TRNG-REPLY PASS: %s driven=%s port=%s init=%s port_off=0x%03x issued_off=0x%03x "
            "port_addr_beats=%d port_beats=%d port_rdata=%s init_rdata=0x%016x",
            tag,
            _rname(c["codes"][0]),
            _rname(rep.resp),
            _rname(c["resp"]),
            port_off,
            want_off,
            n_addr,
            n_rep,
            self._trng_rdata(rep) if c["d"] == "r" else "na",
            c["rdata"],
        )
        return []

    @staticmethod
    def _reply_cover(port_codes: dict[str, set[int]]) -> list[str]:
        """Each direction answered OKAY, SLVERR and DECERR at the port."""
        return [
            f"op={d} port codes {sorted(_rname(x) for x in port_codes[d])} do not cover "
            "OKAY, SLVERR and DECERR"
            for d in ("r", "w")
            if port_codes[d] != set(_TRNG_CODES)
        ]

    def _chk_split(self, c: dict) -> list[str]:
        """CHK-TRNG-SPLIT-WR: two port writes, SLVERR then OKAY -> SLVERR."""
        tag = self._trng_tag(c)
        split_port = [b.resp for b in c["rep"]]
        if c["timed_out"]:
            return [f"{tag} timed out; port: {self._trng_port_fmt(c)}"]
        if (
            len(c["addr_beats"]) != 2
            or len(c["w_beats"]) != 2
            or split_port
            != [
                RESP_SLVERR,
                RESP_OKAY,
            ]
        ):
            return [
                f"{tag} port aw={len(c['addr_beats'])} w={len(c['w_beats'])} "
                f"b={[_rname(x) for x in split_port]}, expected two writes answered "
                f"SLVERR then OKAY: {self._trng_port_fmt(c)}"
            ]
        want_init = RESP_SLVERR
        if c["resp"] != want_init:
            return [
                f"{tag} port=[SLVERR,OKAY] init={_rname(c['resp'])} expected "
                f"{_rname(want_init)}; smu-sep.adoc: an "
                "earlier fragment erred and the last is OKAY, so the initiator receives SLVERR"
            ]
        self.logger.info(
            "CHK-TRNG-SPLIT-WR PASS: %s port_aw=%s port=[%s] init=%s",
            tag,
            ",".join("X" if b.addr is None else f"0x{b.addr:08x}" for b in c["addr_beats"]),
            ",".join(_rname(x) for x in split_port),
            _rname(c["resp"]),
        )
        return []

    def _chk_burst(self, c: dict) -> list[str]:
        """CHK-TRNG-BURST: DECERR on every beat, no handshake on the port from the
        burst issue until the next access is issued."""
        tag = self._trng_tag(c)
        if c["timed_out"]:
            return [f"{tag} timed out; port: {self._trng_port_fmt(c)}"]
        if not c["sealed"]:
            return [f"{tag} port record not closed by a later access"]
        fails: list[str] = []
        if c["req"] or c["rsp"]:
            fails.append(
                f"{tag} {len(c['req'])} request and {len(c['rsp'])} reply handshake(s) "
                f"reached the port before the next access was issued, expected 0: "
                f"{self._trng_port_fmt(c)}"
            )
        if c["d"] == "r":
            br = c["beat_resps"] or []
            if len(br) != c["beats"] or any(r != RESP_DECERR for r in br):
                fails.append(
                    f"{tag} per-beat RRESP {[_rname(r) for r in br]} (monitor), expected "
                    f"DECERR on all {c['beats']} beats"
                )
        elif c["resp"] != RESP_DECERR:
            fails.append(f"{tag} BRESP={_rname(c['resp'])}, expected DECERR")
        if not fails:
            self.logger.info(
                "CHK-TRNG-BURST PASS: %s answered %s with the port set to OKAY; port handshakes=%d "
                "from the burst issue to the next access issue",
                tag,
                "[" + ",".join(_rname(r) for r in c["beat_resps"] or []) + "]"
                if c["d"] == "r"
                else _rname(c["resp"]),
                len(c["req"]) + len(c["rsp"]),
            )
        return fails

    @staticmethod
    def _trng_edge_plan(rng: SepSeededRng, base: int) -> list[dict]:
        """First word, last word and one interior word, read and write.

        Each code answers once per direction, in a seeded order.
        """
        plan: list[dict] = []
        for op in (SepAxiOp.READ, SepAxiOp.WRITE):
            codes = list(_TRNG_CODES)
            rng.shuffle(codes)
            offs = (
                ("first", 0),
                ("last", _TRNG_SIZE - 4),
                ("interior", 4 * rng.randrange(1, _TRNG_SIZE // 4 - 1)),
            )
            for (pos, off), code in zip(offs, codes):
                plan.append(
                    {
                        "leg": f"fwd_{pos}_{_rname(code).lower()}",
                        "op": op,
                        "addr": base + off,
                        "size": 2,
                        "codes": (code,),
                        "words": (rng.getrandbits(32),),
                        "wdata": rng.getrandbits(32),
                    }
                )
        return plan

    async def _trng_passthrough(self, cfg: SepDeadspaceCfg) -> None:
        """Turn the bench TRNG responder on and grade the passthrough contract."""
        top = cocotb.top
        win = cfg.windows["trng"]
        span = win.window_end - win.base
        assert span == _TRNG_SIZE and win.base == _TRNG_BASE, (
            f"TRNG window 0x{win.base:08x} spans 0x{span:x} bytes, expected the "
            f"0x{_TRNG_SIZE:x}-byte aperture at 0x{_TRNG_BASE:08x}"
        )
        rng = SepSeededRng(cfg.seed ^ _TRNG_RNG_SALT)
        self.trng_taps = start_taps("PR-TRNG", "PR-TRNG-RSP")

        # Port idle: every access above has completed. Raise the enable once.
        top.ext_trng_axil_rsp_en_i.value = 1
        await ClockCycles(top.clk_i, _TRNG_EN_CYCLES)
        on = self.rd_known(top.ext_trng_axil_rsp_on_o)
        bcnt = self.rd_known(top.ext_trng_axil_rsp_bcnt_o)
        rcnt = self.rd_known(top.ext_trng_axil_rsp_rcnt_o)
        self.logger.info("CTRL-TRNG-RSP-DRIVE LOG: responder on=%d bcnt=%d rcnt=%d", on, bcnt, rcnt)
        assert on == 1 and bcnt == 0 and rcnt == 0, (
            f"CTRL-TRNG-RSP-DRIVE FAIL: responder on={on} bcnt={bcnt} rcnt={rcnt}; expected on=1 "
            "with both counts at 0 (the leaf runs with +sep_ext_trng_axil_responder)"
        )

        def word_addr() -> int:
            return win.base + 4 * rng.randrange(0, span // 4)

        def dword_addr() -> int:
            return win.base + 8 * rng.randrange(0, span // 8)

        # Single beats: every code on a read and on a write, in a seeded order.
        single = [(op, code) for op in (SepAxiOp.READ, SepAxiOp.WRITE) for code in _TRNG_CODES]
        rng.shuffle(single)
        singles = []
        for op, code in single:
            addr = word_addr()
            word = rng.getrandbits(32)
            singles.append(
                await self._trng_access(
                    f"single_{_rname(code).lower()}",
                    op,
                    addr,
                    size=2,
                    codes=(code,),
                    words=(word,),
                    wdata=rng.getrandbits(32),
                )
            )
        # Split write: the first fragment SLVERR, the last OKAY.
        split_spec = {
            "leg": "split_wr",
            "op": SepAxiOp.WRITE,
            "addr": dword_addr(),
            "size": 3,
            "codes": (RESP_SLVERR, RESP_OKAY),
            "wdata": rng.getrandbits(64),
        }
        split = await self._trng_access(**split_spec)
        # Bursts with the port set to answer OKAY, so a beat that reaches the
        # port answers OKAY and shows.
        n_beats = rng.choice((2, 4, 8))
        b_start = win.base + 4 * rng.randrange(0, (span - 4 * n_beats) // 4 + 1)
        burst_rd_spec = {
            "leg": "burst_rd",
            "op": SepAxiOp.READ,
            "addr": b_start,
            "size": 2,
            "codes": (RESP_OKAY,) * n_beats,
            "words": tuple(rng.getrandbits(32) for _ in range(n_beats)),
            "beats": n_beats,
        }
        burst_rd = await self._trng_access(**burst_rd_spec)
        burst_wr_spec = {
            "leg": "burst_wr",
            "op": SepAxiOp.WRITE,
            "addr": b_start,
            "size": 2,
            "codes": (RESP_OKAY,),
            "wdata": (1 << (32 * n_beats)) - 1,
            "beats": n_beats,
        }
        burst_wr = await self._trng_access(**burst_wr_spec)
        # Forwarded offsets: first word, last word and one interior word, from
        # their own stream so the draws above keep their values.
        edge_plan = self._trng_edge_plan(SepSeededRng(cfg.seed ^ _TRNG_FWD_SALT), win.base)
        edges = [await self._trng_access(**spec) for spec in edge_plan]

        graded = singles + edges + [split, burst_rd, burst_wr]
        ctl_fails: list[str] = []
        for c in graded:
            self._trng_ctl(c, ctl_fails)
        self._trng_raise("CTRL-TRNG-RSP-DRIVE", ctl_fails, "port reply beat(s) off the set code")
        self.logger.info(
            "CTRL-TRNG-RSP-DRIVE PASS: %d port reply beat(s) over %d access(es) carried the set "
            "code",
            sum(len(c["rep"]) for c in graded),
            len(graded),
        )

        # CHK-TRNG-REPLY: one port access at the issued offset, one reply beat,
        # initiator code = port code.
        reply_fails: list[str] = []
        port_codes: dict[str, set[int]] = {"r": set(), "w": set()}
        for c in singles + edges:
            reply_fails.extend(self._chk_reply(c, port_codes))
        reply_fails.extend(self._reply_cover(port_codes))
        self._trng_raise("CHK-TRNG-REPLY", reply_fails, "single-beat TRNG finding(s)")
        self.logger.info(
            "CHK-TRNG-REPLY PASS: %d single-beat accesses, %d of them at the first word, last "
            "word and an interior word; read and write each answered OKAY, SLVERR and DECERR "
            "at the port with one port access at the issued offset each, and the initiator "
            "received the port code every time",
            len(singles) + len(edges),
            len(edges),
        )

        self._trng_raise("CHK-TRNG-SPLIT-WR", self._chk_split(split), "split-write finding(s)")
        burst_fails = self._chk_burst(burst_rd) + self._chk_burst(burst_wr)
        self._trng_raise("CHK-TRNG-BURST", burst_fails, "TRNG burst finding(s)")
        await self._trng_rdata_b7(SepSeededRng(cfg.seed ^ _TRNG_B7_SALT), win.base)

        # One more graded instance of each sampled shape inside the FCOV window.
        await self._trng_window_pass([burst_rd_spec, burst_wr_spec, split_spec, *edge_plan])

        # INFO-TRNG-SPLIT-PREC: halves that differ in a way the spec does not resolve.
        wr_pair = rng.choice(_SPLIT_PREC_WR)
        rd_pair = rng.choice(_SPLIT_PREC_RD)
        obs = [
            await self._trng_access(
                "prec_wr",
                SepAxiOp.WRITE,
                dword_addr(),
                size=3,
                codes=wr_pair,
                wdata=rng.getrandbits(64),
            ),
            await self._trng_access(
                "prec_rd",
                SepAxiOp.READ,
                dword_addr(),
                size=3,
                codes=rd_pair,
                words=(rng.getrandbits(32), rng.getrandbits(32)),
            ),
        ]
        for c in obs:
            self.logger.info(
                "INFO-TRNG-SPLIT-PREC: %s driven=[%s] port=[%s] port_beats=%d init=%s",
                self._trng_tag(c),
                ",".join(_rname(x) for x in c["codes"]),
                ",".join(_rname(b.resp) for b in c["rep"]),
                len(c["rep"]),
                "TIMEOUT" if c["timed_out"] else _rname(c["resp"]),
            )
        obs_ctl: list[str] = []
        for c in obs:
            self._trng_ctl(c, obs_ctl)
        self._trng_raise("CTRL-TRNG-RSP-DRIVE", obs_ctl, "port reply beat(s) off the set code")
        await stop_taps(self.trng_taps)

    async def _trng_rdata_b7(self, rng: SepSeededRng, base: int) -> None:
        """Two OKAY reads whose port words carry bit 7 set, then clear."""
        words = (rng.getrandbits(32) | _TRNG_B7, rng.getrandbits(32) & ~_TRNG_B7)
        reads = []
        for k, word in enumerate(words):
            reads.append(
                await self._trng_access(
                    f"rdata_b7_{k}",
                    SepAxiOp.READ,
                    base + 4 * rng.randrange(0, _TRNG_SIZE // 4),
                    size=2,
                    codes=(RESP_OKAY,),
                    words=(word,),
                    lsu_shape=True,
                )
            )
        fails: list[str] = []
        for c in reads:
            self._trng_ctl(c, fails)
        self._trng_raise("CTRL-TRNG-RSP-DRIVE", fails, "port reply beat(s) off the set code")
        port_d = [c["rep"][0].fields.get("data") if len(c["rep"]) == 1 else None for c in reads]
        bits = [None if d is None else (d >> 7) & 1 for d in port_d]
        self.logger.info(
            "CTRL-TRNG-RDATA-B7 LOG: port words=[%s] bit7=%s",
            ", ".join("X" if d is None else f"0x{d:08x}" for d in port_d),
            bits,
        )
        assert bits == [1, 0], (
            f"CTRL-TRNG-RDATA-B7 FAIL: port read-data bit 7 of the two reads is {bits}, "
            "expected [1, 0] (one port R beat per read)"
        )
        self.logger.info(
            "CTRL-TRNG-RDATA-B7 PASS: 2 port R beats, read-data bit 7 set on the first and "
            "clear on the second"
        )
        port_codes: dict[str, set[int]] = {"r": set(), "w": set()}
        reply_fails: list[str] = []
        for c in reads:
            reply_fails.extend(self._chk_reply(c, port_codes))
        self._trng_raise("CHK-TRNG-REPLY", reply_fails, "read-data read finding(s)")
        for c, d in zip(reads, port_d):
            self.logger.info(
                "INFO-TRNG-RDATA: %s port_rdata=0x%08x init_rdata=0x%016x (no text states "
                "that OKAY read data reaches the initiator unchanged; not graded)",
                self._trng_tag(c),
                d,
                c["rdata"],
            )

    async def _trng_window_pass(self, specs: list[dict]) -> None:
        """Repeat ``specs`` inside the FCOV window; grade each access as it completes.

        Every spec already passed its check with the window closed. The window
        closes on the first FAIL, so no later access samples.
        """
        if specs[-1].get("beats", 1) > 1:
            raise ValueError("the last access of the graded window must not be a burst")
        port_codes: dict[str, set[int]] = {"r": set(), "w": set()}
        n_single = 0
        open_graded_window(TEST, self.logger)
        # A burst is graded once the next access has been issued, which closes
        # its port record; its held sample waits for that grade.
        held: list[dict] = []
        for spec in specs:
            if not held:
                await self._label(ROW_PASS_DROP)
            c = await self._trng_access(**{**spec, "leg": "win_" + spec["leg"]})
            held.append(c)
            if c["beats"] > 1:
                continue
            for h in held:
                fails: list[str] = []
                self._trng_ctl(h, fails)
                chk = "CTRL-TRNG-RSP-DRIVE"
                if not fails:
                    if h["beats"] > 1:
                        chk, fails = "CHK-TRNG-BURST", self._chk_burst(h)
                    elif h["size"] == 3:
                        chk, fails = "CHK-TRNG-SPLIT-WR", self._chk_split(h)
                    else:
                        chk, fails = "CHK-TRNG-REPLY", self._chk_reply(h, port_codes)
                        n_single += 1
                if fails:
                    close_graded_window(self.logger)
                    set_row_pass(ROW_PASS_DROP, self.logger)
                    self._trng_raise(chk, fails, "finding(s) in the graded window")
            held = []
            await self._label(ROW_PASS_RELEASE_TRNG)
        cover = self._reply_cover(port_codes)
        if cover:
            close_graded_window(self.logger)
            self._trng_raise("CHK-TRNG-REPLY", cover, "finding(s) in the graded window")
        close_graded_window(self.logger)
        self.logger.info(
            "CHK-TRNG-REPLY PASS: %d single-beat (AxSIZE 2) access(es) repeated in the graded "
            "window, each graded as it completed",
            n_single,
        )
