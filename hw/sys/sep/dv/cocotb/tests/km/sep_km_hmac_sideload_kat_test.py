# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""HMAC computes with exactly the key the KM sideloads, not the software decoy key.

Real DRBG entropy boots the real KM firmware (rom_main). The host (CPU-LSU
frontdoor AXI) provisions a KNOWN 256-bit key into a KPV handle via CMD_KEY_LOAD,
then CMD_KEY_TRANSFERs it to the OpenTitan HMAC engine. The host runs a keyed
HMAC-SHA256 over a fixed message with the sideloaded key and proves HMAC consumed
exactly that key: the engine digest equals an independent HMAC-SHA256 golden
(env/sep_hmac_golden.py, Python stdlib hmac/hashlib, RFC 4231 self-tested) of the
known key. Key word order: index 0 is the least-significant word
(hw/sys/sep/doc/crypto.adoc, "Key Manager Key Delivery"), and the delivered key
is most-significant-bit justified (hw/sys/sep/doc/hmac.adoc).

HMAC has NO CFG sideload bit and KEY_VALID is set on the KM's private key bus
(the host cannot clear it), so the AES-style run of the same operation once with
the SW key and once with the sideload key is not possible. The decoy leg takes
its place: before the transfer, while KEY_CTRL.KEY_VALID is clear, the host
writes a seeded software decoy key to the public KEY CSRs and runs the keyed
MAC; that digest must equal the golden of the decoy (CTRL-DECOY-LIVE), which
proves the decoy is in the KEY CSRs and the engine uses them. After the
transfer, with KEY_VALID set, the host writes a second seeded decoy to KEY_0..KEY_7
and seeded non-zero words to KEY_8..KEY_31 (each write OKAY), and neither writes
WIPE_SECRET (the register that clears the secret key, hmac.hjson) nor resets the
HMAC domain before the graded MAC. The digest after the transfer must equal the
golden of the KM key and differ from the goldens of both decoys, so an engine that
takes the CSR key over the sideloaded key, a transfer that lands in the KEY CSR
storage instead of the sideload shares, or a KEY write that displaces the
sideloaded key fails. Then
CMD_ENGINE_SHRED clears KEY_VALID and two more keyed MACs, with no further KEY
write, must give the goldens of the rewritten KEY CSRs (CTRL-DECOY-REWRITE-LIVE):
HMAC-SHA256 with the 256-bit key in KEY_0..KEY_7 (the second decoy) and HMAC-SHA512
with the 1024-bit key in KEY_0..KEY_31. This proves the writes made with KEY_VALID
set landed in all 32 KEY CSRs. Last, a second transfer and a second shred run with
no KEY write after the transfer, and the two MACs must still give the same goldens
(CHK-XFER-CSR), so a transfer that also changes a KEY CSR fails.

The key is known a priori and the digest is checked directly against the golden
under key_word_rev=1, key_be=1, msg_be=0, so a truncated, word-swapped or
wrong-key sideload changes the digest and fails.

