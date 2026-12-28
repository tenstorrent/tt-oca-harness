# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG AXI-Lite and EL2 CPU traffic share the eFuse mux, and PROD gates JTAG per window.

OCAH provenance: ``sep_efuse_jtag_axil_el2_cpu_mux_test`` checks concurrent
JTAG and EL2 access through the eFuse AXI-Lite mux.

The test boots VeeR EL2 with the efuse_jtag_el2_mux firmware (a continuous eFuse-MMR read
loop) while ``ocah_axi_vip.OcahAxiLiteMasterSequence`` drives the real SEP-OTP JTAG AXI-Lite
port (``axil_sep_otp_jtag``, ``j_axi_*`` in tb_top). Both masters arbitrate at the eFuse
interface controller's AXI-Lite mux.

The OTP image is real-sensed at LC_STATE=PROD, which restricts the JTAG path: MMR token accesses
are allowed, and shadow-map and interface-CSR accesses get the SLVERR response and the read
data ``0xBADCAB1E`` that ``hw/sys/sep/doc/otp_fuse_controller.adoc:157-168`` (Shadow Register
and JTAG Access Control) states for SEP.
One PROD image covers both the allowed coexistence and the LC-gated deny without forcing
lc_state.

Checkers (each logged):
  * CHK-CPU-MMR: the CPU published CPU_READY, its MMR read error count was zero before the
    JTAG burst, and it stayed zero after it.
  * CHK-JTAG-MMR: every JTAG MMR op returns OKAY (token1 seed write, per-round token1 reads of
    the seeded word, token3 writes + readbacks). TOKEN_I is an ``external`` sw=rw word with no
    reset, so it is seeded before any read.
  * CHK-JTAG-DENY: a JTAG shadow-map read at PROD gets SLVERR.
  * CHK-JTAG-DENY-RDATA: each denied JTAG read (shadow map and ``EFUSE_PROGRAM_CTRL``) returns
    the read data ``0xBADCAB1E``.
  * CHK-JTAG-ALLOW: a JTAG MMR read right after the deny still returns OKAY.
  * CHK-JTAG-TOKEN-BLOCK: JTAG reads of a seeded ``SEC_DISABLE_TOKEN_I[0]`` and of
    ``SEC_DISABLE_TOKEN_MATCH`` return OKAY, and the token word reads back its seed. This
    samples the allow class; it does not walk every token word.
  * INFO-JTAG-TOKEN-EOP-READ: the response and data of a JTAG read of ``TOKEN_EOP``. Every
    field of that register is ``sw = w`` in ``efuse_mmr.rdl``, and no text states the response
    of a read of it, so the line grades nothing. No ``TOKEN_EOP`` write is issued, since that
    starts a compare.
  * CHK-JTAG-IFACE-DENY: a JTAG read of ``EFUSE_PROGRAM_CTRL`` gets SLVERR, the same deny as
    shadow.
  * CHK-COEXIST: the CPU loop counter (scratch-cold[2], via scratch_cold_probe_o) advances across
    the JTAG burst, and the CPU loop checks its token0 seed every iteration while JTAG uses
    token1 and token3, so a stall or cross-port corruption fails.
  * CHK-JTAG-ATTR-DENY: at PROD the JTAG lifecycle deny does not depend on the access
    attributes. A full-word write with address bit 27 set (outside the eFuse register page and
    the shim) gets SLVERR. Then, for each of the eight AxPROT values in a seeded order, a
    one-byte write (strobe on lane ``i % 4``) to the shadow map and a narrow read from shadow
    base + ``i % 4`` each get SLVERR, and the read returns the bytes of ``0xBADCAB1E`` on its
    lanes. A last aligned read with AxPROT 0 gets the same. Golden:
    ``hw/ip/efuse/doc/architecture.adoc:406-408`` (in a restricted state such as PROD, JTAG
    accesses outside the MMR space are blocked with SLVERR) and
    ``hw/sys/sep/doc/otp_fuse_controller.adoc:165-168`` (read data
    ``0xBADCAB1E``).

