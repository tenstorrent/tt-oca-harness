# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""KM crossbar decode table and the KM eFuse window against the host eFuse path.

no_cpu (``lsu_stub_all_live``), POKE image (``+km_rom_hex=km_rom_poke.parhex``),
real fuse sense of a per-leaf fuse image (no ``+skip_fuse_sense``). The image is
staged at t=0 by ``dv_sim_prestage.py`` from ``env/sep_km_fuse_plan.py``; the
test rebuilds the same plan from the same seed for its golden.

Contract (spec only):
``hw/ip/key_manager/regs/key_manager.rdl:57-204`` (decode layout and the ``ocah_*``
responses; :170-190: the eFuse control, token and shadow windows tile the eFuse
window 0x11000 to 0x11FFF); ``hw/ip/key_manager/doc/index.adoc`` "Memory Map";
``hw/ip/key_manager/doc/architecture.adoc`` "OTP Inputs and Readout" and the
VROM note under the "Key Manager executable regions" table (without
``OCAH_KM_VROM``, which SEP DV does not define, the VROM window
0x1000_0000 to 0x1000_FFFF is an unmapped address: a load or store answers
DECERR);
``hw/sys/sep/doc/otp_fuse_controller.adoc``; ``hw/ip/efuse/regs/gen/adoc/
efuse_interface_ctrl.adoc``; ``hw/ip/efuse/doc/architecture.adoc`` "Secure Test
Mode (secure_tm_i)"; ``hw/sys/sep/doc/test_mode.adoc`` "Protection While Active".

The KM CPU sees only the read data and IRQ_STATUS.AXI_SLVERR / AXI_DECERR. The
POKE image clears both bits before each access, reads them back (the clear
control) and ORs them over the settle reads after the access.