Checkers:
  CHK0      boot KM on real DRBG -> RESP_KM_READY
  CHK-A     CMD_KEY_LOAD known key (frontdoor; wrapper shares are write-only)
  CHK-ISO   key-bus isolation by SW_RESET_N read-back: only HMAC of the four
            non-ABR sideload engines released; AES/KMAC/OTBN parked
  CTRL-DECOY-LIVE  before the transfer, the keyed digest with the decoy in the
            KEY CSRs == HMAC-SHA256(decoy_key, msg) golden under the SW-key
            convention (KEY_0 first, big-endian per word)
  CHK-B     CMD_KEY_TRANSFER rc=0 to HMAC, handle and destination echoed
  CTRL-DECOY-REWRITE  after the transfer, every write of KEY_0..KEY_31 (the
            second decoy, then the upper words) answers OKAY
  PUB-OBSERVATION  HMAC public KEY CSRs read back zero after the sideload. NOT a
            checker: hmac.hjson declares KEY swaccess=wo, so the read returns zero
            whether the key is protected, mirrored elsewhere, or never delivered.
            CHK-DECOY and CHK-MAC carry the key-protection evidence that can fail.
  CHK-DECOY engine keyed digest != HMAC-SHA256(decoy, msg) golden of either
            decoy, each under the SW-key and the sideload byte convention (the
            engine did not use the CSR key). CTRL-DECOY-LIVE and
            CTRL-DECOY-REWRITE-LIVE prove the two decoys live in the KEY CSRs
  CHK-MAC   engine keyed digest == HMAC-SHA256(known_key, msg) golden (consume-proof)
  CHK-RW1C  INTR_STATE.hmac_done reads 1 at the done poll and 0 after the
            write-one-to-clear. That the write is the cause is not shown here:
            CHK-RW1C of crypto/sep_hmac_sha_variant_rand_test grades it with a
            read of 1 right before the write
  CTRL-DECOY-REWRITE-LIVE  after CMD_ENGINE_SHRED of HMAC, the keyed digest ==
            HMAC-SHA256(second decoy, msg) golden and the 1024-bit-key digest ==
            HMAC-SHA512(KEY_0..KEY_31, msg) golden, under the SW-key convention
  CTRL-XFER-CSR-DELIVERED  after a second CMD_KEY_TRANSFER of the same handle,
            the keyed digest == HMAC-SHA256(known_key, msg) golden
  CHK-XFER-CSR  after that transfer, no KEY write and a second CMD_ENGINE_SHRED,
            the same two digests == the same two goldens: the transfer left all
            32 KEY CSRs unchanged
  guard     check_status_clean asserts HMAC ERR_CODE == 0 and
            INTR_STATE.hmac_err == 0 at the end of the test; it is a guard,
            not a contract checker
  CHK1, CHK2_sha, CHK3, CHK4 strict DRBG scoreboard stage checks + CHK5_km observed
            (the KM boot/load consumer); the PROD image leaves ENTROPY_DBG
            disabled, so CHK2_compress does not run (INFO-CHK2-FIFO-TRANSPORT).
            HMAC is not an EDN consumer, so no crypto EDN sink is scored.
  CHK5      the KM draws real entropy beats while the key is staged: the
            CHK5_km beat count taken just before CMD_KEY_LOAD is lower than
            the count taken after the CMD_KEY_TRANSFER response

Scope:
  * The known-key golden compare under key_word_rev=1 / key_be=1 proves the exact
    key flowed. The HMAC-wrapper-internal SHARE0 mask non-degeneracy is out of
    frontdoor scope; km/sep_km_otbn_sideload_kat_test CHK-F covers it frontdoor,
    as for km/sep_km_aes_sideload_kat_test.
  * Key-bus isolation is graded by SW_RESET_N read-back; CHK-MAC also proves HMAC
    got the correct key.

