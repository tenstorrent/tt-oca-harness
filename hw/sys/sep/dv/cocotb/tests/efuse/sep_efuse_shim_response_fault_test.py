# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A sense response with its status bit set leaves one shadow word at reset; a late program response.

Leg A: a shim response whose status bit is set during sensing still advances the
sensing word counter and leaves that shadow word unwritten, so it reads its reset
value 0x0, and sense done still rises. Every other word loads its staged value.
Leg B: a program request that waits for its shim response, with the program timeout
disabled, shows ``program_busy`` and not ``program_done`` while it waits, and shows
``program_done`` with ``program_status`` 0 and no busy after the response.
Leg C: a bank APB error on a post-sense READ or PROGRAM ends the command: the read
shows ``read_done``, ``read_status`` 1 and no busy, and the program shows ``program_done``,
``program_status`` 1 and no busy.
Leg D (step 13): two SMN-inbound writes of ``EFUSE_PROGRAM_REQ_TIMEOUT`` with AWPROT
0b101 and 0b000 each land; then a read and a write of the SHIM register
``EFUSE_BANK_INIT_TIME``, one from each master, in flight together over a sweep of
launch offsets: each read returns the value before or after the write, and a read after
the pair returns the written value. Then two
exclusive pairs (ARLOCK and AWLOCK 1) from the SMN-inbound master, each a read and a
write of ``EFUSE_BANK_INIT_TIME`` followed by a CPU-LSU read: both get OKAY and the
write lands. Then one halfword read and one halfword write of
``EFUSE_BANK_INIT_TIME`` on the CPU-LSU master, and the reset value.
Leg E (step 14): a held program with the program timeout disabled and its cycle count
0 waits busy for the response and completes with status 0 after the release.
Leg E2 (step 14b): ``EFUSE_BANK_INIT_TIME`` at 2^16 + 256 for one priming READ of
word r, then the reset value; a READ of word r with ``EFUSE_READ_REQ_TIMEOUT`` at 2^16
cycles times out, and one READ with the timeout disabled follows.
Leg F (step 15): ``EFUSE_PROGRAM_REQ_TIMEOUT`` back at its reset value;
``EFUSE_BANK_INIT_TIME`` written with every bit above bit 5 set, then one program and,
after the program shows done and no busy, one READ; then the reset value.
Leg G (step 16): the status bit on the sense response of a drawn control word, then of
the ``LC_STATE`` word.
Leg H (step 17, last): after a reset, ``EFUSE_BANK_INIT_TIME`` at 2^16 + 256 for one
priming program of bit a, then the reset value; a program of bit b with
``EFUSE_PROGRAM_REQ_TIMEOUT`` at 2^16 cycles times out, and one program of bit b with the
timeout disabled follows. The timeout status, wait and error bits, the absence of a late
SHIM response, the result of the program that follows and the unchanged bank are graded.

Sources: ``hw/sys/sep/doc/otp_fuse_controller.adoc`` (section Fuse Sensing and Boot
Sequencing, the sensing sequence, lines 102-109: ST_READ issues a single READ command for
all 256 shadow words, the shim returns one strobe per word, a strobe with its status bit
set advances the counter and leaves that word unwritten, and sense done rises after the
strobe of the last word); ``hw/sys/sep/regs/gen/adoc/blocks/sep_efuse_map.adoc``
(reset value 0x0 of every field except ``LC_STATE``);
``hw/ip/efuse/regs/gen/adoc/efuse_interface_ctrl.adoc`` (``EFUSE_INTERFACE_CTRL_STATUS``,
``EFUSE_PROGRAM_CTRL``, ``EFUSE_PROGRAM_REQ_TIMEOUT``, ``EFUSE_READ_CTRL``);
``hw/ip/efuse/doc/interface.adoc`` (section Fuse Command Protocol, the response status
bit and the READ command encoding; the reference SHIM sets the status on a write or
read-back PSLVERR); ``doc/integrator/src/smu-smc.adoc`` (a set status ends a firmware
read or program command with an error); ``doc/programmer/src/smc-programming.adoc``
(poll until busy clears and done is set; lines 1846-1850, the timeout applies only when
it is enabled); ``hw/ip/efuse/regs/efuse_interface_ctrl.rdl`` (``EFUSE_PROGRAM_REQ_TIMEOUT``
``sw = rw``, no AxPROT qualifier); ``hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl``
(``EFUSE_BANK_INIT_TIME``, ``sw = rw``, reset 0x20); ``hw/ip/efuse/doc/architecture.adoc``
(lines 231-233, the SHIM control register is an AXI4-Lite interface) with AMBA AXI
IHI 0022 (no ordering between transactions of different managers);
``hw/sys/sep/doc/fabric.adoc`` (lines 250-258, the inbound filter matches NS and source
ID only, and blocks traffic that matches no entry; lines 358-368, external masters reach
the system CSRs only through an enabled inbound filter entry).

Image: fixed TEST_DEV image of ``env/sep_efuse_plan.py`` (non-zero distinct words in
shadow words 10 to 254, no lock bit), written before the first reset. Draws:
``plan(test, seed)`` (word class and word w, spare bits a, b, c, timeout cycles T, hold
multiple m); after them the leaf stream draws spare bit d, read word r (10 to 254,
staged non-zero, no secret, digest or control word) and spare bits e and f (staged 0)
and s (staged 1), outside the control words and distinct from a, b, c, d.

Hooks: ``efuse_sense_status_inject_i`` with ``efuse_sense_status_word_i`` (status bit on
the sense response of word w); ``efuse_status_inject_read_i``,
``efuse_status_inject_write_i`` and ``efuse_status_inject_readback_i`` with the same
word select (after sense done, PSLVERR on the bank response of a READ, of the write of
a PROGRAM, or of its read-back, to that word); ``efuse_shim_resp_hold_i`` (the shim
response of a program request is withheld while it is high).

Checkers:
  CHK-SENSE-STATUS  sense shape, graded in three senses (``sense=control``,
                    ``sense=injected``, ``sense=injected_binned``): from the ``rst_ni`` release to the
                    ``sep_fuse_sense_done_o`` rise the post-guard command tap
                    (``efuse_shim_cmd_*_o``) shows exactly one READ command, the
                    response tap shows exactly one strobe per shadow word, and at the
                    sensing FSM ports (``efuse_shadow_resp_valid_o``,
                    ``efuse_shadow_sense_done_o``) there is one strobe per word and
                    ``fuse_sense_done_o`` first reads 1 exactly two cycles after the
                    cycle of the last strobe (``done_lat=2``).
                    The injected sense runs twice (``sense=injected``, then
                    ``sense=injected_binned``) and each instance also requires: sense
                    done rises within the bound, word w
                    reads 0x0 at ``efuse_shadow_probe_o`` and at the frontdoor, every
                    other word equals its staged value, and ``efuse_sense_done`` reads 1.
                    Control: the first sense loads word w with its non-zero staged value.
                    The check also requires that in the injected sense the shim responses at the
                    ``sep`` input (taps ``efuse_shim_resp_*_o``) are one per word, and
                    exactly one carries status 1: the response of word w, with the
                    staged data of word w.
  CHK-PROG-LIFE     with the response held, ``program_busy`` 1 and ``program_done`` 0 at
                    every clock of the window and every frontdoor read; after the
                    release done 1, status 0, busy 0 and the bit reads 1 at the direct
                    read. Control: the same program without a hold completes and burns.
                    Hook control: the held program shows its program command to the bit at
                    ``efuse_shim_command_req_o``, and the unheld control program completes in
                    fewer clocks than the held program spends from its go to the end of the
                    held window, so a response that the hold did not withhold would show
                    ``program_done`` inside the window (``CHK-HOOK FAIL`` otherwise). The
                    command request stays valid while the response is withheld, so the tap
                    shows one command.
  CHK-PROG-RESET    ``EFUSE_PROGRAM_CTRL`` read after the ``rst_ni`` that follows the
                    control program equals its RDL reset value on every field
                    (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl``, ``EFUSE_PROGRAM_CTRL``).
                    Control (``CTRL-PROG-RESET-PRE``): after the control program the
                    leaf clears ``program_enable`` and keeps ``efuse_data`` 1
                    (the address is in ``EFUSE_PROGRAM_ADDR``), and the read right before that ``rst_ni`` shows
                    ``efuse_data`` 1, so a register that the reset does not clear fails.

  CHK-SENSE-STATUS-CTRLWORD  the drawn control-word sense (step 16), with the status bit on the response of a
                    control word, drawn from shadow words 0 to 9 and 255 whose staged
                    value differs from the RDL reset value: that word reads its RDL reset
                    value at ``efuse_shadow_probe_o`` and ``sep_fuse_sense_done_o`` reads 1
                    (``hw/sys/sep/doc/otp_fuse_controller.adoc:105-107``: a strobe with
                    its status bit set advances the counter and leaves its word
                    unwritten; word 255 is graded the same way).
                    ``INFO-SENSE-STATUS-CTRLWORD-DRAW`` logs, on every seed, the drawn
                    word and ``drawn_255`` (1 when the drawn word is 255).
  CHK-SENSE-STATUS-CTRLWORD-FEAT  the same sense, every drawn word (255 included):
                    ``lcc_feat_ctrl_probe_o`` equals the profile row of the sensed
                    ``LC_STATE``, ``SIP_DIS`` and ``SYS_DIS`` shadows, with the drawn word
                    at its RDL reset value (``hw/sys/sep/doc/lifecycle_controller.adoc``,
                    Debug and Functional Feature Control and Per-LC-state Feature
                    Control Profile; an unwritten ``LC_STATE`` word decodes as INVALID,
                    which disables every feature). Word 255 is no profile input.
  CTRL-SENSE-FEAT-ROW  after the sense of the control program (step 6), with no
                    inject, ``lcc_feat_ctrl_probe_o`` equals the TEST_DEV profile row
                    of the staged ``SIP_DIS`` and ``SYS_DIS``, which is not 0
                    (``hw/sys/sep/doc/lifecycle_controller.adoc:366-367``: TEST_DEV,
                    SEC_DIS 0, no demotion enables ``~(SIP_DIS | SYS_DIS)`` per group;
                    the fixed filter-legal pair leaves a 0 bit in every group). It
                    shows that the feature-control output follows a sensed row, so the
                    INVALID row 0x0 of CHK-SENSE-STATUS-CTRLWORD-FEAT is not an output
                    stuck at 0 or held in reset.
  CHK-PROG-TIMEOUT-WAIT  a held program with the timeout enabled at T cycles: at the
                    (T-1)-th clock after the first clock ``efuse_program_busy_o`` reads 1,
                    ``efuse_program_busy_o`` reads 1 and ``efuse_program_done_o`` reads 0.
                    A missing busy rise fails. Control (``CTRL-PROG-TIMEOUT-ARMED``):
                    ``EFUSE_PROGRAM_REQ_TIMEOUT`` reads back the enable and T, and
                    ``EFUSE_PROGRAM_ADDR`` the address of bit c, before the go.
  CHK-PROG-TIMEOUT-STATUS  the same held program: the ``EFUSE_PROGRAM_CTRL`` read
                    m x T clocks after the go, before the hold release, shows
                    ``program_done`` 1 and ``program_status`` 1. A program that times out
                    fails, and a failed program completes with its done and status bits
                    set (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:96``;
                    ``doc/programmer/src/smc-programming.adoc:1824-1825,1846-1850``).
                    Control (``CTRL-PROG-TIMEOUT-PRE``): ``EFUSE_PROGRAM_CTRL`` shows
                    ``program_done`` and ``program_status`` 0 before the go, so a done or
                    status bit left from before the go cannot pass. A refused go also
                    sets both bits; ``CHK-PROG-TIMEOUT-WAIT`` shows that the go was
                    accepted. Control (``CTRL-PROG-TIMEOUT-HELD``): from the go to the
                    clock ``efuse_program_done_o`` rises, at least T clocks pass and no
                    shim response strobe or response status bit reaches the ``sep``
                    input, so the done and status come from the timeout and not from a
                    response or a bank error.
  CHK-READ-BANK-ERR  after a reset, a frontdoor READ of word r with the READ bank
                    error on: the first ``EFUSE_READ_CTRL`` read with ``read_done`` 1,
                    inside the poll bound, shows ``read_busy`` 0. No done fails.
  CHK-READ-BANK-ERR-STATUS  the same ``EFUSE_READ_CTRL`` read shows ``read_status`` 1,
                    one line per leg of CHK-READ-BANK-ERR-DATA.
                    A read that fails completes with its done and status bits set, and
                    an error from the eFuse macro is a failure that reaches the bank
                    (``doc/programmer/src/smc-programming.adoc:1824-1825,1846-1850``).
                    No done fails. Control (``CTRL-READ-BANK-ERR-PRE``):
                    ``EFUSE_READ_CTRL`` shows ``read_done``, ``read_busy`` and
                    ``read_status`` 0 before the go, so a status bit left from before
                    the go cannot pass. ``CTRL-BANK-ERR-INJ`` (``leg=read``) shows that
                    the read reached the bank, so a refused go cannot pass.
  CHK-READ-BANK-ERR-DATA  ``EFUSE_READ_INTERFACE_READ_DATA`` reads 0 after a READ of
                    word r with the bank error
                    (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:153``), one line per
                    leg: ``leg=after_reset`` (the read above) and
                    ``leg=after_good_read`` (a second one, after a READ of the same
                    word without the error). Control (``CTRL-READ-BANK-ERR-GOOD``):
                    that good READ ends with ``read_status`` 0 and a non-zero word
                    that holds every staged 1 bit, so a register that is never
                    loaded with 0 fails.
  CHK-PROG-BANK-ERR  one line per leg: ``leg=write`` (bit e, write error),
                    ``leg=write_set`` (bit s, which reads 1 at the direct read before the
                    go, so the read-back passes; write error), ``leg=readback`` (bit f,
                    read-back error). After the done poll ``program_done`` 1,
                    ``program_busy`` 0, ``program_status`` 1, and the one shim response at
                    the ``sep`` input carried status 1. A reset precedes the ``write_set``
                    and ``readback`` legs. Control (``CTRL-PROG-BANK-ERR-PRE``, one line per
                    leg): ``EFUSE_PROGRAM_CTRL`` shows done, busy and status 0 before the go.
                    Control (``CTRL-BANK-ERR-INJ``, one line per leg including
                    ``leg=read``): from the go to the done there is exactly one shim
                    response at the ``sep`` input; for the read leg it carries status 1.
                    Control (``CTRL-PROG-BANK-ERR-RB-BIT``): bit f is set in the ``data``
                    word of the one shim response and reads 1 at the direct read after the
                    ``readback`` leg, so the read-back verify passes and only the read-back
                    error can give status 1.
  CHK-AXPROT-WRITE  both SMN-inbound writes of ``EFUSE_PROGRAM_REQ_TIMEOUT`` get OKAY
                    and the CPU-LSU readback after each equals the written enable and
                    cycles. Control (``CTRL-AXPROT-PORT``): the AW handshakes at the
                    ``m_axi`` port carry AWPROT 0b101, then 0b000.
  CHK-SHIM-CONC     every trial of the sweep (2 x (2D + 1), D the larger measured round
                    trip, at most 128 clocks) gets OKAY on both accesses, the read
                    returns the value before or after the write of its pair, a read
                    after the pair returns the written value, and the
                    last read equals the last write. Controls: ``CTRL-SHIM-CONC-CAL``
                    (the first read returns the RDL reset value 0x20 and D is in
                    1 to 128), ``CTRL-SHIM-CONC-OVERLAP`` (in both d = 0 trials the
                    later of the AW, W and AR handshakes at the ``s_axi`` and ``m_axi``
                    ports comes before the earlier of the B and R handshakes),
                    ``CTRL-SHIM-CONC-RESTORE``
                    (the register reads 0x20 after the leg).
  CHK-SHIM-EXCL     in each of the two exclusive pairs (step 13c) the SMN-inbound read
                    and write with ARLOCK and AWLOCK 1 get OKAY, the read returns the
                    value before the pair, and the CPU-LSU read after it returns the
                    value the pair writes (``hw/ip/efuse/doc/architecture.adoc:231-233``:
                    the register sits on an AXI4-Lite interface, which has no exclusive
                    access, AMBA AXI IHI 0022 B1.1; a subordinate without exclusive
                    support answers OKAY and performs the access, IHI 0022 A7.2.5).
                    Controls: ``CTRL-SHIM-EXCL-LOCK`` (the AR and AW handshakes at the
                    ``m_axi`` port carry ARLOCK 1 and AWLOCK 1, in the order AR, AW,
                    AR, AW), ``CTRL-SHIM-EXCL-RESTORE`` (the register reads 0x20 after
                    the second pair).
  CHK-TMO-OFF-HOLD  a held program of spare bit g with ``EFUSE_PROGRAM_REQ_TIMEOUT`` 0:
                    ``program_busy`` 1 and ``program_done`` 0 at every clock of the held
                    window and every frontdoor read; after the release done 1, status 0,
                    busy 0, and bit g reads 1 at the direct read. Controls:
                    ``CTRL-TMO-OFF-ARMED`` (the register reads 0 before the go),
                    ``CTRL-TMO-OFF-PRE`` (done, busy, status and ``efuse_req_error`` 0
                    before the go), ``CTRL-TMO-OFF-HOOK`` (busy rose and the program
                    command to bit g reached ``efuse_shim_command_req_o``).
  CHK-SHIM-INIT-TIME  ``EFUSE_BANK_INIT_TIME`` reads back the written value (bits 31 to
                    6 set, bits 5 to 0 the complement of the drawn value). Controls:
                    ``CTRL-TMO-RESTORE``
                    (``EFUSE_PROGRAM_REQ_TIMEOUT`` reads its RDL reset value before the
                    leg), ``CTRL-SHIM-INIT-CMDS`` (the program shows done 1 and busy 0, a
                    program command to bit h and a READ command reach the command tap,
                    and the register still holds the value after them),
                    ``CTRL-SHIM-INIT-RESTORE`` (the register reads 0x20 after the leg).
  CHK-TMO-LONG-STATUS  ``leg=read``: the timed READ of step 14b, with the read timeout
                    enabled at T = 2^16 cycles and the SHIM command waiting 2^16 + 256
                    cycles, ends with ``read_done`` 1, ``read_status`` 1 and ``read_busy``
                    0 at the read after the done (``efuse_interface_ctrl.rdl:133``:
                    ``read_status`` is set when the read request times out). A missing
                    done fails.
  CHK-TMO-LONG-WAIT  ``leg=read`` and ``leg=prog``, the same timed command: from the first
                    clock its busy output (``efuse_read_busy_o``,
                    ``efuse_program_busy_o``) reads 1 to the first clock its done output
                    reads 1, at least T clocks pass
                    (``efuse_interface_ctrl.rdl:161-192``: the cycles the interface waits
                    for a response). The upper bound T + 8 is a DV tolerance; no
                    document gives one.
  CHK-TMO-LONG-ERRBITS  ``leg=read`` and ``leg=prog``, the same timed command:
                    ``EFUSE_INTERFACE_CTRL_STATUS`` shows
                    ``efuse_req_error``, ``efuse_program_addr_error`` and
                    ``efuse_read_addr_error`` 0 after the done. A command that exceeds
                    its timeout sets only its status bit, so no write-1-to-clear bit
                    needs a clear (``doc/programmer/src/smc-programming.adoc:1846-1850``).
  CHK-TMO-LONG-NEXT  ``leg=read``: the READ after it, with the timeout disabled, ends with
                    ``read_done`` 1 and ``read_status`` 0, returns the word r of the OTP
                    bank at ``otp_bank_probe_o``, and ``efuse_read_done_o``
                    is 0 on at least one clock between its go and its done
                    (``done_cleared``). Done of the timed READ clears when the next
                    go is accepted, the status reports the new READ, and a READ that
                    succeeds loads the response data
                    (``efuse_interface_ctrl.rdl:127,133,153``).
                    Controls: ``CTRL-TMO-LONG-INIT-ARMED`` (the SHIM register reads
                    2^16 + 256), ``CTRL-TMO-LONG-PRIME`` (the priming READ ends with done
                    1 and status 0), ``CTRL-TMO-LONG-ARMED`` (the timeout register reads
                    back the enable and T), ``CTRL-TMO-LONG-PRE`` (status 0 and no error
                    bit before the go), ``CTRL-TMO-LONG-HELD`` (busy rose and no SHIM
                    response strobe and no response status bit reaches the ``sep`` input
                    from before the go to the done, the done clock included, so the done
                    comes from the timeout), ``CTRL-TMO-LONG-RESTORE``
                    (``EFUSE_BANK_INIT_TIME`` and ``EFUSE_READ_REQ_TIMEOUT`` read their
                    RDL reset values after the leg).
  CHK-TMO-LONG-STATUS ``leg=prog``  the timed program of step 17 ends with
                    ``program_done`` 1, ``program_status`` 1 and ``program_busy`` 0
                    (``efuse_interface_ctrl.rdl:96``). Controls as for ``leg=read`` plus
                    ``CTRL-TMO-LONG-BITS-SET`` (bits a and b read 1 before the leg);
                    ``CTRL-TMO-LONG-RESTORE`` reads ``EFUSE_PROGRAM_REQ_TIMEOUT``.
  CTRL-SHIM-HALF-REACH  neither halfword access timed out or got DECERR, so both
                    reached the SHIM; any other response is the SHIM's answer (INFO).
  CTRL-SHIM-HALF-BUS  the halfword read and write of ``EFUSE_BANK_INIT_TIME`` (step 13d)
                    are LSU-legal ``lh`` and ``sh`` shapes at the ``s_axi`` port: one AR
                    and one AW handshake, each with the register address, AxLEN 0,
                    AxSIZE 1, AxBURST INCR, AxPROT 0b001 (``hw/sys/sep/doc/cpu.adoc``,
                    table ``sep-cpu-axprot-table``, LSU row), AxUSER the SEP source ID, the
                    ``lsu_attrs`` AxCACHE, AxREGION, AxQOS and AxLOCK; one W
                    handshake with WSTRB 0x3, WLAST 1 and WUSER the SEP source ID, bench
                    shaping: WUSER has no defined attribute
                    (``doc/integrator/src/smu-composition.adoc:238-240``).
                    ``CTRL-SHIM-HALF-RESTORE``: the register reads 0x20 after the leg.
  CHK-SENSE-STATUS-CTRLWORD and CHK-SENSE-STATUS-CTRLWORD-FEAT also run with
                    ``case=lc_state`` on every seed (``LC_STATE`` word, staged away from
                    its reset value); ``CTRL-SENSE-STATUS-CTRLWORD-INJ`` shows that the
                    inject reached that word.

  CHK-PROG-TIMEOUT-BUSY  the same ``EFUSE_PROGRAM_CTRL`` read as CHK-PROG-TIMEOUT-STATUS
                    shows ``program_busy`` 0 and ``program_status`` 1: a program that
                    times out has failed and completed, so it is no longer in progress
                    (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:84``, ``:90``, ``:96``).

  CHK-PROG-AFTER-TIMEOUT  after the timeout cell and the hold release, with no reset
                    between, a new unheld program of a fourth spare bit d with the
                    timeout disabled and its cycle count at the reset value ends with
                    ``program_done`` 1, ``program_status`` 0 and ``program_busy`` 0, and
                    bit d reads 1 at the direct OTP read: the SHIM sends no response for
                    the withdrawn command and runs the next command from its start
                    (``doc/integrator/src/smu-smc.adoc:467-473``). Bit c at the same
                    read is logged (``INFO-PROG-AFTER-TIMEOUT-C``): how the bank access
                    of a withdrawn command ends is the SHIM's choice.
  CHK-TMO-LONG-LATE  ``leg=read`` and ``leg=prog``: no SHIM response strobe and no
                    response status bit reaches the ``sep`` input from the timeout done
                    to W - T + the poll bound clocks after it, the done clock included, so
                    the withdrawn command gets no response, neither ``valid`` nor
                    ``status`` (``doc/integrator/src/smu-smc.adoc:467-471``).
  CHK-TMO-LONG-BANK  ``leg=prog``: the OTP bank at ``otp_bank_probe_o`` after the
                    program that follows the timed program equals the bank before the
                    timed program. Both commands program bit b, which reads 1 before
                    them, so a write anywhere else uses an address that was not the
                    payload when its command started
                    (``doc/integrator/src/smu-smc.adoc:461-462``).
  CHK-TMO-LONG-PROG-NEXT  ``leg=prog``: that program of bit b ends with ``program_done``
                    1, ``program_status`` 0 and ``program_busy`` 0
                    (``doc/integrator/src/smu-smc.adoc:467-473``).
                    Controls: ``CTRL-TMO-LONG-HOOK`` (the timed command reached the SHIM
                    command tap), ``CTRL-PROG-AFTER-TIMEOUT-OFF`` (the timeout register
                    reads the enable 0 before the program of bit d).

