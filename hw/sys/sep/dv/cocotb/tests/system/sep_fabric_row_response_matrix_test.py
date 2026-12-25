# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Each address-map row answers the cells that the generated memory map states.

Run mode: no_cpu (``lsu_stub_all_live``), real PROD fuse sense, the Key Manager
held in reset with no image. Randomization: every seed walks every cell of the
inventory; the seed draws the offset inside each cell, the row order, the SI
AxID (non-zero) and the burst start and AxLEN. The open-value legs draw from
their own stream (the seed XOR a leg salt), so the cell walk keeps its draws.

The expected cells come from the ``ocah_*`` annotations of
``hw/sys/sep/regs/include/sep_memory_map.rdl`` (hole and past-extent responses,
through ``env.sep_decode_resp``) and the register allocation of the generated
register header (``seq_lib.sep_row_response_seq``). The map states each cell for a
32-bit access at the inbound AXI port (``hw/sys/sep/doc/memory_map.adoc:71-74``),
so every
graded single beat uses AxSIZE 2 in both halves of the 64-bit data bus; an
AxSIZE 3 access is logged (``INFO-ROW-SIZE3``) and graded only where the text
states an answer for every width (CHK-ROW-WIDTH, CHK-ROW-SIZE3). The
reset-control rows state what the SEP CPU sees, so the reset-control cells are graded from the LSU.

Every SI access goes through inbound entry 0, which covers 0x1000_0000 to
0x1FFF_FFFF with read, write and burst allowed. The decoded registers answer
OKAY through that entry, so a DECERR in this leaf comes from the decode and not
from the filter.

CHK-ROW: response code and addressed data lane of every cell (Reserved, Past
Extent, Hole in Extent, live word), with X or Z in an error payload failing on
VCS. The SI live-word read uses the default SI attributes; the line logs the
attributes captured on the SI port. A hole write leaves its neighbour register unchanged; the in-extent write
of the same data to the neighbour changes it (control, run before the hole
writes of the unit).

CHK-SI-ID-ECHO: every SI access, OKAY and error rows alike and the logged burst
leg too, answers with the drawn non-zero AxID on BID or RID, sampled from the
m_axi response handshake; an access with no response fails it. For the batches
issued together (SRAM WRAP, watchdog pipe, shim, extension port and eFuse
READY holds) every B handshake and R beat of the batch carries an issued AxID,
and the completing handshakes (B, or R with RLAST) carry each issued AxID once
per request.
Golden: a response carries the ID of its request (AMBA AXI IHI 0022), and the
SEP fabric "retains the AXI IDs needed for responses" across the AXI4-Lite
bridge (``hw/sys/sep/doc/fabric.adoc:22-23``).

CTRL-ROW-RAND: stimulus completeness. Every inventory cell was walked.

CHK-ROW-NOALIAS: a reset-control gap or tail write and an HMAC or KMAC hole
write leave the live reference register (``SW_RESET_N``, HMAC ``CFG``, a KMAC
``PREFIX`` word) unchanged; an in-extent write to the same register changes it
(control, run before the draws of that register). CHK-ROW-WIDTH grades the
response code of each AxSIZE 0, 1 and 3 reset-control gap write.

CHK-ROW-WIDTH: an access of another width than 32 bits answers as the text states
for every width. Past the last register of the reset controller, entropy source and
lifecycle controller blocks, which are generated from SystemRDL, it answers SLVERR
(``hw/sys/sep/doc/memory_map.adoc:83-85``). Past the register window of the DMA (512
bytes), the watchdog (64 bytes), CSRNG and EDN (0x80 bytes each) the rest of the page
answers SLVERR (``hw/sys/sep/doc/dma.adoc:58-62``, ``watchdog.adoc:19``,
``trng.adoc:246-248``); an access between the last register and the end of the window
is logged. In an ABR hole a partial-word write answers SLVERR and every other access OKAY
(``hw/sys/sep/doc/adams_bridge.adoc:103-113``). The read data is logged: the map
states it for a 32-bit access only (``doc/trm/src/memory_map.adoc:72-73``). The
accesses are the AxSIZE 3 accesses of these cells, the reset-control gap writes
above and the 1- and 2-byte accesses of the narrow leg that draw one of these cells.

CHK-ROW-CACHE: an OTBN register access answers OKAY with AxCACHE[1] = 0 and 1 on
both channels (``hw/sys/sep/doc/otbn.adoc``, OCAH Modifications). The AxCACHE of
each address handshake is captured on the LSU port and must equal the value of
the instance, so a request that does not carry the value fails the check.

CHK-ROW-KM: every Key Manager mailbox offset past its seven registers answers
SLVERR with 0, the Reserved row after the mailbox page answers DECERR with
0xBADCAB1E (``hw/sys/sep/regs/gen/adoc/memory_map.adoc:58-59``), and no
baseline register moves. The baseline control write of ``SEP_IRQ_ENABLE``
reads back.

CHK-ROW-KM-BASE: one SI read of the mailbox base word ``SEP_WRITE_DATA``
(``hw/ip/key_manager/regs/km_mailbox_sep.rdl:37``) does not answer DECERR: the
mailbox register block owns its whole page (``doc/trm/src/memory_map.adoc:90-92,
101-102``). The response code and data of this read of a write-only register are
not specified and are logged on ``INFO-ROW-KM-BASE``, not graded.

CHK-ROW-KM-PUSH: with the inbound FIFO empty (``SEP_STATUS`` ``INBOUND_EMPTY`` = 1,
``INBOUND_DEPTH`` = 0 in the baseline), one SI write of a seeded word to
``SEP_WRITE_DATA`` pushes it: ``SEP_STATUS`` then reads ``INBOUND_DEPTH`` = 1 and
``INBOUND_EMPTY`` = 0 (``hw/ip/key_manager/regs/km_mailbox_sep.rdl:24-37, 90-96,
122-128``). A write of ``SEP_CTRL`` with ``FLUSH`` = 1 and the other bits at their
baseline value then empties it: ``FLUSH`` reads 0 within a bounded poll and
``SEP_STATUS`` reads ``INBOUND_DEPTH`` = 0 and ``INBOUND_EMPTY`` = 1
(``km_mailbox_sep.rdl:357-363``). The mailbox FIFOs are in the cold reset domain,
so they work while the Key Manager is held in reset
(``hw/ip/key_manager/doc/architecture.adoc:160-161``). The push answers OKAY, the
code of an access that the owner accepts (``doc/trm/src/memory_map.adoc:83-85``).
A SEP flush sets only the flushed
status of the Key Manager side (``architecture.adoc:241-242``), so the SEP baseline
does not move.

The baseline is read before the base read and after the flush; CHK-ROW-KM fails if
it moved. The base read, the push and the flush sample no FCOV bin.

CHK-ROW-BURST / CHK-ROW-BURST-CONTROL: an SI burst to the crypto region answers
DECERR on its single B response, or on every one of its AxLEN + 1 R beats
(no early burst termination, IHI 0022 A3.4.1; the RRESP of each beat comes
from the SI bus monitor in order), and lands no beat (``hw/sys/sep/doc/crypto.adoc``,
Single-Beat Access Only); a single beat at the same address answers its 32-bit
cell.

CHK-ROW-BURST-WRAP: an SI WRAP burst of 2, 4, 8 or 16 64-bit beats to a register
start in each crypto window, one per direction, answers DECERR on its B response or
on every R beat, and lands no beat (``hw/sys/sep/doc/crypto.adoc``, Single-Beat
Access Only: any access whose AxLEN is non-zero). The address handshake on the pins
carries the WRAP type, AxLEN and start, so the check grades the burst it requested.

CHK-ROW-POOL-W / CHK-ROW-POOL-UNMAPPED: an SI 32-bit write to the entropy pool,
at a register word and at an unmapped offset, answers SLVERR; an SI 32-bit read
of an unmapped pool offset answers SLVERR with zero data on the addressed lane
(``hw/sys/sep/doc/entropy_pool.adoc``). Each line carries a positive probe: a
64-bit SI read of the pool ``STATUS`` answers OKAY just before the graded access.

CHK-ROW-SPI-BURST: an SI INCR burst of 32-bit beats that starts one or two beats
below the end of the 56-byte SPI host extent and crosses it in one 4 KB page.
The in-extent beats answer OKAY with the register values (staged values, or the
RDL reset of ``ERROR_STATUS``); every beat past the extent answers the code and
data of its generated memory-map cell (``rr.expected_cell``) and carries none of
the staged non-zero register values. A write burst lands its in-extent beats,
answers the B code of the map cell of the first past-extent word, and lands no
past-extent beat (``hw/sys/sep/doc/peripheral_subsystem.adoc:43-45``: ``sep_io``
answers the rest of the SPI host page with SLVERR). No other stable SPI host
register, ``STATUS`` or ``ERROR_STATUS`` changes, ``INTR_STATE.ERROR`` is 0 before
and after the burst, and ``INTR_STATE.SPI_EVENT`` equals the OR of the ``STATUS``
levels that ``EVENT_ENABLE`` selects (``hw/sys/sep/doc/spi.adoc:79-87``). Bit 0 of
every past-extent write word is 1, so a word that lands on ``INTR_TEST`` sets
``INTR_STATE.ERROR``. A word that lands on ``COMMAND`` or ``TXDATA`` shows only in
``STATUS`` or ``ERROR_STATUS``; one that lands on ``ALERT_TEST`` is not observed. The
past-beat codes and data are also logged as ``INFO-ROW-SPI-BURST-CODE``.
CHK-ROW-SPI-BURST-CONTROL: the same burst shape wholly inside the extent answers
OKAY on every beat and lands every beat.

FCOV gate: the leaf opens its window (owner code 231) only around graded
accesses, and closes it on the first FAIL. The sampler holds each owned sample
and samples it only when the pass label ``row_pass`` rises after every check of
the instance passed; the leaf drops the held samples at the start of each graded
instance, so a logged or ungraded access fills no bin. The OTBN AxCACHE cells
sample only on the release of an OTBN cache instance, after CHK-ROW-CACHE.

CHK-ROW-FILTER-SRC: with inbound entry 0 set to a drawn non-zero ``src_id``,
an SI read of the inbound filter entry 1 ``START_ADDR`` word whose AxUSER
equals ``src_id`` returns the LSU read-back, as the read through the wildcard
entry just before does, both with OKAY (``doc/trm/src/memory_map.adoc:83-85``),
and a read whose AxUSER differs answers DECERR. A foreign source ID
does not match the entry, no other inbound entry is enabled, and unmatched
inbound traffic is blocked with DECERR while SEP-scope debug is off
(``hw/ip/axi_filter/doc/index.adoc``, Match, Then Permit and Blocked
Transactions; the bring-up line records ``sep_debug=0``).

CHK-ROW-FABRIC-CSR: the SI read of the inbound filter ``START_ADDR`` word and of
the alias remap ``START`` word returns the value the LSU staged, and the SI read
of both halves of ``FEAT_CTRL`` returns the bring-up golden, each with OKAY
(``hw/sys/sep/doc/fabric.adoc``, Fabric Topology: the inbound crossbar reaches
the system CSRs; ``hw/sys/sep/doc/memory_map.adoc``, Units Unreachable from the
Inbound Port). The AP and STEE remap ``ATTRS`` words are logged
(``INFO-ROW-FABRIC-CSR``).

CHK-REG-SUBWORD-WDT: an LSU AxSIZE 0 read at byte offset 1 and an AxSIZE 1 read
at byte offset 2 of the watchdog ``WKUP_THOLD_LO`` word answer OKAY, and the
writes of the same shapes answer SLVERR. "A narrow read inside a register
returns OKAY"; a partial write, "a byte strobe that misses a byte the register
owns", gets a TL-UL error and "the faulting access also received SLVERR
synchronously" (``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:410-415``;
the watchdog block is ``PERIPH_BUS_ERR_STATUS.wdt``, ``:465``). The word after the
write is logged (``INFO-REG-SUBWORD``).
CHK-REG-SUBWORD-BRIDGE: the same reads and writes of the SPI host ``CSID`` and
``CONFIGOPTS`` words and of the OTBN, HMAC and KMAC ``INTR_ENABLE`` words answer
OKAY and SLVERR by the same text; ``PERIPH_BUS_ERR_STATUS`` has one bit for each of
these blocks ``:431-447``, ``:467-474``, and each write misses a byte that the
register owns. The responses of the other targets are logged. Control
CTRL-REG-SUBWORD-SHAPE: the LSU (``s_axi``) read address handshake of each shape
carries the byte address and AxSIZE 0 or 1, since a 32-bit read also answers
OKAY; both CHK lines pass only when the control holds.

CHK-REG-SUBWORD-KEEP: after each AxSIZE 0 and AxSIZE 1 LSU write to a sub-word
target, the bytes of the target word that the write strobe does not enable read back
as an LSU read just before the write returned them, whether the write landed or was
refused. AXI4 (Arm IHI 0022, the bus protocol named in
``hw/sys/sep/doc/fabric.adoc``) gives WSTRB the meaning that a deasserted strobe
lane is not updated. The line grades only the unstrobed bytes and states the write
response and ``landing``: ``landed`` after CTRL-REG-SUBWORD-LAND, ``refused`` for a
non-OKAY write (no text states the word after a refused write, so only the unstrobed
bytes are graded), ``no_rw_strobed`` where the strobed bytes hold no ``sw = rw`` bit
(the Key Manager mailbox, OTBN, HMAC and KMAC interrupt-enable words and
``SW_RESET_N``). Control CTRL-REG-SUBWORD-LAND: on the scratch word, ``SEP_NMI_VEC``
and the entropy source ``MARKOV_TEST_PROB_THRESHOLDS`` word the write answers OKAY
and the ``sw = rw`` bits of its strobed bytes read back as the written complement,
so a dropped write is a recorded failure. Control CTRL-REG-SUBWORD-PRELOAD: each
register target that takes the complement is first written with a seeded value
inside its ``sw = rw`` fields with the lowest such bit set, and every graded word
reads non-zero in the unstrobed bytes of both shapes. The two eFuse targets are not
graded: ``EFUSE_PROGRAM_CTRL`` holds fields that hardware writes
(``hw/ip/efuse/regs/efuse_interface_ctrl.rdl``, ``program_busy`` and the other ``hw
= w`` status fields), and the shadow map takes its access from the fuse lock rules,
not from its RDL properties
(``hw/sys/sep/regs/blocks/sep_efuse_map/sep_efuse_map.rdl``). The responses and the
strobed bytes of the other targets are logged (``INFO-REG-SUBWORD``).

CHK-OTBN-IMEM-SUBWORD-CRC: OTBN ``LOAD_CHECKSUM`` reads the same value before and
after each AxSIZE 0 and AxSIZE 1 write to the ``otbn_imem`` word: "Writes that are
less than 32b or not aligned on a 32b boundary are ignored and not factored into
the CRC calculation" (``vendor/lowRISC/opentitan/upstream/hw/ip/otbn/doc/
theory_of_operation.md:454``). Control CTRL-OTBN-CRC-LIVE: after ``LOAD_CHECKSUM``
is written 0, the full-word write to that word makes ``LOAD_CHECKSUM`` read the
CRC-32-IEEE of its 48b record ``{imem, idx, wdata}`` (``:447-453``) in one of the
two byte orders (the text fixes the layout, not the order), so the register
follows the writes to that memory.

After the graded window closes, each live word is read again from SI with the
AxPROT[2], AxUSER, AxCACHE, AxQOS, AxREGION and AxLOCK drawn at its CHK-ROW cell;
the table states one cell per row for any attributes, so CHK-ROW grades the read
as at the default-attribute read. CHK-ROW ``kind=excl``: exclusive reads with
drawn attributes of the pool ``STATUS`` (one 64-bit access), an ABR register, the
SPI host ``CSID`` and the DMA live word answer OKAY, and the three register words
return the model value; the pool data is logged, because ``fifo_level`` moves
while the pool fills. The four register paths are AXI-Lite
(``hw/sys/sep/doc/dma.adoc:58-59``, ``hw/sys/sep/doc/peripheral_subsystem.adoc:41-42``,
``hw/sys/sep/doc/fabric.adoc:171-172``, ``hw/sys/sep/doc/adams_bridge.adoc:57-58``),
AXI-Lite has no exclusive access (IHI 0022 B1.1), and a target without exclusive
support answers an exclusive access OKAY (IHI 0022 A7.2.5). CHK-ROW-ATTR-WRITE
grades one more SI write of ``CSID``, with drawn AW attributes and WUSER.
CTRL-ROW-ATTR: the SI address handshake (and the W beat) carried
the drawn attributes, address and size; every live row has its drawn read.

INFO-ROW-NARROW: 1- and 2-byte SI reads and writes to a drawn Reserved, Past
Extent and Hole in Extent cell; the table states the cells for 32-bit accesses
only, so CHK-ROW-WIDTH grades only the response code of the cells that it names.
CTRL-ROW-NARROW: the SI address handshake carried AxSIZE 0 or 1 at the drawn
address.

