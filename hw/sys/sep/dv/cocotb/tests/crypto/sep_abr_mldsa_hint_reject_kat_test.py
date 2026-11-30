# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ABR ML-DSA-87 VERIFY rejects every NIST sigVer case with a malformed hint encoding.

FIPS 204 HintBitUnpack (Algorithm 21) rejects a hint whose per-polynomial end
indices decrease or exceed omega, whose indices within one polynomial do not
strictly increase, or whose unused slots are not zero. An encoding the engine
accepted anyway would give one signature a second valid encoding. This leaf
runs every ML-DSA-87 sigVer case the NIST ACVP-Server marks "modified
signature - hint" through the engine, on both interfaces the SEP drives: pure
ML-DSA with a context (tgId 5), whose message is streamed through
``MLDSA_MSG[0]`` with ``MLDSA_MSG_STROBE``, and external mu (tgId 11).

The generator checks each hint case independently of the ACVP verdict: every z
coefficient is in range and the hint encoding is malformed. The graded reject
is the register contract: a signature verifies if and only if
``MLDSA_VERIFY_RES`` equals c~ (abr_reg.rdl, MLDSA_VERIFY_RES), so a reject
case passes when ``MLDSA_VERIFY_RES`` differs from c~. The leaf logs when the
engine rejects relative to the message stream (``INFO-HINT-REJECT-TIMING``):
not graded; no open specification question. It logs what ``MLDSA_VERIFY_RES``
holds after a reject (``INFO-HINT-REJECT-RES``): graded by ``CHK-HINT-REJECT``;
no open specification question.
On the streamed cases the leaf also grades that ``MLDSA_VERIFY_RES`` reads ~c~
once VERIFY is accepted: the accelerator preloads it then
(``hw/sys/sep/bootrom/prod/doc/abr-mldsa-driver.adoc``).

Case 0 is a pure-with-context signature that must verify, run first: the
streamed message and the context are new to this aperture's DV, and a stream or
context fault fails there on a known answer rather than reading as a reject.
Its 1790-byte message ends on a 2-byte tail. Four more pure signatures that
must verify follow it, so the stream is shown on every message ending and on a
message longer than every reject message: NIST tgId 5 tcId 73 (a 1-byte
message, tail 1) and tcId 65 (8018 bytes), and two empty-context signatures
under the committed test key (``fw/tests/abr_mldsa87_verify_test/mldsa87_vectors.h``),
over a 5903-byte message (tail 3) and its first 5900 bytes (tail 0, which ends
with strobe 0 and a dummy word). After the last case the leaf requires that the
byte tails of the pure reject messages are among those of the verified pure
controls, and that no reject message is longer than the longest verified
control message (``CTRL-HINT-STREAM-COVER``).
The ACVP tgId 11 external-mu sigVer case that must verify (``NIST_SV_ACCEPT``)
runs before the first external-mu reject case, so a fault on the
``MLDSA_EXTERNAL_MU`` path (``sw = w``, no readback) fails there on a known
answer too.

Once VALID rises, the leaf reads back all 1157 words of ``MLDSA_SIGNATURE``
(``sw = rw``, abr_reg.rdl): c~, z and the hint. It requires the written values
(``CTRL-HINT-SIG-LOADED``), so a reject is graded only on the case's own
signature, malformed hint included, held by the engine. The readback follows VALID, where the driver reads c~ back
from the signature (``hw/sys/sep/bootrom/prod/doc/abr-mldsa-driver.adoc:80-83``);
no text states what the signature reads before an operation completes. It
also reads back ``MLDSA_PUBKEY`` (``sw = rw``) and requires the written key
(``CTRL-HINT-PK-LOADED``), as the driver does after VALID
(``abr-mldsa-driver.adoc:82-83``), so a reject is not caused by a lost key
write.

VALID is sticky and READY does not re-assert until a zeroize, so each command
is preceded by one, and one STATUS read after it shows VALID clear and READY set
(``CTRL-HINT-VALID-CLEAR``). After the last case the leaf requires that every control
verified and every reject case of the table was rejected (``CTRL-HINT-CASES``).

