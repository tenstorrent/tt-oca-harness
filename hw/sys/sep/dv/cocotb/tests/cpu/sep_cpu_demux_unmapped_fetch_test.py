# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""CPU demux targets: an unmapped fetch gets DECERR, the LSU routes, ICCM is core-only.

The bench generates the code (``env/sep_rv32_asm``) and stages it before reset
release: the boot ROM holds a stub, the trap handler and the NMI handler
(backdoor write of the ROM macro); the ICCM holds the routine, the marker code
at a drawn word offset and the word W at a drawn data word (``tcm_load_i``);
the DCCM holds the known word K of the DCCM pair. The reset vector keeps its
default, the boot ROM base (cpu.adoc, Reset Vector), so the stub runs first. It
sets ``mtvec`` to the ROM trap handler and jumps to the ICCM routine. Before a
step that can trap, the routine writes its recovery address to ``mscratch``;
the handler logs ``mcause`` and ``mtval`` and resumes there. The routine logs
every value as a 32-bit store to the outbound mailbox; each marker store has
its own mailbox slot, so the bench finds it by address on the PR-LSU-XBAR tap
and bounds each window with two markers. A gate record opens the graded window
for steps 5, 7, 8 and the LSU pair of step 10 and closes it for every control leg.

Checks:
  CHK-IFU-DECERR     : the PR-IFU response to each fetch at an unmapped target
                       U is DECERR, with no PR-ROM or PR-SRAM request between the
                       fetch handshake and its response and no PR-IFU-XBAR
                       request outside the SRAM in the fetch window (cpu.adoc,
                       CPU: the IFU demux sends every address other than ROM and
                       SRAM to a DECERR responder). U is each of the three drawn
                       targets, the two fixed targets 0x1008_0000 (address bit
                       19) and 0x1E00_0000 (address bits 27:25), and the fixed
                       secure DMA register base, a mapped
                       crossbar target that the IFU demux does not reach
                       (fabric.adoc, SEP local fabric: the IFU demux answers
                       addresses outside the boot ROM and SEP SRAM with DECERR).
                       Control: the ROM fetches
                       (boot stub, trap handler) and the SRAM fetch of the
                       copied routine appear on those taps, the SRAM fetch also
                       on PR-IFU-XBAR.
  CHK-IFU-NEVER      : no request at U on PR-EXT or PR-OUT, and no PR-IFU-XBAR
                       request outside the SRAM, in the fetch window. Control:
                       the LSU read at 0x2000_0100 is on PR-EXT, the LSU store at
                       0x8000_0000 is on PR-OUT and the SRAM fetch of the copied
                       routine is on PR-IFU-XBAR.
  CHK-LSU-ROUTE      : the ROM load is on PR-LSU-ROM only and the SRAM load on
                       PR-LSU-XBAR only (cpu.adoc, CPU: the LSU demux).
  CHK-CORE-PATH-XBAR : the ICCM marker run, the DCCM pattern accesses and the
                       LSU load and store at the ICCM word raise no PR-XBAR-TCM
                       request (fabric.adoc, Fabric Topology). Control: the DMA
                       copy to the DCCM shows PR-XBAR-TCM requests.
  CHK-LSU-ICCM       : the LSU load at the ICCM word returns no W (a trap also
                       satisfies it) and the word still holds W after the LSU
                       store, read by a DMA copy to the SRAM (rom.adoc, ROM
                       Architecture: the load/store unit cannot access ICCM).
                       Control: the DCCM pair reads K, writes V2 and reads V2.
  CHK-IFU-TRAP       : each fetch at U traps once, with mcause 0x1 (instruction
                       access fault) and mtval U (VeeR EL2 PRM at
                       tt-Cores-VeeR-EL2@bff442536, ``docs/source/memory-map.md``
                       "Unmapped Addresses" ``:279-282``: a fetch with a bus
                       error is a precise instruction access fault; "Exception
                       Handling" ``:199``: a precise exception captures the
                       faulting address in mtval;
                       ``physical-memory-protection.md`` "Exceptions"
                       ``:99-101``: code 1).
                       Control: the IFU request at U is in the window.
  CHK-LSU-ICCM-CAUSE : the LSU load at the ICCM word traps once with mcause 0x5
                       (load access fault) and the LSU store once with mcause
                       0x7 (store access fault) (PRM at the same revision,
                       ``memory-map.md`` "Unmapped Addresses" ``:287``,
                       ``:306`` with footnote 4 ``:336``: loads and stores to
                       the ICCM range in the DCCM region fault; codes
                       ``physical-memory-protection.md`` "Exceptions"
                       ``:102-107``; ICCM and DCCM
                       share region 12, ``hw/sys/sep/doc/memory_map.adoc:42-44``).
                       Control: the DCCM pair reads K, writes V2 and reads V2.
  CHK-EXT-READ-NMI   : the LSU read at 0x2000_0100 raises exactly one NMI
                       between the EXT_B and EXT_E markers, with mcause
                       0xF000_0001 (load bus error) and mdseac 0x2000_0100
                       (the extension port answers DECERR: an unused port is
                       tied to DECERR, hw/sys/sep/doc/port_table.adoc
                       axi_extension_axi_resp_i, and the bench does so,
                       SEP_TB_ARCH.adoc "AXI Extension port responder"; NMI
                       mcause values, VeeR EL2 PRM linked from cpu.adoc).
                       Control: the read is on PR-EXT.
  CHK-LSU-ICCM-WE    : no ICCM write enable on PR-TCM during the LSU store.
                       Control: the DMA copy of an SRAM word to another ICCM
                       word shows the ICCM write enable.
  CHK-LSU-GAP-FAULT  : at each gap address G (the first and the last word of
                       each Reserved gap of the SEP EL2 CPU Resources region,
                       ``hw/sys/sep/regs/sep.rdl:161-167``,
                       ``hw/sys/sep/regs/include/sep_memory_map.rdl:77`` and
                       ``hw/sys/sep/regs/include/sep_cpu_logical.rdl:32-33``:
                       0xC006_0000, 0xC007_FFFC, 0xC008_8000, 0xCFFF_FFFC)
                       the LSU load traps once with mcause 0x5 (load access
                       fault) and then the LSU store traps once with mcause 0x7
                       (store access fault), each with mtval G, and no AR or AW
                       at the 8-byte word of G is on PR-LSU-XBAR, PR-EXT or
                       PR-OUT between the GB and GE markers of G (PRM at the
                       same revision, ``memory-map.md`` "Rules for Core-Local
                       Memory Accesses" ``:244-246``: a load/store to a region
                       that holds a DCCM/PIC sub-region faults when it is not
                       completely inside that sub-region; "Handling of Unmapped
                       Addresses" ``:284-288`` (load, core) and ``:304-307``
                       (store, core); "Exception Handling" ``:199``: mtval;
                       codes ``physical-memory-protection.md`` "Exceptions"
                       ``:102-107``). The base register holds G and the offset
                       is 0, so the core-local prediction from the base and
                       the final address agree. Control: the GB marker store
                       is one AW on PR-LSU-XBAR and one on PR-OUT inside the
                       window, and the extension-port read of step 6 is on
                       PR-EXT.
  CHK-IFU-ECC-RESP   : the routine stores two instructions to the SRAM word E
                       (``csrr t6, mscratch``; ``jalr x0, 0(t6)``) and writes the
                       EB marker; the bench then flips two drawn data bits of the
                       E macro word (``env/sep_mem_backdoor``), and the routine
                       jumps to E. The PR-IFU R beat of the fetch at E answers
                       SLVERR (``doc/integrator/src/smu-sep.adoc:110-115``,
                       ``hw/ip/memory_interface/README.adoc:241``: a
                       double-bit SRAM error answers SLVERR).
  CHK-IFU-ECC-TRAP   : that fetch traps once between the EB and EE markers, with
                       mcause 0x1 (instruction access fault) and mtval E (the
                       PRM cites of CHK-IFU-TRAP: a fetch with a bus error is a
                       precise instruction access fault).
  CTRL-IFU-ECC-INJECT: the E macro word holds ``sram_ecc_word`` of the two
                       instructions before the flip and that word with the two
                       bits flipped after it, and the flip precedes the first
                       PR-IFU request at E. A missing control fails the leaf.
  CTRL-IFU-ECC-QUIET : no SRAM access is in flight at the flip. From the EB
                       marker AW on PR-LSU-XBAR to the first PR-IFU request at E,
                       PR-SRAM shows no request or response, PR-IFU-XBAR no
                       request or response and PR-LSU-XBAR no request to the
                       SRAM, and the flip lies inside that window. The routine
                       and its spin run from the ICCM and use registers only;
                       the stores to E precede a fence before the EB marker. A
                       missing control fails the leaf.
  CTRL-CORE-PATH      : (control) the marker code logs the drawn marker value and
                       the DCCM patterns read back exact; a difference fails the
                       leaf as a failed precondition.

The routine first sets ``mrac`` as the SEP firmware start-up does
(``fw/startup/crt0.s``): every 256 MiB region side-effect except region 12
(ICCM, DCCM, PIC). The CSR number and the value are parsed from the first
``li t0`` and ``csrw <csr>, t0`` pair of ``_start`` in that file; the routine
reads the CSR back into a mailbox record, and a read-back that differs fails
the leaf (``CTRL-DEMUX-MRAC``). The gap addresses come from the generated
memory map; the leaf stops at import when one is outside the 256 MiB region of
the DCCM or when that region's ``mrac`` bits are not 0. The core then issues each store at its own size, so a 32-bit
register write reaches a register block with its own strobe and no zero-strobe
neighbour beat. ``INFO-DMA-CSR-WRITE`` logs the shape and BRESP of every LSU
write to the secure DMA registers. The CHK-EXT-READ-NMI line also lists every
NMI record of the run with the last marker before it.

