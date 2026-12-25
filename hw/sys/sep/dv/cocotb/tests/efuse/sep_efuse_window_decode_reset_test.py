# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Interface-control and token window reset values, read-write behaviour, and window decode.

After a real fuse sense the interface-control window (``0x1093_0000``, 36 bytes) and
the token window (``0x1093_0400``) hold the described registers with their reset
values and read-write behaviour. No access past the interface-control extent and no
access in the reserved span changes ``EFUSE_INTERFACE_CTRL_STATUS``,
``EFUSE_PROGRAM_CTRL``, ``EFUSE_READ_CTRL``, ``EFUSE_PROGRAM_ADDR`` or
``EFUSE_READ_ADDR``, or aliases a software-writable shadow word. The reserved span has
two zones: the words of the eFuse wrapper page past the register extent of each of its
three sub-blocks (SLVERR), and the Reserved row ``0x1093_1000`` to ``0x1093_FFFF``
(DECERR).

Sources: ``hw/sys/sep/regs/sep.rdl:104``,
``hw/sys/sep/regs/blocks/sep_efuse_wrap/sep_efuse_wrap.rdl:20-33`` (interface control,
token and shadow windows of the eFuse wrapper page, and the SLVERR past each register
extent) and ``hw/sys/sep/regs/include/sep_memory_map.rdl:13,17`` (the
DECERR of the Reserved row after the page);
``hw/ip/efuse/regs/gen/adoc/efuse_interface_ctrl.adoc``
(reset and access columns); ``hw/ip/efuse/regs/gen/adoc/efuse_mmr.adoc`` (token arrays,
``TOKEN_MATCH_FAULT``); ``hw/sys/sep/regs/gen/adoc/blocks/sep_lifecycle_ctrl.adoc``
(``FEAT_CTRL``, access R); ``hw/sys/sep/regs/blocks/sep_efuse_map/sep_efuse_map.rdl``
(every shadow field ``sw = rw``); ``hw/sys/sep/doc/otp_fuse_controller.adoc`` (section Fuse
Fields, row ``SYS_DIS``: set-only OR-merge; section Fuse Sensing and Boot Sequencing,
the sense-completion indicator).

Image: fixed TEST_DEV image of ``env/sep_efuse_plan.py`` (one fixed filter-legal
disable-vector pair, each 256-bit field its own fixed vector, no lock bit), written
before the first reset. Draws: ``plan(test, seed)`` (timeout counts, control-register
patterns, token word orders, past-extent offsets, reserved-span addresses, control
word w); the word of the pre-sense read from a separate seeded stream. A third
stream draws the order of the seven SHIM write states that a cold reset cuts, one
spare bit that reads 0 in the image in each of eight distinct words (seven cut
targets and the recovery program), and the number of ``INIT`` samples skipped
before the ``INIT`` cut. Every seed aims one cut at each of the seven states; which
state each cut hit is logged, not graded (see Log-only).

Checkers:
  CHK-CSR-RESET   the seven interface-control registers read their reset values after
                  sense done and answer OKAY. Zero-reset rows count on a four-state
                  simulator only; on Verilator they log ``INFO-CSR-RESET LOG``.
  CHK-CSR-RW      ``EFUSE_PROGRAM_CTRL``, ``EFUSE_PROGRAM_ADDR`` and ``EFUSE_READ_ADDR``
                  read back the drawn pattern; the two address registers and
                  ``EFUSE_READ_REQ_TIMEOUT`` and ``EFUSE_PROGRAM_REQ_TIMEOUT``
                  (drawn pattern not the reset value) read back the pattern, its
                  complement under the field mask and the pattern again, and the
                  timeouts then their step 7 value (``efuse_interface_ctrl.rdl``:
                  every field ``sw = rw``); ``EFUSE_READ_CTRL`` reads back a write of
                  ``read_enable`` with no go as ``read_enable`` 1 and ``read_busy``,
                  ``read_done`` and ``read_status`` 0, then a write of 0 as 0
                  (``efuse_interface_ctrl.rdl:106-141``); a write of 0x71 to the status register
                  leaves 0x1; with ``efuse_read_addr_error`` set, a write of 0x71 plus
                  ``efuse_read_addr_error_clear`` (``sw = w``) answers OKAY and leaves
                  0x1, so a lost write fails;
                  ``EFUSE_PROGRAM_INTERFACE_READ_DATA`` and ``RMA_SIP_TOKEN_MATCH``
                  (``sw = r``) keep the value read before a write of its complement.
  CHK-TOKEN-RW    each token array reads back the eight words written in drawn order.
  CHK-FEAT-RO     ``FEAT_CTRL`` keeps its value after one 64-bit write of its
                  complement (``sep_lifecycle_ctrl.rdl``: ``FEAT_CTRL`` is ``sw = r``).
  CHK-WIN-DECODE  past-extent and reserved accesses change no graded register and not
                  the shadow word at address bits [9:0], graded where the RDL makes
                  that word software writable and a write of its complement would
                  change it (``alias_wr``: write-1-to-set bits take old OR written,
                  other writable bits the written value); a ``SYS_DIS`` word reads its
                  staged value just before the control write and the RDL write result,
                  all ones, after it; the
                  256-word sweep matches the model; a shadow write of the staged
                  ``LC_STATE`` word reads back the staged word (``otp_fuse_controller.adoc``,
                  Fuse Fields, row ``LC_STATE``: set-only, bits [2:1] only after a
                  token match).
  CHK-WIN-LOCK    after a ``LOCKS_SPARE`` write sets the read-lock of one spare field
                  and the write-lock of another, a read of the read-locked word
                  answers SLVERR with data 0xBADCAB1E and leaves the word at its staged
                  value (sensed-shadow probe), and a write of the complement
                  of the write-locked word answers SLVERR and leaves the word at its
                  staged value (``otp_fuse_controller.adoc``, Shadow Register and JTAG
                  Access Control). The read-locked field is the first spare field
                  that does not hold the step 21 word; no draw picks it.
  CHK-WIN-PRESENSE-LC-DENY  before sense done the ``LC_STATE`` shadow holds the
                  INVALID encoding 4'b1111
                  (``hw/sys/sep/doc/lifecycle_controller.adoc:92-93``), so the
                  lifecycle filter of the OTP JTAG port refuses every JTAG access
                  outside the token block with SLVERR and read data ``0xBADCAB1E``
                  (``hw/sys/sep/doc/otp_fuse_controller.adoc:158-168``;
                  ``hw/ip/efuse/doc/architecture.adoc:406-408``). Two accesses are
                  graded: the first OTP JTAG read of word i after the step 21 cold
                  reset (``part=rd``: SLVERR, read data ``0xBADCAB1E``) and the first
                  access after the first cold reset of step 22, an OTP JTAG write of
                  the complement of the staged word to word i (``part=wr``: SLVERR).
                  Each completes while ``sep_fuse_sense_done_o`` reads 0, and the
                  shadow APB response tap (``efuse_shadow_apb_pready_o``) reads 0 on
                  every rising-clock sample from the issue to the response, so the
                  access stopped at the filter. The MAP-window sense gate also
                  answers SLVERR, so the tap is what fails when
                  the filter lets the access through to the shadow file; the tap is
                  live in this leaf (``CTRL-WIN-RESET-LIVE``).
  CHK-WIN-PRESENSE-RESET  after the step 21 cold reset that cut a shadow-map read
                  with a live response, and sense done, a read of a second word j,
                  whose staged value is other than that of word i, answers OKAY with
                  the staged word of j. A response held from the cut read fails
                  ``CHK-WIN-PRESENSE-LC-DENY`` through the shadow APB response tap.
  CHK-WIN-PRESENSE-WRITE  after sense done in the epoch of the pre-sense write of
                  ``CHK-WIN-PRESENSE-LC-DENY`` (``part=wr``), a frontdoor read of word
                  i returns the staged word (``part=readback``), so a write that lands
                  after the sense has loaded the word fails; the sense overwrites a
                  write that lands before it, and no read can see that write.
  CHK-SHIM-CUT-INFLIGHT  each cold reset cuts a program in flight: from the
                  retirement of the go write to the last rising edge before the
                  ``rst_ni`` fall, the program interface output behind
                  ``program_done`` reads 0 on every rising edge and the one behind
                  ``program_busy`` reads 1 on the last
                  (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl``: ``program_busy``, the
                  program is in progress; ``program_done``, the program has completed,
                  cleared when the next ``efuse_program_go`` is accepted). A cut that
                  lands after the program ends fails.
  CHK-SHIM-CUT-RESET  after a cold reset that cut a frontdoor program of one spare bit
                  in flight, and the sense that
                  follows, ``EFUSE_INTERFACE_CTRL_STATUS``, ``EFUSE_PROGRAM_CTRL`` and
                  ``EFUSE_PROGRAM_ADDR`` read their reset values
                  (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl`` reset column; ``efuse_sense_done``
                  1 after sense done). The go wrote ``program_enable`` and
                  ``efuse_data``, and the address is non-zero, so a control or address
                  register that keeps its value fails in every cut. The second cut holds
                  ``efuse_read_addr_error`` set (``CTRL-SHIM-CUT-ERR-SET``), so a status
                  register that keeps its value fails there. Before each other cut the
                  status register reads 0x1, so its compare shows sense done and no new
                  error flag.
  CHK-WIN-RSVD-RESP  each read of a word of the Reserved row ``0x1093_1000`` to
                  ``0x1093_FFFF`` answers the response code and read data of its map
                  cell, DECERR with 0xBADCAB1E
                  (``hw/sys/sep/regs/include/sep_memory_map.rdl:4-5, 13, 17``, through
                  ``env/sep_decode_resp.py``); the RDL states the cell for the address and
                  for no single initiator.
  CHK-SHIM-CUT-OTHERS  after the seven cut programs, every shadow word other than the
                  seven target words equals the staged image: the cold reset senses
                  the fuse bank into the shadow registers (``hw/sys/sep/doc/otp_fuse_controller.adoc``,
                  first paragraph and Fuse Sensing and Boot Sequencing), and a program
                  addresses only the bit at ``EFUSE_PROGRAM_ADDR``
                  (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl``, ``EFUSE_PROGRAM_CTRL`` desc).
  CHK-SHIM-CUT-WORD  in each target word every bit other than the target bit equals the
                  staged image: no staged bit is cleared, as the bank is set-once OTP
                  (``hw/ip/efuse/doc/architecture.adoc``, Architecture and eFuse Bank
                  Model), and no other bit is set, as a program addresses only the
                  bit at ``EFUSE_PROGRAM_ADDR`` (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl``,
                  ``EFUSE_PROGRAM_CTRL`` desc).
  CHK-SHIM-RECOVER  after the seven cuts, one full program of a spare bit in an eighth
                  word ends with ``program_busy`` 0, ``program_done`` 1 and
                  ``program_status`` 0 (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl``;
                  ``doc/programmer/src/smc-programming.adoc``, program steps), and a
                  READ command of that word returns the staged word with the bit set.

