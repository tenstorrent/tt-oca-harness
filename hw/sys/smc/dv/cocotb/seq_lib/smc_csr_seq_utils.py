# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Small helpers for real SEP_IN AXI CSR sequences."""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import (
    GPIO_INTF_STRIDE,
    I2C_CG_EN,
    gpio_intf_u32,
    smc_addr,
    smc_indexed_addr,
)
from .smc_base_test_seq import smc_base_test_seq
from .smc_efuse_vip_utils import EFUSE_BLOCKED_READ_DATA
from .smc_i2c_field_masks import (
    I2C_OVRD_SCLVAL,
    I2C_OVRD_SDAVAL,
    I2C_OVRD_TXOVRDEN,
    I2C_WRAP_CTRL_HOST,
)
from .smc_pad_table import pad_index
from .smc_rdl_regmap import rdl_register

#: A one on every bit of a 32-bit word.
ALL_ONES_WORD = 0xFFFF_FFFF
#: Strobe that enables only the top byte lane of a 32-bit word.
TOP_BYTE_LANE = 0b1000
#: Words `csr_pair_non_modifiable` loads into a register pair: different from
#: each other in every byte, so a swapped or dropped half shows.
PAIR_LO_WORD = 0x0123_4567
PAIR_HI_WORD = 0x89AB_CDEF