Log-only: ``INFO-PROG-AFTER-TIMEOUT-C`` (bit c at the direct OTP read after the program of bit d).
``INFO-PROG-BANK-ERR-BIT`` (bits e and f at the direct read after their legs; the
control ``CTRL-PROG-BANK-ERR-RB-BIT`` also requires bit f).
``INFO-SHIM-INIT-TIME`` (``EFUSE_PROGRAM_CTRL``, the READ result, their clocks and bit h,
for the program and the READ issued after the large value is written to
``EFUSE_BANK_INIT_TIME``; no text states when a written init time takes effect or how it
bounds a command).

Step 17 runs after the last sense of the leaf, so a stray bank write changes no later
step.

``INFO-SHIM-HALF`` (the response codes and the read data of the halfword read and
write of the SHIM register, and the register value after them; the reference SHIM
answers these, and no document states how its register takes a halfword access).

Draws after the ones above: spare bits g and h (distinct from a to f and s),
``init_time_low`` (a 6-bit value whose complement is written to bits 5 to 0 of the
init time), ``conc_ext_reads`` (which master reads in the sweep), a register-value
stream ``SepSeededRng(seed ^ 0x53524652)``, and the halfword stream
``SepSeededRng(seed ^ 0x53484846)`` (the written halfword).

FCOV: the graded window is open over the second injected sense and the held program,
each to its own grade. The control sense and the first injected sense are graded
with the window closed, so the window opens on a sense only after the same check has
passed. The bank-error legs and steps 13 to 17 run with the window closed and sample
nothing. Every sample of the leaf (``cp_sense_status_word``, ``cp_sense_shape``,
``x_prog_lifecycle``) is held with the tag of its graded step (``set_ef_hold_tag``) and
samples only when the leaf writes that tag to the pass label (``set_ef_hold_pass``)
after the check of that instance passed: CHK-SENSE-STATUS of the second injected sense,
and CHK-PROG-RESET with its control and CHK-PROG-LIFE with its hook control for the held
program. The first failed check or missing control closes the window and keeps it closed
for the rest of the leaf.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog, word_digest
from env.sep_efuse_bank_watch import WORD_MASK, SepShimCmdMonitor, bank_words
from env.sep_efuse_image import SHADOW_BASE
from env.sep_efuse_plan import (
    DIGEST_FIELDS,
    PROGRAM_ADDR_ADDR,
    PROGRAM_CTRL_ADDR,
    READ_ADDR_ADDR,
    READ_CTRL_ADDR,
    SECRET_FIELDS,
    SHIM_CTRL_WORDS,
    SPARE_FIELDS,
    STATUS_ADDR,
    T_SHIM_FAULT,
    bit_address,
    feat_ctrl_profile,
    field_n_words,
    field_word,
    plan,
    program_addr_word,
    program_ctrl_word,
    read_addr_word,
    read_ctrl_word,
    used_bits,
    zero_bits,
)
from env.sep_efuse_test_lib import (
    SepEfuseFd,
    clocks_to_sense,
    direct_word,
    probe_words,
    rst_pulse,
    set_shadow_golden,
)
from env.sep_fabric_common import RESP_DECERR, RESP_NAME, RESP_OKAY, SEP_SOURCE_ID, lsu_attrs
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_ef_hold_pass,
    set_ef_hold_tag,
)
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL, RegBlock, sym, word_reset
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter, SepInboundFilterCfg

TEST = T_SHIM_FAULT

_IC = EFUSE_INTERFACE_CTRL
_PG_TMO_ADDR = _IC.addr("EFUSE_PROGRAM_REQ_TIMEOUT")
_TMO_EN = _IC.field_mask("EFUSE_PROGRAM_REQ_TIMEOUT", "program_req_timeout_enable")
_TMO_CYC = _IC.field_mask("EFUSE_PROGRAM_REQ_TIMEOUT", "program_req_timeout_cycles")
_TMO_CYC_RESET = _IC.field_reset("EFUSE_PROGRAM_REQ_TIMEOUT", "program_req_timeout_cycles")
_M_SENSE_DONE = _IC.field_mask("EFUSE_INTERFACE_CTRL_STATUS", "efuse_sense_done")
_M_PG_BUSY = _IC.field_mask("EFUSE_PROGRAM_CTRL", "program_busy")
_M_PG_DONE = _IC.field_mask("EFUSE_PROGRAM_CTRL", "program_done")
_M_PG_STATUS = _IC.field_mask("EFUSE_PROGRAM_CTRL", "program_status")
_M_PG_DATA = _IC.field_mask("EFUSE_PROGRAM_CTRL", "efuse_data")
_M_PG_FIELDS = _IC.mask32("EFUSE_PROGRAM_CTRL")
_PG_RESET = _IC.reset32("EFUSE_PROGRAM_CTRL")
_M_RD_DONE = _IC.field_mask("EFUSE_READ_CTRL", "read_done")
_M_RD_BUSY = _IC.field_mask("EFUSE_READ_CTRL", "read_busy")
_M_RD_STATUS = _IC.field_mask("EFUSE_READ_CTRL", "read_status")
_RD_DATA_ADDR = _IC.addr("EFUSE_READ_INTERFACE_READ_DATA")
_M_REQ_ERR = _IC.field_mask("EFUSE_INTERFACE_CTRL_STATUS", "efuse_req_error")
_TMO_MASK = _TMO_EN | _TMO_CYC
_TMO_RESET = _IC.reset32("EFUSE_PROGRAM_REQ_TIMEOUT")
# The SHIM control register (hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl).
_SHIM = RegBlock("SEP_EXTERNAL_EFUSE_SHIM_CTRL")
_SHIM_ADDR = _SHIM.addr("EFUSE_BANK_INIT_TIME")
_SHIM_RESET = _SHIM.reset("EFUSE_BANK_INIT_TIME")
_SHIM_MASK = _SHIM.mask_all("EFUSE_BANK_INIT_TIME")
# AxPROT of the SMN-inbound accesses: secure (bit 1 clear), so one inbound filter entry
# with allow_ns 0 admits both; privileged instruction, then unprivileged data.
_PROT_PRIV_INSTR = 0b101
_PROT_DATA = 0b000
_AXPROT_BITS = 0b111
# ARLOCK and AWLOCK 1: an exclusive access (AMBA AXI IHI 0022, A7.2).
_EXCL = {"lock": 1}
# Bound of the launch-offset sweep of the concurrent SHIM read and write, in clocks. It
# bounds the sweep to 2 x 257 trials, which fits the testlist timeout.
_CONC_D_MAX = 128
# Salt of the stream that draws the SHIM and timeout register values.
_REG_SALT = 0x5352_4652
# Salt of the stream that draws the halfword written to the SHIM register.
_HALF_SALT = 0x5348_4846
_RD_TMO_ADDR = _IC.addr("EFUSE_READ_REQ_TIMEOUT")
_RD_TMO_EN = _IC.field_mask("EFUSE_READ_REQ_TIMEOUT", "read_req_timout_enable")
_RD_TMO_CYC = _IC.field_mask("EFUSE_READ_REQ_TIMEOUT", "read_req_timeout_cycles")
_RD_TMO_MASK = _RD_TMO_EN | _RD_TMO_CYC
_RD_TMO_RESET = _IC.reset32("EFUSE_READ_REQ_TIMEOUT")
_M_ERR_BITS = (
    _M_REQ_ERR
    | _IC.field_mask("EFUSE_INTERFACE_CTRL_STATUS", "efuse_program_addr_error")
    | _IC.field_mask("EFUSE_INTERFACE_CTRL_STATUS", "efuse_read_addr_error")
)
# Steps 14b and 17: the timeout at 2^16 cycles, so the timeout counter reaches bit 16.
# The reference SHIM loads its init-time counter from EFUSE_BANK_INIT_TIME when a
# command ends its init wait, and the next command of the same kind waits that many
# cycles (hw/ip/efuse/rtl/efuse_interface_shim.sv:114-115,184-205 read,
# :279-280,365-384 program), so one priming command sets the wait of the timed one.
_TMO_LONG_T = 1 << 16
_TMO_LONG_MARGIN = 256
_TMO_LONG_HOLD = _TMO_LONG_T + _TMO_LONG_MARGIN
# DV tolerance over T from the busy rise to the done; no document states a bound.
_TMO_LONG_TOL = 8
# A CPU-LSU lh or sh to region 2 (0x2000_0000): one beat, INCR, AxPROT 0b001
# (hw/sys/sep/doc/cpu.adoc, table sep-cpu-axprot-table, LSU row). crt0 marks region 2
# side-effect (fw/startup/crt0.s:44-51), so the access keeps AxSIZE 1 and carries
# AxCACHE 0. AxID 0 for the load and 1 for the store is
# the choice of this leaf.
_HALF_SIZE = 1
_HALF_BYTES = 2
_BURST_INCR = 1
_LSU_PROT = 0b001
_HALF_IDS = {"ar": 0, "aw": 1}
# WSTRB of a halfword at byte 0 of the 64-bit s_axi data bus.
_HALF_STRB = 0x3
# One shadow word per 32-bit register of the MAP window.
_N_WORDS = sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_REG_MAP_SIZE") // 4
# READ commands of one sense: ST_READ issues a single READ command for all shadow
# words (hw/sys/sep/doc/otp_fuse_controller.adoc:102).
_SENSE_READ_CMDS = 1
# Sense-done latency at the sensing FSM ports, in clk_i cycles from the cycle of the
# last response strobe: the last word arrives in cycle n+1, the FSM is in
# ST_FINISHED from cycle n+2 and fuse_sense_done_o is high from cycle n+3
# (hw/sys/sep/doc/otp_fuse_controller.adoc:107-108 and its sensing timing diagram).
_SENSE_DONE_LAT = 2

