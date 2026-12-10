# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The AXI Extension port serves its window for the LSU and the System Interface; the eFuse shim window stays off it.

Contract (``hw/sys/sep/doc/fabric.adoc``, "Top Level AXI4" and "Fabric
Topology", local fabric; ``hw/sys/sep/doc/memory_map.adoc``, "External Window
Reference Model" and the SEP External row of the address map;
``doc/trm/src/memory_map.adoc``, "Decode Response Codes";
``hw/sys/sep/doc/port_table.adoc``):

* The extension port serves ``0x2000_0000`` to ``0x3FFF_FFFF`` except the first
  ``EFUSE_SHIM_SIZE`` bytes (default ``0x4``), for the LSU and for the System
  Interface (SI). The shim window goes to the eFuse controller, not to the port.
* The SI may issue bursts.
* The SEP External row answers "Adopter-defined": the adopter's implementation
  answers. A request that leaves on the port gets the response code and read
  data that the port returns, beat for beat. The bench responder
  (``+sep_ext_port_responder``) answers each access with a seeded reply, OKAY or
  SLVERR with seeded read data. It never answers DECERR, so a DECERR at the
  initiator is a response that the fabric makes.
* A burst that the inbound filter refuses answers DECERR and never reaches the
  local crossbar (``hw/ip/axi_filter/doc/index.adoc``, "Blocked Transactions").

Checks:

* CHK-EXT-REPLY: the initiator receives the seeded port reply. For each LSU and
  SI single beat, the response code is the seeded code and the read data is
  the seeded word on the issued byte lanes. For the admitted SI bursts, the B
  code is the seeded code, and each of the eight R beats carries its seeded
  RRESP and RDATA. A fabric that forwards the request and answers with a
  response of its own fails.
* CTRL-EXT-RSP-DRIVE (bench control): each port reply beat carries the code and
  word the leaf set on the responder. The bench drives that net, so the DUT
  cannot fail it; it runs before CHK-EXT-REPLY. Each single beat and each
  admitted burst logs one ``CTRL-EXT-RSP-DRIVE seen`` line with the code set
  and the code seen (and, for reads, the word set and the word seen).
* CHK-EXT-REACH: each SI single beat shows one PR-XEXT handshake with the issued
  address.
* CHK-EXT-PORT: each LSU and SI single beat leaves on PR-EXT once, with the
  issued address, AxSIZE, AxLEN 0, strobe and write data, and the port returns
  exactly one known reply beat (PR-EXT B or R) before the initiator's
  response. A fabric that drops the request, forwards it twice or answers
  before the port fails.
* CHK-EXT-SHIM: the first and last byte of the shim window give no PR-EXT
  capture for either initiator and direction. Control: the first word above the
  shim gives a capture in the same leaf. The shim responses are logged only.
* CHK-EXT-SHIM-BYTE: after fuse sense, the LSU and then the SI write one byte
  to a seeded lane of the shim word, each between two LSU word reads of that
  word. The read after equals the read before with only that lane replaced by
  the written byte, and no access of the leg leaves on PR-EXT
  (``hw/sys/sep/doc/memory_map.adoc:160-165``: the shim window is forwarded
  unchanged to the SHIM). The written byte always differs from the byte it
  replaces, so the change is the positive probe. The two lanes differ, so the
  word after both legs is not the SHIM reset value. The response codes are
  logged only (``OBS-EXT-SHIM-BYTE-RESP``).
* CHK-EXT-SHIM-BURST: an SI INCR read burst and then an SI INCR write burst,
  AxSIZE 3 and seeded AxLEN 1 to 3, at the shim window base through the
  ``allow_burst`` entry (``doc/integrator/src/smu-sep.adoc:234-236``: SEP
  routes a burst on its first address, so its later beats go to the SHIM).
  Each burst shows one PR-XEXT handshake at the issued address (it passed the
  filter into the local crossbar) and no PR-EXT request or reply beat. The
  read returns AxLEN + 1 R beats, and the low word of beat 0 equals the shim
  word of the last LSU read. Every beat of the write carries the SHIM reset
  value (RDL ``EFUSE_BANK_INIT_TIME.init_time`` reset) in its low word, and the
  LSU read after it returns that reset value while the read before did not.
  The response codes and the later read beats are logged only
  (``OBS-EXT-SHIM-BURST-RESP``): a burst to a register region may answer its
  later beats with errors or alias (``hw/sys/sep/doc/memory_map.adoc:97-100``).
* CHK-EXT-BURST: an SI INCR write burst (AxLEN 3) and read burst (AxLEN 7)
  through an entry with ``allow_burst`` 1 reach PR-XEXT and PR-EXT with the
  issued AxLEN, AxSIZE and write beats, and the port returns one B, or eight R
  beats with RLAST on the eighth, before the initiator response. With the entry disabled each burst answers DECERR on
  every beat with PR-XEXT and PR-EXT silent: the fabric DECERR, which the port
  never gives.

Order: the leaf runs every leg twice with the same draws. Pass 1 runs with
the FCOV window closed, and every check grades it. Pass 2 runs the same legs
inside the owner window and is graded again. So each owned bin samples only
after the same leg already passed its checks in this run.

