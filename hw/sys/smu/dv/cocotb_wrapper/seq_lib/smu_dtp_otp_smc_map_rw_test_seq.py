# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC OTP JTAG2AXI write/readback of eFuse MAP SPARE[0] and SPARE[1] (SEP=1, no Force).

S1: After TCK sync, ``tb_otp_jtag2axi_security_disable`` reads 0 -- the OTP
    J2A gate is open in this configuration. ``lc_state_o`` is the no-LCC
    word of ``seq_lib.smu_lifecycle_table``, the TEST_DEV word, a state that
    leaves eFuse JTAG unrestricted, so the eFuse JTAG demux stays off err_slv.
S2: ``SMC_OTP_DTMCS`` reads the DTMCS value with no sticky DMI status
    (``hw/ip/jtag/jtag_ptap/doc/architecture.adoc``).
S3: Write PATTERN_A to MAP SPARE[0] and its complement to MAP SPARE[1], then read SPARE[0]
    and SPARE[1]: each access status is SUCCESS and each word is the one written to that
    register.
S4: The same with PATTERN_C (distinct from PATTERN_A and from both complements), which shows
    that the second write to each register replaces the first.

The bridge's data register may hold the last word written or read (no document says what it
holds after a write), so each read asks for a word that differs from the word the bridge
handled just before it: a bridge that returns that word for a read, or a decode that lands
both writes in one register, fails the compare.

Addresses from ``smc_addr.h`` ``SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR(0)`` and
``(1)``. ``hw/sys/smc/regs/blocks/smc_efuse_map/smc_efuse_map.rdl`` makes a SPARE shadow word
writable and readable while its HARNESS_LOCKS write and read locks are 0. Bench premise: the
preloaded shadow image of this leaf's testlist entry leaves the SPARE[0] and SPARE[1] locks
at 0, and nothing but this leaf writes the two words in the run.

