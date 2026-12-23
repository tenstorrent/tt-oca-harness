# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DMA shared configuration registers: storage, field independence, retention, aliases.

Specs hw/sys/smc/doc/dma.adoc, hw/sys/smc/doc/memmap.adoc, vendor idma overlay dma_ctrl.rdl.

The destination bytes of every copy are read through the SYS_OUT responder's backdoor.
A CONFIG write with the reserved bits [31:18] set must read back 0 in them.

The compute, MX and scale registers "only store their values" (dma.adoc): copies launched while
they hold patterns must still move their bytes, and "a command that enables a compute operation
(COMPUTE_CFG.COMPUTE_ENABLE set and COMPUTE_CFG.COMPUTE_OP non-zero) is refused: it launches
nothing and the read returns 0".
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time

from .smc_addr_map import _DMA_CTRL_H, DMA_CG_EN, reg_field_encode, smc_addr
from .smc_base_test_seq import wait_fuse_sense_done
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_dma_sanity_test_seq import (
    DMA_CONFIG_ENABLED_ND,
    INBOUND0_END,
    INBOUND0_FILTER_CONFIG,
    INBOUND0_START,
    OUTBOUND0_END,
    OUTBOUND0_FILTER_CONFIG,
    OUTBOUND0_START,
    PASS_ALL_CONFIG,
)

CLOCK_GATE_CONTROL = smc_addr("SMC_TOP_SMC_BASE_CONFIG_CLOCK_GATE_CONTROL_BASE_ADDR")
LOCAL_BASE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_LOCAL_BASE_BASE_ADDR")
GLOBAL_BASE = smc_addr("SMC_TOP_SMC_BASE_CONFIG_GLOBAL_BASE_BASE_ADDR")
GLOBAL_BASE_MASK = 0x00FF_FFFF_FFFF_FFFF

REG_NAMES = (
    "CONFIG",
    "DST_ADDRESS_LO",
    "DST_ADDRESS_HI",
    "SRC_ADDRESS_LO",
    "SRC_ADDRESS_HI",
    "LENGTH_LO",
    "LENGTH_HI",
    "DST_STRIDE_LO",
    "DST_STRIDE_HI",
    "SRC_STRIDE_LO",
    "SRC_STRIDE_HI",
    "NUM_REPETITIONS_LO",
    "NUM_REPETITIONS_HI",
)
ADDR = {n: smc_addr(f"SMC_TOP_DMA_CTRL_{n}_BASE_ADDR") for n in REG_NAMES}
HI_NAMES = tuple(n for n in REG_NAMES if n.endswith("_HI"))
DONE_0 = smc_addr("SMC_TOP_DMA_CTRL_DONE_0_BASE_ADDR")
NEXT_ID_0 = smc_addr("SMC_TOP_DMA_CTRL_NEXT_ID_0_BASE_ADDR")

CONFIG_MASK = 0x3_FFFF
CONFIG_BITS = 18
CONFIG_PATTERN = 0x2_A5A5
SRC_MAX_LLEN_SHIFT = 4
DST_MAX_LLEN_SHIFT = 7

WINDOW = 0x0200_0000
GUARD = 8
GUARD_BYTE = 0xEE
POISON = 0xA5
POLL_LIMIT = 1000
POLL_CYCLES = 20
LINEAR_SRC = WINDOW + 0x100
LINEAR_DST = WINDOW + 0x200
ND_SRC = WINDOW + 0x400
ND_DST = WINDOW + 0x600
ROW_BYTES = 8
ND_SRC_STRIDE = 0x10
ND_DST_STRIDE = 0x20
STORED_SRC = WINDOW + 0x1000
STORED_DST = WINDOW + 0x2000
STORED_STEP = 0x108
REFUSED_SRC = WINDOW + 0x3000
REFUSED_DST = WINDOW + 0x3400
# The refused descriptor is legal for every defined operation, so that only the missing operation
# refuses it. The vendor idma_reg.rdl states the rules: non-zero transpose dimensions
# (compute_cfg), source blocks of 128, 64 or 32 bytes for the MX operations (compute_op), element
# format 0 or 1 (mx_cfg), and a 64-byte aligned scale address and stride. The 8-byte alignment of
# the addresses and strides of an MX launch is stated only by the launch check in idma_reg64_2d.
REFUSED_ROW_BYTES = 128
REFUSED_STRIDE = 0x108
# A copy of the same shape retires well inside this many cycles.
REFUSED_CYCLES = 1000