Control: ``CTRL-LCC-WR-TAP``: the ``FEAT_CTRL`` write reaches the AXI-Lite port of
the lifecycle register block. The write tap (``lcc_wr_count_probe_o``,
``lcc_wr_addr_probe_o``, ``lcc_wr_data_probe_o``) counts one write-address
handshake, at the ``FEAT_CTRL`` offset of the generated RDL, with the written data.
A missing tap event fails the leaf, so CHK-FEAT-RO cannot pass on a write that
never arrived. ``CTRL-STATUS-ERR-SET``: a read at the first bit address past the
bank sets ``efuse_read_addr_error`` before the second status write, so that write
has an effect a lost write cannot show. ``CTRL-RO-WR``: the 0x71 write to the status
register, the writes to the two read-only registers and the ``LC_STATE`` write each get
an OKAY B response. SLVERR and DECERR do not show reach: the unmapped words of the same
page answer SLVERR (``hw/sys/sep/doc/otp_fuse_controller.adoc:51-53``). No text states the
code of a write to a read-only field, so OKAY is a reach condition and not a graded
value. The second status write shows that the path reaches the register.
``CTRL-WIN-ALIAS-FLOOR``: the two drawn reserved addresses in the alias
zones come out ``alias_graded=1``, so the alias half of CHK-WIN-DECODE cannot go
silent. ``CTRL-WIN-RESET-LIVE``: on the rising-edge sample before the ``rst_ni``
fall, the shadow APB response tap (``efuse_shadow_apb_pready_o``,
``efuse_shadow_apb_pslverr_o``) shows a live OKAY response, sense done reads 1, the
JTAG read of the word has not completed, and no rising edge lies between that sample
and the fall. ``rst_ni`` clears the tapped register, so the tap is not read after
the fall. ``CTRL-WIN-PRESENSE-TOKEN-PATH``: right after each graded pre-sense JTAG
access, a JTAG read of ``RMA_SIP_TOKEN_MATCH``, in the token block, answers OKAY while
``sep_fuse_sense_done_o`` reads 0, so the JTAG port is live and the refusal is the
allow-list of the filter, not a port that refuses every access before sense done.
``CTRL-WIN-LOCK-SET``: the ``LOCKS_SPARE`` write answers OKAY and reads back
with both lock bits set (``sep_efuse_map.rdl``, ``LOCKS_SPARE``, ``onwrite = woset``),
so CHK-WIN-LOCK grades a lock that is set. ``CTRL-SHIM-CUT-ADDR``: before each go,
``EFUSE_PROGRAM_ADDR`` reads back the drawn bit
address, which is not its reset value, so the reset half of CHK-SHIM-CUT-RESET grades
a write that landed. ``CTRL-SHIM-CUT-ERR-SET``: before the go of the second cut,
the read of ``CTRL-STATUS-ERR-SET`` sets ``efuse_read_addr_error`` again, and the
status register reads 0x41. ``INFO-SHIM-INIT-MARGIN`` logs, for the ``INIT`` cut, the
``INIT`` samples before and after the go retired and the ``INIT`` length the other
cuts sampled.

``CHK-CSR-DATA``: after the cold reset, before any program or read request,
``EFUSE_PROGRAM_INTERFACE_READ_DATA`` and ``EFUSE_READ_INTERFACE_READ_DATA`` each
answer OKAY and read 0, the reset value
(``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:144``, ``:149``; ``:153``, ``:158``). On a 2-state run
each line grades the response only and ``INFO-CSR-DATA LOG`` logs the data, and
the CHK-TOKEN-FAULT line grades ``fault_after`` only and ``INFO-TOKEN-FAULT LOG``
logs ``fault_before``: an unreset flop reads 0 there.
``CHK-TOKEN-FAULT``: ``TOKEN_MATCH_FAULT`` reads 0 after the reset reads and again
after the token-word writes and reads of step 10 and the read-only register writes
of step 10b: no go starts a comparison, and writing the token words alone launches
none (``hw/sys/sep/doc/token_processing.adoc:111-113``); its bits reset to 0 and set
only on a comparator disagreement (``hw/ip/efuse/regs/efuse_mmr.rdl:63``, ``:68``).
The three match registers read the same after the token-word writes as before them.
``INFO-WIN-RESP LOG`` gives the response and read data of each access past the
extent and in the reserved span, and the write response of the two read-only
registers and of the ``LC_STATE`` write; CHK-WIN-DECODE and CHK-CSR-RW grade the
effect of each access, and CHK-WIN-RSVD-RESP the reads of the Reserved row.

Log-only: the response and data of a ``TOKEN_EOP`` read (``INFO-WIN-RESP LOG``),
the value of the match registers (in the CHK-TOKEN-FAULT line), the response of the ``FEAT_CTRL`` write
(``INFO-LCC-WR-RESP LOG``), the seven interface-control reset reads repeated with a
seeded AxPROT and AxCACHE (``INFO-EFUSE-AXATTR LOG``; AxLOCK, AxUSER and AxATOP keep
the bench default), and, after the status write of step 19, a byte write, a halfword
write and an unaligned halfword read on ``EFUSE_PROGRAM_ADDR`` and on one ``SYS_DIS``
shadow word (``INFO-EFUSE-SUBWORD LOG``: response, data, the word before and after).
The outcome of the read the reset cut is logged (``INFO-WIN-CUT-READ LOG``). Before sense
done the MAP-window sense gate is behind the lifecycle filter for JTAG, and the core is
held in reset, so no initiator of this leaf reaches the sense gate before sense done
(``INFO-WIN-PRESENSE-SENSE-GATE LOG``, once per graded pre-sense access).
No source states whether the target bit of a program cut by a cold reset is set in
the fuse bank; each cut logs the bit after the next sense (``INFO-SHIM-CUT-BIT LOG``).
No eFuse document or SHIM RDL states the encoding of the SHIM write state on
``efuse_debug_bus_o`` (bits 11:8). The bench uses it to time each cut and logs, per
cut, the sample before the ``rst_ni`` fall, the clocks to the fall and the sample
with ``rst_ni`` low (``INFO-SHIM-CUT LOG``), and the number of write states sampled
as cut targets (``INFO-SHIM-CUT-COUNT LOG``).
The timeout write and readback is re-logged as ``INFO-CSR-RW LOG``; ``CHK-UNMAPPED-LIVE`` of
``sep_unmapped_access_policy_test`` grades it.
The FCOV graded window is closed for the match-register reads of step 6 and those after
step 10b, the timeout writes of step 7, the AxPROT and AxCACHE reads, the
``TOKEN_MATCH_FAULT`` reads, the status write of step 19, the ``EFUSE_PROGRAM_ADDR``
sub-word accesses and steps 21 and 22. It is open for the timeout patterns of step 8, the match-register and ``TOKEN_EOP``
reads of step 10b, the past-extent and reserved accesses and the ``SYS_DIS`` sub-word
accesses.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog
from env.sep_decode_resp import expected_unbacked, sep_map_row
from env.sep_efuse_image import NUM_FUSE_WORDS, SHADOW_BASE
from env.sep_efuse_plan import (
    CHANNELS,
    DIGEST_FIELDS,
    FIELD_NAMES,
    IFCTL_EXTENT,
    MATCH_ADDR,
    MATCH_STATUS_MASK,
    PROGRAM_ADDR_ADDR,
    PROGRAM_CTRL_ADDR,
    READ_ADDR_ADDR,
    READ_CTRL_ADDR,
    SECRET_FIELDS,
    SHADOW_RW_FIELDS,
    SLOT_OF_FIELD,
    STATUS_ADDR,
    T_WINDOW_DECODE,
    TOKEN_ARRAY_ADDR,
    TOKEN_EOP_ADDR,
    TOKEN_MATCH_FAULT_ADDR,
    TOKEN_OTHER,
    TOKEN_T1,
    TOKEN_T2,
    field_n_words,
    field_word,
    plan,
    program_addr_word,
    program_ctrl_word,
    read_addr_word,
    read_ctrl_word,
    read_lock_bit,
    shadow_addr,
    shadow_sw_writable_offsets,
    shadow_sw_written,
    token_words,
    write_lock_bit,
    zero_bits,
)
from env.sep_efuse_test_lib import (
    RST_HOLD,
    SepEfuseFd,
    clocks_to_sense,
    log_line,
    shadow_word,
)
from env.sep_fabric_common import RESP_OKAY, RESP_SLVERR
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_field_compare import field_compare
from env.sep_locked_field_irq import SPARE_COUNT, spare_field_name
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import EFUSE_ERR_SLV_RDATA
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL, SEP_LIFECYCLE_CTRL, block_size, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_efuse_direct_read_seq import sep_efuse_direct_read_seq
from seq_lib.sep_efuse_otp_program_seq import sep_efuse_otp_program_once_seq

TEST = T_WINDOW_DECODE

_IC = EFUSE_INTERFACE_CTRL
_STATUS = "EFUSE_INTERFACE_CTRL_STATUS"
_PG = "EFUSE_PROGRAM_CTRL"
_RD = "EFUSE_READ_CTRL"
_RD_TMO = "EFUSE_READ_REQ_TIMEOUT"
_PG_TMO = "EFUSE_PROGRAM_REQ_TIMEOUT"
_PA = "EFUSE_PROGRAM_ADDR"
_RA = "EFUSE_READ_ADDR"
_RESET_REGS = (_STATUS, _PG, _RD, _RD_TMO, _PG_TMO, _PA, _RA)
_GRADED = (
    (_STATUS, STATUS_ADDR),
    (_PG, PROGRAM_CTRL_ADDR),
    (_RD, READ_CTRL_ADDR),
    (_PA, PROGRAM_ADDR_ADDR),
    (_RA, READ_ADDR_ADDR),
)
_DATA_REGS = ("EFUSE_PROGRAM_INTERFACE_READ_DATA", "EFUSE_READ_INTERFACE_READ_DATA")
# Step 8 draws the two timeout patterns from a stream of its own, so the plan
# draws keep their values.
_TMO_SALT = 0x544D_4F57

# Reset values from the reset column of efuse_interface_ctrl.adoc. efuse_sense_done
# has no reset value: its description and the sense-completion indicator of
# otp_fuse_controller.adoc give 1 after sense done.
_SENSE_DONE = _IC.field_mask(_STATUS, "efuse_sense_done")
_RESET_EXP = {
    _STATUS: _SENSE_DONE | (_IC.reset_raw(_STATUS) & _IC.mask32(_STATUS) & ~_SENSE_DONE),
    _PG: _IC.reset32(_PG),
    _RD: _IC.reset32(_RD),
    _RD_TMO: _IC.reset32(_RD_TMO),
    _PG_TMO: _IC.reset32(_PG_TMO),
    _PA: _IC.reset32(_PA),
    _RA: _IC.reset32(_RA),
}
# Independent anchor: the values the contract states for the RDL reset column.
if _RESET_EXP != {
    _STATUS: 0x1,
    _PG: 0x0,
    _RD: 0x0,
    _RD_TMO: 0x0080_0000,
    _PG_TMO: 0x0080_0000,
    _PA: 0x0,
    _RA: 0x0,
}:
    raise RuntimeError(f"interface-control reset values {_RESET_EXP} differ from the contract")