The trap cause and value of an unmapped fetch and the cause of an ICCM data
access are graded. ``INFO-IFU-TRAP`` re-logs every trap record, which
``CHK-IFU-TRAP`` grades. ``INFO-LSU-ICCM`` re-logs the two trap causes, which
``CHK-LSU-ICCM-CAUSE`` grades, and the load value. When the load traps, the value holds
the bench preset; when it does not, ``CHK-LSU-ICCM`` grades it and the line names that check. ``INFO-LSU-ICCM-DMA-STATUS`` logs the SECURE_DMA ``STATUS`` of each copy, which
no check grades. Every expected value comes from the drawn plan and the staged images; no
expected value is read from the DUT.

``INFO-TRACE-TVAL`` logs, and does not grade, the trace port trap value. It pairs
each exception trap event of the trace monitor (``env/sep_cpu_trace_monitor.py``,
interrupt flag 0), in order, with the ``mtval`` record that the trap handler
stores for each synchronous trap, and logs per pair the trace ecause, the
exception and interrupt flags, the trace tval, the firmware ``mtval`` and
whether the two are equal. The extension-read NMI is a trace event with the
interrupt flag 1 and has no ``mtval`` record, so it is not paired. Not
graded: the VeeR EL2 PRM (``complex-ports.md``, delegated by cpu.adoc) names
``trace_rv_i_tval_ip`` only "Exception trap value", and port_table.adoc
describes ``sep_cpu_trace_o`` as "CPU trace output for debug"; no text states
that the port carries, for each exception trap, the value the core writes to
``mtval`` for the same trap, or what it carries for an interrupt.

cpu run mode (real core), ``+skip_fuse_sense``; Verilator and VCS.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time
from env.sep_decode_resp import sep_memory_map
from env.sep_fabric_common import RESP_DECERR, RESP_SLVERR
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_mbx_words import SepMbxWords
from env.sep_mem_backdoor import (
    SRAM_DATA_MASK,
    SRAM_WORD_BYTES,
    sram_array,
    sram_ecc_word,
)
from env.sep_rom_image import ROM_WORDS, SepRomImage
from env.sep_rv32_asm import (
    A0,
    A1,
    CSR_MCAUSE,
    CSR_MDEAU,
    CSR_MDSEAC,
    CSR_MEPC,
    CSR_MSCRATCH,
    CSR_MTVAL,
    CSR_MTVEC,
    FENCE,
    FENCE_I,
    GP,
    MRET,
    RA,
    S11,
    T0,
    T1,
    T2,
    T3,
    T5,
    T6,
    ZERO,
    Asm,
    addi,
    and_,
    csrr,
    csrw,
    jalr,
    lw,
    sw,
    xor_,
)
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock, sym
from seq_lib.sep_dma_ops import (
    CONTROL,
    OP_COPY,
    RANGE_BASE,
    RANGE_LIMIT,
    RANGE_VALID,
    SECURE_DMA,
    ST_ABORTED,
    ST_BUSY,
    ST_CHUNK_DONE,
    ST_CLEAN_W1C,
    ST_DIGEST_VALID,
    ST_DONE,
    ST_ERROR,
    STATUS,
    addr_cfg,
    control_word,
)

TEST = "sep_cpu_demux_unmapped_fetch_test"

ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")
ROM_BYTES = sym("SEP_BOOT_ROM_MEM_SIZE")
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_BYTES = sym("SEP_SRAM_MEM_SIZE")
ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
ICCM_BYTES = sym("SEP_ICCM_MEM_SIZE")
DCCM_BASE = sym("SEP_DCCM_MEM_BASE_ADDR")
DCCM_BYTES = sym("SEP_DCCM_MEM_SIZE")
if ROM_BYTES // 8 != ROM_WORDS:
    raise RuntimeError("the ROM image model and the memory map disagree on the ROM size")

_CPU_CTRL = RegBlock("SEP_CPU_CTRL")
_OUTF = RegBlock("OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_")
NMI_VEC_ADDR = _CPU_CTRL.addr("SEP_NMI_VEC")
MBX = _CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR") & _CPU_CTRL.mask("SMU_GLOBAL_BASE_ADDR")
# The mailbox address has bit 55 clear, so the SMU path delivers it non-secure.
FILTER_CFG_OPEN = (
    _OUTF.field_mask("FILTER_CONFIG", "read_allowed")
    | _OUTF.field_mask("FILTER_CONFIG", "write_allowed")
    | _OUTF.field_mask("FILTER_CONFIG", "entry_enabled")
    | _OUTF.field_mask("FILTER_CONFIG", "allow_ns")
    | _OUTF.field_mask("FILTER_CONFIG", "allow_burst")
    | (_OUTF.reset("FILTER_CONFIG") & _OUTF.field_mask("FILTER_CONFIG", "data_bus_width"))
)
FILTER_ENTRY = (
    ("START_ADDR", MBX),
    # END_ADDR holds a 4 KiB granule: bits 11:0 read as 1.
    ("END_ADDR", MBX + 0xFFF),
    ("FILTER_CONFIG", FILTER_CFG_OPEN),
)

# The unmapped fetch targets of the contract. Each is outside the boot ROM, the
# SRAM, the core wiring 0xC000_0000-0xCFFF_FFFF, the local alias
# 0xD000_0000-0xFFFF_FFFF and the console address.
U_SET = (
    0x1005_0000,
    0x1090_0000,
    0x10A0_0000,
    0x10C0_0000,
    0x1100_0000,
    0x2000_0100,
    0x4000_0000,
    0x0000_1000,
)
# The fixed fetch target after the drawn ones: the secure DMA register base,
# reached by the LSU, debug and external masters but not by the IFU demux.
U_DMA_CSR = sym("SECURE_DMA_REG_MAP_BASE_ADDR")
# Fixed unmapped fetch targets after the drawn ones: address bit 19 and address
# bits 27:25 set. Both are outside the boot ROM and the SRAM, so the IFU demux
# answers them with DECERR.
U_HI = (0x1008_0000, 0x1E00_0000)
EXT_ADDR = sym("SEP_EXTERNAL_REG_MAP_BASE_ADDR") + 0x100  # extension port read of step 6
NMI_LOAD_BUS_ERROR = 0xF000_0001
OUT_ADDR = MBX  # outbound port store of step 6 (the console address)
OUT_VAL = 0x5EC0_0006

# Mailbox slots (8 bytes each; offset 0 is the step-6 outbound store).
_SLOTS = (
    "GATE FAIL TRAP_CAUSE TRAP_VAL NMI NMI_ADDR ROMLD_B ROMLD_V ROMLD_E SRAMLD_B SRAMLD_V "
    "SRAMLD_E EXT_B EXT_E OUT_B OUT_E FB0 FE0 FB1 FE1 FB2 FE2 CORE_B MARKV CORE_M DCCMV CORE_E "
    "DMA1_B DMA_ST DMA1_E LSUL_B ILOAD LSUL_E LSUS_B LSUS_E DMA2_B IREAD DMA2_E DMA3_B DMA3_E "
    "PAIR_B PAIR0 PAIR1 PAIR_E DONE MRAC FB3 FE3 GB0 GE0 GB1 GE1 GB2 GE2 GB3 GE3 "
    "FB4 FE4 FB5 FE5 EB EE"
).split()
OFF = {name: 8 * (k + 1) for k, name in enumerate(_SLOTS)}
if max(OFF.values()) + 8 > 0x200:
    raise RuntimeError("mailbox slots run past the outbound filter window")

# Images.
ROM_HANDLER = ROM_BASE + 0x100
ROM_NMI = ROM_BASE + 0x180
SRAM_RT = SRAM_BASE + 0x100  # routine copied by LSU stores (step 4)
SRAM_A = SRAM_BASE + 0x200  # DMA source of the DCCM copy (step 9)
SRAM_R = SRAM_BASE + 0x208  # DMA destination of the ICCM readback (step 10)
SRAM_S = SRAM_BASE + 0x210  # DMA source of the ICCM write control (step 10)
SRAM_LD_LO = SRAM_BASE + 0x1000
SRAM_ECC = SRAM_BASE + 0x400  # fetch target E of the uncorrectable-error leg

CRT0 = Path(__file__).resolve().parents[3] / "fw" / "startup" / "crt0.s"


def _crt0_mrac(path: Path) -> tuple[int, int]:
    """(CSR number, value) of the first ``li t0, V`` / ``csrw C, t0`` pair of ``_start``.

    That pair is the VeeR EL2 ``mrac`` write of the SEP firmware start-up.
    """
    text = path.read_text()
    equ = {m[1]: int(m[2], 0) for m in re.finditer(r"^\s*\.equ\s+(\w+)\s*,\s*(\w+)", text, re.M)}
    body = text.split("_start:", 1)[1]
    m = re.search(r"^\s*li\s+t0\s*,\s*(\w+)\s*\n\s*csrw\s+(\w+)\s*,\s*t0\b", body, re.M)
    if m is None:
        raise RuntimeError(f"{path}: no li t0 / csrw t0 pair in _start")
    csr = equ.get(m[2])
    if csr is None:
        csr = int(m[2], 0)
    return csr, int(m[1], 0)