STORED_NAMES = (
    "COMPUTE_CFG",
    "MX_CFG",
    "SCALE_ADDRESS_LO",
    "SCALE_ADDRESS_HI",
    "SCALE_STRIDE_LO",
    "SCALE_STRIDE_HI",
)
STORED_ADDR = {n: smc_addr(f"SMC_TOP_DMA_CTRL_{n}_BASE_ADDR") for n in STORED_NAMES}


def _own_pattern(index: int) -> int:
    return (0x9E37_79B9 * (index + 1)) & 0xFFFF_FFFF | 1


def _compute_cfg(enable: int, op: int, mode: int, tensor_m: int, tensor_n: int, compact: int):
    return reg_field_encode(
        _DMA_CTRL_H,
        "DMA_CTRL",
        "COMPUTE_CFG",
        compute_enable=enable,
        compute_op=op,
        transpose_mode=mode,
        transpose_tensor_m=tensor_m,
        transpose_tensor_n=tensor_n,
        transpose_compact=compact,
    )


def _mx_cfg(poison_dis: int, rceil: int, elem_fmt: int, group: int) -> int:
    return reg_field_encode(
        _DMA_CTRL_H,
        "DMA_CTRL",
        "MX_CFG",
        mx_poison_dis=poison_dis,
        mx_rceil=rceil,
        mx_elem_fmt=elem_fmt,
        mx_group=group,
    )


def _stored_legs() -> list[tuple[str, dict[str, int]]]:
    """Register sets that do not enable a compute operation; every field takes both levels."""
    a, b = 0xA5A5_5A5A, 0x5A5A_A5A5
    transpose = (_compute_cfg(0, 1, 1, 0xA5A, 0x5A5, 1), _compute_cfg(0, 1, 2, 0x5A5, 0xA5A, 0))
    mx = (_mx_cfg(1, 0, 1, 1), _mx_cfg(0, 1, 2, 0))
    rows = (
        ("TRANSPOSE_A", transpose[0], mx[0], a, b),
        ("TRANSPOSE_B", transpose[1], mx[1], b, a),
        ("MXQUANT", _compute_cfg(0, 2, 0, 0, 0, 0), mx[0], a, b),
        ("MXDEQUANT", _compute_cfg(0, 5, 0, 0, 0, 0), mx[1], b, a),
        ("ENABLE_NO_OP", _compute_cfg(1, 0, 3, 0xFFF, 0xFFF, 1), mx[0], a, b),
        ("CLEARED", 0, 0, 0, 0),
    )
    return [
        (
            name,
            {
                "COMPUTE_CFG": cfg,
                "MX_CFG": mx_word,
                "SCALE_ADDRESS_LO": addr,
                "SCALE_ADDRESS_HI": addr ^ 0xFFFF_FFFF if addr else 0,
                "SCALE_STRIDE_LO": stride,
                "SCALE_STRIDE_HI": stride ^ 0xFFFF_FFFF if stride else 0,
            },
        )
        for name, cfg, mx_word, addr, stride in rows
    ]


