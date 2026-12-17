# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Check that a BL1 build does, or does not, store to its debug console register.

Reads `objdump -d` output and follows the constants each function builds in registers
(lui, li, addi[w], mv, slli, sext.w). A store whose address is the console register is a
console write. A release build must have none; with --expect, a debug build must have some,
which shows the scan still recognises the writes it is there to catch. Values are not
followed across calls or into other functions, so a store through a pointer the code
computed elsewhere is not seen.
"""

import argparse
import re
import sys

# objdump separates an instruction line's columns with tabs:
# "<addr>:\t<raw bytes>\t<mnemonic>[\t<operands>]".
INSN = re.compile(r"^\s*([0-9a-f]+):\t[0-9a-f ]+\t(\S+)(?:\t(.*))?$")
SYMBOL = re.compile(r"^[0-9a-f]+ <[^>]+>:\s*$")
MEMORY = re.compile(r"^(-?(?:0x[0-9a-f]+|\d+))\((\w+)\)$")
STORES = {"sb", "sh", "sw", "sd", "c.sw", "c.sd"}
CALLS = {"jal", "jalr", "call", "tail"}
BRANCHES = {"j", "jr", "ret", "beq", "bne", "blt", "bge", "bltu", "bgeu", "beqz", "bnez"}
MASK64 = (1 << 64) - 1


def number(text):
    return int(text, 0)


def sext32(value):
    value &= 0xFFFFFFFF
    return value - (1 << 32) if value & 0x80000000 else value


def console_stores(disassembly, console):
    """Addresses of the instructions that store to console (compared as 32-bit addresses)."""
    found = []
    regs = {"zero": 0}
    for line in disassembly.splitlines():
        if SYMBOL.match(line):
            regs = {"zero": 0}
            continue
        m = INSN.match(line)
        if not m:
            continue
        pc, op, operands = m.group(1), m.group(2), (m.group(3) or "").split("#")[0]
        args = [a.strip() for a in operands.split(",") if a.strip()]
        if op in STORES and len(args) == 2:
            mem = MEMORY.match(args[1])
            if mem and mem.group(2) in regs:
                if (regs[mem.group(2)] + number(mem.group(1))) & 0xFFFFFFFF == console:
                    found.append(int(pc, 16))
            continue
        if op in CALLS:
            regs = {"zero": 0}
            continue
        if op in BRANCHES or not args:
            continue
        rd, src = args[0], args[1:]
        # Two-operand forms (addi rd, rs, imm) and the compressed one-operand ones (rd, imm).
        base = src[0] if len(src) >= 2 else rd
        try:
            if op in ("lui", "c.lui"):
                value = sext32(number(src[0]) << 12)
            elif op in ("li", "c.li"):
                value = number(src[0])
            elif op in ("mv", "c.mv", "sext.w") and src[0] in regs:
                value = regs[src[0]] if op != "sext.w" else sext32(regs[src[0]])
            elif op in ("addi", "c.addi", "addiw", "c.addiw") and base in regs:
                value = regs[base] + number(src[-1])
                value = sext32(value) if op.endswith("w") else value
            elif op in ("slli", "c.slli") and base in regs:
                value = regs[base] << number(src[-1])
            else:
                value = None
        except (IndexError, ValueError):
            value = None
        if value is None:
            regs.pop(rd, None)
        else:
            regs[rd] = value & MASK64
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dis", required=True, help="objdump -d output of the BL1 ELF")
    parser.add_argument("--console", required=True, type=number, help="console register address")
    parser.add_argument("--expect", action="store_true", help="require console stores instead")
    args = parser.parse_args()
    with open(args.dis, encoding="utf-8", errors="replace") as fh:
        found = console_stores(fh.read(), args.console)
    where = ", ".join(f"0x{pc:08x}" for pc in found[:8])
    if args.expect and not found:
        print(f"{args.dis}: no store to the console at 0x{args.console:08x} found", file=sys.stderr)
        return 1
    if not args.expect and found:
        print(
            f"{args.dis}: stores to the console at 0x{args.console:08x}: {where}", file=sys.stderr
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