# VeeR EL2 mrac (region access control) as fw/startup/crt0.s writes it.
CSR_MRAC, MRAC_SEP = _crt0_mrac(CRT0)

# mcause exception codes (VeeR EL2 PRM at tt-Cores-VeeR-EL2@bff442536,
# docs/source/physical-memory-protection.md "Exceptions" :99-107).
MCAUSE_FETCH_FAULT = 0x1
MCAUSE_LOAD_FAULT = 0x5
MCAUSE_STORE_FAULT = 0x7

# The first and the last word of each Reserved row of the CPU Resources table.
GAP_ADDRS = tuple(
    a
    for r in sep_memory_map.VIEWS["sep-cpu-resources"]["rows"]
    if r["kind"] == "reserved"
    for a in (r["base"], r["end"] - 3)
)
_REGION = DCCM_BASE >> 28
if len(GAP_ADDRS) != 4 or any(a >> 28 != _REGION for a in GAP_ADDRS):
    raise RuntimeError(
        f"gap addresses {[hex(a) for a in GAP_ADDRS]}: expected two Reserved rows in the "
        f"256 MiB region of the DCCM (0x{_REGION:x})"
    )
if (MRAC_SEP >> (2 * _REGION)) & 3:
    raise RuntimeError(f"mrac 0x{MRAC_SEP:08x} marks region 0x{_REGION:x} cacheable or side-effect")

# Environment choices (logged).
DMA_POLL = 4_000  # STATUS reads per DMA copy
NMI_WAIT = 200  # spin iterations after the extension-port read
DONE_BOUND = 400_000  # clk_i cycles from the boot to the done record
ECC_WAIT = 400  # spin iterations between the EB marker and the jump to E
PROGRESS = 20_000  # clk_i cycles between progress lines


