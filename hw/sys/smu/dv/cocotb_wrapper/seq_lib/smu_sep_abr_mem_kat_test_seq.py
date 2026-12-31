# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Adams Bridge known answers through the memory ports the SMU routes, on the SEP=1 wrapper.

The Adams Bridge memories are not inside the SEP: the engine's thirteen memory channels leave
the SEP as ``abr_mem_req_o`` / ``abr_mem_rsp_i``, cross ``sep_dtp_wrap`` and ``smu``, and end in
the memory macros of ``sep_ip_integration``. The engine keeps its keys, coefficients, signature
and public key there, so most single port bits that are stuck, missing or crossed on one side of a
channel change an answer or a word read back. "What a known answer cannot tell" below lists those
that do not, and those for which nothing is claimed.

Bring-up and the aperture are those of ``smu_sep_reset_inflight_test``: TEST_DEV posture, the SEP
debug module's system bus programs the SEP aperture, and ``ext_in`` carries every Adams Bridge
access. No SEP firmware runs and no signal is forced.

Sources of the expected values:

* the answers: NIST ACVP ML-DSA-87 (FIPS 204) and ML-KEM-1024 (FIPS 203) vectors, read from the
  generated headers of the SEP bench through its own loaders (``sep_abr_nist``,
  ``sep_abr_kem_nist``), the ones the SEP known-answer tests use. Nothing is copied here;
* the four values VERIFY-REJECT refuses: FIPS 204. The vector (ACVP tcId 151) is an invalid
  signature, so its result is not the submitted hash. Its z is in range (largest coefficient 524047,
  bound 524168) and its hint is well formed, so the verification must compute the hash. Neither 0,
  nor the complement of the submitted hash, nor the result of the valid case is that hash. Every
  other wrong value passes. What 0 and the complement mean (no result written) is explained in
  ``hw/sys/sep/bootrom/prod/doc/abr-mldsa-driver.adoc``: only the preload of the complement, the
  verify datapath and the zeroize write MLDSA_VERIFY_RES;
* the addresses: ``sep_addr.h``; the control and status fields: ``abr_reg.rdl``;
* the flow: ``hw/sys/sep/doc/adams_bridge.adoc`` (64-bit access as two register accesses, any
  number outstanding, a zeroize between operations);
* the port types: ``hw/sys/sep/doc/port_table.adoc`` and ``hw/sys/smu/doc/port_table.adoc``
  (``abr_mem_req_o``, ``abr_mem_rsp_i``). The field order below only locates a passive probe.

S1  SETUP: the aperture, the egress filter and the SW_RESET_N read of the parent, then its wait of
    32768 ``clk_smu_i`` plus a margin for the scratch-SRAM zeroing: the SMC harts fetch from that
    SRAM in this bench, and an inbound read issued behind a stalled fetch waits with it.
S2  KAT, one leg per operation, each compared word for word except VERIFY-REJECT:
    CHK-ABRMEM-KEYGEN, -SIGN, -VERIFY-READBACK, -VERIFY-ACCEPT, -REJECT-INPUTS, -VERIFY-REJECT
    (ML-DSA-87) and CHK-ABRMEM-KEM-KEYGEN, -KEM-ENCAPS, -KEM-DECAPS, -KEM-REJECT (ML-KEM-1024).
    VERIFY-REJECT requires a difference, which a lost input also gives. REJECT-INPUTS therefore
    reads the public key and the signature of that leg back, and CTRL-VERIFY-MU-WRITTEN records
    the delivery of mu, which is write-only. That leg writes its windows downwards and the accept
    leg upwards, so a write strobe that is stuck at 1 is seen for every word of a row.
    VERIFY-REJECT grades the verify result, not the memory ports. A wrong word in one compare
    of a verification does not stop the other compare. An access that fails stops both.
    The first leg that fails ends the run: the engine's state after a wrong answer is not
    defined, and a later leg would add no information.
S3  GUARD-ABRMEM-PORTS: a stimulus guard. Every write enable and read enable of the thirteen
    channels rose and fell at ``sep_dtp_wrap``. It fails when an enable stays at one level. It does
    not show that an operation used a channel: the zeroize after each operation writes every memory
    and reads all of them but ``w1``, so only ``w1.re`` needs an operation (the signing) to move.
    The use of the other channels rests on the answers.
    OBS-ABRMEM-TOGGLE: the port bits seen to rise and to fall at ``sep_dtp_wrap``, per field, the
    zeroize accesses included. Recorded; only the guard grades any of them, the enables.
    CHK-ABRMEM-TIMEOUT-PATHS, CHK-ABRMEM-NONVAC.

