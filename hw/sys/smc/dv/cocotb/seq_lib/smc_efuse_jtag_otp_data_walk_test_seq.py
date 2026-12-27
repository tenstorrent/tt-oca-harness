# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
# DV-TESTCASE-CONTRACT: SMC_COV_W2T_009 ANCHOR: smc_efuse_jtag_otp_data_walk_test
# DV-TESTCASE-CONTRACT-REVISION: 4 RECORD-SHA256: fa15e5c1ab82cfbf8803edfebd9722e7fff6bb05f0cc3eee49fdb4c95cb77224
# DV-TESTCASE-CONTRACT-SOURCE: hw/sys/smc/dv/ai/dv_vplan_gen/SMC_COV_W2T_VPLAN_DETAIL_ADDITIONS.md @ artifact_revision 8 ENV: cocotb
"""eFuse interface control written from the JTAG eFuse port, read back over SEP_IN.

Contract: ``SMC_COV_W2T_009`` revision 4
(``hw/sys/smc/dv/ai/dv_vplan_gen/SMC_COV_W2T_VPLAN_DETAIL_ADDITIONS.md``).

Every write goes through the ``ej_axi`` AXI-Lite manager on the JTAG eFuse port; every
compared value is read over SEP_IN at the same generated ``SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_*``
address. Field masks and resets come from the generated ``efuse_interface_ctrl.h``; the
field access types are those of ``efuse_interface_ctrl.adoc``.

* S1 drives ``tb_lc_state`` to TEST_DEV and requires ``efuse_sense_done`` 1 with the
  error bits [6:4] 0.
* S2 writes all RW fields, zero and a walking one to EFUSE_PROGRAM_CTRL (2 RW bits),
  EFUSE_READ_CTRL (1 RW bit), EFUSE_PROGRAM_ADDR and EFUSE_READ_ADDR (32 RW bits each)
  and both timeout registers (29 RW bits), then the 0x0080_0000 reset to the timeouts.
  Each SEP_IN readback masked to the RW fields equals the written word and the status
  fields read 0. The walked address words include values at or beyond the implemented
  fuse size; an address error reports an invalid address that a command used
  (``efuse_interface_ctrl.rdl``, ``efuse_program_addr_error`` / ``efuse_read_addr_error``;
  ``architecture.adoc``: commands at or above the fuse size set the address error status),
  so without a GO EFUSE_INTERFACE_CTRL_STATUS, read after the walks, must show no address
  error (the out-of-range read and program leaves prove that an address error sets and
  clears). One more write sets every RW field of EFUSE_PROGRAM_CTRL together with its
  reserved bit 18: the RW fields must read back, and the reserved bit is logged, since
  its read value is open. One JTAG read of each register follows.
* S3 writes EFUSE_PROGRAM_ADDR full-width 0x1234, with WSTRB 0x1 and data 0x0801_FFA5,
  with WSTRB 0x2 and the same data, then full-width 0. Both strobed readbacks and
  responses are logged; the response and stored lanes of a partial-strobe write are
  open.
* S4 reads bit A through the read interface, programs it with ``efuse_data`` 1 and polls
  ``program_done``; S5 reads A again; S6 issues a data-0 program to bit A2, polls until
  the GO write has completed and ``program_busy`` has read 0 on DATA0_SETTLE_READS
  consecutive samples, and reads A2 before and after. The graded part is the unchanged
  dout; whether the request shows a lifecycle at all (busy seen, or ``program_done`` /
  ``program_status`` changed from their pre-GO values) and the ``program_status`` it leaves
  are logged only, since ``efuse_interface_ctrl.rdl`` says a request with ``efuse_data`` 0
  "will be ignored" and what that means is open. Each read first clears
  EFUSE_PROGRAM_CTRL, since ``program_enable`` and ``read_enable`` are mutually exclusive
  owners of the command path.
* S9 reads EFUSE_PROGRAM_CTRL over the JTAG eFuse port and writes the value read back,
  with AxPROT 0b101, then 0b000, then the port default 0b010. Every response is OKAY and
  the 0b101 and 0b000 reads equal the 0b010 reference read; whether the JTAG eFuse port
  refuses some AxPROT values is open. The register holds the S6 word with
  ``efuse_data`` 0, so no write-back can start a fuse program.
* S7 writes both control registers and both address registers 0 and both timeouts
  0x0080_0000 and drives ``tb_lc_state`` back to its S1 value.

A and A2 are bits of SPARE[1] and SPARE[2], whose write and read locks the default image's
LOCKS word leaves clear and whose image words are 0.
"""

from __future__ import annotations

import cocotb
from cocotb.utils import get_sim_time

from .smc_addr_map import efuse_ifc_u32, smc_addr, smc_efuse_map_u32, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_efuse_vip_utils import EFUSE_MAP_BASE, efuse_preload_word_at

