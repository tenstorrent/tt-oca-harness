# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A 64-bit CSR read on each crypto host path returns the data its spec defines.

`hw/sys/sep/doc/crypto.adoc` (integration-layer paragraph) states that one
64-bit AXI slave port from the SEP system fabric is decoded to the accelerators,
and that the host paths to OTBN, HMAC, AES, KMAC, ESRC, CSRNG and EDN are
converted to AXI4-Lite "with data-width conversion where required by the
endpoint". This test walks every host path the spec names. The shared register
driver issues 32-bit beats (`SepAxiRegDriver._AXI_SIZE = 2`), so this test
issues its 64-bit beats directly.

Two contracts apply, one per kind of path:

* CSRNG and EDN. `hw/ip/drbg/doc/architecture.adoc` ("Bus Protocol
  Adaptation") defines their 64-bit AXI4-Lite port: the lane adapter narrows a
  64-bit access to one 32-bit lane, selected by address bit [2], and a read
  with address bit [2] = 0 returns bits [63:32] as zero. A 64-bit read at an
  8-byte aligned address therefore returns the whole beat
  ``{32'h0, register}`` (CHK-WIDE-LANE). The register in the other lane of the
  granule reads non-zero (CTRL-WIDE-LANE-NEIGHBOUR), so a lane adapter that
  leaks it into bits [63:32] fails the compare.
* OTBN, HMAC, AES, KMAC and ESRC. Nothing narrows these paths, so the
  data-width conversion must return both words: a 64-bit read equals the two
  32-bit reads of the same words (CHK-WIDE-SPLIT).

`AxSIZE=3` is the whole stimulus. No burst is involved and none is possible:
`hw/sys/sep/doc/crypto.adoc` section "Single-Beat Access Only" states that any
crypto access with a non-zero `AxLEN` is answered DECERR and reaches no
accelerator. A single 64-bit beat is legal and is what software issues for a
64-bit load.

Golden. The 64-bit read is compared against the two 32-bit reads of the same
two words, taken from the DUT's own single-beat path -- the path the rest of
the suite already exercises -- so the comparison is wide-vs-single-beat and
never a re-computation. Each word is read twice first, and both passes must
agree: a pair that changes between them fails CHK-WIDE-NONVAC, because its
path would otherwise go uncompared. Every chosen pair is stable in this run:
six change only on a software write or an operation software starts, and
OTBN `STATUS` holds `BUSY_SEC_WIPE_INT` because the internal secure wipe after
reset needs randomness (OTBN theory of operation, "Secure Wipe") and this leaf
writes no register, so EDN stays disabled.

Addresses come from the generated register map by symbol, and only one 8-byte
aligned register pair of each block is touched: an address past a block's
populated extent is refused by design, and a refusal on this master is a
monitor failure, so the test does not go looking for one.

Every graded 64-bit read also grades the address handshake the testbench
master presented (AxADDR, AxLEN 0, AxSIZE 3), so the compare is made on the
transfer the contract names and not on a narrower one.

Coverage window. The owner window opens right before the 64-bit read of one
aperture and closes after the CHK line of that aperture passes, or on its FAIL.
The sampled condition of ``cp_wide_split`` and ``cp_wide_lane`` is the same
compare as the check: a single outstanding OKAY AxSIZE 3 read at an 8-byte
aligned address whose beat equals the last two OKAY 32-bit reads of its words
(``{high, low}``, or ``{32'h0, low}`` with a non-zero low word at CSRNG and EDN).
The 32-bit golden reads, the outstanding phase and the slot spread run with the
window closed.

Frontdoor only: ordinary AXI through the SEP fabric, no force, no backdoor.

Outstanding reads. A read issued after the previous one retired is answered
by a host path that is otherwise idle, so serial traffic exercises one path
however much of it there is. Concurrency is the only shape under which a
64-bit read can be answered with a DIFFERENT read's data, which is the
failure this phase grades. AXI permits it: several outstanding reads with
different ids, each answered with its own data (IHI 0022 A5.3).

The ids are distinct on purpose. AXI requires same-id read responses in
order (IHI 0022 A5.3), so a slave may hold a new read whose id matches an
in-flight one behind that one; equal ids would serialise the traffic and undo
the concurrency.

The depth is DV-owned (`CRYPTO_CONCURRENT_READS`), not read from the RTL: the
claim is data integrity under concurrency, which holds at any depth. The
concurrency itself is measured on the `s_axi` port: each phase counts the AR
handshakes accepted before the first R handshake and requires all of its reads
among them, so a path that accepts one read at a time fails the phase.

Checkers:
  CHK-WIDE-SPLIT   the 64-bit read equals the two 32-bit reads, at OTBN, HMAC,
                   AES, KMAC and ESRC
  CHK-WIDE-LANE    the 64-bit read returns the whole beat {32'h0, register at
                   its address}, at CSRNG and EDN
  CTRL-WIDE-LANE-NEIGHBOUR  the register in the other lane of the granule reads
                   non-zero, so a leak into bits [63:32] is visible
  CHK-WIDE-NONVAC  every aperture in the table read the same twice and was
                   compared
  CHK-WIDE-OUTSTANDING  eight concurrent 64-bit reads at the entropy source,
                   distinct ids and distinct addresses, all eight ARs accepted
                   before the first R, each returning its own data -- the
                   shape that catches one slot answering with another's
  CHK-WIDE-SLOTS   concurrent 64-bit reads at every aperture, distinct ids,
                   all ARs accepted before the first R, each returning the
                   whole-beat golden of that aperture's contract -- the same
                   integrity claim as CHK-WIDE-OUTSTANDING, carried to every
                   host path in the table rather than only the entropy source
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ReadOnly, RisingEdge, with_timeout
from env.sep_axi_agent import SepAxiOp
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_spec_tables import CRYPTO_CONCURRENT_READS
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from sep_reg_meta import sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_addr_handshake, take_handshake

SIZE_4B = 2
SIZE_8B = 3

# AXI read-response encoding (IHI 0022 A3.4.4).
RESP_OKAY = 0

# One entry per crypto host path named in hw/sys/sep/doc/crypto.adoc (integration layer)
# (OTBN, HMAC, AES, KMAC, ESRC, CSRNG, EDN), in that order. Each names an 8-byte
# aligned pair of 32-bit registers whose generated reset values are NOT both
# zero.
#
# The register choice is the point. A pair that reads zero compares 0 against 0,
# which a path that dropped the data entirely would also satisfy. Every pair
# below has a non-zero 64-bit value, and the lane-select paths have a non-zero
# low word. KMAC and ESRC additionally have two distinct non-zero halves, so the
# representative floor can detect zeroing, duplication and swapping. Pairs with
# one zero or equal halves still grade exact re-beating on their own path, but
# do not claim every mutation class locally.
APERTURES = (
    ("otbn", "OTBN_STATUS_REG_ADDR"),
    ("hmac", "HMAC_CFG_REG_ADDR"),
    ("aes", "AES_CTRL_AUX_SHADOWED_REG_ADDR"),
    ("kmac", "KMAC_CFG_REGWEN_REG_ADDR"),
    ("esrc", "ENTROPY_SOURCE_COMPONENT_ID_REG_ADDR"),
    ("csrng", "CSRNG_INT_STATE_READ_ENABLE_REG_ADDR"),
    ("edn", "EDN_BOOT_INS_CMD_REG_ADDR"),
)

# The paths whose 64-bit port selects one 32-bit lane by address bit [2]
# (hw/ip/drbg/doc/architecture.adoc, "Bus Protocol Adaptation"). An 8-byte
# aligned 64-bit read carries the register at that address in bits [31:0] and
# zero in bits [63:32].
LANE_SELECT = frozenset({"csrng", "edn"})
WORD_MASK = 0xFFFF_FFFF
BEAT_MASK = 0xFFFF_FFFF_FFFF_FFFF

# At least this many apertures must compare a non-zero golden, or the run is
# vacuous however green it looks. A separate floor requires both halves to be
# non-zero and distinct, which makes zero/duplicate/swap mutations observable.
MIN_NONZERO_APERTURES = 3
MIN_FULL_SENSITIVE_APERTURES = 2

# Concurrent-outstanding phase. Serial reads are answered by an otherwise idle
# host path, so they exercise one path however many are issued; only reads held
# in flight together can be answered with each other's data. The ids are
# distinct because a slave may legitimately order same-id reads behind one
# another, which would serialise the traffic and undo the concurrency.
#
# Eight-byte aligned entropy-source pairs, each with a different non-zero
# reset value in the generated map. Different values are what makes a
# cross-wired read visible: if the path returned another read's data the
# compare fails, where eight identical goldens would hide it.
OUTSTANDING_REGS = (
    "ENTROPY_SOURCE_COMPONENT_ID_REG_ADDR",
    "ENTROPY_SOURCE_FIFO_CTRL_REG_ADDR",
    "ENTROPY_SOURCE_HEALTH_TEST_CTRL_REG_ADDR",
    "ENTROPY_SOURCE_RING_OSC_ENABLE_REG_ADDR",
    "ENTROPY_SOURCE_DECORRELATOR_CTRL_REG_ADDR",
    "ENTROPY_SOURCE_GENERATOR_2_SAMPLE_CLK_CONFIG_REG_ADDR",
    "ENTROPY_SOURCE_GENERATOR_4_SAMPLE_CLK_CONFIG_REG_ADDR",
    "ENTROPY_SOURCE_ALERT_THRESHOLD_REG_ADDR",
)

# How many reads are held in flight. DV-owned (sep_spec_tables): the graded
# claim is that concurrent reads each return their own data, which holds at
# any depth, so no hardware slot count enters it.
OUTSTANDING_DEPTH = CRYPTO_CONCURRENT_READS

# A response must arrive within this window. Eight 64-bit reads on a 32-bit
# register bus settle in far fewer cycles; the cap stops a lost response
# spending the run timeout in one wait.
OUTSTANDING_TIMEOUT_NS = 20_000


async def _ar_accepted_before_r() -> int:
    """AR handshakes on ``s_axi`` before its first R handshake.

    Sampled in ReadOnly after each clock edge. An AR on the same edge as the
    first R is not counted, so the count holds only reads accepted while no
    response had yet been returned.
    """
    dut = cocotb.top
    arvalid, arready, rvalid, rready = (
        getattr(dut, f"s_axi_{s}") for s in ("arvalid", "arready", "rvalid", "rready")
    )
    accepted = 0
    while True:
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        if rvalid.value == 1 and rready.value == 1:
            return accepted
        if arvalid.value == 1 and arready.value == 1:
            accepted += 1


@pyuvm.test()
class sep_crypto_csr_wide_access_test(sep_base_test):
    """64-bit CSR reads across every crypto host path the spec names."""

    async def run_scenario(self) -> None:
        await self.bring_up_no_cpu()
        self.compared: dict[str, int] = {}
        self.nonzero: list[str] = []
        self.full_sensitive: list[str] = []
        self.slots_spread: list[str] = []

        for name, symbol in APERTURES:
            await self._check_aperture(name, sym(symbol))

        await self._check_outstanding()

        # The same integrity claim at every other aperture, so concurrency is
        # graded on each host path rather than only at the entropy source. One
        # address per aperture -- the one the phase above already proved
        # readable -- because concurrency is a property of the reads in
        # flight, not of which address they target, and probing further
        # registers risks a refusal that this master's monitor treats as a
        # failure.
        for name, symbol in APERTURES:
            await self._spread_slots(name, sym(symbol))

        total = len(APERTURES)
        assert len(self.compared) == total, (
            f"CHK-WIDE-NONVAC FAIL: {len(self.compared)} of {total} apertures "
            f"compared ({', '.join(self.compared) or 'none'})"
        )
        assert len(self.nonzero) >= MIN_NONZERO_APERTURES, (
            "CHK-WIDE-NONVAC FAIL: only "
            f"{len(self.nonzero)} aperture(s) compared a non-zero value "
            f"({', '.join(self.nonzero) or 'none'}), below the floor of "
            f"{MIN_NONZERO_APERTURES}. A compare of zero against zero passes "
            "even if the path returned nothing, so this run would be green "
            "without having tested re-beating."
        )
        assert len(self.full_sensitive) >= MIN_FULL_SENSITIVE_APERTURES, (
            "CHK-WIDE-NONVAC FAIL: only "
            f"{len(self.full_sensitive)} aperture(s) had distinct non-zero halves "
            f"({', '.join(self.full_sensitive) or 'none'}), below the floor of "
            f"{MIN_FULL_SENSITIVE_APERTURES}; zeroing, duplicating or swapping a "
            "half would not be observable across the required representative set"
        )
        assert len(self.slots_spread) == total, (
            f"CHK-WIDE-NONVAC FAIL: the slot spread ran at "
            f"{len(self.slots_spread)} aperture(s), not all {total}, so the "
            "concurrency is ungraded at the rest"
        )
        self.logger.info(
            "CHK-WIDE-NONVAC PASS: %d of %d apertures compared a 64-bit read "
            "against its single-beat golden, %d of them against a non-zero value; "
            "%d with distinct non-zero halves",
            len(self.compared),
            total,
            len(self.nonzero),
            len(self.full_sensitive),
        )

    async def _check_outstanding(self) -> None:
        """Eight concurrent 64-bit reads, distinct ids, distinct addresses.

        Serial reads are answered by an otherwise idle host path, so this is
        the only shape that can show one read being answered with another
        read's data.
        """
        addrs = [sym(n) for n in OUTSTANDING_REGS]
        golden = [await self._rd(a, SIZE_4B) & WORD_MASK for a in addrs]
        golden_hi = [await self._rd(a + 4, SIZE_4B) & WORD_MASK for a in addrs]
        want = [(h << 32) | lo for lo, h in zip(golden, golden_hi)]

        distinct = len(set(want))
        assert distinct >= 2, (
            "CHK-WIDE-OUTSTANDING FAIL: the eight pairs produced only "
            f"{distinct} distinct value(s), so a slot returning another slot's "
            "data would compare equal and go unseen"
        )

        # Non-blocking: every AR is presented before any R is consumed, so
        # all eight reads are in flight together. Awaiting each read in turn would retire
        # it before the next is issued, leaving nothing concurrent.
        axi = self.env.axi_agent.driver.axi
        inflight = cocotb.start_soon(_ar_accepted_before_r())
        events = [
            axi.init_read(address=a, length=8, size=SIZE_8B, arid=i) for i, a in enumerate(addrs)
        ]

        for i, (ev, addr, exp) in enumerate(zip(events, addrs, want)):
            await with_timeout(ev.wait(), OUTSTANDING_TIMEOUT_NS, "ns")
            # worst_resp, not int(resp or 0): an unreadable response must not
            # coerce to OKAY and let the check pass on a measurement that was
            # never taken. It returns RESP_TIMEOUT when nothing is readable.
            code = worst_resp(getattr(ev.data, "resp", None))
            assert code == RESP_OKAY, (
                f"CHK-WIDE-OUTSTANDING FAIL: outstanding read id={i} "
                f"@0x{addr:08x} returned resp={code}, expected OKAY"
            )
            raw = getattr(ev.data, "data", None)
            got = (
                int.from_bytes(bytes(raw), "little")
                if isinstance(raw, (bytes, bytearray))
                else int(raw)
            ) & BEAT_MASK
            assert got == exp, (
                f"CHK-WIDE-OUTSTANDING FAIL: outstanding read id={i} "
                f"@0x{addr:08x} returned 0x{got:016x}, but the same words read "
                f"32 bits at a time are 0x{exp:016x}. With eight reads in flight "
                "the path returned data that is not this transaction's."
            )
        accepted = take_handshake(inflight)
        assert accepted is not None and accepted >= len(addrs), (
            f"CHK-WIDE-OUTSTANDING FAIL: s_axi accepted {accepted} AR(s) before the "
            f"first R, not all {len(addrs)}; the reads were not in flight together"
        )

        self.logger.info(
            "CHK-WIDE-OUTSTANDING PASS: %d concurrent 64-bit reads (%d ARs accepted "
            "before the first R), distinct ids, each returned its own data (%d "
            "distinct values across the set)",
            len(addrs),
            accepted,
            distinct,
        )

    async def _spread_slots(self, name: str, addr: int) -> None:
        """Hold several 64-bit reads of one address in flight, distinct ids.

        Integrity under concurrency, carried to every host path in the table:
        each read must return the whole-beat golden of that path's contract
        (both words, or ``{32'h0, low}`` at CSRNG and EDN), so an aperture answering a
        concurrent read with zeros or stale data fails. A cross-wire between
        concurrent reads is not visible here, because every id reads the same
        word -- the entropy-source phase owns that case with distinct addresses.
        """
        lo = await self._rd(addr, SIZE_4B) & WORD_MASK
        hi = await self._rd(addr + 4, SIZE_4B) & WORD_MASK
        lane = name in LANE_SELECT
        want = lo if lane else (hi << 32) | lo

        axi = self.env.axi_agent.driver.axi
        inflight = cocotb.start_soon(_ar_accepted_before_r())
        events = [
            axi.init_read(address=addr, length=8, size=SIZE_8B, arid=i)
            for i in range(OUTSTANDING_DEPTH)
        ]
        for i, ev in enumerate(events):
            await with_timeout(ev.wait(), OUTSTANDING_TIMEOUT_NS, "ns")
            # worst_resp, not int(resp or 0): an unreadable response must not
            # coerce to OKAY and let the check pass on a measurement that was
            # never taken. It returns RESP_TIMEOUT when nothing is readable.
            code = worst_resp(getattr(ev.data, "resp", None))
            assert code == RESP_OKAY, (
                f"CHK-WIDE-SLOTS FAIL [{name}]: outstanding read id={i} "
                f"@0x{addr:08x} returned resp={code}, expected OKAY"
            )
            raw = getattr(ev.data, "data", None)
            got = (
                int.from_bytes(bytes(raw), "little")
                if isinstance(raw, (bytes, bytearray))
                else int(raw)
            ) & BEAT_MASK
            assert got == want, (
                f"CHK-WIDE-SLOTS FAIL [{name}]: outstanding read id={i} "
                f"@0x{addr:08x} returned 0x{got:016x}, expected 0x{want:016x} "
                f"from the single-beat golden (low=0x{lo:08x} high=0x{hi:08x})"
            )
        accepted = take_handshake(inflight)
        assert accepted is not None and accepted >= OUTSTANDING_DEPTH, (
            f"CHK-WIDE-SLOTS FAIL [{name}]: s_axi accepted {accepted} AR(s) before "
            f"the first R, not all {OUTSTANDING_DEPTH}; the reads were not in "
            "flight together"
        )
        self.slots_spread.append(name)
        self.logger.info(
            "CHK-WIDE-SLOTS PASS [%s]: %d concurrent 64-bit reads (%d ARs accepted "
            "before the first R), distinct ids, each returned the whole beat "
            "0x%016x (low=0x%08x high=0x%08x)",
            name,
            OUTSTANDING_DEPTH,
            accepted,
            want,
            lo,
            hi,
        )

    async def _rd(self, addr: int, size: int) -> int:
        seq = SepAxiAccessSeq("wide_rd", op=SepAxiOp.READ, addr=addr, length=1 << size, size=size)
        await self.start_seq(seq)
        assert seq.resp_ok, (
            f"read @0x{addr:08x} size={size} returned resp={seq.resp_code}, expected OKAY"
        )
        return seq.rdata

    async def _rd_wide(
        self, addr: int, length: int = 8, size: int = SIZE_8B
    ) -> tuple[int, int, dict[str, int] | None]:
        """One read the caller grades: (RRESP, whole beat, presented AR or None)."""
        ar = cocotb.start_soon(capture_addr_handshake("ar"))
        seq = SepAxiAccessSeq(
            "wide_rd",
            op=SepAxiOp.READ,
            addr=addr,
            length=length,
            size=size,
            allow_ungraded_read_resp=True,
        )
        await self.start_seq(seq)
        return seq.resp_code, seq.rdata & BEAT_MASK, take_handshake(ar)

    def _grade(self, ok: bool, msg: str) -> None:
        """Close the owner window first, then fail the leaf."""
        if not ok:
            close_graded_window(self.logger)
            raise AssertionError(msg)

    @staticmethod
    def _ar_ok(ar: dict[str, int] | None, base: int) -> bool:
        return ar is not None and ar["addr"] == base and ar["len"] == 0 and ar["size"] == SIZE_8B

    @staticmethod
    def _ar_txt(ar: dict[str, int] | None) -> str:
        if ar is None:
            return "AR not seen"
        return f"AR addr=0x{ar['addr']:08x} len={ar['len']} size={ar['size']}"

    async def _check_aperture(self, name: str, base: int) -> None:
        lo_a = await self._rd(base, SIZE_4B) & WORD_MASK
        hi_a = await self._rd(base + 4, SIZE_4B) & WORD_MASK
        lo_b = await self._rd(base, SIZE_4B) & WORD_MASK
        hi_b = await self._rd(base + 4, SIZE_4B) & WORD_MASK

        assert lo_a == lo_b and hi_a == hi_b, (
            f"CHK-WIDE-NONVAC FAIL [{name}] @0x{base:08x}: the words changed between "
            f"two single-beat reads (low 0x{lo_a:08x}->0x{lo_b:08x}, high "
            f"0x{hi_a:08x}->0x{hi_b:08x}), so this path has no stable comparand "
            "and would go uncompared"
        )

        lane = name in LANE_SELECT
        if lane:
            self._check_neighbour(name, base, lo_b, hi_b)

        open_graded_window(type(self).__name__, self.logger)
        try:
            code, wide, ar = await self._rd_wide(base)
            if lane:
                self._check_lane(name, base, code, wide, ar, lo_b, hi_b)
            else:
                self._check_split(name, base, code, wide, ar, lo_b, hi_b)
            # The window spans the clock edge of the sampled R handshake.
            await RisingEdge(cocotb.top.clk_i)
        finally:
            close_graded_window(self.logger)

    def _check_split(
        self,
        name: str,
        base: int,
        code: int,
        wide: int,
        ar: dict[str, int] | None,
        lo_b: int,
        hi_b: int,
    ) -> None:
        """CHK-WIDE-SPLIT: the 64-bit read equals the two 32-bit reads of its words."""
        golden = (hi_b << 32) | lo_b
        self._grade(
            code == RESP_OKAY and self._ar_ok(ar, base) and wide == golden,
            f"CHK-WIDE-SPLIT FAIL [{name}] @0x{base:08x}: the 64-bit read returned "
            f"resp={code} 0x{wide:016x} ({self._ar_txt(ar)}), but the same two words "
            f"read 32 bits at a time are 0x{golden:016x} (low=0x{lo_b:08x} "
            f"high=0x{hi_b:08x}); expected OKAY and AR len=0 size={SIZE_8B}. The host "
            "path changed the data of a 64-bit read.",
        )
        self.compared[name] = 2
        if golden:
            self.nonzero.append(name)
        if lo_b and hi_b and lo_b != hi_b:
            self.full_sensitive.append(name)
        self.logger.info(
            "CHK-WIDE-SPLIT PASS [%s]: 64-bit read resp=%d 0x%016x (%s) matches its two "
            "32-bit reads (low=0x%08x high=0x%08x full-sensitive=%d)",
            name,
            code,
            wide,
            self._ar_txt(ar),
            lo_b,
            hi_b,
            int(bool(lo_b and hi_b and lo_b != hi_b)),
        )

    def _check_neighbour(self, name: str, base: int, lo: int, hi: int) -> None:
        """CTRL-WIDE-LANE-NEIGHBOUR: both lanes of the granule read non-zero."""
        assert lo and hi, (
            f"CTRL-WIDE-LANE-NEIGHBOUR FAIL [{name}] @0x{base:08x}: the 32-bit reads "
            f"are low=0x{lo:08x} high=0x{hi:08x}; with a zero word, a lane adapter "
            "that returned nothing or leaked the other lane would compare equal"
        )
        self.logger.info(
            "CTRL-WIDE-LANE-NEIGHBOUR PASS [%s] @0x%08x: low=0x%08x, other lane "
            "high=0x%08x non-zero",
            name,
            base,
            lo,
            hi,
        )

    def _check_lane(
        self,
        name: str,
        base: int,
        code: int,
        wide: int,
        ar: dict[str, int] | None,
        lo: int,
        hi: int,
    ) -> None:
        """CHK-WIDE-LANE: the lane adapter returns the whole beat {32'h0, register}."""
        want = lo
        self._grade(
            code == RESP_OKAY and self._ar_ok(ar, base) and wide == want,
            f"CHK-WIDE-LANE FAIL [{name}] @0x{base:08x}: the 64-bit read returned "
            f"resp={code} 0x{wide:016x} ({self._ar_txt(ar)}); bits [63:32]="
            f"0x{wide >> 32:08x} bits [31:0]=0x{wide & WORD_MASK:08x}. Expected OKAY, "
            f"AR len=0 size={SIZE_8B} and the whole beat 0x{want:016x}: the 32-bit "
            f"register 0x{lo:08x} in bits [31:0] and zero in bits [63:32], where the "
            f"other lane holds 0x{hi:08x}.",
        )
        self.compared[name] = 1
        self.nonzero.append(name)
        self.logger.info(
            "CHK-WIDE-LANE PASS [%s]: 64-bit read resp=%d 0x%016x (%s) is the whole "
            "beat {32'h0, 0x%08x}; bits [63:32]=0x%08x while the other lane holds "
            "0x%08x",
            name,
            code,
            wide,
            self._ar_txt(ar),
            lo,
            wide >> 32,
            hi,
        )