Not claimed: Force-closed OTP gate / PATTERN_B no-stick (needs LCC or Force);
SEP OTP; series NO_INCR. The bench has no response pins on the OTP bridge's port, so the AXI
read is not counted at the port; the read is shown by the data alone.
"""

from __future__ import annotations

import cocotb
from dtp_types import DTP_EXPECTED_DTMCS
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import smc_indexed_addr
from seq_lib.smu_jtag_helpers import (
    DTP_DEFAULT_IDCODE,
    J2A_STATUS_SUCCESS,
    make_smu_jtag_tap,
    otp_jtag2axi_single_read,
    otp_jtag2axi_single_write,
    require_jtag_tdo_resolved,
)
from seq_lib.smu_lifecycle_table import LC_STATE_NO_LCC

SPARE0 = smc_indexed_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR", 0)
#: The neighbour that holds the complement of each pattern while SPARE[0] is read back.
SPARE1 = smc_indexed_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR", 1)
PATTERN_A = 0xA5A5_5A5A
PATTERN_C = 0x3C3C_C3C3
MASK32 = 0xFFFF_FFFF
OTP_POLL = 128


class smu_dtp_otp_smc_map_rw_test_seq:
    """OTP J2A MAP SPARE[0] and SPARE[1] allow-path R/W; gate open on the SEP=1 wrapper."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.s1_ok = False
        self.s2_ok = False
        self.s3_ok = False
        self.s4_ok = False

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

    async def _otp_wr(self, jtag, addr: int, data: int, name: str) -> None:
        st, _ = await otp_jtag2axi_single_write(
            jtag, addr, data, poll_limit=OTP_POLL, require_complete=True
        )
        if st != J2A_STATUS_SUCCESS:
            raise AssertionError(
                f"OTP J2A WR {name} @0x{addr:08x} status={st} want SUCCESS={J2A_STATUS_SUCCESS}"
            )
        self._log(f"OTP J2A WR {name} @0x{addr:08x} data=0x{data:08x} status=SUCCESS")

    async def _otp_rd(self, jtag, addr: int, name: str) -> int:
        st, rdata = await otp_jtag2axi_single_read(
            jtag, addr, poll_limit=OTP_POLL, require_complete=True
        )
        if st != J2A_STATUS_SUCCESS:
            raise AssertionError(
                f"OTP J2A RD {name} @0x{addr:08x} status={st} want SUCCESS={J2A_STATUS_SUCCESS}"
            )
        self._log(f"OTP J2A RD {name} @0x{addr:08x} data=0x{int(rdata):08x} status=SUCCESS")
        return int(rdata) & MASK32

    async def _write_pair_read_pair(self, jtag, pattern: int, leg: str) -> tuple[int, int]:
        """Write ``pattern`` to SPARE[0] and its complement to SPARE[1]; read both back.

        The SPARE[0] read follows the SPARE[1] write and the SPARE[1] read follows the SPARE[0]
        read, so neither read asks for the word the bridge handled just before it.
        """
        other = ~pattern & MASK32
        await self._otp_wr(jtag, SPARE0, pattern, f"SPARE0-{leg}")
        await self._otp_wr(jtag, SPARE1, other, f"SPARE1-{leg}")
        got0 = await self._otp_rd(jtag, SPARE0, f"SPARE0-{leg}")
        got1 = await self._otp_rd(jtag, SPARE1, f"SPARE1-{leg}")
        return got0, got1

    async def run(self) -> None:
        sb = self.test.env.scoreboard
        jtag = make_smu_jtag_tap(self.dut, self.cfg.jtag_period_ns)
        # feat_ctrl is 2-flop synced on TCK (ResetValue=0). Idle TMS opens the gate.
        await jtag.reset_tap()
        await jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await jtag.step_tms(0)

        idcode = await jtag.read_idcode()
        if idcode != DTP_DEFAULT_IDCODE:
            raise AssertionError(f"IDCODE want 0x{DTP_DEFAULT_IDCODE:x} got 0x{idcode:08x}")
        sb.expect_eq(
            "CHK-OTP-SMC-MAP-JTAG-READY",
            idcode,
            DTP_DEFAULT_IDCODE,
            evidence="CHK-OTP-SMC-MAP-JTAG-READY",
        )

        gate = self._sample_int("tb_otp_jtag2axi_security_disable") & 1
        lc = self._sample_int("lc_state_o") & 0xFF
        sigint = self._sample_int("lc_sigint_err_o") & 1
        if gate != 0:
            raise AssertionError(f"OTP J2A still gated after TCK sync: security_disable={gate}")
        if lc != LC_STATE_NO_LCC:
            raise AssertionError(
                f"lc_state_o=0x{lc:02x} want 0x{LC_STATE_NO_LCC:02x} "
                "(a restricted state would steer eFuse JTAG demux to err_slv)"
            )
        if sigint != 0:
            raise AssertionError(f"lc_sigint_err_o={sigint} want 0 (demux err_slv)")
        self.s1_ok = True
        self._log(f"CHK-OTP-SMC-MAP-GATE-OPEN disable={gate} lc=0x{lc:02x} sigint={sigint}")
        sb.expect_eq("CHK-OTP-SMC-MAP-GATE-OPEN", gate, 0, evidence="CHK-OTP-SMC-MAP-GATE-OPEN")

        dtmcs = int(await jtag.read("SMC_OTP_DTMCS"))
        require_jtag_tdo_resolved("OTP DTMCS")
        if dtmcs != DTP_EXPECTED_DTMCS:
            raise AssertionError(f"OTP DTMCS=0x{dtmcs:08x} want 0x{DTP_EXPECTED_DTMCS:08x}")
        self.s2_ok = True
        self._log(f"CHK-OTP-SMC-MAP-DTMCS dtmcs=0x{dtmcs:08x} spare0=0x{SPARE0:08x}")
        sb.expect_eq(
            "CHK-OTP-SMC-MAP-DTMCS",
            dtmcs,
            DTP_EXPECTED_DTMCS,
            evidence="CHK-OTP-SMC-MAP-DTMCS",
        )

        words = {PATTERN_A, ~PATTERN_A & MASK32, PATTERN_C, ~PATTERN_C & MASK32}
        if len(words) != 4:
            raise AssertionError("the two patterns and their complements are not four words")

        got_a = await self._write_pair_read_pair(jtag, PATTERN_A, "A")
        sb.expect_eq(
            "CHK-OTP-SMC-MAP-RW (SPARE[0], SPARE[1])",
            got_a,
            (PATTERN_A, ~PATTERN_A & MASK32),
            evidence="CHK-OTP-SMC-MAP-RW",
        )
        self.s3_ok = True

        got_c = await self._write_pair_read_pair(jtag, PATTERN_C, "C")
        sb.expect_eq(
            "CHK-OTP-SMC-MAP-ALLOW-PATH (SPARE[0], SPARE[1])",
            got_c,
            (PATTERN_C, ~PATTERN_C & MASK32),
            evidence="CHK-OTP-SMC-MAP-ALLOW-PATH",
        )
        self.s4_ok = True

        self._log(
            f"PASS DTP-OTP-SMC-MAP-RW s1={self.s1_ok} s2={self.s2_ok} "
            f"s3={self.s3_ok} s4={self.s4_ok} spare0=0x{SPARE0:08x} spare1=0x{SPARE1:08x}"
        )