STATUS = smc_addr(
    "SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_INTERFACE_CTRL_STATUS_BASE_ADDR"
)
PROGRAM_CTRL = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_PROGRAM_CTRL_BASE_ADDR")
READ_CTRL = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_READ_CTRL_BASE_ADDR")
PROGRAM_ADDR = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_PROGRAM_ADDR_BASE_ADDR")
READ_ADDR = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_READ_ADDR_BASE_ADDR")
PROG_IF_DATA = smc_addr(
    "SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_PROGRAM_INTERFACE_READ_DATA_BASE_ADDR"
)
READ_DATA = smc_addr(
    "SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_READ_INTERFACE_READ_DATA_BASE_ADDR"
)
READ_TMO = smc_addr("SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_READ_REQ_TIMEOUT_BASE_ADDR")
PROG_TMO = smc_addr(
    "SMC_TOP_SMC_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_PROGRAM_REQ_TIMEOUT_BASE_ADDR"
)


def _f(reg: str, field: str) -> int:
    return efuse_ifc_u32(f"EFUSE_INTERFACE_CTRL__{reg}__{field}_bm")


SENSE_DONE = _f("EFUSE_INTERFACE_CTRL_STATUS", "EFUSE_SENSE_DONE")
STATUS_ERRORS = (
    _f("EFUSE_INTERFACE_CTRL_STATUS", "EFUSE_REQ_ERROR")
    | _f("EFUSE_INTERFACE_CTRL_STATUS", "EFUSE_PROGRAM_ADDR_ERROR")
    | _f("EFUSE_INTERFACE_CTRL_STATUS", "EFUSE_READ_ADDR_ERROR")
)
ADDR_RW_P = _f("EFUSE_PROGRAM_ADDR", "EFUSE_ADDR")
ADDR_RW_R = _f("EFUSE_READ_ADDR", "EFUSE_ADDR")

PROG_DATA = _f("EFUSE_PROGRAM_CTRL", "EFUSE_DATA")
PROG_GO = _f("EFUSE_PROGRAM_CTRL", "EFUSE_PROGRAM_GO")
PROG_BUSY = _f("EFUSE_PROGRAM_CTRL", "PROGRAM_BUSY")
PROG_DONE = _f("EFUSE_PROGRAM_CTRL", "PROGRAM_DONE")
PROG_ERR = _f("EFUSE_PROGRAM_CTRL", "PROGRAM_STATUS")
PROG_EN = _f("EFUSE_PROGRAM_CTRL", "PROGRAM_ENABLE")
PROG_RW = PROG_DATA | PROG_EN
PROG_STATE = PROG_BUSY | PROG_DONE | PROG_ERR

READ_GO = _f("EFUSE_READ_CTRL", "EFUSE_READ_GO")
READ_BUSY = _f("EFUSE_READ_CTRL", "READ_BUSY")
READ_DONE = _f("EFUSE_READ_CTRL", "READ_DONE")
READ_ERR = _f("EFUSE_READ_CTRL", "READ_STATUS")
READ_EN = _f("EFUSE_READ_CTRL", "READ_ENABLE")
READ_RW = READ_EN
READ_STATE = READ_BUSY | READ_DONE | READ_ERR

TMO_RW_R = _f("EFUSE_READ_REQ_TIMEOUT", "READ_REQ_TIMEOUT_CYCLES") | _f(
    "EFUSE_READ_REQ_TIMEOUT", "READ_REQ_TIMOUT_ENABLE"
)
TMO_RW_P = _f("EFUSE_PROGRAM_REQ_TIMEOUT", "PROGRAM_REQ_TIMEOUT_CYCLES") | _f(
    "EFUSE_PROGRAM_REQ_TIMEOUT", "PROGRAM_REQ_TIMEOUT_ENABLE"
)
TMO_RESET_R = efuse_ifc_u32(
    "EFUSE_INTERFACE_CTRL__EFUSE_READ_REQ_TIMEOUT__READ_REQ_TIMEOUT_CYCLES_reset"
)
TMO_RESET_P = efuse_ifc_u32(
    "EFUSE_INTERFACE_CTRL__EFUSE_PROGRAM_REQ_TIMEOUT__PROGRAM_REQ_TIMEOUT_CYCLES_reset"
)

#: Contract S2 words: every RW field set and the documented timeout reset.
PROG_ALL_RW = 0x0801_0000
#: Reserved bit of EFUSE_PROGRAM_CTRL (`efuse_interface_ctrl.rdl`): written 1, logged.
PROG_RESERVED = 1 << 18
READ_ALL_RW = 0x1000_0000
ADDR_ALL_RW = 0xFFFF_FFFF
TMO_ALL_RW = 0x1FFF_FFFF
TMO_RESET = 0x0080_0000
#: Contract S3 words, written to EFUSE_PROGRAM_ADDR (32 RW bits).
PARTIAL_PRE = 0x0000_1234
PARTIAL_DATA = 0x0801_FFA5
PARTIAL_STRB = 0x1
PARTIAL_EXPECT = 0x0000_12A5
PARTIAL_STRB1 = 0x2
#: Byte lane 1 of PARTIAL_DATA: EFUSE_PROGRAM_ADDR bits [15:8] of the WSTRB 0x2 write.
PARTIAL_LANE1 = PARTIAL_DATA & 0x0000_FF00

