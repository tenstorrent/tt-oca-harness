# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""HMAC and AES select the delivered key by their stated rules.

Contract (``hw/sys/sep/doc/hmac.adoc`` and ``hw/sys/sep/doc/aes.adoc``, OCAH
Modifications; ``hw/sys/sep/doc/crypto.adoc``, Key Manager Key Delivery;
``vendor/lowRISC/opentitan/upstream/hw/ip/hmac/data/hmac.hjson``, key_length):
  * HMAC uses the delivered key whenever KEY_CTRL.KEY_VALID is set. The
    256-bit delivered key sits at the most-significant end of the 1024-bit key
    field, and only CFG.key_length = 256 matches it.
  * A supported key_length that disagrees gives a repeatable digest and no
    error; key_length 128 takes the top 128 bits of the delivered key. The
    digest is "wrong but repeatable" (hmac.adoc:54-56); whether it differs from
    the digest of the matching key_length is logged only (INFO-KEYSEL-MISMATCH).
  * key_length = Key_None with hmac_en = 1 raises a configuration error at
    start and leaves DIGEST unchanged. The leg writes an all-zero key_length
    field, which maps to Key_None (hmac.hjson:329, "Unsupported/invalid values
    and all-zero values are mapped to Key_None").
  * AES ignores the delivered key while CTRL_SHADOWED.sideload = 0 and reports
    no error; it uses the delivered key while sideload = 1.
  * Two engines that hold two different delivered keys each use their own key.
  * After CMD_ENGINE_SHRED of AES, a new sideload message in automatic mode does
    not start: the delivered key is not marked valid.

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense with a PROD image,
``+esrc_noise_force`` and the Key Manager firmware image of the open Key
Manager sideload tests. The Key Manager, TRNG, AES and ABR run; HMAC is
released before the key transfers; OTBN and KMAC stay in reset. ABR stays out
of reset because the Key Manager boot clears the ABR key interface
(``hw/ip/key_manager/approm/prod/drivers/rom_boot.c``); with ABR held in
reset that access ends the boot with an AXI slave-error fault.

Randomization (``SepSeededRng`` from the run seed, drawn before the first
stimulus): the table rows of the delivered HMAC key K_h, the delivered AES key
K_a, the HMAC software decoy key K_d and the AES software key K_s (K_h differs
from K_a, K_d from K_h, and K_s differs from K_a in every 32-bit word), the
message length (1 to 128 bytes) and bytes, the AES key size and mode of the
software-key leg, the order of the 11 mismatched HMAC cells, the digest size of
the Key_None leg, the AES ALERT_TEST bit of the alert control and the AES key
size (128 or 192) of the sideload key-size leg. The 14 keyed
HMAC cells, the Key_None leg, the AES legs and the two-engine leg run on every
seed.

Checkers:
  CHK-KEYSEL-HMAC-MATCH     key_length 256 on SHA2_384 and SHA2_512 gives the
                            HMAC golden of K_h. Control: the SHA2_256 cell.
  CHK-KEYSEL-HMAC-MISMATCH  each of the 11 mismatched cells gives two equal
                            digests and no hmac_err; key_length 128 gives the
                            golden of the top 128 bits of K_h. Control: the
                            Key_None leg shows hmac_err = 1.
  CHK-KEYSEL-HMAC-NONE      with a valid delivered key, hmac_err reads 0 after
                            the Key_None CFG write; hash_start then sets
                            hmac_err and leaves DIGEST at d_prev.
  CHK-KEYSEL-AES-SW         sideload = 0 encrypts with K_s, no pulse on vector
                            bit 32 (Crypto alert, source 33) and both AES alert
                            status bits 0. Controls: an AES ALERT_TEST write
                            pulses bit 32; sideload = 1 encrypts with K_a.
  CHK-KEYSEL-AES-KEYLEN     sideload = 1 with a drawn AES-128 or AES-192 key size
                            encrypts with the low 4 or 6 words of K_a
                            (``crypto.adoc``:186-190; upstream aes
                            ``programmers_guide.md``:31-32).
  CHK-KEYSEL-TWO            after back-to-back transfers, HMAC uses K_h and AES
                            (sideload = 1, AES_256) uses K_a.
  CHK-KEYSEL-AES-NOKEY      after CMD_ENGINE_SHRED of AES (return code 0), a
                            CTRL_SHADOWED pair with sideload = 1 (automatic
                            mode) and one DATA_IN block, every STATUS read of a
                            window of NOKEY_WINDOW_FACTOR x t_side clocks shows
                            OUTPUT_VALID = 0 (``hw/ip/key_manager/doc/firmware.adoc``
                            :1798, Shred: "Clear `key_valid`, then overwrite both
                            shares"; ``hw/ip/key_manager/doc/architecture.adoc``:292,
                            the shares and KEY_CTRL.KEY_VALID drive the engine's
                            sideload port; ``crypto.adoc``:191-192, "while it is 0
                            the destination has no valid key or seed";
                            ``vendor/lowRISC/opentitan/upstream/hw/ip/aes/doc/
                            theory_of_operation.md``:276, "In normal/automatic mode,
                            the AES unit only starts encryption/decryption if the
                            sideload key is marked as valid."). Controls: the
                            sideload = 1 block with a valid key gives the golden of
                            K_a in t_side clocks; STATUS before the block reads
                            OUTPUT_VALID = 0, IDLE = 1 and INPUT_READY = 1, and
                            every STATUS read after the DATA_IN writes reads
                            INPUT_READY = 0 (``aes.hjson`` STATUS.INPUT_READY);
                            CTRL_SHADOWED reads back KEY_LEN = AES_256 and
                            SIDELOAD = 1 after the pair, where the key-size leg
                            left 128 or 192 (CTRL-KEYSEL-AES-NOKEY-CTRL).
The digest of a mismatched length above 128 bits has no stated value:
``hmac.adoc`` (OCAH Modifications) calls it "wrong but repeatable" but does not
state the padding below the delivered key. Its compare with the matching-length
digest and the decoy golden is logged as ``INFO-KEYSEL-MISMATCH``.
No text states which key an HMAC run uses when CMD_ENGINE_SHRED of HMAC lands
between hash_start and hash_process; that run is logged as
``OBS-KEYSEL-SHRED-MIDOP``.

DIGEST byte order: ``vendor/lowRISC/opentitan/upstream/hw/ip/hmac/data/hmac.hjson``:465-469 (DIGEST)
gives digest[511:0] = {DIGEST0, DIGEST1, ...} for the SHA-2 hash value, which FIPS 180-4
defines as H0 || H1 || ..., so at ``digest_swap`` = 0 DIGEST word n is the big-endian read
of digest bytes 4n..4n+3 ("be"). ``digest_swap`` = 1 "reverses the byte-order in the final
HMAC or SHA hash" (``vendor/lowRISC/opentitan/upstream/hw/ip/hmac/doc/programmers_guide.md``:13),
so each word is the little-endian read ("le").
Every HMAC golden compare is at ``digest_swap`` = 0 and expects the big-endian read
(``env/sep_hmac_golden.py`` ``SepDigestOrder``).
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_aes_golden import aes_encrypt_words
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import SepBitWatch
from env.sep_chk_log import SepChkLog
from env.sep_crypto_kat_rows import (
    AES_IV_ROWS,
    AES_KEY_ROWS,
    KMAC_SAMPLE_KEY_ROW,
    RFC_SK_ROWS,
    SP800_38A_PT_BLOCK1,
)
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_hmac_golden import SepDigestOrder, digest_order, hmac_sha2_bytes
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import agg_from_pic
from env.sep_trial_wait import TrialTimeout
from sep_base_test import sep_base_test
from sep_reg_meta import AES, HMAC, sym
from seq_lib.sep_aes_seq import (
    AES_CTRL_SHADOWED,
    AES_KEY_LEN_256,
    AES_KEYLEN_CTRL,
    AES_MODE_CTRL,
    AES_MODE_ECB,
    AES_OP_ENC,
    AES_STATUS,
    AES_TRIGGER,
    AES_TRIGGER_DATA_OUT_CLEAR,
    SepAes,
    build_aes_ctrl,
)
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_hmac_seq import (
    HMAC_CMD,
    HMAC_CMD_HASH_PROCESS,
    HMAC_CMD_HASH_START,
    HMAC_DIGEST,
    HMAC_DIGEST_WORDS,
    HMAC_ERR_CODE,
    HMAC_INTR_DONE,
    HMAC_INTR_ERR,
    HMAC_INTR_STATE,
    HMAC_KEY,
    HMAC_MSG_FIFO,
    HMAC_NUM_PUBLIC_KEY,
    HMAC_STATUS,
    HMAC_STATUS_IDLE,
    SepHmac,
    build_cfg,
    reg_array,
)
from seq_lib.sep_km_mailbox_seq import KM_DEST_AES, KM_DEST_HMAC, SepKmMailbox

TEST = "sep_crypto_delivered_key_select_rand_test"
# SwInvalidConfig: "HMAC has been configured incorrectly by SW, i.e. ... invalid key length
# for HMAC mode" (vendor/lowRISC/opentitan/upstream/hw/ip/hmac/doc/programmers_guide.md:128).
EXP_ERR_INVALID_CFG = 0x6

# Published 256-bit test constants (env/sep_crypto_kat_rows.py). The seed picks a row,
# never the bytes.
KEY_ROWS = AES_KEY_ROWS[256] + (KMAC_SAMPLE_KEY_ROW,) + RFC_SK_ROWS
IV_ROWS = AES_IV_ROWS
AES_PT = SP800_38A_PT_BLOCK1

MATCHED = ((384, 256), (512, 256))
MATCHED_CTRL = (256, 256)
MISMATCHED = (
    (256, 128),
    (256, 384),
    (256, 512),
    (384, 128),
    (384, 384),
    (384, 512),
    (384, 1024),
    (512, 128),
    (512, 384),
    (512, 512),
    (512, 1024),
)
VEC_ALERT_BIT = agg_from_pic("Crypto alert")

ST_IDLE = AES.field_mask("STATUS", "idle")
ST_OV = AES.field_mask("STATUS", "output_valid")
ST_IN_READY = AES.field_mask("STATUS", "input_ready")
ST_ERR = AES.field_mask("STATUS", "alert_recov_ctrl_update_err") | AES.field_mask(
    "STATUS", "alert_fatal_fault"
)
HMAC_KEY_REGS = HMAC_NUM_PUBLIC_KEY
AES_IV = reg_array("AES_IV")
AES_DATA_IN = reg_array("AES_DATA_IN")
AES_DATA_OUT = reg_array("AES_DATA_OUT")

WAIT_LIMIT = 20_000  # outer limit of a wait with no clean time (logged as bound=)
ALERT_TEST_FIELDS = ("recov_ctrl_update_err", "fatal_fault")  # aes.rdl ALERT_TEST fields
ALERT_WINDOW = 200  # clocks after the ALERT_TEST write response (outer limit, logged)
NOKEY_WINDOW_FACTOR = 20  # no-key window = 20 x t_side (test parameter)
EXP_NOKEY_OV = 0  # OUTPUT_VALID with no valid sideload key (theory_of_operation.md:276)


def _le_words(data: bytes) -> list[int]:
    return [int.from_bytes(data[i : i + 4], "little") for i in range(0, len(data), 4)]


def _sideload_key_bytes(words: list[int]) -> bytes:
    """Delivered-key byte order of env/sep_hmac_golden.py (word 7 most significant, big-endian)."""
    return b"".join((w & 0xFFFF_FFFF).to_bytes(4, "big") for w in reversed(words))


def _sw_key_bytes(words: list[int]) -> bytes:
    """Software KEY_0..KEY_n order (KEY_0 first, big-endian per word)."""
    return b"".join((w & 0xFFFF_FFFF).to_bytes(4, "big") for w in words)


def hmac_golden(key: bytes, msg: bytes, sha: int) -> bytes:
    """HMAC digest bytes; a DIGEST readback is graded against it with ``SepDigestOrder``."""
    out = hmac_sha2_bytes(key, msg, sha)
    assert len(out) == 4 * HMAC_DIGEST_WORDS[sha]
    return out


@dataclass(frozen=True)
class Plan:
    seed: int
    kh: int
    ka: int
    kd: int
    ks: int
    decoy: tuple[int, ...]  # the 32 KEY register words, K_d first
    msg: bytes
    aes_bits: int
    aes_mode: str
    mismatch_order: tuple[tuple[int, int], ...]
    none_sha: int
    alert_field: str  # an AES ALERT_TEST field name (aes.rdl ALERT_TEST)
    side_bits: int = 128  # the AES key size of the graded sideload block (128 or 192)

    @staticmethod
    def words(row: int) -> list[int]:
        return _le_words(KEY_ROWS[row][1])

    def describe(self) -> str:
        return (
            f"kh={KEY_ROWS[self.kh][0]} ka={KEY_ROWS[self.ka][0]} kd={KEY_ROWS[self.kd][0]} "
            f"ks={KEY_ROWS[self.ks][0]} msg_len={len(self.msg)} msg={self.msg.hex()} "
            f"aes_keylen={self.aes_bits} aes_mode={self.aes_mode} "
            f"mismatch_order={','.join(f'{s}/{k}' for s, k in self.mismatch_order)} "
            f"none_sha={self.none_sha} alert_test_field={self.alert_field} "
            f"side_keylen={self.side_bits}"
        )


def draw_plan(seed: int) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access."""
    rng = SepSeededRng(seed)
    while True:
        kh, ka, kd, ks = rng.sample(range(len(KEY_ROWS)), 4)
        w_ks, w_ka = Plan.words(ks), Plan.words(ka)
        if all(a != b for a, b in zip(w_ks, w_ka, strict=True)):
            break
    others = [r for r in range(len(KEY_ROWS)) if r not in (kh, kd)]
    decoy = Plan.words(kd)
    for r in others[:3]:
        decoy += Plan.words(r)
    assert len(decoy) == HMAC_KEY_REGS and len(set(decoy)) == HMAC_KEY_REGS and 0 not in decoy, (
        "decoy KEY words are not 32 distinct non-zero words"
    )
    n = rng.randrange(1, 129)
    msg = bytearray()
    used: set[int] = set()
    while len(msg) < n:
        take = min(4, n - len(msg))
        chunk = bytes(rng.getrandbits(8) for _ in range(take))
        word = int.from_bytes(chunk, "little")
        if take == 4 and (word == 0 or word in used):
            continue
        used.add(word)
        msg += chunk
    aes_bits = rng.choice((128, 192, 256))
    aes_mode = rng.choice(("ecb", "cbc", "ctr"))
    order = list(MISMATCHED)
    rng.shuffle(order)
    none_sha = rng.choice((256, 384, 512))
    alert_field = rng.choice(ALERT_TEST_FIELDS)
    side_bits = rng.choice((128, 192))
    return Plan(
        seed, kh, ka, kd, ks, tuple(decoy), bytes(msg), aes_bits, aes_mode, tuple(order),
        none_sha, alert_field, side_bits,
    )  # fmt: skip


def _aes_ctrl_field(word: int, field: str) -> int:
    return (word & AES.field_mask("CTRL_SHADOWED", field)) >> AES.field_lsb("CTRL_SHADOWED", field)


@pyuvm.test()
class sep_crypto_delivered_key_select_rand_test(sep_base_test):
    """HMAC prefers the delivered key by key_length; AES uses it only with sideload = 1."""

    required_evidence = (
        "CHK-KEYSEL-HMAC-MATCH",
        "CHK-KEYSEL-HMAC-MISMATCH",
        "CHK-KEYSEL-HMAC-NONE",
        "CHK-KEYSEL-AES-SW",
        "CHK-KEYSEL-AES-KEYLEN",
        "CHK-KEYSEL-TWO",
        "CHK-KEYSEL-AES-NOKEY",
    )

    async def run_scenario(self) -> None:
        dut = cocotb.top
        image = self.select_efuse_image(lc_raw=0x1)  # LC_PROD: the KM reads OTP at boot
        self.write_efuse_image(image)
        await self.bring_up_no_cpu(park=("otbn", "hmac", "kmac"))
        await self.bring_up_entropy(strict=True, score_km="observe", score_sinks={"aes": "observe"})
        assert await self.wait_genbits(), "CSRNG CTR_DRBG never produced genbits"
        self.start_fifo_drain()
        self.logger.info("INFO-BASELINE sw_reset_n=0x%02x", self.swrst.value)

        seed = self.random_seed()
        plan = draw_plan(seed)
        self.logger.info("INFO-PLAN seed=%d %s", seed, plan.describe())
        self.plan = plan
        self.chk = SepChkLog(self, TEST, seed)
        self.digest_order = SepDigestOrder()
        self.km = SepKmMailbox(self)
        self.hmac = SepHmac(self)
        self.aes = SepAes(self)
        self.aes_t_ov: int | None = None
        self.t_side: int | None = None
        self.vec = SepBitWatch(
            dut.sep_internal_interrupts_probe_o, {"alert": VEC_ALERT_BIT}, name="vec32"
        ).start()
        kh, ka = Plan.words(plan.kh), Plan.words(plan.ka)

        # Key Manager boot and two key loads (bring-up: a failure raises).
        await self.swrst.release("km")
        await self.km.wait_km_ready()
        h_h = await self.km.key_load(key_words=kh, dest=KM_DEST_HMAC)
        h_a = await self.km.key_load(key_words=ka, dest=KM_DEST_AES)
        await self.swrst.release("hmac")
        await self.hmac.wait_idle("post-release")

        # Two-engine leg: back-to-back transfers, then one HMAC run and one AES block.
        open_graded_window(TEST, self.logger)
        rc_h, _ = await self.km.key_transfer(handle=h_h, dest=KM_DEST_HMAC)
        rc_a, _ = await self.km.key_transfer(handle=h_a, dest=KM_DEST_AES)
        g_kh = {s: hmac_golden(_sideload_key_bytes(kh), plan.msg, s) for s in (256, 384, 512)}
        g_ka_ecb = aes_encrypt_words("ecb", ka, _le_words(AES_PT))
        h_two = await self._hmac_try(256, 256)
        a_two = await self._aes_sideload_block()
        h_two_ok, _ = self.digest_order.match(h_two, g_kh[256])
        self.chk.ok(
            "KEYSEL-TWO",
            rc_h == 0 and rc_a == 0 and h_two_ok and a_two == g_ka_ecb,
            rc_hmac=rc_h,
            rc_aes=rc_a,
            **{
                "hmac==golden_kh": int(h_two_ok),
                "aes==golden_ka": int(a_two == g_ka_ecb),
            },
        )

        matched = await self._matched_cells(g_kh)
        mismatch = await self._mismatched_cells(kh, matched)
        none_err = await self._none_leg()
        self.chk.ctrl("KEYSEL-HMAC-MISMATCH", none_err == 1, none_leg_hmac_err=none_err)
        for line in mismatch:
            self.chk.ok("KEYSEL-HMAC-MISMATCH", line.pop("_ok"), **line)
        await self._decoy_ctrl()
        # The mid-operation shred grades nothing, so its run fills no owner bin.
        close_graded_window(self.logger)
        await self._shred_midop(h_h, kh)
        open_graded_window(TEST, self.logger)

        await self._aes_legs(ka)
        await self._aes_nokey_leg()
        close_graded_window(self.logger)

        await self.km.check_outbound_empty("EOT")
        await self.stop_fifo_drain()
        assert self.drbg_sb.report()
        self.chk.finish()

    # --- HMAC -----------------------------------------------------------------------
    async def _poll_hmac(self, addr: int, mask: int, want: int, bound: int, what: str) -> int:
        t = 0
        while t <= bound:
            v = await self.hmac._rd(addr)
            if v & mask == want:
                return v
            await ClockCycles(cocotb.top.clk_i, 10)
            t += 10
        raise TrialTimeout(what, bound)

    async def _push_msg(self, msg: bytes) -> None:
        off = 0
        while off + 4 <= len(msg):
            await self.hmac._wr(HMAC_MSG_FIFO, int.from_bytes(msg[off : off + 4], "little"))
            off += 4
        rem = len(msg) - off
        if rem:
            seq = SepAxiAccessSeq(
                "hmac_wr_partial",
                op=SepAxiOp.WRITE,
                addr=HMAC_MSG_FIFO,
                wdata=int.from_bytes(msg[off:], "little"),
                length=rem,
                size=2,
            )
            await self.start_seq(seq)
            if not seq.resp_ok:
                raise AssertionError(f"HMAC partial MSG_FIFO write ({rem}B) not OKAY")

    async def _read_digest(self, sha: int) -> list[int]:
        return [await self.hmac._rd(HMAC_DIGEST[i]) for i in range(HMAC_DIGEST_WORDS[sha])]

    async def _hmac_run(self, sha: int, keylen: int | None) -> tuple[list[int], int]:
        """The HMAC run of the procedure. Returns (DIGEST, INTR_STATE after done)."""
        await self._poll_hmac(
            HMAC_STATUS, HMAC_STATUS_IDLE, HMAC_STATUS_IDLE, WAIT_LIMIT, "hmac_idle"
        )
        for i, w in enumerate(self.plan.decoy):
            await self.hmac._wr(HMAC_KEY[i], w)
        await self.hmac._wr(HMAC_INTR_STATE, HMAC_INTR_ERR | HMAC_INTR_DONE)
        cfg = build_cfg(hmac_en=True, sha_bits=sha, key_bits=keylen)
        await self.hmac._wr(HMAC.addr("CFG"), cfg)
        # Control: the key_length of the cell reached CFG, so a lost CFG write cannot
        # pass as a repeatable digest of another key_length.
        cfg_rb = await self.hmac._rd(HMAC.addr("CFG"))
        self.chk.ctrl(
            "KEYSEL-CFG",
            cfg_rb == cfg,
            sha=sha,
            keylen=keylen,
            cfg=f"0x{cfg:08x}",
            readback=f"0x{cfg_rb:08x}",
        )
        await self.hmac._wr(HMAC_CMD, HMAC_CMD_HASH_START)
        await self._push_msg(self.plan.msg)
        await self.hmac._wr(HMAC_CMD, HMAC_CMD_HASH_PROCESS)
        intr = await self._poll_hmac(
            HMAC_INTR_STATE, HMAC_INTR_DONE, HMAC_INTR_DONE, WAIT_LIMIT, "hmac_done"
        )
        digest = await self._read_digest(sha)
        await self.hmac._wr(HMAC_INTR_STATE, HMAC_INTR_DONE)
        return digest, intr

    async def _hmac_try(self, sha: int, keylen: int) -> list[int] | None:
        try:
            digest, _ = await self._hmac_run(sha, keylen)
            return digest
        except TrialTimeout as exc:
            self.logger.info("INFO-HMAC-RUN sha=%d keylen=%d: %s", sha, keylen, exc)
            return None

    async def _matched_cells(self, g_kh: dict[int, bytes]) -> dict[int, list[int] | None]:
        decoy = list(self.plan.decoy)
        out: dict[int, list[int] | None] = {}
        for sha, keylen in MATCHED:
            d = await self._hmac_try(sha, keylen)
            out[sha] = d
            g_decoy = hmac_golden(_sw_key_bytes(decoy[:8]), self.plan.msg, sha)
            assert g_decoy != g_kh[sha], "decoy golden equals the delivered-key golden"
            hit, _ = self.digest_order.match(d, g_kh[sha])
            self.chk.ok(
                "KEYSEL-HMAC-MATCH",
                hit,
                sha=sha,
                keylen=keylen,
                **{
                    "digest==golden_kh": int(hit),
                    "digest==golden_decoy": int(digest_order(d, g_decoy) is not None),
                },
            )
        close_graded_window(self.logger)
        sha, keylen = MATCHED_CTRL
        d = await self._hmac_try(sha, keylen)
        out[sha] = d
        hit, _ = self.digest_order.match(d, g_kh[sha])
        self.chk.ctrl(
            "KEYSEL-256",
            hit,
            sha=sha,
            keylen=keylen,
            **{"digest==golden_kh": int(hit)},
        )
        open_graded_window(TEST, self.logger)
        return out

    async def _decoy_ctrl(self) -> None:
        """Control of the decoy: with the HMAC key shredded, a run uses the decoy K_d.

        Clearing key_valid leaves HMAC on its software KEY registers, which every run
        writes with K_d, so the digest equals the decoy golden and the decoy writes landed.
        """
        rc, _ = await self.km.engine_shred(dest=KM_DEST_HMAC)
        d = await self._hmac_try(256, 256)
        g_decoy = hmac_golden(_sw_key_bytes(list(self.plan.decoy)[:8]), self.plan.msg, 256)
        hit = d is not None and self.digest_order.match(d, g_decoy)[0]
        self.chk.ctrl(
            "KEYSEL-DECOY",
            rc == 0 and hit,
            rc_shred=rc,
            **{"digest==golden_decoy": int(hit)},
        )

    async def _shred_midop(self, handle: int, kh: list[int]) -> None:
        """CMD_ENGINE_SHRED of HMAC between hash_start and hash_process of one run.

        The delivered key K_h is transferred again, the run starts with key_length 256
        and the first half of the message, the shred lands, and the rest of the message
        and hash_process follow. No text states which key the run uses after a shred
        in mid-operation, so the result is logged as OBS-KEYSEL-SHRED-MIDOP.
        """
        msg = self.plan.msg
        half = (len(msg) // 2) & ~3
        rc_t, _ = await self.km.key_transfer(handle=handle, dest=KM_DEST_HMAC)
        rc = -1
        busy = -1
        err = -1
        d: list[int] | None = None
        reason = ""
        try:
            await self._poll_hmac(
                HMAC_STATUS, HMAC_STATUS_IDLE, HMAC_STATUS_IDLE, WAIT_LIMIT, "hmac_idle"
            )
            for i, w in enumerate(self.plan.decoy):
                await self.hmac._wr(HMAC_KEY[i], w)
            await self.hmac._wr(HMAC_INTR_STATE, HMAC_INTR_ERR | HMAC_INTR_DONE)
            await self.hmac._wr(
                HMAC.addr("CFG"), build_cfg(hmac_en=True, sha_bits=256, key_bits=256)
            )
            await self.hmac._wr(HMAC_CMD, HMAC_CMD_HASH_START)
            await self._push_msg(msg[:half])
            rc, _ = await self.km.engine_shred(dest=KM_DEST_HMAC)
            busy = int(not await self.hmac._rd(HMAC_STATUS) & HMAC_STATUS_IDLE)
            await self._push_msg(msg[half:])
            await self.hmac._wr(HMAC_CMD, HMAC_CMD_HASH_PROCESS)
            await self._poll_hmac(
                HMAC_INTR_STATE, HMAC_INTR_DONE, HMAC_INTR_DONE, WAIT_LIMIT, "hmac_done"
            )
            d = await self._read_digest(256)
            err = int(bool(await self.hmac._rd(HMAC_INTR_STATE) & HMAC_INTR_ERR))
            await self.hmac._wr(HMAC_INTR_STATE, HMAC_INTR_ERR | HMAC_INTR_DONE)
        except TrialTimeout as exc:
            reason = f"timeout:{exc.what} bound={exc.bound}"
        g_kh = hmac_golden(_sideload_key_bytes(kh), msg, 256)
        g_decoy = hmac_golden(_sw_key_bytes(list(self.plan.decoy)[:8]), msg, 256)
        fields = {
            "rc_transfer": rc_t,
            "rc_shred": rc,
            "status_busy_at_rc": busy,
            "hmac_err": err,
            "split_bytes": half,
            "digest==golden_kh": int(d is not None and digest_order(d, g_kh) is not None),
            "digest==golden_decoy": int(d is not None and digest_order(d, g_decoy) is not None),
        }
        if reason:
            fields["reason"] = reason
        self.chk.obs("KEYSEL-SHRED-MIDOP", **fields)

    async def _mismatched_cells(
        self, kh: list[int], matched: dict[int, list[int] | None]
    ) -> list[dict]:
        lines = []
        top128 = _sideload_key_bytes(kh)[:16]
        decoy = list(self.plan.decoy)
        for sha, keylen in self.plan.mismatch_order:
            runs = []
            errs = []
            reason = ""
            for _ in range(2):
                try:
                    d, intr = await self._hmac_run(sha, keylen)
                    intr = await self.hmac._rd(HMAC_INTR_STATE)
                    runs.append(d)
                    errs.append(int(bool(intr & HMAC_INTR_ERR)))
                except TrialTimeout as exc:
                    reason = f"timeout:{exc.what} bound={exc.bound}"
                    break
            repeat = len(runs) == 2 and runs[0] == runs[1]
            err = int(any(errs))
            line = {"sha": sha, "keylen": keylen, "err": err, "run1==run2": int(repeat)}
            ok = not reason and repeat and err == 0
            if keylen == 128:
                g = hmac_golden(top128, self.plan.msg, sha)
                hit = bool(runs) and self.digest_order.match(runs[0], g)[0]
                line["digest==golden_kh128"] = int(hit)
                ok = ok and hit
            else:
                line["digest==golden_kh128"] = "na"
                if runs:
                    g_decoy = hmac_golden(_sw_key_bytes(decoy[: keylen // 32]), self.plan.msg, sha)
                    self.chk.info(
                        "KEYSEL-MISMATCH",
                        sha=sha,
                        keylen=keylen,
                        eq_matched=int(runs[0] == matched.get(sha)),
                        eq_decoy=int(digest_order(runs[0], g_decoy) is not None),
                    )
            if reason:
                line["reason"] = reason
            line["_ok"] = ok
            lines.append(line)
        return lines

    async def _none_leg(self) -> int:
        """Key_None with hmac_en = 1; returns the hmac_err value seen (or -1)."""
        sha = self.plan.none_sha
        cfg = build_cfg(hmac_en=False, sha_bits=sha) | HMAC.field_mask("CFG", "hmac_en")
        assert cfg & HMAC.field_mask("CFG", "key_length") == 0, (
            "key_length field not all-zero (all-zero maps to Key_None, hmac.hjson:329)"
        )
        err = -1
        pre_err = -1
        err_code = -1
        unchanged = 0
        reason = ""
        try:
            await self._poll_hmac(
                HMAC_STATUS, HMAC_STATUS_IDLE, HMAC_STATUS_IDLE, WAIT_LIMIT, "hmac_idle"
            )
            for i, w in enumerate(self.plan.decoy):
                await self.hmac._wr(HMAC_KEY[i], w)
            await self.hmac._wr(HMAC_INTR_STATE, HMAC_INTR_ERR)
            await self.hmac._wr(HMAC.addr("CFG"), cfg)
            d_prev = await self._read_digest(sha)
            # hmac_err reads 0 after the Key_None CFG write, so only hash_start can set it.
            pre_err = int(bool(await self.hmac._rd(HMAC_INTR_STATE) & HMAC_INTR_ERR))
            await self.hmac._wr(HMAC_CMD, HMAC_CMD_HASH_START)
            await self._poll_hmac(
                HMAC_INTR_STATE, HMAC_INTR_ERR, HMAC_INTR_ERR, WAIT_LIMIT, "hmac_err"
            )
            err = 1
            err_code = await self.hmac._rd(HMAC_ERR_CODE)
            unchanged = int(await self._read_digest(sha) == d_prev)
            await self.hmac._wr(HMAC_INTR_STATE, HMAC_INTR_ERR)
        except TrialTimeout as exc:
            err = 0
            reason = f"timeout:{exc.what} bound={exc.bound}"
        fields = {
            "sha": sha,
            "err_before_start": pre_err,
            "err": err,
            "err_code": f"0x{max(err_code, 0):x}",
            "digest_unchanged": unchanged,
        }
        if reason:
            fields["reason"] = reason
        self.chk.ok(
            "KEYSEL-HMAC-NONE",
            pre_err == 0 and err == 1 and err_code == EXP_ERR_INVALID_CFG and unchanged == 1,
            **fields,
        )
        return err

    # --- AES -----------------------------------------------------------------------
    async def _aes_wait(self, mask: int, want: int, bound: int, what: str) -> None:
        t0 = self.vec.clk
        while self.vec.clk - t0 <= bound:
            if await self.aes._rd(AES_STATUS) & mask == want:
                return
        raise TrialTimeout(what, bound)

    async def _aes_block(self, ctrl: int, key: list[int] | None, iv: list[int] | None) -> list[int]:
        """CTRL twice, the optional key and IV, DATA_OUT_CLEAR, one block of AES_PT."""
        await self._aes_wait(ST_IDLE, ST_IDLE, WAIT_LIMIT, "aes_idle")
        await self.aes._wr(AES_CTRL_SHADOWED, ctrl)
        await self.aes._wr(AES_CTRL_SHADOWED, ctrl)
        await self._aes_wait(ST_IDLE, ST_IDLE, WAIT_LIMIT, "aes_idle_after_ctrl")
        if key is not None:
            await self.aes.write_key(key)
            await self._aes_wait(ST_IDLE, ST_IDLE, WAIT_LIMIT, "aes_idle_after_key")
        if iv is not None:
            for i, w in enumerate(iv):
                await self.aes._wr(AES_IV[i], w)
            await self._aes_wait(ST_IDLE, ST_IDLE, WAIT_LIMIT, "aes_idle_after_iv")
        await self.aes._wr(AES_TRIGGER, AES_TRIGGER_DATA_OUT_CLEAR)
        await self._aes_wait(ST_IDLE, ST_IDLE, WAIT_LIMIT, "aes_idle_after_clear")
        for i, w in enumerate(_le_words(AES_PT)):
            await self.aes._wr(AES_DATA_IN[i], w)
        t_in = self.vec.clk
        await self._aes_wait(ST_OV, ST_OV, WAIT_LIMIT, "aes_output_valid")
        self.aes_t_ov = self.vec.clk - t_in
        return [await self.aes._rd(AES_DATA_OUT[i]) for i in range(4)]

    async def _aes_sideload_block(self, key_len: int = AES_KEY_LEN_256) -> list[int] | None:
        ctrl = build_aes_ctrl(sideload=True, mode=AES_MODE_ECB, key_len=key_len)
        try:
            return await self._aes_block(ctrl, None, None)
        except TrialTimeout as exc:
            self.logger.info("INFO-AES-SIDELOAD-BLOCK: %s", exc)
            return None

    async def _aes_legs(self, ka: list[int]) -> None:
        plan = self.plan
        ks = Plan.words(plan.ks)
        bits, mode = plan.aes_bits, plan.aes_mode
        iv = None if mode == "ecb" else _le_words(IV_ROWS[mode])
        g_ks = aes_encrypt_words(mode, ks[: bits // 32], _le_words(AES_PT), iv)
        g_ka = aes_encrypt_words(mode, ka, _le_words(AES_PT), iv)
        if bits == 256:
            assert g_ks != g_ka, "the K_s and K_a goldens are equal"
        ctrl = build_aes_ctrl(
            sideload=False,
            operation=AES_OP_ENC,
            mode=AES_MODE_CTRL[mode],
            key_len=AES_KEYLEN_CTRL[bits],
        )
        reason = ""
        ct: list[int] | None = None
        status = -1
        mark = self.vec.mark()
        try:
            # All eight words of both shares of K_s; the engine takes the key size.
            ct = await self._aes_block(ctrl, ks, iv)
            status = await self.aes._rd(AES_STATUS)
        except TrialTimeout as exc:
            reason = f"timeout:{exc.what} bound={exc.bound}"
        alert_cycles = self.vec.high_clocks_since(mark, "alert")
        close_graded_window(self.logger)

        self.aes_t_ov = None
        side = await self._aes_sideload_block()
        g_ka_ecb = aes_encrypt_words("ecb", ka, _le_words(AES_PT))
        side_ok = side == g_ka_ecb
        self.t_side = self.aes_t_ov if side_ok else None
        self.chk.ctrl(
            "KEYSEL-AES-SIDELOAD", side_ok, **{"ctrl_sideload_ct==golden_ka": int(side_ok)}
        )

        await ClockCycles(cocotb.top.clk_i, 1)
        m2 = self.vec.mark()
        await self.aes._wr(AES.addr("ALERT_TEST"), AES.field_mask("ALERT_TEST", plan.alert_field))
        await ClockCycles(cocotb.top.clk_i, ALERT_WINDOW)
        ctrl_cycles = self.vec.high_clocks_since(m2, "alert")
        self.chk.ctrl(
            "KEYSEL-ALERT-TEST",
            ctrl_cycles > 0,
            alert_test_field=plan.alert_field,
            ctrl_alert_cycles=ctrl_cycles,
            bound=ALERT_WINDOW,
        )
        status_err = int(status < 0 or bool(status & ST_ERR))
        ne = "na" if bits != 256 else int(ct is not None and ct != g_ka)
        fields = {
            "keylen": bits,
            "mode": mode,
            "ct==golden_ks": int(ct == g_ks),
            "ct!=golden_ka": ne,
            "alert_cycles": alert_cycles,
            "status_err": status_err,
            "ctrl_alert_cycles": ctrl_cycles,
            "ctrl_sideload_ct==golden_ka": int(side_ok),
        }
        if reason:
            fields["reason"] = reason
        ok = not reason and ct == g_ks and alert_cycles == 0 and status_err == 0 and ne != 0
        self.chk.ok("KEYSEL-AES-SW", ok, **fields)
        await self._aes_keylen_leg(ka)

    async def _aes_keylen_leg(self, ka: list[int]) -> None:
        """A shorter sideload key size uses the low words of the delivered key.

        Delivered word N carries key bits [32N+31:32N] (``crypto.adoc``:186-190), and
        AES-128 / AES-192 use KEY_SHARE*_0..3 / _0..5 (``vendor/lowRISC/opentitan/
        upstream/hw/ip/aes/doc/programmers_guide.md``:31-32), so the golden is the
        ECB block under the low ``bits / 32`` words of K_a.
        """
        bits = self.plan.side_bits
        golden = aes_encrypt_words("ecb", ka[: bits // 32], _le_words(AES_PT))
        g_256 = aes_encrypt_words("ecb", ka, _le_words(AES_PT))
        assert golden != g_256, f"the AES-{bits} and AES-256 goldens of K_a are equal"
        side = await self._aes_sideload_block(AES_KEYLEN_CTRL[bits])
        self.chk.ok(
            "KEYSEL-AES-KEYLEN",
            side == golden,
            keylen=bits,
            **{"ct==golden_low_words": int(side == golden), "ct==golden_256": int(side == g_256)},
            timed_out=int(side is None),
        )

    async def _aes_nokey_leg(self) -> None:
        """Shred the AES key, start a new sideload message and write one block.

        The window is NOKEY_WINDOW_FACTOR times t_side, the clocks from the last DATA_IN
        write to OUTPUT_VALID of the same block with a valid key (the sideload control of
        ``_aes_legs``). The CTRL_SHADOWED pair after the shred starts a new message
        (theory_of_operation.md:277), so the engine takes the sideload key at this start.
        """
        t_side = self.t_side
        window = NOKEY_WINDOW_FACTOR * t_side if t_side else 0
        self.chk.ctrl("KEYSEL-AES-NOKEY", t_side is not None, ctrl_t_side=t_side)
        ctrl = build_aes_ctrl(sideload=True, mode=AES_MODE_ECB, key_len=AES_KEY_LEN_256)
        rc = -1
        base = -1
        samples: list[int] = []
        reason = ""
        open_graded_window(TEST, self.logger)
        try:
            if not window:
                raise TrialTimeout("no_control_time", 0)
            rc, _ = await self.km.engine_shred(dest=KM_DEST_AES)
            await self._aes_wait(ST_IDLE, ST_IDLE, WAIT_LIMIT, "nokey_idle")
            await self.aes._wr(AES_CTRL_SHADOWED, ctrl)
            await self.aes._wr(AES_CTRL_SHADOWED, ctrl)
            await self._aes_wait(ST_IDLE, ST_IDLE, WAIT_LIMIT, "nokey_idle_after_ctrl")
            # The key-size leg left KEY_LEN at 128 or 192, so a lost pair keeps a
            # configuration this readback rejects.
            ctrl_rb = await self.aes._rd(AES_CTRL_SHADOWED)
            self.chk.ctrl(
                "KEYSEL-AES-NOKEY-CTRL",
                _aes_ctrl_field(ctrl_rb, "key_len") == AES_KEY_LEN_256
                and _aes_ctrl_field(ctrl_rb, "sideload") == 1,
                ctrl_rb=f"0x{ctrl_rb:x}",
                ctrl_written=f"0x{ctrl:x}",
            )
            await self.aes._wr(AES_TRIGGER, AES_TRIGGER_DATA_OUT_CLEAR)
            await self._aes_wait(ST_IDLE, ST_IDLE, WAIT_LIMIT, "nokey_idle_after_clear")
            base = await self.aes._rd(AES_STATUS)
            for i, w in enumerate(_le_words(AES_PT)):
                await self.aes._wr(sym(f"AES_DATA_IN_{i}__REG_ADDR"), w)
            t0 = self.vec.clk
            while self.vec.clk - t0 <= window:
                samples.append(await self.aes._rd(AES_STATUS))
        except TrialTimeout as exc:
            reason = f"timeout:{exc.what} bound={exc.bound}"
        close_graded_window(self.logger)
        base_ok = (
            base >= 0 and bool(base & ST_IDLE) and bool(base & ST_IN_READY) and not base & ST_OV
        )
        self.chk.ctrl("KEYSEL-AES-NOKEY-BASE", base_ok, status=f"0x{max(base, 0):x}")
        ov_bad = sum(1 for st in samples if int(bool(st & ST_OV)) != EXP_NOKEY_OV)
        # Control: the DATA_IN writes landed and were not loaded, so INPUT_READY reads 0
        # ("If the present values in the DATA_IN registers have not yet been loaded into
        # the module this flag is `0`", aes.hjson:984-987, STATUS.INPUT_READY).
        in_ready = sum(1 for st in samples if st & ST_IN_READY)
        self.chk.ctrl(
            "KEYSEL-AES-NOKEY-INPUT",
            bool(samples) and in_ready == 0,
            samples=len(samples),
            input_ready_samples=in_ready,
        )
        fields = {
            "rc_shred": rc,
            "samples": len(samples),
            "output_valid_samples": ov_bad,
            "window_clk": window,
            "ctrl_t_side": t_side,
        }
        if reason:
            fields["reason"] = reason
        ok = not reason and rc == 0 and bool(samples) and ov_bad == 0
        self.chk.ok("KEYSEL-AES-NOKEY", ok, **fields)