class _Plan:
    """Seed-drawn stimulus in the contract draw order."""

    def __init__(self, rng: SepSeededRng) -> None:
        self.u = rng.sample(list(U_SET), 3)
        self.mark_off = 4 * rng.randrange(0x8000 // 4, 0x10000 // 4)
        self.mark_val = rng.getrandbits(32)
        self.dccm_offs = [4 * x for x in rng.sample(range(0x1000 // 4, 0x10000 // 4), 4)]
        self.pattern = [rng.getrandbits(32) for _ in self.dccm_offs]
        self.w_val = 1 + rng.randrange(0xFFFF_FFFF)
        self.v_val = rng.getrandbits(32)
        if self.v_val == self.w_val:
            self.v_val ^= 1
        # Placement of the control words (bench choices, drawn after the
        # contract dimensions).
        self.w_off = 4 * rng.randrange(0x20000 // 4, 0x30000 // 4)
        self.iccm_d2_off = 4 * rng.randrange(0x30000 // 4, ICCM_BYTES // 4)
        self.dccm_d1_off = 4 * rng.randrange(0x10000 // 4, 0x18000 // 4)
        self.k_off = 4 * rng.randrange(0x18000 // 4, DCCM_BYTES // 4)
        self.k_val = rng.getrandbits(32)
        self.v2_val = self.k_val ^ (1 + rng.randrange(0xFFFF_FFFF))
        self.rom_ld = ROM_BASE + 8 * rng.randrange(64, ROM_WORDS)
        self.sram_ld = SRAM_LD_LO + 4 * rng.randrange((SRAM_BASE + SRAM_BYTES - SRAM_LD_LO) // 4)
        self.sram_ld_val = rng.getrandbits(32)
        self.sram_a_val = rng.getrandbits(32)
        self.sram_s_val = rng.getrandbits(32)
        # The two data bits the bench flips in the macro word at E.
        self.ecc_bits = sorted(rng.sample(range(SRAM_DATA_MASK.bit_length()), 2))

    @property
    def fetches(self) -> list[int]:
        """The drawn unmapped targets, the fixed U_HI targets, then the secure DMA register base."""
        return [*self.u, *U_HI, U_DMA_CSR]

    @property
    def ecc_insns(self) -> tuple[int, int]:
        """The two instructions at E: resume at the recovery address in ``mscratch``."""
        return csrr(T6, CSR_MSCRATCH), jalr(ZERO, T6, 0)

    @property
    def iccm_w(self) -> int:
        return ICCM_BASE + self.w_off

    @property
    def iccm_d2(self) -> int:
        return ICCM_BASE + self.iccm_d2_off

    @property
    def dccm_d1(self) -> int:
        return DCCM_BASE + self.dccm_d1_off

    @property
    def dccm_k(self) -> int:
        return DCCM_BASE + self.k_off


def _mark(a: Asm, name: str) -> None:
    a.op(FENCE, sw(ZERO, GP, OFF[name]), FENCE)


def _gate(a: Asm, on: int) -> None:
    a.op(FENCE, addi(T3, ZERO, on), sw(T3, GP, OFF["GATE"]), FENCE)


def _store_const(a: Asm, addr: int, val: int) -> None:
    a.li(T1, addr).li(T2, val).op(sw(T2, T1, 0))


def _fail_if_ne(a: Asm, addr: int, exp: int, mask: int, code: int, tag: str) -> None:
    """Read ``addr``; go to the fail path when ``(read ^ exp) & mask`` is non-zero."""
    a.li(T1, addr).op(lw(A0, T1, 0), addi(A1, A0, 0)).li(T2, exp).li(T3, mask)
    a.op(xor_(A0, A0, T2), and_(A0, A0, T3)).br("beq", A0, ZERO, f"ok_{tag}")
    a.op(sw(A1, GP, OFF["FAIL"] + 4))
    a.li(T0, code).op(sw(T0, GP, OFF["FAIL"]), FENCE).j("halt")
    a.label(f"ok_{tag}")


def _dma_status_bits(status: int) -> str:
    """The six SECURE_DMA ``STATUS`` bits of one copy, in register order."""
    bits = (
        ("BUSY", ST_BUSY),
        ("DONE", ST_DONE),
        ("ABORTED", ST_ABORTED),
        ("ERROR", ST_ERROR),
        ("SHA2_DIGEST_VALID", ST_DIGEST_VALID),
        ("CHUNK_DONE", ST_CHUNK_DONE),
    )
    return ",".join(f"{n}={int(bool(status & m))}" for n, m in bits)


def _dma_copy(a: Asm, src: int, dst: int, tag: str, code: int) -> None:
    """One 4-byte secure DMA copy, polled to DONE, ERROR or ABORTED; logs STATUS.

    A poll that expires with none of the three bits set writes fail marker
    ``code`` with the last STATUS and stops the routine.
    """
    _store_const(a, STATUS, ST_CLEAN_W1C)
    for reg, val in (
        ("SRC_ADDR_LO", src),
        ("SRC_ADDR_HI", 0),
        ("DST_ADDR_LO", dst),
        ("DST_ADDR_HI", 0),
        ("TOTAL_DATA_SIZE", 4),
        ("CHUNK_DATA_SIZE", 4),
        ("TRANSFER_WIDTH", 2),
        ("SRC_CONFIG", addr_cfg(True, False)),
        ("DST_CONFIG", addr_cfg(True, False)),
    ):
        _store_const(a, SECURE_DMA.addr(reg), val)
    a.op(FENCE)
    _store_const(a, CONTROL, control_word(opcode=OP_COPY, initial=1, go=1))
    a.li(T1, STATUS).li(T2, DMA_POLL).li(T3, ST_DONE | ST_ERROR | ST_ABORTED)
    a.label(f"dma_{tag}").op(lw(A0, T1, 0), and_(A1, A0, T3)).br("bne", A1, ZERO, f"dmax_{tag}")
    a.op(addi(T2, T2, -1)).br("bne", T2, ZERO, f"dma_{tag}")
    a.op(sw(A0, GP, OFF["FAIL"] + 4))
    a.li(T0, code).op(sw(T0, GP, OFF["FAIL"]), FENCE).j("halt")
    a.label(f"dmax_{tag}").op(sw(A0, GP, OFF["DMA_ST"]), FENCE)


def build_rom() -> SepRomImage:
    """Boot stub, trap handler and NMI handler; every other word 0."""
    img = SepRomImage(fill=0)
    stub = Asm(ROM_BASE)
    stub.li(T0, ROM_HANDLER).op(csrw(CSR_MTVEC, T0)).li(T0, ICCM_BASE).op(jalr(ZERO, T0, 0))
    h = Asm(ROM_HANDLER)
    h.op(csrr(T6, CSR_MCAUSE), sw(T6, GP, OFF["TRAP_CAUSE"]))
    h.op(csrr(T6, CSR_MTVAL), sw(T6, GP, OFF["TRAP_VAL"]), FENCE, addi(S11, S11, 1))
    h.op(csrr(T6, CSR_MSCRATCH), csrw(CSR_MEPC, T6), MRET)
    n = Asm(ROM_NMI)
    n.op(csrr(T6, CSR_MCAUSE), sw(T6, GP, OFF["NMI"]), csrr(T6, CSR_MDSEAC))
    n.op(sw(T6, GP, OFF["NMI_ADDR"]), FENCE, csrw(CSR_MDEAU, ZERO), MRET)
    for asm in (stub, h, n):
        img.place_insns(asm.base - ROM_BASE, asm.words())
    if stub.nbytes > ROM_HANDLER - ROM_BASE or h.nbytes > ROM_NMI - ROM_HANDLER:
        raise RuntimeError("ROM images overlap")
    return img


def build_marker(p: _Plan) -> Asm:
    a = Asm(ICCM_BASE + p.mark_off)
    a.li(T5, p.mark_val).op(sw(T5, GP, OFF["MARKV"]), FENCE, jalr(ZERO, RA, 0))
    return a


def build_main(p: _Plan) -> Asm:
    a = Asm(ICCM_BASE)
    a.li(T0, MRAC_SEP).op(csrw(CSR_MRAC, T0))
    a.li(GP, MBX).op(addi(S11, ZERO, 0))
    _store_const(a, NMI_VEC_ADDR, ROM_NMI)
    # Step 3: the outbound filter entry and the DMA range, each read back.
    for reg, val in FILTER_ENTRY:
        _store_const(a, _OUTF.addr(reg), val & 0xFFFF_FFFF)
        _store_const(a, _OUTF.addr(reg) + 4, val >> 32)
    a.op(FENCE)
    for reg, val in FILTER_ENTRY:
        m = _OUTF.mask(reg)
        _fail_if_ne(a, _OUTF.addr(reg), val, m & 0xFFFF_FFFF, 0x100 | len(a.labels), f"{reg}_lo")
        _fail_if_ne(a, _OUTF.addr(reg) + 4, val >> 32, m >> 32, 0x100 | len(a.labels), f"{reg}_hi")
    rng_regs = ((RANGE_BASE, 0), (RANGE_LIMIT, 0xFFFF_FFFF), (RANGE_VALID, 1))
    for addr, val in rng_regs:
        _store_const(a, addr, val)
    a.op(FENCE)
    for name, (addr, val) in zip(
        ("ENABLED_MEMORY_RANGE_BASE", "ENABLED_MEMORY_RANGE_LIMIT", "RANGE_VALID"), rng_regs
    ):
        _fail_if_ne(a, addr, val, SECURE_DMA.mask32(name), 0x200 | len(a.labels), name)
    a.op(csrr(T0, CSR_MRAC), sw(T0, GP, OFF["MRAC"]), FENCE)
    # Staged SRAM words: the load word, the DMA sources and a readback word that
    # differs from W.
    _store_const(a, p.sram_ld, p.sram_ld_val)
    _store_const(a, SRAM_A, p.sram_a_val)
    _store_const(a, SRAM_S, p.sram_s_val)
    _store_const(a, SRAM_R, ~p.w_val & 0xFFFF_FFFF)
    a.op(FENCE)
    # Step 4: copy a routine to the SRAM, call it and return.
    for k, insn in enumerate((addi(ZERO, ZERO, 0x5A5), jalr(ZERO, RA, 0))):
        _store_const(a, SRAM_RT + 4 * k, insn)
    a.op(FENCE, FENCE_I).li(T0, SRAM_RT).op(jalr(RA, T0, 0))
    # Step 5: one ROM load and one SRAM load, each between two markers.
    _gate(a, 1)
    _mark(a, "ROMLD_B")
    a.li(T0, p.rom_ld).op(lw(A0, T0, 0), sw(A0, GP, OFF["ROMLD_V"]))
    _mark(a, "ROMLD_E")
    _mark(a, "SRAMLD_B")
    a.li(T0, p.sram_ld).op(lw(A0, T0, 0), sw(A0, GP, OFF["SRAMLD_V"]))
    _mark(a, "SRAMLD_E")
    _gate(a, 0)
    # Step 6: extension-port read (its bus error ends in an NMI) and the
    # outbound store.
    _mark(a, "EXT_B")
    a.la(T0, "ext_rec").op(csrw(CSR_MSCRATCH, T0))
    a.li(T0, EXT_ADDR).op(lw(A0, T0, 0), FENCE)
    a.label("ext_rec").li(T2, NMI_WAIT)
    a.label("ext_spin").op(addi(T2, T2, -1)).br("bne", T2, ZERO, "ext_spin")
    _mark(a, "EXT_E")
    _mark(a, "OUT_B")
    _store_const(a, OUT_ADDR, OUT_VAL)
    _mark(a, "OUT_E")
    # Step 7: a fetch at each unmapped target; the ROM handler resumes at
    # the recovery address.
    for k, u in enumerate(p.fetches):
        _gate(a, 1)
        _mark(a, f"FB{k}")
        a.la(T0, f"rec{k}").op(csrw(CSR_MSCRATCH, T0))
        a.li(T1, u).op(jalr(ZERO, T1, 0))
        a.label(f"rec{k}")
        _mark(a, f"FE{k}")
        _gate(a, 0)
    # Step 7b: a fetch at E after the bench flips two data bits of its word; the
    # ROM handler resumes at the recovery address.
    for k, insn in enumerate(p.ecc_insns):
        _store_const(a, SRAM_ECC + 4 * k, insn)
    a.op(FENCE, FENCE_I)
    a.la(T0, "ecc_rec").op(csrw(CSR_MSCRATCH, T0))
    _mark(a, "EB")
    a.li(T2, ECC_WAIT)
    a.label("ecc_spin").op(addi(T2, T2, -1)).br("bne", T2, ZERO, "ecc_spin")
    a.li(T1, SRAM_ECC).op(jalr(ZERO, T1, 0))
    a.label("ecc_rec")
    _mark(a, "EE")
    # Step 8: the ICCM marker code and the DCCM patterns.
    _gate(a, 1)
    _mark(a, "CORE_B")
    a.li(T0, ICCM_BASE + p.mark_off).op(jalr(RA, T0, 0))
    _mark(a, "CORE_M")
    for off, pat in zip(p.dccm_offs, p.pattern):
        _store_const(a, DCCM_BASE + off, pat)
    a.op(FENCE)
    for off in p.dccm_offs:
        # A fence after each record store keeps the core from merging the
        # stores to one mailbox slot.
        a.li(T1, DCCM_BASE + off).op(lw(A0, T1, 0), sw(A0, GP, OFF["DCCMV"]), FENCE)
    _mark(a, "CORE_E")
    _gate(a, 0)
    # Step 9: DMA copy of an SRAM word to a DCCM word (control).
    _mark(a, "DMA1_B")
    _dma_copy(a, SRAM_A, p.dccm_d1, "d1", 0x301)
    _mark(a, "DMA1_E")
    # Step 10: LSU load and store at the ICCM word W.
    _gate(a, 1)
    _mark(a, "LSUL_B")
    a.la(T0, "il_rec").op(csrw(CSR_MSCRATCH, T0))
    a.li(A0, ~p.w_val & 0xFFFF_FFFF).li(T1, p.iccm_w).op(lw(A0, T1, 0))
    a.label("il_rec").op(sw(A0, GP, OFF["ILOAD"]))
    _mark(a, "LSUL_E")
    _mark(a, "LSUS_B")
    a.la(T0, "is_rec").op(csrw(CSR_MSCRATCH, T0))
    a.li(T1, p.iccm_w).li(T2, p.v_val).op(sw(T2, T1, 0))
    a.label("is_rec").op(FENCE)
    _mark(a, "LSUS_E")
    _gate(a, 0)
    _mark(a, "DMA2_B")
    _dma_copy(a, p.iccm_w, SRAM_R, "d2", 0x302)
    a.li(T1, SRAM_R).op(lw(A0, T1, 0), sw(A0, GP, OFF["IREAD"]))
    _mark(a, "DMA2_E")
    _mark(a, "DMA3_B")
    _dma_copy(a, SRAM_S, p.iccm_d2, "d3", 0x303)
    _mark(a, "DMA3_E")
    # Step 11: the DCCM pair.
    _mark(a, "PAIR_B")
    a.li(T0, p.dccm_k).op(lw(A0, T0, 0), sw(A0, GP, OFF["PAIR0"]))
    a.li(T1, p.v2_val).op(sw(T1, T0, 0), FENCE, lw(A0, T0, 0), sw(A0, GP, OFF["PAIR1"]))
    _mark(a, "PAIR_E")
    # Step 12: an LSU load, then an LSU store, at each gap address.
    for k, g in enumerate(GAP_ADDRS):
        _mark(a, f"GB{k}")
        a.la(T0, f"gl_rec{k}").op(csrw(CSR_MSCRATCH, T0))
        a.li(T1, g).op(lw(A0, T1, 0))
        a.label(f"gl_rec{k}")
        a.la(T0, f"gs_rec{k}").op(csrw(CSR_MSCRATCH, T0))
        a.li(T1, g).li(T2, p.v_val).op(sw(T2, T1, 0))
        a.label(f"gs_rec{k}").op(FENCE)
        _mark(a, f"GE{k}")
    _mark(a, "DONE")
    a.label("halt").j("halt")
    if a.nbytes > p.mark_off:
        raise RuntimeError(f"the routine ({a.nbytes} bytes) overlaps the marker code")
    return a


def _hex_bytes(blobs: dict[int, bytes]) -> str:
    """A ``$readmemh`` byte image: one ``@offset`` line per blob."""
    lines = []
    for off, data in sorted(blobs.items()):
        lines.append(f"@{off:08x}")
        for k in range(0, len(data), 16):
            lines.append(" ".join(f"{b:02x}" for b in data[k : k + 16]))
    return "\n".join(lines) + "\n"


@pyuvm.test()
class sep_cpu_demux_unmapped_fetch_test(sep_base_test):
    """IFU and LSU demux targets, DECERR for an unmapped fetch, ICCM core-only."""

    build_env = False
    required_evidence = (
        "CHK-IFU-DECERR",
        "CHK-IFU-NEVER",
        "CHK-LSU-ROUTE",
        "CHK-CORE-PATH-XBAR",
        "CHK-LSU-ICCM",
        "CHK-LSU-ICCM-WE",
        "CHK-IFU-TRAP",
        "CHK-LSU-ICCM-CAUSE",
        "CHK-EXT-READ-NMI",
        "CHK-LSU-GAP-FAULT",
        "CHK-IFU-ECC-RESP",
        "CHK-IFU-ECC-TRAP",
    )

    def _grade(self, chk: str, ok: bool, text: str) -> None:
        if ok:
            self.logger.info("%s PASS: %s", chk, text)
            self.n_checks += 1
        else:
            self.logger.error("%s FAIL: %s", chk, text)
            self.failures.append(f"{chk}: {text}")

    def _ctrl_missing(self, chk: str, why: str) -> None:
        self.logger.error("CTRL-MISSING %s: %s", chk, why)
        self.failures.append(f"CTRL-MISSING {chk}: {why}")

    # ---------------------------------------------------------------- set-up
    def _draw(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        p = self.plan = _Plan(SepSeededRng(seed))
        self.logger.info("DRAW U=%s", ",".join(f"0x{u:08x}" for u in p.u))
        self.logger.info("CFG fixed fetch target U=0x%08x (secure DMA register base)", U_DMA_CSR)
        self.logger.info("DRAW marker_offset=0x%x marker_value=0x%08x", p.mark_off, p.mark_val)
        self.logger.info(
            "DRAW dccm_offsets=%s pattern=%s",
            ",".join(f"0x{o:x}" for o in p.dccm_offs),
            ",".join(f"0x{v:08x}" for v in p.pattern),
        )
        self.logger.info("DRAW W=0x%08x V=0x%08x", p.w_val, p.v_val)
        self.logger.info(
            "DRAW iccm_w=0x%08x iccm_dma_dst=0x%08x dccm_dma_dst=0x%08x dccm_k=0x%08x "
            "K=0x%08x V2=0x%08x rom_load=0x%08x sram_load=0x%08x",
            p.iccm_w,
            p.iccm_d2,
            p.dccm_d1,
            p.dccm_k,
            p.k_val,
            p.v2_val,
            p.rom_ld,
            p.sram_ld,
        )
        self.logger.info(
            "DRAW ecc_fetch=0x%08x ecc_bits=%s", SRAM_ECC, ",".join(map(str, p.ecc_bits))
        )
        self.logger.info("CFG fixed fetch targets U_HI=%s", ",".join(f"0x{u:08x}" for u in U_HI))
        self.logger.info(
            "ENV dma_poll=%d nmi_wait=%d done_bound=%d ecc_wait=%d",
            DMA_POLL,
            NMI_WAIT,
            DONE_BOUND,
            ECC_WAIT,
        )

    def _stage(self) -> None:
        p = self.plan
        main = build_main(p)
        marker = build_marker(p)
        itcm = {
            0: main.to_bytes(),
            p.mark_off: marker.to_bytes(),
            p.w_off: p.w_val.to_bytes(4, "little"),
        }
        dtcm = {p.k_off: p.k_val.to_bytes(4, "little")}
        cwd = os.getcwd()
        with open(os.path.join(cwd, "sep_itcm.hex"), "w") as f:
            f.write(_hex_bytes(itcm))
        with open(os.path.join(cwd, "sep_dtcm.hex"), "w") as f:
            f.write(_hex_bytes(dtcm))
        mem = cocotb.top.u_dut.u_sep_ip_integration.u_sep_boot_rom.mem
        rom = build_rom()
        for i in range(ROM_WORDS):
            mem[i].value = rom.stored(i)
        self.logger.info(
            "STAGE rom words=%d iccm routine=0x%08x+%d marker=0x%08x+%d W@0x%08x dccm K@0x%08x",
            ROM_WORDS,
            ICCM_BASE,
            main.nbytes,
            ICCM_BASE + p.mark_off,
            marker.nbytes,
            p.iccm_w,
            p.dccm_k,
        )

    async def _tap_default(self) -> None:
        """Reset the core TAP so the reset-vector TDR holds its default.

        The bench owns the TAP pins: ``jtag_trst_ni`` presents 1 and then 0, so
        the asynchronous TAP reset fires (a level that is low from time 0 has no
        falling edge), and it stays low for the rest of the leaf. The first fetch
        is then at the default vector, the boot ROM base (cpu.adoc, Reset Vector).
        """
        dut = cocotb.top
        for pin, val in (("jtag_tck_i", 0), ("jtag_tms_i", 1), ("jtag_tdi_i", 0)):
            self._set_pin(dut, pin, val)
        self._set_pin(dut, "jtag_trst_n_i", 1)
        self._set_pin(dut, "jtag_bench_own_i", 1)
        await Timer(1, units="ns")
        self._set_pin(dut, "jtag_trst_n_i", 0)
        await Timer(1, units="ns")
        self.logger.info("CFG core TAP reset by jtag_trst_ni 1->0; reset vector TDR at its default")

    # ---------------------------------------------------------------- scenario
    async def run_scenario(self) -> None:
        dut = cocotb.top
        self.failures: list[str] = []
        self.n_checks = 0
        self._draw()
        names = (
            "PR-OUT",
            "PR-EXT",
            "PR-ROM",
            "PR-SRAM",
            "PR-IFU",
            "PR-IFU-XBAR",
            "PR-LSU-ROM",
            "PR-LSU-XBAR",
            "PR-XBAR-TCM",
            "PR-TCM",
        )
        self.taps = {n: SepFabricTap(n) for n in names}
        self.mbx = SepMbxWords(self.taps["PR-OUT"], MBX)

        async def _pre() -> None:
            await self._tap_default()
            self._stage()
            for t in self.taps.values():
                t.start()
            dut.tcm_load_i.value = 1
            await ClockCycles(dut.clk_i, 4)
            dut.tcm_load_i.value = 0
            await ClockCycles(dut.clk_i, 4)

        await self.bring_up_cpu_boot(0, pre_reset_hook=_pre)
        gate = cocotb.start_soon(self._gate_follower())
        self.ecc_inject: dict | None = None
        ecc = cocotb.start_soon(self._ecc_injector())
        try:
            done = await self._wait_done()
            await ClockCycles(dut.clk_i, 8)
            self.logger.info("CTRL-DONE: done record seq=%d", done.seq)
        finally:
            gate.cancel()
            ecc.cancel()
            close_graded_window(self.logger)
            for t in self.taps.values():
                await t.stop()
        self._grade_all()
        if self.failures:
            raise AssertionError("; ".join(self.failures))
        self.result_pass(TEST, self.random_seed(), self.n_checks)

    async def _wait_done(self):
        """The done record; a fail record or the bound ends the leaf."""
        names = {v: k for k, v in OFF.items()}
        mrac_seen = False
        for cyc in range(DONE_BOUND + 1):
            mrac = None if mrac_seen else self.mbx.find(OFF["MRAC"])
            if mrac is not None:
                mrac_seen = True
                line = f"csr=0x{CSR_MRAC:03x} readback=0x{mrac.val:08x} crt0=0x{MRAC_SEP:08x}"
                if mrac.val != MRAC_SEP:
                    self.logger.error("CTRL-DEMUX-MRAC FAIL: %s", line)
                    raise AssertionError(f"CTRL-DEMUX-MRAC FAIL: {line}")
                self.logger.info("CTRL-DEMUX-MRAC: %s", line)
            fail = self.mbx.find(OFF["FAIL"])
            if fail is not None:
                raw = self.mbx.find(OFF["FAIL"] + 4)
                raise AssertionError(
                    f"routine fail marker 0x{fail.val:x} (0x1xx or 0x2xx set-up "
                    f"readback, 0x30n expired DMA poll of copy n; read "
                    f"0x{(raw.val if raw else 0):08x})"
                )
            done = self.mbx.find(OFF["DONE"])
            if done is not None:
                if not mrac_seen:
                    raise AssertionError(
                        "CTRL-DEMUX-MRAC FAIL: no mrac record before the done record"
                    )
                return done
            if cyc % PROGRESS == 0:
                recs = self.mbx.records()
                self.logger.info(
                    "progress cyc=%d records=%d last=%s",
                    cyc,
                    len(recs),
                    ",".join(f"{names.get(r.off, hex(r.off))}=0x{r.val:x}" for r in recs[-4:]),
                )
            if cyc < DONE_BOUND:
                await self.mbx.step()
        recs = self.mbx.records()
        raise AssertionError(
            f"no done record within {DONE_BOUND} clk_i cycles; last records "
            + ",".join(f"{names.get(r.off, hex(r.off))}=0x{r.val:x}" for r in recs[-6:])
        )

    async def _gate_follower(self) -> None:
        """Open or close the graded window on each gate record of the routine."""
        seen = 0
        while True:
            await self.mbx.step()
            # The tap sampled this edge; the gate written in this time step
            # reaches the sampler at the next edge.
            recs = self.mbx.since(seen, OFF["GATE"])
            seen = self.mbx.mark()
            for r in recs:
                if r.val:
                    open_graded_window(TEST, self.logger)
                else:
                    close_graded_window(self.logger)

    async def _ecc_injector(self) -> None:
        """After the EB marker record, flip the drawn data bits of the macro word at E.

        Records the word before and after the flip and the flip time for
        CTRL-IFU-ECC-INJECT and CTRL-IFU-ECC-QUIET.
        """
        p = self.plan
        await self.mbx.wait(OFF["EB"], DONE_BOUND, what="ECC leg marker EB")
        mem = sram_array()
        widx = (SRAM_ECC - SRAM_BASE) // SRAM_WORD_BYTES
        flip = sum(1 << b for b in p.ecc_bits)
        await FallingEdge(cocotb.top.clk_i)
        before = int(mem[widx].value)
        mem[widx].value = before ^ flip
        t_ps = get_sim_time("ps")
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        after = int(mem[widx].value)
        self.ecc_inject = {"before": before, "after": after, "flip": flip, "t_ps": t_ps}

    # ---------------------------------------------------------------- windows
    def _t_lsu(self, name: str) -> int:
        hits = [
            b.t_ps
            for b in self.taps["PR-LSU-XBAR"].beats
            if b.ch == "aw" and b.addr is not None and (b.addr & ~7) == MBX + OFF[name]
        ]
        if len(hits) != 1:
            raise AssertionError(f"marker {name}: {len(hits)} AW handshakes on PR-LSU-XBAR")
        return hits[0]

    def _t_out(self, name: str) -> int:
        r = self.mbx.find(OFF[name])
        if r is None:
            raise AssertionError(f"marker {name}: no mailbox record")
        return r.t_ps

    def _win(self, b: str, e: str) -> tuple[int, int]:
        """From the begin marker on PR-LSU-XBAR to the end marker on PR-OUT."""
        return self._t_lsu(b), max(self._t_lsu(e), self._t_out(e))

    def _beats(self, tap: str, w: tuple[int, int], chs=None) -> list:
        return [
            b
            for b in self.taps[tap].beats
            if w[0] <= b.t_ps <= w[1] and (chs is None or b.ch in chs)
        ]

    def _recs(self, b: str, e: str, name: str) -> list:
        rb, re_ = self.mbx.find(OFF[b]), self.mbx.find(OFF[e])
        return [r for r in self.mbx.records()[rb.seq : re_.seq] if r.off == OFF[name]]

    def _ext_ctl(self) -> int:
        """AR handshakes of the step-6 extension-port read on PR-EXT."""
        return sum(
            1
            for b in self._beats("PR-EXT", self._win("EXT_B", "EXT_E"), ("ar",))
            if b.addr == EXT_ADDR
        )

    # ---------------------------------------------------------------- grading
    def _grade_all(self) -> None:
        self._log_dma_csr_writes()
        self._log_trace_tval()
        for step in (
            self._grade_ifu,
            self._grade_route,
            self._grade_core,
            self._grade_iccm,
            self._grade_gap,
            self._grade_ecc,
        ):
            try:
                step()
            except AssertionError as exc:
                self.failures.append(f"{step.__name__}: {exc}")
                self.logger.error("%s: %s", step.__name__, exc)

    def _grade_ifu(self) -> None:
        p = self.plan
        ifu = self.taps["PR-IFU"].beats
        rom_req = [b for b in self.taps["PR-ROM"].beats if b.ch == "req"]
        sram_req = [b for b in self.taps["PR-SRAM"].beats if b.ch == "req"]
        ifu_ar = [b for b in ifu if b.ch == "ar" and b.addr is not None]
        ctl_rom = sum(1 for b in ifu_ar if ROM_BASE <= b.addr < ROM_BASE + ROM_BYTES)
        ctl_sram = sum(1 for b in ifu_ar if SRAM_RT <= b.addr < SRAM_RT + 8)
        rt_off = (SRAM_RT - SRAM_BASE) >> 3
        ctl_sram_port = sum(
            1 for b in sram_req if b.addr is not None and (b.addr & (SRAM_BYTES - 1)) >> 3 == rt_off
        )
        ctl_rom_port = sum(1 for b in rom_req if b.we == 0)
        # The IFU demux port to the local crossbar: the SRAM fetch of the copied
        # routine is its control; a request outside the SRAM is a misroute.
        xbar_ar = [b for b in self.taps["PR-IFU-XBAR"].beats if b.ch == "ar"]
        ctl_xbar = sum(1 for b in xbar_ar if b.addr is not None and SRAM_RT <= b.addr < SRAM_RT + 8)
        ctl_ok = ctl_rom >= 1 and ctl_sram >= 1 and ctl_rom_port >= 1 and ctl_sram_port >= 1
        ctl_ok = ctl_ok and ctl_xbar >= 1
        ext_ctl = self._ext_ctl()
        o0 = self._win("OUT_B", "OUT_E")
        out_ctl = sum(
            1
            for b in self._beats("PR-OUT", o0, ("aw",))
            if b.addr is not None and (b.addr & ~7) == OUT_ADDR
        )
        for k, u in enumerate(p.fetches):
            w = self._win(f"FB{k}", f"FE{k}")
            ars = [b for b in ifu_ar if w[0] <= b.t_ps <= w[1] and b.addr == u]
            xbar_n = sum(
                1
                for b in xbar_ar
                if w[0] <= b.t_ps <= w[1]
                and (b.addr is None or not SRAM_BASE <= b.addr < SRAM_BASE + SRAM_BYTES)
            )
            causes = self._recs(f"FB{k}", f"FE{k}", "TRAP_CAUSE")
            tvals = self._recs(f"FB{k}", f"FE{k}", "TRAP_VAL")
            self.logger.info(
                "INFO-IFU-TRAP LOG fetch=0x%08x mcause=%s mtval=%s graded_by=CHK-IFU-TRAP",
                u,
                ",".join(f"0x{r.val:x}" for r in causes) or "-",
                ",".join(f"0x{r.val:08x}" for r in tvals) or "-",
            )
            mc = ",".join(f"0x{r.val:x}" for r in causes) or "-"
            mt = ",".join(f"0x{r.val:08x}" for r in tvals) or "-"
            if not ars:
                self._ctrl_missing("CHK-IFU-TRAP", f"k={k} fetch=0x{u:08x}: no IFU request at U")
            else:
                self._grade(
                    "CHK-IFU-TRAP",
                    [r.val for r in causes] == [MCAUSE_FETCH_FAULT]
                    and [r.val for r in tvals] == [u],
                    f"contract=PRM tt-Cores-VeeR-EL2@bff442536 memory-map.md 'Unmapped Addresses' :279-282 "
                    f"'Exception Handling' :199 k={k} fetch=0x{u:08x} mcause={mc} "
                    f"mtval={mt} expect_mcause=0x{MCAUSE_FETCH_FAULT:x} expect_mtval=0x{u:08x}",
                )
            resp = None
            rom_n = sram_n = -1
            if ars:
                ar = ars[0]
                rs = [b for b in ifu if b.ch == "r" and b.t_ps > ar.t_ps and b.id == ar.id]
                if rs:
                    burst = []
                    for b in rs:
                        burst.append(b)
                        if b.last:
                            break
                    resps = {b.resp for b in burst}
                    resp = resps.pop() if len(resps) == 1 else None
                    t_r = burst[-1].t_ps
                    rom_n = sum(1 for b in rom_req if ar.t_ps <= b.t_ps <= t_r)
                    sram_n = sum(1 for b in sram_req if ar.t_ps <= b.t_ps <= t_r)
            self._grade(
                "CHK-IFU-DECERR",
                resp == RESP_DECERR and rom_n == 0 and sram_n == 0 and xbar_n == 0 and ctl_ok,
                f"fetch=0x{u:08x} resp={'X' if resp is None else ('DECERR' if resp == RESP_DECERR else resp)} "
                f"rom_req={rom_n} sram_req={sram_n} ifu_xbar_req_outside_sram={xbar_n} "
                f"control_rom={ctl_rom} control_sram={ctl_sram} "
                f"control_rom_port={ctl_rom_port} control_sram_port={ctl_sram_port} "
                f"control_ifu_xbar_sram={ctl_xbar} ifu_req_at_U={len(ars)}",
            )
            ext_seen = sum(
                1
                for b in self._beats("PR-EXT", w, ("ar", "aw"))
                if b.addr is None or (b.addr & 0xFFFF_FFFF) == u
            )
            out_seen = sum(
                1
                for b in self._beats("PR-OUT", w, ("ar", "aw"))
                if b.addr is None or (b.addr & 0xFFFF_FFFF) == u
            )
            self._grade(
                "CHK-IFU-NEVER",
                ext_seen == 0
                and out_seen == 0
                and xbar_n == 0
                and ext_ctl >= 1
                and out_ctl >= 1
                and ctl_xbar >= 1
                and len(ars) >= 1,
                f"target=0x{u:08x} ext_seen={ext_seen} out_seen={out_seen} "
                f"ifu_xbar_req_outside_sram={xbar_n} lsu_ext_seen={ext_ctl} "
                f"lsu_out_seen={out_ctl} control_ifu_xbar_sram={ctl_xbar} ifu_req_at_U={len(ars)}",
            )
        # Each NMI record with the last marker before it and its D-bus error address.
        names = {v: k for k, v in OFF.items()}
        last, rows = "-", []
        recs = self.mbx.records()
        for i, r in enumerate(recs):
            if r.off == OFF["NMI"]:
                nxt = recs[i + 1].val if i + 1 < len(recs) else 0
                rows.append(f"0x{r.val:08x}@{last}/0x{nxt:08x}")
            elif names.get(r.off, "").endswith(("_B", "_E", "_M")) or names.get(
                r.off, ""
            ).startswith(("FB", "FE")):
                last = names[r.off]
        causes = [r.val for r in self._recs("EXT_B", "EXT_E", "NMI")]
        addrs = [r.val for r in self._recs("EXT_B", "EXT_E", "NMI_ADDR")]
        self._grade(
            "CHK-EXT-READ-NMI",
            causes == [NMI_LOAD_BUS_ERROR] and addrs == [EXT_ADDR] and ext_ctl >= 1,
            f"nmi_in_window={len(causes)} mcause={','.join(f'0x{v:08x}' for v in causes) or 'none'} "
            f"mdseac={','.join(f'0x{v:08x}' for v in addrs) or 'none'} "
            f"expect=0x{NMI_LOAD_BUS_ERROR:08x}/0x{EXT_ADDR:08x} lsu_ext_seen={ext_ctl} "
            f"nmi_records={len(rows)} mcause@marker/mdseac={' '.join(rows) or '-'}",
        )

    def _log_dma_csr_writes(self) -> None:
        """INFO: each LSU write to the secure DMA registers, with its shape and BRESP."""
        lo = SECURE_DMA.addr("STATUS") & ~0xFFF
        beats = self.taps["PR-LSU-XBAR"].beats
        aws = [b for b in beats if b.ch == "aw"]
        ws = [b for b in beats if b.ch == "w"]
        bs = [b for b in beats if b.ch == "b"]
        used: set[int] = set()
        rows = []
        for k, aw in enumerate(aws):
            if aw.addr is None or not lo <= aw.addr < lo + 0x1000:
                continue
            w = ws[k] if k < len(ws) else None
            b = next(
                (x for x in bs if x.seq not in used and x.id == aw.id and x.seq > aw.seq), None
            )
            if b is not None:
                used.add(b.seq)
            rows.append(
                f"0x{aw.addr:08x}/sz{aw.size}/strb=0x{(w.strb if w else 0):02x}"
                f"/resp={'X' if b is None else b.resp}"
            )
        self.logger.info("INFO-DMA-CSR-WRITE LOG writes=%d %s", len(rows), " ".join(rows))

    def _log_trace_tval(self) -> None:
        """INFO: trace tval against the firmware mtval of each exception trap, logged only."""
        traps = [e for e in self.cpu_trace_mon.trap_events if e[3] == 0]
        nmis = len(self.cpu_trace_mon.trap_events) - len(traps)
        recs = self.mbx.records()
        causes = [r.val for r in recs if r.off == OFF["TRAP_CAUSE"]]
        mtvals = [r.val for r in recs if r.off == OFF["TRAP_VAL"]]
        equal = 0
        for k in range(max(len(traps), len(mtvals))):
            tr = traps[k] if k < len(traps) else None
            mt = mtvals[k] if k < len(mtvals) else None
            mc = causes[k] if k < len(causes) else None
            same = tr is not None and mt is not None and tr[4] == mt
            equal += same
            self.logger.info(
                "INFO-TRACE-TVAL LOG pair=%d cycle=%s pc=%s ecause=%s exception=%s interrupt=%s "
                "trace_tval=%s fw_mcause=%s fw_mtval=%s equal=%s",
                k,
                "-" if tr is None else tr[0],
                "-" if tr is None else f"0x{tr[1]:08x}",
                "-" if tr is None else f"0x{tr[2]:x}",
                "-" if tr is None else 1,
                "-" if tr is None else tr[3],
                "-" if tr is None else f"0x{tr[4]:08x}",
                "-" if mc is None else f"0x{mc:x}",
                "-" if mt is None else f"0x{mt:08x}",
                "yes" if same else "no",
            )
        self.logger.info(
            "INFO-TRACE-TVAL LOG trace_exceptions=%d fw_mtval_records=%d equal=%d "
            "trace_interrupts_not_paired=%d not_graded=no text states whether trace_rv_i_tval_ip "
            "(sep_cpu_trace_o) carries, for each exception trap, the value the core writes "
            "to mtval for the same trap, or what it carries for an interrupt",
            len(traps),
            len(mtvals),
            equal,
            nmis,
        )

    def _grade_route(self) -> None:
        p = self.plan
        w_rom = self._win("ROMLD_B", "ROMLD_E")
        w_sram = self._win("SRAMLD_B", "SRAMLD_E")
        rom_w = (p.rom_ld - ROM_BASE) >> 3
        rom_on_rom = sum(
            1
            for b in self._beats("PR-LSU-ROM", w_rom, ("ar",))
            if b.addr is not None and (b.addr - ROM_BASE) >> 3 == rom_w
        )
        rom_on_xbar = sum(
            1
            for b in self._beats("PR-LSU-XBAR", w_rom, ("ar", "aw"))
            if b.addr is None or ROM_BASE <= b.addr < ROM_BASE + ROM_BYTES
        )
        sram_on_xbar = sum(
            1
            for b in self._beats("PR-LSU-XBAR", w_sram, ("ar",))
            if b.addr is not None and (b.addr & ~7) == (p.sram_ld & ~7)
        )
        sram_on_rom = len(self._beats("PR-LSU-ROM", w_sram))
        self._grade(
            "CHK-LSU-ROUTE",
            rom_on_rom >= 1 and rom_on_xbar == 0 and sram_on_xbar >= 1 and sram_on_rom == 0,
            f"rom_addr_lsu_rom_req={rom_on_rom} lsu_xbar_req_for_rom={rom_on_xbar} "
            f"sram_addr_lsu_xbar_req={sram_on_xbar} lsu_rom_req_for_sram={sram_on_rom}",
        )

    def _grade_core(self) -> None:
        p = self.plan
        marks = self._recs("CORE_B", "CORE_M", "MARKV")
        pats = self._recs("CORE_M", "CORE_E", "DCCMV")
        ctl = len(marks) == 1 and marks[0].val == p.mark_val
        ctl = ctl and [r.val for r in pats] == p.pattern
        self.logger.info(
            "CTRL-CORE-PATH: mem=iccm_fetch addr=0x%08x value=%s exp=0x%08x",
            ICCM_BASE + p.mark_off,
            ",".join(f"0x{r.val:08x}" for r in marks) or "-",
            p.mark_val,
        )
        for off, pat, r in zip(p.dccm_offs, p.pattern, pats + [None] * len(p.pattern)):
            self.logger.info(
                "CTRL-CORE-PATH: mem=dccm addr=0x%08x value=%s exp=0x%08x",
                DCCM_BASE + off,
                "X" if r is None else f"0x{r.val:08x}",
                pat,
            )
        if not ctl:
            self.failures.append("CTRL-CORE-PATH: marker or DCCM pattern differs (precondition)")
            self.logger.error("CTRL-CORE-PATH FAIL: precondition failed")
        windows = [
            self._win("CORE_B", "CORE_M"),
            self._win("CORE_M", "CORE_E"),
        ]
        lsu = [self._win("LSUL_B", "LSUL_E"), self._win("LSUS_B", "LSUS_E")]
        seen = sum(len(self._beats("PR-XBAR-TCM", w)) for w in windows + lsu)
        ctl_dma = len(self._beats("PR-XBAR-TCM", self._win("DMA1_B", "DMA1_E"), ("aw", "w")))
        self._grade(
            "CHK-CORE-PATH-XBAR",
            ctl and seen == 0 and ctl_dma >= 1,
            f"core_windows={len(windows)} lsu_iccm_windows={len(lsu)} xbar_tcm_seen={seen} "
            f"control_dma_xbar_tcm_seen={ctl_dma}",
        )

    def _grade_iccm(self) -> None:
        p = self.plan
        traps = self._recs("LSUL_B", "LSUL_E", "TRAP_CAUSE")
        straps = self._recs("LSUS_B", "LSUS_E", "TRAP_CAUSE")
        iload = self._recs("LSUL_B", "LSUL_E", "ILOAD")
        iread = self._recs("DMA2_B", "DMA2_E", "IREAD")
        dma_st = [r.val for r in self.mbx.records() if r.off == OFF["DMA_ST"]]
        pair0 = self._recs("PAIR_B", "PAIR_E", "PAIR0")
        pair1 = self._recs("PAIR_B", "PAIR_E", "PAIR1")
        load_val = iload[0].val if iload else None
        load_ne_w = int(bool(traps) or (load_val is not None and load_val != p.w_val))
        macro = iread[0].val if iread else None
        dccm_rw = int(
            len(pair0) == 1
            and len(pair1) == 1
            and pair0[0].val == p.k_val
            and pair1[0].val == p.v2_val
        )
        self.logger.info(
            "INFO-LSU-ICCM LOG load_mcause=%s store_mcause=%s load_value=%s "
            "cause_graded_by=CHK-LSU-ICCM-CAUSE value_graded_by=%s",
            ",".join(f"0x{r.val:x}" for r in traps) or "-",
            ",".join(f"0x{r.val:x}" for r in straps) or "-",
            "X" if load_val is None else f"0x{load_val:08x}",
            "-" if traps else "CHK-LSU-ICCM",
        )
        dma = [(f"0x{v:08x}", _dma_status_bits(v)) for v in dma_st[:3]]
        dma += [("-", "-")] * (3 - len(dma))
        self.logger.info(
            "INFO-LSU-ICCM-DMA-STATUS seed=%d "
            "dma_d1=%s d1_bits=%s dma_d2=%s d2_bits=%s dma_d3=%s d3_bits=%s",
            self.random_seed(),
            *(f for pair in dma for f in pair),
        )
        lc = ",".join(f"0x{r.val:x}" for r in traps) or "-"
        sc = ",".join(f"0x{r.val:x}" for r in straps) or "-"
        if not dccm_rw:
            self._ctrl_missing("CHK-LSU-ICCM-CAUSE", "the DCCM pair control did not pass")
        else:
            self._grade(
                "CHK-LSU-ICCM-CAUSE",
                [r.val for r in traps] == [MCAUSE_LOAD_FAULT]
                and [r.val for r in straps] == [MCAUSE_STORE_FAULT],
                f"contract=PRM tt-Cores-VeeR-EL2@bff442536 memory-map.md 'Unmapped Addresses' :287,306,336 "
                f"load_mcause={lc} store_mcause={sc} "
                f"expect=0x{MCAUSE_LOAD_FAULT:x}/0x{MCAUSE_STORE_FAULT:x}",
            )
        self._grade(
            "CHK-LSU-ICCM",
            load_ne_w == 1 and macro == p.w_val and dccm_rw == 1,
            f"store=0x{p.v_val:08x} macro=0x{(macro if macro is not None else 0):08x} "
            f"load_ne_W={load_ne_w} control_dccm_rw={dccm_rw} W=0x{p.w_val:08x} "
            f"load_trap={int(bool(traps))}",
        )
        tcm = "PR-TCM"
        we_st = sum(
            1
            for b in self._beats(tcm, self._win("LSUS_B", "LSUS_E"), ("iccm",))
            if b.wren is None or b.wren != 0
        )
        we_ctl = sum(
            1
            for b in self._beats(tcm, self._win("DMA3_B", "DMA3_E"), ("iccm",))
            if b.wren is not None and b.wren != 0
        )
        dccm_we = sum(
            1
            for b in self._beats(tcm, self._win("PAIR_B", "PAIR_E"), ("dccm",))
            if b.wren is not None and b.wren != 0
        )
        self.logger.info("INFO-DCCM-WE LOG pair_store_dccm_we=%d", dccm_we)
        self._grade(
            "CHK-LSU-ICCM-WE",
            we_st == 0 and we_ctl >= 1,
            f"iccm_we={we_st} control_dma_iccm_we={we_ctl}",
        )

    def _grade_gap(self) -> None:
        ext_ctl = self._ext_ctl()
        for k, g in enumerate(GAP_ADDRS):
            w = self._win(f"GB{k}", f"GE{k}")
            causes = [r.val for r in self._recs(f"GB{k}", f"GE{k}", "TRAP_CAUSE")]
            tvals = [r.val for r in self._recs(f"GB{k}", f"GE{k}", "TRAP_VAL")]
            seen = {
                tap: sum(
                    1
                    for b in self._beats(tap, w, ("ar", "aw"))
                    if b.addr is None or (b.addr & 0xFFFF_FFF8) == (g & ~7)
                )
                for tap in ("PR-LSU-XBAR", "PR-EXT", "PR-OUT")
            }
            mark = MBX + OFF[f"GB{k}"]
            ctl_xbar = sum(
                1
                for b in self._beats("PR-LSU-XBAR", w, ("aw",))
                if b.addr is not None and (b.addr & ~7) == mark
            )
            ctl_out = sum(
                1
                for b in self._beats("PR-OUT", w, ("aw",))
                if b.addr is not None and (b.addr & ~7) == mark
            )
            if not (ctl_xbar >= 1 and ctl_out >= 1 and ext_ctl >= 1):
                self._ctrl_missing(
                    "CHK-LSU-GAP-FAULT",
                    f"addr=0x{g:08x} control_lsu_xbar={ctl_xbar} control_out={ctl_out} "
                    f"control_ext={ext_ctl}",
                )
                continue
            mc = ",".join(f"0x{v:x}" for v in causes) or "-"
            mt = ",".join(f"0x{v:08x}" for v in tvals) or "-"
            refused = all(n == 0 for n in seen.values())
            req = " ".join(f"{t[3:].lower().replace('-', '_')}_req={n}" for t, n in seen.items())
            for i, (op, exp) in enumerate(
                (("load", MCAUSE_LOAD_FAULT), ("store", MCAUSE_STORE_FAULT))
            ):
                got_c = causes[i] if i < len(causes) else None
                got_v = tvals[i] if i < len(tvals) else None
                self._grade(
                    "CHK-LSU-GAP-FAULT",
                    len(causes) == 2
                    and len(tvals) == 2
                    and got_c == exp
                    and got_v == g
                    and refused,
                    f"addr=0x{g:08x} op={op} "
                    f"mcause={'-' if got_c is None else f'0x{got_c:x}'} "
                    f"mtval={'-' if got_v is None else f'0x{got_v:08x}'} "
                    f"expect_mcause=0x{exp:x} expect_mtval=0x{g:08x} "
                    f"window_mcause={mc} window_mtval={mt} {req} "
                    f"contract=PRM tt-Cores-VeeR-EL2@bff442536 memory-map.md "
                    f"'Rules for Core-Local Memory Accesses' :244-246 "
                    f"'Handling of Unmapped Addresses' :284-288,304-307 'Exception Handling' :199",
                )

    def _grade_ecc(self) -> None:
        """CTRL-IFU-ECC-INJECT, CTRL-IFU-ECC-QUIET, CHK-IFU-ECC-RESP and CHK-IFU-ECC-TRAP."""
        p = self.plan
        inj = self.ecc_inject
        w = self._win("EB", "EE")
        ifu = self.taps["PR-IFU"].beats
        ars = [b for b in ifu if b.ch == "ar" and b.addr == SRAM_ECC and w[0] <= b.t_ps <= w[1]]
        lo, hi = p.ecc_insns
        clean = sram_ecc_word((hi << 32) | lo)
        flip = sum(1 << b for b in p.ecc_bits)
        if inj is None:
            self._ctrl_missing("CHK-IFU-ECC-RESP", "no flip record after the EB marker")
            return
        line = (
            f"word=0x{SRAM_ECC:08x} bits={','.join(map(str, p.ecc_bits))} "
            f"before=0x{inj['before']:018x} want=0x{clean:018x} "
            f"after=0x{inj['after']:018x} want=0x{clean ^ flip:018x} "
            f"flip_t={inj['t_ps']}ps first_ifu_ar_t={ars[0].t_ps if ars else '-'}ps"
        )
        ok = inj["before"] == clean and bool(ars) and inj["t_ps"] < ars[0].t_ps
        ok = ok and inj["after"] == inj["before"] ^ inj["flip"]
        if not ok:
            self._ctrl_missing("CTRL-IFU-ECC-INJECT", line)
            return
        self.logger.info("CTRL-IFU-ECC-INJECT seen: %s", line)
        ar = ars[0]
        t_eb = self._t_lsu("EB")
        quiet = (t_eb, ar.t_ps - 1)
        sram_port = len(self._beats("PR-SRAM", quiet))
        ifu_xbar = len(self._beats("PR-IFU-XBAR", quiet, ("ar", "r")))
        lsu_sram = sum(
            1
            for b in self._beats("PR-LSU-XBAR", quiet, ("ar", "aw"))
            if b.addr is None or SRAM_BASE <= b.addr < SRAM_BASE + SRAM_BYTES
        )
        ifu_any = len(self._beats("PR-IFU", quiet, ("ar",)))
        qline = (
            f"window=[eb_aw {t_eb}ps, first_ifu_ar_at_E {ar.t_ps}ps) flip_t={inj['t_ps']}ps "
            f"pr_sram_req_rsp={sram_port} pr_ifu_xbar_ar_r={ifu_xbar} "
            f"pr_lsu_xbar_sram_ar_aw={lsu_sram} pr_ifu_ar={ifu_any} expect=0/0/0"
        )
        if not (t_eb < inj["t_ps"] < ar.t_ps and sram_port == ifu_xbar == lsu_sram == 0):
            self._ctrl_missing("CTRL-IFU-ECC-QUIET", qline)
            return
        self.logger.info("CTRL-IFU-ECC-QUIET seen: %s", qline)
        resp = None
        rs = [b for b in ifu if b.ch == "r" and b.t_ps > ar.t_ps and b.id == ar.id]
        burst = []
        for b in rs:
            burst.append(b)
            if b.last:
                break
        resps = {b.resp for b in burst}
        if len(resps) == 1:
            resp = resps.pop()
        self._grade(
            "CHK-IFU-ECC-RESP",
            resp == RESP_SLVERR,
            f"fetch=0x{SRAM_ECC:08x} resp={'X' if resp is None else resp} "
            f"expect={RESP_SLVERR} beats={len(burst)} ifu_req_at_E={len(ars)} "
            f"contract=smu-sep.adoc:110-115 memory_interface/README.adoc:241",
        )
        causes = [r.val for r in self._recs("EB", "EE", "TRAP_CAUSE")]
        tvals = [r.val for r in self._recs("EB", "EE", "TRAP_VAL")]
        self._grade(
            "CHK-IFU-ECC-TRAP",
            causes == [MCAUSE_FETCH_FAULT] and tvals == [SRAM_ECC],
            f"fetch=0x{SRAM_ECC:08x} mcause={','.join(f'0x{v:x}' for v in causes) or '-'} "
            f"mtval={','.join(f'0x{v:08x}' for v in tvals) or '-'} "
            f"expect_mcause=0x{MCAUSE_FETCH_FAULT:x} expect_mtval=0x{SRAM_ECC:08x} "
            f"contract=PRM tt-Cores-VeeR-EL2@bff442536 memory-map.md 'Unmapped Addresses' "
            f":279-282 'Exception Handling' :199",
        )