Controls:
  * CTRL-SENSE: the SEP output ``sep_fuse_sense_done_o`` reads 1 when CPU_READY is seen,
    so the CPU loop runs on the sensed PROD image.
  * CTRL-JTAG-ATTR-SPAN: a passive sampler on the ``j_axi_*`` ports of ``tb_top``, which drive
    the DUT's JTAG AXI-Lite port, records, on each AW, W and AR handshake of the attribute walk, the address and AxPROT
    or the write strobe. The samples hold all eight AxPROT values on AW and on AR, the four
    one-byte strobes on W and address bit 27 on the first AW, and each request carries the
    AxPROT, word address and strobe the walk drew for it.
"""

from __future__ import annotations

import os
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ReadOnly, RisingEdge, with_timeout
from env.sep_lcc_golden import LC_PROD
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import sym
from seq_lib.sep_inbound_filter_rule_seq import RESP_SLVERR

_DV_ROOT = str(Path(__file__).resolve().parents[3])
_FW_DIR = os.path.join(_DV_ROOT, "fw", "build", "tests", "efuse_jtag_el2_mux_test")
_ITCM_HEX = os.path.join(_FW_DIR, "efuse_jtag_el2_mux_test.itcm.hex")
_DTCM_HEX = os.path.join(_FW_DIR, "efuse_jtag_el2_mux_test.dtcm.hex")

_ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
# eFuse addresses reachable on the JTAG AXI-Lite port.
_EFUSE_SHADOW_BASE = sym(
    "SEP_EFUSE_WRAP_SEP_EFUSE_MAP_REG_MAP_BASE_ADDR"
)  # shadow map -> DENIED to JTAG at PROD
_EFUSE_MMR_TOKEN1 = sym(
    "SEP_EFUSE_WRAP_EFUSE_MMR_RMA_SIP_TOKEN_I_1__REG_ADDR"
)  # MMR token region -> ALLOWED
_EFUSE_MMR_TOKEN3 = sym("SEP_EFUSE_WRAP_EFUSE_MMR_RMA_SIP_TOKEN_I_3__REG_ADDR")
# Seeded into token1 before the read loop; distinct from the 0xE905_5xxx the
# loop writes to token3, so a read that aliased onto token3 would fail.
_TOKEN1_SEED = 0x5A5A_1001
# Token-block members beyond the two RMA TOKEN_I words already walked above.
_EFUSE_MMR_SEC_DIS_I0 = sym("SEP_EFUSE_WRAP_EFUSE_MMR_SEC_DISABLE_TOKEN_I_0__REG_ADDR")
_EFUSE_MMR_TOKEN_EOP = sym("SEP_EFUSE_WRAP_EFUSE_MMR_TOKEN_EOP_REG_ADDR")
_EFUSE_MMR_SEC_DIS_MATCH = sym("SEP_EFUSE_WRAP_EFUSE_MMR_SEC_DISABLE_TOKEN_MATCH_REG_ADDR")
# Seeded into SEC_DISABLE_TOKEN_I[0] before the token-block sample reads it.
_SEC_DIS_I0_SEED = 0x5A5A_4001
# Interface control sits outside the token block and is blocked in PROD.
# For SEP, architecture.adoc:406-408 (JTAG Access Control Based on LC_STATE) states
# that accesses outside the MMR space "are blocked with an SLVERR response", and
# otp_fuse_controller.adoc:157-168 gives every such access SLVERR and read data 0xBADCAB1E.
_JTAG_DENY_RESP = RESP_SLVERR
_JTAG_DENY_RDATA = 0xBADCAB1E
_EFUSE_IFACE_PROGRAM = sym("SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_PROGRAM_CTRL_REG_ADDR")

_CPU_READY = 0xE905_0001
_SCRATCH_READY = 0
_SCRATCH_COUNT = 2
_SCRATCH_ERR = 3

_READY_POLL_CYCLES = 200_000
_COUNT_POLL_CYCLES = 100_000
_JTAG_MIN_ROUNDS = 16
_JTAG_MAX_ROUNDS = 512

# Attribute walk: AxPROT values, byte lanes of the 32-bit beat, the write address
# outside the eFuse register page and the shim, and the bound on each access.
_ATTR_SALT = 0x4A41_5454
_ATTR_PROTS = tuple(range(8))
_ATTR_LANES = 4
_ATTR_FAR_ADDR = _EFUSE_SHADOW_BASE | (1 << 27)
_ATTR_TIMEOUT_NS = 50_000


@pyuvm.test()
class sep_efuse_jtag_axil_el2_cpu_mux_test(sep_base_test):
    """CPU and JTAG eFuse traffic both complete at the mux; PROD denies the gated JTAG windows."""

    build_env = False

    def _scratch(self, idx: int) -> int:
        lane = 0xFFFF_FFFF << (32 * idx)
        return self.rd(cocotb.top.scratch_cold_probe_o, mask=lane) >> (32 * idx)

    async def _wait_ready(self) -> bool:
        dut = cocotb.top
        for _ in range(_READY_POLL_CYCLES):
            await RisingEdge(dut.clk_i)
            if self._scratch(_SCRATCH_READY) == _CPU_READY:
                return True
        return False

    async def _wait_count_gt(self, baseline: int) -> int | None:
        dut = cocotb.top
        for _ in range(_COUNT_POLL_CYCLES):
            await RisingEdge(dut.clk_i)
            count = self._scratch(_SCRATCH_COUNT)
            if count > baseline:
                return count
        return None

    def _check_deny_rdata(self, window: str, addr: int, code: int, rdata: int) -> None:
        """CHK-JTAG-DENY-RDATA: a denied JTAG read returns ``0xBADCAB1E``."""
        assert rdata == _JTAG_DENY_RDATA, (
            f"CHK-JTAG-DENY-RDATA FAIL: JTAG {window} read @0x{addr:08x} in PROD returned "
            f"rdata=0x{rdata:08x} (resp={code}), expected 0x{_JTAG_DENY_RDATA:08x}"
        )
        self.logger.info(
            "CHK-JTAG-DENY-RDATA PASS: window=%s addr=0x%08x resp=%d rdata=0x%08x",
            window,
            addr,
            code,
            rdata,
        )

    def _grade_attr(self, what: str, code: int, exp_resp: int, rdata=None, exp_rdata=None) -> None:
        """CHK-JTAG-ATTR-DENY for one access of the attribute walk."""
        ok = code == exp_resp and (exp_rdata is None or rdata == exp_rdata)
        data = "" if exp_rdata is None else f" rdata=0x{rdata:08x} expect_rdata=0x{exp_rdata:08x}"
        line = f"{what} resp={code} expect_resp={exp_resp}{data}"
        if not ok:
            self.logger.error("CHK-JTAG-ATTR-DENY FAIL: %s", line)
            raise AssertionError(f"CHK-JTAG-ATTR-DENY FAIL: {line}")
        self.logger.info("CHK-JTAG-ATTR-DENY PASS: %s", line)

    async def _jtag_narrow_read(self, addr: int, length: int, prot: int) -> tuple[int, int]:
        """One single-beat JTAG read of ``length`` bytes at a byte address; (resp, data)."""
        event = self.jtag_axil_master().init_read(addr, length, prot=prot)
        await with_timeout(event.wait(), _ATTR_TIMEOUT_NS, "ns")
        return int(event.data.resp), int.from_bytes(event.data.data, "little")

    async def _attr_sample(self, seen: dict[str, list]) -> None:
        """Record (addr, prot) of each AW and AR handshake and the strobe of each W handshake
        on the ``j_axi_*`` ports, in the read-only phase of every ``clk_i`` edge."""
        dut = cocotb.top
        chans = {
            "aw": (dut.j_axi_awvalid, dut.j_axi_awready, dut.j_axi_awaddr, dut.j_axi_awprot),
            "w": (dut.j_axi_wvalid, dut.j_axi_wready, dut.j_axi_wstrb, None),
            "ar": (dut.j_axi_arvalid, dut.j_axi_arready, dut.j_axi_araddr, dut.j_axi_arprot),
        }
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            for ch, (valid, ready, a, b) in chans.items():
                if valid.value.is_resolvable and ready.value.is_resolvable:
                    if int(valid.value) and int(ready.value):
                        fields = (a,) if b is None else (a, b)
                        seen[ch].append(
                            tuple(int(f.value) if f.value.is_resolvable else None for f in fields)
                        )

    def _check_attr_span(self, seen: dict[str, list], expect: dict[str, list]) -> None:
        """CTRL-JTAG-ATTR-SPAN from the port samples of the attribute walk."""

        def word(reqs):
            return [(None if r[0] is None else r[0] & ~0x3, *r[1:]) for r in reqs]

        aw_prots = {r[1] for r in seen["aw"]}
        ar_prots = {r[1] for r in seen["ar"]}
        strobes = {r[0] for r in seen["w"]}
        far = seen["aw"][0][0] if seen["aw"] else None
        line = (
            f"probe=j_axi DUT-port samples aw={len(seen['aw'])} w={len(seen['w'])} ar={len(seen['ar'])} "
            f"aw_prots={sorted(p for p in aw_prots if p is not None)} "
            f"ar_prots={sorted(p for p in ar_prots if p is not None)} "
            f"strobes={sorted(s for s in strobes if s is not None)} "
            f"far_awaddr={'X' if far is None else f'0x{far:08x}'}"
        )
        ok = (
            aw_prots >= set(_ATTR_PROTS)
            and ar_prots >= set(_ATTR_PROTS)
            and strobes >= {1 << n for n in range(_ATTR_LANES)}
            and far is not None
            and bool(far & (1 << 27))
            and word(seen["aw"]) == word(expect["aw"])
            and seen["w"] == expect["w"]
            and word(seen["ar"]) == word(expect["ar"])
        )
        if not ok:
            msg = (
                f"CTRL-MISSING JTAG-ATTR-SPAN: {line} seen={seen} expect={expect} "
                "(addresses compared as word addresses)"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-JTAG-ATTR-SPAN seen: %s, each request as drawn", line)

    async def _attr_walk(self) -> None:
        """CHK-JTAG-ATTR-DENY: the PROD deny holds for every AxPROT, byte offset and strobe."""
        m = self.jtag_axil_master()
        seen: dict[str, list] = {"aw": [], "w": [], "ar": []}
        expect: dict[str, list] = {"aw": [], "w": [], "ar": []}
        sampler = cocotb.start_soon(self._attr_sample(seen))
        rng = SepSeededRng(self.random_seed() ^ _ATTR_SALT)
        prots = list(_ATTR_PROTS)
        rng.shuffle(prots)
        wdata = rng.getrandbits(32)
        self.logger.info("INFO-JTAG-ATTR-DRAW prots=%s wdata=0x%08x", prots, wdata)
        kwargs = {"check_response": False, "timeout_ns": _ATTR_TIMEOUT_NS}
        expect["aw"].append((_ATTR_FAR_ADDR, prots[0]))
        expect["w"].append(((1 << _ATTR_LANES) - 1,))
        res = await m.write_result(_ATTR_FAR_ADDR, wdata, prot=prots[0], **kwargs)
        self._grade_attr(
            f"write addr=0x{_ATTR_FAR_ADDR:08x} prot={prots[0]}", res.resp, _JTAG_DENY_RESP
        )
        for i, prot in enumerate(prots):
            lane = i % _ATTR_LANES
            strb = 1 << lane
            expect["aw"].append((_EFUSE_SHADOW_BASE, prot))
            expect["w"].append((strb,))
            expect["ar"].append((_EFUSE_SHADOW_BASE + lane, prot))
            res = await m.write_result(_EFUSE_SHADOW_BASE, wdata, strb=strb, prot=prot, **kwargs)
            self._grade_attr(
                f"write addr=0x{_EFUSE_SHADOW_BASE + lane:08x} strb=0x{strb:x} prot={prot}",
                res.resp,
                _JTAG_DENY_RESP,
            )
            addr = _EFUSE_SHADOW_BASE + lane
            code, rdata = await self._jtag_narrow_read(addr, _ATTR_LANES - lane, prot)
            self._grade_attr(
                f"read addr=0x{addr:08x} bytes={_ATTR_LANES - lane} prot={prot}",
                code,
                _JTAG_DENY_RESP,
                rdata,
                _JTAG_DENY_RDATA >> (8 * lane),
            )
        expect["ar"].append((_EFUSE_SHADOW_BASE, 0))
        code, rdata = await self._jtag_narrow_read(_EFUSE_SHADOW_BASE, _ATTR_LANES, 0)
        self._grade_attr(
            f"read addr=0x{_EFUSE_SHADOW_BASE:08x} bytes={_ATTR_LANES} prot=0",
            code,
            _JTAG_DENY_RESP,
            rdata,
            _JTAG_DENY_RDATA,
        )
        await RisingEdge(cocotb.top.clk_i)
        sampler.kill()
        self._check_attr_span(seen, expect)

    async def run_scenario(self) -> None:
        dut = cocotb.top

        # Real-sense a PROD OTP image -> JTAG path is LC-restricted (shadow denied,
        # MMR allowed). No backdoor lc_state force.
        image = self.select_efuse_image(lc_raw=LC_PROD)
        # Non-vacuity guard: select_efuse_image ignores lc_raw under
        # +sep_efuse_preload, so a non-PROD preload would un-gate JTAG and the
        # shadow-deny check could pass for the wrong reason. Require PROD here
        # (as lcc/sep_lcc_uvm_inbound_filter_gating_test does).
        assert image.lc_raw() == LC_PROD, (
            f"test bug: image LC_STATE is not PROD (0x{image.lc_raw():x}); "
            "the JTAG LC-gating proof requires a PROD image"
        )
        self.write_efuse_image(image)

        # Stage the firmware TCM images, then boot the EL2 (real fuse sense).
        for src, dst in ((_ITCM_HEX, "sep_itcm.hex"), (_DTCM_HEX, "sep_dtcm.hex")):
            if not os.path.isfile(src):
                raise FileNotFoundError(f"firmware image not found: {src} (build it first)")
            import shutil

            shutil.copyfile(src, os.path.join(os.getcwd(), dst))
        self._log_firmware_identity(_ITCM_HEX, _DTCM_HEX)

        async def _load_tcm() -> None:
            from cocotb.triggers import ClockCycles

            dut.tcm_load_i.value = 1
            await ClockCycles(dut.clk_i, 4)
            dut.tcm_load_i.value = 0
            await ClockCycles(dut.clk_i, 4)

        await self.bring_up_cpu_boot(_ICCM_BASE >> 1, pre_reset_hook=_load_tcm)

        assert await self._wait_ready(), "EL2 never published CPU_READY (eFuse loop not running)"
        sense_done = self.rd_known(dut.sep_fuse_sense_done_o) & 1
        assert sense_done == 1, (
            f"CTRL-SENSE FAIL: sep_fuse_sense_done_o={sense_done} at CPU_READY, expect 1"
        )
        self.logger.info("CTRL-SENSE PASS: sep_fuse_sense_done_o=1 at CPU_READY")
        assert self._scratch(_SCRATCH_ERR) == 0, (
            f"CPU eFuse MMR read error count nonzero before JTAG burst: "
            f"{self._scratch(_SCRATCH_ERR)}"
        )
        ready_count = self._scratch(_SCRATCH_COUNT)
        cnt_before = await self._wait_count_gt(ready_count)
        assert cnt_before is not None, (
            f"EL2 published CPU_READY but eFuse loop counter did not advance "
            f"from {ready_count} before the JTAG burst"
        )

        # Seed token1 before the read loop reads it. RMA_SIP_TOKEN_I is an
        # `external` sw=rw token-input word (hw/ip/efuse/regs/efuse_mmr.rdl): the
        # regblock defines no reset for it, so it holds X until software writes
        # it. The loop below reads it every round, and an unwritten read returns
        # X, which the AXI-Lite master cannot convert to an int.
        code, _ = await self.jtag_axil_op(write=True, addr=_EFUSE_MMR_TOKEN1, wdata=_TOKEN1_SEED)
        assert code == 0, f"JTAG MMR token1 seed write not OKAY (resp={code})"

        # --- JTAG MMR ops, concurrent with the CPU loop: all allowed (OKAY) ---
        cnt_after = cnt_before
        rounds = 0
        for i in range(_JTAG_MAX_ROUNDS):
            code, rdata = await self.jtag_axil_op(write=False, addr=_EFUSE_MMR_TOKEN1)
            assert code == 0, f"JTAG MMR token1 read {i} not OKAY (resp={code})"
            # The seed is untouched by the token3 traffic in between, so this also
            # shows the JTAG reads are not aliasing onto the word being written.
            assert rdata == _TOKEN1_SEED, (
                f"JTAG MMR token1 read {i} got 0x{rdata:08x}, expected the seeded "
                f"0x{_TOKEN1_SEED:08x}"
            )
            token3_value = 0xE905_5000 | i
            code, _ = await self.jtag_axil_op(
                write=True, addr=_EFUSE_MMR_TOKEN3, wdata=token3_value
            )
            assert code == 0, f"JTAG MMR token3 write {i} not OKAY (resp={code})"
            code, rdata = await self.jtag_axil_op(write=False, addr=_EFUSE_MMR_TOKEN3)
            assert code == 0, f"JTAG MMR token3 readback {i} not OKAY (resp={code})"
            assert rdata == token3_value, (
                f"JTAG MMR token3 readback {i} got 0x{rdata:08x}, expected 0x{token3_value:08x}"
            )
            rounds = i + 1
            cnt_after = self._scratch(_SCRATCH_COUNT)
            if rounds >= _JTAG_MIN_ROUNDS and cnt_after > cnt_before:
                break
        self.logger.info(
            "CHK-JTAG-MMR PASS: %d JTAG MMR rounds all OKAY (mux reached eFuse)", rounds
        )

        # --- LC-gated: shadow read DENIED at PROD with SLVERR. ---
        code, rdata = await self.jtag_axil_op(write=False, addr=_EFUSE_SHADOW_BASE)
        assert code == _JTAG_DENY_RESP, (
            f"CHK-JTAG-DENY FAIL: JTAG shadow read at PROD must be DENIED with SLVERR, "
            f"got resp={code} rdata=0x{rdata:08x}"
        )
        self.logger.info(
            "CHK-JTAG-DENY PASS: JTAG shadow read @0x%08x denied (resp=%d)",
            _EFUSE_SHADOW_BASE,
            code,
        )
        self._check_deny_rdata("shadow", _EFUSE_SHADOW_BASE, code, rdata)

        # --- MMR still allowed in the restricted state ---
        code, _ = await self.jtag_axil_op(write=False, addr=_EFUSE_MMR_TOKEN1)
        assert code == 0, f"JTAG MMR read after deny must be OKAY (resp={code})"
        self.logger.info("CHK-JTAG-ALLOW PASS: JTAG MMR read still OKAY in restricted state")

        # --- CPU progressed concurrently with the JTAG burst ---
        assert cnt_after > cnt_before, (
            f"CPU eFuse loop did not advance during JTAG burst "
            f"(before={cnt_before}, after={cnt_after}) -- mux starved the CPU"
        )
        self.logger.info(
            "CHK-COEXIST PASS: CPU loop advanced %d->%d during %d JTAG MMR rounds",
            cnt_before,
            cnt_after,
            rounds,
        )
        cpu_err = self._scratch(_SCRATCH_ERR)
        assert cpu_err == 0, f"CPU eFuse MMR read error count nonzero after JTAG burst: {cpu_err}"
        self.logger.info("CHK-CPU-MMR PASS: CPU eFuse MMR read error count stayed zero")

        # Seed the token-input word first, for the same reason token1 is seeded:
        # SEC_DISABLE_TOKEN_I is `external` sw=rw with no reset, so an unwritten
        # read returns X. Writing a TOKEN_I word starts no compare -- only a
        # TOKEN_EOP write does, which this checker never issues.
        code, _ = await self.jtag_axil_op(
            write=True, addr=_EFUSE_MMR_SEC_DIS_I0, wdata=_SEC_DIS_I0_SEED
        )
        assert code == 0, f"JTAG SEC_DISABLE_TOKEN_I[0] seed write not OKAY (resp={code})"

        # Sample of the MMR token-block allow class of a restricted state. Reads only
        # beyond that seed -- a TOKEN_EOP write would start a compare.
        # CHK-JTAG-MMR already walks RMA TOKEN_I.
        for label, addr in (
            ("SEC_DISABLE_TOKEN_I[0]", _EFUSE_MMR_SEC_DIS_I0),
            ("SEC_DISABLE_TOKEN_MATCH", _EFUSE_MMR_SEC_DIS_MATCH),
        ):
            code, rdata = await self.jtag_axil_op(write=False, addr=addr)
            assert code == 0, (
                f"CHK-JTAG-TOKEN-BLOCK FAIL: JTAG {label} @0x{addr:08x} in PROD "
                f"must be OKAY; got resp={code} rdata=0x{rdata:08x}"
            )
            if addr == _EFUSE_MMR_SEC_DIS_I0:
                assert rdata == _SEC_DIS_I0_SEED, (
                    f"CHK-JTAG-TOKEN-BLOCK FAIL: JTAG {label} read back "
                    f"0x{rdata:08x}, expected the seeded 0x{_SEC_DIS_I0_SEED:08x}"
                )
        self.logger.info(
            "CHK-JTAG-TOKEN-BLOCK PASS: JTAG reads of SEC_DISABLE_TOKEN_I[0] (seed 0x%08x "
            "read back) and SEC_DISABLE_TOKEN_MATCH OKAY in PROD",
            _SEC_DIS_I0_SEED,
        )
        # TOKEN_EOP is write-only (efuse_mmr.rdl): no text states the response of a read.
        code, rdata = await self.jtag_axil_op(write=False, addr=_EFUSE_MMR_TOKEN_EOP)
        self.logger.info(
            "INFO-JTAG-TOKEN-EOP-READ addr=0x%08x resp=%d rdata=0x%08x",
            _EFUSE_MMR_TOKEN_EOP,
            code,
            rdata,
        )

        code, rdata = await self.jtag_axil_op(write=False, addr=_EFUSE_IFACE_PROGRAM)
        assert code == _JTAG_DENY_RESP, (
            f"CHK-JTAG-IFACE-DENY FAIL: JTAG EFUSE_PROGRAM_CTRL @0x{_EFUSE_IFACE_PROGRAM:08x} "
            f"in PROD must return SLVERR; got resp={code} rdata=0x{rdata:08x}"
        )
        self.logger.info(
            "CHK-JTAG-IFACE-DENY PASS: JTAG program-interface read @0x%08x denied (resp=%d)",
            _EFUSE_IFACE_PROGRAM,
            code,
        )
        self._check_deny_rdata("program_ctrl", _EFUSE_IFACE_PROGRAM, code, rdata)

        await self._attr_walk()

        self.logger.info("INFO-JTAG-EL2-MUX done: every check of the leaf passed")
