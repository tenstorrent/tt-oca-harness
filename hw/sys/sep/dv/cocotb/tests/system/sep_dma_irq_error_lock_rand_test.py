# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Secure DMA interrupt gate and release, configuration errors, the range and configuration locks, ADDR_HI and tied-off ASIDs.

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense with a PROD image
and zero disable vectors, because the leaf pulses ``rst_ni``. Every trial
starts from a cold reset, except the slow-response runs of shard 6, which share
one. All five legs run on every simulator.

Shards (``env/sep_shard.py``): ``+sep_shard=1`` runs L1 and the L2 size-error
kinds with their hash-width controls and their grading, and the maximum
TOTAL_DATA_SIZE; ``+sep_shard=2`` runs
the rest of L2 (the release trials, the INTR_TEST release, the size edge, the
configuration errors, the two-fault pairs, the extension-port source and the
width-1 alignment copy); ``+sep_shard=3`` runs L3 and L4; ``+sep_shard=4`` runs
L5; ``+sep_shard=5`` runs, in the error state of ``err_w0_kind``, the STATUS
writes that leave the ERROR bit at 0 (CHK-DMA-ERR-W0) and nothing else;
``+sep_shard=6`` runs the range-edge starts (CHK-DMA-RANGE-EDGE), the both-tied
starts (CHK-DMA-TIEOFF-BOTH) and the slow write response of an
inline hash (CHK-DMA-HASH-SLOW-B). Each shard draws the whole
plan and grades the checks of its parts. A shard outside 1 to 6 fails before
any stimulus. Without the plusarg the leaf runs every leg.

Entries: ``sep_dma_irq_error_lock_rand_test_shard1`` to ``_shard4`` run shards
1 to 4 and ``sep_dma_irq_error_lock_rand_test_err_w0`` runs shard 5, so
CHK-DMA-ERR-W0 is graded in its own entry and no other entry writes STATUS
with the ERROR bit at 0 in the error state.
``sep_dma_irq_error_lock_rand_test_tieoff_hash`` runs shard 6.

Shard 6, range-edge starts: nine directed cases (``RANGE_EDGE_CASES``) between
the SRAM and the tied-off ASID 0xA, each from a cold reset, with the source and
then with the destination in the SRAM. BASE is at the first byte of the SRAM
buffer or one byte after it, LIMIT at its last byte or one byte before it. One
case per side is a zero fill. One copy per side runs its first chunk with ASID
0x7 on both sides and then continues with ASID 0xA and a range that holds only
the second chunk.

Shard 6, both-tied starts: "Address-space ID ``0x7`` selects the core's
internal host port, the only route in this wrapper. The upstream SoC control
and system ports are tied off; their ASIDs do not provide additional SEP
routes." and "Selecting the tied-off CTN or SYS address space does not
complete." (``hw/sys/sep/doc/dma.adoc:66-68``, ``:75``). Two starts, each from
a cold reset, of the L5 copy (SRAM source and destination, both ADDR_HI 0,
inside the enabled range over the SEP SRAM) with SRC_ASID 0xA and DST_ASID
0x9, then SRC_ASID 0x9 and DST_ASID 0xA, so no side has ASID 0x7. The DMA
status tap watches each start for TIEOFF_WINDOW_MULT times the clocks its
control, the same copy with ASID 0x7 from a cold reset, takes from GO to the
DONE rise; no AXI read runs in the window. Then the start is aborted as in L5,
ABORTED is cleared by a write of 1, and the destination and its guards are
read back. The DMA master tap counts the AR, AW and W beats from GO to the
read after that write: ASID 0x7 is the only route to the port, so there is none.

Shard 6, slow write response of an inline hash: a SHA-256 copy of
``SLOW_B_WORDS`` words from the SEP SRAM to a drawn address in a window of the
outbound responder (``smn_outbound_axi_req_o``), opened by a pair of outbound
filter entries. ``smn_outbound_resp_hold_i`` holds the write response of word
16, the first word of the second 512-bit block (FIPS 180-4 5.2.1), and
releases it a set number of clocks after that word's AW on the DMA master tap.
Two late runs give the clocks from that response to the next read and from
the release to the response; a free run (no hold) gives the clock at which
the SHA-2 engine takes word 16; up to four aimed runs release the hold so the
response lands on that clock, and one more run releases it a clock earlier.
Every run has its own last word, so its digest
differs from the one before it. Every run is graded.

Leg L1, enable gate (``secure_dma.adoc``, INTR_STATE, INTR_ENABLE;
``interrupts.adoc``, SEP CPU Interrupt Vector Map). Six trials: a single-chunk
copy, a multi-chunk copy and a TOTAL_DATA_SIZE of zero, each with a drawn
INTR_ENABLE value that clears the bit of the event and one that sets it (the
twin). ``sep_internal_interrupts_probe_o`` indices 8, 9 and 10 (PIC sources 9,
10 and 11) are sampled on every clock from the GO write to a bounded wait after
DONE (or ERROR). Model: the line of source n is the matching event AND the
matching INTR_ENABLE bit; a single-chunk copy raises no chunk event, so its
source 10 is 0 with either value of INTR_ENABLE.DMA_CHUNK_DONE. For the
zero-size event sources 9 and 10 are logged when enabled and graded 0 when
disabled. Single-chunk contract: STATUS.CHUNK_DONE is "Only raised for
multi-chunk memory-to-memory transfers" (``secure_dma.rdl:329-330``); "Chunk
completion applies to multi-chunk transfers without hardware handshake; it is
not a per-trigger interrupt in handshake mode" (``dma.adoc:146-148``); "Since interrupts are implemented as status bits, they are cleared
by writing a '1' to the corresponding bit in the STATUS register" (OpenTitan
DMA ``vendor/lowRISC/opentitan/upstream/hw/ip/dma/doc/programmers_guide.md:39``). So every STATUS read of the single-chunk copy
gives CHUNK_DONE = 0, INTR_STATE.DMA_CHUNK_DONE reads 0 at the end of the trial
and source 10 stays low. INTR_STATE records the event whatever INTR_ENABLE
holds: DMA_ERROR "DMA error has occurred.", DMA_CHUNK_DONE "Indicates the
transfer of a single chunk has been completed.", DMA_DONE "DMA operation has
been completed." and INTR_ENABLE "Enable interrupt when !!INTR_STATE.dma_done
is set." (likewise for each event; ``secure_dma.adoc``, INTR_STATE,
INTR_ENABLE). Both multi-chunk trials
read INTR_STATE at the first CHUNK_DONE stop, before its write of 1 to
STATUS.CHUNK_DONE, then continue with GO and INITIAL_TRANSFER=0 to DONE; the
other trials read it at the end.

Leg L2, SIZE_ERROR (``secure_dma.adoc``, ERROR_CODE, STATUS, INTR_STATE;
``dma.hjson``, ERROR_CODE). TOTAL_DATA_SIZE 0, CHUNK_DATA_SIZE 0, both 0, and a
hash at TRANSFER_WIDTH encodings 0 and 1 each set STATUS.ERROR, ERROR_CODE equal
to SIZE_ERROR alone and INTR_STATE.DMA_ERROR, and assert PIC source 11. Each
kind has one defect only, and the controller reports every detected error in
ERROR_CODE (OpenTitan DMA ``programmers_guide.md:102-103``). The hash opcode of
each hash kind is drawn from SHA-256, SHA-384 and SHA-512 ("inline hashing
requires 4-byte transfers", ``hw/sys/sep/doc/dma.adoc:150``; opcodes 1, 2 and
3, ``doc/programmer/src/sep-programming.adoc:772-773``). After a write of 1 to
STATUS.ERROR, with no reset, ERROR and ERROR_CODE read 0 and a legal copy
completes with the destination equal to the source. Control: the hash of the
same opcode at encoding 2 completes with ERROR clear.
In the error state, before that write, each kind writes all-ones and then 0 to
INTR_STATE and all-ones and then 0 to ERROR_CODE, reading the register back
after each write. Shard 5 raises the size fault of one drawn kind in its own
trial and writes 0, then 1 to every write-one-to-clear bit except ERROR, to
STATUS, with the same read-back and no write of 1 to STATUS.ERROR after them. INTR_STATE and ERROR_CODE are ``sw = r``
(``secure_dma.rdl:9-20``, ``:336-373``; ``doc/trm/src/register-field-access.adoc:42-44``)
and STATUS.ERROR is RW1C (``secure_dma.rdl``, STATUS;
``register-field-access.adoc:61``, "writing 0 leaves it"), so none of these
writes changes a value. No text states the write response of an ``R``
register, so those responses are logged. After the write of 1 to
STATUS.ERROR, the same two INTR_STATE writes leave INTR_STATE and source 11 at
their cleared values, and CFG_REGWEN reads True: "In the idle state, this
register is set to kMultiBitBool4True" (OpenTitan DMA ``doc/registers.md:353``,
``data/dma.hjson:352-353``); its live control is the L5 read of CFG_REGWEN while
a tied-off start is busy, which reads False. The same write of 1 to
STATUS.ERROR releases the interrupt: "Since interrupts are implemented as
status bits, they are cleared by writing a '1' to the corresponding bit in the
STATUS register" (OpenTitan DMA
``vendor/lowRISC/opentitan/upstream/hw/ip/dma/doc/programmers_guide.md:39``); "Status
completion and error bits are write-one-to-clear" (``dma.adoc:148-149``).
INTR_STATE is read once after that write: DMA_ERROR reads 0 and
source 11 is low. Its control is INTR_STATE.DMA_ERROR = 1 and source 11 high
just before the write.
Two release trials, each from a cold reset with INTR_ENABLE all set, apply the
same rule to the completion events: after DONE of the single-chunk copy, and
after the first (non-final) CHUNK_DONE of the multi-chunk copy, the leaf reads
INTR_STATE and the line, writes 1 to STATUS.DONE (or STATUS.CHUNK_DONE) alone,
and reads them again: INTR_STATE.DMA_DONE (DMA_CHUNK_DONE) reads 0 and source 9
(10) is low. Control: the bit and the line read 1 before the write. The
multi-chunk copy then continues with GO and INITIAL_TRANSFER=0 to DONE (logged).
INTR_TEST release, logged only: for each event, from a cold reset with
INTR_ENABLE all set, a write of 1 to its INTR_TEST bit forces INTR_STATE
("Write 1 to force", ``secure_dma.rdl``, INTR_TEST); then the three steps (write
1 to the matching STATUS bit, write 0 to INTR_TEST, no write) run in a drawn
order. No text states which step releases a forced bit, so INTR_STATE, PIC
sources 9, 10 and 11, STATUS and the write responses after each step are logged
(``INFO-DMA-INTR-TEST-RELEASE``). Control, else CTRL-MISSING: the bit and its
line read 1 after the INTR_TEST write.

Leg L3, range lock (``sep-programming.adoc``, zero fill procedure: write MuBi4
False 0x9 to RANGE_REGWEN to fix the enabled memory range until reset;
``dma.adoc``, Zero Fill; ``dma.hjson``, RANGE_VALID). A lock from idle and a
lock after a size error, each from a cold reset: write BASE, LIMIT and
RANGE_VALID=1, read them back with RANGE_REGWEN (control: the writes landed and
RANGE_REGWEN reads True 0x6), write 0x9 to RANGE_REGWEN, then the unlock
attempts 0x6, 0xF, 0x9 and 0x0 in a drawn order. In the after-error context a
second control sits between the size error and the lock write: the leaf writes
drawn new BASE and LIMIT values and reads them back with RANGE_REGWEN and
STATUS. The writes land, RANGE_REGWEN reads 0x6 and STATUS.ERROR reads 1, else
CTRL-MISSING, so a DUT that blocks the range writes after an error for a
reason other than the lock fails the control. These values are the pre-lock
values of that context. After the lock write and after
each attempt the leaf writes new BASE and LIMIT values and RANGE_VALID=0 and
reads all four registers back. CHK-DMA-LOCK grades that the lock holds, and
CHK-DMA-LOCK-READBACK grades the RANGE_REGWEN read-back against the field
text: "A write from the reset value stores the written value, so writing
kMultiBitBool4False (0x9) reads back 0x9, and any value other than 0x6 locks
the range. After that, writes can only clear bits 1 and 2 and set bits 0 and
3" (``secure_dma.rdl:149-151``). After a cold reset the leaf also writes a
drawn value w that is neither MuBi4 value to RANGE_REGWEN, reads it back and
writes RANGE_BASE: RANGE_REGWEN reads w and BASE keeps its value
(CHK-DMA-REGWEN-NONMUBI, same text). Control, else CTRL-MISSING: RANGE_REGWEN
reads 0x6 before the write, a BASE write before it lands, and BASE before the
later write differs from the value written. An outside-range copy runs
first, from a cold reset: a copy (OPCODE 0, both ASID 0x7) whose source or destination region lies
wholly outside BASE..LIMIT, with RANGE_VALID=1, ends with DONE=1, ERROR=0,
ERROR_CODE.SRC_ADDR_ERROR=0 and DST_ADDR_ERROR=0, and the destination reads back
equal to the source: "The range does not bound a copy between internal
addresses." (``hw/sys/sep/doc/dma.adoc:123``). Its control is a zero fill
(OPCODE 4) from a cold reset with the same range and its destination at the
same outside region, filled first with a non-zero word: "The fill writes only
inside the enabled memory range, from ``ENABLED_MEMORY_RANGE_BASE`` to
``ENABLED_MEMORY_RANGE_LIMIT`` inclusive, whatever the address spaces. [...]
The first write that would leave the range is not issued: the fill stops with
``STATUS.ERROR`` and ``ERROR_CODE.DST_ADDR_ERROR``" (``hw/sys/sep/doc/dma.adoc:115-120``).
The control reads ERROR=1, DST_ADDR_ERROR=1 and the outside region unchanged,
so a DMA that ignores the range for every opcode fails the control. A second
control reads BASE, LIMIT and RANGE_VALID of the copy trial back before GO.
Two far-range copies, each from a cold reset, run the same copy with a range
that lies wholly outside the SEP SRAM, so both regions of the copy are outside
it: BASE takes drawn values of bits 29 to 18 and bit 14 (every other bit 0) in
the first copy and their complements in the second, LIMIT is above BASE in the
same 256 KiB block, and RANGE_VALID is 1. Each is graded by the same
CHK-DMA-RANGE-OUT contract, with the same read-back control before GO.

Leg L4, non-zero ADDR_HI (``dma.adoc``, SEP secure DMA integration: the DMA
master interface has 32-bit addresses and ASID 0x7 is its only route). A copy
from the SRAM source to the SRAM destination with the SEP ASID, legal LO
addresses and a drawn non-zero SRC_ADDR_HI, then the same copy with a drawn
non-zero DST_ADDR_HI. Each side then runs a second copy with the complement
of its first ADDR_HI (a drawn non-zero value below bit 31 if the complement is
0), so every ADDR_HI bit takes both values. L4 has no graded value, because no document defines the
ADDR_HI rule for the SEP DMA route: whether the copy ends with DONE or ERROR in
a bounded number of STATUS reads, the destination footprint at DST_ADDR_LO (the
destination words and its guards, read when the copy ends and again after the
recovery writes), STATUS.ERROR and ERROR_CODE are logged (``INFO-DMA-HI-ADDR``).
After each non-zero trial, with no reset, a write of 1 to STATUS.ERROR and a
clean state precede a legal copy; whether it completes with the destination
equal to the source is also logged (``INFO-DMA-HI-ADDR``), not graded: no
document states how the non-zero ADDR_HI copy ends, and every trial starts
from a cold reset, so no later trial needs the recovery. Control, else
CTRL-MISSING: the same copy with both ADDR_HI at 0 completes and the
destination equals the source.