CHK-ROW-SIZE3: an SI AxSIZE 3 read and write at the last register of the
entropy source block (its register extent is 4 mod 8, so the upper half of the
beat lies past the extent) answer SLVERR on RRESP and on BRESP
(``hw/sys/sep/doc/memory_map.adoc:83-85``: a generated register block answers
SLVERR past its last register, "a 64-bit access to the last register of a
block with 32-bit registers" included; ``doc/trm/src/memory_map.adoc:139-146``).
The leaf derives the cell from the generated register allocation and fails
when that extent is not 4 mod 8. The 64-bit read data has no stated value and
is logged on ``INFO-ROW-SIZE3 kind=straddle``, as is an AES straddle read at its
last register: the AES block is bridged to TL-UL, not generated from
SystemRDL, so no line states its response. The straddle cells run after the
hole and live cells and fill no FCOV bin.

Register-page legs (after the graded window closes; every access is an SI access
through the external inbound master, the initiator that may issue bursts,
``hw/sys/sep/doc/fabric.adoc:37-39``). The secure DMA register page and the SPI
host page each answer the rest of their 4 KiB page with SLVERR and read data
0xBADCAB1E (``hw/sys/sep/doc/dma.adoc:59-62``,
``hw/sys/sep/doc/peripheral_subsystem.adoc:43-45``).

CHK-ROW-ATTR-WRITE: four SI writes of the complement of the current value to DMA
``TOTAL_DATA_SIZE`` and to SPI host ``CSID``, with seeded AW attributes and WUSER
(``SepInboundAttrs``, AxPROT[1] = 1 for entry 0, AxLOCK 0) and then their
complement, answer OKAY and read back from the LSU as the RDL write result.
CTRL-ROW-ATTR: the SI handshake carried the drawn attributes. Four SI reads of
``CSID`` with seeded AR attributes and their complement are graded by CHK-ROW.

CHK-ROW-REGPAGE-BURST-PROTO: every register-page burst (a 256-beat INCR and a
2- to 16-beat WRAP burst, read and write, in the unbacked rest of each page, and
one INCR read that starts on a DMA register) returns AxLEN + 1 R beats with RLAST
on the last only, and RID and BID equal the AxID (IHI 0022 A3.4.1;
``hw/sys/sep/doc/fabric.adoc:20-23``). The same bursts also run in the scratch
page past its scratch banks and in AXI-Lite mailbox 7 past its registers, the
WRAP burst with the AxPROT[0] and [2], AxUSER, AxQOS, AxREGION and WUSER
complement of the INCR burst. One single-beat access with AxLOCK 1 per page
and direction is graded on the same rules.
CHK-ROW-REGPAGE-LOCK: that single-beat 32-bit access with AxLOCK 1, in the
unbacked rest of the page, answers the code and, on a read, the data that the
generated map gives the word:
SLVERR past the last register of the DMA, SPI host and mailbox 7 pages
(``doc/trm/src/memory_map.adoc:101-102``, ``:139``) and DECERR past both scratch
banks (``:112-113``).
INFO-ROW-REGPAGE-BURST: the per-beat
response codes and read data of every register-page burst
are logged, not graded: register regions accept single beats only, and the later
beats of a burst "may be answered with errors or reach other registers"
(``hw/sys/sep/doc/memory_map.adoc:99-103``). The DMA, SPI host
and mailbox register paths are AXI-Lite (``hw/sys/sep/doc/dma.adoc:58-60``,
``hw/sys/sep/doc/assets/sep-local-fabric.svg`` description,
``hw/sys/sep/doc/mailbox.adoc:24``), which has no exclusive access (IHI 0022
B1.1). INFO-ROW-REGPAGE-KEEP: for each write
burst in the unbacked rest, the LSU snapshot of the stable registers of its page
before and after the burst, and their difference, are logged, not graded.
CHK-ROW-MBOX-UNLOCK: after the AxLOCK 1 accesses, two single-beat SI writes
with AxLOCK 0 to ``WIRQT`` of the inbound half of mailbox 7, a drawn value
below MailboxDepth and then the value read before, and an SI read after each
returns the value written; every write and read answers OKAY.
``WIRQT`` is sw = rw and a value below MailboxDepth is stored as written
(``hw/ip/axi_lite_mailbox_unit/regs/axil_mailbox.rdl:102-110``); an access with
AxLOCK 0 is a normal access and its write is performed, and EXOKAY answers only an
exclusive access (IHI 0022 A7.2). The mailbox port is AXI-Lite
(``hw/sys/sep/doc/mailbox.adoc:24``).
CTRL-ROW-MBOX-UNLOCK-ISSUE: each write's AW handshake on ``m_axi`` carries
AxLOCK 0 and the ``WIRQT`` address.

Target attribute leg (after the register-page legs, window closed). The leg adds inbound entry 2 (entry 0
with ``allow_ns`` 0) and entries 3 and 4 over the SEP External window (``allow_ns``
1 and 0), and resets all three after it. Each access draws AxPROT (both NS
values), AxUSER (all bits; AxUSER[11:4] are reserved and the filters ignore them,
``doc/integrator/src/smu-composition.adoc:237-240``), AxQOS, AxREGION, AxID and
WUSER and then inverts them; AxCACHE takes a complementary non-reserved pair and
AxLOCK is 0. The rounds alternate the two sets, so every field bit moves both ways
on each target. The leg's filter model (``env/sep_filter_model.py``) gives the
admission; a blocked access is graded DECERR. CTRL-ROW-ATTR: the SI handshake
carried the drawn attributes and AxID.
CHK-ROW-ATTR-WRITE and CHK-ROW extend to one plain read-write register of the
DMA, timer, OTBN, HMAC, KMAC, CSRNG, EDN, entropy source, eFuse wrapper and ABR
targets: four drawn-attribute writes land (RDL write result), and four
drawn-attribute reads return the model value.
CHK-ROW-ATTR-CELL: drawn-attribute reads and writes of a TRNG window word answer
DECERR with 0xBADCAB1E (``hw/sys/sep/doc/memory_map.adoc:87-94``, generated map
note 7), of a Reserved row inside the crypto region answer the generated Reserved
cell, entropy pool writes of AxSIZE 3, 0, 1 and 2 answer SLVERR
(``hw/sys/sep/doc/entropy_pool.adoc:38-39``) and an unmapped pool read answers
SLVERR with zero data (``:47-48``).
CHK-ROW-EXT-FWD: each drawn-attribute SI access above the eFuse shim word in the
SEP External window leaves on the extension port once with the issued address;
its code is adopter-defined and logged (INFO-ROW-EXT-RESP).
CHK-ROW-EXT-SHIM: drawn-attribute SI writes of the shim word with its lowest
``sw = rw`` bit flipped and SI reads of it answer OKAY and never leave on the
extension port; the LSU read after each write returns the written value, and each
SI read returns the value the LSU read before it
(``hw/sys/sep/doc/memory_map.adoc:164-170``).
CTRL-ROW-EXT-ADDR29: the local crossbar's ext initiator sees AWADDR[29] set and
then clear. CTRL-ROW-TGT-RAND: every access of the leg ran.

Target legs (last, window closed). Inbound entry 1 admits secure SI requests
(AxPROT[1] = 0) to the SEP local region and the external window, entry 2
admits non-secure ones to the external window; both are disabled at the end.
The seed draws an attribute set P (AxPROT, AxUSER, AxCACHE, AxQOS, AxREGION,
WUSER; AxLOCK 0) on its own stream, and each target takes P, its complement
and P again. AxCACHE takes a value whose complement is also an AXI4 memory type.

CHK-ROW-TGT-W: an SI write of the complement of a register word, with each
attribute set, answers OKAY and the LSU read-back equals the RDL write result,
which differs from the word before. The targets are a DMA and a watchdog
register, the SPI host ``CSID``, a crypto register and the eFuse shim
``EFUSE_BANK_INIT_TIME`` (``hw/sys/sep/doc/memory_map.adoc:164-169``). The SI
read after each write is graded by CHK-ROW. CTRL-ROW-ATTR: the SI handshake
carried the set. CTRL-ROW-TGT-NONZERO: for a row whose live word must read
non-zero, at least one graded target-leg read of each register expects a
non-zero value.

CHK-ROW-TGT-CRYPTO-BURST: WRAP and FIXED SI bursts with each set to a crypto
register answer DECERR on B or on every R beat, and no snapshot register moves
(``hw/sys/sep/doc/crypto.adoc:178-181``).

CHK-ROW-TGT-POOL: with each set, SI writes to an entropy pool register word, to
an unmapped word and of one byte answer SLVERR, and an SI read of an unmapped
word answers SLVERR with zero data (``hw/sys/sep/doc/entropy_pool.adoc:38-39,
46-48``), after a 64-bit STATUS probe that answers OKAY.

CHK-ROW-TGT-TRNG: with no TRNG fitted, SI single-beat reads and writes (32-bit
and 1-byte) with each set answer DECERR (``hw/sys/sep/doc/memory_map.adoc:87-93``).
CTRL-ROW-TGT-TRNG: the bench TRNG responder is off and each access shows one
PR-TRNG handshake; its AxPROT is logged.

CHK-ROW-TGT-EXT: SI single beats and INCR (AxLEN n and its complement), WRAP and
FIXED bursts to the extension port window leave on PR-EXT once with the issued
address, AxLEN, AxSIZE and AxBURST (``hw/sys/sep/doc/fabric.adoc:151-154,
172-175``) and the issued AxCACHE (``hw/sys/sep/doc/cpu.adoc:127-128``), and the
initiator receives the port's response codes beat for beat. The bench responder
answers each request with a seeded code: each burst shape answers SLVERR in one
direction and OKAY in the other, and each single beat draws OKAY or SLVERR.
CHK-ROW-TGT-EXT-ATTR: the same requests leave on PR-EXT with the issued AxUSER
and AxPROT (``hw/sys/sep/doc/fabric.adoc:149-154, 331, 349-353``).

INFO-ROW-TGT-BURST: INCR, WRAP and FIXED SI bursts with the sets to the
unbacked top of the DMA, watchdog, SPI host and entropy pool pages (the writes
carry zeros) and read bursts from the eFuse shim word. No text states their
response; CHK-SI-ID-ECHO grades their BID and RID.

CHK-ROW-LSU-ID: LSU reads and writes with the LSU tags 1, 2, 3 and 0 to the entropy
pool and the extension port window answer with BID or RID equal to the AxID; the
pool ``STATUS`` reads answer OKAY and the pool writes SLVERR
(``hw/sys/sep/doc/entropy_pool.adoc:38-42``). Every LSU access of the target legs
has the LSU request shape: AxPROT 0b001, AxUSER the SEP source ID, AxREGION
addr[31:28], AxQOS 0, AxLOCK 0, a single beat, AxCACHE 0 at AxSIZE <= 2 and 0b1111
at an aligned AxSIZE 3.

CHK-ROW-SRAM-WRAP: four SI WRAP bursts issued together with distinct AxIDs to
four SRAM windows are refused: each write answers SLVERR and leaves SRAM
unchanged, and every read beat answers SLVERR
(``hw/sys/sep/doc/fabric.adoc:62-65``). CTRL-ROW-SRAM-WRAP: per direction, at
least SRAM_WRAP_MIN_OUTSTANDING of the bursts are outstanding together on the SI
pins.

CHK-ROW-WDT-PIPE: an LSU write of the bark bit to the watchdog ``INTR_TEST``
sets that bit in ``INTR_STATE``
(``vendor/lowRISC/opentitan/overlay/regs/aon_timer/regs/aon_timer.rdl:104-129``),
and the ``INTR_STATE`` golden is the bark bit with every other bit at its RDL
reset 0 (``aon_timer.rdl:102-115``; ``WKUP_CTRL.enable`` keeps its reset 0). The
LSU read of ``INTR_STATE`` equals its golden. Four SI writes with one AxID,
issued together while BREADY is held, put distinct seeded values into
``WKUP_THOLD_HI``, ``WKUP_THOLD_LO``, ``WDOG_BARK_THOLD`` and
``WDOG_BITE_THOLD`` (whole-word ``sw = rw`` fields, ``aon_timer.rdl:33-46``,
``:81-94``); each value differs from the word it overwrites, from the other
three and from the ``INTR_STATE`` golden. Each write answers OKAY and the LSU
reads each register back as its written value, so a dropped, duplicated or
misrouted write fails. Then four SI reads
with one AxID of ``INTR_STATE``, ``WKUP_THOLD_LO``, ``INTR_STATE``,
``WKUP_THOLD_LO``, issued together while RREADY is held, answer OKAY with the
two goldens in issue order (one AxID keeps the responses in order, IHI 0022
A6), and the LSU reads ``INTR_STATE`` at its golden; last, an LSU write of the
bark bit to ``INTR_STATE`` clears it. CTRL-ROW-WDT-PIPE: on the ``m_axi`` pins the
four accesses of each batch were outstanding together, the master held READY low
for at least WDT_PIPE_HOLD clocks before the first response handshake, and a
response waited on READY.

CHK-ROW-WDT-EXCL: an SI exclusive read (ARLOCK 1) of ``WKUP_THOLD_LO`` answers
OKAY and returns the seeded value that the SI write batch of CHK-ROW-WDT-PIPE
stored. The watchdog register path is AXI-Lite
(``hw/sys/sep/doc/assets/sep-local-fabric.svg`` description: ``sep_wdt``
"downsized to 32 bits, converted to AXI-Lite"), AXI-Lite has no exclusive access
(IHI 0022 B1.1), and a target without exclusive support answers an exclusive
access OKAY (IHI 0022 A7.2.5).

Extension-lock, WRAP and READY-hold leg (last, window closed, the target-leg
entries still enabled; its draws come from their own stream):

CTRL-ROW-EXT-LOCK: an SI exclusive read and write (AxLOCK 1), then a normal read
and write (AxLOCK 0), to the extension port window: the SI handshake of each
carried the issued address, AxID and AxLOCK, and each leaves on PR-EXT once at
the issued address. PR-EXT carries no AxLOCK, so the lock bit is seen on the SI
pins only. INFO-ROW-EXT-LOCK-RESP logs the initiator and port codes of each
access: the codes are adopter-defined.

INFO-ROW-SHIM-WRAP: an SI 2-beat WRAP write at the eFuse shim word, each beat the
LSU-read value of the word; the response code and the LSU read of the word after
it are logged: no text states the response of a burst write to the shim.
CTRL-ROW-SHIM-WRAP: the SI AW handshake carried the shim word, AxLEN 1 and
AxBURST WRAP.

CHK-ROW-SHIM-HOLD: four SI writes of four distinct drawn words to the eFuse shim
word with one AxID, issued together while BREADY is held, each answer OKAY; four
SI reads of the word issued together while RREADY is held each answer OKAY with
the fourth word, and the LSU reads it (writes with one AxID complete in issue
order, IHI 0022 A6) (``EFUSE_BANK_INIT_TIME`` is one 32-bit RW field,
``hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl``;
``hw/sys/sep/doc/memory_map.adoc:164-169``). An SI write of the value before
then answers OKAY and the LSU reads it back.
CHK-ROW-EXT-HOLD: four SI writes and then four SI reads of the extension port
word, each batch issued together with one AxID while BREADY or RREADY is held,
each leave on PR-EXT once at the issued address. The bench extension port
responder (``+sep_ext_port_responder``) answers the k-th port write and the k-th
port read with a seeded code, OKAY or SLVERR with both present; the port
returns those codes and the initiator receives them in issue order
(``hw/sys/sep/doc/fabric.adoc:172-175``; one AxID keeps the responses in order,
IHI 0022 A6).
CTRL-ROW-SHIM-HOLD and CTRL-ROW-EXT-HOLD: on the ``m_axi`` pins the four
accesses of each batch were outstanding together, the master held READY low for
at least WDT_PIPE_HOLD clocks before the first response handshake, and a
response waited on READY. INFO-ROW-HOLD logs the outstanding depth and the READY
wait cycles.

eFuse register leg (after the extension leg, window closed, the target-leg
entries still enabled; its draws come from their own stream):

CHK-ROW-EFUSE-LOCK: after an LSU write of a drawn word to the eFuse
``EFUSE_READ_REQ_TIMEOUT``, an SI exclusive read (ARLOCK 1) returns that word
under the RDL field mask (every field sw = rw, hw = r,
``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:161-176``). CTRL-ROW-EFUSE-LOCK:
the SI address handshake of the exclusive read and of an exclusive write
(AWLOCK 1) of a second drawn word carried the register address, the AxID,
AxSIZE 2 and AxLOCK 1. The exclusive read and the exclusive write answer OKAY,
and the LSU read after the write returns its word under the mask: the eFuse
wrapper path is 32-bit AXI4-Lite
(``hw/sys/sep/doc/otp_fuse_controller.adoc:530-532``), AXI-Lite has no exclusive
access (IHI 0022 B1.1), and a target without exclusive support answers OKAY and
performs the exclusive write as a normal write (IHI 0022 A7.2.5).

CHK-ROW-EFUSE-HOLD: four AxIDs, each bound to one of the eFuse
``EFUSE_READ_REQ_TIMEOUT``, ``EFUSE_PROGRAM_REQ_TIMEOUT``, ``EFUSE_PROGRAM_ADDR``
and ``EFUSE_READ_ADDR`` registers (every field sw = rw, hw = r,
``efuse_interface_ctrl.rdl:161-215``), issue five SI writes of distinct drawn
words each, round robin over the IDs, all together under one BREADY hold. Every
write returns OKAY, and an LSU read of each register returns the last word of
its ID (same-ID writes complete in order, IHI 0022 A6.2). CTRL-ROW-EFUSE-HOLD:
all twenty writes were outstanding together on the SI pins, the master held
BREADY low for at least EFUSE_B_HOLD clocks before the first B handshake, and a
write response waited on BREADY. INFO-ROW-HOLD logs the depth and the wait cycles.

INFO-ROW-SHIM-LONG: an SI 128-beat 64-bit INCR write at the eFuse shim word,
each 32-bit lane the LSU-read value of the word; the response code and the LSU
read of the word after it are logged: the beats past the 4-byte shim window
reach the adopter's shim, whose answer no text states. CTRL-ROW-SHIM-LONG: the
SI AW handshake carried the shim word, AxLEN 127, AxSIZE 3 and AxBURST INCR.

Not graded: the Forwarded and adopter-defined rows; the response of a burst to
a register region (the specification states none), except a burst to the crypto
region or across the SPI host extent end; any AxSIZE 3 access except the pool
``STATUS`` probe, the entropy source straddle cell and the CHK-ROW-WIDTH cells.
"""

from __future__ import annotations

import binascii
import copy
from collections import Counter
from dataclasses import replace

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_decode_resp import logical_region
from env.sep_fabric_common import (
    FILTER_ADDR_MASK,
    RESP_DECERR,
    RESP_OKAY,
    RESP_SLVERR,
    SEP_SOURCE_ID,
    granule8,
    lsu_attrs,
)
from env.sep_fabric_common import RESP_NAME as _RN
from env.sep_fabric_tap import AXPROT_LSU, start_taps, stop_taps
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_open_value_leg_pass,
    set_row_pass,
)
from env.sep_filter_model import FilterEntry, FilterModel
from env.sep_lcc_golden import LC_PROD, LCC_FEAT_CTRL, feat_ctrl_expected
from env.sep_mbox_golden import MAILBOX_DEPTH
from env.sep_mbox_golden import WIRQT as MBOX_WIRQT
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import AxiTimingProfile
from sep_base_test import sep_base_test
from sep_reg_meta import (
    KM_MAILBOX_SEP,
    KMAC,
    OTBN,
    SEP_RESET_CTRL,
    SPI_CONTROLLER,
    WDT_TIMER,
    sep_reg,
)
from seq_lib import sep_row_response_seq as rr
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_addr_handshake, take_handshake
from seq_lib.sep_fabric_csr_bank_seq import (
    ALIAS_BASE,
    ALIAS_START,
    ALIAS_START_MASK,
    ALIAS_STRIDE,
    AP_BASE,
    FILTER_START_ADDR,
    FILTER_STRIDE,
    INFILT_BASE,
    REMAP_ATTRS,
    REMAP_OFFSET_LO_MASK,
    REMAP_STRIDE,
    STEE_BASE,
)
from seq_lib.sep_fabric_deadspace_seq import in_crypto_region
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank
from seq_lib.sep_inbound_attr_seq import PROT_NS, SepInboundAttrs
from seq_lib.sep_lcc_inbound_filter_gating_seq import SepLccFeatCtrlCheckSeq
from seq_lib.sep_sram_inbound_burst_seq import capture_ax
from seq_lib.sep_wdt_aon_seq import WDT_CDC_CLKS

_TEST = "sep_fabric_row_response_matrix_test"
_MAX_SENSE_CYCLES = 20_000
# Pass label u_sep_fcov.row_pass: 1 releases the held samples of an instance
# whose checks passed, 2 drops them, 3 releases them with the OTBN AxCACHE
# cells (written only by the OTBN cache leg after CHK-ROW-CACHE passed). The
# leaf holds each value this many clk_i edges so the sampler sees it.
ROW_PASS_RELEASE = 1
ROW_PASS_DROP = 2
ROW_PASS_RELEASE_CACHE = 3
_LABEL_CLOCKS = 2

# Entropy pool (hw/sys/sep/doc/entropy_pool.adoc). :38-39 "A write to any offset
# terminates with BRESP=SLVERR"; :47-48 "An access to an unmapped offset within
# the aperture likewise returns SLVERR with zero data"; :34 and :40-41 STATUS is a
# non-destructive read taken with a single 64-bit access.
POOL_BASE = sep_reg.ENTROPY_POOL_REG_MAP_BASE_ADDR
POOL_EXTENT = sep_reg.ENTROPY_POOL_REG_MAP_SIZE
POOL_STATUS = sep_reg.ENTROPY_POOL_STATUS_REG_ADDR
POOL_REGS = (
    sep_reg.ENTROPY_POOL_STATUS_REG_ADDR,
    sep_reg.ENTROPY_POOL_IRQ_CAUSE_REG_ADDR,
    sep_reg.ENTROPY_POOL_DATA_REG_ADDR,
)
POOL_WRITE_RESP = RESP_SLVERR
POOL_UNMAPPED_RESP = RESP_SLVERR
POOL_UNMAPPED_RDATA = 0x0

# SPI host (hw/sys/sep/doc/peripheral_subsystem.adoc:43-45): the local crossbar
# sends the 4 KiB page of the SPI host to sep_io, which passes the SPI host only
# its register window and answers the rest of the page with SLVERR. The extent
# is the SPI host register map size (56 B; hw/sys/sep/regs/sep.rdl:136,
# vendor/lowRISC/opentitan/overlay/regs/spi_controller/regs/spi_controller.rdl).
SPI_BASE = sep_reg.SPI_CONTROLLER_REG_MAP_BASE_ADDR
SPI_END = SPI_BASE + sep_reg.SPI_CONTROLLER_REG_MAP_SIZE
SPI_CSID = sep_reg.SPI_CONTROLLER_CSID_REG_ADDR
SPI_ERROR_ENABLE = sep_reg.SPI_CONTROLLER_ERROR_ENABLE_REG_ADDR
SPI_ERROR_STATUS = sep_reg.SPI_CONTROLLER_ERROR_STATUS_REG_ADDR
SPI_EVENT_ENABLE = sep_reg.SPI_CONTROLLER_EVENT_ENABLE_REG_ADDR
SPI_STATUS = sep_reg.SPI_CONTROLLER_STATUS_REG_ADDR
SPI_INTR_STATE = sep_reg.SPI_CONTROLLER_INTR_STATE_REG_ADDR
SPI_IST_ERROR = SPI_CONTROLLER.field_mask("INTR_STATE", "ERROR")
SPI_IST_EVENT = SPI_CONTROLLER.field_mask("INTR_STATE", "SPI_EVENT")
# EVENT_ENABLE source: (enable bit, STATUS bit, level of that bit that is the event)
# (vendor/lowRISC/opentitan/overlay/regs/spi_controller/regs/spi_controller.rdl,
# EVENT_ENABLE field descriptions).
SPI_EVENT_LEVELS = {
    name: (
        SPI_CONTROLLER.field_mask("EVENT_ENABLE", name),
        SPI_CONTROLLER.field_mask("STATUS", status),
        level,
    )
    for name, status, level in (
        ("RXFULL", "RXFULL", 1),
        ("TXEMPTY", "TXEMPTY", 1),
        ("RXWM", "RXWM", 1),
        ("TXWM", "TXWM", 1),
        ("READY", "READY", 1),
        ("IDLE", "ACTIVE", 0),
    )
}
# The crossing bursts start two beats and one beat below the extent end; the
# control burst starts at ERROR_ENABLE and ends on the last byte of the extent.
# No register these bursts touch has a read side effect (checked at run time).
SPI_CROSS_STARTS = (SPI_ERROR_STATUS, SPI_EVENT_ENABLE)
SPI_INSIDE_START = SPI_ERROR_ENABLE
SPI_MAX_PAST_BEATS = 8
# First past beat that lies beyond the extent rounded up to a power of two, so a
# decode that rounds the extent up does not cover it. Each direction of each seed
# runs one crossing burst with at least this many past beats.
_SPI_EXTENT = SPI_END - SPI_BASE
SPI_DEEP_PAST_BEATS = ((1 << (_SPI_EXTENT - 1).bit_length()) - _SPI_EXTENT) // 4 + 1
assert SPI_DEEP_PAST_BEATS <= SPI_MAX_PAST_BEATS
# Separates the deep-burst choice from the cell walk stream of the same seed.
_SPI_DEEP_SALT = 0x5350_4450
AXI_SIZE_32 = 2
# A pinned PROD image whose SIP_DIS and SYS_DIS keep the inbound filter active.
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0F
_SYS_DIS = 0x00FF_00FF_00FF_00FF
# AxPROT of every SI request: data, non-secure, unprivileged. Entry 0 sets
# allow_ns to AxPROT[1].
SI_PROT = 0b010
OKAY, DECERR, SLVERR = RESP_OKAY, RESP_DECERR, RESP_SLVERR
# Key Manager mailbox, SEP side (hw/ip/key_manager/regs/km_mailbox_sep.rdl):
# SEP_STATUS inbound FIFO fields and the SEP_CTRL FLUSH bit.
KM_STATUS = sep_reg.KM_MAILBOX_SEP_SEP_STATUS_REG_ADDR
KM_CTRL = sep_reg.KM_MAILBOX_SEP_SEP_CTRL_REG_ADDR
KM_IN_EMPTY = KM_MAILBOX_SEP.field_mask("SEP_STATUS", "inbound_empty")
KM_IN_DEPTH = KM_MAILBOX_SEP.field_mask("SEP_STATUS", "inbound_depth")
KM_IN_DEPTH_LSB = KM_MAILBOX_SEP.field_lsb("SEP_STATUS", "inbound_depth")
KM_FLUSH = KM_MAILBOX_SEP.field_mask("SEP_CTRL", "flush")
KM_SW_RST_N = SEP_RESET_CTRL.field_mask("SW_RESET_N", "km_sw_rst_n")
HMAC_SW_RST_N = SEP_RESET_CTRL.field_mask("SW_RESET_N", "hmac_sw_rst_n")
# Poll limit for SEP_CTRL.FLUSH to clear; each poll is one SI read.
KM_FLUSH_POLLS = 32
AXI_INCR = 1
AXI_WRAP = 2
# Legal WRAP burst lengths in beats (IHI 0022 A3.4.1).
WRAP_BEATS = (2, 4, 8, 16)
# Request attributes of an SI address handshake that the attribute legs draw.
# AxPROT[1] stays at SI_PROT[1], so inbound entry 0 admits every draw.
AX_ATTRS = ("prot", "user", "cache", "qos", "region", "lock")
# Separates the stream of the open-value legs from the cell walk of the same seed.
_ATTR_SALT = 0x524F_5741
# Separates the straddle-cell write data from the cell walk and open-value streams.
_STRADDLE_SALT = 0x5354_5244
# Separates the staged live-word values from the other streams of the seed.
_LIVE_STAGE_SALT = 0x4C56_5354
# Separates the WRAP-burst draws from the cell walk, so the cells keep their seed mapping.
_WRAP_SALT = 0x5752_4150
# Straddle cells: an AxSIZE 3 access at the last 32-bit register of a block whose
# register extent is 4 mod 8, so the upper half lies past that extent.
# hw/sys/sep/doc/memory_map.adoc:83-85 states SLVERR for a block generated from
# SystemRDL (entropy source); the AES block is bridged to TL-UL, so its read is
# logged only and it takes no write (its last register is shadowed).
STRADDLE_GRADED = ("esrc",)
STRADDLE_LOGGED = ("aes",)
# The inbound entry admits the whole SEP Local region of the CPU logical map.
_SEP_LOCAL = logical_region("logical:sep_local")
# Register pages of the attribute and burst legs: (row, base). The secure DMA
# wrapper and sep_io each pass their register window on and answer the rest of
# the 4 KiB page with SLVERR and read data 0xBADCAB1E
# (hw/sys/sep/doc/dma.adoc:59-62, hw/sys/sep/doc/peripheral_subsystem.adoc:43-45).
REG_PAGES = (("dma", rr.ROW_BASE["dma"]), ("spi_host", SPI_BASE))
# Attribute-leg targets: plain 32-bit sw = rw registers with no side effect
# (TOTAL_DATA_SIZE: vendor/lowRISC/opentitan/overlay/regs/secure_dma/regs/
# secure_dma.rdl:168-179; CSID: vendor/lowRISC/opentitan/overlay/regs/spi_controller/
# regs/spi_controller.rdl:250-256).
PAGE_ATTR_REGS = (("dma", sep_reg.SECURE_DMA_TOTAL_DATA_SIZE_REG_ADDR), ("spi_host", SPI_CSID))
# An AXI burst does not cross a 4 KB boundary (IHI 0022 A3.4.1).
AXI_PAGE = 0x1000
# Pages that only the burst and exclusive legs visit, each with a span that holds
# no register of its RDL: the scratch page past the cold and warm scratch banks
# (0xC0 bytes, sep_scratch_wrap.rdl), and the last 1 KiB of the inbound half of
# AXI-Lite mailbox 7: each half is 0x800 bytes (axil_mailbox_sep_wrap.rdl) and its
# registers end at 0x50 (axil_mailbox.rdl).
SCRATCH_PAGE = sep_reg.SEP_SCRATCH_WRAP_REG_MAP_BASE_ADDR
MBOX7_IN = sep_reg.AXIL_MAILBOX_INBOUND_MAILBOX_7_REG_MAP_BASE_ADDR
REST_PAGES = {
    "scratch": (SCRATCH_PAGE + 0x400, SCRATCH_PAGE + AXI_PAGE),
    "mailbox": (MBOX7_IN + 0x400, MBOX7_IN + 0x800),
}
AXI_MAX_BEATS = 256
# Accesses per attribute leg: the drawn attributes, their complement, the drawn
# attributes and the complement again, so each drawn bit moves both ways.
ATTR_ROUNDS = 4
# Separates the register-page legs from every earlier stream of the same seed.
_REGPAGE_SALT = 0x5250_4147
# Separates the target attribute leg from every earlier stream of the same seed.
_ATTR_TARGET_SALT = 0x5441_5247
# Separates the mailbox AxLOCK 0 writes from every earlier stream of the same seed.
_MBOX_UNLOCK_SALT = 0x4D42_554C
MBOX7_IN_WIRQT = MBOX7_IN + MBOX_WIRQT
# Inbound entries the target attribute leg adds and resets after it: a secure twin
# of entry 0 (allow_ns matches AxPROT[1] exactly,
# hw/ip/axi_filter/regs/filter_ctrl.rdl:40-42), and a
# non-secure and a secure entry over the SEP External window.
TGT_SEC_ENTRY = 2
TGT_EXT_ENTRIES = (3, 4)
EXT_BASE = sep_reg.SEP_EXTERNAL_REG_MAP_BASE_ADDR
EXT_END = EXT_BASE + sep_reg.SEP_EXTERNAL_REG_MAP_SIZE - 1
SHIM_WORD = sep_reg.SEP_EXTERNAL_EFUSE_SHIM_CTRL_REG_MAP_BASE_ADDR
# Target-leg register writes, one plain sw = rw register with no side effect per
# local-crossbar target and crypto leg that has one.
TGT_WRITE_REGS = (
    ("dma", sep_reg.SECURE_DMA_INTR_ENABLE_REG_ADDR),
    ("wdt", sep_reg.WDT_TIMER_WKUP_THOLD_LO_REG_ADDR),
    ("otbn", sep_reg.OTBN_INTR_ENABLE_REG_ADDR),
    ("hmac", sep_reg.HMAC_INTR_ENABLE_REG_ADDR),
    ("kmac", sep_reg.KMAC_INTR_ENABLE_REG_ADDR),
    ("csrng", sep_reg.CSRNG_INTR_ENABLE_REG_ADDR),
    ("edn", sep_reg.EDN_INTR_ENABLE_REG_ADDR),
    ("esrc", sep_reg.ENTROPY_SOURCE_INTR_ENABLE_REG_ADDR),
    ("efuse", sep_reg.SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_READ_ADDR_REG_ADDR),
    ("abr", sep_reg.ABR_INTR_BLOCK_RF_NOTIF_INTR_EN_R_REG_ADDR),
)
# Watchdog pipelined leg: accesses issued together per batch (the crossbar takes
# four per target, MaxMstTrans), the READY hold in clk_i cycles, and the words.
WDT_PIPE_DEPTH = 4
WDT_PIPE_HOLD = 256
# RREADY hold on the long dead-span reads of the DMA and SPI host pages: long
# enough for the R beats to back up through the input fabric to the page's
# error port.
REGPAGE_R_HOLD = 400
REGPAGE_W_HOLD = 200
# Clocks armed on top of each READY hold: the master samples its pause setting one
# clock before it drives READY, so the pins can show a shorter hold than the one armed.
READY_HOLD_MARGIN = 2
WDT_INTR_STATE = sep_reg.WDT_TIMER_INTR_STATE_REG_ADDR
WDT_THOLD_LO = sep_reg.WDT_TIMER_WKUP_THOLD_LO_REG_ADDR
# Targets of the held SI writes: four whole-word sw = rw thresholds
# (aon_timer.rdl:33-46, :81-94), so each write leaves its own trace.
# WDOG_CTRL.enable and WKUP_CTRL.enable keep their reset 0, so no threshold
# starts a timer.
WDT_PIPE_WR_REGS = (
    sep_reg.WDT_TIMER_WKUP_THOLD_HI_REG_ADDR,
    WDT_THOLD_LO,
    sep_reg.WDT_TIMER_WDOG_BARK_THOLD_REG_ADDR,
    sep_reg.WDT_TIMER_WDOG_BITE_THOLD_REG_ADDR,
)
assert len(WDT_PIPE_WR_REGS) == WDT_PIPE_DEPTH
WDT_INTR_TEST = sep_reg.WDT_TIMER_INTR_TEST_REG_ADDR
# INTR_STATE and INTR_TEST field wdog_timer_bark
# (vendor/lowRISC/opentitan/overlay/regs/aon_timer/regs/aon_timer.rdl:109-129).
WDT_BARK = WDT_TIMER.field_mask("INTR_STATE", "wdog_timer_bark")
assert WDT_TIMER.field_mask("INTR_TEST", "wdog_timer_bark") == WDT_BARK
TRNG_BASE = sep_reg.TRNG_REG_MAP_BASE_ADDR
TRNG_SIZE = sep_reg.TRNG_REG_MAP_SIZE
# With no adopter TRNG fitted the TRNG window answers DECERR with 0xBADCAB1E
# (hw/sys/sep/doc/memory_map.adoc:87-94; generated map note 7).
TRNG_RESP, TRNG_RDATA = RESP_DECERR, 0xBADC_AB1E
# AXI4 AxCACHE pairs whose two values are both non-reserved and complement each
# other (IHI 0022 A4.4), so every bit moves both ways.
CACHE_PAIRS = ((0b0000, 0b1111), (0b1111, 0b0000), (0b0001, 0b1110), (0b1110, 0b0001))
# Entropy pool write shapes (AxSIZE, byte offset in an 8-byte word): every
# strobe lane and AxSIZE[1:0] bit moves both ways.
POOL_WRITE_SHAPES = ((3, 0), (0, 4), (1, 6), (2, 4))
# Last register word of the rows whose 2-beat SI burst runs one beat past the extent.
BURST_PAST_ROWS = (
    ("dma", rr.ROW_BASE["dma"]),
    ("wdt", rr.ROW_BASE["wdt"]),
    ("cpu_ctrl", sep_reg.SEP_CPU_CTRL_REG_MAP_BASE_ADDR),
)
# Sub-word LSU targets: (name, word address, whether a changed value is written
# and the word restored after). A target without restore takes its own value.
SUBWORD_TARGETS = (
    ("scratch", sep_reg.SEP_SCRATCH_WRAP_SCRATCH_COLD_REG_MAP_BASE_ADDR, True),
    ("wdt_wkup_thold_lo", sep_reg.WDT_TIMER_WKUP_THOLD_LO_REG_ADDR, True),
    ("cpu_ctrl_nmi_vec", sep_reg.SEP_CPU_CTRL_SEP_NMI_VEC_REG_ADDR, True),
    ("spi_csid", sep_reg.SPI_CONTROLLER_CSID_REG_ADDR, True),
    ("spi_configopts", sep_reg.SPI_CONTROLLER_CONFIGOPTS_REG_ADDR, True),
    (
        "esrc_markov_thresholds",
        sep_reg.ENTROPY_SOURCE_MARKOV_TEST_PROB_THRESHOLDS_REG_ADDR,
        True,
    ),
    ("km_mbox_irq_enable", rr.KM_IRQ_ENABLE, True),
    ("dma_src_addr_lo", sep_reg.SECURE_DMA_SRC_ADDR_LO_REG_ADDR, True),
    ("otbn_intr_enable", sep_reg.OTBN_INTR_ENABLE_REG_ADDR, True),
    ("hmac_intr_enable", sep_reg.HMAC_INTR_ENABLE_REG_ADDR, True),
    ("kmac_intr_enable", sep_reg.KMAC_INTR_ENABLE_REG_ADDR, True),
    ("otbn_imem", sep_reg.OTBN_IMEM_MEM_BASE_ADDR, True),
    ("efuse_shadow", sep_reg.SEP_EFUSE_WRAP_SEP_EFUSE_MAP_REG_MAP_BASE_ADDR, False),
    (
        "efuse_program_ctrl",
        sep_reg.SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_PROGRAM_CTRL_REG_ADDR,
        False,
    ),
    ("sw_reset_n", rr.SW_RESET_N, False),
)
# A narrow read inside a peripheral register answers OKAY and a partial write
# answers SLVERR (hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:410-415;
# the watchdog block is PERIPH_BUS_ERR_STATUS.wdt, :465).
SUBWORD_GRADED = "wdt_wkup_thold_lo"
# Sub-word register targets of the other blocks with a PERIPH_BUS_ERR_STATUS bit
# (sep_cpu_ctrl.rdl:410-415): each partial write misses a byte the register owns.
SUBWORD_BRIDGE = frozenset(
    ("spi_csid", "spi_configopts", "otbn_intr_enable", "hmac_intr_enable", "kmac_intr_enable")
)
# Rows whose register block is generated from SystemRDL.
GENERATED_BLOCK_ROWS = frozenset(("reset_ctrl", "esrc", "lc"))
# Rows whose block document gives the rest of the page past the register window one
# answer, SLVERR, with no width limit (dma.adoc:58-62, watchdog.adoc:19, trng.adoc:246-248).
WINDOWED_BLOCK_ROWS = frozenset(("dma", "wdt", "csrng", "edn"))
# Sub-word targets whose unstrobed lanes are not graded: the word holds fields
# that hardware writes, or the RDL properties do not state the access.
SUBWORD_KEEP_UNGRADED = frozenset(("efuse_shadow", "efuse_program_ctrl"))
# Sub-word targets whose narrow write lands: the strobed bytes hold sw = rw bits.
SUBWORD_LANDS = frozenset(("scratch", "cpu_ctrl_nmi_vec", "esrc_markov_thresholds"))
# Sub-word access shapes: (AxSIZE, byte offset in the word).
SUBWORD_SHAPES = ((0, 1), (1, 2))
# The sub-word preload values come from their own stream, so the draws of the
# later legs keep their seed mapping.
SUBWORD_PRELOAD_SALT = 0x5357_504C
OTBN_LOAD_CHECKSUM = sep_reg.OTBN_LOAD_CHECKSUM_REG_ADDR
# LOAD_CHECKSUM record byte orders: theory_of_operation.md:449-453 fixes the 48b
# layout, not the order.
_CKSUM_ORDERS = ("little", "big")
# Target legs. Inbound entry 0 admits non-secure SI requests to the SEP local
# region. TGT_SECURE_ENTRY admits secure SI requests (AxPROT[1] = 0) to the SEP
# local region and the external window, and TGT_EXT_ENTRY admits non-secure SI
# requests to the external window; the filter matches AxPROT[1] against
# allow_ns (hw/ip/axi_filter/doc/index.adoc, Match, Then Permit).
TGT_SECURE_ENTRY = 1
TGT_EXT_ENTRY = 2
# A word of the external window above the eFuse shim window, sent out on the AXI
# extension port (hw/sys/sep/doc/fabric.adoc:172-175), aligned for a 16-beat WRAP.
EXT_PORT_ADDR = EXT_BASE + 0x100
SRAM_BASE = sep_reg.SEP_SRAM_MEM_BASE_ADDR
SRAM_SIZE = sep_reg.SEP_SRAM_MEM_SIZE
# Start of the unbacked bursts in a register page: above every register extent
# of the page, with room for 256 beats of 4 bytes before the page ends.
UNBACKED_OFF = 0x400
AXI_FIXED = 0
# AxCACHE values whose complement is also an AXI4 memory type: AxCACHE[3:2]
# is set only with AxCACHE[1] set (Arm IHI 0022, Memory types).
TGT_CACHE = (0x0, 0xF, 0x1, 0xE)
# LSU AXI IDs in an order that moves AxID[1:0] both ways. The configured LSU
# bus tag is 3 bits (RV_LSU_BUS_TAG,
# vendor/chipsalliance/Cores-VeeR-EL2/overlay/snapshots/sep/common_defines.vh:47);
# the leg uses tags 0 to 3.
TGT_LSU_IDS = (1, 2, 3, 0)
# Concurrent SI WRAP bursts to SRAM: 4 beats of 8 bytes each, one window each.
SRAM_WRAP_BURSTS = 4
SRAM_WRAP_SPAN = 32
SRAM_WRAP_MIN_OUTSTANDING = 2
# Separates the target-leg stream from the other streams of the same seed.
_TGT_SALT = 0x5447_4154
# Stream of the seeded WKUP_THOLD_LO value of the watchdog pipeline leg.
_WDT_THOLD_SALT = 0x5754_484C
# Separates the exclusive-pair, WRAP and READY-hold leg from every other stream.
_EXT_ATTR_SALT = 0x4541_5452
# Default SI request attributes of that leg; AxLOCK is set per access.
_PLAIN_ATTRS = {"prot": SI_PROT, "user": 0, "cache": 0, "qos": 0, "region": 0}
# Separates the eFuse register leg from every other stream.
_EFUSE_REG_SALT = 0x4546_5247
# eFuse interface controller registers of that leg: every field sw = rw, hw = r
# (hw/ip/efuse/regs/efuse_interface_ctrl.rdl:161-176, 178-193, 195-204, 206-215).
EFUSE_RD_TIMEOUT = sep_reg.SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_READ_REQ_TIMEOUT_REG_ADDR
EFUSE_HOLD_REGS = (
    EFUSE_RD_TIMEOUT,
    sep_reg.SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_PROGRAM_REQ_TIMEOUT_REG_ADDR,
    sep_reg.SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_PROGRAM_ADDR_REG_ADDR,
    sep_reg.SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_READ_ADDR_REG_ADDR,
)
# Writes per AxID of the eFuse BREADY-hold batch, on four IDs that differ in the
# low two bits. The batch never puts two write responses in the eFuse wrapper
# multiplexer B spill: the sysperiph crossbar demultiplexer stops every AW once one
# AxID has four writes outstanding (MaxMstTrans 4,
# hw/sys/sep/rtl/crossbars/sep_system_peripherals_xbar_pkg.sv:206;
# vendor/pulp-platform/axi/upstream/src/axi_demux_id_counters.sv:69), so later AWs
# wait in spill registers above it and the buffers below it take the responses.
EFUSE_HOLD_WRITES = 5
# BREADY hold of that batch, in clk_i cycles: well past the time the twenty
# writes take to reach the register file.
EFUSE_B_HOLD = 2048
# Beats of the long shim write: 64-bit beats, 1 KiB in one 4 KiB page
# (IHI 0022 A3.4.1), 256 beats after the 32-bit downsizer.
SHIM_LONG_BEATS = 128
assert SHIM_WORD % AXI_PAGE + 8 * SHIM_LONG_BEATS <= AXI_PAGE


def _load_checksum_golden(writes: list[tuple[int, int, int]], order: str) -> int:
    """CRC-32-IEEE over 48b ``{imem, idx[14:0], wdata}`` records (theory_of_operation.md:447-453)."""
    crc = 0
    for imem, idx, wdata in writes:
        rec = ((imem & 1) << 47) | ((idx & 0x7FFF) << 32) | (wdata & 0xFFFF_FFFF)
        crc = binascii.crc32(rec.to_bytes(6, order), crc)
    return crc


def _kmac_prefix_count() -> int:
    """Number of KMAC PREFIX registers in the generated register map."""
    n = 0
    while True:
        try:
            KMAC.addr(f"PREFIX_{n}_")
        except KeyError:
            return n
        n += 1


_HMAC_POLL = 200

# Hole neighbours: a stable register of the same unit with no read side effect.
HOLE_NEIGHBOUR_NAME = {
    "otbn": "INTR_ENABLE",
    "esrc": "MIN_ENTROPY_H",
    "abr": "INTR_BLOCK_RF_NOTIF_INTR_EN_R",
}


def _hex(v: int | None) -> str:
    return "none" if v is None else f"0x{v:x}"


async def _capture_axcache(channel: str) -> int:
    """AxCACHE of the next ``channel`` (``ar`` or ``aw``) handshake on the LSU port.

    ``s_axi_*`` is the bus that drives the DUT LSU request, so the value is the
    AxCACHE the DUT receives, not the value the leaf asked for.
    """
    dut = cocotb.top
    valid = getattr(dut, f"s_axi_{channel}valid")
    ready = getattr(dut, f"s_axi_{channel}ready")
    cache = getattr(dut, f"s_axi_{channel}cache")
    while True:
        await RisingEdge(dut.clk_i)
        if valid.value == 1 and ready.value == 1:
            return int(cache.value)


async def _capture_si(channel: str, fields: tuple[str, ...]) -> dict[str, int]:
    """``fields`` of the next ``channel`` handshake (``ar``, ``aw`` or ``w``) on the SI port.

    ``m_axi_*`` is the bus that drives the SEP inbound request, and the handshake
    completes only when the DUT raises READY, so the values are the request the
    DUT accepted.
    """
    dut = cocotb.top
    valid = getattr(dut, f"m_axi_{channel}valid")
    ready = getattr(dut, f"m_axi_{channel}ready")
    sig = {f: getattr(dut, f"m_axi_{channel}{f}") for f in fields}
    while True:
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        if valid.value == 1 and ready.value == 1:
            return {f: int(v.value) for f, v in sig.items()}


def _si_obs() -> dict[str, int]:
    """Zeroed counters of ``_watch_si_depth``."""
    keys = ("rd_max", "wr_max", "r_wait", "b_wait", "r_low", "b_low", "aw_lead", "w_lag")
    return dict.fromkeys(keys, 0)


async def _watch_si_depth(obs: dict[str, int]) -> None:
    """Most accesses outstanding together on the SI pins, per direction, the
    cycles a response waited on READY, the cycles with RREADY and BREADY low before
    the first R and B handshake (``r_low``, ``b_low``), and the cycles from the first
    AW handshake to the first W handshake (``aw_lead``) and from the first AWVALID to
    the first WVALID (``w_lag``)."""
    dut = cocotb.top

    def hi(name: str) -> bool:
        return getattr(dut, f"m_axi_{name}").value == 1

    rd = wr = 0
    aw_seen = w_seen = awvalid_seen = wvalid_seen = r_seen = b_seen = False
    while True:
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        rd += hi("arvalid") and hi("arready")
        wr += hi("awvalid") and hi("awready")
        if aw_seen and not w_seen:
            obs["aw_lead"] += 1
        if awvalid_seen and not wvalid_seen:
            obs["w_lag"] += 1
        awvalid_seen = awvalid_seen or hi("awvalid")
        wvalid_seen = wvalid_seen or hi("wvalid")
        aw_seen = aw_seen or (hi("awvalid") and hi("awready"))
        w_seen = w_seen or (hi("wvalid") and hi("wready"))
        obs["rd_max"] = max(obs["rd_max"], rd)
        obs["wr_max"] = max(obs["wr_max"], wr)
        r_seen = r_seen or (hi("rvalid") and hi("rready"))
        b_seen = b_seen or (hi("bvalid") and hi("bready"))
        obs["r_low"] += not r_seen and not hi("rready")
        obs["b_low"] += not b_seen and not hi("bready")
        if hi("rvalid"):
            if hi("rready"):
                rd -= hi("rlast")
            else:
                obs["r_wait"] += 1
        if hi("bvalid"):
            if hi("bready"):
                wr -= 1
            else:
                obs["b_wait"] += 1


async def _watch_si_resp_ids(log: list[tuple[str, int | None, bool]]) -> None:
    """Append ``("b", BID, True)`` for every B handshake and ``("r", RID, RLAST)``
    for every R beat handshake on the SI pins; an ID with an X or Z bit is None.

    Entries land in the ReadOnly phase of the handshake edge, so a caller that
    resumes on that edge waits one more rising edge before it reads the log."""
    dut = cocotb.top
    while True:
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        for ch, id_sig, last in (
            ("b", dut.m_axi_bid, None),
            ("r", dut.m_axi_rid, dut.m_axi_rlast),
        ):
            if getattr(dut, f"m_axi_{ch}valid").value != 1:
                continue
            if getattr(dut, f"m_axi_{ch}ready").value != 1:
                continue
            try:
                rid = int(id_sig.value)
            except ValueError:
                rid = None
            log.append((ch, rid, last is None or last.value == 1))


async def _feed_ext_reply(channel: str, codes: list[int]) -> None:
    """Set the reply of the bench extension port responder for each port
    ``channel`` handshake (``aw`` or ``ar``) in turn: ``codes[k]`` answers the k-th.

    The responder samples ``ext_port_rsp_bresp_i`` or ``ext_port_rsp_rresp_i`` at
    the port handshake (SEP_TB_ARCH, AXI Extension port responder), so the next
    code goes in on the rising edge that completes the handshake. R beat k takes
    lane ``[2k +: 2]`` of the 16-bit RRESP input and beat 8 wraps to lane 0, so a
    read code fills all eight lanes and every beat of the burst carries it. After
    the last handshake the reply returns to OKAY."""
    top = cocotb.top
    valid = getattr(top, f"pr_ext_{channel}valid_o")
    ready = getattr(top, f"pr_ext_{channel}ready_o")
    reply = top.ext_port_rsp_bresp_i if channel == "aw" else top.ext_port_rsp_rresp_i
    for code in codes:
        reply.value = code if channel == "aw" else code * 0x5555
        while True:
            await FallingEdge(top.clk_i)
            await ReadOnly()
            if valid.value == 1 and ready.value == 1:
                break
        await RisingEdge(top.clk_i)
    reply.value = OKAY


def _attr_txt(attrs: dict[str, int | None] | None) -> str:
    if attrs is None:
        return "none"
    return " ".join(f"{k}={_hex(v)}" for k, v in attrs.items())


def _reg_named(key: str, name: str) -> rr.Reg:
    return next(r for r in rr.row_regs(key) if r.name == name)


@pyuvm.test()
class sep_fabric_row_response_matrix_test(sep_base_test):
    """Every graded address-map row cell, the OTBN AxCACHE cells and the crypto burst rule."""

    required_evidence = (
        "CHK-ROW",
        "CHK-ROW-NOALIAS",
        "CHK-ROW-WIDTH",
        "CHK-ROW-CACHE",
        "CHK-ROW-KM",
        "CHK-ROW-KM-BASE",
        "CHK-ROW-KM-PUSH",
        "CHK-ROW-BURST",
        "CHK-ROW-BURST-CONTROL",
        "CHK-ROW-BURST-WRAP",
        "CHK-ROW-POOL-W",
        "CHK-ROW-POOL-UNMAPPED",
        "CHK-ROW-SPI-BURST",
        "CHK-ROW-SPI-BURST-CONTROL",
        "CHK-SI-ID-ECHO",
        "CHK-ROW-FILTER-SRC",
        "CHK-ROW-FABRIC-CSR",
        "CHK-OTBN-IMEM-SUBWORD-CRC",
        "CHK-ROW-SIZE3",
        "CHK-REG-SUBWORD-KEEP",
        "CHK-REG-SUBWORD-WDT",
        "CHK-REG-SUBWORD-BRIDGE",
        "CHK-ROW-ATTR-WRITE",
        "CHK-ROW-REGPAGE-BURST-PROTO",
        "CHK-ROW-REGPAGE-LOCK",
        "CHK-ROW-MBOX-UNLOCK",
        "CHK-ROW-ATTR-CELL",
        "CHK-ROW-EXT-FWD",
        "CHK-ROW-EXT-SHIM",
        "CHK-ROW-TGT-W",
        "CHK-ROW-TGT-POOL",
        "CHK-ROW-TGT-TRNG",
        "CHK-ROW-TGT-EXT",
        "CHK-ROW-TGT-EXT-ATTR",
        "CHK-ROW-TGT-CRYPTO-BURST",
        "CHK-ROW-LSU-ID",
        "CHK-ROW-SRAM-WRAP",
        "CHK-ROW-WDT-PIPE",
        "CHK-ROW-WDT-EXCL",
        "CHK-ROW-SHIM-HOLD",
        "CHK-ROW-EXT-HOLD",
        "CHK-ROW-EFUSE-LOCK",
        "CHK-ROW-EFUSE-HOLD",
    )

    # ------------------------------------------------------------------ access
    async def _lsu(
        self,
        op: SepAxiOp,
        addr: int,
        *,
        size: int = 2,
        wdata: int = 0,
        cache: int | None = None,
        expect: str = "ok",
        axi_id: int = 0,
        lsu_shape: bool = False,
    ) -> tuple[int, int]:
        """One LSU access. ``expect``: ``ok`` (OKAY required), ``err`` (graded
        error; the caller checks the code), ``any`` (logged only). The BID or RID
        of the response is kept in ``lsu_resp_id``. ``lsu_shape``: the request
        carries the attributes the VeeR EL2 LSU drives (``lsu_attrs``), AxPROT
        ``AXPROT_LSU`` and AxUSER ``SEP_SOURCE_ID``; ``cache`` must then be None."""
        length = 1 << size
        if lsu_shape:
            assert cache is None, "lsu_shape derives AxCACHE from AxSIZE"
            attrs = lsu_attrs(addr, size, write=op is SepAxiOp.WRITE)
            prot, user = AXPROT_LSU, SEP_SOURCE_ID
        else:
            attrs = None if cache is None else {"cache": cache}
            prot, user = None, 0
        mon = self.env.axi_monitor
        kw = {}
        if expect == "err":
            kw["expect_error"] = True
            kw["allow_unverified_write_resp"] = op is SepAxiOp.WRITE
        elif expect == "any":
            if op is SepAxiOp.READ:
                kw["allow_ungraded_read_resp"] = True
            else:
                kw["allow_unverified_write_resp"] = True
        if expect != "ok":
            mon.arm_expected_decerr(1)
            if op is SepAxiOp.READ:
                mon.open_error_rdata_window()
        seq = SepAxiAccessSeq(
            f"row_lsu_{op.value}_0x{addr:08x}",
            op=op,
            addr=addr,
            wdata=wdata & ((1 << (8 * length)) - 1),
            length=length,
            size=size,
            prot=prot,
            user=user,
            attrs=attrs,
            axi_id=axi_id,
            **kw,
        )
        try:
            await self.start_seq(seq)
        finally:
            if expect != "ok" and op is SepAxiOp.READ:
                mon.close_error_rdata_window()
        if expect != "ok" and seq.resp_code != DECERR:
            mon.release_expected_decerr(1)
        if expect == "ok" and not seq.resp_ok:
            raise AssertionError(f"LSU {op.value} 0x{addr:08x} answered {_RN.get(seq.resp_code)}")
        self.lsu_resp_id = seq.resp_id
        return seq.resp_code, seq.rdata

    async def _si(
        self,
        op: SepAxiOp,
        addr: int,
        *,
        size: int = 2,
        wdata: int = 0,
        length: int | None = None,
        burst: int | None = None,
        prot: int = SI_PROT,
        user: int = 0,
        attrs: dict[str, int] | None = None,
        rng: SepSeededRng | None = None,
        axi_id: int | None = None,
    ) -> SepAxiAccessSeq:
        """One SI access through inbound entry 0 with ``axi_id``, or a non-zero
        AxID drawn from ``rng`` (the cell-walk stream when None)."""
        length = (1 << size) if length is None else length
        mon = self.env.ext_axi_monitor
        if op is SepAxiOp.READ:
            mon.open_error_rdata_window()
        if axi_id is None:
            axi_id = (rng or self.rng).randrange(1, 64)
        seq = SepAxiAccessSeq(
            f"row_si_{op.value}_0x{addr:08x}",
            op=op,
            addr=addr,
            wdata=wdata & ((1 << (8 * length)) - 1),
            length=length,
            size=size,
            burst=burst,
            prot=prot,
            user=user,
            attrs=attrs,
            axi_id=axi_id,
            allow_unverified_write_resp=op is SepAxiOp.WRITE,
        )
        try:
            await self.start_ext_seq(seq)
        finally:
            if op is SepAxiOp.READ:
                mon.close_error_rdata_window()
        assert not seq.timed_out, (
            f"CHK-SI-ID-ECHO FAIL: SI {op.value} 0x{addr:08x} returned no response"
        )
        if seq.resp_id == axi_id:
            self.si_id_ok += 1
        else:
            self.si_id_bad += 1
            self._fail(
                "CHK-SI-ID-ECHO",
                f"SI {op.value} 0x{addr:08x} resp={_RN.get(seq.resp_code)} "
                f"{'RID' if op is SepAxiOp.READ else 'BID'}={seq.resp_id} expected {axi_id}",
            )
        return seq

    def _batch_start(self) -> tuple[list[tuple[str, int | None, bool]], object]:
        """Open a BID/RID log of the SI pins for one batch of VIP accesses."""
        log: list[tuple[str, int | None, bool]] = []
        return log, cocotb.start_soon(_watch_si_resp_ids(log))

    async def _batch_ids(self, tag: str, op: SepAxiOp, issued: list[int], log: list, watch) -> None:
        """CHK-SI-ID-ECHO for a batch of SI accesses issued together.

        Every B handshake (writes) or R beat (reads) of the batch carries an
        issued AxID, and the completing handshakes (B, or R with RLAST) carry the
        issued AxIDs once per request. The VIP pairs each response with a request
        by its ID, so this multiset match is the ID of each request's response."""
        await RisingEdge(cocotb.top.clk_i)
        watch.kill()
        ch = "r" if op is SepAxiOp.READ else "b"
        beats = [rid for c, rid, _l in log if c == ch]
        done = [rid for c, rid, last in log if c == ch and last]
        want = Counter(issued)
        got = Counter(done)
        matched = sum((want & got).values())
        stray = [rid for rid in beats if rid not in want]
        line = (
            f"{tag} dir={'R' if ch == 'r' else 'W'} issued={issued} "
            f"{'RID' if ch == 'r' else 'BID'}={done} beats={len(beats)} stray={stray}"
        )
        if got == want and not stray:
            self.si_id_ok += len(issued)
            self.si_id_batch += len(issued)
        else:
            self.si_id_bad += max(1, len(issued) - matched)
            self._fail("CHK-SI-ID-ECHO", line)

    # ------------------------------------------------------------- bookkeeping
    def _walk(self, row: str, kind: str, d: str, init: str) -> None:
        self.walked.add((row, kind, d, init))

    def _fail(self, chk: str, line: str) -> None:
        """Record a FAIL: close the window and drop every held sample first."""
        close_graded_window(self.logger)
        set_row_pass(ROW_PASS_DROP, self.logger)
        self.logger.error("%s FAIL: %s", chk, line)
        self.fails.append(f"{chk}: {line}")

    def _ctrl(self, name: str, ok: bool, line: str) -> bool:
        """Log one control; a missing control is a recorded failure."""
        if ok:
            self.logger.info("CTRL-%s LOG: seed=%d %s", name, self.random_seed(), line)
        else:
            close_graded_window(self.logger)
            set_row_pass(ROW_PASS_DROP, self.logger)
            self.logger.error("CTRL-MISSING %s: seed=%d %s", name, self.random_seed(), line)
            self.fails.append(f"CTRL-MISSING {name}: {line}")
        return ok

    def _abort(self, chk: str, line: str) -> None:
        """A FAIL that ends the leaf."""
        self._fail(chk, line)
        raise AssertionError(f"{chk} FAIL: {line}")

    # --------------------------------------------------------------- FCOV gate
    def _open(self) -> None:
        """Open the window of this leaf; never again after a FAIL."""
        if not self.fails:
            open_graded_window(_TEST, self.logger)

    def _close(self) -> None:
        close_graded_window(self.logger)

    async def _label(self, value: int) -> None:
        set_row_pass(value)
        await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)
        set_row_pass(0)
        await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)

    async def _begin(self) -> None:
        """Start a graded instance: drop every sample held since the last release."""
        if not self.fails:
            await self._label(ROW_PASS_DROP)

    async def _release(self, *, cache: bool = False) -> None:
        """Release the held samples of an instance after all its checks passed.

        ``cache``: the instance is one of the OTBN cache leg, so its OTBN
        AxCACHE cells sample too; every other release drops them."""
        if not self.fails:
            await self._label(ROW_PASS_RELEASE_CACHE if cache else ROW_PASS_RELEASE)
            self.released += 1

    def _row_line(self, ok: bool, line: str) -> None:
        if ok:
            self.logger.info("CHK-ROW PASS: %s", line)
        else:
            self._fail("CHK-ROW", line)

    def _grade_cell(
        self, row: str, kind: str, init: str, op: SepAxiOp, addr: int, resp: int, rdata: int, wdata
    ) -> None:
        exp = rr.expected_cell(addr, "r" if op is SepAxiOp.READ else "w")
        d = "R" if op is SepAxiOp.READ else "W"
        got = rdata & 0xFFFF_FFFF
        ok = resp == exp.resp and (exp.rdata is None or got == exp.rdata)
        self._row_line(
            ok,
            f"row={row} kind={kind} init={init} dir={d} size=2 addr=0x{addr:08x} "
            f"wdata={'na' if wdata is None else f'0x{wdata:08x}'} resp={_RN.get(resp)} "
            f"rdata=0x{got:08x} expect={_RN[exp.resp]}/"
            f"{'na' if exp.rdata is None else f'0x{exp.rdata:08x}'}",
        )
        self._walk(row, kind, d, init)

    def _log_size3(
        self, row: str, kind: str, resp: int, rdata: int, d: str, chk: str | None = None
    ) -> None:
        self.logger.info(
            "INFO-ROW-SIZE3 LOG: row=%s kind=%s dir=%s size=3 resp=%s rdata=0x%016x graded=%d%s",
            row,
            kind,
            d,
            _RN.get(resp),
            rdata,
            chk is not None,
            "" if chk is None else f" chk={chk}",
        )

    def _expect_reg(self, addr: int) -> int:
        return self.regval.get(addr, rr.word_reset(addr))

    async def _lsu_write_reg(
        self, addr: int, wdata: int, tag: str, *, lsu_shape: bool = False
    ) -> tuple[int, int, int]:
        """In-extent LSU write and read-back; returns (read, expected, mask)."""
        await self._lsu(SepAxiOp.WRITE, addr, wdata=wdata, lsu_shape=lsu_shape)
        exp, mask = rr.write_readback(addr, self._expect_reg(addr), wdata)
        _r, got = await self._lsu(SepAxiOp.READ, addr, lsu_shape=lsu_shape)
        self.regval[addr] = exp
        if (got & mask) != (exp & mask):
            raise AssertionError(
                f"{tag}: 0x{addr:08x} read 0x{got & mask:08x} after a write of 0x{wdata:08x}, "
                f"expected 0x{exp & mask:08x} (field_mask=0x{mask:08x})"
            )
        return got, exp, mask

    # --------------------------------------------------------------- bring-up
    async def _bring_up(self) -> None:
        image = self.select_efuse_image(
            lc_raw=LC_PROD, fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS}
        )
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        # The image carries no SEC_DIS token, so the golden takes SEC_DIS 0 from
        # the image, not from the DUT.
        feat = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, sec_dis=0)
        self.feat_golden = feat
        self.regval[rr.LC_LIVE] = feat >> 32
        ctl = SepLccFeatCtrlCheckSeq(feat)
        await self.start_seq(ctl)
        self.logger.info(
            "INFO-ROW-BRINGUP LOG: feat_ctrl=0x%016x golden=0x%016x sep_debug=%d",
            ctl.feat_ctrl,
            feat,
            ctl.sep_debug,
        )

    async def _program_entry(self, src_id: int = 0) -> None:
        bank = SepFilterBank(self, "in")
        await bank.program(
            0,
            FilterEntry(
                start=_SEP_LOCAL[0],
                end=_SEP_LOCAL[1],
                enabled=True,
                read_allowed=True,
                write_allowed=True,
                allow_ns=bool((SI_PROT >> 1) & 1),
                allow_burst=True,
                src_id=src_id,
            ),
        )
        # The Reserved-row DECERR cells take entry 0 as covering the whole SEP
        # local window, so its range must read back as programmed.
        _, rb_s, rb_e = await bank.read_entry(0)
        want_s, want_e = _SEP_LOCAL[0] & FILTER_ADDR_MASK, _SEP_LOCAL[1] & FILTER_ADDR_MASK
        line = (
            f"rb_start=0x{rb_s:x} rb_end=0x{rb_e:x} want_start=0x{want_s:x} want_end=0x{want_e:x}"
        )
        if (rb_s, rb_e) != (want_s, want_e):
            self.logger.error("CTRL-ROW-FILTER-RANGE FAIL (control not met): %s", line)
            raise AssertionError(f"CTRL-ROW-FILTER-RANGE control not met: {line}")
        self.logger.info("CTRL-ROW-FILTER-RANGE: %s", line)

    # ---------------------------------------------------------------- inventory
    def _inventory(self) -> set[tuple[str, str, str, str]]:
        inv: set[tuple[str, str, str, str]] = set()
        for d in ("R", "W"):
            inv.add(("reset_ctrl", "past", d, "LSU"))
            inv.add((f"rsvd_{rr.past_bounds('reset_ctrl')[2]:08x}", "reserved", d, "LSU"))
            for base in rr.RESERVED_BASES:
                rr.reserved_row(base)
                inv.add((f"rsvd_{base:08x}", "reserved", d, "SI"))
            for k in rr.HOLE_ROWS:
                inv.add((k, "hole", d, "SI"))
            for k in rr.PAST_ROWS:
                inv.add((k, "past", d, "SI"))
            inv.add(("km_mbox", "past", d, "SI"))
            for k in rr.BURST_ROWS:
                for kind in ("reg", "hole"):
                    inv.add((k, f"burst_{kind}", d, "SI"))
        inv.add(("reset_ctrl", "live", "R", "LSU"))
        for k in rr.LIVE_SI_ROWS:
            inv.add((k, "live", "R", "SI"))
        inv.add(("pool", "write", "W", "SI"))
        inv.add(("pool", "past", "R", "SI"))
        for d in ("R", "W"):
            inv.add(("spi_host", "burst_cross", d, "SI"))
        return inv

    # -------------------------------------------------------------------- legs
    async def _reset_ctrl_leg(self) -> None:
        """Steps 4 to 6: reset-control cells, the control and the no-alias draws."""
        await self._begin()
        resp, ref = await self._lsu(SepAxiOp.READ, rr.SW_RESET_N)
        got = ref & rr.SW_RESET_N_FIELDS
        self._row_line(
            resp == OKAY and got == rr.SW_RESET_N_REF,
            f"row=reset_ctrl kind=live init=LSU dir=R size=2 addr=0x{rr.SW_RESET_N:08x} "
            f"wdata=na resp={_RN.get(resp, resp)} rdata=0x{ref & 0xFFFF_FFFF:08x} expect=OKAY/0x{rr.SW_RESET_N_REF:02x} "
            f"field_mask=0x{rr.SW_RESET_N_FIELDS:02x} lsu_before=na lsu_after=na "
            f"rsvd=0x{ref & ~rr.SW_RESET_N_FIELDS & 0xFFFF_FFFF:08x}",
        )
        self._walk("reset_ctrl", "live", "R", "LSU")
        await self._release()
        first, last, nxt = rr.past_bounds("reset_ctrl")
        rr.reserved_row(nxt)
        drawn = (first + 8) + 8 * self.rng.randrange(0, ((last - 8) - (first + 8)) // 8 + 1)
        pairs = (first, drawn, last, nxt)
        self.logger.info("INFO-ROW-RAND LOG: reset_ctrl drawn pair 0x%08x", drawn)
        for op in (SepAxiOp.READ, SepAxiOp.WRITE):
            d = "R" if op is SepAxiOp.READ else "W"
            for word in pairs:
                row = "reset_ctrl" if word < nxt else f"rsvd_{nxt:08x}"
                kind = "past" if word < nxt else "reserved"
                for a in (word, word + 4):
                    wd = ((self.rng.getrandbits(25) << 7) | 0x01) if op is SepAxiOp.WRITE else None
                    await self._begin()
                    resp, rdata = await self._lsu(op, a, wdata=wd or 0, expect="err")
                    self._grade_cell(row, kind, "LSU", op, a, resp, rdata, wd)
                    await self._release()
                # Outside the FCOV cells: the next _begin() drops its samples.
                resp, rdata = await self._lsu(
                    op, word, size=3, wdata=self.rng.getrandbits(64), expect="any"
                )
                chk = self._grade_width(row, kind, "LSU", op, 3, word, resp, rdata)
                self._log_size3(row, kind, resp, rdata, d, chk)
        # Step 5: the reset-control control, before the no-alias draws, so a
        # reference that cannot change fails before any no-alias sample is held.
        # In-extent writes change the read.
        for value in (rr.SW_RESET_N_REF & ~HMAC_SW_RST_N, rr.SW_RESET_N_REF):
            await self._begin()
            await self._lsu(SepAxiOp.WRITE, rr.SW_RESET_N, wdata=value)
            _r, back = await self._lsu(SepAxiOp.READ, rr.SW_RESET_N)
            if back & rr.SW_RESET_N_FIELDS != value:
                self._abort(
                    "CHK-ROW-NOALIAS",
                    f"control write of SW_RESET_N=0x{value:02x} read back "
                    f"0x{back & rr.SW_RESET_N_FIELDS:02x}; the reference cannot show an alias",
                )
            self.logger.info(
                "CTRL-ROW-NOALIAS LOG: unit=reset_ctrl wrote=0x%02x read=0x%02x",
                value,
                back & rr.SW_RESET_N_FIELDS,
            )
            await self._release()
        self.noalias_ctl.add("reset_ctrl")
        # Step 6: no-alias draws in the gap at AxSIZE 0, 1, 2 and 3.
        for size in (0, 1, 2, 3):
            for _ in range(2):
                n = 1 << size
                # AxSIZE 0 and 1 draw 4-byte-aligned addresses, so the data
                # lies on the byte lanes of SW_RESET_N[6:0].
                step = max(n, 4)
                lo = (first + step - 1) & ~(step - 1)
                a = lo + step * self.rng.randrange(0, (nxt - lo) // step)
                wd = (self.rng.getrandbits(8 * n - 7) << 7) | 0x01
                expect = "err" if size == 2 else "any"
                await self._begin()
                resp, rdata = await self._lsu(SepAxiOp.WRITE, a, size=size, wdata=wd, expect=expect)
                if size == 2:
                    self._grade_cell("reset_ctrl", "past", "LSU", SepAxiOp.WRITE, a, resp, 0, wd)
                else:
                    self.logger.info("INFO-ROW-NOALIAS-DRAW LOG: addr=0x%08x size=%d", a, size)
                    self._grade_width("reset_ctrl", "past", "LSU", SepAxiOp.WRITE, size, a, resp, 0)
                _r, after = await self._lsu(SepAxiOp.READ, rr.SW_RESET_N)
                self._noalias(
                    "reset_ctrl",
                    a - rr.SW_RESET_N,
                    rr.SW_RESET_N,
                    rr.SW_RESET_N_REF,
                    after & rr.SW_RESET_N_FIELDS,
                    wd,
                )
                # The FCOV cells are 32-bit accesses, so only an AxSIZE 2 draw
                # releases its samples; the next _begin() drops the others.
                if size == 2:
                    await self._release()

    def _noalias(self, unit: str, off: int, live: int, before: int, after: int, wd: int) -> None:
        line = (
            f"unit={unit} off=0x{off & 0xFFFF_FFFF:x} live=0x{live:08x} before=0x{before:x} "
            f"after=0x{after:x} wdata=0x{wd:x}"
        )
        if after == before:
            self.logger.info("CHK-ROW-NOALIAS PASS: %s", line)
        else:
            self._fail("CHK-ROW-NOALIAS", line)
        self.noalias_draws[unit] += 1

    async def _wait_hmac(self) -> None:
        """Step 7: HMAC CFG answers OKAY again after the HMAC domain reset."""
        for i in range(_HMAC_POLL):
            resp, _d = await self._lsu(SepAxiOp.READ, rr.HMAC_CFG, expect="any")
            if resp == OKAY:
                self.logger.info("INFO-ROW-HMAC-READY LOG: CFG OKAY after %d read(s)", i + 1)
                return
            await ClockCycles(cocotb.top.clk_i, 20)
        raise AssertionError(f"HMAC CFG did not answer OKAY in {_HMAC_POLL} reads")

    async def _program_refs(self) -> None:
        """Step 8: the HMAC CFG and KMAC PREFIX references."""
        _r, cur = await self._lsu(SepAxiOp.READ, rr.HMAC_CFG)
        self.regval[rr.HMAC_CFG] = cur & 0xFFFF_FFFF
        hval = rr.hmac_cfg_reference(self.rng)
        await self._lsu_write_reg(rr.HMAC_CFG, hval, "HMAC CFG reference")
        k = self.rng.randrange(0, _kmac_prefix_count())
        self.kmac_ref = KMAC.addr(f"PREFIX_{k}_")
        kval = self.rng.randrange(1, 1 << 32)
        await self._lsu_write_reg(self.kmac_ref, kval, "KMAC PREFIX reference")
        self.logger.info(
            "INFO-ROW-REF LOG: hmac_cfg=0x%08x kmac_prefix[%d]@0x%08x=0x%08x",
            self.regval[rr.HMAC_CFG],
            k,
            self.kmac_ref,
            self.regval[self.kmac_ref],
        )

    async def _lsu_cache(
        self, op: SepAxiOp, addr: int, cache: int, *, wdata: int = 0
    ) -> tuple[int, int, int | None]:
        """One OKAY LSU access with AxCACHE ``cache``; also returns the AxCACHE
        of its address handshake on the LSU port (None when none was seen)."""
        hs = cocotb.start_soon(_capture_axcache("aw" if op is SepAxiOp.WRITE else "ar"))
        resp, data = await self._lsu(op, addr, wdata=wdata, cache=cache)
        return resp, data, take_handshake(hs)

    async def _otbn_cache_leg(self) -> None:
        """Step 9: OTBN register access with AxCACHE 0x0, 0x2, 0x3 and 0xF."""
        ie = OTBN.addr("INTR_ENABLE")
        done = OTBN.field_mask("INTR_ENABLE", "done")
        st = OTBN.addr("STATUS")
        for c in (0x0, 0x2, 0x3, 0xF):
            # Every access below answers OKAY or _lsu raises; the read-back
            # check and the AxCACHE seen on the bus release the instance.
            await self._begin()
            rresp, v, ar0 = await self._lsu_cache(SepAxiOp.READ, ie, c)
            w = (~v) & done
            bresp, _, aw = await self._lsu_cache(SepAxiOp.WRITE, ie, c, wdata=w)
            _r, back, ar1 = await self._lsu_cache(SepAxiOp.READ, ie, c)
            _s, _sv, ar2 = await self._lsu_cache(SepAxiOp.READ, st, c)
            self.regval[ie] = w
            bus = (ar0, aw, ar1, ar2)
            line = (
                f"init=LSU cache=0x{c:x} bus arcache={[_hex(x) for x in (ar0, ar1, ar2)]} "
                f"awcache={_hex(aw)} rresp={_RN[rresp]} bresp={_RN[bresp]} "
                f"readback=0x{back & done:x}"
            )
            if (back & done) == w and all(x == c for x in bus):
                self.logger.info("CHK-ROW-CACHE PASS: %s", line)
                await self._release(cache=True)
            else:
                self._fail("CHK-ROW-CACHE", line + f" written=0x{w:x}")

    async def _reserved_leg(self) -> None:
        """Step 10: every Reserved row of the SEP Local region from SI."""
        bases = list(rr.RESERVED_BASES)
        self.rng.shuffle(bases)
        for base in bases:
            row = rr.map_row(base)
            mid = base + 8 + 8 * self.rng.randrange(0, (row.end - 15 - base - 8) // 8 + 1)
            words = (base, row.end - 7, mid)
            self.logger.info("INFO-ROW-RAND LOG: rsvd_%08x words %s", base, [hex(w) for w in words])
            for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                d = "R" if op is SepAxiOp.READ else "W"
                for word in words:
                    for a in (word, word + 4):
                        wd = self.rng.getrandbits(32) if op is SepAxiOp.WRITE else None
                        await self._begin()
                        s = await self._si(op, a, wdata=wd or 0)
                        self._grade_cell(
                            f"rsvd_{base:08x}", "reserved", "SI", op, a, s.resp_code, s.rdata, wd
                        )
                        await self._release()
                    s = await self._si(op, word, size=3, wdata=self.rng.getrandbits(64))
                    self._log_size3(f"rsvd_{base:08x}", "reserved", s.resp_code, s.rdata, d)

    async def _hole_leg(self) -> None:
        """Steps 11 and 12: the hole-write control, then the hole cells from SI with the neighbour compare."""
        units = list(rr.HOLE_ROWS)
        self.rng.shuffle(units)
        for unit in units:
            word = self.rng.choice(rr.hole_words(unit))
            if unit == "hmac":
                nb = rr.HMAC_CFG
            elif unit == "kmac":
                nb = self.kmac_ref
            else:
                nb = _reg_named(unit, HOLE_NEIGHBOUR_NAME[unit]).addr
            # Entry read of the neighbour, outside the window.
            self._close()
            _r, before = await self._lsu(SepAxiOp.READ, nb)
            reg = rr.reg_by_word()[nb]
            mask = reg.word_mask(nb)
            exp_nb = self._expect_reg(nb)
            if (before & mask) != (exp_nb & mask):
                self._abort(
                    "CHK-ROW",
                    f"{unit} neighbour 0x{nb:08x} read 0x{before & mask:x} before "
                    f"the hole access, model 0x{exp_nb & mask:x}",
                )
            comp = (~before) & 0xFFFF_FFFF
            self.logger.info(
                "INFO-ROW-RAND LOG: %s hole word 0x%08x neighbour 0x%08x", unit, word, nb
            )
            # Step 11: the hole-write control on the same neighbour, window
            # closed, before the hole writes: a neighbour whose read cannot
            # change fails before any hole sample is held. The restore puts
            # the entry value back for the compare of step 12.
            got, exp, _m = await self._lsu_write_reg(nb, comp, f"{unit} hole-write control")
            if (got & mask) == (before & mask):
                self._abort(
                    "CHK-ROW",
                    f"{unit} control write of 0x{comp:08x} to 0x{nb:08x} did not "
                    f"change its read (0x{got & mask:x}); a landed hole write would not show",
                )
            self.logger.info(
                "CTRL-ROW-HOLE LOG: unit=%s neighbour=0x%08x wrote=0x%08x read=0x%x before=0x%x",
                unit,
                nb,
                comp,
                got & mask,
                before & mask,
            )
            if unit in ("hmac", "kmac"):
                self.noalias_ctl.add(unit)
            await self._lsu_write_reg(nb, before, f"{unit} neighbour restore")
            # Step 12: the hole cells, with the neighbour compare after each write.
            self._open()
            for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                d = "R" if op is SepAxiOp.READ else "W"
                for a in (word, word + 4):
                    await self._begin()
                    s = await self._si(op, a, wdata=comp)
                    self._grade_cell(
                        unit,
                        "hole",
                        "SI",
                        op,
                        a,
                        s.resp_code,
                        s.rdata,
                        comp if op is SepAxiOp.WRITE else None,
                    )
                    if op is SepAxiOp.WRITE:
                        _r, after = await self._lsu(SepAxiOp.READ, nb)
                        same = (after & mask) == (before & mask)
                        line = (
                            f"row={unit} kind=hole_neighbour init=LSU addr=0x{nb:08x} "
                            f"hole=0x{a:08x} before=0x{before & mask:x} after=0x{after & mask:x} "
                            f"wdata=0x{comp:08x} field_mask=0x{mask:x}"
                        )
                        self._row_line(same, line)
                        if unit in ("hmac", "kmac"):
                            self._noalias(unit, a - nb, nb, before & mask, after & mask, comp)
                    await self._release()
                s = await self._si(op, word, size=3, wdata=(comp << 32) | comp)
                chk = self._grade_width(unit, "hole", "SI", op, 3, word, s.resp_code, s.rdata)
                self._log_size3(unit, "hole", s.resp_code, s.rdata, d, chk)
                if unit in STRADDLE_GRADED:
                    # Both halves are holes, so the beat answers OKAY: the SLVERR of
                    # the straddle cell then comes from the past-extent half.
                    self.size3_hole_ok[(unit, d)] = self._ctrl(
                        "ROW-SIZE3",
                        s.resp_code == RESP_OKAY,
                        f"row={unit} kind=hole init=SI dir={d} size=3 addr=0x{word:08x} "
                        f"resp={_RN.get(s.resp_code)} expect=OKAY",
                    )
            self._close()
            if unit == "abr":
                # ABR has no stable register with a non-zero reset, so its live
                # word is graded at the control value, written again here with
                # the window closed and restored after the read.
                await self._lsu_write_reg(nb, comp, "abr live-word value")
                self._open()
                await self._begin()
                if await self._live_word("abr", _reg_named("abr", HOLE_NEIGHBOUR_NAME["abr"])):
                    await self._release()
                self._close()
                await self._lsu_write_reg(nb, before, "abr neighbour restore")

    async def _past_leg(self) -> None:
        """Step 13: past-extent cells from SI.

        A row whose Past Extent note bounds the unit's own decode (``C`` > ``E``)
        also takes the last word of the note's span and the first word past it,
        and the drawn pair lies past the span."""
        rows = list(rr.PAST_ROWS)
        self.rng.shuffle(rows)
        for key in rows:
            row = rr.map_row(key)
            e = row.base + row.extent
            c = row.past_from
            lo = (c + 8 + 7) & ~7
            drawn = lo + 8 * self.rng.randrange(0, (row.end - 7 - lo) // 8 + 1)
            self.logger.info(
                "INFO-ROW-RAND LOG: %s past E=0x%08x C=0x%08x drawn 0x%08x", key, e, c, drawn
            )
            pinned = (e, e + 4) if c == e else (e, e + 4, c - 4, c)
            for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                d = "R" if op is SepAxiOp.READ else "W"
                for a in dict.fromkeys((*pinned, drawn, drawn + 4)):
                    wd = self.rng.getrandbits(32) if op is SepAxiOp.WRITE else None
                    await self._begin()
                    s = await self._si(op, a, wdata=wd or 0)
                    self._grade_cell(key, "past", "SI", op, a, s.resp_code, s.rdata, wd)
                    await self._release()
                for w8 in ((e + 7) & ~7, drawn):
                    s = await self._si(op, w8, size=3, wdata=self.rng.getrandbits(64))
                    chk = self._grade_width(key, "past", "SI", op, 3, w8, s.resp_code, s.rdata)
                    self._log_size3(key, "past", s.resp_code, s.rdata, d, chk)

    async def _live_word(self, key: str, reg: rr.Reg, a: int | None = None) -> bool:
        """SI read of the word ``a`` of ``reg`` (its first word when None) between
        two LSU reads; True when CHK-ROW passed."""
        a = reg.addr if a is None else a
        mask = reg.word_mask(a)
        exp = self._expect_reg(a)
        _r, lsu_b = await self._lsu(SepAxiOp.READ, a)
        # Attributes of the drawn-attribute read of this word (_attr_read_leg).
        drawn = {
            "prot": SI_PROT | (self.rng.getrandbits(1) << 2),
            "user": self.rng.getrandbits(12),
            "cache": self.rng.getrandbits(4),
            "qos": self.rng.getrandbits(4),
            "region": self.rng.getrandbits(4),
            "lock": self.rng.getrandbits(1),
        }
        hs = cocotb.start_soon(_capture_si("ar", AX_ATTRS))
        s = await self._si(SepAxiOp.READ, a)
        default = take_handshake(hs)
        _r, lsu_a = await self._lsu(SepAxiOp.READ, a)
        if drawn == default:
            # The drawn read differs from this read on at least one attribute.
            drawn["prot"] ^= 1 << 2
        self.live_draw[key] = (reg, a, drawn)
        got = s.rdata & 0xFFFF_FFFF
        pre_ok = (lsu_b & mask) == (exp & mask) and (lsu_a & mask) == (exp & mask)
        nonzero_ok = key not in rr.NONZERO_LIVE or (exp & mask) != 0
        ok = s.resp_code == OKAY and (got & mask) == (exp & mask) and pre_ok and nonzero_ok
        self._row_line(
            ok,
            f"row={key} kind=live init=SI dir=R size=2 addr=0x{a:08x} wdata=na "
            f"resp={_RN.get(s.resp_code)} rdata=0x{got & mask:08x} expect=OKAY/0x{exp & mask:08x} "
            f"field_mask=0x{mask:08x} lsu_before=0x{lsu_b & mask:08x} "
            f"lsu_after=0x{lsu_a & mask:08x} rsvd=0x{got & ~mask & 0xFFFF_FFFF:08x} reg={reg.name} "
            f"attrs=[{_attr_txt(default)}]",
        )
        self._walk(key, "live", "R", "SI")
        return ok

    async def _stage_live(self, key: str) -> int | None:
        """Write a drawn non-zero value into the ``LIVE_STAGE`` bits of the live
        word of ``key`` and read it back; returns the value to restore, or None
        for a row with no staged word."""
        if key not in rr.LIVE_STAGE:
            return None
        addr, bits = rr.LIVE_STAGE[key]
        before = self._expect_reg(addr)
        staged = 0
        while not staged:
            staged = self.stage_rng.getrandbits(32) & bits
        await self._lsu_write_reg(addr, (before & ~bits) | staged, f"{key} live-word value")
        return before

    async def _restore_live(self, key: str, before: int | None) -> None:
        """Write the value from before ``_stage_live`` back and read it back."""
        if before is None:
            return
        addr = rr.LIVE_STAGE[key][0]
        staged = self._expect_reg(addr)
        await self._lsu_write_reg(addr, before, f"{key} live-word restore")
        self.logger.info(
            "INFO-ROW-RAND LOG: %s live word 0x%08x staged 0x%08x restored 0x%08x",
            key,
            addr,
            staged,
            before,
        )

    async def _live_leg(self) -> None:
        """Step 14: the live word of each row except reset control and ABR."""
        rows = [k for k in rr.LIVE_SI_ROWS if k != "abr"]
        self.rng.shuffle(rows)
        for key in rows:
            staged = key in rr.LIVE_STAGE
            # The staging and restore accesses run with the window closed.
            if staged:
                self._close()
                before = await self._stage_live(key)
                self._open()
            await self._begin()
            if await self._live_word(key, rr.live_word(key), rr.live_addr(key)):
                await self._release()
            if staged:
                self._close()
                await self._restore_live(key, before)
                self._open()

    @staticmethod
    def _straddle_addr(key: str) -> int:
        """Address of the last 32-bit register of ``key``; its extent must be 4 mod 8."""
        row = rr.map_row(key)
        last = max(r.addr for r in rr.row_regs(key))
        ext = last + 4 - row.base
        if ext != row.extent or ext % 8 != 4:
            raise RuntimeError(
                f"{key}: last register 0x{last:08x} gives extent 0x{ext:x}, decoded extent "
                f"0x{row.extent:x}; a straddle cell needs one extent that is 4 mod 8"
            )
        return last

    @staticmethod
    def _width_cell(row: str, kind: str, size: int, addr: int, *, write: bool) -> int | None:
        """Response code that the text states for an access of any width, or None."""
        if row in GENERATED_BLOCK_ROWS and kind == "past":
            return RESP_SLVERR
        # Below ``past_from`` the register block inside the window answers, not the demux.
        if row in WINDOWED_BLOCK_ROWS and kind == "past" and addr >= rr.map_row(row).past_from:
            return RESP_SLVERR
        if row == "abr" and kind == "hole":
            return RESP_SLVERR if write and size < 2 else OKAY
        return None

    def _grade_width(
        self, row: str, kind: str, init: str, op: SepAxiOp, size: int, addr: int, resp: int, rdata
    ) -> str | None:
        """CHK-ROW-WIDTH: the response code of a cell that ``_width_cell`` states, with
        the read data logged. Returns the check id, or None for another cell."""
        write = op is SepAxiOp.WRITE
        exp = self._width_cell(row, kind, size, addr, write=write)
        if exp is None:
            return None
        got = rdata & ((1 << (8 << size)) - 1)
        line = (
            f"row={row} kind={kind} init={init} dir={'W' if write else 'R'} size={size} "
            f"addr=0x{addr:08x} resp={_RN.get(resp)} rdata={'na' if write else f'0x{got:x}'} "
            f"expect={_RN[exp]}"
        )
        if resp == exp:
            self.logger.info("CHK-ROW-WIDTH PASS: %s", line)
        else:
            self._fail("CHK-ROW-WIDTH", line)
        return "CHK-ROW-WIDTH"

    async def _straddle_leg(self) -> None:
        """AxSIZE 3 SI accesses whose lower half is the last register of a block.

        Runs after the hole and live cells, so the entropy source
        ``NOISE_OBS_RDATA`` pop of the straddle read cannot move a graded value.
        The samples of these accesses are never released."""
        rng = SepSeededRng(self.random_seed() ^ _STRADDLE_SALT)
        for key in STRADDLE_LOGGED:
            a = self._straddle_addr(key)
            s = await self._si(SepAxiOp.READ, a, size=3)
            self._log_size3(key, "straddle", s.resp_code, s.rdata, "R")
        for key in STRADDLE_GRADED:
            a = self._straddle_addr(key)
            for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                d = "R" if op is SepAxiOp.READ else "W"
                if (key, d) not in self.size3_hole_ok:
                    self._ctrl(
                        "ROW-SIZE3",
                        False,
                        f"row={key} dir={d} no hole AxSIZE 3 access before the straddle",
                    )
                wd = rng.getrandbits(64) if op is SepAxiOp.WRITE else 0
                s = await self._si(op, a, size=3, wdata=wd)
                if op is SepAxiOp.READ:
                    self._log_size3(key, "straddle", s.resp_code, s.rdata, d, "CHK-ROW-SIZE3")
                line = (
                    f"row={key} kind=straddle init=SI dir={d} size=3 addr=0x{a:08x} "
                    f"wdata={'na' if op is SepAxiOp.READ else f'0x{wd:016x}'} "
                    f"resp={_RN.get(s.resp_code)} expect=SLVERR"
                )
                if s.resp_code == RESP_SLVERR:
                    self.logger.info("CHK-ROW-SIZE3 PASS: %s", line)
                else:
                    self._fail("CHK-ROW-SIZE3", line)
        await self._begin()

    async def _km_baseline(self) -> dict[int, int]:
        """SI read of the Key Manager mailbox baseline registers; each must answer OKAY."""
        baseline = {}
        for a in rr.KM_BASELINE:
            s = await self._si(SepAxiOp.READ, a)
            if s.resp_code != OKAY:
                self._abort("CHK-ROW-KM", f"baseline 0x{a:08x} answered {_RN.get(s.resp_code)}")
            baseline[a] = s.rdata & rr.reg_by_word()[a].word_mask(a)
        return baseline

    @staticmethod
    def _km_inbound(status: int) -> tuple[int, int]:
        """(INBOUND_DEPTH, INBOUND_EMPTY) of a SEP_STATUS value."""
        return (status & KM_IN_DEPTH) >> KM_IN_DEPTH_LSB, int(bool(status & KM_IN_EMPTY))

    async def _km_status(self, step: str) -> int:
        s = await self._si(SepAxiOp.READ, KM_STATUS)
        if s.resp_code != OKAY:
            self._abort(
                "CHK-ROW-KM-PUSH", f"SEP_STATUS read {step} answered {_RN.get(s.resp_code)}"
            )
        return s.rdata & 0xFFFF_FFFF

    async def _km_held_in_reset(self, step: str) -> int:
        """LSU read of SW_RESET_N; the Key Manager reset bit must be 0 so that no
        Key Manager access pops the inbound FIFO between the push and the reads."""
        _resp, rst = await self._lsu(SepAxiOp.READ, rr.SW_RESET_N)
        rst &= 0xFFFF_FFFF
        if rst & KM_SW_RST_N:
            self._abort(
                "CHK-ROW-KM-PUSH",
                f"Key Manager not held in reset {step} sw_reset_n=0x{rst:08x} "
                f"km_sw_rst_n=1 expect=0",
            )
        return rst

    async def _km_push_flush(self, status_before: int, ctrl_before: int) -> None:
        """One SEP_WRITE_DATA write pushes the inbound FIFO; SEP_CTRL.FLUSH empties it."""
        depth, empty = self._km_inbound(status_before)
        if (depth, empty) != (0, 1):
            self._abort(
                "CHK-ROW-KM-PUSH",
                f"inbound FIFO not empty before the push status=0x{status_before:08x} "
                f"depth={depth} empty={empty} expect depth=0 empty=1",
            )
        rst_before = await self._km_held_in_reset("before the push")
        wd = self.rng.getrandbits(32)
        s = await self._si(SepAxiOp.WRITE, rr.KM_WRITE_DATA, wdata=wd)
        errs = []
        if s.resp_code != OKAY:
            errs.append(f"push resp={_RN.get(s.resp_code)} expect=OKAY")
        status_pushed = await self._km_status("after the push")
        if self._km_inbound(status_pushed) != (1, 0):
            errs.append(
                "pushed depth={} empty={} expect depth=1 empty=0".format(
                    *self._km_inbound(status_pushed)
                )
            )
        w = await self._si(SepAxiOp.WRITE, KM_CTRL, wdata=ctrl_before | KM_FLUSH)
        if w.resp_code != OKAY:
            self._abort("CHK-ROW-KM-PUSH", f"SEP_CTRL FLUSH write answered {_RN.get(w.resp_code)}")
        for polls in range(1, KM_FLUSH_POLLS + 1):
            r = await self._si(SepAxiOp.READ, KM_CTRL)
            if r.resp_code != OKAY:
                self._abort("CHK-ROW-KM-PUSH", f"SEP_CTRL poll answered {_RN.get(r.resp_code)}")
            if not r.rdata & KM_FLUSH:
                break
        else:
            self._abort(
                "CHK-ROW-KM-PUSH",
                f"SEP_CTRL.FLUSH did not clear after {KM_FLUSH_POLLS} polls: the mailbox "
                f"flush handshake did not complete ctrl=0x{r.rdata & 0xFFFF_FFFF:08x}",
            )
        status_flushed = await self._km_status("after the flush")
        rst_after = await self._km_held_in_reset("after the flush")
        if self._km_inbound(status_flushed) != (0, 1):
            errs.append(
                "flushed depth={} empty={} expect depth=0 empty=1".format(
                    *self._km_inbound(status_flushed)
                )
            )
        line = (
            f"wdata=0x{wd:08x} push_resp={_RN.get(s.resp_code)} "
            f"status_before=0x{status_before:08x} status_pushed=0x{status_pushed:08x} "
            f"status_flushed=0x{status_flushed:08x} flush_polls={polls} "
            f"sw_reset_n_before=0x{rst_before:08x} sw_reset_n_after=0x{rst_after:08x}"
        )
        if errs:
            self._fail("CHK-ROW-KM-PUSH", f"{line} {'; '.join(errs)}")
        else:
            self.logger.info(
                "CHK-ROW-KM-PUSH PASS: one SEP_WRITE_DATA write pushes the inbound FIFO and "
                "SEP_CTRL.FLUSH empties it %s",
                line,
            )

    async def _km_leg(self) -> None:
        """Step 15: Key Manager mailbox window from SI with KM held in reset."""
        base = rr.ROW_BASE["km_mbox"]
        names = ("SEP_STATUS", "SEP_IRQ_STATUS", "SEP_CTRL", "SEP_IRQ_ENABLE")
        # The _begin() drop after the base read, push and flush removes their
        # held samples, so they fill no FCOV bin.
        before = await self._km_baseline()
        s = await self._si(SepAxiOp.READ, rr.KM_WRITE_DATA)
        got = s.rdata & 0xFFFF_FFFF
        self.logger.info(
            "INFO-ROW-KM-BASE LOG: off=0x%x resp=%s data=0x%08x",
            rr.KM_WRITE_DATA - base,
            _RN.get(s.resp_code),
            got,
        )
        line = f"addr=0x{rr.KM_WRITE_DATA:08x} reg=SEP_WRITE_DATA dir=R resp={_RN.get(s.resp_code)}"
        if s.resp_code == DECERR:
            self._fail("CHK-ROW-KM-BASE", f"{line} expect=not DECERR")
        else:
            self.logger.info(
                "CHK-ROW-KM-BASE PASS: an SI read of the mailbox base is not refused "
                "by the decode %s",
                line,
            )
        await self._km_push_flush(before[KM_STATUS], before[KM_CTRL])
        # One instance: the CHK-ROW-KM lines pass only after the baseline
        # control, so the release follows that control.
        await self._begin()
        baseline = await self._km_baseline()
        moved = [
            f"{n}=0x{before[a]:x}->0x{baseline[a]:x}"
            for n, a in zip(names, rr.KM_BASELINE)
            if baseline[a] != before[a]
        ]
        if moved:
            self._fail(
                "CHK-ROW-KM",
                f"baseline moved across the base read, push and flush: {' '.join(moved)}",
            )
        else:
            self.logger.info(
                "CHK-ROW-KM PASS: baseline unchanged across the base read, push and flush %s",
                " ".join(f"{n}=0x{before[a]:x}" for n, a in zip(names, rr.KM_BASELINE)),
            )
        s = await self._si(SepAxiOp.READ, rr.KM_SEPARATOR)
        if s.resp_code != OKAY:
            self._abort("CHK-ROW-KM", f"separator answered {_RN.get(s.resp_code)}")
        self.logger.info(
            "INFO-ROW-KM LOG: baseline %s separator=0x%08x",
            " ".join(f"{n}=0x{baseline[a]:x}" for n, a in zip(names, rr.KM_BASELINE)),
            s.rdata & 0xFFFF_FFFF,
        )
        first, last, nxt = rr.past_bounds("km_mbox")
        rsvd_last = rr.reserved_row(nxt).end + 1 - 8
        lo1 = ((first + 7) & ~7) - base
        d1 = lo1 + 8 * self.rng.randrange(0, ((last - 8 - base) - lo1) // 8 + 1)
        d2 = nxt + 8 * self.rng.randrange(0, (rsvd_last - nxt) // 8 + 1)
        pairs = (first, last, base + d1, d2)
        self.logger.info("INFO-ROW-RAND LOG: km pairs %s", [hex(p) for p in pairs])
        lines = []
        for op in (SepAxiOp.READ, SepAxiOp.WRITE):
            d = "R" if op is SepAxiOp.READ else "W"
            for p in pairs:
                for a in (p, p + 4):
                    wd = self.rng.getrandbits(32) if op is SepAxiOp.WRITE else None
                    s = await self._si(op, a, wdata=wd or 0)
                    exp = rr.expected_cell(a, "r" if op is SepAxiOp.READ else "w")
                    got = s.rdata & 0xFFFF_FFFF
                    same = True
                    for b in rr.KM_BASELINE:
                        sb = await self._si(SepAxiOp.READ, b)
                        v = sb.rdata & rr.reg_by_word()[b].word_mask(b)
                        same = same and sb.resp_code == OKAY and v == baseline[b]
                    want = SLVERR if a < nxt else DECERR
                    ok = (
                        s.resp_code == exp.resp == want
                        and (exp.rdata is None or got == exp.rdata)
                        and same
                    )
                    row = "km_mbox" if a < nxt else f"rsvd_{nxt:08x}"
                    kind = "past" if a < nxt else "reserved"
                    self._walk(row, kind, d, "SI")
                    line = (
                        f"off=0x{a - base:x} dir={d} resp={_RN.get(s.resp_code)} "
                        f"rdata=0x{got if op is SepAxiOp.READ else 0:08x} "
                        f"baseline_same={int(same)}"
                    )
                    if ok:
                        lines.append(line)
                    else:
                        self._fail("CHK-ROW-KM", line)
        self._close()
        ctl = []
        for v in (rr.KM_IRQ_ENABLE_CTL, 0):
            s = await self._si(SepAxiOp.WRITE, rr.KM_IRQ_ENABLE, wdata=v)
            r = await self._si(SepAxiOp.READ, rr.KM_IRQ_ENABLE)
            ctl.append(f"wrote=0x{v:x}/read=0x{r.rdata & 0xFFFF_FFFF:x}")
            if s.resp_code != OKAY or r.resp_code != OKAY or (r.rdata & 0xFFFF_FFFF) != v:
                self._abort(
                    "CHK-ROW-KM",
                    f"baseline control SEP_IRQ_ENABLE write 0x{v:x} answered "
                    f"{_RN.get(s.resp_code)}, read back 0x{r.rdata & 0xFFFF_FFFF:x} "
                    f"({_RN.get(r.resp_code)})",
                )
        self.regval[rr.KM_IRQ_ENABLE] = 0
        for line in lines:
            self.logger.info("CHK-ROW-KM PASS: %s baseline_ctl %s", line, " ".join(ctl))
        await self._release()

    async def _snapshot(self, key: str, *, lsu_shape: bool = False) -> dict[int, tuple[int, int]]:
        snap = {}
        for reg in rr.snapshot_regs(key):
            for a in reg.words:
                _r, v = await self._lsu(SepAxiOp.READ, a, lsu_shape=lsu_shape)
                snap[a] = (v & 0xFFFF_FFFF, reg.word_mask(a))
        return snap

    async def _burst_leg(self) -> None:
        """Steps 16 to 19: SI INCR bursts to the crypto windows, with single-beat control."""
        mon = self.env.ext_axi_monitor
        for key in rr.BURST_ROWS:
            row = rr.map_row(key)
            for kind in ("reg", "hole"):
                for op in (SepAxiOp.WRITE, SepAxiOp.READ):
                    d = "R" if op is SepAxiOp.READ else "W"
                    # A start with room for two beats before its 4 KB page ends.
                    starts = (
                        [r.addr for r in rr.burst_start_regs(key)]
                        if kind == "reg"
                        else list(rr.hole_words(key))
                    )
                    start = self.rng.choice([a for a in starts if (a & 0xFFF) <= 0xFF0])
                    page_end = (start & ~0xFFF) + 0x1000
                    max_len = min(255, (page_end - start) // 8 - 1)
                    axlen = self.rng.randrange(1, max_len + 1)
                    nbeats = axlen + 1
                    assert in_crypto_region(start) and row.base <= start <= row.end
                    snap = await self._snapshot(key)
                    wdata = 0
                    for i in range(2 * nbeats):
                        a = start + 4 * i
                        w = (~snap[a][0]) & 0xFFFF_FFFF if a in snap else self.rng.getrandbits(32)
                        wdata |= w << (32 * i)
                    self._open()
                    await self._begin()
                    ch = "ar" if op is SepAxiOp.READ else "aw"
                    hs = cocotb.start_soon(capture_addr_handshake(ch, prefix="m_axi"))
                    if op is SepAxiOp.READ:
                        mon.start_beat_capture()
                    s = await self._si(
                        op, start, size=3, wdata=wdata, length=8 * nbeats, burst=AXI_INCR
                    )
                    beats = mon.take_beat_capture() if op is SepAxiOp.READ else []
                    ax = take_handshake(hs)
                    self._close()
                    changed = []
                    if op is SepAxiOp.WRITE:
                        after = await self._snapshot(key)
                        changed = [
                            f"0x{a:08x}:0x{v & m:x}->0x{after[a][0] & m:x}"
                            for a, (v, m) in snap.items()
                            if (after[a][0] & m) != (v & m)
                        ]
                        # A write burst has one B response, so the DECERR on B
                        # carries the write claim.
                        resp_ok = s.resp_code == DECERR
                        n_dec = 1 if resp_ok else 0
                    else:
                        resp_ok = len(beats) == nbeats and all(b == DECERR for b in beats)
                        n_dec = sum(1 for b in beats if b == DECERR)
                    one_burst = ax is not None and ax["len"] == axlen and ax["addr"] == start
                    line = (
                        f"init=SI addr=0x{start:08x} kind={kind} len={axlen} dir={d} "
                        f"resp={_RN.get(s.resp_code)} beats_decerr={n_dec} "
                        f"wdata={'0x%x' % (wdata & 0xFFFF_FFFF_FFFF_FFFF) if op is SepAxiOp.WRITE else 'na'} "
                        f"regs_compared={len(snap) if op is SepAxiOp.WRITE else 0} "
                        f"changed={len(changed)} window={key} ax={ax}"
                    )
                    if resp_ok and not changed and one_burst:
                        self.logger.info("CHK-ROW-BURST PASS: %s", line)
                    else:
                        self._fail("CHK-ROW-BURST", f"{line} beats={beats} changed={changed[:4]}")
                    self._walk(key, f"burst_{kind}", d, "SI")
                    # The single-beat control runs with the window closed; the
                    # burst cell is released only after it passes too.
                    if await self._burst_control(key, kind, start, snap):
                        await self._release()
                    if kind == "reg":
                        await self._wrap_burst(key, op, starts)

    async def _wrap_burst(self, key, op, starts) -> None:
        """CHK-ROW-BURST-WRAP: an SI WRAP burst to a crypto window answers DECERR, lands no beat."""
        mon = self.env.ext_axi_monitor
        d = "R" if op is SepAxiOp.READ else "W"
        want = DECERR
        # The start is aligned to the 8-byte beat; the burst stays inside its own wrap
        # container, which lies inside the window.
        nbeats = self.wrap_rng.choice(WRAP_BEATS)
        axlen = nbeats - 1
        start = self.wrap_rng.choice(starts) & ~0x7
        container = start & ~(8 * nbeats - 1)
        assert in_crypto_region(container) and in_crypto_region(container + 8 * nbeats - 1)
        snap = await self._snapshot(key)
        # Beat i covers the two words that follow the start, wrapped inside the container.
        wdata = 0
        first = (start - container) // 4
        for i in range(2 * nbeats):
            a = container + 4 * ((first + i) % (2 * nbeats))
            w = (~snap[a][0]) & 0xFFFF_FFFF if a in snap else self.wrap_rng.getrandbits(32)
            wdata |= w << (32 * i)
        ch = "ar" if op is SepAxiOp.READ else "aw"
        hs = cocotb.start_soon(capture_addr_handshake(ch, prefix="m_axi"))
        if op is SepAxiOp.READ:
            mon.start_beat_capture()
        s = await self._si(
            op, start, size=3, wdata=wdata, length=8 * nbeats, burst=AXI_WRAP, rng=self.wrap_rng
        )
        beats = mon.take_beat_capture() if op is SepAxiOp.READ else []
        ax = take_handshake(hs)
        changed = []
        if op is SepAxiOp.WRITE:
            after = await self._snapshot(key)
            changed = [
                f"0x{a:08x}:0x{v & m:x}->0x{after[a][0] & m:x}"
                for a, (v, m) in snap.items()
                if (after[a][0] & m) != (v & m)
            ]
            # A write burst has one B response.
            resp_ok = s.resp_code == want
            n_dec = 1 if s.resp_code == DECERR else 0
        else:
            resp_ok = len(beats) == nbeats and all(b == want for b in beats)
            n_dec = sum(1 for b in beats if b == DECERR)
        one_burst = (
            ax is not None
            and ax["len"] == axlen
            and ax["addr"] == start
            and ax["burst"] == AXI_WRAP
        )
        line = (
            f"init=SI addr=0x{start:08x} burst=WRAP len={axlen} dir={d} "
            f"resp={_RN.get(s.resp_code)} expect={_RN.get(want)} beats_decerr={n_dec} "
            f"regs_compared={len(snap) if op is SepAxiOp.WRITE else 0} "
            f"changed={len(changed)} window={key} ax={ax}"
        )
        if resp_ok and not changed and one_burst:
            self.logger.info("CHK-ROW-BURST-WRAP PASS: %s", line)
        else:
            self._fail("CHK-ROW-BURST-WRAP", f"{line} beats={beats} changed={changed[:4]}")

    async def _burst_control(self, key, kind, start, snap) -> bool:
        """Step 19: the single beat at the burst start through the same entry."""
        if kind == "reg":
            cur, m = snap[start]
            comp = (~cur) & 0xFFFF_FFFF
            exp, mask = rr.write_readback(start, cur, comp)
            w = await self._si(SepAxiOp.WRITE, start, wdata=comp)
            r = await self._si(SepAxiOp.READ, start)
            ok = (
                w.resp_code == OKAY
                and r.resp_code == OKAY
                and (r.rdata & mask) == (exp & mask)
                and (exp & mask) != (cur & mask)
            )
            rst = await self._si(SepAxiOp.WRITE, start, wdata=cur)
            back = await self._si(SepAxiOp.READ, start)
            assert rst.resp_code == OKAY and (back.rdata & m) == (cur & m), (
                f"burst control restore of 0x{start:08x} read 0x{back.rdata & m:x}, "
                f"snapshot 0x{cur & m:x}"
            )
            line = (
                f"init=SI addr=0x{start:08x} size=2 kind=reg single_resp={_RN.get(r.resp_code)} "
                f"single_rdata=0x{r.rdata & 0xFFFF_FFFF:08x} wrote=0x{comp:08x} "
                f"expect=0x{exp & mask:x} field_mask=0x{mask:x} window={key}"
            )
        else:
            r = await self._si(SepAxiOp.READ, start)
            w = await self._si(SepAxiOp.WRITE, start, wdata=self.rng.getrandbits(32))
            er = rr.expected_cell(start, "r")
            ew = rr.expected_cell(start, "w")
            ok = (
                r.resp_code == er.resp
                and (r.rdata & 0xFFFF_FFFF) == er.rdata
                and w.resp_code == ew.resp
                and er.resp != DECERR
            )
            line = (
                f"init=SI addr=0x{start:08x} size=2 kind=hole single_resp={_RN.get(r.resp_code)} "
                f"single_rdata=0x{r.rdata & 0xFFFF_FFFF:08x} write_resp={_RN.get(w.resp_code)} "
                f"expect={_RN[er.resp]}/0x{er.rdata:08x} window={key}"
            )
        if ok:
            self.logger.info("CHK-ROW-BURST-CONTROL PASS: %s", line)
        else:
            self._fail("CHK-ROW-BURST-CONTROL", line)
        return ok

    # ------------------------------------------------------------ entropy pool
    async def _pool_probe(self) -> tuple[bool, str]:
        """Positive probe: the pool STATUS answers OKAY to one 64-bit SI read."""
        s = await self._si(SepAxiOp.READ, POOL_STATUS, size=3)
        ok = s.resp_code == OKAY
        return ok, f"probe_status_resp={_RN.get(s.resp_code)} probe_status=0x{s.rdata:016x}"

    async def _pool_leg(self) -> None:
        """SI write to the pool (register word and unmapped word) and SI read of an unmapped word."""
        row = rr.map_row(POOL_BASE)
        lo = POOL_BASE + POOL_EXTENT
        um = lo + 8 * self.rng.randrange(0, (row.end + 1 - 8 - lo) // 8 + 1)
        reg_word = self.rng.choice(POOL_REGS) + 4 * self.rng.randrange(0, 2)
        self.logger.info(
            "INFO-ROW-RAND LOG: pool extent=0x%x register word 0x%08x unmapped word 0x%08x",
            POOL_EXTENT,
            reg_word,
            um,
        )
        self._open()
        for a, kind in ((reg_word, "register"), (um, "unmapped")):
            wd = self.rng.getrandbits(32)
            await self._begin()
            pok, probe = await self._pool_probe()
            s = await self._si(SepAxiOp.WRITE, a, wdata=wd) if pok else None
            resp = s.resp_code if s is not None else -1
            line = (
                f"init=SI dir=W size=2 addr=0x{a:08x} off=0x{a - POOL_BASE:x} kind={kind} "
                f"wdata=0x{wd:08x} bresp={_RN.get(resp)} expect={_RN[POOL_WRITE_RESP]} {probe}"
            )
            if pok and resp == POOL_WRITE_RESP:
                self.logger.info("CHK-ROW-POOL-W PASS: %s", line)
                await self._release()
            else:
                self._fail("CHK-ROW-POOL-W", line)
        self._walk("pool", "write", "W", "SI")
        for a in (um, um + 4):
            await self._begin()
            pok, probe = await self._pool_probe()
            s = await self._si(SepAxiOp.READ, a) if pok else None
            resp = s.resp_code if s is not None else -1
            lane = (s.rdata & 0xFFFF_FFFF) if s is not None else 0
            line = (
                f"init=SI dir=R size=2 addr=0x{a:08x} off=0x{a - POOL_BASE:x} "
                f"rresp={_RN.get(resp)} rdata=0x{lane:08x} "
                f"expect={_RN[POOL_UNMAPPED_RESP]}/0x{POOL_UNMAPPED_RDATA:08x} {probe}"
            )
            if pok and resp == POOL_UNMAPPED_RESP and lane == POOL_UNMAPPED_RDATA:
                self.logger.info("CHK-ROW-POOL-UNMAPPED PASS: %s", line)
                await self._release()
            else:
                self._fail("CHK-ROW-POOL-UNMAPPED", line)
        self._walk("pool", "past", "R", "SI")
        self._close()

    # ---------------------------------------------------------- SPI host burst
    def _spi_regs(self) -> list[rr.Reg]:
        """Stable SPI host registers of the extent (the no-change compare set)."""
        return [r for r in rr.all_regs() if SPI_BASE <= r.addr < SPI_END and r.stable]

    def _spi_live_set(self) -> dict[int, int]:
        """The staged non-zero words a past beat must not carry."""
        return {a: self._expect_reg(a) for a in (SPI_CSID, SPI_ERROR_ENABLE, SPI_EVENT_ENABLE)}

    async def _spi_stage(self) -> None:
        """Window closed: stage non-zero values in CSID, ERROR_ENABLE and EVENT_ENABLE."""
        for a in (SPI_ERROR_STATUS, SPI_EVENT_ENABLE, SPI_ERROR_ENABLE, SPI_CSID):
            reg = rr.reg_by_word()[a]
            if not reg.readable or reg.width != 32:
                raise AssertionError(f"SPI host 0x{a:08x} ({reg.name}) is not a plain 32-bit read")
        assert SPI_EVENT_ENABLE + 4 == SPI_END, "EVENT_ENABLE is not the last word of the extent"
        # CSID odd and non-zero, so it is neither 0 nor 0xBADCAB1E.
        csid = (self.rng.getrandbits(31) << 1) | 1
        erren = self.rng.randrange(1, 0x1F)
        evten = self.rng.randrange(1, 0x40)
        for a, v, tag in (
            (SPI_CSID, csid, "CSID"),
            (SPI_ERROR_ENABLE, erren, "ERROR_ENABLE"),
            (SPI_EVENT_ENABLE, evten, "EVENT_ENABLE"),
        ):
            await self._lsu_write_reg(a, v, f"SPI {tag} stage")
        self.logger.info(
            "INFO-ROW-SPI-STAGE LOG: csid=0x%08x error_enable=0x%02x event_enable=0x%02x",
            self.regval[SPI_CSID],
            self.regval[SPI_ERROR_ENABLE],
            self.regval[SPI_EVENT_ENABLE],
        )

    def _new_value(self, addr: int) -> int:
        """A non-zero field value of an enable register that differs from its model."""
        mask = rr.reg_by_word()[addr].word_mask(addr)
        width = mask.bit_length()
        top = (1 << width) - 1
        assert mask == top and width > 1, (
            f"0x{addr:08x}: field mask 0x{mask:x} is not 0..{width - 1}"
        )
        cur = self._expect_reg(addr) & top
        # Values 1..top other than cur, drawn without rejection.
        v = self.rng.randrange(1, top)
        return v + 1 if v >= cur and cur != 0 else v

    async def _si_burst(
        self,
        op: SepAxiOp,
        start: int,
        nbeats: int,
        words: list[int],
        *,
        burst: int = AXI_INCR,
        attrs: SepInboundAttrs | None = None,
    ) -> tuple[SepAxiAccessSeq, list, dict | None]:
        """One SI burst of 32-bit beats; ``attrs`` sets its ID, AxPROT, AxUSER
        and the other request attributes."""
        mon = self.env.ext_axi_monitor
        ch = "ar" if op is SepAxiOp.READ else "aw"
        hs = cocotb.start_soon(capture_addr_handshake(ch, prefix="m_axi"))
        if op is SepAxiOp.READ:
            mon.start_beat_capture()
        wdata = 0
        for i, w in enumerate(words):
            wdata |= (w & 0xFFFF_FFFF) << (32 * i)
        kw = {}
        if attrs is not None:
            kw = {
                "axi_id": attrs.axi_id,
                "prot": attrs.prot,
                "user": attrs.user,
                "attrs": dict(attrs.attrs),
            }
        s = await self._si(
            op, start, size=AXI_SIZE_32, wdata=wdata, length=4 * nbeats, burst=burst, **kw
        )
        beats = mon.take_beat_capture() if op is SepAxiOp.READ else []
        return s, beats, take_handshake(hs)

    @staticmethod
    def _shape_ok(ax, start: int, nbeats: int, burst: int = AXI_INCR) -> bool:
        return ax is not None and (ax["addr"], ax["len"], ax["size"], ax["burst"]) == (
            start,
            nbeats - 1,
            AXI_SIZE_32,
            burst,
        )

    async def _spi_after(self) -> tuple[bool, list[str]]:
        """LSU read of every stable register and ERROR_STATUS against the model."""
        diff = []
        for a in [r.addr for r in self._spi_regs()] + [SPI_ERROR_STATUS]:
            m = rr.reg_by_word()[a].word_mask(a)
            _r, v = await self._lsu(SepAxiOp.READ, a)
            if (v & m) != (self._expect_reg(a) & m):
                diff.append(f"0x{a:08x}:0x{v & m:x}!=0x{self._expect_reg(a) & m:x}")
        return not diff, diff

    async def _spi_state(self) -> tuple[int, int]:
        """LSU read of the SPI host STATUS and INTR_STATE, under their field masks."""
        _r, st = await self._lsu(SepAxiOp.READ, SPI_STATUS)
        _r, ist = await self._lsu(SepAxiOp.READ, SPI_INTR_STATE)
        return st & SPI_CONTROLLER.mask32("STATUS"), ist & SPI_CONTROLLER.mask32("INTR_STATE")

    async def _spi_control(self) -> None:
        """CHK-ROW-SPI-BURST-CONTROL: the burst wholly inside the extent (window closed)."""
        start = SPI_INSIDE_START
        nbeats = (SPI_END - start) // 4
        addrs = [start + 4 * i for i in range(nbeats)]
        s, beats, ax = await self._si_burst(SepAxiOp.READ, start, nbeats, [0] * nbeats)
        got = [(s.rdata >> (32 * i)) & 0xFFFF_FFFF for i in range(nbeats)]
        masks = [rr.reg_by_word()[a].word_mask(a) for a in addrs]
        exp = [self._expect_reg(a) for a in addrs]
        ok = (
            self._shape_ok(ax, start, nbeats)
            and beats == [OKAY] * nbeats
            and all((g & m) == (e & m) for g, e, m in zip(got, exp, masks))
        )
        line = (
            f"init=SI dir=R start=0x{start:08x} size=2 len={nbeats - 1} beats={beats} "
            f"rdata={[hex(g & m) for g, m in zip(got, masks)]} "
            f"rsvd={[hex(g & ~m & 0xFFFF_FFFF) for g, m in zip(got, masks)]} "
            f"expect={[hex(e & m) for e, m in zip(exp, masks)]} ax={ax}"
        )
        if ok:
            self.logger.info("CHK-ROW-SPI-BURST-CONTROL PASS: %s", line)
        else:
            self._fail("CHK-ROW-SPI-BURST-CONTROL", line)
        # Write burst: new values in both enables, 0 to ERROR_STATUS (W1C).
        words = []
        for a in addrs:
            words.append(0 if a == SPI_ERROR_STATUS else self._new_value(a))
        s, _b, ax = await self._si_burst(SepAxiOp.WRITE, start, nbeats, words)
        for a, w in zip(addrs, words):
            self.regval[a] = rr.write_readback(a, self._expect_reg(a), w)[0]
        same, diff = await self._spi_after()
        ok = self._shape_ok(ax, start, nbeats) and s.resp_code == OKAY and same
        line = (
            f"init=SI dir=W start=0x{start:08x} size=2 len={nbeats - 1} "
            f"bresp={_RN.get(s.resp_code)} wdata={[hex(w) for w in words]} "
            f"landed={int(same)} diff={diff} ax={ax}"
        )
        if ok:
            self.logger.info("CHK-ROW-SPI-BURST-CONTROL PASS: %s", line)
        else:
            self._fail("CHK-ROW-SPI-BURST-CONTROL", line)

    async def _spi_cross(self, op: SepAxiOp, start: int, deep_past: int | None = None) -> int:
        """CHK-ROW-SPI-BURST: one INCR burst of 32-bit beats across the extent end.

        ``deep_past`` replaces the drawn past-beat count. Returns the past-beat
        count of the address handshake on the m_axi pins, 0 when none was seen.
        """
        d = "R" if op is SepAxiOp.READ else "W"
        n_in = (SPI_END - start) // 4
        past = self.rng.randrange(1, SPI_MAX_PAST_BEATS + 1)
        if deep_past is not None:
            past = deep_past
        nbeats = n_in + past
        addrs = [start + 4 * i for i in range(nbeats)]
        assert (start & ~0xFFF) == ((addrs[-1] + 3) & ~0xFFF), "burst crosses a 4 KB page"
        live = self._spi_live_set()
        live_words = [live[a] for a in sorted(live)]
        words = []
        if op is SepAxiOp.WRITE:
            for i, a in enumerate(addrs):
                if i >= n_in:
                    # Bit 0 set: INTR_TEST.ERROR, should the word land there.
                    words.append((~live_words[(i - n_in) % len(live_words)]) & 0xFFFF_FFFF | 1)
                elif a == SPI_ERROR_STATUS:
                    words.append(0)
                else:
                    words.append(self._new_value(a))
        else:
            words = [0] * nbeats
        pre_st, pre_ist = await self._spi_state() if op is SepAxiOp.WRITE else (0, 0)
        self.logger.info(
            "INFO-ROW-RAND LOG: spi cross dir=%s start=0x%08x in_beats=%d len=%d",
            d,
            start,
            n_in,
            nbeats - 1,
        )
        self._open()
        await self._begin()
        s, beats, ax = await self._si_burst(op, start, nbeats, words)
        self._close()
        shape = self._shape_ok(ax, start, nbeats)
        if op is SepAxiOp.READ:
            got = [(s.rdata >> (32 * i)) & 0xFFFF_FFFF for i in range(nbeats)]
            in_ok = len(beats) == nbeats
            in_cells = []
            for i in range(n_in):
                a = addrs[i]
                m = rr.reg_by_word()[a].word_mask(a)
                e = self._expect_reg(a)
                in_ok = in_ok and beats[i] == OKAY and (got[i] & m) == (e & m)
                in_cells.append(
                    f"0x{a:08x}:{_RN.get(beats[i]) if i < len(beats) else 'none'}/"
                    f"0x{got[i] & m:x}/exp=0x{e & m:x}/rsvd=0x{got[i] & ~m & 0xFFFF_FFFF:x}"
                )
            past_resp = beats[n_in:]
            past_data = got[n_in:]
            live_vals = set(live.values())
            past_cells = []
            past_match = len(past_resp) == nbeats - n_in
            for i, a in enumerate(addrs[n_in:]):
                exp = rr.expected_cell(a, "r")
                r = past_resp[i] if i < len(past_resp) else None
                hit = r == exp.resp and (exp.rdata is None or past_data[i] == exp.rdata)
                past_match = past_match and hit
                past_cells.append(
                    f"0x{a:08x}:{_RN.get(r, r)}/0x{past_data[i]:08x}/exp={_RN[exp.resp]}/"
                    f"{'na' if exp.rdata is None else f'0x{exp.rdata:08x}'}"
                )
            past_ok = past_match and not (set(past_data) & live_vals)
            ok = shape and in_ok and past_ok
            line = (
                f"init=SI dir=R start=0x{start:08x} size=2 len={nbeats - 1} beats={len(beats)} "
                f"in={in_cells} past={past_cells} "
                f"past_live_hit={sorted(hex(v) for v in set(past_data) & live_vals)} "
                f"live_set={[hex(v) for v in live_words]} ax={ax}"
            )
            self.logger.info(
                "INFO-ROW-SPI-BURST-CODE: dir=R start=0x%08x past_resp=%s past_data=%s "
                "chk=CHK-ROW-SPI-BURST",
                start,
                [_RN.get(r, r) for r in past_resp],
                [hex(v) for v in past_data],
            )
        else:
            for i in range(n_in):
                a = addrs[i]
                self.regval[a] = rr.write_readback(a, self._expect_reg(a), words[i])[0]
            same, diff = await self._spi_after()
            post_st, post_ist = await self._spi_state()
            evt_en = self._expect_reg(SPI_EVENT_ENABLE)
            sources = [
                name
                for name, (en, bit, level) in SPI_EVENT_LEVELS.items()
                if evt_en & en and bool(post_st & bit) == bool(level)
            ]
            state_ok = (
                post_st == pre_st
                and not (pre_ist | post_ist) & SPI_IST_ERROR
                and bool(post_ist & SPI_IST_EVENT) == bool(sources)
            )
            exp_b = rr.expected_cell(addrs[n_in], "w")
            b_match = s.resp_code == exp_b.resp
            ok = shape and b_match and same and state_ok
            line = (
                f"init=SI dir=W start=0x{start:08x} size=2 len={nbeats - 1} "
                f"bresp={_RN.get(s.resp_code, s.resp_code)} exp_b={_RN[exp_b.resp]} "
                f"in_wdata={[hex(w) for w in words[:n_in]]} "
                f"past_wdata={[hex(w) for w in words[n_in:]]} landed_and_unchanged={int(same)} "
                f"diff={diff} status=0x{pre_st:08x}->0x{post_st:08x} "
                f"intr_state=0x{pre_ist:x}->0x{post_ist:x} event_enable=0x{evt_en:02x} "
                f"event_sources={sources} expect_error=0 expect_spi_event={int(bool(sources))} "
                f"ax={ax}"
            )
            self.logger.info(
                "INFO-ROW-SPI-BURST-CODE: dir=W start=0x%08x bresp=%s chk=CHK-ROW-SPI-BURST",
                start,
                _RN.get(s.resp_code, s.resp_code),
            )
        self._walk("spi_host", "burst_cross", d, "SI")
        if ok:
            self.logger.info("CHK-ROW-SPI-BURST PASS: %s", line)
            await self._release()
        else:
            self._fail("CHK-ROW-SPI-BURST", line)
        return ax["len"] + 1 - n_in if ax is not None else 0

    async def _spi_leg(self) -> None:
        """SPI host extent: staging and control with the window closed, then the crossing bursts.

        Per direction, one start drawn from a stream of its own carries a
        past-beat count drawn from SPI_DEEP_PAST_BEATS to SPI_MAX_PAST_BEATS.
        """
        await self._spi_stage()
        await self._spi_control()
        starts = list(SPI_CROSS_STARTS)
        self.rng.shuffle(starts)
        deep_rng = SepSeededRng(self.random_seed() ^ _SPI_DEEP_SALT)
        for op in (SepAxiOp.READ, SepAxiOp.WRITE):
            d = "R" if op is SepAxiOp.READ else "W"
            forced = deep_rng.choice(starts)
            deep_past = deep_rng.randrange(SPI_DEEP_PAST_BEATS, SPI_MAX_PAST_BEATS + 1)
            self.logger.info(
                "INFO-ROW-SPI-DEEP-BURST LOG: dir=%s start=0x%08x past_beats=%d",
                d,
                forced,
                deep_past,
            )
            seen = {}
            for start in starts:
                seen[start] = await self._spi_cross(
                    op, start, deep_past if start == forced else None
                )
            self._ctrl(
                "ROW-SPI-DEEP-BURST",
                max(seen.values()) >= SPI_DEEP_PAST_BEATS,
                f"dir={d} past_beats_on_m_axi="
                + " ".join(f"0x{a:08x}:{n}" for a, n in seen.items())
                + f" need>={SPI_DEEP_PAST_BEATS}",
            )

    # -------------------------------------------------------- open-value legs
    def _draw_attrs(self, *, lock: int | None = None) -> dict[str, int]:
        """SI attributes off the default: AxPROT[0] and [2], a non-zero AxUSER,
        AxCACHE, AxQOS, AxREGION, and AxLOCK unless ``lock`` fixes it."""
        r = self.leg_rng
        return {
            "prot": SI_PROT | (r.getrandbits(1) << 2) | r.getrandbits(1),
            "user": r.randrange(1, 1 << 12),
            "cache": r.getrandbits(4),
            "qos": r.getrandbits(4),
            "region": r.getrandbits(4),
            "lock": r.getrandbits(1) if lock is None else lock,
        }

    async def _si_attrs(
        self,
        op: SepAxiOp,
        addr: int,
        drawn: dict[str, int],
        *,
        size: int = 2,
        wdata: int = 0,
        wuser: int | None = None,
        axi_id: int | None = None,
        rng: SepSeededRng | None = None,
    ) -> tuple[SepAxiAccessSeq, dict[str, int] | None]:
        """One SI access with ``drawn`` attributes; also returns what the SI port
        carried on its address handshake (with the WUSER of the W beat when
        given), or None when no handshake was seen. The AxID comes from ``rng``
        (the open-value stream when None)."""
        ch = "ar" if op is SepAxiOp.READ else "aw"
        fields = AX_ATTRS + ("addr", "size", "id")
        hs = cocotb.start_soon(_capture_si(ch, fields))
        ws = cocotb.start_soon(_capture_si("w", ("user",))) if wuser is not None else None
        attrs = {k: drawn[k] for k in ("cache", "qos", "region", "lock")}
        if wuser is not None:
            attrs["wuser"] = wuser
        s = await self._si(
            op,
            addr,
            size=size,
            wdata=wdata,
            prot=drawn["prot"],
            user=drawn["user"],
            attrs=attrs,
            rng=rng or self.leg_rng,
            axi_id=axi_id,
        )
        seen = take_handshake(hs)
        if seen is not None and ws is not None:
            w = take_handshake(ws)
            seen["wuser"] = None if w is None else w["user"]
        return s, seen

    def _attr_ctrl(self, row: str, d: str, want: dict, seen: dict | None) -> bool:
        """CTRL-ROW-ATTR: the SI port carried the drawn request to the cell."""
        ok = seen is not None and all(seen.get(k) == v for k, v in want.items())
        return self._ctrl(
            "ROW-ATTR",
            ok,
            f"row={row} dir={d} seen=[{_attr_txt(seen)}] drawn=[{_attr_txt(want)}]",
        )

    async def _leg_cov(self, leg: str, ok: bool) -> None:
        """Pass label of an open-value leg whose controls all passed."""
        if ok:
            set_open_value_leg_pass(leg)
            await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)
            set_open_value_leg_pass(None)
            await ClockCycles(cocotb.top.clk_i, _LABEL_CLOCKS)

    async def _attr_read(
        self,
        row: str,
        reg: rr.Reg | None,
        drawn: dict[str, int],
        *,
        addr: int = 0,
        word: int | None = None,
        axi_id: int | None = None,
        rng: SepSeededRng | None = None,
        lsu_shape: bool = False,
        kind: str = "live",
    ) -> bool:
        """CHK-ROW: SI read of a register word with ``drawn`` attributes between two LSU reads.

        ``reg`` None: one 64-bit SI read of the pool ``STATUS`` at ``addr``, the
        only pool access shape the pool states, with no LSU reads; the response is
        graded and the data logged (``fifo_level`` moves while the pool fills).
        ``word``: the 32-bit word of ``reg`` that is read, its first word when None.
        A register word is graded against the model, as at its default-attribute
        read. ``kind``: ``live`` and ``excl`` need a non-zero expected value on a row
        in ``NONZERO_LIVE``; ``target`` and ``page`` are graded at the value their leg
        wrote, and ``_tgt_nonzero`` controls that a target leg reads a non-zero
        value of the register."""
        if reg is None:
            a, size, mask = addr, 3, (1 << 64) - 1
            lsu_b = lsu_a = None
        else:
            a = reg.addr if word is None else word
            size, mask = 2, reg.word_mask(a)
            lsu_b = (await self._lsu(SepAxiOp.READ, a, lsu_shape=lsu_shape))[1] & mask
        s, seen = await self._si_attrs(SepAxiOp.READ, a, drawn, size=size, axi_id=axi_id, rng=rng)
        want = {**drawn, "addr": a, "size": size}
        if axi_id is not None:
            want["id"] = axi_id
        if reg is not None:
            lsu_a = (await self._lsu(SepAxiOp.READ, a, lsu_shape=lsu_shape))[1] & mask
        ctrl = self._attr_ctrl(row, "R", want, seen)
        if reg is None:
            ok = s.resp_code == OKAY
            self._row_line(
                ok,
                f"row={row} kind={kind} init=SI dir=R size=3 addr=0x{a:08x} wdata=na "
                f"resp={_RN.get(s.resp_code)} rdata=0x{s.rdata & mask:x} expect=OKAY/na "
                f"attrs=[{_attr_txt(drawn)}]",
            )
            return ctrl and ok
        exp = self._expect_reg(a) & mask
        got = s.rdata & 0xFFFF_FFFF
        nonzero_ok = kind not in ("live", "excl") or row not in rr.NONZERO_LIVE or exp != 0
        ok = (
            s.resp_code == OKAY
            and (got & mask) == exp
            and lsu_b == exp
            and lsu_a == exp
            and nonzero_ok
        )
        self._row_line(
            ok,
            f"row={row} kind={kind} init=SI dir=R size=2 "
            f"addr=0x{a:08x} wdata=na "
            f"resp={_RN.get(s.resp_code)} rdata=0x{got & mask:08x} expect=OKAY/0x{exp:08x} "
            f"field_mask=0x{mask:08x} lsu_before=0x{lsu_b:08x} lsu_after=0x{lsu_a:08x} "
            f"rsvd=0x{got & ~mask & 0xFFFF_FFFF:08x} reg={reg.name} "
            f"attrs=[{_attr_txt(drawn)}]",
        )
        return ctrl and ok

    async def _attr_read_leg(self) -> None:
        """Each live SI word read again with the attributes drawn at its CHK-ROW cell (CHK-ROW)."""
        missing = sorted(set(rr.LIVE_SI_ROWS) - set(self.live_draw))
        ok = self._ctrl(
            "ROW-ATTR",
            not missing,
            f"rows={len(self.live_draw)} live_rows={len(rr.LIVE_SI_ROWS)} missing={missing}",
        )
        for key, (reg, a, drawn) in self.live_draw.items():
            # ABR is graded at the control value and the staged rows at a drawn
            # value, as at their default-attribute read.
            restore = self._expect_reg(a) if key == "abr" else None
            if restore is not None:
                await self._lsu_write_reg(a, ~restore & 0xFFFF_FFFF, "abr live-word value")
            before = await self._stage_live(key)
            ok = await self._attr_read(key, reg, drawn, word=a) and ok
            await self._restore_live(key, before)
            if restore is not None:
                await self._lsu_write_reg(a, restore, "abr neighbour restore")
        await self._leg_cov("row_attr_drawn_read", ok)

    async def _attr_cell_leg(self) -> None:
        """CHK-ROW: exclusive reads with drawn attributes of the pool STATUS (one 64-bit
        access) and an ABR register, then the SPI host CSID and the DMA live word.

        The ABR register holds the complement of its value during its read, so a
        read that decodes to a word that reads 0 fails."""
        abr = _reg_named("abr", HOLE_NEIGHBOUR_NAME["abr"])
        cells = (
            ("pool", None),
            ("abr", abr),
            ("spi_host", rr.reg_by_word()[SPI_CSID]),
            ("dma", rr.live_word("dma")),
        )
        before = self._expect_reg(abr.addr)
        await self._lsu_write_reg(abr.addr, ~before & 0xFFFF_FFFF, "abr exclusive-read value")
        oks = [
            await self._attr_read(row, reg, self._draw_attrs(lock=1), addr=POOL_STATUS, kind="excl")
            for row, reg in cells
        ]
        await self._lsu_write_reg(abr.addr, before, "abr neighbour restore")
        await self._leg_cov("row_attr_pool_cell", all(oks[:2]))
        await self._leg_cov("row_attr_spi_dma_cell", all(oks[2:]))

    async def _attr_write(self, drawn: dict[str, int], *, wuser: int) -> bool:
        """CHK-ROW-ATTR-WRITE: SI write of the complement of ``CSID`` with ``drawn``
        attributes, read back and restored from the LSU."""
        before = self._expect_reg(SPI_CSID)
        wd = (~before) & 0xFFFF_FFFF
        s, seen = await self._si_attrs(SepAxiOp.WRITE, SPI_CSID, drawn, wdata=wd, wuser=wuser)
        exp, mask = rr.write_readback(SPI_CSID, before, wd)
        _r, back = await self._lsu(SepAxiOp.READ, SPI_CSID)
        self.regval[SPI_CSID] = exp
        want = {**drawn, "addr": SPI_CSID, "size": 2, "wuser": wuser}
        reach = self._attr_ctrl("spi_host", "W", want, seen)
        ok = reach and s.resp_code == OKAY and (back & mask) == (exp & mask)
        line = (
            f"row=spi_host reg=CSID addr=0x{SPI_CSID:08x} attrs=[{_attr_txt(drawn)}] "
            f"wuser=0x{wuser:x} bresp={_RN.get(s.resp_code)} wdata=0x{wd:08x} "
            f"before=0x{before:08x} readback=0x{back & mask:08x} expect=OKAY/0x{exp & mask:08x}"
        )
        if ok:
            self.logger.info("CHK-ROW-ATTR-WRITE PASS: %s", line)
        else:
            self._fail("CHK-ROW-ATTR-WRITE", line)
        await self._lsu_write_reg(SPI_CSID, before, "SPI CSID restore")
        return ok

    async def _attr_write_leg(self) -> None:
        """A write with drawn AW attributes and WUSER."""
        wuser = self.leg_rng.getrandbits(len(cocotb.top.m_axi_wuser))
        ok = await self._attr_write(self._draw_attrs(), wuser=wuser)
        await self._leg_cov("row_attr_drawn_write", ok)

    async def _narrow_leg(self) -> None:
        """1- and 2-byte SI reads and writes to a Reserved, a Past Extent and a Hole cell."""
        r = self.leg_rng
        rsvd = r.choice(rr.RESERVED_BASES)
        past = r.choice(rr.PAST_ROWS)
        hole = r.choice(rr.HOLE_ROWS)
        prow = rr.map_row(past)
        past_word = prow.past_from if past in WINDOWED_BLOCK_ROWS else prow.base + prow.extent
        cells = (
            (f"rsvd_{rsvd:08x}", "reserved", rsvd),
            (past, "past", past_word),
            (hole, "hole", r.choice(rr.hole_words(hole))),
        )
        ok = True
        for row, kind, word in cells:
            for size in (0, 1):
                n = 1 << size
                for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                    d = "R" if op is SepAxiOp.READ else "W"
                    a = word + n * r.randrange(0, 4 // n)
                    wd = r.getrandbits(8 * n) if op is SepAxiOp.WRITE else None
                    hs = cocotb.start_soon(
                        _capture_si("ar" if wd is None else "aw", ("addr", "size"))
                    )
                    s = await self._si(op, a, size=size, wdata=wd or 0, rng=r)
                    seen = take_handshake(hs)
                    chk = self._grade_width(row, kind, "SI", op, size, a, s.resp_code, s.rdata)
                    self.logger.info(
                        "INFO-ROW-NARROW LOG: cell=%s kind=%s dir=%s size=%d addr=0x%08x resp=%s "
                        "rdata=%s wdata=%s graded=%d%s",
                        row,
                        kind,
                        d,
                        size,
                        a,
                        _RN.get(s.resp_code),
                        _hex(s.rdata & ((1 << (8 * n)) - 1)) if wd is None else "na",
                        _hex(wd),
                        chk is not None,
                        "" if chk is None else f" chk={chk}",
                    )
                    reached = seen is not None and (seen["addr"], seen["size"]) == (a, size)
                    ok = (
                        self._ctrl(
                            "ROW-NARROW",
                            reached,
                            f"cell={row} kind={kind} dir={d} addr=0x{a:08x} "
                            f"axsize={_hex(None if seen is None else seen['size'])} expect={size}",
                        )
                        and ok
                    )
        await self._leg_cov("row_narrow_unbacked", ok)

    async def _open_value_legs(self) -> None:
        """Window closed: the attribute legs, graded by CHK-ROW and
        CHK-ROW-ATTR-WRITE, and the narrow leg."""
        await self._attr_read_leg()
        await self._attr_cell_leg()
        await self._attr_write_leg()
        await self._narrow_leg()

    # ---------------------------------------------------------------- scenario
    # ------------------------------------------------------------ logged legs
    async def _burst_past_leg(self) -> None:
        """A 2-beat SI INCR burst from the last register word of a non-crypto row.

        The response codes and data are logged (``INFO-ROW-BURST``); the response ID
        of each burst is graded by ``CHK-SI-ID-ECHO`` in ``_si``.
        """
        mon = self.env.ext_axi_monitor
        for name, base in BURST_PAST_ROWS:
            row = rr.map_row(base)
            last = row.base + row.extent - 4
            _r, before = await self._lsu(SepAxiOp.READ, last)
            mon.start_beat_capture()
            r = await self._si(SepAxiOp.READ, last, length=8, burst=AXI_INCR)
            mon.take_beat_capture()
            detail = mon.last_beat_detail
            wd = (before & 0xFFFF_FFFF) | (self.rng.getrandbits(32) << 32)
            w = await self._si(SepAxiOp.WRITE, last, wdata=wd, length=8, burst=AXI_INCR)
            # The read-back of a watchdog register waits for the previous write to
            # land in the clk_wdt_i domain.
            saved = self.cfg.axi_timeout_ns
            self.cfg.axi_timeout_ns = max(saved, WDT_CDC_CLKS * self.cfg.wdt_clk_period_ns)
            try:
                _r, after = await self._lsu(SepAxiOp.READ, last)
            finally:
                self.cfg.axi_timeout_ns = saved
            self.logger.info(
                "INFO-ROW-BURST row=%s start=0x%08x len=1 rresp=%s rresp_resp=%s bresp=%s "
                "rdata=0x%016x lsu_before=0x%08x lsu_after=0x%08x",
                name,
                last,
                ",".join(_RN.get(b[0], "X") for b in detail) or "none",
                _RN.get(r.resp_code),
                _RN.get(w.resp_code),
                r.rdata,
                before & 0xFFFF_FFFF,
                after & 0xFFFF_FFFF,
            )

    async def _load_checksum(self) -> int:
        _r, crc = await self._lsu(SepAxiOp.READ, OTBN_LOAD_CHECKSUM)
        return crc & 0xFFFF_FFFF

    async def _subword_set(self, addr: int, wdata: int, tag: str) -> int:
        """LSU write and read-back of a sub-word target, with the watchdog CDC bound."""
        saved = self.cfg.axi_timeout_ns
        self.cfg.axi_timeout_ns = max(saved, WDT_CDC_CLKS * self.cfg.wdt_clk_period_ns)
        try:
            got, _exp, _mask = await self._lsu_write_reg(addr, wdata, tag)
        finally:
            self.cfg.axi_timeout_ns = saved
        return got & 0xFFFF_FFFF

    async def _subword_leg(self) -> None:
        """LSU AxSIZE 0 and 1 reads and writes to registers and memories."""
        prng = SepSeededRng(self.random_seed() ^ SUBWORD_PRELOAD_SALT)
        for name, addr, restore in SUBWORD_TARGETS:
            otbn = name == "otbn_imem"
            if otbn:
                # A memory word holds a written value before its first read; bit 0
                # makes its unstrobed lanes non-zero in both shapes.
                await self._lsu(SepAxiOp.WRITE, OTBN_LOAD_CHECKSUM, wdata=0)
                wd = self.rng.getrandbits(32) | 1
                await self._lsu(SepAxiOp.WRITE, addr, wdata=wd)
                idx = (addr - sep_reg.OTBN_IMEM_MEM_BASE_ADDR) // 4
                crc = await self._load_checksum()
                cands = [_load_checksum_golden([(1, idx, wd)], o) for o in _CKSUM_ORDERS]
                self._ctrl(
                    "OTBN-CRC-LIVE",
                    crc in cands,
                    f"crc=0x{crc:08x} candidates=[{', '.join(f'0x{c:08x}' for c in cands)}] "
                    f"idx={idx} wdata=0x{wd:08x}",
                )
            _r, cur = await self._lsu(SepAxiOp.READ, addr)
            cur &= 0xFFFF_FFFF
            orig = cur
            preload = restore and not otbn
            if preload:
                # A seeded value inside the read-write fields, with the lowest such
                # bit set: byte 0 is unstrobed in both shapes.
                rw = rr.reg_by_word()[addr].rw_mask(addr)
                pre = (prng.getrandbits(32) & rw) | (rw & -rw)
                cur = await self._subword_set(addr, pre, f"{name} sub-word preload")
            keep = name not in SUBWORD_KEEP_UNGRADED
            if keep:
                kept = [cur & ~(((1 << (8 << z)) - 1) << (8 * o)) for z, o in SUBWORD_SHAPES]
                self._ctrl(
                    "REG-SUBWORD-PRELOAD",
                    all(kept),
                    f"target={name} addr=0x{addr:08x} preload={int(preload)} "
                    f"word=0x{cur:08x} unstrobed_bits="
                    + ",".join(f"0x{k & 0xFFFF_FFFF:08x}" for k in kept),
                )
            for size, off in SUBWORD_SHAPES:
                mask = (1 << (8 << size)) - 1
                old = (cur >> (8 * off)) & mask
                wv = (~old & mask) if restore else old
                wdt = name == SUBWORD_GRADED
                coded = wdt or name in SUBWORD_BRIDGE
                code_chk = "CHK-REG-SUBWORD-WDT" if wdt else "CHK-REG-SUBWORD-BRIDGE"
                _r, before = await self._lsu(SepAxiOp.READ, addr)
                before &= 0xFFFF_FFFF
                ar = cocotb.start_soon(capture_addr_handshake("ar")) if coded else None
                rd_resp, rdata = await self._lsu(SepAxiOp.READ, addr + off, size=size, expect="any")
                if coded:
                    seen = take_handshake(ar)
                    shaped = self._ctrl(
                        "REG-SUBWORD-SHAPE",
                        seen is not None and (seen["addr"], seen["size"]) == (addr + off, size),
                        f"target={name} addr=0x{addr + off:08x} "
                        f"araddr={_hex(None if seen is None else seen['addr'])} "
                        f"arsize={_hex(None if seen is None else seen['size'])} expect={size}",
                    )
                if otbn:
                    crc_before = await self._load_checksum()
                    tl_before = int(cocotb.top.otbn_imem_tl_partial_wr_count_o.value)
                wr_resp, _w = await self._lsu(
                    SepAxiOp.WRITE, addr + off, size=size, wdata=wv, expect="any"
                )
                if otbn:
                    tl_writes = int(cocotb.top.otbn_imem_tl_partial_wr_count_o.value) - tl_before
                    self._ctrl(
                        "OTBN-SUBWORD-TL",
                        tl_writes == 1,
                        f"addr=0x{addr + off:08x} size={size} tl_partial_writes={tl_writes} "
                        "expect=1",
                    )
                    crc_after = await self._load_checksum()
                    line = (
                        f"target={name} addr=0x{addr + off:08x} size={size} "
                        f"crc_before=0x{crc_before:08x} crc_after=0x{crc_after:08x} "
                        "expect=crc_before"
                    )
                    if crc_after == crc_before:
                        self.logger.info("CHK-OTBN-IMEM-SUBWORD-CRC PASS: %s", line)
                    else:
                        self._fail("CHK-OTBN-IMEM-SUBWORD-CRC", line)
                _r, rb = await self._lsu(SepAxiOp.READ, addr)
                rb &= 0xFFFF_FFFF
                chks = [c for c, on in ((code_chk, coded), ("CHK-REG-SUBWORD-KEEP", keep)) if on]
                self.logger.info(
                    "INFO-REG-SUBWORD target=%s addr=0x%08x size=%d rd_resp=%s rdata=0x%x "
                    "wr_resp=%s wdata=0x%x word_before=0x%08x word_after=0x%08x%s",
                    name,
                    addr + off,
                    size,
                    _RN.get(rd_resp),
                    rdata & mask,
                    _RN.get(wr_resp),
                    wv,
                    before,
                    rb,
                    (" chk=" + ",".join(chks)) if chks else "",
                )
                if keep:
                    reg = rr.reg_by_word().get(addr)
                    rw = reg.rw_mask(addr) & (mask << (8 * off)) if reg else 0
                    if name in SUBWORD_LANDS:
                        landed = self._ctrl(
                            "REG-SUBWORD-LAND",
                            wr_resp == OKAY and rw != 0 and rb & rw == (wv << (8 * off)) & rw,
                            f"target={name} addr=0x{addr + off:08x} size={size} "
                            f"wr_resp={_RN.get(wr_resp)} strobed_rw_mask=0x{rw:08x} "
                            f"wdata=0x{wv:x} word_after=0x{rb:08x} "
                            "expect=OKAY,strobed_rw=wdata",
                        )
                        landing = "landed" if landed else "missing"
                    elif wr_resp != OKAY:
                        landing = "refused"
                    elif reg and rw == 0:
                        landing = "no_rw_strobed"
                    else:
                        landing = "not_graded"
                    unstrobed = 0xFFFF_FFFF & ~(mask << (8 * off))
                    line = (
                        f"target={name} addr=0x{addr + off:08x} size={size} "
                        f"wr_resp={_RN.get(wr_resp)} landing={landing} "
                        f"unstrobed_mask=0x{unstrobed:08x} word_before=0x{before:08x} "
                        f"word_after=0x{rb:08x} expect=0x{cur & unstrobed:08x}"
                    )
                    if rb & unstrobed == before & unstrobed == cur & unstrobed:
                        self.logger.info("CHK-REG-SUBWORD-KEEP PASS: %s", line)
                    else:
                        self._fail("CHK-REG-SUBWORD-KEEP", line)
                if coded:
                    line = (
                        f"target={name} addr=0x{addr + off:08x} size={size} "
                        f"rd_resp={_RN.get(rd_resp)} wr_resp={_RN.get(wr_resp)} "
                        f"expect=OKAY/SLVERR"
                    )
                    if shaped and (rd_resp, wr_resp) == (OKAY, SLVERR):
                        self.logger.info("%s PASS: %s", code_chk, line)
                    else:
                        self._fail(code_chk, line)
                if restore:
                    await self._lsu(SepAxiOp.WRITE, addr, wdata=cur)
            if preload:
                await self._subword_set(addr, orig, f"{name} sub-word restore")

    async def _fabric_csr_leg(self) -> None:
        """SI reads of fabric CSRs that the LSU staged, and of FEAT_CTRL.

        CHK-ROW-FABRIC-CSR: the inbound crossbar reaches the system CSRs, which
        program the inbound filter entries and the remaps (``fabric.adoc``, Fabric
        Topology), and forwards the other addresses below ``0x4000_0000`` to the
        local crossbar (``memory_map.adoc``, Units Unreachable from the Inbound
        Port), so an SI read of the inbound filter START word, of the alias remap
        START word and of ``FEAT_CTRL`` returns the staged value or the bring-up
        golden. Each read answers OKAY: the inbound port serves the system CSR pages
        and forwards the lifecycle controller address
        (``hw/sys/sep/doc/memory_map.adoc:112-115``), and OKAY is the code of an access
        that the owner accepts (``doc/trm/src/memory_map.adoc:83-85``). The AP and
        STEE remap words are logged
        (``INFO-ROW-FABRIC-CSR``): ``memory_map.adoc`` lists the AP/STEE remap
        regions as unreachable from the inbound port.
        """
        start_mask, _ = granule8(0xFFFF_FFFF)
        targets = (
            ("infilt_start", INFILT_BASE + FILTER_STRIDE + FILTER_START_ADDR, start_mask),
            ("alias_start", ALIAS_BASE + ALIAS_STRIDE + ALIAS_START, ALIAS_START_MASK),
            ("ap_attrs", AP_BASE + REMAP_STRIDE + REMAP_ATTRS, REMAP_OFFSET_LO_MASK),
            ("stee_attrs", STEE_BASE + REMAP_ATTRS, REMAP_OFFSET_LO_MASK),
        )
        src_addr = targets[0][1]
        for name, addr, mask in targets:
            _r, cur = await self._lsu(SepAxiOp.READ, addr)
            staged = self.rng.getrandbits(32) & mask
            await self._lsu(SepAxiOp.WRITE, addr, wdata=staged)
            _r, lsu_rb = await self._lsu(SepAxiOp.READ, addr)
            s = await self._si(SepAxiOp.READ, addr)
            line = (
                f"target={name} addr=0x{addr:08x} staged=0x{staged:08x} "
                f"lsu_rb=0x{lsu_rb & 0xFFFF_FFFF:08x} si_resp={_RN.get(s.resp_code)} "
                f"si_rdata=0x{s.rdata & 0xFFFF_FFFF:08x}"
            )
            if name in ("ap_attrs", "stee_attrs"):
                self.logger.info("INFO-ROW-FABRIC-CSR %s", line)
            elif s.resp_code == OKAY and (s.rdata & 0xFFFF_FFFF) == staged:
                self.logger.info("CHK-ROW-FABRIC-CSR PASS: %s expect=OKAY/staged", line)
            else:
                self._fail("CHK-ROW-FABRIC-CSR", f"{line} expect=OKAY/staged")
            if name == "stee_attrs":
                src = self.rng.randrange(1, 16)
                miss = self.rng.choice([u for u in range(16) if u != src])
                # Probed on the inbound filter START word of entry 1, which the SI
                # reaches; entry 0 (the probe's entry) leaves it unchanged. A
                # non-zero staged value makes a refused read that returns zero
                # data fail the data terms.
                _r, src_cur = await self._lsu(SepAxiOp.READ, src_addr)
                src_staged = self.rng.randrange(1, (start_mask >> 3) + 1) << 3
                await self._lsu(SepAxiOp.WRITE, src_addr, wdata=src_staged)
                _r, ref = await self._lsu(SepAxiOp.READ, src_addr)
                ref &= 0xFFFF_FFFF
                w = await self._si(SepAxiOp.READ, src_addr)
                await self._program_entry(src_id=src)
                got = {}
                for kind, u in (("src_match", src), ("src_mismatch", miss)):
                    t = await self._si(SepAxiOp.READ, src_addr, user=u)
                    got[kind] = (t.resp_code, t.rdata & 0xFFFF_FFFF)
                await self._program_entry()
                await self._lsu(SepAxiOp.WRITE, src_addr, wdata=src_cur)
                wild = (w.resp_code, w.rdata & 0xFFFF_FFFF)
                line = (
                    f"target=infilt_start entry_src_id={src} axuser_match=0x{src:x} "
                    f"axuser_mismatch=0x{miss:x} wildcard={_RN.get(wild[0])}/0x{wild[1]:08x} "
                    f"match={_RN.get(got['src_match'][0])}/0x{got['src_match'][1]:08x} "
                    f"mismatch={_RN.get(got['src_mismatch'][0])}/0x{got['src_mismatch'][1]:08x} "
                    f"staged=0x{src_staged:08x} lsu_rb=0x{ref:08x} "
                    f"expect=OKAY/0x{src_staged:08x},OKAY/0x{src_staged:08x},DECERR"
                )
                if (
                    ref == src_staged
                    and wild == (OKAY, ref)
                    and got["src_match"] == (OKAY, ref)
                    and got["src_mismatch"][0] == RESP_DECERR
                ):
                    self.logger.info("CHK-ROW-FILTER-SRC PASS: %s", line)
                else:
                    self._fail("CHK-ROW-FILTER-SRC", line)
            await self._lsu(SepAxiOp.WRITE, addr, wdata=cur)
        # FEAT_CTRL sits behind the local crossbar, so each SI read must show its
        # AR at the crossbar's ext initiator, past the inbound filter: a refused
        # read that returns zero data then fails on the count, not on the data.
        _r, lsu_v = await self._lsu(SepAxiOp.READ, LCC_FEAT_CTRL)
        task, ars = self.watch_xbar_ext_in(write=False)
        try:
            lo = await self._si(SepAxiOp.READ, LCC_FEAT_CTRL)
            hi = await self._si(SepAxiOp.READ, LCC_FEAT_CTRL + 4)
        finally:
            task.kill()
        n_ar = sum(1 for a in ars if (a & ~0x7) == (LCC_FEAT_CTRL & ~0x7))
        got = ((hi.rdata & 0xFFFF_FFFF) << 32) | (lo.rdata & 0xFFFF_FFFF)
        line = (
            f"target=lc_feat_ctrl addr=0x{LCC_FEAT_CTRL:08x} lsu_rb=0x{lsu_v & 0xFFFF_FFFF:08x} "
            f"si_resp={_RN.get(lo.resp_code)},{_RN.get(hi.resp_code)} si_rdata=0x{got:016x} "
            f"ext_ar={n_ar} expect=OKAY,OKAY/0x{self.feat_golden:016x},ext_ar=2"
        )
        okay = lo.resp_code == OKAY and hi.resp_code == OKAY
        if okay and got == self.feat_golden and n_ar == 2:
            self.logger.info("CHK-ROW-FABRIC-CSR PASS: %s", line)
        else:
            self._fail("CHK-ROW-FABRIC-CSR", line)

    # ---------------------------------------------------------- register pages
    def _page_draw(self, *, write: bool, beats: int = 1) -> SepInboundAttrs:
        """Seeded request attributes for one SI access with AxLOCK 0.

        Inbound entry 0 sets ``allow_ns`` = 1, which matches non-secure requests
        only (``hw/ip/axi_filter/doc/index.adoc``, Match, Then Permit), so AxPROT[1]
        is set; every other drawn field is not a filter decision input."""
        a = SepInboundAttrs(self.page_rng, write=write, beats=beats, lock_ok=False)
        a.prot |= PROT_NS
        return a

    @staticmethod
    def _page_flip(drawn: dict[str, int], *, write: bool) -> dict[str, int]:
        """``drawn`` with AxPROT[0] and [2], AxUSER, AxQOS and AxREGION inverted."""
        user = cocotb.top.m_axi_awuser if write else cocotb.top.m_axi_aruser
        return {
            **drawn,
            "prot": drawn["prot"] ^ 0b101,
            "user": drawn["user"] ^ ((1 << len(user)) - 1),
            "qos": drawn["qos"] ^ 0xF,
            "region": drawn["region"] ^ 0xF,
        }

    def _page_complement(self, a: SepInboundAttrs) -> SepInboundAttrs:
        """``a`` with the fields of ``_page_flip`` and WUSER inverted, same AxID and AxCACHE."""
        write = "wuser" in a.attrs
        drawn = {"prot": a.prot, "user": a.user, **a.attrs}
        flip = self._page_flip(drawn, write=write)
        b = copy.copy(a)
        b.prot, b.user = flip["prot"], flip["user"]
        b.attrs = {k: flip[k] for k in a.attrs}
        if write:
            b.attrs["wuser"] = a.attrs["wuser"] ^ ((1 << len(cocotb.top.m_axi_wuser)) - 1)
        return b

    @staticmethod
    def _page_reg(addr: int) -> rr.Reg:
        """A target whose every field bit is sw = rw, so a write fixes the whole word."""
        reg = rr.reg_by_word()[addr]
        if not reg.stable or reg.rw_mask(addr) != reg.word_mask(addr):
            raise RuntimeError(f"0x{addr:08x} ({reg.name}) is not a stable all-rw register")
        return reg

    async def _page_attr_writes(
        self,
        row: str,
        addr: int,
        legs: tuple[tuple[dict[str, int], int, int], ...] | None = None,
        count: str = "attr_write",
    ) -> None:
        """CHK-ROW-ATTR-WRITE: SI writes with drawn AW and W attributes land.

        The target field is ``sw = rw`` in its RDL, and the inbound filter
        matches on the address, AxPROT[1], the source ID in AxUSER[3:0] and AxLEN only
        (``hw/ip/axi_filter/doc/index.adoc``, Match, Then Permit;
        ``doc/integrator/src/smu-composition.adoc:237-240``), so no other drawn field
        changes the access. Each write
        answers OKAY and the LSU read-back is the RDL write result of the complement
        of the previous value.

        ``legs``: the (attributes, WUSER, AxID) pair the rounds alternate; the
        default draws one set and flips it with ``_page_flip`` under one AxID.
        """
        reg = self._page_reg(addr)
        if legs is None:
            a = self._page_draw(write=True)
            base = {"prot": a.prot, "user": a.user}
            base.update({k: a.attrs[k] for k in ("cache", "qos", "region", "lock")})
            wmask = (1 << len(cocotb.top.m_axi_wuser)) - 1
            legs = (
                (base, a.attrs["wuser"], a.axi_id),
                (self._page_flip(base, write=True), a.attrs["wuser"] ^ wmask, a.axi_id),
            )
        for k in range(ATTR_ROUNDS):
            drawn, wuser, axi_id = legs[k % 2]
            cur = self._expect_reg(addr)
            wd = (~cur) & 0xFFFF_FFFF
            s, seen = await self._si_attrs(
                SepAxiOp.WRITE, addr, drawn, wdata=wd, wuser=wuser, axi_id=axi_id
            )
            want = {**drawn, "addr": addr, "size": AXI_SIZE_32, "wuser": wuser, "id": axi_id}
            reach = self._attr_ctrl(row, "W", want, seen)
            exp, mask = rr.write_readback(addr, cur, wd)
            _r, back = await self._lsu(SepAxiOp.READ, addr, lsu_shape=True)
            self.regval[addr] = exp
            ok = reach and s.resp_code == OKAY and (back & mask) == (exp & mask)
            line = (
                f"row={row} reg={reg.name} addr=0x{addr:08x} round={k} attrs=[{_attr_txt(drawn)}] "
                f"wuser=0x{wuser:x} id=0x{axi_id:x} bresp={_RN.get(s.resp_code)} "
                f"wdata=0x{wd:08x} before=0x{cur:08x} readback=0x{back & mask:08x} "
                f"expect=OKAY/0x{exp & mask:08x}"
            )
            if ok:
                self.logger.info("CHK-ROW-ATTR-WRITE PASS: %s", line)
            else:
                self._fail("CHK-ROW-ATTR-WRITE", line)
            self.page_counts[count] += 1

    async def _page_attr_reads(self) -> None:
        """SI reads of ``CSID`` with drawn AR attributes, graded by CHK-ROW."""
        reg = self._page_reg(SPI_CSID)
        a = self._page_draw(write=False)
        base = {"prot": a.prot, "user": a.user}
        base.update({k: a.attrs[k] for k in ("cache", "qos", "region", "lock")})
        legs = (base, self._page_flip(base, write=False))
        model = self._expect_reg(SPI_CSID)
        for k in range(ATTR_ROUNDS):
            await self._attr_read("spi_host", reg, legs[k % 2], kind="page")
            self.page_counts["attr_read"] += 1
        self.regval[SPI_CSID] = model

    @staticmethod
    def _dead_span(base: int) -> tuple[int, int]:
        """First and end byte of the unbacked rest of the page of the row at ``base``."""
        row = rr.map_row(base)
        first = row.base + row.extent
        end = min(row.end + 1, (row.base & ~(AXI_PAGE - 1)) + AXI_PAGE)
        if end - first < 4 * AXI_MAX_BEATS:
            raise RuntimeError(
                f"{row.unit}: unbacked span 0x{first:08x}..0x{end:08x} holds no "
                f"{AXI_MAX_BEATS}-beat burst"
            )
        return first, end

    async def _page_keep_snapshot(self, row: str) -> dict[int, int]:
        if row == "dma":
            regs = rr.snapshot_regs("dma")
        elif row == "spi_host":
            regs = self._spi_regs()
        else:
            page = REST_PAGES[row][0] & ~(AXI_PAGE - 1)
            regs = [r for r in rr.all_regs() if page <= r.addr < page + AXI_PAGE and r.stable]
        out = {}
        for reg in regs:
            for w in reg.words:
                _r, v = await self._lsu(SepAxiOp.READ, w, lsu_shape=True)
                out[w] = v & reg.word_mask(w)
        return out

    async def _page_burst(
        self,
        row: str,
        op: SepAxiOp,
        start: int,
        nbeats: int,
        burst: int,
        *,
        dead: bool,
        lock: bool = False,
        attrs: SepInboundAttrs | None = None,
        r_hold: int = 0,
        w_hold: int = 0,
    ) -> None:
        """One SI burst of 32-bit beats into a register page.

        CHK-ROW-REGPAGE-BURST-PROTO: a read returns AxLEN + 1 R beats with RLAST
        on the last beat only, and every RID and the BID equal the AxID (IHI 0022
        A3.4.1 and the ID rules; ``hw/sys/sep/doc/fabric.adoc:20-23``, the bridge
        "retains the AXI IDs needed for responses").
        CHK-ROW-REGPAGE-LOCK (``lock``): the code and the read data equal the map cell
        of the word.
        INFO-ROW-REGPAGE-BURST: the per-beat codes and read data. Register regions
        accept single beats only and "the later beats of a burst to a register
        region may be answered with errors or reach other registers"
        (``hw/sys/sep/doc/memory_map.adoc:99-103``), so no beat value is graded.
        INFO-ROW-REGPAGE-KEEP (write wholly in the unbacked rest): the LSU
        snapshot of the stable registers of the page before and after the burst.
        Only the SI master issues these bursts (``fabric.adoc:37-39``).

        ``attrs``: the request attributes; drawn from the page stream when None.
        ``lock``: one beat with AxLOCK 1, an exclusive-legal shape (IHI 0022
        A7.2.4), placed in the unbacked rest of the page.
        ``r_hold``: least cycles the SI master holds RREADY low from the issue of
        the read (legal backpressure, IHI 0022 A3.2.1); CTRL-ROW-REGPAGE-RHOLD
        records that RREADY was low for that long before the first R handshake and
        that R beats waited on it.
        ``w_hold``: cycles the SI master delays the first W beat of a write
        behind its AW (AW may lead W, IHI 0022 A3.3.1);
        CTRL-ROW-REGPAGE-WHOLD records that the AW handshake came first and that
        the first WVALID lagged the first AWVALID by at least ``w_hold`` cycles.
        """
        write = op is SepAxiOp.WRITE
        d = "W" if write else "R"
        kind = "lock" if lock else "incr" if burst == AXI_INCR else "wrap"
        addrs = [start + 4 * i for i in range(nbeats)]
        if (start & ~(AXI_PAGE - 1)) != ((addrs[-1] + 3) & ~(AXI_PAGE - 1)):
            raise RuntimeError(f"burst at 0x{start:08x} of {nbeats} beats crosses a 4 KB page")
        a = attrs or self._page_draw(write=write, beats=nbeats)
        if lock:
            a.attrs["lock"] = 1
        words = [self.page_rng.getrandbits(32) for _ in addrs] if write else [0] * nbeats
        before = await self._page_keep_snapshot(row) if write and dead else None
        hold = {"r_wait": 0}
        if r_hold or w_hold:
            drv = self.env.ext_axi_agent.driver.axi.driver
            obs = _si_obs()
            watch = cocotb.start_soon(_watch_si_depth(obs))
            r_arm = r_hold + READY_HOLD_MARGIN if r_hold else 0
            drv.set_timing(AxiTimingProfile(r_ready_delay=r_arm, w_delay=w_hold))
            try:
                s, beats, ax = await self._si_burst(op, start, nbeats, words, burst=burst, attrs=a)
            finally:
                drv.set_timing(AxiTimingProfile())
                watch.kill()
            hold = obs
        else:
            s, beats, ax = await self._si_burst(op, start, nbeats, words, burst=burst, attrs=a)
        detail = list(self.env.ext_axi_monitor.last_beat_detail) if not write else []
        tag = (
            f"row={row} dir={d} burst={kind} start=0x{start:08x} len={nbeats - 1} size=2 "
            f"dead={int(dead)} id=0x{a.axi_id:x} attrs=[{a}]"
        )
        self._ctrl(
            "ROW-REGPAGE-BURST-SHAPE", self._shape_ok(ax, start, nbeats, burst), f"{tag} ax={ax}"
        )
        self.page_counts[f"{row}_{kind}_{d}_{'dead' if dead else 'reg'}"] += 1
        if r_hold:
            self._ctrl(
                "ROW-REGPAGE-RHOLD",
                hold["r_wait"] > 0 and hold["r_low"] >= r_hold,
                f"{tag} r_hold={r_hold} r_wait_cycles={hold['r_wait']} "
                f"rready_low_cycles={hold['r_low']}",
            )
        if w_hold:
            self._ctrl(
                "ROW-REGPAGE-WHOLD",
                hold["aw_lead"] > 0 and hold["w_lag"] >= w_hold,
                f"{tag} w_hold={w_hold} aw_lead_cycles={hold['aw_lead']} "
                f"w_lag_cycles={hold['w_lag']}",
            )

        exp_id = a.axi_id
        if write:
            proto = s.resp_id == exp_id
            pline = f"{tag} bid={_hex(s.resp_id)} expect_id=0x{exp_id:x}"
        else:
            rids = [rid for _c, rid, _l in detail]
            lasts = [last for _c, _r, last in detail]
            proto = (
                len(detail) == nbeats
                and all(rid == exp_id for rid in rids)
                and lasts == [0] * (nbeats - 1) + [1]
            )
            pline = (
                f"{tag} beats={len(detail)} expect_beats={nbeats} "
                f"rid_mismatch={sum(1 for rid in rids if rid != exp_id)} expect_id=0x{exp_id:x} "
                f"rlast_at={[i for i, last in enumerate(lasts) if last]}"
            )
        if proto:
            self.logger.info("CHK-ROW-REGPAGE-BURST-PROTO PASS: %s", pline)
        else:
            self._fail("CHK-ROW-REGPAGE-BURST-PROTO", pline)

        if write:
            codes = _RN.get(s.resp_code, s.resp_code)
            data = "na"
        else:
            got = [(s.rdata >> (32 * i)) & 0xFFFF_FFFF for i in range(nbeats)]
            codes = ",".join(str(_RN.get(c, c)) for c in beats)
            data = ",".join(f"{g:x}" for g in got)
        if not lock:
            self.logger.info(
                "INFO-ROW-REGPAGE-BURST LOG: %s codes=%s rdata=%s graded=0", tag, codes, data
            )
        else:
            cell = rr.expected_cell(start, "w" if write else "r")
            got_codes = [s.resp_code] if write else list(beats)
            data_ok = write or got[0] == cell.rdata
            lline = (
                f"{tag} code={codes} rdata={data} "
                f"expect={_RN[cell.resp]}/{'na' if write else f'{cell.rdata:x}'} "
                f"({cell.row}, {cell.column})"
            )
            if got_codes == [cell.resp] and data_ok:
                self.logger.info("CHK-ROW-REGPAGE-LOCK PASS: %s", lline)
            else:
                self._fail("CHK-ROW-REGPAGE-LOCK", lline)

        if before is not None:
            after = await self._page_keep_snapshot(row)
            diff = [
                f"0x{w:08x}:0x{v:x}->0x{after[w]:x}" for w, v in before.items() if after[w] != v
            ]
            self.logger.info(
                "INFO-ROW-REGPAGE-KEEP LOG: %s bresp=%s words_compared=%d changed=%d diff=%s "
                "graded=0",
                tag,
                _RN.get(s.resp_code),
                len(before),
                len(diff),
                diff,
            )

    async def _mbox_unlock_writes(self) -> None:
        """CHK-ROW-MBOX-UNLOCK: AxLOCK 0 SI writes of mailbox 7 inbound ``WIRQT``."""
        rng = SepSeededRng(self.random_seed() ^ _MBOX_UNLOCK_SALT)
        normal = {"lock": 0}
        s = await self._si(SepAxiOp.READ, MBOX7_IN_WIRQT, attrs=normal, rng=rng)
        before = s.rdata & 0xFFFF_FFFF
        # A value below MailboxDepth other than the one read.
        v = rng.randrange(MAILBOX_DEPTH - 1)
        v = v + 1 if v >= before else v
        for value in (v, before):
            task = cocotb.start_soon(capture_ax("aw", "m_axi"))
            w = await self._si(SepAxiOp.WRITE, MBOX7_IN_WIRQT, wdata=value, attrs=normal, rng=rng)
            aw = take_handshake(task)
            r = await self._si(SepAxiOp.READ, MBOX7_IN_WIRQT, attrs=normal, rng=rng)
            got = r.rdata & 0xFFFF_FFFF
            line = (
                f"addr=0x{MBOX7_IN_WIRQT:08x} wrote=0x{value:x} bresp={_RN.get(w.resp_code)} "
                f"read=0x{got:x} rresp={_RN.get(r.resp_code)} depth={MAILBOX_DEPTH} "
                f"first_read=0x{before:x} first_rresp={_RN.get(s.resp_code)}"
            )
            if not self._ctrl(
                "ROW-MBOX-UNLOCK-ISSUE",
                aw is not None and aw["lock"] == 0 and aw["addr"] == MBOX7_IN_WIRQT,
                f"{line} aw={aw}",
            ):
                continue
            codes = (s.resp_code, w.resp_code, r.resp_code)
            if all(c == RESP_OKAY for c in codes) and got == value:
                self.logger.info("CHK-ROW-MBOX-UNLOCK PASS: %s", line)
            else:
                self._fail("CHK-ROW-MBOX-UNLOCK", f"{line}; want OKAY/OKAY and 0x{value:x}")

    async def _reg_page_legs(self) -> None:
        """Attribute writes to the DMA and SPI host register pages, attribute
        reads of the SPI host page, and long INCR and WRAP bursts into both pages."""
        rng = self.page_rng
        for row, addr in PAGE_ATTR_REGS:
            await self._lsu_write_reg(
                addr, rng.getrandbits(32) | 1, f"{row} attribute-leg preload", lsu_shape=True
            )
            self.logger.info(
                "CTRL-ROW-ATTR-PRELOAD LOG: row=%s addr=0x%08x model=0x%08x",
                row,
                addr,
                self._expect_reg(addr),
            )
            await self._page_attr_writes(row, addr)
        await self._page_attr_reads()
        for row, base in REG_PAGES:
            first, end = self._dead_span(base)
            for op in (SepAxiOp.WRITE, SepAxiOp.READ):
                start = first + 4 * rng.randrange(0, (end - first) // 4 - AXI_MAX_BEATS + 1)
                read = op is SepAxiOp.READ
                await self._page_burst(
                    row,
                    op,
                    start,
                    AXI_MAX_BEATS,
                    AXI_INCR,
                    dead=True,
                    r_hold=REGPAGE_R_HOLD if read else 0,
                    w_hold=0 if read else REGPAGE_W_HOLD,
                )
                nbeats = rng.choice(WRAP_BEATS)
                win = 4 * nbeats
                lo = -(-first // win) * win
                start = lo + win * rng.randrange(0, (end - lo) // win)
                await self._page_burst(row, op, start, nbeats, AXI_WRAP, dead=True)
        reg = rng.choice(rr.stable_regs("dma"))
        room = ((reg.addr & ~(AXI_PAGE - 1)) + AXI_PAGE - reg.addr) // 4
        nbeats = rng.randrange(2, min(AXI_MAX_BEATS, room) + 1)
        await self._page_burst("dma", SepAxiOp.READ, reg.addr, nbeats, AXI_INCR, dead=False)
        spans = {row: self._dead_span(base) for row, base in REG_PAGES}
        for row, (first, end) in REST_PAGES.items():
            spans[row] = (first, end)
            for op in (SepAxiOp.WRITE, SepAxiOp.READ):
                a = self._page_draw(write=op is SepAxiOp.WRITE, beats=AXI_MAX_BEATS)
                await self._page_burst(row, op, first, AXI_MAX_BEATS, AXI_INCR, dead=True, attrs=a)
                nbeats = rng.choice(WRAP_BEATS)
                win = 4 * nbeats
                start = first + win * rng.randrange(0, (end - first) // win)
                await self._page_burst(
                    row, op, start, nbeats, AXI_WRAP, dead=True, attrs=self._page_complement(a)
                )
        for row, (first, _end) in spans.items():
            for op in (SepAxiOp.WRITE, SepAxiOp.READ):
                await self._page_burst(row, op, first, 1, AXI_INCR, dead=True, lock=True)
        await self._mbox_unlock_writes()
        want = 2 * len(REG_PAGES) * 2 + 1 + 2 * len(REST_PAGES) * 2 + 2 * len(spans)
        n_burst = sum(v for k, v in self.page_counts.items() if not k.startswith("attr_"))
        self._ctrl(
            "ROW-REGPAGE-RAND",
            n_burst == want
            and self.page_counts["attr_write"] == ATTR_ROUNDS * len(PAGE_ATTR_REGS)
            and self.page_counts["attr_read"] == ATTR_ROUNDS,
            f"bursts={n_burst} expect={want} counts={dict(sorted(self.page_counts.items()))}",
        )

    # ------------------------------------------------- target attribute leg
    def _tgt_legs(self, *, write: bool) -> tuple[tuple[dict[str, int], int, int], ...]:
        """Two (attributes, WUSER, AxID) sets: a seeded draw and its complement.

        AxPROT, AxUSER, AxQOS, AxREGION, WUSER and AxID are inverted; AxCACHE
        takes the other value of a complementary non-reserved pair; AxLOCK is 0.
        The rounds alternate the two sets, so every bit of every field moves both
        ways on each target. AxPROT[1] takes both values, and the leg's filter
        entries admit both."""
        r = self.attr_rng
        a = SepInboundAttrs(r, write=write, lock_ok=False)
        ch = "aw" if write else "ar"
        umask = (1 << len(getattr(cocotb.top, f"m_axi_{ch}user"))) - 1
        imask = (1 << len(getattr(cocotb.top, f"m_axi_{ch}id"))) - 1
        wmask = (1 << len(cocotb.top.m_axi_wuser)) - 1
        c0, c1 = r.choice(CACHE_PAIRS)
        aid = r.randrange(1, imask)
        wuser = a.attrs["wuser"] if write else 0
        d = {
            "prot": a.prot,
            "user": a.user,
            "cache": c0,
            "qos": a.attrs["qos"],
            "region": a.attrs["region"],
            "lock": 0,
        }
        f = {
            "prot": a.prot ^ 0b111,
            "user": a.user ^ umask,
            "cache": c1,
            "qos": a.attrs["qos"] ^ 0xF,
            "region": a.attrs["region"] ^ 0xF,
            "lock": 0,
        }
        return (d, wuser, aid), (f, wuser ^ wmask, aid ^ imask)

    def _tgt_admit(self, addr: int, write: bool, drawn: dict[str, int]) -> int | None:
        """The filter verdict of the leg's entries: None when admitted, else DECERR
        (``hw/ip/axi_filter/doc/index.adoc``, Blocked Transactions)."""
        v = self.tgt_filter.verdict(
            addr, write=write, prot1=(drawn["prot"] >> 1) & 1, user=drawn["user"]
        )
        return None if v.allowed else DECERR

    async def _attr_entries(self, enable: bool) -> None:
        """Program (or reset) the leg's secure local entry and the two External entries."""
        bank = SepFilterBank(self, "in")
        self.tgt_filter = FilterModel(bank.n, "in")
        local = FilterEntry(
            start=_SEP_LOCAL[0],
            end=_SEP_LOCAL[1],
            enabled=True,
            read_allowed=True,
            write_allowed=True,
            allow_ns=bool((SI_PROT >> 1) & 1),
            allow_burst=True,
        )
        self.tgt_filter.set(0, local)
        idxs = (TGT_SEC_ENTRY, *TGT_EXT_ENTRIES)
        if not enable:
            for i in idxs:
                await bank.restore_reset(i)
            return
        ents = (
            replace(local, allow_ns=False),
            replace(local, start=EXT_BASE, end=EXT_END),
            replace(local, start=EXT_BASE, end=EXT_END, allow_ns=False),
        )
        for i, e in zip(idxs, ents):
            await bank.program(i, e)
            self.tgt_filter.set(i, e)

    async def _tgt_access(
        self,
        row: str,
        op: SepAxiOp,
        addr: int,
        leg: tuple[dict[str, int], int, int],
        *,
        size: int = 2,
        wdata: int = 0,
    ) -> tuple[SepAxiAccessSeq, bool]:
        """One SI access of the leg; returns the sequence and CTRL-ROW-ATTR."""
        drawn, wuser, aid = leg
        write = op is SepAxiOp.WRITE
        s, seen = await self._si_attrs(
            op,
            addr,
            drawn,
            size=size,
            wdata=wdata,
            wuser=wuser if write else None,
            axi_id=aid,
        )
        want = {**drawn, "addr": addr, "size": size, "id": aid}
        if write:
            want["wuser"] = wuser
        return s, self._attr_ctrl(row, "W" if write else "R", want, seen)

    async def _tgt_cell(
        self,
        row: str,
        op: SepAxiOp,
        addr: int,
        leg: tuple[dict[str, int], int, int],
        exp_resp: int,
        exp_rdata: int | None = None,
        *,
        size: int = 2,
        cite: str,
    ) -> None:
        """CHK-ROW-ATTR-CELL: an SI access with drawn attributes to an unbacked or
        refusing cell answers the cell's code (and read data where stated).

        The cell holds for any request attributes; the leg's filter verdict
        (DECERR when no entry admits) overrides it."""
        write = op is SepAxiOp.WRITE
        n = 1 << size
        wd = self.attr_rng.getrandbits(8 * n) if write else 0
        s, reach = await self._tgt_access(row, op, addr, leg, size=size, wdata=wd)
        blocked = self._tgt_admit(addr, write, leg[0])
        want_resp = exp_resp if blocked is None else blocked
        want_data = exp_rdata if blocked is None else None
        got = s.rdata & ((1 << (8 * min(n, 4))) - 1)
        ok = reach and s.resp_code == want_resp and (write or want_data is None or got == want_data)
        line = (
            f"row={row} dir={'W' if write else 'R'} size={size} addr=0x{addr:08x} "
            f"id=0x{leg[2]:x} attrs=[{_attr_txt(leg[0])}] resp={_RN.get(s.resp_code)} "
            f"rdata={'na' if write else f'0x{got:x}'} expect={_RN.get(want_resp)}/"
            f"{'na' if write or want_data is None else f'0x{want_data:x}'} "
            f"filter={'admit' if blocked is None else 'block'} src={cite}"
        )
        if ok:
            self.logger.info("CHK-ROW-ATTR-CELL PASS: %s", line)
        else:
            self._fail("CHK-ROW-ATTR-CELL", line)
        self.page_counts["tgt_cell"] += 1

    async def _tgt_reg_reads(self, row: str, addr: int) -> None:
        """SI reads of a target register with the leg's drawn attributes (CHK-ROW)."""
        reg = self._page_reg(addr)
        legs = self._tgt_legs(write=False)
        model = self._expect_reg(addr)
        for k in range(ATTR_ROUNDS):
            drawn, _w, aid = legs[k % 2]
            if self._tgt_admit(addr, False, drawn) is not None:
                raise RuntimeError(f"{row}: the leg's entries do not admit 0x{addr:08x}")
            await self._attr_read(row, reg, drawn, axi_id=aid, kind="target")
            self.page_counts["tgt_read"] += 1
        self._tgt_nonzero(row, reg, [model & reg.word_mask(addr)] * ATTR_ROUNDS)
        self.regval[addr] = model

    def _tgt_nonzero(self, row: str, reg: rr.Reg, expects: list[int]) -> None:
        """CTRL-ROW-TGT-NONZERO: for a row in ``NONZERO_LIVE``, at least one graded
        target-leg SI read of ``reg`` expects a non-zero value, so a read decoded
        onto a word that reads 0 fails its CHK-ROW line."""
        if row not in rr.NONZERO_LIVE:
            return
        line = (
            f"row={row} reg={reg.name} addr=0x{reg.addr:08x} reads={len(expects)} "
            f"nonzero={sum(1 for e in expects if e)} "
            f"expects={','.join(f'0x{e:08x}' for e in expects)}"
        )
        self._ctrl("ROW-TGT-NONZERO", any(expects), line)

    async def _tgt_reg_leg(self) -> None:
        """Register writes and reads with drawn attributes on every target that has
        a plain register: CHK-ROW-ATTR-WRITE and CHK-ROW."""
        for row, addr in TGT_WRITE_REGS:
            # A watchdog read-back waits for the previous write to land in the
            # clk_wdt_i domain.
            saved = self.cfg.axi_timeout_ns
            if row == "wdt":
                self.cfg.axi_timeout_ns = max(saved, WDT_CDC_CLKS * self.cfg.wdt_clk_period_ns)
            try:
                await self._lsu_write_reg(
                    addr,
                    self.attr_rng.getrandbits(32) | 1,
                    f"{row} target-leg preload",
                    lsu_shape=True,
                )
                legs = self._tgt_legs(write=True)
                for drawn, _w, _i in legs:
                    if self._tgt_admit(addr, True, drawn) is not None:
                        raise RuntimeError(f"{row}: the leg's entries do not admit 0x{addr:08x}")
                await self._page_attr_writes(row, addr, legs=legs, count="tgt_write")
                await self._tgt_reg_reads(row, addr)
            finally:
                self.cfg.axi_timeout_ns = saved

    async def _tgt_cell_leg(self) -> None:
        """Drawn-attribute accesses to the TRNG window, a crypto Reserved row and
        the entropy pool (CHK-ROW-ATTR-CELL)."""
        r = self.attr_rng
        trng = TRNG_BASE + 4 * r.randrange(TRNG_SIZE // 4)
        rsvd_base = r.choice([b for b in rr.RESERVED_BASES if in_crypto_region(b)])
        rsvd_row = rr.reserved_row(rsvd_base)
        rsvd = rsvd_base + 4 * r.randrange((rsvd_row.end + 1 - rsvd_base) // 4)
        pool_past = POOL_BASE + POOL_EXTENT
        pool_rd = pool_past + 4 * r.randrange((AXI_PAGE - POOL_EXTENT) // 4)
        pool_wr = POOL_BASE + 8 * r.randrange(AXI_PAGE // 8)
        for op in (SepAxiOp.WRITE, SepAxiOp.READ):
            write = op is SepAxiOp.WRITE
            for row, addr, cite in (
                ("trng", trng, "memory_map.adoc:87-94"),
                ("crypto_rsvd", rsvd, "sep_memory_map.rdl Reserved row"),
            ):
                cell = rr.expected_cell(addr, "w" if write else "r") if row != "trng" else None
                exp = (TRNG_RESP, TRNG_RDATA) if cell is None else (cell.resp, cell.rdata)
                legs = self._tgt_legs(write=write)
                for k in range(ATTR_ROUNDS):
                    await self._tgt_cell(row, op, addr, legs[k % 2], *exp, cite=cite)
        legs = self._tgt_legs(write=True)
        for k, (size, off) in enumerate(POOL_WRITE_SHAPES):
            await self._tgt_cell(
                "pool",
                SepAxiOp.WRITE,
                pool_wr + off,
                legs[k % 2],
                POOL_WRITE_RESP,
                size=size,
                cite="entropy_pool.adoc:38-39",
            )
        legs = self._tgt_legs(write=False)
        for k in range(ATTR_ROUNDS):
            await self._tgt_cell(
                "pool",
                SepAxiOp.READ,
                pool_rd,
                legs[k % 2],
                POOL_UNMAPPED_RESP,
                POOL_UNMAPPED_RDATA,
                cite="entropy_pool.adoc:47-48",
            )

    async def _tgt_ext_leg(self) -> None:
        """SEP External window and eFuse shim word with drawn attributes.

        CHK-ROW-EXT-FWD: each SI access above the shim leaves on the extension
        port once with the issued address (``hw/sys/sep/doc/memory_map.adoc``, SEP
        External row: the adopter's implementation answers; ``fabric.adoc:139-153``,
        the inbound path forwards addresses below 0x4000_0000 into the local
        fabric). INFO-ROW-EXT-RESP: the response is adopter-defined, so its code is
        logged. CHK-ROW-EXT-SHIM: SI accesses to the shim word never leave on the
        extension port (``hw/sys/sep/doc/memory_map.adoc:164-170``: the shim window
        is forwarded unchanged to the SHIM) and answer OKAY
        (``doc/trm/src/memory_map.adoc:83-85``). Each SI write flips the lowest
        ``sw = rw`` bit of the word, and the LSU read after it returns the RDL write
        result; each SI read and the LSU read after it return the current value. The
        word values come from the reference SHIM register description
        (``efuse_shim_ctrl.rdl``), so they and the code grade the bench SHIM model; the
        routing is the DUT claim. The leg restores the word."""
        r = self.attr_rng
        ext = EXT_BASE + AXI_PAGE + 4 * r.randrange((EXT_END + 1 - EXT_BASE - AXI_PAGE) // 4)
        for op in (SepAxiOp.WRITE, SepAxiOp.READ):
            write = op is SepAxiOp.WRITE
            legs = self._tgt_legs(write=write)
            for k in range(ATTR_ROUNDS):
                task, seen = self._watch_handshakes("pr_ext", write=write)
                try:
                    s, reach = await self._tgt_access(
                        "sep_external", op, ext, legs[k % 2], wdata=r.getrandbits(32)
                    )
                finally:
                    task.kill()
                blocked = self._tgt_admit(ext, write, legs[k % 2][0])
                want = [] if blocked is not None else [ext]
                line = (
                    f"dir={'W' if write else 'R'} addr=0x{ext:08x} id=0x{legs[k % 2][2]:x} "
                    f"attrs=[{_attr_txt(legs[k % 2][0])}] pr_ext="
                    f"[{' '.join(f'0x{a:08x}' for a in seen)}] expect="
                    f"[{' '.join(f'0x{a:08x}' for a in want)}]"
                )
                if reach and seen == want:
                    self.logger.info("CHK-ROW-EXT-FWD PASS: %s", line)
                else:
                    self._fail("CHK-ROW-EXT-FWD", line)
                self.logger.info(
                    "INFO-ROW-EXT-RESP LOG: %s resp=%s rdata=%s graded=0",
                    line,
                    _RN.get(s.resp_code),
                    "na" if write else f"0x{s.rdata & 0xFFFF_FFFF:08x}",
                )
                self.page_counts["tgt_ext"] += 1

        _r, ref = await self._lsu(SepAxiOp.READ, SHIM_WORD, expect="any", lsu_shape=True)
        ref &= 0xFFFF_FFFF
        shim = rr.reg_by_word()[SHIM_WORD]
        rw = shim.rw_mask(SHIM_WORD)
        cur = ref
        for op in (SepAxiOp.WRITE, SepAxiOp.READ):
            write = op is SepAxiOp.WRITE
            legs = self._tgt_legs(write=write)
            for k in range(ATTR_ROUNDS):
                wd = cur ^ (rw & -rw)
                exp, mask = rr.write_readback(SHIM_WORD, cur, wd) if write else (cur, 0xFFFF_FFFF)
                task, seen = self._watch_handshakes("pr_ext", write=write)
                try:
                    s, reach = await self._tgt_access(
                        "efuse_shim", op, SHIM_WORD, legs[k % 2], wdata=wd
                    )
                finally:
                    task.kill()
                _r, after = await self._lsu(SepAxiOp.READ, SHIM_WORD, expect="any", lsu_shape=True)
                after &= 0xFFFF_FFFF
                got = s.rdata & 0xFFFF_FFFF
                want_port = []
                line = (
                    f"dir={'W' if write else 'R'} addr=0x{SHIM_WORD:08x} id=0x{legs[k % 2][2]:x} "
                    f"attrs=[{_attr_txt(legs[k % 2][0])}] pr_ext={len(seen)} "
                    f"expect_pr_ext={len(want_port)} wdata={f'0x{wd:08x}' if write else 'na'} "
                    f"before=0x{cur:08x} si_rdata={'na' if write else f'0x{got:08x}'} "
                    f"lsu_after=0x{after:08x} resp={_RN.get(s.resp_code)} "
                    f"expect=OKAY/0x{exp & mask:08x} field_mask=0x{mask:08x}"
                )
                ok = (
                    reach
                    and s.resp_code == OKAY
                    and seen == want_port
                    and (after & mask) == (exp & mask)
                    and (not write or (exp & mask) != (cur & mask))
                    and (write or (got & mask) == (cur & mask))
                )
                cur = after
                if ok:
                    self.logger.info("CHK-ROW-EXT-SHIM PASS: %s", line)
                else:
                    self._fail("CHK-ROW-EXT-SHIM", line)
                self.page_counts["tgt_shim"] += 1
        await self._lsu_write_reg(SHIM_WORD, ref, "efuse_shim restore", lsu_shape=True)

    async def _target_attr_leg(self) -> None:
        """Drawn AxPROT (both NS values), AxUSER, AxCACHE, AxQOS, AxREGION, AxID and
        WUSER on every local-crossbar target and crypto leg the SI reaches.

        The SEP External accesses run first, so the local crossbar's ext initiator
        sees AWADDR[29] set and then clear (CTRL-ROW-EXT-ADDR29)."""
        await self._attr_entries(True)
        task, aw = self.watch_xbar_ext_in(write=True)
        try:
            await self._tgt_ext_leg()
            await self._tgt_cell_leg()
            await self._tgt_reg_leg()
        finally:
            task.kill()
            await self._attr_entries(False)
        bit29 = [(a >> 29) & 1 for a in aw]
        first = bit29.index(1) if 1 in bit29 else None
        self._ctrl(
            "ROW-EXT-ADDR29",
            first is not None and 0 in bit29[first + 1 :],
            f"xbar_ext_in_aw={len(aw)} first_bit29_set={first} "
            f"later_bit29_clear={0 in bit29[first + 1 :] if first is not None else False}",
        )
        want = {
            "tgt_write": ATTR_ROUNDS * len(TGT_WRITE_REGS),
            "tgt_read": ATTR_ROUNDS * len(TGT_WRITE_REGS),
            "tgt_cell": 2 * 2 * ATTR_ROUNDS + len(POOL_WRITE_SHAPES) + ATTR_ROUNDS,
            "tgt_ext": 2 * ATTR_ROUNDS,
            "tgt_shim": 2 * ATTR_ROUNDS,
        }
        got = {k: self.page_counts[k] for k in want}
        self._ctrl("ROW-TGT-RAND", got == want, f"counts={got} expect={want}")

    # ---------------------------------------------------------- target legs
    def _tgt_vectors(self) -> list[dict[str, int]]:
        """Attribute sets P, ~P and P, so each bit of each field moves both ways.

        AxLOCK is 0; the exclusive accesses are graded by their own legs."""
        r = self.tgt_rng
        top = cocotb.top
        width = {
            "prot": 3,
            "user": len(top.m_axi_aruser),
            "qos": 4,
            "region": 4,
            "wuser": len(top.m_axi_wuser),
        }
        p = {k: r.getrandbits(w) for k, w in width.items()}
        n = {k: v ^ ((1 << width[k]) - 1) for k, v in p.items()}
        p["cache"] = r.choice(TGT_CACHE)
        n["cache"] = p["cache"] ^ 0xF
        p["lock"] = n["lock"] = 0
        return [p, n, dict(p)]

    def _tgt_lens(self) -> tuple[int, int]:
        """An AxLEN and its complement, both non-zero."""
        n = self.tgt_rng.randrange(1, 255)
        return n, n ^ 0xFF

    async def _si_v(
        self,
        op: SepAxiOp,
        addr: int,
        v: dict[str, int],
        *,
        size: int = 2,
        wdata: int = 0,
        axlen: int = 0,
        burst: int | None = None,
    ) -> SepAxiAccessSeq:
        """One SI access with the attributes of ``v``; ``axlen`` + 1 beats of ``size``."""
        attrs = {k: v[k] for k in ("cache", "qos", "region", "lock")}
        if op is SepAxiOp.WRITE:
            attrs["wuser"] = v["wuser"]
        return await self._si(
            op,
            addr,
            size=size,
            wdata=wdata,
            length=(axlen + 1) << size,
            burst=burst,
            prot=v["prot"],
            user=v["user"],
            attrs=attrs,
            rng=self.tgt_rng,
        )

    async def _tgt_entries(self, enabled: bool) -> None:
        """Enable (or disable) the two inbound entries of the target legs."""
        if not enabled:
            for idx in (TGT_SECURE_ENTRY, TGT_EXT_ENTRY):
                await self.tgt_bank.set_enabled(idx, False)
            return
        self.tgt_bank = SepFilterBank(self, "in")
        for idx, start, ns in (
            (TGT_SECURE_ENTRY, _SEP_LOCAL[0], False),
            (TGT_EXT_ENTRY, EXT_BASE, True),
        ):
            await self.tgt_bank.program(
                idx,
                FilterEntry(
                    start=start,
                    end=EXT_END,
                    enabled=True,
                    read_allowed=True,
                    write_allowed=True,
                    allow_ns=ns,
                    allow_burst=True,
                ),
            )

    async def _tgt_reg(self, key: str, reg: rr.Reg, vecs: list[dict[str, int]]) -> None:
        """CHK-ROW-TGT-W and CHK-ROW: a write and a read of ``reg`` with each vector.

        Each write stores the complement of the word, so every RW field changes;
        the LSU read after it must show the RDL write result. The read is graded
        by CHK-ROW as at the default-attribute read, always at a non-zero value:
        a vector that leaves the word 0 is followed by an LSU write of the field
        mask before the read."""
        a = reg.addr
        _r, first = await self._lsu(SepAxiOp.READ, a, lsu_shape=True)
        first &= 0xFFFF_FFFF
        self.regval[a] = first
        expects: list[int] = []
        for i, v in enumerate(vecs):
            cur = self.regval[a]
            wd = (~cur) & 0xFFFF_FFFF
            exp, mask = rr.write_readback(a, cur, wd)
            drawn = {k: v[k] for k in AX_ATTRS}
            s, seen = await self._si_attrs(
                SepAxiOp.WRITE, a, drawn, wdata=wd, wuser=v["wuser"], rng=self.tgt_rng
            )
            want = {**drawn, "addr": a, "size": 2, "wuser": v["wuser"]}
            ctrl = self._attr_ctrl(key, "W", want, seen)
            _r, got = await self._lsu(SepAxiOp.READ, a, lsu_shape=True)
            self.regval[a] = exp
            line = (
                f"row={key} reg={reg.name} vec={i} addr=0x{a:08x} attrs=[{_attr_txt(v)}] "
                f"bresp={_RN.get(s.resp_code)} wdata=0x{wd:08x} before=0x{cur & mask:08x} "
                f"lsu_after=0x{got & mask:08x} expect=OKAY/0x{exp & mask:08x} "
                f"field_mask=0x{mask:08x}"
            )
            if (
                ctrl
                and s.resp_code == OKAY
                and (got & mask) == (exp & mask)
                and (exp & mask) != (cur & mask)
            ):
                self.logger.info("CHK-ROW-TGT-W PASS: %s", line)
            else:
                self._fail("CHK-ROW-TGT-W", line)
            if (exp & mask) == 0:
                _got, exp, mask = await self._lsu_write_reg(
                    a, mask, f"{key} {reg.name} non-zero", lsu_shape=True
                )
            await self._attr_read(key, reg, drawn, rng=self.tgt_rng, lsu_shape=True, kind="target")
            expects.append(exp & mask)
        self._tgt_nonzero(key, reg, expects)
        await self._lsu_write_reg(a, first, f"{key} {reg.name} restore", lsu_shape=True)

    async def _tgt_bursts(
        self, key: str, start: int, vecs: list[dict[str, int]], *, write: bool = True
    ) -> None:
        """INFO-ROW-TGT-BURST: INCR, WRAP and FIXED SI bursts from ``start``, the
        writes carrying zeros. No text states the response of a burst to a register
        region (hw/sys/sep/doc/memory_map.adoc:99-103); CHK-SI-ID-ECHO grades the
        BID and RID of each one."""
        n, ncomp = self._tgt_lens()
        shapes = ((AXI_INCR, n), (AXI_INCR, ncomp), (AXI_WRAP, 15), (AXI_FIXED, 3))
        for j, (burst, axlen) in enumerate(shapes):
            v = vecs[j % 2]
            for op in (SepAxiOp.READ, SepAxiOp.WRITE) if write else (SepAxiOp.READ,):
                s = await self._si_v(op, start, v, axlen=axlen, burst=burst)
                self.logger.info(
                    "INFO-ROW-TGT-BURST LOG: row=%s dir=%s addr=0x%08x burst=%d len=%d "
                    "attrs=[%s] resp=%s graded=0",
                    key,
                    "R" if op is SepAxiOp.READ else "W",
                    start,
                    burst,
                    axlen,
                    _attr_txt(v),
                    _RN.get(s.resp_code),
                )

    async def _tgt_crypto_bursts(self, key: str, vecs: list[dict[str, int]]) -> None:
        """CHK-ROW-TGT-CRYPTO-BURST: WRAP and FIXED SI bursts with each vector to a
        crypto register answer DECERR on B or on every R beat and land no beat
        (hw/sys/sep/doc/crypto.adoc:178-181)."""
        mon = self.env.ext_axi_monitor
        reg = self.tgt_rng.choice(rr.burst_start_regs(key))
        start = reg.addr
        for (burst, axlen), v in zip(((AXI_WRAP, 15), (AXI_FIXED, 3), (AXI_WRAP, 1)), vecs):
            for op in (SepAxiOp.WRITE, SepAxiOp.READ):
                d = "R" if op is SepAxiOp.READ else "W"
                snap = await self._snapshot(key, lsu_shape=True)
                wd = ((~snap[start][0]) & 0xFFFF_FFFF) * sum(
                    1 << (32 * i) for i in range(axlen + 1)
                )
                ch = "ar" if op is SepAxiOp.READ else "aw"
                hs = cocotb.start_soon(capture_addr_handshake(ch, prefix="m_axi"))
                if op is SepAxiOp.READ:
                    mon.start_beat_capture()
                s = await self._si_v(op, start, v, wdata=wd, axlen=axlen, burst=burst)
                beats = mon.take_beat_capture() if op is SepAxiOp.READ else []
                ax = take_handshake(hs)
                after = await self._snapshot(key, lsu_shape=True)
                changed = [
                    f"0x{a:08x}" for a, (x, m) in snap.items() if (after[a][0] & m) != (x & m)
                ]
                if op is SepAxiOp.WRITE:
                    resp_ok = s.resp_code == DECERR
                else:
                    resp_ok = len(beats) == axlen + 1 and all(b == DECERR for b in beats)
                shape = None if ax is None else (ax["addr"], ax["len"], ax["burst"])
                shape_ok = shape == (start, axlen, burst)
                line = (
                    f"row={key} reg={reg.name} dir={d} addr=0x{start:08x} burst={burst} "
                    f"len={axlen} attrs=[{_attr_txt(v)}] resp={_RN.get(s.resp_code)} "
                    f"beats={','.join(_RN.get(b, 'X') for b in beats) or 'na'} "
                    f"regs_compared={len(snap)} changed={changed[:4]} ax={ax}"
                )
                if resp_ok and shape_ok and not changed:
                    self.logger.info("CHK-ROW-TGT-CRYPTO-BURST PASS: %s", line)
                else:
                    self._fail("CHK-ROW-TGT-CRYPTO-BURST", line)

    async def _tgt_pool(self, vecs: list[dict[str, int]]) -> None:
        """CHK-ROW-TGT-POOL: with each vector, SI writes to a register word, to an
        unmapped word and of one byte answer SLVERR, and an SI read of an unmapped
        word answers SLVERR with zero data (hw/sys/sep/doc/entropy_pool.adoc:38-39,
        46-48). Each vector follows a positive probe: one 64-bit SI read of STATUS
        answers OKAY."""
        r = self.tgt_rng
        row = rr.map_row(POOL_BASE)
        lo = POOL_BASE + POOL_EXTENT
        for i, v in enumerate(vecs):
            um = lo + 8 * r.randrange(0, (row.end + 1 - 8 - lo) // 8 + 1)
            cells = (
                (SepAxiOp.WRITE, r.choice(POOL_REGS) + 4 * (i % 2), 2),
                (SepAxiOp.WRITE, um + 4 * (i % 2), 2),
                (SepAxiOp.WRITE, um + r.randrange(0, 8), 0),
                (SepAxiOp.READ, um + 4 * (i % 2), 2),
            )
            probe = await self._si(SepAxiOp.READ, POOL_STATUS, size=3, rng=r)
            for op, a, size in cells:
                d = "R" if op is SepAxiOp.READ else "W"
                s = await self._si_v(op, a, v, size=size, wdata=r.getrandbits(8 << size))
                got = s.rdata & ((1 << (8 << size)) - 1)
                ok = (
                    probe.resp_code == OKAY
                    and s.resp_code == SLVERR
                    and (op is SepAxiOp.WRITE or got == POOL_UNMAPPED_RDATA)
                )
                line = (
                    f"init=SI vec={i} dir={d} size={size} addr=0x{a:08x} "
                    f"off=0x{a - POOL_BASE:x} attrs=[{_attr_txt(v)}] resp={_RN.get(s.resp_code)} "
                    f"rdata={'na' if d == 'W' else f'0x{got:x}'} "
                    f"expect=SLVERR{'' if d == 'W' else '/0x0'} "
                    f"probe_status_resp={_RN.get(probe.resp_code)}"
                )
                if ok:
                    self.logger.info("CHK-ROW-TGT-POOL PASS: %s", line)
                else:
                    self._fail("CHK-ROW-TGT-POOL", line)

    async def _tgt_trng(self, vecs: list[dict[str, int]]) -> None:
        """CHK-ROW-TGT-TRNG: with no TRNG fitted the TRNG window answers DECERR to
        single-beat reads and writes (hw/sys/sep/doc/memory_map.adoc:87-93): an SI
        read, a 32-bit write and a 1-byte write with each vector. Control
        CTRL-ROW-TGT-TRNG: the bench TRNG responder is off, and each access shows
        one PR-TRNG address handshake; its AxPROT is logged."""
        r = self.tgt_rng
        on = self.rd(cocotb.top.ext_trng_axil_rsp_on_o)
        off = self._ctrl("ROW-TGT-TRNG", on == 0, f"ext_trng_axil_rsp_on_o={on} expect=0")
        taps = start_taps("PR-TRNG")
        tap = taps["PR-TRNG"]
        try:
            for i, v in enumerate(vecs):
                word = TRNG_BASE + 4 * r.randrange(0, TRNG_SIZE // 4)
                cells = (
                    (SepAxiOp.WRITE, word, 2),
                    (SepAxiOp.READ, word, 2),
                    (SepAxiOp.WRITE, word + r.randrange(0, 4), 0),
                )
                for op, a, size in cells:
                    d = "R" if op is SepAxiOp.READ else "W"
                    m = tap.mark()
                    s = await self._si_v(op, a, v, size=size, wdata=r.getrandbits(8 << size))
                    hs = tap.since(m, "ar" if d == "R" else "aw")
                    seen = [b.prot for b in hs]
                    reach = self._ctrl(
                        "ROW-TGT-TRNG",
                        len(hs) == 1,
                        f"addr=0x{a:08x} dir={d} port_beats={len(hs)} expect=1 "
                        f"port_prot={seen} issued_prot={v['prot']}",
                    )
                    line = (
                        f"init=SI vec={i} dir={d} size={size} addr=0x{a:08x} "
                        f"attrs=[{_attr_txt(v)}] resp={_RN.get(s.resp_code)} "
                        f"rdata=0x{s.rdata & 0xFFFF_FFFF:08x} expect=DECERR"
                    )
                    if off and reach and s.resp_code == DECERR:
                        self.logger.info("CHK-ROW-TGT-TRNG PASS: %s", line)
                    else:
                        self._fail("CHK-ROW-TGT-TRNG", line)
        finally:
            await stop_taps(taps)

    async def _tgt_ext(self, vecs: list[dict[str, int]]) -> None:
        """CHK-ROW-TGT-EXT: SI single beats and INCR, WRAP and FIXED bursts with
        each vector to the extension port window. The request leaves on PR-EXT
        once with the issued address, AxLEN, AxSIZE and AxBURST: the inbound
        crossbar forwards it with its address truncated and its ID reduced, and
        the local crossbar sends it out on the extension port
        (hw/sys/sep/doc/fabric.adoc:151-154, 172-175). AxCACHE is the issued value
        (hw/sys/sep/doc/cpu.adoc:127-128). CHK-ROW-TGT-EXT-ATTR: AxUSER and AxPROT
        are the issued values (hw/sys/sep/doc/fabric.adoc:149-154, 331, 349-353). The
        initiator receives the response codes the port returns, beat for beat (the
        SEP External row is adopter-defined, hw/sys/sep/doc/memory_map.adoc). The
        bench responder answers each request with a seeded code: each burst
        shape answers SLVERR in one direction and OKAY in the other, and each
        single beat draws OKAY or SLVERR, so a fabric that does not pass the
        port code through fails."""
        try:
            on = int(cocotb.top.ext_port_rsp_on_o.value)
        except ValueError:
            on = None
        if on != 1:
            raise AssertionError(
                f"CTRL-MISSING EXT-RSP: ext_port_rsp_on_o={on}; "
                "the entry needs +sep_ext_port_responder"
            )
        r = self.tgt_rng
        mon = self.env.ext_axi_monitor
        n, ncomp = self._tgt_lens()
        shapes = (
            (AXI_INCR, 0),
            (AXI_INCR, n),
            (AXI_INCR, ncomp),
            (AXI_WRAP, 15),
            (AXI_FIXED, 3),
            (AXI_INCR, 0),
        )
        taps = start_taps("PR-EXT", "PR-EXT-RSP")
        req, rsp = taps["PR-EXT"], taps["PR-EXT-RSP"]
        try:
            for j, (burst, axlen) in enumerate(shapes):
                v = vecs[j % 2]
                if axlen > 0:
                    w_code = (RESP_OKAY, RESP_SLVERR)[r.randrange(2)]
                    codes = {
                        SepAxiOp.WRITE: w_code,
                        SepAxiOp.READ: RESP_SLVERR if w_code == RESP_OKAY else RESP_OKAY,
                    }
                else:
                    codes = {
                        op: (RESP_OKAY, RESP_SLVERR)[r.randrange(2)]
                        for op in (SepAxiOp.WRITE, SepAxiOp.READ)
                    }
                for op in (SepAxiOp.WRITE, SepAxiOp.READ):
                    rd = op is SepAxiOp.READ
                    code = codes[op]
                    m_req, m_rsp = req.mark(), rsp.mark()
                    if rd:
                        mon.start_beat_capture()
                    feed = cocotb.start_soon(_feed_ext_reply("ar" if rd else "aw", [code]))
                    try:
                        s = await self._si_v(
                            op,
                            EXT_PORT_ADDR,
                            v,
                            wdata=r.getrandbits(32 * (axlen + 1)),
                            axlen=axlen,
                            burst=burst,
                        )
                    finally:
                        feed.kill()
                        reply = "rresp" if rd else "bresp"
                        getattr(cocotb.top, f"ext_port_rsp_{reply}_i").value = RESP_OKAY
                    beats = mon.take_beat_capture() if rd else [s.resp_code]
                    ax = req.since(m_req, "ar" if rd else "aw")
                    port = [b.resp for b in rsp.since(m_rsp, "r" if rd else "b")]
                    want = {
                        "addr": EXT_PORT_ADDR,
                        "cache": v["cache"],
                        "len": axlen,
                        "size": 2,
                        "burst": burst,
                    }
                    fwd = len(ax) == 1 and all(ax[0].fields.get(k) == w for k, w in want.items())
                    port_user = [_hex(b.fields.get("user")) for b in ax]
                    port_prot = [_hex(b.fields.get("prot")) for b in ax]
                    attr_line = (
                        f"dir={'R' if rd else 'W'} burst={burst} len={axlen} "
                        f"issued_user=0x{v['user']:x} port_user={port_user} "
                        f"issued_prot=0x{v['prot']:x} port_prot={port_prot}"
                    )
                    attr_ok = len(ax) == 1 and all(
                        ax[0].fields.get(k) == v[k] for k in ("user", "prot")
                    )
                    if attr_ok:
                        self.logger.info("CHK-ROW-TGT-EXT-ATTR PASS: %s", attr_line)
                    else:
                        self._fail("CHK-ROW-TGT-EXT-ATTR", attr_line)
                    n_rsp = axlen + 1 if rd else 1
                    ok = fwd and port == [code] * n_rsp and list(beats) == port
                    line = (
                        f"init=SI dir={'R' if rd else 'W'} burst={burst} len={axlen} "
                        f"attrs=[{_attr_txt(v)}] port_req={[b.fmt() for b in ax]} "
                        f"fed={_RN.get(code, 'X')} "
                        f"resp={','.join(_RN.get(b, 'X') for b in beats)} "
                        f"port_resp={','.join(_RN.get(b, 'X') for b in port)}"
                    )
                    if ok:
                        self.logger.info("CHK-ROW-TGT-EXT PASS: %s", line)
                    else:
                        self._fail("CHK-ROW-TGT-EXT", line)
        finally:
            await stop_taps(taps)

    async def _lsu_id_leg(self) -> None:
        """CHK-ROW-LSU-ID: LSU reads and writes with the LSU tags 1, 2, 3 and 0 to
        the entropy pool and to the extension port window answer with BID or RID
        equal to the AxID (Arm IHI 0022: a response carries the ID of its request;
        hw/sys/sep/doc/fabric.adoc:22-23). Each access has the LSU request shape
        (``lsu_attrs``): the 64-bit read carries AxCACHE 0b1111, the 32-bit
        accesses AxCACHE 0. The pool ``STATUS`` reads answer OKAY and the pool writes
        SLVERR (hw/sys/sep/doc/entropy_pool.adoc:38-42); the bench responder gives the
        extension port codes, which are logged."""
        pool_code = {SepAxiOp.READ: OKAY, SepAxiOp.WRITE: SLVERR}
        cells = (
            ("pool", SepAxiOp.READ, POOL_STATUS, 3),
            ("pool", SepAxiOp.WRITE, POOL_BASE + POOL_EXTENT, 2),
            ("ext", SepAxiOp.READ, EXT_PORT_ADDR, 2),
            ("ext", SepAxiOp.WRITE, EXT_PORT_ADDR, 2),
        )
        for row, op, a, size in cells:
            for k in TGT_LSU_IDS:
                resp, _ = await self._lsu(op, a, size=size, expect="any", axi_id=k, lsu_shape=True)
                line = (
                    f"row={row} dir={'R' if op is SepAxiOp.READ else 'W'} size={size} "
                    f"addr=0x{a:08x} axid={k} resp_id={self.lsu_resp_id} resp={_RN.get(resp)} "
                    f"expect_resp={_RN[pool_code[op]] if row == 'pool' else 'na'}"
                )
                if self.lsu_resp_id == k and (row != "pool" or resp == pool_code[op]):
                    self.logger.info("CHK-ROW-LSU-ID PASS: %s", line)
                else:
                    self._fail("CHK-ROW-LSU-ID", line)

    async def _sram_wrap_leg(self) -> None:
        """CHK-ROW-SRAM-WRAP: four SI WRAP bursts of four 8-byte beats, issued
        together with distinct AxIDs to four SRAM windows, are refused: each write
        answers BRESP=SLVERR and leaves SRAM unchanged, and every read beat answers
        RRESP=SLVERR (hw/sys/sep/doc/fabric.adoc:62-65). The writes run first. The
        bursts bypass the sequencer; CTRL-ROW-SRAM-WRAP shows on the SI pins that
        they are outstanding together, and CHK-SI-ID-ECHO grades their response
        IDs there."""
        axi = self.env.ext_axi_agent.driver.axi
        mon = self.env.ext_axi_monitor
        r = self.tgt_rng
        nwin = SRAM_SIZE // SRAM_WRAP_SPAN
        first = r.randrange(nwin // 2, nwin - SRAM_WRAP_BURSTS)
        wins = [SRAM_BASE + (first + k) * SRAM_WRAP_SPAN for k in range(SRAM_WRAP_BURSTS)]
        free = list(range(1, 64))
        ids = [free.pop(r.randrange(0, len(free))) for _ in wins]
        words = [w + 8 * j for w in wins for j in range(SRAM_WRAP_SPAN // 8)]
        before = {}
        for a in words:
            _r, before[a] = await self._lsu(SepAxiOp.READ, a, size=3, lsu_shape=True)
        common = {
            "size": 3,
            "burst": AXI_WRAP,
            "prot": SI_PROT,
            "check_response": False,
            "timeout_ns": self.cfg.axi_timeout_ns,
        }
        for op in (SepAxiOp.WRITE, SepAxiOp.READ):
            rd = op is SepAxiOp.READ
            beats: list[int] = []
            if rd:
                mon.open_error_rdata_window()
                mon.start_beat_capture()

            def burst(k: int):
                start = wins[k] + SRAM_WRAP_SPAN // 2
                if rd:
                    return axi.read_bytes_result(start, SRAM_WRAP_SPAN, id=ids[k], **common)
                payload = b"".join(
                    ((~before[wins[k] + 8 * j]) & ((1 << 64) - 1)).to_bytes(8, "little")
                    for j in range(SRAM_WRAP_SPAN // 8)
                )
                return axi.write_bytes_result(start, payload, id=ids[k], **common)

            try:
                res, obs = await self._pipe_batch(AxiTimingProfile(), burst, ids, "sram_wrap", op)
            finally:
                if rd:
                    beats = list(mon.take_beat_capture())
                    mon.close_error_rdata_window()
            depth = obs["rd_max" if rd else "wr_max"]
            ctrl = self._ctrl(
                "ROW-SRAM-WRAP",
                depth >= SRAM_WRAP_MIN_OUTSTANDING,
                f"dir={'R' if rd else 'W'} {'reads' if rd else 'writes'}_outstanding={depth} "
                f"issued={len(ids)} min={SRAM_WRAP_MIN_OUTSTANDING}",
            )
            changed = []
            if not rd:
                for a in words:
                    _r, after = await self._lsu(SepAxiOp.READ, a, size=3, lsu_shape=True)
                    if after != before[a]:
                        changed.append(f"0x{a:08x}")
            nbeats = SRAM_WRAP_BURSTS * SRAM_WRAP_SPAN // 8
            ok = all(x.resp == SLVERR for x in res) and not changed
            if rd:
                ok = ok and len(beats) == nbeats and all(b == SLVERR for b in beats)
            line = (
                f"init=SI dir={'R' if rd else 'W'} windows={[f'0x{w:08x}' for w in wins]} "
                f"axid={ids} observed_id(info)={[x.observed_id for x in res]} "
                f"resp={[_RN.get(x.resp) for x in res]} "
                f"beats={len(beats) if rd else 'na'} words_compared={len(words)} "
                f"changed={changed[:4]} outstanding={depth} expect=SLVERR"
            )
            if ok and ctrl:
                self.logger.info("CHK-ROW-SRAM-WRAP PASS: %s", line)
            elif not ok:
                self._fail("CHK-ROW-SRAM-WRAP", line)

    async def _wdt_pipe_leg(self) -> None:
        """CHK-ROW-WDT-PIPE and CHK-ROW-WDT-EXCL: watchdog accesses issued together
        under response backpressure, and an exclusive read."""
        master = self.env.ext_axi_agent.driver.axi
        drv = getattr(master, "driver", None)
        if drv is None or not hasattr(drv, "set_timing"):
            raise RuntimeError("no VIP master with set_timing() behind the m_axi agent")
        await self._lsu(SepAxiOp.WRITE, WDT_INTR_TEST, wdata=WDT_BARK, lsu_shape=True)
        # INTR_TEST sets wdog_timer_bark; wkup_timer_expired keeps its RDL reset 0,
        # because WKUP_CTRL.enable stays at its reset 0 (aon_timer.rdl:20-32, 102-129).
        state = rr.word_reset(WDT_INTR_STATE) | WDT_BARK
        # Each held write puts a distinct seeded value into a whole-word sw = rw
        # threshold, different from the word it overwrites and from the
        # INTR_STATE golden, so a dropped, duplicated or misrouted write and a
        # swapped read response each fail.
        wr_before = []
        for a in WDT_PIPE_WR_REGS:
            _r, v = await self._lsu(SepAxiOp.READ, a, lsu_shape=True)
            wr_before.append(v)
        rng = SepSeededRng(self.random_seed() ^ _WDT_THOLD_SALT)
        wr_vals: list[int] = []
        for v_before in wr_before:
            v = state
            while v in (state, v_before, *wr_vals):
                v = rng.getrandbits(32)
            wr_vals.append(v)
        thold = wr_vals[WDT_PIPE_WR_REGS.index(WDT_THOLD_LO)]
        _r, before = await self._lsu(SepAxiOp.READ, WDT_INTR_STATE, lsu_shape=True)
        aid = self.tgt_rng.randrange(1, 64)
        common = {
            "size": 2,
            "id": aid,
            "prot": SI_PROT,
            "check_response": False,
            "timeout_ns": self.cfg.axi_timeout_ns,
        }
        rd_addrs = [(WDT_INTR_STATE, WDT_THOLD_LO)[k % 2] for k in range(WDT_PIPE_DEPTH)]
        want_rd = [(state, thold)[k % 2] for k in range(WDT_PIPE_DEPTH)]
        batches = {}
        for name, profile in (
            ("W", AxiTimingProfile(b_ready_delay=WDT_PIPE_HOLD + READY_HOLD_MARGIN)),
            ("R", AxiTimingProfile(r_ready_delay=WDT_PIPE_HOLD + READY_HOLD_MARGIN)),
        ):
            obs = _si_obs()
            watch = cocotb.start_soon(_watch_si_depth(obs))
            id_log, id_watch = self._batch_start()
            drv.set_timing(profile)
            try:
                if name == "W":
                    coros = [
                        master.write_bytes_result(a, v.to_bytes(4, "little"), **common)
                        for a, v in zip(WDT_PIPE_WR_REGS, wr_vals, strict=True)
                    ]
                else:
                    coros = [master.read_bytes_result(a, 4, **common) for a in rd_addrs]
                tasks = [cocotb.start_soon(c) for c in coros]
                res = [await t for t in tasks]
            finally:
                drv.set_timing(AxiTimingProfile())
                watch.kill()
            op = SepAxiOp.WRITE if name == "W" else SepAxiOp.READ
            await self._batch_ids("wdt_pipe", op, [aid] * WDT_PIPE_DEPTH, id_log, id_watch)
            batches[name] = (res, obs)
            if name == "W":
                wr_after = []
                for a, v in zip(WDT_PIPE_WR_REGS, wr_vals, strict=True):
                    _r, got = await self._lsu(SepAxiOp.READ, a, lsu_shape=True)
                    wr_after.append(got)
                    self.regval[a] = v
        _r, after = await self._lsu(SepAxiOp.READ, WDT_INTR_STATE, lsu_shape=True)
        await self._lsu(SepAxiOp.WRITE, WDT_INTR_STATE, wdata=WDT_BARK, lsu_shape=True)
        _r, cleared = await self._lsu(SepAxiOp.READ, WDT_INTR_STATE, lsu_shape=True)
        wres, wobs = batches["W"]
        rres, robs = batches["R"]
        got_rd = [int.from_bytes(x.data_bytes, "little") if x.data_bytes else x.data for x in rres]
        ctrl = self._ctrl(
            "ROW-WDT-PIPE",
            wobs["wr_max"] == WDT_PIPE_DEPTH
            and robs["rd_max"] == WDT_PIPE_DEPTH
            and wobs["b_low"] >= WDT_PIPE_HOLD
            and robs["r_low"] >= WDT_PIPE_HOLD
            and wobs["b_wait"] > 0
            and robs["r_wait"] > 0,
            f"writes_outstanding={wobs['wr_max']} reads_outstanding={robs['rd_max']} "
            f"b_wait={wobs['b_wait']} r_wait={robs['r_wait']} "
            f"b_low={wobs['b_low']} r_low={robs['r_low']} "
            f"expect_outstanding={WDT_PIPE_DEPTH} hold={WDT_PIPE_HOLD}",
        )
        ok = (
            before == state
            and all(x.resp == OKAY for x in wres)
            and wr_after == wr_vals
            and after == state
            and not cleared & WDT_BARK
            and all(x.resp == OKAY for x in rres)
            and got_rd == want_rd
        )
        line = (
            f"axid={aid} write_resp={[_RN.get(x.resp) for x in wres]} "
            f"write_addrs={[hex(a) for a in WDT_PIPE_WR_REGS]} "
            f"write_before={[hex(v) for v in wr_before]} "
            f"write_readback={[hex(v) for v in wr_after]} write_expect={[hex(v) for v in wr_vals]} "
            f"intr_state_before=0x{before:08x} intr_state_after=0x{after:08x} "
            f"intr_state_expect=0x{state:08x} bark_mask=0x{WDT_BARK:08x} "
            f"intr_state_w1c=0x{cleared:08x} "
            f"read_addrs={[hex(a) for a in rd_addrs]} read_resp={[_RN.get(x.resp) for x in rres]} "
            f"rdata={[hex(v) for v in got_rd]} expect={[hex(v) for v in want_rd]}"
        )
        if ok and ctrl:
            self.logger.info("CHK-ROW-WDT-PIPE PASS: %s", line)
        else:
            self._fail("CHK-ROW-WDT-PIPE", line)
        drawn = self._draw_attrs(lock=1)
        s, seen = await self._si_attrs(SepAxiOp.READ, WDT_THOLD_LO, drawn)
        self._attr_ctrl("wdt_excl", "R", {**drawn, "addr": WDT_THOLD_LO, "size": 2}, seen)
        got = s.rdata & 0xFFFF_FFFF
        line = (
            f"addr=0x{WDT_THOLD_LO:08x} attrs=[{_attr_txt(drawn)}] "
            f"resp={_RN.get(s.resp_code, s.resp_code)} rdata=0x{got:08x} "
            f"expect=OKAY/0x{thold:08x}"
        )
        if s.resp_code == RESP_OKAY and got == thold:
            self.logger.info("CHK-ROW-WDT-EXCL PASS: %s", line)
        else:
            self._fail("CHK-ROW-WDT-EXCL", line)

    async def _pipe_batch(
        self, profile: AxiTimingProfile, coro_of, ids: list[int], tag: str, op: SepAxiOp
    ) -> tuple[list, dict[str, int]]:
        """``len(ids)`` accesses ``coro_of(k)`` of the m_axi VIP master, access k
        with AxID ``ids[k]``, issued together under ``profile``; grades their
        response IDs (CHK-SI-ID-ECHO) and returns the results and the SI depth and
        wait counts."""
        drv = self.env.ext_axi_agent.driver.axi.driver
        obs = _si_obs()
        watch = cocotb.start_soon(_watch_si_depth(obs))
        id_log, id_watch = self._batch_start()
        drv.set_timing(profile)
        try:
            tasks = [cocotb.start_soon(coro_of(k)) for k in range(len(ids))]
            res = [await t for t in tasks]
        finally:
            drv.set_timing(AxiTimingProfile())
            watch.kill()
        await self._batch_ids(tag, op, ids, id_log, id_watch)
        return res, obs

    async def _hold_batches(self, key: str, addr: int, wdata: list[int], rng: SepSeededRng):
        """WDT_PIPE_DEPTH writes of ``wdata[k]`` under a BREADY hold, then as many
        reads under an RREADY hold, one AxID; CTRL-ROW-<key>-HOLD on the SI pins."""
        master = self.env.ext_axi_agent.driver.axi
        common = {
            "size": 2,
            "id": rng.randrange(1, 64),
            "prot": SI_PROT,
            "check_response": False,
            "timeout_ns": self.cfg.axi_timeout_ns,
        }
        ids = [common["id"]] * WDT_PIPE_DEPTH
        wres, wobs = await self._pipe_batch(
            AxiTimingProfile(b_ready_delay=WDT_PIPE_HOLD + READY_HOLD_MARGIN),
            lambda k: master.write_bytes_result(addr, wdata[k].to_bytes(4, "little"), **common),
            ids,
            f"{key}_hold",
            SepAxiOp.WRITE,
        )
        rres, robs = await self._pipe_batch(
            AxiTimingProfile(r_ready_delay=WDT_PIPE_HOLD + READY_HOLD_MARGIN),
            lambda _k: master.read_bytes_result(addr, 4, **common),
            ids,
            f"{key}_hold",
            SepAxiOp.READ,
        )
        line = (
            f"target={key} addr=0x{addr:08x} axid={common['id']} "
            f"writes_outstanding={wobs['wr_max']} reads_outstanding={robs['rd_max']} "
            f"b_wait={wobs['b_wait']} r_wait={robs['r_wait']} "
            f"b_low={wobs['b_low']} r_low={robs['r_low']} hold={WDT_PIPE_HOLD}"
        )
        self.logger.info("INFO-ROW-HOLD LOG: %s", line)
        ctrl = self._ctrl(
            f"ROW-{key.upper()}-HOLD",
            wobs["wr_max"] == WDT_PIPE_DEPTH
            and robs["rd_max"] == WDT_PIPE_DEPTH
            and wobs["b_low"] >= WDT_PIPE_HOLD
            and robs["r_low"] >= WDT_PIPE_HOLD
            and wobs["b_wait"] > 0
            and robs["r_wait"] > 0,
            f"{line} expect_outstanding={WDT_PIPE_DEPTH}",
        )
        rdata = [int.from_bytes(x.data_bytes, "little") if x.data_bytes else x.data for x in rres]
        return wres, rres, rdata, ctrl

    async def _excl_ext(self, rng: SepSeededRng) -> None:
        """CTRL-ROW-EXT-LOCK and INFO-ROW-EXT-LOCK-RESP: exclusive and normal reads and
        writes to the extension port."""
        taps = start_taps("PR-EXT", "PR-EXT-RSP")
        req, rsp = taps["PR-EXT"], taps["PR-EXT-RSP"]
        aid = rng.randrange(1, 64)
        codes = []
        try:
            for op, lock in (
                (SepAxiOp.READ, 1),
                (SepAxiOp.WRITE, 1),
                (SepAxiOp.READ, 0),
                (SepAxiOp.WRITE, 0),
            ):
                rd = op is SepAxiOp.READ
                d = "R" if rd else "W"
                drawn = {**_PLAIN_ATTRS, "lock": lock}
                m_req, m_rsp = req.mark(), rsp.mark()
                s, seen = await self._si_attrs(
                    op, EXT_PORT_ADDR, drawn, wdata=rng.getrandbits(32), axi_id=aid, rng=rng
                )
                ax = req.since(m_req, "ar" if rd else "aw")
                port = [b.resp for b in rsp.since(m_rsp, "r" if rd else "b")]
                want = {"addr": EXT_PORT_ADDR, "id": aid, "lock": lock}
                self._ctrl(
                    "ROW-EXT-LOCK",
                    seen is not None
                    and all(seen.get(k) == v for k, v in want.items())
                    and len(ax) == 1
                    and ax[0].addr == EXT_PORT_ADDR,
                    f"dir={d} lock={lock} si=[{_attr_txt(seen)}] want=[{_attr_txt(want)}] "
                    f"port_req={[b.fmt() for b in ax]} expect=one at 0x{EXT_PORT_ADDR:08x}",
                )
                codes.append(
                    f"{d}/lock{lock}:resp={_RN.get(s.resp_code, s.resp_code)},"
                    f"port={','.join(_RN.get(b, 'X') for b in port)}"
                )
        finally:
            await stop_taps(taps)
        self.logger.info(
            "INFO-ROW-EXT-LOCK-RESP LOG: addr=0x%08x axid=%d %s (adopter-defined)",
            EXT_PORT_ADDR,
            aid,
            " ".join(codes),
        )

    async def _shim_wrap(self, rng: SepSeededRng) -> None:
        """INFO-ROW-SHIM-WRAP: a 2-beat WRAP write at the shim word, CTRL-ROW-SHIM-WRAP."""
        _r, before = await self._lsu(SepAxiOp.READ, SHIM_WORD, lsu_shape=True)
        before &= 0xFFFF_FFFF
        hs = cocotb.start_soon(_capture_si("aw", ("addr", "len", "size", "burst")))
        s = await self._si(
            SepAxiOp.WRITE,
            SHIM_WORD,
            size=2,
            wdata=(before << 32) | before,
            length=8,
            burst=AXI_WRAP,
            rng=rng,
        )
        seen = take_handshake(hs)
        _r, after = await self._lsu(SepAxiOp.READ, SHIM_WORD, lsu_shape=True)
        self._ctrl(
            "ROW-SHIM-WRAP",
            seen is not None
            and seen["addr"] == SHIM_WORD
            and seen["len"] == 1
            and seen["size"] == 2
            and seen["burst"] == AXI_WRAP,
            f"seen=[{_attr_txt(seen)}] expect=addr 0x{SHIM_WORD:08x} len 1 size 2 burst WRAP",
        )
        self.logger.info(
            "INFO-ROW-SHIM-WRAP LOG: addr=0x%08x beats=2 wdata=0x%08x,0x%08x bresp=%s "
            "lsu_before=0x%08x lsu_after=0x%08x (no specification value)",
            SHIM_WORD,
            before,
            before,
            _RN.get(s.resp_code, s.resp_code),
            before,
            after & 0xFFFF_FFFF,
        )

    async def _hold_shim(self, rng: SepSeededRng) -> None:
        """CHK-ROW-SHIM-HOLD: shim writes and reads under BREADY and RREADY holds."""
        mask = rr.reg_by_word()[SHIM_WORD].word_mask(SHIM_WORD)
        _r, before = await self._lsu(SepAxiOp.READ, SHIM_WORD, lsu_shape=True)
        before &= mask
        values: list[int] = []
        while len(values) < WDT_PIPE_DEPTH:
            v = rng.getrandbits(32) & mask
            if v != before and v not in values:
                values.append(v)
        value = values[-1]
        wres, rres, rdata, ctrl = await self._hold_batches("shim", SHIM_WORD, values, rng)
        _r, lsu = await self._lsu(SepAxiOp.READ, SHIM_WORD, lsu_shape=True)
        s = await self._si(SepAxiOp.WRITE, SHIM_WORD, wdata=before, rng=rng)
        _r, back = await self._lsu(SepAxiOp.READ, SHIM_WORD, lsu_shape=True)
        got = [v & mask for v in rdata]
        ok = (
            all(x.resp == OKAY for x in wres)
            and all(x.resp == OKAY for x in rres)
            and got == [value] * WDT_PIPE_DEPTH
            and lsu & mask == value
            and s.resp_code == OKAY
            and back & mask == before
        )
        line = (
            f"addr=0x{SHIM_WORD:08x} before=0x{before:08x} "
            f"wdata={[hex(v) for v in values]} expect_last=0x{value:08x} "
            f"write_resp={[_RN.get(x.resp) for x in wres]} "
            f"read_resp={[_RN.get(x.resp) for x in rres]} rdata={[hex(v) for v in got]} "
            f"lsu_read=0x{lsu & mask:08x} restore_resp={_RN.get(s.resp_code)} "
            f"lsu_restored=0x{back & mask:08x} mask=0x{mask:08x}"
        )
        if ok and ctrl:
            self.logger.info("CHK-ROW-SHIM-HOLD PASS: %s", line)
        else:
            self._fail("CHK-ROW-SHIM-HOLD", line)

    def _ext_hold_codes(self, rng: SepSeededRng) -> list[int]:
        """WDT_PIPE_DEPTH seeded replies, OKAY or SLVERR, with both codes present."""
        while True:
            codes = [(OKAY, SLVERR)[rng.getrandbits(1)] for _ in range(WDT_PIPE_DEPTH)]
            if len(set(codes)) == 2:
                return codes

    async def _hold_ext(self, rng: SepSeededRng) -> None:
        """CHK-ROW-EXT-HOLD: extension port writes and reads under READY holds.

        The bench responder answers the k-th port write and the k-th port read
        with seeded codes, OKAY or SLVERR, and the initiator receives them in
        issue order: one AxID keeps the responses in order (IHI 0022 A6)."""
        try:
            on = int(cocotb.top.ext_port_rsp_on_o.value)
        except ValueError:
            on = None
        if on != 1:
            raise AssertionError(
                f"CTRL-MISSING EXT-RSP: ext_port_rsp_on_o={on}; "
                "the entry needs +sep_ext_port_responder"
            )
        wdata = [rng.getrandbits(32) for _ in range(WDT_PIPE_DEPTH)]
        b_want = self._ext_hold_codes(rng)
        r_want = self._ext_hold_codes(rng)
        taps = start_taps("PR-EXT", "PR-EXT-RSP")
        req, rsp = taps["PR-EXT"], taps["PR-EXT-RSP"]
        m_req, m_rsp = req.mark(), rsp.mark()
        feeds = [
            cocotb.start_soon(_feed_ext_reply("aw", b_want)),
            cocotb.start_soon(_feed_ext_reply("ar", r_want)),
        ]
        try:
            wres, rres, _rd, ctrl = await self._hold_batches("ext", EXT_PORT_ADDR, wdata, rng)
            await ClockCycles(cocotb.top.clk_i, 2)
            aws = req.since(m_req, "aw")
            ars = req.since(m_req, "ar")
            b_port = [b.resp for b in rsp.since(m_rsp, "b")]
            r_port = [b.resp for b in rsp.since(m_rsp, "r")]
        finally:
            for f in feeds:
                f.kill()
            cocotb.top.ext_port_rsp_bresp_i.value = OKAY
            cocotb.top.ext_port_rsp_rresp_i.value = OKAY
            await stop_taps(taps)
        b_init = [x.resp for x in wres]
        r_init = [x.resp for x in rres]
        ok = (
            len(aws) == WDT_PIPE_DEPTH
            and len(ars) == WDT_PIPE_DEPTH
            and all(b.addr == EXT_PORT_ADDR for b in aws + ars)
            and b_port == b_want
            and b_init == b_want
            and r_port == r_want
            and r_init == r_want
        )
        line = (
            f"addr=0x{EXT_PORT_ADDR:08x} port_aw={len(aws)} port_ar={len(ars)} "
            f"expect={WDT_PIPE_DEPTH} each "
            f"reply_b={[_RN.get(b, 'X') for b in b_want]} "
            f"port_b={[_RN.get(b, 'X') for b in b_port]} "
            f"init_b={[_RN.get(b, 'X') for b in b_init]} "
            f"reply_r={[_RN.get(b, 'X') for b in r_want]} "
            f"port_r={[_RN.get(b, 'X') for b in r_port]} "
            f"init_r={[_RN.get(b, 'X') for b in r_init]}"
        )
        if ok and ctrl:
            self.logger.info("CHK-ROW-EXT-HOLD PASS: %s", line)
        else:
            self._fail("CHK-ROW-EXT-HOLD", line)

    async def _ext_attr_leg(self) -> None:
        """Extension-lock accesses, the shim WRAP write and the READY-hold batches."""
        rng = SepSeededRng(self.random_seed() ^ _EXT_ATTR_SALT)
        await self._excl_ext(rng)
        await self._shim_wrap(rng)
        await self._hold_shim(rng)
        await self._hold_ext(rng)

    async def _excl_efuse(self, rng: SepSeededRng) -> None:
        """CHK-ROW-EFUSE-LOCK and CTRL-ROW-EFUSE-LOCK: an exclusive read and write
        of an eFuse interface controller register."""
        addr = EFUSE_RD_TIMEOUT
        mask = rr.reg_by_word()[addr].word_mask(addr)
        _r, before = await self._lsu(SepAxiOp.READ, addr, lsu_shape=True)
        before &= mask
        staged = rng.getrandbits(32) & mask
        while staged == before:
            staged = rng.getrandbits(32) & mask
        wnew = rng.getrandbits(32) & mask
        while wnew in (before, staged):
            wnew = rng.getrandbits(32) & mask
        aid = rng.randrange(1, 64)
        await self._lsu(SepAxiOp.WRITE, addr, wdata=staged, lsu_shape=True)
        drawn = {**_PLAIN_ATTRS, "lock": 1}
        want = {"addr": addr, "id": aid, "size": 2, "lock": 1}
        r, seen_r = await self._si_attrs(SepAxiOp.READ, addr, drawn, axi_id=aid)
        w, seen_w = await self._si_attrs(SepAxiOp.WRITE, addr, drawn, wdata=wnew, axi_id=aid)
        _r, after = await self._lsu(SepAxiOp.READ, addr, lsu_shape=True)
        for d, seen in (("R", seen_r), ("W", seen_w)):
            self._ctrl(
                "ROW-EFUSE-LOCK",
                seen is not None and all(seen.get(k) == v for k, v in want.items()),
                f"dir={d} si=[{_attr_txt(seen)}] want=[{_attr_txt(want)}]",
            )
        got = r.rdata & mask
        line = (
            f"addr=0x{addr:08x} axid={aid} lsu_wrote=0x{staged:08x} "
            f"rresp={_RN.get(r.resp_code, r.resp_code)} rdata=0x{got:08x} "
            f"wdata=0x{wnew:08x} bresp={_RN.get(w.resp_code, w.resp_code)} "
            f"lsu_after=0x{after & mask:08x} expect=OKAY/0x{staged:08x} OKAY/0x{wnew:08x}"
        )
        ok_r = r.resp_code == RESP_OKAY and got == staged
        ok_w = w.resp_code == RESP_OKAY and after & mask == wnew
        if ok_r and ok_w:
            self.logger.info("CHK-ROW-EFUSE-LOCK PASS: %s", line)
        else:
            self._fail("CHK-ROW-EFUSE-LOCK", line)
        await self._lsu(SepAxiOp.WRITE, addr, wdata=before, lsu_shape=True)
        _r, back = await self._lsu(SepAxiOp.READ, addr, lsu_shape=True)
        if back & mask != before:
            raise AssertionError(
                f"clean-up: 0x{addr:08x} reads 0x{back & mask:08x}, wrote 0x{before:08x}"
            )

    async def _hold_efuse(self, rng: SepSeededRng) -> None:
        """CHK-ROW-EFUSE-HOLD and CTRL-ROW-EFUSE-HOLD: writes of four AxIDs to
        four eFuse registers under one BREADY hold."""
        master = self.env.ext_axi_agent.driver.axi
        n_id = len(EFUSE_HOLD_REGS)
        ids = [4 * rng.randrange(1, 16) + k for k in range(n_id)]
        masks = [rr.reg_by_word()[a].word_mask(a) for a in EFUSE_HOLD_REGS]
        before = []
        for a, m in zip(EFUSE_HOLD_REGS, masks):
            _r, v = await self._lsu(SepAxiOp.READ, a, lsu_shape=True)
            before.append(v & m)
        values: list[list[int]] = []
        for m, b in zip(masks, before):
            vals: list[int] = []
            while len(vals) < EFUSE_HOLD_WRITES:
                v = rng.getrandbits(32) & m
                if v != b and v not in vals:
                    vals.append(v)
            values.append(vals)
        order = [k for _ in range(EFUSE_HOLD_WRITES) for k in range(n_id)]
        seq = [(k, values[k][j // n_id]) for j, k in enumerate(order)]

        def write(j: int):
            k, v = seq[j]
            return master.write_bytes_result(
                EFUSE_HOLD_REGS[k],
                v.to_bytes(4, "little"),
                size=2,
                id=ids[k],
                prot=SI_PROT,
                check_response=False,
                timeout_ns=self.cfg.axi_timeout_ns,
            )

        wres, obs = await self._pipe_batch(
            AxiTimingProfile(b_ready_delay=EFUSE_B_HOLD + READY_HOLD_MARGIN),
            write,
            [ids[k] for k, _v in seq],
            "efuse_hold",
            SepAxiOp.WRITE,
        )
        lsu = []
        for a, m in zip(EFUSE_HOLD_REGS, masks):
            _r, v = await self._lsu(SepAxiOp.READ, a, lsu_shape=True)
            lsu.append(v & m)
        info = (
            f"target=efuse axids={ids} writes_outstanding={obs['wr_max']} "
            f"b_wait={obs['b_wait']} b_low={obs['b_low']} hold={EFUSE_B_HOLD}"
        )
        self.logger.info("INFO-ROW-HOLD LOG: %s", info)
        ctrl = self._ctrl(
            "ROW-EFUSE-HOLD",
            obs["wr_max"] == len(seq) and obs["b_low"] >= EFUSE_B_HOLD and obs["b_wait"] > 0,
            f"{info} expect_outstanding={len(seq)} (target-side BREADY not probed)",
        )
        last = [vals[-1] for vals in values]
        ok = all(x.resp == OKAY for x in wres) and lsu == last
        line = (
            f"addrs={[hex(a) for a in EFUSE_HOLD_REGS]} axids={ids} "
            f"before={[hex(v) for v in before]} wdata={[[hex(v) for v in vs] for vs in values]} "
            f"write_resp={[_RN.get(x.resp) for x in wres]} "
            f"lsu_read={[hex(v) for v in lsu]} expect_last={[hex(v) for v in last]}"
        )
        if ok and ctrl:
            self.logger.info("CHK-ROW-EFUSE-HOLD PASS: %s", line)
        else:
            self._fail("CHK-ROW-EFUSE-HOLD", line)
        for a, m, b in zip(EFUSE_HOLD_REGS, masks, before):
            await self._lsu(SepAxiOp.WRITE, a, wdata=b, lsu_shape=True)
            _r, back = await self._lsu(SepAxiOp.READ, a, lsu_shape=True)
            if back & m != b:
                raise AssertionError(f"clean-up: 0x{a:08x} reads 0x{back & m:08x}, wrote 0x{b:08x}")

    async def _shim_long_write(self, rng: SepSeededRng) -> None:
        """INFO-ROW-SHIM-LONG: a 128-beat 64-bit INCR write at the shim word, CTRL-ROW-SHIM-LONG."""
        _r, before = await self._lsu(SepAxiOp.READ, SHIM_WORD, lsu_shape=True)
        before &= 0xFFFF_FFFF
        hs = cocotb.start_soon(_capture_si("aw", ("addr", "len", "size", "burst")))
        s = await self._si(
            SepAxiOp.WRITE,
            SHIM_WORD,
            size=3,
            wdata=int.from_bytes(before.to_bytes(4, "little") * (2 * SHIM_LONG_BEATS), "little"),
            length=8 * SHIM_LONG_BEATS,
            burst=AXI_INCR,
            rng=rng,
        )
        seen = take_handshake(hs)
        _r, after = await self._lsu(SepAxiOp.READ, SHIM_WORD, lsu_shape=True)
        self._ctrl(
            "ROW-SHIM-LONG",
            seen is not None
            and seen["addr"] == SHIM_WORD
            and seen["len"] == SHIM_LONG_BEATS - 1
            and seen["size"] == 3
            and seen["burst"] == AXI_INCR,
            f"seen=[{_attr_txt(seen)}] expect=addr 0x{SHIM_WORD:08x} "
            f"len {SHIM_LONG_BEATS - 1} size 3 burst INCR",
        )
        self.logger.info(
            "INFO-ROW-SHIM-LONG LOG: addr=0x%08x beats=%d wdata=0x%08x bresp=%s "
            "lsu_before=0x%08x lsu_after=0x%08x (adopter-defined)",
            SHIM_WORD,
            SHIM_LONG_BEATS,
            before,
            _RN.get(s.resp_code, s.resp_code),
            before,
            after & 0xFFFF_FFFF,
        )

    async def _efuse_reg_leg(self) -> None:
        """eFuse register exclusive pair and BREADY hold, and the long shim write."""
        rng = SepSeededRng(self.random_seed() ^ _EFUSE_REG_SALT)
        await self._excl_efuse(rng)
        await self._hold_efuse(rng)
        await self._shim_long_write(rng)

    async def _target_legs(self) -> None:
        """Window closed: SI accesses with drawn attributes and bursts to the
        targets the SI reaches, LSU tag IDs, and concurrent SRAM WRAP bursts. The
        legs add two inbound entries and disable them at the end."""
        r = self.tgt_rng
        vecs = self._tgt_vectors()
        ck = r.choice(rr.BURST_ROWS)
        regs = (
            ("dma", r.choice(rr.burst_start_regs("dma"))),
            ("wdt", r.choice(rr.burst_start_regs("wdt"))),
            ("spi_host", rr.reg_by_word()[SPI_CSID]),
            (ck, r.choice(rr.burst_start_regs(ck))),
            ("shim", rr.reg_by_word()[SHIM_WORD]),
        )
        self.logger.info(
            "INFO-ROW-TGT LOG: seed=%d vectors=%s regs=%s",
            self.random_seed(),
            " | ".join(_attr_txt(v) for v in vecs),
            " ".join(f"{k}:{g.name}" for k, g in regs),
        )
        saved = self.cfg.axi_timeout_ns
        # A read of a watchdog register waits for the previous write to land in
        # the clk_wdt_i domain.
        self.cfg.axi_timeout_ns = max(saved, WDT_CDC_CLKS * self.cfg.wdt_clk_period_ns)
        await self._tgt_entries(True)
        try:
            for key, page in (
                ("dma", rr.ROW_BASE["dma"]),
                ("wdt", rr.ROW_BASE["wdt"]),
                ("spi_host", SPI_BASE),
                ("pool", POOL_BASE),
            ):
                await self._tgt_bursts(key, page + UNBACKED_OFF, vecs)
            # The shim takes read bursts here. Its one burst write is the INFO WRAP
            # write of _shim_wrap, which rewrites the current word value: the
            # offset of beat 2 is not defined by efuse_shim_ctrl.rdl, so nothing
            # is graded on it.
            await self._tgt_bursts("shim", SHIM_WORD, vecs, write=False)
            for key, reg in regs:
                await self._tgt_reg(key, reg, vecs)
            await self._tgt_crypto_bursts(ck, vecs)
            await self._tgt_pool(vecs)
            await self._tgt_trng(vecs)
            await self._tgt_ext(vecs)
            await self._lsu_id_leg()
            await self._sram_wrap_leg()
            await self._wdt_pipe_leg()
            await self._ext_attr_leg()
            await self._efuse_reg_leg()
        finally:
            self.cfg.axi_timeout_ns = saved
            await self._tgt_entries(False)

    async def _graded_legs(self) -> None:
        """Every graded leg; each opens the window only around its graded accesses."""
        self._open()
        await self._reset_ctrl_leg()
        self._close()
        await self._wait_hmac()
        await self._program_refs()
        self._open()
        await self._otbn_cache_leg()
        await self._reserved_leg()
        await self._hole_leg()
        self._open()
        await self._past_leg()
        await self._live_leg()
        await self._straddle_leg()
        await self._km_leg()
        await self._burst_leg()
        await self._pool_leg()
        await self._spi_leg()
        self._close()
        await self._open_value_legs()
        await self._burst_past_leg()
        await self._fabric_csr_leg()
        await self._subword_leg()
        await self._reg_page_legs()
        await self._target_attr_leg()
        await self._target_legs()

    async def run_scenario(self) -> None:
        # The extension port responder answers every port access of the run, so
        # its reply inputs hold OKAY with zero read data outside the legs that set
        # them; the legs that reach the port log its code (INFO-ROW-EXT-RESP).
        top = cocotb.top
        top.ext_port_rsp_bresp_i.value = OKAY
        top.ext_port_rsp_rresp_i.value = OKAY
        top.ext_port_rsp_rdata_i.value = 0
        self.rng = SepSeededRng(self.random_seed())
        self.walked: set[tuple[str, str, str, str]] = set()
        self.size3_hole_ok: dict[tuple[str, str], bool] = {}
        self.fails: list[str] = []
        self.released = 0
        self.si_id_ok = 0
        self.si_id_bad = 0
        self.si_id_batch = 0
        self.regval: dict[int, int] = {}
        self.noalias_draws: Counter = Counter()
        self.noalias_ctl: set[str] = set()
        self.live_draw: dict[str, tuple[rr.Reg, int, dict[str, int]]] = {}
        self.stage_rng = SepSeededRng(self.random_seed() ^ _LIVE_STAGE_SALT)
        self.leg_rng = SepSeededRng(self.random_seed() ^ _ATTR_SALT)
        self.page_rng = SepSeededRng(self.random_seed() ^ _REGPAGE_SALT)
        self.page_counts: Counter = Counter()
        self.attr_rng = SepSeededRng(self.random_seed() ^ _ATTR_TARGET_SALT)
        self.wrap_rng = SepSeededRng(self.random_seed() ^ _WRAP_SALT)
        self.tgt_rng = SepSeededRng(self.random_seed() ^ _TGT_SALT)
        self.lsu_resp_id: int | None = None
        inventory = self._inventory()
        self.logger.info(
            "INFO-ROW-INVENTORY LOG: seed=%d cells=%d live=%s",
            self.random_seed(),
            len(inventory),
            " ".join(
                f"{k}=0x{rr.live_addr(k):08x}({rr.live_word(k).name})"
                for k in rr.ROW_BASE
                if rr.live_word(k) is not None
            ),
        )
        assert rr.live_word("abr") is None, (
            "ABR has a non-zero-reset stable register; the leaf has no ABR live cell"
        )

        await self._bring_up()
        await self._program_entry()

        try:
            await self._graded_legs()
        except BaseException:
            # Any raise ends the leaf: close the window and drop the held samples.
            close_graded_window(self.logger)
            set_row_pass(ROW_PASS_DROP, self.logger)
            raise
        self.logger.info("INFO-ROW-PASS LOG: releases=%d fails=%d", self.released, len(self.fails))
        if self.si_id_ok == 0:
            self._fail("CHK-SI-ID-ECHO", "no SI access answered, nothing graded")
        elif not self.si_id_bad:
            self.logger.info(
                "CHK-SI-ID-ECHO PASS: %d SI accesses answered BID/RID equal to the drawn AxID "
                "(%d of them in batches issued together)",
                self.si_id_ok,
                self.si_id_batch,
            )

        # The no-alias control must have changed each reference.
        missing_ctl = {"reset_ctrl", "hmac", "kmac"} - self.noalias_ctl
        assert not missing_ctl, f"CHK-ROW-NOALIAS FAIL: no control for {sorted(missing_ctl)}"

        # Step 20: stimulus completeness.
        kinds = Counter(k for _r, k, _d, _i in self.walked)
        line = (
            f"seed={self.random_seed()} walked={len(self.walked & inventory)} "
            f"inventory={len(inventory)} rows={len({r for r, *_ in self.walked})} "
            f"reserved={kinds['reserved']} past={kinds['past']} hole={kinds['hole']} "
            f"live={kinds['live']} si={sum(1 for *_x, i in self.walked if i == 'SI')} "
            f"burst={kinds['burst_reg'] + kinds['burst_hole']}"
        )
        missing = sorted(inventory - self.walked)
        extra = sorted(self.walked - inventory)
        if missing or extra:
            self._fail("CTRL-ROW-RAND", f"{line} missing={missing} extra={extra}")
        else:
            self.logger.info("CTRL-ROW-RAND LOG: %s", line)

        if self.fails:
            raise AssertionError(f"{len(self.fails)} check failure(s); first: {self.fails[0]}")
