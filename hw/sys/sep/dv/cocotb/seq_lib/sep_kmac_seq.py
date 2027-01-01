# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""OpenTitan KMAC run-control driver (direct AXI on the SEP CPU-LSU bus).

``keyed_mac`` runs one keyed KMAC-256 (cSHAKE, PREFIX="KMAC") over a message, with
the key either from the KM sideload port (CFG.sideload=1) or the public KEY_SHARE
CSRs (SW-key path, sideload=0). ``run_family`` runs one SHA3, SHAKE, cSHAKE or
SW-key KMAC operation of any strength from a ``SepKmacCfg``. Direct AXI, like
SepAes/SepHmac. Masking is enabled (EnMasking), so the digest is read as STATE
share0 ^ share1. 32-bit beats (size=2).

KMAC register map (base from the generated SEP header; offsets from kmac.adoc):
  CFG_SHADOWED @ 0x014 (shadowed: written twice)   CMD @ 0x018   STATUS @ 0x01C
  KEY_SHARE0_0 @ 0x030 .. KEY_SHARE0_15 @ 0x06C    KEY_SHARE1_0 @ 0x070
  KEY_LEN @ 0x0B0   PREFIX_0 @ 0x0B4   ERR_CODE @ 0x0E0
  STATE share0 @ 0x400, share1 @ 0x500   MSG_FIFO window @ 0x800
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles
from env.sep_axi_agent import SepAxiOp

# Shared SP800-185 encoders so the DUT PREFIX / KMAC right_encode(L) bytes match
# the golden by construction.
from env.sep_kmac_golden import encode_string, right_encode
from ocah_axi_vip import RESP_OKAY
from sep_reg_meta import KMAC, sym

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_hmac_seq import reg_array