Run mode: no_cpu, ``lsu_stub_all_live``, real PROD fuse sense (the inbound filter
is active), ``+sep_ext_port_responder``. RAND-REP: the seed draws the middle
word, the AxSIZE of each single beat, the write data, the burst page offsets
and the port replies. For each initiator and direction the three single beats
carry OKAY, SLVERR and one seeded code, in seeded order, so each seed gives
both codes in both directions. The burst B code and the code and word of each
burst R beat are seeded. The seed also draws the lane and the byte change of
each shim byte write and the AxLEN of each shim burst. The initiators,
directions, address classes and both shim legs are fixed loops.
"""

from __future__ import annotations

import cocotb
import pyuvm
from env.sep_axi_agent import SepAxiOp
from env.sep_fabric_common import RESP_DECERR, RESP_NAME, RESP_OKAY, RESP_SLVERR
from env.sep_fabric_tap import start_taps, stop_taps
from env.sep_fcov_gate import close_graded_window, fcov_present, open_graded_window
from env.sep_filter_model import FilterEntry
from env.sep_lcc_golden import LC_PROD, LCC_FEAT_CTRL, feat_ctrl_expected
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_resp_handshake, take_handshake
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank

TEST = "sep_fabric_extension_port_window_test"

AXI_BURST_INCR = 1

EXT_BASE = sym("SEP_EXTERNAL_REG_MAP_BASE_ADDR")
EXT_END = EXT_BASE + sym("SEP_EXTERNAL_REG_MAP_SIZE") - 1
EFUSE_SHIM_SIZE = sym("SEP_EXTERNAL_EFUSE_SHIM_CTRL_REG_MAP_SIZE")
SHIM_LAST = EXT_BASE + EFUSE_SHIM_SIZE - 1
FIRST_ABOVE_SHIM = EXT_BASE + EFUSE_SHIM_SIZE
LAST_WORD = EXT_END + 1 - 8
MID_LO, MID_HI = EXT_BASE + 8, EXT_END - 8
# Reset bytes of the shim register (EFUSE_BANK_INIT_TIME): byte 0 and byte 3.
_SHIM_RESET = sym("EFUSE_SHIM_CTRL_EFUSE_BANK_INIT_TIME_REG_DEFAULT")
SHIM_RESET_BYTE = {EXT_BASE: _SHIM_RESET & 0xFF, SHIM_LAST: (_SHIM_RESET >> 24) & 0xFF}
# One write beat of a shim burst: the SHIM reset value in the low word.
SHIM_RESET_BEAT = _SHIM_RESET & 0xFFFF_FFFF
WORD32 = 0xFFFF_FFFF
BURST_PAGE = EXT_BASE + 0x1000
PAGE = 0x1000
# SI requests are non-secure data accesses; the entry takes allow_ns = AxPROT[1].
SI_PROT = 0b010
BUS_BYTES = 8
WORD_MASK = (1 << 64) - 1
# The codes the bench responder answers; DECERR stays the fabric's own.
PORT_CODES = (RESP_OKAY, RESP_SLVERR)

# Pinned PROD image: DBG_1 bit 0 clear in both disable vectors, SEC_DIS 0.
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0E
_SYS_DIS = 0x00FF_00FF_00FF_00FE
_MAX_SENSE_CYCLES = 20_000


class _Csr(SepAxiRegDriver):
    _DRIVER_TAG = "EXTWIN"


def _strb(addr: int, size: int) -> int:
    n = 1 << size
    return ((1 << n) - 1) << (addr % BUS_BYTES)


def _lane_data(addr: int, size: int, data: int) -> int:
    """The issued write data placed on its byte lanes of the 64-bit bus."""
    return (data & ((1 << (8 << size)) - 1)) << (8 * (addr % BUS_BYTES))


def _lane_word(addr: int, size: int, word: int) -> int:
    """The bytes of a 64-bit read beat that a read of ``size`` at ``addr`` returns."""
    return (word >> (8 * (addr % BUS_BYTES))) & ((1 << (8 << size)) - 1)


def _program(op: SepAxiOp, codes: tuple[int, ...], words: tuple[int, ...] = ()) -> None:
    """Set the reply of the bench responder for the next access of ``op``.

    A write takes ``codes[0]`` as its B code. R beat k of a read takes
    ``codes[k]`` and ``words[k]``.
    """
    top = cocotb.top
    if op is SepAxiOp.WRITE:
        top.ext_port_rsp_bresp_i.value = codes[0]
        return
    top.ext_port_rsp_rresp_i.value = sum(c << (2 * k) for k, c in enumerate(codes))
    top.ext_port_rsp_rdata_i.value = sum(w << (64 * k) for k, w in enumerate(words))


@pyuvm.test()
class sep_fabric_extension_port_window_test(sep_base_test):
    """LSU and SI reach the extension window; the shim window stays off the port."""

    required_evidence = (
        "CHK-EXT-REPLY",
        "CHK-EXT-REACH",
        "CHK-EXT-PORT",
        "CHK-EXT-SHIM",
        "CHK-EXT-BURST",
        "CHK-EXT-SHIM-BYTE",
        "CHK-EXT-SHIM-BURST",
    )

    async def _access(
        self,
        init: str,
        op: SepAxiOp,
        addr: int,
        size: int,
        *,
        data: int = 0,
        nbeats: int = 1,
    ) -> SepAxiAccessSeq:
        # The caller grades the response code of every access.
        kw: dict = {}
        if op is SepAxiOp.READ:
            kw["allow_ungraded_read_resp"] = True
        else:
            kw["allow_unverified_write_resp"] = True
        if nbeats > 1:
            kw["burst"] = AXI_BURST_INCR
        seq = SepAxiAccessSeq(
            f"extwin_{init.lower()}_{op.value}",
            op=op,
            addr=addr,
            wdata=data,
            length=(1 << size) * nbeats,
            size=size,
            prot=SI_PROT if init == "SI" else None,
            **kw,
        )
        if init == "SI":
            await self.start_ext_seq(seq)
            return seq
        # The s_axi monitor fails an unannounced DECERR beat. Each probe
        # announces one and returns the credit when its beat carries another
        # code, so the caller's check reports a wrong code.
        self.env.axi_monitor.arm_expected_decerr(1)
        await self.start_seq(seq)
        if seq.resp_code != RESP_DECERR:
            self.env.axi_monitor.release_expected_decerr(1)
        return seq

    async def _timed(self, init: str, op: SepAxiOp, *args, **kw) -> tuple[SepAxiAccessSeq, int]:
        """One access and the time its initiator port accepted the B or the last R beat."""
        ch = "b" if op is SepAxiOp.WRITE else "r"
        prefix = "m_axi" if init == "SI" else "s_axi"
        hs = cocotb.start_soon(capture_resp_handshake(ch, prefix=prefix))
        seq = await self._access(init, op, *args, **kw)
        t = take_handshake(hs)
        assert t is not None, (
            f"CHK-EXT-PORT FAIL: init={init} dir={ch}: no response handshake seen on {prefix}"
        )
        return seq, t

    def _mark(self) -> dict[str, int]:
        return {n: t.mark() for n, t in self.taps.items()}

    def _since(self, m: dict[str, int], tap: str, ch: str | None = None):
        return self.taps[tap].since(m[tap], ch)

    async def _single(
        self,
        init: str,
        op: SepAxiOp,
        cls: str,
        addr: int,
        size: int,
        data: int,
        code: int,
        word: int,
    ) -> dict:
        _program(op, (code,), (word,))
        m = self._mark()
        seq, t_init = await self._timed(init, op, addr, size, data=data)
        ch = "aw" if op is SepAxiOp.WRITE else "ar"
        return {
            "init": init,
            "op": op,
            "cls": cls,
            "addr": addr,
            "size": size,
            "data": data,
            "code": code,
            "word": word,
            "resp": seq.resp_code,
            "rdata": seq.rdata,
            "resp_list": seq.resp_list,
            "xext": [b.addr for b in self._since(m, "PR-XEXT", ch)],
            "ext": self._since(m, "PR-EXT", ch),
            "ext_w": self._since(m, "PR-EXT", "w"),
            "ext_all": self._since(m, "PR-EXT"),
            "reply": self._since(m, "PR-EXT-RSP", "b" if op is SepAxiOp.WRITE else "r"),
            "t_init": t_init,
        }

    def _check_reply(self, c: dict) -> None:
        d = "W" if c["op"] is SepAxiOp.WRITE else "R"
        tag = f"init={c['init']} dir={d} class={c['cls']} issued=0x{c['addr']:08x}"
        assert c["resp"] == c["code"], (
            f"CHK-EXT-REPLY FAIL: {tag} init_resp={RESP_NAME.get(c['resp'], c['resp'])}, "
            f"expected {RESP_NAME[c['code']]}, the seeded port reply"
        )
        want = "na"
        got = "na"
        if c["op"] is SepAxiOp.READ:
            exp = _lane_word(c["addr"], c["size"], c["word"])
            assert c["rdata"] == exp, (
                f"CHK-EXT-REPLY FAIL: {tag} size={c['size']} init_rdata=0x{c['rdata']:x}, "
                f"expected 0x{exp:x}, the seeded port word 0x{c['word']:016x} on the issued lanes"
            )
            want, got = f"0x{exp:x}", f"0x{c['rdata']:x}"
        self.logger.info(
            "CHK-EXT-REPLY PASS: init=%s dir=%s class=%s issued=0x%08X size=%d port_reply=%s "
            "init_resp=%s want_rdata=%s init_rdata=%s",
            c["init"],
            d,
            c["cls"],
            c["addr"],
            c["size"],
            RESP_NAME[c["code"]],
            RESP_NAME.get(c["resp"], c["resp"]),
            want,
            got,
        )

    def _check_port(self, c: dict) -> None:
        d = "W" if c["op"] is SepAxiOp.WRITE else "R"
        tag = f"init={c['init']} dir={d} class={c['cls']} issued=0x{c['addr']:08x}"
        assert len(c["ext"]) == 1, (
            f"CHK-EXT-PORT FAIL: {tag} PR-EXT {d} captures={len(c['ext'])}, expected 1: "
            + "; ".join(b.fmt() for b in c["ext_all"])
        )
        b = c["ext"][0]
        assert not b.has_unknown(), f"CHK-EXT-PORT FAIL: {tag} X/Z on PR-EXT: {b.fmt()}"
        assert b.addr == c["addr"] and b.size == c["size"] and b.len == 0, (
            f"CHK-EXT-PORT FAIL: {tag} PR-EXT {b.fmt()}; expected addr=0x{c['addr']:x} "
            f"size={c['size']} len=0"
        )
        # Exactly one reply beat on the port, before the initiator's response.
        # The beat's code and word are the bench responder's own output, so
        # that comparison is a bench control (CTRL-EXT-RSP-DRIVE), not a DUT check.
        rep = c["reply"]
        assert len(rep) == 1, (
            f"CHK-EXT-PORT FAIL: {tag} PR-EXT reply beats={len(rep)}, expected 1: "
            + "; ".join(r.fmt() for r in rep)
        )
        r = rep[0]
        want_word = c["word"] if c["op"] is SepAxiOp.READ else None
        assert not r.has_unknown() and r.t_ps < c["t_init"], (
            f"CHK-EXT-PORT FAIL: {tag} port reply {r.fmt()} t_port={r.t_ps}ps "
            f"t_init={c['t_init']}ps; expected one known reply beat before the initiator response"
        )
        assert r.resp == c["code"] and (want_word is None or r.data == want_word), (
            f"CTRL-EXT-RSP-DRIVE FAIL: {tag} port reply {r.fmt()}; the responder was set to "
            f"resp={RESP_NAME[c['code']]}" + ("" if want_word is None else f" data=0x{want_word:x}")
        )
        self.logger.info(
            "CTRL-EXT-RSP-DRIVE seen: %s code_set=%s code_seen=%s data_set=%s data_seen=%s",
            tag,
            RESP_NAME[c["code"]],
            RESP_NAME.get(r.resp, r.resp),
            "na" if want_word is None else f"0x{want_word:016x}",
            "na" if want_word is None else f"0x{r.data:016x}",
        )
        strb = _strb(c["addr"], c["size"])
        data_ok = "na"
        seen_strb = "na"
        if c["op"] is SepAxiOp.WRITE:
            assert len(c["ext_w"]) == 1, (
                f"CHK-EXT-PORT FAIL: {tag} PR-EXT W beats={len(c['ext_w'])}, expected 1"
            )
            w = c["ext_w"][0]
            assert not w.has_unknown(), f"CHK-EXT-PORT FAIL: {tag} X/Z on PR-EXT W: {w.fmt()}"
            lanes = 0
            for i in range(BUS_BYTES):
                if (strb >> i) & 1:
                    lanes |= 0xFF << (8 * i)
            want = _lane_data(c["addr"], c["size"], c["data"])
            ok = w.strb == strb and (w.data & lanes) == want and w.last == 1
            assert ok, (
                f"CHK-EXT-PORT FAIL: {tag} PR-EXT W strb=0x{w.strb:02x} data=0x{w.data:016x} "
                f"last={w.last}; expected strb=0x{strb:02x} data_on_lanes=0x{want:016x} last=1"
            )
            data_ok = str(int(ok))
            seen_strb = f"0x{w.strb:02x}"
        self.logger.info(
            "CHK-EXT-PORT PASS: init=%s dir=%s issued=0x%08X seen=0x%08X size=%d len=0 strb=%s "
            "data_ok=%s port_resp=%s port_rdata=%s t_port=%dps t_init=%dps",
            c["init"],
            d,
            c["addr"],
            b.addr,
            b.size,
            seen_strb,
            data_ok,
            RESP_NAME.get(r.resp, r.resp),
            "na" if want_word is None else f"0x{r.data:016x}",
            r.t_ps,
            c["t_init"],
        )

    def _check_reach(self, c: dict) -> None:
        d = "W" if c["op"] is SepAxiOp.WRITE else "R"
        tag = f"dir={d} class={c['cls']} issued=0x{c['addr']:08x}"
        assert c["xext"] == [c["addr"]], (
            f"CHK-EXT-REACH FAIL: {tag} PR-XEXT {d} handshakes "
            f"{[('X' if a is None else hex(a)) for a in c['xext']]}, expected exactly [0x{c['addr']:x}]"
        )
        self.logger.info(
            "CHK-EXT-REACH PASS: dir=%s class=%s issued=0x%08X xbar_seen=0x%08X",
            d,
            c["cls"],
            c["addr"],
            c["xext"][0],
        )

    async def _bring_up(self) -> None:
        image = self.select_efuse_image(
            lc_raw=LC_PROD, fixed={"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS}
        )
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        golden = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, sec_dis=0)
        feat = await self.csr._rd(LCC_FEAT_CTRL) | (await self.csr._rd(LCC_FEAT_CTRL + 4) << 32)
        self.logger.info(
            "CTRL-EXT-FILTER-ACTIVE LOG: feat_ctrl=0x%016x golden=0x%016x sep_dbg=%d fcov=%d",
            feat,
            golden,
            feat & 1,
            int(fcov_present()),
        )
        assert feat == golden and (golden & 1) == 0, (
            f"CTRL-EXT-FILTER-ACTIVE FAIL: feat_ctrl=0x{feat:016x} golden=0x{golden:016x}; "
            "the bring-up does not leave the inbound filter active"
        )

    def _check_responder(self) -> None:
        on = self.rd_known(cocotb.top.ext_port_rsp_on_o)
        self.logger.info("CTRL-EXT-RESPONDER LOG: on=%d", on)
        assert on == 1, (
            "CTRL-EXT-RESPONDER FAIL: the bench responder of the extension port is off; the "
            "leaf runs with +sep_ext_port_responder"
        )

    async def _bounded(self, chk: str, what: str, coro):
        """Await one access of a shim leg; a missing response is a FAIL of ``chk``."""
        try:
            return await coro
        except AssertionError:
            raise
        except Exception as exc:
            raise AssertionError(
                f"{chk} FAIL: {what}: no response within the bound ({exc})"
            ) from exc

    def _ext_silent_since(self, m: dict[str, int]) -> tuple[list, list]:
        return self._since(m, "PR-EXT"), self._since(m, "PR-EXT-RSP")

    async def _shim_byte_leg(self, init: str, lane: int, delta: int) -> dict:
        """LSU word read, one-byte write by ``init`` at ``lane``, LSU word read."""
        tag = f"init={init} lane={lane}"
        m = self._mark()
        pre = await self._bounded(
            "CHK-EXT-SHIM-BYTE",
            f"{tag} read before",
            self._access("LSU", SepAxiOp.READ, EXT_BASE, 2),
        )
        pre_word = pre.rdata & WORD32
        byte = ((pre_word >> (8 * lane)) & 0xFF) ^ delta
        wr = await self._bounded(
            "CHK-EXT-SHIM-BYTE",
            f"{tag} byte write",
            self._access(init, SepAxiOp.WRITE, EXT_BASE + lane, 0, data=byte),
        )
        post = await self._bounded(
            "CHK-EXT-SHIM-BYTE",
            f"{tag} read after",
            self._access("LSU", SepAxiOp.READ, EXT_BASE, 2),
        )
        ext, ext_rsp = self._ext_silent_since(m)
        c = {
            "init": init,
            "lane": lane,
            "byte": byte,
            "pre": pre_word,
            "post": post.rdata & WORD32,
            "ext": ext,
            "ext_rsp": ext_rsp,
        }
        # No spec states the SHIM response code of an owned register.
        self.logger.info(
            "OBS-EXT-SHIM-BYTE-RESP: init=%s lane=%d pre_resp=%s wr_resp=%s post_resp=%s",
            init,
            lane,
            RESP_NAME.get(pre.resp_code, pre.resp_code),
            RESP_NAME.get(wr.resp_code, wr.resp_code),
            RESP_NAME.get(post.resp_code, post.resp_code),
        )
        return c

    def _check_shim_byte(self, c: dict) -> None:
        lane = c["lane"]
        tag = f"init={c['init']} lane={lane}"
        old_byte = (c["pre"] >> (8 * lane)) & 0xFF
        assert not c["ext"] and not c["ext_rsp"], (
            f"CHK-EXT-SHIM-BYTE FAIL: {tag} shim leg left on PR-EXT: "
            + "; ".join(b.fmt() for b in c["ext"] + c["ext_rsp"])
        )
        # memory_map.adoc:160-165: the shim window is forwarded unchanged, so
        # only the written lane changes and it takes the written byte.
        want = (c["pre"] & ~(0xFF << (8 * lane)) & WORD32) | (c["byte"] << (8 * lane))
        assert c["byte"] != old_byte and c["post"] == want, (
            f"CHK-EXT-SHIM-BYTE FAIL: {tag} before=0x{c['pre']:08x} wrote=0x{c['byte']:02x} "
            f"after=0x{c['post']:08x}, expected 0x{want:08x} (only lane {lane} changed)"
        )
        self.logger.info(
            "CHK-EXT-SHIM-BYTE PASS: init=%s lane=%d before=0x%08x old_byte=0x%02x "
            "wrote=0x%02x want=0x%08x after=0x%08x ext_seen=%d",
            c["init"],
            lane,
            c["pre"],
            old_byte,
            c["byte"],
            want,
            c["post"],
            len(c["ext"]) + len(c["ext_rsp"]),
        )

    async def _shim_burst(self, op: SepAxiOp, addr: int, axlen: int, data: int = 0) -> dict:
        """One SI INCR burst of AxSIZE 3 at ``addr``; the write adds the LSU read after."""
        d = "W" if op is SepAxiOp.WRITE else "R"
        m = self._mark()
        if op is SepAxiOp.READ:
            self.env.ext_axi_monitor.start_beat_capture()
        seq = await self._bounded(
            "CHK-EXT-SHIM-BURST",
            f"dir={d} len={axlen}",
            self._access("SI", op, addr, 3, data=data, nbeats=axlen + 1),
        )
        beats = self.env.ext_axi_monitor.take_beat_capture() if op is SepAxiOp.READ else []
        ext, ext_rsp = self._ext_silent_since(m)
        c = {
            "op": op,
            "addr": addr,
            "len": axlen,
            "resp": seq.resp_code,
            "rdata": seq.rdata,
            "beats": beats,
            "xext": [b.addr for b in self._since(m, "PR-XEXT", "aw" if d == "W" else "ar")],
            "xext_all": self._since(m, "PR-XEXT"),
            "ext": ext,
            "ext_rsp": ext_rsp,
        }
        if op is SepAxiOp.WRITE:
            after = await self._bounded(
                "CHK-EXT-SHIM-BURST",
                "dir=W read after",
                self._access("LSU", SepAxiOp.READ, EXT_BASE, 2),
            )
            c["after"] = after.rdata & WORD32
        # The later beats of a burst to a register region are not stated
        # (memory_map.adoc:97-100); the SHIM codes are adopter-owned.
        later = []
        if op is SepAxiOp.READ:
            later = [(seq.rdata >> (64 * k)) & WORD_MASK for k in range(1, axlen + 1)]
        self.logger.info(
            "OBS-EXT-SHIM-BURST-RESP: dir=%s len=%d init_resp=%s beats=%s later_words=%s",
            d,
            axlen,
            RESP_NAME.get(seq.resp_code, seq.resp_code),
            ",".join(RESP_NAME.get(r, str(r)) for r in beats) if beats else "na",
            ",".join(f"0x{w:016x}" for w in later) if later else "na",
        )
        return c

    def _check_shim_burst_common(self, c: dict) -> str:
        d = "W" if c["op"] is SepAxiOp.WRITE else "R"
        tag = f"dir={d} len={c['len']} issued=0x{c['addr']:08x}"
        assert not c["ext"] and not c["ext_rsp"], (
            f"CHK-EXT-SHIM-BURST FAIL: {tag} burst left on PR-EXT: "
            + "; ".join(b.fmt() for b in c["ext"] + c["ext_rsp"])
        )
        assert c["xext"] == [c["addr"]] and len(c["xext_all"]) == 1, (
            f"CHK-EXT-SHIM-BURST FAIL: {tag} PR-XEXT "
            f"{[('X' if a is None else hex(a)) for a in c['xext']]} "
            f"(all channels {len(c['xext_all'])}), expected exactly [0x{c['addr']:x}]"
        )
        return tag

    def _check_shim_burst_rd(self, c: dict, word: int) -> None:
        tag = self._check_shim_burst_common(c)
        # An AXI4 read burst returns AxLEN + 1 R beats (hw/sys/sep/doc/fabric.adoc:20,
        # AXI4 fabric). Beat 0 is the first address, the shim register itself.
        got = c["rdata"] & WORD32
        assert len(c["beats"]) == c["len"] + 1 and got == word, (
            f"CHK-EXT-SHIM-BURST FAIL: {tag} R beats={len(c['beats'])} beat0_lo=0x{got:08x}; "
            f"expected {c['len'] + 1} beats and beat0_lo=0x{word:08x}, the shim word of the "
            "last LSU read"
        )
        self.logger.info(
            "CHK-EXT-SHIM-BURST PASS: dir=R len=%d xbar_seen=0x%08X ext_seen=0 beats=%d "
            "want_beat0_lo=0x%08x beat0_lo=0x%08x",
            c["len"],
            c["xext"][0],
            len(c["beats"]),
            word,
            got,
        )

    def _check_shim_burst_wr(self, c: dict, before: int) -> None:
        tag = self._check_shim_burst_common(c)
        # Every beat carries the RDL reset of init_time in its low word.
        assert before != SHIM_RESET_BEAT and c["after"] == SHIM_RESET_BEAT, (
            f"CHK-EXT-SHIM-BURST FAIL: {tag} shim word before=0x{before:08x} "
            f"after=0x{c['after']:08x}; expected after=0x{SHIM_RESET_BEAT:08x} (the written "
            "SHIM reset value) and before != it"
        )
        self.logger.info(
            "CHK-EXT-SHIM-BURST PASS: dir=W len=%d xbar_seen=0x%08X ext_seen=0 "
            "before=0x%08x wrote_lo=0x%08x after=0x%08x",
            c["len"],
            c["xext"][0],
            before,
            SHIM_RESET_BEAT,
            c["after"],
        )

    def _draw(self, rng: SepSeededRng) -> dict:
        """Every draw of the leaf, in a fixed order; later draws are appended."""
        mid_raw = rng.randrange(MID_LO, MID_HI + 1)
        probes: list[tuple[str, SepAxiOp, int, int, int]] = []
        for cls in ("first", "mid", "last"):
            for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                if cls == "first":
                    size = rng.randrange(0, 3)
                    addr = FIRST_ABOVE_SHIM
                elif cls == "mid":
                    size = rng.randrange(0, 4)
                    addr = mid_raw & ~((1 << size) - 1)
                else:
                    size = rng.randrange(0, 4)
                    addr = LAST_WORD
                data = rng.getrandbits(8 << size) if op is SepAxiOp.WRITE else 0
                probes.append((cls, op, addr, size, data))
        wr_off = rng.randrange(0, (PAGE - 4 * BUS_BYTES) // BUS_BYTES + 1) * BUS_BYTES
        rd_off = rng.randrange(0, (PAGE - 8 * BUS_BYTES) // BUS_BYTES + 1) * BUS_BYTES
        wr_burst_addr, rd_burst_addr = BURST_PAGE + wr_off, BURST_PAGE + rd_off
        wr_burst_data = rng.getrandbits(4 * 64)
        # Port replies: for each initiator and direction, the three single
        # beats carry OKAY, SLVERR and one seeded code, in seeded order.
        replies: dict[tuple[str, SepAxiOp, str], tuple[int, int]] = {}
        for init in ("SI", "LSU"):
            for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                codes = [RESP_OKAY, RESP_SLVERR, rng.choice(PORT_CODES)]
                rng.shuffle(codes)
                for cls, code in zip(("first", "mid", "last"), codes):
                    word = rng.getrandbits(64) if op is SepAxiOp.READ else 0
                    replies[(init, op, cls)] = (code, word)
        wb_code = rng.choice(PORT_CODES)
        rb_codes = tuple(rng.choice(PORT_CODES) for _ in range(8))
        rb_words = tuple(rng.getrandbits(64) for _ in range(8))
        # Shim legs: the SI lane differs from the LSU lane, and each byte
        # change is non-zero, so the word after both legs is not the reset.
        lane_lsu = rng.randrange(0, 4)
        lane_si = (lane_lsu + 1 + rng.randrange(0, 3)) % 4
        delta_lsu = rng.randrange(1, 256)
        delta_si = rng.randrange(1, 256)
        shim_rd_len = rng.randrange(1, 4)
        shim_wr_len = rng.randrange(1, 4)
        self.logger.info(
            "DRAW LOG: mid_raw=0x%08x probes=%s wr_burst=0x%08x rd_burst=0x%08x",
            mid_raw,
            [f"{c}/{o.value}/0x{a:08x}/size{s}" for c, o, a, s, _ in probes],
            wr_burst_addr,
            rd_burst_addr,
        )
        self.logger.info(
            "DRAW LOG: port_replies=%s wr_burst_b=%s rd_burst_r=%s",
            [
                f"{i}/{o.value}/{c}/{RESP_NAME[r]}/0x{w:016x}"
                for (i, o, c), (r, w) in replies.items()
            ],
            RESP_NAME[wb_code],
            [f"{RESP_NAME[r]}/0x{w:016x}" for r, w in zip(rb_codes, rb_words)],
        )
        self.logger.info(
            "DRAW LOG: shim lane_lsu=%d delta_lsu=0x%02x lane_si=%d delta_si=0x%02x "
            "rd_len=%d wr_len=%d",
            lane_lsu,
            delta_lsu,
            lane_si,
            delta_si,
            shim_rd_len,
            shim_wr_len,
        )
        return {
            "probes": probes,
            "wr_burst_addr": wr_burst_addr,
            "rd_burst_addr": rd_burst_addr,
            "wr_burst_data": wr_burst_data,
            "replies": replies,
            "wb_code": wb_code,
            "rb_codes": rb_codes,
            "rb_words": rb_words,
            "shim_byte": (("LSU", lane_lsu, delta_lsu), ("SI", lane_si, delta_si)),
            "shim_rd_len": shim_rd_len,
            "shim_wr_len": shim_wr_len,
        }

    def _open(self, graded: bool) -> None:
        if graded:
            open_graded_window(TEST, self.logger)

    async def _legs(self, p: dict, graded: bool) -> dict:
        """Steps 2 to 11 of one pass; ``graded`` opens the owner window."""
        r: dict = {}
        # Step 2: inbound entry 0 over the whole window, bursts allowed.
        await self.inf.program(
            0,
            FilterEntry(
                start=EXT_BASE,
                end=EXT_END,
                enabled=True,
                read_allowed=True,
                write_allowed=True,
                allow_ns=bool((SI_PROT >> 1) & 1),
                allow_burst=True,
                src_id=0,
            ),
        )
        probes, replies = p["probes"], p["replies"]
        wr_burst_addr, rd_burst_addr = p["wr_burst_addr"], p["rd_burst_addr"]

        self._open(graded)
        # Step 4: SI single beats.
        r["si_cells"] = [
            await self._single("SI", op, cls, a, s, d, *replies[("SI", op, cls)])
            for cls, op, a, s, d in probes
        ]
        # Step 5: LSU single beats to the same classes.
        r["lsu_cells"] = [
            await self._single("LSU", op, cls, a, s, d, *replies[("LSU", op, cls)])
            for cls, op, a, s, d in probes
        ]

        # Step 6: shim window, both initiators and directions. Responses logged.
        shim = []
        for init in ("LSU", "SI"):
            for addr in (EXT_BASE, SHIM_LAST):
                for op in (SepAxiOp.READ, SepAxiOp.WRITE):
                    m = self._mark()
                    seq = await self._bounded(
                        "CHK-EXT-SHIM",
                        f"init={init} addr=0x{addr:08x} op={op.value}",
                        self._access(init, op, addr, 0, data=SHIM_RESET_BYTE[addr]),
                    )
                    ext = self._since(m, "PR-EXT")
                    self.logger.info(
                        "SHIM LOG: init=%s dir=%s addr=0x%08x resp=%s rdata=0x%x ext_seen=%d",
                        init,
                        "W" if op is SepAxiOp.WRITE else "R",
                        addr,
                        RESP_NAME.get(seq.resp_code, seq.resp_code),
                        seq.rdata if op is SepAxiOp.READ else 0,
                        len(ext),
                    )
                    shim.append((init, op, addr, len(ext)))
        r["shim"] = shim

        # Step 6a: one-byte shim writes, LSU then SI.
        r["shim_byte"] = [await self._shim_byte_leg(*leg) for leg in p["shim_byte"]]
        # Step 6b: SI read burst, then SI write burst, at the shim window base.
        # The write carries the SHIM reset value in every beat, so it also
        # returns the shim word to its reset value.
        r["shim_rd"] = await self._shim_burst(SepAxiOp.READ, EXT_BASE, p["shim_rd_len"])
        r["shim_wr"] = await self._shim_burst(
            SepAxiOp.WRITE,
            EXT_BASE,
            p["shim_wr_len"],
            data=sum(SHIM_RESET_BEAT << (64 * k) for k in range(p["shim_wr_len"] + 1)),
        )

        # Steps 7 and 8: admitted SI bursts.
        _program(SepAxiOp.WRITE, (p["wb_code"],))
        m = self._mark()
        r["wb"], r["wb_t"] = await self._timed(
            "SI", SepAxiOp.WRITE, wr_burst_addr, 3, data=p["wr_burst_data"], nbeats=4
        )
        r["wb_rep"] = self._since(m, "PR-EXT-RSP", "b")
        r["wb_x"] = [b.addr for b in self._since(m, "PR-XEXT", "aw")]
        r["wb_aw"] = self._since(m, "PR-EXT", "aw")
        r["wb_w"] = self._since(m, "PR-EXT", "w")
        _program(SepAxiOp.READ, p["rb_codes"], p["rb_words"])
        m = self._mark()
        self.env.ext_axi_monitor.start_beat_capture()
        r["rb"], r["rb_t"] = await self._timed("SI", SepAxiOp.READ, rd_burst_addr, 3, nbeats=8)
        r["rb_beats"] = self.env.ext_axi_monitor.take_beat_capture()
        r["rb_rep"] = self._since(m, "PR-EXT-RSP", "r")
        r["rb_x"] = [b.addr for b in self._since(m, "PR-XEXT", "ar")]
        r["rb_ar"] = self._since(m, "PR-EXT", "ar")
        close_graded_window(self.logger)

        # Step 9: disable the covering entry.
        await self.inf.set_enabled(0, False)

        # Steps 10 and 11: the same bursts, refused by the filter.
        self._open(graded)
        m = self._mark()
        r["wd"] = await self._access(
            "SI", SepAxiOp.WRITE, wr_burst_addr, 3, data=p["wr_burst_data"], nbeats=4
        )
        r["wd_x"] = self._since(m, "PR-XEXT")
        r["wd_ext"] = self._since(m, "PR-EXT")
        m = self._mark()
        # The AXI master collapses a burst to one response; the ordered RRESP
        # of every beat comes from the m_axi bus monitor.
        self.env.ext_axi_monitor.start_beat_capture()
        await self._access("SI", SepAxiOp.READ, rd_burst_addr, 3, nbeats=8)
        r["rd_beats"] = self.env.ext_axi_monitor.take_beat_capture()
        r["rd_x"] = self._since(m, "PR-XEXT")
        r["rd_ext"] = self._since(m, "PR-EXT")
        close_graded_window(self.logger)
        return r

    def _grade(self, p: dict, r: dict) -> None:
        """Every check of one pass. The owner window is closed when it runs."""
        si_cells, lsu_cells = r["si_cells"], r["lsu_cells"]
        wr_burst_addr, rd_burst_addr = p["wr_burst_addr"], p["rd_burst_addr"]
        wr_burst_data, wb_code = p["wr_burst_data"], p["wb_code"]
        rb_codes, rb_words = p["rb_codes"], p["rb_words"]
        wb, wb_t, wb_rep, wb_x, wb_aw, wb_w = (
            r["wb"],
            r["wb_t"],
            r["wb_rep"],
            r["wb_x"],
            r["wb_aw"],
            r["wb_w"],
        )
        rb, rb_t, rb_beats, rb_rep, rb_x, rb_ar = (
            r["rb"],
            r["rb_t"],
            r["rb_beats"],
            r["rb_rep"],
            r["rb_x"],
            r["rb_ar"],
        )
        wd, wd_x, wd_ext = r["wd"], r["wd_x"], r["wd_ext"]
        rd_beats, rd_x, rd_ext = r["rd_beats"], r["rd_x"], r["rd_ext"]

        # CHK-EXT-REACH and CHK-EXT-PORT.
        for c in si_cells:
            self._check_reach(c)
        for c in si_cells + lsu_cells:
            self._check_port(c)

        # CHK-EXT-SHIM.
        shim = r["shim"]
        next_word_seen = sum(len(c["ext"]) for c in si_cells + lsu_cells if c["cls"] == "first")
        leaks = [(i, o.value, hex(a), n) for i, o, a, n in shim if n != 0]
        assert not leaks, f"CHK-EXT-SHIM FAIL: shim window requests left on PR-EXT: {leaks}"
        assert next_word_seen > 0, (
            "CHK-EXT-SHIM FAIL: the first word above the shim gave no PR-EXT capture; the "
            "control is dead"
        )
        self.logger.info(
            "CHK-EXT-SHIM PASS: first=0x%08X last=0x%08X seen=%d next_word_seen=%d requests=%d",
            EXT_BASE,
            SHIM_LAST,
            sum(n for _i, _o, _a, n in shim),
            next_word_seen,
            len(shim),
        )

        # CHK-EXT-SHIM-BYTE, then CHK-EXT-SHIM-BURST on the word the SI leg left.
        for c in r["shim_byte"]:
            self._check_shim_byte(c)
        last_word = r["shim_byte"][-1]["post"]
        self._check_shim_burst_rd(r["shim_rd"], last_word)
        self._check_shim_burst_wr(r["shim_wr"], last_word)

        # CHK-EXT-BURST, write.
        want_beats = [(wr_burst_data >> (64 * i)) & WORD_MASK for i in range(4)]
        w_ok = (
            len(wb_w) == 4
            and all(not b.has_unknown() for b in wb_w)
            and [b.data for b in wb_w] == want_beats
            and all(b.strb == 0xFF for b in wb_w)
            and [b.last for b in wb_w] == [0, 0, 0, 1]
        )
        assert wb_x == [wr_burst_addr], (
            f"CHK-EXT-BURST FAIL: dir=W admitted xbar={[hex(a) for a in wb_x if a is not None]}, "
            f"expected one PR-XEXT AW at 0x{wr_burst_addr:08x}"
        )
        assert (
            len(wb_aw) == 1
            and wb_aw[0].addr == wr_burst_addr
            and wb_aw[0].len == 3
            and wb_aw[0].size == 3
            and w_ok
        ), (
            "CHK-EXT-BURST FAIL: dir=W PR-EXT "
            + "; ".join(b.fmt() for b in wb_aw + wb_w)
            + f"; expected AW addr=0x{wr_burst_addr:x} len=3 size=3 and beats "
            + ",".join(f"0x{v:016x}" for v in want_beats)
        )
        # One B on the port before the initiator's response. Its code is the
        # responder's own output (bench control CTRL-EXT-RSP-DRIVE).
        assert len(wb_rep) == 1 and wb_rep[0].t_ps < wb_t, (
            "CHK-EXT-BURST FAIL: dir=W admitted port reply "
            + "; ".join(r.fmt() for r in wb_rep)
            + f" t_init={wb_t}ps; expected one B on PR-EXT before the initiator response"
        )
        assert wb_rep[0].resp == wb_code, (
            f"CTRL-EXT-RSP-DRIVE FAIL: dir=W burst port reply {wb_rep[0].fmt()}; the responder "
            f"was set to {RESP_NAME[wb_code]}"
        )
        self.logger.info(
            "CTRL-EXT-RSP-DRIVE seen: dir=W burst issued=0x%08x code_set=%s code_seen=%s",
            wr_burst_addr,
            RESP_NAME[wb_code],
            RESP_NAME.get(wb_rep[0].resp, wb_rep[0].resp),
        )
        assert wd.resp_code == RESP_DECERR and not wd_x, (
            f"CHK-EXT-BURST FAIL: dir=W denied resp={RESP_NAME.get(wd.resp_code)} "
            f"xbar_seen={len(wd_x)}; expected DECERR with PR-XEXT silent"
        )
        assert not wd_ext, (
            f"CHK-EXT-BURST FAIL: dir=W denied burst left {len(wd_ext)} PR-EXT capture(s); "
            "a refused burst never reaches the port"
        )
        self.logger.info(
            "CHK-EXT-BURST PASS: dir=W len=3 xbar_seen=%d init_resp=%s denied_resp=%s "
            "denied_xbar_seen=%d beats_seen=%d data_ok=%d denied_ext_seen=%d port_reply=%s "
            "port_reply_beats=%d",
            len(wb_x),
            RESP_NAME.get(wb.resp_code, wb.resp_code),
            RESP_NAME.get(wd.resp_code, wd.resp_code),
            len(wd_x),
            len(wb_w),
            int(w_ok),
            len(wd_ext),
            ",".join(RESP_NAME.get(r.resp, str(r.resp)) for r in wb_rep),
            len(wb_rep),
        )

        # CHK-EXT-BURST, read. Eight R beats on the port, RLAST on the eighth
        # only, before the initiator's response. The codes and words are the
        # responder's own output (bench control CTRL-EXT-RSP-DRIVE).
        assert (
            len(rb_rep) == 8
            and all(not r.has_unknown() for r in rb_rep)
            and [r.last for r in rb_rep] == [0] * 7 + [1]
            and all(r.t_ps < rb_t for r in rb_rep)
        ), (
            "CHK-EXT-BURST FAIL: dir=R admitted port reply "
            + "; ".join(r.fmt() for r in rb_rep)
            + f" t_init={rb_t}ps; expected 8 R beats on PR-EXT, RLAST on beat 8, before the "
            "initiator response"
        )
        assert [r.resp for r in rb_rep] == list(rb_codes) and [r.data for r in rb_rep] == list(
            rb_words
        ), (
            "CTRL-EXT-RSP-DRIVE FAIL: dir=R burst port reply "
            + "; ".join(r.fmt() for r in rb_rep)
            + "; the responder was set to the seeded codes and words"
        )
        self.logger.info(
            "CTRL-EXT-RSP-DRIVE seen: dir=R burst issued=0x%08x code_set=%s code_seen=%s "
            "data_set=%s data_seen=%s",
            rd_burst_addr,
            ",".join(RESP_NAME[x] for x in rb_codes),
            ",".join(RESP_NAME.get(r.resp, str(r.resp)) for r in rb_rep),
            ",".join(f"0x{w:016x}" for w in rb_words),
            ",".join(f"0x{r.data:016x}" for r in rb_rep),
        )
        assert rb_x == [rd_burst_addr], (
            f"CHK-EXT-BURST FAIL: dir=R admitted xbar={[hex(a) for a in rb_x if a is not None]}, "
            f"expected one PR-XEXT AR at 0x{rd_burst_addr:08x}"
        )
        assert (
            len(rb_ar) == 1
            and rb_ar[0].addr == rd_burst_addr
            and rb_ar[0].len == 7
            and rb_ar[0].size == 3
        ), (
            "CHK-EXT-BURST FAIL: dir=R PR-EXT "
            + "; ".join(b.fmt() for b in rb_ar)
            + f"; expected AR addr=0x{rd_burst_addr:x} len=7 size=3"
        )
        denied_r = rd_beats
        assert len(denied_r) == 8 and all(r == RESP_DECERR for r in denied_r) and not rd_x, (
            f"CHK-EXT-BURST FAIL: dir=R denied R beats={denied_r} xbar_seen={len(rd_x)}; "
            "expected 8 R beats, DECERR on every beat, with PR-XEXT silent"
        )
        assert not rd_ext, (
            f"CHK-EXT-BURST FAIL: dir=R denied burst left {len(rd_ext)} PR-EXT capture(s); "
            "a refused burst never reaches the port"
        )
        self.logger.info(
            "CHK-EXT-BURST PASS: dir=R len=7 xbar_seen=%d init_beats=%s denied_resp=%s "
            "denied_xbar_seen=%d admitted_beats=%d denied_beats=%d denied_ext_seen=%d "
            "port_reply=%s port_reply_beats=%d",
            len(rb_x),
            ",".join(RESP_NAME.get(r, str(r)) for r in rb_beats),
            ",".join(sorted({RESP_NAME.get(r, str(r)) for r in denied_r})),
            len(rd_x),
            len(rb_beats),
            len(denied_r),
            len(rd_ext),
            ",".join(RESP_NAME.get(r.resp, str(r.resp)) for r in rb_rep),
            len(rb_rep),
        )

        # CHK-EXT-REPLY runs last, after CTRL-EXT-RSP-DRIVE (in CHK-EXT-PORT and
        # CHK-EXT-BURST) has shown that the port gave the seeded reply, so a
        # responder fault reports as the control and not as a DUT failure.
        # CHK-EXT-REPLY, single beats.
        for c in si_cells + lsu_cells:
            self._check_reply(c)

        # CHK-EXT-REPLY, admitted bursts.
        assert wb.resp_code == wb_code, (
            f"CHK-EXT-REPLY FAIL: dir=W admitted burst init_resp="
            f"{RESP_NAME.get(wb.resp_code, wb.resp_code)}, expected {RESP_NAME[wb_code]}, the "
            "seeded port reply"
        )
        rb_got = [(rb.rdata >> (64 * k)) & WORD_MASK for k in range(8)]
        assert list(rb_beats) == list(rb_codes) and rb_got == list(rb_words), (
            "CHK-EXT-REPLY FAIL: dir=R admitted burst init beats "
            + ",".join(
                f"{RESP_NAME.get(r, r)}/0x{w:016x}"
                for r, w in zip(list(rb_beats) + [None] * (8 - len(rb_beats)), rb_got)
            )
            + "; expected the seeded port reply "
            + ",".join(f"{RESP_NAME[r]}/0x{w:016x}" for r, w in zip(rb_codes, rb_words))
        )
        self.logger.info(
            "CHK-EXT-REPLY PASS: init=SI dir=W burst len=3 port_reply=%s init_resp=%s",
            RESP_NAME[wb_code],
            RESP_NAME.get(wb.resp_code, wb.resp_code),
        )
        self.logger.info(
            "CHK-EXT-REPLY PASS: init=SI dir=R burst len=7 beats=%d port_reply=%s init_beats=%s "
            "data_ok=1",
            len(rb_beats),
            ",".join(RESP_NAME[r] for r in rb_codes),
            ",".join(RESP_NAME.get(r, str(r)) for r in rb_beats),
        )

    async def run_scenario(self) -> None:
        rng = SepSeededRng(self.random_seed())
        close_graded_window()
        self.csr = _Csr(self)
        _program(SepAxiOp.WRITE, (RESP_OKAY,))
        _program(SepAxiOp.READ, (RESP_OKAY,), (0,))
        await self._bring_up()
        self._check_responder()
        self.inf = SepFilterBank(self, "in")
        self.taps = start_taps("PR-EXT", "PR-EXT-RSP", "PR-XEXT")

        # Step 3: draws. Every single-beat address is aligned to its AxSIZE.
        plan = self._draw(rng)

        # Pass 1 with the window closed, graded; pass 2 repeats the same legs
        # inside the owner window and is graded again. A FAIL anywhere closes
        # the window before it propagates.
        for graded in (False, True):
            self.logger.info("INFO-EXT-PASS: pass=%d window=%s", 1 + graded, graded)
            try:
                res = await self._legs(plan, graded)
                self._grade(plan, res)
            except BaseException:
                close_graded_window(self.logger)
                raise
        await stop_taps(self.taps)