``MLDSA_EXTERNAL_MU``, ``MLDSA_CTX_CONFIG`` and ``MLDSA_CTX`` are ``sw = w``, so
after VALID the leaf reads the register storage the engine reads through
read-only probes (``abr_mldsa_mu_probe_o``, ``abr_mldsa_ctx_size_probe_o``,
``abr_mldsa_ctx_probe_o``; SEP_TB_ARCH observation probes) and requires the
case's own values (``CTRL-HINT-INPUTS-LOADED``): the mu on an external-mu case,
the context length and context words on a pure case. VERIFY with external mu
does not compute mu, so the stored mu is the one the engine used. The streamed
``MLDSA_MSG`` words have no stored copy; the message path is shown by the pure
controls, which stream the same way, end on every byte tail, reach past the
longest reject message, and must verify.
no_cpu / +skip_fuse_sense; the vectors are fixed.
"""

from __future__ import annotations

from types import SimpleNamespace

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_abr_nist import (
    NIST_HINT_CASES,
    NIST_STREAM_CASES,
    NIST_SV_ACCEPT,
    TEST_KEY_STREAM_CASES,
)
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_abr_reject_class
from env.sep_spec_tables import abr_field_mask, abr_off
from sep_base_test import sep_base_test
from seq_lib.sep_abr_keygen_seq import (
    ABR_BASE,
    ABR_CTRL,
    ABR_EXTERNAL_MU,
    ABR_MSG,
    ABR_PUBKEY,
    ABR_SIGNATURE,
    ABR_STATUS,
    ABR_VERIFY_RES,
    CMD_VERIFY,
    CTRL_EXTERNAL_MU,
    CTRL_ZEROIZE,
    ST_ERROR,
    ST_READY,
    ST_VALID,
    VERIFY_RES_WORDS,
    SepAbr,
)

ABR_MSG_STROBE = ABR_BASE + abr_off("MLDSA_MSG_STROBE")
ABR_CTX_CONFIG = ABR_BASE + abr_off("MLDSA_CTX_CONFIG")
ABR_CTX = ABR_BASE + abr_off("MLDSA_CTX")
CTRL_STREAM_MSG = abr_field_mask("MLDSA_CTRL", "STREAM_MSG")
ST_MSG_STREAM_READY = abr_field_mask("MLDSA_STATUS", "MSG_STREAM_READY")
STROBE_FULL = abr_field_mask("MLDSA_MSG_STROBE", "STROBE")

# Backstops so a hang fails the wait rather than the simulation timeout. A
# VERIFY takes a few hundred thousand cycles; a zeroize under two thousand.
_POLL_ITERS = 40000
_ZEROIZE_POLLS = 100
_POLL_GAP = 200

TEST = "sep_abr_mldsa_hint_reject_kat_test"
# FCOV stimulus label of sep_abr_completion_cg cp_verify_outcome for an ACVP
# "modified signature - hint" row (env/sep_fcov_gate.py, set_abr_reject_class).
_REJECT_CLASS_HINT = 3
# FIPS 204 sigEncode for ML-DSA-87: c~ (64 bytes) || z (7 * 640 bytes) || h
# (omega + k = 83 bytes), so the hint starts at byte 4544, word 1136.
_HINT_WORD0 = (64 + 7 * 640) // 4

_EXT_MU_ACCEPT = SimpleNamespace(
    tcid=NIST_SV_ACCEPT.tcid,
    label=f"tcId {NIST_SV_ACCEPT.tcid}",
    verdict=NIST_SV_ACCEPT.verdict,
    external_mu=True,
    interface="external mu",
    pk=NIST_SV_ACCEPT.pk,
    sig=NIST_SV_ACCEPT.sig,
    mu=NIST_SV_ACCEPT.mu,
    msg=[],
    msg_bytes=0,
    ctx=[],
    ctx_bytes=0,
)
_FIRST_EXT = next(i for i, c in enumerate(NIST_HINT_CASES) if c.external_mu)
_CASES = [
    NIST_HINT_CASES[0],
    *NIST_STREAM_CASES,
    *TEST_KEY_STREAM_CASES,
    *NIST_HINT_CASES[1:_FIRST_EXT],
    _EXT_MU_ACCEPT,
    *NIST_HINT_CASES[_FIRST_EXT:],
]
# (controls, pure rejects, external-mu rejects) in _CASES.
_TABLE = (
    sum(bool(c.verdict) for c in _CASES),
    sum(not c.verdict and not c.external_mu for c in _CASES),
    sum(not c.verdict and c.external_mu for c in _CASES),
)


def _probe_words(sig, n: int) -> list[int]:
    """Words 0..n-1 of a probe that holds word i at bits [32*i +: 32]."""
    v = sep_base_test.rd_known(sig)
    return [(v >> (32 * i)) & 0xFFFF_FFFF for i in range(n)]


@pyuvm.test()
class sep_abr_mldsa_hint_reject_kat_test(sep_base_test):
    """ML-DSA-87 VERIFY on the NIST malformed-hint cases, after one that must verify."""

    required_evidence = (
        "CHK-HINT-VALID",
        "CHK-HINT-PRELOAD",
        "CHK-HINT-CONTROL",
        "CHK-HINT-REJECT",
    )

    async def _wait_status(
        self, abr: SepAbr, mask: int, expect: int, *, what: str, polls: int = _POLL_ITERS
    ) -> int:
        for _ in range(polls):
            st = await abr.rd32(ABR_STATUS)
            if (st & mask) == expect:
                return st
            if st & ST_ERROR:
                raise AssertionError(f"{what}: STATUS.ERROR set (0x{st:08x})")
            await ClockCycles(cocotb.top.clk_i, _POLL_GAP)
        raise AssertionError(f"{what}: STATUS mask 0x{mask:x} never 0x{expect:x} in {polls} polls")

    async def _zeroize(self, abr: SepAbr, *, what: str) -> None:
        await abr.wr32(ABR_CTRL, CTRL_ZEROIZE)
        st = await self._wait_status(
            abr,
            ST_VALID | ST_READY,
            ST_READY,
            what=f"CTRL-MISSING HINT-VALID-CLEAR: {what}: post-zeroize VALID clear and READY set",
            polls=_ZEROIZE_POLLS,
        )
        self.logger.info(
            "CTRL-HINT-VALID-CLEAR seen: %s: STATUS=0x%08x after ZEROIZE, VALID clear and READY set",
            what,
            st,
        )

    def _inputs_loaded(self, case: SimpleNamespace, *, what: str) -> None:
        """Require that the sw = w VERIFY inputs the engine holds are the case's."""
        top = cocotb.top
        if case.external_mu:
            checks = [("mu", _probe_words(top.abr_mldsa_mu_probe_o, len(case.mu)), list(case.mu))]
        else:
            checks = [
                (
                    "context length",
                    [self.rd_known(top.abr_mldsa_ctx_size_probe_o)],
                    [case.ctx_bytes],
                ),
                ("context", _probe_words(top.abr_mldsa_ctx_probe_o, len(case.ctx)), list(case.ctx)),
            ]
        for name, got, exp in checks:
            assert got == exp, (
                f"CTRL-MISSING HINT-INPUTS-LOADED: {what}: engine {name} "
                f"{[hex(w) for w in got]} differs from the written {[hex(w) for w in exp]}"
            )
        self.logger.info(
            "CTRL-HINT-INPUTS-LOADED: %s: engine %s match the written values (%s)",
            what,
            " and ".join(name for name, _, _ in checks),
            ", ".join(f"{name} {len(exp)} word(s)" for name, _, exp in checks),
        )

    async def _stream(self, abr: SepAbr, words: list[int], nbytes: int, *, what: str) -> bool:
        """Stream a message once the engine asks for it, and return True. The strobe
        goes before each word, and the first strobe other than 0xF ends the stream,
        so a whole-word message ends with strobe 0 and a dummy word.

        VALID before MSG_STREAM_READY means the engine rejected the signature
        before asking for the message (hw/sys/sep/bootrom/prod/doc/abr-mldsa-driver.adoc:73-74);
        then nothing is streamed and the return is False."""
        for _ in range(_POLL_ITERS):
            st = await abr.rd32(ABR_STATUS)
            if st & ST_ERROR:
                raise AssertionError(f"{what}: STATUS.ERROR before MSG_STREAM_READY (0x{st:08x})")
            if st & ST_MSG_STREAM_READY:
                break
            if st & ST_VALID:
                return False
            await ClockCycles(cocotb.top.clk_i, _POLL_GAP)
        else:
            raise AssertionError(
                f"{what}: neither MSG_STREAM_READY nor VALID set in {_POLL_ITERS} polls"
            )
        whole = nbytes // 4
        for w in words[:whole]:
            await abr.wr32(ABR_MSG_STROBE, STROBE_FULL)
            await abr.wr32(ABR_MSG, w)
        tail = nbytes % 4
        await abr.wr32(ABR_MSG_STROBE, (1 << tail) - 1)
        await abr.wr32(ABR_MSG, words[whole] if tail else 0)
        return True

    async def run_scenario(self) -> None:
        await self.bring_up_no_cpu()
        abr = SepAbr(self)
        n_control = n_pure = n_ext = 0
        control_tails: set[int] = set()
        reject_tails: set[int] = set()
        control_longest = reject_longest = 0

        open_graded_window(TEST, self.logger)
        for case in _CASES:
            what = f"{case.label} ({case.interface})"
            c_tilde = list(case.sig[:VERIFY_RES_WORDS])
            inverse = [~w & 0xFFFF_FFFF for w in c_tilde]
            # The sampler compares every word of one VERIFY_RES read pass with c~
            # and keeps a difference until the next VERIFY, so a pass that follows
            # the preload read would count the preload. Only the external-mu
            # reject cases, which read VERIFY_RES once, carry the stimulus label.
            label = not case.verdict and case.external_mu

            await self._zeroize(abr, what=f"before {what}")
            await abr.write_words(ABR_PUBKEY, case.pk)
            await abr.write_words(ABR_SIGNATURE, case.sig)
            if label:
                set_abr_reject_class(_REJECT_CLASS_HINT, self.logger)
            streamed = None
            if case.external_mu:
                await abr.write_words(ABR_EXTERNAL_MU, case.mu)
                await abr.wr32(ABR_CTRL, CMD_VERIFY | CTRL_EXTERNAL_MU)
            else:
                await abr.wr32(ABR_CTX_CONFIG, case.ctx_bytes)
                await abr.write_words(ABR_CTX, case.ctx)
                await abr.wr32(ABR_CTRL, CMD_VERIFY | CTRL_STREAM_MSG)
                # The accelerator preloads MLDSA_VERIFY_RES with ~c~ when it
                # accepts VERIFY (bootrom/prod/doc/abr-mldsa-driver.adoc:70-72).
                pre = await abr.read_words(ABR_VERIFY_RES, VERIFY_RES_WORDS)
                assert pre == inverse, (
                    f"CHK-HINT-PRELOAD FAIL: {what}: MLDSA_VERIFY_RES after VERIFY accept is "
                    f"{'c~' if pre == c_tilde else ('0' if not any(pre) else 'other')}, "
                    "want ~c~"
                )
                self.logger.info(
                    "CHK-HINT-PRELOAD PASS: %s: MLDSA_VERIFY_RES after VERIFY accept is ~c~",
                    what,
                )
                streamed = await self._stream(abr, case.msg, case.msg_bytes, what=what)

            # VALID rises only when the accelerator ran the command, so a VERIFY that
            # did not land fails here rather than passing as a reject.
            st = await self._wait_status(abr, ST_VALID, ST_VALID, what=f"{what} VALID")
            assert not st & ST_ERROR, f"{what}: VALID with ERROR (0x{st:08x})"
            self.logger.info("CHK-HINT-VALID PASS: %s: VALID rose after VERIFY", what)
            res = await abr.read_words(ABR_VERIFY_RES, VERIFY_RES_WORDS)
            if label:
                set_abr_reject_class(0, self.logger)
            sig_rb = await abr.read_words(ABR_SIGNATURE, len(case.sig))
            diff = [i for i, (a, b) in enumerate(zip(sig_rb, case.sig)) if a != b]
            assert not diff, (
                f"CTRL-MISSING HINT-SIG-LOADED: {what}: MLDSA_SIGNATURE read back "
                f"{len(diff)} word(s) different from the written values, first at word {diff[0]} "
                f"(c~ 0..{VERIFY_RES_WORDS - 1}, z {VERIFY_RES_WORDS}..{_HINT_WORD0 - 1}, "
                f"hint {_HINT_WORD0}..{len(case.sig) - 1})"
            )
            self.logger.info(
                "CTRL-HINT-SIG-LOADED: %s: MLDSA_SIGNATURE words 0..%d (c~, z and hint) "
                "read back as written",
                what,
                len(case.sig) - 1,
            )
            self._inputs_loaded(case, what=what)
            pk_rb = await abr.read_words(ABR_PUBKEY, len(case.pk))
            assert pk_rb == case.pk, (
                f"CTRL-MISSING HINT-PK-LOADED: {what}: MLDSA_PUBKEY read back "
                f"{sum(a != b for a, b in zip(pk_rb, case.pk))} word(s) different from the written values"
            )
            self.logger.info(
                "CTRL-HINT-PK-LOADED: %s: MLDSA_PUBKEY words 0..%d read back as written",
                what,
                len(case.pk) - 1,
            )

            if case.verdict:
                assert res == c_tilde, (
                    f"CHK-HINT-CONTROL FAIL: {what} must verify, but MLDSA_VERIFY_RES is "
                    f"{'the inverted c~' if res == inverse else 'neither c~ nor its inverse'}"
                    f"{'' if streamed is not False else '; VALID rose before MSG_STREAM_READY'}"
                )
                if case.external_mu:
                    self.logger.info(
                        "CHK-HINT-CONTROL PASS: %s verifies: MLDSA_VERIFY_RES equals c~", what
                    )
                else:
                    self.logger.info(
                        "CHK-HINT-CONTROL PASS: %s verifies: %d-byte message streamed, "
                        "%d-byte context, MLDSA_VERIFY_RES equals c~",
                        what,
                        case.msg_bytes,
                        case.ctx_bytes,
                    )
                n_control += 1
                if not case.external_mu:
                    control_tails.add(case.msg_bytes % 4)
                    control_longest = max(control_longest, case.msg_bytes)
            else:
                assert res != c_tilde, (
                    f"CHK-HINT-REJECT FAIL: {what}: MLDSA_VERIFY_RES equals c~, so the "
                    "engine accepted a signature whose hint encoding FIPS 204 rejects"
                )
                if res == inverse:
                    res_class = "preload"
                elif not any(res):
                    res_class = "zero"
                else:
                    res_class = "other"
                if streamed is not None:
                    self.logger.info(
                        "INFO-HINT-REJECT-TIMING: %s timing=%s msg_bytes=%d",
                        what,
                        "late" if streamed else "early",
                        case.msg_bytes,
                    )
                self.logger.info(
                    "INFO-HINT-REJECT-RES: %s res=%s verify_res=%s chk=CHK-HINT-REJECT",
                    what,
                    res_class,
                    "".join(f"{w:08x}" for w in res),
                )
                self.logger.info(
                    "CHK-HINT-REJECT PASS: %s rejected: MLDSA_VERIFY_RES differs from c~",
                    what,
                )
                if case.external_mu:
                    n_ext += 1
                else:
                    n_pure += 1
                    reject_tails.add(case.msg_bytes % 4)
                    reject_longest = max(reject_longest, case.msg_bytes)

        await self._zeroize(abr, what="after the last case")
        close_graded_window(self.logger)
        ran = (n_control, n_pure, n_ext)
        assert ran == _TABLE, (
            f"CTRL-MISSING HINT-CASES: ran controls/pure/external-mu {ran}, "
            f"the table holds {_TABLE}"
        )
        self.logger.info(
            "CTRL-HINT-CASES: ran every case of the table: %d controls verified, "
            "%d pure and %d external-mu malformed-hint cases rejected",
            *ran,
        )
        assert reject_tails <= control_tails and reject_longest <= control_longest, (
            f"CTRL-MISSING HINT-STREAM-COVER: the pure reject messages end on byte tails "
            f"{sorted(reject_tails)} and reach {reject_longest} bytes; the verified pure "
            f"controls end only on {sorted(control_tails)} and reach {control_longest} bytes"
        )
        self.logger.info(
            "CTRL-HINT-STREAM-COVER: verified pure controls end their messages on byte tails "
            "%s and reach %d bytes, which hold the tails %s and the %d bytes of the pure "
            "reject messages",
            sorted(control_tails),
            control_longest,
            sorted(reject_tails),
            reject_longest,
        )