_RAE = _IC.field_mask(_STATUS, "efuse_read_addr_error")
# Every read-only bit of STATUS at 1; the three clear bits at 0.
_STATUS_RO_WRITE = (
    _SENSE_DONE
    | _IC.field_mask(_STATUS, "efuse_req_error")
    | _IC.field_mask(_STATUS, "efuse_program_addr_error")
    | _RAE
)
if _STATUS_RO_WRITE != 0x0000_0071:
    raise RuntimeError(f"STATUS read-only write 0x{_STATUS_RO_WRITE:x} differs from the contract")
_STATUS_RO_CLEAR_WRITE = _STATUS_RO_WRITE | _IC.field_mask(_STATUS, "efuse_read_addr_error_clear")
# The first bit address past the bank (otp_fuse_controller.adoc fuse bits).
_OOB_READ_BIT = 32 * NUM_FUSE_WORDS
# Bound of each STATUS poll of step 19, in frontdoor reads.
_STATUS_POLL_READS = 64
# Clocks from the response of the refused read of step 18c to the shadow probe sample.
_LOCK_SETTLE = 16
_FEAT_CTRL = SEP_LIFECYCLE_CTRL.addr("FEAT_CTRL")
_FEAT_MASK = SEP_LIFECYCLE_CTRL.mask("FEAT_CTRL")
_FEAT_OFFSET = SEP_LIFECYCLE_CTRL.offset("FEAT_CTRL")
# Logged-only draws (AxPROT/AxCACHE, sub-word lanes) come from a separate stream, so
# the plan draws keep their seed mapping.
_OBS_SALT = 0x5357_4158
_SHADOW_LAST_IDX = NUM_FUSE_WORDS - 1
_SHADOW_LAST = SHADOW_BASE + 4 * _SHADOW_LAST_IDX
_PAST_EXTENT_PINNED = STATUS_ADDR + IFCTL_EXTENT
# The first word past the token block extent (sep_efuse_wrap.rdl:21-22). It is not
# a plan pin, so the reserved-span draws keep their seed mapping.
_TOK_PAST_PINNED = sym("SEP_EFUSE_WRAP_EFUSE_MMR_REG_MAP_BASE_ADDR") + block_size(
    "SEP_EFUSE_WRAP_EFUSE_MMR"
)
# First word of the Reserved row after the eFuse wrapper page (sep_memory_map.rdl:17).
_RSVD_ROW = sep_map_row(sep_map_row(_SHADOW_LAST).end + 1).base
_ARRAY_TOKEN = {"sip": TOKEN_T1, "chiplet": TOKEN_T2, "sec_dis": TOKEN_OTHER}
_ARRAY_TAG = {"sip": "sip", "chiplet": "chp", "sec_dis": "sdis"}
_RESP = {0: "OKAY", 1: "EXOKAY", 2: "SLVERR", 3: "DECERR", -1: "NONE"}
_WORD = 0xFFFF_FFFF
# The draw of the step 21 word comes from its own stream, so earlier draws keep their
# seed mapping.
_PRESENSE_SALT = 0x5749_4E52
# Bound of each JTAG read of step 21: the default bound of ``jtag_axil_op``.
_JTAG_TIMEOUT_NS = 50_000
# Token-block register of the JTAG path controls of steps 21 and 22.
_TOKEN_PATH_ADDR = MATCH_ADDR["sip"]
# Bound of the step 21 sense wait: the bound ``bring_up_no_cpu`` uses.
_SENSE_BOUND = 20_000
# Step 22 draws use their own salted stream, so they do not shift the draws of steps 1-21.
_SHIM_SALT = 0x5348_4D43
# Write-state field of efuse_debug_bus_o (bits 11:8) and its codes, in the
# declaration order of the reference SHIM write FSM. No eFuse document or SHIM RDL
# states this encoding, so the codes only time the cut and the samples are logged
# (INFO-SHIM-CUT, INFO-SHIM-CUT-COUNT); no graded value comes from them.
_DBG_WR_LSB = 8
_DBG_WR_MASK = 0xF
_SHIM_WR_IDLE = 0
_SHIM_WR_CODE = {
    "INIT": 1,
    "SETUP": 2,
    "ACCESS": 3,
    "WAIT": 4,
    "READ_BACK_SETUP": 5,
    "READ_BACK_ACCESS": 6,
    "READ_BACK_WAIT": 7,
}
# INIT samples the INIT cut may skip after the go write retires: well inside the
# 0x20-cycle reset value of EFUSE_BANK_INIT_TIME (hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl).
_SHIM_INIT_SKIP = 8
# Bound of the wait for the target write state, in clocks.
_SHIM_CUT_BOUND = 4096
_PG_BUSY = _IC.field_mask(_PG, "program_busy")
_PG_DONE = _IC.field_mask(_PG, "program_done")