Leg L5, tied-off address spaces: "Selecting the tied-off CTN or SYS address
space does not complete." (``hw/sys/sep/doc/dma.adoc:75``); "the other address
spaces are tied off and never complete" (``doc/programmer/src/sep-programming.adoc:750-751``).
The ASID encodings are SOC_ADDR 0xa and SYS_ADDR 0x9 (ADDR_SPACE_ID enums,
``vendor/lowRISC/opentitan/upstream/hw/ip/dma/data/dma.hjson:253-259,272-278``).
Four trials, each from a cold reset: the L4 copy (SRAM source to SRAM
destination, both ADDR_HI 0) with SRC_ASID 0x9, SRC_ASID 0xA, DST_ASID 0x9 or
DST_ASID 0xA and 0x7 on the other side. Tied-side address trials, each from
a cold reset, put a drawn 4-byte-aligned address A on the tied side of the
same copy, the SRAM side unchanged: per tied ASID a source trial with A, a
destination trial with the aligned complement of A, and a destination trial
with A whose first source word, the data of the one write beat the DMA issues,
is complemented; SYS also runs a source trial with the complement of A,
because it carries reads and writes on separate address vectors. SYS takes a
drawn non-zero ADDR_HI with A and its complement with the complement of A; CTN
is a 32-bit space, so its ADDR_HI is 0. The tied-side address is aligned to
the 4-byte width, as SRC_ADDR_LO and DST_ADDR_LO require
(``secure_dma.rdl:73-74``, ``:90-92``), and the SRAM side stays inside the
enabled range. Before GO each tied-side address trial reads back
ADDR_SPACE_ID and the tied side's ADDR_LO and ADDR_HI under their RDL field
masks; a value other than the one written is CTRL-MISSING
CTRL-DMA-L5-TIED-ADDR.
These trials skip the CFG_REGWEN writes. No STATUS read of the window shows
DONE. The window is ``done_bound`` STATUS reads of the copy size; its control
is the same copy with both ASID 0x7 from a cold reset, which must show DONE
inside the same window and copy the source. After each trial, with no reset,
the leaf writes CONTROL.ABORT and reads STATUS up to 200 times: a read shows
ABORTED=1. Sources: CONTROL.ABORT "Aborts the DMA operation if this bit is
set. Sets the corresponding bit in the status register once abort operation
is complete."
(``vendor/lowRISC/opentitan/upstream/hw/ip/dma/data/dma.hjson:527-528``);
"Software can terminate an ongoing DMA transfer at any point by writing to the
``abort`` bit [...] The STATUS indicates via the ``aborted`` bit that the DMA
operation was aborted and the DMA stopped its operation."
(``vendor/lowRISC/opentitan/upstream/hw/ip/dma/doc/programmers_guide.md:43-45``).
The tied-off start does not complete (``hw/sys/sep/doc/dma.adoc:75``), so the
ABORT hits an ongoing operation. Control: one STATUS read just before the
ABORT shows BUSY=1, DONE=0 and ABORTED=0 ("DMA operation is active if this bit
is set.", ``vendor/lowRISC/opentitan/upstream/hw/ip/dma/data/dma.hjson:617``),
else CTRL-MISSING, so a DUT that ignores the tied-off GO and sets ABORTED on an
idle ABORT fails. The bound of 200 reads comes from a control
in the same leg, from a cold reset: the ASID 0x7 copy of MAX_BYTES, with
STATUS read once after GO (BUSY=1, DONE=0, ABORTED=0), then CONTROL.ABORT; a
read inside the same bound shows ABORTED=1 and no read shows DONE, else
CTRL-MISSING. Then the leaf writes the DMA clean state and ADDR_SPACE_ID 0x77
and runs the same copy. Whether that copy completes with the source data is
logged (``INFO-DMA-ASID-TIEOFF``), not graded: no text states that the DMA
accepts a new copy after the abort, and every trial starts from a cold reset.
STATUS.BUSY after the ABORT, STATUS.ERROR and ERROR_CODE of each trial are
also logged: no document states which ERROR_CODE bit, if any, a tied-off
address space sets.

Randomization (``SepSeededRng`` from the run seed): the INTR_ENABLE values and
the trial order of L1, the copy sizes and the multi-chunk shape, the L2 sizes,
the buffer placement and the guards, the sentinel byte and the source words,
and for L3 the outside case, the region sizes and order, the outside distance,
the range values and the unlock-attempt orders, and for L4 the copy size and
the two ADDR_HI values, and the BASE and LIMIT values written after the size
error; from a second stream salted from the seed, the width-1 alignment copy,
the hash opcode of each hash kind and the INTR_TEST release order of each event; from a third stream salted from the
seed, the second ADDR_HI of each L4 side, the two far-range BASE and LIMIT
values of L3, and the tied-side address of each tied ASID with the SYS
ADDR_HI; from a fourth stream salted from the seed, the 17 shared source words
of the slow-response copies, one last word per run and the destination address
in the outbound window. The release trials reuse the L1 copy shapes; L5 and
the both-tied starts reuse the L4 copy size and the L1 buffers, and the
slow-response copies the L1 source buffer. The two-fault pairs reuse the
configuration-error draws, and the extension-port copies the size and opcode of
the opcode error. Every value is drawn before the first stimulus, on every
simulator.

Checkers:
  CHK-DMA-IRQ       per L1 trial: the three lines against the gate model, with
                    the twin of the same event in the same seed; the copy ended
                    with DONE=1 (the zero-size trial with ERROR=1). Control
                    (CTRL-DMA-IRQ-EN, else CTRL-MISSING): INTR_ENABLE reads
                    back the value written, masked to its fields, before GO.
  CHK-DMA-IRQ-SINGLE per single-chunk L1 trial: no STATUS read shows
                    CHUNK_DONE, INTR_STATE.DMA_CHUNK_DONE reads 0 and source 10
                    stays low. Control: the multi-chunk trial with
                    DMA_CHUNK_DONE enabled shows source 10 high.
  CHK-DMA-INTR-STATE-UNGATED per event (done, chunk, error), in the L1 trial
                    whose INTR_ENABLE value clears the bit of the event: the
                    INTR_STATE bit of the event reads 1 (chunk: at the first
                    CHUNK_DONE stop; done and error: at the end); CHK-DMA-IRQ
                    grades its line low. Control (CTRL-DMA-INTR-STATE-UNGATED,
                    else CTRL-MISSING): in the twin with the bit set, the same
                    INTR_STATE bit reads 1 and the line rose, and both chunk
                    trials took their read at the first CHUNK_DONE stop.
  CHK-DMA-SIZE-ERR  per L2 kind: the error response with ERROR_CODE equal to
                    SIZE_ERROR alone, its clear and the recovery copy; the
                    encoding-2 hash control of the same opcode completes
                    (``CTRL-DMA-SIZE-ERR``). The opcode is on both lines.
                    Control: the sizes and the width read back the values of
                    the kind before the GO, so the fault has one cause.
                    Also kind copy_w3: a copy at TRANSFER_WIDTH encoding 3
                    ends with STATUS.ERROR=1 and ERROR_CODE equal to
                    SIZE_ERROR alone. The recovery destination holds the
                    sentinel before its GO (else CTRL-MISSING).
  CHK-DMA-OPCODE-ERR a copy with a drawn CONTROL.OPCODE in 6..15 ends with
                    STATUS.ERROR=1 and ERROR_CODE equal to OPCODE_ERROR
                    alone.
  CHK-DMA-ASID-ERR  a copy with a drawn reserved source or destination ASID
                    ends with STATUS.ERROR=1, ERROR_CODE equal to ASID_ERROR
                    alone and no DMA AR, AW or W beat.
  CHK-DMA-ALIGN-ERR a copy at width 4 from an aligned source to a
                    destination 2 bytes off alignment ends with STATUS.ERROR=1,
                    ERROR_CODE equal to DST_ADDR_ERROR alone and no DMA AR, AW
                    or W beat. DST_ADDR_LO "Must be aligned to the transfer
                    width. Source and destination address must have the same
                    alignment." and SRC_ADDR_LO states only the width rule
                    (``secure_dma.rdl:90-92``, ``:73-74``); DST_ADDR_ERROR
                    "Destination address is invalid." (``secure_dma.rdl:343``);
                    the controller checks the configuration "before starting a
                    transfer" and "reports all detected errors in ERROR_CODE"
                    (OpenTitan DMA
                    ``vendor/lowRISC/opentitan/upstream/hw/ip/dma/doc/programmers_guide.md:101-103``).
                    Control of the four checks: the same copy with the legal
                    value (encoding 2, COPY, ASID 0x7, aligned destination)
                    ends with DONE=1, ERROR=0, ERROR_CODE=0 and at least one
                    DMA AR, AW and W beat (CTRL-DMA-CFG-ERR), so a dead DMA
                    master tap fails the control.
  CHK-DMA-ERR-MULTI each of the six pairs of four faults, each copy from a cold
                    reset: the drawn reserved CONTROL.OPCODE, the drawn
                    reserved ASID on its drawn side, TOTAL_DATA_SIZE 0 and a
                    destination 2 bytes off alignment at width 4. The copy
                    ends with STATUS.ERROR=1, ERROR_CODE equal to the OR of the
                    two single-fault bits and no DMA AR, AW or W beat: the
                    controller checks the configuration "before starting a
                    transfer" and "reports all detected errors in the
                    ERROR_CODE register" (OpenTitan DMA
                    ``programmers_guide.md:102-103``). The single-fault checks
                    (CHK-DMA-OPCODE-ERR, CHK-DMA-ASID-ERR, CHK-DMA-ALIGN-ERR
                    and CHK-DMA-SIZE-ERR kind total) are the live control of
                    each bit. With ``+sep_shard``, the pairs and the opcode,
                    ASID and alignment controls run in shard 2, whose line
                    logs the ERROR_CODE of those controls, and the kind-total
                    control runs in shard 1 with its own seed, which the
                    shard-2 line logs as ``-``.
  INFO-DMA-ERR-PREC  a copy with the drawn reserved opcode from a source in the
                    AXI extension aperture outside the eFuse shim CSR window,
                    which goes "out of SEP on the AXI extension port"
                    (``hw/sys/sep/doc/fabric.adoc:172-175``), tied to DECERR
                    when unused (``hw/sys/sep/doc/port_table.adoc:126``): the
                    end, STATUS, ERROR_CODE with BUS_ERROR and OPCODE_ERROR and
                    the AR and AW counts, logged. The controller checks the
                    configuration before a transfer and may report an error
                    during one (``programmers_guide.md:102-104``); no text
                    states which bits a start with both reports. Control
                    (CTRL-DMA-ERR-PREC, else CTRL-MISSING): the same copy at
                    OPCODE COPY ends with STATUS.ERROR=1 and
                    ERROR_CODE.BUS_ERROR=1 ("The bus transfer returned an
                    error.", ``secure_dma.adoc``, ERROR_CODE) after an AR at
                    the source.
  INFO-DMA-ALIGN     a copy at width 1 (encoding 0) from a source on a 4-byte
                    boundary to a destination a drawn 1 to 3 bytes past one,
                    both aligned to the width: the end, STATUS.ERROR,
                    ERROR_CODE, the AR, AW and W counts and whether the
                    destination equals the source, logged. DST_ADDR_LO "Source
                    and destination address must have the same alignment."
                    (``secure_dma.rdl:92``) states no unit for the alignment
                    and no ERROR_CODE bit for it (``:335-374``).
                    Control, else CTRL-MISSING (CTRL-DMA-ALIGN-GO):
                    TRANSFER_WIDTH and DST_ADDR_LO read back as written before
                    the GO write, and after it a STATUS read shows DONE or
                    ERROR, or the DMA master tap shows an AR beat.
  CHK-DMA-INTR-RELEASE per L2 kind: after the write of 1 to STATUS.ERROR,
                    INTR_STATE.DMA_ERROR reads 0 and source 11 is low. Control:
                    INTR_STATE.DMA_ERROR reads 1 and source 11 is high just
                    before the write. Per release
                    trial (event=done, event=chunk): after the write of 1 to
                    STATUS.DONE (STATUS.CHUNK_DONE), INTR_STATE.DMA_DONE
                    (DMA_CHUNK_DONE) reads 0 and source 9 (10) is low. Control:
                    the bit and the line read 1 before the write.
  CHK-DMA-INTR-RO   per L2 kind, with DMA_ERROR pending and after its release:
                    INTR_STATE and source 11 are unchanged by a write of
                    all-ones and by a write of 0 to INTR_STATE: the INTR_STATE
                    readback equals its value before, source 11 reads its level
                    before within IRQ_LEVEL_BOUND clocks of that readback, and
                    has no edge from the write to the sample
                    (``src11_edges=0/0``). The pending case is the live control
                    of the hold; CTRL-DMA-WRITE-REACH shows both writes.
  CHK-DMA-RO-HOLD   per L2 kind: ERROR_CODE reads its SIZE_ERROR value after a
                    write of all-ones and after a write of 0;
                    CTRL-DMA-WRITE-REACH shows both writes.
  CTRL-DMA-WRITE-REACH for each check that a write changes nothing
                    (CHK-DMA-INTR-RO, CHK-DMA-RO-HOLD, CHK-DMA-ERR-W0,
                    CHK-DMA-LOCK with CHK-DMA-LOCK-READBACK,
                    CHK-DMA-REGWEN-NONMUBI and CHK-DMA-CFG-LOCK): the AW
                    addresses at the DMA register port, in order, are the
                    registers the leaf wrote, else CTRL-MISSING. So a write
                    that stops before the DMA cannot pass as a refused one.
  CHK-DMA-ERR-W0    shard 5 only: from a cold reset, the size fault of one
                    L2 kind per seed (``err_w0_kind`` on the INFO-DRAW line)
                    raises ERROR; then a write of 0 to STATUS and a write of
                    1 to DONE, ABORTED and CHUNK_DONE with ERROR 0, one line
                    each (``wr=``), return OKAY (``resp=`` on the line), and
                    after each STATUS.ERROR reads 1 and ERROR_CODE is
                    unchanged.
                    Control, else CTRL-MISSING (CTRL-DMA-ERR-W0): before the
                    write STATUS.ERROR reads 1 and ERROR_CODE equals
                    SIZE_ERROR alone. A FAIL is logged at once and raised at
                    the end of the run. The L2 kinds of shard 1 write no
                    STATUS before the W1C, and on every kind ERROR_CODE must
                    read the SIZE_ERROR value just before it (else
                    CTRL-MISSING), so CHK-DMA-SIZE-ERR grades the ERROR_CODE
                    clear on every kind.
  CHK-DMA-REGWEN-CLR per L2 kind: after the write of 1 to STATUS.ERROR, STATUS
                    is polled for BUSY=0 (at most 200 reads, else
                    CTRL-MISSING; the line logs ``busy_polls``), then
                    CFG_REGWEN reads True. Control
                    (``CTRL-DMA-REGWEN-CLR``, else CTRL-MISSING): in each L5
                    tied-off trial, with BUSY=1 just before the ABORT,
                    CFG_REGWEN reads False. With ``+sep_shard``, the check
                    runs in shard 1 and its control in shard 4.
  INFO-DMA-REGWEN-ERR per L2 kind, after ERROR rises and before any STATUS
                    write: CFG_REGWEN and STATUS.BUSY, logged.
                    ``dma.hjson:352-353`` states only the idle and busy values.
  CHK-DMA-RANGE-OUT the L3 outside-range copy and each far-range copy: DONE=1,
                    ERROR=0, SRC_ADDR_ERROR=0, DST_ADDR_ERROR=0 and the
                    destination equals the source. Control: the zero fill into the same
                    outside region ends with ERROR=1 and DST_ADDR_ERROR=1 and
                    leaves the region unchanged; BASE, LIMIT and RANGE_VALID
                    of each copy trial read back the values written, and its
                    destination holds the sentinel, before GO.
  CHK-DMA-RANGE-EDGE per range-edge start (side, directed case): a buffer from
                    BASE to LIMIT starts, with an incrementing and with a fixed
                    address, and so do a wrapping buffer whose one chunk lies in
                    the range and the second chunk of a copy in a range that
                    holds only that chunk: BUSY=1, ERROR=0, ERROR_CODE=0 and one
                    AR beat for an SRAM source or no beat for an SRAM
                    destination. A buffer that starts one byte below BASE, or
                    whose only chunk, second chunk or fixed-address size ends one
                    byte past LIMIT, and a zero fill whose second chunk does, end
                    at the first start with STATUS.ERROR=1, ERROR_CODE equal to
                    SRC_ADDR_ERROR (DST_ADDR_ERROR) alone and no beat: the buffer
                    is CHUNK_DATA_SIZE bytes if it wraps and the bytes left of
                    TOTAL_DATA_SIZE otherwise, in the fixed address mode too
                    (``vendor/lowRISC/opentitan/upstream/hw/ip/dma/doc/theory_of_operation.md:298-308``)
                    and LIMIT is inclusive (``secure_dma.rdl:129``). The started
                    and the refused cases control each other; the transfer
                    registers, BASE, LIMIT, RANGE_VALID and ADDR_SPACE_ID read
                    back the values written before the graded GO, and the first
                    chunk before a continuation ends with CHUNK_DONE=1 and ERROR=0
                    (CTRL-DMA-RANGE-EDGE, else CTRL-MISSING). A FAIL is raised
                    at the end of the run.
  CHK-DMA-LOCK      per L3 lock write and unlock attempt, in both contexts:
                    BASE and LIMIT read the values written before the lock
                    and RANGE_VALID reads 1. Source: "Used by firmware to lock
                    the DMA enabled memory range configuration registers from
                    further modification. The range registers are writable
                    only while this field reads kMultiBitBool4True (0x6), its
                    reset value." and "the field cannot return to
                    kMultiBitBool4True before a reset."
                    (``vendor/lowRISC/opentitan/upstream/hw/ip/dma/data/dma.hjson:338-339``, ``:341``),
                    so no unlock attempt before a reset re-opens the range
                    registers. Every new value differs from the locked one, so
                    a write that lands changes the read-back. Control: before
                    the lock the writes landed and RANGE_REGWEN read its reset
                    value 0x6; after the size error and before the lock,
                    new BASE and LIMIT writes landed, RANGE_REGWEN read 0x6
                    and STATUS.ERROR read 1.
  CHK-DMA-LOCK-READBACK per L3 lock write and unlock attempt, in both
                    contexts: RANGE_REGWEN reads 0x9 after the lock write,
                    and after each later write it reads the old value with
                    bits 1 and 2 cleared where the write has 0 and bits 0
                    and 3 set where the write has 1 (``secure_dma.rdl:149-151``).
                    Control: RANGE_REGWEN read 0x6 before the lock write.
  CHK-DMA-REGWEN-NONMUBI after a cold reset, a first RANGE_REGWEN write of a
                    drawn value that is neither 0x6 nor 0x9: RANGE_REGWEN
                    reads back the written value, and BASE reads the value
                    written before it both after that write and after a
                    following BASE write (``secure_dma.rdl:149-150``).
                    Control: RANGE_REGWEN reads 0x6 before the write, a
                    BASE write after the same cold reset and before it
                    lands, and BASE before the later write differs from
                    the value written.
  CHK-DMA-SIZE-EDGE one copy of a drawn size 2 bytes past a multiple of 4 at
                    width encoding 2, from a cold reset with the destination
                    and both guards filled with the sentinel byte (no source
                    byte takes it): the bytes that differ from the sentinel
                    are exactly the ``size`` bytes from DST_ADDR_LO (the first
                    at offset 0, the last at ``size - 1``, none in a guard) and
                    they equal the first ``size`` source bytes.
                    TOTAL_DATA_SIZE is the "Total size (in bytes) of the data
                    to be transferred" and transactions of the width are
                    issued "until TOTAL_DATA_SIZE bytes have been transferred"
                    (``secure_dma.rdl:172``, ``:199``). The copy ends inside
                    the STATUS poll bound with DONE=1 and ERROR=0: DONE is
                    "Configured DMA operation is complete", ERROR is "Error
                    occurred during the operation" and SIZE_ERROR does not list
                    a tail (``secure_dma.rdl:301-302``, ``:315-316``, ``:353``;
                    OpenTitan DMA ``programmers_guide.md:34``;
                    ``sep-programming.adoc:764-768``). ERROR_CODE, the AW and W
                    counts and the last WSTRB have no stated value and are
                    logged on ``INFO-DMA-SIZE-EDGE chk=CHK-DMA-SIZE-EDGE``.
  CHK-DMA-SIZE-EDGE-HASH then, from a cold reset, a SHA-256 run of the same
                    size: the run ends inside the STATUS poll bound with DONE=1
                    and ERROR=0 (same sources), SHA2_DIGEST_VALID reads 1 and
                    the digest words equal the SHA-256 (FIPS 180-4, Python
                    ``hashlib``) of the first ``size`` source bytes, read at
                    DIGEST_SWAP 0 (``secure_dma.rdl:228-229``); the message is
                    TOTAL_DATA_SIZE bytes (``secure_dma.rdl:172``). Control
                    (``CTRL-DMA-SIZE-EDGE-HASH``, else CTRL-MISSING): the
                    digest words before the GO differ from the golden.
                    ERROR_CODE and whether the digest equals the SHA-256 of the
                    size rounded up to whole words are logged on
                    ``INFO-DMA-SIZE-EDGE chk=CHK-DMA-SIZE-EDGE-HASH``.
  CHK-DMA-TOTAL-MAX directed cases per TRANSFER_WIDTH encoding, an ASID 0x7
                    copy with 16-byte chunks from a cold reset: with TOTAL_DATA_SIZE at 2^32
                    minus the bytes per transaction the first chunk ends with
                    CHUNK_DONE=1, ERROR=0, ERROR_CODE=0 and its AR, AW and W
                    beats; one byte more (widths 2 and 4) ends with
                    STATUS.ERROR=1, ERROR_CODE equal to SIZE_ERROR alone and no
                    beat (``secure_dma.rdl:176``, ``:353``). The same width-4
                    size with ASID 0xA on one side also leaves the enabled range
                    on the ASID 0x7 side, so ERROR_CODE equals SIZE_ERROR and
                    SRC_ADDR_ERROR (DST_ADDR_ERROR): the controller "reports all
                    detected errors" (OpenTitan DMA
                    ``programmers_guide.md:102-103``). Control
                    (CTRL-DMA-TOTAL-MAX, else CTRL-MISSING): the transfer
                    registers, BASE, LIMIT, RANGE_VALID and ADDR_SPACE_ID read
                    back before GO. A FAIL is raised at the end of the run.
  CHK-DMA-ASID-TIEOFF per L5 trial (side, ASID 0x9 or 0xA, SRAM or drawn
                    tied-side address): no DONE in the window. Controls: the ASID 0x7 copy shows DONE inside the
                    same window and copies the source, else CTRL-MISSING.
  CHK-DMA-TIEOFF-ABORT per L5 trial: after CONTROL.ABORT of the tied-off
                    start, a STATUS read inside ABORT_POLL_BOUND shows
                    ABORTED=1. Controls: a STATUS read just before the ABORT
                    of the tied-off start shows BUSY=1, DONE=0 and ABORTED=0;
                    the ABORT of the ASID 0x7 copy, BUSY and not DONE before
                    it, shows ABORTED=1 inside the same bound and DONE in no
                    read; else CTRL-MISSING.
  CHK-DMA-CFG-LOCK  per L5 trial with the SRAM address, after the control read of BUSY=1 and
                    CFG_REGWEN False and before the ABORT: each of the 35
                    CFG_REGWEN-protected words (``dma.hjson``,
                    ``regwen: "CFG_REGWEN"``: 13 registers and the 11 words
                    each of INTR_SRC_ADDR and INTR_SRC_WR_VAL) is read, written
                    with the complement of the value the copy programmed (or
                    of its reset value) and read back. CFG_REGWEN "Indicates
                    whether the configuration registers are locked because the
                    DMA controller is operating." and is False while busy
                    (``dma.hjson:351-353``). The 31 software-only words read
                    their pre-write value. SRC_ADDR_LO, SRC_ADDR_HI,
                    DST_ADDR_LO and DST_ADDR_HI are also written by hardware
                    (``hwaccess: "hrw"``), so for them the read-back differs
                    from the written complement; both values are on the line.
                    Controls (CTRL-DMA-CFG-LOCK-OPEN, else CTRL-MISSING): in
                    the same window an INTR_ENABLE write lands and is restored
                    ("The comportable registers ... are NOT locked during the
                    DMA operation", ``dma.hjson:355``); no pre-write read
                    equals its complement; STATUS.BUSY reads 1 and CFG_REGWEN
                    False after the writes (``leg=busy_after``); and once per seed, from a cold
                    reset with CFG_REGWEN True, every complement lands (each
                    of the four ADDR_SPACE_ID complements in turn).
  INFO-DMA-CFG-LOCK-RESP per L5 trial with the SRAM address: the write response of each refused
                    protected write, logged; no text states it.
  CHK-DMA-TIEOFF-BOTH shard 6, per both-tied start: from GO to the STATUS
                    read after the write of 1 to STATUS.ABORTED, which holds
                    the window and the abort, the status tap shows no DONE
                    rise and the DMA master tap no AR, AW or W beat; a STATUS
                    read inside
                    ABORT_POLL_BOUND after CONTROL.ABORT shows ABORTED=1, a
                    write of 1 to STATUS.ABORTED reads back ABORTED=0
                    (``secure_dma.rdl`` STATUS.ABORTED, woclr), and every
                    destination and guard word holds the sentinel. Controls
                    (CTRL-DMA-TIEOFF-BOTH, else CTRL-MISSING): the ASID 0x7
                    copy from a cold reset raises DONE on the status tap
                    with no ERROR, copies the source with AR, AW and W beats
                    on the DMA master tap, and sets the window; per start,
                    ADDR_SPACE_ID reads back the value written, and the
                    addresses, CHUNK_DATA_SIZE and the range read back with
                    each side on a tied ASID, both addresses
                    inside the range and both ADDR_HI 0 (the line logs the
                    terms of both range checks against 1,0,0), and a STATUS
                    read just before the ABORT shows BUSY=1, DONE=0 and
                    ABORTED=0. ``+sep_neg_dma_tieoff_both`` writes
                    ADDR_SPACE_ID 0x77 instead, so the check fails.
  INFO-DMA-TIEOFF-BOTH per both-tied start: the ERROR rises on the status
                    tap, ERROR_CODE and BUSY after the ABORT, logged; no text
                    states which ERROR_CODE bit, if any, a tied-off address
                    space sets.
  CHK-DMA-HASH-SLOW-B shard 6, per run of the slow-response leg: the status
                    tap shows DONE or ERROR rise inside SLOW_B_END_BOUND
                    clocks; STATUS reads DONE=1 and ERROR=0, ERROR_CODE 0,
                    SHA2_DIGEST_VALID 1 and the digest words equal the
                    SHA-256 (FIPS 180-4, Python ``hashlib``) of the source
                    words, read at DIGEST_SWAP 0 (``secure_dma.rdl:228-229``);
                    the DMA master tap shows one AW per word at the
                    destination address plus 4k, and each W beat strobes the
                    four lanes of its address alone, with data equal to the
                    source word (the copy runs along with the hash,
                    ``programmers_guide.md:89``);
                    after a write of 1 to STATUS.DONE, DONE reads 0
                    (``secure_dma.rdl`` STATUS.DONE, woclr). Control
                    (CTRL-DMA-HASH-SLOW-B, else CTRL-MISSING): the digest
                    before GO differs from the golden. ``+sep_neg_dma_hash_slow_b``
                    complements source word 16 after the golden, so the check
                    fails.
  CTRL-DMA-HASH-SLOW-B-AIM the late runs agree on both clock counts and held
                    after exactly 16 write responses; the free run's next read
                    comes later after its response than in the late runs; an
                    aimed run's response is on the engine clock and its next
                    read follows by the late-run count; the run released a
                    clock earlier has its response one clock before the
                    engine clock and its next read one clock later than the
                    late-run count; else CTRL-MISSING. The line ``timeout=``
                    of CHK-DMA-HASH-SLOW-B names a wait that expired. The
                    clocks of each run are on ``INFO-DMA-HASH-SLOW-B``.
"""

from __future__ import annotations

from itertools import combinations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import BitWatchTimeout, SepBitWatch
from env.sep_dma_model import BUS_BYTES, draw_source_words
from env.sep_dma_tap import DmaTapMark, SepDmaTap, SepDmaWdataSampler
from env.sep_fabric_tap import SepFabricTap, TapMark
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_open_value_leg_pass,
)
from env.sep_field_compare import field_compare
from env.sep_hmac_golden import digest_words, sha2_bytes
from env.sep_lcc_golden import LC_PROD
from env.sep_seeded_rng import SepSeededRng
from env.sep_shard import sep_shard
from env.sep_spec_tables import agg_from_pic
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL, sym
from seq_lib.sep_dma_ops import (
    _D,
    CFG_REGWEN,
    CHUNK_DATA_SIZE,
    CONTROL,
    DST_ADDR_LO,
    ERROR_CODE,
    ERROR_CODE_MASK,
    INTR_CHUNK_DONE,
    INTR_DONE,
    INTR_ENABLE,
    INTR_ERROR,
    INTR_STATE,
    OP_COPY,
    OP_SHA256,
    OP_SHA384,
    OP_SHA512,
    OP_ZERO,
    RANGE_BASE,
    RANGE_LIMIT,
    RANGE_REGWEN,
    RANGE_VALID,
    ST_ABORTED,
    ST_CHUNK_DONE,
    ST_DONE,
    ST_ERROR,
    STATUS,
    TOTAL_DATA_SIZE,
    TRANSFER_WIDTH,
    DmaStatus,
    SepDmaOps,
    SepMemWords,
    asid_word,
    control_word,
    dma_asid_codes,
    transfer_width_word,
)
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank

TEST = "sep_dma_irq_error_lock_rand_test"

# SEP SRAM (generated memory map): the DMA enabled range and the home of every buffer.
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
SRAM_LIMIT = SRAM_BASE + SRAM_SIZE - 1

EVENTS = ("done", "chunk", "error")
EVENT_BIT = {
    "done": _D.field_lsb("INTR_ENABLE", "dma_done"),
    "chunk": _D.field_lsb("INTR_ENABLE", "dma_chunk_done"),
    "error": _D.field_lsb("INTR_ENABLE", "dma_error"),
}
INTR_EN_ALL = _D.mask32("INTR_ENABLE")
L2_KINDS = ("total", "chunk", "both", "hash_w0", "hash_w1")
OUTSIDE_CASES = (("src", "below"), ("src", "above"), ("dst", "below"), ("dst", "above"))

MAX_BYTES = 1024  # largest L1/L2 transfer
POST_WAIT = 200  # clocks of line sampling after DONE or ERROR
ERR_POLL_BOUND = 200  # STATUS reads in a wait for ERROR
BUSY_RISE_BOUND = 2_000
POLL_PER_KIB = 1_500

SIZE_ERR_MASK = _D.field_mask("ERROR_CODE", "size_error")
OPCODE_ERR_MASK = _D.field_mask("ERROR_CODE", "opcode_error")
ASID_ERR_MASK = _D.field_mask("ERROR_CODE", "asid_error")
# Configuration-error kinds, each with its legal control run:
#   copy_w3  TRANSFER_WIDTH encoding 3 (dma.hjson TRANSFER_WIDTH, "the value 3
#            ... represents an invalid configuration that leads to an error";
#            ERROR_CODE.SIZE_ERROR "TRANSFER_WIDTH encodes an invalid value");
#            control: encoding 2.
#   opc      CONTROL.OPCODE outside the opcode enum (dma.hjson CONTROL.opcode,
#            values 0 to 4; ERROR_CODE.OPCODE_ERROR "Opcode is invalid");
#            control: COPY.
#   asid     a reserved source or destination ASID (registers.md
#            ADDR_SPACE_ID, "Other values are reserved"; ERROR_CODE.ASID_ERROR
#            "The source or destination ASID contains an invalid value");
#            control: OT_ADDR.
#   align    DST_ADDR_LO not aligned to the 4-byte transfer width, source
#            aligned (secure_dma.rdl DST_ADDR_LO "Must be aligned to the
#            transfer width. Source and destination address must have the
#            same alignment"; SRC_ADDR_LO states only the width rule, which
#            the source meets; ERROR_CODE.DST_ADDR_ERROR "Destination address
#            is invalid"; programmers_guide.md "Error Condition": the
#            controller checks the configuration before starting a transfer
#            and reports the errors in ERROR_CODE); control: an aligned
#            destination.
CFG_ERR_KINDS = ("copy_w3", "opc", "asid", "align")
CFG_ERR_CHK = {
    "copy_w3": "CHK-DMA-SIZE-ERR",
    "opc": "CHK-DMA-OPCODE-ERR",
    "asid": "CHK-DMA-ASID-ERR",
    "align": "CHK-DMA-ALIGN-ERR",
}
# Width-1 copy with the source on a 4-byte boundary and the destination off it;
# its draws come from their own stream, so the draws above keep their seed mapping.
ALIGN_SALT = 0x414C_4D53
ERR_W0_SALT = 0x4552_5730
# Complement trials of L3, L4 and L5; their own stream, for the same reason.
COMP_SALT = 0x434F_4D50
ALIGN_WIDTH_ENC = 0
# Opcodes above the enum, 5 left to the zero-fill leaf; ASIDs other than OT/SOC/SYS.
OPC_INVALID = range(6, _D.field_mask("CONTROL", "opcode") + 1)
ASID_ALL = _D.field_mask("ADDR_SPACE_ID", "src_asid") >> _D.field_lsb("ADDR_SPACE_ID", "src_asid")
SRC_ERR_MASK = _D.field_mask("ERROR_CODE", "src_addr_error")
DST_ERR_MASK = _D.field_mask("ERROR_CODE", "dst_addr_error")
BUS_ERR_MASK = _D.field_mask("ERROR_CODE", "bus_error")
# Two-fault starts: every pair of four independent configuration faults, each
# named as the run that grades its bit alone (``total`` is the L2
# TOTAL_DATA_SIZE 0 kind, graded in shard 1; the pairs and the other three
# single-fault runs are in shard 2). ``total`` comes last, so the first fault
# of a pair always has a configuration-error copy size.
MULTI_ERR_BIT = {
    "opc": OPCODE_ERR_MASK,
    "asid": ASID_ERR_MASK,
    "align": DST_ERR_MASK,
    "total": SIZE_ERR_MASK,
}
MULTI_ERR_PAIRS = tuple(combinations(MULTI_ERR_BIT, 2))
# A source in the AXI extension aperture outside the eFuse shim CSR window: it
# leaves SEP on the extension port (fabric.adoc, SEP output fabric), which the
# bench ties to DECERR (port_table.adoc, axi_extension_axi_resp_i).
EXT_SRC = sym("SEP_EXTERNAL_XIP_REGION_MEM_BASE_ADDR")
EVENT_INTR = {"done": INTR_DONE, "chunk": INTR_CHUNK_DONE, "error": INTR_ERROR}
WIDTH_MASK = _D.field_mask("TRANSFER_WIDTH", "transaction_width")
REGWEN_MASK = _D.field_mask("RANGE_REGWEN", "regwen")
_REGWEN_LSB = _D.field_lsb("RANGE_REGWEN", "regwen")
_REGWEN_ALL = REGWEN_MASK >> _REGWEN_LSB
# RANGE_REGWEN is MuBi4 with reset True; False is its bitwise complement.
REGWEN_TRUE = (_D.reset32("RANGE_REGWEN") & REGWEN_MASK) >> _REGWEN_LSB
REGWEN_FALSE = ~REGWEN_TRUE & _REGWEN_ALL
UNLOCK_VALUES = (REGWEN_TRUE, _REGWEN_ALL, REGWEN_FALSE, 0)
# L3 far ranges: the BASE bits that the two far ranges draw and then complement;
# _far_ranges keeps each drawn range outside the SEP SRAM.
FAR_BASE_MASK = (0xFFF << 18) | (1 << 14)
RANGE_BASE_RESET = _D.reset32("ENABLED_MEMORY_RANGE_BASE")
ADDR_HI_ALL = _D.mask32("SRC_ADDR_HI")
HI_SIDES = ("src", "dst")
VALID_MASK = _D.field_mask("RANGE_VALID", "range_valid")
_VALID_LSB = _D.field_lsb("RANGE_VALID", "range_valid")
# Release trials: event -> (STATUS bit written 1, INTR_STATE bit, PIC source line).
RELEASE_EVENTS = {
    "done": (ST_DONE, INTR_DONE, "src9"),
    "chunk": (ST_CHUNK_DONE, INTR_CHUNK_DONE, "src10"),
}
# L5: tied-off address spaces SOC_ADDR and SYS_ADDR (dma.hjson, ADDR_SPACE_ID enum).
_ASID_CODES = dma_asid_codes()
ASID_OT = _ASID_CODES["OT_ADDR"]
ASID_SYS = _ASID_CODES["SYS_ADDR"]
ASID_CTN = _ASID_CODES["SOC_ADDR"]
# ADDR_SPACE_ID with OT_ADDR on both sides.
ASID_SEP = asid_word(ASID_OT, ASID_OT)
ASID_TIEOFF = (("src", ASID_SYS), ("src", ASID_CTN), ("dst", ASID_SYS), ("dst", ASID_CTN))
# L5 tied-side address trials of each tied ASID: (side, address, first source
# word complemented). ``a`` is the drawn address A and ``not_a`` its aligned
# complement. CTN carries reads and writes on one address; SYS carries them on
# separate address vectors, so its read side also takes the complement.
L5_ADDR_TRIALS = {
    ASID_SYS: (
        ("src", "a", False),
        ("src", "not_a", False),
        ("dst", "not_a", False),
        ("dst", "a", True),
    ),
    ASID_CTN: (("src", "a", False), ("dst", "not_a", False), ("dst", "a", True)),
}
ASID_VALID = (ASID_OT, *sorted({v for _side, v in ASID_TIEOFF}))
ABORT_POLL_BOUND = 200  # STATUS reads in the wait for ABORTED (L5); its control meets it
CLR_IDLE_POLL_BOUND = 200  # STATUS reads in the wait for BUSY=0 after the ERROR clear
HASH_OPS = (OP_SHA256, OP_SHA384, OP_SHA512)
VALID_POLL_BOUND = 200  # STATUS reads in a wait for SHA2_DIGEST_VALID
IRQ_SETTLE = 8  # clocks before a PIC source level is sampled
IRQ_LEVEL_BOUND = 8  # clocks a wait for an expected PIC source level may take
ALL_ONES = 0xFFFF_FFFF
INTR_TEST = _D.addr("INTR_TEST")
# CFG_REGWEN.REGWEN is MuBi4 with reset True; False is its bitwise complement.
CFG_REGWEN_MASK = _D.field_mask("CFG_REGWEN", "regwen")
_CFG_REGWEN_LSB = _D.field_lsb("CFG_REGWEN", "regwen")
CFG_REGWEN_TRUE = (_D.reset32("CFG_REGWEN") & CFG_REGWEN_MASK) >> _CFG_REGWEN_LSB
CFG_REGWEN_FALSE = ~CFG_REGWEN_TRUE & (CFG_REGWEN_MASK >> _CFG_REGWEN_LSB)
# CFG_REGWEN-protected registers (dma.hjson, ``regwen: "CFG_REGWEN"``) as
# (name, address, writable mask, reset): 13 registers and one INTR_SRC_ADDR and
# one INTR_SRC_WR_VAL word per clear source. The four address registers are
# also written by hardware (dma.hjson ``hwaccess: "hrw"``; secure_dma.rdl
# ``hw = rw``), so no text fixes their value while BUSY.
_CLR_SRC = _D.field_mask("CLEAR_INTR_SRC", "source") >> _D.field_lsb("CLEAR_INTR_SRC", "source")
N_CLEAR_SRC = _CLR_SRC.bit_length()
CFG_LOCK_HRW = ("SRC_ADDR_LO", "SRC_ADDR_HI", "DST_ADDR_LO", "DST_ADDR_HI")
CFG_LOCK_WORDS = tuple(
    (n, _D.addr(n), _D.mask32(n), _D.reset32(n))
    for n in (
        *CFG_LOCK_HRW,
        "ADDR_SPACE_ID",
        "TOTAL_DATA_SIZE",
        "CHUNK_DATA_SIZE",
        "TRANSFER_WIDTH",
        "SRC_CONFIG",
        "DST_CONFIG",
        "HANDSHAKE_INTR_ENABLE",
        "CLEAR_INTR_SRC",
        "CLEAR_INTR_BUS",
    )
) + tuple(
    (
        f"{m}_{i}",
        sym(f"SECURE_DMA_{m}_0_{i}__REG_ADDR"),
        _D.mask32(f"{m}_0"),
        _D.reset_raw(f"{m}_0"),
    )
    for m in ("INTR_SRC_ADDR", "INTR_SRC_WR_VAL")
    for i in range(N_CLEAR_SRC)
)
# INTR_TEST release: event -> (INTR_TEST bit, STATUS bit, INTR_STATE bit, PIC source).
TEST_EVENTS = {
    "done": (_D.field_mask("INTR_TEST", "dma_done"), ST_DONE, INTR_DONE, "src9"),
    "chunk": (
        _D.field_mask("INTR_TEST", "dma_chunk_done"),
        ST_CHUNK_DONE,
        INTR_CHUNK_DONE,
        "src10",
    ),
    "error": (_D.field_mask("INTR_TEST", "dma_error"), ST_ERROR, INTR_ERROR, "src11"),
}
# STATUS writes that leave the write-one-to-clear ERROR bit at 0 (CHK-DMA-ERR-W0).
ERR_W0_VALUES = (0, ST_DONE | ST_ABORTED | ST_CHUNK_DONE)
RELEASE_STEPS = ("status_w1c", "intr_test_0", "none")
# Starts between ASID 0x7 and the tied-off 0xA with the range at or one byte
# inside an end of the ASID 0x7 buffer: (name, opcode, chunks, increment, wrap,
# BASE offset from the first byte, LIMIT offset from the last byte, refused). The
# second chunk of NEXT_CHUNK_CASE is graded.
NEXT_CHUNK_CASE = "next_chunk_in_range"
RANGE_EDGE_CASES = (
    ("ends_at_limit", OP_COPY, 1, True, False, 0, 0, False),
    ("starts_below_base", OP_COPY, 1, True, False, 1, 0, True),
    ("first_chunk_past_limit", OP_COPY, 1, True, False, 0, -1, True),
    ("later_chunk_past_limit", OP_COPY, 2, True, False, 0, -1, True),
    ("wrapped_chunk_in_range", OP_COPY, 2, True, True, 0, -1, False),
    ("fixed_ends_at_limit", OP_COPY, 2, False, False, 0, 0, False),
    ("fixed_past_limit", OP_COPY, 2, False, False, 0, -1, True),
    ("zero_fill_past_limit", OP_ZERO, 2, True, False, 0, -1, True),
    (NEXT_CHUNK_CASE, OP_COPY, 2, True, False, 0, 0, False),
)
# TOTAL_DATA_SIZE at and one above its maximum: (TRANSFER_WIDTH encoding, size,
# ADDR_SPACE_ID, ERROR_CODE). The oversize buffer of a lone ASID 0x7 side also
# leaves the enabled range, so that side adds its address error.
TOTAL_MAX_CASES = (
    (0, 2**32 - 1, ASID_SEP, 0),
    (1, 2**32 - 2, ASID_SEP, 0),
    (1, 2**32 - 1, ASID_SEP, SIZE_ERR_MASK),
    (2, 2**32 - 4, ASID_SEP, 0),
    (2, 2**32 - 3, ASID_SEP, SIZE_ERR_MASK),
    (2, 2**32 - 3, asid_word(ASID_OT, ASID_CTN), SIZE_ERR_MASK | SRC_ERR_MASK),
    (2, 2**32 - 3, asid_word(ASID_CTN, ASID_OT), SIZE_ERR_MASK | DST_ERR_MASK),
)
TOTAL_MAX_CHUNK = 16
# Both-tied starts (shard 6): (SRC_ASID, DST_ASID) with no ASID 0x7 side, each
# address on the SEP SRAM inside the enabled range.
TIEOFF_BOTH = ((ASID_CTN, ASID_SYS), (ASID_SYS, ASID_CTN))
_ASID_SRC_MASK = _D.field_mask("ADDR_SPACE_ID", "src_asid")
_ASID_SRC_LSB = _D.field_lsb("ADDR_SPACE_ID", "src_asid")
_ASID_DST_MASK = _D.field_mask("ADDR_SPACE_ID", "dst_asid")
_ASID_DST_LSB = _D.field_lsb("ADDR_SPACE_ID", "dst_asid")
NEG_TIEOFF_BOTH = "sep_neg_dma_tieoff_both"
# The no-DONE window of a both-tied start is this many times the clocks from the
# GO write to the DONE rise of its ASID 0x7 control copy, on the status tap.
TIEOFF_WINDOW_MULT = 4
TIEOFF_CTL_BOUND = 100_000  # clocks for the control copy to raise DONE
# Slow write response of an inline SHA-256 copy (shard 6). The copy goes from
# the SEP SRAM to a window of the outbound responder; the pair of outbound
# filter entries admits it at either AxPROT[1]. The window is inside the SMU
# aperture at its reset value, away from the console and verdict words of
# tb/sep_outbound_mbx.sv.
SMU_BASE = SEP_CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR")
OUT_WIN_LO = SMU_BASE + 0x0001_0000
OUT_WIN_SIZE = 0x1_0000
OUT_PAIR = (2, 3)
# A SHA-256 message block is 512 bits, 16 words (FIPS 180-4 5.2.1). Word 16 is the
# first word of the second block; word 17 is read after its write response.
SLOW_B_WORD = 16
SLOW_B_WORDS = SLOW_B_WORD + 2
SLOW_B_BYTES = 4 * SLOW_B_WORDS
# Release offsets of the two late runs, in clocks after the AW of word 16.
SLOW_B_LATE = (600, 1200)
SLOW_B_AIM_TRIES = 4
# Late runs, the free run, the aimed runs and one run a clock before the engine clock.
SLOW_B_RUNS = len(SLOW_B_LATE) + 1 + SLOW_B_AIM_TRIES + 1
SLOW_B_STEP_BOUND = 20_000  # clocks in each wait of the hold driver
SLOW_B_END_BOUND = 20_000  # clocks from GO to the DONE or ERROR rise on the status tap
SLOW_B_SALT = 0x534C_4F42
# First word of the verdict pair of tb/sep_outbound_mbx.sv (Magic0); no source
# word takes it, so the copy never writes a verdict pair to the responder.
OUTBOUND_MAGIC0 = 0xA5A5_5A5A
NEG_SLOW_B = "sep_neg_dma_hash_slow_b"


# Shards (env/sep_shard.py): 1 = L1, the L2 size-error kinds and the maximum size,
# 2 = the rest of L2, 3 = L3 and L4, 4 = L5, 5 = the STATUS writes with ERROR 0 in
# the error state, 6 = the range-edge starts, the both-tied starts and the slow
# write response of an inline hash.
SHARD_EVIDENCE = {
    1: (
        "CHK-DMA-IRQ",
        "CHK-DMA-IRQ-SINGLE",
        "CHK-DMA-INTR-STATE-UNGATED",
        "CHK-DMA-SIZE-ERR",
        "CHK-DMA-INTR-RELEASE",
        "CHK-DMA-INTR-RO",
        "CHK-DMA-RO-HOLD",
        "CHK-DMA-REGWEN-CLR",
        "CHK-DMA-TOTAL-MAX",
    ),
    2: (
        "CHK-DMA-SIZE-ERR",
        "CHK-DMA-OPCODE-ERR",
        "CHK-DMA-ASID-ERR",
        "CHK-DMA-ALIGN-ERR",
        "CHK-DMA-ERR-MULTI",
        "CHK-DMA-INTR-RELEASE",
        "CHK-DMA-SIZE-EDGE",
        "CHK-DMA-SIZE-EDGE-HASH",
    ),
    3: (
        "CHK-DMA-LOCK",
        "CHK-DMA-LOCK-READBACK",
        "CHK-DMA-REGWEN-NONMUBI",
        "CHK-DMA-RANGE-OUT",
    ),
    4: (
        "CHK-DMA-ASID-TIEOFF",
        "CHK-DMA-TIEOFF-ABORT",
        "CHK-DMA-CFG-LOCK",
    ),
    5: ("CHK-DMA-ERR-W0",),
    6: ("CHK-DMA-RANGE-EDGE", "CHK-DMA-TIEOFF-BOTH", "CHK-DMA-HASH-SLOW-B"),
}


def _word(b: int) -> int:
    return b * 0x0101_0101


def _bits(v: int | None) -> str:
    return "-" if v is None else str(v)


def irq_model(event: str, en: int) -> tuple[int | None, int | None, int | None]:
    """Expected (src9, src10, src11); None is a logged, ungraded line."""
    d, c, e = ((en >> EVENT_BIT[k]) & 1 for k in EVENTS)
    if event == "done":
        return d, 0, 0
    if event == "chunk":
        return d, c, 0
    return (None if d else 0), (None if c else 0), e


class _Cfg:
    """Seed-drawn plan of the leaf; drawn in full on every simulator."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        # L1 enable values and trial order.
        self.trials: list[tuple[str, int]] = []
        for ev in EVENTS:
            b = 1 << EVENT_BIT[ev]
            self.trials.append((ev, rng.choice([v for v in range(INTR_EN_ALL + 1) if not v & b])))
            self.trials.append((ev, rng.choice([v for v in range(INTR_EN_ALL + 1) if v & b])))
        rng.shuffle(self.trials)
        self.single = 4 * rng.randrange(4, MAX_BYTES // 4 + 1)
        self.mc_chunk = 4 * rng.randrange(4, 65)
        self.mc_n = rng.randrange(2, MAX_BYTES // self.mc_chunk + 1)
        self.zero_chunk = 4 * rng.randrange(1, 65)
        # L2 sizes: legal size of each kind, and the size of its recovery copy.
        self.l2_size = {k: 4 * rng.randrange(4, MAX_BYTES // 4 + 1) for k in L2_KINDS}
        self.l2_rec = {k: 4 * rng.randrange(4, MAX_BYTES // 4 + 1) for k in L2_KINDS}
        # Buffers for L1 and L2: two slots of MAX_BYTES with guards, drawn order and gap.
        self.guard = 4 * rng.randrange(1, 17)
        self.src, self.dst = self._place(rng, MAX_BYTES)
        self.sentinel = rng.randrange(256)
        self.words = draw_source_words(rng, MAX_BYTES // 4, self.sentinel)
        # L3.
        self.out_side, self.out_dir = rng.choice(OUTSIDE_CASES)
        self.l3_size = 4 * rng.randrange(4, 257)
        self.l3_src_first = bool(rng.getrandbits(1))
        self.out_dist = 4 * rng.randrange(1, 1025)
        self.out_off = 4 * rng.randrange(0, 0x4000)
        self.lock_vals = [self._range_pair(rng)]
        while len(self.lock_vals) < 12:
            nb, nl = self._range_pair(rng)
            if nb != self.lock_vals[0][0] and nl != self.lock_vals[0][1]:
                self.lock_vals.append((nb, nl))
        self.orders = {}
        for ctx in ("idle", "after_error"):
            o = list(UNLOCK_VALUES)
            rng.shuffle(o)
            self.orders[ctx] = o
        # L4.
        self.hi_size = 4 * rng.randrange(4, MAX_BYTES // 4 + 1)
        self.addr_hi = {s: rng.randrange(1, ADDR_HI_ALL + 1) for s in HI_SIDES}
        # L3 after_error: BASE and LIMIT written after the size error, before the
        # lock. Each differs from the pre-error pair and from every later attempt.
        taken = [(SRAM_BASE, SRAM_LIMIT)] + self.lock_vals[6:]
        self.post_err = self._range_pair(rng)
        while any(self.post_err[0] == b or self.post_err[1] == lim for b, lim in taken):
            self.post_err = self._range_pair(rng)
        # A first RANGE_REGWEN write that is neither MuBi4 value, and a copy
        # whose size is 2 bytes past a whole number of 4-byte beats.
        self.nonmubi = rng.choice(
            [v for v in range(_REGWEN_ALL + 1) if v not in (REGWEN_TRUE, REGWEN_FALSE)]
        )
        self.edge_size = 4 * rng.randrange(4, MAX_BYTES // 4) + 2
        # Configuration-error kinds: size, invalid opcode, reserved ASID and side.
        self.cfg_err_size = {k: 4 * rng.randrange(4, MAX_BYTES // 4 + 1) for k in CFG_ERR_KINDS}
        self.bad_opcode = rng.choice(list(OPC_INVALID))
        self.bad_asid = rng.choice([v for v in range(ASID_ALL + 1) if v not in ASID_VALID])
        self.bad_asid_side = rng.choice(HI_SIDES)
        arng = SepSeededRng(seed ^ ALIGN_SALT)
        self.align_dst_off = arng.randrange(1, 4)
        self.align_size = 4 * arng.randrange(4, MAX_BYTES // 4)
        self.hash_op = {k: arng.choice(HASH_OPS) for k in L2_KINDS if k.startswith("hash")}
        self.test_order = {}
        for ev in TEST_EVENTS:
            o = list(RELEASE_STEPS)
            arng.shuffle(o)
            self.test_order[ev] = tuple(o)
        # The one L2 kind that writes STATUS with ERROR 0 in the error state (CHK-DMA-ERR-W0).
        self.err_w0_kind = SepSeededRng(seed ^ ERR_W0_SALT).choice(L2_KINDS)
        crng = SepSeededRng(seed ^ COMP_SALT)
        # L4: a second ADDR_HI per side, the complement of the first, so every
        # bit takes both values; a fresh value below bit 31 if the complement is 0.
        self.addr_hi2 = {}
        for s in HI_SIDES:
            fresh = crng.randrange(1, 1 << 31)
            self.addr_hi2[s] = (~self.addr_hi[s] & ADDR_HI_ALL) or fresh
        self.far_ranges = self._far_ranges(crng)
        # L5: the tied-side address A of each tied ASID and its ADDR_HI; CTN is a
        # 32-bit space, so its ADDR_HI is 0.
        self.tied = {}
        for asid in (ASID_SYS, ASID_CTN):
            a = crng.getrandbits(32) & ~3
            self.tied[asid] = (a, crng.randrange(1, ADDR_HI_ALL + 1) if asid == ASID_SYS else 0)
        # Slow write response: the 17 shared words, one last word per run, so
        # each run has its own digest, and the destination in the outbound window.
        srng = SepSeededRng(seed ^ SLOW_B_SALT)
        pool = [
            w
            for w in draw_source_words(srng, SLOW_B_WORDS - 1 + SLOW_B_RUNS + 1, self.sentinel)
            if w != OUTBOUND_MAGIC0
        ]
        self.slow_b_words = pool[: SLOW_B_WORDS - 1]
        self.slow_b_last = pool[SLOW_B_WORDS - 1 : SLOW_B_WORDS - 1 + SLOW_B_RUNS]
        self.slow_b_dst = OUT_WIN_LO + 4 * srng.randrange((OUT_WIN_SIZE - SLOW_B_BYTES) // 4 + 1)

    def _place(self, rng, size: int) -> tuple[int, int]:
        span = size + 2 * self.guard
        gap = 4 * rng.randrange(0, 1025)
        start = 4 * rng.randrange(0, (SRAM_SIZE - 2 * span - gap) // 4 + 1)
        lo = SRAM_BASE + start + self.guard
        hi = lo + span + gap
        return (lo, hi) if rng.getrandbits(1) else (hi, lo)

    @staticmethod
    def _range_pair(rng) -> tuple[int, int]:
        """A non-reset (BASE, LIMIT) pair inside the SEP SRAM, BASE below LIMIT."""
        base = SRAM_BASE + 4 * rng.randrange(1, SRAM_SIZE // 8)
        limit = base + 4 * rng.randrange(1, SRAM_SIZE // 8) - 1
        return base, limit

    @staticmethod
    def _far_ranges(rng) -> tuple[tuple[int, int], ...]:
        """Two (BASE, LIMIT) pairs outside the SEP SRAM whose FAR_BASE_MASK bits complement.

        Every other BASE bit is 0, LIMIT is above BASE inside its 256 KiB block,
        and neither BASE is the reset value, so the read-back shows each write.
        """
        while True:
            base = rng.getrandbits(32) & FAR_BASE_MASK
            span = 4 * rng.randrange(1, 0x1001)
            pairs = tuple((b, b + span - 1) for b in (base, base ^ FAR_BASE_MASK))
            if all(
                b != RANGE_BASE_RESET and (lim < SRAM_BASE or b > SRAM_LIMIT) for b, lim in pairs
            ):
                return pairs

    def l5_addr(self, asid: int, which: str) -> tuple[int, int]:
        """(address, ADDR_HI) of the tied side: A and its ADDR_HI, or their complements."""
        a, hi = self.tied[asid]
        if which == "a":
            return a, hi
        return ~a & ALL_ONES & ~3, (~hi & ADDR_HI_ALL) if hi else 0

    def draw_line(self) -> str:
        return (
            f"seed={self.seed} trials="
            + ",".join(f"{e}:0x{v:x}" for e, v in self.trials)
            + f" single={self.single} mc_chunk={self.mc_chunk} mc_n={self.mc_n} "
            f"zero_chunk={self.zero_chunk} src=0x{self.src:08x} dst=0x{self.dst:08x} "
            f"guard={self.guard} sentinel=0x{self.sentinel:02x} "
            + " ".join(f"l2_{k}={self.l2_size[k]}/{self.l2_rec[k]}" for k in L2_KINDS)
            + f" l3_case={self.out_side}_{self.out_dir} l3_size={self.l3_size} "
            f"l3_src_first={int(self.l3_src_first)} out_dist={self.out_dist} "
            f"orders="
            + ";".join(f"{c}:" + ",".join(f"0x{v:x}" for v in o) for c, o in self.orders.items())
            + f" l4_size={self.hi_size} "
            + " ".join(f"l4_{s}_hi=0x{self.addr_hi[s]:08x}" for s in HI_SIDES)
            + f" post_err=0x{self.post_err[0]:08x}/0x{self.post_err[1]:08x}"
            + f" nonmubi=0x{self.nonmubi:x} edge_size={self.edge_size} "
            + " ".join(f"cfgerr_{k}={self.cfg_err_size[k]}" for k in CFG_ERR_KINDS)
            + f" bad_opcode={self.bad_opcode} bad_asid={self.bad_asid_side}:0x{self.bad_asid:x}"
            + f" align_dst_off={self.align_dst_off} align_size={self.align_size} "
            + " ".join(f"{k}_opcode={v}" for k, v in self.hash_op.items())
            + " "
            + " ".join(f"test_order_{e}={','.join(o)}" for e, o in self.test_order.items())
            + f" err_w0_kind={self.err_w0_kind} "
            + " ".join(f"l4_{s}_hi2=0x{self.addr_hi2[s]:08x}" for s in HI_SIDES)
            + " far_ranges="
            + ",".join(f"0x{b:08x}/0x{lim:08x}" for b, lim in self.far_ranges)
            + " "
            + " ".join(f"l5_tied_0x{k:x}=0x{a:08x}/hi=0x{h:08x}" for k, (a, h) in self.tied.items())
            + f" slow_b_dst=0x{self.slow_b_dst:08x}"
        )


def regwen_after_write(old: int, written: int) -> int:
    """RANGE_REGWEN after a write, as ``secure_dma.rdl:149-151`` states it.

    A write from the reset value stores the written value; after that a write
    can only clear the bits that are 1 in True and set the bits that are 0 in
    True, so the field never returns to True before a reset.
    """
    if old == REGWEN_TRUE:
        return written
    return (old & written & REGWEN_TRUE) | ((old | written) & REGWEN_FALSE)


def range_terms(
    asid_w: int, src: int, dst: int, chunk: int, base: int, limit: int
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """The three terms of each enabled-range check of a start, from register values.

    Destination check: the source ASID is SOC_ADDR or SYS_ADDR, the destination
    ASID is OT_ADDR, the destination lies outside BASE..LIMIT or ends past
    LIMIT. Source check: the same with the sides swapped
    (``vendor/lowRISC/opentitan/upstream/hw/ip/dma/doc/theory_of_operation.md:296-308``,
    DMAC HW enforced security checks). The values place the stimulus, never an
    expected value.
    """
    s = (asid_w & _ASID_SRC_MASK) >> _ASID_SRC_LSB
    d = (asid_w & _ASID_DST_MASK) >> _ASID_DST_LSB
    tied = (ASID_SYS, ASID_CTN)

    def outside(a: int) -> int:
        return int(a < base or a + chunk - 1 > limit)

    return (
        (int(s in tied), int(d == ASID_OT), outside(dst)),
        (int(d in tied), int(s == ASID_OT), outside(src)),
    )


@pyuvm.test()
class sep_dma_irq_error_lock_rand_test(sep_base_test):
    """DMA interrupt enable gate, size errors with recovery, range lock."""

    required_evidence = (
        "CHK-DMA-IRQ",
        "CHK-DMA-IRQ-SINGLE",
        "CHK-DMA-INTR-STATE-UNGATED",
        "CHK-DMA-SIZE-ERR",
        "CHK-DMA-OPCODE-ERR",
        "CHK-DMA-ASID-ERR",
        "CHK-DMA-ALIGN-ERR",
        "CHK-DMA-ERR-MULTI",
        "CHK-DMA-INTR-RELEASE",
        "CHK-DMA-INTR-RO",
        "CHK-DMA-RO-HOLD",
        "CHK-DMA-ERR-W0",
        "CHK-DMA-REGWEN-CLR",
        "CHK-DMA-LOCK",
        "CHK-DMA-LOCK-READBACK",
        "CHK-DMA-REGWEN-NONMUBI",
        "CHK-DMA-RANGE-OUT",
        "CHK-DMA-RANGE-EDGE",
        "CHK-DMA-ASID-TIEOFF",
        "CHK-DMA-TIEOFF-ABORT",
        "CHK-DMA-CFG-LOCK",
        "CHK-DMA-SIZE-EDGE",
        "CHK-DMA-SIZE-EDGE-HASH",
        "CHK-DMA-TOTAL-MAX",
        "CHK-DMA-TIEOFF-BOTH",
        "CHK-DMA-HASH-SLOW-B",
    )

    # ---- helpers -----------------------------------------------------------
    def _pass(self, chk: str, line: str) -> None:
        self.logger.info("%s PASS seed=%d %s", chk, self.cfg_t.seed, line)
        self.n_checks += 1

    def _fail(self, chk: str, line: str) -> None:
        msg = f"{chk} FAIL seed={self.cfg_t.seed} {line}"
        self.logger.error(msg)
        raise AssertionError(msg)

    def _fail_at_end(self, chk: str, line: str) -> None:
        """Log a FAIL now and raise it at the end of ``run_scenario``."""
        msg = f"{chk} FAIL seed={self.cfg_t.seed} {line}"
        self.logger.error(msg)
        self.end_fails.append(msg)

    def _ctrl_missing(self, name: str, line: str) -> None:
        msg = f"CTRL-MISSING {name} seed={self.cfg_t.seed} {line}"
        self.logger.error(msg)
        raise AssertionError(msg)

    @staticmethod
    async def _reach_start() -> tuple[SepFabricTap, TapMark]:
        """A tap on the DMA register port, running, with a mark. No reset may follow before its check."""
        tap = SepFabricTap("PR-DMACSR").start()
        await ClockCycles(cocotb.top.clk_i, 1)
        return tap, tap.mark()

    async def _reach_check(
        self, reach: tuple[SepFabricTap, TapMark], chk: str, ctx: str, regs: list[int]
    ) -> None:
        """The writes since ``_reach_start`` arrived at the DMA register port, in order, and stop it."""
        tap, m = reach
        got = [None if a is None else a & 0xFFF for a in tap.addrs(m, "aw")]
        await tap.stop()
        want = [a & 0xFFF for a in regs]

        def fmt(offs: list) -> str:
            return ",".join("X" if o is None else f"0x{o:x}" for o in offs) or "-"

        line = f"chk={chk} {ctx} aw={len(got)}/{len(want)} got={fmt(got)} expect={fmt(want)}"
        if got != want:
            self._ctrl_missing("CTRL-DMA-WRITE-REACH", line)
        self.logger.info("CTRL-DMA-WRITE-REACH PASS seed=%d %s", self.cfg_t.seed, line)

    async def _sentinel_words(self, addr: int, n_words: int) -> int:
        """Words of the ``n_words`` at ``addr`` that hold the sentinel."""
        img = await self.mem.read(addr, n_words)
        return sum(1 for w in img if w == _word(self.cfg_t.sentinel))

    async def _cold_reset(self) -> None:
        close_graded_window(self.logger)
        await self.pulse_rst_ni()

    async def _base_config(self, n_src_words: int) -> None:
        """Range over the SEP SRAM, ASID, source words and a sentinel destination."""
        c = self.cfg_t
        await self.ops.program_range(SRAM_BASE, SRAM_LIMIT, valid=True)
        await self.ops.wr(_D.addr("ADDR_SPACE_ID"), ASID_SEP)
        await self.mem.fill(c.src, c.words[:n_src_words])
        await self._sentinel_dst()

    async def _sentinel_dst(self) -> None:
        c = self.cfg_t
        await self.mem.fill(c.dst - c.guard, [_word(c.sentinel)] * ((MAX_BYTES + 2 * c.guard) // 4))

    async def _poll_end(self, size: int) -> tuple[DmaStatus, bool]:
        """Read STATUS until DONE or ERROR, bounded by ``done_bound(size)`` reads."""
        st = None
        for _ in range(self.ops.done_bound(size)):
            st = await self.ops.read_status()
            if st.done or st.error:
                return st, True
        return st, False

    async def _wait_error(self, bound: int):
        """Read STATUS until ERROR=1; returns the last status and whether ERROR was seen."""
        st = None
        for _ in range(bound):
            st = await self.ops.read_status()
            if st.error:
                return st, True
        return st, False

    # ---- L1 ------------------------------------------------------------------
    async def _l1_trial(
        self, event: str, en: int
    ) -> tuple[tuple[int, int, int], int, tuple[int, str], int, DmaStatus, int]:
        """One L1 trial.

        Returns (lines, INTR_STATE at the end, (INTR_STATE of the event, where
        it was read), STATUS reads with CHUNK_DONE, last STATUS, INTR_ENABLE
        read after its write). The event read
        of the multi-chunk copy is taken at its first CHUNK_DONE stop, before
        the CHUNK_DONE W1C (``first_chunk_done``); when the copy ends without
        that stop, and for the other events, it is the read at the end (``end``).
        """
        c = self.cfg_t
        ops = self.ops
        await self._cold_reset()
        if event == "done":
            total, chunk = c.single, c.single
        elif event == "chunk":
            total, chunk = c.mc_chunk * c.mc_n, c.mc_chunk
        else:
            total, chunk = 0, c.zero_chunk
        await self._base_config(max(total, 4) // 4)
        open_graded_window(TEST, self.logger)
        await ops.wr(INTR_ENABLE, en)
        en_rd = await ops.rd(INTR_ENABLE)
        en_line = f"event={event} intr_en_written=0x{en:x} intr_en_read=0x{en_rd:x}"
        if en_rd != en & INTR_EN_ALL:
            self._ctrl_missing("CTRL-DMA-IRQ-EN", en_line)
        self.logger.info("CTRL-DMA-IRQ-EN seen seed=%d %s", c.seed, en_line)
        await ops.program_transfer(src=c.src, dst=c.dst, total=total, chunk=chunk)
        m = self.irq.mark()
        await ops.go(opcode=OP_COPY, initial=1)
        if event == "error":
            st, seen = await self._wait_error(ERR_POLL_BOUND)
            if not seen:
                self._fail(
                    "CHK-DMA-IRQ",
                    f"intr_en=0x{en:x} event=error zero-size trial: no ERROR in "
                    f"{ERR_POLL_BOUND} STATUS reads (last {st.fmt()})",
                )
            go_writes = 1
            chunk_reads = int(st.chunk_done)
            first_chunk = None
        else:
            at_chunk = event == "chunk"
            res = await ops.run_to_done(
                total,
                busy=self.busy,
                w1c_chunk_done=True,
                busy_bound=BUSY_RISE_BOUND,
                stop_on=lambda s: bool(
                    s.error or s.aborted or (at_chunk and s.chunk_done and not s.busy)
                ),
                tag=f" L1 {event}",
            )
            go_writes, statuses = res.go_writes, res.statuses
            at_stop = at_chunk and not (res.status.done or res.status.error or res.status.aborted)
            first_chunk = await ops.rd(INTR_STATE) if at_stop else None
            if at_stop:
                res = await ops.run_to_done(
                    total,
                    busy=self.busy,
                    w1c_chunk_done=True,
                    busy_bound=BUSY_RISE_BOUND,
                    tag=" L1 chunk rest",
                )
                go_writes += res.go_writes - 1
                statuses = statuses + res.statuses
            st = res.status
            chunk_reads = sum(s.chunk_done for s in statuses)
        await ClockCycles(cocotb.top.clk_i, POST_WAIT)
        lines = tuple(int(self.irq.any_high_since(m, b)) for b in ("src9", "src10", "src11"))
        istate = await ops.rd(INTR_STATE)
        ecode = await ops.rd(ERROR_CODE)
        close_graded_window(self.logger)
        self.logger.info(
            "INFO-L1-TRIAL LOG seed=%d event=%s intr_en=0x%x total=%d chunk=%d go_writes=%d "
            "src9=%d src10=%d src11=%d intr_state=0x%x intr_state_first_chunk=%s "
            "error_code=0x%x %s",
            c.seed,
            event,
            en,
            total,
            chunk,
            go_writes,
            *lines,
            istate,
            "-" if first_chunk is None else f"0x{first_chunk:x}",
            ecode,
            st.fmt(),
        )
        ev = (istate, "end") if first_chunk is None else (first_chunk, "first_chunk_done")
        return lines, istate, ev, chunk_reads, st, en_rd

    async def _leg_l1(self) -> None:
        c = self.cfg_t
        got: dict[tuple[str, int], tuple[int, int, int]] = {}
        ends: dict[tuple[str, int], DmaStatus] = {}
        single: dict[int, tuple[int, int]] = {}
        ev_state: dict[tuple[str, int], tuple[int, str]] = {}
        en_read: dict[tuple[str, int], int] = {}
        for event, en in c.trials:
            (
                got[(event, en)],
                istate,
                ev_state[(event, en)],
                chunk_reads,
                ends[(event, en)],
                en_read[(event, en)],
            ) = await self._l1_trial(event, en)
            if event == "done":
                single[en] = (istate, chunk_reads)
        for event, en in c.trials:
            twin_en = next(v for e, v in c.trials if e == event and v != en)
            a, b, z = got[(event, en)]
            twin = got[(event, twin_en)]
            exp = irq_model(event, en)
            st = ends[(event, en)]
            end_ok = st.error if event == "error" else st.done
            line = (
                f"intr_en=0x{en:x} intr_en_read=0x{en_read[(event, en)]:x} "
                f"event={event} src9={a} src10={b} src11={z} "
                f"expect={'/'.join(_bits(x) for x in exp)} twin={'/'.join(map(str, twin))} "
                f"done={st.done} error={st.error}"
            )
            bad = [g for g, x in zip((a, b, z), exp) if x is not None and g != x]
            if bad or not end_ok:
                self._fail("CHK-DMA-IRQ", line)
            self._pass("CHK-DMA-IRQ", line)
        self._grade_single(got, single)
        self._grade_ungated(got, ev_state)

    def _grade_ungated(
        self,
        got: dict[tuple[str, int], tuple[int, int, int]],
        ev_state: dict[tuple[str, int], tuple[int, str]],
    ) -> None:
        """INTR_STATE sets the bit of each event with its INTR_ENABLE bit clear."""
        c = self.cfg_t
        for event in EVENTS:
            en_bit = 1 << EVENT_BIT[event]
            intr = EVENT_INTR[event]
            src = EVENTS.index(event)
            off = next(v for e, v in c.trials if e == event and not v & en_bit)
            on = next(v for e, v in c.trials if e == event and v & en_bit)
            state, read_at = ev_state[(event, off)]
            twin_state, twin_read_at = ev_state[(event, on)]
            bit = int(bool(state & intr))
            twin_bit = int(bool(twin_state & intr))
            twin_line = got[(event, on)][src]
            line = (
                f"event={event} intr_en=0x{off:x} intr_state_bit={bit} "
                f"intr_state=0x{state:x} line={got[(event, off)][src]} "
                f"control_intr_en=0x{on:x} control_intr_state_bit={twin_bit} "
                f"control_line={twin_line} read_at={read_at} control_read_at={twin_read_at}"
            )
            stop = "first_chunk_done" if event == "chunk" else "end"
            if (twin_bit, twin_line, read_at, twin_read_at) != (1, 1, stop, stop):
                self._ctrl_missing(
                    "CTRL-DMA-INTR-STATE-UNGATED", f"CHK-DMA-INTR-STATE-UNGATED control: {line}"
                )
            if bit != 1:
                self._fail("CHK-DMA-INTR-STATE-UNGATED", line)
            self._pass("CHK-DMA-INTR-STATE-UNGATED", line)

    def _grade_single(
        self,
        got: dict[tuple[str, int], tuple[int, int, int]],
        single: dict[int, tuple[int, int]],
    ) -> None:
        """Single-chunk copy: no CHUNK_DONE in STATUS or INTR_STATE, source 10 low."""
        c = self.cfg_t
        bit = 1 << EVENT_BIT["chunk"]
        mc_en = next(v for e, v in c.trials if e == "chunk" and v & bit)
        mc_src10 = got[("chunk", mc_en)][1]
        if mc_src10 != 1:
            self._ctrl_missing(
                "CTRL-DMA-IRQ-SINGLE",
                f"CHK-DMA-IRQ-SINGLE control: multi-chunk trial intr_en=0x{mc_en:x} "
                f"src10={mc_src10}, expected 1",
            )
        for en, (istate, chunk_reads) in single.items():
            src10 = got[("done", en)][1]
            intr_chunk = int(bool(istate & INTR_CHUNK_DONE))
            line = (
                f"intr_en=0x{en:x} chunk_en={int(bool(en & bit))} status_chunk_done_reads="
                f"{chunk_reads} intr_chunk_done={intr_chunk} src10={src10} "
                f"intr_state=0x{istate:x} control_mc_src10={mc_src10}"
            )
            if (chunk_reads, intr_chunk, src10) != (0, 0, 0):
                self._fail("CHK-DMA-IRQ-SINGLE", line)
            self._pass("CHK-DMA-IRQ-SINGLE", line)

    # ---- L2 ------------------------------------------------------------------
    async def _fault_config(
        self, ctrl: str, trial: str, *, total: int, chunk: int, width_enc: int
    ) -> None:
        """Read back the sizes and the width of a trial before its GO.

        The size registers reset to 0, so a size write that does not land adds a
        second size fault that sets the same ERROR_CODE bit.
        """
        got = [await self.ops.rd(a) for a in (TOTAL_DATA_SIZE, CHUNK_DATA_SIZE, TRANSFER_WIDTH)]
        want = [total, chunk, transfer_width_word(width_enc)]
        line = (
            f"{trial} programmed total=0x{got[0]:x}/0x{want[0]:x} "
            f"chunk=0x{got[1]:x}/0x{want[1]:x} width=0x{got[2]:x}/0x{want[2]:x}"
        )
        self.logger.info("%s LOG seed=%d %s", ctrl, self.cfg_t.seed, line)
        if [*got[:2], got[2] & WIDTH_MASK] != want:
            self._ctrl_missing(ctrl, line)

    async def _l2_fault(self, kind: str, *, graded: bool = True):
        """From a cold reset, the size fault of ``kind`` up to ERROR, with the graded
        window open when ``graded``; returns the STATUS that showed ERROR,
        ERROR_CODE and the source-line mark taken before the fault."""
        c = self.cfg_t
        ops = self.ops
        size = c.l2_size[kind]
        opcode = c.hash_op.get(kind, OP_COPY)
        await self._cold_reset()
        await self._base_config(MAX_BYTES // 4)
        await ops.wr(INTR_ENABLE, INTR_EN_ALL)
        await ops.program_transfer(src=c.src, dst=c.dst, total=size, chunk=size)
        if graded:
            open_graded_window(TEST, self.logger)
        m = self.irq.mark()
        if kind in ("total", "both"):
            await ops.wr(TOTAL_DATA_SIZE, 0)
        if kind in ("chunk", "both"):
            await ops.wr(CHUNK_DATA_SIZE, 0)
        if kind.startswith("hash"):
            await ops.wr(TRANSFER_WIDTH, transfer_width_word(int(kind[-1])))
        await self._fault_config(
            "CTRL-DMA-SIZE-ERR",
            f"kind={kind}",
            total=0 if kind in ("total", "both") else size,
            chunk=0 if kind in ("chunk", "both") else size,
            width_enc=int(kind[-1]) if kind.startswith("hash") else 2,
        )
        await ops.go(opcode=opcode, initial=1)
        st, seen = await self._wait_error(ERR_POLL_BOUND)
        if not seen:
            self._fail(
                "CHK-DMA-SIZE-ERR",
                f"kind={kind} opcode={opcode} no ERROR within {ERR_POLL_BOUND} STATUS reads "
                f"(last {st.fmt()})",
            )
        return st, await ops.rd(ERROR_CODE), m

    async def _l2_kind(self, kind: str) -> tuple[str, bool, tuple[int, int, int]]:
        c = self.cfg_t
        ops = self.ops
        size = c.l2_size[kind]
        rsize = c.l2_rec[kind]
        opcode = c.hash_op.get(kind, OP_COPY)
        st, ecode, m = await self._l2_fault(kind)
        istate = await ops.rd(INTR_STATE)
        await ClockCycles(cocotb.top.clk_i, IRQ_SETTLE)
        src11 = int(self.irq.any_high_since(m, "src11"))
        self.err_codes[kind] = ecode
        regwen_err = (await ops.rd(CFG_REGWEN) & CFG_REGWEN_MASK) >> _CFG_REGWEN_LSB
        st_regwen = await ops.read_status()
        self.logger.info(
            "INFO-DMA-REGWEN-ERR LOG seed=%d kind=%s cfg_regwen=0x%x busy=%d error=%d %s",
            c.seed,
            kind,
            regwen_err,
            st_regwen.busy,
            st_regwen.error,
            st_regwen.fmt(),
        )
        await self._intr_ro(kind, "pending", istate, self.irq.level("src11"))
        await self._ro_hold(kind, ecode)
        # Control of CHK-DMA-INTR-RELEASE: the bit and the line read 1 just before the write.
        istate_pre = await ops.rd(INTR_STATE)
        ecode_pre = await ops.rd(ERROR_CODE)
        src11_pre = self.irq.level("src11")
        if ecode_pre != ecode:
            self._ctrl_missing(
                "CTRL-DMA-SIZE-ERR",
                f"CHK-DMA-SIZE-ERR code_cleared control: kind={kind} "
                f"error_code_before_w1c=0x{ecode_pre:x} expect=0x{ecode:x}",
            )
        # Recovery with no reset: write 1 to STATUS.ERROR alone.
        await ops.wr(STATUS, ST_ERROR)
        st_c = await ops.read_status()
        ecode_c = await ops.rd(ERROR_CODE)
        istate_c = await ops.rd(INTR_STATE)
        src11_c = self.irq.level("src11")
        await self._regwen_clr(kind, st_c)
        await self._intr_ro(kind, "released", istate_c, src11_c)
        await ops.clean_state()
        await ops.wr(CONTROL, control_word())
        await self._sentinel_dst()
        filled = await self._sentinel_words(c.dst, rsize // 4)
        if filled != rsize // 4:
            self._ctrl_missing(
                "CTRL-DMA-SIZE-ERR",
                f"CHK-DMA-SIZE-ERR recovery control: kind={kind} "
                f"recovery_dst_sentinel_before={filled}/{rsize // 4}",
            )
        await ops.program_transfer(src=c.src, dst=c.dst, total=rsize, chunk=rsize)
        await ops.go(opcode=OP_COPY, initial=1)
        res = await ops.run_to_done(rsize, busy=self.busy, tag=f" L2 {kind} recovery")
        img = await self.mem.read(c.dst, rsize // 4)
        close_graded_window(self.logger)
        mism = sum(1 for g, w in zip(img, c.words) if g != w)

        fc_err = field_compare(st.raw, ST_ERROR, ST_ERROR)
        fc_code = field_compare(ecode, SIZE_ERR_MASK, ERROR_CODE_MASK)
        fc_int = field_compare(istate, INTR_ERROR, INTR_ERROR)
        fc_errc = field_compare(st_c.raw, 0, ST_ERROR)
        fc_codec = field_compare(ecode_c, 0, ERROR_CODE_MASK)
        rec_ok = res.status.done and not res.status.error and mism == 0
        return (
            f"kind={kind} opcode={opcode} error={st.error} "
            f"size_error={int(bool(ecode & SIZE_ERR_MASK))} code_exact={int(fc_code.ok)} "
            f"intr_dma_error={int(bool(istate & INTR_ERROR))} src11={src11} "
            f"error_cleared={int(fc_errc.ok)} code_cleared={int(fc_codec.ok)} "
            f"recovery_done={int(rec_ok)} @@CTRL@@ size={size} recovery_size={rsize} "
            f"recovery_dst_sentinel_before={filled}/{rsize // 4} "
            f"recovery_mismatch={mism} error_code=0x{ecode:x} code_mask=0x{SIZE_ERR_MASK:x} "
            f"intr_state=0x{istate:x} intr_mask=0x{INTR_ERROR:x} "
            f"error_code_before_w1c=0x{ecode_pre:x} "
            f"code[{fc_code.fields()}] code_after_clear[{fc_codec.fields()}]",
            all(f.ok for f in (fc_err, fc_code, fc_int, fc_errc, fc_codec))
            and src11 == 1
            and rec_ok,
            (istate_pre, istate_c, src11_c, src11_pre),
        )

    async def _pic_level(self, src: str, expect: int) -> int:
        """Level of PIC source ``src`` once it reads ``expect``, within IRQ_LEVEL_BOUND clocks.

        A DMA PIC source is the INTR_STATE & INTR_ENABLE level of its event, so
        the caller reads INTR_STATE just before this wait and that read settles
        the level: a low sample (a released or held-low line) is taken after the
        INTR_STATE read that shows the bit at 0, a high sample after the read
        that shows it at 1. When the bound expires the level read is returned
        and the caller's check, which compares it with ``expect``, fails.
        """
        try:
            await self.irq.wait_level(expect, IRQ_LEVEL_BOUND, src)
        except BitWatchTimeout:
            pass
        return self.irq.level(src)

    async def _intr_ro(self, kind: str, case: str, istate: int, line: int) -> None:
        """Writes of all-ones and 0 to INTR_STATE leave it and source 11 unchanged."""
        ops = self.ops
        if case == "pending" and not (istate & INTR_ERROR and line == 1):
            self._ctrl_missing(
                "CTRL-DMA-INTR-RO",
                f"CHK-DMA-INTR-RO control: kind={kind} intr_state=0x{istate:x} src11={line}",
            )
        got = []
        reach = await self._reach_start()
        for v in (ALL_ONES, 0):
            m = self.irq.mark()
            resp = await self._wr_log(INTR_STATE, v)
            rb = await ops.rd(INTR_STATE)
            await self._pic_level("src11", line)
            await ClockCycles(cocotb.top.clk_i, IRQ_SETTLE)
            lvl = self.irq.level("src11")
            edges = self.irq.rises_since(m, "src11") + len(self.irq.fall_clks_since(m, "src11"))
            got.append((v, resp, rb, lvl, edges))
        await self._reach_check(
            reach, "CHK-DMA-INTR-RO", f"kind={kind} case={case}", [INTR_STATE] * 2
        )
        text = (
            f"kind={kind} case={case} intr_state_before=0x{istate:x} src11_before={line} "
            + " ".join(
                f"wr=0x{v:x}:resp={r}:intr_state=0x{rb:x}:src11={s}:src11_edges={e}/0"
                for v, r, rb, s, e in got
            )
        )
        if any((rb, s, e) != (istate, line, 0) for _, _, rb, s, e in got):
            self._fail("CHK-DMA-INTR-RO", text)
        self._pass("CHK-DMA-INTR-RO", text)

    async def _ro_hold(self, kind: str, ecode: int) -> None:
        """Writes of all-ones and 0 to ERROR_CODE leave its SIZE_ERROR value."""
        got = []
        reach = await self._reach_start()
        for v in (ALL_ONES, 0):
            resp = await self._wr_log(ERROR_CODE, v)
            got.append((v, resp, await self.ops.rd(ERROR_CODE)))
        await self._reach_check(reach, "CHK-DMA-RO-HOLD", f"kind={kind}", [ERROR_CODE] * 2)
        text = f"kind={kind} reg=ERROR_CODE before=0x{ecode:x} " + " ".join(
            f"wr=0x{v:x}:resp={r}:readback=0x{rb:x}" for v, r, rb in got
        )
        if any(rb != ecode for _, _, rb in got):
            self._fail("CHK-DMA-RO-HOLD", text)
        self._pass("CHK-DMA-RO-HOLD", text)

    async def _leg_err_w0(self) -> None:
        """Shard 5: the size fault of ``err_w0_kind``, then CHK-DMA-ERR-W0."""
        c = self.cfg_t
        kind = c.err_w0_kind
        # The size-error cells of this kind sample in shard 1, where CHK-DMA-SIZE-ERR
        # grades them, so the graded window is closed up to the STATUS writes.
        st, ecode, _ = await self._l2_fault(kind, graded=False)
        fc_code = field_compare(ecode, SIZE_ERR_MASK, ERROR_CODE_MASK)
        line = (
            f"kind={kind} error={st.error} error_code=0x{ecode:x} "
            f"code_mask=0x{SIZE_ERR_MASK:x} code[{fc_code.fields()}]"
        )
        if not (st.error and fc_code.ok):
            self._ctrl_missing("CTRL-DMA-ERR-W0", f"CHK-DMA-ERR-W0 control: {line}")
        self.logger.info("CTRL-DMA-ERR-W0 LOG seed=%d %s", c.seed, line)
        open_graded_window(TEST, self.logger)
        for value in ERR_W0_VALUES:
            await self._err_w0(kind, ecode, value)
        close_graded_window(self.logger)

    async def _err_w0(self, kind: str, ecode: int, value: int) -> None:
        """An OKAY STATUS write with ERROR 0 in the error state leaves ERROR=1 and ERROR_CODE."""
        reach = await self._reach_start()
        resp = await self._wr_log(STATUS, value)
        st = await self.ops.read_status()
        code = await self.ops.rd(ERROR_CODE)
        await self._reach_check(reach, "CHK-DMA-ERR-W0", f"kind={kind} wr=0x{value:x}", [STATUS])
        text = (
            f"kind={kind} wr=0x{value:x}:resp={resp} error_after_w0={st.error} "
            f"error_code_after_w0=0x{code:x} error_code_before=0x{ecode:x} {st.fmt()}"
        )
        if not (resp == 0 and st.error and code == ecode):
            self._fail_at_end("CHK-DMA-ERR-W0", text)
            return
        self._pass("CHK-DMA-ERR-W0", text)

    async def _regwen_clr(self, kind: str, st: DmaStatus) -> None:
        """CFG_REGWEN reads True once the error is cleared and the DMA is idle.

        ``st`` is the first STATUS read after the ERROR W1C; STATUS is polled
        for BUSY=0 for at most CLR_IDLE_POLL_BOUND reads before CFG_REGWEN.
        """
        polls = 1
        while st.busy and polls < CLR_IDLE_POLL_BOUND:
            st = await self.ops.read_status()
            polls += 1
        if st.busy:
            self._ctrl_missing(
                "CTRL-DMA-REGWEN-CLR",
                f"CHK-DMA-REGWEN-CLR kind={kind} BUSY=1 after {polls} STATUS reads "
                f"(bound {CLR_IDLE_POLL_BOUND}) {st.fmt()}",
            )
        regwen = (await self.ops.rd(CFG_REGWEN) & CFG_REGWEN_MASK) >> _CFG_REGWEN_LSB
        text = (
            f"kind={kind} cfg_regwen=0x{regwen:x} expect=0x{CFG_REGWEN_TRUE:x} "
            f"busy={st.busy} error={st.error} busy_polls={polls}"
        )
        if regwen != CFG_REGWEN_TRUE:
            self._fail("CHK-DMA-REGWEN-CLR", text)
        self._pass("CHK-DMA-REGWEN-CLR", text)

    async def _l2_control(self, kind: str) -> int:
        """The hash of `kind` at its size and TRANSFER_WIDTH encoding 2 completes with ERROR clear."""
        c = self.cfg_t
        ops = self.ops
        size = c.l2_size[kind]
        opcode = c.hash_op[kind]
        await self._cold_reset()
        await self._base_config(MAX_BYTES // 4)
        await ops.wr(INTR_ENABLE, INTR_EN_ALL)
        await ops.program_transfer(src=c.src, dst=c.dst, total=size, chunk=size, width_enc=2)
        await ops.go(opcode=opcode, initial=1)
        res = await ops.run_to_done(size, busy=self.busy, tag=" L2 control")
        ecode = await ops.rd(ERROR_CODE)
        ok = int(res.status.done and not res.status.error and (ecode & ERROR_CODE_MASK) == 0)
        self.logger.info(
            "CTRL-DMA-SIZE-ERR LOG seed=%d kind=%s opcode=%d hash_width_enc=2 size=%d "
            "control_width_ok=%d error_code=0x%x %s",
            c.seed,
            kind,
            opcode,
            size,
            ok,
            ecode,
            res.status.fmt(),
        )
        return ok

    async def _leg_l2_kinds(self) -> None:
        """The L2 size-error kinds, their hash-width controls and their grading."""
        results = [await self._l2_kind(k) for k in L2_KINDS]
        # One control per hash kind, at that kind's size: the SIZE_ERROR of each
        # width case then comes from the width alone.
        hash_kinds = [k for k in L2_KINDS if k.startswith("hash")]
        ctl = {k: await self._l2_control(k) for k in hash_kinds}
        for k in hash_kinds:
            if not ctl[k]:
                self._ctrl_missing(
                    "CTRL-DMA-SIZE-ERR",
                    f"CHK-DMA-SIZE-ERR control: opcode {self.cfg_t.hash_op[k]} at width "
                    f"encoding 2 and size {self.cfg_t.l2_size[k]} (kind={k}) failed",
                )
        for (line, ok, _), k in zip(results, L2_KINDS):
            k_ctl = ctl[k] if k in ctl else int(all(ctl.values()))
            line = line.replace("@@CTRL@@", f"control_width_ok={k_ctl}")
            if not ok:
                self._fail("CHK-DMA-SIZE-ERR", line)
            self._pass("CHK-DMA-SIZE-ERR", line)
        for (_, _, (pre, post, src11_c, src11_pre)), k in zip(results, L2_KINDS):
            pre_bit = int(bool(pre & INTR_ERROR))
            post_bit = int(bool(post & INTR_ERROR))
            line = (
                f"kind={k} intr_dma_error_after_w1c={post_bit} src11_after_w1c={src11_c} "
                f"control_intr_dma_error_before_w1c={pre_bit} "
                f"control_src11_before_w1c={src11_pre} intr_state_before=0x{pre:x} "
                f"intr_state_after=0x{post:x}"
            )
            if (pre_bit, src11_pre) != (1, 1):
                self._ctrl_missing("CTRL-DMA-INTR-RELEASE", f"CHK-DMA-INTR-RELEASE control: {line}")
            if (post_bit, src11_c) != (0, 0):
                self._fail("CHK-DMA-INTR-RELEASE", line)
            self._pass("CHK-DMA-INTR-RELEASE", line)

    async def _leg_l2_rest(self) -> None:
        """The release trials, INTR_TEST release, the size edge and the configuration errors."""
        for event in RELEASE_EVENTS:
            await self._release_trial(event)
        for event in TEST_EVENTS:
            await self._info_intr_test_release(event)
        await self._size_edge()
        await self._leg_cfg_err()
        await self._leg_multi_err()
        await self._info_err_prec()
        await self._info_align_mismatch()

    async def _cfg_err_run(
        self, kinds: tuple[str, ...], bad: bool, *, graded: bool = False
    ) -> tuple[DmaStatus, bool, int, int, int, int]:
        """One copy with the faults of ``kinds`` (``bad``) or their legal values.

        The copy size is that of the first kind. ``graded`` opens the graded
        window from the GO write to the ERROR_CODE read. Returns (last STATUS,
        DONE or ERROR seen, ERROR_CODE, AR beats, AW beats, W beats).
        """
        c = self.cfg_t
        ops = self.ops
        size = c.cfg_err_size[kinds[0]]
        await self._cold_reset()
        await self._base_config(MAX_BYTES // 4)
        if "asid" in kinds:
            asid = c.bad_asid if bad else ASID_OT
            src_asid, dst_asid = (asid, ASID_OT) if c.bad_asid_side == "src" else (ASID_OT, asid)
            await ops.wr(_D.addr("ADDR_SPACE_ID"), asid_word(src_asid, dst_asid))
        width = 3 if "copy_w3" in kinds and bad else 2
        dst = c.dst + 2 if "align" in kinds and bad else c.dst
        total = 0 if "total" in kinds and bad else size
        await ops.program_transfer(src=c.src, dst=dst, total=total, chunk=size, width_enc=width)
        await self._fault_config(
            "CTRL-DMA-CFG-ERR",
            f"kind={'+'.join(kinds)} fault={int(bad)}",
            total=total,
            chunk=size,
            width_enc=width,
        )
        tap = SepDmaTap().start()
        await ClockCycles(cocotb.top.clk_i, 1)
        m = tap.mark()
        if graded:
            open_graded_window(TEST, self.logger)
        await ops.go(opcode=c.bad_opcode if "opc" in kinds and bad else OP_COPY, initial=1)
        st, ended = await self._poll_end(size)
        ecode = await ops.rd(ERROR_CODE)
        if graded:
            close_graded_window(self.logger)
        await ClockCycles(cocotb.top.clk_i, POST_WAIT)
        ev = tap.since(m)
        await tap.stop()
        await ops.clean_state()
        await ops.wr(CONTROL, control_word())
        return st, ended, ecode, len(ev.ar), len(ev.aw), len(ev.w)

    async def _leg_cfg_err(self) -> None:
        """Invalid TRANSFER_WIDTH, opcode, ASID and destination alignment end in ERROR."""
        c = self.cfg_t
        for kind in CFG_ERR_KINDS:
            chk = CFG_ERR_CHK[kind]
            cst, cended, ccode, car, caw, cw = await self._cfg_err_run((kind,), bad=False)
            ctl_ok = (
                cended
                and cst.done
                and not cst.error
                and (ccode & ERROR_CODE_MASK) == 0
                and car > 0
                and caw > 0
                and cw > 0
            )
            self.logger.info(
                "CTRL-DMA-CFG-ERR LOG seed=%d kind=%s legal_done=%d error_code=0x%x ar=%d aw=%d "
                "w=%d %s",
                c.seed,
                kind,
                int(ctl_ok),
                ccode,
                car,
                caw,
                cw,
                cst.fmt(),
            )
            if not ctl_ok:
                self._ctrl_missing(
                    "CTRL-DMA-CFG-ERR",
                    f"{chk} control: kind={kind} legal run did not complete clean",
                )
            st, ended, ecode, n_ar, n_aw, n_w = await self._cfg_err_run((kind,), bad=True)
            self.err_codes[kind] = ecode
            if kind == "copy_w3":
                bit, need_quiet = SIZE_ERR_MASK, False
            elif kind == "opc":
                bit, need_quiet = OPCODE_ERR_MASK, False
            elif kind == "asid":
                bit, need_quiet = ASID_ERR_MASK, True
            else:
                bit, need_quiet = DST_ERR_MASK, True
            line = (
                f"kind={kind} size={c.cfg_err_size[kind]} ended={int(ended)} error={st.error} "
                f"done={st.done} error_code=0x{ecode:x} bit_mask=0x{bit:x} "
                f"bit={int(bool(ecode & bit))} ar={n_ar} aw={n_aw} w={n_w}"
            )
            if kind == "opc":
                line += f" opcode={c.bad_opcode}"
            if kind == "asid":
                line += f" side={c.bad_asid_side} asid=0x{c.bad_asid:x}"
            if kind == "align":
                line += " dst_offset=2"
            ok = ended and st.error and (ecode & ERROR_CODE_MASK) == bit
            if need_quiet:
                ok = ok and n_ar == 0 and n_aw == 0 and n_w == 0
            if not ok:
                self._fail(chk, line)
            self._pass(chk, line)

    async def _leg_multi_err(self) -> None:
        """A start with two configuration faults reports both ERROR_CODE bits and no beat."""
        c = self.cfg_t
        for pair in MULTI_ERR_PAIRS:
            st, ended, ecode, n_ar, n_aw, n_w = await self._cfg_err_run(pair, bad=True, graded=True)
            expect = MULTI_ERR_BIT[pair[0]] | MULTI_ERR_BIT[pair[1]]
            line = (
                f"pair={'+'.join(pair)} ended={int(ended)} error={st.error} done={st.done} "
                f"error_code=0x{ecode:x} expect=0x{expect:x} ar={n_ar} aw={n_aw} w={n_w} "
                f"size={c.cfg_err_size[pair[0]]} "
                f"opcode={c.bad_opcode if 'opc' in pair else '-'} "
                f"asid={f'{c.bad_asid_side}:0x{c.bad_asid:x}' if 'asid' in pair else '-'} "
                + " ".join(
                    f"single_{k}_error_code="
                    + (f"0x{self.err_codes[k]:x}" if k in self.err_codes else "-")
                    for k in pair
                )
            )
            ok = ended and st.error and (ecode & ERROR_CODE_MASK) == expect
            if not (ok and n_ar == 0 and n_aw == 0 and n_w == 0):
                self._fail("CHK-DMA-ERR-MULTI", line)
            self._pass("CHK-DMA-ERR-MULTI", line)

    async def _err_prec_run(self, opcode: int) -> tuple[DmaStatus, bool, int, int, int, int]:
        """A copy from the extension-port source at ``opcode``.

        Returns (last STATUS, DONE or ERROR seen, ERROR_CODE, AR beats, AR beats
        at the source, AW beats).
        """
        c = self.cfg_t
        ops = self.ops
        size = c.cfg_err_size["opc"]
        await self._cold_reset()
        await self._base_config(MAX_BYTES // 4)
        await ops.program_transfer(src=EXT_SRC, dst=c.dst, total=size, chunk=size)
        tap = SepDmaTap().start()
        await ClockCycles(cocotb.top.clk_i, 1)
        m = tap.mark()
        await ops.go(opcode=opcode, initial=1)
        st, ended = await self._poll_end(size)
        ecode = await ops.rd(ERROR_CODE)
        await ClockCycles(cocotb.top.clk_i, POST_WAIT)
        ev = tap.since(m)
        await tap.stop()
        await ops.clean_state()
        await ops.wr(CONTROL, control_word())
        at_src = sum(1 for b in ev.ar if b.addr == EXT_SRC)
        return st, ended, ecode, len(ev.ar), at_src, len(ev.aw)

    async def _info_err_prec(self) -> None:
        """A reserved opcode with a source that answers DECERR: ERROR_CODE and the beats, logged."""
        c = self.cfg_t
        rst, rended, rcode, rar, rat_src, raw = await self._err_prec_run(OP_COPY)
        reach = (
            f"src=0x{EXT_SRC:08x} size={c.cfg_err_size['opc']} ended={int(rended)} "
            f"error={rst.error} error_code=0x{rcode:x} bus_error={int(bool(rcode & BUS_ERR_MASK))} "
            f"ar={rar} ar_at_src={rat_src} aw={raw}"
        )
        if not (rended and rst.error and rcode & BUS_ERR_MASK and rat_src > 0):
            self._ctrl_missing(
                "CTRL-DMA-ERR-PREC", f"INFO-DMA-ERR-PREC control: opcode=COPY {reach}"
            )
        self.logger.info("CTRL-DMA-ERR-PREC PASS seed=%d opcode=%d %s", c.seed, OP_COPY, reach)
        st, ended, ecode, n_ar, at_src, n_aw = await self._err_prec_run(c.bad_opcode)
        self.logger.info(
            "INFO-DMA-ERR-PREC LOG seed=%d opcode=%d src=0x%08x ended=%d error=%d done=%d "
            "error_code=0x%x bus_error=%d opcode_error=%d ar=%d ar_at_src=%d aw=%d %s "
            "control_error_code=0x%x",
            c.seed,
            c.bad_opcode,
            EXT_SRC,
            int(ended),
            st.error,
            st.done,
            ecode,
            int(bool(ecode & BUS_ERR_MASK)),
            int(bool(ecode & OPCODE_ERR_MASK)),
            n_ar,
            at_src,
            n_aw,
            st.fmt(),
            rcode,
        )

    async def _info_align_mismatch(self) -> None:
        """A width-1 copy whose source and destination differ in 4-byte alignment."""
        c = self.cfg_t
        ops = self.ops
        size = c.align_size
        dst = c.dst + c.align_dst_off
        await self._cold_reset()
        await self._base_config(MAX_BYTES // 4)
        written = await ops.program_transfer(
            src=c.src, dst=dst, total=size, chunk=size, width_enc=ALIGN_WIDTH_ENC
        )
        width_rb = await ops.rd(TRANSFER_WIDTH)
        dst_rb = await ops.rd(DST_ADDR_LO)
        tap = SepDmaTap().start()
        await ClockCycles(cocotb.top.clk_i, 1)
        m = tap.mark()
        await ops.go(opcode=OP_COPY, initial=1)
        go = (await ops.rd(CONTROL) >> _D.field_lsb("CONTROL", "go")) & 1
        # Four bytes per beat fewer than at width 4: four times the width-4 bound.
        st = None
        ended = False
        for _ in range(4 * ops.done_bound(size)):
            st = await ops.read_status()
            if st.done or st.error:
                ended = True
                break
        ecode = await ops.rd(ERROR_CODE)
        await ClockCycles(cocotb.top.clk_i, POST_WAIT)
        ev = tap.since(m)
        await tap.stop()
        img = await self.mem.read(c.dst, (MAX_BYTES + c.guard) // 4)
        data = b"".join(w.to_bytes(4, "little") for w in img)
        src = b"".join(w.to_bytes(4, "little") for w in c.words)[:size]
        copied = data[c.align_dst_off : c.align_dst_off + size] == src
        await ops.clean_state()
        await ops.wr(CONTROL, control_word())
        line = (
            f"width_enc={ALIGN_WIDTH_ENC} size={size} src=0x{c.src:08x} dst=0x{dst:08x} "
            f"src_mod4={c.src % 4} dst_mod4={dst % 4} "
            f"transfer_width_rb=0x{width_rb:x} dst_addr_lo_rb=0x{dst_rb:08x} go={go} "
            f"ended={int(ended)} ar_seen={int(bool(ev.ar))} status={st.fmt()}"
        )
        landed = width_rb == written["TRANSFER_WIDTH"] and dst_rb == written["DST_ADDR_LO"]
        if not (landed and (ended or ev.ar)):
            self._ctrl_missing("CTRL-DMA-ALIGN-GO", line)
        self.logger.info("CTRL-DMA-ALIGN-GO PASS seed=%d %s", c.seed, line)
        set_open_value_leg_pass("dma_align_mismatch", self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_open_value_leg_pass(None, self.logger)
        self.logger.info(
            "INFO-DMA-ALIGN seed=%d %s done=%d error=%d error_code=0x%x ar=%d aw=%d w=%d "
            "dst_equals_src=%d",
            c.seed,
            line,
            st.done,
            st.error,
            ecode,
            len(ev.ar),
            len(ev.aw),
            len(ev.w),
            int(copied),
        )

    async def _info_intr_test_release(self, event: str) -> None:
        """INTR_TEST forces an INTR_STATE bit; each step of the drawn order is logged."""
        c = self.cfg_t
        ops = self.ops
        test_bit, st_bit, intr_bit, src = TEST_EVENTS[event]
        order = c.test_order[event]
        await self._cold_reset()
        await ops.wr(INTR_ENABLE, INTR_EN_ALL)

        async def sample(step: str, resp: int | str) -> str:
            await ClockCycles(cocotb.top.clk_i, IRQ_SETTLE)
            istate = await ops.rd(INTR_STATE)
            st = await ops.read_status()
            lines = "/".join(str(self.irq.level(n)) for n in ("src9", "src10", "src11"))
            return (
                f"{step}:resp={resp}:intr_state=0x{istate:x}:bit={int(bool(istate & intr_bit))}"
                f":src9/10/11={lines}:status=0x{st.raw:08x}"
            )

        forced = await sample("intr_test_1", await self._wr_log(INTR_TEST, test_bit))
        istate = await ops.rd(INTR_STATE)
        if not (istate & intr_bit and self.irq.level(src) == 1):
            self._ctrl_missing(
                "CTRL-DMA-INTR-TEST-RELEASE",
                f"INFO-DMA-INTR-TEST-RELEASE control: event={event} not forced: {forced}",
            )
        steps = [forced]
        for step in order:
            if step == "status_w1c":
                resp: int | str = await self._wr_log(STATUS, st_bit)
            elif step == "intr_test_0":
                resp = await self._wr_log(INTR_TEST, 0)
            else:
                resp = "-"
            steps.append(await sample(step, resp))
        self.logger.info(
            "INFO-DMA-INTR-TEST-RELEASE seed=%d event=%s order=%s %s",
            c.seed,
            event,
            ",".join(order),
            " ".join(steps),
        )

    async def _release_trial(self, event: str) -> None:
        """A write of 1 to STATUS.DONE or STATUS.CHUNK_DONE releases its interrupt."""
        c = self.cfg_t
        ops = self.ops
        st_bit, intr_bit, src = RELEASE_EVENTS[event]
        at_chunk = event == "chunk"
        if at_chunk:
            total, chunk = c.mc_chunk * c.mc_n, c.mc_chunk
        else:
            total, chunk = c.single, c.single
        await self._cold_reset()
        await self._base_config(total // 4)
        await ops.wr(INTR_ENABLE, INTR_EN_ALL)
        await ops.program_transfer(src=c.src, dst=c.dst, total=total, chunk=chunk)
        open_graded_window(TEST, self.logger)
        await ops.go(opcode=OP_COPY, initial=1)
        # The chunk trial stops at the first chunk end; mc_n >= 2, so it is not the last.
        res = await ops.run_to_done(
            total,
            busy=self.busy,
            busy_bound=BUSY_RISE_BOUND,
            stop_on=lambda s: bool(
                s.error or s.aborted or (at_chunk and s.chunk_done and not s.busy)
            ),
            tag=f" release {event}",
        )
        st = res.status
        if at_chunk:
            reached = int(bool(st.chunk_done and not st.done and not st.error))
        else:
            reached = int(bool(st.done and not st.error))
        rel_istate_pre = await ops.rd(INTR_STATE)
        line_pre = await self._pic_level(src, 1)
        await ops.wr(STATUS, st_bit)
        rel_istate_post = await ops.rd(INTR_STATE)
        line_post = self.irq.level(src)
        st_post = await ops.read_status()
        rest_done = "-"
        if at_chunk and reached:
            await ops.wr(
                CONTROL, (ops.last_control & ~control_word(initial=1)) | control_word(go=1)
            )
            fin = await ops.run_to_done(
                total,
                busy=self.busy,
                w1c_chunk_done=True,
                busy_bound=BUSY_RISE_BOUND,
                tag=" release chunk rest",
            )
            rest_done = str(fin.status.done)
        close_graded_window(self.logger)
        rel_pre = int(bool(rel_istate_pre & intr_bit))
        rel_post = int(bool(rel_istate_post & intr_bit))
        line = (
            f"event={event} intr_{event}_after_w1c={rel_post} {src}_after_w1c={line_post} "
            f"control_intr_{event}_before_w1c={rel_pre} control_{src}_before_w1c={line_pre} "
            f"control_reached={reached} total={total} chunk={chunk} "
            f"intr_state_before=0x{rel_istate_pre:x} intr_state_after=0x{rel_istate_post:x} "
            f"rest_done={rest_done} before[{st.fmt()}] after[{st_post.fmt()}]"
        )
        if not reached or (rel_pre, line_pre) != (1, 1):
            self._ctrl_missing("CTRL-DMA-INTR-RELEASE", f"CHK-DMA-INTR-RELEASE control: {line}")
        if (rel_post, line_post) != (0, 0):
            self._fail("CHK-DMA-INTR-RELEASE", line)
        self._pass("CHK-DMA-INTR-RELEASE", line)

    # ---- L4 ------------------------------------------------------------------
    async def _hi_copy(self, src_hi: int, dst_hi: int):
        """One L4 copy; returns (last STATUS, ended, ERROR_CODE, destination footprint).

        The footprint is the destination of the copy and its two guards, read
        back from the SRAM after the copy ends or the STATUS bound expires.
        """
        c = self.cfg_t
        ops = self.ops
        size = c.hi_size
        await ops.program_transfer(
            src=c.src, dst=c.dst, total=size, chunk=size, src_hi=src_hi, dst_hi=dst_hi
        )
        await ops.go(opcode=OP_COPY, initial=1)
        st, ended = None, False
        for _ in range(ops.done_bound(size)):
            st = await ops.read_status()
            if st.done or st.error:
                ended = True
                break
        ecode = await ops.rd(ERROR_CODE)
        foot = await self.mem.read(c.dst - c.guard, (size + 2 * c.guard) // 4)
        return st, ended, ecode, foot

    def _hi_image_ok(self, foot: list[int]) -> tuple[int, int]:
        """(source mismatches, sentinel mismatches) of a footprint after a legal copy."""
        c = self.cfg_t
        g = c.guard // 4
        n = c.hi_size // 4
        sent = _word(c.sentinel)
        mism = sum(1 for got, w in zip(foot[g : g + n], c.words) if got != w)
        guard_bad = sum(1 for w in foot[:g] + foot[g + n :] if w != sent)
        return mism, guard_bad

    async def _l4_control(self) -> int:
        """The L4 copy with both ADDR_HI at 0 completes with the source data."""
        c = self.cfg_t
        await self._cold_reset()
        await self._base_config(c.hi_size // 4)
        st, ended, ecode, foot = await self._hi_copy(0, 0)
        mism, guard_bad = self._hi_image_ok(foot)
        ok = int(ended and st.done and not st.error and mism == 0 and guard_bad == 0)
        self.logger.info(
            "CTRL-DMA-HI-ADDR LOG seed=%d size=%d src=0x%08x dst=0x%08x control_ok=%d "
            "mismatch=%d guard_bad=%d error_code=0x%x %s",
            c.seed,
            c.hi_size,
            c.src,
            c.dst,
            ok,
            mism,
            guard_bad,
            ecode,
            st.fmt(),
        )
        return ok

    async def _l4_side(self, side: str, hi: int) -> None:
        c = self.cfg_t
        ops = self.ops
        await self._cold_reset()
        await self._base_config(c.hi_size // 4)
        # Not graded: no document states how a non-zero ADDR_HI copy ends.
        st, ended, ecode, foot = await self._hi_copy(
            hi if side == "src" else 0, hi if side == "dst" else 0
        )
        sent = _word(c.sentinel)
        moved = sum(1 for w in foot if w != sent)
        self.logger.info(
            "INFO-DMA-HI-ADDR seed=%d side=%s addr_hi=0x%08x ended=%d status_reads_bound=%d "
            "error=%d done=%d src_err=%d dst_err=%d error_code=0x%x %s",
            c.seed,
            side,
            hi,
            int(ended),
            self.ops.done_bound(c.hi_size),
            st.error,
            st.done,
            int(bool(ecode & SRC_ERR_MASK)),
            int(bool(ecode & DST_ERR_MASK)),
            ecode,
            st.fmt(),
        )
        # Recovery with no reset: write 1 to STATUS.ERROR, then a clean state.
        # Every trial starts from a cold reset, so the recovery copy is logged
        # only: no document states how the non-zero ADDR_HI copy ends.
        await ops.wr(STATUS, ST_ERROR)
        await ops.clean_state()
        await ops.wr(CONTROL, control_word())
        # Second footprint read, after the recovery writes and before the
        # sentinel refill: a write beat that lands after the first read is seen.
        late = await self.mem.read(c.dst - c.guard, len(foot))
        moved_late = sum(1 for w in late if w != sent)
        # No document states where a non-zero ADDR_HI copy writes, so the
        # footprint at DST_ADDR_LO is logged and not graded.
        self.logger.info(
            "INFO-DMA-HI-ADDR seed=%d side=%s addr_hi=0x%08x footprint_words=%d "
            "footprint_changed=%d footprint_changed_late=%d sentinel=0x%08x "
            "changed=%s changed_late=%s",
            c.seed,
            side,
            hi,
            len(foot),
            moved,
            moved_late,
            sent,
            ",".join(f"{i}:0x{w:08x}" for i, w in enumerate(foot) if w != sent) or "-",
            ",".join(f"{i}:0x{w:08x}" for i, w in enumerate(late) if w != sent) or "-",
        )
        await self._sentinel_dst()
        rst, rended, _, rec = await self._hi_copy(0, 0)
        mism, guard_bad = self._hi_image_ok(rec)
        rec_ok = rended and rst.done and not rst.error and mism == 0 and guard_bad == 0
        self.logger.info(
            "INFO-DMA-HI-ADDR seed=%d side=%s addr_hi=0x%08x lo_dst=0x%08x size=%d "
            "recovery_done=%d recovery_mismatch=%d recovery_guard_bad=%d",
            c.seed,
            side,
            hi,
            c.dst,
            c.hi_size,
            int(rec_ok),
            mism,
            guard_bad,
        )

    async def _leg_l4(self) -> None:
        """L4 has no graded value: each copy is logged; the ADDR_HI=0 control must hold."""
        c = self.cfg_t
        for s in HI_SIDES:
            for hi in (c.addr_hi[s], c.addr_hi2[s]):
                await self._l4_side(s, hi)
        ctl = await self._l4_control()
        if not ctl:
            self._ctrl_missing("CTRL-DMA-HI-ADDR", "L4 control: the ADDR_HI=0 copy failed")

    # ---- L3 ------------------------------------------------------------------
    async def _wr_log(self, addr: int, value: int) -> int:
        seq = await self.ops.access(SepAxiOp.WRITE, addr, value, ungraded=True)
        return int(seq.resp_code)

    def _l3_regions(self) -> tuple[int, int, int, int, int]:
        """(BASE, LIMIT, outside start, copy source, copy destination) of the L3 outside case."""
        c = self.cfg_t
        size, g, dist = c.l3_size, c.guard, c.out_dist
        a = SRAM_BASE + g + c.out_off
        if c.out_dir == "below":
            out_start = a
            base = out_start + size + dist
            in_start = base + g
            limit = in_start + size + g - 1
        else:
            in_start = a
            base = in_start - g
            limit = in_start + size + g - 1
            out_start = limit + 1 + dist
        src, dst = (out_start, in_start) if c.out_side == "src" else (in_start, out_start)
        return base, limit, out_start, src, dst

    async def _l3_outside(
        self, base: int, limit: int
    ) -> tuple[DmaStatus, bool, int, int, tuple[int, int, int], int]:
        """The outside-range copy with the range BASE..LIMIT.

        Returns (last STATUS, ended, ERROR_CODE, mismatches, range read-back
        before GO, destination words that hold the sentinel before GO).
        """
        c = self.cfg_t
        ops = self.ops
        size = c.l3_size
        _, _, _, src, dst = self._l3_regions()
        await self._cold_reset()
        await ops.program_range(base, limit, valid=True)
        rng = (
            await ops.rd(RANGE_BASE),
            await ops.rd(RANGE_LIMIT),
            (await ops.rd(RANGE_VALID) & VALID_MASK) >> _VALID_LSB,
        )
        await ops.wr(_D.addr("ADDR_SPACE_ID"), ASID_SEP)
        await self.mem.fill(src, c.words[: size // 4])
        await self.mem.fill(dst, [_word(c.sentinel)] * (size // 4))
        filled = await self._sentinel_words(dst, size // 4)
        open_graded_window(TEST, self.logger)
        await ops.program_transfer(src=src, dst=dst, total=size, chunk=size)
        await ops.go(opcode=OP_COPY, initial=1)
        st, ended = await self._poll_end(size)
        ecode = await ops.rd(ERROR_CODE)
        out_img = await self.mem.read(dst, size // 4)
        close_graded_window(self.logger)
        out_mism = sum(1 for g, w in zip(out_img, c.words) if g != w)
        return st, ended, ecode, out_mism, rng, filled

    async def _l3_zero_control(self) -> tuple[DmaStatus, bool, int, int]:
        """Zero fill into the outside region; returns (STATUS, ended, ERROR_CODE, changed)."""
        c = self.cfg_t
        ops = self.ops
        size = c.l3_size
        base, limit, out_start, _, _ = self._l3_regions()
        # A non-zero word, so a zero write that lands changes the read-back.
        pre_fill = _word(c.sentinel | 0x80)
        await self._cold_reset()
        await ops.program_range(base, limit, valid=True)
        await ops.wr(_D.addr("ADDR_SPACE_ID"), ASID_SEP)
        await self.mem.fill(out_start, [pre_fill] * (size // 4))
        await ops.program_transfer(src=0, dst=out_start, total=size, chunk=size)
        await ops.go(opcode=OP_ZERO, initial=1)
        zst, zended = await self._poll_end(size)
        zcode = await ops.rd(ERROR_CODE)
        zimg = await self.mem.read(out_start, size // 4)
        zchanged = sum(1 for w in zimg if w != pre_fill)
        return zst, zended, zcode, zchanged

    async def _grade_l3_outside(self) -> None:
        c = self.cfg_t
        base, limit, out_start, src, dst = self._l3_regions()
        st, ended, ecode, out_mism, rng, filled = await self._l3_outside(base, limit)
        zst, zended, zcode, zchanged = await self._l3_zero_control()
        src_err = int(bool(ecode & SRC_ERR_MASK))
        dst_err = int(bool(ecode & DST_ERR_MASK))
        zdst_err = int(bool(zcode & DST_ERR_MASK))
        n_words = c.l3_size // 4
        zero_ok = int(zended and zst.error == 1 and zdst_err == 1 and zchanged == 0)
        line = (
            f"side={c.out_side} dir={c.out_dir} dist={c.out_dist} ended={int(ended)} "
            f"done={st.done} error={st.error} src_err={src_err} dst_err={dst_err} "
            f"mismatch={out_mism} control_zero_ok={zero_ok} control_zero_error={zst.error} "
            f"control_zero_dst_err={zdst_err} control_zero_changed={zchanged} "
            f"base=0x{base:08x} limit=0x{limit:08x} src=0x{src:08x} dst=0x{dst:08x} "
            f"zero_dst=0x{out_start:08x} size={c.l3_size} error_code=0x{ecode:x} "
            f"control_zero_error_code=0x{zcode:x} "
            f"range_rb=0x{rng[0]:08x}/0x{rng[1]:08x}/{rng[2]} "
            f"dst_sentinel_before={filled}/{n_words}"
        )
        if not zero_ok:
            self._ctrl_missing("CTRL-DMA-RANGE-OUT", f"CHK-DMA-RANGE-OUT control: {line}")
        if rng != (base, limit, 1) or filled != n_words:
            self._ctrl_missing(
                "CTRL-DMA-RANGE-OUT",
                f"CHK-DMA-RANGE-OUT range or destination read-back before GO: {line}",
            )
        # dma.adoc:123: the range does not bound a copy between internal addresses.
        if not (ended and st.done and not st.error and (src_err, dst_err, out_mism) == (0, 0, 0)):
            self._fail("CHK-DMA-RANGE-OUT", line)
        self._pass("CHK-DMA-RANGE-OUT", line)
        for i, (fbase, flimit) in enumerate(c.far_ranges):
            await self._grade_l3_far(i, fbase, flimit, src, dst, zero_ok)

    async def _grade_l3_far(
        self, idx: int, base: int, limit: int, src: int, dst: int, zero_ok: int
    ) -> None:
        """A copy with both regions outside a range that lies outside the SEP SRAM."""
        st, ended, ecode, out_mism, rng, filled = await self._l3_outside(base, limit)
        src_err = int(bool(ecode & SRC_ERR_MASK))
        dst_err = int(bool(ecode & DST_ERR_MASK))
        n_words = self.cfg_t.l3_size // 4
        line = (
            f"case=far{idx} ended={int(ended)} done={st.done} error={st.error} "
            f"src_err={src_err} dst_err={dst_err} mismatch={out_mism} control_zero_ok={zero_ok} "
            f"base=0x{base:08x} limit=0x{limit:08x} src=0x{src:08x} dst=0x{dst:08x} "
            f"size={self.cfg_t.l3_size} error_code=0x{ecode:x} "
            f"range_rb=0x{rng[0]:08x}/0x{rng[1]:08x}/{rng[2]} "
            f"dst_sentinel_before={filled}/{n_words}"
        )
        if rng != (base, limit, 1) or filled != n_words:
            self._ctrl_missing(
                "CTRL-DMA-RANGE-OUT",
                f"CHK-DMA-RANGE-OUT range or destination read-back before GO: {line}",
            )
        if not (ended and st.done and not st.error and (src_err, dst_err, out_mism) == (0, 0, 0)):
            self._fail("CHK-DMA-RANGE-OUT", line)
        self._pass("CHK-DMA-RANGE-OUT", line)

    async def _lock_attempts(self, ctx: str, pre: tuple[int, int]) -> None:
        c = self.cfg_t
        ops = self.ops
        vals = iter(c.lock_vals[1:] if ctx == "idle" else c.lock_vals[6:])
        expect = REGWEN_TRUE

        async def attempt(name: str, regwen_val: int) -> None:
            nonlocal expect
            expect = regwen_after_write(expect, regwen_val)
            reach = await self._reach_start()
            resp_rw = await self._wr_log(RANGE_REGWEN, regwen_val << _REGWEN_LSB)
            nb, nl = next(vals)
            if nb == pre[0] or nl == pre[1]:
                self._ctrl_missing(
                    "CTRL-DMA-LOCK",
                    f"CHK-DMA-LOCK ctx={ctx} attempt={name}: new value equals the locked "
                    f"value (0x{nb:08x}/0x{nl:08x})",
                )
            resps = [
                await self._wr_log(RANGE_BASE, nb),
                await self._wr_log(RANGE_LIMIT, nl),
                await self._wr_log(RANGE_VALID, 0),
            ]
            regwen = (await ops.rd(RANGE_REGWEN) & REGWEN_MASK) >> _REGWEN_LSB
            base = await ops.rd(RANGE_BASE)
            limit = await ops.rd(RANGE_LIMIT)
            valid = (await ops.rd(RANGE_VALID) & VALID_MASK) >> _VALID_LSB
            await self._reach_check(
                reach,
                "CHK-DMA-LOCK",
                f"ctx={ctx} attempt={name}",
                [RANGE_REGWEN, RANGE_BASE, RANGE_LIMIT, RANGE_VALID],
            )
            rb_line = f"ctx={ctx} attempt={name} regwen=0x{regwen:x}/0x{expect:x} written=0x{regwen_val:x}"
            if regwen != expect:
                self._fail("CHK-DMA-LOCK-READBACK", rb_line)
            self._pass("CHK-DMA-LOCK-READBACK", rb_line)
            line = (
                f"ctx={ctx} attempt={name} "
                f"base=0x{base:08x}/0x{pre[0]:08x} limit=0x{limit:08x}/0x{pre[1]:08x} "
                f"valid={valid}/1 new=0x{nb:08x}/0x{nl:08x}/0 "
                f"write_resp={resp_rw}/{'/'.join(map(str, resps))} control_pre_lock_landed=1"
            )
            # The lock keeps the range registers "from further modification", and
            # only a reset unlocks it (dma.hjson:338-341): no write after the
            # lock lands, whatever the later RANGE_REGWEN writes are.
            if base != pre[0] or limit != pre[1] or valid != 1:
                self._fail("CHK-DMA-LOCK", line)
            self._pass("CHK-DMA-LOCK", line)

        await attempt("lock", REGWEN_FALSE)
        for v in c.orders[ctx]:
            await attempt(f"0x{v:x}", v)

    async def _l3_lock(self, ctx: str) -> None:
        c = self.cfg_t
        ops = self.ops
        await self._cold_reset()
        open_graded_window(TEST, self.logger)
        if ctx == "idle":
            pre = c.lock_vals[0]
        else:
            pre = (SRAM_BASE, SRAM_LIMIT)
            await ops.wr(_D.addr("ADDR_SPACE_ID"), ASID_SEP)
        await ops.wr(RANGE_BASE, pre[0])
        await ops.wr(RANGE_LIMIT, pre[1])
        await ops.wr(RANGE_VALID, 1 << _VALID_LSB)
        base = await ops.rd(RANGE_BASE)
        limit = await ops.rd(RANGE_LIMIT)
        valid = (await ops.rd(RANGE_VALID) & VALID_MASK) >> _VALID_LSB
        regwen = (await ops.rd(RANGE_REGWEN) & REGWEN_MASK) >> _REGWEN_LSB
        err_seen = "-"
        if ctx == "after_error":
            src, dst = (c.src, c.dst) if c.l3_src_first else (c.dst, c.src)
            await ops.program_transfer(src=src, dst=dst, total=0, chunk=c.zero_chunk)
            await ops.go(opcode=OP_COPY, initial=1)
            _, seen = await self._wait_error(ERR_POLL_BOUND)
            err_seen = str(int(seen))
        ctl = (
            f"ctx={ctx} base=0x{base:08x}/0x{pre[0]:08x} limit=0x{limit:08x}/0x{pre[1]:08x} "
            f"regwen=0x{regwen:x}/0x{REGWEN_TRUE:x} valid={valid}/1 error_seen={err_seen}"
        )
        self.logger.info("CTRL-DMA-LOCK seed=%d %s", c.seed, ctl)
        want_err = "1" if ctx == "after_error" else "-"
        if (base, limit, regwen, valid, err_seen) != (pre[0], pre[1], REGWEN_TRUE, 1, want_err):
            self._ctrl_missing("CTRL-DMA-LOCK", f"CHK-DMA-LOCK control before the lock: {ctl}")
        if ctx == "after_error":
            # In the error state, before the lock, range writes land: so a DUT
            # that refuses them after an error for another reason fails here,
            # not in the graded attempts.
            pre = c.post_err
            await ops.wr(RANGE_BASE, pre[0])
            await ops.wr(RANGE_LIMIT, pre[1])
            pe_base = await ops.rd(RANGE_BASE)
            pe_limit = await ops.rd(RANGE_LIMIT)
            pe_valid = (await ops.rd(RANGE_VALID) & VALID_MASK) >> _VALID_LSB
            pe_regwen = (await ops.rd(RANGE_REGWEN) & REGWEN_MASK) >> _REGWEN_LSB
            pe_st = await ops.read_status()
            pe = (
                f"ctx={ctx} post_error base=0x{pe_base:08x}/0x{pre[0]:08x} "
                f"limit=0x{pe_limit:08x}/0x{pre[1]:08x} valid={pe_valid}/1 "
                f"regwen=0x{pe_regwen:x}/0x{REGWEN_TRUE:x} error={pe_st.error}/1 {pe_st.fmt()}"
            )
            self.logger.info("CTRL-DMA-LOCK seed=%d %s", c.seed, pe)
            if (pe_base, pe_limit, pe_valid, pe_regwen, pe_st.error) != (
                pre[0],
                pre[1],
                1,
                REGWEN_TRUE,
                1,
            ):
                self._ctrl_missing("CTRL-DMA-LOCK", f"CHK-DMA-LOCK control after the error: {pe}")
        await self._lock_attempts(ctx, pre)
        close_graded_window(self.logger)

    async def _bounds_read_back(
        self, ctrl: str, line: str, written: dict[str, int], base: int, limit: int, asid: int
    ) -> None:
        """CTRL-MISSING unless the transfer, range and ASID registers hold the values programmed."""
        want = written | {
            "ENABLED_MEMORY_RANGE_BASE": base,
            "ENABLED_MEMORY_RANGE_LIMIT": limit,
            "RANGE_VALID": 1 << _VALID_LSB,
            "ADDR_SPACE_ID": asid,
        }
        got = {r: await self.ops.rd(_D.addr(r)) & _D.mask32(r) for r in want}
        if got != want:
            self._ctrl_missing(ctrl, f"{line} read_back={got} programmed={want}")

    async def _bounds_start(
        self, initial: int = 1, opcode: int = OP_COPY
    ) -> tuple[DmaStatus, int, tuple[int, int, int]]:
        """GO of the programmed transfer, then STATUS reads until ERROR or CHUNK_DONE.

        Returns (last STATUS, ERROR_CODE, (AR, AW, W) beats).
        """
        tap = SepDmaTap().start()
        await ClockCycles(cocotb.top.clk_i, 1)
        m = tap.mark()
        await self.ops.go(opcode=opcode, initial=initial)
        for _ in range(ERR_POLL_BOUND):
            st = await self.ops.read_status()
            if st.error or st.chunk_done:
                break
        ecode = await self.ops.rd(ERROR_CODE) & ERROR_CODE_MASK
        ev = tap.since(m)
        await tap.stop()
        return st, ecode, (len(ev.ar), len(ev.aw), len(ev.w))

    async def _range_edge(self) -> None:
        """The enabled range holds the whole ASID 0x7 buffer of a transfer with ASID 0xA."""
        c = self.cfg_t
        total = 2 * c.mc_chunk
        for side, asid, buf, bit in (
            ("src", asid_word(ASID_OT, ASID_CTN), c.src, SRC_ERR_MASK),
            ("dst", asid_word(ASID_CTN, ASID_OT), c.dst, DST_ERR_MASK),
        ):
            for name, opcode, chunks, inc, wrap, base_off, limit_off, refused in RANGE_EDGE_CASES:
                await self._cold_reset()
                await self._base_config(total // 4)
                # Each write of a zero fill needs the range too, whatever its ASID, so
                # its destination is the buffer of either side.
                src, dst = (buf, buf) if opcode == OP_ZERO else (c.src, c.dst)
                written = await self.ops.program_transfer(
                    src=src,
                    dst=dst,
                    total=total,
                    chunk=total // chunks,
                    **{f"{side}_inc": inc, f"{side}_wrap": wrap},
                )
                base, limit, initial = buf + base_off, buf + total - 1 + limit_off, 1
                if name == NEXT_CHUNK_CASE:
                    st, ecode, beats = await self._bounds_start()
                    if st.error or not st.chunk_done:
                        self._ctrl_missing(
                            "CTRL-DMA-RANGE-EDGE",
                            f"side={side} first chunk error_code=0x{ecode:x} beats={beats} {st.fmt()}",
                        )
                    base, initial = buf + total // chunks, 0
                await self.ops.program_range(base, limit)
                await self.ops.wr(_D.addr("ADDR_SPACE_ID"), asid)
                line = (
                    f"side={side} case={name} opcode={opcode} buf=0x{buf:08x} total={total} "
                    f"chunk={total // chunks} inc={int(inc)} wrap={int(wrap)} "
                    f"base=0x{base:08x} limit=0x{limit:08x} "
                )
                await self._bounds_read_back(
                    "CTRL-DMA-RANGE-EDGE", line, written, base, limit, asid
                )
                st, ecode, beats = await self._bounds_start(initial, opcode)
                # An accepted start waits on the tied-off port: after its first
                # read of an SRAM source, or before any beat.
                expect = (1, bit, (0, 0, 0)) if refused else (0, 0, (int(side == "src"), 0, 0))
                got = (st.error, ecode, beats)
                line += f"error,error_code,beats={got} expect={expect} busy={st.busy}"
                if got != expect or not (refused or st.busy):
                    self._fail_at_end("CHK-DMA-RANGE-EDGE", line)
                else:
                    self._pass("CHK-DMA-RANGE-EDGE", line)

    async def _total_max(self) -> None:
        """TOTAL_DATA_SIZE up to 2^32 minus the bytes per transaction starts, one more is refused."""
        c = self.cfg_t
        for width_enc, total, asid, error_code in TOTAL_MAX_CASES:
            await self._cold_reset()
            await self._base_config(TOTAL_MAX_CHUNK // 4)
            written = await self.ops.program_transfer(
                src=c.src, dst=c.dst, total=total, chunk=TOTAL_MAX_CHUNK, width_enc=width_enc
            )
            await self.ops.wr(_D.addr("ADDR_SPACE_ID"), asid)
            line = (
                f"width_enc={width_enc} total=0x{total:08x} chunk={TOTAL_MAX_CHUNK} "
                f"asid_word=0x{asid:02x} "
            )
            await self._bounds_read_back(
                "CTRL-DMA-TOTAL-MAX", line, written, SRAM_BASE, SRAM_LIMIT, asid
            )
            st, ecode, beats = await self._bounds_start()
            n = TOTAL_MAX_CHUNK >> width_enc
            expect = (1, 0, error_code, (0, 0, 0)) if error_code else (0, 1, 0, (n, n, n))
            got = (st.error, st.chunk_done, ecode, beats)
            line += f"error,chunk_done,error_code,beats={got} expect={expect}"
            if got != expect:
                self._fail_at_end("CHK-DMA-TOTAL-MAX", line)
            else:
                self._pass("CHK-DMA-TOTAL-MAX", line)

    async def _leg_l3(self) -> None:
        await self._grade_l3_outside()
        await self._l3_lock("idle")
        await self._l3_lock("after_error")
        await self._regwen_nonmubi()

    async def _regwen_nonmubi(self) -> None:
        """RANGE_REGWEN after a first non-MuBi4 write, and whether RANGE_BASE then takes a write."""
        c = self.cfg_t
        ops = self.ops
        await self._cold_reset()
        regwen_pre = (await ops.rd(RANGE_REGWEN) & REGWEN_MASK) >> _REGWEN_LSB
        ub = c.lock_vals[1][0]
        await self._wr_log(RANGE_BASE, ub)
        base_open = await ops.rd(RANGE_BASE)
        resp_rw = await self._wr_log(RANGE_REGWEN, c.nonmubi << _REGWEN_LSB)
        regwen = (await ops.rd(RANGE_REGWEN) & REGWEN_MASK) >> _REGWEN_LSB
        base_pre = await ops.rd(RANGE_BASE)
        nb = c.lock_vals[0][0]
        reach = await self._reach_start()
        resp_b = await self._wr_log(RANGE_BASE, nb)
        base = await ops.rd(RANGE_BASE)
        await self._reach_check(
            reach, "CHK-DMA-REGWEN-NONMUBI", f"written=0x{c.nonmubi:x}", [RANGE_BASE]
        )
        line = (
            f"regwen_before=0x{regwen_pre:x}/0x{REGWEN_TRUE:x} open_base=0x{base_open:08x}/0x{ub:08x} "
            f"written=0x{c.nonmubi:x} "
            f"regwen=0x{regwen:x} write_resp={resp_rw} "
            f"base_before=0x{base_pre:08x}/0x{ub:08x} "
            f"base_written=0x{nb:08x} base=0x{base:08x}/0x{ub:08x} base_resp={resp_b} "
            f"base_landed={int(base == nb)}"
        )
        if regwen_pre != REGWEN_TRUE or base_open != ub or base_pre == nb:
            self._ctrl_missing("CTRL-DMA-REGWEN-NONMUBI", f"CHK-DMA-REGWEN-NONMUBI control: {line}")
        # secure_dma.rdl:149-150: a write from the reset value stores the written
        # value, and any value other than True locks the range.
        if regwen != regwen_after_write(REGWEN_TRUE, c.nonmubi) or (base_pre, base) != (ub, ub):
            self._fail("CHK-DMA-REGWEN-NONMUBI", line)
        self._pass("CHK-DMA-REGWEN-NONMUBI", line)

    async def _size_edge(self) -> None:
        """A copy and a SHA-256 run of 4k+2 bytes at width encoding 2 (CHK-DMA-SIZE-EDGE, -HASH)."""
        c = self.cfg_t
        ops = self.ops
        size = c.edge_size
        await self._cold_reset()
        await self._base_config(MAX_BYTES // 4)
        tap = SepDmaTap().start()
        await ClockCycles(cocotb.top.clk_i, 1)
        m = tap.mark()
        await ops.program_transfer(src=c.src, dst=c.dst, total=size, chunk=size, width_enc=2)
        await ops.go(opcode=OP_COPY, initial=1)
        st, ended = await self._poll_end(size)
        ecode = await ops.rd(ERROR_CODE)
        ev = tap.since(m)
        await tap.stop()
        g = c.guard
        img = await self.mem.read(c.dst - g, (MAX_BYTES + 2 * g) // 4)
        data = b"".join(w.to_bytes(4, "little") for w in img)
        msg = b"".join(w.to_bytes(4, "little") for w in c.words)
        changed = [i - g for i, x in enumerate(data) if x != c.sentinel]
        data_ok = int(data[g : g + size] == msg[:size])
        self.logger.info(
            "INFO-DMA-SIZE-EDGE chk=CHK-DMA-SIZE-EDGE seed=%d leg=copy size=%d width_enc=2 "
            "error_code=0x%x aw=%d w=%d last_wstrb=%s",
            c.seed,
            size,
            ecode,
            len(ev.aw),
            len(ev.w),
            "-" if not ev.w or ev.w[-1].strb is None else f"0x{ev.w[-1].strb:x}",
        )
        line = (
            f"leg=copy size={size} ended={int(ended)}/1 done={st.done}/1 error={st.error}/0 "
            f"footprint_bytes={len(changed)}/{size} "
            f"first_changed_byte={changed[0] if changed else '-'}/0 "
            f"last_changed_byte={changed[-1] if changed else '-'}/{size - 1} data_ok={data_ok}"
        )
        if not ended or not st.done or st.error or changed != list(range(size)) or not data_ok:
            self._fail("CHK-DMA-SIZE-EDGE", line)
        self._pass("CHK-DMA-SIZE-EDGE", line)

        await self._cold_reset()
        await self._base_config(MAX_BYTES // 4)
        digest_pre = await ops.read_digest(8)
        await ops.program_transfer(src=c.src, dst=c.dst, total=size, chunk=size, width_enc=2)
        await ops.go(opcode=OP_SHA256, initial=1)
        st, ended = await self._poll_end(size)
        for _ in range(VALID_POLL_BOUND):
            if st.digest_valid or not (ended and st.done):
                break
            st = await ops.read_status()
        ecode = await ops.rd(ERROR_CODE)
        digest = await ops.read_digest(8)
        rounded = -(-size // 4) * 4
        gold = {n: digest_words(sha2_bytes(msg[:n], 256), "be") for n in (size, rounded)}
        self.logger.info(
            "INFO-DMA-SIZE-EDGE chk=CHK-DMA-SIZE-EDGE-HASH seed=%d leg=hash opcode=%d size=%d "
            "width_enc=2 error_code=0x%x eq_sha256_word_rounded=%d",
            c.seed,
            OP_SHA256,
            size,
            ecode,
            int(digest == gold[rounded]),
        )
        line = (
            f"leg=hash opcode={OP_SHA256} size={size} ended={int(ended)}/1 done={st.done}/1 "
            f"error={st.error}/0 "
            f"digest_valid={st.digest_valid}/1 eq_sha256_size={int(digest == gold[size])}/1 "
            f"digest={','.join(f'0x{w:08x}' for w in digest)}"
        )
        if digest_pre == gold[size]:
            self._ctrl_missing("CTRL-DMA-SIZE-EDGE-HASH", f"digest before GO equals golden {line}")
        self.logger.info(
            "CTRL-DMA-SIZE-EDGE-HASH PASS seed=%d size=%d eq_golden_before=0/0 digest_before=%s",
            c.seed,
            size,
            ",".join(f"0x{w:08x}" for w in digest_pre),
        )
        if not ended or not st.done or st.error or not st.digest_valid or digest != gold[size]:
            self._fail("CHK-DMA-SIZE-EDGE-HASH", line)
        self._pass("CHK-DMA-SIZE-EDGE-HASH", line)

    # ---- L5 ------------------------------------------------------------------
    async def _l5_copy(
        self, asid: int, addrs: dict[str, int] | None = None, readback: tuple[str, ...] = ()
    ) -> tuple[DmaStatus, int | None, int, int]:
        """The L5 copy with ADDR_SPACE_ID ``asid``.

        ``addrs`` replaces the SRAM source or destination with the tied-side
        address (``src``/``src_hi`` or ``dst``/``dst_hi``). Each register named in
        ``readback`` is read before GO into ``l5_rb`` (name -> (written, read),
        both under the RDL field mask). Returns (last STATUS, index of the first
        STATUS read with DONE or None, STATUS reads with ERROR, window in STATUS
        reads).
        """
        c = self.cfg_t
        ops = self.ops
        await ops.wr(_D.addr("ADDR_SPACE_ID"), asid)
        written = await ops.program_transfer(
            **{"src": c.src, "dst": c.dst, **(addrs or {})}, total=c.hi_size, chunk=c.hi_size
        )
        self.l5_written = {"ADDR_SPACE_ID": asid, **written}
        self.l5_rb = {
            r: (self.l5_written[r] & _D.mask32(r), (await ops.rd(_D.addr(r))) & _D.mask32(r))
            for r in readback
        }
        await ops.go(opcode=OP_COPY, initial=1)
        window = ops.done_bound(c.hi_size)
        st, first_done, err_reads = None, None, 0
        for i in range(1, window + 1):
            st = await ops.read_status()
            err_reads += st.error
            if st.done:
                first_done = i
                break
        return st, first_done, err_reads, window

    async def _l5_image(self) -> int:
        """Destination words of the L5 copy that differ from the source."""
        c = self.cfg_t
        img = await self.mem.read(c.dst, c.hi_size // 4)
        return sum(1 for got, w in zip(img, c.words) if got != w)

    async def _l5_control(self) -> tuple[int, int | None, int]:
        """The L5 copy with both ASID 0x7; returns (ok, DONE read index, window)."""
        await self._cold_reset()
        await self._base_config(self.cfg_t.hi_size // 4)
        st, ctl_done_at, _, window = await self._l5_copy(ASID_SEP)
        ctl_mism = await self._l5_image()
        ok = int(ctl_done_at is not None and not st.error and ctl_mism == 0)
        self.logger.info(
            "CTRL-DMA-ASID-TIEOFF LOG seed=%d size=%d control_ok=%d done_read=%s window=%d "
            "mismatch=%d %s",
            self.cfg_t.seed,
            self.cfg_t.hi_size,
            ok,
            ctl_done_at,
            window,
            ctl_mism,
            st.fmt(),
        )
        return ok, ctl_done_at, window

    async def _wait_aborted(self) -> tuple[DmaStatus, int | None, int]:
        """Read STATUS up to ABORT_POLL_BOUND times for ABORTED.

        Returns (last STATUS, index of the first read with ABORTED or None,
        STATUS reads with DONE).
        """
        ab, ab_at, done_reads = None, None, 0
        for i in range(1, ABORT_POLL_BOUND + 1):
            ab = await self.ops.read_status()
            done_reads += ab.done
            if ab.aborted:
                ab_at = i
                break
        return ab, ab_at, done_reads

    async def _l5_abort_control(self) -> tuple[int, int | None]:
        """ABORT of an ASID 0x7 copy in flight; returns (ok, ABORTED read index)."""
        c = self.cfg_t
        ops = self.ops
        await self._cold_reset()
        await self._base_config(MAX_BYTES // 4)
        await ops.program_transfer(src=c.src, dst=c.dst, total=MAX_BYTES, chunk=MAX_BYTES)
        await ops.go(opcode=OP_COPY, initial=1)
        pre = await ops.read_status()
        await ops.abort()
        ab, ab_at, done_reads = await self._wait_aborted()
        mid = int(pre.busy == 1 and pre.done == 0 and pre.aborted == 0)
        ok = int(mid and ab_at is not None and done_reads == 0)
        self.logger.info(
            "CTRL-DMA-TIEOFF-ABORT seed=%d size=%d control_ok=%d mid_transfer=%d "
            "aborted_read=%s bound=%d done_reads=%d before_abort[%s] last[%s]",
            c.seed,
            MAX_BYTES,
            ok,
            mid,
            ab_at,
            ABORT_POLL_BOUND,
            done_reads,
            pre.fmt(),
            ab.fmt(),
        )
        return ok, ab_at

    async def _l5_trial(
        self, side: str, asid: int, which: str | None = None, flip: bool = False
    ) -> tuple[str, bool, int | None, int, DmaStatus]:
        """One L5 trial.

        ``which`` (``a`` or ``not_a``) puts the drawn tied-side address on the
        tied side, else the SRAM address; ``flip`` complements the first source
        word, the data of the one write beat a tied destination receives. Only
        the trials with the SRAM address run the CFG_REGWEN writes. Returns (PASS
        line, no DONE in the window, ABORTED read index, 1 if the STATUS read
        just before the ABORT shows the start active, that STATUS).
        """
        c = self.cfg_t
        ops = self.ops
        word = asid_word(asid, ASID_OT) if side == "src" else asid_word(ASID_OT, asid)
        addrs, tied = None, ""
        if which is not None:
            addr, hi = c.l5_addr(asid, which)
            addrs = {side: addr, f"{side}_hi": hi}
            tied = f"tied_addr={which}:0x{hi:08x}_{addr:08x} flip_word0={int(flip)} "
        await self._cold_reset()
        await self._base_config(c.hi_size // 4)
        if flip:
            await self.mem.fill(c.src, [~c.words[0] & ALL_ONES])
        open_graded_window(TEST, self.logger)
        rb_regs = (
            ("ADDR_SPACE_ID", f"{side.upper()}_ADDR_LO", f"{side.upper()}_ADDR_HI") if addrs else ()
        )
        if flip:
            w0 = (await self.mem.read(c.src, 1))[0]
        st, tie_done_at, err_reads, window = await self._l5_copy(word, addrs, rb_regs)
        if addrs:
            rb_line = " ".join(f"{r}=0x{g:x}/0x{w:x}" for r, (w, g) in self.l5_rb.items())
            bad = [r for r, (w, g) in self.l5_rb.items() if w != g]
            if flip:
                rb_line += f" src_word0=0x{w0:08x}/0x{~c.words[0] & ALL_ONES:08x}"
                if w0 != ~c.words[0] & ALL_ONES:
                    bad.append("src_word0")
            head = f"side={side} asid=0x{asid:x} tied_addr={which}"
            if bad:
                self._ctrl_missing("CTRL-DMA-L5-TIED-ADDR", f"{head} {rb_line} mismatch={bad}")
            self.logger.info("CTRL-DMA-L5-TIED-ADDR PASS seed=%d %s %s", c.seed, head, rb_line)
            tied += f"readback[{rb_line}] "
        ecode = await ops.rd(ERROR_CODE)
        # The tied-off start does not complete (dma.adoc:75), so the ABORT hits an
        # ongoing operation and sets STATUS.ABORTED once complete
        # (dma.hjson:527-528; programmers_guide.md:43-45): graded in _leg_l5.
        # BUSY=1 just before the ABORT shows the start is active (dma.hjson:617).
        tie_pre = await ops.read_status()
        tie_active = int(tie_pre.busy == 1 and tie_pre.done == 0 and tie_pre.aborted == 0)
        regwen = (await ops.rd(CFG_REGWEN) & CFG_REGWEN_MASK) >> _CFG_REGWEN_LSB
        reg_line = (
            f"side={side} asid=0x{asid:x} cfg_regwen=0x{regwen:x} expect=0x{CFG_REGWEN_FALSE:x} "
            f"busy={tie_pre.busy}"
        )
        if tie_active and regwen != CFG_REGWEN_FALSE:
            self._ctrl_missing("CTRL-DMA-REGWEN-CLR", f"CHK-DMA-REGWEN-CLR control: {reg_line}")
        self.logger.info("CTRL-DMA-REGWEN-CLR seed=%d %s", c.seed, reg_line)
        if tie_active and which is None:
            await self._cfg_lock(side, asid)
        await ops.abort()
        ab, ab_at, _ = await self._wait_aborted()
        if flip:
            await self.mem.fill(c.src, c.words[:1])
        # Recovery with no reset, logged only: no text states that the DMA
        # accepts a new copy after the abort. Every trial starts from a cold reset.
        await ops.clean_state()
        await ops.wr(CONTROL, control_word())
        await self._sentinel_dst()
        rst, rec_done_at, _, _ = await self._l5_copy(ASID_SEP)
        rec_mism = await self._l5_image()
        close_graded_window(self.logger)
        rec_ok = rec_done_at is not None and not rst.error and rec_mism == 0
        self.logger.info(
            "INFO-DMA-ASID-TIEOFF seed=%d side=%s asid=0x%x error_reads=%d error_code=0x%x "
            "aborted_read=%s busy_after_abort=%d abort_reads_bound=%d "
            "recovery_done=%d recovery_mismatch=%d last[%s] after_abort[%s]",
            c.seed,
            side,
            asid,
            err_reads,
            ecode,
            ab_at,
            ab.busy,
            ABORT_POLL_BOUND,
            int(rec_ok),
            rec_mism,
            st.fmt(),
            ab.fmt(),
        )
        line = (
            f"side={side} asid=0x{asid:x} asid_word=0x{word:02x} {tied}done_read={tie_done_at} "
            f"window={window} @@CTRL@@"
        )
        return line, tie_done_at is None, ab_at, tie_active, tie_pre

    def _cfg_lock_plan(self, asid_word_v: int) -> list[tuple[str, int, int, int]]:
        """(name, address, mask, complement) of each CFG_REGWEN-protected word.

        The complement is that of the value the L5 copy programs, or of the
        reset value for a register it does not write.
        """
        vals = {**self.l5_written, "ADDR_SPACE_ID": asid_word_v}
        return [(n, a, m, ~vals.get(n, rst) & m) for n, a, m, rst in CFG_LOCK_WORDS]

    async def _cfg_lock(self, side: str, asid: int) -> None:
        """While the tied-off start holds BUSY, no protected write lands; INTR_ENABLE does."""
        c = self.cfg_t
        ops = self.ops
        ctx = f"side={side} asid=0x{asid:x}"
        ien_pre = await ops.rd(INTR_ENABLE)
        ien_new = ~ien_pre & INTR_EN_ALL
        await ops.wr(INTR_ENABLE, ien_new)
        ien_rb = await ops.rd(INTR_ENABLE)
        await ops.wr(INTR_ENABLE, ien_pre)
        ien_back = await ops.rd(INTR_ENABLE)
        open_line = (
            f"leg=busy {ctx} intr_enable_written=0x{ien_new:x} readback=0x{ien_rb:x} "
            f"restored=0x{ien_back:x}/0x{ien_pre:x}"
        )
        if (ien_rb, ien_back) != (ien_new, ien_pre):
            self._ctrl_missing("CTRL-DMA-CFG-LOCK-OPEN", open_line)
        self.logger.info("CTRL-DMA-CFG-LOCK-OPEN PASS seed=%d %s", c.seed, open_line)
        word = self.l5_written["ADDR_SPACE_ID"]
        got = []
        plan = self._cfg_lock_plan(word)
        reach = await self._reach_start()
        for name, addr, mask, comp in plan:
            pre = await ops.rd(addr)
            if pre & mask == comp:
                self._ctrl_missing(
                    "CTRL-DMA-CFG-LOCK-OPEN",
                    f"CHK-DMA-CFG-LOCK {ctx} reg={name}: the pre-write read 0x{pre:x} "
                    f"equals the complement, so a landed write would not show",
                )
            resp = await self._wr_log(addr, comp)
            got.append((name, mask, comp, pre, resp, await ops.rd(addr)))
        await self._reach_check(reach, "CHK-DMA-CFG-LOCK", ctx, [addr for _, addr, _, _ in plan])
        st = await ops.read_status()
        regwen = (await ops.rd(CFG_REGWEN) & CFG_REGWEN_MASK) >> _CFG_REGWEN_LSB
        if not st.busy or regwen != CFG_REGWEN_FALSE:
            self._ctrl_missing(
                "CTRL-DMA-CFG-LOCK-OPEN",
                f"CHK-DMA-CFG-LOCK {ctx}: the start left BUSY or CFG_REGWEN changed during "
                f"the protected writes cfg_regwen=0x{regwen:x} {st.fmt()}",
            )
        self.logger.info(
            "CTRL-DMA-CFG-LOCK-OPEN PASS seed=%d leg=busy_after %s busy=%d/1 cfg_regwen=0x%x/0x%x",
            c.seed,
            ctx,
            st.busy,
            regwen,
            CFG_REGWEN_FALSE,
        )
        self.logger.info(
            "INFO-DMA-CFG-LOCK-RESP LOG seed=%d %s %s",
            c.seed,
            ctx,
            " ".join(f"{name}={resp}" for name, _, _, _, resp, _ in got),
        )
        for name, mask, comp, pre, resp, rb in got:
            hrw = name in CFG_LOCK_HRW
            line = (
                f"{ctx} reg={name} grade={'not_written' if hrw else 'held'} "
                f"pre=0x{pre & mask:x} written=0x{comp:x} readback=0x{rb & mask:x} "
                f"mask=0x{mask:x} resp={resp}"
            )
            ok = rb & mask != comp if hrw else rb & mask == pre & mask
            if not ok:
                self._fail("CHK-DMA-CFG-LOCK", line)
            self._pass("CHK-DMA-CFG-LOCK", line)

    async def _cfg_lock_landing(self) -> None:
        """At idle after a cold reset, every complement written by the busy trials lands."""
        c = self.cfg_t
        ops = self.ops
        await self._cold_reset()
        regwen = (await ops.rd(CFG_REGWEN) & CFG_REGWEN_MASK) >> _CFG_REGWEN_LSB
        plans = [
            self._cfg_lock_plan(asid_word(a, ASID_OT) if s == "src" else asid_word(ASID_OT, a))
            for s, a in ASID_TIEOFF
        ]
        resets = {n: rst for n, _, _, rst in CFG_LOCK_WORDS}
        bad = []
        n_words = 0
        for i, plan in enumerate(plans):
            for name, addr, mask, comp in plan:
                if i and name != "ADDR_SPACE_ID":
                    continue
                if comp == resets[name] & mask:
                    bad.append(f"{name}:complement_equals_reset=0x{comp:x}")
                await ops.wr(addr, comp)
                rb = await ops.rd(addr) & mask
                n_words += 1
                if rb != comp:
                    bad.append(f"{name}:written=0x{comp:x}:readback=0x{rb:x}")
        line = (
            f"leg=idle cfg_regwen=0x{regwen:x}/0x{CFG_REGWEN_TRUE:x} writes={n_words} "
            f"words={len(CFG_LOCK_WORDS)} not_landed={','.join(bad) or '-'}"
        )
        if regwen != CFG_REGWEN_TRUE or bad:
            self._ctrl_missing("CTRL-DMA-CFG-LOCK-OPEN", f"CHK-DMA-CFG-LOCK control: {line}")
        self.logger.info("CTRL-DMA-CFG-LOCK-OPEN PASS seed=%d %s", c.seed, line)

    async def _leg_l5(self) -> None:
        ctl_ok, ctl_done_at, ctl_window = await self._l5_control()
        if not ctl_ok:
            self._ctrl_missing(
                "CTRL-DMA-ASID-TIEOFF",
                f"CHK-DMA-ASID-TIEOFF control: the ASID 0x7 copy done_read={ctl_done_at} "
                f"window={ctl_window}",
            )
        ab_ok, ab_ctl_at = await self._l5_abort_control()
        if not ab_ok:
            self._ctrl_missing(
                "CTRL-DMA-TIEOFF-ABORT",
                f"CHK-DMA-TIEOFF-ABORT control: the ABORT of the ASID 0x7 copy "
                f"aborted_read={ab_ctl_at} bound={ABORT_POLL_BOUND}",
            )
        trials = [(side, asid, None, False) for side, asid in ASID_TIEOFF] + [
            (side, asid, which, flip)
            for asid, specs in L5_ADDR_TRIALS.items()
            for side, which, flip in specs
        ]
        for side, asid, which, flip in trials:
            line, no_done, ab_at, tie_active, tie_pre = await self._l5_trial(
                side, asid, which, flip
            )
            line = line.replace(
                "@@CTRL@@", f"control_done_read={ctl_done_at}/{ctl_window} control_ok={ctl_ok}"
            )
            if not no_done:
                self._fail("CHK-DMA-ASID-TIEOFF", line)
            self._pass("CHK-DMA-ASID-TIEOFF", line)
            ab_line = (
                f"side={side} asid=0x{asid:x} tied_addr={which or 'sram'} flip_word0={int(flip)} "
                f"busy_before_abort={tie_pre.busy} "
                f"aborted_read={ab_at} bound={ABORT_POLL_BOUND} "
                f"control_aborted_read={ab_ctl_at}/{ABORT_POLL_BOUND} control_ok={ab_ok}"
            )
            if not tie_active:
                self._ctrl_missing(
                    "CTRL-DMA-TIEOFF-ABORT",
                    f"CHK-DMA-TIEOFF-ABORT control: the tied-off start is not active "
                    f"before the ABORT {ab_line} before_abort[{tie_pre.fmt()}]",
                )
            if ab_at is None:
                self._fail("CHK-DMA-TIEOFF-ABORT", ab_line)
            self._pass("CHK-DMA-TIEOFF-ABORT", ab_line)
        await self._cfg_lock_landing()

    # ---- shard 6: both-tied address spaces -----------------------------------
    async def _tieoff_copy(self, word: int) -> tuple[DmaTapMark, dict[str, int]]:
        """Program the L5 copy with ADDR_SPACE_ID ``word``, read it back and write GO.

        Returns the tap mark taken before GO and the read-back of the transfer
        registers (SRC/DST_ADDR_LO/HI and CHUNK_DATA_SIZE, read before GO).
        """
        c = self.cfg_t
        ops = self.ops
        await ops.wr(_D.addr("ADDR_SPACE_ID"), word)
        await ops.program_transfer(src=c.src, dst=c.dst, total=c.hi_size, chunk=c.hi_size)
        rb = {
            r: await ops.rd(_D.addr(r)) & _D.mask32(r)
            for r in ("SRC_ADDR_LO", "SRC_ADDR_HI", "DST_ADDR_LO", "DST_ADDR_HI", "CHUNK_DATA_SIZE")
        }
        m = self.tap.mark()
        await ops.go(opcode=OP_COPY, initial=1)
        return m, rb

    def _rises(self, m: DmaTapMark, name: str) -> list[int]:
        """Clocks after ``m`` at which STATUS bit ``name`` rose on the status tap."""
        return [clk for clk, n, lvl in self.tap.ev.status_edges[m.n[4] :] if n == name and lvl]

    async def _tieoff_ctl(self) -> tuple[bool, int | None]:
        """The L5 copy with both ASID 0x7 from a cold reset.

        Returns whether it raised DONE inside TIEOFF_CTL_BOUND clocks with no
        ERROR and copied the source with AR, AW and W beats on the DMA master
        tap, and the clocks from the mark before GO to the DONE rise.
        """
        c = self.cfg_t
        await self._cold_reset()
        self.tap = SepDmaTap().start()
        await self._base_config(c.hi_size // 4)
        m, _ = await self._tieoff_copy(ASID_SEP)
        await self._clk_wait(lambda: bool(self._rises(m, "done")), TIEOFF_CTL_BOUND)
        done = self._rises(m, "done")
        err = self._rises(m, "error")
        mism = await self._l5_image()
        ev = self.tap.since(m)
        await self.tap.stop()
        clocks = done[0] - m.clk if done else None
        ok = bool(done and ev.ar and ev.aw and ev.w) and not err and mism == 0
        self.logger.info(
            "CTRL-DMA-TIEOFF-BOTH LOG seed=%d control asid_word=0x%02x size=%d done_clocks=%s "
            "error_rises=%d mismatch=%d ar=%d aw=%d w=%d bound=%d",
            c.seed,
            ASID_SEP,
            c.hi_size,
            clocks,
            len(err),
            mism,
            len(ev.ar),
            len(ev.aw),
            len(ev.w),
            TIEOFF_CTL_BOUND,
        )
        return ok, clocks

    async def _tieoff_both_trial(
        self, src_asid: int, dst_asid: int, neg: bool, window: int
    ) -> None:
        """A start with both sides on a tied-off address space, from a cold reset."""
        c = self.cfg_t
        ops = self.ops
        word = ASID_SEP if neg else asid_word(src_asid, dst_asid)
        await self._cold_reset()
        self.tap = SepDmaTap().start()
        await self._base_config(c.hi_size // 4)
        m, rb = await self._tieoff_copy(word)
        await ClockCycles(cocotb.top.clk_i, window)
        err_rises = self._rises(m, "error")
        asid_rb = await ops.rd(_D.addr("ADDR_SPACE_ID")) & _D.mask32("ADDR_SPACE_ID")
        base = await ops.rd(RANGE_BASE) & _D.mask32("ENABLED_MEMORY_RANGE_BASE")
        limit = await ops.rd(RANGE_LIMIT) & _D.mask32("ENABLED_MEMORY_RANGE_LIMIT")
        valid = (await ops.rd(RANGE_VALID) & VALID_MASK) >> _VALID_LSB
        ecode = await ops.rd(ERROR_CODE)
        pre = await ops.read_status()
        active = int(pre.busy == 1 and pre.done == 0 and pre.aborted == 0)
        await ops.abort()
        ab, ab_at, _ = await self._wait_aborted()
        await ops.wr(STATUS, ST_ABORTED)
        ab_clr = await ops.read_status()
        ev = self.tap.since(m)
        await self.tap.stop()
        done = ev.rises("done")
        g = c.guard
        img = await self.mem.read(c.dst - g, (c.hi_size + 2 * g) // 4)
        changed = sum(1 for w in img if w != _word(c.sentinel))
        head = f"src_asid=0x{src_asid:x} dst_asid=0x{dst_asid:x} asid_word=0x{word:02x}"
        self.logger.info(
            "INFO-DMA-TIEOFF-BOTH seed=%d %s error_rises=%d error_code=0x%x busy_after_abort=%d "
            "before_abort[%s] after_abort[%s]",
            c.seed,
            head,
            len(err_rises),
            ecode,
            ab.busy,
            pre.fmt(),
            ab.fmt(),
        )
        line = (
            f"{head} size={c.hi_size} done_rises={len(done)}/0 window_clocks={window} "
            f"aborted_read={ab_at} bound={ABORT_POLL_BOUND} "
            f"aborted_after_w1c={ab_clr.aborted}/0 "
            f"ar={len(ev.ar)}/0 aw={len(ev.aw)}/0 w={len(ev.w)}/0 "
            f"dst_changed_words={changed}/0 dst_words={len(img)}"
        )
        if done or ab_at is None or ab_clr.aborted or ev.ar or ev.aw or ev.w or changed:
            self._fail("CHK-DMA-TIEOFF-BOTH", line)
        self._pass("CHK-DMA-TIEOFF-BOTH", line)
        t_dst, t_src = range_terms(
            asid_rb, rb["SRC_ADDR_LO"], rb["DST_ADDR_LO"], rb["CHUNK_DATA_SIZE"], base, limit
        )
        aim = (
            f"{head} asid_readback=0x{asid_rb:02x} src=0x{rb['SRC_ADDR_LO']:08x} "
            f"dst=0x{rb['DST_ADDR_LO']:08x} src_hi=0x{rb['SRC_ADDR_HI']:x} "
            f"dst_hi=0x{rb['DST_ADDR_HI']:x} chunk={rb['CHUNK_DATA_SIZE']} "
            f"range=0x{base:08x}..0x{limit:08x} range_valid={valid} "
            f"dst_check={','.join(map(str, t_dst))} src_check={','.join(map(str, t_src))} "
            f"expect=1,0,0 before_abort[{pre.fmt()}]"
        )
        hit = (
            asid_rb == word
            and t_dst == (1, 0, 0)
            and t_src == (1, 0, 0)
            and rb["SRC_ADDR_HI"] == 0
            and rb["DST_ADDR_HI"] == 0
            and valid == 1
            and active
        )
        if not hit:
            self._ctrl_missing("CTRL-DMA-TIEOFF-BOTH", aim)
        self.logger.info("CTRL-DMA-TIEOFF-BOTH PASS seed=%d %s", c.seed, aim)

    async def _leg_tieoff_both(self) -> None:
        """Both sides tied off: SRC_ASID 0xA with DST_ASID 0x9, then swapped."""
        neg = NEG_TIEOFF_BOTH in cocotb.plusargs
        if neg:
            self.logger.info(
                "INFO-NEG-CONTROL: +%s starts each both-tied copy with ADDR_SPACE_ID 0x77; "
                "CHK-DMA-TIEOFF-BOTH must fail",
                NEG_TIEOFF_BOTH,
            )
        ok, clocks = await self._tieoff_ctl()
        if not ok or clocks is None:
            self._ctrl_missing(
                "CTRL-DMA-TIEOFF-BOTH",
                f"CHK-DMA-TIEOFF-BOTH control: the ASID 0x7 copy is not clean, "
                f"done_clocks={clocks} bound={TIEOFF_CTL_BOUND}",
            )
        window = TIEOFF_WINDOW_MULT * clocks
        for src_asid, dst_asid in TIEOFF_BOTH:
            await self._tieoff_both_trial(src_asid, dst_asid, neg, window)

    # ---- shard 6: slow write response of an inline hash ---------------------
    @staticmethod
    async def _clk_wait(pred, bound: int) -> bool:
        """Wait up to ``bound`` clocks for ``pred``; returns whether it held."""
        clk = cocotb.top.clk_i
        for _ in range(bound):
            if pred():
                return True
            await RisingEdge(clk)
        return pred()

    async def _slow_b_hold(self, m: DmaTapMark, off: int, rec: dict) -> None:
        """Hold the outbound write response of word SLOW_B_WORD for ``off`` clocks.

        ``smn_outbound_resp_hold_i`` rises after the write response of the word
        before it and falls ``off`` clocks after the AW handshake of the word
        on the DMA master tap. Each wait is bounded and names its handshake in
        ``rec["timeout"]``; the hold always ends at 0.
        """
        tap = self.tap
        dut = cocotb.top
        _ar0, aw0, _w0, b0, _s0 = m.n
        try:
            if not await self._clk_wait(
                lambda: len(tap.ev.b) - b0 >= SLOW_B_WORD, SLOW_B_STEP_BOUND
            ):
                rec["timeout"] = f"B_of_word_{SLOW_B_WORD - 1}"
                return
            dut.smn_outbound_resp_hold_i.value = 1
            rec["b_at_hold"] = len(tap.ev.b) - b0
            if not await self._clk_wait(
                lambda: len(tap.ev.aw) - aw0 > SLOW_B_WORD, SLOW_B_STEP_BOUND
            ):
                rec["timeout"] = f"AW_of_word_{SLOW_B_WORD}"
                return
            aw_clk = tap.ev.aw[aw0 + SLOW_B_WORD].clk
            if not await self._clk_wait(lambda: tap.clk >= aw_clk + off, SLOW_B_STEP_BOUND):
                rec["timeout"] = "release_clock"
                return
            rec["release_clk"] = tap.clk
        finally:
            dut.smn_outbound_resp_hold_i.value = 0

    async def _slow_b_run(self, off: int | None, run: int, tag: str) -> dict:
        """One inline SHA-256 copy to the outbound window, graded by CHK-DMA-HASH-SLOW-B.

        ``off`` None leaves the write responses free. Returns the clocks of the
        DMA master tap: ``aw`` and ``b`` of word SLOW_B_WORD, ``ar`` of the
        word after it, and the hold record.
        """
        c = self.cfg_t
        ops = self.ops
        tap = self.tap
        words = [*c.slow_b_words, c.slow_b_last[run]]
        msg = b"".join(w.to_bytes(4, "little") for w in words)
        gold = digest_words(sha2_bytes(msg, 256), "be")
        src_words = list(words)
        if self.slow_b_neg:
            src_words[SLOW_B_WORD] = ~src_words[SLOW_B_WORD] & ALL_ONES
        await self.mem.fill(c.src, src_words)
        digest_pre = await ops.read_digest(8)
        await ops.program_transfer(
            src=c.src, dst=c.slow_b_dst, total=SLOW_B_BYTES, chunk=SLOW_B_BYTES, width_enc=2
        )
        m = tap.mark()
        m_wd = self.wdata.mark()
        rec: dict = {}
        hold = cocotb.start_soon(self._slow_b_hold(m, off, rec)) if off is not None else None
        await ops.go(opcode=OP_SHA256, initial=1)
        s0 = m.n[4]

        def ended() -> bool:
            return any(lvl and n in ("done", "error") for _c, n, lvl in tap.ev.status_edges[s0:])

        end_seen = await self._clk_wait(ended, SLOW_B_END_BOUND)
        if hold is not None:
            await hold
        st = await ops.read_status()
        for _ in range(VALID_POLL_BOUND):
            if st.digest_valid or not st.done:
                break
            st = await ops.read_status()
        ecode = await ops.rd(ERROR_CODE)
        digest = await ops.read_digest(8)
        ev = tap.since(m)
        beats = self.wdata.since(m_wd)
        await ops.wr(STATUS, ST_DONE)
        st_clr = await ops.read_status()
        exp_aw = [c.slow_b_dst + 4 * k for k in range(SLOW_B_WORDS)]
        got_aw = [x.addr for x in ev.aw]
        data_bad = 0
        strb_bad = sum(
            1
            for k, beat in enumerate(ev.w[:SLOW_B_WORDS])
            if beat.strb != 0xF << ((c.slow_b_dst + 4 * k) % BUS_BYTES)
        )
        for k, lanes in enumerate(beats[:SLOW_B_WORDS]):
            o = (c.slow_b_dst + 4 * k) % BUS_BYTES
            if tuple(lanes[o : o + 4]) != tuple(words[k].to_bytes(4, "little")):
                data_bad += 1
        stuck = rec.get("timeout") or ("-" if end_seen else "DONE_or_ERROR_rise")
        line = (
            f"run={tag} off={off if off is not None else 'free'} size={SLOW_B_BYTES} "
            f"timeout={stuck} "
            f"dst=0x{c.slow_b_dst:08x} end_seen={int(end_seen)} done={st.done}/1 "
            f"error={st.error}/0 error_code=0x{ecode:x}/0x0 digest_valid={st.digest_valid}/1 "
            f"eq_sha256={int(digest == gold)}/1 aw_ok={int(got_aw == exp_aw)}/1 "
            f"w_beats={len(beats)}/{SLOW_B_WORDS} data_bad_words={data_bad}/0 "
            f"strb_bad_beats={strb_bad}/0 "
            f"done_after_w1c={st_clr.done}/0 digest={','.join(f'0x{w:08x}' for w in digest)}"
        )
        if digest_pre == gold:
            self._ctrl_missing("CTRL-DMA-HASH-SLOW-B", f"digest before GO equals golden {line}")
        self.logger.info(
            "CTRL-DMA-HASH-SLOW-B PASS seed=%d run=%s eq_golden_before=0/0 digest_before=%s",
            c.seed,
            tag,
            ",".join(f"0x{w:08x}" for w in digest_pre),
        )
        ok = (
            end_seen
            and st.done == 1
            and st.error == 0
            and ecode == 0
            and st.digest_valid == 1
            and digest == gold
            and got_aw == exp_aw
            and len(beats) == SLOW_B_WORDS
            and len(ev.w) == SLOW_B_WORDS
            and data_bad == 0
            and strb_bad == 0
            and st_clr.done == 0
        )
        if not ok:
            self._fail("CHK-DMA-HASH-SLOW-B", line)
        self._pass("CHK-DMA-HASH-SLOW-B", line)
        t = {
            "aw": ev.aw[SLOW_B_WORD].clk if len(ev.aw) > SLOW_B_WORD else None,
            "b": ev.b[SLOW_B_WORD].clk if len(ev.b) > SLOW_B_WORD else None,
            "ar": ev.ar[SLOW_B_WORD + 1].clk if len(ev.ar) > SLOW_B_WORD + 1 else None,
            **rec,
        }
        gap = None if None in (t["ar"], t["b"]) else t["ar"] - t["b"]
        t["gap"] = gap
        t["b_rel"] = None if None in (t["aw"], t["b"]) else t["b"] - t["aw"]
        self.logger.info(
            "INFO-DMA-HASH-SLOW-B seed=%d run=%s off=%s aw_clk=%s b_clk=%s next_ar_clk=%s "
            "b_after_aw=%s next_ar_after_b=%s release_clk=%s b_at_hold=%s timeout=%s b_resp=%s",
            c.seed,
            tag,
            off,
            t["aw"],
            t["b"],
            t["ar"],
            t["b_rel"],
            gap,
            t.get("release_clk"),
            t.get("b_at_hold"),
            t.get("timeout", "-"),
            ",".join(str(x.resp) for x in ev.b),
        )
        return t

    async def _leg_slow_b(self) -> None:
        """Inline SHA-256 copy whose word-16 write response lands as the SHA-2 engine takes it.

        Two late runs hold the response past the engine wait and give the
        clocks from that response to the next read (``gap``) and from the hold
        release to the response (``lat``). A free run, whose response comes
        before the engine takes the word, gives the engine clock: the next
        read follows it by ``gap``. The aimed runs release the hold so the
        response lands on that clock; a run hits when its response is on that
        clock and the next read follows it by ``gap``.
        """
        c = self.cfg_t
        self.slow_b_neg = NEG_SLOW_B in cocotb.plusargs
        if self.slow_b_neg:
            self.logger.info(
                "INFO-NEG-CONTROL: +%s complements source word %d after the golden; "
                "CHK-DMA-HASH-SLOW-B must fail",
                NEG_SLOW_B,
                SLOW_B_WORD,
            )
        await self._cold_reset()
        await self._base_config(0)
        await SepFilterBank(self, "out").program_pair(
            OUT_PAIR, OUT_WIN_LO, OUT_WIN_LO + OUT_WIN_SIZE - 1
        )
        self.tap = SepDmaTap().start()
        self.wdata = SepDmaWdataSampler().start()
        await ClockCycles(cocotb.top.clk_i, 1)
        run = 0
        late = []
        for off in SLOW_B_LATE:
            late.append(await self._slow_b_run(off, run, f"late{run}"))
            run += 1
        free = await self._slow_b_run(None, run, "free")
        run += 1
        gaps = {t["gap"] for t in late}
        lats = {None if t.get("release_clk") is None else t["b"] - t["release_clk"] for t in late}
        cal = (
            f"late_gaps={sorted(gaps, key=str)} late_lat={sorted(lats, key=str)} "
            f"late_b_at_hold={[t.get('b_at_hold') for t in late]} "
            f"free_gap={free['gap']} free_b_after_aw={free['b_rel']}"
        )
        if (
            len(gaps) != 1
            or len(lats) != 1
            or None in gaps
            or None in lats
            or any(t.get("b_at_hold") != SLOW_B_WORD for t in late)
            or free["gap"] is None
            or free["b_rel"] is None
            or free["gap"] <= next(iter(gaps))
        ):
            self._ctrl_missing("CTRL-DMA-HASH-SLOW-B-AIM", f"calibration {cal}")
        gap = next(iter(gaps))
        lat = next(iter(lats))
        engine = free["b_rel"] + free["gap"] - gap
        off = engine - lat
        tries = []
        hit = None
        for i in range(SLOW_B_AIM_TRIES):
            t = await self._slow_b_run(off, run, f"aim{i}")
            run += 1
            tries.append(f"{off}:{t['b_rel']}/{t['gap']}")
            if t["b_rel"] is None or t["gap"] is None:
                break
            miss = t["b_rel"] - engine
            if miss == 0 and t["gap"] == gap and t.get("b_at_hold") == SLOW_B_WORD:
                hit = t
                break
            if miss == 0:
                break
            off -= miss
        aim = (
            f"engine_after_aw={engine} gap={gap} lat={lat} {cal} "
            f"tries[off:b_after_aw/next_ar_after_b]={','.join(tries)} "
            f"expect_b_after_aw={engine} expect_next_ar_after_b={gap}"
        )
        if hit is None:
            self._ctrl_missing("CTRL-DMA-HASH-SLOW-B-AIM", aim)
        # One clock earlier the response comes before the engine takes the word,
        # so the next read waits one clock longer.
        near = await self._slow_b_run(off - 1, run, "near")
        aim += (
            f" near[b_after_aw={near['b_rel']}/{engine - 1} "
            f"next_ar_after_b={near['gap']}/{gap + 1}]"
        )
        if near["b_rel"] != engine - 1 or near["gap"] != gap + 1:
            self._ctrl_missing("CTRL-DMA-HASH-SLOW-B-AIM", aim)
        self.logger.info("CTRL-DMA-HASH-SLOW-B-AIM PASS seed=%d %s", c.seed, aim)
        await self.tap.stop()
        await self.wdata.stop()

    # ---- scenario ----------------------------------------------------------
    async def run_scenario(self) -> None:
        shard = sep_shard(self, SHARD_EVIDENCE)
        seed = self.random_seed()
        self.cfg_t = c = _Cfg(seed)
        self.n_checks = 0
        self.end_fails: list[str] = []
        self.err_codes: dict[str, int] = {}
        self.logger.info(
            "INFO-PLAN LOG seed=%d L1 6 trials, L2 5 kinds + width-2 control + DONE and CHUNK_DONE "
            "release + INTR_TEST release (logged) + 4 configuration errors + %d two-fault pairs + "
            "%d maximum-size starts + extension-port source with a reserved opcode (logged) and "
            "at COPY, L3 outside copy + "
            "zero-fill control + 2 far-range copies + lock from idle and after an error "
            "with 4 unlock attempts each, L4 2 ADDR_HI values on each of 2 sides (logged) + "
            "ADDR_HI=0 control, L5 4 tied-off ASID starts with %d CFG_REGWEN-protected writes "
            "each + %d tied-side address starts + ASID 0x7 control + ABORT control + idle "
            "landing control, shard 6 %d range-edge starts, 2 both-tied starts + ASID 0x7 "
            "control and up to %d SHA-256 copies with a held write response; every trial from a "
            "cold reset, the "
            "SHA-256 copies from one",
            seed,
            len(MULTI_ERR_PAIRS),
            len(TOTAL_MAX_CASES),
            len(CFG_LOCK_WORDS),
            sum(len(t) for t in L5_ADDR_TRIALS.values()),
            2 * len(RANGE_EDGE_CASES),
            SLOW_B_RUNS,
        )
        self.logger.info("INFO-DRAW LOG %s", c.draw_line())

        image = self.select_efuse_image(lc_raw=LC_PROD, fixed={"SIP_DIS": 0, "SYS_DIS": 0})
        self.write_efuse_image(image)
        await self.bring_up_no_cpu()
        self.suppress_host_axi_transaction_info()
        self.ops = SepDmaOps(self)
        # One STATUS read takes fewer clocks than the DMA needs per KiB at width 4,
        # so the wait for DONE allows more reads per KiB than the helper default.
        self.ops.POLL_PER_KIB = POLL_PER_KIB
        self.mem = SepMemWords(self)
        self.irq = SepBitWatch(
            cocotb.top.sep_internal_interrupts_probe_o,
            {
                "src9": agg_from_pic("DMA transfer done"),
                "src10": agg_from_pic("DMA chunk done"),
                "src11": agg_from_pic("DMA error"),
            },
        ).start()
        self.busy = SepBitWatch(cocotb.top.dma_busy_probe_o, {"busy": 0}).start()
        await ClockCycles(cocotb.top.clk_i, 2)

        if shard in (None, 1):
            await self._leg_l1()
            await self._leg_l2_kinds()
            await self._total_max()
        if shard in (None, 5):
            await self._leg_err_w0()
        if shard in (None, 2):
            await self._leg_l2_rest()
        if shard in (None, 3):
            await self._leg_l3()
            await self._leg_l4()
        if shard in (None, 4):
            await self._leg_l5()
        if shard in (None, 6):
            await self._range_edge()
            await self._leg_tieoff_both()
            await self._leg_slow_b()
        close_graded_window(self.logger)
        await self.irq.stop()
        await self.busy.stop()
        if self.end_fails:
            raise AssertionError("; ".join(self.end_fails))
        self.result_pass(TEST, seed, self.n_checks)
