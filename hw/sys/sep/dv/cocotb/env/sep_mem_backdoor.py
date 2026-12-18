# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Direct access to the SEP SRAM and ICCM storage arrays, for the ROM memory-clear checks.

The SRAM array is reachable on Verilator through the public scope
(``sep_public_scope.vlt``: ``prim_ram_1p`` ``mem``) and on VCS through the instance
name ``gen_ram_inst[0].u_mem``. The ICCM arrays (``ram_16384x39`` ``ram_core``) are
reachable only on Verilator. Reads and writes take no simulation time.

SEP SRAM stores 72-bit words: 64 data bits, little-endian, in bits 63:0 and the Hsiao
SECDED check bits of ``prim_secded_72_64_enc`` in bits 71:64. ICCM stores four interleaved banks of
39-bit words, data in bits 31:0 and ECC above: bank ``off[3:2]``, row ``off[17:4]``
(``tb/tb_top.sv``, ``BD_ICCM``).
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge
from sep_reg_meta import sym

SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_WORD_BYTES = 8
SRAM_WORDS = sym("SEP_SRAM_MEM_SIZE") // SRAM_WORD_BYTES
SRAM_DATA_MASK = (1 << 64) - 1

# Data-bit masks of the eight check bits. The SRAM stores Hsiao SECDED check bits
# from prim_secded_pkg (hw/ip/memory_interface/README.adoc, ECC); the masks are
# those of prim_secded_72_64_enc.
_SRAM_ECC_MASKS = (
    0xB9000000001FFFFF,
    0x5E00000FFFE0003F,
    0x67003FF003E007C1,
    0xCD0FC0F03C207842,
    0xB671C711C4438884,
    0xB5B65926488C9108,
    0xCBDAAA4A91152210,
    0x7AED348D221A4420,
)

ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
ICCM_BYTES = sym("SEP_ICCM_MEM_SIZE")
ICCM_BANKS = 4

_IPI = ("u_dut", "u_sep_ip_integration")


def _walk(parts) -> object:
    node = cocotb.top
    walked = ["sep_uvm_top"]
    try:
        for part in parts:
            if isinstance(part, tuple):
                node = getattr(node, part[0])[part[1]]
                walked.append(f"{part[0]}[{part[1]}]")
            else:
                node = getattr(node, part)
                walked.append(part)
    except Exception as exc:  # noqa: BLE001 - report where the walk stopped
        raise AssertionError(
            f"cannot reach a memory array from cocotb.top; the walk reached "
            f"{'.'.join(walked)} and then failed with {type(exc).__name__}: {exc}. "
            f"The ICCM arrays are public only on Verilator (sep_public_scope.vlt)"
        ) from exc
    return node


def sram_ecc_word(data: int) -> int:
    """72-bit SRAM macro word holding ``data`` and its check bits."""
    data &= SRAM_DATA_MASK
    ecc = sum((bin(data & m).count("1") & 1) << i for i, m in enumerate(_SRAM_ECC_MASKS))
    return (ecc << 64) | data


async def wait_sram_init_done(*, next_reset: bool = False) -> None:
    """Return on the falling ``clk_i`` edge after the SRAM reset zeroing is done.

    The memory interface writes the zero codeword to every SRAM word after each SEP
    reset, so a backdoor SRAM write staged before this returns is lost. An access that
    waited for the zeroing reaches the macro on the next rising edge, so stage the
    writes with no await after this returns. Before the first reset the done probe can
    read 1, and it can change at the simulator's first evaluation, so a caller that runs
    before the reset is asserted passes ``next_reset``: done must then read 0 at a
    ``clk_i`` edge before its rise counts.
    """
    done = cocotb.top.pr_sram_init_done_o
    clk = cocotb.top.clk_i
    while next_reset:
        await RisingEdge(clk)
        next_reset = str(done.value) != "0"
    if str(done.value) != "1":
        await RisingEdge(done)
    await FallingEdge(clk)


def sram_array():
    """Handle of the SEP SRAM macro's 72-bit word array."""
    sram = _walk(_IPI + ("u_sep_sram",))
    try:
        return sram.gen_ram_inst[0].u_mem.mem
    except (IndexError, AttributeError):
        # VCS lists the instance as the child ``gen_ram_inst[0].u_mem``.
        return sram._id("gen_ram_inst[0].u_mem", extended=False).mem


def iccm_banks() -> list:
    """Handles of the four ICCM bank arrays, bank 0 first."""
    return [
        _walk(
            _IPI
            + (
                "u_sep_tcm_wrapper",
                "gen_iccm",
                ("gen_bank", b),
                "gen_iccm_ram",
                "u_ram",
                "ram_core",
            )
        )
        for b in range(ICCM_BANKS)
    ]


def _iccm_slot(addr: int) -> tuple[int, int]:
    off = addr - ICCM_BASE
    if not 0 <= off < ICCM_BYTES or off & 3:
        raise ValueError(f"0x{addr:08x} is not an aligned ICCM word address")
    return (off >> 2) & 0x3, (off >> 4) & 0x3FFF


def iccm_word(banks: list, addr: int) -> int:
    """Data bits of the ICCM word at byte address ``addr``."""
    bank, row = _iccm_slot(addr)
    return int(banks[bank][row].value) & 0xFFFF_FFFF


def iccm_set(banks: list, addr: int, stored: int) -> None:
    """Write the whole stored word (data and ECC bits) at byte address ``addr``."""
    from cocotb.handle import Immediate

    bank, row = _iccm_slot(addr)
    banks[bank][row].value = Immediate(stored)
