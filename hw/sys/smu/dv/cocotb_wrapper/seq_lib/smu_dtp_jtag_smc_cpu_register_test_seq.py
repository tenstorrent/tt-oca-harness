# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC CPU_CTRL SCRATCH_15 and SCRATCH_14 via fabric JTAG2AXI (SEP=1, no Force).

S1: After TCK sync, ``tb_smc_jtag2axi_security_disable`` is 0.
S2: DEBUG_CONTROL boot_stall=1 / ovrd=1 so ROM cannot race the mailbox.
S3: for each of two patterns, write the pattern to SCRATCH_15, write its complement to
    SCRATCH_14, then read SCRATCH_15 and SCRATCH_14. The bridge's data register may hold the
    last word written or read (no document says what it holds after a write), so each read
    asks for a word that differs from the word the bridge handled just before it: a bridge
    that returns that word for a read, or a decode that lands both writes in one register,
    fails the compare. Each read is taken with the response pins of the bridge's port into
    the SMC and must show exactly one R handshake with RRESP OKAY
    (``hw/ip/jtag/jtag_ptap/doc/architecture.adoc``, "AXI Transfers": one transfer at a
    time, one beat each). The per-pattern ``J2A RD pair`` lines are log output, not checks.
    SCRATCH_0 is the live boot ROM PASS mailbox; do not use it.

``hw/sys/smc/regs/blocks/cpu_ctrl/cpu_ctrl.rdl`` gives SCRATCH[16] a software read/write
``data`` field in bits 31:0. Bench premise: with the boot stalled in S2 nothing but this
leaf writes SCRATCH_14 or SCRATCH_15.

Addresses from ``smc_addr.h``. No Force.