What a known answer cannot tell. The two sides of one memory can agree with each other when the same
permutation is applied to the write and the read address, or to the write and the read data. Such a
pair of faults can return the right answer, and no detection is claimed. The rest of this list comes
from a replay of the recorded port accesses with one bit stuck, and from reading the design, not
from fault runs, except where it says so:

* an enable stuck at 1 adds accesses. ``mem_inst0_bank1.re`` changed no answer in a fault run.
  The other enables were not tried, and for them nothing is claimed about the answers. The guard
  reports such a fault only when it is on the SEP side of the point where the bench samples the
  port;
* the address bits above the depth of the INST0 and INST1 channels are constant 0 and unused;
* bit 23 of each 24-bit coefficient lane (port bits 23, 47, 71 and 95, write and read data) stuck at
  0 changes nothing on any coefficient channel, because the ML-DSA modulus is below 2^23;
* the same bits stuck at 1 change nothing on ``mem_inst1``, ``mem_inst2`` and the four ``_masked``
  channels, because every reader of these takes bits [22:0] of a lane or fewer. On
  ``mem_inst0_bank0`` and ``mem_inst0_bank1`` the signature encoder takes all 24 bits, so there the
  fault reaches the signature that CHK-ABRMEM-SIGN compares. The secret key encoder takes 24 bits
  too, but no check reads the private key that it writes.

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_sep_abr_mem_kat_test --target compile_smu_chiplet
"""

from __future__ import annotations

import importlib.util
import random
import re
import sys
from collections import Counter

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, SimTimeoutError, with_timeout
from ocah_axi_vip import RESP_OKAY, resp_name, worst_resp

from seq_lib.smu_compose_helpers import hier, sample
from seq_lib.smu_dtp_sep_dm_dmi_test_seq import smu_dtp_sep_dm_dmi_test_seq
from seq_lib.smu_sep_reset_inflight_test_seq import (
    _REPO,
    EXT_IN_BOUND,
    FENCE_GAP,
    SRAM_ZERO_MARGIN,
    SRAM_ZERO_WORDS,
    _a,
    _a0,
    _lanes,
    _site_plan,
    smu_sep_reset_inflight_test_seq,
)
from seq_lib.smu_tb_pins import smu_scope


def _sep_env(name: str):
    """A stand-alone module of the SEP bench's ``env`` package, by path: this bench has an
    ``env`` package of its own, so the name cannot be imported."""
    alias = f"sep_bench_{name}"
    path = _REPO / "hw/sys/sep/dv/cocotb/env" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(alias, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[alias] = module
    spec.loader.exec_module(module)
    return module


DSA = _sep_env("sep_abr_nist")
KEM = _sep_env("sep_abr_kem_nist")

_ABR_RDL = _REPO / "vendor/chipsalliance/adams-bridge/upstream/src/abr_top/rtl/abr_reg.rdl"


def _rdl_reg(name: str) -> tuple[dict[str, int], dict[str, int]]:
    """Field masks and CTRL encodings of one packed register of ``abr_reg.rdl``."""
    text = _ABR_RDL.read_text(encoding="utf-8")
    end = re.search(rf"^    \}} {name};", text, re.MULTILINE)
    if end is None:
        raise KeyError(f"{name} is not a register of abr_reg.rdl")
    body = text[text.rindex("\n    reg {", 0, end.start()) : end.start()]
    masks, lsb = {}, 0
    for field, width in re.findall(r"\}\s*(\w+)(?:\[(\d+)\])?\s*=", body):
        bits = int(width or 1)
        masks[field] = ((1 << bits) - 1) << lsb
        lsb += bits
    return masks, {key: int(enc, 2) for enc, key in re.findall(r"\b([01]{3}) for (\S+)", body)}


_DSA_CTRL, _DSA_CMD = _rdl_reg("MLDSA_CTRL")
_KEM_CTRL, _KEM_CMD = _rdl_reg("MLKEM_CTRL")
_DSA_STATUS, _ = _rdl_reg("MLDSA_STATUS")
_KEM_STATUS, _ = _rdl_reg("MLKEM_STATUS")

ENTROPY = _a0("SEP_TOP_ABR_ABR_ENTROPY_BASE_ADDR")
ENTROPY_WORDS = _a("SEP_TOP_ABR_ABR_ENTROPY_NUM")
SEED = _a0("SEP_TOP_ABR_MLDSA_SEED_BASE_ADDR")
EXTERNAL_MU = _a0("SEP_TOP_ABR_MLDSA_EXTERNAL_MU_BASE_ADDR")
VERIFY_RES = _a0("SEP_TOP_ABR_MLDSA_VERIFY_RES_BASE_ADDR")
VERIFY_RES_WORDS = _a("SEP_TOP_ABR_MLDSA_VERIFY_RES_NUM")
PUBKEY = _a("SEP_TOP_ABR_MLDSA_PUBKEY_BASE_ADDR")
SIGNATURE = _a("SEP_TOP_ABR_MLDSA_SIGNATURE_BASE_ADDR")
PRIVKEY_IN = _a("SEP_TOP_ABR_MLDSA_PRIVKEY_IN_BASE_ADDR")
KEM_SEED_D = _a0("SEP_TOP_ABR_MLKEM_SEED_D_BASE_ADDR")
KEM_SEED_Z = _a0("SEP_TOP_ABR_MLKEM_SEED_Z_BASE_ADDR")
KEM_SHARED_KEY = _a0("SEP_TOP_ABR_MLKEM_SHARED_KEY_BASE_ADDR")
KEM_MSG = _a("SEP_TOP_ABR_MLKEM_MSG_BASE_ADDR")
KEM_DK = _a("SEP_TOP_ABR_MLKEM_DECAPS_KEY_BASE_ADDR")
KEM_EK = _a("SEP_TOP_ABR_MLKEM_ENCAPS_KEY_BASE_ADDR")
KEM_CT = _a("SEP_TOP_ABR_MLKEM_CIPHERTEXT_BASE_ADDR")

ENGINES = {
    "dsa": (
        _a("SEP_TOP_ABR_MLDSA_CTRL_BASE_ADDR"),
        _a("SEP_TOP_ABR_MLDSA_STATUS_BASE_ADDR"),
        _DSA_CTRL,
        _DSA_STATUS,
    ),
    "kem": (
        _a("SEP_TOP_ABR_MLKEM_CTRL_BASE_ADDR"),
        _a("SEP_TOP_ABR_MLKEM_STATUS_BASE_ADDR"),
        _KEM_CTRL,
        _KEM_STATUS,
    ),
}
DSA_KEYGEN = _DSA_CMD["KEYGEN"]
DSA_SIGN = _DSA_CMD["SIGNING"] | _DSA_CTRL["EXTERNAL_MU"]
DSA_VERIFY = _DSA_CMD["VERIFYING"] | _DSA_CTRL["EXTERNAL_MU"]

# Accesses kept outstanding on ext_in; adams_bridge.adoc states no limit and in-order service.
WINDOW = 8
# Bench reach bounds in clk_smu_i, not specification times: the documents give no duration. The
# longest command, the signing vector, was seen to take about 240,000.
READY_BOUND = 100_000
COMMAND_BOUND = 500_000
POLL_GAP = 200
KAT_ID = 0x30
LEGS = (
    "KEYGEN",
    "SIGN",
    "VERIFY-ACCEPT",
    "VERIFY-REJECT",
    "KEM-KEYGEN",
    "KEM-ENCAPS",
    "KEM-DECAPS",
    "KEM-REJECT",
)
# Each leg: READY before the command, VALID after it, and VALID low and READY after its zeroize.
LEG_SITES = Counter(status=4)

# sep_crypto_pkg::abr_mem_req_t and abr_mem_rsp_t, the types the SEP and SMU port tables give for
# abr_mem_req_o and abr_mem_rsp_i, most significant field first. The field order only locates a
# passive probe; no expected value comes from it. The total is compared with the width of the port,
# so a layout change stops the run.
_CH = ("we", 1), ("waddr", 11), ("wdata", 96), ("re", 1), ("raddr", 11)
_COEFF = tuple(
    f"mem_{inst}{mask}"
    for mask in ("", "_masked")
    for inst in ("inst0_bank0", "inst0_bank1", "inst1", "inst2")
)
REQ_FIELDS = (
    ("clk", 1),
    *((f"w1.{n}", w) for n, w in (("we", 1), ("waddr", 9), ("wdata", 4), ("re", 1), ("raddr", 9))),
    *(
        (f"{bank}.{n}", w)
        for bank in ("sk_bank0", "sk_bank1")
        for n, w in (("we", 1), ("waddr", 10), ("wdata", 32), ("re", 1), ("raddr", 10))
    ),
    *((f"{mem}.{n}", w) for mem in _COEFF for n, w in _CH),
    ("sig_z.we", 1),
    ("sig_z.waddr", 8),
    ("sig_z.wdata", 160),
    ("sig_z.wstrobe", 20),
    ("sig_z.re", 1),
    ("sig_z.raddr", 8),
    ("pk_mem.we", 1),
    ("pk_mem.waddr", 6),
    ("pk_mem.wdata", 320),
    ("pk_mem.wstrobe", 40),
    ("pk_mem.re", 1),
    ("pk_mem.raddr", 6),
)
RSP_FIELDS = (
    ("w1.rdata", 4),
    *((f"{mem}.rdata", 96) for mem in _COEFF),
    ("sk_bank0.rdata", 32),
    ("sk_bank1.rdata", 32),
    ("sig_z.rdata", 160),
    ("pk_mem.rdata", 320),
)
# Address bits the narrower coefficient channels do not use (constant 0, not counted).
ADDR_USED = {"inst0": 10, "inst1": 6}


def _used_mask(name: str, width: int) -> int:
    if name == "clk":
        return 0
    if name.endswith("addr"):
        for inst, bits in ADDR_USED.items():
            if inst in name:
                return (1 << bits) - 1
    return (1 << width) - 1


class _PortTap:
    """The bits of one packed port seen to rise and to fall between two clk_smu_i samples."""

    def __init__(self, handle, name: str, fields) -> None:
        self.handle = handle
        self.name = name
        self.fields = fields
        self.width = sum(w for _, w in fields)
        assert len(handle) == self.width, (
            f"{name} is {len(handle)} bits, the field list of this leaf has {self.width}: "
            "sep_crypto_pkg changed the memory port layout"
        )
        self.prev = None
        self.rise = 0
        self.fall = 0

    def sample(self) -> None:
        bits = str(self.handle.value)
        value = int(bits, 2) if set(bits) <= {"0", "1"} else int(re.sub("[^1]", "0", bits), 2)
        if self.prev is not None and value != self.prev:
            self.rise |= value & ~self.prev
            self.fall |= self.prev & ~value
        self.prev = value

    def by_field(self) -> dict[str, tuple[int, int, int]]:
        """Per field: used bits, bits seen to rise, bits seen to fall."""
        out, lsb = {}, self.width
        for name, width in self.fields:
            lsb -= width
            used = _used_mask(name, width)
            if used:
                out[name] = (
                    used.bit_count(),
                    ((self.rise >> lsb) & used).bit_count(),
                    ((self.fall >> lsb) & used).bit_count(),
                )
        return out

    def quiet(self) -> dict[str, tuple[str, str]]:
        """Per field with a missing direction: the used bits that never rose / never fell."""
        out, lsb = {}, self.width
        for name, width in self.fields:
            lsb -= width
            used = _used_mask(name, width)
            up, down = used & ~(self.rise >> lsb), used & ~(self.fall >> lsb)
            if up or down:
                out[name] = (hex(up), hex(down))
        return out


class _LegFailed(Exception):
    """A leg did not return the known answer; the run ends and the checkers report it."""


class smu_sep_abr_mem_kat_test_seq(smu_sep_reset_inflight_test_seq):
    """ML-DSA-87 and ML-KEM-1024 known answers over ``ext_in``.

    ``smu_sep_otbn_mem_walk_test_seq`` replaces the class values below and ``_main``.
    """

    TAG = "ABRMEM"
    PORTS = (("abr_mem_req_o", REQ_FIELDS), ("abr_mem_rsp_i", RSP_FIELDS))
    ENABLES = (".we", ".re")
    FENCE = ("SETUP", "KAT")
    # The step list: wait sites of S2, and the checkers that compare words read back.
    S2_SITES = Counter({kind: n * len(LEGS) for kind, n in LEG_SITES.items()})
    # One per operation, and the read-back of the inputs of the two verifications.
    WORD_CHECKERS = len(LEGS) + 2

    def __init__(self, test) -> None:
        super().__init__(test)
        self.seed = test.random_seed()
        self.rng = random.Random(self.seed)
        self.kat_cyc = 0
        self.taps: tuple[_PortTap, ...] = ()
        self.compared: dict[str, int] = {}
        self.leg = "SETUP"
        self.states: dict[str, str] = {}
        self.accesses = 0
        self.longest = 0

    # ---- transport -----------------------------------------------------------------------

    async def _port_tap(self) -> None:
        clk = self.dut.clk_smu_i
        while True:
            await RisingEdge(clk)
            self.kat_cyc += 1
            for tap in self.taps:
                tap.sample()

    async def _finish_access(self, event, addr: int, nbytes: int, write: bool) -> tuple[int, ...]:
        kind = "write" if write else "read"
        start = self.kat_cyc
        try:
            await with_timeout(event.wait(), round(EXT_IN_BOUND * self.period), "ns")
        except SimTimeoutError:
            self._expire("ext_in", f"0x{addr:08x}", EXT_IN_BOUND, EXT_IN_BOUND, "no response")
            self._fail(self.leg, f"no response to the {kind} at SEP-local 0x{addr:08x}")
        self._count()
        self.accesses += 1
        self.longest = max(self.longest, self.kat_cyc - start)
        resp = worst_resp(getattr(event.data, "resp", None))
        if resp != RESP_OKAY:
            self._fail(
                self.leg,
                f"the {kind} at SEP-local 0x{addr:08x} answered {resp_name(resp)}, expected OKAY",
            )
        return () if write else _lanes(event.data.data, nbytes)

    @staticmethod
    def _beats(base: int, words: int):
        """Aligned 64-bit accesses, and a 32-bit one for an odd last word."""
        assert base % 8 == 0, f"0x{base:08x} is not 8-byte aligned"
        for i in range(0, words, 2):
            yield i, min(2, words - i)

    async def _write_words(self, base: int, words, descending: bool = False) -> int:
        """Write ``words``; returns the number of accesses, each of which answered OKAY.

        ``descending`` issues the same accesses from the last one to the first. Each access still
        writes its low word first (``adams_bridge.adoc``, ABR access size).
        """
        pending, okay = [], 0
        beats = list(self._beats(base, len(words)))
        for i, n in reversed(beats) if descending else beats:
            data = b"".join(w.to_bytes(4, "little") for w in words[i : i + n])
            addr = base + 4 * i
            event = self.master.init_write(self._g(addr), data, size=1 + n, id=KAT_ID)
            pending.append((event, addr, 4 * n))
            if len(pending) == WINDOW:
                await self._finish_access(*pending.pop(0), True)
                okay += 1
        for item in pending:
            await self._finish_access(*item, True)
            okay += 1
        return okay

    async def _read_words(self, base: int, count: int) -> list[int]:
        pending, out = [], []
        for i, n in self._beats(base, count):
            addr = base + 4 * i
            event = self.master.init_read(self._g(addr), 4 * n, size=1 + n, id=KAT_ID)
            pending.append((event, addr, 4 * n))
            if len(pending) == WINDOW:
                out.extend(await self._finish_access(*pending.pop(0), False))
        for item in pending:
            out.extend(await self._finish_access(*item, False))
        return out

    async def _word(self, addr: int, value: int | None = None) -> int:
        """One 32-bit register access: a write when ``value`` is given."""
        if value is None:
            event = self.master.init_read(self._g(addr), 4, size=2, id=KAT_ID)
            return (await self._finish_access(event, addr, 4, False))[0]
        event = self.master.init_write(
            self._g(addr), value.to_bytes(4, "little"), size=2, id=KAT_ID
        )
        await self._finish_access(event, addr, 4, True)
        return value

    # ---- one operation -------------------------------------------------------------------

    def _expire(self, kind: str, label: str, bound: int, used: int, last: str) -> None:
        """Record an expired wait; the caller fails the leg by its checker name."""
        soft, self.soft = self.soft, True
        try:
            self._site(kind, label, bound, used, last, True)
        finally:
            self.soft = soft

    async def _poll(self, leg: str, what: str, addr: int, reached, broken, bound: int) -> int:
        """Read ``addr`` until ``reached``; ``broken`` or the bound fails the leg."""
        start = self.kat_cyc
        while True:
            value = await self._word(addr)
            used = self.kat_cyc - start
            if broken(value) or reached(value) or used >= bound:
                break
            await ClockCycles(self.dut.clk_smu_i, POLL_GAP)
        last = f"0x{value:08x}"
        if broken(value) or not reached(value):
            self._expire("status", f"{leg}_{what}", bound, used, last)
            self._fail(leg, f"{what}: SEP-local 0x{addr:08x} reads {last} after {used} clk_smu_i")
        self._site("status", f"{leg}_{what}", bound, used, last, False)
        self.states[what] = last
        return used

    async def _status(self, leg: str, engine: str, what: str, field: str, want: bool, bound: int):
        """Wait for one STATUS field; STATUS.ERROR fails the leg."""
        _, addr, _, masks = ENGINES[engine]
        return await self._poll(
            leg,
            what,
            addr,
            lambda value: bool(value & masks[field]) == want,
            lambda value: bool(value & masks["ERROR"]),
            bound,
        )

    def _fail(self, leg: str, why: str) -> None:
        self._verdict(f"CHK-{self.TAG}-{leg}", f"CHK-{self.TAG}-{leg}: {why}", False, True)
        raise _LegFailed(leg)

    async def _operate(
        self, leg: str, engine: str, command: int, inputs, descending: bool = False
    ) -> dict[int, int]:
        """READY, the inputs and fresh masking entropy, the command, VALID. Returns the number of
        OKAY write accesses per input window. ``descending`` is the write order in each window."""
        self.leg = leg
        self._log(f"STEP S2 {leg} @{self._now():.1f}ns")
        await self._status(leg, engine, "ready", "READY", True, READY_BOUND)
        okay = {base: await self._write_words(base, words, descending) for base, words in inputs}
        await self._write_words(ENTROPY, [self.rng.getrandbits(32) for _ in range(ENTROPY_WORDS)])
        await self._word(ENGINES[engine][0], command)
        used = await self._status(leg, engine, "valid", "VALID", True, COMMAND_BOUND)
        self._log(f"OBSERVATION S2 {leg} VALID seen {used} clk_smu_i after the command")
        return okay

    async def _zeroize(self, leg: str, engine: str) -> None:
        await self._word(ENGINES[engine][0], ENGINES[engine][2]["ZEROIZE"])
        await self._status(leg, engine, "cleared", "VALID", False, READY_BOUND)
        await self._status(leg, engine, "zeroized", "READY", True, READY_BOUND)
        moved = sum(up + down for tap in self.taps for _, up, down in tap.by_field().values())
        self._log(
            f"OBS-{self.TAG}-TOGGLE: after {leg} cumulative port directions seen={moved} "
            f"at cycle {self.kat_cyc}"
        )

    async def _compare(self, leg: str, parts, chk: str | None = None) -> bool:
        """Read each window back and compare every word with its known answer; True when equal."""
        chk = chk or f"CHK-{self.TAG}-{leg}"
        total, bad = 0, []
        for name, base, want in parts:
            got = await self._read_words(base, len(want))
            total += len(got)
            diff = [i for i, (g, w) in enumerate(zip(got, want, strict=True)) if g != w]
            if diff:
                i = diff[0]
                bad.append(
                    f"{name}: {len(diff)} of {len(want)} words differ, first word {i} "
                    f"got=0x{got[i]:08x} want=0x{want[i]:08x}"
                )
        self.compared[chk] = total
        names = ", ".join(f"{name} ({len(want)} words)" for name, _, want in parts)
        self._verdict(
            chk, f"{chk}: {names} equal to the expected words; differences={bad}", bad, []
        )
        return not bad

    async def _answer(self, leg: str, parts) -> None:
        if not await self._compare(leg, parts):
            raise _LegFailed(leg)

    async def _verify(self, leg: str, chk: str, pk, mu, sig, descending: bool = False) -> bool:
        """One verification up to VALID, then the read-back of its inputs as checker ``chk``.

        The host writes the public key and the signature a word at a time into 320-bit and
        160-bit rows. A strobe that is stuck at 1 damages its word at each write of another word of
        the row, and the write of the word itself repairs it. The two verifications therefore write
        in opposite orders, so that each word has a later write in its row in one of them.
        MLDSA_EXTERNAL_MU is write-only (``abr_reg.rdl``), so its delivery rests on
        the responses and on the gate: MLDSA_CTRL has the same ``swwe = abr_ready``, READY is 1
        before the writes, and VALID after them shows that the command was taken.
        """
        inputs = [(PUBKEY, pk), (EXTERNAL_MU, mu), (SIGNATURE, sig)]
        okay = await self._operate(leg, "dsa", DSA_VERIFY, inputs, descending)
        self._log(
            f"CTRL-VERIFY-MU-WRITTEN: leg={leg} words={len(mu)} accesses okay="
            f"{okay[EXTERNAL_MU]} gate=READY_before({self.states['ready']}),"
            f"CTRL_taken(VALID {self.states['valid']})"
        )
        parts = [("written public key", PUBKEY, pk), ("written signature", SIGNATURE, sig)]
        return await self._compare(leg, parts, chk)

    # ---- S2 ------------------------------------------------------------------------------

    async def _dsa(self) -> None:
        await self._operate("KEYGEN", "dsa", DSA_KEYGEN, [(SEED, DSA.NIST_KG_SEED)])
        await self._answer("KEYGEN", [("public key", PUBKEY, DSA.NIST_KG_PK)])
        await self._zeroize("KEYGEN", "dsa")

        inputs = [(PRIVKEY_IN, DSA.NIST_SG_SK), (EXTERNAL_MU, DSA.NIST_SG_MU)]
        await self._operate("SIGN", "dsa", DSA_SIGN, inputs)
        await self._answer("SIGN", [("signature", SIGNATURE, DSA.NIST_SG_SIG)])
        await self._zeroize("SIGN", "dsa")

        # abr_reg.rdl, MLDSA_VERIFY_RES: "If this register is equal to the first part of the given
        # signature, i.e. c~, the signature is verified."
        leg = "VERIFY-ACCEPT"
        pk, mu, sig = DSA.NIST_SV_OK_PK, DSA.NIST_SV_OK_MU, DSA.NIST_SV_OK_SIG
        loaded = await self._verify(leg, "CHK-ABRMEM-VERIFY-READBACK", pk, mu, sig)
        head = sig[:VERIFY_RES_WORDS]
        if not await self._compare(leg, [("verify result", VERIFY_RES, head)]) or not loaded:
            raise _LegFailed(leg)
        await self._zeroize(leg, "dsa")

        # An invalid signature gives a result that differs from its hash c~ (the same RDL rule). The
        # accepted result equals ``head``, compared above. 0 and ~c~ are refused on the basis of
        # FIPS 204: in ACVP tcId 151 z is in range (524047 < 524168) and the hint is well formed, so
        # the verification must compute the hash, and neither value is that hash. Explanation only:
        # they are what the register holds when no result was written (abr-mldsa-driver.adoc, "Why a
        # verify that never ran cannot pass"). Every other wrong value passes.
        leg = "VERIFY-REJECT"
        pk, mu, sig = DSA.NIST_SV_BAD_PK, DSA.NIST_SV_BAD_MU, DSA.NIST_SV_BAD_SIG
        loaded = await self._verify(leg, "CHK-ABRMEM-REJECT-INPUTS", pk, mu, sig, True)
        got = await self._read_words(VERIFY_RES, VERIFY_RES_WORDS)
        chk = f"CHK-ABRMEM-{leg}"
        self.compared[chk] = len(got)
        own = sig[:VERIFY_RES_WORDS]
        start = [word ^ 0xFFFFFFFF for word in own]
        same = (got == own, got == head, not any(got), got == start)
        self._verdict(
            chk,
            f"{chk}: the verify result of ACVP tcId {DSA.NIST_SV_BAD_TCID} (first word "
            f"0x{got[0]:08x}) equals the commitment hash of the submitted signature={same[0]}, "
            f"equals the result of the accepted signature={same[1]}; not written: zero={same[2]}, "
            f"complement of the submitted hash={same[3]} (all must be False)",
            same,
            (False, False, False, False),
        )
        if any(same) or not loaded:
            raise _LegFailed(leg)
        await self._zeroize(leg, "dsa")

    async def _kem(self) -> None:
        inputs = [(KEM_SEED_D, KEM.NIST_KEM_KG_D), (KEM_SEED_Z, KEM.NIST_KEM_KG_Z)]
        await self._operate("KEM-KEYGEN", "kem", _KEM_CMD["KEYGEN"], inputs)
        await self._answer(
            "KEM-KEYGEN",
            [
                ("encapsulation key", KEM_EK, KEM.NIST_KEM_KG_EK),
                ("decapsulation key", KEM_DK, KEM.NIST_KEM_KG_DK),
            ],
        )
        await self._zeroize("KEM-KEYGEN", "kem")

        inputs = [(KEM_EK, KEM.NIST_KEM_ENC_EK), (KEM_MSG, KEM.NIST_KEM_ENC_M)]
        await self._operate("KEM-ENCAPS", "kem", _KEM_CMD["ENCAPS"], inputs)
        await self._answer(
            "KEM-ENCAPS",
            [
                ("ciphertext", KEM_CT, KEM.NIST_KEM_ENC_C),
                ("shared key", KEM_SHARED_KEY, KEM.NIST_KEM_ENC_K),
            ],
        )
        await self._zeroize("KEM-ENCAPS", "kem")

        for leg, dk, ct, key in (
            ("KEM-DECAPS", KEM.NIST_KEM_DEC_OK_DK, KEM.NIST_KEM_DEC_OK_C, KEM.NIST_KEM_DEC_OK_K),
            ("KEM-REJECT", KEM.NIST_KEM_DEC_BAD_DK, KEM.NIST_KEM_DEC_BAD_C, KEM.NIST_KEM_DEC_BAD_K),
        ):
            await self._operate(leg, "kem", _KEM_CMD["DECAPS"], [(KEM_DK, dk), (KEM_CT, ct)])
            await self._answer(leg, [("shared key", KEM_SHARED_KEY, key)])
            await self._zeroize(leg, "kem")

    async def _main(self) -> None:
        self._enter("KAT", "S2", "ML-DSA-87 and ML-KEM-1024 known answers over ext_in")
        self._log(f"SEED: RANDOM_SEED={self.seed} (masking entropy only; no answer depends on it)")
        await self._dsa()
        await self._kem()
        self.steps["S2"] = True

    # ---- S3 ------------------------------------------------------------------------------

    def _ports(self) -> None:
        fields = {}
        for tap in self.taps:
            fields.update(tap.by_field())
        total = 2 * sum(used for used, _, _ in fields.values())
        moved = sum(up + down for _, up, down in fields.values())
        for name, (used, up, down) in fields.items():
            self._log(f"OBS-{self.TAG}-TOGGLE: {name} bits={used} rose={up} fell={down}")
        for tap in self.taps:
            self._log(
                f"OBS-{self.TAG}-TOGGLE: {tap.name} bits never seen to rise / fall={tap.quiet()}"
            )
        self._log(
            f"OBS-{self.TAG}-TOGGLE: {moved} of {total} port directions seen at sep_dtp_wrap over "
            f"{self.kat_cyc} clk_smu_i; recorded, not compared"
        )
        idle = [
            name
            for name, counts in fields.items()
            if name.endswith(self.ENABLES) and counts != (1, 1, 1)
        ]
        if idle:
            self._guard_fail(
                f"GUARD-{self.TAG}-PORTS: enables that did not both rise and fall: {idle}; no "
                "access moved them up to here, or a fault holds them"
            )
        else:
            self._log(f"GUARD-{self.TAG}-PORTS: every write and read enable rose and fell")

    async def _close(self) -> None:
        self._ports()
        for rec in self.sites:
            self._log(
                f"TIMEOUT-PATH {rec['step']} {rec['kind']} {rec['label']}: bound={rec['bound']} "
                f"used={rec['used']} {'EXPIRED' if rec['expired'] else 'ok'} last={rec['last']}"
            )
        self._log(
            f"TIMEOUT-PATH S2 ext_in: {self.accesses} accesses, not listed one by one: "
            f"bound={EXT_IN_BOUND} longest={self.longest} clk_smu_i"
        )
        plan = {"S1": _site_plan()["S1"], "S2": self.S2_SITES}
        seen = {
            step: Counter(r["kind"] for r in self.sites if r["step"] == step and r["kind"] != "dmi")
            for step in plan
        }
        wrong = {
            step: (dict(seen[step]), dict(plan[step])) for step in plan if seen[step] != plan[step]
        }
        expired = sum(rec["expired"] for rec in self.sites)
        self._verdict(
            f"CHK-{self.TAG}-TIMEOUT-PATHS",
            f"CHK-{self.TAG}-TIMEOUT-PATHS: {len(self.sites)} waits, none expired, sites per step "
            "and kind as the step list",
            (expired, wrong),
            (0, {}),
        )
        await ClockCycles(self.dut.clk_smu_i, FENCE_GAP)
        stamps = [self.terms.get(term, [None, 0]) for term in self.FENCE]
        times = [stamp[0] for stamp in stamps] + [self._now()]
        fence = " < ".join(f"{t}@{at}ns" for t, at in zip((*self.FENCE, "PASS"), times))
        self._verdict(
            f"CHK-{self.TAG}-NONVAC",
            f"CHK-{self.TAG}-NONVAC: {fence}, words read per checker={self.compared}",
            (
                None not in times and all(a < b for a, b in zip(times, times[1:])),
                all(count > 0 for _, count in stamps),
                len(self.compared),
                all(self.compared.values()),
            ),
            (True, True, self.WORD_CHECKERS, True),
        )

    async def run(self) -> None:
        await smu_dtp_sep_dm_dmi_test_seq.run(self)
        assert self.s1_ok and self.s2_ok and self.s3_ok, "SEP debug bring-up incomplete"
        setup_tap = cocotb.start_soon(self._tap())
        try:
            await self._s1_setup(self.jtag)
        finally:
            setup_tap.cancel()
        assert sample(self.dut.sep_reset_n_o, "sep_reset_n_o") == 1, "sep_reset_n_o is not released"
        wait = SRAM_ZERO_WORDS + SRAM_ZERO_MARGIN
        await ClockCycles(self.dut.clk_smu_i, wait)
        self._log(f"OBSERVATION S1 scratch-SRAM zeroing wait: {wait} clk_smu_i")
        scope = smu_scope(self.dut)
        self.taps = tuple(
            _PortTap(hier(scope, f"u_sep_dtp_wrap.{name}"), name, fields)
            for name, fields in self.PORTS
        )
        port_tap = cocotb.start_soon(self._port_tap())
        try:
            await self._main()
        except _LegFailed as exc:
            self._ports()
            raise AssertionError(f"leg {exc} failed: {self.failures}") from None
        finally:
            port_tap.cancel()
        await self._close()
        if self.failures:
            raise AssertionError(f"{len(self.failures)} checker compare(s) failed: {self.failures}")
        self.done = True