@pyuvm.test()
class sep_efuse_window_decode_reset_test(sep_base_test):
    """Interface-control and token window registers after sense, and the window decode."""

    required_evidence = (
        "CHK-CSR-RESET",
        "CHK-CSR-RW",
        "CHK-CSR-DATA",
        "CHK-TOKEN-RW",
        "CHK-TOKEN-FAULT",
        "CHK-FEAT-RO",
        "CHK-WIN-DECODE",
        "CHK-WIN-RSVD-RESP",
        "CHK-WIN-LOCK",
        "CHK-WIN-PRESENSE-LC-DENY",
        "CHK-WIN-PRESENSE-RESET",
        "CHK-WIN-PRESENSE-WRITE",
        "CHK-SHIM-CUT-INFLIGHT",
        "CHK-SHIM-CUT-RESET",
        "CHK-SHIM-CUT-OTHERS",
        "CHK-SHIM-CUT-WORD",
        "CHK-SHIM-RECOVER",
    )

    async def _rd(self, addr: int, *, ungraded: bool = False) -> tuple[int, bool, int]:
        """One 32-bit frontdoor read: (rdata, OKAY, response code).

        ``ungraded`` lets a non-OKAY response through the scoreboard; the leaf logs it.
        """
        seq = await self.fd.access(SepAxiOp.READ, addr, ungraded_read=ungraded)
        return seq.rdata & _WORD, bool(seq.resp_ok), int(seq.resp_code)

    async def _wr(self, addr: int, data: int, *, ungraded: bool = False) -> tuple[bool, int]:
        """One 32-bit frontdoor write: (OKAY, response code)."""
        seq = await self.fd.access(SepAxiOp.WRITE, addr, data, unverified_write=ungraded)
        return bool(seq.resp_ok), int(seq.resp_code)

    def _ro_write_reached(self, reg: str, code: int) -> None:
        """CTRL-RO-WR: a write graded as leaving its target unchanged got OKAY.

        SLVERR and DECERR do not show reach: the unmapped words of the same page answer
        SLVERR (``otp_fuse_controller.adoc:51-53``). Any code other than OKAY, or a
        missing response, fails the leaf, so the unchanged readback cannot come from a
        write the decode dropped. No text states the code of a write to a read-only
        field, so OKAY is a reach condition and not a graded value.
        """
        self.chk.ctrl(
            "RO-WR",
            code == RESP_OKAY,
            reg=reg,
            resp=_RESP.get(code, code),
        )

    def _log(self, tag: str, **fields: object) -> None:
        log_line(self.logger, tag, self.seed, **fields)

    async def _lcc_tap(self) -> tuple[int, int, int]:
        """Lifecycle register write tap after ``ReadOnly``: (count, offset, data)."""
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        tap = (
            self.rd(dut.lcc_wr_count_probe_o),
            self.rd(dut.lcc_wr_addr_probe_o),
            self.rd(dut.lcc_wr_data_probe_o),
        )
        await FallingEdge(dut.clk_i)
        return tap

    async def _axi(
        self,
        op: SepAxiOp,
        addr: int,
        *,
        length: int = 4,
        data: int = 0,
        prot: int | None = None,
        cache: int | None = None,
    ) -> tuple[int, bool, int]:
        """One access whose response is logged, not graded: (rdata, OKAY, code)."""
        seq = SepAxiAccessSeq(
            f"obs_{op.value}_0x{addr:08x}",
            op=op,
            addr=addr,
            wdata=data,
            length=length,
            size=length.bit_length() - 1,
            allow_ungraded_read_resp=op is SepAxiOp.READ,
            allow_unverified_write_resp=op is SepAxiOp.WRITE,
            prot=prot,
            attrs=None if cache is None else {"cache": cache},
        )
        await self.start_seq(seq)
        return int(seq.rdata), bool(seq.resp_ok), int(seq.resp_code)

    async def _subword(self, reg: str, addr: int, lanes: dict[str, int], safe: int) -> None:
        """Byte write, halfword write and an unaligned halfword read on one word.

        ``lanes`` holds the drawn byte lane and halfword lane. Each write carries the
        complement of the bytes it strobes, within ``safe``. Response, data and the
        full word before and after each access are logged.
        """
        for kind, off, n in (
            ("byte_wr", lanes["byte"], 1),
            ("half_wr", lanes["half"], 2),
        ):
            before, _ok, _c = await self._rd(addr)
            lane_mask = ((1 << (8 * n)) - 1) << (8 * off)
            data = ((~before & safe & lane_mask) >> (8 * off)) & ((1 << (8 * n)) - 1)
            _r, _ok, code = await self._unmapped(
                lambda off=off, n=n, data=data: self._axi(
                    SepAxiOp.WRITE, addr + off, length=n, data=data
                )
            )
            after, _ok, _c = await self._rd(addr)
            self._log(
                "INFO-EFUSE-SUBWORD",
                reg=reg,
                op=kind,
                addr=f"0x{addr + off:08x}",
                strobe=f"0x{((1 << n) - 1) << off:x}",
                wdata=f"0x{data:0{2 * n}x}",
                resp=_RESP.get(code, code),
                word_before=f"0x{before:08x}",
                word_after=f"0x{after:08x}",
            )
        word, _ok, _c = await self._rd(addr)
        # At halfword size the read from byte 1 is two R beats: byte 1, then the halfword at byte 2.
        rdata, _ok, code = await self._unmapped(
            lambda: self._axi(SepAxiOp.READ, addr + 1, length=2), beats=2
        )
        self._log(
            "INFO-EFUSE-SUBWORD",
            reg=reg,
            op="unaligned_half_rd",
            addr=f"0x{addr + 1:08x}",
            resp=_RESP.get(code, code),
            rdata=f"0x{rdata & 0xFFFF:04x}",
            word=f"0x{word:08x}",
        )

    async def _poll_status(self, until) -> tuple[int, int]:
        """Read STATUS until ``until(field bits)`` holds: (field bits, reads); bounded."""
        got = 0
        for n in range(1, _STATUS_POLL_READS + 1):
            got, _ok, _c = await self._rd(STATUS_ADDR)
            got &= _IC.mask32(_STATUS)
            if until(got):
                return got, n
        return got, _STATUS_POLL_READS

    async def _set_read_addr_error(self, tag: str) -> tuple[bool, int]:
        """Set ``efuse_read_addr_error`` with a read past the bank: (STATUS as expected, STATUS)."""
        await self._wr(READ_ADDR_ADDR, read_addr_word(_OOB_READ_BIT))
        await self._wr(READ_CTRL_ADDR, read_ctrl_word())
        _set, polls = await self._poll_status(lambda v: v & _RAE)
        await self._wr(READ_CTRL_ADDR, 0)
        pre, _ok, _c = await self._rd(STATUS_ADDR)
        pre &= _IC.mask32(_STATUS)
        pre_exp = _RESET_EXP[_STATUS] | _RAE
        set_ok = self.chk.ctrl(
            tag,
            pre == pre_exp,
            read_bit=_OOB_READ_BIT,
            status=f"0x{pre:08x}",
            exp=f"0x{pre_exp:08x}",
            polls=polls,
        )
        return set_ok, pre

    async def _status_write_with_error(self) -> None:
        """Procedure step 19: the read-only STATUS write also clears a set error flag.

        ``efuse_read_addr_error_clear`` is ``sw = w``, so the write is an allowed access
        and answers OKAY.
        """
        set_ok, pre = await self._set_read_addr_error("STATUS-ERR-SET")
        _ok_w, wr_code = await self._wr(STATUS_ADDR, _STATUS_RO_CLEAR_WRITE, ungraded=True)
        got, polls = await self._poll_status(lambda v: not v & _RAE)
        cmp = field_compare(got, _RESET_EXP[_STATUS], _IC.mask32(_STATUS))
        self.chk.ok(
            "CSR-RW",
            set_ok and wr_code == RESP_OKAY and cmp.ok,
            reg="STATUS",
            pre=f"0x{pre:08x}",
            wr=f"0x{_STATUS_RO_CLEAR_WRITE:08x}",
            wr_resp=_RESP.get(wr_code, wr_code),
            got=f"0x{got:08x}",
            exp=f"0x{_RESET_EXP[_STATUS]:08x}",
            polls=polls,
        )

    async def _graded_regs(self) -> dict[str, int]:
        """STATUS, the two control and the two address registers, field bits only."""
        out = {}
        for name, addr in _GRADED:
            v, _ok, _c = await self._rd(addr)
            out[name] = v & _IC.mask32(name)
        return out

    async def _unmapped(self, access, beats: int = 1):
        """Run one access whose response code is logged and not graded.

        The AXI monitor fails a DECERR beat it was not told to expect. The
        response here is not graded, so the access takes one credit per response
        beat and hands back each credit no DECERR beat used (a credit left
        standing would hide a later unexpected DECERR).
        """
        mon = self.env.axi_monitor
        seen = mon.expected_decerr_seen
        mon.arm_expected_decerr(beats)
        result = await access()
        mon.release_expected_decerr(beats - (mon.expected_decerr_seen - seen))
        return result

    async def _decode_access(self, win: str, addr: int) -> None:
        """Procedure step 14 for one address: read, then write the complement."""
        off = addr & (4 * NUM_FUSE_WORDS - 1)
        word_addr = SHADOW_BASE + off
        exp_word = self.model[off // 4]
        exp_regs = {name: v & _IC.mask32(name) for name, v in self.reg_model.items()}
        wdata = ~exp_word & _WORD
        alias_wr = shadow_sw_written(off, exp_word, wdata)
        graded = off in self.sw_offsets and alias_wr != exp_word
        if graded:
            self.alias_graded_addrs.add(addr)

        regs0 = await self._graded_regs()
        word0, _ok, _c = await self._rd(word_addr)
        for op in ("rd", "wr"):
            if op == "rd":
                rdata, _ok, code = await self._unmapped(lambda: self._rd(addr, ungraded=True))
                self._log(
                    "INFO-WIN-RESP",
                    win=win,
                    addr=f"0x{addr:08x}",
                    op="rd",
                    resp=_RESP.get(code, code),
                    rdata=f"0x{rdata:08x}",
                )
                if addr >= _RSVD_ROW:
                    cell = expected_unbacked(addr, "r")
                    self.chk.ok(
                        "WIN-RSVD-RESP",
                        (code, rdata) == (cell.resp, cell.rdata),
                        addr=f"0x{addr:08x}",
                        resp=_RESP.get(code, code),
                        rdata=f"0x{rdata:08x}",
                        exp_resp=_RESP[cell.resp],
                        exp_rdata=f"0x{cell.rdata:08x}",
                    )
            else:
                _ok, code = await self._unmapped(lambda: self._wr(addr, wdata, ungraded=True))
                self._log(
                    "INFO-WIN-RESP",
                    win=win,
                    addr=f"0x{addr:08x}",
                    op="wr",
                    resp=_RESP.get(code, code),
                    rdata="na",
                )
            regs = await self._graded_regs()
            word, _ok, _c = await self._rd(word_addr)
            regs_ok = regs == exp_regs and (op == "wr" or regs0 == exp_regs)
            word_ok = word == exp_word and (op == "wr" or word0 == exp_word)
            self.chk.ok(
                "WIN-DECODE",
                regs_ok and (word_ok or not graded),
                win=win,
                addr=f"0x{addr:08x}",
                op=op,
                wdata=f"0x{wdata:08x}" if op == "wr" else "na",
                alias_graded=int(graded),
                alias_addr=f"0x{word_addr:08x}",
                alias_exp=f"0x{exp_word:08x}",
                alias_got=f"0x{word:08x}",
                alias_wr=f"0x{alias_wr:08x}",
                regs_equal=int(regs_ok),
                regs_got=",".join(f"0x{regs[n]:08x}" for n, _a in _GRADED),
                regs_exp=",".join(f"0x{exp_regs[n]:08x}" for n, _a in _GRADED),
            )

    async def _control_reads(self, tag: str) -> None:
        """Procedure step 13: the last shadow word and STATUS answer OKAY with the model."""
        for addr, exp, mask in (
            (_SHADOW_LAST, self.model[_SHADOW_LAST_IDX], _WORD),
            (STATUS_ADDR, _RESET_EXP[_STATUS], _IC.mask32(_STATUS)),
        ):
            got, ok, code = await self._rd(addr, ungraded=True)
            cmp = field_compare(got, exp, mask)
            self.chk.ok(
                "WIN-DECODE",
                ok and cmp.ok,
                win="ctl",
                when=tag,
                addr=f"0x{addr:08x}",
                op="rd",
                resp=_RESP.get(code, code),
                got=f"0x{got & mask:08x}",
                exp=f"0x{exp:08x}",
                rsvd=f"0x{cmp.rsvd:x}",
            )

    async def _ro_write_leg(self) -> None:
        """Procedure step 10b: writes to two read-only registers, a read of ``TOKEN_EOP``.

        ``EFUSE_PROGRAM_INTERFACE_READ_DATA`` (``efuse_interface_ctrl.rdl:143-150``) and
        ``RMA_SIP_TOKEN_MATCH`` (``efuse_mmr.rdl:53-60``) are ``sw = r``, so a write of
        the complement of the value read before it leaves the register unchanged. Each
        write answers OKAY (CTRL-RO-WR), so it reached a mapped register. The response
        and data of the ``TOKEN_EOP`` read (``efuse_mmr.rdl:29-50``, ``sw = w``) have no
        stated value and are logged.
        """
        pg_data = "EFUSE_PROGRAM_INTERFACE_READ_DATA"
        for reg, addr, mask, src in (
            (pg_data, _IC.addr(pg_data), _IC.mask32(pg_data), "efuse_interface_ctrl.rdl:143-150"),
            ("RMA_SIP_TOKEN_MATCH", MATCH_ADDR["sip"], MATCH_STATUS_MASK, "efuse_mmr.rdl:53-60"),
        ):
            before, ok_b, _c = await self._rd(addr, ungraded=True)
            wdata = ~before & mask
            _ok, code = await self._unmapped(
                lambda addr=addr, wdata=wdata: self._wr(addr, wdata, ungraded=True)
            )
            self._log(
                "INFO-WIN-RESP",
                win="ro",
                addr=f"0x{addr:08x}",
                op="wr",
                resp=_RESP.get(code, code),
                rdata="na",
            )
            self._ro_write_reached(reg, code)
            got, ok_a, _c = await self._rd(addr, ungraded=True)
            self.chk.ok(
                "CSR-RW",
                ok_b and ok_a and got & mask == before & mask,
                reg=reg,
                before=f"0x{before & mask:08x}",
                wr=f"0x{wdata:08x}",
                got=f"0x{got & mask:08x}",
                wr_resp=_RESP.get(code, code),
                contract=src,
            )
        rdata, _ok, code = await self._unmapped(lambda: self._rd(TOKEN_EOP_ADDR, ungraded=True))
        self._log(
            "INFO-WIN-RESP",
            win="tok_eop",
            addr=f"0x{TOKEN_EOP_ADDR:08x}",
            op="rd",
            resp=_RESP.get(code, code),
            rdata=f"0x{rdata:08x}",
        )

    async def _lc_same_write(self) -> None:
        """Procedure step 18b: a shadow write of the staged ``LC_STATE`` word.

        ``LC_STATE`` bits are set-only, and bits [2:1] change only after a token match
        (``otp_fuse_controller.adoc:282-292``). The write sets no new bit, so the word
        reads back the staged value. The write answers OKAY (CTRL-RO-WR), so it reached a
        mapped word.
        """
        addr = shadow_addr("LC_STATE")
        exp = self.model[(addr - SHADOW_BASE) // 4]
        _ok, code = await self._unmapped(lambda: self._wr(addr, exp, ungraded=True))
        self._log(
            "INFO-WIN-RESP",
            win="lc_state",
            addr=f"0x{addr:08x}",
            op="wr",
            resp=_RESP.get(code, code),
            rdata="na",
        )
        self._ro_write_reached("LC_STATE", code)
        got, ok, _c = await self._rd(addr, ungraded=True)
        self.chk.ok(
            "WIN-DECODE",
            ok and got == exp,
            win="lcwr",
            addr=f"0x{addr:08x}",
            wr=f"0x{exp:08x}",
            got=f"0x{got:08x}",
            exp=f"0x{exp:08x}",
            contract="otp_fuse_controller.adoc:282-292",
        )

    def _lock_words(self, presense_idx: int) -> tuple[str, int, str, int]:
        """Spare words of the lock leg: (read-locked field, word, write-locked field, word).

        The read-locked field is the first spare field that does not hold the step 21
        word, which a JTAG read reads before the cold reset that clears the lock; its
        word is the first one whose staged value is not the error data. The
        write-locked field is the next spare field with a word that is not all ones.
        The choice reads the image only and makes no draw.
        """
        spares = [spare_field_name(k) for k in range(SPARE_COUNT)]

        def words(f: str) -> range:
            return range(field_word(f), field_word(f) + field_n_words(f))

        r_pick = [
            (f, i)
            for f in spares
            if presense_idx not in words(f)
            for i in words(f)
            if self.model[i] != EFUSE_ERR_SLV_RDATA
        ]
        if not r_pick:
            raise AssertionError(f"SETUP FAIL seed={self.seed} reason=no_read_lock_word")
        r_field, r_word = r_pick[0]
        w_pick = [
            (f, i) for f in spares if f != r_field for i in words(f) if self.model[i] != _WORD
        ]
        if not w_pick:
            raise AssertionError(f"SETUP FAIL seed={self.seed} reason=no_write_lock_word")
        return r_field, r_word, w_pick[0][0], w_pick[0][1]

    async def _lock_leg(self, presense_idx: int) -> None:
        """Procedure step 18c: a read-locked and a write-locked spare shadow word.

        A write to ``LOCKS_SPARE`` sets the read-lock of one spare field and the
        write-lock of another (``sep_efuse_map.rdl:494-572``, the SPARE0 to SPARE7 lock
        fields, ``onwrite = woset``). A shadow read or write that a lock blocks
        completes with SLVERR and read data 0xBADCAB1E and leaves the shadow unchanged
        (``otp_fuse_controller.adoc:114-120``). The read-locked word has no frontdoor
        readback, so the sensed-shadow probe shows it ``_LOCK_SETTLE`` clocks after the
        refused read. A LOCKS shadow bit that firmware sets
        clears on the next cold reset: the write-lock by ``otp_fuse_controller.adoc:151-153``,
        the read-lock because its shadow field resets to 0 (``sep_efuse_map.rdl``,
        ``SPARE*_READ_LOCK = 0x0``) and is reloaded at sense. Here the reset is step 21.
        """
        r_field, r_word, w_field, w_word = self._lock_words(presense_idx)
        lsp_addr = shadow_addr("LOCKS_SPARE")
        lsp_idx = (lsp_addr - SHADOW_BASE) // 4
        lsp_lsb = 32 * field_n_words("LOCKS")
        lsp_wr = 1 << (read_lock_bit(SLOT_OF_FIELD[r_field]) - lsp_lsb)
        lsp_wr |= 1 << (write_lock_bit(SLOT_OF_FIELD[w_field]) - lsp_lsb)
        lsp_exp = shadow_sw_written(4 * lsp_idx, self.model[lsp_idx], lsp_wr)
        ok_w, code = await self._wr(lsp_addr, lsp_wr, ungraded=True)
        got, _ok, _c = await self._rd(lsp_addr)
        self.chk.ctrl(
            "WIN-LOCK-SET",
            ok_w and got == lsp_exp and lsp_exp & lsp_wr == lsp_wr,
            read_lock=r_field,
            write_lock=w_field,
            wr=f"0x{lsp_wr:08x}",
            got=f"0x{got:08x}",
            exp=f"0x{lsp_exp:08x}",
            resp=_RESP.get(code, code),
        )
        self.model[lsp_idx] = lsp_exp

        r_addr = SHADOW_BASE + 4 * r_word
        rdata, _ok, r_code = await self._unmapped(lambda: self._rd(r_addr, ungraded=True))
        await ClockCycles(cocotb.top.clk_i, _LOCK_SETTLE)
        r_after = shadow_word(self, r_word)
        self.chk.ok(
            "WIN-LOCK",
            r_code == RESP_SLVERR
            and rdata == EFUSE_ERR_SLV_RDATA
            and r_after == self.model[r_word],
            lock="read",
            field=r_field,
            word=r_word,
            addr=f"0x{r_addr:08x}",
            resp=_RESP.get(r_code, r_code),
            rdata=f"0x{rdata:08x}",
            exp_rdata=f"0x{EFUSE_ERR_SLV_RDATA:08x}",
            staged=f"0x{self.model[r_word]:08x}",
            probe_after=f"0x{r_after:08x}",
            contract="otp_fuse_controller.adoc:114-120",
        )

        w_addr = SHADOW_BASE + 4 * w_word
        staged = self.model[w_word]
        wdata = ~staged & _WORD
        unlocked = shadow_sw_written(4 * w_word, staged, wdata)
        _ok, w_code = await self._unmapped(lambda: self._wr(w_addr, wdata, ungraded=True))
        got, ok_r, _c = await self._rd(w_addr, ungraded=True)
        self.chk.ok(
            "WIN-LOCK",
            w_code == RESP_SLVERR and ok_r and got == staged and unlocked != staged,
            lock="write",
            field=w_field,
            word=w_word,
            addr=f"0x{w_addr:08x}",
            wdata=f"0x{wdata:08x}",
            resp=_RESP.get(w_code, w_code),
            got=f"0x{got:08x}",
            exp=f"0x{staged:08x}",
            unlocked_exp=f"0x{unlocked:08x}",
            contract="otp_fuse_controller.adoc:114-120",
        )

    async def run_scenario(self) -> None:
        dut = cocotb.top
        self.seed = seed = self.random_seed()
        p = plan(TEST, seed)
        for line in p.log_lines():
            self.logger.info("%s", line)
        self.chk = SepChkLog(self, TEST, seed)
        self.fd = SepEfuseFd(self)
        if p.setup_fail:
            raise AssertionError(f"SETUP FAIL seed={seed} reason={p.setup_fail}")
        four_state = "verilator" not in str(cocotb.SIM_NAME).lower()
        close_graded_window(self.logger)

        # Step 2-3: fixed image before the first reset; strap 0 (idle default); sense.
        self.write_efuse_image(p.image)
        self.model = list(p.image.words)
        self.rw_offsets = set(p.leg["rw_shadow_offsets"])
        self.sw_offsets = shadow_sw_writable_offsets()
        self.alias_graded_addrs: set[int] = set()
        await self.bring_up_no_cpu()
        self.suppress_host_axi_transaction_info()
        if not self.rd_known(dut.sep_fuse_sense_done_o):
            raise AssertionError("sep_fuse_sense_done_o is low after bring-up")

        # Step 4: reset reads, before any write of the leaf.
        open_graded_window(TEST, self.logger)
        for name in _RESET_REGS:
            addr = _IC.addr(name)
            got, ok, code = await self._rd(addr, ungraded=True)
            mask = _IC.mask32(name)
            cmp = field_compare(got, _RESET_EXP[name], mask)
            if _RESET_EXP[name] == 0 and not four_state:
                self._log(
                    "INFO-CSR-RESET",
                    reg=name,
                    exp=f"0x{_RESET_EXP[name]:08x}",
                    got=f"0x{got & mask:08x}",
                    resp=_RESP.get(code, code),
                    reason="zero_reset_row_two_state",
                )
                continue
            self.chk.ok(
                "CSR-RESET",
                ok and cmp.ok,
                reg=name,
                exp=f"0x{_RESET_EXP[name]:08x}",
                got=f"0x{got & mask:08x}",
                resp=_RESP.get(code, code),
                rsvd=f"0x{cmp.rsvd:x}",
            )
        close_graded_window(self.logger)

        # Step 4b: the same reset reads with a seeded AxPROT and AxCACHE, logged.
        obs_rng = SepSeededRng(seed ^ _OBS_SALT)
        for name in _RESET_REGS:
            prot = obs_rng.randrange(8)
            cache = obs_rng.randrange(16)
            got, _ok, code = await self._unmapped(
                lambda name=name, prot=prot, cache=cache: self._axi(
                    SepAxiOp.READ, _IC.addr(name), prot=prot, cache=cache
                )
            )
            self._log(
                "INFO-EFUSE-AXATTR",
                reg=name,
                prot=prot,
                cache=f"0x{cache:x}",
                resp=_RESP.get(code, code),
                got=f"0x{got & _IC.mask32(name):08x}",
                reset=f"0x{_RESET_EXP[name]:08x}",
            )
        fault_before, _ok, _c = await self._rd(TOKEN_MATCH_FAULT_ADDR)

        # Step 5: the two read-data registers at their reset value.
        open_graded_window(TEST, self.logger)
        for name in _DATA_REGS:
            got, ok, code = await self._rd(_IC.addr(name), ungraded=True)
            if four_state:
                self.chk.ok(
                    "CSR-DATA",
                    ok and got == 0,
                    reg=name,
                    resp=_RESP.get(code, code),
                    rdata=f"0x{got:08x}",
                    exp="0x00000000",
                )
            else:
                self.chk.ok("CSR-DATA", ok, reg=name, resp=_RESP.get(code, code))
                self._log(
                    "INFO-CSR-DATA",
                    reg=name,
                    rdata=f"0x{got:08x}",
                    exp="0x00000000",
                    reason="zero_reset_row_two_state",
                )
        close_graded_window(self.logger)

        # Step 6: match registers, logged: a retained digest can set the result again
        # after reset; no token go.
        match_vals = []
        for ch in CHANNELS:
            v, _ok, _c = await self._rd(MATCH_ADDR[ch])
            match_vals.append(v)

        # Step 7: timeout counts with enable 0 (logged control).
        step7 = {}
        for name, key in (
            (_RD_TMO, "read_req_timeout_cycles"),
            (_PG_TMO, "program_req_timeout_cycles"),
        ):
            wr = int(p.draws[key])
            step7[name] = wr
            await self._wr(_IC.addr(name), wr)
            got, _ok, _c = await self._rd(_IC.addr(name))
            self._log(
                "INFO-CSR-RW",
                reg=name,
                wr=f"0x{wr:08x}",
                got=f"0x{got:08x}",
                graded_by="CHK-UNMAPPED-LIVE",
                graded_in="sep_unmapped_access_policy_test",
            )

        # Step 8: control and address register patterns (go and enable bits 0).
        open_graded_window(TEST, self.logger)
        pats = {
            _PG: int(p.draws["program_ctrl_pattern"]),
            _PA: int(p.draws["program_addr_pattern"]),
            _RA: int(p.draws["read_addr_pattern"]),
        }
        self.reg_model = {_STATUS: _RESET_EXP[_STATUS], _RD: _RESET_EXP[_RD], **pats}
        # The address and timeout registers take the pattern, its complement
        # under the field mask and the pattern again, so every field bit is
        # written both ways; each timeout then gets its step 7 value back.
        tmo_rng = SepSeededRng(self.random_seed() ^ _TMO_SALT)
        for name in (_RD_TMO, _PG_TMO):
            mask = _IC.mask32(name)
            pats[name] = _RESET_EXP[name]
            while pats[name] in (_RESET_EXP[name], step7[name]):
                pats[name] = tmo_rng.getrandbits(32) & mask
        for name, addr in (
            (_PG, PROGRAM_CTRL_ADDR),
            (_PA, PROGRAM_ADDR_ADDR),
            (_RA, READ_ADDR_ADDR),
            (_RD_TMO, _IC.addr(_RD_TMO)),
            (_PG_TMO, _IC.addr(_PG_TMO)),
        ):
            pat = pats[name]
            mask = _IC.mask32(name)
            vals = (pat,) if name == _PG else (pat, ~pat & mask, pat)
            if name in (_RD_TMO, _PG_TMO):
                vals += (step7[name],)
            for val in vals:
                ok_w, code = await self._wr(addr, val, ungraded=True)
                got, _ok, _c = await self._rd(addr)
                cmp = field_compare(got, val, mask)
                self.chk.ok(
                    "CSR-RW",
                    ok_w and cmp.ok and pat != _RESET_EXP[name],
                    reg=name,
                    wr=f"0x{val:08x}",
                    got=f"0x{got & mask:08x}",
                    resp=_RESP.get(code, code),
                    rsvd=f"0x{cmp.rsvd:x}",
                )
        # EFUSE_READ_CTRL: read_enable with no go, then 0. With no go no read
        # starts, so the status fields keep their reset value 0.
        for val in (read_ctrl_word(go=0), 0):
            ok_w, code = await self._wr(READ_CTRL_ADDR, val, ungraded=True)
            got, _ok, _c = await self._rd(READ_CTRL_ADDR)
            cmp = field_compare(got, val, _IC.mask32(_RD))
            self.chk.ok(
                "CSR-RW",
                ok_w and cmp.ok,
                reg=_RD,
                wr=f"0x{val:08x}",
                got=f"0x{got & _IC.mask32(_RD):08x}",
                exp=f"0x{val:08x}",
                resp=_RESP.get(code, code),
                rsvd=f"0x{cmp.rsvd:x}",
                contract="efuse_interface_ctrl.rdl:106-141",
            )

        # Step 9: write of 1 to read-only status bits; OKAY is the reach condition.
        _ok_w, wr_code = await self._wr(STATUS_ADDR, _STATUS_RO_WRITE, ungraded=True)
        self._ro_write_reached("STATUS", wr_code)
        got, _ok, _c = await self._rd(STATUS_ADDR)
        cmp = field_compare(got, _RESET_EXP[_STATUS], _IC.mask32(_STATUS))
        self.chk.ok(
            "CSR-RW",
            cmp.ok,
            reg="STATUS",
            wr=f"0x{_STATUS_RO_WRITE:08x}",
            wr_resp=_RESP.get(wr_code, wr_code),
            got=f"0x{got & _IC.mask32(_STATUS):08x}",
            exp=f"0x{_RESET_EXP[_STATUS]:08x}",
            rsvd=f"0x{cmp.rsvd:x}",
        )

        # Step 10: 24 token words in the drawn order; no go; then read back. All
        # three arrays are written before the first readback, so an array that
        # aliases another returns the other array's vector.
        resp_ok_of = {}
        for ch in CHANNELS:
            words = token_words(_ARRAY_TOKEN[ch])
            resp_ok = True
            for k in p.draws[f"word_order.{ch}"]:
                ok_w, _code = await self._wr(TOKEN_ARRAY_ADDR[ch][k], words[k], ungraded=True)
                resp_ok = resp_ok and ok_w
            resp_ok_of[ch] = resp_ok
        for ch in CHANNELS:
            words = token_words(_ARRAY_TOKEN[ch])
            order = list(p.draws[f"word_order.{ch}"])
            resp_ok = resp_ok_of[ch]
            got_words = []
            for k in range(8):
                v, _ok, _c = await self._rd(TOKEN_ARRAY_ADDR[ch][k])
                got_words.append(v)
            equal = sum(int(g == w) for g, w in zip(got_words, words))
            self.chk.ok(
                "TOKEN-RW",
                resp_ok and equal == 8,
                arr=_ARRAY_TAG[ch],
                words=8,
                equal=int(equal == 8),
                n_equal=equal,
                order=order,
                resp_ok=int(resp_ok),
            )
        await self._ro_write_leg()
        close_graded_window(self.logger)
        fault_after, _ok, _c = await self._rd(TOKEN_MATCH_FAULT_ADDR)
        match_after = [(await self._rd(MATCH_ADDR[ch]))[0] for ch in CHANNELS]
        before = {"fault_before": f"0x{fault_before:x}"} if four_state else {}
        if not four_state:
            self._log(
                "INFO-TOKEN-FAULT",
                fault_before=f"0x{fault_before:x}",
                exp="0x0",
                reason="zero_reset_row_two_state",
            )
        self.chk.ok(
            "TOKEN-FAULT",
            (fault_before == 0 or not four_state)
            and fault_after == 0
            and match_after == match_vals,
            **before,
            fault_after=f"0x{fault_after:x}",
            exp="0x0",
            match_before=",".join(f"0x{v:x}" for v in match_vals),
            match_after=",".join(f"0x{v:x}" for v in match_after),
        )

        # Steps 11-12: FEAT_CTRL is read only. The write is one 64-bit access (the
        # register's access width); the write tap shows that it reached the
        # lifecycle register block.
        open_graded_window(TEST, self.logger)
        lo, _ok, _c = await self._rd(_FEAT_CTRL)
        hi, _ok, _c = await self._rd(_FEAT_CTRL + 4)
        before = (hi << 32 | lo) & _FEAT_MASK
        wr64 = ~before & _FEAT_MASK
        n0, _a0, _d0 = await self._lcc_tap()
        seq = await self.fd.access(
            SepAxiOp.WRITE, _FEAT_CTRL, wr64, length=8, unverified_write=True
        )
        n1, tap_addr, tap_data = await self._lcc_tap()
        self._log("INFO-LCC-WR-RESP", reg="FEAT_CTRL", resp=_RESP.get(seq.resp_code, seq.resp_code))
        off_mask = (1 << len(dut.lcc_wr_addr_probe_o)) - 1
        count_delta = (n1 - n0) % (1 << len(dut.lcc_wr_count_probe_o))
        self.chk.ctrl(
            "LCC-WR-TAP",
            count_delta == 1 and tap_addr == (_FEAT_OFFSET & off_mask) and tap_data == wr64,
            count_delta=count_delta,
            offset=f"0x{tap_addr:02x}",
            exp_offset=f"0x{_FEAT_OFFSET & off_mask:02x}",
            data=f"0x{tap_data:016x}",
            wr=f"0x{wr64:016x}",
        )
        lo, _ok, _c = await self._rd(_FEAT_CTRL)
        hi, _ok, _c = await self._rd(_FEAT_CTRL + 4)
        after = (hi << 32 | lo) & _FEAT_MASK
        self.chk.ok(
            "FEAT-RO",
            before == after,
            before=f"0x{before:016x}",
            wr=f"0x{wr64:016x}",
            after=f"0x{after:016x}",
        )

        # Step 13: control reads before the first unmapped access.
        await self._control_reads("before")

        # Step 14: past-extent leg (pinned first word past the extent, then the seven
        # drawn offsets).
        for addr in (_PAST_EXTENT_PINNED, *p.leg["past_extent_addrs"]):
            await self._decode_access("ctrl", addr)

        # Step 15: reserved leg (three plan pins, the first word past the token
        # block extent, then the six drawn addresses).
        for addr in (*p.leg["rsvd_pinned"], _TOK_PAST_PINNED, *p.leg["rsvd_addrs"]):
            await self._decode_access("rsvd", addr)
        # The two drawn alias-zone addresses alias a writable shadow word, so each
        # grades it; an ungraded one would leave the alias half of CHK-WIN-DECODE silent.
        floor = p.leg["rsvd_alias_addrs"]
        self.chk.ctrl(
            "WIN-ALIAS-FLOOR",
            all(a in self.alias_graded_addrs for a in floor),
            alias_zone=",".join(f"0x{a:08x}" for a in floor),
            graded=len(self.alias_graded_addrs),
        )

        # Step 16: control reads after the last unmapped access.
        await self._control_reads("after")

        # Step 17: legal set-only write of the complement of SYS_DIS word w. The write
        # result is all ones for any old value, so the read before it is the only sample
        # that shows a stray set bit in this word.
        ctl_addr = int(p.leg["ctl_word_addr"])
        w = int(p.draws["sys_dis_ctl_word"])
        if ctl_addr != shadow_addr("SYS_DIS", w):
            raise AssertionError("plan control-word address disagrees with the SYS_DIS map")
        staged = self.model[(ctl_addr - SHADOW_BASE) // 4]
        wr = ~staged & _WORD
        exp = shadow_sw_written(ctl_addr - SHADOW_BASE, staged, wr)
        pre, _ok, _c = await self._rd(ctl_addr)
        ok_w, code = await self._wr(ctl_addr, wr, ungraded=True)
        got, _ok, _c = await self._rd(ctl_addr)
        self.chk.ok(
            "WIN-DECODE",
            pre == staged and ok_w and got == exp and exp != staged,
            win="ctlwr",
            word=w,
            addr=f"0x{ctl_addr:08x}",
            staged=f"0x{staged:08x}",
            pre=f"0x{pre:08x}",
            wr=f"0x{wr:08x}",
            exp=f"0x{exp:08x}",
            got=f"0x{got:08x}",
            resp=_RESP.get(code, code),
        )
        self.model[(ctl_addr - SHADOW_BASE) // 4] = exp

        # Step 18: the 256 shadow words equal the model.
        mism = []
        for i in range(NUM_FUSE_WORDS):
            v, _ok, _c = await self._rd(SHADOW_BASE + 4 * i)
            if v != self.model[i]:
                mism.append(f"{i}:0x{v:08x}/0x{self.model[i]:08x}")
        self.chk.ok(
            "WIN-DECODE",
            not mism,
            win="sweep",
            words=NUM_FUSE_WORDS,
            mismatches=len(mism),
            first=",".join(mism[:4]) or "none",
        )
        await self._lc_same_write()
        await self._lock_leg(self._presense_draw(p, seed)[0])
        close_graded_window(self.logger)

        # Step 19: a STATUS write whose effect shows. Outside a graded window,
        # because the out-of-range read changes the status fields of EFUSE_READ_CTRL.
        await self._status_write_with_error()

        # Step 20: sub-word writes and an unaligned read, logged. EFUSE_PROGRAM_ADDR
        # holds no go or enable bit; the SYS_DIS word is the one step 17 left alone.
        # Only the SYS_DIS accesses are in the graded window: a sub-word write to
        # EFUSE_PROGRAM_ADDR is logged only, so it must not fill x_ctrl_reg_op.
        await self._subword(
            _PA,
            PROGRAM_ADDR_ADDR,
            {"byte": obs_rng.randrange(4), "half": 2 * obs_rng.randrange(2)},
            _IC.mask32(_PA),
        )
        open_graded_window(TEST, self.logger)
        await self._subword(
            f"SYS_DIS[{1 - w}]",
            shadow_addr("SYS_DIS", 1 - w),
            {"byte": obs_rng.randrange(4), "half": 2 * obs_rng.randrange(2)},
            _WORD,
        )
        close_graded_window(self.logger)

        # Step 21: cold reset on a live shadow-map response, then a pre-sense read.
        await self._reset_on_live_response(p, seed)

        # Step 22: cold resets that cut a program in each SHIM write state.
        await self._shim_cut_legs(p, seed)
        self.chk.finish()

    def _presense_draw(self, p, seed: int) -> tuple[int, int, int, int]:
        """Draw the shadow words of step 21: (word i, word j, candidates of i, of j).

        Candidates hold a staged value that is not 0, not all ones and not the error
        data, in a field that is not a secret, a digest, ``LC_STATE`` or an
        alias-target register, and are not the last word (step 13 control read).
        Word j, read after sense done, is a candidate whose staged value differs from
        that of word i.
        """
        skip = {*SECRET_FIELDS, *DIGEST_FIELDS, *SHADOW_RW_FIELDS, "LC_STATE"}
        cands = [
            idx
            for f in FIELD_NAMES
            if f not in skip
            for idx in range(field_word(f), field_word(f) + field_n_words(f))
            if idx != _SHADOW_LAST_IDX
            and 4 * idx not in self.rw_offsets
            and p.image.words[idx] not in (0, _WORD, EFUSE_ERR_SLV_RDATA)
        ]
        rng = SepSeededRng(seed ^ _PRESENSE_SALT)
        idx = rng.choice(cands)
        post = [k for k in cands if p.image.words[k] != p.image.words[idx]]
        jdx = rng.choice(post)
        return idx, jdx, len(cands), len(post)

    def _presense_word(self, p, seed: int) -> tuple[int, int, int, int]:
        """The shadow words of step 21, logged: (word i, staged i, word j, staged j)."""
        idx, jdx, n_i, n_j = self._presense_draw(p, seed)
        self._log("INFO-DRAW", name="presense_reset.word", value=idx, candidates=n_i)
        self._log("INFO-DRAW", name="presense_reset.post_word", value=jdx, candidates=n_j)
        return idx, int(p.image.words[idx]), jdx, int(p.image.words[jdx])

    async def _reset_on_live_response(self, p, seed: int) -> None:
        """Procedure step 21: ``rst_ni`` falls while a shadow-map read has a live response.

        A JTAG read of word i runs until the shadow response tap shows ``pready``=1 on a
        rising-edge sample. ``rst_ni`` falls before the next rising edge, so the read is
        cut while its response is live. ``rst_ni`` clears the tapped response register,
        so the tap is sampled before the fall only. After the release, the first JTAG
        read of word i is refused by the lifecycle filter before sense done
        (``CHK-WIN-PRESENSE-LC-DENY part=rd``), and a JTAG token-block read follows
        (``CTRL-WIN-PRESENSE-TOKEN-PATH``). After sense done a JTAG read of word j
        answers OKAY with the staged word of j (``CHK-WIN-PRESENSE-RESET``).

        The cut read uses the JTAG master with ``allow_timeout``: the master drops an
        operation in flight at ``rst_ni``, and an operation that never completes ends at
        the same bound as every other JTAG read of the step. Its outcome is logged only.
        """
        dut = cocotb.top
        idx, staged, jdx, staged_j = self._presense_word(p, seed)
        self._presense_wr = (idx, staged)
        addr = SHADOW_BASE + 4 * idx
        cut = cocotb.start_soon(
            self.jtag_axil_master().read_result(
                addr,
                check_response=False,
                timeout_ns=_JTAG_TIMEOUT_NS,
                allow_timeout=True,
            )
        )
        t0 = get_sim_time("ns")
        live = None
        while get_sim_time("ns") - t0 < _JTAG_TIMEOUT_NS:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.efuse_shadow_apb_pready_o):
                live = {
                    "tap_pready": 1,
                    "tap_pslverr": self.rd(dut.efuse_shadow_apb_pslverr_o),
                    "sense_done": self.rd(dut.sep_fuse_sense_done_o),
                    "rst_ni": self.rd(dut.rst_ni),
                    "live_done": int(cut.done()),
                }
                break
        if live is None:
            self.chk.ctrl("WIN-RESET-LIVE", False, word=idx, addr=f"0x{addr:08x}", tap_pready=0)
            await cut
            return
        edges = [0]
        stop = [False]

        async def _count_edges() -> None:
            while not stop[0]:
                await RisingEdge(dut.clk_i)
                if not stop[0]:
                    edges[0] += 1

        cocotb.start_soon(_count_edges())
        await FallingEdge(dut.clk_i)
        dut.rst_ni.value = 0
        stop[0] = True
        self.chk.ctrl(
            "WIN-RESET-LIVE",
            live["tap_pslverr"] == 0
            and live["sense_done"] == 1
            and live["rst_ni"] == 1
            and live["live_done"] == 0
            and edges[0] == 0,
            word=idx,
            addr=f"0x{addr:08x}",
            **live,
            edges_to_fall=edges[0],
        )
        await ClockCycles(dut.clk_i, RST_HOLD)
        dut.rst_ni.value = 1

        await self._presense_lc_deny("rd", idx, addr)
        cut_res = await cut
        self._log(
            "INFO-WIN-CUT-READ",
            word=idx,
            resp=_RESP.get(cut_res.resp, cut_res.resp),
            timed_out=int(cut_res.timed_out),
            rdata=f"0x{cut_res.data & _WORD:08x}",
        )
        sense = await clocks_to_sense(self, _SENSE_BOUND, started=True)
        if sense is None:
            raise AssertionError(f"sense did not complete within {_SENSE_BOUND} clocks")
        addr_j = SHADOW_BASE + 4 * jdx
        post_resp, post_data = await self.jtag_axil_op(
            write=False, addr=addr_j, timeout_ns=_JTAG_TIMEOUT_NS
        )
        self.chk.ok(
            "WIN-PRESENSE-RESET",
            post_resp == RESP_OKAY and post_data & _WORD == staged_j,
            word=idx,
            post_word=jdx,
            post_resp=_RESP.get(post_resp, post_resp),
            post_data=f"0x{post_data & _WORD:08x}",
            staged=f"0x{staged_j:08x}",
        )

    def _shim_cut_draws(self, p, seed: int) -> tuple[list[str], list[int], int, int]:
        """Draw step 22: (state order, seven cut bits, recovery bit, INIT samples to skip).

        Each bit is a spare-field bit that reads 0 in the image, in its own word, so a
        cut cannot reach the word of another cut or of the recovery program.
        """
        rng = SepSeededRng(seed ^ _SHIM_SALT)
        order = list(_SHIM_WR_CODE)
        rng.shuffle(order)
        zeros: dict[int, list[int]] = {}
        for k in range(SPARE_COUNT):
            name = spare_field_name(k)
            for w, b in zero_bits(p.image, name):
                zeros.setdefault(field_word(name) + w, []).append(b)
        words = sorted(zeros)
        if len(words) < len(order) + 1:
            raise AssertionError(
                f"SETUP FAIL seed={seed} reason=spare_words_with_zero={len(words)}"
            )
        picked: list[int] = []
        for _ in range(len(order) + 1):
            picked.append(rng.choice([w for w in words if w not in picked]))
        bits = [32 * w + rng.choice(zeros[w]) for w in picked]
        skip = rng.randrange(_SHIM_INIT_SKIP)
        self._log("INFO-DRAW", name="shim_cut.order", value=",".join(order))
        self._log("INFO-DRAW", name="shim_cut.bits", value=",".join(str(b) for b in bits[:-1]))
        self._log("INFO-DRAW", name="shim_cut.recover_bit", value=bits[-1])
        self._log("INFO-DRAW", name="shim_cut.init_skip", value=skip)
        return order, bits[:-1], bits[-1], skip

    def _wr_state(self) -> int:
        return (self.rd(cocotb.top.efuse_debug_bus_o) >> _DBG_WR_LSB) & _DBG_WR_MASK

    async def _presense_lc_deny(self, part: str, idx: int, addr: int) -> None:
        """One graded pre-sense JTAG access of shadow word ``idx``.

        ``part`` is ``rd`` (a read) or ``wr`` (a write of the complement of the staged
        word). CHK-WIN-PRESENSE-LC-DENY grades the access: SLVERR, read data
        ``0xBADCAB1E`` for the read, ``sep_fuse_sense_done_o`` 0 at the response, and
        no shadow APB response tap sample with ``pready`` 1 from the issue to the
        response. Then CTRL-WIN-PRESENSE-TOKEN-PATH reads a token-block register over
        JTAG, and INFO-WIN-PRESENSE-SENSE-GATE logs that the sense gate was not reached.
        """
        dut = cocotb.top
        reach = {"n": 0, "pslverr": None}
        stop = [False]

        async def _reach_mon() -> None:
            while not stop[0]:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                if not stop[0] and self.rd(dut.efuse_shadow_apb_pready_o):
                    reach["n"] += 1
                    if reach["pslverr"] is None:
                        reach["pslverr"] = self.rd(dut.efuse_shadow_apb_pslverr_o)

        cocotb.start_soon(_reach_mon())
        wdata = ~self._presense_wr[1] & _WORD if part == "wr" else 0
        resp, data = await self.jtag_axil_op(
            write=part == "wr", addr=addr, wdata=wdata, timeout_ns=_JTAG_TIMEOUT_NS
        )
        stop[0] = True
        data &= _WORD
        sense_at_resp = self.rd(dut.sep_fuse_sense_done_o)
        data_ok = part == "wr" or data == EFUSE_ERR_SLV_RDATA
        self.chk.ok(
            "WIN-PRESENSE-LC-DENY",
            resp == RESP_SLVERR and data_ok and sense_at_resp == 0 and reach["n"] == 0,
            part=part,
            word=idx,
            addr=f"0x{addr:08x}",
            wdata=f"0x{wdata:08x}" if part == "wr" else "na",
            resp=_RESP.get(resp, resp),
            rdata=f"0x{data:08x}" if part == "rd" else "na",
            exp_rdata=f"0x{EFUSE_ERR_SLV_RDATA:08x}" if part == "rd" else "na",
            sense_done_at_resp=sense_at_resp,
            tap_pready_samples=reach["n"],
            tap_pslverr="none" if reach["pslverr"] is None else reach["pslverr"],
        )
        t_resp, t_data = await self.jtag_axil_op(
            write=False, addr=_TOKEN_PATH_ADDR, timeout_ns=_JTAG_TIMEOUT_NS
        )
        t_sense = self.rd(dut.sep_fuse_sense_done_o)
        self.chk.ctrl(
            "WIN-PRESENSE-TOKEN-PATH",
            t_resp == RESP_OKAY and t_sense == 0,
            part=part,
            reg="RMA_SIP_TOKEN_MATCH",
            addr=f"0x{_TOKEN_PATH_ADDR:08x}",
            resp=_RESP.get(t_resp, t_resp),
            data=f"0x{t_data & _WORD:08x}",
            sense_done_at_resp=t_sense,
        )
        self.chk.info(
            "WIN-PRESENSE-SENSE-GATE",
            part=part,
            word=idx,
            note="before sense done the MAP-window sense gate is behind the lifecycle "
            "filter for JTAG and no initiator of this leaf reaches it",
            graded=0,
        )

    async def _presense_write(self) -> None:
        """The first access after a cold reset: a JTAG write of the step 21 word before sense done.

        ``rst_ni`` clears the shadow response register, so no shadow-file response is
        left from before the reset. The write carries the complement of the staged
        word. CHK-WIN-PRESENSE-LC-DENY grades its refusal here (``part=wr``), and
        CHK-WIN-PRESENSE-WRITE the word after sense done (``_presense_readback``).
        """
        idx, _staged = self._presense_wr
        await self._presense_lc_deny("wr", idx, SHADOW_BASE + 4 * idx)

    async def _presense_readback(self, cut_bit: int) -> None:
        """CHK-WIN-PRESENSE-WRITE, readback: after sense done in the epoch of the
        pre-sense write, a frontdoor read of word i returns the staged word.

        A write that lands after the sense has loaded word i leaves its complement
        there and fails. A write that lands before the sense loads word i is
        overwritten by the sense, so no read can see it. When the first cut targets
        a bit of word i, that bit is left out: no source states what a cut program
        leaves in the bank.
        """
        idx, staged = self._presense_wr
        keep = _WORD
        if cut_bit // 32 == idx:
            keep &= ~(1 << (cut_bit % 32)) & _WORD
        addr = SHADOW_BASE + 4 * idx
        got, ok, code = await self._rd(addr)
        self.chk.ok(
            "WIN-PRESENSE-WRITE",
            ok and got & keep == staged & keep,
            word=idx,
            addr=f"0x{addr:08x}",
            got=f"0x{got & keep:08x}",
            exp=f"0x{staged & keep:08x}",
            keep=f"0x{keep:08x}",
            resp=_RESP.get(code, code),
            part="readback",
        )

    async def _wait_cpu_reset_release(self) -> None:
        """Wait for ``sep_cpu_reset_n_o`` to read 1 before the next frontdoor access.

        The frontdoor enters through the CPU LSU port, which ``sep_cpu_reset_n``
        resets. That reset follows ``sep_reset_n``, which the Reset Controller
        releases only after fuse-sense done (``hw/sys/sep/doc/reset_controller.adoc``,
        reset logic), so an access issued at sense done would cross the release.
        """
        dut = cocotb.top
        for _ in range(_SENSE_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.sep_cpu_reset_n_o, allow_unknown=True):
                break
        else:
            raise AssertionError(
                f"SETUP FAIL: sep_cpu_reset_n_o did not read 1 within {_SENSE_BOUND} clocks "
                "after sense done"
            )
        await FallingEdge(dut.clk_i)

    async def _shim_cut(
        self,
        state: str,
        bit: int,
        init_skip: int,
        presense_write: bool = False,
        read_error: bool = False,
    ) -> tuple[bool, int, int]:
        """One cut: a frontdoor program of ``bit``; ``rst_ni`` falls in write state ``state``.

        The go write runs as a task while a sampler reads the SHIM write state on each
        rising edge. Once the go has retired and the sample shows ``state`` (for
        ``INIT``, after ``init_skip`` more ``INIT`` samples), ``rst_ni`` falls at the
        next falling edge. With ``presense_write``, the first access after the release
        is the pre-sense write of ``_presense_write``. With ``read_error``,
        ``efuse_read_addr_error`` is set before the go. After the hold and the sense, the
        three interface registers are graded.
        Returns (target state sampled, INIT samples before the go retired, INIT
        samples after it).
        """
        dut = cocotb.top
        code = _SHIM_WR_CODE[state]
        pa = program_addr_word(bit)
        await self.fd.wr(PROGRAM_ADDR_ADDR, pa)
        pa_got = await self.fd.rd(PROGRAM_ADDR_ADDR)
        self.chk.ctrl(
            "SHIM-CUT-ADDR",
            pa_got == pa and pa != _RESET_EXP[_PA],
            state=state,
            got=f"0x{pa_got:08x}",
            exp=f"0x{pa:08x}",
            reset=f"0x{_RESET_EXP[_PA]:08x}",
        )
        if read_error:
            await self._set_read_addr_error("SHIM-CUT-ERR-SET")
        go = cocotb.start_soon(self.fd.wr(PROGRAM_CTRL_ADDR, program_ctrl_word()))
        live = None
        skipped = 0
        init_pre = init_post = 0
        pg = {"samples": 0, "done_seen": 0, "busy": None}

        def _sample_pg() -> None:
            if go.done():
                pg["samples"] += 1
                pg["done_seen"] |= self.rd(dut.efuse_program_done_o)
                pg["busy"] = self.rd(dut.efuse_program_busy_o)

        for _ in range(_SHIM_CUT_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            _sample_pg()
            st = self._wr_state()
            if st == _SHIM_WR_CODE["INIT"]:
                if go.done():
                    init_post += 1
                else:
                    init_pre += 1
            if not go.done() or st != code:
                continue
            if state == "INIT" and skipped < init_skip:
                skipped += 1
                continue
            live = {"state_sample": self._wr_state(), "rst_ni": self.rd(dut.rst_ni)}
            break
        if live is None:
            for _ in range(_SHIM_CUT_BOUND):
                if go.done():
                    break
                await RisingEdge(dut.clk_i)
            if not go.done():
                self.chk.ok(
                    "SHIM-CUT-INFLIGHT",
                    False,
                    state=state,
                    bit=bit,
                    reason="go_not_retired",
                    bound=_SHIM_CUT_BOUND,
                )
                raise AssertionError(
                    f"SHIM-CUT-INFLIGHT state={state}: go write not retired"
                    f" within {_SHIM_CUT_BOUND} clocks"
                )
            go.result()
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            _sample_pg()
        else:
            go.result()
        edges = [0]
        stop = [False]

        async def _count_edges() -> None:
            while not stop[0]:
                await RisingEdge(dut.clk_i)
                if not stop[0]:
                    edges[0] += 1

        cocotb.start_soon(_count_edges())
        await FallingEdge(dut.clk_i)
        dut.rst_ni.value = 0
        stop[0] = True
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        post = self._wr_state()
        self.chk.ok(
            "SHIM-CUT-INFLIGHT",
            pg["samples"] >= 1 and not pg["done_seen"] and pg["busy"] == 1,
            state=state,
            bit=bit,
            samples_after_go=pg["samples"],
            done_seen=pg["done_seen"],
            busy_at_fall="none" if pg["busy"] is None else pg["busy"],
        )
        self.chk.info(
            "SHIM-CUT",
            state=state,
            bit=bit,
            state_sample="none" if live is None else live["state_sample"],
            bench_code=code,
            rst_ni_at_sample="none" if live is None else live["rst_ni"],
            init_skipped=skipped,
            edges_to_fall=edges[0],
            state_in_reset=post,
            bench_idle=_SHIM_WR_IDLE,
            graded=0,
        )
        await ClockCycles(dut.clk_i, RST_HOLD)
        dut.rst_ni.value = 1
        if presense_write:
            await self._presense_write()
        sense = await clocks_to_sense(self, _SENSE_BOUND, started=True)
        if sense is None:
            raise AssertionError(f"sense did not complete within {_SENSE_BOUND} clocks")
        await self._wait_cpu_reset_release()
        if presense_write:
            await self._presense_readback(bit)

        exp = {name: _RESET_EXP[name] for name in (_STATUS, _PG, _PA)}
        got = {}
        for name in exp:
            v, _ok, _c = await self._rd(_IC.addr(name))
            got[name] = v & _IC.mask32(name)
        self.chk.ok(
            "SHIM-CUT-RESET",
            got == exp,
            state=state,
            read_error_before_cut=int(read_error),
            got=",".join(f"0x{got[n]:08x}" for n in exp),
            exp=",".join(f"0x{exp[n]:08x}" for n in exp),
            regs="STATUS,PROGRAM_CTRL,PROGRAM_ADDR",
        )
        return live is not None, init_pre, init_post

    async def _shim_cut_legs(self, p, seed: int) -> None:
        """Procedure step 22: seven cut programs, the shadow sweep, then one full program.

        The bank keeps whatever a cut left, so the sweep after the last sense grades
        the words no cut addressed against the image, and in each target word the
        bits other than the target bit. The target bit itself is logged.
        """
        order, bits, rec_bit, init_skip = self._shim_cut_draws(p, seed)
        sampled = set()
        init_len = {}
        for n, (state, bit) in enumerate(zip(order, bits)):
            seen, pre, post = await self._shim_cut(
                state, bit, init_skip, presense_write=n == 0, read_error=n == 1
            )
            if seen:
                sampled.add(state)
            init_len[state] = (pre, post)
        cut = init_len.get("INIT", (0, 0))
        full = [a + b for s, (a, b) in init_len.items() if s != "INIT"]
        self.chk.info(
            "SHIM-INIT-MARGIN",
            init_pre_go=cut[0],
            init_post_go=cut[1],
            init_skip=init_skip,
            init_len_min=min(full) if full else "none",
            init_left=min(full) - sum(cut) if full else "none",
        )
        self.chk.info(
            "SHIM-CUT-COUNT",
            sampled=len(sampled),
            states=len(_SHIM_WR_CODE),
            missing=",".join(s for s in _SHIM_WR_CODE if s not in sampled) or "none",
            graded=0,
        )

        img = p.image.words
        targets = {b // 32: (s, b) for s, b in zip(order, bits)}
        mism = []
        for i in range(NUM_FUSE_WORDS):
            v, _ok, _c = await self._rd(SHADOW_BASE + 4 * i)
            if i in targets:
                state, b = targets[i]
                m = 1 << (b % 32)
                exp = img[i] & ~m
                self.chk.ok(
                    "SHIM-CUT-WORD",
                    v & ~m == exp,
                    state=state,
                    word=i,
                    bit=b % 32,
                    got=f"0x{v & ~m:08x}",
                    exp=f"0x{exp:08x}",
                )
                self.chk.info(
                    "SHIM-CUT-BIT",
                    state=state,
                    word=i,
                    bit=b % 32,
                    staged=(img[i] >> (b % 32)) & 1,
                    after_sense=(v >> (b % 32)) & 1,
                    graded=0,
                )
            elif v != img[i]:
                mism.append(f"{i}:0x{v:08x}/0x{img[i]:08x}")
        self.chk.ok(
            "SHIM-CUT-OTHERS",
            not mism,
            words=NUM_FUSE_WORDS - len(targets),
            mismatches=len(mism),
            first=",".join(mism[:4]) or "none",
        )

        seq = sep_efuse_otp_program_once_seq(rec_bit)
        await self.start_seq(seq)
        rd = sep_efuse_direct_read_seq(rec_bit // 32)
        await self.start_seq(rd)
        m = 1 << (rec_bit % 32)
        exp_word = img[rec_bit // 32] | m
        got_word = rd.rdata & _WORD
        self.chk.ok(
            "SHIM-RECOVER",
            seq.status & _PG_BUSY == 0
            and seq.status & _PG_DONE
            and not seq.program_err
            and got_word == exp_word,
            bit=rec_bit,
            program_ctrl=f"0x{seq.status:08x}",
            program_status=int(seq.program_err),
            word=rec_bit // 32,
            got=f"0x{got_word:08x}",
            exp=f"0x{exp_word:08x}",
        )