Not claimed: SPM; series modes; Force-closed gate; OTP J2A. The R handshake is counted at
the port and is not tied to the read address, and RDATA at the port is not sampled.
"""

from __future__ import annotations

import cocotb
from dtp_types import DTP_EXPECTED_DTMCS
from ocah_axi_vip import RESP_OKAY
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import smc_indexed_addr
from seq_lib.smu_jtag_helpers import (
    DTP_DEFAULT_IDCODE,
    J2A_STATUS_SUCCESS,
    SMC_DBG_AXSIZE_4B,
    jtag2axi_single_read,
    jtag2axi_single_write,
    make_smu_jtag_tap,
    pack_debug_control,
    require_jtag_tdo_resolved,
    sample_smc_dbg_responses,
    smc_dbg_response,
)

SCRATCH_15 = smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_SCRATCH_BASE_ADDR", 15)
#: The neighbour that holds the complement of each pattern while SCRATCH_15 is read back.
SCRATCH_14 = smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_SCRATCH_BASE_ADDR", 14)
PATTERNS = (0xDEAD_BEEF, 0x1234_5678)
MASK32 = 0xFFFF_FFFF
OTP_POLL = 128


class smu_dtp_jtag_smc_cpu_register_test_seq:
    """CPU_CTRL SCRATCH_15 and SCRATCH_14 two-pattern R/W; gate open on the SEP=1 wrapper."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.s1_ok = False
        self.s2_ok = False
        self.s3_ok = False

    def _log(self, msg: str) -> None:
        cocotb.log.info(msg)

    def _sample_int(self, name: str) -> int:
        pin = getattr(self.dut, name, None)
        if pin is None:
            raise AssertionError(f"{name} unobservable on OSS tb_top")
        val = pin.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on {name}: {val}")
        return int(val)

    async def _wr32(self, jtag, addr: int, data: int) -> None:
        st, _ = await jtag2axi_single_write(
            jtag,
            addr,
            data,
            wstrb=0x0F,
            size=SMC_DBG_AXSIZE_4B,
            poll_limit=OTP_POLL,
            require_complete=True,
        )
        if st != J2A_STATUS_SUCCESS:
            raise AssertionError(
                f"J2A WR32 SCRATCH @0x{addr:08x} status={st} want SUCCESS={J2A_STATUS_SUCCESS}"
            )
        self._log(f"J2A WR32 SCRATCH @0x{addr:08x} data=0x{data:08x} status=SUCCESS")

    async def _rd32(self, jtag, addr: int) -> int:
        st, rdata = await jtag2axi_single_read(
            jtag,
            addr,
            size=SMC_DBG_AXSIZE_4B,
            poll_limit=OTP_POLL,
            require_complete=True,
        )
        if st != J2A_STATUS_SUCCESS:
            raise AssertionError(
                f"J2A RD32 SCRATCH @0x{addr:08x} status={st} want SUCCESS={J2A_STATUS_SUCCESS}"
            )
        return int(rdata) & MASK32

    async def _rd32_port(self, jtag, addr: int) -> tuple[int | None, int]:
        """One read with the RRESP of the single R handshake the bridge port completed for it.

        The code is None when the port completed no R handshake during the read, or more than
        one (smc_dbg_response).
        """
        port = sample_smc_dbg_responses(self.dut)
        value = await self._rd32(jtag, addr)
        code = smc_dbg_response(port, sample_smc_dbg_responses(self.dut), read=True)
        return code, value

    async def run(self) -> None:
        sb = self.test.env.scoreboard
        jtag = make_smu_jtag_tap(self.dut, self.cfg.jtag_period_ns)
        await jtag.reset_tap()
        await jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await jtag.step_tms(0)

        idcode = await jtag.read_idcode()
        if idcode != DTP_DEFAULT_IDCODE:
            raise AssertionError(f"IDCODE want 0x{DTP_DEFAULT_IDCODE:x} got 0x{idcode:08x}")
        sb.expect_eq(
            "CHK-CPU-REG-JTAG-READY", idcode, DTP_DEFAULT_IDCODE, evidence="CHK-CPU-REG-JTAG-READY"
        )

        gate = self._sample_int("tb_smc_jtag2axi_security_disable") & 1
        if gate != 0:
            raise AssertionError(f"SMC J2A still gated after TCK sync: security_disable={gate}")
        dtmcs = int(await jtag.read("SMC_DTMCS"))
        require_jtag_tdo_resolved("SMC J2A DTMCS")
        if dtmcs != DTP_EXPECTED_DTMCS:
            raise AssertionError(f"SMC J2A DTMCS=0x{dtmcs:08x} want 0x{DTP_EXPECTED_DTMCS:08x}")
        self.s1_ok = True
        self._log(f"CHK-CPU-REG-GATE-OPEN disable={gate} dtmcs=0x{dtmcs:08x}")
        sb.expect_eq(
            "CHK-CPU-REG-GATE-OPEN",
            (gate, dtmcs),
            (0, DTP_EXPECTED_DTMCS),
            evidence="CHK-CPU-REG-GATE-OPEN",
        )

        stall = pack_debug_control(boot_stall=1, boot_stall_ovrd=1)
        await jtag.write("DEBUG_CONTROL", stall)
        require_jtag_tdo_resolved("DEBUG_CONTROL stall")
        rb = int(await jtag.read("DEBUG_CONTROL", shift_value=stall)) & 0x1F
        if rb != stall:
            raise AssertionError(f"DEBUG_CONTROL readback=0x{rb:02x} want 0x{stall:02x}")
        self.s2_ok = True
        self._log(f"CHK-CPU-REG-STALL DEBUG_CONTROL=0x{rb:02x} boot_stall=1 boot_stall_ovrd=1")
        sb.expect_eq("CHK-CPU-REG-STALL", rb, stall, evidence="CPU_REG_STALL")

        if PATTERNS[0] == PATTERNS[1]:
            raise AssertionError(
                f"SCRATCH_15 two-pattern stimulus collapsed to one value 0x{PATTERNS[0]:08x}"
            )
        observed = []
        expected = []
        for pat in PATTERNS:
            other = ~pat & MASK32
            await self._wr32(jtag, SCRATCH_15, pat)
            await self._wr32(jtag, SCRATCH_14, other)
            code_15, got_15 = await self._rd32_port(jtag, SCRATCH_15)
            code_14, got_14 = await self._rd32_port(jtag, SCRATCH_14)
            self._log(
                f"J2A RD pair @0x{SCRATCH_15:08x} data=0x{got_15:08x} port_rresp={code_15} "
                f"@0x{SCRATCH_14:08x} data=0x{got_14:08x} port_rresp={code_14}"
            )
            observed.append(((code_15, got_15), (code_14, got_14)))
            expected.append(((RESP_OKAY, pat), (RESP_OKAY, other)))
        sb.expect_eq(
            "CHK-JTAG2AXI-RW (port RRESP of the one R handshake and data, SCRATCH_15 then "
            "SCRATCH_14, per pattern)",
            tuple(observed),
            tuple(expected),
            evidence="JTAG2AXI_RW_OK",
        )
        self.s3_ok = True

        self._log(
            f"PASS DTP-JTAG-SMC-CPU-REGISTER s1={self.s1_ok} s2={self.s2_ok} "
            f"s3={self.s3_ok} scratch=0x{SCRATCH_15:08x} "
            f"p0=0x{observed[0][0][1]:08x} p1=0x{observed[1][0][1]:08x}"
        )