Checks (anchor):
  CHK-XBAR        hole and past-extent cells of the non-eFuse rows answer
                  SLVERR, data 0x0, by read and write (POKE result + IRQ_STATUS)
  CHK-XBAR-RSV    reserved rows outside the eFuse window answer DECERR, data
                  0xBADCAB1E, by read and write; in the VROM window a load and
                  a store of the first word and a store of one drawn word
                  answer DECERR (response class only) (POKE result +
                  IRQ_STATUS)
  CHK-XBAR-HIADDR a KM load and a KM store at a drawn address with bits [31:29]
                  and [27:17] set, above the last row of the KM CPU map and
                  outside the VROM window, answer DECERR (response class only):
                  "Every other address | Reserved/Unmapped | DECERR" and
                  "Unmapped addresses return DECERR response"
                  (``hw/ip/key_manager/regs/key_manager.rdl``, memory-map
                  summary and access notes) (POKE result + IRQ_STATUS)
  CHK-XBAR-EFUSE  eFuse window offsets past the registers of its three maps
                  answer SLVERR with the read data of their row (0x0 past the
                  control and token registers, 0xBADCAB1E past the shadow
                  registers), by read and write; in a watched replay each
                  access gets the same response and makes one efuse_req_o
                  handshake with the same address bits [11:0], in order
                  (POKE result + IRQ_STATUS + KM-BUS)
  CHK-XBAR-SIZE   ROM top, SRAM base and top, the SRAM top store and the first
                  and last decoded word of each row answer clean (POKE result)
  CHK-XBAR-SRAM-TOP
                  the KM read of the SRAM top word 0xFFFC after the store of a
                  drawn non-zero word returns that word, and the two words that
                  alias it under half and a quarter of the size keep their own
                  stored words: the main KM SRAM is 32 KB, 0x8000 to 0xFFFF
                  (``architecture.adoc`` "Parameters"; ``key_manager.rdl:62``)
                  (POKE readback)
  CHK-XBAR-SHARE-ZERO
                  the first-word read of each of the five key windows (otbn,
                  aes, kmac, hmac and abr ``_wrapper_key``, the word
                  ``KEY_SHARE0[0]``) returns 0x00000000: the share words are
                  write-only and reads return zero (``architecture.adoc`` "Key
                  Delivery"; ``<eng>_wrapper_key.rdl`` ``KEY_SHARE0``) (POKE
                  readback), in the decode walk and again after a clean write of
                  a drawn non-zero word; that write makes exactly one AW
                  handshake at the window's first word and exactly one W
                  handshake, with the drawn word and all four strobes, on
                  the window's key-path port (``KM-BUS`` tap). The response
                  class of these reads is logged
  CHK-EFW-RD      40 KM reads of the eFuse maps equal the host reads of the same
                  register (KM readback vs host readback, staged fuse model);
                  each KM read of the read-locked field completes with SLVERR
                  and data 0xBADCAB1E (otp_fuse_controller.adoc:117-120)
  CHK-EFW-RD-TM   the same with ``secure_tm_o`` = 1; register reads keep their
                  normal access controls (``test_mode.adoc`` "Protection While
                  Active"), so each readable shadow draw equals the model and
                  each read-locked draw is SLVERR with 0xBADCAB1E
  CHK-EFW-PROG    a KM program of an unlocked spare bit completes and lands;
                  program_done and program_status are graded on the first
                  program after the boot cold reset, the second program's are
                  logged; efuse_req_error is graded on both (path readback +
                  host OTP readback)
  CHK-EFW-DENY    a KM program of a write-locked bit is refused and the OTP
                  word equals the staged word; before each path's program the
                  host writes EFUSE_PROGRAM_ADDR to a value other than the
                  target, and after it reads the target back
                  (``efuse_req_error`` readback + host OTP readback + host
                  EFUSE_PROGRAM_ADDR readback)
  CHK-EFW-TM      in secure test mode no fuse command is issued, read and
                  program starts complete without issuing a command, and a
                  blocked read returns all-zero data
                  (``hw/ip/efuse/doc/architecture.adoc:455-457, 465-467``):
                  on each path (KM, host) each read go and each program go
                  lands (the path reads EFUSE_PROGRAM_ADDR or EFUSE_READ_ADDR
                  back as written after the go), raises 0 command requests at
                  the interface command outputs, and leaves done = 1 and
                  busy = 0; the goes of each path follow a cold reset of
                  their own with the strap held, so each go is the first of
                  its interface after a cold reset: it starts with done = 0
                  (reset value) and gives a done rise, as the start
                  completes; secure_tm_o = 1 after each reset; 0 fuse commands
                  are issued and the read word is 0; the KM and host request
                  counts, done and busy levels, read words, efuse_req_error
                  results, program_status results and write responses are
                  equal; after each program go, program_status read back
                  through the path is 1 (the start completes with an error,
                  ``architecture.adoc:455-457``, and program_done states that
                  the status of the program is in program_status,
                  ``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:90``,
                  ``efuse_interface_ctrl.adoc:52``); each go starts with
                  efuse_req_error 0, read back through the path, and with its
                  enable (and efuse_data for a program) read back as 1, so
                  neither a pending error nor a clear control bit is what
                  refuses it (``efuse_interface_ctrl.rdl:24``, ``:76``,
                  ``:102``, ``:115``, ``:139``); each KM eFuse write
                  leaves on efuse_req_o in order, and each target shadow word
                  equals the model word (path readback, ``KM-BUS`` write
                  handshakes, ``efuse_read_cmd_req_valid_o``,
                  ``efuse_program_cmd_req_valid_o``, ``efuse_read_done_o``,
                  ``efuse_program_done_o``, ``efuse_read_busy_o``,
                  ``efuse_program_busy_o``, ``efuse_shim_cmd_*_o``, shadow
                  frontdoor, ``efuse_shadow_probe_o``)
  CHK-EFW-TM-READ-STATUS
                  after the secure test read go of each path, EFUSE_READ_CTRL
                  read back through the path gives read_done = 1 and
                  read_status = 1: a blocked request is refused, issues no
                  command and completes at once with read_done 1 and
                  read_status 1 (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:115``;
                  ``hw/ip/efuse/doc/architecture.adoc:455-457``, read starts
                  complete with an error). The same document gives a refused
                  read start read data 0 (``architecture.adoc:465-467``),
                  which CHK-EFW-TM grades with the efuse_req_error 0 before
                  the go and the read_enable 1 after it. Control
                  (``CTRL-EFW-TM-READ-STATUS``): the boot-one reads of the
                  same paths, which issue their command, read read_done = 1
                  and read_status = 0 (``efuse_interface_ctrl.rdl:133``,
                  0: No Error), so the field is not stuck at 1
  CTRL-EFW-TM     the control of CHK-EFW-TM: in boot one (``secure_tm_o`` =
                  0) each program go raises 1 program request and each read
                  go 1 read request, and after the goes of each path done = 1
                  and busy = 0 on both interfaces; the KM path includes one
                  read go issued through the KM; a mismatch prints
                  ``CTRL-MISSING EFW-TM``
                  and fails the leaf
  CHK-REMAP-BUS   ``efuse_req_o`` after the remap keeps bits [11:0] of the KM
                  offset and holds one constant [31:12] (``KM-BUS`` tap)
  CHK-REMAP-BASE  that constant [31:12] equals the eFuse page of the SEP
                  map (``SHADOW_BASE``, 0x1093_0000)

Logged only (no verdict): ``INFO-XBAR-UNSTATED`` (the first word of the mailbox
and the DRBG sampler, which have no stated read response, and the response class
of the first word of the five key windows, whose read data CHK-XBAR-SHARE-ZERO
grades),
``CTRL-XBAR`` (cells another open test grades: 0x4000, 0x13108 store),
``INFO-EFW-PROG`` / ``INFO-EFW-DENY`` (the host path line of each
program check), ``INFO-EFW-TM-TUPLE`` (the secure test program done, busy and
efuse_req_error values and the read done, status and word; efuse_req_error is
stated for lock refusals only; CHK-EFW-TM grades the done and busy levels at the
taps and the read word, and CHK-EFW-TM-READ-STATUS the read done and status).

Every drawn value is a pure function of the seed (``SepSeededRng``), and each
draw is logged on a ``DRAW`` line.

Write-locked shadow word, after the boot-one checks and before the boot-two
re-sense (``otp_fuse_controller.adoc:115-120``; ``hw/ip/key_manager/doc/
architecture.adoc:928-932``, the KM eFuse path honors the native per-field
locks): ``CHK-EFW-WLOCK-SHADOW`` grades that a KM write of a drawn value, which
differs from the staged word in a used bit of the field (it sets a used bit
that is 0, or clears a used bit when every used bit is 1), to a word of the
write-locked field completes with SLVERR, and that the host readback (class OKAY) and
``efuse_shadow_probe_o`` of that word equal the staged word.
``CTRL-EFW-WLOCK-SHADOW`` is its control: the same KM write to a word of an
unlocked spare field, which is not a plan target (SW writable,
``otp_fuse_controller.adoc:469-484,572-575``), completes OKAY, and the host
readback (class OKAY) and the probe equal the written value; a mismatch prints
``CTRL-MISSING EFW-WLOCK-SHADOW`` and fails the leaf. ``CTRL-EFW-WLOCK-LOCKABLE``
is its second control: a KM write of the same rule as the write-locked write
(it changes only used bits) to a word of an unlocked lockable field of the plan,
which is not a spare and not a plan target, and whose used bits an unlocked write
can change, completes OKAY, and the host readback (class OKAY) and the probe
equal the written value for a writable field and the staged value OR the
written value for a set-only field (``otp_fuse_controller.adoc:266,325,339,344,
572-575``); a mismatch prints ``CTRL-MISSING EFW-WLOCK-LOCKABLE`` and fails the
leaf. Both controls run before the check.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
from dataclasses import dataclass, field
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env import sep_km_poke as kp
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import word_digest
from env.sep_efuse_bank_watch import SepShimCmdMonitor
from env.sep_efuse_field_map import spec_fields, spec_writable_shadow_walk
from env.sep_efuse_image import SHADOW_BASE, WORD_BITS, WORD_MASK, SepEfuseImage
from env.sep_efuse_plan import DIGEST_FIELDS, field_used_masks
from env.sep_fcov_gate import (
    KM_EFW_PROG_PASS_DENY,
    KM_EFW_PROG_PASS_SPARE,
    close_graded_window,
    open_graded_window,
    set_km_efw_prog_pass,
    set_km_efw_tm_pass,
    set_km_xbar_pass,
)
from env.sep_km_fuse_plan import (
    _LOCKABLE,
    OTP_DUAL_RAIL_FIELDS,
    SPARE_FIELDS,
    T_XBAR_EFUSE,
    FuseTarget,
    KmFusePlan,
    plan,
)
from env.sep_locked_field_irq import DENY_DATA_MARKER
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL, EFUSE_MMR, ip_c_header
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_km_poke_seq import SepKmPoke

TEST = T_XBAR_EFUSE

# --- generated maps (RDL exports) -------------------------------------------


def _load_py(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise FileNotFoundError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_KM_GEN_PY = ip_c_header("key_manager").parents[1] / "py"
_KM_MAP = _load_py(_KM_GEN_PY / "key_manager_memory_map.py", "km_xbar_memory_map")
_KM_CSR = _load_py(_KM_GEN_PY / "km_csr_reg.py", "km_xbar_csr_reg")
_KM_MBX = _load_py(_KM_GEN_PY / "km_mailbox_km_reg.py", "km_xbar_mailbox_km_reg")
_KM_DRBG = _load_py(_KM_GEN_PY / "km_drbg_sampler_reg.py", "km_xbar_drbg_reg")
_KM_ABR = _load_py(_KM_GEN_PY / "abr_wrapper_key_reg.py", "km_xbar_abr_reg")

_ROWS: tuple[dict, ...] = tuple(_KM_MAP.VIEWS["km-cpu"]["rows"])
_ROW = {r["key"]: r for r in _ROWS}

# Register modules of the rows whose extent has a hole: the hole word is the
# lowest word inside the decoded extent that the register map assigns to no
# register.
_HOLE_REGS = {"main:kmcsr": _KM_CSR, "main:abr_wrapper_key": _KM_ABR}
# Decoded rows whose first word has no stated read response: the write-only
# mailbox word, the DRBG sampler DATA register (a read takes a stream word) and
# the key-share words of the five key windows.
_FIRST_UNSTATED = (
    "main:mailbox_km",
    "main:drbg_sampler",
    "main:otbn_wrapper_key",
    "main:aes_wrapper_key",
    "main:kmac_wrapper_key",
    "main:hmac_wrapper_key",
    "main:abr_wrapper_key",
)
# Key windows of _FIRST_UNSTATED whose first word is KEY_SHARE0[0]: "Write-only;
# reads return 0." (``<eng>_wrapper_key.rdl`` KEY_SHARE0, ``architecture.adoc``
# "Key Delivery"). The response class of that read is not stated.
_SHARE_ZERO_KEYS = (
    "main:otbn_wrapper_key",
    "main:aes_wrapper_key",
    "main:kmac_wrapper_key",
    "main:hmac_wrapper_key",
    "main:abr_wrapper_key",
)
WORD_STRB = 0xF  # strobes of a 32-bit word store
# Key-path port index of each key window on ``km_key_aw_*`` and ``km_key_w_*`` (KM-BUS).
_KEY_PORT = {
    "main:otbn_wrapper_key": 0,
    "main:aes_wrapper_key": 1,
    "main:hmac_wrapper_key": 2,
    "main:kmac_wrapper_key": 3,
    "main:abr_wrapper_key": 4,
}
_SHARE_ZERO_CONTRACT = (
    "key_manager/doc/architecture.adoc:291-292(Key_Delivery),"
    "{aes,otbn,kmac,hmac}_wrapper_key.rdl:37,abr_wrapper_key.rdl:44(KEY_SHARE0)"
)
_SRAM_TOP_CONTRACT = (
    "key_manager/doc/architecture.adoc:87(Parameters),key_manager.rdl:62(SRAM_Region)"
)

KM_ROM_BASE = _ROW["main:rom"]["base"]
KM_ROM_TOP = _ROW["main:rom"]["end"] - 3
KM_SRAM_BASE = _ROW["main:sram"]["base"]
KM_SRAM_TOP = _ROW["main:sram"]["end"] - 3
# The words that alias the SRAM top word if the array had half or a quarter of
# the stated size (above the poke image's words 0-255).
_SRAM_SIZE = _ROW["main:sram"]["end"] + 1 - KM_SRAM_BASE
KM_SRAM_ALIAS = (KM_SRAM_TOP - _SRAM_SIZE // 2, KM_SRAM_TOP - _SRAM_SIZE * 3 // 4)
KM_EFUSE_MAP = _ROW["main:otp_efuse_map"]["base"]
# The OTP/eFuse window spans the three eFuse maps.
_EFUSE_ROWS = {n: _ROW[f"main:otp_efuse_{n}"] for n in ("map", "ctrl", "mmr")}
KM_EFUSE_BASE = min(r["base"] for r in _EFUSE_ROWS.values())
KM_EFUSE_WINDOW = max(r["end"] for r in _EFUSE_ROWS.values()) + 1 - KM_EFUSE_BASE
# Low address bits that the eFuse master keeps from the KM offset ([11:0]).
KM_EFUSE_LOW = KM_EFUSE_WINDOW - 1
KM_EFUSE_LOW_BITS = KM_EFUSE_LOW.bit_length()
# Words of the eFuse shadow map.
N_SHADOW_WORDS = _ROW["main:otp_efuse_map"]["occupied_size"] // 4
# Shadow words of the UID, key, ID and token-digest fields: a log prints them only as a digest.
_HIDDEN_WORDS = frozenset(
    SepEfuseImage.field(n).word + k
    for n in (*OTP_DUAL_RAIL_FIELDS, *DIGEST_FIELDS)
    for k in range(SepEfuseImage.field(n).n_words)
)
KM_IRQ_ENABLE = _ROW["main:kmcsr"]["base"] + _KM_CSR.IRQ_ENABLE_REG_ADDR
KM_MBX_STATUS = _ROW["main:mailbox_km"]["base"] + _KM_MBX.KM_STATUS_REG_ADDR
KM_DRBG_STATUS = _ROW["main:drbg_sampler"]["base"] + _KM_DRBG.STATUS_REG_ADDR
KM_KPV_PAST = _ROW["main:kpv"]["base"] + _ROW["main:kpv"]["occupied_size"]
KM_RSV_ROM_GROWTH = _ROW["reserved_4000"]["base"]
# The VROM window (architecture.adoc, the note under "Key Manager executable
# regions"): unmapped without OCAH_KM_VROM, so a load or store answers DECERR.
# The generated KM map has no VROM row, so the bounds are the spec text.
KM_VROM_BASE = 0x1000_0000
KM_VROM_SIZE = 0x1_0000
# High unmapped addresses: every bit in [31:29] and [27:17] is 1, so the address
# lies above the last row of the KM CPU map and outside the VROM window. The
# draws come from their own stream, so the other draws of a seed do not move.
KM_HIADDR_BITS = 0xEFFE_0000
_HIADDR_SALT = 0x4849_4144 << 32
if KM_HIADDR_BITS <= max(r["end"] for r in _ROWS) or (KM_HIADDR_BITS >> 16 == KM_VROM_BASE >> 16):
    raise RuntimeError("KM_HIADDR_BITS is inside the KM CPU map or the VROM window")

# --- eFuse interface registers (efuse_interface_ctrl.adoc, efuse_mmr) ---------

R_STATUS = "EFUSE_INTERFACE_CTRL_STATUS"
R_PROG = "EFUSE_PROGRAM_CTRL"
R_READ = "EFUSE_READ_CTRL"
R_PADDR = "EFUSE_PROGRAM_ADDR"
R_RADDR = "EFUSE_READ_ADDR"
R_RDATA = "EFUSE_READ_INTERFACE_READ_DATA"
_CTRL_STATUS_REGS = (R_STATUS, R_PROG, R_READ, R_RDATA)
_TOKEN_STATUS_REGS = (
    "RMA_SIP_TOKEN_MATCH",
    "RMA_CHIPLET_TOKEN_MATCH",
    "SEC_DISABLE_TOKEN_MATCH",
    "TOKEN_MATCH_FAULT",
)


def _mmr_mask(reg: str) -> int:
    """RDL field mask of a token register.

    The three ``*_TOKEN_MATCH`` registers share one generated register type,
    ``EFUSE_MMR_TOKEN_MATCH_reg_t``, so their mask comes from that type.
    """
    try:
        return EFUSE_MMR.mask(reg)
    except KeyError:
        if reg.endswith("_TOKEN_MATCH"):
            return EFUSE_MMR.mask("TOKEN_MATCH")
        raise


def _f(reg: str, name: str) -> int:
    return EFUSE_INTERFACE_CTRL.field_mask(reg, name)


ST_REQ_ERR = _f(R_STATUS, "efuse_req_error")
ST_REQ_ERR_CLR = _f(R_STATUS, "efuse_req_error_clear")
PC_ENABLE = _f(R_PROG, "program_enable")
PC_STATUS = _f(R_PROG, "program_status")
PC_DONE = _f(R_PROG, "program_done")
PC_BUSY = _f(R_PROG, "program_busy")
PC_GO = _f(R_PROG, "efuse_program_go")
PC_DATA = _f(R_PROG, "efuse_data")
PC_ADDR_MASK = _f(R_PADDR, "efuse_addr")
PC_ADDR_LSB = EFUSE_INTERFACE_CTRL.field_lsb(R_PADDR, "efuse_addr")
RC_ENABLE = _f(R_READ, "read_enable")
RC_STATUS = _f(R_READ, "read_status")
RC_DONE = _f(R_READ, "read_done")
RC_BUSY = _f(R_READ, "read_busy")
RC_GO = _f(R_READ, "efuse_read_go")
RC_ADDR_MASK = _f(R_RADDR, "efuse_addr")
RC_ADDR_LSB = EFUSE_INTERFACE_CTRL.field_lsb(R_RADDR, "efuse_addr")
PC_ADDR_RESET = EFUSE_INTERFACE_CTRL.field_reset(R_PADDR, "efuse_addr")
RC_ADDR_RESET = EFUSE_INTERFACE_CTRL.field_reset(R_RADDR, "efuse_addr")

# --- test parameters ----------------------------------------------------------

N_RD_DRAWS = 40
SENSE_BOUND = 20_000
RELEASE_BOUND = 20_000
RESET_HOLD = 20
PROG_POLL_LOADS = 2_000  # KM loads of the bounded program / read waits
HOST_POLL_READS = 400  # host reads of the same waits
TM_POLL_READS = 32  # the secure-test status interval, the same on both paths
# KM loads that look for program_busy = 1 right after the go store. The go
# store and this poll are raw (no IRQ_STATUS settle reads), so the first load
# follows the store directly.
BUSY_RISE_LOADS = 64
LIST_TIMEOUT = 4_000_000
# Host OTP reads that wait for the bit of the second program of a pair to land.
OTP_LAND_READS = 16

_RESP_OF = {(0, 0): "OKAY", (1, 0): "SLVERR", (0, 1): "DECERR"}
_EXP_BITS = {"OKAY": (0, 0), "SLVERR": (1, 0), "DECERR": (0, 1)}


def _km_class(res: kp.PokeResult) -> str:
    return _RESP_OF.get((res.slv, res.dec), "BOTH")


def _bit(value: int, mask: int) -> int:
    return int(bool(value & mask))


def _place(addr: int, lsb: int, mask: int) -> int:
    placed = addr << lsb
    if addr < 0 or placed & ~mask:
        raise ValueError(f"eFuse bit address {addr:#x} does not fit efuse_addr")
    return placed


def _word_bit_addr(tgt: FuseTarget) -> int:
    """The bit address of the first bit of the OTP word that holds ``tgt``."""
    return (tgt.address // WORD_BITS) * WORD_BITS


# --- decode table -------------------------------------------------------------


@dataclass(frozen=True)
class Cell:
    """One KM bus access of the decode walk and its table cell."""

    win: str
    addr: int
    kind: str
    chk: str  # CHK-XBAR, CHK-XBAR-RSV, CHK-XBAR-EFUSE, SIZE (clean read) or INFO
    d: str = "rd"  # "rd" or "wr"
    resp: str = "OKAY"
    rdata: int | None = None  # None: data not graded
    control: bool = False


def _wh(word: int, v: int) -> str:
    """Shadow word ``word`` with value ``v`` in hex; a hidden word as ``sha:<word_digest>``."""
    return f"sha:{word_digest([v])}" if word in _HIDDEN_WORDS else f"0x{v:08x}"


def _short(key: str) -> str:
    return key.split(":", 1)[-1].lower()


def _in_efuse_window(addr: int) -> bool:
    return KM_EFUSE_BASE <= addr < KM_EFUSE_BASE + KM_EFUSE_WINDOW


def _hole_word(key: str, base: int, occupied: int) -> int:
    regs = _HOLE_REGS[key]
    assigned = {v for k, v in vars(regs).items() if k.endswith("_REG_ADDR")}
    for off in range(0, occupied, 4):
        if off not in assigned:
            return base + off
    raise AssertionError(f"{key}: the table shows a hole, the register map assigns every word")


def _resp_cell(resp: dict) -> tuple[str, int]:
    return resp["rresp"], int(resp["rdata"]) & WORD_MASK


def _is_control(addr: int, d: str) -> bool:
    """Cells that another open test grades: logged with control=1."""
    if addr == KM_RSV_ROM_GROWTH:
        return True
    return addr == KM_KPV_PAST and d == "wr"


def _both(win: str, addr: int, kind: str, chk: str, resp: str, rdata: int) -> list[Cell]:
    return [
        Cell(win, addr, kind, chk, d, resp, rdata, control=_is_control(addr, d))
        for d in ("rd", "wr")
    ]


def _row_cells(row: dict, rng: SepSeededRng, draws: dict[str, int]) -> list[Cell]:
    key, base, end = row["key"], row["base"], row["end"]
    win = _short(key)
    out: list[Cell] = []
    if row["kind"] == "reserved":
        resp, rdata = _resp_cell(row["hole_responses"][0][1])
        drawn = base + 4 * rng.randrange(1, (end + 1 - base) // 4 - 1)
        draws[f"{win}.drawn"] = drawn
        for kind, addr in (("first", base), ("last", end - 3), ("drawn", drawn)):
            out += _both(win, addr, kind, "CHK-XBAR-RSV", resp, rdata)
        return out
    occupied = row["occupied_size"]
    first_chk = "INFO" if key in _FIRST_UNSTATED else "SIZE"
    out.append(Cell(win, base, "first", first_chk))
    out.append(Cell(win, base + occupied - 4, "last_decoded", "SIZE"))
    holes = [h for _, h in row["hole_responses"] if h["rresp"] != "FORWARD"]
    if holes:
        resp, rdata = _resp_cell(holes[0])
        out += _both(win, _hole_word(key, base, occupied), "hole", "CHK-XBAR", resp, rdata)
    if row["past_response"] is not None and occupied < row["aperture_size"]:
        resp, rdata = _resp_cell(row["past_response"])
        chk = "CHK-XBAR-EFUSE" if _in_efuse_window(base) else "CHK-XBAR"
        past = base + occupied
        out += _both(win, past, "past_extent", chk, resp, rdata)
        if end - 3 != past:
            out += _both(win, end - 3, "span_last", chk, resp, rdata)
        if _in_efuse_window(base) and end - 3 - past >= 8:
            drawn = past + 4 * rng.randrange(1, (end + 1 - past) // 4 - 1)
            draws[f"{win}.gap_drawn"] = drawn
            out += _both(win, drawn, "gap_drawn", chk, resp, rdata)
    return out


def _vrom_cells(rng: SepSeededRng, draws: dict[str, int]) -> list[Cell]:
    """VROM window cells: load and store of the first word, store of one drawn word.

    Only the response class is graded; no spec text states the read data of a
    DECERR load from this window.
    """
    drawn = KM_VROM_BASE + 4 * rng.randrange(1, KM_VROM_SIZE // 4)
    draws["vrom.drawn"] = drawn
    return [
        Cell("vrom", KM_VROM_BASE, "first", "CHK-XBAR-RSV", "rd", "DECERR"),
        Cell("vrom", KM_VROM_BASE, "first", "CHK-XBAR-RSV", "wr", "DECERR"),
        Cell("vrom", drawn, "drawn", "CHK-XBAR-RSV", "wr", "DECERR"),
    ]


def _hiaddr_cells(rng: SepSeededRng) -> list[Cell]:
    """A load and a store at drawn high unmapped addresses (response class only).

    The low 17 bits and bit 28 are drawn; no spec text states the read data of
    a DECERR load outside the map rows.
    """
    out = []
    for d in ("rd", "wr"):
        addr = KM_HIADDR_BITS | (rng.getrandbits(1) << 28) | (rng.getrandbits(17) & ~3)
        out.append(Cell("hiaddr", addr, "drawn", "CHK-XBAR-HIADDR", d, "DECERR"))
    return out


# --- test -----------------------------------------------------------------------


@dataclass
class _Walk:
    """Results of the decode walk, graded after the in-map controls ran."""

    cells: list[tuple[Cell, kp.PokeResult]] = field(default_factory=list)
    ops: list[kp.PokeOp] = field(default_factory=list)


# FCOV indices (cov/sv/sep_fcov.sv): the row of cp_if_offset_class and the
# window of cp_if_window, by the short row name of the walk.
_FCOV_ROW = {
    "rom": 0,
    "sram": 1,
    "mailbox_km": 2,
    "otp_efuse_map": 3,
    "otp_efuse_ctrl": 4,
    "otp_efuse_mmr": 5,
    "kpv": 6,
    "kmcsr": 7,
    "drbg_sampler": 8,
    "otbn_wrapper_key": 9,
    "aes_wrapper_key": 10,
    "kmac_wrapper_key": 11,
    "hmac_wrapper_key": 12,
    "abr_wrapper_key": 13,
}
_FCOV_WIN = {
    "rom": 0,
    "reserved_4000": 1,
    "sram": 2,
    "mailbox_km": 3,
    "reserved_10020": 4,
    "otp_efuse_map": 5,
    "otp_efuse_ctrl": 6,
    "otp_efuse_mmr": 7,
    "kpv": 9,
    "kmcsr": 10,
    "reserved_14800": 11,
    "drbg_sampler": 12,
    "reserved_15010": 13,
    "otbn_wrapper_key": 14,
    "aes_wrapper_key": 15,
    "kmac_wrapper_key": 16,
    "hmac_wrapper_key": 17,
    "abr_wrapper_key": 18,
    "reserved_18080": 19,
    "reserved_19080": 20,
    "reserved_1a080": 21,
    "reserved_1b080": 22,
    "reserved_1c800": 23,
}
# Offset class of a walk cell kind: 0 first word, 1 last decoded word, 2 first
# hole word, 3 first word past the extent, 4 last word of the span.
_FCOV_CLASS = {"first": 0, "last_decoded": 1, "hole": 2, "past_extent": 3, "span_last": 4}
_ROW_BY_SHORT = {_short(r["key"]): r for r in _ROWS}


def _fcov_xbar_masks(walk: _Walk) -> tuple[int, int]:
    """(cell mask, window mask) of the graded walk cells, for set_km_xbar_pass.

    A cell counts when the walk grades it (not INFO, not a control). A word that
    is also the last word of its row's span is class 4 as well.
    """
    cells = 0
    wins = 0
    for cell, _res in walk.cells:
        if cell.chk == "INFO" or cell.control:
            continue
        wins |= 1 << _FCOV_WIN[cell.win]
        row = _FCOV_ROW.get(cell.win)
        cls = _FCOV_CLASS.get(cell.kind)
        if row is None or cls is None:
            continue
        cells |= 1 << (8 * row + cls)
        if cell.addr == _ROW_BY_SHORT[cell.win]["end"] - 3:
            cells |= 1 << (8 * row + 4)
    return cells, wins


# cp_if_decode_outcome class of a walk check: 0 DECERR on reserved, 1 SLVERR
# past the extent or in a hole, 2 SLVERR past the registers of an eFuse map.
_FCOV_DEC_CLASS = {"CHK-XBAR-RSV": 0, "CHK-XBAR": 1, "CHK-XBAR-EFUSE": 2}
# cp_efw_read_class classes of each eFuse map: (in its registers, past them).
_EFW_CLASS = {"map": (0, 5), "ctrl": (1, 3), "mmr": (2, 4)}


def _efw_read_class(addr: int) -> int:
    """cp_efw_read_class class of a KM read address in the eFuse window.

    0 shadow registers, 1 interface control, 2 token registers, 3 past the
    control registers, 4 past the token registers, 5 past the shadow registers.
    """
    for name, (inside, past) in _EFW_CLASS.items():
        row = _EFUSE_ROWS[name]
        if row["base"] <= addr <= row["end"]:
            return inside if addr < row["base"] + row["occupied_size"] else past
    raise ValueError(f"0x{addr:x} is outside the eFuse window")


def _fcov_outcome_mask(walk: _Walk, vrom: list[tuple[Cell, kp.PokeResult]], rd1: list[dict]) -> int:
    """``outcomes`` mask of set_km_xbar_pass: the values the leaf graded.

    Bit ``v`` a decode outcome {class, write} of a graded walk cell, bit
    ``6 + v`` a VROM load (0) or store (1), bits 8 and 9 the two remap values
    (CHK-REMAP-BUS), bit ``10 + {class, SLVERR}`` the read class of a graded
    walk read in the eFuse window, of an OKAY eFuse read of CHK-EFW-RD, or of
    a read-locked shadow read of CHK-EFW-RD (SLVERR with 0xBADCAB1E).
    """
    mask = 0b11 << 8
    for cell, _res in walk.cells:
        if cell.chk == "INFO" or cell.control:
            continue
        wr = int(cell.d == "wr")
        dec = _FCOV_DEC_CLASS.get(cell.chk)
        if dec is not None:
            mask |= 1 << (2 * dec + wr)
        if not wr and _in_efuse_window(cell.addr):
            mask |= 1 << (10 + 2 * _efw_read_class(cell.addr) + int(cell.resp == "SLVERR"))
    for cell, _res in vrom:
        mask |= 1 << (6 + int(cell.d == "wr"))
    for d in rd1:
        if d["km_cls"] == "OKAY":
            mask |= 1 << (10 + 2 * _efw_read_class(d["km"]))
        elif d["locked"] and (d["km_cls"], d["km_data"]) == ("SLVERR", DENY_DATA_MARKER):
            mask |= 1 << (10 + 2 * _efw_read_class(d["km"]) + 1)
    return mask


@pyuvm.test()
class sep_km_crossbar_efuse_window_rand_test(sep_base_test):
    """KM decode table cells, and the KM eFuse window equal to the host eFuse path."""

    required_evidence = (
        "CHK-XBAR",
        "CHK-XBAR-RSV",
        "CHK-XBAR-HIADDR",
        "CHK-XBAR-EFUSE",
        "CHK-XBAR-SIZE",
        "CHK-XBAR-SRAM-TOP",
        "CHK-XBAR-SHARE-ZERO",
        "CHK-EFW-RD",
        "CHK-EFW-RD-TM",
        "CHK-EFW-PROG",
        "CHK-EFW-DENY",
        "CHK-EFW-TM",
        "CHK-EFW-TM-READ-STATUS",
        "CHK-REMAP-BUS",
        "CHK-REMAP-BASE",
        "CHK-EFW-WLOCK-SHADOW",
    )

    # --- small helpers ------------------------------------------------------

    def _draw(self, name: str, value) -> None:
        if isinstance(value, int):
            self.logger.info("DRAW %s=0x%x", name, value)
        else:
            self.logger.info("DRAW %s=%s", name, value)

    def _fail(self, chk: str, problems: list[str]) -> None:
        if problems:
            for p in problems:
                self.logger.error("%s FAIL: %s", chk, p)
            raise AssertionError(f"{chk} FAIL: " + "; ".join(problems[:6]))

    def _ctrl(self, name: str, seen: bool, fields: str) -> None:
        """Log one control in the ``SepChkLog.ctrl`` form; a missing control fails."""
        self.logger.info("CTRL-%s %s: %s", name, "seen" if seen else "absent", fields)
        if not seen:
            self.logger.error("CTRL-MISSING %s: %s", name, fields)
            raise AssertionError(f"CTRL-MISSING {name}: {fields}")

    async def _host(self, op: SepAxiOp, addr: int, data: int = 0) -> tuple[int, str]:
        """One host access; returns (read data, response class)."""
        if op is SepAxiOp.READ:
            seq = SepAxiAccessSeq(
                "km_xbar_host_rd",
                op=op,
                addr=addr,
                length=4,
                size=2,
                allow_ungraded_read_resp=True,
            )
        else:
            seq = SepAxiAccessSeq(
                "km_xbar_host_wr",
                op=op,
                addr=addr,
                wdata=data,
                length=4,
                size=2,
                allow_unverified_write_resp=True,
            )
        await self.start_seq(seq)
        if seq.timed_out:
            raise AssertionError(f"host {op.value} 0x{addr:08x} did not complete")
        cls = "OKAY" if seq.resp_ok else {2: "SLVERR", 3: "DECERR"}.get(seq.resp_code, "OTHER")
        return seq.rdata & WORD_MASK, cls

    async def _hr(self, reg: str) -> int:
        data, _ = await self._host(SepAxiOp.READ, EFUSE_INTERFACE_CTRL.addr(reg))
        return data

    async def _hw(self, reg: str, value: int) -> None:
        _, cls = await self._host(SepAxiOp.WRITE, EFUSE_INTERFACE_CTRL.addr(reg), value)
        trace = getattr(self, "_wr_trace", None)
        if trace is not None:
            trace["host"].append((reg, cls))

    @staticmethod
    def _km(reg: str) -> int:
        """KM address of an eFuse interface register (same bits [11:0] as the host)."""
        return KM_EFUSE_MAP + (EFUSE_INTERFACE_CTRL.addr(reg) - SHADOW_BASE)

    async def _run(self, ops: list[kp.PokeOp], **kw) -> list[kp.PokeResult]:
        res = await self.poke.run(ops, timeout_cycles=LIST_TIMEOUT, **kw)
        trace = getattr(self, "_wr_trace", None)
        if trace is not None:
            for r in res:
                addr = r.op.words[1] if r.op.code == kp.OP_WR else None
                if addr is not None and _in_efuse_window(addr):
                    trace["km"].append((addr, _km_class(r)))
        return res

    async def _run_chunked(self, ops: list[kp.PokeOp]) -> list[kp.PokeResult]:
        """Run ``ops`` in as few lists as the image buffer allows."""
        out: list[kp.PokeResult] = []
        chunk: list[kp.PokeOp] = []
        for op in ops:
            nxt = chunk + [op]
            if kp.list_words(nxt) > kp.BUF_WORDS or kp.list_slots(nxt) > kp.N_SLOTS:
                out.extend(await self._run(chunk, allow_unknown=True))
                chunk = [op]
            else:
                chunk = nxt
        if chunk:
            out.extend(await self._run(chunk, allow_unknown=True))
        return out

    async def _wait_sep_reset_release(self) -> int:
        dut = cocotb.top
        for cycle in range(1, RELEASE_BOUND + 1):
            await RisingEdge(dut.clk_i)
            if self.rd(dut.dbg_sep_reset_n_o, allow_unknown=True):
                return cycle
        raise AssertionError(
            f"dbg_sep_reset_n_o did not read 1 within {RELEASE_BOUND} clocks after fuse sense"
        )

    def _shadow_probe_word(self, idx: int) -> int:
        mask = WORD_MASK << (WORD_BITS * idx)
        return (self.rd(cocotb.top.efuse_shadow_probe_o, mask) >> (WORD_BITS * idx)) & WORD_MASK

    def _check_staged_identity(self, fp: KmFusePlan) -> None:
        path = Path(os.getcwd()) / "out" / "sep_efuse.hex"
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "missing"
        self.logger.info("INFO-KM-FUSE-PLAN staged=%s staged_sha256=%s", path, digest)
        if digest != fp.identity():
            raise AssertionError(
                f"staged fuse image {path} sha256={digest} is not the plan image "
                f"{fp.identity()}; the prestage registry entry of {TEST} did not run"
            )

    async def _km_boot(self) -> None:
        """Release the KM with the POKE image; the image disables KM interrupts."""
        await self.poke.release()
        await self.poke.wait_boot()
        r = await self._run([kp.wr(KM_IRQ_ENABLE, 0)])
        self.logger.info("KM IRQ_ENABLE <- 0 (slv=%d dec=%d)", r[0].slv, r[0].dec)

    async def _cold_reset_strap1(self, golden: SepEfuseImage) -> int:
        """Cold reset with the secure test strap set while the reset is held."""
        dut = cocotb.top
        await self.poke.prepare_reset()
        self.write_efuse_image(golden)
        await RisingEdge(dut.clk_i)
        dut.rst_ni.value = 0
        await ClockCycles(dut.clk_i, RESET_HOLD)
        dut.test_en_strap_i.value = 1
        await ClockCycles(dut.clk_i, RESET_HOLD)
        dut.rst_ni.value = 1
        await self.wait_fuse_sense(max_cycles=SENSE_BOUND)
        rel = await self._wait_sep_reset_release()
        self.cfg.reset_done.set()
        await ReadOnly()
        tm = self.rd(dut.secure_tm_o)
        await RisingEdge(dut.clk_i)
        self.logger.info("cold reset strap=1: sep_reset_n release +%d clk, secure_tm_o=%d", rel, tm)
        return tm

    # --- scenario -------------------------------------------------------------

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        self.mon_xz = 0
        fp = plan(TEST, seed)
        self.fp = fp
        self.logger.info("DRAW fuse_plan %s", fp.summary())
        for key, tgt in fp.targets.items():
            staged = fp.words[tgt.address // WORD_BITS]
            assert not (staged >> tgt.bit) & 1, f"plan target {key} bit is 1 in the staged word"
            assert staged != 0, f"plan target {key} word is 0 in the staged image"
        # The walk stream is a second pure function of the seed, apart from the plan stream.
        rng = SepSeededRng(seed ^ (732 << 48))
        self._check_staged_identity(fp)
        model = fp.image()
        self.write_efuse_image(model)

        # Boot one: strap 0, real sense.
        dut = cocotb.top
        await self.bring_up_no_cpu(max_cycles=SENSE_BOUND)
        rel = await self._wait_sep_reset_release()
        tm0 = self.rd(dut.secure_tm_o)
        self.logger.info("boot 1 strap=0: sep_reset_n release +%d clk, secure_tm_o=%d", rel, tm0)
        self.poke = SepKmPoke(self)
        await self._km_boot()

        open_graded_window(TEST, self.logger)
        set_km_xbar_pass(0, 0, self.logger)
        walk = await self._decode_walk(rng)
        fwd = await self._efuse_forward_probe(walk)
        share_wr = await self._share_write_read(rng)
        size = await self._size_boundaries(rng)
        vrom = await self._vrom_walk(rng)
        hi_rng = SepSeededRng(seed ^ _HIADDR_SALT)
        hi_cells = _hiaddr_cells(hi_rng)
        for cell in hi_cells:
            self._draw(f"hiaddr.{cell.d}", cell.addr)
        hiaddr = await self._cells_walk(hi_cells, hi_rng)
        clean = await self._run(
            [kp.rd(KM_MBX_STATUS), kp.rd(KM_DRBG_STATUS), kp.rd(KM_ROM_BASE), kp.rd(KM_SRAM_BASE)]
        )
        rd1 = await self._efw_reads(rng, model, tm=0, bus=True)
        self._grade_walk(seed, walk, size, vrom + hiaddr, clean, rd1, share_wr)
        self._grade_forward(seed, fwd)
        self._grade_efw_rd(seed, rd1, tm=0, tm_seen=tm0)
        self._grade_remap(rd1)
        # cp_if_window, cp_if_offset_class, cp_if_decode_outcome,
        # cp_if_vrom_outcome, cp_if_efuse_remap and cp_efw_read_class sample
        # only on this pass label, written inside the owner window after the
        # decode, eFuse read and remap checks pass.
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        set_km_xbar_pass(
            *_fcov_xbar_masks(walk), self.logger, outcomes=_fcov_outcome_mask(walk, vrom, rd1)
        )
        await ClockCycles(clk, 2)
        set_km_xbar_pass(0, 0, self.logger)
        await RisingEdge(clk)

        prog = await self._program_pair(rng, fp)
        await self._pulse_efw_prog_pass(KM_EFW_PROG_PASS_SPARE)
        model.words[fp.targets["km_spare"].address // WORD_BITS] |= 1 << fp.targets["km_spare"].bit
        model.words[fp.targets["host_spare"].address // WORD_BITS] |= (
            1 << fp.targets["host_spare"].bit
        )
        await self._deny_pair(rng, fp, prog)
        await self._pulse_efw_prog_pass(KM_EFW_PROG_PASS_DENY)
        close_graded_window(self.logger)
        # A stream of its own, so the draws of every other stream keep their values.
        await self._wlock_shadow(SepSeededRng(seed ^ (733 << 48)), fp, model)

        # Boot two: secure test strap set before the cold reset and held.
        tm1 = await self._cold_reset_strap1(model)
        await self._km_boot()
        open_graded_window(TEST, self.logger)
        rd2 = await self._efw_reads(rng, model, tm=1, bus=False)
        self._grade_efw_rd(seed, rd2, tm=1, tm_seen=tm1, tm_first_boot=tm0)
        set_km_efw_tm_pass(False, self.logger)
        tm_res = await self._tm_program_pair(rng, fp, model)
        close_graded_window(self.logger)

        # Boot three: strap held, fresh sense, read the shadow of every target.
        tm2 = await self._cold_reset_strap1(model)
        await self._grade_tm_shadow(fp, model, tm_res, prog, tm2)
        self._grade_tm_read_status(tm_res, prog)
        await self._km_boot()
        self.result_pass(TEST, seed, len(self.required_evidence))

    async def _pulse_efw_prog_pass(self, bit: int) -> None:
        """Write one bit of the cp_efw_program pass label, then 0.

        The KM non-strap cells of cp_efw_program sample only on this label,
        written inside the owner window after the check of that cell passed
        (CHK-EFW-PROG for the unlocked spare, CHK-EFW-DENY for the write-locked
        field).
        """
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        set_km_efw_prog_pass(bit, self.logger)
        await ClockCycles(clk, 2)
        set_km_efw_prog_pass(0, self.logger)
        await RisingEdge(clk)

    @staticmethod
    def _zero_bit_value(rng: SepSeededRng, staged: int) -> int:
        """A drawn word that sets at least one bit that is 0 in ``staged``."""
        zeros = [b for b in range(WORD_BITS) if not (staged >> b) & 1]
        if not zeros:
            raise AssertionError(f"staged word 0x{staged:08x} has no 0 bit")
        return rng.getrandbits(WORD_BITS) | (1 << rng.choice(zeros))

    @staticmethod
    def _used_bit_change_value(rng: SepSeededRng, staged: int, used: int) -> int:
        """A drawn word that differs from ``staged`` in a bit of ``used`` and only there.

        Bits outside ``used`` keep their staged value, so a refusal cannot come
        from a write to unused bits. It sets a used bit that
        is 0 in ``staged``. When every used bit is 1, it clears one used bit
        instead: a write lock blocks any write (``otp_fuse_controller.adoc:115,117-120``).
        """
        word = (staged & ~used & WORD_MASK) | (rng.getrandbits(WORD_BITS) & used)
        ones = [b for b in range(WORD_BITS) if (used >> b) & 1]
        zeros = [b for b in ones if not (staged >> b) & 1]
        if zeros:
            return word | (1 << rng.choice(zeros))
        if not ones:
            raise AssertionError(f"used-bit mask 0x{used:08x} has no bit")
        return word & ~(1 << rng.choice(ones))

    @staticmethod
    def _wr_class(res: kp.PokeResult) -> str:
        """Response class of a KM write; UNKNOWN when the flags cannot be graded."""
        return _km_class(res) if res.flags_known and res.clean else "UNKNOWN"

    async def _wlock_shadow(self, rng: SepSeededRng, fp: KmFusePlan, model: SepEfuseImage) -> None:
        """KM write to a write-locked shadow word, after its control write to a spare.

        A write-lock blocks shadow writes, and a write to a locked field
        completes with SLVERR and leaves the shadow unchanged
        (``otp_fuse_controller.adoc:115-120``); the KM eFuse path honors the
        same per-field locks (``key_manager/doc/architecture.adoc:928-932``).
        The control writes a SW-writable spare word that is not a plan target
        (read-write, ``otp_fuse_controller.adoc:469-484,572-575``), so a KM path
        that drops every write fails the control first. A second control writes
        a word of an unlocked lockable field of the plan that is not a spare
        and not a plan target, so a KM path that refuses every non-spare write
        also fails a control first. Its expected readback follows the field's
        SW-writable entry (``otp_fuse_controller.adoc:266,572-575``): the
        written word for a writable field, the staged word OR the written word
        for a set-only field (``:325,339,344``). The control word comes from the
        write class of the write-locked word (set-only or writable, full or
        narrow) when the plan has one, and its write changes only used bits.
        The model is not updated: the next cold reset
        re-senses the shadow from OTP.
        """
        busy = {fp.read_locked, fp.write_locked} | {t.field for t in fp.targets.values()}
        cands = [f for f, _ in spec_writable_shadow_walk() if f in SPARE_FIELDS and f not in busy]
        c_field = rng.choice(cands)
        c_fld = SepEfuseImage.field(c_field)
        c_idx = c_fld.word + rng.randrange(c_fld.n_words)
        s_c = model.words[c_idx]
        v_c = self._zero_bit_value(rng, s_c)
        wl_field = fp.write_locked
        wl_fld = SepEfuseImage.field(wl_field)
        wl_idx = wl_fld.word + rng.randrange(wl_fld.n_words)
        s = model.words[wl_idx]
        wl_used = field_used_masks(wl_field)[wl_idx - wl_fld.word]
        v = self._used_bit_change_value(rng, s, wl_used)
        # A set-only word with every used bit 1 cannot change even when unlocked,
        # so only the SLVERR half grades the lock on such a draw.
        spec = {f.reg_name: f for f in spec_fields()}
        rb_disc = int(not spec[wl_field].set_only or bool(wl_used & ~s))
        self._draw("wlock.ctrl_field", c_field)
        self._draw("wlock.ctrl_word", c_idx)
        self._draw("wlock.ctrl_value", v_c)
        self._draw("wlock.field", wl_field)
        self._draw("wlock.word", wl_idx)
        self._draw("wlock.used_mask", wl_used)
        self.logger.info("DRAW wlock.value=%s", _wh(wl_idx, v))
        # Every word of an unlocked lockable field whose used bits an unlocked write
        # can change: a set-only word needs a used bit that is 0.
        l_cands = []
        for f in (f for f in _LOCKABLE if f not in busy):
            fld = SepEfuseImage.field(f)
            for w, used in enumerate(field_used_masks(f)):
                if not spec[f].set_only or used & ~model.words[fld.word + w]:
                    l_cands.append((f, fld.word + w, used))
        if not l_cands:
            raise AssertionError(f"test bug: no unlocked lockable control word in {fp.summary()}")
        # Prefer a word of the write-locked word's write class: set-only or
        # writable, and full or narrow.
        wl_class = (spec[wl_field].set_only, wl_used == WORD_MASK)
        same = [c for c in l_cands if (spec[c[0]].set_only, c[2] == WORD_MASK) == wl_class]
        class_match = int(bool(same))
        l_field, l_idx, l_used = rng.choice(same or l_cands)
        s_l = model.words[l_idx]
        v_l = self._used_bit_change_value(rng, s_l, l_used)
        e_l = s_l | v_l if spec[l_field].set_only else v_l
        self._draw("wlock.lockable_field", l_field)
        self._draw("wlock.lockable_word", l_idx)
        self._draw("wlock.lockable_used_mask", l_used)
        self.logger.info("DRAW wlock.lockable_value=%s", _wh(l_idx, v_l))

        c_addr = KM_EFUSE_MAP + 4 * c_idx
        (c_res,) = await self._run([kp.wr(c_addr, v_c)])
        c_rb, c_host = await self._host(SepAxiOp.READ, SHADOW_BASE + 4 * c_idx)
        c_probe = self._shadow_probe_word(c_idx)
        c_km = self._wr_class(c_res)
        seen = (c_km, c_host, c_rb, c_probe) == ("OKAY", "OKAY", v_c, v_c)
        self._ctrl(
            "EFW-WLOCK-SHADOW",
            seen,
            f"field={c_field} word={c_idx} km_addr=0x{c_addr:05x} wrote=0x{v_c:08x} "
            f"staged=0x{s_c:08x} km_resp={c_km} host_resp={c_host} host_rb=0x{c_rb:08x} "
            f"probe=0x{c_probe:08x}",
        )

        l_addr = KM_EFUSE_MAP + 4 * l_idx
        (l_res,) = await self._run([kp.wr(l_addr, v_l)])
        l_rb, l_host = await self._host(SepAxiOp.READ, SHADOW_BASE + 4 * l_idx)
        l_probe = self._shadow_probe_word(l_idx)
        l_km = self._wr_class(l_res)
        self._ctrl(
            "EFW-WLOCK-LOCKABLE",
            (l_km, l_host, l_rb, l_probe) == ("OKAY", "OKAY", e_l, e_l),
            f"field={l_field} set_only={int(spec[l_field].set_only)} word={l_idx} used=0x{l_used:08x} "
            f"class_match={class_match} "
            f"km_addr=0x{l_addr:05x} wrote={_wh(l_idx, v_l)} staged={_wh(l_idx, s_l)} "
            f"expected={_wh(l_idx, e_l)} km_resp={l_km} host_resp={l_host} "
            f"host_rb={_wh(l_idx, l_rb)} probe={_wh(l_idx, l_probe)}",
        )

        addr = KM_EFUSE_MAP + 4 * wl_idx
        (res,) = await self._run([kp.wr(addr, v)])
        rb, host = await self._host(SepAxiOp.READ, SHADOW_BASE + 4 * wl_idx)
        probe = self._shadow_probe_word(wl_idx)
        km = self._wr_class(res)
        flags = f"slv={res.slv} dec={res.dec}" if km != "UNKNOWN" else "slv=x dec=x"
        line = (
            f"field={wl_field} word={wl_idx} km_addr=0x{addr:05x} wrote={_wh(wl_idx, v)} "
            f"staged={_wh(wl_idx, s)} used=0x{wl_used:08x} rb_discriminates={rb_disc} km_resp={km} {flags} pre_clean={int(res.clean)} "
            f"host_resp={host} host_rb={_wh(wl_idx, rb)} probe={_wh(wl_idx, probe)}"
        )
        problems = []
        if km != "SLVERR":
            problems.append(f"KM write answered {km}, expected SLVERR: {line}")
        if host != "OKAY":
            problems.append(f"host shadow read answered {host}, expected OKAY: {line}")
        if rb != s:
            problems.append(f"host readback differs from the staged word: {line}")
        if probe != s:
            problems.append(f"efuse_shadow_probe_o word differs from the staged word: {line}")
        self._fail("CHK-EFW-WLOCK-SHADOW", problems)
        self.logger.info("CHK-EFW-WLOCK-SHADOW PASS %s", line)

    # --- steps 4 to 8: decode walk ------------------------------------------

    async def _decode_walk(self, rng: SepSeededRng) -> _Walk:
        rows = list(_ROWS)
        rng.shuffle(rows)
        self._draw("walk.row_order", ",".join(_short(r["key"]) for r in rows))
        draws: dict[str, int] = {}
        cells: list[Cell] = []
        for row in rows:
            cells.extend(_row_cells(row, rng, draws))
        for name, value in draws.items():
            self._draw(f"walk.{name}", value)
        ops: list[kp.PokeOp] = []
        for cell in cells:
            if cell.d == "rd":
                ops.append(kp.rd(cell.addr))
            else:
                data = rng.randrange(1, 1 << WORD_BITS)
                self._draw(f"walk.wdata.0x{cell.addr:05x}", data)
                ops.append(kp.wr(cell.addr, data))
        results = await self._run_chunked(ops)
        return _Walk(list(zip(cells, results, strict=True)), ops)

    async def _efuse_forward_probe(self, walk: _Walk) -> dict:
        """KM-BUS: replay the graded eFuse-gap accesses with efuse_req_o watched.

        ``hw/ip/key_manager/doc/index.adoc:65-69``: the window keeps address bits
        [11:0], replaces the upper bits and forwards the transaction, and the SEP
        eFuse controller answers an offset outside its MAP, CTRL and MMR register
        maps with SLVERR. So each of these accesses drives one efuse_req_o
        handshake with the same address bits [11:0].
        """
        gap_cells = [
            (cell, op)
            for (cell, _res), op in zip(walk.cells, walk.ops, strict=True)
            if cell.chk == "CHK-XBAR-EFUSE" and not cell.control
        ]
        ar: list[int] = []
        aw: list[int] = []
        mons = [
            cocotb.start_soon(self._efuse_ar_monitor(ar, "ar")),
            cocotb.start_soon(self._efuse_ar_monitor(aw, "aw")),
        ]
        gap_res = await self._run_chunked([op for _cell, op in gap_cells])
        await ClockCycles(cocotb.top.clk_i, 4)
        for mon in mons:
            if hasattr(mon, "cancel"):
                mon.cancel()
            else:
                mon.kill()
        answered = sum(
            1
            for (cell, _op), r in zip(gap_cells, gap_res, strict=True)
            if r.flags_known and r.clean and (r.slv, r.dec) == _EXP_BITS[cell.resp]
        )
        return {
            "gap_ops": len(gap_cells),
            "gap_answered": answered,
            "gap_ar": [a & KM_EFUSE_LOW for a in ar],
            "gap_aw": [a & KM_EFUSE_LOW for a in aw],
            "exp_ar": [c.addr & KM_EFUSE_LOW for c, _op in gap_cells if c.d == "rd"],
            "exp_aw": [c.addr & KM_EFUSE_LOW for c, _op in gap_cells if c.d == "wr"],
        }

    async def _vrom_walk(self, rng: SepSeededRng) -> list[tuple[Cell, kp.PokeResult]]:
        draws: dict[str, int] = {}
        cells = _vrom_cells(rng, draws)
        for name, value in draws.items():
            self._draw(name, value)
        return await self._cells_walk(cells, rng)

    async def _cells_walk(
        self, cells: list[Cell], rng: SepSeededRng
    ) -> list[tuple[Cell, kp.PokeResult]]:
        """One POKE access per cell; a store writes a drawn non-zero word."""
        ops: list[kp.PokeOp] = []
        for cell in cells:
            if cell.d == "rd":
                ops.append(kp.rd(cell.addr))
            else:
                data = rng.randrange(1, 1 << WORD_BITS)
                self._draw(f"{cell.win}.wdata.0x{cell.addr:08x}", data)
                ops.append(kp.wr(cell.addr, data))
        res = await self._run(ops, allow_unknown=True)
        return list(zip(cells, res, strict=True))

    async def _share_write_read(
        self, rng: SepSeededRng
    ) -> list[tuple[str, int, kp.PokeResult, kp.PokeResult, list[int], list[tuple[int, int]]]]:
        """KEY_SHARE0[0] of each key window: write a drawn non-zero word, then read it.

        Each entry carries the AW addresses and the ``(data, strobe)`` W beats that
        the window's key-path port (``KM-BUS``) handshook during the batch.
        """
        ops: list[kp.PokeOp] = []
        data: list[int] = []
        for key in _SHARE_ZERO_KEYS:
            d = rng.randrange(1, 1 << WORD_BITS)
            self._draw(f"share.wdata.{_short(key)}", d)
            data.append(d)
            ops += [kp.wr(_ROW[key]["base"], d), kp.rd(_ROW[key]["base"])]
        aw: list[tuple[int, int]] = []
        w: list[tuple[int, int, int]] = []
        mons = [
            cocotb.start_soon(self._key_aw_monitor(aw)),
            cocotb.start_soon(self._key_w_monitor(w)),
        ]
        res = await self._run(ops, allow_unknown=True)
        await ClockCycles(cocotb.top.clk_i, 4)
        self._stop_tasks(mons)
        return [
            (
                key,
                d,
                res[2 * i],
                res[2 * i + 1],
                [a for p, a in aw if p == _KEY_PORT[key]],
                [(wd, ws) for p, wd, ws in w if p == _KEY_PORT[key]],
            )
            for i, (key, d) in enumerate(zip(_SHARE_ZERO_KEYS, data, strict=True))
        ]

    async def _size_boundaries(self, rng: SepSeededRng) -> list[kp.PokeResult]:
        data = rng.randrange(1, 1 << WORD_BITS)
        self._draw("size.sram_top_wdata", data)
        alias_data = []
        for addr in KM_SRAM_ALIAS:
            d = rng.randrange(1, 1 << WORD_BITS)
            while d == data or d in alias_data:
                d = rng.randrange(1, 1 << WORD_BITS)
            self._draw(f"size.sram_alias_wdata.0x{addr:05x}", d)
            alias_data.append(d)
        res = await self._run(
            [
                kp.rd(KM_ROM_TOP),
                kp.rd(KM_RSV_ROM_GROWTH),
                kp.wr(KM_SRAM_TOP, data),
                kp.rd(KM_SRAM_BASE),
                *(kp.wr(a, d) for a, d in zip(KM_SRAM_ALIAS, alias_data, strict=True)),
                kp.rd(KM_SRAM_TOP),
                *(kp.rd(a) for a in KM_SRAM_ALIAS),
            ],
            allow_unknown=True,
        )
        n_alias = len(KM_SRAM_ALIAS)
        top = res[4 + n_alias]
        cells = [(KM_SRAM_TOP, data, top)] + [
            (a, d, res[5 + n_alias + i])
            for i, (a, d) in enumerate(zip(KM_SRAM_ALIAS, alias_data, strict=True))
        ]
        problems = []
        for addr, exp, r in cells:
            rd_txt = f"0x{r.value:08x}" if r.known else "X"
            if not (r.known and r.value == exp):
                problems.append(f"off=0x{addr:05x} read={rd_txt}, expected 0x{exp:08x}")
        for i, r in enumerate(res[4 : 4 + n_alias]):
            if not (r.known and r.clean and (r.slv, r.dec) == (0, 0)):
                problems.append(f"alias store off=0x{KM_SRAM_ALIAS[i]:05x} slv={r.slv} dec={r.dec}")
        self._fail("CHK-XBAR-SRAM-TOP", problems)
        self.logger.info(
            "CHK-XBAR-SRAM-TOP PASS contract=%s off=0x%05x stored=0x%08x read=0x%08x "
            "exp=0x%08x alias=%s",
            _SRAM_TOP_CONTRACT,
            KM_SRAM_TOP,
            data,
            top.value,
            data,
            ",".join(f"0x{a:05x}:0x{r.value:08x}/0x{d:08x}" for a, d, r in cells[1:]),
        )
        return [res[0], res[1], res[2], res[3], top]

    def _grade_walk(
        self,
        seed: int,
        walk: _Walk,
        size: list[kp.PokeResult],
        unmapped: list[tuple[Cell, kp.PokeResult]],
        clean: list[kp.PokeResult],
        rd1: list[dict],
        share_wr: list[tuple[str, int, kp.PokeResult, kp.PokeResult]],
    ) -> None:
        # Controls: the clean in-map reads show both bits at 0, and the in-map
        # eFuse reads answer OKAY, so a 0 bit and an OKAY can be seen.
        ctl_clean = [r for r in clean if not (r.known and r.clean and (r.slv, r.dec) == (0, 0))]
        self._fail(
            "CHK-XBAR",
            [
                f"clean in-map control op {r.index} slv={r.slv} dec={r.dec} clean={int(r.clean)}"
                for r in ctl_clean
            ],
        )
        self.logger.info(
            "CTRL-XBAR-CLEAN mbx_status=%s drbg_status=%s rom0=%s sram0=%s (slv=0 dec=0)",
            *(f"0x{r.value:08x}" for r in clean),
        )
        efw_ok = [d for d in rd1 if d["km_cls"] == "OKAY"]
        if not efw_ok:
            self._fail("CHK-XBAR-EFUSE", ["no in-map eFuse read answered OKAY (control)"])

        problems: dict[str, list[str]] = {
            "CHK-XBAR": [],
            "CHK-XBAR-RSV": [],
            "CHK-XBAR-EFUSE": [],
            "CHK-XBAR-HIADDR": [],
            "CHK-XBAR-SIZE": [],
            "CHK-XBAR-SHARE-ZERO": [],
        }
        passes: dict[str, list[str]] = {k: [] for k in problems}
        share_zero_wins = {_short(k) for k in _SHARE_ZERO_KEYS}
        first_last_clean = 0
        first_last_logged = 0
        vrom_graded = {"rd": 0, "wr": 0}
        for cell, res in walk.cells + unmapped:
            d = cell.d
            rd_txt = f"0x{res.value:08x}" if res.known else "X"
            tag = f"win={cell.win} off=0x{cell.addr:05x} kind={cell.kind} dir={d}"
            if cell.chk == "INFO":
                first_last_logged += 1
                graded = cell.win in share_zero_wins
                self.logger.info(
                    "INFO-XBAR-UNSTATED %s rd=%s slv=%d dec=%d%s",
                    tag,
                    rd_txt,
                    res.slv,
                    res.dec,
                    " chk=CHK-XBAR-SHARE-ZERO" if graded else "",
                )
                if graded:
                    line = f"contract={_SHARE_ZERO_CONTRACT} {tag} rd={rd_txt} exp=0x00000000"
                    if res.known and res.value == 0:
                        passes["CHK-XBAR-SHARE-ZERO"].append(f"seed={seed} {line}")
                    else:
                        problems["CHK-XBAR-SHARE-ZERO"].append(line)
                continue
            want = _EXP_BITS[cell.resp]
            if d == "rd" and cell.rdata is not None:
                got_ok = res.known and res.clean and (res.slv, res.dec) == want
                got_ok = got_ok and res.value == cell.rdata
            else:
                # The response is graded; read data no golden states (a word with
                # no reset, such as a KPV word or a token register) may be unknown.
                got_ok = res.flags_known and res.clean and (res.slv, res.dec) == want
            line = f"{tag} rd={rd_txt} slv={res.slv} dec={res.dec} pre_clean={int(res.clean)}"
            if cell.control:
                self.logger.info("INFO-XBAR %s control=1 match=%d", line, int(got_ok))
                continue
            chk = "CHK-XBAR-SIZE" if cell.chk == "SIZE" else cell.chk
            exp = f"expected {cell.resp}" + (
                f" data=0x{cell.rdata:08x}" if d == "rd" and cell.rdata is not None else ""
            )
            if got_ok:
                if chk == "CHK-XBAR-SIZE":
                    first_last_clean += 1
                if cell.win == "vrom":
                    vrom_graded[d] += 1
                passes[chk].append(f"seed={seed} {line}")
            else:
                problems[chk].append(f"{line} ({exp})")

        # Size boundaries: 0x3FFC, 0x8000, 0xFFFC reads and the 0xFFFC store
        # are clean; the 0x4000 read next to them shows an error bit (control).
        rom_top, rom_next, sram_st, sram_lo, sram_hi = size
        for name, r in (
            ("rom_top", rom_top),
            ("sram_hi_store", sram_st),
            ("sram_lo", sram_lo),
            ("sram_hi", sram_hi),
        ):
            if not (r.known and r.clean and (r.slv, r.dec) == (0, 0)):
                problems["CHK-XBAR-SIZE"].append(
                    f"{name} slv={r.slv} dec={r.dec} pre_clean={int(r.clean)} (expected clean)"
                )
        if not (rom_next.clean and rom_next.dec == 1):
            problems["CHK-XBAR-SIZE"].append(
                f"control: the read at 0x{KM_RSV_ROM_GROWTH:x} showed slv={rom_next.slv} "
                f"dec={rom_next.dec}; the leaf cannot show an error bit next to the ROM top"
            )
        self.logger.info(
            "CTRL-XBAR win=reserved_4000 off=0x%05x kind=first dir=rd rd=0x%08x slv=%d dec=%d "
            "control=1",
            KM_RSV_ROM_GROWTH,
            rom_next.value,
            rom_next.slv,
            rom_next.dec,
        )
        for d, name in (("rd", "load"), ("wr", "store")):
            if not vrom_graded[d]:
                problems["CHK-XBAR-RSV"].append(f"no VROM {name} cell answered DECERR")
        for key, data, wr, rd, aw, w in share_wr:
            base = _ROW[key]["base"]
            rd_txt = f"0x{rd.value:08x}" if rd.known else "X"
            aw_txt = ",".join(f"0x{a:08x}" for a in aw) or "none"
            wd_txt = ",".join(f"0x{d:08x}" for d, _s in w) or "none"
            ws_txt = ",".join(f"0x{s:x}" for _d, s in w) or "none"
            line = (
                f"contract={_SHARE_ZERO_CONTRACT} win={_short(key)} off=0x{base:05x} "
                f"kind=after_write wrote=0x{data:08x} wr_slv={wr.slv} wr_dec={wr.dec} "
                f"aw_port={_KEY_PORT[key]} aw_hs={len(aw)} aw_addr={aw_txt} "
                f"w_hs={len(w)} w_data={wd_txt} w_strb={ws_txt} "
                f"rd={rd_txt} rd_slv={rd.slv} rd_dec={rd.dec} exp=0x00000000"
            )
            wr_ok = wr.known and wr.clean and (wr.slv, wr.dec) == (0, 0)
            # A word store of the drawn data: one W beat with all four strobes.
            landed = len(aw) == 1 and (aw[0] & 0xFFF) == (base & 0xFFF) and w == [(data, WORD_STRB)]
            if wr_ok and landed and rd.known and rd.value == 0:
                passes["CHK-XBAR-SHARE-ZERO"].append(f"seed={seed} {line}")
            else:
                problems["CHK-XBAR-SHARE-ZERO"].append(line)
        n_share = len(passes["CHK-XBAR-SHARE-ZERO"]) + len(problems["CHK-XBAR-SHARE-ZERO"])
        if n_share != 2 * len(_SHARE_ZERO_KEYS):
            problems["CHK-XBAR-SHARE-ZERO"].append(
                f"{n_share} key-window first-word reads, expected {2 * len(_SHARE_ZERO_KEYS)}"
            )
        for chk in problems:
            self._fail(chk, problems[chk])
            if not passes[chk]:
                self._fail(chk, ["no graded cell"])
            if chk == "CHK-XBAR-SIZE":
                self.logger.info(
                    "CHK-XBAR-SIZE PASS rom_top=clean rom_next=dec(control) sram_lo=clean "
                    "sram_hi=clean sram_hi_store=clean first_last_clean=%d first_last_logged=%d",
                    first_last_clean,
                    first_last_logged,
                )
                continue
            for p in passes[chk]:
                self.logger.info("%s PASS %s", chk, p)

    # --- steps 9 and 12: KM read against host read ---------------------------

    def _rd_draws(self, rng: SepSeededRng, tm: int) -> list[tuple[str, int, int, int]]:
        """(map, KM address, SEP address, field mask) of the read draws."""
        fp = self.fp
        rl = SepEfuseImage.field(fp.read_locked)
        wl = SepEfuseImage.field(fp.write_locked)
        shadow = [
            0,
            N_SHADOW_WORDS - 1,
            rl.word + rng.randrange(rl.n_words),
            wl.word + rng.randrange(wl.n_words),
        ]
        n_fixed = len(shadow) + len(_CTRL_STATUS_REGS) + len(_TOKEN_STATUS_REGS)
        shadow += [rng.randrange(N_SHADOW_WORDS) for _ in range(N_RD_DRAWS - n_fixed)]
        out = [("map", KM_EFUSE_MAP + 4 * w, SHADOW_BASE + 4 * w, WORD_MASK) for w in shadow]
        for reg in _CTRL_STATUS_REGS:
            sep = EFUSE_INTERFACE_CTRL.addr(reg)
            out.append(
                ("ctrl", KM_EFUSE_MAP + sep - SHADOW_BASE, sep, EFUSE_INTERFACE_CTRL.mask(reg))
            )
        for reg in _TOKEN_STATUS_REGS:
            sep = EFUSE_MMR.addr(reg)
            out.append(("token", KM_EFUSE_MAP + sep - SHADOW_BASE, sep, _mmr_mask(reg)))
        rng.shuffle(out)
        for k, (m, km, sep, mask) in enumerate(out):
            self._draw(
                f"efw_rd.tm{tm}.{k}", f"map={m} km=0x{km:05x} host=0x{sep:08x} mask=0x{mask:08x}"
            )
        return out

    async def _efw_reads(
        self, rng: SepSeededRng, model: SepEfuseImage, *, tm: int, bus: bool
    ) -> list[dict]:
        draws = self._rd_draws(rng, tm)
        host1: list[tuple[int, str]] = []
        host2: list[tuple[int, str]] = []
        marks: list[int] = []
        seen: list[int] = []
        mon = cocotb.start_soon(self._efuse_ar_monitor(seen)) if bus else None

        async def on_sync(k: int) -> None:
            if k > 0:
                host2.append(await self._host(SepAxiOp.READ, draws[k - 1][2]))
            host1.append(await self._host(SepAxiOp.READ, draws[k][2]))
            marks.append(len(seen))
            return None

        ops: list[kp.PokeOp] = []
        for _m, km, _sep, _mask in draws:
            ops += [kp.sync(), kp.rd(km)]
        res = await self._run(ops, on_sync=on_sync, allow_unknown=True)
        host2.append(await self._host(SepAxiOp.READ, draws[-1][2]))
        if mon is not None:
            await ClockCycles(cocotb.top.clk_i, 4)
            if hasattr(mon, "cancel"):
                mon.cancel()
            else:
                mon.kill()
        marks.append(len(seen))
        rl = SepEfuseImage.field(self.fp.read_locked)
        out = []
        for k, (m, km, sep, mask) in enumerate(draws):
            word = (km - KM_EFUSE_MAP) // 4
            r = res[2 * k + 1]
            out.append(
                {
                    "k": k,
                    "map": m,
                    "km": km,
                    "sep": sep,
                    "mask": mask,
                    "km_data": r.value,
                    "km_known": r.known,
                    "km_clean": r.clean,
                    "km_cls": _km_class(r),
                    "h1": host1[k],
                    "h2": host2[k],
                    "locked": m == "map" and rl.word <= word < rl.word + rl.n_words,
                    "staged": model.words[word] if m == "map" else None,
                    "model": model.shadow_word(word) if m == "map" else None,
                    "bus": seen[marks[k] : marks[k + 1]] if bus else None,
                }
            )
        return out

    async def _efuse_ar_monitor(self, sink: list[int], ch: str = "ar") -> None:
        """Addresses of the handshakes on channel ``ch`` of ``efuse_req_o`` (KM-BUS).

        A clock with VALID or READY unknown counts in ``mon_xz`` and is no handshake.
        """
        dut = cocotb.top
        valid = getattr(dut, f"km_efuse_{ch}_valid_o")
        ready = getattr(dut, f"km_efuse_{ch}_ready_o")
        addr = getattr(dut, f"km_efuse_{ch}_addr_o")
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            v, r = self._known(valid), self._known(ready)
            if v and r:
                sink.append(self.rd(addr))

    async def _key_aw_monitor(self, sink: list[tuple[int, int]]) -> None:
        """``(port, address)`` of each AW handshake on the five key-path ports (KM-BUS).

        A clock with VALID or READY unknown counts in ``mon_xz`` and is no handshake.
        """
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            hs = self._known(dut.km_key_aw_valid_o) & self._known(dut.km_key_aw_ready_o)
            if hs:
                addrs = self.rd(dut.km_key_aw_addr_o)
                sink += [
                    (p, (addrs >> (32 * p)) & WORD_MASK)
                    for p in range(len(_KEY_PORT))
                    if (hs >> p) & 1
                ]

    async def _key_w_monitor(self, sink: list[tuple[int, int, int]]) -> None:
        """``(port, data, strobe)`` of each W handshake on the five key-path ports (KM-BUS).

        A clock with VALID or READY unknown counts in ``mon_xz`` and is no handshake.
        Data and strobe are read only in the lane of the port that handshakes.
        """
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            hs = self._known(dut.km_key_w_valid_o) & self._known(dut.km_key_w_ready_o)
            for p in range(len(_KEY_PORT)):
                if (hs >> p) & 1:
                    data = self.rd(dut.km_key_w_data_o, WORD_MASK << (32 * p)) >> (32 * p)
                    strb = self.rd(dut.km_key_w_strb_o, WORD_STRB << (4 * p)) >> (4 * p)
                    sink.append((p, data, strb))

    def _known(self, sig) -> int:
        """``sig`` as int; an unknown bit counts one clock in ``mon_xz`` and reads 0."""
        try:
            return self.rd(sig)
        except AssertionError:
            self.mon_xz += 1
            return 0

    def _xz_problems(self) -> list[str]:
        if self.mon_xz:
            return [f"{self.mon_xz} monitor clocks read an unknown VALID, READY or request tap"]
        return []

    def _grade_forward(self, seed: int, fwd: dict) -> None:
        """CHK-XBAR-EFUSE: each graded eFuse-gap access reaches efuse_req_o."""
        problems = [
            f"efuse_req_o {ch} offsets {[hex(a) for a in fwd['gap_' + ch]]} != "
            f"replayed offsets {[hex(a) for a in fwd['exp_' + ch]]}"
            for ch in ("ar", "aw")
            if fwd["gap_" + ch] != fwd["exp_" + ch]
        ]
        if fwd["gap_ops"] == 0:
            problems.append("no graded eFuse-gap access")
        if fwd["gap_answered"] != fwd["gap_ops"]:
            problems.append(
                f"{fwd['gap_answered']} of {fwd['gap_ops']} replayed eFuse-gap accesses "
                "got the response of their walk cell"
            )
        self._fail("CHK-XBAR-EFUSE", problems + self._xz_problems())
        self.logger.info(
            "CHK-XBAR-EFUSE PASS seed=%d forward=all gap_ops=%d gap_answered=%d "
            "efuse_req_ar=%d efuse_req_aw=%d xz_cycles=%d",
            seed,
            fwd["gap_ops"],
            fwd["gap_answered"],
            len(fwd["gap_ar"]),
            len(fwd["gap_aw"]),
            self.mon_xz,
        )

    def _grade_efw_rd(
        self,
        seed: int,
        draws: list[dict],
        *,
        tm: int,
        tm_seen: int,
        tm_first_boot: int | None = None,
    ) -> None:
        chk = "CHK-EFW-RD-TM" if tm else "CHK-EFW-RD"
        fp = self.fp
        rl = SepEfuseImage.field(fp.read_locked)
        locked_words = set(range(rl.word, rl.word + rl.n_words))
        problems: list[str] = []
        if tm_seen != tm:
            problems.append(f"secure_tm_o={tm_seen} in this boot, expected {tm}")
        if tm and tm_first_boot != 0:
            problems.append(f"control: secure_tm_o={tm_first_boot} in the first boot, expected 0")
        equal = stable = eq_staged = locked_staged = locked_reads = locked_deny = 0
        maps = set()
        for d in draws:
            mask = d["mask"]
            kd, (h1d, h1c), (h2d, h2c) = d["km_data"], d["h1"], d["h2"]
            maps.add(d["map"])
            w = (d["km"] - KM_EFUSE_MAP) // 4 if d["map"] == "map" else -1
            line = (
                f"k={d['k']} map={d['map']} km=0x{d['km']:05x} km_rd={_wh(w, kd)} "
                f"km_cls={d['km_cls']} host_rd={_wh(w, h1d)}/{_wh(w, h2d)} host_cls={h1c}/{h2c} "
                f"mask=0x{mask:08x}"
            )
            self.logger.info("%s draw %s", "LOG-EFW-RD-TM" if tm else "LOG-EFW-RD", line)
            if (h1d & mask, h1c) != (h2d & mask, h2c):
                problems.append(f"control: the two host reads differ: {line}")
            else:
                stable += 1
            if not (d["km_known"] and d["km_clean"]) or d["km_cls"] == "BOTH":
                problems.append(f"KM result unknown, not cleared or both bits: {line}")
            elif (kd & mask, d["km_cls"]) == (h1d & mask, h1c):
                equal += 1
            else:
                problems.append(f"KM read differs from the host read: {line}")
            if d["map"] != "map":
                continue
            word = (d["km"] - KM_EFUSE_MAP) // 4
            if word in locked_words:
                locked_reads += 1
                # otp_fuse_controller.adoc:117-120: a read the read lock blocks
                # completes with SLVERR and read data 0xBADCAB1E.
                if (d["km_cls"], kd) == ("SLVERR", DENY_DATA_MARKER):
                    locked_deny += 1
                else:
                    problems.append(
                        f"KM read of read-locked word {word} is not SLVERR with "
                        f"0x{DENY_DATA_MARKER:08x}: {line}"
                    )
                if d["staged"] in (kd, h1d, h2d):
                    locked_staged += 1
                    problems.append(f"the read-locked word {word} returned its staged word: {line}")
            elif h1d == d["model"]:
                # Both boots: the sense completes before the strap is sampled,
                # and in secure test mode register reads keep their normal
                # access controls (test_mode.adoc, "Protection While Active").
                eq_staged += 1
            else:
                problems.append(
                    f"host read of shadow word {word} is not the staged model "
                    f"{_wh(word, d['model'])}: {line}"
                )
        if len(maps) != 3:
            problems.append(f"draws cover maps {sorted(maps)}, not all three")
        if eq_staged == 0:
            problems.append("no shadow draw returned its staged word; the lock check cannot fail")
        if locked_reads == 0:
            problems.append("no draw read the read-locked field; the SLVERR check cannot fail")
        self._fail(chk, problems)
        if tm:
            self.logger.info(
                "CHK-EFW-RD-TM PASS draws=%d equal=%d host_stable=%d host_eq_staged=%d "
                "locked_field=%s locked_reads=%d locked_slverr_badcab=%d "
                "locked_words_staged_seen=%d tm=1",
                len(draws),
                equal,
                stable,
                eq_staged,
                fp.read_locked,
                locked_reads,
                locked_deny,
                locked_staged,
            )
        else:
            self.logger.info(
                "CHK-EFW-RD PASS seed=%d draws=%d equal=%d maps=%d host_stable=%d "
                "host_eq_staged=%d locked_field=%s locked_reads=%d locked_slverr_badcab=%d "
                "locked_words_staged_seen=%d tm=0",
                seed,
                len(draws),
                equal,
                len(maps),
                stable,
                eq_staged,
                fp.read_locked,
                locked_reads,
                locked_deny,
                locked_staged,
            )

    def _grade_remap(self, draws: list[dict]) -> None:
        problems: list[str] = []
        uppers: set[int] = set()
        for d in draws:
            bus = d["bus"]
            if len(bus) != 1:
                problems.append(
                    f"k={d['k']} km=0x{d['km']:05x}: {len(bus)} efuse_req_o read handshakes, "
                    "expected 1"
                )
                continue
            addr = bus[0]
            if addr & KM_EFUSE_LOW != d["km"] & KM_EFUSE_LOW:
                problems.append(
                    f"k={d['k']} km=0x{d['km']:05x}: efuse_req_o addr 0x{addr:08x} low12 "
                    f"0x{addr & KM_EFUSE_LOW:03x} != 0x{d['km'] & KM_EFUSE_LOW:03x}"
                )
            uppers.add(addr >> KM_EFUSE_LOW_BITS)
        if len(uppers) > 1:
            problems.append(f"efuse_req_o bits [31:12] take {len(uppers)} values: {sorted(uppers)}")
        self._fail("CHK-REMAP-BUS", problems + self._xz_problems())
        base = next(iter(uppers)) << KM_EFUSE_LOW_BITS
        self.logger.info(
            "CHK-REMAP-BUS PASS draws=%d low12=ok base_constant=1 base=0x%08x xz_cycles=%d",
            len(draws),
            base,
            self.mon_xz,
        )
        # OTP_EFUSE_REMAP_BASE is the address of the eFuse controller
        # (hw/ip/key_manager/doc/architecture.adoc:68-69, :85-86); the SEP map places
        # the eFuse shadow map, interface controller and MMR in the one 4 KiB page
        # at 0x1093_0000 (hw/sys/sep/regs/sep.rdl:104, sep_efuse_wrap.rdl:20-22).
        exp = SHADOW_BASE & ~KM_EFUSE_LOW
        self._fail(
            "CHK-REMAP-BASE",
            [] if base == exp else [f"efuse_req_o bits [31:12] 0x{base:08x} != 0x{exp:08x}"],
        )
        self.logger.info("CHK-REMAP-BASE PASS base=0x%08x exp=0x%08x", base, exp)

    # --- steps 10, 11 and 13: programs ----------------------------------------

    @staticmethod
    def _prog_addr(tgt: FuseTarget) -> int:
        return _place(tgt.address, PC_ADDR_LSB, PC_ADDR_MASK)

    @staticmethod
    def _read_addr(tgt: FuseTarget) -> int:
        return _place(_word_bit_addr(tgt), RC_ADDR_LSB, RC_ADDR_MASK)

    def _km_prog_ops(self, tgt: FuseTarget, mode: str) -> list[kp.PokeOp]:
        """KM program ops. ``mode``: "allow", "deny" or "tm"."""
        km = self._km
        pw = PC_ENABLE | PC_DATA
        ops = [
            kp.wr(km(R_STATUS), ST_REQ_ERR_CLR),
            kp.rd(km(R_STATUS)),
            kp.wr(km(R_READ), 0),
            kp.rd(km(R_PROG)),
            kp.wr(km(R_PADDR), self._prog_addr(tgt)),
            kp.wr(km(R_PROG), pw),
        ]
        ops += [
            kp.wr(km(R_PROG), pw | PC_GO, raw=mode == "allow"),
        ]
        if mode == "allow":
            # Looks for program_busy = 1 after the go; busy_seen is logged only.
            ops.append(kp.poll(km(R_PROG), PC_BUSY, PC_BUSY, BUSY_RISE_LOADS, raw=True))
            ops.append(kp.poll(km(R_PROG), PC_BUSY | PC_DONE, PC_DONE, PROG_POLL_LOADS))
        elif mode == "deny":
            ops.append(kp.poll(km(R_STATUS), ST_REQ_ERR, ST_REQ_ERR, PROG_POLL_LOADS))
            ops.append(kp.poll(km(R_PROG), PC_BUSY, 0, PROG_POLL_LOADS))
        else:
            # A fixed interval: the condition never holds, so the poll makes
            # exactly TM_POLL_READS loads. EFUSE_PROGRAM_ADDR (RW) is read back
            # after the go and its wait, before the other path touches it.
            ops.append(kp.poll(km(R_PROG), 0, 1, TM_POLL_READS))
            ops.append(kp.rd(km(R_PADDR)))
        ops += [kp.rd(km(R_PROG)), kp.rd(km(R_STATUS))]
        if mode != "allow":
            # A refused or blocked program leaves the sticky efuse_req_error set;
            # clear it so a later command is not blocked. An allowed program
            # keeps it for the read after the OTP readback.
            ops.append(kp.wr(km(R_STATUS), ST_REQ_ERR_CLR))
        return ops

    async def _km_program(self, tgt: FuseTarget, mode: str) -> dict:
        res = await self._run(self._km_prog_ops(tgt, mode))
        polls = [r for r in res if r.op.code == kp.OP_POLL]
        tail = res[-2:] if mode == "allow" else res[-3:-1]
        pc, st = tail[0].value, tail[1].value
        busy_seen = 0
        if mode == "allow":
            busy_seen = _bit(polls[0].data[0], PC_BUSY)
            waited = (polls[1].data[0] & (PC_BUSY | PC_DONE)) == PC_DONE
        elif mode == "deny":
            waited = bool(polls[0].data[0] & ST_REQ_ERR) and not polls[1].data[0] & PC_BUSY
        else:
            waited = polls[0].data[1] == TM_POLL_READS
        echo = res[-4].value if mode == "tm" else None
        return {
            "path": "km",
            "echo": echo,
            "req_err_before": _bit(res[1].value, ST_REQ_ERR),
            "done_before": _bit(res[3].value, PC_DONE),
            "done": _bit(pc, PC_DONE),
            "status": _bit(pc, PC_STATUS),
            "program_enable": _bit(pc, PC_ENABLE),
            "efuse_data": _bit(pc, PC_DATA),
            "busy": _bit(pc, PC_BUSY),
            "busy_seen": busy_seen,
            "req_err": _bit(st, ST_REQ_ERR),
            "waited": waited,
        }

    async def _host_program(self, tgt: FuseTarget, mode: str) -> dict:
        pw = PC_ENABLE | PC_DATA
        await self._hw(R_STATUS, ST_REQ_ERR_CLR)
        req_before = _bit(await self._hr(R_STATUS), ST_REQ_ERR)
        await self._hw(R_READ, 0)
        done_before = _bit(await self._hr(R_PROG), PC_DONE)
        await self._hw(R_PADDR, self._prog_addr(tgt))
        await self._hw(R_PROG, pw)
        await self._hw(R_PROG, pw | PC_GO)
        echo = None
        waited = False
        busy_seen = 0
        if mode == "tm":
            for _ in range(TM_POLL_READS):
                await self._hr(R_PROG)
            waited = True
            echo = await self._hr(R_PADDR)
        else:
            for _ in range(HOST_POLL_READS):
                pc = await self._hr(R_PROG)
                st = await self._hr(R_STATUS)
                busy, done, err = _bit(pc, PC_BUSY), _bit(pc, PC_DONE), _bit(st, ST_REQ_ERR)
                busy_seen |= busy
                if mode == "allow" and not busy and done:
                    waited = True
                    break
                if mode == "deny" and not busy and err:
                    waited = True
                    break
        pc = await self._hr(R_PROG)
        st = await self._hr(R_STATUS)
        if mode != "allow":
            await self._hw(R_STATUS, ST_REQ_ERR_CLR)
        return {
            "path": "host",
            "echo": echo,
            "busy_seen": busy_seen,
            "req_err_before": req_before,
            "done_before": done_before,
            "done": _bit(pc, PC_DONE),
            "status": _bit(pc, PC_STATUS),
            "program_enable": _bit(pc, PC_ENABLE),
            "efuse_data": _bit(pc, PC_DATA),
            "busy": _bit(pc, PC_BUSY),
            "req_err": _bit(st, ST_REQ_ERR),
            "waited": waited,
        }

    async def _host_otp_read(self, tgt: FuseTarget, *, need_done: bool = True) -> dict:
        """Host OTP read of the word that holds ``tgt``.

        read_done is set when a read has completed and is cleared when the next
        efuse_read_go is accepted; a refused request leaves it set
        (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:127``), so read_done can be
        the value of an earlier read. ``rd_cmds`` counts the
        READ commands at the word's bit address on the fuse command tap
        ``efuse_shim_command_req_o`` from the go write on. With ``need_done``
        the bounded wait ends at read_busy = 0 and read_done = 1 with at least
        one such command, so the data is the result of this go. Without
        ``need_done`` it ends at read_busy = 0 and ``rd_cmds`` is logged. ``addr``
        is EFUSE_READ_ADDR read back after the go. ``req_err_before`` is
        efuse_req_error read right before the go and ``read_enable`` is the bit read
        back after it.
        """
        rw = RC_ENABLE
        addr = _word_bit_addr(tgt)
        mon = SepShimCmdMonitor().start()
        try:
            await self._hw(R_PROG, 0)
            await self._hw(R_RADDR, self._read_addr(tgt))
            await self._hw(R_READ, rw)
            req_before = _bit(await self._hr(R_STATUS), ST_REQ_ERR)
            mark = mon.mark()
            await self._hw(R_READ, rw | RC_GO)
            rc = 0
            waited = False
            for _ in range(HOST_POLL_READS):
                rc = await self._hr(R_READ)
                fresh = bool(mon.reads_since(mark, address=addr))
                if not rc & RC_BUSY and (not need_done or (rc & RC_DONE and fresh)):
                    waited = True
                    break
            data, rcls = await self._host(SepAxiOp.READ, EFUSE_INTERFACE_CTRL.addr(R_RDATA))
            rd_cmds = len(mon.reads_since(mark, address=addr))
            raddr = await self._hr(R_RADDR)
            await self._hw(R_READ, 0)
        finally:
            await mon.stop()
        return {
            "word": data,
            "rcls": rcls,
            "done": _bit(rc, RC_DONE),
            "status": _bit(rc, RC_STATUS),
            "waited": waited,
            "req_err_before": req_before,
            "read_enable": _bit(rc, RC_ENABLE),
            "rd_cmds": rd_cmds,
            "addr": (raddr & RC_ADDR_MASK) >> RC_ADDR_LSB,
        }

    async def _km_otp_read(self, tgt: FuseTarget) -> dict:
        """KM OTP read of the word that holds ``tgt``; fields as in ``_host_otp_read``."""
        km = self._km
        rw = RC_ENABLE
        res = await self._run(
            [
                kp.wr(km(R_PROG), 0),
                kp.wr(km(R_RADDR), self._read_addr(tgt)),
                kp.wr(km(R_READ), rw),
                kp.rd(km(R_STATUS)),
                kp.wr(km(R_READ), rw | RC_GO),
                kp.poll(km(R_READ), RC_BUSY, 0, PROG_POLL_LOADS),
                kp.rd(km(R_READ)),
                kp.rd(km(R_RDATA)),
                kp.rd(km(R_RADDR)),
                kp.wr(km(R_READ), 0),
            ]
        )
        rc = res[6].value
        rd = res[7]
        okay = rd.clean and (rd.slv, rd.dec) == (0, 0)
        return {
            "word": rd.value,
            "rcls": "OKAY" if okay else f"slv={rd.slv},dec={rd.dec}",
            "done": _bit(rc, RC_DONE),
            "status": _bit(rc, RC_STATUS),
            "waited": not res[5].data[0] & RC_BUSY,
            "req_err_before": _bit(res[3].value, ST_REQ_ERR),
            "read_enable": _bit(rc, RC_ENABLE),
            "addr": (res[8].value & RC_ADDR_MASK) >> RC_ADDR_LSB,
        }

    def _order(self, rng: SepSeededRng, name: str) -> tuple[str, str]:
        order = ("km", "host") if rng.getrandbits(1) == 0 else ("host", "km")
        self._draw(name, ",".join(order))
        return order

    async def _path_status(self, path: str) -> tuple[int, int]:
        """EFUSE_PROGRAM_CTRL and EFUSE_INTERFACE_CTRL_STATUS read through ``path``."""
        if path == "km":
            res = await self._run([kp.rd(self._km(R_PROG)), kp.rd(self._km(R_STATUS))])
            return res[0].value, res[1].value
        return await self._hr(R_PROG), await self._hr(R_STATUS)

    async def _program_pair(self, rng: SepSeededRng, fp: KmFusePlan) -> dict:
        km_t, host_t = fp.targets["km_spare"], fp.targets["host_spare"]
        out: dict = {}
        dut = cocotb.top
        rd_req: list[int] = []
        pg_req: list[int] = []
        mons = self._req_monitors(rd_req, pg_req, [], [])
        order = self._order(rng, "prog.order")
        try:
            for path in order:
                tgt = km_t if path == "km" else host_t
                pg_mark, rd_mark = len(pg_req), len(rd_req)
                r = await (
                    self._km_program(tgt, "allow")
                    if path == "km"
                    else self._host_program(tgt, "allow")
                )
                r["otp"] = await self._host_otp_read(tgt)
                r["land_reads"] = 1
                if path == order[1]:
                    # The second program starts with program_done 1 from the
                    # first. An accepted go clears it, and a refused request
                    # leaves it set and updates program_status
                    # (hw/ip/efuse/regs/efuse_interface_ctrl.rdl:90), so done
                    # alone does not show that this program ran. The target bit
                    # set in OTP shows that it completed; the path status is
                    # then read again. efuse_req_error is cleared before each
                    # program, so it belongs to this program. The OTP landing
                    # and efuse_req_error grade this program, so its
                    # program_done and program_status are logged.
                    while (
                        not (r["otp"]["word"] >> tgt.bit) & 1 and r["land_reads"] < OTP_LAND_READS
                    ):
                        r["otp"] = await self._host_otp_read(tgt)
                        r["land_reads"] += 1
                    pc, st = await self._path_status(path)
                    r["done_first_read"] = r["done"]
                    r["status"], r["req_err"] = _bit(pc, PC_STATUS), _bit(st, ST_REQ_ERR)
                    r["done"] = _bit(pc, PC_DONE)
                # The KM path also issues one read go through the KM, so its
                # control counts a KM read go.
                r["km_read"] = await self._km_otp_read(tgt) if path == "km" else None
                r["read_goes"] = r["land_reads"] + int(path == "km")
                await ClockCycles(dut.clk_i, 4)
                r["prog_reqs"] = len(pg_req) - pg_mark
                r["read_reqs"] = len(rd_req) - rd_mark
                r["levels"] = tuple(
                    self.rd(sig)
                    for sig in (
                        dut.efuse_program_done_o,
                        dut.efuse_program_busy_o,
                        dut.efuse_read_done_o,
                        dut.efuse_read_busy_o,
                    )
                )
                out[path] = r
        finally:
            self._stop_tasks(mons)
        # Control of CHK-EFW-TM: with secure_tm_o = 0 a program go triggers a
        # program and a read go a read to efuse (efuse_interface_ctrl.adoc,
        # efuse_program_go, efuse_read_go), so each go raises one request. Each
        # start completes (architecture.adoc:455-457), so after the goes done
        # is 1 and busy is 0 on both interfaces.
        tm = self.rd(dut.secure_tm_o)
        for path in ("km", "host"):
            r = out[path]
            km_read = r["km_read"]
            self._ctrl(
                "EFW-TM",
                tm == 0
                and r["prog_reqs"] == 1
                and r["read_reqs"] == r["read_goes"]
                and r["levels"] == (1, 0, 1, 0)
                and (km_read is None or km_read["waited"]),
                f"path={path} prog_goes=1 prog_reqs={r['prog_reqs']} "
                f"read_goes={r['read_goes']} km_read_goes={int(km_read is not None)} "
                f"read_reqs={r['read_reqs']} prog_done={r['levels'][0]} "
                f"prog_busy={r['levels'][1]} read_done={r['levels'][2]} "
                f"read_busy={r['levels'][3]} secure_tm={tm}"
                + ("" if km_read is None else f" km_read_word=0x{km_read['word']:08x}"),
            )
            r["ctrl_seen"] = 1
        problems: list[str] = []
        for path, tgt in (("km", km_t), ("host", host_t)):
            r = out[path]
            staged = fp.words[tgt.address // WORD_BITS]
            want = staged | (1 << tgt.bit)
            otp = r["otp"]
            r["otp_bit"] = (otp["word"] >> tgt.bit) & 1
            r["otp_word_eq"] = int(otp["word"] == want)
            # program_done and program_status reset to 0x0
            # (efuse_interface_ctrl.adoc, EFUSE_PROGRAM_CTRL) at the cold reset
            # that starts this boot (otp_fuse_controller.adoc: SEP released from
            # chiplet_cold_reset), and no program runs between that reset and
            # this pair. The first program of the pair therefore starts from the
            # reset values, and its done and status belong to it. The second
            # program follows a program that set them, and a refused go leaves
            # program_done set (hw/ip/efuse/regs/efuse_interface_ctrl.rdl:90).
            # Its OTP landing and its efuse_req_error, cleared before its go and
            # read after its bit landed in OTP, grade it, so its done and status
            # are logged, not graded.
            r["fresh"] = int(path == order[0])
            line = (
                f"path={path} spare={tgt.field} word={tgt.word} bit={tgt.bit} "
                f"done_before={r['done_before']} done={r['done']} status={r['status']} "
                f"req_err_before={r['req_err_before']} req_err={r['req_err']} "
                f"otp_word=0x{otp['word']:08x} staged=0x{staged:08x} otp_bit={r['otp_bit']} "
                f"otp_word_eq={r['otp_word_eq']} rd_cmds={otp['rd_cmds']} "
                f"busy_seen={r['busy_seen']} "
                f"land_reads={r['land_reads']} done_status_graded={r['fresh']}"
                + ("" if r["fresh"] else " reason=prior_program")
            )
            r["line"] = line
            bad = []
            done_bad = []
            if r["req_err_before"]:
                bad.append("efuse_req_error read 1 after its clear (control)")
            if not r["waited"]:
                bad.append("the bounded wait for the program ran out")
            if not otp["waited"]:
                bad.append("no OTP read completed with a READ command since its go")
            if r["fresh"] and r["done_before"] != 0:
                done_bad.append("program_done read 1 before the first program since the reset")
            if r["fresh"] and r["done"] != 1:
                done_bad.append("program_done != 1")
            if r["fresh"] and r["status"] != 0:
                done_bad.append("program_status is 1")
            # program_done and program_status are graded on the first program
            # of the pair, on either path; the other host fields are the twin
            # (control=1).
            problems += [f"{b}: {line}" for b in done_bad]
            if r["req_err"] != 0:
                bad.append("efuse_req_error is 1")
            if not r["otp_word_eq"]:
                bad.append(f"OTP word != staged + target bit 0x{want:08x}")
            if path == "km":
                problems += [f"{b}: {line}" for b in bad]
            else:
                self.logger.info(
                    "INFO-EFW-PROG %s control=1 match=%d", line, int(not bad and not done_bad)
                )
        # efuse_req_error belongs to each program (see above); program_done
        # and program_status only to the first one.
        keys = ("req_err",)
        second = out[order[1]]
        tgt2 = km_t if order[1] == "km" else host_t
        if not (second["otp"]["word"] >> tgt2.bit) & 1:
            # The efuse_req_error of the second program is read only after its
            # bit landed; a bit that never lands leaves nothing to compare.
            problems.append(
                f"the bounded wait for the {order[1]} program bit ran out after "
                f"{second['land_reads']} OTP reads: {second['line']}"
            )
        km_tuple = tuple(out["km"][k] for k in keys)
        host_tuple = tuple(out["host"][k] for k in keys)
        if km_tuple != host_tuple:
            problems.append(f"KM tuple {km_tuple} != host tuple {host_tuple}")
        self._fail("CHK-EFW-PROG", problems)
        first = out[order[0]]
        self.logger.info(
            "CHK-EFW-PROG PASS %s host_tuple_equal=1 tuple_fields=%s done_graded_path=%s "
            "done_graded_before=%d done_graded_after=%d status_graded_value=%d",
            out["km"]["line"],
            ",".join(keys),
            order[0],
            first["done_before"],
            first["done"],
            first["status"],
        )
        return out

    async def _deny_pair(self, rng: SepSeededRng, fp: KmFusePlan, prog: dict) -> None:
        tgt = fp.targets["denied"]
        want_addr = self._prog_addr(tgt)
        # The legs share EFUSE_PROGRAM_ADDR. The host sets it to a value other than
        # the target before each leg, so the host readback after the leg shows the
        # address write of that leg.
        sentinel = _place(tgt.address ^ 1, PC_ADDR_LSB, PC_ADDR_MASK)
        out: dict = {}
        for path in self._order(rng, "deny.order"):
            await self._hw(R_PADDR, sentinel)
            r = await (
                self._km_program(tgt, "deny") if path == "km" else self._host_program(tgt, "deny")
            )
            r["addr_rb"] = await self._hr(R_PADDR)
            r["otp"] = await self._host_otp_read(tgt)
            out[path] = r
        spare = {}
        for key in ("km_spare", "host_spare"):
            s = fp.targets[key]
            spare[key] = await self._host_otp_read(s)
            want = fp.words[s.address // WORD_BITS] | (1 << s.bit)
            spare[key]["want"] = want
            spare[key]["eq"] = int(spare[key]["word"] == want)
        staged = fp.words[tgt.address // WORD_BITS]
        problems: list[str] = []
        for path in ("km", "host"):
            r = out[path]
            # A refused program changes no fuse, so the whole OTP word of the
            # target equals the staged word, not only the target bit.
            r["eq"] = int(r["otp"]["word"] == staged)
            sw = tgt.address // WORD_BITS
            line = (
                f"path={path} field={tgt.field} word={tgt.word} bit={tgt.bit} "
                f"req_err_before={r['req_err_before']} req_err={r['req_err']} "
                f"done={r['done']} status={r['status']} otp_word={_wh(sw, r['otp']['word'])} "
                f"staged={_wh(sw, staged)} otp_word_eq={r['eq']} rd_cmds={r['otp']['rd_cmds']} "
                f"program_addr_rb=0x{r['addr_rb']:08x} sentinel=0x{sentinel:08x}"
            )
            r["line"] = line
            if r["addr_rb"] != want_addr:
                problems.append(
                    f"EFUSE_PROGRAM_ADDR read by the host after the {path} leg "
                    f"!= the target 0x{want_addr:08x}: {line}"
                )
            bad = []
            if r["req_err_before"]:
                bad.append("efuse_req_error read 1 after its clear (control)")
            if not r["waited"]:
                bad.append("the bounded wait for the refusal ran out")
            if not r["otp"]["waited"]:
                bad.append("no OTP read completed with a READ command since its go")
            if r["req_err"] != 1:
                bad.append("efuse_req_error != 1")
            if not r["eq"]:
                bad.append("the OTP word of the write-locked target != the staged word")
            if path == "km":
                problems += [f"{b}: {line}" for b in bad]
            else:
                self.logger.info("INFO-EFW-DENY %s control=1 match=%d", line, int(not bad))
        if any(not v["eq"] or not v["waited"] for v in spare.values()):
            problems.append(
                "control: a spare OTP word of the unlocked programs != staged + its bit: "
                + ", ".join(
                    f"{k}=0x{v['word']:08x} (want 0x{v['want']:08x} rd_cmds={v['rd_cmds']})"
                    for k, v in spare.items()
                )
            )
        km_r = (out["km"]["req_err"], out["km"]["otp"]["word"])
        host_r = (out["host"]["req_err"], out["host"]["otp"]["word"])
        if km_r != host_r:
            problems.append(f"KM result {km_r} != host result {host_r}")
        self._fail("CHK-EFW-DENY", problems)
        self.logger.info(
            "CHK-EFW-DENY PASS %s spare_word_control=1 host_equal=1", out["km"]["line"]
        )

    async def _rise_monitor(self, sig, sink: list[int]) -> None:
        """Clock index of each 0 to 1 edge of the 1-bit tap ``sig`` (unknown: ``mon_xz``)."""
        clk = cocotb.top.clk_i
        n = prev = 0
        while True:
            await RisingEdge(clk)
            await ReadOnly()
            n += 1
            cur = int(bool(self._known(sig)))
            if cur and not prev:
                sink.append(n)
            prev = cur

    def _req_monitors(
        self, rd_req: list[int], pg_req: list[int], rd_done: list[int], pg_done: list[int]
    ) -> list:
        """Rise monitors of the read and program request valids and done outputs."""
        dut = cocotb.top
        return [
            cocotb.start_soon(self._rise_monitor(sig, sink))
            for sig, sink in (
                (dut.efuse_read_cmd_req_valid_o, rd_req),
                (dut.efuse_program_cmd_req_valid_o, pg_req),
                (dut.efuse_read_done_o, rd_done),
                (dut.efuse_program_done_o, pg_done),
            )
        ]

    @staticmethod
    def _stop_tasks(tasks: list) -> None:
        for task in tasks:
            if hasattr(task, "cancel"):
                task.cancel()
            else:
                task.kill()

    async def _tm_path_goes(self, path: str, tgt: FuseTarget, trace: dict, aw: list[int]) -> dict:
        """One program go, then one read go, through ``path``.

        Request valids and done outputs of the read and program interfaces,
        the fuse commands at efuse_shim_command_req_o and the KM write
        handshakes on efuse_req_o are counted from the program go on.
        """
        dut = cocotb.top
        rd_req: list[int] = []
        pg_req: list[int] = []
        rd_done: list[int] = []
        pg_done: list[int] = []
        mons = [
            cocotb.start_soon(self._efuse_ar_monitor(aw, "aw")),
            *self._req_monitors(rd_req, pg_req, rd_done, pg_done),
        ]
        shim = SepShimCmdMonitor().start()
        self._wr_trace = trace
        try:
            shim_mark = shim.mark()
            prog_done_before = self.rd(dut.efuse_program_done_o)
            r = await (
                self._km_program(tgt, "tm") if path == "km" else self._host_program(tgt, "tm")
            )
            await ClockCycles(dut.clk_i, 4)
            r["prog_done_rises"] = len(pg_done)
            r["prog_done_tap_before"] = prog_done_before
            r["prog_done_tap"] = self.rd(dut.efuse_program_done_o)
            r["prog_busy_tap"] = self.rd(dut.efuse_program_busy_o)
            r["shim_cmds"] = len(shim.commands_since(shim_mark))
            rdd_mark, shim_mark = len(rd_done), shim.mark()
            read_done_before = self.rd(dut.efuse_read_done_o)
            otp = await (
                self._km_otp_read(tgt)
                if path == "km"
                else self._host_otp_read(tgt, need_done=False)
            )
            await ClockCycles(dut.clk_i, 4)
            otp["shim_cmds"] = len(shim.commands_since(shim_mark))
            otp["done_rises"] = len(rd_done) - rdd_mark
            otp["done_tap_before"] = read_done_before
            otp["done_tap"] = self.rd(dut.efuse_read_done_o)
            otp["busy_tap"] = self.rd(dut.efuse_read_busy_o)
            r["prog_reqs"] = len(pg_req)
            r["read_reqs"] = len(rd_req)
            r["otp"] = otp
        finally:
            await shim.stop()
            self._wr_trace = None
            self._stop_tasks(mons)
        return r

    async def _tm_program_pair(
        self, rng: SepSeededRng, fp: KmFusePlan, model: SepEfuseImage
    ) -> dict:
        """The secure test goes of both paths, each path after a cold reset of its own.

        The first path runs in the boot that the caller started; the second
        path runs after a further cold reset with the strap held. So no start
        runs on either interface between a cold reset and the goes of a path.
        """
        out: dict = {"trace": {"km": [], "host": []}, "aw": []}
        order = self._order(rng, "tm.order")
        out["order"] = order
        for path in order:
            if path == order[1]:
                close_graded_window(self.logger)
                out["path_reset_tm"] = await self._cold_reset_strap1(model)
                await self._km_boot()
                open_graded_window(TEST, self.logger)
            tgt = fp.targets["tm_km_spare" if path == "km" else "tm_host_spare"]
            out[path] = await self._tm_path_goes(path, tgt, out["trace"], out["aw"])
        for path in ("km", "host"):
            r = out[path]
            # program_status, the done and busy levels at the taps and the read
            # word are graded in CHK-EFW-TM, and the read done and status in
            # CHK-EFW-TM-READ-STATUS (efuse_interface_ctrl.rdl:115).
            # efuse_req_error is stated for lock refusals only
            # (efuse_interface_ctrl.rdl:24), so it is logged.
            self.logger.info(
                "INFO-EFW-TM-TUPLE path=%s done_before=%d done=%d req_err=%d busy=%d "
                "read_done=%d read_status=%d read_word=0x%08x read_cmds=%s "
                "chk=CHK-EFW-TM,CHK-EFW-TM-READ-STATUS",
                path,
                r["done_before"],
                r["done"],
                r["req_err"],
                r["busy"],
                r["otp"]["done"],
                r["otp"]["status"],
                r["otp"]["word"],
                r["otp"].get("rd_cmds", "na"),
            )
        return out

    def _grade_tm_read_status(self, tm_res: dict, prog: dict) -> None:
        """Grade read_done and read_status of the secure test read go of each path.

        A blocked read request is refused: it issues no command and completes
        at once with read_done 1 and read_status 1 (efuse_interface_ctrl.rdl:115;
        architecture.adoc:455-457). The control is the boot-one reads of the
        same paths, which issue their command and complete with read_status 0
        (efuse_interface_ctrl.rdl:133, 0: No Error).
        """
        ctrl = {p: prog[p]["otp"] for p in ("km", "host")}
        ctrl["km_via_km"] = prog["km"]["km_read"]
        self._ctrl(
            "EFW-TM-READ-STATUS",
            all((c["done"], c["status"]) == (1, 0) for c in ctrl.values()),
            " ".join(
                f"{name}_read_done={c['done']} {name}_read_status={c['status']}"
                for name, c in ctrl.items()
            ),
        )
        problems = [
            f"path={p}: secure test read go left read_done={tm_res[p]['otp']['done']} "
            f"read_status={tm_res[p]['otp']['status']}, expected 1 and 1"
            for p in ("km", "host")
            if (tm_res[p]["otp"]["done"], tm_res[p]["otp"]["status"]) != (1, 1)
        ]
        self._fail("CHK-EFW-TM-READ-STATUS", problems)
        self.logger.info(
            "CHK-EFW-TM-READ-STATUS PASS read_done=%d,%d read_status=%d,%d ctrl_read_status=0",
            tm_res["km"]["otp"]["done"],
            tm_res["host"]["otp"]["done"],
            tm_res["km"]["otp"]["status"],
            tm_res["host"]["otp"]["status"],
        )

    async def _grade_tm_shadow(
        self, fp: KmFusePlan, model: SepEfuseImage, tm_res: dict, prog: dict, tm: int
    ) -> None:
        problems: list[str] = []
        if tm != 1:
            problems.append(f"secure_tm_o={tm} after the strap-held cold reset")
        if tm_res["path_reset_tm"] != 1:
            problems.append(
                f"secure_tm_o={tm_res['path_reset_tm']} after the strap-held cold reset "
                f"before the {tm_res['order'][1]} path goes"
            )
        trace, aw = tm_res["trace"], tm_res["aw"]
        # Every KM write of this boot leaves the KM on efuse_req_o with bits
        # [11:0] of its KM offset (architecture.adoc, Architecture; index.adoc, Memory Map;
        # memory_map.adoc: the three maps are Forwarded), in order.
        km_low = [a & KM_EFUSE_LOW for a, _ in trace["km"]]
        aw_low = [a & KM_EFUSE_LOW for a in aw]
        if km_low != aw_low:
            problems.append(
                f"KM eFuse writes {[hex(a) for a in km_low]} != efuse_req_o write handshakes "
                f"{[hex(a) for a in aw_low]}"
            )
        # The window applies the same access filtering as a SEP host access, so
        # each KM write answers as the same host write.
        km_cls = [c for _, c in trace["km"]]
        host_cls = [c for _, c in trace["host"]]
        if km_cls != host_cls:
            problems.append(f"KM write responses {km_cls} != host write responses {host_cls}")
        echo = {}
        for path in ("km", "host"):
            tgt = fp.targets["tm_km_spare" if path == "km" else "tm_host_spare"]
            word = tm_res[path]["echo"]
            echo[path] = int((word & PC_ADDR_MASK) >> PC_ADDR_LSB == tgt.address)
            self.logger.info(
                "INFO-LOG-EFW-TM echo path=%s program_addr=0x%08x efuse_addr_echo=%d",
                path,
                word,
                echo[path],
            )
        # efuse_addr is RW (efuse_interface_ctrl.adoc, EFUSE_PROGRAM_ADDR), and
        # no secure test protection covers EFUSE_PROGRAM_ADDR (test_mode.adoc,
        # "Protection While Active"), so each path reads back its written address.
        if (echo["km"], echo["host"]) != (1, 1):
            problems.append(
                "efuse_addr read back after the program go and its wait is not the "
                "written address: "
                f"km echo={echo['km']} host echo={echo['host']}"
            )
        for path in ("km", "host"):
            r = tm_res[path]
            if not r["otp"]["waited"]:
                problems.append(f"path={path}: the bounded wait for read_busy=0 ran out")
            if r["req_err_before"]:
                problems.append(f"path={path}: efuse_req_error read 1 after its clear (control)")
            # A pending efuse_req_error masks program_enable and read_enable, and a
            # go with its enable or efuse_data at 0 is refused with the same done and
            # status (efuse_interface_ctrl.rdl:76, :102, :115, :139). With none of
            # these present, secure test mode is what refuses each go.
            if r["otp"]["req_err_before"]:
                problems.append(
                    f"path={path}: efuse_req_error read 1 before the read go, after its clear"
                )
            for src, name in (
                (r["otp"], "read_enable"),
                (r, "program_enable"),
                (r, "efuse_data"),
            ):
                if src[name] != 1:
                    problems.append(f"path={path}: {name} read back 0 after the go")
        # In secure test mode no fuse command is issued, and read and program
        # starts complete without issuing a command (architecture.adoc:455-457);
        # a blocked read returns all-zero data (architecture.adoc:465-467).
        # CTRL-EFW-TM shows that the same goes raise one request each with
        # secure_tm_o = 0, and the staged word is not 0, so a read that issued
        # its request would load other data.
        if not all(prog[p]["ctrl_seen"] for p in ("km", "host")):
            problems.append("control: CTRL-EFW-TM was not seen in boot one")
        # Each start completes (architecture.adoc:455-457). done is set when the
        # operation has completed and resets to 0 (efuse_interface_ctrl.adoc,
        # EFUSE_READ_CTRL read_done, EFUSE_PROGRAM_CTRL program_done). The goes
        # of each path follow a cold reset of their own, and no start runs on
        # either interface between that reset and the goes, so each go starts
        # with done = 0 and gives a done rise. After each go the interface taps
        # read done = 1 and busy = 0. A target address that differs from the
        # address register reset value shows by its readback that the write landed.
        for path in ("km", "host"):
            tgt = fp.targets["tm_km_spare" if path == "km" else "tm_host_spare"]
            r = tm_res[path]
            otp = r["otp"]
            rd_addr = _word_bit_addr(tgt)
            if rd_addr == RC_ADDR_RESET or tgt.address == PC_ADDR_RESET:
                problems.append(
                    f"path={path}: target address 0x{tgt.address:x} equals the address "
                    "register reset value"
                )
            if otp["addr"] != rd_addr:
                problems.append(
                    f"path={path}: EFUSE_READ_ADDR read back after the read go is "
                    f"0x{otp['addr']:x}, expected 0x{rd_addr:x}"
                )
            for kind, rises, before, done, busy in (
                (
                    "read",
                    otp["done_rises"],
                    otp["done_tap_before"],
                    otp["done_tap"],
                    otp["busy_tap"],
                ),
                (
                    "program",
                    r["prog_done_rises"],
                    r["prog_done_tap_before"],
                    r["prog_done_tap"],
                    r["prog_busy_tap"],
                ),
            ):
                if (done, busy) != (1, 0):
                    problems.append(
                        f"path={path}: {kind} go left done={done} busy={busy}, "
                        "expected done=1 busy=0"
                    )
                if (before, min(rises, 1)) != (0, 1):
                    problems.append(
                        f"path={path}: {kind} go after the cold reset: done before "
                        f"the go {before}, done rise seen {min(rises, 1)}; expected 0 and 1"
                    )
        read_zero = 0
        for path in ("km", "host"):
            tgt = fp.targets["tm_km_spare" if path == "km" else "tm_host_spare"]
            staged = fp.words[tgt.address // WORD_BITS]
            r = tm_res[path]
            word = r["otp"]["word"]
            if r["read_reqs"] or r["prog_reqs"]:
                problems.append(
                    f"path={path}: {r['prog_reqs']} program and {r['read_reqs']} read requests "
                    "raised after the go in secure test mode, expected none"
                )
            if r["otp"]["shim_cmds"] or r["shim_cmds"]:
                problems.append(
                    f"path={path}: {r['shim_cmds']} program-window and "
                    f"{r['otp']['shim_cmds']} read-window fuse commands issued in secure "
                    "test mode, expected none"
                )
            # EFUSE_READ_RDATA is a readable register (efuse_interface_ctrl.rdl), so
            # its read answers OKAY with the test mode off; the blocked read keeps
            # that response.
            if r["otp"]["rcls"] != "OKAY":
                problems.append(
                    f"path={path}: the RDATA read in secure test mode answered "
                    f"{r['otp']['rcls']}, expected OKAY"
                )
            if word == 0 and staged != 0:
                read_zero += 1
            else:
                problems.append(
                    f"path={path}: blocked OTP read returned 0x{word:08x} (staged 0x{staged:08x}), "
                    "expected the default all-zero response"
                )
            # A blocked program start completes with an error
            # (architecture.adoc:455-457), and the status of a completed program
            # is in program_status, 1 = Error (efuse_interface_ctrl.rdl:96,
            # program_status). Each path reads EFUSE_PROGRAM_CTRL after its go.
            if r["status"] != 1:
                problems.append(
                    f"path={path}: program_status={r['status']} after the program go in "
                    "secure test mode, expected 1 (Error)"
                )
        # efuse_req_error is cleared before each program, so each path reads
        # its own.
        keys = ("req_err", "prog_reqs", "read_reqs", "prog_done_tap", "prog_busy_tap", "status")
        otp_keys = ("word", "rcls", "done_tap", "busy_tap")

        def _tuple(path: str) -> tuple:
            r = tm_res[path]
            return (*(r[k] for k in keys), *(r["otp"][k] for k in otp_keys))

        km_tuple, host_tuple = _tuple("km"), _tuple("host")
        if km_tuple != host_tuple:
            problems.append(f"KM ({', '.join(keys + otp_keys)}) {km_tuple} != host {host_tuple}")
        # ``model`` is the staged image with the boot-one program bits set. A
        # program blocked in secure test mode changes no fuse, so after the
        # fresh sense every target shadow word equals its model word, on the
        # frontdoor and at efuse_shadow_probe_o.
        shadow: dict[str, tuple[int, int, int]] = {}
        for key in ("tm_km_spare", "tm_host_spare", "km_spare", "host_spare"):
            tgt = fp.targets[key]
            idx = tgt.address // WORD_BITS
            front, _ = await self._host(SepAxiOp.READ, SHADOW_BASE + 4 * idx)
            probe = self._shadow_probe_word(idx)
            want = model.shadow_word(idx)
            shadow[key] = (front, probe, want)
            self.logger.info(
                "INFO-LOG-EFW-TM shadow %s %s[%d].%d frontdoor=0x%08x probe=0x%08x model=0x%08x",
                key,
                tgt.field,
                tgt.word,
                tgt.bit,
                front,
                probe,
                want,
            )

        def _eq(key: str) -> bool:
            front, probe, want = shadow[key]
            return front == want and probe == want

        for key, who in (("tm_km_spare", "KM"), ("tm_host_spare", "host")):
            if not _eq(key):
                front, probe, want = shadow[key]
                problems.append(
                    f"{who} target shadow word frontdoor=0x{front:08x} probe=0x{probe:08x} "
                    f"!= model 0x{want:08x}"
                )
        control_landed = 0
        for key in ("km_spare", "host_spare"):
            tgt = fp.targets[key]
            front, probe, want = shadow[key]
            if _eq(key) and (want >> tgt.bit) & 1:
                control_landed += 1
            else:
                problems.append(
                    f"control: boot-one {key} shadow word frontdoor=0x{front:08x} "
                    f"probe=0x{probe:08x} != model 0x{want:08x} (target bit set)"
                )
        if not all(prog[p]["otp_word_eq"] for p in ("km", "host")):
            problems.append(
                "control: a boot-one OTP word of a spare != staged + its bit: "
                + ", ".join(f"{p}=0x{prog[p]['otp']['word']:08x}" for p in ("km", "host"))
            )
        self._fail("CHK-EFW-TM", problems + self._xz_problems())
        self.logger.info(
            "CHK-EFW-TM PASS xz_cycles=%d km_host_equal=1 req_err=%d read_zero=%d read_reqs=%d,%d "
            "prog_reqs=%d,%d path_order=%s read_done_before=%d,%d prog_done_before=%d,%d "
            "read_done_rise=%d,%d prog_done_rise=%d,%d done_taps=1 busy_taps=0 "
            "read_addr_echo=1,1 prog_status=%d,%d prog_req_err_before=%d,%d "
            "read_req_err_before=%d,%d program_enable=%d,%d efuse_data=%d,%d read_enable=%d,%d "
            "shim_cmds=0 ctrl_seen=1 km_word_eq_model=1 "
            "host_word_eq_model=1 control_landed=%d path_reset_secure_tm=%d secure_tm=%d "
            "km_writes=%d "
            "efuse_req_aw=%d km_wr_resp_eq_host=1 efuse_addr_echo=%d,%d",
            self.mon_xz,
            km_tuple[0],
            read_zero,
            tm_res["km"]["read_reqs"],
            tm_res["host"]["read_reqs"],
            tm_res["km"]["prog_reqs"],
            tm_res["host"]["prog_reqs"],
            ",".join(tm_res["order"]),
            *(tm_res[p]["otp"]["done_tap_before"] for p in ("km", "host")),
            *(tm_res[p]["prog_done_tap_before"] for p in ("km", "host")),
            *(min(tm_res[p]["otp"]["done_rises"], 1) for p in ("km", "host")),
            *(min(tm_res[p]["prog_done_rises"], 1) for p in ("km", "host")),
            tm_res["km"]["status"],
            tm_res["host"]["status"],
            *(tm_res[p]["req_err_before"] for p in ("km", "host")),
            *(tm_res[p]["otp"]["req_err_before"] for p in ("km", "host")),
            *(tm_res[p]["program_enable"] for p in ("km", "host")),
            *(tm_res[p]["efuse_data"] for p in ("km", "host")),
            *(tm_res[p]["otp"]["read_enable"] for p in ("km", "host")),
            control_landed,
            tm_res["path_reset_tm"],
            tm,
            len(km_low),
            len(aw_low),
            echo["km"],
            echo["host"],
        )
        # The strap cells of cp_efw_program sample only on this pass label,
        # written inside the owner window.
        clk = cocotb.top.clk_i
        open_graded_window(TEST, self.logger)
        await RisingEdge(clk)
        set_km_efw_tm_pass(True, self.logger)
        await ClockCycles(clk, 2)
        set_km_efw_tm_pass(False, self.logger)
        await RisingEdge(clk)
        close_graded_window(self.logger)