#: Documented write counts per register in S2 (all RW, zero, one per RW bit).
WALK_COUNTS = {
    "PROGRAM_CTRL": 4,
    "READ_CTRL": 3,
    "PROGRAM_ADDR": 34,
    "READ_ADDR": 34,
    "READ_TO": 31,
    "PROG_TO": 31,
}
#: Directed SEP_IN reads outside the polls: the S1 status read, the S2 walk and timeout
#: readbacks and the status read after the walks, the four S3 readbacks, the S4
#: program-interface read, the four dout reads of S4 to S6, the S6 pre-GO read and the six
#: S7 readbacks.
DIRECTED_SEP_READS = 1 + sum(WALK_COUNTS.values()) + 2 + 1 + 4 + 1 + 4 + 1 + 6

#: TEST_DEV in the {diff_n, diff_p} encoding of port_table.adoc:64.
LC_TEST_DEV_PACKED = 0xF0

FULL_STROBE = 0xF
#: Contract S9 AxPROT legs in order; ``None`` is the port default 0b010, the reference.
PROT_LEGS = (("prot5", 0b101), ("prot0", 0b000), ("prot2", None))
RESP_OKAY = 0
WORD = 0xFFFF_FFFF
JTAG_ACCESS_TIMEOUT_NS = 2_000
POLL_BOUND = 10_000
#: S6: consecutive SEP_IN reads with ``program_busy`` 0 after the GO write completed before
#: A2 is read again; a busy sample restarts the count.
DATA0_SETTLE_READS = 8

FENCE = ("SETUP", "WALK", "PARTIAL-STROBE", "PROGRAM", "READ-BACK", "DATA0", "RESTORED")


def _bits(mask: int) -> list[int]:
    return [1 << b for b in range(32) if mask >> b & 1]


def _spare_bit(index: int, offset: int) -> int:
    """Fuse bit address of bit ``offset`` of SPARE[``index``]; map byte n holds bits 8n..8n+7."""
    return (
        smc_indexed_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SPARE_BASE_ADDR", index)
        - EFUSE_MAP_BASE
    ) * 8 + (offset)


SPARE_A, SPARE_A2 = 1, 2
BIT_A = _spare_bit(SPARE_A, 5)
BIT_A2 = _spare_bit(SPARE_A2, 9)