class SmcCsrSeq(smc_base_test_seq):
    """Base sequence with compact SEP_IN AXI CSR helpers."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.accesses = 0
        self.timeouts = 0
        # Accesses issued through a helper that TOLERATES a no-response
        # (`csr_read_bounded` / `csr_short_timeout`). Only these can ever make
        # `self.timeouts` non-zero: every other helper leaves `allow_timeout`
        # False, and the driver raises on a no-response before the sequence
        # regains control. Tracking them is what lets `assert_all_reachable`
        # tell a real reachability leg from one that cannot fail.
        self.bounded_accesses = 0

    async def csr_read(
        self, name: str, addr: int, expected: int | None = None, length: int = 4, prot: int = 0
    ) -> int:
        item = SmcSysAxiItem(f"rd_{name}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = length
        item.expected = expected
        item.prot = prot
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        return item.rdata

    async def csr_write(
        self, name: str, addr: int, data: int, length: int = 4, prot: int = 0
    ) -> None:
        item = SmcSysAxiItem(f"wr_{name}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = length
        item.wdata = data
        item.prot = prot
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1

    async def csr_write_strobed(
        self, name: str, addr: int, data: int, wstrb: int, length: int = 4, prot: int = 0
    ) -> None:
        """Write `data` at `addr` with only the byte lanes `wstrb` selects enabled.

        `data` is presented on every lane of the `length`-byte transfer, so a
        lane the strobe disables still carries its byte of `data`, where the
        strobe `csr_write` derives from the address puts zeros. A field on a
        disabled lane whose byte of `data` would change it therefore tells a
        strobe the register honoured from one it ignored.
        """
        item = SmcSysAxiItem(f"wr_{name}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = length
        item.wdata = data
        item.wstrb = wstrb
        item.prot = prot
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1

    async def csr_write_observed(
        self, name: str, addr: int, data: int, length: int = 4, wstrb: int | None = None
    ) -> int:
        """Write where no document gives the response, and return the response code.

        Nothing is compared: the caller logs the code. With `wstrb` the write
        carries `data` on every lane, as `csr_write_strobed` does.
        """
        item = SmcSysAxiItem(f"wr_{name}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = length
        item.wdata = data
        item.wstrb = wstrb
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        return item.resp_code

    async def csr_write_okay(
        self, name: str, addr: int, data: int, length: int = 4, wstrb: int | None = None
    ) -> None:
        """Write inside a block generated from SystemRDL, which has to answer OKAY.

        ``CHANGELOG.md``: "Register blocks answer SLVERR only past their end". A
        write that strobes part of a register, or that reaches a read-only one,
        is inside the block, so it answers OKAY whatever it leaves behind.
        """
        resp = await self.csr_write_observed(name, addr, data, length, wstrb)
        assert resp == 0, (
            f"{name} @ 0x{addr:08x}: a {length}-byte write of 0x{data:x} answered resp={resp}; "
            f"a generated register block answers OKAY up to its end"
        )

    async def rw_coresident(
        self,
        entries: list[tuple[str, int, int, int]],
        length: int = 4,
    ) -> None:
        """Write every ``(label, addr, pattern, restore)`` first, then read all back.

        The patterns and the addresses must be pairwise distinct: with the
        writes batched, a decode that collapses two of the addresses onto one
        register holds the last pattern written and the first readback fails.
        Every address is then restored and the restore read back exactly.
        """
        assert len({e[1] for e in entries}) == len(entries), "co-resident addresses not distinct"
        assert len({e[2] for e in entries}) == len(entries), "co-resident patterns not distinct"
        for label, addr, pattern, _restore in entries:
            await self.csr_write(f"{label}_PATTERN", addr, pattern, length=length)
        for label, addr, pattern, _restore in entries:
            await self.csr_read(f"{label}_PATTERN_RB", addr, expected=pattern, length=length)
        for label, addr, _pattern, restore in entries:
            await self.csr_write(f"{label}_RESTORE", addr, restore, length=length)
        for label, addr, _pattern, restore in entries:
            await self.csr_read(f"{label}_RESTORE_RB", addr, expected=restore, length=length)

    async def csr_read_many(self, regs: list[tuple[str, int, int | None]]) -> None:
        for name, addr, expected in regs:
            await self.csr_read(name, addr, expected)

    # Data word an AXI error slave returns alongside its error response. The
    # eFuse architecture document fixes it for the JTAG lifecycle error slave
    # (``hw/ip/efuse/doc/architecture.adoc``, JTAG access control: "the error
    # slave returns an SLVERR response with data value 0xbadcab1e") and the RDL
    # ``LOCKS`` description for a locked SMC_EFUSE_MAP shadow access;
    # ``EFUSE_BLOCKED_READ_DATA`` is the DV-owned copy of that word. Expecting
    # it from the other error-terminated windows the sweeps probe is a DV-owned
    # assumption, declared here rather than cited.
    ERR_SLAVE_SIGNATURE = EFUSE_BLOCKED_READ_DATA

    async def csr_read_err_signature(
        self,
        name: str,
        addr: int,
        length: int = 4,
        prot: int = 0,
        resp: int | None = None,
    ) -> int:
        """Read a window terminated by an AXI error slave and
        DETERMINISTICALLY assert its known error signature: the access must
        complete with an error response (SLVERR/DECERR, or exactly ``resp``
        when the scenario states the code) AND return ``ERR_SLAVE_SIGNATURE``,
        the data word every error slave in the design returns. Used for TB-side
        terminators (e.g. DTP CSR) and design-side error slaves."""
        mask = (1 << (length * 8)) - 1
        item = SmcSysAxiItem(f"rd_{name}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = length
        item.allow_error = True
        item.expect_error = True  # scoreboard also enforces the error response
        item.expected_resp = resp  # and the exact code when one is stated
        item.prot = prot
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None and item.resp_code > 1, (
            f"{name} @ 0x{addr:08x}: expected an error-slave response "
            f"(SLVERR/DECERR), got resp={item.resp_code} (rdata=0x{item.rdata:x})"
        )
        assert resp is None or item.resp_code == resp, (
            f"{name} @ 0x{addr:08x}: expected resp={resp}, got resp={item.resp_code} "
            f"(rdata=0x{item.rdata:x})"
        )
        got = item.rdata & mask
        assert got == (self.ERR_SLAVE_SIGNATURE & mask), (
            f"{name} @ 0x{addr:08x}: expected error-slave signature "
            f"0x{self.ERR_SLAVE_SIGNATURE & mask:0{length * 2}x}, got 0x{got:0{length * 2}x}"
        )
        return item.rdata

    async def csr_read_many_err_signature(self, regs: list[tuple[str, int, int | None]]) -> None:
        """Deterministic error-signature sweep over a reg table (see
        csr_read_err_signature)."""
        for name, addr, _expected in regs:
            await self.csr_read_err_signature(name, addr)

    async def csr_read_decerr_zero(self, name: str, addr: int, length: int = 4) -> int:
        """Read a window that must complete with an AXI error response
        (SLVERR/DECERR) and an all-zero data word.

        The zero is the word a register block that is not an error slave
        returns alongside its error: ``smc_sideband_protocol_smoke_test_seq``
        and ``smc_avsbus_interrupt_sources_test_seq`` read AVS_READBACK on an
        empty FIFO, where memmap.adoc fixes the zero and the call cites it.
        A window terminated by an error slave returns ``ERR_SLAVE_SIGNATURE``
        instead; use ``csr_read_err_signature`` there."""
        mask = (1 << (length * 8)) - 1
        item = SmcSysAxiItem(f"rd_{name}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = length
        item.allow_error = True
        item.expect_error = True
        item.expected = 0
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None and item.resp_code > 1, (
            f"{name} @ 0x{addr:08x}: expected DECERR/SLVERR, "
            f"got resp={item.resp_code} (rdata=0x{item.rdata:x})"
        )
        got = item.rdata & mask
        assert got == 0, f"{name} @ 0x{addr:08x}: expected rdata=0, got 0x{got:0{length * 2}x}"
        return item.rdata

    async def csr_read_expect_error(self, name: str, addr: int, length: int = 4) -> int:
        """Read a window that deterministically returns an AXI error response
        (SLVERR/DECERR) without asserting a data signature."""
        item = SmcSysAxiItem(f"rd_{name}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = length
        item.allow_error = True
        item.expect_error = True  # scoreboard also enforces the error response
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None and item.resp_code > 1, (
            f"{name} @ 0x{addr:08x}: expected an error response (SLVERR/DECERR), "
            f"got resp={item.resp_code} (rdata=0x{item.rdata:x})"
        )
        return item.rdata

    async def csr_write_expect_error(
        self,
        name: str,
        addr: int,
        data: int,
        length: int = 4,
        prot: int = 0,
        resp: int | None = None,
    ) -> int:
        """Write a register that must refuse it with an AXI error response
        (SLVERR/DECERR, or exactly ``resp`` when the scenario states the code).

        Returns the response code so the caller can report which refusal the
        DUT gave. The caller pairs this with a readback proving the refused
        write took no effect."""
        item = SmcSysAxiItem(f"wr_{name}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = addr
        item.length = length
        item.wdata = data
        item.allow_error = True
        item.expect_error = True  # scoreboard also enforces the error response
        item.expected_resp = resp  # and the exact code when one is stated
        item.prot = prot
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None and item.resp_code > 1, (
            f"{name} @ 0x{addr:08x}: expected an error response (SLVERR/DECERR), "
            f"got resp={item.resp_code}"
        )
        assert resp is None or item.resp_code == resp, (
            f"{name} @ 0x{addr:08x}: expected resp={resp}, got resp={item.resp_code}"
        )
        return item.resp_code

    async def csr_read_bounded(
        self,
        name: str,
        addr: int,
        length: int = 4,
        timeout_ns: int = 200,
        allow_error: bool = True,
    ) -> int:
        """Bounded read: tolerates timeout (no-decode), and DECERR unless
        ``allow_error=False``.

        Intended for coverage-gap CSR probes where the block may be
        clock-gated or absent from this bench and there is no
        AXI responder to send back OKAY/DECERR. Increments `timeouts` on
        no-response, `accesses` unconditionally. A positive control that must
        be answered passes ``allow_error=False`` so the scoreboard holds the
        completed read to OKAY.
        """
        item = SmcSysAxiItem(f"rd_{name}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = length
        item.allow_error = allow_error
        # allow_timeout: helper for unreachable CSR windows; caller must score
        # timeouts/accesses (second evidence). Default csr_read stays strict.
        item.allow_timeout = True
        item.timeout_ns = timeout_ns
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        self.bounded_accesses += 1
        if item.timed_out:
            self.timeouts += 1
        return item.rdata

    async def csr_write_readback(self, name: str, addr: int, data: int) -> None:
        await self.csr_write(name, addr, data)
        await self.csr_read(name, addr, expected=data)

    async def csr_pair_non_modifiable(self, lo_path: str, hi_path: str) -> int:
        """Read, then write, the pair `lo_path`/`hi_path`, each as one 64-bit AxCACHE 0 access.

        The pair must be two adjacent registers, read-write in all 32 bits,
        the first 8-byte aligned. 32-bit writes load PAIR_LO_WORD and
        PAIR_HI_WORD; the 64-bit read must return them in their halves, and a
        64-bit write of the two words swapped must land each in its register.
        Both 64-bit accesses must answer OKAY. The pair is then restored and
        read back. Twelve accesses; returns the pair's address.
        """
        lo, hi = rdl_register(lo_path), rdl_register(hi_path)
        assert lo.addr % 8 == 0 and hi.addr == lo.addr + 4, f"{lo_path}/{hi_path}: not a pair"
        assert lo.rw_mask == hi.rw_mask == ALL_ONES_WORD, f"{lo_path}/{hi_path}: not all RW"
        held = [await self.csr_read(f"{reg.path}:held", reg.addr) for reg in (lo, hi)]
        await self.csr_write(f"{lo_path}:load", lo.addr, PAIR_LO_WORD)
        await self.csr_write(f"{hi_path}:load", hi.addr, PAIR_HI_WORD)
        for op in (SmcSysAxiOp.READ, SmcSysAxiOp.WRITE):
            item = SmcSysAxiItem(f"{op.value}64_{lo_path}")
            item.op = op
            item.addr = lo.addr
            item.length = 8
            item.axi_cache = 0
            item.expected_resp = 0
            if op is SmcSysAxiOp.READ:
                item.expected = (PAIR_HI_WORD << 32) | PAIR_LO_WORD
            else:
                item.wdata = (PAIR_LO_WORD << 32) | PAIR_HI_WORD
            await self.start_item(item)
            await self.finish_item(item)
            self.accesses += 1
        await self.csr_read(f"{lo_path}:swapped", lo.addr, expected=PAIR_HI_WORD)
        await self.csr_read(f"{hi_path}:swapped", hi.addr, expected=PAIR_LO_WORD)
        for reg, word in zip((lo, hi), held):
            await self.csr_write(f"{reg.path}:restore", reg.addr, word)
            await self.csr_read(f"{reg.path}:restored", reg.addr, expected=word)
        return lo.addr

    async def csr_restore(self, name: str, addr: int, data: int = 0) -> None:
        await self.csr_write(f"{name}_RESTORE", addr, data)
        await self.csr_read(f"{name}_RESTORE", addr, expected=data)

    async def csr_short_timeout(self, name: str, addr: int, timeout_ns: int = 50) -> None:
        item = SmcSysAxiItem(f"timeout_rd_{name}")
        item.op = SmcSysAxiOp.READ
        item.addr = addr
        item.length = 4
        item.allow_timeout = True  # the assert below requires timed_out
        item.timeout_ns = timeout_ns
        await self.start_item(item)
        await self.finish_item(item)
        assert item.timed_out, f"{name} completed before the short timeout"
        self.accesses += 1
        self.bounded_accesses += 1
        self.timeouts += 1

    async def drain_axi(self, cycles: int = 200) -> None:
        await ClockCycles(cocotb.top.clk_smc_i, cycles)

    # --- DUT I2C0 controller register->pin proof (model-free real DUT gate) ---
    # SMC_BASE_CONFIG clock-gate + I2C0 ctrl/ovrd CSRs. Used by the SMBus/PMBus
    # tests (and mirrors smc_i2c_master_target_test) to gate on real DUT behaviour
    # rather than pure VIP-side protocol math.
    _I2C0_CLOCK_GATE_CONTROL = smc_addr("SMC_TOP_SMC_BASE_CONFIG_CLOCK_GATE_CONTROL_BASE_ADDR")
    _I2C0_CG_EN = I2C_CG_EN
    _I2C0_CTRL = smc_indexed_addr("SMC_TOP_SMC_I2C_WRAP_I2C_CTRL_REGS_I2C_CTRL_BASE_ADDR", 0)
    _I2C0_OVRD = smc_indexed_addr("SMC_TOP_SMC_I2C_WRAP_I2C_OVRD_BASE_ADDR", 0)
    # Built from the generated field masks (i2c_ctrl.rdl I2C_CTRL, i2c.rdl OVRD), so
    # a field that moves in the RDL moves here with it.
    _I2C0_CTRL_ENABLE = I2C_WRAP_CTRL_HOST
    _I2C0_OVRD_RELEASE = I2C_OVRD_TXOVRDEN | I2C_OVRD_SCLVAL | I2C_OVRD_SDAVAL
    _I2C0_OVRD_SCL_LOW = I2C_OVRD_TXOVRDEN | I2C_OVRD_SDAVAL
    _I2C0_OVRD_SDA_LOW = I2C_OVRD_TXOVRDEN | I2C_OVRD_SCLVAL
    _I2C0_OVRD_BOTH_LOW = I2C_OVRD_TXOVRDEN

    # Bound for the OVRD-write -> open-drain pad settle. The path is
    # CSR write ack (clk_smc) -> i2c_wrap OVRD -> GPIO pad mux -> the tb_top
    # open-drain resolver, i.e. a handful of clk_smc cycles plus the AXI-Lite
    # write completion the caller already awaited. Expiry is a FAILURE, never a
    # pass ([TIMEOUT-MUST-FAIL]).
    _I2C0_PAD_SETTLE_TIMEOUT_CYCLES = 400
    _I2C0_PAD_POLL_CYCLES = 2
    # After the expected level is first seen, require it to still hold this many
    # cycles later, so a one-cycle glitch that happens to match cannot be
    # accepted as the settled register->pin state.
    _I2C0_PAD_STABLE_CYCLES = 8

    async def _i2c0_check_line(self, name: str, exp_scl: int, exp_sda: int) -> None:
        """Bounded poll of the real I2C0 open-drain pad nets after an OVRD write.

        Polls ``tb_i2c0_scl`` / ``tb_i2c0_sda`` ([NO-BLIND-DELAY-SYNC]; the
        tb_top open-drain resolution of the DUT-driven pads) until they match the
        level the just-written OVRD value demands, then re-sample to confirm the
        level is stable. Expiry raises with the last observed state, so a pad
        that never reaches the commanded level FAILS the testcase instead of
        being masked by a longer delay.
        """
        dut = cocotb.top
        deadline = self._I2C0_PAD_SETTLE_TIMEOUT_CYCLES
        waited = 0
        scl = int(dut.tb_i2c0_scl.value)
        sda = int(dut.tb_i2c0_sda.value)
        while (scl, sda) != (exp_scl, exp_sda) and waited < deadline:
            await ClockCycles(dut.clk_smc_i, self._I2C0_PAD_POLL_CYCLES)
            waited += self._I2C0_PAD_POLL_CYCLES
            scl = int(dut.tb_i2c0_scl.value)
            sda = int(dut.tb_i2c0_sda.value)
        assert (scl, sda) == (exp_scl, exp_sda), (
            f"{name}: DUT-driven I2C0 pads never reached scl={exp_scl} "
            f"sda={exp_sda} within {deadline} clk_smc_i cycles after the OVRD "
            f"write (last observed scl={scl} sda={sda}); the I2C0 "
            f"register->pin path is broken, gated, or the pad mux is not on LSIO"
        )
        await ClockCycles(dut.clk_smc_i, self._I2C0_PAD_STABLE_CYCLES)
        scl_hold = int(dut.tb_i2c0_scl.value)
        sda_hold = int(dut.tb_i2c0_sda.value)
        assert (scl_hold, sda_hold) == (exp_scl, exp_sda), (
            f"{name}: DUT-driven I2C0 pads reached scl={exp_scl} sda={exp_sda} "
            f"but did not hold it for {self._I2C0_PAD_STABLE_CYCLES} clk_smc_i "
            f"cycles (now scl={scl_hold} sda={sda_hold}): a transient, not the "
            f"settled OVRD state"
        )
        cocotb.log.info(
            "%s: DUT-driven scl=%d sda=%d == expected (settled after %d "
            "clk_smc_i cycle(s), held %d)",
            name,
            scl_hold,
            sda_hold,
            waited,
            self._I2C0_PAD_STABLE_CYCLES,
        )

    # The integrator pad table (`doc/integrator/meta/ocah_gpio_table.csv`) gives
    # each I2C instance four consecutive pads, SCL, SDA, SMB_A and SMB_D, with
    # instance `i` starting at its "I2C[i] SCL" row. DATA_CTRL stride from GPIO0.
    _GPIO_INTF0_DATA_CTRL = smc_indexed_addr(
        "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_DATA_CTRL_BASE_ADDR", 0
    )
    _GPIO_INTF_STRIDE = GPIO_INTF_STRIDE
    _I2C0_SCL_PAD = pad_index("I2C[0] SCL")
    _GPIO_LSIO_SELECT = gpio_intf_u32("GPIO_INTF__DATA_CTRL__LSIO_SELECT_bm")
    _I2C_PADS_PER_INSTANCE = pad_index("I2C[1] SCL") - pad_index("I2C[0] SCL")

    async def arm_i2c_gpio_lsio(self, idx: int, label: str) -> None:
        """Select the I2C ``idx`` pad group for LSIO via GPIO DATA_CTRL.lsio_select.

        The group is the ``_I2C_PADS_PER_INSTANCE`` consecutive pads that start
        at the integrator pad table's "I2C[idx] SCL" row; each pad's DATA_CTRL
        is read back and rewritten with ``lsio_select`` set.
        """
        first = pad_index(f"I2C[{idx}] SCL")
        assert first == self._I2C0_SCL_PAD + idx * self._I2C_PADS_PER_INSTANCE, (
            f"the integrator pad table places I2C[{idx}] SCL on pad {first}, off the "
            f"{self._I2C_PADS_PER_INSTANCE}-pad stride from I2C[0] SCL ({self._I2C0_SCL_PAD})"
        )
        for pad in range(first, first + self._I2C_PADS_PER_INSTANCE):
            addr = self._GPIO_INTF0_DATA_CTRL + pad * self._GPIO_INTF_STRIDE
            cur = await self.csr_read(f"{label}_GPIO{pad}_SAVE", addr)
            await self.csr_write(
                f"{label}_GPIO{pad}_LSIO",
                addr,
                cur | self._GPIO_LSIO_SELECT,
            )

    async def _arm_i2c0_gpio_lsio(self, label: str) -> None:
        await self.arm_i2c_gpio_lsio(0, label)

    async def wait_i2c_bus_released(self, label: str = "I2C_BUS", max_polls: int = 2000) -> None:
        """Wait until the shared open-drain I2C bus reads high on both lines.

        Under ``+smc_i2c_shared_bus`` every instance resolves onto the one net
        the bench observes, so a released bus is the state every enabled
        instance agrees on. Expiry is a failure, never a pass.
        """
        dut = cocotb.top
        for _ in range(max_polls):
            scl = dut.tb_i2c0_scl.value
            sda = dut.tb_i2c0_sda.value
            if scl.is_resolvable and sda.is_resolvable and int(scl) == 1 and int(sda) == 1:
                return
            await ClockCycles(dut.clk_smc_i, 4)
        raise AssertionError(
            f"{label}: the shared I2C bus never released "
            f"(scl={dut.tb_i2c0_scl.value}, sda={dut.tb_i2c0_sda.value})"
        )

    async def wait_i2c0_lsio_ready(self, label: str = "I2C0_LSIO") -> None:
        """Wait until I2C0 pad sense tracks the OD bus (host can leave idle).

        When LSIO is inactive, gpio forces ``i2c_scl_i/sda_i`` to 0 even if the
        TB OD bus is high — the OpenTitan host then waits forever for SCL
        release (HOSTIDLE / FMT stuck).
        """
        dut = cocotb.top
        await self._arm_i2c0_gpio_lsio(label)
        if not hasattr(dut, "tb_i2c0_scl_i"):
            await ClockCycles(dut.clk_smc_i, 64)
            return
        for _ in range(2000):
            bus_scl = int(dut.tb_i2c0_scl.value)
            scl_i = int(dut.tb_i2c0_scl_i.value)
            en = int(dut.tb_i2c0_enable.value) if hasattr(dut, "tb_i2c0_enable") else -1
            # Sense path is what the host needs; enable may stay 0 on Verilator
            # (i2c_wrap OOB wipe) even after WRAP I2C_EN=1 + GPIO lsio_select.
            if bus_scl == 1 and scl_i == 1:
                cocotb.log.info("%s ready: bus_scl=1 scl_i=1 enable=%s", label, en)
                return
            await ClockCycles(dut.clk_smc_i, 4)
        en = int(dut.tb_i2c0_enable.value) if hasattr(dut, "tb_i2c0_enable") else -1
        raise AssertionError(
            f"{label}: I2C0 LSIO sense not ready "
            f"(en={en} "
            f"bus_scl={int(dut.tb_i2c0_scl.value)} "
            f"scl_i={int(dut.tb_i2c0_scl_i.value)} "
            f"sda_i={int(dut.tb_i2c0_sda_i.value)})"
        )

    async def prove_dut_i2c0_pins(self) -> None:
        """Real, model-free DUT gate: enable the DUT I2C0 controller over SEP_IN
        AXI and verify it physically drives the tb_i2c0_scl/sda pins through the
        OVRD register (register -> pin path). Fails if the DUT I2C0 controller is
        broken/absent or a CSR readback mismatches. Restores clock-gate + OVRD
        state before returning. (Same proof as smc_i2c_master_target_test.)"""
        cg = await self.csr_read("I2C0_CG_SAVE", self._I2C0_CLOCK_GATE_CONTROL)
        await self.csr_write("I2C0_UNGATE", self._I2C0_CLOCK_GATE_CONTROL, cg & ~self._I2C0_CG_EN)
        await self.csr_write("I2C0_CTRL_EN", self._I2C0_CTRL, self._I2C0_CTRL_ENABLE)
        await self.csr_read("I2C0_CTRL_EN_RB", self._I2C0_CTRL, expected=self._I2C0_CTRL_ENABLE)
        await self.csr_write("I2C0_OVRD_REL", self._I2C0_OVRD, self._I2C0_OVRD_RELEASE)
        await self._i2c0_check_line("i2c0_release", 1, 1)
        await self.csr_write("I2C0_OVRD_SCL_LOW", self._I2C0_OVRD, self._I2C0_OVRD_SCL_LOW)
        await self._i2c0_check_line("i2c0_scl_low", 0, 1)
        await self.csr_write("I2C0_OVRD_SDA_LOW", self._I2C0_OVRD, self._I2C0_OVRD_SDA_LOW)
        await self._i2c0_check_line("i2c0_sda_low", 1, 0)
        await self.csr_write("I2C0_OVRD_BOTH_LOW", self._I2C0_OVRD, self._I2C0_OVRD_BOTH_LOW)
        await self._i2c0_check_line("i2c0_both_low", 0, 0)
        await self.csr_write("I2C0_OVRD_REL_RESTORE", self._I2C0_OVRD, self._I2C0_OVRD_RELEASE)
        await self._i2c0_check_line("i2c0_release_restore", 1, 1)
        await self.csr_write("I2C0_CG_RESTORE", self._I2C0_CLOCK_GATE_CONTROL, cg)

    def assert_all_reachable(self, expected_accesses: int, block: str) -> None:
        """Gate a CSR sweep on MEASURED reachability, never on a self-count.

        Three legs. The first is the weakest and does not carry the claim on
        its own:

        1. ``accesses == expected`` -- loop integrity only. `accesses` is bumped
           unconditionally by every helper regardless of what the DUT did, so
           this can fail only on a short-circuited loop or a source edit; it is
           NOT reachability evidence and is not presented as such.
        2. scoreboard cross-check -- ``sys_axi_checks_seen`` is incremented by
           the *scoreboard* when it checks an item it received, and every such
           check asserts ``resp_ok``. Comparing it against the accesses this
           sequence issued therefore fails when the traffic never reached the
           scoreboard (mis-bound/disconnected analysis path), which the
           sequence's own counter cannot see ([NO-ZERO-ACTIVITY-PASS]).
        3. bounded-read reachability -- ``timeouts == 0``. `timeouts` is only
           ever non-zero for ``csr_read_bounded`` / ``csr_short_timeout``, the
           two helpers that tolerate a no-response; for a sweep that issued
           neither, ``timeouts == 0`` is a leg that cannot fail on any RTL. So
           it is asserted only when such an access actually ran, and otherwise
           reported as not-applicable rather than logged as a passing
           reachability check ([NO-DUMMY-DEAD-CODE]): on a strict sweep,
           reachability is enforced per-access by the driver (a no-response
           raises there), not here.
        """
        assert self.accesses == expected_accesses, (
            f"{block}: issued {self.accesses} accesses, expected "
            f"{expected_accesses} (loop integrity, not reachability)"
        )
        sb = getattr(getattr(self, "env", None), "scoreboard", None)
        assert sb is not None, (
            f"{block}: no scoreboard on this sequence's env, so the CSR traffic "
            f"cannot be corroborated independently of the sequence's own counter"
        )
        seen = sb.sys_axi_checks_seen + sb.sys_axi_reset_aborted_seen
        assert seen >= self.accesses, (
            f"{block}: the scoreboard saw only {seen} SYS "
            f"AXI item(s) but this sequence issued {self.accesses} access(es) -- "
            f"the traffic never reached the scoreboard, so none of it is checked "
            f"evidence"
        )
        if self.bounded_accesses:
            assert self.timeouts == 0, (
                f"{block}: {self.timeouts} of {self.bounded_accesses} bounded "
                f"read(s) got NO AXI response (periph route/decode unreachable "
                f"or CSR master would hang)"
            )
            cocotb.log.info(
                "%s: all %d access(es) checked by the scoreboard; %d of them "
                "tolerated a no-response and all of them answered.",
                block,
                expected_accesses,
                self.bounded_accesses,
            )
        else:
            cocotb.log.info(
                "%s: all %d access(es) checked by the scoreboard. No bounded "
                "read ran, so `timeouts == 0` would be a check that cannot "
                "fail and is NOT asserted here: on this path a no-response "
                "already raises in the AXI driver.",
                block,
                expected_accesses,
            )

    def assert_reachable_or_gated(
        self, expected_accesses: int, block: str, gated_note: str
    ) -> None:
        """Reachability gate for windows that are clock-gated or
        absent in this OSS bench (e.g. the CPU cluster before firmware
        boot, a Verilator/vendor-stubbed macro).

        Unlike ``assert_all_reachable`` this does not hard-fail on a no-response,
        because for these windows the block genuinely is not exercisable in this
        proxy bench -- forcing OKAY/DECERR here would invent coverage that does
        not exist. It still enforces the real, in-scope properties:

        * ``accesses == expected`` -- every probe returned (via response or a
          bounded timeout), so the sequence never deadlocked the shared CSR
          master, and
        * the reachable subset is response-gated (those reads DID get an AXI
          answer), giving genuine decode coverage for whatever is present.

        Any gated window is logged (not silently swallowed) so the register-level
        coverage this bench cannot take is visible rather than hidden behind a
        green vacuous ``accesses == N``.
        """
        assert self.accesses == expected_accesses, (
            f"{block}: issued {self.accesses} accesses, expected "
            f"{expected_accesses} (loop integrity, not reachability)"
        )
        # Same scoreboard cross-check as assert_all_reachable: the sequence's own
        # counter cannot tell that the traffic reached the checker at all.
        sb = getattr(getattr(self, "env", None), "scoreboard", None)
        assert sb is not None, (
            f"{block}: no scoreboard on this sequence's env, so the CSR traffic "
            f"cannot be corroborated independently of the sequence's own counter"
        )
        seen = sb.sys_axi_checks_seen + sb.sys_axi_reset_aborted_seen
        assert seen >= self.accesses, (
            f"{block}: the scoreboard saw only {seen} SYS "
            f"AXI item(s) but this sequence issued {self.accesses} access(es) -- "
            f"the traffic never reached the scoreboard"
        )
        reachable = self.accesses - self.timeouts
        if self.timeouts:
            cocotb.log.warning(
                "%s: %d/%d window(s) reachable; %d gated/absent in this OSS "
                "bring-up (%s). No-hang verified (every bounded probe returned); "
                "register-level decode deferred for the gated window(s).",
                block,
                reachable,
                expected_accesses,
                self.timeouts,
                gated_note,
            )
        else:
            cocotb.log.info(
                "%s: all %d window(s) reachable (AXI response received).",
                block,
                expected_accesses,
            )
