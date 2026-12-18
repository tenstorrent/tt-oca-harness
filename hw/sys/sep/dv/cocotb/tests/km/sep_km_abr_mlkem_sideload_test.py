# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Each ML-KEM KV lane delivers exactly the KM-sideloaded words, and the shared key writes back.

no_cpu / real fuse-sense / +km_rom_hex=rom_main.rom.parhex.

Adams Bridge pulls its ML-KEM inputs from a Caliptra Key Vault. SEP has no
Caliptra KV: the KM pushes keys into a sideload CSR over its private key bus
and ``sep_abr_kv_shim`` re-presents that CSR on the KV ports. The shim serves
three read lanes and one write lane. The ML-DSA read lane has its own leaf;
this leaf grades the other three:

  * kv_read[1] -- ML-KEM seed, 16 dwords, D[0..7] then Z[0..7]. One lane
    carrying two separately-valid blocks, split on read_offset[3].
  * kv_read[2] -- ML-KEM message, 8 dwords.
  * kv_write   -- the encapsulation shared key, written back into the sideload
    CSR and latched with KEY_CTRL.key_valid on the final dword.

Each leg compares a sideloaded run against a direct-register run of the same
words, and each is preceded by a run on *different* words and a ZEROIZE, so
the compare fails both when the sideload delivers nothing (a cleared register
fails the equality, a register still holding the earlier words fails the
inequality) and when it delivers the wrong block (D and Z swapped, or the
16-dword lane split at the wrong bit). CTRL-KEM-SEED-REF is the control of
the seed leg: the two reference pairs give different keys and the Z probe
follows a register-written Z.

The encapsulation key depends on D only, and software cannot read Z back, so
the seed leg grades Z at the engine: the read-only probe
``abr_mlkem_seed_z_probe_o`` (SEP_TB_ARCH exception list) must show the REF Z
after the REF keygen and the ALT Z after the sideloaded keygen.

Key Manager word i and register index i carry the same dword
(hw/sys/sep/doc/adams_bridge.adoc, abr-seed-word-order), so each sideloaded run must equal
the direct-register run of the same words in the same order. Every seed and
message has eight pairwise-distinct words, and no word is shared between D and
Z, so a dword reversal, any other word permutation or a D/Z mix-up fails.

The shared key the engine writes back is graded by value: the KM consumes it
into the KPV and transfers it to AES, and the AES ciphertext must equal the
AES-256 golden keyed with the engine's own MLKEM_SHARED_KEY words from the
register-driven ENCAPS of the same inputs. The sideload block's KEY words are
on the KM-private bus, so AES is the consumer that grades them.

Each of the three ML-KEM transfers lands at the offsets the register map states
(CHK-KEM-KEY-OFFSETS): the AW handshakes on the ABR key-path port (``KM-BUS``,
``km_key_aw_{valid,ready,addr}_o`` port 4) during the CMD_KEY_TRANSFER write
each KEY_SHARE0 and KEY_SHARE1 word of the target block exactly once and write
its KEY_CTRL at least once; the blocks are MLKEM_SEED_D at 0x100, MLKEM_SEED_Z
at 0x200 and MLKEM_MSG at 0x300 of the ABR key block, each with KEY_SHARE0 at
+0x000, KEY_SHARE1 at +0x020 and KEY_CTRL at +0x040
(``hw/ip/key_manager/regs/abr_wrapper_key.rdl``; offsets from the generated
``key_manager_reg.py``). The grade uses the offset inside the 4 KiB ABR key
block. Writes to other offsets are logged on the line (``other``), not graded.