class smc_efuse_jtag_otp_data_walk_test_seq(SmcCsrSeq):
    """JTAG-port writes of the eFuse interface control block with SEP_IN readback."""

    def __init__(self, name: str = "smc_efuse_jtag_otp_data_walk_test_seq") -> None:
        super().__init__(name)
        self.jtag = None
        self.jtag_writes = 0
        self.jtag_reads = 0
        self.fence: list[tuple[str, int, int]] = []
        self.waits: list[str] = []
        self.chk_seen: list[str] = []
        self._last = "no SEP_IN read completed"

    # --- accesses -------------------------------------------------------------
    def _total(self) -> int:
        return self.accesses + self.jtag_writes + self.jtag_reads

    async def _sep_read(self, label: str, addr: int) -> int:
        value = int(await self.csr_read(label, addr)) & WORD
        self._last = f"{label}@0x{addr:08x}=0x{value:08x}"
        return value

    async def _jtag_write(
        self,
        label: str,
        addr: int,
        data: int,
        strb: int = FULL_STROBE,
        check: bool = True,
        prot: int | None = None,
    ) -> int:
        try:
            result = await self.jtag.write_result(
                addr,
                data,
                strb=strb,
                prot=prot,
                check_response=False,
                timeout_ns=JTAG_ACCESS_TIMEOUT_NS,
            )
        except AssertionError as exc:
            raise AssertionError(
                f"{label}: JTAG write 0x{data:08x} strb 0x{strb:x} to 0x{addr:08x} got no B "
                f"within {JTAG_ACCESS_TIMEOUT_NS} ns; last SEP_IN word {self._last}"
            ) from exc
        self.jtag_writes += 1
        resp = int(result.resp)
        if check:
            assert resp == RESP_OKAY, (
                f"{label}: JTAG write 0x{data:08x} to 0x{addr:08x} answered resp {resp}, "
                f"expected OKAY; last SEP_IN word {self._last}"
            )
        return resp

    async def _jtag_read(self, label: str, addr: int, prot: int | None = None) -> tuple[int, int]:
        try:
            result = await self.jtag.read_result(
                addr, prot=prot, check_response=False, timeout_ns=JTAG_ACCESS_TIMEOUT_NS
            )
        except AssertionError as exc:
            raise AssertionError(
                f"{label}: JTAG read of 0x{addr:08x} got no R within {JTAG_ACCESS_TIMEOUT_NS} ns; "
                f"last SEP_IN word {self._last}"
            ) from exc
        self.jtag_reads += 1
        return int(result.data) & WORD, int(result.resp)

    async def _poll(self, label: str, addr: int, done) -> tuple[int, list[int]]:
        """SEP_IN reads of ``addr`` until ``done`` holds, at most POLL_BOUND reads."""
        samples: list[int] = []
        for _ in range(POLL_BOUND):
            value = await self._sep_read(label, addr)
            samples.append(value)
            if done(value):
                self.waits.append(
                    f"{label} bound={POLL_BOUND} reads used={len(samples)} last=0x{value:08x}"
                )
                return value, samples
        raise AssertionError(
            f"{label}: condition not met within {POLL_BOUND} SEP_IN reads of 0x{addr:08x}; "
            f"last 0x{samples[-1]:08x}"
        )

    def _stamp(self, term: str) -> None:
        count = self._total() - sum(c for _t, c, _ns in self.fence)
        self.fence.append((term, count, int(get_sim_time("ns"))))

    def _chk(self, chk_id: str, fmt: str, *args) -> None:
        cocotb.log.info("%s: " + fmt, chk_id, *args)
        self.chk_seen.append(chk_id)

    # --- read interface -----------------------------------------------------
    async def _fuse_read(self, label: str, bit: int) -> tuple[int, int, int]:
        """Read ``bit`` through the read interface: (READ_CTRL at done, dout, busy samples).

        ``program_enable`` owns the command path while it is set, and a read issued then
        does not reach the bank (architecture.adoc, Command-path ownership), so every read
        starts by writing EFUSE_PROGRAM_CTRL to 0.
        """
        await self._jtag_write(f"{label}_PROG_OFF", PROGRAM_CTRL, 0)
        await self._jtag_write(f"{label}_ADDR", READ_ADDR, bit)
        await self._jtag_write(f"{label}_EN", READ_CTRL, READ_EN)
        await self._jtag_write(f"{label}_GO", READ_CTRL, READ_EN | READ_GO)
        ctrl, samples = await self._poll(
            f"{label}_DONE", READ_CTRL, lambda v: bool(v & READ_DONE) and not v & READ_BUSY
        )
        assert ctrl & READ_ERR == 0, f"{label}: read_status 1 (READ_CTRL=0x{ctrl:08x})"
        dout = await self._sep_read(f"{label}_DOUT", READ_DATA)
        return ctrl, dout, sum(1 for s in samples if s & READ_BUSY)

    # --- body -----------------------------------------------------------------
    async def body(self) -> None:
        assert self.jtag is not None, "the testcase hands the JTAG eFuse port to the sequence"
        await self._setup()
        await self._walk()
        await self._partial_strobe()
        dout_pre = await self._program()
        await self._read_back(dout_pre)
        await self._data0()
        await self._prot_variants()
        await self._restore()
        self._timeout_paths()
        self._nonvac()

    async def _setup(self) -> None:
        dut = cocotb.top
        locks = efuse_preload_word_at(
            smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_HARNESS_LOCKS_BASE_ADDR")
        )
        locks |= (
            efuse_preload_word_at(
                smc_addr("SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_HARNESS_LOCKS_BASE_ADDR") + 4
            )
            << 32
        )
        for spare, bit in ((SPARE_A, BIT_A), (SPARE_A2, BIT_A2)):
            lock_mask = smc_efuse_map_u32(
                f"SMC_EFUSE_MAP__HARNESS_LOCKS__SPARE{spare}_WRITE_LOCK_bm"
            ) | smc_efuse_map_u32(f"SMC_EFUSE_MAP__HARNESS_LOCKS__SPARE{spare}_READ_LOCK_bm")
            assert locks & lock_mask == 0, (
                f"SPARE{spare} is locked by the image LOCKS 0x{locks:016x} (mask 0x{lock_mask:x})"
            )
            word = efuse_preload_word_at(EFUSE_MAP_BASE + (bit // 32) * 4)
            assert word >> (bit % 32) & 1 == 0, (
                f"image word of bit 0x{bit:x} is 0x{word:08x}: the bit is already 1"
            )
        prior = str(dut.tb_lc_state.value)
        dut.tb_lc_state.value = LC_TEST_DEV_PACKED
        await self.wait_fuse_sense_done()
        self.waits.append("fuse_sense bound=200000 clk_smc_i cycles (raises on expiry)")
        self.lc_s1 = int(dut.tb_lc_state.value)
        status = await self._sep_read("S1_STATUS", STATUS)
        assert status & SENSE_DONE and status & STATUS_ERRORS == 0, (
            f"S1: EFUSE_INTERFACE_CTRL_STATUS=0x{status:08x}; sense_done must be 1 and bits [6:4] 0"
        )
        cocotb.log.info(
            "STEP S1: tb_lc_state 0x%02x (TEST_DEV; prior value %s; LINKED-ISSUE: which "
            "lifecycle state admits JTAG eFuse requests), "
            "STATUS=0x%08x; A=0x%04x (SPARE%d) A2=0x%04x (SPARE%d), locks clear in LOCKS 0x%016x",
            self.lc_s1,
            prior,
            status,
            BIT_A,
            SPARE_A,
            BIT_A2,
            SPARE_A2,
            locks,
        )
        self._stamp("SETUP")

    async def _walk_reg(
        self, name: str, addr: int, rw: int, state: int, words: list[int]
    ) -> tuple[int, set[int]]:
        matched = 0
        reserved: set[int] = set()
        for n, word in enumerate(words):
            await self._jtag_write(f"S2_{name}_{n}", addr, word)
            rb = await self._sep_read(f"S2_{name}_{n}_RB", addr)
            assert rb & rw == word & rw, (
                f"S2 {name}: wrote 0x{word:08x}, SEP_IN read 0x{rb:08x}; RW fields 0x{rw:08x} "
                f"differ (0x{(rb ^ word) & rw:08x})"
            )
            assert rb & state == 0, (
                f"S2 {name}: status field set after writing 0x{word:08x} (read 0x{rb:08x}, "
                f"status mask 0x{state:08x})"
            )
            reserved.add(rb & ~(rw | state) & WORD)
            matched += 1
        assert matched == WALK_COUNTS[name], (
            f"S2 {name}: {matched} writes, documented count {WALK_COUNTS[name]}"
        )
        return matched, reserved

    async def _walk(self) -> None:
        plan = (
            ("PROGRAM_CTRL", PROGRAM_CTRL, PROG_RW, PROG_STATE, PROG_ALL_RW),
            ("READ_CTRL", READ_CTRL, READ_RW, READ_STATE, READ_ALL_RW),
            ("PROGRAM_ADDR", PROGRAM_ADDR, ADDR_RW_P, 0, ADDR_ALL_RW),
            ("READ_ADDR", READ_ADDR, ADDR_RW_R, 0, ADDR_ALL_RW),
            ("READ_TO", READ_TMO, TMO_RW_R, 0, TMO_ALL_RW),
            ("PROG_TO", PROG_TMO, TMO_RW_P, 0, TMO_ALL_RW),
        )
        counts = {}
        reserved = {}
        for name, addr, rw, state, all_rw in plan:
            assert rw == all_rw, (
                f"{name}: generated RW mask 0x{rw:08x} is not the documented 0x{all_rw:08x}"
            )
            words = [all_rw, 0] + _bits(rw)
            counts[name], reserved[name] = await self._walk_reg(name, addr, rw, state, words)
        assert TMO_RESET_R == TMO_RESET and TMO_RESET_P == TMO_RESET, (
            f"generated timeout resets 0x{TMO_RESET_R:x}/0x{TMO_RESET_P:x} are not 0x{TMO_RESET:x}"
        )
        assert PROG_RESERVED & (PROG_RW | PROG_STATE) == 0, (
            f"bit 0x{PROG_RESERVED:08x} of EFUSE_PROGRAM_CTRL is a generated field, not reserved"
        )
        await self._jtag_write(
            "S2_PROGRAM_CTRL_RESERVED", PROGRAM_CTRL, PROG_ALL_RW | PROG_RESERVED
        )
        rb_reserved = await self._sep_read("S2_PROGRAM_CTRL_RESERVED_RB", PROGRAM_CTRL)
        assert rb_reserved & PROG_RW == PROG_ALL_RW, (
            f"S2 PROGRAM_CTRL: wrote 0x{PROG_ALL_RW | PROG_RESERVED:08x}, SEP_IN read "
            f"0x{rb_reserved:08x}; the RW fields must hold 0x{PROG_ALL_RW:08x}"
        )
        finals = []
        for name, addr in (("READ_TO", READ_TMO), ("PROG_TO", PROG_TMO)):
            await self._jtag_write(f"S2_{name}_RESET", addr, TMO_RESET)
            rb = await self._sep_read(f"S2_{name}_RESET_RB", addr)
            assert rb == TMO_RESET, (
                f"S2 {name}: final readback 0x{rb:08x}, expected 0x{TMO_RESET:08x}"
            )
            finals.append(rb)
        # The address walks wrote words at or beyond the implemented fuse size without a GO;
        # an address error reports a command's invalid address, so none may have latched.
        status = await self._sep_read("S2_STATUS_RB", STATUS)
        assert status & STATUS_ERRORS == 0, (
            f"S2: EFUSE_INTERFACE_CTRL_STATUS=0x{status:08x} after the address walks without "
            "GO; bits [6:4] must read 0"
        )
        jtag_rd = []
        for name, addr in (
            ("STATUS", STATUS),
            ("PROGRAM_CTRL", PROGRAM_CTRL),
            ("READ_CTRL", READ_CTRL),
            ("PROGRAM_ADDR", PROGRAM_ADDR),
            ("READ_ADDR", READ_ADDR),
            ("READ_TO", READ_TMO),
            ("PROG_TO", PROG_TMO),
        ):
            data, resp = await self._jtag_read(f"S2_JTAG_RD_{name}", addr)
            jtag_rd.append(f"{name}=0x{data:08x}/resp{resp}")
        self._stamp("WALK")
        self._chk(
            "CHK-EFUSE-JTAG-WALK",
            "PROGRAM_CTRL %d/%d, READ_CTRL %d/%d, PROGRAM_ADDR %d/%d, READ_ADDR %d/%d, READ_TO "
            "%d/%d, PROG_TO %d/%d masked match, status idle; PROGRAM_CTRL RW fields held "
            "with reserved bit 0x%08x written 1 (read 0x%08x, reserved bit logged); final timeouts "
            "0x%08x/0x%08x; STATUS=0x%08x after the out-of-range address walks without GO (no "
            "address error latched); JTAG writes OKAY; reserved bits read %s (LINKED-ISSUE: whether reserved register bits "
            "read 0 and ignore writes); JTAG reads logged %s",
            counts["PROGRAM_CTRL"],
            WALK_COUNTS["PROGRAM_CTRL"],
            counts["READ_CTRL"],
            WALK_COUNTS["READ_CTRL"],
            counts["PROGRAM_ADDR"],
            WALK_COUNTS["PROGRAM_ADDR"],
            counts["READ_ADDR"],
            WALK_COUNTS["READ_ADDR"],
            counts["READ_TO"],
            WALK_COUNTS["READ_TO"],
            counts["PROG_TO"],
            WALK_COUNTS["PROG_TO"],
            PROG_RESERVED,
            rb_reserved,
            finals[0],
            finals[1],
            status,
            {k: sorted(f"0x{v:x}" for v in vals) for k, vals in reserved.items()},
            " ".join(jtag_rd),
        )

    async def _partial_strobe(self) -> None:
        await self._jtag_write("S3_PRE", PROGRAM_ADDR, PARTIAL_PRE)
        pre = await self._sep_read("S3_PRE_RB", PROGRAM_ADDR)
        assert pre == PARTIAL_PRE, f"S3: readback 0x{pre:08x}, expected 0x{PARTIAL_PRE:08x}"
        resp = await self._jtag_write(
            "S3_STRB", PROGRAM_ADDR, PARTIAL_DATA, strb=PARTIAL_STRB, check=False
        )
        strobed = await self._sep_read("S3_STRB_RB", PROGRAM_ADDR)
        resp1 = await self._jtag_write(
            "S3_STRB1", PROGRAM_ADDR, PARTIAL_DATA, strb=PARTIAL_STRB1, check=False
        )
        strobed1 = await self._sep_read("S3_STRB1_RB", PROGRAM_ADDR)
        await self._jtag_write("S3_POST", PROGRAM_ADDR, 0)
        post = await self._sep_read("S3_POST_RB", PROGRAM_ADDR)
        assert post == 0, f"S3: readback 0x{post:08x} after the zero write, expected 0x0"
        self._stamp("PARTIAL-STROBE")
        self._chk(
            "CHK-EFUSE-JTAG-PARTIAL-STRB",
            "EFUSE_PROGRAM_ADDR pre=0x%08x exact, strobe0 rb=0x%08x resp=%d (logged against "
            "0x%08x, LINKED-ISSUE: the response and stored lanes of a partial-strobe write), "
            "strobe1 rb=0x%08x resp=%d (logged against 0x%08x: lane 1 0x%02x over the strobe0 "
            "readback, LINKED-ISSUE: the response and stored lanes of a partial-strobe write), "
            "post=0x%08x exact",
            pre,
            strobed,
            resp,
            PARTIAL_EXPECT,
            strobed1,
            resp1,
            (strobed & ~0x0000_FF00 & WORD) | PARTIAL_LANE1,
            PARTIAL_LANE1 >> 8,
            post,
        )

    async def _program(self) -> int:
        _ctrl, dout_pre, _busy = await self._fuse_read("S4_PRE", BIT_A)
        self.dout_pre_a = dout_pre
        await self._jtag_write("S4_ADDR", PROGRAM_ADDR, BIT_A)
        await self._jtag_write("S4_ARM", PROGRAM_CTRL, PROG_DATA | PROG_EN)

        async def _go() -> None:
            await self._jtag_write("S4_GO", PROGRAM_CTRL, PROG_DATA | PROG_EN | PROG_GO)

        go = cocotb.start_soon(_go())
        ctrl, samples = await self._poll("S4_DONE", PROGRAM_CTRL, lambda v: bool(v & PROG_DONE))
        await go
        busy_before_done = sum(1 for s in samples[:-1] if s & PROG_BUSY)
        assert busy_before_done >= 1, (
            f"S4: program_busy never read 1 before program_done ({len(samples)} samples, "
            f"last 0x{ctrl:08x})"
        )
        assert ctrl & PROG_ERR == 0, f"S4: program_status 1 (PROGRAM_CTRL=0x{ctrl:08x})"
        prog_if = await self._sep_read("S4_PROG_IF_DATA", PROG_IF_DATA)
        self._stamp("PROGRAM")
        self._chk(
            "CHK-EFUSE-JTAG-PROGRAM",
            "A=0x%04x busy seen %d of %d samples, done=1 status=0 (PROGRAM_CTRL=0x%08x); "
            "dout_pre(A)=0x%08x; EFUSE_PROGRAM_INTERFACE_READ_DATA=0x%08x logged",
            BIT_A,
            busy_before_done,
            len(samples),
            ctrl,
            dout_pre,
            prog_if,
        )
        return dout_pre

    async def _read_back(self, dout_pre: int) -> None:
        ctrl, dout_post, busy = await self._fuse_read("S5_READ", BIT_A)
        changed = dout_pre ^ dout_post
        assert changed and changed & (changed - 1) == 0, (
            f"S5: dout 0x{dout_pre:08x} -> 0x{dout_post:08x}; exactly one bit must change"
        )
        assert dout_post & changed, (
            f"S5: dout 0x{dout_pre:08x} -> 0x{dout_post:08x}; the changed bit was cleared"
        )
        jtag_dout, jtag_resp = await self._jtag_read("S5_JTAG_DOUT", READ_DATA)
        self._stamp("READ-BACK")
        self._chk(
            "CHK-EFUSE-JTAG-READBACK",
            "read_done=1 status=0 (READ_CTRL=0x%08x, busy samples %d), dout 0x%08x -> 0x%08x, "
            "one new bit at %d for A=0x%04x (A mod 32 = %d; LINKED-ISSUE: which dout bit "
            "carries the addressed fuse); JTAG read of "
            "READ_DATA 0x%08x resp %d logged",
            ctrl,
            busy,
            dout_pre,
            dout_post,
            changed.bit_length() - 1,
            BIT_A,
            BIT_A % 32,
            jtag_dout,
            jtag_resp,
        )

    async def _data0(self) -> None:
        _ctrl, pre, _busy = await self._fuse_read("S6_PRE", BIT_A2)
        await self._jtag_write("S6_ADDR", PROGRAM_ADDR, BIT_A2)
        await self._jtag_write("S6_ARM", PROGRAM_CTRL, PROG_EN)
        pre_go = await self._sep_read("S6_PRE_GO", PROGRAM_CTRL)
        done0, status0 = pre_go & PROG_DONE, pre_go & PROG_ERR

        async def _go() -> None:
            await self._jtag_write("S6_GO", PROGRAM_CTRL, PROG_EN | PROG_GO)

        go = cocotb.start_soon(_go())
        samples: list[int] = []
        lifecycle = "none"
        idle = 0
        for _ in range(POLL_BOUND):
            value = await self._sep_read("S6_REQ_POLL", PROGRAM_CTRL)
            samples.append(value)
            if lifecycle == "none":
                if value & PROG_BUSY:
                    lifecycle = "busy"
                elif value & PROG_DONE != done0:
                    lifecycle = "done-change"
                elif value & PROG_ERR != status0:
                    lifecycle = "status-change"
            idle = 0 if value & PROG_BUSY else idle + 1
            if go.done() and idle >= DATA0_SETTLE_READS:
                break
        else:
            raise AssertionError(
                f"S6_REQ_POLL: GO write not completed with program_busy 0 on "
                f"{DATA0_SETTLE_READS} consecutive samples within {POLL_BOUND} SEP_IN reads "
                f"(pre-GO 0x{pre_go:08x}, last 0x{samples[-1]:08x}, lifecycle={lifecycle})"
            )
        await go
        ctrl = samples[-1]
        self.waits.append(
            f"S6_REQ_POLL bound={POLL_BOUND} reads used={len(samples)} last=0x{ctrl:08x}"
        )
        _ctrl2, post, _busy2 = await self._fuse_read("S6_POST", BIT_A2)
        assert post == pre, (
            f"S6: data-0 program of A2=0x{BIT_A2:04x} changed dout 0x{pre:08x} -> 0x{post:08x}"
        )
        self._stamp("DATA0")
        self._chk(
            "CHK-EFUSE-JTAG-DATA0",
            "A2=0x%04x dout 0x%08x == 0x%08x (graded); lifecycle=%s status_pre=%d "
            "status_post=%d, pre-GO PROGRAM_CTRL=0x%08x, done/busy=%s over %d samples, "
            "PROGRAM_CTRL=0x%08x (logged only, LINKED-ISSUE: the program status an ignored "
            "data-0 program request leaves; the RDL says a data-0 request is ignored)",
            BIT_A2,
            pre,
            post,
            lifecycle,
            int(bool(status0)),
            int(bool(ctrl & PROG_ERR)),
            pre_go,
            ",".join(f"{int(bool(s & PROG_DONE))}/{int(bool(s & PROG_BUSY))}" for s in samples[:8]),
            len(samples),
            ctrl,
        )

    async def _prot_variants(self) -> None:
        legs = {}
        for name, prot in PROT_LEGS:
            data, rresp = await self._jtag_read(f"S9_{name}_RD", PROGRAM_CTRL, prot=prot)
            bresp = await self._jtag_write(
                f"S9_{name}_WR", PROGRAM_CTRL, data, check=False, prot=prot
            )
            legs[name] = (data, rresp, bresp)
        ref = legs["prot2"][0]
        bad = {n: (r, b) for n, (_d, r, b) in legs.items() if r != RESP_OKAY or b != RESP_OKAY}
        assert not bad, (
            f"S9: non-OKAY JTAG eFuse port response(s) (rresp, bresp) {bad} (LINKED-ISSUE: "
            f"whether the JTAG eFuse port refuses some AxPROT values)"
        )
        differ = {n: f"0x{d:08x}" for n, (d, _r, _b) in legs.items() if d != ref}
        assert not differ, (
            f"S9: EFUSE_PROGRAM_CTRL reads {differ} differ from the 0b010 reference 0x{ref:08x}"
        )
        self._chk(
            "CHK-EFUSE-JTAG-PROT",
            "prot5 rd=%d wr=%d data==ref y, prot0 rd=%d wr=%d data==ref y, prot2 rd=%d wr=%d "
            "(reference EFUSE_PROGRAM_CTRL=0x%08x; each write-back carries the word just read, "
            "so only its BRESP tells a taken write from a dropped one; LINKED-ISSUE: whether "
            "the JTAG eFuse port refuses some AxPROT values)",
            legs["prot5"][1],
            legs["prot5"][2],
            legs["prot0"][1],
            legs["prot0"][2],
            legs["prot2"][1],
            legs["prot2"][2],
            ref,
        )

    async def _restore(self) -> None:
        dut = cocotb.top
        readbacks = []
        for name, addr, word in (
            ("PROGRAM_CTRL", PROGRAM_CTRL, 0),
            ("READ_CTRL", READ_CTRL, 0),
            ("PROGRAM_ADDR", PROGRAM_ADDR, 0),
            ("READ_ADDR", READ_ADDR, 0),
            ("READ_TO", READ_TMO, TMO_RESET),
            ("PROG_TO", PROG_TMO, TMO_RESET),
        ):
            await self._jtag_write(f"S7_{name}", addr, word)
            rb = await self._sep_read(f"S7_{name}_RB", addr)
            mask = {"PROGRAM_CTRL": PROG_RW, "READ_CTRL": READ_RW}.get(name, WORD)
            assert rb & mask == word, (
                f"S7 {name}: readback 0x{rb:08x}, expected 0x{word:08x} over mask 0x{mask:08x}"
            )
            readbacks.append(f"{name}=0x{rb:08x}")
        dut.tb_lc_state.value = self.lc_s1
        cocotb.log.info(
            "STEP S7: %s; tb_lc_state driven back to 0x%02x", " ".join(readbacks), self.lc_s1
        )
        self._stamp("RESTORED")

    def _timeout_paths(self) -> None:
        cocotb.log.info(
            "CHK-TIMEOUT-PATHS: %d bounded waits, 0 expired: %s; %d JTAG writes and %d JTAG "
            "reads bound %d ns each; %d SEP_IN accesses bound %d ns (driver); every expiry "
            "raises AssertionError with the last observed state (last %s)",
            len(self.waits),
            "; ".join(self.waits),
            self.jtag_writes,
            self.jtag_reads,
            JTAG_ACCESS_TIMEOUT_NS,
            self.accesses,
            self.cfg.axi_timeout_ns,
            self._last,
        )
        self.chk_seen.append("CHK-TIMEOUT-PATHS")

    def _nonvac(self) -> None:
        terms = [t for t, _c, _ns in self.fence]
        assert terms == list(FENCE), f"fence terms {terms}, want {list(FENCE)}"
        zero = [t for t, c, _ns in self.fence if c <= 0]
        assert not zero, f"fence terms with zero accesses {zero}"
        times = [ns for _t, _c, ns in self.fence]
        assert all(b > a for a, b in zip(times, times[1:])), f"fence times not increasing {times}"
        cocotb.log.info(
            "CHK-NONVAC: %s (%s)",
            " < ".join(FENCE),
            ", ".join(f"{t} count={c} t={ns}ns" for t, c, ns in self.fence),
        )
        self.chk_seen.append("CHK-NONVAC")