KMAC_BASE = sym("KMAC_REG_MAP_BASE_ADDR")
KMAC_INTR_STATE = KMAC.addr("INTR_STATE")
KMAC_CFG_SHADOWED = KMAC.addr("CFG_SHADOWED")
KMAC_CMD = KMAC.addr("CMD")
KMAC_STATUS = KMAC.addr("STATUS")
KMAC_KEY_SHARE0_0 = sym("KMAC_KEY_SHARE0_0__REG_ADDR")
KMAC_KEY_SHARE1_0 = sym("KMAC_KEY_SHARE1_0__REG_ADDR")
KMAC_KEY_LEN = KMAC.addr("KEY_LEN")
KMAC_PREFIX_0 = sym("KMAC_PREFIX_0__REG_ADDR")
KMAC_ERR_CODE = KMAC.addr("ERR_CODE")
KMAC_STATE_S0 = sym("KMAC_STATE_MEM_BASE_ADDR")
KMAC_STATE_S1 = sym("KMAC_STATE_MEM_BASE_ADDR") + (sym("KMAC_STATE_MEM_SIZE") // 2)
KMAC_MSG_FIFO = sym("KMAC_MSG_FIFO_MEM_BASE_ADDR")

KMAC_KEY_SHARE0 = reg_array("KMAC_KEY_SHARE0")
KMAC_KEY_SHARE1 = reg_array("KMAC_KEY_SHARE1")
KMAC_PREFIX = reg_array("KMAC_PREFIX")
KMAC_NUM_PUBLIC_KEY = len(KMAC_KEY_SHARE0)
KMAC_NUM_PREFIX = len(KMAC_PREFIX)
KMAC_KEY_WORDS = 8  # 256-bit key
KMAC_DIGEST_WORDS = 8  # 256-bit MAC

# CMD.cmd command codes and the CFG_SHADOWED mode and kstrength codes come from
# the field enums of vendor/lowRISC/opentitan/upstream/hw/ip/kmac/data/kmac.hjson
# (CMD.cmd: start = 29, process = 46, run = 49, done = 22). The overlay kmac.rdl
# fields carry no enum values, so the hjson enums are the source. The field
# positions come from the generated register metadata.
_KMAC_HJSON = (
    Path(__file__).resolve().parents[6]
    / "vendor"
    / "lowRISC"
    / "opentitan"
    / "upstream"
    / "hw"
    / "ip"
    / "kmac"
    / "data"
    / "kmac.hjson"
)


def _enum_end(text: str, open_at: int) -> int:
    """Index of the ``]`` that closes the list opened at ``open_at``. Brackets inside
    quoted or triple-quoted strings (markdown links in a ``desc``) do not count."""
    if open_at < 0:
        return -1
    depth = 0
    i = open_at
    while i < len(text):
        if text.startswith("'''", i):
            i = text.find("'''", i + 3)
            if i < 0:
                return -1
            i += 3
            continue
        c = text[i]
        if c == '"':
            i = text.find('"', i + 1)
            if i < 0:
                return -1
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _hjson_enum(reg: str, field: str, need: tuple[str, ...]) -> dict[str, int]:
    """Name -> value of the ``reg``.``field`` enum in kmac.hjson. Raises if ``need`` is not parsed."""
    text = _KMAC_HJSON.read_text(encoding="utf-8")
    at = text.find(f'{{ name: "{reg}"')
    m = re.compile(rf'name:\s*"?{field}"?\s').search(text, at) if at >= 0 else None
    fld = m.start() if m else -1
    start = text.find("enum:", fld) if fld >= 0 else -1
    end = _enum_end(text, text.find("[", start)) if start >= 0 else -1
    body = text[start:end] if end >= 0 else ""
    codes = {n: int(v, 0) for v, n in re.findall(r'value:\s*"(\w+)"\s*name:\s*"(\w+)"', body)}
    if not set(need) <= set(codes):
        raise KeyError(
            f"{reg}.{field} enum ({'/'.join(need)}) not parsed from {_KMAC_HJSON}: {codes}"
        )
    return codes


def kmac_hjson_int_param(name: str) -> int:
    """The ``default`` of the int parameter ``name`` in kmac.hjson. Raises if it is not parsed."""
    text = _KMAC_HJSON.read_text(encoding="utf-8")
    m = re.search(rf'name:\s*"{name}"\s*type:\s*"int"\s*default:\s*"(\d+)"', text)
    if m is None:
        raise KeyError(f"int parameter {name} not parsed from {_KMAC_HJSON}")
    return int(m.group(1))


def kmac_cmd_codes() -> dict[str, int]:
    """Name -> value of the CMD.cmd enum in kmac.hjson. Raises if it is not found."""
    return _hjson_enum("CMD", "cmd", ("start", "process", "done"))


def kmac_entropy_modes() -> dict[str, int]:
    """Name -> value of the CFG_SHADOWED.entropy_mode enum in kmac.hjson."""
    return _hjson_enum("CFG_SHADOWED", "entropy_mode", ("idle_mode", "edn_mode", "sw_mode"))


_CMD_LSB = KMAC.field_lsb("CMD", "cmd")
KMAC_CMD_CODES = kmac_cmd_codes()
KMAC_CMD_START = KMAC_CMD_CODES["start"] << _CMD_LSB
KMAC_CMD_PROCESS = KMAC_CMD_CODES["process"] << _CMD_LSB
KMAC_CMD_DONE = KMAC_CMD_CODES["done"] << _CMD_LSB

# ERR_CODE: bits 31:24 hold the error code (kmac.rdl ERR_CODE). The code values
# are the "Error Report" table of the OpenTitan KMAC Theory of Operation, which
# hw/sys/sep/doc/kmac.adoc names as the authority for the core:
# vendor/lowRISC/opentitan/upstream/hw/ip/kmac/doc/theory_of_operation.md:721
KMAC_ERR_CODE_SHIFT = 24
KMAC_ERR_KEY_NOT_VALID = 0x01  # sideloaded key not ready in KMAC mode

# STATUS bits from the generated export, as the CFG path already does.
KMAC_STATUS_IDLE = KMAC.field_mask("STATUS", "sha3_idle")
KMAC_STATUS_SQUEEZE = KMAC.field_mask("STATUS", "sha3_squeeze")

# INTR_STATE bits (kmac.adoc: kmac_done[0], fifo_empty[1], kmac_err[2]).
# kmac_done fires on the absorbed event (SHA3 message fully absorbed -> squeeze
# ready) and is a RW1C status bit (write 1 to clear).
KMAC_INTR_KMAC_DONE = KMAC.field_mask("INTR_STATE", "kmac_done")
KMAC_INTR_KMAC_ERR = KMAC.field_mask("INTR_STATE", "kmac_err")

# Keyed KMAC-256 (NIST SP 800-185 section 4.3): PREFIX is
# encode_string("KMAC") || encode_string(S) with S empty, and the message tail
# is right_encode(L) for L = 256 output bits. Both come from the golden's
# SP 800-185 encoders: 01 20 "KMAC" 01 00 and 01 00 02.
KMAC_KEYED_PREFIX = encode_string(b"KMAC") + encode_string(b"")
KMAC_KEYED_OUT_BITS = 256

# CFG_SHADOWED mode[5:4] and kstrength[3:1] codes from the kmac.hjson enums
# (SHA3/SHAKE/cSHAKE and L128..L512), keyed by mode name and strength in bits.
# Keyed KMAC is mode=cSHAKE with kmac_en=1: PREFIX is absorbed only in
# cSHAKE, so SHAKE+kmac_en is not the SP800-185 KMAC construction.
KMAC_MODE = {
    n.lower(): v
    for n, v in _hjson_enum("CFG_SHADOWED", "mode", ("SHA3", "SHAKE", "cSHAKE")).items()
}
KMAC_STRENGTH = {
    int(n[1:]): v
    for n, v in _hjson_enum(
        "CFG_SHADOWED", "kstrength", ("L128", "L224", "L256", "L384", "L512")
    ).items()
}
KMAC_KEYLEN = {
    int(n[3:]): v
    for n, v in _hjson_enum(
        "KEY_LEN", "len", ("Key128", "Key192", "Key256", "Key384", "Key512")
    ).items()
}
KMAC_ENTROPY_EDN = _hjson_enum("CFG_SHADOWED", "entropy_mode", ("edn_mode",))["edn_mode"]
KMAC_KEY_LEN_256 = KMAC_KEYLEN[256]


def build_kmac_cfg(*, mode: int, kstrength: int, kmac_en: bool, sideload: bool = False) -> int:
    """CFG_SHADOWED word with EDN entropy (entropy_mode=EDN + entropy_ready), the
    masking-required config. Keyed KMAC-256 is mode=CShake: SW key 0x0101_0035,
    sideload 0x0101_1035."""
    return (
        (int(bool(kmac_en)) << KMAC.field_lsb("CFG_SHADOWED", "kmac_en"))
        | (kstrength << KMAC.field_lsb("CFG_SHADOWED", "kstrength"))
        | (mode << KMAC.field_lsb("CFG_SHADOWED", "mode"))
        | (int(bool(sideload)) << KMAC.field_lsb("CFG_SHADOWED", "sideload"))
        | (KMAC_ENTROPY_EDN << KMAC.field_lsb("CFG_SHADOWED", "entropy_mode"))
        | KMAC.field_mask("CFG_SHADOWED", "entropy_ready")
    )


@dataclass
class SepKmacCfg:
    """Single source of truth for one KMAC-engine cell: drives BOTH the DUT
    programming (CFG + KEY_LEN + PREFIX + key + message tail) AND the golden
    (env/sep_kmac_golden.kmac_family_words). That golden does not apply to cSHAKE
    with N and S empty: it gives SHAKE, and the engine keeps the cSHAKE construction
    (vendor/lowRISC/opentitan/upstream/hw/ip/kmac/doc/programmers_guide.md:16).
    ``mode`` in {sha3,shake,cshake,kmac}; ``sec`` is the keccak strength (a
    KMAC_STRENGTH key); ``outlen_bytes`` the digest size."""

    mode: str
    sec: int
    msg_words: list[int]
    outlen_bytes: int
    key_words: list[int] | None = None  # KMAC only (len = key_bits/32)
    key_bits: int | None = None  # KMAC only (a KMAC_KEYLEN key)
    n: bytes = b""  # cSHAKE function-name (usually empty)
    s: bytes = b""  # cSHAKE/KMAC customization string
    key_share1: list[int] | None = None  # KEY_SHARE1 words (len = key_words); None = all 0

    @property
    def kmac_en(self) -> bool:
        return self.mode == "kmac"

    def mode_val(self) -> int:
        # KMAC is programmed as mode=cSHAKE + kmac_en=1 (OpenTitan KMAC Programmer's
        # Guide, Initialization: "configure CFG_SHADOWED.mode to cSHAKE"). This is the
        # spec-correct KMAC mode. Do not program mode=SHAKE for keyed KMAC.
        return KMAC_MODE["cshake" if self.mode == "kmac" else self.mode]

    def cfg_word(self, *, sideload: bool = False) -> int:
        return build_kmac_cfg(
            mode=self.mode_val(),
            kstrength=KMAC_STRENGTH[self.sec],
            kmac_en=self.kmac_en,
            sideload=sideload,
        )

    def prefix_bytes(self) -> bytes:
        """PREFIX = encode_string(N)||encode_string(S). KMAC forces N='KMAC';
        cSHAKE uses (N,S); SHA3/SHAKE have no prefix."""
        if self.mode == "kmac":
            return encode_string(b"KMAC") + encode_string(self.s)
        if self.mode == "cshake":
            return encode_string(self.n) + encode_string(self.s)
        return b""

    def golden_kwargs(self) -> dict:
        return dict(
            mode=self.mode,
            sec=self.sec,
            msg_words=self.msg_words,
            outlen_bytes=self.outlen_bytes,
            key_words=self.key_words,
            n=self.n,
            s=self.s,
        )


class SepKmac(SepAxiRegDriver):
    """Direct-AXI OpenTitan KMAC run control. The test owns one instance."""

    _DRIVER_TAG = "KMAC"

    async def read_public_key_shares(self) -> tuple[list[int], list[int], int]:
        """Read the public KEY_SHARE0/1 CSRs, plus a positive control.

        These key registers are declared write-only and the generated register
        block ties their read data to a constant '0. Reading them back as zero is
        therefore NOT evidence that the sideloaded key is unexposed -- they read
        zero whether the key is protected, mirrored elsewhere, or never delivered.
        (Directly demonstrated: a decoy value written to these addresses earlier in
        the run still reads back as zero here.) What the readback can do is catch
        the day they become readable.

        For that to be worth anything the read path must be known alive, so this
        also returns STATUS, a readable register in the same window over the same
        bus. A caller asserting the shares are zero must also assert the control
        read is non-zero; otherwise a dead read path returning zeros for everything
        would look identical to a pass.
        """
        s0 = [await self._rd(KMAC_KEY_SHARE0[i]) for i in range(KMAC_NUM_PUBLIC_KEY)]
        s1 = [await self._rd(KMAC_KEY_SHARE1[i]) for i in range(KMAC_NUM_PUBLIC_KEY)]
        control = await self._rd(KMAC_STATUS)
        return s0, s1, control

    async def keyed_mac(
        self, msg_words: list[int], *, sideload: bool, sw_key: list[int] | None = None
    ) -> list[int]:
        """Run one keyed KMAC-256 over msg_words; return the 8-word digest
        (STATE share0 ^ share1). sideload=1 uses the KM key; sideload=0 uses
        sw_key written to KEY_SHARE0 (KEY_SHARE1=0)."""
        await self._program_keyed(sideload=sideload, sw_key=sw_key)
        await self._wr(KMAC_CMD, KMAC_CMD_START)
        # Message words, then the 3-byte right_encode(256) tail as an exact byte
        # string: a full 32-bit beat would absorb a stray 0x00 into the message.
        msg = b"".join((w & 0xFFFF_FFFF).to_bytes(4, "little") for w in msg_words)
        await self._push_msg_bytes(msg + right_encode(KMAC_KEYED_OUT_BITS))
        await self._wr(KMAC_CMD, KMAC_CMD_PROCESS)
        await self._wait_squeeze()

        # Masking on -> digest = share0 ^ share1 (reading one share alone is a mask).
        digest = []
        for i in range(KMAC_DIGEST_WORDS):
            s0 = await self._rd(KMAC_STATE_S0 + i * 4)
            s1 = await self._rd(KMAC_STATE_S1 + i * 4)
            digest.append((s0 ^ s1) & 0xFFFF_FFFF)

        await self._wr(KMAC_CMD, KMAC_CMD_DONE)
        await self._wait_idle("post-done")
        return digest

    async def _program_keyed(self, *, sideload: bool, sw_key: list[int] | None) -> None:
        """KEY_LEN, PREFIX, the SW key (sideload=0 only) and CFG for keyed KMAC-256."""
        # KEY_LEN must precede CmdStart (CFG_REGWEN locks after Start).
        await self._wr(KMAC_KEY_LEN, KMAC_KEY_LEN_256)
        # PREFIX: encode_string("KMAC") || encode_string(""), remaining words zero.
        await self._write_prefix(KMAC_KEYED_PREFIX)
        # SW key shares only matter when sideload=0.
        if not sideload:
            assert sw_key is not None and len(sw_key) == KMAC_KEY_WORDS, "sw_key needs 8 words"
            for i, word in enumerate(sw_key):
                await self._wr(KMAC_KEY_SHARE0[i], word & 0xFFFF_FFFF)
                await self._wr(KMAC_KEY_SHARE1[i], 0)
        # CFG_SHADOWED double-write. Keyed KMAC is mode=cSHAKE + kmac_en=1.
        cfg = build_kmac_cfg(
            mode=KMAC_MODE["cshake"],
            kstrength=KMAC_STRENGTH[256],
            kmac_en=True,
            sideload=sideload,
        )
        await self._wr(KMAC_CFG_SHADOWED, cfg)
        await self._wr(KMAC_CFG_SHADOWED, cfg)
        await self._wait_idle("pre-start")

    async def program_sideload_keyed(self) -> None:
        """Program a keyed KMAC-256 on the delivered key, up to CMD_START."""
        await self._program_keyed(sideload=True, sw_key=None)

    async def start_poll_err(self, polls: int, *, poll_cycles: int = 20) -> tuple[int, int]:
        """Issue CMD_START and poll for ``kmac_err``.

        Returns ``(INTR_STATE, ERR_CODE)`` at the first poll that shows
        ``kmac_err``, or at the end of the window. After an error the engine
        stays in its error state: the caller must not run another KMAC
        operation.
        """
        await self._wr(KMAC_CMD, KMAC_CMD_START)
        intr = 0
        for _ in range(polls):
            intr = await self._rd(KMAC_INTR_STATE)
            if intr & KMAC_INTR_KMAC_ERR:
                break
            await ClockCycles(cocotb.top.clk_i, poll_cycles)
        return intr, await self._rd(KMAC_ERR_CODE)

    async def _write_prefix(self, prefix: bytes) -> None:
        """Program PREFIX_0..10 from encode_string(N)||encode_string(S) bytes (LE
        words) and zero the unused registers. The engine uses PREFIX as written
        (vendor/lowRISC/opentitan/upstream/hw/ip/kmac/doc/programmers_guide.md:18);
        the zeros equal the zero padding of bytepad (NIST SP 800-185)."""
        words = [
            int.from_bytes(prefix[i : i + 4].ljust(4, b"\x00"), "little")
            for i in range(0, len(prefix), 4)
        ]
        for i in range(KMAC_NUM_PREFIX):
            await self._wr(KMAC_PREFIX[i], words[i] if i < len(words) else 0)

    async def _push_msg_bytes(self, data: bytes) -> None:
        """Absorb an exact byte string into MSG_FIFO: full 32-bit words, then a
        byte-accurate partial final beat (wstrb) so the message length is exact
        (needed for the KMAC right_encode(L) 3-byte tail, else a stray zero byte
        would corrupt the digest vs the golden)."""
        off = 0
        while off + 4 <= len(data):
            await self._wr(KMAC_MSG_FIFO, int.from_bytes(data[off : off + 4], "little"))
            off += 4
        rem = len(data) - off
        if rem:
            val = int.from_bytes(data[off : off + rem], "little")
            seq = SepAxiAccessSeq(
                f"{self._DRIVER_TAG.lower()}_wr_partial",
                op=SepAxiOp.WRITE,
                addr=KMAC_MSG_FIFO,
                wdata=val,
                length=rem,
                size=self._AXI_SIZE,
            )
            await self.test.start_seq(seq)
            if seq.resp_code != RESP_OKAY:
                raise AssertionError(self._resp_text("partial write", KMAC_MSG_FIFO, seq, val))

    async def run_family(
        self,
        cfg: "SepKmacCfg",
        *,
        tag: str = "",
        hold: bool = False,
        check_done_low: bool = False,
    ) -> list[int]:
        """Run one KMAC-family op (sha3/shake/cshake/kmac SW-key) per ``cfg``;
        return the digest words (STATE share0 ^ share1, masking on). Proves the
        INTR_STATE.kmac_done RW1C contract (set on two reads -> W1C -> reads 0)
        before CmdDone. With ``check_done_low`` it also reads INTR_STATE after the
        message and before CMD.process, and requires kmac_done = 0 there; the bit must
        be clear, or KMAC just reset, when the op starts."""
        if cfg.kmac_en:
            await self._wr(KMAC_KEY_LEN, KMAC_KEYLEN[cfg.key_bits])
        await self._write_prefix(cfg.prefix_bytes())
        if cfg.kmac_en:
            assert cfg.key_words is not None, "kmac needs sw key_words"
            share1 = cfg.key_share1 or [0] * len(cfg.key_words)
            for i, (word, mask) in enumerate(zip(cfg.key_words, share1, strict=True)):
                await self._wr(KMAC_KEY_SHARE0[i], (word ^ mask) & 0xFFFF_FFFF)
                await self._wr(KMAC_KEY_SHARE1[i], mask & 0xFFFF_FFFF)
        cfg_word = cfg.cfg_word()
        await self._wr(KMAC_CFG_SHADOWED, cfg_word)
        await self._wr(KMAC_CFG_SHADOWED, cfg_word)
        await self._wait_idle("pre-start")

        await self._wr(KMAC_CMD, KMAC_CMD_START)
        msg = b"".join((w & 0xFFFF_FFFF).to_bytes(4, "little") for w in cfg.msg_words)
        if cfg.kmac_en:
            msg += right_encode(cfg.outlen_bytes * 8)  # spec-correct KMAC tail
        await self._push_msg_bytes(msg)
        before = None
        if check_done_low:
            before = await self._rd(KMAC_INTR_STATE)
            assert (before & KMAC_INTR_KMAC_DONE) == 0, (
                f"CHK-DONE-RW1C FAIL [{tag}]: INTR_STATE.kmac_done set before CMD.process "
                f"(0x{before:08x})"
            )
        await self._wr(KMAC_CMD, KMAC_CMD_PROCESS)
        await self._wait_squeeze()

        nwords = (cfg.outlen_bytes + 3) // 4
        digest = []
        for i in range(nwords):
            s0 = await self._rd(KMAC_STATE_S0 + i * 4)
            s1 = await self._rd(KMAC_STATE_S1 + i * 4)
            digest.append((s0 ^ s1) & 0xFFFF_FFFF)
        await self._check_done_rw1c(tag, before)
        if hold:
            # Leave STATE in squeeze so a later re-read is the held result.
            return digest
        await self._wr(KMAC_CMD, KMAC_CMD_DONE)
        await self._wait_idle("post-done")
        return digest

    async def read_digest(self, nwords: int = KMAC_DIGEST_WORDS) -> list[int]:
        """Re-read STATE share0^share1. Valid while the engine is still in squeeze
        (after run_family(..., hold=True)); a domain reset perturbs it."""
        digest = []
        for i in range(nwords):
            s0 = await self._rd(KMAC_STATE_S0 + i * 4)
            s1 = await self._rd(KMAC_STATE_S1 + i * 4)
            digest.append((s0 ^ s1) & 0xFFFF_FFFF)
        return digest

    async def read_status(self) -> int:
        """Read STATUS (sha3_idle[0], sha3_squeeze[2], fifo_empty, ...)."""
        return await self._rd(KMAC_STATUS)

    async def _check_done_rw1c(self, tag: str, before: int | None) -> None:
        """CHK-DONE-RW1C: after the message is absorbed (squeeze ready) the
        INTR_STATE.kmac_done status bit must be set and read 1 again; write 1 to
        clear it and prove it reads back 0. kmac_done is a sticky RW1C status bit,
        independent of INTR_ENABLE (INTR_STATE row, kmac_done[0] RW1C:
        vendor/lowRISC/opentitan/overlay/regs/kmac/regs/gen/adoc/kmac.adoc:57;
        integration/rdl/sep/kmac.rdl:13-18, onwrite = woclr), so it latches even
        though the no_cpu path leaves the PIC unreached. ``before`` is the
        INTR_STATE word that run_family graded before CMD.process, or None when it
        took none; the PASS line names the 0 only with a word."""
        pre = await self._rd(KMAC_INTR_STATE)
        assert pre & KMAC_INTR_KMAC_DONE, (
            f"CHK-DONE-RW1C FAIL [{tag}]: INTR_STATE.kmac_done not set after absorb (0x{pre:08x})"
        )
        # A read has no side effect on the bit (kmac.rdl: onwrite = woclr, no onread).
        # Without this read a clear on read passes as the W1C.
        held = await self._rd(KMAC_INTR_STATE)
        assert held & KMAC_INTR_KMAC_DONE, (
            f"CHK-DONE-RW1C FAIL [{tag}]: INTR_STATE.kmac_done not held until the W1C "
            f"(0x{pre:08x} -> 0x{held:08x})"
        )
        await self._wr(KMAC_INTR_STATE, KMAC_INTR_KMAC_DONE)
        post = await self._rd(KMAC_INTR_STATE)
        assert (post & KMAC_INTR_KMAC_DONE) == 0, (
            f"CHK-DONE-RW1C FAIL [{tag}]: INTR_STATE.kmac_done not cleared by W1C (0x{post:08x})"
        )
        self.log.info(
            "CHK-DONE-RW1C PASS [%s]: INTR_STATE.kmac_done %sset (0x%08x) -> held (0x%08x) "
            "-> W1C -> reads 0 (0x%08x)",
            tag,
            "" if before is None else f"0 before CMD.process (0x{before:08x}) -> ",
            pre,
            held,
            post,
        )

    async def wait_idle(self, tag: str, *, timeout: int = 4_000, poll_cycles: int = 20) -> None:
        """Poll STATUS until sha3_idle. Public form of the internal wait, for a
        caller that must know the core is accepting after a reset release."""
        await self._wait_idle(tag, timeout=timeout, poll_cycles=poll_cycles)

    async def _wait_idle(self, tag: str, *, timeout: int = 4_000, poll_cycles: int = 20) -> None:
        await self._poll(KMAC_STATUS_IDLE, f"idle/{tag}", timeout=timeout, poll_cycles=poll_cycles)

    async def _wait_squeeze(self, *, timeout: int = 4_000, poll_cycles: int = 20) -> None:
        await self._poll(KMAC_STATUS_SQUEEZE, "squeeze", timeout=timeout, poll_cycles=poll_cycles)

    async def _poll(self, mask: int, tag: str, *, timeout: int, poll_cycles: int) -> None:
        for i in range(timeout):
            if await self._rd(KMAC_STATUS) & mask:
                return
            if i and i % 500 == 0:
                self.log.info("KMAC wait %s: poll %d", tag, i)
            await ClockCycles(cocotb.top.clk_i, poll_cycles)
        raise AssertionError(f"KMAC {tag} timeout")

    async def check_status_clean(self, tag: str = "EOT") -> None:
        """Assert KMAC raised no error: ERR_CODE == 0 and INTR_STATE.kmac_err == 0."""
        err = await self._rd(KMAC_ERR_CODE)
        assert err == 0, f"CHK-ERR FAIL [{tag}]: ERR_CODE=0x{err:08x}"
        intr = await self._rd(KMAC_INTR_STATE)
        assert (intr & KMAC_INTR_KMAC_ERR) == 0, (
            f"CHK-ERR FAIL [{tag}]: INTR_STATE.kmac_err set (0x{intr:08x})"
        )
        self.log.info(
            "CHK-ERR PASS [%s]: ERR_CODE=0, INTR_STATE.kmac_err=0",
            tag,
        )


def _selftest() -> None:
    # NIST SP 800-185 section 2.3: encode_string("KMAC") = 01 20 'K' 'M' 'A' 'C',
    # encode_string("") = 01 00, right_encode(256) = 01 00 02.
    assert KMAC_KEYED_PREFIX == bytes.fromhex("01204b4d41430100"), KMAC_KEYED_PREFIX.hex()
    assert right_encode(KMAC_KEYED_OUT_BITS) == bytes.fromhex("010002")
    assert KMAC_KEYED_OUT_BITS == KMAC_DIGEST_WORDS * 32


_selftest()
