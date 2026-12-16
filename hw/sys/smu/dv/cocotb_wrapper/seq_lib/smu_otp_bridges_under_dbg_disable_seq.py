# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""What do the OTP bridges still answer when the lifecycle posture has closed the fabric one?

The SEP lifecycle specification gates the SMC fabric JTAG2AXI path on Case 2
(``SIP_DBG & CHIPLET_DBG``) and leaves both OTP JTAG2AXIL paths without a feature
control gate (``hw/sys/sep/doc/lifecycle_controller.adoc``, "DTP path feature
gates"); DBG_1 and DBG_2 are disabled in undemoted PROD and in PROD_END. The
enforcement on the OTP paths is the eFuse wrapper access policy
(``hw/ip/efuse/doc/architecture.adoc``, "eFuse lifecycle-based JTAG
permissions"; ``hw/sys/sep/doc/otp_fuse_controller.adoc``): JTAG is unrestricted
only in TEST_DEV and RMA_CHIPLET. In every other state, PROD_END included, the
SEP port reaches only the eFuse MMR token block and the SMC port only reads of
JTAG_PUBLIC_IDENTITY, and every other access completes with an error response
whose read data is 0xbadcab1e. The shim CSR window that the SEP wrapper decodes
to the eFuse bank-control port lies outside the token block, so it is refused
as well.

This anchor runs with the PROD_END SEP shadow image, where
seq_lib.smu_lifecycle_table gives ``smc_jtag2axi`` disabled, and then:

* shows the fabric bridge really is shut -- a JTAG2AXI read on the primary
  TAP launches nothing on the DTP -> SMC debug AXI port, and the bridge
  completes it with a bus error instead;
* drives both OTP bridges over the same TAP in that state and grades the
  PROD_END policy on each: on the SMC a read and a write of MAP SPARE[0] are
  refused, a write of JTAG_PUBLIC_IDENTITY word 0 is refused and a read of it
  returns the word the SMC shadow image holds; on the SEP a read of MAP LC_STATE and a write of MAP
  SPARE0 are refused, a write of SEC_DISABLE_TOKEN_I[0] completes, a read of
  MAP SPARE0 is refused, and the token word then reads back the written
  pattern and takes a write of 0; a read and a write of the bank-control shim CSR are refused.

Each bridge is graded on one admitted access that returns a value only that
access can return, next to the refusals: a bridge that refused everything, one
that answered nothing, and one that admitted everything each fail. The refused
SPARE0 read between the token write and its read back replaces the bridge's
captured data, so the read back cannot be the write data still held there.
The specifications give SLVERR as the response of a refusal. System Bus Access
reports SLVERR and DECERR alike as one bus error, so a refusal is graded as
that bus error plus the read data, and the status is logged.

The fabric deny (CHK-OTP-FABRIC-BLOCKED) grades a reach step, which shows that
the probe's scan path selects the bridge, and four observations of one probe:

* with SMC_DMI in the IR, a non-zero 41-bit pattern and then its complement,
  each followed by 41 zeros, come back on TDO after exactly 41 bits, the width
  of the RISC-V dmi register with abits 7 that
  hw/ip/jtag/jtag_ptap/rtl/jtag_dmi2axi.sv gives the DMI TDR. The zeros leave
  op 0 (nop) in the register at Update-DR, so the scan starts nothing even on
  an open bridge. BYPASS returns the pattern after one bit, another register
  after its own length, and a deselected bridge returns nothing, so none of
  them passes; IDCODE shows the TAP is alive, not that this instruction
  selects this register;
* the bridge's disable input in the PTAP reads 1 before and after the probe.
  jtag_dmi2axi.sv: security_disable_i "steers every request of the bridge to
  an error slave that completes it with DECERR, so no transfer reaches
  axi_req_o while the bridge is disabled";
* the AW and AR handshake counters on the DTP -> SMC debug port do not move,
  sampled with X/Z failing;
* AWVALID, WVALID and ARVALID on that port are sampled with X/Z failing on
  every clk_smu_i edge from before the probe to the end of the settle window,
  and none is ever high, so a counter that is not wired to the port cannot
  pass; and the System Bus Access read completes with sberror set, the error
  slave's DECERR.

PROD_END leaves no open path onto the DTP -> SMC debug port, so the live
control is linked, not in this run. smu_sep_dbg_gating_test_dev_test issues the
same JTAG2AXI read (jtag2axi_start) with the TEST_DEV image and requires the
same AW/AR counters to move (CHK-SEP-DBG-OPEN); it scans through the wrapper
JTAG driver, so it shows the port opens with the posture through the same
transport.
"""

from __future__ import annotations

from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from dtp_types import DMI_LEN
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import c_header_u32, smc_addr, smc_indexed_addr
from seq_lib.smu_dtp_sep_dm_sba_test_seq import _indexed_addr
from seq_lib.smu_jtag_helpers import (
    DTP_DEFAULT_IDCODE,
    J2A_OP_READ,
    J2A_OP_WRITE,
    J2A_STATUS_DECERR,
    J2A_STATUS_SUCCESS,
    SMC_DBG_AXSIZE_4B,
    SMC_OTP_ERR_DECODE_DATA,
    dtp_ir_opcode,
    jtag2axi_start,
    jtag2axi_status,
    jtag2axi_wait,
    make_smu_jtag_tap,
    require_jtag_tdo_resolved,
)
from seq_lib.smu_lifecycle_table import (
    LC_STATE_PRESENSE,
    lc_raw_from_shadow_preload,
    lc_state_name,
    posture,
)

_REPO_ROOT = Path(__file__).resolve().parents[6]
_SEP_ADDR_H = _REPO_ROOT / "hw" / "sys" / "sep" / "regs" / "gen" / "c" / "sep_addr.h"
#: SEP eFuse MAP LC_STATE, outside the eFuse MMR token block.
SEP_EFUSE_LC_STATE = c_header_u32(
    _SEP_ADDR_H, "SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LC_STATE_BASE_ADDR"
)
#: SEP eFuse MAP SPARE0, a writable word no other consumer reads.
SEP_EFUSE_SPARE0 = c_header_u32(
    _SEP_ADDR_H, "SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SPARE0_BASE_ADDR"
)
#: eFuse bank-control shim CSR, outside the MAP/MMR window and the token block.
SEP_EFUSE_SHIM_INIT_TIME = c_header_u32(
    _SEP_ADDR_H, "SEP_TOP_SEP_EXTERNAL_EFUSE_SHIM_CTRL_EFUSE_BANK_INIT_TIME_BASE_ADDR"
)
#: SEC_DISABLE_TOKEN_I[0], a read-write word of the eFuse MMR token block; no TOKEN_EOP write
#: follows a write to it, so no token match is triggered.
SEP_MMR_WORD = _indexed_addr("SEP_TOP_SEP_EFUSE_WRAP_EFUSE_MMR_SEC_DISABLE_TOKEN_I_BASE_ADDR", 0)

#: SMC eFuse MAP SPARE[0], the word smu_dtp_otp_smc_map_rw_test also uses.
SMC_EFUSE_SPARE0 = smc_indexed_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR", 0)

#: SMC CPU_CTRL scratch0, SMC-local. A benign always-mapped fabric target; the
#: point is whether the bridge launches, not what it returns.
FABRIC_PROBE_ADDR = smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_SCRATCH_BASE_ADDR", 0)

#: SMC eFuse MAP JTAG_PUBLIC_IDENTITY word 0, the read the SMC port admits in a restricted state.
SMC_PUBLIC_IDENTITY = smc_addr(
    "SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_JTAG_PUBLIC_IDENTITY_BASE_ADDR"
)

SEP_SPARE_PATTERN = 0x5A5A_A5A5
SMC_SPARE_PATTERN = 0x1234_ABCD
SHIM_INIT_TIME_PATTERN = 0x0000_0040
SEP_TOKEN_PATTERN = 0x3CA5_5AC3
REFUSED = "refused"
SMC_OTP = "smc_otp"
SEP_OTP = "sep_otp"
_SMC_LOCKS_READ_LOCK_BIT = 1 << 1
_BLOCKED_WORDS = (0, 0xFFFF_FFFF, SMC_OTP_ERR_DECODE_DATA)

OTP_POLL = 128
FABRIC_SETTLE_CYCLES = 4000
FABRIC_VALIDS = ("dtp_smc_dbg_aw_valid_o", "dtp_smc_dbg_w_valid_o", "dtp_smc_dbg_ar_valid_o")
POSTURE_TIMEOUT_CYCLES = 60000
#: Shift-through pattern for the SMC DMI register: bits 0 and 40 set, so a
#: register one bit shorter or longer loses an end bit.
DMI_REACH_MASK = (1 << DMI_LEN) - 1
DMI_REACH_PATTERN = (1 << (DMI_LEN - 1)) | (0x25_A5C3_961E << 1) | 1


def smc_public_identity_word_from_preload() -> int:
    """JTAG_PUBLIC_IDENTITY word 0 of the ``+smc_shadow_reg_preload`` image.

    The image is one 32-bit hex word per line in map order. A read of the identity can be told
    from a refusal and from a cleared register only when the image leaves the identity read
    lock (HARNESS_LOCKS bit 1, ``hw/sys/smc/regs/blocks/smc_efuse_map/smc_efuse_map.rdl``)
    clear and holds a word that is not 0, all-ones or the refusal data.
    """
    path = str(cocotb.plusargs["smc_shadow_reg_preload"])
    words = [
        int(line.split("//", 1)[0], 16)
        for line in Path(path).read_text().splitlines()
        if line.split("//", 1)[0].strip()
    ]
    base = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_BASE_ADDR")
    locks_addr = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_HARNESS_LOCKS_BASE_ADDR")
    locks = words[(locks_addr - base) // 4]
    word = words[(SMC_PUBLIC_IDENTITY - base) // 4]
    assert not locks & _SMC_LOCKS_READ_LOCK_BIT, (
        f"shadow preload {path}: HARNESS_LOCKS 0x{locks:08x} read-locks JTAG_PUBLIC_IDENTITY"
    )
    assert word not in _BLOCKED_WORDS, (
        f"shadow preload {path}: JTAG_PUBLIC_IDENTITY word 0 is 0x{word:08x}"
    )
    return word


def _verdict(status: int) -> int | str:
    """Name a bus error a refusal; keep every other status."""
    return REFUSED if status == J2A_STATUS_DECERR else status


class SmuOtpBridgesUnderDbgDisableSeq:
    """The OTP bridges under a restricted lifecycle posture that blocks the fabric bridge."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.log = test.logger

    def _rd(self, name: str, *, allow_xz: bool = False) -> int:
        pin = getattr(self.dut, name, None)
        if pin is None:
            raise AssertionError(f"{name} unobservable on the wrapper tb top")
        return self.test.read_int(pin, name, allow_xz=allow_xz)

    def _dbg_counts(self) -> tuple[int, int]:
        return (
            self._rd("dtp_smc_dbg_aw_count_o"),
            self._rd("dtp_smc_dbg_ar_count_o"),
        )

    def _fabric_valid_pins(self) -> list:
        pins = [getattr(self.dut, name, None) for name in FABRIC_VALIDS]
        missing = [name for name, pin in zip(FABRIC_VALIDS, pins) if pin is None]
        if missing:
            raise AssertionError(f"{missing} unobservable on the wrapper tb top")
        return pins

    async def _watch_fabric_valids(self, pins: list, tally: dict[str, int]) -> None:
        """Count clk_smu_i edges, edges with a VALID high, and edges with a VALID at X/Z."""
        while True:
            await RisingEdge(self.dut.clk_smu_i)
            tally["edges"] += 1
            values = [pin.value for pin in pins]
            if not all(v.is_resolvable for v in values):
                tally["xz"] += 1
            elif any(int(v) for v in values):
                tally["valid"] += 1

    async def _dmi_shift_through(self, jtag, pattern: int) -> int:
        """Shift ``pattern`` then DMI-length zeros; return the bits after the first 41.

        The zeros are what the register holds at Update-DR, so the scan
        writes op 0 (nop) whatever the gate does.
        """
        await jtag.shift_ir(dtp_ir_opcode("SMC_DMI"), back_to_rti=False)
        out = await jtag.shift_dr(pattern, 2 * DMI_LEN, back_to_rti=True)
        require_jtag_tdo_resolved("SMC_DMI shift-through")
        for _ in range(2):
            await jtag.step_tms(0)
        return (int(out) >> DMI_LEN) & DMI_REACH_MASK

    async def _await_posture_settled(self) -> None:
        """Block until the LCC reflects the shadow image rather than its pre-sense word."""
        for _ in range(POSTURE_TIMEOUT_CYCLES):
            if self._rd("smc_lc_state_in_o", allow_xz=True) != LC_STATE_PRESENSE:
                # Let dbg_disable follow feat_ctrl before anything reads it.
                await ClockCycles(self.dut.clk_smu_i, 200)
                return
            await ClockCycles(self.dut.clk_smu_i, 10)
        raise AssertionError(
            f"lifecycle posture never left its pre-sense value within "
            f"{POSTURE_TIMEOUT_CYCLES} cycles; the SEP shadow image was not applied"
        )

    async def _otp_op(self, jtag, target: str, op: int, addr: int, data: int = 0):
        """One OTP JTAG2AXI access run to completion: (status, read data)."""
        access = await jtag2axi_start(jtag, op, addr, data, target=target)
        status, rdata = await jtag2axi_wait(jtag, access, poll_limit=OTP_POLL)
        return status, int(rdata) & 0xFFFF_FFFF

    async def run(self) -> None:
        sb = self.test.env.scoreboard

        preload = cocotb.plusargs.get("sep_shadow_reg_preload")
        assert preload is not None, (
            "+sep_shadow_reg_preload is required: it names the lifecycle state under test"
        )
        state = lc_state_name(lc_raw_from_shadow_preload(str(preload)))
        assert state == "PROD_END", f"this leaf needs the PROD_END shadow image, got {state}"
        identity = smc_public_identity_word_from_preload()
        want = posture(state)
        assert want.smc_jtag2axi_disabled, (
            f"{state} leaves the SMC fabric JTAG2AXI path open; this anchor needs a state "
            "whose posture closes it, otherwise 'the OTP policy while the fabric is blocked' "
            "is not the scenario being run"
        )

        await self._await_posture_settled()

        lc_state = self._rd("smc_lc_state_in_o")
        fabric_gated = self._rd("lcc_dbg_disable_smc_jtag2axi_o")
        self.log.info(
            "posture: %s lc_state=0x%02x smc_jtag2axi_disabled=%d (spec: lc_state=0x%02x "
            "smc_jtag2axi_disabled=%d)",
            state,
            lc_state,
            fabric_gated,
            want.lc_state,
            int(want.smc_jtag2axi_disabled),
        )
        sb.expect_eq(
            f"(lc_state, smc_jtag2axi_disabled) carry the {state} posture",
            (lc_state, fabric_gated),
            (want.lc_state, 1),
            evidence="CHK-OTP-DBG-POSTURE",
        )

        jtag = make_smu_jtag_tap(self.dut, self.cfg.jtag_period_ns)
        await jtag.reset_tap()
        await jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await jtag.step_tms(0)

        idcode = await jtag.read_idcode()
        require_jtag_tdo_resolved("IDCODE")
        if idcode != DTP_DEFAULT_IDCODE:
            raise AssertionError(f"TAP not answering: IDCODE 0x{idcode:08x}")

        # The fabric bridge is shut. Without this the OTP results below would be
        # equally consistent with a posture that never closed anything.
        if DMI_REACH_PATTERN.bit_length() != DMI_LEN:
            raise AssertionError("the reach pattern must set bit 40 of the DMI register")
        gate_before = self._rd("tb_smc_jtag2axi_security_disable")
        before_aw, before_ar = self._dbg_counts()
        tally = {"edges": 0, "valid": 0, "xz": 0}
        watcher = cocotb.start_soon(self._watch_fabric_valids(self._fabric_valid_pins(), tally))
        # The complement scan fails a TDO bit the VIP read as 0 from X/Z.
        reach_in = (DMI_REACH_PATTERN, DMI_REACH_PATTERN ^ DMI_REACH_MASK)
        reach_out = [await self._dmi_shift_through(jtag, p) for p in reach_in]
        reach_in_hex = tuple(f"0x{p:011x}" for p in reach_in)
        reach_out_hex = tuple(f"0x{p:011x}" for p in reach_out)
        self.log.info(
            "SMC_DMI shift-through after %d bits: in %s out %s",
            DMI_LEN,
            reach_in_hex,
            reach_out_hex,
        )
        access = await jtag2axi_start(jtag, J2A_OP_READ, FABRIC_PROBE_ADDR, size=SMC_DBG_AXSIZE_4B)
        await ClockCycles(self.dut.clk_smu_i, FABRIC_SETTLE_CYCLES)
        watcher.cancel()
        after_aw, after_ar = self._dbg_counts()
        status, rdata = await jtag2axi_status(jtag, access)
        gate_after = self._rd("tb_smc_jtag2axi_security_disable")
        self.log.info(
            "DTP->SMC debug AXI after a JTAG2AXI read of 0x%08x: gate %d->%d AW %d->%d "
            "AR %d->%d; %d clk_smu_i edges, %d with a VALID high, %d with a VALID at X/Z; "
            "status=%d data=0x%x",
            FABRIC_PROBE_ADDR,
            gate_before,
            gate_after,
            before_aw,
            after_aw,
            before_ar,
            after_ar,
            tally["edges"],
            tally["valid"],
            tally["xz"],
            status,
            rdata,
        )
        sb.expect_eq(
            "SMC fabric bridge refuses the JTAG2AXI read while the posture blocks it: "
            f"(shift-through out for in {reach_in_hex}, gate before, gate after, AW delta, "
            "AR delta, VALID edges, X/Z edges, window covered, status)",
            (
                reach_out_hex,
                gate_before,
                gate_after,
                after_aw - before_aw,
                after_ar - before_ar,
                tally["valid"],
                tally["xz"],
                tally["edges"] >= FABRIC_SETTLE_CYCLES,
                status,
            ),
            (reach_in_hex, 1, 1, 0, 0, 0, 0, True, J2A_STATUS_DECERR),
            evidence="CHK-OTP-FABRIC-BLOCKED",
        )

        # SMC OTP bridge, same TAP, same gated state: PROD_END refuses the MAP
        # and every write, and keeps the JTAG_PUBLIC_IDENTITY read.
        raw = (
            await self._otp_op(jtag, SMC_OTP, J2A_OP_READ, SMC_EFUSE_SPARE0),
            (await self._otp_op(jtag, SMC_OTP, J2A_OP_WRITE, SMC_EFUSE_SPARE0, SMC_SPARE_PATTERN))[
                0
            ],
            (
                await self._otp_op(
                    jtag, SMC_OTP, J2A_OP_WRITE, SMC_PUBLIC_IDENTITY, SMC_SPARE_PATTERN
                )
            )[0],
            await self._otp_op(jtag, SMC_OTP, J2A_OP_READ, SMC_PUBLIC_IDENTITY),
        )
        self.log.info("OBSERVATION CHK-OTP-SMC-POLICY-WHILE-BLOCKED status %s", raw)
        sb.expect_eq(
            "SMC OTP bridge while the fabric bridge is blocked: (SPARE[0] read, SPARE[0] "
            "write, JTAG_PUBLIC_IDENTITY write, JTAG_PUBLIC_IDENTITY read)",
            (
                (_verdict(raw[0][0]), raw[0][1]),
                _verdict(raw[1]),
                _verdict(raw[2]),
                (_verdict(raw[3][0]), raw[3][1]),
            ),
            (
                (REFUSED, SMC_OTP_ERR_DECODE_DATA),
                REFUSED,
                REFUSED,
                (J2A_STATUS_SUCCESS, identity),
            ),
            evidence="CHK-OTP-SMC-POLICY-WHILE-BLOCKED",
        )

        # SEP OTP bridge: the MAP is refused and the eFuse MMR token block is
        # kept. The refused SPARE0 read replaces the bridge's captured data, so
        # the token read back is the register's word and not the write data.
        raw = (
            await self._otp_op(jtag, SEP_OTP, J2A_OP_READ, SEP_EFUSE_LC_STATE),
            (await self._otp_op(jtag, SEP_OTP, J2A_OP_WRITE, SEP_EFUSE_SPARE0, SEP_SPARE_PATTERN))[
                0
            ],
            (await self._otp_op(jtag, SEP_OTP, J2A_OP_WRITE, SEP_MMR_WORD, SEP_TOKEN_PATTERN))[0],
            await self._otp_op(jtag, SEP_OTP, J2A_OP_READ, SEP_EFUSE_SPARE0),
            await self._otp_op(jtag, SEP_OTP, J2A_OP_READ, SEP_MMR_WORD),
            (await self._otp_op(jtag, SEP_OTP, J2A_OP_WRITE, SEP_MMR_WORD, 0))[0],
        )
        self.log.info("OBSERVATION CHK-OTP-SEP-POLICY-WHILE-BLOCKED status %s", raw)
        sb.expect_eq(
            "SEP OTP bridge while the fabric bridge is blocked: (LC_STATE read, SPARE0 write, "
            "SEC_DISABLE_TOKEN_I[0] write, SPARE0 read, SEC_DISABLE_TOKEN_I[0] read, "
            "SEC_DISABLE_TOKEN_I[0] write of 0)",
            (
                (_verdict(raw[0][0]), raw[0][1]),
                _verdict(raw[1]),
                _verdict(raw[2]),
                (_verdict(raw[3][0]), raw[3][1]),
                (_verdict(raw[4][0]), raw[4][1]),
                _verdict(raw[5]),
            ),
            (
                (REFUSED, SMC_OTP_ERR_DECODE_DATA),
                REFUSED,
                J2A_STATUS_SUCCESS,
                (REFUSED, SMC_OTP_ERR_DECODE_DATA),
                (J2A_STATUS_SUCCESS, SEP_TOKEN_PATTERN),
                J2A_STATUS_SUCCESS,
            ),
            evidence="CHK-OTP-SEP-POLICY-WHILE-BLOCKED",
        )

        # The shim CSR window is outside the token block, so the bank-control
        # port is not reachable from JTAG in this state.
        raw = (
            await self._otp_op(jtag, SEP_OTP, J2A_OP_READ, SEP_EFUSE_SHIM_INIT_TIME),
            (
                await self._otp_op(
                    jtag, SEP_OTP, J2A_OP_WRITE, SEP_EFUSE_SHIM_INIT_TIME, SHIM_INIT_TIME_PATTERN
                )
            )[0],
        )
        self.log.info("OBSERVATION CHK-OTP-SEP-BANK-CTRL-REFUSED status %s", raw)
        sb.expect_eq(
            "SEP OTP bridge refuses the eFuse bank-control shim CSR: (EFUSE_BANK_INIT_TIME "
            "read, EFUSE_BANK_INIT_TIME write)",
            ((_verdict(raw[0][0]), raw[0][1]), _verdict(raw[1])),
            ((REFUSED, SMC_OTP_ERR_DECODE_DATA), REFUSED),
            evidence="CHK-OTP-SEP-BANK-CTRL-REFUSED",
        )

        # The gate has to still be shut at the end, or the OTP answers above
        # cannot be attributed to the blocked-fabric state they were taken in.
        sb.expect_eq(
            "lifecycle posture still blocks the fabric bridge after the OTP traffic",
            self._rd("lcc_dbg_disable_smc_jtag2axi_o"),
            1,
            evidence="CHK-OTP-DBG-POSTURE-HELD",
        )