# Test parameters (the contract leaves them to the test).
_FIRST_SENSE_BOUND = 20_000
_SENSE_BOUND_MULT = 4  # injected-sense bound, in sense times
_HOLD_MULT = 2  # held window, in sense times (over the 64-clock sampler window)
_HOLD_READS = 4  # frontdoor reads of EFUSE_PROGRAM_CTRL inside the held window
_POLL_BOUND_MULT = 4  # bound of a program_done or busy poll, in sense times
_REL_SETTLE = 128  # clocks after the release done (over the 64-clock sampler window)
_RST_HOLD = 20
_FEAT_WIN = 20  # clocks after sense done over which FEAT_CTRL must settle and hold
# Shadow words of the secret and token-digest fields: a log prints them only as a digest.
_HIDDEN_WORDS = frozenset(
    field_word(f) + k for f in SECRET_FIELDS + DIGEST_FIELDS for k in range(field_n_words(f))
)
_PASS_HOLD = 2  # clocks a step tag stays on the pass label
# Hold tags of the graded steps (set_ef_hold_tag).
_TAG_SENSE, _TAG_LIFE = 1, 2


def _b(v: int, m: int) -> int:
    return int(bool(v & m))


def _wfmt(word: int, v: int, spec: str = "08x") -> str:
    """Shadow word ``word`` with value ``v`` in hex; a non-zero hidden word as ``sha:<word_digest>``."""
    return f"sha:{word_digest([v])}" if v and word in _HIDDEN_WORDS else f"0x{v:{spec}}"


class _SenseRec:
    """Taps of one sense, from the ``rst_ni`` release to the sense-done rise.

    ``resp`` holds (status, data) of each response strobe and ``strobe_clks`` its
    clock; ``rise_clk`` is the clock on which ``sep_fuse_sense_done_o`` first reads 1.
    ``fsm_strobe_clks`` and ``fsm_rise_clk`` are the same two events at the sensing
    FSM ports (taps ``efuse_shadow_resp_valid_o`` and ``efuse_shadow_sense_done_o``),
    where the specification states the sense-done latency.
    Clock 1 is the first clock with ``rst_ni`` high. ``shim`` is the command-tap
    monitor, started while ``rst_ni`` is low and the command valid is known (the reset
    holds it at 0, so every command it records after ``m0`` is a command of this
    sense); ``m_end`` is its mark at the sense-done rise.
    """

    def __init__(self) -> None:
        self.resp: list[tuple[int, int]] = []
        self.strobe_clks: list[int] = []
        self.rise_clk: int | None = None
        self.fsm_strobe_clks: list[int] = []
        self.fsm_rise_clk: int | None = None
        self.shim: SepShimCmdMonitor | None = None
        self.m0 = None
        self.m_end = None

    def clear(self) -> None:
        self.resp.clear()
        self.strobe_clks.clear()
        self.rise_clk = None
        self.fsm_strobe_clks.clear()
        self.fsm_rise_clk = None

    def cmds(self) -> list:
        """Command records of the sense, from ``m0`` to the sense-done rise."""
        if self.shim is None or self.m_end is None:
            return []
        return [c for c in self.shim.commands_since(self.m0) if c.clk <= self.m_end.clk]

    async def stop(self) -> None:
        if self.shim is not None:
            await self.shim.stop()

    def shape(self, done: bool) -> dict:
        """Graded sense shape; ``done`` says that the monitor saw the rise."""
        cmds = self.cmds()
        reads = sum(int(c.is_read) for c in cmds)
        last = self.fsm_strobe_clks[-1] if self.fsm_strobe_clks else None
        rise = self.fsm_rise_clk
        lat = None if rise is None or last is None else rise - last
        exact = done and len(self.fsm_strobe_clks) == _N_WORDS and lat == _SENSE_DONE_LAT
        ok = done and reads == _SENSE_READ_CMDS and len(self.resp) == _N_WORDS and exact
        return {
            "ok": ok,
            "read_cmds": reads,
            "cmds": len(cmds),
            "strobes": len(self.resp),
            "fsm_strobes": len(self.fsm_strobe_clks),
            "fsm_last_strobe_clk": "none" if last is None else last,
            "fsm_rise_clk": "none" if rise is None else rise,
            "done_lat": "none" if lat is None else lat,
            "done_lat_exp": _SENSE_DONE_LAT,
            "rise_clk": "none" if self.rise_clk is None else self.rise_clk,
        }


def _profile_row(words: list[int]):
    """Feature-control profile row of the ``LC_STATE``, ``SIP_DIS`` and ``SYS_DIS`` shadows."""
    sip_w, sys_w = field_word("SIP_DIS"), field_word("SYS_DIS")
    return feat_ctrl_profile(
        words[field_word("LC_STATE")] & 0xF,
        words[sip_w] | words[sip_w + 1] << 32,
        words[sys_w] | words[sys_w + 1] << 32,
    )


