# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Lock slots 1 to 42, the lock exemptions, the lock order, program rounds and version flags.

Contract: slot n has its write-lock at ``LOCKS`` bit 2n and its read-lock at bit
2n+1 (slots 32 to 42 in ``LOCKS_SPARE`` bits 2(n-32) and 2(n-32)+1). A write-lock
stops programs of its field and shadow writes; a read-lock stops the shadow read and
a read-interface request on the field, which sets ``efuse_req_error``. The sense
fills a locked shadow. ``LOCKS``, ``LOCKS_SPARE`` and ``LC_STATE`` stay readable with
every assigned lock bit burned. A programmed bit reaches the shadow only at the next
sense, a burned bit never clears, and a burned version flag stays set.

The sense loads the lock bits of the six signing-policy slots as 0, whatever the
fuse holds; their read-lock bits never block a read, their write-lock takes effect
only as a runtime write of the ``LOCKS`` or ``LOCKS_SPARE`` shadow, and on
``REQUIRED_SIGNERS`` or ``REQUIRED_ALGS`` it blocks fuse programming only
(``otp_fuse_controller.adoc:128-138``). The slots are 8, 21, 22, 32, 41 and 42
(``PUBK_REVOKE``, ``REQUIRED_SIGNERS``, ``REQUIRED_ALGS``, ``SIGNATURE_REVOKE``,
``VERIFIER_REVOKE``, ``VERIFIER_VERSION``; ``otp_fuse_controller.adoc:272-275`` and
the fuse fields table; ``sep_efuse_map.rdl:156, 337, 350, 486, 576, 586``). Every
leaf image burns at least one of these lock bits in the fuses (the exempt cell burns
all of them), no leg treats a policy slot as locked, and CHK-LOCK-POLICY-ZERO grades
the sensed bits after every sense.
Sources: ``hw/sys/sep/doc/otp_fuse_controller.adoc`` (sections Shadow Register and
JTAG Access Control, Fuse Programming and RMA Authorization, Shadow Register Updates
and Test-Mode Protection, Fuse Fields, Anti-Rollback Security-Version Flags);
``hw/sys/sep/regs/gen/adoc/blocks/sep_efuse_map.adoc`` (``LOCKS``, ``LOCKS_SPARE``,
``SIP_DIS``, ``SYS_DIS``); ``hw/ip/efuse/regs/gen/adoc/efuse_interface_ctrl.adoc``
(``EFUSE_PROGRAM_CTRL``, ``EFUSE_READ_CTRL``, ``EFUSE_INTERFACE_CTRL_STATUS``);
``hw/sys/sep/doc/lifecycle_controller.adoc`` (Per-LC-state Feature Control Profile).
``hw/sys/sep/doc/otp_fuse_controller.adoc`` states "`efuse_guard` filters every
command before the shim" and "A write-lock blocks fuse programming and
shadow writes; a read-lock blocks software and JTAG reads of both the fuse field and
its shadow"; ``hw/ip/efuse/doc/architecture.adoc`` (Access Permissions and Security)
states that lock state is enforced by the eFuse guard.

The seed draws one leaf kind and its t=0 image through ``sep_efuse_plan.plan``
(the pre-sim hook stages the same image): the lock leg 6, the single-bit image 1,
the exempt cell 1, the order cell 2 and the chain leg 2.

With ``+sep_pin_cell=<cell>`` the plan seed is the fixed seed of the cell in
``_PIN`` in place of the run seed: ``chain`` draws the chain leg, ``single`` the
single-bit image (its plan seed draws the write-lock kind of slot 1), ``exempt`` the
exempt cell and ``uid_rdlock`` a lock leg with a UID slot that has no lock, so
CHK-UID-RDLOCK-PROG runs. The entry that sets it stages the same image with ``+sep_efuse_preload``.
The run seed stays the ``seed=`` of every check line;
INFO-SEED prints the plan seed as ``seed=`` and ``run_seed=``, ``plan_seed=`` and
``pin=``. ``+sep_pin_plan_seed=<n>`` replaces the plan seed of the cell.
CTRL-PIN-LEG: the plan draws the pinned leaf kind, for ``single`` slot 1 with
the write-lock kind, and for ``uid_rdlock`` at least one UID slot with no lock; a plan that draws another kind or cell logs
``CTRL-MISSING PIN-LEG`` and ends the leaf before its first DUT access.