Boot recipe matches km/sep_km_otbn_sideload_kat_test and
km/sep_km_aes_sideload_kat_test (real fuse-sense, valid PROD OTP image; rom_main
built with KM_BOOT_WIPE=0 / KM_UNREC_WIPE=0). HMAC is not an EDN consumer, so
(unlike AES) it is parked through KM boot/load for clean isolation and released
just before the transfer (like OTBN), keeping the EDN stream dedicated to the KM.
"""

from __future__ import annotations

import pyuvm
from env.sep_chk_log import SepChkLog, word_digest
from env.sep_hmac_golden import hmac_or_sha_words, hmac_sha256_words
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from seq_lib.sep_hmac_seq import HMAC_NUM_PUBLIC_KEY, SepHmac, SepHmacCfg
from seq_lib.sep_km_mailbox_seq import KM_DEST_HMAC, SepKmMailbox
from seq_lib.sep_sw_reset_seq import SW_RESET_N_BIT

TEST = "sep_km_hmac_sideload_kat_test"

# Known 256-bit KAT key: 8 DISTINCT 32-bit words (non-degenerate by construction).
KAT_KEY = (
    0xDEADBEEF,
    0x00112233,
    0x44556677,
    0x8899AABB,
    0xCCDDEEFF,
    0x01234567,
    0x89ABCDEF,
    0xFEDCBA98,
)

# Fixed message: 8 words 0x00010203..0x1C1D1E1F; msg_be=0 feeds each word little-endian.
HMAC_MSG = (
    0x00010203,
    0x04050607,
    0x08090A0B,
    0x0C0D0E0F,
    0x10111213,
    0x14151617,
    0x18191A1B,
    0x1C1D1E1F,
)


@pyuvm.test()
class sep_km_hmac_sideload_kat_test(sep_base_test):
    """The sideloaded known key gives the golden HMAC digest and not the decoy digest."""

    async def run_scenario(self) -> None:
        # --- Boot the real KM firmware on real entropy -------------------------
        image = self.select_efuse_image(lc_raw=0x1)  # LC_PROD (KM reads OTP at boot)
        self.write_efuse_image(image)
        await self.bring_up_no_cpu(park=("otbn", "aes", "hmac", "kmac"))

        self.km = SepKmMailbox(self)
        self.hmac = SepHmac(self)

        # The four non-ABR sideload engines (OTBN, AES, HMAC, KMAC) are JTAG-held
        # across rst_ni release, then parked in SW_RESET_N. HMAC is not an EDN
        # consumer; it stays parked through boot/load and is released only
        # before the transfer.

        # Strict entropy bring-up: CHK1, CHK2_sha, CHK3 and CHK4 stage checks; CHK5_km
        # observed (rom_main pull order is firmware-driven). No crypto EDN sink scored --
        # HMAC requests no entropy.
        await self.bring_up_entropy(strict=True, score_km="observe")
        assert await self.wait_genbits(), "CSRNG CTR_DRBG never produced genbits"
        self.start_fifo_drain()
        self.logger.info("real entropy flowing; releasing KM firmware (rom_main)")

        await self.swrst.release("km")
        await self.km.wait_km_ready()
        self.logger.info("CHK0 KM firmware boot PASS: RESP_KM_READY over the mailbox")

        # --- Frontdoor consume-proof: load known key -> transfer -> keyed MAC ---
        # CHK5 window opens here: KM entropy beats counted from CMD_KEY_LOAD
        # to the CMD_KEY_TRANSFER response, not over the whole run.
        km_beats_at_load = self.drbg_sb.km_beats()

        # CHK-A: provision the KNOWN key into a KPV handle over the frontdoor.
        handle = await self.km.key_load(key_words=list(KAT_KEY), dest=KM_DEST_HMAC)
        self.logger.info("CHK-A CMD_KEY_LOAD PASS: known key staged, handle=0x%02x", handle)

        # Release HMAC before the transfer: CMD_KEY_TRANSFER has the KM write the HMAC
        # wrapper key CSRs, which sit in the hmac sw-reset domain; parked -> the write
        # never lands.
        await self.swrst.release("hmac")

        # CHK-ISO: only HMAC (of the four non-ABR sideload engines) is released; AES/KMAC/OTBN
        # stay parked and cannot receive the key.
        rst = await self.swrst.read_back()
        parked = (
            (1 << SW_RESET_N_BIT["aes"])
            | (1 << SW_RESET_N_BIT["kmac"])
            | (1 << SW_RESET_N_BIT["otbn"])
        )
        assert (rst & parked) == 0, (
            f"key-bus isolation: AES/KMAC/OTBN not parked (SW_RESET_N=0x{rst:08x})"
        )
        assert rst & (1 << SW_RESET_N_BIT["hmac"]), (
            f"HMAC not released for the transfer (SW_RESET_N=0x{rst:08x})"
        )
        self.logger.info(
            "CHK-ISO key-bus isolation PASS: HMAC released, AES/KMAC/OTBN parked; "
            "Adams Bridge and TRNG are not parked (SW_RESET_N=0x%02x)",
            rst,
        )

        # Decoy leg: a seeded SW key in the public KEY CSRs. Each word of the two
        # decoys differs from the KM key word at the same index, and the second
        # decoy differs from the first at every index. The write must return
        # OKAY (SepHmac.write_key raises otherwise).
        seed = self.random_seed()
        self.chk = SepChkLog(self, TEST, seed)
        rng = SepSeededRng(seed)
        decoy = []
        for kat_word in KAT_KEY:
            word = rng.getrandbits(32)
            while word == kat_word:
                word = rng.getrandbits(32)
            decoy.append(word)
        decoy2 = []
        for kat_word, decoy_word in zip(KAT_KEY, decoy, strict=True):
            word = rng.getrandbits(32)
            while word in (kat_word, decoy_word):
                word = rng.getrandbits(32)
            decoy2.append(word)
        # The 1024-bit key that fills KEY_0..KEY_31: the second decoy, then non-zero words,
        # so a cleared KEY CSR changes its digest. A 256-bit MAC uses KEY_0..KEY_7 only.
        upper = [rng.randrange(1, 1 << 32) for _ in range(HMAC_NUM_PUBLIC_KEY - len(decoy2))]
        wide = SepHmacCfg(
            sha_bits=512,
            hmac_en=True,
            key_bits=1024,
            key_words=[*decoy2, *upper],
            msg_words=list(HMAC_MSG),
        )
        wide_golden = hmac_or_sha_words(**wide.golden_kwargs())
        await self.hmac.write_key(decoy)
        self.chk.info("DECOY-KEY", key_sha=word_digest(decoy))
        # Decoy goldens under both key byte conventions: the SW-key register
        # convention (KEY_0 first, big-endian per word; hmac.hjson KEY and
        # CFG.key_swap = 0) and the sideload convention the KM key golden uses.
        golden = hmac_sha256_words(list(KAT_KEY), list(HMAC_MSG))
        decoy_goldens = {
            "sw_key": hmac_sha256_words(decoy, list(HMAC_MSG), key_word_rev=False, key_be=True),
            "sideload": hmac_sha256_words(decoy, list(HMAC_MSG)),
        }
        rewrite_goldens = {
            "sw_key": hmac_sha256_words(decoy2, list(HMAC_MSG), key_word_rev=False, key_be=True),
            "sideload": hmac_sha256_words(decoy2, list(HMAC_MSG)),
        }
        assert all(g != golden for g in (*decoy_goldens.values(), *rewrite_goldens.values())), (
            "decoy golden equals the KM key golden; the decoy cannot separate the keys"
        )
        assert rewrite_goldens["sw_key"] != decoy_goldens["sw_key"], (
            "the two decoy goldens are equal; the rewrite cannot be shown to land"
        )

        # CTRL-DECOY-LIVE: KEY_CTRL.KEY_VALID is clear before the transfer
        # (hmac_wrapper_key.rdl reset 0), so the engine keys from the KEY CSRs.
        await self.hmac.configure_keyed_256()
        live = await self.hmac.run_keyed_mac(list(HMAC_MSG))
        self.chk.ctrl(
            "DECOY-LIVE",
            live == decoy_goldens["sw_key"],
            **{"digest==decoy_sw_golden": int(live == decoy_goldens["sw_key"])},
        )

        # CHK-B: sideload the handle's key to the HMAC wrapper KEY CSRs.
        # The success argument carries KEY_HANDLE [7:0] and DEST_ENGINE [15:8]
        # (hw/ip/key_manager/doc/firmware.adoc:504-506, figure at :513).
        rc, arg = await self.km.key_transfer(handle=handle, dest=KM_DEST_HMAC)
        echo = (arg & 0xFF, (arg >> 8) & 0xFF)
        assert rc == 0 and echo == (handle, KM_DEST_HMAC), (
            f"CMD_KEY_TRANSFER rc={rc} arg=0x{arg:08x} (expected rc 0, "
            f"handle 0x{handle:02x}, dest 0x{KM_DEST_HMAC:02x})"
        )
        self.logger.info(
            "CHK-B CMD_KEY_TRANSFER PASS: rc=0 handle=0x%02x dest=0x%02x (key sideloaded to HMAC)",
            echo[0],
            echo[1],
        )

        km_beats_at_xfer = self.drbg_sb.km_beats()
        staged_beats = km_beats_at_xfer - km_beats_at_load
        assert staged_beats > 0, (
            f"CHK5 FAIL: no KM entropy beats while the key was staged "
            f"(CHK5_km count {km_beats_at_load} at CMD_KEY_LOAD, "
            f"{km_beats_at_xfer} after CMD_KEY_TRANSFER)"
        )
        self.logger.info(
            "CHK5 PASS: KM drew %d real entropy beats while the key was staged "
            "(CHK5_km count %d at CMD_KEY_LOAD -> %d after CMD_KEY_TRANSFER)",
            staged_beats,
            km_beats_at_load,
            km_beats_at_xfer,
        )

        # PUB-OBSERVATION: the public KEY CSRs read zero. Both halves are asserted.
        # hmac.hjson declares them swaccess=wo, so "reads zero" holds on any RTL
        # that follows it. The positive control below makes the pair fail on a
        # dead read path, and the zero check fails if these registers leak.
        pub, ctl_pub = await self.hmac.read_public_key()
        assert ctl_pub != 0, (
            "PUB-OBSERVATION positive control failed: HMAC STATUS read back 0 over the same "
            "frontdoor, so the all-zero KEY reads prove nothing about the key"
        )
        assert all(w == 0 for w in pub), (
            "HMAC public KEY CSRs not all zero after sideload (key leak): "
            f"{[hex(w) for w in pub if w]}"
        )
        self.logger.info(
            "INFO-PUB-OBSERVATION HMAC public KEY frontdoor reads zero after sideload. "
            "Asserted, but hmac.hjson declares KEY swaccess=wo, so this read alone "
            "cannot fail. Read path alive: STATUS=%#010x",
            ctl_pub,
        )

        # The second decoy and the upper words go into the KEY CSRs with KEY_VALID set, so an
        # engine that prefers the KEY CSRs, a transfer that leaves KEY_VALID clear, or a KEY
        # write that takes the place of the sideloaded key leaves the second decoy keying the
        # graded MAC (CHK-DECOY). Any other wrong key fails CHK-MAC. A transfer that writes
        # both the shares and the KEY CSRs is graded by CHK-XFER-CSR.
        rewrite_error = {}
        try:
            await self.hmac.write_key(wide.key_words)
            rewrite_ok = True
        except AssertionError as exc:
            rewrite_ok = False
            rewrite_error = {"reason": str(exc)}
        self.chk.ctrl(
            "DECOY-REWRITE",
            rewrite_ok,
            words=len(wide.key_words),
            all_okay=int(rewrite_ok),
            key_sha=word_digest(wide.key_words),
            **rewrite_error,
        )

        # Keyed HMAC-SHA256 with the SIDELOAD key live and the second decoy in the CSRs.
        await self.hmac.configure_keyed_256()
        digest = await self.hmac.run_keyed_mac(list(HMAC_MSG))

        # CHK-DECOY: the engine did not consume the CSR decoy key.
        self.chk.ok(
            "DECOY",
            digest not in (*decoy_goldens.values(), *rewrite_goldens.values()),
            **{
                "digest!=decoy_sw_golden": int(digest != decoy_goldens["sw_key"]),
                "digest!=decoy_sideload_golden": int(digest != decoy_goldens["sideload"]),
                "digest!=rewrite_sw_golden": int(digest != rewrite_goldens["sw_key"]),
                "digest!=rewrite_sideload_golden": int(digest != rewrite_goldens["sideload"]),
            },
        )

        # CHK-MAC: the digest is the golden of the KM-sideloaded key.
        mac_fields = {"digest==golden": int(digest == golden)}
        if digest != golden:
            mac_fields["digest"] = ",".join(hex(w) for w in digest)
            mac_fields["golden"] = ",".join(hex(w) for w in golden)
        self.chk.ok("MAC", digest == golden, **mac_fields)
        # run_keyed_mac raises unless hmac_done reads 1 at its poll and 0 after the write.
        self.logger.info("CHK-RW1C PASS: hmac_done 1 at the done poll, 0 after the W1C write")

        # CTRL-DECOY-REWRITE-LIVE: the shred clears KEY_VALID (firmware.adoc, Crypto
        # Engine Drivers), so the engine keys from the KEY CSRs, which hold what the
        # writes under KEY_VALID left there.
        rc, _ = await self.km.engine_shred(dest=KM_DEST_HMAC)
        await self.hmac.configure_keyed_256()
        after = await self.hmac.run_keyed_mac(list(HMAC_MSG))
        await self.hmac.configure(wide.cfg_word())
        after_wide = await self.hmac.run_mac(wide.msg_words, sha_bits=wide.sha_bits)
        self.chk.ctrl(
            "DECOY-REWRITE-LIVE",
            rc == 0 and after == rewrite_goldens["sw_key"] and after_wide == wide_golden,
            rc_shred=rc,
            **{
                "digest==rewrite_sw_golden": int(after == rewrite_goldens["sw_key"]),
                "digest==decoy_sw_golden": int(after == decoy_goldens["sw_key"]),
                "wide_digest==wide_golden": int(after_wide == wide_golden),
            },
        )

        # CHK-XFER-CSR: the 32 KEY CSRs hold the second decoy and the upper words. No KEY
        # write follows the second transfer, so after the shred the engine keys from the
        # KEY CSRs as the transfer left them.
        rc, _ = await self.km.key_transfer(handle=handle, dest=KM_DEST_HMAC)
        await self.hmac.configure_keyed_256()
        again = await self.hmac.run_keyed_mac(list(HMAC_MSG))
        self.chk.ctrl(
            "XFER-CSR-DELIVERED",
            rc == 0 and again == golden,
            rc_transfer=rc,
            **{
                "digest==golden": int(again == golden),
                "digest==rewrite_sw_golden": int(again == rewrite_goldens["sw_key"]),
            },
        )
        rc, _ = await self.km.engine_shred(dest=KM_DEST_HMAC)
        await self.hmac.configure_keyed_256()
        kept = await self.hmac.run_keyed_mac(list(HMAC_MSG))
        await self.hmac.configure(wide.cfg_word())
        kept_wide = await self.hmac.run_mac(wide.msg_words, sha_bits=wide.sha_bits)
        self.chk.ok(
            "XFER-CSR",
            rc == 0 and kept == rewrite_goldens["sw_key"] and kept_wide == wide_golden,
            rc_shred=rc,
            **{
                "digest==rewrite_sw_golden": int(kept == rewrite_goldens["sw_key"]),
                "digest==golden": int(kept == golden),
                "wide_digest==wide_golden": int(kept_wide == wide_golden),
            },
        )

        # Guard: HMAC raised no error across the keyed ops.
        await self.hmac.check_status_clean("EOT")

        # --- EOT: entropy health + clean shutdown ------------------------------
        await self.km.check_outbound_empty("EOT")
        await self.stop_fifo_drain()
        await self.check_entropy_alerts_zero()
        assert self.drbg_sb.report()
        self.logger.info("CHK1..CHK5 alive + entropy alerts PASS (DRBG scoreboard)")
        self.chk.finish()