@pyuvm.test()
class sep_efuse_shim_response_fault_test(sep_base_test):
    """Sense status bit on one word; program lifecycle with a withheld shim response."""

    required_evidence = (
        "CHK-SENSE-STATUS",
        "CHK-PROG-LIFE",
        "CHK-PROG-RESET",
        "CHK-SENSE-STATUS-CTRLWORD-FEAT",
        "CHK-PROG-TIMEOUT-WAIT",
        "CHK-PROG-TIMEOUT-STATUS",
        "CHK-PROG-TIMEOUT-BUSY",
        "CHK-READ-BANK-ERR",
        "CHK-READ-BANK-ERR-STATUS",
        "CHK-READ-BANK-ERR-DATA",
        "CHK-PROG-BANK-ERR",
        "CHK-AXPROT-WRITE",
        "CHK-SHIM-CONC",
        "CHK-TMO-OFF-HOLD",
        "CHK-SHIM-INIT-TIME",
        "CHK-SHIM-EXCL",
        "CHK-SENSE-STATUS-CTRLWORD",
        "CHK-TMO-LONG-STATUS",
        "CHK-TMO-LONG-WAIT",
        "CHK-TMO-LONG-ERRBITS",
        "CHK-TMO-LONG-NEXT",
        "CHK-PROG-AFTER-TIMEOUT",
        "CHK-TMO-LONG-LATE",
        "CHK-TMO-LONG-PROG-NEXT",
        "CHK-TMO-LONG-BANK",
    )

    async def _rd(self, addr: int) -> int:
        return await self.fd.rd(addr)

    async def _wr(self, addr: int, data: int) -> None:
        await self.fd.wr(addr, data)

    async def _direct_bit(self, spare: dict) -> tuple[int, int]:
        """(word, bit) of a programmed spare bit at the direct OTP read."""
        word = await direct_word(self, spare["addr"] // 32)
        return word, (word >> spare["bit"]) & 1

    async def _otp_read_obs(
        self, bit_addr: int, bound: int, cleared: dict | None = None
    ) -> tuple[int, int, int] | None:
        """(read_done, read_status, data) of the OTP word that holds ``bit_addr``.

        Polls ``EFUSE_READ_CTRL`` every 8 clocks for ``read_done``; None at the bound.
        It never raises on ``read_status`` or a missing done, so a log-only record can
        report every outcome. ``read_enable`` is cleared before it returns.

        With ``cleared`` it records, from the go write to the first poll with
        ``read_done`` 1, the clocks with ``efuse_read_done_o`` 0 (``clks``) and the
        polls with ``read_done`` 0 (``polls``).
        """
        dut = cocotb.top
        await self._wr(READ_ADDR_ADDR, read_addr_word(bit_addr // 32 * 32))
        low = {"clks": 0, "polls": 0}

        async def _sample() -> None:
            while True:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                if not self.rd_known(dut.efuse_read_done_o) & 1:
                    low["clks"] += 1

        task = cocotb.start_soon(_sample()) if cleared is not None else None
        await self._wr(READ_CTRL_ADDR, read_ctrl_word())
        out = None
        start = self.clk
        while self.clk - start < bound:
            v = await self._rd(READ_CTRL_ADDR)
            if v & _M_RD_DONE:
                out = (1, _b(v, _M_RD_STATUS), await self._rd(_RD_DATA_ADDR))
                break
            low["polls"] += 1
            await ClockCycles(dut.clk_i, 8)
        if task is not None:
            task.kill()
            cleared.update(low)
        await self._wr(READ_CTRL_ADDR, 0)
        return out

    async def _held_window(
        self, poll_bound: int, hold_win: int
    ) -> tuple[int | None, dict, list[int]]:
        """Busy poll of a held program, then ``hold_win`` clocks of the program taps.

        Returns the first ``EFUSE_PROGRAM_CTRL`` read with ``program_busy`` 1 while
        ``efuse_program_busy_o`` is 1 (None at the bound); the record of the window
        (``n`` clocks, ``bad`` clocks with ``efuse_program_busy_o`` not 1 or
        ``efuse_program_done_o`` not 0, and the first bad one); and the ``_HOLD_READS``
        frontdoor reads of ``EFUSE_PROGRAM_CTRL`` spread over the window.
        """
        dut = cocotb.top
        busy_seen = None
        start = self.clk
        while self.clk - start < poll_bound:
            v = await self._rd(PROGRAM_CTRL_ADDR)
            if _b(v, _M_PG_BUSY) and self.rd(dut.efuse_program_busy_o):
                busy_seen = v
                break
        held = {"n": 0, "bad": 0, "first_bad": None}

        async def _sample() -> None:
            for _ in range(hold_win):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                held["n"] += 1
                busy = self.rd(dut.efuse_program_busy_o)
                done = self.rd(dut.efuse_program_done_o)
                if busy != 1 or done != 0:
                    held["bad"] += 1
                    if held["first_bad"] is None:
                        held["first_bad"] = (held["n"], busy, done)

        reads: list[int] = []
        if busy_seen is not None:
            task = cocotb.start_soon(_sample())
            gap = hold_win // (_HOLD_READS + 1)
            for _ in range(_HOLD_READS):
                await ClockCycles(dut.clk_i, gap)
                reads.append(await self._rd(PROGRAM_CTRL_ADDR))
            await task
        return busy_seen, held, reads

    def _probe_words(self) -> list[int]:
        return probe_words(self, cocotb.top.efuse_shadow_probe_o, _N_WORDS)

    async def _poll_pg(self, mask: int, bound: int) -> int | None:
        """Read ``EFUSE_PROGRAM_CTRL`` until every bit of ``mask`` is 1; None at the bound."""
        dut = cocotb.top
        start = self.clk
        while self.clk - start < bound:
            v = await self._rd(PROGRAM_CTRL_ADDR)
            if v & mask == mask:
                return v
            await ClockCycles(dut.clk_i, 8)
        return None

    async def _sense_mon(self, rec: _SenseRec) -> None:
        """Command and response taps of one sense, into ``rec``.

        Records, from the first clock after ``rst_ni`` was seen low to the
        ``sep_fuse_sense_done_o`` rise, (status, data) and the clock of every clock with
        the response valid at the ``sep`` input (taps ``efuse_shim_resp_*_o``). The
        sense reads words 0 to 255 in order, so response k is the response of word k.
        The clocks of the response valid and the first ``fuse_sense_done_o`` high at
        the sensing FSM ports (taps ``efuse_shadow_*_o``) are recorded in the same
        loop. Commands at the post-guard tap (``efuse_shim_cmd_*_o``) are recorded by a
        ``SepShimCmdMonitor`` started on the first clock with ``rst_ni`` low and the
        command valid known.
        """
        dut = cocotb.top
        seen_reset = False
        clk = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if not self.rd_known(dut.rst_ni) & 1:
                seen_reset = True
                rec.clear()
                clk = 0
                if rec.shim is None and str(dut.efuse_shim_cmd_valid_o.value).strip() in (
                    "0",
                    "1",
                ):
                    rec.shim = SepShimCmdMonitor(dut).start()
                    rec.m0 = rec.shim.mark()
                continue
            if not seen_reset:
                continue
            clk += 1
            if self.rd_known(dut.efuse_shim_resp_valid_o) & 1:
                rec.resp.append(
                    (
                        self.rd_known(dut.efuse_shim_resp_status_o) & 1,
                        self.rd_known(dut.efuse_shim_resp_data_o) & WORD_MASK,
                    )
                )
                rec.strobe_clks.append(clk)
            if self.rd_known(dut.efuse_shadow_resp_valid_o) & 1:
                rec.fsm_strobe_clks.append(clk)
            if rec.fsm_rise_clk is None and self.rd_known(dut.efuse_shadow_sense_done_o) & 1:
                rec.fsm_rise_clk = clk
            if self.rd_known(dut.sep_fuse_sense_done_o) & 1:
                rec.rise_clk = clk
                if rec.shim is not None:
                    rec.m_end = rec.shim.mark()
                return

    def _grade(self, name: str, cond: bool, **fields) -> bool:
        """Grade one check; the first FAIL closes the graded window for the rest of the leaf."""
        if not cond:
            close_graded_window(self.logger)
            self.graded_fail = True
        return self.chk.ok(name, cond, **fields)

    def _ctrl(self, name: str, cond: bool, **fields) -> bool:
        """Log one control; a missing control closes the graded window like a FAIL."""
        if not cond:
            close_graded_window(self.logger)
            self.graded_fail = True
        return self.chk.ctrl(name, cond, **fields)

    async def _feat_row_live(self, staged: list[int]) -> None:
        """CTRL-SENSE-FEAT-ROW: after a sense of the staged image, the feature controls
        equal its non-zero TEST_DEV profile row, so a CHK-SENSE-STATUS-CTRLWORD-FEAT
        pass at the all-zero INVALID row is not an output stuck at 0."""
        dut = cocotb.top
        await ReadOnly()
        feat = self.rd_known(dut.lcc_feat_ctrl_probe_o)
        await RisingEdge(dut.clk_i)
        row = _profile_row(staged)
        self._ctrl(
            "SENSE-FEAT-ROW",
            row.state == "TEST_DEV" and row.value != 0 and feat == row.value,
            feat=f"0x{feat:016x}",
            exp=f"0x{row.value:016x}",
            state=row.state,
            row=row.row,
        )

    def _open_window(self) -> None:
        """Open the graded window unless a check or control of this leaf has failed."""
        if not self.graded_fail:
            open_graded_window(TEST, self.logger)

    async def _release(self, tag: int, ok: bool) -> None:
        """End step ``tag``; its held samples sample only when ``ok`` and no FAIL so far.

        The window is still open here; the caller closes it after.
        """
        set_ef_hold_tag(0, self.logger)
        if not ok or self.graded_fail:
            return
        set_ef_hold_pass(tag, self.logger)
        await ClockCycles(cocotb.top.clk_i, _PASS_HOLD)
        set_ef_hold_pass(0, self.logger)

    async def _injected_sense(
        self,
        w: int,
        staged: list[int],
        sense_bound: int,
        ctl_ok: bool,
        ctl_w: int,
        label: str,
        binned: bool,
    ) -> bool:
        """One injected sense at word ``w`` and its ``CHK-SENSE-STATUS`` grade.

        With ``binned`` the graded window is open from before the reset to the end of
        the sense (``_open_window``: only while no check or control has failed).
        """
        dut = cocotb.top
        p = self.p
        dut.efuse_sense_status_word_i.value = w
        dut.efuse_sense_status_inject_i.value = 1
        if binned:
            self._open_window()
            set_ef_hold_tag(_TAG_SENSE, self.logger)
        rec = _SenseRec()
        resp_task = cocotb.start_soon(self._sense_mon(rec))
        await rst_pulse(self, hold=_RST_HOLD)
        n = await clocks_to_sense(self, sense_bound, started=True)
        await ClockCycles(dut.clk_i, 20)
        resp_done = resp_task.done()
        if not resp_done:
            resp_task.cancel()
        shape = rec.shape(resp_done)
        await rec.stop()
        resp = rec.resp
        # Exactly one response of the sense carries status 1, at word w,
        # with the staged data, and the sense has one response per word.
        err_idx = [k for k, (st, _d) in enumerate(resp) if st]
        resp_w = resp[w] if len(resp) > w else None
        resp_ok = (
            resp_done
            and len(resp) == _N_WORDS
            and err_idx == [w]
            and resp_w is not None
            and resp_w[1] == staged[w]
        )
        probe = self._probe_words()
        got_w = await self._rd(SHADOW_BASE + 4 * w)
        got_w1 = await self._rd(SHADOW_BASE + 4 * (w + 1))
        status = await self._rd(STATUS_ADDR)
        dut.efuse_sense_status_inject_i.value = 0
        others = [i for i in range(_N_WORDS) if i != w and probe[i] != staged[i]]
        rst_w = word_reset(SHADOW_BASE + 4 * w)
        ok = self._grade(
            "SENSE-STATUS",
            n is not None
            and ctl_ok
            and resp_ok
            and shape["ok"]
            and probe[w] == rst_w
            and got_w == rst_w
            and got_w1 == staged[w + 1]
            and not others
            and _b(status, _M_SENSE_DONE) == 1,
            sense=label,
            word=w,
            word_class=p.leg["word_class"],
            got_probe=_wfmt(w, probe[w], "x"),
            got_read=_wfmt(w, got_w, "x"),
            reset=f"0x{rst_w:x}",
            staged=_wfmt(w, staged[w]),
            next_read=_wfmt(w + 1, got_w1),
            others_equal=int(not others),
            others_bad=",".join(str(i) for i in others[:8]) or "none",
            sense_done=int(n is not None),
            t_sense_inj="none" if n is None else n,
            status_sense_done=_b(status, _M_SENSE_DONE),
            ctl_word=_wfmt(w, ctl_w),
            resp_strobes=len(resp),
            resp_status_words=",".join(str(k) for k in err_idx[:8]) or "none",
            resp_w_status="none" if resp_w is None else resp_w[0],
            resp_w_data="none" if resp_w is None else _wfmt(w, resp_w[1]),
            read_cmds=shape["read_cmds"],
            cmds=shape["cmds"],
            fsm_strobes=shape["fsm_strobes"],
            fsm_last_strobe_clk=shape["fsm_last_strobe_clk"],
            fsm_rise_clk=shape["fsm_rise_clk"],
            done_lat=shape["done_lat"],
            done_lat_exp=shape["done_lat_exp"],
            rise_clk=shape["rise_clk"],
        )
        if binned:
            await self._release(_TAG_SENSE, ok)
        close_graded_window(self.logger)
        return ok

    def _draw_spare(self, name: str, cands: list, taken: set[int]) -> dict:
        """One spare bit from ``cands`` ((field, (word, bit)) pairs), not in ``taken``."""
        fld, (ww, bit) = self.p.draw.choice(
            name, [(fl, wb) for fl, wb in cands if bit_address(fl, *wb) not in taken]
        )
        spare = {"field": fld, "word": ww, "bit": bit, "addr": bit_address(fld, ww, bit)}
        self.logger.info(
            "INFO-DRAW seed=%d name=%s value={field:%s,word:%d,bit:%d,addr:0x%x}",
            self.seed,
            name,
            fld,
            ww,
            bit,
            spare["addr"],
        )
        return spare

    async def _resp_mon(self, out: list[int], data: list[int] | None = None) -> None:
        """Status of every shim response strobe at the ``sep`` input, into ``out``;
        with ``data``, its ``data`` word too."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd_known(dut.efuse_shim_resp_valid_o) & 1:
                out.append(self.rd_known(dut.efuse_shim_resp_status_o) & 1)
                if data is not None:
                    data.append(self.rd_known(dut.efuse_shim_resp_data_o) & WORD_MASK)

    async def _reset_to_frontdoor(self, sense_bound: int) -> None:
        """Pulse ``rst_ni``, wait for sense done and for the CPU reset release.

        The frontdoor enters at the CPU LSU demux, which sep_cpu_reset_n holds in
        reset for the reset synchronizer clocks after sense done. An AW sent before
        that release is not counted, and its B response underflows the ID counter.
        """
        dut = cocotb.top
        await rst_pulse(self, hold=_RST_HOLD)
        if await clocks_to_sense(self, sense_bound, started=True) is None:
            raise AssertionError(f"sense done missing after the bank-error reset seed={self.seed}")
        for _ in range(8):
            if self.rd(dut.sep_cpu_reset_n_o, allow_unknown=True):
                break
            await RisingEdge(dut.clk_i)
            await ReadOnly()
        else:
            raise AssertionError(
                f"sep_cpu_reset_n_o low after the bank-error sense seed={self.seed}"
            )
        await RisingEdge(dut.clk_i)

    async def _prog_bank_err(
        self, leg: str, spare: dict, mode, bound: int, pre_bit: int | None
    ) -> list[int]:
        """One program of ``spare`` with the bank-error mode ``mode`` on its word.

        Grades ``CHK-PROG-BANK-ERR``: after the done, ``program_done`` 1,
        ``program_busy`` 0, ``program_status`` 1, and the one shim response at the
        ``sep`` input carried status 1. ``CTRL-BANK-ERR-INJ`` requires that one response.
        ``CTRL-PROG-BANK-ERR-PRE`` requires ``program_done``, ``program_busy`` and
        ``program_status`` 0 before the go, so the graded done and status are this leg's.
        Returns the ``data`` word of each shim response.
        """
        dut = cocotb.top
        dut.efuse_sense_status_word_i.value = spare["addr"] // 32
        resp: list[int] = []
        resp_data: list[int] = []
        mon = cocotb.start_soon(self._resp_mon(resp, resp_data))
        mode.value = 1
        await self._wr(_PG_TMO_ADDR, _TMO_CYC_RESET)
        pre = await self._rd(PROGRAM_CTRL_ADDR)
        self._ctrl(
            "PROG-BANK-ERR-PRE",
            _b(pre, _M_PG_DONE) == 0 and _b(pre, _M_PG_STATUS) == 0 and _b(pre, _M_PG_BUSY) == 0,
            leg=leg,
            pg=f"0x{pre:08x}",
            done=_b(pre, _M_PG_DONE),
            busy=_b(pre, _M_PG_BUSY),
            status=_b(pre, _M_PG_STATUS),
        )
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(spare["addr"]))
        go = self.clk
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        pg = await self._poll_pg(_M_PG_DONE, bound)
        clks = self.clk - go
        pg = await self._rd(PROGRAM_CTRL_ADDR) if pg is not None else None
        mode.value = 0
        mon.cancel()
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1, enable=0, go=0))
        resp_status = ",".join(map(str, resp)) or "none"
        self._ctrl(
            "BANK-ERR-INJ",
            len(resp) == 1,
            leg=leg,
            addr=spare["addr"],
            resp_n=len(resp),
            resp_status=resp_status,
        )
        extra = {} if pre_bit is None else {"pre_bit": pre_bit}
        self._grade(
            "PROG-BANK-ERR",
            pg is not None
            and _b(pg, _M_PG_DONE) == 1
            and _b(pg, _M_PG_BUSY) == 0
            and _b(pg, _M_PG_STATUS) == 1
            and resp == [1],
            leg=leg,
            bit_addr=spare["addr"],
            **extra,
            resp_n=len(resp),
            resp_status=resp_status,
            pg="none" if pg is None else f"0x{pg:08x}",
            done="none" if pg is None else _b(pg, _M_PG_DONE),
            busy="none" if pg is None else _b(pg, _M_PG_BUSY),
            status="none" if pg is None else _b(pg, _M_PG_STATUS),
            clks=clks,
        )
        return resp_data

    async def _acc(
        self,
        op: SepAxiOp,
        addr: int,
        data: int = 0,
        *,
        ext: bool,
        prot: int | None = None,
        attrs: dict[str, int] | None = None,
    ) -> tuple[SepAxiAccessSeq, int, int]:
        """One 32-bit access on the SMN-inbound master (``ext``) or the CPU-LSU master.

        An SMN-inbound access with no ``prot`` carries AWPROT/ARPROT 0b000, which the
        inbound filter entries of step 13 admit. Returns the sequence and the clocks at
        its start and its end. The scoreboard grades the response of a CPU-LSU access
        only; the caller grades ``resp_ok``.
        """
        if ext and prot is None:
            prot = _PROT_DATA
        seq = SepAxiAccessSeq(
            f"srf_{'ext' if ext else 'lsu'}_{op.value}",
            op=op,
            addr=addr,
            wdata=data,
            length=4,
            size=2,
            prot=prot,
            attrs=attrs,
        )
        t0 = self.clk
        if ext:
            await self.start_ext_seq(seq)
        else:
            await self.start_seq(seq)
        return seq, t0, self.clk

    @staticmethod
    def _acc_ok(seq: SepAxiAccessSeq) -> bool:
        return bool(seq.resp_ok) and not seq.timed_out

    async def _aw_prot_mon(self, out: list[int]) -> None:
        """AWPROT of every AW handshake on the SMN-inbound port ``m_axi``, into ``out``."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd_known(dut.m_axi_awvalid) & 1 and self.rd_known(dut.m_axi_awready) & 1:
                out.append(self.rd_known(dut.m_axi_awprot) & _AXPROT_BITS)

    async def _hs_mon(
        self, port: str, fields: dict[str, tuple[str, ...]], out: list[tuple[str, dict]]
    ) -> None:
        """(channel, {field: value}) of every handshake on ``port`` (``s_axi`` or ``m_axi``).

        ``fields`` maps each watched channel to the fields sampled at its handshake.
        """
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            for ch, names in fields.items():
                valid = self.rd_known(getattr(dut, f"{port}_{ch}valid")) & 1
                if valid and self.rd_known(getattr(dut, f"{port}_{ch}ready")) & 1:
                    out.append(
                        (ch, {f: self.rd_known(getattr(dut, f"{port}_{ch}{f}")) for f in names})
                    )

    async def _port_hs_mon(self, out: list[tuple[int, str, str]]) -> None:
        """Handshakes on the CPU-LSU (``s_axi``) and SMN-inbound (``m_axi``) ports.

        Appends (clock, port, channel) for every AW, W, B, AR and R handshake, sampled
        after ``ReadOnly`` on each rising clock; clock 0 is the first sample.
        """
        dut = cocotb.top
        sigs = [
            (port, ch, getattr(dut, f"{port}_axi_{ch}valid"), getattr(dut, f"{port}_axi_{ch}ready"))
            for port in ("s", "m")
            for ch in ("aw", "w", "b", "ar", "r")
        ]
        n = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            for port, ch, v, r in sigs:
                if self.rd_known(v) & 1 and self.rd_known(r) & 1:
                    out.append((n, port, ch))
            n += 1

    @staticmethod
    def _pair_overlap(evs: list[tuple[int, str, str]], w_port: str, r_port: str) -> bool:
        """Both requests of one pair outstanding at the DUT ports on one clock.

        The write is outstanding from the later of its AW and W handshakes to its B
        handshake, the read from its AR handshake to its R handshake. Each master has
        one access of the pair in flight, so the first event of each kind is its own.
        """

        def first(port: str, ch: str) -> int | None:
            return next((c for c, p, k in evs if p == port and k == ch), None)

        aw, w, b = first(w_port, "aw"), first(w_port, "w"), first(w_port, "b")
        ar, r = first(r_port, "ar"), first(r_port, "r")
        if None in (aw, w, b, ar, r):
            return False
        return max(aw, w, ar) < min(b, r)

    async def _axprot_leg(self, rng: SepSeededRng) -> None:
        """Step 13a: two SMN-inbound writes of ``EFUSE_PROGRAM_REQ_TIMEOUT``.

        Inbound filter entries 0 and 1 admit secure reads and writes of
        ``EFUSE_PROGRAM_REQ_TIMEOUT`` and of the SHIM register. The first write
        carries AWPROT 0b101 and the enable with drawn cycles, the second AWPROT 0b000
        and the reset value. Grades ``CHK-AXPROT-WRITE`` and ``CTRL-AXPROT-PORT``.
        """
        filt = SepInboundFilter(self)
        for entry, addr in ((0, _PG_TMO_ADDR), (1, _SHIM_ADDR)):
            await filt.program_rule(
                SepInboundFilterCfg(entry=entry, allow_addr=addr),
                read_allowed=True,
                write_allowed=True,
                allow_ns=False,
            )
        x1 = _TMO_EN | (rng.getrandbits(32) & _TMO_CYC)
        x2 = _TMO_CYC_RESET & _TMO_MASK
        prots: list[int] = []
        mon = cocotb.start_soon(self._aw_prot_mon(prots))
        w1, _t0, _t1 = await self._acc(
            SepAxiOp.WRITE, _PG_TMO_ADDR, x1, ext=True, prot=_PROT_PRIV_INSTR
        )
        rb1 = await self._rd(_PG_TMO_ADDR)
        w2, _t0, _t1 = await self._acc(SepAxiOp.WRITE, _PG_TMO_ADDR, x2, ext=True, prot=_PROT_DATA)
        rb2 = await self._rd(_PG_TMO_ADDR)
        mon.cancel()
        exp_prots = [_PROT_PRIV_INSTR, _PROT_DATA]
        self._ctrl(
            "AXPROT-PORT",
            prots == exp_prots,
            awprot=",".join(f"0b{v:03b}" for v in prots) or "none",
            exp=",".join(f"0b{v:03b}" for v in exp_prots),
        )
        self._grade(
            "AXPROT-WRITE",
            self._acc_ok(w1)
            and self._acc_ok(w2)
            and rb1 & _TMO_MASK == x1
            and rb2 & _TMO_MASK == x2,
            resp=f"{w1.resp_code},{w2.resp_code}",
            rb1=f"0x{rb1:08x}",
            exp1=f"0x{x1:08x}",
            rb2=f"0x{rb2:08x}",
            exp2=f"0x{x2:08x}",
            mask=f"0x{_TMO_MASK:08x}",
        )

    async def _shim_conc_leg(self, rng: SepSeededRng, ext_reads: bool) -> None:
        """Step 13b: a read and a write of the SHIM register in flight together.

        The reader is the SMN-inbound master when ``ext_reads`` (the CPU-LSU master
        writes), else the reverse. A lone read and a lone write measure the round trip
        of each; D is the larger. Each launch offset d in [-D, D] runs twice, after a
        read of the register by the reader and after a write by the writer; the read
        of the pair starts d clocks after its write (before it when d < 0).
        After each pair the reader reads the register again and must get the written value.
        ``CTRL-SHIM-CONC-OVERLAP`` reads the AW, W, B, AR and R handshakes at the
        ``s_axi`` and ``m_axi`` ports. Grades ``CHK-SHIM-CONC``, ``CTRL-SHIM-CONC-CAL``, ``CTRL-SHIM-CONC-OVERLAP`` and
        ``CTRL-SHIM-CONC-RESTORE``.
        """
        dut = cocotb.top
        rd, wr = SepAxiOp.READ, SepAxiOp.WRITE
        r_ext, w_ext = ext_reads, not ext_reads
        cal_r, t0, t1 = await self._acc(rd, _SHIM_ADDR, ext=r_ext)
        rtt_r = t1 - t0
        cur = rng.getrandbits(32) & _SHIM_MASK
        cal_w, t0, t1 = await self._acc(wr, _SHIM_ADDR, cur, ext=w_ext)
        rtt_w = t1 - t0
        span = max(rtt_r, rtt_w)
        self._ctrl(
            "SHIM-CONC-CAL",
            self._acc_ok(cal_r)
            and cal_r.rdata & _SHIM_MASK == _SHIM_RESET
            and self._acc_ok(cal_w)
            and 0 < span <= _CONC_D_MAX,
            reader="ext" if r_ext else "lsu",
            rtt_read=rtt_r,
            rtt_write=rtt_w,
            d_max=span,
            bound=_CONC_D_MAX,
            cal_read=f"0x{cal_r.rdata & _SHIM_MASK:08x}",
            reset=f"0x{_SHIM_RESET:08x}",
        )
        span = min(max(span, 1), _CONC_D_MAX)
        stats = {"trials": 0, "bad": 0, "old": 0, "new": 0, "overlap": 0, "overlap_d0": 0}
        first_bad = None

        async def _late(op: SepAxiOp, delay: int, data: int, ext: bool):
            if delay:
                await ClockCycles(dut.clk_i, delay)
            return await self._acc(op, _SHIM_ADDR, data, ext=ext)

        w_port, r_port = ("m" if w_ext else "s"), ("m" if r_ext else "s")
        evs: list[tuple[int, str, str]] = []
        hs_mon = cocotb.start_soon(self._port_hs_mon(evs))

        for d in range(-span, span + 1):
            for prime in ("read", "write"):
                if prime == "read":
                    pr, _a, _b2 = await self._acc(rd, _SHIM_ADDR, ext=r_ext)
                    prime_ok = self._acc_ok(pr) and pr.rdata & _SHIM_MASK == cur
                else:
                    cur = rng.getrandbits(32) & _SHIM_MASK
                    pr, _a, _b2 = await self._acc(wr, _SHIM_ADDR, cur, ext=w_ext)
                    prime_ok = self._acc_ok(pr)
                new = rng.getrandbits(32) & _SHIM_MASK
                if new == cur:
                    new ^= 1
                mark = len(evs)
                w_task = cocotb.start_soon(_late(wr, max(0, -d), new, w_ext))
                r_task = cocotb.start_soon(_late(rd, max(0, d), 0, r_ext))
                w_res = await w_task
                r_res = await r_task
                (w_seq, _w0, _w1), (r_seq, _r0, _r1) = w_res, r_res
                got = r_seq.rdata & _SHIM_MASK
                ok = prime_ok and self._acc_ok(w_seq) and self._acc_ok(r_seq)
                ok = ok and got in (cur, new)
                stats["trials"] += 1
                stats["old"] += int(got == cur)
                stats["new"] += int(got == new)
                if self._pair_overlap(evs[mark:], w_port, r_port):
                    stats["overlap"] += 1
                    stats["overlap_d0"] += int(d == 0)
                land, _a, _b2 = await self._acc(rd, _SHIM_ADDR, ext=r_ext)
                after = land.rdata & _SHIM_MASK
                ok = ok and self._acc_ok(land) and after == new
                if not ok:
                    stats["bad"] += 1
                    if first_bad is None:
                        first_bad = (
                            f"d={d}:{prime}:got=0x{got:08x}:old=0x{cur:08x}:new=0x{new:08x}:"
                            f"after=0x{after:08x}"
                        )
                cur = new
        hs_mon.cancel()
        fin, _a, _b2 = await self._acc(rd, _SHIM_ADDR, ext=r_ext)
        fin_v = fin.rdata & _SHIM_MASK
        n_exp = 2 * (2 * span + 1)
        self._grade(
            "SHIM-CONC",
            stats["trials"] == n_exp and stats["bad"] == 0 and self._acc_ok(fin) and fin_v == cur,
            reader="ext" if r_ext else "lsu",
            d_range=f"{-span}..{span}",
            trials=stats["trials"],
            exp_trials=n_exp,
            bad=stats["bad"],
            first_bad=first_bad or "none",
            read_old=stats["old"],
            read_new=stats["new"],
            final=f"0x{fin_v:08x}",
            last_write=f"0x{cur:08x}",
        )
        self._ctrl(
            "SHIM-CONC-OVERLAP",
            stats["overlap_d0"] == 2,
            overlap=stats["overlap"],
            overlap_d0=stats["overlap_d0"],
            trials=stats["trials"],
        )
        await self._wr(_SHIM_ADDR, _SHIM_RESET)
        rb = await self._rd(_SHIM_ADDR)
        self._ctrl(
            "SHIM-CONC-RESTORE",
            rb & _SHIM_MASK == _SHIM_RESET,
            got=f"0x{rb:08x}",
            exp=f"0x{_SHIM_RESET:08x}",
            before=f"0x{cur:08x}",
        )

    async def _shim_excl_leg(self, rng: SepSeededRng) -> None:
        """Step 13c: two exclusive read and write pairs of the SHIM register.

        Each pair is an SMN-inbound read, then write, of ``EFUSE_BANK_INIT_TIME`` with
        ARLOCK and AWLOCK 1, followed by a CPU-LSU read. The first pair writes a drawn
        value, the second the reset value 0x20. Grades ``CHK-SHIM-EXCL``,
        ``CTRL-SHIM-EXCL-LOCK`` and ``CTRL-SHIM-EXCL-RESTORE``.
        """
        val = rng.getrandbits(32) & _SHIM_MASK
        if val == _SHIM_RESET:
            val ^= _SHIM_MASK & -_SHIM_MASK
        hs: list[tuple[str, dict]] = []
        mon = cocotb.start_soon(self._hs_mon("m_axi", {"ar": ("lock",), "aw": ("lock",)}, hs))
        prev, rb = _SHIM_RESET, _SHIM_RESET
        for pair, data in enumerate((val, _SHIM_RESET)):
            r, _t0, _t1 = await self._acc(SepAxiOp.READ, _SHIM_ADDR, ext=True, attrs=_EXCL)
            w, _t0, _t1 = await self._acc(SepAxiOp.WRITE, _SHIM_ADDR, data, ext=True, attrs=_EXCL)
            rb = await self._rd(_SHIM_ADDR)
            self._grade(
                "SHIM-EXCL",
                not r.timed_out
                and not w.timed_out
                and r.resp_code == RESP_OKAY
                and w.resp_code == RESP_OKAY
                and r.rdata & _SHIM_MASK == prev
                and rb & _SHIM_MASK == data,
                pair=pair,
                resp=f"{r.resp_code},{w.resp_code}",
                exp_resp=f"{RESP_OKAY},{RESP_OKAY}",
                rd=f"0x{r.rdata:08x}",
                exp_rd=f"0x{prev:08x}",
                rb=f"0x{rb:08x}",
                exp_rb=f"0x{data:08x}",
            )
            prev = data
        mon.cancel()
        locks = [(ch, f["lock"] & 1) for ch, f in hs]
        exp_locks = [("ar", 1), ("aw", 1)] * 2
        self._ctrl(
            "SHIM-EXCL-LOCK",
            locks == exp_locks,
            lock=",".join(f"{c}{v}" for c, v in locks) or "none",
            exp=",".join(f"{c}{v}" for c, v in exp_locks),
        )
        self._ctrl(
            "SHIM-EXCL-RESTORE",
            rb & _SHIM_MASK == _SHIM_RESET,
            got=f"0x{rb:08x}",
            exp=f"0x{_SHIM_RESET:08x}",
        )

    async def _shim_half_leg(self, rng: SepSeededRng) -> None:
        """Step 13d: one halfword read and one halfword write of the SHIM register.

        Both are CPU-LSU ``lh`` / ``sh`` shapes to ``EFUSE_BANK_INIT_TIME``. The
        reference SHIM answers them, so their responses, the read data and the
        register value after them are logged (``INFO-SHIM-HALF``). Grades
        ``CTRL-SHIM-HALF-REACH``, ``CTRL-SHIM-HALF-BUS`` and ``CTRL-SHIM-HALF-RESTORE``.
        """
        half = rng.getrandbits(8 * _HALF_BYTES)
        self.chk.info("DRAW", draw="shim_half", value=f"0x{half:04x}")
        ax = (
            "addr",
            "len",
            "size",
            "burst",
            "prot",
            "user",
            "cache",
            "region",
            "qos",
            "lock",
            "id",
        )
        fields = {"ar": ax, "aw": ax, "w": ("strb", "last", "user")}
        hs: list[tuple[str, dict]] = []
        mon = cocotb.start_soon(self._hs_mon("s_axi", fields, hs))
        common = {
            "addr": _SHIM_ADDR,
            "length": _HALF_BYTES,
            "size": _HALF_SIZE,
            "burst": _BURST_INCR,
            "prot": _LSU_PROT,
            "user": SEP_SOURCE_ID,
        }
        rd = SepAxiAccessSeq(
            "srf_lsu_half_read",
            op=SepAxiOp.READ,
            axi_id=_HALF_IDS["ar"],
            attrs=lsu_attrs(_SHIM_ADDR, _HALF_SIZE),
            allow_ungraded_read_resp=True,
            **common,
        )
        await self.start_seq(rd)
        wr = SepAxiAccessSeq(
            "srf_lsu_half_write",
            op=SepAxiOp.WRITE,
            wdata=half,
            axi_id=_HALF_IDS["aw"],
            attrs=lsu_attrs(_SHIM_ADDR, _HALF_SIZE, write=True),
            allow_unverified_write_resp=True,
            **common,
        )
        await self.start_seq(wr)
        mon.cancel()
        after = await self._rd(_SHIM_ADDR)
        self.chk.info(
            "SHIM-HALF",
            rresp=RESP_NAME.get(rd.resp_code, rd.resp_code),
            rdata=f"0x{rd.rdata & 0xFFFF:04x}",
            bresp=RESP_NAME.get(wr.resp_code, wr.resp_code),
            wdata=f"0x{half:04x}",
            after=f"0x{after:08x}",
            reset=f"0x{_SHIM_RESET:08x}",
            graded=0,
        )
        # A response other than TIMEOUT or DECERR is the answer of the SHIM; DECERR
        # is the fabric's answer to an address it does not route
        # (hw/sys/sep/doc/fabric.adoc:72-75).
        self._ctrl(
            "SHIM-HALF-REACH",
            all(not q.timed_out and q.resp_code != RESP_DECERR for q in (rd, wr)),
            rresp=RESP_NAME.get(-1 if rd.timed_out else rd.resp_code, rd.resp_code),
            bresp=RESP_NAME.get(-1 if wr.timed_out else wr.resp_code, wr.resp_code),
        )
        got = {ch: [f for c, f in hs if c == ch] for ch in fields}
        exp_ax = {k: v for k, v in common.items() if k != "length"} | {
            "len": 0,
        }
        exp = {
            ch: [{**exp_ax, **lsu_attrs(_SHIM_ADDR, _HALF_SIZE), "id": _HALF_IDS[ch]}]
            for ch in ("ar", "aw")
        }
        exp["w"] = [{"strb": _HALF_STRB, "last": 1, "user": SEP_SOURCE_ID}]

        def fmt(beats: list[dict[str, int]]) -> str:
            return "|".join(",".join(f"{k}=0x{v:x}" for k, v in b.items()) for b in beats) or "none"

        self._ctrl(
            "SHIM-HALF-BUS",
            got == exp,
            ar=fmt(got["ar"]),
            aw=fmt(got["aw"]),
            w=fmt(got["w"]),
            exp_ar=fmt(exp["ar"]),
            exp_aw=fmt(exp["aw"]),
            exp_w=fmt(exp["w"]),
        )
        await self._wr(_SHIM_ADDR, _SHIM_RESET)
        rb = await self._rd(_SHIM_ADDR)
        self._ctrl(
            "SHIM-HALF-RESTORE",
            rb & _SHIM_MASK == _SHIM_RESET,
            got=f"0x{rb:08x}",
            exp=f"0x{_SHIM_RESET:08x}",
        )

    async def _tmo_off_hold_leg(self, g: dict, poll_bound: int, hold_win: int) -> None:
        """Step 14: a held program of spare bit ``g`` with the timeout off and 0 cycles.

        Grades ``CHK-TMO-OFF-HOLD`` with controls ``CTRL-TMO-OFF-ARMED``,
        ``CTRL-TMO-OFF-PRE`` and ``CTRL-TMO-OFF-HOOK``.
        """
        dut = cocotb.top
        await self._wr(_PG_TMO_ADDR, 0)
        tmo = await self._rd(_PG_TMO_ADDR)
        self._ctrl(
            "TMO-OFF-ARMED",
            tmo & _TMO_MASK == 0,
            tmo=f"0x{tmo:08x}",
            reset=f"0x{_TMO_CYC_RESET:08x}",
            mask=f"0x{_TMO_MASK:08x}",
        )
        pre = await self._rd(PROGRAM_CTRL_ADDR)
        st = await self._rd(STATUS_ADDR)
        self._ctrl(
            "TMO-OFF-PRE",
            _b(pre, _M_PG_DONE) == 0
            and _b(pre, _M_PG_BUSY) == 0
            and _b(pre, _M_PG_STATUS) == 0
            and _b(st, _M_REQ_ERR) == 0,
            pg=f"0x{pre:08x}",
            status_reg=f"0x{st:08x}",
            req_error=_b(st, _M_REQ_ERR),
        )
        cmds = SepShimCmdMonitor(dut).start()
        m_go = cmds.mark()
        dut.efuse_shim_resp_hold_i.value = 1
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(g["addr"]))
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        busy_seen, held, reads = await self._held_window(poll_bound, hold_win)
        await ClockCycles(dut.clk_i, 1)
        n_prog = len(cmds.programs_since(m_go, address=g["addr"]))
        dut.efuse_shim_resp_hold_i.value = 0
        rel = await self._poll_pg(_M_PG_DONE, poll_bound)
        rel = await self._rd(PROGRAM_CTRL_ADDR) if rel is not None else None
        await cmds.stop()
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        word_g, bit_g = await self._direct_bit(g)
        self._ctrl(
            "TMO-OFF-HOOK",
            busy_seen is not None and n_prog >= 1,
            bit_addr=g["addr"],
            prog_cmds=n_prog,
            busy_seen=int(busy_seen is not None),
        )
        held_ok = (
            busy_seen is not None
            and held["bad"] == 0
            and held["n"] == hold_win
            and len(reads) == _HOLD_READS
            and all(_b(r, _M_PG_BUSY) and not _b(r, _M_PG_DONE) for r in reads)
        )
        self._grade(
            "TMO-OFF-HOLD",
            held_ok
            and rel is not None
            and _b(rel, _M_PG_DONE) == 1
            and _b(rel, _M_PG_STATUS) == 0
            and _b(rel, _M_PG_BUSY) == 0
            and bit_g == 1,
            bit_addr=g["addr"],
            hold_win=hold_win,
            held_samples=held["n"],
            held_bad=held["bad"],
            held_first_bad="none" if held["first_bad"] is None else held["first_bad"],
            held_reads=",".join(f"0x{r:08x}" for r in reads) or "none",
            rel="none" if rel is None else f"0x{rel:08x}",
            bit_read=bit_g,
            word_read=f"0x{word_g:08x}",
        )

    async def _tmo_long_watch(self, busy, done, bound: int, late_bound: int) -> dict:
        """Taps of one timed command, from before its go.

        Records the clock of the first ``busy`` high (``rise``), then of the first ``done``
        high after it (``done``), within ``bound`` clocks. Up to and including the done
        clock it records the status of every SHIM response strobe at the ``sep`` input
        (``resp``) and the clocks with the response status bit 1, with or without a
        strobe (``status_n``). From the done clock to ``late_bound`` clocks after it, it
        records the clock and status of the first strobe (``late``, ``late_status``) and
        the clocks with the status bit 1 (``late_status_n``).
        """
        dut = cocotb.top
        w: dict = {
            "rise": None,
            "done": None,
            "resp": [],
            "status_n": 0,
            "late": None,
            "late_status": None,
            "late_status_n": 0,
        }
        valid = status = 0

        async def _sample() -> tuple[int, int]:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            return (
                self.rd_known(dut.efuse_shim_resp_valid_o) & 1,
                self.rd_known(dut.efuse_shim_resp_status_o) & 1,
            )

        for _ in range(bound):
            valid, status = await _sample()
            if valid:
                w["resp"].append(status)
            w["status_n"] += status
            if w["rise"] is not None and self.rd_known(done) & 1:
                w["done"] = self.clk
                break
            if w["rise"] is None and self.rd_known(busy) & 1:
                w["rise"] = self.clk
        for k in range(late_bound + 1 if w["done"] is not None else 0):
            if k:
                valid, status = await _sample()
            w["late_status_n"] += status
            if valid:
                w["late"] = self.clk
                w["late_status"] = status
                break
        await RisingEdge(dut.clk_i)
        return w

    async def _tmo_long_timed(
        self,
        leg: str,
        t_cyc: int,
        go,
        ctrl_addr: int,
        taps: tuple,
        poll_bound: int,
        cmd: tuple[bool, int],
        **masks: int,
    ) -> None:
        """One timed command and its grades.

        ``go`` writes the address and the go; ``ctrl_addr`` is its control register,
        ``taps`` its interface (busy, done) outputs and ``masks`` its ``done``,
        ``status`` and ``busy`` fields, and ``cmd`` the (program, bit address) of the
        command the go issues at the SHIM command tap. The caller arms the timeout and
        clears the command after.
        """
        pre = await self._rd(ctrl_addr)
        st = await self._rd(STATUS_ADDR)
        self._ctrl(
            "TMO-LONG-PRE",
            _b(pre, masks["status"]) == 0 and st & _M_ERR_BITS == 0,
            leg=leg,
            ctrl=f"0x{pre:08x}",
            status_reg=f"0x{st:08x}",
        )
        late_bound = max(_TMO_LONG_HOLD - t_cyc, 0) + poll_bound
        mon = SepShimCmdMonitor(cocotb.top).start()
        m_go = mon.mark()
        task = cocotb.start_soon(
            self._tmo_long_watch(*taps, t_cyc + _TMO_LONG_TOL + poll_bound, late_bound)
        )
        await go()
        w = await task
        hits = mon.commands_since(m_go, program=cmd[0], address=cmd[1])
        await mon.stop()
        self._ctrl(
            "TMO-LONG-HOOK",
            len(hits) >= 1,
            leg=leg,
            addr=cmd[1],
            cmds=len(hits),
            first_clk="none" if not hits else hits[0].clk,
        )
        v = await self._rd(ctrl_addr)
        st = await self._rd(STATUS_ADDR)
        fired = w["done"] is not None
        took = w["done"] - w["rise"] if fired else None
        self._grade(
            "TMO-LONG-STATUS",
            fired
            and _b(v, masks["done"]) == 1
            and _b(v, masks["status"]) == 1
            and _b(v, masks["busy"]) == 0,
            leg=leg,
            cycles=t_cyc,
            init_time=_TMO_LONG_HOLD,
            ctrl=f"0x{v:08x}",
            done=_b(v, masks["done"]) if fired else "none",
            status=_b(v, masks["status"]),
            busy=_b(v, masks["busy"]),
        )
        self._grade(
            "TMO-LONG-WAIT",
            took is not None and t_cyc <= took <= t_cyc + _TMO_LONG_TOL,
            leg=leg,
            cycles=t_cyc,
            busy_rise_clk="none" if w["rise"] is None else w["rise"],
            done_clk="none" if w["done"] is None else w["done"],
            clks="none" if took is None else took,
            dv_tol=_TMO_LONG_TOL,
        )
        self._grade(
            "TMO-LONG-ERRBITS",
            fired and st & _M_ERR_BITS == 0,
            leg=leg,
            status_reg=f"0x{st:08x}",
            err_mask=f"0x{_M_ERR_BITS:08x}",
        )
        self._ctrl(
            "TMO-LONG-HELD",
            fired and not w["resp"] and w["status_n"] == 0,
            leg=leg,
            resp_n=len(w["resp"]),
            status_n=w["status_n"],
            resp_status=",".join(map(str, w["resp"])) or "none",
        )
        self._grade(
            "TMO-LONG-LATE",
            fired and w["late"] is None and w["late_status_n"] == 0,
            leg=leg,
            late_clks="none" if w["late"] is None else w["late"] - w["rise"],
            late_status="none" if w["late_status"] is None else w["late_status"],
            status_n=w["late_status_n"],
            late_bound=late_bound,
            init_time=_TMO_LONG_HOLD,
        )

    async def _tmo_long_read_leg(self, r: int, poll_bound: int) -> None:
        """Step 14b: a READ of word ``r`` times out at 2^16 cycles.

        A priming READ of word ``r`` loads the SHIM read wait of 2^16 + 256 cycles;
        then ``EFUSE_BANK_INIT_TIME`` returns to 0x20, so the timed READ loads 0x20 for
        the READ after it. Grades ``CHK-TMO-LONG-STATUS``, ``-WAIT``, ``-ERRBITS`` and
        ``-NEXT`` and ``-LATE`` (``leg=read``) with their controls.
        """
        dut = cocotb.top
        t_cyc = _TMO_LONG_T
        self.chk.info("TMO-LONG-PARAM", leg="read", cycles=t_cyc, init_time=_TMO_LONG_HOLD, word=r)
        await self._wr(_SHIM_ADDR, _TMO_LONG_HOLD)
        rb = await self._rd(_SHIM_ADDR)
        self._ctrl(
            "TMO-LONG-INIT-ARMED",
            rb & _SHIM_MASK == _TMO_LONG_HOLD,
            leg="read",
            got=f"0x{rb:08x}",
            exp=f"0x{_TMO_LONG_HOLD:08x}",
        )
        await self._wr(_RD_TMO_ADDR, _RD_TMO_RESET)
        rd = await self._otp_read_obs(32 * r, poll_bound)
        await self._wr(_SHIM_ADDR, _SHIM_RESET)
        self._ctrl(
            "TMO-LONG-PRIME",
            rd is not None and rd[1] == 0,
            leg="read",
            rd="none" if rd is None else f"{rd[0]}/{rd[1]}",
        )
        want = _RD_TMO_EN | t_cyc
        await self._wr(_RD_TMO_ADDR, want)
        tmo = await self._rd(_RD_TMO_ADDR)
        self._ctrl("TMO-LONG-ARMED", tmo & _RD_TMO_MASK == want, leg="read", tmo=f"0x{tmo:08x}")

        async def _go() -> None:
            await self._wr(READ_ADDR_ADDR, read_addr_word(32 * r))
            await self._wr(READ_CTRL_ADDR, read_ctrl_word())

        await self._tmo_long_timed(
            "read",
            t_cyc,
            _go,
            READ_CTRL_ADDR,
            (dut.efuse_read_busy_o, dut.efuse_read_done_o),
            poll_bound,
            (False, 32 * r),
            done=_M_RD_DONE,
            status=_M_RD_STATUS,
            busy=_M_RD_BUSY,
        )
        await self._wr(READ_CTRL_ADDR, 0)
        await self._wr(_RD_TMO_ADDR, _RD_TMO_RESET)
        low: dict = {}
        nxt = await self._otp_read_obs(32 * r, poll_bound, cleared=low)
        bank_r = bank_words(self.rd_known(dut.otp_bank_probe_o))[r]
        self._grade(
            "TMO-LONG-NEXT",
            nxt is not None and nxt[1] == 0 and nxt[2] == bank_r and low["clks"] > 0,
            leg="read",
            rd="none" if nxt is None else f"{nxt[0]}/{nxt[1]}",
            read_data="none" if nxt is None else f"0x{nxt[2]:08x}",
            exp=f"0x{bank_r:08x}",
            done_cleared=low["clks"],
            done_low_polls=low["polls"],
        )
        init_rb = await self._rd(_SHIM_ADDR) & _SHIM_MASK
        tmo_rb = await self._rd(_RD_TMO_ADDR) & _RD_TMO_MASK
        self._ctrl(
            "TMO-LONG-RESTORE",
            init_rb == _SHIM_RESET and tmo_rb == _RD_TMO_RESET & _RD_TMO_MASK,
            leg="read",
            init_time=f"0x{init_rb:08x}/0x{_SHIM_RESET:08x}",
            tmo=f"0x{tmo_rb:08x}/0x{_RD_TMO_RESET & _RD_TMO_MASK:08x}",
        )

    async def _tmo_long_prog_leg(self, a: dict, b: dict, sense_bound: int, poll_bound: int) -> None:
        """Step 17: a program of bit ``b`` times out at 2^16 cycles, then bit ``b`` again.

        Runs last, after a reset with no post-sense compare. A priming program of bit
        ``a`` loads the SHIM write wait of 2^16 + 256 cycles; then
        ``EFUSE_BANK_INIT_TIME`` returns to 0x20. Grades ``CHK-TMO-LONG-STATUS`` and
        ``CHK-TMO-LONG-LATE``, ``-WAIT`` and ``-ERRBITS`` (``leg=prog``) with their
        controls, and
        ``CHK-TMO-LONG-PROG-NEXT`` and ``CHK-TMO-LONG-BANK``: the program of ``b`` that
        follows, with the timeout disabled, ends done 1, status 0 and busy 0, and leaves
        the bank as it was before the timed program.
        """
        dut = cocotb.top
        t_cyc = _TMO_LONG_T
        await self._reset_to_frontdoor(sense_bound)
        _wa, bit_a = await self._direct_bit(a)
        _wb, bit_b = await self._direct_bit(b)
        self._ctrl(
            "TMO-LONG-BITS-SET",
            bit_a == 1 and bit_b == 1,
            a_addr=a["addr"],
            a_bit=bit_a,
            b_addr=b["addr"],
            b_bit=bit_b,
        )
        self.chk.info(
            "TMO-LONG-PARAM", leg="prog", cycles=t_cyc, init_time=_TMO_LONG_HOLD, bit=b["addr"]
        )
        await self._wr(_SHIM_ADDR, _TMO_LONG_HOLD)
        rb = await self._rd(_SHIM_ADDR)
        self._ctrl(
            "TMO-LONG-INIT-ARMED",
            rb & _SHIM_MASK == _TMO_LONG_HOLD,
            leg="prog",
            got=f"0x{rb:08x}",
            exp=f"0x{_TMO_LONG_HOLD:08x}",
        )
        await self._wr(_PG_TMO_ADDR, _TMO_RESET)
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(a["addr"]))
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        pg = await self._poll_pg(_M_PG_DONE, poll_bound)
        pg = await self._rd(PROGRAM_CTRL_ADDR) if pg is not None else None
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        await self._wr(_SHIM_ADDR, _SHIM_RESET)
        self._ctrl(
            "TMO-LONG-PRIME",
            pg is not None
            and _b(pg, _M_PG_DONE) == 1
            and _b(pg, _M_PG_STATUS) == 0
            and _b(pg, _M_PG_BUSY) == 0,
            leg="prog",
            pg="none" if pg is None else f"0x{pg:08x}",
        )
        want = _TMO_EN | t_cyc
        await self._wr(_PG_TMO_ADDR, want)
        tmo = await self._rd(_PG_TMO_ADDR)
        self._ctrl("TMO-LONG-ARMED", tmo & _TMO_MASK == want, leg="prog", tmo=f"0x{tmo:08x}")

        async def _go() -> None:
            await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(b["addr"]))
            await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))

        bank_pre = bank_words(self.rd_known(dut.otp_bank_probe_o))
        await self._tmo_long_timed(
            "prog",
            t_cyc,
            _go,
            PROGRAM_CTRL_ADDR,
            (dut.efuse_program_busy_o, dut.efuse_program_done_o),
            poll_bound,
            (True, b["addr"]),
            done=_M_PG_DONE,
            status=_M_PG_STATUS,
            busy=_M_PG_BUSY,
        )
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        await self._wr(_PG_TMO_ADDR, _TMO_RESET)
        await _go()
        nxt = await self._poll_pg(_M_PG_DONE, poll_bound)
        nxt = await self._rd(PROGRAM_CTRL_ADDR) if nxt is not None else None
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        self._grade(
            "TMO-LONG-PROG-NEXT",
            nxt is not None
            and _b(nxt, _M_PG_DONE) == 1
            and _b(nxt, _M_PG_STATUS) == 0
            and _b(nxt, _M_PG_BUSY) == 0,
            leg="prog",
            b_addr=b["addr"],
            next_pg="none" if nxt is None else f"0x{nxt:08x}",
        )
        bank_post = bank_words(self.rd_known(dut.otp_bank_probe_o))
        diff = [i for i, (x, y) in enumerate(zip(bank_pre, bank_post)) if x != y]
        self._grade(
            "TMO-LONG-BANK",
            not diff,
            leg="prog",
            b_addr=b["addr"],
            diff_words=",".join(map(str, diff)) or "none",
            first_diff="none"
            if not diff
            else f"{diff[0]}:0x{bank_pre[diff[0]]:08x}->0x{bank_post[diff[0]]:08x}",
            word0=f"0x{bank_post[0]:08x}",
            next_pg="none" if nxt is None else f"0x{nxt:08x}",
        )
        init_rb = await self._rd(_SHIM_ADDR) & _SHIM_MASK
        tmo_rb = await self._rd(_PG_TMO_ADDR) & _TMO_MASK
        self._ctrl(
            "TMO-LONG-RESTORE",
            init_rb == _SHIM_RESET and tmo_rb == _TMO_RESET & _TMO_MASK,
            leg="prog",
            init_time=f"0x{init_rb:08x}/0x{_SHIM_RESET:08x}",
            tmo=f"0x{tmo_rb:08x}/0x{_TMO_RESET & _TMO_MASK:08x}",
        )

    async def _init_time_leg(self, h: dict, init_time: int, poll_bound: int) -> None:
        """Step 15: ``EFUSE_BANK_INIT_TIME`` = ``init_time``, one program, one READ, restore.

        ``EFUSE_PROGRAM_REQ_TIMEOUT`` first returns to its RDL reset value
        (``CTRL-TMO-RESTORE``). The READ runs only after the program shows done 1 and
        busy 0. Grades ``CHK-SHIM-INIT-TIME`` with controls ``CTRL-SHIM-INIT-CMDS`` and
        ``CTRL-SHIM-INIT-RESTORE``; logs the command outcomes as ``INFO-SHIM-INIT-TIME``.
        """
        dut = cocotb.top
        await self._wr(_PG_TMO_ADDR, _TMO_RESET)
        tmo = await self._rd(_PG_TMO_ADDR)
        self._ctrl(
            "TMO-RESTORE",
            tmo & _TMO_MASK == _TMO_RESET & _TMO_MASK,
            got=f"0x{tmo:08x}",
            exp=f"0x{_TMO_RESET & _TMO_MASK:08x}",
        )
        await self._wr(_SHIM_ADDR, init_time)
        rb = await self._rd(_SHIM_ADDR)
        self._grade(
            "SHIM-INIT-TIME",
            rb & _SHIM_MASK == init_time,
            got=f"0x{rb:08x}",
            exp=f"0x{init_time:08x}",
            reset=f"0x{_SHIM_RESET:08x}",
        )
        cmds = SepShimCmdMonitor(dut).start()
        m0 = cmds.mark()
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(h["addr"]))
        go = self.clk
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        pg = await self._poll_pg(_M_PG_DONE, poll_bound)
        pg_clks = self.clk - go
        pg = await self._rd(PROGRAM_CTRL_ADDR) if pg is not None else None
        pg_idle = pg is not None and _b(pg, _M_PG_DONE) == 1 and _b(pg, _M_PG_BUSY) == 0
        rd = None
        rd_go = self.clk
        if pg_idle:
            await self._wr(PROGRAM_CTRL_ADDR, 0)
            rd_go = self.clk
            rd = await self._otp_read_obs(h["addr"], poll_bound)
        rd_clks = self.clk - rd_go
        rb2 = await self._rd(_SHIM_ADDR)
        await ClockCycles(dut.clk_i, 1)
        n_prog = len(cmds.programs_since(m0, address=h["addr"]))
        n_read = len(cmds.reads_since(m0))
        await cmds.stop()
        self._ctrl(
            "SHIM-INIT-CMDS",
            pg_idle and n_prog >= 1 and n_read >= 1 and rb2 & _SHIM_MASK == init_time,
            pg="none" if pg is None else f"0x{pg:08x}",
            prog_cmds=n_prog,
            read_cmds=n_read,
            bit_addr=h["addr"],
            init_time_after=f"0x{rb2:08x}",
        )
        bit_h = None if rd is None else (rd[2] >> h["bit"]) & 1
        self.chk.info(
            "SHIM-INIT-TIME",
            init_time=f"0x{init_time:08x}",
            bit_addr=h["addr"],
            pg="none" if pg is None else f"0x{pg:08x}",
            pg_clks=pg_clks,
            rd="none" if rd is None else f"{rd[0]}/{rd[1]}",
            rd_word="none" if rd is None else f"0x{rd[2]:08x}",
            rd_clks=rd_clks,
            bit="none" if bit_h is None else bit_h,
            graded=0,
        )
        await self._wr(_SHIM_ADDR, _SHIM_RESET)
        rb3 = await self._rd(_SHIM_ADDR)
        self._ctrl(
            "SHIM-INIT-RESTORE",
            rb3 & _SHIM_MASK == _SHIM_RESET,
            got=f"0x{rb3:08x}",
            exp=f"0x{_SHIM_RESET:08x}",
        )

    async def _ctrlword_sense(self, cw: int, case: str, sense_bound: int) -> None:
        """A sense with the status bit on the response of control word ``cw``.

        ``case`` is ``drawn`` (the plan's control word) or ``lc_state`` (the
        ``LC_STATE`` word, on every seed). Grades ``CHK-SENSE-STATUS-CTRLWORD-FEAT``,
        ``CHK-SENSE-STATUS-CTRLWORD`` (every word, 255 included) and the control
        ``CTRL-SENSE-STATUS-CTRLWORD-INJ``; the drawn case also logs
        ``INFO-SENSE-STATUS-CTRLWORD-DRAW``.
        """
        dut = cocotb.top
        staged = self.p.image.words
        if case == "drawn":
            self.chk.info(
                "SENSE-STATUS-CTRLWORD-DRAW",
                drawn_word=cw,
                drawn_255=int(cw == _N_WORDS - 1),
            )
        # The bank keeps the programs of the steps before (a spare bit can lie in word
        # 255), so the sense of word cw carries the bank word, not the staged one.
        bank_cw = bank_words(self.rd_known(dut.otp_bank_probe_o))[cw]
        dut.efuse_sense_status_word_i.value = cw
        dut.efuse_sense_status_inject_i.value = 1
        cw_rec = _SenseRec()
        cw_task = cocotb.start_soon(self._sense_mon(cw_rec))
        await rst_pulse(self, hold=_RST_HOLD)
        n = await clocks_to_sense(self, sense_bound, started=True)
        feat_seq: list[int] = []

        async def _feat_window() -> None:
            for _ in range(_FEAT_WIN - 1):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                feat_seq.append(self.rd_known(dut.lcc_feat_ctrl_probe_o))

        feat_task = cocotb.start_soon(_feat_window())
        await ClockCycles(dut.clk_i, _FEAT_WIN)
        cw_done = cw_task.done()
        if not cw_done:
            cw_task.cancel()
        await cw_rec.stop()
        # The inject reached word cw: exactly one response of the sense carries
        # status 1, at word cw, with the bank data.
        cw_err = [k for k, (st, _d) in enumerate(cw_rec.resp) if st]
        cw_resp = cw_rec.resp[cw] if len(cw_rec.resp) > cw else None
        self._ctrl(
            "SENSE-STATUS-CTRLWORD-INJ",
            cw_done
            and len(cw_rec.resp) == _N_WORDS
            and cw_err == [cw]
            and cw_resp is not None
            and cw_resp[1] == bank_cw,
            case=case,
            word=cw,
            n_resp=len(cw_rec.resp),
            err_idx=cw_err[:4],
            data="none" if cw_resp is None else f"0x{cw_resp[1]:08x}",
            bank=f"0x{bank_cw:08x}",
            staged=f"0x{staged[cw]:08x}",
        )
        await ReadOnly()
        shadow = self._probe_words()[cw]
        done_o = self.rd(dut.sep_fuse_sense_done_o, allow_unknown=True)
        feat = self.rd_known(dut.lcc_feat_ctrl_probe_o)
        feat_seq.append(feat)
        await RisingEdge(dut.clk_i)
        want = word_reset(SHADOW_BASE + 4 * cw)
        sensed = list(staged)
        sensed[cw] = want
        row = _profile_row(sensed)
        first_eq = next((k for k, v in enumerate(feat_seq) if v == row.value), None)
        settled = (
            feat_task.done()
            and len(feat_seq) == _FEAT_WIN
            and first_eq is not None
            and all(v == row.value for v in feat_seq[first_eq:])
        )
        self._grade(
            "SENSE-STATUS-CTRLWORD-FEAT",
            done_o == 1 and feat == row.value and settled,
            case=case,
            word=cw,
            feat=f"0x{feat:016x}",
            exp=f"0x{row.value:016x}",
            first_eq_clk="none" if first_eq is None else first_eq + 1,
            n_samples=len(feat_seq),
            settled=int(settled),
            state=row.state,
            row=row.row,
            sense_done=done_o,
        )
        self._grade(
            "SENSE-STATUS-CTRLWORD",
            n is not None and done_o == 1 and staged[cw] != want and shadow == want,
            case=case,
            word=cw,
            shadow=f"0x{shadow:08x}",
            want=f"0x{want:08x}",
            staged=f"0x{staged[cw]:08x}",
            sense_done=done_o,
            t_sense="none" if n is None else n,
        )
        dut.efuse_sense_status_inject_i.value = 0

    async def _clk_counter(self) -> None:
        while True:
            await RisingEdge(cocotb.top.clk_i)
            self.clk += 1

    def _set_golden(self) -> None:
        """Post-sense shadow golden of the base test: the staged image plus burned bits."""
        set_shadow_golden(self, self.p.image, burned=[b["addr"] for b in self.burned])

    async def run_scenario(self) -> None:
        dut = cocotb.top
        self.seed = seed = self.random_seed()
        self.p = p = plan(TEST, seed)
        for line in p.log_lines():
            self.logger.info("%s", line)
        self.chk = SepChkLog(self, TEST, seed)
        self.fd = SepEfuseFd(self)
        if p.setup_fail:
            raise AssertionError(f"SETUP FAIL seed={seed} reason={p.setup_fail}")
        w = int(p.leg["word"])
        staged = list(p.image.words)
        if not (10 <= w <= 254) or staged[w] == 0 or staged[w + 1] == 0:
            raise AssertionError(f"SETUP FAIL seed={seed} reason=word_filter w={w}")
        a, b, c = p.leg["spare_a"], p.leg["spare_b"], p.leg["spare_c"]
        t_cyc, m = int(p.leg["timeout_T"]), int(p.leg["hold_m"])
        self.burned: list[dict] = []
        self.graded_fail = False
        close_graded_window(self.logger)
        set_ef_hold_tag(0, self.logger)
        set_ef_hold_pass(0, self.logger)
        dut.efuse_sense_status_inject_i.value = 0
        dut.efuse_sense_status_word_i.value = 0
        dut.efuse_shim_resp_hold_i.value = 0
        dut.efuse_status_inject_read_i.value = 0
        dut.efuse_status_inject_write_i.value = 0
        dut.efuse_status_inject_readback_i.value = 0
        self.clk = 0
        cocotb.start_soon(self._clk_counter())

        # Steps 2-3: fixed image, strap 0; control sense with both injects low.
        self.write_efuse_image(p.image)
        ctl_rec = _SenseRec()
        ctl_task = cocotb.start_soon(self._sense_mon(ctl_rec))
        timer = cocotb.start_soon(clocks_to_sense(self, _FIRST_SENSE_BOUND, started=False))
        await self.bring_up_no_cpu(max_cycles=_FIRST_SENSE_BOUND)
        t_sense = await timer
        if t_sense is None:
            raise AssertionError("sense time not measured")
        await ClockCycles(dut.clk_i, 1)
        ctl_sense_done = ctl_task.done()
        if not ctl_sense_done:
            ctl_task.cancel()
        ctl_shape = ctl_rec.shape(ctl_sense_done)
        await ctl_rec.stop()
        self.suppress_host_axi_transaction_info()
        sense_bound = _SENSE_BOUND_MULT * t_sense
        poll_bound = _POLL_BOUND_MULT * t_sense
        hold_win = _HOLD_MULT * t_sense
        self.logger.info(
            "INFO-SHIM-PARAM seed=%d t_sense=%d sense_bound=%d hold_win=%d hold_reads=%d "
            "poll_bound=%d rel_settle=%d",
            seed,
            t_sense,
            sense_bound,
            hold_win,
            _HOLD_READS,
            poll_bound,
            _REL_SETTLE,
        )
        ctl_probe = self._probe_words()
        ctl_w = await self._rd(SHADOW_BASE + 4 * w)
        ctl_w1 = await self._rd(SHADOW_BASE + 4 * (w + 1))
        ctl_ok = ctl_probe == staged and ctl_w == staged[w] and ctl_w1 == staged[w + 1]
        self._ctrl(
            "SENSE-STATUS",
            ctl_ok,
            word=w,
            ctl_word=_wfmt(w, ctl_w),
            ctl_next=_wfmt(w + 1, ctl_w1),
            staged=_wfmt(w, staged[w]),
            probe_equal=sum(int(x == y) for x, y in zip(ctl_probe, staged)),
        )
        self._grade(
            "SENSE-STATUS",
            ctl_shape["ok"],
            sense="control",
            **{k: v for k, v in ctl_shape.items() if k != "ok"},
        )

        # Steps 4-5: injected sense at word w, twice. The first instance runs with the
        # graded window closed. The second always runs; the window is open for it only
        # when no check or control so far failed, so a sense-time FCOV sample is taken
        # only after the same check has passed on an identical sense.
        await self._injected_sense(w, staged, sense_bound, ctl_ok, ctl_w, "injected", False)
        await self._injected_sense(w, staged, sense_bound, ctl_ok, ctl_w, "injected_binned", True)

        # Step 6: control program of a, no hold.
        await self.pulse_rst_ni(max_sense_cycles=sense_bound)
        await self._wr(_PG_TMO_ADDR, _TMO_CYC_RESET)
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(a["addr"]))
        ctl_go = self.clk
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        pg = await self._poll_pg(_M_PG_DONE, poll_bound)
        ctl_clks = self.clk - ctl_go if pg is not None else None
        pg = await self._rd(PROGRAM_CTRL_ADDR) if pg is not None else None
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1, enable=0, go=0))
        ctl_word_a, ctl_bit = await self._direct_bit(a)
        await self._feat_row_live(staged)
        ctl_done = pg is not None and _b(pg, _M_PG_DONE) == 1
        ctl_clean = pg is not None and _b(pg, _M_PG_STATUS) == 0 and _b(pg, _M_PG_BUSY) == 0
        self._ctrl(
            "PROG-LIFE",
            ctl_done and ctl_clean and ctl_bit == 1,
            bit_addr=a["addr"],
            ctl_done=int(ctl_done),
            ctl_pg="none" if pg is None else f"0x{pg:08x}",
            ctl_bit_read=ctl_bit,
            ctl_word=f"0x{ctl_word_a:08x}",
        )
        self.burned.append(a)
        self._set_golden()

        # Steps 7-9: held program of b.
        pg_pre = await self._rd(PROGRAM_CTRL_ADDR)
        self._ctrl(
            "PROG-RESET-PRE",
            _b(pg_pre, _M_PG_DATA) == 1,
            pg=f"0x{pg_pre:08x}",
            efuse_data=_b(pg_pre, _M_PG_DATA),
            program_done=_b(pg_pre, _M_PG_DONE),
        )
        await self.pulse_rst_ni(max_sense_cycles=sense_bound)
        pg_reset = await self._rd(PROGRAM_CTRL_ADDR)
        self._grade(
            "PROG-RESET",
            pg_reset & _M_PG_FIELDS == _PG_RESET & _M_PG_FIELDS,
            pg=f"0x{pg_reset:08x}",
            exp=f"0x{_PG_RESET & _M_PG_FIELDS:08x}",
            field_mask=f"0x{_M_PG_FIELDS:08x}",
        )
        await self._wr(_PG_TMO_ADDR, _TMO_CYC_RESET)
        cmds = SepShimCmdMonitor(dut).start()
        m_go = cmds.mark()
        dut.efuse_shim_resp_hold_i.value = 1
        self._open_window()
        set_ef_hold_tag(_TAG_LIFE, self.logger)
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(b["addr"]))
        held_go = self.clk
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        busy_seen, held, reads = await self._held_window(poll_bound, hold_win)
        held_span = self.clk - held_go
        if busy_seen is not None:
            await ClockCycles(dut.clk_i, 1)
        held_cmds = len(cmds.programs_since(m_go, address=b["addr"]))
        held_busy = int(
            busy_seen is not None
            and held["bad"] == 0
            and held["n"] == hold_win
            and len(reads) == _HOLD_READS
            and all(_b(r, _M_PG_BUSY) for r in reads)
        )
        held_done = int(busy_seen is None or any(_b(r, _M_PG_DONE) for r in reads))
        dut.efuse_shim_resp_hold_i.value = 0
        rel = await self._poll_pg(_M_PG_DONE, poll_bound)
        rel = await self._rd(PROGRAM_CTRL_ADDR) if rel is not None else None
        await ReadOnly()
        p_busy = self.rd(dut.efuse_program_busy_o)
        p_done = self.rd(dut.efuse_program_done_o)
        p_err = self.rd(dut.efuse_program_error_o)
        await ClockCycles(dut.clk_i, _REL_SETTLE)
        set_ef_hold_tag(0, self.logger)
        await cmds.stop()
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        word_b, bit_b = await self._direct_bit(b)
        hook = held_cmds >= 1 and ctl_clks is not None and ctl_clks < held_span
        fields = {
            "check": "PROG-LIFE",
            "held_prog_cmds": held_cmds,
            "bit_addr": b["addr"],
            "ctl_clks": "none" if ctl_clks is None else ctl_clks,
            "held_span": held_span,
        }
        if hook:
            self.chk.ctrl("HOOK", True, **fields)
        else:
            self._grade("HOOK", False, **fields)
        rel_done = rel is not None and _b(rel, _M_PG_DONE) == 1
        rel_status = None if rel is None else _b(rel, _M_PG_STATUS)
        rel_busy = None if rel is None else _b(rel, _M_PG_BUSY)
        ok = self._grade(
            "PROG-LIFE",
            hook
            and held_busy == 1
            and held_done == 0
            and rel_done
            and rel_status == 0
            and rel_busy == 0
            and bit_b == 1
            and ctl_done
            and ctl_clean
            and ctl_bit == 1,
            bit_addr=b["addr"],
            held_busy=held_busy,
            held_done=held_done,
            held_samples=held["n"],
            held_bad=held["bad"],
            held_first_bad="none" if held["first_bad"] is None else held["first_bad"],
            held_reads=",".join(f"0x{r:08x}" for r in reads) or "none",
            rel_done=int(rel_done),
            rel_status="none" if rel_status is None else rel_status,
            rel_busy="none" if rel_busy is None else rel_busy,
            rel_probe=f"{p_busy}{p_done}{p_err}",
            bit_read=bit_b,
            word_read=f"0x{word_b:08x}",
            ctl_done=int(ctl_done),
            ctl_bit_read=ctl_bit,
        )
        await self._release(_TAG_LIFE, ok and hook)
        close_graded_window(self.logger)
        self.burned.append(b)
        self._set_golden()

        # Step 10: timeout cell. Before T graded at the program taps; after T done,
        # status and busy graded at the frontdoor.
        await self.pulse_rst_ni(max_sense_cycles=sense_bound)
        tmo_want = _TMO_EN | (t_cyc & _TMO_CYC)
        await self._wr(_PG_TMO_ADDR, tmo_want)
        tmo = await self._rd(_PG_TMO_ADDR)
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(c["addr"]))
        pg_addr = await self._rd(PROGRAM_ADDR_ADDR)
        self._ctrl(
            "PROG-TIMEOUT-ARMED",
            tmo & (_TMO_EN | _TMO_CYC) == tmo_want and pg_addr == program_addr_word(c["addr"]),
            cycles=t_cyc,
            tmo=f"0x{tmo:08x}",
            exp=f"0x{tmo_want:08x}",
            addr=f"0x{pg_addr:08x}",
            exp_addr=f"0x{program_addr_word(c['addr']):08x}",
        )
        pre = await self._rd(PROGRAM_CTRL_ADDR)
        self._ctrl(
            "PROG-TIMEOUT-PRE",
            _b(pre, _M_PG_DONE) == 0 and _b(pre, _M_PG_STATUS) == 0,
            pg=f"0x{pre:08x}",
            done=_b(pre, _M_PG_DONE),
            status=_b(pre, _M_PG_STATUS),
            busy=_b(pre, _M_PG_BUSY),
        )
        dut.efuse_shim_resp_hold_i.value = 1
        wait: dict = {"rise": None, "at": None, "busy": None, "done": None}

        async def _wait_sample() -> None:
            # The wait cannot start before busy rises, so T-1 clocks after the rise
            # the interface has waited at most T-1 cycles.
            for _ in range(poll_bound):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                if self.rd_known(dut.efuse_program_busy_o) & 1:
                    wait["rise"] = self.clk
                    break
            if wait["rise"] is None:
                return
            await ClockCycles(dut.clk_i, t_cyc - 1)
            await ReadOnly()
            wait["at"] = self.clk
            wait["busy"] = self.rd_known(dut.efuse_program_busy_o) & 1
            wait["done"] = self.rd_known(dut.efuse_program_done_o) & 1

        held: dict = {"clks": 0, "resp_n": 0, "status_n": 0, "done_clk": None}

        async def _held_sample() -> None:
            # Every clock until efuse_program_done_o rises, including the clock that
            # decides the done: shim response strobes and status bits at the sep input.
            for _ in range(m * t_cyc + poll_bound):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                if self.rd_known(dut.efuse_program_done_o) & 1:
                    held["done_clk"] = self.clk
                    return
                held["clks"] += 1
                held["resp_n"] += self.rd_known(dut.efuse_shim_resp_valid_o) & 1
                held["status_n"] += self.rd_known(dut.efuse_shim_resp_status_o) & 1

        wait_task = cocotb.start_soon(_wait_sample())
        held_task = cocotb.start_soon(_held_sample())
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        await ClockCycles(dut.clk_i, m * t_cyc)
        if not wait_task.done():
            wait_task.cancel()
        if not held_task.done():
            held_task.cancel()
        self._ctrl(
            "PROG-TIMEOUT-HELD",
            held["done_clk"] is not None
            and held["clks"] >= t_cyc
            and held["resp_n"] == 0
            and held["status_n"] == 0,
            cycles=t_cyc,
            held=f"{m}x",
            clks=held["clks"],
            done_clk="none" if held["done_clk"] is None else held["done_clk"],
            resp_n=held["resp_n"],
            status_n=held["status_n"],
        )
        v = await self._rd(PROGRAM_CTRL_ADDR)
        self._grade(
            "PROG-TIMEOUT-STATUS",
            _b(v, _M_PG_DONE) == 1 and _b(v, _M_PG_STATUS) == 1,
            cycles=t_cyc,
            held=f"{m}x",
            pg=f"0x{v:08x}",
            done=_b(v, _M_PG_DONE),
            status=_b(v, _M_PG_STATUS),
            busy=_b(v, _M_PG_BUSY),
            bit_addr=c["addr"],
        )
        self._grade(
            "PROG-TIMEOUT-BUSY",
            _b(v, _M_PG_BUSY) == 0 and _b(v, _M_PG_STATUS) == 1,
            cycles=t_cyc,
            held=f"{m}x",
            pg=f"0x{v:08x}",
            busy=_b(v, _M_PG_BUSY),
            status=_b(v, _M_PG_STATUS),
            bit_addr=c["addr"],
        )
        dut.efuse_shim_resp_hold_i.value = 0
        self._grade(
            "PROG-TIMEOUT-WAIT",
            wait["at"] is not None and wait["busy"] == 1 and wait["done"] == 0,
            cycles=t_cyc,
            held=f"{m}x",
            busy_rise_clk="none" if wait["rise"] is None else wait["rise"],
            sample_clk="none" if wait["at"] is None else wait["at"],
            busy="none" if wait["busy"] is None else wait["busy"],
            done="none" if wait["done"] is None else wait["done"],
            bit_addr=c["addr"],
        )
        await ClockCycles(dut.clk_i, 64)
        await self._wr(PROGRAM_CTRL_ADDR, 0)

        # Step 11: a new unheld program of spare bit d on the same
        # interface, with no reset after the timeout. Bit d is a zero spare bit of the
        # staged image other than a, b and c, outside SHIM_CTRL_WORDS, so the step-12
        # control compares no word that d can change. Its draw follows every plan draw.
        abc = {s["addr"] for s in (a, b, c)}
        d_cands = [
            (f, wb)
            for f in SPARE_FIELDS
            for wb in zero_bits(p.image, f)
            if bit_address(f, *wb) not in abc and field_word(f) + wb[0] not in SHIM_CTRL_WORDS
        ]
        f_d, (ww_d, bit_d) = p.draw.choice("spare_bit_d", d_cands)
        d = {"field": f_d, "word": ww_d, "bit": bit_d, "addr": bit_address(f_d, ww_d, bit_d)}
        self.logger.info(
            "INFO-DRAW seed=%d name=spare_bit_d value={field:%s,word:%d,bit:%d,addr:0x%x}",
            seed,
            f_d,
            ww_d,
            bit_d,
            d["addr"],
        )
        await self._wr(_PG_TMO_ADDR, _TMO_CYC_RESET)
        tmo_off = await self._rd(_PG_TMO_ADDR)
        self._ctrl(
            "PROG-AFTER-TIMEOUT-OFF",
            tmo_off & (_TMO_EN | _TMO_CYC) == _TMO_CYC_RESET & (_TMO_EN | _TMO_CYC),
            tmo=f"0x{tmo_off:08x}",
            exp=f"0x{_TMO_CYC_RESET & (_TMO_EN | _TMO_CYC):08x}",
        )
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(d["addr"]))
        next_go = self.clk
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        next_pg = await self._poll_pg(_M_PG_DONE, poll_bound)
        next_clks = self.clk - next_go if next_pg is not None else None
        next_pg = await self._rd(PROGRAM_CTRL_ADDR) if next_pg is not None else None
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1, enable=0, go=0))
        d_rd = await self._otp_read_obs(d["addr"], poll_bound)
        c_rd = await self._otp_read_obs(c["addr"], poll_bound)
        d_got = None if d_rd is None else (d_rd[2] >> bit_d) & 1
        c_got = None if c_rd is None else (c_rd[2] >> c["bit"]) & 1

        self._grade(
            "PROG-AFTER-TIMEOUT",
            next_pg is not None
            and _b(next_pg, _M_PG_DONE) == 1
            and _b(next_pg, _M_PG_STATUS) == 0
            and _b(next_pg, _M_PG_BUSY) == 0
            and d_rd is not None
            and d_rd[1] == 0
            and d_got == 1,
            d_addr=d["addr"],
            d_field=f_d,
            d_word=field_word(f_d) + ww_d,
            tmo_reg=f"0x{tmo_off:x}",
            next_clks="none" if next_clks is None else next_clks,
            next_pg="none" if next_pg is None else f"0x{next_pg:08x}",
            next_done="none" if next_pg is None else _b(next_pg, _M_PG_DONE),
            next_status="none" if next_pg is None else _b(next_pg, _M_PG_STATUS),
            next_busy="none" if next_pg is None else _b(next_pg, _M_PG_BUSY),
            d_rd="none" if d_rd is None else f"{d_rd[0]}/{d_rd[1]}",
            d_word_read="none" if d_rd is None else f"0x{d_rd[2]:08x}",
            d_bit="none" if d_got is None else d_got,
        )
        self.chk.info(
            "PROG-AFTER-TIMEOUT-C",
            c_addr=c["addr"],
            c_rd="none" if c_rd is None else f"{c_rd[0]}/{c_rd[1]}",
            c_word_read="none" if c_rd is None else f"0x{c_rd[2]:08x}",
            c_bit="none" if c_got is None else c_got,
        )

        # Step 11b: a bank APB error on a post-sense READ (word r) and on a PROGRAM in
        # its write phase (bit e, and bit s that already reads 1, so the read-back
        # passes and only the write error can set the status) and in its read-back
        # phase (bit f). The reset first clears the interface state of the step 10 timeout;
        # a reset before the write_set and readback legs clears the done and status of
        # the leg before.
        # The graded window is closed and the hold tag is 0 for the whole step.
        abcd = abc | {d["addr"]}
        r_cands = [
            k
            for k in range(10, _N_WORDS - 1)
            if staged[k] and k not in _HIDDEN_WORDS and k not in SHIM_CTRL_WORDS
        ]
        r = p.draw.choice("read_word_r", r_cands)
        self.chk.info("DRAW", draw="read_word_r", value=r)
        e = self._draw_spare("spare_bit_e", d_cands, abcd)
        s_cands = [
            (fl, wb)
            for fl in SPARE_FIELDS
            for wb in used_bits(fl)
            if (staged[field_word(fl) + wb[0]] >> wb[1]) & 1
            and field_word(fl) + wb[0] not in SHIM_CTRL_WORDS
        ]
        s = self._draw_spare("spare_bit_s", s_cands, abcd | {e["addr"]})
        f = self._draw_spare("spare_bit_f", d_cands, abcd | {e["addr"]})
        await self._reset_to_frontdoor(sense_bound)

        dut.efuse_sense_status_word_i.value = r
        r_addr = 32 * r
        resp: list[int] = []
        mon = cocotb.start_soon(self._resp_mon(resp))
        dut.efuse_status_inject_read_i.value = 1
        rd_pre = await self._rd(READ_CTRL_ADDR)
        self._ctrl(
            "READ-BANK-ERR-PRE",
            _b(rd_pre, _M_RD_DONE) == 0
            and _b(rd_pre, _M_RD_BUSY) == 0
            and _b(rd_pre, _M_RD_STATUS) == 0,
            rd=f"0x{rd_pre:08x}",
            done=_b(rd_pre, _M_RD_DONE),
            busy=_b(rd_pre, _M_RD_BUSY),
            status=_b(rd_pre, _M_RD_STATUS),
        )
        await self._wr(READ_ADDR_ADDR, read_addr_word(r_addr))
        rd_go = self.clk
        await self._wr(READ_CTRL_ADDR, read_ctrl_word())
        rd = None
        while self.clk - rd_go < poll_bound:
            v = await self._rd(READ_CTRL_ADDR)
            if v & _M_RD_DONE:
                rd = v
                break
            await ClockCycles(dut.clk_i, 8)
        rd_clks = self.clk - rd_go
        rd_data = await self._rd(_RD_DATA_ADDR)
        dut.efuse_status_inject_read_i.value = 0
        mon.cancel()
        await self._wr(READ_CTRL_ADDR, 0)
        self._ctrl(
            "BANK-ERR-INJ",
            resp == [1],
            leg="read",
            addr=r_addr,
            resp_n=len(resp),
            resp_status=",".join(map(str, resp)) or "none",
        )
        self._grade(
            "READ-BANK-ERR",
            rd is not None and _b(rd, _M_RD_BUSY) == 0,
            word=r,
            addr=r_addr,
            rd="none" if rd is None else f"0x{rd:08x}",
            done=int(rd is not None),
            busy="none" if rd is None else _b(rd, _M_RD_BUSY),
            clks=rd_clks,
        )
        self._grade(
            "READ-BANK-ERR-STATUS",
            rd is not None and _b(rd, _M_RD_STATUS) == 1,
            leg="after_reset",
            word=r,
            addr=r_addr,
            rd="none" if rd is None else f"0x{rd:08x}",
            done=int(rd is not None),
            status="none" if rd is None else _b(rd, _M_RD_STATUS),
        )
        self._grade(
            "READ-BANK-ERR-DATA",
            rd is not None and rd_data == 0,
            leg="after_reset",
            word=r,
            staged=f"0x{staged[r]:08x}",
            done=int(rd is not None),
            read_data=f"0x{rd_data:08x}",
            exp="0x00000000",
        )

        # The register is 0 after the reset, so the same READ runs again after a
        # good one has loaded the word.
        good = await self._otp_read_obs(r_addr, poll_bound)
        self._ctrl(
            "READ-BANK-ERR-GOOD",
            good is not None and good[1] == 0 and good[2] != 0 and good[2] & staged[r] == staged[r],
            word=r,
            staged=f"0x{staged[r]:08x}",
            done=int(good is not None),
            status="none" if good is None else good[1],
            read_data="none" if good is None else f"0x{good[2]:08x}",
        )
        resp = []
        mon = cocotb.start_soon(self._resp_mon(resp))
        dut.efuse_status_inject_read_i.value = 1
        bad = await self._otp_read_obs(r_addr, poll_bound)
        dut.efuse_status_inject_read_i.value = 0
        mon.cancel()
        self._ctrl(
            "BANK-ERR-INJ",
            resp == [1],
            leg="read_after_good",
            addr=r_addr,
            resp_n=len(resp),
            resp_status=",".join(map(str, resp)) or "none",
        )
        self._grade(
            "READ-BANK-ERR-STATUS",
            bad is not None and bad[1] == 1,
            leg="after_good_read",
            word=r,
            addr=r_addr,
            done=int(bad is not None),
            status="none" if bad is None else bad[1],
        )
        self._grade(
            "READ-BANK-ERR-DATA",
            bad is not None and bad[2] == 0,
            leg="after_good_read",
            word=r,
            staged=f"0x{staged[r]:08x}",
            done=int(bad is not None),
            read_data="none" if bad is None else f"0x{bad[2]:08x}",
            exp="0x00000000",
        )

        for leg, spare, mode in (
            ("write", e, dut.efuse_status_inject_write_i),
            ("write_set", s, dut.efuse_status_inject_write_i),
            ("readback", f, dut.efuse_status_inject_readback_i),
        ):
            if leg != "write":
                await self._reset_to_frontdoor(sense_bound)
            pre_bit = None
            if leg == "write_set":
                _word_s, pre_bit = await self._direct_bit(spare)
                if pre_bit != 1:
                    raise AssertionError(
                        f"SETUP FAIL seed={seed} reason=bit_s_clear addr={spare['addr']}"
                    )
            resp_data = await self._prog_bank_err(leg, spare, mode, poll_bound, pre_bit)
            if leg == "write_set":
                continue
            word_x, bit_x = await self._direct_bit(spare)
            self.chk.info(
                "PROG-BANK-ERR-BIT",
                leg=leg,
                bit_addr=spare["addr"],
                word=f"0x{word_x:08x}",
                bit=bit_x,
            )
            if leg == "readback":
                resp_bit = (
                    (resp_data[0] >> (spare["addr"] % 32)) & 1 if len(resp_data) == 1 else None
                )
                self._ctrl(
                    "PROG-BANK-ERR-RB-BIT",
                    bit_x == 1 and resp_bit == 1,
                    bit_addr=spare["addr"],
                    word=f"0x{word_x:08x}",
                    bit=bit_x,
                    resp_data=",".join(f"0x{d:08x}" for d in resp_data) or "none",
                    resp_bit="none" if resp_bit is None else resp_bit,
                )

        # Steps 13 to 17 run with the graded window closed and the hold tag 0. Their
        # draws follow every draw above, so the earlier draws keep their values.
        taken = abcd | {e["addr"], s["addr"], f["addr"]}
        g = self._draw_spare("spare_bit_g", d_cands, taken)
        h = self._draw_spare("spare_bit_h", d_cands, taken | {g["addr"]})
        init_low = p.draw.randrange("init_time_low", 0, 64)
        ext_reads = bool(p.draw.choice("conc_ext_reads", (0, 1)))
        self.chk.info(
            "DRAW",
            draw="init_time_low",
            value=init_low,
            written_low=(_SHIM_MASK ^ init_low) & 0x3F,
        )
        self.chk.info("DRAW", draw="conc_ext_reads", value=int(ext_reads))
        reg_rng = SepSeededRng(seed ^ _REG_SALT)
        half_rng = SepSeededRng(seed ^ _HALF_SALT)

        # Step 13: SMN-inbound writes with AWPROT 0b101 and 0b000, a concurrent read
        # and write of the SHIM register from the two masters, then exclusive read and
        # write pairs of it from the SMN-inbound master, then a halfword read and write
        # of it from the CPU-LSU master.
        await self._reset_to_frontdoor(sense_bound)
        await self._axprot_leg(reg_rng)
        await self._shim_conc_leg(reg_rng, ext_reads)
        await self._shim_excl_leg(reg_rng)
        await self._shim_half_leg(half_rng)

        # Step 14: a held program with the program timeout disabled and its cycle
        # count 0.
        await self._tmo_off_hold_leg(g, poll_bound, hold_win)

        # Step 14b: a READ that times out at 2^16 cycles, then a READ with the timeout
        # disabled.
        await self._tmo_long_read_leg(r, poll_bound)

        # Step 15: EFUSE_BANK_INIT_TIME with every bit above bit 5 set, one program and
        # one READ, then the reset value. The rst_ni of step 16 follows before any other
        # fuse command.
        await self._init_time_leg(h, _SHIM_MASK ^ init_low, poll_bound)

        # Step 16: status bit on the sense response of the drawn control word, then of
        # the LC_STATE word.
        lc_w = field_word("LC_STATE")
        if staged[lc_w] == word_reset(SHADOW_BASE + 4 * lc_w):
            raise AssertionError(f"SETUP FAIL seed={seed} reason=lc_state_word_at_reset")
        await self._ctrlword_sense(int(p.leg["ctrl_word"]), "drawn", sense_bound)
        await self._ctrlword_sense(lc_w, "lc_state", sense_bound)

        # Step 17, after the last sense: a program that times out at 2^16 cycles, and
        # the program after it.
        await self._tmo_long_prog_leg(a, b, sense_bound, poll_bound)
        self.chk.finish()