class smc_dma_csr_config_test_seq(SmcCsrSeq):
    """Storage, field independence, retention and alias reachability of the DMA registers."""

    def __init__(self, name: str = "smc_dma_csr_config_test_seq") -> None:
        super().__init__(name)
        self.steps: list[tuple[str, int]] = []
        self.chk_steps: list[tuple[str, str]] = []
        self.chk_ids: list[str] = []
        self.waits: list[tuple[str, int, str]] = []
        self.next_expected_id = 0

    def _mark(self, step: str) -> None:
        self.steps.append((step, int(get_sim_time("ps"))))

    def _chk(self, step: str, chk_id: str, text: str) -> None:
        assert self.steps and self.steps[-1][0] == step, f"{chk_id} printed before {step} ended"
        self.chk_steps.append((step, chk_id))
        self.chk_ids.append(chk_id)
        cocotb.log.info("%s: %s", chk_id, text)

    @property
    def _responder(self):
        responder = self.cfg.sys_out_mem
        assert responder is not None, "SYS_OUT responder not bound"
        return responder

    async def _write_all(self, tag: str, values: dict[str, int]) -> None:
        for name in REG_NAMES:
            await self.csr_write(f"{tag}_{name}", ADDR[name], values[name])

    async def _read_all(self, tag: str, want: dict[str, int]) -> dict[str, int]:
        got: dict[str, int] = {}
        for name in REG_NAMES:
            got[name] = await self.csr_read(f"{tag}_{name}", ADDR[name])
        for name in REG_NAMES:
            assert got[name] == want[name], (
                f"{tag}: {name} reads 0x{got[name]:08x}, expected 0x{want[name]:08x}; "
                f"readback { ({n: f'0x{v:08x}' for n, v in got.items()}) }"
            )
        return got

    async def _s1(self) -> None:
        dut = cocotb.top
        await wait_fuse_sense_done()
        cg = await self.csr_read("CLOCK_GATE_CONTROL_RD", CLOCK_GATE_CONTROL, length=8)
        await self.csr_write("DMA_CG_EN_CLEAR", CLOCK_GATE_CONTROL, cg & ~DMA_CG_EN, length=8)
        cg_rb = await self.csr_read("CLOCK_GATE_CONTROL_RB", CLOCK_GATE_CONTROL, length=8)
        assert cg_rb & DMA_CG_EN == 0, f"dma_cg_en still set: CLOCK_GATE_CONTROL=0x{cg_rb:x}"
        for name, addr, value in (
            ("IN_START", INBOUND0_START, 0),
            ("IN_END", INBOUND0_END, GLOBAL_BASE_MASK),
            ("IN_CFG", INBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG),
            ("OUT_START", OUTBOUND0_START, 0),
            ("OUT_END", OUTBOUND0_END, GLOBAL_BASE_MASK),
            ("OUT_CFG", OUTBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG),
        ):
            await self.csr_write(f"PASS_{name}", addr, value, length=8)
        self.next_expected_id = await self.csr_read("DONE_BASE", DONE_0)
        await ClockCycles(dut.clk_smc_i, 2)
        self._mark("S1")

    async def _s2(self) -> str:
        want = {name: _own_pattern(i) for i, name in enumerate(REG_NAMES)}
        want["CONFIG"] = 0x5A5
        assert len(set(want.values())) == len(REG_NAMES), "own patterns are not distinct"
        await self._write_all("OWN_WR", want)
        await self._read_all("OWN_RD", want)
        self._mark("S2")
        return (
            f"{len(REG_NAMES)} registers each read back their own pattern after all were written: "
            + ",".join(f"{n}=0x{want[n]:08x}" for n in REG_NAMES)
        )

    async def _s3(self) -> str:
        seen = []
        for i, name in enumerate(HI_NAMES):
            value = 0xFF00_0000 | ((0x11 * (i + 1)) << 8) | (i + 1)
            await self.csr_write(f"HI_WR_{name}", ADDR[name], value)
            got = await self.csr_read(f"HI_RD_{name}", ADDR[name])
            assert got == value, (
                f"{name} reads 0x{got:08x} after writing 0x{value:08x}; "
                f"bits [31:24] 0x{got >> 24:02x} expected 0x{value >> 24:02x}"
            )
            seen.append(f"{name}=0x{got:08x}")
        self._mark("S3")
        return f"{len(HI_NAMES)} HI registers read back all 32 bits incl. [31:24]: " + ",".join(
            seen
        )

    async def _s4(self) -> str:
        reserved_or = 0
        writes = 0

        async def sweep(value: int) -> None:
            nonlocal reserved_or, writes
            await self.csr_write(f"CFG_WR_0x{value:05x}", ADDR["CONFIG"], value)
            got = await self.csr_read(f"CFG_RD_0x{value:05x}", ADDR["CONFIG"])
            assert got & CONFIG_MASK == value, (
                f"CONFIG wrote 0x{value:05x}, bits [17:0] read 0x{got & CONFIG_MASK:05x} "
                f"(full 0x{got:08x})"
            )
            reserved_or |= got & ~CONFIG_MASK & 0xFFFF_FFFF
            writes += 1

        for bit in range(CONFIG_BITS):
            await sweep(1 << bit)
        for n in range(8):
            await sweep(n << SRC_MAX_LLEN_SHIFT)
        for n in range(8):
            await sweep(n << DST_MAX_LLEN_SHIFT)
        reserved_value = CONFIG_PATTERN | ~CONFIG_MASK & 0xFFFF_FFFF
        await self.csr_write("CFG_WR_RESERVED", ADDR["CONFIG"], reserved_value)
        got = await self.csr_read("CFG_RD_RESERVED", ADDR["CONFIG"])
        assert got & ~CONFIG_MASK & 0xFFFF_FFFF == 0, (
            f"CONFIG wrote 0x{reserved_value:08x}, reserved bits [31:18] read "
            f"0x{got & ~CONFIG_MASK & 0xFFFF_FFFF:08x} (full 0x{got:08x})"
        )
        assert got & CONFIG_MASK == CONFIG_PATTERN, (
            f"CONFIG bits [17:0] read 0x{got & CONFIG_MASK:05x}, want 0x{CONFIG_PATTERN:05x}"
        )
        self._mark("S4")
        return (
            f"{writes} CONFIG writes (bits 0..17 alone, SRC_MAX_LLEN 0..7, DST_MAX_LLEN 0..7) "
            f"read back exactly in bits [17:0] with reserved bits [31:18] OR 0x{reserved_or:08x}; "
            f"a write of 0x{reserved_value:08x} with bits [31:18] set read back 0x{got:08x}, "
            f"reserved bits 0 (dma_ctrl.rdl defines CONFIG [17:0] only)"
        )

    def _seed(
        self,
        src: int,
        dst: int,
        rows: int,
        src_stride: int,
        dst_stride: int,
        row_bytes: int = ROW_BYTES,
    ) -> bytes:
        payload = b""
        for r in range(rows):
            row = bytes(((src + r * src_stride + i) * 7 + 0x31) & 0xFF for i in range(row_bytes))
            self._responder.write(src + r * src_stride, row)
            self._responder.write(dst + r * dst_stride, bytes([POISON]) * row_bytes)
            payload += row
        self._responder.write(dst - GUARD, bytes([GUARD_BYTE]) * GUARD)
        end = dst + (rows - 1) * dst_stride + row_bytes
        self._responder.write(end, bytes([GUARD_BYTE]) * GUARD)
        return payload

    def _compare(
        self,
        name: str,
        payload: bytes,
        dst: int,
        rows: int,
        dst_stride: int,
        row_bytes: int = ROW_BYTES,
    ) -> None:
        for r in range(rows):
            got = bytes(self._responder.read(dst + r * dst_stride, row_bytes))
            want = payload[r * row_bytes : (r + 1) * row_bytes]
            assert got == want, f"{name}: row {r} holds {got.hex()}, expected {want.hex()}"
        before = bytes(self._responder.read(dst - GUARD, GUARD))
        after = bytes(self._responder.read(dst + (rows - 1) * dst_stride + row_bytes, GUARD))
        guard = bytes([GUARD_BYTE]) * GUARD
        assert before == guard and after == guard, f"{name}: guard bytes changed"

    async def _copy(
        self,
        name: str,
        rows: int,
        src_stride: int,
        dst_stride: int,
        src: int,
        dst: int,
        row_bytes: int = ROW_BYTES,
    ) -> str:
        payload = self._seed(src, dst, rows, src_stride, dst_stride, row_bytes)
        want = {
            "CONFIG": DMA_CONFIG_ENABLED_ND,
            "DST_ADDRESS_LO": dst,
            "DST_ADDRESS_HI": 0,
            "SRC_ADDRESS_LO": src,
            "SRC_ADDRESS_HI": 0,
            "LENGTH_LO": row_bytes,
            "LENGTH_HI": 0,
            "DST_STRIDE_LO": dst_stride,
            "DST_STRIDE_HI": 0,
            "SRC_STRIDE_LO": src_stride,
            "SRC_STRIDE_HI": 0,
            "NUM_REPETITIONS_LO": rows,
            "NUM_REPETITIONS_HI": 0,
        }
        await self._write_all(f"{name}_PROG", want)
        # Reading NEXT_ID launches the programmed descriptor.
        copy_id = await self.csr_read(f"{name}_NEXT_ID", NEXT_ID_0)
        assert copy_id == self.next_expected_id + 1, (
            f"{name}: NEXT_ID returned {copy_id} after DONE {self.next_expected_id}"
        )
        done = -1
        for _ in range(POLL_LIMIT):
            done = await self.csr_read(f"{name}_DONE", DONE_0)
            if done == copy_id:
                break
            assert done < copy_id, f"{name}: DONE_0 reads {done}, past its id {copy_id}"
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        else:
            raise AssertionError(
                f"{name}: DONE_0 reached {done}, not id {copy_id} within {POLL_LIMIT} polls"
            )
        self.next_expected_id = copy_id
        self._compare(name, payload, dst, rows, dst_stride, row_bytes)
        await self._read_all(f"{name}_RD", want)
        return f"{name} id={copy_id} DONE_0={done}"

    async def _s5(self) -> str:
        linear = await self._copy("LINEAR", 1, 0x40, 0x80, LINEAR_SRC, LINEAR_DST)
        nd = await self._copy("ND2", 2, ND_SRC_STRIDE, ND_DST_STRIDE, ND_SRC, ND_DST)
        self._mark("S5")
        self.waits.append(("DONE_0_poll", POLL_LIMIT, f"DONE_0={self.next_expected_id}"))
        return (
            f"{linear} and {nd} retired and delivered their destination bytes; all "
            f"{len(REG_NAMES)} registers read the programmed value after each"
        )

    async def _s6(self) -> str:
        gb = await self.csr_read("GLOBAL_BASE_RD", GLOBAL_BASE, length=8)
        base = gb & GLOBAL_BASE_MASK
        local_base = await self.csr_read("LOCAL_BASE_RD", LOCAL_BASE, length=8)
        local_base &= GLOBAL_BASE_MASK

        def alias(addr: int) -> int:
            return base + (addr - local_base)

        a, b = "LENGTH_LO", "SRC_STRIDE_HI"
        v1, v2 = 0xA5C3_1E78, 0x1B2D_4F69
        await self.csr_write("ALIAS_LOCAL_WR", ADDR[a], v1)
        g1 = await self.csr_read("ALIAS_GLOBAL_RD", alias(ADDR[a]))
        assert g1 == v1, f"{a} written local 0x{v1:08x}, global alias reads 0x{g1:08x}"
        await self.csr_write("ALIAS_GLOBAL_WR", alias(ADDR[b]), v2)
        l2 = await self.csr_read("ALIAS_LOCAL_RD", ADDR[b])
        assert l2 == v2, f"{b} written global 0x{v2:08x}, local alias reads 0x{l2:08x}"
        self._mark("S6")
        return (
            f"{a} written at 0x{ADDR[a]:08x} read 0x{g1:08x} at 0x{alias(ADDR[a]):x}; "
            f"{b} written at 0x{alias(ADDR[b]):x} read 0x{l2:08x} at 0x{ADDR[b]:08x}; "
            f"GLOBAL_BASE=0x{base:x}"
        )

    async def _write_stored(self, tag: str, values: dict[str, int]) -> None:
        """Write the compute, MX and scale registers and read every one back."""
        for name in STORED_NAMES:
            await self.csr_write(f"{tag}_{name}", STORED_ADDR[name], values[name])
        await self._check_stored(f"{tag}_RB", values)

    async def _check_stored(self, tag: str, values: dict[str, int]) -> None:
        for name in STORED_NAMES:
            got = await self.csr_read(f"{tag}_{name}", STORED_ADDR[name])
            assert got == values[name], (
                f"{tag}: {name} reads 0x{got:08x}, expected the stored 0x{values[name]:08x}"
            )

    async def _s7(self) -> str:
        seen = []
        for n, (name, values) in enumerate(_stored_legs()):
            await self._write_stored(name, values)
            src = STORED_SRC + n * STORED_STEP
            dst = STORED_DST + n * STORED_STEP
            result = await self._copy(name, 2, ND_SRC_STRIDE, ND_DST_STRIDE, src, dst)
            await self._check_stored(f"{name}_AFTER", values)
            seen.append(f"{result} COMPUTE_CFG=0x{values['COMPUTE_CFG']:08x}")
        self._mark("S7")
        return (
            f"{len(seen)} copies of 2 rows of {ROW_BYTES} bytes delivered the source bytes while "
            f"the compute, MX and scale registers held patterns that enable no operation, and the "
            f"registers read the written values before and after each: " + "; ".join(seen)
        )

    async def _s8(self) -> str:
        rows = 2
        await self._write_stored("REFUSED_STORED", dict.fromkeys(STORED_NAMES, 0))
        self._seed(
            REFUSED_SRC, REFUSED_DST, rows, REFUSED_STRIDE, REFUSED_STRIDE, REFUSED_ROW_BYTES
        )
        await self._write_all(
            "REFUSED_PROG",
            {
                "CONFIG": DMA_CONFIG_ENABLED_ND,
                "DST_ADDRESS_LO": REFUSED_DST,
                "DST_ADDRESS_HI": 0,
                "SRC_ADDRESS_LO": REFUSED_SRC,
                "SRC_ADDRESS_HI": 0,
                "LENGTH_LO": REFUSED_ROW_BYTES,
                "LENGTH_HI": 0,
                "DST_STRIDE_LO": REFUSED_STRIDE,
                "DST_STRIDE_HI": 0,
                "SRC_STRIDE_LO": REFUSED_STRIDE,
                "SRC_STRIDE_HI": 0,
                "NUM_REPETITIONS_LO": rows,
                "NUM_REPETITIONS_HI": 0,
            },
        )
        ops = range(1, 16)
        for op in ops:
            # one-byte elements: M is the row count, N the elements in a row
            cfg = _compute_cfg(1, op, 0, rows, REFUSED_ROW_BYTES, 0)
            await self.csr_write(f"REFUSED_OP{op}", STORED_ADDR["COMPUTE_CFG"], cfg)
            await self.csr_read(f"REFUSED_OP{op}_RB", STORED_ADDR["COMPUTE_CFG"], expected=cfg)
            got = await self.csr_read(f"REFUSED_OP{op}_NEXT_ID", NEXT_ID_0)
            assert got == 0, (
                f"COMPUTE_CFG=0x{cfg:08x} (enable, operation {op}): NEXT_ID_0 returned {got}, "
                f"expected 0 for a refused command"
            )
        await ClockCycles(cocotb.top.clk_smc_i, REFUSED_CYCLES)
        done = await self.csr_read("REFUSED_DONE", DONE_0)
        assert done == self.next_expected_id, (
            f"DONE_0 reads {done} after the refused commands, expected {self.next_expected_id}"
        )
        # The refused descriptor's rows still hold the poison the seed wrote.
        self._compare(
            "REFUSED",
            bytes([POISON]) * rows * REFUSED_ROW_BYTES,
            REFUSED_DST,
            rows,
            REFUSED_STRIDE,
            REFUSED_ROW_BYTES,
        )
        await self.csr_write("REFUSED_CLEAR", STORED_ADDR["COMPUTE_CFG"], 0)
        live = await self._copy(
            "AFTER_REFUSED",
            rows,
            REFUSED_STRIDE,
            REFUSED_STRIDE,
            REFUSED_SRC,
            REFUSED_DST,
            REFUSED_ROW_BYTES,
        )
        self._mark("S8")
        return (
            f"{rows} rows of {REFUSED_ROW_BYTES} bytes: with COMPUTE_ENABLE set and COMPUTE_OP "
            f"{ops[0]}..{ops[-1]} each NEXT_ID_0 read "
            f"returned 0, DONE_0 stayed {done} for {REFUSED_CYCLES} cycles and the destination "
            f"rows kept 0x{POISON:02x}; with COMPUTE_CFG 0 the same descriptor copied ({live})"
        )

    async def body(self) -> None:
        await self._s1()
        self._chk("S2", "CHK-DMA-CSR-OWN-VALUE", await self._s2())
        self._chk("S3", "CHK-DMA-CSR-HI-FULL32", await self._s3())
        self._chk("S4", "CHK-DMA-CSR-CONFIG-FIELDS", await self._s4())
        self._chk("S5", "CHK-DMA-CSR-RETAIN-AFTER-COPY", await self._s5())
        self._chk("S6", "CHK-DMA-CSR-GLOBAL-ALIAS", await self._s6())
        self._chk("S7", "CHK-DMA-CSR-COMPUTE-STORED", await self._s7())
        self._chk("S8", "CHK-DMA-CSR-COMPUTE-REFUSED", await self._s8())
        self._nonvac()

    def _nonvac(self) -> None:
        order = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8"]
        assert [s for s, _ in self.steps] == order, f"step order {self.steps}"
        stamps = [ps for _, ps in self.steps]
        assert all(b > a for a, b in zip(stamps, stamps[1:])), f"stamps not increasing {stamps}"
        want = [
            ("S2", "CHK-DMA-CSR-OWN-VALUE"),
            ("S3", "CHK-DMA-CSR-HI-FULL32"),
            ("S4", "CHK-DMA-CSR-CONFIG-FIELDS"),
            ("S5", "CHK-DMA-CSR-RETAIN-AFTER-COPY"),
            ("S6", "CHK-DMA-CSR-GLOBAL-ALIAS"),
            ("S7", "CHK-DMA-CSR-COMPUTE-STORED"),
            ("S8", "CHK-DMA-CSR-COMPUTE-REFUSED"),
        ]
        assert self.chk_steps == want, f"checker lines {self.chk_steps}"
        cocotb.log.info(
            "CHK-NONVAC: ordered fence checker lines in step order, step stamps strictly "
            "increasing, each line after its own compare; checker lines %s; stamps %s",
            ",".join(self.chk_ids),
            ",".join(f"{s}={ps}" for s, ps in self.steps),
        )