Checkers:
  CHK-LOCK-CELL     lock leg and single-bit image, one line per read slot, and one
                    more for the target slot of the lock leg (``step=read_data``): the
                    sensed-shadow output equals the staged words (the sense ignores
                    locks); for a field staged at 0, its RDL reset, the compare
                    cannot show that the sense ran, so the line logs
                    ``sense_graded=0`` and ``INFO-LOCK-CELL-SENSE`` logs its probe;
                    an unlocked frontdoor read equals them; a frontdoor read
                    of a read-locked field returns no word equal to its non-zero
                    staged word (``otp_fuse_controller.adoc:115-116``: a read-lock
                    blocks software reads of the shadow; ``CHK-LOCK-READ`` grades
                    its response and data); a read-interface
                    request on a read-locked field sets ``efuse_req_error`` from 0
                    (read before the go) and the write-one clear returns it to 0, on an
                    unlocked twin it ends with ``read_done`` 1, ``read_status`` 0 and
                    ``efuse_req_error`` 0; a program on a write-locked field sets
                    ``efuse_req_error`` from 0 (cleared and read back before the
                    go), and the clear returns it to 0, with ``program_done`` 1,
                    ``program_status`` 1 (``efuse_interface_ctrl.rdl:76``), no bank
                    bit change and no program command at the post-guard tap, on an
                    unlocked field it lands exactly its bit with one program command
                    at its address and ``program_status`` 0 (No Error,
                    ``efuse_interface_ctrl.rdl:93-97``); a shadow write is
                    blocked under a write-lock and ORs the new bit without one.
                    ``CHK-LOCK-CELL-WR-RESP`` grades the response of a shadow write
                    that a write-lock blocks as SLVERR
                    (``otp_fuse_controller.adoc:117-120``);
                    ``CHK-LOCK-CELL-WR-RESP-OPEN`` grades the response of a shadow
                    write with the write-lock clear as OKAY, frontdoor and JTAG
                    (``path=frontdoor`` on every lock leaf, ``path=jtag`` for the
                    twin write of CHK-LOCK-JTAG-WR): only a write that a lock
                    blocks answers SLVERR (``:114-120``).
  CHK-LOCK-READ     lock leg, single-bit image with a read-lock and exempt cell
                    (``CLASS_KEY``), one line per word of a frontdoor read that a
                    read-lock blocks: the read completes with SLVERR and read
                    data ``0xBADCAB1E``, and the sensed-shadow word ``_WR_SETTLE``
                    clocks after the response equals the word before the read
                    (``otp_fuse_controller.adoc:117-120``).
  CHK-LOCK-READ-DONE lock leg and the single-bit image with a read-lock, one line per
                    read-interface request on a read-locked field: after the full W
                    the request reads ``read_done`` 1 and ``read_status`` 1 (Error)
                    (``hw/ip/efuse/doc/architecture.adoc:281-283``: a locked target
                    completes the operation with an error;
                    ``efuse_interface_ctrl.rdl:127`` ``read_done``, ``:133``
                    ``read_status``). The line prints both values, the expected 1,
                    both values read before the go and ``fresh=1`` when the
                    pre-go ``read_done`` and ``read_status`` are both 0. Every
                    request is graded, whatever its pre-go state.
                    ``CTRL-LOCK-READ-DONE-FRESH`` needs at least one request
                    with ``fresh=1``: only that request shows that the blocked
                    go set both values. The lock leg runs the first
                    read-locked slot with a read bit ahead of the first unlocked
                    one, so its first read-interface request is a blocked one
                    (``INFO-LOCK-READ-ORDER`` logs the move).
  CHK-LOCK-READ-DATA lock leg, single-bit image with a read-lock and exempt cell
                    (``CLASS_KEY``), one line per read-interface request on a
                    read-locked field: after the full W
                    ``EFUSE_READ_INTERFACE_READ_DATA`` reads 0
                    (``efuse_interface_ctrl.rdl:153``: loaded with 0 when a read is
                    refused for a locked target), and the bank word of the request
                    is not 0. After its slot loop the lock leg makes an accepted
                    request that loads a non-zero word
                    (``CTRL-LOCK-READ-DATA-LIVE``) and one more request on the
                    target slot, so that request must replace a non-zero word with 0.
  CHK-GUARD-NOPULSE lock leg and single-bit image, one line per blocked request (a
                    read-interface request on a read-locked field, a program on a
                    write-locked field): from the go write to the disable write, the
                    post-guard ``efuse_shim_cmd_valid_o`` and the bank APB
                    ``efuse_bank_psel_o``, sampled on every rising clock edge, are 0 on
                    every edge, so no pulse of even one clock reaches the shim or the
                    bank.
  CHK-LOCK-JTAG-RD  lock leg, two lines (``phase=proof`` with the owner window
                    closed, then ``phase=binned`` inside it): a JTAG read of a drawn
                    word of an unlocked slot returns OKAY and the whole staged
                    32-bit word, and a JTAG read of a drawn word of a read-locked
                    slot does not return the staged word, while the sensed-shadow
                    output holds the staged word and the staged word is not 0
                    (``otp_fuse_controller.adoc:115-116``: a read-lock blocks JTAG
                    reads of the shadow; ``lifecycle_controller.adoc:820-828``: in
                    TEST_DEV the JTAG path reaches the whole shadow map). The
                    locked read completes with SLVERR and read data ``0xBADCAB1E``
                    (``otp_fuse_controller.adoc:117-120``).
  CHK-LOCK-JTAG-WR  lock leg, four lines (``part=shadow_write``, two
                    ``part=program role=twin``, ``part=program role=locked``),
                    TEST_DEV JTAG writes after CHK-LOCK-JTAG-RD
                    (``otp_fuse_controller.adoc:115-119``, ``:157-161``, ``:172-174``;
                    ``lifecycle_controller.adoc:820-828``: in TEST_DEV the JTAG path
                    reaches the shadow map and the program controls, enforcement is
                    per-field ``LOCKS``). Shadow write: a JTAG write of the shadow word
                    with one drawn used 0 bit set, to a drawn word of a write-locked
                    shadow-write field, completes with SLVERR and the sensed-shadow
                    word is unchanged ``_WR_SETTLE`` clocks after the B. Program: a
                    JTAG ``EFUSE_PROGRAM_CTRL`` go (enable, data 1) of a drawn used 0
                    bit of a drawn write-locked slot sets ``efuse_req_error`` from 0
                    (cleared and read back before the go) and the write-one clear
                    returns it to 0, with no bank bit change, no program command at
                    the post-guard tap and no valid or ``psel`` pulse from the go to the
                    disable write (``efuse_interface_ctrl.rdl:24, 43, 76``;
                    ``hw/ip/efuse/doc/architecture.adoc:281-283``). The status reads,
                    the clears and the disable write are frontdoor. When no write-locked
                    shadow-write word has a used 0 bit (``no_wlocked_field``) or no twin
                    word has one (``no_twin_bit``), the leaf logs ``INFO-BLOCKED
                    CHK-LOCK-JTAG-WR part=shadow_write`` and grades the program part.
                    Two twin programs run first, one on a slot with no lock and one on
                    a slot with a read-lock and no write-lock (``role=twin``): each JTAG
                    go of a drawn used 0 bit lands exactly its bit with one program
                    command at its address, valid and ``psel`` on at least one edge,
                    ``program_done`` 1 and ``program_status`` 0, and the go
                    write answers OKAY, because no lock blocks it
                    (``otp_fuse_controller.adoc:114-116``: only a write-lock blocks
                    programming, a read-lock blocks reads;
                    ``efuse_interface_ctrl.rdl:90-101``). The drawn twin slot
                    (``jtag_wlock_prog_twin``) has one of the two kinds; the other twin
                    is the lowest slot of the other kind and its lowest used 0 bank bit,
                    with no draw. The refused program then moves ``program_status`` from 0
                    to 1 and ends with ``program_done`` 1 (``hw/ip/efuse/doc/architecture.adoc:281-283``:
                    a locked target completes the operation with an error;
                    ``efuse_interface_ctrl.rdl:90-101``; the field is read-only and holds its value
                    until the next program completes, so ``pre_status`` is read before the go).
                    ``go_resp`` of the refused program is logged, not graded: no text
                    states the response of its go write.
  CHK-LOCK-EXEMPT   exempt cell: ``LC_STATE``, ``LOCKS`` and ``LOCKS_SPARE`` read their
                    staged values through the frontdoor with every assigned lock bit
                    burned, except the signing-policy lock bits, which read 0, and a
                    read-interface request on ``LC_STATE`` bit 0
                    (``path=read_if``) ends with ``efuse_req_error`` 0, ``read_done`` 1,
                    ``read_busy`` 0, ``read_status`` 0 and
                    ``EFUSE_READ_INTERFACE_READ_DATA`` equal to the staged ``LC_STATE``
                    bank word (``otp_fuse_controller.adoc:114-116, 126-127, 286-287``;
                    ``efuse_interface_ctrl.rdl:107, 127, 133, 152-158``). Before the go,
                    ``efuse_req_error`` reads 0 and the read-data register holds a value
                    other than the staged word, so a request that captures nothing fails.
  CHK-LOCK-EXEMPT-PROG exempt cell: a program of ``LC_STATE`` bit 0 or bit 3 (drawn)
                    lands with every assigned lock bit burned: one program command
                    at that bit address, the bank gains exactly that bit,
                    ``efuse_req_error`` stays 0, ``program_status`` reads 0, and the
                    frontdoor ``LC_STATE`` word and the sensed-shadow word are
                    unchanged before the next sense; after the resense the
                    frontdoor ``LC_STATE`` word and the sensed-shadow word equal
                    ``{~r, r}`` with r = PROD (4'b0001, bit 0) or PROD_END
                    (4'b1000, bit 3), and ``FEAT_CTRL`` and its probe equal the
                    profile row of r (``otp_fuse_controller.adoc:9-11, 126-127,
                    216-217, 286-287``; ``lifecycle_controller.adoc:118-131``;
                    ``sep_efuse_map.adoc`` ``LC_STATE``).
  CHK-LOCK-EXEMPT-WR exempt cell, before the program of CHK-LOCK-EXEMPT-PROG: a
                    frontdoor write of ``LC_STATE`` bit 0 or bit 3 (drawn), with no
                    token, lands with every assigned lock bit burned: the frontdoor
                    ``LC_STATE`` word and the sensed-shadow word read ``{~r, r}``
                    with r = PROD (bit 0) or PROD_END (bit 3) in bits [7:0] and
                    the staged bits [31:8] (``LC_STATE`` ignores its assigned lock
                    bits and keeps its transition and token checks,
                    ``otp_fuse_controller.adoc:126-127``; bits 0 and 3 are
                    set-only with no token, ``:286-287``,
                    ``lifecycle_controller.adoc:86-92, 119, 127``;
                    ``sep_efuse_map.rdl:603-608``, ``sw = rw; onwrite = woset``).
                    The staged word reads TEST_DEV (CHK-LOCK-EXEMPT), so a refused
                    write fails. ``CHK-LOCK-EXEMPT-WR-RESP`` grades the write
                    response as OKAY, because the burned lock bits do not block
                    it (``otp_fuse_controller.adoc:117-120, 126-127``). A resense
                    then restores the staged word (base post-sense compare)
                    before the program.
  CHK-LOCK-ORDER    order cell: the lock is a runtime write of the slot's write-lock bit
                    to the ``LOCKS`` shadow, and the lock bit survives a write of 0 to
                    ``LOCKS``. On ``SIP_DIS`` and ``SYS_DIS`` a shadow write lands only
                    before the lock and a later write of a third bit leaves the shadow
                    unchanged; on ``REQUIRED_SIGNERS`` and ``REQUIRED_ALGS`` every
                    shadow write lands, the third bit included, because their shadow
                    stays writable under the write lock
                    (``otp_fuse_controller.adoc:128-138``). A landed write takes the
                    RDL write rule of its word. ``CHK-LOCK-ORDER-RESP`` grades the
                    response of every field write after the lock on ``SIP_DIS`` and
                    ``SYS_DIS`` as SLVERR (``otp_fuse_controller.adoc:117-120``); on
                    the two writable policy fields no write is blocked, and the line
                    is ``CHK-LOCK-ORDER-RESP N/A``. ``CHK-LOCK-ORDER-WR-RESP``
                    grades every write that no lock blocks as OKAY: the control
                    write on the second slot, the field writes before the lock,
                    the lock write and the zero writes to ``LOCKS`` (which has no
                    lock slot, ``:125``), and the post-lock writes of the two
                    policy fields (``:136-138``).
  CHK-LOCK-SLOT0-STORE order cell, after CHK-LOCK-ORDER: a write of ``LOCKS`` bits [1:0]
                    (slot 0, ``LC_STATE``) reads both bits 1, and a later write of 0
                    leaves both 1 (``sep_efuse_map.rdl`` ``LOCKS``, woset); no
                    other bit of ``LOCKS`` changes. ``CHK-LOCK-SLOT0-RESP`` grades
                    both responses as OKAY: ``LOCKS`` has no lock slot
                    (``otp_fuse_controller.adoc:117-120, 125``). The effect
                    of the runtime-written bits on ``LC_STATE`` is not graded; the
                    exempt cell grades the burned bits (CHK-LOCK-EXEMPT).
                    Control: both bits read 0 before.
  CHK-LOCK-POLICY-ZERO every leaf, after every sense: the lock bits of the six
                    signing-policy slots 8, 21, 22, 32, 41 and 42 (``LOCKS`` bits
                    [17:16] and [45:42], ``LOCKS_SPARE`` bits [1:0] and [21:18]) read
                    0 at the sensed-shadow output, whatever the fuse holds
                    (``otp_fuse_controller.adoc:128-131, 272-275``).
                    ``CTRL-LOCK-POLICY-STAGED``: at the fuse bank (``otp_bank_probe_o``)
                    at least one of them is burned and those bits equal the golden fuse
                    content, so a sense that copies the fuse fails.
  CHK-PROG-ROUND    chain leg, per round: the frontdoor word is unchanged after the
                    program, the program reads ``program_busy`` 0, ``program_done``
                    1, ``program_status`` 0 (No Error,
                    ``efuse_interface_ctrl.rdl:93-97``) and ``efuse_req_error`` 0, and
                    the bank gains exactly the bit; after the resense all
                    256 sensed words equal the model, the frontdoor word holds the bit
                    and ``FEAT_CTRL`` equals the profile row of the new image.
  CHK-PROG-VERSION  chain leg: the program reads ``program_busy`` 0,
                    ``program_done`` 1, ``program_status`` 0 and
                    ``efuse_req_error`` 0 and the bank gains exactly the bit;
                    after the resense only the programmed version flag is set, and
                    it stays set after a second resense. Every resense of the leaf fails its check unless sense done reads 0 on the
                    last clock of the ``rst_ni`` hold.
  CHK-UID-RDLOCK-PROG lock leg with a UID slot (``CHIPLET_UID``, ``SIP_UID``,
                    ``SYS_UID``) that has no lock in the drawn layout, at the end of
                    the leg: the read-lock alone of that slot is programmed into
                    ``LOCKS`` and takes effect at a resense, then a program of a 0
                    bit of the field lands: one program command at the bit address,
                    the bank gains exactly that bit, ``efuse_req_error`` 0,
                    ``program_done`` 1 and ``program_status`` 0 (No Error). A
                    read-lock blocks reads and a write-lock blocks programming; the
                    two locks act independently (``otp_fuse_controller.adoc:115-116``
                    and the fuse fields table rows ``CHIPLET_UID``, ``SIP_UID``, ``SYS_UID``;
                    ``hw/ip/efuse/doc/architecture.adoc:272-273``;
                    ``efuse_interface_ctrl.rdl:96-97`` ``program_status``). Every
                    other leaf logs ``CHK-UID-RDLOCK-PROG N/A`` with the reason (the
                    leaf kind, or ``no_unlocked_uid_slot``); a lock leg whose UID
                    field has no 0 bit fails the check.

Controls: before every program and read-interface go the address register reads back
the address that the test wrote (``CTRL-EFUSE-ADDR-RB``; another value ends the leaf
with ``CHK-EFUSE-ADDR-RB FAIL``); ``CTRL-LOCK-READ-DATA-LIVE`` is the accepted request before the last
request on the target slot: it ends with ``read_done`` 1 and ``read_status`` 0, and the
read-data register reads the non-zero bank word before and after the disable write. The
unlocked neighbours of the target slot are the accepted read and landed program twins of
the lock leg (``CTRL-LOCK-CELL-RD-TWIN``,
``CTRL-LOCK-CELL-PROG-TWIN``); every accepted read and landed program of the same
leaf, sampled in the same window by the same sampler, shows valid and ``psel`` 1 on
at least one edge (``CTRL-GUARD-NOPULSE-LIVE``, one line per request kind); an
unlocked shadow-write field is the twin of a blocked shadow write (``CTRL-LOCK-CELL-WR-TWIN``; the lock leg draws no lock for
the policy slots 21 and 22, so every lock leaf has one); the single-bit image has its own
twin slot; the exempt cell has the ``CLASS_KEY`` blocked request (read interface and
frontdoor read, the frontdoor read graded as in CHK-LOCK-CELL) and the ``LOCKS``
accepted request (``CTRL-LOCK-EXEMPT-RL``, ``CTRL-LOCK-EXEMPT-TWIN``); the order cell
has a control write on a second slot (``CTRL-LOCK-ORDER-PATH``) and the third bit
absent before its write (``CTRL-LOCK-ORDER-THIRD``); each write of 0 to ``LOCKS`` that
CHK-LOCK-ORDER and CHK-LOCK-SLOT0-STORE grade as leaving the bits set returns a B
response code at the port (``CTRL-LOCK-ZERO-WR-REACH``, ``step=order`` and
``step=slot0``), so a write that never reached the DUT fails; the chain compares all 256
words after the first sense with the staged image. The JTAG read of the unlocked
word is the accepted twin of the blocked JTAG read, in the same CHK-LOCK-JTAG-RD
line; the landed program and the bank gain are the positive probe of
CHK-LOCK-EXEMPT-PROG. Before CHK-UID-RDLOCK-PROG, the read-lock program lands, the
``LOCKS`` word read after the resense holds the read-lock bit, and a frontdoor read
of word 0 of the UID field completes with SLVERR and read data ``0xBADCAB1E`` and
leaves the sensed-shadow word unchanged, so the read-lock is in force
(``CTRL-UID-RDLOCK-SET``; ``otp_fuse_controller.adoc:115-120``).
``CTRL-LOCK-JTAG-WR`` (``part=shadow_write``) is the twin of the blocked JTAG shadow
write: the same JTAG write to a drawn word of a shadow-write field without a
write-lock (a read-lock does not block it) sets the bit at the sensed-shadow output.
The twin programs of the program part (slots without a write-lock, not a UID,
``SIP_DIS``, ``SYS_DIS``, token-digest or ``CLASS_KEY`` field) are graded lines of
CHK-LOCK-JTAG-WR.

FCOV owner window: a FAIL of any check or control closes the window, and the window
does not reopen after it. ``x_exempt_write`` holds the resensed ``LC_STATE`` value
and samples it only when the leaf writes the pass label after CHK-LOCK-EXEMPT-PROG
passes (``set_lock_exempt_pass``). Every other sample of the leaf
(``sep_efuse_lock_policy_cg``, ``x_jtag_rlock``, ``x_version_bit``) is held with the
tag of its graded step (``set_ef_hold_tag``) and samples only when the leaf writes
that tag to the pass label (``set_ef_hold_pass``) after every check of the step
passed: the first sense after the base post-sense compare, each lock-leg slot after
its CHK-LOCK-CELL line, the single-bit image after both CHK-LOCK-CELL lines and its
twin control, the exempt reads after the three CHK-LOCK-EXEMPT lines, the exempt
program after CHK-LOCK-EXEMPT-PROG, the order cell after CHK-LOCK-ORDER, each chain
round after its CHK-PROG-ROUND line, the version round after CHK-PROG-VERSION, and
the second JTAG read pair (issued only after the first pair passed with the window
closed) after its own CHK-LOCK-JTAG-RD line, and the JTAG writes and programs after
every CHK-LOCK-JTAG-WR and CTRL-LOCK-JTAG-WR line of the step passed. An event outside
a graded step is dropped.

Seed-dependent kinds: the plan draws one kind per seed (lock leg 6, single bit 1,
exempt 1, order 2, chain 2 of 12). Seed 2 draws the lock leg, seed 3 the order cell,
seed 44 and seed 50 the exempt cell (``LC_STATE`` bit 3 and bit 0).

Draws appended to the plan stream after ``plan`` (no earlier draw or staged value
moves): ``jtag_rlock_twin``, ``jtag_rlock_locked``, ``jtag_wlock_sw_locked``,
``jtag_wlock_sw_bit``, ``jtag_wlock_sw_twin`` and ``jtag_wlock_sw_twin_bit`` (only when
the shadow-write part runs), ``jtag_wlock_prog_locked``, ``jtag_wlock_prog_locked_bit``,
``jtag_wlock_prog_twin``, ``jtag_wlock_prog_twin_bit``, ``uid_rlock_slot`` and
``uid_rlock_bit`` (lock leg),
``exempt_prog_bit`` and ``exempt_write_bit`` (exempt cell).

Every response check compares the raw code, so EXOKAY is not OKAY.

Time: W is ``_W_MULT`` times the sense time measured at the first sense. After the
go of a program or read-interface request the leaf reads the control register by
frontdoor, back to back, until the done flag is 1 and the busy flag is 0
(``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:76``, ``:90`` for a program and
``:115``, ``:127`` for a read: an accepted request ends with done set, and a refused
one completes at once with done 1). ``CTRL-IF-DONE seen`` logs
the poll count and the clocks from the go; a request still busy or not done after W
clocks logs ``CTRL-MISSING IF-DONE`` and fails the leaf. The request then waits out
the rest of W, so every count and bank compare of a request covers the full W,
and reads its status. Every sense wait is bounded by ``_SENSE_BOUND`` clocks; a timeout fails the
check that the step feeds.

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense. RAND-REP (lock leg,
single-bit image, order cell) and RANDCFG (chain leg).
"""

from __future__ import annotations

from typing import Any

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog, word_digest
from env.sep_efuse_bank_watch import (
    PulseCount,
    SepEfuseBank,
    SepShimCmdMonitor,
    WatchMark,
    diff_is_exactly,
    diff_log,
)
from env.sep_efuse_field_map import POLICY_LOCK_MASK
from env.sep_efuse_image import LC_FIELD_MASK, lc_encode
from env.sep_efuse_plan import (
    DIGEST_FIELDS,
    JTAG_PROG_TWIN_SKIP,
    LOCK_SLOT_FIELD,
    LOCK_SLOTS,
    NARROW_USED,
    PROGRAM_ADDR_ADDR,
    PROGRAM_CTRL_ADDR,
    READ_ADDR_ADDR,
    READ_CTRL_ADDR,
    SECRET_FIELDS,
    SLOT_OF_FIELD,
    STATUS_ADDR,
    WORD_BITS,
    bit_address,
    feat_ctrl_profile,
    field_n_words,
    field_offset,
    field_used_masks,
    field_word,
    plan,
    program_addr_word,
    program_ctrl_word,
    read_addr_word,
    read_ctrl_word,
    read_lock_bit,
    require_addr_readback,
    shadow_addr,
    shadow_sw_written,
    slot_n_words,
    slot_used_masks,
    write_lock_bit,
)
from env.sep_efuse_test_lib import (
    RST_HOLD,
    SenseClock,
    SepEfuseFd,
    probe_words,
    set_shadow_golden,
)
from env.sep_fabric_common import RESP_SLVERR, resp_name
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_ef_hold_pass,
    set_ef_hold_tag,
    set_lock_exempt_pass,
)
from env.sep_lcc_golden import LC_PROD, LC_PROD_END
from env.sep_locked_field_irq import DENY_DATA_MARKER
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq

TEST = "sep_efuse_lock_slot_matrix_rand_test"

# W = _W_MULT x the sense time of the first sense (test parameter).
_W_MULT = 2
_SENSE_BOUND = 20_000
# Clocks after the B of a shadow or LOCKS write before the next access (FCOV write
# effects sample 8 clocks after the B), and after a refused shadow read before the
# sensed-shadow sample.
_WR_SETTLE = 16
_WORD = 0xFFFF_FFFF
_RESP_OKAY = 0
_PASS_HOLD = 2  # clocks a step tag stays on the pass label

_ST = "EFUSE_INTERFACE_CTRL_STATUS"
_PG = "EFUSE_PROGRAM_CTRL"
_RD = "EFUSE_READ_CTRL"
_REQ_ERR = EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_req_error")
_CLEAR3 = (
    EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_req_error_clear")
    | EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_program_addr_error_clear")
    | EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_read_addr_error_clear")
)
_PG_BUSY = EFUSE_INTERFACE_CTRL.field_mask(_PG, "program_busy")
_PG_DONE = EFUSE_INTERFACE_CTRL.field_mask(_PG, "program_done")
_PG_STATUS = EFUSE_INTERFACE_CTRL.field_mask(_PG, "program_status")
_RD_BUSY = EFUSE_INTERFACE_CTRL.field_mask(_RD, "read_busy")
_RD_DONE = EFUSE_INTERFACE_CTRL.field_mask(_RD, "read_done")
_RD_STATUS = EFUSE_INTERFACE_CTRL.field_mask(_RD, "read_status")
_RD_DATA_ADDR = EFUSE_INTERFACE_CTRL.addr("EFUSE_READ_INTERFACE_READ_DATA")

# A locked target completes the operation with an error: ``read_done`` 1 and
# ``read_status`` 1 (Error).
_READ_DONE_CONTRACT = (
    "efuse/doc/architecture.adoc:281-283(Hardware_vs_Software_Locks),"
    "efuse_interface_ctrl.rdl:127,133(EFUSE_READ_CTRL.read_done,read_status)"
)

_KIND_W = ("write", "write_read")
_KIND_R = ("read", "write_read")
_SHADOW_WRITE_FIELDS = ("SIP_DIS", "SYS_DIS", "REQUIRED_SIGNERS", "REQUIRED_ALGS")
# Lock slots of CHIPLET_UID, SIP_UID and SYS_UID (otp_fuse_controller.adoc, Fuse Fields).
_UID_SLOTS = tuple(SLOT_OF_FIELD[f] for f in ("CHIPLET_UID", "SIP_UID", "SYS_UID"))

# Checks per leaf kind (checkers table of the entry). CHK-LOCK-POLICY-ZERO runs on every seed;
# the other checks depend on the leaf kind and its draws.
_EVIDENCE = {
    "lock_leg": (
        "CHK-LOCK-CELL",
        "CHK-LOCK-CELL-WR-RESP-OPEN",
        "CHK-LOCK-READ",
        "CHK-GUARD-NOPULSE",
        "CHK-LOCK-JTAG-RD",
        "CHK-LOCK-JTAG-WR",
    ),
    "single_bit": ("CHK-LOCK-CELL", "CHK-GUARD-NOPULSE"),
    "exempt": (
        "CHK-LOCK-EXEMPT",
        "CHK-LOCK-READ",
        "CHK-LOCK-READ-DATA",
        "CHK-LOCK-EXEMPT-WR",
        "CHK-LOCK-EXEMPT-WR-RESP",
        "CHK-LOCK-EXEMPT-PROG",
    ),
    "order": (
        "CHK-LOCK-ORDER",
        "CHK-LOCK-ORDER-WR-RESP",
        "CHK-LOCK-SLOT0-STORE",
        "CHK-LOCK-SLOT0-RESP",
    ),
    "chain": ("CHK-PROG-ROUND", "CHK-PROG-VERSION"),
}
_EVIDENCE = {k: (*v, "CHK-LOCK-POLICY-ZERO") for k, v in _EVIDENCE.items()}
_KIND_CHECK = {k: v[0] for k, v in _EVIDENCE.items()}
# Pinned cells: plan seed, the leaf kind the cell needs and the leg values it pins.
_PIN = {
    "chain": (4, "chain", {}),
    "single": (5, "single_bit", {"slot": 1, "lock_kind": "write"}),
    "exempt": (44, "exempt", {}),
    "uid_rdlock": (2, "lock_leg", {}),
}
# LC_STATE bits a program may set from TEST_DEV and the raw state each one reaches
# (otp_fuse_controller.adoc:286-287; lifecycle_controller.adoc:118, :126-131).
_EXEMPT_PROG_RAW = {0: LC_PROD, 3: LC_PROD_END}


def _pin(seed: int) -> tuple[str | None, int]:
    """Pinned cell and plan seed: no cell and the run seed without ``+sep_pin_cell``."""
    cell = cocotb.plusargs.get("sep_pin_cell")
    if cell is None:
        return None, seed
    if cell not in _PIN:
        raise AssertionError(f"SETUP FAIL seed={seed} reason=unknown sep_pin_cell {cell!r}")
    return cell, int(cocotb.plusargs.get("sep_pin_plan_seed", _PIN[cell][0]))


def _free_uid_slots(layout: dict) -> list[int]:
    """UID slots with no lock in the drawn lock-leg layout."""
    return [s for s in _UID_SLOTS if layout.get(s, "none") == "none"]


def _blocked_read_first(order: list[int], layout: dict, read_bits: dict) -> list[int]:
    """Move the first read-locked slot with a read bit ahead of the first slot with one."""
    reads = [s for s in order if s in read_bits]
    blocked = [s for s in reads if layout.get(s, "none") in _KIND_R]
    if not blocked or reads[0] == blocked[0]:
        return list(order)
    out = [s for s in order if s != blocked[0]]
    out.insert(out.index(reads[0]), blocked[0])
    return out


def _bit(v: int, m: int) -> int:
    return int(bool(v & m))


def _hexw(words: list[int]) -> str:
    return ":".join(f"{w:08x}" for w in words)


def _policy_mask(name: str, k: int) -> int:
    """Signing-policy lock bits in word ``k`` of ``name``; 0 outside the lock vector.

    Word v of the 96-bit lock vector is ``LOCKS`` word v (v < 2) or ``LOCKS_SPARE``.
    """
    base = {"LOCKS": 0, "LOCKS_SPARE": field_n_words("LOCKS")}.get(name)
    if base is None:
        return 0
    return (POLICY_LOCK_MASK >> (WORD_BITS * (base + k))) & _WORD


def _mismatched_words(got: list[int], ref: list[int]) -> list[int]:
    """Indexes of the 256 shadow words that differ from ``ref``, outside the
    signing-policy lock bits: CHK-LOCK-POLICY-ZERO grades those bits."""
    keep = [_WORD] * 256
    for name in ("LOCKS", "LOCKS_SPARE"):
        for k in range(field_n_words(name)):
            keep[field_word(name) + k] &= ~_policy_mask(name, k)
    return [i for i in range(256) if (got[i] ^ ref[i]) & keep[i]]


def _hexf(name: str, words: list[int], prefix: str = "") -> str:
    """``_hexw`` of a field's words; a secret or token-digest field shows only ``sha:<word_digest>``."""
    hidden = name in SECRET_FIELDS or name in DIGEST_FIELDS
    return f"sha:{word_digest(words)}" if hidden else prefix + _hexw(words)


@pyuvm.test()
class sep_efuse_lock_slot_matrix_rand_test(sep_base_test):
    """Lock slots, exemptions, lock order, program rounds and version flags per leaf kind."""

    # A +sep_efuse_preload entry names the t=0 image of its pinned plan; the base
    # test fails CTRL-EFUSE-PRELOAD-IMAGE when the image differs from that file.
    efuse_preload_is_image = True

    # The leaf kind sets the checks; run_scenario names them before the first DUT read.
    required_evidence: tuple[str, ...] = ()

    # --- graded window -----------------------------------------------------------
    def _grade(self, name: str, cond: bool, **fields: Any) -> bool:
        """One graded check. A FAIL closes the owner window before it is recorded."""
        if not cond:
            close_graded_window(self.logger)
        return self.chk.ok(name, cond, **fields)

    def _control(self, name: str, cond: bool, **fields: Any) -> bool:
        """One control. A missing control closes the owner window before it is recorded."""
        if not cond:
            close_graded_window(self.logger)
        return self.chk.ctrl(name, cond, **fields)

    def _open_window(self) -> None:
        """Open the owner window, only while no check or control has failed."""
        if self.chk.failures == 0:
            open_graded_window(TEST, self.logger)

    def _step(self) -> int:
        """Start a graded step: every later sample carries a new hold tag."""
        self._tag += 1
        set_ef_hold_tag(self._tag, self.logger)
        return self._tag

    async def _pass(self, tag: int, ok: bool) -> None:
        """End step ``tag``; its held samples sample only when ``ok`` and no FAIL so far.

        The release needs the owner window open; the caller keeps it open here.
        """
        set_ef_hold_tag(0, self.logger)
        if not ok or self.chk.failures != 0:
            return
        set_ef_hold_pass(tag, self.logger)
        await ClockCycles(cocotb.top.clk_i, _PASS_HOLD)
        set_ef_hold_pass(0, self.logger)

    # --- bus, probes and senses ----------------------------------------------
    async def _rd(self, addr: int, *, blocked: bool = False) -> SepAxiAccessSeq:
        """Frontdoor read. A read of a read-locked field passes the scoreboard with any
        response or a timeout; the caller grades both (CHK-LOCK-READ)."""
        return await self.fd.access(
            SepAxiOp.READ, addr, ungraded_read=blocked, allow_timeout=blocked
        )

    async def _rd32(self, addr: int) -> int:
        """32-bit frontdoor read; a response code that is not OKAY fails the leaf."""
        seq = await self._rd(addr)
        self._require_okay("read", addr, seq)
        return seq.rdata & _WORD

    @staticmethod
    def _require_okay(op: str, addr: int, seq: SepAxiAccessSeq) -> None:
        if seq.resp_code != _RESP_OKAY:
            raise AssertionError(f"{op} @0x{addr:08x}: {resp_name(seq.resp_code)}, expected OKAY")

    async def _wr(self, addr: int, data: int, *, shadow: bool = False) -> int:
        """One 32-bit frontdoor write. A shadow write passes the scoreboard with any
        response; its raw response code is returned for the caller to grade or log.
        Any other write must answer OKAY."""
        seq = await self.fd.access(SepAxiOp.WRITE, addr, data & _WORD, unverified_write=shadow)
        if shadow:
            await ClockCycles(cocotb.top.clk_i, _WR_SETTLE)
        else:
            self._require_okay("write", addr, seq)
        return int(seq.resp_code)

    def _probe(self, name: str) -> list[int]:
        """Words of ``name`` and the later fields of its lock slot at the sensed-shadow
        output ``efuse_shadow_probe_o``."""
        w0, n = field_word(name), slot_n_words(name)
        mask = ((1 << (32 * n)) - 1) << (32 * w0)
        v = self.rd_known(cocotb.top.efuse_shadow_probe_o, mask) >> (32 * w0)
        return [(v >> (32 * k)) & _WORD for k in range(n)]

    def _probe_all(self) -> list[int]:
        return probe_words(self, cocotb.top.efuse_shadow_probe_o, 256)

    async def _fd_words(self, name: str) -> tuple[list[int], int]:
        """Frontdoor words of ``name`` and the later fields of its lock slot, and the OR of
        the non-OKAY response codes."""
        words, bad = [], 0
        for k in range(slot_n_words(name)):
            seq = await self._rd(shadow_addr(name, k))
            words.append(seq.rdata & _WORD)
            bad |= 0 if seq.resp_code == _RESP_OKAY else max(seq.resp_code, 1)
        return words, bad

    @staticmethod
    def _require_not_marker(name: str, word: int, staged: int) -> None:
        """A read-locked staged word never equals ``DENY_DATA_MARKER``.

        The plan draws no such word (``sep_efuse_plan.plan_lock_slot_matrix``). With one,
        the data compare with the marker and the compare with the staged word could
        not both fail on the same DUT value.
        """
        if staged == DENY_DATA_MARKER:
            raise AssertionError(
                f"test bug: {name} word {word} is staged as 0x{DENY_DATA_MARKER:08x}, "
                "the read data of a read-locked shadow"
            )

    async def _fd_locked(self, slot: int, name: str) -> bool:
        """Frontdoor read of a read-locked field: True when no word returns its non-zero
        staged value. CHK-LOCK-READ grades each word: SLVERR, read data
        ``0xBADCAB1E`` and the sensed-shadow word unchanged
        (``otp_fuse_controller.adoc:117-120``).
        """
        w0 = field_word(name)
        ok = True
        for k in range(slot_n_words(name)):
            staged = self.plan.image.words[w0 + k] & _WORD
            self._require_not_marker(name, k, staged)
            before = self._probe(name)[k]
            seq = await self._rd(shadow_addr(name, k), blocked=True)
            await ClockCycles(cocotb.top.clk_i, _WR_SETTLE)
            after = self._probe(name)[k]
            rdata = seq.rdata & _WORD
            ok &= staged != 0 and (seq.timed_out or rdata != staged)
            resp = "timeout" if seq.timed_out else resp_name(seq.resp_code)
            self._grade(
                "LOCK-READ",
                not seq.timed_out
                and seq.resp_code == RESP_SLVERR
                and rdata == DENY_DATA_MARKER
                and after == before,
                slot=slot,
                field=name,
                word=k,
                resp=resp,
                exp_resp="SLVERR",
                rdata=f"0x{rdata:08x}",
                exp_rdata=f"0x{DENY_DATA_MARKER:08x}",
                staged=_hexf(name, [staged], "0x"),
                probe_unchanged=int(after == before),
                probe_after=_hexf(name, [after], "0x"),
            )
        return ok

    async def _sense(self, check: str, *, first: bool = False) -> int:
        """Release (first) or pulse ``rst_ni``, wait for sense done, return the sense time.

        The base post-sense compare grades every staged field at the sensed-shadow
        output against the current golden; a mismatch or a timeout fails ``check``.
        A pulse fails ``check`` unless sense done reads 0 on the last clock of the
        ``rst_ni`` hold, so every resense is a new 0 to 1 edge of sense done.
        """
        dut = cocotb.top
        clock = SenseClock(self).start()
        try:
            if first:
                await self.release_no_cpu_reset()
            else:
                await RisingEdge(dut.clk_i)
                dut.rst_ni.value = 0
                await ClockCycles(dut.clk_i, RST_HOLD)
                await ReadOnly()
                self._require_sense_restart()
                await RisingEdge(dut.clk_i)
                dut.rst_ni.value = 1
            await self.wait_fuse_sense(max_cycles=_SENSE_BOUND)
            if clock.clocks is None:
                raise AssertionError("the sense clock did not see the sense-done rise")
        except AssertionError as exc:
            clock.stop()
            self._grade(check, False, step="sense", first=first, reason=str(exc)[:240])
            raise
        self._policy_zero(check, first)
        return clock.clocks

    def _policy_zero(self, check: str, first: bool) -> None:
        """CHK-LOCK-POLICY-ZERO and CTRL-LOCK-POLICY-STAGED after one sense."""
        golden = self._efuse_compare_image
        bank = self.bank.read()
        masks, staged, burned, sensed = [], [], [], []
        for name in ("LOCKS", "LOCKS_SPARE"):
            w0 = field_word(name)
            for k, got in enumerate(self._probe(name)):
                m = _policy_mask(name, k)
                masks.append(m)
                staged.append(golden.words[w0 + k] & m)
                burned.append(bank[w0 + k] & m)
                sensed.append(got & m)
        fields = {
            "step": check,
            "first": first,
            "mask": f"0x{_hexw(masks)}",
            "staged": f"0x{_hexw(staged)}",
            "bank": f"0x{_hexw(burned)}",
        }
        self._control("LOCK-POLICY-STAGED", any(burned) and burned == staged, **fields)
        self._grade("LOCK-POLICY-ZERO", not any(sensed), sensed=f"0x{_hexw(sensed)}", **fields)

    # --- read and program interface (entry step 1) -------------------------------
    async def _req_err_now(self) -> int:
        return _bit(await self._rd32(STATUS_ADDR), _REQ_ERR)

    async def _clear_status(self) -> int:
        """Write-one clear of the three flags; returns ``efuse_req_error`` read back after it."""
        await self._wr(STATUS_ADDR, _CLEAR3)
        return await self._req_err_now()

    async def _wait_done(self, ctrl_addr: int, busy: int, done: int, what: str) -> int:
        """Poll ``ctrl_addr`` by frontdoor back to back from the go until done is 1 and
        busy is 0, then let the rest of the W window elapse; returns the poll count.

        A request that is still busy, or not done, when W clocks have passed is a
        liveness failure (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:76``, ``:90``
        for a program, ``:115``, ``:127`` for a read: every request, refused or not,
        ends with the done flag set). The window always lasts the full W, so
        every count over it covers the same clocks.
        """
        clocks = 0

        async def _count() -> None:
            nonlocal clocks
            while True:
                await RisingEdge(cocotb.top.clk_i)
                clocks += 1

        counter = cocotb.start_soon(_count())
        polls = 0
        try:
            while True:
                ctrl = await self._rd32(ctrl_addr)
                polls += 1
                if _bit(ctrl, done) and not _bit(ctrl, busy):
                    break
                if clocks >= self.w:
                    raise AssertionError(
                        f"CTRL-MISSING IF-DONE: {what}: busy={_bit(ctrl, busy)} "
                        f"done={_bit(ctrl, done)} after {polls} polls in w={self.w} clocks"
                    )
            seen = clocks
        finally:
            counter.cancel()
        self.logger.info(
            "CTRL-IF-DONE seen: %s done=1 busy=0 at poll %d, %d clocks after the go (w=%d)",
            what,
            polls,
            seen,
            self.w,
        )
        if seen < self.w:
            await ClockCycles(cocotb.top.clk_i, self.w - seen)
        return polls

    async def _read_if(self, bit_addr: int, *, data: bool = False) -> dict[str, Any]:
        """Read bit ``bit_addr`` through the read interface: go, full W, status, disable.

        ``efuse_req_error`` is sticky, so the request reads it before the go
        (``pre_req_err``) and after its own clear (``clr_req_err``); a blocked read
        graded on a flag that was already set cannot pass. ``read_done`` clears only on
        an accepted go, and a refused go leaves it set and updates ``read_status``
        (``efuse_interface_ctrl.rdl:127, 133``), so the request also reads them before
        the go (``pre_done``, ``pre_status``). With ``data``, the request also reads
        ``EFUSE_READ_INTERFACE_READ_DATA`` before the go (``pre_data``) and while the
        request is still enabled (``data``).
        """
        pre = await self._req_err_now()
        pre_ctrl = await self._rd32(READ_CTRL_ADDR)
        pre_data = await self._rd32(_RD_DATA_ADDR) if data else None
        addr = read_addr_word(bit_addr)
        await self._wr(READ_ADDR_ADDR, addr)
        got = await require_addr_readback(self._rd32, READ_ADDR_ADDR, addr)
        self._addr_seen("EFUSE_READ_ADDR", addr, got)
        start = self._pulse_mark()
        await self._wr(READ_CTRL_ADDR, read_ctrl_word())
        polls = await self._wait_done(
            READ_CTRL_ADDR, _RD_BUSY, _RD_DONE, f"read bit_addr={bit_addr}"
        )
        ctrl = await self._rd32(READ_CTRL_ADDR)
        st = await self._rd32(STATUS_ADDR)
        rdata = await self._rd32(_RD_DATA_ADDR) if data else None
        await self._wr(READ_CTRL_ADDR, 0)
        r = {
            "pulses": self._pulses(start),
            "busy": _bit(ctrl, _RD_BUSY),
            "done": _bit(ctrl, _RD_DONE),
            "status": _bit(ctrl, _RD_STATUS),
            "req_err": _bit(st, _REQ_ERR),
            "pre_req_err": pre,
            "pre_done": _bit(pre_ctrl, _RD_DONE),
            "pre_status": _bit(pre_ctrl, _RD_STATUS),
            "clr_req_err": "na",
            "polls": polls,
        }
        if data:
            r["pre_data"] = pre_data
            r["data"] = rdata
        if r["req_err"] or r["status"]:
            r["clr_req_err"] = await self._clear_status()
        return r

    async def _program(self, bit_addr: int, *, watch: bool = True, wr: Any = None) -> dict:
        """Program bit ``bit_addr`` (data 1): clear, go, full W, command tap, bank diff, status.

        ``efuse_req_error`` is sticky, so the request clears it and reads it back
        before the go (``pre_req_err``); a refused program graded on a flag that
        was already set cannot pass. ``wr`` issues the address write and the go write
        (default: the frontdoor); ``go_resp`` is the response code of the go. Every
        other access is frontdoor.
        """
        pre = await self._clear_status()
        snap = self.bank.snapshot()
        mark = self.shim.mark() if watch else None
        start = self._pulse_mark() if watch else None
        write = wr or self._wr
        addr = program_addr_word(bit_addr)
        await write(PROGRAM_ADDR_ADDR, addr)
        got = await require_addr_readback(self._rd32, PROGRAM_ADDR_ADDR, addr)
        self._addr_seen("EFUSE_PROGRAM_ADDR", addr, got)
        go_resp = await write(PROGRAM_CTRL_ADDR, program_ctrl_word())
        polls = await self._wait_done(
            PROGRAM_CTRL_ADDR, _PG_BUSY, _PG_DONE, f"program bit_addr={bit_addr}"
        )
        progs = self.shim.programs_since(mark) if mark is not None else None
        diff = self.bank.diff_since(snap)
        ctrl = await self._rd32(PROGRAM_CTRL_ADDR)
        st = await self._rd32(STATUS_ADDR)
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        r = {
            "pulses": self._pulses(start),
            "busy": _bit(ctrl, _PG_BUSY),
            "done": _bit(ctrl, _PG_DONE),
            "prog_status": _bit(ctrl, _PG_STATUS),
            "req_err": _bit(st, _REQ_ERR),
            "pre_req_err": pre,
            "diff": diff,
            "progs": progs,
            "clr_req_err": "na",
            "go_resp": go_resp,
            "polls": polls,
        }
        if r["req_err"]:
            r["clr_req_err"] = await self._clear_status()
        return r

    def _addr_seen(self, reg: str, wrote: int, got: int) -> None:
        """CTRL-EFUSE-ADDR-RB: the address register holds the address of the next go."""
        self._control(
            "EFUSE-ADDR-RB",
            got == wrote,
            reg=reg,
            wrote=f"0x{wrote:08x}",
            readback=f"0x{got:08x}",
        )

    def _pulse_mark(self) -> WatchMark | None:
        """Start of a request window, when the command monitor runs (lock leg, single bit)."""
        return self.shim.mark() if self.pulse_watch else None

    def _pulses(self, start: WatchMark | None) -> PulseCount | None:
        """Valid and ``psel`` clocks from ``start`` to now; raises if no edge was sampled."""
        return None if start is None else self.shim.pulses_between(start, self.shim.mark())

    def _guard_nopulse(self, req: str, r: dict, blocked: bool, **fields: Any) -> None:
        """CHK-GUARD-NOPULSE on a blocked request; an accepted one feeds the live control."""
        pc: PulseCount | None = r["pulses"]
        if pc is None:
            return
        if blocked:
            self._grade(
                "GUARD-NOPULSE",
                pc.valid == 0 and pc.psel == 0,
                req=req,
                **fields,
                edges=pc.edges,
                valid_pulses=pc.valid,
                psel_pulses=pc.psel,
            )
            self.blocked_reqs[req] += 1
        else:
            self.live_reqs[req].append(pc)

    def _guard_live_ctrl(self) -> None:
        """Each request kind with a blocked request has accepted twins that all show
        valid and ``psel`` on the same sampler."""
        for req, n_blocked in self.blocked_reqs.items():
            if not n_blocked:
                continue
            live = self.live_reqs[req]
            self._control(
                "GUARD-NOPULSE-LIVE",
                bool(live) and all(pc.valid >= 1 and pc.psel >= 1 for pc in live),
                req=req,
                blocked=n_blocked,
                accepted=len(live),
                edges=",".join(str(pc.edges) for pc in live),
                valid_pulses=",".join(str(pc.valid) for pc in live),
                psel_pulses=",".join(str(pc.psel) for pc in live),
            )

    @staticmethod
    def _landed(r: dict, bit_addr: int) -> bool:
        progs = r["progs"]
        cmd_ok = progs is None or (len(progs) == 1 and progs[0].address == bit_addr)
        return (
            r["busy"] == 0
            and r["req_err"] == 0
            and r["done"] == 1
            and r["prog_status"] == 0
            and diff_is_exactly(r["diff"], bit_addr)
            and cmd_ok
        )

    @staticmethod
    def _refused(r: dict) -> bool:
        progs = r["progs"]
        return (
            r["busy"] == 0
            and r["pre_req_err"] == 0
            and r["req_err"] == 1
            and r["clr_req_err"] == 0
            and r["done"] == 1
            and r["prog_status"] == 1
            and not r["diff"]
            and not progs
        )

    # --- scenario ---------------------------------------------------------------
    async def run_scenario(self) -> None:
        seed = self.random_seed()
        cell, plan_seed = _pin(seed)
        p = plan(TEST, plan_seed)
        kind = p.leg["kind"]
        for line in p.log_lines(run_seed=seed, plan_seed=plan_seed, pin=cell or "none", kind=kind):
            self.logger.info("%s", line)
        if p.setup_fail:
            raise AssertionError(f"SETUP FAIL seed={seed} reason={p.setup_fail}")
        self.required_evidence = _EVIDENCE[kind]
        if kind == "lock_leg" or (kind == "single_bit" and p.leg["lock_kind"] == "read"):
            self.required_evidence += ("CHK-LOCK-READ-DONE", "CHK-LOCK-READ-DATA")
        if kind == "single_bit" and p.leg["lock_kind"] == "read":
            self.required_evidence += ("CHK-LOCK-READ",)
        if kind == "order" and not p.leg["lands_under_lock"]:
            self.required_evidence += ("CHK-LOCK-ORDER-RESP",)
        free_uid = _free_uid_slots(p.leg["layout"]) if kind == "lock_leg" else []
        if free_uid:
            self.required_evidence += ("CHK-UID-RDLOCK-PROG",)
        self.logger.info(
            "INFO-EVIDENCE seed=%d kind=%s required=%s",
            seed,
            kind,
            ",".join(self.required_evidence),
        )
        self.chk = SepChkLog(self, TEST, seed)
        if cell is not None and not self.chk.ctrl(
            "PIN-LEG",
            kind == _PIN[cell][1]
            and all(p.leg.get(k) == v for k, v in _PIN[cell][2].items())
            and (cell != "uid_rdlock" or bool(free_uid)),
            pin=cell,
            plan_seed=plan_seed,
            kind=kind,
            slot=p.leg.get("slot", "none"),
            lock_kind=p.leg.get("lock_kind", "none"),
            free_uid_slots=free_uid,
        ):
            self.chk.finish()
            return
        if kind != "lock_leg":
            self.logger.info("CHK-UID-RDLOCK-PROG N/A seed=%d reason=%s", seed, kind)
        self.plan = p
        self.fd = SepEfuseFd(self)
        check = _KIND_CHECK[kind]

        # The prestaged file holds the same image; this write sets the post-sense golden.
        self.write_efuse_image(p.image)
        close_graded_window()
        self._tag = 0
        set_ef_hold_tag(0, self.logger)
        set_ef_hold_pass(0, self.logger)
        self.bank = SepEfuseBank()
        # The sense of the leaf image is graded stimulus (the sense ignores locks).
        # The base post-sense compare grades every staged word; it raises on a
        # mismatch, so the release below runs only after it passed.
        self._open_window()
        tag = self._step()
        sense = await self._sense(check, first=True)
        await self._pass(tag, True)
        self.w = _W_MULT * sense
        self.logger.info(
            "INFO-WINDOW seed=%d sense_clks=%d w_mult=%d w=%d", seed, sense, _W_MULT, self.w
        )
        # The post-guard command tap anchors the lock leg and the single-bit image (pulse
        # counts and program commands) and the exempt cell (its LC_STATE program command).
        self.shim = SepShimCmdMonitor(psel=True)
        self.pulse_watch = kind in ("lock_leg", "single_bit")
        shim_on = kind in ("lock_leg", "single_bit", "exempt")
        if shim_on:
            self.shim.start()
        await ClockCycles(cocotb.top.clk_i, 2)

        self.read_done_requests = self.fresh_read_done = 0
        if kind == "lock_leg":
            await self._lock_leg()
        elif kind == "single_bit":
            await self._single_bit()
        elif kind == "exempt":
            await self._exempt()
        elif kind == "order":
            await self._order()
        else:
            await self._chain()

        if "CHK-LOCK-READ-DONE" in self.required_evidence:
            # A done 1 and status 1 after a pre-go 0 and 0 can only come from the request.
            self._control(
                "LOCK-READ-DONE-FRESH",
                self.fresh_read_done >= 1,
                requests=self.read_done_requests,
                fresh=self.fresh_read_done,
            )
        close_graded_window(self.logger)
        if shim_on:
            await self.shim.stop()
        self.chk.finish(f" kind={kind}")

    # --- lock leg and single-bit image (entry steps 2 to 9) ----------------------
    async def _cell(
        self,
        slot: int,
        kind: str,
        *,
        read_bit: dict | None,
        prog_bit: dict | None,
        shadow_bit: dict | None,
        fd_read: bool = True,
    ) -> dict[str, Any]:
        """Steps 3, 4, 5 and 8 on one slot. Returns the cell result and its log fields."""
        name = LOCK_SLOT_FIELD[slot]
        wl, rl = kind in _KIND_W, kind in _KIND_R
        w0 = field_word(name)
        staged = [self.plan.image.words[w0 + k] & _WORD for k in range(slot_n_words(name))]
        ok = True
        f: dict[str, Any] = {"slot": slot, "field": name, "wl": int(wl), "rl": int(rl)}
        f["staged"] = _hexf(name, staged)

        # Step 3: the sense fills the shadow, locked or not. Every field of slots 1
        # to 42 resets to 0 (sep_efuse_map.rdl), so for a staged 0 the compare
        # fails a wrong sensed value but cannot show that the sense ran.
        probe = self._probe(name)
        f["sense_probe"] = _hexf(name, probe)
        f["sense_graded"] = int(any(staged))
        ok &= probe == staged
        if not f["sense_graded"]:
            self.chk.info(
                "LOCK-CELL-SENSE",
                slot=slot,
                field=name,
                staged=_hexf(name, staged),
                sense_probe=_hexf(name, probe),
                reason="staged_equals_rdl_reset",
            )

        # Step 4: frontdoor read and the read-interface request.
        if not fd_read:
            f["read"] = "na"
        elif rl:
            blocked = await self._fd_locked(slot, name)
            f["read"] = "blocked" if blocked else "staged_returned"
            ok &= blocked
        else:
            words, bad = await self._fd_words(name)
            f["read"] = _hexf(name, words)
            ok &= words == staged and bad == 0
        if read_bit is None:
            f["rd_if"] = "na"
            f["rd_req_err"] = "na"
            f["rd_pre_req_err"] = "na"
            f["rd_clr_req_err"] = "na"
        else:
            r = await self._read_if(read_bit["addr"], data=rl)
            f["rd_if"] = "blocked" if rl else "accepted"
            f["rd_req_err"] = r["req_err"]
            f["rd_pre_req_err"] = r["pre_req_err"]
            f["rd_clr_req_err"] = r["clr_req_err"]
            f["rd_bit_addr"] = read_bit["addr"]
            f["rd_flags"] = f"busy{r['busy']}/done{r['done']}/st{r['status']}"
            self._guard_nopulse("read", r, rl, slot=slot, field=name, bit_addr=read_bit["addr"])
            if rl:
                ok &= (
                    r["pre_req_err"] == 0
                    and r["req_err"] == 1
                    and r["clr_req_err"] == 0
                    and r["busy"] == 0
                )
                fresh = r["pre_done"] == 0 and r["pre_status"] == 0
                self.read_done_requests += 1
                self.fresh_read_done += int(fresh)
                self._grade(
                    "LOCK-READ-DONE",
                    r["done"] == 1 and r["status"] == 1,
                    contract=_READ_DONE_CONTRACT,
                    slot=slot,
                    field=name,
                    bit_addr=read_bit["addr"],
                    pre_read_done=r["pre_done"],
                    pre_read_status=r["pre_status"],
                    fresh=int(fresh),
                    read_done=r["done"],
                    read_status=r["status"],
                    exp_read_done=1,
                    exp_read_status=1,
                )
                self._refused_data(slot, name, read_bit["addr"], r)
            else:
                ok &= r["busy"] == 0 and r["done"] == 1 and r["status"] == 0 and r["req_err"] == 0
                self.accepted_reads += int(ok)

        # Step 5: program a zero bit of the used range.
        if prog_bit is None:
            f.update(
                prog="na",
                pre_req_err="na",
                req_err="na",
                clr_req_err="na",
                otp_diff="na",
                shim_cmd="na",
            )
        else:
            a = prog_bit["addr"]
            r = await self._program(a)
            f["prog_bit_addr"] = a
            f["pre_req_err"] = r["pre_req_err"]
            f["req_err"] = r["req_err"]
            f["clr_req_err"] = r["clr_req_err"]
            f["otp_diff"] = (
                "none" if not r["diff"] else (a if diff_is_exactly(r["diff"], a) else "other")
            )
            f["shim_cmd"] = len(r["progs"])
            f["pg_flags"] = f"busy{r['busy']}/done{r['done']}/st{r['prog_status']}"
            self._guard_nopulse("program", r, wl, slot=slot, field=name, bit_addr=a)
            if wl:
                f["prog"] = "blocked"
                ok &= self._refused(r)
            else:
                f["prog"] = "landed"
                landed = self._landed(r, a)
                ok &= landed
                self.landed_progs += int(landed)
            if r["diff"] and not diff_is_exactly(r["diff"], a):
                f["diff_detail"] = diff_log(r["diff"])

        # Step 8: shadow write of the staged value with one bit the shadow lacks.
        if shadow_bit is None:
            f["shadow_wr"] = "na"
        else:
            wk, b = shadow_bit["word"], shadow_bit["bit"]
            resp = await self._wr(shadow_addr(name, wk), staged[wk] | (1 << b), shadow=True)
            exp = list(staged)
            if not wl:
                exp[wk] |= 1 << b
            after = self._probe(name)
            f["shadow_wr"] = "blocked" if wl else "or"
            f["shadow_exp"] = _hexf(name, exp)
            f["shadow_got"] = _hexf(name, after)
            ok &= after == exp
            if wl:
                self._grade(
                    "LOCK-CELL-WR-RESP",
                    resp == RESP_SLVERR,
                    slot=slot,
                    field=name,
                    locked=1,
                    resp=resp_name(resp),
                    exp_resp="SLVERR",
                )
            else:
                self._grade(
                    "LOCK-CELL-WR-RESP-OPEN",
                    resp == _RESP_OKAY,
                    path="frontdoor",
                    slot=slot,
                    field=name,
                    locked=0,
                    resp=resp_name(resp),
                    exp_resp="OKAY",
                )
            if wl:
                self.blocked_writes += 1
            else:
                self.or_writes += int(after == exp)
        return {"ok": ok, "fields": f}

    def _refused_data(self, slot: int, name: str, bit_addr: int, r: dict[str, Any]) -> None:
        """CHK-LOCK-READ-DATA: a request that a read-lock refuses loads 0 into the
        read-data register; the bank word is not 0, so a returned word fails."""
        bank_nonzero = self.bank.read()[bit_addr // WORD_BITS] != 0
        self._grade(
            "LOCK-READ-DATA",
            r["data"] == 0 and bank_nonzero,
            slot=slot,
            field=name,
            bit_addr=bit_addr,
            bank_nonzero=int(bank_nonzero),
            pre_nonzero=int(r["pre_data"] != 0),
            data=_hexf(name, [r["data"]], "0x") if r["data"] else "0x00000000",
            exp="0x00000000",
        )

    def _reset_twin_counts(self) -> None:
        self.accepted_reads = 0
        self.landed_progs = 0
        self.or_writes = 0
        self.blocked_writes = 0
        self.blocked_reqs = {"read": 0, "program": 0}
        self.live_reqs: dict[str, list[PulseCount]] = {"read": [], "program": []}

    async def _lock_leg(self) -> None:
        leg = self.plan.leg
        target = leg["target"]
        layout = leg["layout"]
        neighbours = sorted(n for n in (target - 1, target + 1) if 1 <= n < len(LOCK_SLOTS))
        self._reset_twin_counts()
        blocked_reads = blocked_progs = 0
        order = _blocked_read_first(leg["slot_order"], layout, leg["read_bits"])
        if order != list(leg["slot_order"]):
            moved = next(s for s, t in zip(order, leg["slot_order"]) if s != t)
            self.chk.info("LOCK-READ-ORDER", moved=moved, before=order[order.index(moved) + 1])
        for slot in order:
            kind = layout.get(slot, "none")
            name = LOCK_SLOT_FIELD[slot]
            tag = self._step()
            res = await self._cell(
                slot,
                kind,
                read_bit=leg["read_bits"].get(slot),
                prog_bit=leg["program_bits"].get(slot),
                shadow_bit=leg["shadow_write_bits"].get(name),
            )
            blocked_reads += int(slot in leg["read_bits"] and kind in _KIND_R)
            blocked_progs += int(slot in leg["program_bits"] and kind in _KIND_W)
            ok = self._grade("LOCK-CELL", res["ok"], target=target, **res["fields"])
            await self._pass(tag, ok)
        self._control(
            "LOCK-CELL-RD-TWIN",
            self.accepted_reads >= 1,
            target=target,
            neighbours=neighbours,
            accepted=self.accepted_reads,
            blocked=blocked_reads,
        )
        self._control(
            "LOCK-CELL-PROG-TWIN",
            self.landed_progs >= 1,
            target=target,
            neighbours=neighbours,
            landed_with_shim_cmd=self.landed_progs,
            blocked=blocked_progs,
        )
        await self._refused_after_accepted()
        self._guard_live_ctrl()
        if self.blocked_writes:
            self._control(
                "LOCK-CELL-WR-TWIN",
                self.or_writes >= 1,
                target=target,
                or_writes=self.or_writes,
                blocked=self.blocked_writes,
            )
        await self._jtag_rlock()
        await self._jtag_wlock()
        await self._uid_rlock_prog()

    async def _refused_after_accepted(self) -> None:
        """An accepted request loads a non-zero word, then a request on the read-locked
        target slot must load 0 over it (CHK-LOCK-READ-DATA)."""
        leg = self.plan.leg
        target, layout, read_bits = leg["target"], leg["layout"], leg["read_bits"]
        bank = self.bank.read()
        live = [
            (slot, bit["addr"], bank[bit["addr"] // WORD_BITS])
            for slot, bit in read_bits.items()
            if layout.get(slot, "none") not in _KIND_R and bank[bit["addr"] // WORD_BITS]
        ]
        if not live:
            self._control("LOCK-READ-DATA-LIVE", False, reason="no_unlocked_nonzero_word")
            return
        slot, addr, word = live[0]
        r = await self._read_if(addr, data=True)
        held = await self._rd32(_RD_DATA_ADDR)
        self._guard_nopulse("read", r, False)
        self._control(
            "LOCK-READ-DATA-LIVE",
            r["done"] == 1 and r["status"] == 0 and r["data"] == word and held == word,
            slot=slot,
            field=LOCK_SLOT_FIELD[slot],
            bit_addr=addr,
            done=r["done"],
            status=r["status"],
            data_eq_bank=int(r["data"] == word),
            held_eq_bank=int(held == word),
            bank_nonzero=1,
        )
        res = await self._cell(
            target,
            layout[target],
            read_bit=read_bits[target],
            prog_bit=None,
            shadow_bit=None,
            fd_read=False,
        )
        self._grade("LOCK-CELL", res["ok"], target=target, step="read_data", **res["fields"])

    async def _uid_rlock_prog(self) -> None:
        """Read-lock alone on one unlocked UID slot, then a program of a 0 bit of that UID.

        The read-lock bit is programmed into ``LOCKS`` and takes effect at the resense;
        the golden of the resense is the bank content. CHK-UID-RDLOCK-PROG: the UID
        program lands, because a read-lock does not block programming.
        """
        cands = _free_uid_slots(self.plan.leg["layout"])
        if not cands:
            self.logger.info(
                "CHK-UID-RDLOCK-PROG N/A seed=%d reason=no_unlocked_uid_slot", self.random_seed()
            )
            return
        slot = self.plan.draw.choice("uid_rlock_slot", cands)
        name = LOCK_SLOT_FIELD[slot]
        rb = read_lock_bit(slot)
        lock_addr = bit_address("LOCKS", rb // WORD_BITS, rb % WORD_BITS)
        lock = await self._program(lock_addr)
        set_shadow_golden(self, self.plan.image, words=list(self.bank.read()))
        await self._sense("CHK-LOCK-CELL")
        locks = await self._rd32(shadow_addr("LOCKS", rb // WORD_BITS))
        w0 = field_word(name)
        self._require_not_marker(name, 0, self.bank.read()[w0] & _WORD)
        uid_before = self._probe(name)[0]
        seq = await self._rd(shadow_addr(name, 0), blocked=True)
        await ClockCycles(cocotb.top.clk_i, _WR_SETTLE)
        uid_after = self._probe(name)[0]
        rdata = seq.rdata & _WORD
        self._control(
            "UID-RDLOCK-SET",
            self._landed(lock, lock_addr)
            and (locks >> (rb % WORD_BITS)) & 1
            and not seq.timed_out
            and seq.resp_code == RESP_SLVERR
            and rdata == DENY_DATA_MARKER
            and uid_after == uid_before,
            slot=slot,
            lock_addr=lock_addr,
            locks_word=f"0x{locks:08x}",
            pg_flags=f"busy{lock['busy']}/done{lock['done']}/st{lock['prog_status']}",
            field=name,
            rd_resp="timeout" if seq.timed_out else resp_name(seq.resp_code),
            rd_data=f"0x{rdata:08x}",
            probe_unchanged=int(uid_after == uid_before),
        )
        bank = self.bank.read()
        zeros = [
            (k, b)
            for k, used in enumerate(field_used_masks(name))
            for b in range(WORD_BITS)
            if (used >> b) & 1 and not (bank[w0 + k] >> b) & 1
        ]
        if not zeros:
            self._grade("UID-RDLOCK-PROG", False, slot=slot, field=name, reason="no_zero_bit")
            return
        k, b = self.plan.draw.choice("uid_rlock_bit", zeros)
        a = bit_address(name, k, b)
        r = await self._program(a)
        self._grade(
            "UID-RDLOCK-PROG",
            self._landed(r, a),
            slot=slot,
            field=name,
            bit_addr=a,
            req_err=r["req_err"],
            shim_cmd=len(r["progs"]),
            bank_diff="none" if not r["diff"] else diff_log(r["diff"]),
            pg_flags=f"busy{r['busy']}/done{r['done']}/st{r['prog_status']}",
        )

    # --- JTAG read of a read-locked word (lock leg) --------------------------------
    def _jtag_words(self, *, locked: bool) -> list[tuple[int, int]]:
        """(slot, word) pairs of read-locked (``locked``) or unlocked slots 1 to 42 whose
        staged word is not 0. A word that took a shadow write in the slot loop is left
        out, so the shadow still holds the staged word."""
        leg = self.plan.leg
        layout = leg["layout"]
        written = {(f, b["word"]) for f, b in leg["shadow_write_bits"].items()}
        out = []
        for slot in range(1, len(LOCK_SLOTS)):
            if (layout.get(slot, "none") in _KIND_R) != locked:
                continue
            name = LOCK_SLOT_FIELD[slot]
            for k in range(slot_n_words(name)):
                staged = self.plan.image.words[field_word(name) + k] & _WORD
                if staged and (name, k) not in written:
                    out.append((slot, k))
        return out

    async def _jtag_read(self, slot: int, word: int) -> dict[str, Any]:
        name = LOCK_SLOT_FIELD[slot]
        staged = self.plan.image.words[field_word(name) + word] & _WORD
        self._require_not_marker(name, word, staged)
        probe = self._probe(name)[word]
        resp, data = await self.jtag_axil_op(write=False, addr=shadow_addr(name, word))
        return {
            "slot": slot,
            "field": name,
            "word": word,
            "staged": staged,
            "probe": probe,
            "resp": resp,
            "data": data & _WORD,
        }

    async def _jtag_pair(self, twin: tuple[int, int], locked: tuple[int, int]) -> dict:
        """The unlocked twin read first (the JTAG path answers), then the locked read."""
        twin_r = await self._jtag_read(*twin)
        locked_r = await self._jtag_read(*locked)
        return {"twin": twin_r, "locked": locked_r}

    def _jtag_grade(self, r: dict, phase: str) -> bool:
        """CHK-LOCK-JTAG-RD on one read pair (``otp_fuse_controller.adoc:115-120``)."""
        t, lk = r["twin"], r["locked"]
        twin_ok = (
            t is not None
            and t["staged"] != 0
            and t["probe"] == t["staged"]
            and t["resp"] == _RESP_OKAY
            and t["data"] == t["staged"]
        )
        locked_ok = (
            lk["staged"] != 0
            and lk["probe"] == lk["staged"]
            and lk["data"] != lk["staged"]
            and lk["resp"] == RESP_SLVERR
            and lk["data"] == DENY_DATA_MARKER
        )
        tf: dict[str, Any] = {"twin": "none"}
        if t is not None:
            tf = {
                "twin": f"{t['field']}.{t['word']}",
                "twin_slot": t["slot"],
                "twin_staged": _hexf(t["field"], [t["staged"]], "0x"),
                "twin_probe": _hexf(t["field"], [t["probe"]], "0x"),
                "twin_resp": t["resp"],
                "twin_data": _hexf(t["field"], [t["data"]], "0x"),
            }
        return self._grade(
            "LOCK-JTAG-RD",
            twin_ok and locked_ok,
            phase=phase,
            role="locked",
            locked=f"{lk['field']}.{lk['word']}",
            locked_slot=lk["slot"],
            locked_staged=_hexf(lk["field"], [lk["staged"]], "0x"),
            locked_probe=_hexf(lk["field"], [lk["probe"]], "0x"),
            locked_data=_hexf(lk["field"], [lk["data"]], "0x"),
            locked_eq_staged=int(lk["data"] == lk["staged"]),
            locked_resp=resp_name(lk["resp"]),
            exp_locked_resp="SLVERR",
            exp_locked_data=f"0x{DENY_DATA_MARKER:08x}",
            **tf,
        )

    async def _jtag_rlock(self) -> None:
        """JTAG read of a drawn read-locked word and of a drawn unlocked twin word.

        The first pair is graded with the owner window closed; only after it passes
        does the window open for a second pair, graded the same way, which is the one
        ``x_jtag_rlock`` samples.
        """
        twins = self._jtag_words(locked=False)
        lockeds = self._jtag_words(locked=True)
        close_graded_window(self.logger)
        if not twins or not lockeds:
            self._grade(
                "LOCK-JTAG-RD", False, phase="proof", twins=len(twins), lockeds=len(lockeds)
            )
            return
        twin = self.plan.draw.choice("jtag_rlock_twin", twins)
        locked = self.plan.draw.choice("jtag_rlock_locked", lockeds)
        if not self._jtag_grade(await self._jtag_pair(twin, locked), "proof"):
            return
        self._open_window()
        tag = self._step()
        ok = self._jtag_grade(await self._jtag_pair(twin, locked), "binned")
        await self._pass(tag, ok)
        close_graded_window(self.logger)

    # --- JTAG shadow write and JTAG program under a write-lock (lock leg) ----------
    async def _jtag_wr(self, addr: int, data: int) -> int:
        """One JTAG AXI-Lite write; returns its response code."""
        resp, _ = await self.jtag_axil_op(write=True, addr=addr, wdata=data & _WORD)
        return resp

    def _lock_kind(self, slot: int) -> str:
        return self.plan.leg["layout"].get(slot, "none")

    def _sw_zero_bits(self, name: str, word: int) -> list[int]:
        """Used bits of ``name`` word ``word`` that read 0 at the sensed-shadow output."""
        used, now = field_used_masks(name)[word], self._probe(name)[word]
        return [b for b in range(WORD_BITS) if (used >> b) & 1 and not (now >> b) & 1]

    def _sw_words(self, *, locked: bool) -> list[tuple[str, int]]:
        """(field, word) of the shadow-write fields with (``locked``) or without a
        write-lock whose shadow word has a used 0 bit. A field leaves out the words
        that took the slot-loop shadow write while it has another candidate word."""
        written = {(f, b["word"]) for f, b in self.plan.leg["shadow_write_bits"].items()}
        out = []
        for name in _SHADOW_WRITE_FIELDS:
            if (self._lock_kind(SLOT_OF_FIELD[name]) in _KIND_W) != locked:
                continue
            words = [k for k in range(field_n_words(name)) if self._sw_zero_bits(name, k)]
            fresh = [k for k in words if (name, k) not in written]
            out += [(name, k) for k in fresh or words]
        return out

    def _prog_slots(self, *, locked: bool) -> list[int]:
        """Slots 3 to 42 with (``locked``) or without a write-lock whose field has a
        used bit that reads 0 in the bank; a slot without one skips
        ``JTAG_PROG_TWIN_SKIP``."""
        out = []
        for slot in range(3, len(LOCK_SLOTS)):
            name = LOCK_SLOT_FIELD[slot]
            if (self._lock_kind(slot) in _KIND_W) != locked:
                continue
            if (locked or name not in JTAG_PROG_TWIN_SKIP) and self._bank_zeros(name):
                out.append(slot)
        return out

    def _bank_zeros(self, name: str) -> list[int]:
        """Bit addresses of the used bits of ``name`` and the later fields of its lock slot
        that read 0 in the bank."""
        bank, w0 = self.bank.read(), field_word(name)
        return [
            bit_address(name, k, b)
            for k, used in enumerate(slot_used_masks(name))
            for b in range(WORD_BITS)
            if (used >> b) & 1 and not (bank[w0 + k] >> b) & 1
        ]

    async def _jtag_sw(self, name: str, word: int, bit: int) -> tuple[int, dict]:
        """JTAG write of the shadow word with ``bit`` set; returns the response and the
        log fields (``data`` is the write, ``after`` the word ``_WR_SETTLE`` clocks
        after the B)."""
        before = self._probe(name)[word]
        data = before | (1 << bit)
        resp = await self._jtag_wr(shadow_addr(name, word), data)
        await ClockCycles(cocotb.top.clk_i, _WR_SETTLE)
        after = self._probe(name)[word]
        slot = SLOT_OF_FIELD[name]
        f = {
            "slot": slot,
            "field": name,
            "lock_kind": self._lock_kind(slot),
            "word": word,
            "bit": bit,
            "before": f"0x{before:08x}",
            "data": f"0x{data:08x}",
            "after": f"0x{after:08x}",
        }
        return resp, f

    async def _jtag_prog(self, slot: int, bit_addr: int) -> tuple[dict, dict]:
        """JTAG program go of ``bit_addr``; returns the ``_program`` result and the log
        fields. ``pre_status`` is ``program_status`` before the go: the field is
        read-only and holds its value until the next program completes."""
        pre_status = _bit(await self._rd32(PROGRAM_CTRL_ADDR), _PG_STATUS)
        r = await self._program(bit_addr, wr=self._jtag_wr)
        r["pre_status"] = pre_status
        pc: PulseCount = r["pulses"]
        f = {
            "slot": slot,
            "field": LOCK_SLOT_FIELD[slot],
            "lock_kind": self._lock_kind(slot),
            "bit_addr": bit_addr,
            "pre_req_err": r["pre_req_err"],
            "req_err": r["req_err"],
            "clr_req_err": r["clr_req_err"],
            "otp_diff": "none"
            if not r["diff"]
            else (bit_addr if diff_is_exactly(r["diff"], bit_addr) else "other"),
            "shim_cmd": len(r["progs"]),
            "edges": pc.edges,
            "valid_pulses": pc.valid,
            "psel_pulses": pc.psel,
            "pre_status": pre_status,
            "pg_flags": f"busy{r['busy']}/done{r['done']}/st{r['prog_status']}",
            "go_resp": resp_name(r["go_resp"]),
        }
        return r, f

    async def _jtag_wlock(self) -> None:
        """JTAG shadow write and JTAG program of a write-locked field, each with a twin
        on a field without a write-lock (``otp_fuse_controller.adoc:115-119``,
        ``:172-174``; ``lifecycle_controller.adoc:820-828``).

        A layout with no write-locked shadow-write word that has a used 0 bit
        (``no_wlocked_field``) or no twin word that has one (``no_twin_bit``) logs the
        shadow-write part as INFO-BLOCKED; the program part always runs.
        The step samples only after every CHK and CTRL line of it passed.
        """
        draw = self.plan.draw
        lockeds, twins = self._sw_words(locked=True), self._sw_words(locked=False)
        sw = None
        if lockeds and twins:
            lk = draw.choice("jtag_wlock_sw_locked", lockeds)
            lk_bit = draw.choice("jtag_wlock_sw_bit", self._sw_zero_bits(*lk))
            tw = draw.choice("jtag_wlock_sw_twin", twins)
            tw_bit = draw.choice("jtag_wlock_sw_twin_bit", self._sw_zero_bits(*tw))
            sw = ((*lk, lk_bit), (*tw, tw_bit))
        progs = []
        for role in ("locked", "twin"):
            slots = self._prog_slots(locked=role == "locked")
            if not slots:
                self._grade("LOCK-JTAG-WR", False, part="program", role=role, reason="no_slot")
                return
            slot = draw.choice(f"jtag_wlock_prog_{role}", slots)
            zeros = self._bank_zeros(LOCK_SLOT_FIELD[slot])
            progs.append((slot, draw.choice(f"jtag_wlock_prog_{role}_bit", zeros)))
        # The second twin has the other kind without a write-lock (none or read); it
        # is chosen from the layout, so the later draws keep their values.
        other = "read" if self._lock_kind(progs[1][0]) == "none" else "none"
        slots = [s for s in self._prog_slots(locked=False) if self._lock_kind(s) == other]
        if not slots:
            self._grade(
                "LOCK-JTAG-WR", False, part="program", role="twin", kind=other, reason="no_slot"
            )
            return
        progs.append((slots[0], self._bank_zeros(LOCK_SLOT_FIELD[slots[0]])[0]))

        self._open_window()
        tag = self._step()
        ok = True
        if sw is None:
            kinds = ",".join(
                f"{f}:{self._lock_kind(SLOT_OF_FIELD[f])}" for f in _SHADOW_WRITE_FIELDS
            )
            reason = "no_twin_bit" if lockeds else "no_wlocked_field"
            self.logger.info(
                "INFO-BLOCKED CHK-LOCK-JTAG-WR part=shadow_write reason=%s seed=%d kinds=%s",
                reason,
                self.random_seed(),
                kinds,
            )
        else:
            resp, f = await self._jtag_sw(*sw[0])
            ok &= self._grade(
                "LOCK-JTAG-WR",
                resp == RESP_SLVERR and f["after"] == f["before"],
                part="shadow_write",
                **f,
                exp_after=f["before"],
                resp=resp_name(resp),
                exp_resp="SLVERR",
            )
            resp, f = await self._jtag_sw(*sw[1])
            ok &= self._control(
                "LOCK-JTAG-WR",
                f["after"] == f["data"],
                part="shadow_write",
                **f,
                exp_after=f["data"],
            )
            ok &= self._grade(
                "LOCK-CELL-WR-RESP-OPEN",
                resp == _RESP_OKAY,
                path="jtag",
                field=f["field"],
                word=f["word"],
                locked=0,
                resp=resp_name(resp),
                exp_resp="OKAY",
            )
        for slot, bit_addr in progs[1:]:
            r, f = await self._jtag_prog(slot, bit_addr)
            pc = r["pulses"]
            ok &= self._grade(
                "LOCK-JTAG-WR",
                self._landed(r, bit_addr)
                and pc.valid >= 1
                and pc.psel >= 1
                and r["go_resp"] == _RESP_OKAY,
                part="program",
                role="twin",
                **f,
                exp_go_resp="OKAY",
                contract="otp_fuse_controller.adoc:114-116,efuse_interface_ctrl.rdl:90-101",
            )
        r, f = await self._jtag_prog(*progs[0])
        pc = r["pulses"]
        ok &= self._grade(
            "LOCK-JTAG-WR",
            self._refused(r) and pc.valid == 0 and pc.psel == 0 and r["pre_status"] == 0,
            part="program",
            role="locked",
            **f,
        )
        await self._pass(tag, ok)
        close_graded_window(self.logger)

    async def _single_bit(self) -> None:
        leg = self.plan.leg
        slot, lk, twin = leg["slot"], leg["lock_kind"], leg["twin_slot"]
        name = LOCK_SLOT_FIELD[slot]
        used = NARROW_USED[name]
        lsb = (used & -used).bit_length() - 1
        own_bit = {"field": name, "word": 0, "bit": lsb, "addr": bit_address(name, 0, lsb)}
        self._reset_twin_counts()
        tag = self._step()
        if lk == "read":
            res = await self._cell(slot, "read", read_bit=own_bit, prog_bit=None, shadow_bit=None)
            tw = await self._cell(
                twin, "none", read_bit=leg["twin_bit"], prog_bit=None, shadow_bit=None
            )
            twin_ok = self.accepted_reads >= 1
        else:
            res = await self._cell(
                slot, "write", read_bit=None, prog_bit=own_bit, shadow_bit=None, fd_read=False
            )
            tw = await self._cell(
                twin,
                "none",
                read_bit=None,
                prog_bit=leg["twin_bit"],
                shadow_bit=None,
                fd_read=False,
            )
            twin_ok = self.landed_progs >= 1
        ok = self._grade("LOCK-CELL", res["ok"], image="single_bit", **res["fields"])
        ok &= self._grade("LOCK-CELL", tw["ok"], image="single_bit", role="twin", **tw["fields"])
        ok &= self._control("LOCK-CELL-SINGLE-TWIN", twin_ok, slot=slot, kind=lk, twin=twin)
        self._guard_live_ctrl()
        await self._pass(tag, ok)

    # --- exempt cell (entry step 10) --------------------------------------------
    async def _exempt(self) -> None:
        leg = self.plan.leg
        img = self.plan.image
        got: dict[str, tuple[list[int], int]] = {}
        tag = self._step()
        for name in ("LC_STATE", "LOCKS", "LOCKS_SPARE"):
            got[name] = await self._fd_words(name)
        set_ef_hold_tag(0, self.logger)
        # Controls of the exempt reads: a blocked request on CLASS_KEY (read-lock burned)
        # and an accepted request on LOCKS (no lock slot).
        close_graded_window(self.logger)
        ck_addr = leg["class_key_bit"]["addr"]
        ck = await self._read_if(ck_addr, data=True)
        self._refused_data(SLOT_OF_FIELD["CLASS_KEY"], "CLASS_KEY", ck_addr, ck)
        lk = await self._read_if(leg["locks_bit"]["addr"])
        ck_fd = await self._fd_locked(SLOT_OF_FIELD["CLASS_KEY"], "CLASS_KEY")
        # LC_STATE bit 0: its read-lock bit is burned, and the request must still land.
        await self._clear_status()
        lc_addr = bit_address("LC_STATE", 0, 0)
        lc = await self._read_if(lc_addr, data=True)
        ctl_rl = (
            ck["pre_req_err"] == 0
            and ck["req_err"] == 1
            and ck["clr_req_err"] == 0
            and ck["busy"] == 0
            and ck_fd
        )
        ctl_twin = lk["busy"] == 0 and lk["done"] == 1 and lk["status"] == 0 and lk["req_err"] == 0
        self._control(
            "LOCK-EXEMPT-RL",
            ctl_rl,
            field="CLASS_KEY",
            bit_addr=leg["class_key_bit"]["addr"],
            pre_req_err=ck["pre_req_err"],
            req_err=ck["req_err"],
            clr_req_err=ck["clr_req_err"],
            busy=ck["busy"],
            fd_read="blocked" if ck_fd else "staged_returned",
        )
        self._control(
            "LOCK-EXEMPT-TWIN",
            ctl_twin,
            field="LOCKS",
            bit_addr=leg["locks_bit"]["addr"],
            done=lk["done"],
            status=lk["status"],
            req_err=lk["req_err"],
        )
        self._open_window()
        # The sense loads the signing-policy lock bits as 0 whatever the fuse holds.
        policy = {
            name: [_policy_mask(name, k) for k in range(field_n_words(name))]
            for name in ("LC_STATE", "LOCKS", "LOCKS_SPARE")
        }
        locks_all = got["LOCKS"][0] == [_WORD & ~m for m in policy["LOCKS"]]
        ok = self._control(
            "LOCK-EXEMPT-ALL-BURNED",
            locks_all,
            locks=_hexw(got["LOCKS"][0]),
            policy_mask=_hexw(policy["LOCKS"]),
        )
        for name in ("LC_STATE", "LOCKS", "LOCKS_SPARE"):
            w0 = field_word(name)
            exp = [img.words[w0 + k] & ~m & _WORD for k, m in enumerate(policy[name])]
            words, bad = got[name]
            ok &= self._grade(
                "LOCK-EXEMPT",
                words == exp and bad == 0,
                target=name,
                exp=f"0x{_hexw(exp)}",
                got=f"0x{_hexw(words)}",
                policy_mask=f"0x{_hexw(policy[name])}",
                resp=bad,
                ctl_field="CLASS_KEY",
                ctl_req_err=ck["req_err"],
                ctl_twin="LOCKS",
                ctl_twin_done=lk["done"],
                ctl_twin_req_err=lk["req_err"],
            )
        lc_exp = img.words[field_word("LC_STATE")] & _WORD
        ok &= self._grade(
            "LOCK-EXEMPT",
            lc["pre_req_err"] == 0
            and lc["pre_data"] != lc_exp
            and lc["req_err"] == 0
            and lc["done"] == 1
            and lc["busy"] == 0
            and lc["status"] == 0
            and lc["data"] == lc_exp,
            target="LC_STATE",
            path="read_if",
            bit_addr=lc_addr,
            exp=f"0x{lc_exp:08x}",
            got=f"0x{lc['data']:08x}",
            pre_data=f"0x{lc['pre_data']:08x}",
            pre_req_err=lc["pre_req_err"],
            req_err=lc["req_err"],
            done=lc["done"],
            busy=lc["busy"],
            status=lc["status"],
        )
        await self._pass(tag, ok and ctl_rl and ctl_twin)
        await self._exempt_prog()

    async def _exempt_write(self, b: int) -> None:
        """CHK-LOCK-EXEMPT-WR: a frontdoor write of ``LC_STATE`` bit ``b`` with every lock
        bit burned, then a resense that restores the staged word.

        The graded window is closed for the write and the resense, so no coverage
        cell samples them.
        """
        staged = self.plan.image.words[field_word("LC_STATE")] & _WORD
        exp = (staged & ~LC_FIELD_MASK) | lc_encode(_EXEMPT_PROG_RAW[b])
        close_graded_window(self.logger)
        resp = await self._wr(shadow_addr("LC_STATE"), 1 << b, shadow=True)
        self._grade(
            "LOCK-EXEMPT-WR-RESP",
            resp == _RESP_OKAY,
            bit=b,
            resp=resp_name(resp),
            exp_resp="OKAY",
        )
        got = await self._rd32(shadow_addr("LC_STATE"))
        probe = self._probe("LC_STATE")[0]
        self._grade(
            "LOCK-EXEMPT-WR",
            got == exp and probe == exp,
            bit=b,
            staged=f"0x{staged:08x}",
            exp=f"0x{exp:08x}",
            got=f"0x{got:08x}",
            probe=f"0x{probe:08x}",
        )
        await self._sense("CHK-LOCK-EXEMPT-WR")
        self._open_window()

    async def _exempt_prog(self) -> None:
        """CHK-LOCK-EXEMPT-PROG: program ``LC_STATE`` bit 0 or bit 3 with every lock bit
        burned, then resense (``otp_fuse_controller.adoc:9-11, 126-127, 216-217,
        286-287``)."""
        p = self.plan
        b = p.draw.choice("exempt_prog_bit", tuple(_EXEMPT_PROG_RAW))
        raw = _EXEMPT_PROG_RAW[b]
        a = bit_address("LC_STATE", 0, b)
        lc_addr = shadow_addr("LC_STATE")
        staged = p.image.words[field_word("LC_STATE")] & _WORD
        await self._exempt_write(p.draw.choice("exempt_write_bit", tuple(_EXEMPT_PROG_RAW)))
        set_lock_exempt_pass(False, self.logger)
        tag = self._step()
        r = await self._program(a)
        # A program does not update the shadow until the next sense.
        fd_pre = await self._rd32(lc_addr)
        probe_pre = self._probe("LC_STATE")[0]
        progs = r["progs"]
        f: dict[str, Any] = {
            "bit": b,
            "bit_addr": a,
            "prog_cmds": len(progs),
            "prog_cmd_addr": ",".join(str(c.address) for c in progs) or "none",
            "otp_diff": "none" if not r["diff"] else diff_log(r["diff"]),
            "req_err": r["req_err"],
            "pg_flags": f"busy{r['busy']}/done{r['done']}/st{r['prog_status']}",
            "staged": f"0x{staged:08x}",
            "fd_before_sense": f"0x{fd_pre:08x}",
            "probe_before_sense": f"0x{probe_pre:08x}",
        }
        if not (self._landed(r, a) and fd_pre == staged and probe_pre == staged):
            self._grade("LOCK-EXEMPT-PROG", False, step="program", **f)
            set_ef_hold_tag(0, self.logger)
            return
        set_shadow_golden(self, p.image, burned=[a])
        await self._sense("CHK-LOCK-EXEMPT-PROG")
        exp_lc = (staged & ~LC_FIELD_MASK) | lc_encode(raw)
        # The first frontdoor LC_STATE read after the resense is this graded read.
        words, bad = await self._fd_words("LC_STATE")
        probe_lc = self._probe("LC_STATE")[0]
        feat = await self.fd.feat_ctrl()
        probe_feat = self.rd_known(cocotb.top.lcc_feat_ctrl_probe_o)
        row = feat_ctrl_profile(raw, p.sip_dis, p.sys_dis)
        ok = (
            words == [exp_lc]
            and bad == 0
            and probe_lc == exp_lc
            and feat == row.value
            and probe_feat == row.value
        )
        self._grade(
            "LOCK-EXEMPT-PROG",
            ok,
            step="resense",
            **f,
            exp=f"0x{exp_lc:08x}",
            got=f"0x{_hexw(words)}",
            resp=bad,
            probe=f"0x{probe_lc:08x}",
            feat_exp=f"0x{row.value:016x}",
            feat_got=f"0x{feat:016x}",
            feat_probe=f"0x{probe_feat:016x}",
            profile=row.log(),
        )
        if ok:
            set_lock_exempt_pass(True, self.logger)
            await ClockCycles(cocotb.top.clk_i, 2)
            set_lock_exempt_pass(False, self.logger)
        await self._pass(tag, ok)

    # --- order cell (entry steps 11 to 13) ---------------------------------------
    async def _locks(self) -> int:
        v = 0
        for k in range(field_n_words("LOCKS")):
            v |= await self._rd32(shadow_addr("LOCKS", k)) << (WORD_BITS * k)
        return v

    async def _order(self) -> None:
        leg = self.plan.leg
        img = self.plan.image
        slot, perm = leg["slot"], list(leg["permutation"])
        lands = bool(leg["lands_under_lock"])
        name = LOCK_SLOT_FIELD[slot]
        n = field_n_words(name)
        off = field_offset(name)
        staged = [img.words[field_word(name) + k] & _WORD for k in range(n)]
        (wa, ba), (wb, bb), (wc, bc) = (tuple(x) for x in leg["bits_abc"])

        # Step 11: control write on a second slot that the cell does not lock.
        close_graded_window(self.logger)
        cslot, cbit = leg["control_slot"], leg["control_bit"]
        cname = LOCK_SLOT_FIELD[cslot]
        cstaged = [img.words[field_word(cname) + k] & _WORD for k in range(field_n_words(cname))]
        cexp = list(cstaged)
        cexp[cbit["word"]] |= 1 << cbit["bit"]
        control_resp = await self._wr(
            shadow_addr(cname, cbit["word"]),
            cstaged[cbit["word"]] | (1 << cbit["bit"]),
            shadow=True,
        )
        cgot = self._probe(cname)
        self._control(
            "LOCK-ORDER-PATH",
            cgot == cexp,
            field=cname,
            exp=_hexf(cname, cexp),
            got=_hexf(cname, cgot),
        )
        self._open_window()
        tag = self._step()

        # Step 12: the three actions in the drawn permutation.
        lock_bit = write_lock_bit(slot)
        gold = list(staged)
        locked = False
        ok = True
        trace = []

        after_lock_resps: list[int] = []
        legal_resps: list[int] = []
        zero_resps: list[int] = []

        async def _write_field(word: int, bit: int) -> None:
            value = list(staged)
            value[word] |= 1 << bit
            for k in range(n):
                resp = await self._wr(shadow_addr(name, k), value[k], shadow=True)
                (after_lock_resps if locked else legal_resps).append(resp)
                if not locked or lands:
                    gold[k] = shadow_sw_written(off + 4 * k, gold[k], value[k])

        for action in perm:
            if action == "lock":
                lock_resp = await self._wr(
                    shadow_addr("LOCKS", lock_bit // 32), 1 << (lock_bit % 32), shadow=True
                )
                locked = True
            else:
                word, bit = (wa, ba) if action == "write_a" else (wb, bb)
                await _write_field(word, bit)
            shadow = self._probe(name)
            locks = await self._locks()
            locks_exp = (1 << lock_bit) if locked else 0
            step_ok = shadow == gold and locks == locks_exp
            ok &= step_ok
            trace.append(f"{action}:{int(step_ok)}")
            if not step_ok:
                trace.append(
                    f"shadow={_hexf(name, shadow)}/exp={_hexf(name, gold)}/locks=0x{locks:016x}"
                )

        # Step 13: a zero write to LOCKS keeps the lock; a third-bit write is blocked.
        for k in range(field_n_words("LOCKS")):
            zero_resps.append(await self._wr(shadow_addr("LOCKS", k), 0, shadow=True))
        self._control(
            "LOCK-ZERO-WR-REACH",
            all(0 <= r <= 3 for r in zero_resps),
            step="order",
            zero_wr_resp="/".join(resp_name(r) for r in zero_resps),
        )
        locks_after = await self._locks()
        lock_after_zero = (locks_after >> lock_bit) & 1
        before_c = self._probe(name)
        self._control(
            "LOCK-ORDER-THIRD",
            not (before_c[wc] >> bc) & 1,
            field=name,
            bit_c=f"{wc}.{bc}",
            shadow=_hexf(name, before_c),
        )
        await _write_field(wc, bc)
        final = self._probe(name)
        third = (final[wc] >> bc) & 1
        ok &= lock_after_zero == 1 and locks_after == (1 << lock_bit) and final == gold
        allowed = [control_resp, *legal_resps, lock_resp, *zero_resps]
        if lands:
            allowed += after_lock_resps
        ok &= self._grade(
            "LOCK-ORDER-WR-RESP",
            all(r == _RESP_OKAY for r in allowed),
            field=name,
            exp_resp="OKAY",
            n_allowed=len(allowed),
            lands_under_lock=int(lands),
            control_wr_resp=resp_name(control_resp),
            legal_wr_resp="/".join(resp_name(r) for r in legal_resps) or "none",
            lock_wr_resp=resp_name(lock_resp),
            zero_wr_resp="/".join(resp_name(r) for r in zero_resps),
            after_lock_wr_resp="/".join(resp_name(r) for r in after_lock_resps)
            if lands
            else "blocked",
        )
        if lands:
            self.logger.info(
                "CHK-LOCK-ORDER-RESP N/A seed=%d field=%s reason=write_not_blocked",
                self.random_seed(),
                name,
            )
        else:
            self._grade(
                "LOCK-ORDER-RESP",
                bool(after_lock_resps) and all(r == RESP_SLVERR for r in after_lock_resps),
                field=name,
                blocked_wr_resp="/".join(resp_name(r) for r in after_lock_resps) or "none",
                exp_resp="SLVERR",
                n_blocked=len(after_lock_resps),
            )
        ok = self._grade(
            "LOCK-ORDER",
            ok,
            field=name,
            perm="/".join(perm),
            shadow=_hexf(name, final, "0x"),
            exp=_hexf(name, gold, "0x"),
            lock_after_zero=lock_after_zero,
            lands_under_lock=int(lands),
            third_bit_landed=third,
            locks=f"0x{locks_after:016x}",
            lock_bit=lock_bit,
            bits=f"a={wa}.{ba},b={wb}.{bb},c={wc}.{bc}",
            trace=",".join(trace),
            field_wr_resp="/".join(resp_name(r) for r in legal_resps),
            lock_wr_resp=resp_name(lock_resp),
            locks_zero_resp="/".join(resp_name(r) for r in zero_resps),
        )
        await self._pass(tag, ok)
        await self._slot0_store(locks_after)

    async def _slot0_store(self, locks_before: int) -> None:
        """CHK-LOCK-SLOT0-STORE: the two slot-0 bits of ``LOCKS`` are stored write-one-to-set.

        ``sep_efuse_map.rdl`` ``LOCKS``: ``LC_STATE_WRITE_LOCK`` [0] and
        ``LC_STATE_READ_LOCK`` [1] are ``sw = rw; onwrite = woset``, reset 0. A write of
        both bits sets them; a later write of 0 clears neither, and no other bit of
        ``LOCKS`` changes. CHK-LOCK-SLOT0-RESP grades both responses as OKAY: ``LOCKS``
        has no lock slot. The effect of these runtime-written bits on
        ``LC_STATE`` is not graded; the exempt cell grades the effect of the same bits
        burned in the fuses, on the frontdoor and on the read-interface path
        (CHK-LOCK-EXEMPT).
        Control: both bits read 0 before the write.
        """
        slot0 = (1 << write_lock_bit(0)) | (1 << read_lock_bit(0))
        self._control("LOCK-SLOT0-PRE", not locks_before & slot0, locks=f"0x{locks_before:016x}")
        set_resp = await self._wr(shadow_addr("LOCKS", 0), slot0, shadow=True)
        after_set = await self._locks()
        zero_resp = await self._wr(shadow_addr("LOCKS", 0), 0, shadow=True)
        self._control(
            "LOCK-ZERO-WR-REACH",
            0 <= zero_resp <= 3,
            step="slot0",
            zero_wr_resp=resp_name(zero_resp),
        )
        after_zero = await self._locks()
        self._grade(
            "LOCK-SLOT0-STORE",
            after_set == locks_before | slot0 and after_zero == after_set,
            locks_before=f"0x{locks_before:016x}",
            bits_after_set=f"0b{(after_set & slot0):02b}",
            bits_after_zero=f"0b{(after_zero & slot0):02b}",
            locks_after_set=f"0x{after_set:016x}",
            locks_after_zero=f"0x{after_zero:016x}",
        )
        self._grade(
            "LOCK-SLOT0-RESP",
            set_resp == _RESP_OKAY and zero_resp == _RESP_OKAY,
            set_resp=resp_name(set_resp),
            zero_resp=resp_name(zero_resp),
            exp_resp="OKAY",
        )

    # --- chain leg (entry steps 14 to 18) -----------------------------------------
    async def _chain(self) -> None:
        leg = self.plan.leg
        p = self.plan
        ref = [w & _WORD for w in p.image.words]
        # Step 14: the first compare of all 256 sensed words with the staged image.
        first = self._probe_all()
        mism = _mismatched_words(first, ref)
        self.first_mismatch = len(mism)
        if mism:
            self._grade(
                "PROG-ROUND",
                False,
                round=0,
                step="first_sense",
                mismatched_words=mism[:16],
                n_mismatch=len(mism),
            )

        for k, rnd in enumerate(leg["rounds"], start=1):
            await self._round(k, rnd, ref)

        # Steps 17 and 18: version round, then two resenses.
        vb = leg["version_bit"]
        vname, a = vb["field"], vb["addr"]
        tag = self._step()
        r = await self._program(a, watch=False)
        landed = self._landed(r, a)
        ref[field_word(vname) + vb["word"]] |= 1 << vb["bit"]
        set_shadow_golden(self, self.plan.image, words=ref)
        exp = [0] * field_n_words(vname)
        exp[vb["word"]] = 1 << vb["bit"]
        sense1 = await self._sense("CHK-PROG-VERSION")
        after1, bad1 = await self._fd_words(vname)
        sense2 = await self._sense("CHK-PROG-VERSION")
        after2, bad2 = await self._fd_words(vname)
        ok = self._grade(
            "PROG-VERSION",
            landed and after1 == exp and after2 == exp and bad1 == 0 and bad2 == 0,
            field="BL1" if vname == "BL1_VERSION" else "BL2",
            bit=leg["version_index"],
            index_class=leg["index_class"],
            busy=r["busy"],
            done=r["done"],
            req_err=r["req_err"],
            prog_status=r["prog_status"],
            otp_diff=a if diff_is_exactly(r["diff"], a) else diff_log(r["diff"]),
            exp=f"0x{_hexw(exp)}",
            word_after_sense=f"0x{_hexw(after1)}",
            word_after_resense2=f"0x{_hexw(after2)}",
            sense1_clks=sense1,
            sense2_clks=sense2,
        )
        await self._pass(tag, ok)

    async def _round(self, k: int, rnd: dict, ref: list[int]) -> None:
        """Step 15 (program, unchanged shadow) and step 16 (resense, model compare)."""
        name, a = rnd["field"], rnd["addr"]
        wi = field_word(name) + rnd["word"]
        old = ref[wi]
        tag = self._step()
        pre = await self._rd32(shadow_addr(name, rnd["word"]))
        r = await self._program(a, watch=False)
        after_prog = await self._rd32(shadow_addr(name, rnd["word"]))
        prog_ok = self._landed(r, a)
        new = old | (1 << rnd["bit"])
        ref[wi] = new
        # The reference of the next round is the model: this reference OR this bit.
        set_shadow_golden(self, self.plan.image, words=ref)
        await self._sense("CHK-PROG-ROUND")
        sensed = self._probe_all()
        mism = _mismatched_words(sensed, ref)
        fd = await self._rd32(shadow_addr(name, rnd["word"]))
        sip = ref[field_word("SIP_DIS")] | (ref[field_word("SIP_DIS") + 1] << 32)
        sys_ = ref[field_word("SYS_DIS")] | (ref[field_word("SYS_DIS") + 1] << 32)
        row = feat_ctrl_profile(self.plan.lc_raw, sip, sys_)
        feat = await self.fd.feat_ctrl()
        ok = (
            prog_ok
            and self.first_mismatch == 0
            and pre == old
            and after_prog == old
            and not mism
            and sensed[wi] == new
            and fd == new
            and feat == row.value
        )
        ok = self._grade(
            "PROG-ROUND",
            ok,
            round=k,
            field=name,
            bit_addr=a,
            otp_diff=a if diff_is_exactly(r["diff"], a) else diff_log(r["diff"]),
            busy=r["busy"],
            done=r["done"],
            req_err=r["req_err"],
            prog_status=r["prog_status"],
            shadow_pre=f"0x{pre:08x}",
            shadow_after_prog=f"0x{after_prog:08x}",
            shadow_after_sense=f"0x{sensed[wi]:08x}",
            fd_after_sense=f"0x{fd:08x}",
            exp_after_sense=f"0x{new:08x}",
            n_mismatch=len(mism),
            mismatched_words=mism[:16],
            first_sense_mismatch=self.first_mismatch,
            feat_exp=f"0x{row.value:016x}",
            feat_got=f"0x{feat:016x}",
            profile=row.log(),
        )
        await self._pass(tag, ok)