A later delivery re-arms the notification (CHK-KEM-SK-REARM): a second
writeback ENCAPS, with q CMD_HW_VER frames queued before the host reads, gives
exactly one more RESP_ABR_SHARED_KEY_READY frame, all q responses, and a
CMD_ABR_SK_TRANSFER that succeeds after it. q is the one seeded draw of the
leaf, in [1, 3].
"""

from __future__ import annotations

import importlib.util
from collections import Counter
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_aes_golden import aes256_ecb_encrypt_words
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import diff_words, word_digest
from env.sep_fabric_common import RESP_DECERR, RESP_NAME
from env.sep_reg_meta import ip_c_header
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import kv_field_mask
from sep_base_test import sep_base_test
from seq_lib.sep_abr_mlkem_seq import (
    KEM_CMD_ENCAPS,
    KEM_CMD_KEYGEN,
    KEM_CT_WORDS,
    KEM_CTRL_ZEROIZE,
    KEM_EK_WORDS,
    KEM_K_WORDS,
    KEM_MSG_WORDS,
    KEM_SEED_WORDS,
    KEM_ST_ERROR,
    KEM_ST_READY,
    KEM_ST_VALID,
    KV_READ_EN,
    KV_WRITE_EN,
    MLKEM_CIPHERTEXT,
    MLKEM_CTRL,
    MLKEM_ENCAPS_KEY,
    MLKEM_KV_MSG_RD_CTRL,
    MLKEM_KV_MSG_RD_STATUS,
    MLKEM_KV_SEED_RD_CTRL,
    MLKEM_KV_SK_WR_CTRL,
    MLKEM_MSG,
    MLKEM_NAME0,
    MLKEM_NAME1,
    MLKEM_SEED_D,
    MLKEM_SEED_Z,
    MLKEM_SHARED_KEY,
    MLKEM_STATUS,
    SepAbrMlkem,
)
from seq_lib.sep_aes_seq import SepAes
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_km_mailbox_seq import (
    KM_CMD_HW_VER,
    KM_DEST_ABR_MLKEM_MSG,
    KM_DEST_ABR_MLKEM_SEED_D,
    KM_DEST_ABR_MLKEM_SEED_Z,
    KM_DEST_AES,
    KM_RC_FAILURE,
    KM_RC_SUCCESS,
    KM_RESP_ABR_SHARED_KEY_READY,
    KM_RESP_CMD,
    KM_STATUS_OUTBOUND_EMPTY,
    SepKmMailbox,
)

# Four directed seed halves. D and Z differ so a swapped pair fails the
# compare; the REF pair differs from the ALT pair so a seed that never arrived
# reproduces the REF public key and fails it too.
_D_ALT = [
    0x0BADC0DE,
    0x13572468,
    0xA5A5A5A5,
    0xFEEDFACE,
    0x2468ACE0,
    0x5A5A0F0F,
    0x97531ECA,
    0x600DF00D,
]
_Z_ALT = [
    0x1234ABCD,
    0x0F0F0F0F,
    0xC0FFEE00,
    0x5EED5EED,
    0x7E57CA5E,
    0x31415926,
    0x4B1D2C3E,
    0x8BADF00D,
]
_D_REF = [
    0x00112233,
    0x44556677,
    0x8899AABB,
    0xCCDDEEFF,
    0x10213243,
    0x54657687,
    0x98A9BACB,
    0xDCEDFE0F,
]
_Z_REF = [
    0xDEADBEEF,
    0x5A5A5A5A,
    0x0102_0304,
    0x7F7F7F7F,
    0x0506_0708,
    0x6B6B6B6B,
    0x090A_0B0C,
    0xCAFED00D,
]

# Two messages for the kv_read[2] lane, same discipline.
_M_ALT = [
    0x0F1E2D3C,
    0x4B5A6978,
    0x8796A5B4,
    0xC3D2E1F0,
    0x1F2E3D4C,
    0x5B6A7988,
    0x97A6B5C4,
    0xD3E2F100,
]
_M_REF = [
    0x11223344,
    0x55667788,
    0x99AABBCC,
    0xDDEEFF00,
    0x21324354,
    0x65768798,
    0xA9BACBDC,
    0xEDFE0F10,
]

for _w in (_D_ALT, _Z_ALT, _D_REF, _Z_REF, _M_ALT, _M_REF):
    assert len(set(_w)) == len(_w), "test construction error: repeated word in a block"
assert not set(_D_ALT) & set(_Z_ALT) and not set(_D_REF) & set(_Z_REF), (
    "test construction error: D and Z share a word"
)


def _load_py(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise FileNotFoundError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# CHK-KEM-KEY-OFFSETS goldens: the generated KM register map of
# abr_wrapper_key.rdl. Offsets are inside the 4 KiB ABR key block.
_KM_REG = _load_py(
    ip_c_header("key_manager").parents[1] / "py" / "key_manager_reg.py", "km_mlkem_offsets_reg"
)
_KEY_BLOCK_SPAN = 0x1000
_ABR_KEY_PORT = 4  # KM-BUS key-path port index of ABR (sep_tb_signal_list.svh)
_ABR_KEY_BASE = int(_KM_REG.ABR_WRAPPER_KEY_REG_MAP_BASE_ADDR)
assert _ABR_KEY_BASE % _KEY_BLOCK_SPAN == 0, "ABR key block is not 4 KiB aligned"
_KEM_BLOCK = {
    KM_DEST_ABR_MLKEM_SEED_D: ("seed_d", "ABR_WRAPPER_KEY_MLKEM_SEED_D", KEM_SEED_WORDS),
    KM_DEST_ABR_MLKEM_SEED_Z: ("seed_z", "ABR_WRAPPER_KEY_MLKEM_SEED_Z", KEM_SEED_WORDS),
    KM_DEST_ABR_MLKEM_MSG: ("msg", "ABR_WRAPPER_KEY_MLKEM_MSG", KEM_MSG_WORDS),
}


def _kem_offsets(prefix: str, words: int) -> tuple[int, frozenset[int], int]:
    """(block offset, share-word offsets, KEY_CTRL offset) inside the ABR key block."""

    def off(name: str) -> int:
        return int(getattr(_KM_REG, f"{prefix}_{name}")) - _ABR_KEY_BASE

    shares = frozenset(off(f"KEY_SHARE{s}_{i}__REG_ADDR") for s in (0, 1) for i in range(words))
    return off("REG_FILE_BASE_ADDR"), shares, off("KEY_CTRL_REG_ADDR")


_KEM_OFFSETS_CONTRACT = (
    "key_manager/regs/abr_wrapper_key.rdl:211-213(KEY_SHARE0,KEY_SHARE1,KEY_CTRL),"
    ":249,253,257(MLKEM_SEED_D,MLKEM_SEED_Z,MLKEM_MSG),key_manager.rdl:154(abr_wrapper_key)"
)


class _AbrAwWatch:
    """AW handshakes on the ABR key-path port (``KM-BUS``), in clock order."""

    def __init__(self, test: sep_base_test) -> None:
        top = cocotb.top
        self.test = test
        self.clk = top.clk_i
        self.valid = top.km_key_aw_valid_o
        self.ready = top.km_key_aw_ready_o
        self.addr = top.km_key_aw_addr_o
        self.writes: list[int] = []
        self._on = False

    def start(self) -> None:
        self.writes = []
        self._on = True
        cocotb.start_soon(self._run())

    async def stop(self) -> list[int]:
        self._on = False
        await ClockCycles(self.clk, 2)
        return list(self.writes)

    async def _run(self) -> None:
        while True:
            await RisingEdge(self.clk)
            await ReadOnly()
            if not self._on:
                return
            hs = self.test.rd(self.valid, allow_unknown=True) & self.test.rd(
                self.ready, allow_unknown=True
            )
            if (hs >> _ABR_KEY_PORT) & 1:
                addrs = self.test.rd_known(self.addr)
                self.writes.append((addrs >> (32 * _ABR_KEY_PORT)) & 0xFFFF_FFFF)


# AES-256 ECB plaintext for the shared-key value check.
_SK_AES_PT = [0x03020100, 0x07060504, 0x0B0A0908, 0x0F0E0D0C]

# The KPV destination the consumed shared key is stored under. AES is also
# the engine that grades the stored words by value (CHK-KEM-SK-VALUE).
_SK_DEST = KM_DEST_AES

_POLL_ITERS = 20000
_POLL_GAP = 200

# CHK-KEM-SK-REARM. q, the count of CMD_HW_VER frames queued before the host
# reads the re-arm notification, is drawn in [1, _REARM_MAX_Q].
_REARM_MAX_Q = 3
# Bound on the wait for each re-arm leg frame, in 20-cycle mailbox polls.
_REARM_FRAME_POLLS = 50_000
# Quiet window after the expected frames are in, in which a second
# notification would be counted. It runs at least _REARM_QUIET_MIN_POLLS polls
# of _REARM_QUIET_GAP cycles, and at least _REARM_QUIET_LAT_X times the
# measured latency from the end of the ENCAPS to the read of the notification.
_REARM_QUIET_MIN_POLLS = 2000
_REARM_QUIET_GAP = 20
_REARM_QUIET_LAT_X = 4


@pyuvm.test()
class sep_km_abr_mlkem_sideload_test(sep_base_test):
    """ML-KEM seed, message and shared-key transfers across the KV facade."""

    required_evidence = (
        "CHK-KEM-SEED-SIDELOAD",
        "CHK-KEM-MSG-SIDELOAD",
        "CHK-KEM-SK-NOTIFY",
        "CHK-KEM-SK-WRITEBACK",
        "CHK-KEM-SK-VALUE",
        "CHK-KEM-SK-REARM",
        "CHK-KEM-KEY-OFFSETS",
    )

    async def _wait_status(self, kem, mask: int, expect: int, *, what: str) -> int:
        for _ in range(_POLL_ITERS):
            st = await kem.rd32(MLKEM_STATUS)
            if (st & mask) == expect:
                return st
            if st & KEM_ST_ERROR:
                raise AssertionError(f"{what}: STATUS.ERROR set (0x{st:08x})")
            await ClockCycles(cocotb.top.clk_i, _POLL_GAP)
        raise AssertionError(
            f"{what}: STATUS mask 0x{mask:x} never 0x{expect:x} in {_POLL_ITERS} polls"
        )

    async def _zeroize(self, kem, *, what: str) -> None:
        await kem.wr32(MLKEM_CTRL, KEM_CTRL_ZEROIZE)
        await self._wait_status(kem, KEM_ST_VALID, 0, what=f"{what} post-zeroize VALID clear")
        await self._wait_status(kem, KEM_ST_READY, KEM_ST_READY, what=f"{what} post-zeroize READY")

    async def _keygen(
        self, kem, d: list[int] | None, z: list[int] | None, *, what: str
    ) -> list[int]:
        """KEYGEN and return the encapsulation key. ``d``/``z`` None means the
        seed arrives over the KV lane instead of the register."""
        await self._wait_status(kem, KEM_ST_READY, KEM_ST_READY, what=f"{what} pre-command READY")
        if d is not None:
            await kem.write_words(MLKEM_SEED_D, list(d))
        if z is not None:
            await kem.write_words(MLKEM_SEED_Z, list(z))
        await kem.wr32(MLKEM_CTRL, KEM_CMD_KEYGEN)
        st = await self._wait_status(kem, KEM_ST_VALID, KEM_ST_VALID, what=f"{what} VALID")
        assert (st & KEM_ST_ERROR) == 0, f"{what}: VALID with ERROR (0x{st:08x})"
        ek = await kem.read_words(MLKEM_ENCAPS_KEY, KEM_EK_WORDS)
        assert any(w != 0 for w in ek), f"{what} FAIL: the encapsulation key is all zero"
        return ek

    async def _encaps(
        self,
        kem,
        ek: list[int],
        msg: list[int] | None,
        *,
        what: str,
        read_sk: bool = True,
    ) -> tuple[list[int], list[int]]:
        """ENCAPS over ``ek``; returns (ciphertext, shared key as read).

        ``msg`` None means the message arrives over the KV lane instead of the
        register.

        The CIPHERTEXT is what the value compares use: it is public, and a
        deterministic function of the encapsulation key and the message.

        With ``read_sk`` set, the shared key is read with OKAY required and
        returned too. The value read on a fully register-driven ENCAPS is the
        reference for CHK-KEM-SK-VALUE. With ``read_sk`` clear, the shared key
        is not read and an empty list is returned: the vault-sourced ENCAPS
        reads it with ``_read_sk_logged`` instead.
        """
        await self._wait_status(kem, KEM_ST_READY, KEM_ST_READY, what=f"{what} pre-command READY")
        await kem.write_words(MLKEM_ENCAPS_KEY, list(ek))
        if msg is not None:
            await kem.write_words(MLKEM_MSG, list(msg))
        await kem.wr32(MLKEM_CTRL, KEM_CMD_ENCAPS)
        st = await self._wait_status(kem, KEM_ST_VALID, KEM_ST_VALID, what=f"{what} VALID")
        assert (st & KEM_ST_ERROR) == 0, f"{what}: VALID with ERROR (0x{st:08x})"
        ct = await kem.read_words(MLKEM_CIPHERTEXT, KEM_CT_WORDS)
        assert any(w != 0 for w in ct), f"{what} FAIL: the ciphertext is all zero"
        k = await kem.read_words(MLKEM_SHARED_KEY, KEM_K_WORDS) if read_sk else []
        return ct, k

    async def _read_sk_logged(self, kem) -> tuple[list[int], list[str]]:
        """Read the MLKEM_SHARED_KEY words; return (words, response names).

        No specification states the read value or the read response of
        MLKEM_SHARED_KEY after a vault-sourced ENCAPS
        (hw/sys/sep/doc/adams_bridge.adoc:156-162 states the Key Manager path
        only), so a non-OKAY response is logged, not failed. Each read holds one
        DECERR credit on the base AXI monitor, released when the response is not
        DECERR. A read that does not complete still fails the leaf.
        """
        mon = self.env.axi_monitor
        words: list[int] = []
        resp: list[str] = []
        for i in range(KEM_K_WORDS):
            seq = SepAxiAccessSeq(
                "abr_sk_rd",
                op=SepAxiOp.READ,
                addr=MLKEM_SHARED_KEY + 4 * i,
                length=4,
                size=kem._AXI_SIZE,
                allow_ungraded_read_resp=True,
            )
            mon.arm_expected_decerr(1)
            await self.start_seq(seq)
            if seq.resp_code != RESP_DECERR:
                mon.release_expected_decerr(1)
            words.append(seq.rdata & 0xFFFF_FFFF)
            resp.append(RESP_NAME.get(seq.resp_code, str(seq.resp_code)))
        return words, resp

    async def _sideload(self, words: list[int], dest: int, *, what: str) -> None:
        """Push ``words`` into one sideload block over the KM mailbox.

        The ABR key-path AW handshakes of the transfer are graded by
        CHK-KEM-KEY-OFFSETS.
        """
        handle = await self.km.key_load(key_words=list(words), dest=dest)
        watch = _AbrAwWatch(self)
        watch.start()
        rc, arg = await self.km.key_transfer(handle=handle, dest=dest)
        writes = await watch.stop()
        assert rc == KM_RC_SUCCESS, f"{what} FAIL: CMD_KEY_TRANSFER dest=0x{dest:02x} rc={rc}"
        assert (arg & 0xFF) == handle and ((arg >> 8) & 0xFF) == dest, (
            f"{what} FAIL: RETURN_ARG 0x{arg:08x} does not echo handle 0x{handle:02x} "
            f"dest 0x{dest:02x}"
        )
        self._grade_kem_offsets(dest, writes)

    def _grade_kem_offsets(self, dest: int, writes: list[int]) -> None:
        """CHK-KEM-KEY-OFFSETS for one ML-KEM transfer."""
        name, prefix, n_words = _KEM_BLOCK[dest]
        base, shares, ctrl = _kem_offsets(prefix, n_words)
        counts = Counter(a % _KEY_BLOCK_SPAN for a in writes)
        share_bad = sorted(o for o in shares if counts[o] != 1)
        other = sorted(o for o in counts if o not in shares and o != ctrl)
        fields = (
            f"contract={_KEM_OFFSETS_CONTRACT} block={name} base=0x{base:03x} "
            f"share_words={len(shares)} share_once={len(shares) - len(share_bad)} "
            f"exp_share_once={len(shares)} key_ctrl=0x{ctrl:03x} "
            f"key_ctrl_writes={counts[ctrl]} exp_key_ctrl_writes>=1 aw={len(writes)} "
            f"other={[hex(o) for o in other]}"
        )
        assert not share_bad and counts[ctrl] >= 1, (
            f"CHK-KEM-KEY-OFFSETS FAIL: {fields} share_counts="
            f"{ {hex(o): counts[o] for o in share_bad} }"
        )
        self.logger.info("CHK-KEM-KEY-OFFSETS PASS: %s", fields)

    async def _kv_entry_info(self, kem) -> None:
        """One message-lane KV read that names the last vault entry instead of entry 0.

        The zeroize before it clears the message lane's data-present latch, which
        holds READ_CTRL write-protected after the sideloaded ENCAPS. The zeroize
        before the writeback ENCAPS clears it again, so the read leaves no state
        the later legs use.
        """
        await self._zeroize(kem, what="before the KV entry read")
        entry = kv_field_mask("kv_read_ctrl_reg", "read_entry")
        await kem.wr32(MLKEM_KV_MSG_RD_CTRL, KV_READ_EN | entry)
        ctrl = await kem.rd32(MLKEM_KV_MSG_RD_CTRL)
        for _ in range(_POLL_ITERS):
            if not ctrl & KV_READ_EN:
                break
            await ClockCycles(cocotb.top.clk_i, _POLL_GAP)
            ctrl = await kem.rd32(MLKEM_KV_MSG_RD_CTRL)
        await ClockCycles(cocotb.top.clk_i, _POLL_GAP)
        self.logger.info(
            "INFO-ABR-KV-ENTRY LOG ctrl_wr=0x%08x ctrl=0x%08x mlkem_status=0x%08x kv_rd_status=0x%08x",
            KV_READ_EN | entry,
            ctrl,
            await kem.rd32(MLKEM_STATUS),
            await kem.rd32(MLKEM_KV_MSG_RD_STATUS),
        )

    def _seed_z_probe(self) -> list[int]:
        """The eight Z words the ABR engine holds, word i at bits [32*i +: 32]."""
        v = self.rd_known(cocotb.top.abr_mlkem_seed_z_probe_o)
        return [(v >> (32 * i)) & 0xFFFF_FFFF for i in range(KEM_SEED_WORDS)]

    @staticmethod
    def _first_mismatch(got: list[int], exp: list[int]) -> int | None:
        return next((i for i, (g, e) in enumerate(zip(got, exp)) if g != e), None)

    def _same(self, got: list[int], exp: list[int], *, chk: str, what: str) -> None:
        assert len(got) == len(exp), (
            f"{chk} FAIL: {what} is {len(got)} words, expected {len(exp)} -- a short "
            "readback would narrow the compare to the overlap"
        )
        bad = diff_words(got, exp)
        assert not bad, (
            f"{chk} FAIL: {what} differs at words {bad} of {len(exp)}: "
            f"got_sha={word_digest(got)} exp_sha={word_digest(exp)}"
        )

    async def run_scenario(self) -> None:
        # The one draw of the leaf. It feeds only the re-arm leg, so every
        # earlier leg is directed and the same on every seed.
        seed = self.random_seed()
        # q >= 1, so every seed queues a command ahead of the notification.
        rearm_q = SepSeededRng(seed).randrange(1, _REARM_MAX_Q + 1)
        self.logger.info("INFO-SEED seed=%d", seed)
        self.logger.info("INFO-DRAW q=%d", rearm_q)

        image = self.select_efuse_image(lc_raw=0x1)
        self.write_efuse_image(image)
        await self.bring_up_no_cpu(park=("otbn", "kmac", "hmac"))

        kem = SepAbrMlkem(self)
        self.km = SepKmMailbox(self)
        self.aes = SepAes(self)
        await self.bring_up_entropy(strict=True, score_km="observe", score_sinks={"aes": "observe"})
        assert await self.wait_genbits(), "CSRNG CTR_DRBG never produced genbits"
        self.start_fifo_drain()

        await self.swrst.release("km")
        await self.km.wait_km_ready()
        self.logger.info("CHK-KM-READY PASS: rom_main booted, RESP_KM_READY over the mailbox")

        # Not graded: abr_reg.rdl declares NAME sw=r with no reset, and no SEP
        # document gives its value. A dead decode reads both reference keys as
        # zero and fails CTRL-KEM-SEED-REF.
        name0 = await kem.rd32(MLKEM_NAME0)
        name1 = await kem.rd32(MLKEM_NAME1)
        self.logger.info(
            "INFO-ABR-MLKEM-NAME LOG name0=0x%08x name1=0x%08x",
            name0,
            name1,
        )

        # --- CTRL-KEM-SEED-REF: the two reference keygens ---------------------
        ek_alt = await self._keygen(kem, _D_ALT, _Z_ALT, what="CTRL-KEM-SEED-REF alt")
        await self._zeroize(kem, what="after alt keygen")
        ek_ref = await self._keygen(kem, _D_REF, _Z_REF, what="CTRL-KEM-SEED-REF ref")
        assert ek_alt != ek_ref, (
            "CTRL-MISSING KEM-SEED-REF: the two seed pairs produce the same "
            "encapsulation key, so the sideload compare could not tell them apart"
        )
        # The probe follows a register-written Z. This is the positive control
        # for the Z compare below: the probe is live and shows a Z that is not
        # the one the sideload delivers.
        z_ref_eng = self._seed_z_probe()
        bad = self._first_mismatch(z_ref_eng, _Z_REF)
        assert bad is None, (
            "CTRL-MISSING KEM-SEED-REF: the engine's Z after the REF register write "
            f"differs at word {bad}: got_sha={word_digest(z_ref_eng)} exp_sha={word_digest(_Z_REF)}"
        )
        self.logger.info(
            "CTRL-KEM-SEED-REF seen: the two (D, Z) pairs give distinct %d-word "
            "encapsulation keys (ek_alt[0]=0x%08x ek_ref[0]=0x%08x); the engine Z "
            "probe reads the REF Z z_sha=%s",
            KEM_EK_WORDS,
            ek_alt[0],
            ek_ref[0],
            word_digest(z_ref_eng),
        )
        await self._zeroize(kem, what="after ref keygen")

        # --- CHK-KEM-SEED-SIDELOAD: kv_read[1], D||Z split at offset[3] -------
        # The Z the engine holds before the KV read. It must not already be
        # the ALT Z, or the Z compare below could not fail.
        z_pre = self._seed_z_probe()
        assert z_pre != _Z_ALT, (
            "CHK-KEM-SEED-SIDELOAD FAIL: the engine already holds the ALT Z before "
            "the KV read, so the Z compare could not detect a lost delivery"
        )
        await self._sideload(_D_ALT, KM_DEST_ABR_MLKEM_SEED_D, what="CHK-KEM-SEED-SIDELOAD")
        await self._sideload(_Z_ALT, KM_DEST_ABR_MLKEM_SEED_Z, what="CHK-KEM-SEED-SIDELOAD")
        await kem.wr32(MLKEM_KV_SEED_RD_CTRL, KV_READ_EN)
        ek_km = await self._keygen(kem, None, None, what="CHK-KEM-SEED-SIDELOAD")
        # KEYGEN does not write Z, so the probe still shows what the KV read
        # delivered.
        z_km = self._seed_z_probe()
        assert ek_km != ek_ref, (
            "CHK-KEM-SEED-SIDELOAD FAIL: the KV read produced the REF "
            "encapsulation key, so the seed registers still held the previous "
            "pair -- a stale seed, not a delivered one"
        )
        self._same(
            ek_km,
            ek_alt,
            chk="CHK-KEM-SEED-SIDELOAD",
            what="the encapsulation key from the KM-sideloaded (D, Z)",
        )
        # Word i of the delivered Z must sit at engine index i.
        self._same(
            z_km,
            _Z_ALT,
            chk="CHK-KEM-SEED-SIDELOAD",
            what="the engine's Z after the KV seed read",
        )
        self.logger.info(
            "CHK-KEM-SEED-SIDELOAD PASS: the 16-dword kv_read[1] lane delivered "
            "D[0..%d] and Z[0..%d] -- the %d-word encapsulation key equals the "
            "direct-register keygen of the same words (ek[0]=0x%08x), and the "
            "engine Z moved from z_sha=%s to the ALT Z z_sha=%s",
            KEM_SEED_WORDS - 1,
            KEM_SEED_WORDS - 1,
            KEM_EK_WORDS,
            ek_km[0],
            word_digest(z_pre),
            word_digest(z_km),
        )
        await self._zeroize(kem, what="after sideload keygen")

        # --- CHK-KEM-MSG-SIDELOAD + OBS-KEM-SK-CONFIDENTIAL ------------------
        # The compares run on the CIPHERTEXT, which is public and a
        # deterministic function of (ek, m). No spec states the shared-key
        # read value or read response after a vault-sourced ENCAPS, so the
        # shared key cannot serve.
        #
        # Reference first on the OTHER message, so the register holds _M_REF
        # when the sideload leg runs.
        ct_alt, sk_alt = await self._encaps(kem, ek_alt, _M_ALT, what="CHK-KEM-MSG-REF alt")
        # Control of OBS-KEM-SK-CONFIDENTIAL: the shared-key registers return a
        # non-zero key after a register-driven ENCAPS of fixed inputs, so an
        # all-zero read after the vault-sourced ENCAPS is not a dead read path.
        sk_alt_nonzero = int(any(w != 0 for w in sk_alt))
        assert sk_alt_nonzero == 1, (
            "CTRL-MISSING KEM-SK-READBACK: the shared key of the register-driven "
            "ENCAPS read all zero, so OBS-KEM-SK-CONFIDENTIAL cannot tell a "
            "withheld key from a dead read path"
        )
        self.logger.info("CTRL-KEM-SK-READBACK seen: words_nonzero=%d", sk_alt_nonzero)
        await self._zeroize(kem, what="after alt encaps")
        ct_ref, _ = await self._encaps(kem, ek_alt, _M_REF, what="CHK-KEM-MSG-REF ref")
        assert ct_alt != ct_ref, (
            "CHK-KEM-MSG-SIDELOAD FAIL: the two messages produce the same "
            "ciphertext, so the sideload compare below could not tell them apart"
        )
        await self._zeroize(kem, what="after ref encaps")

        await self._sideload(_M_ALT, KM_DEST_ABR_MLKEM_MSG, what="CHK-KEM-MSG-SIDELOAD")
        await kem.wr32(MLKEM_KV_MSG_RD_CTRL, KV_READ_EN)
        ct_km, _ = await self._encaps(kem, ek_alt, None, what="CHK-KEM-MSG-SIDELOAD", read_sk=False)
        sk_km, sk_km_resp = await self._read_sk_logged(kem)
        assert ct_km != ct_ref, (
            "CHK-KEM-MSG-SIDELOAD FAIL: the KV read produced the ciphertext of "
            "the previous message, so MLKEM_MSG still held the earlier value"
        )
        self._same(
            ct_km,
            ct_alt,
            chk="CHK-KEM-MSG-SIDELOAD",
            what="the ciphertext from the KM-sideloaded message",
        )
        self.logger.info(
            "CHK-KEM-MSG-SIDELOAD PASS: the %d-dword message lane delivered the "
            "message -- the %d-word ciphertext equals the direct-register encaps "
            "of the same words",
            KEM_MSG_WORDS,
            KEM_CT_WORDS,
        )

        # The shared key of the vault-sourced ENCAPS is logged, not graded: no
        # spec states the read value or the read response of MLKEM_SHARED_KEY
        # after it (hw/sys/sep/doc/adams_bridge.adoc:156-162).
        nonzero_at = [i for i, w in enumerate(sk_km) if w]
        self.logger.info(
            "OBS-KEM-SK-CONFIDENTIAL LOG words_zero=%d nonzero_at=%s words_sha=%s resp=[%s]",
            int(not nonzero_at),
            nonzero_at,
            word_digest(sk_km),
            ",".join(sk_km_resp),
        )

        await self._kv_entry_info(kem)

        # --- CHK-KEM-SK-WRITEBACK: kv_write, and its negative control ---------
        # Nothing has armed the write lane yet, so the sideload block's
        # KEY_VALID is clear and the firmware must refuse to consume.
        rc, _ = await self.km.abr_sk_transfer(dest=_SK_DEST)
        assert rc == KM_RC_FAILURE, (
            f"CHK-KEM-SK-WRITEBACK FAIL: CMD_ABR_SK_TRANSFER returned rc={rc} with "
            "no shared key posted; the accept below would then prove nothing"
        )
        self.logger.info(
            "CHK-KEM-SK-WRITEBACK PASS (refuse): with KEY_VALID clear the shared-key "
            "consume is rejected rc=%d",
            rc,
        )

        await self._zeroize(kem, what="before writeback encaps")
        await kem.wr32(MLKEM_KV_SK_WR_CTRL, KV_WRITE_EN)
        ct_wb, _ = await self._encaps(kem, ek_alt, _M_ALT, what="CHK-KEM-SK-WRITEBACK")
        self._same(
            ct_wb,
            ct_alt,
            chk="CHK-KEM-SK-WRITEBACK",
            what="the ciphertext of the writeback encaps",
        )
        # The firmware announces the posted key before anything asks for it: the
        # shim pulses IRQ_STATUS.key_valid on the final writeback dword, the
        # wrapper gates that onto mlkem_sharedkey_irq_o, and the KM ISR posts an
        # unsolicited frame. This is the only host-side view of that path, and
        # it has to be consumed before the command response can be read.
        notify = await self.km.recv_unsolicited(KM_RESP_ABR_SHARED_KEY_READY)
        self.logger.info(
            "CHK-KEM-SK-NOTIFY PASS: the writeback raised the shared-key "
            "interrupt and the KM posted RESP_ABR_SHARED_KEY_READY (frame=%s)",
            [hex(w) for w in notify],
        )

        rc, arg = await self.km.abr_sk_transfer(dest=_SK_DEST)
        assert rc == KM_RC_SUCCESS, (
            f"CHK-KEM-SK-WRITEBACK FAIL: the engine posted a shared key over "
            f"kv_write but CMD_ABR_SK_TRANSFER returned rc={rc}; either the "
            "writeback never reached the sideload CSR or KEY_VALID was not set"
        )
        assert (arg & 0xFF) != 0, (
            f"CHK-KEM-SK-WRITEBACK FAIL: the consume succeeded with a zero key "
            f"handle (RETURN_ARG 0x{arg:08x})"
        )
        self.logger.info(
            "CHK-KEM-SK-WRITEBACK PASS: the kv_write lane landed the %d-dword shared "
            "key in the sideload CSR and latched KEY_VALID -- the KM consumed it "
            "into KPV handle 0x%02x",
            KEM_K_WORDS,
            arg & 0xFF,
        )

        # --- CHK-KEM-SK-VALUE: the posted words are the engine's shared key ---
        # MLKEM_SHARED_KEY.KEY[i] must hold the engine's own MLKEM_SHARED_KEY
        # word i (hw/sys/sep/doc/adams_bridge.adoc). The writeback ENCAPS ran on the same
        # (ek, m) as the register-driven ENCAPS that read sk_alt back
        # (CHK-KEM-SK-WRITEBACK compared the ciphertexts), so sk_alt is the
        # expected key. The KM moves KEY[0..7] word for word into the KPV
        # handle, and AES encrypts under it.
        sk_handle = arg & 0xFF
        assert sk_alt != sk_alt[::-1], (
            "test construction error: the reference shared key is a dword "
            "palindrome, so the compare below could not detect a reversal"
        )
        golden_sk = aes256_ecb_encrypt_words(list(sk_alt), list(_SK_AES_PT))
        golden_rev = aes256_ecb_encrypt_words(list(sk_alt[::-1]), list(_SK_AES_PT))
        assert golden_sk != golden_rev, (
            "test construction error: the shared key and its dword reversal "
            "encrypt the plaintext identically"
        )
        rc, xarg = await self.km.key_transfer(handle=sk_handle, dest=KM_DEST_AES)
        assert rc == KM_RC_SUCCESS, (
            f"CHK-KEM-SK-VALUE FAIL: CMD_KEY_TRANSFER of shared-key handle "
            f"0x{sk_handle:02x} to AES returned rc={rc}"
        )
        assert (xarg & 0xFF) == sk_handle and ((xarg >> 8) & 0xFF) == KM_DEST_AES, (
            f"CHK-KEM-SK-VALUE FAIL: RETURN_ARG 0x{xarg:08x} does not echo handle "
            f"0x{sk_handle:02x} and dest 0x{KM_DEST_AES:02x}"
        )
        await self.aes.configure_ecb_enc_256(sideload=True)
        await self.aes.trigger_prng_reseed()
        ct_sk = await self.aes.run_ecb_block(list(_SK_AES_PT))
        assert ct_sk == golden_sk, (
            "CHK-KEM-SK-VALUE FAIL: AES under the written-back shared key is not "
            "AES-256 of the engine's MLKEM_SHARED_KEY words"
            + (" (it is the golden of the dword-reversed key)" if ct_sk == golden_rev else "")
            + f":\n  ct     ={[hex(w) for w in ct_sk]}\n"
            f"  golden ={[hex(w) for w in golden_sk]}"
        )
        self.logger.info(
            "CHK-KEM-SK-VALUE PASS: AES-256 under the written-back shared key == golden "
            "keyed with the engine's MLKEM_SHARED_KEY words (ct[0]=0x%08x, "
            "sk_sha=%s); the dword-reversed key's golden ct[0]=0x%08x differs",
            ct_sk[0],
            word_digest(sk_alt),
            golden_rev[0],
        )

        await self._rearm_leg(kem, ek_alt, ct_alt, rearm_q)

        await self.stop_fifo_drain()
        await self.check_entropy_alerts_zero()
        assert self.drbg_sb.report()
        self.logger.info("INFO-ENTROPY-CLEAN entropy alerts clear, DRBG scoreboard reports pass")

    async def _rearm_leg(self, kem, ek: list[int], ct_ref: list[int], q: int) -> None:
        """CHK-KEM-SK-REARM: a later delivery gives exactly one more notification.

        hw/ip/key_manager/doc/firmware.adoc, "Adams Bridge ML-KEM Shared Key":
        the interrupt status is sticky and cleared by write-one-to-clear, so a
        later delivery re-arms the interrupt and the main loop sends
        RESP_ABR_SHARED_KEY_READY when it sees the pending flag. "Main Event
        Loop": commands execute in receive order and the loop sends the frame
        after it services them. The position of the frame among the q
        responses is logged and not graded.

        Control: the first notification of CHK-KEM-SK-NOTIFY in this leaf,
        from the same writeback path on the same inputs.
        """
        chk = "CHK-KEM-SK-REARM"
        # Every frame between the first capture and here was a RESP_CMD
        # matched by the mailbox driver, which raises on any other frame. With
        # the outbound FIFO empty now, the 0x56 count since the first capture
        # is 0 before the second delivery.
        status = await self.km.read_status()
        assert status & (1 << KM_STATUS_OUTBOUND_EMPTY), (
            f"{chk} FAIL: the outbound FIFO holds an unread frame before the second "
            f"delivery (STATUS=0x{status:08x})"
        )

        await self._zeroize(kem, what="before re-arm encaps")
        await kem.wr32(MLKEM_KV_SK_WR_CTRL, KV_WRITE_EN)
        ct_rearm, _ = await self._encaps(kem, ek, _M_ALT, what=chk)
        t_valid = get_sim_time("ns")
        # The second delivery is the same writeback on the same inputs as the
        # first; the equal ciphertext shows the ENCAPS ran.
        self._same(ct_rearm, ct_ref, chk=chk, what="the ciphertext of the re-arm encaps")

        # The q frames go in before the host reads anything. Each CMD_HW_VER
        # frame is one header word, so q <= 3 fits the inbound FIFO.
        pending = {}
        for _ in range(q):
            seq = await self.km.send_command(KM_CMD_HW_VER, [])
            pending[seq] = True
        queued_resp = 0
        notify = 0
        order: list[str] = []
        t_notify = None

        def classify(words: list[int]) -> None:
            nonlocal queued_resp, notify, t_notify
            resp_id = (words[0] >> 8) & 0xFF
            if resp_id == KM_RESP_ABR_SHARED_KEY_READY:
                notify += 1
                order.append("0x56")
                if t_notify is None:
                    t_notify = get_sim_time("ns")
                return
            assert resp_id == KM_RESP_CMD and len(words) >= 3, (
                f"{chk} FAIL: unexpected frame resp_id=0x{resp_id:02x} in the re-arm leg "
                f"(frame={[hex(w) for w in words]})"
            )
            echo_seq = words[1] & 0xFF
            echo_id = words[2] & 0xFF
            assert echo_id == KM_CMD_HW_VER and pending.pop(echo_seq, False), (
                f"{chk} FAIL: RESP_CMD for cmd 0x{echo_id:02x} seq {echo_seq} does not "
                f"answer an outstanding CMD_HW_VER (outstanding seqs {sorted(pending)})"
            )
            queued_resp += 1
            order.append(f"hw_ver_seq{echo_seq}")

        # Read until the q responses and the second notification are in. The
        # frame budget fails a KM that keeps sending frames.
        for _ in range(q + 1 + _REARM_MAX_Q + 4):
            if not pending and notify >= 1:
                break
            try:
                words = await self.km.recv_frame(timeout=_REARM_FRAME_POLLS)
            except AssertionError as exc:
                raise AssertionError(
                    f"{chk} FAIL: q={q} notify_after_rearm={notify} queued_resp={queued_resp} "
                    f"after {_REARM_FRAME_POLLS} polls with no further frame ({exc}); a KM "
                    "that does not re-arm sends no second notification"
                ) from exc
            classify(words)
        assert not pending and notify >= 1, (
            f"{chk} FAIL: q={q} notify_after_rearm={notify} queued_resp={queued_resp} "
            f"after the frame budget (order={order})"
        )

        # Quiet window: a KM that sends one frame per interrupt edge or per
        # queued frame sends a second notification here. The window lasts at
        # least _REARM_QUIET_MIN_POLLS polls, and at least _REARM_QUIET_LAT_X
        # times the time from the ENCAPS readback to the notification.
        latency_ns = t_notify - t_valid
        t_end = get_sim_time("ns") + _REARM_QUIET_LAT_X * latency_ns
        polls = 0
        while polls < _REARM_QUIET_MIN_POLLS or get_sim_time("ns") < t_end:
            status = await self.km.read_status()
            if not (status & (1 << KM_STATUS_OUTBOUND_EMPTY)):
                classify(await self.km.recv_frame(timeout=_REARM_FRAME_POLLS))
            polls += 1
            await ClockCycles(cocotb.top.clk_i, _REARM_QUIET_GAP)
        self.logger.info(
            "INFO-KEM-SK-REARM frame order (logged, not graded): %s; notification latency "
            "%.0f ns after the ENCAPS readback; quiet window %d polls",
            order,
            latency_ns,
            polls,
        )
        assert notify == 1, (
            f"{chk} FAIL: q={q} notify_after_rearm={notify}, expected exactly 1 "
            f"RESP_ABR_SHARED_KEY_READY for the second delivery (order={order})"
        )
        assert queued_resp == q, (
            f"{chk} FAIL: q={q} queued_resp={queued_resp}, a queued CMD_HW_VER response is lost"
        )

        # The consume after the re-arm. A late notification after the window
        # fails here too: the driver requires a RESP_CMD.
        rc, arg = await self.km.abr_sk_transfer(dest=_SK_DEST)
        assert rc == KM_RC_SUCCESS and (arg & 0xFF) != 0, (
            f"{chk} FAIL: CMD_ABR_SK_TRANSFER after the second delivery returned rc={rc} "
            f"RETURN_ARG=0x{arg:08x}, expected rc=0 and a non-zero handle"
        )
        self.logger.info(
            "%s PASS: q=%d notify_after_rearm=%d queued_resp=%d sk_code=%d handle=0x%02x",
            chk,
            q,
            notify,
            queued_resp,
            rc,
            arg & 0xFF,
        )
